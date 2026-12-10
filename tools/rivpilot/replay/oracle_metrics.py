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
import math
from pathlib import Path
from statistics import mean, median

MPH = 2.2369362920544
DT = 0.05
DEFICIT_MPH = 3.0
DEFICIT_S = 5.0
DEFICIT_GAP_S = 0.5  # frames this close together belong to one episode
SETTLE_S = 15.0  # s after engagement, a target change or the end of a reason before tracking is judged
TRACK_BAND_MPH = 1.0
LIMIT_TRANSITION_S = 10.0  # s after the contract target falls during which being under it is a transition
RECOVERY_S = 25.0  # s allowance to regain speed after engagement, a target rise or a reason ending
RECOVERY_ACCEL = 0.15  # m/s^2: at least this much requested acceleration counts as progress during recovery
BRAKE_ONSET_ACCEL = -0.3  # m/s^2
LEAD_CLOSING_V = 0.3  # m/s
LEAD_MAX_GAP_M = 100.0
LEAD_MIN_S = 1.0
STOP_V = 0.5
MOVING_V = 3.0
CONTROL_WINDOW_S = 10.0
EXPLAINED_FRACTION = 0.8
REPRODUCTION_TOL = 0.05  # m/s^2
LEAD_SOURCES = ("lead0", "lead1")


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
  if context.get("recovering", False) and _f(row["a_target"]) >= RECOVERY_ACCEL:
    out.append("recovery")
  return out


def _contexts(rows: list[dict]) -> list[dict]:
  """Per-frame time context: engagement/target-rise/reason-ending clocks for the transition and recovery allowances."""
  out = []
  last_engage = None
  last_rise = None
  last_fall = None
  last_reason_end = None
  last_driver = None
  prev_contract = None
  prev_active = False
  prev_reason = False
  for row in rows:
    t = _f(row["t"])
    active = _bool(row["long_active"])
    contract = _f(row["contract_target"])
    if active and not prev_active:
      last_engage = t
    if _finite(contract) and prev_contract is not None and _finite(prev_contract):
      if contract > prev_contract + 0.1:
        last_rise = t
      elif contract < prev_contract - 0.1:
        last_fall = t
    if _bool(row.get("driver_button", False)):
      last_driver = t
    ctx = {"limit_transition": last_fall is not None and t - last_fall <= LIMIT_TRANSITION_S,
           "driver_recent": last_driver is not None and t - last_driver <= 2.0}
    base = [r for r in reasons(row, {**ctx, "recovering": False}) if r != "recovery"]
    if prev_reason and not base:
      last_reason_end = t
    prev_reason = bool(base)
    starts = [x for x in (last_engage, last_rise, last_reason_end, last_driver) if x is not None]
    ctx["recovering"] = bool(starts) and t - max(starts) <= RECOVERY_S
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


def _top(values, n: int = 3) -> dict[str, float]:
  counts: dict[str, int] = {}
  total = 0
  for value in values:
    counts[str(value)] = counts.get(str(value), 0) + 1
    total += 1
  return {k: round(v / total, 3) for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:n]} if total else {}


def tracking(rows: list[dict], contexts: list[dict]) -> dict:
  errors = []
  for row, ctx in zip(rows, contexts, strict=True):
    contract, v = _f(row["contract_target"]), _f(row["v_ego"])
    if not (ctx["settled"] and _finite(contract) and contract > 0. and _finite(v)):
      continue
    if reasons(row, ctx):
      continue
    errors.append((contract - v) * MPH)
  return {"frames": len(errors), "seconds": round(len(errors) * DT, 1),
          "mean_mph": round(mean(errors), 2) if errors else None, "median_mph": round(median(errors), 2) if errors else None,
          "p95_mph": round(_p(errors, 0.95), 2) if errors else None, "max_mph": round(max(errors), 2) if errors else None,
          "within_band_fraction": round(sum(1 for e in errors if abs(e) <= TRACK_BAND_MPH) / len(errors), 3) if errors else None,
          "under_3mph_fraction": round(sum(1 for e in errors if e > DEFICIT_MPH) / len(errors), 3) if errors else None}


def contract_check(rows: list[dict]) -> dict:
  checked = violations = 0
  worst = 0.
  for row in rows:
    if row["contract_state"] in ("assist_off", "disengaged") or not _bool(row["long_active"]):
      continue
    contract, target = _f(row["contract_target"]), _f(row["v_target"])
    if not (_finite(contract) and _finite(target)):
      continue
    checked += 1
    if target > contract + 0.3:
      violations += 1
      worst = max(worst, (target - contract) * MPH)
  return {"frames_checked": checked, "violations": violations, "worst_excess_mph": round(worst, 1), "states": _top((r["contract_state"] for r in rows), 6)}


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
  labelled = []
  for control in controls or []:
    window = [r for r in rows if int(r["segment"]) == control["segment"] and abs(_f(r["seg_s"]) - control["seg_s"]) <= CONTROL_WINDOW_S
              and str(r["route"]).startswith(control["route"])]
    if not window:
      continue
    autonomous = [r for r in window if _bool(r["long_active"]) and not _bool(r["gas"]) and not _bool(r["brake"])]
    labelled.append({**control, "frames": len(window), "autonomous": bool(autonomous),
                     "run_should_stop": any(_bool(r["should_stop"]) for r in autonomous),
                     "rec_should_stop": any(_bool(r["rec_should_stop"]) for r in autonomous),
                     "run_min_v_mph": round(min(_f(r["v_ego"]) for r in window) * MPH, 1),
                     "rec_min_v_mph": round(min(_f(r["v_rec"]) for r in window) * MPH, 1),
                     "evidence": _top((r["evidence"] for r in window), 2)})
  missed = [c for c in labelled if c["expected"] == "stop" and c["autonomous"] and c["rec_should_stop"] and not c["run_should_stop"]]
  return {"recorded_stops": recorded, "labelled": labelled, "newly_missed": len(missed),
          "recorded_count": len(recorded), "run_requested_at_recorded": sum(1 for s in recorded if not s["driver_only"] and s["run_should_stop"]),
          "rec_requested_at_recorded": sum(1 for s in recorded if not s["driver_only"] and s["rec_should_stop"])}


def lead_episodes(rows: list[dict]) -> list[dict]:
  flags = []
  for row in rows:
    v, lead_v, gap = _f(row["v_ego"]), _f(row["lead_v"]), _f(row["lead_d"])
    flags.append(_bool(row["lead"]) and _bool(row["long_active"]) and _finite(gap) and 0. <= gap <= LEAD_MAX_GAP_M and v - lead_v > LEAD_CLOSING_V)
  out = []
  for start, end in _episodes(rows, flags, LEAD_MIN_S, 0.5):
    window = rows[start:end + 1]
    t0 = _f(window[0]["t"])
    ttcs = [_f(r["lead_d"]) / (_f(r["v_ego"]) - _f(r["lead_v"])) for r in window if _f(r["v_ego"]) - _f(r["lead_v"]) > 1e-6]
    onset = next((round(_f(r["t"]) - t0, 2) for r in window if _f(r["a_target"]) <= BRAKE_ONSET_ACCEL), None)
    out.append({"segment": int(window[0]["segment"]), "seg_s": round(_f(window[0]["seg_s"]), 1), "duration_s": round(_f(window[-1]["t"]) - t0 + DT, 2),
                "min_gap_m": round(min(_f(r["lead_d"]) for r in window), 1), "min_ttc_s": round(min(ttcs), 2) if ttcs else None,
                "brake_onset_s": onset, "min_a_target": round(min(_f(r["a_target"]) for r in window), 2),
                "fcw": any(_bool(r["fcw"]) for r in window), "sources": _top(r["plan_source"] for r in window)})
  return out


def lead_summary(episodes: list[dict], baseline: dict | None) -> dict:
  summary = {"episodes": len(episodes), "min_gap_m": min((e["min_gap_m"] for e in episodes), default=None),
             "min_ttc_s": min((e["min_ttc_s"] for e in episodes if e["min_ttc_s"] is not None), default=None),
             "fcw_episodes": sum(1 for e in episodes if e["fcw"]), "matched": 0, "gap_worse": 0, "ttc_worse": 0, "onset_later": 0, "deltas": []}
  if not baseline:
    return summary
  base_eps = baseline.get("lead", {}).get("per_episode", [])
  for ep in episodes:
    match = next((b for b in base_eps if b["segment"] == ep["segment"] and abs(b["seg_s"] - ep["seg_s"]) <= 1.0), None)
    if match is None:
      continue
    summary["matched"] += 1
    gap = ep["min_gap_m"] - match["min_gap_m"]
    ttc = (ep["min_ttc_s"] - match["min_ttc_s"]) if ep["min_ttc_s"] is not None and match["min_ttc_s"] is not None else None
    onset = (ep["brake_onset_s"] - match["brake_onset_s"]) if ep["brake_onset_s"] is not None and match["brake_onset_s"] is not None else None
    if gap < -1.0:
      summary["gap_worse"] += 1
    if ttc is not None and ttc < -0.5:
      summary["ttc_worse"] += 1
    if onset is not None and onset > 0.25:
      summary["onset_later"] += 1
    summary["deltas"].append({"segment": ep["segment"], "seg_s": ep["seg_s"], "gap_m": round(gap, 1), "ttc_s": round(ttc, 2) if ttc is not None else None,
                              "onset_s": round(onset, 2) if onset is not None else None,
                              "onset_missing": (ep["brake_onset_s"] is None) != (match["brake_onset_s"] is None)})
  return summary


def reproduction(rows: list[dict]) -> dict:
  pairs = [(r, _f(r["rec_a_target"])) for r in rows if _finite(r["rec_a_target"]) and _bool(r["long_active"])]
  if not pairs:
    return {"frames": 0}
  errors = [abs(_f(r["a_target"]) - rec) for r, rec in pairs]
  return {"frames": len(pairs), "a_target_mean_abs": round(mean(errors), 4), "a_target_p95_abs": round(_p(errors, 0.95), 4),
          "a_target_max_abs": round(max(errors), 3), "a_target_within_tol": round(sum(1 for e in errors if e <= REPRODUCTION_TOL) / len(errors), 4),
          "source_match": round(sum(1 for r, _ in pairs if r["plan_source"] == r["rec_source"]) / len(pairs), 4),
          "should_stop_match": round(sum(1 for r, _ in pairs if _bool(r["should_stop"]) == _bool(r["rec_should_stop"])) / len(pairs), 4),
          "v_target_match": round(sum(1 for r, _ in pairs
                                      if _finite(r["rec_v_target"]) and abs(_f(r["v_target"]) - _f(r["rec_v_target"])) <= 0.15) / len(pairs), 4),
          "target_source_match": round(sum(1 for r, _ in pairs if r["target_source"] == r["rec_target_source"]) / len(pairs), 4),
          "sla_state_match": round(sum(1 for r, _ in pairs if r["sla_state"] == r["rec_sla_state"]) / len(pairs), 4)}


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


def compute(rows: list[dict], controls: list[dict] | None = None, baseline: dict | None = None) -> dict:
  contexts = _contexts(rows)
  eps = lead_episodes(rows)
  found = deficits(rows, contexts)
  return {"frames": len(rows), "tracking": tracking(rows, contexts), "deficits": found,
          "deficit_summary": {"count": len(found), "unexplained": sum(1 for d in found if not d["explained"]),
                              "unexplained_seconds": round(sum(d["unexplained_s"] for d in found if not d["explained"]), 1)},
          "contract": contract_check(rows), "stops": stops(rows, controls), "lead": {**lead_summary(eps, baseline), "per_episode": eps},
          "reproduction": reproduction(rows), "authority": authority(rows),
          "thresholds": {"deficit_mph": DEFICIT_MPH, "deficit_s": DEFICIT_S, "settle_s": SETTLE_S, "track_band_mph": TRACK_BAND_MPH,
                         "limit_transition_s": LIMIT_TRANSITION_S, "recovery_s": RECOVERY_S, "explained_fraction": EXPLAINED_FRACTION}}


def reasons_by_frame(rows: list[dict]) -> dict[str, list[str]]:
  """Each frame's evidence-backed reasons (keyed by the row's `t` text), with the same time context the metrics use."""
  return {row["t"]: reasons(row, ctx) for row, ctx in zip(rows, _contexts(rows), strict=True)}


_ROW_DEFAULTS = {"route": "rows", "segment": 0, "seg_s": 0., "t": 0., "v_ego": 0., "v_rec": 0., "long_active": True, "gas": False, "brake": False,
                 "force_decel": False, "model_valid": True, "radar_valid": True, "mpc_valid": True, "accel_allowed": True, "plan_source": "cruise",
                 "lead_guard": False, "lead_brake": False, "lead": False, "lead_d": 0., "lead_v": 0., "contract_target": 0., "contract_state": "assist_off",
                 "target_source": "cruise", "curve_offset": 0., "sla_state": "disabled", "sla_active": False, "evidence": "unknown", "hold": "none",
                 "hold_stop": False, "a_target": 0., "model_controls": False, "combined_active": False, "reason": "none", "v_target": 0., "should_stop": False,
                 "fcw": False, "rec_a_target": float("nan"), "rec_source": "", "rec_should_stop": False, "rec_v_target": float("nan"),
                 "rec_target_source": "", "rec_sla_state": "", "driver_button": False}


def synthetic_rows(seconds: float, contract_mph: float, speed_mph: list[tuple[float, float]], **overrides) -> list[dict]:
  """Hand-made rows at the planner rate: a constant contract and a piecewise-constant speed given as (from s, mph)
  breakpoints, every other column at its quiet default (active, healthy, no lead, no reason)."""
  rows = []
  for i in range(int(round(seconds / DT))):
    t = i * DT
    v = next((mph for start, mph in reversed(speed_mph) if t >= start), speed_mph[0][1]) / MPH
    row = {**_ROW_DEFAULTS, "t": t, "seg_s": t, "v_ego": v, "v_rec": v, "contract_target": contract_mph / MPH, "v_target": contract_mph / MPH, **overrides}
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
  parts = [f"tracking mean {t['mean_mph']} mph, within +/-{TRACK_BAND_MPH} {t['within_band_fraction']} over {t['seconds']} s",
           f"deficits {d['count']} ({d['unexplained']} unexplained, {d['unexplained_seconds']} s)",
           f"contract violations {c['violations']}/{c['frames_checked']}",
           f"lead episodes {le['episodes']} min gap {le['min_gap_m']} m min TTC {le['min_ttc_s']} s"]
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
  lines += ["## Tracking against the contract target (settled, healthy, no-reason frames)", "",
            f"- {t['seconds']} s judged; mean error {t['mean_mph']} mph, median {t['median_mph']}, p95 {t['p95_mph']}, max {t['max_mph']}",
            f"- within +/-{TRACK_BAND_MPH} mph: {t['within_band_fraction']}; more than {DEFICIT_MPH} mph under: {t['under_3mph_fraction']}", "",
            f"## Deficits (> {DEFICIT_MPH} mph under the contract for > {DEFICIT_S} s)", "",
            f"{d['count']} episodes, {d['unexplained']} without an evidence-backed reason ({d['unexplained_seconds']} s unexplained).", "",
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
            f"- labelled controls matched: {len(s['labelled'])}; newly missed stops: {s['newly_missed']}", "", "## Lead", "",
            f"- {le['episodes']} closing episodes; min gap {le['min_gap_m']} m; min TTC {le['min_ttc_s']} s; FCW episodes {le['fcw_episodes']}"]
  if le["matched"]:
    lines.append(f"- against baseline: {le['matched']} matched; gap worse {le['gap_worse']}, TTC worse {le['ttc_worse']}, "
                 + f"brake onset later {le['onset_later']}")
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
              + f"target source match {rep['target_source_match']}; SLA state match {rep['sla_state_match']}"]
  lines += ["", "Offline evidence on recorded inputs, not road validation."]
  return "\n".join(lines) + "\n"
