"""Planner replay oracle on the synthetic drive: the real planner stack, the contract tracker and the metrics.

Everything is scripted (tools/rivpilot/replay/oracle_fixture.py): no log, no coordinates, no route. The native
acados solver is not importable here, so every run is the recorded-plan approximation and must say so.
"""
import json
from pathlib import Path

import pytest

from . import host_env  # noqa: F401
from openpilot.common.constants import CV
from tools.rivpilot.replay import oracle_fixture as fx, oracle_metrics as om, planner_oracle as po

MPH = CV.MPH_TO_MS


def _run(events, tmp_path, name, mode="open", settings=None, evidence=None, baseline=None, **config):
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


def test_assist_offset_and_follow_above_set_are_judged_by_the_contract(tmp_path):
  # a limit + offset above the driver's selection: the current stack follows it (the build-3 rule); the build-4
  # contract caps at the selection, so the oracle must report every such frame rather than pass it
  events = fx.synthetic_drive(fx.Script(duration_s=40., limit_mph=60., set_mph=60.))
  metrics, rows = _run(events, tmp_path, "offset", settings={"SpeedLimitMode": "3", "SpeedLimitOffsetType": "2", "SpeedLimitValueOffset": "10"})
  c = metrics["contract"]
  assert c["violations"] > 300 and c["worst_excess_mph"] == pytest.approx(6., abs=0.1), c
  fresh = [r for r in rows if r["contract_state"] == "fresh"]
  assert all(abs(float(r["contract_target"]) - 60 * MPH) < 1e-6 for r in fresh)
  assert any(float(r["v_target"]) > 65 * MPH for r in fresh)
  # a limit below the selection with the same offset: contract is limit + offset, met
  events = fx.synthetic_drive(fx.Script(duration_s=40., limit_mph=50., set_mph=65.))
  metrics, rows = _run(events, tmp_path, "offset-under", settings={"SpeedLimitMode": "3", "SpeedLimitOffsetType": "2", "SpeedLimitValueOffset": "10"})
  assert metrics["contract"]["violations"] == 0
  fresh = [r for r in rows if r["contract_state"] == "fresh"]
  assert all(abs(float(r["contract_target"]) - 55 * MPH) < 1e-6 for r in fresh)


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
  the selection, a changed selection never releases the cap, only disengagement does, forced slowdown wins."""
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
  assert tracker.update(None, 3. + hold, 65 * MPH, True, False)[1] == "fresh"  # inside GRACE
  lost = 3. + hold + grace + 0.1
  assert tracker.update(None, lost, 65 * MPH, True, False) == (pytest.approx(55 * MPH), "lost_retained")
  # a cruise +/- changes the selection only: raised, the retained cap holds; lowered, the selection caps
  assert tracker.update(None, lost + 1., 75 * MPH, True, False) == (pytest.approx(55 * MPH), "lost_retained")
  assert tracker.update(None, lost + 2., 45 * MPH, True, False) == (pytest.approx(45 * MPH), "lost_retained")
  assert tracker.update(None, lost + 3., 65 * MPH, True, True) == (0., "forced")
  assert tracker.update(None, lost + 4., 65 * MPH, False, False) == (pytest.approx(65 * MPH), "disengaged")
  assert tracker.update(None, lost + 5., 65 * MPH, True, False) == (pytest.approx(65 * MPH), "no_limit")  # released by disengaging
  off = po.ContractTracker(assist=False, offset_type=0, offset_value=0., metric=False, gps_service="gpsLocation")
  assert off.update(None, 0., 65 * MPH, True, False) == (pytest.approx(65 * MPH), "assist_off")


def test_combined_on_keeps_lead_safety_against_the_baseline(drive, warning, tmp_path):
  base, _ = warning
  metrics, rows = _run(drive, tmp_path, "combined", settings={"SpeedLimitMode": "3", "RivPilotCombinedSpeed": "1"}, evidence="clear", baseline=base)
  auth = metrics["authority"]
  assert auth["combined_active_fraction"] > 0.95 and auth["model_controls_fraction"] < 0.9
  assert metrics["run"]["evidence"] == "clear" and metrics["run"]["overrides"]["RivPilotCombinedSpeed"] == "1"
  lead = metrics["lead"]
  assert lead["matched"] == 1 and lead["gap_worse"] == 0 and lead["ttc_worse"] == 0 and lead["onset_later"] == 0, lead
  assert lead["per_episode"][0]["min_a_target"] <= -0.7
  # combined's per-frame reason and authority land in the rows
  assert {r["reason"] for r in rows} >= {"none"}
  assert any(r["model_controls"] == "False" for r in rows)
  assert all(r["a_target"] not in ("nan", "") for r in rows)


def test_closed_loop_drives_the_plant_and_reports_the_counterfactual(drive, tmp_path):
  metrics, rows = _run(drive, tmp_path, "closed", mode="closed")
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
  # the plant recovers faster than the scripted vehicle, so the positions drift apart; bounded, never hidden
  assert 3. < max(float(r["x_sim"]) - float(r["x_rec"]) for r in rows) < 150.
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


def test_closed_loop_drops_a_lead_the_plant_has_passed(drive):
  from openpilot.cereal import messaging
  replay = po.Replay(po.OracleConfig(mode="closed", label="overtaken"), po.recorded_params(drive))
  try:
    vehicle = replay.vehicle
    vehicle.plant.x = 100.
    radar = messaging.new_message("radarState")
    radar.radarState.leadOne.present = radar.radarState.leadOne.radar = True
    radar.radarState.leadOne.dRel, radar.radarState.leadOne.vLead, radar.radarState.leadOne.modelProb = 30., 10., 0.9
    # the recorded vehicle 20 m behind the plant: the lead stays 10 m ahead of the plant, shifted
    shifted = vehicle.radarstate(radar.as_reader(), 80.)
    assert shifted.radarState.leadOne.present and shifted.radarState.leadOne.dRel == pytest.approx(10.) and not vehicle.lead_overtaken
    # the recorded vehicle 40 m behind: the plant has passed the lead, which is dropped and counted
    dropped = vehicle.radarstate(radar.as_reader(), 60.)
    assert not dropped.radarState.leadOne.present and not dropped.radarState.leadOne.radar and vehicle.lead_overtaken
    assert dropped.radarState.leadOne.dRel == 0. and dropped.radarState.leadOne.modelProb == 0.
    model = messaging.new_message("modelV2")
    model.modelV2.init("leadsV3", 1)
    model.modelV2.leadsV3[0].prob = 0.9
    model.modelV2.leadsV3[0].x = [30., 31., 32., 33., 34., 35.]
    assert vehicle.modelv2(model.as_reader(), 80.).modelV2.leadsV3[0].x[0] == pytest.approx(10.)
    assert vehicle.modelv2(model.as_reader(), 60.).modelV2.leadsV3[0].prob == 0.
  finally:
    replay.close()


def test_personality_override_and_require_native(drive, tmp_path):
  metrics, rows = _run(fx.synthetic_drive(fx.Script(duration_s=20.)), tmp_path, "aggressive", personality="aggressive")
  assert metrics["run"]["personality"] == "aggressive"
  assert {r["personality"] for r in rows} == {"aggressive"}
  cfg = po.OracleConfig(require_native=True, label="native")
  with pytest.raises(RuntimeError, match="native"):
    po.Replay(cfg, po.recorded_params(drive))
  cfg = po.OracleConfig(mpc="native", label="native")
  with pytest.raises(RuntimeError, match="native"):
    po.Replay(cfg, po.recorded_params(drive))


def test_rlog_round_trip_and_cli(tmp_path):
  realdata = tmp_path / "realdata"
  fx.write_rlog(fx.synthetic_drive(fx.Script(duration_s=30., lead=False, recovery_accel=0.)), realdata / "synthetic--0000000000--0" / "rlog")
  controls = tmp_path / "controls.csv"
  controls.write_text("route,segment,seg_s,kind,expected\nsynthetic,0,20.0,stop,true\n")
  out = tmp_path / "cli"
  rc = po.main(["--realdata", str(realdata), "--out", str(out), "--set", "SpeedLimitMode=3", "--controls", str(controls), "--label", "cli", "synthetic"])
  assert rc == 0
  metrics = json.loads((out / "synthetic" / "metrics.json").read_text())
  assert metrics["run"]["segments"] == [0] and metrics["run"]["overrides"] == {"SpeedLimitMode": "3"}
  assert metrics["frames"] == len(po.read_frames(out / "synthetic" / "frames.csv"))
  assert metrics["stops"]["labelled"] and metrics["stops"]["labelled"][0]["kind"] == "stop"
  assert metrics["contract"]["frames_checked"] > 0
  assert po.main(["--realdata", str(realdata), "--out", str(out), "--require-native", "synthetic"]) == 2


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
