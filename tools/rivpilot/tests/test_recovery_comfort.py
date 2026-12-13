"""Scheduled maintenance recovery, immediate vetoes, and a pinned pre-change oracle."""
import hashlib
from pathlib import Path
import types

import numpy as np
import pytest

from .test_speed_recovery import setup, set_speed, step, Source
from .test_force_decel import bits, pre_recovery_update_source
from .braking_reference import use_baseline_boost, same_state_planner
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture


def baseline_methods():
  recovery = Path(__file__).with_name('fixtures').joinpath('recovery_8a61cf15.txt').read_text().rstrip()
  assert hashlib.sha256(recovery.encode()).hexdigest() == '33e6ed7dce301413418ef4ac3556ff3c66fc8d85e6643445a550de015993c0f1'
  update = pre_recovery_update_source()
  assert hashlib.sha256(update.encode()).hexdigest() == 'b301d6a0ba97d21d1f6cba7d14374e8ea4340bd19f679221670cc1a7e25c5a93'
  namespace = {}
  exec(compile(recovery + '\n\n' + update, '<8a61cf15-baseline>', 'exec'), vars(planner), namespace)
  return namespace


@pytest.mark.parametrize('mode', ['model', 'legacy', 'combined'])
def test_recovery_off_same_state_randomized_frames(monkeypatch, mode):
  old = baseline_methods()
  def make():
    p, sm = fixture._setup_combined(monkeypatch) if mode == 'combined' else fixture._setup(monkeypatch, mode == 'model')
    monkeypatch.setattr(p.params, 'get', lambda *args, **kwargs: False)
    return p, sm
  current, sm = make()
  baseline, old_sm = make()
  use_baseline_boost(baseline)
  baseline._recover_model_speed = types.MethodType(old['_recover_model_speed'], baseline)
  rng = np.random.default_rng(20261212)
  for _ in range(1000):
    speed, cruise, accel, angle = rng.uniform(0., 40.), rng.uniform(5., 45.), rng.uniform(-3., 2.), rng.uniform(-10., 10.)
    force, brake, gas, stop, invalid = rng.random(5) < .1
    source = int(rng.choice([planner.TargetSource.cruise, planner.TargetSource.speedLimitAssist, planner.TargetSource.sccMap]))
    for p, messages in ((current, sm), (baseline, old_sm)):
      messages['controlsState'].forceDecel = bool(force)
      messages['carState'].vEgo = speed
      messages['carState'].vCruise = cruise * 3.6
      messages['carState'].steeringAngleDeg = angle
      messages['carState'].brakePressed = bool(brake)
      messages['carState'].gasPressed = bool(gas)
      messages['modelV2'].action.desiredAcceleration = accel
      messages['modelV2'].action.shouldStop = bool(stop)
      messages.valid['modelV2'] = not invalid
      p.source = source
    baseline = same_state_planner(current)
    use_baseline_boost(baseline)
    baseline._recover_model_speed = types.MethodType(old['_recover_model_speed'], baseline)
    current.update(sm)
    old['update'](baseline, sm)
    if accel < 0.:
      assert current.output_a_target <= baseline.output_a_target
    else:
      assert bits(current) == bits(baseline)


@pytest.mark.parametrize('deficit', [3.1, 3.8, 4.0])
def test_maintenance_ceiling_and_upward_ramp(monkeypatch, deficit):
  p, sm = setup(monkeypatch)
  set_speed(sm, 70 - deficit)
  previous = p.output_a_target
  for _ in range(100):
    a = step(p, sm)
    assert a <= .4 + 1e-8
    assert a <= previous + .2 * p.dt + 1e-8
    sm['carState'].aEgo = previous = float(a)
  assert a == pytest.approx(.4)


@pytest.mark.parametrize('veto', ['brake', 'gas', 'health', 'stop', 'lead', 'curve'])
def test_continuous_clear_readmission(monkeypatch, veto):
  p, sm = setup(monkeypatch)
  set_speed(sm, 66)
  for _ in range(60):
    sm['carState'].aEgo = step(p, sm)
  def block(value):
    if veto == 'brake':
      sm['modelV2'].action.desiredAcceleration = -.021 if value else .05
    elif veto == 'gas':
      sm['carState'].gasPressed = value
    elif veto == 'health':
      sm.valid['modelV2'] = not value
    elif veto == 'stop':
      sm['modelV2'].action.shouldStop = value
    elif veto == 'lead':
      sm['radarState'].leadOne.present = value
      sm['radarState'].leadOne.dRel = 25.
      sm['radarState'].leadOne.vLead = 20.
    else:
      p.source = planner.TargetSource.curveSpeed if value else planner.TargetSource.cruise
  block(True)
  assert step(p, sm) <= .05 + 1e-8
  assert not p.speed_recovering
  block(False)
  # Repeated interruptions reset the whole interval; never a rolling vote.
  for _ in range(3):
    for _ in range(10):
      step(p, sm)
      assert not p.speed_recovering
    block(True)
    step(p, sm)
    block(False)
  for _ in range(19):
    step(p, sm)
    assert not p.speed_recovering
  step(p, sm)
  assert p.speed_recovering


@pytest.mark.parametrize('raw', [-.020001, -.14, -1., -3.])
def test_braking_never_waits_for_clear_interval(monkeypatch, raw):
  p, sm = setup(monkeypatch)
  for _ in range(60):
    sm['carState'].aEgo = step(p, sm)
  sm['modelV2'].action.desiredAcceleration = raw
  assert p._recover_model_speed(sm, False, 70 * planner.CV.MPH_TO_MS, raw, 0., Source.cruise, .4) == raw
  assert not p.speed_recovering and p.speed_recovery_clear_s == 0.


def simulate(monkeypatch, old=False, far=False, lag=.2, sag_deficit=.95):
  p, sm = setup(monkeypatch)
  if old:
    p._recover_model_speed = types.MethodType(baseline_methods()['_recover_model_speed'], p)
  target = 70. if far else 56.
  speed = 40. if far else 52.2
  sm['carState'].vCruise = target * planner.CV.MPH_TO_KPH
  acceleration = 0.
  sag = False
  rows = []
  for frame in range(2400):
    if not far:
      if speed >= target - sag_deficit:
        sag = True
      elif speed <= 52.2:
        sag = False
    raw = -.14 if sag else .02
    set_speed(sm, speed)
    sm['carState'].aEgo = acceleration
    sm['modelV2'].action.desiredAcceleration = raw
    command = step(p, sm)
    if sag:
      assert command <= raw + 1e-6  # no delayed response even in the closed loop
    new_accel = acceleration + min(1., p.dt / lag) * (command - acceleration)
    speed += new_accel * p.dt / planner.CV.MPH_TO_MS
    rows.append((frame * p.dt, speed, new_accel, (new_accel - acceleration) / p.dt, command))
    acceleration = new_accel
    if far and target - speed <= 8.:
      break
  return np.asarray(rows)


@pytest.mark.parametrize('lag', [.05, .2, .5])
def test_large_deficit_catchup_unchanged(monkeypatch, lag):
  before = simulate(monkeypatch, old=True, far=True, lag=lag)
  after = simulate(monkeypatch, far=True, lag=lag)
  np.testing.assert_allclose(before, after, rtol=0., atol=1e-12)


@pytest.mark.parametrize('sag_deficit', [.95, 1.5])
def test_cycle_c_closed_loop_comfort(monkeypatch, sag_deficit):
  before = simulate(monkeypatch, old=True, sag_deficit=sag_deficit)
  after = simulate(monkeypatch, sag_deficit=sag_deficit)
  assert after[:, 2].max() < before[:, 2].max() * .6
  assert abs(after[:, 3]).max() < abs(before[:, 3]).max() * .6
  assert np.ptp(after[:, 1]) < np.ptp(before[:, 1])


@pytest.mark.parametrize('source', [planner.TargetSource.cruise, planner.TargetSource.speedLimitAssist])
def test_target_raise_during_large_deficit_has_no_step_down(monkeypatch, source):
  p, sm = setup(monkeypatch)
  set_speed(sm, 58.)
  p.source = source
  for _ in range(100):
    sm['carState'].aEgo = step(p, sm)
  previous = p.output_a_target
  assert previous == pytest.approx(.7876224, abs=1e-6)
  sm['carState'].vCruise = 72 * planner.CV.MPH_TO_KPH
  for _ in range(40):
    sm['carState'].aEgo = step(p, sm)
    assert p.output_a_target == pytest.approx(previous, abs=1e-8)
    assert p.speed_recovering and p.speed_recovery_clear_s == 1.


def test_lower_target_applies_smaller_ceiling_without_clearance_reset(monkeypatch):
  p, sm = setup(monkeypatch)
  set_speed(sm, 58.)
  for _ in range(100):
    sm['carState'].aEgo = step(p, sm)
  sm['carState'].vCruise = 60 * planner.CV.MPH_TO_KPH
  assert step(p, sm) == pytest.approx(.2, abs=1e-6)
  assert p.speed_recovering and p.speed_recovery_clear_s == 1.
  sm['carState'].vCruise = 58 * planner.CV.MPH_TO_KPH
  assert step(p, sm) <= .05 + 1e-8
  assert not p.speed_recovering


@pytest.mark.parametrize('bypass', ['disengaged', 'legacy'])
def test_update_clears_earned_interval_on_reset_or_bypass(monkeypatch, bypass):
  p, sm = setup(monkeypatch)
  for _ in range(30):
    sm['carState'].aEgo = step(p, sm)
  assert p.speed_recovery_clear_s == 1. and p.speed_recovering
  if bypass == 'disengaged':
    sm['controlsState'].longControlState = 'off'
  else:
    p.params.model_controls_speed = False
    p.model_switch_frame = 0
  step(p, sm)
  assert p.speed_recovery_clear_s == 0. and not p.speed_recovering
  if bypass == 'disengaged':
    sm['controlsState'].longControlState = 'pid'
  else:
    p.params.model_controls_speed = True
    p.model_switch_frame = 0
  for _ in range(19):
    sm['carState'].aEgo = step(p, sm)
    assert not p.speed_recovering
  sm['carState'].aEgo = step(p, sm)
  assert p.speed_recovering and p.speed_recovery_clear_s == 1.


@pytest.mark.parametrize('deficit,weight', [(6., .5), (8., 1.)])
def test_blend_midpoint_and_full_authority_boundary(monkeypatch, deficit, weight):
  p, sm = setup(monkeypatch)
  set_speed(sm, 58.)
  step(p, sm)
  v = sm['carState'].vEgo
  # Independent expected values, not the production smoothstep expression.
  cruise_cap = float(planner.get_max_accel(v))
  cruise_jerk = float(np.interp(v, planner.J_CRUISE_BP, planner.J_CRUISE_VALS))
  ceiling = (1 - weight) * .4 + weight * cruise_cap
  jerk = (1 - weight) * .2 + weight * cruise_jerk
  previous = .05
  for frame in range(100):
    a = p._recover_model_speed(sm, False, v + deficit * planner.CV.MPH_TO_MS, .05, 0., Source.cruise, previous)
    assert a == pytest.approx(min(ceiling, previous + jerk * p.dt), abs=1e-10)
    if frame == 0:
      assert a < ceiling
    sm['carState'].aEgo = previous = float(a)
  assert a == pytest.approx(ceiling)


def test_steady_resistance_can_settle_short_without_reentry(monkeypatch):
  p, sm = setup(monkeypatch)
  sm['carState'].vCruise = 56 * planner.CV.MPH_TO_KPH
  sm['modelV2'].action.desiredAcceleration = 0.
  speed = 52.2
  accel = 0.
  entries = 0
  was_recovering = False
  for _ in range(2400):
    set_speed(sm, speed)
    sm['carState'].aEgo = accel
    command = step(p, sm)
    entries += p.speed_recovering and not was_recovering
    was_recovering = p.speed_recovering
    accel = command - .1  # fixed opposing load, not a road/grade-specific controller
    speed += accel * p.dt / planner.CV.MPH_TO_MS
  assert speed == pytest.approx(54.5, abs=.01)
  assert command == pytest.approx(.1, abs=.001)
  assert entries == 1 and p.speed_recovering
