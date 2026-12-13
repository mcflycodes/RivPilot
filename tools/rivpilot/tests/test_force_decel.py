"""ForceDecel port: real selection, deterministic MPC, and the pinned pre-port OFF update."""
import hashlib
import inspect
import textwrap

import numpy as np
import pytest

from . import host_env  # noqa: F401
from .test_speed_recovery import setup, step
from .test_sla_sign_confirmed_raise_combined import rig, camera, STEP  # noqa: F401
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture


@pytest.mark.parametrize('mode', ['model', 'legacy', 'combined'])
@pytest.mark.parametrize('source', [planner.TargetSource.cruise, planner.TargetSource.speedLimitAssist])
def test_force_decel_reaches_upstream_bound(monkeypatch, mode, source):
  if mode == 'combined':
    p, sm = fixture._setup_combined(monkeypatch, raw=1., cruise=0., lead=2.)
  else:
    p, sm = fixture._setup(monkeypatch, mode == 'model', raw=1., cruise=0., lead=2.)
  p.source = source
  sm['controlsState'].forceDecel = True
  for _ in range(100):
    p.update(sm)
    assert not getattr(p, 'speed_recovering', False)
  assert p.a_cruise == -1.2
  assert p.output_a_target == -1.2


def test_force_decel_revokes_active_recovery_until_released(monkeypatch):
  p, sm = setup(monkeypatch)
  for _ in range(30):
    step(p, sm)
  assert p.speed_recovering and p.output_a_target > .5
  sm['controlsState'].forceDecel = True
  for _ in range(120):
    step(p, sm)
    assert not p.speed_recovering
  assert p.a_cruise == -1.2 and p.output_a_target == -1.2


def test_force_decel_wins_over_sla_raise(rig):  # noqa: F811 (imported pytest fixture)
  camera(rig, 65)
  assert rig.drive(STEP, 60)[1] > 60
  rig.sm['controlsState'].forceDecel = True
  assert rig.drive(6., 60)[1] == 0.
  assert rig.planner.a_cruise == -1.2
  assert rig.planner.output_a_target <= -1.2


BRAKE_PRESERVATION = """    # Preserve every raw brake after curve, boost, easing and recovery, before
    # the minimum with cruise/MPC. No deadband: even weak braking is intent.
    raw_model_accel = sm['modelV2'].action.desiredAcceleration
    if raw_model_accel < 0.:
      output_a_target_e2e = min(raw_model_accel, output_a_target_e2e)
      self.speed_recovering = False
      self.speed_recovery_clear_s = 0.
"""


STOCK_BRAKE_PRESERVATION = """  # Combined's continuous OFF ceiling also feeds retained lead braking.
  if sm['modelV2'].action.desiredAcceleration < 0.:
    stock_model = min(sm['modelV2'].action.desiredAcceleration, stock_model)
"""


def pre_recovery_update_source():
  # Undo only the recovery bookkeeping edits; the original body hash is checked
  # by both callers, so a shared behavior regression cannot silently pass.
  source = textwrap.dedent(inspect.getsource(planner.LongitudinalPlanner.update)).rstrip()
  source = source.replace(BRAKE_PRESERVATION, "").replace(STOCK_BRAKE_PRESERVATION + "\n", "")
  source = source.replace('    self.speed_recovering = False\n    self.speed_recovery_clear_s = 0.',
                          '    self.speed_recovering = self.speed_recovery_tapering = False')
  source = source.replace('  else:\n    self.speed_recovery_clear_s = 0.  # No earned clearance across a model bypass.\n', '')
  return source


def pre_port_update():
  # Reconstruct ONLY the changed statements, then require the exact update body from
  # fd4930f9e6650da66cd78501388ec9dabd9523e6. The hash prevents a shared regression
  # from silently changing both sides. No git/network dependency in the test.
  source = pre_recovery_update_source()
  source = source.replace("min_accel = A_FORCE_DECEL_MIN if sm['controlsState'].forceDecel else A_CRUISE_MIN",
                          'min_accel = A_CRUISE_MIN')
  source = source.replace('min_accel = min(min_accel, A_CRUISE_MIN_SPEED_CAP)', 'min_accel = A_CRUISE_MIN_SPEED_CAP')
  assert hashlib.sha256(source.encode()).hexdigest() == 'ad343fe2bccfd12f7cd435f3b7c2f834acf9b06c09327d0ac0adccab37cc5987'
  namespace = {}
  exec(compile(source, '<fd4930f9-update>', 'exec'), vars(planner), namespace)
  return namespace['update']


def bits(p):
  scalars = [p.a_cruise, p.output_a_target, p.v_desired_filter.x]
  arrays = [p.v_desired_trajectory, p.a_desired_trajectory, p.j_desired_trajectory]
  return (np.asarray(scalars, dtype=np.float64).tobytes(), *(a.tobytes() for a in arrays),
          p.output_should_stop, p.mpc.source, p.model_controls_speed, p.combined_active,
          repr(p.final_limiter), repr(p.guard))


@pytest.mark.parametrize('mode', ['model', 'legacy', 'combined'])
def test_force_decel_off_bit_exact_randomized_frames(monkeypatch, mode):
  old_update = pre_port_update()
  def make():
    if mode == 'combined':
      return fixture._setup_combined(monkeypatch)
    return fixture._setup(monkeypatch, mode == 'model')
  current, sm = make()
  baseline, old_sm = make()
  rng = np.random.default_rng(781)
  # Exercise the ordinary cruise floor more often in legacy mode, retaining both cap sources.
  source_weights = [.8, .1, .1] if mode == 'legacy' else None
  for _ in range(300):
    speed, cruise, accel, angle = rng.uniform(6., 40.), rng.uniform(5., 45.), rng.uniform(0., 2.), rng.uniform(-10., 10.)
    source = rng.choice([planner.TargetSource.cruise, planner.TargetSource.speedLimitAssist, planner.TargetSource.sccMap], p=source_weights)
    for p, messages in ((current, sm), (baseline, old_sm)):
      messages['controlsState'].forceDecel = False
      messages['carState'].vEgo = speed
      messages['carState'].vCruise = cruise * 3.6
      messages['carState'].steeringAngleDeg = angle
      messages['modelV2'].action.desiredAcceleration = accel
      p.source = int(source)
    current.update(sm)
    old_update(baseline, old_sm)
    assert bits(current) == bits(baseline)
