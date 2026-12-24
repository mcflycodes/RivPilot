"""Paired native MPC regressions from RivPilot b5601c78, tools/rivpilot/acados/test_lead_safety.py."""
import json
import os
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from opendbc.car import structs
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.common.parameterized import parameterized
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import acados_ocp_solver_pyx as native, long_mpc
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.lib.rivian_gap import FOLLOW, STOP

DT = .05
MIN_TTC_DELTA = {"short_gap_braking": -.030, "short_gap_hard_braking": .165, "stopped_40mph": .034, "optimistic_launch": .001}


# Pinned fd4930f9 lead computation: compare identical native planner/plant histories.
def baseline_process_lead(self, model_lead, radar_lead):
  v_ego = self.x0[1]
  if radar_lead is not None and radar_lead.present:
    x_lead = radar_lead.dRel
    v_lead = radar_lead.vLead
    a_lead = radar_lead.aLeadK
    a_lead_tau = radar_lead.aLeadTau
    model_prob = radar_lead.modelProb
  else:
    # Fake a fast lead car, so mpc can keep running in the same mode
    x_lead = 50.0
    v_lead = v_ego + 10.0
    a_lead = 0.0
    a_lead_tau = long_mpc._LEAD_ACCEL_TAU
    model_prob = 0.0

  # MPC will not converge if immediate crash is expected
  # Clip lead distance to what is still possible to brake for
  min_x_lead = long_mpc.MIN_X_LEAD_FACTOR * (v_ego + v_lead) * (v_ego - v_lead) / (-long_mpc.ACCEL_MIN * 2)
  x_lead = np.clip(x_lead, min_x_lead, 1e8)
  v_lead = np.clip(v_lead, 0.0, 1e8)
  a_lead = np.clip(a_lead, -10., 5.)

  # radar only lead traj estimate
  a_radar = a_lead * np.exp(-a_lead_tau * (long_mpc.T_IDXS**2) / 2.)
  radar_xv = self.integrate_lead(x_lead, v_lead, a_radar)

  if model_lead is not None and model_prob > 0.5:
    a_model = np.interp(long_mpc.T_IDXS, long_mpc.ModelConstants.LEAD_T_IDXS, np.clip(model_lead.a, -10., long_mpc.CLIP_MODEL_LEAD_ACCEL))
    a_lead_traj = np.clip(a_model + (a_lead - a_model[0]) * long_mpc.RADAR_RESIDUAL_W, -10., np.maximum(a_radar, long_mpc.CLIP_MODEL_LEAD_ACCEL))
    lead_xv = self.integrate_lead(x_lead, v_lead, a_lead_traj)

    # smoothly fall back to the more pessimistic radar trajectory when radar requires hard braking
    x_obs_radar = radar_xv[:, 0] + long_mpc.get_stopped_equivalence_factor(radar_xv[:, 1], brake=-long_mpc.ACCEL_MIN)
    a_req = v_ego**2 / (2. * max(np.min(x_obs_radar) - long_mpc.STOP_DISTANCE, 0.5))
    w = np.interp(a_req, long_mpc.LEAD_FALLBACK_RANGE, [0.0, 1.0])
    if w > 0.0:
      x_obs_fused_comfort = lead_xv[:, 0] + long_mpc.get_stopped_equivalence_factor(lead_xv[:, 1])
      x_obs_radar_comfort = radar_xv[:, 0] + long_mpc.get_stopped_equivalence_factor(radar_xv[:, 1])
      pessimistic = np.where((x_obs_radar_comfort < x_obs_fused_comfort)[:, None], radar_xv, lead_xv)
      lead_xv = (1.0 - w) * lead_xv + w * pessimistic
    return lead_xv

  return radar_xv


def simulate(scenario):
  launch = scenario == "optimistic_launch"
  braking = scenario.startswith("short_gap")
  speed = 0. if launch else 40. * CV.MPH_TO_MS
  lead_v = speed if braking else 0.
  lead_x = speed * 1.5 if braking else 6. if launch else 80.
  decel = 5. if scenario == "short_gap_hard_braking" else 3.5
  distance = accel = 0.
  tau = 1.5

  cp = structs.CarParams(brand="rivian", openpilotLongitudinalControl=True, longitudinalActuatorDelay=.35, steerRatio=15., wheelbase=3.)
  planner = LongitudinalPlanner(cp, structs.CarParamsSP(), init_v=speed)
  mpc = planner.mpc
  assert native.__file__.endswith(".so"), native.__file__
  assert type(mpc) is long_mpc.LongitudinalMpc
  assert type(mpc.solver) is native.AcadosOcpSolverCython

  services = ["carControl", "carState", "radarState", "modelV2", "controlsState", "selfdriveState", "vehicleParameters", "selfdriveStateSP"]
  with patch.object(messaging, "Poller"), patch.object(messaging, "sub_sock"):
    sm = messaging.SubMaster(services)
  events = {s: messaging.new_message(s) for s in services}
  cs = events["carState"].carState
  cs.vCruise = 65 * CV.MPH_TO_MS * 3.6
  events["controlsState"].controlsState.longControlState = "pid"
  events["selfdriveState"].selfdriveState.enabled = True
  events["selfdriveState"].selfdriveState.personality = "aggressive"
  lead = events["radarState"].radarState.leadOne
  lead.present = lead.radar = True
  lead.modelProb = 1.
  model = events["modelV2"].modelV2
  times = np.linspace(0., 10., 33)
  model.position.t = times.tolist()
  model.action.desiredAcceleration = .5
  for prediction in model.init("leadsV3", 2):
    prediction.a = [2.] * 6  # Optimistic vision throughout, including while radar observes braking.

  rows = []

  def reject_reset():
    # LongitudinalMpc.run resets solution_status to zero on a failed solve.
    raise AssertionError(f"acados reset at frame {len(rows)}, status {mpc.solution_status}")

  with patch.object(mpc, "reset", side_effect=reject_reset):
    for i in range(400):
      lead_a = (-decel if lead_v > 0. else 0.) if braking else (.6 if launch and i >= 60 else 0.)
      tau = 1.5 if abs(lead_a) < .5 else .9 * tau
      gap, closing = lead_x - distance, speed - lead_v
      lead.dRel, lead.vLead, lead.vRel = gap, lead_v, -closing
      lead.aLeadK, lead.aLeadTau = lead_a, tau
      cs.vEgo, cs.aEgo, cs.standstill = speed, accel, speed < .01
      if launch:
        model.velocity.x = (speed + .8 * times).tolist()
        model.position.x = (speed * times + .4 * times**2).tolist()
      else:
        model.velocity.x = [max(0., speed - 1.)] * 33
        model.position.x = (times * max(1., speed - 1.)).tolist()
      now = 100. + (i + 1) * DT
      for event in events.values():
        event.valid, event.logMonoTime = True, int(now * 1e9)
      sm.update_msgs(now, [event.as_reader() for event in events.values()])
      planner.update(sm)
      assert mpc.solution_status == 0, (i, mpc.solution_status)
      for name in ("v_solution", "a_solution", "j_solution"):
        assert np.isfinite(getattr(mpc, name)).all(), (i, name)
      accel = float(planner.output_a_target)
      assert np.isfinite(accel), (i, accel)
      rows.append({"t": now, "x": distance, "v": speed, "a": accel, "gap": gap, "closing": closing, "ttc": gap / closing if closing > 1e-6 else None,
                   "fcw": bool(planner.fcw), "lead_v": lead_v, "lead_tau": tau})
      next_v = max(0., speed + DT * accel)
      distance += (speed + next_v) * DT / 2
      speed = next_v
      next_lead_v = max(0., lead_v + DT * lead_a)
      lead_x += (lead_v + next_lead_v) * DT / 2
      lead_v = next_lead_v
  return rows


def summary(rows):
  return {"min_gap": min(r["gap"] for r in rows), "min_ttc": min((r["ttc"] for r in rows if r["ttc"] is not None), default=None),
          "fcw": any(r["fcw"] for r in rows)}


def check_pair(scenario, before, after):
  old, new = summary(before), summary(after)
  assert new["min_gap"] >= old["min_gap"] - .001, ("minimum gap", old, new)
  if old["min_ttc"] is not None:
    assert new["min_ttc"] is None or new["min_ttc"] >= old["min_ttc"] + MIN_TTC_DELTA[scenario] - .001, ("minimum TTC", old, new)
  # The minimum over each history and the loss at the same timestamp are distinct checks.
  paired_delta = -.150 if scenario == "short_gap_braking" else 0.
  for b, a in zip(before, after, strict=True):
    if b["ttc"] is not None and a["ttc"] is not None and b["closing"] > .3 and a["closing"] > .3:
      assert a["ttc"] >= b["ttc"] + paired_delta - .001, ("paired TTC", b, a)
  assert new["min_gap"] > long_mpc.CRASH_DISTANCE, ("contact", new)
  assert not new["fcw"], ("FCW", new)
  if scenario == "optimistic_launch":
    assert max(r["x"] for r in after[:60]) < .03, "pre-launch travel"
    assert after[59]["x"] <= before[59]["x"] + 1e-6, "pre-launch regression"
    assert after[-1]["x"] > 1., "no departure"


class TestRivianRadarFallback(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    # The original rig used unadjusted follow time and a 6 m stop distance in both histories.
    params = Params()
    params.put(STOP, 60, block=True)
    params.put(FOLLOW["aggressive"], 0, block=True)

  @parameterized.expand(MIN_TTC_DELTA, ids=str)
  def test_native_radar_fallback(self, scenario):
    with patch.object(long_mpc.LongitudinalMpc, "process_lead", baseline_process_lead):
      before = simulate(scenario)
    after = simulate(scenario)
    print(scenario, "BEFORE", summary(before), "AFTER", summary(after))
    if directory := os.getenv("ACADOS_REPORT_DIR"):
      path = Path(directory)
      path.mkdir(parents=True, exist_ok=True)
      report = {name: {"summary": summary(rows), "rows": rows} for name, rows in (("BEFORE", before), ("AFTER", after))}
      (path / f"radar_fallback_{scenario}.json").write_text(json.dumps(report, allow_nan=False) + "\n")
    check_pair(scenario, before, after)

  def test_failed_solve_before_reset(self):
    run = long_mpc.LongitudinalMpc.run

    def fail_solve(mpc):
      solver = Mock(wraps=mpc.solver)
      solver.solve.return_value = 4
      with patch.object(mpc, "solver", solver):
        run(mpc)

    with patch.object(long_mpc.LongitudinalMpc, "run", fail_solve), self.assertRaisesRegex(AssertionError, "reset at frame 0, status 4"):
      simulate("stopped_40mph")

  @parameterized.expand(["v_solution", "a_solution", "j_solution"], ids=str)
  def test_nonfinite_trajectory(self, name):
    run = long_mpc.LongitudinalMpc.run

    def corrupt(mpc):
      run(mpc)
      getattr(mpc, name)[-1] = np.nan

    with patch.object(long_mpc.LongitudinalMpc, "run", corrupt), self.assertRaisesRegex(AssertionError, name):
      simulate("stopped_40mph")

  def test_reject_regressions(self):
    base = {"gap": 5., "ttc": 2., "closing": 1., "fcw": False, "x": 0.}
    before = [base] * 60 + [dict(base, x=2., ttc=3.)]
    check_pair("optimistic_launch", before, before)
    for reason, frame, change in (
      ("minimum gap", 0, {"gap": 4.998}), ("minimum TTC", 0, {"ttc": 1.999}),
      ("paired TTC", 60, {"ttc": 2.998}), ("FCW", 0, {"fcw": True}),
      ("pre-launch travel", 0, {"x": .03}), ("pre-launch regression", 59, {"x": .000002}),
      ("no departure", 60, {"x": 1.}),
    ):
      after = before.copy()
      after[frame] = dict(after[frame], **change)
      with self.subTest(reason=reason), self.assertRaisesRegex(AssertionError, reason):
        check_pair("optimistic_launch", before, after)
    contact = [dict(base, gap=long_mpc.CRASH_DISTANCE)]
    with self.assertRaisesRegex(AssertionError, "contact"):
      check_pair("short_gap_braking", contact, contact)
    # An unchanged minimum must not hide a loss beyond 150 ms on another closing frame.
    with self.assertRaisesRegex(AssertionError, "paired TTC"):
      check_pair("short_gap_braking", before, [*before[:-1], dict(base, ttc=2.848)])
    # Running the same fallback twice would miss the required improvements.
    for scenario in ("short_gap_hard_braking", "stopped_40mph"):
      with self.subTest(scenario=scenario), self.assertRaisesRegex(AssertionError, "minimum TTC"):
        check_pair(scenario, before, before)
