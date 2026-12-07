"""Replay local qlogs and report map-verified-only stop and crossing coverage."""

from __future__ import annotations

import argparse
import csv
import math
import os
import warnings
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import asdict, dataclass, fields, replace
from itertools import pairwise
from pathlib import Path
from typing import Literal

from .lookup import STOP_KINDS, Control, ControlMap, LookupStatus, local_xy, lookup_across

MIN_CONFIDENCE = 0.55
CAR_GAP_S = 0.6
GPS_GAP_S = 3.5
AT_SPEED_MPS = 5.0
QUEUE_KINDS = frozenset({"signal", "signalized_crossing", "ramp_meter"})
QUEUE_DISTANCE_M = 110
TRIP_BOUNDARY_M = 65
TRIP_BOUNDARIES = frozenset({"trip_start", "trip_end"})
UNEXPLAINED = frozenset({"map_miss", "unmapped"})
REVIEWED_ROLLING_STOP = "reviewed_private_lot_rolling_stop"


@dataclass(frozen=True, slots=True)
class CarSample:
  time: float
  segment: int
  second: float
  speed: float
  standstill: bool
  odometer: float
  continuity: int = 0


@dataclass(frozen=True, slots=True)
class Fix:
  time: float
  lat: float
  lon: float
  heading: float
  heading_accuracy: float
  accuracy: float
  speed: float


@dataclass(frozen=True, slots=True)
class Approach:
  fix: Fix
  car: CarSample
  control: Control
  status: LookupStatus = LookupStatus.CONTROL_AHEAD


@dataclass(frozen=True, slots=True)
class StopRow:
  route: str
  segment: int
  second: float
  event: Literal["standstill", "near_stop"]
  speed_mps: float
  lat: float | None
  lon: float | None
  classification: str
  reason: str
  node_id: int | None = None
  distance_m: float | None = None
  confidence: float | None = None
  control_kind: str | None = None
  observations: int = 1


@dataclass(frozen=True, slots=True)
class PassRow:
  route: str
  segment: int
  second: float
  kind: str
  node_id: int
  lat: float
  lon: float
  speed_mps: float
  at_speed: bool
  confidence: float
  review: str = ""


@dataclass(frozen=True, slots=True)
class CrossingReview:
  route: str
  segment: int
  second: float
  node_id: int
  outcome: str


def _load(segments: dict[int, Path]) -> tuple[list[CarSample], list[Fix], bool, list[int]]:
  # The direct file reader never resolves route IDs or uses an API source.
  from openpilot.tools.lib.logreader import _LogFileReader

  cars = []
  fixes = []
  odometer = 0.0
  continuity = 0
  ended = False
  damaged = []
  for segment, path in sorted(segments.items()):
    with warnings.catch_warnings(record=True) as notes:
      warnings.simplefilter("always", RuntimeWarning)
      events = list(_LogFileReader(str(path), only_union_types=True, sort_by_time=True))
    for note in notes:
      if str(note.message) == "Corrupted events detected":
        damaged.append(segment)
      else:
        warnings.warn_explicit(note.message, note.category, note.filename, note.lineno)
    if not events:
      raise ValueError(f"No readable qlog events in {path}")
    sentinels = [(evt.logMonoTime, str(evt.sentinel.type)) for evt in events if evt.which() == "sentinel"]
    ended |= any(kind == "endOfRoute" for _, kind in sentinels)
    start = next((time for time, kind in sentinels if kind in ("startOfRoute", "startOfSegment")), events[0].logMonoTime)
    gps: dict[str, list[Fix]] = defaultdict(list)
    for evt in events:
      kind = evt.which()
      time = evt.logMonoTime / 1e9
      if kind == "carState" and evt.valid and math.isfinite(evt.carState.vEgo):
        speed = max(0.0, evt.carState.vEgo)
        if cars:
          dt = time - cars[-1].time
          if dt <= 0:
            continue
          if dt <= CAR_GAP_S:
            odometer += dt * (speed + cars[-1].speed) / 2
          else:
            continuity += 1
        cars.append(CarSample(time, segment, (evt.logMonoTime - start) / 1e9, speed, evt.carState.standstill, odometer, continuity))
      elif kind in ("gpsLocationExternal", "gpsLocation") and evt.valid:
        pos = getattr(evt, kind)
        if pos.hasFix and 0 < pos.horizontalAccuracy <= 20 and -90 < pos.latitude < 90 and -180 <= pos.longitude <= 180:
          gps[kind].append(Fix(time, pos.latitude, pos.longitude, pos.bearingDeg, pos.bearingAccuracyDeg, pos.horizontalAccuracy, pos.speed))
    fixes.extend(gps["gpsLocationExternal"] or gps["gpsLocation"])
  return cars, sorted(fixes, key=lambda fix: fix.time), ended, damaged


def _nearest(times: list[float], time: float) -> int | None:
  index = bisect_left(times, time)
  choices = range(max(0, index - 1), min(len(times), index + 1))
  return min(choices, key=lambda i: abs(times[i] - time), default=None)


def _position(fixes: list[Fix], times: list[float], time: float) -> tuple[float | None, float | None]:
  index = bisect_left(times, time)
  if 0 < index < len(fixes):
    a, b = fixes[index - 1], fixes[index]
    if 0 < b.time - a.time <= GPS_GAP_S:
      fraction = (time - a.time) / (b.time - a.time)
      return a.lat + fraction * (b.lat - a.lat), a.lon + fraction * (b.lon - a.lon)
  nearest = _nearest(times, time)
  if nearest is not None and abs(times[nearest] - time) <= 2.5:
    return fixes[nearest].lat, fixes[nearest].lon
  return None, None


def _is_still(sample: CarSample) -> bool:
  return sample.speed <= 0.25 or (sample.standstill and sample.speed <= 0.55)


def _slow_events(cars: list[CarSample]) -> Iterable[tuple[CarSample, Literal["standstill", "near_stop"]]]:
  still_odometer = cars[0].odometer if cars else 0.0
  armed = False
  moved_since_still = False
  slow_start = None
  minimum = None
  hit_still = False
  prior_time = -math.inf
  for car in cars:
    if car.time - prior_time > CAR_GAP_S:
      if slow_start is not None and minimum is not None and not hit_still and minimum.speed <= 1.5 and prior_time - slow_start >= 0.4:
        yield minimum, "near_stop"
      still_odometer = car.odometer
      armed = hit_still = moved_since_still = False
      slow_start = minimum = None

    if car.speed > 0.55:
      moved_since_still = True
    if _is_still(car) and moved_since_still and car.odometer - still_odometer >= 1.2:
      yield car, "standstill"
      still_odometer = car.odometer
      moved_since_still = False

    if car.speed >= 3.0 and slow_start is None:
      armed = True
    if armed and car.speed <= 2.0 and slow_start is None:
      slow_start = car.time
      minimum = car
      hit_still = False
    if slow_start is not None and minimum is not None:
      hit_still |= _is_still(car)
      if car.speed < minimum.speed:
        minimum = car
      if car.speed >= 2.5:
        if not hit_still and minimum.speed <= 1.5 and car.time - slow_start >= 0.4:
          yield minimum, "near_stop"
        slow_start = minimum = None
        armed = car.speed >= 3.0
    prior_time = car.time

  if slow_start is not None and minimum is not None and not hit_still and minimum.speed <= 1.5 and prior_time - slow_start >= 0.4:
    yield minimum, "near_stop"


def _heading(fix: Fix, prior: Fix | None, speed: float) -> float | None:
  if speed >= 1.7 and fix.speed >= 1.5 and 0 < fix.heading_accuracy <= 25 and math.isfinite(fix.heading):
    return fix.heading
  if prior is not None and 0 < fix.time - prior.time <= GPS_GAP_S:
    dx, dy = local_xy(fix.lon, fix.lat, prior.lon, prior.lat)
    if math.hypot(dx, dy) >= max(6.0, fix.accuracy + prior.accuracy) and speed >= 1.5:
      return math.degrees(math.atan2(dx, dy)) % 360
  return None


def _approaches(maps: list[ControlMap], cars: list[CarSample], times: list[float], fixes: list[Fix]) -> list[Approach]:
  result = []
  prior = None
  recent_heading: tuple[float, float] | None = None
  for fix in fixes:
    index = _nearest(times, fix.time)
    if index is None or abs(times[index] - fix.time) > 0.4:
      prior = fix
      recent_heading = None
      continue
    car = cars[index]
    heading = _heading(fix, prior, car.speed)
    prior = fix
    if heading is not None:
      recent_heading = fix.time, heading
    elif recent_heading is not None and fix.time - recent_heading[0] <= 6.0:
      heading = recent_heading[1]
    if heading is None:
      continue
    lookup = lookup_across(maps, fix.lat, fix.lon, heading, car.speed, lookahead_m=QUEUE_DISTANCE_M + 25)
    for control in (lookup.control, lookup.next_control, lookup.passed_control, lookup.excluded):
      if control is not None:
        # The ahead walk's termination does not invalidate a known passed approach.
        status = lookup.status
        if control is lookup.passed_control and status is not LookupStatus.AMBIGUOUS_MATCH:
          status = LookupStatus.CONTROL_AHEAD
        result.append(Approach(fix, car, control, status))
  return result


def _classify(
  route: str,
  car: CarSample,
  event: Literal["standstill", "near_stop"],
  position: tuple[float | None, float | None],
  approaches: list[Approach],
  times: list[float],
) -> StopRow:
  lat, lon = position
  args = (route, car.segment, round(car.second, 2), event, round(car.speed, 2), lat, lon)
  if lat is None:
    return StopRow(*args, "unmapped", "no_usable_gps")
  first = bisect_left(times, car.time - 8)
  last = bisect_left(times, car.time + 1.2)
  matched: dict[int, tuple[float, float, Control, str]] = {}
  missed: list[tuple[float, Control, str]] = []
  for approach in approaches[first:last]:
    control = approach.control
    if approach.fix.accuracy > 12 or approach.car.continuity != car.continuity:
      continue
    travel = car.odometer - approach.car.odometer
    if travel < -5 or travel > 95:
      continue
    remaining = control.distance_m - travel
    signal_like = control.kind in QUEUE_KINDS
    close_limit = 35 if signal_like else 20
    if not -12 <= remaining <= (QUEUE_DISTANCE_M if signal_like else close_limit):
      continue
    if approach.status is not LookupStatus.CONTROL_AHEAD or control.applies is not True or control.confidence < MIN_CONFIDENCE:
      if remaining <= close_limit or control.applies is not False:
        if control.applies is False:
          reason = "opposing_control_skipped"
        elif approach.status is LookupStatus.AMBIGUOUS_MATCH:
          reason = "ambiguous_road_match"
        else:
          reason = "uncertain_direction_or_match"
        missed.append((remaining, control, reason))
      continue
    queued = remaining > close_limit
    classification = "queued" if queued else control.kind
    score = abs(remaining - (8 if signal_like else 2)) + 12 * (1 - control.confidence)
    if control.node_id not in matched or score < matched[control.node_id][0]:
      matched[control.node_id] = score, remaining, control, classification
  if not matched:
    if missed:
      remaining, control, reason = min(missed, key=lambda item: (item[2] == "opposing_control_skipped", abs(item[0])))
      return StopRow(*args, "map_miss", reason, control.node_id, round(remaining, 2), round(control.confidence, 3), control.kind)
    return StopRow(*args, "unmapped", "no_mapped_approach")
  ranked = sorted(matched.values(), key=lambda match: (match[3] == "queued", match[0]))
  score, remaining, best, classification = ranked[0]
  if any(other.kind != best.kind and other_score < score + 6 for other_score, _, other, _ in ranked[1:]):
    return StopRow(*args, "map_miss", "conflicting_mapped_controls", best.node_id, round(remaining, 2), round(best.confidence, 3), best.kind)
  if classification == "queued":
    nearer = [item for item in missed if item[1].applies is not False and -8 <= item[0] <= 35]
    if nearer:
      remaining, control, reason = min(nearer, key=lambda item: abs(item[0]))
      return StopRow(*args, "map_miss", reason, control.node_id, round(remaining, 2), round(control.confidence, 3), control.kind)
  reason = "mapped_control_ahead" if classification == "queued" else "mapped_approach"
  return StopRow(*args, classification, reason, best.node_id, round(remaining, 2), round(best.confidence, 3), best.kind)


def _trip_boundary(row: StopRow, car: CarSample, first: CarSample, last: CarSample, *, started: bool, ended: bool) -> StopRow:
  if row.classification not in UNEXPLAINED:
    return row
  if started and car.segment == first.segment and car.continuity == first.continuity and car.odometer - first.odometer <= TRIP_BOUNDARY_M:
    return replace(row, classification="trip_start", reason="near_recorded_trip_start")
  if ended and car.segment == last.segment and car.continuity == last.continuity and last.odometer - car.odometer <= TRIP_BOUNDARY_M:
    return replace(row, classification="trip_end", reason="near_recorded_trip_end")
  return row


def _merge_creep(events: list[tuple[CarSample, StopRow]], cars: list[CarSample], times: list[float]) -> list[StopRow]:
  episodes: list[StopRow] = []
  first = previous = None
  evidence_order = {"queued": 1, "map_miss": 2, "unmapped": 3}
  for car, row in events:
    if first is not None and previous is not None and episodes:
      prior = episodes[-1]
      same_boundary = row.classification == prior.classification or not ({row.classification, prior.classification} & TRIP_BOUNDARIES)
      same_control = row.node_id is None or prior.node_id is None or row.node_id == prior.node_id
      # Distinct mapped controls or a return to normal driving start separate episodes.
      close = car.time - first.time <= 45 and car.odometer - first.odometer <= 22 and car.continuity == first.continuity
      lo, hi = bisect_left(times, previous.time), bisect_left(times, car.time)
      if close and same_boundary and same_control and all(sample.speed <= 4.5 for sample in cars[lo:hi]):
        strongest = min((prior, row), key=lambda event: (evidence_order.get(event.classification, 0), event.event != "standstill"))
        if prior.event == "standstill" or row.event == "standstill":
          strongest = replace(strongest, event="standstill")
        episodes[-1] = replace(strongest, observations=prior.observations + 1)
        previous = car
        continue
    episodes.append(row)
    first = previous = car
  return episodes


def _crossing_fraction(control: Control, a: Fix, b: Fix) -> float | None:
  ax, ay = local_xy(a.lon, a.lat, control.lon, control.lat)
  bx, by = local_xy(b.lon, b.lat, control.lon, control.lat)
  heading = math.radians(control.arrival_bearing_deg)
  sin, cos = math.sin(heading), math.cos(heading)
  before, after = ax * sin + ay * cos, bx * sin + by * cos
  if not before <= 0 < after or after - before < 1.5:
    return None
  fraction = -before / (after - before)
  across = (ax + fraction * (bx - ax)) * cos - (ay + fraction * (by - ay)) * sin
  return fraction if abs(across) <= 10 and after - before >= 0.5 * math.hypot(bx - ax, by - ay) else None


def _passes(route: str, cars: list[CarSample], times: list[float], fixes: list[Fix], approaches: list[Approach]) -> list[PassRow]:
  fix_times = [fix.time for fix in fixes]
  distances = [car.odometer for car in cars]
  events: dict[tuple[int, float], tuple[float, PassRow]] = {}
  for approach in approaches:
    control = approach.control
    if (
      approach.status is not LookupStatus.CONTROL_AHEAD
      or control.applies is not True
      or control.confidence < MIN_CONFIDENCE
      or not 1 <= control.distance_m <= 95
      or approach.fix.accuracy > 12
    ):
      continue
    index = bisect_left(fix_times, approach.fix.time)
    end = bisect_left(fix_times, approach.fix.time + 12)
    for a, b in pairwise(fixes[index:end]):
      if not 0 < b.time - a.time <= GPS_GAP_S:
        break
      if max(a.accuracy, b.accuracy) > 12:
        continue
      fraction = _crossing_fraction(control, a, b)
      if fraction is None:
        continue
      crossed = a.time + fraction * (b.time - a.time)
      nearest = _nearest(times, crossed)
      if nearest is None or abs(times[nearest] - crossed) > 0.4:
        continue
      car = cars[nearest]
      if car.continuity != approach.car.continuity or abs(car.odometer - approach.car.odometer - control.distance_m) > 14:
        continue
      first = max(bisect_left(distances, car.odometer - 22), bisect_left(times, crossed - 25))
      last = bisect_left(times, crossed + 1.0)
      prior = cars[first:last]
      at_speed = car.speed >= AT_SPEED_MPS and all(sample.speed >= 3 and sample.continuity == car.continuity for sample in prior)
      key = control.node_id, a.time
      if key not in events or events[key][1].confidence < control.confidence:
        events[key] = (
          crossed,
          PassRow(
            route, car.segment, round(car.second, 2), control.kind, control.node_id, control.lat, control.lon, round(car.speed, 2), at_speed, control.confidence
          ),
        )
      break

  result = []
  last_seen: dict[int, float] = {}
  for time, event in sorted(events.values(), key=lambda row: row[0]):
    if time - last_seen.get(event.node_id, -math.inf) <= 7:
      continue
    last_seen[event.node_id] = time
    result.append(event)
  return result


def _archive_paths(root: Path) -> dict[str, dict[int, Path]]:
  routes: dict[str, dict[int, Path]] = defaultdict(dict)
  for directory in sorted(root.iterdir()):
    route, _, segment = directory.name.rpartition("--")
    if not directory.is_dir() or not route or not segment.isdecimal():
      continue
    paths = routes[route]
    for name in ("qlog.zst", "qlog.bz2", "qlog"):
      path = directory / name
      if path.is_file():
        paths[int(segment)] = path
        break
  return dict(routes)


def _write_csv(path: Path, row_type: type[StopRow] | type[PassRow], rows: Iterable[StopRow | PassRow]) -> None:
  with path.open("w", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=[field.name for field in fields(row_type)])
    writer.writeheader()
    writer.writerows(asdict(row) for row in rows)


def _ranges(values: list[int]) -> str:
  ranges = []
  for number in values:
    if ranges and ranges[-1][1] == number - 1:
      ranges[-1][1] = number
    else:
      ranges.append([number, number])
  return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in ranges)


def _read_reviews(path: Path | None) -> list[CrossingReview]:
  if path is None:
    return []
  with path.open(newline="") as stream:
    return [CrossingReview(row["route"], int(row["segment"]), float(row["second"]), int(row["node_id"]), row["outcome"]) for row in csv.DictReader(stream)]


def _annotate_crossings(passes: list[PassRow], reviews: list[CrossingReview]) -> tuple[list[PassRow], set[CrossingReview]]:
  matched = set()
  annotated = []
  for crossing in passes:
    key = crossing.route, crossing.segment, crossing.node_id
    candidates = [review for review in reviews if key == (review.route, review.segment, review.node_id) and abs(review.second - crossing.second) <= 3]
    if candidates:
      review = min(candidates, key=lambda review: abs(review.second - crossing.second))
      matched.add(review)
      crossing = replace(crossing, review=review.outcome)
    annotated.append(crossing)
  return annotated, matched


def report(qlogs: Path, databases: list[Path], destination: Path, review_path: Path | None = None) -> None:
  routes = _archive_paths(qlogs)
  if not routes or not any(routes.values()):
    raise ValueError(f"No local qlogs found under {qlogs}")
  reviews = _read_reviews(review_path)
  matched_reviews = set()
  stops: list[StopRow] = []
  observations: list[StopRow] = []
  passes: list[PassRow] = []
  rows = [
    "| Route | Qlogs | Standstill | Near stop | Signal | Stop-like | Other control | Queued | Map miss | Unmapped | Trip start | Trip end | Creep merged |",
    "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
  ]
  crossing_rows = [
    "| Route | Signal at speed / observed | Stop-sign at speed / observed | Reviewed rolling stops | Unreviewed possible phantoms |",
    "|---|---:|---:|---:|---:|",
  ]
  gaps = []

  def summary(route: str, num_logs: int, stop_rows: list[StopRow]) -> str:
    kinds = Counter(stop.classification for stop in stop_rows)
    events = Counter(stop.event for stop in stop_rows if stop.classification not in TRIP_BOUNDARIES)
    other = sum(kinds[kind] for kind in ("signalized_crossing", "ramp_meter", "level_crossing", "emergency", "other_signal"))
    stop_like = sum(kinds[kind] for kind in STOP_KINDS)
    merged = sum(stop.observations - 1 for stop in stop_rows)
    return (
      f"| {route} | {num_logs} | {events['standstill']} | {events['near_stop']} | {kinds['signal']} | {stop_like} | {other} | "
      + f"{kinds['queued']} | {kinds['map_miss']} | {kinds['unmapped']} | {kinds['trip_start']} | {kinds['trip_end']} | {merged} |"
    )

  def crossing_summary(route: str, pass_rows: list[PassRow]) -> str:
    signals = [crossing for crossing in pass_rows if crossing.kind == "signal"]
    signs = [crossing for crossing in pass_rows if crossing.kind in ("stop", "all_way_stop")]
    reviewed = sum(crossing.at_speed and crossing.review == REVIEWED_ROLLING_STOP for crossing in signs)
    unreviewed = sum(crossing.at_speed and not crossing.review for crossing in signs)
    return (
      f"| {route} | {sum(crossing.at_speed for crossing in signals)} / {len(signals)} | "
      + f"{sum(crossing.at_speed for crossing in signs)} / {len(signs)} | {reviewed} | {unreviewed} |"
    )

  with ExitStack() as stack:
    maps = [stack.enter_context(ControlMap(path)) for path in databases]
    for route, paths in routes.items():
      cars, fixes, ended, damaged = _load(paths)
      times = [car.time for car in cars]
      fix_times = [fix.time for fix in fixes]
      approaches = _approaches(maps, cars, times, fixes)
      approach_times = [approach.fix.time for approach in approaches]
      raw = []
      for car, event in sorted(_slow_events(cars), key=lambda item: item[0].time):
        row = _classify(route, car, event, _position(fixes, fix_times, car.time), approaches, approach_times)
        row = _trip_boundary(row, car, cars[0], cars[-1], started=0 in paths, ended=ended)
        raw.append((car, row))
      stop_rows = _merge_creep(raw, cars, times)
      pass_rows, matched = _annotate_crossings(_passes(route, cars, times, fixes, approaches), reviews)
      matched_reviews.update(matched)
      observations.extend(row for _, row in raw)
      stops.extend(stop_rows)
      passes.extend(pass_rows)
      rows.append(summary(route, len(paths), stop_rows))
      crossing_rows.append(crossing_summary(route, pass_rows))
      missing = sorted(set(range(max(paths, default=-1) + 1)) - paths.keys())
      if missing or damaged or not ended or not cars or not fixes:
        notes = []
        if missing:
          notes.append(f"missing qlogs for segments {_ranges(missing)}")
        if damaged:
          notes.append(f"corrupt qlog events ({_ranges(damaged)}), used readable events")
        if not ended:
          notes.append("no route-end marker")
        if not cars or not fixes:
          notes.append("no usable carState or GPS samples")
        gaps.append(f"- {route} — {', '.join(notes)}")
      print(f"{route}  {len(paths)} qlogs, {len(raw)} stop observations, {len(stop_rows)} episodes, {len(pass_rows)} detected crossings", flush=True)

  rows.append(summary("**Total**", sum(map(len, routes.values())), stops))
  crossing_rows.append(crossing_summary("**Total**", passes))
  destination.mkdir(parents=True, exist_ok=True)
  _write_csv(destination / "stop-events.csv", StopRow, observations)
  _write_csv(destination / "stops.csv", StopRow, stops)
  _write_csv(destination / "unmapped-stops.csv", StopRow, (stop for stop in stops if stop.classification in UNEXPLAINED))
  _write_csv(destination / "crossings.csv", PassRow, passes)

  headline = [stop for stop in stops if stop.classification not in TRIP_BOUNDARIES]
  mapped = sum(stop.classification not in UNEXPLAINED | {"queued"} for stop in headline)
  queued = sum(stop.classification == "queued" for stop in headline)
  report_text = [
    "# OSM stop coverage",
    "",
    "**Map-verified only.** Associations use logged speed, GPS and OSM topology. Signal phase and stop cause remain unverified.",
    "",
    f"{len(observations)} slow or stopped observations formed {len(stops)} episodes. "
    + f"The headline includes {len(headline)} episodes, of which {mapped} matched a nearby control and {queued} were possible queues.",
    "",
    *rows,
    "",
    "The headline counts integrated creep once. Stops up to 45 s and 22 m from the first observation can merge when speed stays below 4.5 m/s.",
    "The trip-start and trip-end columns count unresolved stops within 65 m on the first or last segment of a known trip boundary.",
    "A standstill is ≤0.25 m/s or a standstill flag at ≤0.55 m/s, after at least 1.2 m of movement.",
    "Near stops decelerate from at least 3 m/s, spend at least 0.4 s in the low-speed episode, and reach ≤1.5 m/s without standing still.",
    f"Queued means a confident signal-like control on the matched road was 35–{QUEUE_DISTANCE_M} m ahead.",
    "Map misses have mapped candidate evidence with unresolved direction, a skipped opposing control, or a conflicting road match.",
    "The unmapped column covers episodes without a usable mapped candidate.",
    "",
    "## Crossing observations",
    "",
    *crossing_rows,
    "",
    "A crossing at speed reaches the control at ≥5 m/s with no sample below 3 m/s in the preceding 22 m (up to 25 s) or the following second.",
    "Signal crossings at speed are observations of ordinary driving and may be green-light crossings.",
    "The replay requires a GPS pair and plausible odometry. It deduplicates repeated detection of the same node within seven seconds.",
    "Different mapped nodes are counted separately, including a linked crosswalk stop line and its junction signal.",
    "These are observations, not distinct intersections.",
    "Unreviewed at-speed stop-sign crossings are possible phantoms or driver rolling stops.",
  ]
  if reviews:
    report_text.append(f"Independent review supplied {len(reviews)} annotations, of which {len(matched_reviews)} matched replayed crossings.")
    private_lot_routes = sorted({review.route for review in reviews if review.outcome == REVIEWED_ROLLING_STOP})
    if private_lot_routes:
      report_text.append(
        "Independent review confirmed driver rolling stops at private-lot signs in the applicable direction on " + ", ".join(private_lot_routes) + "."
      )
  report_text.extend(
    [
      "",
      "## Archive gaps",
      "",
      *(gaps or ["- All listed routes have qlogs from segment 0 through a route-end marker."]),
      "",
      "`stop-events.csv` retains every observation. `stops.csv` lists merged episodes and `unmapped-stops.csv` lists open map misses and unmapped stops.",
      "The CSVs include route, segment-relative seconds and position when GPS was usable. `crossings.csv` includes speeds and independent reviews.",
      "",
      "Inputs: " + ", ".join(path.name for path in databases) + ".",
    ]
  )
  (destination / "coverage.md").write_text("\n".join(report_text) + "\n")


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("qlogs", type=Path)
  parser.add_argument("destination", type=Path)
  parser.add_argument("databases", nargs="+", type=Path)
  parser.add_argument("--crossing-review", type=Path, help="Optional local CSV of independently reviewed crossings")
  args = parser.parse_args()
  os.umask(0o077)
  report(args.qlogs, args.databases, args.destination, args.crossing_review)


if __name__ == "__main__":
  main()
