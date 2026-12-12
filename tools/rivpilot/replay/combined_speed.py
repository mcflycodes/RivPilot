"""Replay the combined speed arbiter over archived rlogs and tabulate what it would have done at each event.

Offline evidence, not road validation: the recorded model outputs were produced under the recorded speed profile.
Where the arbiter would have left cruise in charge, the truck would have been faster than recorded and the model's
later outputs are unknown. The replay shows the decision the arbiter takes on the recorded inputs, frame by frame.

BYPASSES: LongitudinalPlanner.update, switch_model, acceleration boost, transition easing, SLA/curve target
selection, the live MPC solve/solution validity, final acceleration/shouldStop selection, and wire/HUD publication.
It is an arbiter-only replay, not a planner-output or vehicle-motion simulation. Recorded FCW is used instead of
this cycle's MPC crash counter. It cannot establish applied acceleration, stop enforcement or departure safety;
those are exercised by the planner-output regressions in test_combined_safety.py. It does not reconstruct
SubMaster alive/valid tables: model_valid defaults to True and the latest recorded radar is reused without a
freshness check. Plan shape/finite checks still run in the production input builder.

  uv run --no-sync python -m tools.rivpilot.replay.combined_speed --realdata DIR --out DIR [--osm controls.sqlite3 ...] ROUTE...

Reads only local files: carState, controlsState, carControl, radarState, modelV2, longitudinalPlan,
longitudinalPlanSP, selfdriveState and gpsLocationSP from each segment's rlog. Writes frames.csv (every model frame
with inputs, map evidence and decision), events.csv and report.md. Nothing in report.md carries coordinates.
"""
from __future__ import annotations

import argparse
import csv
import math
import time
import warnings
from collections import defaultdict
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from types import SimpleNamespace

from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import HANDBACK_MIN_SPEED, MapEvidence, Reason, SpeedArbiter
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import CombinedSpeedControl, DriverIntent, arbiter_inputs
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
UNDERSPEED_MODEL_FRACTION_MAX = 0.05  # an under-speed episode meets R2 when the model has the speed for at most this fraction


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
  hold: str = "none"
  hold_stop: bool = False
  driver_go: bool = False
  lead_stopped_close: bool = False
  nonmodel_target: float = float("nan")
  target_source: str = "unavailable"
  road_class: str = ""
  plan_tail_min: float = 0.
  plan_tail_max: float = 0.
  plan_tail_start: float = 0.
  plan_settled: bool = False
  plan_v_start: float = 0.
  plan_v_end: float = 0.0
  plan_end_accel: float = 0.0
  horizon_m: float = 0.0
  lookup_ms: float = 0.0  # wall time of the lookup behind this frame's evidence, 0 when none ran this frame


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
  model_fraction: float = 0.0  # of the event's frames with the model in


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
  driver_intent = DriverIntent()
  now = [0.0]
  last_lookup_ms = [0.0]

  def timed(sample):
    t0 = time.perf_counter()
    try:
      return lookup(sample)
    finally:
      last_lookup_ms[0] = (time.perf_counter() - t0) * 1e3

  corroboration = MapCorroboration(timed if lookup is not None else None, clock=lambda: now[0], start_thread=False)
  frames: list[Frame] = []
  state: dict[str, object] = {}
  class GpsMessages(dict):
    pass
  gps_messages = GpsMessages()
  gps_messages.logMonoTime = {}
  gps_messages.valid = {}
  gps_feed = SimpleNamespace(map=corroboration)
  next_lookup = 0.0
  for segment, path in sorted(segments.items()):
    with warnings.catch_warnings():
      warnings.simplefilter("ignore", RuntimeWarning)
      events = list(_LogFileReader(str(path), only_union_types=True, sort_by_time=True))
    start = next((e.logMonoTime for e in events if e.which() == "sentinel"), events[0].logMonoTime if events else 0)
    for evt in events:
      kind = evt.which()
      t = evt.logMonoTime / 1e9
      if kind in ("carState", "controlsState", "carControl", "radarState", "longitudinalPlan", "longitudinalPlanSP", "selfdriveState", "selfdriveStateSP"):
        state[kind] = getattr(evt, kind)
        continue
      if kind in ("gpsLocationSP", "gpsLocationExternal"):
        gps_messages[kind] = getattr(evt, kind)
        gps_messages.logMonoTime[kind] = evt.logMonoTime
        gps_messages.valid[kind] = bool(evt.valid)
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
      CombinedSpeedControl._feed_gps(gps_feed, gps_messages, t)
      lookup_ms = 0.0
      if t >= next_lookup:
        last_lookup_ms[0] = 0.0
        corroboration.step()
        lookup_ms = last_lookup_ms[0]
        next_lookup = t + LOOKUP_PERIOD_S
      evidence = corroboration.evidence(t)

      v_ego = float(cs.vEgo)
      v_cruise_kph = float(cs.vCruise)
      long_off = str(ctrl.longControlState) == "off"
      long_active = not long_off and v_cruise_kph != V_CRUISE_UNSET
      fcw = bool(plan.fcw) if plan is not None else False
      lead = radar.leadOne if radar is not None else None
      # the planner's own input builder, on the recorded messages
      messages = {**state, "modelV2": md}
      inputs = arbiter_inputs(messages, long_active, fcw, evidence, driver_release=driver_intent.update(messages))
      plan_x_end, plan_v_min = inputs.plan_x_end, inputs.plan_v_min
      # Recorded cruise/SLA/curve cap, independent of the selected model acceleration.
      target = float(plan_sp.vTarget) if plan_sp is not None else float("nan")
      target_source = "recorded_cruise_caps"
      if not math.isfinite(target) or target <= 0.:
        target = v_cruise_kph * CV.KPH_TO_MS if v_cruise_kph != V_CRUISE_UNSET else float("nan")
        target_source = "set_speed_fallback"
      if lead is not None and lead.present and plan is not None and len(plan.speeds):
        target = min(target, float(plan.speeds[-1]))
        target_source = "recorded_mpc_endpoint_cap"
      tail = [float(speed) for pt, speed in zip(md.position.t, md.velocity.x, strict=False)
              if inputs.plan_valid and pt >= md.position.t[-1] - 2.]
      inputs = replace(inputs, nonmodel_target=target)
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
        hold=out.hold.value, hold_stop=out.hold_stop, driver_go=inputs.driver_go, lead_stopped_close=inputs.lead_stopped_close,
        nonmodel_target=target, target_source=target_source, road_class=evidence.highway,
        plan_tail_min=min(tail) if tail else 0., plan_tail_max=max(tail) if tail else 0., plan_tail_start=tail[0] if tail else 0.,
        plan_settled=inputs.plan_settled, plan_v_start=inputs.plan_v_start, plan_v_end=inputs.plan_v_end, plan_end_accel=inputs.plan_end_accel,
        horizon_m=evidence.horizon_m, lookup_ms=lookup_ms,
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
        system_frames = [g for g in brake_frames if g.long_active and not g.gas]
        recorded = "driver" if not system_frames else (
          "system (model)" if any(g.rec_source == "e2e" for g in system_frames) else
          "system (lead)" if any(g.rec_source.startswith("lead") for g in system_frames) else "system (cruise)")
        if any(g.brake for g in approach):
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
                            arb, target, "", "", model_fraction=round(sum(g.arb_model for g in approach) / len(approach), 4)))
      i = max(j, i + 1)
    else:
      i += 1
  return events


def _reason_is_stop(self: Frame) -> bool:
  return self.arb_reason in (Reason.STOP_AHEAD.value, Reason.SLOWING.value, Reason.BRAKING.value, Reason.HARD_BRAKE.value,
                             Reason.FCW.value, Reason.MODEL_STOP.value, Reason.UNMAPPED_STOP.value)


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
                          "", "", model_fraction=round(1.0 - arb_cruise, 4)))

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
                          evidence, ctrl, arb, "model slowdown" if model >= 0.5 else "set speed / lead", "", "", model_fraction=round(model, 4)))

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
        kinds = sorted({g.hold for g in hold} - {"none"})
        driver = next((g for g in hold if g.driver_go), None)
        if kinds:
          parts.append(f"hold {'/'.join(kinds)}")
        if driver is not None:
          parts.append(f"driver go at +{driver.t - f.t:.1f} s")
        if any(g.lead_stopped_close for g in hold):
          parts.append("stopped lead interlock")
        ctrl = next((f"{g.ctrl_kind} {g.ctrl_dist:.0f} m applies={g.ctrl_applies}" for g in hold if g.ctrl_kind), "")
        events.append(Event(f.route, "pull-away", f.segment, round(f.seg_s, 1), round(hold[-1].t - f.t, 1), 0.0, 0.0,
                            _mph(f.v_cruise) if not math.isnan(f.v_cruise) else float("nan"), lead, _who(hold[-1]), hold[-1].evidence, ctrl,
                            "; ".join(parts), "lead/cruise after go" if handback else "model", "", "",
                            model_fraction=round(sum(g.arb_model for g in hold) / len(hold), 4)))
      i = max(j, i + 1)
    else:
      i += 1
  return events


def verdict(e: Event) -> tuple[str, str]:
  """Whether the arbiter's answer meets the owner requirement, by rule, with the reason; 'review' means a person
  has to look at the drive (the cause of a stop is not in the logs)."""
  if e.kind == "underspeed":
    held = e.model_fraction <= UNDERSPEED_MODEL_FRACTION_MAX
    return ("yes" if held else "no", "cruise climbs to the set speed (open-loop)" if held else
            f"the model has the speed for {e.model_fraction * 100:.0f}% of the episode")
  if e.kind == "stop":
    if e.recorded.startswith("driver"):
      return "n/a", "driver stop: openpilot was not controlling the speed on the approach"
    if e.target == "model stop":
      if e.evidence == "control_ahead":
        return "yes", "model stop at a mapped control"
      if e.evidence == "unknown":
        return "yes", "model stop; no map evidence, the model is trusted"
      return "yes", "stop-bound model request admitted without map confirmation"
    if "refused by map" in e.arbiter:
      return "review", "approach refused while plan was non-stop; inspect stop-bound admission timing"
    return "yes", "lead or cruise stop, as recorded"
  if e.kind == "pull-away":
    if "hold sign" in e.arbiter:
      return ("yes", "mapped stop sign: held until the driver's go (R6)") if "driver go" in e.arbiter or "hand-back" not in e.arbiter else \
        ("no", "mapped stop sign released without a driver go")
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


def route_stats(route: str, frames: list[Frame]) -> dict[str, object]:
  """Per-route figures, the ones the report and the PR summary quote. Every number comes from the frames."""
  active = [f for f in frames if f.long_active]
  n = max(1, len(active))
  model = sum(f.arb_model for f in active)
  rec_e2e = sum(f.rec_source == "e2e" for f in active)
  refused = [f for f in active if f.suppressed]
  # a softer refusal (hold the current speed instead of cruising to the set speed) would keep every refused frame
  # with no lead and the truck more than UNDERSPEED_MPH under the set speed as under-speed time (R2)
  soft_underspeed = [f for f in refused if not f.lead and not math.isnan(f.v_cruise) and (f.v_cruise - f.v_ego) * MPH > UNDERSPEED_MPH]
  recorded_underspeed = [f for f in active if not f.lead and not f.gas and not math.isnan(f.v_cruise) and (f.v_cruise - f.v_ego) * MPH > UNDERSPEED_MPH
                         and f.v_ego > HANDBACK_MIN_SPEED]
  lookups = [f.lookup_ms for f in frames if f.lookup_ms > 0]
  lookups.sort()
  return {
    "route": route[:8], "frames": len(frames), "active_frames": len(active), "rec_e2e_pct": round(100 * rec_e2e / n), "model_pct": round(100 * model / n),
    "model_frames": model, "refused_frames": len(refused), "refused_s": round(len(refused) / 20, 1),
    "soft_refusal_underspeed_s": round(len(soft_underspeed) / 20, 1), "recorded_underspeed_s": round(len(recorded_underspeed) / 20, 1),
    "hard_frames": sum(f.hard for f in active), "hold_sign_frames": sum(f.hold == "sign" for f in active),
    "hold_light_frames": sum(f.hold == "light" for f in active), "lead_interlock_frames": sum(f.lead_stopped_close and f.hold_stop for f in active),
    "lookups": len(lookups), "lookup_ms_mean": round(sum(lookups) / len(lookups), 2) if lookups else 0.0,
    "lookup_ms_p99": round(lookups[int(0.99 * (len(lookups) - 1))], 2) if lookups else 0.0, "lookup_ms_max": round(lookups[-1], 2) if lookups else 0.0,
    "horizon_m_max": round(max((f.horizon_m for f in frames), default=0.0)),
    "evidence": dict(sorted(_counts(f.evidence for f in active).items())), "status": dict(sorted(_counts(f.map_status or "none" for f in active).items())),
  }


def _counts(values) -> dict[str, int]:
  out: dict[str, int] = defaultdict(int)
  for v in values:
    out[v] += 1
  return out


def write_report(out: Path, events: list[Event], frames_by_route: dict[str, list[Frame]], osm: bool) -> None:
  lines = ["# Combined speed arbiter replay", "", f"Map corroboration: {'on' if osm else 'off (all evidence unknown)'}", ""]
  lines += ["Arbiter-only replay: bypasses planner switching, transition easing, acceleration boost, SLA/curve target selection,",
            "live MPC solve/validity, final acceleration and shouldStop selection, and wire/HUD publication.",
            "Recorded FCW substitutes for this cycle's MPC crash counter; no applied-output or vehicle-motion claim.",
            "SubMaster alive/valid checks are bypassed: model_valid defaults true; latest radar is reused without an age check.", ""]
  stats = [route_stats(route, frames) for route, frames in frames_by_route.items()]
  with (out / "routes.csv").open("w", newline="") as fh:
    keys = [k for k in stats[0] if k not in ("evidence", "status")] if stats else []
    w = csv.DictWriter(fh, fieldnames=keys)
    w.writeheader()
    for st in stats:
      w.writerow({k: st[k] for k in keys})
  for st in stats:
    lines.append(f"## {st['route']}")
    lines.append("")
    lines.append(f"- {st['frames']} model frames, {st['active_frames']} with openpilot controlling the speed")
    lines.append(f"- recorded planner source e2e on {st['rec_e2e_pct']}% of active frames; arbiter gives the model {st['model_frames']} ({st['model_pct']}%)")
    lines.append("- map evidence on active frames: " + ", ".join(f"{k} {v}" for k, v in st["evidence"].items()))
    lines.append("- lookup status on active frames: " + ", ".join(f"{k} {v}" for k, v in st["status"].items()))
    lines.append(f"- frames where the model asked and the map refused: {st['refused_frames']} ({st['refused_s']} s); "
                 + f"refused recorded frames account for {st['soft_refusal_underspeed_s']} s of no-lead under-speed (not simulated), "
                 + f"the recording had {st['recorded_underspeed_s']} s")
    lines.append(f"- hard frames {st['hard_frames']}, sign holds {st['hold_sign_frames']} frames, light holds {st['hold_light_frames']} frames, "
                 + f"stopped-lead interlock {st['lead_interlock_frames']} frames")
    lines.append(f"- lookups {st['lookups']}: mean {st['lookup_ms_mean']} ms, p99 {st['lookup_ms_p99']} ms, max {st['lookup_ms_max']} ms, "
                 + f"horizon up to {st['horizon_m_max']} m")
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
