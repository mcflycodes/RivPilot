"""RivPilot: one pause per sharp turn, instead of steering that drops out and comes back around the limit.

With MADS, sunnypilot does not steer a Rivian past MAX_STEERING_ANGLE of wheel angle (sunnypilot/car/rivian/mads.py).
That limit has no memory: a wheel that crosses it and springs back a few degrees is steered again at once, towards
a turn that needs more than the limit, crosses it again, and so on for as long as the turn lasts. Each return
starts while the wheel is moving fast, often against the driver's hands.

So the limit is latched here. Once the wheel has been past it while steering was wanted, steering stays off
until the wheel is back well inside, nearly still and not being turned by the driver, for a moment. The limit
itself is unchanged, and so is every limit downstream of it: this only ever withholds steering the old rule
would have allowed.

The pause belongs to one engagement. Steering that stops being wanted (stalk, brake, gear, a lost permission)
ends it, so the next engagement starts clean. Either way the next start of steering is a gentle one (ramp).
"""
from opendbc.sunnypilot.car.rivian.mads import MAX_STEERING_ANGLE

RESUME_ANGLE_DEG = 45.0   # the wheel has to come back inside half the limit
ENVELOPE_MARGIN = 0.9     # and inside this much of what the angle channel may ask for at this speed
RESUME_RATE_DPS = 40.0    # and move no faster than the torque to angle handback allows (UNWIND_HANDOFF_RATE)
RESUME_FRAMES = 50        # with no driver torque on it (carState.steeringPressed), all for 0.5 s at 100 Hz
WARN_FREE_FRAMES = 100    # no driver torque for this long (1 s) while steering is wanted and paused: say so, once


class TurnPause:
  def __init__(self):
    self.paused = False
    self.ramp = False     # a pause has ended: the next start of steering is to be a gentle one. Cleared by the user.
    self.warn = False     # steering is wanted, the pause withholds it, and the driver is not steering either
    self.warned = False   # at most one warning per pause
    self.steady_frames = 0
    self.free_frames = 0

  def reset(self) -> bool:
    self.__init__()
    return False

  def _end(self):
    self.ramp = self.ramp or self.paused
    self.paused = self.warn = self.warned = False
    self.steady_frames = 0

  def update(self, cs, wanted: bool, max_angle: float) -> bool:
    """cs: this frame's CarState. wanted: steering would be on this frame but for the pause. max_angle: the
    largest wheel angle the angle channel may ask for at this speed. True while paused."""
    angle = abs(cs.steeringAngleDeg)
    self.free_frames = 0 if cs.steeringPressed else min(self.free_frames + 1, WARN_FREE_FRAMES)

    if not wanted:
      self._end()
      return False

    if angle >= MAX_STEERING_ANGLE:
      self.paused = True
      self.steady_frames = 0
    elif self.paused:
      # A request that starts from the wheel has to be one the panda and the EPAS accept at this speed.
      inside = angle < min(RESUME_ANGLE_DEG, max_angle * ENVELOPE_MARGIN)
      steady = inside and abs(cs.steeringRateDeg) < RESUME_RATE_DPS and not cs.steeringPressed
      self.steady_frames = self.steady_frames + 1 if steady else 0
      if self.steady_frames >= RESUME_FRAMES:
        self._end()

    # A driver steering through the turn knows who is steering. One who has not been for a moment is told,
    # once: the warning ends when the driver takes the wheel and does not come back in the same pause.
    if self.paused and not self.warned and self.free_frames >= WARN_FREE_FRAMES:
      self.warn = self.warned = True
    elif cs.steeringPressed or not self.paused:
      self.warn = False
    return self.paused
