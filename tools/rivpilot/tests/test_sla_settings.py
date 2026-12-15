"""Settings eligibility, without a display or native UI dependencies.

Execute the real tici class with only its widget base replaced; no eligibility code is
copied into the test. Schema rules are evaluated as the frontend's boolean rule language.
"""
import ast
import json
from collections.abc import Callable
from enum import IntEnum
from itertools import product
from pathlib import Path
from typing import Any
from types import SimpleNamespace
from unittest.mock import Mock

from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode, OffsetType
from tools.rivpilot.tests.host_env import MemoryParams

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = ROOT / "openpilot/sunnypilot/sunnylink/settings_ui.json"
PANEL = ROOT / "openpilot/selfdrive/ui/sunnypilot/layouts/settings/cruise_sub_layouts/speed_limit_settings.py"
MICI_DRIVING = ROOT / "openpilot/selfdrive/ui/mici/layouts/settings/driving.py"
PROFILE_OFFSET_WORDING = ("When Speed Limit Offset Type is Percentage, the speed-limit offset follows your driving personality: " +
                          "Aggressive +15%, Standard +8%, Relaxed 0%.")
# The same bool scales far-deficit speed recovery in every offset mode (longitudinal_planner RECOVERY_FAR_SCALE).
RECOVERY_WORDING = ("When speed recovery is active, this setting also changes catch-up acceleration well below target in " +
                    "every offset mode. With the setting off, all profiles use Aggressive's full catch-up.")


def sla_items():
  schema = json.loads(SCHEMA.read_text())
  cruise = next(p for p in schema["panels"] if p["id"] == "cruise")
  section = next(s for s in cruise["sections"] if s["id"] == "speed_limits")
  return section["sub_panels"][0]["items"]


def rule_matches(rule, capabilities):
  match rule["type"]:
    case "capability":
      return capabilities[rule["field"]] == rule["equals"]
    case "not":
      return not rule_matches(rule["condition"], capabilities)
    case "any":
      return any(rule_matches(r, capabilities) for r in rule["conditions"])
    case "all":
      return all(rule_matches(r, capabilities) for r in rule["conditions"])
    case _:
      raise AssertionError(f"Unhandled rule: {rule}")


def configurations():
  # All supported brands, plus an unknown brand: only Tesla has a remaining brand gate.
  from opendbc.car.car_helpers import interfaces
  brands = {interface.__module__.split(".")[2] for interface in interfaces.values()} | {"unknown", "rivian", "tesla"}
  return product(sorted(brands), (False, True), (False, True), (False, True))


def test_schema_assist_eligibility_by_brand_and_capabilities():
  items = sla_items()
  assert {i["key"]: i.get("enablement") for i in items} == {
    key: [{"type": "offroad_only"}]
    for key in ("SpeedLimitMode", "SpeedLimitPolicy", "SpeedLimitOffsetType", "SpeedLimitValueOffset", "SpeedLimitAssistLossChime",
                "SpeedLimitSignConfirmedRaise", "RivPilotSetSpeedCeiling", "RivPilotPersonalitySpeedOffset")
  }
  item = next(i for i in items if i["key"] == "SpeedLimitMode")
  assert item["options"][3]["enablement"] == [
    {"type": "any", "conditions": [
      {"type": "capability", "field": "has_longitudinal_control", "equals": True},
      {"type": "capability", "field": "has_icbm", "equals": True},
    ]},
    {"type": "not", "condition": {"type": "all", "conditions": [
      {"type": "capability", "field": "brand", "equals": "tesla"},
      {"type": "capability", "field": "is_sp_release", "equals": True},
    ]}},
  ]
  assert [(o["value"], o["label"]) for o in item["options"]] == [(0, "Off"), (1, "Information"), (2, "Warning"), (3, "Assist")]
  for brand, has_long, has_icbm, release in configurations():
    caps = {"brand": brand, "has_longitudinal_control": has_long, "has_icbm": has_icbm, "is_sp_release": release}
    expected = (has_long or has_icbm) and not (brand == "tesla" and release)
    assert all(rule_matches(r, caps) for r in item["options"][3]["enablement"]) == expected, caps
    assert all(not o.get("enablement") for o in item["options"][:3])


def load_panel(state):
  tree = ast.parse(PANEL.read_text())
  classes: list[ast.stmt] = [node for node in tree.body if isinstance(node, ast.ClassDef)]
  widget = type("Widget", (), {"_update_state": lambda self: None})
  namespace: dict[str, Any] = {"Widget": widget, "IntEnum": IntEnum, "Callable": Callable, "ui_state": state,
                   "SpeedLimitMode": Mode, "SpeedLimitOffsetType": OffsetType}
  exec(compile(ast.Module(body=classes, type_ignores=[]), str(PANEL), "exec"), namespace)
  panel = namespace["SpeedLimitSettingsLayout"].__new__(namespace["SpeedLimitSettingsLayout"])
  panel._speed_limit_mode = Mock()
  panel._speed_limit_value_offset = Mock()
  panel._set_speed_ceiling = Mock()
  if not hasattr(state, "is_offroad"):
    state.is_offroad = lambda: True
  return panel


def test_tici_assist_selection_and_downgrade_by_brand_and_capabilities():
  for brand, has_long, has_icbm, release in configurations():
    for mode, offset in product(Mode, OffsetType):
      params = MemoryParams({"SpeedLimitMode": int(mode), "SpeedLimitOffsetType": int(offset)})
      state = SimpleNamespace(params=params, CP=SimpleNamespace(brand=brand), CP_SP=object(),
                              has_longitudinal_control=has_long, has_icbm=has_icbm, is_sp_release=release)
      panel = load_panel(state)
      panel._update_state()
      allowed = (has_long or has_icbm) and not (brand == "tesla" and release)
      assert params.get("SpeedLimitMode") == (int(Mode.warning) if mode == Mode.assist and not allowed else int(mode)), vars(state)
      panel._speed_limit_mode.action_item.set_enabled_buttons.assert_called_once_with(None if allowed else {0, 1, 2})
      panel._speed_limit_value_offset.set_visible.assert_called_once_with(offset != OffsetType.off)


def test_tici_missing_car_params_disables_assist_without_rewriting_selection():
  for cp, cp_sp in ((None, object()), (SimpleNamespace(brand="rivian"), None), (None, None)):
    params = MemoryParams({"SpeedLimitMode": int(Mode.assist), "SpeedLimitOffsetType": int(OffsetType.off)})
    panel = load_panel(SimpleNamespace(params=params, CP=cp, CP_SP=cp_sp))
    panel._update_state()
    assert params.get("SpeedLimitMode") == int(Mode.assist)
    panel._speed_limit_mode.action_item.set_enabled_buttons.assert_called_once_with({0, 1, 2})


def test_loss_chime_is_registered_default_on_and_in_sunnylink_key_set():
  from openpilot.sunnypilot.sunnylink.tools.generate_settings_schema import collect_all_keys
  from tools.rivpilot.tests.host_env import _key_table
  assert _key_table()[b'SpeedLimitAssistLossChime'] == ('BOOL', b'1')
  key_line = next(line for line in (ROOT / 'openpilot/common/params_keys.h').read_text().splitlines() if '"SpeedLimitAssistLossChime"' in line)
  assert 'PERSISTENT | BACKUP' in key_line
  assert 'SpeedLimitAssistLossChime' in collect_all_keys(json.loads(SCHEMA.read_text()))
  item = next(i for i in sla_items() if i['key'] == 'SpeedLimitAssistLossChime')
  assert item['widget'] == 'toggle'
  assert item['enablement'] == [{'type': 'offroad_only'}]


def test_tici_loss_chime_uses_existing_persistent_toggle():
  panel = load_panel(SimpleNamespace())
  toggle = Mock(return_value=object())
  namespace = panel._initialize_items.__globals__
  namespace.update(tr=lambda value: value, SPEED_LIMIT_MODE_BUTTONS=[], SPEED_LIMIT_OFFSET_TYPE_BUTTONS=[], SET_SPEED_CEILING_BUTTONS=[],
                   multiple_button_item_sp=Mock(), simple_button_item_sp=Mock(), option_item_sp=Mock(),
                   LineSeparatorSP=Mock(), toggle_item_sp=toggle)
  items = panel._initialize_items()
  calls = {call.kwargs['param']: call.kwargs for call in toggle.call_args_list}
  assert set(calls) == {'SpeedLimitAssistLossChime', 'SpeedLimitSignConfirmedRaise', 'RivPilotPersonalitySpeedOffset'}
  assert calls['SpeedLimitAssistLossChime']['title']() == 'Speed Limit Data Loss Chime'
  assert calls['SpeedLimitSignConfirmedRaise']['title']() == 'Sign-Confirmed Raise'
  assert calls['RivPilotPersonalitySpeedOffset']['title']() == 'Driving Profile Speed Offset'
  assert items.count(toggle.return_value) == 3


def flat_description(text):
  return " ".join(text.replace("\n", " ").split())


def test_schema_profile_offset_toggle_beside_offset_controls():
  # sunnylink.ai renders the schema the device publishes: the toggle must be in it, next to the offset
  # controls, changeable only while parked like its neighbours, and visible whatever the offset type
  # (the tici toggle has no offset-type visibility rule either).
  from openpilot.sunnypilot.sunnylink.tools.generate_settings_schema import collect_all_keys
  from tools.rivpilot.tests.host_env import _key_table
  assert _key_table()[b'RivPilotPersonalitySpeedOffset'] == ('BOOL', b'1')
  assert 'RivPilotPersonalitySpeedOffset' in collect_all_keys(json.loads(SCHEMA.read_text()))
  keys = [i['key'] for i in sla_items()]
  assert keys.index('RivPilotPersonalitySpeedOffset') == keys.index('SpeedLimitValueOffset') + 1
  item = next(i for i in sla_items() if i['key'] == 'RivPilotPersonalitySpeedOffset')
  assert item['widget'] == 'toggle'
  assert item['title'] == 'Driving Profile Speed Offset'
  assert PROFILE_OFFSET_WORDING in item['description']
  assert 'Off uses your configured offset.' in item['description']
  assert RECOVERY_WORDING in item['description']
  assert item['enablement'] == [{'type': 'offroad_only'}]
  assert 'visibility' not in item


class FakeWidget:
  def __init__(self, *args, **kwargs):
    self.args, self.kwargs = args, kwargs
    self.visible = self.enabled = True
    self.checked = self.value = None
    self._options = args[2] if len(args) > 2 else []

  def set_visible(self, visible):
    self.visible = visible

  def set_enabled(self, enabled):
    self.enabled = enabled

  def set_checked(self, checked):
    self.checked = checked

  def set_value(self, value):
    self.value = value

  def refresh(self):
    pass

  @property
  def is_visible(self):
    return self.visible() if callable(self.visible) else self.visible

  @property
  def is_enabled(self):
    return self.enabled() if callable(self.enabled) else self.enabled


def load_mici_driving(state):
  """Build the real mici DrivingLayoutMici class with its widgets replaced by recorders."""
  tree = ast.parse(MICI_DRIVING.read_text())
  classes: list[ast.stmt] = [node for node in tree.body if isinstance(node, ast.ClassDef)]
  scroller = type("NavScroller", (), {
    "__init__": lambda self: setattr(self, "_scroller", SimpleNamespace(add_widgets=lambda w: setattr(self, "widgets", w))),
    "show_event": lambda self: None, "_update_state": lambda self: None})
  namespace: dict[str, Any] = {"NavScroller": scroller, "BigParamControl": FakeWidget, "BigMultiParamToggle": FakeWidget,
                               "InitialCruiseSpeedButton": FakeWidget, "gui_app": Mock(), "restart_needed_callback": Mock(),
                               "ui_state": state, "PERSONALITY_TO_INT": []}
  exec(compile(ast.Module(body=classes, type_ignores=[]), str(MICI_DRIVING), "exec"), namespace)
  return namespace["DrivingLayoutMici"]()


def mici_state(params, brand="rivian", has_long=True, offroad=True):
  return SimpleNamespace(params=params, CP=None if brand is None else SimpleNamespace(brand=brand, pcmCruise=False),
                         has_longitudinal_control=has_long, update_params=lambda: None, is_offroad=lambda: offroad,
                         engaged=False, add_engaged_transition_callback=lambda cb: None)


def test_mici_profile_offset_toggle_beside_speed_limit_controls():
  layout = load_mici_driving(mici_state(MemoryParams({"SpeedLimitMode": 3})))
  toggle = layout._personality_offset_toggle
  assert toggle.args[:2] == ("driving profile speed offset", "RivPilotPersonalitySpeedOffset")
  assert PROFILE_OFFSET_WORDING in flat_description(toggle.kwargs["description"])
  assert "Off uses your configured offset." in flat_description(toggle.kwargs["description"])
  assert RECOVERY_WORDING in flat_description(toggle.kwargs["description"])
  # beside the other Speed Limit Assist controls
  assert layout.widgets.index(toggle) == layout.widgets.index(layout._speed_limit_mode) + 1
  assert layout.widgets.index(toggle) + 1 == layout.widgets.index(layout._sign_confirmed_raise_toggle)
  assert ("RivPilotPersonalitySpeedOffset", toggle) in layout._refresh_toggles


def test_mici_profile_offset_toggle_visibility_enablement_and_param_mirror():
  # Same rules as the mici sign-confirmed raise toggle: shown with Rivian openpilot longitudinal, changeable
  # only while parked; the offset type does not hide it (as in the tici panel).
  for brand, has_long, offroad, value, offset_type in product(("rivian", "toyota", None), (False, True), (False, True), (False, True),
                                                               OffsetType):
    params = MemoryParams({"SpeedLimitMode": 3, "SpeedLimitOffsetType": int(offset_type), "RivPilotPersonalitySpeedOffset": value})
    layout = load_mici_driving(mici_state(params, brand, has_long, offroad))
    layout.show_event()
    toggle, raise_toggle = layout._personality_offset_toggle, layout._sign_confirmed_raise_toggle
    case = (brand, has_long, offroad, value, offset_type)
    assert toggle.is_visible == (brand == "rivian" and has_long) == raise_toggle.is_visible, case
    assert toggle.is_enabled == offroad == raise_toggle.is_enabled, case
    assert toggle.checked is value, case
