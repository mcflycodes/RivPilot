import math

import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.controls.lib.rivian_gap import SPEED_CHOICES
from openpilot.selfdrive.controls.lib.rivian_speed import camera_mode, camera_offset
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.text_measure import measure_text_cached

MODES = {0: "off", 1: "information", 3: "assist"}
OFFSETS = {None: "profile", **{n: f"{n}%" for n in SPEED_CHOICES}}
MODE_HELP = ("A thought bubble marks the last sign’s limit (may be outdated). " +
             "Assist caps cruise at the limit plus offset.")
OFFSET_HELP = "Profile uses each driving profile’s speed setting. A percentage applies to all profiles."
MICI_NARROW_WIDTH = 400

_BUBBLE_FILL = rl.Color(240, 244, 248, 205)
_BUBBLE_INK = rl.Color(16, 22, 28, 235)
_BUBBLE_LOBES = ((-9.5, 2, 6.5), (-2, -4, 8), (7, -2.5, 7), (10, 3.5, 5.5), (0, 4, 7))


def _trace_cloud():
  points = []
  for index in range(40):
    angle = -math.tau * index / 40  # Counterclockwise in screen space.
    dx, dy = math.cos(angle), math.sin(angle)
    distance = 0.
    for x, y, radius in _BUBBLE_LOBES:
      # The farther intersection of this ray with the lobe's circle.
      projection = dx * x + dy * y
      discriminant = projection ** 2 - (x ** 2 + y ** 2 - radius ** 2)
      if discriminant >= 0:
        distance = max(distance, projection + math.sqrt(discriminant))
    points.append((dx * distance, dy * distance))
  return (*points, points[0])


def _bubble_geometry(cloud, scale, anchor, trail, dot_spacing, dot_radius):
  # Cache cloud vertices and circles in the same local space as the fan.
  outline = tuple(rl.Vector2(x * scale, y * scale) for x, y in cloud)
  fan = (rl.Vector2(0, 0), *outline)
  circles = tuple((rl.Vector2(x - anchor[0], y - anchor[1]), radius) for x, y, radius in trail)
  dots = tuple(rl.Vector2(x, 0.5) for x in (-dot_spacing, 0, dot_spacing))
  return anchor, outline, fan, circles, dots, dot_radius


_CLOUD = _trace_cloud()
# Wide mici anchors at the sign's upper-left; the other layouts use its lower-right.
_WIDE_BUBBLE = _bubble_geometry(_CLOUD, 1.0, (-34, 8), ((-7, 17, 1.6), (-13, 12, 2.4)), 7, 2.0)
_LARGE_BUBBLE = _bubble_geometry(_CLOUD, 1.0, (24, -30), ((4, -4, 1.6), (9, -12, 2.4)), 7, 2.0)
_NARROW_BUBBLE = _bubble_geometry(_CLOUD, 0.85, (-12, 12), ((5, -10, 1.4), (3, -2, 1.9)), 6, 1.8)


def is_rivian():
  return ui_state.CP is not None and ui_state.CP.brand == "rivian"


def label(offset):
  if offset:
    value = camera_offset(ui_state.params)
    return OFFSETS.get(value, f"{value}%")
  return MODES[camera_mode(ui_state.params)]


def cycle(offset):
  if not is_rivian() or not ui_state.is_offroad():
    return
  params = ui_state.params
  choices = list(OFFSETS if offset else MODES)
  current = camera_offset(params) if offset else camera_mode(params)
  choice = choices[(choices.index(current) + 1) % len(choices)] if current in choices else choices[0]
  if offset:
    if choice is not None:
      params.put("SpeedLimitValueOffset", choice, block=True)
    params.put_bool("RivPilotPersonalitySpeedOffset", choice is None, block=True)
    params.put("SpeedLimitOffsetType", 2, block=True)
  else:
    # Manager seeds type 0 on a clean install. Enable profiles on explicit opt-in.
    if choice == 3 and params.get("SpeedLimitOffsetType") == 0 and params.get("RivPilotPersonalitySpeedOffset", return_default=True):
      params.put("SpeedLimitOffsetType", 2, block=True)
    params.put("SpeedLimitMode", choice, block=True)


def _draw_memory_bubble(x: int, y: int, geometry):
  anchor, outline, fan, trail, dots, dot_radius = geometry
  rl.rl_push_matrix()
  rl.rl_translatef(x + anchor[0], y + anchor[1], 0)
  for center, radius in trail:
    rl.draw_circle_v(center, radius, _BUBBLE_FILL)
    rl.draw_ring(center, radius, radius + 1.2, 0, 360, 16, _BUBBLE_INK)

  # Fill the lobes as one shape so their translucent areas never stack.
  rl.draw_triangle_fan(fan, len(fan), _BUBBLE_FILL)
  rl.draw_spline_linear(outline, len(outline), 1.5, _BUBBLE_INK)
  for center in dots:
    rl.draw_circle_v(center, dot_radius, _BUBBLE_INK)
  rl.rl_pop_matrix()


def draw_camera_limit(rect, font, *, mici: bool = False, rivian_hud: bool = True):
  service = "longitudinalPlanSP"
  if not ui_state.started or not ui_state.received_since_started(service) or not ui_state.sm.all_checks([service]):
    return
  resolver = ui_state.sm[service].speedLimit.resolver
  if not resolver.speedLimitLastValid:
    return
  speed = round(resolver.speedLimitLast * (CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH))
  narrow = mici and rect.width < MICI_NARROW_WIDTH
  compact = narrow and rivian_hud
  width, height = (68, 60) if compact else (84, 88)
  right_margin = 12 if compact else 51
  x, y = int(rect.x + rect.width - right_margin - width), int(rect.y + (10 if mici and rivian_hud else 18))
  rl.draw_rectangle(x, y, width, height, rl.BLACK)
  rl.draw_rectangle(x + 3, y + 3, width - 6, height - 6, rl.WHITE)
  number_size = (30 if speed >= 100 else 34) if compact else (42 if speed >= 100 else 49)
  for text, size, dy in (("LIMIT", 17 if compact else 23, 4 if compact else 5), (str(speed), number_size, 21 if compact else 28)):
    text_width = measure_text_cached(font, text, size).x
    rl.draw_text_ex(font, text, rl.Vector2(x + (width - text_width) / 2, y + dy), size, 0, rl.BLACK)

  if not resolver.speedLimitValid:
    if mici and not narrow:
      _draw_memory_bubble(x, y, _WIDE_BUBBLE)
    else:
      _draw_memory_bubble(x + width, y + height, _NARROW_BUBBLE if compact else _LARGE_BUBBLE)
