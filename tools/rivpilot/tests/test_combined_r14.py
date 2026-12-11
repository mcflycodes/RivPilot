"""Motorway braking, bounded stop entry and release-window planner-output regressions."""
import numpy as np
import pytest

from .test_combined_r12 import ClosedLoop, arb, _stop_at, _model_go
from .test_combined_r10 import road_evidence
from .test_combined_r5 import sla_planner as _sla_planner, cruise_helper, Button, custom, messaging, CV, MPH
from .test_combined_safety import frame
from .recorded_plan_loop import samples


@pytest.fixture
def sla_planner(monkeypatch):
  yield from _sla_planner.__wrapped__(monkeypatch)


def cruising(monkeypatch, motorway=True, seconds=7.):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  r.source['carState'].vCruise = 65. * CV.MPH_TO_KPH
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.4
  r.advance()
  md.action.desiredAcceleration = 0.
  md.velocity.x = [20.] * 33
  for _ in range(round(seconds / .05)):
    r.advance()
  assert not r.p.model_controls_speed and r.p.output_a_target > .5
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CLEAR, 'motorway' if motorway else 'motorway_link', r.t)
  return r


def motorway_stop_run(monkeypatch, control=False):
  r = cruising(monkeypatch)
  if control:
    r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CONTROL_AHEAD, 'motorway', r.t)
  md = r.source['modelV2']
  v, distance, rows = 25., 0., []
  for n in range(1200):
    r.source['carState'].vEgo = v
    md.action.desiredAcceleration = -1.5
    md.action.shouldStop = v < .5
    md.velocity.x = np.linspace(max(2.2, v), 2.2, 33).tolist()
    md.position.x = np.linspace(0., 60., 33).tolist()
    a, stop, authority, reason = r.advance()
    rows.append((n, v, a, stop, authority, reason))
    next_v = max(0., v + a * .05)
    distance += (v + next_v) * .025
    v = next_v
    if v == 0.:
      break
  return distance, rows


@pytest.mark.parametrize('control', [False, True])
def test_motorway_control_and_sustained_firm_brake_stop(monkeypatch, control):
  distance, rows = motorway_stop_run(monkeypatch, control)
  admitted = 0 if control else 2
  for n, v, a, stop, authority, _ in rows:
    assert authority == (n >= admitted)
    assert stop == (v < .5)  # the model's own shouldStop (v < 0.5 here); the stop is only held from STOPPED_V, a crawl is not a forced stop
    if authority:
      assert a <= 0.
  assert rows[-1][1] < .1 and distance < 220.


@pytest.mark.parametrize('invalid', [False, True])
def test_motorway_firm_confirmation_requires_three_valid_frames(monkeypatch, invalid):
  r = cruising(monkeypatch)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.UNKNOWN, 'motorway', r.t)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -1.
  md.velocity.x = [20.] * 33
  md.position.x = np.linspace(0., 50., 33).tolist()
  for _ in range(2):
    assert not r.advance()[2]
  if invalid:
    md.velocity.x = [20.]  # invalid plan must break the confirmation
    assert not r.advance()[2]
    md.velocity.x = [20.] * 33
    for _ in range(2):
      assert not r.advance()[2]
  a, stop, authority, _ = r.advance()
  assert authority and not stop and a <= 0.


def test_motorway_moderate_braking_needs_five_frames(monkeypatch):
  r = cruising(monkeypatch)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.UNKNOWN, 'motorway', r.t)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.7
  md.velocity.x = [20.] * 33
  md.position.x = np.linspace(0., 50., 33).tolist()
  for _ in range(4):
    assert not r.advance()[2]
  a, stop, authority, _ = r.advance()
  assert authority and not stop and a <= 0.


@pytest.mark.parametrize('motorway', [False, True])
@pytest.mark.parametrize('pause', [2., 8.])
def test_every_strict_stop_starts_from_coast_with_bounded_jerk(monkeypatch, motorway, pause):
  r = cruising(monkeypatch, motorway, seconds=pause)
  md = r.source['modelV2']
  md.velocity.x = np.linspace(20., 0., 33).tolist()
  md.action.desiredAcceleration = -1.8
  previous = 0.
  for n in range(10):
    a, stop, authority, _ = r.advance()
    assert authority and not stop
    # The continuous OFF candidate takes priority over the comfort floor.
    stock = r.p.combined_stock_boost  # independently maintained Autospeed filter
    assert min(previous - .4, -1.8 + stock.bias_filter.x) - 1e-6 <= a <= 0.
    if n >= 4:
      assert a == pytest.approx(-1.8)
    previous = a
  md.action.desiredAcceleration = -3.
  assert r.advance()[0] == pytest.approx(-3.)


def late_stop_run(monkeypatch, motorway):
  r = cruising(monkeypatch, motorway, seconds=8.)
  md = r.source['modelV2']
  v = 20. if motorway else 15.
  brake = -1.8 if motorway else -1.2
  distance, rows = 0., []
  for n in range(800):
    r.source['carState'].vEgo = v
    md.action.desiredAcceleration = brake
    md.action.shouldStop = v < .5
    md.velocity.x = np.linspace(v, 0., 33).tolist()
    md.position.x = np.linspace(0., max(1., v * 5), 33).tolist()
    a, stop, authority, reason = r.advance()
    rows.append((n, v, a, stop, authority, reason))
    next_v = max(0., v + a * .05)
    distance += (v + next_v) * .025
    v = next_v
    if v == 0.:
      break
  return distance, rows


@pytest.mark.parametrize('motorway', [False, True])
def test_queue_and_ramp_stop_long_after_handback(monkeypatch, motorway):
  distance, rows = late_stop_run(monkeypatch, motorway)
  initial_v, brake = (20., 1.8) if motorway else (15., 1.2)
  for _, v, a, stop, authority, _ in rows:
    assert authority and a <= 0.
    assert stop == (v < .5)  # the model's own shouldStop (v < 0.5 here); the stop is only held from STOPPED_V, a crawl is not a forced stop
  assert rows[-1][1] < .1
  assert distance <= initial_v**2 / (2 * brake) + 3.


def release_rig(monkeypatch, clear_frames=1, stopped_tail=True, stop_frames=400):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CONTROL_AHEAD)
  _stop_at(r.p, r.source, 'stop')
  r.advance()
  r.source['selfdriveStateSP'].buttonsPressed = 1 << int(Button.accelCruise)
  r.advance()
  r.source['selfdriveStateSP'].buttonsPressed = 0
  _model_go(r.source)
  v = 0.
  for _ in range(clear_frames):
    r.source['carState'].vEgo = v
    a, _, _, _ = r.advance()
    v = max(0., v + a * .05)
  md = r.source['modelV2']
  md.action.shouldStop = True
  md.action.desiredAcceleration = -1.
  md.velocity.x = ([0.] * 33 if stopped_tail else np.linspace(0., 5., 33).tolist())
  distance, rows = 0., []
  for n in range(stop_frames):
    r.source['carState'].vEgo = v
    r.source['carState'].standstill = v < .01
    a, stop, authority, reason = r.advance()
    next_v = max(0., v + a * .05)
    distance += (v + next_v) * .025
    rows.append((n, v, a, stop, authority, reason))
    v = next_v
    if stop and v == 0.:
      break
  return distance, rows


@pytest.mark.parametrize('clear_frames', [1, 5])
def test_renewed_stopped_tail_reholds_before_six_frame_arm(monkeypatch, clear_frames):
  distance, rows = release_rig(monkeypatch, clear_frames)
  for n, _, a, stop, authority, _ in rows:
    assert stop == authority == (n >= 2)
    if n >= 2:
      assert a <= 0.
  assert distance < .04


@pytest.mark.parametrize('frames', [1, 2, 20])
def test_soft_or_brief_flicker_does_not_revoke_early(monkeypatch, frames):
  _, rows = release_rig(monkeypatch, stopped_tail=frames < 3, stop_frames=frames)
  assert all(not row[3] and not row[4] for row in rows)


@pytest.mark.parametrize('kind', ['stop', 'signal', ''])
@pytest.mark.parametrize('button', [Button.accelCruise, Button.resumeCruise])
@pytest.mark.parametrize('path', ['direct', 'accumulated'])
@pytest.mark.parametrize('clear_frames', [5, 6])
def test_second_release_press_keeps_sla_and_set_speed(sla_planner, monkeypatch, kind, button, path, clear_frames):
  p, sm, clock = sla_planner
  c = cruise_helper(monkeypatch)
  cs = messaging.new_message('carState').carState
  cs.vCruise = cs.vCruiseCluster = float(c.v_cruise_kph)
  cs.cruiseState.available = True
  sm['carState'] = cs
  sm['selfdriveStateSP'] = custom.SelfdriveStateSP.new_message()
  _stop_at(p, sm, kind)
  cs.vCruise = cs.vCruiseCluster = float(c.v_cruise_kph)
  for _ in range(60):
    clock.tick()
    clock.feed_gps()
    frame(p, sm, authority=True, stopped=True, ceiling=0.)
  _model_go(sm)
  toggle = 0
  for n in range(90):
    press = n in (0, clear_frames + 1)
    release = n in (1, clear_frames + 2) if button == Button.accelCruise else press
    events = [{'type': int(button), 'pressed': press and button == Button.accelCruise}] if (press or release) else []
    if release:
      toggle ^= 1 << int(button)
    cs.buttonEvents = events
    plan = custom.LongitudinalPlanSP.new_message()
    p.combined_speed.publish(plan.combinedSpeed)
    c.update_speed_limit_assist(False, plan)
    c.update_v_cruise(cs, True, False)
    cs.vCruise = cs.vCruiseCluster = float(c.v_cruise_kph)
    state = sm['selfdriveStateSP']
    state.buttonsPressed = 1 << int(button) if press and button == Button.accelCruise else 0
    state.buttonsReleaseToggle = toggle
    if path == 'accumulated':
      cs.buttonEvents = []
    else:
      state.buttonsPressed = state.buttonsReleaseToggle = 0
    clock.tick()
    clock.feed_gps()
    p.update(sm)
    p.combined_speed.publish(plan.combinedSpeed)
    assert plan.combinedSpeed.modelControls == p.model_controls_speed
    assert p.output_v_target == pytest.approx(74.75 * MPH)
    assert p.fresh_limit.manual_since is None
    assert c.v_cruise_kph == pytest.approx(80 * CV.MPH_TO_KPH)
    assert np.isfinite(p.output_a_target)
    if n >= 1:
      assert not p.output_should_stop


def test_recorded_action_noise_is_present_and_zero_mean():
  for sample in samples():
    noise = sample['action_noise']
    assert len(noise) == len(sample['plans']) == 200
    assert abs(np.mean(noise)) < 1e-9
    assert np.std(noise) > .005


@pytest.mark.parametrize('button', ['plus', 'resume'])
def test_published_go_exempts_rivian_can_speed_changes(monkeypatch, button):
  import ast
  import importlib
  from pathlib import Path
  from types import SimpleNamespace
  from opendbc.car import Bus, structs
  from opendbc.sunnypilot.car.rivian.carstate_ext import CarStateExt

  monkeypatch.setattr(importlib.import_module('openpilot.common.params'), 'Params',
                      lambda: SimpleNamespace(get_bool=lambda k: k == 'RivianResumeEnabled'))
  ext = CarStateExt(structs.CarParams(openpilotLongitudinalControl=True), structs.CarParamsSP())
  ext.set_speed, ext.last_active_set_speed = 80 * MPH, 85 * MPH
  ext._prev_cruise_enabled, ext._frames_since_acc_on = True, 100
  plan = custom.LongitudinalPlanSP.new_message()
  plan.combinedSpeed.enabled, plan.combinedSpeed.go, plan.combinedSpeed.holdStop = True, True, False
  # Evaluate card's actual forwarding expression without starting its CAN/socket loop.
  path = Path(__file__).resolve().parents[3] / 'openpilot/selfdrive/car/card.py'
  assignment = next(n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.Assign)
                    and any(ast.unparse(t) == 'self.CI.CS.combined_hold' for t in n.targets))
  ext.combined_hold = eval(compile(ast.Expression(assignment.value), str(path), 'eval'), {'combined': plan.combinedSpeed})
  cs = structs.CarState()
  cs.cruiseState.enabled = True
  parsers = {
    Bus.pt: SimpleNamespace(vl={'VDM_AdasSts': {'VDM_UserAdasRequest': 4 if button == 'resume' else 0}}),
    Bus.adas: SimpleNamespace(vl={'Cluster': {'Cluster_Unit': 1}}),
    Bus.alt: SimpleNamespace(vl={'WheelButtons_Fwd': {'RightButton_Scroll': 255, 'RightButton_LeftClick': 0,
                                                    'RightButton_RightClick': 2 if button == 'plus' else 0}}),
  }
  for _ in range(80):
    ext.update_longitudinal_upgrade(cs, parsers)
    assert ext.set_speed == pytest.approx(80 * MPH)
