from openpilot.cereal import log

FOLLOW = "SPFollowingTimeOffset"
STOP = "SPStopDistance"
LINK = "SPStopDistancePersonality"
DEFAULTS = {FOLLOW: 0, STOP: 60, LINK: False}
CHOICES = {FOLLOW: range(-20, 21, 5), STOP: range(45, 61, 5), LINK: (False, True)}


def read_gap(params, key):
  default = DEFAULTS[key]
  try:
    value = params.get(key, block=False)
  except Exception:
    return default
  return value if type(value) is type(default) and value in CHOICES[key] else default


class RivianGap:
  def __init__(self, params):
    self.offset = read_gap(params, FOLLOW)
    self.reduction = (60 - read_gap(params, STOP)) / 10.
    self.linked = read_gap(params, LINK)
    self.active_reduction = 0.

  def update(self, cruise_kph, personality, dt):
    # Keep the old 50 km/h gate and rounding allowance. Slew even for discrete set-speed jumps.
    target = self.reduction if 0 < cruise_kph <= 50.5 else 0.
    if self.linked:
      if personality == log.LongitudinalPersonality.standard:
        target *= .5
      elif personality != log.LongitudinalPersonality.aggressive:
        target = 0.
    step = .5 * dt
    self.active_reduction += max(-step, min(step, target - self.active_reduction))

  def reference(self, t_follow, speed):
    desired_time = max(1., t_follow * (1 + self.offset / 100.))
    return ((desired_time - t_follow) * speed - self.active_reduction) / (speed + 10.)
