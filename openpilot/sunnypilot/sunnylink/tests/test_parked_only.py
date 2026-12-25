"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import base64
import contextlib
import json
import os
import tempfile
import time
from typing import Any
from unittest import mock

from opendbc.car.structs import car

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params, UnknownKeyName
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import (hold, is_held, leave, put_file, put_folder, put_link,
                                                                              start_environment, store_centering, store_tuning)
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (CENTERING_KEY, CHOICE_KEY, HOLD_ENV, HOLD_KEY, RETIRED_KEY, Configuration,
                                                                         Reading)
from openpilot.sunnypilot.sunnylink import parked_only
from openpilot.sunnypilot.sunnylink.backups import manager as backup_manager
from openpilot.sunnypilot.sunnylink.backups.manager import BackupManagerSP
from openpilot.sunnypilot.sunnylink.parked_only import (RemoteWriteRefused, check_remote_write, device_onroad,
                                                       parked_rules, refused_keys, schema_rules, writable_onroad)

OFFROAD = {"type": "offroad_only"}
LONG = {"type": "capability", "field": "has_longitudinal_control", "equals": True}


def just_parked():
  """A writer's own device state: valid, just arrived, and saying no drive has started."""
  return False, 0.0


def device_seen_as(state, made=None):
  """What a backup restore takes for its own subscriber to the device state, giving `state`."""
  class Seen:
    waited = None

    def __init__(self):
      if made is not None:
        made.append(self)

    def wait(self, seconds):
      self.waited = seconds

    def __call__(self):
      return state
  return Seen


def _param(key, equals=True):
  return {"type": "param", "key": key, "equals": equals}


def _schema(items, section_enablement=None, vehicle_items=None):
  section = {"id": "s", "items": items}
  if section_enablement is not None:
    section["enablement"] = section_enablement
  return {"panels": [{"id": "p", "sections": [section]}], "vehicle_settings": {"rivian": {"items": vehicle_items or []}}}


def _item(key, enablement, **extra):
  return {"key": key, "widget": "toggle", "enablement": enablement, **extra}


class Inputs:
  def __init__(self, params=None, capabilities=None, brand=None):
    self.params = params or {}
    self.capabilities = capabilities or {}
    self.brand = brand

  def current_brand(self):
    if self.brand is None:
      raise LookupError
    return self.brand

  def param(self, key):
    return self.params[key]

  def capability(self, field):
    return self.capabilities[field]


def _b64(value: str) -> str:
  return base64.b64encode(value.encode()).decode()


class TestRulesFromSchema(OpenpilotTestCase):
  def test_item_rule_anywhere_in_its_enablement(self):
    items = [_item("A", [OFFROAD, LONG]), _item("B", [LONG]), _item("C", [{"type": "all", "conditions": [LONG, OFFROAD]}]),
             _item("D", [{"type": "any", "conditions": [_param("X"), OFFROAD]}])]
    assert set(parked_rules(_schema(items))) == {"A", "C", "D"}

  def test_section_sub_panel_sub_item_option_and_vehicle_settings(self):
    sub_panel = {"id": "sp", "label": "", "trigger_key": "A", "items": [_item("S", [])]}
    items = [_item("A", [], sub_items=[_item("C", [])]),
             {"key": "O", "widget": "option", "options": [{"value": 0}, {"value": 1, "enablement": [OFFROAD]}]}]
    schema = _schema(items, section_enablement=[OFFROAD], vehicle_items=[_item("V", [OFFROAD]), _item("W", [LONG])])
    schema["panels"][0]["sections"][0]["sub_panels"] = [sub_panel]
    assert set(parked_rules(schema)) == {"A", "C", "S", "O", "V"}

  def test_comes_from_the_committed_schema(self):
    with open(parked_only.DEFINITION_PATH) as f:
      rules = parked_rules(json.load(f))
    # a sample from several pages, a section-level rule (custom ACC intervals) and a vehicle (brand) setting
    for key in ("Mads", "MadsSteeringMode", "OpenpilotEnabledToggle", "CustomAccShortPressIncrement", "TeslaCoopSteering",
                "TorqueParamsOverrideFriction"):
      assert key in rules, key
    for key in ("LongitudinalPersonality", "SpeedLimitOffsetType", "AlphaLongitudinalEnabled", "LongitudinalManeuverMode"):
      assert key not in rules, key

  def test_rivpilot_rules_are_added(self):
    rules = schema_rules()
    assert rules is not None
    for key in ("RivPilotFollowRelaxed", "RivPilotFollowStandard", "RivPilotFollowAggressive", "RivPilotSpeedRelaxed",
                "RivPilotSpeedStandard", "RivPilotSpeedAggressive", "SPStopDistance", "RivPilotPersonalitySpeedOffset",
                "SpeedLimitMode", "SpeedLimitOffsetType", "SpeedLimitValueOffset", "LongitudinalManeuverMode",
                "LateralManeuverMode", "Mads"):
      assert key in rules, key
    assert "LongitudinalPersonality" not in rules
    # every RivPilot key is a real param
    params = Params()
    for key in parked_only.RIVPILOT_PARKED_RULES:
      params.check_key(key)

  def test_lane_centering_is_parked_only(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS
    with open(parked_only.DEFINITION_PATH) as f:
      from_schema = parked_rules(json.load(f))
    rules = schema_rules()
    assert rules is not None
    for key in PARAM_KEYS:
      # parked-only on the Sunnylink page and, separately, in the RivPilot list
      assert key in from_schema and key in parked_only.RIVPILOT_PARKED_RULES, key
      for brand in ("rivian", "toyota", "mock", None):
        inputs = Inputs({"LaneCenteringEnabled": True, "LaneCenteringSingleLine": True}, {"brand": brand}, brand=brand)
        assert not writable_onroad(rules[key], inputs), (key, brand)
      assert refused_keys([key], True, rules, Inputs()) == [key]
      assert refused_keys([key], False, rules, Inputs()) == []

  def test_empty_or_truncated_schema_is_none(self):
    with tempfile.TemporaryDirectory() as d:
      for i, content in enumerate(({}, {"panels": []}, {"panels": [{"id": "p", "sections": [{"id": "s", "items": []}]}]}, [])):
        path = os.path.join(d, f"settings_ui_{i}.json")
        with open(path, "w") as f:
          json.dump(content, f)
        assert schema_rules(path) is None, content

  def test_unreadable_schema_is_none(self):
    with tempfile.TemporaryDirectory() as d:
      path = os.path.join(d, "settings_ui.json")
      with open(path, "w") as f:
        f.write("{not json")
      assert schema_rules(path) is None


class TestOnroadEvaluation(OpenpilotTestCase):
  def test_plain_offroad_rule_is_never_writable_onroad(self):
    assert not writable_onroad([[OFFROAD]], Inputs())
    assert not writable_onroad([[OFFROAD, LONG]], Inputs(capabilities={"has_longitudinal_control": True}))

  def test_any_with_another_way_through(self):
    # the torque override values: writable onroad when live override is on
    chain = [LONG, _param("Custom"), {"type": "any", "conditions": [_param("Override"), OFFROAD]}]
    caps = {"has_longitudinal_control": True}
    assert writable_onroad([chain], Inputs({"Custom": True, "Override": True}, caps))
    assert not writable_onroad([chain], Inputs({"Custom": True, "Override": False}, caps))
    assert not writable_onroad([chain], Inputs({"Custom": False, "Override": True}, caps))
    assert not writable_onroad([chain], Inputs({"Custom": True, "Override": True}, {"has_longitudinal_control": False}))

  def test_unknown_inputs_refuse(self):
    any_unknown = [{"type": "any", "conditions": [{"type": "not_engaged"}, OFFROAD]}]
    assert not writable_onroad([any_unknown], Inputs())
    assert not writable_onroad([[{"type": "any", "conditions": [_param("Missing"), OFFROAD]}]], Inputs())
    assert not writable_onroad([[{"type": "any", "conditions": [LONG, OFFROAD]}]], Inputs())
    assert not writable_onroad([[{"type": "any", "conditions": [{"type": "new_rule"}, OFFROAD]}]], Inputs())

  def test_rivian_only_camera_lock(self):
    chains = parked_only.RIVPILOT_PARKED_RULES["SpeedLimitMode"]
    assert not writable_onroad(chains, Inputs(brand="rivian"))
    assert writable_onroad(chains, Inputs(brand="toyota"))
    assert not writable_onroad(chains, Inputs())  # brand unknown
    assert not writable_onroad(chains, Inputs(brand="mock"))  # not recognized at start: may be a Rivian
    assert not writable_onroad(chains, Inputs(brand=""))
    assert not writable_onroad(parked_only.RIVPILOT_PARKED_RULES["RivPilotFollowStandard"], Inputs(brand="toyota"))

  def test_not_offroad_is_writable_onroad(self):
    assert writable_onroad([[{"type": "not", "condition": OFFROAD}]], Inputs())

  def test_param_compare(self):
    chain = [{"type": "any", "conditions": [{"type": "param_compare", "key": "N", "op": ">=", "value": 2}, OFFROAD]}]
    assert writable_onroad([chain], Inputs({"N": 3}))
    assert not writable_onroad([chain], Inputs({"N": 1}))
    assert not writable_onroad([chain], Inputs({"N": None}))

  def test_every_place_a_setting_appears_must_allow_it(self):
    assert not writable_onroad([[{"type": "any", "conditions": [_param("X"), OFFROAD]}], [OFFROAD]], Inputs({"X": True}))

  def test_refused_keys(self):
    rules = {"P": [[OFFROAD]]}
    assert refused_keys(["P", "Q"], True, rules, Inputs()) == ["P"]
    assert refused_keys(["P", "Q"], False, rules, Inputs()) == []
    # schema unreadable: every write is refused while onroad, none while parked
    assert refused_keys(["P", "Q"], True, None, Inputs()) == ["P", "Q"]
    assert refused_keys(["P", "Q"], False, None, Inputs()) == []


class TestDeviceState(OpenpilotTestCase):
  def test_onroad_from_is_offroad(self):
    params = Params()
    params.remove("IsOffroad")
    assert device_onroad(params)
    params.put_bool("IsOffroad", True, block=True)
    assert not device_onroad(params)
    params.put_bool("IsOffroad", False, block=True)
    assert device_onroad(params)

  def test_started_counts_as_onroad(self):
    params = Params()
    params.put_bool("IsOffroad", True, block=True)
    assert device_onroad(params, True)
    assert not device_onroad(params, False)
    assert not device_onroad(params, None)

  def test_unreadable_state_counts_as_onroad(self):
    class Broken:
      def get_bool(self, key):
        raise OSError("params unreadable")
    assert device_onroad(Broken())

  def test_check_remote_write_with_device_inputs(self):
    params = Params()
    params.put_bool("IsOffroad", False, block=True)
    with self.assertRaisesRegex(RemoteWriteRefused, "Mads"):
      check_remote_write(["Mads", "LongitudinalPersonality"], params, schema_rules(), "test")
    check_remote_write(["LongitudinalPersonality"], params, schema_rules(), "test")
    params.put_bool("IsOffroad", True, block=True)
    check_remote_write(["Mads"], params, schema_rules(), "test")

  def test_capabilities_from_car_params(self):
    # no CarParams: torque_allowed is False, so the torque override values stay parked-only even with override on
    params = Params()
    params.put_bool("IsOffroad", False, block=True)
    params.put_bool("CustomTorqueParams", True, block=True)
    params.put_bool("TorqueParamsOverrideEnabled", True, block=True)
    with self.assertRaises(RemoteWriteRefused):
      check_remote_write(["TorqueParamsOverrideFriction"], params, schema_rules(), "test")
    inputs = parked_only.DeviceRuleInputs(params)
    assert inputs.capability("torque_allowed") is False


# a backup's own spelling of each of lane centering's seven settings: a switch as True or False, a number as text
TUNING = {"LaneCenteringOffset": "0.29", "LaneCenteringE2EAuthority": "0.3", "LaneCenteringGain": "0.2", "LaneCenteringDeadband": "0.1",
          "LaneCenteringSingleLine": "True", "LaneCenteringSingleLineEdgeDist": "1.7", "LaneCenteringSingleLineLaneDist": "1.3"}
TUNED = {"LaneCenteringOffset": 0.29, "LaneCenteringE2EAuthority": 0.3, "LaneCenteringGain": 0.2, "LaneCenteringDeadband": 0.1,
         "LaneCenteringSingleLine": True, "LaneCenteringSingleLineEdgeDist": 1.7, "LaneCenteringSingleLineLaneDist": 1.3}


# the record that lane centering was turned on while parked, as the backup of a device where it was holds it
CHOSEN = {CHOICE_KEY: base64.b64encode(b"True").decode()}


def left_in_store(params) -> bytes | None:
  """What the store holds where an earlier build kept its Blendful switch: the file's bytes, None for no file."""
  path = params.get_param_path(RETIRED_KEY)
  if not os.path.lexists(path):
    return None
  with open(path, "rb") as f:
    return f.read()


class TestBlendfulIsNoSetting(OpenpilotTestCase):
  """Blendful is gone: no setting, no rule, nothing on the Sunnylink page, and nothing a request or a backup holds
  for it is ever stored. What they say of it only keeps lane centering from being turned on beside it."""

  def test_no_key_no_rule_and_nothing_on_the_page(self):
    params = Params()
    assert RETIRED_KEY.encode() not in params.all_keys()
    with self.assertRaises(UnknownKeyName):
      params.put_bool(RETIRED_KEY, True, block=True)
    rules = schema_rules()
    assert rules is not None and RETIRED_KEY not in rules and RETIRED_KEY not in parked_only.RIVPILOT_PARKED_RULES
    assert RETIRED_KEY not in parked_only.PARKED_EVIDENCE_KEYS
    assert set(TUNING) == set(TUNING_KEYS) and parked_only.PARKED_EVIDENCE_KEYS == {CENTERING_KEY, *TUNING_KEYS}
    with open(parked_only.DEFINITION_PATH) as f:
      page = f.read()
    assert "blendful" not in page.lower(), "the page Sunnylink shows has no such setting"
    src = os.path.join(os.path.dirname(parked_only.DEFINITION_PATH), "settings_ui_src")
    for folder, _, names in os.walk(src):
      for name in names:
        with open(os.path.join(folder, name)) as f:
          assert "blendful" not in f.read().lower(), name

  def test_what_a_request_or_a_backup_says_of_it(self):
    said = parked_only.retired_value
    assert said(None) is None, "not named"
    for off in (b"0", b"False", b"false", b"FALSE", b"no", "0", "False", False, bytearray(b"0")):
      assert said(off) is False, off
    # only a spelling of off is off: on, and anything that cannot be read as either
    for on in (b"1", b"True", b"true", b"yes", b"", b"2", b"0\n", b" 0", b"00", b"off", b"\xff\xfe", "1", "", True, 0, 1, 0.0, [], {}):
      assert said(on) is True, on

  def test_a_backup_turns_lane_centering_on_only_as_a_whole_configuration(self):
    whole = {CENTERING_KEY: True, **TUNED}
    verified = parked_only.verified_restore
    for retired in (None, False):
      assert verified(dict(whole), retired, "test", True) == whole
      assert verified({**whole, "IsMetric": True}, retired, "test", True) == {**whole, "IsMetric": True}
      # without the record that it was turned on while parked: all eight valid values are no choice. Put back off
      assert verified(dict(whole), retired, "test") == {**whole, CENTERING_KEY: False}
      for chosen in (False, None, 1, "True", b"1", [True]):
        assert verified(dict(whole), retired, "test", chosen) == {**whole, CENTERING_KEY: False}, chosen  # ty: ignore[invalid-argument-type]
    # beside Blendful: put back off, and everything else as it is
    assert verified(dict(whole), True, "test", True) == {**whole, CENTERING_KEY: False}
    # from a backup that holds the hold: put back off, whatever else it holds. Only exactly not held is not held
    not_exactly_off: tuple[Any, ...] = (True, None, 1, 0, "", "False", b"0", [False])
    for retired in (None, False, True):
      for held in not_exactly_off:
        assert verified(dict(whole), retired, "test", True, (), held) == {**whole, CENTERING_KEY: False}, held
        assert verified({CENTERING_KEY: False, **TUNED}, retired, "test", True, (), held) == {CENTERING_KEY: False, **TUNED}
        assert verified(dict(TUNED), retired, "test", True, (), held) == TUNED, "and it puts nothing back for a switch it does not name"
    assert verified(dict(whole), None, "test", True, (), False) == whole and verified(dict(whole), None, "test", True, held=False) == whole
    # without each of its seven own settings as a usable value: put back off
    for key in TUNING_KEYS:
      for retired in (None, False, True):
        without = {k: v for k, v in whole.items() if k != key}
        assert verified(without, retired, "test", True) == {**without, CENTERING_KEY: False}, key
        other = 1.0 if isinstance(whole[key], bool) else True  # a value of another setting's type
        for unusable in (None, "0.2", float("nan"), float("inf"), b"1", [0.2], 5.0, -5.0, 1, 0, other):
          assert verified({**whole, key: unusable}, retired, "test", True) == {**whole, key: unusable, CENTERING_KEY: False}, (key, unusable)
        # and where the backup held that setting as something no value was made of: put back off, with the rest
        assert verified(without, retired, "test", True, [key]) == {**without, CENTERING_KEY: False}
        assert verified(dict(whole), retired, "test", True, [key]) == {**whole, CENTERING_KEY: False}
    assert verified({CENTERING_KEY: True}, None, "test", True) == {CENTERING_KEY: False}, "the switch alone is no configuration"
    # a switch the backup held as neither on nor off is put back off: not left as it was, and never on
    for retired in (None, False, True):
      for chosen in (True, False):
        assert verified(dict(TUNED), retired, "test", chosen, [CENTERING_KEY]) == {**TUNED, CENTERING_KEY: False}
        assert verified({"IsMetric": True}, retired, "test", chosen, [CENTERING_KEY]) == {"IsMetric": True, CENTERING_KEY: False}
    # a switch that is off, or not in the backup, is left as the backup has it, whatever it says of Blendful or of the record
    for retired in (None, False, True):
      for chosen in (True, False):
        assert verified({CENTERING_KEY: False, **TUNED}, retired, "test", chosen) == {CENTERING_KEY: False, **TUNED}
        assert verified(dict(TUNED), retired, "test", chosen) == TUNED
        assert verified({}, retired, "test", chosen) == {}
        assert CENTERING_KEY not in verified({"IsMetric": True}, retired, "test", chosen), "neither Blendful nor the record puts anything of it back"
    # the order a backup holds them in is kept, and what is given is not changed
    given = {**TUNED, CENTERING_KEY: True, "IsMetric": True}
    assert list(verified(given, True, "test", True)) == list(given) and given[CENTERING_KEY] is True

  def test_a_write_that_turns_it_on_beside_blendful_named_on_is_refused_whole(self):
    params = Params()
    params.put_bool("IsOffroad", True, block=True)
    store_tuning(params)  # as every start leaves them: it is turned on only beside all seven of its own settings
    for brand in ("rivian", "toyota", None):
      if brand is not None:
        params.put("CarParamsPersistent", car.CarParams.new_message(brand=brand).to_bytes(), block=True)
      with self.subTest(brand=brand):
        params.put_bool(CENTERING_KEY, False, block=True)
        params.remove("IsMetric")
        written: list[str] = []
        with self.assertRaisesRegex(RemoteWriteRefused, "refused, nothing was saved: the request also turns on Blendful"):
          parked_only.write_guarded({"IsMetric": True, CENTERING_KEY: True}, params, schema_rules(), "test", written, device=just_parked, retired=True)
        assert written == [] and params.get(CENTERING_KEY) is False and params.get("IsMetric") is None
        # turned off, named off, or not named: saved
        parked_only.write_guarded({CENTERING_KEY: False}, params, schema_rules(), "test", written, device=just_parked, retired=True)
        for retired in (None, False):
          parked_only.write_guarded({CENTERING_KEY: True}, params, schema_rules(), "test", written, device=just_parked, retired=retired)
          assert params.get(CENTERING_KEY) is True
          params.put_bool(CENTERING_KEY, False, block=True)
        assert left_in_store(params) is None

  def _restoring(self, brand="rivian"):
    manager = BackupManagerSP.__new__(BackupManagerSP)
    manager.params = Params()
    manager.params.put_bool("IsOffroad", True, block=True)
    manager.params.remove("CarParamsPersistent")
    if brand is not None:
      manager.params.put("CarParamsPersistent", car.CarParams.new_message(brand=brand).to_bytes(), block=True)
    patcher = mock.patch.object(backup_manager, "DeviceStateSeen", device_seen_as(just_parked()))
    patcher.start()
    self.addCleanup(patcher.stop)
    return manager

  def _held(self, params):
    return {key: params.get(key) for key in (CENTERING_KEY, *TUNING_KEYS)}

  def _clear(self, params):
    for key in (CENTERING_KEY, CHOICE_KEY, *TUNING_KEYS, "LongitudinalPersonality"):
      params.remove(key)
    hold(params, None)
    leave(params, None)

  def test_a_backup_of_a_whole_lane_centering_configuration_is_put_back_on(self):
    # All eight values and the record that the switch was turned on while parked, with nothing of Blendful in the
    # backup or Blendful held as off, spelled as a backup spells a switch or as an older one did: the configuration
    # that was chosen where the backup was made. Put back by turn_on, which stores the record of this device's own
    named = (None, RETIRED_KEY), ("False", RETIRED_KEY)
    for brand, held in (("rivian", (*named, ("0", RETIRED_KEY), ("false", "blendful"), ("False", "BLENDFUL"))), ("toyota", named), (None, named)):
      manager = self._restoring(brand)
      for blendful, name in held:
        with self.subTest(brand=brand, blendful=blendful, name=name):
          self._clear(manager.params)
          config = {CENTERING_KEY: _b64("True"), **CHOSEN, **{key: _b64(value) for key, value in TUNING.items()}, "LongitudinalPersonality": _b64("2")}
          if blendful is not None:
            config = {name: _b64(blendful), **config}
          manager._apply_config(config)
          assert self._held(manager.params) == {CENTERING_KEY: True, **TUNED}
          assert manager.params.get("LongitudinalPersonality") == 2
          assert lane_correction.selection(manager.params) == lane_correction.CENTERING
          assert left_in_store(manager.params) is None, "nothing is stored for Blendful"
          # and it is kept by the starts after it, as a choice made on this device while parked
          from openpilot.sunnypilot.system.params_migration import settle_lane_centering
          assert settle_lane_centering(manager.params) == lane_correction.KEPT
    # every spelling of on for the record, in the store's own name or another case, and wherever the backup holds it
    manager = self._restoring()
    for name in (CHOICE_KEY, CHOICE_KEY.lower(), CHOICE_KEY.upper()):
      for said in ("True", "true", "1", "TRUE", "yes"):
        for first in (True, False):
          with self.subTest(name=name, said=said, first=first):
            self._clear(manager.params)
            config = {CENTERING_KEY: _b64("1"), **{key: _b64(value) for key, value in TUNING.items()}}
            manager._apply_config({name: _b64(said), **config} if first else {**config, name: _b64(said)})
            assert lane_correction.selection(manager.params) == lane_correction.CENTERING

  # each state of a device a backup may be made on, and whether lane centering runs there as a parked choice
  SOURCES = (("chosen while parked", True), ("chosen, the leftover off", True), ("off", False), ("off, the record left behind", False),
             ("on with no record", False), ("chosen, then held off in the store", False), ("chosen, held off by this start", False),
             ("chosen, the hold not plain", False), ("chosen, something in the hold's place", False), ("off, and held off", False),
             ("chosen beside Blendful on", False), ("chosen beside a leftover that cannot be read", False),
             ("chosen beside something in the leftover's place", False), ("the switch neither on nor off", False),
             ("the switch not a file", False), ("chosen, the store busy", False), ("chosen, the store not readable", False))

  def _source(self, manager, state: str):
    """That state on the device, with all seven of lane centering's own settings stored and valid. Returns what
    is entered around making the backup."""
    params = manager.params
    self._clear(params)
    for key, value in TUNED.items():
      params.put(key, value, block=True)
    around: list = []
    if state.startswith("chosen"):
      assert lane_correction.turn_on(params, lambda: True) == lane_correction.CONFIRMED
    elif state.startswith("off"):
      store_centering(params, False)
    if state == "chosen, the leftover off":
      leave(params, False)
    elif state == "off, the record left behind":
      put_file(params, CHOICE_KEY, b"1")
    elif state == "on with no record":
      store_centering(params, True, chosen=False)
    elif state in ("chosen, then held off in the store", "off, and held off"):
      hold(params, True)
    elif state == "chosen, held off by this start":
      around.append(mock.patch.dict(os.environ, {HOLD_ENV: "1"}))
    elif state == "chosen, the hold not plain":
      hold(params, b"")
    elif state == "chosen, something in the hold's place":
      put_folder(params, HOLD_KEY)
    elif state == "chosen beside Blendful on":
      leave(params, True)
    elif state == "chosen beside a leftover that cannot be read":
      leave(params, b"2")
    elif state == "chosen beside something in the leftover's place":
      put_folder(params, RETIRED_KEY)
    elif state == "the switch neither on nor off":
      put_file(params, CHOICE_KEY, b"1")
      put_file(params, CENTERING_KEY, b"2")
    elif state == "the switch not a file":
      put_file(params, CHOICE_KEY, b"1")
      put_link(params, CENTERING_KEY, "nowhere")
    elif state == "chosen, the store busy":
      around.append(mock.patch.object(backup_manager, "configuration", return_value=None))
    elif state == "chosen, the store not readable":
      around.append(mock.patch.object(backup_manager, "configuration", side_effect=OSError("no store")))
    return around

  def test_a_backup_made_on_this_build_is_put_back_as_it_was_chosen(self):
    # The whole way round: what this build puts in a backup of each state of the device, put back on a device
    # whose store holds nothing of lane centering, and what the starts after that make of it. Running as a parked
    # choice, it comes back on. Anything else comes back off. review follow-up: a device where it was chosen and
    # then held off, and one with the switch on and no record, used to make a backup holding the switch on, the
    # first of them with the record beside it, which put lane centering back on wherever nothing held it off
    from openpilot.sunnypilot.system.params_migration import settle_lane_centering
    on, off = _b64("True"), _b64("False")
    manager = self._restoring()
    for state, runs in self.SOURCES:
      with self.subTest(state=state):
        around = self._source(manager, state)
        with start_environment(), contextlib.ExitStack() as stack:
          for entered in around:
            stack.enter_context(entered)
          # what the device itself runs, read as its steering does: the last two only keep the backup from reading it
          assert lane_correction.centering_selected(manager.params) is (runs or state in ("chosen, the store busy", "chosen, the store not readable"))
          made = manager._collect_config_data()
        own = {key: value for key, value in made.items() if key.startswith("LaneCentering")}
        plainly_off = state in ("off", "off, the record left behind")
        # no one reading of the whole of it could be had: none of its seven own settings is in the backup either,
        # which would have been collected one at a time, from before and after whatever kept the store busy
        unread = state in ("chosen, the store busy", "chosen, the store not readable")
        expected = {CENTERING_KEY: on, CHOICE_KEY: on} if runs else {CENTERING_KEY: off} if plainly_off else {CENTERING_KEY: off, HOLD_KEY: on}
        assert own == {**expected, **({} if unread else {key: _b64(value) for key, value in TUNING.items()})}
        # the record is in a backup only as on, beside a switch that is on. Nothing else in it reads as a choice
        assert (CHOICE_KEY in made) is runs and (made[CENTERING_KEY] == on) is runs
        assert RETIRED_KEY not in made and [key for key in made if key.lower() in (CHOICE_KEY.lower(), HOLD_KEY.lower())] == list(expected)[1:]
        sent = json.dumps(made)
        for target in ("holds nothing of lane centering", "has it on as its own parked choice"):
          with self.subTest(target=target):
            self._clear(manager.params)  # another device, or this one after a reset: no hold, nothing of lane centering
            if target.startswith("has"):
              for key, value in TUNED.items():
                manager.params.put(key, value, block=True)
              assert lane_correction.turn_on(manager.params, lambda: True) == lane_correction.CONFIRMED
            with start_environment():
              if runs:
                manager._apply_config(json.loads(sent, object_pairs_hook=backup_manager.NamedValues))
              else:
                with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")), \
                     mock.patch.object(lane_correction, "turn_on", side_effect=AssertionError("turned on")):
                  manager._apply_config(json.loads(sent, object_pairs_hook=backup_manager.NamedValues))
              # its own settings are the backup's, or, where the backup holds none, as the device had them: none, or its own
              kept: dict[str, Any] = dict(TUNED) if not unread or target.startswith("has") else dict.fromkeys(TUNING_KEYS)
              assert self._held(manager.params) == {CENTERING_KEY: runs, **kept}
              assert lane_correction.centering_selected(manager.params) is runs
              assert (manager.params.get(CHOICE_KEY) is True) is runs, "the record is turn_on's own, and never the backup's"
              assert not is_held(manager.params), "no hold is put on the device it is put back on"
              # the starts after it, each a new manager process
              for _ in range(2):
                os.environ.pop(HOLD_ENV, None)
                assert settle_lane_centering(manager.params) == (lane_correction.KEPT if runs else lane_correction.NOT_ON)
                assert lane_correction.centering_selected(manager.params) is runs
                manager.params.clear_all(backup_manager.ParamKeyFlag.CLEAR_ON_MANAGER_START)
                assert lane_correction.centering_selected(manager.params) is runs
              manager.params.put_bool("IsOffroad", True, block=True)  # which that cleanup cleared: parked again
    self._clear(manager.params)

  def test_a_backup_holds_lane_centering_on_only_with_the_settings_it_was_on_with(self):
    # review follow-up, each step made by the test and none left to timing. A backup collects the settings one at
    # a time. Lane centering is off, and one of its own settings has been collected. A parked request then
    # changes that setting and turns lane centering on. The switch and its record were read after that, apart
    # from the settings: the backup held lane centering on beside the value from before, a configuration nobody
    # chose together, and a restore put it back as one
    on, off = _b64("True"), _b64("False")
    gain = "LaneCenteringGain"
    manager = self._restoring()
    params = manager.params
    collect = backup_manager.get_param_as_byte
    for was_on in (False, True):
      with self.subTest(was_on=was_on):
        self._clear(params)
        for key, value in TUNED.items():
          params.put(key, value, block=True)
        if was_on:
          assert lane_correction.turn_on(params, lambda: True) == lane_correction.CONFIRMED
        else:
          store_centering(params, False)
        written = []

        def collect_then_written(name, *args, collect=collect, written=written, was_on=was_on, **kwargs):
          value = collect(name, *args, **kwargs)
          if name == gain:  # collected as it was, and only then changed by another writer, parked
            assert value == b"0.2" and not written
            other = Params()
            if was_on:
              assert lane_correction.turn_off(other, lambda: True) == lane_correction.CONFIRMED
            assert lane_correction.store_value(other, name, 0.8, lambda: True) == lane_correction.CONFIRMED
            if not was_on:
              assert lane_correction.turn_on(other, lambda: True) == lane_correction.CONFIRMED
            written.append(name)
          return value

        with mock.patch.object(backup_manager, "get_param_as_byte", collect_then_written), start_environment():
          made = manager._collect_config_data()
        assert written == [gain] and lane_correction.centering_selected(params) is not was_on
        own = {key: value for key, value in made.items() if key.startswith("LaneCentering")}
        tuning = {key: _b64(value) for key, value in TUNING.items()}
        if was_on:
          # turned off since: off, which is a choice of nothing, and with every one of its settings as the store
          # held them at the one moment it was read as off (review follow-up: the gain was in it as collected
          # before that writer's change, beside six that could have been collected after it)
          assert own == {CENTERING_KEY: off, **tuning, gain: _b64("0.8")}
        else:
          # on, with every one of its settings as the store held them at the moment it was read as on
          assert own == {CENTERING_KEY: on, CHOICE_KEY: on, **tuning, gain: _b64("0.8")}
        # put back on a device that holds nothing of lane centering, and through the starts after it
        from openpilot.sunnypilot.system.params_migration import settle_lane_centering
        self._clear(params)
        with start_environment():
          manager._apply_config(json.loads(json.dumps(made), object_pairs_hook=backup_manager.NamedValues))
          assert self._held(params) == {CENTERING_KEY: not was_on, **TUNED, gain: 0.8}
          assert lane_correction.centering_selected(params) is not was_on
          assert settle_lane_centering(params) == (lane_correction.NOT_ON if was_on else lane_correction.KEPT)
    # on beside a setting of its own that no start would keep it on with, which nothing here leaves and something
    # that goes round every writer can: not a whole configuration, so off and held in the backup
    self._clear(params)
    for key, value in TUNED.items():
      params.put(key, value, block=True)
    assert lane_correction.turn_on(params, lambda: True) == lane_correction.CONFIRMED
    for contents, backed_up_as in ((None, None), (b"5.0", _b64("5.0")), (b"", None)):
      with self.subTest(gain=contents):
        put_file(params, gain, contents)
        assert not lane_correction.centering_selected(params), "nor is it steered with, as the steering process reads it"
        with start_environment():
          made = manager._collect_config_data()
        assert made[CENTERING_KEY] == off and made[HOLD_KEY] == on and CHOICE_KEY not in made
        # the other six as that reading held them, and the seventh only where it is a number at all
        assert {key: made.get(key) for key in TUNING} == {**{key: _b64(value) for key, value in TUNING.items()}, gain: backed_up_as}
    self._clear(params)

  def test_a_backup_of_a_setting_alone_completes_no_choice_after_a_start_that_could_store_nothing(self):
    # review follow-up: the switch on beside its record, one setting of its own missing, and a start that could
    # store nothing and holds lane centering off in its environment alone. A backup that holds that setting, and
    # not the switch or the switch as off, was put back as it is: the configuration was complete, and the start
    # after it kept lane centering on with nobody choosing it
    from openpilot.sunnypilot.system.params_migration import settle_lane_centering
    gain = "LaneCenteringGain"
    manager = self._restoring()
    params = manager.params
    for name, sent in (("the backup does not hold the switch", {}), ("the backup holds the switch as off", {CENTERING_KEY: _b64("0")})):
      with self.subTest(case=name), start_environment():
        self._clear(params)
        for key, value in TUNED.items():
          params.put(key, value, block=True)
        assert lane_correction.turn_on(params, lambda: True) == lane_correction.CONFIRMED
        put_file(params, gain, None)
        os.environ[HOLD_ENV] = "1"  # all that start could do
        assert not lane_correction.off_in_store(params) and not lane_correction.centering_selected(params)
        manager._apply_config({**sent, gain: _b64("0.2")})
        assert params.get(gain) == 0.2 and lane_correction.off_in_store(params)
        assert params.get(CENTERING_KEY) is False and params.get(CHOICE_KEY) is None, "stored off first, as that start would have"
        del os.environ[HOLD_ENV]  # the start after it: a new manager process
        assert settle_lane_centering(params) == lane_correction.NOT_ON and not lane_correction.centering_selected(params)
    self._clear(params)

  def test_a_backup_made_where_lane_centering_did_not_run_turns_it_on_nowhere(self):
    # What such a backup holds, put back by anything that reads a backup: this build, and a build that knows
    # nothing of the record or of the hold and puts back every switch it finds. The switch is in it as off
    made = parked_only.backed_up
    on, off = _b64("True"), _b64("False")
    tuning = {key: _b64(value) for key, value in TUNING.items()}
    collected = {CENTERING_KEY: on, CHOICE_KEY: on, HOLD_KEY: off, "IsMetric": on, **tuning}  # as the store's files read, key by key
    readings = [Reading(retired, switch, chosen, held) for retired in (None, False, True) for switch in (None, False, True)
                for chosen in (False, True) for held in (False, True)]
    assert len(readings) == 36
    # Its seven own settings as the same reading held them (review follow-up): all of them usable, none that could
    # be told, one of them missing, and one that is no value of it. On goes into a backup only with the first
    # Where it is not on in the backup, each of the seven is in it as that same reading held it, where it held it as
    # a value of the setting's own type, and never as it was collected (`together`: what the backup holds of them)
    whole = dict(TUNED)
    without_gain = {key: value for key, value in tuning.items() if key != "LaneCenteringGain"}
    without_switch = {key: value for key, value in tuning.items() if key != "LaneCenteringSingleLine"}
    owns: tuple[Any, ...] = (  # each with what a backup holds of the seven for it
      (whole, tuning), (None, {}), ({key: value for key, value in TUNED.items() if key != "LaneCenteringGain"}, without_gain),
      ({**TUNED, "LaneCenteringGain": 5.0}, {**tuning, "LaneCenteringGain": _b64("5.0")}), ({**TUNED, "LaneCenteringSingleLine": 1.0}, without_switch),
      ({**TUNED, "LaneCenteringGain": float("nan")}, without_gain), ({**TUNED, "LaneCenteringGain": 1}, without_gain),
      ({}, {}), (dict(TUNING), {}), (list(TUNED), {}))
    stale = {key: _b64("0.05") for key in TUNING}  # what was collected for them one at a time: in no backup
    collected = {**collected, **stale}
    for read in readings:
      for own, together in owns:
        with self.subTest(read=read, own=own):
          runs = read == Reading(False, True, True, False) and own is whole  # a switch held as 1.0 equals one held as on, and is none
          assert (read == Reading(False, True, True, False)) is (lane_correction.selected(*read.pair) == lane_correction.CENTERING)
          for config in (dict(collected), {key: value for key, value in collected.items() if key != CENTERING_KEY}, {"IsMetric": on}, {}):
            before = dict(config)
            backup = made(config, Configuration(read, own))
            assert config == before, "what was collected is not changed"
            rest = {key: value for key, value in config.items() if key not in (CENTERING_KEY, CHOICE_KEY, HOLD_KEY, *TUNING)}
            if runs:
              # all nine from the one reading, whatever was collected for them key by key, and where nothing was
              assert backup == {**rest, **tuning, CENTERING_KEY: on, CHOICE_KEY: on}
              continue
            assert {key: value for key, value in backup.items() if key in rest} == rest and set(rest) <= set(backup)
            if read.switch is False and not read.held:
              assert backup == {**rest, **together, **({CENTERING_KEY: off} if CENTERING_KEY in config else {})}
            else:
              assert backup == {**rest, **together, CENTERING_KEY: off, HOLD_KEY: on}
            assert on not in (backup.get(CENTERING_KEY), backup.get(CHOICE_KEY)), "nothing in it reads as on"
            assert not [key for key in TUNING if backup.get(key) == stale[key]], "nor is any setting in it as collected"
    # on with its settings as the one reading held them, and not as they were collected one at a time before it
    chosen = Reading(False, True, True, False)
    mixed = made({**collected, "LaneCenteringGain": _b64("0.2")}, Configuration(chosen, {**TUNED, "LaneCenteringGain": 0.8}))
    assert mixed == {"IsMetric": on, **tuning, "LaneCenteringGain": _b64("0.8"), CENTERING_KEY: on, CHOICE_KEY: on}
    # and off with them as the one reading held them, as the store itself gives a reading that is not whole: the
    # seven it could make a value of (`each`), and none as one whole (`own`)
    off_now = Reading(False, False, False, False)
    partly = {key: value for key, value in TUNED.items() if key != "LaneCenteringDeadband"}
    assert made(dict(collected), Configuration(off_now, None, {**partly, "LaneCenteringGain": 0.8})) == \
           {"IsMetric": on, **{key: value for key, value in tuning.items() if key != "LaneCenteringDeadband"}, "LaneCenteringGain": _b64("0.8"),
            CENTERING_KEY: off}
    assert made(dict(collected), Configuration(off_now, None, {})) == {"IsMetric": on, CENTERING_KEY: off}
    # the store busy: nothing is known of it, and none of the seven is in the backup
    assert made(dict(collected), None) == {"IsMetric": on, CENTERING_KEY: off, HOLD_KEY: on}
    assert made({}, None) == {CENTERING_KEY: off, HOLD_KEY: on}
    # and a reading that is no reading of the whole of it (what this function was handed before) is not known either
    for unknown in (chosen, (chosen, dict(TUNED)), Configuration(None, dict(TUNED)), Configuration((None, True, True, False), dict(TUNED))):  # ty: ignore[invalid-argument-type]
      assert made(dict(collected), unknown) == {"IsMetric": on, CENTERING_KEY: off, HOLD_KEY: on}, unknown  # ty: ignore[invalid-argument-type]
    # what a backup that names the hold says of it: not held only for a spelling of off, as text that is base64
    sent = parked_only.hold_sent
    for said in ("False", "false", "FALSE", "0", "no"):
      assert sent(_b64(said)) is False, said
    for said in ("True", "true", "1", "yes", "", "2", "off", "0\n", " 0", "00", "held"):
      assert sent(_b64(said)) is True, said
    for not_text in (None, True, False, 0, 1, b"MA==", ["MA=="], {}, "###", "MA", "0", "False"):
      assert sent(not_text) is True, not_text

  def test_a_backup_that_holds_the_hold_never_puts_lane_centering_back_on(self):
    # review follow-up: a backup that says lane centering was held off where it was made, however it came to hold
    # the switch on and the record beside it: made by hand, or changed on its way. Put back off, in any case of
    # the name and wherever the backup holds it, and it stays off through the starts after it
    from openpilot.sunnypilot.system.params_migration import settle_lane_centering
    whole = {CENTERING_KEY: _b64("True"), **CHOSEN, **{key: _b64(value) for key, value in TUNING.items()}, "LongitudinalPersonality": _b64("2")}
    every = [(HOLD_KEY, said, first, None) for first in (True, False)
             for said in (_b64("True"), _b64("1"), _b64("true"), _b64("yes"), _b64(""), _b64("2"), "###", None, True, 1, ["MQ=="])]
    every += [(name, _b64("True"), first, stored) for name in (HOLD_KEY, HOLD_KEY.lower(), HOLD_KEY.upper())
              for first in (True, False) for stored in (None, True)]
    for brand in ("rivian", "toyota", None):
      manager = self._restoring(brand)
      for name, said, first, stored in every if brand == "rivian" else every[:1]:
        with self.subTest(brand=brand, name=name, said=said, first=first, stored=stored):
          self._clear(manager.params)
          if stored:  # chosen on this device, parked, before the restore: the backup says off, and off it is
            store_centering(manager.params, True)
          with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")), \
               mock.patch.object(lane_correction, "turn_on", side_effect=AssertionError("turned on")), start_environment():
            manager._apply_config({name: said, **whole} if first else {**whole, name: said})
            assert manager.params.get(CENTERING_KEY) is False and not lane_correction.centering_selected(manager.params)
            assert manager.params.get(CHOICE_KEY) is None and not is_held(manager.params)
            assert {key: manager.params.get(key) for key in TUNING} == TUNED and manager.params.get("LongitudinalPersonality") == 2
            assert settle_lane_centering(manager.params) == lane_correction.NOT_ON
            assert not lane_correction.centering_selected(manager.params)
    # held as a spelling of off, it says nothing against the rest of the backup
    manager = self._restoring()
    for said in ("False", "0", "false", "no"):
      self._clear(manager.params)
      manager._apply_config({HOLD_KEY: _b64(said), **whole})
      assert lane_correction.centering_selected(manager.params) and not is_held(manager.params)
    # twice, it is a backup that names a setting twice, like any other
    for pairs in ([(HOLD_KEY, _b64("False")), *whole.items(), (HOLD_KEY, _b64("True"))],
                  [(HOLD_KEY, _b64("True")), *whole.items(), (HOLD_KEY.lower(), _b64("False"))]):
      self._clear(manager.params)
      with self.assertRaisesRegex(RemoteWriteRefused, "refused, nothing was restored: the backup names a setting more than once: "):
        manager._apply_config(backup_manager.NamedValues(pairs))
      assert manager.params.get(CENTERING_KEY) is None and manager.params.get("LongitudinalPersonality") is None

  def test_a_backup_without_the_record_of_a_parked_choice_puts_the_switch_back_off(self):
    # A backup made by a build that declared lane centering on by default holds the switch on and all seven of its
    # settings, each one valid, whether anybody chose it or not. It has no record that it was turned on while
    # parked, and all eight values cannot stand in for one: the switch is put back off, the seven are put back as
    # they are, and nothing turns it on. The same for a record that is anything but a spelling of on
    whole = {CENTERING_KEY: _b64("True"), **{key: _b64(value) for key, value in TUNING.items()}, "LongitudinalPersonality": _b64("2")}
    records: list[dict] = [{}, *({CHOICE_KEY: _b64(said)} for said in ("False", "0", "false", "no", "", "2", "on", "True ", " 1", "1\n", "t", "y"))]
    records += [{CHOICE_KEY: sent} for sent in ("###", "VHJ1ZQ", None, True, 1, ["VHJ1ZQ=="])]  # not base64 text, or no text at all
    for brand in ("rivian", "toyota", None):
      manager = self._restoring(brand)
      for index, record in enumerate(records if brand == "rivian" else records[:2]):
        for stored in (None, False, True) if index < 3 else (True,):
          with self.subTest(brand=brand, record=record, stored=stored):
            self._clear(manager.params)
            if stored is not None:
              store_centering(manager.params, stored)  # True: chosen on this device, parked, before the restore
            with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")), \
                 mock.patch.object(lane_correction, "turn_on", side_effect=AssertionError("turned on")):
              manager._apply_config({**record, **whole})
            assert manager.params.get(CENTERING_KEY) is False, "the backup names the switch, so it is put back: off"
            assert not lane_correction.centering_selected(manager.params)
            assert {key: manager.params.get(key) for key in TUNING} == TUNED and manager.params.get("LongitudinalPersonality") == 2
            assert manager.params.get(CHOICE_KEY) is None, "and no record of a choice is left or put there"
            # the starts after it leave it off, with all eight stored and valid
            from openpilot.sunnypilot.system.params_migration import settle_lane_centering
            assert settle_lane_centering(manager.params) == lane_correction.NOT_ON
            assert not lane_correction.centering_selected(manager.params)

  def test_the_record_and_the_hold_are_never_put_back_from_a_backup(self):
    # The record is stored by turning lane centering on, parked, and by nothing else. A backup that holds it as on
    # beside a switch that is off, or with no switch at all, puts nothing of it back, so a switch stored on
    # afterwards by anything else is still no choice. The hold is the device's own and is not in a backup
    manager = self._restoring()
    assert CHOICE_KEY.encode() in manager.params.all_keys(backup_manager.ParamKeyFlag.BACKUP)
    assert HOLD_KEY.encode() not in manager.params.all_keys(backup_manager.ParamKeyFlag.BACKUP)
    assert manager.params.get_default_value(CHOICE_KEY) is None and manager.params.get_default_value(HOLD_KEY) is None
    for config in ({**CHOSEN}, {**CHOSEN, CENTERING_KEY: _b64("0")}, {**CHOSEN, **{key: _b64(value) for key, value in TUNING.items()}},
                   {CHOICE_KEY.lower(): _b64("1"), "LongitudinalPersonality": _b64("2")}):
      with self.subTest(config=list(config)):
        self._clear(manager.params)
        manager._apply_config(config)
        assert manager.params.get(CHOICE_KEY) is None and not os.path.lexists(manager.params.get_param_path(CHOICE_KEY))
        manager.params.put_bool(CENTERING_KEY, True, block=True)
        assert lane_correction.stored(manager.params) == (False, None) and not lane_correction.centering_selected(manager.params)
    # a hold on this device is not lifted by a backup, whatever it holds under that name, and while it is there
    # lane centering is not put back on: the restore says the switch could not be stored
    whole = {CENTERING_KEY: _b64("True"), **CHOSEN, **{key: _b64(value) for key, value in TUNING.items()}}
    for said in ("0", "False"):
      for name in (HOLD_KEY, HOLD_KEY.lower()):
        with self.subTest(hold=said, name=name):
          self._clear(manager.params)
          hold(manager.params, True)
          with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {CENTERING_KEY} could not be stored"):
            manager._apply_config({name: _b64(said), **whole})
          assert is_held(manager.params) and not lane_correction.centering_selected(manager.params)
          assert manager.params.get(CENTERING_KEY) is None and manager.params.get(CHOICE_KEY) is None
    # the same for a backup that holds the hold itself: its switch is put back off, and the device's hold stays
    for said in ("", "1", "True"):
      self._clear(manager.params)
      hold(manager.params, True)
      manager._apply_config({HOLD_KEY: _b64(said), **whole})
      assert is_held(manager.params) and not lane_correction.centering_selected(manager.params)
      assert manager.params.get(CENTERING_KEY) is False and manager.params.get(CHOICE_KEY) is None
    # and a backup cannot put a hold there either. What it says by holding one is that lane centering did not run
    # where it was made, so it is not put back on (test_a_backup_that_holds_the_hold_never_puts_lane_centering_back_on)
    self._clear(manager.params)
    manager._apply_config({HOLD_KEY: _b64("1"), **whole})
    assert not is_held(manager.params) and not lane_correction.centering_selected(manager.params)
    assert manager.params.get(CENTERING_KEY) is False and not os.path.lexists(manager.params.get_param_path(HOLD_KEY))

  def test_a_backup_that_names_a_setting_twice_in_any_case_is_refused_whole(self):
    # The store has one setting for a name whatever its case, and a restore finds it by the name in any case. A
    # backup that holds two values for it does not say which it means, and the second would otherwise win: an off
    # then an on, a Blendful that is off then one that is on. Nothing of such a backup is put back
    manager = self._restoring()
    on, off = _b64("True"), _b64("False")
    tuning = [(key, _b64(value)) for key, value in TUNING.items()]
    chosen = [(CHOICE_KEY, on)]
    cases = {
      "the switch twice, exactly": [(CENTERING_KEY, off), *tuning, *chosen, (CENTERING_KEY, on)],
      "the switch twice, on first": [(CENTERING_KEY, on), *tuning, *chosen, (CENTERING_KEY, off)],
      "the switch in another case": [(CENTERING_KEY, off), *tuning, *chosen, (CENTERING_KEY.lower(), on)],
      "the switch in two other cases": [(CENTERING_KEY.upper(), on), *tuning, *chosen, (CENTERING_KEY.lower(), on)],
      "Blendful off then on": [(RETIRED_KEY, off), (CENTERING_KEY, on), *tuning, *chosen, (RETIRED_KEY, on)],
      "Blendful on then off": [(RETIRED_KEY, on), (CENTERING_KEY, on), *tuning, *chosen, (RETIRED_KEY, off)],
      "Blendful in another case": [(RETIRED_KEY.lower(), on), (CENTERING_KEY, on), *tuning, *chosen, (RETIRED_KEY, off)],
      "Blendful in two other cases": [(RETIRED_KEY.upper(), off), (CENTERING_KEY, on), *tuning, *chosen, (RETIRED_KEY.lower(), on)],
      "the record twice": [(CHOICE_KEY, off), (CENTERING_KEY, on), *tuning, (CHOICE_KEY, on)],
      "the record in another case": [(CHOICE_KEY.lower(), off), (CENTERING_KEY, on), *tuning, *chosen],
      "one of its settings twice": [(CENTERING_KEY, on), *tuning, *chosen, ("LaneCenteringGain", _b64("0.9"))],
      "one of its settings in another case": [(CENTERING_KEY, on), *tuning, *chosen, ("lanecenteringgain", _b64("0.2"))],
      "another setting twice": [("LongitudinalPersonality", _b64("0")), ("longitudinalpersonality", _b64("2"))],
    }
    for name, pairs in cases.items():
      for order in (pairs, list(reversed(pairs))):
        for stored in (False, True):
          with self.subTest(case=name, stored=stored):
            self._clear(manager.params)
            store_tuning(manager.params)  # as every start leaves them: stored on, it is on only beside all seven of its own settings
            store_centering(manager.params, stored)
            manager.params.put("LongitudinalPersonality", 1, block=True)
            before = self._held(manager.params)
            with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")), \
                 mock.patch.object(parked_only, "turn_off", side_effect=AssertionError("turned off")), \
                 self.assertRaisesRegex(RemoteWriteRefused, "refused, nothing was restored: the backup names a setting more than once: "):
              manager._apply_config(backup_manager.NamedValues(order))
            assert self._held(manager.params) == before and manager.params.get("LongitudinalPersonality") == 1
            assert lane_correction.stored(manager.params) == (False, stored) and left_in_store(manager.params) is None
    # A backup is read as every name and value it holds, so one name held twice is seen: read as a dict, the last
    # of them would silently be the only one
    text = json.dumps({CENTERING_KEY: off, **dict(tuning), **CHOSEN})[:-1] + f', "{CENTERING_KEY}": "{on}"}}'
    assert json.loads(text)[CENTERING_KEY] == on, "what reading it as a dict would have made of it"
    read = json.loads(text, object_pairs_hook=backup_manager.NamedValues)
    assert isinstance(read, backup_manager.NamedValues) and [key for key, _ in read].count(CENTERING_KEY) == 2
    self._clear(manager.params)
    with self.assertRaisesRegex(RemoteWriteRefused, f"names a setting more than once: {CENTERING_KEY}"):
      manager._apply_config(read)
    assert manager.params.get(CENTERING_KEY) is None
    with open(backup_manager.__file__) as f:
      assert "json.loads(config_json, object_pairs_hook=NamedValues)" in f.read(), "and that is how restore_backup reads it"
    # the same names once each are a backup like any other, read either way
    self._clear(manager.params)
    manager._apply_config(json.loads(json.dumps({CENTERING_KEY: on, **dict(tuning), **CHOSEN}), object_pairs_hook=backup_manager.NamedValues))
    assert lane_correction.centering_selected(manager.params)
    # no two settings of the store differ only by case, so a name in any case is one setting
    names = [key.decode() for key in manager.params.all_keys()]
    assert len({name.lower() for name in names}) == len(names) and RETIRED_KEY.lower() not in {name.lower() for name in names}

  def test_a_backup_that_holds_the_switch_as_neither_on_nor_off_puts_it_back_off(self):
    # Text for the switch that is no spelling of on or of off. The general decoding takes every such text for off,
    # and "no change" would leave an on in the store that the backup did not ask for. Here the switch is put back
    # off, whatever the store held and whatever else the backup holds, and it is never taken for on
    manager = self._restoring()
    texts = ("", " ", "2", "-1", "on", "off", "t", "f", "y", "n", "Truee", "1 ", " 1", "True\n", "\n0", "0.0", "1.0", "None", "null", "é", "yes!", "0;1")
    sends = [_b64(text) for text in texts] + ["###", "VHJ1ZQ", None, True, False, 1, 0, 1.0, ["MQ=="], {"on": True}]
    for index, sent in enumerate(sends):
      # each of them over a switch that is on, which is the one a wrong reading would leave on or turn on. The
      # first few also over one that is off or not stored, and under the switch's name in another case
      for stored in (None, False, True) if index < 4 else (True,):
        for name in (CENTERING_KEY, CENTERING_KEY.lower()) if index < 4 else (CENTERING_KEY,):
          with self.subTest(sent=sent, stored=stored, name=name):
            self._clear(manager.params)
            if stored is not None:
              store_centering(manager.params, stored)
            config = {name: sent, **CHOSEN, **{key: _b64(value) for key, value in TUNING.items()}, "LongitudinalPersonality": _b64("2")}
            with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")), \
                 mock.patch.object(lane_correction, "turn_on", side_effect=AssertionError("turned on")):
              manager._apply_config(config)
            assert manager.params.get(CENTERING_KEY) is False and not lane_correction.centering_selected(manager.params)
            assert manager.params.get(CHOICE_KEY) is None
            assert {key: manager.params.get(key) for key in TUNING} == TUNED and manager.params.get("LongitudinalPersonality") == 2
    # each spelling of on and of off is that, in any case
    for text, value in (("True", True), ("False", False), ("1", True), ("0", False), ("true", True), ("FALSE", False), ("yes", True), ("No", False)):
      with self.subTest(text=text):
        self._clear(manager.params)
        store_centering(manager.params, not value)
        manager._apply_config({CENTERING_KEY: _b64(text), **CHOSEN, **{key: _b64(held) for key, held in TUNING.items()}})
        assert lane_correction.stored(manager.params) == (False, value)

  def test_the_switch_is_put_back_on_last_and_by_turn_on_alone(self):
    manager = self._restoring()
    self._clear(manager.params)
    order: list[str] = []
    real_put, real_put_bool = Params.put, Params.put_bool

    def put(params, key, value, block=False, real=real_put):
      order.append(key)
      real(params, key, value, block)

    config = {CENTERING_KEY: _b64("1"), **CHOSEN, "LongitudinalPersonality": _b64("2"), **{key: _b64(value) for key, value in TUNING.items()}}
    with mock.patch.object(Params, "put", put), mock.patch.object(Params, "put_bool", lambda *a, **k: put(*a, **k, real=real_put_bool)):
      manager._apply_config(config)
    # the record is turn_on's own write, straight before the switch: the backup's is not put back where it stands
    assert order == ["LongitudinalPersonality", *TUNING, CHOICE_KEY, CENTERING_KEY], order
    # one of its own settings that does not land stops the restore before the switch
    self._clear(manager.params)

    def dropping(params, key, value, block=False):
      if key != "LaneCenteringSingleLineLaneDist":
        real_put(params, key, value, block)

    with mock.patch.object(Params, "put", dropping), \
         self.assertRaisesRegex(RemoteWriteRefused, "not saved: LaneCenteringSingleLineLaneDist could not be stored"):
      manager._apply_config(config)
    assert manager.params.get(CENTERING_KEY) is None and not lane_correction.centering_selected(manager.params)
    assert manager.params.get(CHOICE_KEY) is None, "nor the record of a choice"
    # and nothing but turn_on stores it on
    self._clear(manager.params)
    with mock.patch.object(parked_only, "turn_on", return_value=lane_correction.REJECTED) as turn_on, \
         self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {CENTERING_KEY} could not be stored"):
      manager._apply_config(config)
    turn_on.assert_called_once()
    assert manager.params.get(CENTERING_KEY) is None

  def test_a_backup_that_holds_blendful_on_never_turns_lane_centering_on(self):
    # Blendful on beside lane centering on: neither ran there, or both did, and that is no choice of lane centering.
    # Blendful on alone: lane centering is not put in its place. Nothing of Blendful is put back either way
    for brand, held in (("rivian", (("True", "True"), ("1", "1"), ("", "True"), ("2", "True"), ("True", "False"), ("True", None))),
                        ("toyota", (("True", "True"),)), (None, (("True", "True"), ("True", None)))):
      manager = self._restoring(brand)
      for blendful, centering in held:
        for stored in (None, False):
          with self.subTest(brand=brand, blendful=blendful, centering=centering, stored=stored):
            self._clear(manager.params)
            if stored is not None:
              manager.params.put_bool(CENTERING_KEY, stored, block=True)
            # with all of its own settings: what holds lane centering back is Blendful, and nothing else
            config = {RETIRED_KEY: _b64(blendful), **CHOSEN, **{key: _b64(value) for key, value in TUNING.items()},
                      "LongitudinalPersonality": _b64("2")}
            if centering is not None:
              config[CENTERING_KEY] = _b64(centering)
            with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")), \
                 mock.patch.object(lane_correction, "turn_on", side_effect=AssertionError("turned on")):
              manager._apply_config(config)
            assert manager.params.get(CENTERING_KEY) is (stored if centering is None else False)
            assert not lane_correction.centering_selected(manager.params)
            assert left_in_store(manager.params) is None
            assert {key: manager.params.get(key) for key in TUNING} == TUNED and manager.params.get("LongitudinalPersonality") == 2, \
                   "the rest of the backup is not held up"
    # a lane centering already chosen on this device is not turned off by a backup that does not name it
    manager = self._restoring()
    self._clear(manager.params)
    store_tuning(manager.params)  # as every start leaves them: chosen, it is on only beside all seven of its own settings
    store_centering(manager.params, True)
    manager._apply_config({RETIRED_KEY: _b64("True"), "LongitudinalPersonality": _b64("1")})
    assert manager.params.get(CENTERING_KEY) is True and left_in_store(manager.params) is None
    assert lane_correction.centering_selected(manager.params)
    # and one that names it on beside Blendful turns it off: the backup's own pair is what is put back
    manager._apply_config({RETIRED_KEY: _b64("True"), CENTERING_KEY: _b64("True"), **CHOSEN, **{key: _b64(value) for key, value in TUNING.items()}})
    assert manager.params.get(CENTERING_KEY) is False and manager.params.get(CHOICE_KEY) is None

  NO_VALUE = ("", " ", "nan", "inf", "-inf", "abc", "0.2x", "0x1", "0.2 ", " 0.2", "0.2\n", "1e", "True", "[0.2]")
  OUT_OF_RANGE = {"LaneCenteringOffset": ("-0.31", "0.5"), "LaneCenteringE2EAuthority": ("-0.1", "1.1"), "LaneCenteringGain": ("-0.1", "1.01", "5"),
                  "LaneCenteringDeadband": ("-0.01", "0.16"), "LaneCenteringSingleLineEdgeDist": ("1.19", "1.81", "0"),
                  "LaneCenteringSingleLineLaneDist": ("1.19", "1.81"), "LaneCenteringSingleLine": ("2", "on", "", "1.0", "t", "1 ")}

  def test_a_backup_that_holds_the_switch_on_without_all_of_its_own_settings_puts_it_back_off(self):
    # With the record of a parked choice and nothing of Blendful, so that only the one setting is in the way: not
    # in the backup, text that is no value of its type, a number outside its range, or not base64 text at all.
    # Nothing is made of such a value. It is not put back, what the store holds for it stays, the rest of the
    # backup is put back, and the switch is put back off
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_RANGES
    assert set(self.OUT_OF_RANGE) == set(TUNING) and set(TUNING_RANGES) == set(TUNING) - {"LaneCenteringSingleLine"}
    manager = self._restoring()
    for missing in TUNING:
      # every kind of value that is none for one number and for the switch among them, and for each of the others
      # what is particular to it: not there, and outside its own range
      thorough = missing in ("LaneCenteringGain", "LaneCenteringSingleLine")
      texts = self.OUT_OF_RANGE[missing] + (self.NO_VALUE if missing == "LaneCenteringGain" else ())
      for held in (None, *(_b64(text) for text in texts), *(("###", "MC4y!", 0.2, True, 1, ["MC4y"]) if thorough else ())):
        for stored in (None, True) if thorough else (True,):
          with self.subTest(missing=missing, held=held, stored=stored):
            self._clear(manager.params)
            if stored:
              store_centering(manager.params, True)
            before = manager.params.get(missing)
            config = {CENTERING_KEY: _b64("True"), **CHOSEN, **{key: _b64(value) for key, value in TUNING.items()}, "LongitudinalPersonality": _b64("2")}
            if held is None:
              del config[missing]
            else:
              config[missing] = held
            with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")):
              manager._apply_config(config)
            assert manager.params.get(CENTERING_KEY) is False and not lane_correction.centering_selected(manager.params)
            assert manager.params.get(missing) == before, "nothing was made of it"
            assert {key: manager.params.get(key) for key in TUNING if key != missing} == {key: value for key, value in TUNED.items() if key != missing}
            assert manager.params.get("LongitudinalPersonality") == 2
    # the ends of each range are values of it, and the backup is put back on
    for key, (_, low, high) in TUNING_RANGES.items():
      for end in (low, high):
        with self.subTest(key=key, end=end):
          self._clear(manager.params)
          manager._apply_config({CENTERING_KEY: _b64("True"), **CHOSEN, **{k: _b64(v) for k, v in TUNING.items()}, key: _b64(repr(float(end)))})
          assert manager.params.get(key) == float(end) and lane_correction.centering_selected(manager.params)
    # the switch alone, as the backup of a device that never changed a setting of lane centering holds it
    self._clear(manager.params)
    manager._apply_config({CENTERING_KEY: _b64("True"), **CHOSEN})
    assert manager.params.get(CENTERING_KEY) is False

  def test_a_backup_does_not_turn_it_on_beside_what_an_earlier_build_left_in_the_store(self):
    # Restored before the first start of this build has settled and deleted the leftover: lane centering stays off
    manager = self._restoring()
    config = {CENTERING_KEY: _b64("True"), **CHOSEN, **{key: _b64(value) for key, value in TUNING.items()}}
    for name, spoil in (("on", lambda: leave(manager.params, True)), ("no value", lambda: leave(manager.params, b"2")),
                        ("a folder", lambda: put_folder(manager.params, RETIRED_KEY))):
      with self.subTest(left=name):
        self._clear(manager.params)
        manager.params.put_bool(CENTERING_KEY, False, block=True)
        spoil()
        with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {CENTERING_KEY} could not be stored"):
          manager._apply_config(config)
        assert manager.params.get(CENTERING_KEY) is False and not lane_correction.centering_selected(manager.params)
        assert manager.params.get(CHOICE_KEY) is None, "refused before the record of a choice is stored"
    self._clear(manager.params)
    leave(manager.params, False)
    manager._apply_config(config)
    assert manager.params.get(CENTERING_KEY) is True and left_in_store(manager.params) == b"0"

  def test_a_backup_is_parked_only_like_any_other_write(self):
    manager = self._restoring()
    self._clear(manager.params)
    store_centering(manager.params, True)
    manager.params.put_bool("IsOffroad", False, block=True)
    for config in ({CENTERING_KEY: _b64("False"), "LongitudinalPersonality": _b64("0")},
                   {RETIRED_KEY: _b64("True"), CENTERING_KEY: _b64("True"), "LongitudinalPersonality": _b64("0")}):
      with self.assertRaisesRegex(RemoteWriteRefused, CENTERING_KEY):
        manager._apply_config(config)
      assert manager.params.get(CENTERING_KEY) is True and manager.params.get("LongitudinalPersonality") is None
    # Blendful alone asks for nothing to be written, so there is nothing to refuse, and nothing is stored
    manager._apply_config({RETIRED_KEY: _b64("True"), "LongitudinalPersonality": _b64("0")})
    assert manager.params.get("LongitudinalPersonality") == 0 and left_in_store(manager.params) is None


class TestCurrentCarBrand(OpenpilotTestCase):
  def test_brand_from_this_drives_car_params(self):
    params = Params()
    # a previous drive's CarParamsPersistent does not count: CarParams is this drive's
    params.put("CarParamsPersistent", car.CarParams.new_message(brand="toyota").to_bytes(), block=True)
    with self.assertRaises(LookupError):
      parked_only.DeviceRuleInputs(params).current_brand()
    params.put("CarParams", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    assert parked_only.DeviceRuleInputs(params).current_brand() == "rivian"


class TestBackupRestore(OpenpilotTestCase):
  def _manager(self):
    manager = BackupManagerSP.__new__(BackupManagerSP)
    manager.params = Params()
    return manager

  def _config(self):
    return {"Mads": _b64("0"), "LongitudinalPersonality": _b64("0"), "NotABackupParam": _b64("1")}

  def test_restore_refused_onroad_writes_nothing(self):
    manager = self._manager()
    manager.params.put_bool("IsOffroad", False, block=True)
    with self.assertRaisesRegex(RemoteWriteRefused, "Mads"):
      manager._apply_config(self._config())
    assert manager.params.get("Mads") is None
    assert manager.params.get("LongitudinalPersonality") is None

  def test_restore_refused_when_state_unknown(self):
    manager = self._manager()
    manager.params.remove("IsOffroad")
    with self.assertRaises(RemoteWriteRefused):
      manager._apply_config(self._config())
    assert manager.params.get("Mads") is None

  def test_restore_offroad(self):
    manager = self._manager()
    manager.params.put_bool("IsOffroad", True, block=True)
    manager._apply_config(self._config())
    assert manager.params.get("Mads") is False
    assert manager.params.get("LongitudinalPersonality") == 0

  def test_restore_of_driving_allowed_settings_onroad(self):
    manager = self._manager()
    manager.params.put_bool("IsOffroad", False, block=True)
    manager._apply_config({"LongitudinalPersonality": _b64("2")})
    assert manager.params.get("LongitudinalPersonality") == 2

  def test_restore_stops_when_a_drive_starts(self):
    manager = self._manager()
    manager.params.put_bool("IsOffroad", True, block=True)
    real_put = Params.put

    def put_then_start_drive(params, key, value, block=False):
      real_put(params, key, value, block)
      real_put(params, "IsOffroad", False, True)

    with mock.patch.object(Params, "put", put_then_start_drive):
      with self.assertRaisesRegex(RemoteWriteRefused, "saved: LongitudinalPersonality; not saved from Mads on"):
        manager._apply_config({"LongitudinalPersonality": _b64("2"), "Mads": _b64("0")})
    assert manager.params.get("LongitudinalPersonality") == 2
    assert manager.params.get("Mads") is None

  def test_restore_refused_when_a_drive_starts_while_decoding(self):
    manager = self._manager()
    manager.params.put_bool("IsOffroad", True, block=True)
    real_decode = backup_manager.decode_param_from_base64_encoded_string

    def decode_then_start_drive(*args, **kwargs):
      value = real_decode(*args, **kwargs)
      manager.params.put_bool("IsOffroad", False, block=True)
      return value

    with mock.patch.object(backup_manager, "decode_param_from_base64_encoded_string", decode_then_start_drive):
      with self.assertRaises(RemoteWriteRefused):
        manager._apply_config({"Mads": _b64("0"), "LongitudinalPersonality": _b64("2")})
    assert manager.params.get("Mads") is None
    assert manager.params.get("LongitudinalPersonality") is None

  def test_a_lane_centering_setting_is_restored_only_once_it_is_read_back(self):
    # Lane centering's own settings are counted as put back only when read back from the store, by whoever writes
    # them: a backup being put back as much as a settings write. One that does not land stops the restore there
    manager = self._manager()
    manager.params.put_bool("IsOffroad", True, block=True)
    config = {"LongitudinalPersonality": _b64("2"), "LaneCenteringGain": _b64("0.2"), "LaneCenteringSingleLine": _b64("1"), "Mads": _b64("0")}
    patcher = mock.patch.object(backup_manager, "DeviceStateSeen", device_seen_as(just_parked()))
    patcher.start()
    self.addCleanup(patcher.stop)
    real_put = Params.put

    def dropping(params, key, value, block=False):
      if key != "LaneCenteringGain":
        real_put(params, key, value, block)

    with mock.patch.object(Params, "put", dropping):
      with self.assertRaisesRegex(RemoteWriteRefused, "not saved: LaneCenteringGain could not be stored; saved: LongitudinalPersonality; " +
                                                      "not saved from LaneCenteringGain on"):
        manager._apply_config(config)
    assert manager.params.get("LongitudinalPersonality") == 2 and manager.params.get("LaneCenteringGain") is None
    assert manager.params.get("LaneCenteringSingleLine") is None and manager.params.get("Mads") is None
    manager._apply_config(config)
    assert manager.params.get("LaneCenteringGain") == 0.2 and manager.params.get("LaneCenteringSingleLine") is True
    assert manager.params.get("Mads") is False

  def test_lane_centering_settings_are_restored_only_on_a_device_state_that_says_parked_now(self):
    manager = self._manager()
    manager.params.put_bool("IsOffroad", True, block=True)  # as it still reads at the start of a drive
    config = {"LongitudinalPersonality": _b64("2"), "LaneCenteringGain": _b64("0.2"), "LaneCenteringSingleLine": _b64("1")}
    fresh = lane_correction.PARKED_FRESH
    for name, state in (("never received, or the last one invalid", None), ("old", (False, fresh + 0.5)), ("a drive has started", (True, 0.0)),
                        ("from a clock ahead of this one", (False, -5.0))):
      with self.subTest(name), mock.patch.object(backup_manager, "DeviceStateSeen", device_seen_as(state)):
        with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved: LaneCenteringGain, LaneCenteringSingleLine can only change while parked, " +
                                                        "and no device state from the last 2 seconds"):
          manager._apply_config(config)
        assert manager.params.get("LaneCenteringGain") is None and manager.params.get("LaneCenteringSingleLine") is None
        assert manager.params.get("LongitudinalPersonality") is None, "refused whole"
    made: list = []
    with mock.patch.object(backup_manager, "DeviceStateSeen", device_seen_as((False, fresh / 2), made)):
      manager._apply_config(config)
    assert manager.params.get("LaneCenteringGain") == 0.2 and manager.params.get("LaneCenteringSingleLine") is True
    assert len(made) == 1 and made[0].waited == backup_manager.DEVICE_STATE_WAIT, "its own subscriber, waited for before anything is written"
    # a backup that holds none of them asks for no device state
    del made[:]
    with mock.patch.object(backup_manager, "DeviceStateSeen", device_seen_as(None, made)):
      manager._apply_config({"LongitudinalPersonality": _b64("1"), "Mads": _b64("0")})
    assert made == [] and manager.params.get("LongitudinalPersonality") == 1 and manager.params.get("Mads") is False


class TestBackupRestoreSwitchSubscriber(OpenpilotTestCase):
  """A switch restore uses the manager's real DeviceStateSeen and SubMaster path, with messages supplied here."""

  def setup_method(self):
    self.manager = BackupManagerSP.__new__(BackupManagerSP)
    self.params = self.manager.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)  # as it still reads at the start of a drive
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    self._sub_master = messaging.SubMaster
    self._new_subscriber()
    factory = mock.patch.object(parked_only.messaging, "SubMaster", return_value=self.sm)
    self.sub_master = factory.start()
    self.addCleanup(factory.stop)
    wait = mock.patch.object(backup_manager, "DEVICE_STATE_WAIT", 0.0)
    wait.start()
    self.addCleanup(wait.stop)

  def _new_subscriber(self):
    self.sm = self._sub_master(["deviceState"])
    update = mock.patch.object(self.sm, "update")  # only the messages below arrive
    update.start()
    self.addCleanup(update.stop)
    if hasattr(self, "sub_master"):
      self.sub_master.return_value = self.sm

  def receive(self, started=False, valid=True, ago=0.0):
    msg = messaging.new_message("deviceState")
    msg.valid = valid
    msg.deviceState.started = started
    self.sm.update_msgs(time.monotonic() - ago, [msg.as_reader()])

  def still_arriving(self):
    """The device state goes on arriving while a restore writes, as it does twice a second: after every write, one
    that says parked. Only what a test then sends itself says anything else."""
    real_put = Params.put

    def put(params, key, value, block=False):
      real_put(params, key, value, block)
      self.receive()

    return mock.patch.object(Params, "put", put)

  def test_absent_invalid_stale_and_started_states_refuse_a_mixed_restore_whole(self):
    fresh = lane_correction.PARKED_FRESH
    for name, state in (("absent", None), ("invalid", (False, False, 0.0)), ("stale", (False, True, fresh + 0.5)),
                        ("started", (True, True, 0.0))):
      for value in ("0", "1"):
        with self.subTest(name=name, value=value):
          self._new_subscriber()
          if state is not None:
            started, valid, ago = state
            self.receive(started=started, valid=valid, ago=ago)
          for key in (CENTERING_KEY, *TUNING, "LongitudinalPersonality"):
            self.params.remove(key)
          config = {"LongitudinalPersonality": _b64("2"), CENTERING_KEY: _b64(value), **CHOSEN, **{key: _b64(held) for key, held in TUNING.items()}}
          with self.assertRaisesRegex(RemoteWriteRefused, f"nothing was saved: {CENTERING_KEY}, .* can only change while parked"):
            self.manager._apply_config(config)
          assert self.params.get(CENTERING_KEY) is None and self.params.get("LongitudinalPersonality") is None
          assert all(self.params.get(key) is None for key in TUNING)

  def test_a_drive_started_during_a_restore_stops_before_the_switch(self):
    real_put = Params.put
    last = list(TUNING)[-1]
    # Turned on, the switch is written after everything else: after `last`, and a drive that starts straight
    # before the switch stops the restore there. Turned off, it is written before everything else the backup
    # holds, so that a restore that stops part way leaves it off and not on beside some of its settings.
    # review finding: off stood behind the setting the backup holds before lane centering's own. A drive that
    # started while that one was stored stopped the restore before the off, which was never tried. It is stored
    # by then, and what the drive stops is the first of the settings that need the car parked
    first = list(TUNING)[0]
    for value, started_after, refusal in (("0", "LongitudinalPersonality", f"saved: {CENTERING_KEY}, LongitudinalPersonality; not saved from {first} on"),
                                          ("1", last, f"saved: [^;]*{last}; not saved from {CENTERING_KEY} on")):
      with self.subTest(value=value):
        self._new_subscriber()
        self.receive()
        for key in (CENTERING_KEY, *TUNING, "LongitudinalPersonality", "Mads"):
          self.params.remove(key)
        switch_then = []

        def put_then_start(params, key, value, block=False, started_after=started_after, switch_then=switch_then):
          switch_then.append((key, self.params.get(CENTERING_KEY)))
          real_put(params, key, value, block)
          self.receive(started=key == started_after)  # the device state goes on arriving, and after that one it says a drive has started

        config = {"LongitudinalPersonality": _b64("2"), **CHOSEN, **{key: _b64(held) for key, held in TUNING.items()}, CENTERING_KEY: _b64(value)}
        with mock.patch.object(Params, "put", put_then_start), self.assertRaisesRegex(RemoteWriteRefused, refusal):
          self.manager._apply_config(config)
        assert self.params.get("LongitudinalPersonality") == 2
        # on: all seven were stored before the switch. Off: none of them was, the switch comes before them
        assert {key: self.params.get(key) for key in TUNING} == (TUNED if value == "1" else dict.fromkeys(TUNING))
        if value == "0":
          assert switch_then[0] == ("LongitudinalPersonality", False), "off was stored before the first other write"
          assert self.params.get(CENTERING_KEY) is False and not lane_correction.centering_selected(self.params)
        else:
          assert self.params.get(CENTERING_KEY) is None

    # A drive that starts after the last of its own settings, in a backup that turns lane centering off: off was
    # stored before the first of them, so nothing of the backup is left to store, and it is off
    for chosen_here in (False, True):
      with self.subTest(off_stored_first=chosen_here):
        self._new_subscriber()
        self.receive()
        for key in (CENTERING_KEY, *TUNING, "LongitudinalPersonality", "Mads"):
          self.params.remove(key)
        if chosen_here:  # on here, as a parked choice, when the backup is put back
          store_tuning(self.params)
          store_centering(self.params, True)
          assert lane_correction.centering_selected(self.params)
        order = []

        def put_then_start_after_the_last(params, key, value, block=False, order=order):
          order.append((key, lane_correction.stored(self.params)[1]))
          real_put(params, key, value, block)
          self.receive(started=key == last)

        config = {"LongitudinalPersonality": _b64("2"), **CHOSEN, **{key: _b64(held) for key, held in TUNING.items()}, CENTERING_KEY: _b64("0")}
        with mock.patch.object(Params, "put", put_then_start_after_the_last):
          self.manager._apply_config(config)
        assert self.params.get("LongitudinalPersonality") == 2 and {key: self.params.get(key) for key in TUNING} == TUNED
        assert self.params.get(CENTERING_KEY) is False and self.params.get(CHOICE_KEY) is None
        assert not lane_correction.centering_selected(self.params)
        # each of its own settings was stored beside a lane centering that was off already
        assert [key for key, _ in order if key in TUNING] == list(TUNING) and all(on is False for key, on in order if key in TUNING), order

  def test_a_drive_started_while_the_leftover_is_read_is_seen_before_the_store(self):
    # Putting the switch back on reads what an earlier build left as out of the way first. A drive that starts
    # during that read is seen after it, straight before the write, and nothing is stored
    self._new_subscriber()
    self.receive()
    for key in (CENTERING_KEY, *TUNING):
      self.params.remove(key)
    read = lane_correction.configuration
    during = []

    def read_then_start(params=None, wait=0.0):
      held = read(params, wait)
      if wait > 0.0:  # turn_on's own read, of the leftover, the hold and its own settings: the one that may wait
        during.append(wait)
        self.receive(started=True)
      return held

    config = {CENTERING_KEY: _b64("1"), **CHOSEN, **{key: _b64(held) for key, held in TUNING.items()}}
    with self.still_arriving(), mock.patch.object(lane_correction, "configuration", read_then_start), \
         mock.patch.object(Params, "put_bool") as put_bool, \
         self.assertRaisesRegex(RemoteWriteRefused, f"says the car is still parked; saved: .*; not saved from {CENTERING_KEY} on"):
      self.manager._apply_config(config)
    put_bool.assert_not_called()
    assert during == [lane_correction.WRITER_WAIT] and self.params.get(CENTERING_KEY) is None and self.params.get(CHOICE_KEY) is None

  def test_a_dropped_switch_write_is_not_restored_and_stops_the_request(self):
    real_put, real_put_bool = Params.put, Params.put_bool
    for value in (True, False):
      with self.subTest(value=value):
        self.receive()
        for key in (CENTERING_KEY, *TUNING, "Mads"):
          self.params.remove(key)

        def dropping(params, name, new, block=False, real=real_put, drop=True):
          if name != CENTERING_KEY or not drop:
            real(params, name, new, block)
          self.receive()  # the device state goes on arriving while the restore writes

        def landing(*args, **kwargs):
          dropping(*args, **kwargs, drop=False)

        # the switch first in the backup: turned off it is written first, turned on after everything else
        config = {CENTERING_KEY: _b64("1" if value else "0"), **CHOSEN, **{key: _b64(held) for key, held in TUNING.items()}, "Mads": _b64("0")}
        saved = ", ".join([*TUNING, "Mads"]) if value else "nothing"
        with mock.patch.object(Params, "put", dropping), mock.patch.object(Params, "put_bool", lambda *a, **k: dropping(*a, **k, real=real_put_bool)), \
             self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {CENTERING_KEY} could not be stored; saved: {saved}"):
          self.manager._apply_config(config)
        assert self.params.get(CENTERING_KEY) is None and (self.params.get("Mads") is None) is not value
        self.receive()
        with mock.patch.object(Params, "put", landing), mock.patch.object(Params, "put_bool", lambda *a, **k: landing(*a, **k, real=real_put_bool)):
          self.manager._apply_config(config)
        assert self.params.get(CENTERING_KEY) is value and self.params.get("Mads") is False

  def test_a_restore_on_another_car_still_requires_parked_evidence(self):
    # the stored parked record still reads parked at the start of a drive, on a car lane centering never runs on too
    self.params.put("CarParams", car.CarParams.new_message(brand="toyota").to_bytes(), block=True)
    for value in ("1", "0"):
      with self.subTest(value=value):
        self._new_subscriber()
        self.receive(started=True)
        for key in (CENTERING_KEY, *TUNING, "LongitudinalPersonality"):
          self.params.remove(key)
        config = {"LongitudinalPersonality": _b64("2"), CENTERING_KEY: _b64(value), **CHOSEN, **{key: _b64(held) for key, held in TUNING.items()}}
        with self.assertRaisesRegex(RemoteWriteRefused, f"nothing was saved: {CENTERING_KEY}, .* can only change while parked"):
          self.manager._apply_config(config)
        assert self.params.get(CENTERING_KEY) is None and self.params.get("LongitudinalPersonality") is None

  def test_a_backup_with_both_on_is_put_back_with_lane_centering_off_and_read_back(self):
    self.receive()
    read_back = lane_correction.read_back
    confirmed = []

    def reading(params, key, value, wait=lane_correction.WRITER_WAIT):
      outcome = read_back(params, key, value, wait)
      confirmed.append((key, value, outcome))
      return outcome

    config = {RETIRED_KEY: _b64("1"), CENTERING_KEY: _b64("1"), **CHOSEN, **{key: _b64(held) for key, held in TUNING.items()},
              "LongitudinalPersonality": _b64("2")}
    with self.still_arriving(), mock.patch.object(lane_correction, "read_back", reading), \
         mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("a restore of both must not turn it on")):
      self.manager._apply_config(config)
    assert confirmed == [(CENTERING_KEY, False, lane_correction.CONFIRMED)]
    assert self.params.get(CENTERING_KEY) is False and left_in_store(self.params) is None
    assert {key: self.params.get(key) for key in TUNING} == TUNED and self.params.get("LongitudinalPersonality") == 2
    assert lane_correction.selection(self.params) == lane_correction.NONE


class TestLaneCenteringSettingsAreReadBack(OpenpilotTestCase):
  """write_guarded stores each of lane centering's own settings through lane_correction.store_value, whoever asks
  and whatever the car."""

  def setup_method(self):
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)

  def test_a_value_that_is_not_of_the_settings_type_is_not_saved_and_not_passed_over(self):
    for retired in (None, False, True):  # what the request says of Blendful makes no difference to these
      for key, value in (("LaneCenteringGain", 1), ("LaneCenteringGain", "0.2"), ("LaneCenteringSingleLine", 1), ("LaneCenteringOffset", None)):
        with self.subTest(key=key, value=value, retired=retired):
          written: list[str] = []
          with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: IsMetric; not saved from {key} on"):
            parked_only.write_guarded({"IsMetric": True, key: value, "LongitudinalPersonality": 1}, self.params, schema_rules(), "test", written,
                                      device=just_parked, retired=retired)
          assert written == ["IsMetric"] and self.params.get(key) is None and self.params.get("LongitudinalPersonality") is None

  def test_the_outcome_decides_what_the_caller_is_told(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CONFIRMED, REJECTED, UNCONFIRMED
    for outcome in (CONFIRMED, REJECTED, UNCONFIRMED):
      with self.subTest(outcome=str(outcome)):
        written: list[str] = []
        unconfirmed: list[str] = []
        asked = []

        def store_value(params, key, value, still_allowed, within=None, outcome=outcome, asked=asked):
          assert isinstance(within, lane_correction.Turn) and within.covers(params), "each of them in the request's one turn"
          asked.append((key, value, still_allowed()))
          return outcome

        request = {"LaneCenteringGain": 0.2, "LaneCenteringDeadband": 0.1}
        with mock.patch.object(parked_only, "store_value", store_value):
          if outcome == CONFIRMED:
            parked_only.write_guarded(request, self.params, schema_rules(), "test", written, unconfirmed=unconfirmed, device=just_parked)
            assert written == list(request) and unconfirmed == [] and asked == [(key, value, True) for key, value in request.items()]
            continue
          told = "not confirmed: LaneCenteringGain was written and could not be read back" if outcome == UNCONFIRMED else \
                 "not saved: LaneCenteringGain could not be stored"
          with self.assertRaisesRegex(RemoteWriteRefused, told):
            parked_only.write_guarded(request, self.params, schema_rules(), "test", written, unconfirmed=unconfirmed, device=just_parked)
        assert written == [] and asked == [("LaneCenteringGain", 0.2, True)], "the request stopped at the first of them"
        assert unconfirmed == (["LaneCenteringGain"] if outcome == UNCONFIRMED else [])

  def test_none_is_stored_without_the_writers_own_fresh_device_state(self):
    fresh = lane_correction.PARKED_FRESH

    def fails():
      raise RuntimeError("no device state to be had")

    for name, device in (("no device state passed", None), ("none received", lambda: None), ("old", lambda: (False, fresh + 0.5)),
                         ("a drive has started", lambda: (True, 0.0)), ("from a clock ahead of this one", lambda: (False, -5.0)), ("fails", fails)):
      with self.subTest(name):
        written: list[str] = []
        with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved: LaneCenteringGain can only change while parked, and no device state " +
                                                        "from the last 2 seconds says the car is parked"):
          parked_only.write_guarded({"IsMetric": True, "LaneCenteringGain": 0.2}, self.params, schema_rules(), "test", written, device=device)
        assert written == [] and self.params.get("LaneCenteringGain") is None and self.params.get("IsMetric") is None
    # any other setting is written as it was, with no device state asked for
    written = []
    parked_only.write_guarded({"IsMetric": True, "LongitudinalPersonality": 1}, self.params, schema_rules(), "test", written, device=fails)
    assert written == ["IsMetric", "LongitudinalPersonality"]

  def test_a_subscribers_own_device_state(self):
    sm = messaging.SubMaster(["deviceState"])
    seen = parked_only.DeviceStateSeen(sm)

    def receive(started, valid=True, ago=0.0):
      msg = messaging.new_message("deviceState")
      msg.valid = valid
      msg.deviceState.started = started
      sm.update_msgs(time.monotonic() - ago, [msg.as_reader()])

    with mock.patch.object(sm, "update"):  # nothing arrives on its own here
      assert parked_only.device_seen(sm) is None and seen() is None, "none received"
      seen.wait(0.0)
      receive(False)
      state = seen()
      assert state is not None
      started, age = state
      assert started is False and 0.0 <= age < 1.0 and lane_correction.parked_by_device(seen())
      receive(False, valid=False)
      assert seen() is None, "the last one received is marked invalid"
      receive(True)
      state = seen()
      assert state is not None and state[0] is True and not lane_correction.parked_by_device(seen())
      receive(False, ago=lane_correction.PARKED_FRESH + 1.0)
      state = seen()
      assert state is not None and state[1] > lane_correction.PARKED_FRESH and not lane_correction.parked_by_device(seen())
      seen.wait(5.0)  # one is there: nothing to wait for
