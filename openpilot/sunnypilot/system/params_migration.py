"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import json
import os
from pathlib import Path

from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.selfdrive.car.sync_sunnylink_params import CAR_LIST_JSON_OUT

ONROAD_BRIGHTNESS_MIGRATION_VERSION: str = "1.0"
ONROAD_BRIGHTNESS_TIMER_MIGRATION_VERSION: str = "1.0"
TORQUE_CONTROL_TUNE_MIGRATION_VERSION: str = "1.0"

# index → seconds mapping for OnroadScreenOffTimer (SSoT)
ONROAD_BRIGHTNESS_TIMER_VALUES = {0: 3, 1: 5, 2: 7, 3: 10, 4: 15, 5: 30, **{i: (i - 5) * 60 for i in range(6, 16)}}
VALID_TIMER_VALUES = set(ONROAD_BRIGHTNESS_TIMER_VALUES.values())


def _resolve_brand(_params) -> str:
  bundle = _params.get("CarPlatformBundle")
  if isinstance(bundle, dict) and bundle.get("brand"):
    return str(bundle["brand"])

  # Auto-fingerprinted cars have no bundle, fall back to the last known CarParams.
  CP_bytes = _params.get("CarParamsPersistent")
  if CP_bytes is None:
    return ""

  # Never raises: callers rely on "" to mean "brand unknown, skip the migration".
  try:
    from openpilot.cereal import messaging  # lazy: avoids heavy import at module level
    from opendbc.car.structs import car
    return str(messaging.log_from_bytes(CP_bytes, car.CarParams).brand)
  except Exception as e:
    cloudlog.exception(f"params_migration: failed to resolve brand from CarParamsPersistent: {e}")
    return ""


def _migrate_car_platform_bundle(_params):
  bundle = _params.get("CarPlatformBundle")
  if not isinstance(bundle, dict):
    return

  old_platform = bundle.get("platform")
  if not isinstance(old_platform, str) or not old_platform:
    return

  from opendbc.car.fingerprints import MIGRATION  # lazy: avoids heavy import at module level
  if old_platform not in MIGRATION:
    return

  new_platform = str(MIGRATION[old_platform])

  with open(CAR_LIST_JSON_OUT) as f:
    car_list = json.load(f)

  candidates = [(k, v) for k, v in car_list.items() if v.get("platform") == new_platform]
  if candidates:
    old_model = bundle.get("model")
    key, data = next(((k, v) for k, v in candidates if v.get("model") == old_model), candidates[0])
    bundle = {**data, "name": key}
  else:
    bundle["platform"] = new_platform

  _params.put("CarPlatformBundle", bundle, block=True)
  cloudlog.info(f"params_migration: CarPlatformBundle migrated {old_platform!r} -> {new_platform!r}")


def _migrate_tesla_mads_screen_button(_params):
  # TeslaMadsScreenButton defaults to Off for fresh installs, but the screen button was previously always
  # active on Teslas with a vehicle bus. Seed existing Tesla installs with 3-finger to preserve that.
  try:
    if _params.get("TeslaMadsScreenButton") is not None:
      return

    if _resolve_brand(_params) != "tesla":
      return

    from opendbc.sunnypilot.car.tesla.values import MadsScreenButtonType  # lazy: avoids heavy import at module level
    _params.put("TeslaMadsScreenButton", MadsScreenButtonType.THREE_FINGER, block=True)
    cloudlog.info("params_migration: seeded TeslaMadsScreenButton with 3-finger to preserve existing behavior")
  except Exception as e:
    cloudlog.exception(f"Error migrating TeslaMadsScreenButton: {e}")


def _migrate_model_bundle_slots(_params):
  # Pre-split, a chestnut user's big-model selection lived in the single
  # ActiveBundle. Seed both slots; validation drops whichever does not match
  # its own manifest.
  try:
    if _params.get("ModelManager_ActiveBundleChestnut") is not None:
      return
    if (chestnut_bundle := _params.get("ModelManager_ActiveBundleUSBGPU")) is not None:
      _params.put("ModelManager_ActiveBundleChestnut", chestnut_bundle, block=True)
      cloudlog.info("params_migration: seeded ModelManager_ActiveBundleChestnut from ModelManager_ActiveBundleUSBGPU")
      return
    if (bundle := _params.get("ModelManager_ActiveBundle")) is None:
      return
    _params.put("ModelManager_ActiveBundleChestnut", bundle, block=True)
    cloudlog.info("params_migration: seeded ModelManager_ActiveBundleChestnut from ModelManager_ActiveBundle")
  except Exception as e:
    cloudlog.exception(f"Error migrating model bundle slots: {e}")


def _migrate_torque_control_tune(_params):
  # 0.0 was seeded as the default on every device. Only EnforceTorqueControl users could pick a version, so their 0.0 may be a choice
  if _params.get("TorqueControlTuneMigrated") == TORQUE_CONTROL_TUNE_MIGRATION_VERSION:
    return
  try:
    if _params.get("TorqueControlTune") == 0.0 and not _params.get_bool("EnforceTorqueControl"):
      _params.remove("TorqueControlTune")
      cloudlog.info("params_migration: TorqueControlTune 0.0 cleared, default is now v1")
    _params.put("TorqueControlTuneMigrated", TORQUE_CONTROL_TUNE_MIGRATION_VERSION, block=True)
  except Exception as e:
    cloudlog.exception(f"Error migrating TorqueControlTune: {e}")


def run_migration(_params):
  # migrate OnroadScreenOffBrightness
  if _params.get("OnroadScreenOffBrightnessMigrated") != ONROAD_BRIGHTNESS_MIGRATION_VERSION:
    try:
      val = _params.get("OnroadScreenOffBrightness", return_default=True)
      if val >= 2:  # old: 5%, new: Screen Off
        new_val = val + 1
        _params.put("OnroadScreenOffBrightness", new_val, block=True)
        log_str = f"Successfully migrated OnroadScreenOffBrightness from {val} to {new_val}."
      else:
        log_str = "Migration not required for OnroadScreenOffBrightness."

      _params.put("OnroadScreenOffBrightnessMigrated", ONROAD_BRIGHTNESS_MIGRATION_VERSION, block=True)
      cloudlog.info(log_str + f" Setting OnroadScreenOffBrightnessMigrated to {ONROAD_BRIGHTNESS_MIGRATION_VERSION}")
    except Exception as e:
      cloudlog.exception(f"Error migrating OnroadScreenOffBrightness: {e}")

  # migrate OnroadScreenOffTimer
  if _params.get("OnroadScreenOffTimerMigrated") != ONROAD_BRIGHTNESS_TIMER_MIGRATION_VERSION:
    try:
      val = _params.get("OnroadScreenOffTimer", return_default=True)
      if val not in VALID_TIMER_VALUES:
        _params.put("OnroadScreenOffTimer", 15, block=True)
        log_str = f"Successfully migrated OnroadScreenOffTimer from {val} to 15 (default)."
      else:
        log_str = "Migration not required for OnroadScreenOffTimer."

      _params.put("OnroadScreenOffTimerMigrated", ONROAD_BRIGHTNESS_TIMER_MIGRATION_VERSION, block=True)
      cloudlog.info(log_str + f" Setting OnroadScreenOffTimerMigrated to {ONROAD_BRIGHTNESS_TIMER_MIGRATION_VERSION}")
    except Exception as e:
      cloudlog.exception(f"Error migrating OnroadScreenOffTimer: {e}")

  _migrate_car_platform_bundle(_params)

  # seed TeslaMadsScreenButton for existing Tesla installs
  _migrate_tesla_mads_screen_button(_params)

  # seed the chestnut model slot from the pre-split single slot
  _migrate_model_bundle_slots(_params)
  try:
    if _resolve_brand(_params) == "rivian":
      _validate_rivian_models(_params)
  except Exception:
    cloudlog.exception("Rivian model validation failed")

  _migrate_torque_control_tune(_params)


# Explicit allowlist. Never copy the params directory, identity, credentials or navigation data.
_LEGACY_SETTINGS = """
CurveSpeedControl JetlinkChargePhone JetlinkLink JetlinkProgress JetlinkSpec
LaneCenteringDeadband LaneCenteringDisplay LaneCenteringE2EAuthority LaneCenteringEnabled LaneCenteringGain
LaneCenteringOffset LaneCenteringSingleLine LaneCenteringSingleLineEdgeDist LaneCenteringSingleLineLaneDist
LegacySpeedControl MadsMinEngageSpeed Offroad_ControlMapUnknown Offroad_JetlinkUnavailable OpviewEnabled
RivPilotCombinedSpeed RivPilotDefaultsVersion RivPilotSetSpeedCeiling RivPilotSpeedRecovery RivianAggressiveTune
RivianAngleSaturated RivianAngleSteerMinSpeed RivianAngleSteerPhase RivianEnableAngleSteering RivianEnhancedMads
RivianForceTorqueSteer RivianForceTorqueSteerReq RivianOfftrackCompensationEnabled RivianOfftrackCompensationGain
SPFollowingTimeOffset SPStopDistance SPStopDistancePersonality ScreenSaverCustomText ScreenSaverLogo ScreenSaverText
SpeedLimitAssistLossChime SpeedLimitSignConfirmedRaise SpeedLimitMode SpeedLimitOffsetType SpeedLimitValueOffset
RivPilotPersonalitySpeedOffset SpeedLimitPolicy SmartCruiseControlMap SmartCruiseControlVision
Mads MadsSteeringMode MadsMainCruiseAllowed MadsUnifiedEngagementMode SunnylinkEnabled RivianResumeEnabled
TorqueControlTune OnroadScreenOffBrightness OnroadScreenOffTimer LongitudinalPersonality
ModelManager_ActiveBundle ModelManager_ActiveBundleChestnut ModelManager_ActiveBundleUSBGPU
""".split()


def _publish(path: Path, data: dict, *, first=False):
  tmp = path.with_suffix(".tmp")
  tmp.unlink(missing_ok=True)
  try:
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
      json.dump(data, file)
      file.flush()
      os.fsync(file.fileno())
    if first:
      os.link(tmp, path)
    else:
      os.replace(tmp, path)
  finally:
    tmp.unlink(missing_ok=True)
  fd = os.open(path.parent, os.O_DIRECTORY)
  try:
    os.fsync(fd)
  finally:
    os.close(fd)


def _read_snapshot(path: Path) -> dict:
  try:
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
      raise ValueError
    values = data.get("values", {}) if path.suffix == ".state" else data
    if not isinstance(values, dict):
      raise ValueError
    for value in values.values():
      bytes.fromhex(value)
    return data
  except FileNotFoundError:
    return {}
  except (TypeError, ValueError, RecursionError):
    path.rename(path.with_suffix(path.suffix + ".corrupt"))
    return {}


def _snapshot(params, active: Path, state: Path, deferred: bool) -> dict[str, bytes]:
  # The first archive is for recovery only. A rollback can remove the params marker.
  backup = active.with_suffix(".rivpilot-v1.json")
  original = _read_snapshot(backup)
  live = {key: path.read_bytes().hex() for key in _LEGACY_SETTINGS
          if (path := active / key).is_file() and not path.is_symlink()}
  if not backup.exists():
    _publish(backup, live, first=True)
    original = live

  previous = _read_snapshot(state)
  if previous.get("status") in ("deferred", "in progress"):
    # Only unknown keys can disappear during cleanup. Live settings (including
    # deletions) win even if the owner edited them after an interrupted boot.
    known = {key.decode() for key in params.all_keys()}
    for key, value in previous.get("values", original).items():
      if key not in known and key in _LEGACY_SETTINGS:
        live.setdefault(key, value)
  _publish(state, {"status": "deferred" if deferred else "in progress", "values": live})
  return {key: bytes.fromhex(value).strip() for key, value in live.items()}


def migrate_rivpilot(params):
  """Run before clear_all deletes unknown keys. Leave cleanup itself to Params."""
  if params.get_bool("RivPilotSettingsMigrated"):
    return
  active = Path(params.get_param_path())
  state = active.with_suffix(".rivpilot-v1.state")
  brand = _resolve_brand(params)
  if brand != "rivian":
    # Missing fingerprint: preserve legacy settings before cleanup, defer vehicle-specific writes.
    if not brand and any((active / key).exists() for key in ("RivPilotDefaultsVersion", "RivianEnhancedMads", "JetlinkLink")):
      _snapshot(params, active, state, deferred=True)
    return

  old = _snapshot(params, active, state, deferred=False)

  def number(key, valid, default):
    try:
      value = int(old[key])
    except (KeyError, ValueError):
      return default
    return value if value in valid and str(value).encode() == old[key] else default

  percentage = old.get("SpeedLimitOffsetType") == b"2"
  # Publish percentage mode last so a partial migration cannot activate a fixed value or profile.
  settings = {
    "SpeedLimitMode": number("SpeedLimitMode", (0, 1, 3), 1),
    "SpeedLimitValueOffset": number("SpeedLimitValueOffset", range(-30, 31), 0) if percentage else 0,
    "RivPilotPersonalitySpeedOffset": percentage and old.get("RivPilotPersonalitySpeedOffset") == b"1",
    "SpeedLimitOffsetType": 2,
    "SpeedLimitPolicy": 0,
    "SmartCruiseControlMap": False,
    "SmartCruiseControlVision": False,
    "MadsSteeringMode": number("MadsSteeringMode", range(3), 0),
    "LongitudinalPersonality": number("LongitudinalPersonality", range(3), 1),
  }
  for key in ("Mads", "MadsMainCruiseAllowed", "MadsUnifiedEngagementMode", "SunnylinkEnabled", "RivianResumeEnabled"):
    if key in old:
      settings[key] = old[key] == b"1" if old[key] in (b"0", b"1") else params.get_default_value(key)
  for key, value in settings.items():
    params.put(key, value, block=True)
    if params.get(key) != value:
      cloudlog.error(f"RivPilot migration failed to persist {key}")
      return
  _publish(state, {"status": "complete"})
  params.put_bool("RivPilotSettingsMigrated", True, block=True)
  if not params.get_bool("RivPilotSettingsMigrated"):
    cloudlog.error("Could not persist RivPilot migration marker")


def settle_lane_centering(params) -> str:
  """Run at every start, before clear_all deletes unknown keys and before the manager stores the default of every
  setting that is missing. This build has no Blendful, and clear_all deletes the file an earlier build stored that
  switch in. Lane centering must not come on because it went away, nor because a missing setting of its own got
  its default, and a switch found stored on is kept only as the whole configuration that was chosen while
  parked: see lane_correction.settle_at_start, which does it. It only ever stores lane centering off. Where it
  could not, lane centering is held off instead, in the store and in the environment of every process this one
  goes on to start, so the rest of the start goes on as it would. Never raises."""
  try:
    # lazy: keeps the controls library out of this module's import
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS, tuning_usable
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import NOT_SETTLED, TURNED_OFF, settle_at_start
    outcome = settle_at_start(params, TUNING_KEYS, tuning_usable)
    if outcome == TURNED_OFF:
      cloudlog.warning("params_migration: lane centering was stored on without the record of a parked choice, without its own " +
                       "settings, or beside an earlier build's Blendful switch. Stored off until it is turned on while parked")
    elif outcome == NOT_SETTLED:
      cloudlog.error("params_migration: lane centering's stored switch could not be read or stored off at this start. " +
                     "Held off until a start settles it")
    return str(outcome)
  except Exception:
    cloudlog.exception("params_migration: settling lane centering failed")
  # What could not be verified is not kept on. Said in the environment first, which needs nothing else to work
  os.environ["RIVPILOT_LANE_CENTERING_HELD_OFF"] = "1"
  try:
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import latch_off
    latch_off(params)
  except Exception:
    cloudlog.exception("params_migration: lane centering could not be held off in the store")
    try:
      params.put_bool("LaneCenteringEnabled", False, block=True)
    except Exception:
      cloudlog.exception("params_migration: lane centering could not be stored off")
  return "failed"


HOLD_ATTEMPTS = 3  # how many times a start that could store nothing tries again before its cleanup
TRANSITION_WAIT = 0.25  # s, the longest a cleanup at the start or end of a drive waits to read what the store holds


def keep_lane_centering_evidence(params, attempts: int = HOLD_ATTEMPTS, wait: float | None = None) -> bool:
  """Run straight after settle_lane_centering, before the store is cleaned up and before the defaults are stored,
  and again before each cleanup the manager makes later, at the start and the end of a drive. Whether a cleanup
  and the defaults must leave alone what shows that lane centering was not a choice: the file an earlier build
  kept its Blendful switch in, which the store's own cleanup deletes with every file it has no setting for, and
  a setting of lane centering's own that is missing, which would get its default.

  A start that settled lane centering has nothing to keep: False, and nothing is read or written. One that
  could not store it off holds it off in its environment, which is gone with its processes. If the store holds
  nothing that keeps it off either, no hold, the switch still on and its record still there, then a start that
  ended after the cleanup, by a crash or a power cut, would leave a switch that is on beside its record, with
  the leftover deleted and every setting stored: to the next start a whole configuration, which nobody chose.
  So everything that keeps it off is tried again here, `attempts` times, and what the store then holds is read
  (lane_correction.off_in_store, waiting no longer than `wait` each time for a write in progress). True only
  while it still holds nothing. The cleanup then removes only what the store has a setting for, and lane
  centering's own settings get no default (clear_settings, withheld_defaults), until the store holds it off.
  Never raises: what cannot be checked is kept."""
  try:
    if not os.environ.get("RIVPILOT_LANE_CENTERING_HELD_OFF"):
      return False
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import START_WAIT, latch_off, off_in_store
    wait = START_WAIT if wait is None else wait
    for _ in range(max(int(attempts), 0)):
      if off_in_store(params, wait):
        return False
      latch_off(params)
    if off_in_store(params, wait):
      return False
    cloudlog.error("params_migration: nothing in the store holds lane centering off. What an earlier build left and " +
                   "its missing settings are kept as they are until the store holds it off")
  except Exception:
    cloudlog.exception("params_migration: could not check that the store holds lane centering off")
  return True


def clear_settings(params, flag, keep_evidence: bool = False) -> None:
  """One cleanup of the store by the manager: every setting with `flag` removed. As the store does it by itself
  (clear_all), that also deletes every file the store has no setting for. Where `keep_evidence` says so
  (keep_lane_centering_evidence), only the settings go: each one with the flag is removed through the store, and
  the files it has no setting for are left for a later cleanup, the one an earlier build kept its Blendful switch
  in among them. Nothing reads such a file but lane centering's own selection, so everything else finds the
  store as it does after any cleanup."""
  if not keep_evidence:
    params.clear_all(flag)
    return
  for key in params.all_keys(flag):
    params.remove(key)


def clear_at_transition(params, flag) -> None:
  """A cleanup the manager makes after its start: at the start of a drive, at its end, and when the ignition
  comes on. The same question is asked again first, with one more try at holding lane centering off and no long
  wait, so that the leftover a start kept is not deleted by the first drive either. After a start that settled
  lane centering this is the store's own cleanup and nothing else."""
  clear_settings(params, flag, keep_lane_centering_evidence(params, attempts=1, wait=TRANSITION_WAIT))


# Lane centering's seven own settings, by name, as lane_centering.TUNING_KEYS names them. Named here as well so
# that what a start withholds a default from does not depend on that file being importable at that start
LANE_CENTERING_OWN_SETTINGS = ("LaneCenteringOffset", "LaneCenteringE2EAuthority", "LaneCenteringGain", "LaneCenteringDeadband",
                               "LaneCenteringSingleLine", "LaneCenteringSingleLineEdgeDist", "LaneCenteringSingleLineLaneDist")


def withheld_defaults(keep_evidence: bool) -> frozenset[bytes]:
  """The settings a start stores no default for where `keep_evidence` says so: lane centering's seven own. One
  of them missing is what shows a switch that is on was never the whole configuration that was chosen. The
  switch's own default is off, which is stored as ever. Where the controller's own list cannot be had, the seven
  named in this file are withheld all the same: a start that could not even import it is the last one that
  should fill them in. Never raises."""
  if not keep_evidence:
    return frozenset()
  named = set(LANE_CENTERING_OWN_SETTINGS)
  try:
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS
    named.update(str(key) for key in TUNING_KEYS)
  except Exception:
    cloudlog.exception("params_migration: lane centering's own settings could not be named, the seven known here are withheld")
  return frozenset(key.encode() for key in named)


def hold_lane_centering_off(params) -> None:
  """Run once more at the end of a start's work on the store, after clear_all and after the defaults are stored.
  A start that could not store lane centering off says so in its environment, and may have found a store in
  which nothing at all could be stored, removed or made at that moment. By now the leftover may be gone and a
  missing setting may have its default, so what is stored could read as a whole configuration at the next start,
  with nothing in the store holding it off. So everything that keeps it off is tried again here
  (lane_correction.latch_off). A start that settled lane centering does nothing here. Never raises."""
  try:
    if not os.environ.get("RIVPILOT_LANE_CENTERING_HELD_OFF"):
      return
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import latch_off
    latch_off(params)
  except Exception:
    cloudlog.exception("params_migration: lane centering could not be held off in the store after the cleanup")


def _validate_rivian_models(params):
  # Manager can launch modeld before the offroad catalog refresh. Check local files first.
  from openpilot.selfdrive.modeld.helpers import chestnut_present
  from openpilot.sunnypilot.models.fetcher import get_cached_bundles
  from openpilot.sunnypilot.models.helpers import ACTIVE_BUNDLE_KEYS, _bundle_needs_reset, get_selected_bundle

  for source, key in ACTIVE_BUNDLE_KEYS.items():
    try:
      if (source == "chestnut" and not chestnut_present()) or params.get(key) is None:
        continue
      bundle = get_selected_bundle(params, source)
      if (bundle is not None and bundle.runner == "tinygrad" and bundle.models and
          all(Path(m.artifact.fileName).name == m.artifact.fileName and m.artifact.fileName and
              m.artifact.downloadUri.sha256 for m in bundle.models) and
          not _bundle_needs_reset(bundle, get_cached_bundles(params, source) or None)):
        continue
    except Exception:
      cloudlog.exception(f"Failed to validate {key}, reverting to default")
    params.remove(key)
