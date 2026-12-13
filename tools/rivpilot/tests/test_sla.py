"""Synthetic SLA regression schedules through the real resolver, state machine and planner.

Build 4 caps qualified and retained targets by selection and keeps Assist enabled on
speed-button gestures. Historical test names remain stable for the additions-only
inventory; assertions reflect the build-4 contract. Freshness, fault, source and bridge
race schedules are retained. test_sla_oracle.py supplies an independent input model.
"""
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from typing import Any
from unittest import mock

from . import host_env
from opendbc.car.rivian.interface import CarInterface as RivianInterface
from opendbc.car.rivian.values import CAR as RIVIAN
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.mapd.live_map_data import solution_freshness
from openpilot.sunnypilot.mapd.live_map_data.osm_map_data import OsmMapData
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
EPOCH_MS = 1_700_000_000_000.  # synthetic epoch milliseconds, matching the GPS message format
HOLD = limit_freshness.HOLD + DT_MDL  # driving this long after a limit value appears gets it applied
HOLD_FRAMES = int(round(limit_freshness.HOLD / DT_MDL))  # frames a new value is held back before SLA is given it
GRACE_FRAMES = int(round(limit_freshness.GRACE / DT_MDL))  # frames the applied limit is kept after its data stops
STEP = 2. + HOLD  # a step long enough for a limit to pass the hold, or a loss the grace, and for SLA to settle
WALL0 = EPOCH_MS / 1000.  # the wall clock at the test clock's origin, for the solution file's modification times
EXPIRY_LEAD = solution_freshness.MAX_SOLUTION_AGE - 1.  # s a 1 Hz bridge's message expires after its publish: a generation dated one observation back


def expiry_ns(monotonic_s):
  """A solution expiry as the bridge publishes it: monotonic nanoseconds."""
  return int(round(monotonic_s * 1e9))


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
  if isinstance(sla, SimpleNamespace):
    raw_target = sla.output_v_target
    sla.update = lambda *args: setattr(sla, "output_v_target", raw_target)
  if not hasattr(sla, "rivpilot_supported"):
    sla.rivpilot_supported = True
  planner.mpc = SimpleNamespace()
  planner.resolver = SimpleNamespace(update=lambda *a: None, speed_limit=0., speed_limit_final_last=0., source=LimitSource.map,
                                     speed_limit_valid=True, speed_limit_last_valid=True, distance=0., _gps_location_service="gpsLocation")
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


def car_state(set_speed_mph, engaged=True, now=None):
  return Messages({
    "carState": SimpleNamespace(vCruiseCluster=set_speed_mph * MPH * CV.MS_TO_KPH),
    "carControl": SimpleNamespace(enabled=engaged, cruiseControl=SimpleNamespace(override=False)),
    "carStateSP": SimpleNamespace(speedLimit=0.),
    "liveMapDataSP": SimpleNamespace(solutionExpiryMonoTime=expiry_ns((time.monotonic() if now is None else now) + EXPIRY_LEAD)),  # fresh now
    "gpsLocation": SimpleNamespace(hasFix=True, unixTimestampMillis=EPOCH_MS),  # the planner's GPS, a fix now
  }, now=now)


def held_targets(start, count):
  """Expected unchanged target after loss, in rounded mph like targets()."""
  return [round(start, 2)] * count


class SlaTestCase(unittest.TestCase):
  def setUp(self):
    # never the device's real settings
    for module in (helpers, speed_limit_assist, speed_limit_resolver, longitudinal_planner):
      patcher = mock.patch.object(module, "Params", host_env.MemoryParams)
      patcher.start()
      self.addCleanup(patcher.stop)
    self.CP, self.CP_SP = truck_car_params()
    # the monotonic clock the fork's freshness checks read, under the test's control: frame times are
    # t0 + frame * DT_MDL, with t0 in [2048, 4096) so that any two of them differ by an exact multiple
    # of DT_MDL (same binade), and a hold or grace of exactly HOLD or GRACE ends on an exact frame
    self.t0, self.frame = 2048., 0
    self.now = self.t0
    clock = mock.patch.object(limit_freshness.time, "monotonic", side_effect=lambda: self.now)
    clock.start()
    self.addCleanup(clock.stop)

  def tick(self):
    """The next model frame."""
    self.frame += 1
    self.now = self.t0 + self.frame * DT_MDL

  def jump(self, seconds):
    """Time passes with no frames (the car parked, the process idle)."""
    self.t0 += seconds
    self.now = self.t0 + self.frame * DT_MDL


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
    stand-in then reports no current limit but still remembers the last one. A step that changes or
    (re)acquires a limit has to last past the hold (HOLD) before SLA is given it, and one that loses it
    past the grace."""
    if set_by_hand is not None:
      self.set_speed = set_by_hand
    resolver = self.planner.resolver
    resolver.speed_limit = limit_mph * MPH
    resolver.speed_limit_valid = limit_mph > 0
    if limit_mph > 0:
      resolver.speed_limit_final_last = limit_mph * (1 + OFFSET_PCT / 100) * MPH
    v_target = None
    for _ in range(int(round(seconds / DT_MDL))):
      self.tick()
      v_target, _a = self.planner.update_targets(car_state(self.set_speed, engaged, now=self.now), v_ego_mph * MPH, 0., self.set_speed * MPH)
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
      ("engaged in a 25 zone with set speed 68: follows the limit, no button press", STEP, 25, 30, None, True, 28.75),
      ("25 -> 35 under 50 mph: changes by itself (sla-all-speeds)", STEP, 35, 28, None, True, 40.25),
      ("35 -> 75: target capped at the 68 selection", STEP, 75, 40, None, True, 68.0),
      ("75 -> 45", STEP, 45, 80, None, True, 51.75),
      ("driver raises ceiling to 60: limit cap remains", STEP, 45, 50, 60., True, 51.75),
      ("next limit change 45 -> 55: follows again (sla-rearm)", STEP, 55, 58, None, True, 60.0),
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
      ("75 zone, set 68: selection ceiling applies", STEP, 75, 70, None, True, True, 68.0),
      ("driver sets 30 by hand: 30 is kept", STEP, 75, 40, 30., True, True, 30.0),
      ("map data expires: the remembered 75 does not re-arm, 30 stands", STEP, 0, 30, None, True, True, 30.0),
      ("the same 75 comes back: still not a new limit, 30 stands", STEP, 75, 30, None, True, True, 30.0),
      ("a new limit, 55, held now: qualifies under the selection ceiling", STEP, 55, 30, None, True, True, 30.0),
    ])

  def test_lost_limit_does_not_activate_on_reengagement(self):
    self.check([
      ("75 zone, set 68: selection ceiling applies", STEP, 75, 70, None, True, True, 68.0),
      ("driver sets 30 by hand: 30 is kept", STEP, 75, 40, 30., True, True, 30.0),
      ("map data expires", STEP, 0, 30, None, True, True, 30.0),
      ("disengaged", STEP, 0, 30, None, False, False, 30.0),
      ("re-engaged at 30 with only a remembered limit: no activation, 30 stands", STEP, 0, 30, None, True, False, 30.0),
      ("a limit held now, 75: SLA may follow it again", STEP, 75, 30, None, True, True, 30.0),
    ])

  def test_limit_held_now_is_followed_and_a_lost_one_is_not(self):
    self.check([
      ("75 zone, set 68: selection ceiling applies", STEP, 75, 70, None, True, True, 68.0),
      ("map data expires: retain the 68 ceiling", 60., 0, 80, None, True, True, 68.0),
      ("map data returns with 75: follows again", STEP, 75, 70, None, True, True, 68.0),
    ])


class TestPlannerCruiseSource(SlaTestCase):
  """sla-follows: the cruise target is SLA's while SLA is active and v_cruise > 0."""

  def plan(self, *, active, sla_mph, v_cruise_mph, limit_now=True):
    """The planner's source and target after a limit (if held now) has been current for the hold."""
    sla = SimpleNamespace(update=lambda *a: None, is_active=active, output_v_target=sla_mph * MPH, output_a_target=0.)
    planner = make_planner(sla)
    planner.resolver.speed_limit = 75 * MPH if limit_now else 0.  # a remembered limit: speed_limit_last_valid stays True
    v_target = None
    for _ in range(int(round(HOLD / DT_MDL))):
      self.tick()
      v_target, _a = planner.update_targets(car_state(v_cruise_mph, now=self.now), 50 * MPH, 0., v_cruise_mph * MPH)
    return planner.source, v_target / MPH

  def test_active_sla_above_set_speed_wins(self):
    source, target = self.plan(active=True, sla_mph=85.0, v_cruise_mph=68)
    self.assertEqual(source, PlanSource.cruise)
    self.assertAlmostEqual(target, 68., delta=1e-6)

  def test_forced_slowdown_still_wins(self):
    # driver monitoring's forced slowdown sets v_cruise to 0; SLA must not override it
    _source, target = self.plan(active=True, sla_mph=85.0, v_cruise_mph=0)
    self.assertEqual(target, 0.)

  def test_inactive_sla_keeps_set_speed(self):
    _source, target = self.plan(active=False, sla_mph=85.0, v_cruise_mph=68)
    self.assertAlmostEqual(target, 68., delta=1e-6)

  def test_remembered_limit_does_not_override_set_speed(self):
    # sla-fresh: SLA still active on a limit the resolver only remembers; the driver's 30 stands
    _source, target = self.plan(active=True, sla_mph=85.0, v_cruise_mph=30, limit_now=False)
    self.assertAlmostEqual(target, 30., delta=1e-6)

  def frames(self, planner, v_cruise_mph, count):
    targets = []
    for _ in range(count):
      self.tick()
      targets.append(round(planner.update_targets(car_state(v_cruise_mph, now=self.now), 50 * MPH, 0., v_cruise_mph * MPH)[0] / MPH, 2))
    return targets

  def test_raising_waits_for_the_hold(self):
    # a limit held now may raise the target only once the same limit has been current for the hold
    sla = SimpleNamespace(update=lambda *a: None, is_active=True, output_v_target=85.0 * MPH, output_a_target=0.)
    planner = make_planner(sla)
    planner.resolver.speed_limit = 75 * MPH
    self.assertEqual(self.frames(planner, 68, HOLD_FRAMES), [68.] * HOLD_FRAMES, "raised before the hold had passed")
    self.assertEqual(self.frames(planner, 68, 1), [68.])

  def test_sla_target_below_the_selection_wins_through_its_own_source(self):
    # SLA's target below the selection wins the planner's min through the speedLimitAssist source as stock (the
    # debounce is in the limit SLA is given, driven with the real SLA in TestLimitFreshness)
    sla = SimpleNamespace(update=lambda *a: None, is_active=True, output_v_target=28.75 * MPH, output_a_target=0.)
    planner = make_planner(sla)
    planner.resolver.speed_limit = 25 * MPH
    self.assertEqual(self.frames(planner, 68, HOLD_FRAMES + 1)[-1], 28.75)
    self.assertEqual(planner.source, PlanSource.speedLimitAssist)

  def test_car_sourced_limit_only_lowers(self):
    # a limit read from the car's own signs: its message is fresh whenever CAN is, whatever the sign reading's age
    for sla_mph, v_cruise_mph, want in ((85.0, 30, 30.), (85.0, 68, 68.), (28.75, 68, 28.75)):
      with self.subTest(sla_mph=sla_mph, v_cruise_mph=v_cruise_mph):
        sla = SimpleNamespace(update=lambda *a: None, is_active=True, output_v_target=sla_mph * MPH, output_a_target=0.)
        planner = make_planner(sla)
        planner.resolver.source = LimitSource.car
        planner.resolver.speed_limit = sla_mph / 1.15 * MPH
        self.assertEqual(self.frames(planner, v_cruise_mph, int(round(HOLD / DT_MDL)) * 2)[-1], want)
        self.assertFalse(planner.fresh_limit.may_raise)


class FreshnessCase(SlaTestCase):
  """The planner's side of the device's map pipeline: the real SpeedLimitResolver (map data only),
  the real SLA and planner, the planner's GPS message and the map message fed at the model rate under
  a clock the test controls. Subclasses say where the map message comes from."""

  def setUp(self):
    super().setUp()
    settings = owner_settings()
    settings.put("SpeedLimitPolicy", int(Policy.map_data_only))
    self.sla = SpeedLimitAssist(self.CP, self.CP_SP)
    self.sla.params = settings
    self.sla.enabled = True  # Match construction with the persisted Assist setting.
    self.planner = make_planner(self.sla)
    with mock.patch.object(speed_limit_resolver, "Params", return_value=settings):
      self.planner.resolver = SpeedLimitResolver()
    self.set_speed = 68.
    self.sm = car_state(self.set_speed, engaged=True, now=self.now)
    self.gps_alive = True  # the planner's GPS receiver

  def feed_gps(self):
    """The planner's own GPS message: a fix now while the receiver is alive, with a real epoch time."""
    if self.gps_alive:
      self.sm["gpsLocation"].unixTimestampMillis = EPOCH_MS + (self.now - self.t0) * 1000.
      self.sm.recv_time["gpsLocation"] = self.now
    self.sm.alive["gpsLocation"] = self.sm.valid["gpsLocation"] = self.gps_alive

  def begin_step(self, set_by_hand, engaged):
    if set_by_hand is not None:
      self.set_speed = set_by_hand
    self.sm["carState"].vCruiseCluster = self.set_speed * MPH * CV.MS_TO_KPH
    self.sm["carControl"].enabled = engaged
    state = self.sm.get("selfdriveStateSP")
    accumulated = state is not None and (state.buttonsPressed or state.buttonsReleaseToggle != self.planner.fresh_limit.release_toggle)
    self.injected_manual_button = set_by_hand is not None and not accumulated and not getattr(self.sm["carState"], "buttonEvents", ())
    if self.injected_manual_button:
      self.sm["carState"].buttonEvents = [SimpleNamespace(type=speed_limit_assist.ButtonType.setCruise, pressed=False)]

  def clear_manual_button(self):
    if self.injected_manual_button:
      self.sm["carState"].buttonEvents = []
      self.injected_manual_button = False

  def check(self, steps):
    for what, seconds, v_ego, by_hand, engaged, want_active, want_target in steps:
      with self.subTest(what):
        state, target = self.drive(seconds, v_ego, by_hand, engaged)
        if want_active:
          self.assertIn(state, ACTIVE_STATES)
        else:
          self.assertNotIn(state, ACTIVE_STATES)
        self.assertAlmostEqual(target, want_target, delta=0.05)

  def targets(self, frames, v_ego_mph=80, engaged=True):
    """The planner's target (mph, rounded) on each of the next frames."""
    return [round(self.drive(DT_MDL, v_ego_mph, engaged=engaged)[1], 2) for _ in range(frames)]


class MessageRig(FreshnessCase):
  """The planner fed synthesized liveMapDataSP messages at the model rate, no bridge: the rig for the
  planner-side tests below."""


  def setUp(self):
    super().setUp()
    self.sm["liveMapDataSP"] = SimpleNamespace(speedLimit=75 * MPH, speedLimitValid=True, speedLimitAhead=0.,
                                               speedLimitAheadValid=False, speedLimitAheadDistance=0., solutionExpiryMonoTime=0)
    self.mapd_publishing = True
    self.delivery_delay = 0.  # s between the bridge publishing a message (fixing its expiry) and the planner receiving it

  def drive(self, seconds, v_ego_mph, set_by_hand=None, engaged=True):
    """Run the planner at the model rate; while mapd publishes, every tick receives a map message the bridge
    published delivery_delay ago, carrying the expiry a 1 Hz bridge stamps (EXPIRY_LEAD after its publish)."""
    self.begin_step(set_by_hand, engaged)
    self.sm["carState"].vEgo = v_ego_mph * MPH
    v_target = None
    for _ in range(int(round(seconds / DT_MDL))):
      self.tick()
      if self.mapd_publishing:
        self.sm.recv_time["liveMapDataSP"] = self.now
        self.sm["liveMapDataSP"].solutionExpiryMonoTime = expiry_ns(self.now - self.delivery_delay + EXPIRY_LEAD)
        self.sm.alive["liveMapDataSP"] = self.sm.valid["liveMapDataSP"] = True
      self.sm.recv_time["carStateSP"] = self.sm.recv_time["carState"] = self.now  # the car's own messages, every frame
      self.feed_gps()
      v_target, _a = self.planner.update_targets(self.sm, v_ego_mph * MPH, 0., self.set_speed * MPH)
      self.clear_manual_button()
    return self.sla.state, v_target / MPH

  def freeze(self):
    """mapd stops: the last message stays in the SubMaster, payload and epoch timestamp frozen."""
    self.mapd_publishing = False
    self.sm.alive["liveMapDataSP"] = self.sm.valid["liveMapDataSP"] = False

class TestLossHold(MessageRig):
  def acquire(self, selection=60.):
    self.set_speed = selection
    self.sm["liveMapDataSP"].speedLimit = 45 * MPH
    self.assertAlmostEqual(self.drive(STEP, 50)[1], min(selection, 51.75), delta=0.01)

  def test_loss_example_and_minutes_without_renewal(self):
    self.acquire()
    self.freeze()
    self.assertEqual(self.targets(GRACE_FRAMES), [51.75] * GRACE_FRAMES)
    for frame, target in enumerate(self.targets(2400)):
      self.assertEqual(target, 51.75, f"loss frame {frame}")
    self.assertEqual(self.planner.fresh_limit.speed_limit, 0.)
    self.assertFalse(self.planner.fresh_limit.may_raise)

  def test_loss_below_held_target_and_frozen_data(self):
    self.acquire(30.)
    self.mapd_publishing = False  # frozen valid message ages out
    self.drive(60., 50)
    for frame, target in enumerate(self.targets(2400)):
      self.assertEqual(target, 30., f"frozen frame {frame}")

  def test_loss_fresh_higher_and_lower_complete_hold(self):
    self.acquire()
    for limit in (75., 25.):
      self.freeze()
      expected = self.drive(60., 50)[1]
      self.sm["liveMapDataSP"].speedLimit = limit * MPH
      self.mapd_publishing = True
      self.assertEqual(self.targets(HOLD_FRAMES), [round(expected, 2)] * HOLD_FRAMES)
      self.assertAlmostEqual(self.drive(DT_MDL, 50)[1], min(self.set_speed, 85., limit * 1.15), delta=0.01)

  def test_loss_plus_releases_minus_retains_and_same_limit_recaps(self):
    """Speed-up releases a held cap; minus retains it; either re-caps after fresh qualification."""
    self.acquire()
    for selection in (61., 59.):
      self.freeze()
      self.drive(3., 50)
      released = selection > self.set_speed
      self.assertAlmostEqual(self.drive(DT_MDL, 50, selection)[1], selection if released else 51.75)
      self.mapd_publishing = True
      self.assertEqual(self.targets(HOLD_FRAMES), [selection if released else 51.75] * HOLD_FRAMES)
      self.assertEqual(self.targets(60), [51.75] * 60)
    self.sm["liveMapDataSP"].speedLimit = 55 * MPH
    self.assertAlmostEqual(self.drive(STEP, 50)[1], 59.)

  def test_loss_disengage_clears_and_reengage_waits(self):
    self.acquire()
    self.freeze()
    self.drive(3., 50)
    self.assertEqual(self.drive(DT_MDL, 50, engaged=False)[1], 60.)
    self.assertEqual(self.targets(100), [60.] * 100)
    self.mapd_publishing = True
    self.assertEqual(self.targets(HOLD_FRAMES), [60.] * HOLD_FRAMES)
    self.assertAlmostEqual(self.drive(DT_MDL, 50)[1], 51.75)

  def test_loss_forced_zero_and_other_lowering_source_win(self):
    self.acquire()
    self.freeze()
    self.drive(3., 50)
    self.tick()
    target, _ = self.planner.update_targets(self.sm, 50 * MPH, 0., 0.)
    self.assertEqual(target, 0.)
    self.assertEqual(self.targets(1), [51.75])
    self.planner.scc.vision.output_v_target = 20 * MPH
    self.assertEqual(self.targets(1), [20.])
    self.planner.scc.vision.output_v_target = UNCONSTRAINED
    self.assertEqual(self.targets(1), [51.75])

  def test_loss_disable_clears_retention(self):
    self.acquire()
    self.freeze()
    self.drive(3., 50)
    self.sla.params.put("SpeedLimitMode", int(Mode.off))
    self.sla.frame = 0
    self.assertEqual(self.targets(1), [60.])
    self.assertIsNone(self.planner.fresh_limit.last_target)



class TestSafetyBoundary(MessageRig):
  def limit(self, value):
    self.sm["liveMapDataSP"].speedLimit = value * MPH

  def test_manual_during_disabled_guard_and_pending_candidates(self):
    for warm, delay in ((False, 0.2), (False, 0.5), (True, 1.0)):
      with self.subTest(warm=warm, delay=delay):
        self.setUp()
        try:
          if warm:
            self.limit(55)
            self.drive(STEP, 50)
          else:
            self.drive(STEP, 50, engaged=False)
          self.limit(75)
          self.drive(delay, 50)
          self.assertEqual(self.drive(DT_MDL, 50, 30.)[1], 30.)
          self.assertEqual(self.targets(100), [30.] * 100)
          self.freeze()
          self.drive(3., 50)
          self.mapd_publishing = True
          self.assertEqual(self.targets(100), [30.] * 100)
          self.limit(65)
          self.assertAlmostEqual(self.drive(STEP, 50)[1], 30.)
        finally:
          self.doCleanups()

  def test_manual_initial_candidate_and_unit_rounding(self):
    self.drive(1., 50)
    # 49 -> 48 km/h both round to 30 mph in the old imperial calculation.
    self.assertEqual(self.drive(DT_MDL, 50, 30.)[1], 30.)
    self.assertEqual(self.targets(100), [30.] * 100)
    self.set_speed = 49 * CV.KPH_TO_MS / MPH
    self.drive(DT_MDL, 50, engaged=False)
    self.assertAlmostEqual(self.drive(STEP, 50)[1], self.set_speed)
    selected = 48 * CV.KPH_TO_MS / MPH
    self.assertAlmostEqual(self.drive(DT_MDL, 50, selected)[1], selected)
    self.assertEqual(self.targets(100), [round(selected, 2)] * 100)

  def test_button_intent_at_bounds_and_release_toggle(self):
    Button = speed_limit_assist.ButtonType
    for selection, limit, button in ((20., 75., Button.decelCruise), (85., 25., Button.accelCruise)):
      with self.subTest(selection=selection):
        self.drive(DT_MDL, 50, engaged=False)
        self.set_speed = selection
        self.limit(limit)
        self.drive(STEP, 50)
        self.sm["carState"].buttonEvents = [SimpleNamespace(type=button, pressed=True)]
        self.assertAlmostEqual(self.drive(DT_MDL, 50)[1], min(selection, limit * 1.15))
        self.sm["carState"].buttonEvents = []
        self.assertEqual(self.targets(100), [round(min(selection, limit * 1.15), 2)] * 100)
    self.drive(DT_MDL, 50, 30., engaged=False)
    self.limit(75)
    self.assertAlmostEqual(self.drive(STEP, 50)[1], 30.)
    # No event survives in the model-frame carState; selfdrived retained the release.
    self.sm["selfdriveStateSP"] = SimpleNamespace(buttonsPressed=0, buttonsReleaseToggle=1 << int(Button.decelCruise))
    self.assertEqual(self.targets(100), [30.] * 100)

  def test_engagement_is_not_a_speed_choice(self):
    Button = speed_limit_assist.ButtonType
    # The review's MessageRig reproduces cluster tracking and asynchronous stalk delivery.
    for kind, remembered in (("drift", 50.), ("tap", 50.), ("resume", 30.), ("resume", 80.),
                             ("resume_toggle", 30.), ("resume_toggle", 80.), ("resume_delayed", 30.), ("resume_delayed", 80.)):
      with self.subTest(kind=kind, remembered=remembered):
        self.drive(DT_MDL, 50, engaged=False)
        self.sm["carState"].buttonEvents = []
        self.sm["selfdriveStateSP"] = SimpleNamespace(buttonsPressed=0, buttonsReleaseToggle=0)
        self.limit(45)
        for i in range(60):
          self.drive(DT_MDL, 50, 50. + i * .02, engaged=False)
        if kind == "tap":
          self.sm["selfdriveStateSP"].buttonsReleaseToggle = 1 << int(Button.setCruise)
        self.drive(DT_MDL, 50, 51.2)
        if kind.startswith("resume"):
          self.drive(.65 if kind == "resume_delayed" else .45, 50)
          if kind != "resume_toggle":
            self.sm["carState"].buttonEvents = [SimpleNamespace(type=Button.resumeCruise, pressed=False)]
          self.sm["selfdriveStateSP"].buttonsReleaseToggle = 1 << int(Button.resumeCruise)
          self.drive(DT_MDL, 50, remembered)
          self.sm["carState"].buttonEvents = []
        self.assertAlmostEqual(self.drive(STEP, 50)[1], min(self.set_speed, 51.75))
        # Post-engagement stalk set is a real choice, even if selection does not change.
        self.sm["carState"].buttonEvents = [SimpleNamespace(type=Button.setCruise, pressed=False)]
        self.assertAlmostEqual(self.drive(DT_MDL, 50)[1], min(self.set_speed, 51.75))
        self.sm["carState"].buttonEvents = []
        self.assertEqual(self.targets(100), [round(min(self.set_speed, 51.75), 2)] * 100)
    self.drive(DT_MDL, 50, 30., engaged=False)
    self.drive(DT_MDL, 50)
    self.sm["carState"].buttonEvents = [SimpleNamespace(type=Button.decelCruise, pressed=True)]
    self.assertAlmostEqual(self.drive(DT_MDL, 50)[1], 30.)
    self.sm["carState"].buttonEvents = []
    self.assertEqual(self.targets(100), [30.] * 100)
    self.drive(DT_MDL, 50, engaged=False)
    self.drive(DT_MDL, 50)
    self.sm["carState"].buttonEvents = [SimpleNamespace(type=b, pressed=False) for b in (Button.resumeCruise, Button.decelCruise)]
    self.assertAlmostEqual(self.drive(DT_MDL, 50)[1], 30.)
    self.sm["carState"].buttonEvents = []
    self.assertEqual(self.targets(100), [30.] * 100)

  def test_persistent_fault_logging_is_bounded(self):
    from openpilot.sunnypilot import exception_guard
    self.drive(STEP, 50)
    with mock.patch.object(exception_guard.cloudlog, "exception") as log:
      with mock.patch.object(self.planner.resolver, "update", side_effect=RuntimeError("persistent")):
        self.targets(100)
        self.assertEqual(log.call_count, 1)
        self.jump(31.)
        self.targets(1)
        self.assertEqual(log.call_count, 2)
      with mock.patch.object(self.planner.resolver, "update", side_effect=ValueError("different type")):
        self.targets(1)
        self.assertEqual(log.call_count, 3)

  def test_loss_publishes_effective_assist_target(self):
    self.drive(DT_MDL, 50, 60., engaged=False)
    self.limit(45)
    self.drive(STEP, 50)
    self.freeze()
    target = self.drive(STEP, 50)[1]
    self.assertAlmostEqual(target, 51.75)
    self.assertAlmostEqual(self.sla.reported_v_target / MPH, target)
    # Verify the actual cereal field, not just the intermediate reporting value.
    self.sm.all_checks = lambda **kwargs: True
    for component in (self.planner.scc.vision, self.planner.scc.map, self.planner.scc.curve):
      component.state = 0
      component.is_enabled = component.is_active = False
      component.current_lat_acc = component.max_pred_lat_acc = component.lat_accel_target = 0.
    self.planner.scc.governor.load = self.planner.scc.governor.ceiling = 0.
    self.planner.scc.governor.is_active = False
    self.planner.e2e_alerts_helper = SimpleNamespace(green_light_alert=False, lead_depart_alert=False)
    pm = mock.Mock()
    self.planner.publish_longitudinal_plan_sp(self.sm, pm)
    message = pm.send.call_args.args[1]
    self.assertAlmostEqual(message.longitudinalPlanSP.speedLimit.assist.vTarget / MPH, target, places=4)

  def test_decoded_rivian_wheel_and_stalk_actions_are_published(self):
    from opendbc.car import Bus, structs
    from opendbc.sunnypilot.car.rivian.carstate_ext import CarStateExt
    from openpilot.sunnypilot.selfdrive.selfdrived.button_state_tracker import ButtonStateTracker
    parsers: Any = {
      Bus.pt: SimpleNamespace(vl={"VDM_AdasSts": {"VDM_UserAdasRequest": 0}}),
      Bus.adas: SimpleNamespace(vl={"Cluster": {"Cluster_Unit": 1}}),
      Bus.alt: SimpleNamespace(vl={"WheelButtons_Fwd": {
        "RightButton_Scroll": 255, "RightButton_LeftClick": 0, "RightButton_RightClick": 0}}),
    }
    self.CP_SP.flags = 0
    with mock.patch("openpilot.common.params.Params", host_env.MemoryParams):
      ext = CarStateExt(self.CP, self.CP_SP)
    ret = structs.CarState()
    ret.cruiseState.enabled = True
    tracker = ButtonStateTracker()
    buttons = parsers[Bus.alt].vl["WheelButtons_Fwd"]
    for value, field, kind in ((20., "RightButton_LeftClick", speed_limit_assist.ButtonType.decelCruise),
                                (85., "RightButton_RightClick", speed_limit_assist.ButtonType.accelCruise)):
      ext.set_speed = value * MPH
      buttons[field] = 2
      ret.buttonEvents = ext.update_longitudinal_upgrade(ret, parsers)
      self.assertAlmostEqual(ret.cruiseState.speed / MPH, value, delta=0.001)
      self.assertTrue(any(e.type == kind and e.pressed for e in ret.buttonEvents))
      tracker.update(ret)
      buttons[field] = 0
      ret.buttonEvents = ext.update_longitudinal_upgrade(ret, parsers)
      tracker.update(ret)
      self.assertTrue(tracker.release_toggle & (1 << int(kind)))
    ext._resume_enabled = True
    ext._prev_cruise_enabled = False
    ext.last_active_set_speed = 35 * MPH
    parsers[Bus.pt].vl["VDM_AdasSts"]["VDM_UserAdasRequest"] = 4
    events = []
    for _ in range(50):
      events += ext.update_longitudinal_upgrade(ret, parsers)
    self.assertAlmostEqual(ret.cruiseState.speed / MPH, 35., delta=0.001)
    self.assertTrue(any(e.type == speed_limit_assist.ButtonType.resumeCruise for e in events))

  def test_warning_and_assist_reject_nonfinite_inputs_and_bad_params(self):
    for mode in (Mode.warning, Mode.assist):
      self.sla.params.put("SpeedLimitMode", int(mode))
      for field, value in (("SpeedLimitOffsetType", 99), ("SpeedLimitPolicy", 99),
                           ("SpeedLimitValueOffset", 200), ("SpeedLimitValueOffset", "garbage")):
        with self.subTest(mode=mode, field=field, value=value):
          self.sla.params.put(field, value)
          self.sla.frame = self.planner.resolver.frame = 0
          self.assertLessEqual(self.drive(STEP, 50)[1], 85.)
          self.assertTrue(0 <= self.planner.resolver.policy <= 4)
          self.assertTrue(0 <= self.planner.resolver.offset_type <= 2)
          self.assertTrue(0 <= self.planner.resolver.offset_value <= 30)
      for value in (float("inf"), float("-inf"), float("nan")):
        with self.subTest(mode=mode, value=value):
          self.sm["liveMapDataSP"].speedLimit = value
          self.sm["carStateSP"].speedLimit = value
          self.assertTrue(0. <= self.drive(STEP, 50)[1] <= 85.)
          self.sm["carState"].vCruiseCluster = value
          target, _ = self.planner.update_targets(self.sm, 50 * MPH, 0., value)
          self.assertEqual(target, 0.)

  def test_internal_errors_fail_closed_and_dm_wins(self):
    self.limit(45)
    self.drive(STEP, 50, 60.)
    for method in ("resolver", "sla"):
      with mock.patch.object(getattr(self.planner, method), "update", side_effect=RuntimeError("injected")):
        target, _ = self.planner.update_targets(self.sm, 50 * MPH, 0., 60 * MPH)
        self.assertAlmostEqual(target / MPH, 51.75)
        self.assertFalse(self.sla.is_active)
        target, _ = self.planner.update_targets(self.sm, 50 * MPH, 0., 60 * MPH)
        self.assertAlmostEqual(target / MPH, 51.75)
        target, _ = self.planner.update_targets(self.sm, 50 * MPH, 0., 0.)
        self.assertEqual(target, 0.)

  def test_invalid_map_cannot_shadow_lowering_car(self):
    self.sla.params.put("SpeedLimitPolicy", int(Policy.combined))
    self.planner.resolver.policy = int(Policy.combined)
    self.limit(25)
    self.drive(STEP, 50, 80.)
    self.freeze()
    self.sm["carStateSP"].speedLimit = 35 * MPH
    self.drive(DT_MDL, 50, engaged=False)
    self.assertAlmostEqual(self.drive(STEP, 50)[1], 40.25, delta=0.01)
    self.assertEqual(self.planner.resolver.source, LimitSource.car)

  def test_non_pcm_and_other_brands_do_not_auto_confirm_stale_limit(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import supported
    for brand, pcm in (("toyota", False), ("rivian", False), ("toyota", True)):
      with self.subTest(brand=brand, pcm=pcm):
        self.CP.brand, self.CP.pcmCruise = brand, pcm
        self.sla.pcm_op_long = pcm
        self.sla.rivpilot_supported = supported(self.CP, self.CP_SP)
        self.sla.state = AssistState.disabled
        self.set_speed = 30.
        self.limit(75)
        self.drive(DT_MDL, 50, engaged=False)
        self.freeze()
        self.jump(600.)
        self.assertEqual(self.targets(100), [30.] * 100)
        self.assertNotIn(self.sla.state, ACTIVE_STATES)
        # An earlier contained error must not leave stale reporting metadata after recovery.
        self.sla.reported_v_target = 123.
        self.drive(DT_MDL, 50)
        self.assertEqual(self.sla.reported_v_target, self.sla.output_v_target)

  def test_target_ceiling_honors_car_and_model(self):
    self.set_speed = 90.
    self.limit(85)
    self.assertAlmostEqual(self.drive(STEP, 50)[1], 85.)
    with mock.patch("openpilot.selfdrive.car.cruise.V_CRUISE_MAX", 100.):
      self.assertAlmostEqual(self.drive(DT_MDL, 50)[1], 100. * CV.KPH_TO_MS / MPH)


class TestLimitFreshness(MessageRig):
  """sla-fresh at the planner: the map limit counts only while the liveMapDataSP message and the
  planner's GPS are alive, valid and recent; SLA is given a value only once it has been current for the
  hold, higher or lower, and keeps it for at most the grace after its data stops. A frozen message with
  a real GPS epoch timestamp is the case upstream's own age check cannot see (it subtracts an epoch time
  from a monotonic clock)."""

  def test_frozen_map_message_never_raises_the_target(self):
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0),
                ("driver sets 30 by hand: 30 is kept", STEP, 40, 30., True, True, 30.0)])
    self.mapd_publishing = False
    self.check([("message 12 s old, flags not yet dropped: upstream still calls it valid, SLA does not re-arm", 12., 30, None, True, True, 30.0)])
    self.assertFalse(self.planner.resolver.speed_limit_valid, "resolver must reject the frozen envelope")
    self.freeze()
    self.check([("message dead: 30 stands", STEP, 30, None, True, True, 30.0)])
    self.mapd_publishing = True
    self.check([("mapd back with the same 75: not a new limit, 30 stands", STEP, 30, None, True, True, 30.0)])
    self.freeze()
    self.check([("frozen again; disengaged", STEP, 30, None, False, False, 30.0),
                ("re-engaged at 30 on the frozen limit: no activation, 30 stands", STEP, 30, None, True, False, 30.0)])
    self.mapd_publishing = True
    self.check([("mapd back, 75 live: the re-engaged SLA may follow it now", STEP, 30, None, True, True, 30.0),
                ("driver sets 35 by hand: 35 is kept", STEP, 40, 35., True, True, 35.0)])
    self.sm["liveMapDataSP"].speedLimit = 55 * MPH
    self.check([("a new live limit, 55: qualifies under the selection ceiling", STEP, 35, None, True, True, 35.0)])

  def test_live_map_limit_is_followed(self):
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    self.sm["liveMapDataSP"].speedLimit = 55 * MPH
    self.assertEqual(self.targets(HOLD_FRAMES, 70), [68.] * HOLD_FRAMES, "a lower limit was applied before the hold had passed")
    self.check([("live limit drops to 55: followed once it has been current for the hold", DT_MDL, 70, None, True, True, 63.25)])
    self.sm["liveMapDataSP"].speedLimitValid = False  # mapd says it has no limit here; the resolver remembers 55
    self.assertEqual(self.targets(GRACE_FRAMES, 60), [63.25] * GRACE_FRAMES, "the applied limit was not kept for the grace")
    self.check([("no limit past the grace: retain the 63.25 cap below the driver's 68", DT_MDL, 60, None, True, True, 63.25)])
    self.assertTrue(self.planner.resolver.speed_limit_last_valid, "the resolver still remembers the limit")
    self.sm["liveMapDataSP"].speedLimitValid = True
    self.assertEqual(self.targets(HOLD_FRAMES, 60), [63.25] * HOLD_FRAMES, "a limit back after the grace was applied before a full hold")
    self.check([("limit back: followed again once it has been current for the hold", DT_MDL, 60, None, True, True, 63.25)])

  def test_the_solution_expiry_in_the_message_is_enforced_on_the_planners_clock(self):
    """The bridge fixes the solution's expiry when it reads the file; the planner counts the limit only up to
    it, however fresh the receipt: a message delivered late counts for less, one without an expiry not at all."""
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    self.delivery_delay = 1.  # every message arrives a second after its publish: expiry 0.5 s after receipt
    self.check([("delivered late but every frame: still current, 85.0", STEP, 70, None, True, True, 68.0)])
    self.mapd_publishing = False  # the last message stays, received just now, its expiry 0.5 s away
    frames = int(round((EXPIRY_LEAD - self.delivery_delay) / DT_MDL))
    self.assertEqual(self.targets(frames, 70), [68.] * frames, "the limit stopped counting before its expiry")
    self.assertEqual(self.targets(GRACE_FRAMES, 70), [68.] * GRACE_FRAMES, "the applied limit was not kept for the grace")
    self.check([("past the expiry and the grace, receipt only 2.55 s old: the 1.5 s receipt window would still count it, the expiry does not", DT_MDL, 70,
                 None, True, True, 68.0)])
    self.mapd_publishing = True
    self.delivery_delay = EXPIRY_LEAD + DT_MDL  # delivered after its own expiry: never current
    self.check([("expired arrivals retain 85", 60., 70, None, True, True, 68.0)])
    self.delivery_delay = 0.
    self.check([("delivered promptly again: follows after the hold", STEP, 70, None, True, True, 68.0)])
    self.mapd_publishing = False
    self.sm["liveMapDataSP"].solutionExpiryMonoTime = 0  # a message without a deadline (an older bridge): not current
    self.sm.recv_time["liveMapDataSP"] = self.now
    self.assertEqual(self.targets(GRACE_FRAMES, 70), [68.] * GRACE_FRAMES)
    self.check([("no expiry: target held past deadline", DT_MDL, 70, None, True, True, 68.0)])
    del self.sm["liveMapDataSP"].solutionExpiryMonoTime  # an older schema without the field: fail closed
    self.check([("no expiry field: hold 85", 60., 70, None, True, True, 68.0)])

  def test_map_limit_needs_the_planners_gps_live(self):
    self.check([("live 75 limit, GPS with a fix: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    self.gps_alive = False
    self.assertEqual(self.targets(GRACE_FRAMES, 70), [68.] * GRACE_FRAMES, "GPS dead: the applied limit was not kept for the grace")
    self.check([("GPS dead past grace: hold target", DT_MDL, 70, None, True, True, 68.0),
                ("still dead: hold", 60., 70, None, True, True, 68.0)])
    self.gps_alive = True
    self.check([("GPS back: follows again after the hold", STEP, 70, None, True, True, 68.0)])
    self.sm["gpsLocation"].hasFix = False
    self.check([("GPS without fix: hold", 60., 70, None, True, True, 68.0)])
    self.sm["gpsLocation"].hasFix = True
    self.check([("fix back: follows again after the hold", STEP, 70, None, True, True, 68.0)])
    self.gps_alive = False
    self.sm.alive["gpsLocation"] = self.sm.valid["gpsLocation"] = True  # flags not dropped yet, message just old
    self.jump(limit_freshness.MAX_GPS_AGE)
    self.check([("GPS stale after stall: target held", DT_MDL, 70, None, True, True, 68.0)])

  def test_a_lower_limit_waits_the_hold_too(self):
    """Glitchy map data goes both ways (owner, 2026-12-07): selection 68, fresh 75 followed, then a
    fresh 25 is applied only once it has been current for the hold, the 75 kept until then. With a
    one-frame gap before the 25 the same, the gap covered by the grace."""
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    self.sm["liveMapDataSP"].speedLimit = 25 * MPH
    self.assertEqual(self.targets(HOLD_FRAMES), [68.] * HOLD_FRAMES, "a lower limit was applied before the hold had passed")
    self.assertAlmostEqual(self.drive(DT_MDL, 80)[1], 28.75, delta=0.05, msg="the lower limit was not applied after the hold")
    self.sm["liveMapDataSP"].speedLimit = 75 * MPH
    self.check([("back to 75: followed after the hold", STEP, 70, None, True, True, 68.0)])
    self.sm["liveMapDataSP"].speedLimitValid = False
    self.assertAlmostEqual(self.drive(DT_MDL, 80)[1], 68., delta=0.05, msg="a one-frame gap moved the target")
    self.sm["liveMapDataSP"].speedLimitValid = True
    self.sm["liveMapDataSP"].speedLimit = 25 * MPH
    # Retain the target through grace expiry until the lower candidate completes its hold.
    self.assertEqual(self.targets(HOLD_FRAMES), [68.] * (HOLD_FRAMES - 1) + held_targets(68., 1), "a lower limit after a gap: the 75 and its grace")
    self.assertAlmostEqual(self.drive(DT_MDL, 80)[1], 28.75, delta=0.05, msg="the lower limit was not applied after its hold")

  def test_a_one_frame_glitch_never_reaches_sla_and_costs_one_frame_at_the_deadline(self):
    """Selection 68, fresh 75 followed: a 25 (or an 85, or no limit) on one frame, 75 again after it.
    SLA never sees the glitch value: the 75 is kept until its deadline, 2 s after the last frame it was
    current; the returning 75 is a new candidate whose hold ends one frame after that deadline, so the
    target remains unchanged before the 75 applies again (the deadline is fixed; the
    return did not renew it)."""
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    for glitch_mph in (25, 85, 0):
      with self.subTest(glitch_mph=glitch_mph):
        self.sm["liveMapDataSP"].speedLimit = glitch_mph * MPH
        self.assertAlmostEqual(self.drive(DT_MDL, 80)[1], 68., delta=0.05, msg="a one-frame glitch moved the target")
        self.assertIn(self.sla.speed_limit_prev, (0., 75 * MPH), "SLA was given the glitch value")
        self.sm["liveMapDataSP"].speedLimit = 75 * MPH
        self.assertEqual(self.targets(GRACE_FRAMES - 1), [68.] * (GRACE_FRAMES - 1), "the 75 was not kept until its deadline")
        self.assertEqual(self.targets(1), held_targets(68., 1), "the deadline was moved by the returning 75")
        self.assertEqual(self.targets(1), [68.], "the returning 75 was not applied after its own hold")
        self.assertEqual(self.targets(HOLD_FRAMES), [68.] * HOLD_FRAMES)

  def test_a_higher_value_on_the_release_frame_restarts_the_hold(self):
    """Selection 68, 75 followed, then a 25 held back for the hold; an 85 arriving on the frame the 25
    would have been applied is a different value and waits its own full hold (the 75's grace ends at
    the same time, so the target stays unchanged throughout that hold). A change while live, 85 -> 75, keeps the
    85.0 for the 75's hold: no dip to the selection on a change."""
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    self.sm["liveMapDataSP"].speedLimit = 25 * MPH
    self.assertEqual(self.targets(HOLD_FRAMES), [68.] * HOLD_FRAMES)
    self.sm["liveMapDataSP"].speedLimit = 85 * MPH  # on the frame the 25 would have been applied
    held = self.targets(HOLD_FRAMES)
    self.assertEqual(held, held_targets(68., HOLD_FRAMES), "a new higher value on the release frame raised the target before its own hold")
    self.assertAlmostEqual(self.drive(DT_MDL, 80)[1], 68., delta=0.05)
    self.sm["liveMapDataSP"].speedLimit = 75 * MPH  # a change while live, no gap: the hold starts over for the new value
    self.assertEqual(self.targets(HOLD_FRAMES), [68.] * HOLD_FRAMES, "a change while live dipped to the selection")
    self.assertAlmostEqual(self.drive(DT_MDL, 80)[1], 68., delta=0.05)

  def test_car_sourced_limit_caps_but_never_raises(self):
    """Review Toyota shape: carStateSP arrives fresh every frame while the sign reading inside it may be
    seconds old, so a car limit may lower the target and never raise it above the selection."""
    self.planner.resolver.params.put("SpeedLimitPolicy", int(Policy.car_state_only))
    self.planner.resolver.policy = int(Policy.car_state_only)
    self.sm["carStateSP"].speedLimit = 75 * MPH
    self.check([("car says 75, stored 68: target stays at engagement speed 70", STEP, 70, None, True, True, 68.0),
                ("driver sets 30 by hand: 30 is kept", STEP, 40, 30., True, True, 30.0),
                ("disengaged", STEP, 30, None, False, False, 30.0),
                ("re-engaged at 30 with the car still saying 75: 30 stands", STEP, 30, None, True, True, 30.0)])
    self.assertEqual(self.planner.resolver.source, LimitSource.car)
    self.assertFalse(self.planner.fresh_limit.may_raise)
    self.sm["carStateSP"].speedLimit = 25 * MPH
    self.assertEqual(self.targets(HOLD_FRAMES, 30), [30.] * HOLD_FRAMES, "a car limit skipped the hold")
    self.assertAlmostEqual(self.drive(DT_MDL, 30)[1], 28.75, delta=0.05, msg="a lower car limit must cap after the hold")
    self.sm["carStateSP"].speedLimit = 75 * MPH
    self.assertEqual(self.targets(HOLD_FRAMES, 30), [28.75] * HOLD_FRAMES, "a car limit change skipped the hold")
    self.check([("car back to 75: cannot raise the previous cap", STEP, 30, None, True, True, 28.75)])

  def test_the_grace_is_a_fixed_deadline_that_only_a_full_hold_replaces(self):
    """Selection 68, 75 followed, then its data missing: SLA keeps the 75 until a deadline 2 s after
    the last frame it was current, whatever comes back meanwhile. A frame of the 75 returning does not
    renew the deadline (Review grace_chain: 1.5 s lost, one frame back, repeated, raised 46 s), only a
    candidate that completes a full 2 s hold replaces the applied limit. The target remains unchanged past the deadline until the returning
    limit has had a full hold. A stale value never raises: the resolver remembers the 75 throughout."""
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    # repeated short recoveries: 1.5 s lost, one frame back, five times
    seen = []
    for _cycle in range(5):
      self.sm["liveMapDataSP"].speedLimitValid = False
      seen += self.targets(30)
      self.sm["liveMapDataSP"].speedLimitValid = True
      seen += self.targets(1)
    self.assertEqual(seen[:GRACE_FRAMES], [68.] * GRACE_FRAMES, "the 75 was not kept until its deadline")
    self.assertEqual(seen[GRACE_FRAMES:], held_targets(68., len(seen) - GRACE_FRAMES), "one-frame recoveries renewed the grace")
    self.assertTrue(self.planner.resolver.speed_limit_last_valid, "the resolver still remembers the limit")
    self.assertEqual(self.targets(HOLD_FRAMES - 1), held_targets(68., HOLD_FRAMES - 1),
                     "applied again before a full hold")
    self.assertEqual(self.targets(1), [68.], "a full hold did not apply the limit again")
    # a loss of ten frames: bridged until the deadline, ten frames of retained target, applied again
    self.sm["liveMapDataSP"].speedLimitValid = False
    kept = self.targets(10)
    self.sm["liveMapDataSP"].speedLimitValid = True
    kept += self.targets(GRACE_FRAMES - 10)
    self.assertEqual(kept, [68.] * GRACE_FRAMES, "a ten-frame loss was not bridged")
    self.assertEqual(self.targets(10), held_targets(68., 10), "the deadline was moved by the returning limit")
    self.assertEqual(self.targets(1), [68.])
    # a loss past the grace: retain the target until the returning limit has had a full hold
    self.sm["liveMapDataSP"].speedLimitValid = False
    self.assertEqual(self.targets(GRACE_FRAMES), [68.] * GRACE_FRAMES)
    self.assertEqual(self.targets(5), held_targets(68., 5), "the applied limit outlived the grace")
    self.sm["liveMapDataSP"].speedLimitValid = True
    self.assertEqual(self.targets(HOLD_FRAMES), held_targets(68., HOLD_FRAMES), "a limit back before its full hold")
    self.assertEqual(self.targets(1), [68.])

  def test_reengaging_never_uses_a_held_limit(self):
    """Selection 68, 75 followed, then lost: the kept 75 does not survive a disengagement, so
    re-engaging within what would have been its grace sees no limit and current engagement speed stands until
    the 75 is back for a full hold. Disengaging while the limit is live holds nothing back: the data
    is current, so the re-engaged SLA follows it again after its own guard."""
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    self.sm["liveMapDataSP"].speedLimitValid = False
    self.assertAlmostEqual(self.drive(DT_MDL, 80)[1], 68., delta=0.05, msg="kept for the grace")
    self.assertEqual(self.targets(1, engaged=False), [68.], "disengaged: the driver's selection")
    self.assertEqual(self.targets(GRACE_FRAMES), [68.] * GRACE_FRAMES, "re-engaged within the grace: a held limit was used")
    self.assertFalse(self.planner.fresh_limit.may_raise)
    self.sm["liveMapDataSP"].speedLimitValid = True
    self.assertEqual(self.targets(HOLD_FRAMES)[-1], 68., "a limit back after re-engagement was applied before a full hold")
    self.check([("the 75 back for a full hold: followed again", STEP, 70, None, True, True, 68.0),
                ("disengaged while the limit is live", 1., 70, None, False, False, 68.0),
                ("re-engaged on the live 75: followed again after SLA's own guard", STEP, 70, None, True, True, 68.0)])

  def test_disengaging_on_live_data_then_losing_it_on_reengagement_raises_nothing(self):
    """Review off_then_loss: 75 followed, disengaged for a second while the data stays live, then the
    data goes invalid on the first re-engaged frame. The off path is terminal for the applied limit, so
    nothing is held through the re-engagement and SLA's guard: current engagement speed stands until the 75 is
    back for a full hold."""
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    self.assertEqual(self.targets(20, engaged=False), [68.] * 20, "disengaged: the driver's selection")
    self.sm["liveMapDataSP"].speedLimitValid = False
    self.assertEqual(self.targets(GRACE_FRAMES + 20), [68.] * (GRACE_FRAMES + 20), "a limit applied before the disengagement was used after it")
    self.assertFalse(self.planner.fresh_limit.may_raise)
    self.sm["liveMapDataSP"].speedLimitValid = True
    self.assertEqual(self.targets(HOLD_FRAMES), [68.] * HOLD_FRAMES, "applied before a full hold")
    self.assertEqual(self.targets(1), [68.])


class TestManualPriority(MessageRig):
  """sla-manual: a set-speed change by the driver wins over automatic activation and re-arm on the very
  frame a debounced limit applies (Review manual_probe: the pending and inactive branches had no such
  priority), and a later distinct limit change still re-arms."""

  def test_a_set_speed_change_on_the_release_frame_wins_over_a_rearm(self):
    self.check([("live 75 limit, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0),
                ("driver sets 30 by hand: 30 is kept", STEP, 40, 30., True, True, 30.0)])
    self.sm["liveMapDataSP"].speedLimit = 55 * MPH
    self.assertEqual(self.targets(HOLD_FRAMES, 30), [30.] * HOLD_FRAMES, "the new 55 was applied before its hold")
    self.check([("driver sets 31 on the frame the 55 applies: 31, not 63.25", DT_MDL, 30, 31., True, True, 31.0),
                ("the 55 is not a new limit any more: 31 stands", STEP, 30, None, True, True, 31.0)])
    self.sm["liveMapDataSP"].speedLimit = 65 * MPH
    self.check([("a later distinct limit, 65: qualifies under the selection ceiling after its hold", STEP, 30, None, True, True, 31.0)])

  def test_a_set_speed_change_on_the_release_frame_wins_over_activation(self):
    self.assertEqual(self.targets(HOLD_FRAMES, 60), [68.] * HOLD_FRAMES, "the first 75 was applied before its hold")
    self.assertNotIn(self.sla.state, ACTIVE_STATES)
    self.check([("driver sets 30 on the frame the first 75 applies: 30, not 85.0", DT_MDL, 60, 30., True, True, 30.0),
                ("the 75 is the limit SLA was given: 30 stands", STEP, 30, None, True, True, 30.0)])
    self.sm["liveMapDataSP"].speedLimit = 55 * MPH
    self.check([("a later distinct limit, 55: qualifies under the selection ceiling after its hold", STEP, 30, None, True, True, 30.0)])


class TestMapSolutionFreshness(FreshnessCase):
  """sla-fresh at the producer: the real map bridge (OsmMapData.publish) republishes the stored
  MapSpeedLimit every second whatever its age, so its message is valid only while native mapd's file
  is a fresh generation and the bridge's own GPS feed is live. Driven the way the device runs it: native
  mapd as a writer that replaces the param file once a second while it is computing, the bridge
  publishing at 1 Hz into the planner's messages, the planner at the model rate."""

  def setUp(self):
    super().setUp()
    self.sm["liveMapDataSP"] = SimpleNamespace()  # nothing until the bridge publishes
    self.sm.alive["liveMapDataSP"] = self.sm.valid["liveMapDataSP"] = False
    param_dir = tempfile.TemporaryDirectory()
    self.addCleanup(param_dir.cleanup)
    self.bridge = OsmMapData.__new__(OsmMapData)
    self.bridge.mem_params = host_env.MemoryParams({}, param_dir=param_dir.name)
    self.bridge.last_position = None
    self.bridge.sm = Messages({"gpsLocationSP": SimpleNamespace(gpsOK=True, hasFix=True)}, now=self.now)
    self.bridge_gps_alive = True  # the bridge's gpsLocationSP subscription
    self.published = []
    self.bridge.pm = SimpleNamespace(send=lambda service, message: self.published.append((service, message)))
    self.native_limit_mph = None  # what native mapd is computing; None while it is stalled, dead or not started
    self.bridge_running = True  # the bridge's 1 Hz loop; False while it is paused (the planner keeps running)
    self.wall_offset = 0.  # a step of the wall clock against the monotonic one (negative: a backward correction)
    wall = mock.patch.object(solution_freshness.time, "time", side_effect=self.wall)
    wall.start()
    self.addCleanup(wall.stop)

  def wall(self):
    """The wall clock the bridge reads (time.time) and the solution file's modification times are set on."""
    return WALL0 + (self.now - 2048.) + self.wall_offset

  def write_solution(self, limit_mph):
    """A native mapd write: the param replaced by a new file whose modification time is the wall clock now."""
    self.bridge.mem_params.put("MapSpeedLimit", limit_mph * MPH)
    os.utime(self.bridge.mem_params.get_param_path("MapSpeedLimit"), (self.wall(), self.wall()))

  def native_writes(self):
    """Native mapd's loop: the param replaced by a new file, value changed or not."""
    self.write_solution(self.native_limit_mph)

  def bridge_publishes(self, deliver=True):
    """The bridge's 1 Hz tick: the stored limit read back and published; the planner receives it now
    unless the test delivers it later itself."""
    self.bridge.publish()
    message = self.published[-1][1]
    if deliver:
      self.deliver(message)
    return message

  def deliver(self, message):
    """The planner's SubMaster receives this bridge message now."""
    self.sm["liveMapDataSP"] = message.as_reader().liveMapDataSP
    self.sm.valid["liveMapDataSP"] = message.valid
    self.sm.alive["liveMapDataSP"] = True
    self.sm.recv_time["liveMapDataSP"] = self.now

  def drive(self, seconds, v_ego_mph, set_by_hand=None, engaged=True, forced_slowdown=False):
    self.begin_step(set_by_hand, engaged)
    v_target = None
    for tick in range(int(round(seconds / DT_MDL))):
      self.tick()
      if self.bridge_gps_alive:
        self.bridge.sm.recv_time["gpsLocationSP"] = self.now
      self.bridge.sm.alive["gpsLocationSP"] = self.bridge.sm.valid["gpsLocationSP"] = self.bridge_gps_alive
      if tick % int(round(1. / DT_MDL)) == 0:
        if self.native_limit_mph is not None:
          self.native_writes()
        if self.bridge_running:
          self.bridge_publishes()
      self.feed_gps()
      v_target, _a = self.planner.update_targets(self.sm, v_ego_mph * MPH, 0., 0. if forced_slowdown else self.set_speed * MPH)
      self.clear_manual_button()
    return self.sla.state, v_target / MPH

  def assert_bridge_message(self, valid, limit_mph):
    message = self.published[-1][1]
    self.assertEqual(message.valid, valid, "the bridge's message validity")
    self.assertAlmostEqual(message.liveMapDataSP.speedLimit / MPH, limit_mph, delta=0.01, msg="the payload the bridge republished")

  def test_bridge_exceptions_are_contained_and_invalidate(self):
    from openpilot.sunnypilot import exception_guard
    self.native_limit_mph = 75.
    self.drive(STEP, 50)
    with mock.patch.object(exception_guard.cloudlog, "exception") as log, mock.patch.object(self.bridge.pm, "send", side_effect=RuntimeError("publisher")):
      for _ in range(100):
        self.bridge.publish()
      self.assertEqual(log.call_count, 2)  # publish failure and failed invalidation are separate contexts
      self.jump(31.)
      self.bridge.publish()
      self.assertEqual(log.call_count, 4)
    for method in ("get_next_speed_limit_and_distance", "get_current_road_name"):
      with self.subTest(method=method), mock.patch.object(self.bridge, method, side_effect=RuntimeError("injected")):
        self.bridge.publish()
        self.assertFalse(self.published[-1][1].valid)
        self.assertEqual(self.published[-1][1].liveMapDataSP.solutionExpiryMonoTime, 0)
        self.assertIsNone(self.bridge.solution_watch.observed_at)
    with mock.patch.object(self.bridge.mem_params, "get_param_path", side_effect=RuntimeError("params")):
      self.bridge.publish()
      self.assertFalse(self.published[-1][1].valid)
    with mock.patch.object(self.bridge, "get_next_speed_limit_and_distance", return_value=(float("inf"), 0.)):
      self.bridge.publish()
      self.assertFalse(self.published[-1][1].valid)
    with mock.patch.object(self.bridge.pm, "send", side_effect=RuntimeError("publisher")):
      self.bridge.publish()  # even invalidation transport failure stays contained
    with mock.patch.object(self.bridge.sm, "update", create=True), mock.patch.object(self.bridge, "update_location", side_effect=RuntimeError("gps")):
      self.bridge.tick()
      self.assertFalse(self.published[-1][1].valid)
    self.bridge.mem_params.put("NextMapSpeedLimit", [1])
    self.bridge.publish()
    self.assertFalse(self.published[-1][1].valid)
    self.bridge.mem_params.put("NextMapSpeedLimit", {})
    self.drive(STEP, 50)
    self.assertTrue(self.published[-1][1].valid)

  def test_solution_is_read_with_its_own_generation(self):
    """read_solution: value and generation come from one open descriptor, so a replacement between the
    open and the fstat or the read cannot pair the old bytes with the new file."""
    params = self.bridge.mem_params
    with self.assertRaises(OSError):
      solution_freshness.read_solution(params)
    params.put("MapSpeedLimit", 85 * MPH)
    value, generation = solution_freshness.read_solution(params)
    self.assertAlmostEqual(value, 85 * MPH)
    real_fstat = os.fstat
    def replace_then_fstat(fd):
      params.put("MapSpeedLimit", 25 * MPH)  # native mapd's rename lands between the open and the fstat
      return real_fstat(fd)
    with mock.patch.object(solution_freshness.os, "fstat", side_effect=replace_then_fstat):
      value_again, generation_again = solution_freshness.read_solution(params)
    self.assertAlmostEqual(value_again, 85 * MPH, msg="the bytes of the file that was opened")
    self.assertEqual(generation_again, generation, "the generation of the file that was opened")
    value_new, generation_new = solution_freshness.read_solution(params)
    self.assertAlmostEqual(value_new, 25 * MPH)
    self.assertNotEqual(generation_new, generation)
    with self.assertRaises(FileNotFoundError):
      solution_freshness.read_solution(host_env.MemoryParams({"MapSpeedLimit": 85 * MPH}))

  def test_bridge_message_is_valid_only_with_a_fresh_generation_and_live_gps(self):
    """Every live() call is one bridge observation. A generation is dated from the observation before
    the one that first saw it, fresh within MAX_SOLUTION_AGE of that on the monotonic clock, and its
    file's modification time must be within the window on the wall clock too."""
    def live(gps_age=0.):
      self.bridge.sm.recv_time["gpsLocationSP"] = self.now - gps_age  # the GPS feed keeps up unless a case says otherwise
      return solution_freshness.current_solution(self.bridge, self.now)[1]
    self.assertFalse(live(), "no solution was ever written")
    self.write_solution(85)
    self.assertFalse(live(), "the first generation seen is a baseline, not a write the bridge watched for")
    self.jump(1.)
    self.write_solution(85)
    self.assertTrue(live(), "a generation first seen one second after the previous observation")
    self.assertAlmostEqual(solution_freshness.current_solution(self.bridge, self.now)[0], 85 * MPH)
    self.jump(solution_freshness.MAX_SOLUTION_AGE - 1.)
    self.assertTrue(live(), "at the edge of the window, dated from the observation before it was first seen")
    self.jump(DT_MDL)
    self.assertFalse(live(), "past the window")
    self.write_solution(85)
    self.assertTrue(live(), "a new generation, dated from the observation a frame ago")
    self.write_solution(85)  # a write right after that observation, then no observation for ten minutes (Review B1)
    self.jump(600.)
    self.assertFalse(live(), "a generation first seen after a 600 s observation gap is as old as the gap")
    self.write_solution(85)
    self.jump(1.)
    self.assertTrue(live(), "the next generation is dated from the observation that ended the gap")
    self.wall_offset = solution_freshness.MAX_SOLUTION_AGE + 0.01
    self.assertFalse(live(), "modification time older than the window on the wall clock, generation fresh on the monotonic one")
    self.wall_offset = -1. - 0.01  # the file was written a second ago on both clocks
    self.assertFalse(live(), "modification time in the future")
    self.wall_offset = 0.
    self.assertTrue(live())
    for what, change in [("GPS subscription dead", lambda: self.bridge.sm.alive.__setitem__("gpsLocationSP", False)),
                         ("GPS message invalid", lambda: self.bridge.sm.valid.__setitem__("gpsLocationSP", False)),
                         ("gpsOK retained False", lambda: setattr(self.bridge.sm["gpsLocationSP"], "gpsOK", False)),
                         ("no fix", lambda: setattr(self.bridge.sm["gpsLocationSP"], "hasFix", False)),
                         ("params without param files", lambda: setattr(self.bridge, "mem_params", host_env.MemoryParams({"MapSpeedLimit": 85 * MPH})))]:
      with self.subTest(what):
        saved = (dict(self.bridge.sm.alive), dict(self.bridge.sm.valid), dict(self.bridge.sm.recv_time),
                 self.bridge.sm["gpsLocationSP"].gpsOK, self.bridge.sm["gpsLocationSP"].hasFix, self.bridge.mem_params)
        change()
        self.assertFalse(live())
        self.bridge.sm.alive, self.bridge.sm.valid, self.bridge.sm.recv_time = dict(saved[0]), dict(saved[1]), dict(saved[2])
        self.bridge.sm["gpsLocationSP"].gpsOK, self.bridge.sm["gpsLocationSP"].hasFix, self.bridge.mem_params = saved[3:]
        self.assertTrue(live(), "the case did not restore the live state")
    self.assertFalse(live(gps_age=solution_freshness.MAX_GPS_AGE + 1.), "GPS message older than MAX_GPS_AGE")
    self.assertTrue(live(gps_age=solution_freshness.MAX_GPS_AGE))

  def test_frozen_solution_behind_a_publishing_bridge_never_raises_the_target(self):
    """The native map process stops while GPS stays live; the bridge republishes the stored 85 for
    as long as it runs, with gpsOK still True (the re-engagement at 30 reached 85.0 mph offline)."""
    self.native_limit_mph = 85
    self.check([("85 zone, set 68: selection ceiling applies once the limit has been current for the hold", STEP, 70, None, True, True, 68.0),
                ("driver sets 30 by hand: 30 is kept", STEP, 40, 30., True, True, 30.0)])
    self.assert_bridge_message(True, 85)
    self.native_limit_mph = None
    self.jump(600.)
    self.check([("native mapd silent for 600 s, bridge republishing the stored 85: 30 stands", STEP, 30, None, True, True, 30.0)])
    self.assert_bridge_message(False, 85)  # the payload is still the stale 85: only the envelope says so
    self.check([("disengaged", STEP, 30, None, False, False, 30.0),
                ("re-engaged at 30 on the stored 85: no activation, 30 stands", STEP, 30, None, True, False, 30.0)])
    self.assertAlmostEqual(self.drive(DT_MDL, 30, forced_slowdown=True)[1], 0., delta=1e-6, msg="a forced slowdown must win")
    self.native_limit_mph = 85
    self.check([("native mapd computing again: the re-engaged SLA may follow the 85 now", STEP, 30, None, True, True, 30.0),
                ("driver sets 35 by hand: 35 is kept", STEP, 40, 35., True, True, 35.0)])
    self.assert_bridge_message(True, 85)
    self.check([("the same 85 again: not a new limit, 35 stands", STEP, 35, None, True, True, 35.0)])
    self.native_limit_mph = 55
    self.check([("a new limit, 55, computed now: qualifies under the selection ceiling after the hold", STEP, 35, None, True, True, 35.0)])

  def test_wall_clock_step_cannot_revive_an_expired_solution(self):
    """Review wall_rewind: the file unchanged for 600 s, then a backward wall-clock correction that
    puts the wall clock just after the file's modification time. The wall-clock condition passes again,
    the generation's dated age on the monotonic clock does not, so the file stays expired until native
    mapd writes again."""
    self.native_limit_mph = 85
    self.check([("85 zone, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0),
                ("driver sets 30 by hand: 30 is kept", STEP, 40, 30., True, True, 30.0)])
    self.native_limit_mph = None
    self.jump(600.)
    self.check([("stale; disengaged", 1., 30, None, False, False, 30.0)])
    self.wall_offset = -600. + 0.1  # the wall clock steps back to 0.1 s after the file's modification time
    self.assertTrue(solution_freshness.written_recently(solution_freshness.read_solution(self.bridge.mem_params)[1], self.wall()))
    self.check([("backward wall step, no native write, re-engaged at 30: 30 stands", STEP, 30, None, True, False, 30.0)])
    self.assert_bridge_message(False, 85)
    self.assertAlmostEqual(self.drive(DT_MDL, 30, forced_slowdown=True)[1], 0., delta=1e-6)
    self.native_limit_mph = 85
    self.check([("native mapd writing again: follows after the hold", STEP, 30, None, True, True, 30.0)])

  def test_a_replacement_during_publish_cannot_certify_the_old_payload(self):
    """Review read_stat_target and read_stat_race: native mapd stalls, then its next write (a lower 25)
    lands while the bridge is publishing, after the value was read. The generation certified is the one
    the bytes came from, so the stale 85 goes out invalid and the 25 follows on the next tick."""
    self.set_speed = 30.
    self.native_limit_mph = 85
    self.check([("85 zone, set 30: selection ceiling applies", STEP, 30, None, True, True, 30.0)])
    self.native_limit_mph = None
    self.check([("native mapd stalled: hold 85", 8., 30, None, True, True, 30.0)])
    self.assert_bridge_message(False, 85)
    stock_next = self.bridge.get_next_speed_limit_and_distance
    def replace_between_read_and_publish():
      self.write_solution(25)
      return stock_next()
    self.bridge.get_next_speed_limit_and_distance = replace_between_read_and_publish
    self.assertAlmostEqual(self.drive(DT_MDL, 30)[1], 30., delta=0.05)
    self.assert_bridge_message(False, 85)  # the old payload with its own expired generation, not the new file's
    self.bridge.get_next_speed_limit_and_distance = stock_next
    self.assertAlmostEqual(self.drive(1., 30)[1], 30., delta=0.05, msg="the 25 written during publish was applied before the hold")
    self.assert_bridge_message(True, 25)
    self.assertAlmostEqual(self.drive(HOLD, 30)[1], 28.75, delta=0.05, msg="the 25 written during publish is the next tick's fresh limit")
    self.jump(600.)  # the race with a 600 s old payload (read_stat_race): same outcome
    self.bridge.get_next_speed_limit_and_distance = replace_between_read_and_publish
    self.assertAlmostEqual(self.drive(DT_MDL, 30)[1], 28.75, delta=0.05)
    self.assert_bridge_message(False, 25)

  def test_a_generation_first_seen_after_an_observation_gap_is_not_fresh(self):
    """Review unobserved_generation: a native write lands right after the bridge's last observation,
    then native mapd and the bridge both pause for ten minutes while the planner keeps running. When
    the bridge resumes it sees a generation it never watched for: dated from its last observation, 600 s
    old, so the re-engaged SLA stays at the selection until native mapd writes again."""
    self.native_limit_mph = 85
    self.check([("85 zone, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0),
                ("driver sets 30 by hand: 30 is kept", STEP, 40, 30., True, True, 30.0),
                ("disengaged", 1., 30, None, False, False, 30.0)])
    self.native_limit_mph = None
    self.bridge_running = False
    self.write_solution(85)  # unseen by the bridge
    self.jump(600.)
    self.bridge_running = True
    self.check([("bridge resumed, native still stopped, re-engaged at 30: 30 stands", STEP, 30, None, True, False, 30.0)])
    self.assert_bridge_message(False, 85)
    self.assertAlmostEqual(self.drive(DT_MDL, 30, forced_slowdown=True)[1], 0., delta=1e-6)
    self.native_limit_mph = 85
    self.check([("native mapd writing again: follows after the hold", STEP, 30, None, True, True, 30.0)])

  def test_the_bridge_publishes_the_solutions_expiry(self):
    """The expiry in the message is the generation's dated time plus the bridge's window, fixed when the file
    was read, not the publish time: a bridge that stalls between reading and sending carries the same expiry."""
    self.native_limit_mph = 85
    self.check([("85 zone, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0)])
    self.native_limit_mph = None
    self.bridge_running = False
    self.bridge_publishes()  # the observation before the write
    dated = self.now
    self.tick()
    self.write_solution(85)
    for _ in range(19):
      self.tick()
    message = self.bridge_publishes()
    self.assertTrue(message.valid)
    self.assertEqual(message.liveMapDataSP.solutionExpiryMonoTime, expiry_ns(dated + solution_freshness.MAX_SOLUTION_AGE))
    self.jump(0.6)  # the bridge is slow between its read and its send: the expiry it stamped does not move
    self.assertEqual(self.bridge_publishes().liveMapDataSP.solutionExpiryMonoTime, expiry_ns(dated + solution_freshness.MAX_SOLUTION_AGE))
    self.jump(solution_freshness.MAX_SOLUTION_AGE)
    message = self.bridge_publishes()
    self.assertFalse(message.valid)
    self.assertEqual(message.liveMapDataSP.solutionExpiryMonoTime, 0, "an expired solution carries no deadline")
    self.bridge_gps_alive = False
    self.native_limit_mph = 85
    self.tick()
    self.native_writes()
    self.tick()
    self.bridge.sm.alive["gpsLocationSP"] = self.bridge.sm.valid["gpsLocationSP"] = False
    message = self.bridge_publishes()
    self.assertFalse(message.valid)
    self.assertEqual(message.liveMapDataSP.solutionExpiryMonoTime, 0, "a solution without live GPS carries no deadline")

  def test_the_end_to_end_age_budget(self):
    """Review layered_age and delivery_delay at the edges: a write just after a bridge observation, the
    bridge publishing at 1 Hz and a last time a frame inside its window, that last message delivered to
    the planner after a delay (0 to 1 s), the bridge then silent while the planner's GPS stays healthy.
    Raise authority ends by END_TO_END_BUDGET after the write whatever the delay: the expiry
    (2.5 s dated at the bridge) travels in the message, and the grace (2 s) counts from a frame at or
    before it. Measured from the write the test itself made."""
    last_raised = {}
    for delay in (0., 0.05, 0.1, 0.2, 0.5, 1.):
      with self.subTest(delivery_delay=delay):
        self.setUp()
        self.native_limit_mph = 85
        self.set_speed = 30.
        self.check([("85 zone, set 30: selection ceiling applies", STEP, 30, None, True, True, 30.0)])
        self.native_limit_mph = None
        self.bridge_running = False
        self.bridge_publishes()  # the observation before the write
        observed = self.now
        written = None
        pending = None  # (deliver at, message)
        ages = []
        edge = int(round(solution_freshness.MAX_SOLUTION_AGE / DT_MDL)) - 1  # dated age a frame inside the window
        for frame in range(1, 200):
          self.tick()
          self.bridge.sm.recv_time["gpsLocationSP"] = self.now
          if frame == 1:
            self.write_solution(85)
            written = self.now
          if frame % 20 == 0 and frame < edge:
            self.bridge_publishes()
          elif frame == edge:
            pending = (self.now + delay, self.bridge_publishes(deliver=False))
            self.assertTrue(pending[1].valid, "a publish inside the bridge's window must be valid")
          if pending is not None and self.now >= pending[0] - 1e-9:
            self.deliver(pending[1])
            pending = None
          self.feed_gps()
          v_target, _a = self.planner.update_targets(self.sm, 30 * MPH, 0., self.set_speed * MPH)
          ages.append((self.now - written, self.planner.fresh_limit.may_raise))
          self.assertAlmostEqual(v_target / MPH, 30.)
        raised = [age for age, authority in ages if authority]
        fallen = [age for age, authority in ages if not authority]
        self.assertLessEqual(raised[-1], solution_freshness.END_TO_END_BUDGET, "raise authority exceeded the solution budget")
        self.assertLessEqual(fallen[0], solution_freshness.END_TO_END_BUDGET + DT_MDL)
        self.assertGreaterEqual(raised[-1], solution_freshness.END_TO_END_BUDGET - 4 * DT_MDL, "the case did not reach the edge of the budget")
        last_raised[delay] = raised[-1]
        self.assertAlmostEqual(last_raised[delay], last_raised[0.], msg="a late delivery moved the end of the raise")
        self.assertAlmostEqual(solution_freshness.END_TO_END_BUDGET, solution_freshness.MAX_SOLUTION_AGE + limit_freshness.GRACE)
        self.assertGreater(self.now - observed, solution_freshness.END_TO_END_BUDGET)
        self.doCleanups()

  def test_dead_gps_behind_a_publishing_bridge_never_raises_the_target(self):
    """The GPS receiver dies; native mapd keeps rewriting its solution from the last position it was
    given, so the file keeps changing, and the bridge's retained gpsOK is still True."""
    self.native_limit_mph = 85
    self.check([("85 zone, set 68: selection ceiling applies", STEP, 70, None, True, True, 68.0),
                ("driver sets 30 by hand: 30 is kept", STEP, 40, 30., True, True, 30.0)])
    self.jump(600.)
    self.bridge_gps_alive = self.gps_alive = False
    self.check([("GPS dead at the bridge and the planner, native still writing, bridge republishing: 30 stands", STEP, 30, None, True, True, 30.0)])
    self.assert_bridge_message(False, 85)
    self.check([("disengaged", STEP, 30, None, False, False, 30.0),
                ("re-engaged at 30: no activation, 30 stands", STEP, 30, None, True, False, 30.0)])
    self.bridge_gps_alive = True
    self.check([("the bridge's GPS back, the planner's still dead: 30 stands", STEP, 30, None, True, False, 30.0)])
    self.assert_bridge_message(True, 85)
    self.bridge_gps_alive, self.gps_alive = False, True
    self.check([("the planner's GPS back, the bridge's dead: 30 stands", STEP, 30, None, True, False, 30.0)])
    self.assert_bridge_message(False, 85)
    self.bridge_gps_alive = True
    self.check([("both back: the re-engaged SLA may follow the 85 now", STEP, 30, None, True, True, 30.0),
                ("driver sets 35 by hand: 35 is kept", STEP, 40, 35., True, True, 35.0)])
    self.check([("the same 85 again: not a new limit, 35 stands", STEP, 35, None, True, True, 35.0)])
    self.native_limit_mph = 55
    self.check([("a new limit, 55, computed now with GPS live: qualifies under the selection ceiling after the hold", STEP, 35, None, True, True, 35.0)])


if __name__ == "__main__":
  unittest.main()
