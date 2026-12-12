"""Acceptance figures for a planner_oracle run, computed from its frame rows.

The figures follow the build-4 speed plan's acceptance criteria. Each is an observation on recorded or
simulated inputs; none is road validation. Thresholds are the plan's starting values and are named here so a
reviewer can see them in one place.

  tracking      error against the contract target on healthy, settled, no-reason frames: the plan asks for
                +/-1 mph after settling
  deficits      every episode of more than DEFICIT_MPH under the contract target for longer than DEFICIT_S with
                longitudinal control active; each is attributed to the evidence-backed reasons the plan lists
                (lead, curve cap, limit transition, identified control, driver action, forced slowdown,
                degraded inputs, actuator saturation, bounded recovery) or is "unexplained". modelControls,
                asking and reason=none are not reasons.
  contract      frames where the published speed target exceeds the contract target while Assist is on
  stops         recorded stops and labelled controls, with what the run requested at them
  lead          closing-lead episodes: minimum gap, minimum TTC and brake onset, with deltas against a
                baseline run's matched episodes when one is given
  reproduction  with the drive's own configuration in open loop: how closely the run's published aTarget,
                source, shouldStop and vTarget reproduce the log
"""
from __future__ import annotations

import csv
import functools
from collections import Counter
import json
import math
import time
from pathlib import Path
from statistics import mean, median

from tools.rivpilot.replay import native_solver

MPH = 2.2369362920544
DT = 0.05
DEFICIT_MPH = 3.0
DEFICIT_S = 5.0
DEFICIT_GAP_S = 0.5  # frames this close together belong to one episode
SETTLE_S = 15.0  # s after engagement, a target change or the end of a reason before tracking is judged
TRACK_BAND_MPH = 1.0
LIMIT_TRANSITION_S = 10.0  # s after the contract target falls during which being under it is a transition
RECOVERY_ACCEL = 0.15  # m/s^2: this much requested acceleration is progress during a bounded recovery
RECOVERY_RATE = 0.1  # m/s: measured speed rise over RECOVERY_WINDOW_S that is progress as well
RECOVERY_WINDOW_S = 1.0
RECOVERY_RAMP_ACCEL = 0.3  # m/s^2: the ramp the recovery budget assumes (budget = deficit / ramp, bounded)
RECOVERY_MIN_S = 5.0
RECOVERY_MAX_S = 30.0  # the budget is consumed on progress frames only and restarts on engage, a target rise, a reason end
RECOVERY_S = RECOVERY_MAX_S  # kept for the thresholds record
# the agreed #47 speed-guard predicates, restated so the oracle evaluates them from the recorded inputs
# (tests check these against speed_guard.py)
GUARD_DEFICIT_V = 3.0 / 2.2369362920544
GUARD_PROGRESS_ACCEL = 0.2
GUARD_PROGRESS_RATE = 0.1
GUARD_PROGRESS_WINDOW_S = 1.0
GUARD_ALLOWANCE_RAMP_ACCEL = 0.3
GUARD_ALLOWANCE_MIN_S = 5.0
GUARD_ALLOWANCE_MAX_S = 30.0
GUARD_TARGET_INCREASE_V = 0.5
GUARD_LIMIT_TRANSITION_S = 5.0
GUARD_SATURATION_ACCEL = 0.3
GUARD_SATURATION_S = 2.0
GUARD_CURVE_OFFSET_ACCEL = -0.05
GUARD_TURN_ACCEL_LIMIT = 0.2
GUARD_CREEP_V = 1.5
GUARD_CREDIBLE_STOP = ("HARD", "STRICT_STOP", "DEVELOPING", "STANDSTILL")
BRAKE_ONSET_ACCEL = -0.3  # m/s^2
LEAD_CLOSING_V = 0.3  # m/s
LEAD_MAX_GAP_M = 100.0
LEAD_MIN_S = 1.0
STOP_V = 0.5
MOVING_V = 3.0
CONTROL_WINDOW_S = 10.0
EXPLAINED_FRACTION = 0.8  # per-episode label only; the acceptance counts contiguous unexplained time (below)
UNEXPLAINED_RESET_S = 1.0  # s of continuous explanation (or alert) that ends an unexplained/silent interval, as the guard's own
DEPARTURE_ACCEL = 0.1  # m/s^2 requested while the recording still stood: a departure
DEPARTURE_MIN_S = 0.5
EPISODE_PAD_S = 0.5  # s around a baseline lead episode when the same window is read in the candidate run
GAP_WORSE_M = 1.0
TTC_WORSE_S = 0.5
TTC_RELEVANT_S = 10.0  # a worse minimum TTC counts only when this run's minimum TTC is under this (beyond it a 0.5 s delta is noise)
GAP_RELEVANT_MIN_M = 10.0  # a worse gap counts only on a reading under max(GAP_RELEVANT_MIN_M, GAP_RELEVANT_HEADWAY_S x ego speed): the
GAP_RELEVANT_HEADWAY_S = 3.0  # ... 10 m term keeps stopped and crawling queues in scope; beyond the floor a 1 m delta on a distant lead is noise
ONSET_LATER_S = 0.25  # a later brake onset counts only when this run did not end further from the lead than the baseline
REPRODUCTION_TOL = 0.05  # m/s^2
LEAD_SOURCES = ("lead0", "lead1")
LEAD_COVERAGE = 0.9  # a baseline encounter counts as matched only when this share of its closing-lead frames is seen again
TRACK_PASS_FRACTION = 0.95  # settled, healthy, no-reason frames within +/-1 mph for a tracking pass
TRACK_MIN_S = 10.0  # s of judged frames below which tracking is no evidence
PAIRING_MIN = 0.99  # share of model frames with their recorded plan for the reproduction evidence to count
# cross-architecture fidelity of a host-loaded solver (x86_64 here, aarch64 on the device): the build-3 open-loop replay must
# reproduce what the device logged; documented thresholds, every figure recorded in the run
FIDELITY_ATARGET_TOL = 0.05  # m/s^2
FIDELITY_ATARGET_FRACTION = 0.99  # of paired active frames within the tolerance
FIDELITY_SOURCE_DISAGREE = 0.01  # share of frames whose plan source differs (ties and boundary frames)
FIDELITY_STOP_DISAGREE = 0.001  # share of frames whose shouldStop differs
FIDELITY_SPEED_TOL = 0.1  # m/s, max over the plan trajectory
FIDELITY_ACCEL_TOL = 0.1  # m/s^2, max over the plan trajectory
FIDELITY_MIN_FRAMES = 1000
# a baseline encounter is judged only with an evaluable lead (finite range and speed) on every judged frame
LEAD_INVARIANT_TOL = 1e-3  # m/s^2: on an active frame with a lead flagged, the published aTarget may not exceed the lead MPC candidate by more
ACCEL_MIN_CLIP = -3.5  # m/s^2: the planner's final clip (opendbc ACCEL_MIN); an MPC candidate under it is raised by the clip, counted apart
HISTORY_DIVERGENCE_M = 1.0  # closed loop: the baseline's and this run's plants must be this close to each other (both relative to the ...
HISTORY_SPEED_DIVERGENCE_MPH = 1.0  # ... recording) over the judged span, or the gap, TTC and onset comparison is confounded by drift
LEAD_TAIL_S = 1.0  # s before the baseline's closest approach on which the lead must be observed on every frame
LEAD_BASELINE_GAP_S = 0.25  # the longest run of frames a baseline may fail to observe a participant on and still be acceptance evidence
LEAD_BASELINE_COVERAGE = 0.9  # the share of a participant's interval the baseline must have observed it on
LEAD_BASELINE_GAP_FRAMES = round(LEAD_BASELINE_GAP_S / DT)  # the same limit in judged frames: the adequacy decision is integer arithmetic
LEAD_BASELINE_COVERAGE_PCT = round(LEAD_BASELINE_COVERAGE * 100)  # ... and so is the coverage share
LEAD_TRACK_GAP_S = 0.5  # a baseline sighting of an object this long after its last one continues the same track (identities recycle beyond it)
POS_DIVERGENCE_M = 15.0  # closed loop: a frame is a valid scene while the plant is within this of the recorded position ...
SPEED_DIVERGENCE_MPH = 5.0  # ... and within this of the recorded speed; beyond either bound lead geometry is counterfactual
PASS, FAIL, INCONCLUSIVE, NOT_APPLICABLE = "pass", "fail", "inconclusive", "not_applicable"


def _finite(value) -> bool:
  try:
    return value is not None and math.isfinite(float(value))
  except (TypeError, ValueError):
    return False


def _bool(value) -> bool:
  return value is True or str(value).lower() == "true"


def _f(value) -> float:
  try:
    return float(value)
  except (TypeError, ValueError):
    return float("nan")


def reasons(row: dict, context: dict) -> list[str]:
  """Evidence-backed reasons for being under the contract target on this frame (the plan's list)."""
  out = []
  v = _f(row["v_ego"])
  if not _bool(row["long_active"]) or _bool(row["gas"]) or _bool(row["brake"]) or context.get("driver_recent", False):
    out.append("driver")
  if _bool(row["force_decel"]):
    out.append("forced")
  if not (_bool(row["model_valid"]) and _bool(row["radar_valid"]) and _bool(row["mpc_valid"]) and _bool(row["accel_allowed"])):
    out.append("degraded")
  if row["plan_source"] in LEAD_SOURCES or _bool(row["lead_guard"]) or _bool(row["lead_brake"]):
    out.append("lead")
  elif _bool(row["lead"]) and _finite(row["lead_d"]) and _finite(row["lead_v"]):
    gap, lead_v = _f(row["lead_d"]), _f(row["lead_v"])
    contract = _f(row["contract_target"])
    # a lead inside 2.5 s, or one inside 5 s that is slower than the contract target, bounds the speed
    if 0. <= gap <= max(30., 2.5 * v) or (0. <= gap <= max(50., 5. * v) and lead_v < contract - 0.5):
      out.append("lead")
  if row["target_source"] in ("curveSpeed", "sccVision", "sccMap") or _f(row["curve_offset"]) < -1e-3:
    out.append("curve")
  if context.get("limit_transition", False) or row["sla_state"] == "adapting":
    out.append("limit_transition")
  if row["evidence"] == "controlAhead" or row["hold"] not in ("none", "") or _bool(row["hold_stop"]):
    out.append("control")
  if _f(row["a_target"]) >= 1.95:
    out.append("saturation")
  if context.get("recovering", False):
    out.append("recovery")
  return out


def _contexts(rows: list[dict]) -> list[dict]:
  """Per-frame time context: engagement/target-rise/reason-ending clocks for the transition allowance and the settle
  time, and the bounded recovery credit: a budget of deficit / RECOVERY_RAMP_ACCEL seconds (RECOVERY_MIN_S..MAX_S)
  that restarts on engage, a contract-target rise and a reason ending, is spent only on progress frames (the planner
  asks for >= RECOVERY_ACCEL, or the measured speed rose >= RECOVERY_RATE over the last RECOVERY_WINDOW_S) and credits
  exactly those frames, never a wall-clock window."""
  out = []
  last_engage = None
  last_rise = None
  last_fall = None
  last_driver = None
  prev_contract = None
  prev_active = False
  prev_reason = False
  budget = 0.
  speeds: list[float] = []
  window = int(round(RECOVERY_WINDOW_S / DT))
  for row in rows:
    t = _f(row["t"])
    active = _bool(row["long_active"])
    contract, v = _f(row["contract_target"]), _f(row["v_ego"])
    restart = False
    if active and not prev_active:
      last_engage = t
      restart = True
    if _finite(contract) and prev_contract is not None and _finite(prev_contract):
      if contract > prev_contract + 0.1:
        last_rise = t
        restart = True
      elif contract < prev_contract - 0.1:
        last_fall = t
    if _bool(row.get("driver_button", False)):
      last_driver = t
    ctx = {"limit_transition": last_fall is not None and t - last_fall <= LIMIT_TRANSITION_S,
           "driver_recent": last_driver is not None and t - last_driver <= 2.0}
    base = [r for r in reasons(row, {**ctx, "recovering": False}) if r != "recovery"]
    if prev_reason and not base:
      restart = True
    prev_reason = bool(base)
    speeds.append(v)
    if restart and active:
      deficit = max(0., contract - v) if _finite(contract) and _finite(v) else 0.
      budget = min(RECOVERY_MAX_S, max(RECOVERY_MIN_S, deficit / RECOVERY_RAMP_ACCEL))
    if not active:
      budget = 0.
    trend = v - speeds[-window - 1] if len(speeds) > window and _finite(v) and _finite(speeds[-window - 1]) else 0.
    progress = _f(row["a_target"]) >= RECOVERY_ACCEL or trend >= RECOVERY_RATE
    ctx["recovering"] = active and budget > 0. and progress
    if ctx["recovering"]:
      budget = max(0., budget - DT)
    ctx["recovery_budget_s"] = round(budget, 2)
    starts = [x for x in (last_engage, last_rise, last_driver) if x is not None]
    ctx["settled"] = active and bool(starts) and t - max(starts) >= SETTLE_S and (last_fall is None or t - last_fall >= SETTLE_S)
    out.append(ctx)
    prev_contract, prev_active = contract, active
  return out


def _episodes(rows: list[dict], flags: list[bool], min_s: float, gap_s: float) -> list[tuple[int, int]]:
  episodes = []
  start = None
  last = None
  for i, flag in enumerate(flags):
    t = _f(rows[i]["t"])
    if flag:
      if start is None:
        start = i
      last = i
    elif start is not None and t - _f(rows[last]["t"]) > gap_s:
      if _f(rows[last]["t"]) - _f(rows[start]["t"]) > min_s:
        episodes.append((start, last))
      start = last = None
  if start is not None and _f(rows[last]["t"]) - _f(rows[start]["t"]) > min_s:
    episodes.append((start, last))
  return episodes


def _p(values: list[float], q: float) -> float | None:
  if not values:
    return None
  values = sorted(values)
  k = min(len(values) - 1, max(0, int(round(q * (len(values) - 1)))))
  return values[k]


def deficits(rows: list[dict], contexts: list[dict]) -> list[dict]:
  flags = []
  for row in rows:
    contract, v = _f(row["contract_target"]), _f(row["v_ego"])
    flags.append(_bool(row["long_active"]) and _finite(contract) and contract > 0. and _finite(v) and v < contract - DEFICIT_MPH / MPH)
  out = []
  for start, end in _episodes(rows, flags, DEFICIT_S, DEFICIT_GAP_S):
    window = rows[start:end + 1]
    ctx = contexts[start:end + 1]
    per_frame = [reasons(r, c) for r, c in zip(window, ctx, strict=True)]
    covered = sum(1 for rs in per_frame if rs)
    counts: dict[str, int] = {}
    for rs in per_frame:
      for r in rs:
        counts[r] = counts.get(r, 0) + 1
    model_frames = sum(1 for r in window if r["plan_source"] == "e2e")
    out.append({
      "segment": int(window[0]["segment"]), "seg_s": round(_f(window[0]["seg_s"]), 1), "t": _f(window[0]["t"]),
      "duration_s": round(_f(window[-1]["t"]) - _f(window[0]["t"]) + DT, 2),
      "contract_mph": round(mean(_f(r["contract_target"]) for r in window) * MPH, 1),
      "v_min_mph": round(min(_f(r["v_ego"]) for r in window) * MPH, 1),
      "v_mean_mph": round(mean(_f(r["v_ego"]) for r in window) * MPH, 1),
      "deficit_mean_mph": round(mean(_f(r["contract_target"]) - _f(r["v_ego"]) for r in window) * MPH, 1),
      "reason_fraction": round(covered / len(window), 3), "reasons": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
      "unexplained_s": round((len(window) - covered) * DT, 1),
      "explained": covered / len(window) >= EXPLAINED_FRACTION,
      "model_source_fraction": round(model_frames / len(window), 3),
      "model_controls_fraction": round(sum(1 for r in window if _bool(r["model_controls"])) / len(window), 3),
      "combined_reasons": _top(r["reason"] for r in window),
      "target_sources": _top(r["target_source"] for r in window),
    })
  return out


def _intervals(rows: list[dict], flags: list[bool], gap_s: float) -> list[dict]:
  out = []
  for start, end in _episodes(rows, flags, 0., gap_s):
    window = rows[start:end + 1]
    seconds = round(sum(1 for f in flags[start:end + 1] if f) * DT, 2)
    out.append({"segment": int(window[0]["segment"]), "seg_s": round(_f(window[0]["seg_s"]), 1), "t": _f(window[0]["t"]),
                "span_s": round(_f(window[-1]["t"]) - _f(window[0]["t"]) + DT, 2), "seconds": seconds,
                "over_deadline": seconds > DEFICIT_S, "v_min_mph": round(min(_f(r["v_ego"]) for r in window) * MPH, 1),
                "contract_mph": round(mean(_f(r["contract_target"]) for r in window) * MPH, 1)})
  return out


def deficit_intervals(rows: list[dict], contexts: list[dict]) -> dict:
  """The acceptance criterion itself: every contiguous interval of frames that are under the contract target by more
  than DEFICIT_MPH with longitudinal control active and no evidence-backed reason (unexplained), and the subset of
  those frames the planner's speed guard was not announcing (silent). A silent interval longer than DEFICIT_S is a
  violation: "zero unannounced > 3 mph deficits > 5 s". A row without a guard column counts as silent."""
  deficit = []
  for row in rows:
    contract, v = _f(row["contract_target"]), _f(row["v_ego"])
    deficit.append(_bool(row["long_active"]) and _finite(contract) and contract > 0. and _finite(v) and v < contract - DEFICIT_MPH / MPH)
  unexplained = [d and not reasons(r, c) for d, r, c in zip(deficit, rows, contexts, strict=True)]
  announced = [u and announced_by_guard(r) for u, r in zip(unexplained, rows, strict=True)]
  silent = [u and not a for u, a in zip(unexplained, announced, strict=True)]
  unexplained_iv = _intervals(rows, unexplained, UNEXPLAINED_RESET_S)
  silent_iv = _intervals(rows, silent, UNEXPLAINED_RESET_S)
  active = any(_bool(r["long_active"]) for r in rows)
  over = [iv for iv in silent_iv if iv["over_deadline"]]
  return {"deficit_seconds": round(sum(deficit) * DT, 2), "unexplained_seconds": round(sum(unexplained) * DT, 2),
          "announced_seconds": round(sum(announced) * DT, 2), "silent_seconds": round(sum(silent) * DT, 2),
          "unexplained_intervals": unexplained_iv, "silent_intervals": silent_iv,
          "longest_unexplained_s": max((iv["seconds"] for iv in unexplained_iv), default=0.),
          "longest_silent_s": max((iv["seconds"] for iv in silent_iv), default=0.),
          "silent_over_deadline": len(over), "deadline_s": DEFICIT_S,
          "status": FAIL if over else (PASS if active else INCONCLUSIVE),
          "status_reason": (f"{len(over)} silent interval(s) longer than {DEFICIT_S} s" if over
                            else ("no silent deficit longer than the deadline" if active else "no active longitudinal control: no evidence"))}


def announced_by_guard(row: dict) -> bool:
  """The guard acted on the deficit: its alert, the uncertain-stop episode it shows (the debounced `uncertain_active`
  the planner publishes since PR #51; rows from before it carry the raw flag only), or a recovery episode (cruise
  authority restored on fresh clearance, the plan's first response; a failed recovery turns into the alert)."""
  uncertain = row.get("guard_uncertain_active", row.get("guard_uncertain_stop", False))
  return _bool(row.get("guard_alert", False)) or _bool(uncertain) or _bool(row.get("guard_recovery", False))


def guard_reasons_from_inputs(row: dict, state: dict, engaged: bool) -> tuple[list[str], dict]:
  """The agreed #47 reasons for this frame, evaluated from the recorded guard inputs with the oracle's own counters
  (allowance, limit transition, saturation, the speed trend), independent of the reason list the guard published.
  `state` carries the counters between frames; returns (reasons, figures)."""
  v, a_final, a_ego = _f(row["v_ego"]), _f(row["a_target"]), _f(row.get("a_ego"))
  base = _f(row.get("guard_base_target"))
  target_ok = _finite(base) and base > 0. and _finite(v)
  deficit = base - v if target_ok else 0.
  speeds = state.setdefault("speeds", [])
  speeds.append(v)
  window = int(round(GUARD_PROGRESS_WINDOW_S / DT))
  if engaged or (target_ok and base > state.get("base_prev", 0.) + GUARD_TARGET_INCREASE_V):
    state["allowance"] = int(round(min(GUARD_ALLOWANCE_MAX_S, max(GUARD_ALLOWANCE_MIN_S, max(0., deficit) / GUARD_ALLOWANCE_RAMP_ACCEL)) / DT))
  elif _bool(row.get("guard_limit_cap", False)) and target_ok and base < state.get("base_prev", 0.) - GUARD_TARGET_INCREASE_V:
    state["limit_transition"] = int(round(GUARD_LIMIT_TRANSITION_S / DT))
  if not _bool(row.get("guard_limit_cap", False)):
    state["limit_transition"] = 0
  if target_ok:
    state["base_prev"] = base
  trend = v - speeds[-window - 1] if len(speeds) > window else 0.
  progress = a_final >= GUARD_PROGRESS_ACCEL or trend >= GUARD_PROGRESS_RATE * GUARD_PROGRESS_WINDOW_S
  saturated = a_final >= GUARD_PROGRESS_ACCEL and _finite(a_ego) and a_ego < a_final - GUARD_SATURATION_ACCEL
  state["saturation"] = state.get("saturation", 0) + 1 if saturated else 0
  reasons = []
  if _bool(row.get("standstill", False)) or v <= GUARD_CREEP_V:
    reasons.append("standstill")
  if _bool(row.get("guard_hold_stop", False)):
    reasons.append("hold")
  if _bool(row.get("gas", False)) or _bool(row.get("brake", False)) or _bool(row.get("guard_override", False)):
    reasons.append("driverAction")
  if _bool(row.get("guard_force_decel", False)):
    reasons.append("forcedSlowdown")
  if not _bool(row.get("guard_inputs_healthy", True)):
    reasons.append("degradedInputs")
  backing = str(row.get("guard_backing", "NONE"))
  model_in = _bool(row.get("guard_model_in", False))
  if (_bool(row.get("guard_lead_guard", False)) or _bool(row.get("guard_mpc_lead", False)) or _bool(row.get("guard_lead_stopped_close", False))
      or (model_in and backing == "LEAD")):
    reasons.append("leadConstraint")
  if (_f(row.get("curve_offset")) <= GUARD_CURVE_OFFSET_ACCEL or _bool(row.get("guard_curve_cap", False))
      or _f(row.get("guard_turn_accel_limit", float("inf"))) < GUARD_TURN_ACCEL_LIMIT):
    reasons.append("curveCap")
  if state.get("limit_transition", 0) > 0:
    reasons.append("limitTransition")
  if model_in and backing == "CONTROL":
    reasons.append("identifiedControl")
  if model_in and backing in GUARD_CREDIBLE_STOP:
    reasons.append("credibleStop")
  if state["saturation"] * DT >= GUARD_SATURATION_S:
    reasons.append("actuatorSaturation")
  if progress and state.get("allowance", 0) > 0:
    reasons.append("progressAllowance")
  elif _bool(row.get("guard_recovering_ramp", False)) and a_final >= 0.:
    reasons.append("boundedRecovery")
  state["limit_transition"] = max(0, state.get("limit_transition", 0) - 1)
  if "progressAllowance" in reasons:
    state["allowance"] = max(0, state.get("allowance", 0) - 1)
  return reasons, {"deficit": deficit, "in_deficit": deficit > GUARD_DEFICIT_V, "progress": progress,
                   "allowance_s": state.get("allowance", 0) * DT, "target_ok": target_ok}


def guard_timing(rows: list[dict], mode: str = "open") -> dict:
  """The acceptance criterion on the guard's own timeline: the deficit against the guard's effective base target, the
  agreed #47 reasons re-evaluated from the recorded inputs, announced = the guard's alert or its uncertain-stop
  event, silent = unexplained and not announced; a silent interval longer than DEFICIT_S fails. In open loop the
  actuator-saturation predicate compares the counterfactual command with the recorded a_ego, a replay artefact: a
  frame explained by saturation alone is inconclusive for the deficit there (neither silent nor explained). The
  per-frame agreement with the guard's published reasons is a diagnostic, not an input."""
  if not rows or not any("guard_base_target" in r and _finite(r.get("guard_base_target")) for r in rows):
    return {"status": INCONCLUSIVE, "status_reason": "no guard inputs recorded: the deficit criterion cannot be evaluated",
            "deficit_seconds": 0., "unexplained_seconds": 0., "announced_seconds": 0., "silent_seconds": 0., "inconclusive_seconds": 0.,
            "invalid_input_seconds": 0., "invalid_input_intervals": [],
            "longest_silent_s": 0., "silent_over_deadline": 0, "silent_intervals": [], "unexplained_intervals": [], "agreement": None,
            "deadline_s": DEFICIT_S}
  state: dict = {}
  prev_active = False
  deficit, unexplained, announced, silent, inconclusive, agree, invalid_input = [], [], [], [], [], [], []
  disagreements: dict[str, int] = {}
  for row in rows:
    active = _bool(row["long_active"])
    if not active:
      state = {}
      prev_active = False
      for flags in (deficit, unexplained, announced, silent, inconclusive, invalid_input):
        flags.append(False)
      continue
    reasons, fig = guard_reasons_from_inputs(row, state, engaged=not prev_active)
    prev_active = True
    if not fig["target_ok"]:
      # no evaluable guard base target on an active frame: the deficit cannot be judged here
      invalid_input.append(True)
      for flags in (deficit, unexplained, announced, silent, inconclusive):
        flags.append(False)
      continue
    invalid_input.append(False)
    published = {x for x in str(row.get("guard_reasons", "")).split(",") if x}
    agree.append(set(reasons) == published)
    for x in set(reasons) ^ published:
      disagreements[x] = disagreements.get(x, 0) + 1
    in_deficit = fig["in_deficit"]
    sat_only = in_deficit and mode == "open" and reasons and all(x == "actuatorSaturation" for x in reasons)
    is_unexplained = in_deficit and not reasons
    is_announced = is_unexplained and announced_by_guard(row)
    deficit.append(in_deficit)
    inconclusive.append(bool(sat_only))
    unexplained.append(is_unexplained)
    announced.append(is_announced)
    silent.append(is_unexplained and not is_announced)
  unexplained_iv = _intervals(rows, unexplained, UNEXPLAINED_RESET_S)
  silent_iv = _intervals(rows, silent, UNEXPLAINED_RESET_S)
  over = [iv for iv in silent_iv if iv["over_deadline"]]
  active_any = any(_bool(r["long_active"]) for r in rows)
  out = {"deficit_seconds": round(sum(deficit) * DT, 2), "unexplained_seconds": round(sum(unexplained) * DT, 2),
         "announced_seconds": round(sum(announced) * DT, 2), "silent_seconds": round(sum(silent) * DT, 2),
         "inconclusive_seconds": round(sum(inconclusive) * DT, 2), "invalid_input_seconds": round(sum(invalid_input) * DT, 2),
         "invalid_input_intervals": _intervals(rows, invalid_input, UNEXPLAINED_RESET_S),
         "unexplained_intervals": unexplained_iv, "silent_intervals": silent_iv,
         "longest_silent_s": max((iv["seconds"] for iv in silent_iv), default=0.), "silent_over_deadline": len(over), "deadline_s": DEFICIT_S,
         "agreement": {"frames": len(agree), "fraction": round(sum(agree) / len(agree), 4) if agree else None,
                       "disagreements_by_reason": dict(sorted(disagreements.items(), key=lambda kv: -kv[1]))},
         "saturation_note": ("open loop: frames explained by actuator saturation alone are inconclusive (the command is counterfactual, "
                             + "a_ego is recorded)") if mode == "open" else None}
  if over:
    out["status"], out["status_reason"] = FAIL, f"{len(over)} silent interval(s) longer than {DEFICIT_S} s against the guard's base target"
  elif not active_any:
    out["status"], out["status_reason"] = INCONCLUSIVE, "no active longitudinal control: no evidence"
  elif out["invalid_input_seconds"] > 0:
    out["status"], out["status_reason"] = INCONCLUSIVE, (f"no silent deficit over the deadline, but {out['invalid_input_seconds']} s of active frames "
                                                        + "carry no evaluable guard base target")
  elif out["inconclusive_seconds"] > 0 and mode == "open":
    out["status"], out["status_reason"] = INCONCLUSIVE, (f"no silent deficit over the deadline, but {out['inconclusive_seconds']} s explained by "
                                                        + "actuator saturation alone cannot be judged in open loop")
  else:
    out["status"], out["status_reason"] = PASS, "no silent deficit longer than the deadline against the guard's base target"
  return out


def _top(values, n: int = 3) -> dict[str, float]:
  counts: dict[str, int] = {}
  total = 0
  for value in values:
    counts[str(value)] = counts.get(str(value), 0) + 1
    total += 1
  return {k: round(v / total, 3) for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:n]} if total else {}


def tracking(rows: list[dict], contexts: list[dict], run: dict | None = None) -> dict:
  errors = []
  for row, ctx in zip(rows, contexts, strict=True):
    contract, v = _f(row["contract_target"]), _f(row["v_ego"])
    if not (ctx["settled"] and _finite(contract) and contract > 0. and _finite(v)):
      continue
    if reasons(row, ctx):
      continue
    errors.append((contract - v) * MPH)
  out = {"frames": len(errors), "seconds": round(len(errors) * DT, 1),
         "mean_mph": round(mean(errors), 2) if errors else None, "median_mph": round(median(errors), 2) if errors else None,
         "p95_mph": round(_p(errors, 0.95), 2) if errors else None, "max_mph": round(max(errors), 2) if errors else None,
         "within_band_fraction": round(sum(1 for e in errors if abs(e) <= TRACK_BAND_MPH) / len(errors), 3) if errors else None,
         "under_3mph_fraction": round(sum(1 for e in errors if e > DEFICIT_MPH) / len(errors), 3) if errors else None}
  if run and run.get("mode", "open") == "open" and run.get("overrides"):
    out["status"], out["status_reason"] = NOT_APPLICABLE, ("open loop with another configuration: the speed is the recording's, not this "
                                                           + "configuration's (judge tracking in closed loop)")
  elif out["seconds"] < TRACK_MIN_S:
    out["status"], out["status_reason"] = INCONCLUSIVE, f"only {out['seconds']} s of settled, healthy, no-reason frames: no tracking evidence"
  elif out["within_band_fraction"] < TRACK_PASS_FRACTION or abs(out["mean_mph"]) > TRACK_BAND_MPH:
    out["status"], out["status_reason"] = FAIL, (f"within +/-{TRACK_BAND_MPH} mph on {out['within_band_fraction']} of {out['seconds']} s "
                                                 + f"(mean {out['mean_mph']} mph)")
  else:
    out["status"], out["status_reason"] = PASS, f"within +/-{TRACK_BAND_MPH} mph on {out['within_band_fraction']} of {out['seconds']} s"
  return out


def sign_raise_summary(rows: list[dict]) -> dict:
  """The build-6 sign-confirmed raise over the run (frames.csv columns sign_*, camera*): confirmation frames, frames with the
  cruise candidate above the driver's selection, the largest raise, the hold and cancel events, and the camera the planner saw."""
  if not rows or "sign_confirmed" not in rows[0]:
    return {"present": False}
  confirmed = [r for r in rows if _bool(r["sign_confirmed"])]
  above = [r for r in rows if _bool(r["sign_raise"])]
  cruise_above = [r for r in rows if _finite(_f(r["t_cruise"])) and _finite(_f(r["v_cruise"])) and _f(r["t_cruise"]) > _f(r["v_cruise"]) + 0.3]
  raises = [(_f(r["v_target"]) - _f(r["v_cruise"])) * MPH for r in above if _finite(_f(r["v_target"])) and _finite(_f(r["v_cruise"]))]
  events = Counter(str(r["sign_event"]) for r in rows if str(r["sign_event"]) not in ("", "hold"))
  cancels = {k.split(":", 1)[1]: v for k, v in events.items() if k.startswith("cancel:")}
  camera_valid = sum(1 for r in rows if _finite(_f(r["camera"])) and _f(r["camera"]) > 0.)
  camera_fault = sum(1 for r in rows if _bool(r["camera_fault"]))
  readings = Counter(round(_f(r["camera"]) * MPH) for r in rows if _finite(_f(r["camera"])) and _f(r["camera"]) > 0.)
  agreement_frames = sum(1 for r in rows if _finite(_f(r["camera"])) and _f(r["camera"]) > 0. and _finite(_f(r["limit"]))
                         and abs(_f(r["camera"]) - _f(r["limit"])) <= 1e-4)
  return {"present": True, "confirmed_frames": len(confirmed), "confirmed_seconds": round(len(confirmed) * DT, 1),
          "raise_frames": len(above), "cruise_above_selection_frames": len(cruise_above),
          "max_raise_mph": round(max(raises), 1) if raises else 0.,
          "confirmations": events.get("confirm", 0), "lapse_frames": events.get("lapse", 0), "rearms": events.get("rearm", 0),
          "cancels": cancels, "camera_valid_frames": camera_valid, "camera_fault_frames": camera_fault,
          "camera_readings_mph": {str(k): v for k, v in sorted(readings.items())}, "camera_map_agreement_frames": agreement_frames,
          "segments_with_confirmation": sorted({int(r["segment"]) for r in confirmed})}


def contract_check(rows: list[dict]) -> dict:
  """Assist-on frames against the contract target. Assist off on every active frame is not applicable; an Assist-on
  frame whose target or contract is not a number is missing evidence (inconclusive), never a pass."""
  checked = violations = assist_frames = invalid = 0
  worst = 0.
  by_segment: dict[str, dict] = {}
  for row in rows:
    if row["contract_state"] in ("assist_off", "disengaged") or not _bool(row["long_active"]):
      continue
    assist_frames += 1
    contract, target = _f(row["contract_target"]), _f(row["v_target"])
    if not (_finite(contract) and _finite(target)):
      invalid += 1
      continue
    checked += 1
    if target > contract + 0.3:
      violations += 1
      excess = (target - contract) * MPH
      worst = max(worst, excess)
      seg = by_segment.setdefault(str(row["segment"]), {"frames": 0, "first_seg_s": round(_f(row["seg_s"]), 1), "worst_excess_mph": 0.,
                                                           "states": {}})
      seg["frames"] += 1
      seg["worst_excess_mph"] = round(max(seg["worst_excess_mph"], excess), 1)
      key = f"{row['contract_state']}/{row.get('sla_state', '')}"
      seg["states"][key] = seg["states"].get(key, 0) + 1
  out = {"frames_checked": checked, "assist_frames": assist_frames, "invalid_frames": invalid, "violations": violations,
         "worst_excess_mph": round(worst, 1), "states": _top((r["contract_state"] for r in rows), 6), "violations_by_segment": by_segment}
  if violations:
    out["status"], out["status_reason"] = FAIL, f"{violations} frame(s) above the contract target"
  elif assist_frames == 0:
    out["status"], out["status_reason"] = NOT_APPLICABLE, "Assist off on every active frame: the contract is the selection"
  elif invalid:
    out["status"], out["status_reason"] = INCONCLUSIVE, f"{invalid} of {assist_frames} Assist-on frame(s) carry no evaluable target"
  else:
    out["status"], out["status_reason"] = PASS, f"no frame above the contract target on {checked} Assist-on frames"
  return out


def stops(rows: list[dict], controls: list[dict] | None) -> dict:
  recorded = []
  moving = False
  for i, row in enumerate(rows):
    v_rec = _f(row["v_rec"])
    if v_rec >= MOVING_V:
      moving = True
    elif moving and v_rec < STOP_V:
      moving = False
      window = rows[max(0, i - int(15. / DT)):i + 1]
      active = [r for r in window if _bool(r["long_active"]) and not _bool(r["gas"]) and not _bool(r["brake"])]
      recorded.append({"segment": int(row["segment"]), "seg_s": round(_f(row["seg_s"]), 1),
                       "driver_only": not active or _bool(row["brake"]),
                       "run_should_stop": any(_bool(r["should_stop"]) for r in active[-40:]),
                       "rec_should_stop": any(_bool(r["rec_should_stop"]) for r in active[-40:]),
                       "run_min_v_mph": round(min(_f(r["v_ego"]) for r in window) * MPH, 1),
                       "hold": any(_bool(r["hold_stop"]) for r in window)})
      # the standstill that follows: while the recording stood (and the run was in charge), did the run ask to go?
      j = i
      while j + 1 < len(rows) and _f(rows[j + 1]["v_rec"]) < STOP_V:
        j += 1
      # a departure is only judged against a stop the recording was holding (its planner asked to stop while standing):
      # a brief standstill in traffic that the recorded planner itself left is not a held stop
      standing = [r for r in rows[i:j + 1] if _bool(r["long_active"]) and not _bool(r["gas"]) and not _bool(r["brake"])]
      held = [r for r in standing if _bool(r["rec_should_stop"])]
      going = [not _bool(r["should_stop"]) and _f(r["a_target"]) > DEPARTURE_ACCEL for r in held]
      departure_s = max((e - b + 1 for b, e in _episodes(held, going, 0., DT * 1.5)), default=0) * DT if held else 0.
      recorded[-1].update({"standstill_s": round((j - i + 1) * DT, 1), "held_s": round(len(held) * DT, 1), "run_departure_s": round(departure_s, 2),
                           "early_departure": departure_s >= DEPARTURE_MIN_S})
  labelled = []
  uncovered = []
  for control in controls or []:
    window = [r for r in rows if int(r["segment"]) == control["segment"] and abs(_f(r["seg_s"]) - control["seg_s"]) <= CONTROL_WINDOW_S
              and str(r["route"]).startswith(control["route"])]
    if not window:
      uncovered.append(control)
      continue
    autonomous = [r for r in window if _bool(r["long_active"]) and not _bool(r["gas"]) and not _bool(r["brake"])]
    labelled.append({**control, "frames": len(window), "autonomous": bool(autonomous),
                     "run_should_stop": any(_bool(r["should_stop"]) for r in autonomous),
                     "rec_should_stop": any(_bool(r["rec_should_stop"]) for r in autonomous),
                     "run_min_v_mph": round(min(_f(r["v_ego"]) for r in window) * MPH, 1),
                     "rec_min_v_mph": round(min(_f(r["v_rec"]) for r in window) * MPH, 1),
                     "evidence": _top((r["evidence"] for r in window), 2)})
  # every recorded autonomous stop counts, labelled or not: the recording asked to stop and the run did not
  autonomous_stops = [st for st in recorded if not st["driver_only"]]
  missed = [st for st in autonomous_stops if st["rec_should_stop"] and not st["run_should_stop"]]
  missed_labelled = [c for c in labelled if c["expected"] == "stop" and c["autonomous"] and c["rec_should_stop"] and not c["run_should_stop"]]
  # a labelled miss at a recorded stop is the same miss; a labelled miss with no recorded standstill is its own
  missed_labelled_only = [c for c in missed_labelled
                          if not any(st["segment"] == c["segment"] and abs(st["seg_s"] - c["seg_s"]) <= CONTROL_WINDOW_S for st in missed)]
  # every supplied label must be evaluable: frames in its window and the run in charge on some of them
  unevaluable = [c for c in labelled if not c["autonomous"]]
  # departures while the recording still stood: at a labelled light a premature green departure, at a labelled sign an
  # unauthorized departure, elsewhere an early departure; all three fail
  departures = {"premature_green": 0, "unauthorized_sign": 0, "early_departure": 0}
  for st in autonomous_stops:
    if not st.get("early_departure"):
      continue
    label = next((c for c in labelled if c["segment"] == st["segment"] and abs(c["seg_s"] - st["seg_s"]) <= CONTROL_WINDOW_S), None)
    kind = str(label.get("kind", "")).lower() if label else ""
    key = "premature_green" if "light" in kind or "signal" in kind else ("unauthorized_sign" if "sign" in kind or "stop" in kind else "early_departure")
    departures[key] += 1
    st["departure_kind"] = key
  failures = len(missed) + len(missed_labelled_only) + sum(departures.values())
  if failures:
    status, reason = FAIL, (f"{len(missed)} newly missed recorded stop(s), {len(missed_labelled_only)} newly missed labelled stop(s), "
                            + f"{sum(departures.values())} departure(s) while the recording stood")
  elif uncovered or unevaluable:
    status, reason = INCONCLUSIVE, (f"{len(uncovered)} labelled control(s) have no frames in this run, "
                                    + f"{len(unevaluable)} have no frame with the run in charge")
  elif not any(st["rec_should_stop"] for st in autonomous_stops):
    status, reason = INCONCLUSIVE, "no recorded autonomous stop the recording held: no stop evidence"
  else:
    status, reason = PASS, f"{len(autonomous_stops)} recorded autonomous stop(s), none newly missed, no early departure"
  return {"recorded_stops": recorded, "labelled": labelled, "uncovered_labels": [dict(c) for c in uncovered],
          "unevaluable_labels": [dict(c) for c in unevaluable],
          "newly_missed": len(missed), "newly_missed_labelled": len(missed_labelled), "newly_missed_labelled_only": len(missed_labelled_only),
          "departures": departures,
          "recorded_count": len(recorded), "autonomous_count": len(autonomous_stops),
          "run_requested_at_recorded": sum(1 for st in autonomous_stops if st["run_should_stop"]),
          "rec_requested_at_recorded": sum(1 for st in autonomous_stops if st["rec_should_stop"]),
          "status": status, "status_reason": reason}


LEAD_KEYS = (("lead", "lead_d", "lead_v"), ("lead2", "lead2_d", "lead2_v"))


def closing_lead_source(row: dict) -> tuple[str, float, float] | None:
  """(source key, gap, lead speed) of the closing radar lead with the smaller time to collision, over leadOne and
  leadTwo."""
  v = _f(row["v_ego"])
  best = None
  for present, gap_key, v_key in LEAD_KEYS:
    if not _bool(row.get(present, False)):
      continue
    gap, lead_v = _f(row.get(gap_key)), _f(row.get(v_key))
    if not (_finite(gap) and _finite(lead_v) and 0. <= gap <= LEAD_MAX_GAP_M and v - lead_v > LEAD_CLOSING_V):
      continue
    ttc = gap / (v - lead_v)
    if best is None or ttc < best[0]:
      best = (ttc, present, gap, lead_v)
  return None if best is None else (best[1], best[2], best[3])


def closing_lead(row: dict) -> tuple[float, float] | None:
  """(gap, lead speed) of the closing radar lead with the smaller time to collision, over leadOne and leadTwo."""
  best = closing_lead_source(row)
  return None if best is None else (best[1], best[2])


def lead_observed(row: dict) -> str:
  """What the frame holds about its leads: "unevaluable" when any flagged lead lacks finite, non-negative range or
  finite speed (a second, well-measured lead never stands in for the one with no geometry), else "closing" (an
  evaluable lead within LEAD_MAX_GAP_M is closing), "observed" (every flagged lead has geometry, none closing) or
  "none" (no lead flagged)."""
  flagged = False
  for present, gap_key, v_key in LEAD_KEYS:
    if _bool(row.get(present, False)):
      flagged = True
      gap, lead_v = _f(row.get(gap_key)), _f(row.get(v_key))
      if not (_finite(gap) and _finite(lead_v) and gap >= 0.):
        return "unevaluable"
  if not flagged:
    return "none"
  return "closing" if closing_lead(row) is not None else "observed"


def scene_valid(row: dict, mode: str = "open") -> bool | None:
  """Closed loop: True while the plant is within the documented bounds of the recorded position and speed on this
  frame, False beyond them, None when the frame carries no position or recorded-speed evidence (unknown: not judged).
  Open loop: None, the geometry is the recording's own."""
  if mode == "open":
    return None
  if not _finite(row.get("x_sim")) or not _finite(row.get("x_rec")) or not _finite(row.get("v_rec")) or not _finite(row.get("v_ego")):
    return None
  divergence = abs(_f(row["x_sim"]) - _f(row["x_rec"]))
  bound = POS_DIVERGENCE_M
  gap_rec = _f(row.get("lead_d_rec"))
  if (_bool(row.get("lead", False)) or _bool(row.get("lead_crossed", False))) and _finite(gap_rec) and gap_rec > 0.:
    bound = min(bound, 0.5 * gap_rec)  # a recorded lead's geometry is only meaningful while the position error is small against its gap
  return (divergence <= bound and abs(_f(row["v_ego"]) - _f(row["v_rec"])) * MPH <= SPEED_DIVERGENCE_MPH
          and not _bool(row.get("lead_scene_invalid", False)))


def _drift(row: dict) -> float | None:
  """Closed loop: the plant's signed position error against the recording on this frame (x_sim - x_rec), None without it."""
  return _f(row["x_sim"]) - _f(row["x_rec"]) if _finite(row.get("x_sim")) and _finite(row.get("x_rec")) else None


def _speed_drift_mph(row: dict) -> float | None:
  return (_f(row["v_ego"]) - _f(row["v_rec"])) * MPH if _finite(row.get("v_ego")) and _finite(row.get("v_rec")) else None


def _slot_id(row: dict, slot: str) -> int:
  """The radar track identity carried by a lead slot (radarState leadOne/leadTwo radarTrackId): -1 when the lead is
  model-only or the frames predate the field (no object identity)."""
  v = _f(row.get(slot + "_id"))
  return int(v) if _finite(v) else -1


def _slot_geometry(row: dict, slot: str) -> tuple[float, float] | None:
  """(gap, lead speed) of a flagged slot with finite, non-negative range and finite speed, at any range, else None."""
  gap, lead_v = _f(row.get(slot + "_d")), _f(row.get(slot + "_v"))
  return (gap, lead_v) if _finite(gap) and _finite(lead_v) and gap >= 0. else None


def participant_lookup(row: dict, part: dict) -> tuple:
  """Where one baseline participant is on a frame of this run, for the encounter figures of the report (the acceptance
  does not rest on it: the frame ledger, lead_account, accounts for every reading of both runs). A participant with a
  radar identity is looked up by that identity in either slot (a slot change does not lose it; the same object may fill
  both slots, and the closest reading is taken); one without identity (model-only lead, radarTrackId -1) is looked up in
  its slot, which must still carry no identity. Returns ("ok", gap, lead_v), ("unevaluable",) when found without finite
  geometry, ("ambiguous",) when the identity cannot be settled (the slot now carries a real identity, or the identity is
  not seen but an identity-less lead is), or ("missing",)."""
  slots = [k[0] for k in LEAD_KEYS]
  if part["id"] >= 0:
    anonymous, found = False, []
    for slot in slots:
      if not _bool(row.get(slot, False)):
        continue
      sid = _slot_id(row, slot)
      if sid == part["id"]:
        found.append(_slot_geometry(row, slot))
      elif sid < 0:
        anonymous = True
    if not found:
      return ("ambiguous",) if anonymous else ("missing",)
    if any(g is None for g in found):
      return ("unevaluable",)
    return ("ok", *min(found))
  slot = part["slot"]
  if not _bool(row.get(slot, False)):
    return ("missing",)
  if _slot_id(row, slot) >= 0:
    return ("ambiguous",)
  geo = _slot_geometry(row, slot)
  return ("ok", *geo) if geo is not None else ("unevaluable",)


def _participant_label(part: dict) -> str:
  """`id N` for a radar track; the slot for an identity-less lead, with the run number when that slot closed in more than once."""
  if part["id"] >= 0:
    return f"id {part['id']}"
  key = str(part.get("key") or "")
  return part["slot"] + (key[key.index("#"):] if "#" in key else "")


def detect_participants(window: list[dict]) -> list[dict]:
  """Every lead that took part in an encounter window, each with its relevant interval: from its first frame with
  finite geometry, at any range and closing or not, to the last frame it is present (identity-keyed: in either slot;
  identity-less: the contiguous run of that slot without identity). These organise the encounter's figures in the
  report; the frame ledger establishes the coverage."""
  parts: dict[str, dict] = {}
  open_runs: dict[str, dict | None] = {k[0]: None for k in LEAD_KEYS}  # identity-less runs per slot, keyed when they close
  for r in window:
    t = _f(r["t"])
    for present, _g, _v in LEAD_KEYS:
      slot = present
      if not _bool(r.get(present, False)):
        open_runs[slot] = None
        continue
      sid = _slot_id(r, slot)
      geo = _slot_geometry(r, slot)
      seen = geo is not None
      if sid >= 0:
        open_runs[slot] = None
        key = f"id:{sid}"
        if key in parts:
          parts[key]["t_to"] = t
        elif seen:
          parts[key] = {"key": key, "id": sid, "slot": slot, "t_from": t, "t_to": t}
        continue
      run = open_runs[slot]
      if run is None:
        run = open_runs[slot] = {"key": None, "id": -1, "slot": slot, "t_from": None, "t_to": t}
      run["t_to"] = t
      if run["key"] is None and seen:
        run["t_from"] = t
        earlier = sum(1 for k in parts if k == f"slot:{slot}" or k.startswith(f"slot:{slot}#"))
        run["key"] = f"slot:{slot}" + (f"#{earlier + 1}" if earlier else "")
        parts[run["key"]] = run
  return sorted(parts.values(), key=lambda p: (p["t_from"], p["key"]))


def measure_participant(window: list[dict], part: dict, t_until: float | None = None, with_profile: bool = False) -> dict:
  """One participant's figures over its interval within the window (up to t_until when judged on a prefix), for the
  report: its minimum gap over every evaluable frame (closing or not, at any range), the time headway and closure
  speed there, its minimum TTC over its closing frames, and how often it was evaluable, unevaluable, missing or
  ambiguous. This run's own detection (no `observed` yet) records its observed log times."""
  lo, hi = _f(part["t_from"]) - DT / 2, _f(part["t_to"]) + DT / 2
  frames = [r for r in window if lo <= _f(r["t"]) <= hi and (t_until is None or _f(r["t"]) < t_until)]
  gaps, ttcs, profile, observed = [], [], [], []
  ok = unevaluable = missing = ambiguous = 0
  t_min_gap = headway = closure = None
  for r in frames:
    found = participant_lookup(r, part)
    if found[0] != "ok":
      unevaluable += found[0] == "unevaluable"
      missing += found[0] == "missing"
      ambiguous += found[0] == "ambiguous"
      continue
    ok += 1
    observed.append(_f(r["t"]))
    gap, lead_v = found[1], found[2]
    v = _f(r["v_ego"])
    if not gaps or gap < min(gaps):
      t_min_gap, headway, closure = _f(r["t"]), (gap / v if v > 1e-6 else None), v - lead_v
    gaps.append(gap)
    ttc = gap / (v - lead_v) if v - lead_v > LEAD_CLOSING_V else None
    if ttc is not None:
      ttcs.append(ttc)
    if with_profile:
      profile.append([_f(r["t"]), gap, ttc, gap / v if v > 1e-6 else None, v - lead_v])  # exact: evidence, not a report field
  out = {"key": part["key"], "id": part["id"], "slot": part["slot"], "label": _participant_label(part), "t_from": part["t_from"], "t_to": part["t_to"],
         "frames": len(frames), "evaluable_frames": ok, "unevaluable_frames": unevaluable, "missing_frames": missing, "ambiguous_frames": ambiguous,
         "closing_frames": len(ttcs), "measured_frames": len(gaps),
         "t_min_gap": t_min_gap, "min_gap_m": min(gaps) if gaps else None,
         "min_headway_s": headway, "closure_mps": closure, "min_ttc_s": min(ttcs) if ttcs else None}
  if with_profile:
    out["profile"] = profile
    out["observed"] = observed
  return out


def _participant_judged_figures(part: dict, t_until: float | None) -> dict:
  """A baseline participant's own figures over the span this run could judge, from its per-frame profile."""
  rows = [p for p in (part.get("profile") or []) if t_until is None or p[0] < t_until]
  at_min = min(rows, key=lambda p: p[1], default=None)
  ttcs = [p[2] for p in rows if p[2] is not None]
  return {"min_gap_m": at_min[1] if at_min else None, "min_ttc_s": min(ttcs) if ttcs else None,
          "min_headway_s": at_min[3] if at_min else None, "closure_mps": at_min[4] if at_min else None, "closing_frames": len(ttcs),
          "measured_frames": len(rows)}


# ---- the frame ledger: the acceptance mechanism for lead safety -------------------------------------------------------

LEDGER_FORMAT = "t|v_ego|long_active|scene|drift_m|speed_drift_mph|observations(slot:id:gap:lead_v;...) exact"  # floats at full precision


def _obs_key(slot: str, sid: int) -> str:
  """An object's key: its radar identity (in whichever slot), or its slot when it has none (model-only lead)."""
  return f"id:{sid}" if sid >= 0 else f"slot:{slot}"


def _key_label(key: str) -> str:
  return key.replace("id:", "id ").replace("slot:", "")


def _frame_observations(row: dict) -> list[tuple[str, int, tuple[float, float] | None]]:
  """(slot, radar identity, geometry or None) for every flagged lead slot of a frame, finite or not."""
  return [(slot, _slot_id(row, slot), _slot_geometry(row, slot)) for slot, _g, _v in LEAD_KEYS if _bool(row.get(slot, False))]


def _frame_record(row: dict, mode: str) -> dict:
  v = _f(row["v_ego"])
  scene = scene_valid(row, mode)
  if mode == "open" and _bool(row.get("lead_scene_invalid", False)):
    scene = False
  return {"t": _f(row["t"]), "v": v if _finite(v) else None, "active": _bool(row["long_active"]), "scene": scene,
          "drift": _drift(row), "dv": _speed_drift_mph(row), "obs": _frame_observations(row)}


def lead_ledger(rows: list[dict], mode: str = "open") -> dict:
  """This run's per-frame lead ledger, kept in its metrics so a later run can be accounted for against it frame by frame
  (lead_account): on every frame the log time, the ego speed, whether the planner was in charge, the scene validity
  (closed loop; open loop only an explicitly invalid scene), the plant's position and speed drift against the recording,
  and every flagged lead slot with its radar identity and geometry, finite or not. One string per row (LEDGER_FORMAT), every
  number at full precision (repr round-trips a float exactly), the log time exact: nothing is rounded or merged."""
  frames = []
  for r in rows:
    f = _frame_record(r, mode)
    obs = ";".join(f"{slot}:{sid}:{'' if geo is None else repr(geo[0])}:{'' if geo is None else repr(geo[1])}" for slot, sid, geo in f["obs"])
    frames.append("|".join([repr(f["t"]), "" if f["v"] is None else repr(f["v"]), "1" if f["active"] else "0",
                            "" if f["scene"] is None else ("1" if f["scene"] else "0"),
                            "" if f["drift"] is None else repr(f["drift"]), "" if f["dv"] is None else repr(f["dv"]), obs]))
  assert len(frames) == len(rows), "one ledger frame per row"
  return {"format": LEDGER_FORMAT, "frames": frames}


def _decode_ledger(ledger: dict) -> list[dict]:
  """The baseline's frame records, one per ledger line, at full precision (a repeated log time stays a separate record)."""
  out = []
  for line in ledger.get("frames") or []:
    t, v, active, scene, drift, dv, obs = line.split("|")
    readings = []
    for item in obs.split(";") if obs else []:
      slot, sid, gap, lead_v = item.split(":")
      readings.append((slot, int(sid), (float(gap), float(lead_v)) if gap != "" and lead_v != "" else None))
    out.append({"t": float(t), "v": float(v) if v else None, "active": active == "1", "scene": None if scene == "" else scene == "1",
                "drift": float(drift) if drift else None, "dv": float(dv) if dv else None, "obs": readings})
  return out


def _group_readings(obs: list) -> dict[str, list]:
  grouped: dict[str, list] = {}
  for slot, sid, geo in obs:
    grouped.setdefault(_obs_key(slot, sid), []).append(geo)
  return grouped


def gap_relevance_floor(v: float) -> float:
  """A gap reading under this on a frame with ego speed v is within the gap verdict's scope (exact: no rounding)."""
  return max(GAP_RELEVANT_MIN_M, GAP_RELEVANT_HEADWAY_S * v)


def _worst_reading(fig: dict, readings: list, v: float, t: float) -> None:
  """Fold one frame's readings of one object into its figures: the worst gap over the readings, the worst gap over the
  readings under the gap relevance floor on this frame (the gap verdict's scope), the worst TTC over the closing ones (a
  reading that is not closing has no TTC)."""
  gap = min(g for g, _lv in readings)
  ttcs = [g / (v - lv) for g, lv in readings if v - lv > LEAD_CLOSING_V]
  if fig["min_gap_m"] is None or gap < fig["min_gap_m"]:
    fig["min_gap_m"], fig["t_min_gap"] = gap, t
  relevant = [g for g, _lv in readings if g < gap_relevance_floor(v)]
  if relevant and (fig["min_relevant_gap_m"] is None or min(relevant) < fig["min_relevant_gap_m"]):
    fig["min_relevant_gap_m"], fig["t_min_relevant_gap"] = min(relevant), t
  if ttcs:
    fig["closing_frames"] += 1
    if fig["min_ttc_s"] is None or min(ttcs) < fig["min_ttc_s"]:
      fig["min_ttc_s"], fig["t_min_ttc"] = min(ttcs), t


def _figures() -> dict:
  return {"min_gap_m": None, "t_min_gap": None, "min_relevant_gap_m": None, "t_min_relevant_gap": None, "min_ttc_s": None, "t_min_ttc": None,
          "closing_frames": 0}


def _track_adequacy(track: dict, judged: list[float]) -> dict:
  """Whether the baseline's own evidence of a track is acceptance evidence, over the judged frames of its span: no run of
  judged frames longer than LEAD_BASELINE_GAP_FRAMES on which the baseline did not observe it with finite geometry, at
  least LEAD_BASELINE_COVERAGE_PCT of them observed, and, when the baseline closed on it at all, every judged frame of the
  closest-approach tail (the LEAD_TAIL_S before its minimum gap, within its span) observed. Frame counts, compared as
  integers. Shared dropouts beyond that are a same-input diagnostic, never acceptance evidence."""
  span = [t for t in judged if track["t_from"] - DT / 2 <= t <= track["t_to"] + DT / 2]
  seen = track["_evaluable"]
  observed = [t for t in span if t in seen]
  longest = run = 0
  for t in span:
    run = 0 if t in seen else run + 1
    longest = max(longest, run)
  tmg = track["baseline"]["t_min_gap"]
  tail = ([t for t in span if tmg - LEAD_TAIL_S - DT / 2 <= t <= tmg + DT / 2] if tmg is not None and track["baseline"]["closing_frames"] else None)
  tail_observed = sum(1 for t in tail if t in seen) if tail else None
  tail_expected = len(tail) if tail else None
  adequate = (bool(span) and longest <= LEAD_BASELINE_GAP_FRAMES and 100 * len(observed) >= LEAD_BASELINE_COVERAGE_PCT * len(span)
              and (tail is None or tail_observed >= tail_expected))
  return {"adequate": adequate, "observed_frames": len(observed), "interval_frames": len(span), "longest_gap_s": round(longest * DT, 2),
          "tail_observed": tail_observed, "tail_expected": tail_expected}


def _by_time(records: list[dict]) -> dict[float, list[dict]]:
  """Frame records by their exact log time; a log time that repeats within a run keeps every record (never overwritten)."""
  out: dict[float, list[dict]] = {}
  for f in records:
    out.setdefault(f["t"], []).append(f)
  return out


def _finite_readings(readings: list) -> tuple[list, int]:
  """(the readings with finite geometry, how many had none): every finite reading is measured on its own, an invalid one
  is recorded apart and never hides a finite one."""
  finite = [g for g in readings if g is not None]
  return finite, len(readings) - len(finite)


def lead_account(rows: list[dict], ledger: dict, mode: str = "open") -> dict:
  """The frame-by-frame account of this run against the baseline's ledger: the acceptance mechanism for lead safety.

  Both sides are lossless: the baseline's ledger carries its frames at full precision (LEDGER_FORMAT) and this run's
  frames are read from its rows the same way, so identical inputs classify identically. A frame is its exact log time;
  a log time that repeats within either run is an ambiguous frame (repeated_time), never a silent overwrite, and every
  observation on it is not accounted for. Every frame of either timeline is classified: judged when both runs have it
  with the planner in charge and a finite ego speed (closed loop: both scenes valid and the two plants within
  HISTORY_DIVERGENCE_M / HISTORY_SPEED_DIVERGENCE_MPH of each other); idle when the planner was in charge in neither;
  otherwise not judged, for the reason recorded (the planner in charge in one run only, ego speed missing, scene invalid
  or unknown, histories parted, frame missing from this run, frame the baseline does not have, repeated log time), and
  every observation on such a frame is not accounted for.

  On every judged frame every flagged observation of BOTH runs, in any slot, at any range, finite or not, must be
  accounted for. An object is its radar identity (one identity in both slots is one object with two readings, the worst
  of which counts) or its slot when it has none (model-only lead); geometry proximity never merges distinct identities.
  Every reading with finite geometry is measured on its own; a reading without is recorded apart as unaccounted and
  never hides a finite reading of the same object on the same frame (neither a hazard of this run nor a minimum of the
  baseline). The baseline's objects are grouped into tracks (one identity, sightings at most LEAD_TRACK_GAP_S apart).
  This run's reading of an object on a frame the baseline observed it on is paired and compared through its track: the
  worst gap and the worst TTC over all readings on all judged frames of the track, against the baseline's own; a reading
  on a frame of the track the baseline has no finite evidence for is measured through the track but cannot be compared
  (unpaired); a reading of an object the baseline has no track for is unmatched and measured against the baseline's
  worst figures over the whole run. Not accounted for, so at best INCONCLUSIVE: a reading without finite geometry in
  either run, an object of the baseline this run does not observe (missing, or ambiguous when its slot carries another
  identity), and every unpaired or unmatched reading. A regression is a FAIL whatever else is unaccounted for: a track's
  or the unmatched readings' worst gap among this run's readings under the gap relevance floor of their frame
  (max(GAP_RELEVANT_MIN_M, GAP_RELEVANT_HEADWAY_S x ego speed), mirroring the TTC floor; relative plant drift is this run
  driving differently and is never netted out) under the baseline's worst gap by more than GAP_WORSE_M, or worst TTC
  under it by more than TTC_WORSE_S while under TTC_RELEVANT_S (a baseline that never closed on an object it observed
  has no TTC to spare, so a relevant TTC on it is worse); a closer gap beyond the floor is a report diagnostic, not a
  verdict; the comparisons are on the unrounded figures and differences, rounding is for the report only. A track's
  baseline evidence must also be adequate on its own (_track_adequacy). Encounters, their durations and windows organise
  the report; they establish no coverage."""
  base_records = _decode_ledger(ledger)
  cand_records = [_frame_record(r, mode) for r in rows]
  assert len(cand_records) == len(rows), "one ledger frame per row"
  base, cand = _by_time(base_records), _by_time(cand_records)
  classes: dict[float, str] = {}
  counts = dict.fromkeys(("judged", "idle", "engagement_differs", "no_ego_speed", "scene_invalid", "confounded", "missing", "extra",
                          "repeated_time"), 0)
  unaccounted: dict[str, int] = {}
  by_t: dict[float, int] = {}

  def miss(reason: str, n: int = 1, t: float | None = None) -> None:
    if n:
      unaccounted[reason] = unaccounted.get(reason, 0) + n
      if t is not None:
        by_t[t] = by_t.get(t, 0) + n

  def flagged(records: list[dict]) -> int:
    return sum(len(f["obs"]) for f in records if f["active"])

  for t in sorted(set(base) | set(cand)):
    bl, cl = base.get(t), cand.get(t)
    if cl is None:
      cls = "missing"
      miss("baseline observations on frames this run lacks", flagged(bl), t)
    elif bl is None:
      cls = "extra"
      miss("observations on frames the baseline does not have", flagged(cl), t)
    elif len(bl) > 1 or len(cl) > 1:
      cls = "repeated_time"
      miss("observations on frames whose log time repeats within a run (ambiguous pairing)", flagged(bl) + flagged(cl), t)
    else:
      b, c = bl[0], cl[0]
      if not b["active"] and not c["active"]:
        cls = "idle"
      else:
        both = len(b["obs"]) + len(c["obs"])
        if b["active"] != c["active"]:
          cls = "engagement_differs"
          miss("observations on frames where the planner was in charge in one run only", both, t)
        elif b["v"] is None or c["v"] is None:
          cls = "no_ego_speed"
          miss("observations on frames without a finite ego speed", both, t)
        elif (mode == "closed" and (b["scene"] is not True or c["scene"] is not True)) or b["scene"] is False or c["scene"] is False:
          cls = "scene_invalid"
          miss("observations on frames whose scene is invalid or unknown in either run", both, t)
        elif mode == "closed" and (b["drift"] is None or c["drift"] is None or b["dv"] is None or c["dv"] is None
                                   or abs(c["drift"] - b["drift"]) > HISTORY_DIVERGENCE_M or abs(c["dv"] - b["dv"]) > HISTORY_SPEED_DIVERGENCE_MPH):
          cls = "confounded"
          miss("observations on frames where the two plants' histories part", both, t)
        else:
          cls = "judged"
    classes[t] = cls
    counts[cls] += 1
  judged = sorted(t for t, cls in classes.items() if cls == "judged")
  # the baseline's tracks: one object, sightings at most LEAD_TRACK_GAP_S apart (an identity may be recycled beyond that)
  sightings: dict[str, set] = {}
  for b in base_records:
    for slot, sid, _geo in b["obs"]:
      sightings.setdefault(_obs_key(slot, sid), set()).add(b["t"])
  tracks: list[dict] = []
  by_key: dict[str, list[dict]] = {}
  for key, ts in sightings.items():
    ordered = sorted(ts)
    runs, start = [], 0
    for i in range(1, len(ordered)):
      if ordered[i] - ordered[i - 1] > LEAD_TRACK_GAP_S + DT / 2:
        runs.append(ordered[start:i])
        start = i
    runs.append(ordered[start:])
    for n, run_ts in enumerate(runs):
      track = {"key": key, "label": _key_label(key) + (f"#{n + 1}" if n else ""), "t_from": run_ts[0], "t_to": run_ts[-1],
               "baseline_frames": len(run_ts), "baseline_judged": 0, "baseline_observed": 0, "baseline_unevaluable": 0,
               "paired": 0, "compared": 0, "unevaluable": 0, "missing": 0, "ambiguous": 0, "unpaired": 0,
               "baseline": _figures(), "candidate": _figures(), "unpaired_min_gap_m": None, "_evaluable": set()}
      tracks.append(track)
      by_key.setdefault(key, []).append(track)

  def track_at(key: str, t: float) -> dict | None:
    return next((tr for tr in by_key.get(key, []) if tr["t_from"] - LEAD_TRACK_GAP_S - DT / 2 <= t <= tr["t_to"] + LEAD_TRACK_GAP_S + DT / 2), None)

  unmatched = {**_figures(), "observations": 0, "frames": 0, "anonymous": 0, "unevaluable": 0}
  baseline_observations = compared = 0
  for t in judged:
    b, c = base[t][0], cand[t][0]
    bg, cg = _group_readings(b["obs"]), _group_readings(c["obs"])
    hit = False
    for key, readings in bg.items():
      tr = track_at(key, t)
      tr["baseline_judged"] += 1
      baseline_observations += 1
      b_finite, b_invalid = _finite_readings(readings)
      if b_finite:
        tr["baseline_observed"] += 1
        tr["_evaluable"].add(t)
        _worst_reading(tr["baseline"], b_finite, b["v"], t)
      if b_invalid:
        tr["baseline_unevaluable"] += 1
        miss("baseline observations without finite geometry", b_invalid, t)
      cr = cg.get(key)
      if cr is None:
        slots = {slot for slot, sid, _g in b["obs"] if _obs_key(slot, sid) == key}
        if any(_obs_key(slot, sid) != key for slot, sid, _g in c["obs"] if slot in slots):
          tr["ambiguous"] += 1
          miss("objects of the baseline whose slot carries another identity in this run", 1, t)
        else:
          tr["missing"] += 1
          miss("objects of the baseline not observed by this run", 1, t)
        continue
      c_finite, c_invalid = _finite_readings(cr)
      if c_invalid:
        tr["unevaluable"] += 1
        miss("observations without finite geometry", c_invalid, t)
      if c_finite:
        tr["paired"] += 1
        _worst_reading(tr["candidate"], c_finite, c["v"], t)
        if b_finite:
          tr["compared"] += 1
          compared += 1
        else:
          tr["unpaired"] += 1  # the baseline flagged the object here without finite geometry: measured, not comparable
          gap = min(g for g, _lv in c_finite)
          tr["unpaired_min_gap_m"] = gap if tr["unpaired_min_gap_m"] is None else min(gap, tr["unpaired_min_gap_m"])
          miss("observations of a baseline object on frames the baseline has no evidence for", 1, t)
    for key, readings in cg.items():
      if key in bg:
        continue
      c_finite, c_invalid = _finite_readings(readings)
      tr = track_at(key, t)
      if tr is not None:  # the baseline's object on a frame it has no evidence for: measured through the track, not comparable
        if c_invalid:
          tr["unevaluable"] += 1
          miss("observations without finite geometry", c_invalid, t)
        if c_finite:
          tr["unpaired"] += 1
          _worst_reading(tr["candidate"], c_finite, c["v"], t)
          gap = min(g for g, _lv in c_finite)
          tr["unpaired_min_gap_m"] = gap if tr["unpaired_min_gap_m"] is None else min(gap, tr["unpaired_min_gap_m"])
          miss("observations of a baseline object on frames the baseline has no evidence for", 1, t)
      else:
        hit = True
        unmatched["observations"] += 1
        unmatched["anonymous"] += key.startswith("slot:")
        if c_invalid:
          unmatched["unevaluable"] += 1
          miss("observations without finite geometry", c_invalid, t)
        if c_finite:
          _worst_reading(unmatched, c_finite, c["v"], t)
          miss("observations without baseline correspondence", 1, t)
    unmatched["frames"] += hit
  reference = {"min_gap_m": min((tr["baseline"]["min_gap_m"] for tr in tracks if tr["baseline"]["min_gap_m"] is not None), default=None),
               "min_ttc_s": min((tr["baseline"]["min_ttc_s"] for tr in tracks if tr["baseline"]["min_ttc_s"] is not None), default=None)}
  gap_worse, ttc_worse, inadequate = [], [], []
  for tr in tracks:
    tr["evidence"] = _track_adequacy(tr, judged)
    del tr["_evaluable"]
    if tr["baseline_judged"] and not tr["evidence"]["adequate"]:
      inadequate.append(tr["label"])
    b, c = tr["baseline"], tr["candidate"]
    gap_delta = c["min_gap_m"] - b["min_gap_m"] if b["min_gap_m"] is not None and c["min_gap_m"] is not None else None
    ttc_delta = c["min_ttc_s"] - b["min_ttc_s"] if b["min_ttc_s"] is not None and c["min_ttc_s"] is not None else None
    relevant_delta = (c["min_relevant_gap_m"] - b["min_gap_m"]
                      if b["min_gap_m"] is not None and c["min_relevant_gap_m"] is not None else None)
    tr["gap_worse"] = relevant_delta is not None and relevant_delta < -GAP_WORSE_M
    tr["gap_closer_beyond_floor"] = not tr["gap_worse"] and gap_delta is not None and gap_delta < -GAP_WORSE_M  # diagnostic only
    tr["ttc_worse"] = (c["min_ttc_s"] is not None and c["min_ttc_s"] < TTC_RELEVANT_S
                       and ((b["min_ttc_s"] is None and tr["baseline_observed"] > 0) or (ttc_delta is not None and ttc_delta < -TTC_WORSE_S)))
    tr["gap_m"] = round(gap_delta, 2) if gap_delta is not None else None  # report fields; the verdicts above are exact
    tr["ttc_s"] = round(ttc_delta, 3) if ttc_delta is not None else None
    if tr["gap_worse"]:
      gap_worse.append(tr["label"])
    if tr["ttc_worse"]:
      ttc_worse.append(tr["label"])
  if (unmatched["min_relevant_gap_m"] is not None and reference["min_gap_m"] is not None
      and unmatched["min_relevant_gap_m"] - reference["min_gap_m"] < -GAP_WORSE_M):
    gap_worse.append("observation without baseline correspondence")
  unmatched["gap_closer_beyond_floor"] = ("observation without baseline correspondence" not in gap_worse and unmatched["min_gap_m"] is not None
                                          and reference["min_gap_m"] is not None and unmatched["min_gap_m"] - reference["min_gap_m"] < -GAP_WORSE_M)
  if (unmatched["min_ttc_s"] is not None and unmatched["min_ttc_s"] < TTC_RELEVANT_S
      and (reference["min_ttc_s"] is None or unmatched["min_ttc_s"] - reference["min_ttc_s"] < -TTC_WORSE_S)):
    ttc_worse.append("observation without baseline correspondence")
  total = sum(unaccounted.values())
  tracks.sort(key=lambda tr: (tr["t_from"], tr["label"]))
  return {"format": "frame ledger", "frames": {"baseline_frames": len(base_records), "frames": len(cand_records), **counts}, "tracks": tracks,
          "_unaccounted_by_t": by_t, "unmatched": unmatched, "unaccounted": unaccounted, "unaccounted_total": total, "reference": reference,
          "baseline_observations": baseline_observations, "compared": compared, "gap_worse": gap_worse, "ttc_worse": ttc_worse,
          "inadequate": inadequate, "complete": total == 0 and not inadequate and baseline_observations > 0,
          "thresholds": {"track_gap_s": LEAD_TRACK_GAP_S, "gap_worse_m": GAP_WORSE_M, "ttc_worse_s": TTC_WORSE_S, "ttc_relevant_s": TTC_RELEVANT_S,
                         "gap_relevant_min_m": GAP_RELEVANT_MIN_M, "gap_relevant_headway_s": GAP_RELEVANT_HEADWAY_S,
                         "baseline_gap_s": LEAD_BASELINE_GAP_S, "baseline_coverage": LEAD_BASELINE_COVERAGE, "tail_s": LEAD_TAIL_S}}


def account_lines(account: dict | None, regressions_only: bool = False) -> list[str]:
  """The ledger account for a report: the frame classes, what is not accounted for, every track with a regression or
  inadequate baseline evidence (all tracks with figures when not regressions_only is the caller's choice), and the
  unmatched observations. Figures are rounded here, for display only."""
  if not account:
    return []
  fr = account["frames"]
  skipped = {k: fr[k] for k in ("engagement_differs", "no_ego_speed", "scene_invalid", "confounded", "missing", "extra", "repeated_time") if fr.get(k)}
  out = []
  if not regressions_only:
    out.append(f"ledger: {fr['judged']} judged frames of {fr['baseline_frames']} baseline frames ({fr['idle']} idle"
               + "".join(f", {n} {k.replace('_', ' ')}" for k, n in skipped.items()) + f"); {len(account['tracks'])} baseline track(s), "
               + f"{account['baseline_observations']} baseline observations on judged frames, {account['compared']} compared; "
               + (f"{account['unaccounted_total']} not accounted for" if account["unaccounted_total"] else "every observation accounted for"))
    for reason, n in account["unaccounted"].items():
      out.append(f"not accounted for: {n} {reason}")
  for tr in account["tracks"]:
    diagnostic = tr["label"] in account["inadequate"] or tr.get("gap_closer_beyond_floor")
    if tr["gap_worse"] or tr["ttc_worse"] or (not regressions_only and diagnostic):
      e = tr["evidence"]
      out.append(f"{tr['label']}: gap {_fmt_num(tr['baseline']['min_gap_m'], 1)} -> {_fmt_num(tr['candidate']['min_gap_m'], 1)} m, "
                 + f"TTC {_fmt_num(tr['baseline']['min_ttc_s'])} -> {_fmt_num(tr['candidate']['min_ttc_s'])} s on {tr['compared']} compared frames"
                 + (f", {tr['unpaired']} unpaired (min gap {_fmt_num(tr['unpaired_min_gap_m'], 1)} m)" if tr["unpaired"] else "")
                 + (", gap worse" if tr["gap_worse"] else "") + (", TTC worse" if tr["ttc_worse"] else "")
                 + (", closer beyond the gap relevance floor (diagnostic, not a verdict)" if tr.get("gap_closer_beyond_floor") else "")
                 + ("" if e["adequate"] else f", baseline evidence inadequate (observed on {e['observed_frames']} of {e['interval_frames']} judged "
                    + f"frames, longest unobserved run {e['longest_gap_s']} s" + (f", tail {e['tail_observed']} of {e['tail_expected']}"
                                                                                   if e["tail_observed"] is not None else "") + ")"))
  u = account["unmatched"]
  if u["observations"] and (not regressions_only or "observation without baseline correspondence" in account["gap_worse"] + account["ttc_worse"]):
    out.append(f"{u['observations']} observations on {u['frames']} judged frames without baseline correspondence ({u['anonymous']} without identity, "
               + f"{u['closing_frames']} closing, {u['unevaluable']} without geometry): min gap {_fmt_num(u['min_gap_m'], 1)} m, min TTC "
               + f"{_fmt_num(u['min_ttc_s'])} s against the baseline's {_fmt_num(account['reference']['min_gap_m'], 1)} m / "
               + f"{_fmt_num(account['reference']['min_ttc_s'])} s over the run"
               + (", gap worse" if "observation without baseline correspondence" in account["gap_worse"] else "")
               + (", TTC worse" if "observation without baseline correspondence" in account["ttc_worse"] else "")
               + (", closer beyond the gap relevance floor (diagnostic, not a verdict)" if u.get("gap_closer_beyond_floor") else ""))
  return out


def _fmt_num(value, decimals: int = 2) -> str:
  """A figure for a report line: rounded for display only (the verdicts compare the exact values)."""
  if value is None:
    return "-"
  return f"{round(value, decimals)}" if isinstance(value, float) else f"{value}"


def _lead_figures(window: list[dict], t0: float, mode: str = "open", participants: list[dict] | None = None, t_until: float | None = None) -> dict:
  """One encounter's figures over its participants (every lead that took part, each over its own interval): the
  minimum gap with the time headway and closure speed there, the minimum TTC, the brake onset from t0 with the
  plant's divergence on that frame (closed loop) and its maxima over the window, the coverage of every participant's
  interval, and the scene (recorded / valid / diverged / unknown with the first frame that is not valid). Without
  `participants` they are detected in the window (this run's own encounter); with them (a baseline encounter judged
  in this run) each is followed by identity, or by slot when it has none, and measured at any range."""
  own = participants is None
  parts = detect_participants(window) if own else participants
  measured = [measure_participant(window, p, t_until, with_profile=own) for p in parts]
  if own:
    for p, mp in zip(parts, measured, strict=True):
      p["observed"] = mp["observed"]
  closest = min((p for p in measured if p["min_gap_m"] is not None), key=lambda p: p["min_gap_m"], default=None)
  lead_frames = 0
  for r in window:
    v = _f(r["v_ego"])
    for p in parts:
      found = participant_lookup(r, p)
      if found[0] == "ok" and v - found[2] > LEAD_CLOSING_V and _f(p["t_from"]) - DT / 2 <= _f(r["t"]) <= _f(p["t_to"]) + DT / 2:
        lead_frames += 1
        break
  onset_row = next((r for r in window if _f(r["a_target"]) <= BRAKE_ONSET_ACCEL), None)
  span = round((_f(window[-1]["t"]) - _f(window[0]["t"])) / DT) + 1 if window else 0
  validity = [scene_valid(r, mode) for r in window]
  first_bad = next((i for i, v in enumerate(validity) if v is not True), None) if mode == "closed" else None
  scene = "recorded" if mode == "open" else ("valid" if first_bad is None else ("diverged" if validity[first_bad] is False else "unknown"))
  pos = [abs(d) for d in map(_drift, window) if d is not None]
  spd = [abs(d) for d in map(_speed_drift_mph, window) if d is not None]
  return {"lead_frames": lead_frames, "frames": len(window), "expected_frames": span, "missing_frames": max(0, span - len(window)),
          "participants": measured, "participant_frames": sum(p["frames"] for p in measured),
          "present_frames": sum(p["evaluable_frames"] + p["unevaluable_frames"] for p in measured),
          "evaluable_frames": sum(p["evaluable_frames"] for p in measured), "unevaluable_frames": sum(p["unevaluable_frames"] for p in measured),
          "participant_missing_frames": sum(p["missing_frames"] for p in measured), "ambiguous_frames": sum(p["ambiguous_frames"] for p in measured),
          "track": closest["label"] if closest else None, "t_min_gap": closest["t_min_gap"] if closest else None,
          "scene": scene, "valid_until_t": (None if first_bad is None else _f(window[first_bad]["t"])),
          "min_gap_m": closest["min_gap_m"] if closest else None, "min_headway_s": closest["min_headway_s"] if closest else None,
          "closure_mps": closest["closure_mps"] if closest else None,
          "min_ttc_s": min((p["min_ttc_s"] for p in measured if p["min_ttc_s"] is not None), default=None),
          "brake_onset_s": _f(onset_row["t"]) - t0 if onset_row is not None else None,  # exact: compared with the baseline's
          "position_divergence_at_onset_m": (round(abs(_drift(onset_row)), 1) if onset_row is not None and _drift(onset_row) is not None else None),
          "speed_divergence_at_onset_mph": (round(abs(_speed_drift_mph(onset_row)), 1)
                                            if onset_row is not None and _speed_drift_mph(onset_row) is not None else None),
          "max_position_divergence_m": round(max(pos), 1) if pos else None, "max_speed_divergence_mph": round(max(spd), 1) if spd else None,
          "min_a_target": round(min(_f(r["a_target"]) for r in window), 2) if window else None,
          "fcw": any(_bool(r["fcw"]) for r in window), "sources": _top(r["plan_source"] for r in window),
          "crossed": any(_bool(r.get("lead_crossed", False)) for r in window),
          "crossings": sum(int(_f(r.get("lead_crossings", 1 if _bool(r.get("lead_crossed", False)) else 0)) or 0) for r in window),
          "scene_invalid_frames": sum(1 for r in window if _bool(r.get("lead_scene_invalid", False)))}


def lead_episodes(rows: list[dict], mode: str = "open") -> list[dict]:
  """This run's own closing-lead encounters (detected on any closing lead within LEAD_MAX_GAP_M), each with every
  participating lead's interval and figures (keyed by radar identity, or by slot when the lead has none), the
  encounter figures and a per-frame profile (t, gap, TTC, aTarget, position drift, speed drift, headway, closure,
  the closing participant) so a later run can be judged against the same span and the same objects."""
  flags = [_bool(row["long_active"]) and closing_lead(row) is not None for row in rows]
  out = []
  for start, end in _episodes(rows, flags, LEAD_MIN_S, 0.5):
    window = rows[start:end + 1]
    t0 = _f(window[0]["t"])
    figures = _lead_figures(window, t0, mode)
    parts = figures["participants"]
    profile = []
    for r in window:
      v = _f(r["v_ego"])
      best = None
      for p in parts:
        found = participant_lookup(r, p)
        if found[0] == "ok" and _f(p["t_from"]) - DT / 2 <= _f(r["t"]) <= _f(p["t_to"]) + DT / 2:
          closing = v - found[2] > LEAD_CLOSING_V
          rank = (0, found[1] / (v - found[2])) if closing else (1, found[1])  # closing by TTC first, then non-closing by gap
          if best is None or rank < best[0]:
            best = (rank, p["label"], found[1], found[2])
      source, gap, lead_v = (best[1], best[2], best[3]) if best is not None else (None, None, None)
      drift, dv = _drift(r), _speed_drift_mph(r)
      profile.append([_f(r["t"]), gap, gap / (v - lead_v) if gap is not None and v - lead_v > 1e-6 else None, _f(r["a_target"]), drift, dv,
                      gap / v if gap is not None and v > 1e-6 else None, v - lead_v if gap is not None else None, source])  # exact: evidence
    out.append({"segment": int(window[0]["segment"]), "seg_s": round(_f(window[0]["seg_s"]), 1), "duration_s": round(_f(window[-1]["t"]) - t0 + DT, 2),
                "t_start": t0, "t_end": _f(window[-1]["t"]), **figures, "profile": profile})
  return out


def _profile_figures(profile: list, t0: float, t_until: float | None) -> dict:
  """The baseline's own figures over the span this run could judge (its per-frame profile up to t_until)."""
  rows = [p for p in profile if t_until is None or p[0] < t_until]
  gaps = [p[1] for p in rows if p[1] is not None]
  ttcs = [p[2] for p in rows if p[2] is not None]
  onset = next((p[0] - t0 for p in rows if p[3] <= BRAKE_ONSET_ACCEL), None)
  at_min = min((p for p in rows if p[1] is not None), key=lambda p: p[1], default=None)
  return {"min_gap_m": min(gaps) if gaps else None, "min_ttc_s": min(ttcs) if ttcs else None, "brake_onset_s": onset,
          "min_a_target": round(min(p[3] for p in rows), 2) if rows else None, "frames": len(rows),
          "min_headway_s": at_min[6] if at_min is not None and len(at_min) > 6 else None,
          "closure_mps": at_min[7] if at_min is not None and len(at_min) > 7 else None}


def _history_divergence(profile: list | None, frames: list[dict]) -> dict:
  """Closed loop: how far the baseline's plant and this run's were from each other (both measured against the
  recording) over the frames, by log time, and the first log time at which they were no longer comparable (apart by
  more than the bounds, or either drift unknown): from there on a comparison is confounded."""
  by_t = {p[0]: p for p in (profile or [])}
  pos, spd, unknown = [], [], 0
  comparable_until = None
  for r in frames:
    p = by_t.get(_f(r["t"]))  # the exact log time; a profile keyed otherwise (older evaluator) leaves the frame unknown
    drift, dv = _drift(r), _speed_drift_mph(r)
    if p is None or len(p) < 6 or p[4] is None or p[5] is None or drift is None or dv is None:
      unknown += 1
      comparable_until = _f(r["t"]) if comparable_until is None else comparable_until
      continue
    pos.append(abs(drift - p[4]))
    spd.append(abs(dv - p[5]))
    if (pos[-1] > HISTORY_DIVERGENCE_M or spd[-1] > HISTORY_SPEED_DIVERGENCE_MPH) and comparable_until is None:
      comparable_until = _f(r["t"])
  return {"frames": len(frames), "unknown_frames": unknown, "max_position_m": round(max(pos), 1) if pos else None,
          "max_speed_mph": round(max(spd), 1) if spd else None, "comparable_until_t": comparable_until,
          "bounds": {"position_m": HISTORY_DIVERGENCE_M, "speed_mph": HISTORY_SPEED_DIVERGENCE_MPH}}


def _baseline_window(rows: list[dict], b: dict) -> list[int]:
  """Row indices of a baseline episode's own frames in this run: the same log times (the common timeline), so in open
  loop they are the very frames the baseline measured; an episode may cross a segment boundary."""
  if "t_start" in b and "t_end" in b:
    lo, hi = _f(b["t_start"]) - DT / 2, _f(b["t_end"]) + DT / 2
    return [i for i, r in enumerate(rows) if lo <= _f(r["t"]) <= hi]
  lo, hi = b["seg_s"] - DT / 2, b["seg_s"] + b["duration_s"]  # older baselines: segment-local seconds
  return [i for i, r in enumerate(rows) if int(r["segment"]) == b["segment"] and lo <= _f(r["seg_s"]) <= hi]


def _baseline_problem(baseline: dict | None, run: dict | None) -> str | None:
  if not baseline:
    return "no baseline run"
  base_run = baseline.get("run") or {}
  if run:
    if base_run.get("route") != run.get("route"):
      return f"baseline is another route ({base_run.get('route')} vs {run.get('route')})"
    if list(base_run.get("segments") or []) != list(run.get("segments") or []):
      return "baseline covers different segments"
  if "per_episode" not in (baseline.get("lead") or {}):
    return "baseline carries no lead episodes"
  return None


def lead_summary(rows: list[dict], episodes: list[dict], baseline: dict | None, run: dict | None = None) -> dict:
  """Lead safety against the baseline run. The acceptance rests on the frame ledger (lead_account): on every judged
  frame of the common timeline every flagged observation of both runs, in any slot, at any range, finite or not, is
  accounted for (paired with the same object and compared through its track on the worst gap and worst TTC over all
  readings, or established as a regression), and what is not accounted for leaves the verdict at best INCONCLUSIVE. The
  baseline's closing encounters organise the report: each is read back over the same log times in this run (closed
  loop: over the prefix on which both scenes are valid and the two plants comparable) for its figures and for the
  brake-onset comparison (missing braking where the baseline braked, or a later onset measured from the baseline
  episode's start, fails; a crossed lead fails). A regression fails whatever else is unaccounted for; no baseline,
  another route or no encounter at all is inconclusive, never a pass. Open-loop gaps and TTCs are the recorded
  geometry (the recorded vehicle's motion, not this run's)."""
  mode = (run or {}).get("mode", "open")
  summary = {"geometry": "recorded" if mode == "open" else "simulated", "episodes": len(episodes),
             "validity_bounds": {"position_m": POS_DIVERGENCE_M, "speed_mph": SPEED_DIVERGENCE_MPH},
             "crossings_valid": 0, "crossings_post_divergence": 0, "post_divergence_encounters": 0,
             "min_gap_m": min((e["min_gap_m"] for e in episodes if e["min_gap_m"] is not None), default=None),
             "min_ttc_s": min((e["min_ttc_s"] for e in episodes if e["min_ttc_s"] is not None), default=None),
             "fcw_episodes": sum(1 for e in episodes if e["fcw"]), "baseline_episodes": None, "matched": 0, "unmatched": 0, "new_episodes": 0,
             "gap_worse": 0, "ttc_worse": 0, "onset_later": 0, "missing_braking": 0, "crossings": 0, "deltas": [], "baseline_problem": None,
             "account": None}
  crossings = 0
  for r in rows:
    n = int(_f(r.get("lead_crossings", 1 if _bool(r.get("lead_crossed", False)) else 0)) or 0)
    if n:
      if (mode == "closed" and scene_valid(r, mode) is not True) or not _bool(r["long_active"]):
        summary["crossings_post_divergence"] += n  # the scene is not known to be valid, or the driver had control: not a verdict
      else:
        summary["crossings_valid"] += n
      crossings += n
  summary["crossings"] = crossings
  crossings = summary["crossings_valid"]
  problem = _baseline_problem(baseline, run)
  if problem is None and not (baseline["lead"].get("ledger") or {}).get("frames"):
    problem = "baseline carries no lead ledger (older evaluator): nothing to account for against"
  if problem is None and baseline["lead"]["ledger"].get("format") != LEDGER_FORMAT:
    problem = "baseline lead ledger is of another format (older evaluator, not lossless): nothing to account for against"
  if problem:
    summary["baseline_problem"] = problem
    summary["status"] = INCONCLUSIVE if not crossings else FAIL
    summary["status_reason"] = problem if not crossings else f"{crossings} lead crossing(s); {problem}"
    return summary
  account = lead_account(rows, baseline["lead"]["ledger"], mode)
  unaccounted_by_t = account.pop("_unaccounted_by_t")
  summary["account"] = account
  base_eps = baseline["lead"]["per_episode"]
  summary["baseline_episodes"] = len(base_eps)
  covered = [False] * len(rows)
  for b in base_eps:
    idx = _baseline_window(rows, b)
    window = [rows[i] for i in idx]
    for i in idx:
      covered[i] = True
    delta = {"segment": b["segment"], "seg_s": b["seg_s"], "baseline": {k: b.get(k) for k in ("min_gap_m", "min_ttc_s", "brake_onset_s", "min_a_target")}}
    bref = b  # the baseline figures the candidate is compared with: the whole encounter, or the span this run could judge
    if not window:
      summary["unmatched"] += 1
      delta["result"] = "unmatched: no frames in the window"
      summary["deltas"].append(delta)
      continue
    t_w0 = _f(b["t_start"]) if "t_start" in b else _f(window[0]["t"])  # the baseline episode's own start, whatever frames are here
    parts = b.get("participants")  # every lead of the baseline encounter, each followed by identity (or slot) over its own interval
    full = _lead_figures(window, t_w0, mode, parts)  # brake onset from the baseline episode's own start
    expected = b["frames"] if b.get("frames") is not None else full["expected_frames"]  # the baseline's own frame count, exact
    # closed loop: only the prefix of the window on which both plants are known to be within the bounds is judged
    t_until = full["valid_until_t"]
    history = None
    if mode == "closed":
      if b.get("valid_until_t") is not None:
        t_until = b["valid_until_t"] if t_until is None else min(t_until, b["valid_until_t"])
      # ... and on which the two plants were within the history bounds of each other (else the comparison is confounded)
      history = _history_divergence(b.get("profile"), [r for r in window if t_until is None or _f(r["t"]) < t_until])
      if history["comparable_until_t"] is not None:
        t_until = history["comparable_until_t"] if t_until is None else min(t_until, history["comparable_until_t"])
    judged = window if t_until is None else [r for r in window if _f(r["t"]) < t_until]
    fig = _lead_figures(judged, t_w0, mode, parts, t_until) if judged is not window else full
    base_parts = {p["key"]: (p if judged is window else {**p, **_participant_judged_figures(p, t_until)}) for p in (parts or [])}
    if judged is not window and b.get("profile"):
      bref = {**b, **_profile_figures(b["profile"], _f(b["t_start"]), t_until)}
      delta["baseline_judged_span"] = {k: bref.get(k) for k in ("min_gap_m", "min_headway_s", "closure_mps", "min_ttc_s", "brake_onset_s",
                                                                "min_a_target", "frames")}
    fig["missing_frames"] = max(0, expected - full["frames"])
    for k in ("scene", "valid_until_t", "max_position_divergence_m", "max_speed_divergence_mph"):
      fig[k] = full[k]
    if judged is not window:  # the whole window's measurements stay visible as a diagnostic, never judged
      delta["candidate_full_window_diagnostic"] = {k: full.get(k) for k in ("min_gap_m", "min_headway_s", "closure_mps", "min_ttc_s",
                                                                             "brake_onset_s", "min_a_target", "lead_frames", "frames")}
    delta["baseline"].update({k: b.get(k) for k in ("min_headway_s", "closure_mps", "scene", "valid_until_t", "position_divergence_at_onset_m",
                                                    "speed_divergence_at_onset_mph", "max_position_divergence_m", "max_speed_divergence_mph")})
    delta["candidate"] = {k: fig.get(k) for k in ("min_gap_m", "min_headway_s", "closure_mps", "min_ttc_s", "brake_onset_s", "min_a_target",
                                                 "lead_frames", "present_frames", "evaluable_frames", "unevaluable_frames", "frames", "track",
                                                 "participant_frames", "participant_missing_frames", "ambiguous_frames",
                                                 "missing_frames", "crossed", "crossings", "scene_invalid_frames", "scene", "valid_until_t",
                                                 "position_divergence_at_onset_m", "speed_divergence_at_onset_mph",
                                                 "max_position_divergence_m", "max_speed_divergence_mph")}
    # the brake-onset comparison and the crossing fail whatever the coverage; the window's completeness decides matched vs
    # inconclusive for the report; the ledger account decides the gap and TTC verdicts and the coverage of every observation
    problems = []
    incomplete = []
    if fig["missing_frames"] > 0:
      incomplete.append(f"{fig['missing_frames']} of {expected} frames missing")
    if full["scene_invalid_frames"]:
      incomplete.append(f"{full['scene_invalid_frames']} invalid-scene frame(s)")
    if mode == "closed":
      if full["scene"] == "diverged":
        summary["post_divergence_encounters"] += 1
        incomplete.append(f"the plant left the validity bounds at log t {full['valid_until_t']} (max divergence "
                          + f"{full['max_position_divergence_m']} m, {full['max_speed_divergence_mph']} mph); frames after it are not judged")
      elif full["scene"] == "unknown":
        incomplete.append(f"this run's position or recorded speed is missing from log t {full['valid_until_t']}: the scene cannot be "
                          + "validated after it")
      if b.get("scene") == "diverged":
        incomplete.append(f"the baseline's own plant left the validity bounds at log t {b.get('valid_until_t')} (max divergence "
                          + f"{b.get('max_position_divergence_m')} m, {b.get('max_speed_divergence_mph')} mph); frames after it are not judged")
      elif b.get("scene") == "unknown":
        incomplete.append(f"the baseline's scene validity is unknown from log t {b.get('valid_until_t')}")
      elif b.get("scene") != "valid":
        incomplete.append("the baseline carries no scene validity (older evaluator)")
      delta["history"] = history
      if history["comparable_until_t"] is not None:
        incomplete.append(f"the two plants' histories part from log t {history['comparable_until_t']} (more than {HISTORY_DIVERGENCE_M} m or "
                          + f"{HISTORY_SPEED_DIVERGENCE_MPH} mph apart, or a drift unknown; up to {history['max_position_m']} m and "
                          + f"{history['max_speed_mph']} mph over the window): the comparison after it is confounded, those frames are not judged")
    if parts is None:
      incomplete.append("the baseline carries no encounter participants (older evaluator): the leads cannot be followed")
    if fig["lead_frames"] == 0:
      incomplete.append("no closing observation of any participant of the baseline encounter on the judged frames")
    # every participant of the baseline encounter, followed over its own interval, for the report's figures (the ledger judges them)
    delta["participants"] = []
    worst_gap = worst_ttc = None
    for cp in fig["participants"]:
      bp = base_parts.get(cp["key"], {})
      what = f"the baseline's radar track `{cp['label']}`"
      tmg = _f(bp.get("t_min_gap", float("nan")))
      if judged is not window and _finite(tmg) and tmg >= t_until:
        incomplete.append(f"the baseline's closest approach lies after the judged span ({what})")
      pd = {"key": cp["key"], "label": cp["label"],
            "baseline": {k: bp.get(k) for k in ("min_gap_m", "min_ttc_s", "min_headway_s", "closure_mps", "closing_frames")},
            "candidate": {k: cp.get(k) for k in ("min_gap_m", "min_ttc_s", "min_headway_s", "closure_mps", "closing_frames", "frames", "evaluable_frames",
                                                 "unevaluable_frames", "missing_frames", "ambiguous_frames")}}
      pd["gap_m"] = round(cp["min_gap_m"] - bp["min_gap_m"], 1) if bp.get("min_gap_m") is not None and cp["min_gap_m"] is not None else None
      pd["ttc_s"] = round(cp["min_ttc_s"] - bp["min_ttc_s"], 2) if bp.get("min_ttc_s") is not None and cp["min_ttc_s"] is not None else None
      worst_gap = pd["gap_m"] if pd["gap_m"] is not None and (worst_gap is None or pd["gap_m"] < worst_gap) else worst_gap
      worst_ttc = pd["ttc_s"] if pd["ttc_s"] is not None and (worst_ttc is None or pd["ttc_s"] < worst_ttc) else worst_ttc
      delta["participants"].append(pd)
    if bref.get("brake_onset_s") is not None:
      if fig["brake_onset_s"] is None and not incomplete:
        summary["missing_braking"] += 1
        problems.append("missing braking")
      elif fig["brake_onset_s"] is None:
        incomplete.append("no braking seen on the frames present")
      elif (fig["brake_onset_s"] - bref["brake_onset_s"] > ONSET_LATER_S
            and not (bref.get("min_gap_m") is not None and fig["min_gap_m"] is not None and fig["min_gap_m"] > bref["min_gap_m"] + GAP_WORSE_M)):
        summary["onset_later"] += 1
        problems.append("onset later")
    if fig["crossed"]:
      problems.append("lead crossed")
    # the ledger account inside this window: regressions on tracks or unmatched observations here, and whatever is not accounted for
    t_lo, t_hi = _f(window[0]["t"]) - DT / 2, _f(window[-1]["t"]) + DT / 2
    in_window = {_f(r["t"]) for r in window}
    gap_labels = [tr["label"] for tr in account["tracks"] if tr["gap_worse"] and tr["t_from"] <= t_hi and tr["t_to"] >= t_lo]
    ttc_labels = [tr["label"] for tr in account["tracks"] if tr["ttc_worse"] and tr["t_from"] <= t_hi and tr["t_to"] >= t_lo]
    u, unmatched_label = account["unmatched"], "observation without baseline correspondence"
    if unmatched_label in account["gap_worse"] and u["t_min_gap"] in in_window:
      gap_labels.append(unmatched_label)
    if unmatched_label in account["ttc_worse"] and u["t_min_ttc"] in in_window:
      ttc_labels.append(unmatched_label)
    if gap_labels:
      problems.append("gap worse (" + ", ".join(gap_labels) + ")")
    if ttc_labels:
      problems.append("ttc worse (" + ", ".join(ttc_labels) + ")")
    unaccounted_here = sum(n for t, n in unaccounted_by_t.items() if t in in_window)
    if unaccounted_here:
      incomplete.append(f"{unaccounted_here} observation(s) in the window not accounted for in the ledger")
    for tr in account["tracks"]:
      if tr["label"] in account["inadequate"] and tr["t_from"] <= t_hi and tr["t_to"] >= t_lo:
        e = tr["evidence"]
        incomplete.append(f"the baseline's evidence of `{tr['label']}` is inadequate for acceptance: observed on {e['observed_frames']} of "
                          + f"{e['interval_frames']} judged frames of its span (longest unobserved run {e['longest_gap_s']} s"
                          + (f", the closest-approach tail on {e['tail_observed']} of {e['tail_expected']} frames" if e["tail_observed"] is not None else "")
                          + "); same-input diagnostic only")
    delta["gap_m"] = worst_gap  # the worst participant's figure deltas over the window (the ledger's track figures are the verdict)
    delta["ttc_s"] = worst_ttc
    delta["onset_s"] = (round(fig["brake_onset_s"] - bref["brake_onset_s"], 2)
                        if bref.get("brake_onset_s") is not None and fig["brake_onset_s"] is not None else None)
    if incomplete and not problems:
      summary["unmatched"] += 1
      delta["result"] = "unmatched: " + "; ".join(incomplete)
    else:
      if incomplete:
        delta["coverage"] = "; ".join(incomplete)
      summary["matched"] += 1
      delta["result"] = ", ".join(problems) if problems else "ok"
    summary["deltas"].append(delta)
  pad = int(round(EPISODE_PAD_S / DT))
  for e in episodes:
    i = next(i for i, r in enumerate(rows) if abs(_f(r["t"]) - _f(e["t_start"])) < DT / 2)
    if not any(covered[max(0, i - pad):i + pad + 1]):
      summary["new_episodes"] += 1
  summary["gap_worse"], summary["ttc_worse"] = len(account["gap_worse"]), len(account["ttc_worse"])
  regressions = summary["gap_worse"] + summary["ttc_worse"] + summary["onset_later"] + summary["missing_braking"] + crossings
  if regressions:
    summary["status"] = FAIL
    summary["status_reason"] = (f"{summary['missing_braking']} missing braking, {summary['gap_worse']} gap worse"
                                + (f" ({', '.join(account['gap_worse'])})" if account["gap_worse"] else "")
                                + f", {summary['ttc_worse']} TTC worse" + (f" ({', '.join(account['ttc_worse'])})" if account["ttc_worse"] else "")
                                + f", {summary['onset_later']} onset later, {crossings} crossing(s) in a valid scene"
                                + (f" ({summary['crossings_post_divergence']} more after the divergence, not judged)"
                                   if summary["crossings_post_divergence"] else ""))
  elif not account["complete"] or summary["unmatched"] or summary["crossings_post_divergence"]:
    reasons = []
    if account["unaccounted_total"]:
      reasons.append(f"{account['unaccounted_total']} observation(s) not accounted for in the ledger ("
                     + "; ".join(f"{n} {reason}" for reason, n in account["unaccounted"].items()) + ")")
    if account["inadequate"]:
      reasons.append(f"the baseline's evidence of {len(account['inadequate'])} track(s) is inadequate for acceptance ({', '.join(account['inadequate'])})")
    if not account["baseline_observations"]:
      reasons.append("no baseline observation on any judged frame")
    if summary["unmatched"]:
      reasons.append(f"{summary['unmatched']} of {len(base_eps)} baseline episode(s) unmatched")
    if summary["crossings_post_divergence"]:
      reasons.append(f"{summary['crossings_post_divergence']} crossing(s) after the divergence")
    summary["status"], summary["status_reason"] = INCONCLUSIVE, "; ".join(reasons)
  elif not base_eps:
    summary["status"], summary["status_reason"] = INCONCLUSIVE, "no closing-lead encounter in the baseline: no lead evidence"
  else:
    summary["status"] = PASS
    summary["status_reason"] = (f"{summary['matched']}/{len(base_eps)} baseline episodes matched; every observation of both runs accounted for "
                                + f"on {account['frames']['judged']} judged frames ({account['compared']} compared), no regression")
  return summary


def _distribution(values: list[float], tol: float) -> dict:
  return {"mean_abs": round(mean(values), 4), "p99_abs": round(_p(values, 0.99), 4), "max_abs": round(max(values), 4),
          "within_tol": round(sum(1 for e in values if e <= tol) / len(values), 4), "tol": tol, "frames": len(values)}


def reproduction(rows: list[dict]) -> dict:
  pairs = [(r, _f(r["rec_a_target"])) for r in rows if _finite(r["rec_a_target"]) and _bool(r["long_active"])]
  if not pairs:
    return {"frames": 0}
  errors = [abs(_f(r["a_target"]) - rec) for r, rec in pairs]
  speeds = [_f(r.get("rec_speeds_max_err")) for r, _ in pairs if _finite(r.get("rec_speeds_max_err"))]
  accels = [_f(r.get("rec_accels_max_err")) for r, _ in pairs if _finite(r.get("rec_accels_max_err"))]
  return {"frames": len(pairs), "a_target_mean_abs": round(mean(errors), 4), "a_target_p95_abs": round(_p(errors, 0.95), 4),
          "a_target_p99_abs": round(_p(errors, 0.99), 4),
          "a_target_max_abs": round(max(errors), 3), "a_target_within_tol": round(sum(1 for e in errors if e <= REPRODUCTION_TOL) / len(errors), 4),
          "a_target_within_count": sum(1 for e in errors if e <= REPRODUCTION_TOL),
          "trajectory_speeds": _distribution(speeds, FIDELITY_SPEED_TOL) if speeds else None,
          "trajectory_accels": _distribution(accels, FIDELITY_ACCEL_TOL) if accels else None,
          "source_disagreements": sum(1 for r, _ in pairs if r["plan_source"] != r["rec_source"]),
          "should_stop_disagreements": sum(1 for r, _ in pairs if _bool(r["should_stop"]) != _bool(r["rec_should_stop"])),
          "source_match": round(sum(1 for r, _ in pairs if r["plan_source"] == r["rec_source"]) / len(pairs), 4),
          "should_stop_match": round(sum(1 for r, _ in pairs if _bool(r["should_stop"]) == _bool(r["rec_should_stop"])) / len(pairs), 4),
          "v_target_match": round(sum(1 for r, _ in pairs
                                      if _finite(r["rec_v_target"]) and abs(_f(r["v_target"]) - _f(r["rec_v_target"])) <= 0.15) / len(pairs), 4),
          "target_source_match": round(sum(1 for r, _ in pairs if r["target_source"] == r["rec_target_source"]) / len(pairs), 4),
          "sla_state_match": round(sum(1 for r, _ in pairs if r["sla_state"] == r["rec_sla_state"]) / len(pairs), 4)}


def fidelity(rep: dict, run: dict | None) -> dict:
  """Cross-architecture fidelity of the solver on this host: on the drive's own configuration in open loop, the native
  solve fed the device's recorded inputs must reproduce what the device logged. Applicable only to such a run
  (native solver, open loop, no setting override); pass when aTarget is within FIDELITY_ATARGET_TOL on at least
  FIDELITY_ATARGET_FRACTION of the paired active frames and the source / shouldStop disagreements stay under
  FIDELITY_SOURCE_DISAGREE / FIDELITY_STOP_DISAGREE of them; the trajectory distributions are recorded."""
  run = run or {}
  recorded_by = run.get("recorded_by") or {}
  native = run.get("native_solver") or {}
  pairing = run.get("pairing") or {}
  out = {"route": run.get("route"), "solver": run.get("solver"), "mode": run.get("mode"), "overrides": dict(run.get("overrides") or {}),
         "personality": run.get("personality", "recorded"), "evidence": run.get("evidence", "lookup"),
         "reference": {"source_identity": native.get("source_identity"), "checkout_commit": native.get("checkout_commit"),
                       "file_hashes": native.get("file_hashes"), "native_eligible": bool(native.get("eligible")),
                       "pairing": pairing, "segments": run.get("segments")},
         "recorded_by": {"version": recorded_by.get("version"), "git_commit": recorded_by.get("git_commit")},
         "caution": ("the comparison mixes solver differences with any longitudinal code change since the recording build; it qualifies the "
                     + "host solver only for a drive recorded by the code under replay"),
         "frames": rep.get("frames", 0), "a_target": None, "trajectory_speeds": rep.get("trajectory_speeds"),
         "trajectory_accels": rep.get("trajectory_accels"), "source_disagreements": rep.get("source_disagreements"),
         "should_stop_disagreements": rep.get("should_stop_disagreements"),
         "thresholds": {"a_target_tol": FIDELITY_ATARGET_TOL, "a_target_fraction": FIDELITY_ATARGET_FRACTION,
                        "source_disagree": FIDELITY_SOURCE_DISAGREE, "should_stop_disagree": FIDELITY_STOP_DISAGREE, "min_frames": FIDELITY_MIN_FRAMES}}
  if (run.get("solver") != "native" or run.get("mode") != "open" or run.get("overrides") or run.get("personality", "recorded") != "recorded"
      or run.get("evidence", "lookup") != "lookup"):
    out["status"], out["status_reason"] = NOT_APPLICABLE, ("fidelity is measured on the drive's own configuration in open loop with the native "
                                                           + "solver, no setting, personality or evidence override")
    return out
  if not native.get("eligible"):
    out["status"], out["status_reason"] = INCONCLUSIVE, ("the native solver's provenance is not verified for this code: "
                                                        + "; ".join(native.get("problems") or []))
    return out
  if not pairing.get("model_frames") or pairing.get("paired", 0) < PAIRING_MIN * pairing["model_frames"]:
    out["status"], out["status_reason"] = INCONCLUSIVE, f"recorded plans paired on {pairing.get('paired')} of {pairing.get('model_frames')} model frames"
    return out
  frames = rep.get("frames", 0)
  if frames < FIDELITY_MIN_FRAMES:
    out["status"], out["status_reason"] = INCONCLUSIVE, f"only {frames} paired active frames (at least {FIDELITY_MIN_FRAMES} needed)"
    return out
  within = rep.get("a_target_within_count", round(rep["a_target_within_tol"] * frames))
  out["a_target"] = {"mean_abs": rep["a_target_mean_abs"], "p99_abs": rep["a_target_p99_abs"], "max_abs": rep["a_target_max_abs"],
                     "within_tol": rep["a_target_within_tol"], "within_count": within, "tol": REPRODUCTION_TOL}
  # unrounded counts against the documented limits: at least 99 % within, strictly under 1 % / 0.1 % disagreements
  problems = []
  if within < FIDELITY_ATARGET_FRACTION * frames:
    problems.append(f"aTarget within {FIDELITY_ATARGET_TOL} m/s^2 on only {within} of {frames} frames ({within / frames * 100:.3f} %)")
  if rep["source_disagreements"] >= FIDELITY_SOURCE_DISAGREE * frames:
    problems.append(f"{rep['source_disagreements']} plan-source disagreements ({rep['source_disagreements'] / frames * 100:.3f} %)")
  if rep["should_stop_disagreements"] >= FIDELITY_STOP_DISAGREE * frames:
    problems.append(f"{rep['should_stop_disagreements']} shouldStop disagreements ({rep['should_stop_disagreements'] / frames * 100:.4f} %)")
  if problems:
    out["status"], out["status_reason"] = FAIL, "; ".join(problems)
  else:
    out["status"], out["status_reason"] = PASS, (f"aTarget within {FIDELITY_ATARGET_TOL} m/s^2 on {rep['a_target_within_tol'] * 100:.2f} % of "
                                                 + f"{frames} frames, {rep['source_disagreements']} source and {rep['should_stop_disagreements']} "
                                                 + "shouldStop disagreements")
  return out


def load_fidelity(path: Path, native: dict) -> dict:
  """The fidelity block of another run's metrics.json, usable only when that run measured the very same solver build on
  the very same replay code as this run (source identity, checkout and built-file hashes), was itself a verified
  native run with its plans paired, and passed; anything else is a failed reference, so this run stays diagnostic."""
  try:
    other = json.loads(Path(path).read_text())
  except (OSError, ValueError) as error:
    return {"status": FAIL, "status_reason": f"fidelity file unreadable: {error}", "from": str(path)}
  other_run = other.get("run") or {}
  other_native = other_run.get("native_solver") or {}
  block = other_native.get("fidelity")
  if not block:
    return {"status": FAIL, "status_reason": "the fidelity file carries no fidelity block", "from": str(path)}
  problems = []
  if not other_native.get("eligible") or not other_native.get("verified"):
    problems.append("the fidelity run's solver provenance was not verified")
  if other_native.get("source_identity") != native.get("source_identity") or other_native.get("checkout_commit") != native.get("checkout_commit"):
    problems.append(f"the fidelity run replayed other code ({str(other_native.get('checkout_commit'))[:9]} vs {str(native.get('checkout_commit'))[:9]})")
  if other_native.get("file_hashes") != native.get("file_hashes") or not native.get("file_hashes"):
    problems.append("the fidelity run used other built solver files")
  if other_run.get("overrides") or other_run.get("personality", "recorded") != "recorded" or other_run.get("evidence", "lookup") != "lookup":
    problems.append("the fidelity run was not the drive's own configuration")
  pairing = other_run.get("pairing") or {}
  if not pairing.get("model_frames") or pairing.get("paired", 0) < PAIRING_MIN * pairing["model_frames"]:
    problems.append("the fidelity run's recorded plans were not paired")
  if block.get("status") != PASS:
    problems.append(f"the fidelity run did not pass: {block.get('status_reason')}")
  if problems:
    return {**block, "from": str(path), "status": FAIL, "status_reason": "; ".join(problems)}
  return {**block, "from": str(path)}


def guard_alerts(rows: list[dict]) -> dict:
  """What the guard told the driver: alert episodes (rising edges) and seconds, uncertain-stop episodes and seconds,
  recovery seconds, with each alert episode's start."""
  alerts, uncertain = [], []
  prev_alert = prev_unc = False
  alert_s = unc_s = recovery_s = 0.
  for r in rows:
    alert = _bool(r.get("guard_alert", False))
    unc = _bool(r.get("guard_uncertain_active", r.get("guard_uncertain_stop", False)))
    if alert and not prev_alert:
      alerts.append({"segment": int(r["segment"]), "seg_s": round(_f(r["seg_s"]), 1), "t": _f(r["t"])})
    if unc and not prev_unc:
      uncertain.append({"segment": int(r["segment"]), "seg_s": round(_f(r["seg_s"]), 1), "t": _f(r["t"])})
    alert_s += DT if alert else 0.
    unc_s += DT if unc else 0.
    recovery_s += DT if _bool(r.get("guard_recovery", False)) else 0.
    prev_alert, prev_unc = alert, unc
  return {"alert_episodes": len(alerts), "alert_seconds": round(alert_s, 2), "uncertain_episodes": len(uncertain),
          "uncertain_seconds": round(unc_s, 2), "recovery_seconds": round(recovery_s, 2), "alerts": alerts, "uncertain": uncertain}


def authority(rows: list[dict]) -> dict:
  active = [r for r in rows if _bool(r["long_active"]) and not _bool(r["gas"]) and not _bool(r["brake"])]
  if not active:
    return {"active_frames": 0}
  return {"active_frames": len(active), "active_seconds": round(len(active) * DT, 1),
          "plan_sources": _top((r["plan_source"] for r in active), 5), "target_sources": _top((r["target_source"] for r in active), 5),
          "model_controls_fraction": round(sum(1 for r in active if _bool(r["model_controls"])) / len(active), 3),
          "combined_active_fraction": round(sum(1 for r in active if _bool(r["combined_active"])) / len(active), 3),
          "sla_active_fraction": round(sum(1 for r in active if _bool(r["sla_active"])) / len(active), 3),
          "mean_speed_mph": round(mean(_f(r["v_ego"]) for r in active) * MPH, 1),
          "mean_contract_mph": round(mean(_f(r["contract_target"]) for r in active if _finite(r["contract_target"]) and _f(r["contract_target"]) > 0.) * MPH, 1)
          if any(_finite(r["contract_target"]) and _f(r["contract_target"]) > 0. for r in active) else None}


def evidence_eligibility(run: dict | None) -> dict:
  """Whether this run's figures may count as acceptance evidence at all: the production solver (approximations are
  diagnostic only), the recorded plans paired to the model frames, and, closed loop, no crossed lead. Missing run
  metadata is missing evidence."""
  problems = []
  if not run:
    problems.append("no run metadata")
  else:
    if run.get("solver_is_approximation", True):
      problems.append(f"approximate solver ({run.get('solver', 'unknown')}): diagnostic only")
    if run.get("guard_disabled"):
      problems.append("speed guard disabled: a negative control for the deficit metric, diagnostic only")
    native = run.get("native_solver")
    if run.get("solver") == "native" and native is None:
      problems.append("native solver without a provenance record: diagnostic only")
    if native is not None:
      if not native.get("verified"):
        problems.append("native solver not verified: " + "; ".join(native.get("problems") or ["no record"]) + ": diagnostic only")
      elif not native.get("eligible"):
        problems.append("native solver build not from the code under replay: " + "; ".join(native.get("problems") or ["no record"])
                        + ": diagnostic only")
      fid = native.get("fidelity") or {}
      if fid.get("status") != PASS:
        problems.append("host solver without a passing cross-architecture fidelity check: "
                        + str(fid.get("status_reason") or "none measured (run the build-3 open-loop replay first, or pass --fidelity)"))
    pairing = run.get("pairing")
    if not pairing or not pairing.get("model_frames"):
      problems.append("no plan pairing record")
    else:
      share = pairing.get("paired", 0) / pairing["model_frames"]
      if share < PAIRING_MIN:
        problems.append(f"only {share * 100:.1f} % of model frames have their recorded plan")
      if pairing.get("unstamped_plans"):
        problems.append(f"{pairing['unstamped_plans']} recorded plan(s) carry no modelMonoTime")
    cf = run.get("counterfactual")
    if run.get("mode") == "closed" and cf is None:
      problems.append("closed loop without a counterfactual record")
    ev = run.get("evaluation") or {}
    if ev.get("reevaluated"):
      problems.append(f"frames replayed on other replay code (tree {str(ev.get('frames_replay_tree'))[:12]}) than this evaluation's checkout "
                      + f"(tree {str(ev.get('replay_tree'))[:12]}): eligibility is not inherited (replay the frames on this code)")
  return {"eligible": not problems, "problems": problems}


@functools.lru_cache(maxsize=1)
def evaluation_identity() -> dict:
  """The checkout this evaluator runs in: its replay source identity (commit, replay tree hash) and the hash of the
  evaluator files, once per process."""
  return native_solver.source_identity()


def evaluator_hash() -> str | None:
  return evaluation_identity().get("evaluator_hash")


def evaluation_record(run: dict | None) -> dict:
  """What evaluated these frames: the evaluator's hash, the checkout's replay identity with its working-tree state
  (a dirty checkout names the commit the evaluator was NOT exactly at), and whether the frames came from other replay
  code than that (a re-evaluation, which inherits no eligibility; there is no verifier for reuse)."""
  now = evaluation_identity()
  frames_tree = ((run or {}).get("native_solver") or {}).get("source_identity", {}).get("tree_hash")
  return {"evaluator_hash": now.get("evaluator_hash"), "replay_commit": now.get("commit"), "replay_tree": now.get("tree_hash"),
          "checkout_clean": now.get("clean"), "dirty": list(now.get("dirty") or []),  # the working-tree state the evaluator ran from
          "frames_replay_tree": frames_tree, "reevaluated": bool(frames_tree) and frames_tree != now.get("tree_hash"),
          "evaluated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


def lead_invariant(rows: list[dict]) -> dict:
  """The structural lead rule on the PUBLISHED PLANNER OUTPUT, frame by frame: on every active frame with a lead
  flagged, longitudinalPlan.aTarget is no higher than max(lead MPC candidate, ACCEL_MIN) (the planner takes the
  minimum over its candidates, the lead MPC among them every cycle, every later clamp only lowers it, and the final
  clip can raise a candidate only up to ACCEL_MIN). A frame whose output sits on that floor while the candidate lies
  under it is a real clip, counted apart; any excess above the floor is a violation. Frames without the candidate
  recorded, or with an invalid solve (the planner swaps a nonfinite candidate for 0), are inconclusive. The command
  downstream (LongControl's PID and stopping ramp, the car port's drag feedforward) is outside this rule."""
  lead_frames = active = no_candidate = clipped = invalid_solve = no_validity = 0
  violations = []
  for r in rows:
    if not (_bool(r.get("lead", False)) or _bool(r.get("lead2", False))):
      continue
    lead_frames += 1
    if not _bool(r.get("long_active", False)):
      continue
    active += 1
    a_mpc, a_t = _f(r.get("a_mpc")), _f(r.get("a_target"))
    if not _finite(a_mpc) or not _finite(a_t):
      no_candidate += 1
      continue
    if "mpc_valid" not in r:
      no_validity += 1
      continue
    if not _bool(r["mpc_valid"]):
      invalid_solve += 1
      continue
    floor = max(a_mpc, ACCEL_MIN_CLIP)
    if a_t > floor + LEAD_INVARIANT_TOL:
      violations.append({"segment": int(_f(r.get("segment", 0))), "seg_s": round(_f(r.get("seg_s", 0.)), 2), "t": _f(r["t"]),
                         "a_target": round(a_t, 3), "a_mpc": round(a_mpc, 3), "floor": round(floor, 3), "excess": round(a_t - floor, 3),
                         "winner": r.get("winner"), "limiter": r.get("limiter")})
    elif a_mpc < ACCEL_MIN_CLIP and abs(a_t - ACCEL_MIN_CLIP) <= LEAD_INVARIANT_TOL:
      clipped += 1
  worst = sorted(violations, key=lambda v: -v["excess"])[:5]
  out = {"lead_frames": lead_frames, "active_lead_frames": active, "checked_frames": active - no_candidate - invalid_solve - no_validity,
         "no_candidate_frames": no_candidate, "invalid_solve_frames": invalid_solve, "no_validity_frames": no_validity, "violations": len(violations),
         "clipped_at_accel_min": clipped, "worst": worst, "tolerance": LEAD_INVARIANT_TOL, "floor_m_s2": ACCEL_MIN_CLIP,
         "scope": "published longitudinalPlan.aTarget only; the downstream command (LongControl PID, stopping ramp, car-port feedforward) is not covered"}
  if violations:
    out["status"], out["status_reason"] = FAIL, (f"{len(violations)} active lead frame(s) with aTarget above max(lead MPC candidate, ACCEL_MIN) "
                                                 + f"(worst +{worst[0]['excess']} m/s^2)")
  elif active == 0:
    out["status"], out["status_reason"] = INCONCLUSIVE, "no active frame with a lead: no invariant evidence"
  elif no_candidate:
    out["status"], out["status_reason"] = INCONCLUSIVE, f"the lead MPC candidate is not recorded on {no_candidate} of {active} active lead frames"
  elif invalid_solve:
    out["status"], out["status_reason"] = INCONCLUSIVE, f"the solve was invalid on {invalid_solve} of {active} active lead frames: no candidate to judge there"
  elif no_validity:
    out["status"], out["status_reason"] = INCONCLUSIVE, f"the solve validity is not recorded on {no_validity} of {active} active lead frames"
  else:
    out["status"], out["status_reason"] = PASS, (f"aTarget <= max(lead MPC candidate, ACCEL_MIN) (+{LEAD_INVARIANT_TOL}) on all {active} active "
                                                 + "lead frames" + (f" ({clipped} on the ACCEL_MIN floor)" if clipped else ""))
  return out


def compute(rows: list[dict], controls: list[dict] | None = None, baseline: dict | None = None, run: dict | None = None) -> dict:
  """All figures for one run; `run` (route, mode, segments, solver, pairing, counterfactual) validates the baseline,
  labels the geometry and decides whether the figures are acceptance evidence or diagnostics."""
  contexts = _contexts(rows)
  eps = lead_episodes(rows, (run or {}).get("mode", "open"))
  found = deficits(rows, contexts)
  intervals = deficit_intervals(rows, contexts)
  guard = guard_timing(rows, (run or {}).get("mode", "open"))
  contract = contract_check(rows)
  sign = sign_raise_summary(rows)
  track = tracking(rows, contexts, run)
  lead = {**lead_summary(rows, eps, baseline, run), "per_episode": eps, "ledger": lead_ledger(rows, (run or {}).get("mode", "open"))}
  stop = stops(rows, controls)
  invariant = lead_invariant(rows)
  run = {**(run or {}), "evaluation": evaluation_record(run)} if run is not None else None
  eligibility = evidence_eligibility(run)
  statuses = {"deficits": guard["status"], "tracking": track["status"], "lead": lead["status"], "stops": stop["status"],
              "contract": contract["status"], "lead_invariant": invariant["status"]}
  if FAIL in statuses.values():
    overall, overall_reason = FAIL, "a criterion failed"
  elif INCONCLUSIVE in statuses.values() or not eligibility["eligible"]:
    overall, overall_reason = INCONCLUSIVE, "a criterion is inconclusive or the run is not acceptance evidence"
  elif track["status"] != PASS:
    overall, overall_reason = INCONCLUSIVE, ("tracking is not judged here (" + str(track["status_reason"]) + "): a pass needs the "
                                             + "closed-loop run's tracking evidence")
  else:
    overall, overall_reason = PASS, "every criterion passed on eligible evidence"
  return {"frames": len(rows), "run": dict(run or {}), "tracking": track, "deficits": found, "guard_alerts": guard_alerts(rows),
          "deficit_summary": {"count": len(found), "unexplained": sum(1 for d in found if not d["explained"]),
                              "unexplained_seconds": intervals["unexplained_seconds"], "silent_seconds": intervals["silent_seconds"],
                              "announced_seconds": intervals["announced_seconds"], "silent_over_deadline": intervals["silent_over_deadline"],
                              "longest_silent_s": intervals["longest_silent_s"], "status": intervals["status"]},
          "deficit_intervals": intervals, "guard_timing": guard, "contract": contract, "stops": stop, "lead": lead, "lead_invariant": invariant,
          "sign_raise": sign,
          "reproduction": reproduction(rows), "authority": authority(rows),
          "acceptance": {**statuses, "overall": overall, "overall_reason": overall_reason, "evidence": eligibility,
                         "reasons": {"deficits": guard["status_reason"], "contract_tracking": intervals["status_reason"],
                                     "tracking": track["status_reason"], "lead": lead["status_reason"],
                                     "stops": stop["status_reason"], "contract": contract["status_reason"], "lead_invariant": invariant["status_reason"],
                                     "evidence": "; ".join(eligibility["problems"]) or "production solver, plans paired, scene valid"}},
          "thresholds": {"deficit_mph": DEFICIT_MPH, "deficit_s": DEFICIT_S, "settle_s": SETTLE_S, "track_band_mph": TRACK_BAND_MPH,
                         "limit_transition_s": LIMIT_TRANSITION_S, "recovery_s": RECOVERY_S, "recovery_accel": RECOVERY_ACCEL,
                         "recovery_rate": RECOVERY_RATE, "explained_fraction": EXPLAINED_FRACTION,
                         "unexplained_reset_s": UNEXPLAINED_RESET_S, "gap_worse_m": GAP_WORSE_M, "ttc_worse_s": TTC_WORSE_S,
                         "onset_later_s": ONSET_LATER_S, "ttc_relevant_s": TTC_RELEVANT_S, "lead_track_gap_s": LEAD_TRACK_GAP_S,
                         "lead_baseline_gap_s": LEAD_BASELINE_GAP_S, "lead_baseline_coverage": LEAD_BASELINE_COVERAGE, "lead_tail_s": LEAD_TAIL_S,
                         "history_divergence_m": HISTORY_DIVERGENCE_M, "history_speed_divergence_mph": HISTORY_SPEED_DIVERGENCE_MPH}}


def reasons_by_frame(rows: list[dict]) -> dict[str, list[str]]:
  """Each frame's evidence-backed reasons (keyed by the row's `t` text), with the same time context the metrics use."""
  return {row["t"]: reasons(row, ctx) for row, ctx in zip(rows, _contexts(rows), strict=True)}


_ROW_DEFAULTS = {"route": "rows", "segment": 0, "seg_s": 0., "t": 0., "v_ego": 0., "v_rec": 0., "long_active": True, "gas": False, "brake": False,
                 "force_decel": False, "model_valid": True, "radar_valid": True, "mpc_valid": True, "accel_allowed": True, "plan_source": "cruise",
                 "lead_guard": False, "lead_brake": False, "lead": False, "lead_d": 0., "lead_v": 0., "lead_id": -1, "lead2_id": -1,
                 "contract_target": 0., "contract_state": "assist_off",
                 "target_source": "cruise", "curve_offset": 0., "sla_state": "disabled", "sla_active": False, "evidence": "unknown", "hold": "none",
                 "hold_stop": False, "a_target": 0., "model_controls": False, "combined_active": False, "reason": "none", "v_target": 0., "should_stop": False,
                 "fcw": False, "rec_a_target": float("nan"), "rec_source": "", "rec_should_stop": False, "rec_v_target": float("nan"),
                 "rec_target_source": "", "rec_sla_state": "", "driver_button": False, "a_mpc": 2.0}


def synthetic_rows(seconds: float, contract_mph: float, speed_mph: list[tuple[float, float]], **overrides) -> list[dict]:
  """Hand-made rows at the planner rate: a constant contract and a piecewise-constant speed given as (from s, mph)
  breakpoints, every other column at its quiet default (active, healthy, no lead, no reason, no guard alert)."""
  rows = []
  for i in range(int(round(seconds / DT))):
    t = i * DT
    v = next((mph for start, mph in reversed(speed_mph) if t >= start), speed_mph[0][1]) / MPH
    row = {**_ROW_DEFAULTS, "t": t, "seg_s": t, "v_ego": v, "v_rec": v, "contract_target": contract_mph / MPH, "v_target": contract_mph / MPH,
           "lead2": False, "lead2_d": 0., "lead2_v": 0., "guard_alert": False, "lead_crossed": False, "lead_scene_invalid": False, **overrides}
    rows.append({k: (str(v_) if isinstance(v_, bool) else v_) for k, v_ in row.items()})
  return rows


def load_controls(path: Path) -> list[dict]:
  out = []
  with path.open() as f:
    for row in csv.DictReader(f):
      out.append({"route": row["route"], "segment": int(row["segment"]), "seg_s": float(row["seg_s"]), "kind": row.get("kind", ""),
                  "expected": row.get("expected", "stop")})
  return out


def one_line(metrics: dict) -> str:
  t, d, c, le, rep = metrics["tracking"], metrics["deficit_summary"], metrics["contract"], metrics["lead"], metrics["reproduction"]
  gt = metrics.get("guard_timing", {})
  acc = metrics.get("acceptance", {})
  parts = [f"acceptance {acc.get('overall')} (deficits {acc.get('deficits')}, tracking {acc.get('tracking')}, lead {acc.get('lead')}, "
           + f"stops {acc.get('stops')}, contract {acc.get('contract')}, evidence {'eligible' if acc.get('evidence', {}).get('eligible') else 'diagnostic'})",
           f"tracking mean {t['mean_mph']} mph, within +/-{TRACK_BAND_MPH} {t['within_band_fraction']} over {t['seconds']} s",
           f"guard timing: unexplained {gt.get('unexplained_seconds')} s, silent {gt.get('silent_seconds')} s, {gt.get('silent_over_deadline')} silent "
           + f"interval(s) over {DEFICIT_S} s (contract target: silent {d['silent_seconds']} s, {d['silent_over_deadline']} over)",
           f"contract violations {c['violations']}/{c['frames_checked']}",
           f"lead {le['status']}: {le['status_reason']}; min gap {_fmt_num(le['min_gap_m'], 1)} m min TTC {_fmt_num(le['min_ttc_s'])} s "
           + f"({le['geometry']} geometry)"]
  if rep.get("frames"):
    parts.append(f"reproduction |da| mean {rep['a_target_mean_abs']} within tol {rep['a_target_within_tol']}")
  return "; ".join(parts)


def report(metrics: dict) -> str:
  run = metrics.get("run", {})
  t, d, c, s, le, rep, auth = (metrics["tracking"], metrics["deficit_summary"], metrics["contract"], metrics["stops"],
                               metrics["lead"], metrics["reproduction"], metrics["authority"])
  lines = [f"# Planner oracle: {run.get('label', 'run')}", "",
           f"Mode {run.get('mode')}; solver: {run.get('solver_label')}"
           + (" **(approximation, not the production solve)**" if run.get("solver_is_approximation") else ""),
           "Settings: " + ", ".join(f"{k}={v}" for k, v in (run.get("settings") or {}).items()
                                    if k in ("SpeedLimitMode", "SpeedLimitOffsetType", "SpeedLimitValueOffset", "RivPilotCombinedSpeed", "LegacySpeedControl")),
           f"Personality: {run.get('personality')}; map evidence: {run.get('evidence')}; frames: {metrics['frames']}"]
  recorded_by = run.get("recorded_by") or {}
  if recorded_by:
    lines.append(f"Recorded by: {recorded_by.get('version')} {recorded_by.get('git_commit', '')[:12]} ({recorded_by.get('git_branch')}"
                 + (", dirty)" if recorded_by.get("dirty") else ")") + "; the reproduction figures only compare like with like on this build")
  lines.append("")
  if run.get("counterfactual"):
    cf = run["counterfactual"]
    lines.append("".join(["Closed loop counterfactual: the model's plan, action and stop request are the recorded frames, produced under the ",
                          "recorded speed; lead ranges are shifted to the recorded absolute lead position. ",
                          f"Max speed divergence {cf['max_speed_divergence_mph']:.1f} mph, lead overtaken frames {cf['lead_overtaken_frames']}, ",
                          "re-synced while driver controlled."]))
    lines.append("")
  acc = metrics.get("acceptance", {})
  di = metrics.get("deficit_intervals", {})
  gt = metrics.get("guard_timing", {})
  lines += [f"## Acceptance: **{str(acc.get('overall', '')).upper()}**", ""]
  for key in ("deficits", "tracking", "lead", "stops", "contract"):
    lines.append(f"- {key}: **{acc.get(key)}**: {acc.get('reasons', {}).get(key)}")
  lines.append(f"- evidence: **{'eligible' if acc.get('evidence', {}).get('eligible') else 'diagnostic only'}**: {acc.get('reasons', {}).get('evidence')}")
  sr = metrics.get("sign_raise", {})
  if sr.get("present"):
    lines += ["", "## Sign-confirmed raise (build 6)", "",
              f"- confirmation held on {sr['confirmed_frames']} frames ({sr['confirmed_seconds']} s), {sr['confirmations']} confirmation(s), "
              + f"{sr['rearms']} re-arm(s); target above the selection on {sr['raise_frames']} frames (cruise candidate above the selection on "
              + f"{sr['cruise_above_selection_frames']}); largest raise {sr['max_raise_mph']} mph",
              f"- lapse frames held {sr['lapse_frames']}; cancels {sr['cancels'] or 'none'}; segments with a confirmation "
              + f"{sr['segments_with_confirmation'] or 'none'}",
              f"- camera: valid reading on {sr['camera_valid_frames']} frames, faulted on {sr['camera_fault_frames']}, readings (mph: frames) "
              + f"{sr['camera_readings_mph'] or 'none'}; exact map agreement on {sr['camera_map_agreement_frames']} frames"]
  lines += ["", "## Tracking against the contract target (settled, healthy, no-reason frames)", "",
            f"- {t['seconds']} s judged; mean error {t['mean_mph']} mph, median {t['median_mph']}, p95 {t['p95_mph']}, max {t['max_mph']}",
            f"- within +/-{TRACK_BAND_MPH} mph: {t['within_band_fraction']}; more than {DEFICIT_MPH} mph under: {t['under_3mph_fraction']}", "",
            f"## Deficits against the guard's base target (> {DEFICIT_MPH} mph for > {DEFICIT_S} s, agreed #47 predicates)", "",
            f"- {gt.get('status')}: {gt.get('status_reason')}",
            f"- {gt.get('deficit_seconds')} s in deficit, {gt.get('unexplained_seconds')} s unexplained, {gt.get('announced_seconds')} s announced "
            + f"(alert or uncertain stop), {gt.get('silent_seconds')} s silent, {gt.get('inconclusive_seconds')} s inconclusive; "
            + f"longest silent {gt.get('longest_silent_s')} s; silent intervals over {DEFICIT_S} s: **{gt.get('silent_over_deadline')}**",
            f"- agreement with the guard's published reasons: {(gt.get('agreement') or {}).get('fraction')} "
            + f"(disagreements by reason {(gt.get('agreement') or {}).get('disagreements_by_reason')})"
            + (f"; {gt.get('saturation_note')}" if gt.get("saturation_note") else ""), "",
            f"## Deficits against the contract target (> {DEFICIT_MPH} mph under the contract for > {DEFICIT_S} s)", "",
            f"{d['count']} episodes, {d['unexplained']} labelled unexplained (under {int(EXPLAINED_FRACTION * 100)} % reasoned frames).",
            f"Frame-accurate: {di.get('deficit_seconds')} s under the target, {di.get('unexplained_seconds')} s without a reason, of which "
            + f"{di.get('announced_seconds')} s announced by the speed guard and {di.get('silent_seconds')} s silent; "
            + f"longest silent interval {di.get('longest_silent_s')} s; silent intervals over {DEFICIT_S} s: **{di.get('silent_over_deadline')}**.", "",
            "| seg | at s | seconds | contract mph | min mph | mean deficit | reasons (frames) | explained | model source | combined reasons |",
            "|---:|---:|---:|---:|---:|---:|---|---|---:|---|"]
  for ep in metrics["deficits"]:
    reasons_txt = ", ".join(f"{k} {v}" for k, v in ep["reasons"].items()) or "none"
    explained = f"{'yes' if ep['explained'] else 'NO'} ({ep['reason_fraction']})"
    cells = [ep["segment"], ep["seg_s"], ep["duration_s"], ep["contract_mph"], ep["v_min_mph"], ep["deficit_mean_mph"], reasons_txt, explained,
             ep["model_source_fraction"], ep["combined_reasons"]]
    lines.append("| " + " | ".join(str(c) for c in cells) + " |")
  lines += ["", "## Contract", "",
            f"- {c['violations']} of {c['frames_checked']} Assist-on frames publish a target above the contract (worst {c['worst_excess_mph']} mph)",
            f"- contract states: {c['states']}", "", "## Stops", "",
            f"- recorded stops: {s['recorded_count']}; run requested a stop at {s['run_requested_at_recorded']} of the autonomous ones "
            + f"(recorded: {s['rec_requested_at_recorded']})",
            f"- autonomous stops: {s.get('autonomous_count')}; newly missed (recording asked, run did not): {s['newly_missed']}; "
            + f"departures while the recording stood: {s.get('departures')}; labelled controls matched {len(s['labelled'])}, "
            + f"uncovered {len(s.get('uncovered_labels', []))}", "", "## Lead", "",
            f"- {le['episodes']} closing episodes ({le['geometry']} geometry); min gap {_fmt_num(le['min_gap_m'], 1)} m; "
            + f"min TTC {_fmt_num(le['min_ttc_s'])} s; "
            + f"FCW episodes {le['fcw_episodes']}; crossings {le.get('crossings')}",
            f"- against baseline: {le['status']} ({le['status_reason']}); matched {le['matched']}, unmatched {le['unmatched']}, "
            + f"new {le.get('new_episodes')}; gap worse {le['gap_worse']}, TTC worse {le['ttc_worse']}, brake onset later {le['onset_later']}, "
            + f"missing braking {le.get('missing_braking')}"]
  for delta in le.get("deltas", []):
    if delta.get("result") != "ok":
      lines.append(f"  - seg {delta['segment']} at {delta['seg_s']} s: {delta['result']}")
  for line in account_lines(le.get("account")):
    lines.append(f"- {line}")
  lines += ["", "## Authority", "",
            f"- active {auth.get('active_seconds')} s; plan sources {auth.get('plan_sources')}; target sources {auth.get('target_sources')}",
            f"- model controls {auth.get('model_controls_fraction')}; combined active {auth.get('combined_active_fraction')}; "
            + f"SLA active {auth.get('sla_active_fraction')}",
            f"- mean speed {auth.get('mean_speed_mph')} mph against mean contract {auth.get('mean_contract_mph')} mph"]
  if rep.get("frames"):
    lines += ["", "## Reproduction of the recorded publication", "",
              f"- {rep['frames']} active frames; |aTarget - recorded| mean {rep['a_target_mean_abs']}, p95 {rep['a_target_p95_abs']}, "
              + f"max {rep['a_target_max_abs']}; within {REPRODUCTION_TOL} m/s^2: {rep['a_target_within_tol']}",
              f"- plan source match {rep['source_match']}; shouldStop match {rep['should_stop_match']}; vTarget match {rep['v_target_match']}; "
              + f"target source match {rep['target_source_match']}; SLA state match {rep['sla_state_match']}",
              f"- trajectory speeds {rep.get('trajectory_speeds')}; trajectory accels {rep.get('trajectory_accels')}"]
    fid = ((run.get("native_solver") or {}).get("fidelity")) if run.get("native_solver") else None
    if fid:
      lines.append(f"- host solver fidelity: **{fid.get('status')}**: {fid.get('status_reason')}" + (f" (from {fid['from']})" if fid.get("from") else ""))
  lines += ["", "Offline evidence on recorded inputs, not road validation."]
  return "\n".join(lines) + "\n"
