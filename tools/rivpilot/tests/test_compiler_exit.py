"""Exit teardown must not look like unreadable live memory or hide an RSS spike."""
import json
import os
import resource
from pathlib import Path
from types import SimpleNamespace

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
  monkeypatch.setattr(p.subprocess, 'Popen', lambda *a, **k: Process())
  monkeypatch.setattr(p, 'check_space', lambda *a: None)
  peak = p.COMPILE_MAX_RSS + 1024 if over_budget else 1024
  monkeypatch.setattr(resource, 'getrusage', lambda _: SimpleNamespace(ru_maxrss=peak // 1024))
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
  monkeypatch.setattr(p.subprocess, 'Popen', lambda *a, **k: Process())
  peak = p.COMPILE_MAX_RSS + 1024 if over_budget else p.COMPILE_MAX_RSS
  monkeypatch.setattr(resource, 'getrusage', lambda _: SimpleNamespace(ru_maxrss=peak // 1024))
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
