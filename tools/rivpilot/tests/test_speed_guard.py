"""Build 4 workstream B: the final-limiter explanation, the no-silent-slowdown guard and the closed arbiter paths.

Motivating case (private drive report, 2026-12-09, route 00000038, I-25 23:15:42-23:16:46, reproduced synthetically here
without any personal data): 64 s of weak model braking (mean -0.13 m/s^2) on a straight, empty motorway took the truck
from 61.9 to 42.3 mph against an 80 mph selection; the model's plan never reached a stop and nothing announced it.
With no control map on the device the arbiter kept the model throughout (UNKNOWN trusts the model).

Pure-logic cases drive `SpeedGuard` and `SpeedArbiter` directly; planner cases drive the real planner, SubMaster,
switching, final selection and publication through `ClosedLoop` (deterministic MPC, ideal acceleration integration).
These are planner regressions, not road validation.
"""
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest

from . import host_env  # noqa: F401
from .test_combined_r12 import ClosedLoop, arb, custom
from .test_combined_r10 import road_evidence
from .test_combined_speed import inputs as arbiter_inputs, run, UNKNOWN, AHEAD, CLEAR, EXCLUDED
from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.selfdrive.controls.lib.longitudinal_planner import MODEL_SWITCH_JERK
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import speed_guard as sg
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import Backing
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC, _publication_fields, _stop_at, _model_go

MPH = CV.MPH_TO_MS
DT = arb.PLANNER_DT
FRAMES_5S = round(sg.DEFICIT_S / DT)
Reason = sg.Reason


# --- the guard, pure ------------------------------------------------------------------------------------------------------

def guard_inputs(**kw):
  base = {'long_active': True, 'v_ego': 27., 'a_ego': 0., 'base_target': 35.8, 'base_source': 'cruise', 'a_final': -.13, 'model_in': True,
          'backing': Backing.REQUEST, 'combined_active': True, 'mpc_lead': False, 'lead_guard': False}
  base.update(kw)
  return sg.GuardInputs(**base)


def drive(guard, frames, **kw):
  out = None
  for _ in range(frames):
    out = guard.update(guard_inputs(**kw))
  return out


def test_guard_is_idle_without_a_deficit_or_without_longitudinal_control():
  g = sg.SpeedGuard()
  assert drive(g, 300, v_ego=35.).state is sg.State.IDLE
  assert drive(g, 300, long_active=False).state is sg.State.IDLE
  assert drive(g, 300, base_target=0.).state is sg.State.IDLE
  assert drive(g, 300, base_target=float('nan')).state is sg.State.IDLE
  assert not g.output.recover and not g.output.alert


def test_unexplained_deficit_restores_cruise_authority_after_more_than_five_seconds():
  g = sg.SpeedGuard()
  for frame in range(1, FRAMES_5S + 1):
    out = g.update(guard_inputs())
    assert out.state is sg.State.WATCHING and not out.recover and not out.alert, frame
    assert out.deficit == pytest.approx(35.8 - 27.) and out.deficit_s == pytest.approx(frame * DT)
  out = g.update(guard_inputs())  # the first frame past 5 s
  assert out.state is sg.State.RECOVERING and out.recover and out.recovery and not out.alert and out.episodes == 1
  assert out.reasons == ()


@pytest.mark.parametrize('reason,kw', [
  (Reason.LEAD_CONSTRAINT, {'lead_guard': True}),
  (Reason.LEAD_CONSTRAINT, {'mpc_lead': True}),
  (Reason.LEAD_CONSTRAINT, {'lead_stopped_close': True}),
  (Reason.LEAD_CONSTRAINT, {'backing': Backing.LEAD}),
  (Reason.CURVE_CAP, {'curve_offset': -.1}),
  (Reason.CURVE_CAP, {'base_source': 'curveSpeed'}),
  (Reason.CURVE_CAP, {'base_source': 'sccVision'}),
  (Reason.CURVE_CAP, {'turn_accel_limit': .1}),
  (Reason.IDENTIFIED_CONTROL, {'backing': Backing.CONTROL}),
  (Reason.DRIVER_ACTION, {'gas_pressed': True}),
  (Reason.DRIVER_ACTION, {'brake_pressed': True}),
  (Reason.DRIVER_ACTION, {'override': True}),
  (Reason.FORCED_SLOWDOWN, {'force_decel': True}),
  (Reason.DEGRADED_INPUTS, {'inputs_healthy': False}),
  (Reason.CREDIBLE_STOP, {'backing': Backing.STRICT_STOP}),
  (Reason.CREDIBLE_STOP, {'backing': Backing.HARD}),
  (Reason.CREDIBLE_STOP, {'backing': Backing.DEVELOPING}),
  (Reason.HOLD, {'hold_stop': True}),
  (Reason.STANDSTILL, {'v_ego': 0., 'standstill': True}),
  (Reason.ACTUATOR_SATURATION, {'a_final': .6, 'a_ego': 0.}),
  (Reason.BOUNDED_RECOVERY, {'recovering_ramp': True, 'a_final': .05}),
])
def test_each_evidence_backed_reason_explains_the_deficit(reason, kw):
  g = sg.SpeedGuard()
  for _ in range(4 * FRAMES_5S):
    out = g.update(guard_inputs(**kw))
    assert not out.recover and not out.alert
  assert reason in out.reasons
  assert out.state in (sg.State.EXPLAINED, sg.State.IDLE)
  if reason is Reason.ACTUATOR_SATURATION:
    # the planner is accelerating and the truck is not delivering: not the planner's doing, but only after 2 s of it
    g = sg.SpeedGuard()
    for frame in range(round(sg.SATURATION_S / DT) - 1):
      assert Reason.ACTUATOR_SATURATION not in g.update(guard_inputs(**kw)).reasons, frame


def test_limit_transition_explains_slowing_to_a_lowered_target_for_five_seconds():
  g = sg.SpeedGuard()
  drive(g, 10, base_target=35.8, v_ego=35.8)
  for frame in range(round(sg.LIMIT_TRANSITION_S / DT)):
    out = g.update(guard_inputs(base_target=25., v_ego=30., a_final=-1.))
    assert Reason.LIMIT_TRANSITION in out.reasons, frame
  assert Reason.LIMIT_TRANSITION not in g.update(guard_inputs(base_target=25., v_ego=30., a_final=-1.)).reasons


@pytest.mark.parametrize('backing', [Backing.REQUEST, Backing.RETAINED, Backing.NONE])
def test_model_controls_asking_and_reason_none_are_not_reasons(backing):
  g = sg.SpeedGuard()
  out = drive(g, FRAMES_5S + 1, backing=backing, model_in=backing is not Backing.NONE)
  assert out.reasons == () and out.recover and out.state is sg.State.RECOVERING


def test_without_the_arbiter_the_guard_alerts_with_one_chime_per_episode():
  # Autospeed (combined off): nothing can restore cruise authority, so the driver is told, once per episode
  g = sg.SpeedGuard()
  chimes = 0
  for frame in range(1, 400):
    out = g.update(guard_inputs(combined_active=False))
    assert out.alert == (frame > FRAMES_5S) and not out.recover and not out.recovery, frame
    chimes += out.chime
    if out.alert:
      assert out.state is sg.State.ALERTING
  assert chimes == round(sg.CHIME_S / DT) and out.episodes == 1
  # resolved within 1 mph of the target: the alert clears; a later deficit is a new episode with its own chime
  out = drive(g, 5, combined_active=False, v_ego=35.8 - .9 * MPH)
  assert out.state is sg.State.IDLE and not out.alert and not out.chime
  chimes = 0
  for _ in range(400):
    out = g.update(guard_inputs(combined_active=False))
    chimes += out.chime
  assert out.alert and chimes == round(sg.CHIME_S / DT) and out.episodes == 2


def test_degraded_inputs_prevent_recovery_so_the_guard_only_explains():
  g = sg.SpeedGuard()
  out = drive(g, 3 * FRAMES_5S, inputs_healthy=False)
  assert not out.recover and not out.alert and Reason.DEGRADED_INPUTS in out.reasons


def test_recovery_that_makes_no_progress_escalates_to_the_alert_and_progress_does_not():
  g = sg.SpeedGuard()
  out = drive(g, FRAMES_5S + 1)
  assert out.recover and not out.alert
  for frame in range(round(sg.RECOVERY_ALERT_S / DT)):
    out = g.update(guard_inputs(backing=Backing.NONE, model_in=False, a_final=.1))  # cruise has it, but no progress
    assert not out.alert, frame
  out = g.update(guard_inputs(backing=Backing.NONE, model_in=False, a_final=.1))
  assert out.alert and out.chime and out.recover and out.state is sg.State.ALERTING and out.episodes == 1
  # with progress (the planner accelerating) no alert is raised during recovery
  g = sg.SpeedGuard()
  drive(g, FRAMES_5S + 1)
  v = 27.
  for _ in range(600):
    v += .6 * DT
    out = g.update(guard_inputs(backing=Backing.NONE, model_in=False, a_final=.6, a_ego=.6, v_ego=v))
    assert not out.alert
  assert out.state is sg.State.IDLE and not out.recovery


def test_a_flickering_reason_neither_clears_the_alert_nor_restarts_the_chime():
  g = sg.SpeedGuard()
  drive(g, FRAMES_5S + 40, combined_active=False)
  assert g.output.alert and not g.output.chime
  out = g.update(guard_inputs(combined_active=False, lead_guard=True))  # one frame of a track
  assert out.alert and not out.chime
  out = drive(g, 10, combined_active=False)
  assert out.alert and not out.chime
  # a full second of explanation ends the episode without a new chime
  out = drive(g, round(sg.EXPLAINED_RESET_S / DT), combined_active=False, lead_guard=True)
  assert not out.alert and out.state is sg.State.EXPLAINED
  out = drive(g, 5, combined_active=False, lead_guard=True)
  assert not out.alert


def test_progress_allowance_after_engage_is_bounded():
  g = sg.SpeedGuard()
  out = g.update(guard_inputs(v_ego=25.8, a_final=.5, a_ego=.5))  # engage 10 m/s below the target: 30 s of allowance at 0.3 m/s^2
  assert out.allowance_remaining == pytest.approx(sg.ALLOWANCE_MAX_S - DT)
  # accelerating frames are excused while the allowance lasts, even though the (synthetic) speed does not rise
  for _ in range(round(sg.ALLOWANCE_MAX_S / DT) - 1):
    out = g.update(guard_inputs(v_ego=25.8, a_final=.5, a_ego=.5))
    assert Reason.PROGRESS_ALLOWANCE in out.reasons and not out.recover
  assert out.allowance_remaining == pytest.approx(0.)
  for _ in range(FRAMES_5S + 1):
    out = g.update(guard_inputs(v_ego=25.8, a_final=.5, a_ego=.5))
  assert out.recover and Reason.PROGRESS_ALLOWANCE not in out.reasons


def test_target_increase_restarts_the_allowance_and_a_small_deficit_gets_the_minimum():
  g = sg.SpeedGuard()
  drive(g, 3 * FRAMES_5S, v_ego=35.8)  # at the target: allowance idle
  out = g.update(guard_inputs(v_ego=35.8, base_target=36.8, a_final=.4))  # +1 m/s (2.2 mph) selection: the minimum allowance
  assert out.allowance_remaining == pytest.approx(sg.ALLOWANCE_MIN_S - DT)
  out = g.update(guard_inputs(v_ego=35.8, base_target=45., a_final=.4))  # a larger increase: proportional
  assert out.allowance_remaining == pytest.approx(min(sg.ALLOWANCE_MAX_S, (45. - 35.8) / sg.ALLOWANCE_RAMP_ACCEL) - DT)


def test_confirmed_go_without_motion_times_out_to_the_alert_once():
  g = sg.SpeedGuard()
  chimes = 0
  for frame in range(1, 200):
    out = g.update(guard_inputs(v_ego=0., standstill=True, go=True, model_in=True, backing=Backing.STANDSTILL, a_final=0.))
    assert out.alert == (frame * DT > sg.NO_MOTION_S), frame
    chimes += out.chime
    assert out.no_motion_s == pytest.approx(frame * DT)
  assert out.state is sg.State.NO_MOTION and chimes == round(sg.CHIME_S / DT) and out.episodes == 1
  out = g.update(guard_inputs(v_ego=2., go=False, backing=Backing.NONE, model_in=False))
  assert not out.alert and out.no_motion_s == 0.


@pytest.mark.parametrize('kw', [{'lead_stopped_close': True}, {'hold_stop': True}, {'gas_pressed': True}, {'go': False}])
def test_no_motion_timeout_does_not_run_with_a_blocked_or_unconfirmed_departure(kw):
  g = sg.SpeedGuard()
  base = {'v_ego': 0., 'standstill': True, 'go': True, 'backing': Backing.STANDSTILL, 'a_final': 0.}
  base.update(kw)
  out = drive(g, 300, **base)
  assert not out.alert and out.no_motion_s == 0.


def test_uncertain_stop_is_visible_and_never_overridden():
  g = sg.SpeedGuard()
  out = drive(g, 3 * FRAMES_5S, backing=Backing.STRICT_STOP, uncorroborated_stop=True, a_final=-1.)
  assert out.uncertain_stop and Reason.CREDIBLE_STOP in out.reasons and not out.recover and not out.alert
  assert not drive(g, 1, backing=Backing.NONE, model_in=False, uncorroborated_stop=True).uncertain_stop


def test_recovery_hold_refuses_readmission_for_a_bounded_time_then_releases():
  g = sg.SpeedGuard()
  drive(g, FRAMES_5S + 1)
  assert g.output.recover
  out = drive(g, 1, v_ego=35.8, backing=Backing.NONE, model_in=False)  # resolved
  assert out.state is sg.State.IDLE and out.recover and not out.recovery
  for frame in range(round(sg.RECOVERY_HOLD_S / DT) - 2):
    assert g.update(guard_inputs(v_ego=35.8, backing=Backing.NONE, model_in=False)).recover, frame
  assert not g.update(guard_inputs(v_ego=35.8, backing=Backing.NONE, model_in=False)).recover


def test_a_pending_unbacked_request_keeps_the_refusal_until_it_ends():
  # the I-25 model kept asking for its weak slowdown for a minute: readmitting it after the hold would saw-tooth the speed
  g = sg.SpeedGuard()
  drive(g, FRAMES_5S + 1)
  out = drive(g, 1, v_ego=35.8, backing=Backing.NONE, model_in=False, request_pending=True)
  assert out.state is sg.State.IDLE and out.recover
  out = drive(g, 3 * round(sg.RECOVERY_HOLD_S / DT), v_ego=35.8, backing=Backing.NONE, model_in=False, request_pending=True)
  assert out.recover  # still refused: the request never ended
  out = drive(g, round(sg.RECOVERY_HOLD_S / DT) - 1, v_ego=35.8, backing=Backing.NONE, model_in=False)
  assert out.recover
  assert not drive(g, 1, v_ego=35.8, backing=Backing.NONE, model_in=False).recover  # the hold after the request ended


@pytest.mark.parametrize('kw', [{'gas_pressed': True}, {'brake_pressed': True}, {'long_active': False}])
def test_driver_action_or_disengagement_ends_the_episode_and_the_refusal(kw):
  g = sg.SpeedGuard()
  drive(g, FRAMES_5S + 1)
  assert g.output.recover
  out = g.update(guard_inputs(**kw))
  assert not out.recover and not out.recovery and not out.alert


# --- the closed arbiter paths, pure --------------------------------------------------------------------------------------

def test_reason_none_retention_is_bounded():
  # :450 before: the model kept the speed with reason none until the strict reset proof, which a recovering tail never gives
  a = arb.SpeedArbiter()
  assert run(a, arbiter_inputs(accel=-0.8), arb.ENTER_CONFIRM_FRAMES).model_controls_speed
  quiet = replace(arbiter_inputs(accel=0.), plan_tail_max=24., plan_v_end=24.)  # +2 m/s recovering tail
  for frame in range(arb.NO_REASON_FRAMES - 1):
    out = a.update(quiet)
    assert out.model_controls_speed and out.reason is arb.Reason.NONE and out.backing is Backing.RETAINED, frame
  out = a.update(quiet)
  assert not out.model_controls_speed and out.backing is Backing.NONE
  assert not run(a, quiet, 200).model_controls_speed  # no request, no re-admission
  assert run(a, arbiter_inputs(accel=-0.8), arb.ENTER_CONFIRM_FRAMES).model_controls_speed  # a new ask re-enters as before


def test_a_demonstrably_settled_lower_speed_under_clear_is_handed_back_within_the_bound():
  # :243 before: an admitted brake survived a clear map indefinitely while its plan settled at a lower speed (48 in a 65)
  a = arb.SpeedArbiter()
  assert run(a, arbiter_inputs(settled=True, v_ego=21.5, accel=-0.8), arb.ENTER_CONFIRM_FRAMES).model_controls_speed
  clear = arbiter_inputs(settled=True, v_ego=21.5, accel=-0.8, evidence=CLEAR)
  assert run(a, clear, arb.NO_REASON_FRAMES - 1).model_controls_speed
  assert not a.update(clear).model_controls_speed


def test_motorway_authority_the_gate_would_not_admit_is_handed_back_after_the_bound():
  # :434 before: existing ambiguous authority survived a motorway transition for as long as the model kept braking
  a = arb.SpeedArbiter()
  surface = arbiter_inputs(v_ego=25., accel=-0.4, evidence=CLEAR)
  assert a.update(surface).model_controls_speed  # ambiguous: admitted at once on a surface road
  motorway = replace(surface, motorway=True)
  for frame in range(arb.NO_REASON_FRAMES - 1):
    out = a.update(motorway)
    assert out.model_controls_speed and out.reason is arb.Reason.NONE, frame
  out = a.update(motorway)
  assert not out.model_controls_speed
  out = run(a, motorway, 100)
  assert not out.model_controls_speed and out.suppressed  # and the motorway gate keeps refusing the ambiguous request
  # the credible motorway admissions are unchanged: sustained firm braking still comes in
  firm = replace(motorway, model_accel=-1.2)
  assert run(a, firm, arb.MOTORWAY_BRAKE_FRAMES).model_controls_speed


@pytest.mark.parametrize('evidence', [CLEAR, EXCLUDED])
def test_ambiguous_weak_admission_on_clear_is_provisional_and_then_inhibited(evidence):
  # :209 before: a weak negative action with an unsettled plan kept the model for as long as it lasted
  a = arb.SpeedArbiter()
  weak = arbiter_inputs(v_ego=27., accel=-0.2, evidence=evidence)
  out = a.update(weak)
  assert out.model_controls_speed and out.backing is Backing.REQUEST  # admission timing unchanged: the first frame
  for frame in range(arb.AMBIGUOUS_CLEAR_FRAMES - 1):
    assert a.update(weak).model_controls_speed, frame
  assert not a.update(weak).model_controls_speed
  out = run(a, weak, 200)
  assert not out.model_controls_speed and not out.asking and a.ambiguous_inhibited  # the same weak action is refused now
  # a real ask lifts the inhibition and enters at once (ambiguous braking is still admitted immediately)
  out = a.update(arbiter_inputs(v_ego=27., accel=-0.8, evidence=evidence))
  assert out.model_controls_speed and not a.ambiguous_inhibited


@pytest.mark.parametrize('lift', ['strict', 'unknown', 'control', 'lead', 'crawl'])
def test_ambiguous_inhibition_is_lifted_by_evidence(lift):
  a = arb.SpeedArbiter()
  weak = arbiter_inputs(v_ego=27., accel=-0.2, evidence=CLEAR)
  run(a, weak, arb.AMBIGUOUS_CLEAR_FRAMES + 5)
  assert a.ambiguous_inhibited and not a.model_controls_speed
  if lift == 'strict':
    out = a.update(arbiter_inputs(v_ego=27., accel=-0.2, evidence=CLEAR, plan_v_min=0.))
    assert out.model_controls_speed and out.backing is Backing.STRICT_STOP
  elif lift == 'unknown':
    assert a.update(arbiter_inputs(v_ego=27., accel=-0.2, evidence=UNKNOWN)).model_controls_speed
  elif lift == 'control':
    assert a.update(arbiter_inputs(v_ego=27., accel=-0.2, evidence=AHEAD, kind='signal', distance=200.)).model_controls_speed
  elif lift == 'lead':
    assert a.update(replace(weak, lead_reason=True)).model_controls_speed
  else:
    a.update(arbiter_inputs(v_ego=1., accel=-0.2, evidence=CLEAR))
  assert not a.ambiguous_inhibited


def test_guard_recovery_refuses_non_credible_authority_and_admits_credible_evidence():
  a = arb.SpeedArbiter()
  weak = arbiter_inputs(v_ego=27., accel=-0.4, evidence=UNKNOWN)
  assert run(a, weak, 20).model_controls_speed
  recover = replace(weak, guard_recover=True)
  out = a.update(recover)
  assert not out.model_controls_speed and out.guard_refused and out.backing is Backing.NONE
  assert not run(a, recover, 100).model_controls_speed  # not re-admitted while the guard holds cruise
  for credible, kw in [('strict', {'plan_v_min': 0.}), ('should_stop', {'should_stop': True}), ('hard', {'accel': -3.}), ('fcw', {'fcw': True}),
                       ('control', {'evidence': AHEAD, 'kind': 'signal', 'distance': 200.}), ('standstill', {'v_ego': 0., 'standstill': True})]:
    a = arb.SpeedArbiter()
    run(a, recover, 5)
    out = a.update(replace(arbiter_inputs(**{'v_ego': 27., 'accel': -0.4, 'evidence': UNKNOWN, **kw}), guard_recover=True))
    assert out.model_controls_speed and out.credible, credible
  a = arb.SpeedArbiter()
  run(a, recover, 5)
  out = a.update(replace(weak, guard_recover=True, lead_reason=True))
  assert out.model_controls_speed and out.backing is Backing.LEAD


def test_backing_classification():
  cases = [
    (arbiter_inputs(accel=-3.), Backing.HARD),
    (arbiter_inputs(fcw=True), Backing.HARD),
    (arbiter_inputs(v_ego=0., standstill=True, should_stop=True, plan_v_min=0.), Backing.STANDSTILL),
    (arbiter_inputs(accel=-0.4, plan_v_min=0.), Backing.STRICT_STOP),
    (arbiter_inputs(accel=-0.4, should_stop=True), Backing.STRICT_STOP),
    (arbiter_inputs(accel=-0.4, evidence=AHEAD, kind='signal', distance=200.), Backing.CONTROL),
    (replace(arbiter_inputs(accel=-0.4), lead_reason=True), Backing.LEAD),
    (replace(arbiter_inputs(v_ego=27., accel=-0.4, plan_v_min=18.), plan_end_accel=-.8), Backing.DEVELOPING),
    (arbiter_inputs(v_ego=27., accel=-0.4, plan_v_min=18.), Backing.REQUEST),  # slowing ask with a flat tail: not developing
    (arbiter_inputs(accel=-0.4), Backing.REQUEST),
    (arbiter_inputs(accel=-0.8, settled=True, evidence=CLEAR), Backing.RETAINED),  # the gate does not honour it
    (arbiter_inputs(long_active=False), Backing.NONE),
  ]
  for inp, expected in cases:
    assert arb.backing_of(inp) is expected, (inp, expected)
  assert Backing.REQUEST not in arb.CREDIBLE and Backing.RETAINED not in arb.CREDIBLE and Backing.DEVELOPING in arb.CREDIBLE


def test_developing_stop_backing_is_bounded_to_one_horizon():
  a = arb.SpeedArbiter()
  developing = replace(arbiter_inputs(v_ego=27., accel=-0.4, plan_v_min=18.), plan_end_accel=-.8)
  for frame in range(arb.DEVELOPING_STOP_FRAMES + 1):  # the entry frame and one horizon
    out = a.update(developing)
    assert out.model_controls_speed and out.backing is Backing.DEVELOPING, frame
  out = a.update(developing)
  assert out.model_controls_speed and out.backing is Backing.REQUEST  # still in (an ask), no longer credible
  recover = replace(developing, guard_recover=True)
  assert not a.update(recover).model_controls_speed
  strict = replace(recover, plan_v_min=0.)
  out = a.update(strict)
  assert out.model_controls_speed and out.backing is Backing.STRICT_STOP  # strict evidence is credible whatever the count


@pytest.mark.parametrize('evidence', [UNKNOWN, AHEAD, CLEAR, EXCLUDED])
@pytest.mark.parametrize('case,frames', [('should_stop', 0), ('plan', 0), ('kinematic', 0), ('hard', 0), ('fcw', 0),
                                         ('ambiguous_firm', 0), ('ambiguous_weak', 0), ('slowing_settled', None)])
def test_braking_admission_timing_is_unchanged(evidence, case, frames):
  """The frame on which each kind of request enters, as before the closures: stops and ambiguous braking at once in
  every map state; an ask with a settled plan after ENTER_CONFIRM_FRAMES where the map allows it, refused on CLEAR."""
  kw = {'v_ego': 25., 'evidence': evidence, 'kind': 'signal' if evidence is AHEAD else '', 'distance': 200. if evidence is AHEAD else 0.}
  if case == 'should_stop':
    kw.update(accel=-0.3, should_stop=True)
  elif case == 'plan':
    kw.update(accel=-0.3, plan_v_min=0.5)
  elif case == 'kinematic':
    kw.update(accel=-1.0, plan_x_end=400.)
  elif case == 'hard':
    kw.update(accel=-2.5)
  elif case == 'fcw':
    kw.update(fcw=True)
  elif case == 'ambiguous_firm':
    kw.update(accel=-1.0)
  elif case == 'ambiguous_weak':
    kw.update(accel=-0.2)
  else:
    kw.update(accel=-0.3, plan_v_min=18., settled=True)
    frames = None if evidence in (CLEAR, EXCLUDED) else arb.ENTER_CONFIRM_FRAMES - 1
  a = arb.SpeedArbiter()
  admitted = None
  for frame in range(40):
    if a.update(arbiter_inputs(**kw)).model_controls_speed:
      admitted = frame
      break
  assert admitted == frames


# --- the planner: the I-25 decay, telemetry, alerts, never overriding a reason -------------------------------------------

def i25_run(monkeypatch, combined=True, evidence=arb.MapEvidence.UNKNOWN, seconds=64., action=-.13, guard=True):
  """The I-25 decay shape, synthetic: 61.9 mph with 80 selected, straight and empty, the model asking for a weak
  deceleration with a plan that slopes down a little and never reaches a stop. The truck follows the request (the
  recorded tracking error was 0.01 m/s^2). No map on the device: evidence UNKNOWN."""
  r = ClosedLoop(monkeypatch, evidence)
  if evidence is not arb.MapEvidence.UNKNOWN:
    r.p.combined_speed.map.evidence = lambda now=None: road_evidence(evidence, 'motorway', r.t)
  if not combined:
    r.p.params.combined = False
    r.p.model_controls_speed = True
  if not guard:
    r.p.speed_guard = Mock(update=lambda inputs: sg.IDLE)
  r.source['carState'].vCruise = 80. * CV.MPH_TO_KPH
  r.source['radarState'].leadOne.present = False
  md = r.source['modelV2']
  times = np.linspace(0., 10., 33)
  md.position.t = times.tolist()
  v, rows = 61.9 * MPH, []
  for frame in range(round(seconds / DT)):
    r.source['carState'].vEgo = v
    r.source['carState'].aEgo = rows[-1]['a'] if rows else 0.
    md.action.desiredAcceleration = action
    md.action.shouldStop = False
    md.velocity.x = (v + action * times * .5).tolist()  # the plan loses a little speed, its tail nearly flat
    md.position.x = (v * times + .5 * action * .5 * times**2).tolist()
    a, stop, authority, reason = r.advance()
    assert not stop
    msg = custom.LongitudinalPlanSP.new_message()
    r.p.final_limiter.publish(msg.finalLimiter)
    r.p.guard.publish(msg.speedGuard)
    rows.append({'t': frame * DT, 'mph': v / MPH, 'a': a, 'model': authority, 'reason': reason, 'guard': str(msg.speedGuard.state),
                 'winner': str(msg.finalLimiter.winner), 'alert': bool(msg.speedGuard.alert), 'chime': bool(msg.speedGuard.chime),
                 'authority': str(msg.finalLimiter.modelAuthority), 'retained': bool(msg.finalLimiter.modelRetained),
                 'reasons': [str(x) for x in msg.speedGuard.reasons], 'recovery': bool(msg.speedGuard.recovery)})
    v = max(0., v + a * DT)
  return rows


def test_i25_decay_without_the_guard_reproduces_the_drive(monkeypatch):
  # fail-before: with the guard out of the loop the pre-change arbiter keeps the model and the truck decays as recorded
  rows = i25_run(monkeypatch, guard=False)
  assert all(row['model'] for row in rows[3:])
  assert rows[-1]['mph'] < 50. and rows[-1]['retained'] and rows[-1]['authority'] == 'request'
  assert all(row['reasons'] == [] for row in rows[3:])


def test_i25_decay_is_recovered_by_the_guard_within_the_jerk_envelope(monkeypatch):
  rows = i25_run(monkeypatch)
  lowest = min(row['mph'] for row in rows)
  assert lowest > 61.9 - 2.5  # 5 s of -0.13 m/s^2 is about 1.5 mph; the recorded decay reached 42.3
  recovered = next(row for row in rows if row['recovery'])
  assert sg.DEFICIT_S <= recovered['t'] <= sg.DEFICIT_S + .2  # the first frame past 5 s of unexplained deficit
  assert recovered['guard'] == 'recovering'
  after = [row for row in rows if row['t'] > recovered['t'] + .1]
  assert not any(row['model'] for row in after) and all(row['winner'] == 'cruise' for row in after)
  assert rows[-1]['mph'] >= 79. and rows[-1]['guard'] == 'idle'
  assert not any(row['alert'] or row['chime'] for row in rows)  # recovery worked: nothing to tell the driver
  for prev, row in zip(rows, rows[1:], strict=False):
    assert row['a'] <= prev['a'] + MODEL_SWITCH_JERK * DT + 1e-8  # the existing hand-back ramp, every frame
  # the same weak request is refused for the rest of the hold
  assert all(row['winner'] == 'cruise' for row in rows[-200:])


def test_i25_decay_with_a_compatible_map_is_handed_back_by_the_motorway_bound_first(monkeypatch):
  rows = i25_run(monkeypatch, evidence=arb.MapEvidence.CLEAR, seconds=20.)
  handed = next(row for row in rows[3:] if not row['model'])
  assert handed['t'] <= arb.NO_REASON_FRAMES * DT + .1 and not any(row['model'] for row in rows[-200:])
  assert rows[-1]['mph'] > 61.9 - 2.5


def test_i25_decay_in_autospeed_is_announced_once_and_persistently(monkeypatch):
  rows = i25_run(monkeypatch, combined=False)
  assert all(row['model'] for row in rows)  # Autospeed: nothing restores cruise authority
  assert all(row['authority'] == 'autospeed' and row['retained'] for row in rows)
  first = next(row for row in rows if row['alert'])
  assert sg.DEFICIT_S <= first['t'] <= sg.DEFICIT_S + .2
  assert all(row['alert'] for row in rows if row['t'] >= first['t'])
  assert sum(row['chime'] for row in rows) == round(sg.CHIME_S / DT)
  assert rows[-1]['mph'] < 50.  # the decay itself is unchanged: OFF behaviour is pinned elsewhere bit for bit


def test_autospeed_guard_does_not_change_the_acceleration(monkeypatch):
  with_guard = i25_run(monkeypatch, combined=False, seconds=12.)
  without = i25_run(monkeypatch, combined=False, seconds=12., guard=False)
  assert [row['a'] for row in with_guard] == [row['a'] for row in without]


@pytest.mark.parametrize('reason', ['lead', 'strict_stop', 'developing', 'hold', 'gas', 'force_decel', 'curve', 'invalid'])
def test_the_guard_never_overrides_a_reason(monkeypatch, reason):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  r.source['carState'].vCruise = 80. * CV.MPH_TO_KPH
  r.source['radarState'].leadOne.present = False
  md = r.source['modelV2']
  times = np.linspace(0., 10., 33)
  v = 27.
  md.action.desiredAcceleration = -.4
  if reason == 'lead':
    r.source['radarState'].leadOne.present = True
    r.source['radarState'].leadOne.dRel, r.source['radarState'].leadOne.vLead = 40., 26.
    r.p.mpc = DeterministicMPC(-.4)
  elif reason == 'hold':
    _stop_at(r.p, r.source, 'stop')
    v = 0.
  elif reason == 'gas':
    r.source['carState'].gasPressed = True
  elif reason == 'force_decel':
    r.source['controlsState'].forceDecel = True
  elif reason == 'curve':
    monkeypatch.setattr(r.p.curve_speed, 'update', lambda model, roll: -.3)
  expected = {'lead': 'leadConstraint', 'strict_stop': 'credibleStop', 'developing': 'credibleStop', 'hold': 'hold', 'gas': 'driverAction',
              'force_decel': 'forcedSlowdown', 'curve': 'curveCap', 'invalid': 'degradedInputs'}[reason]
  seen = False
  seconds = 9. if reason == 'developing' else 12.  # a developing stop is credible for one horizon (10 s), then it is a request
  for frame in range(round(seconds / DT)):
    r.source['carState'].vEgo = v
    r.source['carState'].standstill = v < .01
    if reason == 'strict_stop':
      md.velocity.x = np.linspace(v, 0., 33).tolist()
      md.position.x = (np.cumsum(np.linspace(v, 0., 33)) * 10. / 33.).tolist()
    elif reason == 'developing':
      md.velocity.x = np.linspace(v, v - 8., 33).tolist()
      md.position.x = (np.cumsum(np.linspace(v, v - 8., 33)) * 10. / 33.).tolist()
    elif reason != 'hold':
      md.velocity.x = [v] * 33
      md.position.x = (v * times).tolist()
    a, stop, authority, _ = r.advance(radar_valid=reason != 'invalid')
    if reason == 'hold':
      assert stop and r.p.hold_stop
    out = r.p.guard
    assert not out.recover and not out.alert, (frame, out)
    if frame > 5:
      assert expected in [x.value for x in out.reasons], (frame, out.reasons)
      seen = True
    if reason in ('strict_stop', 'developing') and frame > 5:
      assert authority and out.uncertain_stop == (reason == 'strict_stop')
  assert seen


def test_strict_stop_still_enters_at_once_during_guard_recovery(monkeypatch):
  rows = i25_run(monkeypatch, seconds=8.)
  assert rows[-1]['recovery'] and rows[-1]['winner'] == 'cruise'
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  r.source['carState'].vCruise = 80. * CV.MPH_TO_KPH
  r.source['radarState'].leadOne.present = False
  md = r.source['modelV2']
  v = 27.
  md.action.desiredAcceleration = -.13
  md.velocity.x = [v - .3] * 33
  md.position.x = (np.linspace(0., 10., 33) * v).tolist()
  r.source['carState'].vEgo = v
  for _ in range(FRAMES_5S + 3):
    r.advance()
  assert r.p.guard.recover and not r.p.model_controls_speed
  md.action.desiredAcceleration = -1.5
  md.velocity.x = np.linspace(v, 0., 33).tolist()
  a, stop, authority, reason = r.advance()
  assert authority and a <= 0. and r.p.combined_speed.output.backing is Backing.STRICT_STOP
  assert r.p.guard.uncertain_stop and 'credibleStop' in [x.value for x in r.p.guard.reasons]


def test_final_limiter_and_guard_are_published_every_frame(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  _publication_fields(r.p)
  r.source['carState'].vCruise = 80. * CV.MPH_TO_KPH
  r.source['radarState'].leadOne.present = False
  md = r.source['modelV2']
  md.action.desiredAcceleration = .5
  md.velocity.x = [20.] * 33
  r.advance()
  pm = Mock()
  r.p.publish_longitudinal_plan_sp(r.sm, pm)
  with log.Event.from_bytes(pm.send.call_args.args[1].to_bytes()) as wire:
    limiter, guard = wire.longitudinalPlanSP.finalLimiter, wire.longitudinalPlanSP.speedGuard
    assert [str(c.kind) for c in limiter.candidates] == ['mpc', 'cruise']  # cruise has the speed: the model is not a candidate
    assert str(limiter.winner) == 'cruise' and str(limiter.stopOwner) == 'none' and str(limiter.modelAuthority) == 'cruise'
    assert limiter.inputsHealthy and limiter.modelValid and limiter.radarValid and limiter.mpcValid and limiter.planValid
    assert limiter.baseTarget == pytest.approx(80. * MPH, abs=1e-3) and str(limiter.baseSource) == 'cruise'
    assert limiter.aFinal == pytest.approx(r.p.output_a_target) and not limiter.modelRetained
    assert str(guard.state) == 'explained' and guard.deficit == pytest.approx(80. * MPH - 20., abs=1e-3)
    assert [str(x) for x in guard.reasons] == ['progressAllowance']  # just engaged, accelerating: the bounded allowance
  md.action.desiredAcceleration = -.8
  r.advance()
  r.p.publish_longitudinal_plan_sp(r.sm, pm)
  with log.Event.from_bytes(pm.send.call_args.args[1].to_bytes()) as wire:
    limiter = wire.longitudinalPlanSP.finalLimiter
    assert [str(c.kind) for c in limiter.candidates] == ['mpc', 'cruise', 'model'] and str(limiter.winner) == 'model'
    assert str(limiter.modelAuthority) == 'request' and limiter.modelRetained
    assert limiter.candidates[2].accel <= 0.
  _stop_at(r.p, r.source, 'stop')
  for _ in range(10):
    r.advance()
  r.p.publish_longitudinal_plan_sp(r.sm, pm)
  with log.Event.from_bytes(pm.send.call_args.args[1].to_bytes()) as wire:
    limiter, guard = wire.longitudinalPlanSP.finalLimiter, wire.longitudinalPlanSP.speedGuard
    assert str(limiter.stopOwner) == 'model' and 'holdStop' in [str(c.kind) for c in limiter.candidates]
    assert str(limiter.modelAuthority) == 'standstill' and not limiter.modelRetained
    assert 'standstill' in [str(x) for x in guard.reasons] and 'hold' in [str(x) for x in guard.reasons]


def test_speed_below_target_alert_is_delivered_with_one_chime(monkeypatch):
  from openpilot.sunnypilot.selfdrive.selfdrived import events
  from opendbc.car import structs
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  _publication_fields(r.p)
  r.p.events_sp = events.EventsSP()
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
  monkeypatch.setattr(LongitudinalPlannerSP, 'update', lambda self, sm: self.events_sp.clear())
  r.p.params.combined = False
  r.p.model_controls_speed = True
  r.source['carState'].vCruise = 80. * CV.MPH_TO_KPH
  r.source['radarState'].leadOne.present = False
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.13
  md.velocity.x = [27.] * 33
  r.source['carState'].vEgo = 27.
  pm = Mock()
  chimes, shown = 0, 0
  for frame in range(1, FRAMES_5S + 60):
    r.advance()
    r.p.publish_longitudinal_plan_sp(r.sm, pm)
    with log.Event.from_bytes(pm.send.call_args.args[1].to_bytes()) as wire:
      plan = wire.longitudinalPlanSP
      receiver = events.EventsSP()
      receiver.add_from_msg(plan.events)
      args = [structs.CarParams(), r.source['carState'], {'longitudinalPlanSP': plan}, False, 0, None]
      alerts = [a for a in receiver.create_alerts([events.ET.WARNING], args) if a.alert_type.startswith('speedBelowTarget/')]
      assert len(alerts) == int(frame > FRAMES_5S), frame
      if alerts:
        shown += 1
        assert alerts[0].alert_text_1 == 'Speed below target' and alerts[0].alert_text_2 == 'Check road / take control'
        chimes += alerts[0].audible_alert == events.AudibleAlert.prompt
  assert shown == 59 and chimes == round(sg.CHIME_S / DT)


def test_uncertain_stop_alert_is_delivered_without_a_chime(monkeypatch):
  from openpilot.sunnypilot.selfdrive.selfdrived import events
  from opendbc.car import structs
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  _publication_fields(r.p)
  r.p.events_sp = events.EventsSP()
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
  monkeypatch.setattr(LongitudinalPlannerSP, 'update', lambda self, sm: self.events_sp.clear())
  r.source['radarState'].leadOne.present = False
  md = r.source['modelV2']
  md.action.desiredAcceleration = -1.
  md.velocity.x = np.linspace(20., 0., 33).tolist()
  pm = Mock()
  for _ in range(3):
    r.advance()
  r.p.publish_longitudinal_plan_sp(r.sm, pm)
  with log.Event.from_bytes(pm.send.call_args.args[1].to_bytes()) as wire:
    plan = wire.longitudinalPlanSP
    assert plan.speedGuard.uncertainStop
    receiver = events.EventsSP()
    receiver.add_from_msg(plan.events)
    args = [structs.CarParams(), r.source['carState'], {'longitudinalPlanSP': plan}, False, 0, None]
    alerts = [a for a in receiver.create_alerts([events.ET.WARNING], args) if a.alert_type.startswith('uncertainStop/')]
    assert len(alerts) == 1 and alerts[0].audible_alert == events.AudibleAlert.none
  # a mapped control ahead corroborates the stop: not uncertain
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CONTROL_AHEAD, '', r.t)
  r.advance()
  assert not r.p.guard.uncertain_stop


def test_go_without_motion_is_announced_through_the_planner(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CONTROL_AHEAD)
  _stop_at(r.p, r.source, 'signal')
  for _ in range(10):
    r.advance()
  _model_go(r.source)  # the model says go; the (synthetic) truck does not move
  for _ in range(arb.GO_CONFIRM_FRAMES + 2):
    r.advance()
  assert r.p.combined_speed.output.go
  for _ in range(round(sg.NO_MOTION_S / DT) + 5):
    r.advance()
  assert r.p.guard.alert and r.p.guard.state is sg.State.NO_MOTION


def test_handback_from_guard_recovery_is_eased_at_the_switch_jerk(monkeypatch):
  rows = i25_run(monkeypatch, seconds=10.)
  recovered = next(i for i, row in enumerate(rows) if row['recovery'])
  for prev, row in zip(rows[recovered:], rows[recovered + 1:], strict=False):
    assert row['a'] <= prev['a'] + MODEL_SWITCH_JERK * DT + 1e-8
  assert rows[-1]['a'] > 0.
