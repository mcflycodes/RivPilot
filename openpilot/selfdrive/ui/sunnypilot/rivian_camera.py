import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.controls.lib.rivian_gap import SPEED_CHOICES
from openpilot.selfdrive.controls.lib.rivian_speed import camera_mode, camera_offset
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.text_measure import measure_text_cached

MODES = {0: "off", 1: "information", 3: "assist"}
OFFSETS = {None: "profile", **{n: f"{n}%" for n in SPEED_CHOICES}}
MODE_HELP = ("White LIMIT shows the current camera reading. Orange LAST or HELD " +
             "shows the last camera limit and may be outdated. Assist also caps openpilot cruise at the limit plus offset.")
OFFSET_HELP = "Profile uses each driving profile’s speed setting. A percentage applies to all profiles."
MICI_NARROW_WIDTH = 400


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


def draw_camera_limit(rect, font, *, mici: bool = False):
  service = "longitudinalPlanSP"
  if not ui_state.started or not ui_state.received_since_started(service) or not ui_state.sm.all_checks([service]):
    return
  resolver = ui_state.sm[service].speedLimit.resolver
  if not resolver.speedLimitLastValid:
    return
  live = resolver.speedLimitValid
  speed = round(resolver.speedLimitLast * (CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH))
  compact = mici and rect.width < MICI_NARROW_WIDTH
  width, height = (68, 60) if compact else (84, 88)
  right_margin = 12 if compact else 51
  x, y = int(rect.x + rect.width - right_margin - width), int(rect.y + (10 if mici else 18))
  rl.draw_rectangle(x, y, width, height, rl.BLACK)
  rl.draw_rectangle(x + 3, y + 3, width - 6, height - 6, rl.WHITE if live else rl.ORANGE)
  label = "LIMIT" if live else ("LAST" if mici else "HELD")
  number_size = (30 if speed >= 100 else 34) if compact else (42 if speed >= 100 else 49)
  for text, size, dy in ((label, 17 if compact else 23, 4 if compact else 5), (str(speed), number_size, 21 if compact else 28)):
    text_width = measure_text_cached(font, text, size).x
    rl.draw_text_ex(font, text, rl.Vector2(x + (width - text_width) / 2, y + dy), size, 0, rl.BLACK)
