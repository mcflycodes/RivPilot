"""Fail-closed junction clearance over an unambiguous directed road corridor.

Runs only on the map worker. Geometry is reconstructed from retained tiles; a
missing edge, unsupported class, loop, fork or incomplete extension denies clearance.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import UTC, datetime
from collections import OrderedDict

from .lookup import AMBIGUITY_MARGIN, CELL, E7, METRES_PER_DEGREE, ControlMap, Edge, LookupStatus, _bearing, _same_road, _turn, local_xy

HIGHWAYS = frozenset({'primary', 'trunk', 'secondary'})
MAX_MAP_AGE_S = 30 * 86400
MAX_ROUTE_EDGES = 4096


class JunctionRoute:
  def __init__(self, control_map: ControlMap):
    self.map = control_map
    # Initialize the extension integrity check on this worker, never the planner.
    self.map.next_junctions(0, 0., True, 1.)
    self._geometries: OrderedDict[int, tuple[tuple[Edge, float, float], ...]] = OrderedDict()

  def geometry(self, seed: Edge) -> tuple[tuple[Edge, float, float], ...]:
    if seed.way not in self._geometries:
      self._geometries[seed.way] = self._geometry(seed)
      if len(self._geometries) > 64:
        self._geometries.popitem(last=False)
    self._geometries.move_to_end(seed.way)
    return self._geometries[seed.way]

  def _class(self, way: int) -> str:
    row = self.map._db.execute('SELECT highway FROM way WHERE id=?', (way,)).fetchone()
    return row[0] if row else ''

  def _adjacent(self, edge: Edge, end: bool) -> list[Edge]:
    node, x, y = edge.endpoint(end)
    tile = self.map._tile(x // CELL, y // CELL)
    return list(tile.adjacent.get(node, ())) if tile.covered else []

  def _geometry(self, seed: Edge) -> tuple[tuple[Edge, float, float], ...]:
    row = self.map._db.execute('SELECT length, complete, circular FROM junction_way WHERE way=?', (seed.way,)).fetchone()
    if row is None or row[1:] != (1, 0) or self._class(seed.way) not in HIGHWAYS:
      return ()
    edges = [seed]
    seen = {seed.id}
    for forward in (False, True):
      edge = seed
      while True:
        adjacent = [e for e in self._adjacent(edge, forward) if e.way == seed.way and e.id != edge.id]
        if not adjacent:
          break
        if len(adjacent) != 1 or len(seen) >= MAX_ROUTE_EDGES:
          return ()
        candidate = adjacent[0]
        if candidate.id in seen or (candidate.a != edge.b if forward else candidate.b != edge.a):
          return ()
        seen.add(candidate.id)
        if forward:
          edges.append(candidate)
        else:
          edges.insert(0, candidate)
        edge = candidate
    result = []
    along = 0.
    for edge in edges:
      length = math.hypot(*local_xy(edge.bx / E7, edge.by / E7, edge.ax / E7, edge.ay / E7))
      result.append((edge, along, length))
      along += length
    # Missing retained tiles cannot masquerade as the beginning/end of a way.
    return tuple(result) if math.isfinite(along) and abs(along - row[0]) < .01 else ()

  def covers_position(self, lat: float, lon: float) -> bool:
    return self.map.in_extract(math.floor(lon * E7 / CELL), math.floor(lat * E7 / CELL))

  def clear(self, lat: float, lon: float, bearing: float, distance: float, *, now: float) -> bool:
    try:
      if not self.map._junctions.available:
        return False
      return self._clear(lat, lon, bearing, distance, now=now)
    except (sqlite3.Error, ValueError, TypeError, OverflowError):
      return False  # optional broken extension must not disable ordinary control lookup

  def _clear(self, lat: float, lon: float, bearing: float, distance: float, *, now: float) -> bool:
    row = self.map._db.execute("SELECT value FROM metadata WHERE key='replication_timestamp'").fetchone()
    try:
      stamp = datetime.fromisoformat(row[0].replace('Z', '+00:00')) if row else None
      if stamp is None or stamp.tzinfo is None or not 0 <= now - stamp.astimezone(UTC).timestamp() <= MAX_MAP_AGE_S:
        return False
    except (ValueError, TypeError):
      return False
    if not all(math.isfinite(v) for v in (lat, lon, bearing, distance, now)) or not 0 < distance <= 2000:
      return False
    lat_scale = METRES_PER_DEGREE / E7
    lon_scale = lat_scale * math.cos(math.radians(lat))
    matches = self.map._matches(lat, lon, bearing, lon_scale, lat_scale)
    if not matches:
      return False
    best = matches[0]
    # Do not resolve competing projections by agreement about distant controls.
    for other in matches[1:]:
      if other.score > best.score + AMBIGUITY_MARGIN:
        break
      if other.edge.id != best.edge.id:
        return False
    if not 0 <= best.remaining_m <= best.length_m:
      return False
    controls = self.map._search(best, distance, lon_scale, lat_scale)
    if controls.status is not LookupStatus.CLEAR_MAPPED_ROAD or any(
      c is not None and c.applies is not False for c in (controls.control, controls.next_control, controls.passed_control)
    ):
      return False
    edge, forward = best.edge, best.forward
    remaining = distance
    fraction = 1 - best.remaining_m / best.length_m if forward else best.remaining_m / best.length_m
    seen = set()
    previous = None
    while len(seen) < MAX_ROUTE_EDGES:
      if edge.id in seen:
        return False
      seen.add(edge.id)
      geometry = self.geometry(edge)
      position = next(((along, length) for e, along, length in geometry if e.id == edge.id), None)
      if position is None:
        return False
      along, length = position
      start = along + fraction * length
      travel = (1 - fraction) * length if forward else fraction * length
      query_distance = min(remaining, travel)
      # Include the endpoint even at an exact edge boundary.
      result = self.map.next_junctions(edge.way, start, forward, max(query_distance, 1e-6))
      node = edge.endpoint(forward)[0]
      options = []
      heading = _bearing(*edge.vector(forward, lon_scale, lat_scale))
      for candidate in self._adjacent(edge, forward):
        outgoing = candidate.a == node
        if candidate.id == edge.id or not candidate.directions & (1 if outgoing else 2):
          continue
        angle = _turn(heading, _bearing(*candidate.vector(outgoing, lon_scale, lat_scale)))
        if angle <= 45:
          options.append((candidate, outgoing))
      continuation = (options[0] if len(options) == 1 and _same_road(edge, options[0][0])
                      and self.geometry(options[0][0]) else None)
      if not result.complete:
        # A zero-length query at the end is complete only when a continuation is proven.
        if query_distance > 1e-7 or continuation is None:
          return False
      for junction in result.junctions:
        if junction.has_control:
          return False
        crosses = junction.cross_roads
        split = False
        if previous is not None and junction.node_id == edge.endpoint(not forward)[0] and previous.way != edge.way:
          if sum(c.way_id == previous.way for c in crosses) != 1:
            return False
          crosses = tuple(c for c in crosses if c.way_id != previous.way)
          split = True
        if junction.node_id == node and continuation is not None and continuation[0].way != edge.way:
          if sum(c.way_id == continuation[0].way for c in crosses) != 1:
            return False
          crosses = tuple(c for c in crosses if c.way_id != continuation[0].way)
          split |= continuation[0].way != edge.way
        if not crosses:
          # Only an actual way split may have no cross approaches.
          if not split:
            return False
        elif not junction.known_priority or not any(c.incoming for c in crosses) or any(c.minor or not c.controlled for c in crosses if c.incoming):
          return False
      if remaining <= travel:
        return True
      if continuation is None:
        return False
      remaining -= travel
      previous = edge
      edge, forward = continuation
      fraction = 0. if forward else 1.
    return False
