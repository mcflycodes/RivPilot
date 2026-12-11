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


def tracking_stretches(rows: list[dict], n: int = 3, max_gap_s: float = 0.5) -> list[dict]:
  """The longest contiguous stretches of settled, healthy, no-reason frames outside the +/-1 mph band, with the
  configuration state in their middle: what the stack was doing while the speed sat off the target."""
  contexts = om._contexts(rows)
  stretches: list[dict] = []
  cur = None
  for r, c in zip(rows, contexts, strict=True):
    contract, v = _f(r["contract_target"]), _f(r["v_ego"])
    if not (c["settled"] and contract > 0. and _f(r["v_ego"]) == _f(r["v_ego"])) or om.reasons(r, c):
      continue
    err = (contract - v) * om.MPH
    t = _f(r["t"])
    if abs(err) <= om.TRACK_BAND_MPH:
      continue
    if cur and t - cur["t_end"] <= max_gap_s:
      cur["t_end"] = t
      cur["errs"].append(err)
      cur["rows"].append(r)
    else:
      cur = {"t0": t, "t_end": t, "errs": [err], "rows": [r]}
      stretches.append(cur)
  out = []
  for st in sorted(stretches, key=lambda x: -len(x["errs"]))[:n]:
    r0, rm = st["rows"][0], st["rows"][len(st["rows"]) // 2]
    out.append({"segment": int(r0["segment"]), "seg_s": round(_f(r0["seg_s"]), 1), "seconds": round(len(st["errs"]) * om.DT, 1),
                "mean_error_mph": round(sum(st["errs"]) / len(st["errs"]), 1), "contract_mph": round(_f(rm["contract_target"]) * om.MPH, 1),
                "v_mph": round(_f(rm["v_ego"]) * om.MPH, 1), "v_rec_mph": round(_f(rm["v_rec"]) * om.MPH, 1),
                "target_source": rm.get("target_source"), "winner": rm.get("winner"), "model_controls": rm.get("model_controls"),
                "arbiter": rm.get("reason"), "guard": rm.get("guard_state"), "a_target": round(_f(rm["a_target"]), 2)})
  return out


def stretches_table(frames_by_run: dict[tuple[str, str], list[dict]]) -> str:
  lines = ["| route | config | segment | at s | seconds | mean error mph | contract mph | speed mph | recorded mph | target source | winner | " +
           "model in | arbiter | guard | aTarget |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
  for (route, cfg), rows in sorted(frames_by_run.items()):
    for st in tracking_stretches(rows):
      lines.append(f"| {route} | {cfg} | {st['segment']} | {st['seg_s']} | {st['seconds']} | {st['mean_error_mph']:+.1f} | {st['contract_mph']} | " +
                   f"{st['v_mph']} | {st['v_rec_mph']} | {st['target_source']} | {st['winner']} | {st['model_controls']} | {st['arbiter']} | " +
                   f"{st['guard']} | {st['a_target']:+.2f} |")
  return "\n".join(lines) if len(lines) > 2 else "no off-band stretch in any closed-loop run"


def _participant_evidence(p: dict) -> str:
  """The honest coverage of one participant: the baseline's own evidence (observed frames of its interval, longest unobserved run,
  closest-approach tail) when it is not complete, and this run's observations the baseline has no evidence for."""
  e = p.get("baseline_evidence") or {}
  out = ""
  thin_tail = e.get("tail_observed") is not None and e["tail_observed"] < e.get("tail_expected", 0)
  if e and (e.get("observed_frames", 0) < e.get("interval_frames", 0) or thin_tail):
    out += (f", baseline observed it on {e['observed_frames']} of {e['interval_frames']} frames of its interval (longest unobserved run "
            + f"{_fmt(e.get('longest_gap_s'))} s" + (f", tail {e['tail_observed']} of {e['tail_expected']}" if e.get("tail_observed") is not None else "") + ")"
            + ("" if e.get("adequate") else ": inadequate, same-input diagnostic only"))
  if p.get("duplicate_of"):
    out += f", shown to be the reading of {p['duplicate_of']} (diagnostic)"
  if p.get("unpaired_observed_frames"):
    out += f", observed by this run on {p['unpaired_observed_frames']} frames the baseline has no evidence for"
  if p.get("unpaired_ambiguous_frames"):
    out += f", an unidentified lead on {p['unpaired_ambiguous_frames']} such frames"
  return out


def lead_delta_line(d: dict) -> str:
  """One judged encounter: the verdict, then both sides' absolute figures (minimum gap, time headway, closure speed,
  minimum TTC, brake onset, peak braking) next to the deltas, and the plant's divergence at the brake onset and its
  maximum over the window, each labelled as such."""
  b, c = d.get("baseline_judged_span") or d.get("baseline") or {}, d.get("candidate") or {}
  base = d.get("baseline") or {}
  def side(x):
    return (f"min gap {_fmt(x.get('min_gap_m'))} m, headway {_fmt(x.get('min_headway_s'))} s, closure {_fmt(x.get('closure_mps'))} m/s, "
            + f"min TTC {_fmt(x.get('min_ttc_s'))} s, onset {_fmt(x.get('brake_onset_s'))} s, peak braking {_fmt(x.get('min_a_target'))} m/s^2")
  out = (f"segment {d['segment']} at {d['seg_s']} s: {d['result']}; deltas gap {_fmt(d.get('gap_m'))} m, TTC {_fmt(d.get('ttc_s'))} s, "
         + f"onset {_fmt(d.get('onset_s'))} s; baseline [{side(b)}]; this run [{side(c)}]")
  if c.get("scene") in ("valid", "diverged", "unknown"):
    out += (f"; divergence at onset {_fmt(c.get('position_divergence_at_onset_m'))} m / {_fmt(c.get('speed_divergence_at_onset_mph'))} mph, "
            + f"maximum over the window {_fmt(c.get('max_position_divergence_m'))} m / {_fmt(c.get('max_speed_divergence_mph'))} mph "
            + f"(scene {c.get('scene')}); baseline scene {base.get('scene')}, its maximum {_fmt(base.get('max_position_divergence_m'))} m / "
            + f"{_fmt(base.get('max_speed_divergence_mph'))} mph")
    h = d.get("history") or {}
    if h:
      out += (f"; plants apart by up to {_fmt(h.get('max_position_m'))} m / {_fmt(h.get('max_speed_mph'))} mph over the window frames before "
              + "the scene bound" + (f", comparable until log t {h.get('comparable_until_t')}" if h.get("comparable_until_t") is not None else ""))
  else:
    out += "; recorded geometry"
  parts = d.get("participants") or []
  if len(parts) > 1 or any(p.get("gap_worse") or p.get("ttc_worse") or p.get("unpaired_observed_frames")
                           or (p.get("baseline_evidence") or {}).get("adequate") is False for p in parts):
    out += "; participants: " + ", ".join(
      f"{p['label']} [gap {_fmt((p.get('baseline') or {}).get('min_gap_m'))} -> {_fmt((p.get('candidate') or {}).get('min_gap_m'))} m, "
      + f"TTC {_fmt((p.get('baseline') or {}).get('min_ttc_s'))} -> {_fmt((p.get('candidate') or {}).get('min_ttc_s'))} s"
      + (", gap worse" if p.get("gap_worse") else "") + (", TTC worse" if p.get("ttc_worse") else "")
      + _participant_evidence(p) + "]" for p in parts)
  extra = d.get("candidate_only") or {}
  if extra.get("unevaluable"):
    out += f"; {extra['unevaluable']} flagged observations of this run without finite range or speed and no baseline participant"
  if extra.get("observations"):
    out += (f"; {extra['observations']} observations of this run without baseline correspondence ({extra.get('closing', 0)} closing; "
            + f"min gap {_fmt(extra.get('min_gap_m'))} m, min TTC {_fmt(extra.get('min_ttc_s'))} s)")
  diag = d.get("candidate_full_window_diagnostic")
  if diag:
    out += (f"; DIAGNOSTIC over the whole window, not judged: min gap {_fmt(diag.get('min_gap_m'))} m, headway {_fmt(diag.get('min_headway_s'))} s, "
            + f"closure {_fmt(diag.get('closure_mps'))} m/s, min TTC {_fmt(diag.get('min_ttc_s'))} s, onset {_fmt(diag.get('brake_onset_s'))} s, "
            + f"peak braking {_fmt(diag.get('min_a_target'))} m/s^2 on {diag.get('lead_frames')} closing of {diag.get('frames')} frames")
  if d.get("coverage"):
    out += f"; coverage: {d['coverage']}"
  return out


def _fmt(value) -> str:
  if value is None:
    return "-"
  if isinstance(value, float):
    return "-" if value != value or value in (float("inf"), float("-inf")) else f"{value:.1f}" if abs(value) >= 10 else f"{value:.2f}"
  return str(value)


def identities(runs: dict[tuple[str, str], dict], now: dict | None) -> dict:
  """The identities behind the evidence, derived from the records: the replay code and solver build each run's
  frames came from, the fidelity reference each cites, the evaluator that scored the frames, and the checkout this
  report is generated in; with every run whose replay or evaluator identity is not the report's."""
  replay, evaluators, fidelity, build_dirs = {}, {}, {}, {}
  mismatched_replay, mismatched_evaluator, reevaluated = [], [], []
  now = now or {}
  for (route, cfg), m in sorted(runs.items()):
    run = m.get("run") or {}
    native = run.get("native_solver") or {}
    ident = native.get("source_identity") or {}
    key = (str(ident.get("commit"))[:9], str(ident.get("tree_hash"))[:12]) if ident else ("-", "-")
    replay.setdefault(key, []).append(f"{route}/{cfg}")
    if native.get("file_hashes"):
      build_dirs.setdefault(str(native["file_hashes"].get("acados_ocp_solver_pyx.so"))[:12], []).append(f"{route}/{cfg}")
    fid = native.get("fidelity") or {}
    ref = (fid.get("reference") or {}).get("source_identity") or {}
    if fid:
      fidelity.setdefault((str(ref.get("commit"))[:9] if ref else "-", str(fid.get("from") or "own run")), []).append(f"{route}/{cfg}")
    ev = run.get("evaluation") or {}
    evaluators.setdefault(str(ev.get("evaluator_hash"))[:12], []).append(f"{route}/{cfg}")
    if now.get("tree_hash") and ident.get("tree_hash") != now.get("tree_hash"):
      mismatched_replay.append(f"{route}/{cfg}")
    if now.get("evaluator_hash") and ev.get("evaluator_hash") != now.get("evaluator_hash"):
      mismatched_evaluator.append(f"{route}/{cfg}")
    if ev.get("reevaluated"):
      reevaluated.append(f"{route}/{cfg}")
  return {"replay": replay, "builds": build_dirs, "fidelity": fidelity, "evaluators": evaluators, "now": now,
          "mismatched_replay": mismatched_replay, "mismatched_evaluator": mismatched_evaluator, "reevaluated": reevaluated}


def identity_section(ids: dict) -> list[str]:
  now = ids["now"]
  L = ["## Identities (derived from the run records)", ""]
  L.append(f"- Report generated in checkout `{str(now.get('commit'))[:9]}` (replay tree `{str(now.get('tree_hash'))[:12]}`, evaluator "
           + f"`{str(now.get('evaluator_hash'))[:12]}`, {'clean' if now.get('clean') else 'DIRTY'})." if now else "- Report checkout identity: not recorded.")
  for key, members in sorted(ids["replay"].items()):
    L.append(f"- Frames replayed on commit `{key[0]}`, replay tree `{key[1]}` (solver built from the same identity when verified): "
             + f"{len(members)} run(s).")
  for key, members in sorted(ids["builds"].items()):
    L.append(f"- Solver binding sha256 `{key}`: {len(members)} run(s).")
  for key, members in sorted(ids["fidelity"].items()):
    L.append(f"- Fidelity reference replayed on commit `{key[0]}` from `{key[1]}`: {len(members)} run(s).")
  for key, members in sorted(ids["evaluators"].items()):
    L.append(f"- Evaluated by evaluator `{key}`: {len(members)} run(s).")
  if ids["mismatched_replay"]:
    L.append(f"- **WARNING: {len(ids['mismatched_replay'])} run(s) were replayed on other replay code than this report's checkout**: "
             + ", ".join(ids["mismatched_replay"]) + ". Their eligibility stands only as recorded at replay time.")
  if ids["reevaluated"]:
    L.append(f"- **WARNING: {len(ids['reevaluated'])} run(s) were re-evaluated under other replay code than their frames came from** "
             + "(eligibility is not inherited; replay the frames on this code): " + ", ".join(ids["reevaluated"]) + ".")
  if ids["mismatched_evaluator"]:
    L.append(f"- **WARNING: {len(ids['mismatched_evaluator'])} run(s) were scored by another evaluator than this checkout's** "
             + "(regenerate the metrics): " + ", ".join(ids["mismatched_evaluator"]) + ".")
  if now and not (ids["mismatched_replay"] or ids["reevaluated"] or ids["mismatched_evaluator"]):
    L.append("- Every run's replay identity and evaluator match this report's checkout.")
  return L


def lead_invariant_section(runs: dict[tuple[str, str], dict]) -> list[str]:
  L = ["## Structural lead invariant (aTarget <= lead MPC candidate on every active lead frame)", "",
       "| route | config | mode | lead frames | active lead frames | checked | violations | clipped at ACCEL_MIN | status | worst |",
       "|---|---|---|---|---|---|---|---|---|---|"]
  for (route, cfg), m in sorted(runs.items()):
    inv = m.get("lead_invariant")
    if not inv:
      L.append(f"| {route} | {cfg} | {m['run'].get('mode')} | - | - | - | - | - | not computed | - |")
      continue
    worst = inv["worst"][0] if inv.get("worst") else None
    worst_s = (f"seg {worst['segment']} at {worst['seg_s']} s: aTarget {worst['a_target']} vs MPC {worst['a_mpc']} (+{worst['excess']})"
               if worst else "-")
    L.append(f"| {route} | {cfg} | {m['run'].get('mode')} | {inv['lead_frames']} | {inv['active_lead_frames']} | {inv['checked_frames']} | "
             + f"{inv['violations']} | {inv['clipped_at_accel_min']} | {inv['status']} | {worst_s} |")
  L.append("")
  L.append(f"Tolerance {om.LEAD_INVARIANT_TOL} m/s^2 above max(lead MPC candidate, ACCEL_MIN {om.ACCEL_MIN_CLIP}); frames with an invalid solve are "
           + "inconclusive. The rule covers the PUBLISHED PLANNER OUTPUT only: the commanded acceleration downstream (LongControl's PID "
           + "integral, its stopping ramp from the previous command, the car port's drag feedforward) can differ from aTarget; the code audit "
           + "in the notes lists those paths.")
  return L


def render(runs: dict[tuple[str, str], dict], main_ref: str = "", head: str = "", windows: str = "", notes: str = "", stretches: str = "",
           now: dict | None = None) -> str:
  """The report. `windows` and `stretches` are pre-rendered tables from the runs' frames, `notes` private context prose placed
  verbatim, `now` the report checkout's source identity (the replay and evaluator identities are derived from the records)."""
  L: list[str] = []
  w = L.append
  ids = identities(runs, now)
  w("# Planner replay oracle: acceptance replays")
  w("")
  w(f"Generated from {len(runs)} runs' metrics.json by oracle_report.py; main `{main_ref}`; report checkout `{str((now or {}).get('commit') or head)[:9]}`"
    + " (the replay, solver and evaluator identities below come from the run records, not from this label).")
  w("")
  L.extend(identity_section(ids))
  if notes:
    w("")
    w(notes.strip())
  w("")
  L.extend(lead_invariant_section(runs))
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
  w("| route | config | tracking mean mph | in band | guard: deficit s | guard: unexplained s | guard: announced s | guard: silent s | " +
    "guard: longest silent s | guard: silent > deadline (acceptance) | contract-target silent s (diagnostic) | contract-target silent > deadline | " +
    "contract frames | violations | lead matched/unmatched | lead regressions | crossings valid/post-divergence | stops autonomous | " +
    "newly missed (recorded + labelled-only) | reproduction within tol |")
  w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
  for (r, c), m in sorted(runs.items()):
    t, cc, le, st, rep = m["tracking"], m["contract"], m["lead"], m["stops"], m["reproduction"]
    gt = m.get("guard_timing") or {}  # the acceptance series: the guard's base target and the agreed predicates
    di = m["deficit_intervals"]  # the contract-target series: tracking diagnostics only
    regressions = le.get("missing_braking", 0) + le.get("gap_worse", 0) + le.get("ttc_worse", 0) + le.get("onset_later", 0)
    missed = (st.get("newly_missed") or 0) + (st.get("newly_missed_labelled_only") or 0)
    w(f"| {r} | {c} | {_fmt(t.get('mean_mph'))} | {_fmt(t.get('within_band_fraction'))} | {gt.get('deficit_seconds', '-')} | " +
      f"{gt.get('unexplained_seconds', '-')} | {gt.get('announced_seconds', '-')} | {gt.get('silent_seconds', '-')} | {gt.get('longest_silent_s', '-')} | " +
      f"**{gt.get('silent_over_deadline', '-')}** | {di['silent_seconds']} | {di['silent_over_deadline']} | {cc['frames_checked']} | " +
      f"{cc['violations']} | {le.get('matched')}/{le.get('unmatched')} | {regressions} | " +
      f"{le.get('crossings_valid', le.get('crossings'))}/{le.get('crossings_post_divergence', 0)} | {st.get('autonomous_count')} | {missed} | " +
      f"{_fmt(rep.get('a_target_within_tol'))} |")
  w("")
  w("## Every failure, with its place and cause")
  w("")
  any_fail = False
  for (r, c), m in sorted(runs.items()):
    a = m["acceptance"]
    if FAIL not in a.values():
      continue
    any_fail = True
    w(f"### {r} / {c} ({m['run'].get('mode')} loop)")
    w("")
    gt = m.get("guard_timing") or {}
    if a.get("deficits") == FAIL:
      w(f"- deficits: {a['reasons']['deficits']}")
      for iv in [iv for iv in gt.get("silent_intervals", []) if iv.get("over_deadline")]:
        w(f"  - silent {iv['seconds']} s from segment {iv['segment']} at {iv['seg_s']} s (log t {iv['t']}), span {iv['span_s']} s, " +
          f"min {iv['v_min_mph']} mph against {iv['contract_mph']} mph")
    if a.get("tracking") == FAIL:
      w(f"- tracking: {a['reasons']['tracking']}")
    if a.get("lead") == FAIL:
      w(f"- lead: {a['reasons']['lead']}")
      bad = [d for d in m["lead"].get("deltas", []) if d.get("result") not in ("ok", None) and not str(d.get("result", "")).startswith("unmatched")]
      for d in bad:
        w("  - " + lead_delta_line(d))
    if a.get("stops") == FAIL:
      w(f"- stops: {a['reasons']['stops']}")
      stops = m["stops"].get("recorded_stops", [])
      missed = [st for st in stops if st.get("early_departure") or (st.get("rec_should_stop") and not st.get("run_should_stop") and not st.get("driver_only"))]
      for st in missed:
        w(f"  - recorded stop segment {st['segment']} at {st['seg_s']} s: {st}")
    if a.get("contract") == FAIL:
      w(f"- contract: {a['reasons']['contract']}; by segment {m['contract'].get('violations_by_segment')}")
    w("")
  if not any_fail:
    w("No run fails any metric.")
    w("")
  w("## Every inconclusive result, with its reason")
  w("")
  absent = {"no baseline": "absent scenario", "no closing-lead encounter": "absent scenario", "no recorded autonomous stop": "absent scenario",
            "no active longitudinal": "absent scenario", "Assist off": "absent scenario", "only ": "insufficient evidence",
            "unmatched": "insufficient evidence", "no frames": "insufficient evidence", "no frame with the run in charge": "insufficient evidence",
            "saturation": "insufficient evidence", "another route": "insufficient evidence", "different segments": "insufficient evidence"}
  for (r, c), m in sorted(runs.items()):
    a = m["acceptance"]
    items = [(k, a["reasons"][k]) for k in ("deficits", "tracking", "lead", "stops", "contract") if a.get(k) == INCONCLUSIVE]
    if not a.get("evidence", {}).get("eligible"):
      items.append(("evidence", a["reasons"]["evidence"]))
    if not items:
      continue
    w(f"- {r} / {c}:")
    for k, reason in items:
      kind = next((v for key, v in absent.items() if key in str(reason)), "insufficient evidence")
      w(f"  - {k} ({kind}): {reason}")
  w("")
  w("## Guard announcements")
  w("")
  w("| route | config | alert episodes | alert s | uncertain-stop episodes | uncertain s | recovery s | announced deficit s | silent s |")
  w("|---|---|---|---|---|---|---|---|---|")
  for (r, c), m in sorted(runs.items()):
    g = m.get("guard_alerts") or {}
    gt = m.get("guard_timing") or {}
    w(f"| {r} | {c} | {g.get('alert_episodes')} | {g.get('alert_seconds')} | {g.get('uncertain_episodes')} | {g.get('uncertain_seconds')} | " +
      f"{g.get('recovery_seconds')} | {gt.get('announced_seconds')} | {gt.get('silent_seconds')} |")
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
  if stretches:
    w("")
    w("## Longest off-band tracking stretches (closed loop: settled, healthy, no-reason frames beyond +/-1 mph)")
    w("")
    w(stretches)
  w("")
  w("## Method and limitations (no result in this section)")
  w("")
  w("Each run replays the recorded drive through the production longitudinal stack (planner_oracle.py) and is judged by oracle_metrics.py: " +
    "deficits (contiguous unexplained time without a guard announcement, 5 s deadline), tracking (settled, healthy, no-reason frames within " +
    "+/-1 mph), lead safety (one to one on the baseline's episode log times; every lead that took part in the baseline encounter is followed " +
    "over its own interval by radar track identity across slot changes, or by slot when it has none; the run must observe it with finite " +
    "geometry on every frame the baseline observed it on, including the 1 s closest-approach tail; every observation of it in the run is " +
    "measured at any range, and one on a frame the baseline has no evidence for cannot be compared and leaves the encounter inconclusive " +
    "unless it establishes a regression, as does an unidentified lead there or any observation of the run, at any range and whether " +
    "closing or not, that no baseline observation explains (the 100 m threshold detects encounters, never limits what is judged inside " +
    "one), and so does an encounter of the run outside every baseline window; the baseline's own evidence must be adequate on its own " +
    "(no unobserved run over 0.25 s, at " +
    "least 90 % of the interval and the whole closest-approach tail observed; an identity-less lead is exempt only when positively shown " +
    "to be a covered radar track's own reading, agreeing in range and closure on every frame in both runs), otherwise the encounter is a " +
    "same-input diagnostic, never " +
    "acceptance evidence; an identity that cannot be settled is ambiguous, not evidence; any participant with a worse minimum gap or TTC " +
    "fails), stops (recorded held stops and " +
    "labelled controls), contract (Assist-on targets against min(selection, limit + offset, ceiling)), the structural lead invariant " +
    "(aTarget never above the lead MPC candidate on an active lead frame); a run is acceptance evidence only with the production solver " +
    "(verified provenance bound to the replay source tree, a passing fidelity reference), its recorded plans paired and its frames evaluated " +
    "under the replay code that produced them; otherwise its figures are diagnostic. An overall pass also needs the tracking criterion " +
    "judged here (open-loop runs of another configuration carry the recording's speed, so their tracking is not applicable and the overall " +
    "verdict is at best inconclusive). Closed loop: a crossing in a valid scene with the run in charge FAILS; one after the plant left the " +
    "validity bounds (15 m, 5 mph, half the recorded gap), with the scene unknown, or with the driver in control is INCONCLUSIVE; a lead " +
    "comparison needs both the baseline's and this run's scenes valid over the judged span and the two plants within 1 m / 1 mph of each " +
    "other, else it is confounded and INCONCLUSIVE. Open-loop gaps and TTCs are recorded geometry; closed-loop model outputs are the " +
    "recorded frames (counterfactual).")
  return "\n".join(L) + "\n"


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("out_dir", type=Path)
  parser.add_argument("report", type=Path)
  parser.add_argument("--main", default="")
  parser.add_argument("--head", default="")
  parser.add_argument("--windows", type=Path, help="JSON {route, windows: {name: [t_from, t_to]}} rendered from the runs' frames.csv")
  parser.add_argument("--notes", type=Path, help="private context prose placed verbatim under the header")
  parser.add_argument("--stretches", action="store_true", help="read every closed-loop run's frames.csv for the off-band tracking stretches")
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
  stretches = ""
  if args.stretches:
    frames = {}
    for (route, cfg), m in runs.items():
      if m["run"].get("mode") == "closed":
        with (args.out_dir / route / cfg / route / "frames.csv").open(newline="") as f:
          frames[(route, cfg)] = list(csv.DictReader(f))
    stretches = stretches_table(frames)
  args.report.write_text(render(runs, main_ref=args.main, head=args.head, windows=windows, notes=notes, stretches=stretches,
                                now=om.evaluation_identity()))
  print(f"{args.report}: {len(runs)} runs", file=sys.stderr)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
