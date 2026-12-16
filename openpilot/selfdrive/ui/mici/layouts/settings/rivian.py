from opendbc.car.rivian.values import RivianFlags
from openpilot.selfdrive.ui.mici.widgets.button import BigButton
from openpilot.selfdrive.ui.ui_state import ui_state


class RivianSetting(BigButton):
  """Offroad choices with explicit stored values, including non-contiguous legacy settings."""
  def __init__(self, title, key, choices, description, *, angle_only=False):
    super().__init__(title, description=description)
    self.key = key
    self.choices = choices
    self.angle_only = angle_only
    self.set_visible(self._supported)
    self.set_enabled(ui_state.is_offroad)
    self._refresh()

  def _supported(self):
    cp = ui_state.CP
    return cp is not None and cp.brand == "rivian" and (not self.angle_only or bool(cp.flags & RivianFlags.ANGLE_HARNESS))

  def _refresh(self):
    self.current = ui_state.params.get(self.key, return_default=True)
    self.set_value(self.choices.get(self.current, "unknown"))

  def _handle_mouse_release(self, mouse_pos):
    if self._supported() and ui_state.is_offroad():
      keys = list(self.choices)
      index = keys.index(self.current) + 1 if self.current in keys else 0
      ui_state.params.put(self.key, keys[index % len(keys)], block=True)
      self._refresh()


def rivian_settings():
  return [
    RivianSetting("MADS", "RivianMads", {False: "off", True: "on"},
                  "Allow steering assistance without cruise control.", angle_only=True),
    RivianSetting("MADS brake", "RivianMadsSteeringMode", {0: "keep", 1: "pause", 2: "end"},
                  "When braking, keep steering active, pause until release, or disengage steering.", angle_only=True),
  ]
