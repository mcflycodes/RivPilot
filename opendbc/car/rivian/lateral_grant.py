"""Mirror physical Panda permission edges. Engagement belongs to sunnypilot's MADS."""
from opendbc.car import structs
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience


REARM_NEUTRAL_NS = 750_000_000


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
    self.wait_neutral = False
    self.neutral_since: int | None = None
    self.press_time = 0
    self.last_time = 0
    self.counter = -1

  @property
  def enabled(self):
    # Set by card after constructing the interface.
    return bool(self.CP.alternativeExperience & Experience.ENABLE_MADS)

  def update(self, cs, messages, timestamp, gear_operation, lost):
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
          engage |= self.pending and request == 0 and timestamp - self.press_time < 1_000_000_000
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

  def allows(self, cs):
    paused = cs.brakePressed and self.CP.alternativeExperience & Experience.MADS_PAUSE_LATERAL_ON_BRAKE
    return self.granted and not self.pending and not paused
