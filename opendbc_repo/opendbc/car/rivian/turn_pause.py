"""RivPilot: past the high angle limit the angle channel rests and the torque channel carries the turn.

With MADS, sunnypilot does not steer a Rivian past MAX_STEERING_ANGLE of wheel angle (sunnypilot/car/rivian/mads.py).
That limit has no memory: a wheel that crosses it and springs back a few degrees is steered again at once, towards
a turn that needs more than the limit, crosses it again, and so on for as long as the turn lasts.

So on the angle harness the limit is latched here, and it is a limit on the angle channel alone. Once the wheel
has been past it while steering was wanted, the angle channel stays off until the wheel is back well inside,
nearly still and not being turned by the driver, for a moment. Meanwhile the torque channel steers, the way it
does whenever the driver has a hand on the wheel: within the torque limits, yielding to the driver, and with the
torque request released for two frames every so often past the limit so the EPAS does not fault on a request
held there (ext_controller.py). The earlier builds of this port steered sharp turns that way.

Nothing here can make the torque channel work: the panda may refuse it and the EPAS may ignore it, and both are
dealt with where they always are (harness_carstate.py, ext_controller.py). What this file adds is the driver's
warning for a pause with no torque behind it: steering is wanted, the angle channel is resting, the EPAS is not
taking torque and the driver is not steering either.

The pause belongs to one engagement. Steering that stops being wanted (stalk, brake, gear, a lost permission)
ends it, so the next engagement starts clean. Either way the next start of the angle channel is a gentle one (ramp).
"""
from opendbc.sunnypilot.car.rivian.mads import MAX_STEERING_ANGLE

RESUME_ANGLE_DEG = 45.0   # the wheel has to come back inside half the limit
ENVELOPE_MARGIN = 0.9     # and inside this much of what the angle channel may ask for at this speed
RESUME_RATE_DPS = 40.0    # and move no faster than the torque to angle handback allows (UNWIND_HANDOFF_RATE)
RESUME_FRAMES = 50        # with no driver torque on it (carState.steeringPressed), all for 0.5 s at 100 Hz
WARN_FREE_FRAMES = 100    # no driver torque and no torque assist for this long (1 s) while paused: say so, once


class TurnPause:
  def __init__(self):
    self.paused = False
    self.ramp = False     # a pause has ended: the next start of steering is to be a gentle one. Cleared by the user.
    self.warn = False     # steering is wanted, the angle channel rests, and neither the EPAS nor the driver is steering
    self.warned = False   # at most one warning per pause
    self.steady_frames = 0
    self.free_frames = 0
    self.unassisted_frames = 0

  def reset(self) -> bool:
    self.__init__()
    return False

  def _end(self):
    self.ramp = self.ramp or self.paused
    self.paused = self.warn = self.warned = False
    self.steady_frames = 0

  def update(self, cs, wanted: bool, max_angle: float, assisted: bool = False) -> bool:
    """cs: this frame's CarState. wanted: steering is wanted this frame. max_angle: the largest wheel angle the
    angle channel may ask for at this speed. assisted: the EPAS is taking torque from openpilot. True while paused."""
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

    # Torque gets its second from the start of the pause: it takes over from the angle channel there, from nothing.
    # And only while the truck moves. Stopped, torque is held back on purpose and there is nothing to warn of;
    # the second starts again when the truck does.
    counting = self.paused and not assisted and not cs.standstill
    self.unassisted_frames = min(self.unassisted_frames + 1, WARN_FREE_FRAMES) if counting else 0

    # A driver steering through the turn knows who is steering, and with torque behind the pause openpilot still
    # is. When neither has been true for a moment the driver is told, once: the warning ends when the driver
    # takes the wheel or the torque is back, and does not return in the same pause.
    if self.paused and not self.warned and min(self.free_frames, self.unassisted_frames) >= WARN_FREE_FRAMES:
      self.warn = self.warned = True
    elif cs.steeringPressed or assisted or not self.paused:
      self.warn = False
    return self.paused
