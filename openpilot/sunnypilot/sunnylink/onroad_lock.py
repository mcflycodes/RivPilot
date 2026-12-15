"""RivPilot: settings that sunnylink's remote settings interface must not change while driving.

The settings screens grey most of these out while driving (RivPilotSpeedRecovery has no screen
control), but a screen only limits its own controls. The controls reread each of them during a
drive (within 0.5 to 3 s), so a remote write would change driving behavior at once. A setting
that is read only when a drive starts does not belong here. `sunnylinkd.saveParams` refuses such a write; it is not stored and not applied later.

Only settings this fork adds or inherits from AdventurePilot belong here. Upstream sunnypilot
settings keep their upstream behavior.
"""
from openpilot.common.swaglog import cloudlog

ONROAD_LOCKED_PARAMS = frozenset({
  "RivPilotCombinedSpeed",           # planner: combined speed control
  "LegacySpeedControl",              # planner: Legacy wins over combined speed, so it selects the same mode
  "RivPilotPersonalitySpeedOffset",  # planner and Speed Limit Assist
  "RivPilotSpeedRecovery",           # planner: clear-road speed recovery
  "SpeedLimitSignConfirmedRaise",    # Speed Limit Assist: may raise the target above the set speed
  "RivPilotSetSpeedCeiling",         # Speed Limit Assist: whether the set speed caps the target
  "RivianEnableAngleSteering",       # Rivian car controller: angle or torque steering
  "RivianAngleSteerMinSpeed",        # Rivian car controller: speed below which steering uses torque
  "RivianOfftrackCompensationEnabled",  # controlsd: rear-axle off-tracking compensation of the steering target
  "RivianOfftrackCompensationGain",     # controlsd: its gain
})


def is_onroad(params) -> bool:
  """Anything but a stored IsOffroad=1 counts as driving, so a missing or unreadable value locks.

  IsOffroad is written by the manager only; sunnylinkd blocks remote writes of it (BLOCKED_PARAMS)."""
  try:
    return not params.get_bool("IsOffroad")
  except Exception:
    # the native store can raise on a failed read: that must lock, not abort the request
    cloudlog.exception("sunnylink onroad lock: IsOffroad unreadable, treated as driving")
    return True


def refused_onroad(key: str, params) -> bool:
  """Whether a remote write of `key` must be refused now."""
  return key in ONROAD_LOCKED_PARAMS and is_onroad(params)
