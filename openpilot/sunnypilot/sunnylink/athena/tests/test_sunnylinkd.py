"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import base64
import json
from unittest import mock

from openpilot.common.params import Params
from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
from openpilot.sunnypilot.sunnylink.parked_only import DeviceRuleInputs, RemoteWriteRefused
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.athena import rpc


class TestSunnylinkdMethods(OpenpilotTestCase):
  def setup_method(self):
    self.saved_params = []

    self.original_save = sunnylinkd.save_param_from_base64_encoded_string

    def mock_save_param(key, value, compression=False):
      self.saved_params.append((key, value, compression))

    sunnylinkd.save_param_from_base64_encoded_string = mock_save_param  # ty: ignore[invalid-assignment]

  def teardown_method(self):
    sunnylinkd.save_param_from_base64_encoded_string = self.original_save  # ty: ignore[invalid-assignment]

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
