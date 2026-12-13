"""Raw braking survives every augmentation; nonnegative actions keep the pinned behavior."""
import hashlib
import inspect
import textwrap

import numpy as np
import pytest

from .test_force_decel import BRAKE_PRESERVATION, STOCK_BRAKE_PRESERVATION, bits
from .test_speed_recovery import setup, step
from openpilot.cereal import log
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture

PERSONALITIES = ['relaxed', 'standard', 'aggressive']


def baseline_update():
  source = textwrap.dedent(inspect.getsource(planner.LongitudinalPlanner.update)).rstrip()
  source = source.replace(BRAKE_PRESERVATION, '').replace(STOCK_BRAKE_PRESERVATION + '\n', '')
  assert hashlib.sha256(source.encode()).hexdigest() == '5e4c785e3e407634db07edbdc481e05edaaa87bd997afc94034a017b665e0981'
  namespace = {}
  exec(compile(source, '<cc791d7044-update>', 'exec'), vars(planner), namespace)
  return namespace['update']


def trajectory(sm, ahead=0.):
  times = np.asarray(ModelConstants.T_IDXS)
  speed = sm['carState'].vEgo
  sm['modelV2'].position.t = times.tolist()
  sm['modelV2'].position.x = ((speed + ahead) * times).tolist()
  sm['modelV2'].velocity.x = np.full(len(times), speed + ahead).tolist()


@pytest.mark.parametrize('personality', PERSONALITIES)
@pytest.mark.parametrize('combined', [False, True])
@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('recovery', [False, True])
def test_nonnegative_bit_exact_randomized_frames(monkeypatch, personality, combined, legacy, recovery):
  old_update = baseline_update()
  def make():
    p, sm = fixture._setup_combined(monkeypatch) if combined else setup(monkeypatch, recovery)
    p.params.model_controls_speed = not legacy
    monkeypatch.setattr(p.params, 'get', lambda *args, **kwargs: recovery)
    sm['selfdriveState'].personality = getattr(log.LongitudinalPersonality, personality)
    return p, sm
  current, sm = make()
  baseline, old_sm = make()
  rng = np.random.default_rng(2481)
  for frame in range(400):
    speed, cruise, raw, angle, ahead, curve = (rng.uniform(12., 35.), rng.uniform(18., 40.),
                                            rng.uniform(0., 2.), rng.uniform(-5., 5.),
                                            rng.uniform(-1., 2.), rng.choice([0., 0., -.15]))
    if frame % 10 == 0:
      raw = 0.  # Include the exact boundary, not just positive random values.
    for p, messages in ((current, sm), (baseline, old_sm)):
      messages['carState'].vEgo = speed
      messages['carState'].vCruise = cruise * 3.6
      messages['carState'].steeringAngleDeg = angle
      messages['modelV2'].action.desiredAcceleration = raw
      trajectory(messages, ahead)
      monkeypatch.setattr(p.curve_speed, 'update', lambda *args, offset=curve: offset)
    current.update(sm)
    old_update(baseline, old_sm)
    assert bits(current) == bits(baseline)
    assert current.speed_recovering == baseline.speed_recovering
    assert current.accel_boost.bias_filter.x == baseline.accel_boost.bias_filter.x


@pytest.mark.parametrize('personality', PERSONALITIES)
@pytest.mark.parametrize('combined', [False, True])
@pytest.mark.parametrize('condition', ['clear', 'curve', 'lead', 'stop', 'invalid', 'invalidCurve', 'transition'])
def test_negative_raw_never_weakened(monkeypatch, personality, combined, condition):
  p, sm = fixture._setup_combined(monkeypatch, raw=-.01) if combined else setup(monkeypatch)
  sm['selfdriveState'].personality = getattr(log.LongitudinalPersonality, personality)
  trajectory(sm)
  monkeypatch.setattr(p.curve_speed, 'update', lambda *args: -.1 if condition == 'curve' else float('nan') if condition == 'invalidCurve' else 0.)
  if condition == 'lead':
    p.mpc.a_solution[:] = -2.
  if condition == 'stop':
    sm['modelV2'].action.shouldStop = True
  if condition == 'invalid':
    sm.valid['modelV2'] = False
  # Weak action/constant-speed forecast disagreement, plus stronger brakes and
  # values on both sides of the existing recovery veto. No private drive inputs.
  for raw in [-.0544, -.028, -.020001, -.02, -.019, -.003, -1e-7, -.8] * 20:
    sm['modelV2'].action.desiredAcceleration = raw
    if condition == 'transition':
      p.model_switch_blending = True
      p.model_switch_prev_a = 1.
    step(p, sm)
    candidates = p.final_limiter.candidates
    models = [c.accel for c in candidates if c.kind == 'model']
    if p.model_controls_speed:
      assert models and models[0] <= sm['modelV2'].action.desiredAcceleration
      assert not p.speed_recovering
    assert p.output_a_target <= min(c.accel for c in candidates)


@pytest.mark.parametrize('personality', PERSONALITIES)
def test_constant_speed_weak_brake_sequence(monkeypatch, personality):
  p, sm = setup(monkeypatch)
  sm['selfdriveState'].personality = getattr(log.LongitudinalPersonality, personality)
  trajectory(sm)
  for raw in [.1] * 100 + [-.0544, -.04, -.019, -.003] * 40:
    sm['modelV2'].action.desiredAcceleration = raw
    step(p, sm)
    if raw < 0.:
      assert p.output_a_target <= sm['modelV2'].action.desiredAcceleration
      assert not p.speed_recovering
  if personality != 'relaxed':
    assert p.accel_boost.bias_filter.x > 0.  # Exercise the actual bias defect.
