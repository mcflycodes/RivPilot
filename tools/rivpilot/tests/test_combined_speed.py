"""RivPilot combined speed control: cruise holds the set speed; the driving model gets the speed only for a reason.

Drives the real arbiter, map classification, lookup thread, planner-side controller and switch rule. No solver, no
messaging socket: the planner's own update is covered on a scons host by
openpilot/sunnypilot/selfdrive/controls/lib/tests/test_model_controls_speed.py, which is constructed with these pieces.
Owner requirement (2026-12-08): predictable driving, predictable stops at lights and signs, no 48 in a 65 without a
reason such as a car ahead.
"""
import ast
import json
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
from tools.rivpilot.osm.lookup import Control, LookupResult, LookupStatus

ROOT = Path(__file__).resolve().parents[3]
UNKNOWN, AHEAD, CLEAR, EXCLUDED = arb.MapEvidence.UNKNOWN, arb.MapEvidence.CONTROL_AHEAD, arb.MapEvidence.CLEAR, arb.MapEvidence.EXCLUDED


def inputs(v_ego=22.0, accel=0.0, should_stop=False, plan_x_end=None, plan_v_min=None, plan_valid=True, fcw=False,
           evidence=UNKNOWN, standstill=False, long_active=True):
  # a flat plan at the current speed unless told otherwise (10 s horizon)
  plan_x_end = 10.0 * v_ego if plan_x_end is None else plan_x_end
  plan_v_min = v_ego if plan_v_min is None else plan_v_min
  return arb.ArbiterInputs(v_ego=v_ego, long_active=long_active, model_accel=accel, model_should_stop=should_stop,
                           plan_x_end=plan_x_end, plan_v_min=plan_v_min, plan_valid=plan_valid, fcw=fcw, map_evidence=evidence,
                           standstill=standstill)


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


@pytest.mark.parametrize("fcw,accel,reason", [(False, arb.HARD_BRAKE_ACCEL, arb.Reason.HARD_BRAKE), (True, 0.0, arb.Reason.FCW)])
def test_hard_requests_come_in_at_once_whatever_the_map(fcw, accel, reason):
  a = arb.SpeedArbiter()
  out = a.update(inputs(v_ego=20.0, accel=accel, fcw=fcw, evidence=CLEAR))
  assert out.model_controls_speed and out.hard and out.reason is reason and not out.suppressed


def test_comfort_braking_below_the_hard_threshold_is_still_gated():
  a = arb.SpeedArbiter()
  out = run(a, inputs(v_ego=20.0, accel=-1.5, evidence=CLEAR), 50)
  assert not out.model_controls_speed and out.suppressed


def test_standstill_puts_the_model_in_at_once_and_its_go_hands_back():
  a = arb.SpeedArbiter()
  hold = inputs(v_ego=0.0, accel=0.0, should_stop=True, plan_x_end=4.0, plan_v_min=0.0, evidence=CLEAR, standstill=True)
  out = a.update(hold)
  assert out.model_controls_speed and out.reason is arb.Reason.STANDSTILL and not out.suppressed
  run(a, hold, 100)
  go = inputs(v_ego=0.0, accel=0.5, should_stop=False, plan_x_end=45.0, plan_v_min=0.0, evidence=CLEAR, standstill=True)
  out = run(a, go, arb.GO_CONFIRM_FRAMES - 1)
  assert out.model_controls_speed and not out.go
  out = run(a, go, 1)
  assert not out.model_controls_speed and out.go
  # still stopped and the go holds: cruise keeps it; the model asking again (red after start) brings it back
  assert not run(a, go, 10).model_controls_speed
  out = a.update(hold)
  assert out.model_controls_speed and out.reason is arb.Reason.STANDSTILL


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


def test_no_hand_back_at_a_crawl_without_the_models_go():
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
    ev = mc.classify(LookupResult(LookupStatus.CONTROL_AHEAD, control=control(applies=applies)))
    assert ev.kind is AHEAD and ev.control_kind == "signal" and ev.distance_m == 40.0 and ev.applies is applies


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
  ev = mc.classify(LookupResult(status), inside_extent=True)
  assert ev.kind is UNKNOWN and ev.status == status.value


def test_no_coverage_is_clear_only_inside_a_database_extent():
  assert mc.classify(LookupResult(LookupStatus.NO_COVERAGE), inside_extent=True).kind is CLEAR
  assert mc.classify(LookupResult(LookupStatus.NO_COVERAGE), inside_extent=False).kind is UNKNOWN
  assert mc.classify(LookupResult(LookupStatus.NO_COVERAGE, passed_control=control(distance=-5.0)), inside_extent=True).kind is AHEAD


def test_padding_covers_the_lookahead():
  # the no_coverage inference holds only while the compiler keeps more road around a control than the lookup walks.
  # build.py needs osmium, so its constant is read from the source
  from tools.rivpilot.osm import lookup
  tree = ast.parse((ROOT / "tools/rivpilot/osm/build.py").read_text())
  padding = next(n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "PADDING" for t in n.targets))
  assert ast.unparse(padding) == f"range(-{mc.PADDING_CELLS}, {mc.PADDING_CELLS + 1})"
  assert mc.PADDING_CELLS * mc.CELL_DEG * mc.METRES_PER_DEGREE_LAT * 0.65 > lookup.MAX_LOOKAHEAD_M  # cos(49.4 degrees), the northern US


def test_extent_is_read_from_the_tile_table_with_a_margin(tmp_path):
  path = tmp_path / "x.sqlite3"
  with sqlite3.connect(path) as db:
    db.execute("CREATE TABLE tile(x INTEGER NOT NULL, y INTEGER NOT NULL, data BLOB NOT NULL, PRIMARY KEY(x, y)) WITHOUT ROWID")
    db.executemany("INSERT INTO tile VALUES (?, ?, ?)", [(-105100, 40000, b""), (-105000, 40100, b"")])
  ext = mc.read_extent(path)
  # cell -105000 spans -105.000 to -104.999; four cells of margin come off each edge
  assert ext == mc.Extent(-105.096, -105.003, 40.004, 40.097)
  assert ext.contains(40.05, -105.05) and not ext.contains(40.001, -105.05) and not ext.contains(40.05, -105.098)
  with sqlite3.connect(tmp_path / "empty.sqlite3") as db:
    db.execute("CREATE TABLE tile(x INTEGER NOT NULL, y INTEGER NOT NULL, data BLOB NOT NULL, PRIMARY KEY(x, y)) WITHOUT ROWID")
  assert mc.read_extent(tmp_path / "empty.sqlite3") is None


# --- the lookup thread ------------------------------------------------------------------------------------------------------

class Clock:
  def __init__(self):
    self.t = 100.0

  def __call__(self):
    return self.t


def fake_lookup(kind=AHEAD):
  calls = []

  def lookup(sample):
    calls.append(sample)
    return mc.Evidence(kind, "signal", 50.0, True, sample.mono_time, "control_ahead")

  lookup.calls = calls
  return lookup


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
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, clock.t)
  m.step()
  ev = m.evidence()
  assert ev.kind is AHEAD and ev.mono_time == 100.0
  clock.t += mc.MAX_EVIDENCE_AGE_S + 0.1
  assert m.evidence().kind is UNKNOWN and m.evidence().status == "stale_evidence"
  m.step()  # the sample is as old as the evidence: not looked up again
  assert m.evidence().status == "stale_fix"


def test_a_definite_answer_holds_through_a_brief_unknown_lookup():
  clock = Clock()
  answers = [mc.Evidence(CLEAR, mono_time=100.0, status="clear_mapped_road"), mc.Evidence(UNKNOWN, status="no_road_match"),
             mc.Evidence(UNKNOWN, status="no_road_match"), mc.Evidence(AHEAD, "stop", 30.0, True, 102.5, "control_ahead")]
  m = mc.MapCorroboration(lambda sample: answers.pop(0), clock=clock, start_thread=False)
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, clock.t)
  m.step()
  assert m.evidence().kind is CLEAR
  clock.t += 0.5
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, clock.t)
  m.step()
  ev = m.evidence()
  assert ev.kind is CLEAR and ev.status == "held:no_road_match"
  clock.t += 2.0  # the definite answer is older than MAX_EVIDENCE_AGE_S now
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, clock.t)
  m.step()
  assert m.evidence().kind is UNKNOWN and m.evidence().status == "no_road_match"
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, clock.t)
  m.step()
  assert m.evidence().kind is AHEAD


def test_unusable_fixes_clear_the_sample():
  clock = Clock()
  lookup = fake_lookup()
  m = mc.MapCorroboration(lookup, clock=clock, start_thread=False)
  m.submit(40.0, -105.0, 10.0, 15.0, mc.MAX_HORIZONTAL_ACCURACY_M + 1, 1.0, True, clock.t)
  m.step()
  assert not lookup.calls and m.evidence().status == "no_fix"
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, False, clock.t)
  m.step()
  assert not lookup.calls
  m.submit(float("nan"), -105.0, 10.0, 15.0, 1.0, 1.0, True, clock.t)
  m.step()
  assert not lookup.calls


def test_bearing_is_the_last_moving_bearing():
  clock = Clock()
  lookup = fake_lookup()
  m = mc.MapCorroboration(lookup, clock=clock, start_thread=False)
  # stopped with no bearing history: nothing to look up
  m.submit(40.0, -105.0, 190.0, 0.0, 1.0, 90.0, True, clock.t)
  m.step()
  assert not lookup.calls
  m.submit(40.0, -105.0, 12.0, 10.0, 1.0, 1.0, True, clock.t)
  m.step()
  assert lookup.calls[-1].bearing_deg == 12.0
  # stopped, GPS heading flipped: the approach bearing is kept
  m.submit(40.0, -105.0, 192.0, 0.0, 1.0, 1.0, True, clock.t)
  m.step()
  assert lookup.calls[-1].bearing_deg == 12.0 and lookup.calls[-1].speed == 0.0
  # moving with a poor bearing accuracy: kept too
  m.submit(40.0, -105.0, 50.0, 10.0, 1.0, mc.MAX_BEARING_ACCURACY_DEG + 1, True, clock.t)
  m.step()
  assert lookup.calls[-1].bearing_deg == 12.0


def test_a_failing_lookup_turns_the_map_off_for_the_drive():
  clock = Clock()

  def broken(sample):
    raise sqlite3.OperationalError("disk I/O error")

  m = mc.MapCorroboration(broken, clock=clock, start_thread=False)
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, clock.t)
  m.step()
  assert not m.available and m.evidence().kind is UNKNOWN
  m.submit(40.0, -105.0, 10.0, 15.0, 1.0, 1.0, True, clock.t)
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


def messages(v_ego=22.0, accel=0.0, should_stop=False, v=None, x=None, standstill=False, gps=None):
  model = log.ModelDataV2.new_message(action={'desiredAcceleration': accel, 'shouldStop': should_stop})
  t = [i * 10 / 32 for i in range(33)]
  model.position = {'t': t, 'x': x if x is not None else [v_ego * ti for ti in t]}
  model.velocity = {'t': t, 'x': v if v is not None else [v_ego] * 33}
  cs = structs.CarState(vEgo=v_ego, standstill=standstill)
  return Messages({'carState': cs, 'modelV2': model}, gps=gps)


def test_inputs_from_messages():
  sm = messages(v_ego=15.0, accel=-0.7, v=[15.0] * 20 + [0.0] * 13, standstill=False)
  inp = ctl.arbiter_inputs(sm, long_active=True, fcw=False, map_evidence=CLEAR)
  assert inp.plan_valid and inp.plan_v_min == 0.0 and inp.plan_x_end == pytest.approx(150.0) and inp.model_accel == pytest.approx(-0.7)
  assert inp.map_evidence is CLEAR and inp.long_active and not inp.standstill


def test_short_or_broken_plans_are_not_requests():
  sm = messages(v_ego=15.0, v=[0.0] * 5, x=[0.0] * 5)
  inp = ctl.arbiter_inputs(sm, True, False, UNKNOWN)
  assert not inp.plan_valid and inp.plan_v_min == 15.0 and inp.plan_x_end == 0.0
  sm = messages(v_ego=15.0, accel=float("nan"), v=[float("nan")] * 33)
  inp = ctl.arbiter_inputs(sm, True, False, UNKNOWN)
  assert not inp.plan_valid and inp.model_accel == 0.0


def controller(enabled=True, lookup=None):
  params = host_env.MemoryParams({"RivPilotCombinedSpeed": enabled})
  return ctl.CombinedSpeedControl(params, mc.MapCorroboration(lookup, clock=lambda: 100.0, start_thread=False))


def test_setting_off_is_always_the_model():
  c = controller(enabled=False)
  out = c.update(messages(v_ego=22.0), long_active=True, fcw=False, now=100.0)
  assert out.model_controls_speed and out.reason is arb.Reason.NONE and not out.hard and not out.go
  msg = custom.LongitudinalPlanSP.new_message()
  c.publish(msg.combinedSpeed)
  assert not msg.combinedSpeed.enabled and msg.combinedSpeed.modelControls


def test_setting_change_is_picked_up_on_the_refresh():
  c = controller(enabled=True)
  assert not c.update(messages(), True, False, 100.0).model_controls_speed
  c.params.put("RivPilotCombinedSpeed", False)
  assert not c.update(messages(), True, False, 100.0).model_controls_speed
  c.read_params()
  assert c.update(messages(), True, False, 100.0).model_controls_speed


def test_controller_runs_the_arbiter_and_publishes_through_capnp():
  c = controller()
  sm = messages(v_ego=15.0, accel=-0.8, v=[15.0] * 20 + [0.0] * 13)
  for _ in range(arb.ENTER_CONFIRM_FRAMES):
    out = c.update(sm, long_active=True, fcw=False, now=100.0)
  assert out.model_controls_speed and out.reason is arb.Reason.STOP_AHEAD
  msg = custom.LongitudinalPlanSP.new_message()
  c.publish(msg.combinedSpeed)
  with custom.LongitudinalPlanSP.from_bytes(msg.to_bytes()) as decoded:
    d = decoded.to_dict()["combinedSpeed"]
  assert d["enabled"] and d["modelControls"] and d["reason"] == "stopAhead" and d["mapEvidence"] == "unknown" and d["asking"]
  assert not d["mapAvailable"] and not d["suppressed"] and not d["go"] and d["mapStatus"] == ""


def test_gps_is_handed_to_the_map_and_its_evidence_gates_the_model():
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
  (True, False, False, True, False, 0.0, (False, True)),  # ... unless the model says go
  (True, False, False, False, True, 0.0, (False, False)),  # or nothing is being controlled (no easing: state resets)
  (True, True, False, False, False, 20.0, None),  # no change
])
def test_switch_rule(current, wanted, hard, go, reset, v_ego, expect):
  s = ctl.switch_model(current, wanted, hard, go, reset, v_ego)
  if expect is None:
    assert not s.switched and s.model_controls_speed is current
  else:
    assert s.switched and (s.model_controls_speed, s.blending) == expect


# --- registration -----------------------------------------------------------------------------------------------------------

def test_setting_registered_on_by_default_and_offered_parked_only():
  keys = (ROOT / "openpilot/common/params_keys.h").read_text()
  assert '{"RivPilotCombinedSpeed", {PERSISTENT | BACKUP, BOOL, "1"}},' in keys
  schema = json.loads((ROOT / "openpilot/sunnypilot/sunnylink/settings_ui.json").read_text())
  cruise = next(p for p in schema["panels"] if p["id"] == "cruise")
  items = [i for s in cruise["sections"] for i in s.get("items", [])]
  item = next(i for i in items if i.get("key") == "RivPilotCombinedSpeed")
  assert item["widget"] == "toggle" and {"type": "offroad_only"} in item["enablement"]
  for ui in ("openpilot/selfdrive/ui/mici/layouts/settings/driving.py", "openpilot/selfdrive/ui/sunnypilot/layouts/settings/cruise.py"):
    assert '"RivPilotCombinedSpeed"' in (ROOT / ui).read_text()


def test_plannerd_subscribes_to_the_fused_fix():
  text = (ROOT / "openpilot/selfdrive/controls/plannerd.py").read_text()
  assert "'gpsLocationSP']" in text and '"gpsLocationSP"]' in text
  assert ctl.GPS_SERVICE == "gpsLocationSP"


def test_huds_colour_the_set_speed_from_the_published_decision():
  for hud in ("openpilot/selfdrive/ui/sunnypilot/mici/onroad/hud_renderer.py", "openpilot/selfdrive/ui/sunnypilot/onroad/hud_renderer.py"):
    text = (ROOT / hud).read_text()
    assert "model_has_speed(" in text and "MODEL_ACTIVE_COLOR" in text
  button = (ROOT / "openpilot/selfdrive/ui/sunnypilot/onroad/model_speed_button.py").read_text()
  assert "combined.enabled and combined.modelControls" in button
