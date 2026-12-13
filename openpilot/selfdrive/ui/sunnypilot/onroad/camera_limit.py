"""Secondary camera sign. Missing/old logs and invalid messages hide the sign."""
import math

from openpilot.common.constants import CV


def camera_limit_label(sm, received, metric):
  try:
    if not received or not sm.alive['carStateSP'] or not sm.valid['carStateSP']:
      return None
    state = sm['carStateSP']
    speed = state.rivianCameraLimit
    if not state.rivianCameraLimitValid or not math.isfinite(speed) or speed <= 0:
      return None
    return f"camera {round(speed * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH))}"
  except (AttributeError, KeyError):
    return None


def draw_camera_limit(sm, received, metric, font, x, y):
  label = camera_limit_label(sm, received, metric)
  if label is not None:
    import raylib_nb as rl
    rect = rl.Rectangle(x, y, 140, 38)
    rl.draw_rectangle_rounded(rect, 0.15, 4, rl.WHITE)
    rl.draw_text_ex(font, label, rl.Vector2(x + 8, y + 8), 22, 0, rl.BLACK)
