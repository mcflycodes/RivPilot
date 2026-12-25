"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import base64
import gzip
import json
import os
import threading
import time
from unittest import mock

from opendbc.car.structs import car

from openpilot.cereal import custom
from openpilot.common.params import Params, UnknownKeyName
from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import RETIRED_KEY
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import hold, hold_store, is_held, leave, put_file, put_folder, \
                                                                             start_environment, store_pair, store_tuning, values_folder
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


class TestSaveParamsLaneCenteringSwitch(OpenpilotTestCase):
  """saveParams on the real store and save path. Lane centering's switch changes only while parked, on every car. It
  is turned on by lane_correction.turn_on alone, never beside what an earlier build's Blendful switch left in the
  store, and never by a request that names Blendful as on. Nothing is ever stored for Blendful: this build has no
  such setting."""

  def setup_method(self):
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)
    store_tuning(self.params)  # as every start leaves them: it is turned on only beside all seven of its own settings
    self.device: list = [(False, 0.0)]
    patcher = mock.patch.object(sunnylinkd, "device_state", lambda: self.device[0])
    patcher.start()
    self.addCleanup(patcher.stop)

  def _car(self, brand, this_drive=False):
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand=brand).to_bytes(), block=True)
    if this_drive:
      self.params.put("CarParams", car.CarParams.new_message(brand=brand).to_bytes(), block=True)

  def _store(self, left, centering):
    store_pair(self.params, left, centering)

  def _stored(self):
    return lane_correction.stored(self.params)

  def _left(self):
    """What the store holds where an earlier build kept its Blendful switch: the file's bytes, or None for no file."""
    path = self.params.get_param_path(RETIRED_KEY)
    if not os.path.lexists(path):
      return None
    with open(path, "rb") as f:
      return f.read()

  def _save(self, **values):
    sunnylinkd.saveParams({key: _b64("1" if value else "0") for key, value in values.items()})

  def _version(self):
    return self.params.get("ParamsVersion") or 0

  def test_the_store_has_no_blendful_setting(self):
    assert RETIRED_KEY.encode() not in self.params.all_keys()
    with self.assertRaises(UnknownKeyName):
      self.params.get(RETIRED_KEY)

  def test_turned_on_and_off_while_parked_on_any_car_with_any_model(self):
    runners = (None, int(custom.ModelManagerSP.Runner.stock), int(custom.ModelManagerSP.Runner.tinygrad))
    for brand in ("rivian", "toyota", "mock", None):
      for runner in runners:
        with self.subTest(brand=brand, runner=runner):
          self.params.remove("CarParamsPersistent")
          if brand is not None:
            self._car(brand)
          if runner is None:
            self.params.remove("ModelRunnerTypeCache")
          else:
            self.params.put("ModelRunnerTypeCache", runner, block=True)
          self._store(None, None)
          self._save(LaneCenteringEnabled=True)
          assert self.params.get("LaneCenteringEnabled") is True and self._stored() == (False, True)
          assert lane_correction.selection(self.params) == lane_correction.CENTERING
          self._save(LaneCenteringEnabled=False)
          assert self.params.get("LaneCenteringEnabled") is False and lane_correction.selection(self.params) == lane_correction.NONE
          assert self._left() is None

  def test_not_turned_on_beside_a_setting_of_its_own_that_is_missing_or_cannot_be_used(self):
    # review follow-up: a request turned it on beside a setting of its own that was missing, or stored as no value
    # of it, and steering selected it at once: a configuration the next start would have stored off
    from openpilot.sunnypilot.system.params_migration import settle_lane_centering
    self._car("rivian")
    key, gain = "LaneCenteringEnabled", "LaneCenteringGain"
    for contents in (None, b"5.0", b"", b"abc"):
      with self.subTest(gain=contents):
        self._store(None, False)
        put_file(self.params, gain, contents)
        version = self._version()
        with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing; not saved from {key} on"):
          self._save(**{key: True})
        assert self._stored() == (False, False) and lane_correction.selection(self.params) == lane_correction.NONE
        assert lane_correction.stored_now(self.params, lane_correction.CHOICE_KEY) is not True and self._version() == version
        # with that setting in the same request, which is written before the switch: on, and kept by the starts after it
        sunnylinkd.saveParams({key: _b64("1"), gain: _b64("0.2")})
        assert self._stored() == (False, True) and lane_correction.selection(self.params) == lane_correction.CENTERING
        with start_environment():
          assert settle_lane_centering(self.params) == lane_correction.KEPT
        self._save(**{key: False})

  def test_a_request_that_names_blendful_stores_nothing_for_it(self):
    # A page of an earlier build, still open, sends its Blendful switch. However it spells it, alone or with other
    # settings, parked or driving: nothing is stored for it, the rest is saved, and nothing is refused for it
    self._car("rivian", this_drive=True)
    for said in ("1", "0", "True", "false", "", "2"):
      for left in (None, b"1"):
        with self.subTest(said=said, left=left):
          self._store(left, False)
          self.params.remove("LongitudinalPersonality")
          version = self._version()
          sunnylinkd.saveParams({RETIRED_KEY: _b64(said)})
          assert self._version() == version, "nothing was saved, so the page is told of no change"
          sunnylinkd.saveParams({RETIRED_KEY: _b64(said), "LongitudinalPersonality": _b64("2")})
          assert self.params.get("LongitudinalPersonality") == 2 and self._version() == version + 1
          assert self._left() == left, "what an earlier build left is neither written nor removed by a request"
          assert self.params.get("LaneCenteringEnabled") is False
    # and it is not even decoded as a setting: no value of it reaches the store's own conversion
    with mock.patch.object(sunnylinkd, "decode_param_from_base64_encoded_string", side_effect=AssertionError("decoded")):
      sunnylinkd.saveParams({RETIRED_KEY: _b64("1")})
      sunnylinkd.saveParams({RETIRED_KEY: "not base64 at all"})
    # while driving too: there is nothing to refuse, since nothing is written
    self.params.put_bool("IsOffroad", False, block=True)
    self.device[0] = (True, 0.0)
    sunnylinkd.saveParams({RETIRED_KEY: _b64("1")})
    assert self._left() == b"1"

  def test_a_request_that_turns_it_on_and_names_blendful_as_on_is_refused_whole(self):
    # Such a request asks for both, and both is what never ran. Nothing of it is saved, on any car
    for brand in ("rivian", None):
      self.params.remove("CarParamsPersistent")
      if brand is not None:
        self._car(brand)
      for said in ("1", "True", "", "2", "0\n"):
        for compression in (False, True):
          with self.subTest(brand=brand, said=said, compression=compression):
            self._store(None, False)
            self.params.remove("LongitudinalPersonality")
            version = self._version()

            def sent(text, compression=compression):
              raw = gzip.compress(text.encode()) if compression else text.encode()
              return base64.b64encode(raw).decode()

            request = {"LongitudinalPersonality": sent("2"), "LaneCenteringEnabled": sent("1"), RETIRED_KEY: sent(said)}
            for names in (list(request), list(reversed(request))):
              with self.assertRaisesRegex(RemoteWriteRefused, "refused, nothing was saved: the request also turns on Blendful"):
                sunnylinkd.saveParams({key: request[key] for key in names}, compression)
              assert self._stored() == (False, False) and self.params.get("LongitudinalPersonality") is None
              assert self._version() == version and self._left() is None
    # a value for it that is no base64 at all is not off either
    with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved"):
      sunnylinkd.saveParams({"LaneCenteringEnabled": _b64("1"), RETIRED_KEY: "###"})
    assert self._stored() == (False, False)

  def test_a_request_that_turns_it_on_and_names_blendful_as_off_is_saved(self):
    # what a page of an earlier build sends to choose lane centering: this one on, that one off
    self._car("rivian")
    for said in ("0", "false", "False", "FALSE", "no"):
      with self.subTest(said=said):
        self._store(None, False)
        sunnylinkd.saveParams({RETIRED_KEY: _b64(said), "LaneCenteringEnabled": _b64("1")})
        assert self._stored() == (False, True) and self._left() is None
    # turning it off is saved whatever the request says of Blendful, which is still not stored
    for said in ("1", "0", "true", "2"):
      self._store(None, True)
      sunnylinkd.saveParams({RETIRED_KEY: _b64(said), "LaneCenteringEnabled": _b64("0")})
      assert self._stored() == (False, False) and self._left() is None

  def test_never_turned_on_beside_what_an_earlier_build_left_in_the_store(self):
    # Until a start has settled and deleted it (settle_at_start, then the store's own clearing), a leftover that is
    # not plainly off holds lane centering off, and nothing a request says turns it on beside it
    self._car("rivian")
    ways = (("on", lambda: leave(self.params, True)), ("empty", lambda: leave(self.params, b"")), ("a 2", lambda: leave(self.params, b"2")),
            ("a 0 and a line end", lambda: leave(self.params, b"0\n")), ("a folder", lambda: put_folder(self.params, RETIRED_KEY)))
    for name, spoil in ways:
      for request in ({"LaneCenteringEnabled": True}, {"LaneCenteringEnabled": True, RETIRED_KEY: False}):
        with self.subTest(left=name, request=request):
          self._store(None, False)
          self.params.remove("LongitudinalPersonality")
          spoil()
          version = self._version()
          with self.assertRaisesRegex(RemoteWriteRefused, "not saved: LaneCenteringEnabled could not be stored; saved: nothing"):
            self._save(**request)
          assert self.params.get("LaneCenteringEnabled") is False and self._version() == version
          # it is written last, so the rest of a request is saved, and said to be
          with self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled could not be stored; saved: LongitudinalPersonality; not saved from"):
            sunnylinkd.saveParams({"LaneCenteringEnabled": _b64("1"), "LongitudinalPersonality": _b64("2")})
          assert self.params.get("LaneCenteringEnabled") is False and self.params.get("LongitudinalPersonality") == 2
          assert not lane_correction.centering_selected(self.params)
      put_file(self.params, RETIRED_KEY, None)
    # one that is plainly off, or not there, is not in the way
    for left in (False, None):
      self._store(left, False)
      self._save(LaneCenteringEnabled=True)
      assert self._stored() == (False, True)
    # a store that stays busy for longer than a writer waits: the leftover is not known to be off. Another writer
    # holds it, and gives it up again, so that a write that waited for it instead would land and be seen here
    self._store(None, False)
    holder = hold_store(self.params, 1.0)
    with mock.patch.object(lane_correction, "WRITER_WAIT", 0.05), self.assertRaises(RemoteWriteRefused):
      self._save(LaneCenteringEnabled=True)
    holder.join(10)
    assert self._stored() == (False, False)

  def test_turning_it_off_is_always_saved(self):
    self._car("rivian")
    for name, left in (("nothing left", None), ("left off", False), ("left on", True), ("left as no value", b"2")):
      for stored in (True, False):
        with self.subTest(left=name, stored=stored):
          self._store(left, stored)
          self._save(LaneCenteringEnabled=False)
          assert self.params.get("LaneCenteringEnabled") is False
    # and it waits for no other writer
    self._store(True, True)
    with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.05), lane_correction.selection_lock(self.params):
      self._save(LaneCenteringEnabled=False)
    assert self.params.get("LaneCenteringEnabled") is False

  def test_the_switch_needs_fresh_valid_parked_device_state(self):
    self._car("rivian")
    fresh = lane_correction.PARKED_FRESH
    for name, state in (("none received or invalid", None), ("stale", (False, fresh + 0.5)), ("started", (True, 0.0)),
                        ("from a clock ahead of this one", (False, -5.0))):
      for stored in (True, False):
        with self.subTest(name=name, stored=stored):
          self._store(None, stored)
          self.params.remove("LongitudinalPersonality")
          self.device[0] = state
          with self.assertRaisesRegex(RemoteWriteRefused, "nothing was saved: LaneCenteringEnabled can only change while parked"):
            sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "LaneCenteringEnabled": _b64("0" if stored else "1")})
          assert self._stored() == (False, stored) and self.params.get("LongitudinalPersonality") is None

  def test_a_mixed_remote_request_rechecks_parked_before_the_switch(self):
    self._car("rivian")
    real_put, real_put_bool = Params.put, Params.put_bool
    for stored in (True, False):
      with self.subTest(stored=stored):
        self._store(None, stored)
        self.params.remove("LongitudinalPersonality")
        self.device[0] = (False, 0.0)
        order: list[str] = []

        def put_then_start(params, name, value, block=False, order=order):
          order.append(name)
          real_put(params, name, value, block)
          if name == "LongitudinalPersonality":
            self.device[0] = (True, 0.0)

        def put_bool(params, name, value, block=False, order=order):
          order.append(name)
          real_put_bool(params, name, value, block)

        request = {"LongitudinalPersonality": _b64("2"), "LaneCenteringEnabled": _b64("0" if stored else "1")}
        with mock.patch.object(Params, "put", put_then_start), mock.patch.object(Params, "put_bool", put_bool):
          if stored:
            # review finding: off stood where the request held it, behind a setting that has nothing to do with
            # lane centering. The drive started while that one was stored, and the off that was asked for while
            # parked was refused, with lane centering left on. Off is the first thing a request stores
            sunnylinkd.saveParams(request)
            assert order.index("LaneCenteringEnabled") < order.index("LongitudinalPersonality")
          else:
            # turned on, it is the last thing stored, and a drive that started before it stops the request there
            with self.assertRaisesRegex(RemoteWriteRefused, "saved: LongitudinalPersonality; not saved from LaneCenteringEnabled on"):
              sunnylinkd.saveParams(request)
            assert "LaneCenteringEnabled" not in order
        assert self.params.get("LongitudinalPersonality") == 2 and self._stored() == (False, False), "off either way"
        assert not lane_correction.centering_selected(self.params)

  def test_parked_only_on_every_car(self):
    # Unlike the camera speed settings there is no car on which the switch may change while driving: not a Rivian,
    # where lane centering runs, and not a car it never runs on, or one the device has not met
    for brand in ("rivian", "toyota", "honda", "mock", None):
      self.params.remove("CarParams")
      self.params.remove("CarParamsPersistent")
      if brand is not None:
        self._car(brand, this_drive=True)
      for stored in (True, False):
        with self.subTest(brand=brand, stored=stored):
          self.params.put_bool("IsOffroad", True, block=True)
          self._store(None, stored)
          self.params.put_bool("IsOffroad", False, block=True)
          self.device[0] = (True, 0.0)
          with mock.patch.object(sunnylinkd, "device_started", lambda: True), self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled"):
            self._save(LaneCenteringEnabled=not stored)
          assert self._stored() == (False, stored)
          # the stored parked record alone, with the device itself saying a drive has started, is not enough either
          self.params.put_bool("IsOffroad", True, block=True)
          with self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled"):
            self._save(LaneCenteringEnabled=not stored)
          assert self._stored() == (False, stored)
      self.device[0] = (False, 0.0)

  def test_turned_on_it_is_written_after_everything_else_in_the_request(self):
    # so it is never on beside settings of its own that did not land. Turned off, it is written where it stands
    self._car("rivian")
    real_put, real_put_bool = Params.put, Params.put_bool
    order: list[str] = []

    def put(params, key, value, block=False, real=real_put):
      order.append(key)
      real(params, key, value, block)

    # turned on, the record that it was chosen while parked is stored straight before it, by turn_on as well
    for value, expected in ((True, ["LongitudinalPersonality", "LaneCenteringGain", "IsMetric", lane_correction.CHOICE_KEY, "LaneCenteringEnabled"]),
                            (False, ["LaneCenteringEnabled", "LongitudinalPersonality", "LaneCenteringGain", "IsMetric"])):
      self._store(None, not value)
      del order[:]
      with mock.patch.object(Params, "put", put), mock.patch.object(Params, "put_bool", lambda *a, **k: put(*a, **k, real=real_put_bool)):
        sunnylinkd.saveParams({"LaneCenteringEnabled": _b64("1" if value else "0"), "LongitudinalPersonality": _b64("2"),
                               "LaneCenteringGain": _b64("0.2"), "IsMetric": _b64("1")})
      assert order[:len(expected)] == expected, order
      assert self.params.get("LaneCenteringEnabled") is value and self._stored() == (False, value)
    # and only turn_on stores it on, only turn_off off: a request that names neither goes near neither
    with mock.patch("openpilot.sunnypilot.sunnylink.parked_only.turn_on", side_effect=AssertionError("turn_on")), \
         mock.patch("openpilot.sunnypilot.sunnylink.parked_only.turn_off", side_effect=AssertionError("turn_off")):
      sunnylinkd.saveParams({"IsMetric": _b64("0"), "LongitudinalPersonality": _b64("1")})
    for value, used in ((True, "turn_on"), (False, "turn_off")):
      self._store(None, not value)
      with mock.patch(f"openpilot.sunnypilot.sunnylink.parked_only.{used}", return_value=lane_correction.REJECTED) as writer, \
           self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled could not be stored"):
        self._save(LaneCenteringEnabled=value)
      writer.assert_called_once()
      assert self.params.get("LaneCenteringEnabled") is not value, "nothing else stored it"

  def test_turning_it_on_takes_its_turn_and_stores_nothing_when_it_cannot(self):
    self._car("rivian")
    self._store(None, False)
    with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.05), lane_correction.selection_lock(self.params):
      with self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled could not be stored; saved: LongitudinalPersonality"):
        sunnylinkd.saveParams({"LongitudinalPersonality": _b64("2"), "LaneCenteringEnabled": _b64("1")})
    assert self._stored() == (False, False) and self.params.get("LongitudinalPersonality") == 2
    self._save(LaneCenteringEnabled=True)
    assert self._stored() == (False, True)

  def test_a_drive_that_starts_while_it_waits_its_turn_is_seen_before_the_write(self):
    self._car("rivian", this_drive=True)
    self._store(None, False)
    held = threading.Event()

    def another_writer():
      with lane_correction.selection_lock(self.params):
        held.set()
        time.sleep(0.2)
        self.params.put_bool("IsOffroad", False, block=True)  # the drive starts while the remote write is waiting

    thread = threading.Thread(target=another_writer)
    thread.start()
    assert held.wait(5)
    # it waits its turn out, however long the other one's write takes on a loaded host
    with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 20.0), self.assertRaisesRegex(RemoteWriteRefused, "drive started"):
      self._save(LaneCenteringEnabled=True)
    thread.join(30)
    assert self._stored() == (False, False)

  def test_a_write_the_store_drops_is_not_reported_saved(self):
    # The store tells its caller nothing about a write that failed. A request whose write did not land is refused,
    # says what was saved before it, and what comes after it in the request is not written
    self._car("rivian")
    real_put_bool = Params.put_bool
    key = "LaneCenteringEnabled"

    def put_bool(params, name, value, block=False):
      if name != key:
        real_put_bool(params, name, value, block)

    dropping = mock.patch.object(Params, "put_bool", put_bool)
    with self.subTest(request="on"):
      self._store(None, False)
      version = self._version()
      with dropping, self.assertRaisesRegex(RemoteWriteRefused, f"{key} could not be stored; saved: nothing; not saved from {key} on"):
        self._save(**{key: True})
      assert self._stored() == (False, False) and self._version() == version
    with self.subTest(request="off"):
      self._store(None, True)
      version = self._version()
      with dropping, self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing"):
        self._save(**{key: False})
      # Off was asked for while parked. The switch still says on and is no choice any more: the record of the
      # parked choice was taken away with the request, so nothing is selected, and it is not reported saved
      assert self.params.get(key) is True and self._stored() == (False, None) and self._version() == version
      assert lane_correction.selection(self.params) == lane_correction.NONE
    with self.subTest(request="another setting, then this one on"):
      self._store(None, False)
      version = self._version()
      with dropping, self.assertRaisesRegex(RemoteWriteRefused, f"saved: LongitudinalPersonality, IsMetric; not saved from {key} on"):
        sunnylinkd.saveParams({"LongitudinalPersonality": _b64("1"), key: _b64("1"), "IsMetric": _b64("1")})
      assert self._stored() == (False, False) and self.params.get("LongitudinalPersonality") == 1
      assert self._version() == version + 1, "what was saved before it is still announced"
      self._save(**{key: True})
      assert self.params.get(key) is True, "and one that lands is saved"

  def test_a_drive_that_starts_while_the_leftover_is_read_is_seen_before_the_write(self):
    # Turning it on reads what an earlier build left as out of the way first, under the lock, and that read may
    # wait for a write in progress. The drive starts during it: the device says so, or the manager has stored it
    self._car("rivian", this_drive=True)
    read = lane_correction.configuration
    key = "LaneCenteringEnabled"
    for how in ("the device says so", "the manager stored it", "it does not start"):
      with self.subTest(how=how):
        self.params.put_bool("IsOffroad", True, block=True)
        self._store(None, False)
        version = self._version()
        started, during = [None], []

        def reading(params, wait=0.0, read=read, during=during, started=started, how=how):
          held = read(params, wait)
          if wait > 0.0:  # the read that may wait: turn_on's own, of the leftover, the hold and its own settings
            during.append(wait)
            if how == "the device says so":
              started[0] = True
            elif how == "the manager stored it":
              params.put_bool("IsOffroad", False, block=True)
          return held

        with mock.patch.object(lane_correction, "configuration", reading), \
             mock.patch.object(sunnylinkd, "device_started", lambda started=started: started[0]):
          if how == "it does not start":
            self._save(**{key: True})
          else:
            with self.assertRaisesRegex(RemoteWriteRefused, f"drive started during the request; saved: nothing; not saved from {key} on"):
              self._save(**{key: True})
        stored_it = how == "it does not start"
        # one read before anything is asked of the store. Where the switch landed, all of it is read once more, after it
        assert during == [lane_correction.WRITER_WAIT] * (1 + stored_it)
        assert self.params.get(key) is stored_it and self._version() == version + stored_it
        assert (lane_correction.stored_now(self.params, lane_correction.CHOICE_KEY) is True) == stored_it, "nor is the record of a choice"

  def test_a_write_that_lands_while_the_store_stays_busy_is_not_reported_unsaved(self):
    # The write lands, and other writers keep the store's lock for longer than the request waits to read its value
    # back. Saying it was not saved would be false, and the page would never be told to look again
    self._car("rivian")
    real_put_bool = Params.put_bool
    holders = []
    key = "LaneCenteringEnabled"

    def then_busy(params, name, value, block=False):
      real_put_bool(params, name, value, block)
      if name == key:
        holders.append(hold_store(params, lane_correction.WRITER_WAIT + 0.75))

    for value in (True, False):
      with self.subTest(value=value):
        self._store(None, not value)
        version = self._version()
        # turned on it is written after everything else in the request, turned off before everything else in it
        saved = "LongitudinalPersonality, IsMetric" if value else "nothing"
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
        self._store(None, not value)
        version = self._version()
        with mock.patch.object(Params, "put_bool", then_busy), self.assertRaisesRegex(RemoteWriteRefused, f"not confirmed: {key} .* saved: nothing;"):
          self._save(**{key: value})
        for holder in holders:
          holder.join(10)
        assert self.params.get(key) is value and self._version() == version + 1

  def test_an_off_that_never_landed_is_not_confirmed_by_its_not_being_stored(self):
    # Lane centering was never stored, which reads as off. Turning it off writes it, and a write that does not land
    # leaves it reading as off all the same: that is not the write having been stored
    self._car("rivian")
    real_put_bool = Params.put_bool
    key = "LaneCenteringEnabled"

    def dropped(params, name, value, block=False):
      if name != key:
        real_put_bool(params, name, value, block)

    self._store(None, None)
    version = self._version()
    with mock.patch.object(Params, "put_bool", dropped), \
         self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing; not saved from {key} on"):
      self._save(**{key: False})
    assert not os.path.lexists(self.params.get_param_path(key)) and self._version() == version
    self._save(**{key: False})
    assert lane_correction.stored_now(self.params, key) is False and self._version() == version + 1

  def test_a_write_the_real_store_cannot_make_is_not_reported_saved(self):
    self._car("rivian")
    key = "LaneCenteringEnabled"
    for value in (True, False):
      with self.subTest(value=value, way="a folder where the value's file goes"):
        self._store(None, False)
        put_folder(self.params, key)
        with self.assertRaisesRegex(RemoteWriteRefused, f"{key} could not be stored"):
          self._save(**{key: value})
        assert os.path.isdir(self.params.get_param_path(key))
        put_file(self.params, key, b"0")
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    for value in (True, False):
      with self.subTest(value=value, way="values that may not be written"):
        self._store(None, not value)
        os.chmod(folder, 0o555)
        try:
          with self.assertRaisesRegex(RemoteWriteRefused, f"{key} could not be stored"):
            self._save(**{key: value})
        finally:
          os.chmod(folder, 0o775)
        assert self._stored() == (False, not value)

  def test_a_value_for_the_switch_that_is_neither_on_nor_off_is_not_stored(self):
    from openpilot.sunnypilot.sunnylink import parked_only
    self._car("rivian")
    for value in (None, 1, 0, "1", b"1", 1.0):
      with self.subTest(value=value):
        self._store(None, False)
        written: list[str] = []
        with self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled could not be stored; saved: IsMetric"):
          parked_only.write_guarded({"LaneCenteringEnabled": value, "IsMetric": True}, self.params, parked_only.schema_rules(), "test", written,
                                    device=lambda: (False, 0.0))
        assert written == ["IsMetric"] and self._stored() == (False, False)

  def test_a_screen_and_a_remote_write_turning_it_on_together(self):
    # The screen's press and a remote write both turn lane centering on. Each takes its turn under the one lock,
    # so the two are never at their writes together, and both find it stored on
    self._car("rivian")
    real_put_bool = Params.put_bool
    for _ in range(3):
      self._store(None, False)
      barrier, together, results = threading.Barrier(2, timeout=0.3), [], {}

      def put_bool(params, key, value, block=False, barrier=barrier, together=together):
        if value and key == "LaneCenteringEnabled":
          try:
            barrier.wait()
            together.append(True)
          except threading.BrokenBarrierError:
            together.append(False)
        real_put_bool(params, key, value, block)

      def screen(results=results):
        results["screen"] = bool(lane_correction.turn_on(Params(), lambda: True))  # what a press on the switch does

      def remote_write(results=results):
        try:
          sunnylinkd.saveParams({"LaneCenteringEnabled": _b64("1")})
          results["remote"] = True
        except RemoteWriteRefused as e:
          results["remote"] = str(e)

      # a loaded host: the second to come waits out the first one's held write, however long the disk takes
      with mock.patch.object(Params, "put_bool", put_bool), mock.patch.object(lane_correction, "LOCK_TIMEOUT", 20.0):
        threads = [threading.Thread(target=screen), threading.Thread(target=remote_write)]
        for thread in threads:
          thread.start()
        for thread in threads:
          thread.join(60)
      assert results == {"screen": True, "remote": True}, results
      # One of them was at its write, alone. The other read only once that one had stored, found lane centering
      # on as that parked choice, and wrote nothing (review follow-up). Without the lock both are at their writes together
      assert together == [False], "the two were at their writes together"
      assert self._stored() == (False, True)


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

  def test_a_setting_saved_after_a_start_that_could_store_nothing_turns_nothing_on(self):
    # review follow-up: the switch on beside its record, one setting of its own missing, and a start that could
    # store nothing and holds lane centering off in its environment alone. A request for that setting alone
    # completed the configuration, and the start after it kept lane centering on with nobody choosing it
    from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_lane_correction_choice as choice
    from openpilot.sunnypilot.system.params_migration import settle_lane_centering
    key, own = "LaneCenteringGain", ("LaneCenteringEnabled", lane_correction.CHOICE_KEY, lane_correction.HOLD_KEY)
    real_put_bool, real_remove = Params.put_bool, Params.remove

    def put_bool(params, name, value, block=False):
      if name not in own:
        real_put_bool(params, name, value, block)

    def remove(params, name):
      if (name.decode() if isinstance(name, bytes) else name) not in own:
        real_remove(params, name)

    with start_environment():
      for lands in (False, True):
        with self.subTest(what_keeps_it_off_lands=lands):
          store_pair(self.params, None, True)
          put_file(self.params, key, None)
          os.environ[lane_correction.HOLD_ENV] = "1"  # all that start could do
          assert not lane_correction.off_in_store(self.params) and lane_correction.selection(self.params) == lane_correction.NONE
          version = self._version()
          if lands:
            sunnylinkd.saveParams({key: _b64("0.2")})
            # stored off first, as that start would have stored it, and only then the setting
            assert self._file(key) == b"0.2" and self._version() == version + 1 and lane_correction.off_in_store(self.params)
            assert self.params.get("LaneCenteringEnabled") is False and lane_correction.stored_now(self.params, lane_correction.CHOICE_KEY) is not True
          else:
            # a store that still takes nothing that keeps it off: the setting stays missing
            with mock.patch.object(Params, "put_bool", put_bool), mock.patch.object(Params, "remove", remove), choice.no_hold_file(), \
                 self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {key} could not be stored; saved: nothing; not saved from {key} on"):
              sunnylinkd.saveParams({key: _b64("0.2")})
            assert self.params.get(key) is None and self._version() == version and not lane_correction.off_in_store(self.params)
          del os.environ[lane_correction.HOLD_ENV]  # the start after it: a new manager process
          assert settle_lane_centering(self.params) != lane_correction.KEPT
          assert lane_correction.selection(self.params) == lane_correction.NONE and self.params.get("LaneCenteringEnabled") is False
          os.environ.pop(lane_correction.HOLD_ENV, None)
    self._defaults()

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
          with self.assertRaisesRegex(RemoteWriteRefused, f"refused, nothing was saved: {key} was sent as something that is no value"):
            sunnylinkd.saveParams({key: _b64(text)})
          assert self._held() == before and self._version() == version

  # Each of the seven with values that are no value of it: text that is no plain number, and numbers outside the
  # range the setting has on every screen. Then the ends of the range, which are values of it
  NO_NUMBER = ("", " ", "abc", "0.3x", "0x1", "1_0", "0.2 ", " 0.2", "0.2\n", "1e", "--1", "٠.٢", "True", "[0.2]", '"0.2"')
  OUT_OF_RANGE = {"LaneCenteringOffset": ("-0.31", "0.5", "1e3"), "LaneCenteringE2EAuthority": ("-0.1", "1.1"), "LaneCenteringGain": ("-0.1", "1.01", "5"),
                  "LaneCenteringDeadband": ("-0.01", "0.16"), "LaneCenteringSingleLineEdgeDist": ("1.19", "1.81", "0"),
                  "LaneCenteringSingleLineLaneDist": ("1.19", "1.81", "-1.5")}
  ENDS = {"LaneCenteringOffset": ("-0.3", "0.3", "0.30000000000000004", "3e-1"), "LaneCenteringE2EAuthority": ("0", "1", "1.0", ".5"),
          "LaneCenteringGain": ("0.0", "1.0"), "LaneCenteringDeadband": ("0", "0.15", "0.15000000000000002"),
          "LaneCenteringSingleLineEdgeDist": ("1.2", "1.8", "+1.5"), "LaneCenteringSingleLineLaneDist": ("1.2", "1.8")}

  def test_a_value_that_is_no_value_of_the_setting_refuses_the_whole_request(self):
    # judged as the bytes that were sent, before anything is made of them: nothing of the request is saved, not
    # the settings named before it, not those after it, and not lane centering's switch
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_RANGES
    assert set(self.OUT_OF_RANGE) == set(self.ENDS) == set(TUNING_RANGES) == set(TUNING) - {"LaneCenteringSingleLine"}
    cases = [(key, text) for key in TUNING_RANGES for text in (*self.NO_NUMBER, *self.OUT_OF_RANGE[key])]
    cases += [("LaneCenteringSingleLine", text) for text in ("", "2", "on", "off", "t", "f", "y", "1 ", " 1", "1\n", "0.0", "1.0", "None", "é")]
    self.params.put("LongitudinalPersonality", 1, block=True)
    for key, text in cases:
      for compression in (False, True):
        with self.subTest(key=key, text=text, compression=compression):
          before, version = self._held(), self._version()
          raw = gzip.compress(text.encode()) if compression else text.encode()
          request = {"LongitudinalPersonality": _b64("2"), key: base64.b64encode(raw).decode(), "IsMetric": _b64("1"),
                     "LaneCenteringEnabled": base64.b64encode(gzip.compress(b"1") if compression else b"1").decode()}
          if compression:
            request["LongitudinalPersonality"] = base64.b64encode(gzip.compress(b"2")).decode()
            request["IsMetric"] = base64.b64encode(gzip.compress(b"1")).decode()
          for names in (list(request), list(reversed(request))):
            with self.assertRaisesRegex(RemoteWriteRefused, f"refused, nothing was saved: {key} was sent as something that is no value"):
              sunnylinkd.saveParams({name: request[name] for name in names}, compression)
            assert self._held() == before and self._version() == version
            assert self.params.get("LongitudinalPersonality") == 1 and not self.params.get_bool("LaneCenteringEnabled")
    # text that is not base64 from end to end, and a value that is not text at all
    for sent in ("###", "MC4y!", "MC4y\nMC4y", "MC4", 0.2, 1, True, None, b"MC4y", ["MC4y"]):
      for key in ("LaneCenteringGain", "LaneCenteringSingleLine"):
        with self.subTest(key=key, sent=sent):
          before, version = self._held(), self._version()
          with self.assertRaisesRegex(RemoteWriteRefused, f"refused, nothing was saved: {key} was sent as something that is no value"):
            sunnylinkd.saveParams({"IsMetric": _b64("1"), key: sent})  # type: ignore[dict-item]
          assert self._held() == before and self._version() == version
    # the ends of each range, and every spelling of a switch, are values and are saved as what they say
    for key, texts in self.ENDS.items():
      for text in texts:
        with self.subTest(key=key, text=text):
          sunnylinkd.saveParams({key: _b64(text)})
          _, low, high = TUNING_RANGES[key]
          assert isinstance(self.params.get(key), float) and low - 1e-6 <= self.params.get(key) <= high + 1e-6
          assert abs(self.params.get(key) - float(text)) < 1e-12
    for text, value in (("1", True), ("0", False), ("true", True), ("False", False), ("TRUE", True), ("no", False), ("Yes", True)):
      sunnylinkd.saveParams({"LaneCenteringSingleLine": _b64(text)})
      assert self.params.get("LaneCenteringSingleLine") is value

  def test_a_request_that_names_a_setting_twice_in_any_case_is_refused_whole(self):
    # The store has one setting for a name whatever its case, so a request that holds two values for it does not
    # say which it means. Nothing of it is saved. That goes for every setting, and for the Blendful switch of an
    # earlier build, which a request could otherwise name as off in one spelling and on in another
    self.params.put("LongitudinalPersonality", 1, block=True)
    store_pair(self.params, None, False)
    for request, twice in (({"LaneCenteringGain": _b64("0.2"), "lanecenteringgain": _b64("0.9")}, "lanecenteringgain"),
                           ({"LaneCenteringEnabled": _b64("0"), "LANECENTERINGENABLED": _b64("1")}, "LANECENTERINGENABLED"),
                           ({"lanecenteringenabled": _b64("1"), "LaneCenteringEnabled": _b64("0")}, "LaneCenteringEnabled"),
                           ({"LaneCenteringEnabled": _b64("1"), RETIRED_KEY: _b64("0"), RETIRED_KEY.lower(): _b64("1")}, RETIRED_KEY.lower()),
                           ({"LaneCenteringEnabled": _b64("1"), RETIRED_KEY.upper(): _b64("1"), RETIRED_KEY: _b64("0")}, RETIRED_KEY),
                           ({"IsMetric": _b64("1"), "ismetric": _b64("0"), "LongitudinalPersonality": _b64("2")}, "ismetric"),
                           ({"LaneCenteringSingleLine": _b64("1"), "LaneCenteringsingleline": _b64("1")}, "LaneCenteringsingleline")):
      for names in (list(request), list(reversed(request))):
        with self.subTest(names=names):
          before, version = self._held(), self._version()
          # of the two spellings, the one that comes second in the request is the one the refusal names
          second = [name for name in names if [other.lower() for other in names].count(name.lower()) == 2][1]
          assert second == twice or names != list(request)
          with self.assertRaisesRegex(RemoteWriteRefused, f"refused, nothing was saved: the request names a setting more than once: {second}$"):
            sunnylinkd.saveParams({name: request[name] for name in names})
          assert self._held() == before and self._version() == version and self.params.get("LongitudinalPersonality") == 1
          assert lane_correction.stored(self.params) == (False, False)
    # one name in a case of its own is still one setting, and the Blendful switch is known in any case: on in any
    # spelling beside turning lane centering on, the request is refused whole
    for name in (RETIRED_KEY.lower(), RETIRED_KEY.upper(), RETIRED_KEY):
      with self.subTest(name=name):
        with self.assertRaisesRegex(RemoteWriteRefused, "refused, nothing was saved: the request also turns on Blendful"):
          sunnylinkd.saveParams({"LaneCenteringEnabled": _b64("1"), name: _b64("1"), "LongitudinalPersonality": _b64("2")})
        assert lane_correction.stored(self.params) == (False, False) and self.params.get("LongitudinalPersonality") == 1
        sunnylinkd.saveParams({name: _b64("1"), "LongitudinalPersonality": _b64("2")})
        assert self.params.get("LongitudinalPersonality") == 2, "named alone it is nothing to save, and nothing to refuse"
        assert not os.path.lexists(self.params.get_param_path(name)), "and nothing is stored for it, in any case"
        self.params.put("LongitudinalPersonality", 1, block=True)

  # --- review follow-up: a name the text of a request holds twice in the very same spelling

  @staticmethod
  def _held_as(*pairs: tuple[str, str]) -> str:
    """The text of one object that holds those names and values in that order, a name as often as it is given.
    Nothing here is ever a dict, which could not hold one name twice."""
    return "{" + ", ".join(f'"{name}": "{value}"' for name, value in pairs) + "}"

  @staticmethod
  def _text(settings: str, method: str = '"method": "saveParams"', more: str = "") -> str:
    """A request as it arrives: text. `settings` is the text of the object of settings to save."""
    return '{"jsonrpc": "2.0", "id": 9, ' + method + ', "params": {"params_to_update": ' + settings + more + "}}"

  def test_a_name_the_request_text_holds_twice_is_refused_where_the_text_is_read(self):
    # Decoded to a dict, an object keeps the last value of a name it holds twice and nothing shows there were
    # two: saveParams, which is handed that dict, cannot see it. So off then on in the same spelling turned lane
    # centering on, and a Blendful named on and then off did not keep it from being turned on. It is seen where
    # the text is decoded, and nothing of such a request is saved
    on, off, held = _b64("1"), _b64("0"), self._held_as
    switch, gain = "LaneCenteringEnabled", "LaneCenteringGain"
    self.params.put("LongitudinalPersonality", 1, block=True)
    self.params.put_bool("IsMetric", False, block=True)
    store_pair(self.params, None, False)
    saved = held(("LongitudinalPersonality", _b64("2")))
    turned_on = held((switch, on))
    asked = '"params": {"params_to_update": ' + turned_on + "}"
    cases = {
      "the switch, off then on": (held((switch, off), (switch, on)), {}, switch),
      "the switch, on then off": (held((switch, on), (switch, off)), {}, switch),
      "the switch, on twice": (held((switch, on), ("IsMetric", on), (switch, on)), {}, switch),
      "Blendful, on then off": (held((RETIRED_KEY, on), (switch, on), (RETIRED_KEY, off)), {}, RETIRED_KEY),
      "Blendful, off then on": (held((RETIRED_KEY, off), (switch, on), (RETIRED_KEY, on)), {}, RETIRED_KEY),
      "one of its settings": (held((gain, _b64("0.2")), (gain, _b64("0.9"))), {}, gain),
      "another setting": (held(("IsMetric", off), ("LongitudinalPersonality", _b64("2")), ("IsMetric", on)), {}, "IsMetric"),
      "a setting in another case": (held((switch, off), (switch.upper(), on)), {}, switch.upper()),
      "the settings themselves": (turned_on, {"more": ', "params_to_update": ' + saved}, "params_to_update"),
      "the settings, the other way round": (saved, {"more": ', "params_to_update": ' + turned_on}, "params_to_update"),
      "the settings in another case": (saved, {"more": ', "Params_To_Update": ' + turned_on}, "Params_To_Update"),
      "how they are packed": (saved, {"more": ', "compression": true, "compression": false'}, "compression"),
      "the method": (saved, {"method": '"method": "getParams", "method": "saveParams"'}, "method"),
      "the method in another case": (saved, {"method": '"Method": "getParams", "method": "saveParams"'}, "method"),
      "what is asked of it": (saved, {"method": asked + ', "method": "saveParams"'}, "params"),
      "what is asked of it in another case": (saved, {"method": asked.replace("params", "PARAMS", 1) + ', "method": "saveParams"'}, "params"),
    }
    for name, (settings, rest, twice) in cases.items():
      for raw in (str, str.encode):
        with self.subTest(case=name, raw=raw.__name__):
          text = self._text(settings, **rest)
          before, version, pair = self._held(), self._version(), lane_correction.stored(self.params)
          response = json.loads(rpc.handle(raw(text)))
          assert response == {"jsonrpc": "2.0", "id": 9, "error": {
            "code": rpc.INVALID_REQUEST, "message": f"refused, nothing was saved: the request names more than once: {twice}"}}
          assert self._held() == before and self._version() == version and lane_correction.stored(self.params) == pair == (False, False)
          assert self.params.get("LongitudinalPersonality") == 1 and self.params.get("IsMetric") is False
          assert self.params.get(lane_correction.CHOICE_KEY) is None and not os.path.lexists(self.params.get_param_path(RETIRED_KEY))
    # what the last value alone would have done, which is all a dict holds of the first two of them
    for name in ("the switch, off then on", "Blendful, on then off"):
      as_dict = json.loads(self._text(cases[name][0]))
      assert as_dict["params"]["params_to_update"][switch] == on
      assert as_dict["params"]["params_to_update"].get(RETIRED_KEY) in (None, off), "and nothing in it says Blendful is on"
      response = json.loads(rpc.handle(as_dict))
      assert "error" not in response and lane_correction.centering_selected(self.params), "a dict holds nothing to refuse"
      assert lane_correction.turn_off(self.params, lambda: True)
    # each name once: saved as ever, text or dict
    for settings in (held((switch, on), (RETIRED_KEY, off), ("LongitudinalPersonality", _b64("2"))), turned_on):
      assert json.loads(rpc.handle(self._text(settings))) == {"jsonrpc": "2.0", "id": 9, "result": None}
      assert lane_correction.centering_selected(self.params)
      assert lane_correction.turn_off(self.params, lambda: True)
    assert self.params.get("LongitudinalPersonality") == 2
    # one name in two different objects of the request is named once in each
    text = self._text(held(("LongitudinalPersonality", _b64("0"))), more=', "compression": false').replace('"id": 9', '"id": {"id": 9}')
    assert json.loads(rpc.handle(text)) == {"jsonrpc": "2.0", "id": {"id": 9}, "result": None} and self.params.get("LongitudinalPersonality") == 0

  def test_the_worker_that_takes_requests_off_the_connection_refuses_it_too(self):
    # The whole way a request takes from the socket: its text is put on the queue as it arrived, and the worker
    # decodes it and calls the method. Nothing in between holds it as text again
    from openpilot.system.athena import athenad
    on, off = _b64("1"), _b64("0")
    store_pair(self.params, None, False)
    end_event = threading.Event()
    with mock.patch.object(athenad, "recv_queue", type(athenad.recv_queue)()), mock.patch.object(athenad, "send_queue", type(athenad.send_queue)()), \
         mock.patch.object(athenad, "log_recv_queue", type(athenad.log_recv_queue)()):
      worker = threading.Thread(target=athenad.jsonrpc_handler, args=(end_event,), daemon=True)
      worker.start()
      try:
        version = self._version()
        athenad.recv_queue.put_nowait(self._text(self._held_as(("LaneCenteringEnabled", off), ("LaneCenteringEnabled", on))))
        _, _, response = athenad.send_queue.get(timeout=10)
        assert json.loads(response)["error"] == {"code": rpc.INVALID_REQUEST,
                                                 "message": "refused, nothing was saved: the request names more than once: LaneCenteringEnabled"}
        assert lane_correction.stored(self.params) == (False, False) and self._version() == version
        athenad.recv_queue.put_nowait(self._text(self._held_as(("LaneCenteringEnabled", on))))
        _, _, response = athenad.send_queue.get(timeout=10)
        assert json.loads(response) == {"jsonrpc": "2.0", "id": 9, "result": None} and lane_correction.centering_selected(self.params)
        # an answer that names something twice is still an answer, passed on as it arrived
        answer = '{"jsonrpc": "2.0", "id": 0, "result": {"success": 0, "success": 1}}'
        athenad.recv_queue.put_nowait(answer)
        assert athenad.log_recv_queue.get(timeout=10) == answer
      finally:
        end_event.set()
        athenad.recv_queue.put_nowait(json.dumps({"result": None, "id": 0, "jsonrpc": "2.0"}))  # wakes it from its wait
        worker.join(10)
      assert not worker.is_alive()

  def test_nothing_else_about_a_message_changes(self):
    # What a text decodes to is what it always decoded to, and only saveParams refuses a call for naming
    # something twice: every other method is called with the last value, as before
    assert rpc.dispatcher.named_once == {"saveParams"} and "saveParams" in rpc.dispatcher
    texts = ('{"jsonrpc": "2.0", "id": 1, "method": "m", "params": {"a": 1, "a": 2, "b": {"c": [1, {"d": 1, "D": 2}], "c": 3}}}',
             '{"jsonrpc": "2.0", "id": 1, "method": "m", "params": [{"a": 1}, {"a": 2}]}',
             '{"id": 1, "result": {"a": {"x": 1}, "b": {"x": 2}, "X": 3}}', '{"a": 1, "A": 2, "a": 3}', '{}', '{"method": "m"}',
             '{"jsonrpc": "2.0", "id": 1, "method": "m", "params": {"a": NaN, "b": 1e400}}')
    twice = (("D", "c", "a"), (), (), ("A", "a"), (), (), ())  # in the order the objects of a text end
    for text, names in zip(texts, twice, strict=True):
      for raw in (text, text.encode()):
        message = rpc.loads(raw)
        assert repr(dict(message)) == repr(json.loads(text)) and isinstance(message, dict)
        assert message.named_twice == names, text
        assert rpc.is_call(message) == ("method" in json.loads(text)) and rpc.is_response(message) == rpc.is_response(json.loads(text))
    for not_a_message in ("[]", "1", '"a"', "null", "{", ""):
      with self.assertRaises(ValueError):
        rpc.loads(not_a_message)
      assert json.loads(rpc.handle(not_a_message))["error"]["code"] == rpc.PARSE_ERROR
    assert rpc.Message().named_twice == () and rpc.Message({"a": 1}) == {"a": 1}
    # another set of methods: one that refuses, one that does not
    methods = rpc.Dispatcher()
    assert methods.named_once == set()
    calls = []

    @methods.add_method(a=rpc.integer(0, 9), b=rpc.dict_of(rpc.regex("[a-z]"), rpc.integer(0, 9)))
    def lenient(a: int, b: dict | None = None):
      calls.append(("lenient", a, b))
      return a

    @methods.add_method(a=rpc.integer(0, 9), b=rpc.dict_of(rpc.regex("[a-z]"), rpc.integer(0, 9)))
    def strict(a: int, b: dict | None = None):
      calls.append(("strict", a, b))
      return a

    methods.refuse_named_twice("strict")
    assert methods.named_once == {"strict"} and rpc.dispatcher.named_once == {"saveParams"}, "each set of methods has its own"

    def call(method: str, params: str) -> dict:
      return json.loads(rpc.handle('{"jsonrpc": "2.0", "id": 3, "method": "' + method + '", "params": ' + params + "}", methods))

    for params in ('{"a": 1, "a": 2}', '{"a": 2, "b": {"x": 1, "x": 2}}', '{"b": {"x": 1}, "a": 0, "a": 2}'):
      del calls[:]
      assert call("lenient", params) == {"jsonrpc": "2.0", "id": 3, "result": 2} and calls[0][:2] == ("lenient", 2)
    for params, names in (('{"a": 1, "a": 2}', "a"), ('{"a": 2, "b": {"x": 1, "x": 2}}', "x"), ('{"a": 2, "b": {"x": 1, "y": 2, "x": 3, "y": 4}}', "x, y")):
      del calls[:]
      refused = call("strict", params)
      assert refused["error"] == {"code": rpc.INVALID_REQUEST, "message": f"refused, nothing was saved: the request names more than once: {names}"}
      assert calls == [] and refused["id"] == 3
    assert call("strict", '{"a": 2, "b": {"x": 1}}') == {"jsonrpc": "2.0", "id": 3, "result": 2} and calls == [("strict", 2, {"x": 1})]
    assert call("strict", "[4]")["result"] == 4 and call("strict", '{"a": "1"}')["error"]["code"] == rpc.INVALID_PARAMS
    # a method that is not there is not there, whatever the call names twice, and a dict is called as it is
    assert call("missing", '{"a": 1, "a": 2}')["error"]["code"] == rpc.METHOD_NOT_FOUND
    assert json.loads(rpc.handle({"jsonrpc": "2.0", "id": 3, "method": "strict", "params": {"a": 5}}, methods))["result"] == 5
    assert json.loads(rpc.handle({"id": 3, "method": "strict", "params": {"a": 5}}, {"strict": lambda a: a + 1}))["result"] == 6
    assert json.loads(rpc.handle('{"id": 3, "method": "strict", "params": {"a": 5, "a": 6}}', {"strict": lambda a: a + 1}))["result"] == 7

  def test_a_malformed_switch_is_neither_on_nor_off(self):
    # Text for lane centering's switch that is no spelling of on or of off. The general decoding takes every such
    # text for off. Here nothing is made of it: the request is refused whole, and the switch stays what it was
    for stored in (False, True):
      for text in ("", " ", "2", "-1", "on", "off", "t", "f", "y", "truee", "1 ", " 1", "1\n", "\n0", "0.0", "1.0", "None", "null", "é", "１", "yes!", "0;1"):
        with self.subTest(stored=stored, text=text):
          store_pair(self.params, None, stored)
          self.params.put("LongitudinalPersonality", 1, block=True)
          version = self._version()
          for request in ({"LaneCenteringEnabled": _b64(text)}, {"LongitudinalPersonality": _b64("2"), "LaneCenteringEnabled": _b64(text)},
                          {"LaneCenteringEnabled": _b64(text), "LongitudinalPersonality": _b64("2")}):
            with self.assertRaisesRegex(RemoteWriteRefused, "refused, nothing was saved: LaneCenteringEnabled was sent as something that is no value"):
              sunnylinkd.saveParams(request)
            assert lane_correction.stored(self.params) == (False, stored) and self.params.get("LongitudinalPersonality") == 1
            assert self._version() == version
    # The switch under a name in another case is no setting of the store, which goes by the exact name: nothing is
    # stored for it, on or off, and the rest of the request is saved
    for name in ("lanecenteringenabled", "LANECENTERINGENABLED", "Lanecenteringenabled"):
      for stored in (False, True):
        with self.subTest(name=name, stored=stored):
          store_pair(self.params, None, stored)
          sunnylinkd.saveParams({name: _b64("0" if stored else "1"), "LongitudinalPersonality": _b64("2")})
          assert lane_correction.stored(self.params) == (False, stored) and self.params.get("LongitudinalPersonality") == 2
          assert not os.path.lexists(self.params.get_param_path(name))
          self.params.put("LongitudinalPersonality", 1, block=True)
    # every spelling of on and of off is taken as that, in any case
    for text, value in (("1", True), ("0", False), ("true", True), ("false", False), ("True", True), ("FALSE", False), ("yes", True), ("No", False)):
      with self.subTest(text=text):
        store_pair(self.params, None, not value)
        sunnylinkd.saveParams({"LaneCenteringEnabled": _b64(text)})
        assert lane_correction.stored(self.params) == (False, value)

  def test_the_record_of_the_parked_choice_and_the_hold_are_never_written_by_a_request(self):
    # Neither is a setting anybody sends. A request that names one, in the store's own spelling or another case,
    # changes nothing of it: lane centering is not made a choice by a request, and a hold is not lifted by one
    from openpilot.sunnypilot.sunnylink import parked_only
    record, hold_key = lane_correction.CHOICE_KEY, lane_correction.HOLD_KEY
    assert {record, hold_key} == set(parked_only.DEVICE_KEPT_KEYS) and {record, hold_key} <= set(sunnylinkd.BLOCKED_PARAMS)
    store_pair(self.params, None, True, chosen=False)  # stored on with no record: what a default left
    assert lane_correction.stored(self.params) == (False, None)
    for name in (record, record.lower(), record.upper()):
      for said in ("1", "true", "0"):
        with self.subTest(name=name, said=said):
          sunnylinkd.saveParams({name: _b64(said), "IsMetric": _b64("1")})
          assert not os.path.lexists(self.params.get_param_path(record)) and lane_correction.stored(self.params) == (False, None)
          assert lane_correction.selection(self.params) == lane_correction.NONE
    hold(self.params, True)
    store_pair(self.params, None, True)
    for name in (hold_key, hold_key.lower()):
      for said in ("0", "false", ""):
        with self.subTest(name=name, said=said):
          sunnylinkd.saveParams({name: _b64(said), "IsMetric": _b64("0")})
          assert is_held(self.params) and lane_correction.selection(self.params) == lane_correction.NONE
    # and with a hold in the store a request does not turn it on: only a start lifts the hold
    store_pair(self.params, None, False)
    with self.assertRaisesRegex(RemoteWriteRefused, "LaneCenteringEnabled could not be stored"):
      sunnylinkd.saveParams({"LaneCenteringEnabled": _b64("1")})
    assert lane_correction.stored(self.params) == (False, False)
    # the general writer drops them as well, whoever calls it
    hold(self.params, None)
    written: list[str] = []
    parked_only.write_guarded({record: True, hold_key: False, "IsMetric": True}, self.params, parked_only.schema_rules(), "test", written,
                              device=lambda: (False, 0.0))
    assert written == ["IsMetric"] and not os.path.lexists(self.params.get_param_path(record))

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
