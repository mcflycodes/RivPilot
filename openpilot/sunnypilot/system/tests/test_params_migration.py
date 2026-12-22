"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

import json
from pathlib import Path
from unittest.mock import patch

from openpilot.common.params import Params, ParamKeyFlag
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.system.params_migration import TORQUE_CONTROL_TUNE_MIGRATION_VERSION, _migrate_model_bundle_slots, \
  _migrate_torque_control_tune, migrate_rivpilot, run_migration


class TestModelBundleSlotMigration(OpenpilotTestCase):
  """Pre-split, a chestnut user's big-model selection lived in the single ActiveBundle.
  The migration seeds both slots; per-source validation later drops whichever does not
  match its own manifest."""

  def test_seeds_chestnut_slot_from_active_bundle(self):
    params = Params()
    bundle = {"ref": "big", "minimumSelectorVersion": 18}
    params.put("ModelManager_ActiveBundle", bundle, block=True)
    _migrate_model_bundle_slots(params)
    assert params.get("ModelManager_ActiveBundleChestnut") == bundle
    assert params.get("ModelManager_ActiveBundle") == bundle

  def test_noop_when_chestnut_slot_already_set(self):
    params = Params()
    params.put("ModelManager_ActiveBundle", {"ref": "small"}, block=True)
    params.put("ModelManager_ActiveBundleChestnut", {"ref": "big"}, block=True)
    _migrate_model_bundle_slots(params)
    assert params.get("ModelManager_ActiveBundleChestnut") == {"ref": "big"}

  def test_noop_when_no_selection(self):
    params = Params()
    _migrate_model_bundle_slots(params)
    assert params.get("ModelManager_ActiveBundleChestnut") is None


class TestTorqueControlTuneMigration(OpenpilotTestCase):
  def test_clears_seeded_v0(self):
    params = Params()
    params.put("TorqueControlTune", 0.0, block=True)
    _migrate_torque_control_tune(params)
    assert params.get("TorqueControlTune") is None
    assert params.get("TorqueControlTuneMigrated") == TORQUE_CONTROL_TUNE_MIGRATION_VERSION

  def test_keeps_v0_with_enforce_torque(self):
    params = Params()
    params.put_bool("EnforceTorqueControl", True, block=True)
    params.put("TorqueControlTune", 0.0, block=True)
    _migrate_torque_control_tune(params)
    assert params.get("TorqueControlTune") == 0.0
    assert params.get("TorqueControlTuneMigrated") == TORQUE_CONTROL_TUNE_MIGRATION_VERSION

  def test_keeps_v1(self):
    params = Params()
    params.put("TorqueControlTune", 1.0, block=True)
    _migrate_torque_control_tune(params)
    assert params.get("TorqueControlTune") == 1.0

  def test_v0_chosen_after_migration_stays(self):
    params = Params()
    _migrate_torque_control_tune(params)
    params.put("TorqueControlTune", 0.0, block=True)
    _migrate_torque_control_tune(params)
    assert params.get("TorqueControlTune") == 0.0


class TestRivPilotMigration(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    self.active = Path(self.params.get_param_path())
    self.backup = self.active.with_suffix(".rivpilot-v1.json")
    self.params.put("CarPlatformBundle", {"brand": "rivian"}, block=True)

  def seed(self, **values):
    for key, value in values.items():
      (self.active / key).write_bytes(str(value).encode())

  def boot(self):
    migrate_rivpilot(self.params)
    for flag in (ParamKeyFlag.CLEAR_ON_MANAGER_START, ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION,
                 ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION, ParamKeyFlag.CLEAR_ON_IGNITION_ON):
      self.params.clear_all(flag)
    run_migration(self.params)

  def test_owner_and_second_boot(self):
    from openpilot.selfdrive.controls.lib.rivian_speed import camera_mode, camera_offset
    self.seed(SpeedLimitMode=3, SpeedLimitOffsetType=2, SpeedLimitValueOffset=12, RivPilotPersonalitySpeedOffset=0,
              SunnylinkEnabled=1, RivianEnhancedMads=1, RivianForceTorqueSteerReq=1, Mads=0,
              SPStopDistance=50, SPFollowingTimeOffset=-10, SPStopDistancePersonality=1,
              LaneCenteringEnabled=1, SmartCruiseControlMap=1, SmartCruiseControlVision=1, SpeedLimitPolicy=3)
    self.boot()
    assert camera_mode(self.params) == 3 and camera_offset(self.params) == 12
    assert self.params.get_bool("SunnylinkEnabled") and not self.params.get_bool("Mads")
    assert not self.params.get_bool("SmartCruiseControlMap") and not self.params.get_bool("SmartCruiseControlVision")
    assert self.params.get("SpeedLimitPolicy") == 0
    assert self.backup.stat().st_mode & 0o777 == 0o600
    saved = self.backup.read_bytes()
    assert self.params.get("SPStopDistance") == 50
    assert self.params.get("RivPilotFollowStandard", return_default=True) == -5
    for key in ("RivianEnhancedMads", "RivianForceTorqueSteerReq", "SPFollowingTimeOffset", "SPStopDistancePersonality"):
      assert not (self.active / key).exists()
      assert key in json.loads(saved)
    # lane centering is a setting here again: an earlier build's choice is archived and carried over
    assert "LaneCenteringEnabled" in json.loads(saved)
    assert self.params.get_bool("LaneCenteringEnabled")
    assert "CarPlatformBundle" not in json.loads(saved)
    self.seed(SpeedLimitMode=0)
    state = {f.name: f.read_bytes() for f in self.active.iterdir()}
    self.boot()
    assert state == {f.name: f.read_bytes() for f in self.active.iterdir()}
    assert self.backup.read_bytes() == saved

  def test_lane_centering_choice_is_kept(self):
    # The default is on. An earlier build's "off" is the owner's choice: it is archived, survives the migration
    # and the cleanup of unknown keys, and survives a second boot. So do the tuning values next to it.
    assert self.params.get_default_value("LaneCenteringEnabled") is True
    self.seed(LaneCenteringEnabled=0, LaneCenteringGain=0.4, LaneCenteringSingleLine=1, SpeedLimitMode=1)
    for _ in range(2):
      self.boot()
      assert (self.active / "LaneCenteringEnabled").read_bytes() == b"0"
      assert self.params.get("LaneCenteringEnabled") is False
      assert not self.params.get_bool("LaneCenteringEnabled")
      assert self.params.get("LaneCenteringGain") == 0.4
      assert self.params.get_bool("LaneCenteringSingleLine")
    assert json.loads(self.backup.read_bytes())["LaneCenteringEnabled"] == b"0".hex()

  def test_lane_centering_erased_by_an_earlier_build_is_not_brought_back(self):
    # A truck that already ran a 1.0 build without lane centering: that build archived the settings, migrated,
    # and its cleanup of unknown keys deleted the live values. The archive still has them. Nothing puts them
    # back, with the migration marker in place or removed by a rollback: the default, on, is what runs.
    archive = {"LaneCenteringEnabled": b"0".hex(), "LaneCenteringGain": b"0.4".hex(), "SpeedLimitMode": b"1".hex()}
    for marker in (True, False):
      self.backup.write_text(json.dumps(archive))
      self.seed(SpeedLimitMode=1)
      if marker:
        self.params.put_bool("RivPilotSettingsMigrated", True, block=True)
      else:
        self.params.remove("RivPilotSettingsMigrated")
      for _ in range(2):
        self.boot()
        assert not (self.active / "LaneCenteringEnabled").exists()
        assert self.params.get("LaneCenteringEnabled") is None
        assert self.params.get("LaneCenteringEnabled", return_default=True) is True
        assert self.params.get("LaneCenteringGain", return_default=True) == 0.6
      assert json.loads(self.backup.read_bytes()) == archive

  def test_lane_centering_without_a_choice_is_the_default(self):
    self.seed(SpeedLimitMode=1)
    self.boot()
    assert self.params.get("LaneCenteringEnabled") is None
    assert self.params.get("LaneCenteringEnabled", return_default=True) is True

  def test_defaults(self):
    self.boot()
    assert self.params.get("SpeedLimitMode") == 1
    assert self.params.get("SpeedLimitValueOffset") == 0
    assert self.params.get("SunnylinkEnabled", return_default=True) is False

  def test_corrupt(self):
    self.seed(SpeedLimitMode="broken", SpeedLimitOffsetType=1, SpeedLimitValueOffset=27, RivPilotPersonalitySpeedOffset=1,
              SunnylinkEnabled=9, MadsSteeringMode=-1, LongitudinalPersonality=55, ModelManager_ActiveBundle='{"minimumSelectorVersion":21}')
    self.boot()
    for key in ("SpeedLimitMode", "SpeedLimitValueOffset", "SunnylinkEnabled", "MadsSteeringMode", "LongitudinalPersonality"):
      assert self.params.get(key) == self.params.get_default_value(key)
    assert not self.params.get_bool("RivPilotPersonalitySpeedOffset")
    assert self.params.get("ModelManager_ActiveBundle") is None

  def test_interrupted(self):
    # Stop before each conversion and the completion marker. An unsupported positive fixed
    # offset must never be reinterpreted as a percentage after a partial rewrite.
    for index in range(10):
      self.params.clear_all()
      self.backup.unlink(missing_ok=True)
      self.params.put("CarPlatformBundle", {"brand": "rivian"}, block=True)
      self.seed(SpeedLimitMode=2, SpeedLimitOffsetType=1, SpeedLimitValueOffset=18, RivPilotPersonalitySpeedOffset=1)
      writes = iter(range(10))
      put = self.params.put

      def interrupt(key, value, block, writes=writes, index=index, put=put):
        if next(writes) == index:
          raise InterruptedError
        put(key, value, block=block)

      with patch.object(self.params, "put", interrupt), patch.object(self.params, "put_bool", interrupt), self.assertRaises(InterruptedError):
        migrate_rivpilot(self.params)
      from openpilot.selfdrive.controls.lib.rivian_speed import camera_offset
      assert camera_offset(self.params) == 0
      saved = self.backup.read_bytes()
      self.boot()
      assert self.backup.read_bytes() == saved
      assert self.params.get("SpeedLimitMode") == 1
      assert self.params.get("SpeedLimitValueOffset") == 0
      assert not self.params.get_bool("RivPilotPersonalitySpeedOffset")

  def test_snapshot_failure(self):
    self.seed(SpeedLimitMode=2)
    with patch("os.link", side_effect=InterruptedError), self.assertRaises(InterruptedError):
      self.boot()
    assert not self.backup.exists() and self.params.get("SpeedLimitMode") == 2
    self.boot()
    assert self.params.get("SpeedLimitMode") == 1

  def test_build11_angle_memory_after_manager_init(self):
    from opendbc.car.rivian.tests.harness_sim import Truck
    from openpilot.selfdrive.car.rivian_ext import check_angle_memory
    from openpilot.system.manager import manager

    self.params.remove("CarPlatformBundle")
    self.seed(RivianEnhancedMads=1)
    previous = Truck(angle=True, check_safety=False).CP.to_bytes()
    self.params.put("CarParamsPersistent", previous, block=True)
    with (patch.object(manager, "save_bootlog"), patch.object(manager, "register", return_value="test"),
          patch.object(manager, "PC", False)):
      manager.manager_init()
    assert self.params.get_bool("RivPilotSettingsMigrated")
    assert b"RivianEnhancedMads" in self.backup.read_bytes() and not (self.active / "RivianEnhancedMads").exists()
    assert self.params.get("CarParamsPersistent") == previous

    key = "RivianAngleHarnessMemory"
    missing = Truck(angle=False, check_safety=False).CP
    check_angle_memory(missing, self.params)
    remembered = self.params.get(key)
    assert missing.dashcamOnly and remembered
    assert key.encode() not in self.params.all_keys(ParamKeyFlag.BACKUP)
    for replacement in (missing.to_bytes(), None):
      if replacement is None:
        self.params.remove("CarParamsPersistent")
      else:
        self.params.put("CarParamsPersistent", replacement, block=True)
      self.boot()
      assert self.params.get(key) == remembered
      retry = Truck(angle=False, check_safety=False).CP
      check_angle_memory(retry, self.params)
      assert retry.dashcamOnly

  def test_harnesses_and_restored_settings(self):
    from opendbc.car.rivian.tests.harness_sim import Truck
    from opendbc.safety import ALTERNATIVE_EXPERIENCE as AE
    from openpilot.sunnypilot.mads.helpers import set_alternative_experience, set_car_specific_params
    from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
    from openpilot.selfdrive.controls.lib.rivian_speed import camera_offset
    for angle, kit in ((False, False), (True, False), (True, True)):
      self.params.clear_all()
      self.backup.unlink(missing_ok=True)
      truck = Truck(angle=angle, long_kit=kit, alpha_long=kit)
      cp, sp = truck.CP, truck.CP_SP
      self.params.put("CarParamsPersistent", cp.to_bytes(), block=True)
      self.seed(Mads=1, MadsMainCruiseAllowed=0, MadsUnifiedEngagementMode=0, MadsSteeringMode=1,
                SpeedLimitOffsetType=2, RivPilotPersonalitySpeedOffset=1)
      self.boot()
      assert self.backup.exists()
      assert camera_offset(self.params) is None
      set_car_specific_params(cp, sp, self.params)
      set_alternative_experience(cp, sp, self.params)
      assert self.params.get("MadsSteeringMode") == (1 if angle else 2)
      assert self.params.get_bool("MadsUnifiedEngagementMode") != angle
      if angle:
        assert self.params.get("MadsMainCruiseAllowed") is False
      assert bool(cp.alternativeExperience & AE.MADS_PAUSE_LATERAL_ON_BRAKE) == angle
      assert bool(cp.alternativeExperience & AE.MADS_DISENGAGE_LATERAL_ON_BRAKE) != angle
      self.seed(SpeedLimitPolicy=1, SmartCruiseControlMap=1, SmartCruiseControlVision=1)
      self.boot()
      planner = LongitudinalPlannerSP(cp, sp, None)
      assert all(not hasattr(planner, name) for name in ("resolver", "scc", "sla"))

  @patch("openpilot.selfdrive.modeld.helpers.chestnut_present", new=lambda: False)
  def test_partial_model(self):
    import hashlib
    self.params.put("ModelManager_ActiveBundle", {
      "minimumSelectorVersion": 21, "runner": "tinygrad",
      "models": [{"artifact": {"fileName": "test.pkl", "downloadUri": {"sha256": hashlib.sha256(b"complete").hexdigest()}}}],
    }, block=True)
    model = self.active.parent / "test.pkl"
    model.write_bytes(b"complete")
    with patch("openpilot.sunnypilot.models.helpers.Paths.model_root", return_value=str(self.active.parent)):
      self.boot()
      assert self.params.get("ModelManager_ActiveBundle") is not None
      model.write_bytes(b"comp")
      self.boot()
    assert self.params.get("ModelManager_ActiveBundle") is None
    # No chestnut hardware: leave the inactive slot for its own catalog validation.
    assert self.params.get("ModelManager_ActiveBundleChestnut") is not None

  def test_other_brand(self):
    self.params.put("CarPlatformBundle", {"brand": "toyota"}, block=True)
    self.seed(SpeedLimitMode=2, SpeedLimitPolicy=3, SmartCruiseControlVision=1)
    state = {f.name: f.read_bytes() for f in self.active.iterdir()}
    migrate_rivpilot(self.params)
    assert not self.backup.exists()
    assert state == {f.name: f.read_bytes() for f in self.active.iterdir()}

  def test_missing_fingerprint(self):
    self.params.remove("CarPlatformBundle")
    self.seed(RivianEnhancedMads=0, SpeedLimitMode=2)
    self.boot()
    saved = self.backup.read_bytes()
    assert not self.params.get_bool("RivPilotSettingsMigrated")
    self.params.put("CarPlatformBundle", {"brand": "rivian"}, block=True)
    self.boot()
    assert self.params.get("SpeedLimitMode") == 1 and self.backup.read_bytes() == saved

  @patch.dict("os.environ", RAYLIB_BACKEND="headless")
  def test_settings_before_fingerprint(self):
    from unittest.mock import MagicMock
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import mads_settings
    from openpilot.selfdrive.ui.sunnypilot import rivian_camera
    self.seed(MadsUnifiedEngagementMode=0, MadsSteeringMode=1, MadsMainCruiseAllowed=0,
              SpeedLimitMode=2, SpeedLimitOffsetType=2, SpeedLimitValueOffset=9)
    self.boot()
    with patch.object(mads_settings, "ui_state", CP=None, params=self.params), patch.object(rivian_camera, "ui_state", params=self.params):
      layout = MagicMock()
      layout._mads_limited_settings = mads_settings.MadsSettingsLayout._mads_limited_settings
      layout._settings_brand = mads_settings.MadsSettingsLayout._settings_brand
      mads_settings.MadsSettingsLayout._update_toggles(layout)
      assert self.params.get("MadsSteeringMode") == 1
      assert self.params.get("MadsUnifiedEngagementMode") is False
      assert self.params.get("MadsMainCruiseAllowed") is False
      assert rivian_camera.label(False) == "information"
      assert rivian_camera.label(True) == "9%"

  def test_bad_archive(self):
    for data in (b"{", b"", b"[]", b'{"Mads":"zz"}', b'{"Mads":1}', b"\xff"):
      with self.subTest(data=data):
        self.params.remove("RivPilotSettingsMigrated")
        self.seed(SpeedLimitMode=2)
        self.backup.write_bytes(data)
        self.boot()
        assert self.backup.with_suffix(".json.corrupt").read_bytes() == data
        assert self.params.get("SpeedLimitMode") == 1

  def test_manager_survives_disk_error(self):
    from openpilot.system.manager import manager
    with (patch.object(manager, "save_bootlog"), patch.object(manager, "register", return_value="test"),
          patch.object(manager, "migrate_rivpilot", side_effect=PermissionError), patch.object(manager.cloudlog, "exception") as log):
      manager.manager_init()
      log.assert_called()

  def test_slot_exception_removes_selection(self):
    self.params.put("ModelManager_ActiveBundle", {"runner": "tinygrad"}, block=True)
    with patch("openpilot.sunnypilot.models.helpers.get_selected_bundle", side_effect=RuntimeError):
      self.boot()
    assert self.params.get("ModelManager_ActiveBundle") is None

  def test_archive_read_error(self):
    from openpilot.sunnypilot.system.params_migration import _read_snapshot
    self.backup.write_bytes(b"{}")
    with patch.object(Path, "read_bytes", side_effect=PermissionError), self.assertRaises(PermissionError):
      _read_snapshot(self.backup)
    assert self.backup.read_bytes() == b"{}"

  def test_model_validation_error(self):
    with patch("openpilot.sunnypilot.system.params_migration._validate_rivian_models", side_effect=OSError):
      self.boot()

  def test_readback_failure(self):
    self.seed(SpeedLimitMode=2)
    with patch.object(self.params, "put"):
      migrate_rivpilot(self.params)
    assert not self.params.get_bool("RivPilotSettingsMigrated")
    self.boot()
    assert self.params.get("SpeedLimitMode") == 1

  def test_rollback_then_update(self):
    self.seed(SpeedLimitMode=3, SpeedLimitOffsetType=2, SpeedLimitValueOffset=15)
    self.boot()
    saved = self.backup.read_bytes()
    self.params.remove("RivPilotSettingsMigrated")
    self.seed(SpeedLimitMode=0, SpeedLimitValueOffset=-5)
    self.boot()
    assert self.params.get("SpeedLimitMode") == 0
    assert self.params.get("SpeedLimitValueOffset") == -5
    assert self.backup.read_bytes() == saved

  def test_deferred_owner_edits(self):
    self.params.remove("CarPlatformBundle")
    self.seed(RivianEnhancedMads=1, SpeedLimitMode=3, SpeedLimitValueOffset=18, SpeedLimitOffsetType=2)
    self.boot()
    self.params.put("CarPlatformBundle", {"brand": "rivian"}, block=True)
    self.params.remove("SpeedLimitValueOffset")
    self.seed(SpeedLimitMode=2)
    self.boot()
    assert self.params.get("SpeedLimitMode") == 1
    assert self.params.get("SpeedLimitValueOffset") == 0

  def test_whitespace(self):
    self.seed(SpeedLimitMode=" 0\n", SpeedLimitOffsetType=" 2", SpeedLimitValueOffset="-5 ", Mads="0\n")
    self.boot()
    assert self.params.get("SpeedLimitMode") == 0
    assert self.params.get("SpeedLimitValueOffset") == -5
    assert not self.params.get_bool("Mads")
    assert (self.active / "Mads").read_bytes() == b"0"

  def test_state_and_stale_temp(self):
    state = self.backup.with_suffix(".state")
    tmp = self.backup.with_suffix(".tmp")
    tmp.write_bytes(b"partial")
    self.params.remove("CarPlatformBundle")
    self.seed(RivianEnhancedMads=1, SpeedLimitMode=3)
    self.boot()
    assert not tmp.exists()
    assert json.loads(state.read_bytes())["status"] == "deferred"
    self.params.put("CarPlatformBundle", {"brand": "rivian"}, block=True)
    self.seed(SpeedLimitMode=0)
    with patch.object(self.params, "put", side_effect=InterruptedError), self.assertRaises(InterruptedError):
      migrate_rivpilot(self.params)
    pending = json.loads(state.read_bytes())
    assert pending["status"] == "in progress"
    assert pending["values"]["SpeedLimitMode"] == b"0".hex()
    assert pending["values"]["RivianEnhancedMads"] == b"1".hex()
    assert state.stat().st_mode & 0o777 == 0o600
    self.boot()
    assert json.loads(state.read_bytes()) == {"status": "complete"}

  def test_bootlog_filters_unknown(self):
    from openpilot.system.manager import helpers
    self.seed(RivianEnhancedMads=1, SpeedLimitMode=2)
    with patch.object(helpers.threading, "Thread") as thread:
      helpers.save_bootlog()
      root = Path(thread.call_args.kwargs["args"][0])
      assert (root / self.active.name / "SpeedLimitMode").read_bytes() == b"2"
      assert not (root / self.active.name / "RivianEnhancedMads").exists()
      with patch.object(helpers.subprocess, "call"):
        thread.call_args.kwargs["target"](str(root))
