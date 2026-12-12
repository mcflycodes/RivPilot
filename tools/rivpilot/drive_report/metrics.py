"""Compute comparable drive metrics from timestamped telemetry."""
from bisect import bisect_left
from dataclasses import dataclass, field
from itertools import pairwise
from statistics import median

from tools.rivpilot.drive_report.logs import MPH, VISUAL_ALERTS, Drive, Sample

STILL = 0.3
MOVING = 3.
STEP_MPH = 3.
TARGET_TOLERANCE = 0.05 * MPH
BURST_SECONDS = 1.
BRAKING = -0.02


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
        drifts.append({"t": row.t, "max_abs_angle_change_deg": abs(drift) if drift is not None else None})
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
  """Collect target movements within one second into a single button/cap transition."""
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
    if last and row.t - rows[last].t > BURST_SECONDS:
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


def step(rows: list[Sample], before: float, onset: Sample) -> dict:
  first = rows[0]
  target = first.target
  assert target is not None
  increasing = target > before
  reached = next((r for r in rows if abs(r.speed - target) <= MPH), None)
  transient_end = reached.t if reached is not None else rows[-1].t
  transient = [r for r in rows if r.t <= transient_end]
  dt_by_limiter: dict[str, float] = {}
  for left, right in pairwise(transient):
    if left.limiter:
      dt_by_limiter[left.limiter] = dt_by_limiter.get(left.limiter, 0.) + right.t - left.t
  limiter = max(dt_by_limiter, key=lambda k: dt_by_limiter[k]) if dt_by_limiter else first.limiter
  tail = [r.speed - target for r in rows if r.t >= rows[-1].t - 5.]
  # Only describe the tail as steady-state once the final target has held for five seconds.
  steady_error = median(tail) / MPH if rows[-1].t - first.t >= 5. else None
  recovery, source = recovery_status(transient)
  return {"t": first.t, "onset_t": onset.t, "from_mph": before / MPH, "to_mph": target / MPH,
          "time_to_within_1_mph_s": reached.t - first.t if reached is not None else None,
          "observation_seconds": rows[-1].t - first.t,
          "limiter": limiter, "limiter_seconds": dict(dt_by_limiter), "recovery_active": recovery,
          "recovery_source": source, "steady_state_error_mph": steady_error,
          "overshoot_v_ego_mph": overshoot([r.speed for r in rows], target, increasing),
          "overshoot_cluster_mph": overshoot([r.cluster for r in rows if r.cluster is not None], target, increasing)}


def speed_tracking(rows: list[Sample]) -> list[dict]:
  steps = []
  run: list[Sample] = []

  def finish():
    if not run:
      return
    changes = target_changes(run)
    ends = [onset for onset, _, _ in changes[1:]] + [len(run)]
    for (onset, final, before), end in zip(changes, ends, strict=False):
      target = run[final].target
      assert target is not None
      if abs(target - before) >= (STEP_MPH - 0.001) * MPH:
        steps.append(step(run[final:end], before, run[onset]))

  for row in rows:
    if row.longitudinal and row.target is not None:
      run.append(row)
    elif run:
      finish()
      run = []
  finish()
  return steps


def stops(rows: list[Sample]) -> list[dict]:
  results = []
  active_since = 0
  last_fast = None
  for i, row in enumerate(rows):
    if not row.longitudinal:
      active_since = i + 1
      last_fast = None
    elif row.speed >= 40 * MPH:
      last_fast = i
    elif row.speed < STILL:
      if last_fast is not None:
        # Start the measured slowdown at the last 40 mph crossing. Include any
        # uninterrupted model braking and measured decel leading into that crossing.
        start = last_fast
        while start > active_since and (accel := rows[start - 1].model_accel) is not None and accel < BRAKING:
          start -= 1
        braking = next((r for r in rows[start:i + 1] if r.model_accel is not None and r.model_accel < BRAKING), None)
        model_t = braking.model_t if braking is not None else None
        lookback = [r for r in rows[active_since:i] if model_t is not None and model_t - 10. <= r.t < model_t]
        recovering, source = recovery_status(lookback)
        decel = max((-r.accel for r in rows[start:i + 1] if r.accel is not None), default=None)
        results.append({"t": row.t, "peak_decel_mps2": max(0., decel) if decel is not None else None,
                        "model_braking_t": model_t, "model_braking_to_stop_s": row.t - model_t if model_t is not None else None,
                        "recovery_in_previous_10s": recovering, "recovery_source": source})
      last_fast = None
      active_since = i
  return results


@dataclass
class LaneAttempt:
  t: float
  direction: str
  reasons: set[str] = field(default_factory=set)
  armed: bool = False
  started_t: float | None = None

  def finish(self, t: float, outcome: str) -> dict:
    return {"t": self.t, "direction": self.direction, "started_t": self.started_t,
            "outcome": outcome, "end_t": t, "reasons": sorted(self.reasons)}


def lane_changes(rows: list[Sample]) -> list[dict]:
  attempts = []
  attempt = None
  signal = rows[0].blinker
  previous = rows[0]

  for row in rows[1:]:
    if attempt is not None:
      reasons = attempt.reasons
      started_t = attempt.started_t
      started = started_t is not None
      changing = row.lane_state in ("laneChangeStarting", "laneChangeFinishing")
      finished = row.lane_state in ("off", "preLaneChange") and started
      reasons.update(row.lane_reasons)
      directional = row.steering_torque * (1 if attempt.direction == "left" else -1)
      threshold = 0. if started else 2.
      opposed = row.steering and directional < -threshold
      if opposed and (finished or row.lane_state == "off" or "paused" in row.lane_reasons):
        reasons.add("torque")
      if finished and started_t is not None:
        # RivPilot can go directly from Starting to Off. Its model completion
        # predicate is available in rlogs, while qlogs may only show the transition.
        done = (previous.lane_state == "laneChangeFinishing"
                or (row.lane_prob is not None and row.lane_prob < 0.02 and row.t - started_t >= 0.45))
        interruption = opposed or "paused" in reasons or row.brake or row.lateral is False
        attempts.append(attempt.finish(row.t, "aborted" if interruption else "completed" if done else "undetermined"))
        attempt = None
      elif not changing and row.blinker != attempt.direction:
        attempts.append(attempt.finish(row.t, "aborted" if reasons or attempt.armed else "not_started"))
        attempt = None
      elif changing and not started and row.lateral:
        attempt.started_t = row.t
      elif row.lane_state == "preLaneChange":
        attempt.armed = True
    if row.blinker is not None and row.blinker != signal and attempt is None:
      attempt = LaneAttempt(row.t, row.blinker, set(row.lane_reasons), row.lane_state == "preLaneChange")
    signal, previous = row.blinker, row

  if attempt is not None:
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
  return {"engaged_seconds": seconds, "engaged_distance_miles": distance / 1609.344,
          "disengagements": disengagements, "driver_overrides": overrides,
          "engagement_observed": any(r.engaged is not None for rows in chunks for r in rows)}


def analyze(drive: Drive) -> dict:
  departures, drifts, steps, events, attempts = [], [], [], [], []
  for rows in drive.chunks:
    pullaways, drift = standstill(rows)
    departures.extend(pullaways)
    drifts.extend(drift)
    steps.extend(speed_tracking(rows))
    events.extend(stops(rows))
    attempts.extend(lane_changes(rows))

  def per_hour(n: int):
    return n * 3600. / drive.alert_seconds if drive.alert_seconds > 0 else None

  return {
    "standstill_departures": {"events": departures, "stopping_drift": drifts,
                              "max_stopping_drift_deg": max((r["max_abs_angle_change_deg"] for r in drifts
                                                             if r["max_abs_angle_change_deg"] is not None), default=None)},
    "speed_tracking": steps,
    "alerts": {"audible_total": drive.audible.total(), "audible_per_hour": per_hour(drive.audible.total()),
               "observed_seconds": drive.alert_seconds, "state_observed": drive.alert_samples > 0,
               "audible": [{"alert_type": kind, "sound": sound, "count": n, "per_hour": per_hour(n)}
                           for (kind, sound), n in sorted(drive.audible.items())],
               "visual_only": {name: drive.visual[name] for name in VISUAL_ALERTS}},
    "stops": events,
    "lane_changes": {"blinker_activations": len(attempts), "started": sum(a["started_t"] is not None for a in attempts),
                     "completed": sum(a["outcome"] == "completed" for a in attempts),
                     "aborted": sum(a["outcome"] == "aborted" for a in attempts), "events": attempts},
    "summary": summary(drive.chunks),
  }
