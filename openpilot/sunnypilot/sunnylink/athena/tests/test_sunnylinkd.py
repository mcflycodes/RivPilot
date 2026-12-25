"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import base64
import json
import os
import threading
import time
from unittest import mock

from opendbc.car.structs import car

from openpilot.cereal import custom
from openpilot.common.params import Params
from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import hold_store, put_file, put_folder, store_busy, values_folder
from openpilot.sunnypilot.sunnylink.parked_only import DeviceRuleInputs, RemoteWriteRefused
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.athena import rpc


class TestSunnylinkdMethods(OpenpilotTestCase):
  def setup_method(self):
    self.saved_params = []

    self.original_decode = sunnylinkd.decode_param_from_base64_encoded_string

    # saveParams decodes every value before writing; record what it would save
    def mock_decode_param(key, value, compression=False, params=None):
      self.saved_params.append((key, value, compression))
      return value

    sunnylinkd.decode_param_from_base64_encoded_string = mock_decode_param  # ty: ignore[invalid-assignment]

  def teardown_method(self):
    sunnylinkd.decode_param_from_base64_encoded_string = self.original_decode  # ty: ignore[invalid-assignment]

  def test_saveParams_blocked(self):
    blocked_params = {
      "GithubUsername": "attacker",
      "GithubSshKeys": "ssh-rsa attacker_key",
    }

    sunnylinkd.saveParams(blocked_params)

    assert len(self.saved_params) == 0

  def test_saveParams_allowed(self):
    allowed_params = {
      "SpeedLimitOffset": "5",
      "MyCustomParam": "123"
    }

    sunnylinkd.saveParams(allowed_params)

    # verify content
    assert len(self.saved_params) == 2
    keys_saved = [p[0] for p in self.saved_params]
    assert "SpeedLimitOffset" in keys_saved
    assert "MyCustomParam" in keys_saved

  def test_saveParams_mixed(self):
    mixed_params = {
      "GithubUsername": "attacker",
      "SpeedLimitOffset": "10"
    }

    sunnylinkd.saveParams(mixed_params)

    # should save allowed one
    assert len(self.saved_params) == 1
    assert self.saved_params[0][0] == "SpeedLimitOffset"
    assert self.saved_params[0][1] == "10"

  def test_toggleLogUpload_survives_session_process(self):
    sunnylinkd.DISALLOW_LOG_UPLOAD.clear()
    session = sunnylinkd.fork(sunnylinkd.toggleLogUpload, False)
    session.join()
    assert sunnylinkd.DISALLOW_LOG_UPLOAD.is_set()
    sunnylinkd.DISALLOW_LOG_UPLOAD.clear()


def _b64(value: str) -> str:
  return base64.b64encode(value.encode()).decode()


class TestSaveParamsParkedOnly(OpenpilotTestCase):
  """saveParams on the real Params store and save path: parked-only settings are refused while driving."""

  def setup_method(self):
    self.params = Params()

  def _drive(self, onroad: bool | None):
    if onroad is None:
      self.params.remove("IsOffroad")
    else:
      self.params.put_bool("IsOffroad", not onroad, block=True)

  def test_parked_only_refused_onroad(self):
    self._drive(True)
    with self.assertRaisesRegex(RemoteWriteRefused, "Mads"):
      sunnylinkd.saveParams({"Mads": _b64("0")})
    assert self.params.get("Mads") is None
    assert self.params.get("ParamsVersion") is None

  def test_whole_request_refused_onroad(self):
    self._drive(True)
    with self.assertRaisesRegex(RemoteWriteRefused, "OpenpilotEnabledToggle"):
      sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "OpenpilotEnabledToggle": _b64("0")})
    assert self.params.get("LongitudinalPersonality") is None
    assert self.params.get("OpenpilotEnabledToggle") is None

  def test_parked_only_saved_offroad(self):
    self._drive(False)
    sunnylinkd.saveParams({"Mads": _b64("0"), "OpenpilotEnabledToggle": _b64("0")})
    assert self.params.get("Mads") is False
    assert self.params.get("OpenpilotEnabledToggle") is False
    assert self.params.get("ParamsVersion") == 1

  def test_driving_allowed_saved_onroad(self):
    self._drive(True)
    sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2")})
    assert self.params.get("LongitudinalPersonality") == 2
    sunnylinkd.saveParams({"LongitudinalPersonality": _b64("0")})
    assert self.params.get("ParamsVersion") == 2

  def test_unknown_drive_state_refuses(self):
    self._drive(None)
    with self.assertRaises(RemoteWriteRefused):
      sunnylinkd.saveParams({"Mads": _b64("0")})
    assert self.params.get("Mads") is None

  def test_unreadable_drive_state_refuses(self):
    real_get_bool = Params.get_bool

    def get_bool(params, key, block=False):
      if key == "IsOffroad":
        raise OSError("params unreadable")
      return real_get_bool(params, key, block)

    self._drive(False)
    with mock.patch.object(Params, "get_bool", get_bool), self.assertRaises(RemoteWriteRefused):
      sunnylinkd.saveParams({"Mads": _b64("0")})
    assert self.params.get("Mads") is None

  def test_unreadable_schema_refuses_every_write_onroad(self):
    self._drive(True)
    with mock.patch.object(sunnylinkd, "schema_rules", lambda: None):
      with self.assertRaises(RemoteWriteRefused):
        sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2")})
      assert self.params.get("LongitudinalPersonality") is None
      self._drive(False)
      sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2")})
    assert self.params.get("LongitudinalPersonality") == 2

  def test_is_offroad_cannot_be_forged(self):
    self._drive(True)
    with self.assertRaises(RemoteWriteRefused):
      sunnylinkd.saveParams({"IsOffroad": _b64("1"), "Mads": _b64("0")})
    sunnylinkd.saveParams({"IsOffroad": _b64("1")})
    assert self.params.get_bool("IsOffroad") is False
    assert self.params.get("Mads") is None

  def test_torque_override_values_follow_live_override(self):
    # the page allows these onroad when live override is on; this car has no CarParams, so torque_allowed is False
    self._drive(True)
    self.params.put_bool("CustomTorqueParams", True, block=True)
    self.params.put_bool("TorqueParamsOverrideEnabled", True, block=True)
    with self.assertRaises(RemoteWriteRefused):
      sunnylinkd.saveParams({"TorqueParamsOverrideFriction": _b64("0.2")})
    with mock.patch.object(DeviceRuleInputs, "capability", lambda self, field: field == "torque_allowed"):
      sunnylinkd.saveParams({"TorqueParamsOverrideFriction": _b64("0.2")})
      assert self.params.get("TorqueParamsOverrideFriction") == 0.2
      self.params.put_bool("TorqueParamsOverrideEnabled", False, block=True)
      with self.assertRaises(RemoteWriteRefused):
        sunnylinkd.saveParams({"TorqueParamsOverrideFriction": _b64("0.3")})
    assert self.params.get("TorqueParamsOverrideFriction") == 0.2

  def test_refusal_reaches_the_caller(self):
    self._drive(True)
    call = {"jsonrpc": "2.0", "id": 7, "method": "saveParams", "params": {"params_to_update": {"Mads": _b64("0")}}}
    response = json.loads(rpc.handle(call))
    assert response["id"] == 7
    assert response["error"]["code"] == rpc.SERVER_ERROR
    assert "Mads" in response["error"]["message"]
    assert self.params.get("Mads") is None

  def test_drive_starting_mid_request_stops_it(self):
    self._drive(False)
    real_put = Params.put

    def put_then_start_drive(params, key, value, block=False):
      real_put(params, key, value, block)
      if key != "IsOffroad":
        self._drive(True)

    with mock.patch.object(Params, "put", put_then_start_drive):
      with self.assertRaisesRegex(RemoteWriteRefused, "saved: LongitudinalPersonality; not saved from Mads on"):
        sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "Mads": _b64("0")})
    assert self.params.get("LongitudinalPersonality") == 2
    assert self.params.get("Mads") is None
    assert self.params.get("ParamsVersion") == 1  # the partial write is still announced

  def test_drive_starting_while_values_are_decoded(self):
    self._drive(False)
    real_decode = sunnylinkd.decode_param_from_base64_encoded_string

    def decode_then_start_drive(*args, **kwargs):
      value = real_decode(*args, **kwargs)
      self._drive(True)
      return value

    with mock.patch.object(sunnylinkd, "decode_param_from_base64_encoded_string", decode_then_start_drive):
      with self.assertRaisesRegex(RemoteWriteRefused, "Mads"):
        sunnylinkd.saveParams({"Mads": _b64("0"), "LongitudinalPersonality": _b64("2")})
    assert self.params.get("Mads") is None
    assert self.params.get("LongitudinalPersonality") is None

  def test_device_started_counts_as_onroad(self):
    self._drive(False)  # IsOffroad not yet flipped by the manager
    with mock.patch.object(sunnylinkd, "_device_started", True):
      with self.assertRaises(RemoteWriteRefused):
        sunnylinkd.saveParams({"Mads": _b64("0")})
    assert self.params.get("Mads") is None
    with mock.patch.object(sunnylinkd, "_device_started", False):
      sunnylinkd.saveParams({"Mads": _b64("0")})
    assert self.params.get("Mads") is False

  def test_rivpilot_settings_parked_only(self):
    writes = {"RivPilotFollowStandard": _b64("-10"), "RivPilotSpeedAggressive": _b64("20"), "SPStopDistance": _b64("50"),
              "RivPilotPersonalitySpeedOffset": _b64("0")}
    for key, value in writes.items():
      self._drive(True)
      with self.assertRaisesRegex(RemoteWriteRefused, key):
        sunnylinkd.saveParams({key: value})
      assert self.params.get(key) is None
    self._drive(False)
    sunnylinkd.saveParams(writes)
    assert self.params.get("RivPilotFollowStandard") == -10
    assert self.params.get("SPStopDistance") == 50
    assert self.params.get("RivPilotPersonalitySpeedOffset") is False

  def test_lane_centering_settings_parked_only(self):
    patcher = mock.patch.object(sunnylinkd, "device_state", lambda: (False, 0.0))  # its own device state: just arrived, and parked
    patcher.start()
    self.addCleanup(patcher.stop)
    writes = {"LaneCenteringEnabled": _b64("0"), "LaneCenteringGain": _b64("1.0"), "LaneCenteringDeadband": _b64("0.1"),
              "LaneCenteringE2EAuthority": _b64("0.0"), "LaneCenteringOffset": _b64("0.3"), "LaneCenteringSingleLine": _b64("1"),
              "LaneCenteringSingleLineEdgeDist": _b64("1.8"), "LaneCenteringSingleLineLaneDist": _b64("1.8")}
    self.params.put("CarParams", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    for key, value in writes.items():
      self._drive(True)
      with self.assertRaisesRegex(RemoteWriteRefused, key):
        sunnylinkd.saveParams({key: value})
      assert self.params.get(key) is None
    self._drive(None)  # drive state unknown: treated as driving
    with self.assertRaises(RemoteWriteRefused):
      sunnylinkd.saveParams(writes)
    assert self.params.get("LaneCenteringEnabled") is None
    self._drive(False)
    sunnylinkd.saveParams(writes)
    assert self.params.get("LaneCenteringEnabled") is False
    assert self.params.get("LaneCenteringGain") == 1.0
    assert self.params.get("LaneCenteringSingleLine") is True

  def test_camera_speed_settings_parked_only_on_rivian(self):
    writes = {"SpeedLimitMode": _b64("3"), "SpeedLimitOffsetType": _b64("2"), "SpeedLimitValueOffset": _b64("10")}
    self._drive(True)
    with self.assertRaises(RemoteWriteRefused):  # brand unknown
      sunnylinkd.saveParams(writes)
    # a previous drive's CarParamsPersistent of another brand, this drive's CarParams not written yet: locked
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand="toyota").to_bytes(), block=True)
    with self.assertRaisesRegex(RemoteWriteRefused, "SpeedLimitMode"):
      sunnylinkd.saveParams(writes)
    for brand in ("rivian", "mock", ""):
      self.params.put("CarParams", car.CarParams.new_message(brand=brand).to_bytes(), block=True)
      with self.assertRaisesRegex(RemoteWriteRefused, "SpeedLimitMode"):
        sunnylinkd.saveParams(writes)
    assert self.params.get("SpeedLimitMode") is None
    self.params.put("CarParams", car.CarParams.new_message(brand="toyota").to_bytes(), block=True)
    sunnylinkd.saveParams(writes)
    assert self.params.get("SpeedLimitMode") == 3
    assert self.params.get("SpeedLimitValueOffset") == 10

  def test_maneuver_modes_refused_onroad(self):
    for key in ("LongitudinalManeuverMode", "LateralManeuverMode"):
      self._drive(True)
      with self.assertRaisesRegex(RemoteWriteRefused, key):
        sunnylinkd.saveParams({key: _b64("1")})
      assert self.params.get(key) is None
      self._drive(False)
      sunnylinkd.saveParams({key: _b64("1")})
      assert self.params.get(key) is True

  def test_capability_inputs_never_written(self):
    forged = car.CarParams.new_message(brand="toyota").to_bytes()
    keys = ("CarParams", "CarParamsCache", "CarParamsPersistent", "CarParamsPrevRoute", "CarParamsSP", "CarParamsSPCache",
            "CarParamsSPPersistent")
    for onroad in (True, False):
      self._drive(onroad)
      sunnylinkd.saveParams({key: base64.b64encode(forged).decode() for key in keys} |
                            {"IsReleaseSpBranch": _b64("1"), "IsDevelopmentBranch": _b64("1"), "IsReleaseBranch": _b64("1"),
                             "ModelRunnerTypeCache": _b64("1")})
      for key in (*keys, "IsReleaseSpBranch", "IsDevelopmentBranch", "IsReleaseBranch", "ModelRunnerTypeCache"):
        assert self.params.get(key) is None, key
    assert self.params.get("ParamsVersion") is None

  def test_params_version_counts_concurrent_requests(self):
    self._drive(False)
    threads = [threading.Thread(target=sunnylinkd.saveParams, args=({"LongitudinalPersonality": _b64(str(i % 3))},))
               for i in range(8)]
    for t in threads:
      t.start()
    for t in threads:
      t.join()
    assert self.params.get("ParamsVersion") == 8


class TestSaveParamsOneLaneCorrection(OpenpilotTestCase):
  """saveParams on the real store and save path: on a Rivian only one of Blendful and lane centering can be on, they
  change only while parked, and a remote write does not turn the other one off for the driver."""

  def setup_method(self):
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)
    self.device: list = [(False, 0.0)]
    patcher = mock.patch.object(sunnylinkd, "device_state", lambda: self.device[0])
    patcher.start()
    self.addCleanup(patcher.stop)

  def _car(self, brand, this_drive=False):
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand=brand).to_bytes(), block=True)
    if this_drive:
      self.params.put("CarParams", car.CarParams.new_message(brand=brand).to_bytes(), block=True)

  def _store(self, blendful, centering):
    self.params.put_bool("Blendful", blendful, block=True)
    self.params.put_bool("LaneCenteringEnabled", centering, block=True)

  def _stored(self):
    return self.params.get("Blendful", return_default=True), self.params.get("LaneCenteringEnabled", return_default=True)

  def _save(self, **values):
    sunnylinkd.saveParams({key: _b64("1" if value else "0") for key, value in values.items()})

  def test_turning_one_on_beside_the_other_is_refused(self):
    self._car("rivian")
    for stored, request in (((False, True), {"Blendful": True}), ((True, False), {"LaneCenteringEnabled": True}),
                            ((False, False), {"Blendful": True, "LaneCenteringEnabled": True}),
                            ((True, True), {"Blendful": True}), ((True, True), {"LaneCenteringEnabled": True})):
      with self.subTest(stored=stored, request=request):
        self._store(*stored)
        self.params.remove("ParamsVersion")
        with self.assertRaisesRegex(RemoteWriteRefused, "only one of Blendful and Lane Centering"):
          self._save(**request)
        assert self._stored() == stored, "nothing saved, and the other one not turned off"
        assert self.params.get("ParamsVersion") is None

  def test_lane_centering_never_stored_is_off(self):
    # A device that never stored lane centering, or whose stored value a build without the setting deleted, has
    # it off. Blendful is saved beside it like beside one stored off, and nothing stores lane centering for that
    self._car("rivian")
    self.params.remove("LaneCenteringEnabled")
    self.params.put_bool("Blendful", False, block=True)
    self._save(Blendful=True)
    assert self.params.get("Blendful") is True and self.params.get("LaneCenteringEnabled") is None
    assert lane_correction.stored(self.params) == (True, False) and lane_correction.selection(self.params) == lane_correction.BLENDFUL
    # lane centering is then turned on only by a request that says so, and not beside Blendful
    with self.assertRaisesRegex(RemoteWriteRefused, "only one of Blendful and Lane Centering"):
      self._save(LaneCenteringEnabled=True)
    assert self.params.get("LaneCenteringEnabled") is None
    self._save(Blendful=False)
    assert self.params.get("LaneCenteringEnabled") is None and lane_correction.selection(self.params) == lane_correction.NONE
    # and only while parked: with a drive started nothing is stored
    self.device[0] = (True, 0.0)
    with self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled"):
      self._save(LaneCenteringEnabled=True)
    assert self.params.get("LaneCenteringEnabled") is None and lane_correction.selection(self.params) == lane_correction.NONE
    self.device[0] = (False, 0.0)
    self._save(LaneCenteringEnabled=True)
    assert self.params.get("LaneCenteringEnabled") is True and lane_correction.selection(self.params) == lane_correction.CENTERING

  def test_choosing_the_other_one(self):
    self._car("rivian")
    # in one request that turns the first off, or in two
    self._store(False, True)
    self._save(Blendful=True, LaneCenteringEnabled=False)
    assert self._stored() == (True, False)
    self._save(LaneCenteringEnabled=True, Blendful=False)
    assert self._stored() == (False, True)
    self._save(LaneCenteringEnabled=False)
    self._save(Blendful=True)
    assert self._stored() == (True, False)

  def test_the_one_turned_off_is_written_first(self):
    # whatever order the request names them in, there is no moment with both stored on
    self._car("rivian")
    real_put, real_put_bool = Params.put, Params.put_bool
    for stored, request in (((False, True), {"Blendful": True, "LaneCenteringEnabled": False}),
                            ((True, False), {"LaneCenteringEnabled": True, "Blendful": False})):
      self._store(*stored)
      seen = []

      def put(params, key, value, block=False, seen=seen, real=real_put):
        real(params, key, value, block)
        if key in ("Blendful", "LaneCenteringEnabled"):
          seen.append(self._stored())

      with mock.patch.object(Params, "put", put), mock.patch.object(Params, "put_bool", lambda *a, **k: put(*a, **k, real=real_put_bool)):
        self._save(**request)
      assert (True, True) not in seen and len(seen) == 2
      assert seen[0] == (False, False)

  def test_turning_either_off_is_always_saved(self):
    self._car("rivian")
    for stored in ((True, True), (True, False), (False, True), (False, False)):
      for key in ("Blendful", "LaneCenteringEnabled"):
        self._store(*stored)
        self._save(**{key: False})
        expected = (False, stored[1]) if key == "Blendful" else (stored[0], False)
        assert self._stored() == expected

  def test_switches_need_fresh_valid_parked_device_state(self):
    self._car("rivian")
    fresh = lane_correction.PARKED_FRESH
    for name, state in (("none received or invalid", None), ("stale", (False, fresh + 0.5)), ("started", (True, 0.0)),
                        ("from a clock ahead of this one", (False, -5.0))):
      for key in lane_correction.KEYS:
        with self.subTest(name=name, key=key):
          self._store(True, True)
          self.params.remove("LongitudinalPersonality")
          self.device[0] = state
          with self.assertRaisesRegex(RemoteWriteRefused, f"nothing was saved: {key} can only change while parked"):
            sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), key: _b64("0")})
          assert self._stored() == (True, True) and self.params.get("LongitudinalPersonality") is None

  def test_a_mixed_remote_request_rechecks_parked_before_each_switch(self):
    self._car("rivian")
    real_put = Params.put
    for key in lane_correction.KEYS:
      with self.subTest(key=key):
        self._store(True, True)
        self.params.remove("LongitudinalPersonality")
        self.params.remove("Mads")
        self.device[0] = (False, 0.0)

        def put_then_start(params, name, value, block=False):
          real_put(params, name, value, block)
          if name == "LongitudinalPersonality":
            self.device[0] = (True, 0.0)

        with mock.patch.object(Params, "put", put_then_start), \
             self.assertRaisesRegex(RemoteWriteRefused, f"saved: LongitudinalPersonality; not saved from {key} on"):
          sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), key: _b64("0"), "Mads": _b64("0")})
        assert self.params.get("LongitudinalPersonality") == 2 and self._stored() == (True, True)
        assert self.params.get("Mads") is None

  def test_both_are_parked_only_on_a_rivian(self):
    self._car("rivian", this_drive=True)
    self._store(False, False)
    self.params.put_bool("IsOffroad", False, block=True)
    self.device[0] = (True, 0.0)
    for key in ("Blendful", "LaneCenteringEnabled"):
      for value in (True, False):
        with self.assertRaisesRegex(RemoteWriteRefused, key):
          self._save(**{key: value})
    assert self._stored() == (False, False)
    self._store(True, False)
    with self.assertRaisesRegex(RemoteWriteRefused, "Blendful"):
      self._save(Blendful=False)
    assert self._stored() == (True, False)

  def test_the_other_turned_on_during_the_request_stops_it(self):
    # the device's own screen turns lane centering on between the check and the write
    self._car("rivian")
    self._store(False, False)
    real_put = Params.put

    def put(params, key, value, block=False):
      real_put(params, key, value, block)
      if key == "LongitudinalPersonality":
        real_put(params, "LaneCenteringEnabled", True, True)

    with mock.patch.object(Params, "put", put), self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled was turned on"):
      sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "Blendful": _b64("1")})
    assert self._stored() == (False, True)
    assert self.params.get("LongitudinalPersonality") == 2

  def test_another_car_is_as_before(self):
    # lane centering never runs there, and its stored value, on here, does not hold Blendful back
    for brand in ("toyota", "honda"):
      self._car(brand, this_drive=True)
      for onroad in (False, True):
        with self.subTest(brand=brand, onroad=onroad):
          self._store(False, True)
          self.params.put_bool("IsOffroad", not onroad, block=True)
          self.device[0] = (onroad, 0.0)  # truthful fresh device state, started exactly while onroad
          with mock.patch.object(sunnylinkd, "device_started", lambda onroad=onroad: onroad):
            self._save(Blendful=True)
            assert self._stored() == (True, True)
            self._save(Blendful=False)
            assert self._stored() == (False, True)
      self.params.put_bool("IsOffroad", True, block=True)
      self.device[0] = (False, 0.0)

  def test_retained_identity_at_drive_start_is_not_an_onroad_exemption(self):
    for brand in ("toyota", "honda"):
      for value in (True, False):
        for sample_started in (True, False):
          with self.subTest(brand=brand, value=value, valid_sample_started=sample_started):
            self._car(brand, this_drive=True)
            self._store(not value, False)
            self.params.remove("LongitudinalPersonality")
            self.params.put_bool("IsOffroad", True, block=True)  # manager has not finished the rising-edge transition
            # Raw started is newer. The valid sample can also be the previous parked one: that contradiction fails closed.
            self.device[0] = (sample_started, 0.0)
            with mock.patch.object(sunnylinkd, "device_started", lambda: True), \
                 self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved: Blendful can only change while parked"):
              sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "Blendful": _b64("1" if value else "0")})
            assert self.params.get("LongitudinalPersonality") is None and self._stored() == (not value, False)

  def test_drive_start_after_admission_invalidates_retained_identity_exemption(self):
    real_put = Params.put
    for sample_started in (True, False):
      with self.subTest(valid_sample_started=sample_started):
        self._car("toyota", this_drive=True)
        self._store(False, False)
        self.params.remove("LongitudinalPersonality")
        self.params.remove("IsMetric")
        self.params.put_bool("IsOffroad", True, block=True)
        started = [False]
        self.device[0] = (False, 0.0)

        def put_then_start(params, key, value, block=False, valid_sample_started=sample_started, state=started):
          real_put(params, key, value, block)
          if key == "LongitudinalPersonality":
            # Manager has not cleared CarParams or flipped IsOffroad. Raw started can be newer than the valid sample.
            state[0] = True
            self.device[0] = (valid_sample_started, 0.0)

        with mock.patch.object(sunnylinkd, "device_started", lambda state=started: state[0]), mock.patch.object(Params, "put", put_then_start), \
             self.assertRaisesRegex(RemoteWriteRefused, "saved: LongitudinalPersonality; not saved from Blendful on"):
          sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "Blendful": _b64("1"), "IsMetric": _b64("1")})
        assert self.params.get("LongitudinalPersonality") == 2 and self.params.get("IsMetric") is None
        assert self._stored() == (False, False)

  def test_a_previous_drives_non_rivian_identity_does_not_exempt_blendful(self):
    self._car("toyota")  # previous drive only: no current-drive CarParams
    self._store(False, False)
    self.params.put_bool("IsOffroad", False, block=True)
    self.device[0] = (True, 0.0)
    with self.assertRaisesRegex(RemoteWriteRefused, "Blendful"):
      self._save(Blendful=True)
    assert self._stored() == (False, False)

  def test_non_rivian_blendful_exemption_does_not_admit_a_mixed_tuning_request(self):
    self._car("toyota", this_drive=True)
    self._store(False, False)
    self.device[0] = None
    with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved: Blendful, LaneCenteringGain"):
      sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "Blendful": _b64("1"), "LaneCenteringGain": _b64("0.2")})
    assert self.params.get("LongitudinalPersonality") is None and self.params.get("LaneCenteringGain") is None
    assert self._stored() == (False, False)

  def test_blendful_exemption_is_rechecked_when_current_identity_changes(self):
    real_put = Params.put
    for identity, onroad in (("rivian", True), ("missing", True), ("missing", False)):
      with self.subTest(identity=identity, onroad=onroad):
        self.params.remove("CarParams")
        self._car("toyota", this_drive=True)
        self._store(False, False)
        self.params.remove("LongitudinalPersonality")
        self.params.remove("IsMetric")
        self.params.put_bool("IsOffroad", not onroad, block=True)
        # Offroad admission requires fresh parked evidence; losing it with current identity must still stop the write.
        self.device[0] = (True, 0.0) if onroad else (False, 0.0)

        def put_then_change_identity(params, key, value, block=False, new_identity=identity, onroad=onroad):
          real_put(params, key, value, block)
          if key == "LongitudinalPersonality":
            if new_identity == "rivian":
              real_put(params, "CarParams", car.CarParams.new_message(brand="rivian").to_bytes(), True)
            else:
              params.remove("CarParams")
              if not onroad:
                self.device[0] = None

        with mock.patch.object(Params, "put", put_then_change_identity), \
             self.assertRaisesRegex(RemoteWriteRefused, "saved: LongitudinalPersonality; not saved from Blendful on"):
          sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "Blendful": _b64("1"), "IsMetric": _b64("1")})
        assert self.params.get("LongitudinalPersonality") == 2 and self.params.get("IsMetric") is None
        assert self._stored() == (False, False)

  def test_a_device_that_has_not_met_a_car(self):
    # no car to tell: parked, Blendful is saved as on any car. If the car turns out to be a Rivian, both on runs neither
    self._store(False, True)
    self._save(Blendful=True)
    assert self._stored() == (True, True)
    # and while driving with no CarParams yet it is parked-only, as the other Rivian-only locks are
    self.params.put_bool("IsOffroad", False, block=True)
    self.device[0] = (True, 0.0)
    with self.assertRaisesRegex(RemoteWriteRefused, "Blendful"):
      self._save(Blendful=False)

  def test_a_car_that_cannot_be_read_is_taken_as_a_rivian(self):
    self._store(False, True)
    with mock.patch.object(DeviceRuleInputs, "capability", side_effect=OSError("unreadable")):
      with self.assertRaises(RemoteWriteRefused):
        self._save(Blendful=True)
    assert self._stored() == (False, True)

  def test_another_car_is_written_as_it_came(self):
    # no reordering, no lock, both may be on: nothing of the Rivian rule touches a request on another car
    request = {"LaneCenteringEnabled": _b64("1"), "LongitudinalPersonality": _b64("2"), "Blendful": _b64("1"), "IsMetric": _b64("1")}
    for brand in ("toyota", "honda"):
      self._car(brand)
      self._store(False, False)
      order = []
      real_put = Params.put

      def put(params, key, value, block=False, order=order, real_put=real_put):
        order.append(key)
        real_put(params, key, value, block)

      with mock.patch.object(Params, "put", put), mock.patch.object(lane_correction, "selection_lock", side_effect=AssertionError("locked")), \
           mock.patch("openpilot.sunnypilot.sunnylink.parked_only.turn_on", side_effect=AssertionError("turn_on")), \
           mock.patch("openpilot.sunnypilot.sunnylink.parked_only.turn_off", side_effect=AssertionError("turn_off")):
        sunnylinkd.saveParams(dict(request))
      assert order[:4] == list(request), order
      assert self._stored() == (True, True)
    # on a Rivian the one turned on goes last, and a request that names neither is written as it came there too
    self._car("rivian")
    self._store(False, True)
    order = []

    def put_any(params, key, value, block=False, real=real_put):
      order.append(key)
      real(params, key, value, block)

    real_put_bool = Params.put_bool
    with mock.patch.object(Params, "put", put_any), mock.patch.object(Params, "put_bool", lambda *a, **k: put_any(*a, **k, real=real_put_bool)):
      sunnylinkd.saveParams({"Blendful": _b64("1"), "LongitudinalPersonality": _b64("2"), "LaneCenteringEnabled": _b64("0"), "IsMetric": _b64("1")})
      assert order[:4] == ["LongitudinalPersonality", "LaneCenteringEnabled", "IsMetric", "Blendful"], order
      assert self._stored() == (True, False)
      del order[:]
      with mock.patch("openpilot.sunnypilot.sunnylink.parked_only.turn_on", side_effect=AssertionError("turn_on")):
        sunnylinkd.saveParams({"IsMetric": _b64("0"), "LongitudinalPersonality": _b64("1")})
      assert order[:2] == ["IsMetric", "LongitudinalPersonality"], order

  def test_both_on_is_cleared_remotely_whatever_the_model(self):
    # Both stored on, as an update or a restored backup can leave them, with the Default model, where Blendful has
    # nothing to run in, or any other: turning either off is saved, alone or with the other turned on, and so is a
    # request that names neither. Turning one off waits for nobody.
    self._car("rivian")
    runners = (None, int(custom.ModelManagerSP.Runner.stock), int(custom.ModelManagerSP.Runner.tinygrad))
    for runner in runners:
      if runner is None:
        self.params.remove("ModelRunnerTypeCache")
      else:
        self.params.put("ModelRunnerTypeCache", runner, block=True)
      with self.subTest(runner=runner):
        for request, expected in (({"Blendful": False}, (False, True)), ({"LaneCenteringEnabled": False}, (True, False)),
                                  ({"Blendful": False, "LaneCenteringEnabled": True}, (False, True)),
                                  ({"LaneCenteringEnabled": False, "Blendful": True}, (True, False)),
                                  ({"Blendful": False, "LaneCenteringEnabled": False}, (False, False))):
          self._store(True, True)
          self._save(**request)
          assert self._stored() == expected, request
        self._store(True, True)
        sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2")})
        assert self.params.get("LongitudinalPersonality") == 2 and self._stored() == (True, True)
        with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.05), lane_correction.selection_lock(self.params):
          self._save(Blendful=False)
          assert self._stored() == (False, True)
          self._store(True, True)
          self._save(LaneCenteringEnabled=False)
          assert self._stored() == (True, False)

  def test_turning_one_on_takes_its_turn_and_stores_nothing_when_it_cannot(self):
    self._car("rivian")
    self._store(False, False)
    with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.05), lane_correction.selection_lock(self.params):
      with self.assertRaisesRegex(RemoteWriteRefused, "busy"):
        sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "Blendful": _b64("1")})
    assert self._stored() == (False, False) and self.params.get("LongitudinalPersonality") == 2
    self._save(Blendful=True)
    assert self._stored() == (True, False)

  def test_a_drive_that_starts_while_it_waits_its_turn_is_seen_before_the_write(self):
    self._car("rivian", this_drive=True)
    self._store(False, False)
    held = threading.Event()

    def another_writer():
      with lane_correction.selection_lock(self.params):
        held.set()
        time.sleep(0.2)
        self.params.put_bool("IsOffroad", False, block=True)  # the drive starts while the remote write is waiting

    thread = threading.Thread(target=another_writer)
    thread.start()
    assert held.wait(5)
    with self.assertRaisesRegex(RemoteWriteRefused, "drive started"):
      self._save(Blendful=True)
    thread.join(5)
    assert self._stored() == (False, False)

  # --- review follow-up: nothing is reported saved until it is read back, and only a plain 0 in the other's file is off

  def _version(self):
    return self.params.get("ParamsVersion") or 0

  def test_a_write_the_store_drops_is_not_reported_saved(self):
    # The store tells its caller nothing about a write that failed. A request whose write did not land is refused,
    # says what was saved before it, and what comes after it in the request is not written
    self._car("rivian")
    real_put_bool = Params.put_bool

    def dropping(*dropped):
      def put_bool(params, key, value, block=False):
        if key not in dropped:
          real_put_bool(params, key, value, block)
      return mock.patch.object(Params, "put_bool", put_bool)

    for key in lane_correction.KEYS:
      other = lane_correction.other(key)
      with self.subTest(key=key, request="on"):
        self._store(False, False)
        version = self._version()
        with dropping(key), self.assertRaisesRegex(RemoteWriteRefused, f"{key} could not be stored; saved: nothing; not saved from {key} on"):
          self._save(**{key: True})
        assert self._stored() == (False, False) and self._version() == version
      with self.subTest(key=key, request="off"):
        self._store(True, True)
        version = self._version()
        with dropping(key), self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing"):
          self._save(**{key: False})
        assert self._stored() == (True, True) and self._version() == version
      with self.subTest(key=key, request="this one off, the other on: the off does not land"):
        # the one to be turned on is not stored beside one whose off did not land, and the off is not reported saved
        self._store(*(name == key for name in lane_correction.KEYS))
        with dropping(key), self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing; not saved from {key} on"):
          self._save(**{other: True, key: False})
        assert self._stored() == tuple(name == key for name in lane_correction.KEYS)
      with self.subTest(key=key, request="another setting, then this one on"):
        self._store(False, False)
        version = self._version()
        with dropping(key), self.assertRaisesRegex(RemoteWriteRefused, f"saved: LongitudinalPersonality, IsMetric; not saved from {key} on"):
          sunnylinkd.saveParams({"LongitudinalPersonality": _b64("1"), key: _b64("1"), "IsMetric": _b64("1")})
        assert self._stored() == (False, False) and self.params.get("LongitudinalPersonality") == 1
        assert self._version() == version + 1, "what was saved before it is still announced"
        self._save(**{key: True})
        assert self.params.get(key) is True, "and one that lands is saved"

  # --- review follow-up: the drive state is checked after everything a write waits for, and a write that could not
  # --- be read back is reported as neither saved nor not saved

  def test_a_drive_that_starts_while_the_other_switch_is_read_is_seen_before_the_write(self):
    # Turning one on reads the other as off first, under the lock, and that read may wait for a write in progress.
    # The drive starts during it: the device says so, or the manager has stored it
    self._car("rivian", this_drive=True)
    read, write = lane_correction.read_switches, lane_correction._write
    for key in lane_correction.KEYS:
      for how in ("the device says so", "the manager stored it", "it does not start"):
        with self.subTest(key=key, how=how):
          self.params.put_bool("IsOffroad", True, block=True)
          self._store(False, False)
          version = self._version()
          started, writing, during = [None], [False], []

          def one_write(*args, write=write, writing=writing, **kwargs):
            writing[0] = True
            try:
              return write(*args, **kwargs)
            finally:
              writing[0] = False

          def reading(params, keys, wait=0.0, read=read, writing=writing, during=during, started=started, how=how):
            held = read(params, keys, wait)
            if writing[0]:  # the read turn_on makes of the other switch, not the look at the whole request before it
              during.append((keys, wait))
              if how == "the device says so":
                started[0] = True
              elif how == "the manager stored it":
                params.put_bool("IsOffroad", False, block=True)
            return held

          with mock.patch.object(lane_correction, "read_switches", reading), mock.patch.object(lane_correction, "_write", one_write), \
               mock.patch.object(sunnylinkd, "device_started", lambda started=started: started[0]):
            if how == "it does not start":
              self._save(**{key: True})
            else:
              with self.assertRaisesRegex(RemoteWriteRefused, f"drive started during the request; saved: nothing; not saved from {key} on"):
                self._save(**{key: True})
          assert during == [((lane_correction.other(key),), lane_correction.WRITER_WAIT)]
          stored_it = how == "it does not start"
          assert self.params.get(key) is stored_it and self._version() == version + stored_it

  def test_a_write_that_lands_while_the_store_stays_busy_is_not_reported_unsaved(self):
    # The write lands, and other writers keep the store's lock for longer than the request waits to read its value
    # back. Saying it was not saved would be false, and the page would never be told to look again
    self._car("rivian")
    real_put_bool = Params.put_bool
    holders = []

    def then_busy(params, key, value, block=False):
      real_put_bool(params, key, value, block)
      if key in lane_correction.KEYS:
        holders.append(hold_store(params, lane_correction.WRITER_WAIT + 0.75))

    for key in lane_correction.KEYS:
      for value in (True, False):
        with self.subTest(key=key, value=value):
          self._store(not value, False) if key == "Blendful" else self._store(False, not value)
          version = self._version()
          # one turned on is written after everything else in the request, one turned off where it stands in it
          saved = "LongitudinalPersonality, IsMetric" if value else "LongitudinalPersonality"
          self.params.remove("IsMetric")
          with mock.patch.object(Params, "put_bool", then_busy), \
               self.assertRaisesRegex(RemoteWriteRefused, f"not confirmed: {key} was written and could not be read back, so it may or may not be " +
                                                          f"saved; saved: {saved}; nothing after {key} was written") as refused:
            sunnylinkd.saveParams({"LongitudinalPersonality": _b64("1"), key: _b64("1" if value else "0"), "IsMetric": _b64("1")})
          for holder in holders:
            holder.join(10)
          assert "not saved" not in str(refused.exception) and "could not be stored" not in str(refused.exception)
          assert self.params.get(key) is value, "it landed"
          assert bool(self.params.get("IsMetric")) is value, "and nothing after it was written"
          assert self._version() == version + 1, "the page is told to look again"
          # on its own, with nothing saved before it: still announced, since it may have changed
          self._store(not value, False) if key == "Blendful" else self._store(False, not value)
          version = self._version()
          with mock.patch.object(Params, "put_bool", then_busy), self.assertRaisesRegex(RemoteWriteRefused, f"not confirmed: {key} .* saved: nothing;"):
            self._save(**{key: value})
          for holder in holders:
            holder.join(10)
          assert self.params.get(key) is value and self._version() == version + 1

  def test_an_off_that_never_landed_is_not_confirmed_by_a_default(self):
    # Blendful was never stored, so it reads as its default, off. Turning it off writes it, and a write that does not
    # land leaves it reading as off all the same: that is not the write having been stored
    self._car("rivian")
    real_put_bool = Params.put_bool

    def dropped(params, key, value, block=False):
      if key not in lane_correction.KEYS:
        real_put_bool(params, key, value, block)

    self._store(False, False)
    put_file(self.params, "Blendful", None)
    version = self._version()
    with mock.patch.object(Params, "put_bool", dropped), \
         self.assertRaisesRegex(RemoteWriteRefused, "not saved: Blendful could not be stored; saved: nothing; not saved from Blendful on"):
      self._save(Blendful=False)
    assert not os.path.lexists(self.params.get_param_path("Blendful")) and self._version() == version
    self._save(Blendful=False)
    assert lane_correction.stored_now(self.params, "Blendful") is False and self._version() == version + 1

  def test_a_write_the_real_store_cannot_make_is_not_reported_saved(self):
    self._car("rivian")
    for key in lane_correction.KEYS:
      for value in (True, False):
        with self.subTest(key=key, value=value, way="a folder where the value's file goes"):
          self._store(False, False)
          put_folder(self.params, key)
          with self.assertRaisesRegex(RemoteWriteRefused, f"{key} could not be stored"):
            self._save(**{key: value})
          assert os.path.isdir(self.params.get_param_path(key))
          put_file(self.params, key, b"0")
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    for key in lane_correction.KEYS:
      for value in (True, False):
        with self.subTest(key=key, value=value, way="values that may not be written"):
          self._store(not value and key == "Blendful", not value and key == "LaneCenteringEnabled")
          before = self._stored()
          os.chmod(folder, 0o555)
          try:
            with self.assertRaisesRegex(RemoteWriteRefused, f"{key} could not be stored"):
              self._save(**{key: value})
          finally:
            os.chmod(folder, 0o775)
          assert self._stored() == before

  def test_one_is_turned_on_only_while_the_other_is_stored_as_exactly_off(self):
    # Through the store, an empty or unreadable Blendful reads as its default, off, and a lane centering that holds
    # anything but 1 reads as off: either let the other be turned on beside a value nobody could vouch for
    self._car("rivian")
    for key in lane_correction.KEYS:
      other = lane_correction.other(key)
      for name, spoil in (("empty", lambda other=other: put_file(self.params, other, b"")), ("a 2", lambda other=other: put_file(self.params, other, b"2")),
                          ("a 0 and a line end", lambda other=other: put_file(self.params, other, b"0\n")),
                          ("a folder", lambda other=other: put_folder(self.params, other))):
        with self.subTest(key=key, other_is=name):
          put_file(self.params, other, b"0")
          self._store(False, False)
          spoil()
          with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved"):
            self._save(**{key: True})
          assert self.params.get(key) is False
          # in one request with the other turned off, the off is written first and read back, and then it is saved
          if name != "a folder":
            self._save(**{key: True, other: False})
            assert self.params.get(key) is True and self.params.get(other) is False
      put_file(self.params, other, b"0")
    # the other busy for longer than a writer waits is not known to be off either
    self._store(False, False)
    with store_busy(self.params), mock.patch.object(lane_correction, "WRITER_WAIT", 0.05), \
         mock.patch("openpilot.sunnypilot.sunnylink.parked_only.WRITER_WAIT", 0.05), self.assertRaises(RemoteWriteRefused):
      self._save(Blendful=True)
    assert self._stored() == (False, False)

  def test_a_backup_is_put_back_as_it_was_and_off_still_goes_before_on(self):
    # A restore does not go through the one-at-a-time rule: it stores what the backup holds, both on included, with
    # the store's ordinary write. A settings write stores the one turned off first, whatever order it names them in
    from openpilot.sunnypilot.sunnylink import parked_only
    self._car("rivian")
    self._store(False, False)
    written: list[str] = []
    with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turn_on")), \
         mock.patch.object(parked_only, "turn_off", side_effect=AssertionError("turn_off")), \
         mock.patch.object(lane_correction, "selection_lock", side_effect=AssertionError("locked")):
      parked_only.write_guarded({"Blendful": True, "LaneCenteringEnabled": True}, self.params, parked_only.schema_rules(), "restore", written,
                                device=lambda: (False, 0.0))
      assert written == ["Blendful", "LaneCenteringEnabled"] and self._stored() == (True, True)
      parked_only.write_guarded({"LaneCenteringEnabled": False, "Blendful": False}, self.params, parked_only.schema_rules(), "restore", written,
                                device=lambda: (False, 0.0))
      assert self._stored() == (False, False)
    for stored, request in (((False, True), {"Blendful": True, "LaneCenteringEnabled": False}),
                            ((True, False), {"LaneCenteringEnabled": True, "Blendful": False})):
      self._store(*stored)
      order = []
      real_put_bool = Params.put_bool

      def put_bool(params, key, value, block=False, order=order, real=real_put_bool):
        order.append((key, value, self._stored()))
        real(params, key, value, block)

      with mock.patch.object(Params, "put_bool", put_bool):
        self._save(**request)
      off, on = (key for key in request if not request[key]), (key for key in request if request[key])
      assert [(key, value) for key, value, _ in order] == [(next(off), False), (next(on), True)]
      assert order[1][2] == (False, False), "the off was stored, and read back, before the on was written"
      assert self._stored() == (not stored[0], not stored[1])

  def test_a_screen_and_a_remote_write_that_would_both_have_found_the_other_off(self):
    # The screen turns lane centering on while a remote write turns Blendful on, or the other way round. Each is held
    # at its write, after all it read, until the other is at its own write too. They are never there together: the
    # second reads only after the first has stored, finds the other on, and stores nothing.
    self._car("rivian")
    real_put_bool = Params.put_bool
    for on_screen, remote in (("LaneCenteringEnabled", "Blendful"), ("Blendful", "LaneCenteringEnabled")) * 3:
      self._store(False, False)
      barrier, together, results = threading.Barrier(2, timeout=0.3), [], {}

      def put_bool(params, key, value, block=False, barrier=barrier, together=together):
        if value and key in lane_correction.KEYS:
          try:
            barrier.wait()
            together.append(True)
          except threading.BrokenBarrierError:
            together.append(False)
        real_put_bool(params, key, value, block)

      def screen(key=on_screen, results=results):
        results["screen"] = bool(lane_correction.turn_on(Params(), key, lambda: True))  # what a press on the switch does

      def remote_write(key=remote, results=results):
        try:
          sunnylinkd.saveParams({key: _b64("1")})
          results["remote"] = True
        except RemoteWriteRefused as e:
          results["remote"] = False
          results["why"] = str(e)

      with mock.patch.object(Params, "put_bool", put_bool):
        threads = [threading.Thread(target=screen), threading.Thread(target=remote_write)]
        for thread in threads:
          thread.start()
        for thread in threads:
          thread.join(10)
      assert sorted((results["screen"], results["remote"])) == [False, True], results
      stored = dict(zip(("Blendful", "LaneCenteringEnabled"), self._stored(), strict=True))
      assert stored == {on_screen: results["screen"], remote: results["remote"]}
      assert together == [False], "the two were at their writes together"
      if not results["remote"]:
        assert f"{on_screen} was turned on during the request" in results["why"]


TUNING = {"LaneCenteringOffset": "0.29", "LaneCenteringE2EAuthority": "0.3", "LaneCenteringGain": "0.2", "LaneCenteringDeadband": "0.1",
          "LaneCenteringSingleLine": "1", "LaneCenteringSingleLineEdgeDist": "1.7", "LaneCenteringSingleLineLaneDist": "1.3"}


REAL_DEVICE_STATE = sunnylinkd.device_state


class TestSaveParamsLaneCenteringSettings(OpenpilotTestCase):
  """saveParams on the real store and save path: each of lane centering's own settings (everything it reads but its
  main switch) is reported saved only once it has been read back from the store, and a request that fails part
  way says so and stops there."""

  def setup_method(self):
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    self._defaults()
    # the writer's own device state: valid, just arrived, and saying no drive has started
    self.device: list = [(False, 0.0)]
    patcher = mock.patch.object(sunnylinkd, "device_state", lambda: self.device[0])
    patcher.start()
    self.addCleanup(patcher.stop)

  def _defaults(self):
    for key in TUNING:
      self.params.put(key, self.params.get_default_value(key), block=True)

  def _held(self):
    return {key: self.params.get(key) for key in TUNING}

  def _file(self, key):
    with open(self.params.get_param_path(key), "rb") as f:
      return f.read()

  def _version(self):
    return self.params.get("ParamsVersion") or 0

  def test_these_are_every_setting_lane_centering_reads_but_its_main_switch(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS, TUNING_KEYS
    assert set(TUNING) == set(TUNING_KEYS) == set(PARAM_KEYS) - {"LaneCenteringEnabled"} and len(TUNING) == 7

  def test_all_seven_are_saved_and_read_back_on_any_car(self):
    for brand in ("rivian", "toyota", None):
      with self.subTest(brand=brand):
        self._defaults()
        if brand is None:
          self.params.remove("CarParamsPersistent")
        else:
          self.params.put("CarParamsPersistent", car.CarParams.new_message(brand=brand).to_bytes(), block=True)
        version, read_back = self._version(), lane_correction.read_back_value
        looked = []

        def looking(params, key, written, wait=lane_correction.WRITER_WAIT, read_back=read_back, looked=looked):
          looked.append((key, written))
          return read_back(params, key, written, wait)

        with mock.patch.object(lane_correction, "read_back_value", looking):
          sunnylinkd.saveParams({key: _b64(value) for key, value in TUNING.items()})
        assert {key: self._file(key) for key in TUNING} == {key: value.encode() for key, value in TUNING.items()}
        assert looked == [(key, value.encode()) for key, value in TUNING.items()], "each read back as the bytes written, in the request's order"
        assert self._version() == version + 1

  def test_a_write_the_store_drops_is_not_reported_saved(self):
    real_put = Params.put
    for key, value in TUNING.items():
      with self.subTest(key=key):
        before, version = self._held(), self._version()

        def put(params, name, new, block=False, dropped=key):
          if name != dropped:
            real_put(params, name, new, block)

        with mock.patch.object(Params, "put", put), \
             self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing; not saved from {key} on"):
          sunnylinkd.saveParams({key: _b64(value)})
        assert self._held() == before and self._version() == version
        sunnylinkd.saveParams({key: _b64(value)})
        assert self._file(key) == value.encode() and self._version() == version + 1, "and one that lands is saved"

  def test_a_write_the_real_store_cannot_make_is_not_reported_saved(self):
    for key, value in TUNING.items():
      with self.subTest(key=key, way="a folder where the file goes"):
        put_folder(self.params, key)
        version = self._version()
        with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored"):
          sunnylinkd.saveParams({key: _b64(value)})
        assert os.path.isdir(self.params.get_param_path(key)) and self._version() == version
        put_file(self.params, key, b"0")
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    self._defaults()
    folder = os.path.realpath(values_folder(self.params))
    for key, value in TUNING.items():
      with self.subTest(key=key, way="values that may not be written"):
        before = self._held()
        os.chmod(folder, 0o555)
        try:
          with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing"):
            sunnylinkd.saveParams({key: _b64(value)})
        finally:
          os.chmod(folder, 0o775)
        assert self._held() == before

  def test_a_request_that_fails_part_way_says_so_and_stops_there(self):
    real_put = Params.put
    keys = list(TUNING)
    first, last = keys[0], keys[-1]
    for way in ("dropped", "raises"):
      for failing in keys[1:-1]:
        with self.subTest(way=way, failing=failing):
          self._defaults()
          before, version = self._held(), self._version()

          def put(params, name, new, block=False, failing=failing, way=way):
            if name == failing:
              if way == "raises":
                raise RuntimeError("the store could not write it")
              return
            real_put(params, name, new, block)

          with mock.patch.object(Params, "put", put), \
               self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {failing} could not be stored; saved: {first}; not saved from {failing} on"):
            sunnylinkd.saveParams({first: _b64(TUNING[first]), failing: _b64(TUNING[failing]), last: _b64(TUNING[last])})
          assert self._file(first) == TUNING[first].encode(), "what was saved before it stays saved"
          assert self._held()[failing] == before[failing]
          assert self._held()[last] == before[last], "nothing after the one that failed was written"
          assert self._version() == version + 1, "what was saved before it is announced"

  def test_a_write_that_lands_while_the_store_stays_busy_is_not_reported_either_way(self):
    real_put = Params.put
    keys = list(TUNING)
    for key in keys:
      with self.subTest(key=key):
        self._defaults()
        other = keys[0] if key != keys[0] else keys[1]
        before, version = self._held(), self._version()
        holders = []

        def put(params, name, new, block=False, busy=key, holders=holders):
          real_put(params, name, new, block)
          if name == busy:
            holders.append(hold_store(params, lane_correction.WRITER_WAIT + 0.75))

        with mock.patch.object(Params, "put", put):
          try:
            sunnylinkd.saveParams({key: _b64(TUNING[key]), other: _b64(TUNING[other])})
            refused = ""
          except RemoteWriteRefused as e:
            refused = str(e)
        for holder in holders:
          holder.join(10)
        assert self._file(key) == TUNING[key].encode(), "it landed"
        assert f"not confirmed: {key} was written and could not be read back, so it may or may not be saved" in refused, refused
        assert f"saved: nothing; nothing after {key} was written" in refused, refused
        assert "not saved" not in refused, "it is not called not saved"
        assert self._held()[other] == before[other], "the request stopped there"
        assert self._version() == version + 1, "the page is told to look again"

  def test_a_drive_that_starts_after_the_requests_own_check_is_seen_straight_before_the_write(self):
    # The request is checked whole, and each setting again before it is stored. A drive that starts after that
    # is seen by the last check, which is made straight before the write and after everything else
    real_cast = Params.python2cpp
    for way in ("the stored parked record", "the device state"):
      for key, value in TUNING.items():
        with self.subTest(way=way, key=key):
          self.params.put_bool("IsOffroad", True, block=True)
          before, version = self._held(), self._version()
          started = [False]

          def cast(params, *args, way=way, started=started):
            made = real_cast(params, *args)  # the last thing done before the check: the bytes to be written
            started[0] = True
            if way == "the stored parked record":
              params.put_bool("IsOffroad", False, block=True)
            return made

          with mock.patch.object(sunnylinkd, "device_started", lambda started=started, way=way: started[0] and way == "the device state"), \
               mock.patch.object(Params, "python2cpp", cast), \
               self.assertRaisesRegex(RemoteWriteRefused, f"the drive started during the request; saved: nothing; not saved from {key} on"):
            sunnylinkd.saveParams({key: _b64(value)})
          assert started[0] and self._held() == before and self._version() == version

  def test_refused_whole_while_driving(self):
    self.params.put_bool("IsOffroad", False, block=True)
    for key, value in TUNING.items():
      before = self._held()
      with self.assertRaisesRegex(RemoteWriteRefused, f"nothing was saved: {key} can only change while parked"):
        sunnylinkd.saveParams({key: _b64(value)})
      assert self._held() == before

  # --- review follow-up: the seven need the parked evidence a screen needs, and a value that is no number is not saved

  def test_refused_whole_without_a_device_state_of_its_own_that_says_parked_now(self):
    # A drive is starting: the device says so, and the manager has not turned the stored parked record off yet
    def fails():
      raise RuntimeError("no device state to be had")

    fresh = lane_correction.PARKED_FRESH
    for name, state in (("never received, or the last one invalid", None), ("old", (False, fresh + 0.5)), ("a drive has started", (True, 0.0)),
                        ("from a clock ahead of this one", (False, -5.0)), ("no age", (False, float("nan")))):
      for key, value in TUNING.items():
        with self.subTest(name, key=key):
          self.device[0] = state
          before, version = self._held(), self._version()
          with self.assertRaisesRegex(RemoteWriteRefused, f"nothing was saved: {key} can only change while parked, and no device state from the last 2"):
            sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), key: _b64(value)})
          assert self._held() == before and self._version() == version and self.params.get("LongitudinalPersonality") is None
    with mock.patch.object(sunnylinkd, "device_state", fails), self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved"):
      sunnylinkd.saveParams({"LaneCenteringGain": _b64("0.2")})
    assert self.params.get("LaneCenteringGain") == 0.6
    # The main switch needs the same evidence, and a mixed request is refused whole without it.
    self.device[0] = None
    with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved: LaneCenteringEnabled"):
      sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "LaneCenteringEnabled": _b64("0")})
    assert self.params.get("LongitudinalPersonality") is None and self.params.get("LaneCenteringEnabled") is None
    # as old as may be, and half that: saved
    for age in (fresh, fresh / 2):
      self.device[0] = (False, age)
      self._defaults()
      sunnylinkd.saveParams({key: _b64(value) for key, value in TUNING.items()})
      assert {key: self._file(key) for key in TUNING} == {key: value.encode() for key, value in TUNING.items()}

  def test_a_device_state_lost_during_the_request_stops_it_there(self):
    real_put = Params.put
    first, second = list(TUNING)[:2]
    for name, state in (("old", (False, lane_correction.PARKED_FRESH + 0.5)), ("a drive has started", (True, 0.0)), ("none", None)):
      with self.subTest(name):
        self._defaults()
        self.device[0] = (False, 0.0)
        before, version = self._held(), self._version()

        def put(params, key, value, block=False, state=state):
          real_put(params, key, value, block)
          if key == first:
            self.device[0] = state

        with mock.patch.object(Params, "put", put), \
             self.assertRaisesRegex(RemoteWriteRefused, "no device state from the last 2 seconds says the car is still parked; " +
                                                        f"saved: {first}; not saved from {second} on"):
          sunnylinkd.saveParams({first: _b64(TUNING[first]), second: _b64(TUNING[second])})
        assert self._file(first) == TUNING[first].encode() and self._held()[second] == before[second]
        assert self._version() == version + 1, "what was saved before it is announced"

  def test_a_device_state_lost_straight_before_the_write_is_seen(self):
    real_cast = Params.python2cpp
    for name, state in (("old", (False, lane_correction.PARKED_FRESH + 0.5)), ("a drive has started", (True, 0.0)), ("none", None)):
      for key, value in TUNING.items():
        with self.subTest(name, key=key):
          self.device[0] = (False, 0.0)
          before, version = self._held(), self._version()

          def cast(params, *args, state=state):
            made = real_cast(params, *args)  # the last thing done before the check: the bytes to be written
            self.device[0] = state
            return made

          with mock.patch.object(Params, "python2cpp", cast), \
               self.assertRaisesRegex(RemoteWriteRefused, f"says the car is still parked; saved: nothing; not saved from {key} on"):
            sunnylinkd.saveParams({key: _b64(value)})
          assert self._held() == before and self._version() == version

  def test_a_value_that_is_no_number_is_not_saved(self):
    for text in ("nan", "inf", "-inf", "NaN", "Infinity"):
      for key in TUNING:
        if key == "LaneCenteringSingleLine":
          continue
        with self.subTest(key=key, text=text):
          before, version = self._held(), self._version()
          with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing"):
            sunnylinkd.saveParams({key: _b64(text)})
          assert self._held() == before and self._version() == version

  def test_its_own_device_state_ages_on_its_own(self):
    with mock.patch.object(sunnylinkd, "_device_seen", None):
      assert REAL_DEVICE_STATE() is None
    with mock.patch.object(sunnylinkd, "_device_seen", (False, time.monotonic() - 3.0)):
      state = REAL_DEVICE_STATE()
      assert state is not None
      started, age = state
      assert started is False and 3.0 <= age < 60.0 and not lane_correction.parked_by_device(REAL_DEVICE_STATE())
    with mock.patch.object(sunnylinkd, "_device_seen", (False, time.monotonic())):
      assert lane_correction.parked_by_device(REAL_DEVICE_STATE())
    with mock.patch.object(sunnylinkd, "_device_seen", (True, time.monotonic())):
      state = REAL_DEVICE_STATE()
      assert state is not None and state[0] is True and not lane_correction.parked_by_device(REAL_DEVICE_STATE())
