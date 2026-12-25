"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import base64
import json
import os
import tempfile
import time
from unittest import mock

from opendbc.car.structs import car

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params, UnknownKeyName
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import leave, put_folder
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CENTERING_KEY, RETIRED_KEY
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
      assert verified(dict(whole), retired, "test") == whole
      assert verified({**whole, "IsMetric": True}, retired, "test") == {**whole, "IsMetric": True}
    # beside Blendful: put back off, and everything else as it is
    assert verified(dict(whole), True, "test") == {**whole, CENTERING_KEY: False}
    # without each of its seven own settings as a usable value: put back off
    for key in TUNING_KEYS:
      for retired in (None, False, True):
        without = {k: v for k, v in whole.items() if k != key}
        assert verified(without, retired, "test") == {**without, CENTERING_KEY: False}, key
        for unusable in (None, "0.2", float("nan"), float("inf"), b"1", [0.2]):
          assert verified({**whole, key: unusable}, retired, "test") == {**whole, key: unusable, CENTERING_KEY: False}, (key, unusable)
    assert verified({CENTERING_KEY: True}, None, "test") == {CENTERING_KEY: False}, "the switch alone is no configuration"
    # a switch that is off, or not in the backup, is left as the backup has it, whatever it says of Blendful
    for retired in (None, False, True):
      assert verified({CENTERING_KEY: False, **TUNED}, retired, "test") == {CENTERING_KEY: False, **TUNED}
      assert verified(dict(TUNED), retired, "test") == TUNED
      assert verified({}, retired, "test") == {}
      assert CENTERING_KEY not in verified({"IsMetric": True}, retired, "test"), "Blendful alone puts nothing of lane centering back"
    # the order a backup holds them in is kept, and what is given is not changed
    given = {**TUNED, CENTERING_KEY: True, "IsMetric": True}
    assert list(verified(given, True, "test")) == list(given) and given[CENTERING_KEY] is True

  def test_a_write_that_turns_it_on_beside_blendful_named_on_is_refused_whole(self):
    params = Params()
    params.put_bool("IsOffroad", True, block=True)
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
    for key in (CENTERING_KEY, *TUNING_KEYS, "LongitudinalPersonality"):
      params.remove(key)
    leave(params, None)

  def test_a_backup_of_a_whole_lane_centering_configuration_is_put_back_on(self):
    # All eight values, with nothing of Blendful in the backup or Blendful held as off, spelled as a backup spells
    # a switch or as an older one did: the configuration that was in effect where the backup was made
    named = (None, RETIRED_KEY), ("False", RETIRED_KEY)
    for brand, held in (("rivian", (*named, ("0", RETIRED_KEY), ("false", "blendful"), ("False", "BLENDFUL"))), ("toyota", named), (None, named)):
      manager = self._restoring(brand)
      for blendful, name in held:
        with self.subTest(brand=brand, blendful=blendful, name=name):
          self._clear(manager.params)
          config = {CENTERING_KEY: _b64("True"), **{key: _b64(value) for key, value in TUNING.items()}, "LongitudinalPersonality": _b64("2")}
          if blendful is not None:
            config = {name: _b64(blendful), **config}
          manager._apply_config(config)
          assert self._held(manager.params) == {CENTERING_KEY: True, **TUNED}
          assert manager.params.get("LongitudinalPersonality") == 2
          assert lane_correction.selection(manager.params) == lane_correction.CENTERING
          assert left_in_store(manager.params) is None, "nothing is stored for Blendful"

  def test_the_switch_is_put_back_on_last_and_by_turn_on_alone(self):
    manager = self._restoring()
    self._clear(manager.params)
    order: list[str] = []
    real_put, real_put_bool = Params.put, Params.put_bool

    def put(params, key, value, block=False, real=real_put):
      order.append(key)
      real(params, key, value, block)

    config = {CENTERING_KEY: _b64("1"), "LongitudinalPersonality": _b64("2"), **{key: _b64(value) for key, value in TUNING.items()}}
    with mock.patch.object(Params, "put", put), mock.patch.object(Params, "put_bool", lambda *a, **k: put(*a, **k, real=real_put_bool)):
      manager._apply_config(config)
    assert order == ["LongitudinalPersonality", *TUNING, CENTERING_KEY], order
    # one of its own settings that does not land stops the restore before the switch
    self._clear(manager.params)

    def dropping(params, key, value, block=False):
      if key != "LaneCenteringSingleLineLaneDist":
        real_put(params, key, value, block)

    with mock.patch.object(Params, "put", dropping), \
         self.assertRaisesRegex(RemoteWriteRefused, "not saved: LaneCenteringSingleLineLaneDist could not be stored"):
      manager._apply_config(config)
    assert manager.params.get(CENTERING_KEY) is None and not lane_correction.centering_selected(manager.params)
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
            config = {RETIRED_KEY: _b64(blendful), **{key: _b64(value) for key, value in TUNING.items()}, "LongitudinalPersonality": _b64("2")}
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
    manager.params.put_bool(CENTERING_KEY, True, block=True)
    manager._apply_config({RETIRED_KEY: _b64("True"), "LongitudinalPersonality": _b64("1")})
    assert manager.params.get(CENTERING_KEY) is True and left_in_store(manager.params) is None
    # and one that names it on beside Blendful turns it off: the backup's own pair is what is put back
    manager._apply_config({RETIRED_KEY: _b64("True"), CENTERING_KEY: _b64("True"), **{key: _b64(value) for key, value in TUNING.items()}})
    assert manager.params.get(CENTERING_KEY) is False

  def test_a_backup_that_holds_the_switch_on_without_all_of_its_own_settings_puts_it_back_off(self):
    manager = self._restoring()
    for missing in TUNING:
      # not in the backup, not a number, or no number at all. (A switch takes any text for on or off.)
      for held in (None, "", "nan", "inf") if missing == "LaneCenteringGain" else (None,):
        with self.subTest(missing=missing, held=held):
          self._clear(manager.params)
          config = {CENTERING_KEY: _b64("True"), **{key: _b64(value) for key, value in TUNING.items()}}
          if held is None:
            del config[missing]
          else:
            config[missing] = _b64(held)
          with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")):
            try:
              manager._apply_config(config)
            except RemoteWriteRefused as e:
              assert f"not saved: {missing} could not be stored" in str(e)  # a number that is none is not stored, and the restore says so
              assert held in ("nan", "inf")
            else:
              assert held in (None, "")
          assert manager.params.get(CENTERING_KEY) is False and not lane_correction.centering_selected(manager.params)
    # the switch alone, as the backup of a device that never changed a setting of lane centering holds it
    self._clear(manager.params)
    manager._apply_config({CENTERING_KEY: _b64("True")})
    assert manager.params.get(CENTERING_KEY) is False

  def test_a_backup_does_not_turn_it_on_beside_what_an_earlier_build_left_in_the_store(self):
    # Restored before the first start of this build has settled and deleted the leftover: lane centering stays off
    manager = self._restoring()
    config = {CENTERING_KEY: _b64("True"), **{key: _b64(value) for key, value in TUNING.items()}}
    for name, spoil in (("on", lambda: leave(manager.params, True)), ("no value", lambda: leave(manager.params, b"2")),
                        ("a folder", lambda: put_folder(manager.params, RETIRED_KEY))):
      with self.subTest(left=name):
        self._clear(manager.params)
        manager.params.put_bool(CENTERING_KEY, False, block=True)
        spoil()
        with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {CENTERING_KEY} could not be stored"):
          manager._apply_config(config)
        assert manager.params.get(CENTERING_KEY) is False and not lane_correction.centering_selected(manager.params)
    self._clear(manager.params)
    leave(manager.params, False)
    manager._apply_config(config)
    assert manager.params.get(CENTERING_KEY) is True and left_in_store(manager.params) == b"0"

  def test_a_backup_is_parked_only_like_any_other_write(self):
    manager = self._restoring()
    self._clear(manager.params)
    manager.params.put_bool(CENTERING_KEY, True, block=True)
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
          config = {"LongitudinalPersonality": _b64("2"), CENTERING_KEY: _b64(value), **{key: _b64(held) for key, held in TUNING.items()}}
          with self.assertRaisesRegex(RemoteWriteRefused, f"nothing was saved: {CENTERING_KEY}, .* can only change while parked"):
            self.manager._apply_config(config)
          assert self.params.get(CENTERING_KEY) is None and self.params.get("LongitudinalPersonality") is None
          assert all(self.params.get(key) is None for key in TUNING)

  def test_a_drive_started_during_a_restore_stops_before_the_switch(self):
    real_put = Params.put
    last = list(TUNING)[-1]
    for value in ("0", "1"):
      with self.subTest(value=value):
        self._new_subscriber()
        self.receive()
        for key in (CENTERING_KEY, *TUNING, "LongitudinalPersonality", "Mads"):
          self.params.remove(key)

        def put_then_start(params, key, value, block=False):
          real_put(params, key, value, block)
          self.receive(started=key == last)  # the device state goes on arriving, and after `last` it says a drive has started

        # turned off the switch is written where it stands, turned on after everything else: either way after `last`
        config = {"LongitudinalPersonality": _b64("2"), **{key: _b64(held) for key, held in TUNING.items()}, CENTERING_KEY: _b64(value)}
        with mock.patch.object(Params, "put", put_then_start), \
             self.assertRaisesRegex(RemoteWriteRefused, f"{last}; not saved from {CENTERING_KEY} on"):
          self.manager._apply_config(config)
        assert self.params.get("LongitudinalPersonality") == 2 and {key: self.params.get(key) for key in TUNING} == TUNED
        assert self.params.get(CENTERING_KEY) is None

  def test_a_drive_started_while_the_leftover_is_read_is_seen_before_the_store(self):
    # Putting the switch back on reads what an earlier build left as out of the way first. A drive that starts
    # during that read is seen after it, straight before the write, and nothing is stored
    self._new_subscriber()
    self.receive()
    for key in (CENTERING_KEY, *TUNING):
      self.params.remove(key)
    read = lane_correction.read_switches
    during = []

    def read_then_start(params, keys, wait=0.0):
      held = read(params, keys, wait)
      if keys == (RETIRED_KEY,):
        during.append(keys)
        self.receive(started=True)
      return held

    config = {CENTERING_KEY: _b64("1"), **{key: _b64(held) for key, held in TUNING.items()}}
    with self.still_arriving(), mock.patch.object(lane_correction, "read_switches", read_then_start), mock.patch.object(Params, "put_bool") as put_bool, \
         self.assertRaisesRegex(RemoteWriteRefused, f"says the car is still parked; saved: .*; not saved from {CENTERING_KEY} on"):
      self.manager._apply_config(config)
    put_bool.assert_not_called()
    assert during == [(RETIRED_KEY,)] and self.params.get(CENTERING_KEY) is None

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
        config = {CENTERING_KEY: _b64("1" if value else "0"), **{key: _b64(held) for key, held in TUNING.items()}, "Mads": _b64("0")}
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
        config = {"LongitudinalPersonality": _b64("2"), CENTERING_KEY: _b64(value), **{key: _b64(held) for key, held in TUNING.items()}}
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

    config = {RETIRED_KEY: _b64("1"), CENTERING_KEY: _b64("1"), **{key: _b64(held) for key, held in TUNING.items()}, "LongitudinalPersonality": _b64("2")}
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

        def store_value(params, key, value, still_allowed, outcome=outcome, asked=asked):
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
