"""A hand-built schema-6 control database for tests that must not depend on osmium: one straight east-west road with
one control, and the compiler's tile retention (tiles only within four cells of the control), so the road runs off
coverage in both directions."""
from __future__ import annotations

import math
import sqlite3
import zlib
from pathlib import Path

from tools.rivpilot.osm.lookup import CELL, COVERAGE_BLOCK, E7, EDGE_RECORD, METRES_PER_DEGREE, SCHEMA_VERSION

LAT, LON = 40.0, -105.0
LAT_SCALE = METRES_PER_DEGREE / E7
LON_SCALE = LAT_SCALE * math.cos(math.radians(LAT))
PADDING_CELLS = range(-4, 5)  # tools/rivpilot/osm/build.py PADDING


def position(east: float, north: float = 0.0) -> tuple[float, float]:
  return LAT + north / METRES_PER_DEGREE, LON + east / (METRES_PER_DEGREE * math.cos(math.radians(LAT)))


def _xy(east: float, north: float = 0.0) -> tuple[int, int]:
  return int(round(LON * E7 + east / LON_SCALE)), int(round(LAT * E7 + north / LAT_SCALE))


def build_road_db(path: Path, control_east: float = 100.0, kind: str = "stop", length: float = 1200.0, step: float = 50.0,
                  bounds_m: float = 5000.0, covered_to: float | None = None) -> Path:
  """A road from x = 0 to x = length with nodes every `step`, one two-way control at `control_east`, and `bounds`
  padded by `bounds_m` around it. The extract's coverage is the road's own cells up to `covered_to` (default: all of
  it); beyond that the road is treated as outside the extract, like a neighbouring state's."""
  nodes = [(i + 1, _xy(i * step)) for i in range(int(length / step) + 1)]
  edges = []
  for (a, (ax, ay)), (b, (bx, by)) in zip(nodes, nodes[1:], strict=False):
    edges.append((a, 1, a, b, ax, ay, bx, by, 3, 0, 0))
  control_node = next(n for n, (x, _) in nodes if abs((x - LON * E7) * LON_SCALE - control_east) < step / 2)
  cx, cy = dict(nodes)[control_node]
  keep = {(cx // CELL + dx, cy // CELL + dy) for dx in PADDING_CELLS for dy in PADDING_CELLS}
  tiles: dict[tuple[int, int], list] = {cell: [] for cell in keep}
  coverage: dict[tuple[int, int], int] = {}
  covered_to = length if covered_to is None else covered_to
  for e in edges:
    for x, y in ((e[4], e[5]), (e[6], e[7])):
      cell = (x // CELL, y // CELL)
      if cell in keep and e not in tiles[cell]:
        tiles[cell].append(e)
      if (x - LON * E7) * LON_SCALE <= covered_to:
        (bx, ox), (by, oy) = divmod(cell[0], COVERAGE_BLOCK), divmod(cell[1], COVERAGE_BLOCK)
        coverage[(bx, by)] = coverage.get((bx, by), 0) | 1 << (oy * COVERAGE_BLOCK + ox)
  with sqlite3.connect(path) as db:
    db.executescript("""
CREATE TABLE way(id INTEGER PRIMARY KEY, highway TEXT NOT NULL, name TEXT NOT NULL, ref TEXT NOT NULL, directions INTEGER NOT NULL);
CREATE TABLE control(id INTEGER PRIMARY KEY, lat INTEGER NOT NULL, lon INTEGER NOT NULL, kind TEXT NOT NULL,
                     direction TEXT NOT NULL, direction_way INTEGER, tags TEXT NOT NULL, duplicate_of INTEGER, tag_bearing REAL);
CREATE TABLE control_way(control INTEGER NOT NULL, way INTEGER NOT NULL, PRIMARY KEY (control, way)) WITHOUT ROWID;
CREATE TABLE bounds(min_lon INTEGER NOT NULL, max_lon INTEGER NOT NULL, min_lat INTEGER NOT NULL, max_lat INTEGER NOT NULL);
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE tile(x INTEGER NOT NULL, y INTEGER NOT NULL, data BLOB NOT NULL, PRIMARY KEY(x, y)) WITHOUT ROWID;
CREATE TABLE coverage(x INTEGER NOT NULL, y INTEGER NOT NULL, bits BLOB NOT NULL, PRIMARY KEY(x, y)) WITHOUT ROWID;
""" + f"PRAGMA user_version = {SCHEMA_VERSION};")
    db.executemany("INSERT INTO coverage VALUES (?, ?, ?)", ((x, y, bits.to_bytes(13, "little")) for (x, y), bits in coverage.items()))
    db.execute("INSERT INTO way VALUES (1, 'residential', '', '', 3)")
    db.execute("INSERT INTO control VALUES (?, ?, ?, ?, 'both', NULL, '{}', NULL, NULL)", (control_node, cy, cx, kind))
    db.execute("INSERT INTO control_way VALUES (?, 1)", (control_node,))
    (bx0, by0), (bx1, by1) = _xy(-bounds_m, -bounds_m), _xy(length + bounds_m, bounds_m)
    db.execute("INSERT INTO bounds VALUES (?, ?, ?, ?)", (bx0, bx1, by0, by1))
    db.execute("INSERT INTO metadata VALUES ('source', 'test')")
    for (x, y), es in tiles.items():
      data = b"".join(EDGE_RECORD.pack(*e) for e in es)
      db.execute("INSERT INTO tile VALUES (?, ?, ?)", (x, y, zlib.compress(data) if data else b""))
  return path
