"""Markdown report over a set of planner_oracle runs, derived from their metrics only.

Every sentence that states an outcome is computed from the runs' acceptance statuses, counts and coverage; the method
and limitation paragraphs state no result. The owner-episode windows are rendered only from an explicit spec (route,
named log-time ranges) that is checked against the runs' frames. No path, number or verdict is hard-coded.

  uv run --no-sync python -m tools.rivpilot.replay.oracle_report OUT_DIR REPORT.md [--main REF] [--head SHA] [--windows spec.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

from tools.rivpilot.replay import oracle_metrics as om

PASS, FAIL, INCONCLUSIVE = om.PASS, om.FAIL, om.INCONCLUSIVE
WINDOW_KEYS = ("v_start", "v_end", "v_min", "v_rec_end", "contract", "v_target", "a_mean", "a_min", "model_ctl", "e2e_src", "lead_src",
               "sla_active", "combined_reason", "evidence", "guard_alert", "guard_recovery", "winner")


def load_runs(out_dir: Path) -> dict[tuple[str, str], dict]:
  """{(route, config): metrics} for every OUT/<route>/<config>/<route>/metrics.json."""
  runs = {}
  for route_dir in sorted(p for p in Path(out_dir).iterdir() if p.is_dir()):
    for cfg in sorted(p for p in route_dir.iterdir() if p.is_dir()):
      path = cfg / route_dir.name / "metrics.json"
      if path.is_file():
        runs[(route_dir.name, cfg.name)] = json.loads(path.read_text())
  return runs


def _f(value) -> float:
  try:
    return float(value)
  except (TypeError, ValueError):
    return float("nan")


def _frac(rows, pred) -> float | None:
  return round(sum(1 for r in rows if pred(r)) / len(rows), 3) if rows else None


def _top(values, n=3) -> str:
  counts: dict[str, int] = {}
  for v in values:
    counts[str(v)] = counts.get(str(v), 0) + 1
  total = sum(counts.values())
  return ", ".join(f"{k} {v / total:.2f}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:n]) if total else ""


def window_figures(rows: list[dict]) -> dict | None:
  act = [r for r in rows if r.get("long_active") == "True" and r.get("gas") == "False" and r.get("brake") == "False"]
  if not act:
    return None
  a = [_f(r["a_target"]) for r in act]
  return {"frames": len(act), "v_start": round(_f(act[0]["v_ego"]) * om.MPH, 1), "v_end": round(_f(act[-1]["v_ego"]) * om.MPH, 1),
          "v_min": round(min(_f(r["v_ego"]) for r in act) * om.MPH, 1), "v_rec_end": round(_f(act[-1]["v_rec"]) * om.MPH, 1),
          "contract": round(statistics.mean(_f(r["contract_target"]) for r in act) * om.MPH, 1),
          "v_target": round(statistics.mean(_f(r["v_target"]) for r in act) * om.MPH, 1),
          "a_mean": round(statistics.mean(a), 3), "a_min": round(min(a), 2),
          "model_ctl": _frac(act, lambda r: r.get("model_controls") == "True"), "e2e_src": _frac(act, lambda r: r.get("plan_source") == "e2e"),
          "lead_src": _frac(act, lambda r: str(r.get("plan_source", "")).startswith("lead")),
          "sla_active": _frac(act, lambda r: r.get("sla_active") == "True"), "combined_reason": _top(r.get("reason", "") for r in act),
          "evidence": _top(r.get("evidence", "") for r in act), "guard_alert": _frac(act, lambda r: r.get("guard_alert") == "True"),
          "guard_recovery": _frac(act, lambda r: r.get("guard_recovery") == "True"), "winner": _top(r.get("winner", "") for r in act)}


def windows_table(frames_by_config: dict[str, list[dict]], spec: dict) -> str:
  """Per-window figures for every configuration, from an explicit spec {"route": ..., "windows": {name: (t_from, t_to)}}
  checked against the rows: a window with no frames in a run says so, a spec for another route renders nothing."""
  routes = {str(r.get("route")) for rows in frames_by_config.values() for r in rows[:1]}
  if routes and spec.get("route") not in routes:
    return f"windows skipped: spec names route {spec.get('route')}, runs are {', '.join(sorted(routes))}"
  lines = []
  for name, (lo, hi) in spec.get("windows", {}).items():
    lines += ["", f"#### {name} (log time {lo}-{hi} s)", "", "| config | " + " | ".join(WINDOW_KEYS) + " |", "|---|" + "---|" * len(WINDOW_KEYS)]
    for cfg, rows in sorted(frames_by_config.items()):
      fig = window_figures([r for r in rows if lo <= _f(r["t"]) <= hi])
      if fig is None:
        lines.append(f"| {cfg} | {name}: no frames with the run in charge |")
      else:
        lines.append(f"| {cfg} | " + " | ".join(str(fig[k]) for k in WINDOW_KEYS) + " |")
  return "\n".join(lines).strip()


def _fmt(value) -> str:
  if value is None:
    return "-"
  if isinstance(value, float):
    return "-" if value != value or value in (float("inf"), float("-inf")) else f"{value:.1f}" if abs(value) >= 10 else f"{value:.2f}"
  return str(value)


def render(runs: dict[tuple[str, str], dict], main_ref: str = "", head: str = "", windows: str = "", notes: str = "") -> str:
  """The report. `windows` is a pre-rendered windows_table() result, `notes` private context prose placed verbatim."""
  L: list[str] = []
  w = L.append
  w("# Planner replay oracle: acceptance replays")
  w("")
  w(f"Generated from {len(runs)} runs' metrics.json by oracle_report.py; code head `{head}`, main `{main_ref}`.")
  if notes:
    w("")
    w(notes.strip())
  w("")
  w("## Acceptance matrix")
  w("")
  w("| route | recorded by | config | mode | overall | deficits | tracking | lead | stops | contract | evidence |")
  w("|---|---|---|---|---|---|---|---|---|---|---|")
  counts: dict[str, int] = {}
  for (r, c), m in sorted(runs.items()):
    a = m["acceptance"]
    rb = m["run"].get("recorded_by") or {}
    counts[a["overall"]] = counts.get(a["overall"], 0) + 1
    evidence = "eligible" if a.get("evidence", {}).get("eligible") else "diagnostic"
    w(f"| {r} | {rb.get('version', '-')} {str(rb.get('git_commit', ''))[:9]} | {c} | {m['run'].get('mode')} | **{a['overall']}** | " +
      f"{a.get('deficits')} | {a.get('tracking')} | {a.get('lead')} | {a.get('stops')} | {a.get('contract')} | {evidence} |")
  w("")
  w(f"Runs: {len(runs)}; overall " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + ".")
  passing = [f"{r}/{c}" for (r, c), m in sorted(runs.items()) if m["acceptance"]["overall"] == PASS]
  w(f"{len(passing)} run(s) pass overall: {', '.join(passing)}." if passing else "No run passes overall.")
  by_status: dict[str, list[str]] = {}
  for (r, c), m in sorted(runs.items()):
    for key in ("deficits", "tracking", "lead", "stops", "contract"):
      by_status.setdefault(f"{key}:{m['acceptance'].get(key)}", []).append(f"{r}/{c}")
  failing_deficits = by_status.get(f"deficits:{FAIL}", [])
  w(("Deficit criterion failed by: " + ", ".join(failing_deficits) + ".") if failing_deficits else "no configuration fails the deficit criterion.")
  for key in ("lead", "stops", "contract", "tracking"):
    inc = by_status.get(f"{key}:{INCONCLUSIVE}", [])
    if inc:
      reasons = sorted({m["acceptance"]["reasons"][key] for (r, c), m in runs.items() if m["acceptance"].get(key) == INCONCLUSIVE})
      w(f"{key} inconclusive on {len(inc)} run(s): " + "; ".join(reasons) + ".")
  diag = [f"{r}/{c}" for (r, c), m in sorted(runs.items()) if not m["acceptance"].get("evidence", {}).get("eligible")]
  if diag:
    problems = sorted({p for (r, c), m in runs.items() for p in m["acceptance"].get("evidence", {}).get("problems", [])})
    w(f"Diagnostic only ({len(diag)} run(s), not acceptance evidence): " + "; ".join(problems) + ".")
  w("")
  w("## Per run")
  w("")
  w("| route | config | tracking mean mph | in band | deficit s | unexplained s | announced s | silent s | longest silent s | silent > deadline | " +
    "contract frames | violations | lead matched/unmatched | lead regressions | crossings | stops autonomous | newly missed | reproduction within tol |")
  w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
  for (r, c), m in sorted(runs.items()):
    t, di, cc, le, st, rep = m["tracking"], m["deficit_intervals"], m["contract"], m["lead"], m["stops"], m["reproduction"]
    regressions = le.get("missing_braking", 0) + le.get("gap_worse", 0) + le.get("ttc_worse", 0) + le.get("onset_later", 0)
    w(f"| {r} | {c} | {_fmt(t.get('mean_mph'))} | {_fmt(t.get('within_band_fraction'))} | {di['deficit_seconds']} | {di['unexplained_seconds']} | " +
      f"{di['announced_seconds']} | {di['silent_seconds']} | {di['longest_silent_s']} | **{di['silent_over_deadline']}** | {cc['frames_checked']} | " +
      f"{cc['violations']} | {le.get('matched')}/{le.get('unmatched')} | {regressions} | {le.get('crossings')} | {st.get('autonomous_count')} | " +
      f"{st.get('newly_missed')} | {_fmt(rep.get('a_target_within_tol'))} |")
  closed = {(r, c): m for (r, c), m in sorted(runs.items()) if m["run"].get("mode") == "closed" and m["run"].get("counterfactual")}
  w("")
  if closed:
    w("## Closed-loop counterfactual")
    w("")
    w("| config | max speed divergence mph | re-syncs | invalid-scene frames | crossings | min separation at crossing m |")
    w("|---|---|---|---|---|---|")
    for (_, c), m in closed.items():
      cf = m["run"]["counterfactual"]
      w(f"| {c} | {_fmt(cf.get('max_speed_divergence_mph'))} | {cf.get('resyncs')} | {cf.get('lead_scene_invalid_frames')} | {cf.get('lead_crossings')} | " +
        f"{_fmt(cf.get('lead_crossing_min_separation_m'))} |")
  else:
    w("No closed-loop run in this set.")
  if windows:
    w("")
    w("## Episode windows")
    w("")
    w(windows)
  w("")
  w("## Method and limitations (no result in this section)")
  w("")
  w("Each run replays the recorded drive through the production longitudinal stack (planner_oracle.py) and is judged by oracle_metrics.py: " +
    "deficits (contiguous unexplained time without a guard announcement, 5 s deadline), tracking (settled, healthy, no-reason frames within " +
    "+/-1 mph), lead safety (one to one on the baseline's episode log times, complete coverage required), stops (recorded held stops and " +
    "labelled controls), contract (Assist-on targets against min(selection, limit + offset, ceiling)); a run is acceptance evidence only " +
    "with the production solver, its recorded plans paired and, closed loop, no crossed lead; otherwise its figures are diagnostic. Open-loop " +
    "gaps and TTCs are recorded geometry; closed-loop model outputs are the recorded frames (counterfactual).")
  return "\n".join(L) + "\n"


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("out_dir", type=Path)
  parser.add_argument("report", type=Path)
  parser.add_argument("--main", default="")
  parser.add_argument("--head", default="")
  parser.add_argument("--windows", type=Path, help="JSON {route, windows: {name: [t_from, t_to]}} rendered from the runs' frames.csv")
  parser.add_argument("--notes", type=Path, help="private context prose placed verbatim under the header")
  args = parser.parse_args(argv)
  runs = load_runs(args.out_dir)
  windows = ""
  if args.windows:
    spec = json.loads(args.windows.read_text())
    frames = {}
    for (route, cfg) in runs:
      if route == spec.get("route"):
        with (args.out_dir / route / cfg / route / "frames.csv").open(newline="") as f:
          frames[cfg] = list(csv.DictReader(f))
    windows = windows_table(frames, spec)
  notes = args.notes.read_text() if args.notes else ""
  args.report.write_text(render(runs, main_ref=args.main, head=args.head, windows=windows, notes=notes))
  print(f"{args.report}: {len(runs)} runs", file=sys.stderr)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
