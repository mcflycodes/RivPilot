"""RivPilot: CarState additions for the angle harness and longitudinal kit, independently detected."""
import math
from collections import deque

from opendbc.can import CANParser
from opendbc.car import Bus, structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.rivian.lateral_grant import LateralGrant
from opendbc.car.rivian.stalk import ACC_MIN_ENGAGE_SPEED, DOWN_TWO_HOLD_FRAMES, LATERAL_ENGAGE_MIN_SPEED_MS, LATERAL_SPEED_SAMPLES, StalkRequestFilter
from opendbc.car.rivian.values import DBC, RivianFlags, SCROLL_PROFILE_UP_BUTTON, SCROLL_PROFILE_DOWN_BUTTON
from opendbc.car.rivian.acc_fault_recorder import AccFaultRecorder
from opendbc.car.rivian.torque_rt import LONG_REFUSED_CYCLES, TORQUE_PROBE, refused_torque_parser
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP

ButtonType = structs.CarState.ButtonEvent.Type

# EPAS torque-overlay fault (ToiFlt) held this long while the angle channel is not steering: the EPAS is ignoring our
# torque requests. Debounced so a single-frame glitch does not drop lateral, and so a latch the controller clears
# (within a few frames) does not flash the warning.
TOI_FAULT_FRAMES = 30  # 0.3 s at 100 Hz

MAX_SET_SPEED = 85 * CV.MPH_TO_MS
CANCEL_STEERING_ECHO_NS = 25_000_000  # two 100 Hz TX cycles plus scheduling margin

# The panda ends steering when its two speed sources are more than 2 m/s apart. A little less here, so the
# controller has stopped asking by then.
SPEED_MISMATCH = 1.95
MIN_SET_SPEED = ACC_MIN_ENGAGE_SPEED

# The factory blind spot indicator is forwarded on bus 1 by the longitudinal upgrade. Once it has been seen, a
# forward that stops for this long reads as "something is there" on both sides, so a lane change is not started
# on a signal that has gone quiet.
BSM_TIMEOUT_NS = 500_000_000

# The steering wheel buttons are forwarded on bus 1 at 20 Hz. A forward that has been quiet this long is not a
# held button: the last frame seen says nothing about the wheel any more.
WHEEL_BUTTONS_TIMEOUT_NS = 250_000_000
SCROLL_MAX_STEP = 5


class HarnessCarState:
  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP):
    self.CP = CP
    self.long_harness = bool(CP_SP.flags & RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE)
    self.angle = bool(CP.flags & RivianFlags.ANGLE_HARNESS)
    self.stalk_down_counter = 0
    self.radar_ready = False

    # read by the controller
    self.hands_on_level = 0
    self.eac_status = 0
    self.eac_error_code = 0
    # not 0 while the ACM is not ready to take ACC (e.g. shortly after the truck wakes)
    self.acm_fault_supervisor_state = 0
    # EPAS torque-overlay fault as reported this frame; the controller releases the torque request to clear it
    self.toi_fault = False
    # the panda refused a torque frame this update (its echo comes back on bus 192)
    self.torque_tx_refused = False
    self.torque_probe_sent = False  # set by the controller: its probe after a refused torque frame went out lately
    self.long_refused_cycles = 0    # cycles in a row in which the panda refused an acceleration request
    # EPAS taking torque (ToiActive); the controller releases the torque request when it stops without a ToiFlt
    self.toi_active = False
    # set by the controller: the EPAS has been ignoring our torque and releasing the request did not bring it back
    self.toi_dropout_warn = False
    self.toi_fault_frames = 0

    # the ACC stalk is also the gear selector
    self.stalk_filter = StalkRequestFilter()
    self.lateral_speeds = deque([0.0] * LATERAL_SPEED_SAMPLES, maxlen=LATERAL_SPEED_SAMPLES)
    self.grant = LateralGrant(CP)
    self.stalk_gear_operation = False
    self.filtered_stalk_request = 0
    self.acc_fault_recorder = AccFaultRecorder()
    self.permission_lost = False
    self.transport_lost = False
    self.last_physical_stalk = 0
    self.steering_cancel_ns: int | None = None
    self._bus_was_valid = False

    # set speed kept here: the ACM's own set speed is not on the bus
    self.set_speed = MIN_SET_SPEED
    self.increase_button = False
    self.decrease_button = False
    self.last_buttons_ns = 0
    self.increase_counter = 0
    self.decrease_counter = 0
    self.right_scroll_prev: int | None = None
    # Until a fresh frame shows a button released, a press of it is not taken: at startup, and after the forward
    # went quiet, a "pressed" frame may be the tail of a press that began unseen.
    self.increase_needs_release = True
    self.decrease_needs_release = True

    # Rivian Resume: hold the stalk fully down to return to the last set speed. Off unless the host turns it on.
    self.resume_enabled = False
    self.last_active_set_speed: float | None = None
    self._prev_cruise_enabled = False
    self._resume_eligible = False
    self._resume_acc_counter = 0
    self.resume_only_ready = False
    self._prev_stalk_down2 = False
    self._prev_stalk_down = False
    self._frames_since_acc_on = 0

    self.bsm_seen = False

  @staticmethod
  def get_can_parsers(CP: structs.CarParams, CP_SP: structs.CarParamsSP) -> dict:
    parsers = {Bus.main: refused_torque_parser(DBC[CP.carFingerprint][Bus.pt])} if CP.flags & RivianFlags.ANGLE_HARNESS else {}
    if CP_SP.flags & RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE:
      # NaN frequency: these forwards do not count towards canValid. Freshness is judged where each is read:
      # the buttons in update_set_speed(), the blind spot indicator in update_bsm().
      parsers[Bus.alt] = CANParser(DBC[CP.carFingerprint][Bus.alt], [("WheelButtons_Fwd", math.nan), ("BSM_BlindSpotIndicator_Fwd", math.nan)], 1)
    return parsers

  def update(self, vdm_adas_status: list[dict], ret: structs.CarState, can_parsers) -> list[dict]:
    """Runs at the end of the upstream CarState.update. Returns the VDM_AdasSts frames to relay to the ACM."""
    cp = can_parsers[Bus.pt]
    cp_cam = can_parsers[Bus.cam]

    # Keep physical detents for cancellation even when the gear filter suppresses the relay.
    physical_stalk = vdm_adas_status
    if self.angle:
      self.acc_fault_recorder.update(ret, cp, cp_cam)
      self.update_steering(ret, cp)
      self.acm_fault_supervisor_state = int(cp_cam.vl["ACM_Status"]["ACM_FaultSupervisorState"])
      ignore_steering_echo = False
      if self.grant.staged:
        ts = cp.ts_nanos["VDM_AdasSts"]["VDM_UserAdasRequest"]
        for msg in physical_stalk:
          request = int(msg["VDM_UserAdasRequest"])
          if request == 2 and self.last_physical_stalk != 2 and (self.grant.session or self.grant.cruise) and not self.grant.cancel:
            self.steering_cancel_ns = ts
          self.last_physical_stalk = request
        ignore_steering_echo = (self.steering_cancel_ns is not None and
                                0 <= cp._last_update_nanos - self.steering_cancel_ns <= CANCEL_STEERING_ECHO_NS)
      # NO_OUTPUT echoes idle frames too. Either an active bit or torque is a request.
      refused = can_parsers[Bus.main].vl_all["ACM_lkaHbaCmd"]
      self.torque_tx_refused = not ignore_steering_echo and (any(refused["ACM_lkaActToi"]) or any(refused["ACM_lkaStrToqReq"]))
      vdm_adas_status = self.filter_stalk_requests(vdm_adas_status, ret, cp)
      self.permission_lost = self.lateral_permission_lost(ret, cp, can_parsers[Bus.main], ignore_steering_echo) or self.transport_lost
      self.transport_lost = False
    button_events = []
    if self.angle:
      timestamp = cp.ts_nanos["VDM_AdasSts"]["VDM_UserAdasRequest"]
      if self.grant.staged:
        # Match the minimum of six raw ESP samples Panda uses for a new lateral request.
        self.lateral_speeds.extend(speed * CV.KPH_TO_MS for speed in cp.vl_all["ESP_Status"]["ESP_Vehicle_Speed"])
      lateral_speed_ready = min(self.lateral_speeds) >= LATERAL_ENGAGE_MIN_SPEED_MS
      button_events += self.grant.update(ret, physical_stalk, timestamp, self.stalk_gear_operation, self.permission_lost, lateral_speed_ready,
                                         now_nanos=cp._last_update_nanos)
      if self.grant.staged:
        vdm_adas_status = [dict(msg, VDM_UserAdasRequest=request if msg["VDM_UserAdasRequest"] else 0)
                           for msg, request in zip(vdm_adas_status, self.grant.relay_requests, strict=True)]
    # Only the set-speed and resume counters bridge short gaps. Never synthesize a relay or a gesture.
    if vdm_adas_status:
      self.filtered_stalk_request = int(vdm_adas_status[-1]["VDM_UserAdasRequest"])
    elif self.stalk_gear_operation or cp._last_update_nanos - cp.ts_nanos["VDM_AdasSts"]["VDM_UserAdasRequest"] >= 50_000_000:
      self.filtered_stalk_request = 0
    if self.long_harness:
      cp_park = can_parsers[Bus.alt]
      if self.CP.openpilotLongitudinalControl:
        button_events += self.update_set_speed(ret, cp_park, can_parsers[Bus.adas])
      self.update_bsm(ret, cp_park)
    ret.buttonEvents = button_events

    return vdm_adas_status

  def lateral_permission_lost(self, ret: structs.CarState, cp, cp_refused, ignore_steering_echo=False) -> bool:
    """The panda has taken its permissions back, or will on the frames just read (safety.h). Each of these ends
    its permission for ACC as well as the one for steering without ACC, or shows it refusing already."""
    # it refused a frame that asked for angle steering: the request itself, or the status that unlocks it
    refused = (any(v != 0 for v in cp_refused.vl_all["ACM_SteeringControl"]["ACM_EacEnabled"]) or
               any(v == 2 for v in cp_refused.vl_all["ACM_Status"]["ACM_FeatureStatus"]))
    # it refused torque requests while steering on that permission alone
    torque_refused = self.torque_tx_refused and not ret.cruiseState.enabled
    # With ACC on a refused torque frame is the torque limiter's business first: the controller starts again
    # from a request so small that the panda takes it whatever its limits say (TORQUE_PROBE).
    # It refused that one too: it has no permission to steer.
    refused_torque = cp_refused.vl_all["ACM_lkaHbaCmd"]
    probe_refused = self.torque_probe_sent and any(
      abs(torque) == TORQUE_PROBE and active != 0
      for torque, active in zip(refused_torque["ACM_lkaStrToqReq"], refused_torque["ACM_lkaActToi"], strict=True))
    # the two speed sources the angle limits go by disagree
    vdm_speed = cp.vl["VDM_PropStatus"]["VDM_VehicleSpeed"] * CV.KPH_TO_MS
    speed_mismatch = abs(vdm_speed - ret.vEgoRaw) > SPEED_MISMATCH
    # a checked message is missing or invalid. Not before the bus has been valid once: at start it is not yet
    self._bus_was_valid = self._bus_was_valid or cp.can_valid
    # It refused acceleration requests the car port would still make now (LONG_REFUSED_CYCLES).
    # Steering may be asking for nothing it could refuse: on the torque channel, at zero torque.
    long_refused = (any(v != 0 for v in cp_refused.vl_all["ACM_longitudinalRequest"]["ACM_AccelerationRequest"]) and
                    ret.cruiseState.enabled and not ret.gasPressed and not ret.brakePressed)
    self.long_refused_cycles = self.long_refused_cycles + 1 if long_refused else 0
    long_lost = self.long_refused_cycles >= LONG_REFUSED_CYCLES
    return ((not ignore_steering_echo and (refused or torque_refused or probe_refused)) or long_lost or speed_mismatch or
            (self._bus_was_valid and not cp.can_valid))

  def update_steering(self, ret: structs.CarState, cp) -> None:
    self.hands_on_level = int(cp.vl["EPAS_SystemStatus"]["EPAS_HandsOnLevel"])
    self.eac_status = int(cp.vl["EPAS_AdasStatus"]["EPAS_EacStatus"])
    self.eac_error_code = int(cp.vl["EPAS_AdasStatus"]["EPAS_EacErrorCode"])
    self.toi_fault = cp.vl["EPAS_SystemStatus"]["H_CAN_EPSS_ToiFlt"] != 0
    self.toi_active = cp.vl["EPAS_SystemStatus"]["H_CAN_EPSS_ToiActive"] != 0

    # Report a latched ToiFlt only once it persists, and not while the angle channel is steering (the torque
    # overlay is not in use then). Upstream reports it at once, which on this harness would drop lateral on
    # faults the controller clears within a few frames.
    toi_fault = self.toi_fault and self.eac_status != 2
    self.toi_fault_frames = self.toi_fault_frames + 1 if toi_fault else 0
    toi_fault_persists = self.toi_fault_frames > TOI_FAULT_FRAMES or self.toi_dropout_warn

    # The EAC shows error codes while it is not steering on this harness, so only fault while it is active.
    ret.steerFaultPermanent = self.eac_status == 4
    ret.steerFaultTemporary = (self.eac_status == 2 and self.eac_error_code != 0) or toi_fault_persists
    # the EPAS reports a dedicated error when the driver overrides the angle steering request
    ret.steeringDisengage = self.eac_status == 2 and self.eac_error_code == 12  # EPAS_Hands_On_Detn_Err

  def filter_stalk_requests(self, vdm_adas_status: list[dict], ret: structs.CarState, cp) -> list[dict]:
    prndl_request = int(cp.vl["VDM_PropStatus"]["VDM_Prndl_Request"])
    filtered = []
    rejected_in_batch = False
    # Keep every counter-bearing frame, including batches; neutralize only the ADAS request on the copy
    # relayed to the ACM. The gear selection itself is never touched.
    for msg in vdm_adas_status:
      request = self.stalk_filter.update(int(msg["VDM_UserAdasRequest"]), ret, prndl_request, staged=self.grant.staged)
      rejected_in_batch |= msg["VDM_UserAdasRequest"] != 0 and request == 0
      filtered.append(dict(msg, VDM_UserAdasRequest=request))
    self.stalk_gear_operation = self.stalk_filter.gear_operation or rejected_in_batch
    if self.stalk_gear_operation:
      self._resume_eligible = False
      self._resume_acc_counter = 0
    return filtered

  def update_set_speed(self, ret: structs.CarState, cp_park, cp_adas) -> list:
    button_events = []
    prev_increase_button = self.increase_button
    prev_decrease_button = self.decrease_button

    # Only a frame that just arrived counts. The parser keeps the last values for good, so a forward that stops
    # in the middle of a press would otherwise read as that button held down from then on.
    last_seen = cp_park.ts_nanos["WheelButtons_Fwd"]["RightButton_RightClick"]
    fresh = last_seen > 0 and 0 <= cp_park._last_update_nanos - last_seen <= WHEEL_BUTTONS_TIMEOUT_NS
    buttons = cp_park.vl["WheelButtons_Fwd"]
    received = last_seen > self.last_buttons_ns and bool(cp_park.vl_all["WheelButtons_Fwd"]["RightButton_RightClick"])
    if received and last_seen - self.last_buttons_ns > WHEEL_BUTTONS_TIMEOUT_NS:
      self.increase_needs_release = self.decrease_needs_release = True
    if fresh and not received:
      # Keep sunnypilot's 100 Hz hold timing, but only a new sample can issue a repeat.
      self.increase_counter += int(self.increase_button)
      self.decrease_counter += int(self.decrease_button)
      return self.update_cruise(ret, button_events)

    self.last_buttons_ns = last_seen

    if fresh and received:
      # The wheel holds its position between detents. Use every fresh sample in arrival order.
      for sample in cp_park.vl_all["WheelButtons_Fwd"]["RightButton_Scroll"]:
        position = int(sample)
        previous = self.right_scroll_prev
        self.right_scroll_prev = position
        if previous is None:
          continue
        step = (position - previous + 128) % 256 - 128
        if 0 < abs(step) <= SCROLL_MAX_STEP:
          button_type = SCROLL_PROFILE_UP_BUTTON if step > 0 else SCROLL_PROFILE_DOWN_BUTTON
          button_events.extend(structs.CarState.ButtonEvent(pressed=False, type=button_type) for _ in range(abs(step)))

    increase = fresh and buttons["RightButton_RightClick"] == 2
    decrease = fresh and buttons["RightButton_LeftClick"] == 2
    self.increase_needs_release = not fresh or (self.increase_needs_release and increase)
    self.decrease_needs_release = not fresh or (self.decrease_needs_release and decrease)
    self.increase_button = increase and not self.increase_needs_release
    self.decrease_button = decrease and not self.decrease_needs_release
    self.increase_counter = self.increase_counter + 1 if self.increase_button else 0
    self.decrease_counter = self.decrease_counter + 1 if self.decrease_button else 0

    metric = cp_adas.vl["Cluster"]["Cluster_Unit"] == 0
    conversion = CV.KPH_TO_MS if metric else CV.MPH_TO_MS
    long_press_step = 10.0 if metric else 5.0
    set_speed_converted = self.set_speed * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH)

    if self.increase_button:
      if self.increase_counter >= 66:
        self.increase_counter %= 66
        self.set_speed = (int(math.ceil((set_speed_converted + 1) / long_press_step)) * long_press_step) * conversion
      elif not prev_increase_button:
        self.set_speed += conversion

    if self.decrease_button:
      if self.decrease_counter >= 66:
        self.decrease_counter %= 66
        self.set_speed = (int(math.floor((set_speed_converted - 1) / long_press_step)) * long_press_step) * conversion
      elif not prev_decrease_button:
        self.set_speed -= conversion

    return self.update_cruise(ret, button_events)

  def update_cruise(self, ret, button_events):
    # VDM_UserAdasRequest: 0=IDLE, 1=UP_1, 2=UP_2, 3=DOWN_1, 4=DOWN_2
    stalk_down2 = self.filtered_stalk_request == 4
    stalk_down = self.filtered_stalk_request in (3, 4)

    if not self.resume_enabled:
      self._resume_eligible = False
      self.last_active_set_speed = None
    else:
      # remember the set speed when ACC drops out, before it is reset to the current speed below
      if self._prev_cruise_enabled and not ret.cruiseState.enabled:
        self.last_active_set_speed = self.set_speed
        self._resume_eligible = False
        self._resume_acc_counter = 0

      # arm on ACC coming on with the stalk fully down,
      if not self._prev_cruise_enabled and ret.cruiseState.enabled and stalk_down2:
        self._resume_eligible = True
      # or on the stalk reaching fully down just after ACC came on (it passes through the first detent),
      elif (ret.cruiseState.enabled and not self._prev_stalk_down2 and stalk_down2
            and not self._resume_eligible and self._frames_since_acc_on < 10):
        self._resume_eligible = True
      # or on a full press in stop and go, while ACC has stayed on below its minimum set speed
      elif (ret.cruiseState.enabled and not self._prev_stalk_down2 and stalk_down2
            and (self.grant.resume_only or ret.vEgoCluster < MIN_SET_SPEED) and not self._resume_eligible):
        self._resume_eligible = True

      # A hold let go before it completed is over. Without this the next full press, however much later in the
      # same ACC session, would count as the rest of it.
      if self._prev_stalk_down2 and not stalk_down2:
        self._resume_eligible = False

    if not ret.cruiseState.enabled:
      self.set_speed = ret.vEgoCluster

    self.stalk_down_counter = self.stalk_down_counter + 1 if stalk_down else 0
    # Keep sunnypilot's half-second hold on torque vehicles.
    raise_speed = (stalk_down and not self._prev_stalk_down) if self.angle else self.stalk_down_counter == 50
    if self.grant.staged:
      raise_speed = ret.cruiseState.enabled and not self._prev_cruise_enabled
    if raise_speed and not self._resume_eligible:
      # like the stock ACC: a stalk press brings the set speed up to the current speed, never down
      self.set_speed = max(self.set_speed, ret.vEgoCluster)

    self._prev_cruise_enabled = ret.cruiseState.enabled
    self._prev_stalk_down2 = stalk_down2
    self._prev_stalk_down = stalk_down
    self._frames_since_acc_on = (self._frames_since_acc_on + 1) if ret.cruiseState.enabled else 0

    # Resume: the stalk held fully down for half a second with ACC on, after arming
    # In staged mode count from physical contact, including frames waiting for the ACM to report ACC on.
    waiting_for_acc = self.grant.staged and not ret.cruiseState.enabled and self.grant.down_request_ns is not None
    if self.resume_enabled and stalk_down2 and ((self._resume_eligible and ret.cruiseState.enabled) or waiting_for_acc):
      self._resume_acc_counter += 1
    else:
      self._resume_acc_counter = 0

    hold_completed = self._resume_acc_counter == DOWN_TWO_HOLD_FRAMES
    self.resume_only_ready = self.grant.resume_only and (self.resume_only_ready or hold_completed)
    if hold_completed and self._resume_eligible and self.last_active_set_speed is not None:
      self.set_speed = self.last_active_set_speed
      # forget it, so a later hold in the same ACC session cannot resume to a stale speed
      self.last_active_set_speed = None
      self._resume_eligible = False
      self._resume_acc_counter = 0

    self.set_speed = max(MIN_SET_SPEED, min(self.set_speed, MAX_SET_SPEED))
    ret.cruiseState.speed = self.set_speed
    return button_events

  def update_bsm(self, ret: structs.CarState, cp_park) -> None:
    last_seen = cp_park.ts_nanos["BSM_BlindSpotIndicator_Fwd"]["BSM_BlindSpotIndicator_Left"]
    self.bsm_seen = self.bsm_seen or last_seen > 0
    if not self.bsm_seen:
      return
    fresh = 0 <= cp_park._last_update_nanos - last_seen <= BSM_TIMEOUT_NS
    ret.leftBlindspot = not fresh or cp_park.vl["BSM_BlindSpotIndicator_Fwd"]["BSM_BlindSpotIndicator_Left"] != 0
    ret.rightBlindspot = not fresh or cp_park.vl["BSM_BlindSpotIndicator_Fwd"]["BSM_BlindSpotIndicator_Right"] != 0
