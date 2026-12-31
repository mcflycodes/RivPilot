"""Mirror physical Panda permission edges. Engagement belongs to sunnypilot's MADS."""
from opendbc.car import structs
from opendbc.car.rivian.stalk import ACM_ENGAGE_WINDOW_NS, STALK_FRAME_GAP_NS, STALK_MIN_REQUEST_SPEED
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience


REARM_NEUTRAL_NS = 750_000_000
DOWN_NEUTRAL_REARM_NS = 250_000_000
UP_CLICK_WINDOW_NS = 1_000_000_000


class LateralGrant:
  def __init__(self, CP):
    self.CP = CP
    self.granted = False
    self.blocked = False
    self.cruise = False
    self.armed = False
    self.pending = False
    self.cancel = False
    self.require_down = False
    self.session = False
    self.controls_engaged = False
    self.resume_only = False
    self.wait_neutral = False
    self.neutral_since: int | None = None
    self.press_time = 0
    self.last_time = 0
    self.counter = -1
    self.acm_cancel = False
    self.reject_late_acc = False
    self.lateral_suppressed = False
    self.last_request = 0
    self.down_detent = 0
    self.down_one_needs_neutral = False
    self.through_first_detent = False
    self.down_one_release_ns: int | None = None
    self.steering_off = False
    self.down_request_ns: int | None = None
    self.down_two_held_ns: int | None = None
    self.relay_requests: list[int] = []

  @property
  def enabled(self):
    # Set by card after constructing the interface.
    return bool(self.CP.alternativeExperience & Experience.ENABLE_MADS)

  @property
  def staged(self):
    return bool(self.CP.alternativeExperience & Experience.RIVIAN_STAGED_STALK)

  def update(self, cs, messages, timestamp, gear_operation, lost, lateral_speed_ready=False, *, now_nanos=None):
    if self.staged:
      return self.update_staged(cs, messages, timestamp, gear_operation, lost, lateral_speed_ready,
                                timestamp if now_nanos is None else now_nanos)

    cruise = cs.cruiseState.enabled
    rising = cruise and not self.cruise
    off = not cruise and not self.cruise
    self.cruise = cruise

    brake = cs.brakePressed and self.CP.alternativeExperience & Experience.MADS_DISENGAGE_LATERAL_ON_BRAKE
    pause = cs.brakePressed and self.CP.alternativeExperience & Experience.MADS_PAUSE_LATERAL_ON_BRAKE
    eligible = self.enabled and off and not gear_operation and not brake and not pause and not lost
    engage = False
    # Use actual MADS feedback, including pauses. A permission can outlive a denied entry.
    # Repeat off until both the ACM and controls have caught up. The two
    # state machines may observe different carState publications.
    cancel = self.cancel and not rising and (cruise or self.session)
    if self.pending and self.session and self.granted:
      cancel = self.wait_neutral = True
      self.neutral_since = None
    if not eligible:
      self.pending = self.armed = False
    if messages:
      fresh = 0 < timestamp - self.last_time <= 50_000_000
      self.last_time = timestamp
      for msg in messages:
        counter = int(msg["VDM_AdasStatus_Counter"])
        request = int(msg["VDM_UserAdasRequest"])
        if not fresh or counter != (self.counter + 1) % 15 or counter == 15:
          self.armed = self.pending = False
          self.neutral_since = None
        self.counter = counter
        # Only contiguous, counter-checked neutral frames count. Never infer
        # neutral from silence or delay a down request.
        if self.wait_neutral:
          if self.neutral_since is not None and timestamp - self.neutral_since >= REARM_NEUTRAL_NS:
            self.wait_neutral = False
          if request != 0:
            self.neutral_since = None
          elif self.neutral_since is None:
            self.neutral_since = timestamp
        # Cancel on contact, even across missing frames. Only a continuous light
        # press returning to neutral can engage. Bound it below Panda heartbeat expiry.
        if request in (1, 2):
          if not off or self.session or (gear_operation and self.granted):
            cancel = self.wait_neutral = True
            self.neutral_since = None
          light = request == 1 and (self.armed or self.pending)
          cancel |= self.enabled and not gear_operation and not self.wait_neutral and (not light or engage)
          self.require_down |= cancel
          if self.armed:
            self.press_time = timestamp
            self.pending = eligible and not cancel and not self.wait_neutral
          self.pending &= request == 1 and not cancel
        else:
          if request in (3, 4) and not gear_operation and not cancel:
            self.require_down = False
          engage |= self.pending and request == 0 and timestamp - self.press_time < UP_CLICK_WINDOW_NS
          self.pending = False
        self.armed = not cruise and not gear_operation and not lost and request == 0
    # A delayed or bouncing ACM status after cancel is not a new engagement.
    cancel |= cruise and self.require_down
    self.cancel = cancel
    cs.blockPcmEnable = cancel
    if lost and self.enabled:
      report = self.granted or (cruise and not self.blocked)
      self.granted = False
      self.blocked = True
      return [structs.CarState.ButtonEvent(type="lkas", pressed=False)] if report else []
    if cancel:
      self.pending = False
      self.granted = False
      return [structs.CarState.ButtonEvent(type="cancel", pressed=True)]
    if not self.enabled:
      return []
    if brake:
      self.granted = False
    elif rising or engage:
      self.granted = True
      self.blocked = False
    return [structs.CarState.ButtonEvent(type="lkas", pressed=True)] if engage else []

  def update_staged(self, cs, messages, timestamp, gear_operation, lost, lateral_speed_ready, now_nanos):
    cruise = cs.cruiseState.enabled
    rising = cruise and not self.cruise
    self.cruise = cruise
    cancel = self.cancel and (cruise or self.session)
    eligible = not (gear_operation or lost or cs.brakePressed)
    resume_eligible = eligible and cruise and self.controls_engaged and self.granted and not cs.regenBraking and not cancel
    stalk_expired = self.last_time != 0 and now_nanos - self.last_time > STALK_FRAME_GAP_NS
    if self.resume_only and (not resume_eligible or stalk_expired):
      self.resume_only = False
      self.down_detent = 0
    moving = min(cs.vEgoRaw, cs.vEgo) >= STALK_MIN_REQUEST_SPEED
    engage = False
    self.relay_requests = []

    if not eligible:
      self.reject_late_acc |= self.down_request_ns is not None
      self.pending = False
      self.down_detent = 0
      self.through_first_detent = False
      self.down_one_release_ns = self.down_request_ns = self.down_two_held_ns = None
    elif not moving:
      self.pending = False
    fresh = 0 < timestamp - self.last_time <= STALK_FRAME_GAP_NS
    if messages:
      self.last_time = timestamp
    for msg in messages:
      counter = int(msg["VDM_AdasStatus_Counter"])
      request = int(msg["VDM_UserAdasRequest"])
      if not fresh or counter != (self.counter + 1) % 15 or counter == 15:
        self.down_one_needs_neutral |= self.counter != -1
        self.armed = self.pending = False
        self.down_detent = 0
        self.through_first_detent = False
        self.down_one_release_ns = self.down_two_held_ns = None
        self.resume_only = False
        self.neutral_since = None
      self.counter = counter

      if self.neutral_since is not None and timestamp - self.neutral_since >= REARM_NEUTRAL_NS:
        self.wait_neutral = False
      down_one_ready = (not self.down_one_needs_neutral or
                        (self.neutral_since is not None and timestamp - self.neutral_since >= DOWN_NEUTRAL_REARM_NS))
      valid_neutral = request == 0 and counter != 15 and not gear_operation and not lost
      if valid_neutral:
        if self.neutral_since is None:
          self.neutral_since = timestamp
      else:
        self.neutral_since = None
        self.down_one_needs_neutral = True
      if request != 4:
        self.down_two_held_ns = None
        if self.resume_only:
          self.resume_only = False
          self.down_detent = 0

      if request == 0:
        self.lateral_suppressed = False
      elif not lateral_speed_ready or gear_operation:
        self.lateral_suppressed = True
      lateral_eligible = eligible and lateral_speed_ready and not self.lateral_suppressed
      new_down_two = request == 4 and self.last_request != 4
      self.last_request = request

      relay = 0
      if request == 2:
        cancel = self.wait_neutral = self.require_down = True
        self.reject_late_acc = False
        self.down_one_release_ns = self.down_request_ns = None
        self.pending = False
        self.down_detent = 0
        relay = 2
      elif request == 1:
        if self.armed and lateral_eligible and moving and not cancel and not self.wait_neutral:
          self.pending = True
          self.press_time = timestamp
          self.steering_off = False
          self.down_one_release_ns = None
        self.down_detent = 0
      elif request == 0:
        engage |= self.pending and eligible and timestamp - self.press_time < UP_CLICK_WINDOW_NS
        if self.down_detent == 3:
          engage = False
          self.down_one_release_ns = timestamp
        self.pending = False
        self.down_detent = 0
      else:
        self.pending = False
        if request not in (3, 4):
          self.down_detent = 0
        elif eligible and not cancel:
          if request == 3 and self.armed and down_one_ready and not self.wait_neutral and (cruise or moving):
            self.require_down = self.reject_late_acc = False
            self.down_request_ns = None
            self.down_detent = 3
          if new_down_two and (self.armed or self.through_first_detent):
            if lateral_eligible:
              self.require_down = self.reject_late_acc = self.steering_off = False
              self.down_detent = 4
              self.down_one_release_ns = None
              self.down_two_held_ns = timestamp
              self.down_request_ns = timestamp
            elif not lateral_speed_ready and resume_eligible:
              # Below the lateral floor this gesture can resume existing ACC with steering already active.
              self.resume_only = True
              self.down_detent = 4
              self.down_one_release_ns = self.down_request_ns = None
          if request == self.down_detent:
            relay = request
      if new_down_two and not lateral_eligible and not self.resume_only:
        self.reject_late_acc |= self.down_request_ns is not None
        self.down_request_ns = None
        self.down_detent = 0
        relay = 0
        if cruise and not self.session and not lateral_speed_ready and eligible and not cancel and (self.armed or self.through_first_detent):
          cs.carNotReady = True
      self.relay_requests.append(relay)
      # Keep a pass through 3 responsive for 4, even when 3 itself cannot relay.
      self.through_first_detent = request == 3 and eligible and not cancel and (self.armed or self.through_first_detent)
      self.armed = valid_neutral

    if self.down_one_release_ns is not None:
      if timestamp - self.down_one_release_ns > ACM_ENGAGE_WINDOW_NS or cancel:
        self.down_one_release_ns = None
      elif cruise:
        self.steering_off = True
        self.down_one_release_ns = None
    if self.down_request_ns is not None:
      if timestamp - self.down_request_ns > ACM_ENGAGE_WINDOW_NS or (cruise and not lateral_speed_ready):
        cs.carNotReady = True
        self.reject_late_acc = True
        self.down_request_ns = None
        self.down_detent = 0
        self.down_two_held_ns = None
        self.relay_requests = [0 if request == 4 else request for request in self.relay_requests]
      elif cancel:
        self.down_request_ns = None
      elif cruise and messages:
        engage = True
        self.down_request_ns = None

    self.cancel = cancel or (cruise and self.require_down)
    # A late ACM acknowledgment belongs to the expired request. Cancel ACC without sending a MADS cancel event.
    self.acm_cancel = cruise and self.reject_late_acc
    cs.blockPcmEnable = self.cancel or self.acm_cancel
    if lost:
      report = self.granted or (cruise and not self.blocked)
      self.granted = False
      self.blocked = True
      self.steering_off = False
      return [structs.CarState.ButtonEvent(type="lkas", pressed=False)] if report else []
    if self.cancel:
      self.granted = self.steering_off = False
      return [structs.CarState.ButtonEvent(type="cancel", pressed=True)]
    if rising:
      self.blocked = False
    if cs.brakePressed and self.CP.alternativeExperience & Experience.MADS_DISENGAGE_LATERAL_ON_BRAKE:
      self.granted = False
    if engage:
      self.granted = True
      self.blocked = self.steering_off = False
      return [structs.CarState.ButtonEvent(type="lkas", pressed=True)]
    if self.steering_off:
      self.granted = False
      # Keep driver-selected steering off distinct from lkas release on permission loss.
      if self.session and not cs.steeringDisengage:
        return [structs.CarState.ButtonEvent(type="altButton2", pressed=True)]
      self.steering_off = False
    return []

  def allows(self, cs):
    paused = cs.brakePressed and self.CP.alternativeExperience & Experience.MADS_PAUSE_LATERAL_ON_BRAKE
    return self.granted and (self.staged or not self.pending) and not paused
