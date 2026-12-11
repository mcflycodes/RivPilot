"""Round-four departure identity and same-state OFF braking regressions."""
from dataclasses import replace

import numpy as np
import pytest

from .test_combined_audit import rig, lead, drive, press, trajectory, T
from .test_combined_audit_r3 import sign
from .test_combined_r12 import arb
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import map_corroboration as mc
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC


def departure(monkeypatch, kind='stop', model_go=False):
  r = rig(monkeypatch, v=0.)
  r.evidence = replace(sign(101, 2.), control_kind=kind)
  r.p.combined_speed.map.evidence = lambda now=None: r.evidence
  trajectory(r.source['modelV2'], 0., 0., stop=True)
  assert r.advance()[1]
  trajectory(r.source['modelV2'], 0., 1., stop=False)
  if model_go:
    drive(r, 6)
  else:
    press(r)
  assert r.p.combined_speed.output.go
  r.source['carState'].vEgo = 1.2
  r.source['carState'].standstill = False
  lead(r, 8., 1.4)
  r.p.mpc = DeterministicMPC(.1)
  trajectory(r.source['modelV2'], 1.2, .1, stop=False)  # 17 m: no model go
  r.advance()
  return r


@pytest.mark.parametrize('kind', ['stop', 'signal'])
@pytest.mark.parametrize('transition', ['clear', 'unknown', 'light'])
@pytest.mark.parametrize('stretched', [False, True])
def test_departure_survives_control_loss_or_next_light(monkeypatch, kind, transition, stretched):
  r = departure(monkeypatch, kind, model_go=kind == 'signal')
  if stretched:
    trajectory(r.source['modelV2'], 1.2, .5, stop=False)
  r.evidence = {'clear': mc.Evidence(arb.MapEvidence.CLEAR), 'unknown': mc.UNKNOWN,
                'light': replace(sign(909, 22.), control_kind='signal')}[transition]
  rows = drive(r, 100)
  assert not any(row[1] or row[4] for row in rows)
  assert all(row[5] for row in rows)
  assert min(row[0] for row in rows) >= 0.


def test_new_light_replaces_sign_hold_and_accepts_model_go(monkeypatch):
  r = departure(monkeypatch)
  r.evidence = replace(sign(909, 20.), control_kind='signal')
  trajectory(r.source['modelV2'], 1.2, .5, stop=False)
  for _ in range(30):
    _, stop, _, _ = r.advance()
    assert r.p.combined_speed.output.hold is arb.Hold.LIGHT
    assert not stop and not r.p.hold_stop


@pytest.mark.parametrize('intermediate', [mc.UNKNOWN, mc.Evidence(arb.MapEvidence.CLEAR)])
def test_departure_does_not_release_a_different_sign(monkeypatch, intermediate):
  r = departure(monkeypatch)
  r.evidence = intermediate
  drive(r, 45)
  r.evidence = sign(202, 2.)
  a, stop, _, _ = r.advance()
  assert stop and r.p.hold_stop and a <= 0.
  assert not r.p.combined_speed.output.go


def brake_entry(monkeypatch, combined, brake, strict=False, far_lead=False):
  r = rig(monkeypatch, combined=combined, v=25.)
  r.p.mpc = DeterministicMPC(2.)
  r.p.combined_speed.map.evidence = lambda now=None: mc.Evidence(arb.MapEvidence.CLEAR, highway='motorway')
  md = r.source['modelV2']
  trajectory(md, 25., 1.2, stop=False)
  drive(r, 120)  # real cruise/filter history, not an assigned acceleration
  before = r.p.output_a_target
  assert before >= .79
  trajectory(md, 25., brake, stop=strict)
  if not strict:
    md.velocity.x = [25.] * 33
  if far_lead:
    lead(r, 110., 24.6)
  return [float(before)] + [row[0] for row in drive(r, 30)]


@pytest.mark.parametrize('brake', [-.2, -.6, -1.2])
def test_transient_brake_entry_uses_ramp_with_off_ceiling(monkeypatch, brake):
  on = brake_entry(monkeypatch, True, brake, far_lead=True)
  off = brake_entry(monkeypatch, False, brake, far_lead=True)
  for i in range(1, 10):
    expected = min(max(brake, on[i - 1] - .4), off[i], 0.)
    assert on[i] == pytest.approx(expected, abs=1e-6), (on[:10], off[:10])
    assert on[i] <= 0.


@pytest.mark.parametrize('brake', [-.6, -1.2, -1.99])
def test_strict_stop_from_real_cruise_is_no_later_than_off(monkeypatch, brake):
  on = brake_entry(monkeypatch, True, brake, strict=True)
  off = brake_entry(monkeypatch, False, brake, strict=True)
  def reached(rows):
    return next(i for i, a in enumerate(rows) if a <= brake + .02)
  assert reached(on) <= reached(off) + 1, (on[:10], off[:10])
  assert all(a <= b + 1e-6 for a, b in zip(on[1:], off[1:], strict=True))


@pytest.mark.parametrize('brake', [.05, .1, .4, .65])
def test_action_only_preference_does_not_readmit_forever(monkeypatch, brake):
  r = rig(monkeypatch, v=48. * CV.MPH_TO_MS)
  r.source['carState'].vCruise = 65. * CV.MPH_TO_KPH
  r.p.mpc = DeterministicMPC(1.)
  v, rows = 48. * CV.MPH_TO_MS, []
  for _ in range(1600):
    r.source['carState'].vEgo = v
    md = r.source['modelV2']
    md.velocity.x = [v] * 33
    md.position.x = (v * T).tolist()
    md.action.desiredAcceleration = float(np.clip(.2 * (48. * CV.MPH_TO_MS - v), -brake, .1))
    md.action.shouldStop = False
    a, stop, authority, _ = r.advance()
    assert not stop
    rows.append((v * CV.MS_TO_MPH, authority))
    v += a * .05
  assert np.mean([mph for mph, _ in rows[-200:]]) >= 64.5
  assert not any(authority for _, authority in rows[-200:])


@pytest.mark.parametrize('renewal', ['hard', 'strict', 'falling_plan', 'control', 'unknown', 'lead', 'invalid'])
def test_action_only_inhibition_yields_to_new_evidence(monkeypatch, renewal):
  r = rig(monkeypatch, v=25.)
  md = r.source['modelV2']
  md.velocity.x, md.position.x = [25.] * 33, (25. * T).tolist()
  md.action.desiredAcceleration, md.action.shouldStop = -.05, False
  assert not r.advance()[2]  # uncorroborated braking on CLEAR is refused
  drive(r, 25)
  assert not r.p.model_controls_speed
  md.action.desiredAcceleration = -.65
  assert not r.advance()[2]  # unrelated action alone cannot reopen the episode
  if renewal == 'hard':
    md.action.desiredAcceleration = -3.
  elif renewal == 'strict':
    md.action.shouldStop = True
  elif renewal == 'falling_plan':
    md.velocity.x = (25. - .8 * T).tolist()
  elif renewal in ('control', 'unknown'):
    evidence = sign(505, 25.) if renewal == 'control' else mc.UNKNOWN
    r.p.combined_speed.map.evidence = lambda now=None: evidence
  elif renewal == 'lead':
    lead(r, 20., 23.)
  a, _, authority, _ = r.advance(radar_valid=renewal != 'invalid')
  assert a <= 0.
  if renewal != 'invalid':
    assert authority
  if renewal == 'hard':
    assert a == pytest.approx(-3.)


def test_nearby_signs_retain_the_documented_early_crawl_hold(monkeypatch):
  # N3 is a documented limitation: changing identity selection cannot place a
  # stop at the second line while the existing R6 hold covers the whole 30 m.
  from .test_combined_speed import control
  from tools.rivpilot.osm.lookup import LookupResult, LookupStatus
  r = departure(monkeypatch)
  def pair(x):
    return mc.classify(LookupResult(LookupStatus.CONTROL_AHEAD,
                      passed_control=replace(control(kind='stop', distance=-x), node_id=101),
                      next_control=replace(control(kind='stop', distance=24.-x), node_id=202)))
  r.evidence = pair(11.)
  assert r.evidence.control_id == 101 and not r.advance()[1]
  r.evidence = pair(13.)
  assert r.evidence.control_id == 202
  assert r.advance()[1] and r.p.hold_stop  # 11 m before sign 2, not its stop line


@pytest.mark.parametrize('pending_press', [False, True])
def test_unknown_expiry_cannot_release_an_unresolved_sign(monkeypatch, pending_press):
  r = rig(monkeypatch, v=0.)
  r.evidence = sign(101, 2.)
  r.p.combined_speed.map.evidence = lambda now=None: r.evidence
  trajectory(r.source['modelV2'], 0., -.2, stop=True)
  assert r.advance()[1]
  if pending_press:
    press(r)  # request not accepted: the braking model retains authority
    assert r.p.model_controls_speed
  r.evidence = mc.UNKNOWN
  drive(r, 45)  # both UNKNOWN identity memory and an unaccepted press expire
  trajectory(r.source['modelV2'], 0., 1., stop=False)
  rows = drive(r, 60)
  assert all(row[1] and row[4] and not row[5] for row in rows)
  assert r.p.combined_speed.output.hold is arb.Hold.SIGN
  # A newly identified light still replaces the unresolved sign kind (B2).
  r.evidence = replace(sign(909, 20.), control_kind='signal')
  drive(r, 6)
  assert r.p.combined_speed.output.hold is arb.Hold.LIGHT
  assert r.p.combined_speed.output.go and not r.p.hold_stop
