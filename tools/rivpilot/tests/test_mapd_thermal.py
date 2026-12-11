"""Real cereal enums and bounded cumulative compiler thermal pauses."""
import signal

import pytest

from openpilot.cereal import log
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.mapd import control_map_manager as manager
from tools.rivpilot.osm import provisioning as p
from .test_control_map_provisioning import NOW, compile_headroom as compile_headroom, harness as harness, source as source


@pytest.mark.parametrize('value', list(log.DeviceState.ThermalStatus.schema.enumerants.values()))
def test_thermal_gate_real_schema(value):
  device = log.DeviceState.new_message()
  device.thermalStatus = value
  expected = value in (log.DeviceState.ThermalStatus.ok, log.DeviceState.ThermalStatus.warmDEPRECATED)
  assert manager.compiler_cool(device.as_reader()) == expected


@pytest.mark.parametrize('value', list(log.DeviceState.NetworkType.schema.enumerants.values()))
@pytest.mark.parametrize('metered', [False, True])
def test_network_gate_real_schema(value, metered):
  device = log.DeviceState.new_message()
  device.networkType = value
  device.networkMetered = metered
  assert manager.download_connected(device.as_reader()) == (not metered and value != log.DeviceState.NetworkType.none)


def test_unknown_wire_enums_fail_closed():
  device = log.DeviceState.new_message()
  device.thermalStatus = 65535
  device.networkType = 65535
  assert not manager.compiler_cool(device.as_reader())
  assert not manager.download_connected(device.as_reader())


@pytest.mark.parametrize('intermittent', [False, True])
def test_cumulative_thermal_timeout(source, tmp_path, monkeypatch, intermittent):
  clock = [0.]
  signals, events, killed = [], [], []
  class Process:
    pid = 123
    returncode = None
    peak_rss_bytes = 0
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def poll(self):
      return self.returncode
    def send_signal(self, sig):
      signals.append(sig)
    def kill(self):
      killed.append(True)
    def wait(self):
      self.returncode = -9
  def sleep(_):
    clock[0] += p.COMPILE_MAX_PAUSE / 2
  # Two pauses separated by a cool period must still consume one total budget.
  temperatures = iter([False, True, False]) if intermittent else None
  monkeypatch.setattr(p, 'CompilerProcess', lambda *a, **k: Process())
  monkeypatch.setattr(p, 'compiler_memory', lambda _: (1024, 2048))
  monkeypatch.setattr(p, 'check_space', lambda *a: None)
  monkeypatch.setattr(p.time, 'monotonic', lambda: clock[0])
  monkeypatch.setattr(p.time, 'sleep', sleep)
  monkeypatch.setattr(cloudlog, 'event', lambda name, **fields: events.append((name, fields)))
  with pytest.raises(p.Unavailable, match='compile_thermal_timeout'):
    p.compile_extract(source, tmp_path / 'output', tmp_path, lambda: True,
                      cool=lambda: next(temperatures) if temperatures is not None else False)
  assert killed == [True]
  assert signals == ([signal.SIGSTOP, signal.SIGCONT, signal.SIGSTOP] if intermittent else [signal.SIGSTOP])
  assert events[0] == ('control_map_compile_thermal_timeout', {
    'paused_seconds': p.COMPILE_MAX_PAUSE, 'pause_limit_seconds': p.COMPILE_MAX_PAUSE, 'error': True,
  })


def test_thermal_failure_reuses_source_after_retry(harness):
  def timeout(*a):
    raise p.Unavailable('compile_thermal_timeout')
  with pytest.raises(p.Unavailable, match='compile_thermal_timeout'):
    p.provision(harness.root, 1., 1., lambda: True, now=NOW, fetch=harness.fetch, compile_map=timeout)
  cached = (harness.root / 'source.osm.pbf').read_bytes()
  download_lock = p.read_json(harness.root / 'download.json')
  assert 'source_time' not in p.read_json(harness.root / 'source.json')
  harness.calls.clear()
  assert harness.run(NOW + p.RETRY_DELAY - 1) == 'waiting_retry'
  assert not harness.calls
  assert harness.run(NOW + p.RETRY_DELAY) == 'ready'
  assert len(harness.calls) == 1 and harness.calls[0].endswith('.md5')
  assert (harness.root / 'source.osm.pbf').read_bytes() == cached
  assert p.read_json(harness.root / 'download.json') == download_lock
  assert p.read_json(harness.root / 'attempt.json')['after'] == NOW + 2 * p.RETRY_DELAY
