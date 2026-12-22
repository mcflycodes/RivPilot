"""Build gate verdicts: what counts as a change between two builds, and what is out of bounds on its own.

Two independent checks per scenario:

  difference  A metric that moved from the baseline by more than its tolerance. A move is a failure unless the
              change under test declared it (declared metrics are listed, not failed). Moves in either
              direction count: an improvement nobody intended is still an unexplained change.
  bounds      Limits a build has to meet whatever the baseline did. They are checked on the candidate. A limit
              the baseline misses as well is reported as known and does not fail the scenario, so the gate
              stays usable while a known fault is open; strict mode fails those too.
              Bounds on recorded behaviour only apply to the build that made the recording.

A metric that cannot be worked out for a scenario (no stop in the window, no lead, signal missing) is skipped
and shown as such. Skipped is not passed.
"""
import fnmatch
import math
from collections.abc import Mapping

from tools.rivpilot.gate import metrics
from tools.rivpilot.gate.metrics import Signals

# How far a metric may move between builds before it counts. First values; tune on real gated builds.
TOLERANCES = {
  # frame by frame, candidate minus baseline
  "wire_angle_diff_median": 0.1,           # deg
  "wire_angle_diff_mean": 0.1,
  "wire_angle_diff_highway_median": 0.1,
  "wire_angle_diff_p95abs": 1.5,
  "curvature_diff_median": 0.0002,         # 1/m
  "curvature_diff_p95abs": 0.002,
  "accel_request_diff_median": 0.1,        # m/s^2
  "accel_request_diff_p95abs": 0.3,
  "plan_accel_diff_median": 0.1,
  "plan_accel_diff_p95abs": 0.3,
  "angle_channel_mismatch_share": 0.01,
  "torque_channel_mismatch_share": 0.01,
  "lead_mismatch_share": 0.02,
  "lead_range_diff_p95abs": 2.0,           # m
  "angle_offset_diff_end": 0.2,            # deg
  # per build numbers, candidate minus baseline
  "assist_off_longest_s": 0.05,
  "assist_off_below_limit_longest_s": 0.05,
  "assist_off_share": 0.01,
  "assist_off_past_limit_share": 0.01,
  "angle_channel_share": 0.02,
  "torque_channel_share": 0.02,
  "angle_cmd_rate_peak": 20.0,             # deg/s
  "angle_cmd_reversals": 1.0,
  "angle_start_step_max": 2.0,             # deg
  "torque_cmd_peak": 30.0,
  "accel_request_min": 0.3,
  "plan_accel_min": 0.3,
  "brake_onset_s": 0.3,
  "no_brake_onset": 0.5,
  "required_decel_at_onset": 0.3,
  "onset_ttc_s": 0.3,
  "required_decel_peak": 0.3,
  "lead_select_s": 0.3,
  "lead_select_range_m": 5.0,
  "lead_missing_after_select_s": 0.2,
  "lead_present_share": 0.02,
  "angle_offset_deg_end": 0.2,
  "angle_offset_average_deg_end": 0.2,
  "curvature_abs_peak": 0.002,
}
PAIRED = {name for name in TOLERANCES if "_diff_" in name or name.endswith("_mismatch_share")}
# a control scenario is one where nothing should change at all
CONTROL_SCALE = 0.25

EVERY_KIND = {"assist_off_below_limit_longest_s": {"max": 0.1}}
# Absolute limits per scenario kind, checked on what the build asked for on the logged inputs.
BOUNDS = {
  "red_light": {"required_decel_at_onset": {"max": 2.5}, "required_decel_peak": {"max": 3.0}},
  "stop_sign": {"required_decel_at_onset": {"max": 2.5}, "required_decel_peak": {"max": 3.0}},
  "stopped_lead": {"onset_ttc_s": {"min": 4.0}, "required_decel_peak": {"max": 3.0}, "min_stop_gap_m": 3.0},
  "sharp_turn": {"assist_off_longest_s": {"max": 0.2}},
  "crawl": {"angle_cmd_rate_peak": {"max": 180.0}, "angle_cmd_reversals": {"max": 3.0}},
  "green_light": {"accel_request_min": {"min": -1.0}},
  "lane_keep": {},
  "control": {},
}
# Limits on what the truck did in the recording. Only the build that recorded the scenario is held to them.
RECORDED_BOUNDS = {
  "lane_keep": {"lane_offset_abs_median_m": {"max": 0.20}, "lane_offset_abs_p95_m": {"max": 0.40}},
  "crawl": {"wheel_rate_peak": {"max": 180.0}, "wheel_reversals": {"max": 3.0}},
  "sharp_turn": {"wheel_rate_peak": {"max": 300.0}},
  "red_light": {"driver_braked": {"max": 0.0}, "measured_decel_peak": {"max": 3.0}},
  "stop_sign": {"driver_braked": {"max": 0.0}, "measured_decel_peak": {"max": 3.0}},
  "stopped_lead": {"driver_braked": {"max": 0.0}, "measured_decel_peak": {"max": 3.0}},
}
SETTINGS = ("min_stop_gap_m", "steer_limit_deg")


def finite(x) -> bool:
  return isinstance(x, int | float) and math.isfinite(x)


def merged_bounds(table: Mapping, manifest: Mapping, scenario: Mapping, key: str) -> dict:
  kind = scenario["kind"]
  out = dict(EVERY_KIND) if key == "bounds" else {}
  out.update(table.get(kind, {}))
  out.update(manifest.get(key, {}).get(kind, {}))
  out.update(scenario.get(key, {}) if key == "bounds" else {})
  return out


def check_bound(value, limit: Mapping) -> str:
  if not finite(value):
    return "skipped"
  if "max" in limit and value > limit["max"]:
    return "fail"
  if "min" in limit and value < limit["min"]:
    return "fail"
  return "pass"


def is_declared(declared: list[Mapping], scenario: Mapping, metric: str) -> str | None:
  for entry in declared:
    scope = entry.get("scenario") or entry.get("kind") or "*"
    if (fnmatch.fnmatch(scenario["id"], scope) or fnmatch.fnmatch(scenario["kind"], scope)) and fnmatch.fnmatch(metric, entry.get("metric", "*")):
      return entry.get("reason", "declared")
  return None


def same_commit(a: str | None, b: str | None) -> bool:
  return bool(a) and bool(b) and (str(a).startswith(str(b)) or str(b).startswith(str(a)))


def evaluate(scenario: Mapping, manifest: Mapping, base: Signals, cand: Signals, declared: list[Mapping],
             commits: Mapping[str, str | None] | None = None, strict: bool = False) -> dict:
  """Everything the report says about one scenario."""
  commits = commits or {}
  bounds = merged_bounds(BOUNDS, manifest, scenario, "bounds")
  settings = {k: bounds.pop(k) for k in SETTINGS if k in bounds}
  per_build = {"baseline": metrics.build_metrics(base, scenario, settings), "candidate": metrics.build_metrics(cand, scenario, settings)}
  paired = metrics.paired_metrics(base, cand, scenario)
  recorded = metrics.recorded_metrics(cand, scenario)

  tolerances = {**TOLERANCES, **manifest.get("tolerances", {}), **scenario.get("tolerances", {})}
  scale = CONTROL_SCALE if scenario["kind"] == "control" else 1.0
  rows = []
  for name in sorted(set(per_build["candidate"]) | set(paired)):
    if name in paired:
      b, c, delta = None, None, paired[name]
    else:
      b, c = per_build["baseline"].get(name), per_build["candidate"].get(name)
      delta = c - b if isinstance(b, int | float) and isinstance(c, int | float) and finite(b) and finite(c) else None
      if delta is None and finite(b) != finite(c):
        # the metric exists for one build only: one of them braked, found a lead or steered and the other did not
        delta = math.inf
    tolerance = tolerances.get(name)
    if tolerance is None:
      status = "info"
    elif delta is None or (isinstance(delta, float) and math.isnan(delta)):
      status = "skipped"
    elif abs(delta) <= tolerance * scale:
      status = "same"
    else:
      reason = is_declared(declared, scenario, name)
      status = "declared" if reason else "moved"
    rows.append({"metric": name, "baseline": b, "candidate": c, "delta": None if delta is None or not math.isfinite(delta) else delta,
                 "appeared": delta is not None and math.isinf(delta), "tolerance": None if tolerance is None else tolerance * scale, "status": status})

  checks = []
  for name, limit in bounds.items():
    b, c = per_build["baseline"].get(name), per_build["candidate"].get(name)
    checks.append({"metric": name, "limit": dict(limit), "baseline": b, "candidate": c, "on": "replay",
                   "baseline_status": check_bound(b, limit), "status": check_bound(c, limit)})
  recorded_by = scenario.get("recorded_commit")
  for name, limit in merged_bounds(RECORDED_BOUNDS, manifest, scenario, "recorded_bounds").items():
    value = recorded.get(name)
    result = check_bound(value, limit)
    by_candidate = same_commit(recorded_by, commits.get("candidate"))
    by_baseline = same_commit(recorded_by, commits.get("baseline"))
    checks.append({"metric": name, "limit": dict(limit), "baseline": value if by_baseline else None, "candidate": value if by_candidate else None,
                   "recorded": value, "on": "recording", "baseline_status": result if by_baseline else "not this build",
                   "status": result if by_candidate else "not this build"})

  fidelity = {}
  for label, sig in (("baseline", base), ("candidate", cand)):
    if same_commit(recorded_by, commits.get(label)):
      own = metrics.paired_metrics(sig, sig, scenario, prefixes=("log", "out"))
      fidelity[label] = {k: own[k] for k in ("angle_channel_mismatch_share", "torque_channel_mismatch_share", "wire_angle_diff_p95abs",
                                             "accel_request_diff_median", "accel_request_diff_p95abs", "plan_accel_diff_p95abs", "lead_mismatch_share")}

  moved = [r["metric"] for r in rows if r["status"] == "moved"]
  out_of_bounds = [c["metric"] for c in checks if c["status"] == "fail"]
  existing = [c["metric"] for c in checks if c["status"] == "fail" and c["baseline_status"] == "fail"]
  new = [m for m in out_of_bounds if m not in existing]
  bounds_failed = bool(out_of_bounds) if strict else bool(new)
  return {
    "id": scenario["id"], "kind": scenario["kind"], "note": scenario.get("note", ""),
    "difference": "FAIL" if moved else "PASS",
    "bounds": "FAIL" if bounds_failed else "KNOWN" if out_of_bounds else "PASS",
    "verdict": "FAIL" if moved or bounds_failed else "PASS",
    "moved": moved,
    "declared": [r["metric"] for r in rows if r["status"] == "declared"],
    "out_of_bounds": out_of_bounds,
    "existing": existing,
    "metrics": rows, "checks": checks, "recorded": recorded, "fidelity": fidelity,
  }
