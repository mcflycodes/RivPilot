from openpilot.selfdrive.controls.lib.rivian_gap import CHOICES, FOLLOW, PROFILES, SPEED, STOP, read_gap
from openpilot.selfdrive.ui.sunnypilot.rivian_camera import is_rivian
from openpilot.selfdrive.ui.ui_state import ui_state

TITLES = {}
HELP = {}
BRAKING_HELP = "A closer gap leaves less room if the car ahead brakes hard."
for name in PROFILES:
  TITLES[FOLLOW[name]] = f"{name.title()} follow"
  TITLES[SPEED[name]] = f"{name.title()} speed"
  HELP[FOLLOW[name]] = f"Adjust following time for {name.title()}. {BRAKING_HELP}"
  HELP[SPEED[name]] = "Speed above the camera limit in profile mode. RivPilot never raises your set speed."
TITLES[STOP] = "Stop gap"
HELP[STOP] = f"Shorter gaps apply only at set speeds up to about 50 km/h (30 mph). Default 6 m. {BRAKING_HELP}"


def label(key):
  value = read_gap(ui_state.params, key)
  if key in FOLLOW.values():
    if value == 0:
      return "0% (stock)"
    return f"{-value}% closer" if value < 0 else f"{value}% farther"
  if key == STOP:
    return f"{value / 10:.1f} m"
  return f"{value:+d}%"


def cycle(key):
  if not is_rivian() or not ui_state.is_offroad():
    return
  choices = CHOICES[key]
  index = choices.index(read_gap(ui_state.params, key))
  ui_state.params.put(key, choices[(index + 1) % len(choices)], block=True)
