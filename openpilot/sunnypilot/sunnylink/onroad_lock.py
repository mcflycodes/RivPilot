"""RivPilot: settings that sunnylink's remote settings interface must not change while driving.

The settings screens grey these out while driving, but a screen only limits its own controls. The
controls reread each of them during a drive (within 0.5 to 3 s), so a remote write would change
driving behavior at once. `sunnylinkd.saveParams` refuses such a write; it is not stored and not applied later.

Only settings this fork adds or inherits from AdventurePilot belong here. Upstream sunnypilot
settings keep their upstream behavior.
"""

ONROAD_LOCKED_PARAMS = frozenset({
  "RivPilotCombinedSpeed",           # planner: combined speed control
  "LegacySpeedControl",              # planner: Legacy wins over combined speed, so it selects the same mode
  "RivPilotPersonalitySpeedOffset",  # planner and Speed Limit Assist
  "SpeedLimitSignConfirmedRaise",    # Speed Limit Assist: may raise the target above the set speed
  "RivianEnableAngleSteering",       # Rivian car controller: angle or torque steering
  "RivianAngleSteerMinSpeed",        # Rivian car controller: speed below which steering uses torque
})


def is_onroad(params) -> bool:
  """Anything but a stored IsOffroad=1 counts as driving, so a missing or unreadable value locks."""
  return not params.get_bool("IsOffroad")


def refused_onroad(key: str, params) -> bool:
  """Whether a remote write of `key` must be refused now."""
  return key in ONROAD_LOCKED_PARAMS and is_onroad(params)
