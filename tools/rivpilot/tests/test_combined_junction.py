"""Synthetic junction proof and planner replay; no recorded locations or driving data."""
import json
import math
import sqlite3
import zlib
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from .test_combined_speed import arb, inputs, mc, run
from .test_combined_audit import rig, trajectory
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC
from tools.rivpilot.osm.junction_route import JunctionRoute, MAX_MAP_AGE_S
from tools.rivpilot.osm.junctions import JUNCTION_SCHEMA, JUNCTION_VERSION
from tools.rivpilot.osm.lookup import CELL, ControlMap, EDGE_RECORD, E7, local_xy
from tools.rivpilot.osm.testing import _xy, build_road_db, position


def corridor(tmp_path, *, split=False, cross='stop', control=None, highway='primary', length=400):
  path = build_road_db(tmp_path / 'map.sqlite3', length=length, control_east=200)
  with sqlite3.connect(path) as db:
    db.execute('DELETE FROM control')
    db.execute('DELETE FROM control_way')
    db.execute('UPDATE way SET highway=?, name=?, ref=?', (highway, 'Synthetic', 'S1'))
    db.executescript(JUNCTION_SCHEMA)
    db.executemany('INSERT INTO metadata VALUES (?, ?)', [('junction_version', JUNCTION_VERSION),
      ('replication_timestamp', datetime.now(UTC).isoformat())])
    # Retain the entire synthetic road, as the production compiler does.
    full_tiles = {}
    for i in range(int(length / 50)):
      ax, ay = _xy(i * 50)
      bx, by = _xy((i + 1) * 50)
      record = (i + 1, 1, i + 1, i + 2, ax, ay, bx, by, 3, 1, 1)
      for cell in {(ax // CELL, ay // CELL), (bx // CELL, by // CELL)}:
        full_tiles.setdefault(cell, []).append(record)
    db.executemany('INSERT OR REPLACE INTO tile VALUES (?, ?, ?)',
                   ((x, y, zlib.compress(b''.join(EDGE_RECORD.pack(*r) for r in records))) for (x, y), records in full_tiles.items()))
    edges = {}
    tiles = list(db.execute('SELECT x,y,data FROM tile WHERE length(data)>0'))
    if split:
      db.execute('INSERT INTO way VALUES (2, ?, ?, ?, 3)', (highway, 'Synthetic', 'S1'))
    for x, y, data in tiles:
      records = []
      for record in EDGE_RECORD.iter_unpack(zlib.decompress(data)):
        record = list(record)
        record[9:] = [1, 1]
        if split and record[0] >= 5:
          record[1] = 2
        edges[record[0]] = record
        records.append(record)
      db.execute('UPDATE tile SET data=? WHERE x=? AND y=?', (zlib.compress(b''.join(EDGE_RECORD.pack(*r) for r in records)), x, y))
    along = {}
    lengths = {}
    for record in sorted(edges.values()):
      ident, way, a, b, ax, ay, bx, by, *_ = record
      start = lengths.get(way, 0.)
      length = math.hypot(*local_xy(bx / E7, by / E7, ax / E7, ay / E7))
      along[way, a] = (start, ax, ay)
      along[way, b] = (start + length, bx, by)
      lengths[way] = start + length
    for way, length in lengths.items():
      db.execute('INSERT INTO junction_way VALUES (?, ?, 3, 1, 0)', (way, length))
    count = 0
    if split:
      for way, other in ((1, 2), (2, 1)):
        at, x, y = along[way, 5]
        payload = [[other, highway, True, True, False, False]]
        db.execute('INSERT INTO junction VALUES (?, ?, 5, ?, ?, 0, 0, 0, 0, ?)', (way, at, y, x, json.dumps(payload)))
        count += 1
    if cross is not None:
      way = 2 if split else 1
      at, x, y = along[way, 7]
      known = cross in ('stop', 'give_way')
      payload = [[20, 'residential', True, True, known, False]]
      db.execute('INSERT INTO junction VALUES (?, ?, 7, ?, ?, ?, ?, 0, 0, ?)', (way, at, y, x, known, known, json.dumps(payload)))
      count += 1
    if control:
      _, x, y = along[2 if split else 1, 7]
      db.execute("INSERT INTO control VALUES (7, ?, ?, ?, 'both', NULL, '{}', NULL, NULL)", (y, x, control))
    db.execute("INSERT INTO metadata VALUES ('junction_count', ?)", (str(count),))
  return path


def proof(path, *, east=75., bearing=90., distance=250., now=None):
  with ControlMap(path) as db:
    return JunctionRoute(db).clear(*position(east), bearing, distance, now=datetime.now(UTC).timestamp() if now is None else now)


@pytest.mark.parametrize('split', [False, True])
@pytest.mark.parametrize('cross', ['stop', 'give_way', None])
@pytest.mark.parametrize('highway', ['primary', 'trunk', 'secondary'])
def test_complete_priority_corridor(tmp_path, split, cross, highway):
  assert proof(corridor(tmp_path, split=split, cross=cross, highway=highway))


@pytest.mark.parametrize('split', [False, True])
def test_reverse_priority_corridor(tmp_path, split):
  assert proof(corridor(tmp_path, split=split), east=325., bearing=270.)


@pytest.mark.parametrize('fault', ['signal', 'stop', 'unknown', 'legacy', 'partial', 'corrupt', 'stale', 'future',
                                  'missing_timestamp', 'missing_tables', 'incomplete', 'circular', 'no_geometry', 'outside', 'link', 'residential'])
def test_unsafe_corridor_denies(tmp_path, fault):
  path = corridor(tmp_path, control=fault if fault in ('signal', 'stop') else None,
                  cross='unknown' if fault == 'unknown' else 'stop',
                  highway='primary_link' if fault == 'link' else 'residential' if fault == 'residential' else 'primary')
  statements = {
    'legacy': "DELETE FROM metadata WHERE key='junction_version'",
    'partial': 'DELETE FROM junction',
    'corrupt': "UPDATE junction SET cross_roads='broken'",
    'missing_timestamp': "DELETE FROM metadata WHERE key='replication_timestamp'",
    'incomplete': 'UPDATE junction_way SET complete=0',
    'circular': 'UPDATE junction_way SET circular=1',
    'no_geometry': 'DELETE FROM tile',
  }
  with sqlite3.connect(path) as db:
    if fault in statements:
      db.execute(statements[fault])
    if fault == 'missing_tables':
      db.executescript('DROP TABLE junction; DROP TABLE junction_way;')
  now = datetime.now(UTC).timestamp() + (MAX_MAP_AGE_S + 1 if fault == 'stale' else -60 if fault == 'future' else 0)
  assert not proof(path, distance=500 if fault == 'outside' else 250, now=now)


def test_adapter_requires_doubled_horizon_and_fresh_proof(tmp_path):
  path = corridor(tmp_path)
  lookup = mc.open_lookup([path])
  assert lookup is not None
  evidence = lookup(mc.GpsSample(*position(75), 90., 4., 10.))
  assert evidence.kind is arb.MapEvidence.CLEAR and evidence.junction_clear
  # The base stopping horizon is still clear, but the doubled horizon exceeds coverage.
  assert not lookup(mc.GpsSample(*position(75), 90., 20., 10.)).junction_clear
  gate = mc.MapCorroboration(lookup=lookup, start_thread=False, clock=lambda: 10.)
  gate.submit(*position(75), 90., 4., 1., 1., True, 10.)
  gate.step()
  assert gate.evidence().junction_clear
  gate._lookup = lambda sample: mc.Evidence(arb.MapEvidence.UNKNOWN, status='ambiguous_match', mono_time=sample.mono_time)
  gate.step()
  assert not gate.evidence().junction_clear
  assert not gate.evidence(13.).junction_clear


def drag(**kwargs):
  return replace(inputs(v_ego=22., accel=-.2, plan_v_min=19., evidence=arb.MapEvidence.CLEAR),
                 junction_clear=True, **kwargs)


def test_priority_releases_previously_admitted_drag_and_revokes_immediately():
  state = arb.SpeedArbiter()
  assert run(state, replace(drag(), map_evidence=arb.MapEvidence.UNKNOWN, junction_clear=False), 50).model_controls_speed
  assert not run(state, drag(), arb.EXIT_CLEAR_FRAMES).model_controls_speed
  assert not state.update(replace(drag(), junction_clear=False)).model_controls_speed


@pytest.mark.parametrize('change', [{'model_should_stop': True}, {'plan_v_min': 0.}, {'model_accel': -2.},
                                  {'fcw': True}, {'lead_reason': True}, {'lead_stopped_close': True},
                                  {'model_valid': False}, {'longitudinal_valid': False}, {'plan_valid': False},
                                  {'map_evidence': arb.MapEvidence.CONTROL_AHEAD}, {'map_evidence': arb.MapEvidence.UNKNOWN}])
def test_priority_never_releases_safety_countercase(change):
  state = arb.SpeedArbiter()
  run(state, replace(drag(), map_evidence=arb.MapEvidence.UNKNOWN, junction_clear=False), 50)
  assert run(state, replace(drag(), **change), 50).model_controls_speed


@pytest.mark.parametrize('scenario', ['green_through', 'red', 'stop', 'unknown_junction', 'missing_data'])
def test_synthetic_planner_replay(monkeypatch, tmp_path, scenario):
  r = rig(monkeypatch, v=22.)
  r.p.mpc = DeterministicMPC(2.)
  if scenario == 'missing_data':
    evidence = mc.UNKNOWN
  else:
    path = corridor(tmp_path, length=2400, split=True,
                    cross='unknown' if scenario == 'unknown_junction' else 'stop',
                    control='signal' if scenario == 'red' else 'stop' if scenario == 'stop' else None)
    lookup = mc.open_lookup([path])
    assert lookup is not None
    evidence = lookup(mc.GpsSample(*position(75), 90., 22., 10.))
  r.p.combined_speed.map.evidence = lambda now=None: evidence
  trajectory(r.source['modelV2'], 22., -.2, stop=False)
  rows = [r.advance() for _ in range(100)]
  assert r.p.combined_speed.output.model_controls_speed is (scenario not in ('green_through', 'unknown_junction'))
  assert (rows[-1][0] > 0.) is (scenario in ('green_through', 'unknown_junction'))


@pytest.mark.parametrize('hazard', ['unknown', 'signal', 'stop'])
def test_hazard_outside_single_horizon_still_vetoes(tmp_path, hazard):
  path = corridor(tmp_path, cross='unknown' if hazard == 'unknown' else 'stop',
                  control=hazard if hazard != 'unknown' else None)
  lookup = mc.open_lookup([path])
  assert lookup is not None
  evidence = lookup(mc.GpsSample(*position(75), 90., 10., 10.))
  assert evidence.kind is arb.MapEvidence.CLEAR
  assert evidence.horizon_m < 225 < 2 * evidence.horizon_m
  assert not evidence.junction_clear


@pytest.mark.parametrize('change', [{'model_should_stop': True}, {'plan_v_min': 0.}, {'model_accel': -2.},
                                  {'map_evidence': arb.MapEvidence.CONTROL_AHEAD}, {'lead_reason': True}, {'junction_clear': False}])
def test_stop_or_lost_proof_readmitted_in_one_frame(change):
  state = arb.SpeedArbiter()
  run(state, replace(drag(), junction_clear=False), 40)
  assert not run(state, drag(), 20).model_controls_speed
  assert state.update(replace(drag(), **change)).model_controls_speed == (change != {'junction_clear': False})


def test_sustained_braking_overrides_priority():
  state = arb.SpeedArbiter()
  firm = replace(drag(), model_accel=-1.1, model_should_stop=True)
  assert run(state, firm, arb.MOTORWAY_BRAKE_FRAMES).model_controls_speed


@pytest.mark.parametrize('fault', ['bad_fix', 'stale_fix', 'worker_failure'])
def test_clearance_not_retained_on_gps_or_worker_loss(tmp_path, fault):
  lookup = mc.open_lookup([corridor(tmp_path)])
  gate = mc.MapCorroboration(lookup=lookup, start_thread=False, clock=lambda: 10.)
  gate.submit(*position(75), 90., 4., 1., 1., True, 10.)
  gate.step()
  assert gate.evidence().junction_clear
  if fault == 'bad_fix':
    gate.submit(*position(75), 90., 4., 1., 1., False, 10.)
  elif fault == 'worker_failure':
    gate._failed = True
  assert not gate.evidence(13. if fault == 'stale_fix' else 10.).junction_clear


@pytest.mark.parametrize('overlap', [False, True])
def test_other_extracts_only_vote_when_covering_position(tmp_path, overlap):
  path = corridor(tmp_path)
  other = tmp_path / 'other.sqlite3'
  other.write_bytes(path.read_bytes())
  with sqlite3.connect(other) as db:
    db.execute("DELETE FROM metadata WHERE key='junction_version'")
    if not overlap:
      db.execute('DELETE FROM coverage')
      db.execute('DELETE FROM tile')
  lookup = mc.open_lookup([path, other])
  assert lookup is not None
  evidence = lookup(mc.GpsSample(*position(75), 90., 4., 10.))
  assert evidence.junction_clear is (not overlap)


def test_junction_release_never_latches_model_only_inhibition():
  state = arb.SpeedArbiter()
  flat = replace(drag(), plan_v_min=22., plan_v_end=22., plan_tail_min=22., plan_tail_max=22.)
  assert run(state, replace(flat, map_evidence=arb.MapEvidence.UNKNOWN, junction_clear=False), 40).model_controls_speed
  assert not run(state, flat, 20).model_controls_speed
  assert not state.reset_confirmed
  assert not state.update(replace(flat, junction_clear=False)).model_controls_speed


@pytest.mark.parametrize('distance', [126., 250.])
def test_continuation_with_two_cross_approaches_is_not_a_split(tmp_path, distance):
  path = corridor(tmp_path, split=True)
  with sqlite3.connect(path) as db:
    payload = [[2, 'primary', True, True, False, False], [2, 'primary', False, True, False, False]]
    db.execute('UPDATE junction SET cross_roads=? WHERE way=1 AND node=5', (json.dumps(payload),))
  assert not proof(path, distance=distance)


@pytest.mark.parametrize('field', ['complete', 'circular'])
def test_split_endpoint_requires_complete_noncircular_continuation(tmp_path, field):
  path = corridor(tmp_path, split=True)
  with sqlite3.connect(path) as db:
    distance, = db.execute('SELECT length FROM junction_way WHERE way=1').fetchone()
    db.execute(f'UPDATE junction_way SET {field}=? WHERE way=2', (0 if field == 'complete' else 1,))
  assert not proof(path, east=0., distance=distance)
