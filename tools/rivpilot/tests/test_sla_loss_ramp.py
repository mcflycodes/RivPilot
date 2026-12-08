"""Loss and requalification regression: synthetic schedules, no private route data.

The half-second outage followed by a two-second reacquisition covers the observed
failure shape. Exact private log replay is kept outside the public repository.
"""
import random
import unittest
from unittest import mock

from .test_sla import DT_MDL, MPH, STEP, MessageRig
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import limit_freshness


class TestLossRamp(unittest.TestCase):
  def rig(self, limit=65., selection=30.):
    r = MessageRig("setUp")
    r.setUp()
    self.addCleanup(r.doCleanups)
    r.set_speed = selection
    r.sm["liveMapDataSP"].speedLimit = limit * MPH
    r.drive(STEP, 50)
    return r

  def assert_ramp(self, values, start, cap):
    for value in values:
      self.assertAlmostEqual(value, max(cap, start - 0.025), places=7)
      start = value

  def test_half_second_flicker_requalifies_without_selection_step(self):
    for limit, selection in ((45., 25.), (65., 30.), (65., 68.)):
      r = self.rig(limit, selection)
      before = r.planner.output_v_target
      r.freeze()
      for _ in range(10):
        self.assertAlmostEqual(r.drive(DT_MDL, 50)[1] * MPH, before)
      r.mapd_publishing = True
      recovered = [r.drive(DT_MDL, 50)[1] * MPH for _ in range(41)]
      for target in recovered[:30]:
        self.assertAlmostEqual(target, before)
      self.assert_ramp(recovered[30:40], before, selection * MPH)
      self.assertAlmostEqual(recovered[40], before)
      r.doCleanups()

  def test_random_flicker_no_large_drop_without_qualified_lower_limit(self):
    for seed in range(12):
      rng = random.Random(seed)
      r = self.rig()
      previous = r.planner.output_v_target
      candidate, since = 65., r.now - 2.
      for _ in range(300):
        # Independent observations: unavailable, same value, or a lower/higher map candidate.
        value = rng.choice((0., 25., 45., 65., 75.)) if rng.random() < .12 else candidate
        r.mapd_publishing = True
        r.sm["liveMapDataSP"].speedLimit = value * MPH
        r.sm["liveMapDataSP"].speedLimitValid = value > 0.
        target = r.drive(DT_MDL, 50)[1] * MPH
        if value != candidate or value == 0.:
          since = r.now
        qualified = value > 0. and r.now - since >= 2.
        if previous - target > .025 + 1e-8:
          self.assertTrue(qualified, (seed, r.now, value, previous, target))
          self.assertAlmostEqual(target, min(85., value * 1.15) * MPH)
        if not qualified:
          self.assertLessEqual(target, previous + 1e-8)
        candidate, previous = value, target
      r.doCleanups()

  def test_long_loss_converges_and_cannot_chain_grace(self):
    r = self.rig()
    initial = r.planner.output_v_target
    values = []
    for frame in range(1000):
      r.freeze()
      if frame % 31 == 30:
        r.mapd_publishing = True  # single fresh frame cannot renew qualification or stop the ramp
      values.append(r.drive(DT_MDL, 50)[1] * MPH)
    for target in values[:40]:
      self.assertAlmostEqual(target, initial)
    self.assert_ramp(values[40:], initial, 30 * MPH)
    self.assertAlmostEqual(values[-1], 30 * MPH)

  def test_stall_cannot_accumulate_a_target_step(self):
    r = self.rig()
    r.freeze()
    before = r.planner.output_v_target
    r.jump(600.)
    target = r.drive(DT_MDL, 50)[1] * MPH
    self.assertAlmostEqual(before - target, .025)
    r.jump(600.)
    self.assertAlmostEqual(target - r.drive(DT_MDL, 50)[1] * MPH, .025)

  def test_driver_forced_zero_and_independent_lowering_still_win(self):
    r = self.rig()
    r.freeze()
    r.drive(3., 50)
    r.tick()
    self.assertEqual(r.planner.update_targets(r.sm, 50 * MPH, 0., 0.)[0], 0.)
    r.planner.scc.vision.output_v_target = 10 * MPH
    self.assertAlmostEqual(r.drive(DT_MDL, 50)[1], 10.)
    r.planner.scc.vision.output_v_target = 255.
    self.assertAlmostEqual(r.drive(DT_MDL, 50, 29.)[1], 29.)
    self.assertIsNone(r.planner.fresh_limit.last_target)

  def test_rate_mutations_are_detected(self):
    for rate in (0., 1., 1000.):
      with mock.patch.object(limit_freshness, "LOSS_DECEL", rate):
        r = self.rig()
        r.freeze()
        start = r.planner.output_v_target
        r.drive(2., 50)
        value = r.drive(DT_MDL, 50)[1] * MPH
        with self.assertRaises(AssertionError):
          self.assert_ramp([value], start, 30 * MPH)
        r.doCleanups()

  def test_shortened_hold_mutation_is_detected(self):
    r = self.rig()
    r.sm["liveMapDataSP"].speedLimit = 25 * MPH
    before = r.planner.output_v_target
    with mock.patch.object(limit_freshness, "HOLD", 0.):
      target = r.drive(DT_MDL, 50)[1] * MPH
      with self.assertRaises(AssertionError):
        self.assertLessEqual(before - target, .025 + 1e-8)
