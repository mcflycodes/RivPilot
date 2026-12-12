"""The lane-change pause always ends: the 2026-12-12 deadlock and car-wash siren, replayed and generalized.

Fixtures are 100 Hz guard inputs extracted from the owner's rlogs (route 00000043--ae88a52b8d, segments 9 and 11):
carState, blind-spot and BSM validity, MADS enabled, the model's lane-change state/probability and turn desire,
the model publication counter and the recorded outcome of lane_keeping_plan. They hold no driver-monitoring data.
"""
import csv
import math
import random
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from . import host_env  # noqa: F401
from .test_lane_change_override import inputs, settled, tick
from openpilot.cereal import log, custom
from opendbc.car.structs import car
from openpilot.selfdrive.controls.lib import lane_change_override as lco
from openpilot.selfdrive.controls.lib.lane_change_override import LaneChangeOverride, lane_keeping_plan
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

FIXTURES = Path(__file__).with_name('lane_change_fixtures')
PAUSED = custom.OnroadEventSP.EventName.laneChangePaused
CRITICAL = custom.OnroadEventSP.EventName.laneChangePausedTakeControl
GEAR = car.CarState.GearShifter
LEFT, NONE = log.LaneChangeDirection.left, log.LaneChangeDirection.none
DT = lco.DT_CTRL


def rows(name):
  return list(csv.DictReader((FIXTURES / name).open()))


def replay(name, guard, *, model_valid=None, blindspot=None):
  """Yield (t, row, paused) per recorded 100 Hz frame, with lane_keeping_plan returning the recorded outcome."""
  plan = {'value': False}
  with mock.patch.object(lco, 'lane_keeping_plan', side_effect=lambda *a, **k: plan['value']):
    for row in rows(name):
      plan['value'] = row['plan'] == '1'
      cs = SimpleNamespace(leftBlinker=row['L'] == '1', rightBlinker=row['R'] == '1', steeringPressed=row['pressed'] == '1',
                           steeringTorque=float(row['tq']), steeringRateDeg=float(row['rate']), vEgo=float(row['v']),
                           standstill=row['standstill'] == '1', gearShifter=getattr(GEAR, row['gear']), canValid=row['canValid'] == '1',
                           leftBlindspot=row['bsL'] == '1' if blindspot is None else blindspot == 'left',
                           rightBlindspot=row['bsR'] == '1' if blindspot is None else blindspot == 'right')
      model = SimpleNamespace(meta=SimpleNamespace(laneChangeState=getattr(log.LaneChangeState, row['lc']),
                                                   laneChangeDirection=getattr(log.LaneChangeDirection, row['lcdir']),
                                                   desireState=[0., 0., 0., float(row['lcProb']), 0., 0., 0., 0.]))
      paused = guard.update(row['en'] == '1', cs, model, row['mvalid'] == '1' if model_valid is None else model_valid,
                            row['turn'] == '1', model_id=int(row['mid']), bsm_valid=row['bsm'] == '1', wheel_touch=row['touch'] == '1')
      yield float(row['t']), row, paused


def test_incident_replay_latches_as_recorded_and_clears_within_the_bound():
  """Segment 9: a left lane change cancelled below the helper's minimum speed, the driver's counter torque while
  the lamp stayed on for the turn, then a left turn with no lane lines. Recorded: paused until process restart."""
  guard = LaneChangeOverride()
  latched = cleared = lamps_off = None
  for t, row, paused in replay('pause_deadlock_2026_12_12.csv', guard):
    assert row['plan'] == '0'  # The measured path never had a lane to prove: not one recorded frame passed.
    if paused and latched is None:
      latched = t
      assert row['lc'] == 'off' and row['lcdir'] == 'none' and float(row['lcProb']) >= 0.98  # Cancelled, model still mid-change.
      assert row['L'] == '1' and float(row['tq']) <= -1.0  # Opposing torque under the held left lamp.
    if latched is not None and lamps_off is None and row['L'] == '0' and row['R'] == '0':
      lamps_off = t
    if latched is not None and not paused and cleared is None:
      cleared = t
      assert row['L'] == row['R'] == '0' and row['bsL'] == row['bsR'] == '0'
    if latched is not None and cleared is None and lamps_off is None:
      assert paused  # No resume under a lit turn signal.
  assert abs(latched - 2.995) < 0.05  # onroadEventsSP laneChangePaused at 14:03:35.996 MST, window start 14:03:33.000.
  assert abs(lamps_off - 11.2) < 0.05
  assert cleared is not None, 'the recorded deadlock'
  assert cleared - lamps_off <= lco.PAUSE_RECOVERY_TIME + lco.BLINKER_OFF_TIME
  assert cleared - latched <= lco.PAUSE_TIME_MAX
  assert not guard.paused and guard.direction == NONE


def seeded_stale_pause(guard, age=9000):
  guard.paused, guard.direction, guard.was_enabled = True, LEFT, True
  guard.pause_samples, guard.off_samples, guard.off_time = age, 300, 3.


def test_carwash_replay_stopped_pause_never_escalates_and_ends_at_the_stop():
  """Segment 11: the same pause, 95 s old, hands off at a pay station. Recorded: TAKE CONTROL IMMEDIATELY while
  stopped in Drive with both control axes inactive, until Reverse. The model is treated as invalid and the pause
  as five seconds old, so that neither the manual-driving end nor the cap can preempt the stop itself."""
  guard = LaneChangeOverride()
  seeded_stale_pause(guard, age=int(lco.PAUSE_RECOVERY_TIME / DT))
  stop = released = None
  for t, row, paused in replay('carwash_stop_2026_12_12.csv', guard, model_valid=False):
    assert guard.pause_event != CRITICAL
    if row['standstill'] == '1' and stop is None:
      stop = t
    if not paused and released is None:
      released = t
      assert row['standstill'] == '1'
  assert abs(stop - 3.16) < 0.05
  assert released is not None and released - stop <= lco.STANDSTILL_RELEASE_TIME + 0.05


def test_carwash_replay_occupied_blind_spot_keeps_the_pause_but_never_the_siren():
  guard = LaneChangeOverride()
  seeded_stale_pause(guard)
  am = AlertManager()
  released = None
  for frame, (_, row, paused) in enumerate(replay('carwash_stop_2026_12_12.csv', guard, blindspot='left')):
    assert guard.pause_event != CRITICAL
    ev = EventsSP()
    if guard.pause_event is not None:
      ev.add(guard.pause_event)
    guard.clear_inactive_alerts(am)
    am.add_many(frame, ev.create_alerts([ET.WARNING], []))
    am.process_alerts(frame, set())
    assert am.current_alert.alert_text_1 != 'TAKE CONTROL IMMEDIATELY'
    if not paused and released is None:
      released = row['gear']
  assert released == 'reverse'  # Only the gear change ends an occupied pause.


def paused_guard(prob=0., stale_command=True):
  """A hand-back pause at 25 m/s whose measured recovery is impossible (no lane lines)."""
  guard = LaneChangeOverride()
  cs, model = inputs()
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)
  settled(cs, model)
  model.laneLines = []  # No lane to measure, as on the incident's turn lane and the car-wash lot.
  if stale_command:
    model.action.desiredCurvature = .004
  model.meta.desireState = [0., 0., 0., prob, 0.]
  return guard, cs, model


def test_sustained_manual_driving_with_the_lamps_off_ends_the_pause():
  guard, cs, model = paused_guard()
  cs.steeringPressed, cs.steeringTorque = True, 1.5  # The driver must steer: lateral is held off.
  assert tick(guard, cs, model, int(lco.PAUSE_RECOVERY_TIME / DT) - 10)
  assert guard.pause_event == PAUSED
  assert not tick(guard, cs, model, 10)
  assert guard.direction == NONE and guard.pause_event is None


def test_a_confirmed_stop_ends_the_pause_within_a_second():
  guard, cs, model = paused_guard()
  cs.steeringPressed = True
  assert tick(guard, cs, model, 50)
  cs.vEgo, cs.standstill = 0., True
  assert tick(guard, cs, model, int(lco.STANDSTILL_RELEASE_TIME / DT) - 1)
  assert not tick(guard, cs, model)
  # Creep below standstill confirmation is not a stop.
  guard, cs, model = paused_guard()
  cs.vEgo, cs.standstill = 0.5, False
  assert tick(guard, cs, model, 300)


def test_a_stop_waits_for_a_fresh_model_that_still_predicts_the_change():
  guard, cs, model = paused_guard(prob=.5)
  cs.vEgo, cs.standstill = 0., True
  assert tick(guard, cs, model, 400)
  assert guard.pause_event == PAUSED  # Stopped: no siren, however long.
  model.meta.desireState = [0.] * 8
  assert not tick(guard, cs, model, 5)


def test_park_or_reverse_ends_the_pause_whatever_else_holds():
  for gear in (GEAR.park, GEAR.reverse):
    guard, cs, model = paused_guard(prob=.5)
    cs.leftBlinker, cs.leftBlindspot = True, True
    assert tick(guard, cs, model, 100)
    cs.gearShifter = gear
    assert not tick(guard, cs, model)
  guard, cs, model = paused_guard(prob=.5)
  cs.gearShifter = GEAR.neutral
  assert tick(guard, cs, model, 300)  # Neutral is neither a stop nor an end.


def test_deliberate_mads_cycle_with_the_lamps_off_ends_a_finished_pause_only():
  for prob, expect_paused in ((0., False), (.5, True)):
    guard, cs, model = paused_guard(prob=prob)
    assert tick(guard, cs, model, 110)
    for _ in range(30):
      guard.update(False, cs, model, model_id=guard.test_frame // 5, bsm_valid=True)
    assert guard.paused
    assert tick(guard, cs, model) == expect_paused  # Re-engaged.
    if expect_paused:
      model.meta.desireState = [0.] * 8
      assert tick(guard, cs, model, 10)  # The pulse must be gone at the cycle itself; later, custody applies.
      assert not tick(guard, cs, model, 400)


def test_pause_is_capped_even_with_an_invalid_or_stale_model():
  guard, cs, model = paused_guard()
  cs.steeringPressed = True
  assert tick(guard, cs, model, int(lco.PAUSE_TIME_MAX / DT) - 20, model_valid=False)
  assert not tick(guard, cs, model, 20, model_valid=False)
  guard, cs, model = paused_guard(prob=.5)  # A fresh model that keeps predicting the change: the cap still ends it.
  assert tick(guard, cs, model, int(lco.PAUSE_TIME_MAX / DT) - 20)
  assert not tick(guard, cs, model, 20)


def test_no_end_while_the_lamp_is_on_or_the_target_blind_spot_is_occupied():
  for block in ('lamp', 'blindspot'):
    guard, cs, model = paused_guard()
    if block == 'lamp':
      cs.leftBlinker = True
    else:
      cs.leftBlindspot = True
    cs.steeringPressed = True
    assert tick(guard, cs, model, int(lco.PAUSE_TIME_MAX / DT) + 500)
    cs.vEgo, cs.standstill = 0., True
    assert tick(guard, cs, model, 500)
    cs.leftBlinker = cs.leftBlindspot = False
    if block == 'lamp':
      assert tick(guard, cs, model, 99)  # The lamps-off debounce still applies.
      assert not tick(guard, cs, model, 2)
    else:
      assert not tick(guard, cs, model)  # The lamps were off throughout: the end waited only for the blind spot.


def escalated_guard():
  guard, cs, model = paused_guard(prob=.5)  # The model still predicts the change: the pause outlives the hands-off window.
  assert tick(guard, cs, model, 300)
  assert guard.pause_event == CRITICAL
  return guard, cs, model


def test_genuine_moving_hands_off_pause_still_escalates():
  guard, cs, model = paused_guard(prob=.5)
  assert tick(guard, cs, model, 299)
  assert guard.pause_event == PAUSED
  assert tick(guard, cs, model)
  assert guard.pause_event == CRITICAL


def test_stop_downgrades_the_siren_at_once_and_drops_the_retained_alert():
  guard, cs, model = escalated_guard()
  am, ev = AlertManager(), EventsSP()
  ev.add(CRITICAL)
  am.add_many(1000, ev.create_alerts([ET.WARNING], []))
  am.process_alerts(1000, set())
  assert am.current_alert.alert_text_1 == 'TAKE CONTROL IMMEDIATELY'
  cs.vEgo, cs.standstill = 0., True
  assert tick(guard, cs, model)
  assert guard.pause_event == PAUSED
  guard.clear_inactive_alerts(am)
  ev = EventsSP()
  ev.add(guard.pause_event)
  am.add_many(1001, ev.create_alerts([ET.WARNING], []))
  am.process_alerts(1001, set())
  assert am.current_alert.alert_text_1 == 'Lane change paused'  # No four-second minimum keeps the siren.
  assert tick(guard, cs, model, 1000)
  assert guard.pause_event == PAUSED


def test_creep_resume_invalid_speed_gear_and_mads_off_never_escalate():
  for case in ('creep', 'can', 'nan', 'neutral', 'park', 'mads_off'):
    guard, cs, model = paused_guard(prob=.5)
    enabled = True
    if case == 'creep':
      cs.vEgo = lco.ESCALATION_MIN_SPEED - 0.1
    elif case == 'can':
      cs.canValid = False
    elif case == 'nan':
      cs.vEgo = float('nan')
    elif case == 'neutral':
      cs.gearShifter = GEAR.neutral
    elif case == 'park':
      cs.gearShifter = GEAR.park
    elif case == 'mads_off':
      enabled = False
    for _ in range(1000):
      guard.test_frame += 1
      guard.update(enabled, cs, model, model_id=guard.test_frame // 5, bsm_valid=True)
      assert guard.pause_event != CRITICAL, case
    assert guard.paused == (case != 'park'), case


def test_moving_off_from_a_stop_needs_a_fresh_hands_off_window():
  guard, cs, model = escalated_guard()
  cs.vEgo, cs.standstill = 0., True
  tick(guard, cs, model, 50)
  cs.vEgo, cs.standstill = 25., False
  assert tick(guard, cs, model, 199)
  assert guard.pause_event == PAUSED  # Reset at the stop, not merely suspended.
  assert tick(guard, cs, model)
  assert guard.pause_event == CRITICAL


def test_lane_keeping_plan_tolerates_a_stopped_vehicle_s_filtered_speed():
  cs, model = inputs()
  model.action.desiredCurvature = 0.
  assert lane_keeping_plan(model, -0.0009)
  assert lane_keeping_plan(model, 0.)
  assert not lane_keeping_plan(model, -1.)


# Property tests: randomized input streams at 100 Hz. The fair tail (lamps off, target side clear, helper off)
# is where the pause must end; everything else stays random.
def random_sequence(rng, frames):
  seq, t = [], 0
  while t < frames:
    run = rng.randint(5, 300)
    speed = rng.choice([0., 0.5, 1.5, 4., 12., 25.])
    regime = {'L': rng.random() < .25, 'R': rng.random() < .15, 'torque': rng.choice([0., .5, -1., 1.5, -3., 3.]),
              'pressed': rng.random() < .4, 'speed': speed, 'standstill': speed == 0. and rng.random() < .9,
              'gear': rng.choice([GEAR.drive] * 10 + [GEAR.neutral, GEAR.park, GEAR.reverse]),
              'bsL': rng.random() < .15, 'bsR': rng.random() < .15, 'bsm': rng.random() < .9, 'canValid': rng.random() < .95,
              'touch': rng.random() < .3, 'rate': rng.choice([0., 3., 20.]), 'model_valid': rng.random() < .9,
              'lc': rng.choice([log.LaneChangeState.off] * 4 + [log.LaneChangeState.laneChangeStarting, log.LaneChangeState.laneChangeFinishing]),
              'direction': rng.choice([LEFT, log.LaneChangeDirection.right]), 'prob': rng.choice([0., 0., .01, .5, 1.]),
              'turn': rng.random() < .2, 'plan': rng.random() < .3, 'enabled': rng.random() < .8}
    seq += [regime] * run
    t += run
  return seq[:frames]


def fair_tail(rng, frames):
  tail = []
  for regime in random_sequence(rng, frames):
    regime = dict(regime, L=False, R=False, bsL=False, bsR=False, lc=log.LaneChangeState.off,
                  gear=rng.choice([GEAR.drive] * 5 + [GEAR.neutral]))
    tail.append(regime)
  return tail


def drive(guard, seq):
  """Run the guard over a sequence; return per-frame records for the properties."""
  records, model_id, plan = [], 0, {'value': False}
  with mock.patch.object(lco, 'lane_keeping_plan', side_effect=lambda *a, **k: plan['value']):
    for frame, r in enumerate(seq):
      plan['value'] = r['plan']
      if frame % 5 == 0:
        model_id += 1
      cs = SimpleNamespace(leftBlinker=r['L'], rightBlinker=r['R'], steeringTorque=r['torque'], steeringPressed=r['pressed'],
                           vEgo=r['speed'], standstill=r['standstill'], gearShifter=r['gear'], canValid=r['canValid'],
                           leftBlindspot=r['bsL'], rightBlindspot=r['bsR'], steeringRateDeg=r['rate'])
      model = SimpleNamespace(meta=SimpleNamespace(laneChangeState=r['lc'], laneChangeDirection=r['direction'],
                                                   desireState=[0., 0., 0., r['prob'], 0.]),
                              laneLines=[], laneLineProbs=[], action=SimpleNamespace(desiredCurvature=0.))
      was_paused, direction = guard.paused, guard.direction
      paused = guard.update(r['enabled'], cs, model, r['model_valid'], r['turn'], model_id=model_id, bsm_valid=r['bsm'], wheel_touch=r['touch'])
      records.append({'frame': frame, 'r': r, 'was_paused': was_paused, 'paused': paused, 'direction': direction,
                      'event': guard.pause_event, 'off_time': guard.off_time})
  return records


@pytest.mark.parametrize('seed', range(40))
def test_property_pause_always_ends_and_only_with_lamps_off_and_target_side_clear(seed):
  rng = random.Random(seed)
  seq = random_sequence(rng, rng.randint(500, 4000))
  tail_start = len(seq)
  seq += fair_tail(rng, int(lco.PAUSE_TIME_MAX / DT) + 200)
  guard = LaneChangeOverride()
  records = drive(guard, seq)
  for rec in records:
    r = rec['r']
    if rec['was_paused'] and not rec['paused']:
      parked = r['gear'] in (GEAR.park, GEAR.reverse)
      occupied = r['bsL'] if rec['direction'] == LEFT else r['bsR']
      assert parked or (not r['L'] and not r['R'] and rec['off_time'] >= lco.BLINKER_OFF_TIME and not occupied), (seed, rec['frame'])
  tail = [rec for rec in records if rec['frame'] >= tail_start]
  ended = next((rec['frame'] for rec in tail if not rec['paused']), None)
  assert ended is not None, (seed, 'permanent latch')
  assert (ended - tail_start) * DT <= lco.PAUSE_TIME_MAX + lco.BLINKER_OFF_TIME + 0.05, seed
  assert not any(rec['paused'] for rec in tail if rec['frame'] > ended), (seed, 'a pause re-latched without a helper pulse')


@pytest.mark.parametrize('seed', range(40))
def test_property_siren_needs_two_seconds_moving_in_drive_with_valid_speed_while_enabled(seed):
  rng = random.Random(seed)
  records = drive(LaneChangeOverride(), random_sequence(rng, 4000))
  for i, rec in enumerate(records):
    if rec['event'] == CRITICAL:
      window = records[max(0, i - lco.HANDS_OFF_SAMPLES + 1):i + 1]
      assert len(window) == lco.HANDS_OFF_SAMPLES, (seed, i)
      for w in window:
        r = w['r']
        assert r['enabled'] and r['canValid'] and math.isfinite(r['speed']) and r['speed'] >= lco.ESCALATION_MIN_SPEED, (seed, i)
        assert not r['standstill'] and r['gear'] == GEAR.drive and not r['L'] and not r['R'], (seed, i)
        assert not r['pressed'] and abs(r['torque']) < lco.COUNTER_TORQUE and not r['touch'] and abs(r['rate']) < lco.MANUAL_STEERING_RATE, (seed, i)
