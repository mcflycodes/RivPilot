from openpilot.cereal import log

PROFILES = ("relaxed", "standard", "aggressive")
PROFILE_NAMES = {value: name for name, value in log.LongitudinalPersonality.schema.enumerants.items()}
FOLLOW = {name: "RivPilotFollow" + name.title() for name in PROFILES}
SPEED = {name: "RivPilotSpeed" + name.title() for name in PROFILES}
SPEED_CHOICES = (0, 5, 8, 10, 15, 20, 25, 30)
STOP = "SPStopDistance"
DEFAULTS = {
  FOLLOW["relaxed"]: 0, FOLLOW["standard"]: -5, FOLLOW["aggressive"]: -10,
  SPEED["relaxed"]: 0, SPEED["standard"]: 8, SPEED["aggressive"]: 15,
  STOP: 60,
}
CHOICES = {**dict.fromkeys(FOLLOW.values(), range(-20, 21, 5)), **dict.fromkeys(SPEED.values(), SPEED_CHOICES), STOP: range(45, 61, 5)}


def profile_name(personality):
  return personality if isinstance(personality, str) else PROFILE_NAMES.get(getattr(personality, "raw", personality))


def read_gap(params, key):
  default = DEFAULTS[key]
  try:
    value = params.get(key, block=False)
  except Exception:
    return default
  return value if type(value) is int and value in CHOICES[key] else default


class RivianGap:
  def __init__(self, params):
    self.offsets = {name: read_gap(params, key) for name, key in FOLLOW.items()}
    self.reduction = (60 - read_gap(params, STOP)) / 10.
    self.active_reduction = 0.
    self.follow_time: float | None = None
    self.time_delta = 0.
    self.profile: str | None = None

  def update(self, cruise_kph, personality, t_follow, dt):
    # Slew the combined comfort target, including the stock time change. On the
    # switch frame keep the last target so the new profile adds no instant jump.
    profile = profile_name(personality)
    target_time = max(1., t_follow * (1 + self.offsets.get(profile, 0) / 100.))
    if self.follow_time is None or not any(self.offsets.values()):
      self.follow_time = target_time
    elif profile == self.profile:
      step = .12 * dt
      self.follow_time += max(-step, min(step, target_time - self.follow_time))
    self.profile = profile
    self.time_delta = self.follow_time - t_follow

    # Keep the old 50 km/h gate and rounding allowance. Slew even for discrete set-speed jumps.
    target = self.reduction if 0 < cruise_kph <= 50.5 else 0.
    step = .5 * dt
    self.active_reduction += max(-step, min(step, target - self.active_reduction))

  def reference(self, speed):
    return (self.time_delta * speed - self.active_reduction) / (speed + 10.)
