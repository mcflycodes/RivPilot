"""Build gate metrics: physical quantities worked out from the neutral signal arrays the worker writes.

Nothing here imports openpilot. Signals are (time, value) series per build; everything is resampled onto one
100 Hz grid over the scenario window with the last value held, so two builds are compared frame for frame.

Three groups:
  build_metrics     what one build asked for on the logged inputs (wire steering, accel request, lead, learner)
  paired_metrics    candidate minus baseline, frame by frame
  recorded_metrics  what the truck did in the recording itself; only meaningful for the build that recorded it
"""
from collections.abc import Mapping

import numpy as np

GRID_HZ = 100.0
DT = 1.0 / GRID_HZ
NAN = float("nan")

ONSET_ACCEL = -0.5        # m/s^2, a braking request counts from here
ONSET_HOLD_S = 0.25       # s it has to stay there
HORIZON_S = 4.0           # s, how long a difference in the acceleration request is carried in a recorded stop
TTC_CAP = 30.0            # s, time to collision is reported up to here
REQUEST_FLOOR = 0.1       # m/s^2, request differences below this are replay noise
CREEP_SPEED = 3.0         # m/s, required deceleration is not judged below this
REST_SPEED = 0.3          # m/s, the recorded truck is at rest below this
RATE_WINDOW_S = 0.2       # s, steering rates are averaged over this
RATE_DEADBAND = 15.0      # deg/s, command rate reversals inside this are not counted
LANE_MIN_PROB = 0.7
LANE_MIN_SPEED = 10.0
LANE_MAX_WHEEL = 6.0


class Signals:
  """Read access to one worker output (signals.npz or any mapping of name -> array)."""

  def __init__(self, arrays: Mapping[str, np.ndarray]):
    self.arrays = arrays

  def has(self, prefix: str, name: str) -> bool:
    return f"{prefix}/{name}/t" in self.arrays

  def raw(self, prefix: str, name: str, column: str) -> tuple[np.ndarray, np.ndarray]:
    t_key, v_key = f"{prefix}/{name}/t", f"{prefix}/{name}/{column}"
    if t_key not in self.arrays or v_key not in self.arrays:
      return np.zeros(0), np.zeros(0)
    return np.asarray(self.arrays[t_key], dtype=float), np.asarray(self.arrays[v_key], dtype=float)

  def on(self, grid: np.ndarray, prefix: str, name: str, column: str) -> np.ndarray:
    """The series on the grid, last value held. NaN before the first sample or when the series is missing."""
    t, v = self.raw(prefix, name, column)
    out = np.full(len(grid), NAN)
    if len(t) == 0:
      return out
    index = np.searchsorted(t, grid, side="right") - 1
    ok = index >= 0
    out[ok] = v[index[ok]]
    return out


def make_grid(t0: float, t1: float) -> np.ndarray:
  return t0 + np.arange(max(int(round((t1 - t0) * GRID_HZ)), 0) + 1) * DT


def truthy(values: np.ndarray) -> np.ndarray:
  return np.nan_to_num(values, nan=0.0) > 0.5


def longest_run(mask: np.ndarray) -> float:
  """Longest run of True, in seconds."""
  if not mask.any():
    return 0.0
  padded = np.concatenate(([False], mask, [False])).astype(int)
  edges = np.flatnonzero(np.diff(padded))
  return float((edges[1::2] - edges[::2]).max() * DT)


def share(mask: np.ndarray, of: np.ndarray) -> float:
  total = int(of.sum())
  return float((mask & of).sum() / total) if total else NAN


def first_sustained(mask: np.ndarray, hold_s: float) -> int | None:
  need = max(int(round(hold_s * GRID_HZ)), 1)
  run = 0
  for i, value in enumerate(mask):
    run = run + 1 if value else 0
    if run >= need:
      return i - need + 1
  return None


def stats(diff: np.ndarray, mask: np.ndarray) -> dict[str, float]:
  values = diff[mask & np.isfinite(diff)]
  if len(values) < 20:
    return {"median": NAN, "mean": NAN, "p95abs": NAN}
  return {"median": float(np.median(values)), "mean": float(np.mean(values)), "p95abs": float(np.percentile(np.abs(values), 95))}


class Scene:
  """The logged side of a scenario on the grid: what the truck and the driver did."""

  def __init__(self, sig: Signals, scenario: Mapping):
    t0, t1 = (float(x) for x in scenario["window"])
    self.scenario = scenario
    self.grid = grid = make_grid(t0, t1)
    self.v = np.nan_to_num(sig.on(grid, "log", "carState", "vEgo"))
    self.a = np.nan_to_num(sig.on(grid, "log", "carState", "aEgo"))
    self.wheel = np.nan_to_num(sig.on(grid, "log", "carState", "steeringAngleDeg"))
    self.brake = truthy(sig.on(grid, "log", "carState", "brakePressed"))
    self.pressed = truthy(sig.on(grid, "log", "carState", "steeringPressed"))
    self.moving = self.v > 0.1

    # where the driver took over braking, and where the recorded truck came to rest
    self.takeover = self._index(scenario.get("takeover_t"))
    if self.takeover is None and scenario.get("takeover_t") is None:
      pressed = np.flatnonzero(self.brake & (self.v > 0.5))
      self.takeover = int(pressed[0]) if len(pressed) else None
    self.rest = self._index(scenario.get("rest_t"))
    if self.rest is None and scenario.get("rest_t") is None:
      was_moving = np.maximum.accumulate(self.v) > 2.0
      resting = np.flatnonzero((self.v < REST_SPEED) & was_moving)
      self.rest = int(resting[0]) if len(resting) else None

    # travel left to the recorded rest point, from every grid point
    travelled = np.concatenate(([0.0], np.cumsum(self.v[:-1] * DT)))
    total = None
    if self.rest is not None:
      total = travelled[self.rest]
    elif self.takeover is not None and scenario.get("distance_at_takeover_m") is not None:
      total = travelled[self.takeover] + float(scenario["distance_at_takeover_m"])
    self.travelled = travelled
    self.total = total
    ends = [i for i in (self.takeover, self.rest) if i is not None]
    self.eval_end = min(ends) if ends else len(grid) - 1

    gap = scenario.get("stop_gap_m")
    if gap is None and self.rest is not None:
      lead = sig.on(grid, "log", "radarState", "lead0.dRel")[self.rest]
      present = truthy(sig.on(grid, "log", "radarState", "lead0.status"))[self.rest]
      gap = float(lead) if present and np.isfinite(lead) else None
    self.gap = gap

  def _index(self, t) -> int | None:
    if t is None:
      return None
    i = int(round((float(t) - self.grid[0]) * GRID_HZ))
    return i if 0 <= i < len(self.grid) else None


def steering_metrics(sig: Signals, scene: Scene, limit_deg: float) -> dict[str, float]:
  grid = scene.grid
  out: dict[str, float] = {}
  if not sig.has("out", "wire/angle") and not sig.has("out", "wire/torque"):
    return out
  wanted = truthy(sig.on(grid, "out", "carControl", "latActive")) & scene.moving
  angle_on = truthy(sig.on(grid, "out", "wire/angle", "enable"))
  torque_on = truthy(sig.on(grid, "out", "wire/torque", "enable"))
  both_off = wanted & ~angle_on & ~torque_on
  below = np.abs(scene.wheel) < limit_deg
  out["assist_off_longest_s"] = longest_run(both_off)
  out["assist_off_below_limit_longest_s"] = longest_run(both_off & below)
  out["assist_off_share"] = share(both_off, wanted)
  out["assist_off_past_limit_share"] = share(both_off, wanted & ~below)
  out["angle_channel_share"] = share(angle_on, wanted)
  out["torque_channel_share"] = share(torque_on, wanted)
  torque = np.abs(sig.on(grid, "out", "wire/torque", "cmd"))
  out["torque_cmd_peak"] = float(np.nanmax(np.where(torque_on, torque, 0.0))) if len(grid) else NAN

  # command rate while the angle channel steers, averaged over RATE_WINDOW_S so one coarse step is not a rate
  cmd = sig.on(grid, "out", "wire/angle", "cmd")
  n = max(int(round(RATE_WINDOW_S * GRID_HZ)), 1)
  out["angle_cmd_rate_peak"] = out["angle_cmd_reversals"] = out["angle_start_step_max"] = 0.0
  if len(grid) > 2 * n:
    steady = np.convolve(angle_on.astype(float), np.ones(n + 1), mode="valid") > n + 0.5  # channel on through the window
    rate = (cmd[n:] - cmd[:-n]) / RATE_WINDOW_S
    rate = np.where(steady & np.isfinite(rate), rate, 0.0)
    out["angle_cmd_rate_peak"] = float(np.abs(rate).max())
    out["angle_cmd_reversals"] = float(reversals(rate, RATE_DEADBAND))
  starts = np.flatnonzero(angle_on[1:] & ~angle_on[:-1]) + 1
  if len(starts):
    out["angle_start_step_max"] = float(np.nanmax(np.abs(cmd[starts] - scene.wheel[starts])))
  return out


def reversals(rate: np.ndarray, deadband: float) -> int:
  """Times the rate swings from beyond the deadband one way to beyond it the other way."""
  strong = np.sign(rate[np.abs(rate) > deadband])
  return int(np.count_nonzero(np.diff(strong) != 0))


def carried(values: np.ndarray, horizon_s: float) -> np.ndarray:
  """Integral of the values over the last horizon_s seconds, at every grid point."""
  total = np.concatenate(([0.0], np.cumsum(values * DT)))
  n = int(round(horizon_s * GRID_HZ))
  index = np.arange(len(values))
  return total[index + 1] - total[np.maximum(index + 1 - n, 0)]


def departure(scene: Scene, request: np.ndarray, active: np.ndarray, logged_request: np.ndarray, logged_active: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
  """How much faster and further along this build would be than the recorded truck, at every grid point.

  The recorded stop is the starting point: a build that asks for what the recording asked for gets the recorded
  stop back exactly, grade and brake response included. A request that differs moves the speed, but only for
  HORIZON_S seconds. Past that the build would have been reacting to a different situation than the recorded
  one, and what it asked for on the recorded inputs says nothing more. Where the build is not controlling, or
  the recording was not, there is no difference to carry."""
  usable = active & logged_active & np.isfinite(request) & np.isfinite(logged_request)
  extra_accel = np.where(usable, np.nan_to_num(request) - np.nan_to_num(logged_request), 0.0)
  # a replay reproduces its own recording to within REQUEST_FLOOR; less than that is not a difference
  extra_accel = np.sign(extra_accel) * np.maximum(np.abs(extra_accel) - REQUEST_FLOOR, 0.0)
  extra_speed = carried(extra_accel, HORIZON_S)
  return extra_speed, carried(extra_speed, HORIZON_S)


def stop_metrics(sig: Signals, scene: Scene, min_gap_m: float) -> dict[str, float]:
  """Braking for something that is standing still or slower: a line, or the vehicle ahead."""
  grid = scene.grid
  out: dict[str, float] = {}
  active = truthy(sig.on(grid, "out", "carControl", "longActive"))
  request = sig.on(grid, "out", "carControl", "accel")
  plan = sig.on(grid, "out", "longitudinalPlan", "aTarget")
  end = scene.eval_end
  span = slice(0, end + 1)
  controlled = active[span]
  requested = request[span][controlled]
  out["accel_request_min"] = float(np.nanmin(requested)) if np.isfinite(requested).any() else NAN
  out["plan_accel_min"] = float(np.nanmin(plan[span])) if np.isfinite(plan[span]).any() else NAN

  # room left and closing speed in the recording: to the vehicle ahead where the radar has one, else to the
  # point where the recorded truck came to rest
  room = np.full(len(grid), np.nan)      # to the obstacle
  margin = np.zeros(len(grid))           # part of the room that has to stay free at the end
  closing = np.full(len(grid), np.nan)
  if scene.total is not None:
    room = scene.total - scene.travelled + (max(scene.gap, 0.0) if scene.gap is not None else 0.0)
    margin = np.full(len(grid), min_gap_m if scene.gap is not None else 0.0)
    closing = scene.v.copy()
  elif scene.scenario.get("kind") == "stopped_lead":
    lead = truthy(sig.on(grid, "log", "radarState", "lead0.status"))
    lead_room = sig.on(grid, "log", "radarState", "lead0.dRel")
    lead_closing = -sig.on(grid, "log", "radarState", "lead0.vRel")
    use = lead & np.isfinite(lead_room) & np.isfinite(lead_closing)
    room = np.where(use, lead_room, np.nan)
    margin = np.full(len(grid), min_gap_m)
    closing = np.where(use, lead_closing, np.nan)
  if not np.isfinite(room[span]).any():
    return out

  extra_speed, extra_travel = departure(scene, request, active, sig.on(grid, "log", "carControl", "accel"),
                                        truthy(sig.on(grid, "log", "carControl", "longActive")))
  room = room - extra_travel
  closing = closing + extra_speed
  # below walking pace the last metre decides nothing and the division runs away
  judged = np.isfinite(room) & (closing >= CREEP_SPEED) & (scene.v + extra_speed >= CREEP_SPEED)
  stopping_room = np.maximum(room - margin, 0.1)
  required = np.where(judged, closing ** 2 / (2.0 * stopping_room), 0.0)
  ttc = np.where(judged, np.maximum(room, 0.0) / np.maximum(closing, 0.1), np.inf)

  onset = first_sustained(active[span] & (request[span] <= ONSET_ACCEL), ONSET_HOLD_S)
  at = end if onset is None else onset
  before = slice(0, at + 1)
  out["brake_onset_s"] = NAN if onset is None else float(onset * DT)
  out["no_brake_onset"] = float(onset is None)
  # the worst it got before the build began to brake (or before the driver did, if the build never began)
  out["required_decel_at_onset"] = float(required[before].max())
  out["onset_ttc_s"] = float(min(ttc[before].min(), TTC_CAP))
  out["required_decel_peak"] = float(required[span].max())
  return out


def lead_metrics(sig: Signals, scene: Scene) -> dict[str, float]:
  grid = scene.grid
  if not sig.has("out", "radarState"):
    return {}
  span = slice(0, scene.eval_end + 1)
  present = truthy(sig.on(grid, "out", "radarState", "lead0.status"))[span]
  d_rel = sig.on(grid, "out", "radarState", "lead0.dRel")[span]
  out = {"lead_present_share": float(present.mean()) if len(present) else NAN}
  first = np.flatnonzero(present)
  if len(first):
    out["lead_select_s"] = float(first[0] * DT)
    out["lead_select_range_m"] = float(d_rel[first[0]])
    out["lead_missing_after_select_s"] = float((~present[first[0]:]).sum() * DT)
  else:
    out["lead_select_s"] = out["lead_select_range_m"] = out["lead_missing_after_select_s"] = NAN
  return out


def learner_metrics(sig: Signals, scene: Scene) -> dict[str, float]:
  out = {}
  for name, column in (("angle_offset_deg", "angleOffsetDeg"), ("angle_offset_average_deg", "angleOffsetAverageDeg"),
                       ("steer_ratio", "steerRatio"), ("stiffness_factor", "stiffnessFactor")):
    values = sig.on(scene.grid, "out", "vehicleParameters", column)
    out[f"{name}_end"] = float(values[-1]) if len(values) else NAN
  return out


def build_metrics(sig: Signals, scenario: Mapping, bounds: Mapping) -> dict[str, float]:
  scene = Scene(sig, scenario)
  out = steering_metrics(sig, scene, float(bounds.get("steer_limit_deg", 90.0)))
  out.update(stop_metrics(sig, scene, float(bounds.get("min_stop_gap_m", 0.0))))
  out.update(lead_metrics(sig, scene))
  out.update(learner_metrics(sig, scene))
  curvature = sig.on(scene.grid, "out", "carControl", "curvature")
  out["curvature_abs_peak"] = float(np.nanmax(np.abs(curvature))) if np.isfinite(curvature).any() else NAN
  return out


def paired_metrics(base: Signals, cand: Signals, scenario: Mapping, prefixes: tuple[str, str] = ("out", "out")) -> dict[str, float]:
  """Candidate minus baseline, frame by frame. With prefixes ("log", "out") the same code measures how closely
  one build's replay reproduces its own recording."""
  scene = Scene(cand, scenario)
  grid = scene.grid
  pb, pc = prefixes

  def both(name, column):
    return base.on(grid, pb, name, column), cand.on(grid, pc, name, column)

  out: dict[str, float] = {}
  b_on, c_on = (truthy(x) for x in both("wire/angle", "enable"))
  b_cmd, c_cmd = both("wire/angle", "cmd")
  for key, value in stats(c_cmd - b_cmd, b_on & c_on).items():
    out[f"wire_angle_diff_{key}"] = value
  fast_straight = b_on & c_on & (scene.v >= 25.0) & (np.abs(scene.wheel) < LANE_MAX_WHEEL)
  out["wire_angle_diff_highway_median"] = stats(c_cmd - b_cmd, fast_straight)["median"]
  b_tq, c_tq = (truthy(x) for x in both("wire/torque", "enable"))
  b_lat, c_lat = (truthy(x) for x in both("carControl", "latActive"))
  wanted = (b_lat | c_lat) & scene.moving
  out["angle_channel_mismatch_share"] = share(b_on != c_on, wanted)
  out["torque_channel_mismatch_share"] = share(b_tq != c_tq, wanted)
  b_curv, c_curv = both("carControl", "curvature")
  curvature = stats(c_curv - b_curv, b_lat & c_lat)
  out["curvature_diff_median"], out["curvature_diff_p95abs"] = curvature["median"], curvature["p95abs"]

  span = np.arange(len(grid)) <= scene.eval_end
  b_long, c_long = (truthy(x) for x in both("carControl", "longActive"))
  b_acc, c_acc = both("carControl", "accel")
  accel = stats(c_acc - b_acc, b_long & c_long & span)
  out["accel_request_diff_median"], out["accel_request_diff_p95abs"] = accel["median"], accel["p95abs"]
  b_plan, c_plan = both("longitudinalPlan", "aTarget")
  plan = stats(c_plan - b_plan, span)
  out["plan_accel_diff_median"], out["plan_accel_diff_p95abs"] = plan["median"], plan["p95abs"]

  b_lead, c_lead = (truthy(x) for x in both("radarState", "lead0.status"))
  out["lead_mismatch_share"] = share(b_lead != c_lead, np.ones(len(grid), dtype=bool)) if len(grid) else NAN
  b_range, c_range = both("radarState", "lead0.dRel")
  out["lead_range_diff_p95abs"] = stats(c_range - b_range, b_lead & c_lead)["p95abs"]
  b_off, c_off = both("vehicleParameters", "angleOffsetDeg")
  out["angle_offset_diff_end"] = float(c_off[-1] - b_off[-1]) if len(grid) else NAN
  return out


def recorded_metrics(sig: Signals, scenario: Mapping) -> dict[str, float]:
  """What happened in the recording. These describe the build that made it, in closed loop, driver included."""
  scene = Scene(sig, scenario)
  grid = scene.grid
  out: dict[str, float] = {}
  left = sig.on(grid, "log", "modelV2", "laneLeftY")
  right = sig.on(grid, "log", "modelV2", "laneRightY")
  prob = np.minimum(np.nan_to_num(sig.on(grid, "log", "modelV2", "laneLeftProb")), np.nan_to_num(sig.on(grid, "log", "modelV2", "laneRightProb")))
  width = right - left
  blinker = truthy(sig.on(grid, "log", "carState", "leftBlinker")) | truthy(sig.on(grid, "log", "carState", "rightBlinker"))
  assisted = truthy(sig.on(grid, "log", "carControl", "latActive"))
  eligible = (assisted & (scene.v >= LANE_MIN_SPEED) & (np.abs(scene.wheel) < LANE_MAX_WHEEL) & (prob >= LANE_MIN_PROB) & ~blinker
              & (width > 2.8) & (width < 4.4) & ~scene.pressed)
  out["lane_eligible_s"] = float(eligible.sum() * DT)
  if out["lane_eligible_s"] >= 5.0:
    # positive: the truck sits left of the middle of its lane
    offset = (left + right)[eligible] / 2.0
    out["lane_offset_median_m"] = float(np.median(offset))
    out["lane_offset_abs_median_m"] = float(abs(np.median(offset)))
    out["lane_offset_abs_p95_m"] = float(np.percentile(np.abs(offset), 95))
  else:
    out["lane_offset_median_m"] = out["lane_offset_abs_median_m"] = out["lane_offset_abs_p95_m"] = NAN
  moving_assisted = assisted & scene.moving
  rate = np.where(moving_assisted, np.nan_to_num(sig.on(grid, "log", "carState", "steeringRateDeg")), 0.0)
  n = max(int(round(RATE_WINDOW_S * GRID_HZ)), 1)
  rate = np.convolve(rate, np.ones(n) / n, mode="same") if len(rate) > n else rate
  out["wheel_rate_peak"] = float(np.abs(rate).max()) if moving_assisted.any() else NAN
  out["wheel_reversals"] = float(reversals(rate, RATE_DEADBAND)) if moving_assisted.any() else NAN
  out["driver_braked"] = float(scene.takeover is not None)
  decel = -scene.a[truthy(sig.on(grid, "log", "carControl", "longActive"))]
  out["measured_decel_peak"] = float(decel.max()) if len(decel) else NAN
  return out
