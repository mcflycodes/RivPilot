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
                "SpeedLimitSignConfirmedRaise")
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
  namespace.update(tr=lambda value: value, SPEED_LIMIT_MODE_BUTTONS=[], SPEED_LIMIT_OFFSET_TYPE_BUTTONS=[],
                   multiple_button_item_sp=Mock(), simple_button_item_sp=Mock(), option_item_sp=Mock(),
                   LineSeparatorSP=Mock(), toggle_item_sp=toggle)
  items = panel._initialize_items()
  calls = {call.kwargs['param']: call.kwargs for call in toggle.call_args_list}
  assert set(calls) == {'SpeedLimitAssistLossChime', 'SpeedLimitSignConfirmedRaise', 'RivPilotPersonalitySpeedOffset'}
  assert calls['SpeedLimitAssistLossChime']['title']() == 'Speed Limit Data Loss Chime'
  assert calls['SpeedLimitSignConfirmedRaise']['title']() == 'Sign-Confirmed Raise'
  assert calls['RivPilotPersonalitySpeedOffset']['title']() == 'Driving Profile Speed Offset'
  assert items.count(toggle.return_value) == 3
