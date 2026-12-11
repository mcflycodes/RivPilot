"""Synthetic planner regressions and immutable pre-fix control traces (no drive data)."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from .test_speed_guard import DT, MPH, FRAMES_5S, drive, guard_inputs, sg
from .test_combined_r12 import ClosedLoop, arb
from .test_combined_r10 import road_evidence
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC


@pytest.mark.parametrize('allowance', ['progress', 'bounded'])
def test_allowance_pauses_without_resetting_count(allowance):
  g = sg.SpeedGuard()
  drive(g, 60)
  kw = {'a_final': .3, 'a_ego': .3} if allowance == 'progress' else {'recovering_ramp': True, 'a_final': .05}
  out = drive(g, 40, **kw)
  assert out.deficit_s == 60 * DT
  assert not out.alert
  assert drive(g, 41).alert


@pytest.mark.parametrize('allowance', ['progress', 'bounded'])
def test_allowance_cannot_resolve_alert(allowance):
  g = sg.SpeedGuard()
  out = drive(g, FRAMES_5S + 40)
  episode = out.episodes
  kw = {'a_final': .3, 'a_ego': .3} if allowance == 'progress' else {'recovering_ramp': True, 'a_final': .05}
  for _ in range(40):
    out = g.update(guard_inputs(**kw))
    assert out.alert and not out.chime and out.episodes == episode
  # Allowances interrupt the one-second real-explanation debounce.
  drive(g, 19, lead_guard=True)
  drive(g, 1, **kw)
  assert drive(g, 19, lead_guard=True).alert
  assert not drive(g, 1, lead_guard=True).alert


def planner_trace(monkeypatch, case, seconds=24., creep_accel=.10001):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CLEAR, 'motorway', r.t)
  md, cs = r.source['modelV2'], r.source['carState']
  v = (74. if case == 'creep' else 68.) * MPH
  cs.vCruise = 77. * CV.MPH_TO_KPH
  rows = []
  for frame in range(round(seconds / DT)):
    cs.vEgo = v
    cs.aEgo = rows[-1]['a'] if rows else 0.
    md.action.shouldStop = False
    raw = -.4
    tail = v - 8.
    if case == 'creep':
      raw = 0. if frame < 160 else creep_accel
      # 0.1 m/s^2 creep; 1e-5 keeps the one-second measured trend above
      # the threshold despite carState float32 quantization.
      tail = v - 1.
      cs.vCruise = (83. if frame < 160 else 85.) * CV.MPH_TO_KPH
    elif case == 'flicker':
      tail = v - (8. if frame % 100 < 90 else .1)
    elif case == 'strict':
      tail = 0.
    elif case == 'hard':
      raw = -3.
    elif case == 'lead':
      lead = r.source['radarState'].leadOne
      lead.present, lead.dRel, lead.vLead = True, 30., v - 2.
      r.p.mpc = DeterministicMPC(-.8)
    elif case == 'control':
      r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CONTROL_AHEAD, '', r.t)
    elif case == 'readmit':
      raw = -.4 if frame < 140 else -1.2 if frame >= 300 else .3
      tail = v - 8. if raw < 0. else v
    if frame < 3:
      raw = -3.  # established brake before the weak/developing continuation
    md.action.desiredAcceleration = raw
    md.velocity.x = np.linspace(v, max(0., tail), 33).tolist()
    md.position.x = (np.cumsum(np.linspace(v, max(0., tail), 33)) * 10. / 33.).tolist()
    a, stop, authority, _ = r.advance()
    out = r.p.guard
    rows.append({'a': a, 'stop': stop, 'authority': authority, 'recover': out.recover,
                 'deficit': out.deficit, 'uncertain': out.uncertain_stop, 'alert': out.alert, 'episode': out.episodes,
                 'backing': r.p.combined_speed.output.backing.value,
                 'allowance': sg.Reason.PROGRESS_ALLOWANCE in out.reasons})
    v = max(0., v + a * DT)
  return rows


@pytest.mark.parametrize('creep_accel', [.1, .10001])
def test_planner_creep_with_set_speed_step_recovers_without_silent_deficit(monkeypatch, creep_accel):
  rows = planner_trace(monkeypatch, 'creep', seconds=80., creep_accel=creep_accel)
  assert any(row['allowance'] for row in rows)
  assert not any(row['authority'] for row in rows[20:])
  assert rows[-1]['deficit'] <= sg.RESOLVED_V
  assert not rows[-1]['alert']


@pytest.mark.parametrize('case', ['developing', 'flicker'])
def test_planner_clear_map_developing_stop_is_uncertain(monkeypatch, case):
  rows = planner_trace(monkeypatch, case)
  developing = [row for row in rows if row['backing'] == 'developing' and row['authority']]
  assert developing
  assert all(row['uncertain'] for row in developing)
  assert all(not row['recover'] for row in developing)


@pytest.mark.parametrize('case', ['lead', 'control'])
def test_corroborated_stop_is_not_uncertain(monkeypatch, case):
  assert not any(row['uncertain'] for row in planner_trace(monkeypatch, case))


def control_digest(rows):
  # Exact floating-point outputs, stop, authority and guard recovery on identical
  # deterministic inputs, including release and readmission; no tolerance hiding drift.
  control = [[row[key] for key in ('a', 'stop', 'authority', 'recover')] for row in rows]
  return hashlib.sha256(json.dumps(control).encode()).hexdigest()


@pytest.fixture(scope='module')
def verified_baseline():
  from tools.rivpilot.replay.generate_guard_baseline import bundled_baseline
  baseline = json.loads((Path(__file__).parent / 'fixtures/guard_silent_deficits_baseline.json').read_text())
  assert baseline['revision'] == '1b88ef6c33f036f9f35a57e7b2e42fc1313348da'
  # Every equivalence test depends on execution of the actual archived base
  # implementations, not merely a revision label attached to candidate digests.
  assert bundled_baseline() == baseline
  return baseline


@pytest.mark.parametrize('case', ['developing', 'flicker', 'strict', 'hard', 'lead', 'control', 'readmit', 'creep'])
def test_protected_control_matches_base_and_unbacked_authority_recovers(monkeypatch, case, verified_baseline):
  rows = planner_trace(monkeypatch, case)
  if case in ('strict', 'hard', 'lead', 'control'):
    assert control_digest(rows) == verified_baseline['sha256'][case]
  else:
    assert control_digest(rows) != verified_baseline['sha256'][case]
    assert not rows[-1]['authority'] and not any(row['stop'] for row in rows)
    assert rows[-1]['deficit'] <= sg.RESOLVED_V


def test_uncertain_stop_bit_cannot_change_control(monkeypatch):
  from dataclasses import replace
  original = sg.SpeedGuard.update
  before = planner_trace(monkeypatch, 'flicker')
  def invert_uncertainty(guard, inputs):
    return replace(original(guard, inputs), uncertain_stop=not inputs.uncorroborated_stop)
  monkeypatch.setattr(sg.SpeedGuard, 'update', invert_uncertainty)
  assert control_digest(planner_trace(monkeypatch, 'flicker')) == control_digest(before)


def recovery_trace():
  g = sg.SpeedGuard()
  rows = []
  # Exercise subthreshold pauses, threshold crossing, loss of clearance,
  # allowance after an alert, bounded ramp, real explanation and disengage.
  for frames, kw in [
    (80, {'clearance': True}),
    (40, {'clearance': True, 'a_final': .3, 'a_ego': .3}),
    (110, {'clearance': True}),
    (120, {'clearance': True, 'a_final': .05}),
    (40, {}),
    (40, {'clearance': True, 'a_final': .3, 'a_ego': .3, 'base_target': 38.}),
    (40, {'clearance': True, 'recovering_ramp': True, 'a_final': .05}),
    (120, {'clearance': True}),
    (40, {'clearance': True, 'lead_guard': True}),
    (120, {'clearance': True}),
    (1, {'long_active': False}),
    (120, {'clearance': True}),
  ]:
    for _ in range(frames):
      out = g.update(guard_inputs(**kw))
      rows.append([out.recover, out.recovery])
  assert any(row[0] for row in rows)
  return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def test_recover_gating_matches_pre_fix_main(verified_baseline):
  assert recovery_trace() == verified_baseline['recovery_sha256']


def test_uncertain_episode_survives_flicker_and_changes_after_resolution():
  g = sg.SpeedGuard()
  kw = {'backing': arb.Backing.DEVELOPING, 'uncorroborated_stop': True}
  first = drive(g, 10, **kw)
  for _ in range(3):
    drive(g, 19)
    assert drive(g, 40, **kw).uncertain_episodes == first.uncertain_episodes
  drive(g, 20)
  assert drive(g, 1, **kw).uncertain_episodes == first.uncertain_episodes + 1
  drive(g, 1, long_active=False)
  assert drive(g, 1, **kw).uncertain_episodes == first.uncertain_episodes + 2


def test_sound_episodes_do_not_replay_when_guard_alerts_alternate():
  from types import SimpleNamespace
  from openpilot.selfdrive.ui.soundd import Soundd, AudibleAlert
  sound = Soundd.__new__(Soundd)
  sound.current_alert = AudibleAlert.none
  sound.current_sound_frame = 0
  sound.pending_stop = False
  sound.current_volume = 1.
  sound.loaded_sounds = {AudibleAlert.prompt: np.ones(10)}
  class SM(dict):
    updated = {'selfdriveState': True}
  starts = 0
  for event in ['uncertainStop', 'speedBelowTarget'] * 4:
    sound.get_audible_alert(SM(selfdriveState=SimpleNamespace(
      alertSound=SimpleNamespace(raw=AudibleAlert.prompt), alertType=f'{event}/warning/episode/123:1')))
    starts += sound.current_alert == AudibleAlert.prompt and sound.current_sound_frame == 0
    sound.current_sound_frame = 10
  assert starts == 2
