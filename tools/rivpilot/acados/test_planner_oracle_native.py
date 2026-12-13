"""Planner replay oracle with the production acados solver and the real sunnypilot planner.

The host suite (tools/rivpilot/tests/test_planner_oracle.py) runs the same synthetic drive with the recorded-plan
approximation. Here the MPC is the compiled production solver and LongitudinalPlannerSP.update_targets is the real
one (test_lead_safety.py replaces it with a pass-through), so SLA, SCC, curve, combined speed, the lead solve,
candidate selection, stop enforcement and publication all run as on the device. Collection fails without the
native solver: this never skips or substitutes.
"""
import math
import os
from pathlib import Path

import pytest

from tools.rivpilot.tests import host_env  # noqa: F401
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import acados_ocp_solver_pyx as native
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc
from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
from openpilot.common.constants import CV
from tools.rivpilot.replay import oracle_fixture as fx, planner_oracle as po

MPH = CV.MPH_TO_MS
REPORT = Path(os.environ.get("ORACLE_REPORT_DIR", "oracle-native-report"))


def _run(events, name, mode="open", settings=None, evidence=None, baseline=None):
  cfg = po.OracleConfig(mode=mode, mpc="native", require_native=True, settings=settings or {}, evidence=evidence, label=name)
  metrics = po.run_segments(cfg, "synthetic", [(0, events)], REPORT / name, baseline=baseline)
  return metrics, po.read_frames(REPORT / name / "frames.csv")


@pytest.fixture(scope="module")
def drive():
  assert native.__file__.endswith(".so"), native.__file__
  return fx.synthetic_drive()


def test_native_solver_with_the_real_update_targets(drive, monkeypatch):
  # the real SP planner is in the loop: its update_targets runs, and the replay's planner holds the native solver
  calls = []
  original = LongitudinalPlannerSP.update_targets

  def counted(self, sm, v_ego, a_ego, v_cruise):
    calls.append(v_cruise)
    return original(self, sm, v_ego, a_ego, v_cruise)

  monkeypatch.setattr(LongitudinalPlannerSP, "update_targets", counted)
  metrics, rows = _run(drive, "warning")
  run = metrics["run"]
  assert run["solver"] == "native" and run["solver_is_approximation"] is False
  assert "approximation" not in run["solver_label"] and "approximation" not in (REPORT / "warning" / "report.md").read_text()
  assert len(calls) == len(rows) > 1100
  assert all(r["mpc_valid"] == "True" for r in rows[20:])
  lead = metrics["lead"]
  assert lead["episodes"] == 1 and lead["per_episode"][0]["min_gap_m"] > 15.
  assert lead["per_episode"][0]["min_a_target"] <= -0.5
  # the production solve is the first candidate on every frame: finite, varying (a real solve, not a script) and,
  # with no lead and the set speed well above the ego speed, pulling towards the set speed while the scripted
  # model asks for its quiet slowdown. Which candidate wins is the planner's min(): the model's -0.8 request
  # undercuts the solve while the lead closes, so the plan source is e2e there and lead0/lead1 only where the
  # solve binds harder.
  active = [r for r in rows if r["long_active"] == "True"]
  mpc = [float(r["a_mpc"]) for r in active]
  assert all(math.isfinite(a) for a in mpc) and len({round(a, 2) for a in mpc}) > 20, sorted({round(a, 2) for a in mpc})[:30]
  quiet = [float(r["a_mpc"]) for r in fx.phase_frames(rows, "quiet_slowdown") if r["long_active"] == "True"][40:]
  assert quiet and sum(1 for a in quiet if a > 0.) / len(quiet) > 0.8, (min(quiet), max(quiet), sum(1 for a in quiet if a > 0.) / len(quiet))
  closing = [r for r in fx.phase_frames(rows, "lead") if r["lead"] == "True"]
  assert len(closing) > 250 and all(float(r["a_target"]) <= float(r["a_mpc"]) + 1e-6 for r in closing)
  assert any(r["plan_source"].startswith("lead") for r in rows), {r["plan_source"] for r in rows}


def test_native_assist_and_combined_against_the_contract(drive):
  base, _ = _run(drive, "base")
  metrics, rows = _run(drive, "assist-combined", settings={"SpeedLimitMode": "3", "RivPilotCombinedSpeed": "1"}, evidence="clear", baseline=base)
  assert metrics["run"]["solver"] == "native"
  c = metrics["contract"]
  assert c["frames_checked"] > 1000 and c["violations"] == 0, c
  fresh = [r for r in rows if r["contract_state"] == "fresh"]
  assert fresh and all(float(r["v_target"]) <= 55 * MPH + 1e-6 for r in fresh[60:])
  assert metrics["authority"]["combined_active_fraction"] > 0.95
  lead = metrics["lead"]
  assert lead["status"] == "pass" and lead["matched"] == 1 and lead["unmatched"] == 0, lead
  assert lead["gap_worse"] == 0 and lead["ttc_worse"] == 0 and lead["onset_later"] == 0 and lead["missing_braking"] == 0, lead
  assert metrics["acceptance"]["lead"] == "pass" and metrics["acceptance"]["deficits"] == "pass", metrics["acceptance"]
  assert metrics["lead_invariant"]["status"] == "pass" and metrics["lead_invariant"]["violations"] == 0, metrics["lead_invariant"]


def test_native_closed_loop_plant(drive):
  metrics, rows = _run(drive, "closed", mode="closed")
  run = metrics["run"]
  assert run["solver"] == "native" and run["mode"] == "closed"
  assert isinstance(run["counterfactual"], dict) and run["counterfactual"]["max_speed_divergence_mph"] < 15.
  assert run["counterfactual"]["lead_crossings"] == 0 and metrics["lead"]["crossings"] == 0, run["counterfactual"]
  assert run["pairing"]["missing"] == 0 and run["pairing"]["paired"] == run["pairing"]["model_frames"], run["pairing"]
  assert all(r["mpc_valid"] == "True" for r in rows[20:])
  assert any(float(r["can_accel"]) < -0.3 for r in fx.phase_frames(rows, "lead"))
  assert all(abs(float(r["x_sim"]) - float(r["x_rec"])) < 150. for r in rows)
  with_lead = [r for r in rows if r["lead"] == "True"]
  assert with_lead and all(abs((float(r["lead_d"]) - float(r["lead_d_rec"])) - (float(r["x_rec"]) - float(r["x_sim"]))) < 1.0 for r in with_lead)


def test_native_planner_holds_the_production_mpc(drive):
  replay = po.Replay(po.OracleConfig(mpc="native", require_native=True, label="type"), po.recorded_params(drive))
  try:
    assert type(replay.planner.mpc) is LongitudinalMpc
    assert type(replay.planner.mpc.solver) is native.AcadosOcpSolverCython
    assert type(replay.planner).__mro__[1] is LongitudinalPlannerSP or LongitudinalPlannerSP in type(replay.planner).__mro__
  finally:
    replay.close()


@pytest.mark.parametrize('raw', [-.003, 0., .003])
def test_native_clear_road_speed_recovery(raw):
  # Explicit ON fixture: the historical drive remains OFF for reproduction tests.
  events = fx.synthetic_drive(fx.Script(duration_s=20., engage_s=.5, set_mph=70., v0=63 * MPH,
                                       lead=False, quiet_decel=raw, quiet_decel_s=20., limit_from_s=100.,
                                       params={"RivPilotSpeedRecovery": "1", "LongitudinalPersonality": "0"}))
  metrics, rows = _run(events, f"clear-road-recovery-{raw}", mode="closed")
  assert metrics["run"]["settings"]["RivPilotSpeedRecovery"] == "True"
  active = [r for r in rows if r["long_active"] == "True"]
  if raw < 0.:
    assert all(float(r["a_target"]) <= float(r["a_model_raw"]) for r in active)
    assert not any(r["guard_recovering_ramp"] == "True" for r in active)
    return
  assert any(r["guard_recovering_ramp"] == "True" for r in active)
  # Scheduled maintenance approaches the 1 mph band gently rather than charging
  # through it in seven seconds. Require progress and a quiet settled tail.
  reached = next(float(r["t"]) for r in active if float(r["v_ego"]) >= 68.9 * MPH)
  assert reached - float(active[0]["t"]) < 15.
  tail = active[-40:]
  assert all(68.9 * MPH <= float(r["v_ego"]) <= 69.1 * MPH for r in tail)
  assert all(abs(float(r["a_target"])) < .03 for r in tail)
  assert all(abs(float(r["v_target"]) - 70 * MPH) < 1e-5 and r["should_stop"] == "False" for r in active)
