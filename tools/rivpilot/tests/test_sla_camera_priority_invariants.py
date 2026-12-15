"""Camera priority invariants I1 to I6 (camera_priority.py's docstring), checked on every frame of seeded random
schedules, and the reviews' reproductions as named regressions.

Two benches. `Bench` drives the arbiter alone with a model of Assist's two-second qualification, so thousands of
schedules run in seconds. `test_sla_camera_priority.make_rig` drives the real resolver, FreshLimit, the SLA state
machine and the planner for the invariants that are about the target and the loss notice.

The oracles are independent of the code under test. They are computed from the schedule's own history (a list of
frames), never from the arbiter's state, and every threshold in them is a literal from the written contract, not a
constant imported from production: a change to a production constant must fail here, not move the oracle with it.

A frame's camera is one of: 'F' fault (or a changed producer health), 'N' none, 'X' a rejected value, 'R' a reading,
'O' camera priority is off (another mode).
"""
import random
from collections import namedtuple

import pytest

from .test_sla import AssistState, LimitSource
from .test_sla_camera_priority import HOLDING, LOST, make_rig, map_limit
from .test_sla_sign_confirmed_raise import camera
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import camera_priority
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.camera_priority import CAMERA, MAP, CameraPriority
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode

# *** the contract, as literals ***
MPH = 0.44704  # m/s
KPH = 1. / 3.6  # m/s
DT = 0.05  # s, the planner's frame
HOLD_FRAMES = 40  # 2 s: a limit must be current this long before it is applied
GRACE_FRAMES = 40  # 2 s an applied limit is kept after its data stops
REARM_FRAMES = 41  # frames of none in a row that span an uninterrupted 2 s
MAX_MPH, MAX_KPH = 75., 130.  # the highest reading believed, by the reading's own unit
MIN_READING = 12. * MPH  # the lowest
LARGE_DROP = 15. * MPH  # a drop this far below the limit in force needs a second, separate reading
CROSS_UNIT = 2.5 * MPH  # the most one plate moves when it is shown in the other unit, rounded to a multiple of 5
APPROACH_SLACK = 30.  # m the distance to an upcoming limit may grow, in map and GPS jitter, while the car still approaches it
OFFSET = 1.15  # the rig's 15 % offset
VEHICLE_CEILING = 85.  # mph
EPS = 1e-3  # m/s: two readings this close are the same number

Frame = namedtuple('Frame', 'kind value kph')

VALUES_MPH = [20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75]
VALUES_KPH = [30, 40, 50, 60, 70, 80, 90, 100, 105, 110, 120, 130]
REJECTS = [(85, False), (90, False), (8, False), (135, True), (140, True), (15, True)]  # (number, km/h)
MAPS = [0, 0, 35, 45, 55, 65, 75]
CAMERA_FRAMES = [1, 1, 2, 3, 5, 10, 20, 39, 40, 41, 45, 60, 100, 300]
MAP_FRAMES = [1, 10, 39, 41, 60, 100, 200, 400]
OFF_FRAMES = [1, 5, 41, 80]


def speed(number, kph=False):
  return number * (KPH if kph else MPH)


def other_unit(number, kph):
  """The plate the cluster shows after its unit changes: converted, rounded to a multiple of 5."""
  return (5 * round(number * KPH / MPH / 5), False) if kph else (5 * round(number * MPH / KPH / 5), True)


def kind(value, fault, kph=False):
  if fault:
    return 'F'
  if not value:
    return 'N'
  return 'X' if value > (speed(MAX_KPH, True) if kph else speed(MAX_MPH)) + EPS or value < MIN_READING else 'R'


def near(a, b):
  return abs(a - b) <= EPS


def same_plate(a: Frame, b: Frame):
  """The same number, or one plate shown in the two units."""
  return near(a.value, b.value) or (a.kph != b.kph and abs(a.value - b.value) <= CROSS_UNIT + EPS)


@pytest.fixture(autouse=True)
def bench_camera(monkeypatch):
  """A Bench passed to the arbiter as its message source is its own camera; anything else is read as usual."""
  state, health = camera_priority.camera_state, camera_priority.camera_health
  monkeypatch.setattr(camera_priority, 'camera_state', lambda sm, now: sm.state if isinstance(sm, Bench) else state(sm, now))
  monkeypatch.setattr(camera_priority, 'camera_health', lambda sm: sm.health if isinstance(sm, Bench) else health(sm))


class Bench:
  """The arbiter alone. `applied` models qualification: an answer that has stood for two seconds is applied, and the
  last applied limit is retained when there is no answer."""

  def __init__(self):
    self.arbiter = CameraPriority()
    self.frame = -1
    self.history: list[Frame] = []
    self.map_changes: list[int] = []  # frames at which the map's positive solution became another value or road
    self.identity = None
    self.health = (1, 0)
    self.applied = 0.
    self.answer: tuple | None = None  # (value, frames it has stood)
    self.state = camera_priority.NONE  # what camera_state reports this frame

  def step(self, value=0., fault=False, map_mph=0, road='road', bump=False, kph=False, ahead=0, active=True, distance=0.,
           in_range=None):
    """One planner frame. value: the camera's m/s (0 none), kph: its unit. fault: the camera's own fault. bump: the
    producer's fault count moves on this frame, whatever it shows. ahead: the map's next limit (mph), distance: the
    metres to it, in_range: whether the car is within anticipation distance of it (the resolver's judgement, which
    falls away as the car slows; by default it is). active False: another mode, in which the resolver does not consult
    the arbiter and resets it, as speed_limit_resolver._apply_camera_priority does."""
    self.frame += 1
    bump = bump and self.frame > 0  # the arbiter's first frame is its first sight of the producer: nothing to compare
    if bump:
      self.health = (self.health[0], self.health[1] + 1)
    limit = speed(map_mph)
    if limit > 0.:
      identity = (limit, road)
      if self.identity is None or identity != self.identity:
        self.map_changes.append(self.frame)
      self.identity = identity
    applied_in = self.applied
    in_range = ahead > 0 if in_range is None else bool(in_range and ahead > 0)
    self.ahead = (speed(ahead), distance, in_range)
    if not active:
      self.history.append(Frame('O', value, kph))
      if self.arbiter.last_now is not None:
        self.arbiter.reset()
      self.answer = None
      return (MAP, limit), applied_in, limit
    self.history.append(Frame(kind(value, fault or bump, kph), value, kph))
    self.state = camera_priority.FAULT if fault else (value if value else camera_priority.NONE)
    choice = self.arbiter.update(self, limit, road, 25., 1000. + self.frame * DT, limit, 0., applied_in,
                                 speed(ahead) if in_range else 0., speed(ahead), distance)
    if choice[1] > 0.:
      stood = self.answer[1] + 1 if self.answer is not None and near(self.answer[0], choice[1]) else 0
      self.answer = (choice[1], stood)
      if stood >= HOLD_FRAMES:
        self.applied = choice[1]
    else:
      self.answer = None
    return choice, applied_in, limit

  def run(self, frames, **inputs):
    return [self.step(**inputs)[0] for _ in range(frames)]


# *** oracles over the history ***

def run_start(history, frame):
  """First frame of the reading showing at `frame`."""
  start = frame
  while start > 0 and history[start - 1].kind == 'R' and near(history[start - 1].value, history[frame].value):
    start -= 1
  return start


def separately_read_before(history, frame):
  """I1: an earlier reading of this value ended at least 2 s before this one began; nothing between them was a fault
  or a mode change; and between them the camera either showed nothing for an uninterrupted 2 s or showed one other
  plate for an uninterrupted 2 s. Rejected values between them are neither, and nor is a plate shown more briefly."""
  start = run_start(history, frame)
  nones = longest = others = 0
  another = False
  for earlier in range(start - 1, -1, -1):
    shown = history[earlier]
    if shown.kind in 'FO':
      return False
    nones = nones + 1 if shown.kind == 'N' else 0
    longest = max(longest, nones)
    distinct = shown.kind == 'R' and not same_plate(shown, history[frame])
    others = 0 if not distinct else others + 1 if others and near(history[earlier + 1].value, shown.value) else 1
    another = another or others >= REARM_FRAMES
    if shown.kind == 'R' and near(shown.value, history[frame].value):
      ended = not (history[earlier + 1].kind == 'R' and near(history[earlier + 1].value, shown.value))  # its last frame
      if ended and start - (earlier + 1) >= HOLD_FRAMES and (another or longest >= REARM_FRAMES):
        return True
  return False


def evidence_frame(history, frame):
  """I2: the frame this reading's plate dates from, or None when that cannot be known. Known only since the camera
  last showed nothing for an uninterrupted 2 s (a rearm) with no mode change after it: then the first frame the plate
  was read, in either unit, or, if a fault came first, the last sound frame before the first such fault."""
  rearm = None
  for candidate in range(frame, -1, -1):
    if history[candidate].kind == 'O':
      return None
    if candidate >= REARM_FRAMES - 1 and all(history[k].kind == 'N' for k in range(candidate - REARM_FRAMES + 1, candidate + 1)):
      rearm = candidate
      break
  if rearm is None:
    return None  # nothing let go since the start: it may have been showing all along
  for later in range(rearm + 1, frame + 1):
    if history[later].kind == 'F':
      return later - 1
    if history[later].kind == 'R' and same_plate(history[later], history[frame]):
      return later
  raise AssertionError('the reading showing is not in its own history')


def check_arbiter_frame(bench, choice, applied_in, limit):
  shown = bench.history[bench.frame]
  ahead, distance, in_range = bench.ahead
  # I6, I7: the upcoming limit is taken up when a higher reading shows within anticipation distance of it, and is
  # held while the map still has it ahead and the car approaches it (to within the jitter allowed), short of its zone.
  taken, closest = getattr(bench, 'taken', (None, 0.))
  # A missing next limit is a gap in the map's data, not a withdrawal, until it has lasted 2 s: the limit must be
  # kept for 40 frames of it, and may be for one more (the arbiter measures time, not frames).
  gap = getattr(bench, 'gap', 0) + 1 if taken is not None and ahead == 0. and shown.kind != 'O' and not near(limit, taken) else 0
  bench.gap = gap
  if gap:
    distance = closest
    if gap > HOLD_FRAMES + 1 or (gap > HOLD_FRAMES and choice[1] != 0. and (choice[0] == CAMERA or choice[1] > taken)):
      taken = bench.gap = gap = 0
      taken = None
  elif taken is not None and (shown.kind == 'O' or not near(ahead, taken) or distance > closest + APPROACH_SLACK or near(limit, taken)):
    taken = None
  if shown.kind == 'R' and in_range and 0. < ahead < shown.value - EPS and not near(limit, ahead):
    taken, closest = ahead, distance if taken is None else closest
  bench.taken = (taken, min(closest, distance) if taken is not None else 0.)
  if shown.kind == 'O':
    return
  # I7: only ever a reduction, from the limit in force or from the map's limit where the car is
  reduction = taken is not None and (taken <= applied_in + EPS or taken < limit - EPS)
  if choice[0] != CAMERA:
    if choice[1] != limit:  # the only other map answer is the upcoming limit that was taken up (none, in a gap)
      assert taken is not None and choice == (MAP, ahead), 'I6: not an upcoming limit that was taken up'
      assert reduction, 'I7: an upcoming limit above the limit in force and the map limit here'
    else:
      assert not (taken is not None and limit > taken + EPS), 'I7: the map limit here over the upcoming limit that had been taken up'
    return
  assert shown.kind == 'R' and choice[1] == shown.value, 'I3: only a sound, plausible reading is ever the answer'
  assert taken is None or shown.value <= taken + EPS, 'I6, I7: a reading over the upcoming limit that had been taken up'
  if applied_in > 0. and applied_in - shown.value >= LARGE_DROP - EPS:
    assert separately_read_before(bench.history, bench.frame), 'I1'
  if limit > 0. and shown.value > limit + EPS:
    evidence = evidence_frame(bench.history, bench.frame)
    assert evidence is not None, 'I2: a reading of unknown age over a lower map limit'
    assert bench.map_changes[-1] <= evidence, 'I2'


def schedule(rng, frames):
  """Per-frame inputs from random camera, map, upcoming-limit, speed and mode segments: dicts with value (m/s), kph,
  fault, bump, map_mph, road, ahead (mph, 0 none), distance (m to it, closing), in_range (for the arbiter bench: the
  resolver's judgement, which can fall away while the car still approaches), active, v (mph)."""
  cam = []
  kph = rng.random() < 0.3  # the cluster's unit
  last = None  # the plate showing, as (number, km/h)
  while len(cam) < frames:
    roll, length = rng.random(), rng.choice(CAMERA_FRAMES)
    if roll < 0.44:
      last = (rng.choice(VALUES_KPH if kph else VALUES_MPH), kph)
      cam += [(speed(*last), kph, False, False)] * length
    elif roll < 0.68:
      cam += [(0., kph, False, False)] * length
    elif roll < 0.78:
      cam += [(0., kph, True, False)] * length
      last = None
    elif roll < 0.85:
      number, unit = rng.choice(REJECTS)
      cam += [(speed(number, unit), unit, False, False)] * min(length, 20)
    elif roll < 0.90:  # the producer's fault count moves under whatever is showing: none, or the reading before it
      cam.append((cam[-1][0] if cam and rng.random() < 0.5 and not cam[-1][2] else 0., kph, False, True))
    elif roll < 0.96:
      # The cluster's unit changes. The observer reports one frame of none with a fault count; some schedules leave
      # the count out, or skip the none frame as well, so the arbiter is also tried without the observer's help.
      how = rng.random()
      if how < 0.7:
        cam.append((0., kph, False, how < 0.5))
      kph = not kph
      if last is not None and rng.random() < 0.8:
        last = other_unit(*last)
        cam += [(speed(*last), kph, False, False)] * length
    else:  # a plate in the other unit with no unit change reported at all
      last = (rng.choice(VALUES_MPH if kph else VALUES_KPH), not kph)
      cam += [(speed(*last), not kph, False, False)] * length
  maps, road = [], 'road'
  while len(maps) < frames:
    if rng.random() < 0.1:
      road = rng.choice(['road', 'other road'])
    maps += [(rng.choice(MAPS), road)] * rng.choice(MAP_FRAMES)
  ahead = []
  while len(ahead) < frames:
    length = rng.choice(MAP_FRAMES)
    if rng.random() < 0.4:
      limit, start = rng.choice(MAPS[2:]), rng.choice([10., 50., 150., 250., 400., 1500.])
      slows = rng.choice([None, None, rng.randrange(1, length + 1)])  # the frame from which the car is too slow to be in range
      for k in range(length):
        metres = max(1., start - 1.5 * k)  # closing at 30 m/s
        ahead.append((limit, metres, metres <= 150. and (slows is None or k < slows)))
    else:
      ahead += [(0, 0., False)] * length
  active = []
  while len(active) < frames:
    active += [False] * rng.choice(OFF_FRAMES) if rng.random() < 0.06 else [True] * rng.choice(MAP_FRAMES)
  speeds = []
  while len(speeds) < frames:
    speeds += [rng.choice([40, 55, 60, 65, 70, 80])] * rng.choice(MAP_FRAMES)
  keys = ('value', 'kph', 'fault', 'bump', 'map_mph', 'road', 'ahead', 'distance', 'in_range', 'active', 'v')
  rows = zip(cam[:frames], maps[:frames], ahead[:frames], active[:frames], speeds[:frames], strict=True)
  return [dict(zip(keys, c + m + a + (on, v), strict=True)) for c, m, a, on, v in rows]


ARBITER_SCHEDULES, ARBITER_FRAMES, ARBITER_BLOCKS = 5000, 400, 10
RIG_SCHEDULES, RIG_FRAMES, RIG_BLOCKS = 120, 500, 4


@pytest.mark.parametrize('block', range(ARBITER_BLOCKS))
def test_arbiter_invariants_on_random_schedules(block):
  """I1, I2, I3, I6 and I7 on every frame of 5,000 seeded schedules of 400 frames (2,000,000 frames in all), with
  both units, unit changes, mode changes and upcoming map limits in them."""
  each = ARBITER_SCHEDULES // ARBITER_BLOCKS
  seen = dict.fromkeys(['camera', 'large-drop', 'map-newer', 'map-ahead', 'confirmed', 'over-map', 'off', 'held', 'not-raised'], 0)
  for seed in range(block * each, (block + 1) * each):
    rng, bench = random.Random(1215_000 + seed), Bench()
    for inputs in schedule(rng, ARBITER_FRAMES):
      inputs.pop('v')
      choice, applied_in, limit = bench.step(**inputs)
      try:
        check_arbiter_frame(bench, choice, applied_in, limit)
      except AssertionError as error:
        raise AssertionError(f'seed {seed} frame {bench.frame}: {error}') from error
      if not inputs['active']:
        seen['off'] += 1
        continue
      reason = bench.arbiter.reason
      seen['camera'] += choice[0] == CAMERA
      seen['large-drop'] += reason == 'large-drop'
      seen['map-newer'] += reason == 'map-newer'
      seen['map-ahead'] += reason == 'map-ahead'
      seen['confirmed'] += choice[0] == CAMERA and applied_in - choice[1] >= LARGE_DROP - EPS
      seen['over-map'] += choice[0] == CAMERA and 0. < limit < choice[1] - EPS
      seen['held'] += reason == 'map-ahead' and not bench.ahead[2]  # kept after the car fell out of range
      seen['not-raised'] += reason == 'map-ahead' and choice[1] == limit != bench.ahead[0]  # above the limit in force
  # the schedules reach every rule the invariants are about
  assert seen['camera'] > 1000 and seen['large-drop'] > 1000 and seen['map-newer'] > 1000 and seen['map-ahead'] > 100, seen
  assert seen['confirmed'] > 10 and seen['over-map'] > 100 and seen['off'] > 1000 and seen['held'] > 20 and seen['not-raised'] > 20, seen


class PlannerOracle:
  """One rig, one frame at a time, with every check the planner-level invariants need. What the resolver selected
  each frame is taken from its published output; whether that selection was eligible, how long it has stood and
  what it authorises are worked out here from the inputs and the contract's literals."""

  def __init__(self, selection, map_mph=0, other_mode=Mode.information):
    self.rig = make_rig(map_mph=map_mph, selection=selection)
    self.selection, self.other_mode = selection, other_mode
    self.history: list[Frame] = []
    self.frames = -1
    self.assist_frames = 10 ** 6
    self.key, self.stood = None, 0  # the resolver's selection and the frames it has stood
    self.ahead_run, self.held, self.last_distance, self.gap = 0, None, 0., 0
    self.last_fault, self.camera_applied_at, self.before, self.target_before = -10 ** 6, None, None, None
    self.seen = dict.fromkeys(['quiet', 'loud', 'raised', 'ceiling', 'off', 'ahead', 'held'], 0)

  def frame(self, value=0., kph=False, fault=False, bump=False, map_mph=0, ahead=0, distance=0., active=True, v=60, where='', **_unused):
    rig, selection, seen = self.rig, self.selection, self.seen
    state, fresh, live, params = rig.sm['carStateSP'], rig.planner.fresh_limit, rig.sm['liveMapDataSP'], rig.sla.params
    self.frames += 1
    where = f'{where} frame {self.frames}'
    camera(rig, 1 if value else 0, fault)
    if value and not fault:
      state.rivianCameraLimit = value
    state.rivianCameraFaultCount += int(bump)
    map_limit(rig, map_mph)
    live.speedLimitAhead, live.speedLimitAheadValid, live.speedLimitAheadDistance = speed(ahead), ahead > 0, distance
    if active != (params.get('SpeedLimitMode') == int(Mode.assist)):
      params.put('SpeedLimitMode', int(Mode.assist if active else self.other_mode))
    # Settings are read every 3 s: Assist is certainly in effect only after that long with Assist stored.
    self.assist_frames = self.assist_frames + 1 if active else 0
    assist = self.assist_frames > 61
    shown = Frame(kind(value, fault or bump, kph), value, kph)
    self.history.append(shown)
    if shown.kind == 'F':
      self.last_fault = self.frames
    applied_in = fresh.retained_limit
    rig.planner.events_sp.clear()
    target = rig.drive(DT, v)[1]
    map_now, ahead_now = speed(map_mph), speed(ahead)
    source, selected = rig.planner.resolver.source, rig.planner.resolver.speed_limit

    # The resolver's selection: eligible from this frame's inputs, and how long it has stood.
    anticipated = False
    if assist and selected > 0.:
      if source == LimitSource.car:
        assert shown.kind == 'R' and near(selected, value), f'I5: a camera limit the camera does not show, {where}'
      else:
        anticipated = ahead_now > 0. and near(selected, ahead_now) and not near(selected, map_now)
        assert anticipated or near(selected, map_now), f'I5: a map limit the map does not hold, {where}'
    key = (source, round(selected, 3)) if selected > 0. else None
    self.stood = self.stood + 1 if key is not None and key == self.key else int(key is not None)
    self.key = key

    assert target <= selection + 1e-6, f'I5: above the set speed, {where}'
    if assist:
      # The vehicle ceiling bounds a target that comes from a limit; with no limit the target is the set speed.
      if fresh.applied is not None or fresh.retained_limit > 0.:
        assert target <= VEHICLE_CEILING + 1e-6, f'I5: above the vehicle ceiling, {where}'
      seen['ceiling'] += selection > VEHICLE_CEILING and target > 80.
      if self.target_before is not None and target > self.target_before + 1e-6:
        seen['raised'] += 1
        authorised = min(selected / MPH * OFFSET, selection, VEHICLE_CEILING)
        assert self.stood >= HOLD_FRAMES and target <= authorised + 0.01, \
          f'I5: the target rose to {target:.2f} without the selected limit ({key}, {self.stood} frames) authorising it, {where}'
        # An anticipated limit raises the target only as the map's own anticipation does without camera priority: a
        # limit below the map's limit where the car is, or, where it has none, below the car's speed, and then not
        # with a reading of anything else showing.
        other = shown.kind == 'R' and not near(value, selected)
        own = ahead_now < map_now if map_now > 0. else ahead_now < speed(v) and not other
        assert not anticipated or own, f'I7: an anticipated limit raised the target to {target:.2f}, {where}'
    else:
      seen['off'] += 1

    # I7: an anticipated limit that has qualified is held until the map withdraws or replaces it, the car stops
    # approaching it, or the car enters its zone.
    # A missing next limit is a gap in the map's data, not a withdrawal, until it has lasted 2 s.
    gap = self.held is not None and assist and ahead_now == 0. and not near(map_now, self.held)
    self.gap = self.gap + 1 if gap else 0
    if gap and self.gap <= HOLD_FRAMES:
      distance = self.last_distance
    elif self.held is not None and (not assist or not near(ahead_now, self.held) or distance > self.last_distance + EPS or near(map_now, self.held)):
      self.held = None
    self.last_distance = distance
    self.ahead_run = self.ahead_run + 1 if anticipated else 0
    if self.ahead_run >= HOLD_FRAMES:
      self.held = ahead_now
    if self.held is not None:
      seen['held'] += 1
      # Nothing above it is selected, from the camera or the map, whatever the camera shows.
      assert selected <= self.held + EPS, f'I7: a qualified anticipated reduction was abandoned, {where}'

    now = fresh.applied
    if now is not None and now[0] == LimitSource.car and (self.before is None or self.before[:2] != now[:2]):
      self.camera_applied_at = self.frames
      recent = self.history[-HOLD_FRAMES:]
      assert len(recent) == HOLD_FRAMES and all(past.kind == 'R' and near(past.value, now[1]) for past in recent), f'I5: no hold, {where}'
      if applied_in > 0. and applied_in - now[1] >= LARGE_DROP - EPS:
        assert separately_read_before(self.history, self.frames), f'I1, {where}'
    seen['ahead'] += anticipated and now is not None and near(now[1], ahead_now)
    names = rig.planner.events_sp.names
    if assist and HOLDING in names and rig.sla.state != AssistState.pending:
      seen['quiet'] += 1
      assert self.camera_applied_at is not None and self.last_fault <= self.camera_applied_at - HOLD_FRAMES, f'I4: quiet notice after a fault, {where}'
    seen['loud'] += LOST in names
    self.before, self.target_before = now, target
    return round(target, 2)

  def run(self, frames, **inputs):
    return [self.frame(**inputs) for _ in range(frames)]


@pytest.mark.parametrize('block', range(RIG_BLOCKS))
def test_planner_invariants_on_random_schedules(block):
  """I1, I4, I5 and I7 through the real resolver, FreshLimit, SLA and planner: 120 seeded schedules of 500 frames
  with both units, mode changes, upcoming limits closing at several distances, changing speeds, and a set speed above
  the vehicle ceiling. Every rise of the target is checked against the limit the resolver had selected for the two
  seconds before it."""
  each = RIG_SCHEDULES // RIG_BLOCKS
  seen: dict[str, int] = {}
  for seed in range(block * each, (block + 1) * each):
    rng = random.Random(1216_000 + seed)
    oracle = PlannerOracle(rng.choice([50, 60, 70, 80, 90]), other_mode=rng.choice([Mode.off, Mode.information, Mode.warning]))
    for inputs in schedule(rng, RIG_FRAMES):
      oracle.frame(where=f'seed {seed}', **inputs)
    oracle.rig.doCleanups()
    seen = {name: seen.get(name, 0) + count for name, count in oracle.seen.items()}
  assert all(count > 0 for count in seen.values()), seen


# *** the reviews' reproductions ***

def test_regression_brief_map_agreement_does_not_confirm_a_large_drop():
  bench = Bench()
  bench.run(80, map_mph=65)
  assert bench.applied == pytest.approx(65 * MPH)
  assert all(c[0] != CAMERA for c in bench.run(20, value=45 * MPH, map_mph=65))  # one held-back 45
  assert all(c[0] != CAMERA for c in bench.run(10, value=45 * MPH, map_mph=45))  # the map says 45 for half a second
  assert bench.applied == pytest.approx(65 * MPH)  # which Assist never applied
  after = bench.run(200, value=45 * MPH, map_mph=65)
  assert all(c[0] != CAMERA for c in after) and bench.arbiter.reason == 'large-drop'


def test_regression_a_fault_between_two_readings_is_not_separation():
  bench = Bench()
  bench.run(80, map_mph=65)
  bench.run(20, value=45 * MPH, map_mph=65)
  bench.run(1, map_mph=65)  # one sound none
  bench.run(45, fault=True, map_mph=65)  # 2.25 s of fault
  after = bench.run(200, value=45 * MPH, map_mph=65)
  assert all(c[0] != CAMERA for c in after) and bench.arbiter.reason == 'large-drop'
  bench.run(60, map_mph=65)  # a sound three seconds, then the sign again: now it is a second reading
  assert bench.run(5, value=45 * MPH, map_mph=65)[-1] == (CAMERA, 45 * MPH)


@pytest.mark.parametrize('between,confirmed', [
  ('rejected', False),  # 2.25 s of a rejected 85: the camera never let go and read nothing credible
  ('rejected-in-none', False),  # none, a rejected frame, none: no uninterrupted two seconds
  ('short-none', False),
  ('none', True),
  ('another-plate', True),
  ('another-plate-briefly', False),  # another plate, but not shown for the two seconds that make it credible
  ('another-plate-one-frame', False),  # a single frame of 65 in three seconds of none
  ('same-plate-other-unit', False),
])
def test_regression_only_the_camera_letting_go_or_another_plate_separates_two_readings(between, confirmed):
  """I1, hardened: what lies between the two readings of a large drop must itself be evidence of two signs."""
  bench = Bench()
  bench.run(80, map_mph=65)
  bench.run(20, value=45 * MPH, map_mph=65)  # held back
  if between == 'rejected':
    bench.run(45, value=85 * MPH, map_mph=65)
  elif between == 'rejected-in-none':
    bench.run(30, map_mph=65)
    bench.run(1, value=85 * MPH, map_mph=65)
    bench.run(30, map_mph=65)
  elif between == 'short-none':
    bench.run(REARM_FRAMES - 1, map_mph=65)
  elif between == 'none':
    bench.run(REARM_FRAMES, map_mph=65)
  elif between == 'another-plate':
    bench.run(45, value=65 * MPH, map_mph=65)
  elif between == 'another-plate-briefly':
    bench.run(HOLD_FRAMES, value=65 * MPH, map_mph=65)
    bench.run(20, map_mph=65)
  elif between == 'another-plate-one-frame':
    bench.run(30, map_mph=65)
    bench.run(1, value=65 * MPH, map_mph=65)
    bench.run(30, map_mph=65)
  else:
    bench.run(45, value=70 * KPH, kph=True, map_mph=65)  # 45 mph is 72 km/h: the same plate after a unit change
  after = bench.run(100, value=45 * MPH, map_mph=65)
  assert (after[-1] == (CAMERA, 45 * MPH)) is confirmed
  assert confirmed or (all(c[0] != CAMERA for c in after) and bench.arbiter.reason == 'large-drop')


def test_the_same_plate_in_the_other_unit_is_not_another_plate_between_two_readings():
  """55 in force: 40 mph is a large drop and held back; the same plate as 65 km/h (40.4 mph) is not one. Shown
  between two readings of 40 mph it is no evidence of a second sign."""
  bench = Bench()
  bench.run(80, map_mph=55)
  bench.run(20, value=40 * MPH, map_mph=55)  # held back
  bench.run(30, value=65 * KPH, kph=True, map_mph=55)  # under two seconds: never applied
  bench.run(15, map_mph=55)
  after = bench.run(200, value=40 * MPH, map_mph=55)
  assert all(c[0] != CAMERA for c in after) and bench.arbiter.reason == 'large-drop'


def test_regression_a_rejected_value_does_not_renew_the_reading_it_interrupts():
  bench = Bench()
  bench.run(80, map_mph=65)
  assert bench.run(80, value=75 * MPH, map_mph=65)[-1] == (CAMERA, 75 * MPH)
  bench.run(80, value=75 * MPH, map_mph=55)
  assert bench.arbiter.reason == 'map-newer'
  assert bench.run(1, value=85 * MPH, map_mph=55) == [(MAP, 55 * MPH)] and bench.arbiter.reason == 'implausible'
  after = bench.run(200, value=75 * MPH, map_mph=55)
  assert all(c[0] != CAMERA for c in after) and bench.arbiter.reason == 'map-newer'


def test_a_rejected_value_interrupts_the_two_seconds_of_none():
  bench = Bench()
  bench.run(80, map_mph=65)
  bench.run(80, value=75 * MPH, map_mph=65)
  bench.run(80, value=75 * MPH, map_mph=55)
  assert bench.arbiter.reason == 'map-newer'
  bench.run(30, map_mph=55)
  bench.run(1, value=85 * MPH, map_mph=55)  # not none: the count starts again
  bench.run(30, map_mph=55)
  after = bench.run(100, value=75 * MPH, map_mph=55)
  assert all(c[0] != CAMERA for c in after) and bench.arbiter.reason == 'map-newer'


def test_a_rejected_value_changes_no_evidence_state():
  """I3, on the state itself: ages, floor and pending are the same before and after rejected frames."""
  bench = Bench()
  bench.run(80, map_mph=65)
  bench.run(20, value=45 * MPH, map_mph=65)  # held back
  bench.run(1, map_mph=65)
  bench.run(3, fault=True, map_mph=65)
  bench.run(1, map_mph=65)
  bench.run(20, value=30 * MPH, map_mph=65)  # held back, pending when it ends
  bench.run(1, map_mph=65)
  arbiter = bench.arbiter
  before = (list(arbiter.ages), arbiter.floor, arbiter.pending, arbiter.fault_in_episode)
  assert before[0] and before[1] is not None and before[2] is not None
  for value in (85 * MPH, 3., 90 * MPH):
    bench.run(7, value=value, map_mph=65)
  after = (list(arbiter.ages), arbiter.floor, (*arbiter.pending[:1], before[2][1], *arbiter.pending[2:]), arbiter.fault_in_episode)
  assert after == before  # but for the metres driven since


def test_regression_none_frames_after_a_fault_do_not_move_the_pre_fault_time():
  bench = Bench()
  bench.run(80, map_mph=65)
  bench.run(10, fault=True, map_mph=65)
  bench.run(10, fault=True, map_mph=55)  # the map changes during the fault
  bench.run(3, map_mph=55)  # three sound nones
  after = bench.run(200, value=75 * MPH, map_mph=55)
  assert all(c[0] != CAMERA for c in after) and bench.arbiter.reason == 'map-newer'
  bench.run(REARM_FRAMES + 5, map_mph=55)  # an uninterrupted two seconds of none: the next reading is a new sign
  assert bench.run(5, value=75 * MPH, map_mph=55)[-1] == (CAMERA, 75 * MPH)


@pytest.mark.parametrize('case', ['fault-return-lapse', 'fault-count-with-none', 'fault-count-under-the-reading', 'producer-replaced'])
def test_regression_a_loss_with_a_fault_in_it_is_never_the_quiet_kind(case):
  rig = make_rig(map_mph=0)
  state = rig.sm['carStateSP']
  camera(rig, 45)
  rig.drive(5., 50)
  assert rig.planner.fresh_limit.applied[0] == LimitSource.car and rig.planner.resolver.quiet_loss
  if case == 'fault-return-lapse':
    camera(rig, 0, fault=True)
    rig.drive(0.5, 50)
    camera(rig, 45)  # back for a second: not requalified
    rig.drive(1., 50)
  elif case == 'fault-count-with-none':
    state.rivianCameraFaultCount += 1  # a fault between two frames, with none showing on this one
  elif case == 'fault-count-under-the-reading':
    state.rivianCameraFaultCount += 1
    rig.drive(1., 50)
  else:
    state.rivianCameraSession += 1
    rig.drive(1., 50)
  camera(rig, 0)
  quiet = loud = 0
  for _ in range(GRACE_FRAMES + 200):
    rig.planner.events_sp.clear()
    rig.drive(DT, 50)
    quiet += HOLDING in rig.planner.events_sp.names
    loud += LOST in rig.planner.events_sp.names
  assert (quiet, loud) == (0, 1)
  camera(rig, 45)  # requalified without a fault (an unsteady camera first waits four seconds): quiet again
  rig.drive(8., 50)
  assert rig.planner.resolver.quiet_loss
  rig.doCleanups()


def resolved(rig):
  resolver = rig.planner.resolver
  return resolver.source, round(resolver.speed_limit / MPH, 2)


def map_newer_than_the_camera(rig, v=60):
  """Camera 65 with the map; then the map says 55 while the camera still shows the 65 it read before."""
  camera(rig, 65)
  rig.drive(5., v)
  map_limit(rig, 55)
  rig.drive(5., v)
  assert resolved(rig) == (LimitSource.map, 55) and rig.planner.resolver.camera_priority.reason == 'map-newer'
  assert rig.drive(DT, v)[1] == pytest.approx(63.25)


@pytest.mark.parametrize('mode', [Mode.off, Mode.information, Mode.warning])
@pytest.mark.parametrize('seconds', [DT, 1., 10.])
def test_regression_a_mode_change_does_not_make_the_reading_showing_new(mode, seconds):
  """I2 across a mode change: out of Assist and back with the same 65 on the camera, the newer map 55 still wins."""
  rig = make_rig(map_mph=65)
  resolver = rig.planner.resolver
  map_newer_than_the_camera(rig)
  rig.sla.params.put('SpeedLimitMode', int(mode))
  resolver.frame = 0  # the settings are read on the next frame
  for _ in range(int(round(seconds / DT))):
    rig.drive(DT, 60)
    assert resolved(rig) == (LimitSource.map, 55) and not resolver.camera_priority_active  # the other modes' map-only output
  rig.sla.params.put('SpeedLimitMode', int(Mode.assist))
  resolver.frame = 0
  for _ in range(300):
    rig.drive(DT, 60)
    assert resolved(rig) == (LimitSource.map, 55) and resolver.camera_priority_active
  assert resolver.camera_priority.reason == 'map-newer' and rig.drive(DT, 60)[1] == pytest.approx(63.25)
  camera(rig, 0)  # the camera lets go, then reads 65 inside the zone: that is evidence
  rig.drive(3., 60)
  camera(rig, 65)
  rig.drive(5., 60)
  assert resolved(rig) == (LimitSource.car, 65)
  rig.doCleanups()


def test_a_reading_already_showing_at_the_start_is_of_unknown_age():
  """The same rule at the very first frame: nothing says how long the plate has been showing."""
  bench = Bench()
  assert all(c[0] != CAMERA for c in bench.run(200, value=65 * MPH, map_mph=55)) and bench.arbiter.reason == 'map-newer'
  assert bench.run(100, value=45 * MPH, map_mph=55)[-1] == (CAMERA, 45 * MPH)  # below the map it needs no age
  bench.run(REARM_FRAMES, map_mph=55)
  assert bench.run(5, value=65 * MPH, map_mph=55)[-1] == (CAMERA, 65 * MPH)


UNIT_PAIRS = [(65, 105), (25, 40), (45, 70), (55, 90), (60, 95), (75, 120)]  # one plate in mph and as the cluster shows it in km/h


@pytest.mark.parametrize('mph,kph', UNIT_PAIRS)
@pytest.mark.parametrize('to_kph', [True, False])
@pytest.mark.parametrize('reported', ['fault-count', 'none-frame', 'nothing'])
def test_regression_a_unit_change_does_not_make_the_same_plate_new(mph, kph, to_kph, reported):
  """I2 across a cluster-unit change: the plate read before the map changed comes back as another number. With the
  observer's fault count (rivian_tsr.py), with only its frame of none, and with neither."""
  first, second = ((mph * MPH, False), (kph * KPH, True)) if to_kph else ((kph * KPH, True), (mph * MPH, False))
  lower = mph - 10
  bench = Bench()
  bench.run(80, map_mph=lower + 20)
  assert bench.run(80, value=first[0], kph=first[1], map_mph=lower + 20)[-1] == (CAMERA, first[0])
  bench.run(80, value=first[0], kph=first[1], map_mph=lower)
  assert bench.arbiter.reason == 'map-newer'
  if reported != 'nothing':
    bench.run(1, map_mph=lower, bump=reported == 'fault-count')
  after = bench.run(300, value=second[0], kph=second[1], map_mph=lower)
  assert all(c == (MAP, lower * MPH) for c in after) and bench.arbiter.reason == 'map-newer'
  bench.run(REARM_FRAMES, map_mph=lower)
  assert bench.run(5, value=second[0], kph=second[1], map_mph=lower)[-1] == (CAMERA, second[0])


def test_regression_a_unit_change_through_the_planner():
  rig = make_rig(map_mph=65)
  state = rig.sm['carStateSP']
  map_newer_than_the_camera(rig)
  camera(rig, 0)
  state.rivianCameraFaultCount += 1  # as the observer reports a unit change
  rig.drive(DT, 60)
  camera(rig, 1)
  state.rivianCameraLimit = 105 * KPH
  for _ in range(300):
    assert rig.drive(DT, 60)[1] == pytest.approx(63.25) and resolved(rig) == (LimitSource.map, 55)
  rig.doCleanups()


def ahead_limit(rig, mph, metres):
  live = rig.sm['liveMapDataSP']
  live.speedLimitAhead, live.speedLimitAheadValid, live.speedLimitAheadDistance = mph * MPH, mph > 0, metres


def camera_over_the_map(rig, v, camera_mph=75, map_mph=45):
  """The camera's reading in force over a lower, older map limit."""
  map_limit(rig, map_mph)
  rig.drive(5., v)
  camera(rig, camera_mph)
  rig.drive(5., v)
  assert rig.planner.fresh_limit.applied[:2] == (LimitSource.car, pytest.approx(camera_mph * MPH))


def anticipation_distance(v_mph, limit_mph):
  """The contract's distance at which a lower limit ahead is taken up: braking at 1 m/s^2 from the current speed to
  the limit's target, plus the two seconds the limit needs to qualify. 0 when no braking is needed."""
  v, target = v_mph * MPH, limit_mph * MPH * OFFSET
  return (v * v - target * target) / 2. + v * 2. if target < v else 0.


@pytest.mark.parametrize('v', [65, 70, 80])
@pytest.mark.parametrize('place', ['far', 'just-outside', 'just-inside', 'near', 'at-10-m'])
def test_regression_a_lower_limit_ahead_is_anticipated_under_a_camera_reading(v, place):
  """Camera 75 in force, the map's current limit 45 and its next limit 55: the 55 is a reduction from what is in
  force, and is taken up at the same distance as when the map's own limit is in force."""
  rig = make_rig(map_mph=45, selection=80)
  camera_over_the_map(rig, v)
  edge = anticipation_distance(v, 55)
  assert edge > 60.
  distance = {'far': edge + 1000., 'just-outside': edge + 15., 'just-inside': edge - 15., 'near': 50., 'at-10-m': 10.}[place]
  ahead_limit(rig, 55, distance)
  targets = rig.targets(120, v)
  if place in ('far', 'just-outside'):
    assert targets == [80.] * 120 and resolved(rig) == (LimitSource.car, 75)
  else:
    assert resolved(rig) == (LimitSource.map, 55) and rig.planner.resolver.camera_priority.reason == 'map-ahead'
    assert rig.planner.resolver.distance == pytest.approx(distance, abs=5.)
    assert targets[:HOLD_FRAMES] == [80.] * HOLD_FRAMES and targets[-1] == 63.25  # after the same two-second qualification
    assert rig.planner.fresh_limit.applied[:2] == (LimitSource.map, pytest.approx(55 * MPH))
    map_limit(rig, 55)  # the car passes the sign with the 75 still showing
    ahead_limit(rig, 0, 0.)
    assert rig.targets(200, v) == [63.25] * 200 and rig.planner.resolver.camera_priority.reason == 'map-newer'
  rig.doCleanups()


def closing(start, v_mph, frame, floor=10.):
  """Metres to the upcoming limit `frame` frames after it was `start` away, at a steady speed."""
  return max(floor, start - v_mph * MPH * DT * frame)


@pytest.mark.parametrize('case', ['live', 'retained'])
def test_regression_an_upcoming_limit_above_the_limit_in_force_is_not_applied_before_its_sign(case):
  """I7. A lower limit is in force (the map's own 45, live; or a camera 45, retained after its lapse with no map
  limit), a new 75 appears on the camera and the map's next limit is 55, 150 m ahead at 70 mph. The 55 is below the
  reading but above what is in force: taking it up would be a raise before its sign."""
  oracle = PlannerOracle(80, map_mph=45 if case == 'live' else 0)
  here = 45 if case == 'live' else 0
  if case == 'live':
    assert oracle.run(120, map_mph=45, v=70)[-1] == 51.75
  else:
    assert oracle.run(120, value=45 * MPH, v=70)[-1] == 51.75
    assert oracle.run(200, v=70)[-1] == 51.75  # lapsed: retained
  targets = [oracle.frame(value=75 * MPH, map_mph=here, ahead=55, distance=closing(150., 70, k), v=70) for k in range(300)]
  assert targets == [51.75] * 300  # neither the 55 before its sign nor the 75 over the 55 that is coming
  after = oracle.run(120, value=75 * MPH, map_mph=55, v=70)  # in the zone, the 75 still showing
  assert after[:HOLD_FRAMES] == [51.75] * HOLD_FRAMES and after[-1] == 63.25 and max(after) == 63.25
  assert resolved(oracle.rig) == (LimitSource.map, 55)
  oracle.rig.doCleanups()


def test_regression_an_upcoming_limit_above_the_limit_in_force_metric_fixed_offset():
  """The same in km/h with a fixed +5 km/h offset: 70 in force (target 75 km/h), a new 120 on the camera, 90 ahead."""
  rig = make_rig(map_mph=0, selection=80)
  params, resolver, state = rig.sla.params, rig.planner.resolver, rig.sm['carStateSP']
  params.put_bool('IsMetric', True)
  params.put('SpeedLimitOffsetType', 1)  # fixed
  params.put('SpeedLimitValueOffset', 5)
  resolver.frame = 0
  rig.sm['liveMapDataSP'].speedLimit, rig.sm['liveMapDataSP'].speedLimitValid = 70 * KPH, True
  rig.drive(6., 70)
  in_force = rig.drive(DT, 70)[1]
  assert in_force == pytest.approx(75 * KPH / MPH, abs=0.01)
  camera(rig, 1)
  state.rivianCameraLimit = 120 * KPH
  for k in range(300):
    ahead_limit(rig, 90 * KPH / MPH, closing(150., 70, k))
    assert rig.drive(DT, 70)[1] == pytest.approx(in_force, abs=1e-6)
  ahead_limit(rig, 0, 0.)
  rig.sm['liveMapDataSP'].speedLimit = 90 * KPH
  assert rig.drive(6., 70)[1] == pytest.approx(min(80., 95 * KPH / MPH), abs=0.01)
  rig.doCleanups()


@pytest.mark.parametrize('start', [310., 500.])
@pytest.mark.parametrize('slowest', [55, 62])
@pytest.mark.parametrize('here', [45, 65])
def test_regression_an_anticipated_reduction_is_kept_as_the_truck_slows_towards_it(start, slowest, here):
  """I7. Camera 75 in force over the map's 45 (or 65, where the anticipation is the resolver's own), the next limit
  55: from 80 mph the truck brakes for the 55, and as it slows the anticipation distance shrinks to nothing. The 55
  keeps its place until the truck is in its zone."""
  oracle = PlannerOracle(80, map_mph=here)
  oracle.run(100, map_mph=here, v=80)
  assert oracle.run(100, value=75 * MPH, map_mph=here, v=80)[-1] == 80.
  v, metres, taken, targets = 80., start, None, []
  while metres > 5.:
    target = oracle.frame(value=75 * MPH, map_mph=here, ahead=55, distance=metres, v=v)
    targets.append(target)
    if target == 63.25:
      taken = metres if taken is None else taken
      v = max(float(slowest), v - 2. / MPH * DT)  # braking at 2 m/s^2
    metres -= v * MPH * DT
  assert taken is not None and v == slowest  # slower than the 55's own target of 63.25: no longer in anticipation range
  first = targets.index(63.25)
  assert targets[:first] == [80.] * first and targets[first:] == [63.25] * (len(targets) - first)
  assert oracle.seen['held'] > 0 and resolved(oracle.rig) == (LimitSource.map, 55)
  after = oracle.run(200, value=75 * MPH, map_mph=55, v=v)  # in the zone
  assert after == [63.25] * 200
  oracle.rig.doCleanups()


@pytest.mark.parametrize('gap', [1, 20])
@pytest.mark.parametrize('whole_map', [False, True])
def test_regression_a_map_gap_does_not_release_an_anticipated_reduction(gap, whole_map):
  """Camera 75 over the map's 45, the next limit 55 taken up from 80 mph. With the truck slowed out of anticipation
  distance the map's data is interrupted (the next limit, or the whole map, for one frame or a second): the same 55
  returns, and the 75 does not raise the target on the way to it."""
  oracle = PlannerOracle(80, map_mph=45)
  oracle.run(100, map_mph=45, v=80)
  assert oracle.run(100, value=75 * MPH, map_mph=45, v=80)[-1] == 80.
  v, metres, targets, interrupted = 80., 310., [], False
  while metres > 5.:
    if metres < 100. and not interrupted:
      interrupted = True
      for _ in range(gap):
        targets.append(oracle.frame(value=75 * MPH, map_mph=0 if whole_map else 45, v=v))
        metres -= v * MPH * DT
    target = oracle.frame(value=75 * MPH, map_mph=45, ahead=55, distance=metres, v=v)
    targets.append(target)
    if target == 63.25:
      v = max(62., v - 2. / MPH * DT)
    metres -= v * MPH * DT
  first = targets.index(63.25)
  assert interrupted and v == 62. and targets[first:] == [63.25] * (len(targets) - first)
  assert oracle.run(200, value=75 * MPH, map_mph=55, v=v) == [63.25] * 200  # in the zone
  oracle.rig.doCleanups()


@pytest.mark.parametrize('then', ['still-lost', 'map-back', 'map-changed', 'fresh-plate', 'other-plate'])
def test_regression_a_reading_a_newer_map_limit_overruled_stays_overruled_when_the_map_is_lost(then):
  """Camera 65 in force, then a newer map limit of 45 (target 51.75). The map becomes unavailable with the same 65
  still showing: it stays overruled and the applied target is retained, until a fresh plate or a later map change."""
  oracle = PlannerOracle(80)
  assert oracle.run(120, value=65 * MPH, v=60)[-1] == 74.75
  assert oracle.run(120, value=65 * MPH, map_mph=45, v=60)[-1] == 51.75
  assert oracle.run(400, value=65 * MPH, v=60) == [51.75] * 400  # the map is lost for 20 s
  if then == 'still-lost':
    assert oracle.run(400, value=65 * MPH, v=60) == [51.75] * 400
  elif then == 'map-back':
    assert oracle.run(200, value=65 * MPH, map_mph=45, v=60) == [51.75] * 200
  elif then == 'map-changed':  # a later map limit, above the reading: the reading is the limit again, and stays so
    assert oracle.run(120, value=65 * MPH, map_mph=75, v=60)[-1] == 74.75
    assert oracle.run(100, value=65 * MPH, v=60) == [74.75] * 100
    assert resolved(oracle.rig) == (LimitSource.car, 65)
  elif then == 'fresh-plate':  # the same value after the camera has let go for two seconds
    oracle.run(REARM_FRAMES + 1, v=60)
    assert oracle.run(120, value=65 * MPH, v=60)[-1] == 74.75
  else:
    assert oracle.run(120, value=70 * MPH, v=60)[-1] == 80.
  oracle.rig.doCleanups()


@pytest.mark.parametrize('current', [0, 55])
@pytest.mark.parametrize('shown', [75, 20, 45])
def test_the_maps_own_anticipation_does_not_raise_the_target_under_another_reading(current, shown):
  """I7 for the resolver's own anticipation: 35 in force, the resolver anticipating the map's next limit of 45, the
  camera showing another plate. Where the map has no limit for the car's position the answer is none, not the 45; a
  reading of 45 itself is the sign, and is answered. Below the map's own limit of 55 the anticipation stands."""
  arbiter, sm = camera_priority.CameraPriority(), Bench()
  answers = []
  for frame in range(100):
    sm.state = shown * MPH
    answers.append(arbiter.update(sm, 45 * MPH, 'road', 25., 1000. + frame * DT, current * MPH, 80., 35 * MPH, 45 * MPH, 45 * MPH, 80.))
  assert answers == [(MAP, (45 if shown == 45 or current else 0) * MPH)] * 100


@pytest.mark.parametrize('release', ['withdrawn', 'replaced', 'moved-away', 'still-there'])
def test_an_anticipated_reduction_is_let_go_only_when_the_map_lets_it_go(release):
  bench = Bench()
  bench.run(80, map_mph=45)
  assert bench.run(80, value=75 * MPH, map_mph=45)[-1] == (CAMERA, 75 * MPH)
  assert bench.run(60, value=75 * MPH, map_mph=45, ahead=55, distance=100.)[-1] == (MAP, 55 * MPH)
  out_of_range = {'value': 75 * MPH, 'map_mph': 45, 'in_range': False}
  assert bench.run(60, ahead=55, distance=60., **out_of_range) == [(MAP, 55 * MPH)] * 60  # too slow to be in range: kept
  if release == 'withdrawn':
    gap = bench.run(HOLD_FRAMES + 5, **out_of_range)  # for two seconds it may be a gap in the map's data: no limit
    assert gap[:HOLD_FRAMES] == [(MAP, 0.)] * HOLD_FRAMES
    after = gap[-3:] + bench.run(2, **out_of_range)
  elif release == 'replaced':
    after = bench.run(5, ahead=65, distance=60., **out_of_range)
  elif release == 'moved-away':
    after = bench.run(5, ahead=55, distance=200., **out_of_range)
  else:
    after = bench.run(5, ahead=55, distance=75., **out_of_range)  # within the jitter the map and GPS allow
  assert after == [(MAP, 55 * MPH) if release == 'still-there' else (CAMERA, 75 * MPH)] * 5


@pytest.mark.parametrize('case', ['no-braking-needed', 'increase-over-the-reading', 'equal-to-the-reading', 'map-in-force', 'held-back-reading'])
def test_anticipation_under_camera_priority_never_raises_and_only_brakes(case):
  rig = make_rig(map_mph=45, selection=80)
  if case == 'no-braking-needed':
    camera_over_the_map(rig, 60)
    ahead_limit(rig, 55, 10.)  # the 55's target is 63.25: at 60 mph there is nothing to brake for
    assert rig.targets(120, 60) == [80.] * 120 and resolved(rig) == (LimitSource.car, 75)
  elif case == 'increase-over-the-reading':
    camera_over_the_map(rig, 70, camera_mph=50)
    ahead_limit(rig, 55, 10.)  # above the 50 in force
    assert rig.targets(120, 70) == [57.5] * 120 and resolved(rig) == (LimitSource.car, 50)
  elif case == 'equal-to-the-reading':
    camera_over_the_map(rig, 70, camera_mph=55)
    ahead_limit(rig, 55, 10.)
    assert rig.targets(120, 70) == [63.25] * 120 and resolved(rig) == (LimitSource.car, 55)
  elif case == 'map-in-force':
    rig.drive(5., 70)
    ahead_limit(rig, 55, 10.)  # the map's own 45 is in force: a 55 ahead is an increase, never anticipated
    assert rig.targets(120, 70) == [51.75] * 120 and resolved(rig) == (LimitSource.map, 45)
  else:
    map_limit(rig, 75)
    rig.drive(5., 70)
    camera(rig, 35)  # a large drop, held back: the map's 75 is in force and the 55 ahead is the map's own reduction
    ahead_limit(rig, 55, 10.)
    assert rig.targets(120, 70)[-1] == 63.25 and resolved(rig) == (LimitSource.map, 55)
  rig.doCleanups()


def test_oracles_reject_what_they_should():
  """The oracles themselves: a history that breaks each invariant is seen to."""
  reading, none, fault, off = Frame('R', 45 * MPH, False), Frame('N', 0., False), Frame('F', 0., False), Frame('O', 0., False)
  rejected, other, metric = Frame('X', 85 * MPH, False), Frame('R', 65 * MPH, False), Frame('R', 70 * KPH, True)
  assert separately_read_before([reading] * 5 + [none] * 41 + [reading], 46)
  assert not separately_read_before([reading] * 5 + [none] * 40 + [reading], 45)
  assert not separately_read_before([reading] * 5 + [none] * 20 + [fault] + [none] * 41 + [reading], 67)
  assert not separately_read_before([reading] * 5 + [none] * 20 + [off] + [none] * 41 + [reading], 67)
  assert not separately_read_before([none] * 50 + [reading], 50)
  assert not separately_read_before([reading] * 5 + [rejected] * 45 + [reading], 50)
  assert not separately_read_before([reading] * 5 + [none] * 30 + [rejected] + [none] * 30 + [reading], 66)
  assert separately_read_before([reading] * 5 + [other] * 41 + [reading], 46)
  assert not separately_read_before([reading] * 5 + [other] * 40 + [none] * 20 + [reading], 65)
  assert not separately_read_before([reading] * 5 + [none] * 30 + [other] + [none] * 30 + [reading], 66)
  assert not separately_read_before([reading] * 5 + [other] * 30 + [Frame('R', 55 * MPH, False)] * 30 + [reading], 65)  # two plates, neither for 2 s
  assert not separately_read_before([reading] * 5 + [metric] * 45 + [reading], 50)
  rearmed = [none] * 41
  assert evidence_frame([reading] * 5, 4) is None  # showing from the start
  assert evidence_frame(rearmed + [reading] * 5 + [rejected] + [reading], 47) == 41
  assert evidence_frame(rearmed + [reading] * 5 + [none] * 41 + [reading], 87) == 87
  assert evidence_frame(rearmed + [reading] * 5 + [none] * 40 + [reading], 86) == 41
  assert evidence_frame(rearmed + [none] * 3 + [fault] * 4 + [none] * 3 + [reading], 51) == 43
  assert evidence_frame(rearmed + [reading] * 5 + [off] + [reading], 47) is None
  assert evidence_frame(rearmed + [metric] * 5 + [none] + [reading], 47) == 41  # the same plate in the other unit
  assert evidence_frame(rearmed + [other] * 5 + [none] + [reading], 47) == 47
  assert [kind(85 * MPH, False), kind(8 * MPH, False), kind(0., False), kind(45 * MPH, True)] == ['X', 'X', 'N', 'F']
  assert [kind(130 * KPH, False, True), kind(135 * KPH, False, True), kind(80 * MPH, False), kind(75 * MPH, False)] == ['R', 'X', 'X', 'R']
  assert other_unit(65, False) == (105, True) and other_unit(105, True) == (65, False) and other_unit(45, False) == (70, True)
