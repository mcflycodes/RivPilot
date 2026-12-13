"""Lead-state fallback math, independent of solver availability; native cases cover the planner."""
from types import SimpleNamespace

import numpy as np
import pytest

from tools.rivpilot.replay import planner_oracle  # noqa: F401  (host-only solver import seam)
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import long_mpc as mpc


def trajectory(speed, gap, lead_speed, braking, model_accel=2., probability=1.):
  planner = object.__new__(mpc.LongitudinalMpc)
  planner.x0 = np.array([0., speed, 0.])
  radar = SimpleNamespace(present=True, dRel=gap, vLead=lead_speed, aLeadK=braking, aLeadTau=.1, modelProb=probability)
  model = SimpleNamespace(a=[model_accel] * 6)
  return planner.process_lead(model, radar)


def test_standstill_fallback_uses_radar_despite_optimistic_model():
  expected = np.column_stack((np.full(mpc.N + 1, mpc.STOP_DISTANCE), np.zeros(mpc.N + 1)))
  np.testing.assert_allclose(trajectory(0., mpc.STOP_DISTANCE, 0., 0.), expected)


@pytest.mark.parametrize('gap', [6., 6.125, 6.25, 6.375, 6.5])
def test_standstill_distance_blend(gap):
  fused = mpc.LongitudinalMpc.integrate_lead(gap, 0., 2. * (1. - mpc.RADAR_RESIDUAL_W))
  radar = np.column_stack((np.full(mpc.N + 1, gap), np.zeros(mpc.N + 1)))
  weight = (6.5 - gap) / .5
  np.testing.assert_allclose(trajectory(0., gap, 0., 0.), (1. - weight) * fused + weight * radar)


def test_measured_hard_braking_enables_full_radar_fallback():
  # 20 m/s at a 1.25-second gap: measured -6 requires full fallback;
  # assuming only the ego's -3.5 would still trust the optimistic model.
  fused = trajectory(20., 25., 20., -6.)
  radar = trajectory(20., 25., 20., -6., probability=0.)
  np.testing.assert_allclose(fused, radar)


def test_distant_lead_retains_model_trajectory():
  fused = trajectory(20., 200., 20., 0.)
  expected = mpc.LongitudinalMpc.integrate_lead(200., 20., 2. * (1. - mpc.RADAR_RESIDUAL_W))
  np.testing.assert_allclose(fused, expected)
