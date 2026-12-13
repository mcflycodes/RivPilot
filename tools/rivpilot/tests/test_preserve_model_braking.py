"""Bias never weakens braking; final caps preserve the recovery dither band."""

import numpy as np
import pytest

from .test_force_decel import bits
from .braking_reference import baseline_update, baseline_boost, use_baseline_boost
from .test_speed_recovery import setup, step
from openpilot.cereal import log
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture

PERSONALITIES = ['relaxed', 'standard', 'aggressive']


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
  use_baseline_boost(baseline)
  rng = np.random.default_rng(2481)
  retained_frames = 0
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
    retained_frames += current.model_controls_speed
    assert bits(current) == bits(baseline)
    assert current.speed_recovering == baseline.speed_recovering
    assert current.accel_boost.bias_filter.x == baseline.accel_boost.bias_filter.x
  if combined and not legacy:
    assert retained_frames == 0  # These nonnegative-only cases cover cruise, not the cap.


@pytest.mark.parametrize('personality', PERSONALITIES)
@pytest.mark.parametrize('combined', [False, True])
@pytest.mark.parametrize('condition', ['clear', 'curve', 'lead', 'stop', 'invalid', 'invalidCurve', 'transition'])
def test_braking_beyond_dither_band_never_weakened(monkeypatch, personality, combined, condition):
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
    if p.model_controls_speed and raw < planner.SPEED_RECOVERY_BRAKE_ACCEL:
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
    if raw < planner.SPEED_RECOVERY_BRAKE_ACCEL:
      assert p.output_a_target <= sm['modelV2'].action.desiredAcceleration
      assert not p.speed_recovering
  if personality != 'relaxed':
    assert p.accel_boost.bias_filter.x > 0.  # Exercise the actual bias defect.


@pytest.mark.parametrize('personality', PERSONALITIES)
def test_boost_bias_never_weakens_negative_action_and_preserves_nonnegative_bits(monkeypatch, personality):
  from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
  p, sm = setup(monkeypatch)
  sm['selfdriveState'].personality = getattr(log.LongitudinalPersonality, personality)
  new, old = AccelBoost(), AccelBoost()
  old_update = baseline_boost()
  rng = np.random.default_rng(987)
  for _ in range(1000):
    trajectory(sm, rng.uniform(-.5, 2.))
    raw = float(rng.choice([-.003, -.02, -.0544, -.8, 0., .2, 1.]))
    curve = float(rng.choice([0., 0., -.1, .1]))
    adjusted = raw + curve
    actual = new.update(sm, adjusted, curve)
    before = old_update(old, sm, adjusted, curve)
    if raw >= 0.:
      assert np.float64(actual).tobytes() == np.float64(before).tobytes()
    if adjusted < 0.:
      assert actual == adjusted
    assert new.bias_filter.x == old.bias_filter.x


@pytest.mark.parametrize('personality', PERSONALITIES)
@pytest.mark.parametrize('raw', [-.003, -.02, -.020001, -.2, -1.2])
def test_combined_on_cap_is_exercised_after_admission(monkeypatch, personality, raw):
  from .braking_reference import same_state_planner
  p, sm = fixture._setup_combined(monkeypatch, raw=-1.2, lead=2.)
  sm['selfdriveState'].personality = getattr(log.LongitudinalPersonality, personality)
  for _ in range(30):
    p.update(sm)
  assert p.combined_active and p.model_controls_speed
  sm['modelV2'].action.desiredAcceleration = raw
  # A synthetic positive curve adjustment makes both cap locations observable;
  # entry easing supplies another positive adjustment to the model candidate.
  monkeypatch.setattr(p.curve_speed, 'update', lambda *args: .15)
  p.model_switch_blending = True
  p.model_switch_prev_a = 1.
  old = same_state_planner(p)
  use_baseline_boost(old)
  baseline_update()(old, sm)
  p.update(sm)
  assert p.combined_active and p.model_controls_speed
  model = next(c.accel for c in p.final_limiter.candidates if c.kind == 'model')
  old_model = next(c.accel for c in old.final_limiter.candidates if c.kind == 'model')
  if raw < planner.SPEED_RECOVERY_BRAKE_ACCEL:
    assert old_model > sm['modelV2'].action.desiredAcceleration
    assert model <= sm['modelV2'].action.desiredAcceleration
  else:
    assert bits(p) == bits(old)  # Neither cap may erase dither-band easing.
  assert p.output_a_target <= min(c.accel for c in p.final_limiter.candidates)
