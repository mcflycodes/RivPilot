"""Planner replay oracle on the synthetic drive: the real planner stack, the contract tracker and the metrics.

Everything is scripted (tools/rivpilot/replay/oracle_fixture.py): no log, no coordinates, no route. The suite pins
the recorded-plan and synthetic-seam approximations and checks they say so; the native solver has its own suite under
tools/rivpilot/acados/ and, on a host that built one, is loaded only from a --native-solver-dir.
"""
import json
import math
import subprocess
from dataclasses import fields
from pathlib import Path

import pytest

from . import host_env  # noqa: F401
from openpilot.common.constants import CV
from tools.rivpilot.replay import oracle_fixture as fx, oracle_metrics as om, planner_oracle as po

MPH = CV.MPH_TO_MS


def _run(events, tmp_path, name, mode="open", settings=None, evidence=None, baseline=None, **config):
  config.setdefault("mpc", "synthetic" if mode == "closed" else "recorded")  # the approximation paths, whatever the host holds
  cfg = po.OracleConfig(mode=mode, settings=settings or {}, evidence=evidence, label=name, **config)
  metrics = po.run_segments(cfg, "synthetic", [(0, events)], tmp_path / name, baseline=baseline)
  rows = po.read_frames(tmp_path / name / "frames.csv")
  return metrics, rows


def _by_phase(rows, phase):
  return fx.phase_frames(rows, phase)


@pytest.fixture(scope="module")
def drive():
  return fx.synthetic_drive()


@pytest.fixture(scope="module")
def warning(drive, tmp_path_factory):
  """The drive replayed with its own configuration (SLA Warning, combined off): shared by the tests that read it."""
  return _run(drive, tmp_path_factory.mktemp("shared"), "warning")


def test_open_loop_reproduces_the_recorded_publication(drive, warning, tmp_path):
  metrics, rows = warning
  run = metrics["run"]
  assert run["solver"] == "recorded" and run["solver_is_approximation"] is True
  assert "approximation" in run["solver_label"]
  assert "approximation" in (Path(metrics["run"]["out"]) / "report.md").read_text()
  assert run["settings"]["SpeedLimitMode"] == "2" and run["settings"]["RivPilotCombinedSpeed"] == "False"
  rep = metrics["reproduction"]
  assert rep["frames"] > 1100
  # the scripted publication only approximates this stack (no accel-boost bias, ties broken by script), so the
  # comparison is loose here and exact below
  assert rep["should_stop_match"] == 1.0 and rep["a_target_mean_abs"] <= 0.06 and rep["source_match"] >= 0.45, rep
  # a drive recorded by this very stack reproduces exactly: feed the run's own publication back as the log
  recorded = {i: (float(r["a_target"]), r["plan_source"], r["should_stop"] == "True", float(r["v_target"])) for i, r in enumerate(rows)}
  metrics2, rows2 = _run(fx.synthetic_drive(recorded_plans=recorded), tmp_path, "warning-2")
  rep2 = metrics2["reproduction"]
  assert rep2["a_target_within_tol"] >= 0.995 and rep2["a_target_max_abs"] <= 0.2, rep2
  assert rep2["source_match"] >= 0.995 and rep2["v_target_match"] >= 0.995 and rep2["sla_state_match"] >= 0.995, rep2
  assert [r["a_target"] for r in rows2] == [r["a_target"] for r in rows]  # deterministic
  # SLA Warning never takes the target; the published target is the driver selection
  assert metrics["authority"]["sla_active_fraction"] == 0.
  assert metrics["contract"]["states"] == {"assist_off": 1.0}
  assert all(abs(float(r["v_target"]) - 65 * MPH) < 1e-6 for r in rows if r["long_active"] == "True")
  assert all(r["contract_state"] == "assist_off" for r in rows)


def test_quiet_slowdown_is_an_unexplained_deficit(tmp_path):
  events = fx.synthetic_drive(fx.Script(duration_s=40., lead=False, recovery_accel=0.))
  metrics, rows = _run(events, tmp_path, "quiet")
  deficits = metrics["deficits"]
  assert len(deficits) == 1, deficits
  ep = deficits[0]
  assert ep["explained"] is False and ep["reason_fraction"] < 0.2
  assert ep["duration_s"] > 30. and ep["model_source_fraction"] > 0.9
  assert metrics["deficit_summary"]["unexplained"] == 1
  quiet = [r for r in _by_phase(rows, "quiet_slowdown") if r["long_active"] == "True"]
  assert quiet and all(r["plan_source"] == "e2e" and r["reason"] == "none" for r in quiet[40:])
  # the frame row carries every candidate the planner chose between
  sample = quiet[100]
  assert float(sample["a_model_raw"]) == pytest.approx(-0.2, abs=1e-6)
  assert float(sample["a_e2e"]) == pytest.approx(-0.2, abs=1e-6)  # the plan slows, so no accel-boost bias
  assert float(sample["a_target"]) == pytest.approx(float(sample["a_e2e"]), abs=1e-6)
  assert float(sample["a_cruise"]) > float(sample["a_target"]) and float(sample["a_mpc"]) > float(sample["a_target"])
  assert sample["winner"] == "model" and sample["limiter"] == "none"
  # the planner's own no-silent-slowdown guard (PR #47) sees the same quiet deficit and alerts; the row carries it
  alerted = [r for r in quiet if r["guard_alert"] == "True"]
  assert alerted and float(alerted[0]["t"]) - float(quiet[0]["t"]) >= om.DEFICIT_S - 0.1, (len(alerted), alerted[:1])
  assert all("none" not in r["guard_reasons"].split(",") or r["guard_reasons"] == "" for r in alerted)
  di = metrics["deficit_intervals"]
  assert di["silent_over_deadline"] == 0 and di["longest_silent_s"] <= om.DEFICIT_S and di["announced_seconds"] > 20., di
  assert metrics["acceptance"]["deficits"] == om.PASS and metrics["acceptance"]["lead"] == om.INCONCLUSIVE  # no baseline: no lead evidence
  assert metrics["acceptance"]["tracking"] == om.FAIL and metrics["acceptance"]["overall"] == om.FAIL  # 24 mph under on settled frames
  assert not metrics["acceptance"]["evidence"]["eligible"]  # the recorded solve is an approximation: diagnostic


def test_lead_and_recovery_are_evidence_backed(warning):
  metrics, rows = warning
  lead = metrics["lead"]
  assert lead["episodes"] == 1
  ep = lead["per_episode"][0]
  assert ep["min_a_target"] <= -0.7 and ep["min_gap_m"] < 50. and ep["brake_onset_s"] <= 0.5
  reasons = om.reasons_by_frame(rows)

  def covered(phase, reason, until=None):
    frames = [r for r in _by_phase(rows, phase) if r["long_active"] == "True" and (until is None or float(r["t"]) < 1000. + until)]
    return sum(1 for r in frames if reason in reasons[r["t"]]) / len(frames)

  assert covered("lead", "lead") >= 0.9
  assert covered("recovery", "recovery", until=55.) >= 0.9  # the climb back after the lead, inside the recovery allowance
  assert covered("quiet_slowdown", "lead") + covered("quiet_slowdown", "recovery") <= 0.2


def test_driver_and_degraded_frames_are_attributed(tmp_path):
  events = fx.synthetic_drive(fx.Script(duration_s=25., lead=False, disengage_s=(12., 16.), radar_invalid_s=(17., 19.)))
  metrics, rows = _run(events, tmp_path, "driver")
  t0 = 1000.
  during = [r for r in rows if t0 + 12.5 <= float(r["t"]) < t0 + 15.5]
  assert during and all(r["long_active"] == "False" and r["gas"] == "True" for r in during)
  after = [r for r in rows if t0 + 17.5 <= float(r["t"]) < t0 + 18.5]
  assert after and all(r["radar_valid"] == "False" for r in after)
  reasons = om.reasons_by_frame(rows)
  assert all("driver" in reasons[r["t"]] for r in during)
  assert all("degraded" in reasons[r["t"]] for r in after)
  assert metrics["frames"] == len(rows)


def test_assist_targets_the_limit_within_the_contract(tmp_path):
  events = fx.synthetic_drive(fx.Script(limit_mph=55., set_mph=65.))
  metrics, rows = _run(events, tmp_path, "assist", settings={"SpeedLimitMode": "3"})
  c = metrics["contract"]
  assert c["frames_checked"] > 800 and c["violations"] == 0, c
  assert c["states"]["fresh"] > 0.7 and "no_limit" in c["states"]
  fresh = [r for r in rows if r["contract_state"] == "fresh"]
  assert all(abs(float(r["contract_target"]) - 55 * MPH) < 1e-6 for r in fresh)
  assert all(abs(float(r["v_target"]) - 55 * MPH) < 1e-6 for r in fresh[60:]), {r["v_target"] for r in fresh[60:]}
  assert all(r["sla_state"] == "active" for r in fresh[60:])
  assert metrics["authority"]["sla_active_fraction"] > 0.8
  # the limit qualifies HOLD seconds after the first live message (limit_from_s)
  first_fresh = min(float(r["t"]) for r in fresh) - 1000.
  assert 12. <= first_fresh <= 13.1, first_fresh


def test_assist_offset_above_selection_is_capped_by_the_contract(tmp_path):
  # a limit + offset above the driver's selection: the build-4 contract (PR #46) caps the target at the selection, and
  # the oracle checks every Assist-on frame against it; the build-3 stack followed the limit here and was reported
  events = fx.synthetic_drive(fx.Script(duration_s=30., limit_mph=60., set_mph=60.))
  metrics, rows = _run(events, tmp_path, "offset", settings={"SpeedLimitMode": "3", "SpeedLimitOffsetType": "2", "SpeedLimitValueOffset": "10"})
  c = metrics["contract"]
  assert c["frames_checked"] > 400 and c["violations"] == 0 and c["status"] == om.PASS, c
  fresh = [r for r in rows if r["contract_state"] == "fresh"]
  assert fresh and all(abs(float(r["contract_target"]) - 60 * MPH) < 1e-6 for r in fresh)
  assert all(float(r["v_target"]) <= 60 * MPH + 1e-6 for r in fresh)
  # the check itself still bites: a published target above the contract is a violation
  rows[len(rows) // 2]["v_target"] = str(66 * MPH)
  assert om.contract_check(rows)["violations"] == 1


def test_limit_loss_retains_the_target(tmp_path):
  events = fx.synthetic_drive(fx.Script(duration_s=45., limit_mph=55., set_mph=65., limit_until_s=30.))
  metrics, rows = _run(events, tmp_path, "loss", settings={"SpeedLimitMode": "3"})
  states = metrics["contract"]["states"]
  assert "fresh" in states and "lost_retained" in states, states
  assert metrics["contract"]["violations"] == 0
  retained = [r for r in rows if r["contract_state"] == "lost_retained"]
  assert all(abs(float(r["contract_target"]) - 55 * MPH) < 1e-6 for r in retained)
  # the stack holds the applied target through the loss (device-patch sla-loss), never raising back to the selection
  assert all(float(r["v_target"]) <= 55 * MPH + 1e-6 for r in retained)
  first_lost = min(float(r["t"]) for r in retained) - 1000.
  assert 31. <= first_lost <= 34., first_lost


def test_contract_tracker_caps_by_selection_and_retains_through_loss(monkeypatch):
  """The build-4 contract on its own: fresh = min(selection, limit + offset), lost = the retained target capped by
  the selection; deliberate speed-up releases stale authority, and forced slowdown wins."""
  tracker = po.ContractTracker(assist=True, offset_type=0, offset_value=0., metric=False, gps_service="gpsLocation")
  limit = {"value": 0.}
  monkeypatch.setattr(tracker, "current_map_limit", lambda sm, now: limit["value"])
  hold, grace = po.limit_freshness.HOLD, po.limit_freshness.GRACE
  assert tracker.update(None, 0., 65 * MPH, True, False) == (pytest.approx(65 * MPH), "no_limit")
  limit["value"] = 55 * MPH
  assert tracker.update(None, 1., 65 * MPH, True, False)[1] == "no_limit"  # not yet HOLD seconds current
  assert tracker.update(None, 1. + hold, 65 * MPH, True, False) == (pytest.approx(55 * MPH), "fresh")
  assert tracker.update(None, 2. + hold, 50 * MPH, True, False) == (pytest.approx(50 * MPH), "fresh")  # the selection caps too
  limit["value"] = 0.
  assert tracker.update(None, 3. + hold, 50 * MPH, True, False)[1] == "fresh"  # inside GRACE
  lost = 3. + hold + grace + 0.1
  assert tracker.update(None, lost, 50 * MPH, True, False) == (pytest.approx(50 * MPH), "lost_retained")
  # A deliberate speed-up releases the held cap; later selection changes follow the driver.
  assert tracker.update(None, lost + 1., 75 * MPH, True, False) == (pytest.approx(75 * MPH), "no_limit")
  assert tracker.update(None, lost + 2., 45 * MPH, True, False) == (pytest.approx(45 * MPH), "no_limit")
  assert tracker.update(None, lost + 3., 65 * MPH, True, True) == (0., "forced")
  assert tracker.update(None, lost + 4., 65 * MPH, False, False) == (pytest.approx(65 * MPH), "disengaged")
  assert tracker.update(None, lost + 5., 65 * MPH, True, False) == (pytest.approx(65 * MPH), "no_limit")  # released by disengaging
  off = po.ContractTracker(assist=False, offset_type=0, offset_value=0., metric=False, gps_service="gpsLocation")
  assert off.update(None, 0., 65 * MPH, True, False) == (pytest.approx(65 * MPH), "assist_off")


def test_contract_tracker_forced_slowdown_wins_with_assist_off_and_on(monkeypatch):
  for assist in (False, True):
    tracker = po.ContractTracker(assist=assist, offset_type=0, offset_value=0., metric=False, gps_service="gpsLocation")
    monkeypatch.setattr(tracker, "current_map_limit", lambda sm, now: 55 * MPH)
    assert tracker.update(None, 0., 65 * MPH, True, True) == (0., "forced"), assist
    assert tracker.update(None, 1., 65 * MPH, False, True) == (0., "forced"), assist
  # and the hold kept running underneath: once the forced slowdown ends the fresh limit applies at once
  assert tracker.update(None, 1. + po.limit_freshness.HOLD, 65 * MPH, True, False) == (pytest.approx(55 * MPH), "fresh")


def test_contract_tracker_retention_is_the_limit_target_capped_by_the_current_selection(monkeypatch):
  """Selection caps retention until a deliberate raise above the cap; fresh qualification restores SLA."""
  tracker = po.ContractTracker(assist=True, offset_type=0, offset_value=0., metric=False, gps_service="gpsLocation")
  limit = {"value": 55 * MPH}
  monkeypatch.setattr(tracker, "current_map_limit", lambda sm, now: limit["value"])
  hold, grace = po.limit_freshness.HOLD, po.limit_freshness.GRACE
  tracker.update(None, 0., 50 * MPH, True, False)
  assert tracker.update(None, hold, 50 * MPH, True, False) == (pytest.approx(50 * MPH), "fresh")  # selection below the limit
  limit["value"] = 0.
  lost = hold + grace + 0.1
  assert tracker.update(None, lost, 50 * MPH, True, False) == (pytest.approx(50 * MPH), "lost_retained")
  assert tracker.update(None, lost + 1., 65 * MPH, True, False) == (pytest.approx(65 * MPH), "no_limit")  # deliberate release
  assert tracker.update(None, lost + 2., 52 * MPH, True, False) == (pytest.approx(52 * MPH), "no_limit")  # follows the selection
  limit["value"] = 35 * MPH
  tracker.update(None, lost + 3., 65 * MPH, True, False)
  assert tracker.update(None, lost + 3. + hold, 65 * MPH, True, False) == (pytest.approx(35 * MPH), "fresh")


def test_combined_on_keeps_lead_safety_against_the_baseline(drive, warning, tmp_path):
  base, _ = warning
  metrics, rows = _run(drive, tmp_path, "combined", settings={"SpeedLimitMode": "3", "RivPilotCombinedSpeed": "1"}, evidence="clear", baseline=base)
  auth = metrics["authority"]
  assert auth["combined_active_fraction"] > 0.95 and auth["model_controls_fraction"] < 0.9
  assert metrics["run"]["evidence"] == "clear" and metrics["run"]["overrides"]["RivPilotCombinedSpeed"] == "1"
  lead = metrics["lead"]
  assert lead["status"] == om.PASS and lead["baseline_episodes"] == 1 and lead["matched"] == 1 and lead["unmatched"] == 0, lead
  assert lead["gap_worse"] == 0 and lead["ttc_worse"] == 0 and lead["onset_later"] == 0 and lead["missing_braking"] == 0, lead
  assert lead["geometry"] == "recorded" and lead["deltas"][0]["result"] == "ok"
  assert lead["per_episode"][0]["min_a_target"] <= -0.7
  assert metrics["acceptance"]["lead"] == om.PASS and metrics["acceptance"]["stops"] == om.INCONCLUSIVE  # no stop in the drive
  # combined's per-frame reason and authority land in the rows
  assert {r["reason"] for r in rows} >= {"none"}
  assert any(r["model_controls"] == "False" for r in rows)
  assert all(r["a_target"] not in ("nan", "") for r in rows)


def test_closed_loop_drives_the_plant_and_reports_the_counterfactual(tmp_path):
  metrics, rows = _run(fx.synthetic_drive(fx.Script(duration_s=40.)), tmp_path, "closed", mode="closed")
  run = metrics["run"]
  assert run["solver"] == "synthetic" and run["solver_is_approximation"] is True
  cf = run["counterfactual"]
  assert cf is not None and cf["max_speed_divergence_mph"] < 15., cf
  assert "counterfactual" in (tmp_path / "closed" / "report.md").read_text().lower()
  before = [r for r in rows if float(r["t"]) < 1001.5]
  assert before and all(r["resynced"] == "True" for r in before)
  active = [r for r in rows if r["long_active"] == "True"]
  assert active and all(r["resynced"] == "False" for r in active[20:])
  assert any(float(r["can_accel"]) < -0.3 for r in _by_phase(rows, "lead"))
  # the plant and the scripted vehicle drift apart; bounded, never hidden
  assert 1. < max(abs(float(r["x_sim"]) - float(r["x_rec"])) for r in rows) < 150.
  # the plant speed is the planner's input, the recorded speed stays in the row for comparison
  assert any(abs(float(r["v_ego"]) - float(r["v_rec"])) > 0.05 for r in active)
  # x_rec is the recorded vehicle's travel (never the plant's), and every lead is shifted by exactly the position gap
  travelled = 0.
  for prev, row in zip(rows, rows[1:], strict=False):
    travelled += float(prev["v_rec"]) * (float(row["t"]) - float(prev["t"]))
    assert abs(float(row["x_rec"]) - travelled) < 0.5, (row["t"], row["x_rec"], travelled)
  with_lead = [r for r in rows if r["lead"] == "True"]
  assert with_lead
  assert all(abs((float(r["lead_d"]) - float(r["lead_d_rec"])) - (float(r["x_rec"]) - float(r["x_sim"]))) < 1.0 for r in with_lead)
  assert cf["resyncs"] == 1 and cf["frames"] == len(rows)
  assert set(run["recorded_by"]) >= {"version", "git_commit", "git_branch", "dirty"}


def test_closed_loop_crossings_persist_across_radar_updates_within_a_model_frame(drive):
  from openpilot.cereal import messaging
  replay = po.Replay(po.OracleConfig(mode="closed", label="persist"), po.recorded_params(drive))
  try:
    vehicle = replay.vehicle
    vehicle.plant.x = 100.

    def radar(d_rel):
      msg = messaging.new_message("radarState")
      msg.radarState.leadOne.present = msg.radarState.leadOne.radar = True
      msg.radarState.leadOne.dRel, msg.radarState.leadOne.vLead, msg.radarState.leadOne.modelProb = d_rel, 10., 0.9
      return msg.as_reader()
    for d in range(30, 30 - po.ESTABLISHED_FRAMES, -1):
      vehicle.radarstate(radar(float(d)), 80.)
    vehicle.radarstate(radar(20.5), 80.)  # a crossing on this radar update
    vehicle.radarstate(radar(60.), 80.)  # the next radar update, before any model frame: a fresh lead far ahead
    assert not vehicle.lead_crossed  # the per-update flag is gone ...
    assert vehicle.consume_events() == (1, 0)  # ... the record is not, until a model frame consumes it
    assert vehicle.consume_events() == (0, 0)
    vehicle.radarstate(radar(-5.), 60.)  # already behind the plant on first sight: invalid scene, counted the same way
    vehicle.radarstate(radar(80.), 60.)
    assert vehicle.consume_events() == (0, 1) and vehicle.crossings_total == 1 and vehicle.scene_invalid_total == 1
  finally:
    replay.close()


def test_closed_loop_crossing_an_established_lead_fails_and_an_invalid_scene_is_counted(drive):
  from openpilot.cereal import messaging
  replay = po.Replay(po.OracleConfig(mode="closed", label="overtaken"), po.recorded_params(drive))
  try:
    vehicle = replay.vehicle
    vehicle.plant.x = 100.

    def radar(d_rel=30., present=True):
      msg = messaging.new_message("radarState")
      msg.radarState.leadOne.present = msg.radarState.leadOne.radar = present
      msg.radarState.leadOne.dRel, msg.radarState.leadOne.vLead, msg.radarState.leadOne.modelProb = d_rel, 10., 0.9
      return msg.as_reader()
    # a lead the plant never saw ahead (the counterfactual offset put the plant past it): an invalid scene, not a crossing
    gone = vehicle.radarstate(radar(), 60.)
    assert not gone.radarState.leadOne.present and gone.radarState.leadOne.modelProb == 0.
    assert vehicle.lead_scene_invalid and not vehicle.lead_crossed
    # an established encounter: the lead seen ahead for ESTABLISHED_FRAMES radar frames, closing to 3 m, then crossed
    for d in range(30, 30 - po.ESTABLISHED_FRAMES, -1):
      seen = vehicle.radarstate(radar(float(d)), 80.)
      assert seen.radarState.leadOne.present and seen.radarState.leadOne.dRel == pytest.approx(d - 20.)
      assert not vehicle.lead_crossed and not vehicle.lead_scene_invalid
    vehicle.radarstate(radar(23.), 80.)  # 3 m ahead: the smallest separation of the encounter
    crossed = vehicle.radarstate(radar(20.5), 80.)  # 0.5 m: under LEAD_MIN_M, the plant drove through it
    assert not crossed.radarState.leadOne.present and vehicle.lead_crossed and not vehicle.lead_scene_invalid
    assert vehicle.last_crossing_separation == pytest.approx(0.5)
    # production consumes the radar lead's range/speed/matched probability and only the model lead's acceleration
    # (long_mpc.process_lead), so modelV2.leadsV3 is left exactly as recorded: there is no model rewrite any more
    assert not hasattr(vehicle, "modelv2")
  finally:
    replay.close()
  # a crossing in a valid scene fails the run's lead acceptance, whatever the baseline says; two in one frame count twice;
  # without position coordinates the scene is unknown and the crossing is reported, not judged
  rows = om.synthetic_rows(seconds=10., contract_mph=60., speed_mph=[(0., 60.)])
  rows[50]["lead_crossed"], rows[50]["lead_crossings"] = "True", 2
  m = om.compute(rows, run={"route": "rows", "mode": "closed", "segments": [0]})
  assert m["lead"]["crossings"] == 2 and m["lead"]["crossings_post_divergence"] == 2 and m["lead"]["status"] == om.INCONCLUSIVE
  for r in rows:
    r["x_sim"] = r["x_rec"] = 1000. + 26.8 * float(r["t"])
  m = om.compute(rows, run={"route": "rows", "mode": "closed", "segments": [0]})
  assert m["lead"]["crossings"] == 2 and m["lead"]["status"] == om.FAIL and m["acceptance"]["overall"] == om.FAIL


def test_partial_lead_evidence_is_inconclusive_and_a_seen_regression_still_fails():
  run = {"route": "rows", "mode": "open", "segments": [0]}
  base = om.compute(_lead_rows(), run=run)
  # the lead vanishes after the first second of braking: 40 of 200 closing frames seen, no regression visible -> inconclusive
  lost = _lead_rows()
  for r in lost:
    if float(r["t"]) >= 7.:
      r["lead"], r["lead_d"], r["lead_v"] = "False", 0., 0.
  lead = om.compute(lost, baseline=base, run=run)["lead"]
  assert lead["matched"] == 0 and lead["unmatched"] == 1 and lead["status"] == om.INCONCLUSIVE, lead["deltas"]
  assert lead["account"]["tracks"][0]["missing"] == 160 and "160 objects of the baseline not observed by this run" in lead["status_reason"]
  # 8 s of frames missing from the window -> inconclusive, with the gap named
  missing = [r for r in _lead_rows() if not 7. <= float(r["t"]) < 15.]
  lead = om.compute(missing, baseline=base, run=run)["lead"]
  assert lead["unmatched"] == 1 and lead["status"] == om.INCONCLUSIVE and "frames missing" in lead["deltas"][0]["result"]
  # an invalid-scene frame inside the window -> inconclusive
  invalid = _lead_rows()
  invalid[150]["lead_scene_invalid"] = "True"
  lead = om.compute(invalid, baseline=base, run=run)["lead"]
  assert lead["unmatched"] == 1 and lead["status"] == om.INCONCLUSIVE and "invalid-scene" in lead["deltas"][0]["result"]
  # one frame of the encounter without the lead, or a lead flagged without finite geometry through the closest approach: inconclusive
  one_missing = _lead_rows()
  one_missing[200]["lead"] = "False"
  lead = om.compute(one_missing, baseline=base, run=run)["lead"]
  assert lead["matched"] == 0 and lead["status"] == om.INCONCLUSIVE and lead["account"]["tracks"][0]["missing"] == 1
  nan_tail = _lead_rows()
  for r in nan_tail:
    if float(r["t"]) >= 14.5:
      r["lead_d"] = float("nan")
  lead = om.compute(nan_tail, baseline=base, run=run)["lead"]
  assert lead["matched"] == 0 and lead["status"] == om.INCONCLUSIVE and lead["account"]["tracks"][0]["unevaluable"] == 10
  assert "10 observations without finite geometry" in lead["status_reason"]
  # a second, well-measured lead never stands in for the compared lead's missing geometry: leadOne's range is NaN through
  # the encounter except one closing observation, leadTwo is valid and not closing -> inconclusive, not a pass
  two_leads = _lead_rows()
  for r in two_leads:
    t = float(r["t"])
    if 5. <= t < 15.:
      r["lead2"], r["lead2_d"], r["lead2_v"] = "True", 120., 60. / om.MPH
      if abs(t - 10.) > 1e-6:
        r["lead_d"] = float("nan")
  assert om.lead_observed(two_leads[120]) == "unevaluable" and om.lead_observed(two_leads[200]) == "closing"
  lead = om.compute(two_leads, baseline=base, run=run)["lead"]
  assert lead["matched"] == 0 and lead["status"] == om.INCONCLUSIVE, lead["deltas"]
  assert lead["account"]["tracks"][0]["unevaluable"] == 199 and lead["account"]["unmatched"]["observations"] == 200 and lead["gap_worse"] == 0
  # the encounter compared is the baseline's radar track: a closing lead on another track is not the same encounter
  assert base["lead"]["per_episode"][0]["track"] == "lead"
  swapped = _lead_rows(lead_key="lead2")
  lead = om.compute(swapped, baseline=base, run=run)["lead"]
  assert lead["matched"] == 0 and lead["status"] == om.INCONCLUSIVE and lead["account"]["tracks"][0]["missing"] == 200
  assert lead["account"]["unmatched"]["observations"] == 200 and lead["account"]["unmatched"]["anonymous"] == 200
  # round 6: the baseline's track seen once, dropped on the other encounter frames, an unrelated lead at 120 m at ego speed
  # throughout: the track is missing, the other lead does not stand in -> inconclusive, never a pass
  replaced = _lead_rows()
  for r in replaced:
    t = float(r["t"])
    if 5. <= t < 15.:
      r["lead2"], r["lead2_d"], r["lead2_v"] = "True", 120., 60. / om.MPH
      if abs(t - 10.) > 1e-6:
        r["lead"], r["lead_d"], r["lead_v"] = "False", 0., 0.
  lead = om.compute(replaced, baseline=base, run=run)["lead"]
  assert lead["matched"] == 0 and lead["status"] == om.INCONCLUSIVE, lead["deltas"]
  assert lead["account"]["tracks"][0]["missing"] == 199 and lead["account"]["tracks"][0]["compared"] == 1
  # the track observed throughout but closing only at the start, then opening up (still flagged with geometry): matched
  opening = _lead_rows()
  for r in opening:
    t = float(r["t"])
    if 8. <= t < 15.:
      r["lead_d"], r["lead_v"] = 30. + 5. * (t - 8.), 70. / om.MPH
  lead = om.compute(opening, baseline=base, run=run)["lead"]
  assert lead["matched"] == 1 and lead["status"] == om.PASS, lead["deltas"]
  # round 6: a matched encounter is measured on its track at any range: a stationary lead just beyond 100 m closes at
  # 26.8 m/s (TTC 3.77 s against the baseline's 6.7 s) -> TTC worse, FAIL, with the TTC the frames contain
  far = _lead_rows()
  for r in far:
    if 5. <= float(r["t"]) < 15.:
      r["lead_d"], r["lead_v"] = 101., 0.
  lead = om.compute(far, baseline=base, run=run)["lead"]
  assert lead["ttc_worse"] == 1 and lead["status"] == om.FAIL, lead["deltas"]
  assert lead["account"]["tracks"][0]["ttc_worse"] and "ttc worse (lead)" in lead["deltas"][0]["result"]
  assert lead["deltas"][0]["candidate"]["min_ttc_s"] == pytest.approx(101. / (60. / om.MPH), abs=0.02)
  assert lead["deltas"][0]["candidate"]["track"] == "lead" and lead["deltas"][0]["candidate"]["min_gap_m"] == pytest.approx(101., abs=0.1)
  assert lead["deltas"][0]["candidate"]["evaluable_frames"] == 200


def _two_lead_rows(first=("lead", 7), second=("lead2", 7), filler=("lead", 9), ids=True, first_gap=None, drop_first=False, drop_second=False):
  """20 s at 60 mph: object A closes in slot `first` from 5 to 10 s (80 -> 55 m), then in slot `second` from 10 to 15 s
  (55 -> 30 m, closer) while object B fills `filler` at 100 m at ego speed; braking from 6 s. With ids, A is radar
  track 7 and B track 9; without, both slots carry -1."""
  rows = om.synthetic_rows(seconds=20., contract_mph=60., speed_mph=[(0., 60.)])
  for r in rows:
    t = float(r["t"])
    if 5. <= t < 10. and not drop_first:
      slot, sid = first
      r[slot], r[slot + "_d"], r[slot + "_v"], r[slot + "_id"] = "True", first_gap if first_gap is not None else 80. - 5. * (t - 5.), \
        (0. if first_gap is not None else 50. / om.MPH), (sid if ids else -1)
    if 10. <= t < 15.:
      if not drop_second:
        slot, sid = second
        r[slot], r[slot + "_d"], r[slot + "_v"], r[slot + "_id"] = "True", 55. - 5. * (t - 10.), 50. / om.MPH, (sid if ids else -1)
      slot, sid = filler
      r[slot], r[slot + "_d"], r[slot + "_v"], r[slot + "_id"] = "True", 100., 60. / om.MPH, (sid if ids else -1)
    if 6. <= t < 15.:
      r["a_target"] = -0.8
  return rows


def test_every_participant_of_an_encounter_is_followed_over_its_own_interval():
  """Round 7: an encounter keeps every lead that took part, each over its own interval, followed by radar identity
  across slot changes (or by slot when it has none); choosing one slot for the whole encounter would hide an early
  hazard, a missing early observation, or an object that moved slots while another filled the vacated one."""
  run = {"route": "rows", "mode": "open", "segments": [0]}
  # (a) identity-less leads: leadOne closes in the first half, leadTwo closer in the second half
  base = om.compute(_two_lead_rows(first=("lead", -1), second=("lead2", -1), filler=("lead", -1), ids=False), run=run)
  ep = base["lead"]["per_episode"][0]
  keys = [p["key"] for p in ep["participants"]]
  assert keys == ["slot:lead", "slot:lead2"], keys
  assert ep["min_gap_m"] == pytest.approx(30.0, abs=0.3) and ep["track"] == "lead2"
  same = om.compute(_two_lead_rows(first=("lead", -1), second=("lead2", -1), filler=("lead", -1), ids=False), baseline=base, run=run)["lead"]
  assert same["status"] == om.PASS and same["matched"] == 1
  # the early regression: leadOne a stationary obstacle at 5 m in the first half, the closer second-half lead unchanged -> FAIL
  early = om.compute(_two_lead_rows(first=("lead", -1), second=("lead2", -1), filler=("lead", -1), ids=False, first_gap=5.), baseline=base, run=run)["lead"]
  assert early["status"] == om.FAIL and early["gap_worse"] == 1, early["deltas"]
  assert "gap worse (lead)" in early["deltas"][0]["result"]
  tracks = {t["label"]: t for t in early["account"]["tracks"]}
  assert tracks["lead"]["gap_worse"] and tracks["lead"]["candidate"]["min_gap_m"] == pytest.approx(5.0) and not tracks["lead2"]["gap_worse"]
  # (b) the early lead missing in the first half -> its interval is not covered: INCONCLUSIVE, never a pass
  missing = om.compute(_two_lead_rows(first=("lead", -1), second=("lead2", -1), filler=("lead", -1), ids=False, drop_first=True),
                       baseline=base, run=run)["lead"]
  assert missing["status"] == om.INCONCLUSIVE and missing["matched"] == 0, missing["deltas"]
  assert {t["label"]: t["missing"] for t in missing["account"]["tracks"]} == {"lead": 100, "lead2": 0}
  # (c) with radar identity: object 7 moves from leadOne to leadTwo at 10 s while object 9 fills leadOne: one participant (id 7)
  base_id = om.compute(_two_lead_rows(), run=run)
  ep = base_id["lead"]["per_episode"][0]
  assert [p["key"] for p in ep["participants"]] == ["id:7", "id:9"], ep["participants"]  # the non-closing filler is followed too
  assert ep["participants"][0]["t_from"] == pytest.approx(5.0, abs=0.06) and ep["participants"][0]["t_to"] == pytest.approx(14.95, abs=0.06)
  assert ep["min_gap_m"] == pytest.approx(30.0, abs=0.3) and ep["track"] == "id 7"
  same = om.compute(_two_lead_rows(), baseline=base_id, run=run)["lead"]
  assert same["status"] == om.PASS and same["matched"] == 1 and {t["label"]: t["compared"] for t in same["account"]["tracks"]} == {"id 7": 200, "id 9": 100}
  # object 7 gone in the second half while object 9 still fills leadOne: the participant's interval is not covered
  gone = om.compute(_two_lead_rows(drop_second=True), baseline=base_id, run=run)["lead"]
  assert gone["status"] == om.INCONCLUSIVE and gone["matched"] == 0, gone["deltas"]
  assert {t["label"]: t["missing"] for t in gone["account"]["tracks"]} == {"id 7": 100, "id 9": 0}
  # the same slot structure without identities: the correspondence is ambiguous, not evidence
  anonymous = om.compute(_two_lead_rows(ids=False), baseline=base_id, run=run)["lead"]
  assert anonymous["status"] == om.INCONCLUSIVE and anonymous["matched"] == 0
  assert anonymous["account"]["unaccounted"]["objects of the baseline whose slot carries another identity in this run"] == 300
  assert anonymous["account"]["unmatched"]["observations"] == 300 and anonymous["account"]["unmatched"]["anonymous"] == 300
  # and an identity-less baseline against a candidate whose slot carries an identity is ambiguous too
  identified = om.compute(_two_lead_rows(first=("lead", 7), second=("lead2", 7), filler=("lead", 9)), baseline=base, run=run)["lead"]
  assert identified["status"] == om.INCONCLUSIVE and "whose slot carries another identity" in identified["status_reason"]
  # the same object in both slots at once (radard can fill leadTwo with the leadOne track) is one participant
  twin = om.synthetic_rows(seconds=20., contract_mph=60., speed_mph=[(0., 60.)])
  for r in twin:
    t = float(r["t"])
    if 5. <= t < 15.:
      for slot in ("lead", "lead2"):
        r[slot], r[slot + "_d"], r[slot + "_v"], r[slot + "_id"] = "True", 80. - 5. * (t - 5.), 50. / om.MPH, 7
      if t >= 6.:
        r["a_target"] = -0.8
  twin_base = om.compute(twin, run=run)
  assert [p["key"] for p in twin_base["lead"]["per_episode"][0]["participants"]] == ["id:7"]
  assert om.compute(twin, baseline=twin_base, run=run)["lead"]["status"] == om.PASS
  assert [(t["label"], t["compared"]) for t in om.compute(twin, baseline=twin_base, run=run)["lead"]["account"]["tracks"]] == [("id 7", 200)]
  # a one-cycle radar dropout the baseline had as well (the object absent from both slots) is within the tolerated unobserved run:
  # this run is required on the frames the baseline observed the participant on, and the baseline's evidence is still adequate
  dropout = _two_lead_rows()
  for r in dropout:
    if abs(float(r["t"]) - 7.) < 1e-6:
      r["lead"] = "False"  # the radar track dropped for one cycle
  drop_base = om.compute(dropout, run=run)
  part = drop_base["lead"]["per_episode"][0]["participants"]
  assert [p["key"] for p in part] == ["id:7", "id:9"] and len(part[0]["observed"]) == 199 and part[0]["frames"] == 200
  same = om.compute(dropout, baseline=drop_base, run=run)["lead"]
  evidence = same["account"]["tracks"][0]["evidence"]
  assert evidence == {"adequate": True, "observed_frames": 199, "interval_frames": 200, "longest_gap_s": 0.05, "tail_observed": 21, "tail_expected": 21}
  assert same["status"] == om.PASS and evidence["longest_gap_s"] <= om.LEAD_BASELINE_GAP_S
  assert om.compute(_two_lead_rows(drop_second=True), baseline=drop_base, run=run)["lead"]["status"] == om.INCONCLUSIVE
  # a shared dropout longer than the tolerated run is never acceptance evidence, however well this run matches on the shared frames
  long_drop = _two_lead_rows()
  for r in long_drop:
    if 7. <= float(r["t"]) < 7.4:
      r["lead"] = "False"
  long_base = om.compute(long_drop, run=run)
  shared = om.compute(long_drop, baseline=long_base, run=run)["lead"]
  assert shared["status"] == om.INCONCLUSIVE and shared["matched"] == 0
  assert "inadequate for acceptance: observed on 192 of 200 judged frames of its span (longest unobserved run 0.4 s" in shared["deltas"][0]["result"]
  assert shared["account"]["tracks"][0]["evidence"]["adequate"] is False and shared["account"]["unaccounted_total"] == 0
  # a model-only lead standing in for the dropped track for that cycle is a participant of its own (identity-less), followed as such
  model_cycle = _two_lead_rows()
  for r in model_cycle:
    if abs(float(r["t"]) - 7.) < 1e-6:
      r["lead_id"] = -1
  cycle_base = om.compute(model_cycle, run=run)
  assert [p["key"] for p in cycle_base["lead"]["per_episode"][0]["participants"]] == ["id:7", "slot:lead", "id:9"]
  # the same frames again: the one-frame model lead is an object of its own, accounted for on its frame in both runs and complete
  # evidence over it; track 7's one-frame hole is within the tolerated run: PASS
  cycle = om.compute(model_cycle, baseline=cycle_base, run=run)["lead"]
  tracks = {t["label"]: t for t in cycle["account"]["tracks"]}
  assert set(tracks) == {"id 7", "lead", "id 9"} and tracks["id 7"]["compared"] == 199 and tracks["lead"]["compared"] == 1
  assert tracks["lead"]["evidence"] == {"adequate": True, "observed_frames": 1, "interval_frames": 1, "longest_gap_s": 0., "tail_observed": 1,
                                        "tail_expected": 1}
  assert cycle["status"] == om.PASS and cycle["account"]["complete"]
  # an identity-less slot that closes in, loses its lead and closes in again is two participants, numbered per slot
  twice = om.synthetic_rows(seconds=20., contract_mph=60., speed_mph=[(0., 60.)])
  for r in twice:
    t = float(r["t"])
    if 5. <= t < 8. or 9. <= t < 15.:
      r["lead"], r["lead_d"], r["lead_v"] = "True", 60. - 2. * (t - 5.), 50. / om.MPH
    if 5. <= t < 15.:
      r["lead2"], r["lead2_d"], r["lead2_v"] = "True", 70. - 2. * (t - 5.), 50. / om.MPH
    if t >= 6.:
      r["a_target"] = -0.8
  keys = [p["key"] for p in om.compute(twice, run=run)["lead"]["per_episode"][0]["participants"]]
  assert keys == ["slot:lead", "slot:lead2", "slot:lead#2"], keys
  assert [p["label"] for p in om.compute(twice, run=run)["lead"]["per_episode"][0]["participants"]] == ["lead", "lead2", "lead#2"]
  assert [t["label"] for t in om.compute(twice, baseline=om.compute(twice, run=run), run=run)["lead"]["account"]["tracks"]] == ["lead", "lead2", "lead#2"]
  # one radar track in both slots is one object with two readings: the worst reading counts, agreement is never required
  conflict = [dict(r) for r in twin]
  for r in conflict:
    if r["lead2"] == "True":
      r["lead2_d"] = float(r["lead2_d"]) + 30.
  assert om.participant_lookup(conflict[150], {"id": 7, "slot": "lead"})[0] == "ok"
  assert om.compute(conflict, baseline=twin_base, run=run)["lead"]["status"] == om.PASS  # the worse reading is the baseline's own
  closer = [dict(r) for r in twin]
  for r in closer:
    if r["lead2"] == "True":
      r["lead2_d"] = 5.
  nearer = om.compute(closer, baseline=twin_base, run=run)["lead"]
  assert nearer["status"] == om.FAIL and "gap worse (id 7)" in nearer["deltas"][0]["result"] and nearer["account"]["tracks"][0]["candidate"]["min_gap_m"] == 5.
  # the frames record the identity per slot
  from tools.rivpilot.replay.planner_oracle import Frame
  assert "lead_id" in {f.name for f in fields(Frame)} and "lead2_id" in {f.name for f in fields(Frame)}
  # partial evidence with a regression on the frames present still fails: a closer gap before the lead vanished
  worse = _lead_rows()
  for r in worse:
    if 5. <= float(r["t"]) < 7.:
      r["lead_d"] = str(float(r["lead_d"]) - 55.)  # 25 m closing in: under the baseline's 30 m minimum
    elif float(r["t"]) >= 7.:
      r["lead"] = "False"
  lead = om.compute(worse, baseline=base, run=run)["lead"]
  assert lead["gap_worse"] == 1 and lead["status"] == om.FAIL and lead["deltas"][0].get("coverage")


def test_personality_override_and_require_native(drive, tmp_path):
  metrics, rows = _run(fx.synthetic_drive(fx.Script(duration_s=20.)), tmp_path, "aggressive", personality="aggressive")
  assert metrics["run"]["personality"] == "aggressive"
  assert {r["personality"] for r in rows} == {"aggressive"}
  if po.native_solver_available():  # a solver installed from --native-solver-dir in this process: the request is honoured
    replay = po.Replay(po.OracleConfig(require_native=True, label="native"), po.recorded_params(drive))
    assert replay.solver == "native"
    replay.close()
  else:
    cfg = po.OracleConfig(require_native=True, label="native")
    with pytest.raises(RuntimeError, match="native"):
      po.Replay(cfg, po.recorded_params(drive))
    cfg = po.OracleConfig(mpc="native", label="native")
    with pytest.raises(RuntimeError, match="native"):
      po.Replay(cfg, po.recorded_params(drive))


def test_rlog_round_trip_and_cli(tmp_path):
  realdata = tmp_path / "realdata"
  fx.write_rlog(fx.synthetic_drive(fx.Script(duration_s=20., lead=False, recovery_accel=0.)), realdata / "synthetic--0000000000--0" / "rlog")
  controls = tmp_path / "controls.csv"
  controls.write_text("route,segment,seg_s,kind,expected\nsynthetic,0,15.0,stop,true\n")
  out = tmp_path / "cli"
  rc = po.main(["--realdata", str(realdata), "--out", str(out), "--set", "SpeedLimitMode=3", "--controls", str(controls), "--label", "cli", "synthetic"])
  assert rc == 0
  metrics = json.loads((out / "synthetic" / "metrics.json").read_text())
  assert metrics["run"]["segments"] == [0] and metrics["run"]["overrides"] == {"SpeedLimitMode": "3"}
  assert metrics["frames"] == len(po.read_frames(out / "synthetic" / "frames.csv"))
  assert metrics["stops"]["labelled"] and metrics["stops"]["labelled"][0]["kind"] == "stop"
  assert metrics["contract"]["frames_checked"] > 0
  assert po.main(["--realdata", str(realdata), "--out", str(out), "--mpc", "recorded", "--require-native", "synthetic"]) == 2


def _lead_rows(brake: bool = True, lead_key: str = "lead", route: str = "rows", **overrides) -> list[dict]:
  """20 s at 60 mph with a closing lead from 5 to 15 s (gap 80 -> 30 m, lead at 50 mph) and, if asked, braking from 6 s."""
  rows = om.synthetic_rows(seconds=20., contract_mph=60., speed_mph=[(0., 60.)], route=route, **overrides)
  for r in rows:
    t = float(r["t"])
    if 5. <= t < 15.:
      r[lead_key] = "True"
      r[lead_key + "_d"] = 80. - 5. * (t - 5.)
      r[lead_key + "_v"] = 50. / om.MPH
      if brake and t >= 6.:
        r["a_target"] = -0.8
  return rows


def test_lead_comparison_fails_on_missing_braking_and_never_passes_without_evidence():
  run = {"route": "rows", "mode": "open", "segments": [0]}
  base = om.compute(_lead_rows(), run=run)
  assert base["lead"]["episodes"] == 1 and base["lead"]["per_episode"][0]["brake_onset_s"] == pytest.approx(1., abs=0.1)
  assert base["lead"]["status"] == om.INCONCLUSIVE and "no baseline" in base["lead"]["status_reason"]
  # the same drive: one to one, no regression
  same = om.compute(_lead_rows(), baseline=base, run=run)["lead"]
  assert same["status"] == om.PASS and same["matched"] == 1 and same["unmatched"] == 0 and same["deltas"][0]["result"] == "ok"
  # the candidate never brakes where the baseline did: a failure, not a zero
  no_brake = om.compute(_lead_rows(brake=False), baseline=base, run=run)["lead"]
  assert no_brake["missing_braking"] == 1 and no_brake["status"] == om.FAIL, no_brake
  # a later onset is caught against the baseline episode's own start
  late = _lead_rows(brake=False)
  for r in late:
    if 6.5 <= float(r["t"]) < 15.:
      r["a_target"] = -0.8
  late_lead = om.compute(late, baseline=base, run=run)["lead"]
  assert late_lead["onset_later"] == 1 and late_lead["status"] == om.FAIL, late_lead["deltas"]
  # the lead gone from the window (dropped, overtaken): unmatched and inconclusive, not matched-and-fine
  gone = om.compute(om.synthetic_rows(seconds=20., contract_mph=60., speed_mph=[(0., 60.)]), baseline=base, run=run)["lead"]
  assert gone["matched"] == 0 and gone["unmatched"] == 1 and gone["status"] == om.INCONCLUSIVE, gone
  # a baseline from another route or other segments is not a baseline
  other = om.compute(_lead_rows(), baseline=base, run={"route": "elsewhere", "mode": "open", "segments": [0]})["lead"]
  assert other["status"] == om.INCONCLUSIVE and "another route" in other["baseline_problem"]
  # the second radar lead counts too, and the geometry is labelled
  second = om.compute(_lead_rows(lead_key="lead2"), run=run)["lead"]
  assert second["episodes"] == 1 and second["per_episode"][0]["min_gap_m"] == pytest.approx(30., abs=0.3) and second["geometry"] == "recorded"
  assert om.compute(_lead_rows(), run={"route": "rows", "mode": "closed", "segments": [0]})["lead"]["geometry"] == "simulated"


def test_stop_regressions_count_without_labels_and_missing_labels_are_inconclusive():
  def stop_rows(run_should_stop: bool, depart_after_s: float | None = None):
    # 60 mph, braking to a standstill at 10 s, standing 10 s, then away; the recording asked to stop
    rows = om.synthetic_rows(seconds=30., contract_mph=60., speed_mph=[(0., 60.), (8., 20.), (10., 0.), (20., 30.)])
    for r in rows:
      t = float(r["t"])
      if 8. <= t < 20.:
        r["rec_should_stop"] = "True"
        r["should_stop"] = str(run_should_stop)
      if depart_after_s is not None and 10. + depart_after_s <= t < 20.:
        r["should_stop"], r["a_target"] = "False", 0.6
    return rows
  ok = om.compute(stop_rows(True))["stops"]
  assert ok["autonomous_count"] == 1 and ok["newly_missed"] == 0 and ok["status"] == om.PASS, ok
  missed = om.compute(stop_rows(False))["stops"]
  assert missed["newly_missed"] == 1 and missed["status"] == om.FAIL, missed  # no label needed
  early = om.compute(stop_rows(True, depart_after_s=3.))["stops"]
  assert early["departures"]["early_departure"] == 1 and early["status"] == om.FAIL, early
  light = [{"route": "rows", "segment": 0, "seg_s": 10., "kind": "light", "expected": "stop"}]
  green = om.compute(stop_rows(True, depart_after_s=3.), controls=light)["stops"]
  assert green["departures"]["premature_green"] == 1 and green["status"] == om.FAIL
  sign = [{"route": "rows", "segment": 0, "seg_s": 10., "kind": "sign", "expected": "stop"}]
  assert om.compute(stop_rows(True, depart_after_s=3.), controls=sign)["stops"]["departures"]["unauthorized_sign"] == 1
  nowhere = [{"route": "rows", "segment": 7, "seg_s": 10., "kind": "sign", "expected": "stop"}]
  uncovered = om.compute(stop_rows(True), controls=nowhere)["stops"]
  assert len(uncovered["uncovered_labels"]) == 1 and uncovered["status"] == om.INCONCLUSIVE
  none = om.compute(om.synthetic_rows(seconds=10., contract_mph=60., speed_mph=[(0., 60.)]))["stops"]
  assert none["autonomous_count"] == 0 and none["status"] == om.INCONCLUSIVE
  # one handled recorded stop (10-20 s) plus a labelled stop at 32 s the recording asked for and the run did not
  # (no recorded standstill there, the label's window clear of the handled stop): a failure, not a pass
  def two_stops(run_asks_at_label: bool, driver_at_label: bool = False):
    rows = om.synthetic_rows(seconds=45., contract_mph=60., speed_mph=[(0., 60.), (8., 20.), (10., 0.), (20., 30.)])
    for r in rows:
      t = float(r["t"])
      if 8. <= t < 20.:
        r["rec_should_stop"] = r["should_stop"] = "True"
      if 30. <= t < 34.:
        r["rec_should_stop"], r["should_stop"] = "True", str(run_asks_at_label)
      if driver_at_label and 22. <= t <= 42.:
        r["gas"] = "True"  # the driver in charge throughout the label's window
    return rows
  label = [{"route": "rows", "segment": 0, "seg_s": 32., "kind": "sign", "expected": "stop"}]
  both = om.compute(two_stops(False), controls=label)["stops"]
  assert both["newly_missed"] == 0 and both["newly_missed_labelled_only"] == 1 and both["status"] == om.FAIL, both["status_reason"]
  assert om.compute(two_stops(True), controls=label)["stops"]["status"] == om.PASS
  # the same label at the handled recorded stop is one miss, not two
  at_stop = [{"route": "rows", "segment": 0, "seg_s": 10., "kind": "sign", "expected": "stop"}]
  only = om.compute(stop_rows(False), controls=at_stop)["stops"]
  assert only["newly_missed"] == 1 and only["newly_missed_labelled"] == 1 and only["newly_missed_labelled_only"] == 0
  # a label with frames but the driver in charge throughout is not evaluable: inconclusive, never a pass
  unevaluable = om.compute(two_stops(True, driver_at_label=True), controls=label)["stops"]
  assert len(unevaluable["unevaluable_labels"]) == 1 and unevaluable["status"] == om.INCONCLUSIVE
  # a standstill the recording's own planner did not hold (a creep in traffic) is no departure, whatever the run asked
  creep = stop_rows(True, depart_after_s=3.)
  for r in creep:
    r["rec_should_stop"] = "False"
  creep_stops = om.compute(creep)["stops"]
  assert creep_stops["departures"]["early_departure"] == 0 and creep_stops["status"] == om.INCONCLUSIVE  # no held stop: no evidence


def test_silent_deficits_are_measured_against_the_deadline():
  def deficit_rows(alert_from_s: float | None):
    rows = om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.), (20., 50.)])
    for r in rows:
      r["guard_alert"] = str(alert_from_s is not None and float(r["t"]) >= 20. + alert_from_s)
    return rows
  silent = om.compute(deficit_rows(None))["deficit_intervals"]
  assert silent["silent_over_deadline"] == 1 and silent["longest_silent_s"] == pytest.approx(20., abs=0.1) and silent["status"] == om.FAIL
  prompt = om.compute(deficit_rows(2.))["deficit_intervals"]
  assert prompt["silent_over_deadline"] == 0 and prompt["longest_silent_s"] == pytest.approx(2., abs=0.1) and prompt["status"] == om.PASS
  assert prompt["announced_seconds"] == pytest.approx(18., abs=0.1) and prompt["unexplained_seconds"] == pytest.approx(20., abs=0.1)
  delayed = om.compute(deficit_rows(7.))["deficit_intervals"]
  assert delayed["silent_over_deadline"] == 1 and delayed["longest_silent_s"] == pytest.approx(7., abs=0.1) and delayed["status"] == om.FAIL
  # the per-episode label (80 % reasoned) cannot hide it: a 20 s episode with 17 s reasoned is "explained" yet 3 s stay silent
  rows = deficit_rows(None)
  for r in rows:
    if 20. <= float(r["t"]) < 37.:
      r["lead_guard"] = "True"
  hidden = om.compute(rows)
  assert hidden["deficits"] and all(d["explained"] for d in hidden["deficits"])
  hidden_iv = hidden["deficit_intervals"]
  assert hidden_iv["unexplained_seconds"] == pytest.approx(3., abs=0.1) and hidden_iv["silent_seconds"] == pytest.approx(3., abs=0.1)


def _identity(**over) -> dict:
  """A source identity naming this checkout's replay tree (so synthetic records are not re-evaluations), clean."""
  return {**om.evaluation_identity(), "clean": True, **over}


def _good_run() -> dict:
  """A run whose evidence is eligible: production solver with verified provenance and a passing fidelity record, plans paired."""
  identity = _identity(commit="abc")
  return {"route": "rows", "mode": "open", "segments": [0], "solver": "native", "solver_is_approximation": False, "overrides": {},
          "personality": "recorded", "evidence": "lookup",
          "pairing": {"model_frames": 200, "paired": 200, "missing": 0, "duplicates": 0, "unpaired_plans": 0, "unstamped_plans": 0}, "counterfactual": None,
          "native_solver": {"source_commit": "abc", "checkout_commit": "abc", "verified": True, "eligible": True, "commit_matches": True,
                            "identity_matches": True, "source_identity": identity, "file_hashes": {"b": "1"}, "problems": [],
                            "fidelity": {"status": "pass", "status_reason": "measured"}}}


def test_acceptance_never_passes_without_evidence():
  # settled, tracked rows with Assist on: with the production solver and paired plans this is the only way to a pass
  rows = om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.)], contract_state="fresh", sla_active="True")
  for r in rows:
    r["rec_should_stop"] = "True" if 30. <= float(r["t"]) < 31. else "False"  # (a held stop is not needed for the other statuses)
  base = om.compute(_lead_rows(), run=_good_run())
  good = om.compute(rows, run=_good_run())
  assert good["contract"]["status"] == om.PASS and good["tracking"]["status"] == om.PASS and good["acceptance"]["evidence"]["eligible"]
  assert good["acceptance"]["overall"] == om.INCONCLUSIVE  # no lead encounter, no held stop: still not a pass
  # Assist on with no evaluable target is missing evidence, not "Assist off"
  nan_rows = om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.)], contract_state="fresh", v_target=float("nan"))
  c = om.compute(nan_rows, run=_good_run())["contract"]
  assert c["assist_frames"] > 0 and c["frames_checked"] == 0 and c["invalid_frames"] == c["assist_frames"] and c["status"] == om.INCONCLUSIVE, c
  assert om.compute(om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.)]), run=_good_run())["contract"]["status"] == om.NOT_APPLICABLE
  # tracking outside +/-1 mph fails on its own
  off = om.compute(om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 58.)]), run=_good_run())
  assert off["tracking"]["status"] == om.FAIL and off["acceptance"]["tracking"] == om.FAIL and off["acceptance"]["overall"] == om.FAIL
  short = om.compute(om.synthetic_rows(seconds=12., contract_mph=60., speed_mph=[(0., 60.)]), run=_good_run())
  assert short["tracking"]["status"] == om.INCONCLUSIVE
  # approximate solver, missing pairs, unstamped plans or a closed-loop crossing make the figures diagnostic only
  approx = om.compute(rows, run={**_good_run(), "solver": "recorded", "solver_is_approximation": True})["acceptance"]
  assert not approx["evidence"]["eligible"] and approx["overall"] == om.INCONCLUSIVE and "diagnostic" in approx["reasons"]["evidence"]
  unpaired = om.compute(rows, run={**_good_run(), "pairing": {"model_frames": 200, "paired": 180, "missing": 20, "duplicates": 0, "unpaired_plans": 0,
                                                            "unstamped_plans": 0}})["acceptance"]
  assert not unpaired["evidence"]["eligible"] and "90.0 %" in unpaired["reasons"]["evidence"]
  no_cf = om.compute(rows, run={**_good_run(), "mode": "closed", "counterfactual": None})["acceptance"]
  assert not no_cf["evidence"]["eligible"] and "counterfactual" in no_cf["reasons"]["evidence"]
  crossed_rows = [dict(r) for r in rows]
  crossed_rows[100]["lead_crossed"], crossed_rows[100]["lead_crossings"] = "True", 1
  crossed = om.compute(crossed_rows, run={**_good_run(), "mode": "closed", "counterfactual": {"lead_crossings": 1}})["acceptance"]
  assert crossed["lead"] == om.INCONCLUSIVE  # closed loop without position coordinates: the scene is unknown, the crossing is not judged
  for r in crossed_rows:
    r["x_sim"] = r["x_rec"] = 1000. + 26.8 * float(r["t"])
  crossed = om.compute(crossed_rows, run={**_good_run(), "mode": "closed", "counterfactual": {"lead_crossings": 1}})["acceptance"]
  assert crossed["lead"] == om.FAIL and crossed["overall"] == om.FAIL  # a crossing in a valid scene is a failed lead encounter
  assert not om.compute(rows)["acceptance"]["evidence"]["eligible"]  # no run metadata at all
  del base


def test_recorded_plans_pair_by_model_time_through_delays_and_skips(tmp_path):
  events = list(fx.synthetic_drive(fx.Script(duration_s=15., lead=False)))
  model_keys = [e.logMonoTime for e in events if e.which() == "modelV2"]

  def index_of(pred):
    return next(i for i, e in enumerate(events) if pred(e))
  # the plan of model frame 100 logged after model frame 101 (a late publication); the plan of frame 200 never logged
  late = events.pop(index_of(lambda e: e.which() == "longitudinalPlan" and e.longitudinalPlan.modelMonoTime == model_keys[100]))
  events.insert(index_of(lambda e: e.which() == "modelV2" and e.logMonoTime == model_keys[101]) + 1, late)
  del events[index_of(lambda e: e.which() == "longitudinalPlan" and e.longitudinalPlan.modelMonoTime == model_keys[200])]
  cfg = po.OracleConfig(label="pairing")
  metrics = po.run_segments(cfg, "synthetic", [(0, events)], tmp_path / "pairing")
  rows = po.read_frames(tmp_path / "pairing" / "frames.csv")
  pairing = metrics["run"]["pairing"]
  assert pairing == {"model_frames": 300, "paired": 299, "missing": 1, "duplicates": 0, "unpaired_plans": 0, "unstamped_plans": 0}, pairing
  by_key = {int(e.longitudinalPlan.modelMonoTime): float(e.longitudinalPlan.aTarget) for e in events if e.which() == "longitudinalPlan"}
  for i in (99, 100, 101, 102, 199, 201):
    assert float(rows[i]["rec_a_target"]) == pytest.approx(by_key[int(round(float(rows[i]["t"]) * 1e9))]), i
  assert rows[200]["rec_a_target"] == "nan" and rows[200]["rec_target_source"] == ""
  assert "partial reconstruction" in metrics["run"]["solver_label"]


def _fake_metrics(route, cfg, mode="open", **statuses):
  acc = {"deficits": "pass", "tracking": "pass", "lead": "pass", "stops": "pass", "contract": "pass", **statuses}
  acc["overall"] = "fail" if "fail" in acc.values() else ("inconclusive" if "inconclusive" in acc.values() else "pass")
  acc["evidence"] = {"eligible": True, "problems": []}
  acc["reasons"] = {k: f"{k} reason" for k in ("deficits", "tracking", "lead", "stops", "contract", "evidence")}
  return {"run": {"label": cfg, "route": route, "mode": mode, "segments": [0], "solver": "native", "solver_is_approximation": False,
                  "recorded_by": {"version": "v", "git_commit": "abcdef0123"}, "pairing": {"model_frames": 10, "paired": 10, "missing": 0},
                  "counterfactual": {"max_speed_divergence_mph": 1., "resyncs": 0, "lead_scene_invalid_frames": 0, "lead_crossings": 0,
                                     "lead_crossing_min_separation_m": float("inf")} if mode == "closed" else None},
          "acceptance": acc, "tracking": {"mean_mph": 0.1, "within_band_fraction": 1.0, "seconds": 20.},
          "deficit_intervals": {"deficit_seconds": 0., "unexplained_seconds": 0., "announced_seconds": 0., "silent_seconds": 0.,
                                "longest_silent_s": 0., "silent_over_deadline": 0, "status": acc["deficits"]},
          "contract": {"frames_checked": 5, "violations": 0, "worst_excess_mph": 0., "states": {}, "status": acc["contract"]},
          "lead": {"status": acc["lead"], "status_reason": "r", "geometry": "recorded", "baseline_episodes": 1, "matched": 1, "unmatched": 0,
                   "new_episodes": 0, "missing_braking": 0, "gap_worse": 0, "ttc_worse": 0, "onset_later": 0, "crossings": 0, "min_gap_m": 30.,
                   "min_ttc_s": 5., "episodes": 1, "deltas": []},
          "stops": {"status": acc["stops"], "status_reason": "s", "recorded_count": 1, "autonomous_count": 1, "newly_missed": 0,
                    "departures": {}, "labelled": [], "uncovered_labels": [], "recorded_stops": []},
          "reproduction": {"frames": 10, "a_target_mean_abs": 0., "a_target_p95_abs": 0., "a_target_max_abs": 0., "a_target_within_tol": 1.,
                           "source_match": 1., "should_stop_match": 1., "v_target_match": 1., "target_source_match": 1., "sla_state_match": 1.},
          "authority": {"active_seconds": 20., "active_frames": 400}}


def test_report_conclusions_follow_the_statuses_and_absent_configs():
  from tools.rivpilot.replay import oracle_report as orp
  runs = {("r1", "build3"): _fake_metrics("r1", "build3", lead="inconclusive"), ("r1", "combined"): _fake_metrics("r1", "combined", deficits="fail")}
  text = orp.render(runs, main_ref="main", head="head")
  assert "overall fail 1, inconclusive 1" in text and "No run passes overall" in text and "combined" in text
  assert "closed loop" not in text.lower() or "no closed-loop run" in text.lower()
  # the same drive with every status passing: the sentences change with the statuses
  good = {("r1", "build3"): _fake_metrics("r1", "build3"), ("r1", "closed-combined"): _fake_metrics("r1", "closed-combined", mode="closed")}
  text2 = orp.render(good, main_ref="main", head="head")
  assert "overall pass 2" in text2 and "No run passes overall" not in text2 and "2 run(s) pass overall" in text2
  assert "closed-combined" in text2 and "| closed-combined | 1.00 |" in text2  # the counterfactual table appears only with closed runs
  # a conclusion derived from a status: the deficit sentence names the failing configurations, or says none fail
  assert "Deficit criterion failed by: r1/combined" in text and "no configuration fails the deficit criterion" in text2
  # windows are rendered only from identified inputs that lie inside the run's frames
  rows = om.synthetic_rows(seconds=10., contract_mph=60., speed_mph=[(0., 60.)])
  spec = {"route": "rows", "windows": {"inside": (2., 4.), "outside": (50., 60.)}}
  table = orp.windows_table({"combined": rows}, spec)
  assert "inside" in table and "outside: no frames" in table
  assert orp.windows_table({"combined": rows}, {"route": "other", "windows": {"inside": (2., 4.)}}) == "windows skipped: spec names route other, runs are rows"


def _real_guard_rows(frames: list[dict], base_mph: float = 65.) -> list[dict]:
  """Drive the production speed guard frame by frame and return rows as the oracle records them: `frames` carries per-frame
  v (m/s), a_final, a_ego and GuardInputs flag overrides."""
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import speed_guard
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import Backing
  guard = speed_guard.SpeedGuard()
  rows = om.synthetic_rows(seconds=len(frames) * om.DT, contract_mph=base_mph, speed_mph=[(0., base_mph)])
  for row, fr in zip(rows, frames, strict=True):
    flags = {k: v for k, v in fr.items() if k not in ("v", "a_final", "a_ego")}
    backing = flags.pop("backing", Backing.NONE)
    inputs = speed_guard.GuardInputs(long_active=True, v_ego=fr["v"], a_ego=fr.get("a_ego", 0.), base_target=base_mph / om.MPH, base_source="cruise",
                                     a_final=fr["a_final"], model_in=flags.pop("model_in", False), backing=backing,
                                     combined_active=False, mpc_lead=False, lead_guard=False, **flags)
    out = guard.update(inputs)
    row.update({"v_ego": fr["v"], "v_rec": fr["v"], "a_target": fr["a_final"], "a_ego": fr.get("a_ego", 0.), "guard_base_target": base_mph / om.MPH,
                "guard_backing": backing.name, "guard_model_in": str(inputs.model_in), "guard_uncorroborated_stop": str(inputs.uncorroborated_stop),
                "guard_inputs_healthy": str(inputs.inputs_healthy), "guard_recovering_ramp": str(inputs.recovering_ramp),
                "guard_alert": str(out.alert), "guard_uncertain_stop": str(out.uncertain_stop),
                "guard_uncertain_active": str(getattr(out, "uncertain_active", out.uncertain_stop)), "guard_state": out.state.value,
                "guard_reasons": ",".join(r.value for r in out.reasons), "guard_deficit_s": out.deficit_s,
                            "guard_allowance_remaining": out.allowance_remaining})
  return rows


def test_guard_constants_match_the_merged_guard():
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import speed_guard as sg
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import CREEP_V
  assert om.GUARD_DEFICIT_V == pytest.approx(sg.DEFICIT_V) and om.DEFICIT_S == sg.DEFICIT_S
  assert (om.GUARD_PROGRESS_ACCEL, om.GUARD_PROGRESS_RATE) == (sg.PROGRESS_ACCEL, sg.PROGRESS_RATE)
  assert om.GUARD_PROGRESS_WINDOW_S == sg.PROGRESS_WINDOW_S
  assert (om.GUARD_ALLOWANCE_RAMP_ACCEL, om.GUARD_ALLOWANCE_MIN_S) == (sg.ALLOWANCE_RAMP_ACCEL, sg.ALLOWANCE_MIN_S)
  assert om.GUARD_ALLOWANCE_MAX_S == sg.ALLOWANCE_MAX_S
  assert (om.GUARD_TARGET_INCREASE_V, om.GUARD_LIMIT_TRANSITION_S) == (sg.TARGET_INCREASE_V, sg.LIMIT_TRANSITION_S)
  assert (om.GUARD_SATURATION_ACCEL, om.GUARD_SATURATION_S) == (sg.SATURATION_ACCEL, sg.SATURATION_S)
  assert (om.GUARD_CURVE_OFFSET_ACCEL, om.GUARD_TURN_ACCEL_LIMIT, om.GUARD_CREEP_V) == (sg.CURVE_OFFSET_ACCEL, sg.TURN_ACCEL_LIMIT, CREEP_V)
  assert om.UNEXPLAINED_RESET_S == sg.EXPLAINED_RESET_S


def test_real_guard_progress_allowance_is_credited_then_runs_out():
  # 9 m/s under the target with the planner asking +0.3 m/s^2 throughout: the allowance (deficit / 0.3 = 30 s) explains the
  # first 30 s, then the deficit is unexplained; the guard alerts on the first frame beyond 5 s of that
  rows = _real_guard_rows([{"v": 20., "a_final": 0.3} for _ in range(800)])
  gt = om.guard_timing(rows, "closed")
  assert gt["agreement"]["fraction"] == 1.0, gt["agreement"]
  assert all("progressAllowance" in r["guard_reasons"] for r in rows[:599]) and not rows[600]["guard_reasons"]
  assert gt["unexplained_seconds"] == pytest.approx(10., abs=0.1) and gt["silent_seconds"] == pytest.approx(5., abs=0.06)
  assert gt["silent_over_deadline"] == 0 and gt["status"] == om.PASS  # exactly 5.0 s silent, announced from 5.05 s
  first_alert = next(i for i, r in enumerate(rows) if r["guard_alert"] == "True")
  assert first_alert == 700 and gt["announced_seconds"] == pytest.approx((800 - first_alert) * om.DT, abs=0.01)  # 30 s spent from the engage frame


def test_real_guard_saturation_is_inconclusive_in_open_loop_and_explained_in_closed_loop():
  # the allowance spent first (5 s of progress at the target), then a deficit with +0.5 asked and nothing delivered
  frames = [{"v": 65. / om.MPH, "a_final": 0.3} for _ in range(100)] + [{"v": 20., "a_final": 0.5, "a_ego": 0.} for _ in range(200)]
  rows = _real_guard_rows(frames)
  assert "actuatorSaturation" in rows[150]["guard_reasons"] and "progressAllowance" not in rows[150]["guard_reasons"]
  open_loop = om.guard_timing(rows, "open")
  assert open_loop["agreement"]["fraction"] == 1.0
  assert open_loop["inconclusive_seconds"] == pytest.approx(8., abs=0.1) and open_loop["silent_seconds"] == pytest.approx(2., abs=0.1)
  assert open_loop["status"] == om.INCONCLUSIVE and "saturation" in open_loop["status_reason"]
  closed = om.guard_timing(rows, "closed")
  assert closed["inconclusive_seconds"] == 0. and closed["silent_seconds"] == pytest.approx(2., abs=0.1) and closed["status"] == om.PASS


def test_real_guard_uncertain_stop_counts_as_announced():
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import Backing
  frames = [{"v": 65. / om.MPH, "a_final": 0.3} for _ in range(100)]
  frames += [{"v": 20., "a_final": -0.3, "model_in": True, "uncorroborated_stop": True, "backing": Backing.REQUEST} for _ in range(200)]
  rows = _real_guard_rows(frames)
  assert all(r["guard_uncertain_stop"] == "True" and r["guard_uncertain_active"] == "True" and not r["guard_reasons"] for r in rows[100:])
  gt = om.guard_timing(rows, "open")
  assert gt["unexplained_seconds"] == pytest.approx(10., abs=0.1) and gt["silent_seconds"] == 0. and gt["announced_seconds"] == pytest.approx(10., abs=0.1)
  assert gt["status"] == om.PASS and gt["agreement"]["fraction"] == 1.0
  # the same deficit without the uncertain-stop event is silent until the alert
  plain = _real_guard_rows(frames[:100] + [{"v": 20., "a_final": -0.3} for _ in range(200)])
  gt2 = om.guard_timing(plain, "open")
  assert gt2["silent_seconds"] == pytest.approx(5., abs=0.06) and gt2["announced_seconds"] == pytest.approx(5., abs=0.06)
  # the debounced episode the driver is shown is the announcement; a raw flag the planner no longer shows is not
  shown = [dict(r, guard_uncertain_stop="False") for r in rows]
  assert om.guard_timing(shown, "open")["silent_seconds"] == 0.
  raw_only = [dict(r, guard_uncertain_active="False") for r in rows]
  assert om.guard_timing(raw_only, "open")["silent_seconds"] == pytest.approx(5., abs=0.06)


def test_real_guard_deadline_boundary_exactly_five_seconds_and_one_frame_beyond():
  lead_in = [{"v": 65. / om.MPH, "a_final": 0.3} for _ in range(100)]
  back = [{"v": 65. / om.MPH, "a_final": 0.} for _ in range(40)]
  exactly = _real_guard_rows(lead_in + [{"v": 20., "a_final": 0.} for _ in range(100)] + back)
  assert not any(r["guard_alert"] == "True" for r in exactly)  # the guard alerts only beyond 5 s
  gt = om.guard_timing(exactly, "closed")
  assert gt["longest_silent_s"] == pytest.approx(5., abs=0.01) and gt["silent_over_deadline"] == 0 and gt["status"] == om.PASS
  beyond = _real_guard_rows(lead_in + [{"v": 20., "a_final": 0.} for _ in range(101)] + back)
  assert beyond[200]["guard_alert"] == "True" and float(beyond[200]["guard_deficit_s"]) == pytest.approx(5.05)
  gt = om.guard_timing(beyond, "closed")
  assert gt["longest_silent_s"] == pytest.approx(5., abs=0.01) and gt["announced_seconds"] == pytest.approx(0.05, abs=0.001)
  assert gt["silent_over_deadline"] == 0
  # a deficit the guard never announces (its alert absent from the rows) is over the deadline on the first frame beyond 5 s
  for r in beyond:
    r["guard_alert"] = "False"
  gt = om.guard_timing(beyond, "closed")
  assert gt["longest_silent_s"] == pytest.approx(5.05, abs=0.01) and gt["silent_over_deadline"] == 1 and gt["status"] == om.FAIL


def test_recovery_credit_is_a_progress_budget_not_a_wall_clock():
  # engaged 6.8 m/s under the target (budget 22.7 s): the speed rises 0.15 m/s^2 for 10 s with nothing asked, then holds
  rows = om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 44.7)])
  for r in rows:
    t = float(r["t"])
    r["v_ego"] = r["v_rec"] = 20. + 0.15 * min(t, 10.)
  ctx = om._contexts(rows)
  reasons = [om.reasons(r, c) for r, c in zip(rows, ctx, strict=True)]
  rising = list(range(21, 200))  # trend visible after the first second
  assert all("recovery" in reasons[i] for i in rising), [reasons[i] for i in rising if "recovery" not in reasons[i]][:3]
  assert not any("recovery" in reasons[i] for i in range(230, 800))  # no request, no trend: no credit, whatever the clock says
  assert 12. < ctx[-1]["recovery_budget_s"] < 14.  # the budget was spent on the progress frames only
  gt = om.deficit_intervals(rows, ctx)
  assert gt["unexplained_seconds"] == pytest.approx(40. - 9.35, abs=0.15)  # credited from t=1.0 while the 1 s trend stays >= 0.1 m/s


def test_native_solver_build_record_is_verified_before_use(tmp_path, monkeypatch):
  from tools.rivpilot.replay import native_solver as ns
  out = tmp_path / "native"
  (out / ns.GENERATED).mkdir(parents=True)
  with pytest.raises(ns.NativeSolverError, match="missing"):
    ns.write_build_info(out, commit="abc123")
  (out / ns.BINDING).write_bytes(b"not an extension")
  for lib in ns.RUNTIME_LIBS:
    (out / ns.GENERATED / lib).write_bytes(lib.encode())
  ident = _identity(commit="abc123")
  with pytest.raises(ns.NativeSolverError, match="build-info"):
    ns.verify(out, ident)  # no record: not a build the oracle trusts
  info = ns.write_build_info(out, identity=ident)
  assert set(info["files"]) == {ns.BINDING, *(f"{ns.GENERATED}/{lib}" for lib in ns.RUNTIME_LIBS)} and "gcc" in info["toolchain"]
  rec = ns.verify(out, ident)
  assert rec["verified"] and rec["commit_matches"] and rec["eligible"] and rec["source_commit"] == "abc123" and rec["problems"] == []
  assert rec["file_hashes"][ns.BINDING] == info["files"][ns.BINDING]["sha256"]
  # the code moved on: native but diagnostic, with the reason; a changed or missing file, or a foreign ABI, is refused
  stale = ns.verify(out, {**ident, "commit": "def456", "tree_hash": "U"})
  assert stale["verified"] and not stale["eligible"] and "abc123 vs def456" in stale["problems"][0] and "differ" in stale["problems"][0]
  # a commit alone is no identity: the keyword is gone, and a record without a tree hash never qualifies
  with pytest.raises(TypeError):
    ns.verify(out, commit="abc123")
  with pytest.raises(TypeError):
    ns.install(out, commit="abc123")
  bare = ns.verify(out, {"commit": "abc123", "clean": True, "tree_hash": None, "submodules": {}})
  assert bare["verified"] and not bare["eligible"] and "commit alone" in bare["problems"][0]
  (out / ns.GENERATED / "libhpipm.so").write_bytes(b"changed")
  with pytest.raises(ns.NativeSolverError, match="sha256 mismatch"):
    ns.verify(out, ident)
  (out / ns.GENERATED / "libhpipm.so").unlink()
  with pytest.raises(ns.NativeSolverError, match="missing"):
    ns.verify(out, ident)
  (out / ns.GENERATED / "libhpipm.so").write_bytes(b"libhpipm.so")
  ns.write_build_info(out, identity=ident)
  m = json.loads((out / ns.BUILD_INFO).read_text())
  m["toolchain"]["ext_suffix"] = ".cpython-311-x86_64-linux-gnu.so"
  (out / ns.BUILD_INFO).write_text(json.dumps(m))
  with pytest.raises(ns.NativeSolverError, match="python ABI"):
    ns.verify(out, ident)
  # an unloadable binding is refused at import, never approximated, and nothing is left installed
  ns.write_build_info(out, identity=ident)
  with pytest.raises(ns.NativeSolverError, match="import failed"):
    ns.install(out, ident)
  assert ns.RECORD is None
  # the directory and the build request are read from the command line or the environment before the planner is imported
  monkeypatch.setattr(ns.sys, "argv", ["planner_oracle", ns.DIR_ARG, str(out), ns.BUILD_ARG, "00000038"])
  assert ns.requested() == (out, True)
  monkeypatch.setattr(ns.sys, "argv", ["planner_oracle"])
  monkeypatch.setenv(ns.DIR_ENV, str(out))
  assert ns.requested() == (out, False)
  monkeypatch.delenv(ns.DIR_ENV)
  monkeypatch.setenv(ns.BUILD_ENV, "1")
  with pytest.raises(ns.NativeSolverError, match="needs"):
    ns.prepare()  # a build without a place to keep it
  # a native run from another commit is diagnostic; from this commit it still needs the fidelity check
  rows = om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.)])
  acc = om.compute(rows, run={**_good_run(), "native_solver": dict(stale)})["acceptance"]
  assert not acc["evidence"]["eligible"] and "not from the code under replay" in acc["reasons"]["evidence"]
  run = {**_good_run(), "native_solver": dict(rec)}
  acc = om.compute(rows, run=run)["acceptance"]
  assert not acc["evidence"]["eligible"] and "fidelity" in acc["reasons"]["evidence"]
  run["native_solver"]["fidelity"] = {"status": om.PASS, "status_reason": "measured"}
  assert om.compute(rows, run=run)["acceptance"]["evidence"]["eligible"]


def test_host_solver_fidelity_gates_native_eligibility(tmp_path):
  def rows_with_recorded(err: float, source_mismatch_every: int = 0, stop_mismatch: int = 0, n_s: float = 60.):
    rows = om.synthetic_rows(seconds=n_s, contract_mph=60., speed_mph=[(0., 60.)])
    for i, r in enumerate(rows):
      r["a_target"], r["rec_a_target"], r["rec_source"] = 0.3, 0.3 + (err if i % 2 else 0.), "cruise"
      r["rec_speeds_max_err"], r["rec_accels_max_err"] = 0.01, 0.02
      if source_mismatch_every and i % source_mismatch_every == 0:
        r["rec_source"] = "e2e"
      if i < stop_mismatch:
        r["rec_should_stop"] = "True"
    return rows
  native_run = {**_good_run(), "overrides": {}}
  rep = om.reproduction(rows_with_recorded(0.01))
  assert rep["a_target_p99_abs"] == pytest.approx(0.01) and rep["trajectory_speeds"]["within_tol"] == 1.0 and rep["source_disagreements"] == 0
  good = om.fidelity(rep, native_run)
  assert good["status"] == om.PASS and good["a_target"]["within_tol"] == 1.0, good
  # half the frames 0.06 off: under 99 % within tolerance -> fail; 2 % source disagreements -> fail; shouldStop -> fail
  assert om.fidelity(om.reproduction(rows_with_recorded(0.06)), native_run)["status"] == om.FAIL
  assert "plan-source" in om.fidelity(om.reproduction(rows_with_recorded(0.01, source_mismatch_every=50)), native_run)["status_reason"]
  assert "shouldStop" in om.fidelity(om.reproduction(rows_with_recorded(0.01, stop_mismatch=3)), native_run)["status_reason"]
  # not applicable off the drive's own open-loop configuration, inconclusive on too few frames
  assert om.fidelity(rep, {**native_run, "mode": "closed"})["status"] == om.NOT_APPLICABLE
  assert om.fidelity(rep, {**native_run, "overrides": {"RivPilotCombinedSpeed": "1"}})["status"] == om.NOT_APPLICABLE
  assert om.fidelity(om.reproduction(rows_with_recorded(0.01, n_s=20.)), native_run)["status"] == om.INCONCLUSIVE
  # a host-loaded solver is evidence only with a passing fidelity block; another run takes it from the fidelity file
  base = {**_good_run()["native_solver"]}
  del base["fidelity"]
  rows = om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.)])
  none = om.compute(rows, run={**native_run, "native_solver": dict(base)})["acceptance"]
  assert not none["evidence"]["eligible"] and "fidelity" in none["reasons"]["evidence"]
  with_fid = om.compute(rows, run={**native_run, "native_solver": {**base, "fidelity": good}})["acceptance"]
  assert with_fid["evidence"]["eligible"]
  fid_file = tmp_path / "metrics.json"
  fid_file.write_text(json.dumps({"run": {**native_run, "native_solver": {**base, "fidelity": good}}}))
  loaded = om.load_fidelity(fid_file, base)
  assert loaded["status"] == om.PASS and loaded["from"] == str(fid_file)
  assert om.load_fidelity(fid_file, {**base, "checkout_commit": "other"})["status"] == om.FAIL
  fid_file.write_text(json.dumps({"run": {**native_run, "native_solver": {**base, "fidelity": {**good, "status": om.FAIL, "status_reason": "x"}}}}))
  assert "did not pass" in om.load_fidelity(fid_file, base)["status_reason"]
  assert om.load_fidelity(tmp_path / "missing.json", base)["status"] == om.FAIL


def test_guard_disabled_is_a_negative_control_and_alerts_are_counted(tmp_path):
  events = fx.synthetic_drive(fx.Script(duration_s=30., lead=False, recovery_accel=0.))
  on, rows_on = _run(events, tmp_path, "guard-on")
  off, rows_off = _run(events, tmp_path, "guard-off", disable_guard=True)
  assert on["guard_alerts"]["alert_episodes"] >= 1 and on["guard_alerts"]["alert_seconds"] > 10.
  assert off["guard_alerts"]["alert_episodes"] == 0 and all(r["guard_alert"] == "False" for r in rows_off)
  assert off["run"]["guard_disabled"] and "negative control" in off["acceptance"]["reasons"]["evidence"]
  assert on["guard_timing"]["silent_over_deadline"] == 0 and off["guard_timing"]["silent_over_deadline"] >= 1  # the metric bites without the guard
  assert off["guard_timing"]["status"] == om.FAIL and on["guard_timing"]["status"] == om.PASS
  # contract violations are located by segment for the report
  rows = om.synthetic_rows(seconds=20., contract_mph=60., speed_mph=[(0., 60.)], contract_state="fresh")
  for r in rows[100:140]:
    r["v_target"] = 66 / om.MPH
  c = om.contract_check(rows)
  assert c["violations"] == 40 and c["violations_by_segment"]["0"]["frames"] == 40 and c["violations_by_segment"]["0"]["worst_excess_mph"] == 6.
  # the report lists each failure with its place and classifies every inconclusive reason
  from tools.rivpilot.replay import oracle_report as orp
  text = orp.render({("synthetic", "guard-off"): off, ("synthetic", "guard-on"): on}, main_ref="m", head="h")
  assert "## Every failure" in text and "silent " in text and "from segment 0 at" in text
  assert "absent scenario" in text and "insufficient evidence" in text and "## Guard announcements" in text


def _git_repo(tmp_path):
  """A tiny checkout with the identity paths, for provenance tests."""
  import subprocess
  root = tmp_path / "repo"
  (root / "tools/rivpilot/replay").mkdir(parents=True)
  (root / "tools/rivpilot/replay/x.py").write_text("a = 1\n")
  (root / "uv.lock").write_text("lock\n")
  env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "HOME": str(tmp_path)}
  for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "one"]):
    subprocess.run(cmd, cwd=root, check=True, env=env)
  return root


def test_native_provenance_binds_to_the_source_tree_not_only_head(tmp_path):
  from tools.rivpilot.replay import native_solver as ns
  root = _git_repo(tmp_path)
  paths = ("tools/rivpilot/replay", "uv.lock")
  ident = ns.source_identity(root, paths)
  assert ident["clean"] and ident["tree_hash"] and ident["files"] == 2
  out = tmp_path / "native"
  (out / ns.GENERATED).mkdir(parents=True)
  (out / ns.BINDING).write_bytes(b"binding")
  for lib in ns.RUNTIME_LIBS:
    (out / ns.GENERATED / lib).write_bytes(lib.encode())
  ns.write_build_info(out, identity=ident)
  assert ns.verify(out, identity=ident)["eligible"]
  # the same HEAD with a modified source file: not the code that was built, so not eligible (and a build is refused)
  (root / "tools/rivpilot/replay/x.py").write_text("a = 2\n")
  dirty = ns.source_identity(root, paths)
  assert not dirty["clean"] and dirty["commit"] == ident["commit"] and dirty["tree_hash"] != ident["tree_hash"]
  rec = ns.verify(out, identity=dirty)
  assert rec["verified"] and not rec["eligible"] and "uncommitted" in rec["problems"][0] and "differ" in rec["problems"][0]
  # an in-tree binding nobody recorded is native but never evidence
  unverified = ns.unverified_record("in-tree native binding without a provenance record")
  rows = om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.)])
  acc = om.compute(rows, run={**_good_run(), "native_solver": unverified})["acceptance"]
  assert not acc["evidence"]["eligible"] and "not verified" in acc["reasons"]["evidence"]
  acc = om.compute(rows, run={**_good_run(), "native_solver": None})["acceptance"]
  assert not acc["evidence"]["eligible"] and "provenance" in acc["reasons"]["evidence"]
  # the identity covers the replay's import closure, not only the listed paths: an edit to an imported dependency
  # outside them changes the tree hash, and the evaluator files are hashed apart (they are not replay identity)
  files = ns.identity_files()
  for dep in ("tools/rivpilot/tests/host_env.py", "openpilot/selfdrive/car/cruise.py", "openpilot/selfdrive/controls/lib/longcontrol.py",
              "openpilot/selfdrive/controls/lib/longitudinal_mpc_lib/long_mpc.py", "opendbc_repo/opendbc/car/rivian/carcontroller.py",
              "opendbc_repo/opendbc/car/interfaces.py", "tools/rivpilot/sim/rivian_plant.py", "tools/rivpilot/replay/native_solver.py"):
    assert dep in files, dep
  (root / "tools/rivpilot/sim").mkdir()
  (root / "tools/rivpilot/sim/plant.py").write_text("K = 1\n")
  (root / "tools/rivpilot/replay/x.py").write_text("from tools.rivpilot.sim import plant\n")
  (root / "tools/rivpilot/replay/oracle_metrics.py").write_text("E = 1\n")
  subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
  subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "dep"], check=True)
  roots = ("tools/rivpilot/replay/x.py",)
  before = ns.source_identity(root, paths, roots)
  assert before["clean"] and "tools/rivpilot/sim/plant.py" in ns.identity_files(root, paths, roots)
  (root / "tools/rivpilot/sim/plant.py").write_text("K = 2\n")  # an imported dependency outside the listed paths
  after = ns.source_identity(root, paths, roots)
  assert not after["clean"] and after["tree_hash"] != before["tree_hash"] and after["evaluator_hash"] == before["evaluator_hash"]
  assert not ns.verify(out, after)["eligible"]
  (root / "tools/rivpilot/sim/plant.py").write_text("K = 1\n")
  (root / "tools/rivpilot/replay/oracle_metrics.py").write_text("E = 2\n")  # the evaluator: not replay identity
  evaluator_only = ns.source_identity(root, paths, roots)
  assert evaluator_only["tree_hash"] == before["tree_hash"] and evaluator_only["evaluator_hash"] != before["evaluator_hash"]
  # relative imports resolve against the importing package, recursively: a dependency reached only through
  # `from .dep import ...` (and `from ..pkg import ...`) is identity too
  (root / "tools/rivpilot/osm").mkdir()
  (root / "tools/rivpilot/osm/__init__.py").write_text("")
  (root / "tools/rivpilot/osm/build.py").write_text("from .dep import X\nfrom . import region\nfrom ..sim import plant\n")
  (root / "tools/rivpilot/osm/dep.py").write_text("from .deeper import Y\nX = 1\n")
  (root / "tools/rivpilot/osm/deeper.py").write_text("Y = 1\n")
  (root / "tools/rivpilot/osm/region.py").write_text("R = 1\n")
  (root / "tools/rivpilot/replay/oracle_metrics.py").write_text("E = 1\n")
  (root / "tools/rivpilot/replay/x.py").write_text("from tools.rivpilot.osm import build\n")
  subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
  subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "rel"], check=True)
  files = ns.identity_files(root, paths, roots)
  for dep in ("tools/rivpilot/osm/dep.py", "tools/rivpilot/osm/deeper.py", "tools/rivpilot/osm/region.py", "tools/rivpilot/osm/__init__.py",
              "tools/rivpilot/sim/plant.py"):
    assert dep in files, (dep, files)
  rel_before = ns.source_identity(root, paths, roots)
  assert rel_before["clean"]
  (root / "tools/rivpilot/osm/deeper.py").write_text("Y = 2\n")  # reached only through two relative imports
  rel_after = ns.source_identity(root, paths, roots)
  assert not rel_after["clean"] and rel_after["tree_hash"] != rel_before["tree_hash"] and not ns.verify(out, rel_after)["eligible"]
  for dep in ("tools/rivpilot/osm/region.py", "tools/rivpilot/osm/junction_build.py", "tools/rivpilot/osm/junctions.py", "tools/rivpilot/osm/lookup.py"):
    assert dep in ns.identity_files(), dep  # the real tree: osm/build.py's relative imports


def test_fidelity_reference_is_bound_to_the_same_solver_code_and_config(tmp_path):
  ident = _identity(commit="abc")
  native = {"source_commit": "abc", "checkout_commit": "abc", "eligible": True, "verified": True, "source_identity": ident, "file_hashes": {"b": "1"}}
  good_run = {**_good_run(), "native_solver": native, "overrides": {}, "personality": "recorded", "evidence": "lookup", "mode": "open"}

  def rows_with_recorded(outside: int = 0, source_mismatch: int = 0):
    rows = om.synthetic_rows(seconds=50., contract_mph=60., speed_mph=[(0., 60.)])
    for i, r in enumerate(rows):
      r["a_target"], r["rec_a_target"], r["rec_source"] = 0.3, 0.3 + (0.06 if i < outside else 0.), "cruise" if i >= source_mismatch else "e2e"
    return rows
  rep = om.reproduction(rows_with_recorded())
  good = om.fidelity(rep, good_run)
  assert good["status"] == om.PASS and good["reference"]["source_identity"] == ident
  # exact boundaries on unrounded counts: 1 % disagreements fails, 99.0 % within passes, 10 of 1000 outside is 99.0 %
  assert om.fidelity(om.reproduction(rows_with_recorded(source_mismatch=10)), good_run)["status"] == om.FAIL
  assert om.fidelity(om.reproduction(rows_with_recorded(source_mismatch=9)), good_run)["status"] == om.PASS
  assert om.fidelity(om.reproduction(rows_with_recorded(outside=10)), good_run)["status"] == om.PASS
  assert om.fidelity(om.reproduction(rows_with_recorded(outside=11)), good_run)["status"] == om.FAIL
  # overrides of any kind, an unverified solver or unpaired plans never produce a fidelity record
  assert om.fidelity(rep, {**good_run, "personality": "aggressive"})["status"] == om.NOT_APPLICABLE
  assert om.fidelity(rep, {**good_run, "evidence": "clear"})["status"] == om.NOT_APPLICABLE
  assert om.fidelity(rep, {**good_run, "native_solver": {**native, "eligible": False, "problems": ["dirty"]}})["status"] == om.INCONCLUSIVE
  assert om.fidelity(rep, {**good_run, "pairing": {"model_frames": 1000, "paired": 900}})["status"] == om.INCONCLUSIVE
  # a reference qualifies only the very same code, solver files and configuration, and only when it was itself verified
  def reference(run, block):
    f = tmp_path / "ref.json"
    f.write_text(json.dumps({"run": {**run, "native_solver": {**run["native_solver"], "fidelity": block}}}))
    return f
  assert om.load_fidelity(reference(good_run, good), native)["status"] == om.PASS
  foreign = {**good_run, "native_solver": {**native, "checkout_commit": "zzz", "source_identity": {**ident, "commit": "zzz", "tree_hash": "Z"}}}
  assert "other code" in om.load_fidelity(reference(foreign, good), native)["status_reason"]
  ineligible = {**good_run, "native_solver": {**native, "eligible": False}}
  assert "not verified" in om.load_fidelity(reference(ineligible, good), native)["status_reason"]
  overridden = {**good_run, "overrides": {"RivPilotCombinedSpeed": "1"}}
  assert "own configuration" in om.load_fidelity(reference(overridden, good), native)["status_reason"]
  other_files = {**native, "file_hashes": {"b": "2"}}
  assert "other built solver files" in om.load_fidelity(reference(good_run, good), other_files)["status_reason"]


def test_lead_tail_loss_and_missing_guard_inputs_are_inconclusive():
  run = {"route": "rows", "mode": "open", "segments": [0]}
  base = om.compute(_lead_rows(), run=run)
  assert base["lead"]["per_episode"][0]["t_min_gap"] == pytest.approx(14.95, abs=0.06)
  # the lead stops closing but stays observed: complete evidence, no regression
  steady = _lead_rows()
  for r in steady:
    if 12. <= float(r["t"]) < 15.:
      r["lead_v"] = r["v_ego"]  # same speed: present, not closing
  assert om.compute(steady, baseline=base, run=run)["lead"]["status"] in (om.PASS, om.FAIL)
  assert om.compute(steady, baseline=base, run=run)["lead"]["unmatched"] == 0
  # the final 0.5 s (the closest approach) unobserved: inconclusive, named as the tail
  tail = _lead_rows()
  for r in tail:
    if float(r["t"]) >= 14.5:
      r["lead"] = "False"
  lead = om.compute(tail, baseline=base, run=run)["lead"]
  assert lead["unmatched"] == 1 and lead["status"] == om.INCONCLUSIVE and lead["account"]["tracks"][0]["missing"] == 10
  assert om.lead_observed(tail[-1]) == "none" and om.lead_observed(steady[250]) == "observed" and om.lead_observed(_lead_rows()[150]) == "closing"
  # guard inputs missing on part of an active deficit: that time is neither silent nor explained, and the result is inconclusive
  rows = om.synthetic_rows(seconds=30., contract_mph=60., speed_mph=[(0., 60.), (10., 50.)])
  for r in rows:
    r["guard_base_target"] = 60. / om.MPH if float(r["t"]) < 15. else float("nan")
  gt = om.guard_timing(rows, "closed")
  assert gt["invalid_input_seconds"] == pytest.approx(15., abs=0.1) and gt["silent_seconds"] == pytest.approx(5., abs=0.1)
  assert gt["status"] == om.INCONCLUSIVE and "guard base target" in gt["status_reason"]
  for r in rows:
    r["guard_base_target"] = 60. / om.MPH if float(r["t"]) < 20. else float("nan")
  assert om.guard_timing(rows, "closed")["status"] == om.FAIL  # 10 s silent before the inputs vanish: independent evidence fails it


def test_closed_loop_scene_validity_bounds_decide_what_is_judged():
  def closed_rows(diverge_from_s: float | None, lead_from_s: float = 5., gap_shift: float = 0.):
    rows = _lead_rows()
    for r in rows:
      t = float(r["t"])
      r["x_sim"], r["x_rec"] = 1000. + 26.8 * t, 1000. + 26.8 * t
      if diverge_from_s is not None and t >= diverge_from_s:
        r["x_sim"] = float(r["x_rec"]) + 40. * (t - diverge_from_s)  # the plant pulls ahead, 40 m per second
      if t < lead_from_s:
        r["lead"] = "False"
      if r["lead"] == "True":
        r["lead_d"] = str(float(r["lead_d"]) + gap_shift)
    return rows
  run = {"route": "rows", "mode": "closed", "segments": [0]}
  base = om.compute(closed_rows(None), run=run)
  assert base["lead"]["episodes"] == 1
  # a valid early regression (gap 5 m closer while within the bounds) followed by a divergence at 8 s: still a FAIL
  early = om.compute(closed_rows(diverge_from_s=8., gap_shift=-5.), baseline=base, run=run)["lead"]
  assert early["gap_worse"] == 1 and early["status"] == om.FAIL and early["deltas"][0]["candidate"]["scene"] == "diverged"
  assert early["deltas"][0]["candidate"]["valid_until_t"] == pytest.approx(8.4, abs=0.1)  # 15 m at 40 m/s after 8 s
  # the same regression first seen after the divergence: not judged, inconclusive with the bound named
  late = om.compute(closed_rows(diverge_from_s=4., lead_from_s=5., gap_shift=-5.), baseline=base, run=run)["lead"]
  assert late["gap_worse"] == 0 and late["status"] == om.INCONCLUSIVE and late["post_divergence_encounters"] == 1
  assert "validity bounds" in late["deltas"][0]["result"] and "15.0" not in late["validity_bounds"] and late["validity_bounds"]["position_m"] == 15.
  # a crossing after the divergence is reported, not a verdict; one in a valid scene fails
  rows = closed_rows(diverge_from_s=4.)
  rows[300]["lead_crossed"], rows[300]["lead_crossings"] = "True", 1
  post = om.compute(rows, baseline=base, run=run)["lead"]
  assert post["crossings_post_divergence"] == 1 and post["crossings_valid"] == 0 and post["status"] == om.INCONCLUSIVE
  rows = closed_rows(None)
  rows[300]["lead_crossed"], rows[300]["lead_crossings"] = "True", 1
  assert om.compute(rows, baseline=base, run=run)["lead"]["status"] == om.FAIL
  # the baseline's own scene counts: a baseline that diverged before the lead appeared leaves nothing to judge against,
  # a valid candidate is then inconclusive, not a pass and not a fail (even 5 m closer to the lead)
  diverged_base = om.compute(closed_rows(diverge_from_s=4.), run=run)
  ep = diverged_base["lead"]["per_episode"][0]
  assert ep["scene"] == "diverged" and ep["valid_until_t"] == pytest.approx(5.0, abs=0.1) and ep["max_position_divergence_m"] > 100.
  for shift in (0., -5.):
    against_diverged = om.compute(closed_rows(None, gap_shift=shift), baseline=diverged_base, run=run)["lead"]
    assert against_diverged["status"] == om.INCONCLUSIVE and against_diverged["gap_worse"] == 0 and against_diverged["matched"] == 0
    assert "baseline's own plant left the validity bounds" in against_diverged["deltas"][0]["result"]
  # a baseline that diverged mid-encounter is judged on the prefix where both plants were comparable: no regression there is
  # inconclusive (the closest approach lies after it), a regression there is still a fail
  mid_base = om.compute(closed_rows(diverge_from_s=8.), run=run)
  no_regression = om.compute(closed_rows(None), baseline=mid_base, run=run)["lead"]
  assert no_regression["status"] == om.INCONCLUSIVE and "closest approach lies after" in no_regression["deltas"][0]["result"]
  assert om.compute(closed_rows(None, gap_shift=-5.), baseline=mid_base, run=run)["lead"]["status"] == om.FAIL
  # two valid scenes whose plants sit 3 m apart: the gap delta is confounded by drift, not a verdict either way
  apart = closed_rows(None, gap_shift=-3.)
  for r in apart:
    r["x_sim"] = float(r["x_sim"]) + 3.
  confounded = om.compute(apart, baseline=base, run=run)["lead"]
  assert confounded["status"] == om.INCONCLUSIVE and confounded["gap_worse"] == 0 and "confounded" in confounded["deltas"][0]["result"]
  assert confounded["deltas"][0]["history"]["max_position_m"] == pytest.approx(3., abs=0.1)
  assert confounded["deltas"][0]["history"]["comparable_until_t"] == pytest.approx(5.0, abs=0.06)
  # the brake onset carries the divergence on that frame, apart from the window maximum
  onset = om.compute(closed_rows(diverge_from_s=8.), baseline=base, run=run)["lead"]["deltas"][0]["candidate"]
  assert onset["position_divergence_at_onset_m"] == 0. and onset["max_position_divergence_m"] > 100.
  # closed loop without position coordinates: the scene is unknown, never valid: inconclusive, throughout or part way
  blind = closed_rows(None)
  for r in blind:
    r["x_sim"] = float("nan")
  unknown = om.compute(blind, baseline=base, run=run)["lead"]
  assert unknown["status"] == om.INCONCLUSIVE and unknown["matched"] == 0 and unknown["deltas"][0]["candidate"]["scene"] == "unknown"
  assert "cannot be validated" in unknown["deltas"][0]["result"]
  half_blind = closed_rows(None)
  for r in half_blind:
    if float(r["t"]) >= 10.:
      r["x_rec"] = float("nan")
  unknown = om.compute(half_blind, baseline=base, run=run)["lead"]
  assert unknown["status"] == om.INCONCLUSIVE and unknown["deltas"][0]["candidate"]["valid_until_t"] == pytest.approx(10., abs=0.06)
  assert om.compute(half_blind, baseline=base, run={**run, "mode": "open"})["lead"]["status"] != om.INCONCLUSIVE  # open loop: recorded geometry


def test_report_series_and_labelled_misses(tmp_path):
  from tools.rivpilot.replay import oracle_report as orp
  m = _fake_metrics("r1", "cfg")
  m["guard_timing"] = {"status": "pass", "deficit_seconds": 10., "unexplained_seconds": 4., "announced_seconds": 4., "silent_seconds": 0.,
                       "longest_silent_s": 0., "silent_over_deadline": 0}
  m["deficit_intervals"].update({"silent_seconds": 30., "silent_over_deadline": 3})
  m["stops"].update({"newly_missed": 0, "newly_missed_labelled_only": 1, "autonomous_count": 1})
  text = orp.render({("r1", "cfg"): m}, main_ref="m", head="h")
  row = next(line for line in text.splitlines() if line.startswith("| r1 | cfg |") and "**0**" in line)
  assert "| 0.0 | 0.0 | **0** | 30.0 | 3 |" in row  # the guard series carries the verdict, the contract series sits beside it
  assert "| 1 | 1 |" in row  # one labelled-only miss counts as newly missed


def test_lead_relevance_rules_and_recovery_as_handled():
  run = {"route": "rows", "mode": "open", "segments": [0]}
  # a worse TTC far above the relevance bound is noise; a later onset that ends further away is not a regression
  far = _lead_rows()
  for r in far:
    if r["lead"] == "True":
      r["lead_d"], r["lead_v"] = str(float(r["lead_d"]) + 200.), str(float(r["v_ego"]) - 2.)  # closing slowly from far: TTC > 100 s
  base_far = om.compute(far, run=run)
  slower = [dict(r, lead_v=str(float(r["v_ego"]) - 2.1)) if r["lead"] == "True" else dict(r) for r in far]
  assert om.compute(slower, baseline=base_far, run=run)["lead"]["ttc_worse"] == 0
  base = om.compute(_lead_rows(), run=run)
  later_but_further = _lead_rows()
  for r in later_but_further:
    t = float(r["t"])
    if r["lead"] == "True":
      r["lead_d"] = str(float(r["lead_d"]) + 10.)
    if 6. <= t < 6.5:
      r["a_target"] = 0.
  assert om.compute(later_but_further, baseline=base, run=run)["lead"]["onset_later"] == 0
  later_same = _lead_rows()
  for r in later_same:
    if 6. <= float(r["t"]) < 6.5:
      r["a_target"] = 0.
  assert om.compute(later_same, baseline=base, run=run)["lead"]["onset_later"] == 1
  # a crossing while the driver had control, or with the plant's error larger than half the recorded gap, is not a verdict
  rows = om.synthetic_rows(seconds=10., contract_mph=60., speed_mph=[(0., 60.)])
  for r in rows:
    r["x_sim"], r["x_rec"] = 1004., 1000.
  rows[50]["lead_crossed"], rows[50]["lead_crossings"], rows[50]["long_active"] = "True", 1, "False"
  closed = {"route": "rows", "mode": "closed", "segments": [0]}
  m = om.compute(rows, run=closed)["lead"]
  assert m["crossings_valid"] == 0 and m["crossings_post_divergence"] == 1 and m["status"] == om.INCONCLUSIVE
  rows[50]["long_active"], rows[50]["lead_d_rec"] = "True", 5.  # 4 m of error against a 5 m gap: the scene is not valid
  m = om.compute(rows, run=closed)["lead"]
  assert m["crossings_valid"] == 0 and m["crossings_post_divergence"] == 1
  rows[50]["lead_d_rec"] = 30.
  assert om.compute(rows, run=closed)["lead"]["crossings_valid"] == 1
  # a recovery episode is the guard acting: handled, not silent; open-loop tracking of another configuration is not applicable
  deficit = om.synthetic_rows(seconds=30., contract_mph=60., speed_mph=[(0., 60.), (10., 50.)])
  for r in deficit:
    r["guard_base_target"] = 60. / om.MPH
    r["guard_recovery"] = str(float(r["t"]) >= 14.)
  gt = om.guard_timing(deficit, "closed")
  assert gt["silent_seconds"] == pytest.approx(4., abs=0.1) and gt["announced_seconds"] == pytest.approx(16., abs=0.1) and gt["status"] == om.PASS
  track = om.compute(deficit, run={**_good_run(), "overrides": {"RivPilotCombinedSpeed": "1"}})["tracking"]
  assert track["status"] == om.NOT_APPLICABLE
  assert om.compute(deficit, run={**_good_run(), "overrides": {"RivPilotCombinedSpeed": "1"}, "mode": "closed"})["tracking"]["status"] == om.FAIL


def _full_rows() -> list[dict]:
  """40 s with everything the acceptance needs: Assist on at 60 mph, a closing lead with braking from 5 to 15 s, guard inputs,
  plant coordinates on the recording, and a held autonomous stop from 30 s."""
  rows = om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.), (30., 0.)], contract_state="fresh", sla_active="True")
  for r in rows:
    t = float(r["t"])
    r["x_sim"] = r["x_rec"] = 1000. + 26.8 * min(t, 30.)
    r["guard_base_target"] = r["contract_target"]
    if 5. <= t < 15.:
      r["lead"], r["lead_d"], r["lead_v"] = "True", 80. - 5. * (t - 5.), 50. / om.MPH
      if t >= 6.:
        r["a_target"] = -0.8
    if t >= 30.:
      r["contract_target"], r["v_target"], r["should_stop"], r["rec_should_stop"] = 0., 0., "True", "True"
      r["guard_alert"] = "True"  # the stop under the 60 mph base target is announced by the guard: not silent
  return rows


def test_overall_pass_needs_tracking_judged_here():
  closed = {**_good_run(), "mode": "closed", "counterfactual": {}}
  base_open, base_closed = om.compute(_full_rows(), run=_good_run()), om.compute(_full_rows(), run=closed)
  # the same evidence in closed loop with the configuration under test passes outright: every criterion judged here
  m = om.compute(_full_rows(), baseline=base_closed, run={**closed, "overrides": {"RivPilotCombinedSpeed": "1"}})
  assert m["acceptance"]["overall"] == om.PASS, m["acceptance"]
  # in open loop with another configuration every other criterion passes, but the speed is the recording's: tracking is
  # not applicable and the aggregate stays off pass, naming the closed-loop evidence it needs
  m = om.compute(_full_rows(), baseline=base_open, run={**_good_run(), "overrides": {"RivPilotCombinedSpeed": "1"}})
  a = m["acceptance"]
  assert {a[k] for k in ("deficits", "lead", "stops", "contract", "lead_invariant")} == {om.PASS} and a["tracking"] == om.NOT_APPLICABLE
  assert a["overall"] == om.INCONCLUSIVE and "closed-loop" in a["overall_reason"] and "tracking" in a["overall_reason"]


def test_lead_invariant_and_evaluation_identity(tmp_path):
  from tools.rivpilot.replay import oracle_report as orp
  rows = _lead_rows()
  inv = om.lead_invariant(rows)
  assert inv["status"] == om.PASS and inv["active_lead_frames"] == 200 and inv["violations"] == 0
  rows[150]["a_mpc"] = -1.5  # the lead MPC asked for more braking than was published
  inv = om.lead_invariant(rows)
  assert inv["status"] == om.FAIL and inv["violations"] == 1 and inv["worst"][0]["excess"] == pytest.approx(0.7, abs=1e-3)
  assert om.compute(rows, run=_good_run())["acceptance"]["overall"] == om.FAIL
  # the ACCEL_MIN floor: a candidate under it may only be raised to the floor; any excess above the floor is a violation
  rows[150]["a_mpc"], rows[150]["a_target"] = -3.6, 1.0  # the round-5 repro: a_mpc under the clip, aTarget +1.0
  inv = om.lead_invariant(rows)
  assert inv["status"] == om.FAIL and inv["violations"] == 1 and inv["clipped_at_accel_min"] == 0
  assert inv["worst"][0]["floor"] == pytest.approx(-3.5) and inv["worst"][0]["excess"] == pytest.approx(4.5, abs=1e-3)
  rows[150]["a_target"] = -0.8  # still above the floor
  assert om.lead_invariant(rows)["status"] == om.FAIL
  rows[150]["a_target"] = -3.5  # on the floor: a real clip, counted apart, not a violation
  inv = om.lead_invariant(rows)
  assert inv["status"] == om.PASS and inv["clipped_at_accel_min"] == 1 and inv["violations"] == 0
  rows[150]["a_target"] = -3.6  # under the floor as well: no clip, no violation
  inv = om.lead_invariant(rows)
  assert inv["status"] == om.PASS and inv["clipped_at_accel_min"] == 0
  rows[150]["a_mpc"], rows[150]["a_target"] = 0.5, -0.8
  rows[151]["mpc_valid"] = "False"  # an invalid solve: the planner swapped the candidate for 0, nothing to judge there
  inv = om.lead_invariant(rows)
  assert inv["status"] == om.INCONCLUSIVE and inv["invalid_solve_frames"] == 1 and "invalid" in inv["status_reason"]
  assert om.compute(rows, run=_good_run())["acceptance"]["overall"] != om.PASS
  rows[151]["mpc_valid"] = "True"
  assert om.lead_invariant(rows)["status"] == om.PASS and "published" in om.lead_invariant(rows)["scope"]
  del rows[151]["mpc_valid"]  # the solve validity not recorded at all: inconclusive, not evidence
  inv = om.lead_invariant(rows)
  assert inv["status"] == om.INCONCLUSIVE and inv["no_validity_frames"] == 1 and "not recorded" in inv["status_reason"]
  rows[151]["mpc_valid"] = "True"
  bare = om.lead_invariant([{"lead": "True", "a_mpc": 0.5}])  # a bare row: no KeyError, inconclusive
  assert bare["status"] == om.INCONCLUSIVE and bare["active_lead_frames"] == 0
  rows[150]["a_mpc"] = float("nan")
  assert om.lead_invariant(rows)["status"] == om.INCONCLUSIVE
  assert om.lead_invariant(om.synthetic_rows(seconds=5., contract_mph=60., speed_mph=[(0., 60.)]))["status"] == om.INCONCLUSIVE
  # frames from other replay code than the evaluator's checkout are a re-evaluation: never eligible, and no record in the
  # run can restore eligibility (there is no verifier for reuse)
  foreign = {**_good_run(), "native_solver": {**_good_run()["native_solver"], "source_identity": _identity(commit="abc", tree_hash="OTHER")}}
  m = om.compute(_lead_rows(), run=foreign)
  assert m["run"]["evaluation"]["reevaluated"] and not m["acceptance"]["evidence"]["eligible"]
  assert "not inherited" in m["acceptance"]["reasons"]["evidence"]
  claimed = om.compute(_lead_rows(), run={**foreign, "reuse": {"verified": True, "proof": "tree hashes equal"}})["acceptance"]
  assert not claimed["evidence"]["eligible"] and claimed["overall"] != om.PASS
  own = om.compute(_lead_rows(), run=_good_run())
  assert not own["run"]["evaluation"]["reevaluated"] and own["run"]["evaluation"]["evaluator_hash"] == om.evaluator_hash()
  # the report derives the identities from the records and flags a replay identity that is not its checkout's
  now = om.evaluation_identity()
  text = orp.render({("r", "build4"): own, ("r", "closed-build4"): m}, main_ref="m", head="h", now=now)
  assert "r/closed-build4" in text and "replayed on other replay code" in text and "re-evaluated" in text
  assert f"replay tree `{str(now['tree_hash'])[:12]}`" in text and "Structural lead invariant" in text
  clean = orp.render({("r", "build4"): own}, main_ref="m", head="h", now=now)
  assert "match this report's checkout" in clean and "WARNING" not in clean
  stale_eval = {**own, "run": {**own["run"], "evaluation": {**own["run"]["evaluation"], "evaluator_hash": "old"}}}
  assert "another evaluator" in orp.render({("r", "build4"): stale_eval}, now=now)
  line = orp.lead_delta_line({"segment": 1, "seg_s": 2., "result": "gap worse", "gap_m": -10.1, "ttc_s": 13.1, "onset_s": 0.,
                              "baseline": {"min_gap_m": 53.8, "min_headway_s": 1.5, "closure_mps": 2.7, "min_ttc_s": 19.9, "brake_onset_s": 0.,
                                           "min_a_target": -0.54, "scene": "diverged", "max_position_divergence_m": 46., "max_speed_divergence_mph": 7.6},
                              "candidate": {"min_gap_m": 43.7, "min_headway_s": 1.3, "closure_mps": 1.3, "min_ttc_s": 33., "brake_onset_s": 0.,
                                            "min_a_target": -0.5, "scene": "valid", "position_divergence_at_onset_m": 0.4,
                                            "speed_divergence_at_onset_mph": 0.1, "max_position_divergence_m": 6.8, "max_speed_divergence_mph": 1.8},
                              "history": {"max_position_m": 46.4, "max_speed_mph": 7.7},
                              "candidate_full_window_diagnostic": {"min_gap_m": 43.7, "min_headway_s": 1.54, "closure_mps": 0.31, "min_ttc_s": 33.01,
                                                                   "brake_onset_s": 0., "min_a_target": -0.49, "lead_frames": 115, "frames": 418}})
  assert "DIAGNOSTIC over the whole window, not judged: min gap 43.7 m" in line and "115 closing of 418 frames" in line
  two = orp.lead_delta_line({"segment": 1, "seg_s": 2., "result": "gap worse (lead)", "gap_m": -25., "ttc_s": None, "onset_s": 0.,
                             "participants": [{"label": "lead", "baseline": {"min_gap_m": 55.}, "candidate": {"min_gap_m": 5.}, "gap_worse": True},
                                              {"label": "lead2", "baseline": {"min_gap_m": 30.}, "candidate": {"min_gap_m": 30.}}]})
  assert "leads of the encounter: lead [gap 55.0 -> 5.00 m" in two and "lead2 [gap 30.0 -> 30.0 m" in two
  # the ledger account lines: the frame classes, what is not accounted for, every track with a regression or thin evidence, unmatched
  account = {"frames": {"baseline_frames": 800, "frames": 800, "judged": 760, "idle": 20, "engagement_differs": 0, "no_ego_speed": 20,
                        "scene_invalid": 0, "confounded": 0, "missing": 0, "extra": 0},
             "tracks": [{"label": "id 7", "baseline": {"min_gap_m": 30., "min_ttc_s": 6.7}, "candidate": {"min_gap_m": 5., "min_ttc_s": 0.2},
                         "compared": 190, "unpaired": 3, "unpaired_min_gap_m": 5., "gap_worse": True, "ttc_worse": True,
                         "evidence": {"adequate": False, "observed_frames": 22, "interval_frames": 190, "longest_gap_s": 0.4, "tail_observed": 3,
                                      "tail_expected": 21}},
                        {"label": "id 9", "baseline": {"min_gap_m": 100., "min_ttc_s": None}, "candidate": {"min_gap_m": 100., "min_ttc_s": None},
                         "compared": 100, "unpaired": 0, "unpaired_min_gap_m": None, "gap_worse": False, "ttc_worse": False,
                         "evidence": {"adequate": True, "observed_frames": 100, "interval_frames": 100, "longest_gap_s": 0., "tail_observed": None,
                                      "tail_expected": None}}],
             "unmatched": {"observations": 4, "frames": 4, "anonymous": 4, "closing_frames": 4, "unevaluable": 0, "min_gap_m": 50., "min_ttc_s": 11.2},
             "unaccounted": {"observations on frames without a finite ego speed": 40, "observations without baseline correspondence": 4},
             "unaccounted_total": 44, "reference": {"min_gap_m": 30., "min_ttc_s": 6.7}, "baseline_observations": 290, "compared": 290,
             "gap_worse": ["id 7"], "ttc_worse": ["id 7"], "inadequate": ["id 7"], "complete": False}
  lines = om.account_lines(account)
  assert lines[0] == ("ledger: 760 judged frames of 800 baseline frames (20 idle, 20 no ego speed); 2 baseline track(s), 290 baseline observations "
                      + "on judged frames, 290 compared; 44 not accounted for")
  assert lines[1] == "not accounted for: 40 observations on frames without a finite ego speed"
  assert lines[3] == ("id 7: gap 30.0 -> 5.0 m, TTC 6.7 -> 0.2 s on 190 compared frames, 3 unpaired (min gap 5.0 m), gap worse, TTC worse, baseline "
                      + "evidence inadequate (observed on 22 of 190 judged frames, longest unobserved run 0.4 s, tail 3 of 21)")
  assert lines[4] == ("4 observations on 4 judged frames without baseline correspondence (4 without identity, 4 closing, 0 without geometry): "
                      + "min gap 50.0 m, min TTC 11.2 s against the baseline's 30.0 m / 6.7 s over the run")
  assert len(lines) == 5 and om.account_lines(account, regressions_only=True) == [lines[3]] and om.account_lines(None) == []
  assert "divergence at onset 0.40 m / 0.10 mph, maximum over the window 6.80 m / 1.80 mph" in line and "headway 1.50 s" in line
  assert "baseline scene diverged, its maximum 46.0 m" in line and "plants apart by up to 46.4 m" in line
  assert "over the window frames before the scene bound" in line and "over the judged span" not in line


def test_report_tracking_stretches_come_from_the_frames():
  from tools.rivpilot.replay import oracle_report as orp
  rows = om.synthetic_rows(seconds=60., contract_mph=60., speed_mph=[(0., 60.), (30., 57.5)], reason="stopAhead", winner="model")
  st = orp.tracking_stretches(rows)
  assert len(st) == 1 and st[0]["seconds"] == pytest.approx(30., abs=0.2) and st[0]["mean_error_mph"] == pytest.approx(2.5, abs=0.1)
  assert st[0]["arbiter"] == "stopAhead" and st[0]["winner"] == "model"
  table = orp.stretches_table({("r", "closed-x"): rows})
  assert "| r | closed-x | 0 |" in table and "+2.5" in table
  assert orp.stretches_table({("r", "closed-x"): om.synthetic_rows(seconds=40., contract_mph=60., speed_mph=[(0., 60.)])}).startswith("no off-band")


def test_metrics_on_rows_alone():
  """The metric definitions on hand-made rows: deficit threshold and duration, tracking band, reproduction."""
  rows = om.synthetic_rows(seconds=60., contract_mph=60., speed_mph=[(0., 60.), (20., 55.), (30., 60.)])
  m = om.compute(rows)
  assert m["deficits"] and m["deficits"][0]["duration_s"] == pytest.approx(10., abs=0.2)
  assert m["deficits"][0]["explained"] is False
  rows = om.synthetic_rows(seconds=60., contract_mph=60., speed_mph=[(0., 60.), (20., 57.5), (24., 60.)])
  assert not om.compute(rows)["deficits"]  # under 5 s
  rows = om.synthetic_rows(seconds=60., contract_mph=60., speed_mph=[(0., 60.5)])
  t = om.compute(rows)["tracking"]
  assert t["within_band_fraction"] == 1.0 and t["mean_mph"] == pytest.approx(-0.5, abs=0.01)  # error is contract - speed


def test_long_control_command_can_differ_from_the_published_a_target():
  """Documents what the structural lead invariant does not cover: downstream of the published aTarget, LongControl's
  stopping state ramps from its previous command (not from aTarget), and its PID adds an integral correction."""
  from opendbc.car import structs
  from opendbc.car.rivian.interface import CarInterface
  from opendbc.car.rivian.values import CAR
  from openpilot.common.realtime import DT_CTRL
  from openpilot.selfdrive.controls.lib.longcontrol import LongControl, LongCtrlState
  cp = CarInterface.get_non_essential_params(CAR.RIVIAN_R1)
  long = LongControl(cp, structs.CarParamsSP())
  cs = structs.CarState()
  cs.vEgo, cs.aEgo = 5., 0.
  limits = [-3.5, 2.0]
  # pid state: the command follows aTarget as feedforward plus the integral of the tracking error
  cmd = [long.update(True, cs, 0.5, False, limits) for _ in range(50)]
  assert long.long_control_state == LongCtrlState.pid and cmd[0] == pytest.approx(0.5, abs=0.01)  # feedforward + one step of integral
  assert cmd[-1] > cmd[0] and cmd[-1] > 0.5  # the integral (aEgo stays 0) raised the command above aTarget
  # stopping state: the command starts from the previous command and ramps down at 1 m/s^2 per second, whatever aTarget is
  previous = cmd[-1]
  stop_cmd = long.update(True, cs, -1.5, True, limits)
  assert long.long_control_state == LongCtrlState.stopping
  assert stop_cmd == pytest.approx(min(previous, 0.) - 1.0 * DT_CTRL, abs=1e-9) and stop_cmd != pytest.approx(-1.5)
  for _ in range(500):
    stop_cmd = long.update(True, cs, -1.5, True, limits)
  assert stop_cmd == pytest.approx(cp.stopAccel, abs=0.02)  # settles on the car's stopAccel, not on aTarget
  assert cp.stopAccel == pytest.approx(-0.2)



def _closed(rows: list[dict]) -> list[dict]:
  """The same rows as a closed-loop run whose plant sits exactly on the recording (no divergence, scene valid throughout)."""
  for r in rows:
    r["x_sim"] = r["x_rec"] = 1000. + 26.8 * float(r["t"])
  return rows


def _tracked_full_rows(shape) -> list[dict]:
  """_full_rows with the lead carrying radar identity 7."""
  rows = shape(_full_rows())
  for r in rows:
    if r["lead"] == "True":
      r["lead_id"] = 7
  return rows


_MODES = (("open", lambda rows: rows, lambda: _good_run()), ("closed", _closed, lambda: {**_good_run(), "mode": "closed", "counterfactual": {}}))


def _tracks(lead: dict) -> dict[str, dict]:
  return {t["label"]: t for t in lead["account"]["tracks"]}


def test_candidate_hazards_during_baseline_dropouts_are_never_discarded():
  """Round 8: the baseline loses radar track 7 for 0.4 s; this run sees track 7 as a stationary obstacle at 5 m on exactly those
  frames. The observation is measured through the track (FAIL on the regression it establishes) and never filtered away because
  the baseline has no frame to pair it with; the same observation at an unremarkable range cannot be compared there and is
  inconclusive, in open and in closed loop."""
  for mode, shape in (("open", lambda rows: rows), ("closed", _closed)):
    run = {"route": "rows", "mode": mode, "segments": [0]}
    base_rows = shape(_two_lead_rows())
    for r in base_rows:
      if 7. <= float(r["t"]) < 7.4:
        r["lead"] = "False"
    base = om.compute(base_rows, run=run)
    assert base["lead"]["episodes"] == 1 and len(base["lead"]["ledger"]["frames"]) == 400
    hazard = shape(_two_lead_rows())
    for r in hazard:
      if 7. <= float(r["t"]) < 7.4:
        r["lead_d"], r["lead_v"] = 5., 0.
    seen = om.compute(hazard, baseline=base, run=run)["lead"]
    assert seen["status"] == om.FAIL and seen["gap_worse"] == 1, (mode, seen["status_reason"])
    track = _tracks(seen)["id 7"]
    assert track["gap_worse"] and track["candidate"]["min_gap_m"] == pytest.approx(5.) and track["unpaired"] == 8 and track["compared"] == 192
    assert track["unpaired_min_gap_m"] == pytest.approx(5.) and "gap worse (id 7)" in seen["deltas"][0]["result"]
    assert seen["account"]["unmatched"]["observations"] == 0  # attributed to track 7, judged through it
    assert seen["account"]["unaccounted"]["observations of a baseline object on frames the baseline has no evidence for"] == 8
    # the same frames observed at the undisturbed range: nothing to compare them with, and the baseline's own gap is over the tolerated run
    plain = om.compute(shape(_two_lead_rows()), baseline=base, run=run)["lead"]
    assert plain["status"] == om.INCONCLUSIVE and plain["matched"] == 0 and plain["gap_worse"] == 0
    assert "8 observations of a baseline object on frames the baseline has no evidence for" in plain["status_reason"]
    assert "inadequate for acceptance" in plain["status_reason"] and _tracks(plain)["id 7"]["evidence"]["longest_gap_s"] == pytest.approx(0.4)


def test_sparse_baseline_evidence_is_a_same_input_diagnostic_never_acceptance():
  """Round 8: a baseline that observed its track on one frame in nine, or that lacks the closest-approach tail, is not acceptance
  evidence however exactly this run matches it on the shared frames, and the aggregate never passes on it."""
  run = {"route": "rows", "mode": "open", "segments": [0]}
  sparse = _two_lead_rows()
  for r in sparse:
    t = float(r["t"])
    if 5. <= t < 15. and int(round((t - 5.) / 0.05)) % 9:
      r["lead"] = r["lead2"] = "False"
  base = om.compute(sparse, run=run)
  same = om.compute(sparse, baseline=base, run=run)["lead"]
  assert same["status"] == om.INCONCLUSIVE and same["matched"] == 0 and same["account"]["unaccounted_total"] == 0, same["status_reason"]
  e = _tracks(same)["id 7"]["evidence"]
  assert e["adequate"] is False and e["observed_frames"] == 23 and e["longest_gap_s"] == pytest.approx(0.4) and e["tail_observed"] == 3
  assert "inadequate for acceptance (id 7, id 9)" in same["status_reason"] and "same-input diagnostic only" in same["deltas"][0]["result"]
  # the closest-approach tail alone: every other frame of the last second unobserved keeps the runs short and the coverage high
  thin = _two_lead_rows()
  for r in thin:
    t = float(r["t"])
    if 14. <= t < 15. and int(round((t - 14.) / 0.05)) % 2:
      r["lead2"] = "False"
  thin_base = om.compute(thin, run=run)
  judged = om.compute(thin, baseline=thin_base, run=run)["lead"]
  e = _tracks(judged)["id 7"]["evidence"]
  assert e["longest_gap_s"] == pytest.approx(0.05) and e["observed_frames"] == 190 and e["tail_observed"] == 12 and e["adequate"] is False
  assert judged["status"] == om.INCONCLUSIVE and "the closest-approach tail on 12 of 21 frames" in judged["deltas"][0]["result"]
  # the aggregate: a complete closed-loop fixture whose lead was observed on one frame in nine never passes overall
  closed = {**_good_run(), "mode": "closed", "counterfactual": {}}
  rows = _full_rows()
  for r in rows:
    t = float(r["t"])
    if 5. <= t < 15. and int(round((t - 5.) / 0.05)) % 9:
      r["lead"] = "False"
  base_closed = om.compute(rows, run=closed)
  m = om.compute(rows, baseline=base_closed, run={**closed, "overrides": {"RivPilotCombinedSpeed": "1"}})
  assert m["lead"]["status"] == om.INCONCLUSIVE and m["acceptance"]["overall"] != om.PASS, m["acceptance"]
  assert all(t["evidence"]["adequate"] is False for t in m["lead"]["account"]["tracks"]) and m["lead"]["deltas"][0]["candidate"]["scene"] == "valid"


def test_unresolved_candidate_observations_block_and_hazards_fail():
  """Round 9: the baseline's radar track 7 drops for one frame (otherwise complete, tail observed). This run's observation on
  that frame that nothing of the baseline explains, an unidentified lead or a second reading of track 7, leaves the verdict
  INCONCLUSIVE; when it is a hazard it establishes a FAIL, in open and closed loop, and the aggregate fails on a complete
  fixture."""
  for mode, shape in (("open", lambda rows: rows), ("closed", _closed)):
    run = {"route": "rows", "mode": mode, "segments": [0]}
    def dropped(shape=shape):
      rows = shape(_two_lead_rows())
      for r in rows:
        if abs(float(r["t"]) - 7.) < 1e-6:
          r["lead"] = "False"
      return rows
    base = om.compute(dropped(), run=run)
    same = om.compute(dropped(), baseline=base, run=run)["lead"]
    assert same["status"] == om.PASS and _tracks(same)["id 7"]["evidence"]["adequate"] and _tracks(same)["id 7"]["compared"] == 199
    # an unidentified lead at 5 m, stationary, on the dropped frame: a hazard with no baseline correspondence
    anon = shape(_two_lead_rows())
    for r in anon:
      if abs(float(r["t"]) - 7.) < 1e-6:
        r["lead_id"], r["lead_d"], r["lead_v"] = -1, 5., 0.
    seen = om.compute(anon, baseline=base, run=run)["lead"]
    assert seen["status"] == om.FAIL and seen["gap_worse"] == 1, (mode, seen["status_reason"])
    assert "gap worse (observation without baseline correspondence)" in seen["deltas"][0]["result"]
    u = seen["account"]["unmatched"]
    assert (u["frames"], u["observations"], u["closing_frames"], u["anonymous"], u["unevaluable"], u["min_gap_m"]) == (1, 1, 1, 1, 0, 5.)
    assert u["t_min_gap"] == pytest.approx(7.) and u["min_ttc_s"] == pytest.approx(0.19, abs=0.01)
    # the same unidentified lead at the undisturbed range: nothing to compare, identity not settled, INCONCLUSIVE
    plain = shape(_two_lead_rows())
    for r in plain:
      if abs(float(r["t"]) - 7.) < 1e-6:
        r["lead_id"] = -1
    unresolved = om.compute(plain, baseline=base, run=run)["lead"]
    assert unresolved["status"] == om.INCONCLUSIVE and unresolved["matched"] == 0 and unresolved["gap_worse"] == 0
    assert "1 observations without baseline correspondence" in unresolved["status_reason"]
    assert unresolved["account"]["unmatched"]["observations"] == 1 and unresolved["account"]["unmatched"]["anonymous"] == 1
    # track 7 in both slots on the dropped frame: a second reading of the track where the baseline has none: unpaired, INCONCLUSIVE;
    # a 5 m reading is a hazard: FAIL through the track
    for other_gap, expected in ((72., om.INCONCLUSIVE), (5., om.FAIL)):
      dup = shape(_two_lead_rows())
      for r in dup:
        if abs(float(r["t"]) - 7.) < 1e-6:
          r["lead2"], r["lead2_d"], r["lead2_v"], r["lead2_id"] = "True", other_gap, (float(r["lead_v"]) if other_gap > 10. else 0.), 7
      twice = om.compute(dup, baseline=base, run=run)["lead"]
      assert twice["status"] == expected, (mode, other_gap, twice["status_reason"])
      assert _tracks(twice)["id 7"]["unpaired"] == 1 and twice["account"]["unmatched"]["observations"] == 0
      if expected == om.FAIL:
        assert "gap worse (id 7)" in twice["deltas"][0]["result"] and _tracks(twice)["id 7"]["unpaired_min_gap_m"] == 5.
  # the aggregate on a complete closed-loop fixture: the hazard on the dropped frame fails overall
  closed = {**_good_run(), "mode": "closed", "counterfactual": {}}
  rows = _full_rows()
  for r in rows:
    if abs(float(r["t"]) - 7.) < 1e-6:
      r["lead"] = "False"
  base_closed = om.compute(rows, run=closed)
  hazard = _full_rows()
  for r in hazard:
    if abs(float(r["t"]) - 7.) < 1e-6:
      r["lead_d"], r["lead_v"] = 5., 0.
  m = om.compute(hazard, baseline=base_closed, run={**closed, "overrides": {"RivPilotCombinedSpeed": "1"}})
  assert m["lead"]["status"] == om.FAIL and m["acceptance"]["overall"] == om.FAIL, m["acceptance"]
  assert _tracks(m["lead"])["lead"]["unpaired_min_gap_m"] == 5.
  # and the identical fixture passes
  assert om.compute(_full_rows_dropped(), baseline=base_closed, run={**closed, "overrides": {"RivPilotCombinedSpeed": "1"}})["acceptance"]["overall"] == om.PASS
  # the evaluation record states the working-tree state the evaluator ran from
  rec = om.evaluation_record(None)
  assert "checkout_clean" in rec and isinstance(rec["dirty"], list)


def _full_rows_dropped() -> list[dict]:
  rows = _full_rows()
  for r in rows:
    if abs(float(r["t"]) - 7.) < 1e-6:
      r["lead"] = "False"
  return rows


def test_a_short_identity_less_object_is_accounted_for_over_its_own_frames():
  """Round 12 (replacing round 9's duplicate-of-a-covered-track exemption): a model-only lead that stands three frames in the second
  slot is an object of its own, accounted for on every frame it stands in both runs; geometry proximity never merges it with a
  radar track (nor two radar identities with each other). A hazard on it fails, its disappearance from this run is not
  accounted for, and it is complete evidence over its own frames."""
  def rows(offset: float = 0.2, blip_gap: float | None = None) -> list[dict]:
    rows = om.synthetic_rows(seconds=20., contract_mph=60., speed_mph=[(0., 60.)])
    for r in rows:
      t = float(r["t"])
      if 5. <= t < 15.:
        r["lead"], r["lead_d"], r["lead_v"], r["lead_id"] = "True", 80. - 5. * (t - 5.), 50. / om.MPH, 7
      if 12. <= t < 12.15:
        r["lead2"], r["lead2_d"], r["lead2_v"], r["lead2_id"] = "True", (blip_gap if blip_gap is not None else 80. - 5. * (t - 5.) + offset), 50. / om.MPH, -1
      if t >= 6.:
        r["a_target"] = -0.8
    return rows
  for mode, shape in (("open", lambda rows: rows), ("closed", _closed)):
    run = {"route": "rows", "mode": mode, "segments": [0]}
    for offset in (0.2, 8.):
      base = om.compute(shape(rows(offset=offset)), run=run)
      same = om.compute(shape(rows(offset=offset)), baseline=base, run=run)["lead"]
      tracks = _tracks(same)
      assert same["status"] == om.PASS and set(tracks) == {"id 7", "lead2"}, (mode, offset, same["status_reason"])
      assert tracks["lead2"]["compared"] == 3 and tracks["lead2"]["evidence"] == {"adequate": True, "observed_frames": 3, "interval_frames": 3,
                                                                                  "longest_gap_s": 0., "tail_observed": 3, "tail_expected": 3}
    base = om.compute(shape(rows()), run=run)
    hazard = om.compute(shape(rows(blip_gap=5.)), baseline=base, run=run)["lead"]
    assert hazard["status"] == om.FAIL and "gap worse (lead2)" in hazard["deltas"][0]["result"] and _tracks(hazard)["lead2"]["gap_worse"]
    gone = shape(rows())
    for r in gone:
      if 12. <= float(r["t"]) < 12.15:
        r["lead"] = "False"
    missing = om.compute(gone, baseline=base, run=run)["lead"]
    assert missing["status"] == om.INCONCLUSIVE and _tracks(missing)["id 7"]["missing"] == 3 and missing["account"]["unaccounted_total"] == 3
    # the same geometry under another radar identity is another object: the baseline's track is missing, this run's is unmatched
    renamed = shape(rows())
    for r in renamed:
      if r["lead"] == "True":
        r["lead_id"] = 8
    other = om.compute(renamed, baseline=base, run=run)["lead"]
    assert other["status"] == om.INCONCLUSIVE and _tracks(other)["id 7"]["ambiguous"] == 200 and other["account"]["unmatched"]["observations"] == 200
    assert other["gap_worse"] == 0 and other["ttc_worse"] == 0 and other["account"]["unmatched"]["anonymous"] == 0


def test_a_flagged_lead_without_geometry_is_never_silently_skipped():
  """Round 10: this run flags a second lead (track 9) with no finite range, or no finite speed, for a second while the baseline's
  track 7 is fully covered and unchanged. The observation may be anything: neither lead safety nor the aggregate passes, in
  open and closed loop. The same hole closed where a track's own sighting lacks geometry."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    base = om.compute(_tracked_full_rows(shape), run=run)
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    same = om.compute(_tracked_full_rows(shape), baseline=base, run=judged)
    assert same["lead"]["status"] == om.PASS and (mode == "open" or same["acceptance"]["overall"] == om.PASS), same["acceptance"]
    assert [t["label"] for t in same["lead"]["account"]["tracks"]] == ["id 7"] and _tracks(same["lead"])["id 7"]["evidence"]["adequate"]
    for missing in ("lead2_d", "lead2_v"):
      rows = _tracked_full_rows(shape)
      for r in rows:
        if 7. <= float(r["t"]) < 8.:
          r["lead2"], r["lead2_id"], r["lead2_d"], r["lead2_v"] = "True", 9, 40., 0.
          r[missing] = float("nan")
      m = om.compute(rows, baseline=base, run=judged)
      assert m["lead"]["status"] == om.INCONCLUSIVE and m["acceptance"]["overall"] != om.PASS, (mode, missing, m["lead"]["status_reason"])
      u = m["lead"]["account"]["unmatched"]
      assert u["unevaluable"] == 20 and u["observations"] == 20 and u["min_gap_m"] is None, u
      assert "20 observations without finite geometry" in m["lead"]["status_reason"]
      # the regression check is not disarmed by it: track 7 at 5 m on those frames still fails
      for r in rows:
        if 7. <= float(r["t"]) < 8.:
          r["lead_d"], r["lead_v"] = 5., 0.
      assert om.compute(rows, baseline=base, run=judged)["lead"]["status"] == om.FAIL
    # the track's own sighting without geometry: on a frame the baseline observed it (unevaluable) or did not (unpaired), never skipped
    for paired in (True, False):
      base_rows = _tracked_full_rows(shape)
      if not paired:
        for r in base_rows:
          if abs(float(r["t"]) - 7.) < 1e-6:
            r["lead"] = "False"
      b = om.compute(base_rows, run=run)
      rows = _tracked_full_rows(shape)
      for r in rows:
        if abs(float(r["t"]) - 7.) < 1e-6:
          r["lead_d"] = float("nan")
      m = om.compute(rows, baseline=b, run=judged)
      track = _tracks(m["lead"])["id 7"]
      assert m["lead"]["status"] == om.INCONCLUSIVE and m["acceptance"]["overall"] != om.PASS, (mode, paired, m["lead"]["status_reason"])
      assert (track["unevaluable"], track["unpaired"]) == (1, 0)  # without geometry it is unevaluable, never a measured (unpaired) reading


def test_unmatched_observations_are_judged_at_any_range_and_relative_speed():
  """Round 11: an observation of this run that no baseline object accounts for is measured at ANY range and whether it closes or
  not, against the baseline's worst figures over the run: a stationary lead at 101 m (TTC 3.77 s at 60 mph against the
  baseline's 6.7 s) fails exactly as one at 99 m; a lead held at 5 m without closing fails on the gap; one that is no hazard
  is not accounted for; the aggregate never passes on any of them."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    base = om.compute(_tracked_full_rows(shape), run=run)
    assert base["lead"]["per_episode"][0]["min_ttc_s"] == pytest.approx(6.7, abs=0.1)
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    def second(gap: float, lead_v: float, shape=shape) -> list[dict]:
      rows = _tracked_full_rows(shape)
      for r in rows:
        if 7. <= float(r["t"]) < 8.:
          r["lead2"], r["lead2_id"], r["lead2_d"], r["lead2_v"] = "True", 9, gap, lead_v
      return rows
    for gap in (101., 99.):
      m = om.compute(second(gap, 0.), baseline=base, run=judged)
      assert m["lead"]["status"] == om.FAIL and m["acceptance"]["overall"] == om.FAIL, (mode, gap, m["lead"]["status_reason"])
      assert "ttc worse (observation without baseline correspondence)" in m["lead"]["deltas"][0]["result"]
      u = m["lead"]["account"]["unmatched"]
      assert u["observations"] == 20 and u["closing_frames"] == 20 and u["min_gap_m"] == gap and u["min_ttc_s"] == pytest.approx(gap / (60. / om.MPH), abs=0.01)
      assert m["lead"]["account"]["reference"]["min_ttc_s"] == pytest.approx(6.77, abs=0.05)
    # the same lead closing slowly (TTC 45 s, no hazard): no correspondence, not accounted for, never a pass
    slow = om.compute(second(101., 55. / om.MPH), baseline=base, run=judged)
    assert slow["lead"]["status"] == om.INCONCLUSIVE and slow["acceptance"]["overall"] != om.PASS, (mode, slow["lead"]["status_reason"])
    assert "20 observations without baseline correspondence" in slow["lead"]["status_reason"]
    # a lead held at 5 m at ego speed: not closing, no TTC, a hazard on the gap
    held = om.compute(second(5., 60. / om.MPH), baseline=base, run=judged)
    assert held["lead"]["status"] == om.FAIL and held["acceptance"]["overall"] == om.FAIL, (mode, held["lead"]["status_reason"])
    assert "gap worse (observation without baseline correspondence)" in held["lead"]["deltas"][0]["result"]
    assert held["lead"]["account"]["unmatched"]["closing_frames"] == 0 and held["lead"]["account"]["unmatched"]["min_ttc_s"] is None
    # the same at 40 m: no hazard, not accounted for
    far_held = om.compute(second(40., 60. / om.MPH), baseline=base, run=judged)
    assert far_held["lead"]["status"] == om.INCONCLUSIVE and far_held["acceptance"]["overall"] != om.PASS
    # eligibility never suppresses a verdict: the same hazard in a run whose evidence is diagnostic still fails, lead and overall
    diag = om.compute(second(101., 0.), baseline=base, run={**judged, "solver": "recorded", "solver_is_approximation": True})
    assert diag["lead"]["status"] == om.FAIL and diag["acceptance"]["overall"] == om.FAIL and not diag["acceptance"]["evidence"]["eligible"]


def test_every_lead_in_the_window_is_a_participant_closing_or_not_at_any_range():
  """Round 11: a lead the baseline saw without closing on it, or beyond 100 m, is a track like any other: an identical run is
  accounted for through it, a hazard on it fails through its own gap or TTC check (a baseline that never closed on it has no
  TTC to spare), and its disappearance is not accounted for."""
  def rows(shape, far_gap=None, far_v=None, filler_gap=100., filler_v=None) -> list[dict]:
    rows = shape(_two_lead_rows())  # track 7 closing 80 -> 30 m, track 9 held at 100 m at ego speed from 10 to 15 s
    for r in rows:
      t = float(r["t"])
      if 10. <= t < 15. and (filler_gap != 100. or filler_v is not None):
        r["lead_d"], r["lead_v"] = filler_gap, (filler_v if filler_v is not None else r["lead_v"])
      if 5. <= t < 10. and far_gap is not None:  # a far lead, track 11, in the second slot while track 7 is in the first
        r["lead2"], r["lead2_id"], r["lead2_d"], r["lead2_v"] = "True", 11, far_gap - 0.9 * (t - 5.), (far_v if far_v is not None else 58. / om.MPH)
    return rows
  for mode, shape, _make in _MODES:
    run = {"route": "rows", "mode": mode, "segments": [0]}
    base = om.compute(rows(shape, far_gap=150.), run=run)
    same = om.compute(rows(shape, far_gap=150.), baseline=base, run=run)["lead"]
    tracks = _tracks(same)
    assert set(tracks) == {"id 7", "id 9", "id 11"} and same["status"] == om.PASS and same["account"]["complete"], same["status_reason"]
    assert tracks["id 9"]["baseline"]["closing_frames"] == 0 and tracks["id 9"]["baseline"]["min_ttc_s"] is None
    assert tracks["id 9"]["baseline"]["min_gap_m"] == 100.
    assert tracks["id 11"]["baseline"]["min_gap_m"] == pytest.approx(145.5, abs=0.1) and tracks["id 11"]["baseline"]["closing_frames"] == 100
    assert all(tracks[k]["evidence"]["adequate"] for k in tracks) and tracks["id 9"]["evidence"]["tail_observed"] is None
    # the held lead at 5 m (still not closing): a hazard through its own gap check
    held = om.compute(rows(shape, far_gap=150., filler_gap=5.), baseline=base, run=run)["lead"]
    assert held["status"] == om.FAIL and "gap worse (id 9)" in held["deltas"][0]["result"], held["status_reason"]
    # the far lead stationary at 101 m: a hazard through its own TTC check (3.77 s against its 160 s)
    far = om.compute(rows(shape, far_gap=101., far_v=0.), baseline=base, run=run)["lead"]
    assert far["status"] == om.FAIL and "ttc worse (id 11)" in far["deltas"][0]["result"], far["status_reason"]
    # the far lead gone: its sightings are not accounted for
    gone = om.compute(rows(shape), baseline=base, run=run)["lead"]
    assert gone["status"] == om.INCONCLUSIVE and _tracks(gone)["id 11"]["missing"] == 100 and gone["account"]["unaccounted_total"] == 100
    # this run closes on the held lead with a TTC above the relevance bound (11 s) at the same gap: compared, no regression
    closes = om.compute(rows(shape, far_gap=150., filler_gap=100., filler_v=40. / om.MPH), baseline=base, run=run)["lead"]
    assert closes["status"] == om.PASS and _tracks(closes)["id 9"]["candidate"]["min_ttc_s"] == pytest.approx(11.19, abs=0.05)
    assert _tracks(closes)["id 9"]["ttc_s"] is None and not _tracks(closes)["id 9"]["ttc_worse"]
    # ... and when that closing is relevant (stationary at 100 m, TTC 3.73 s) it is worse than a baseline that never closed on it
    hazard = om.compute(rows(shape, far_gap=150., filler_gap=100., filler_v=0.), baseline=base, run=run)["lead"]
    assert hazard["status"] == om.FAIL and "ttc worse (id 9)" in hazard["deltas"][0]["result"], hazard["status_reason"]


def test_an_encounter_of_this_run_outside_every_baseline_window_is_not_comparable():
  """Round 11: this run closing on a lead where the baseline had no encounter at all is unmatched in the ledger: measured against
  the baseline's worst figures over the run (no hazard here), otherwise not accounted for, INCONCLUSIVE (a crossing in it
  fails), and the aggregate never passes on it, in both modes."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    base = om.compute(_tracked_full_rows(shape), run=run)
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    assert om.compute(_tracked_full_rows(shape), baseline=base, run=judged)["lead"]["status"] == om.PASS
    extra = _tracked_full_rows(shape)
    for r in extra:
      t = float(r["t"])
      if 22. <= t < 26.:
        r["lead"], r["lead_id"], r["lead_d"], r["lead_v"] = "True", 12, 60. - 5. * (t - 22.), 50. / om.MPH
    m = om.compute(extra, baseline=base, run=judged)
    assert m["lead"]["new_episodes"] == 1 and m["lead"]["status"] == om.INCONCLUSIVE, (mode, m["lead"]["status_reason"])
    assert m["acceptance"]["overall"] != om.PASS and m["lead"]["account"]["unmatched"]["observations"] == 80
    assert "80 observations without baseline correspondence" in m["lead"]["status_reason"]
    for r in extra:
      if abs(float(r["t"]) - 24.) < 1e-6:
        r["lead_crossed"], r["lead_crossings"] = "True", 1
    crossed = om.compute(extra, baseline=base, run=judged)
    assert crossed["lead"]["status"] == om.FAIL and crossed["acceptance"]["overall"] == om.FAIL


def test_ledger_accounts_for_observations_outside_every_baseline_window():
  """Round 12, counterexample 1: observations of this run on frames outside every baseline encounter window (track 9 at 22-24 s
  without range, stationary at 101 m, or held at 5 m at ego speed; track 7 or 9 stationary at 5 m from 15 to 18 s, past the
  baseline's last sighting at 14.95 s; a 0.5 s isolated closing observation) never pass: a hazard fails against the baseline's
  worst figures over the run, anything else is not accounted for, in both modes, lead and aggregate."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    base = om.compute(_tracked_full_rows(shape), run=run)
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    def with_lead(t0: float, t1: float, sid: int, gap, lead_v, shape=shape) -> list[dict]:
      rows = _tracked_full_rows(shape)
      for r in rows:
        if t0 <= float(r["t"]) < t1:
          r["lead"], r["lead_id"], r["lead_d"], r["lead_v"] = "True", sid, gap, lead_v
      return rows
    cases = {"no range": (with_lead(22., 24., 9, float("nan"), 0.), om.INCONCLUSIVE, "40 observations without finite geometry"),
             "stationary at 101 m": (with_lead(22., 24., 9, 101., 0.), om.FAIL, "TTC worse (observation without baseline correspondence)"),
             "held at 5 m": (with_lead(22., 24., 9, 5., 60. / om.MPH), om.FAIL, "gap worse (observation without baseline correspondence)"),
             "track 9 at 5 m past the end": (with_lead(15., 18., 9, 5., 0.), om.FAIL, "gap worse (observation without baseline correspondence)"),
             "track 7 at 5 m past the end": (with_lead(15., 18., 7, 5., 0.), om.FAIL, "gap worse (id 7, observation without baseline correspondence)"),
             "isolated closing 0.5 s": (with_lead(22., 22.5, 9, 50., 50. / om.MPH), om.INCONCLUSIVE, "10 observations without baseline correspondence")}
    for name, (rows, expected, text) in cases.items():
      m = om.compute(rows, baseline=base, run=judged)
      assert m["lead"]["status"] == expected and m["acceptance"]["overall"] != om.PASS, (mode, name, m["lead"]["status_reason"])
      assert text in m["lead"]["status_reason"], (mode, name, m["lead"]["status_reason"])
      if expected == om.FAIL:
        assert m["acceptance"]["overall"] == om.FAIL
    # the extension of track 7: its first 0.5 s belong to the track (unpaired, measured through it), the rest is unmatched
    track = _tracks(om.compute(cases["track 7 at 5 m past the end"][0], baseline=base, run=judged)["lead"])["id 7"]
    assert track["unpaired"] == 10 and track["gap_worse"] and track["unpaired_min_gap_m"] == 5.


def test_baseline_observations_without_geometry_never_vanish():
  """Round 12, counterexample 2: the baseline flags a second lead with no finite range (track 9, or model-only) for a second, and
  this run leaves that slot unflagged, or flags it only where the baseline's reading became finite: the baseline's observation
  without geometry and the object this run does not observe are not accounted for; never a pass, in both modes."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    for sid in (9, -1):
      for valid_after in (None, 8.):
        base_rows = _tracked_full_rows(shape)
        for r in base_rows:
          t = float(r["t"])
          if 7. <= t < 8.:
            r["lead2"], r["lead2_id"], r["lead2_d"], r["lead2_v"] = "True", sid, float("nan"), 0.
          elif valid_after is not None and valid_after <= t < 10.:
            r["lead2"], r["lead2_id"], r["lead2_d"], r["lead2_v"] = "True", sid, 90., 60. / om.MPH
        base = om.compute(base_rows, run=run)
        assert len(base["lead"]["account"] or {}) == 0 and base["lead"]["status"] == om.INCONCLUSIVE
        m = om.compute(_tracked_full_rows(shape), baseline=base, run=judged)
        label = "id 9" if sid >= 0 else "lead2"
        track = _tracks(m["lead"])[label]
        assert m["lead"]["status"] == om.INCONCLUSIVE and m["acceptance"]["overall"] != om.PASS, (mode, sid, valid_after, m["lead"]["status_reason"])
        assert track["baseline_unevaluable"] == 20 and track["missing"] == 20 + (40 if valid_after else 0)
        assert "20 baseline observations without finite geometry" in m["lead"]["status_reason"]
        if valid_after:  # this run observing the object only where the baseline's reading was finite: the first second still counts
          partial = [dict(r) for r in base_rows]
          for r in partial:
            if 7. <= float(r["t"]) < 8.:
              r["lead2"] = "False"
          p = om.compute(partial, baseline=base, run=judged)["lead"]
          assert p["status"] == om.INCONCLUSIVE and _tracks(p)[label]["missing"] == 20 and _tracks(p)[label]["compared"] == 40
        # the baseline's own frames again: its observation without geometry is still not acceptance evidence
        same = om.compute([dict(r) for r in base_rows], baseline=base, run=judged)["lead"]
        assert same["status"] == om.INCONCLUSIVE and _tracks(same)[label]["baseline_unevaluable"] == 20


def test_duplicate_readings_take_the_worst_never_the_agreeing_one():
  """Round 12, counterexample 3: the baseline follows track 7 from 4 m closing at 0.31 m/s (minimum TTC 6.48 s). This run keeps that
  reading and adds a second one 0.1 m farther and 0.49 m/s slower (minimum TTC 2.64 s) in the second slot, as track 7, as track 9
  or without identity: the worst reading of an object counts, and a reading of another object is unmatched and measured
  against the baseline's worst figures. TTC worse, FAIL, lead and aggregate, in both modes."""
  def rows(shape, second_id=None) -> list[dict]:
    rows = _tracked_full_rows(shape)
    for r in rows:
      t = float(r["t"])
      if r["lead"] == "True":
        v = float(r["v_ego"])
        r["lead_d"], r["lead_v"] = 4. - 0.2 * (t - 5.), v - 0.31
        if second_id is not None:
          r["lead2"], r["lead2_id"], r["lead2_d"], r["lead2_v"] = "True", second_id, float(r["lead_d"]) + 0.1, v - 0.31 - 0.49
    return rows
  for mode, shape, make_run in _MODES:
    run = make_run()
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    base = om.compute(rows(shape), run=run)
    assert base["lead"]["per_episode"][0]["min_ttc_s"] == pytest.approx(6.48, abs=0.05)
    same = om.compute(rows(shape), baseline=base, run=judged)
    assert same["lead"]["status"] == om.PASS, same["lead"]["status_reason"]
    for second_id, label in ((7, "id 7"), (9, "observation without baseline correspondence"), (-1, "observation without baseline correspondence")):
      m = om.compute(rows(shape, second_id), baseline=base, run=judged)
      assert m["lead"]["status"] == om.FAIL and m["acceptance"]["overall"] == om.FAIL, (mode, second_id, m["lead"]["status_reason"])
      assert m["lead"]["account"]["ttc_worse"] == [label], (mode, second_id, m["lead"]["account"]["ttc_worse"])
      worst = _tracks(m["lead"])["id 7"]["candidate"]["min_ttc_s"] if second_id == 7 else m["lead"]["account"]["unmatched"]["min_ttc_s"]
      assert worst == pytest.approx(2.64, abs=0.05) and f"ttc worse ({label})" in m["lead"]["deltas"][0]["result"]
      assert m["lead"]["account"]["gap_worse"] == []  # 0.1 m farther: the gap is not worse, the TTC is


def test_missing_ego_speed_makes_the_frame_unevaluable():
  """Round 12, counterexample 4: a frame without a finite ego speed cannot be judged for lead safety (no TTC, no headway): the
  observations on it, this run's or the baseline's, are not accounted for; never a pass, in both modes."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    base = om.compute(_tracked_full_rows(shape), run=run)
    for side in ("candidate", "baseline"):
      rows = _tracked_full_rows(shape)
      for r in rows:
        if 7. <= float(r["t"]) < 8.:
          r["v_ego"] = float("nan")
      b = base if side == "candidate" else om.compute(rows, run=run)
      m = om.compute(rows if side == "candidate" else _tracked_full_rows(shape), baseline=b, run=judged)
      fr = m["lead"]["account"]["frames"]
      assert m["lead"]["status"] == om.INCONCLUSIVE and m["acceptance"]["overall"] != om.PASS, (mode, side, m["lead"]["status_reason"])
      assert fr["judged"] == fr["baseline_frames"] - 20 - fr["idle"] and fr["no_ego_speed"] + fr["scene_invalid"] == 20
      assert m["lead"]["account"]["unaccounted_total"] == 40 and m["lead"]["gap_worse"] == 0 and m["lead"]["ttc_worse"] == 0
    # a frame where the planner was in charge in one run only is not judged either; one where it was in charge in neither is idle
    for base_off, cand_off, expected in ((False, True, om.INCONCLUSIVE), (True, False, om.INCONCLUSIVE), (True, True, om.PASS)):
      def off(flag, shape=shape):
        rows = _tracked_full_rows(shape)
        if flag:
          for r in rows:
            if 7. <= float(r["t"]) < 8.:
              r["long_active"] = "False"
        return rows
      b = om.compute(off(base_off), run=run)
      m = om.compute(off(cand_off), baseline=b, run=judged)["lead"]
      fr = m["account"]["frames"]
      assert m["status"] == expected, (mode, base_off, cand_off, m["status_reason"])
      assert (fr["engagement_differs"], fr["idle"]) == ((0, 20) if base_off and cand_off else (20, 0))


def _lead_geometry(shape, gap, closure, v_ego=None):
  """_tracked_full_rows with the lead held at a constant gap and closure speed over the encounter (and the ego speed, when given)."""
  rows = _tracked_full_rows(shape)
  for r in rows:
    if r["lead"] == "True":
      if v_ego is not None:
        r["v_ego"] = v_ego
      r["lead_d"], r["lead_v"] = gap, float(r["v_ego"]) - closure
  return rows


def test_verdicts_compare_exact_values_never_rounded():
  """Round 13, hole 1: the gap and TTC verdicts compare the unrounded figures and differences. A gap 1.04 m worse (which rounds to
  -1.0) and a minimum TTC of 4.496 s against 5.0 s (a difference that rounds to -0.50) are regressions; 0.96 m and 4.504 s are not,
  and exactly the threshold is not. Both modes, lead and aggregate."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    base = om.compute(_lead_geometry(shape, 20., 4.), run=run)
    assert base["lead"]["per_episode"][0]["min_ttc_s"] == pytest.approx(5., abs=1e-9)
    for gap, expected in ((20. - 1.04, om.FAIL), (20. - 0.96, om.PASS), (19., om.PASS)):
      m = om.compute(_lead_geometry(shape, gap, 4.), baseline=base, run=judged)
      track = _tracks(m["lead"])["id 7"]
      assert m["lead"]["status"] == expected, (mode, gap, m["lead"]["status_reason"])
      assert (m["acceptance"]["overall"] == om.FAIL) == (expected == om.FAIL)
      assert track["gap_worse"] == (expected == om.FAIL) and track["gap_m"] == pytest.approx(gap - 20., abs=1e-9)
    for ttc, expected in ((4.496, om.FAIL), (4.504, om.PASS), (4.5, om.PASS)):
      m = om.compute(_lead_geometry(shape, 20., 20. / ttc), baseline=base, run=judged)
      track = _tracks(m["lead"])["id 7"]
      assert m["lead"]["status"] == expected, (mode, ttc, m["lead"]["status_reason"])
      assert (m["acceptance"]["overall"] == om.FAIL) == (expected == om.FAIL)
      assert track["ttc_worse"] == (expected == om.FAIL) and track["candidate"]["min_ttc_s"] == pytest.approx(ttc, abs=1e-9)
      assert (track["ttc_s"] < -om.TTC_WORSE_S) == (expected == om.FAIL) or abs(ttc - 4.5) < 1e-9


def test_invalid_readings_never_hide_finite_ones():
  """Round 13, hole 2: every finite reading is measured on its own and an invalid one is recorded apart. This run's track 7 at 5 m
  with a NaN duplicate of id 7 in the second slot on the same frames is a hazard (gap worse, FAIL) with the invalid readings
  unaccounted; a baseline 5 m reading with a NaN duplicate keeps the baseline's minimum at 5 m, so this run at 10 m is not worse
  (and at 3 m it is). Both modes."""
  def with_duplicate(shape, gap) -> list[dict]:
    rows = _tracked_full_rows(shape)
    for r in rows:
      if 7. <= float(r["t"]) < 8.:
        r["lead_d"], r["lead_v"] = gap, 0.
        r["lead2"], r["lead2_id"], r["lead2_d"], r["lead2_v"] = "True", 7, float("nan"), 0.
    return rows
  for mode, shape, make_run in _MODES:
    run = make_run()
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    base = om.compute(_tracked_full_rows(shape), run=run)
    m = om.compute(with_duplicate(shape, 5.), baseline=base, run=judged)
    track = _tracks(m["lead"])["id 7"]
    assert m["lead"]["status"] == om.FAIL and m["acceptance"]["overall"] == om.FAIL, (mode, m["lead"]["status_reason"])
    assert m["lead"]["account"]["gap_worse"] == ["id 7"]
    assert track["candidate"]["min_gap_m"] == 5. and track["unevaluable"] == 20 and track["paired"] == 200 and track["compared"] == 200
    assert m["lead"]["account"]["unaccounted"] == {"observations without finite geometry": 20}
    dup_base = om.compute(with_duplicate(shape, 5.), run=run)
    for gap, expected in ((10., om.INCONCLUSIVE), (3., om.FAIL)):
      rows = _tracked_full_rows(shape)
      for r in rows:
        if 7. <= float(r["t"]) < 8.:
          r["lead_d"], r["lead_v"] = gap, 0.
      m = om.compute(rows, baseline=dup_base, run=judged)
      track = _tracks(m["lead"])["id 7"]
      assert m["lead"]["status"] == expected and m["acceptance"]["overall"] != om.PASS, (mode, gap, m["lead"]["status_reason"])
      assert track["baseline"]["min_gap_m"] == 5. and track["candidate"]["min_gap_m"] == gap and track["baseline_unevaluable"] == 20
      assert track["gap_worse"] == (expected == om.FAIL) and m["lead"]["account"]["unaccounted"]["baseline observations without finite geometry"] == 20
      assert expected == om.FAIL or "20 baseline observations without finite geometry" in m["lead"]["status_reason"]


def test_frame_identity_is_exact_and_a_repeated_log_time_is_ambiguous():
  """Round 13, hole 3: a frame is its exact log time. An extra row at 6.9996 s (track 7 at 5 m, stationary) is a frame the baseline
  does not have, never merged into 7.0 s: its observation is unaccounted, the ledger keeps one frame per row, and the verdict is
  INCONCLUSIVE. A log time that repeats within either run is an ambiguous frame: nothing is overwritten, every observation on it
  is unaccounted, INCONCLUSIVE. Both modes."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    base = om.compute(_tracked_full_rows(shape), run=run)
    assert base["lead"]["ledger"]["format"] == om.LEDGER_FORMAT and len(base["lead"]["ledger"]["frames"]) == 800
    rows = _tracked_full_rows(shape)
    i = next(i for i, r in enumerate(rows) if abs(float(r["t"]) - 7.) < 1e-6)
    extra = {**rows[i], "t": "6.9996", "lead_d": 5., "lead_v": 0.}
    rows.insert(i, extra)
    assert len(om.lead_ledger(rows, mode)["frames"]) == 801
    m = om.compute(rows, baseline=base, run=judged)
    fr = m["lead"]["account"]["frames"]
    assert m["lead"]["status"] == om.INCONCLUSIVE and m["acceptance"]["overall"] != om.PASS, (mode, m["lead"]["status_reason"])
    assert fr["frames"] == 801 and fr["baseline_frames"] == 800 and fr["extra"] == 1 and fr["judged"] == 800 - fr["idle"]
    assert m["lead"]["account"]["unaccounted"] == {"observations on frames the baseline does not have": 1}
    assert _tracks(m["lead"])["id 7"]["candidate"]["min_gap_m"] == pytest.approx(30.25, abs=1e-9)  # the 5 m reading is not merged in
    for side in ("candidate", "baseline"):
      rows = _tracked_full_rows(shape)
      rows.insert(i, {**rows[i], "lead_d": 5., "lead_v": 0.})  # the same log time twice, one of them a hazard
      assert len(om.lead_ledger(rows, mode)["frames"]) == 801
      b = base if side == "candidate" else om.compute(rows, run=run)
      m = om.compute(rows if side == "candidate" else _tracked_full_rows(shape), baseline=b, run=judged)
      fr = m["lead"]["account"]["frames"]
      assert m["lead"]["status"] == om.INCONCLUSIVE and m["acceptance"]["overall"] != om.PASS, (mode, side, m["lead"]["status_reason"])
      assert fr["repeated_time"] == 1 and fr["judged"] == 799 - fr["idle"]
      assert (fr["frames"], fr["baseline_frames"]) == ((801, 800) if side == "candidate" else (800, 801))
      assert m["lead"]["account"]["unaccounted"] == {"observations on frames whose log time repeats within a run (ambiguous pairing)": 3}
      assert "repeats within a run" in m["lead"]["status_reason"]


def test_identical_inputs_judge_identically_at_full_precision():
  """Round 13, hole 4: the baseline's ledger keeps every number at full precision, so the same rows judged against their own ledger
  compare exactly: an ego speed that does not survive rounding to 3 decimals (the recording's 26.8224 m/s + 0.0004) on both sides is
  a PASS with zero deltas, every decoded frame equals the frame read from the rows, and a ledger of another format (older
  evaluator, rounded) is refused. Both modes."""
  for mode, shape, make_run in _MODES:
    run = make_run()
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    v_ego = 60. / om.MPH + 0.0004
    rows = _lead_geometry(shape, 30.25, 6., v_ego=v_ego)
    base = om.compute(rows, run=run)
    ledger = base["lead"]["ledger"]
    decoded = om._decode_ledger(ledger)
    assert len(decoded) == len(rows) == 800 and all(d == om._frame_record(r, mode) for d, r in zip(decoded, rows, strict=True))
    assert any(f"|{v_ego!r}|" in line for line in ledger["frames"]) and round(v_ego, 3) != v_ego
    m = om.compute([dict(r) for r in rows], baseline=base, run=judged)
    track = _tracks(m["lead"])["id 7"]
    assert m["lead"]["status"] == om.PASS and m["acceptance"]["overall"] != om.FAIL, (mode, m["lead"]["status_reason"])
    assert track["gap_m"] == 0. and track["ttc_s"] == 0. and track["candidate"]["min_ttc_s"] == track["baseline"]["min_ttc_s"] == pytest.approx(30.25 / 6.)
    assert m["lead"]["deltas"][0]["onset_s"] == 0. and m["lead"]["deltas"][0]["result"] == "ok"
    rounded_format = "t|v_ego|long_active|scene|drift_m|speed_drift_mph|observations(slot:id:gap:lead_v;...)"
    older = {**base, "lead": {**base["lead"], "ledger": {**ledger, "format": rounded_format}}}
    o = om.compute([dict(r) for r in rows], baseline=older, run=judged)["lead"]
    assert o["status"] == om.INCONCLUSIVE and "another format" in o["status_reason"] and o["account"] is None


def test_gap_regressions_count_only_under_the_relevance_floor():
  """Round 14 (coordinator's design decision): a gap regression counts only when this run's reading is under max(10 m, 3 s x ego
  speed) on its frame, mirroring the TTC floor; relative plant drift is never netted out. A non-closing lead about 88 m ahead at
  highway speed 1.0075 m closer is no FAIL (a diagnostic); the same regression at 25 m is; stopped behind a lead at 4 m against 6 m
  is; at the floor the comparison is exact (just inside counts, at and just outside do not), on both terms. Both modes."""
  def with_second(shape, gap, v_ego=None, lead_v=None) -> list[dict]:
    rows = _tracked_full_rows(shape)
    for r in rows:
      if 20. <= float(r["t"]) < 22.:
        if v_ego is not None:
          r["v_ego"] = r["v_rec"] = v_ego  # the recording's speed too: the closed-loop scene stays valid
        r["lead2"], r["lead2_id"], r["lead2_d"], r["lead2_v"] = "True", 9, gap, float(r["v_ego"]) if lead_v is None else lead_v
    return rows
  highway = 60. / om.MPH
  for mode, shape, make_run in _MODES:
    run = make_run()
    judged = {**run, "overrides": {"RivPilotCombinedSpeed": "1"}}
    for base_gap, cand_gap, v_ego, expected in ((88.52142333984375, 88.52142333984375 - 1.0075, None, om.PASS), (25., 25. - 1.04, None, om.FAIL),
                                                (6., 4., 0., om.FAIL),
                                                (62., math.nextafter(60., 0.), 20., om.FAIL), (62., 60., 20., om.PASS),
                                                (62., math.nextafter(60., 100.), 20., om.PASS), (12., math.nextafter(10., 0.), 0., om.FAIL),
                                                (12., 10., 0., om.PASS), (12., math.nextafter(10., 100.), 0., om.PASS)):
      base = om.compute(with_second(shape, base_gap, v_ego), run=run)
      m = om.compute(with_second(shape, cand_gap, v_ego), baseline=base, run=judged)
      track = _tracks(m["lead"])["id 9"]
      assert m["lead"]["status"] == expected, (mode, base_gap, cand_gap, v_ego, m["lead"]["status_reason"])
      assert expected != om.FAIL or m["acceptance"]["overall"] == om.FAIL  # (a changed ego speed moves other components, not the lead)
      assert track["gap_worse"] == (expected == om.FAIL) and track["gap_closer_beyond_floor"] == (expected == om.PASS)
      assert track["candidate"]["min_gap_m"] == cand_gap and track["gap_m"] == pytest.approx(cand_gap - base_gap, abs=0.006)  # a report field
      assert track["candidate"]["min_relevant_gap_m"] == (cand_gap if expected == om.FAIL else None)
      assert om.gap_relevance_floor(highway if v_ego is None else v_ego) == max(10., 3. * (highway if v_ego is None else v_ego))
      if expected == om.FAIL:
        assert m["lead"]["account"]["gap_worse"] == ["id 9"] and "gap worse (id 9)" in m["lead"]["status_reason"]
      else:
        lines = om.account_lines(m["lead"]["account"])
        assert any("id 9:" in line and "closer beyond the gap relevance floor (diagnostic, not a verdict)" in line for line in lines)
        assert om.account_lines(m["lead"]["account"], regressions_only=True) == []
    # an unmatched reading (no baseline track) against the baseline's worst gap over the run (30.25 m here): the same rule; under the
    # floor it fails, beyond the floor (20 m at 5 m/s, floor 15 m) it is a diagnostic on an inconclusive verdict
    base = om.compute(_tracked_full_rows(shape), run=run)
    for cand_gap, v_ego, worse, diagnostic in ((25., None, True, False), (88., None, False, False), (20., 5., False, True)):
      m = om.compute(with_second(shape, cand_gap, v_ego), baseline=base, run=judged)
      u = m["lead"]["account"]["unmatched"]
      assert m["lead"]["status"] == (om.FAIL if worse else om.INCONCLUSIVE), (mode, cand_gap, v_ego, m["lead"]["status_reason"])
      assert u["min_gap_m"] == cand_gap and u["min_relevant_gap_m"] == (cand_gap if worse else None) and u["gap_closer_beyond_floor"] == diagnostic
      assert ("observation without baseline correspondence" in m["lead"]["account"]["gap_worse"]) == worse


@pytest.mark.parametrize("button, releases", [("accelCruise", True), ("decelCruise", False)])
def test_contract_tracker_button_release_requires_stale_authority(monkeypatch, button, releases):
  tracker = po.ContractTracker(True, 2, 15., False, "gpsLocation")
  limit = {"value": 25 * MPH}
  monkeypatch.setattr(tracker, "current_map_limit", lambda sm, now: limit["value"])
  sm = {"carState": po.messaging.new_message("carState").carState}
  tracker.update(sm, 0., 46 * MPH, True, False)
  tracker.update(sm, 2., 46 * MPH, True, False)
  event = {"type": button, "pressed": True}
  sm["carState"].buttonEvents = [event]
  assert tracker.update(sm, 2.1, 46 * MPH, True, False)[0] == pytest.approx(28.75 * MPH)
  limit["value"] = 0.
  # A retained button message from the fresh interval is not a new action.
  assert tracker.update(sm, 3., 46 * MPH, True, False)[0] == pytest.approx(28.75 * MPH)
  sm["carState"].buttonEvents = []
  tracker.update(sm, 5., 46 * MPH, True, False)
  sm["carState"].buttonEvents = [event]
  assert tracker.update(sm, 5.1, 46 * MPH, True, False)[0] == pytest.approx((46 if releases else 28.75) * MPH)


@pytest.mark.parametrize('recovery', [False, True])
def test_contract_tracker_live_candidate_blocks_driver_release(monkeypatch, recovery):
  tracker = po.ContractTracker(True, 2, 15., False, 'gpsLocation')
  limit = {'value': (45 if recovery else 65) * MPH}
  monkeypatch.setattr(tracker, 'current_map_limit', lambda sm, now: limit['value'])
  sm = {'carState': po.messaging.new_message('carState').carState}
  tracker.update(sm, 0., 80 * MPH, True, False)
  tracker.update(sm, 2., 80 * MPH, True, False)
  if recovery:
    limit['value'] = 0.
    tracker.update(sm, 2.05, 80 * MPH, True, False)
  limit['value'] = 45 * MPH
  sm['carState'].buttonEvents = [{'type': 'accelCruise', 'pressed': True}]
  target, _ = tracker.update(sm, 2.1, 85 * MPH, True, False)
  assert target / MPH == pytest.approx(51.75 if recovery else 74.75)
  assert tracker.applied is not None
  assert tracker.update(sm, 4.1 + 1e-9, 85 * MPH, True, False)[0] / MPH == pytest.approx(51.75)


def test_contract_tracker_release_requires_above_cap_then_follows_raises(monkeypatch):
  tracker = po.ContractTracker(True, 2, 15., False, 'gpsLocation')
  limit = {'value': 45 * MPH}
  monkeypatch.setattr(tracker, 'current_map_limit', lambda sm, now: limit['value'])
  sm = {'carState': po.messaging.new_message('carState').carState}
  tracker.update(sm, 0., 40 * MPH, True, False)
  tracker.update(sm, 2., 40 * MPH, True, False)
  limit['value'] = 0.
  sm['carState'].buttonEvents = [{'type': 'accelCruise', 'pressed': True}]
  assert tracker.update(sm, 2.1, 40 * MPH, True, False)[0] / MPH == pytest.approx(40.)
  assert tracker.applied is not None
  tracker.update(sm, 5., 51.75 * MPH, True, False)
  assert tracker.retained / MPH == pytest.approx(51.75)
  assert tracker.update(sm, 5.1, 52 * MPH, True, False)[0] / MPH == pytest.approx(52.)
  assert tracker.retained is None and tracker.applied is None
  assert tracker.update(sm, 5.2, 60 * MPH, True, False)[0] / MPH == pytest.approx(60.)
