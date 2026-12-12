"""Autospeed recovery: real planner selection with a deterministic MPC boundary."""
import numpy as np
import pytest

from . import host_env  # noqa: F401
from openpilot.cereal import log
from opendbc.car import structs
from openpilot.common.constants import CV
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup, Source
from openpilot.selfdrive.controls.lib.longitudinal_planner import get_max_accel, J_CRUISE_BP, J_CRUISE_VALS, TargetSource
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import speed_guard


def setup(monkeypatch, enabled=True):
  p, sm = _setup(monkeypatch, True, raw=.05, cruise=2., lead=2.)
  monkeypatch.setattr(p.params, 'get', lambda key, return_default=False: enabled)
  p.speed_guard = speed_guard.SpeedGuard()
  p.output_a_target = .05
  sm['carControl'] = structs.CarControl()
  sm['carState'].vEgo = 63 * CV.MPH_TO_MS
  sm['carState'].vCruise = 70 * CV.MPH_TO_KPH
  sm['radarState'].leadOne.present = False
  sm['selfdriveState'].personality = log.LongitudinalPersonality.aggressive
  # Recorded episode's biased, gradually falling forecast suppresses AccelBoost,
  # but does not predict the larger speed loss of a developing stop.
  times = np.asarray(ModelConstants.T_IDXS)
  sm['modelV2'].position.t = times.tolist()
  sm['modelV2'].position.x = ((sm['carState'].vEgo - 1.) * times).tolist()
  sm['modelV2'].velocity.x = (sm['carState'].vEgo - 1. + .05 * np.cos(times)).tolist()
  monkeypatch.setattr(p.curve_speed, 'update', lambda *args: 0.)
  return p, sm


def step(p, sm):
  # The native solver names lead0 even for its distant placeholder with no track.
  p.mpc.source = Source.lead0
  p.update(sm)
  return float(p.output_a_target)


def test_episode_three_recovers_with_cruise_limits(monkeypatch):
  p, sm = setup(monkeypatch)
  previous = .05
  for _frame in range(180):
    v = sm['carState'].vEgo
    a = step(p, sm)
    assert a <= get_max_accel(v) + 1e-8
    assert a <= previous + np.interp(v, J_CRUISE_BP, J_CRUISE_VALS) * .05 + 1e-8
    assert p.final_limiter.base_target == pytest.approx(70 * CV.MPH_TO_MS, abs=1e-5)
    sm['carState'].vEgo += a * .05
    sm['carState'].aEgo = a
    previous = a
    if sm['carState'].vEgo >= 69 * CV.MPH_TO_MS:
      break
  assert _frame * .05 < 7.


@pytest.mark.parametrize('block', ['developing', 'lead', 'curve', 'map', 'vision', 'shouldStop', 'brake', 'gas',
                                  'override', 'missingIntent', 'invalidIntent', 'notEnabled', 'unhealthy',
                                  'turnNonfinite', 'egoAccelNonfinite', 'vehicleInvalid',
                                  'radar', 'solver', 'fcw', 'curveOffset', 'forceDecel', 'disengaged', 'disabled', 'modelBrake'])
def test_constraints_revoke_recovery_in_same_cycle(monkeypatch, block):
  p, sm = setup(monkeypatch)
  for _ in range(30):
    step(p, sm)
  assert p.output_a_target > .5
  if block == 'developing':
    sm['modelV2'].velocity.x = np.linspace(28., 12., 33).tolist()
  elif block == 'lead':
    sm['radarState'].leadOne.present = True
    sm['radarState'].leadOne.dRel = 25.
    sm['radarState'].leadOne.vLead = 20.
  elif block in ('curve', 'map', 'vision'):
    p.source = {'curve': TargetSource.curveSpeed, 'map': TargetSource.sccMap, 'vision': TargetSource.sccVision}[block]
  elif block == 'shouldStop':
    sm['modelV2'].action.shouldStop = True
  elif block in ('brake', 'gas'):
    setattr(sm['carState'], block + 'Pressed', True)
  elif block == 'override':
    sm['carControl'].cruiseControl.override = True
  elif block == 'missingIntent':
    del sm.data['carControl']
  elif block == 'invalidIntent':
    sm.valid['carControl'] = False
  elif block == 'notEnabled':
    sm['selfdriveState'].enabled = False
  elif block == 'unhealthy':
    sm.valid['modelV2'] = False
  elif block == 'turnNonfinite':
    sm['carState'].steeringAngleDeg = float('nan')
  elif block == 'egoAccelNonfinite':
    sm['carState'].aEgo = float('nan')
  elif block == 'vehicleInvalid':
    sm.valid['vehicleParameters'] = False
  elif block == 'radar':
    sm.valid['radarState'] = False
  elif block == 'solver':
    p.mpc.solve_valid = False
  elif block == 'fcw':
    p.mpc.crash_cnt = 1
  elif block == 'curveOffset':
    monkeypatch.setattr(p.curve_speed, 'update', lambda *args: -.1)
  elif block == 'forceDecel':
    sm['controlsState'].forceDecel = True
  elif block == 'disengaged':
    sm['controlsState'].longControlState = 'off'
  elif block == 'disabled':
    monkeypatch.setattr(p.params, 'get', lambda *args, **kwargs: False)
    p.model_switch_frame = 0
  elif block == 'modelBrake':
    sm['modelV2'].action.desiredAcceleration = -.8
  a = step(p, sm)
  assert not p.speed_recovering
  assert a <= (.05 if block != 'modelBrake' else -.8) + 1e-6
  if block == 'shouldStop':
    assert p.output_should_stop


@pytest.mark.parametrize('enabled', [False, True])
def test_combined_path_never_uses_recovery(monkeypatch, enabled):
  p, sm = setup(monkeypatch, enabled)
  p.combined_speed.enabled = True
  p.speed_recovery_enabled = enabled
  assert p._recover_model_speed(sm, False, 32., .05, 0., Source.cruise, .4) == .05
  assert not p.speed_recovering


def test_default_and_live_disable(monkeypatch):
  p, sm = setup(monkeypatch, None)
  for _ in range(30):
    step(p, sm)
  assert p.speed_recovering
  monkeypatch.setattr(p.params, 'get', lambda *args, **kwargs: False)
  for _ in range(10):
    step(p, sm)
  assert not p.speed_recovering and p.output_a_target == pytest.approx(.05)


def test_small_deficit_does_not_start_recovery(monkeypatch):
  # Episode-two-like small positive requests before a developing stop must remain
  # with the model: a three-to-four mph shortfall alone is insufficient admission.
  p, sm = setup(monkeypatch)
  sm['carState'].vEgo = 66 * CV.MPH_TO_MS
  for _ in range(40):
    assert step(p, sm) == pytest.approx(.05)
    assert not p.speed_recovering
