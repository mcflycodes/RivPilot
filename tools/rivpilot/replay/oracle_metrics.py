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
EXPLAINED_FRACTION = 0.8  # per-episode label only; the acceptance counts contiguous unexplained time (below)
UNEXPLAINED_RESET_S = 1.0  # s of continuous explanation (or alert) that ends an unexplained/silent interval, as the guard's own
DEPARTURE_ACCEL = 0.1  # m/s^2 requested while the recording still stood: a departure
DEPARTURE_MIN_S = 0.5
EPISODE_PAD_S = 0.5  # s around a baseline lead episode when the same window is read in the candidate run
GAP_WORSE_M = 1.0
TTC_WORSE_S = 0.5
ONSET_LATER_S = 0.25
REPRODUCTION_TOL = 0.05  # m/s^2
LEAD_SOURCES = ("lead0", "lead1")
LEAD_COVERAGE = 0.9  # a baseline encounter counts as matched only when this share of its closing-lead frames is seen again
TRACK_PASS_FRACTION = 0.95  # settled, healthy, no-reason frames within +/-1 mph for a tracking pass
TRACK_MIN_S = 10.0  # s of judged frames below which tracking is no evidence
PAIRING_MIN = 0.99  # share of model frames with their recorded plan for the reproduction evidence to count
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
  announced = [u and _bool(r.get("guard_alert", False)) for u, r in zip(unexplained, rows, strict=True)]
  silent = [u and not a for u, a in zip(unexplained, announced, strict=True)]
  unexplained_iv = _intervals(rows, unexplained, UNEXPLAINED_RESET_S)
  silent_iv = _intervals(rows, silent, UNEXPLAINED_RESET_S)
  active = any(_bool(r["long_active"]) for r in rows)
  over = [iv for iv in silent_iv if iv["over_deadline"]]
  return {"deficit_seconds": round(sum(deficit) * DT, 1), "unexplained_seconds": round(sum(unexplained) * DT, 1),
          "announced_seconds": round(sum(announced) * DT, 1), "silent_seconds": round(sum(silent) * DT, 1),
          "unexplained_intervals": unexplained_iv, "silent_intervals": silent_iv,
          "longest_unexplained_s": max((iv["seconds"] for iv in unexplained_iv), default=0.),
          "longest_silent_s": max((iv["seconds"] for iv in silent_iv), default=0.),
          "silent_over_deadline": len(over), "deadline_s": DEFICIT_S,
          "status": FAIL if over else (PASS if active else INCONCLUSIVE),
          "status_reason": (f"{len(over)} silent interval(s) longer than {DEFICIT_S} s" if over
                            else ("no silent deficit longer than the deadline" if active else "no active longitudinal control: no evidence"))}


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
  out = {"frames": len(errors), "seconds": round(len(errors) * DT, 1),
         "mean_mph": round(mean(errors), 2) if errors else None, "median_mph": round(median(errors), 2) if errors else None,
         "p95_mph": round(_p(errors, 0.95), 2) if errors else None, "max_mph": round(max(errors), 2) if errors else None,
         "within_band_fraction": round(sum(1 for e in errors if abs(e) <= TRACK_BAND_MPH) / len(errors), 3) if errors else None,
         "under_3mph_fraction": round(sum(1 for e in errors if e > DEFICIT_MPH) / len(errors), 3) if errors else None}
  if out["seconds"] < TRACK_MIN_S:
    out["status"], out["status_reason"] = INCONCLUSIVE, f"only {out['seconds']} s of settled, healthy, no-reason frames: no tracking evidence"
  elif out["within_band_fraction"] < TRACK_PASS_FRACTION or abs(out["mean_mph"]) > TRACK_BAND_MPH:
    out["status"], out["status_reason"] = FAIL, (f"within +/-{TRACK_BAND_MPH} mph on {out['within_band_fraction']} of {out['seconds']} s "
                                                 + f"(mean {out['mean_mph']} mph)")
  else:
    out["status"], out["status_reason"] = PASS, f"within +/-{TRACK_BAND_MPH} mph on {out['within_band_fraction']} of {out['seconds']} s"
  return out


def contract_check(rows: list[dict]) -> dict:
  """Assist-on frames against the contract target. Assist off on every active frame is not applicable; an Assist-on
  frame whose target or contract is not a number is missing evidence (inconclusive), never a pass."""
  checked = violations = assist_frames = invalid = 0
  worst = 0.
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
      worst = max(worst, (target - contract) * MPH)
  out = {"frames_checked": checked, "assist_frames": assist_frames, "invalid_frames": invalid, "violations": violations,
         "worst_excess_mph": round(worst, 1), "states": _top((r["contract_state"] for r in rows), 6)}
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


def closing_lead(row: dict) -> tuple[float, float] | None:
  """(gap, lead speed) of the closing radar lead with the smaller time to collision, over leadOne and leadTwo."""
  v = _f(row["v_ego"])
  best = None
  for present, gap_key, v_key in (("lead", "lead_d", "lead_v"), ("lead2", "lead2_d", "lead2_v")):
    if not _bool(row.get(present, False)):
      continue
    gap, lead_v = _f(row.get(gap_key)), _f(row.get(v_key))
    if not (_finite(gap) and _finite(lead_v) and 0. <= gap <= LEAD_MAX_GAP_M and v - lead_v > LEAD_CLOSING_V):
      continue
    ttc = gap / (v - lead_v)
    if best is None or ttc < best[0]:
      best = (ttc, gap, lead_v)
  return None if best is None else (best[1], best[2])


def _lead_figures(window: list[dict], t0: float) -> dict:
  gaps, ttcs = [], []
  for r in window:
    lead = closing_lead(r)
    if lead is None:
      continue
    gap, lead_v = lead
    gaps.append(gap)
    ttcs.append(gap / (_f(r["v_ego"]) - lead_v))
  onset = next((round(_f(r["t"]) - t0, 2) for r in window if _f(r["a_target"]) <= BRAKE_ONSET_ACCEL), None)
  span = round((_f(window[-1]["t"]) - _f(window[0]["t"])) / DT) + 1 if window else 0
  return {"lead_frames": len(gaps), "frames": len(window), "expected_frames": span, "missing_frames": max(0, span - len(window)),
          "min_gap_m": round(min(gaps), 1) if gaps else None, "min_ttc_s": round(min(ttcs), 2) if ttcs else None,
          "brake_onset_s": onset, "min_a_target": round(min(_f(r["a_target"]) for r in window), 2),
          "fcw": any(_bool(r["fcw"]) for r in window), "sources": _top(r["plan_source"] for r in window),
          "crossed": any(_bool(r.get("lead_crossed", False)) for r in window),
          "crossings": sum(int(_f(r.get("lead_crossings", 1 if _bool(r.get("lead_crossed", False)) else 0)) or 0) for r in window),
          "scene_invalid_frames": sum(1 for r in window if _bool(r.get("lead_scene_invalid", False)))}


def lead_episodes(rows: list[dict]) -> list[dict]:
  flags = [_bool(row["long_active"]) and closing_lead(row) is not None for row in rows]
  out = []
  for start, end in _episodes(rows, flags, LEAD_MIN_S, 0.5):
    window = rows[start:end + 1]
    t0 = _f(window[0]["t"])
    out.append({"segment": int(window[0]["segment"]), "seg_s": round(_f(window[0]["seg_s"]), 1), "duration_s": round(_f(window[-1]["t"]) - t0 + DT, 2),
                "t_start": t0, "t_end": _f(window[-1]["t"]), **_lead_figures(window, t0)})
  return out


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
  """Lead safety against the baseline run, one to one on the baseline's timeline: each baseline closing episode is read
  back over the same log times in this run, whether or not this run's own detector found one there.
  Missing braking where the baseline braked, a worse minimum gap or TTC, a later brake onset (both measured from the
  baseline episode's start) or a crossed lead fail, whatever else the window holds. A window is matched only with
  complete evidence: every frame of the baseline episode present, no invalid-scene frame, and the closing lead seen on
  at least LEAD_COVERAGE of the baseline's closing-lead frames; partial evidence (a lead lost after braking, frames
  missing, an invalid scene) is unmatched and inconclusive; no baseline, another route or no encounter at all is
  inconclusive, never a pass. Candidate episodes outside every baseline window are listed as new. Open-loop gaps
  and TTCs are the recorded geometry (the recorded vehicle's motion, not this run's)."""
  mode = (run or {}).get("mode", "open")
  summary = {"geometry": "recorded" if mode == "open" else "simulated", "episodes": len(episodes),
             "min_gap_m": min((e["min_gap_m"] for e in episodes if e["min_gap_m"] is not None), default=None),
             "min_ttc_s": min((e["min_ttc_s"] for e in episodes if e["min_ttc_s"] is not None), default=None),
             "fcw_episodes": sum(1 for e in episodes if e["fcw"]), "baseline_episodes": None, "matched": 0, "unmatched": 0, "new_episodes": 0,
             "gap_worse": 0, "ttc_worse": 0, "onset_later": 0, "missing_braking": 0, "crossings": 0, "deltas": [], "baseline_problem": None}
  crossings = sum(int(_f(r.get("lead_crossings", 1 if _bool(r.get("lead_crossed", False)) else 0)) or 0) for r in rows)
  summary["crossings"] = crossings
  problem = _baseline_problem(baseline, run)
  if problem:
    summary["baseline_problem"] = problem
    summary["status"] = INCONCLUSIVE if not crossings else FAIL
    summary["status_reason"] = problem if not crossings else f"{crossings} lead crossing(s); {problem}"
    return summary
  base_eps = baseline["lead"]["per_episode"]
  summary["baseline_episodes"] = len(base_eps)
  covered = [False] * len(rows)
  for b in base_eps:
    idx = _baseline_window(rows, b)
    window = [rows[i] for i in idx]
    for i in idx:
      covered[i] = True
    delta = {"segment": b["segment"], "seg_s": b["seg_s"], "baseline": {k: b.get(k) for k in ("min_gap_m", "min_ttc_s", "brake_onset_s", "min_a_target")}}
    if not window:
      summary["unmatched"] += 1
      delta["result"] = "unmatched: no frames in the window"
      summary["deltas"].append(delta)
      continue
    fig = _lead_figures(window, _f(window[0]["t"]))  # brake onset from the baseline episode's own start
    expected = int(round((_f(b["t_end"]) - _f(b["t_start"])) / DT)) + 1 if "t_end" in b else fig["expected_frames"]
    fig["missing_frames"] = max(0, expected - fig["frames"])
    delta["candidate"] = {k: fig.get(k) for k in ("min_gap_m", "min_ttc_s", "brake_onset_s", "min_a_target", "lead_frames", "frames", "missing_frames",
                                                 "crossed", "crossings", "scene_invalid_frames")}
    # regressions observed on the frames present fail whatever the coverage; the coverage decides matched vs inconclusive
    problems = []
    incomplete = []
    if fig["missing_frames"] > 0:
      incomplete.append(f"{fig['missing_frames']} of {expected} frames missing")
    if fig["scene_invalid_frames"]:
      incomplete.append(f"{fig['scene_invalid_frames']} invalid-scene frame(s)")
    base_lead_frames = b.get("lead_frames")
    if fig["lead_frames"] == 0:
      incomplete.append("no closing lead seen")
    elif base_lead_frames and fig["lead_frames"] < LEAD_COVERAGE * base_lead_frames:
      incomplete.append(f"closing lead seen on {fig['lead_frames']} of the baseline's {base_lead_frames} frames")
    if b.get("min_gap_m") is not None and fig["min_gap_m"] is not None and fig["min_gap_m"] - b["min_gap_m"] < -GAP_WORSE_M:
      summary["gap_worse"] += 1
      problems.append("gap worse")
    if b.get("min_ttc_s") is not None and fig["min_ttc_s"] is not None and fig["min_ttc_s"] - b["min_ttc_s"] < -TTC_WORSE_S:
      summary["ttc_worse"] += 1
      problems.append("ttc worse")
    if b.get("brake_onset_s") is not None:
      if fig["brake_onset_s"] is None and not incomplete:
        summary["missing_braking"] += 1
        problems.append("missing braking")
      elif fig["brake_onset_s"] is None:
        incomplete.append("no braking seen on the frames present")
      elif fig["brake_onset_s"] - b["brake_onset_s"] > ONSET_LATER_S:
        summary["onset_later"] += 1
        problems.append("onset later")
    if fig["crossed"]:
      problems.append("lead crossed")
    delta["gap_m"] = (round(fig["min_gap_m"] - b["min_gap_m"], 1)
                      if b.get("min_gap_m") is not None and fig["min_gap_m"] is not None else None)
    delta["ttc_s"] = round(fig["min_ttc_s"] - b["min_ttc_s"], 2) if b.get("min_ttc_s") is not None and fig["min_ttc_s"] is not None else None
    delta["onset_s"] = (round(fig["brake_onset_s"] - b["brake_onset_s"], 2)
                        if b.get("brake_onset_s") is not None and fig["brake_onset_s"] is not None else None)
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
  regressions = summary["gap_worse"] + summary["ttc_worse"] + summary["onset_later"] + summary["missing_braking"] + crossings
  if regressions:
    summary["status"] = FAIL
    summary["status_reason"] = (f"{summary['missing_braking']} missing braking, {summary['gap_worse']} gap worse, "
                                + f"{summary['ttc_worse']} TTC worse, {summary['onset_later']} onset later, {crossings} crossing(s)")
  elif summary["unmatched"]:
    summary["status"], summary["status_reason"] = INCONCLUSIVE, f"{summary['unmatched']} of {len(base_eps)} baseline episode(s) unmatched"
  elif not base_eps:
    summary["status"], summary["status_reason"] = INCONCLUSIVE, "no closing-lead encounter in the baseline: no lead evidence"
  else:
    summary["status"], summary["status_reason"] = PASS, f"{summary['matched']}/{len(base_eps)} baseline episodes matched, no regression"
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
    if run.get("mode") == "closed":
      if cf is None:
        problems.append("closed loop without a counterfactual record")
      elif cf.get("lead_crossings"):
        problems.append(f"{cf['lead_crossings']} lead crossing(s) in closed loop")
  return {"eligible": not problems, "problems": problems}


def compute(rows: list[dict], controls: list[dict] | None = None, baseline: dict | None = None, run: dict | None = None) -> dict:
  """All figures for one run; `run` (route, mode, segments, solver, pairing, counterfactual) validates the baseline,
  labels the geometry and decides whether the figures are acceptance evidence or diagnostics."""
  contexts = _contexts(rows)
  eps = lead_episodes(rows)
  found = deficits(rows, contexts)
  intervals = deficit_intervals(rows, contexts)
  contract = contract_check(rows)
  track = tracking(rows, contexts)
  lead = {**lead_summary(rows, eps, baseline, run), "per_episode": eps}
  stop = stops(rows, controls)
  eligibility = evidence_eligibility(run)
  statuses = {"deficits": intervals["status"], "tracking": track["status"], "lead": lead["status"], "stops": stop["status"],
              "contract": contract["status"]}
  if FAIL in statuses.values():
    overall = FAIL
  elif INCONCLUSIVE in statuses.values() or not eligibility["eligible"]:
    overall = INCONCLUSIVE
  else:
    overall = PASS
  return {"frames": len(rows), "run": dict(run or {}), "tracking": track, "deficits": found,
          "deficit_summary": {"count": len(found), "unexplained": sum(1 for d in found if not d["explained"]),
                              "unexplained_seconds": intervals["unexplained_seconds"], "silent_seconds": intervals["silent_seconds"],
                              "announced_seconds": intervals["announced_seconds"], "silent_over_deadline": intervals["silent_over_deadline"],
                              "longest_silent_s": intervals["longest_silent_s"], "status": intervals["status"]},
          "deficit_intervals": intervals, "contract": contract, "stops": stop, "lead": lead,
          "reproduction": reproduction(rows), "authority": authority(rows),
          "acceptance": {**statuses, "overall": overall, "evidence": eligibility,
                         "reasons": {"deficits": intervals["status_reason"], "tracking": track["status_reason"], "lead": lead["status_reason"],
                                     "stops": stop["status_reason"], "contract": contract["status_reason"],
                                     "evidence": "; ".join(eligibility["problems"]) or "production solver, plans paired, scene valid"}},
          "thresholds": {"deficit_mph": DEFICIT_MPH, "deficit_s": DEFICIT_S, "settle_s": SETTLE_S, "track_band_mph": TRACK_BAND_MPH,
                         "limit_transition_s": LIMIT_TRANSITION_S, "recovery_s": RECOVERY_S, "explained_fraction": EXPLAINED_FRACTION,
                         "unexplained_reset_s": UNEXPLAINED_RESET_S, "gap_worse_m": GAP_WORSE_M, "ttc_worse_s": TTC_WORSE_S,
                         "onset_later_s": ONSET_LATER_S}}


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
  acc = metrics.get("acceptance", {})
  parts = [f"acceptance {acc.get('overall')} (deficits {acc.get('deficits')}, tracking {acc.get('tracking')}, lead {acc.get('lead')}, "
           + f"stops {acc.get('stops')}, contract {acc.get('contract')}, evidence {'eligible' if acc.get('evidence', {}).get('eligible') else 'diagnostic'})",
           f"tracking mean {t['mean_mph']} mph, within +/-{TRACK_BAND_MPH} {t['within_band_fraction']} over {t['seconds']} s",
           f"unexplained {d['unexplained_seconds']} s, silent {d['silent_seconds']} s, {d['silent_over_deadline']} silent interval(s) over {DEFICIT_S} s",
           f"contract violations {c['violations']}/{c['frames_checked']}",
           f"lead {le['status']}: {le['status_reason']}; min gap {le['min_gap_m']} m min TTC {le['min_ttc_s']} s ({le['geometry']} geometry)"]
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
  lines += [f"## Acceptance: **{str(acc.get('overall', '')).upper()}**", ""]
  for key in ("deficits", "tracking", "lead", "stops", "contract"):
    lines.append(f"- {key}: **{acc.get(key)}**: {acc.get('reasons', {}).get(key)}")
  lines.append(f"- evidence: **{'eligible' if acc.get('evidence', {}).get('eligible') else 'diagnostic only'}**: {acc.get('reasons', {}).get('evidence')}")
  lines += ["", "## Tracking against the contract target (settled, healthy, no-reason frames)", "",
            f"- {t['seconds']} s judged; mean error {t['mean_mph']} mph, median {t['median_mph']}, p95 {t['p95_mph']}, max {t['max_mph']}",
            f"- within +/-{TRACK_BAND_MPH} mph: {t['within_band_fraction']}; more than {DEFICIT_MPH} mph under: {t['under_3mph_fraction']}", "",
            f"## Deficits (> {DEFICIT_MPH} mph under the contract for > {DEFICIT_S} s)", "",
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
            f"- {le['episodes']} closing episodes ({le['geometry']} geometry); min gap {le['min_gap_m']} m; min TTC {le['min_ttc_s']} s; "
            + f"FCW episodes {le['fcw_episodes']}; crossings {le.get('crossings')}",
            f"- against baseline: {le['status']} ({le['status_reason']}); matched {le['matched']}, unmatched {le['unmatched']}, "
            + f"new {le.get('new_episodes')}; gap worse {le['gap_worse']}, TTC worse {le['ttc_worse']}, brake onset later {le['onset_later']}, "
            + f"missing braking {le.get('missing_braking')}"]
  for delta in le.get("deltas", []):
    if delta.get("result") != "ok":
      lines.append(f"  - seg {delta['segment']} at {delta['seg_s']} s: {delta['result']}")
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
