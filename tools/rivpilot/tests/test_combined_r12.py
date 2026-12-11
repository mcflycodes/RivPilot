"""Real planner/SubMaster reset, closed-loop cruise recovery and release/degraded regressions."""
import ast
from pathlib import Path

import numpy as np
import pytest

from . import host_env  # noqa: F401
from openpilot.cereal import custom, messaging
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import map_corroboration as mc
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _stop_at, _model_go
from .test_combined_r6 import Rig, arb, Evidence
from .test_combined_r10 import road_evidence


class ClosedLoop(Rig):
  """Real switching/final selection/publication; deterministic MPC, ideal acceleration integration.

  The unrelated SLA/curve-cap controllers and compiled MPC solver retain the existing fixture seams.
  """
  def advance(self, radar_valid=True):
    self.t += .05
    events = []
    for name in self.services:
      e = messaging.new_message(name)
      setattr(e, name, self.source[name])
      e.valid = name != 'radarState' or radar_valid
      e.logMonoTime = int(self.t * 1e9)
      events.append(e.as_reader())
    self.sm.update_msgs(self.t, events)
    self.p.update(self.sm)
    msg = custom.LongitudinalPlanSP.new_message()
    self.p.combined_speed.publish(msg.combinedSpeed)
    assert msg.combinedSpeed.modelControls == self.p.model_controls_speed
    assert np.isfinite(self.p.output_a_target)
    return float(self.p.output_a_target), bool(self.p.output_should_stop), bool(msg.combinedSpeed.modelControls), str(msg.combinedSpeed.reason)


def preferred_speed_run(monkeypatch, preferred=48., cruise=65., gentle=.08, seconds=120.):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  v = preferred * CV.MPH_TO_MS
  r.source['carState'].vCruise = cruise * CV.MPH_TO_KPH
  md = r.source['modelV2']
  times = np.linspace(0., 10., 33)
  rows = []
  # A real entry precedes the steady preference: the regression must exercise reset.
  for frame in range(int(seconds / .05)):
    r.source['carState'].vEgo = v
    r.source['carState'].aEgo = rows[-1][2] if rows else 0.
    raw = -.4 if frame < 3 else float(np.clip((preferred * CV.MPH_TO_MS - v) * .2, -gentle, gentle))
    md.action.desiredAcceleration = raw
    md.action.shouldStop = False
    # Initial model speed bias and a slightly curved, positive tail, not an exact vEgo plan.
    speeds = .96 * v + .08 * np.sin(np.pi * times / 10.)
    md.velocity.x = speeds.tolist()
    md.position.x = (.96 * v * times).tolist()
    a, stop, authority, reason = r.advance()
    assert not stop
    assert a <= 1. + 1e-9
    rows.append((frame, v * CV.MPH_TO_MS**-1, a, authority, raw, reason))
    v = max(0., v + a * .05)
  return rows


@pytest.mark.parametrize('preferred,cruise', [(40., 65.), (48., 65.), (55., 65.), (30., 45.)])
@pytest.mark.parametrize('gentle', [.05, .1])
def test_r12_preferred_speed_does_not_latch_closed_loop(monkeypatch, preferred, cruise, gentle):
  rows = preferred_speed_run(monkeypatch, preferred, cruise, gentle)
  assert np.mean([r[1] for r in rows[-200:]]) >= cruise - .5
  assert sum(r[3] for r in rows[-200:]) == 0


def test_r12_biased_curved_plan_hands_back_and_clears_stale_stop_reason(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.4
  assert r.advance()[2]
  assert r.p.combined_speed.output.reason is not arb.Reason.UNMAPPED_STOP
  md.action.desiredAcceleration = -.05
  md.velocity.x = (19.2 + .08 * np.sin(np.linspace(0., np.pi, 33))).tolist()
  for i in range(80):
    a, stop, authority, reason = r.advance()
    assert not stop
    assert authority == (i < 19)
    if i >= 19:
      assert reason == 'none'
      assert a >= -1e-8


@pytest.mark.parametrize('map_state', list(arb.MapEvidence))
@pytest.mark.parametrize('stop_case', ['should_stop', 'plan', 'kinematic', 'hard'])
def test_r12_valid_stop_enters_immediately_with_bad_radar(monkeypatch, map_state, stop_case):
  r = ClosedLoop(monkeypatch, map_state)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.4
  if stop_case == 'should_stop':
    md.action.shouldStop = True
  elif stop_case == 'plan':
    md.velocity.x = [20. - 20. * i / 32 for i in range(33)]
  elif stop_case == 'kinematic':
    md.position.x = [600. * i / 32 for i in range(33)]
  else:
    md.action.desiredAcceleration = -3.
  for _ in range(6):
    a, stop, authority, _ = r.advance(radar_valid=False)
    assert authority and a <= 0.
    assert stop == (stop_case == 'should_stop')
    if stop_case == 'hard':
      assert a == pytest.approx(-3.)


@pytest.mark.parametrize('kind', ['stop', 'signal'])
def test_r12_button_release_ignores_old_stop_but_new_onset_reholds(monkeypatch, kind):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CONTROL_AHEAD)
  _stop_at(r.p, r.source, kind)
  md = r.source['modelV2']
  for _ in range(10):
    assert r.advance()[1:3] == (True, True)
  # Use the actual accelCruise enum, not a guessed bit position.
  from opendbc.car import structs
  r.source['selfdriveStateSP'].buttonsPressed = 1 << int(structs.CarState.ButtonEvent.Type.accelCruise)
  md.action.shouldStop = True
  md.action.desiredAcceleration = 0.
  for _ in range(40):
    a, stop, authority, _ = r.advance()
    assert not stop and not authority and a >= 0.
    assert r.p.combined_speed.output.go
    r.source['selfdriveStateSP'].buttonsPressed = 0
  _model_go(r.source)
  for _ in range(6):
    r.advance()
  md.action.shouldStop = True
  md.action.desiredAcceleration = -1.
  for i in range(3):
    _, stop, _, _ = r.advance()
    assert stop == (i == 2)
  assert not r.p.combined_speed.output.go


def test_r12_stop_approach_keeps_authority_closed_loop(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  md = r.source['modelV2']
  v, distance = 20., 170.
  for _ in range(600):
    r.source['carState'].vEgo = v
    r.source['carState'].standstill = v == 0.
    md.action.desiredAcceleration = -1.2 if v > .1 else 0.
    md.action.shouldStop = v < .5
    md.velocity.x = [float(max(0., .96 * v - 1.2 * t)) for t in np.linspace(0., 10., 33)]
    md.position.x = [max(1., distance) * i / 32 for i in range(33)]
    a, stop, authority, _ = r.advance()
    assert authority
    assert stop == (v < .5)  # the model's own shouldStop (v < 0.5 here); the stop is only held from STOPPED_V, a crawl is not a forced stop
    if v > .5:
      v = max(0., v + a * .05)
      distance -= v * .05
    else:
      break
  assert v < .5
  r.source['carState'].vEgo = 0.
  r.source['carState'].standstill = True
  for _ in range(40):
    a, stop, authority, _ = r.advance()
    assert authority and stop and a <= 0.


@pytest.mark.parametrize('age,accepted', [(-.05, True), (-.11, False), (2.01, False)])
def test_r12_gps_allows_small_clock_skew(monkeypatch, age, accepted):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  gps = custom.GpsLocationSP.new_message(latitude=40., longitude=-105., speed=20., bearingDeg=90.,
                                         horizontalAccuracy=1., bearingAccuracyDeg=1., hasFix=True, gpsOK=True)
  r.source['gpsLocationSP'] = gps
  r.source.logMonoTime['gpsLocationSP'] = int((100. - age) * 1e9)
  r.p.combined_speed._feed_gps(r.source, 100.)
  assert (r.p.combined_speed.map._sample is not None) == accepted


def test_r12_motorway_held_class_expires_and_refusal_is_not_no_map(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  m = mc.MapCorroboration(start_thread=False, clock=lambda: 100.)
  m._definite = road_evidence(arb.MapEvidence.CLEAR, 'motorway', 99.5)
  m._evidence = Evidence(arb.MapEvidence.UNKNOWN, status='ambiguous_match', mono_time=100.)
  assert m.evidence(100.).highway == 'motorway'
  assert m.evidence(101.51).highway == ''
  r.p.combined_speed.map.evidence = lambda now=None: m.evidence(100.)
  r.source['modelV2'].action.desiredAcceleration = -.4
  r.source['radarState'].leadOne.present = True
  r.source['radarState'].leadOne.dRel = 80.
  for _ in range(6):
    a, stop, authority, _ = r.advance()
    assert not authority and not stop
    msg = custom.LongitudinalPlanSP.new_message()
    r.p.combined_speed.publish(msg.combinedSpeed)
    assert msg.combinedSpeed.suppressed and msg.combinedSpeed.mapStatus.startswith('motorway:')
    # Run the real pure HUD predicate without the graphics backend.
    path = Path(__file__).resolve().parents[3] / 'openpilot/selfdrive/ui/sunnypilot/onroad/model_speed_button.py'
    fn = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'model_map_warning')
    scope = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), scope)
    assert not scope['model_map_warning']({'longitudinalPlanSP': msg}, True, True)


@pytest.mark.parametrize('remaining_reason', ['control', 'lead', 'speed_loss', 'recovering_tail'])
def test_r12_quiet_action_does_not_reset_an_unfinished_approach(monkeypatch, remaining_reason):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -3.
  assert r.advance()[2]
  md.action.desiredAcceleration = 0.
  md.velocity.x = [20.] * 33
  if remaining_reason == 'control':
    r.p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CONTROL_AHEAD, 'signal', 100.)
  elif remaining_reason == 'lead':
    r.source['radarState'].leadOne.present = True
    r.source['radarState'].leadOne.dRel = 80.
    r.source['radarState'].leadOne.vLead = 19.4  # closing: a far lead holding our speed is no reason (lead_is_reason)
  elif remaining_reason == 'speed_loss':
    md.velocity.x = [20. - min(i, 25) * .2 / 25 for i in range(33)]
  else:
    md.velocity.x = [20. + min(i, 25) / 25 for i in range(33)]
  for frame in range(80):
    a, stop, authority, _ = r.advance()
    assert not stop
    if remaining_reason in ('control', 'lead'):
      assert authority and a <= 0.
    elif frame >= arb.CLEAR_DROP_FRAMES - 1:
      assert not authority
