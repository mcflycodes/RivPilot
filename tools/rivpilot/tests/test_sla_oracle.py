"""Independent acceptance oracle for the sla-fresh / sla-follows / sla-manual contract.

Drives the real resolver, Speed Limit Assist and planner (and, in the bridge rig, the real map bridge
over real files) with scripted and randomized input sequences, and judges the planner's cruise target
against a model built only from those inputs and the published message envelopes: it reads nothing
from FreshLimit or SolutionWatch. Properties, checked together on every frame:

  P0 derivation   the target is 0 (forced), the selection, or 1.15 x a limit value the sequence fed
  P1 forced       a forced slowdown (v_cruise 0) gives 0 on that frame
  P2 manual/off   a set-speed change gives the selection on that frame; disengaged frames give it too
  P3 application  a raising value has a qualifying frame at most GRACE ago and within the current
    and hold      engagement: a frame on which the same (source, value) had been current on every frame
                  of the last HOLD seconds (either direction, after any loss, after a re-engagement). The
                  grace is fixed and does not chain through one-frame recoveries (they make no qualifying
                  frame), and nothing applied before a disengagement survives it
  P5 budget       the originating solution behind a raised map value is at most BUDGET old: the
                  native write the bridge read (bridge rig) or the dated time the message's expiry stands
                  for (planner rig), never the receipt, so a delivery delay cannot renew it
  P6 car          a car-sourced limit never puts the target above the selection
  P7 liveness     a value current on every frame of the last HOLD seconds, with longitudinal control on
                  for SLA's guard, no re-arm block and no forced slowdown, is in the target by then
  P8 ceiling      the numeric ceiling, as one more assertion: at most max(selection, 1.15 x a value
                  current within the last GRACE)
  P10 loss        after grace, min(selection, last authorized target) persists; manual/off clears it.
                  Car evidence can only tighten it; qualified map evidence replaces it.
  P9 envelope     (bridge rig) the bridge's message carries the payload the model says it read (the
                  latest write before the read began: a rename landing during the publish is not it),
                  marks it valid exactly when the model says the write is numerically a limit and the
                  solution is live (written after the bridge's previous observation, within the bridge
                  window on both clocks, the bridge's GPS live), and when valid carries exactly the
                  expiry the model computes (dated time + window), 0 otherwise

"Current" is the oracle's own reading of the inputs: the latest limit message of the selected source,
legit, received within the message window, (map) with the planner's monotonic clock at or before the
message's solution expiry and the planner's GPS live. The mixed rig selects the way the resolver does
under map priority: the map while its latest payload holds a limit, else the car. The scripted rows are
Review reproductions (independent review findings: unobserved_generation, off_then_loss,
grace_chain, the two coincident manual changes, layered_age, delivery_delay, the two replacement races)
and the owner's behaviour rows.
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
from openpilot.selfdrive.car.cruise import V_CRUISE_UNSET
from openpilot.sunnypilot.mapd.live_map_data import solution_freshness
from openpilot.sunnypilot.mapd.live_map_data.osm_map_data import OsmMapData
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Policy

LimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source
MIXED = None  # the rig's "source" when the resolver chooses between the map and the car (map priority)

# the contract's numbers, written here on their own rather than imported from the modules under test
HOLD = 2.0  # s a (source, value) must be current without a break before it may appear in the target
GRACE = 2.0  # s a value may stay in the target after the last frame it qualified
MESSAGE_WINDOW = 1.5  # s a limit message counts after receipt (an availability condition)
GPS_WINDOW = 3.0  # s the planner's GPS message counts after receipt
BRIDGE_WINDOW = 2.5  # s a solution's dated age may be at the publish that carries it: its expiry is the dated time plus this
BRIDGE_PERIOD = 1.0  # s between bridge observations: the planner rig's messages stand for a generation dated one period back
BUDGET = BRIDGE_WINDOW + GRACE  # s end to end, from the native write to the last frame it can back a raised or held target
SLA_GUARD = 0.5  # s SLA waits after engagement before activating (upstream DISABLED_GUARD_PERIOD)
OFFSET = 1.15
VALUES = (25., 35., 45., 55., 65., 75., 85.)  # mph; 1.15 x none of these is one of SELECTIONS
SELECTIONS = (30., 45., 68., 80., 90.)  # mph, all below V_CRUISE_MAX so a change is one the car reports
LIMIT_CEILING_MPH = V_CRUISE_UNSET * CV.KPH_TO_MS / MPH  # the bridge publishes a value as a limit only below this
WALL0 = EPOCH_MS / 1000.
EPS = 0.05  # mph


class Oracle:
  """The model and the checks, fed inputs and targets by a rig."""

  def __init__(self, source):
    self.source = source  # LimitSource.map, LimitSource.car, or MIXED
    self.messages = []  # SimpleNamespace(recv, source, value mph, legit, origin, expiry): limit messages the planner received
    self.frames = []  # per frame: SimpleNamespace(now, selection, engaged, forced, gps, target, current=(source, value) or None)
    self.envelopes = []  # bridge rig: SimpleNamespace(publish, valid, legit, payload[_valid], expected_payload[_valid], expiry, expected_expiry)

  def message(self, recv, source, value_mph, legit, origin=None, expiry=None):
    self.messages.append(SimpleNamespace(recv=recv, source=source, value=value_mph, legit=bool(legit), origin=origin, expiry=expiry))

  def latest(self, source):
    for m in reversed(self.messages):
      if m.source == source:
        return m
    return None

  def usable(self, source, now, gps_live):
    m = self.latest(source)
    if m is None or not m.legit or not 0. <= now - m.recv <= MESSAGE_WINDOW or not 0. < m.value < LIMIT_CEILING_MPH:
      return False
    return source != LimitSource.map or (gps_live and m.expiry is not None and now <= m.expiry + 1e-9 <= now + 3.0 + 1e-9)

  def selected(self, now, gps_live):
    """Choose from usable envelopes, never stale payload bytes."""
    if self.source != MIXED:
      return self.source if self.usable(self.source, now, gps_live) else None
    return next((src for src in (LimitSource.map, LimitSource.car) if self.usable(src, now, gps_live)), None)

  def current(self, now, gps_live):
    source = self.selected(now, gps_live)
    return (source, self.latest(source).value) if source is not None else None

  def frame(self, now, selection, engaged, forced, gps_live, target_mph, action=False):
    self.frames.append(SimpleNamespace(now=now, selection=selection, engaged=engaged, forced=forced, gps=gps_live,
                                       target=target_mph, action=action, current=self.current(now, gps_live)))

  @staticmethod
  def applied(frame):
    """The limit value the target reflects on a frame, None for the selection or a forced zero."""
    if frame.forced or abs(frame.target - frame.selection) < EPS:
      return None
    return frame.target / OFFSET

  @staticmethod
  def same(a, b):
    return a is not None and b is not None and a[0] == b[0] and abs(a[1] - b[1]) < EPS

  def qualifies(self, i, cur):
    """Frame i ends a run of (source, value) `cur` current on every frame of the last HOLD seconds."""
    end = self.frames[i].now
    j = i
    while j >= 0 and self.same(self.frames[j].current, cur):
      if end - self.frames[j].now >= HOLD:
        return True
      j -= 1
    return False

  def check(self, test, label=""):
    frames = self.frames
    blocked = False
    blocked_value = None
    action_time = None
    last_value = None
    evidence = None
    retained = None
    engaged_at = frames[0].now if frames else 0.
    for i, f in enumerate(frames):
      where = f"{label} frame {i} target={f.target} selection={f.selection}"
      if i and f.engaged and not frames[i - 1].engaged:
        engaged_at = f.now
      start = i
      while start > 0 and self.same(frames[start - 1].current, f.current):
        start -= 1
      qualifies = f.current is not None and f.now - frames[start].now >= HOLD
      if f.current is not None:
        last_value = f.current[1]
      manual = (i > 0 and abs(f.selection - frames[i - 1].selection) > 1e-4) or getattr(f, "action", False)
      if not f.engaged:
        blocked = False
        evidence = retained = None
      elif manual:
        blocked, blocked_value, action_time = True, last_value, f.now
        retained = None
      elif blocked and qualifies and frames[start].now > action_time and f.current[1] != blocked_value:
        blocked = False
      if qualifies and f.engaged:
        evidence = (f.now, f.current)
      if f.forced:
        test.assertEqual(f.target, 0., f"P1 forced: {where}")
        continue
      if not f.engaged or blocked:
        test.assertAlmostEqual(f.target, f.selection, delta=EPS, msg=f"P2 persistent manual/off: {where}")
        continue
      # A qualified limit can be authorized after the engagement guard while its grace is live.
      if evidence is not None and f.now - evidence[0] <= GRACE + 1e-9 and f.now - engaged_at >= SLA_GUARD + 2 * DT_MDL:
        offered = min(85., evidence[1][1] * OFFSET)
        retained = offered if evidence[1][0] == LimitSource.map else min(f.selection, offered, retained if retained is not None else f.selection)
      expired = evidence is not None and f.now - evidence[0] > GRACE + 1e-9
      if expired and retained is not None:
        test.assertAlmostEqual(f.target, min(f.selection, retained), delta=EPS, msg=f"P10 loss cap: {where}")
      elif qualifies and f.now - engaged_at >= SLA_GUARD + 2 * DT_MDL and retained is not None:
        test.assertAlmostEqual(f.target, retained, delta=EPS, msg=f"P7 qualified: {where}")
      test.assertLessEqual(f.target, max(85., f.selection) + EPS, f"P8 car/model ceiling: {where}")
      if f.target > f.selection + EPS:
        test.assertTrue(evidence is not None and evidence[1][0] == LimitSource.map and f.now - evidence[0] <= GRACE + 1e-9,
                        f"P3 raise without qualifying map evidence: {where}")
        young = [m for m in self.messages if m.source == LimitSource.map and m.recv <= f.now and m.legit
                 and m.origin is not None and f.now - m.origin <= BUDGET + 1e-9]
        test.assertTrue(young, f"P5 raise without recent native generation: {where}")
    # P9 envelope soundness
    for e in self.envelopes:
      at = f"{label}: the bridge's message at t={e.publish - frames[0].now:.2f}"
      if e.expected_payload is not None:
        test.assertAlmostEqual(e.payload, e.expected_payload, delta=EPS, msg=f"P9 {at} carries a payload the model says it did not read")
        test.assertEqual(e.payload_valid, e.expected_payload_valid, f"P9 {at} marks the payload valid against its value")
      test.assertTrue(e.legit or not e.valid, f"P9 {at} is valid though the model says the solution is not live")
      test.assertEqual(e.expiry, e.expected_expiry if e.valid else 0, f"P9 {at} carries an expiry other than the model's")


class PlannerRig(FreshnessCase):
  """The real resolver, SLA and planner (test_sla's FreshnessCase) fed synthesized limit messages, map
  or car sourced, by the test; nothing arrives unless the test publishes it. A map message stands for a
  1 Hz bridge's: its expiry is BRIDGE_WINDOW after a dated time one bridge period before its publish, and
  it may be delivered later than it was published."""

  source = LimitSource.map

  def setUp(self):
    super().setUp()
    if self.source == LimitSource.car:
      self.sla.params.put("SpeedLimitPolicy", int(Policy.car_state_only))
      self.planner.resolver.policy = int(Policy.car_state_only)
    elif self.source == MIXED:
      self.sla.params.put("SpeedLimitPolicy", int(Policy.map_data_priority))
      self.planner.resolver.policy = int(Policy.map_data_priority)
    self.sm["liveMapDataSP"] = SimpleNamespace(speedLimit=0., speedLimitValid=False, speedLimitAhead=0., speedLimitAheadValid=False,
                                               speedLimitAheadDistance=0., solutionExpiryMonoTime=0)
    for service in ("liveMapDataSP", "carStateSP"):
      self.sm.alive[service] = self.sm.valid[service] = False
    self.oracle = Oracle(self.source)
    self.selection = 68.
    self.gps_live = True
    self.pending = []  # (deliver at, callable): messages published, not yet received

  def publish(self, value_mph, valid=True, delay=0., source=None):
    """A limit message the planner receives now, published `delay` ago (a map message's expiry counts from its
    publish); the rig's source unless given, the map for the mixed rig."""
    if source is None:
      source = LimitSource.map if self.source == MIXED else self.source
    if source == LimitSource.map:
      published = self.now - delay
      expiry = published - BRIDGE_PERIOD + BRIDGE_WINDOW
      self.sm["liveMapDataSP"].speedLimit = value_mph * MPH
      self.sm["liveMapDataSP"].speedLimitValid = value_mph > 0
      self.sm["liveMapDataSP"].solutionExpiryMonoTime = int(round(expiry * 1e9))
      service, origin = "liveMapDataSP", published - BRIDGE_PERIOD
    else:
      self.sm["carStateSP"].speedLimit = value_mph * MPH
      service, origin, expiry = "carStateSP", None, None
    self.sm.alive[service] = True
    self.sm.valid[service] = valid
    self.sm.recv_time[service] = self.now
    self.oracle.message(self.now, source, value_mph, valid and value_mph > 0, origin, expiry)

  def step(self, selection=None, engaged=True, forced=False, gps_live=None, v_ego_mph=50, action=False):
    """One planner frame with these inputs; the clock has already ticked."""
    due = [d for d in self.pending if d[0] <= self.now + 1e-9]
    self.pending = [d for d in self.pending if d[0] > self.now + 1e-9]
    for _at, deliver in due:
      deliver()
    if selection is not None:
      self.selection = selection
    if gps_live is not None:
      self.gps_live = gps_live
    from .test_sla import speed_limit_assist
    self.sm["carState"].buttonEvents = [SimpleNamespace(type=speed_limit_assist.ButtonType.decelCruise, pressed=True)] if action else []
    self.sm["carState"].vCruiseCluster = self.selection * MPH * CV.MS_TO_KPH
    self.sm["carControl"].enabled = engaged
    if self.gps_live:
      self.sm["gpsLocation"].unixTimestampMillis = EPOCH_MS + (self.now - self.t0) * 1000.
      self.sm.recv_time["gpsLocation"] = self.now
    self.sm.alive["gpsLocation"] = self.sm.valid["gpsLocation"] = self.gps_live
    v_target, _a = self.planner.update_targets(self.sm, v_ego_mph * MPH, 0., 0. if forced else self.selection * MPH)
    target = round(v_target / MPH, 2)
    self.oracle.frame(self.now, self.selection, engaged, forced, self.gps_live and 0. <= self.now - self.sm.recv_time["gpsLocation"] <= GPS_WINDOW,
                      target, action)
    return target

  def run(self, frames, value_mph, valid=True, every=20, selection=None, engaged=True, forced=False, gps_live=None, delay=0., source=None, action=False):
    """frames frames with the message republished every `every` frames (the first frame included)."""
    targets = []
    for k in range(frames):
      self.tick()
      if k % every == 0:
        self.publish(value_mph, valid, delay, source)
      targets.append(self.step(selection, engaged, forced, gps_live, action=action))
      selection = None
      action = False
    return targets


class BridgeRig(PlannerRig):
  """PlannerRig behind the real map bridge (OsmMapData.publish over real files): native mapd is a
  writer the test drives, the bridge publishes when the test says, the planner receives what it
  publishes, now or after a delivery delay."""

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
    self.writes = []  # (monotonic time, wall time, value mph, observations begun before it)
    self.observations = []  # monotonic times the bridge read the file

  def wall(self):
    return WALL0 + (self.now - 2048.) + self.wall_offset

  def write(self, value_mph):
    """A native mapd write now: the param replaced by a new file dated on the wall clock."""
    self.bridge.mem_params.put("MapSpeedLimit", value_mph * MPH)
    os.utime(self.bridge.mem_params.get_param_path("MapSpeedLimit"), (self.wall(), self.wall()))
    self.writes.append((self.now, self.wall(), value_mph, len(self.observations)))

  def bridge_publish(self, delay=0.):
    """The bridge's tick now: it reads the file and publishes; the planner receives the message now or
    `delay` later. The model dates the write the bridge read, judges the envelope and the expiry."""
    if self.bridge_gps_live:
      self.bridge.sm.recv_time["gpsLocationSP"] = self.now
    self.bridge.sm.alive["gpsLocationSP"] = self.bridge.sm.valid["gpsLocationSP"] = self.bridge_gps_live
    cutoff = len(self.writes)  # a write landing while the bridge publishes is not the one it read
    self.observations.append(self.now)
    self.bridge.publish()
    message = self.published[-1][1]
    payload = message.liveMapDataSP
    # the model: the latest write before the read began; it happened after the last observation begun before it
    # (a write landing during a publish is after that publish's read), so it is at most that old; live if that
    # bound and the file's wall-clock age are both within the bridge window and the bridge's GPS is live. A
    # write no earlier observation preceded is undated.
    read = self.writes[:cutoff]
    legit, origin, expiry, value = False, None, 0, 0.
    expected_payload = expected_payload_valid = None
    if read:
      written, written_wall, value, begun = read[-1]
      origin = written
      dated = self.observations[begun - 1] if begun else None
      live = (dated is not None and 0. <= self.now - dated <= BRIDGE_WINDOW
              and 0. <= self.wall() - written_wall <= BRIDGE_WINDOW and self.bridge_gps_live)
      expected_payload, expected_payload_valid = value, 0. < value < LIMIT_CEILING_MPH
      legit = live and expected_payload_valid
      expiry = int(round((dated + BRIDGE_WINDOW) * 1e9)) if live else 0
    self.oracle.envelopes.append(SimpleNamespace(publish=self.now, valid=message.valid, legit=legit, payload=payload.speedLimit / MPH,
                                                 expected_payload=expected_payload, payload_valid=payload.speedLimitValid,
                                                 expected_payload_valid=expected_payload_valid, expiry=payload.solutionExpiryMonoTime,
                                                 expected_expiry=expiry))
    def deliver():
      self.sm["liveMapDataSP"] = message.as_reader().liveMapDataSP
      self.sm.valid["liveMapDataSP"] = message.valid
      self.sm.alive["liveMapDataSP"] = True
      self.sm.recv_time["liveMapDataSP"] = self.now
      self.oracle.message(self.now, LimitSource.map, value, legit, origin, expiry / 1e9 if expiry else None)
    if delay:
      self.pending.append((self.now + delay, deliver))
    else:
      deliver()
    return message

  def run(self, frames, value_mph=None, writer_every=20, bridge_every=20, selection=None, engaged=True, forced=False, gps_live=None, delay=0.):
    """frames frames; native writes value_mph every writer_every frames (None: stalled), the bridge
    publishes every bridge_every frames (None: paused), each message delivered `delay` later."""
    targets = []
    for k in range(frames):
      self.tick()
      if value_mph is not None and writer_every and k % writer_every == 0:
        self.write(value_mph)
      if bridge_every and k % bridge_every == 1 % bridge_every:
        self.bridge_publish(delay)
      targets.append(self.step(selection, engaged, forced, gps_live))
      selection = None
    return targets


class TestScriptedRows(unittest.TestCase):
  """Review reproductions and the owner's behaviour rows, judged by the oracle."""

  def planner(self, source=LimitSource.map):
    rig = {LimitSource.map: PlannerRig, LimitSource.car: CarPlannerRig, MIXED: MixedRig}[source]("setUp")
    rig.setUp()
    self.addCleanup(rig.doCleanups)
    return rig

  def bridge(self):
    rig = BridgeRig("setUp")
    rig.setUp()
    self.addCleanup(rig.doCleanups)
    return rig

  def test_manual_guard_pending_and_oracle_persistence(self):
    for warm in (False, True):
      r = self.planner()
      if warm:
        r.run(100, 55)
      else:
        r.run(100, 75, engaged=False)
      r.run(5 if not warm else 20, 75)
      r.run(1, 75, selection=30.)
      self.assertEqual(r.run(100, 75), [30.] * 100)
      r.oracle.check(self, "manual pending/guard")
      # The oracle must reject a raise on ANY later blocked frame, not just the action.
      r.oracle.frames[-1].target = 85.
      with self.assertRaises(AssertionError):
        r.oracle.check(self, "deliberate override defeat")

  def test_stale_map_envelope_cannot_shadow_car(self):
    for expired in (False, True):
      r = self.planner(MIXED)
      r.run(100, 75, selection=80.)
      if expired:
        r.jump(600.)
      else:
        r.publish(75, valid=False)
      targets = r.run(100, 35, source=LimitSource.car)
      self.assertEqual(targets[-1], 40.25)
      r.oracle.check(self, "expired/invalid map and live car")

  def test_joint_random_manual_buttons_loss_sources_and_ceiling(self):
    for seed in range(6):
      r = self.planner(MIXED)
      rng = random.Random(1400 + seed)
      for _ in range(40):
        r.run(rng.choice((1, 10, 41, 100)), rng.choice(VALUES + (float("nan"), float("inf"))),
              every=rng.choice((1, 20, 60)), valid=rng.random() > .15,
              selection=rng.choice((20., 30., 60., 85.)) if rng.random() < .15 else None,
              action=rng.random() < .15, engaged=rng.random() > .1, forced=rng.random() < .1,
              source=rng.choice((LimitSource.map, LimitSource.car)))
      r.oracle.check(self, f"joint seed {seed}")

  def test_random_runtime_settings_warning_and_loss_bounds(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode
    rng = random.Random(2207)
    r = self.planner()
    for _ in range(25):
      r.run(1, 0., engaged=False)
      selection = rng.choice((20., 60., 85.))
      limit = rng.choice((25., 45., 75., 85.))
      raw_offset = rng.choice((0, 15, 200, "bad"))
      offset = min(30, raw_offset) if isinstance(raw_offset, int) else 0
      assist = rng.choice((False, True))
      r.sla.params.put("SpeedLimitMode", int(Mode.assist if assist else Mode.warning))
      r.sla.params.put("SpeedLimitValueOffset", raw_offset)
      r.sla.frame = r.planner.resolver.frame = 0
      # Set selection while disengaged: the next engagement starts without a manual action.
      r.run(1, limit, selection=selection, engaged=False)
      expected = min(85., limit * (1. + offset / 100.)) if assist else selection
      self.assertAlmostEqual(r.run(100, limit)[-1], expected, delta=EPS)
      self.assertEqual(r.run(1, limit, forced=True), [0.])
      cap = min(selection, expected)
      self.assertAlmostEqual(r.run(100, limit, valid=False)[-1], cap, delta=EPS)
      manual = 30. if selection != 30. else 31.
      self.assertEqual(r.run(1, limit, valid=False, selection=manual), [manual])
      self.assertEqual(r.run(100, limit), [manual] * 100)

  def test_loss_owner_rows(self):
    for selection in (30., 60.):
      r = self.planner()
      self.assertEqual(r.run(100, 45, selection=selection)[-1], 51.75)
      cap = min(selection, 51.75)
      for frame, target in enumerate(r.run(2400, 45, valid=False)[40:]):
        self.assertEqual(target, cap, f"loss frame {frame}")
      self.assertEqual(r.run(1, 45, valid=False, forced=True), [0.])
      self.assertEqual(r.run(1, 45, valid=False), [cap])
      for limit in (75., 25.):
        targets = r.run(41, limit, every=1)
        self.assertEqual(targets[:40], [cap] * 40)
        self.assertAlmostEqual(targets[-1], min(85., limit * OFFSET), delta=EPS)
        cap = round(min(selection, 85., limit * OFFSET), 2)
        self.assertEqual(r.run(100, limit, valid=False)[-1], cap)
      r.oracle.check(self, f"loss owner selection {selection}")

  def test_loss_manual_and_disengagement(self):
    for new_selection in (59., 61.):
      r = self.planner()
      r.run(100, 45, selection=60.)
      r.run(100, 45, valid=False)
      self.assertEqual(r.run(1, 45, valid=False, selection=new_selection), [new_selection])
      self.assertEqual(r.run(100, 45), [new_selection] * 100)
      self.assertEqual(r.run(100, 55)[-1], 63.25)
      r.run(100, 55, valid=False)
      self.assertEqual(r.run(1, 55, valid=False, engaged=False), [new_selection])
      self.assertEqual(r.run(100, 55, valid=False), [new_selection] * 100)
      r.oracle.check(self, "loss manual/off")

  def test_loss_car_can_only_tighten(self):
    r = self.planner(MIXED)
    r.run(100, 45, selection=60.)
    r.run(100, 45, valid=False)
    r.publish(0, source=LimitSource.map)
    self.assertEqual(r.run(100, 75, source=LimitSource.car), [51.75] * 100)
    self.assertEqual(r.run(100, 25, source=LimitSource.car)[-1], 28.75)
    self.assertEqual(r.run(100, 75, source=LimitSource.car), [28.75] * 100)
    self.assertEqual(r.run(100, 75, source=LimitSource.car, valid=False), [28.75] * 100)
    self.assertEqual(r.run(100, 75, source=LimitSource.map)[-1], 85.0)
    r.oracle.check(self, "loss car tightening")

  def test_loss_random_ceiling_property(self):
    """Input-only bound: settled fresh target <= max(set, limit*offset); loss <= min(set, last).
    During a new candidate's hold the unchanged grace can retain the previous target.
    """
    for seed in range(4):
      rng = random.Random(900 + seed)
      r = self.planner()
      selection = rng.choice((30., 60., 90.))
      previous = None
      for _ in range(8):
        limit = rng.choice(VALUES)
        fresh = r.run(100, limit, selection=selection if previous is None else None)
        last = min(85., limit * OFFSET)
        self.assertLessEqual(max(fresh[41:]), max(selection, last) + EPS)
        lost = r.run(rng.randint(100, 500), limit, valid=False)
        self.assertLessEqual(max(lost[40:]), min(selection, last) + EPS)
        # Isolated fresh frames and then frozen delivery cannot renew the loss hold.
        for _ in range(3):
          r.run(1, limit)
          flicker = r.run(45, limit, valid=False)
          self.assertLessEqual(max(flicker), min(selection, last) + EPS)
        previous = limit
      r.oracle.check(self, f"loss property seed {seed}")

  def test_off_then_loss(self):
    """B2: disengaged for a second on live data, then the data invalid on the first re-engaged frame."""
    r = self.planner()
    self.assertAlmostEqual(r.run(100, 75)[-1], 85.0, delta=EPS)
    r.run(20, 75, engaged=False)
    bad = r.run(60, 75, valid=False)
    self.assertEqual(max(bad), 68., "a limit applied before the disengagement was used after it")
    r.oracle.check(self, "off_then_loss")

  def test_grace_chain(self):
    """B3: 1.5 s lost, one frame back, thirty times: the grace is one fixed deadline."""
    r = self.planner()
    self.assertAlmostEqual(r.run(100, 75)[-1], 85.0, delta=EPS)
    targets = []
    for _cycle in range(30):
      targets += r.run(30, 75, valid=False, every=1)
      targets += r.run(1, 75, every=1)
    self.assertEqual(max(targets[40:]), 68., "one-frame recoveries chained the grace")
    self.assertEqual(min(targets[:40]), 85.0)
    targets = r.run(45, 75, every=1)  # the last cycle's one valid frame began this hold
    self.assertEqual(targets[:39], [68.] * 39)
    self.assertAlmostEqual(targets[39], 85.0, delta=EPS, msg="a full hold did not re-apply the limit")
    r.oracle.check(self, "grace_chain")

  def test_manual_change_on_the_release_frame_beats_a_rearm(self):
    """Review manual_probe, first case: inactive after the driver chose 30; a 55 completes its hold on
    the frame the driver changes 30 -> 31."""
    r = self.planner()
    self.assertAlmostEqual(r.run(100, 75)[-1], 85.0, delta=EPS)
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
    self.assertAlmostEqual(r.run(100, 75)[-1], 85.0, delta=EPS)
    low = r.run(41, 25, every=1)
    self.assertEqual(low[:40], [85.0] * 40)
    self.assertAlmostEqual(low[40], 28.75, delta=EPS)
    high = r.run(41, 85, every=1)
    self.assertEqual(high[:40], [28.75] * 40)
    self.assertAlmostEqual(high[40], 85.0, delta=EPS)
    self.assertAlmostEqual(r.run(1, 85, valid=False)[-1], 85.0, delta=EPS)
    self.assertEqual(r.run(1, 85, valid=False, forced=True)[-1], 0.)
    self.assertEqual(r.run(1, 85, valid=False, selection=31.)[-1], 31.)
    r.oracle.check(self, "directions")

  def test_car_source_only_lowers(self):
    r = self.planner(LimitSource.car)
    self.assertEqual(max(r.run(100, 75, selection=30.)), 30.)
    self.assertEqual(r.run(40, 25)[-1], 30.)
    self.assertAlmostEqual(r.run(1, 25)[-1], 28.75, delta=EPS)
    self.assertAlmostEqual(r.run(100, 25, valid=False)[-1], 28.75, delta=EPS)
    r.oracle.check(self, "car")

  def test_unobserved_generation(self):
    """B1: a native write just after the bridge's last observation, then writer and bridge pause for
    ten minutes while the planner keeps running (here: a 600 s step of the clock between frames);
    the bridge resumes on a generation it never watched for."""
    r = self.bridge()
    self.assertAlmostEqual(r.run(100, 85)[-1], 85.0, delta=EPS)
    self.assertEqual(r.run(1, 85, selection=30.)[-1], 30.)
    r.run(20, 85, engaged=False)
    r.write(85)
    r.jump(600.)
    resumed = r.run(65, None, bridge_every=20)
    self.assertEqual(max(resumed), 30., "a 600 s old generation raised the target")
    self.assertEqual(r.run(1, None, forced=True)[-1], 0.)
    self.assertAlmostEqual(r.run(100, 85)[-1], 85.0, delta=EPS)
    r.oracle.check(self, "unobserved_generation")

  def test_layered_age(self):
    """Review layered_age: native writes stop, the bridge publishes its last valid sample a frame inside
    its window and stops, the planner's GPS stays healthy: the target falls within the budget, and reaches
    its edge: the write is dated one frame back and the bridge picked it up at once."""
    r = self.bridge()
    self.assertAlmostEqual(r.run(100, 85, selection=30.)[-1], 85.0, delta=EPS)
    r.run(1, None, bridge_every=None)
    r.bridge_publish()  # the observation before the last write
    r.tick()
    r.write(85)
    r.step()
    written = r.now
    for k in range(2, 49):
      r.tick()
      if k in (2, 20, 40):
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

  def test_delivery_delay(self):
    """Review delivery_delay (review finding): the bridge's last valid publish, a frame inside its window, reaches
    the planner 0.1 to 1 s late: the expiry travels with it, so the raise ends no later than the budget."""
    for delay in (0.1, 0.2, 0.5, 1.):
      with self.subTest(delay=delay):
        r = self.bridge()
        self.assertAlmostEqual(r.run(100, 85, selection=30.)[-1], 85.0, delta=EPS)
        r.run(1, None, bridge_every=None)
        r.bridge_publish()  # the observation before the last write
        r.tick()
        r.write(85)
        r.step()
        written = r.now
        for k in range(2, 49):
          r.tick()
          if k in (2, 20, 40):
            r.bridge_publish()
          r.step()
        r.tick()
        r.bridge_publish(delay)  # the last publish, a frame inside the window, delivered late
        r.step()
        self.assertTrue(r.published[-1][1].valid)
        targets = [(r.now - written, r.run(1, None, bridge_every=None)[-1]) for _ in range(120)]
        raised = [age for age, t in targets if t > 30.]
        self.assertGreaterEqual(raised[-1], BUDGET - 4 * DT_MDL, "the case did not reach the edge of the budget")
        self.assertLessEqual(raised[-1], BUDGET, "a late delivery extended the raise past the budget")
        r.oracle.check(self, f"delivery_delay {delay}")

  def test_a_replacement_after_the_read_cannot_certify_the_old_payload(self):
    """Review race (review finding): native mapd's rename lands right after the bridge has read the file and before
    anything that looks at the pathname again. The payload is the old file's bytes; so must the
    generation be: an 8 s old payload goes out invalid with no expiry, the new value follows next tick."""
    r = self.bridge()
    self.assertAlmostEqual(r.run(100, 85, selection=30.)[-1], 85.0, delta=EPS)
    self.assertEqual(r.run(160, None)[-1], 30.)  # stalled 8 s: expired, past the grace
    real_read = solution_freshness.read_solution
    def rename_after_read(params):
      result = real_read(params)
      r.write(25)  # the real rename, after the read returned
      return result
    with mock.patch.object(solution_freshness, "read_solution", side_effect=rename_after_read):
      r.tick()
      message = r.bridge_publish()
      r.step()
    self.assertAlmostEqual(message.liveMapDataSP.speedLimit / MPH, 85., delta=EPS, msg="the payload is the file that was read")
    self.assertFalse(message.valid, "an 8 s old payload certified by the new file's identity")
    self.assertEqual(message.liveMapDataSP.solutionExpiryMonoTime, 0)
    self.assertEqual(max(r.run(30, None)), 30.)
    self.assertAlmostEqual(r.run(60, 25)[-1], 28.75, delta=EPS, msg="the 25 written during the publish follows after its hold")
    # the same rename landing while the solution is still fresh: the old payload goes out with its own expiry
    r.write(85)
    with mock.patch.object(solution_freshness, "read_solution", side_effect=rename_after_read):
      r.tick()
      message = r.bridge_publish()
      r.step()
    self.assertAlmostEqual(message.liveMapDataSP.speedLimit / MPH, 85., delta=EPS)
    r.oracle.check(self, "race_after_read")

  def test_a_replacement_between_open_and_read_keeps_the_opened_file(self):
    """The rename lands after the bridge opened the file and before it read or inspected it: value and
    identity both come from the opened file, so the stale old payload is invalid and the new file's
    freshness cannot be borrowed."""
    r = self.bridge()
    self.assertAlmostEqual(r.run(100, 85, selection=30.)[-1], 85.0, delta=EPS)
    self.assertEqual(r.run(160, None)[-1], 30.)
    real_open = os.open
    path = r.bridge.mem_params.get_param_path("MapSpeedLimit")
    def rename_after_open(name, flags, *args, **kwargs):
      fd = real_open(name, flags, *args, **kwargs)
      if name == path:
        r.write(25)
      return fd
    with mock.patch.object(solution_freshness.os, "open", side_effect=rename_after_open):
      r.tick()
      message = r.bridge_publish()
      r.step()
    self.assertAlmostEqual(message.liveMapDataSP.speedLimit / MPH, 85., delta=EPS, msg="the payload is the file that was opened")
    self.assertFalse(message.valid)
    self.assertEqual(message.liveMapDataSP.solutionExpiryMonoTime, 0)
    self.assertAlmostEqual(r.run(60, 25)[-1], 28.75, delta=EPS)
    r.oracle.check(self, "race_after_open")

  def test_mixed_sources_under_map_priority(self):
    """The resolver prefers the map while it has a limit and falls back to the car: the car limit lowers
    only, each (source, value) takes its own hold, and a map limit coming back takes its own."""
    r = self.planner(MIXED)
    self.assertAlmostEqual(r.run(100, 75)[-1], 85.0, delta=EPS)
    r.publish(55, source=LimitSource.car)
    self.assertAlmostEqual(r.run(60, 75)[-1], 85.0, delta=EPS, msg="the car's 55 took priority over the map's 75")
    r.publish(0, source=LimitSource.map)  # the map loses its limit: the car's 55 is selected
    targets = r.run(100, 55, every=1, source=LimitSource.car)
    self.assertEqual(targets[:40], [85.0] * 40)
    self.assertAlmostEqual(targets[-1], 63.25, delta=EPS, msg="the car's 55 did not lower the target after its hold")
    self.assertEqual(max(r.run(100, 55, every=1, source=LimitSource.car, selection=45.)), 45., "a car-sourced limit raised the target")
    r.run(1, 75, source=LimitSource.map)
    targets = r.run(45, 75, every=1, source=LimitSource.map, selection=68.)
    self.assertEqual(targets[-1], 68., "a map candidate present before the manual change must stay blocked")
    r.oracle.check(self, "mixed")

  def test_the_same_limit_from_another_source_takes_its_own_hold(self):
    """Review equal-source blocker: a car 75 that may only cap, then a map 75 numerically equal to it. The map's
    (source, value) is a new candidate: the raise to 85.0 comes after its own 2 s hold, not at once."""
    r = self.planner(MIXED)
    car = r.run(100, 75, selection=30., source=LimitSource.car)
    self.assertEqual(max(car), 30., "a car-sourced 75 raised a 30 selection")
    targets = r.run(45, 75, every=1, source=LimitSource.map)
    self.assertEqual(targets[:40], [30.] * 40, "the map's 75 inherited the car's hold")
    self.assertAlmostEqual(targets[40], 85.0, delta=EPS, msg="the map's 75 did not apply after its own hold")
    self.assertAlmostEqual(targets[-1], 85.0, delta=EPS)
    r.oracle.check(self, "car 75 then map 75")

  def test_a_map_limit_lost_to_an_equal_car_limit_keeps_its_grace_then_the_car_only_lowers(self):
    """The reverse: a held map 75 raising a 30 selection, then the map loses its limit while the car
    reports the same 75. The map's 75 stays through its fixed 2 s grace; the car's 75, after its own
    hold, may only lower, so the selection stands. With a selection of 90 the car's 75 caps at 85.0."""
    for selection, after in ((30., 30.), (90., 85.0)):
      with self.subTest(selection=selection):
        r = self.planner(MIXED)
        self.assertAlmostEqual(r.run(100, 75, selection=selection)[-1], 85.0, delta=EPS)
        r.publish(75, source=LimitSource.car)
        self.assertAlmostEqual(r.run(60, 75)[-1], 85.0, delta=EPS)
        r.publish(0, source=LimitSource.map)  # the map loses its limit: the car's equal 75 is selected
        targets = r.run(100, 75, every=1, source=LimitSource.car)
        self.assertEqual(targets[:40], [85.0] * 40, "the map's 75 did not keep its grace when the car's 75 took over")
        self.assertAlmostEqual(targets[-1], after, delta=EPS, msg="the car's 75 did not end lowering-only")
        self.assertLessEqual(max(targets[40:]), max(after, 85.0) + EPS)
        r.oracle.check(self, f"map 75 then car 75 at {selection:.0f}")

  def test_wall_rewind(self):
    """A backward wall-clock step onto the old file's modification time revives nothing."""
    r = self.bridge()
    self.assertAlmostEqual(r.run(100, 85)[-1], 85.0, delta=EPS)
    self.assertEqual(r.run(1, 85, selection=30.)[-1], 30.)
    r.run(20, None, engaged=False)
    r.jump(600.)
    r.wall_offset = -600.
    self.assertEqual(max(r.run(100, None)), 30.)
    r.oracle.check(self, "wall_rewind")


class CarPlannerRig(PlannerRig):
  source = LimitSource.car


class MixedRig(PlannerRig):
  source = MIXED


class TestRandomizedSequences(unittest.TestCase):
  """Seeded random sequences of segments: value, validity, cadence, engagement, selection, GPS, forced
  slowdowns, clock steps; and in the bridge rig writer pauses, bridge pauses, bridge GPS drops and wall
  steps. Every frame is judged by the oracle."""

  def segments(self, rng, frames):
    """(length, value, valid, every, engaged, selection, gps, forced, jump) per segment, summing to frames."""
    left, previous = frames, None
    while left > 0:
      length = min(left, rng.choice([1, 2, 5, 11, 20, 30, 41, 45, 60, 100]))
      left -= length
      value = rng.choice(VALUES + (0.,)) if rng.random() < 0.1 else rng.choice(VALUES)
      if previous is not None and rng.random() < 0.3:
        value = previous  # the same limit again: in the mixed rig, often from the other source
      previous = value
      yield {"length": length, "value": value, "valid": rng.random() < 0.8,
             "every": rng.choice([1, 20, 20, 25, 35]), "engaged": rng.random() < 0.85,
             "selection": rng.choice(SELECTIONS) if rng.random() < 0.3 else None, "gps": rng.random() < 0.9, "forced": rng.random() < 0.03,
             "jump": rng.choice([0., 0., 0., 0., 3., 10., 700.]) if rng.random() < 0.08 else 0.,
             "delay": rng.choice([0., 0., 0., 0.05, 0.1, 0.5, 1.6]), "source": rng.choice([LimitSource.map, LimitSource.car])}

  def drive(self, rig, rng, frames):
    for seg in self.segments(rng, frames):
      if seg["jump"]:
        rig.jump(seg["jump"])
      rig.run(seg["length"], seg["value"], valid=seg["valid"], every=seg["every"], selection=seg["selection"],
              engaged=seg["engaged"], forced=seg["forced"], gps_live=seg["gps"], delay=seg["delay"],
              source=seg["source"] if rig.source == MIXED else None)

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

  def test_planner_mixed_sequences(self):
    for seed in range(8):
      with self.subTest(seed=seed):
        rig = MixedRig("setUp")
        rig.setUp()
        try:
          self.drive(rig, random.Random(300 + seed), 1500)
          rig.oracle.check(self, f"mixed seed {seed}")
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
                    engaged=rng.random() < 0.85, forced=rng.random() < 0.03, gps_live=rng.random() < 0.9,
                    delay=rng.choice([0., 0., 0., 0.05, 0.1, 0.5, 1.6]))
          rig.oracle.check(self, f"bridge seed {seed}")
        finally:
          rig.doCleanups()


if __name__ == "__main__":
  unittest.main()
