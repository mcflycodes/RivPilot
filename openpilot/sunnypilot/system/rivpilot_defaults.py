"""Build-4 defaults, committed once as an atomic params-directory snapshot at startup.

Only manager_init calls this, before any managed processes start. Unknown vehicle
identity defers initialization until a subsequent startup with persisted CarParams.
"""
import fcntl
import os
from pathlib import Path
import shutil
import tempfile

from opendbc.car.structs import car
from openpilot.cereal import custom
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import supported

VERSION = 4
MARKER = 'RivPilotDefaultsVersion'
# RivPilotCombinedSpeed is deliberately absent: combined speed control is experimental, has offline replay evidence
# only, and stays OFF unless the user turns it on while parked. Leaving the key out keeps whatever a device already
# stores (an explicit choice is never rewritten) and leaves a fresh store on the params default, "0". Builds 4 to 9
# wrote b'1' here; devices that already recorded version 4 keep their stored value, because the marker check below
# never re-runs this migration on them.
RIVIAN_DEFAULTS = {'RivPilotPersonalitySpeedOffset': b'1', 'SpeedLimitMode': b'3',
                   'LegacySpeedControl': b'0', 'SpeedLimitAssistLossChime': b'1'}


def migration_values(values, CP, CP_SP):
  if int(values.get(MARKER, b'0')) >= VERSION or CP is None:
    return {}
  if CP.brand == 'rivian' and not supported(CP, CP_SP):
    return {}  # Do not consume the migration until longitudinal is validated.
  changes = {MARKER: b'4'}
  if CP.brand == 'rivian':
    changes.update(RIVIAN_DEFAULTS)
    # Existing settings are preserved byte-for-byte, including offset type/value.
    for key, default in {'SpeedLimitPolicy': b'1', 'SpeedLimitOffsetType': b'0', 'SpeedLimitValueOffset': b'0'}.items():
      if key not in values:
        changes[key] = default
  return changes


def _sync_dir(path):
  fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
  try:
    os.fsync(fd)
  finally:
    os.close(fd)


def migrate_directory(path, CP, CP_SP, *, offroad):
  """Stage all writes before replacing the same symlink used by native Params.

  Native writers use this lock too. No individual setting is exposed before the
  commit; preparation failures leave the entire original directory untouched.
  The old snapshot is retained so already-open readers remain safe.
  """
  if not offroad:
    return False
  path = Path(path)
  stage = None
  link = None
  rollback = None
  committed = False
  try:
    if not path.is_symlink():
      raise ValueError('params directory must be a symlink')
    with (path.parent / '.lock').open('a') as lock:
      fcntl.flock(lock, fcntl.LOCK_EX)
      values = {p.name: p.read_bytes() for p in path.iterdir() if p.is_file()}
      changes = migration_values(values, CP, CP_SP)
      if not changes:
        return False
      stage = Path(tempfile.mkdtemp(prefix='.rivpilot-defaults-', dir=path.parent))
      for key, value in (values | changes).items():
        with (stage / key).open('wb') as f:
          f.write(value)
          f.flush()
          os.fsync(f.fileno())
      _sync_dir(stage)
      link = stage.with_suffix('.link')
      link.symlink_to(stage)
      rollback = stage.with_suffix('.rollback')
      rollback.symlink_to(path.readlink())
      _sync_dir(path.parent)
      os.replace(link, path)  # sole commit point, marker and values together
      committed = True
      try:
        _sync_dir(path.parent)
      except OSError:
        # The old target was prepared before commit, so restoring it requires
        # only a rename, even when the failed sync reflects a full filesystem.
        os.replace(rollback, path)
        committed = False
        raise
      return True
  except Exception:
    cloudlog.exception('RivPilot defaults rollback failed; complete new snapshot retained' if committed else
                       'RivPilot defaults migration deferred; params unchanged')
    return False
  finally:
    try:
      for temporary in (link, rollback):
        if temporary is not None:
          temporary.unlink(missing_ok=True)
      if not committed and stage is not None:
        shutil.rmtree(stage)
    except OSError:
      cloudlog.exception('RivPilot defaults temporary snapshot cleanup deferred')


def initialize_defaults(params, *, offroad):
  if not offroad:
    return False
  try:
    raw = params.get('CarParamsPersistent')
    raw_sp = params.get('CarParamsSPPersistent')
    if not raw:
      return False
    with car.CarParams.from_bytes(raw) as CP:
      if CP.brand != 'rivian':
        return migrate_directory(params.get_param_path(), CP, None, offroad=True)
      if not raw_sp:
        return False
      with custom.CarParamsSP.from_bytes(raw_sp) as CP_SP:
        return migrate_directory(params.get_param_path(), CP, CP_SP, offroad=True)
  except Exception:
    cloudlog.exception('RivPilot defaults identity unavailable; migration deferred')
    return False
