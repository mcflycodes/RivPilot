"""Execute production decision methods headlessly; replace rendering/IPC, never their bodies."""
import ast
from collections import defaultdict
import datetime
import os
from pathlib import Path
import re
import subprocess
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[4]
# Version's hardware/logging imports need native libraries; its policy and metadata are pure Python.
version = ModuleType('channel_guard_version')
version_tree = ast.parse((ROOT / 'openpilot/common/version.py').read_text())
version_tree.body = [n for n in version_tree.body
                     if not (isinstance(n, ast.ImportFrom) and (n.module or '').startswith('openpilot.'))]
vars(version)['BASEDIR'] = str(ROOT)
exec(compile(version_tree, str(ROOT / 'openpilot/common/version.py'), 'exec'), vars(version))
UI = 'openpilot/selfdrive/ui/'
CHANNELS = ('rivpilot', 'rivpilot-staging')
BRANCHES = ['main', 'rivpilot', 'fix/example', 'rivpilot-staging', 'dependabot/example', 'dev-a', 'fake-prebuilt']


def method(path, cls, name, env):
  """Compile the exact checked-in method without importing GPU/native UI dependencies."""
  tree = ast.parse((ROOT / path).read_text())
  klass = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
  node = next(n for n in klass.body if isinstance(n, ast.FunctionDef) and n.name == name)
  node.decorator_list = []
  namespace = dict(vars(version), **env)
  exec(compile(ast.Module(body=[node], type_ignores=[]), str(ROOT / path), 'exec', flags=__import__('__future__').annotations.compiler_flag), namespace)
  return namespace[name]


@pytest.fixture(autouse=True)
def clear_channel_cache(monkeypatch):
  version._rivpilot_prebuilt_status.cache_clear()
  monkeypatch.setattr(version, '_rivpilot_channel_retry_at', 0.0)
  yield
  version._rivpilot_prebuilt_status.cache_clear()


@pytest.fixture(params=CHANNELS)
def channel(request, monkeypatch):
  metadata = version.build_metadata_from_dict({'channel': request.param})
  monkeypatch.setattr(version, 'get_build_metadata', lambda: metadata)
  return metadata


def ui_env(channel):
  values = {'DisableUpdates': True, 'ShowAdvancedControls': True, 'QuickBootToggle': True,
            'AlphaLongitudinalEnabled': True, 'UpdaterAvailableBranches': ','.join(BRANCHES), 'GitBranch': channel.channel}
  params = Mock()
  params.get.side_effect = lambda k, **kw: values.get(k)
  params.get_bool.side_effect = lambda k: bool(values.get(k))
  state = Mock(params=params, is_release=channel.release_channel)
  state.CP.alphaLongitudinalAvailable = True
  return {'ui_state': state, 'tr': lambda x: x, 'gui_app': Mock(), 'os': os}, values


def test_quickboot_callback_preserves_marker(channel, tmp_path):
  marker = tmp_path / 'prebuilt'
  marker.touch()
  env, _ = ui_env(channel)
  env.update(PREBUILT_PATH=str(marker), Path=Path)
  callback = method(UI + 'sunnypilot/layouts/settings/developer.py', 'DeveloperLayoutSP', '_on_prebuilt_toggled', env)
  callback(False)
  assert marker.is_file()
  env['ui_state'].params.put_bool.assert_not_called()


def test_quickboot_hidden_disabled_other_developer_controls_preserved(channel, tmp_path):
  marker = tmp_path / 'prebuilt'
  marker.touch()
  env, _ = ui_env(channel)
  env['PREBUILT_PATH'] = str(marker)
  layout = Mock(_is_release_branch=channel.release_sp_channel, _is_development_branch=channel.development_channel or channel.tested_channel)
  method(UI + 'sunnypilot/layouts/settings/developer.py', 'DeveloperLayoutSP', '_update_state', env)(layout)
  layout.prebuilt_toggle.set_visible.assert_called_with(False)
  layout.prebuilt_toggle.action_item.set_enabled.assert_called_with(False)
  for name in ('enable_copyparty_toggle', 'opview_toggle', 'enable_github_runner_toggle', 'error_log_btn'):
    getattr(layout, name).set_visible.assert_called_with(True)


@pytest.mark.parametrize('path,cls', [('layouts/settings/developer.py', 'DeveloperLayout'),
                                    ('mici/layouts/settings/developer.py', 'DeveloperLayoutMici')])
def test_alpha_longitudinal_remains_available(channel, path, cls):
  assert not any((channel.release_channel, channel.release_sp_channel, channel.tested_channel,
                  channel.development_channel, channel.master_channel))
  assert channel.channel_type == 'feature'
  env, _ = ui_env(channel)
  layout = Mock(_is_release=channel.release_channel, _params=env['ui_state'].params, _refresh_toggles=[])
  method(UI + path, cls, '_update_toggles', env)(layout)
  layout._alpha_long_toggle.set_visible.assert_called_with(True)
  env['ui_state'].params.remove.assert_not_called()


@pytest.mark.parametrize('path,cls,name', [
  ('layouts/settings/software.py', 'SoftwareLayout', '_on_select_branch'),
  ('sunnypilot/layouts/settings/software.py', 'SoftwareLayoutSP', '_on_select_branch'),
  ('mici/layouts/settings/software.py', 'BranchSelectPage', '__init__'),
  ('mici/layouts/settings/branch_selector.py', 'BranchSelectorMici', '_available_branches'),
])
@pytest.mark.parametrize('hardware', ['mici', 'tici'])
def test_cached_ui_lists_only_offer_prebuilts(channel, path, cls, name, hardware):
  env, _ = ui_env(channel)
  offered = []
  def option(branch, *args, **kwargs):
    offered.append(branch)
    return Mock()
  def dialog(title, branches, *args, **kwargs):
    offered.extend(branches)
    return Mock()
  env.update(HARDWARE=Mock(get_device_type=lambda: hardware), TreeNode=option, TreeFolder=Mock(), TreeOptionDialog=Mock(),
             MultiOptionDialog=dialog, BigButton=option, super=lambda: Mock(), is_prebuilt_branch=lambda b, bs: True)
  layout = Mock()
  func = method(UI + path, cls, name, env)
  if name == '__init__':
    func(layout, Mock())
  elif name == '_available_branches':
    offered.extend(func(layout))
  else:
    func(layout)
  assert set(offered) == set(CHANNELS)


def updater_env(channel):
  env, values = ui_env(channel)
  env.update(BASEDIR='/installed', OVERLAY_MERGED='/overlay', SP_BRANCH_MIGRATIONS={}, HARDWARE=Mock(),
             RIVPILOT_PREBUILT_CHANNELS=CHANNELS, run=Mock(return_value='\n'.join(f'{"a" * 40}\trefs/heads/{b}' for b in BRANCHES)),
             setup_git_options=Mock(), cloudlog=Mock(), re=re, subprocess=subprocess, defaultdict=defaultdict)
  return env, values


def test_updater_filters_remote_branches(channel):
  env, _ = updater_env(channel)
  updater = Mock(branches=defaultdict(str), target_branch=channel.channel)
  method('openpilot/system/updated/updated.py', 'Updater', 'check_for_update', env)(updater)
  assert set(updater.branches) == set(CHANNELS)


@pytest.mark.parametrize('target', ['main', 'fix/example', 'dependabot/example', None, *CHANNELS])
def test_updater_rejects_stale_source_target(channel, target):
  env, values = updater_env(channel)
  values['UpdaterTargetBranch'] = target
  updater = Mock(params=env['ui_state'].params, get_branch=lambda path: channel.channel)
  actual = method('openpilot/system/updated/updated.py', 'Updater', 'target_branch', env)(updater)
  assert actual == (target if target in CHANNELS else channel.channel)


def test_source_channel_retains_choices_and_quickboot(monkeypatch, tmp_path):
  metadata = version.build_metadata_from_dict({'channel': 'my-source'})
  monkeypatch.setattr(version, 'get_build_metadata', lambda: metadata)
  env, _ = ui_env(metadata)
  marker = tmp_path / 'prebuilt'
  marker.touch()
  env.update(PREBUILT_PATH=str(marker), Path=Path)
  method(UI + 'sunnypilot/layouts/settings/developer.py', 'DeveloperLayoutSP', '_on_prebuilt_toggled', env)(False)
  assert not marker.exists()
  env['ui_state'].params.put_bool.assert_called_with('QuickBootToggle', False)
  branches = method(UI + 'mici/layouts/settings/branch_selector.py', 'BranchSelectorMici', '_available_branches', env)(Mock())
  assert branches == BRANCHES


@pytest.mark.parametrize('branches', [BRANCHES, []])
def test_updater_publishes_only_prebuilts_even_with_stale_cache(channel, branches, tmp_path):
  env, values = updater_env(channel)
  for key in ('UptimeOnroad', 'RouteCount', 'LastUpdateUptimeOnroad', 'LastUpdateRouteCount'):
    values[key] = 0
  env.update(BASEDIR=str(tmp_path / 'installed'), FINALIZED=str(tmp_path / 'finalized'),
             datetime=datetime, set_offroad_alert=Mock(), parse_release_notes=Mock())
  updater = Mock(params=env['ui_state'].params, branches=dict.fromkeys(branches, 'a' * 40),
                 update_available=False, update_ready=False, target_branch=channel.channel)
  method('openpilot/system/updated/updated.py', 'Updater', 'set_params', env)(updater, False, 0, None)
  expected = ','.join(b for b in branches if b in CHANNELS)
  updater.params.put.assert_any_call('UpdaterAvailableBranches', expected, block=True)


def test_prebuilt_policy_reads_metadata_once_per_process(monkeypatch):
  metadata = Mock(return_value=version.build_metadata_from_dict({'channel': 'rivpilot'}))
  monkeypatch.setattr(version, 'get_build_metadata', metadata)
  for _ in range(60):
    assert version.is_rivpilot_prebuilt()
  metadata.assert_called_once_with()


@pytest.fixture
def failing_git_channel(monkeypatch):
  # Use the real upstream cached helper, including its cached-empty behavior.
  from openpilot.common import git
  git.get_short_branch.cache_clear()
  run = Mock(return_value='')
  monkeypatch.setattr(git, 'run_cmd_default', run)
  monkeypatch.setattr(version, 'get_short_branch', git.get_short_branch, raising=False)
  monkeypatch.setattr(version, 'get_build_metadata',
                      lambda: version.build_metadata_from_dict({'channel': git.get_short_branch(version.BASEDIR)}))
  clock = Mock(return_value=100.0)
  monkeypatch.setattr(version, 'time', SimpleNamespace(monotonic=clock))
  yield run, clock
  git.get_short_branch.cache_clear()


@pytest.mark.parametrize('channel_name', [*CHANNELS, 'my-source'])
def test_guard_recovers_from_cached_empty_git_channel(failing_git_channel, channel_name):
  run, clock = failing_git_channel
  assert version.is_rivpilot_prebuilt()  # Fail closed during the initial failure.
  assert run.call_count == 2  # One cached lookup, then one uncached attempt.
  run.return_value = channel_name
  clock.return_value = 104.99
  assert version.is_rivpilot_prebuilt()
  assert run.call_count == 2
  clock.return_value = 105.0
  assert version.is_rivpilot_prebuilt() == (channel_name in CHANNELS)
  assert run.call_count == 3
  # Success is cached, even beyond the retry period. Upstream's empty cache is untouched.
  for now in (110.0, 1000.0):
    clock.return_value = now
    assert version.is_rivpilot_prebuilt() == (channel_name in CHANNELS)
  assert run.call_count == 3
  assert version.get_short_branch(version.BASEDIR) == ''
  assert run.call_count == 3


def test_persistent_git_failure_stays_protected_and_rate_limited(failing_git_channel, tmp_path):
  run, clock = failing_git_channel
  marker = tmp_path / 'prebuilt'
  marker.touch()
  env, _ = ui_env(version.build_metadata_from_dict({'channel': ''}))
  env.update(PREBUILT_PATH=str(marker), Path=Path)
  callback = method(UI + 'sunnypilot/layouts/settings/developer.py', 'DeveloperLayoutSP', '_on_prebuilt_toggled', env)
  for frame in range(1200):  # 20 seconds at 60 FPS; no sleeps or timing-sensitive assertions.
    clock.return_value = 100.0 + frame / 60
    assert version.is_rivpilot_prebuilt()
    assert version.available_update_branches(BRANCHES) == list(CHANNELS)
    callback(False)
  assert marker.is_file()
  assert run.call_count == 5  # Initial cached miss + attempts at 100, 105, 110, 115.


@pytest.mark.parametrize('error', [OSError('unreadable metadata'), ValueError('invalid metadata')])
def test_metadata_errors_retry_without_disabling_guards(monkeypatch, error):
  metadata = Mock(side_effect=error)
  monkeypatch.setattr(version, 'get_build_metadata', metadata)
  clock = Mock(return_value=100.0)
  monkeypatch.setattr(version, 'time', SimpleNamespace(monotonic=clock))
  for _ in range(60):
    assert version.is_rivpilot_prebuilt()
  metadata.assert_called_once_with()
  clock.return_value = 105.0
  assert version.is_rivpilot_prebuilt()
  assert metadata.call_count == 2
  metadata.side_effect = None
  metadata.return_value = version.build_metadata_from_dict({'channel': 'rivpilot'})
  clock.return_value = 110.0
  assert version.is_rivpilot_prebuilt()
  assert metadata.call_count == 3
  clock.return_value = 120.0
  assert version.is_rivpilot_prebuilt()
  assert metadata.call_count == 3
