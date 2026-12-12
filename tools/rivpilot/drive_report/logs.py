"""Project local LogReader messages onto the signals used by the drive report."""
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from heapq import heappop, heappush
from math import isfinite
from pathlib import Path
import re

from tools.rivpilot.drive_report.sounds import UNKNOWN_RULE, SoundReplay, sound_rule

MPH = 0.44704
MAX_GAP = 2.0
SEGMENT_OVERLAP_NS = 100_000_000
VISUAL_ALERTS = ("speedBelowTarget", "uncertainStop", "speedLimitPreActive", "speedLimitActive",
                 "speedLimitChanged", "speedLimitPending", "speedLimitDataLost")
LANE_ALERTS = {"laneChangeBlocked": "laneChangeBlocked", "laneChangeRoadEdge": "roadEdge",
               "laneChangePaused": "paused", "laneChangePausedTakeControl": "paused"}
# These names may appear in older and newer recordings. Never export their selections.
EXCLUDED_ALERT = re.compile(r"(?i)driver(?:Distracted|Unresponsive|Monitoring)|^tooDistracted|^dmUnavail")
TOPICS = {"carState", "carStateSP", "carControl", "carOutput", "selfdriveState", "selfdriveStateSP",
          "longitudinalPlan", "longitudinalPlanSP", "modelV2", "drivingModelData", "onroadEvents", "onroadEventsSP", "clocks"}
CAPS = {"sccVision": "curve cap", "curveSpeed": "curve cap", "sccMap": "map cap", "speedLimitAssist": "speed limit cap"}


@dataclass(slots=True)
class Sample:
  t: float
  speed: float
  cluster: float | None = None
  accel: float | None = None
  angle: float | None = None
  lateral: bool | None = None
  longitudinal: bool | None = None
  engaged: bool | None = None
  gas: bool = False
  brake: bool = False
  steering: bool = False
  steering_torque: float = 0.
  torque_can: float | None = None
  touch: bool | None = None
  target: float | None = None
  cap: str | None = None
  limiter: str | None = None
  recovery: bool | None = None
  recovery_source: str | None = None
  combined_state: str | None = None
  planner_accel: float | None = None
  lead_present: bool | None = None
  should_stop: bool | None = None
  model_t: float | None = None
  model_accel: float | None = None
  curvature: float | None = None
  blinker: str | None = None
  lane_state: str | None = None
  lane_prob: float | None = None
  lane_reasons: frozenset[str] = field(default_factory=frozenset)


@dataclass
class Drive:
  chunks: list[list[Sample]] = field(default_factory=list)
  start: float | None = None
  end: float | None = None
  wall_offset: float | None = None
  alert_seconds: float = 0.
  alert_samples: int = 0
  audible: Counter[tuple[str, str]] = field(default_factory=Counter)
  emulated: Counter[tuple[str, str]] = field(default_factory=Counter)
  frames: Counter[str] = field(default_factory=Counter)
  recorded_commit: str | None = None
  soundd_rule: str = UNKNOWN_RULE
  visual: Counter[str] = field(default_factory=Counter)


def segment_logs(directory: Path, route: str, kind: str) -> Iterable[tuple[int, Path]]:
  """Find numerically ordered archive segments and prefer an rlog per segment in auto mode."""
  if not re.fullmatch(r"[\w-]+", route):
    raise ValueError("route must be an archive route name")
  kinds = ("rlog", "qlog") if kind == "auto" else (kind,)
  segments = []
  for path in directory.iterdir():
    prefix, _, suffix = path.name.rpartition("--")
    if path.is_dir() and prefix == route and suffix.isascii() and suffix.isdecimal():
      segments.append((int(suffix), path))
  seen = set()
  for segment, path in sorted(segments):
    if segment in seen:
      raise ValueError(f"duplicate segment number {segment}")
    seen.add(segment)
    for name in (path / f"{log}{ext}" for log in kinds for ext in (".zst", ".bz2", "")):
      if name.is_file():
        yield segment, name
        break


def local_events(path: Path) -> Iterable:
  from openpilot.tools.lib.logreader import LogReader

  # One reader per segment so decoded messages can be released before the next segment.
  return iter(LogReader(str(path.resolve(strict=True)), sort_by_time=True, only_union_types=True, sources=[]))


def finite(value: float) -> float | None:
  return float(value) if isfinite(value) else None


def enum_name(value) -> str:
  try:
    return str(value)
  except RuntimeError:
    # pycapnp raises on an enum ordinal newer than the reader schema.
    return f"unknown({value.raw})"


@dataclass
class Alerts:
  previous_t: float | None = None
  previous_sound: int = 0
  selection: str = ""
  sounded: bool = False
  soundd: SoundReplay = field(default_factory=SoundReplay)

  def flush(self, drive: Drive) -> None:
    name = self.selection.partition("/")[0]
    if name in VISUAL_ALERTS and not self.sounded:
      drive.visual[name] += 1
    self.selection = ""
    self.sounded = False

  def gap(self, drive: Drive) -> None:
    self.flush(drive)
    self.previous_t = None
    self.previous_sound = 0
    self.soundd.gap()

  def add(self, drive: Drive, t: float, state) -> None:
    drive.alert_samples += 1
    if self.previous_t is not None:
      drive.alert_seconds += t - self.previous_t
    self.previous_t = t
    raw = state.alertSound.raw
    selection = str(state.alertType) if enum_name(state.alertSize) != "none" or raw else ""
    if selection != self.selection:
      self.flush(drive)
      self.selection = selection
    self.sounded |= raw != 0
    name = selection.split("/episode/", 1)[0]
    starts = self.soundd.update(t, raw, selection)
    if raw and name and not EXCLUDED_ALERT.search(name):
      sound = {31: "promptSingleLow", 32: "promptSingleHigh"}.get(raw) or enum_name(state.alertSound)
      if raw != self.previous_sound:
        drive.audible[name, sound] += 1
      if starts:
        drive.emulated[name, sound] += 1
    self.previous_sound = raw


def planner_sample(row: Sample, plan, base_plan) -> None:
  if base_plan is not None:
    row.planner_accel = finite(base_plan.aTarget)
    row.lead_present = bool(base_plan.hasLead or enum_name(base_plan.longitudinalPlanSource) in ("lead0", "lead1"))
    row.should_stop = bool(base_plan.shouldStop or row.should_stop)
  if plan is None:
    return

  row.planner_accel = finite(plan.aTarget)
  if plan._has("combinedSpeed"):
    combined = plan.combinedSpeed
    row.combined_state = ("off" if not combined.enabled else
                          "model" if combined.modelControls else "cruise")
  published = plan._has("finalLimiter")
  final = plan.finalLimiter
  target = final.baseTarget if published and final.baseTarget > 0 else plan.vTarget
  row.target = finite(target) if target > 0 else None
  row.cap = CAPS.get(enum_name(final.baseSource if published else plan.longitudinalPlanSource))
  source = enum_name(base_plan.longitudinalPlanSource) if base_plan is not None else None
  winner = enum_name(final.winner) if published else None
  lead = winner in ("leadGuard", "leadBrake") or (source in ("lead0", "lead1") and winner in (None, "mpc"))
  if lead:
    row.lead_present = True
  if published:
    row.recovery = bool(final.recovering)
    row.recovery_source = "published"
  elif row.model_accel is not None and not plan.modelSpeedOff:
    # Older logs: look for positive planner lift over a nonbraking model, on a clear
    # road with a speed deficit. A lift is evidence only, not proof of recovery.
    row.recovery_source = "inferred"
    row.recovery = (row.target is not None and row.target - row.speed > MPH and not row.cap
                    and not lead and (base_plan is None or not base_plan.hasLead)
                    and row.model_accel >= -0.02 and plan.aTarget > max(0., row.model_accel) + 0.05)
  if published:
    if lead:
      row.limiter = "lead"
    elif winner == "cruise":
      row.limiter = row.cap or "cruise"
    elif winner != "none":
      row.limiter = winner
  elif lead:
    row.limiter = "lead"
  elif row.recovery:
    row.limiter = "recovery"
  elif row.cap:
    row.limiter = row.cap
  elif row.model_accel is not None and not plan.modelSpeedOff:
    row.limiter = "model"
  elif source == "cruise":
    row.limiter = "cruise"



def lane_alert_reasons(*sources) -> frozenset[str]:
  reasons = set()
  for events in sources:
    if events is not None:
      for event in events:
        reason = LANE_ALERTS.get(enum_name(event.name))
        if reason:
          reasons.add(reason)
  return frozenset(reasons)


def sample(t: float, car, latest: dict) -> Sample:
  def fresh(topic: str, age: float = 0.75):
    at, data = latest.get(topic, (float("-inf"), None))
    return data if t - at <= age else None

  v_ego = float(car.vEgo)
  v_cluster = finite(car.vEgoCluster)
  # Some ports/older logs leave the cluster field zero while moving.
  if v_cluster == 0 and v_ego >= 3:
    v_cluster = None
  row = Sample(t, v_ego, v_cluster, finite(car.aEgo), finite(car.steeringAngleDeg),
               gas=bool(car.gasPressed), brake=bool(car.brakePressed), steering=bool(car.steeringPressed),
               steering_torque=float(car.steeringTorque))
  if car.leftBlinker != car.rightBlinker:
    row.blinker = "left" if car.leftBlinker else "right"
  control = fresh("carControl")
  state = fresh("selfdriveState")
  if control is not None:
    row.longitudinal = bool(control.longActive)
    row.lateral = bool(control.latActive)
    row.engaged = bool(control.enabled or control.latActive or control.longActive)
    if state is not None:
      row.engaged |= bool(state.enabled)
  elif state is not None:
    row.engaged = bool(state.enabled)
  output = fresh("carOutput")
  if output is not None and output._has("actuatorsOutput"):
    row.torque_can = finite(output.actuatorsOutput.torqueOutputCan)
  car_sp = fresh("carStateSP")
  if car_sp is not None and car_sp.wheelTouchValid:
    row.touch = bool(car_sp.wheelTouched)

  topic = "modelV2"
  model = fresh(topic)
  if model is None:
    topic = "drivingModelData"
    model = fresh(topic)
  if model is not None:
    if model._has("action"):
      row.model_t = latest[topic][0]
      row.model_accel = finite(model.action.desiredAcceleration)
      row.curvature = finite(model.action.desiredCurvature)
      row.should_stop = bool(model.action.shouldStop)
    if model._has("meta"):
      row.lane_state = enum_name(model.meta.laneChangeState)
      if topic == "modelV2" and len(model.meta.desireState) > 4:
        row.lane_prob = finite(model.meta.desireState[3] + model.meta.desireState[4])

  planner_sample(row, fresh("longitudinalPlanSP"), fresh("longitudinalPlan"))
  upstream = fresh("onroadEvents", 1.25)
  custom = fresh("onroadEventsSP", 1.25)
  row.lane_reasons = lane_alert_reasons(upstream, custom.events if custom is not None else None)
  sp_state = fresh("selfdriveStateSP")
  if sp_state is not None and sp_state.laneChangePaused:
    row.lane_reasons |= {"paused"}
  if state is not None and (reason := LANE_ALERTS.get(str(state.alertType).partition("/")[0])):
    row.lane_reasons |= {reason}
  return row


def ordered_events(segments: Iterable[tuple[int, Iterable]]) -> Iterable:
  """Reorder a bounded tail across adjacent segments. Yield a marker for missing segments."""
  pending = []
  order = 0
  last_segment = None
  newest = 0
  for segment, events in segments:
    if last_segment is not None and segment != last_segment + 1:
      while pending:
        yield heappop(pending)[2]
      yield None
      newest = 0
    last_segment = segment
    for event in events:
      t = event.logMonoTime
      if not t:
        continue
      newest = max(newest, t)
      heappush(pending, (t, order, event))
      order += 1
      while pending and pending[0][0] < newest - SEGMENT_OVERLAP_NS:
        yield heappop(pending)[2]
  while pending:
    yield heappop(pending)[2]


def read_drive(segments: Iterable[tuple[int, Iterable]]) -> Drive:
  """Read route events into contiguous runs; clear held signals across gaps."""
  drive = Drive()
  latest: dict = {}
  alerts = Alerts()
  last_t = None
  rows: list[Sample] = []
  for event in ordered_events(segments):
    if event is None:
      latest.clear()
      alerts.gap(drive)
      rows = []
      last_t = None
      continue
    t = event.logMonoTime / 1e9
    if drive.start is None:
      drive.start = t
    drive.end = t
    name = event.which()
    if name == "initData" and drive.recorded_commit is None:
      drive.recorded_commit = str(event.initData.gitCommit) or None
      drive.soundd_rule = alerts.soundd.rule = sound_rule(drive.recorded_commit)
    if name not in TOPICS:
      continue
    if last_t is not None and (t < last_t or t - last_t > MAX_GAP):
      latest.clear()
      alerts.gap(drive)
      rows = []
    last_t = t
    if not event.valid:
      latest.pop(name, None)
      continue
    drive.frames[name] += 1
    data = getattr(event, name)
    if name == "clocks":
      if drive.wall_offset is None and data.wallTimeNanos:
        drive.wall_offset = data.wallTimeNanos / 1e9 - t
    elif name == "carState":
      if isfinite(data.vEgo):
        if not rows or t - rows[-1].t > MAX_GAP:
          rows = []
          drive.chunks.append(rows)
        rows.append(sample(t, data, latest))
    else:
      latest[name] = (t, data)
      if name == "selfdriveState":
        if alerts.previous_t is not None and t - alerts.previous_t > MAX_GAP:
          alerts.gap(drive)
        alerts.add(drive, t, data)
  alerts.flush(drive)
  return drive
