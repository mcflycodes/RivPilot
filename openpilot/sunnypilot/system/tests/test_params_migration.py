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


# Lane centering's eight settings as a start leaves them where none is stored: the manager stores each one's declared
# default, written as the store writes that type. The switch among them is off. Held here byte for byte: a stored
# default is from then on a stored value like any other.
LANE_DEFAULTS = {
  "LaneCenteringEnabled": b"0", "LaneCenteringGain": b"0.6", "LaneCenteringDeadband": b"0.02", "LaneCenteringOffset": b"0.0",
  "LaneCenteringE2EAuthority": b"1.0", "LaneCenteringSingleLine": b"0", "LaneCenteringSingleLineEdgeDist": b"1.5",
  "LaneCenteringSingleLineLaneDist": b"1.5",
}
# The eight as somebody set them, each one different from its default, and the switch on
LANE_CHOSEN = {
  "LaneCenteringEnabled": b"1", "LaneCenteringGain": b"0.45", "LaneCenteringDeadband": b"0.05", "LaneCenteringOffset": b"-0.1",
  "LaneCenteringE2EAuthority": b"0.5", "LaneCenteringSingleLine": b"1", "LaneCenteringSingleLineEdgeDist": b"1.7",
  "LaneCenteringSingleLineLaneDist": b"1.3",
}
# What a finished migration leaves in the state file beside the archive
MIGRATION_COMPLETE = json.dumps({"status": "complete"}).encode()


class TestRivPilotMigration(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    self.active = Path(self.params.get_param_path())
    self.backup = self.active.with_suffix(".rivpilot-v1.json")
    self.state = self.active.with_suffix(".rivpilot-v1.state")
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

  def start(self):
    """A whole start, as the device makes one: manager_init itself, in its own order. boot() above stops short of
    it. After the migration and the cleanup the manager stores the declared default of every setting that holds
    no value, so on a device a setting is missing only until the next start. The lane centering tests go by this:
    what they are about is what a start leaves stored, and what that selects."""
    from openpilot.system.manager import manager
    with (patch.object(manager, "save_bootlog"), patch.object(manager, "register", return_value="test"),
          patch.object(manager, "PC", False)):
      manager.manager_init()

  def lane(self):
    return {key: (self.active / key).read_bytes() for key in LANE_DEFAULTS if (self.active / key).is_file()}

  def files(self):
    return {f.name: f.read_bytes() for f in self.active.iterdir() if f.is_file()}

  def choose(self, values):
    """Those of the eight stored through the store, each as its own type, as a screen or a remote write stores them."""
    for key, held in values.items():
      default = self.params.get_default_value(key)
      self.params.put(key, held == b"1" if isinstance(default, bool) else float(held), block=True)
    assert {key: held for key, held in self.lane().items() if key in values} == values

  def earlier_build(self, marker=True):
    """What a start of a build without lane centering leaves of the eight: nothing. Imitated, not run: such a
    build declares none of them, and its cleanup of stored values it does not declare deletes all eight files.
    Everything else stays as it is. `marker` False is the same with the migration marker gone as well, as a
    rollback can leave it."""
    for key in LANE_DEFAULTS:
      (self.active / key).unlink(missing_ok=True)
    if not marker:
      self.params.remove("RivPilotSettingsMigrated")

  def selects(self):
    """The pair the two steering processes read, and what it selects."""
    from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
    pair = lane_correction.stored(self.params)
    return pair, lane_correction.selected(*pair)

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
    # lane centering is a setting here again: what an earlier build that had it stored is archived and stays stored
    assert "LaneCenteringEnabled" in json.loads(saved)
    assert self.params.get_bool("LaneCenteringEnabled")
    assert "CarPlatformBundle" not in json.loads(saved)
    self.seed(SpeedLimitMode=0)
    state = {f.name: f.read_bytes() for f in self.active.iterdir()}
    self.boot()
    assert state == {f.name: f.read_bytes() for f in self.active.iterdir()}
    assert self.backup.read_bytes() == saved

  # ***** lane centering: what a start leaves stored, and what that selects *****
  # The switch is off wherever it is not stored on, and nothing but a writer that asks that the truck is parked
  # stores it on. A start stores off where it finds no value. What is stored when a start begins is kept, on or
  # off: this build cannot tell a value somebody chose from one an earlier build stored as its own default. The
  # archive may hold the settings too, and is never used to put one back. See docs/RIVIAN_LANE_CENTERING.md.

  def test_lane_centering_is_off_where_nothing_is_stored(self):
    # Nothing stored and nothing archived: the eight defaults, the switch off among them, and nothing selected.
    # The same before the truck is known, when the migration puts itself off and writes no archive at all.
    assert self.params.get_default_value("LaneCenteringEnabled") is False
    for known in (True, False):
      with self.subTest(known=known):
        self.params.clear_all()
        self.backup.unlink(missing_ok=True)
        self.state.unlink(missing_ok=True)
        if known:
          self.params.put("CarPlatformBundle", {"brand": "rivian"}, block=True)
        # before the first start: not stored, read as off by the store and by the steering processes alike
        assert self.lane() == {} and self.params.get("LaneCenteringEnabled") is None
        assert self.params.get("LaneCenteringEnabled", return_default=True) is False and not self.params.get_bool("LaneCenteringEnabled")
        assert self.selects() == ((False, False), "none")
        for _ in range(2):
          self.start()
          assert self.lane() == LANE_DEFAULTS
          assert self.params.get("LaneCenteringEnabled") is False
          assert self.selects() == ((False, False), "none")
        assert self.params.get_bool("RivPilotSettingsMigrated") is known
        if known:
          assert not any(key.startswith("LaneCentering") for key in json.loads(self.backup.read_bytes()))
        else:
          assert not self.backup.exists() and not self.state.exists()

  def test_lane_centering_stored_values_are_kept(self):
    # Updated straight from a build that had the setting, or started again on this one. What is stored stays, the
    # switch on or off and all seven values beside it, through the migration, the cleanup of unknown keys, the
    # storing of defaults and further starts, with the migration marker in place or gone. A value that was not
    # stored gets its default, and the archive records what the first start found.
    for enabled in (b"1", b"0"):
      for marker in (True, False):
        with self.subTest(enabled=enabled, marker=marker):
          self.params.clear_all()
          self.backup.unlink(missing_ok=True)
          self.state.unlink(missing_ok=True)
          self.params.put("CarPlatformBundle", {"brand": "rivian"}, block=True)
          kept = LANE_CHOSEN | {"LaneCenteringEnabled": enabled}
          self.seed(SpeedLimitMode=1, **{key: held.decode() for key, held in kept.items() if key != "LaneCenteringOffset"})
          kept["LaneCenteringOffset"] = LANE_DEFAULTS["LaneCenteringOffset"]
          for _ in range(3):
            self.start()
            assert self.lane() == kept
            assert self.params.get("LaneCenteringEnabled") is (enabled == b"1")
            assert self.selects() == ((False, enabled == b"1"), "centering" if enabled == b"1" else "none")
            if not marker:
              self.params.remove("RivPilotSettingsMigrated")
          archive = json.loads(self.backup.read_bytes())
          assert archive["LaneCenteringEnabled"] == enabled.hex() and archive["LaneCenteringGain"] == b"0.45".hex()
          assert "LaneCenteringOffset" not in archive

  def test_lane_centering_deleted_by_an_earlier_build_comes_back_off(self):
    # Going back to a build without lane centering and forward again. That build deletes all eight stored values
    # (earlier_build), so the next start here finds none. It stores the defaults, and the switch among them is
    # off: whatever was chosen before, on or off, whatever the first archive holds for the switch, and with the
    # migration marker in place or removed on the way back or on the way forward. Nothing is selected, a second
    # start changes nothing at all, and the archive and the migration's record are left byte for byte. The seven
    # values beside the switch are back at their defaults too: they are not put back either.
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS
    assert set(PARAM_KEYS) == set(LANE_DEFAULTS) == set(LANE_CHOSEN)
    # every archived switch with either choice, marker kept throughout or gone throughout, and each mixed way of
    # losing the marker with the archive that says on
    cases = [(archived, chosen, marker, marker) for archived in (None, b"0", b"1") for chosen in (b"1", b"0") for marker in (True, False)]
    cases += [(b"1", chosen, back, not back) for chosen in (b"1", b"0") for back in (True, False)]
    for archived, chosen, back, forward in cases:
      with self.subTest(archived=archived, chosen=chosen, back=back, forward=forward):
        self.params.clear_all()
        self.backup.unlink(missing_ok=True)
        self.state.unlink(missing_ok=True)
        self.params.put("CarPlatformBundle", {"brand": "rivian"}, block=True)
        self.seed(SpeedLimitMode=1, SPStopDistance=50)
        if archived is not None:
          self.seed(LaneCenteringEnabled=archived.decode())
        self.start()
        saved = self.backup.read_bytes()
        assert json.loads(saved).get("LaneCenteringEnabled") == (None if archived is None else archived.hex())
        self.choose(LANE_CHOSEN | {"LaneCenteringEnabled": chosen})
        assert self.selects()[1] == ("centering" if chosen == b"1" else "none")

        self.earlier_build(marker=back)
        assert self.lane() == {}
        if not forward:
          self.params.remove("RivPilotSettingsMigrated")
        assert self.selects() == ((False, False), "none"), "off before the start has stored anything"
        self.start()
        assert self.lane() == LANE_DEFAULTS and self.lane()["LaneCenteringEnabled"] == b"0"
        assert self.selects() == ((False, False), "none")
        assert self.params.get_bool("RivPilotSettingsMigrated")
        first = self.files()
        self.start()
        assert self.files() == first
        assert self.backup.read_bytes() == saved and self.state.read_bytes() == MIGRATION_COMPLETE
        assert self.params.get("SPStopDistance") == 50

  def test_lane_centering_is_turned_on_again_only_by_storing_it(self):
    # After coming back off it stays off through any number of starts, and a value stored afterwards, on or
    # off, is kept like any other. Storing it is what the screens and a remote write do, parked.
    self.seed(SpeedLimitMode=1, LaneCenteringEnabled=1)
    self.start()
    self.earlier_build()
    for _ in range(3):
      self.start()
      assert self.lane() == LANE_DEFAULTS and self.selects() == ((False, False), "none")
    for chosen in (b"1", b"0", b"1"):
      self.choose({"LaneCenteringEnabled": chosen})
      for _ in range(2):
        self.start()
        assert self.lane() == LANE_DEFAULTS | {"LaneCenteringEnabled": chosen}
        assert self.selects()[1] == ("centering" if chosen == b"1" else "none")

  def test_lane_centering_archive_never_turns_it_on(self):
    # Whatever the archive holds for the switch, on included, none of it is written: with the migration finished,
    # with its marker gone, and with a migration an earlier build left unfinished holding the value too.
    for held in (b"1", b"0", b""):
      unfinished = [json.dumps({"status": status, "values": {"LaneCenteringEnabled": held.hex()}}).encode() for status in ("in progress", "deferred")]
      for marker, state in ((True, MIGRATION_COMPLETE), (False, MIGRATION_COMPLETE), *((False, state) for state in unfinished)):
        with self.subTest(held=held, marker=marker, state=state):
          self.backup.write_text(json.dumps({"LaneCenteringEnabled": held.hex(), "SpeedLimitMode": b"1".hex()}))
          self.state.write_bytes(state)
          self.seed(SpeedLimitMode=1)
          self.earlier_build()
          self.params.put_bool("RivPilotSettingsMigrated", marker, block=True)
          if not marker:
            self.params.remove("RivPilotSettingsMigrated")
          saved = self.backup.read_bytes()
          for _ in range(2):
            self.start()
            assert self.lane() == LANE_DEFAULTS
            assert self.selects() == ((False, False), "none")
          assert self.backup.read_bytes() == saved
          assert self.state.read_bytes() == MIGRATION_COMPLETE

  def test_lane_centering_that_cannot_be_read_as_on_is_not_on_after_a_start(self):
    # Missing, empty as a write cut short leaves it, or a link that leads nowhere: the start stores off. Anything
    # else that is not a regular file holding exactly on or off is left as it is, and is not known: nothing is
    # selected, neither lane centering nor, beside it, Blendful. In no case does a start leave lane centering
    # selected, and the seven values beside it are not touched.
    self.seed(SpeedLimitMode=1)
    self.start()
    self.choose(LANE_CHOSEN)
    switch = self.active / "LaneCenteringEnabled"
    elsewhere = self.active.parent / "elsewhere"
    elsewhere.write_bytes(b"1")
    kinds = [("missing", lambda: None, b"0"), ("empty", lambda: switch.write_bytes(b""), b"0"),
             ("a link to nothing", lambda: switch.symlink_to(self.active / "nowhere"), b"0"),
             *((held, lambda held=held: switch.write_bytes(held), held) for held in (b"2", b"1\n", b"11", b"true", b"01")),
             ("a folder", switch.mkdir, None), ("a link to a file that holds on", lambda: switch.symlink_to(elsewhere), None)]
    for blendful in (False, True):
      self.params.put_bool("Blendful", blendful, block=True)
      for kind, make, left in kinds:
        with self.subTest(blendful=blendful, kind=kind):
          if switch.is_dir() and not switch.is_symlink():
            switch.rmdir()
          switch.unlink(missing_ok=True)
          make()
          for _ in range(2):
            self.start()
            pair, selected = self.selects()
            assert pair == (blendful, False if left == b"0" else None)
            assert selected == ("blendful" if blendful and left == b"0" else "none")
            if left is None:  # still what it was: the start stored nothing over it
              assert switch.is_symlink() or switch.is_dir()
              assert {key: held for key, held in self.lane().items() if key != "LaneCenteringEnabled"} == \
                     {key: held for key, held in LANE_CHOSEN.items() if key != "LaneCenteringEnabled"}
            else:
              assert not switch.is_symlink() and self.lane() == LANE_CHOSEN | {"LaneCenteringEnabled": left}
              assert not self.params.get_bool("LaneCenteringEnabled") and self.params.get("LaneCenteringEnabled") is False
          assert self.params.get_bool("Blendful") is blendful
    assert elsewhere.read_bytes() == b"1"

  def test_blendful_beside_lane_centering_deleted_by_an_earlier_build(self):
    # Blendful is a setting the earlier build has too, so its stored value survives the trip. Stored off: nothing
    # runs afterwards. Stored on: Blendful runs afterwards, as stored, whether lane centering was on beside it
    # before (both on, when neither ran) or off. Lane centering is not turned on in either case, and Blendful's
    # stored value is not changed.
    for blendful in (False, True):
      for chosen in (b"1", b"0"):
        with self.subTest(blendful=blendful, chosen=chosen):
          self.seed(SpeedLimitMode=1)
          self.start()
          self.choose({"LaneCenteringEnabled": chosen})
          self.params.put_bool("Blendful", blendful, block=True)
          before = {(False, b"1"): "centering", (True, b"0"): "blendful"}.get((blendful, chosen), "none")
          assert self.selects() == ((blendful, chosen == b"1"), before)
          self.earlier_build()
          for _ in range(2):
            self.start()
            assert self.lane()["LaneCenteringEnabled"] == b"0"
            assert (self.active / "Blendful").read_bytes() == (b"1" if blendful else b"0")
            assert self.selects() == ((blendful, False), "blendful" if blendful else "none")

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
