"""Atomic, vehicle-scoped, offroad-only build-4 migration contract."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from openpilot.sunnypilot.system import rivpilot_defaults as defaults

CP = SimpleNamespace(brand='rivian', openpilotLongitudinalControl=True, pcmCruise=True)
CP_SP = SimpleNamespace(pcmCruiseSpeed=True)


def store(tmp_path, values):
  data = tmp_path / 'data'
  data.mkdir()
  for key, value in values.items():
    (data / key).write_bytes(value)
  link = tmp_path / 'd'
  link.symlink_to(data)
  return link


def contents(path):
  return {p.name: p.read_bytes() for p in path.iterdir()}


def test_fresh_defaults(tmp_path):
  path = store(tmp_path, {})
  assert defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  assert contents(path) == defaults.RIVIAN_DEFAULTS | {
    'RivPilotDefaultsVersion': b'4', 'SpeedLimitOffsetType': b'0', 'SpeedLimitValueOffset': b'0', 'SpeedLimitPolicy': b'1'}


def test_fresh_rivian_leaves_combined_speed_off(tmp_path):
  # Combined speed is experimental (offline replay evidence only): the migration never writes it, so a fresh
  # store stays on the registered default "0", which the controller reads as OFF.
  assert 'RivPilotCombinedSpeed' not in defaults.RIVIAN_DEFAULTS
  path = store(tmp_path, {})
  assert defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  migrated = contents(path)
  assert migrated['RivPilotDefaultsVersion'] == b'4' and migrated['SpeedLimitMode'] == b'3'
  assert 'RivPilotCombinedSpeed' not in migrated
  keys = (Path(__file__).resolve().parents[3] / 'openpilot/common/params_keys.h').read_text()
  assert '{"RivPilotCombinedSpeed", {PERSISTENT | BACKUP, BOOL, "0"}},' in keys


@pytest.mark.parametrize('stored', [b'0', b'1'])
def test_pre_v4_combined_choice_is_never_rewritten(tmp_path, stored):
  initial = {'RivPilotCombinedSpeed': stored, 'SpeedLimitMode': b'2', 'RivPilotDefaultsVersion': b'3'}
  path = store(tmp_path, initial)
  assert defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  migrated = contents(path)
  assert migrated['RivPilotCombinedSpeed'] == stored
  assert migrated == initial | defaults.RIVIAN_DEFAULTS | {
    'RivPilotDefaultsVersion': b'4', 'SpeedLimitOffsetType': b'0', 'SpeedLimitValueOffset': b'0', 'SpeedLimitPolicy': b'1'}


@pytest.mark.parametrize('stored', [b'0', b'1'])
def test_v4_device_keeps_stored_combined_value(tmp_path, stored):
  # Builds 4-9 wrote '1' at this migration. A device that already recorded version 4 is not migrated again,
  # so whatever it stores (defaulted or chosen; the two cannot be told apart) stays as it is.
  initial = {'RivPilotDefaultsVersion': b'4', 'RivPilotCombinedSpeed': stored, 'SpeedLimitMode': b'3',
             'LegacySpeedControl': b'0', 'SpeedLimitAssistLossChime': b'1', 'RivPilotPersonalitySpeedOffset': b'1'}
  path = store(tmp_path, initial)
  original_link = path.readlink()
  assert not defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  assert path.readlink() == original_link
  assert contents(path) == initial


@pytest.mark.parametrize('offset_type,value', [(b'1', b'8'), (b'2', b'15')])
def test_migration_preserves_offsets_and_all_other_settings(tmp_path, offset_type, value):
  initial = {'SpeedLimitMode': b'2', 'RivPilotCombinedSpeed': b'0', 'LegacySpeedControl': b'0',
             'SpeedLimitOffsetType': offset_type, 'SpeedLimitValueOffset': value, 'SpeedLimitPolicy': b'4',
             'Unrelated': b'untouched\x00data', 'RivPilotDefaultsVersion': b'3'}
  path = store(tmp_path, initial)
  assert defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  assert contents(path) == initial | defaults.RIVIAN_DEFAULTS | {'RivPilotDefaultsVersion': b'4'}
  (path / 'RivPilotCombinedSpeed').write_bytes(b'0')
  (path / 'SpeedLimitMode').write_bytes(b'0')
  after = contents(path)
  assert not defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  assert contents(path) == after


@pytest.mark.parametrize('extra', [{}, {'RivPilotCombinedSpeed': b'1'}, {'RivPilotCombinedSpeed': b'0'}])
def test_other_vehicle_marker_only(tmp_path, extra):
  initial = {'SpeedLimitMode': b'2', 'Other': b'7'} | extra
  path = store(tmp_path, initial)
  assert defaults.migrate_directory(path, SimpleNamespace(brand='toyota'), CP_SP, offroad=True)
  assert contents(path) == initial | {'RivPilotDefaultsVersion': b'4'}


@pytest.mark.parametrize('cp,sp,offroad', [(CP, CP_SP, False), (None, CP_SP, True),
                                        (CP, SimpleNamespace(pcmCruiseSpeed=False), True),
                                        (SimpleNamespace(brand='rivian', openpilotLongitudinalControl=False), CP_SP, True)])
def test_unidentified_unvalidated_or_onroad_untouched(tmp_path, cp, sp, offroad):
  path = store(tmp_path, {'SpeedLimitMode': b'2'})
  assert not defaults.migrate_directory(path, cp, sp, offroad=offroad)
  assert contents(path) == {'SpeedLimitMode': b'2'}


@pytest.mark.parametrize('failure', ['write', 'sync', 'commit'])
def test_migration_exception_is_atomic(tmp_path, failure):
  path = store(tmp_path, {'SpeedLimitMode': b'2', 'LegacySpeedControl': b'1'})
  before = contents(path)
  original_link = path.readlink()
  target = {'write': 'pathlib.Path.open', 'sync': 'os.fsync', 'commit': 'os.replace'}[failure]
  with patch(target, side_effect=OSError('injected failure')):
    assert not defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  assert path.readlink() == original_link
  assert contents(path) == before
  assert not list(tmp_path.glob('.rivpilot-defaults-*'))


def test_marker_registered_and_manager_only_startup():
  root = Path(__file__).resolve().parents[3]
  keys = (root / 'openpilot/common/params_keys.h').read_text()
  assert '{"RivPilotDefaultsVersion", {PERSISTENT | BACKUP, INT, "0"}}' in keys
  manager = (root / 'openpilot/system/manager/manager.py').read_text()
  assert 'initialize_defaults(params, offroad=was_offroad)' in manager.split('def manager_init')[1].split('def manager_cleanup')[0]
  assert 'initialize_defaults(' not in manager.split('def manager_thread')[1]


def test_combined_off_is_autospeed_not_legacy(monkeypatch):
  from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture
  from .host_env import MemoryParams
  from .test_combined_default_off import use_params
  planner, sm = fixture._setup(monkeypatch, True, raw=-1.)
  params = MemoryParams({'RivPilotCombinedSpeed': False, 'LegacySpeedControl': False})
  use_params(planner, params)
  for _ in range(60):
    planner.update(sm)
    assert not planner.combined_active
    assert planner.model_controls_speed
    assert planner.output_a_target == -1.
  assert not params.get_bool('LegacySpeedControl')


def test_sla_off_removes_cap():
  from .test_sla import MessageRig, STEP, MPH
  rig = MessageRig('setUp')
  rig.setUp()
  try:
    rig.set_speed = 80
    rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
    assert rig.drive(STEP, 50)[1] < 80
    rig.sla.params.put('SpeedLimitMode', 0)
    assert rig.drive(STEP, 50)[1] == pytest.approx(80)
  finally:
    rig.doCleanups()


@pytest.mark.parametrize('rivian,policy,expected', [(True, 0, 2), (True, 4, 2), (False, 0, 1), (False, 4, 1)])
def test_rivian_map_only_preserves_stored_policy(rivian, policy, expected):
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver, SpeedLimitSource
  resolver = SpeedLimitResolver(rivian_map_only=rivian)
  resolver.policy = policy
  resolver.limit_solutions[SpeedLimitSource.car] = 10.
  resolver.limit_solutions[SpeedLimitSource.map] = 20.
  assert int(resolver._get_source_solution_according_to_policy()) == expected
  assert resolver.policy == policy
  if rivian:
    resolver.limit_solutions[SpeedLimitSource.map] = 0.
    assert resolver._get_source_solution_according_to_policy() == SpeedLimitSource.none


def test_late_staging_failure_preserves_entire_snapshot(tmp_path):
  path = store(tmp_path, {'SpeedLimitMode': b'2', 'LegacySpeedControl': b'1'})
  before = contents(path)
  real_open = Path.open

  def fail_late(p, *args, **kwargs):
    if p.parent.name.startswith('.rivpilot-defaults-') and p.name == 'LegacySpeedControl':
      raise OSError('write failed after a previous setting was staged')
    return real_open(p, *args, **kwargs)

  with patch.object(Path, 'open', fail_late):
    assert not defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  assert contents(path) == before


def test_initialize_uses_persisted_identity_and_offroad_gate(tmp_path):
  path = store(tmp_path, {})
  cp = defaults.car.CarParams.new_message(brand='rivian', openpilotLongitudinalControl=True, pcmCruise=True)
  sp = defaults.custom.CarParamsSP.new_message(pcmCruiseSpeed=True)
  values = {'CarParamsPersistent': cp.to_bytes(), 'CarParamsSPPersistent': sp.to_bytes()}
  params = SimpleNamespace(get=values.get,
                           get_param_path=lambda: str(path))
  assert not defaults.initialize_defaults(params, offroad=False)
  assert contents(path) == {}
  assert defaults.initialize_defaults(params, offroad=True)
  assert contents(path)['SpeedLimitMode'] == b'3'


def test_post_commit_sync_error_restores_original_snapshot(tmp_path):
  path = store(tmp_path, {'SpeedLimitMode': b'2', 'LegacySpeedControl': b'1'})
  before = contents(path)
  original_link = path.readlink()
  real_sync = defaults._sync_dir
  calls = 0

  def fail_after_commit(p):
    nonlocal calls
    calls += 1
    if calls == 3:
      assert contents(path)['RivPilotDefaultsVersion'] == b'4'
      raise OSError('directory sync failed after commit')
    real_sync(p)

  with patch.object(defaults, '_sync_dir', fail_after_commit):
    assert not defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  assert path.readlink() == original_link
  assert contents(path) == before
  assert not list(tmp_path.glob('.rivpilot-defaults-*'))
