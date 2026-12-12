"""A lane-change pause ends only through a measured release, and never alarms a stopped vehicle.

Fixtures are 100 Hz guard inputs extracted from the owner's drive logs: carState, blind-spot and BSM validity,
MADS enabled, the model's lane-change state and probability, turn desire, the model publication counter, the
recorded outcome of lane_keeping_plan, the command controlsd would resume with and the curvature it attributes
to the steering angle (real VehicleModel on the logged CarParams). They hold no driver-monitoring data.
`interrupted_lane_change_pause.csv`: a lane change the helper cancelled during a slow-down for a turn, paused by
the driver's opposing torque under the held lamp, then the turn itself without lane lines. `paused_stop.csv`:
the same pause, minutes old, at a later stop in Drive with hands off, ended by Reverse.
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
from opendbc.car.vehicle_model import VehicleModel
from openpilot.selfdrive.controls.lib import lane_change_override as lco
from openpilot.selfdrive.controls.lib.lane_change_override import LaneChangeOverride, lane_keeping_plan
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP, EVENTS_SP
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import AlertSize, AlertStatus

FIXTURES = Path(__file__).with_name('lane_change_fixtures')
PROMPT = custom.OnroadEventSP.EventName.laneChangePaused
QUIET = custom.OnroadEventSP.EventName.laneChangePausedQuiet
CRITICAL = custom.OnroadEventSP.EventName.laneChangePausedTakeControl
GEAR = car.CarState.GearShifter
LEFT, RIGHT, NONE = log.LaneChangeDirection.left, log.LaneChangeDirection.right, log.LaneChangeDirection.none
DT = lco.DT_CTRL
N = lco.DRIVER_AGREEMENT_FRAMES


def rows(name):
  return list(csv.DictReader((FIXTURES / name).open()))


def replay(name, guard, *, model_valid=None, blindspot=None):
  """Yield (t, row, paused) per recorded 100 Hz frame, with lane_keeping_plan returning the recorded outcome."""
  plan = {'value': False}
  with mock.patch.object(lco, 'lane_keeping_plan', side_effect=lambda *a, **k: plan['value']):
    for row in rows(name):
      plan['value'] = row['plan'] == '1'
      cs = SimpleNamespace(leftBlinker=row['L'] == '1', rightBlinker=row['R'] == '1', steeringPressed=row['pressed'] == '1',
                           steeringTorque=float(row['tq']), steeringRateDeg=float(row['rate']), steeringAngleDeg=float(row['angle']),
                           vEgo=float(row['v']), standstill=row['standstill'] == '1', gearShifter=getattr(GEAR, row['gear']),
                           canValid=row['canValid'] == '1',
                           leftBlindspot=row['bsL'] == '1' if blindspot is None else blindspot == 'left',
                           rightBlindspot=row['bsR'] == '1' if blindspot is None else blindspot == 'right')
      model = SimpleNamespace(meta=SimpleNamespace(laneChangeState=getattr(log.LaneChangeState, row['lc']),
                                                   laneChangeDirection=getattr(log.LaneChangeDirection, row['lcdir']),
                                                   desireState=[0., 0., 0., float(row['lcProb']), 0., 0., 0., 0.]),
                              action=SimpleNamespace(desiredCurvature=float(row['cmd'])))
      paused = guard.update(row['en'] == '1', cs, model, row['mvalid'] == '1' if model_valid is None else model_valid,
                            row['turn'] == '1', model_id=int(row['mid']), bsm_valid=row['bsm'] == '1', wheel_touch=row['touch'] == '1',
                            actual_curvature=float(row['actual']))
      yield float(row['t']), row, paused


def test_incident_replay_latches_as_recorded_and_clears_through_the_driver_path():
  guard = LaneChangeOverride()
  latched = cleared = lamps_off = None
  for t, row, paused in replay('interrupted_lane_change_pause.csv', guard):
    assert row['plan'] == '0'  # The measured lane-keeping path never had a lane to prove on any recorded frame.
    if paused and latched is None:
      latched = t
      assert row['lc'] == 'off' and row['lcdir'] == 'none' and float(row['lcProb']) >= 0.98  # Cancelled, model still mid-change.
      assert row['L'] == '1' and float(row['tq']) <= -1.0  # Opposing torque under the held lamp.
    if latched is not None and lamps_off is None and row['L'] == row['R'] == '0':
      lamps_off = t
    if latched is not None and cleared is None and not paused:
      cleared = t
      assert row['L'] == row['R'] == '0' and row['bsL'] == row['bsR'] == '0' and row['bsm'] == '1'
      assert row['lc'] == 'off' and row['turn'] == '0' and float(row['lcProb']) < 0.02 and row['mvalid'] == '1'
      assert float(row['v']) >= lco.DRIVER_AGREEMENT_MIN_SPEED and row['gear'] == 'drive'
      assert abs(float(row['cmd']) - float(row['actual'])) * float(row['v']) ** 2 <= lco.MAX_COMMAND_ACCEL_ERROR
    if latched is not None and cleared is None and lamps_off is None:
      assert paused  # No resume under a lit turn signal.
  assert abs(latched - 2.995) < 0.05  # The recorded pause onset, 2.995 s into the window.
  assert abs(lamps_off - 11.2) < 0.1
  assert cleared is not None, 'the pause never ended on the recorded inputs'
  # Measured on this fixture: the lamps-off second, then ten fresh publications on which the resume command
  # matched the driven path. Report, do not loosen: the bound is twice the measured time after the lamps went off.
  assert cleared - lamps_off <= 2 * (lco.BLINKER_OFF_TIME + N * 0.05)
  assert not guard.paused and guard.direction == NONE


def seeded_stale_pause(guard, age=9000):
  guard.paused, guard.direction, guard.was_enabled = True, LEFT, True
  guard.pause_samples, guard.off_samples, guard.off_time = age, 300, 3.


def test_stopped_replay_never_escalates_and_stays_paused_through_the_stop_and_reverse():
  guard = LaneChangeOverride()
  seeded_stale_pause(guard)
  am = AlertManager()
  stop = None
  for frame, (t, row, paused) in enumerate(replay('paused_stop.csv', guard)):
    assert paused  # A stop, Reverse or an engagement edge is not a release.
    assert guard.pause_event == QUIET  # Minutes old: the small persistent form, never the siren.
    if row['standstill'] == '1' and stop is None:
      stop = t
    ev = EventsSP()
    ev.add(guard.pause_event)
    guard.clear_inactive_alerts(am)
    am.add_many(frame, ev.create_alerts([ET.WARNING], []))
    am.process_alerts(frame, set())
    assert am.current_alert.alert_text_1 != 'TAKE CONTROL IMMEDIATELY'
    assert am.current_alert.alert_size == AlertSize.small
  assert abs(stop - 3.16) < 0.05
  assert any(row['gear'] == 'reverse' for row in rows('paused_stop.csv'))


def paused_guard(prob=0., command=.004):
  """A hand-back pause at 25 m/s whose measured lane-keeping recovery is impossible (no lane lines)."""
  guard = LaneChangeOverride()
  cs, model = inputs()
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)
  settled(cs, model)
  model.laneLines = []
  model.action.desiredCurvature = command
  model.meta.desireState = [0., 0., 0., prob, 0.]
  return guard, cs, model


def test_stale_command_never_releases_at_any_pause_age():
  guard, cs, model = paused_guard(command=.004)
  cs.steeringPressed, cs.steeringTorque = True, 1.5
  for age in (500, 3000, 10000):  # The old 500-update boundary and well beyond: there is no release on age.
    assert tick(guard, cs, model, age - guard.pause_samples, actual_curvature=0.)
    assert guard.pause_samples == age
  assert guard.pause_event == QUIET


def test_driver_path_releases_without_lane_lines_and_with_hands_on_the_wheel():
  guard, cs, model = paused_guard(command=.001)
  cs.steeringPressed, cs.steeringTorque = True, 1.5  # The driver must steer: lateral is held off.
  assert tick(guard, cs, model, 99, actual_curvature=.001)  # Lamps-off second first.
  assert tick(guard, cs, model, (N - 1) * 5, actual_curvature=.001)  # Nine fresh publications are not ten.
  assert not tick(guard, cs, model, 5, actual_curvature=.001)
  assert guard.direction == NONE and guard.pause_event is None


def test_driver_path_threshold_is_the_command_accel_error_bound():
  for v, delta, releases in ((25., .3 / 625 * .99, True), (25., .3 / 625 * 1.01, False), (10., .3 / 100 * .99, True), (10., .3 / 100 * 1.01, False)):
    guard, cs, model = paused_guard(command=.002)
    cs.vEgo = v
    assert tick(guard, cs, model, 99 + (N - 1) * 5, actual_curvature=.002 + delta)
    assert tick(guard, cs, model, 10, actual_curvature=.002 + delta) != releases


def test_driver_path_counts_only_fresh_publications():
  guard, cs, model = paused_guard(command=.001)
  tick(guard, cs, model, 100, actual_curvature=.001)
  for _ in range(3000):
    assert guard.update(True, cs, model, model_id=guard.test_frame // 5, bsm_valid=True, actual_curvature=.001)  # Repeated id: stale.
  assert guard.agreement_frames == 1
  assert not tick(guard, cs, model, N * 5, actual_curvature=.001)


def test_invalid_bsm_never_releases_through_either_path():
  guard, cs, model = paused_guard(command=0.)
  model.laneLines = inputs()[1].laneLines  # A perfect lane plan as well as perfect agreement.
  assert lane_keeping_plan(model, cs.vEgo)
  assert tick(guard, cs, model, 3000, bsm_valid=False, actual_curvature=0.)
  assert not tick(guard, cs, model, N * 5, bsm_valid=True, actual_curvature=0.)


def test_driver_path_needs_both_blind_spots_clear_speed_drive_and_a_valid_speed():
  for block in ('left', 'right', 'slow', 'standstill', 'neutral', 'can', 'nan', 'lamp', 'turn', 'prob', 'model'):
    guard, cs, model = paused_guard(command=.001)
    kw = {'actual_curvature': .001}
    if block in ('left', 'right'):
      setattr(cs, f'{block}Blindspot', True)
    elif block == 'slow':
      cs.vEgo = lco.DRIVER_AGREEMENT_MIN_SPEED - .1
    elif block == 'standstill':
      cs.vEgo, cs.standstill = 0., True
    elif block == 'neutral':
      cs.gearShifter = GEAR.neutral
    elif block == 'can':
      cs.canValid = False
    elif block == 'nan':
      kw['actual_curvature'] = float('nan')
    elif block == 'lamp':
      cs.rightBlinker = True
    elif block == 'turn':
      kw['turn_desire'] = True
    elif block == 'prob':
      model.meta.desireState = [0., 0., 0., .02, 0.]
    elif block == 'model':
      kw['model_valid'] = False
    assert tick(guard, cs, model, 1000, **kw), block


def test_stop_then_resume_with_the_model_still_predicting_the_change_stays_paused():
  guard, cs, model = paused_guard(prob=1.)
  cs.vEgo, cs.standstill = 0., True
  assert tick(guard, cs, model, 1000, actual_curvature=0.)
  assert guard.pause_event == QUIET  # Stopped: never the siren.
  cs.vEgo, cs.standstill = 20., False
  assert tick(guard, cs, model, 1000, actual_curvature=.004)
  model.meta.desireState = [0.] * 8
  assert not tick(guard, cs, model, N * 5, actual_curvature=.004)


def test_reverse_then_drive_with_the_lamp_on_or_the_target_occupied_stays_paused():
  for block in ('lamp', 'occupied'):
    guard, cs, model = paused_guard(command=0.)
    cs.gearShifter, cs.vEgo, cs.standstill = GEAR.reverse, 0., True
    assert tick(guard, cs, model, 500, actual_curvature=0.)
    cs.gearShifter, cs.vEgo, cs.standstill = GEAR.drive, 20., False
    if block == 'lamp':
      cs.leftBlinker = True
    else:
      cs.leftBlindspot = True
    assert tick(guard, cs, model, 2000, actual_curvature=0.), block
    cs.leftBlinker = cs.leftBlindspot = False
    assert tick(guard, cs, model, 99, actual_curvature=0.) if block == 'lamp' else True
    assert not tick(guard, cs, model, N * 5 + 1, actual_curvature=0.)


def test_engagement_edges_never_release():
  guard, cs, model = paused_guard(command=.004)
  for _ in range(20):
    for enabled in (False, True):
      for _ in range(50):
        guard.test_frame += 1
        assert guard.update(enabled, cs, model, model_id=guard.test_frame // 5, bsm_valid=True, actual_curvature=0.)
  assert guard.paused and guard.direction == LEFT


def test_presentation_prompt_then_quiet_and_the_retained_alert_follows():
  guard, cs, model = paused_guard(command=.004)
  cs.steeringPressed = True
  am = AlertManager()

  def show(frame):
    ev = EventsSP()
    if guard.pause_event is not None:
      ev.add(guard.pause_event)
    guard.clear_inactive_alerts(am)
    am.add_many(frame, ev.create_alerts([ET.WARNING], []))
    am.process_alerts(frame, set())
    return am.current_alert

  assert guard.pause_event == PROMPT
  prompt = show(0)
  assert prompt.alert_size == AlertSize.mid and prompt.alert_status == AlertStatus.userPrompt
  tick(guard, cs, model, int(lco.PAUSE_QUIET_TIME / DT) - 10, actual_curvature=0.)
  assert guard.pause_event == PROMPT
  tick(guard, cs, model, 10, actual_curvature=0.)
  assert guard.pause_event == QUIET
  quiet = show(1)  # The prompt's one-second minimum must not outlive the downgrade.
  assert quiet.alert_size == AlertSize.small and quiet.alert_status == AlertStatus.normal
  assert quiet.audible_alert == log.SelfdriveState.AudibleAlert.none
  assert quiet.alert_text_1 == 'Lane change paused' and 'paused' in quiet.alert_text_2
  assert set(EVENTS_SP[QUIET]) == {ET.WARNING}
  guard._release()
  assert show(2).alert_text_1 == ''


def escalated_guard():
  guard, cs, model = paused_guard(prob=.5)  # The model still predicts the change, so nothing releases.
  assert tick(guard, cs, model, 300, actual_curvature=0.)
  assert guard.pause_event == CRITICAL
  return guard, cs, model


def test_genuine_moving_hands_off_pause_still_escalates():
  guard, cs, model = paused_guard(prob=.5)
  assert tick(guard, cs, model, 299)
  assert guard.pause_event == PROMPT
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
  assert guard.pause_event == PROMPT
  guard.clear_inactive_alerts(am)
  ev = EventsSP()
  ev.add(guard.pause_event)
  am.add_many(1001, ev.create_alerts([ET.WARNING], []))
  am.process_alerts(1001, set())
  assert am.current_alert.alert_text_1 == 'Lane change paused'  # No four-second minimum keeps the siren.
  assert tick(guard, cs, model, 1000)
  assert guard.pause_event == QUIET


def test_creep_invalid_speed_gear_and_mads_off_never_escalate():
  for case in ('creep', 'can', 'nan', 'neutral', 'park', 'reverse', 'mads_off'):
    guard, cs, model = paused_guard(prob=.5)
    enabled = True
    if case == 'creep':
      cs.vEgo = lco.ESCALATION_MIN_SPEED - 0.1
    elif case == 'can':
      cs.canValid = False
    elif case == 'nan':
      cs.vEgo = float('nan')
    elif case in ('neutral', 'park', 'reverse'):
      cs.gearShifter = getattr(GEAR, case)
    elif case == 'mads_off':
      enabled = False
    for _ in range(1000):
      guard.test_frame += 1
      assert guard.update(enabled, cs, model, model_id=guard.test_frame // 5, bsm_valid=True), case
      assert guard.pause_event != CRITICAL, case


def test_moving_off_from_a_stop_needs_a_fresh_hands_off_window():
  guard, cs, model = escalated_guard()
  cs.vEgo, cs.standstill = 0., True
  tick(guard, cs, model, 50)
  cs.vEgo, cs.standstill = 25., False
  assert tick(guard, cs, model, 199)
  assert guard.pause_event == QUIET  # Reset at the stop, not merely suspended.
  assert tick(guard, cs, model)
  assert guard.pause_event == CRITICAL


def test_measured_curvature_is_controlsd_s_steering_angle_curvature():
  cp = SimpleNamespace(rotationalInertiaPerMass=2.6, wheelbase=3.45, centerToFront=1.7, tireStiffnessFrontPerMass=90.,
                       tireStiffnessRearPerMass=110., steerRatio=15.2)
  guard = LaneChangeOverride(cp)
  cs = SimpleNamespace(steeringAngleDeg=12., vEgo=15.)
  lp = SimpleNamespace(angleOffsetDeg=1.5, roll=.01, stiffnessFactor=.9, steerRatio=14.8)
  vm = VehicleModel(cp)
  vm.update_params(.9, 14.8)
  expected = -vm.calc_curvature(math.radians(10.5), 15., .01)
  assert guard.measured_curvature(cs, lp, True) == pytest.approx(expected)
  assert guard.measured_curvature(cs, lp, False) is None
  assert LaneChangeOverride().measured_curvature(cs, lp, True) is None  # No CarParams: the driver path is unavailable.
  cs, model = inputs()
  cs.steeringAngleDeg = 0.

  class SM(dict):
    valid = {'modelV2': True, 'modelDataV2SP': True, 'lateralManeuverPlan': True, 'carStateSP': True, 'vehicleParameters': True}
    alive = dict(valid)
    logMonoTime = {'modelV2': 1}

  sm = SM(modelV2=model, carStateSP=SimpleNamespace(bsmValid=True, wheelTouchValid=False, wheelTouched=False),
          modelDataV2SP=SimpleNamespace(laneTurnDirection=custom.ModelDataV2SP.TurnDirection.none),
          lateralManeuverPlan=SimpleNamespace(desiredCurvature=.004),
          vehicleParameters=SimpleNamespace(angleOffsetDeg=0., roll=0., stiffnessFactor=1., steerRatio=15.2))
  mads = SimpleNamespace(enabled_toggle=True, enabled=True)
  with mock.patch.object(guard, 'update', wraps=guard.update) as update:
    guard.update_from_state(False, mads, cs, sm)
  assert update.call_args.kwargs['actual_curvature'] == pytest.approx(0.)
  assert update.call_args.args[6] == .004  # The maneuver plan's command, the one controlsd resumes with.


def test_lane_keeping_plan_tolerates_a_stopped_vehicle_s_filtered_speed():
  cs, model = inputs()
  model.action.desiredCurvature = 0.
  assert lane_keeping_plan(model, -0.0009)
  assert lane_keeping_plan(model, 0.)
  assert not lane_keeping_plan(model, -1.)


# Property tests over randomized 100 Hz input streams.
def random_sequence(rng, frames):
  seq, t = [], 0
  while t < frames:
    run = rng.randint(5, 300)
    speed = rng.choice([0., 0.5, 1.5, 4., 6., 12., 25.])
    cmd = rng.choice([0., .001, .004, -.003])
    regime = {'L': rng.random() < .25, 'R': rng.random() < .15, 'torque': rng.choice([0., .5, -1., 1.5, -3., 3.]),
              'pressed': rng.random() < .4, 'speed': speed, 'standstill': speed == 0. and rng.random() < .9,
              'gear': rng.choice([GEAR.drive] * 10 + [GEAR.neutral, GEAR.park, GEAR.reverse]),
              'bsL': rng.random() < .15, 'bsR': rng.random() < .15, 'bsm': rng.random() < .85, 'canValid': rng.random() < .95,
              'touch': rng.random() < .3, 'rate': rng.choice([0., 3., 20.]), 'model_valid': rng.random() < .9,
              'lc': rng.choice([log.LaneChangeState.off] * 4 + [log.LaneChangeState.laneChangeStarting, log.LaneChangeState.laneChangeFinishing]),
              'direction': rng.choice([LEFT, RIGHT]), 'prob': rng.choice([0., 0., .01, .5, 1.]),
              'turn': rng.random() < .2, 'plan': rng.random() < .3, 'enabled': rng.random() < .8,
              'cmd': cmd, 'actual': rng.choice([cmd, cmd, cmd + .0002, cmd + .002, 0., float('nan')]),
              'released': rng.random() < .3}
    seq += [regime] * run
    t += run
  return seq[:frames]


def agreement(r):
  return (r['model_valid'] and r['lc'] == log.LaneChangeState.off and not r['turn'] and r['prob'] < .02 and r['bsm'] and
          not r['bsL'] and not r['bsR'] and r['canValid'] and math.isfinite(r['speed']) and not r['standstill'] and
          r['gear'] == GEAR.drive and r['speed'] >= lco.DRIVER_AGREEMENT_MIN_SPEED and not r['L'] and not r['R'] and
          math.isfinite(r['actual']) and abs(r['cmd'] - r['actual']) * r['speed'] ** 2 <= lco.MAX_COMMAND_ACCEL_ERROR)


def drive(guard, seq):
  records, model_id, plan = [], 0, {'value': False}
  with mock.patch.object(lco, 'lane_keeping_plan', side_effect=lambda *a, **k: plan['value']):
    for frame, r in enumerate(seq):
      plan['value'] = r['plan']
      if frame % 5 == 0:
        model_id += 1
      pressed = r['pressed'] if not r['released'] else False
      torque = r['torque'] if not r['released'] else 0.
      cs = SimpleNamespace(leftBlinker=r['L'], rightBlinker=r['R'], steeringTorque=torque, steeringPressed=pressed,
                           vEgo=r['speed'], standstill=r['standstill'], gearShifter=r['gear'], canValid=r['canValid'],
                           leftBlindspot=r['bsL'], rightBlindspot=r['bsR'], steeringRateDeg=r['rate'], steeringAngleDeg=0.)
      model = SimpleNamespace(meta=SimpleNamespace(laneChangeState=r['lc'], laneChangeDirection=r['direction'],
                                                   desireState=[0., 0., 0., r['prob'], 0.]),
                              laneLines=[], laneLineProbs=[], action=SimpleNamespace(desiredCurvature=r['cmd']))
      was_paused, direction = guard.paused, guard.direction
      paused = guard.update(r['enabled'], cs, model, r['model_valid'], r['turn'], model_id=model_id, bsm_valid=r['bsm'],
                            wheel_touch=r['touch'], actual_curvature=r['actual'])
      records.append({'frame': frame, 'r': r, 'model_id': model_id, 'was_paused': was_paused, 'paused': paused,
                      'direction': direction, 'event': guard.pause_event, 'off_time': guard.off_time,
                      'released': not pressed and abs(torque) < lco.COUNTER_TORQUE})
  return records


def fresh_streak(records, i, pred):
  """Distinct model publications in the run of frames ending at i on which pred holds."""
  ids, j = set(), i
  while j >= 0 and pred(records[j]):
    ids.add(records[j]['model_id'])
    j -= 1
  return len(ids)


@pytest.mark.parametrize('seed', range(40))
def test_property_every_release_is_measured_with_lamps_off_bsm_valid_and_the_target_clear(seed):
  rng = random.Random(seed)
  records = drive(LaneChangeOverride(), random_sequence(rng, 6000))
  releases = 0
  for i, rec in enumerate(records):
    r = rec['r']
    if not (rec['was_paused'] and not rec['paused']):
      continue
    releases += 1
    occupied = r['bsL'] if rec['direction'] == LEFT else r['bsR']
    assert not r['L'] and not r['R'] and rec['off_time'] >= lco.BLINKER_OFF_TIME and not occupied and r['bsm'], (seed, i)
    assert r['model_valid'] and r['lc'] == log.LaneChangeState.off and not r['turn'] and r['prob'] < .02, (seed, i)
    # Ten fresh publications of agreement (the driver's path) or of a passing lane plan with released hands.
    by_driver = fresh_streak(records, i, lambda w: agreement(w['r'])) >= N
    by_plan = fresh_streak(records, i, lambda w: w['r']['plan'] and w['released'] and w['r']['bsm'] and w['r']['model_valid']) >= lco.PLAN_CLEAR_FRAMES
    assert by_driver or by_plan, (seed, i)
    if not by_plan:
      assert abs(r['cmd'] - r['actual']) * r['speed'] ** 2 <= lco.MAX_COMMAND_ACCEL_ERROR and not r['bsL'] and not r['bsR'], (seed, i)
  # A stale command never releases on age: with a disagreeing command and no lane plan, a pause lasts the stream.
  guard = LaneChangeOverride()
  seq = random_sequence(rng, 4000)
  for r in seq:
    r.update(plan=False, actual=r['cmd'] + .01)
  records = drive(guard, seq)
  if any(rec['paused'] for rec in records):
    first = next(rec['frame'] for rec in records if rec['paused'])
    assert all(rec['paused'] for rec in records[first:]), seed


@pytest.mark.parametrize('seed', range(40))
def test_property_siren_needs_two_seconds_moving_in_drive_with_valid_speed_while_enabled(seed):
  rng = random.Random(seed)
  records = drive(LaneChangeOverride(), random_sequence(rng, 4000))
  for i, rec in enumerate(records):
    if rec['event'] == CRITICAL:
      window = records[max(0, i - lco.HANDS_OFF_SAMPLES + 1):i + 1]
      assert len(window) == lco.HANDS_OFF_SAMPLES, (seed, i)
      assert not rec['r']['L'] and not rec['r']['R'], (seed, i)
      for w in window:
        r = w['r']
        assert r['enabled'] and r['canValid'] and math.isfinite(r['speed']) and r['speed'] >= lco.ESCALATION_MIN_SPEED, (seed, i)
        assert not r['standstill'] and r['gear'] == GEAR.drive, (seed, i)
        assert w['released'] and not r['touch'] and abs(r['rate']) < lco.MANUAL_STEERING_RATE, (seed, i)
