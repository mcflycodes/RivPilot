"""Synthetic worldwide provisioning contracts. No network, device or private drive data."""
import ast
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import osmium
import pytest

from tools.rivpilot.osm import provisioning as p
from tools.rivpilot.osm.build import build
from tools.rivpilot.osm.lookup import ControlMap, LookupStatus
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import map_corroboration as mc

NOW = 1_700_000_000.
LAT, LON = 1., 1.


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
  monkeypatch.setattr(p.shutil, 'disk_usage', lambda _: SimpleNamespace(free=100 * p.WORK_BUDGET))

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
    assert controls.lookup(LAT, 1.0035, 90, 5).control.kind == 'stop'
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


def test_real_compiler_subprocess(tmp_path, source):
  work = tmp_path / 'work'
  work.mkdir()
  (work / 'bounds.json').write_text(json.dumps({'bounds': [.9, .9, 1.1, 1.1]}))
  output = work / 'controls.sqlite3'
  p.compile_extract(source, output, work, lambda: True)
  assert p.validate_database(output, NOW) == NOW - 3600


@pytest.mark.parametrize('offroad,connected,age', [(False, True, 0), (True, False, 0), (True, True, p.MAX_POSITION_AGE + 1), (True, True, -1)])
def test_supervisor_requires_offroad_network_and_recent_fix(tmp_path, offroad, connected, age):
  from openpilot.sunnypilot.mapd.control_map_manager import Supervisor
  launched = []
  supervisor = Supervisor(tmp_path, factory=lambda **kwargs: launched.append(kwargs))
  supervisor.tick(offroad, connected, {'time': NOW - age}, NOW)
  assert launched == []


def test_supervisor_cancels_process_group_on_ignition_and_network_loss(tmp_path):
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
  assert events == ['start', 'group', 'kill', 'join'] * 2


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
  monkeypatch.setattr(p.shutil, 'disk_usage', lambda _: SimpleNamespace(free=0))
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
