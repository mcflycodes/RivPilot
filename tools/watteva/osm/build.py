"""Compile one OSM extract into a portable control and road geometry database."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import sqlite3
import tempfile
import zlib
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

import osmium
import osmium.io
import osmium.osm

from .lookup import CELL, E7, EDGE_RECORD, SCHEMA_VERSION, local_xy

ROAD_TYPES = frozenset(
  {
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "unclassified",
    "residential",
    "service",
    "living_street",
    "road",
    "track",
    "busway",
    "motorway_link",
    "trunk_link",
    "primary_link",
    "secondary_link",
    "tertiary_link",
  }
)
CONTROL_TAGS = (
  "highway",
  "direction",
  "traffic_signals:direction",
  "stop:direction",
  "stop",
  "crossing",
  "crossing:signals",
  "traffic_signals",
  "motor_vehicle",
  "vehicle",
  "bicycle",
  "foot",
  "traffic_sign",
  "give_way",
  "give_way:direction",
)
# Four cells of padding give at least 291 m east-west over the target states.
PADDING = range(-4, 5)
BATCH_SIZE = 8192

COMMON_SCHEMA = """
CREATE TABLE way(id INTEGER PRIMARY KEY, highway TEXT NOT NULL, name TEXT NOT NULL, ref TEXT NOT NULL, directions INTEGER NOT NULL);
CREATE TABLE control(id INTEGER PRIMARY KEY, lat INTEGER NOT NULL, lon INTEGER NOT NULL, kind TEXT NOT NULL,
                     direction TEXT NOT NULL, direction_way INTEGER, tags TEXT NOT NULL);
CREATE TABLE control_way(control INTEGER NOT NULL, way INTEGER NOT NULL, PRIMARY KEY (control, way)) WITHOUT ROWID;
CREATE TABLE bounds(min_lon INTEGER NOT NULL, max_lon INTEGER NOT NULL, min_lat INTEGER NOT NULL, max_lat INTEGER NOT NULL);
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""
EXTRACTION_SCHEMA = (
  COMMON_SCHEMA
  + """
CREATE TABLE edge(id INTEGER PRIMARY KEY, way INTEGER NOT NULL, a INTEGER NOT NULL, b INTEGER NOT NULL,
                  ax INTEGER NOT NULL, ay INTEGER NOT NULL, bx INTEGER NOT NULL, by INTEGER NOT NULL, directions INTEGER NOT NULL);
CREATE VIRTUAL TABLE edge_index USING rtree_i32(id, min_lon, max_lon, min_lat, max_lat);
CREATE TABLE tokens(way INTEGER PRIMARY KEY, name_token INTEGER NOT NULL, ref_token INTEGER NOT NULL);
"""
)
LOOKUP_SCHEMA = (
  COMMON_SCHEMA
  + """
CREATE TABLE tile(x INTEGER NOT NULL, y INTEGER NOT NULL, data BLOB NOT NULL, PRIMARY KEY(x, y)) WITHOUT ROWID;
"""
)
INDEXES = """
CREATE INDEX edge_a ON edge(a);
CREATE INDEX edge_b ON edge(b);
INSERT INTO edge_index SELECT id, min(ax,bx), max(ax,bx), min(ay,by), max(ay,by)
  FROM edge ORDER BY min(ax,bx), min(ay,by);
INSERT INTO bounds SELECT min(min(ax,bx)), max(max(ax,bx)), min(min(ay,by)), max(max(ay,by))
  FROM edge HAVING count(*) > 0;
"""


def _kind(tags: dict[str, str]) -> str | None:
  highway = tags["highway"]
  if highway == "stop":
    return "all_way_stop" if tags.get("stop") == "all" else "stop"
  if highway == "traffic_signals":
    if tags.get("traffic_signals") in ("pedestrian", "pedestrians", "bicycle", "cyclist"):
      return "pedestrian_or_cycle_signal"
    if tags.get("motor_vehicle", tags.get("vehicle")) == "no":
      return "pedestrian_or_cycle_signal"
    return "signal"
  if highway == "crossing" and (tags.get("crossing") == "traffic_signals" or tags.get("crossing:signals") == "yes"):
    return "pedestrian_crossing"
  return "give_way" if highway == "give_way" else None


class _Controls(osmium.SimpleHandler):
  def __init__(self) -> None:
    super().__init__()
    self.points: dict[int, tuple[int, int, str, dict[str, str]]] = {}
    self.cells: set[tuple[int, int]] = set()

  def node(self, node: osmium.osm.Node) -> None:
    if node.tags.get("highway") not in ("traffic_signals", "stop", "crossing", "give_way"):
      return
    tags = {key: node.tags[key] for key in CONTROL_TAGS if key in node.tags}
    kind = _kind(tags)
    if kind is None or not node.location.valid():
      return
    lat, lon = node.location.y, node.location.x
    self.points[node.id] = lat, lon, kind, tags
    if kind in ("signal", "stop", "all_way_stop"):
      x, y = lon // CELL, lat // CELL
      self.cells.update((x + dx, y + dy) for dx in PADDING for dy in PADDING)


def _road_directions(tags: osmium.osm.TagList, highway: str) -> int:
  oneway = tags.get("oneway:motor_vehicle", tags.get("oneway"))
  if oneway in ("yes", "1", "true"):
    return 1
  if oneway == "-1":
    return 2
  if oneway in ("reversible", "alternating"):
    return 0
  if oneway is None and (highway == "motorway" or tags.get("junction") in ("roundabout", "circular")):
    return 1
  return 3


class _Roads(osmium.SimpleHandler):
  def __init__(self, db: sqlite3.Connection, controls: _Controls) -> None:
    super().__init__()
    self.db = db
    self.controls = controls
    self.edges: list[tuple[int, ...]] = []
    self.ways: list[tuple[int, str, str, str, int]] = []
    self.tokens: dict[str, int] = {"": 0}
    self.control_ways: dict[int, set[int]] = defaultdict(set)

  def _near_controls(self, ax: int, ay: int, bx: int, by: int) -> bool:
    xa, xb = sorted((ax // CELL, bx // CELL))
    ya, yb = sorted((ay // CELL, by // CELL))
    return any((x, y) in self.controls.cells for x in range(xa, xb + 1) for y in range(ya, yb + 1))

  def way(self, way: osmium.osm.Way) -> None:
    highway = way.tags.get("highway")
    if highway not in ROAD_TYPES:
      return
    access = way.tags.get("motorcar", way.tags.get("motor_vehicle", way.tags.get("vehicle", way.tags.get("access"))))
    directions = _road_directions(way.tags, highway)
    if access == "no" or not directions:
      return
    first_edge = len(self.edges)
    for a, b in pairwise(way.nodes):
      if not a.location.valid() or not b.location.valid():
        continue
      ax, ay, bx, by = a.location.x, a.location.y, b.location.x, b.location.y
      if (ax, ay) == (bx, by):
        continue
      if self._near_controls(ax, ay, bx, by):
        self.edges.append((way.id, a.ref, b.ref, ax, ay, bx, by, directions))
        for node in (a.ref, b.ref):
          if node in self.controls.points:
            self.control_ways[node].add(way.id)
    if len(self.edges) > first_edge:
      name = (way.tags.get("name") or "").strip().casefold()
      ref = (way.tags.get("ref") or "").strip().casefold()
      self.ways.append((way.id, highway, name, ref, directions))
    if len(self.edges) >= BATCH_SIZE:
      self.flush()

  def flush(self) -> None:
    self.db.executemany("INSERT INTO way VALUES (?, ?, ?, ?, ?)", self.ways)
    self.db.executemany(
      "INSERT INTO tokens VALUES (?, ?, ?)",
      ((way, self.tokens.setdefault(name, len(self.tokens)), self.tokens.setdefault(ref, len(self.tokens))) for way, _, name, ref, _ in self.ways),
    )
    self.db.executemany("INSERT INTO edge(way, a, b, ax, ay, bx, by, directions) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", self.edges)
    self.ways.clear()
    self.edges.clear()


def _legs(db: sqlite3.Connection, node: int) -> list[tuple[int, int, float, bool]]:
  result = []
  for way, a, b, ax, ay, bx, by in db.execute("SELECT way, a, b, ax, ay, bx, by FROM edge WHERE a = ? OR b = ?", (node, node)):
    length = math.hypot(*local_xy(bx / E7, by / E7, ax / E7, ay / E7))
    result.append((way, b if a == node else a, length, a == node))
  return result


def _junction_distance(db: sqlite3.Connection, origin: int, way: int, toward: int, distance: float) -> float:
  previous = origin
  visited = {origin}
  while distance <= 55 and toward not in visited:
    visited.add(toward)
    legs = _legs(db, toward)
    if len({leg[1] for leg in legs}) >= 3:
      return distance
    same_way = [leg for leg in legs if leg[0] == way and leg[1] != previous]
    if len(same_way) != 1:
      break
    _, next_node, length, _ = same_way[0]
    previous, toward = toward, next_node
    distance += length
  return math.inf


def _direction(db: sqlite3.Connection, node: int, kind: str, tags: dict[str, str], ways: set[int]) -> tuple[str, int | None]:
  explicit = {tags[key] for key in ("direction", "traffic_signals:direction" if kind == "signal" else "stop:direction") if key in tags}
  way = next(iter(ways)) if len(ways) == 1 else None
  if explicit == {"both"}:
    return "both", None
  if explicit in ({"forward"}, {"backward"}) and way is not None:
    return next(iter(explicit)), way
  if explicit:
    return "unknown", None

  legs = _legs(db, node)
  at_junction = len({leg[1] for leg in legs}) >= 3
  if kind == "signal" or (kind == "all_way_stop" and at_junction):
    return "both", None
  if (
    all(directions != 3 for (directions,) in db.execute("SELECT w.directions FROM control_way c JOIN way w ON w.id = c.way WHERE c.control = ?", (node,)))
    and not at_junction
  ):
    return "oneway", None
  if way is not None and len(legs) == 2 and not at_junction:
    distances = sorted((_junction_distance(db, node, way, toward, length), forward) for _, toward, length, forward in legs)
    if distances[0][0] + 15 < distances[1][0]:
      return ("inferred_forward" if distances[0][1] else "inferred_backward"), way
  return "unknown", None


def _compile(db: sqlite3.Connection, source: Path, location_index: str) -> set[tuple[int, int]]:
  controls = _Controls()
  controls.apply_file(str(source))
  roads = _Roads(db, controls)
  roads.apply_file(str(source), locations=True, idx=location_index)
  roads.flush()
  db.executescript(INDEXES)
  db.executemany("INSERT INTO control_way VALUES (?, ?)", ((node, way) for node, ways in roads.control_ways.items() for way in ways))
  for node, (lat, lon, kind, tags) in controls.points.items():
    ways = roads.control_ways[node]
    if kind in ("signal", "stop", "all_way_stop") and not ways:
      kind = "off_road_" + kind
    direction, direction_way = _direction(db, node, kind, tags, ways) if kind in ("signal", "stop", "all_way_stop") else ("unknown", None)
    db.execute("INSERT INTO control VALUES (?, ?, ?, ?, ?, ?, ?)", (node, lat, lon, kind, direction, direction_way, json.dumps(tags, separators=(",", ":"))))
  with osmium.io.Reader(str(source)) as reader:
    header = reader.header()
    timestamp = header.get("osmosis_replication_timestamp")
  db.executemany(
    "INSERT INTO metadata VALUES (?, ?)",
    (
      ("source", source.name),
      ("replication_timestamp", timestamp or ""),
      ("attribution", "© OpenStreetMap contributors (ODbL), extract by Geofabrik"),
    ),
  )
  return controls.cells


def _pack(db: sqlite3.Connection, extraction: Path, cells: set[tuple[int, int]]) -> None:
  db.execute("ATTACH DATABASE ? AS extraction", (str(extraction),))
  db.executescript("""
    INSERT INTO way SELECT * FROM extraction.way WHERE id IN (SELECT way FROM extraction.control_way);
    INSERT INTO control SELECT * FROM extraction.control;
    INSERT INTO control_way SELECT * FROM extraction.control_way;
    INSERT INTO bounds SELECT * FROM extraction.bounds;
    INSERT INTO metadata SELECT * FROM extraction.metadata;
    INSERT INTO metadata SELECT 'road_edges', count(*) FROM extraction.edge;
  """)
  tiles = []
  for x, y in sorted(cells):
    xmin, ymin = x * CELL, y * CELL
    edges = db.execute(
      """SELECT e.*, t.name_token, t.ref_token FROM extraction.edge_index i
         CROSS JOIN extraction.edge e ON e.id = i.id JOIN extraction.tokens t ON t.way = e.way
         WHERE i.min_lon <= ? AND i.max_lon >= ? AND i.min_lat <= ? AND i.max_lat >= ?
         ORDER BY e.id""",
      (xmin + CELL - 1, xmin, ymin + CELL - 1, ymin),
    )
    payload = b"".join(EDGE_RECORD.pack(*edge) for edge in edges)
    if payload:
      tiles.append((x, y, zlib.compress(payload, level=3)))
    if len(tiles) >= BATCH_SIZE:
      db.executemany("INSERT INTO tile VALUES (?, ?, ?)", tiles)
      tiles.clear()
  db.executemany("INSERT INTO tile VALUES (?, ?, ?)", tiles)


def build(source: Path, output: Path, *, location_index: str = "flex_mem") -> None:
  """Publish a complete database atomically, leaving an existing output intact on failure."""
  if source.resolve() == output.resolve():
    raise ValueError("Source and output must be different files")
  output.parent.mkdir(parents=True, exist_ok=True)
  with tempfile.NamedTemporaryFile(dir=output.parent, prefix=f".{output.name}.", delete=False) as temporary:
    work = Path(temporary.name)
  try:
    with tempfile.TemporaryDirectory(prefix="osm-extract-") as scratch:
      extraction = Path(scratch) / "extraction.sqlite3"
      with contextlib.closing(sqlite3.connect(extraction)) as db:
        db.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;" + EXTRACTION_SCHEMA)
        cells = _compile(db, source, location_index)
        db.commit()
      with contextlib.closing(sqlite3.connect(work)) as db:
        db.executescript(f"PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF; PRAGMA user_version = {SCHEMA_VERSION};" + LOOKUP_SCHEMA)
        _pack(db, extraction, cells)
        db.commit()
    work.replace(output)
  finally:
    work.unlink(missing_ok=True)


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("source", type=Path)
  parser.add_argument("output", type=Path)
  parser.add_argument("--location-index", default="flex_mem", help="Pyosmium node location index (default: %(default)s)")
  args = parser.parse_args()
  build(args.source, args.output, location_index=args.location_index)


if __name__ == "__main__":
  main()
