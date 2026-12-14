"""Park-session admission survives reboot; updates reset consecutive failures."""
import errno
from types import SimpleNamespace

import pytest

from openpilot.sunnypilot.mapd import control_map_manager as m
from tools.rivpilot.osm.attempts import Attempts, BLOCKED
from tools.rivpilot.osm import provisioning as p


@pytest.fixture
def rig(tmp_path, monkeypatch):
  from openpilot.common import params
  from openpilot.selfdrive.selfdrived import alertmanager
  parked = [True]
  alerts, calls = [], []
  result = ['offline']
  monkeypatch.setattr(params, 'Params', lambda: SimpleNamespace(get_bool=lambda key: parked[0] if key == 'IsOffroad' else False))
  monkeypatch.setattr(m.os, 'setsid', lambda: None)
  monkeypatch.setattr(alertmanager, 'set_offroad_alert', lambda *args: alerts.append(args))
  def provision(*args, **kwargs):
    assert parked[0] and args[3]()
    calls.append(True)
    if result[0] != 'ready':
      raise p.Unavailable(result[0])
    return 'ready'
  monkeypatch.setattr(m, 'provision', provision)
  class Process:
    pid = 123
    def __init__(self, target, args, **kwargs):
      self.target, self.args = target, args
    def start(self):
      self.target(*self.args)
    def is_alive(self):
      return False
    def join(self):
      pass
  def supervisor(version='v1'):
    return m.Supervisor(tmp_path, factory=Process, version=version)
  def tick(s, *, offroad=True, onroad=False, connected=True, now=100.):
    parked[0] = offroad
    s.tick(offroad, connected, {'lat': 1., 'lon': 1., 'time': now}, now, onroad=onroad)
  return SimpleNamespace(root=tmp_path, calls=calls, alerts=alerts, result=result, supervisor=supervisor, tick=tick)


def test_reboot_and_elapsed_time_do_not_retry_same_park(rig):
  rig.tick(rig.supervisor())
  session = p.read_json(rig.root / 'park-session.json')['id']
  rig.tick(rig.supervisor(), now=10000000.)
  assert len(rig.calls) == 1
  assert p.read_json(rig.root / 'park-session.json')['id'] == session
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 1


def test_new_park_survives_reboot_between_onroad_and_offroad(rig):
  s = rig.supervisor()
  rig.tick(s)
  first = p.read_json(rig.root / 'park-session.json')['id']
  rig.tick(s, offroad=False, onroad=True)
  rig.tick(rig.supervisor())
  assert len(rig.calls) == 2
  assert p.read_json(rig.root / 'park-session.json')['id'] != first


def test_stale_state_does_not_create_a_new_park(rig):
  s = rig.supervisor()
  rig.tick(s)
  rig.tick(s, offroad=False)  # unhealthy deviceState, not a confirmed drive
  rig.tick(rig.supervisor())
  assert len(rig.calls) == 1


def test_three_failures_block_across_parks_and_reboots(rig):
  for _ in range(5):
    s = rig.supervisor()
    rig.tick(s, offroad=False, onroad=True)
    rig.tick(s)
  assert len(rig.calls) == 3
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 3
  assert p.read_json(rig.root / 'status.json')['status'] == BLOCKED
  assert rig.alerts[-1] == ('Offroad_ControlMapUnknown', True, BLOCKED)


def test_software_update_resets_marker_and_failure_counter(rig):
  for _ in range(3):
    s = rig.supervisor()
    rig.tick(s, offroad=False, onroad=True)
    rig.tick(s)
  rig.result[0] = 'ready'
  rig.tick(rig.supervisor(version='v2'))  # same park; fixed software may try once
  state = p.read_json(rig.root / 'attempt.json')
  assert len(rig.calls) == 4 and state['version'] == 'v2' and state['failures'] == 0
  rig.tick(rig.supervisor(version='v2'))
  assert len(rig.calls) == 4


def test_success_resets_consecutive_failures_but_not_session_marker(rig):
  s = rig.supervisor()
  rig.tick(s)
  rig.tick(s, offroad=False, onroad=True)
  rig.result[0] = 'ready'
  rig.tick(s)
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 0
  rig.tick(rig.supervisor())
  assert len(rig.calls) == 2
  rig.result[0] = 'source_download_failed'
  rig.tick(s, offroad=False, onroad=True)
  rig.tick(s)
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 1


def test_build4_timed_lock_is_migrated_on_first_attempt(rig):
  p.atomic_json(rig.root / 'attempt.json', {'after': 10**12}, lambda: True)
  p.atomic_json(rig.root / 'download.json', {'after': 10**12}, lambda: True)
  rig.tick(rig.supervisor())
  state = p.read_json(rig.root / 'attempt.json')
  assert len(rig.calls) == 1 and 'after' not in state and state['failures'] == 1


def test_crash_before_worker_runs_cannot_retry_after_reboot(rig):
  class Crash:
    def __init__(self, **kwargs):
      pass
    def start(self):
      raise RuntimeError('simulated reboot')
  s = m.Supervisor(rig.root, factory=Crash, version='v1')
  rig.tick(s)
  rig.tick(rig.supervisor())
  assert not rig.calls
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 1


def test_disconnected_does_not_consume_session_attempt(rig):
  s = rig.supervisor()
  rig.tick(s, connected=False)
  assert not (rig.root / 'attempt.json').exists()
  rig.tick(s)
  assert len(rig.calls) == 1


def test_stale_worker_cannot_reset_new_attempt(rig):
  rig.tick(rig.supervisor())
  old = p.read_json(rig.root / 'attempt.json')
  rig.tick(rig.supervisor(version='v2'))
  with pytest.raises(p.Unavailable, match='map_attempt_changed'):
    Attempts(rig.root, 'v1').finish(old['token'], 'ready', lambda: True)
  assert p.read_json(rig.root / 'attempt.json')['version'] == 'v2'


@pytest.mark.parametrize('filename', ['park-session.json', 'attempt.json'])
@pytest.mark.parametrize('content', ['not json', '{"invalid":true}', '{"version":"v1","onroad":5,"failures":-1}'])
@pytest.mark.parametrize('offroad', [True, False])
def test_corrupt_state_never_escapes_and_update_clears_block(rig, filename, content, offroad):
  (rig.root / filename).write_text(content)
  s = rig.supervisor()
  rig.tick(s, offroad=offroad, onroad=not offroad)
  assert not rig.calls
  rig.tick(s)  # repair is only allowed parked
  assert not rig.calls
  state = p.read_json(rig.root / 'attempt.json')
  assert state['failures'] == 3 and state['version'] == 'v1'
  assert rig.alerts[-1][2] == 'map state unreadable'
  rig.tick(rig.supervisor())
  assert not rig.calls
  rig.tick(rig.supervisor('v2'))
  assert len(rig.calls) == 1


@pytest.mark.parametrize('offroad', [True, False])
@pytest.mark.parametrize('operation', ['read', 'write'])
def test_state_oserror_never_escapes_or_starts_worker(rig, monkeypatch, offroad, operation):
  from pathlib import Path
  from tools.rivpilot.osm import attempts
  def fail(*args, **kwargs):
    raise OSError('unavailable disk')
  if operation == 'read':
    monkeypatch.setattr(Path, 'read_text', fail)
  else:
    monkeypatch.setattr(attempts, 'atomic_json', fail)
  s = rig.supervisor()
  for _ in range(3):
    rig.tick(s, offroad=offroad, onroad=not offroad)
  assert not rig.calls
  if offroad:
    assert rig.alerts[-1][2] == 'Map setup temporarily unavailable; will retry next parked session'


@pytest.mark.parametrize('offroad', [True, False])
@pytest.mark.parametrize('discovery', [False, True])
def test_unknown_version_is_ineligible_without_crashing(rig, monkeypatch, offroad, discovery):
  def fail():
    raise RuntimeError('missing build stamp')
  monkeypatch.setattr(m, 'installed_version', fail)
  s = rig.supervisor(None if discovery else '')
  rig.tick(s, offroad=offroad, onroad=not offroad)
  assert not rig.calls
  if offroad:
    assert rig.alerts[-1][2] == 'map software version unknown'


@pytest.mark.parametrize('write_fails', [False, True])
def test_driving_session_bookkeeping_has_no_per_tick_io(rig, monkeypatch, write_fails):
  from tools.rivpilot.osm import attempts
  s = rig.supervisor()
  rig.tick(s, connected=False)
  writes = []
  original = attempts.atomic_json
  def write(*args):
    writes.append(args[0])
    if write_fails:
      raise OSError('read-only disk')
    return original(*args)
  monkeypatch.setattr(attempts, 'atomic_json', write)
  monkeypatch.setattr(attempts, 'load_state', lambda *_: pytest.fail('driving state read'))
  for _ in range(10):
    rig.tick(s, offroad=False, onroad=True)
  assert writes == [rig.root / 'park-session.json']


@pytest.mark.parametrize('reboot', [False, True])
def test_ignition_refund_is_token_checked_and_not_persisted_onroad(rig, reboot):
  class Running:
    pid = 123
    alive = True
    def __init__(self, **kwargs):
      pass
    def start(self):
      pass
    def is_alive(self):
      return self.alive
    def kill(self):
      self.alive = False
    def join(self):
      pass
  s = m.Supervisor(rig.root, factory=Running, version='v1', kill_group=lambda *_: None)
  rig.tick(s)
  rig.tick(s, offroad=False, onroad=True)
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 1
  if reboot:
    s = rig.supervisor()
  rig.tick(s, connected=False)
  assert p.read_json(rig.root / 'attempt.json')['failures'] == int(reboot)
  rig.tick(s, connected=False)
  assert p.read_json(rig.root / 'attempt.json')['failures'] == int(reboot)


def test_stale_refund_cannot_change_new_token(rig):
  rig.tick(rig.supervisor())
  old = p.read_json(rig.root / 'attempt.json')['token']
  rig.tick(rig.supervisor('v2'))
  before = p.read_json(rig.root / 'attempt.json')
  Attempts(rig.root, 'v1').refund(old, 'ignition', lambda: True)
  assert p.read_json(rig.root / 'attempt.json') == before


def test_memory_floor_deferral_refunds_strike_but_consumes_park(rig, monkeypatch):
  def defer(*args, **kwargs):
    raise p.CompileDeferred('compile_memory_headroom')
  monkeypatch.setattr(m, 'provision', defer)
  s = rig.supervisor()
  rig.tick(s)
  state = p.read_json(rig.root / 'attempt.json')
  assert state['failures'] == 0 and state['status'] == 'compile_memory_headroom'
  rig.tick(rig.supervisor())
  assert p.read_json(rig.root / 'attempt.json') == state


@pytest.mark.parametrize('head,stamp,expected', [('a' * 40, 'b' * 40, 'a' * 40), ('', 'b' * 40, 'b' * 40), ('', '', None)])
def test_installed_version_uses_head_or_build_stamp(monkeypatch, head, stamp, expected):
  from openpilot.common import git, version
  monkeypatch.setattr(git, 'get_commit', lambda _: head)
  monkeypatch.setattr(version, 'get_build_metadata', lambda: SimpleNamespace(openpilot=SimpleNamespace(git_commit=stamp)))
  if expected is None:
    with pytest.raises(p.Unavailable, match='map_software_version_unknown'):
      m.installed_version()
  else:
    assert m.installed_version() == expected


def test_main_loop_logs_map_error_and_continues(rig, monkeypatch):
  from openpilot.cereal import messaging
  class StopLoop(BaseException):
    pass
  calls, errors = [], []
  class State:
    def update(self, _):
      calls.append(True)
      if len(calls) == 3:
        raise StopLoop
    def __getitem__(self, _):
      raise OSError('map input unavailable')
  monkeypatch.setattr(m, 'ROOT', rig.root)
  supervisor = rig.supervisor()
  supervisor.permission.set()
  monkeypatch.setattr(m, 'Supervisor', lambda _: supervisor)
  monkeypatch.setattr(messaging, 'SubMaster', lambda _: State())
  monkeypatch.setattr(m, 'log_map_error', lambda exc: errors.append(exc))
  monkeypatch.setattr(m.time, 'sleep', lambda _: None)
  with pytest.raises(StopLoop):
    m.main()
  assert len(errors) == 2 and len(calls) == 3
  assert not supervisor.permission.is_set() and not rig.calls


def test_fork_enomem_skips_park_then_retries(rig):
  import errno
  s = rig.supervisor()
  factory = s.factory
  launches = []
  class NoMemory:
    def __init__(self, **kwargs):
      pass
    def start(self):
      launches.append(True)
      raise OSError(errno.ENOMEM, 'fork')
  s.factory = NoMemory
  rig.tick(s)
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 0
  assert rig.alerts[-1][2] == 'Map setup temporarily unavailable; will retry next parked session'
  s.factory = factory
  for _ in range(3):
    rig.tick(s)
  rig.tick(rig.supervisor())  # the consumed reservation survives reboot
  assert len(launches) == 1 and not rig.calls
  rig.tick(s, offroad=False, onroad=True)
  rig.tick(s)
  assert len(rig.calls) == 1
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 1


def test_drive_start_enospc_retries_next_park_without_driving_io(rig, monkeypatch):
  import errno
  from tools.rivpilot.osm import attempts
  s = rig.supervisor()
  rig.tick(s)
  original = attempts.atomic_json
  writes = []
  def fail_once(path, *args):
    if path.name == 'park-session.json':
      writes.append(path)
      if len(writes) == 1:
        raise OSError(errno.ENOSPC, 'session write')
    return original(path, *args)
  monkeypatch.setattr(attempts, 'atomic_json', fail_once)
  for _ in range(10):
    rig.tick(s, offroad=False, onroad=True)
  assert len(writes) == 1 and len(rig.calls) == 1
  rig.tick(s)
  assert len(rig.calls) == 2
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 2
  assert all(alert[2] != 'map state unreadable' for alert in rig.alerts)


def test_state_read_eio_skips_park_then_recovers(rig, monkeypatch):
  import errno
  from tools.rivpilot.osm import attempts
  original = attempts.load_state
  reads = []
  def fail_once(path):
    reads.append(path)
    if len(reads) == 1:
      raise OSError(errno.EIO, 'session read')
    return original(path)
  monkeypatch.setattr(attempts, 'load_state', fail_once)
  s = rig.supervisor()
  for _ in range(3):
    rig.tick(s)
  assert len(reads) == 1 and not rig.calls
  for _ in range(10):
    rig.tick(s, offroad=False, onroad=True)
  assert len(reads) == 1
  rig.tick(s)
  assert len(rig.calls) == 1
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 1


def test_position_write_failure_does_not_bypass_ignition_kill_or_refund(rig, monkeypatch):
  from openpilot.cereal import log, messaging
  from openpilot.common import params
  class StopLoop(BaseException):
    pass
  killed, errors, writes = [], [], []
  class Running:
    pid = 123
    alive = True
    def __init__(self, **kwargs):
      pass
    def start(self):
      pass
    def is_alive(self):
      return self.alive
    def kill(self):
      self.alive = False
      killed.append('worker')
    def join(self):
      pass
  s = m.Supervisor(rig.root, factory=Running, version='v1', kill_group=lambda *_: killed.append('group'))
  rig.tick(s)  # a running attempt whose ignition cancellation must be refunded
  step = [-1]
  class State:
    updated = {'gpsLocationSP': True}
    valid = {'gpsLocationSP': True}
    def update(self, _):
      step[0] += 1
      if step[0] == 3:
        raise StopLoop
    def all_checks(self, _):
      return True
    def __getitem__(self, name):
      if name == 'gpsLocationSP':
        return SimpleNamespace(hasFix=True, latitude=1., longitude=1., horizontalAccuracy=1.)
      device = log.DeviceState.new_message()
      device.started = step[0] < 2
      device.networkType = log.DeviceState.NetworkType.none  # don't start another worker after refund
      device.thermalStatus = log.DeviceState.ThermalStatus.ok
      return device
  original = m.atomic_json
  def write(path, *args):
    if path.name == 'position.json':
      writes.append(path)
      raise OSError('position storage unavailable')
    return original(path, *args)
  monkeypatch.setattr(m, 'atomic_json', write)
  monkeypatch.setattr(m, 'ROOT', rig.root)
  monkeypatch.setattr(m, 'Supervisor', lambda _: s)
  monkeypatch.setattr(params, 'Params', lambda: SimpleNamespace(get_bool=lambda _: step[0] == 2))
  monkeypatch.setattr(messaging, 'SubMaster', lambda _: State())
  monkeypatch.setattr(m.time, 'time', lambda: 1000. + step[0] * 61.)
  monkeypatch.setattr(m.time, 'sleep', lambda _: None)
  monkeypatch.setattr(m, 'log_map_error', lambda exc: errors.append(exc))
  with pytest.raises(StopLoop):
    m.main()
  assert len(writes) == 3 and len(errors) == 3
  assert killed == ['group', 'worker']
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 0


@pytest.mark.parametrize('error_number', [errno.ENOSPC, errno.EIO], ids=['ENOSPC', 'EIO'])
def test_failed_ignition_refund_is_attempted_once_per_park(rig, monkeypatch, error_number):
  from tools.rivpilot.osm import attempts
  class Running:
    pid = 123
    alive = True
    def __init__(self, **kwargs):
      pass
    def start(self):
      pass
    def is_alive(self):
      return self.alive
    def kill(self):
      self.alive = False
    def join(self):
      pass
  s = m.Supervisor(rig.root, factory=Running, version='v1', kill_group=lambda *_: None)
  rig.tick(s)
  rig.tick(s, offroad=False, onroad=True)
  assert s.refund_token is not None
  writes, errors = [], []
  original = attempts.atomic_json
  def fail_refund(path, *args):
    if path.name == 'attempt.json':
      writes.append(path)
      raise OSError(error_number, 'refund unavailable')
    return original(path, *args)
  monkeypatch.setattr(attempts, 'atomic_json', fail_refund)
  monkeypatch.setattr(m, 'log_map_error', errors.append)
  for _ in range(20):
    rig.tick(s)
  assert len(writes) == 1 and len(errors) == 1
  assert s.refund_token is None and s.skip_park
  assert p.read_json(rig.root / 'attempt.json')['failures'] == 1


def test_non_io_error_does_not_clear_park_skip(rig, monkeypatch):
  s = rig.supervisor()
  s.skip_park = True
  def fail(*args, **kwargs):
    raise RuntimeError('later error')
  monkeypatch.setattr(s, '_tick', fail)
  rig.tick(s)
  assert s.skip_park and not rig.calls


def test_recursive_json_is_corrupt_state(rig):
  from tools.rivpilot.osm.attempts import CorruptState, load_state
  path = rig.root / 'attempt.json'
  path.write_text('[' * 10000 + ']' * 10000)
  with pytest.raises(CorruptState) as caught:
    load_state(path)
  assert isinstance(caught.value.__cause__, RecursionError)
