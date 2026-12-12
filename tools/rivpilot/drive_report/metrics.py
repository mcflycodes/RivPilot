"""Compute comparable drive metrics from timestamped telemetry."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from itertools import pairwise
from statistics import median

from tools.rivpilot.drive_report.logs import MPH, VISUAL_ALERTS, Drive, Sample

STILL = 0.3
MOVING = 3.
STEP_MPH = 3.
TARGET_TOLERANCE = 0.05 * MPH
BURST_SECONDS = 2.
BRAKING = -0.3
BRAKE_HOLD = 1.
BRAKE_DROPOUT = 0.15
STOP_APPROACH_MIN = (40. - 1e-5) * MPH
NEAR_STOP = 5 * MPH
SPEED_REBOUND = 2 * MPH


def peak(values):
  return max((v for v in values if v is not None), key=abs, default=None)


def departure(start: Sample, anchor: Sample, window: list[Sample]) -> dict:
  angles = (r.angle - anchor.angle for r in window if r.angle is not None and anchor.angle is not None)
  angle = peak(angles)
  torque = peak(r.torque_can for r in window)
  curvature = peak(r.curvature for r in window)
  touches = [r.touch for r in window if r.touch is not None]
  return {"t": start.t, "peak_angle_change_deg": angle, "max_abs_angle_change_deg": None if angle is None else abs(angle),
          "peak_torque_can": None if torque is None else abs(torque),
          "peak_desired_curvature_per_m": None if curvature is None else abs(curvature),
          "wheel_touched": any(touches) if touches else None,
          "window_seconds": window[-1].t - start.t}


def standstill(rows: list[Sample]) -> tuple[list[dict], list[dict]]:
  times = [r.t for r in rows]
  departures, drifts = [], []
  anchor = slowing = launch = None
  for i, row in enumerate(rows):
    if row.speed < STILL:
      if slowing is not None and row.lateral:
        first = rows[slowing]
        drift = peak(r.angle - first.angle for r in rows[slowing:i + 1] if r.angle is not None and first.angle is not None)
        direction = None if drift is None else "left" if drift > 0 else "right" if drift < 0 else "none"
        drifts.append({"t": row.t, "peak_angle_change_deg": drift, "direction": direction,
                       "max_abs_angle_change_deg": abs(drift) if drift is not None else None})
      slowing = launch = None
      anchor = row
    elif row.speed > MOVING:
      if launch is None and anchor is not None and row.lateral:
        launch = i
      if launch is not None and anchor is not None and row.lateral:
        start = rows[launch]
        # Terminate the peak window if lateral coverage ends or the car stops again.
        end = bisect_left(times, start.t + 4., lo=launch)
        for j in range(launch, end):
          if not rows[j].lateral or rows[j].speed < STILL:
            end = j
            break
        departures.append(departure(start, anchor, rows[launch:end]))
      launch = anchor = slowing = None
    elif row.lateral:
      if anchor is not None and launch is None:
        launch = i
      elif launch is None and slowing is None and i and rows[i - 1].speed > MOVING:
        slowing = i
    else:
      launch = anchor = slowing = None
  return departures, drifts


def recovery_status(rows: list[Sample]) -> tuple[bool | None, str]:
  known = [r for r in rows if r.recovery is not None]
  if not known:
    return None, "unavailable"
  sources = {r.recovery_source or "unavailable" for r in known}
  label = "published and inferred" if len(sources) > 1 else next(iter(sources))
  return any(r.recovery for r in known), label


def target_changes(rows: list[Sample]) -> list[tuple[int, int, float]]:
  """Collect target changes within two seconds of the first change."""
  changes = []
  reference = rows[0].target
  assert reference is not None
  before = reference
  burst = last = 0
  for i, row in enumerate(rows[1:], start=1):
    target = row.target
    assert target is not None
    if abs(target - reference) <= TARGET_TOLERANCE:
      continue
    if burst and row.t - rows[burst].t > BURST_SECONDS:
      changes.append((burst, last, before))
      burst = 0
    if not burst:
      burst, before = i, reference
    last, reference = i, target
  if burst:
    changes.append((burst, last, before))
  return changes


def overshoot(speeds: list[float], target: float, increasing: bool) -> float | None:
  if not speeds:
    return None
  deviations = ((v - target) if increasing else (target - v) for v in speeds)
  return max(0., max(deviations) / MPH)


def steady_error(rows: list[Sample], target: float) -> float | None:
  """Find the latest five seconds of clear-road, non-stopping, steady speeds."""
  if not rows:
    return None
  times = [r.t for r in rows]
  end = None
  for i in range(len(rows) - 1, -1, -1):
    row = rows[i]
    if row.lead_present is not False or row.should_stop is not False or row.speed <= NEAR_STOP:
      end = None
      continue
    if end is None:
      end = i
    if rows[end].t - row.t >= 5.:
      first = bisect_right(times, rows[end].t - 5., lo=i, hi=end + 1) - 1
      speeds = [r.speed for r in rows[first:end + 1]]
      if max(speeds) - min(speeds) <= 2. * MPH:
        return (median(speeds) - target) / MPH
  return None


def combined_states(rows: list[Sample]) -> list[str]:
  return sorted({r.combined_state for r in rows if r.combined_state is not None})


def step(rows: list[Sample], before: float, onset: Sample, tracking: bool) -> dict:
  first = rows[0]
  target = first.target
  assert target is not None
  increasing = target > before
  reached = next((r for r in rows if abs(r.speed - target) <= MPH), None) if tracking else None
  shortfalls = [max(0., ((target - r.speed) if increasing else (r.speed - target)) / MPH)
                for r in rows] if tracking and reached is None else []
  transient_end = reached.t if reached is not None else rows[-1].t
  transient = [r for r in rows if r.t <= transient_end]
  dt_by_limiter: dict[str, float] = {}
  for left, right in pairwise(transient):
    if left.limiter:
      dt_by_limiter[left.limiter] = dt_by_limiter.get(left.limiter, 0.) + right.t - left.t
  limiter = max(dt_by_limiter, key=lambda k: dt_by_limiter[k]) if dt_by_limiter else first.limiter
  # Time-to-target uses a tolerance. Overshoot starts only after crossing the
  # actual target, and only uses samples where the target can govern speed.
  governed = [r for r in rows if r.limiter != "lead" and r.should_stop is False and not r.brake and not r.gas] if tracking else []
  crossing = next((r for r in governed if (r.speed >= target if increasing else r.speed <= target)), None)
  overshoot_rows = [r for r in governed if crossing is not None and r.t >= crossing.t]
  steady_rows = [r for r in rows if reached is None or r.t >= reached.t]
  steady = steady_error(steady_rows, target) if tracking else None
  recovery, source = recovery_status(transient)
  return {"t": first.t, "onset_t": onset.t, "from_mph": before / MPH, "to_mph": target / MPH,
          "grade": "graded" if tracking else "not graded (not tracking)",
          "target_reached": reached is not None if tracking else None,
          "final_shortfall_mph": shortfalls[-1] if shortfalls else None,
          "largest_shortfall_mph": max(shortfalls, default=None),
          "time_to_within_1_mph_s": reached.t - first.t if reached is not None else None,
          "time_from_burst_start_to_within_1_mph_s": reached.t - onset.t if reached is not None else None,
          "observation_seconds": rows[-1].t - first.t,
          "limiter": limiter, "limiter_seconds": dt_by_limiter, "recovery_active": recovery,
          "recovery_source": source, "combined_speed_states": combined_states(transient),
          "steady_state_error_mph": steady,
          "steady_state_grade": "graded" if steady is not None else "not graded (no steady clear-road window)" if tracking else "not graded (not tracking)",
          "overshoot_v_ego_mph": overshoot([r.speed for r in overshoot_rows], target, increasing),
          "overshoot_cluster_mph": overshoot([r.cluster for r in overshoot_rows if r.cluster is not None], target, increasing)}


def speed_tracking(rows: list[Sample]) -> list[dict]:
  steps = []
  run: list[Sample] = []

  def finish():
    if not run:
      return
    changes = target_changes(run)
    ends = [onset for onset, _, _ in changes[1:]] + [len(run)]
    times = [r.t for r in run]
    for (onset, final, before), end in zip(changes, ends, strict=False):
      target = run[final].target
      assert target is not None
      if abs(target - before) >= (STEP_MPH - 0.001) * MPH:
        start = bisect_right(times, run[onset].t - 2., hi=onset) - 1
        tracking = (start >= 0 and abs(run[onset].speed - before) <= 2. * MPH
                    and all(r.target is not None and abs(r.target - before) <= TARGET_TOLERANCE
                            and abs(r.speed - before) <= 2. * MPH for r in run[start:onset]))
        steps.append(step(run[final:end], before, run[onset], tracking))

  for row in rows:
    if row.longitudinal and row.target is not None:
      run.append(row)
    elif run:
      finish()
      run = []
  finish()
  return steps


def brake_runs(rows: list[Sample]) -> list[tuple[int, int]]:
  """Find sustained commanded or measured deceleration, bridging short sample dropouts."""
  runs = []
  first = last = None
  for i, row in enumerate(rows):
    if last is not None and row.t - rows[last].t > BRAKE_DROPOUT:
      if first is not None and rows[last].t - rows[first].t >= BRAKE_HOLD:
        runs.append((first, last))
      first = last = None
    if any(a is not None and a <= BRAKING for a in (row.planner_accel, row.accel)):
      if first is None:
        first = i
      last = i
  if first is not None and last is not None and rows[last].t - rows[first].t >= BRAKE_HOLD:
    runs.append((first, last))
  return runs


def stops(rows: list[Sample]) -> list[dict]:
  results = []
  times = [r.t for r in rows]
  braking = brake_runs(rows)
  braking_ends = [end for _, end in braking]
  last_fast = low = near = None
  approach_floor = 0

  def finish(fast: int, end: int, near_stop: int) -> None:
    # Only use braking intervals that overlap this approach. The first may start above 40 mph.
    interval = bisect_left(braking_ends, fast)
    for first, last in braking[interval:]:
      start = max(approach_floor, first)
      if start > end:
        return
      if rows[min(last, end)].t - rows[start].t >= BRAKE_HOLD:
        break
    else:
      return
    window = rows[start:end + 1]
    model = next((r for r in window if r.model_accel is not None and r.model_accel <= BRAKING), None)
    model_t = max(rows[start].t, model.model_t) if model is not None and model.model_t is not None else None
    lookback = rows[bisect_left(times, rows[start].t - 10., hi=start):start]
    recovering, source = recovery_status(lookback)
    decel = max((-r.accel for r in window if r.accel is not None), default=None)
    control_states = {r.longitudinal for r in rows[min(start, fast):end + 1]}
    if control_states == {False}:
      outcome = "not engaged"
    elif any(r.brake for r in window):
      outcome = "driver braked"
    elif False in control_states:
      outcome = "disengaged"
    else:
      outcome = "under control" if control_states == {True} else "unavailable"
    results.append({"t": rows[end].t, "crossing_40_t": rows[fast].t, "near_stop_t": rows[near_stop].t,
                    "braking_t": rows[start].t, "outcome": outcome, "min_speed_mph": rows[end].speed / MPH,
                    "peak_decel_mps2": max(0., decel) if decel is not None else None, "model_braking_t": model_t,
                    "model_braking_to_stop_s": rows[end].t - model_t if model_t is not None else None,
                    "recovery_in_previous_10s": recovering, "recovery_source": source,
                    "combined_speed_states": combined_states(lookback)})

  for i, row in enumerate(rows):
    if last_fast is not None and low is not None and row.speed - rows[low].speed >= SPEED_REBOUND:
      if near is not None:
        finish(last_fast, low, near)
      approach_floor = low + 1
      last_fast = low = near = None
    if row.speed >= STOP_APPROACH_MIN:
      last_fast, low, near = i, None, None
    elif last_fast is not None:
      if low is None or row.speed < rows[low].speed:
        low = i
      if row.speed <= NEAR_STOP and near is None:
        near = i
      if row.speed < STILL and near is not None:
        finish(last_fast, i, near)
        approach_floor = i + 1
        last_fast = low = near = None
  if last_fast is not None and low is not None and near is not None:
    finish(last_fast, low, near)
  return results


NUDGE_TORQUE = 1.2
LANE_MIN_SPEED = 20 * MPH
CHANGING = ("laneChangeStarting", "laneChangeFinishing")


def directional_torque(row: Sample, direction: str) -> float:
  return row.steering_torque * (1 if direction == "left" else -1)


@dataclass
class LaneAttempt:
  t: float
  direction: str
  reasons: set[str] = field(default_factory=set)
  armed: bool = False
  started_t: float | None = None
  held: bool = False
  nudged: bool = False
  lateral_observed: bool = False
  model_observed: bool = False
  above_min_speed: bool = False

  def observe(self, row: Sample) -> None:
    self.reasons.update(row.lane_reasons)
    self.lateral_observed |= row.lateral is True
    self.model_observed |= row.lane_state is not None
    self.above_min_speed |= row.speed >= LANE_MIN_SPEED

  def finish(self, t: float, outcome: str) -> dict:
    return {"t": self.t, "direction": self.direction, "started_t": self.started_t,
            "outcome": outcome, "end_t": t, "reasons": sorted(self.reasons)}

  def cancel(self, row: Sample) -> dict:
    if row.blinker != self.direction:
      self.reasons.add("blinker off")
    if self.held and not self.nudged:
      self.reasons.add("held torque before the blinker")
    elif self.armed and not self.nudged:
      self.reasons.add("no nudge")
    if not self.lateral_observed:
      self.reasons.add("lateral control inactive or unavailable")
    if not self.model_observed:
      self.reasons.add("lane-change state unavailable")
    if not self.above_min_speed:
      self.reasons.add("below lane-change speed")
    if not self.reasons:
      self.reasons.add("arming ended")
    return self.finish(row.t, "cancelled before start")


def lane_changes(rows: list[Sample]) -> list[dict]:
  attempts = []
  attempt = None

  for previous, row in pairwise(rows):
    changing = row.lane_state in CHANGING
    if attempt is not None:
      attempt.observe(row)
      started_t = attempt.started_t
      finished = row.lane_state in ("off", "preLaneChange")
      prior_torque = directional_torque(previous, attempt.direction)
      torque = directional_torque(row, attempt.direction)
      attempt.nudged |= prior_torque <= NUDGE_TORQUE < torque and row.blinker == attempt.direction
      threshold = 0. if started_t is not None else 2.
      opposed = (row.steering and torque < -threshold) or (previous.steering and prior_torque < -threshold)
      if opposed and (finished or "paused" in row.lane_reasons):
        attempt.reasons.add("torque")
      if started_t is not None and (finished or row.lateral is False):
        # RivPilot can go directly from Starting to Off. Qlogs may omit the
        # completion probability needed to distinguish this from an abort.
        done = (previous.lane_state == "laneChangeFinishing"
                or (row.lane_prob is not None and row.lane_prob < 0.02 and row.t - started_t >= 0.45))
        if row.brake:
          attempt.reasons.add("driver braked")
        if row.lateral is False:
          attempt.reasons.add("lateral control ended")
        if {"torque", "paused", "driver braked", "lateral control ended"} & attempt.reasons:
          outcome = "aborted"
        elif done:
          outcome = "completed"
          attempt.reasons.add("model completion")
        elif row.lane_prob is not None:
          outcome = "aborted"
          attempt.reasons.add("model ended before completion")
        else:
          outcome = "undetermined"
          attempt.reasons.add("completion evidence unavailable")
        attempts.append(attempt.finish(row.t, outcome))
        attempt = None
      elif started_t is None:
        if changing:
          attempt.started_t = row.t
        elif row.blinker != attempt.direction or (attempt.armed and previous.lane_state == "preLaneChange" and row.lane_state == "off"):
          attempts.append(attempt.cancel(row))
          attempt = None
        elif row.lane_state == "preLaneChange":
          attempt.armed = True

    if row.blinker is not None and row.blinker != previous.blinker and attempt is None:
      prior_torque = directional_torque(previous, row.blinker)
      torque = directional_torque(row, row.blinker)
      attempt = LaneAttempt(row.t, row.blinker, armed=row.lane_state == "preLaneChange",
                            started_t=row.t if changing and previous.lane_state not in CHANGING else None,
                            held=prior_torque > NUDGE_TORQUE and torque > NUDGE_TORQUE, nudged=prior_torque <= NUDGE_TORQUE < torque)
      attempt.observe(row)

  if attempt is not None:
    attempt.reasons.add("observation ended")
    attempts.append(attempt.finish(rows[-1].t, "undetermined"))
  return attempts


def summary(chunks: list[list[Sample]]) -> dict:
  seconds = distance = 0.
  disengagements = 0
  overrides = dict.fromkeys(("gas", "brake", "steering"), 0)
  for rows in chunks:
    for left, right in pairwise(rows):
      if left.engaged:
        dt = right.t - left.t
        seconds += dt
        distance += max(0., (left.speed + right.speed) / 2.) * dt
        disengagements += right.engaged is False
      if left.engaged or right.engaged:
        for key in overrides:
          overrides[key] += bool(getattr(right, key) and not getattr(left, key))
  observed = any(r.engaged is not None for rows in chunks for r in rows)
  return {"engaged_seconds": seconds if observed else None, "engaged_distance_miles": distance / 1609.344 if observed else None,
          "disengagements": disengagements if observed else None, "driver_overrides": overrides if observed else None,
          "engagement_observed": observed}


SECTION_SERVICES = {
  "standstill_departures": ("carState", "carControl", "carOutput", "modelV2", "drivingModelData", "carStateSP"),
  "speed_tracking": ("carState", "carControl", "longitudinalPlanSP", "longitudinalPlan", "modelV2", "drivingModelData"),
  "alerts": ("selfdriveState",),
  "stops": ("carState", "carControl", "longitudinalPlanSP", "longitudinalPlan", "modelV2", "drivingModelData"),
  "lane_changes": ("carState", "carControl", "modelV2", "drivingModelData", "selfdriveState",
                   "selfdriveStateSP", "onroadEvents", "onroadEventsSP"),
  "summary": ("carState", "carControl", "selfdriveState"),
}


def coverage(drive: Drive) -> dict:
  joined = dict.fromkeys(("lateral", "target", "acceleration", "lane_state", "engagement", "torque", "wheel_touch", "recovery", "lead_stop"), 0)
  for rows in drive.chunks:
    for row in rows:
      joined["lateral"] += row.lateral is not None
      joined["target"] += row.longitudinal is not None and row.target is not None
      joined["acceleration"] += row.accel is not None or row.planner_accel is not None
      joined["lane_state"] += row.lane_state is not None
      joined["engagement"] += row.engaged is not None
      joined["torque"] += row.torque_can is not None
      joined["wheel_touch"] += row.touch is not None
      joined["recovery"] += row.recovery is not None
      joined["lead_stop"] += row.lead_present is not None and row.should_stop is not None
  evidence = {"standstill_departures": ("lateral", "torque", "wheel_touch"), "speed_tracking": ("target", "lead_stop", "recovery"),
              "alerts": (), "stops": ("acceleration", "recovery"), "lane_changes": ("lane_state",), "summary": ("engagement",)}
  return {section: {"service_frames": {service: drive.frames[service] for service in services},
                    "joined_car_state_frames": {key: joined[key] for key in evidence[section]}}
          for section, services in SECTION_SERVICES.items()}


def analyze(drive: Drive) -> dict:
  departures, drifts, steps, events, attempts = [], [], [], [], []
  activations = 0
  for rows in drive.chunks:
    pullaways, drift = standstill(rows)
    departures.extend(pullaways)
    drifts.extend(drift)
    steps.extend(speed_tracking(rows))
    events.extend(stops(rows))
    attempts.extend(lane_changes(rows))
    activations += sum(right.blinker is not None and right.blinker != left.blinker for left, right in pairwise(rows))

  def per_hour(n: int):
    return n * 3600. / drive.alert_seconds if drive.alert_seconds > 0 else None

  def counts(selections):
    return [{"alert_type": kind, "sound": sound, "count": n, "per_hour": per_hour(n)}
            for (kind, sound), n in sorted(selections.items())]

  maximum = peak(r["peak_angle_change_deg"] for r in drifts)
  return {
    "coverage": coverage(drive),
    "standstill_departures": {"events": departures, "stopping_drift": drifts,
                              "max_stopping_drift_deg": abs(maximum) if maximum is not None else None,
                              "signed_max_stopping_drift_deg": maximum},
    "speed_tracking": steps,
    "alerts": {"audible_total": drive.audible.total() if drive.alert_samples else None, "audible_per_hour": per_hour(drive.audible.total()),
               "emulated_chime_total": drive.emulated.total() if drive.alert_samples else None, "emulated_chimes_per_hour": per_hour(drive.emulated.total()),
               "soundd_rule": drive.soundd_rule, "observed_seconds": drive.alert_seconds, "state_observed": drive.alert_samples > 0,
               "audible": counts(drive.audible), "emulated_chimes": counts(drive.emulated),
               "visual_only": {name: drive.visual[name] for name in VISUAL_ALERTS} if drive.alert_samples else None},
    "stops": events,
    "lane_changes": {"blinker_activations": activations, "started": sum(a["started_t"] is not None for a in attempts),
                     "completed": sum(a["outcome"] == "completed" for a in attempts),
                     "aborted": sum(a["outcome"] == "aborted" for a in attempts),
                     "cancelled_before_start": sum(a["outcome"] == "cancelled before start" for a in attempts), "events": attempts},
    "summary": summary(drive.chunks),
  }
