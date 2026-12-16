"""Mirror physical Panda permission edges. Engagement belongs to sunnypilot's MADS."""
from opendbc.car import structs
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience


class LateralGrant:
  def __init__(self, CP):
    self.CP = CP
    self.granted = False
    self.blocked = False
    self.cruise = False
    self.armed = False
    self.pending = False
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
    if not self.enabled:
      return []

    brake = cs.brakePressed and self.CP.alternativeExperience & Experience.MADS_DISENGAGE_LATERAL_ON_BRAKE
    pause = cs.brakePressed and self.CP.alternativeExperience & Experience.MADS_PAUSE_LATERAL_ON_BRAKE
    eligible = off and not gear_operation and not brake and not pause and not lost
    toggle = False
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
        self.counter = counter
        # AdventurePilot's one-sample confirmation distinguishes a tap from travel to up-two.
        toggle |= self.pending and request in (0, 1)
        self.pending = eligible and self.armed and request == 1
        self.armed = not cruise and not gear_operation and not lost and request == 0
    if lost:
      report = self.granted or (cruise and not self.blocked)
      self.granted = False
      self.blocked = True
      return [structs.CarState.ButtonEvent(type="lkas", pressed=False)] if report else []
    if brake:
      self.granted = False
    elif rising or toggle:
      self.granted = True
      self.blocked = False
    return [structs.CarState.ButtonEvent(type="lkas", pressed=True)] if toggle else []

  def allows(self, cs):
    paused = cs.brakePressed and self.CP.alternativeExperience & Experience.MADS_PAUSE_LATERAL_ON_BRAKE
    return self.granted and not paused
