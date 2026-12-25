"""Rivian host engagement. A stock ACM status or a retained permission is not a driver request."""
import math

from opendbc.car import Bus, DT_CTRL, structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.rivian.harness_carstate import SPEED_MISMATCH
from opendbc.car.rivian.harness_controller import ACM_ENGAGE_TIMEOUT_FRAMES
from opendbc.car.rivian.stalk import STALK_MIN_REQUEST_SPEED
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience

from openpilot.selfdrive.car.rivian_steering import SteeringContinuity

Button = structs.CarState.ButtonEvent
DRIVE = structs.CarState.GearShifter.drive
CAN_AGE_NS = 50_000_000
CONTROL_AGE_NS = 100_000_000
ACM_TIMEOUT_NS = int(ACM_ENGAGE_TIMEOUT_FRAMES * DT_CTRL * 1e9)


def moving_in_drive(CS, CP) -> bool:
  minimum = max(STALK_MIN_REQUEST_SPEED, CP.minEnableSpeed)
  return (CS.canValid and not CS.canTimeout and CS.gearShifter == DRIVE and not CS.standstill and
          all(math.isfinite(speed) and speed >= minimum for speed in (CS.vEgoRaw, CS.vEgo)))


def fresh_messages(sm, services, now: int, max_age: int = CONTROL_AGE_NS) -> bool:
  return all(sm.valid[s] and 0 < sm.logMonoTime[s] <= now and now - sm.logMonoTime[s] < max_age for s in services)


class AxisRequest:
  """Allow for the card -> selfdrived -> controlsd round trip, only while still eligible."""
  def __init__(self):
    self.pending = 0
    self.active = False

  def clear(self):
    self.pending = 0
    self.active = False

  def update(self, now, command_time, enabled, moving):
    if self.pending:
      if not moving or not 0 <= now - self.pending < CONTROL_AGE_NS:
        self.pending = 0
      elif enabled and command_time > self.pending:
        self.active = True
        self.pending = 0
    if not enabled:
      self.active = False
    return self.active


class RivianAdmission:
  """Run in card, where both physical stalk frames and the final requests are available."""
  def __init__(self, CI):
    self.CI = CI
    self.long = AxisRequest()
    self.lat = AxisRequest()
    self.continuity = SteeringContinuity(CI.CP)
    self.last_packet = 0
    self.last_status = 0
    self.last_stalk = 0
    self.counter = -1
    self.neutral = False
    self.light_up = False
    self.down = 0
    self.cruise = False
    self.moving = False
    self.denied = False

  def update(self, CS, now: int, ready: bool, can_packets, can_now: int, sm=None):
    # One timestamp per pandad event, shared by every frame inside it. Reject a
    # drain that disagrees with packet time, including across card reads.
    ordered = bool(can_packets)
    for packet_time, _ in can_packets:
      if not self.last_packet < packet_time <= can_now:
        ordered = False
      else:
        self.last_packet = packet_time

    pt = self.CI.can_parsers[Bus.pt]
    cam = self.CI.can_parsers[Bus.cam]
    prop = pt.vl["VDM_PropStatus"]
    stalk = pt.vl_all["VDM_AdasSts"]["VDM_UserAdasRequest"]
    stamp = pt.ts_nanos["VDM_AdasSts"]["VDM_UserAdasRequest"]

    # A drained batch can end in Drive at speed even when a press started in another gear or at rest.
    # Do not infer a new edge from ambiguous batches or the parser's retained values.
    statuses = cam.vl_all["ACM_Status"]["ACM_FeatureStatus"]
    status_time = cam.ts_nanos["ACM_Status"]["ACM_FeatureStatus"]
    # ts_nanos retains the last accepted sample. vl_all must establish exactly one
    # new report and the preceding report must still establish the off state.
    rising = (not self.cruise and statuses == [1] and self.last_status > 0 and
              0 < status_time - self.last_status < CAN_AGE_NS)
    if statuses:
      self.last_status = status_time if ordered and len(statuses) == 1 else 0

    drive = (CS.gearShifter == DRIVE and prop["VDM_Prndl_Request"] in (0, 4) and
             all(g == 4 for g in pt.vl_all["VDM_PropStatus"]["VDM_Prndl_Status"]) and
             all(g in (0, 4) for g in pt.vl_all["VDM_PropStatus"]["VDM_Prndl_Request"]))
    fresh = ordered and all(t > 0 and 0 <= can_now - t < CAN_AGE_NS for t in (
      stamp, pt.ts_nanos["VDM_PropStatus"]["VDM_VehicleSpeed"], pt.ts_nanos["ESP_Status"]["ESP_Vehicle_Speed"],
      pt.ts_nanos["iBESP2"]["iBESP2_BrakePedalApplied"], status_time))
    speed = prop["VDM_VehicleSpeed"] * CV.KPH_TO_MS
    harness = self.CI.CS.harness
    lost = harness is not None and harness.permission_lost
    cruise = CS.cruiseState.enabled
    brake = CS.brakePressed or CS.regenBraking or any(pt.vl_all["iBESP2"]["iBESP2_BrakePedalApplied"])
    cancel = any(b.type == Button.Type.cancel for b in CS.buttonEvents)
    up = any(s in (1, 2) for s in stalk)
    moving = moving_in_drive(CS, self.CI.CP)
    self.continuity.update(CS, self.CI.CC, self.lat.active, moving, now, sm)
    # Without MADS the UI and engagement machine have no cruise-only state.
    independent = self.CI.CP.alternativeExperience & Experience.ENABLE_MADS and (sm is None or sm["carControlSP"].mads.available)
    if self.continuity.releasing and not independent:
      self.denied = True

    # Repeat an off request if a process missed a cancellation or asked after its entry expired.
    if self.denied or (up and (self.cruise or cruise or self.lat.active or self.long.pending or self.lat.pending)):
      if not cancel:
        CS.buttonEvents = [*(b.to_dict() for b in CS.buttonEvents), Button(type="cancel", pressed=True)]
      cancel = True

    if self.continuity.releasing:
      self.lat.clear()
    self.moving = (not self.continuity.releasing and ready and drive and fresh and not lost and not brake and
                   moving and speed >= STALK_MIN_REQUEST_SPEED and
                   abs(speed - CS.vEgoRaw) <= SPEED_MISMATCH and prop["VDM_VehicleSpeedQ"] == 1 and
                   pt.vl["ESP_Status"]["ESP_Vehicle_Speed_Q"] == 1 and pt.vl["iBESP2"]["iBESP2_BrakePedalApplied_Q"] == 1 and
                   len(pt.vl_all["ESP_Status"]["ESP_Vehicle_Speed"]) <= 1 and len(pt.vl_all["VDM_PropStatus"]["VDM_VehicleSpeed"]) <= 1 and
                   len(statuses) <= 1)
    if not drive or lost or cancel or not CS.canValid or CS.canTimeout:
      self.long.clear()
      self.lat.clear()
    if brake or not cruise or any(s != 1 for s in statuses):
      self.long.clear()
      if not self.CI.CP.alternativeExperience & Experience.ENABLE_MADS:
        self.lat.clear()
    if brake and self.CI.CP.alternativeExperience & (Experience.MADS_PAUSE_LATERAL_ON_BRAKE | Experience.MADS_DISENGAGE_LATERAL_ON_BRAKE):
      self.lat.clear()

    radar_blocked = harness is not None and harness.angle and self.CI.CP.openpilotLongitudinalControl and not harness.radar_ready
    can_request = self.moving and not cancel and not radar_blocked and not CS.blockPcmEnable
    self.update_stalk(CS, now, stalk, stamp, cancel, can_request, status_time if rising else 0, can_now)
    if not cancel:
      self.continuity.publish(CS)

  def update_stalk(self, CS, now, stalk, stamp, cancel, can_request, acc_edge, can_now):
    counter = int(self.CI.can_parsers[Bus.pt].vl["VDM_AdasSts"]["VDM_AdasStatus_Counter"])
    cruise = CS.cruiseState.enabled
    request = stalk[0] if len(stalk) == 1 else None
    contiguous = (request is not None and 0 < stamp - self.last_stalk <= CAN_AGE_NS and
                  counter == (self.counter + 1) % 15)
    if stalk:
      self.last_stalk, self.counter = stamp, counter

    # Only a neutral-to-down edge can authorize the next stock ACC rising edge. The response can
    # follow release. Neither holding the stalk nor a second report of ACC extends the deadline.
    if not can_request or (stalk and not contiguous) or any(s not in (0, 3, 4) for s in stalk):
      self.down = 0
    if can_request and contiguous and self.neutral and request in (3, 4) and not self.cruise:
      self.down = stamp
    # Compare the actual packets, not card's processing time or frame order
    # within a packet. A rejected rise must also suppress the down relay.
    admit = cruise and self.down > 0 and 0 < acc_edge - self.down < ACM_TIMEOUT_NS
    if cruise or not 0 <= can_now - self.down < ACM_TIMEOUT_NS:
      self.down = 0
    CS.blockPcmEnable = not admit
    CS.buttonEnable = False
    if admit:
      self.long.pending = now

    # Preserve the port's light-tap, cancellation and neutral timing checks. Recheck motion from
    # contact through release even if the original gear filter treated stock ACC as a session.
    tap = self.moving and not cancel and contiguous and self.light_up and request == 0 and not cruise
    if not self.moving or cruise or stalk:
      self.light_up = self.moving and not cancel and not cruise and contiguous and request == 1 and (self.neutral or self.light_up)
    if not self.moving or stalk:
      self.neutral = self.moving and request == 0 and not cruise
    if any(b.type == Button.Type.lkas and b.pressed for b in CS.buttonEvents):
      if tap:
        self.lat.pending = now
      else:
        CS.buttonEvents = [e.to_dict() for e in CS.buttonEvents if e.type != Button.Type.lkas or not e.pressed]
    if admit and not self.lat.active:
      self.lat.pending = now

    # The torque controller can relay the unfiltered stalk. Check every outgoing copy on both
    # paths, including the case where the ACM already says ACC is on but the host never entered.
    if not (self.down or self.long.active or (can_request and self.long.pending)):
      for msg in self.CI.CS.vdm_adas_status:
        if msg["VDM_UserAdasRequest"] in (3, 4):
          msg["VDM_UserAdasRequest"] = 0
    self.cruise = cruise

  def controls(self, CC, CC_SP, sm, now):
    if not fresh_messages(sm, ("carControl", "carControlSP"), now):
      self.long.clear()
      self.lat.clear()
    enabled = self.long.update(now, sm.logMonoTime["carControl"], CC.enabled, self.moving)
    mads = CC_SP.mads
    lateral = self.lat.update(now, sm.logMonoTime["carControlSP"] if mads.available else sm.logMonoTime["carControl"],
                              mads.active if mads.available else enabled, self.moving)
    CS = self.CI.CS.out
    self.continuity.observe_command(CS, lateral, CC, CC_SP, sm.logMonoTime, now)
    self.denied = (not CS.brakePressed and not CS.regenBraking and
                   ((CC.enabled and self.cruise and not enabled and not self.long.pending) or
                    (CC.latActive and not lateral and not self.lat.pending and not self.continuity.releasing and
                     (mads.active or self.cruise))))
    steer = lateral and not self.continuity.cutoff and not self.continuity.releasing
    if ((CC.latActive and not steer) or
        (not enabled and (CC.enabled or CC.longActive or CC.actuators.accel or CC.cruiseControl.resume))):
      cc = CC.as_builder()
      if not enabled:
        cc.enabled = cc.longActive = cc.cruiseControl.resume = False
        cc.actuators.accel = 0.
        cc.cruiseControl.cancel = cc.cruiseControl.cancel or self.cruise
      if not steer:
        cc.latActive = False
      return cc.as_reader()
    return CC


class RivianControlSession:
  """A new controlsd must see each channel off before accepting a fresh engagement."""
  def __init__(self):
    self.cruise_ready = self.steering_ready = False
    self.cruise = self.steering = False
    self.refused = False

  def update(self, CP, sm, now):
    CS = sm["carState"]
    ss = sm["selfdriveState"]
    mads = sm["selfdriveStateSP"].mads
    fresh = fresh_messages(sm, ("carState", "selfdriveState", "selfdriveStateSP"), now)
    braking = CS.brakePressed or CS.regenBraking
    moving = moving_in_drive(CS, CP) and not braking
    pause = braking and CP.alternativeExperience & (
      Experience.MADS_PAUSE_LATERAL_ON_BRAKE | Experience.MADS_DISENGAGE_LATERAL_ON_BRAKE)
    cruise_allowed = self.cruise or (self.cruise_ready and moving)
    steering_allowed = self.steering or (self.steering_ready and moving)

    # A brake on entry rejects cruise. During an established session a brake
    # ends cruise normally and can leave keep-steering active while state catches up.
    self.refused = (not fresh or
                    (ss.enabled and CS.cruiseState.enabled and not cruise_allowed and (not braking or self.cruise_ready)) or
                    (mads.available and mads.active and not pause and not steering_allowed))
    if self.refused or not CS.canValid or CS.canTimeout or CS.gearShifter != DRIVE or any(b.type == Button.Type.cancel for b in CS.buttonEvents):
      self.cruise_ready = self.steering_ready = False
      self.cruise = self.steering = False
      return

    self.cruise = ss.enabled and CS.cruiseState.enabled and not braking and cruise_allowed
    self.cruise_ready = not ss.enabled
    if mads.available:
      self.steering = not pause and mads.enabled and mads.active and steering_allowed
      self.steering_ready = not mads.enabled
    else:
      self.steering = self.cruise
      self.steering_ready = False
