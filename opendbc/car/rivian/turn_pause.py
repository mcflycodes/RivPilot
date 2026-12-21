"""RivPilot: one pause per sharp turn, instead of steering that drops out and comes back around the limit.

With MADS, sunnypilot does not steer a Rivian past MAX_STEERING_ANGLE of wheel angle (sunnypilot/car/rivian/mads.py).
That limit has no memory: a wheel that crosses it and springs back a few degrees is steered again at once, towards
a turn that needs more than the limit, crosses it again, and so on for as long as the turn lasts. Each return
starts while the wheel is moving fast, often against the driver's hands.

So the limit is latched here. Once the wheel has been past it, steering stays off until the wheel is back well
inside, nearly still and free of the driver's hands, for a moment. The limit itself is unchanged, and so is
every limit downstream of it: this only ever withholds steering the old rule would have allowed.
"""
from opendbc.sunnypilot.car.rivian.mads import MAX_STEERING_ANGLE

RESUME_ANGLE_DEG = 45.0   # the wheel has to come back inside half the limit
RESUME_RATE_DPS = 40.0    # and move no faster than the torque to angle handback allows (UNWIND_HANDOFF_RATE)
RESUME_FRAMES = 50        # with the driver's hands off it, all for 0.5 s at 100 Hz
WARN_FREE_FRAMES = 100    # nobody steering for this long (1 s) while steering is wanted and paused: say so


class TurnPause:
  def __init__(self):
    self.paused = False
    self.resumed = False  # the frame the pause ended
    self.warn = False     # steering is wanted, the pause withholds it, and the driver is not steering either
    self.steady_frames = 0
    self.free_frames = WARN_FREE_FRAMES

  def reset(self) -> bool:
    self.__init__()
    return False

  def update(self, cs, wanted: bool) -> bool:
    """cs: this frame's CarState. wanted: steering would be on this frame but for the pause. True while paused."""
    angle = abs(cs.steeringAngleDeg)
    self.free_frames = 0 if cs.steeringPressed else min(self.free_frames + 1, WARN_FREE_FRAMES)
    self.resumed = False

    if angle >= MAX_STEERING_ANGLE:
      if not self.paused and not cs.steeringPressed:
        # the pause is taking the wheel from openpilot, not from the driver
        self.free_frames = WARN_FREE_FRAMES
      self.paused = True
      self.steady_frames = 0
    elif self.paused:
      steady = angle < RESUME_ANGLE_DEG and abs(cs.steeringRateDeg) < RESUME_RATE_DPS and not cs.steeringPressed
      self.steady_frames = self.steady_frames + 1 if steady else 0
      if self.steady_frames >= RESUME_FRAMES:
        self.paused = False
        self.resumed = True
        self.steady_frames = 0

    # A driver steering through the turn knows who is steering. One who is not has to be told: at once when
    # the pause takes the wheel from openpilot, and after a moment when the driver lets go and it stays off.
    self.warn = self.paused and wanted and self.free_frames >= WARN_FREE_FRAMES
    return self.paused
