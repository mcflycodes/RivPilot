"""Park-session admission survives reboot; updates reset consecutive failures."""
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
  with pytest.raises(RuntimeError, match='simulated reboot'):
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


def test_corrupt_session_state_fails_closed(rig):
  (rig.root / 'park-session.json').write_text('not json')
  with pytest.raises(p.Unavailable, match='map_attempt_state_unavailable'):
    rig.tick(rig.supervisor())
  assert not rig.calls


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
