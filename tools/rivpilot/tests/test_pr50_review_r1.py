"""Round-1 restore, cached camera settings and UI failure regressions."""
import ast
import base64
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.common.params import ParamKeyFlag
from openpilot.sunnypilot.selfdrive.car.rivian_tsr import RivianTSR, publish_shadow
from .test_build4_defaults import store, contents, defaults, CP, CP_SP

ROOT = Path(__file__).resolve().parents[3]
CARD = 'openpilot/selfdrive/car/card.py'


def method(path, cls, name, namespace):
  tree = ast.parse((ROOT / path).read_text())
  node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
  function = next(n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == name)
  exec(compile(ast.Module(body=[function], type_ignores=[]), path, 'exec'), namespace)
  return namespace[name]


def backup_keys():
  text = (ROOT / 'openpilot/common/params_keys.h').read_text()
  return [key.encode() for key, flags in re.findall(r'\{"([^"]+)", \{([^,]+),', text) if 'BACKUP' in flags]


@pytest.mark.parametrize('old_backup', [False, True])
def test_restore_preserves_migrated_user_choices(tmp_path, old_backup):
  # Execute the production restore filter. The host Params shim intentionally
  # ignores flags, so supply BACKUP keys from the actual native key declaration.
  backup = {'SpeedLimitMode': b'0', 'RivPilotCombinedSpeed': b'0', 'SpeedLimitOffsetType': b'1', 'SpeedLimitValueOffset': b'8'}
  if not old_backup:
    backup['RivPilotDefaultsVersion'] = b'4'
  backup = {key: value for key, value in backup.items() if key.encode() in backup_keys()}
  path = store(tmp_path, {'RivPilotDefaultsVersion': b'4'} if old_backup else {})
  params = SimpleNamespace(all_keys=lambda flag: backup_keys())
  apply = method('openpilot/sunnypilot/sunnylink/backups/manager.py', 'BackupManagerSP', '_apply_config', {
    'ParamKeyFlag': ParamKeyFlag, 'cloudlog': Mock(),
    'save_param_from_base64_encoded_string': lambda key, value: (path / key).write_bytes(base64.b64decode(value)),
  })
  apply(SimpleNamespace(params=params), {key: base64.b64encode(value).decode() for key, value in backup.items()})
  before = contents(path)
  assert before['RivPilotDefaultsVersion'] == b'4'
  assert not defaults.migrate_directory(path, CP, CP_SP, offroad=True)
  assert contents(path) == before
  assert before['SpeedLimitMode'] == before['RivPilotCombinedSpeed'] == b'0'


def test_shadow_uses_cached_values():
  state = custom.CarStateSP.new_message()
  publish_shadow(state, 45 * CV.MPH_TO_MS, 80 * CV.MPH_TO_MS, 65 * CV.MPH_TO_MS, 1, 8, False)
  assert state.rivianCameraShadowCap == pytest.approx(53 * CV.MPH_TO_MS)


def test_observer_constructed_only_in_init_and_resolver_once():
  tree = ast.parse((ROOT / CARD).read_text())
  car = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Car')
  sites = [m.name for m in car.body if isinstance(m, ast.FunctionDef) for call in ast.walk(m)
           if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'RivianTSR']
  assert sites == ['__init__']
  planner = ast.parse((ROOT / 'openpilot/sunnypilot/selfdrive/controls/lib/longitudinal_planner.py').read_text())
  assert sum(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'SpeedLimitResolver'
             for n in ast.walk(planner)) == 1


def test_camera_loop_never_reads_params_and_rate_limits_errors():
  clock = SimpleNamespace(now=0., monotonic=lambda: clock.now)
  log = Mock()
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import effective_offset_value
  update = method(CARD, 'Car', '_update_rivian_tsr', {'time': clock, 'cloudlog': log, 'publish_shadow': publish_shadow,
                                                 'effective_offset_value': effective_offset_value})
  observer = RivianTSR()
  observer.update = Mock(side_effect=ValueError('injected observer failure'))
  owner = SimpleNamespace(rivian_tsr=observer, rivian_tsr_offset=(1, 8, False), is_metric=False,
                          last_rivian_tsr_error=-float('inf'), params=Mock())
  owner.params.get.side_effect = AssertionError('disk read on control thread')
  output = custom.CarStateSP.new_message(rivianCameraLimitValid=True, rivianCameraLimit=20, rivianCameraShadowCap=20)
  for i in range(2001):
    clock.now = i / 100.
    update(owner, SimpleNamespace(vCruiseCluster=100.), output, [])
    assert not output.rivianCameraLimitValid
    assert output.rivianCameraLimit == output.rivianCameraShadowCap == output.rivianCameraMapDisagreement == 0
    assert owner.rivian_tsr is observer
  assert log.exception.call_count == 3  # t=0,10,20, despite 2,001 failed frames

  class SM(dict):
    alive = {'longitudinalPlanSP': True}
    valid = {'longitudinalPlanSP': True}

  owner.sm = SM(longitudinalPlanSP=SimpleNamespace(speedLimit=SimpleNamespace(
    resolver=SimpleNamespace(speedLimit=30., speedLimitValid=True))))
  observer.update.side_effect = None
  observer.update.return_value = 20.
  for _ in range(100):
    update(owner, SimpleNamespace(vCruiseCluster=100.), output, [])
    assert output.rivianCameraLimitValid
    assert output.rivianCameraShadowCap == pytest.approx(20. + 8 * CV.MPH_TO_MS)
  assert log.exception.call_count == 3
  owner.params.get.assert_not_called()
  owner.params.get_bool.assert_not_called()


def test_offset_refresh_runs_on_existing_params_thread():
  read = method(CARD, 'Car', '_read_rivian_tsr_params', {})
  owner = SimpleNamespace(rivian_tsr=object(), params=Mock(), rivian_tsr_offset=(0, 0))
  owner.params.get.side_effect = [2, 15, 0]
  owner.params.get_bool.return_value = True
  read(owner)
  assert owner.rivian_tsr_offset == (2, 15, 0)
  thread = method(CARD, 'Car', 'params_thread', {'time': SimpleNamespace(sleep=lambda _: None)})
  owner._read_rivian_tsr_params = Mock()
  owner.v_cruise_helper = Mock()
  owner.params.get.side_effect = None
  thread(owner, SimpleNamespace(is_set=Mock(side_effect=[False, True])))
  owner._read_rivian_tsr_params.assert_called_once_with()


@pytest.mark.parametrize('value,expected', [(-1, 'off'), (99, 'assist'), (None, 'off'), (0, 'off'), (3, 'assist')])
def test_mici_mode_index_clamped(value, expected):
  toggle = Mock()
  toggle._options = ['off', 'info', 'warning', 'assist']
  state = SimpleNamespace(CP=None, params=Mock(), update_params=Mock())
  state.params.get.return_value = value
  update = method('openpilot/selfdrive/ui/mici/layouts/settings/driving.py', 'DrivingLayoutMici', '_update_toggles', {'ui_state': state})
  owner = SimpleNamespace(_initial_cruise_speed=Mock(), _speed_limit_mode=toggle, _personality_offset_toggle=Mock(),
                          _sign_confirmed_raise_toggle=Mock(), _refresh_toggles=[],
                          _set_speed_ceiling=Mock(_options=['always', 'highways', 'never']))
  update(owner)
  toggle.set_value.assert_called_once_with(expected)
  # the set-speed ceiling selector shows a stored 0 to 2, and Always for anything else
  owner._set_speed_ceiling.set_value.assert_called_once_with('always')
