"""RivPilot: CarController for the xnor angle harness. See harness.py. Only built when the harness is detected."""
import numpy as np

from opendbc.car import DT_CTRL, structs
from opendbc.car.rivian.ext_controller import ExternalController
from opendbc.car.rivian.harness import HarnessControllerParams
from opendbc.car.rivian.riviancan import create_lka_steering, create_longitudinal, create_wheel_touch, create_adas_status
from opendbc.car.rivian.stalk import ACC_MIN_ENGAGE_SPEED, ACM_ENGAGE_TIMEOUT_FRAMES, DOWN_TWO_HOLD_FRAMES, STALK_FRAME_GAP_NS
from opendbc.car.rivian.turn_pause import TurnPause
from opendbc.car.rivian.values import RivianFlags

GearShifter = structs.CarState.GearShifter
LongCtrlState = structs.CarControl.Actuators.LongControlState

RADAR_RECOVERY_FRAMES = 100  # one second at 100 Hz


# Adapted from Geomglot's AdventurePilot 6fc3c71386 for the angle harness.
RELEASE_ACCEL = 0.25  # m/s²
RELEASE_FRAMES = 20  # 0.2 s at 100 Hz


class StandstillHold:
  def __init__(self, stop_accel: float):
    self.stop_accel = stop_accel
    self.armed = False
    self.frames = 0

  def update(self, request: float, state, standstill: bool, allowed: bool, radar_ready: bool) -> float:
    if not allowed or not standstill:
      self.armed = False
      self.frames = 0
      return request

    # Zero wheel speed alone can occur during a crawl. Only a stop request arms
    # the hold, including after release while the ESP still reports zero.
    if state == LongCtrlState.stopping:
      self.armed = True
    if not self.armed:
      return request

    if radar_ready and state == LongCtrlState.pid and request >= RELEASE_ACCEL:
      self.frames += 1
    else:
      self.frames = 0
    if self.frames >= RELEASE_FRAMES:
      self.armed = False
      self.frames = 0
      return request
    return min(request, self.stop_accel)


def create_angle_steering(packer, frame, angle, active):
  values = {
    "ACM_SteeringControl_Counter": frame % 15,
    "ACM_SteeringAngleRequest": angle,
    "ACM_EacEnabled": active,
    "ACM_HapticRequired": 0,
  }
  return packer.make_can_msg("ACM_SteeringControl", 0, values)


def create_acm_status(packer, frame, feature_status):
  values = {
    "ACM_Status_Counter": frame % 15,
    "ACM_FeatureStatus": feature_status,
    "ACM_FaultStatus": 0,
    "ACM_FaultSupervisorState": 0,
    "ACM_Unkown1": 0,
  }
  return packer.make_can_msg("ACM_Status", 0, values)


def create_harness_adas_status(packer, vdm_adas_status, interface_status, block_engage):
  # VDM_UserAdasRequest: 0=IDLE, 1=UP_1, 2=UP_2, 3=DOWN_1, 4=DOWN_2. DOWN_1/DOWN_2 turn stock ACC on: hide them from
  # the ACM while openpilot would refuse to engage. Staged UP_1 is already idle here. UP_2 reaches the ACM unless
  # the normal software cancel path substitutes request 1.
  if block_engage and vdm_adas_status["VDM_UserAdasRequest"] in (3, 4):
    vdm_adas_status = dict(vdm_adas_status, VDM_UserAdasRequest=0)
  # a cancel also tells the ACM the driver pushed the stalk up
  if interface_status == 1:
    vdm_adas_status = dict(vdm_adas_status, VDM_UserAdasRequest=1)
  return create_adas_status(packer, vdm_adas_status, interface_status)


class HarnessController:
  def __init__(self, CP: structs.CarParams, packer):
    self.CP = CP
    self.packer = packer
    self.erc = ExternalController(CP)
    self.permission_lost = False
    self.cancel_frames = 0
    # MADS only: the angle channel stays off from the wheel passing the high angle limit until it is back and
    # settled. The torque channel steers meanwhile.
    self.turn_pause = TurnPause()
    # read by the host: steering is wanted, the angle channel rests, and neither the EPAS nor the driver is steering
    self.turn_pause_warn = False

    # set by the host: False while openpilot has a no-entry condition and would refuse to engage
    self.openpilot_engageable = True
    self.long_session = False
    self.standstill_hold = StandstillHold(CP.stopAccel)
    self.radar_recovery = RADAR_RECOVERY_FRAMES
    # set here when a driver ACC engage request was hidden from the ACM; the host reads and clears it
    self.engage_request_blocked = False
    self.engage_request_prev = False
    # set here when the ACM declined a driver ACC engage press that openpilot passed on; the host reads and clears it.
    # 'notReady': the ACM was not ready (ACM_FaultSupervisorState != 0), 'lowSpeed': below its minimum speed, no lead
    self.engage_request_refused: str | None = None
    self.engage_press_frames = 0
    self.engage_press_not_ready = False
    self.engage_press_low_speed = False

  def update_live_params(self, roll: float, angle_offset_deg: float) -> None:
    self.erc.roll = roll
    self.erc.angle_offset_deg = angle_offset_deg

  def update(self, CC, CS, frame: int, mads, mads_available: bool, now_nanos):
    HS = CS.harness
    HS.out = CS.out
    HS.sccm_wheel_touch = CS.sccm_wheel_touch
    actuators = CC.actuators
    can_sends = []

    # Steer only in Drive, and stop on the same frame the panda does. The panda reads the brake pedal and the
    # ACM's cruise state straight off the bus and drops controls at once, a frame or two before carControl
    # catches up, and from then on rejects every 0x110 still asking for angle. The EPAS sees those missing
    # frames as a counter jump and can latch a steering fault that needs the truck restarted. Agreeing with the
    # panda here, against this frame's CarState, keeps the 0x110 stream unbroken.
    if mads_available and HS.grant.enabled:
      self.permission_lost = HS.grant.blocked
      lateral_allowed = HS.grant.allows(CS.out)
    else:
      self.permission_lost = HS.permission_lost or (CS.out.cruiseState.enabled and (self.permission_lost or CS.out.brakePressed))
      lateral_allowed = CS.out.cruiseState.enabled and not CS.out.brakePressed and not CC.cruiseControl.cancel
    panda_blocked = self.permission_lost or CC.cruiseControl.cancel or HS.grant.cancel
    lat_wanted = CC.latActive and CS.out.gearShifter == GearShifter.drive and not self.permission_lost and not HS.grant.cancel and lateral_allowed
    # The high angle limit only applies with MADS (mads.lat_active), and on this harness to the angle channel
    # alone: the pause holds that channel off until the wheel has settled, and torque steers meanwhile.
    assisted = self.erc.torque_active and HS.toi_active
    paused = self.turn_pause.update(CS.out, lat_wanted, self.erc.angle_envelope(CS.out.vEgoRaw), assisted) if mads_available else self.turn_pause.reset()
    self.turn_pause_warn = self.turn_pause.warn
    # Stopped, nothing turns the wheel against the tyres: torque waits, and starts from nothing when the truck moves.
    lat_active = lat_wanted and (mads.lat_active or paused) and not (paused and CS.out.standstill)
    # the first angle steering after a pause, whether it ran its course or the engagement ended in it
    if lat_active and not paused and self.turn_pause.ramp:
      self.turn_pause.ramp = False
      self.erc.start_reentry()

    steer_max = round(float(np.interp(CS.out.vEgoRaw, HarnessControllerParams.STEER_MAX_LOOKUP[0],
                                      HarnessControllerParams.STEER_MAX_LOOKUP[1])))

    # without MADS nothing acts on a refused probe: the restart after a refused torque frame is the baseline's
    self.erc.torque_probe_enabled = mads_available
    if HS.torque_tx_refused:
      self.erc.notify_torque_refused()
    self.erc.update(HS, lat_active, actuators, now_nanos, paused)
    apply_torque = self.erc.torque_cmd
    # the EPAS is ignoring our torque and releasing the request has not brought it back: carstate reports it next frame
    HS.toi_dropout_warn = self.erc.toi_dropout_warn
    HS.torque_probe_sent = self.erc.torque_probe_frames > 0

    # torque is 0 and the torque request low unless the torque channel is in use, and during a release blip
    # the cluster's lane symbol also shows while steering without ACC
    can_sends.append(create_lka_steering(self.packer, frame, CS.acm_lka_hba_cmd, apply_torque, CC.enabled or lat_active, self.erc.toi_act_cmd,
                                        mads._replace(lat_active=self.erc.toi_act_cmd, lka_icon_states=mads.lka_icon_states or (paused and lat_active))))

    # 0x110 angle stream and 0x100 status, sent continuously: the harness cuts the stock ACM's copies, so ours
    # replace them. EacEnabled and the Hwp status only go high while actively steering on angle; otherwise
    # 0x100 mirrors the stock cruise state.
    if lat_active:
      feature_status = 1 if self.erc.torque_active else 2  # 1=Acc, 2=Hwp unlocks the external 0x110
    else:
      feature_status = 1 if CS.out.cruiseState.enabled else 0
    can_sends.append(create_angle_steering(self.packer, frame, self.erc.apply_angle_last, self.erc.angle_active))
    can_sends.append(create_acm_status(self.packer, frame, feature_status))

    if frame % 5 == 0 and not (self.CP.flags & RivianFlags.GEN2):
      can_sends.append(create_wheel_touch(self.packer, CS.sccm_wheel_touch, lat_active))

    # Stock ACC cancel: openpilot declined or dropped an engagement while the ACM is in ACC. Tell the ACM the
    # driver canceled so it leaves ACC cleanly; under openpilot longitudinal it would otherwise sit in ACC
    # with nothing accepting its request and latch an ACC fault. The ACM needs to see "available" before it
    # accepts "unavailable"; send "available" right away as the VDM itself takes a few frames to acknowledge.
    interface_status = None
    if CC.cruiseControl.cancel or HS.grant.acm_cancel:
      interface_status = 1 if self.cancel_frames < 5 else 0
      self.cancel_frames += 1
    else:
      self.cancel_frames = 0

    block_engage = False
    if self.CP.openpilotLongitudinalControl:
      # Keep the acceleration request at exactly zero whenever the panda would refuse it. The panda drops
      # longitudinal permission the moment it sees the driver's brake, the driver's gas, or the ACM clearing
      # its feature status, and then rejects every 0x160 whose request is not exactly zero, a frame or two
      # before carControl can react. The VDM tolerates only a few missing frames before it reports an
      # implausible command, after which the ACM can shut itself down until the truck is restarted.
      # Nothing about the safety checks changes; openpilot just agrees with them sooner.
      if not HS.radar_ready and self.long_session:
        self.radar_recovery = 0
      elif HS.radar_ready:
        self.radar_recovery = min(self.radar_recovery + 1, RADAR_RECOVERY_FRAMES)
      long_allowed = ((HS.radar_ready or self.long_session) and CC.longActive and CS.out.cruiseState.enabled and
                      CS.out.gearShifter == GearShifter.drive and not CS.out.gasPressed and not CS.out.brakePressed and not panda_blocked)
      self.long_session = long_allowed
      request = self.standstill_hold.update(actuators.accel, actuators.longControlState, CS.out.standstill, long_allowed, HS.radar_ready)
      if long_allowed:
        accel = request if HS.radar_ready else min(request, 0.)
        if HS.radar_ready and not CS.out.standstill:
          accel += float(np.interp(CS.out.vEgo, HarnessControllerParams.ACCEL_FF_DRAG_BP, HarnessControllerParams.ACCEL_FF_DRAG_V))
        accel = float(np.clip(accel, HarnessControllerParams.ACCEL_MIN, HarnessControllerParams.ACCEL_MAX))
        if accel > 0:
          accel *= self.radar_recovery / RADAR_RECOVERY_FRAMES
      else:
        accel = 0.0
      HS.acc_fault_recorder.record_command(accel, CC.enabled, long_allowed)
      can_sends.append(create_longitudinal(self.packer, frame, accel, CC.enabled))

      # If openpilot would refuse to engage, hide the driver's ACC-on stalk request so the ACM never enters ACC:
      # once it is in ACC with nothing accepting its request, it latches an ACC fault that only clears when the
      # truck sleeps. The cancel relay uses the same bounded sequence for late ACC.
      block_engage = not HS.radar_ready or (not self.openpilot_engageable and not CS.out.cruiseState.enabled)
      self.update_engage_feedback(CS, HS, block_engage)

    if HS.grant.staged and HS.stalk_gear_operation:
      interface_status = 0
    # A resume-only gesture uses the car state's consecutive hold count and requires an active session at transmit time.
    down_two_since = HS.grant.down_two_held_ns
    held_long_enough = down_two_since is not None and now_nanos - down_two_since >= round((DOWN_TWO_HOLD_FRAMES - 1) * DT_CTRL * 1e9)
    if HS.grant.resume_only:
      fresh_stalk = 0 <= now_nanos - HS.grant.last_time <= STALK_FRAME_GAP_NS
      held_long_enough = HS.resume_only_ready and HS.grant.controls_engaged and fresh_stalk
    for msg in CS.vdm_adas_status:
      hold_resume = (msg["VDM_UserAdasRequest"] == 4 and CS.out.cruiseState.standstill and HS.grant.session and
                     held_long_enough)
      staged_block = HS.grant.staged and CS.out.cruiseState.enabled and not hold_resume
      can_sends.append(create_harness_adas_status(self.packer, msg, interface_status, block_engage or staged_block))

    new_actuators = actuators.as_builder()
    # Report the torque actually applied, never the request. In angle mode the torque channel is idle, so this
    # reports 0, which keeps the lateral controller's integrator frozen instead of winding up against an
    # output that is being discarded.
    new_actuators.torque = apply_torque / steer_max
    new_actuators.torqueOutputCan = apply_torque
    new_actuators.steeringAngleDeg = self.erc.apply_angle_last
    return new_actuators, can_sends

  def update_engage_feedback(self, CS, HS, block_engage: bool) -> None:
    if HS.stalk_gear_operation:
      self.engage_press_frames = 0
      self.engage_request_blocked = False
      self.engage_request_refused = None

    if CS.vdm_adas_status:
      engage_request = any(msg["VDM_UserAdasRequest"] in (3, 4) for msg in CS.vdm_adas_status)
      in_drive = CS.out.gearShifter == GearShifter.drive
      # rising edge of a blocked request: the host surfaces it so the driver sees why nothing happened
      if block_engage and engage_request and in_drive and not self.engage_request_prev:
        self.engage_request_blocked = True

      # an ACC-on press that openpilot passes to the ACM: watch whether the ACM takes it
      if engage_request and in_drive and not self.engage_request_prev and not block_engage and not CS.out.cruiseState.enabled:
        self.engage_press_frames = 1
        self.engage_press_not_ready = False
        self.engage_press_low_speed = CS.out.vEgo < ACC_MIN_ENGAGE_SPEED
      self.engage_request_prev = engage_request

    # the ACM declined the press: tell the driver the likely reason, the truck only says ACC is not available
    if self.engage_press_frames > 0:
      if CS.out.cruiseState.enabled:
        self.engage_press_frames = 0
      else:
        self.engage_press_not_ready |= HS.acm_fault_supervisor_state != 0
        self.engage_press_frames += 1
        if self.engage_press_frames > ACM_ENGAGE_TIMEOUT_FRAMES:
          self.engage_press_frames = 0
          if self.engage_press_not_ready:
            self.engage_request_refused = 'notReady'
          elif self.engage_press_low_speed:
            self.engage_request_refused = 'lowSpeed'
