"""Speed Limit Assist patches (sla-*): allowed on Rivian, automatic at all speeds, limit + 15%.

Tests for the Speed Limit Assist patches. Drives the real SpeedLimitAssist
state machine through the real LongitudinalPlannerSP.update_targets (so the planner's cruise source,
sla-follows, is exercised rather than grepped), on a Rivian R1 with openpilot longitudinal and the
truck's PCM-style cruise (CarParams pcmCruise True, as configured in this fixture). Settings
come from an in-memory store with owner's choices: Assist mode, percentage offset, +15%. Fails on
stock code.
"""
import unittest
from types import SimpleNamespace
from unittest import mock

from . import host_env
from opendbc.car.rivian.interface import CarInterface as RivianInterface
from opendbc.car.rivian.values import CAR as RIVIAN
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.selfdrive.controls.lib import longitudinal_planner
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import helpers, speed_limit_assist, speed_limit_resolver
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode, OffsetType
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import ACTIVE_STATES, SpeedLimitAssist
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

AssistState = custom.LongitudinalPlanSP.SpeedLimit.AssistState
PlanSource = custom.LongitudinalPlanSP.LongitudinalPlanSource
MPH = CV.MPH_TO_MS
OFFSET_PCT = 15  # owner, 2026-12-06
TRUCK_PCM_CRUISE = True  # Rivian R1T CarParams pcmCruise on owner's truck
UNCONSTRAINED = 255.  # m/s, for the planner sources this test does not exercise


def owner_settings():
  return host_env.MemoryParams({
    "SpeedLimitMode": int(Mode.assist), "IsMetric": False, "IsReleaseSpBranch": False,
    "SpeedLimitOffsetType": int(OffsetType.percentage), "SpeedLimitValueOffset": OFFSET_PCT,
  })


def truck_car_params():
  CP = RivianInterface.get_non_essential_params(RIVIAN.RIVIAN_R1)
  CP_SP = RivianInterface.get_non_essential_params_sp(CP, RIVIAN.RIVIAN_R1)
  CP.openpilotLongitudinalControl = True
  CP.pcmCruise = TRUCK_PCM_CRUISE
  return CP, CP_SP


def make_planner(sla):
  """A LongitudinalPlannerSP whose only live source is SLA (plus the cruise target)."""
  planner = longitudinal_planner.LongitudinalPlannerSP.__new__(longitudinal_planner.LongitudinalPlannerSP)
  planner.events_sp = EventsSP()
  planner.sla = sla
  planner.mpc = SimpleNamespace()
  planner.resolver = SimpleNamespace(update=lambda *a: None, speed_limit=0., speed_limit_final_last=0.,
                                     speed_limit_valid=True, speed_limit_last_valid=True, distance=0.)
  idle = SimpleNamespace(output_v_target=UNCONSTRAINED, output_a_target=0.)
  governor = SimpleNamespace(output_v_target=UNCONSTRAINED, output_a_target=0., throttle_scale=lambda: 1.)
  planner.scc = SimpleNamespace(update=lambda *a: None, curve=idle, vision=idle, map=idle, governor=governor)
  return planner


def car_state(set_speed_mph):
  return {
    "carState": SimpleNamespace(vCruiseCluster=set_speed_mph * MPH * CV.MS_TO_KPH),
    "carControl": SimpleNamespace(enabled=True, cruiseControl=SimpleNamespace(override=False)),
  }


class SlaTestCase(unittest.TestCase):
  def setUp(self):
    # never the device's real settings
    for module in (helpers, speed_limit_assist, speed_limit_resolver, longitudinal_planner):
      patcher = mock.patch.object(module, "Params", host_env.MemoryParams)
      patcher.start()
      self.addCleanup(patcher.stop)
    self.CP, self.CP_SP = truck_car_params()


class TestAvailabilityAndOffset(SlaTestCase):
  def test_allowed_on_rivian(self):
    params = owner_settings()
    self.assertTrue(helpers.set_speed_limit_assist_availability(self.CP, self.CP_SP, params), "SLA blocked on Rivian")
    self.assertEqual(params.get("SpeedLimitMode"), int(Mode.assist), "SpeedLimitMode forced back from Assist")

  def test_percentage_offset(self):
    res = SpeedLimitResolver.__new__(SpeedLimitResolver)
    res.offset_type, res.offset_value = int(OffsetType.percentage), OFFSET_PCT
    for lim in (25, 45, 75):
      with self.subTest(limit_mph=lim):
        res.speed_limit = lim * MPH
        self.assertAlmostEqual((lim * MPH + res._get_speed_limit_offset()) / MPH, lim * 1.15, delta=0.01)


class TestFollowsTheLimit(SlaTestCase):
  def setUp(self):
    super().setUp()
    self.sla = SpeedLimitAssist(self.CP, self.CP_SP)
    self.sla.params = owner_settings()
    self.planner = make_planner(self.sla)
    self.set_speed = 68.  # mph, the driver's own set speed; this PCM-style cruise never rewrites it

  def drive(self, seconds, limit_mph, v_ego_mph, set_by_hand=None):
    """Run the planner at the model rate; set_by_hand is a manual set-speed change."""
    if set_by_hand is not None:
      self.set_speed = set_by_hand
    self.planner.resolver.speed_limit = limit_mph * MPH
    self.planner.resolver.speed_limit_final_last = limit_mph * (1 + OFFSET_PCT / 100) * MPH
    v_target = None
    for _ in range(int(seconds / DT_MDL)):
      v_target, _a = self.planner.update_targets(car_state(self.set_speed), v_ego_mph * MPH, 0., self.set_speed * MPH)
    return self.sla.state, v_target / MPH

  def test_drive_sequence(self):
    self.assertEqual(self.sla.pcm_op_long, TRUCK_PCM_CRUISE, "SLA not on the truck's PCM path")
    steps = [
      # (what, seconds, limit, v_ego, set by hand, want active, want target mph)
      ("engaged in a 25 zone with set speed 68: follows the limit, no button press", 2., 25, 30, None, True, 28.75),
      ("25 -> 35 under 50 mph: changes by itself (sla-all-speeds)", 2., 35, 28, None, True, 40.25),
      ("35 -> 75: target above the 68 set speed (sla-follows)", 2., 75, 40, None, True, 86.25),
      ("75 -> 45", 2., 45, 80, None, True, 51.75),
      ("driver sets 60 by hand: 60 is kept", 2., 45, 50, 60., False, 60.),
      ("next limit change 45 -> 55: follows again (sla-rearm)", 2., 55, 58, None, True, 63.25),
    ]
    for what, seconds, limit, v_ego, by_hand, want_active, want_target in steps:
      with self.subTest(what):
        state, target = self.drive(seconds, limit, v_ego, by_hand)
        if want_active:
          self.assertIn(state, ACTIVE_STATES)
        else:
          self.assertEqual(state, AssistState.inactive)
        self.assertAlmostEqual(target, want_target, delta=0.05)


class TestPlannerCruiseSource(SlaTestCase):
  """sla-follows: the cruise target is SLA's while SLA is active and v_cruise > 0."""

  def plan(self, *, active, sla_mph, v_cruise_mph):
    sla = SimpleNamespace(update=lambda *a: None, is_active=active, output_v_target=sla_mph * MPH, output_a_target=0.)
    planner = make_planner(sla)
    v_target, _a = planner.update_targets(car_state(v_cruise_mph), 50 * MPH, 0., v_cruise_mph * MPH)
    return planner.source, v_target / MPH

  def test_active_sla_above_set_speed_wins(self):
    source, target = self.plan(active=True, sla_mph=86.25, v_cruise_mph=68)
    self.assertEqual(source, PlanSource.cruise)
    self.assertAlmostEqual(target, 86.25, delta=1e-6)

  def test_forced_slowdown_still_wins(self):
    # driver monitoring's forced slowdown sets v_cruise to 0; SLA must not override it
    _source, target = self.plan(active=True, sla_mph=86.25, v_cruise_mph=0)
    self.assertEqual(target, 0.)

  def test_inactive_sla_keeps_set_speed(self):
    _source, target = self.plan(active=False, sla_mph=86.25, v_cruise_mph=68)
    self.assertAlmostEqual(target, 68., delta=1e-6)


if __name__ == "__main__":
  unittest.main()
