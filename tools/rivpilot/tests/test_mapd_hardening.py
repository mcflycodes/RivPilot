"""Compiler admission, OOM priority and safe provisioning diagnostics."""
import json
import multiprocessing
from pathlib import Path
import resource
from types import SimpleNamespace

import pytest

from openpilot.common.swaglog import cloudlog
from tools.rivpilot.osm import build as builder, provisioning as p
from .test_control_map_provisioning import (
  LAT, LON, NOW, compile_headroom as compile_headroom, harness as harness,
  real_compile_headroom as real_compile_headroom, source as source,
)


@pytest.mark.parametrize('text,reason', [
  (f'MemAvailable: {p.COMPILE_MAX_RSS // 1024} kB\n', None),
  (f'MemAvailable: {p.COMPILE_MAX_RSS // 1024 - 1} kB\n', 'compile_memory_headroom'),
  ('MemFree: 99999999 kB\n', 'compile_memory_headroom_unknown'),
  ('MemAvailable: invalid kB\n', 'compile_memory_headroom_unknown'),
  ('MemAvailable: 99999999 MB\n', 'compile_memory_headroom_unknown'),
])
@pytest.mark.usefixtures('real_compile_headroom')
def test_compile_headroom_meminfo(monkeypatch, text, reason):
  monkeypatch.setattr(Path, 'read_text', lambda _: text)
  if reason:
    with pytest.raises(p.CompileDeferred, match=reason):
      p.check_compile_headroom()
  else:
    p.check_compile_headroom()


@pytest.mark.usefixtures('real_compile_headroom')
def test_compile_headroom_unreadable(monkeypatch):
  def unreadable(_):
    raise PermissionError
  monkeypatch.setattr(Path, 'read_text', unreadable)
  with pytest.raises(p.CompileDeferred, match='compile_memory_headroom_unknown'):
    p.check_compile_headroom()


def deny_headroom():
  raise p.CompileDeferred('compile_memory_headroom')


@pytest.mark.usefixtures('real_compile_headroom')
def test_headroom_refusal_does_not_download(harness, monkeypatch):
  monkeypatch.setattr(p, 'check_compile_headroom', deny_headroom)
  with pytest.raises(p.CompileDeferred):
    harness.run()
  assert not (harness.root / 'attempt.json').exists()
  assert not (harness.root / 'download.json').exists()
  assert not harness.calls


@pytest.mark.parametrize('onroad', [False, True])
@pytest.mark.usefixtures('real_compile_headroom')
def test_late_headroom_refusal_never_starts_compiler(harness, monkeypatch, onroad):
  calls = []
  allowed = [True]
  def headroom():
    calls.append(True)
    if len(calls) == 2:
      allowed[0] = not onroad
      deny_headroom()
  monkeypatch.setattr(p, 'check_compile_headroom', headroom)
  monkeypatch.setattr(p, 'CompilerProcess', lambda *a, **k: pytest.fail('compiler must not start'))
  with pytest.raises(p.CompileDeferred):
    p.provision(harness.root, LAT, LON, lambda: allowed[0], now=NOW, fetch=harness.fetch, compile_map=p.compile_extract)
  assert len(calls) == 2
  assert not (harness.root / 'attempt.json').exists()  # supervisor owns admission
  assert not (harness.root / 'download.json').exists()
  assert harness.calls  # the download really happened
  assert not (harness.root / 'catalog.json').exists()


@pytest.mark.parametrize('writable', [True, False])
def test_compiler_child_sets_oom_priority_before_build(tmp_path, monkeypatch, writable):
  events = []
  bounds = tmp_path / 'bounds.json'
  bounds.write_text(json.dumps({'bounds': [0, 0, 2, 2]}))
  def write(path, value):
    assert str(path) == '/proc/self/oom_score_adj' and value == '1000'
    if not writable:
      raise PermissionError('oom priority denied')
    events.append('oom')
    return len(value)
  monkeypatch.setattr(Path, 'write_text', write)
  monkeypatch.setattr(resource, 'setrlimit', lambda *a: None)
  monkeypatch.setattr(p.os, 'nice', lambda _: None)
  monkeypatch.setattr(p.sys, 'argv', ['provisioning', '--compile', 'source', 'output', str(bounds)])
  monkeypatch.setattr(builder, 'build', lambda *a, **k: events.append('build'))
  if writable:
    p.main()
    assert events == ['oom', 'build']
  else:
    with pytest.raises(PermissionError):
      p.main()
    assert not events


def test_compiler_metrics_reach_cloudlog_and_stdout(source, tmp_path, monkeypatch, capsys):
  events = []
  monkeypatch.setattr(cloudlog, 'event', lambda name, **fields: events.append({'event': name, **fields}))
  work = tmp_path / 'work'
  work.mkdir()
  (work / 'bounds.json').write_text(json.dumps({'bounds': [0, 0, 2, 2]}))
  p.compile_extract(source, work / 'map.sqlite3', work, lambda: True)
  printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
  assert events == [printed]
  assert printed['event'] == 'control_map_compile_memory'


@pytest.mark.parametrize('failure', ['expected', 'unexpected', 'status', 'alert', 'onroad', 'headroom', 'headroom_unknown'])
def test_worker_logs_failures_without_private_details(tmp_path, monkeypatch, failure):
  from openpilot.common import params
  from openpilot.selfdrive.selfdrived import alertmanager
  from openpilot.sunnypilot.mapd import control_map_manager as manager
  events = []
  monkeypatch.setattr(manager.os, 'setsid', lambda: None)
  monkeypatch.setattr(params, 'Params', lambda: SimpleNamespace(get_bool=lambda _: True))
  monkeypatch.setattr(cloudlog, 'info', lambda fields: events.append(('info', dict(fields))))
  monkeypatch.setattr(cloudlog, 'error', lambda fields: events.append(('error', dict(fields))))
  permission, network, cool = (multiprocessing.Event() for _ in range(3))
  permission.set()
  def provision(*a, **k):
    if failure in ('expected', 'onroad'):
      if failure == 'onroad':
        permission.clear()
      raise p.Unavailable('source_checksum_mismatch')
    if failure in ('headroom', 'headroom_unknown'):
      raise p.CompileDeferred('compile_memory_' + failure)
    if failure == 'unexpected':
      raise RuntimeError('sensitive details')
    return 'ready'
  def publish(*a, **k):
    raise OSError('sensitive details')
  def alert(*a, **k):
    if failure == 'alert':
      raise RuntimeError('sensitive details')
  monkeypatch.setattr(manager, 'provision', provision)
  monkeypatch.setattr(alertmanager, 'set_offroad_alert', alert)
  if failure == 'status':
    monkeypatch.setattr(manager, 'atomic_json', publish)
  if failure in ('status', 'alert'):
    with pytest.raises((OSError, RuntimeError)):
      manager.worker(tmp_path, {'lat': LAT, 'lon': LON}, permission, network, cool)
  else:
    manager.worker(tmp_path, {'lat': LAT, 'lon': LON}, permission, network, cool)
  reason = 'source_checksum_mismatch' if failure in ('expected', 'onroad') else 'OSError' if failure == 'status' else 'RuntimeError'
  if failure in ('headroom', 'headroom_unknown'):
    reason = 'compile_memory_' + failure
  event = 'control_map_status_failed' if failure in ('status', 'alert') else 'control_map_provision_failed'
  deferred = failure in ('headroom', 'headroom_unknown')
  fields = {'event': event, 'reason': reason, **({} if deferred else {'error': True})}
  assert events == [('info' if deferred else 'error', fields)]
  assert 'sensitive details' not in str(events)
  if failure == 'onroad':
    assert not (tmp_path / 'status.json').exists()
