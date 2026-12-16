from openpilot.selfdrive.controls.lib.rivian_gap import CHOICES, FOLLOW, LINK, STOP, read_gap
from openpilot.selfdrive.ui.sunnypilot.rivian_camera import is_rivian
from openpilot.selfdrive.ui.ui_state import ui_state

TITLES = {FOLLOW: "Following time", STOP: "Stop gap", LINK: "Link gap to personality"}
HELP = {
  FOLLOW: "Adjust RivPilot's following time for all personalities. Negative follows closer. Default 0%.",
  STOP: "Target gap behind a stopped car at cruise settings up to 50 km/h (31 mph). Default 6 m.",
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
