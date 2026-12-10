"""Synthetic worldwide provisioning contracts. No network, device or private drive data."""
import ast
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import osmium
import osmium.io
import osmium.osm
import pytest

from tools.rivpilot.osm import provisioning as p
from tools.rivpilot.osm.build import build
from tools.rivpilot.osm.lookup import ControlMap, LookupStatus
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import map_corroboration as mc

NOW = 1_700_000_000.
LAT, LON = 1., 1.


@pytest.fixture
def real_compile_headroom():
  """Opt admission tests into the real headroom check with controlled meminfo."""


@pytest.fixture(autouse=True)
def compile_headroom(monkeypatch, request):
  # Compiler/watchdog tests must not depend on the host's available RAM.
  if 'real_compile_headroom' not in request.fixturenames:
    monkeypatch.setattr(p, 'check_compile_headroom', lambda: None)


def region(ident='local', parent=None, west=0, east=2):
  return {'type': 'Feature', 'properties': {'id': ident, 'parent': parent,
          'urls': {'pbf': f'https://download.geofabrik.de/{ident}-latest.osm.pbf'}},
          'geometry': {'type': 'Polygon', 'coordinates': [[[west, 0], [east, 0], [east, 2], [west, 2], [west, 0]]]}}


@pytest.fixture
def source(tmp_path):
  path = tmp_path / 'fixture.osm.pbf'
  header = osmium.io.Header()
  header.set('osmosis_replication_timestamp', datetime.fromtimestamp(NOW - 3600, UTC).isoformat().replace('+00:00', 'Z'))
  with osmium.SimpleWriter(str(path), header=header) as writer:
    for ident, lon in enumerate((.99, 1., 1.002, 1.004, 1.01), 1):
      writer.add_node(osmium.osm.mutable.Node(id=ident, location=(lon, LAT), tags={'highway': 'stop'} if ident == 4 else {}))
    writer.add_way(osmium.osm.mutable.Way(id=10, nodes=[1, 2, 3, 4, 5], tags={'highway': 'primary'}))
  return path


@pytest.fixture
def harness(tmp_path, source, monkeypatch):
  root = tmp_path / 'cache'
  calls = []
  monkeypatch.setattr(p.os, 'statvfs', lambda _: SimpleNamespace(f_bavail=50 * 1024 ** 3, f_blocks=100 * 1024 ** 3, f_frsize=1))

  def fetch(url, output, limit, allowed):
    p.check_offroad(allowed)
    calls.append(url)
    if url == p.INDEX_URL:
      output.write_text(json.dumps({'features': [region()]}))
    elif url.endswith('.md5'):
      output.write_text(p.digest(source, 'md5') + '  extract.osm.pbf\n')
    else:
      output.write_bytes(source.read_bytes())
    assert output.stat().st_size <= limit

  def compile_map(src, output, work, allowed):
    p.check_offroad(allowed)
    build(src, output, bounds=tuple(p.read_json(work / 'bounds.json')['bounds']), geometry=p.read_json(work / 'bounds.json')['geometry'])

  def run(now=NOW, **kwargs):
    return p.provision(root, LAT, LON, lambda: True, now=now, fetch=fetch, compile_map=compile_map, **kwargs)

  return SimpleNamespace(root=root, fetch=fetch, compile=compile_map, run=run, calls=calls)


def test_cold_install_download_compile_verify_and_cache(harness):
  assert harness.run() == 'ready'
  entries = p.verified_entries(harness.root, NOW)
  assert len(entries) == 1
  entry = entries[0]
  with ControlMap(entry['path']) as controls:
    control = controls.lookup(LAT, 1.0035, 90, 5).control
    assert control is not None and control.kind == 'stop'
    assert controls.next_junctions(10, 1200, True, 10).complete
  assert entry['expires'] == NOW - 3600 + p.MAX_AGE
  calls = list(harness.calls)
  assert harness.run(NOW + 100) == 'ready'
  assert harness.calls == calls
  assert not (harness.root / 'work').exists()


@pytest.mark.parametrize('failure', ['checksum', 'compile', 'schema', 'junction', 'timestamp', 'size'])
def test_failed_update_preserves_previous_catalog(harness, failure, monkeypatch):
  assert harness.run() == 'ready'
  original = (harness.root / 'catalog.json').read_bytes()
  fetch = harness.fetch
  compiler = harness.compile

  def fail_fetch(url, output, limit, allowed):
    fetch(url, output, limit, allowed)
    if failure == 'checksum' and url.endswith('.md5'):
      output.write_text('0' * 32)

  def fail_compile(src, output, work, allowed):
    if failure == 'compile':
      raise p.Unavailable('compile_failed')
    compiler(src, output, work, allowed)
    with sqlite3.connect(output) as db:
      if failure == 'schema':
        db.execute('PRAGMA user_version=1')
      elif failure == 'junction':
        db.execute("UPDATE metadata SET value='0' WHERE key='junction_version'")
      elif failure == 'timestamp':
        db.execute("UPDATE metadata SET value='' WHERE key='replication_timestamp'")
    if failure == 'size':
      monkeypatch.setattr(p, 'MAX_DATABASE', 1)

  with pytest.raises((ValueError, OSError)):
    p.provision(harness.root, LAT, LON, lambda: True, now=NOW + p.REFRESH_AGE, fetch=fail_fetch, compile_map=fail_compile)
  assert (harness.root / 'catalog.json').read_bytes() == original


@pytest.mark.parametrize('failure', ['hash', 'missing', 'manifest_version', 'schema', 'junction', 'source_time', 'future', 'expired', 'unmanifested'])
def test_invalid_snapshot_never_opens(harness, failure):
  harness.run()
  catalog = p.read_json(harness.root / 'catalog.json')
  entry = catalog['regions'][0]
  path = harness.root / (entry['sha256'] + '.sqlite3')
  now = NOW
  if failure == 'hash':
    with path.open('ab') as f:
      f.write(b'corruption')
  elif failure == 'missing':
    path.unlink()
  elif failure == 'manifest_version':
    catalog['version'] = 999
  elif failure == 'schema':
    entry['schema'] = 5
  elif failure == 'junction':
    entry['junction_version'] = '1'
  elif failure == 'source_time':
    entry['source_time'] += 1
  elif failure == 'future':
    now = NOW - 7200
  elif failure == 'expired':
    now = NOW + p.MAX_AGE
  elif failure == 'unmanifested':
    catalog = {}
  (harness.root / 'catalog.json').write_text(json.dumps(catalog))
  assert p.verified_entries(harness.root, now) == []


def test_onroad_attempt_makes_no_files_or_network_calls(harness):
  with pytest.raises(p.Unavailable, match='onroad'):
    p.provision(harness.root, LAT, LON, lambda: False, now=NOW, fetch=harness.fetch)
  assert not harness.root.exists() and not harness.calls


def test_ignition_during_compile_prevents_publication(harness):
  permission = [True]

  def compile_map(*args):
    harness.compile(*args)
    permission[0] = False

  with pytest.raises(p.Unavailable, match='onroad'):
    p.provision(harness.root, LAT, LON, lambda: permission[0], now=NOW, fetch=harness.fetch, compile_map=compile_map)
  assert not (harness.root / 'catalog.json').exists()
  assert not list(harness.root.glob('*.sqlite3'))


def test_atomic_catalog_check_after_fsync(tmp_path):
  target = tmp_path / 'catalog.json'
  target.write_text('{"old":true}')
  calls = [True, False]
  with pytest.raises(p.Unavailable):
    p.atomic_json(target, {'new': True}, lambda: calls.pop(0))
  assert p.read_json(target) == {'old': True}


def test_restart_backoff_and_download_budget(harness):
  def failure(*_args):
    raise p.Unavailable('offline')
  with pytest.raises(p.Unavailable):
    p.provision(harness.root, LAT, LON, lambda: True, now=NOW, fetch=failure)
  assert harness.run(NOW + 1) == 'waiting_retry'
  assert not harness.calls
  assert harness.run(NOW + p.RETRY_DELAY) == 'ready'
  (harness.root / 'catalog.json').unlink()
  (harness.root / 'source.json').unlink()
  assert harness.run(NOW + 2 * p.RETRY_DELAY) == 'waiting_download_budget'


def test_new_window_reuses_source_and_keeps_old_snapshot(harness):
  harness.run()
  assert p.provision(harness.root, 1.5, 1.5, lambda: True, now=NOW + p.RETRY_DELAY,
                     fetch=harness.fetch, compile_map=harness.compile) == 'ready'
  assert len(p.verified_entries(harness.root, NOW + p.RETRY_DELAY)) == 2
  assert sum(url.endswith('.osm.pbf') for url in harness.calls) == 1


def test_region_selection_hierarchy_holes_and_dateline():
  parent, child = region('parent'), region('child', 'parent', .5, 1.5)
  assert p.select_region({'features': [parent, child]}, 1, 1)['id'] == 'child'
  child['geometry']['coordinates'].append([[.9, .9], [1.1, .9], [1.1, 1.1], [.9, 1.1], [.9, .9]])
  assert p.select_region({'features': [parent, child]}, 1, 1)['id'] == 'parent'
  crossing = {'type': 'Polygon', 'coordinates': [[[179, 0], [-179, 0], [-179, 2], [179, 2], [179, 0]]]}
  assert p.contains(crossing, 1, 179.5) and p.contains(crossing, 1, -179.5)
  with pytest.raises(p.Unavailable):
    p.select_region({'features': [parent]}, 80, 80)


@pytest.mark.parametrize('url', ['http://download.geofabrik.de/x', 'https://evil.test/x', 'https://download.geofabrik.de@evil.test/x'])
def test_source_origin_restricted(url):
  with pytest.raises(p.Unavailable):
    p.safe_url(url)


def test_source_checksums_and_stream_budget(tmp_path, monkeypatch):
  class Response:
    url = p.INDEX_URL
    headers = {}
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def read(self, _):
      return b'x' * 20
  monkeypatch.setattr(p, 'urlopen', lambda *_, **__: Response())
  with pytest.raises(p.Unavailable, match='size_budget'):
    p.download(p.INDEX_URL, tmp_path / 'download', 10, lambda: True)


def test_compilation_window_cannot_clear_outside_or_junction_boundary(tmp_path, source):
  output = tmp_path / 'bounded.sqlite3'
  build(source, output, bounds=(.999, .999, 1.003, 1.001))
  with ControlMap(output) as controls:
    assert controls.lookup(LAT, 1.0035, 90, 5).status is LookupStatus.NO_COVERAGE
    assert not controls.next_junctions(10, 1200, True, 10).complete
    assert controls.lookup(LAT, 1.0025, 90, 20, lookahead_m=200).status is not LookupStatus.CLEAR_MAPPED_ROAD


def test_runtime_expiration_immediately_drops_previous_clear(harness, monkeypatch):
  harness.run()
  entry, = p.verified_entries(harness.root, NOW)
  wall = [NOW]
  monkeypatch.setattr(mc.time, 'time', lambda: wall[0])
  lookup = mc.open_lookup([entry['path']], expirations={entry['path']: entry['expires']})
  corroboration = mc.MapCorroboration(lookup=lookup, start_thread=False, clock=lambda: 10.)
  corroboration.submit(LAT, LON, 90, 3, 1, 1, True, 10.)
  corroboration.step()
  assert corroboration.evidence().kind is mc.MapEvidence.CLEAR
  wall[0] = entry['expires']
  corroboration.step()
  assert corroboration.evidence().kind is mc.MapEvidence.UNKNOWN
  assert corroboration.evidence().status == 'map_expired'


def test_default_runtime_ignores_manual_unverified_database(tmp_path, source, monkeypatch):
  build(source, tmp_path / 'manual.sqlite3')
  monkeypatch.setattr(mc, 'OSM_CONTROLS_DIR', tmp_path)
  assert mc.directory_opener(tmp_path)() is None


def test_visible_unknown_independent_of_model_request():
  path = Path('openpilot/selfdrive/ui/sunnypilot/onroad/model_speed_button.py')
  fn = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'model_map_unknown')
  scope = {}
  exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), scope)
  combined = SimpleNamespace(enabled=True, mapEvidence='unknown', modelControls=False)
  sm = {'longitudinalPlanSP': SimpleNamespace(combinedSpeed=combined)}
  assert scope['model_map_unknown'](sm, True, True)
  combined.mapEvidence = 'clear'
  assert not scope['model_map_unknown'](sm, True, True)
  combined.mapEvidence = 'unknown'
  assert not scope['model_map_unknown'](sm, False, True)
  assert not scope['model_map_unknown'](sm, True, False)
  combined.enabled = False
  assert not scope['model_map_unknown'](sm, True, True)


def test_real_compiler_subprocess(tmp_path, source, monkeypatch):
  # The tiny synthetic compiler run must also work on small free CI runners.
  # Production reserve enforcement is exercised separately with filesystem stats.
  monkeypatch.setattr(p.os, 'statvfs', lambda _: SimpleNamespace(f_bavail=20 * 1024 ** 3, f_blocks=40 * 1024 ** 3, f_frsize=1))
  work = tmp_path / 'work'
  work.mkdir()
  (work / 'bounds.json').write_text(json.dumps({'bounds': [.9, .9, 1.1, 1.1]}))
  output = work / 'controls.sqlite3'
  p.compile_extract(source, output, work, lambda: True)
  assert p.validate_database(output, NOW) == NOW - 3600


@pytest.mark.parametrize('offroad,connected,age', [(False, True, 0), (True, True, p.MAX_POSITION_AGE + 1), (True, True, -1)])
def test_supervisor_requires_offroad_network_and_recent_fix(tmp_path, offroad, connected, age):
  from openpilot.sunnypilot.mapd.control_map_manager import Supervisor
  launched = []
  supervisor = Supervisor(tmp_path, factory=lambda **kwargs: launched.append(kwargs))
  supervisor.tick(offroad, connected, {'time': NOW - age}, NOW)
  assert launched == []


def test_supervisor_cancels_process_group_on_ignition_but_not_network_loss(tmp_path):
  from openpilot.sunnypilot.mapd.control_map_manager import Supervisor
  events = []

  class Process:
    pid = 123
    def __init__(self, **kwargs):
      self.permission = kwargs['args'][2]
      self.live = False
    def start(self):
      assert self.permission.is_set()
      self.live = True
      events.append('start')
    def is_alive(self):
      return self.live
    def kill(self):
      assert not self.permission.is_set()
      self.live = False
      events.append('kill')
    def join(self):
      events.append('join')

  supervisor = Supervisor(tmp_path, factory=Process, kill_group=lambda *_: events.append('group'))
  supervisor.tick(True, True, {'time': NOW}, NOW)
  supervisor.tick(False, True, {'time': NOW}, NOW + 1)
  assert events == ['start', 'group', 'kill', 'join']
  supervisor.tick(True, True, {'time': NOW}, NOW + 2)
  supervisor.tick(True, False, {'time': NOW}, NOW + 3)
  assert events == ['start', 'group', 'kill', 'join', 'start']
  assert supervisor.permission.is_set() and not supervisor.network.is_set()


def test_region_cache_eviction_and_staging_cleanup(harness, monkeypatch):
  monkeypatch.setattr(p, 'MAX_REGIONS', 1)
  harness.run()
  old, = p.verified_entries(harness.root, NOW)
  (harness.root / ('0' * 64 + '.sqlite3')).write_bytes(b'not published')
  assert p.provision(harness.root, 1.5, 1.5, lambda: True, now=NOW + p.RETRY_DELAY,
                     fetch=harness.fetch, compile_map=harness.compile) == 'ready'
  assert len(p.verified_entries(harness.root, NOW + p.RETRY_DELAY)) == 1
  assert not old['path'].exists() and not (harness.root / ('0' * 64 + '.sqlite3')).exists()
  assert len(list(harness.root.glob('*.sqlite3'))) == 1


def test_insufficient_space_prevents_network(harness, monkeypatch):
  monkeypatch.setattr(p.os, 'statvfs', lambda _: SimpleNamespace(f_bavail=0, f_blocks=100, f_frsize=1))
  with pytest.raises(p.Unavailable, match='space'):
    harness.run()
  assert harness.calls == []


def test_extract_polygon_boundary_and_hole_cannot_clear(tmp_path, source):
  geometry = {'type': 'Polygon', 'coordinates': [
    [[.9, .9], [1.003, .9], [1.003, 1.1], [.9, 1.1], [.9, .9]],
    [[.9995, .9995], [1.0015, .9995], [1.0015, 1.0015], [.9995, 1.0015], [.9995, .9995]],
  ]}
  output = tmp_path / 'polygon.sqlite3'
  build(source, output, bounds=(.9, .9, 1.1, 1.1), geometry=geometry)
  with ControlMap(output) as controls:
    assert controls.lookup(LAT, 1., 90, 5).status is LookupStatus.NO_COVERAGE
    assert controls.lookup(LAT, 1.0035, 90, 5).status is LookupStatus.NO_COVERAGE
    assert not controls.next_junctions(10, 1200, True, 10).complete


def test_small_independent_region_beats_large_deep_overlap():
  small = region('small', None, .99, 1.01)
  parent = region('parent')
  deep = region('deep', 'parent', .5, 1.5)
  assert p.select_region({'features': [parent, deep, small]}, 1, 1)['id'] == 'small'


def test_crossing_extract_boundary_inside_cached_window_requests_new_region(harness):
  def fetch(url, output, limit, allowed):
    harness.fetch(url, output, limit, allowed)
    if url == p.INDEX_URL:
      output.write_text(json.dumps({'features': [region('left', west=0, east=1.1), region('right', west=1.1, east=2)]}))
  assert p.provision(harness.root, LAT, LON, lambda: True, now=NOW, fetch=fetch, compile_map=harness.compile) == 'ready'
  old, = p.verified_entries(harness.root, NOW)
  assert old['bounds'][0] < 1.2 < old['bounds'][2]
  assert p.provision(harness.root, LAT, 1.2, lambda: True, now=NOW + p.DAY, fetch=fetch, compile_map=harness.compile) == 'ready'
  assert any(entry['id'].startswith('right:') for entry in p.verified_entries(harness.root, NOW + p.DAY))
  assert sum(url.endswith('.osm.pbf') for url in harness.calls) == 2


@pytest.mark.parametrize('reclaimable', [True, False])
def test_established_device_admission(harness, monkeypatch, reclaimable):
  from openpilot.system.loggerd import deleter
  logs = harness.root.parent / 'logs'
  logs.mkdir()
  segment = logs / 'synthetic--0'
  segment.mkdir()
  (segment / 'rlog').write_bytes(b'x' * 65536)
  monkeypatch.setattr(deleter.Paths, 'log_root', lambda: str(logs))
  # Scale the safety margin to exercise real allocated log bytes without large fixtures.
  monkeypatch.setattr(p, 'MIN_FREE', 1024)
  monkeypatch.setattr(p, 'MIB', 1024)
  if not reclaimable:
    (segment / 'rlog.lock').touch()
  monkeypatch.setattr(p.os, 'statvfs', lambda _: SimpleNamespace(f_bavail=10 * 1024 ** 3, f_blocks=100 * 1024 ** 3, f_frsize=1))
  if reclaimable:
    assert harness.run() == 'ready'
  else:
    with pytest.raises(p.Unavailable, match='log_reserve'):
      harness.run()
    assert not harness.calls


def test_reclaimable_excludes_preserved_locked_and_special_dirs(tmp_path, monkeypatch):
  from openpilot.system.loggerd import deleter
  monkeypatch.setattr(deleter.Paths, 'log_root', lambda: str(tmp_path))
  for name in ['route--0', 'route--1', 'route--2', 'route--3', 'route--4', 'boot', 'crash']:
    directory = tmp_path / name
    directory.mkdir()
    (directory / 'rlog').write_bytes(b'x' * 4096)
  monkeypatch.setattr(deleter, 'has_preserve_xattr', lambda name: name == 'route--2')
  (tmp_path / 'route--3' / 'rlog.lock').touch()
  assert p.reclaimable_logs(tmp_path) == (tmp_path / 'route--4' / 'rlog').stat().st_blocks * 512


def test_download_admission_uses_real_source_and_chunk_guard(tmp_path, monkeypatch):
  payload = b'x' * 40
  class Response:
    url = 'https://download.geofabrik.de/local.osm.pbf'
    headers = {'Content-Length': str(len(payload))}
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def read(self, _):
      return payload
  monkeypatch.setattr(p, 'urlopen', lambda *_, **__: Response())
  admissions = []
  monkeypatch.setattr(p, 'check_capacity', lambda _, growth: admissions.append(growth), raising=False)
  monkeypatch.setattr(p.os, 'statvfs', lambda _: SimpleNamespace(f_bavail=5 * 1024 ** 3 + p.MIN_FREE + 39, f_blocks=100 * 1024 ** 3, f_frsize=1))
  with pytest.raises(p.Unavailable, match='log_reserve'):
    p.download(Response.url, tmp_path / 'download', p.MAX_SOURCE, lambda: True)
  assert admissions == [len(payload) + max(16 * p.MIB, 2 * len(payload))]
  assert (tmp_path / 'download').stat().st_size == 0


def test_download_checks_log_reserve_before_writing(tmp_path, monkeypatch):
  class Response:
    url = p.INDEX_URL
    headers = {}
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def read(self, _):
      return b'x' * 20
  monkeypatch.setattr(p, 'urlopen', lambda *_, **__: Response())
  monkeypatch.setattr(p.os, 'statvfs', lambda _: SimpleNamespace(f_bavail=5 * 1024 ** 3, f_blocks=40 * 1024 ** 3, f_frsize=1))
  with pytest.raises(p.Unavailable, match='log_reserve'):
    p.download(p.INDEX_URL, tmp_path / 'download', 100, lambda: True)
  assert (tmp_path / 'download').stat().st_size == 0


@pytest.mark.parametrize('retain', [True, False])
def test_large_source_removed_after_successful_compile(harness, monkeypatch, retain):
  monkeypatch.setattr(p, 'RETAIN_SOURCE', p.MAX_SOURCE if retain else 1)
  assert harness.run() == 'ready'
  assert (harness.root / 'source.osm.pbf').exists() is retain
  assert len(p.verified_entries(harness.root, NOW)) == 1


def test_parked_edge_position_compiles_overlapping_window(harness):
  harness.run()
  entry, = p.verified_entries(harness.root, NOW)
  near_edge = entry['bounds'][2] - .05
  assert p.provision(harness.root, LAT, near_edge, lambda: True, now=NOW + p.RETRY_DELAY,
                     fetch=harness.fetch, compile_map=harness.compile) == 'ready'
  entries = p.verified_entries(harness.root, NOW + p.RETRY_DELAY)
  assert len(entries) == 2
  assert any(e['bounds'][0] + .125 <= near_edge <= e['bounds'][2] - .125 for e in entries)
  assert sum(url.endswith('.osm.pbf') for url in harness.calls) == 1


def test_checking_maps_only_without_verified_position_coverage(harness):
  assert not p.covers_position(harness.root, {'lat': LAT, 'lon': LON}, NOW)
  harness.run()
  assert p.covers_position(harness.root, {'lat': LAT, 'lon': LON}, NOW)
  assert not p.covers_position(harness.root, {'lat': 1.3, 'lon': 1.3}, NOW)  # rectangle alone is not coverage
  assert not p.covers_position(harness.root, {'lat': LAT, 'lon': LON}, NOW + p.MAX_AGE)
  assert not p.covers_position(harness.root, {}, NOW)


def test_supervisor_cleans_killed_staging_without_network_fix_or_retry(tmp_path):
  from openpilot.sunnypilot.mapd.control_map_manager import Supervisor
  class Process:
    pid = 123
    def __init__(self, **_):
      self.live = False
    def start(self):
      self.live = True
    def is_alive(self):
      return self.live
    def kill(self):
      self.live = False
    def join(self):
      pass
  supervisor = Supervisor(tmp_path, factory=Process, kill_group=lambda *_: None)
  supervisor.tick(True, True, {'time': NOW}, NOW)
  work = tmp_path / 'work'
  work.mkdir()
  (work / 'partial').write_bytes(b'partial compile')
  supervisor.tick(True, True, {'time': NOW}, NOW + 1)
  assert work.exists()  # live worker owns it
  supervisor.tick(False, True, {}, NOW + 2)
  assert work.exists()  # never clean onroad
  supervisor.last_attempt = NOW + 3
  supervisor.tick(True, False, {}, NOW + 3)
  assert not work.exists()  # SIGKILL skipped finally, cleanup does not require a retry


def test_worker_cached_compile_survives_network_loss_and_writes_status(harness, monkeypatch):
  import multiprocessing
  from openpilot.common import params
  from openpilot.selfdrive.selfdrived import alertmanager
  from openpilot.sunnypilot.mapd import control_map_manager as manager
  harness.run()
  alerts = []
  monkeypatch.setattr(manager.os, 'setsid', lambda: None)
  monkeypatch.setattr(params, 'Params', lambda: SimpleNamespace(get_bool=lambda k: k == 'IsOffroad'))
  monkeypatch.setattr(alertmanager, 'set_offroad_alert', lambda *args: alerts.append(args))
  monkeypatch.setattr(manager.time, 'time', lambda: NOW + p.RETRY_DELAY)
  monkeypatch.setattr(manager, 'compile_extract', lambda *args, cool: harness.compile(*args))
  monkeypatch.setattr(manager, 'download', lambda *_: pytest.fail('cached compile must not need network'))
  permission, network, cool = (multiprocessing.Event() for _ in range(3))
  permission.set()
  cool.set()
  manager.worker(harness.root, {'lat': 1.5, 'lon': 1.5}, permission, network, cool)
  assert p.read_json(harness.root / 'status.json')['status'] == 'ready'
  assert alerts[-1][1] is False
  assert len(p.verified_entries(harness.root, NOW + p.RETRY_DELAY)) == 2


def test_expired_window_excluded_while_another_remains_fresh(harness, monkeypatch):
  from tools.rivpilot.osm import lookup as lookup_module
  harness.run()
  p.provision(harness.root, 1.5, 1.5, lambda: True, now=NOW + p.RETRY_DELAY, fetch=harness.fetch, compile_map=harness.compile)
  entries = p.verified_entries(harness.root, NOW + p.RETRY_DELAY)
  paths = [e['path'] for e in entries]
  wall = [NOW]
  monkeypatch.setattr(mc.time, 'time', lambda: wall[0])
  seen = []
  real = lookup_module.lookup_across
  def capture(maps, *args, **kwargs):
    seen.append(list(maps))
    return real(maps, *args, **kwargs)
  monkeypatch.setattr(lookup_module, 'lookup_across', capture)
  lookup = mc.open_lookup(paths, expirations={paths[0]: NOW + 10, paths[1]: NOW + 100})
  assert lookup is not None
  sample = mc.GpsSample(LAT, LON, 90, 3, 1)
  lookup(sample)
  wall[0] += 10
  lookup(sample)
  assert len(seen[0]) == 2 and seen[1] == [seen[0][1]]
  # Keep the ordinary control lookup alive after one window expires, too.


def test_compiler_excludes_thermal_pause_from_active_clock(tmp_path, monkeypatch):
  import signal
  work = tmp_path / 'work'
  work.mkdir()
  (tmp_path / 'source').write_bytes(b'source')
  clock = iter([0, 1, 8000, 9000])
  monkeypatch.setattr(p.time, 'monotonic', lambda: next(clock))
  signals = []
  temperatures = iter([False, False, True])
  polls = iter([None, None, None, 0, 0])
  class Process:
    pid = 123
    returncode = 0
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def poll(self):
      return next(polls)
    def send_signal(self, sig):
      signals.append(sig)
    def kill(self):
      pass
    def wait(self):
      pass
  monkeypatch.setattr(p.resource, 'getrusage', lambda _: SimpleNamespace(ru_maxrss=0))
  monkeypatch.setattr(p.subprocess, 'Popen', lambda *_, **__: Process())
  monkeypatch.setattr(p, 'compiler_memory', lambda _: (100 * p.MIB, 200 * p.MIB))
  monkeypatch.setattr(p.time, 'sleep', lambda _: None)
  growth = []
  monkeypatch.setattr(p, 'check_space', lambda _, remaining=0: growth.append(remaining))
  p.compile_extract(tmp_path / 'source', work / 'output', work, lambda: True, cool=lambda: next(temperatures))
  assert signals == [signal.SIGSTOP, signal.SIGCONT]
  assert growth == [p.MAX_DATABASE] * 3


@pytest.mark.parametrize('offroad', [True, False])
def test_worker_missing_data_cannot_download_without_permission(tmp_path, monkeypatch, offroad):
  import multiprocessing
  from openpilot.common import params
  from openpilot.selfdrive.selfdrived import alertmanager
  from openpilot.sunnypilot.mapd import control_map_manager as manager
  alerts = []
  monkeypatch.setattr(manager.os, 'setsid', lambda: None)
  monkeypatch.setattr(params, 'Params', lambda: SimpleNamespace(get_bool=lambda k: offroad if k == 'IsOffroad' else not offroad))
  monkeypatch.setattr(alertmanager, 'set_offroad_alert', lambda *args: alerts.append(args))
  monkeypatch.setattr(p, 'check_space', lambda *_: None)
  monkeypatch.setattr(p, 'urlopen', lambda *_: pytest.fail('no network or offroad permission'))
  permission, network, cool = (multiprocessing.Event() for _ in range(3))
  permission.set()
  cool.set()
  manager.worker(tmp_path, {'lat': LAT, 'lon': LON}, permission, network, cool)
  if offroad:
    assert p.read_json(tmp_path / 'status.json')['status'] == 'onroad_or_state_unavailable'
    assert alerts[-1][1] is True
  else:
    assert not (tmp_path / 'status.json').exists() and not alerts
  assert not (tmp_path / 'catalog.json').exists()


def test_compiler_aborts_before_spending_logger_reserve(tmp_path, monkeypatch):
  work = tmp_path / 'work'
  work.mkdir()
  (tmp_path / 'source').write_bytes(b'source')
  events = []
  class Process:
    pid = 123
    returncode = None
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def poll(self):
      return None
    def kill(self):
      events.append('kill')
    def wait(self):
      events.append('wait')
  monkeypatch.setattr(p.resource, 'getrusage', lambda _: SimpleNamespace(ru_maxrss=0))
  monkeypatch.setattr(p.subprocess, 'Popen', lambda *_, **__: Process())
  monkeypatch.setattr(p, 'compiler_memory', lambda _: (100 * p.MIB, 200 * p.MIB))
  monkeypatch.setattr(p.os, 'statvfs', lambda _: SimpleNamespace(f_bavail=5 * 1024 ** 3 + p.MIN_FREE, f_blocks=100 * 1024 ** 3, f_frsize=1))
  with pytest.raises(p.Unavailable, match='log_reserve'):
    p.compile_extract(tmp_path / 'source', work / 'output', work, lambda: True)
  assert events == ['kill', 'wait']


@pytest.mark.parametrize('fresh_doubt', [False, True])
def test_expired_overlapping_window_cannot_vote_on_junction_clearance(tmp_path, monkeypatch, fresh_doubt):
  from tools.rivpilot.osm.junction_route import JunctionRoute
  from tools.rivpilot.osm.testing import position
  from .test_combined_junction import corridor
  fresh = corridor(tmp_path, cross='unknown' if fresh_doubt else 'stop')
  old = tmp_path / 'old.sqlite3'
  old.write_bytes(fresh.read_bytes())
  # Both windows cover the exact same road. The old window denies clearance
  # while fresh, but must stop voting exactly at its source-age expiration.
  for path, stamp in ((old, NOW + 10 - p.MAX_AGE), (fresh, NOW - 60)):
    with sqlite3.connect(path) as db:
      db.execute("UPDATE metadata SET value=? WHERE key='replication_timestamp'", (datetime.fromtimestamp(stamp, UTC).isoformat(),))
      if path == old:
        db.execute('UPDATE junction SET forward_priority=0, backward_priority=0')
  wall = [NOW]
  monkeypatch.setattr(mc.time, 'time', lambda: wall[0])
  calls, covered = [], []
  real_covers = JunctionRoute.covers_position
  def covers(route, *args):
    covered.append(Path(route.map._db.execute('PRAGMA database_list').fetchone()[2]))
    return real_covers(route, *args)
  monkeypatch.setattr(JunctionRoute, 'covers_position', covers)
  real_clear = JunctionRoute.clear
  def clear(route, *args, **kwargs):
    calls.append(Path(route.map._db.execute('PRAGMA database_list').fetchone()[2]))
    return real_clear(route, *args, **kwargs)
  monkeypatch.setattr(JunctionRoute, 'clear', clear)
  lookup = mc.open_lookup([old, fresh], expirations={old: NOW + 10, fresh: NOW - 60 + p.MAX_AGE})
  assert lookup is not None
  sample = mc.GpsSample(*position(75), 90., 10., 10.)
  initial = lookup(sample)
  assert initial.kind is mc.MapEvidence.CLEAR and not initial.junction_clear
  assert old in calls  # a fresh doubtful overlap still vetoes
  calls.clear()
  covered.clear()
  wall[0] += 10
  evidence = lookup(sample)
  assert evidence.kind is mc.MapEvidence.CLEAR
  assert evidence.junction_clear is (not fresh_doubt)
  assert calls == [fresh] and covered == [fresh]
  gate = mc.MapCorroboration(lookup=lookup, start_thread=False, clock=lambda: 10.)
  gate.submit(*position(75), 90., 10., 1., 1., True, 10.)
  gate.step()
  assert gate.evidence().junction_clear is (not fresh_doubt)
  wall[0] = NOW - 60 + p.MAX_AGE
  calls.clear()
  covered.clear()
  gate.step()
  assert gate.evidence().kind is mc.MapEvidence.UNKNOWN
  assert gate.evidence().status == 'map_expired'
  assert not gate.evidence().junction_clear and not calls and not covered



@pytest.mark.parametrize('lost_status', ['map_expired', 'no_coverage'])
def test_guard_clearance_revoked_when_map_proof_is_lost(monkeypatch, lost_status):
  from dataclasses import replace
  from .test_combined_r12 import ClosedLoop
  r = ClosedLoop(monkeypatch, mc.MapEvidence.CLEAR)
  status = ['clear_mapped_road']
  def lookup(sample):
    return mc.Evidence(mc.MapEvidence.CLEAR if status[0] == 'clear_mapped_road' else mc.MapEvidence.UNKNOWN,
                       status=status[0], highway='motorway', horizon_m=1000., mono_time=sample.mono_time)
  maps = mc.MapCorroboration(lookup=lookup, start_thread=False, clock=lambda: r.t)
  r.p.combined_speed.map = maps
  def feed(sm, now):
    maps.submit(LAT, LON, 90., sm['carState'].vEgo, 1., 1., True, now)
    maps.step()
    return True
  monkeypatch.setattr(r.p.combined_speed, '_feed_gps', feed)
  r.source['radarState'].leadOne.present = False
  r.source['modelV2'].action.desiredAcceleration = 0.
  for _ in range(3):
    r.advance()
  assert r.p.combined_speed.inputs.guard_clearance
  r.p.guard = replace(r.p.guard, recover=True, recovery=True)
  status[0] = lost_status
  r.advance()
  evidence = r.p.combined_speed.evidence
  assert evidence.kind is mc.MapEvidence.UNKNOWN and evidence.status == lost_status
  assert not evidence.junction_clear
  assert not r.p.combined_speed.inputs.guard_clearance
  assert not r.p.guard.recover


def test_cached_source_admission_uses_actual_size(harness, monkeypatch):
  harness.run()
  sizes = []
  monkeypatch.setattr(p, 'check_capacity', lambda _, growth: sizes.append(growth))
  source_size = (harness.root / 'source.osm.pbf').stat().st_size
  assert p.provision(harness.root, LAT, 1.3, lambda: True, now=NOW + p.DAY,
                     fetch=harness.fetch, compile_map=harness.compile) == 'ready'
  assert sizes[-1] == max(16 * p.MIB, 2 * source_size)
  assert sizes[-1] < p.WORK_BUDGET


def test_compiler_active_clock_still_expires(tmp_path, monkeypatch):
  source = tmp_path / 'source'
  source.write_bytes(b'source')
  ticks = iter([0, 7201])
  monkeypatch.setattr(p.time, 'monotonic', lambda: next(ticks))
  monkeypatch.setattr(p, 'check_space', lambda *_: None)
  killed = []
  class Process:
    pid = 123
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def poll(self):
      return None
    def kill(self):
      killed.append(True)
    def wait(self):
      pass
  monkeypatch.setattr(p.resource, 'getrusage', lambda _: SimpleNamespace(ru_maxrss=0))
  monkeypatch.setattr(p.subprocess, 'Popen', lambda *_, **__: Process())
  monkeypatch.setattr(p, 'compiler_memory', lambda _: (100 * p.MIB, 200 * p.MIB))
  with pytest.raises(p.Unavailable, match='compile_resource_budget'):
    p.compile_extract(source, tmp_path / 'output', tmp_path, lambda: True)
  assert killed == [True]


def test_real_compiler_with_production_memory_limits(source, tmp_path, capsys):
  work = tmp_path / 'work'
  work.mkdir()
  (work / 'bounds.json').write_text(json.dumps({'bounds': [0., 0., 2., 2.]}))
  output = work / 'controls.sqlite3'
  p.compile_extract(source, output, work, lambda: True)
  assert p.validate_database(output, NOW) == NOW - 3600
  reference = tmp_path / 'reference.sqlite3'
  build(source, reference, location_index='sparse_file_array', bounds=(0., 0., 2., 2.))
  assert p.digest(output) == p.digest(reference)  # index storage must not change map contents
  metrics = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
  assert 0 < metrics['peak_rss_bytes'] <= p.COMPILE_MAX_RSS
  # A child can exit before any /proc sample; only RSS has a final kernel measurement.
  assert 0 <= metrics['peak_virtual_bytes'] <= p.COMPILE_MAX_AS


@pytest.mark.parametrize('unreadable', [False, True])
def test_compiler_memory_watchdog_aborts(source, tmp_path, monkeypatch, capsys, unreadable):
  killed = []
  class Process:
    pid = 123
    def __enter__(self):
      return self
    def __exit__(self, *_):
      pass
    def poll(self):
      return None
    def kill(self):
      killed.append('kill')
    def wait(self, timeout=None):
      if timeout is not None:
        raise p.subprocess.TimeoutExpired('compiler', timeout)
      killed.append('wait')
  def memory(_):
    if unreadable:
      raise p.Unavailable('compile_memory_unavailable')
    return p.COMPILE_MAX_RSS + 1, p.COMPILE_MAX_AS - 1
  monkeypatch.setattr(p.resource, 'getrusage', lambda _: SimpleNamespace(ru_maxrss=0))
  monkeypatch.setattr(p.subprocess, 'Popen', lambda *_, **__: Process())
  monkeypatch.setattr(p, 'compiler_memory', memory)
  monkeypatch.setattr(p, 'check_space', lambda *_: None)
  with pytest.raises(p.Unavailable, match='compile_memory_unavailable' if unreadable else 'compile_memory_budget'):
    p.compile_extract(source, tmp_path / 'output', tmp_path, lambda: True)
  assert killed == ['kill', 'wait']
  assert not (tmp_path / 'output').exists()
  metrics = json.loads(capsys.readouterr().out.strip())
  assert metrics['peak_rss_bytes'] == (0 if unreadable else p.COMPILE_MAX_RSS + 1)


def test_compiler_memory_reads_kernel_high_water_marks(monkeypatch):
  monkeypatch.setattr(Path, 'read_text', lambda _: 'Name: python\nVmRSS: 100 kB\nVmHWM: 200 kB\nVmPeak: 300 kB\n')
  assert p.compiler_memory(123) == (200 * 1024, 300 * 1024)
  monkeypatch.setattr(Path, 'read_text', lambda _: 'Name: python\n')
  with pytest.raises(p.Unavailable, match='compile_memory_unavailable'):
    p.compiler_memory(123)
