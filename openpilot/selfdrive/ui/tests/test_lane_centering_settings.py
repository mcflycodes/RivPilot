"""RivPilot: the lane centering switches on the device's own screens. Rivian only, and locked while driving."""
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS


def cp(brand):
  return SimpleNamespace(brand=brand, steerControlType="torque", dashcamOnly=False, flags=0)


def param_key(item):
  action = item.action_item
  return getattr(action, "param_key", None) or action.toggle.param_key


class TestLaneCenteringSettings(OpenpilotTestCase):
  def setup_method(self):
    from openpilot.system.ui.lib.application import gui_app
    # no window in tests: widgets get stand-in fonts and textures
    for name in ("font", "texture"):
      patcher = patch.object(gui_app, name, return_value=MagicMock())
      patcher.start()
      self.addCleanup(patcher.stop)
    self.params = Params()
    for key in PARAM_KEYS:
      self.params.put(key, self.params.get_default_value(key), block=True)

  def test_big_screen_steering_panel(self):
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings import steering
    from openpilot.selfdrive.ui.ui_state import ui_state

    layout = steering.SteeringLayout()
    rows = (layout._lane_centering_toggle, layout._lane_centering_settings_button, layout._lane_centering_separator)
    assert layout._lane_centering_toggle.action_item.get_state(), "on by default"
    for brand, shown in (("rivian", True), ("toyota", False), (None, False)):
      for offroad in (True, False):
        with self.subTest(brand=brand, offroad=offroad), \
             patch.object(ui_state, "CP", cp(brand) if brand else None), patch.object(ui_state, "started", not offroad):
          layout._update_state()
          assert all(row.is_visible == shown for row in rows)
          assert layout._lane_centering_toggle.action_item.enabled == offroad

  def test_big_screen_customize_panel_is_locked_while_driving(self):
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import lane_centering_settings as sub
    from openpilot.system.ui.sunnypilot.widgets.list_view import LineSeparatorSP

    layout = sub.LaneCenteringSettingsLayout(lambda: None)
    items = [item for item in layout._items if not isinstance(item, LineSeparatorSP)]
    # every setting the controller reads other than the main switch, and nothing else
    assert {param_key(item) for item in items} == set(PARAM_KEYS) - {"LaneCenteringEnabled"}
    for offroad in (True, False):
      with patch.object(sub.ui_state, "started", not offroad):
        layout._update_state()
        assert all(item.action_item.enabled == offroad for item in items)

  def test_comma_four_toggle(self):
    from openpilot.selfdrive.ui.mici.layouts.settings import driving
    from openpilot.selfdrive.ui.ui_state import ui_state

    layout = driving.DrivingLayoutMici()
    toggle = dict(layout._refresh_toggles)["LaneCenteringEnabled"]
    assert toggle._checked, "on by default"
    for brand, shown in (("rivian", True), ("toyota", False), (None, False)):
      for offroad in (True, False):
        with self.subTest(brand=brand, offroad=offroad), \
             patch.object(ui_state, "CP", cp(brand) if brand else None), patch.object(ui_state, "started", not offroad):
          assert toggle.is_visible == shown
          assert toggle.enabled == offroad

  def test_model_authority_setting_says_it_has_no_effect_in_a_curve(self):
    # In a curve the model gets no say whatever this is set to. The setting's own text has to say so, on the
    # device and in the Sunnylink schema.
    import json
    from pathlib import Path
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import lane_centering_settings as sub
    from openpilot.sunnypilot.sunnylink import parked_only

    layout = sub.LaneCenteringSettingsLayout(lambda: None)
    assert param_key(layout._e2e_authority) == "LaneCenteringE2EAuthority"
    device = layout._e2e_authority.description
    assert "no effect in a curve" in device and "straight road" in device

    def items(node):
      if isinstance(node, dict):
        if node.get("key") == "LaneCenteringE2EAuthority" and "description" in node:
          yield node
        for value in node.values():
          yield from items(value)
      elif isinstance(node, list):
        for value in node:
          yield from items(value)

    schema = json.loads((Path(parked_only.__file__).parent / "settings_ui.json").read_text())
    found = list(items(schema))
    assert len(found) == 1
    assert "no effect in a curve" in found[0]["description"] and "straight road" in found[0]["description"]
    # nor in One-Line Mode, which ignores it: said on the setting itself, not only on the mode
    assert "no effect in One-Line Mode" in device and "no effect in One-Line Mode" in found[0]["description"]

  def test_one_line_mode_says_how_it_differs_from_the_rest(self):
    # One-Line Mode keeps clear of a road edge on the far side, drops what it adds instead of easing it out, and
    # hands over only what two-line centering asks for. The main switch says the two-line rule has that exception.
    import json
    from pathlib import Path
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings import steering
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import lane_centering_settings as sub
    from openpilot.sunnypilot.sunnylink import parked_only

    layout = sub.LaneCenteringSettingsLayout(lambda: None)
    assert param_key(layout._single_line) == "LaneCenteringSingleLine"
    wanted = ("road edge", "not eased out", "taken away at once", "only as much is kept as centering between the two lines asks for",
              "Position in Lane and Let the Model Sit Off Center do not apply")
    device = layout._single_line.description
    assert all(text in device for text in wanted)
    assert "unless One-Line Mode is on" in steering.SteeringLayout()._lane_centering_toggle.description

    def texts(node, key):
      if isinstance(node, dict):
        if node.get("key") == key and "description" in node:
          yield " ".join((node["description"] + " " + node.get("details", "")).split())
        for value in node.values():
          yield from texts(value, key)
      elif isinstance(node, list):
        for value in node:
          yield from texts(value, key)

    schema = json.loads((Path(parked_only.__file__).parent / "settings_ui.json").read_text())
    mode = list(texts(schema, "LaneCenteringSingleLine"))
    assert len(mode) == 1 and all(text in mode[0] for text in wanted)
    main = list(texts(schema, "LaneCenteringEnabled"))
    assert len(main) == 1 and "unless One-Line Mode is on" in main[0] and "One-Line Mode is the exception" in main[0]
