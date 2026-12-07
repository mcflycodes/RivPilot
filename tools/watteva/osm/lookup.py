"""Read-only lookup of mapped controls along the current road."""

from __future__ import annotations

import math
import sqlite3
import struct
import zlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal, NamedTuple

SCHEMA_VERSION = 1
E7 = 10_000_000
CELL = 10_000
EDGE_RECORD = struct.Struct("<QQQQiiiiBII")
METRES_PER_DEGREE = 111_195
MAX_LOOKAHEAD_M = 250.0
SNAP_RADIUS_M = 25.0
AMBIGUITY_MARGIN = 4.0

ControlKind = Literal["signal", "stop", "all_way_stop"]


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


class Tile(NamedTuple):
  edges: list[Edge]
  adjacent: dict[int, list[Edge]]


class Match(NamedTuple):
  edge: Edge
  forward: bool
  remaining_m: float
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
        raise ValueError(f"Unsupported OSM control database version {version}")
      self._db.execute("PRAGMA cache_size = -2048")
      self._bounds: tuple[int, int, int, int] | None = self._db.execute("SELECT min_lon, max_lon, min_lat, max_lat FROM bounds").fetchone()
      self._tile = lru_cache(maxsize=64)(self._read_tile)
    except (sqlite3.Error, ValueError):
      self._db.close()
      raise

  def __enter__(self) -> ControlMap:
    return self

  def __exit__(self, *_exc: object) -> None:
    self.close()

  def close(self) -> None:
    self._tile.cache_clear()
    self._db.close()

  def _read_tile(self, x: int, y: int) -> Tile:
    row = self._db.execute("SELECT data FROM tile WHERE x = ? AND y = ?", (x, y)).fetchone()
    if row is None:
      return Tile([], {})
    edges = [Edge(*record) for record in EDGE_RECORD.iter_unpack(zlib.decompress(row[0]))]
    adjacent: dict[int, list[Edge]] = defaultdict(list)
    for edge in edges:
      adjacent[edge.a].append(edge)
      adjacent[edge.b].append(edge)
    return Tile(edges, adjacent)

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

  def _at_node(self, node: int, edge: Edge, forward: bool, distance: float, bearing: float, confidence: float) -> Control | None:
    row = self._db.execute(
      "SELECT kind, lat, lon, direction, direction_way FROM control WHERE id = ? AND kind IN ('signal', 'stop', 'all_way_stop')",
      (node,),
    ).fetchone()
    if row is None:
      return None
    kind, lat, lon, direction, direction_way = row
    applies = None
    if direction == "both":
      applies = True
    elif direction in ("forward", "backward", "inferred_forward", "inferred_backward") and direction_way == edge.way:
      if direction.endswith("forward") != forward:
        return None
      applies = True
      if direction.startswith("inferred_"):
        confidence = min(confidence, 0.72)
    elif direction == "oneway" and edge.directions != 3:
      applies = True
    return Control(node, kind, lat / E7, lon / E7, distance, applies, confidence if applies else min(confidence, 0.35), edge.way, bearing)

  def _ahead(self, match: Match, limit: float, lon_scale: float, lat_scale: float) -> Control | None:
    edge, forward, distance = match.edge, match.forward, match.remaining_m
    confidence = max(0.0, 1 - match.offset_m / 40 - match.angle_deg / 120)
    visited = set()
    while distance <= limit:
      node, x, y = edge.endpoint(forward)
      if (edge.id, forward) in visited:
        break
      visited.add((edge.id, forward))
      dx, dy = (edge.bx - edge.ax) * lon_scale, (edge.by - edge.ay) * lat_scale
      bearing = _bearing(dx, dy) if forward else _bearing(-dx, -dy)
      control = self._at_node(node, edge, forward, distance, bearing, confidence)
      if control is not None:
        return control

      options = []
      for candidate in self._tile(x // CELL, y // CELL).adjacent.get(node, ()):
        if candidate.id == edge.id:
          continue
        outgoing = candidate.a == node
        if not candidate.directions & (1 if outgoing else 2):
          continue
        sign = 1 if outgoing else -1
        x = sign * (candidate.bx - candidate.ax) * lon_scale
        y = sign * (candidate.by - candidate.ay) * lat_scale
        angle = _turn(bearing, _bearing(x, y))
        same_road = _same_road(edge, candidate)
        if angle <= (140 if same_road else 45):
          options.append((angle - (35 if same_road else 0), candidate, outgoing, math.hypot(x, y)))
      options.sort()
      if not options or (len(options) > 1 and options[1][0] - options[0][0] < 12):
        break
      _, edge, forward, length = options[0]
      distance += length
    return None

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
        remaining = length - clamped if forward else clamped
        beyond_end = along - length if forward else -along
        if angle <= 58 and beyond_end <= 0.5:
          overshoot = abs(along - clamped)
          matches.append(Match(edge, forward, remaining, offset + 0.23 * angle + 0.6 * overshoot, offset, angle))
    return sorted(matches, key=lambda match: match.score)

  def lookup(self, lat: float, lon: float, bearing_deg: float, speed_mps: float, *, lookahead_m: float | None = None) -> Control | None:
    """Find the next control by directed along-road distance using a reliable travel bearing."""
    if not all(math.isfinite(value) for value in (lat, lon, bearing_deg, speed_mps)):
      return None
    if not (-90 < lat < 90 and -180 <= lon <= 180 and speed_mps >= 0):
      return None
    limit = min(MAX_LOOKAHEAD_M, max(60.0, speed_mps * 9 + 25)) if lookahead_m is None else lookahead_m
    if not 0 < limit <= MAX_LOOKAHEAD_M:
      raise ValueError(f"lookahead_m must be in (0, {MAX_LOOKAHEAD_M:g}]")

    lat_scale = METRES_PER_DEGREE / E7
    lon_scale = lat_scale * math.cos(math.radians(lat))
    matches = self._matches(lat, lon, bearing_deg, lon_scale, lat_scale)
    if not matches:
      return None
    best = matches[0]
    result = self._ahead(best, limit, lon_scale, lat_scale)
    if result is None:
      return None
    for other in matches[1:]:
      if other.score > best.score + AMBIGUITY_MARGIN:
        break
      # Adjacent geometry on the same corridor is usually the same match.
      common_endpoint = {best.edge.a, best.edge.b} & {other.edge.a, other.edge.b}
      if common_endpoint and _same_road(best.edge, other.edge):
        continue
      alternative = self._ahead(other, limit, lon_scale, lat_scale)
      if alternative is None or (alternative.node_id, alternative.applies) != (result.node_id, result.applies):
        return None
    return result


def lookup_across(
  maps: Iterable[ControlMap],
  lat: float,
  lon: float,
  bearing_deg: float,
  speed_mps: float,
  *,
  lookahead_m: float | None = None,
) -> Control | None:
  """Look across overlapping state extracts and suppress contradictory matches."""
  candidates = [control for db in maps if (control := db.lookup(lat, lon, bearing_deg, speed_mps, lookahead_m=lookahead_m)) is not None]
  if not candidates:
    return None
  best = max(candidates, key=lambda control: (control.applies is True, control.confidence))
  plausible = [control for control in candidates if control.applies == best.applies and control.confidence >= best.confidence - 0.1]
  nearest = min(plausible, key=lambda control: (control.distance_m, -control.confidence))
  if any((control.kind == "signal") != (nearest.kind == "signal") and control.distance_m < nearest.distance_m + 15 for control in plausible):
    return None
  return nearest
