"""Scheduled maintenance recovery, immediate vetoes, and a pinned pre-change oracle."""
import hashlib
import inspect
from pathlib import Path
import textwrap
import types

import numpy as np
import pytest

from .test_speed_recovery import setup, set_speed, step, Source
from .test_force_decel import bits
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture


def baseline_methods():
  recovery = Path(__file__).with_name('fixtures').joinpath('recovery_8a61cf15.txt').read_text().rstrip()
  assert hashlib.sha256(recovery.encode()).hexdigest() == '33e6ed7dce301413418ef4ac3556ff3c66fc8d85e6643445a550de015993c0f1'
  update = textwrap.dedent(inspect.getsource(planner.LongitudinalPlanner.update)).rstrip()
  assert hashlib.sha256(update.encode()).hexdigest() == 'b301d6a0ba97d21d1f6cba7d14374e8ea4340bd19f679221670cc1a7e25c5a93'
  namespace = {}
  exec(compile(recovery + '\n\n' + update, '<8a61cf15-baseline>', 'exec'), vars(planner), namespace)
  return namespace


@pytest.mark.parametrize('mode', ['model', 'legacy', 'combined'])
def test_recovery_off_bit_exact_randomized_frames(monkeypatch, mode):
  old = baseline_methods()
  def make():
    p, sm = fixture._setup_combined(monkeypatch) if mode == 'combined' else fixture._setup(monkeypatch, mode == 'model')
    monkeypatch.setattr(p.params, 'get', lambda *args, **kwargs: False)
    return p, sm
  current, sm = make()
  baseline, old_sm = make()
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
    current.update(sm)
    old['update'](baseline, old_sm)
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
    sm['carState'].aEgo = previous = a
  assert a == pytest.approx(.4)


@pytest.mark.parametrize('veto', ['brake', 'gas', 'health', 'stop', 'target'])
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
    else:
      sm['carState'].vCruise = (72 if value else 70) * planner.CV.MPH_TO_KPH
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


def simulate(monkeypatch, old=False, far=False, lag=.2):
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
      if speed >= 55.05:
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


def test_cycle_c_closed_loop_comfort(monkeypatch):
  before = simulate(monkeypatch, old=True)
  after = simulate(monkeypatch)
  assert after[:, 2].max() < before[:, 2].max() * .6
  assert abs(after[:, 3]).max() < abs(before[:, 3]).max() * .6
  assert np.ptp(after[:, 1]) < np.ptp(before[:, 1])
