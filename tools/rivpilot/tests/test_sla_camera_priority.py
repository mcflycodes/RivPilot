"""Camera priority (owner decision, 2026-12-15): on the supported Rivian in Assist mode a live camera sign reading
outranks the map limit; the map is the fallback when the camera has no sound, plausible reading.

Every schedule is synthetic and runs the real resolver with its camera_priority arbiter, FreshLimit, the SLA state
machine and the planner (test_sla.MessageRig). The camera is the carStateSP display field the Rivian observer
publishes. Targets are mph with the rig's 15 % offset: 45 -> 51.75, 55 -> 63.25, 65 -> 74.75.
"""
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest

from .test_sla import MessageRig, MPH, STEP, DT_MDL, HOLD_FRAMES, GRACE_FRAMES, LimitSource, PlanSource, speed_limit_assist, speed_limit_resolver
from .test_sla_sign_confirmed_raise import camera, enable, published
from openpilot.cereal import custom, log
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.personality import Personality
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import camera_priority
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.camera_priority import (CONFIRM_DISTANCE, REQUALIFY, CameraPriority,
                                                                                    plausible_max)
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver

LOST = custom.OnroadEventSP.EventName.speedLimitDataLost
HOLDING = custom.OnroadEventSP.EventName.speedLimitPending  # outside the pending state: the holding message, no chime
REQUALIFY_FRAMES = int(round(REQUALIFY / DT_MDL))
LAPSE = 3.  # s of "none" between two separate readings


def rivian_resolver(rig, settings=None):
  settings = rig.sla.params if settings is None else settings
  with mock.patch.object(speed_limit_resolver, "Params", return_value=settings):
    return SpeedLimitResolver(rivian_map_only=True)


def make_rig(map_mph=65, selection=80):
  r = MessageRig('setUp')
  r.setUp()
  r.planner.resolver = rivian_resolver(r)
  r.set_speed = selection
  r.sm['liveMapDataSP'].roadName = 'Test road'
  map_limit(r, map_mph)
  camera(r, 0)
  r.drive(STEP, 50)
  return r


@pytest.fixture
def rig():
  r = make_rig()
  yield r
  r.doCleanups()


def map_limit(rig, mph):
  rig.sm['liveMapDataSP'].speedLimit = mph * MPH
  rig.sm['liveMapDataSP'].speedLimitValid = mph > 0


def reason(rig):
  return rig.planner.resolver.camera_priority.reason


def applied(rig):
  fresh = rig.planner.fresh_limit
  return None if fresh.applied is None else (fresh.applied[0], round(fresh.applied[1] / MPH, 2))


def lost_event(rig):
  return LOST in rig.planner.events_sp.names


def notices(rig, frames, v_ego_mph=50):
  """(holding messages without a chime, data-loss events) sent over these frames, counted frame by frame."""
  quiet = loud = 0
  for _ in range(frames):
    rig.planner.events_sp.clear()
    rig.drive(DT_MDL, v_ego_mph)
    quiet += HOLDING in rig.planner.events_sp.names
    loud += LOST in rig.planner.events_sp.names
  return quiet, loud


def test_camera_above_the_map_wins_after_the_two_second_hold(rig):
  map_limit(rig, 55)
  assert rig.drive(STEP, 50)[1] == pytest.approx(63.25)
  camera(rig, 65)
  assert rig.targets(HOLD_FRAMES) == [63.25] * HOLD_FRAMES  # the map's target through the camera's qualification
  assert rig.targets(100) == [74.75] * 100
  assert applied(rig) == (LimitSource.car, 65) and rig.planner.resolver.source == LimitSource.car
  assert rig.planner.fresh_limit.may_raise and reason(rig) == 'camera'
  assert rig.planner.source == PlanSource.speedLimitAssist and not lost_event(rig)
  assert published(rig).appliedLimit / MPH == pytest.approx(65)


def test_camera_below_the_map_wins_after_the_two_second_hold(rig):
  camera(rig, 55)
  assert rig.targets(HOLD_FRAMES) == [74.75] * HOLD_FRAMES
  assert rig.targets(100) == [63.25] * 100
  assert applied(rig) == (LimitSource.car, 55)
  assert rig.planner.output_a_target >= speed_limit_assist.LIMIT_MIN_ACC  # the ordinary limit-change deceleration bound


def test_no_map_limit_the_camera_is_the_limit():
  rig = make_rig(map_mph=0)
  assert rig.drive(STEP, 50)[1] == pytest.approx(80) and applied(rig) is None
  camera(rig, 45)
  assert rig.targets(HOLD_FRAMES) == [80.] * HOLD_FRAMES
  assert rig.targets(100) == [51.75] * 100 and applied(rig) == (LimitSource.car, 45)
  rig.doCleanups()


def test_valid_camera_replaces_a_target_held_after_map_loss():
  # the stale-map case: a 55 held after the map went away must not outlast a valid 65 reading
  rig = make_rig(map_mph=55, selection=70)
  rig.freeze()
  assert rig.drive(STEP, 55)[1] == pytest.approx(63.25) and applied(rig) is None and lost_event(rig)
  rig.planner.events_sp.clear()
  camera(rig, 65)
  assert rig.targets(HOLD_FRAMES) == [63.25] * HOLD_FRAMES
  assert rig.targets(100) == [70.] * 100  # min(selection, 74.75): never above the driver's selection
  camera(rig, 0)  # the reading lapses with still no map: the target is retained, no slowdown, no speed-up, no chime
  assert rig.targets(1200) == [70.] * 1200
  assert applied(rig) is None and not lost_event(rig) and published(rig).stale
  assert HOLDING in rig.planner.events_sp.names  # told once, on screen
  rig.doCleanups()


def test_camera_lapse_returns_to_the_map_through_qualification(rig):
  camera(rig, 55)
  assert rig.drive(STEP, 50)[1] == pytest.approx(63.25)
  camera(rig, 0)
  assert rig.targets(HOLD_FRAMES) == [63.25] * HOLD_FRAMES  # no step up until the map limit has qualified
  assert rig.targets(100) == [74.75] * 100
  assert applied(rig) == (LimitSource.map, 65) and not lost_event(rig) and reason(rig) == 'none'


def test_camera_lapse_without_a_map_is_shown_once_without_a_chime_and_a_fault_chimes():
  """Decision 7 with the quiet-chimes target: each natural lapse with nothing to replace the reading is one on-screen
  holding message and no data-loss event (the chime); a camera fault is one data-loss event."""
  rig = make_rig(map_mph=0)
  for mph, held in ((45, 51.75), (55, 63.25), (55, 63.25)):  # three signs, three lapses, the same value twice
    camera(rig, mph)
    assert notices(rig, 100) == (0, 0) and rig.drive(DT_MDL, 50)[1] == pytest.approx(held)
    camera(rig, 0)
    assert notices(rig, GRACE_FRAMES + 600) == (1, 0)  # once per lapse, however long it lasts
    assert rig.drive(DT_MDL, 50)[1] == pytest.approx(held) and applied(rig) is None and published(rig).stale
  camera(rig, 55)
  assert notices(rig, 100) == (0, 0)
  camera(rig, 0, fault=True)
  assert notices(rig, GRACE_FRAMES + 100) == (0, 1)  # a camera fault is real data loss: the chime's event, once
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(63.25)
  camera(rig, 0)  # the fault clears to "none": still the same loss, nothing more
  assert notices(rig, 200) == (0, 0)
  camera(rig, 45)
  assert notices(rig, 100) == (0, 0)
  camera(rig, 0, fault=True)  # a reading that ends on a fault which then clears before the grace runs out
  rig.drive(0.5, 50)
  camera(rig, 0)
  assert notices(rig, GRACE_FRAMES + 100) == (0, 1)
  rig.doCleanups()


def test_map_loss_keeps_its_data_loss_event_under_camera_priority(rig):
  rig.freeze()
  assert notices(rig, GRACE_FRAMES + 200, 60) == (0, 1)


def test_holding_message_text_and_sound():
  from openpilot.common.realtime import DT_CTRL
  from openpilot.sunnypilot.selfdrive.selfdrived import events

  def alert(name, state, held):
    plan = custom.LongitudinalPlanSP.new_message()
    plan.speedLimit.assist.heldTarget = held * MPH
    plan.speedLimit.assist.state = state
    receiver = events.EventsSP()
    receiver.add(name)
    made, = receiver.create_alerts([events.ET.WARNING], [None, None, {'longitudinalPlanSP': plan}, False, 0, None])
    return made

  states = custom.LongitudinalPlanSP.SpeedLimit.AssistState
  quiet = alert(HOLDING, states.active, 55)
  assert quiet.alert_text_1 == 'Speed limit data lost, holding 55 mph' and quiet.audible_alert == events.AudibleAlert.none
  assert quiet.duration == int(4. / DT_CTRL) and quiet.priority == events.Priority.LOWER
  for state, held in ((states.pending, 55), (states.active, 0), (states.pending, 0)):  # the pending prompt is unchanged
    prompt = alert(HOLDING, state, held)
    assert prompt.alert_text_1 == 'Auto adjusting to last speed limit' and prompt.audible_alert == events.AudibleAlert.none
    assert prompt.duration == int(5. / DT_CTRL)


def test_camera_fault_from_the_start_is_the_map_only_trace():
  def trace(resolver_for):
    r = MessageRig('setUp')
    r.setUp()
    r.planner.resolver = resolver_for(r)
    r.set_speed = 80
    out = []
    for step, (limit, cam, fault) in enumerate([(65, 55, True), (45, 0, True), (0, 30, True), (55, 0, False), (75, 0, False)]):
      map_limit(r, limit)
      camera(r, cam, fault=fault)
      r.sm['liveMapDataSP'].roadName = f'road {step}'
      for _ in range(60):
        r.drive(DT_MDL, 50)
        out.append((r.planner.output_v_target, r.planner.output_a_target, r.planner.source, r.planner.resolver.source,
                    r.planner.fresh_limit.applied, r.sla.state, lost_event(r)))
    r.doCleanups()
    return out

  def baseline(r):
    with mock.patch.object(speed_limit_resolver, "Params", return_value=r.sla.params):
      resolver = SpeedLimitResolver(rivian_map_only=True)
    resolver.camera_priority = None  # the map-only resolver
    return resolver
  assert trace(rivian_resolver) == trace(baseline)


def test_fresh_lower_map_beats_a_reading_that_predates_it(rig):
  camera(rig, 65)  # agrees with the map: the map stays the source
  assert rig.drive(STEP, 60)[1] == pytest.approx(74.75) and applied(rig) == (LimitSource.map, 65) and reason(rig) == 'agree'
  map_limit(rig, 55)  # a lower zone begins; the camera still repeats the 65 it read before, having missed the 55
  assert rig.targets(HOLD_FRAMES, 60) == [74.75] * HOLD_FRAMES
  assert rig.targets(300, 60) == [63.25] * 300
  assert applied(rig) == (LimitSource.map, 55) and reason(rig) == 'map-newer'
  camera(rig, 0)
  rig.drive(LAPSE, 55)
  camera(rig, 65)  # a new reading, after the map's change: now it is evidence against the map
  assert rig.drive(STEP, 55)[1] == pytest.approx(74.75) and applied(rig) == (LimitSource.car, 65)


@pytest.mark.parametrize('interruption', ['fault', 'producer', 'blip', 'fault-then-none-blip'])
def test_an_interrupted_reading_is_no_newer_than_it_was(rig, interruption):
  """A higher reading that predates a lower map limit stays beaten when the same latched value comes back after a
  fault, a replaced producer or a short lapse: nothing raises the target until a new sign."""
  camera(rig, 75)
  assert rig.drive(STEP, 60)[1] == pytest.approx(80.) and applied(rig) == (LimitSource.car, 75)
  map_limit(rig, 55)  # the map changes after the reading began
  assert rig.drive(STEP, 60)[1] == pytest.approx(63.25) and reason(rig) == 'map-newer'
  if interruption == 'fault':
    camera(rig, 0, fault=True)
    rig.drive(1., 60)
  elif interruption == 'producer':
    rig.sm['carStateSP'].rivianCameraSession = 2
    rig.drive(DT_MDL, 60)
  elif interruption == 'blip':
    camera(rig, 0)
    rig.drive(0.5, 60)
  else:
    camera(rig, 0, fault=True)
    rig.drive(1., 60)
    camera(rig, 0)
    rig.drive(0.5, 60)
  camera(rig, 75)  # the unchanged reading again
  assert rig.targets(400, 60) == [63.25] * 400
  assert applied(rig) == (LimitSource.map, 55) and reason(rig) == 'map-newer'
  camera(rig, 0)
  rig.drive(LAPSE, 60)
  camera(rig, 75)  # the camera let go and read a sign again: new evidence
  assert rig.drive(STEP, 60)[1] == pytest.approx(80.) and applied(rig) == (LimitSource.car, 75)


def test_a_reading_first_seen_after_a_fault_dates_from_before_it(rig):
  camera(rig, 0, fault=True)
  rig.drive(1., 60)
  map_limit(rig, 55)  # the map changes while the camera is faulted
  rig.drive(STEP, 60)
  camera(rig, 75)  # latched at an unknown moment during the fault: not evidence against the newer map
  assert rig.targets(300, 60) == [63.25] * 300 and reason(rig) == 'map-newer'


@pytest.mark.parametrize('sign_first', [True, False])
def test_anticipated_lower_limit_ahead_beats_a_reading_for_the_zone_being_left(rig, sign_first):
  live = rig.sm['liveMapDataSP']
  if sign_first:
    camera(rig, 75)
    rig.drive(STEP, 70)
  live.speedLimitAhead, live.speedLimitAheadValid, live.speedLimitAheadDistance = 55 * MPH, True, 100.
  rig.drive(DT_MDL, 70)
  camera(rig, 75)  # read just before the mapped drop, or still repeating: it is about the zone being left
  assert rig.drive(STEP, 70)[1] == pytest.approx(63.25)  # braking for the mapped drop starts as it does today
  assert applied(rig) == (LimitSource.map, 55) and reason(rig) == 'map-ahead'
  map_limit(rig, 55)  # the car enters the lower zone with the old reading still showing
  live.speedLimitAheadValid = False
  assert rig.targets(300, 60) == [63.25] * 300 and reason(rig) == 'map-newer'
  camera(rig, 0)
  rig.drive(LAPSE, 55)
  camera(rig, 75)  # read inside the zone: evidence against the map
  assert rig.drive(STEP, 55)[1] == pytest.approx(80) and applied(rig) == (LimitSource.car, 75)


def test_road_change_under_an_older_higher_reading_returns_to_the_map(rig):
  map_limit(rig, 55)
  rig.drive(STEP, 50)
  camera(rig, 65)
  assert rig.drive(STEP, 50)[1] == pytest.approx(74.75)
  rig.sm['liveMapDataSP'].roadName = 'Another road'  # the reading was made on the previous road
  assert rig.targets(HOLD_FRAMES) == [74.75] * HOLD_FRAMES
  assert rig.targets(100) == [63.25] * 100 and reason(rig) == 'map-newer'


def test_map_rise_does_not_lift_a_live_lower_reading(rig):
  map_limit(rig, 45)
  camera(rig, 45)
  rig.drive(STEP, 45)
  map_limit(rig, 65)  # the map zone ends first: the live lower reading stays until it lapses
  assert rig.targets(200, 45) == [51.75] * 200 and applied(rig) == (LimitSource.car, 45)
  camera(rig, 0)
  assert rig.targets(HOLD_FRAMES, 45) == [51.75] * HOLD_FRAMES
  assert rig.targets(10, 45) == [74.75] * 10


@pytest.mark.parametrize('map_mph,camera_mph,held_back', [(45, 20, True), (45, 25, True), (75, 45, True), (65, 35, True),
                                                           (65, 40, True), (40, 25, True), (35, 20, True), (65, 50, True),
                                                           (75, 60, True), (65, 55, False), (45, 35, False), (40, 30, False),
                                                           (75, 65, False)])
def test_large_drop_needs_a_second_separate_reading(map_mph, camera_mph, held_back):
  rig = make_rig(map_mph=map_mph, selection=85)
  before, after = min(85., map_mph * 1.15), camera_mph * 1.15
  camera(rig, camera_mph)
  if not held_back:
    assert rig.drive(STEP, 40)[1] == pytest.approx(after)
    rig.doCleanups()
    return
  assert rig.targets(440, 40) == [round(before, 2)] * 440  # the whole reading: nothing is applied, nothing is slowed
  assert reason(rig) == 'large-drop' and applied(rig) == (LimitSource.map, map_mph) and not lost_event(rig)
  camera(rig, 0)
  rig.drive(LAPSE, 40)
  camera(rig, camera_mph)  # the next sign reads the same: confirmed
  targets = rig.targets(HOLD_FRAMES + 100, 40)
  assert targets[:HOLD_FRAMES] == [round(before, 2)] * HOLD_FRAMES and targets[-1] == pytest.approx(after, abs=0.01)
  assert rig.planner.output_a_target >= speed_limit_assist.LIMIT_MIN_ACC
  rig.doCleanups()


def test_large_drop_is_not_confirmed_by_itself_a_fault_another_value_or_a_far_reading():
  rig = make_rig(map_mph=45)
  for interruption in ('flicker', 'fault', 'other', 'far'):
    camera(rig, 20)
    assert rig.targets(100, 40) == [51.75] * 100, interruption
    if interruption == 'flicker':
      camera(rig, 0)
      rig.drive(0.5, 40)  # the same latched reading coming back is not a second sign
    elif interruption == 'fault':
      camera(rig, 0, fault=True)
      rig.drive(LAPSE, 40)
    elif interruption == 'other':
      camera(rig, 0)
      rig.drive(LAPSE, 40)
      camera(rig, 25)
      assert rig.targets(100, 40) == [51.75] * 100
      camera(rig, 0)
      rig.drive(LAPSE, 40)
    else:
      camera(rig, 0)
      rig.drive(CONFIRM_DISTANCE / (80 * MPH) + 1., 80)
    camera(rig, 20)
    assert rig.targets(HOLD_FRAMES + 60, 40) == [51.75] * (HOLD_FRAMES + 60), interruption
    assert reason(rig) == 'large-drop', interruption
    camera(rig, 0)
    rig.drive(CONFIRM_DISTANCE / (80 * MPH) + 1., 80)  # forget this reading before the next case
  rig.doCleanups()


def test_large_drop_is_measured_from_the_limit_in_force(rig):
  camera(rig, 55)  # 10 below the mapped 65
  assert rig.drive(STEP, 50)[1] == pytest.approx(63.25)
  camera(rig, 45)  # the next sign while 55 is in force: 10 below it, though 20 below the map
  assert rig.drive(STEP, 50)[1] == pytest.approx(51.75) and applied(rig) == (LimitSource.car, 45)
  camera(rig, 0)
  rig.drive(STEP, 50)  # the reading lapses and the map's 65 is in force again
  assert applied(rig) == (LimitSource.map, 65)
  camera(rig, 45)  # now a 20 mph drop on one reading: held back
  assert rig.targets(200, 50) == [74.75] * 200 and reason(rig) == 'large-drop'
  camera(rig, 0)
  rig.drive(LAPSE, 50)
  camera(rig, 45)  # the second sign
  assert rig.drive(STEP, 50)[1] == pytest.approx(51.75)


@pytest.mark.parametrize('seconds', [0.25, 1., 1.9])
def test_a_reading_that_never_qualified_is_not_a_step(rig, seconds):
  """65 applied, 55 shown for less than the two-second hold, then 45: the 55 was never the limit in force, so the 45
  is a 20 mph drop on one reading and is held back."""
  camera(rig, 55)
  rig.drive(seconds, 50)
  assert applied(rig) == (LimitSource.map, 65)
  camera(rig, 45)
  assert rig.targets(400, 50) == [74.75] * 400
  assert reason(rig) == 'large-drop' and applied(rig) == (LimitSource.map, 65)
  camera(rig, 0)
  rig.drive(LAPSE, 50)
  camera(rig, 45)  # only a second, separate 45 confirms it
  assert rig.drive(STEP, 50)[1] == pytest.approx(51.75) and applied(rig) == (LimitSource.car, 45)


def test_large_drop_reference_is_what_assist_applied_not_what_was_offered(rig):
  """A reading offered for more than two seconds whose qualification restarted (the offset changed) is still not the
  limit in force."""
  camera(rig, 55)
  rig.drive(1.5, 50)
  rig.planner.resolver.offset_value = 10  # the qualification hold starts again
  rig.drive(1., 50)
  fresh = rig.planner.fresh_limit
  assert applied(rig) != (LimitSource.car, 55) and fresh.retained_limit == pytest.approx(65 * MPH)  # offered for 2.5 s, not applied
  camera(rig, 45)
  held = rig.targets(400, 50)
  assert reason(rig) == 'large-drop' and applied(rig) == (LimitSource.map, 65) and min(held) > 70.


def test_large_drop_is_evaluated_on_every_frame_of_a_reading(rig):
  camera(rig, 0)
  rig.drive(DT_MDL, 50)
  camera(rig, 55)  # two short readings leave the camera unsteady: the next one waits REQUALIFY
  rig.drive(0.5, 50)
  camera(rig, 60)
  rig.drive(0.5, 50)
  camera(rig, 45)
  assert rig.targets(REQUALIFY_FRAMES + 300, 50) == [74.75] * (REQUALIFY_FRAMES + 300)  # the wait does not launder the drop
  assert reason(rig) == 'large-drop'
  map_limit(rig, 55)  # the limit in force changes under the same reading: now a 10 mph step
  assert rig.drive(STEP + 2., 50)[1] == pytest.approx(51.75) and applied(rig) == (LimitSource.car, 45)


def test_large_drop_reference_without_an_applied_limit_needs_the_hold_too():
  arbiter = CameraPriority()
  state = SimpleNamespace(rivianCameraLimitValid=False, rivianCameraLimit=0., rivianCameraFault=False, rivianCameraFaultCount=0, rivianCameraSession=1)
  sm = mock.MagicMock()
  sm.__getitem__.side_effect = lambda name: state
  now = [100.]

  def run(mph, seconds, map_mph=0, applied=0.):
    state.rivianCameraLimitValid, state.rivianCameraLimit = mph > 0, mph * MPH
    choice = None
    for _ in range(int(round(seconds / DT_MDL))):
      now[0] += DT_MDL
      with mock.patch.object(camera_priority, 'camera_state', return_value=mph * MPH if mph else camera_priority.NONE):
        choice = arbiter.update(sm, map_mph * MPH, 'road', 20., now[0], applied=applied * MPH)
    return choice[0], round(choice[1] / MPH, 2), arbiter.reason

  assert run(65, 5.) == ('camera', 65, 'camera')  # not engaged: nothing applied, the arbiter's own two-second stand-in
  assert run(55, 1.) == ('camera', 55, 'camera')
  assert run(45, 5.) == ('map', 0, 'large-drop')  # the brief 55 did not become the reference
  assert run(0, 3.) == ('map', 0, 'none')
  assert run(50, 5., applied=65) == ('map', 0, 'large-drop')  # an applied limit is the reference when there is one
  assert run(0, 3.) == ('map', 0, 'none')
  assert run(50, 5., applied=60) == ('camera', 50, 'camera')


def test_large_drop_reference_is_the_held_limit_when_the_map_is_gone(rig):
  rig.freeze()
  assert rig.drive(STEP, 60)[1] == pytest.approx(74.75) and applied(rig) is None
  camera(rig, 30)
  assert rig.targets(200, 60) == [74.75] * 200 and reason(rig) == 'large-drop'
  camera(rig, 0)
  rig.drive(LAPSE, 60)
  camera(rig, 30)
  assert rig.drive(STEP, 60)[1] == pytest.approx(34.5)


def test_flicker_cannot_displace_a_live_map_limit(rig):
  for _ in range(20):
    for mph in (55, 0):
      camera(rig, mph)
      assert rig.targets(10) == [74.75] * 10
  assert applied(rig) == (LimitSource.map, 65) and rig.planner.fresh_limit.deadline is None and not lost_event(rig)
  camera(rig, 55)  # steady at last: a longer look first, then the ordinary hold
  wait = REQUALIFY_FRAMES + HOLD_FRAMES
  assert rig.targets(wait) == [74.75] * wait
  assert reason(rig) == 'camera' and rig.targets(20) == [63.25] * 20


def test_alternating_values_never_qualify(rig):
  for i in range(60):
    camera(rig, 55 if i % 2 else 50)
    assert rig.targets(6) == [74.75] * 6
  assert applied(rig) == (LimitSource.map, 65) and not lost_event(rig)


KPH = CV.KPH_TO_MS


@pytest.mark.parametrize('reading,metric_display,accepted', [
  (85 * MPH, False, False), (80 * MPH, False, False), (75 * MPH, False, True),
  (80 * MPH, True, False),  # mph cluster, metric display: the 130 km/h maximum is not for this reading
  (85 * MPH, True, False), (75 * MPH, True, True),
  (130 * KPH, False, True),  # km/h cluster, imperial display: a 130 km/h plate is within its own maximum
  (130 * KPH, True, True), (125 * KPH, False, True), (135 * KPH, True, False), (140 * KPH, False, False),
  (36., True, False), (36., False, False),  # no plate in either unit: the lower maximum
  (5 * MPH, False, False), (10 * MPH, False, False), (15 * MPH, False, True),
])
def test_plausibility_is_judged_in_the_readings_own_units_and_never_clamps(reading, metric_display, accepted):
  rig = make_rig(map_mph=0 if reading < 30 * MPH else 65, selection=85)
  rig.sla.params.put_bool('IsMetric', metric_display)
  rig.sla.params.put('OsmLocationName', 'US')  # a downloaded 85 mph state authorizes nothing: it is not where the car is
  rig.sla.params.put('OsmStateName', 'TX')
  rig.planner.resolver.frame = 0  # read on the next frame, as the 3 s cadence would
  rig.drive(DT_MDL, 30)
  before = applied(rig)
  state = rig.sm['carStateSP']
  camera(rig, 1)
  state.rivianCameraLimit = reading
  rig.drive(STEP, 30)
  now = rig.planner.fresh_limit.applied
  if accepted:
    assert now is not None and now[0] == LimitSource.car and now[1] == pytest.approx(reading, abs=1e-4) and reason(rig) == 'camera'
  else:
    assert applied(rig) == before and reason(rig) == 'implausible'
  rig.doCleanups()


def test_plausible_maximum_by_unit():
  assert plausible_max(75 * MPH) == plausible_max(80 * MPH) == plausible_max(36.) == pytest.approx(75 * MPH)
  assert plausible_max(130 * KPH) == plausible_max(125 * KPH) == plausible_max(140 * KPH) == pytest.approx(130 * KPH)
  assert plausible_max(np.float32(130 * KPH)) == pytest.approx(130 * KPH)  # as the message carries it
  assert plausible_max(np.float32(80 * MPH)) == pytest.approx(75 * MPH)
  assert not hasattr(camera_priority, 'US_STATE_MAX_MPH') and not hasattr(CameraPriority(), 'max_limit')


def test_variable_signs_step_down_and_return_to_the_map(rig):
  for mph in (55, 50, 45):  # successive electronic signs below the mapped 65
    camera(rig, mph)
    assert rig.drive(STEP, 50)[1] == pytest.approx(mph * 1.15)
    assert applied(rig) == (LimitSource.car, mph)
  camera(rig, 0)
  assert rig.targets(HOLD_FRAMES) == [51.75] * HOLD_FRAMES and rig.targets(5) == [74.75] * 5


def test_selection_stays_the_ceiling(rig):
  rig.set_speed = 60
  map_limit(rig, 45)
  assert rig.drive(STEP, 45)[1] == pytest.approx(51.75)
  camera(rig, 75)
  assert rig.drive(STEP, 45)[1] == pytest.approx(60) and applied(rig) == (LimitSource.car, 75)
  assert not rig.planner.sign_raise.active


def test_camera_limit_and_map_limit_drive_the_planner_identically():
  """Lead, curve and stop constraints and the driver's override see a camera-sourced limit as they see a map limit."""
  def trace(use_camera):
    r = make_rig(map_mph=0)
    out = []
    for step in range(4):
      camera(r, 55 if use_camera else 0)
      map_limit(r, 0 if use_camera else 55)
      r.sm['carControl'].cruiseControl.override = step == 1  # the driver's accelerator
      r.planner.scc.curve = SimpleNamespace(output_v_target=40 * MPH if step == 2 else 255., output_a_target=0.)  # a curve cap
      r.planner.scc.vision = SimpleNamespace(output_v_target=0. if step == 3 else 255., output_a_target=0.)  # a stop
      for _ in range(60):
        r.drive(DT_MDL, 50)
        out.append((r.planner.output_v_target, r.planner.output_a_target, r.planner.source, r.sla.state, r.planner.fresh_limit.may_raise))
    r.doCleanups()
    return out
  with_camera, with_map = trace(True), trace(False)
  assert with_camera == with_map
  assert with_camera[-1][0] == 0. and with_camera[150][0] == pytest.approx(40 * MPH) and with_camera[59][0] == pytest.approx(63.25 * MPH)


PROFILE_PERCENT = {Personality.relaxed: 0, Personality.standard: 8, Personality.aggressive: 15}


@pytest.mark.parametrize('raise_on', [False, True], ids=['raise-off', 'raise-on'])
@pytest.mark.parametrize('profile', list(PROFILE_PERCENT), ids=['relaxed', 'standard', 'aggressive'])
@pytest.mark.parametrize('limit,selection', [(75, 80), (75, 90), (65, 80), (55, 50), (45, 70), (30, 30)])
def test_same_limit_profile_and_selection_give_the_same_target_from_camera_or_map(limit, selection, profile, raise_on):
  """Consistency: where a limit came from never changes the target. limit + the live profile offset, under the
  selection and the vehicle ceiling, whether the truck's camera or the map supplied it; and above the selection by the
  sign-confirmed raise on the same terms with either as the planner's source."""
  def run(source):
    r = make_rig(map_mph=0, selection=selection)
    r.sm['selfdriveState'] = log.SelfdriveState.new_message(personality=profile)
    r.sla.params.put_bool('RivPilotPersonalitySpeedOffset', True)
    r.sm.seen = {'selfdriveState': True}
    r.planner.resolver.frame = 0  # reread the settings on the next frame
    enable(r, raise_on)
    if source in ('map', 'agree'):
      map_limit(r, limit)
    if source in ('camera', 'agree'):
      camera(r, limit)
    out = [r.drive(DT_MDL, 40)[1] for _ in range(HOLD_FRAMES + 40)]
    r.doCleanups()
    return out
  from_camera, from_map, agreeing = run('camera'), run('map'), run('agree')
  offset = limit * (1 + PROFILE_PERCENT[profile] / 100)
  assert from_camera == from_map  # every frame, through the qualification hold
  assert from_camera[-1] == pytest.approx(min(selection, offset, 85))
  # Above the selection: the opt-in raise needs the camera and the map to agree, so no single source ever gets there.
  assert agreeing[-1] == pytest.approx(min(offset, 85) if raise_on else min(selection, offset, 85))
  if not raise_on:
    assert agreeing == from_map


def test_sign_confirmed_raise_keeps_its_contract(rig):
  rig.set_speed = 60
  enable(rig)
  rig.drive(LAPSE, 55)
  camera(rig, 65)  # exact agreement with the qualified map limit: the opt-in raise, the map still the source
  assert rig.drive(STEP, 55)[1] == pytest.approx(74.75) and rig.planner.sign_raise.active and applied(rig) == (LimitSource.map, 65)
  camera(rig, 55)  # a different reading cancels the raise at once, then becomes the limit under the selection
  assert rig.drive(DT_MDL, 55)[1] == pytest.approx(60) and not rig.planner.sign_raise.active
  assert rig.drive(STEP, 55)[1] == pytest.approx(60) and applied(rig) == (LimitSource.car, 55)
  assert not rig.planner.sign_raise.active  # a camera-sourced limit never raises above the selection


def test_no_producer_identity_or_a_fault_between_frames_is_not_a_reading(rig):
  camera(rig, 55)
  rig.sm['carStateSP'].rivianCameraSession = 0
  assert rig.targets(200) == [74.75] * 200 and reason(rig) == 'fault'
  rig.sm['carStateSP'].rivianCameraSession = 1
  assert rig.drive(STEP + REQUALIFY, 50)[1] == pytest.approx(63.25)
  rig.sm['carStateSP'].rivianCameraFaultCount += 1  # a fault that came and went between two planner frames
  rig.drive(DT_MDL, 50)
  assert reason(rig) == 'fault' and rig.planner.resolver.source == LimitSource.map


def test_arbiter_failure_is_contained_and_uses_the_map(rig, monkeypatch):
  camera(rig, 55)
  rig.drive(STEP, 50)
  monkeypatch.setattr(CameraPriority, 'update', mock.Mock(side_effect=RuntimeError('arbiter')))
  with mock.patch.object(speed_limit_resolver, 'log_exception') as logged:
    assert rig.drive(STEP, 50)[1] == pytest.approx(74.75)
  assert logged.called and applied(rig) == (LimitSource.map, 65) and not rig.planner.sla_update_faulted


@pytest.mark.parametrize('mode', [Mode.off, Mode.information, Mode.warning])
def test_other_modes_on_rivian_stay_map_only(rig, mode):
  rig.sla.params.put('SpeedLimitMode', int(mode))
  rig.planner.resolver.frame = 0
  camera(rig, 45)
  rig.drive(STEP, 50)
  resolver = rig.planner.resolver
  assert not resolver.camera_priority_active and resolver.camera_priority.last_now is None
  assert resolver.source == LimitSource.map and resolver.speed_limit == pytest.approx(65 * MPH)
  assert resolver.raising_sources == (LimitSource.map,) and not resolver.quiet_loss


@pytest.mark.parametrize('rivian', [False, True])
def test_resolver_outside_camera_priority_is_bit_exact_with_main(rig, rivian):
  """Other cars (every policy) and the Rivian outside Assist mode: the resolver from main, frame for frame."""
  code = Path(__file__).with_name('fixtures').joinpath('resolver_cc4d3942.txt').read_text().rstrip()
  assert hashlib.sha256(code.encode()).hexdigest() == '606287ceb73ac9e60591c76e38e6570a7244f129323c02ad7f7b19847f73fe21'
  namespace = {}
  exec(compile(code, '<cc4d3942-baseline>', 'exec'), vars(speed_limit_resolver), namespace)
  settings = rig.sla.params
  settings.put('SpeedLimitMode', int(Mode.information if rivian else Mode.assist))
  with mock.patch.object(speed_limit_resolver, 'Params', return_value=settings):
    current, old = SpeedLimitResolver(rivian_map_only=rivian), namespace['SpeedLimitResolver'](rivian_map_only=rivian)
  assert (current.camera_priority is not None) == rivian and not current.camera_priority_active
  rng = np.random.default_rng(1215)
  state = rig.sm['carStateSP']
  camera(rig, 0)
  for _ in range(1000):
    settings.put('SpeedLimitPolicy', int(rng.integers(5)))
    settings.put('SpeedLimitValueOffset', int(rng.integers(-30, 31)))
    settings.put('SpeedLimitOffsetType', int(rng.integers(3)))
    live = rig.sm['liveMapDataSP']
    live.speedLimit, live.speedLimitValid = float(rng.uniform(0, 60)), bool(rng.integers(4))
    live.speedLimitAhead, live.speedLimitAheadValid = float(rng.uniform(0, 60)), bool(rng.integers(2))
    live.speedLimitAheadDistance = float(rng.uniform(0, 200))
    state.speedLimit = float(rng.uniform(0, 60)) * float(rng.integers(2))
    state.rivianCameraLimit = float(rng.integers(3, 18) * 5 * MPH)
    state.rivianCameraLimitValid, state.rivianCameraFault = bool(rng.integers(4)), not rng.integers(8)
    speed = float(rng.uniform(0, 40))
    for r in (current, old):
      r.frame = 0
      r.update(speed, rig.sm)
    for field in ('speed_limit', 'distance', 'source', 'speed_limit_offset', 'speed_limit_final', 'speed_limit_final_last',
                  'speed_limit_last', 'limit_solutions', 'distance_solutions'):
      assert getattr(current, field) == getattr(old, field), field
    assert current.raising_sources == (LimitSource.map,)
