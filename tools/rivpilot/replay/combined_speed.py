"""Replay the combined speed arbiter over archived rlogs and tabulate what it would have done at each event.

Offline evidence, not road validation: the recorded model outputs were produced under the recorded speed profile.
Where the arbiter would have left cruise in charge, the truck would have been faster than recorded and the model's
later outputs are unknown. The replay shows the decision the arbiter takes on the recorded inputs, frame by frame.

  uv run --no-sync python -m tools.rivpilot.replay.combined_speed --realdata DIR --out DIR [--osm controls.sqlite3 ...] ROUTE...

Reads only local files: carState, controlsState, carControl, radarState, modelV2, longitudinalPlan,
longitudinalPlanSP, selfdriveState and gpsLocationSP from each segment's rlog. Writes frames.csv (every model frame
with inputs, map evidence and decision), events.csv and report.md. Nothing in report.md carries coordinates.
"""
from __future__ import annotations

import argparse
import csv
import math
import warnings
from collections import defaultdict
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import (HANDBACK_MIN_SPEED, ArbiterInputs, MapEvidence,
                                                                                Reason, SpeedArbiter)
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import LOOKUP_PERIOD_S, MapCorroboration, open_lookup

V_CRUISE_UNSET = 255
MPH = CV.MS_TO_MPH
MOVING_V = 3.0  # m/s: a stop episode starts from at least this speed
STOP_V = 0.5  # m/s
APPROACH_S = 15.0  # s before standstill examined for the hand-off
UNDERSPEED_MPH = 3.0  # R2: more than this under the set speed with no lead, no ask
UNDERSPEED_MIN_S = 5.0
SLOWDOWN_MIN_S = 1.0  # s of asking above HANDBACK_MIN_SPEED without a stop following
FOLLOW_UP_S = 15.0


@dataclass
class Frame:
  route: str
  segment: int
  t: float
  seg_s: float
  v_ego: float
  v_cruise: float
  long_active: bool
  gas: bool
  brake: bool
  lead: bool
  lead_d: float
  lead_v: float
  model_accel: float
  should_stop: bool
  plan_v_min: float
  plan_x_end: float
  rec_source: str
  rec_a_target: float
  rec_should_stop: bool
  rec_fcw: bool
  evidence: str
  map_status: str
  ctrl_kind: str
  ctrl_dist: float
  ctrl_applies: str
  arb_model: bool
  arb_reason: str
  asking: bool
  suppressed: bool
  go: bool
  hard: bool


@dataclass
class Event:
  route: str
  kind: str
  segment: int
  seg_s: float
  duration_s: float
  v_start_mph: float
  v_min_mph: float
  v_cruise_mph: float
  lead: str
  recorded: str
  evidence: str
  control: str
  arbiter: str
  target: str
  owner_requirement: str
  note: str


def _segments(realdata: Path, route: str) -> dict[int, Path]:
  out = {}
  for d in realdata.glob(f"{route}*--*"):
    if not d.is_dir():
      continue
    try:
      seg = int(d.name.rsplit("--", 1)[1])
    except ValueError:
      continue
    for name in ("rlog.zst", "rlog.bz2", "rlog"):
      if (d / name).is_file():
        out[seg] = d / name
        break
  return out


def replay_route(route: str, segments: dict[int, Path], lookup) -> list[Frame]:
  from openpilot.tools.lib.logreader import _LogFileReader

  arbiter = SpeedArbiter()
  now = [0.0]
  corroboration = MapCorroboration(lookup, clock=lambda: now[0], start_thread=False)
  frames: list[Frame] = []
  state: dict[str, object] = {}
  gps = None
  gps_t = 0.0
  next_lookup = 0.0
  for segment, path in sorted(segments.items()):
    with warnings.catch_warnings():
      warnings.simplefilter("ignore", RuntimeWarning)
      events = list(_LogFileReader(str(path), only_union_types=True, sort_by_time=True))
    start = next((e.logMonoTime for e in events if e.which() == "sentinel"), events[0].logMonoTime if events else 0)
    for evt in events:
      kind = evt.which()
      t = evt.logMonoTime / 1e9
      if kind in ("carState", "controlsState", "carControl", "radarState", "longitudinalPlan", "longitudinalPlanSP", "selfdriveState"):
        state[kind] = getattr(evt, kind)
        continue
      if kind == "gpsLocationSP":
        gps, gps_t = evt.gpsLocationSP, t
        continue
      if kind != "modelV2" or "carState" not in state or "controlsState" not in state:
        continue
      md = evt.modelV2
      cs = state["carState"]
      ctrl = state["controlsState"]
      plan = state.get("longitudinalPlan")
      plan_sp = state.get("longitudinalPlanSP")
      radar = state.get("radarState")
      now[0] = t
      if gps is not None and t - gps_t <= 0.5:
        corroboration.submit(gps.latitude, gps.longitude, gps.bearingDeg, gps.speed, gps.horizontalAccuracy, gps.bearingAccuracyDeg,
                             bool(gps.hasFix and gps.gpsOK), gps_t)
      if t >= next_lookup:
        corroboration.step()
        next_lookup = t + LOOKUP_PERIOD_S
      evidence = corroboration.evidence(t)

      v_ego = float(cs.vEgo)
      v_cruise_kph = float(cs.vCruise)
      long_off = str(ctrl.longControlState) == "off"
      long_active = not long_off and v_cruise_kph != V_CRUISE_UNSET
      x, v = md.position.x, md.velocity.x
      plan_valid = len(x) == 33 and len(v) == 33
      plan_x_end = float(x[-1]) if plan_valid else 0.0
      plan_v_min = float(min(v)) if plan_valid else v_ego
      fcw = bool(plan.fcw) if plan is not None else False
      lead = radar.leadOne if radar is not None else None
      inputs = ArbiterInputs(v_ego=v_ego, long_active=long_active, model_accel=float(md.action.desiredAcceleration),
                             model_should_stop=bool(md.action.shouldStop), plan_x_end=plan_x_end, plan_v_min=plan_v_min,
                             plan_valid=plan_valid, fcw=fcw, map_evidence=evidence.kind, standstill=bool(cs.standstill))
      out = arbiter.update(inputs)
      frames.append(Frame(
        route=route, segment=segment, t=t, seg_s=(evt.logMonoTime - start) / 1e9, v_ego=v_ego,
        v_cruise=v_cruise_kph * CV.KPH_TO_MS if v_cruise_kph != V_CRUISE_UNSET else float("nan"),
        long_active=long_active, gas=bool(cs.gasPressed), brake=bool(cs.brakePressed),
        lead=bool(lead.present) if lead is not None else False, lead_d=float(lead.dRel) if lead is not None else 0.0,
        lead_v=float(lead.vLead) if lead is not None else 0.0,
        model_accel=float(md.action.desiredAcceleration), should_stop=bool(md.action.shouldStop), plan_v_min=plan_v_min, plan_x_end=plan_x_end,
        rec_source=str(plan.longitudinalPlanSource) if plan is not None else "", rec_a_target=float(plan.aTarget) if plan is not None else 0.0,
        rec_should_stop=bool(plan.shouldStop) if plan is not None else False, rec_fcw=fcw,
        evidence=evidence.kind.value, map_status=evidence.status, ctrl_kind=evidence.control_kind, ctrl_dist=evidence.distance_m,
        ctrl_applies="" if evidence.kind is MapEvidence.UNKNOWN else str(evidence.applies),
        arb_model=out.model_controls_speed, arb_reason=out.reason.value, asking=out.asking, suppressed=out.suppressed, go=out.go, hard=out.hard,
      ))
      del plan_sp
  return frames


def _mph(v: float) -> float:
  return round(v * MPH, 1)


def _who(frame: Frame) -> str:
  if not frame.long_active:
    return "driver"
  if frame.gas:
    return "driver gas"
  return f"system/{frame.rec_source}"


def stop_events(frames: list[Frame]) -> list[Event]:
  """Standstills reached from speed: who braked in the recording, and what the arbiter does on the approach."""
  events = []
  i = 0
  n = len(frames)
  while i < n:
    f = frames[i]
    if f.v_ego < STOP_V and (i == 0 or frames[i - 1].v_ego >= STOP_V):
      # episode start; find the end of the standstill
      j = i
      while j < n and frames[j].v_ego < STOP_V and frames[j].route == f.route:
        j += 1
      approach = [g for g in frames[max(0, i - 400):i] if g.route == f.route and f.t - g.t <= APPROACH_S]
      if approach and max(g.v_ego for g in approach) >= MOVING_V:
        v_start = max(g.v_ego for g in approach)
        # the recorded braker: the frame where speed first dropped under half the approach peak
        brake_frames = [g for g in approach if g.v_ego < 0.5 * v_start]
        onset = brake_frames[0] if brake_frames else approach[-1]
        system_frames = [g for g in approach if g.long_active and not g.gas]
        recorded = "driver" if not system_frames else (
          "system (model)" if any(g.rec_source == "e2e" and g.long_active for g in brake_frames) else
          "system (lead)" if any(g.rec_source.startswith("lead") for g in brake_frames) else "system (cruise)")
        if any(g.brake for g in approach[-100:]):
          recorded += ", brake pedal"
        if any(g.gas for g in approach[-100:]):
          recorded += ", gas"
        model_frames = [g for g in approach if g.arb_model and g.reason_is_stop()]
        suppressed = [g for g in approach if g.suppressed]
        ev = [g.evidence for g in approach if g.evidence != "unknown"]
        evidence = max(set(ev), key=ev.count) if ev else "unknown"
        ctrl = next((f"{g.ctrl_kind} {g.ctrl_dist:.0f} m applies={g.ctrl_applies}" for g in reversed(approach) if g.ctrl_kind), "")
        lead = "yes" if any(g.lead for g in approach[-60:]) else "no"
        if model_frames and model_frames[0].v_ego > HANDBACK_MIN_SPEED:
          first = model_frames[0]
          arb = f"model from {first.v_ego * MPH:.0f} mph ({first.arb_reason}, {f.t - first.t:.1f} s before stop)"
          if suppressed and suppressed[0].t < first.t:
            arb += f"; refused ({suppressed[0].evidence}) for {first.t - suppressed[0].t:.1f} s first"
          target = "model stop"
        elif model_frames and suppressed:
          # the approach was refused; the model only came in once the recording's stop had the truck at a crawl
          first = suppressed[0]
          arb = (f"cruise; model ask refused by map ({first.evidence}) from {first.v_ego * MPH:.0f} mph; "
                 + f"model in at {model_frames[0].v_ego * MPH:.0f} mph")
          target = "set speed / lead"
        elif model_frames:
          # the model did not ask on the approach (a lead or cruise stop in the recording) and came in at the crawl
          arb = f"cruise (model did not ask); model in at {model_frames[0].v_ego * MPH:.0f} mph"
          target = "set speed / lead"
        elif suppressed:
          first = suppressed[0]
          arb = f"cruise; model ask refused by map ({first.evidence}) from {first.v_ego * MPH:.0f} mph"
          target = "set speed / lead"
        else:
          arb = "cruise (model did not ask)"
          target = "set speed / lead"
        events.append(Event(f.route, "stop", f.segment, round(f.seg_s, 1), round(frames[min(j, n - 1)].t - f.t, 1), _mph(v_start),
                            0.0, _mph(onset.v_cruise) if not math.isnan(onset.v_cruise) else float("nan"), lead, recorded, evidence, ctrl,
                            arb, target, "", ""))
      i = max(j, i + 1)
    else:
      i += 1
  return events


def _reason_is_stop(self: Frame) -> bool:
  return self.arb_reason in (Reason.STOP_AHEAD.value, Reason.SLOWING.value, Reason.BRAKING.value, Reason.HARD_BRAKE.value,
                             Reason.FCW.value, Reason.MODEL_STOP.value)


Frame.reason_is_stop = _reason_is_stop  # type: ignore[attr-defined]


def underspeed_events(frames: list[Frame]) -> list[Event]:
  """R2: engaged, no lead, model not asking, running more than UNDERSPEED_MPH under the set speed."""
  events = []
  run: list[Frame] = []

  def flush():
    if run and run[-1].t - run[0].t >= UNDERSPEED_MIN_S:
      f = run[0]
      rec = "model (e2e)" if sum(g.rec_source == "e2e" for g in run) > len(run) / 2 else "other"
      arb_cruise = sum(not g.arb_model for g in run) / len(run)
      ev = [g.evidence for g in run]
      evidence = max(set(ev), key=ev.count)
      events.append(Event(f.route, "underspeed", f.segment, round(f.seg_s, 1), round(run[-1].t - f.t, 1), _mph(f.v_ego),
                          _mph(min(g.v_ego for g in run)), _mph(f.v_cruise), "no", rec, evidence, "",
                          f"cruise {arb_cruise * 100:.0f}% of frames", f"set speed {f.v_cruise * MPH:.0f} mph" if arb_cruise > 0.5 else "model",
                          "", ""))

  for g in frames:
    if (g.long_active and not g.lead and not g.gas and not math.isnan(g.v_cruise) and g.v_ego > HANDBACK_MIN_SPEED
        and (g.v_cruise - g.v_ego) * MPH > UNDERSPEED_MPH and not g.asking):
      if run and (g.t - run[-1].t > 0.5 or g.route != run[-1].route):
        flush()
        run = []
      run.append(g)
    else:
      flush()
      run = []
  flush()
  return events


def slowdown_events(frames: list[Frame], stops: list[Event]) -> list[Event]:
  """The model asked to slow at speed and no stop followed: what the arbiter did with the ask."""
  events = []
  stop_times = [(s.route, s.segment, s.seg_s) for s in stops]
  run: list[Frame] = []

  def followed_by_stop(f: Frame) -> bool:
    for r, seg, s in stop_times:
      if r == f.route and 0 <= (seg * 60 + s) - (f.segment * 60 + f.seg_s) <= FOLLOW_UP_S:
        return True
    return False

  def flush():
    if run and run[-1].t - run[0].t >= SLOWDOWN_MIN_S and not followed_by_stop(run[-1]):
      f = run[0]
      model = sum(g.arb_model for g in run) / len(run)
      ev = [g.evidence for g in run]
      evidence = max(set(ev), key=ev.count)
      ctrl = next((f"{g.ctrl_kind} {g.ctrl_dist:.0f} m applies={g.ctrl_applies}" for g in reversed(run) if g.ctrl_kind), "")
      rec = "model (e2e)" if sum(g.rec_source == "e2e" for g in run) > len(run) / 2 else "other"
      lead = "yes" if any(g.lead for g in run) else "no"
      arb = f"model {model * 100:.0f}% of frames" + (" (refused by map)" if any(g.suppressed for g in run) and model < 0.5 else "")
      events.append(Event(f.route, "slowdown", f.segment, round(f.seg_s, 1), round(run[-1].t - f.t, 1), _mph(f.v_ego),
                          _mph(min(g.v_ego for g in run)), _mph(f.v_cruise) if not math.isnan(f.v_cruise) else float("nan"), lead, rec,
                          evidence, ctrl, arb, "model slowdown" if model >= 0.5 else "set speed / lead", "", ""))

  for g in frames:
    if g.long_active and g.asking and g.v_ego > HANDBACK_MIN_SPEED:
      if run and (g.t - run[-1].t > 1.0 or g.route != run[-1].route):
        flush()
        run = []
      run.append(g)
    else:
      if run and g.t - run[-1].t > 1.0:
        flush()
        run = []
  flush()
  return events


def pullaway_events(frames: list[Frame]) -> list[Event]:
  """Standstill with openpilot in control: time from the model's go (or lead departure) to the hand-back."""
  events = []
  i, n = 0, len(frames)
  while i < n:
    f = frames[i]
    if f.v_ego < STOP_V and f.long_active and (i == 0 or frames[i - 1].v_ego >= STOP_V or not frames[i - 1].long_active):
      j = i
      while j < n and frames[j].v_ego < STOP_V and frames[j].route == f.route and frames[j].long_active:
        j += 1
      hold = frames[i:j]
      if len(hold) >= 20:
        lead = "yes" if any(g.lead for g in hold) else "no"
        go = next((g for g in hold if g.go), None)
        handback = next((g for g in hold if not g.arb_model), None)
        lead_depart = next((g for g in hold if g.lead and g.lead_v > 0.5), None) if lead == "yes" else None
        moved = frames[j] if j < n else None
        parts = []
        if lead_depart is not None:
          parts.append(f"lead moves at +{lead_depart.t - f.t:.1f} s")
        parts.append(f"model go at +{go.t - f.t:.1f} s" if go else "no model go")
        parts.append(f"hand-back at +{handback.t - f.t:.1f} s" if handback else "model held throughout")
        if moved is not None:
          parts.append(f"truck moved at +{moved.t - f.t:.1f} s ({_who(moved)})")
        events.append(Event(f.route, "pull-away", f.segment, round(f.seg_s, 1), round(hold[-1].t - f.t, 1), 0.0, 0.0,
                            _mph(f.v_cruise) if not math.isnan(f.v_cruise) else float("nan"), lead, _who(hold[-1]), hold[-1].evidence, "",
                            "; ".join(parts), "lead/cruise after go" if handback else "model", "", ""))
      i = max(j, i + 1)
    else:
      i += 1
  return events


def verdict(e: Event) -> tuple[str, str]:
  """Whether the arbiter's answer meets the owner requirement, by rule, with the reason; 'review' means a person
  has to look at the drive (the cause of a stop is not in the logs)."""
  if e.kind == "underspeed":
    held = e.arbiter.startswith("cruise 1") or e.arbiter.startswith("cruise 9")
    return ("yes" if held else "no", "cruise climbs to the set speed (open-loop)" if held else "the model keeps the speed down")
  if e.kind == "stop":
    if e.recorded.startswith("driver"):
      return "n/a", "driver stop: openpilot was not controlling the speed on the approach"
    if e.target == "model stop":
      if e.evidence == "control_ahead":
        return "yes", "model stop at a mapped control"
      if e.evidence == "unknown":
        return "yes", "model stop; no map evidence, the model is trusted"
      return "review", "model stop with the map saying clear"
    if "refused by map" in e.arbiter:
      return "review", "approach refused: yes if this was a phantom stop, no if an unmapped real stop (cause not in the logs)"
    return "yes", "lead or cruise stop, as recorded"
  if e.kind == "pull-away":
    if "hand-back" in e.arbiter:
      return "yes", "the model's go hands the speed back to lead/cruise"
    if "lead moves" in e.arbiter and "(driver)" in e.arbiter:
      return "review", "model held after the lead left and the driver moved the truck; the recorded model held too" \
        if e.recorded.startswith("system") else "model held after the lead left; the driver moved the truck"
    return ("yes", "model holds the stop, as recorded") if e.recorded.startswith("system") else ("n/a", "driver moved the truck")
  if e.kind == "slowdown":
    if e.target == "set speed / lead":
      return ("yes", "set speed held: the model's slowdown had no mapped control") if e.lead == "no" else \
        ("yes", "set speed / lead held: no mapped control; the lead MPC covers the lead")
    if e.evidence == "control_ahead":
      return "yes", "model slowdown at a mapped control"
    if e.lead == "yes":
      return "yes", "no map evidence; lead present, the lead MPC is also in the minimum"
    return "review", "no map evidence and no lead: model slowdown allowed unverified"
  return "", ""


def write_report(out: Path, events: list[Event], frames_by_route: dict[str, list[Frame]], osm: bool) -> None:
  lines = ["# Combined speed arbiter replay", "", f"Map corroboration: {'on' if osm else 'off (all evidence unknown)'}", ""]
  for route, frames in frames_by_route.items():
    active = [f for f in frames if f.long_active]
    model = sum(f.arb_model for f in active)
    rec_e2e = sum(f.rec_source == "e2e" for f in active)
    ev = defaultdict(int)
    for f in active:
      ev[f.evidence] += 1
    lines.append(f"## {route}")
    lines.append("")
    lines.append(f"- {len(frames)} model frames, {len(active)} with openpilot controlling the speed")
    lines.append(f"- recorded planner source e2e on {rec_e2e} active frames ({100 * rec_e2e / max(1, len(active)):.0f}%); "
                 + f"arbiter gives the model {model} ({100 * model / max(1, len(active)):.0f}%)")
    lines.append("- map evidence on active frames: " + ", ".join(f"{k} {v}" for k, v in sorted(ev.items())))
    st = defaultdict(int)
    for f in active:
      st[f.map_status or "none"] += 1
    lines.append("- lookup status on active frames: " + ", ".join(f"{k} {v}" for k, v in sorted(st.items())))
    lines.append(f"- frames where the model asked and the map refused: {sum(f.suppressed for f in active)}")
    lines.append("")
  for kind in ("stop", "pull-away", "slowdown", "underspeed"):
    rows = [e for e in events if e.kind == kind]
    lines.append(f"## {kind} events ({len(rows)})")
    lines.append("")
    lines.append("| route | seg | s | length s | from mph | min mph | set mph | lead | recorded | map | control | arbiter | target | meets owner req. | note |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|---|---|---|---|---|---|---|")
    for e in rows:
      lines.append(f"| {e.route[:8]} | {e.segment} | {e.seg_s} | {e.duration_s} | {e.v_start_mph} | {e.v_min_mph} | {e.v_cruise_mph} | {e.lead} | "
                   + f"{e.recorded} | {e.evidence} | {e.control} | {e.arbiter} | {e.target} | {e.owner_requirement} | {e.note} |")
    lines.append("")
  (out / "report.md").write_text("\n".join(lines))


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--realdata", type=Path, required=True)
  parser.add_argument("--out", type=Path, required=True)
  parser.add_argument("--osm", type=Path, nargs="*", default=[])
  parser.add_argument("routes", nargs="+")
  args = parser.parse_args()
  args.out.mkdir(parents=True, exist_ok=True)
  lookup = open_lookup(args.osm) if args.osm else None
  if args.osm and lookup is None:
    raise SystemExit("no usable OSM database")
  all_frames: dict[str, list[Frame]] = {}
  events: list[Event] = []
  for route in args.routes:
    segments = _segments(args.realdata, route)
    if not segments:
      raise SystemExit(f"no rlogs for {route} under {args.realdata}")
    frames = replay_route(route, segments, lookup)
    all_frames[route] = frames
    stops = stop_events(frames)
    events += stops + pullaway_events(frames) + slowdown_events(frames, stops) + underspeed_events(frames)
    print(f"{route}: {len(frames)} frames, {len(segments)} segments")
  for e in events:
    e.owner_requirement, e.note = verdict(e)
  with (args.out / "frames.csv").open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=[f.name for f in fields(Frame)])
    w.writeheader()
    for frames in all_frames.values():
      for f in frames:
        w.writerow(asdict(f))
  with (args.out / "events.csv").open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=[f.name for f in fields(Event)])
    w.writeheader()
    for e in events:
      w.writerow(asdict(e))
  write_report(args.out, events, all_frames, bool(args.osm))
  print(f"wrote {args.out / 'report.md'}")


if __name__ == "__main__":
  main()
