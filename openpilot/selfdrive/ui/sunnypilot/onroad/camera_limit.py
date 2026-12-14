"""Secondary camera sign. Missing/old logs and invalid messages hide the sign."""
import math

from openpilot.common.constants import CV


def camera_limit_speed(sm, received):
  """The camera's reading as published (m/s, unrounded), or None when there is none to show."""
  try:
    if not received or not sm.alive['carStateSP'] or not sm.valid['carStateSP']:
      return None
    state = sm['carStateSP']
    speed = float(state.rivianCameraLimit)
    if not state.rivianCameraLimitValid or not math.isfinite(speed) or speed <= 0:
      return None
    return speed
  except (AttributeError, KeyError, TypeError, ValueError):
    return None


def camera_limit_value(sm, received, metric):
  """The camera's reading in the driver's units, or None when there is none to show."""
  speed = camera_limit_speed(sm, received)
  return None if speed is None else round(speed * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH))


def camera_limit_label(sm, received, metric):
  value = camera_limit_value(sm, received, metric)
  return None if value is None else f"camera {value}"


def draw_camera_limit(sm, received, metric, font, x, y):
  # the big UI's chip; the comma four shows the reading on its speed-limit sign (mici speed_limit_sign.py)
  label = camera_limit_label(sm, received, metric)
  if label is not None:
    import raylib_nb as rl
    rect = rl.Rectangle(x, y, 140, 38)
    rl.draw_rectangle_rounded(rect, 0.15, 4, rl.WHITE)
    rl.draw_text_ex(font, label, rl.Vector2(x + 8, y + 8), 22, 0, rl.BLACK)
