"""Real native Params integration and registration checks for fork-owned consumers."""
import ast
import ctypes
import importlib.util
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from unittest.mock import patch

import capnproto
import json11
import pytest

ROOT = Path(__file__).resolve().parents[3]


def native_compiler():
  command = shlex.split(os.environ.get('CXX', 'c++'))
  if not command or shutil.which(command[0]) is None:
    name = command[0] if command else '<empty CXX>'
    raise RuntimeError(f"Required native Params test: C++ compiler {name!r} not found. "
                       + "Install a C++17 compiler or set CXX to its executable (optional flags allowed); this test cannot be skipped.")
  return command


@pytest.fixture(scope='module')
def native_params(tmp_path_factory):
  """Build the production C store, then load the unchanged Python binding against it.

  Keep this separate from host_env's in-memory fallback, even on build hosts.
  The locked dependency wheels supply schema compiler, headers and json11.
  """
  compiler = native_compiler()
  build = tmp_path_factory.mktemp('native-params')
  generated = build / 'openpilot/cereal/gen/cpp'
  generated.mkdir(parents=True)
  cereal = ROOT / 'openpilot/cereal'
  car = ROOT / 'opendbc_repo/opendbc/car'
  subprocess.run([str(Path(capnproto.BIN_DIR) / 'capnp'), 'compile',
                  f'-o{Path(capnproto.BIN_DIR) / "capnpc-c++"}:{generated}',
                  f'--src-prefix={cereal}', f'--src-prefix={car}', f'-I{car}',
                  f'-I{capnproto.INCLUDE_DIR}',
                  *[str(cereal / f'{name}.capnp') for name in ('log', 'custom', 'deprecated')],
                  str(car / 'car.capnp')], check=True, cwd=ROOT)
  library = build / 'libparams_c.so'
  subprocess.run([*compiler, '-std=c++17', '-shared', '-fPIC', '-pthread',
                  f'-I{build}', f'-I{generated}', f'-I{ROOT}', f'-I{ROOT / "openpilot"}',
                  f'-I{capnproto.INCLUDE_DIR}', f'-I{json11.INCLUDE_DIR}',
                  *[str(ROOT / f'openpilot/common/{name}.cc') for name in ('params_c', 'params', 'util', 'swaglog')],
                  f'-L{json11.LIB_DIR}', '-ljson11', '-o', str(library)], check=True, cwd=ROOT)
  spec = importlib.util.spec_from_file_location('native_params', ROOT / 'openpilot/common/params.py')
  assert spec is not None and spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  native = ctypes.CDLL(str(library))
  with patch.object(ctypes, 'CDLL', return_value=native):
    spec.loader.exec_module(module)
  return module


@pytest.mark.parametrize('started,healthy,offroad', [(False, True, True), (True, True, True),
                                                   (False, False, True), (False, True, False)])
def test_manager_ticks_with_native_params(native_params, tmp_path, monkeypatch, started, healthy, offroad):
  from openpilot.cereal import log, messaging
  from openpilot.common import params
  from openpilot.selfdrive.selfdrived import alertmanager
  from openpilot.sunnypilot.mapd import control_map_manager as manager

  store = native_params.Params(str(tmp_path / 'params'))
  store.put_bool('IsOffroad', offroad, block=True)
  with pytest.raises(native_params.UnknownKeyName):
    store.get_bool('IsOnroad')
  monkeypatch.setattr(params, 'Params', lambda: store)
  monkeypatch.setattr(manager, 'ROOT', tmp_path / 'maps')
  alerts, ticks = [], []
  monkeypatch.setattr(alertmanager, 'set_offroad_alert', lambda *args: alerts.append(args))

  class StopLoop(BaseException):
    pass

  class State:
    updated = {'gpsLocationSP': False}
    def update(self, _):
      if ticks:
        raise StopLoop
    def all_checks(self, services):
      assert services == ['deviceState']
      return healthy
    def __getitem__(self, name):
      device = log.DeviceState.new_message()
      device.started = started
      device.networkMetered = False
      device.networkType = log.DeviceState.NetworkType.wifi
      device.thermalStatus = log.DeviceState.ThermalStatus.ok
      return device

  supervisor = manager.Supervisor(tmp_path / 'maps', version='test-build')
  real_tick = supervisor.tick
  def tick(*args, **kwargs):
    ticks.append(args)
    real_tick(*args, **kwargs)
  monkeypatch.setattr(supervisor, 'tick', tick)
  monkeypatch.setattr(manager, 'Supervisor', lambda _: supervisor)
  monkeypatch.setattr(messaging, 'SubMaster', lambda _: State())
  with pytest.raises(StopLoop):
    manager.main()
  allowed = offroad and healthy and not started
  assert supervisor.permission.is_set() == allowed
  assert ticks[0][0] == allowed
  assert supervisor.cool.is_set()
  assert supervisor.network.is_set()
  assert bool(alerts) == allowed
  if allowed:
    assert 'Checking maps' in alerts[0][2]

  # Exercise the worker's final status publication with the same real Params.
  monkeypatch.setattr(manager.os, 'setsid', lambda: None)
  decisions = []
  def provision(_root, _lat, _lon, permitted, **kwargs):
    decisions.append(permitted())
    return 'ready'
  monkeypatch.setattr(manager, 'provision', provision)
  manager.worker(tmp_path / 'maps', {'lat': 1., 'lon': 1.}, supervisor.permission, supervisor.network, supervisor.cool)
  assert decisions == ([True] if allowed else [])
  assert (tmp_path / 'maps/status.json').exists() == allowed


PARAM_METHODS = {'get', 'get_bool', 'put', 'put_bool', 'put_nonblocking', 'put_bool_nonblocking',
                 'remove', 'get_type', 'get_default_value', 'check_key', 'get_param_path', 'cpp2python'}


def literal_param_keys(source):
  tree = ast.parse(source)
  # Include conventional Params receivers, constructor results,
  # and assignment aliases. Do not confuse a dict returned by Params.get with Params.
  receivers = {ast.unparse(n) for n in ast.walk(tree) if isinstance(n, (ast.Name, ast.Attribute))
               and 'params' in (n.id if isinstance(n, ast.Name) else n.attr).lower()}
  changed = True
  while changed:
    changed = False
    for node in ast.walk(tree):
      if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
        continue
      value = node.value
      constructor = isinstance(value, ast.Call) and ast.unparse(value.func).split('.')[-1] == 'Params'
      if constructor or ast.unparse(value) in receivers:
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
          name = ast.unparse(target)
          if name not in receivers:
            receivers.add(name)
            changed = True
  for node in ast.walk(tree):
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr not in PARAM_METHODS:
      continue
    receiver = node.func.value
    if ast.unparse(receiver) not in receivers and not (isinstance(receiver, ast.Call) and
                                                      ast.unparse(receiver.func).split('.')[-1] == 'Params'):
      continue
    key = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == 'key'), None)
    if isinstance(key, ast.Constant) and isinstance(key.value, (str, bytes)):
      value = key.value.decode() if isinstance(key.value, bytes) else key.value
      if value or node.func.attr != 'get_param_path':
        yield node.lineno, value


def test_rivpilot_param_literals_registered():
  # sunnylinkd's `params` is an RPC argument dictionary, not common.params.Params.
  excluded = ROOT / 'openpilot/sunnypilot/sunnylink/athena/sunnylinkd.py'
  paths = []
  for folder in ('openpilot/sunnypilot', 'openpilot/selfdrive/ui', 'openpilot/selfdrive/controls/lib',
                 'openpilot/selfdrive/car', 'openpilot/common', 'openpilot/system/manager', 'tools/rivpilot',
                 'opendbc_repo/opendbc/car/rivian'):
    paths.extend(p for p in (ROOT / folder).rglob('*.py')
                 if p != excluded and 'tests' not in p.parts and not p.name.startswith('test_'))
  registered = set(re.findall(r'\{"(\w+)",', (ROOT / 'openpilot/common/params_keys.h').read_text()))
  assert 'IsOffroad' in registered
  unknown = [f'{p.relative_to(ROOT)}:{line}: {key}' for p in sorted(paths)
             for line, key in literal_param_keys(p.read_text()) if key not in registered]
  assert not unknown, '\n'.join(unknown)


def test_literal_scanner_covers_params_aliases_and_methods():
  source = '\n'.join(['p = Params()', 'alias = p', 'alias.get(key="BadKeyword")',
                      'Params().get_bool(b"BadBytes")', 'self.params.get("Good").get("dict_key")',
                      *[f'alias.{method}("Bad_{method}")' for method in sorted(PARAM_METHODS)]])
  keys = {key for _, key in literal_param_keys(source)}
  assert keys == {'BadKeyword', 'BadBytes', 'Good', *[f'Bad_{method}' for method in PARAM_METHODS]}


@pytest.mark.parametrize('configured,name', [(None, 'c++'), ('absent-cxx -O0', 'absent-cxx'), ('', '<empty CXX>')])
def test_native_compiler_missing_is_actionable(monkeypatch, configured, name):
  if configured is None:
    monkeypatch.delenv('CXX', raising=False)
  else:
    monkeypatch.setenv('CXX', configured)
  monkeypatch.setattr(shutil, 'which', lambda _: None)
  with pytest.raises(RuntimeError) as error:
    native_compiler()
  assert name in str(error.value) and 'CXX' in str(error.value) and 'cannot be skipped' in str(error.value)


def test_worker_stale_permission_with_native_params(native_params, tmp_path, monkeypatch):
  import multiprocessing
  from openpilot.common import params
  from openpilot.selfdrive.selfdrived import alertmanager
  from openpilot.sunnypilot.mapd import control_map_manager as manager
  store = native_params.Params(str(tmp_path / 'params'))
  store.put_bool('IsOffroad', False, block=True)
  monkeypatch.setattr(params, 'Params', lambda: store)
  monkeypatch.setattr(manager.os, 'setsid', lambda: None)
  def forbidden(*args, **kwargs):
    pytest.fail('stale permission must not provision or publish')
  monkeypatch.setattr(manager, 'provision', forbidden)
  monkeypatch.setattr(manager, 'atomic_json', forbidden)
  monkeypatch.setattr(alertmanager, 'set_offroad_alert', forbidden)
  permission, network, cool = (multiprocessing.Event() for _ in range(3))
  for event in (permission, network, cool):
    event.set()
  root = tmp_path / 'maps'
  manager.worker(root, {'lat': 1., 'lon': 1.}, permission, network, cool)
  assert permission.is_set() and not root.exists()
