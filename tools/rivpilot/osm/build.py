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
from typing import NamedTuple

import osmium
import osmium.io
import osmium.osm

from .junction_build import EXTRACTION_EVIDENCE_SCHEMA, QUERY_HIGHWAYS, compile_junctions
from .junctions import JUNCTION_SCHEMA
from .region import interior_cells
from .lookup import CELL, COVERAGE_BLOCK, E7, EDGE_RECORD, SCHEMA_VERSION, STOP_KINDS, VEHICLE_KINDS, local_xy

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
# Only comparable OSM road classes participate; links inherit their parent class.
ROAD_CLASS = {
  "motorway": 0,
  "trunk": 1,
  "primary": 2,
  "secondary": 3,
  "tertiary": 4,
  "unclassified": 5,
  "residential": 5,
  "living_street": 6,
  "service": 7,
  "track": 8,
}
# Four cells of padding give at least 291 m east-west over the target states.
PADDING = range(-4, 5)
BATCH_SIZE = 8192
CARDINALS = {name: index * 22.5 for index, name in enumerate("N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split())} | {
  "north": 0.0,
  "east": 90.0,
  "south": 180.0,
  "west": 270.0,
}
SIGNAL_TYPES = {
  "signal": "signal",
  "traffic_lights": "signal",
  "secondary": "signal",
  "blinker": "flashing",
  "blink_mode": "flashing",
  "stop": "flashing",
  "ramp_meter": "ramp_meter",
  "level_crossing": "level_crossing",
  "emergency": "emergency",
  "pedestrian_crossing": "signalized_crossing",
  "cyclist_crossing": "signalized_crossing",
  "hawk": "signalized_crossing",
}

COMMON_SCHEMA = """
CREATE TABLE way(id INTEGER PRIMARY KEY, highway TEXT NOT NULL, name TEXT NOT NULL, ref TEXT NOT NULL, directions INTEGER NOT NULL);
CREATE TABLE control(id INTEGER PRIMARY KEY, lat INTEGER NOT NULL, lon INTEGER NOT NULL, kind TEXT NOT NULL,
                     direction TEXT NOT NULL, direction_way INTEGER, tags TEXT NOT NULL, duplicate_of INTEGER, tag_bearing REAL);
CREATE TABLE control_way(control INTEGER NOT NULL, way INTEGER NOT NULL, PRIMARY KEY (control, way)) WITHOUT ROWID;
CREATE TABLE bounds(min_lon INTEGER NOT NULL, max_lon INTEGER NOT NULL, min_lat INTEGER NOT NULL, max_lat INTEGER NOT NULL);
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""
EXTRACTION_SCHEMA = (
  COMMON_SCHEMA + JUNCTION_SCHEMA + EXTRACTION_EVIDENCE_SCHEMA
  + """
CREATE TABLE edge(id INTEGER PRIMARY KEY, way INTEGER NOT NULL, a INTEGER NOT NULL, b INTEGER NOT NULL,
                  ax INTEGER NOT NULL, ay INTEGER NOT NULL, bx INTEGER NOT NULL, by INTEGER NOT NULL, directions INTEGER NOT NULL);
CREATE VIRTUAL TABLE edge_index USING rtree_i32(id, min_lon, max_lon, min_lat, max_lat);
CREATE TABLE tokens(way INTEGER PRIMARY KEY, name_token INTEGER NOT NULL, ref_token INTEGER NOT NULL);
CREATE TABLE coverage(x INTEGER NOT NULL, y INTEGER NOT NULL, bits BLOB NOT NULL, PRIMARY KEY(x, y)) WITHOUT ROWID;
"""
)
LOOKUP_SCHEMA = (
  COMMON_SCHEMA + JUNCTION_SCHEMA
  + """
CREATE TABLE tile(x INTEGER NOT NULL, y INTEGER NOT NULL, data BLOB NOT NULL, PRIMARY KEY(x, y)) WITHOUT ROWID;
CREATE TABLE coverage(x INTEGER NOT NULL, y INTEGER NOT NULL, bits BLOB NOT NULL, PRIMARY KEY(x, y)) WITHOUT ROWID;
"""
)
INDEXES = """
CREATE INDEX edge_way ON edge(way, id);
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
    return SIGNAL_TYPES.get(tags.get("traffic_signals", "signal"), "other_signal")
  if highway == "crossing" and (tags.get("crossing") == "traffic_signals" or tags.get("crossing:signals") == "yes"):
    if tags.get("motor_vehicle", tags.get("vehicle")) == "no" or tags.get("crossing:signals") == "no":
      return "pedestrian_or_cycle_signal"
    return "signalized_crossing"
  return "give_way" if highway == "give_way" else None


class _Controls(osmium.SimpleHandler):
  def __init__(self, bounds: tuple[float, float, float, float] | None = None) -> None:
    super().__init__()
    self.bounds = bounds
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
    if self.bounds and not in_bounds(lon / E7, lat / E7, self.bounds):
      return
    self.points[node.id] = lat, lon, kind, tags
    if kind in VEHICLE_KINDS:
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
    # Every road cell of the extract, as a bit per cell in COVERAGE_BLOCK-square blocks.
    # Retained geometry plus these bits lets the lookup prove coverage along the full travel horizon.
    self.coverage: dict[tuple[int, int], int] = defaultdict(int)

  def way(self, way: osmium.osm.Way) -> None:
    highway = way.tags.get("highway")
    if highway not in ROAD_TYPES or way.tags.get("area") == "yes":
      return
    access = way.tags.get("motorcar", way.tags.get("motor_vehicle", way.tags.get("vehicle", way.tags.get("access"))))
    directions = _road_directions(way.tags, highway)
    if access == "no" or not directions:
      return
    if self.controls.bounds and not any(n.location.valid() and in_bounds(n.lon, n.lat, self.controls.bounds) for n in way.nodes):
      return
    first_edge = len(self.edges)
    for a, b in pairwise(way.nodes):
      if not a.location.valid() or not b.location.valid():
        continue
      ax, ay, bx, by = a.location.x, a.location.y, b.location.x, b.location.y
      if (ax, ay) == (bx, by):
        continue
      self._cover(ax, ay, bx, by)
      self.edges.append((way.id, a.ref, b.ref, ax, ay, bx, by, directions))
      for node in (a.ref, b.ref):
        if node in self.controls.points:
          self.control_ways[node].add(way.id)
    if len(self.edges) > first_edge:
      name = (way.tags.get("name") or "").strip().casefold()
      ref = (way.tags.get("ref") or "").strip().casefold()
      self.ways.append((way.id, highway, name, ref, directions))
      complete = all(n.location.valid() and (not self.controls.bounds or in_bounds(n.lon, n.lat, self.controls.bounds)) for n in way.nodes)
      self.db.execute("INSERT INTO junction_way VALUES (?, 0, ?, ?, ?)",
                      (way.id, directions, complete, way.tags.get("junction") in ("roundabout", "circular")))
    if len(self.edges) >= BATCH_SIZE:
      self.flush()

  def _cover(self, ax: int, ay: int, bx: int, by: int) -> None:
    xa, xb = sorted((ax // CELL, bx // CELL))
    ya, yb = sorted((ay // CELL, by // CELL))
    for x in range(xa, xb + 1):
      bx_, ox = divmod(x, COVERAGE_BLOCK)
      for y in range(ya, yb + 1):
        by_, oy = divmod(y, COVERAGE_BLOCK)
        self.coverage[(bx_, by_)] |= 1 << (oy * COVERAGE_BLOCK + ox)

  def flush(self) -> None:
    self.db.executemany("INSERT INTO way VALUES (?, ?, ?, ?, ?)", self.ways)
    self.db.executemany(
      "INSERT INTO tokens VALUES (?, ?, ?)",
      ((way, self.tokens.setdefault(name, len(self.tokens)), self.tokens.setdefault(ref, len(self.tokens))) for way, _, name, ref, _ in self.ways),
    )
    self.db.executemany("INSERT INTO edge(way, a, b, ax, ay, bx, by, directions) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", self.edges)
    self.ways.clear()
    self.edges.clear()


class Leg(NamedTuple):
  way: int
  node: int
  length: float
  forward: bool
  highway: str
  name: str
  ref: str


def _legs(db: sqlite3.Connection, node: int) -> list[Leg]:
  result = []
  rows = db.execute(
    """SELECT e.way, e.a, e.b, e.ax, e.ay, e.bx, e.by, w.highway, w.name, w.ref
       FROM edge e JOIN way w ON w.id = e.way WHERE e.a = ? OR e.b = ?""",
    (node, node),
  )
  for way, a, b, ax, ay, bx, by, highway, name, ref in rows:
    length = math.hypot(*local_xy(bx / E7, by / E7, ax / E7, ay / E7))
    result.append(Leg(way, b if a == node else a, length, a == node, highway, name, ref))
  return result


def _junction(db: sqlite3.Connection, origin: int, leg: Leg, limit: float = 55) -> tuple[float, int | None]:
  previous = origin
  visited = {origin}
  toward, distance = leg.node, leg.length
  while distance <= limit and toward not in visited:
    visited.add(toward)
    legs = _legs(db, toward)
    ordinary = {candidate.node for candidate in legs if candidate.highway != "service"}
    if len(ordinary) >= 3:
      return distance, toward
    continuing = [
      candidate
      for candidate in legs
      if candidate.node != previous
      and (
        candidate.way == leg.way
        or (
          len(ordinary) == 2
          and candidate.highway != "service"
          and leg.highway != "service"
          and ((leg.name and candidate.name == leg.name) or (leg.ref and candidate.ref == leg.ref))
        )
      )
    ]
    if len(continuing) != 1:
      break
    leg = continuing[0]
    previous, toward = toward, leg.node
    distance += leg.length
  return math.inf, None


def _compass_bearing(value: str) -> float | None:
  bearing = CARDINALS.get(value.upper(), CARDINALS.get(value))
  if bearing is None:
    try:
      bearing = float(value.removesuffix("°"))
    except ValueError:
      return None
  return bearing if 0 <= bearing <= 360 else None


def _direction_tags(tags: dict[str, str]) -> set[str]:
  direction_key = "stop:direction" if tags["highway"] == "stop" else "traffic_signals:direction"
  return {tags[key].strip().casefold() for key in ("direction", direction_key) if key in tags}


def _tag_bearing(tags: dict[str, str]) -> float | None:
  bearings = {_compass_bearing(value) for value in _direction_tags(tags)} - {None}
  return next(iter(bearings)) if len(bearings) == 1 else None


def _direction(db: sqlite3.Connection, node: int, kind: str, tags: dict[str, str], ways: set[int]) -> tuple[str, int | None]:
  tagged = _direction_tags(tags)
  explicit = {value for value in tagged if _compass_bearing(value) is None}
  has_compass = explicit != tagged
  way = next(iter(ways)) if len(ways) == 1 else None
  legs = _legs(db, node)
  at_junction = len({leg.node for leg in legs}) >= 3
  road_junction = len({leg.node for leg in legs if leg.highway != "service"}) >= 3
  # A unique terminating road identifies an arrival, not a stop for through traffic.
  ordinary = [leg for leg in legs if leg.highway != "service"]
  terminating = [leg for leg in ordinary if sum(other.way == leg.way for other in ordinary) == 1]
  if road_junction and kind == "stop" and len(terminating) == 1:
    arrival = terminating[0]
    arrival_class = ROAD_CLASS.get(arrival.highway.removesuffix("_link"))
    if arrival_class is not None and any(
      leg.way != arrival.way and (through_class := ROAD_CLASS.get(leg.highway.removesuffix("_link"))) is not None and arrival_class < through_class
      for leg in ordinary
    ):
      return "unknown", None
    direction = "backward" if arrival.forward else "forward"
    (legal,) = db.execute("SELECT directions FROM way WHERE id = ?", (arrival.way,)).fetchone()
    if legal & (2 if arrival.forward else 1):
      # Compass conventions are ambiguous; only topology and non-compass tags decide.
      if not explicit or explicit == {direction}:
        return "arrival_" + direction, arrival.way
    return "unknown", None
  if at_junction and tags.get("stop") == "minor":
    return "unknown", None
  if explicit == {"both"}:
    if at_junction and kind in STOP_KINDS and kind != "all_way_stop":
      return "unknown", None
    return "both", None
  if explicit in ({"forward"}, {"backward"}):
    direction = next(iter(explicit))
    # At a degree-two split the tag is unambiguous only if both way orders agree.
    split = len(legs) == 2 and len(ways) == 2 and legs[0].forward != legs[1].forward
    if way is not None or split:
      masks = [db.execute("SELECT directions FROM way WHERE id = ?", (ident,)).fetchone()[0] for ident in ways]
      if all(mask & (1 if direction == "forward" else 2) for mask in masks):
        return direction, way
    return "unknown", None
  if explicit or has_compass:
    return "unknown", None

  if kind == "signalized_crossing" or (kind == "signal" and road_junction) or (kind == "all_way_stop" and at_junction):
    return "both", None
  if (
    all(directions != 3 for (directions,) in db.execute("SELECT w.directions FROM control_way c JOIN way w ON w.id = c.way WHERE c.control = ?", (node,)))
    and not at_junction
  ):
    return "oneway", None
  if way is not None and len(legs) == 2 and not at_junction:
    distances = sorted((_junction(db, node, leg)[0], leg.forward) for leg in legs)
    if distances[0][0] + 15 < distances[1][0]:
      return ("inferred_forward" if distances[0][1] else "inferred_backward"), way
  return "unknown", None


def _deduplicate_crossings(db: sqlite3.Connection) -> None:
  for (node,) in db.execute("SELECT id FROM control WHERE kind = 'signalized_crossing' AND direction = 'both'"):
    # The crossing must be on the same continuous corridor as one junction-centre signal.
    junctions = {junction for leg in _legs(db, node) if (junction := _junction(db, node, leg, limit=15)[1]) is not None}
    if len(junctions) == 1:
      junction = junctions.pop()
      if db.execute("SELECT 1 FROM control WHERE id = ? AND kind = 'signal' AND direction = 'both'", (junction,)).fetchone():
        db.execute("UPDATE control SET duplicate_of = ? WHERE id = ?", (junction, node))


def in_bounds(lon: float, lat: float, bounds: tuple[float, float, float, float]) -> bool:
  west, south, east, north = bounds
  return west <= lon <= east and south <= lat <= north


def _compile(db: sqlite3.Connection, source: Path, location_index: str,
             bounds: tuple[float, float, float, float] | None = None, geometry: dict | None = None) -> set[tuple[int, int]]:
  # A 0.1-degree margin protects topology/control inference near the retained
  # window. Only interior coverage is published, never geometry-only padding.
  outer = None
  if bounds is not None:
    lon_margin = min(180., .1 / max(.0001, math.cos(math.radians(max(abs(bounds[1]), abs(bounds[3]))))))
    outer = (bounds[0] - lon_margin, bounds[1] - .1, bounds[2] + lon_margin, bounds[3] + .1)
  controls = _Controls(outer)
  controls.apply_file(str(source))
  roads = _Roads(db, controls)
  roads.apply_file(str(source), locations=True, idx=location_index)
  roads.flush()
  db.executemany("INSERT INTO coverage VALUES (?, ?, ?)",
                 ((x, y, bits.to_bytes((COVERAGE_BLOCK * COVERAGE_BLOCK + 7) // 8, "little")) for (x, y), bits in roads.coverage.items()))
  db.executescript(INDEXES)
  db.executemany("INSERT INTO control_way VALUES (?, ?)", ((node, way) for node, ways in roads.control_ways.items() for way in ways))
  for node, (lat, lon, kind, tags) in controls.points.items():
    ways = roads.control_ways[node]
    if kind in VEHICLE_KINDS and not ways:
      kind = "off_road_" + kind
    direction, direction_way = _direction(db, node, kind, tags, ways) if kind in VEHICLE_KINDS else ("unknown", None)
    db.execute(
      "INSERT INTO control VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)",
      (node, lat, lon, kind, direction, direction_way, json.dumps(tags, separators=(",", ":")), _tag_bearing(tags)),
    )
  _deduplicate_crossings(db)
  compile_junctions(db, _tag_bearing)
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
  # Keep travel geometry away from controls too: absence of retained geometry cannot prove CLEAR.
  cells = set(controls.cells)
  for (bx, by), bits in roads.coverage.items():
    for bit in range(COVERAGE_BLOCK * COVERAGE_BLOCK):
      if bits >> bit & 1:
        cells.add((bx * COVERAGE_BLOCK + bit % COVERAGE_BLOCK, by * COVERAGE_BLOCK + bit // COVERAGE_BLOCK))
  if bounds is not None:
    # Clear coverage bits outside the window, including the outer inference margin.
    # Require the entire cell inside, so a partly retained cell cannot prove clear.
    def retained(x: int, y: int) -> bool:
      return in_bounds(x * CELL / E7, y * CELL / E7, bounds) and in_bounds((x + 1) * CELL / E7, (y + 1) * CELL / E7, bounds)

    cells = {(x, y) for x, y in cells if retained(x, y)}
    if geometry is not None:
      cells &= interior_cells(geometry, cells)
    db.execute('DELETE FROM coverage')
    clipped = defaultdict(int)
    for x, y in cells:
      (bx, ox), (by, oy) = divmod(x, COVERAGE_BLOCK), divmod(y, COVERAGE_BLOCK)
      original = roads.coverage.get((bx, by), 0)
      bit = 1 << (oy * COVERAGE_BLOCK + ox)
      clipped[(bx, by)] |= original & bit
    db.executemany('INSERT INTO coverage VALUES (?, ?, ?)',
                   ((x, y, bits.to_bytes(13, 'little')) for (x, y), bits in clipped.items() if bits))
    # Junction queries have no GPS/coverage argument: only complete interior ways
    # may prove priority. This also protects callers of the standalone PR39 API.
    for way, in db.execute('SELECT way FROM junction_way').fetchall():
      edges = db.execute('SELECT ax, ay, bx, by FROM edge WHERE way = ?', (way,))
      if any((x, y) not in cells
             for ax, ay, bx, by in edges
             for x in range(min(ax, bx) // CELL, max(ax, bx) // CELL + 1)
             for y in range(min(ay, by) // CELL, max(ay, by) // CELL + 1)):
        db.execute('UPDATE junction_way SET complete = 0 WHERE way = ?', (way,))
  return cells


def _pack(db: sqlite3.Connection, extraction: Path, cells: set[tuple[int, int]]) -> None:
  db.execute("ATTACH DATABASE ? AS extraction", (str(extraction),))
  classes = ','.join('?' for _ in QUERY_HIGHWAYS)
  db.execute(f"""INSERT INTO junction_way SELECT j.* FROM extraction.junction_way j JOIN extraction.way w ON w.id=j.way
                 WHERE w.highway IN ({classes})""", tuple(sorted(QUERY_HIGHWAYS)))
  db.executescript("""
    INSERT INTO junction SELECT * FROM extraction.junction;
    INSERT INTO way SELECT * FROM extraction.way;
    INSERT INTO control SELECT * FROM extraction.control;
    INSERT INTO control_way SELECT * FROM extraction.control_way;
    INSERT INTO bounds SELECT * FROM extraction.bounds;
    INSERT INTO metadata SELECT * FROM extraction.metadata;
    INSERT INTO metadata SELECT 'road_edges', count(*) FROM extraction.edge;
    INSERT INTO coverage SELECT * FROM extraction.coverage;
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
    tiles.append((x, y, zlib.compress(payload, level=3) if payload else b""))
    if len(tiles) >= BATCH_SIZE:
      db.executemany("INSERT INTO tile VALUES (?, ?, ?)", tiles)
      tiles.clear()
  db.executemany("INSERT INTO tile VALUES (?, ?, ?)", tiles)


def build(source: Path, output: Path, *, location_index: str = "flex_mem",
          bounds: tuple[float, float, float, float] | None = None, geometry: dict | None = None) -> None:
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
        cells = _compile(db, source, location_index, bounds, geometry)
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
