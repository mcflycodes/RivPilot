"""The compiler and lookup must prove the whole directed travel horizon."""
import sqlite3

from tools.rivpilot.osm.lookup import LookupStatus, CELL, COVERAGE_BLOCK
from tools.rivpilot.osm.tests.test_lookup import _build, _query


def test_compiler_retains_full_road_away_from_controls(tmp_path):
  nodes = {i + 1: (i * 50, 0, {"highway": "stop", "direction": "both"} if i == 2 else {}) for i in range(41)}
  db = _build(tmp_path, nodes, [(101, tuple(nodes), {})])
  assert _query(db, 1200, 0, 90, lookahead=600).status is LookupStatus.CLEAR_MAPPED_ROAD
  # Matching an extrapolation before the first edge cannot prove the gap to that edge.
  assert _query(db, -5, 0, 90, lookahead=60).status is LookupStatus.INCOMPLETE_ROAD


def test_horizon_inside_long_edge_checks_intermediate_coverage(tmp_path):
  nodes = {1: (0, 0, {}), 2: (100, 0, {"highway": "stop", "direction": "both"}), 3: (1200, 0, {})}
  db = _build(tmp_path, nodes, [(101, (1, 2, 3), {})])
  assert _query(db, 200, 0, 90, lookahead=700).status is LookupStatus.CLEAR_MAPPED_ROAD
  import zlib
  from tools.rivpilot.osm.lookup import EDGE_RECORD
  with sqlite3.connect(db) as conn:
    edges = [e for (data,) in conn.execute('SELECT data FROM tile WHERE length(data)>0') for e in EDGE_RECORD.iter_unpack(zlib.decompress(data))]
    edge = next(e for e in edges if e[2:4] == (2, 3))
    x, y = ((edge[4] + edge[6]) // 2) // CELL, edge[5] // CELL
    (bx, ox), (by, oy) = divmod(x, COVERAGE_BLOCK), divmod(y, COVERAGE_BLOCK)
    bits = int.from_bytes(conn.execute('SELECT bits FROM coverage WHERE x=? AND y=?', (bx, by)).fetchone()[0], 'little')
    bits &= ~(1 << (oy * COVERAGE_BLOCK + ox))
    conn.execute('UPDATE coverage SET bits=? WHERE x=? AND y=?', (bits.to_bytes(13, 'little'), bx, by))
  assert _query(db, 200, 0, 90, lookahead=700).status is LookupStatus.NO_COVERAGE
