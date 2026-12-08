"""RivPilot combined speed control: cruise holds the set speed; the driving model gets the speed only for a reason.

Drives the real arbiter, map classification, lookup thread (with a real schema-5 database built here), planner-side
controller and switch rule. The planner's own update is covered by
openpilot/sunnypilot/selfdrive/controls/lib/tests/test_model_controls_speed.py, which is constructed with these pieces.
Owner requirement (2026-12-08): predictable driving, predictable stops at lights and signs, no 48 in a 65 without a
reason such as a car ahead. R5: lights go on green. R6: stop signs never proceed on their own. R7: separate paths.
"""
import ast
import json
import math
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from . import host_env
from opendbc.car import structs
from openpilot.cereal import custom, log
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import arbiter as arb
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import map_corroboration as mc
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import controller as ctl
from tools.rivpilot.osm import lookup as osm_lookup
from tools.rivpilot.osm import testing as road
from tools.rivpilot.osm.lookup import Control, LookupResult, LookupStatus

ROOT = Path(__file__).resolve().parents[3]
UNKNOWN, AHEAD, CLEAR, EXCLUDED = arb.MapEvidence.UNKNOWN, arb.MapEvidence.CONTROL_AHEAD, arb.MapEvidence.CLEAR, arb.MapEvidence.EXCLUDED


def inputs(v_ego=22.0, accel=0.0, should_stop=False, plan_x_end=None, plan_v_min=None, plan_valid=True, fcw=False,
           evidence=UNKNOWN, standstill=False, long_active=True, model_valid=True, kind="", distance=0.0, driver_go=False, lead_stopped=False):
  # a flat plan at the current speed unless told otherwise (10 s horizon)
  plan_x_end = 10.0 * v_ego if plan_x_end is None else plan_x_end
  plan_v_min = v_ego if plan_v_min is None else plan_v_min
  return arb.ArbiterInputs(v_ego=v_ego, long_active=long_active, model_accel=accel, model_should_stop=should_stop,
                           plan_x_end=plan_x_end, plan_v_min=plan_v_min, plan_valid=plan_valid, fcw=fcw, map_evidence=evidence,
                           standstill=standstill, model_valid=model_valid, control_kind=kind, control_distance_m=distance,
                           driver_go=driver_go, lead_stopped_close=lead_stopped)


def run(a, inp, frames):
  out = None
  for _ in range(frames):
    out = a.update(inp)
  return out


# --- the arbiter -------------------------------------------------------------------------------------------------------

def test_open_road_flat_plan_is_cruise():
  # the US-287 case: the model's plan runs on at the current speed, so cruise climbs to the set speed
  a = arb.SpeedArbiter()
  out = run(a, inputs(v_ego=22.1, accel=-0.0045, plan_v_min=21.8), 100)
  assert not out.model_controls_speed and not out.asking and out.reason is arb.Reason.NONE


@pytest.mark.parametrize("evidence,expected", [(UNKNOWN, True), (AHEAD, True), (CLEAR, False), (EXCLUDED, False)])
def test_model_braking_request_is_gated_by_the_map(evidence, expected):
  a = arb.SpeedArbiter()
  inp = inputs(v_ego=15.0, accel=-0.8, evidence=evidence)
  before = run(a, inp, arb.ENTER_CONFIRM_FRAMES - 1)
  assert not before.model_controls_speed and before.asking
  out = run(a, inp, 1)
  assert out.model_controls_speed is expected
  assert out.suppressed is (not expected)
  if expected:
    assert out.reason is arb.Reason.BRAKING and not out.hard


def test_plan_reaching_a_stop_is_a_stop_ahead():
  a = arb.SpeedArbiter()
  out = run(a, inputs(v_ego=15.0, accel=-0.3, plan_v_min=0.0, plan_x_end=60.0, evidence=AHEAD), arb.ENTER_CONFIRM_FRAMES)
  assert out.model_controls_speed and out.reason is arb.Reason.STOP_AHEAD


def test_slowing_threshold_scales_with_speed():
  assert arb.model_ask(inputs(v_ego=20.0, plan_v_min=15.0)).slowing  # 5 m/s, a quarter
  assert not arb.model_ask(inputs(v_ego=20.0, plan_v_min=16.0)).slowing
  assert arb.model_ask(inputs(v_ego=6.0, plan_v_min=3.9)).slowing  # 2.1 m/s beats the 2 m/s floor
  assert not arb.model_ask(inputs(v_ego=6.0, plan_v_min=4.1)).slowing


def test_invalid_plan_is_not_a_request_but_braking_still_is():
  ask = arb.model_ask(inputs(v_ego=15.0, plan_valid=False, plan_v_min=0.0, plan_x_end=0.0))
  assert not ask.any
  assert arb.model_ask(inputs(v_ego=15.0, plan_valid=False, accel=-1.0)).braking


def test_an_invalid_model_asks_for_nothing_but_a_collision_warning_still_counts():
  assert not arb.model_ask(inputs(v_ego=15.0, accel=-3.0, plan_v_min=0.0, should_stop=True, model_valid=False)).any
  ask = arb.model_ask(inputs(v_ego=15.0, fcw=True, model_valid=False))
  assert ask.hard and ask.fcw
  a = arb.SpeedArbiter()
  out = run(a, inputs(v_ego=15.0, accel=-1.0, plan_v_min=0.0, model_valid=False, evidence=AHEAD), 50)
  assert not out.model_controls_speed and not out.asking


@pytest.mark.parametrize("fcw,accel,reason", [(False, arb.HARD_BRAKE_ACCEL, arb.Reason.HARD_BRAKE), (True, 0.0, arb.Reason.FCW)])
def test_hard_requests_come_in_at_once_whatever_the_map(fcw, accel, reason):
  a = arb.SpeedArbiter()
  out = a.update(inputs(v_ego=20.0, accel=accel, fcw=fcw, evidence=CLEAR))
  assert out.model_controls_speed and out.hard and out.reason is reason and not out.suppressed


def test_hard_is_reported_every_hard_frame_not_only_on_entry():
  # the planner cancels an easing in progress on every hard frame: a gentle entry, then a hard request
  a = arb.SpeedArbiter()
  out = run(a, inputs(v_ego=15.0, accel=-0.8), arb.ENTER_CONFIRM_FRAMES)
  assert out.model_controls_speed and not out.hard
  out = a.update(inputs(v_ego=15.0, accel=-3.0))
  assert out.model_controls_speed and out.hard and out.reason is arb.Reason.HARD_BRAKE
  out = a.update(inputs(v_ego=15.0, accel=-3.0, evidence=CLEAR))
  assert out.hard  # and still while the map says clear
  assert not a.update(inputs(v_ego=15.0, accel=-0.8)).hard


def test_comfort_braking_below_the_hard_threshold_is_still_gated():
  a = arb.SpeedArbiter()
  out = run(a, inputs(v_ego=20.0, accel=-1.5, evidence=CLEAR), 50)
  assert not out.model_controls_speed and out.suppressed


def test_an_admitted_ask_is_dropped_when_the_map_turns_definitely_clear():
  a = arb.SpeedArbiter()
  asking = inputs(v_ego=15.0, accel=-0.8)
  assert run(a, asking, arb.ENTER_CONFIRM_FRAMES).model_controls_speed
  clear = inputs(v_ego=15.0, accel=-0.8, evidence=CLEAR)
  out = run(a, clear, arb.CLEAR_DROP_FRAMES - 1)
  assert out.model_controls_speed and not out.suppressed  # suppressed never says refused while the model is in
  out = run(a, clear, 1)
  assert not out.model_controls_speed and out.suppressed and out.reason is arb.Reason.NONE
  # a brief clear does not drop it
  a = arb.SpeedArbiter()
  run(a, asking, arb.ENTER_CONFIRM_FRAMES)
  run(a, clear, arb.CLEAR_DROP_FRAMES - 1)
  assert run(a, asking, 1).model_controls_speed


def test_a_hard_request_or_a_standstill_is_not_dropped_by_a_clear_map():
  a = arb.SpeedArbiter()
  assert run(a, inputs(v_ego=15.0, accel=-3.0, evidence=CLEAR), 50).model_controls_speed
  a = arb.SpeedArbiter()
  assert run(a, inputs(v_ego=0.0, should_stop=True, plan_x_end=3.0, plan_v_min=0.0, evidence=CLEAR, standstill=True), 50).model_controls_speed


def hold_inputs(evidence=UNKNOWN, kind="", distance=0.0, driver_go=False, lead_stopped=False):
  return inputs(v_ego=0.0, accel=0.0, should_stop=True, plan_x_end=4.0, plan_v_min=0.0, evidence=evidence, standstill=True,
                kind=kind, distance=distance, driver_go=driver_go, lead_stopped=lead_stopped)


def go_inputs(evidence=UNKNOWN, kind="", distance=0.0, driver_go=False, lead_stopped=False):
  return inputs(v_ego=0.0, accel=0.5, should_stop=False, plan_x_end=45.0, plan_v_min=0.0, evidence=evidence, standstill=True,
                kind=kind, distance=distance, driver_go=driver_go, lead_stopped=lead_stopped)


def test_standstill_puts_the_model_in_at_once_and_at_an_unmapped_stop_its_go_hands_back():
  a = arb.SpeedArbiter()
  out = a.update(hold_inputs(evidence=CLEAR))
  assert out.model_controls_speed and out.reason is arb.Reason.STANDSTILL and not out.suppressed and out.hold is arb.Hold.NONE
  run(a, hold_inputs(evidence=CLEAR), 100)
  out = run(a, go_inputs(evidence=CLEAR), arb.GO_CONFIRM_FRAMES - 1)
  assert out.model_controls_speed and not out.go
  out = run(a, go_inputs(evidence=CLEAR), 1)
  assert not out.model_controls_speed and out.go and not out.hold_stop
  # still stopped and the go holds: cruise keeps it; the model asking again (red after start) brings it back
  assert not run(a, go_inputs(evidence=CLEAR), 10).model_controls_speed
  out = a.update(hold_inputs(evidence=CLEAR))
  assert out.model_controls_speed and out.reason is arb.Reason.STANDSTILL


# R5: a mapped light releases on the model's go

@pytest.mark.parametrize("kind", sorted(arb.LIGHT_KINDS))
def test_a_mapped_light_is_released_by_the_models_go(kind):
  a = arb.SpeedArbiter()
  out = run(a, hold_inputs(evidence=AHEAD, kind=kind, distance=12.0), 40)
  assert out.model_controls_speed and out.hold is arb.Hold.LIGHT and not out.hold_stop
  out = run(a, go_inputs(evidence=AHEAD, kind=kind, distance=12.0), arb.GO_CONFIRM_FRAMES)
  assert out.go and not out.model_controls_speed and not out.hold_stop


# R6: a mapped stop sign never proceeds on its own

@pytest.mark.parametrize("kind", sorted(arb.SIGN_KINDS))
def test_a_mapped_stop_sign_is_never_released_by_the_models_go(kind):
  a = arb.SpeedArbiter()
  out = run(a, hold_inputs(evidence=AHEAD, kind=kind, distance=8.0), 40)
  assert out.model_controls_speed and out.hold is arb.Hold.SIGN and out.hold_stop
  out = run(a, go_inputs(evidence=AHEAD, kind=kind, distance=8.0), 200)  # 10 s of the model saying go
  assert out.model_controls_speed and not out.go and out.hold is arb.Hold.SIGN and out.hold_stop
  # the map evidence may go away while standing (bearing lost): the hold is latched
  out = run(a, go_inputs(evidence=UNKNOWN), 100)
  assert not out.go and out.hold is arb.Hold.SIGN and out.hold_stop


def test_a_stop_sign_hold_is_released_only_by_the_driver():
  a = arb.SpeedArbiter()
  run(a, hold_inputs(evidence=AHEAD, kind="stop", distance=8.0), 40)
  run(a, go_inputs(evidence=AHEAD, kind="stop", distance=8.0), 40)
  out = a.update(go_inputs(evidence=AHEAD, kind="stop", distance=8.0, driver_go=True))
  assert out.go and out.hold is arb.Hold.NONE and not out.hold_stop and not out.model_controls_speed
  # the press is momentary; the stop stays released while standing here, and the sign is not re-latched
  out = run(a, go_inputs(evidence=AHEAD, kind="stop", distance=8.0), 10)
  assert out.go and out.hold is arb.Hold.NONE and not out.hold_stop
  # once moving and stopped again at the next sign, it is held again
  run(a, inputs(v_ego=8.0), 10)
  out = run(a, hold_inputs(evidence=AHEAD, kind="stop", distance=5.0), 5)
  assert out.hold is arb.Hold.SIGN and out.hold_stop


def test_a_stop_sign_is_recognised_a_lookup_period_after_the_stop():
  # the map may answer after the standstill began: the hold upgrades from none to sign, never the other way
  a = arb.SpeedArbiter()
  assert run(a, hold_inputs(evidence=UNKNOWN), 10).hold is arb.Hold.NONE
  assert run(a, hold_inputs(evidence=AHEAD, kind="stop", distance=5.0), 1).hold is arb.Hold.SIGN
  assert run(a, hold_inputs(evidence=AHEAD, kind="signal", distance=5.0), 10).hold is arb.Hold.SIGN


def test_only_a_control_at_the_stop_counts():
  assert arb.control_at_standstill(hold_inputs(evidence=AHEAD, kind="stop", distance=arb.HOLD_CONTROL_DISTANCE_M + 1)) is arb.Hold.NONE
  assert arb.control_at_standstill(hold_inputs(evidence=AHEAD, kind="stop", distance=-arb.PASSED_CONTROL_DISTANCE_M - 1)) is arb.Hold.NONE
  assert arb.control_at_standstill(hold_inputs(evidence=AHEAD, kind="stop", distance=-3.0)) is arb.Hold.SIGN
  assert arb.control_at_standstill(hold_inputs(evidence=CLEAR, kind="stop", distance=3.0)) is arb.Hold.NONE
  assert arb.control_at_standstill(hold_inputs(evidence=AHEAD, kind="unknown_kind", distance=3.0)) is arb.Hold.NONE


# no departure into a stopped lead, whatever the stop

@pytest.mark.parametrize("evidence,kind", [(UNKNOWN, ""), (AHEAD, "signal"), (AHEAD, "stop")])
def test_a_stopped_lead_close_ahead_blocks_any_departure(evidence, kind):
  a = arb.SpeedArbiter()
  run(a, hold_inputs(evidence=evidence, kind=kind, distance=10.0), 40)
  out = run(a, go_inputs(evidence=evidence, kind=kind, distance=10.0, driver_go=True, lead_stopped=True), 40)
  assert not out.go and out.model_controls_speed and out.hold_stop
  if kind == "stop":
    assert out.hold is arb.Hold.NONE  # the driver did release the sign; the lead is what holds now
  out = run(a, go_inputs(evidence=evidence, kind=kind, distance=10.0, lead_stopped=False), arb.GO_CONFIRM_FRAMES)
  assert out.go and not out.hold_stop


def test_go_needs_a_stretched_plan_and_an_acceleration_request():
  a = arb.SpeedArbiter()
  run(a, inputs(v_ego=0.0, should_stop=True, plan_x_end=3.0, plan_v_min=0.0, standstill=True), 10)
  short = inputs(v_ego=0.0, accel=0.5, plan_x_end=arb.GO_PLAN_X - 1, plan_v_min=0.0, standstill=True)
  assert run(a, short, 20).model_controls_speed
  coasting = inputs(v_ego=0.0, accel=0.05, plan_x_end=60.0, plan_v_min=0.0, standstill=True)
  assert run(a, coasting, 20).model_controls_speed


def test_hand_back_needs_a_quiet_second_and_the_dwell():
  a = arb.SpeedArbiter()
  run(a, inputs(v_ego=15.0, accel=-0.8), arb.ENTER_CONFIRM_FRAMES)
  quiet = inputs(v_ego=15.0, accel=0.1)
  assert run(a, quiet, arb.EXIT_CLEAR_FRAMES - 1).model_controls_speed
  assert run(a, quiet, 1).model_controls_speed  # dwell not over yet
  out = run(a, quiet, arb.MODEL_MIN_DWELL_FRAMES)
  assert not out.model_controls_speed and out.reason is arb.Reason.NONE


def test_a_renewed_request_restarts_the_quiet_second():
  a = arb.SpeedArbiter()
  run(a, inputs(v_ego=15.0, accel=-0.8), arb.MODEL_MIN_DWELL_FRAMES + 5)
  quiet = inputs(v_ego=15.0, accel=0.1)
  run(a, quiet, arb.EXIT_CLEAR_FRAMES - 1)
  a.update(inputs(v_ego=15.0, accel=-0.8))
  assert run(a, quiet, arb.EXIT_CLEAR_FRAMES - 1).model_controls_speed
  assert not run(a, quiet, 1).model_controls_speed


def test_no_hand_back_at_a_crawl_without_a_release():
  # a stop in progress is never dropped: at 4 m/s with the model quiet it stays in
  a = arb.SpeedArbiter()
  run(a, inputs(v_ego=10.0, accel=-1.0), arb.ENTER_CONFIRM_FRAMES)
  quiet = inputs(v_ego=arb.HANDBACK_MIN_SPEED - 1.0, accel=0.0)
  assert run(a, quiet, 200).model_controls_speed
  assert not run(a, inputs(v_ego=arb.HANDBACK_MIN_SPEED, accel=0.0), arb.EXIT_CLEAR_FRAMES).model_controls_speed


def test_model_comes_in_at_any_speed_when_asked_and_allowed():
  a = arb.SpeedArbiter()
  out = run(a, inputs(v_ego=3.0, accel=-0.8, evidence=AHEAD), arb.ENTER_CONFIRM_FRAMES)
  assert out.model_controls_speed


def test_not_controlling_the_speed_resets_to_cruise():
  a = arb.SpeedArbiter()
  run(a, inputs(v_ego=15.0, accel=-0.8), 10)
  out = a.update(inputs(v_ego=15.0, accel=-0.8, long_active=False))
  assert not out.model_controls_speed and not out.asking and a.dwell_frames == 0
  # engaging again at speed on a clear road: cruise
  assert not a.update(inputs(v_ego=15.0)).model_controls_speed
  # a sign hold does not survive a disengagement either: the driver has the truck
  run(a, hold_inputs(evidence=AHEAD, kind="stop", distance=5.0), 10)
  assert a.update(inputs(v_ego=0.0, standstill=True, long_active=False)).hold is arb.Hold.NONE


def test_map_refusal_lifts_when_a_control_appears():
  a = arb.SpeedArbiter()
  assert run(a, inputs(v_ego=15.0, accel=-0.8, evidence=CLEAR), 20).suppressed
  assert run(a, inputs(v_ego=15.0, accel=-0.8, evidence=AHEAD), arb.ENTER_CONFIRM_FRAMES).model_controls_speed


def test_the_planner_hands_back_above_the_same_speed_the_arbiter_does():
  text = (ROOT / "openpilot/selfdrive/controls/lib/longitudinal_planner.py").read_text()
  assert "MODEL_SWITCH_MIN_SPEED = HANDBACK_MIN_SPEED" in text
  assert arb.HANDBACK_MIN_SPEED == 5.0


# --- map evidence --------------------------------------------------------------------------------------------------------

def control(kind="signal", distance=40.0, applies=True):
  return Control(node_id=1, kind=kind, lat=40.0, lon=-105.0, distance_m=distance, applies=applies, confidence=0.9, approach_way_id=2,
                 arrival_bearing_deg=10.0)


def test_a_control_ahead_in_our_direction_or_unresolved_is_control_ahead():
  for applies in (True, None):
    ev = mc.classify(LookupResult(LookupStatus.CONTROL_AHEAD, control=control(applies=applies)), 200.0)
    assert ev.kind is AHEAD and ev.control_kind == "signal" and ev.distance_m == 40.0 and ev.applies is applies and ev.horizon_m == 200.0


def test_a_just_passed_control_still_counts():
  ev = mc.classify(LookupResult(LookupStatus.CLEAR_MAPPED_ROAD, passed_control=control(distance=-3.0)))
  assert ev.kind is AHEAD and ev.distance_m == -3.0


def test_the_nearest_candidate_names_the_evidence():
  ev = mc.classify(LookupResult(LookupStatus.CONTROL_AHEAD, control=control(distance=120.0), next_control=control(kind="stop", distance=150.0),
                                passed_control=control(kind="all_way_stop", distance=-10.0)))
  assert ev.control_kind == "all_way_stop"


def test_an_opposing_control_only_is_excluded_and_an_empty_road_is_clear():
  assert mc.classify(LookupResult(LookupStatus.CLEAR_MAPPED_ROAD, excluded=control(kind="stop", applies=False))).kind is EXCLUDED
  assert mc.classify(LookupResult(LookupStatus.CLEAR_MAPPED_ROAD)).kind is CLEAR
  # an opposing control never counts as a control ahead, even as the primary candidate
  assert mc.classify(LookupResult(LookupStatus.CONTROL_AHEAD, control=control(applies=False))).kind is UNKNOWN


@pytest.mark.parametrize("status", [LookupStatus.NO_ROAD_MATCH, LookupStatus.AMBIGUOUS_MATCH, LookupStatus.AMBIGUOUS_FORK, LookupStatus.INCOMPLETE_ROAD])
def test_uncertain_lookups_are_unknown(status):
  ev = mc.classify(LookupResult(status), 200.0, coverage_proven=True)
  assert ev.kind is UNKNOWN and ev.status == status.value


def test_no_coverage_is_clear_only_when_the_walk_plus_the_padding_covers_the_horizon_inside_the_extract():
  far = LookupResult(LookupStatus.NO_COVERAGE, walked_m=150.0)
  assert mc.classify(far, 400.0, coverage_proven=True).kind is CLEAR  # 150 + 291 >= 400
  assert mc.classify(far, 450.0, coverage_proven=True).kind is UNKNOWN  # not far enough for this speed
  assert mc.classify(far, 400.0, coverage_proven=False).kind is UNKNOWN  # near the extract's edge: the next state is in another file
  hole = LookupResult(LookupStatus.NO_COVERAGE)  # the position's own tile is absent: no walk at all
  assert mc.classify(hole, 60.0, coverage_proven=True).kind is UNKNOWN
  assert mc.classify(LookupResult(LookupStatus.NO_COVERAGE, walked_m=150.0, excluded=control(applies=False)), 400.0, True).kind is EXCLUDED


def test_the_padding_guarantee_matches_the_compiler_and_the_horizon_fits_the_lookup():
  tree = ast.parse((ROOT / "tools/rivpilot/osm/build.py").read_text())
  padding = next(n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "PADDING" for t in n.targets))
  assert ast.unparse(padding) == "range(-4, 5)"
  # four cells of 0.001 degree east-west at the northern US border (49 degrees): the figure build.py states
  assert 4 * 0.001 * mc.METRES_PER_DEGREE_LAT * math.cos(math.radians(49.0)) >= mc.PADDING_GUARANTEE_M
  assert mc.MAX_HORIZON_M == osm_lookup.MAX_LOOKAHEAD_M


def test_stopping_horizon_covers_a_comfortable_stop_after_the_delay_budget():
  # B5: stopping distance at 1.2 m/s^2 plus the whole delay budget (lookup period, evidence age, confirmation,
  # easing to the decel, actuator), with margin
  assert mc.DELAY_BUDGET_S == pytest.approx(mc.LOOKUP_PERIOD_S + mc.MAX_EVIDENCE_AGE_S + arb.ENTER_CONFIRM_FRAMES * 0.05 + 1.2 / 1.0 + 1.0)
  assert mc.COMFORT_DECEL == 1.2 and mc.EASING_JERK == 1.0 and mc.ACTUATOR_DELAY_S == 1.0
  for v in (5.0, 11.2, 17.9, 25.0, 31.3):
    needed = v * v / (2 * 1.2) + v * mc.DELAY_BUDGET_S
    assert mc.stopping_horizon_m(v) >= needed + mc.HORIZON_MARGIN_M
  assert mc.stopping_horizon_m(0.0) == mc.MIN_HORIZON_M
  assert mc.stopping_horizon_m(31.3) == pytest.approx(641, abs=1)  # 70 mph: beyond the old 250 m cap
  assert mc.stopping_horizon_m(60.0) == mc.MAX_HORIZON_M
  # the old cap would not have covered the drive 1 light at 39 mph
  assert mc.stopping_horizon_m(17.4) > 250.0


# --- a real schema-5 database, built without osmium (tools/rivpilot/osm/testing.py) ---------------------------------------------

LAT, LON = road.LAT, road.LON
build_road_db = road.build_road_db


def fix(east: float, speed: float, bearing: float = 90.0, t: float = 100.0) -> mc.GpsSample:
  lat, lon = road.position(east)
  return mc.GpsSample(lat, lon, bearing, speed, t)


@pytest.fixture(scope="module")
def road_db(tmp_path_factory):
  return build_road_db(tmp_path_factory.mktemp("osm") / "road.sqlite3")


def test_the_real_lookup_sees_the_control_ahead_and_the_walk_distance_off_coverage(road_db):
  lookup = mc.open_lookup([road_db])
  ev = lookup(fix(0.0, 10.0))
  assert ev.kind is AHEAD and ev.control_kind == "stop" and ev.distance_m == pytest.approx(100.0, abs=2.0) and ev.applies is True
  assert ev.horizon_m == pytest.approx(mc.stopping_horizon_m(10.0))
  # past the control, heading away: at a crawl the 60 m horizon is walked inside the retained tiles, clear
  ev = lookup(fix(200.0, 1.0))
  assert ev.kind is CLEAR and ev.status == "clear_mapped_road"
  # the road leaves the retained tiles about 450 m east of the control (4 cells of 85 m at this latitude, from the
  # control's cell): from 500 m at a crawl the walk ends 50 m on, and 50 m plus the 291 m padding covers the 60 m
  # horizon: clear ...
  ev = lookup(fix(500.0, 1.0))
  assert ev.kind is CLEAR and ev.status == "no_coverage"
  # ... but at 25 m/s (445 m horizon) from 450 m only 100 m of walk plus 291 m of padding is known: unknown, the
  # model is trusted
  ev = lookup(fix(450.0, 25.0))
  assert ev.kind is UNKNOWN and ev.status == "no_coverage"
  # a position whose own tile was dropped, inside the extract: no control within the padding, clear at a crawl only
  ev = lookup(fix(600.0, 1.0))
  assert ev.kind is CLEAR and ev.status == "no_coverage"
  assert lookup(fix(600.0, 25.0)).kind is UNKNOWN


def test_outside_the_extract_no_coverage_is_unknown(tmp_path):
  # B6: the road leaves the extract (a neighbouring state) 700 m on: a dropped tile there says nothing
  db = build_road_db(tmp_path / "state_line.sqlite3", covered_to=700.0)
  lookup = mc.open_lookup([db])
  assert lookup(fix(500.0, 1.0)).kind is CLEAR  # the walk ends in the extract's own dropped tile
  ev = lookup(fix(800.0, 1.0))  # outside the extract altogether
  assert ev.kind is UNKNOWN and ev.status == "no_coverage"


def test_near_the_extracts_edge_no_coverage_is_not_clear(tmp_path):
  db = build_road_db(tmp_path / "edge.sqlite3", bounds_m=20.0)
  lookup = mc.open_lookup([db])
  ev = lookup(fix(500.0, 1.0))
  assert ev.kind is UNKNOWN and ev.status == "no_coverage"


def test_the_lookup_accepts_the_full_horizon(road_db):
  with osm_lookup.ControlMap(road_db) as controls:
    result = controls.lookup(LAT, LON, 90.0, 30.0, lookahead_m=mc.stopping_horizon_m(30.0))
  assert result.status is LookupStatus.CONTROL_AHEAD
  assert mc.stopping_horizon_m(30.0) > 250.0


def test_the_database_is_opened_on_the_worker_thread_and_available_follows_it(road_db):
  # B2: an SQLite connection belongs to the thread that made it. The planner constructs the corroboration; the
  # worker thread opens the database, looks up, and `available` says whether that worker is alive and healthy.
  opened_on = []

  def opener():
    opened_on.append(threading.get_ident())
    return mc.open_lookup([road_db])

  m = mc.MapCorroboration(opener=opener)
  assert m._thread is not None and m._thread.is_alive()
  m.submit(*fix_args(0.0, 10.0))
  deadline = time.monotonic() + 5.0
  while m.evidence().kind is UNKNOWN and time.monotonic() < deadline:
    time.sleep(0.01)
  ev = m.evidence()
  assert ev.kind is AHEAD and ev.control_kind == "stop", ev
  assert opened_on == [m._thread.ident] and m._thread.ident != threading.get_ident()
  assert m.available
  m.close()
  m._thread.join(5.0)
  assert not m._thread.is_alive() and not m.available


def fix_args(east: float, speed: float, t: float | None = None, bearing: float = 90.0, accuracy: float = 1.0, bearing_accuracy: float = 1.0):
  s = fix(east, speed, bearing, time.monotonic() if t is None else t)
  return (s.lat, s.lon, s.bearing_deg, s.speed, accuracy, bearing_accuracy, True, s.mono_time)


def test_from_directory_opens_nothing_on_the_planner_thread(tmp_path, road_db):
  (tmp_path / "road.sqlite3").write_bytes(road_db.read_bytes())
  m = mc.MapCorroboration.from_directory(tmp_path)
  # nothing is opened here: the worker does it. Availability comes once it has.
  assert m._opener is not None
  deadline = time.monotonic() + 5.0
  while not m.available and time.monotonic() < deadline:
    time.sleep(0.01)
  assert m.available
  m.submit(*fix_args(0.0, 10.0))
  deadline = time.monotonic() + 5.0
  while m.evidence().kind is UNKNOWN and time.monotonic() < deadline:
    time.sleep(0.01)
  assert m.evidence().kind is AHEAD
  m.close()


def test_a_worker_that_fails_to_open_turns_the_map_off(tmp_path):
  m = mc.MapCorroboration(opener=lambda: (_ for _ in ()).throw(sqlite3.OperationalError("unable to open")))
  m._thread.join(5.0)
  assert not m._thread.is_alive() and not m.available
  m = mc.MapCorroboration.from_directory(tmp_path / "missing")
  m._thread.join(5.0)
  assert not m.available


# --- the lookup thread, with an injected lookup ------------------------------------------------------------------------------

class Clock:
  def __init__(self):
    self.t = 100.0

  def __call__(self):
    return self.t


def fake_lookup(kind=AHEAD):
  calls = []

  def lookup(sample):
    calls.append(sample)
    return mc.Evidence(kind, "signal", 50.0, True, sample.mono_time, "control_ahead", 200.0)

  lookup.calls = calls
  return lookup


def submit(m, clock, lat=40.0, lon=-105.0, bearing=10.0, speed=15.0, accuracy=1.0, bearing_accuracy=1.0, has_fix=True):
  m.submit(lat, lon, bearing, speed, accuracy, bearing_accuracy, has_fix, clock.t)


def test_without_a_database_everything_is_unknown():
  m = mc.MapCorroboration(None)
  assert not m.available
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, 100.0)
  m.step()
  assert m.evidence(100.0).kind is UNKNOWN


def test_fresh_fix_gives_evidence_and_it_expires():
  clock = Clock()
  m = mc.MapCorroboration(fake_lookup(), clock=clock, start_thread=False)
  assert m.available
  submit(m, clock)
  m.step()
  ev = m.evidence()
  assert ev.kind is AHEAD and ev.mono_time == 100.0 and ev.horizon_m == 200.0
  clock.t += mc.MAX_EVIDENCE_AGE_S + 0.1
  assert m.evidence().kind is UNKNOWN and m.evidence().status == "stale_evidence"
  m.step()  # the sample is as old as the evidence: not looked up again
  assert m.evidence().status == "stale_fix"


def test_a_definite_answer_holds_through_a_brief_unknown_lookup():
  clock = Clock()
  answers = [mc.Evidence(CLEAR, mono_time=100.0, status="clear_mapped_road"), mc.Evidence(UNKNOWN, status="no_road_match"),
             mc.Evidence(UNKNOWN, status="no_road_match"), mc.Evidence(AHEAD, "stop", 30.0, True, 102.5, "control_ahead")]
  m = mc.MapCorroboration(lambda sample: answers.pop(0), clock=clock, start_thread=False)
  submit(m, clock)
  m.step()
  assert m.evidence().kind is CLEAR
  clock.t += 0.5
  submit(m, clock)
  m.step()
  ev = m.evidence()
  assert ev.kind is CLEAR and ev.status == "held:no_road_match"
  clock.t += 2.0  # the definite answer is older than MAX_EVIDENCE_AGE_S now
  submit(m, clock)
  m.step()
  assert m.evidence().kind is UNKNOWN and m.evidence().status == "no_road_match"
  submit(m, clock)
  m.step()
  assert m.evidence().kind is AHEAD


def test_unusable_fixes_clear_the_sample():
  clock = Clock()
  lookup = fake_lookup()
  m = mc.MapCorroboration(lookup, clock=clock, start_thread=False)
  submit(m, clock, accuracy=mc.MAX_HORIZONTAL_ACCURACY_M + 1)
  m.step()
  assert not lookup.calls and m.evidence().status == "no_fix"
  submit(m, clock, has_fix=False)
  m.step()
  assert not lookup.calls
  submit(m, clock, lat=float("nan"))
  m.step()
  assert not lookup.calls


def test_bearing_is_the_last_moving_bearing():
  clock = Clock()
  lookup = fake_lookup()
  m = mc.MapCorroboration(lookup, clock=clock, start_thread=False)
  # stopped with no bearing history: nothing to look up
  submit(m, clock, bearing=190.0, speed=0.0, bearing_accuracy=90.0)
  m.step()
  assert not lookup.calls and m.evidence().status == "no_bearing"
  submit(m, clock, bearing=12.0, speed=10.0)
  m.step()
  assert lookup.calls[-1].bearing_deg == 12.0
  # stopped, GPS heading flipped: the approach bearing is kept
  submit(m, clock, bearing=192.0, speed=0.0)
  m.step()
  assert lookup.calls[-1].bearing_deg == 12.0 and lookup.calls[-1].speed == 0.0
  # moving with a poor bearing accuracy: kept too
  submit(m, clock, bearing=50.0, speed=10.0, bearing_accuracy=mc.MAX_BEARING_ACCURACY_DEG + 1)
  m.step()
  assert lookup.calls[-1].bearing_deg == 12.0


def test_a_kept_bearing_is_dropped_after_moving_or_ageing():
  # B6: after a turn at a crawl, or a long stop, the kept bearing says nothing about the direction of travel
  clock = Clock()
  lookup = fake_lookup(CLEAR)
  m = mc.MapCorroboration(lookup, clock=clock, start_thread=False)
  submit(m, clock, bearing=90.0, speed=10.0)
  m.step()
  assert m.evidence().kind is CLEAR
  # creeping 30 m round a corner with the bearing accuracy poor: no bearing, no clear answer for the wrong direction
  clock.t += 5.0
  submit(m, clock, lat=40.0 + (mc.BEARING_MAX_DISPLACEMENT_M + 5) / mc.METRES_PER_DEGREE_LAT, bearing=180.0, speed=1.0, bearing_accuracy=45.0)
  m.step()
  assert m.evidence().kind is UNKNOWN and m.evidence().status == "bearing_stale" and len(lookup.calls) == 1
  # a good bearing again restores it
  submit(m, clock, bearing=180.0, speed=10.0)
  m.step()
  assert lookup.calls[-1].bearing_deg == 180.0
  # ageing: stopped for longer than BEARING_MAX_AGE_S
  clock.t += mc.BEARING_MAX_AGE_S + 1.0
  submit(m, clock, bearing=0.0, speed=0.0, bearing_accuracy=90.0)
  m.step()
  assert m.evidence().status == "bearing_stale"


def test_a_failing_lookup_turns_the_map_off_for_the_drive():
  clock = Clock()

  def broken(sample):
    raise sqlite3.OperationalError("disk I/O error")

  m = mc.MapCorroboration(broken, clock=clock, start_thread=False)
  submit(m, clock)
  m.step()
  assert not m.available and m.evidence().kind is UNKNOWN
  submit(m, clock)
  m.step()
  assert m.evidence().kind is UNKNOWN


def test_the_thread_delivers_evidence_and_stops():
  done = threading.Event()
  lookup = fake_lookup()

  def noticing(sample):
    done.set()
    return lookup(sample)

  m = mc.MapCorroboration(noticing, clock=time.monotonic)
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, time.monotonic())
  assert done.wait(5.0)
  deadline = time.monotonic() + 5.0
  while m.evidence().kind is UNKNOWN and time.monotonic() < deadline:
    time.sleep(0.01)
  assert m.evidence().kind is AHEAD
  m.close()
  m._thread.join(5.0)
  assert not m._thread.is_alive()


def test_from_directory_without_databases_is_off(tmp_path):
  m = mc.MapCorroboration.from_directory(tmp_path)
  m._thread.join(5.0)
  assert not m.available
  assert mc.find_databases(tmp_path / "missing") == []


# --- the planner-side controller ----------------------------------------------------------------------------------------------

class Messages(dict):
  def __init__(self, *args, gps=None, **kwargs):
    super().__init__(*args, **kwargs)
    self.logMonoTime = {'modelV2': 100_000_000_000, 'gpsLocationSP': 99_980_000_000}
    self.recv_frame = {'gpsLocationSP': 1 if gps is not None else 0}
    if gps is not None:
      self['gpsLocationSP'] = gps


def messages(v_ego=22.0, accel=0.0, should_stop=False, v=None, x=None, standstill=False, gps=None, gas=False, buttons=(), lead=None):
  model = log.ModelDataV2.new_message(action={'desiredAcceleration': accel, 'shouldStop': should_stop})
  t = [i * 10 / 32 for i in range(33)]
  model.position = {'t': t, 'x': x if x is not None else [v_ego * ti for ti in t]}
  model.velocity = {'t': t, 'x': v if v is not None else [v_ego] * 33}
  cs = structs.CarState(vEgo=v_ego, standstill=standstill, gasPressed=gas,
                        buttonEvents=[structs.CarState.ButtonEvent(type=b, pressed=True) for b in buttons])
  sm = Messages({'carState': cs, 'modelV2': model}, gps=gps)
  if lead is not None:
    sm['radarState'] = log.RadarState.new_message(leadOne={'present': True, 'dRel': lead[0], 'vLead': lead[1]})
  return sm


def test_inputs_from_messages():
  sm = messages(v_ego=15.0, accel=-0.7, v=[15.0] * 20 + [0.0] * 13, standstill=False)
  inp = ctl.arbiter_inputs(sm, long_active=True, fcw=False, evidence=mc.Evidence(CLEAR, status="clear_mapped_road"))
  assert inp.plan_valid and inp.plan_v_min == 0.0 and inp.plan_x_end == pytest.approx(150.0) and inp.model_accel == pytest.approx(-0.7)
  assert inp.map_evidence is CLEAR and inp.long_active and not inp.standstill and inp.model_valid
  assert inp.control_kind == "" and not inp.driver_go and not inp.lead_stopped_close


def test_control_kind_and_distance_come_from_the_evidence_only_when_a_control_is_ahead():
  inp = ctl.arbiter_inputs(messages(), True, False, mc.Evidence(AHEAD, "all_way_stop", 12.0, True))
  assert inp.control_kind == "all_way_stop" and inp.control_distance_m == 12.0
  inp = ctl.arbiter_inputs(messages(), True, False, mc.Evidence(EXCLUDED, "stop", 12.0, False))
  assert inp.control_kind == ""


def test_the_drivers_go_is_the_gas_or_the_resume_path():
  assert ctl.arbiter_inputs(messages(gas=True), True, False, mc.UNKNOWN).driver_go
  for button in ctl.GO_BUTTONS:
    assert ctl.arbiter_inputs(messages(buttons=(button,)), True, False, mc.UNKNOWN).driver_go
  assert not ctl.arbiter_inputs(messages(buttons=(ctl.ButtonType.decelCruise,)), True, False, mc.UNKNOWN).driver_go
  released = messages()
  released['carState'].buttonEvents = [structs.CarState.ButtonEvent(type=ctl.ButtonType.resumeCruise, pressed=False)]
  assert not ctl.arbiter_inputs(released, True, False, mc.UNKNOWN).driver_go


def test_a_stopped_lead_close_ahead_is_an_interlock():
  assert ctl.arbiter_inputs(messages(lead=(8.0, 0.0)), True, False, mc.UNKNOWN).lead_stopped_close
  assert not ctl.arbiter_inputs(messages(lead=(8.0, 3.0)), True, False, mc.UNKNOWN).lead_stopped_close
  assert not ctl.arbiter_inputs(messages(lead=(ctl.LEAD_STOPPED_DISTANCE_M + 1, 0.0)), True, False, mc.UNKNOWN).lead_stopped_close
  assert not ctl.arbiter_inputs(messages(), True, False, mc.UNKNOWN).lead_stopped_close


def test_short_or_broken_plans_are_not_requests():
  sm = messages(v_ego=15.0, v=[0.0] * 5, x=[0.0] * 5)
  inp = ctl.arbiter_inputs(sm, True, False, mc.UNKNOWN)
  assert not inp.plan_valid and inp.plan_v_min == 15.0 and inp.plan_x_end == 0.0
  sm = messages(v_ego=15.0, accel=float("nan"), v=[float("nan")] * 33)
  inp = ctl.arbiter_inputs(sm, True, False, mc.UNKNOWN)
  assert not inp.plan_valid and inp.model_accel == 0.0


def test_service_ok_reads_the_submasters_tables():
  class SM(dict):
    alive = {'modelV2': True}
    valid = {'modelV2': False}
  assert not ctl.service_ok(SM(), 'modelV2')
  assert ctl.service_ok(SM(), 'radarState')  # not tracked: fine
  assert ctl.service_ok(messages(), 'modelV2')  # no tables at all: fine


def controller(enabled=True, lookup=None):
  params = host_env.MemoryParams({"RivPilotCombinedSpeed": enabled})
  return ctl.CombinedSpeedControl(params, mc.MapCorroboration(lookup, clock=lambda: 100.0, start_thread=False))


def test_setting_off_is_idle_and_publishes_what_the_planner_does():
  c = controller(enabled=False)
  out = c.idle(100.0, model_controls_speed=True)
  assert out.model_controls_speed and out.reason is arb.Reason.NONE and not out.hard and not out.go and not c.active
  msg = custom.LongitudinalPlanSP.new_message()
  c.publish(msg.combinedSpeed)
  assert not msg.combinedSpeed.enabled and msg.combinedSpeed.modelControls
  assert not c.idle(100.0, model_controls_speed=False).model_controls_speed


def test_setting_change_is_picked_up_on_the_refresh():
  c = controller(enabled=True)
  assert c.enabled
  c.params.put("RivPilotCombinedSpeed", False)
  assert c.enabled
  c.read_params()
  assert not c.enabled


def test_controller_runs_the_arbiter_and_publishes_through_capnp():
  c = controller()
  sm = messages(v_ego=15.0, accel=-0.8, v=[15.0] * 20 + [0.0] * 13)
  for _ in range(arb.ENTER_CONFIRM_FRAMES):
    out = c.update(sm, long_active=True, fcw=False, now=100.0)
  assert out.model_controls_speed and out.reason is arb.Reason.STOP_AHEAD and c.active
  msg = custom.LongitudinalPlanSP.new_message()
  c.publish(msg.combinedSpeed)
  with custom.LongitudinalPlanSP.from_bytes(msg.to_bytes()) as decoded:
    d = decoded.to_dict()["combinedSpeed"]
  assert d["enabled"] and d["modelControls"] and d["reason"] == "stopAhead" and d["mapEvidence"] == "unknown" and d["asking"]
  assert not d["mapAvailable"] and not d["suppressed"] and not d["go"] and d["mapStatus"] == "" and d["hold"] == "none" and not d["holdStop"]
  assert d["modelValid"] and d["mapLookaheadDistance"] == 0.0


def test_an_invalid_model_is_published_and_asks_for_nothing():
  c = controller()
  sm = messages(v_ego=15.0, accel=-0.8, v=[15.0] * 20 + [0.0] * 13)
  for _ in range(10):
    out = c.update(sm, True, False, 100.0, model_valid=False)
  assert not out.model_controls_speed and not out.asking
  msg = custom.LongitudinalPlanSP.new_message()
  c.publish(msg.combinedSpeed)
  assert not msg.combinedSpeed.modelValid


def test_a_sign_hold_is_published():
  c = controller()
  c.map.evidence = lambda now=None: mc.Evidence(AHEAD, "stop", 6.0, True, 100.0, "control_ahead", 60.0)
  sm = messages(v_ego=0.0, accel=0.0, should_stop=True, standstill=True, x=[0.0] * 33, v=[0.0] * 33)
  out = c.update(sm, True, False, 100.0)
  assert out.model_controls_speed and out.hold is arb.Hold.SIGN and out.hold_stop
  msg = custom.LongitudinalPlanSP.new_message()
  c.publish(msg.combinedSpeed)
  assert msg.combinedSpeed.hold == "sign" and msg.combinedSpeed.holdStop and msg.combinedSpeed.mapLookaheadDistance == 60.0
  # the resume press releases it
  sm = messages(v_ego=0.0, accel=0.5, standstill=True, x=[2.0 * i for i in range(33)], v=[0.0] * 33, buttons=(ctl.ButtonType.resumeCruise,))
  out = c.update(sm, True, False, 100.0)
  assert out.go and not out.hold_stop


def test_gps_is_handed_to_the_map_and_its_evidence_gates_the_model(monkeypatch):
  logged = []
  monkeypatch.setattr(ctl.cloudlog, "warning", lambda msg, *a, **k: logged.append(msg))
  lookup = fake_lookup(CLEAR)
  c = controller(lookup=lookup)
  gps = custom.GpsLocationSP.new_message(latitude=40.0, longitude=-105.0, speed=15.0, bearingDeg=10.0, horizontalAccuracy=1.0,
                                         bearingAccuracyDeg=1.0, hasFix=True, gpsOK=True)
  sm = messages(v_ego=15.0, accel=-0.8, gps=gps)
  c.update(sm, True, False, 100.0)
  assert lookup.calls == []  # the thread (here: step) does the lookup, not the planner frame
  c.map.step()
  assert lookup.calls[-1].lat == 40.0 and lookup.calls[-1].mono_time == pytest.approx(99.98)
  for _ in range(10):
    out = c.update(sm, True, False, 100.0)
  assert not out.model_controls_speed and out.suppressed and c.evidence.kind is CLEAR
  msg = custom.LongitudinalPlanSP.new_message()
  c.publish(msg.combinedSpeed)
  assert msg.combinedSpeed.mapEvidence == "clear" and msg.combinedSpeed.mapAvailable and msg.combinedSpeed.suppressed
  # B4: the refusal is logged once per episode
  assert len([m for m in logged if "refused by the map" in m]) == 1


def test_no_gps_message_yet_is_fine():
  c = controller(lookup=fake_lookup())
  assert not c.update(messages(), True, False, 100.0).model_controls_speed
  c.map.step()
  assert c.evidence.kind is UNKNOWN


@pytest.mark.parametrize("current,wanted,hard,go,reset,v_ego,expect", [
  (False, True, False, False, False, 0.0, (True, True)),  # the model comes in at any speed, eased
  (False, True, True, False, False, 20.0, (True, False)),  # a hard request is never eased
  (True, False, False, False, False, 20.0, (False, True)),  # hand-back at speed, eased
  (True, False, False, False, False, 4.0, None),  # never dropped at a crawl ...
  (True, False, False, True, False, 0.0, (False, True)),  # ... unless the stop is released
  (True, False, False, False, True, 0.0, (False, False)),  # or nothing is being controlled (no easing: state resets)
  (True, True, False, False, False, 20.0, None),  # no change
])
def test_switch_rule(current, wanted, hard, go, reset, v_ego, expect):
  s = ctl.switch_model(current, wanted, hard, go, reset, v_ego)
  if expect is None:
    assert not s.switched and s.model_controls_speed is current
  else:
    assert s.switched and (s.model_controls_speed, s.blending) == expect


# --- registration and the on-screen states ----------------------------------------------------------------------------------

LIMITATION = "A stop sign or light the map does not know about is not stopped for"


def test_setting_registered_on_by_default_offered_parked_only_and_states_the_limitation():
  keys = (ROOT / "openpilot/common/params_keys.h").read_text()
  assert '{"RivPilotCombinedSpeed", {PERSISTENT | BACKUP, BOOL, "1"}},' in keys
  schema = json.loads((ROOT / "openpilot/sunnypilot/sunnylink/settings_ui.json").read_text())
  cruise = next(p for p in schema["panels"] if p["id"] == "cruise")
  items = [i for s in cruise["sections"] for i in s.get("items", [])]
  item = next(i for i in items if i.get("key") == "RivPilotCombinedSpeed")
  assert item["widget"] == "toggle" and {"type": "offroad_only"} in item["enablement"]
  assert LIMITATION in item["description"] and "NO MAP" in item["description"]
  for ui in ("openpilot/selfdrive/ui/mici/layouts/settings/driving.py", "openpilot/selfdrive/ui/sunnypilot/layouts/settings/cruise.py"):
    text = (ROOT / ui).read_text()
    assert '"RivPilotCombinedSpeed"' in text
    flat = text.replace('\\n" +', '').replace('" +', '').replace('"', '').replace("\n", " ")
    assert " ".join(flat.split()).count(LIMITATION) >= 1, ui


def test_plannerd_subscribes_to_the_fused_fix():
  text = (ROOT / "openpilot/selfdrive/controls/plannerd.py").read_text()
  assert "'gpsLocationSP']" in text and '"gpsLocationSP"]' in text
  assert ctl.GPS_SERVICE == "gpsLocationSP"


def test_huds_show_the_model_and_the_refused_states():
  # the UI modules pull in raylib, which the host cannot load: the states are checked in the text
  msb = (ROOT / "openpilot/selfdrive/ui/sunnypilot/onroad/model_speed_button.py").read_text()
  assert 'REFUSED_LABEL = "NO MAP"' in msb and "REFUSED_COLOR = rl.Color(0xff, 0x4d, 0x4d, 0xff)" in msb
  assert "def model_refused(sm, received: bool, engaged: bool) -> bool:" in msb
  assert "return bool(combined.enabled and combined.suppressed)" in msb
  for hud in ("openpilot/selfdrive/ui/sunnypilot/mici/onroad/hud_renderer.py", "openpilot/selfdrive/ui/sunnypilot/onroad/hud_renderer.py"):
    text = (ROOT / hud).read_text()
    assert "model_has_speed(" in text and "MODEL_ACTIVE_COLOR" in text
    assert "model_refused(" in text and "REFUSED_COLOR" in text and "REFUSED_LABEL" in text
    # the refused state is decided before the amber one
    assert text.index("model_refused(") < text.index("model_has_speed(")
  assert "set_speed_label" in (ROOT / "openpilot/selfdrive/ui/mici/onroad/hud_renderer.py").read_text()
