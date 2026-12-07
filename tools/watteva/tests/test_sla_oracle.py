"""Independent acceptance oracle for the sla-fresh / sla-follows / sla-manual contract.

Drives the real resolver, Speed Limit Assist and planner (and, in the bridge rig, the real map bridge
over real files) with scripted and randomized input sequences, and judges the planner's cruise target
against a model built only from those inputs and the published message envelopes: it reads nothing
from FreshLimit or SolutionWatch. Properties, checked together on every frame:

  P0 derivation   the target is 0 (forced), the selection, or 1.15 x a limit value the sequence fed
  P1 forced       a forced slowdown (v_cruise 0) gives 0 on that frame
  P2 manual/off   a set-speed change gives the selection on that frame; disengaged frames give it too
  P3 application  a value in the target has a qualifying frame at most GRACE ago and within the current
    and hold      engagement: a frame on which it had been current on every frame of the last HOLD
                  seconds (either direction, after any loss, after a re-engagement). The grace is fixed
                  and does not chain through one-frame recoveries (they make no qualifying frame), and
                  nothing applied before a disengagement survives it
  P5 budget       the originating solution behind a raised or held target is at most BUDGET old: in the
                  bridge rig the age of the native write the bridge read (6.0 s), in the planner rig the
                  age of the message (3.5 s, the planner's share: 1.5 s message window + 2 s grace)
  P6 car          a car-sourced limit never puts the target above the selection
  P7 liveness     a value current on every frame of the last HOLD seconds, with longitudinal control on
                  for SLA's guard, no re-arm block and no forced slowdown, is in the target by then
  P8 ceiling      the numeric ceiling, as one more assertion: at most max(selection, 1.15 x a value
                  current within the last GRACE)
  P9 envelope     (bridge rig) the bridge marks a message valid only when the oracle's model says the
                  solution it carries was written after the bridge's previous observation, within the
                  bridge window on both clocks, with the bridge's GPS live

"Current" is the oracle's own reading of the inputs: the latest limit message received, valid, received
within the message window, and (map) with the planner's GPS live. The scripted rows are Review
reproductions (review review finding: unobserved_generation, off_then_loss, grace_chain, the two
coincident manual changes, layered_age) and the owner's behaviour rows; each fails on 8819033c5.
"""
import os
import random
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from . import host_env
from .test_sla import EPOCH_MS, MPH, FreshnessCase, Messages
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.mapd.live_map_data import solution_freshness
from openpilot.sunnypilot.mapd.live_map_data.osm_map_data import OsmMapData
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Policy

LimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source

# the contract's numbers, written here on their own rather than imported from the modules under test
HOLD = 2.0  # s a value must be current without a break before it may appear in the target
GRACE = 2.0  # s a value may stay in the target after the last frame it qualified
MESSAGE_WINDOW = 1.5  # s a limit message counts after receipt
GPS_WINDOW = 3.0  # s the planner's GPS message counts after receipt
BRIDGE_WINDOW = 2.5  # s a solution's dated age may be at the publish that carries it
BUDGET = 6.0  # s end to end, from the native write to the last frame it can back a raised or held target
PLANNER_BUDGET = MESSAGE_WINDOW + GRACE
SLA_GUARD = 0.5  # s SLA waits after engagement before activating (upstream DISABLED_GUARD_PERIOD)
OFFSET = 1.15
VALUES = (25., 35., 55., 65., 75., 85.)  # mph; 1.15 x none of these is one of SELECTIONS
SELECTIONS = (30., 45., 68., 80., 90.)  # mph, all below V_CRUISE_MAX so a change is one the car reports
WALL0 = EPOCH_MS / 1000.
EPS = 0.05  # mph


class Oracle:
  """The model and the checks, fed inputs and targets by a rig."""

  def __init__(self, source, budget):
    self.source = source
    self.budget = budget
    self.messages = []  # (recv, value mph, legit, origin): the limit messages the planner received
    self.frames = []  # per frame: SimpleNamespace(now, selection, engaged, forced, gps, target, current)
    self.envelopes = []  # bridge rig: (publish time, product valid flag, legit)

  def message(self, recv, value_mph, legit, origin):
    self.messages.append((recv, value_mph, bool(legit), origin))

  def current(self, now, gps_live):
    """The value current at a frame: the latest message received, legit, within the window; map needs GPS."""
    if not self.messages:
      return None
    recv, value, legit, _origin = self.messages[-1]
    if not legit or not 0. <= now - recv <= MESSAGE_WINDOW or value <= 0.:
      return None
    if self.source == LimitSource.map and not gps_live:
      return None
    return value

  def frame(self, now, selection, engaged, forced, gps_live, target_mph):
    self.frames.append(SimpleNamespace(now=now, selection=selection, engaged=engaged, forced=forced, gps=gps_live,
                                       target=target_mph, current=self.current(now, gps_live)))

  @staticmethod
  def applied(frame):
    """The limit value the target reflects on a frame, None for the selection or a forced zero."""
    if frame.forced or abs(frame.target - frame.selection) < EPS:
      return None
    return frame.target / OFFSET

  def qualifies(self, i, value):
    """Frame i ends a run of `value` current on every frame of the last HOLD seconds."""
    end = self.frames[i].now
    j = i
    while j >= 0 and self.frames[j].current is not None and abs(self.frames[j].current - value) < EPS:
      if end - self.frames[j].now >= HOLD:
        return True
      j -= 1
    return False

  def check(self, test, label=""):
    frames = self.frames
    qualified = {}  # value -> frame indexes that qualify, in order
    reengaged_at = 0  # index of the first engaged frame of the current engagement
    guard_from = 0  # index SLA's engagement guard counts from: re-engagement, or a set-speed change inside the guard
    sla_known = None  # the value last handed to SLA: the value of the latest engaged qualifying frame
    manual_block = None  # the value SLA knew when the driver last changed the set speed (sla-rearm), until another is handed over
    for i, f in enumerate(frames):
      where = f"{label} frame {i} t={f.now - frames[0].now:.2f}: target {f.target:.2f} selection {f.selection:.0f}"
      if i and f.engaged and not frames[i - 1].engaged:
        reengaged_at = guard_from = i
        manual_block = None
      qualifying = f.current is not None and self.qualifies(i, f.current)
      if qualifying:
        qualified.setdefault(f.current, []).append(i)  # whatever the target shows: the hold may complete out of sight
        if f.engaged:
          if manual_block is not None and abs(manual_block - f.current) >= EPS:
            manual_block = None  # another limit handed to SLA: armed again
          sla_known = f.current
      manual = i > 0 and abs(f.selection - frames[i - 1].selection) > EPS
      if manual and f.engaged:
        if f.now - frames[guard_from].now < SLA_GUARD + 2 * DT_MDL:
          guard_from = i  # SLA restarts its guard on a set-speed change while still disabled
        manual_block = sla_known
      # P1 forced, P2 manual and off
      if f.forced:
        test.assertEqual(f.target, 0., f"P1 forced slowdown not zero: {where}")
        continue
      if not f.engaged or manual:
        test.assertAlmostEqual(f.target, f.selection, delta=EPS, msg=f"P2 {'disengaged' if not f.engaged else 'manual change'}: {where}")
        continue
      value = self.applied(f)
      if value is not None:
        # P0 derivation
        matches = [v for v in VALUES if abs(v - value) < EPS]
        test.assertTrue(matches, f"P0 target is not the selection, zero, or 1.15 x a fed value: {where}")
        value = matches[0]
        # P6 car
        if self.source == LimitSource.car:
          test.assertLessEqual(f.target, f.selection + EPS, f"P6 car-sourced limit raised the target: {where}")
        # P3 application and hold: a qualifying frame of this engagement at most GRACE ago
        recent = [j for j in qualified.get(value, []) if j >= reengaged_at and f.now - frames[j].now <= GRACE]
        test.assertTrue(recent, f"P3 {value:.0f} in the target with no {HOLD} s of continuous currency within {GRACE} s in this engagement: {where}")
        # P5 budget: a legit message with this value young enough
        young = [m for m in self.messages if m[0] <= f.now and abs(m[1] - value) < EPS and m[2] and f.now - m[3] <= self.budget]
        test.assertTrue(young, f"P5 {value:.0f} in the target with no originating solution within {self.budget} s: {where}")
        # P8 ceiling
        window = [g.current for g in frames[:i + 1] if f.now - g.now <= GRACE and g.current is not None]
        ceiling = max([f.selection] + [v * OFFSET for v in window])
        test.assertLessEqual(f.target, ceiling + EPS, f"P8 above the ceiling {ceiling:.2f}: {where}")
      # P7 liveness: a value current for HOLD with SLA engaged past its guard and nothing blocking it is in the target
      if qualifying:
        engaged_for = f.now - frames[guard_from].now
        blocked = manual_block is not None and abs(manual_block - f.current) < EPS
        lowering_car = self.source == LimitSource.car and f.current * OFFSET < f.selection
        if engaged_for >= SLA_GUARD + 2 * DT_MDL and not blocked and (self.source == LimitSource.map or lowering_car):
          test.assertIsNotNone(value, f"P7 {f.current:.0f} current for {HOLD} s but not in the target: {where}")
          test.assertAlmostEqual(value, f.current, delta=EPS, msg=f"P7 {f.current:.0f} current for {HOLD} s but the target shows another value: {where}")
    # P9 envelope soundness
    for publish, flag, legit in self.envelopes:
      test.assertTrue(legit or not flag, f"P9 {label}: the bridge marked a message valid at t={publish - frames[0].now:.2f} that the model says is not")


class PlannerRig(FreshnessCase):
  """The real resolver, SLA and planner (test_sla's FreshnessCase) fed synthesized limit messages, map
  or car sourced, by the test; nothing arrives unless the test publishes it."""

  source = LimitSource.map

  def setUp(self):
    super().setUp()
    if self.source == LimitSource.car:
      self.sla.params.put("SpeedLimitPolicy", int(Policy.car_state_only))
      self.planner.resolver.policy = int(Policy.car_state_only)
    self.service = "liveMapDataSP" if self.source == LimitSource.map else "carStateSP"
    self.sm["liveMapDataSP"] = SimpleNamespace(speedLimit=0., speedLimitValid=False, speedLimitAhead=0., speedLimitAheadValid=False,
                                               speedLimitAheadDistance=0.)
    self.sm.alive[self.service] = self.sm.valid[self.service] = False
    self.oracle = Oracle(self.source, PLANNER_BUDGET)
    self.selection = 68.
    self.gps_live = True

  def publish(self, value_mph, valid=True):
    """A limit message received by the planner now."""
    if self.source == LimitSource.map:
      self.sm["liveMapDataSP"].speedLimit = value_mph * MPH
      self.sm["liveMapDataSP"].speedLimitValid = value_mph > 0
    else:
      self.sm["carStateSP"].speedLimit = value_mph * MPH
    self.sm.alive[self.service] = True
    self.sm.valid[self.service] = valid
    self.sm.recv_time[self.service] = self.now
    self.oracle.message(self.now, value_mph, valid and value_mph > 0, self.now)

  def step(self, selection=None, engaged=True, forced=False, gps_live=None, v_ego_mph=50):
    """One planner frame with these inputs; the clock has already ticked."""
    if selection is not None:
      self.selection = selection
    if gps_live is not None:
      self.gps_live = gps_live
    self.sm["carState"].vCruiseCluster = self.selection * MPH * CV.MS_TO_KPH
    self.sm["carControl"].enabled = engaged
    if self.gps_live:
      self.sm["gpsLocation"].unixTimestampMillis = EPOCH_MS + (self.now - self.t0) * 1000.
      self.sm.recv_time["gpsLocation"] = self.now
    self.sm.alive["gpsLocation"] = self.sm.valid["gpsLocation"] = self.gps_live
    v_target, _a = self.planner.update_targets(self.sm, v_ego_mph * MPH, 0., 0. if forced else self.selection * MPH)
    target = round(v_target / MPH, 2)
    self.oracle.frame(self.now, self.selection, engaged, forced, self.gps_live and 0. <= self.now - self.sm.recv_time["gpsLocation"] <= GPS_WINDOW,
                      target)
    return target

  def run(self, frames, value_mph, valid=True, every=20, selection=None, engaged=True, forced=False, gps_live=None):
    """frames frames with the message republished every `every` frames (the first frame included)."""
    targets = []
    for k in range(frames):
      self.tick()
      if k % every == 0:
        self.publish(value_mph, valid)
      targets.append(self.step(selection, engaged, forced, gps_live))
      selection = None
    return targets


class BridgeRig(PlannerRig):
  """PlannerRig behind the real map bridge (OsmMapData.publish over real files): native mapd is a
  writer the test drives, the bridge publishes when the test says, the planner receives what it publishes."""

  def setUp(self):
    super().setUp()
    param_dir = tempfile.TemporaryDirectory()
    self.addCleanup(param_dir.cleanup)
    self.bridge = OsmMapData.__new__(OsmMapData)
    self.bridge.mem_params = host_env.MemoryParams({}, param_dir=param_dir.name)
    self.bridge.last_position = None
    self.bridge.sm = Messages({"gpsLocationSP": SimpleNamespace(gpsOK=True, hasFix=True)}, now=self.now)
    self.bridge_gps_live = True
    self.published = []
    self.bridge.pm = SimpleNamespace(send=lambda service, message: self.published.append((service, message)))
    self.wall_offset = 0.
    wall = mock.patch.object(solution_freshness.time, "time", side_effect=self.wall)
    wall.start()
    self.addCleanup(wall.stop)
    self.oracle = Oracle(LimitSource.map, BUDGET)
    self.writes = []  # (monotonic time, wall time, value mph)
    self.observations = []  # monotonic times the bridge read the file

  def wall(self):
    return WALL0 + (self.now - 2048.) + self.wall_offset

  def write(self, value_mph):
    """A native mapd write now: the param replaced by a new file dated on the wall clock."""
    self.bridge.mem_params.put("MapSpeedLimit", value_mph * MPH)
    os.utime(self.bridge.mem_params.get_param_path("MapSpeedLimit"), (self.wall(), self.wall()))
    self.writes.append((self.now, self.wall(), value_mph))

  def bridge_publish(self):
    """The bridge's tick now: it reads the file and publishes; the planner receives the message."""
    if self.bridge_gps_live:
      self.bridge.sm.recv_time["gpsLocationSP"] = self.now
    self.bridge.sm.alive["gpsLocationSP"] = self.bridge.sm.valid["gpsLocationSP"] = self.bridge_gps_live
    self.bridge.publish()
    service, message = self.published[-1]
    self.sm[service] = message.as_reader().liveMapDataSP
    self.sm.valid[service] = message.valid
    self.sm.alive[service] = True
    self.sm.recv_time[service] = self.now
    # the model: the bridge reads the latest write; the write happened after the observation before the first one
    # that could see it, so it is at most that old; legit if that bound and the file's wall-clock age are both
    # within the bridge window and the bridge's GPS is live. A write no earlier observation preceded is undated.
    self.observations.append(self.now)
    read = [w for w in self.writes if w[0] <= self.now]
    legit, origin, value = False, None, 0.
    if read:
      written, written_wall, value = read[-1]
      origin = written
      first = next(k for k, obs in enumerate(self.observations) if obs >= written)
      dated = self.observations[first - 1] if first else None
      legit = (dated is not None and 0. <= self.now - dated <= BRIDGE_WINDOW
               and 0. <= self.wall() - written_wall <= BRIDGE_WINDOW and self.bridge_gps_live)
    self.oracle.envelopes.append((self.now, message.valid, legit))
    self.oracle.message(self.now, value if message.liveMapDataSP.speedLimitValid else 0., legit and message.liveMapDataSP.speedLimitValid, origin)

  def run(self, frames, value_mph=None, writer_every=20, bridge_every=20, selection=None, engaged=True, forced=False, gps_live=None):
    """frames frames; native writes value_mph every writer_every frames (None: stalled), the bridge
    publishes every bridge_every frames (None: paused)."""
    targets = []
    for k in range(frames):
      self.tick()
      if value_mph is not None and writer_every and k % writer_every == 0:
        self.write(value_mph)
      if bridge_every and k % bridge_every == 1 % bridge_every:
        self.bridge_publish()
      targets.append(self.step(selection, engaged, forced, gps_live))
      selection = None
    return targets


class TestScriptedRows(unittest.TestCase):
  """Review reproductions and the owner's behaviour rows, judged by the oracle."""

  def planner(self, source=LimitSource.map):
    rig = PlannerRig("setUp") if source == LimitSource.map else CarPlannerRig("setUp")
    rig.setUp()
    self.addCleanup(rig.doCleanups)
    return rig

  def bridge(self):
    rig = BridgeRig("setUp")
    rig.setUp()
    self.addCleanup(rig.doCleanups)
    return rig

  def test_off_then_loss(self):
    """B2: disengaged for a second on live data, then the data invalid on the first re-engaged frame."""
    r = self.planner()
    self.assertAlmostEqual(r.run(100, 75)[-1], 86.25, delta=EPS)
    r.run(20, 75, engaged=False)
    bad = r.run(60, 75, valid=False)
    self.assertEqual(max(bad), 68., "a limit applied before the disengagement was used after it")
    r.oracle.check(self, "off_then_loss")

  def test_grace_chain(self):
    """B3: 1.5 s lost, one frame back, thirty times: the grace is one fixed deadline."""
    r = self.planner()
    self.assertAlmostEqual(r.run(100, 75)[-1], 86.25, delta=EPS)
    targets = []
    for _cycle in range(30):
      targets += r.run(30, 75, valid=False, every=1)
      targets += r.run(1, 75, every=1)
    self.assertEqual(max(targets[40:]), 68., "one-frame recoveries chained the grace")
    self.assertEqual(min(targets[:40]), 86.25)
    targets = r.run(45, 75, every=1)  # the last cycle's one valid frame began this hold
    self.assertEqual(targets[:39], [68.] * 39)
    self.assertAlmostEqual(targets[39], 86.25, delta=EPS, msg="a full hold did not re-apply the limit")
    r.oracle.check(self, "grace_chain")

  def test_manual_change_on_the_release_frame_beats_a_rearm(self):
    """Review manual_probe, first case: inactive after the driver chose 30; a 55 completes its hold on
    the frame the driver changes 30 -> 31."""
    r = self.planner()
    self.assertAlmostEqual(r.run(100, 75)[-1], 86.25, delta=EPS)
    self.assertEqual(r.run(1, 75, selection=30.)[-1], 30.)
    r.run(40, 55, every=1)
    self.assertEqual(r.run(1, 55, every=1, selection=31.)[-1], 31., "the re-arm beat the driver's change")
    self.assertEqual(max(r.run(60, 55)), 31.)
    self.assertAlmostEqual(r.run(60, 65)[-1], 74.75, delta=EPS, msg="a later distinct limit did not re-arm")
    r.oracle.check(self, "manual_rearm")

  def test_manual_change_on_the_release_frame_beats_activation(self):
    """Review manual_probe, second case: pending during the first acquisition; the 75 completes its hold
    on the frame the driver changes 68 -> 30."""
    r = self.planner()
    r.run(40, 75, every=1)
    self.assertEqual(r.run(1, 75, every=1, selection=30.)[-1], 30., "the activation beat the driver's change")
    self.assertEqual(max(r.run(60, 75)), 30.)
    self.assertAlmostEqual(r.run(60, 55)[-1], 63.25, delta=EPS)
    r.oracle.check(self, "manual_activation")

  def test_directions_and_overrides(self):
    """The owner's rows: both directions apply on the 41st frame; forced zero and a manual change win in the grace."""
    r = self.planner()
    self.assertAlmostEqual(r.run(100, 75)[-1], 86.25, delta=EPS)
    low = r.run(41, 25, every=1)
    self.assertEqual(low[:40], [86.25] * 40)
    self.assertAlmostEqual(low[40], 28.75, delta=EPS)
    high = r.run(41, 85, every=1)
    self.assertEqual(high[:40], [28.75] * 40)
    self.assertAlmostEqual(high[40], 97.75, delta=EPS)
    self.assertAlmostEqual(r.run(1, 85, valid=False)[-1], 97.75, delta=EPS)
    self.assertEqual(r.run(1, 85, valid=False, forced=True)[-1], 0.)
    self.assertEqual(r.run(1, 85, valid=False, selection=31.)[-1], 31.)
    r.oracle.check(self, "directions")

  def test_car_source_only_lowers(self):
    r = self.planner(LimitSource.car)
    self.assertEqual(max(r.run(100, 75, selection=30.)), 30.)
    self.assertEqual(r.run(40, 25)[-1], 30.)
    self.assertAlmostEqual(r.run(1, 25)[-1], 28.75, delta=EPS)
    self.assertEqual(r.run(100, 25, valid=False)[-1], 30.)
    r.oracle.check(self, "car")

  def test_unobserved_generation(self):
    """B1: a native write just after the bridge's last observation, then writer and bridge pause for
    ten minutes while the planner keeps running (here: a 600 s step of the clock between frames);
    the bridge resumes on a generation it never watched for."""
    r = self.bridge()
    self.assertAlmostEqual(r.run(100, 85)[-1], 97.75, delta=EPS)
    self.assertEqual(r.run(1, 85, selection=30.)[-1], 30.)
    r.run(20, 85, engaged=False)
    r.write(85)
    r.jump(600.)
    resumed = r.run(65, None, bridge_every=20)
    self.assertEqual(max(resumed), 30., "a 600 s old generation raised the target")
    self.assertEqual(r.run(1, None, forced=True)[-1], 0.)
    self.assertAlmostEqual(r.run(100, 85)[-1], 97.75, delta=EPS)
    r.oracle.check(self, "unobserved_generation")

  def test_layered_age(self):
    """Review layered_age: native writes stop, the bridge publishes its last valid sample at the edge
    of its window and stops, the planner's GPS stays healthy: the target falls within the budget."""
    r = self.bridge()
    self.assertAlmostEqual(r.run(100, 85, selection=30.)[-1], 97.75, delta=EPS)
    r.run(1, None, bridge_every=None)
    r.bridge_publish()  # the observation before the last write
    r.tick()
    r.write(85)
    r.step()
    written = r.now
    for k in range(2, 49):
      r.tick()
      if k in (20, 40):
        r.bridge_publish()
      r.step()
    r.tick()
    r.bridge_publish()  # the last publish, a frame inside the bridge's window
    r.step()
    self.assertTrue(r.published[-1][1].valid)
    targets = [(r.now - written, r.run(1, None, bridge_every=None)[-1]) for _ in range(120)]
    raised = [age for age, t in targets if t > 30.]
    self.assertGreaterEqual(raised[-1], BUDGET - 4 * DT_MDL, "the case did not reach the edge of the budget")
    self.assertLessEqual(raised[-1], BUDGET)
    r.oracle.check(self, "layered_age")

  def test_wall_rewind(self):
    """A backward wall-clock step onto the old file's modification time revives nothing."""
    r = self.bridge()
    self.assertAlmostEqual(r.run(100, 85)[-1], 97.75, delta=EPS)
    self.assertEqual(r.run(1, 85, selection=30.)[-1], 30.)
    r.run(20, None, engaged=False)
    r.jump(600.)
    r.wall_offset = -600.
    self.assertEqual(max(r.run(100, None)), 30.)
    r.oracle.check(self, "wall_rewind")


class CarPlannerRig(PlannerRig):
  source = LimitSource.car


class TestRandomizedSequences(unittest.TestCase):
  """Seeded random sequences of segments: value, validity, cadence, engagement, selection, GPS, forced
  slowdowns, clock steps; and in the bridge rig writer pauses, bridge pauses, bridge GPS drops and wall
  steps. Every frame is judged by the oracle."""

  def segments(self, rng, frames):
    """(length, value, valid, every, engaged, selection, gps, forced, jump) per segment, summing to frames."""
    left = frames
    while left > 0:
      length = min(left, rng.choice([1, 2, 5, 11, 20, 30, 41, 45, 60, 100]))
      left -= length
      yield {"length": length, "value": rng.choice(VALUES), "valid": rng.random() < 0.8, "every": rng.choice([1, 20, 20, 25, 35]),
             "engaged": rng.random() < 0.85, "selection": rng.choice(SELECTIONS) if rng.random() < 0.3 else None,
             "gps": rng.random() < 0.9, "forced": rng.random() < 0.03,
             "jump": rng.choice([0., 0., 0., 0., 3., 10., 700.]) if rng.random() < 0.08 else 0.}

  def drive(self, rig, rng, frames):
    for seg in self.segments(rng, frames):
      if seg["jump"]:
        rig.jump(seg["jump"])
      rig.run(seg["length"], seg["value"], valid=seg["valid"], every=seg["every"], selection=seg["selection"],
              engaged=seg["engaged"], forced=seg["forced"], gps_live=seg["gps"])

  def test_planner_map_sequences(self):
    for seed in range(20):
      with self.subTest(seed=seed):
        rig = PlannerRig("setUp")
        rig.setUp()
        try:
          self.drive(rig, random.Random(seed), 1500)
          rig.oracle.check(self, f"map seed {seed}")
        finally:
          rig.doCleanups()

  def test_planner_car_sequences(self):
    for seed in range(8):
      with self.subTest(seed=seed):
        rig = CarPlannerRig("setUp")
        rig.setUp()
        try:
          self.drive(rig, random.Random(100 + seed), 1500)
          rig.oracle.check(self, f"car seed {seed}")
        finally:
          rig.doCleanups()

  def test_bridge_sequences(self):
    for seed in range(6):
      with self.subTest(seed=seed):
        rig = BridgeRig("setUp")
        rig.setUp()
        rng = random.Random(200 + seed)
        try:
          left = 900
          while left > 0:
            length = min(left, rng.choice([5, 20, 41, 60, 100]))
            left -= length
            if rng.random() < 0.08:
              rig.jump(rng.choice([3., 10., 700.]))
            if rng.random() < 0.1:
              rig.wall_offset += rng.choice([-700., -3., 3., 700.])
            rig.bridge_gps_live = rng.random() < 0.9
            rig.run(length, rng.choice(VALUES) if rng.random() < 0.85 else None, writer_every=rng.choice([20, 20, 30]),
                    bridge_every=rng.choice([20, 20, 20, 35, None]), selection=rng.choice(SELECTIONS) if rng.random() < 0.3 else None,
                    engaged=rng.random() < 0.85, forced=rng.random() < 0.03, gps_live=rng.random() < 0.9)
          rig.oracle.check(self, f"bridge seed {seed}")
        finally:
          rig.doCleanups()


if __name__ == "__main__":
  unittest.main()
