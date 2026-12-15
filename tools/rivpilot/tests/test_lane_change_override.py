from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest

from . import host_env  # noqa: F401
from openpilot.cereal import log, custom
from opendbc.car.structs import car
from openpilot.selfdrive.controls.lib.lane_change_override import LaneChangeOverride, lane_keeping_plan
from openpilot.selfdrive.selfdrived.events import Events, ET, EVENTS
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.sunnypilot.mads.state import StateMachine as MadsStateMachine
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
from openpilot.sunnypilot.selfdrive.controls.controlsd_ext import ControlsExt
from opendbc.car.rivian import ext_controller
from opendbc.car.rivian.values import RivianFlags


def inputs(left=True, curvature=0.):
  cs = SimpleNamespace(steeringRateDeg=0., steeringTorque=0., canValid=True, steeringPressed=False, leftBlindspot=False, rightBlindspot=False,
                       leftBlinker=left, rightBlinker=not left, vEgo=25., standstill=False, gearShifter=car.CarState.GearShifter.drive,
                       steeringAngleDeg=0.)
  x = np.linspace(0., 100., 33)
  centre = 0.5 * curvature * x ** 2
  lines = [SimpleNamespace(x=x.tolist(), y=(centre + offset).tolist()) for offset in (-5.25, -1.75, 1.75, 5.25)]
  meta = SimpleNamespace(laneChangeState=log.LaneChangeState.laneChangeStarting,
                         laneChangeDirection=log.LaneChangeDirection.left if left else log.LaneChangeDirection.right,
                         desireState=[0., 0., 0., 0.5, 0.5])
  model = SimpleNamespace(meta=meta, laneLines=lines, laneLineProbs=[.9]*4,
                          position=SimpleNamespace(x=x.tolist(), y=centre.tolist()),
                          action=SimpleNamespace(desiredCurvature=curvature))
  return cs, model


def tick(guard, cs, model, frames=1, **kw):
  kw.setdefault('bsm_valid', True)
  for _ in range(frames):
    guard.test_frame = getattr(guard, 'test_frame', 0) + 1
    paused = guard.update(True, cs, model, model_id=guard.test_frame // 5, **kw)
  return paused


def settled(cs, model):
  cs.steeringTorque = 0.
  cs.leftBlinker = cs.rightBlinker = False
  model.meta.laneChangeState = log.LaneChangeState.off
  model.meta.desireState = [0.]*8


def test_tap_pauses_without_disengagement_and_resumes_after_one_second_off():
  for left in (True, False):
    guard = LaneChangeOverride()
    cs, model = inputs(left)
    assert not tick(guard, cs, model)
    cs.steeringTorque = -1. if left else 1.
    assert tick(guard, cs, model, 5)
    cs.steeringTorque = 0.
    assert tick(guard, cs, model, 150)
    settled(cs, model)
    assert tick(guard, cs, model, 99)
    assert not tick(guard, cs, model, 5)
    assert guard.direction == log.LaneChangeDirection.none


def test_latched_signal_and_opposite_cancel_stay_paused_through_turn():
  guard = LaneChangeOverride()
  cs, model = inputs()
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)
  settled(cs, model)
  cs.leftBlinker = True
  assert tick(guard, cs, model, 12000)
  cs.leftBlinker, cs.rightBlinker = False, True
  assert tick(guard, cs, model, 260)
  cs.rightBlinker = False
  assert tick(guard, cs, model, 99)
  assert not tick(guard, cs, model, 5)


def test_pending_0004_command_cannot_resume_even_with_clean_position_plan():
  guard = LaneChangeOverride()
  cs, model = inputs()
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)
  settled(cs, model)
  model.action.desiredCurvature = .004
  assert tick(guard, cs, model, 500)
  assert not lane_keeping_plan(model, cs.vEgo)
  model.action.desiredCurvature = 0.
  assert tick(guard, cs, model, 44)
  assert not tick(guard, cs, model, 10)
  assert model.action.desiredCurvature == 0.


def test_no_resume_for_offset_path_turn_desire_blindspot_or_invalid_model():
  for failure in ('path', 'turn', 'bsm', 'invalid', 'missing', 'nan'):
    guard = LaneChangeOverride()
    cs, model = inputs()
    cs.steeringTorque = -1.
    tick(guard, cs, model, 5)
    settled(cs, model)
    kw = {}
    if failure == 'path':
      model.position.y = [1.]*33
    if failure == 'turn':
      kw['turn_desire'] = True
    if failure == 'bsm':
      cs.leftBlindspot = True
    if failure == 'invalid':
      kw['model_valid'] = False
    if failure == 'missing':
      model.laneLines = []
    if failure == 'nan':
      model.position.y[10] = float('nan')
    assert tick(guard, cs, model, 500, **kw)


def test_stale_model_is_not_ten_distinct_clear_frames():
  guard = LaneChangeOverride()
  cs, model = inputs()
  cs.steeringTorque = -1.
  for _ in range(5):
    guard.update(True, cs, model, model_id=0, bsm_valid=True)
  settled(cs, model)
  for _ in range(500):
    assert guard.update(True, cs, model, model_id=1, bsm_valid=True)
  assert guard.clear_frames == 1


def test_curved_lane_can_resume_without_waiting_for_straight_road():
  for curvature in (-.002, .002):
    cs, model = inputs(curvature=curvature)
    assert lane_keeping_plan(model, cs.vEgo)
    model.action.desiredCurvature += .004
    assert not lane_keeping_plan(model, cs.vEgo)


def test_counter_and_strong_same_direction_raw_torque_thresholds():
  for left in (True, False):
    sign = 1 if left else -1
    for trigger in (-1., 2.5):
      guard = LaneChangeOverride()
      cs, model = inputs(left)
      for torque in (1.33, 2.15, 2.49, -.99):
        cs.steeringTorque = torque * sign
        assert not tick(guard, cs, model)
      cs.steeringTorque = 0.
      assert not tick(guard, cs, model, 30)
      cs.steeringTorque = trigger * sign
      assert tick(guard, cs, model, 5)  # steeringPressed remains False.


def test_pause_alert_does_not_disable_either_engagement_state_machine():
  events, events_sp = Events(), EventsSP()
  stock = StateMachine()
  stock.state = log.SelfdriveState.OpenpilotState.enabled
  sd = SimpleNamespace(state_machine=stock, events=events, events_sp=events_sp, enabled=True)
  mads = MadsStateMachine(SimpleNamespace(selfdrive=sd))
  mads.state = custom.ModularAssistiveDrivingSystem.ModularAssistiveDrivingSystemState.enabled
  events.add(log.OnroadEvent.EventName.steerTempUnavailableSilent)
  assert set(EVENTS[log.OnroadEvent.EventName.steerTempUnavailableSilent]) == {ET.WARNING}
  assert stock.update(events) == (True, True)
  assert mads.update() == (True, True)


def test_real_daemon_entrypoint_handles_mads_only_engagement():
  cs, model = inputs()
  cs.steeringTorque = -1.

  class SM(dict):
    valid = {'modelV2': True, 'modelDataV2SP': True, 'lateralManeuverPlan': False, 'carStateSP': True, 'vehicleParameters': False, 'carControlSP': False}
    alive = {'modelV2': True, 'modelDataV2SP': True, 'carStateSP': True, 'vehicleParameters': False, 'carControlSP': False}
    logMonoTime = {'modelV2': 123}

  sm = SM(modelV2=model, carStateSP=SimpleNamespace(bsmValid=True, wheelTouchValid=False, wheelTouched=False), vehicleParameters=None,
          modelDataV2SP=SimpleNamespace(laneTurnDirection=custom.ModelDataV2SP.TurnDirection.none))
  # available is an unused member in the daemon; enabled_toggle is what is
  # published as mads.available and what the real control path consumes.
  mads = SimpleNamespace(enabled_toggle=True, enabled=True, available=False)
  guard = LaneChangeOverride()
  for _ in range(4):
    assert not guard.update_from_state(False, mads, cs, sm)
  assert guard.update_from_state(False, mads, cs, sm)
  ss = custom.SelfdriveStateSP.new_message()
  assert not ss.laneChangePaused  # Append-only field defaults safely on old messages.
  ss.laneChangePaused = guard.paused
  ss.mads.available = ss.mads.active = ss.mads.enabled = True
  sm['selfdriveStateSP'] = ss
  controls = SimpleNamespace(CP=SimpleNamespace(brand='rivian'),
                             blinker_pause_lateral=SimpleNamespace(update=lambda _: False))
  sm['carState'] = cs
  assert not ControlsExt.get_lat_active(controls, sm)
  assert ss.mads.active and ss.mads.enabled
  ss.laneChangePaused = False
  assert ControlsExt.get_lat_active(controls, sm)


def test_disabled_state_releases_both_rivian_actuator_channels():
  for flags in (0, RivianFlags.ANGLE_HARNESS):
    cp = SimpleNamespace(flags=flags, steerRatio=15., wheelbase=3.08, centerToFront=1.54,
                         rotationalInertiaPerMass=2., tireStiffnessFrontPerMass=50., tireStiffnessRearPerMass=50.)
    with mock.patch.object(ext_controller, 'get_safety_CP', return_value=cp):
      controller = ext_controller.ExternalController(cp)
    cs = SimpleNamespace(out=SimpleNamespace(vEgo=20., vEgoRaw=20., aEgo=0., steeringAngleDeg=0.,
                                             steeringRateDeg=0., steeringTorque=0., canValid=True, steeringPressed=False),
                         sccm_wheel_touch=None, hands_on_level=0, eac_status=1, eac_error_code=0,
                         toi_fault=False, toi_active=True)
    actuators = SimpleNamespace(curvature=0.004, torque=0.5)
    controller.update(cs, True, actuators)
    assert controller.angle_active or controller.toi_act_cmd
    # Keep the stale model's nonzero curvature/torque: disabled state must still
    # release angle request and torque request, not merely erase UI desire.
    controller.update(cs, False, actuators)
    assert not controller.angle_active
    assert not controller.toi_act_cmd
    assert controller.torque_cmd == 0
    # Once recovery has accepted a clean plan, resume that plan rather than
    # retaining the aborted curvature in the controller's rate-limiter memory.
    actuators.curvature = actuators.torque = 0.
    controller.update(cs, True, actuators)
    assert controller.torque_cmd == 0
    assert controller.apply_angle_last == 0


def test_firm_starting_nudge_requires_release_before_same_direction_takeover():
  from .test_lane_change import helper, state, START
  for left in (True, False):
    sign = 1 if left else -1
    for torque in (2., 2.5, 3., 4.):
      dh, guard = helper(), LaneChangeOverride()
      cs = state('none')
      _, model = inputs(left)
      model.meta.laneChangeState = log.LaneChangeState.off
      tick(guard, cs, model)
      dh.update(cs, True, 1., bsm_valid=True)
      cs.leftBlinker, cs.rightBlinker = left, not left
      cs.steeringTorque = torque * sign
      for frame in range(20):
        if frame % 5 == 0:
          dh.update(cs, True, 1., bsm_valid=True)
          model.meta.laneChangeState = dh.lane_change_state
          model.meta.laneChangeDirection = dh.lane_change_direction
        assert not tick(guard, cs, model), (left, torque, frame)
      assert dh.lane_change_state == START
      cs.steeringTorque = 1.19 * sign
      assert not tick(guard, cs, model, 29)
      cs.steeringTorque = 4. * sign
      assert not tick(guard, cs, model)  # Interrupted release does not arm takeover.
      cs.steeringTorque = 1.19 * sign
      assert not tick(guard, cs, model, 30)
      cs.steeringTorque = 4. * sign
      assert tick(guard, cs, model)  # Real later same-direction takeover.


def test_opposing_override_needs_five_consecutive_samples_from_start():
  for left in (True, False):
    guard = LaneChangeOverride()
    cs, model = inputs(left)
    sign = 1 if left else -1
    cs.steeringTorque = -1. * sign
    assert not tick(guard, cs, model, 4)
    cs.steeringTorque = -.99 * sign
    assert not tick(guard, cs, model)
    cs.steeringTorque = -4. * sign  # Large opposition must not bypass debounce.
    assert not tick(guard, cs, model, 4)
    assert tick(guard, cs, model)


def test_reengagement_cannot_erase_pending_lane_change_protection():
  guard = LaneChangeOverride()
  cs, model = inputs()
  assert not tick(guard, cs, model)
  model.meta.laneChangeState = log.LaneChangeState.off
  model.action.desiredCurvature = .004
  guard.update(False, cs, model, model_id=1, bsm_valid=True)
  cs.leftBlinker = False
  assert tick(guard, cs, model, 500)  # Previous pulse survives helper cancellation/re-engagement.
  settled(cs, model)
  assert tick(guard, cs, model, 100)  # Clean desire cannot hide stale command.
  model.action.desiredCurvature = 0.
  assert not tick(guard, cs, model, 50)
  # A pulse first observed while disengaged must also be retained.
  guard = LaneChangeOverride()
  cs, model = inputs()
  guard.update(False, cs, model, model_id=0, bsm_valid=True)
  model.meta.laneChangeState = log.LaneChangeState.off
  assert tick(guard, cs, model, 5)


def test_selfdrived_binds_pause_alerts_to_the_lane_change_guard():
  source = Path(__file__).resolve().parents[3] / 'openpilot/selfdrive/selfdrived/selfdrived.py'
  assert 'self.events_sp = EventsSP(self.lane_change_override)' in (line.strip() for line in source.read_text().splitlines())


def pause_alert(events, event):
  from openpilot.sunnypilot.selfdrive.selfdrived.events_base import AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
  names = custom.OnroadEventSP.EventName
  expected = {
    names.laneChangePaused: (AlertStatus.userPrompt, AlertSize.mid, Priority.MID, AudibleAlert.prompt, 100),
    names.laneChangePausedTakeControl: (AlertStatus.critical, AlertSize.full, Priority.HIGHEST, AudibleAlert.warningImmediateSystem, 400),
    names.laneChangePausedQuiet: (AlertStatus.normal, AlertSize.small, Priority.LOW, AudibleAlert.none, 20),
  }
  events.clear()
  events.add(event)
  assert set(events.get_events_mapping()[event]) == {ET.WARNING}
  alert, = events.create_alerts([ET.WARNING], [None] * 6)
  assert (alert.alert_status, alert.alert_size, alert.priority, alert.audible_alert, alert.duration) == expected[event]
  assert alert.visual_alert == VisualAlert.steerRequired and alert.creation_delay == 0.
  return alert


@pytest.mark.parametrize('trigger,reason,instruction', [
  ('countersteer', 'Steering input', 'you have control'),
  ('occupied', 'Blind spot occupied', 'steer manually'),
  ('unavailable', 'Blind-spot data lost', 'steer manually'),
  ('disabled', 'Assist reset', 'steer manually'),
  ('re-enabled', 'Assist reset', 'steer manually'),
  ('strong', 'Strong steering', 'you have control'),
], ids=['countersteer', 'occupied', 'unavailable', 'disabled', 're-enabled', 'strong'])
def test_pause_reason_follows_original_trigger_through_escalation_and_quiet(trigger, reason, instruction):
  guard = LaneChangeOverride()
  events = EventsSP(guard)
  cs, model = inputs()
  if trigger == 'countersteer':
    cs.steeringTorque = -1.
    assert not tick(guard, cs, model, 4)
  elif trigger == 'occupied':
    cs.leftBlindspot = True
  elif trigger == 're-enabled':
    model.meta.laneChangeState = log.LaneChangeState.off
    assert not guard.update(False, cs, model, bsm_valid=True)
    model.meta.laneChangeState = log.LaneChangeState.laneChangeStarting
  elif trigger == 'strong':
    assert not tick(guard, cs, model, 30)
    cs.steeringTorque = 2.5
  assert guard.update(trigger != 'disabled', cs, model, bsm_valid=trigger != 'unavailable')
  prompt = pause_alert(events, guard.pause_event)
  assert prompt.alert_type == 'laneChangePaused/warning'
  assert (prompt.alert_text_1, prompt.alert_text_2) == ('Lane change paused', f'{reason}: {instruction}')

  # A later loss of data or re-engagement must not rewrite the reason.
  cs.leftBlinker = cs.leftBlindspot = False
  cs.steeringTorque = 0.
  assert tick(guard, cs, model, bsm_valid=False)
  assert tick(guard, cs, model, 298)
  assert guard.pause_event == custom.OnroadEventSP.EventName.laneChangePaused
  assert tick(guard, cs, model)
  critical = pause_alert(events, guard.pause_event)
  assert critical.alert_type == 'laneChangePausedTakeControl/warning'
  assert (critical.alert_text_1, critical.alert_text_2) == ('TAKE CONTROL IMMEDIATELY', f'Lane change paused: {reason.lower()}')

  cs.steeringPressed = True
  assert tick(guard, cs, model, 200)
  quiet = pause_alert(events, guard.pause_event)
  assert quiet.alert_type == 'laneChangePausedQuiet/warning'
  assert (quiet.alert_text_1, quiet.alert_text_2) == ('Steering paused: steer manually', f'Paused: {reason.lower()}')
  cs.steeringPressed = False
  settled(cs, model)
  assert not tick(guard, cs, model, 50)
  assert guard.pause_reason is None


def test_pause_alert_fallback_and_presentation():
  names = custom.OnroadEventSP.EventName
  cases = [
    (names.laneChangePaused, 'Lane change paused', 'Steer manually'),
    (names.laneChangePausedTakeControl, 'TAKE CONTROL IMMEDIATELY', 'Lane change paused'),
    (names.laneChangePausedQuiet, 'Steering paused: steer manually', 'Lane change interrupted'),
  ]
  for guard in (None, SimpleNamespace(), SimpleNamespace(pause_reason=None), SimpleNamespace(pause_reason='unknown'), SimpleNamespace(pause_reason=[])):
    events = EventsSP(guard)
    for name, title, detail in cases:
      alert = pause_alert(events, name)
      assert (alert.alert_text_1, alert.alert_text_2) == (title, detail)


@pytest.mark.parametrize('enabled,bsm_valid,expected', [
  (True, False, 'Blind-spot data lost: steer manually'),
  (False, True, 'Blind spot occupied: steer manually'),
], ids=['lost-over-occupied', 'occupied-over-assist'])
def test_pause_reason_blind_spot_precedence(enabled, bsm_valid, expected):
  guard = LaneChangeOverride()
  cs, model = inputs()
  assert not tick(guard, cs, model)
  cs.leftBlindspot = True
  assert guard.update(enabled, cs, model, bsm_valid=bsm_valid)
  assert pause_alert(EventsSP(guard), guard.pause_event).alert_text_2 == expected


def test_pause_reason_is_per_guard_and_prefers_blind_spot_on_simultaneous_triggers():
  first, second = LaneChangeOverride(), LaneChangeOverride()
  a, b = EventsSP(first), EventsSP(second)
  cs, model = inputs()
  cs.steeringTorque = -1.
  assert not tick(first, cs, model, 4)
  cs.leftBlindspot = True
  assert tick(first, cs, model)
  assert tick(second, cs, model, bsm_valid=False)
  assert pause_alert(a, first.pause_event).alert_text_2 == 'Blind spot occupied: steer manually'
  assert pause_alert(b, second.pause_event).alert_text_2 == 'Blind-spot data lost: steer manually'
  assert pause_alert(EventsSP(), first.pause_event).alert_text_2 == 'Steer manually'
  settled(cs, model)
  cs.leftBlindspot = False
  assert not tick(first, cs, model, 105)
  cs, model = inputs(left=False)
  cs.steeringTorque = 1.
  assert tick(first, cs, model, 5)
  assert pause_alert(a, first.pause_event).alert_text_2 == 'Steering input: you have control'


def test_pause_has_distinct_warning_and_take_control_after_three_seconds_off():
  from openpilot.sunnypilot.selfdrive.selfdrived.events import EVENTS_SP
  guard = LaneChangeOverride()
  cs, model = inputs()
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)
  event = custom.OnroadEventSP.EventName.laneChangePaused
  assert guard.pause_event == event
  warning = pause_alert(EventsSP(), event)
  assert warning.alert_text_1 == 'Lane change paused'
  assert warning.alert_text_2 == 'Steer manually'
  settled(cs, model)
  model.action.desiredCurvature = .004
  assert tick(guard, cs, model, 299)
  assert guard.pause_event == event
  assert tick(guard, cs, model)
  escalated = guard.pause_event
  alert = pause_alert(EventsSP(), escalated)
  assert alert.alert_text_1 == 'TAKE CONTROL IMMEDIATELY'
  assert alert.alert_text_2 == 'Lane change paused'
  assert alert.audible_alert == log.SelfdriveState.AudibleAlert.warningImmediateSystem
  for name in (event, escalated):
    assert set(EVENTS_SP[name]) == {ET.WARNING}
    events, events_sp = Events(), EventsSP()
    events_sp.add(name)
    stock = StateMachine()
    stock.state = log.SelfdriveState.OpenpilotState.enabled
    sd = SimpleNamespace(state_machine=stock, events=events, events_sp=events_sp, enabled=True)
    mads = MadsStateMachine(SimpleNamespace(selfdrive=sd))
    mads.state = custom.ModularAssistiveDrivingSystem.ModularAssistiveDrivingSystemState.enabled
    assert stock.update(events) == (True, True)
    assert mads.update() == (True, True)


def test_escalation_uses_pause_age_and_hands_off_not_expired_tap():
  from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
  guard = LaneChangeOverride()
  cs, model = inputs()
  cs.leftBlinker = False
  tick(guard, cs, model, 400)  # The tap already ended; no pause yet.
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)
  normal = custom.OnroadEventSP.EventName.laneChangePaused
  quiet = custom.OnroadEventSP.EventName.laneChangePausedQuiet
  critical = custom.OnroadEventSP.EventName.laneChangePausedTakeControl
  assert guard.pause_event == normal
  assert tick(guard, cs, model, 400)
  assert guard.pause_event == normal  # Active steering never gets a siren.
  cs.steeringTorque = 0.
  cs.steeringPressed = True
  tick(guard, cs, model, 300)
  assert guard.pause_event == quiet
  cs.steeringPressed = False
  tick(guard, cs, model, 199)
  assert guard.pause_event == quiet
  tick(guard, cs, model)
  assert guard.pause_event == critical
  am, ev = AlertManager(), EventsSP()
  ev.add(critical)
  am.add_many(1000, ev.create_alerts([ET.WARNING], []))
  am.process_alerts(1000, set())
  assert am.current_alert.alert_text_1 == 'TAKE CONTROL IMMEDIATELY'
  cs.steeringTorque = 1.
  tick(guard, cs, model)
  guard.clear_inactive_alerts(am)
  ev = EventsSP()
  ev.add(guard.pause_event)
  am.add_many(1001, ev.create_alerts([ET.WARNING], []))
  am.process_alerts(1001, set())
  assert am.current_alert.alert_text_1 == 'Steering paused: steer manually'  # No retained four-second siren; the quiet form after 5 s.


def test_desire_probability_without_our_pulse_never_creates_a_pause():
  guard = LaneChangeOverride()
  cs, model = inputs()
  model.meta.laneChangeState = log.LaneChangeState.off
  model.meta.laneChangeDirection = log.LaneChangeDirection.none
  model.action.desiredCurvature = .004
  for i in range(200):
    assert not guard.update(False, cs, model, model_id=i)
  assert not tick(guard, cs, model)  # No helper pulse was ever observed.
  assert guard.direction == log.LaneChangeDirection.none


def test_settled_offset_recovers_but_lane_crossing_motion_and_straddling_do_not():
  cs, model = inputs()
  model.position.y = [.4] * 33
  assert lane_keeping_plan(model, cs.vEgo)
  guard = LaneChangeOverride()
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)
  settled(cs, model)
  assert not tick(guard, cs, model, 110)
  assert guard.pause_event is None  # Normal recovery prevents escalation.
  model.position.y = (.4 + np.asarray(model.position.x) * .02).tolist()
  assert not lane_keeping_plan(model, cs.vEgo)  # Still moving sideways.
  cs, model = inputs()
  for line in model.laneLines:
    line.y = (np.asarray(line.y) + 1.).tolist()
  model.position.y = [1.] * 33
  assert not lane_keeping_plan(model, cs.vEgo)  # Vehicle overlaps the lane boundary.


def test_completed_unpaused_maneuver_releases_guard_before_curve_or_bsm():
  guard = LaneChangeOverride()
  cs, model = inputs()
  assert not tick(guard, cs, model, 35)
  assert guard.takeover_armed
  settled(cs, model)
  model.action.desiredCurvature = .004  # Strict pause recovery would reject this.
  cs.steeringTorque = 3.
  cs.leftBlindspot = True
  assert not tick(guard, cs, model, 200, bsm_valid=False)
  assert guard.direction == log.LaneChangeDirection.none
  assert not guard.takeover_armed
  assert guard.release_samples == guard.counter_samples == 0
  cs.leftBlindspot = False
  model.meta.laneChangeState = log.LaneChangeState.laneChangeStarting
  assert not tick(guard, cs, model)
  assert not guard.takeover_armed  # A new initiating nudge gets a new release latch.
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)


def test_light_torque_manual_turn_unwind_never_escalates():
  guard = LaneChangeOverride()
  cs, model = inputs()
  cs.steeringTorque = -1.
  assert tick(guard, cs, model, 5)
  settled(cs, model)
  model.action.desiredCurvature = .004  # Keep pause active during the unwind.
  cs.steeringTorque = .99
  cs.steeringRateDeg = 165.
  assert tick(guard, cs, model, 500)
  assert guard.pause_event == custom.OnroadEventSP.EventName.laneChangePausedQuiet  # The small persistent form after 5 s.
  # Touch covers pauses in wheel motion; stale/unavailable touch falls back to rate/torque.
  cs.steeringRateDeg = 0.
  assert tick(guard, cs, model, 500, wheel_touch=True)
  assert guard.pause_event == custom.OnroadEventSP.EventName.laneChangePausedQuiet
  assert tick(guard, cs, model, 199, wheel_touch=False)
  assert guard.pause_event == custom.OnroadEventSP.EventName.laneChangePausedQuiet
  assert tick(guard, cs, model, wheel_touch=False)
  assert guard.pause_event == custom.OnroadEventSP.EventName.laneChangePausedTakeControl
  # Resting hands must not prevent recovery once override torque and plan settle.
  model.action.desiredCurvature = 0.
  cs.steeringTorque = 0.
  assert not tick(guard, cs, model, 60, wheel_touch=True)
  assert guard.pause_event is None


@pytest.mark.parametrize("left", [True, False], ids=["left", "right"])
@pytest.mark.parametrize("trigger", ["none", "counter", "turning", "bsm", "queue"])
def test_finished_lane_change_releases_guard_during_held_signal_turn(left, trigger):
  from .test_lane_change import helper, state, START, OFF
  from openpilot.common.constants import CV

  dh, guard = helper(), LaneChangeOverride()
  cs = state('none', speed=21 * CV.MPH_TO_MS)
  _, model = inputs(left)

  def advance(frames, probability):
    model.meta.desireState = [0., 0., 0., probability, 0.]
    for _ in range(frames):
      frame = getattr(guard, 'test_frame', 0)
      if frame % 5 == 0:
        dh.update(cs, True, probability, bsm_valid=True)
        model.meta.laneChangeState = dh.lane_change_state
        model.meta.laneChangeDirection = dh.lane_change_direction
      assert not tick(guard, cs, model, turn_desire=dh.lane_turn_direction != custom.ModelDataV2SP.TurnDirection.none)

  advance(5, 1.)
  cs.leftBlinker, cs.rightBlinker = left, not left
  sign = 1 if left else -1
  advance(5, 1.)
  cs.steeringTorque = 2.6 * sign
  advance(10, 1.)
  assert dh.lane_change_state == START
  assert guard.direction != log.LaneChangeDirection.none
  cs.steeringTorque = 0.
  advance(35, 1.)
  assert guard.takeover_armed

  # Slow before the model's lane-change probability settles; keep the signal.
  cs.vEgo = 12 * CV.MPH_TO_MS
  advance(5, 1.)
  assert dh.lane_change_state == OFF
  assert dh.lane_turn_direction != custom.ModelDataV2SP.TurnDirection.none
  assert guard.direction != log.LaneChangeDirection.none
  # Unmarked turn geometry cannot satisfy paused-maneuver recovery.
  model.laneLineProbs = [0.] * 4
  # The instant 1.0 -> 0.0 step matches the model under a turn pulse:
  # on recorded drives it drops to 0.000 one model frame after turn desire starts.
  advance(6, 0.)  # Stop between helper updates, on a 100 Hz guard-only tick.
  assert guard.direction == log.LaneChangeDirection.none
  assert not guard.takeover_armed

  if trigger == "queue":
    cs.vEgo = 0.
    advance(300, 0.)
  cs.steeringTorque = {"none": 0., "counter": -1.2, "turning": 2.6, "bsm": 0., "queue": -1.1}[trigger] * sign
  # carState BSM can reach selfdrived up to one model frame before the helper's
  # updated turn direction. Exercise that guard tick before the helper sees BSM.
  assert guard.test_frame % 5 != 0
  cs.leftBlindspot = trigger == "bsm" and left
  cs.rightBlindspot = trigger == "bsm" and not left
  advance(6, 0.)  # Includes the queue's single 60 ms counter-torque blip.
  cs.steeringTorque = 0.
  advance(3100, 0.)  # Held signal, including turn-desire repulse frames.
  assert guard.pause_event is None
  assert guard.direction == log.LaneChangeDirection.none


@pytest.mark.parametrize("left", [True, False], ids=["left", "right"])
@pytest.mark.parametrize("trigger", ["counter", "bsm"])
def test_active_lane_change_still_pauses_above_twenty_mph(left, trigger):
  from openpilot.common.constants import CV

  guard = LaneChangeOverride()
  cs, model = inputs(left)
  cs.vEgo = 21 * CV.MPH_TO_MS
  assert not tick(guard, cs, model, 35)
  cs.steeringTorque = (-1.2 if left else 1.2) if trigger == "counter" else 0.
  cs.leftBlindspot = trigger == "bsm" and left
  cs.rightBlindspot = trigger == "bsm" and not left
  assert tick(guard, cs, model, 5)
  assert guard.direction != log.LaneChangeDirection.none
