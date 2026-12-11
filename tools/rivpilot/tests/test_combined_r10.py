"""Option A: real planner/SubMaster continuity, motorway admission and GPS fallback."""
import sqlite3
from types import SimpleNamespace

import pytest

from . import host_env  # noqa: F401
from openpilot.cereal import custom, messaging
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import map_corroboration as mc
from tools.rivpilot.osm import testing as road
from tools.rivpilot.osm.lookup import ControlMap, LookupResult, LookupStatus, lookup_across
from .test_combined_r6 import Rig, arb, Evidence


def road_evidence(kind, highway, mono_time=100.):
  # A lookup result with road metadata also runs against the pre-feature controller;
  # regressions fail on applied planner behavior, not an added constructor argument.
  return SimpleNamespace(kind=kind, control_kind='', distance_m=0., applies=None,
                         mono_time=mono_time, status='', horizon_m=0., highway=highway, control_id=None)


@pytest.mark.parametrize('map_state', list(arb.MapEvidence))
@pytest.mark.parametrize('accel', [-.0045, -.4, -1.0])
def test_r10_braking_survives_settle_and_map_transitions(monkeypatch, map_state, accel):
  r = Rig(monkeypatch, arb.MapEvidence.UNKNOWN)
  r.source['modelV2'].action.desiredAcceleration = accel
  r.step(True)
  r.source['modelV2'].velocity.x = [20.] * 28 + [19.] * 5  # a future loss, not an initial-speed bias
  r.p.combined_speed.map.evidence = lambda now=None: Evidence(map_state)
  for i in range(100):
    retained = map_state is not arb.MapEvidence.CLEAR or i < arb.CLEAR_DROP_FRAMES - 1
    a = r.step(retained)
    if i >= 20 and retained:
      assert a <= 0.


def test_r10_reset_requires_full_valid_nonbraking_second_and_ramps(monkeypatch):
  r = Rig(monkeypatch, arb.MapEvidence.UNKNOWN)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.4
  for _ in range(40):
    r.step(True)
  for _ in range(2):
    md.action.desiredAcceleration = 0.
    for _ in range(19):
      r.step(True)
    md.action.desiredAcceleration = -.11
    r.step(True)  # beyond the R12 noise tolerance: reset confirmation
  md.action.desiredAcceleration = .2
  md.velocity.x = [20. + i / 32 for i in range(33)]
  for _ in range(100):
    r.step(True)  # a still-changing positive forecast is not a confirmed reset
  md.action.desiredAcceleration = 0.
  md.velocity.x = [20.] * 32  # invalid plans cannot count as reset
  for _ in range(25):
    assert r.step(True) <= 0.
  md.velocity.x = [20.] * 33
  for _ in range(19):
    r.step(True)
  before = r.p.output_a_target
  a = r.step(False)
  assert a <= before + .05 + 1e-9
  for _ in range(20):
    before = a
    a = r.step(False)
    assert a <= before + .05 + 1e-9


@pytest.mark.parametrize('renewal', ['strict_plan', 'kinematic', 'hard', 'fcw', 'lead'])
def test_r10_motorway_refuses_ambiguous_but_admits_reasons(monkeypatch, renewal):
  r = Rig(monkeypatch, arb.MapEvidence.UNKNOWN)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.UNKNOWN, 'motorway')
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.4
  for _ in range(40):
    r.step(False)
    assert r.p.combined_speed.output.suppressed
  if renewal == 'strict_plan':
    md.velocity.x = [0.] * 33
  elif renewal == 'kinematic':
    md.position.x = [600. * i / 32 for i in range(33)]
  elif renewal == 'hard':
    md.action.desiredAcceleration = -3.
  elif renewal == 'fcw':
    r.p.mpc.crash_cnt = 1
  else:
    r.source['radarState'].leadOne.present = True
    r.source['radarState'].leadOne.dRel = 30.
  if renewal == 'lead':
    from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC
    r.p.mpc = DeterministicMPC(-1.)
  a = r.step(renewal != 'lead')
  if renewal == 'lead':
    assert a == pytest.approx(-1.)  # a lead preserves MPC braking, not unrelated model authority
  if renewal == 'hard':
    assert a == pytest.approx(-3.)


@pytest.mark.parametrize('road_class', ['', 'motorway_link', 'trunk', 'primary'])
def test_r10_other_roads_admit_immediately_and_motorway_transition_keeps_braking(monkeypatch, road_class):
  r = Rig(monkeypatch, arb.MapEvidence.CLEAR)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CLEAR, road_class)
  r.source['modelV2'].action.desiredAcceleration = -.4
  r.source['modelV2'].velocity.x = [20. - i / 4. for i in range(33)]  # developing stop
  r.step(True)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CLEAR, 'motorway')
  for i in range(80):
    a = r.step(True)
    if i > 20:
      assert a <= 0.


@pytest.mark.parametrize('fused', ['absent', 'stale', 'invalid', 'fresh'])
def test_r10_real_submaster_gps_fallback(monkeypatch, fused):
  r = Rig(monkeypatch, arb.MapEvidence.UNKNOWN)
  services = r.services + ['gpsLocationExternal'] + ([] if fused == 'absent' else ['gpsLocationSP'])
  sm = messaging.SubMaster(services)
  events = []
  for name in services:
    e = messaging.new_message(name)
    if name.startswith('gpsLocation'):
      gps = getattr(e, name)
      gps.latitude, gps.longitude, gps.bearingDeg, gps.speed = 40., -105., 90., 20.
      gps.horizontalAccuracy, gps.bearingAccuracyDeg, gps.hasFix = 1., 1., True
      if name == 'gpsLocationSP':
        gps.gpsOK = True
        gps.latitude = 41.
    else:
      setattr(e, name, r.source[name])
    e.valid = not (name == 'gpsLocationSP' and fused == 'invalid')
    e.logMonoTime = int((90. if name == 'gpsLocationSP' and fused == 'stale' else 100.) * 1e9)
    events.append(e.as_reader())
  sm.update_msgs(100., events)
  samples = []
  def lookup(sample):
    samples.append(sample)
    return road_evidence(arb.MapEvidence.CLEAR, 'motorway', sample.mono_time)
  m = mc.MapCorroboration(lookup, start_thread=False, clock=lambda: 100.)
  r.p.combined_speed.map = m
  r.p.update(sm)
  m.step()
  r.p.update(sm)
  assert samples and samples[-1].lat == (41. if fused == 'fresh' else 40.)
  assert r.p.combined_speed.evidence.highway == 'motorway'
  msg = custom.LongitudinalPlanSP.new_message()
  r.p.combined_speed.publish(msg.combinedSpeed)
  assert not msg.combinedSpeed.modelControls and not r.p.output_should_stop
  assert r.p.output_a_target >= 0.


def test_r10_lookup_class_requires_unambiguous_projection(tmp_path, monkeypatch):
  path = road.build_road_db(tmp_path / 'map.sqlite3')
  with sqlite3.connect(path) as conn:
    conn.execute("UPDATE way SET highway='motorway'")
  db = ControlMap(path)
  lat, lon = road.position(30.)
  result = db.lookup(lat, lon, 90., 20., lookahead_m=100.)
  assert result.highway == 'motorway'
  assert lookup_across([db], lat, lon, 90., 20., lookahead_m=100.).highway == 'motorway'
  original = db._matches
  def ambiguous(*args):
    matches = original(*args)
    best = matches[0]
    return [best, best._replace(edge=best.edge._replace(way=2, a=900, b=901))]
  monkeypatch.setattr(db, '_matches', ambiguous)
  monkeypatch.setattr(db, '_search', lambda *a: LookupResult(LookupStatus.CLEAR_MAPPED_ROAD))
  assert db.lookup(lat, lon, 90., 20., lookahead_m=100.).highway == ''


def test_held_unknown_retains_motorway_class_only_within_age_bound():
  m = mc.MapCorroboration(start_thread=False, clock=lambda: 100.)
  m._definite = road_evidence(arb.MapEvidence.CLEAR, 'motorway', 99.9)
  m._evidence = Evidence(arb.MapEvidence.UNKNOWN, status='ambiguous_match', mono_time=100.)
  assert getattr(m.evidence(), 'highway', '') == 'motorway'
  assert m.evidence(102.).highway == ''
