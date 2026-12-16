from openpilot.selfdrive.controls.lib.rivian_gap import CHOICES, FOLLOW, LINK, STOP, read_gap
from openpilot.selfdrive.ui.sunnypilot.rivian_camera import is_rivian
from openpilot.selfdrive.ui.ui_state import ui_state

TITLES = {FOLLOW: "Following time", STOP: "Stop gap", LINK: "Link gap to personality"}
BRAKING_HELP = "A closer gap leaves less room if the car ahead brakes hard."
HELP = {
  FOLLOW: f"Negative values shorten the gap for all personalities. Default 0%. {BRAKING_HELP}",
  STOP: f"Shorter gaps apply only at set speeds up to about 50 km/h (30 mph). Default 6 m. {BRAKING_HELP}",
  LINK: "Aggressive uses the selected stop gap. Standard uses the midpoint. Relaxed uses 6 m.",
}


def label(key):
  value = read_gap(ui_state.params, key)
  if key == FOLLOW:
    return f"{value:+d}%" if value else "0%"
  if key == STOP:
    return f"{value / 10:.1f} m"
  return "on" if value else "off"


def cycle(key):
  if not is_rivian() or not ui_state.is_offroad():
    return
  choices = CHOICES[key]
  index = choices.index(read_gap(ui_state.params, key))
  ui_state.params.put(key, choices[(index + 1) % len(choices)], block=True)
