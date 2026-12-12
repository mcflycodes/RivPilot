"""Exit teardown must not look like unreadable live memory or hide an RSS spike."""
import json
import os
from pathlib import Path

import pytest

from tools.rivpilot.osm import provisioning as p
from .test_control_map_provisioning import NOW, compile_headroom as compile_headroom, source as source


@pytest.mark.parametrize('status', ['zombie', 'vanished', 'running'])
@pytest.mark.parametrize('over_budget', [False, True])
def test_exit_memory_race(source, tmp_path, monkeypatch, capsys, status, over_budget):
  calls = []
  class Process:
    pid = 123
    returncode = None
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def poll(self):
      return self.returncode
    def wait(self, timeout=None):
      if timeout is not None and status == 'running':
        raise p.subprocess.TimeoutExpired('compiler', timeout)
      calls.append('wait')
      self.returncode = 0
      return 0
    def kill(self):
      calls.append('kill')
  def read(path, *args, **kwargs):
    assert str(path) == '/proc/123/status'
    if status == 'vanished':
      raise FileNotFoundError
    if status == 'running':
      raise PermissionError
    return 'Name: python\nState: Z (zombie)\n'
  monkeypatch.setattr(Path, 'read_text', read)
  monkeypatch.setattr(p, 'CompilerProcess', lambda *a, **k: Process())
  monkeypatch.setattr(p, 'check_space', lambda *a: None)
  peak = p.COMPILE_MAX_RSS + 1024 if over_budget else 1024
  monkeypatch.setattr(Process, "peak_rss_bytes", peak, raising=False)
  reason = 'compile_memory_unavailable' if status == 'running' else 'compile_memory_budget' if over_budget else None
  if reason:
    with pytest.raises(p.Unavailable, match=reason):
      p.compile_extract(source, tmp_path / 'output', tmp_path, lambda: True)
  else:
    p.compile_extract(source, tmp_path / 'output', tmp_path, lambda: True)
  assert ('kill' in calls) == (status == 'running')
  if status != 'running':
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])['peak_rss_bytes'] == peak


@pytest.mark.parametrize('over_budget', [False, True])
def test_exit_between_samples_checks_final_peak(source, tmp_path, monkeypatch, over_budget):
  class Process:
    pid = 123
    returncode = 0
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def poll(self):
      return 0
  monkeypatch.setattr(p, 'CompilerProcess', lambda *a, **k: Process())
  peak = p.COMPILE_MAX_RSS + 1024 if over_budget else p.COMPILE_MAX_RSS
  monkeypatch.setattr(Process, "peak_rss_bytes", peak, raising=False)
  if over_budget:
    with pytest.raises(p.Unavailable, match='compile_memory_budget'):
      p.compile_extract(source, tmp_path / 'output', tmp_path, lambda: True)
  else:
    p.compile_extract(source, tmp_path / 'output', tmp_path, lambda: True)


def test_real_compiler_sample_aligned_to_zombie(source, tmp_path, monkeypatch, capsys):
  work = tmp_path / 'work'
  work.mkdir()
  (work / 'bounds.json').write_text(json.dumps({'bounds': [0, 0, 2, 2]}))
  read = Path.read_text
  states = []
  def after_exit(path, *args, **kwargs):
    if str(path).startswith('/proc/') and path.name == 'status':
      # Wait for exit without reaping, so this is a real zombie /proc read.
      os.waitid(os.P_PID, int(path.parent.name), os.WEXITED | os.WNOWAIT)
      text = read(path, *args, **kwargs)
      states.append(text)
      return text
    return read(path, *args, **kwargs)
  monkeypatch.setattr(Path, 'read_text', after_exit)
  output = work / 'map.sqlite3'
  p.compile_extract(source, output, work, lambda: True)
  assert states and 'State:\tZ' in states[0] and 'VmRSS:' not in states[0]
  assert p.validate_database(output, NOW) == NOW - 3600
  assert 0 < json.loads(capsys.readouterr().out.strip().splitlines()[-1])['peak_rss_bytes'] <= p.COMPILE_MAX_RSS


@pytest.mark.parametrize('mode', ['third_wait', 'timeout', 'onroad'])
def test_readable_no_mm_teardown_grace(source, tmp_path, monkeypatch, mode):
  clock = [0.]
  waits, killed = [], []
  class Process:
    pid = 123
    returncode = None
    peak_rss_bytes = 1024
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def poll(self):
      return self.returncode
    def wait(self, timeout=None):
      if timeout is None:
        self.returncode = -9
        return -9
      waits.append(timeout)
      clock[0] += timeout
      if mode == 'third_wait' and len(waits) == 3:
        self.returncode = 0
        return 0
      raise p.subprocess.TimeoutExpired('compiler', timeout)
    def kill(self):
      killed.append(True)
  monkeypatch.setattr(p, 'CompilerProcess', lambda *a, **k: Process())
  monkeypatch.setattr(p, 'check_space', lambda *a: None)
  monkeypatch.setattr(p.time, 'monotonic', lambda: clock[0])
  monkeypatch.setattr(Path, 'read_text', lambda _: 'Name: python\nState: R (running)\n')
  def allowed():
    return mode != 'onroad' or not waits
  if mode == 'third_wait':
    p.compile_extract(source, tmp_path / 'output', tmp_path, allowed)
    assert waits == [.25] * 3 and not killed
  else:
    with pytest.raises(p.Unavailable, match='onroad' if mode == 'onroad' else 'compile_memory_unavailable'):
      p.compile_extract(source, tmp_path / 'output', tmp_path, allowed)
    assert waits == [.25] * (1 if mode == 'onroad' else 40)
    assert clock[0] == (.25 if mode == 'onroad' else 10.) and killed == [True]


@pytest.mark.parametrize('reap', ['poll', 'wait', 'signal'])
def test_compiler_wait4_accounts_only_its_pid(monkeypatch, reap):
  import resource
  import signal
  import sys
  seen = []
  wait4 = os.wait4
  def tracked(pid, flags):
    result = wait4(pid, flags)
    if result[0]:
      seen.append((pid, result[2].ru_maxrss * 1024))
    return result
  monkeypatch.setattr(os, 'wait4', tracked)
  monkeypatch.setattr(resource, 'getrusage', lambda _: pytest.fail('aggregate child rusage is forbidden'))
  with p.CompilerProcess([sys.executable, '-c', 'pass']) as process:
    os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
    if reap == 'poll':
      assert process.poll() == 0
    elif reap == 'wait':
      assert process.wait(timeout=.25) == 0
    else:
      process.send_signal(signal.SIGTERM)  # Popen's implicit poll must also use wait4.
    assert process.returncode == 0
    assert seen == [(process.pid, process.peak_rss_bytes)]
    assert process.peak_rss_bytes is not None and process.peak_rss_bytes > 0


def test_external_reaper_cannot_supply_a_zero_rss_peak(source, tmp_path, monkeypatch):
  import sys
  real_process = p.CompilerProcess
  def reaped(*a, **k):
    process = real_process([sys.executable, '-c', 'pass'])
    os.waitpid(process.pid, 0)
    assert process.wait() == 0  # Popen's ECHILD compatibility, not proof of success.
    return process
  monkeypatch.setattr(p, 'CompilerProcess', reaped)
  with pytest.raises(p.Unavailable, match='compile_memory_unavailable'):
    p.compile_extract(source, tmp_path / 'output', tmp_path, lambda: True)
