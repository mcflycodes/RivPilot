"""Camera priority invariants I1 to I5 (camera_priority.py's docstring), checked on every frame of seeded random
schedules, and the review's five reproductions as named regressions.

Two benches. `Bench` drives the arbiter alone with a model of Assist's two-second qualification, so thousands of
schedules run in seconds. `test_sla_camera_priority.make_rig` drives the real resolver, FreshLimit, the SLA state
machine and the planner for the invariants that are about the target and the loss notice. The oracles are written
against the schedule's own history (a list of frames), not against the arbiter's state.

A frame's camera is one of: 'F' fault (or a changed producer health), 'N' none, 'X' a rejected value, 'R' a reading.
"""
import random
from types import SimpleNamespace

import pytest

from .test_sla import MPH, DT_MDL, HOLD_FRAMES, GRACE_FRAMES, AssistState, LimitSource
from .test_sla_camera_priority import HOLDING, LOST, make_rig, map_limit
from .test_sla_sign_confirmed_raise import camera
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import camera_priority
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.camera_priority import CAMERA, LARGE_DROP, MIN_PLAUSIBLE, CameraPriority, plausible_max

TOLERANCE = 0.05
REARM_FRAMES = 40  # frames between the first NONE of an uninterrupted run and the frame that rearms (2 s)
VALUES = [20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75]  # mph a schedule's camera reads
REJECTS = [85 * MPH, 90 * MPH, 3., 4.]  # m/s: above the maximum, below the minimum
MAPS = [0, 0, 35, 45, 55, 65, 75]
CAMERA_FRAMES = [1, 1, 2, 3, 5, 10, 20, 39, 40, 41, 45, 60, 100, 300]
MAP_FRAMES = [1, 10, 39, 41, 60, 100, 200, 400]


def kind(value, fault):
  if fault:
    return 'F'
  if not value:
    return 'N'
  return 'X' if value > plausible_max(value) + TOLERANCE or value < MIN_PLAUSIBLE else 'R'


def near(a, b):
  return abs(a - b) <= TOLERANCE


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
    self.history: list[tuple] = []  # (kind, value m/s) per frame
    self.map_changes: list[int] = []  # frames at which the map's positive solution became another value or road
    self.identity = None
    self.health = (1, 0)
    self.applied = 0.
    self.answer: tuple | None = None  # (value, frames it has stood)
    self.state = camera_priority.NONE  # what camera_state reports this frame

  def step(self, value=0., fault=False, map_mph=0, road='road', bump=False):
    """One planner frame. value: the camera's m/s (0 none). fault: the camera's own fault. bump: the producer's fault
    count moves on this frame, whatever it shows."""
    self.frame += 1
    bump = bump and self.frame > 0  # the arbiter's first frame is its first sight of the producer: nothing to compare
    if bump:
      self.health = (self.health[0], self.health[1] + 1)
    self.history.append((kind(value, fault or bump), value))
    limit = map_mph * MPH
    if limit > 0.:
      identity = (limit, road)
      if self.identity is None or identity != self.identity:
        self.map_changes.append(self.frame)
      self.identity = identity
    self.state = camera_priority.FAULT if fault else (value if value else camera_priority.NONE)
    applied_in = self.applied
    choice = self.arbiter.update(self, limit, road, 25., 1000. + self.frame * DT_MDL, limit, 0., applied_in)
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
  value = history[frame][1]
  start = frame
  while start > 0 and history[start - 1][0] == 'R' and near(history[start - 1][1], value):
    start -= 1
  return start


def separately_read_before(history, frame):
  """I1: an earlier reading of this value ended at least HOLD before this one began, with no fault between them."""
  value, start = history[frame][1], run_start(history, frame)
  for earlier in range(start - 1, -1, -1):
    what, shown = history[earlier]
    if what == 'F':
      return False
    ended_here = what == 'R' and near(shown, value) and not (history[earlier + 1][0] == 'R' and near(history[earlier + 1][1], value))
    if ended_here and start - (earlier + 1) >= HOLD_FRAMES:
      return True
  return False


def evidence_frame(history, frame):
  """I2: the frame this reading's value dates from. The first frame it was read since the last rearm (an uninterrupted
  two seconds of none); if a fault came between the rearm and that frame, the last sound frame before the first such
  fault. -1: before the schedule began."""
  value = history[frame][1]
  rearm = -1
  for candidate in range(frame, REARM_FRAMES - 1, -1):
    if all(history[k][0] == 'N' for k in range(candidate - REARM_FRAMES, candidate + 1)):
      rearm = candidate
      break
  for later in range(rearm + 1, frame + 1):
    what, shown = history[later]
    if what == 'F':
      return later - 1 if later - 1 > rearm or rearm >= 0 else -1
    if what == 'R' and near(shown, value):
      return later
  raise AssertionError('the reading showing is not in its own history')


def check_arbiter_frame(bench, choice, applied_in, limit):
  what, value = bench.history[bench.frame]
  if choice[0] != CAMERA:
    assert choice == (camera_priority.MAP, limit)
    return
  assert what == 'R' and choice[1] == value, 'I3: only a sound, plausible reading is ever the answer'
  if applied_in > 0. and applied_in - value >= LARGE_DROP - TOLERANCE:
    assert separately_read_before(bench.history, bench.frame), 'I1'
  if limit > 0. and value > limit + TOLERANCE and bench.map_changes:
    assert bench.map_changes[-1] <= evidence_frame(bench.history, bench.frame), 'I2'


def schedule(rng, frames):
  """Per-frame (value, fault, bump, map mph, road) from random camera and map segments."""
  cam, maps = [], []
  while len(cam) < frames:
    roll, length = rng.random(), rng.choice(CAMERA_FRAMES)
    if roll < 0.48:
      cam += [(rng.choice(VALUES) * MPH, False, False)] * length
    elif roll < 0.74:
      cam += [(0., False, False)] * length
    elif roll < 0.84:
      cam += [(0., True, False)] * length
    elif roll < 0.92:
      cam += [(rng.choice(REJECTS), False, False)] * min(length, 20)
    else:  # the producer's fault count moves under whatever is showing: none, or the reading before it
      cam.append((cam[-1][0] if cam and rng.random() < 0.5 and not cam[-1][1] else 0., False, True))
  road = 'road'
  while len(maps) < frames:
    if rng.random() < 0.1:
      road = rng.choice(['road', 'other road'])
    maps += [(rng.choice(MAPS), road)] * rng.choice(MAP_FRAMES)
  return [c + m for c, m in zip(cam[:frames], maps[:frames], strict=True)]


ARBITER_SCHEDULES, ARBITER_FRAMES = 5000, 400
RIG_SCHEDULES, RIG_FRAMES = 60, 500
RIG_BLOCKS = 2


@pytest.mark.parametrize('block', range(10))
def test_arbiter_invariants_on_random_schedules(block):
  """I1, I2 and I3 on every frame of 5,000 seeded schedules of 400 frames (2,000,000 frames in all)."""
  each = ARBITER_SCHEDULES // 10
  camera_answers = held_back = older_map = 0
  for seed in range(block * each, (block + 1) * each):
    rng, bench = random.Random(1215_000 + seed), Bench()
    for value, fault, bump, map_mph, road in schedule(rng, ARBITER_FRAMES):
      choice, applied_in, limit = bench.step(value, fault, map_mph, road, bump)
      try:
        check_arbiter_frame(bench, choice, applied_in, limit)
      except AssertionError as error:
        raise AssertionError(f'seed {seed} frame {bench.frame}: {error}') from error
      camera_answers += choice[0] == CAMERA
      held_back += bench.arbiter.reason == 'large-drop'
      older_map += bench.arbiter.reason == 'map-newer'
  # the schedules reach every rule the invariants are about
  assert camera_answers > 1000 and held_back > 1000 and older_map > 100


@pytest.mark.parametrize('block', range(RIG_BLOCKS))
def test_planner_invariants_on_random_schedules(block):
  """I1, I4 and I5 through the real resolver, FreshLimit, SLA and planner: 60 seeded schedules of 500 frames."""
  each = RIG_SCHEDULES // RIG_BLOCKS
  quiet = loud = raised = 0
  for seed in range(block * each, (block + 1) * each):
    rng = random.Random(1216_000 + seed)
    selection = rng.choice([50, 60, 70, 80])
    rig = make_rig(map_mph=0, selection=selection)
    state, fresh = rig.sm['carStateSP'], rig.planner.fresh_limit
    history, last_fault, camera_applied_at, before, target_before = [], -10 ** 6, None, None, None
    for frame, (value, fault, bump, map_mph, _road) in enumerate(schedule(rng, RIG_FRAMES)):
      camera(rig, 1 if value else 0, fault)
      if value and not fault:
        state.rivianCameraLimit = value
      state.rivianCameraFaultCount += int(bump)
      map_limit(rig, map_mph)
      history.append((kind(value, fault or bump), value))
      if history[-1][0] == 'F':
        last_fault = frame
      applied_in = fresh.retained_limit
      rig.planner.events_sp.clear()
      target = rig.drive(DT_MDL, 40)[1]
      where = f'seed {seed} frame {frame}'
      assert target <= selection + 1e-6, f'I5: above the set speed, {where}'
      now = fresh.applied
      if now is not None and now[0] == LimitSource.car and (before is None or before[:2] != now[:2]):
        camera_applied_at = frame
        recent = history[-HOLD_FRAMES:]
        assert len(recent) == HOLD_FRAMES and all(what == 'R' and near(shown, now[1]) for what, shown in recent), f'I5: no hold, {where}'
        if applied_in > 0. and applied_in - now[1] >= LARGE_DROP - TOLERANCE:
          assert separately_read_before(history, frame), f'I1, {where}'
        raised += target_before is not None and target > target_before + 1e-6
      names = rig.planner.events_sp.names
      if HOLDING in names and rig.sla.state != AssistState.pending:
        quiet += 1
        assert camera_applied_at is not None and last_fault <= camera_applied_at - HOLD_FRAMES, f'I4: quiet notice after a fault, {where}'
      loud += LOST in names
      before, target_before = now, target
    rig.doCleanups()
  assert quiet > 0 and loud > 0 and raised > 0


# *** the review's five reproductions ***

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


def test_regression_a_rejected_value_does_not_renew_the_reading_it_interrupts():
  bench = Bench()
  bench.run(80, map_mph=65)
  assert bench.run(80, value=75 * MPH, map_mph=65)[-1] == (CAMERA, 75 * MPH)
  bench.run(80, value=75 * MPH, map_mph=55)
  assert bench.arbiter.reason == 'map-newer'
  assert bench.run(1, value=85 * MPH, map_mph=55) == [(camera_priority.MAP, 55 * MPH)] and bench.arbiter.reason == 'implausible'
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
  """I3, on the state itself: ages, floor and pending are the same objects' values before and after rejected frames."""
  bench = Bench()
  bench.run(80, map_mph=65)
  bench.run(20, value=45 * MPH, map_mph=65)  # held back
  bench.run(1, map_mph=65)
  bench.run(3, fault=True, map_mph=65)
  bench.run(1, map_mph=65)
  bench.run(20, value=30 * MPH, map_mph=65)  # held back, pending when it ends
  bench.run(1, map_mph=65)
  arbiter = bench.arbiter
  before = (list(arbiter.ages), arbiter.floor, arbiter.pending[0], arbiter.pending[2], arbiter.fault_in_episode)
  assert before[0] and before[1] is not None
  for value in (85 * MPH, 3., 90 * MPH):
    bench.run(7, value=value, map_mph=65)
  assert (list(arbiter.ages), arbiter.floor, arbiter.pending[0], arbiter.pending[2], arbiter.fault_in_episode) == before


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
    rig.drive(DT_MDL, 50)
    quiet += HOLDING in rig.planner.events_sp.names
    loud += LOST in rig.planner.events_sp.names
  assert (quiet, loud) == (0, 1)
  camera(rig, 45)  # requalified without a fault (an unsteady camera first waits four seconds): quiet again
  rig.drive(8., 50)
  assert rig.planner.resolver.quiet_loss
  rig.doCleanups()


def test_oracles_reject_what_they_should():
  """The oracles themselves: a history that breaks each invariant is seen to."""
  reading, none, fault = ('R', 45 * MPH), ('N', 0.), ('F', 0.)
  assert separately_read_before([reading] * 5 + [none] * 40 + [reading], 45)
  assert not separately_read_before([reading] * 5 + [none] * 39 + [reading], 44)
  assert not separately_read_before([reading] * 5 + [none] * 20 + [fault] + [none] * 40 + [reading], 66)
  assert not separately_read_before([none] * 50 + [reading], 50)
  assert evidence_frame([reading] * 5 + [('X', 40.)] + [reading], 6) == 0
  assert evidence_frame([reading] * 5 + [none] * 41 + [reading], 46) == 46
  assert evidence_frame([reading] * 5 + [none] * 40 + [reading], 45) == 0
  assert evidence_frame([none] * 3 + [fault] * 4 + [none] * 3 + [reading], 10) == 2
  assert evidence_frame([fault] * 4 + [reading], 4) == -1
  assert SimpleNamespace(kinds=[kind(85 * MPH, False), kind(3., False), kind(0., False), kind(45 * MPH, True)]).kinds == ['X', 'X', 'N', 'F']
