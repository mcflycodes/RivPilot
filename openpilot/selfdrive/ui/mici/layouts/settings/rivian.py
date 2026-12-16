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
    if self.key == "SpeedLimitMode" and self.current == 2:
      self.current = 1
    self.set_value(self.choices.get(self.current, "unknown"))

  def _handle_mouse_release(self, mouse_pos):
    if self._supported() and ui_state.is_offroad():
      keys = list(self.choices)
      index = keys.index(self.current) + 1 if self.current in keys else 0
      self._save(keys[index % len(keys)])
      self._refresh()

  def _save(self, choice):
    ui_state.params.put(self.key, choice, block=True)


class SpeedOffset(RivianSetting):
  def __init__(self):
    choices = {None: "profile", **{n: f"{n}%" for n in (0, 5, 8, 10, 15, 20, 25, 30)}}
    super().__init__("limit offset", "SpeedLimitValueOffset", choices,
                     "Profile uses Aggressive +15%, Standard +8%, Relaxed +0%. A percentage applies to all profiles.")

  def _refresh(self):
    params = ui_state.params
    self.current = 0
    if params.get("SpeedLimitOffsetType", return_default=True) == 2:
      if params.get("RivPilotPersonalitySpeedOffset", return_default=True):
        self.current = None
      else:
        self.current = params.get(self.key, return_default=True)
    self.set_value(self.choices.get(self.current, f"{self.current}%"))

  def _save(self, choice):
    if choice is not None:
      super()._save(choice)
    ui_state.params.put_bool("RivPilotPersonalitySpeedOffset", choice is None, block=True)
    ui_state.params.put("SpeedLimitOffsetType", 2, block=True)


def rivian_settings():
  return [
    RivianSetting("speed limits", "SpeedLimitMode", {0: "off", 1: "information", 3: "assist"},
                  "Show camera signs. Assist also caps openpilot cruise at the sign plus offset. Held signs may be outdated."),
    SpeedOffset(),
    RivianSetting("MADS", "RivianMads", {False: "off", True: "on"},
                  "Allow steering assistance without cruise control.", angle_only=True),
    RivianSetting("MADS brake", "RivianMadsSteeringMode", {0: "keep", 1: "pause", 2: "end"},
                  "When braking, keep steering active, pause until release, or disengage steering.", angle_only=True),
  ]
