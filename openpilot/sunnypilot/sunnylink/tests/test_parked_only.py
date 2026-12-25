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
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import SwitchFiles, put_file
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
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


class TestOneLaneCorrection(OpenpilotTestCase):
  """On a Rivian only one of Blendful and lane centering can be on (controls/lib/lane_correction.py)."""

  def test_blendful_is_parked_only_on_a_rivian(self):
    rules = schema_rules()
    assert rules is not None and "Blendful" in parked_only.RIVPILOT_PARKED_RULES
    # the drive's own CarParams decides, and a car that is missing, pending or not recognized is not let through
    for brand, writable in (("rivian", False), (None, False), ("mock", False), ("toyota", True), ("honda", True)):
      inputs = Inputs({"Blendful": True}, {"brand": brand or "", "custom_model_active": True}, brand=brand)
      assert writable_onroad(rules["Blendful"], inputs) == writable, brand
    assert refused_keys(["Blendful"], False, rules, Inputs()) == []

  def test_a_request_that_would_leave_both_on(self):
    rivian = Inputs(capabilities={"brand": "rivian"})

    class Stored(SwitchFiles):
      """The two switches as files, which is how they are read: one given as an error is something no value can be
      read from."""
      def __init__(self, blendful, centering):
        given = {"Blendful": blendful, "LaneCenteringEnabled": centering}
        self.keep(given, [key for key, value in given.items() if isinstance(value, Exception)])

    both = parked_only.both_lane_corrections
    for stored in ((False, False), (False, True), (True, False), (True, True)):
      params = Stored(*stored)
      assert not both({"LongitudinalPersonality": 2}, params, rivian), "a request that touches neither is not judged"
      assert not both({"Blendful": False}, params, rivian) and not both({"LaneCenteringEnabled": False}, params, rivian)
      assert both({"Blendful": True, "LaneCenteringEnabled": True}, params, rivian)
      assert not both({"Blendful": True, "LaneCenteringEnabled": False}, params, rivian)
      assert not both({"Blendful": False, "LaneCenteringEnabled": True}, params, rivian)
      assert both({"Blendful": True}, params, rivian) == stored[1]
      assert both({"LaneCenteringEnabled": True}, params, rivian) == stored[0]
    # a value that is not a plain off counts as on: written or stored
    for odd in (None, 1, 0, "0", b"0"):
      assert both({"Blendful": odd}, Stored(False, True), rivian)
      assert both({"Blendful": True}, Stored(False, odd), rivian)
    assert both({"Blendful": True}, Stored(False, OSError("unreadable")), rivian)
    assert both({"LaneCenteringEnabled": True}, Stored(OSError("unreadable"), False), rivian)
    # exactly what the file holds: empty, or anything but a plain 0, is not off, whatever the store would make of it
    for held in (b"", b"2", b"0\n", b"00", b"false", b"1"):
      for key, turned_on in (("Blendful", "LaneCenteringEnabled"), ("LaneCenteringEnabled", "Blendful")):
        params = Stored(False, False)
        put_file(params, key, held)
        assert both({turned_on: True}, params, rivian), (key, held)
        assert not both({turned_on: False}, params, rivian)
    # never stored: off, for either of them
    for key, turned_on in (("Blendful", "LaneCenteringEnabled"), ("LaneCenteringEnabled", "Blendful")):
      params = Stored(False, False)
      put_file(params, key, None)
      assert not both({turned_on: True}, params, rivian)
      assert both({"Blendful": True, "LaneCenteringEnabled": True}, params, rivian)
    # another car, or a device that has not met one: not judged. A car that cannot be read: judged as a Rivian
    for brand in ("toyota", "honda", "mock", ""):
      assert not both({"Blendful": True}, Stored(False, True), Inputs(capabilities={"brand": brand}))
    assert both({"Blendful": True}, Stored(False, True), Inputs())

  def test_only_a_settings_write_asks_for_it(self):
    # write_guarded without one_lane_correction is the backup restore: it puts back what the backup holds
    params = Params()
    params.put_bool("IsOffroad", True, block=True)
    params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    written: list[str] = []
    parked_only.write_guarded({"Blendful": True, "LaneCenteringEnabled": True}, params, schema_rules(), "test", written,
                              device=just_parked)
    assert written == ["Blendful", "LaneCenteringEnabled"]
    with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved"):
      parked_only.write_guarded({"Blendful": True, "LaneCenteringEnabled": True}, params, schema_rules(), "test", [],
                                one_lane_correction=True, device=just_parked)

  def test_a_restored_backup_with_both_on_is_kept_as_it_is_and_selects_neither(self):
    from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
    manager = BackupManagerSP.__new__(BackupManagerSP)
    manager.params = Params()
    manager.params.put_bool("IsOffroad", True, block=True)
    manager.params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    patcher = mock.patch.object(backup_manager, "DeviceStateSeen", device_seen_as(just_parked()))
    patcher.start()
    self.addCleanup(patcher.stop)
    manager._apply_config({"Blendful": _b64("1"), "LaneCenteringEnabled": _b64("1"), "LongitudinalPersonality": _b64("2")})
    assert manager.params.get("Blendful") is True and manager.params.get("LaneCenteringEnabled") is True
    assert manager.params.get("LongitudinalPersonality") == 2, "the rest of the backup is not held up"
    assert lane_correction.in_conflict(manager.params)
    assert not lane_correction.centering_selected(manager.params)
    assert not lane_correction.blendful_selected(manager.params, "rivian")
    # and it is parked-only like any other write: refused whole while driving
    manager.params.put_bool("IsOffroad", False, block=True)
    with self.assertRaisesRegex(RemoteWriteRefused, "Blendful"):
      manager._apply_config({"Blendful": _b64("0"), "LongitudinalPersonality": _b64("0")})
    assert manager.params.get("Blendful") is True and manager.params.get("LongitudinalPersonality") == 2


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

  def test_absent_invalid_stale_and_started_states_refuse_a_mixed_restore_whole(self):
    fresh = lane_correction.PARKED_FRESH
    for name, state in (("absent", None), ("invalid", (False, False, 0.0)), ("stale", (False, True, fresh + 0.5)),
                        ("started", (True, True, 0.0))):
      for key in lane_correction.KEYS:
        with self.subTest(name=name, key=key):
          self._new_subscriber()
          if state is not None:
            started, valid, ago = state
            self.receive(started=started, valid=valid, ago=ago)
          self.params.remove(key)
          self.params.remove("LongitudinalPersonality")
          with self.assertRaisesRegex(RemoteWriteRefused, f"nothing was saved: {key} can only change while parked"):
            self.manager._apply_config({"LongitudinalPersonality": _b64("2"), key: _b64("0")})
          assert self.params.get(key) is None and self.params.get("LongitudinalPersonality") is None

  def test_a_drive_started_during_a_mixed_restore_stops_before_the_next_switch(self):
    real_put = Params.put
    for first, second in (lane_correction.KEYS, tuple(reversed(lane_correction.KEYS))):
      with self.subTest(first=first, second=second):
        self._new_subscriber()
        self.receive()
        for key in (*lane_correction.KEYS, "LongitudinalPersonality", "Mads"):
          self.params.remove(key)

        def put_then_start(params, key, value, block=False, after=first):
          real_put(params, key, value, block)
          if key == after:
            self.receive(started=True)

        config = {"LongitudinalPersonality": _b64("2"), first: _b64("1"), second: _b64("1"), "Mads": _b64("0")}
        with mock.patch.object(Params, "put", put_then_start), \
             self.assertRaisesRegex(RemoteWriteRefused, f"saved: LongitudinalPersonality, {first}; not saved from {second} on"):
          self.manager._apply_config(config)
        assert self.params.get("LongitudinalPersonality") == 2
        assert self.params.get(first) is True and self.params.get(second) is None
        assert self.params.get("Mads") is None

  def test_a_drive_started_while_preparing_a_switch_write_is_seen_before_the_store(self):
    real_cast = Params.python2cpp
    for key in lane_correction.KEYS:
      with self.subTest(key=key):
        self._new_subscriber()
        self.receive()
        self.params.remove(key)

        def cast_then_start(params, *args, target=key):
          made = real_cast(params, *args)
          if args[-1] == target:
            self.receive(started=True)
          return made

        with mock.patch.object(Params, "python2cpp", cast_then_start), mock.patch.object(Params, "put") as put, \
             self.assertRaisesRegex(RemoteWriteRefused, f"says the car is still parked; saved: nothing; not saved from {key} on"):
          self.manager._apply_config({key: _b64("1")})
        put.assert_not_called()
        assert self.params.get(key) is None

  def test_a_dropped_switch_write_is_not_restored_and_stops_the_request(self):
    real_put = Params.put
    for key in lane_correction.KEYS:
      for value in (True, False):
        with self.subTest(key=key, value=value):
          self.receive()
          self.params.remove(key)
          self.params.remove("Mads")

          def dropping(params, name, new, block=False, dropped=key):
            if name != dropped:
              real_put(params, name, new, block)

          encoded = _b64("1" if value else "0")
          with mock.patch.object(Params, "put", dropping), \
               self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing"):
            self.manager._apply_config({key: encoded, "Mads": _b64("0")})
          assert self.params.get(key) is None and self.params.get("Mads") is None
          self.manager._apply_config({key: encoded, "Mads": _b64("0")})
          assert self.params.get(key) is value and self.params.get("Mads") is False

  def test_recognized_non_rivian_restore_still_requires_parked_evidence(self):
    self.params.put("CarParams", car.CarParams.new_message(brand="toyota").to_bytes(), block=True)
    self.params.put_bool("IsOffroad", False, block=True)
    for value in (True, False):
      with self.subTest(value=value):
        self._new_subscriber()
        self.receive(started=True)
        self.params.remove("Blendful")
        self.params.remove("LongitudinalPersonality")
        with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved: Blendful can only change while parked"):
          self.manager._apply_config({"LongitudinalPersonality": _b64("2"), "Blendful": _b64("1" if value else "0")})
        assert self.params.get("Blendful") is None and self.params.get("LongitudinalPersonality") is None

  def test_valid_both_on_backup_is_read_back_and_kept_both_on(self):
    self.receive(ago=lane_correction.PARKED_FRESH / 2)
    read_back = lane_correction.read_back_value
    confirmed = []

    def reading(params, key, written, wait=lane_correction.WRITER_WAIT):
      outcome = read_back(params, key, written, wait)
      if key in lane_correction.KEYS:
        confirmed.append((key, written, outcome))
      return outcome

    config = {"Blendful": _b64("1"), "LaneCenteringEnabled": _b64("1"), "LongitudinalPersonality": _b64("2")}
    with mock.patch.object(lane_correction, "read_back_value", reading), \
         mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("restore must not select")), \
         mock.patch.object(parked_only, "turn_off", side_effect=AssertionError("restore must not select")):
      self.manager._apply_config(config)
    assert confirmed == [(key, b"1", lane_correction.CONFIRMED) for key in lane_correction.KEYS]
    assert self.params.get("Blendful") is True and self.params.get("LaneCenteringEnabled") is True
    assert self.params.get("LongitudinalPersonality") == 2
    assert lane_correction.in_conflict(self.params)
    assert not lane_correction.centering_selected(self.params)
    assert not lane_correction.blendful_selected(self.params, "rivian")


class TestLaneCenteringSettingsAreReadBack(OpenpilotTestCase):
  """write_guarded stores each of lane centering's own settings through lane_correction.store_value, whoever asks
  and whatever the car."""

  def setup_method(self):
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)

  def test_a_value_that_is_not_of_the_settings_type_is_not_saved_and_not_passed_over(self):
    for one_lane_correction in (False, True):
      for key, value in (("LaneCenteringGain", 1), ("LaneCenteringGain", "0.2"), ("LaneCenteringSingleLine", 1), ("LaneCenteringOffset", None)):
        with self.subTest(key=key, value=value, one_lane_correction=one_lane_correction):
          written: list[str] = []
          with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: IsMetric; not saved from {key} on"):
            parked_only.write_guarded({"IsMetric": True, key: value, "LongitudinalPersonality": 1}, self.params, schema_rules(), "test", written,
                                      one_lane_correction=one_lane_correction, device=just_parked)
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
