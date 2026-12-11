"""Read-only lookup of mapped controls along the current road."""

from __future__ import annotations

import math
import sqlite3
import struct
import zlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Literal, NamedTuple, get_args

from .junctions import JunctionIndex, JunctionResult

SCHEMA_VERSION = 6
E7 = 10_000_000
CELL = 10_000
COVERAGE_BLOCK = 10  # cells per side of one coverage row: a 100-bit map of which cells hold any road of the extract
EDGE_RECORD = struct.Struct("<QQQQiiiiBII")
METRES_PER_DEGREE = 111_195
MAX_LOOKAHEAD_M = 1000.0  # callers choose the horizon (a speed-based stopping distance in combined speed control)
SNAP_RADIUS_M = 25.0
AMBIGUITY_MARGIN = 4.0
AMBIGUITY_DISTANCE_M = 12.0
RETAIN_BEHIND_M = 15.0
UNCERTAIN_CONFIDENCE = 0.35

ControlKind = Literal["signal", "stop", "all_way_stop", "flashing", "ramp_meter", "level_crossing", "emergency", "signalized_crossing", "other_signal"]
VEHICLE_KINDS = frozenset(get_args(ControlKind))
STOP_KINDS = frozenset({"stop", "all_way_stop", "flashing"})


@dataclass(frozen=True, slots=True)
class Control:
  node_id: int
  kind: ControlKind
  lat: float
  lon: float
  distance_m: float
  applies: bool | None
  confidence: float
  approach_way_id: int
  arrival_bearing_deg: float
  duplicate_of: int | None = None
  tag_bearing: float | None = None

  @property
  def position(self) -> Literal["ahead", "at_control", "passed"]:
    if abs(self.distance_m) <= 0.5:
      return "at_control"
    return "passed" if self.distance_m < 0 else "ahead"


class LookupStatus(Enum):
  CONTROL_AHEAD = "control_ahead"
  CLEAR_MAPPED_ROAD = "clear_mapped_road"
  NO_ROAD_MATCH = "no_road_match"
  AMBIGUOUS_MATCH = "ambiguous_match"
  AMBIGUOUS_FORK = "ambiguous_fork"
  NO_COVERAGE = "no_coverage"
  INCOMPLETE_ROAD = "incomplete_road"


@dataclass(frozen=True, slots=True)
class LookupResult:
  status: LookupStatus
  control: Control | None = None
  excluded: Control | None = None
  next_control: Control | None = None
  passed_control: Control | None = None
  # NO_COVERAGE only: how far along the road the walk got before it reached a cell the compiler dropped although the
  # extract has roads there (so no vehicle control lies within the compiler's padding of it); None when the walk left
  # the extract itself, or the position's own cell is outside it
  walked_m: float | None = None
  highway: str = ""  # current road, only when its projection is unambiguous


class Edge(NamedTuple):
  id: int
  way: int
  a: int
  b: int
  ax: int
  ay: int
  bx: int
  by: int
  directions: int
  name: int
  ref: int

  def endpoint(self, forward: bool) -> tuple[int, int, int]:
    return (self.b, self.bx, self.by) if forward else (self.a, self.ax, self.ay)

  def vector(self, forward: bool, lon_scale: float, lat_scale: float) -> tuple[float, float]:
    sign = 1 if forward else -1
    return sign * (self.bx - self.ax) * lon_scale, sign * (self.by - self.ay) * lat_scale


class Tile(NamedTuple):
  edges: list[Edge]
  adjacent: dict[int, list[Edge]]
  covered: bool


class Match(NamedTuple):
  edge: Edge
  forward: bool
  remaining_m: float
  length_m: float
  score: float
  offset_m: float
  angle_deg: float


def _turn(a: float, b: float) -> float:
  return abs((a - b + 180) % 360 - 180)


def _same_road(a: Edge, b: Edge) -> bool:
  return a.way == b.way or bool((a.ref and a.ref == b.ref) or (a.name and a.name == b.name))


def local_xy(lon: float, lat: float, origin_lon: float, origin_lat: float) -> tuple[float, float]:
  """Return metres east and north of a nearby WGS84 position."""
  return ((lon - origin_lon) * METRES_PER_DEGREE * math.cos(math.radians(origin_lat)), (lat - origin_lat) * METRES_PER_DEGREE)


def _bearing(x: float, y: float) -> float:
  return math.degrees(math.atan2(x, y)) % 360


class ControlMap:
  """One connection per thread. Reuse the connection across queries."""

  def __init__(self, path: str | Path):
    self._db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
      (version,) = self._db.execute("PRAGMA user_version").fetchone()
      if version != SCHEMA_VERSION:
        raise ValueError(f"Unsupported OSM control database version {version}; expected {SCHEMA_VERSION}. Rebuild from the OSM extract.")
      self._db.execute("PRAGMA cache_size = -2048")
      self._bounds: tuple[int, int, int, int] | None = self._db.execute("SELECT min_lon, max_lon, min_lat, max_lat FROM bounds").fetchone()
      self._tile = lru_cache(maxsize=64)(self._read_tile)
      self._control = lru_cache(maxsize=4096)(self._read_control)
      self._coverage = lru_cache(maxsize=256)(self._read_coverage)
    except (sqlite3.Error, ValueError):
      self._db.close()
      raise

  def __enter__(self) -> ControlMap:
    return self

  def __exit__(self, *_exc: object) -> None:
    self.close()

  @property
  def bounds_deg(self) -> tuple[float, float, float, float] | None:
    """(min_lon, max_lon, min_lat, max_lat) of the extract's road edges, in degrees; None for an empty extract."""
    if self._bounds is None:
      return None
    xmin, xmax, ymin, ymax = self._bounds
    return xmin / E7, xmax / E7, ymin / E7, ymax / E7

  def close(self) -> None:
    self._tile.cache_clear()
    self._control.cache_clear()
    self._coverage.cache_clear()
    self._db.close()

  def next_junctions(self, way_id: int, along_m: float, forward: bool, distance_m: float) -> JunctionResult:
    """Optional junction evidence, independent of lookup() and its existing callers.

    along_m is measured from the first OSM node, in OSM node order. The caller
    must establish a unique current way and position; no route continuation is
    inferred. Legacy schema-6 maps return incomplete/unknown, never clear.
    """
    if not hasattr(self, "_junctions"):
      self._junctions = JunctionIndex(self._db)
    return self._junctions.ahead(way_id, along_m, forward, distance_m)

  def _read_coverage(self, bx: int, by: int) -> int:
    row = self._db.execute("SELECT bits FROM coverage WHERE x = ? AND y = ?", (bx, by)).fetchone()
    return int.from_bytes(row[0], "little") if row is not None else 0

  def in_extract(self, x: int, y: int) -> bool:
    """The extract has a road in cell (x, y), whether or not the compiler kept the tile."""
    bx, ox = divmod(x, COVERAGE_BLOCK)
    by, oy = divmod(y, COVERAGE_BLOCK)
    return bool(self._coverage(bx, by) >> (oy * COVERAGE_BLOCK + ox) & 1)

  def _read_tile(self, x: int, y: int) -> Tile:
    row = self._db.execute("SELECT data FROM tile WHERE x = ? AND y = ?", (x, y)).fetchone()
    if row is None or not row[0]:
      return Tile([], {}, row is not None)
    edges = [Edge(*record) for record in EDGE_RECORD.iter_unpack(zlib.decompress(row[0]))]
    adjacent: dict[int, list[Edge]] = defaultdict(list)
    for edge in edges:
      adjacent[edge.a].append(edge)
      adjacent[edge.b].append(edge)
    return Tile(edges, adjacent, True)

  def _nearby(self, lon: float, lat: float, lon_scale: float, lat_scale: float) -> Iterable[Edge]:
    x, y = lon * E7, lat * E7
    dx, dy = SNAP_RADIUS_M / lon_scale, SNAP_RADIUS_M / lat_scale
    if self._bounds is None:
      return
    xmin, xmax, ymin, ymax = self._bounds
    if x + dx < xmin or x - dx > xmax or y + dy < ymin or y - dy > ymax:
      return
    xmin, xmax, ymin, ymax = x - dx, x + dx, y - dy, y + dy
    seen = set()
    for tx in range(math.floor(xmin / CELL), math.floor(xmax / CELL) + 1):
      for ty in range(math.floor(ymin / CELL), math.floor(ymax / CELL) + 1):
        for edge in self._tile(tx, ty).edges:
          if edge.id in seen or min(edge.ax, edge.bx) > xmax or max(edge.ax, edge.bx) < xmin:
            continue
          if min(edge.ay, edge.by) <= ymax and max(edge.ay, edge.by) >= ymin:
            seen.add(edge.id)
            yield edge

  def _read_control(self, node: int) -> tuple[ControlKind, int, int, str, int | None, int | None, float | None] | None:
    row = self._db.execute("SELECT kind, lat, lon, direction, direction_way, duplicate_of, tag_bearing FROM control WHERE id = ?", (node,)).fetchone()
    return row if row is not None and row[0] in VEHICLE_KINDS else None

  def _at_node(
    self,
    node: int,
    edge: Edge,
    forward: bool,
    distance: float,
    bearing: float,
    confidence: float,
    *,
    known_approach: bool,
  ) -> Control | None:
    row = self._control(node)
    if row is None:
      return None
    kind, lat, lon, direction, direction_way, duplicate_of, tag_bearing = row
    applies = None
    if direction == "both":
      applies = True
    elif known_approach:
      if direction in ("forward", "backward") and direction_way in (None, edge.way):
        applies = (direction == "forward") == forward
      elif direction.startswith("arrival_") and direction_way == edge.way:
        if (direction == "arrival_forward") == forward:
          applies = True
      elif direction == "oneway" and edge.directions != 3:
        applies = True
    # An inferred direction stays provisional on both approaches.
    return Control(
      node,
      kind,
      lat / E7,
      lon / E7,
      distance,
      applies,
      min(confidence, UNCERTAIN_CONFIDENCE) if applies is None else confidence,
      edge.way,
      bearing,
      duplicate_of,
      tag_bearing,
    )

  def _segment_covered(self, edge: Edge, direction: bool, start: float, end: float) -> bool:
    """Prove coverage of the traversed part of an edge, including a horizon inside an edge.

    Checking every cell in its bounding box is conservative for diagonals; bounds of the extract alone
    say nothing about holes or whether the road continues. Both the coverage bit and geometry are required.
    """
    _, ax, ay = edge.endpoint(not direction)
    _, bx, by = edge.endpoint(direction)
    xs = [math.floor((ax + (bx - ax) * t) / CELL) for t in (start, end)]
    ys = [math.floor((ay + (by - ay) * t) / CELL) for t in (start, end)]
    return all(self.in_extract(x, y) and self._tile(x, y).covered
               for x in range(min(xs), max(xs) + 1) for y in range(min(ys), max(ys) + 1))

  def _walk(self, match: Match, limit: float, lon_scale: float, lat_scale: float, *, reverse: bool = False) -> LookupResult:
    edge, direction = match.edge, match.forward != reverse
    distance = match.length_m - match.remaining_m if reverse else match.remaining_m
    if reverse and distance < 0:
      return LookupResult(LookupStatus.CLEAR_MAPPED_ROAD)
    confidence = max(0.0, 1 - match.offset_m / 40 - match.angle_deg / 120)
    visited = set()
    status = LookupStatus.CLEAR_MAPPED_ROAD
    excluded = pending_crossing = None
    walked = None

    def consider(control: Control | None) -> LookupResult | None:
      nonlocal excluded, pending_crossing
      if control is None:
        return None
      if control.applies is False:
        excluded = excluded or control
      elif pending_crossing is not None:
        junction = control if pending_crossing.duplicate_of == control.node_id else None
        return LookupResult(LookupStatus.CONTROL_AHEAD, pending_crossing, excluded, junction)
      elif control.duplicate_of is not None:
        pending_crossing = control
      else:
        return LookupResult(LookupStatus.CONTROL_AHEAD, control, excluded)
      return None

    start_distance = distance - match.length_m
    unproven_start = start_distance > 0
    if not reverse and 0 < start_distance <= limit:
      # An extrapolated match before this edge must visit its near endpoint first.
      node = edge.endpoint(not direction)[0]
      bearing = _bearing(*edge.vector(direction, lon_scale, lat_scale))
      result = consider(self._at_node(node, edge, direction, start_distance, bearing, confidence, known_approach=True))
      if result is not None:
        return result

    length = match.length_m
    while True:
      start_distance = distance - length
      if distance >= 0:
        start = max(0., -start_distance / length)
        end = min(1., (limit - start_distance) / length)
        if start > end or not self._segment_covered(edge, direction, start, end):
          status = LookupStatus.NO_COVERAGE
          _, x, y = edge.endpoint(direction)
          walked = min(distance, limit) if self.in_extract(x // CELL, y // CELL) else None
          break
      if distance > limit:
        break
      node, x, y = edge.endpoint(direction)
      if (edge.id, direction) in visited:
        status = LookupStatus.AMBIGUOUS_FORK
        break
      visited.add((edge.id, direction))
      tile = self._tile(x // CELL, y // CELL)
      bearing = _bearing(*edge.vector(direction, lon_scale, lat_scale))
      options = []
      sharp_turn = False
      for candidate in tile.adjacent.get(node, ()):
        if candidate.id == edge.id:
          continue
        outgoing = candidate.a == node
        if not candidate.directions & (1 if outgoing != reverse else 2):
          continue
        dx, dy = candidate.vector(outgoing, lon_scale, lat_scale)
        angle = _turn(bearing, _bearing(dx, dy))
        if angle > 45:
          sharp_turn = True
          continue
        options.append((angle - (35 if _same_road(edge, candidate) else 0), candidate, outgoing, math.hypot(dx, dy)))
      options.sort()
      fork = (len(options) > 1 and options[1][0] - options[0][0] < 12) or (not options and sharp_turn)

      incoming, forward = (edge, direction) if not reverse else (edge, not direction)
      if reverse and options and not fork:
        _, incoming, backward, _ = options[0]
        forward = not backward
      approach_bearing = _bearing(*incoming.vector(forward, lon_scale, lat_scale))
      control = self._at_node(
        node, incoming, forward, -distance if reverse else distance, approach_bearing, confidence, known_approach=not reverse or bool(options and not fork)
      )
      if control is not None and distance < -0.5 and control.applies is True:
        # A projection beyond an edge retains evidence with uncertain applicability.
        control = replace(control, applies=None, confidence=min(control.confidence, UNCERTAIN_CONFIDENCE))
      result = consider(control)
      if result is not None:
        return result

      if not tile.covered or fork or not options:
        if not tile.covered:
          status = LookupStatus.NO_COVERAGE
          walked = distance if self.in_extract(x // CELL, y // CELL) else None
        elif fork:
          status = LookupStatus.AMBIGUOUS_FORK
        else:
          status = LookupStatus.INCOMPLETE_ROAD
        break
      _, edge, direction, length = options[0]
      distance += length
    if pending_crossing is not None:
      return LookupResult(LookupStatus.CONTROL_AHEAD, pending_crossing, excluded)
    if unproven_start and status is LookupStatus.CLEAR_MAPPED_ROAD:
      # Controls are retained above, but extrapolation before a road cannot prove a clear path.
      status = LookupStatus.INCOMPLETE_ROAD
    return LookupResult(status, excluded=excluded, walked_m=walked)

  def _search(self, match: Match, limit: float, lon_scale: float, lat_scale: float) -> LookupResult:
    current = self._walk(match, limit, lon_scale, lat_scale)
    recent = self._walk(match, RETAIN_BEHIND_M, lon_scale, lat_scale, reverse=True)
    # An extrapolated endpoint is retained evidence, never an ahead candidate.
    if current.control is not None and current.control.position == "passed":
      return LookupResult(LookupStatus.INCOMPLETE_ROAD, excluded=current.excluded, passed_control=current.control)
    if recent.control is None:
      return replace(current, excluded=_nearest_control(current.excluded, recent.excluded))
    excluded = _nearest_control(current.excluded, recent.excluded)
    if recent.control.position == "at_control":
      status = LookupStatus.CONTROL_AHEAD if current.status is LookupStatus.CLEAR_MAPPED_ROAD else current.status
      return LookupResult(status, recent.control, excluded, current.control)
    return replace(current, excluded=excluded, passed_control=recent.control)

  def _matches(self, lat: float, lon: float, heading: float, lon_scale: float, lat_scale: float) -> list[Match]:
    matches = []
    origin_x, origin_y = lon * E7, lat * E7
    for edge in self._nearby(lon, lat, lon_scale, lat_scale):
      ax, ay = (edge.ax - origin_x) * lon_scale, (edge.ay - origin_y) * lat_scale
      dx, dy = (edge.bx - edge.ax) * lon_scale, (edge.by - edge.ay) * lat_scale
      length = math.hypot(dx, dy)
      along = -(ax * dx + ay * dy) / length
      clamped = min(max(0, along), length)
      offset = math.hypot(ax + clamped * dx / length, ay + clamped * dy / length)
      if offset > SNAP_RADIUS_M:
        continue
      for forward in (True, False):
        if not edge.directions & (1 if forward else 2):
          continue
        angle = _turn(heading, _bearing(dx, dy) + (0 if forward else 180))
        remaining = length - along if forward else along
        beyond_end = -remaining
        node = edge.b if forward else edge.a
        retained = 0.5 < beyond_end <= RETAIN_BEHIND_M and self._control(node) is not None
        if angle <= 58 and (beyond_end <= 0.5 or retained):
          overshoot = abs(along - clamped)
          score = offset + 0.23 * angle + 0.6 * overshoot + (5 if retained else 0)
          matches.append(Match(edge, forward, remaining, length, score, offset, angle))
    return sorted(matches, key=lambda match: match.score)

  def lookup(self, lat: float, lon: float, bearing_deg: float, speed_mps: float, *, lookahead_m: float | None = None) -> LookupResult:
    """Find the next control by directed along-road distance using a reliable travel bearing."""
    limit = min(MAX_LOOKAHEAD_M, max(60.0, speed_mps * 9 + 25)) if lookahead_m is None else lookahead_m
    if not 0 < limit <= MAX_LOOKAHEAD_M:
      raise ValueError(f"lookahead_m must be in (0, {MAX_LOOKAHEAD_M:g}]")
    if not all(math.isfinite(value) for value in (lat, lon, bearing_deg, speed_mps)):
      return LookupResult(LookupStatus.NO_ROAD_MATCH)
    if not (-90 < lat < 90 and -180 <= lon <= 180 and speed_mps >= 0):
      return LookupResult(LookupStatus.NO_ROAD_MATCH)

    lat_scale = METRES_PER_DEGREE / E7
    lon_scale = lat_scale * math.cos(math.radians(lat))
    matches = self._matches(lat, lon, bearing_deg, lon_scale, lat_scale)
    if not matches:
      x, y = math.floor(lon * E7 / CELL), math.floor(lat * E7 / CELL)
      if self._tile(x, y).covered:
        return LookupResult(LookupStatus.NO_ROAD_MATCH)
      # the position's own tile was dropped: inside the extract that says no control lies within the padding of it
      return LookupResult(LookupStatus.NO_COVERAGE, walked_m=0.0 if self.in_extract(x, y) else None)
    best = matches[0]
    result = self._search(best, limit, lon_scale, lat_scale)
    row = self._db.execute("SELECT highway FROM way WHERE id=?", (best.edge.way,)).fetchone()
    highway = row[0] if row else ""
    for other in matches[1:]:
      if other.score > best.score + AMBIGUITY_MARGIN:
        break
      # A directed continuation on the same corridor is an alternative projection.
      best_start, best_end = best.edge.endpoint(not best.forward)[0], best.edge.endpoint(best.forward)[0]
      other_start, other_end = other.edge.endpoint(not other.forward)[0], other.edge.endpoint(other.forward)[0]
      successive = best_end == other_start or other_end == best_start
      best_bearing = _bearing(*best.edge.vector(best.forward, lon_scale, lat_scale))
      other_bearing = _bearing(*other.edge.vector(other.forward, lon_scale, lat_scale))
      if successive and _same_road(best.edge, other.edge) and _turn(best_bearing, other_bearing) <= 45:
        other_class = self._db.execute("SELECT highway FROM way WHERE id=?", (other.edge.way,)).fetchone()
        if not other_class or other_class[0] != highway:
          highway = ""  # a named corridor may change class at a ramp/surface transition
        continue
      highway = ""  # agreement about a distant control does not prove the current road class
      alternative = self._search(other, limit, lon_scale, lat_scale)
      if (
        not _agree(result.control, alternative.control)
        or not _agree(result.next_control, alternative.next_control)
        or not _agree(result.passed_control, alternative.passed_control)
        or result.status != alternative.status
      ):
        result = _ambiguous(result, alternative)
    return replace(result, highway=highway)


def _control_rank(control: Control) -> tuple[bool, float, float]:
  # At-control points precede ahead points; each separate field keeps its nearest evidence.
  return control.distance_m > 0.5, abs(control.distance_m), -control.confidence


def _nearest_control(*controls: Control | None) -> Control | None:
  return min((control for control in controls if control is not None), key=_control_rank, default=None)


def _agree(first: Control | None, second: Control | None) -> bool:
  if first is None or second is None:
    return first is second
  return (first.node_id, first.kind, first.applies) == (second.node_id, second.kind, second.applies) and (
    abs(first.distance_m - second.distance_m) <= AMBIGUITY_DISTANCE_M
  )


def _ambiguous(first: LookupResult, second: LookupResult) -> LookupResult:
  nearest = _nearest_control(first.control or first.next_control, second.control or second.next_control)
  uncertain = replace(nearest, applies=None, confidence=min(nearest.confidence, UNCERTAIN_CONFIDENCE)) if nearest is not None else None
  passed = _nearest_control(first.passed_control, second.passed_control)
  if passed is not None:
    passed = replace(passed, applies=None, confidence=min(passed.confidence, UNCERTAIN_CONFIDENCE))
  return LookupResult(LookupStatus.AMBIGUOUS_MATCH, uncertain, _nearest_control(first.excluded, second.excluded), passed_control=passed)


def lookup_across(
  maps: Iterable[ControlMap],
  lat: float,
  lon: float,
  bearing_deg: float,
  speed_mps: float,
  *,
  lookahead_m: float | None = None,
) -> LookupResult:
  """Look across overlapping state extracts, preserving the nearest uncertain evidence."""
  results = [db.lookup(lat, lon, bearing_deg, speed_mps, lookahead_m=lookahead_m) for db in maps]
  classes = {result.highway for result in results if result.status is not LookupStatus.NO_COVERAGE or result.highway}
  highway = next(iter(classes)) if len(classes) == 1 else ""
  candidates = [(control, result) for result in results if (control := result.control or result.next_control) is not None]
  excluded = _nearest_control(*(result.excluded for result in results))
  passed = _nearest_control(*(result.passed_control for result in results))
  if passed is not None and any(result.passed_control is not None and not _agree(passed, result.passed_control) for result in results):
    passed = replace(passed, applies=None, confidence=min(passed.confidence, UNCERTAIN_CONFIDENCE))
  if candidates:
    nearest, best = min(candidates, key=lambda item: _control_rank(item[0]))
    for other, result in candidates:
      if result is best:
        continue
      nearby = abs(other.distance_m - nearest.distance_m) <= AMBIGUITY_DISTANCE_M
      if (nearby or other.node_id == nearest.node_id) and (not _agree(nearest, other) or result.status != best.status):
        return replace(_ambiguous(best, result), excluded=excluded)
    return replace(best, excluded=excluded, passed_control=passed, highway=highway)
  for status in (
    LookupStatus.AMBIGUOUS_MATCH,
    LookupStatus.AMBIGUOUS_FORK,
    LookupStatus.INCOMPLETE_ROAD,
    LookupStatus.CLEAR_MAPPED_ROAD,
    LookupStatus.NO_ROAD_MATCH,
  ):
    if any(result.status is status for result in results):
      return LookupResult(status, excluded=excluded, passed_control=passed, highway=highway)
  walked = [result.walked_m for result in results if result.status is LookupStatus.NO_COVERAGE and result.walked_m is not None]
  return LookupResult(LookupStatus.NO_COVERAGE, excluded=excluded, passed_control=passed, walked_m=min(walked) if walked else None, highway=highway)
