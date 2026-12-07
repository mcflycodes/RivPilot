"""Speed Limit Assist patches (sla-*): allowed on Rivian, automatic at all speeds, limit + 15%, and
only ever raised by a limit whose data is live now (sla-fresh).

Tests for the Speed Limit Assist patches. Drives the real SpeedLimitAssist
state machine through the real LongitudinalPlannerSP.update_targets (so the planner's cruise source,
sla-follows, is exercised rather than grepped), on a Rivian R1 with openpilot longitudinal and the
truck's PCM-style cruise (CarParams pcmCruise True, as configured in this fixture). Settings
come from an in-memory store with owner's choices: Assist mode, percentage offset, +15%. Fails on
stock code.
"""
import time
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
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import helpers, limit_freshness, speed_limit_assist, speed_limit_resolver
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode, OffsetType, Policy
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import ACTIVE_STATES, SpeedLimitAssist
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

AssistState = custom.LongitudinalPlanSP.SpeedLimit.AssistState
LimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source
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
  planner.resolver = SimpleNamespace(update=lambda *a: None, speed_limit=0., speed_limit_final_last=0., source=LimitSource.map,
                                     speed_limit_valid=True, speed_limit_last_valid=True, distance=0.)
  idle = SimpleNamespace(output_v_target=UNCONSTRAINED, output_a_target=0.)
  governor = SimpleNamespace(output_v_target=UNCONSTRAINED, output_a_target=0., throttle_scale=lambda: 1.)
  planner.scc = SimpleNamespace(update=lambda *a: None, curve=idle, vision=idle, map=idle, governor=governor)
  return planner


class Messages(dict):
  """Stand-in for the planner's SubMaster: messages by service, plus the liveness the fork's
  limit_freshness reads (alive, valid, receive time), all live unless a test says otherwise."""

  def __init__(self, entries, now=None):
    super().__init__(entries)
    now = time.monotonic() if now is None else now
    self.alive = dict.fromkeys(entries, True)
    self.valid = dict.fromkeys(entries, True)
    self.recv_time = dict.fromkeys(entries, now)


def car_state(set_speed_mph, engaged=True):
  return Messages({
    "carState": SimpleNamespace(vCruiseCluster=set_speed_mph * MPH * CV.MS_TO_KPH),
    "carControl": SimpleNamespace(enabled=engaged, cruiseControl=SimpleNamespace(override=False)),
    "carStateSP": SimpleNamespace(speedLimit=0.),
    "liveMapDataSP": SimpleNamespace(),
  })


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

  def drive(self, seconds, limit_mph, v_ego_mph, set_by_hand=None, engaged=True):
    """Run the planner at the model rate; set_by_hand is a manual set-speed change. limit_mph 0 is a
    limit the resolver no longer has (map data expired or invalid): like the real resolver, the
    stand-in then reports no current limit but still remembers the last one."""
    if set_by_hand is not None:
      self.set_speed = set_by_hand
    resolver = self.planner.resolver
    resolver.speed_limit = limit_mph * MPH
    resolver.speed_limit_valid = limit_mph > 0
    if limit_mph > 0:
      resolver.speed_limit_final_last = limit_mph * (1 + OFFSET_PCT / 100) * MPH
    v_target = None
    for _ in range(int(seconds / DT_MDL)):
      v_target, _a = self.planner.update_targets(car_state(self.set_speed, engaged), v_ego_mph * MPH, 0., self.set_speed * MPH)
    return self.sla.state, v_target / MPH

  def check(self, steps):
    for what, seconds, limit, v_ego, by_hand, engaged, want_active, want_target in steps:
      with self.subTest(what):
        state, target = self.drive(seconds, limit, v_ego, by_hand, engaged)
        if want_active:
          self.assertIn(state, ACTIVE_STATES)
        else:
          self.assertNotIn(state, ACTIVE_STATES)
        self.assertAlmostEqual(target, want_target, delta=0.05)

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

  # sla-fresh: a limit the resolver only remembers (map data expired or invalid) must never re-arm
  # SLA, activate it, or raise the target above the driver's set speed. Only a limit held now can.
  def test_lost_limit_does_not_rearm_after_manual_set_speed(self):
    self.check([
      # (what, seconds, limit, v_ego, set by hand, engaged, want active, want target mph)
      ("75 zone, set 68: follows 86.25", 2., 75, 70, None, True, True, 86.25),
      ("driver sets 30 by hand: 30 is kept", 2., 75, 40, 30., True, False, 30.),
      ("map data expires: the remembered 75 does not re-arm, 30 stands", 2., 0, 30, None, True, False, 30.),
      ("the same 75 comes back: still not a new limit, 30 stands", 2., 75, 30, None, True, False, 30.),
      ("a new limit, 55, held now: re-arms and follows (sla-rearm)", 2., 55, 30, None, True, True, 63.25),
    ])

  def test_lost_limit_does_not_activate_on_reengagement(self):
    self.check([
      ("75 zone, set 68: follows 86.25", 2., 75, 70, None, True, True, 86.25),
      ("driver sets 30 by hand: 30 is kept", 2., 75, 40, 30., True, False, 30.),
      ("map data expires", 2., 0, 30, None, True, False, 30.),
      ("disengaged", 2., 0, 30, None, False, False, 30.),
      ("re-engaged at 30 with only a remembered limit: no activation, 30 stands", 2., 0, 30, None, True, False, 30.),
      ("a limit held now, 75: SLA may follow it again", 2., 75, 30, None, True, True, 86.25),
    ])

  def test_limit_held_now_is_followed_and_a_lost_one_is_not(self):
    self.check([
      ("75 zone, set 68: follows 86.25", 2., 75, 70, None, True, True, 86.25),
      ("map data expires while following: back to the driver's 68", 2., 0, 80, None, True, True, 68.),
      ("map data returns with 75: follows again", 2., 75, 70, None, True, True, 86.25),
    ])


class TestPlannerCruiseSource(SlaTestCase):
  """sla-follows: the cruise target is SLA's while SLA is active and v_cruise > 0."""

  def plan(self, *, active, sla_mph, v_cruise_mph, limit_now=True):
    sla = SimpleNamespace(update=lambda *a: None, is_active=active, output_v_target=sla_mph * MPH, output_a_target=0.)
    planner = make_planner(sla)
    planner.resolver.speed_limit = 75 * MPH if limit_now else 0.  # a remembered limit: speed_limit_last_valid stays True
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

  def test_remembered_limit_does_not_override_set_speed(self):
    # sla-fresh: SLA still active on a limit the resolver only remembers; the driver's 30 stands
    _source, target = self.plan(active=True, sla_mph=86.25, v_cruise_mph=30, limit_now=False)
    self.assertAlmostEqual(target, 30., delta=1e-6)


class TestLimitFreshness(SlaTestCase):
  """sla-fresh through the real SpeedLimitResolver: the map limit raises the target only while the
  liveMapDataSP message is alive, valid and recent. A frozen message with a real GPS epoch timestamp is
  the case upstream's own age check cannot see (it subtracts an epoch time from a monotonic clock)."""

  EPOCH_MS = 1_796_688_000_000.  # a synthetic GPS epoch time, in the liveMapDataSP format

  def setUp(self):
    super().setUp()
    settings = owner_settings()
    settings.put("SpeedLimitPolicy", int(Policy.map_data_only))
    self.sla = SpeedLimitAssist(self.CP, self.CP_SP)
    self.sla.params = settings
    self.planner = make_planner(self.sla)
    with mock.patch.object(speed_limit_resolver, "Params", return_value=settings):
      self.planner.resolver = SpeedLimitResolver()
    self.now = 1000.  # the monotonic clock, under the test's control
    clock = mock.patch.object(limit_freshness.time, "monotonic", side_effect=lambda: self.now)
    clock.start()
    self.addCleanup(clock.stop)
    self.set_speed = 68.
    self.sm = car_state(self.set_speed, engaged=True)
    self.sm["gpsLocation"] = SimpleNamespace(unixTimestampMillis=self.EPOCH_MS)
    self.sm["liveMapDataSP"] = SimpleNamespace(speedLimit=75 * MPH, speedLimitValid=True, speedLimitAhead=0.,
                                               speedLimitAheadValid=False, speedLimitAheadDistance=0.)
    self.mapd_publishing = True

  def drive(self, seconds, v_ego_mph, set_by_hand=None, engaged=True):
    """Run the planner at the model rate; while mapd publishes, every tick receives the map message."""
    if set_by_hand is not None:
      self.set_speed = set_by_hand
    self.sm["carState"].vCruiseCluster = self.set_speed * MPH * CV.MS_TO_KPH
    self.sm["carControl"].enabled = engaged
    v_target = None
    for _ in range(int(seconds / DT_MDL)):
      self.now += DT_MDL
      if self.mapd_publishing:
        self.sm.recv_time["liveMapDataSP"] = self.now
        self.sm.alive["liveMapDataSP"] = self.sm.valid["liveMapDataSP"] = True
      v_target, _a = self.planner.update_targets(self.sm, v_ego_mph * MPH, 0., self.set_speed * MPH)
    return self.sla.state, v_target / MPH

  def check(self, steps):
    for what, seconds, v_ego, by_hand, engaged, want_active, want_target in steps:
      with self.subTest(what):
        state, target = self.drive(seconds, v_ego, by_hand, engaged)
        if want_active:
          self.assertIn(state, ACTIVE_STATES)
        else:
          self.assertNotIn(state, ACTIVE_STATES)
        self.assertAlmostEqual(target, want_target, delta=0.05)

  def freeze(self):
    """mapd stops: the last message stays in the SubMaster, payload and epoch timestamp frozen."""
    self.mapd_publishing = False
    self.sm.alive["liveMapDataSP"] = self.sm.valid["liveMapDataSP"] = False

  def test_frozen_map_message_never_raises_the_target(self):
    self.check([("live 75 limit, set 68: follows 86.25", 2., 70, None, True, True, 86.25),
                ("driver sets 30 by hand: 30 is kept", 2., 40, 30., True, False, 30.)])
    self.mapd_publishing = False
    self.check([("message 12 s old, flags not yet dropped: upstream still calls it valid, SLA does not re-arm", 12., 30, None, True, False, 30.)])
    self.assertTrue(self.planner.resolver.speed_limit_valid, "upstream's own age check is inert here (clock mix)")
    self.freeze()
    self.check([("message dead: 30 stands", 2., 30, None, True, False, 30.)])
    self.mapd_publishing = True
    self.check([("mapd back with the same 75: not a new limit, 30 stands", 2., 30, None, True, False, 30.)])
    self.freeze()
    self.check([("frozen again; disengaged", 2., 30, None, False, False, 30.),
                ("re-engaged at 30 on the frozen limit: no activation, 30 stands", 2., 30, None, True, False, 30.)])
    self.mapd_publishing = True
    self.check([("mapd back, 75 live: the re-engaged SLA may follow it now", 2., 30, None, True, True, 86.25),
                ("driver sets 35 by hand: 35 is kept", 2., 40, 35., True, False, 35.)])
    self.sm["liveMapDataSP"].speedLimit = 55 * MPH
    self.check([("a new live limit, 55: re-arms and follows", 2., 35, None, True, True, 63.25)])

  def test_live_map_limit_is_followed(self):
    self.check([("live 75 limit, set 68: follows 86.25", 2., 70, None, True, True, 86.25)])
    self.sm["liveMapDataSP"].speedLimit = 55 * MPH
    self.check([("live limit drops to 55: follows it", 2., 70, None, True, True, 63.25)])
    self.sm["liveMapDataSP"].speedLimitValid = False  # mapd says it has no limit here; the resolver remembers 55
    self.check([("no limit now: back to the driver's 68, not the remembered 63.25", 2., 60, None, True, True, 68.)])
    self.sm["liveMapDataSP"].speedLimitValid = True
    self.check([("limit back: follows again", 2., 60, None, True, True, 63.25)])


if __name__ == "__main__":
  unittest.main()
