"""Optional, indexed junction evidence. No road matching or driving policy lives here."""
from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass

JUNCTION_VERSION = "2"
JUNCTION_SCHEMA = """
CREATE TABLE junction_way(way INTEGER PRIMARY KEY, length REAL NOT NULL, directions INTEGER NOT NULL,
                          complete INTEGER NOT NULL, circular INTEGER NOT NULL);
CREATE TABLE junction(way INTEGER NOT NULL, along REAL NOT NULL, node INTEGER NOT NULL,
                      lat INTEGER NOT NULL, lon INTEGER NOT NULL, forward_priority INTEGER NOT NULL,
                      backward_priority INTEGER NOT NULL, forward_control INTEGER NOT NULL,
                      backward_control INTEGER NOT NULL, cross_roads TEXT NOT NULL,
                      PRIMARY KEY(way, along)) WITHOUT ROWID;
"""


@dataclass(frozen=True, slots=True)
class CrossApproach:
  way_id: int
  highway: str
  toward_forward: bool
  incoming: bool
  controlled: bool
  minor: bool  # excluded from positive priority evidence; its controls still veto


@dataclass(frozen=True, slots=True)
class Junction:
  node_id: int
  along_m: float
  lat: float
  lon: float
  distance_m: float
  known_priority: bool
  has_control: bool
  cross_roads: tuple[CrossApproach, ...]


@dataclass(frozen=True, slots=True)
class JunctionResult:
  # False includes legacy maps, invalid positions/directions, incomplete geometry,
  # circular ways, and a horizon beyond the current way. Empty is not CLEAR.
  complete: bool = False
  junctions: tuple[Junction, ...] = ()
  covered_m: float = 0.0

  @property
  def clear(self) -> bool:
    return self.complete and all(j.known_priority and not j.has_control for j in self.junctions)


class JunctionIndex:
  def __init__(self, db: sqlite3.Connection):
    self.db = db
    self.available = False
    try:
      self._check_integrity()
    except (sqlite3.Error, ValueError, TypeError):
      pass  # malformed or incomplete extensions are unknown

  def _check_integrity(self) -> None:
    db = self.db
    version = db.execute("SELECT value FROM metadata WHERE key = 'junction_version'").fetchone()
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('junction', 'junction_way')")}
    if version != (JUNCTION_VERSION,) or len(tables) != 2:
      return
    expected = db.execute("SELECT value FROM metadata WHERE key = 'junction_count'").fetchone()
    # Once per connection, never per query. Detect truncated/omitted row sets.
    actual, = db.execute("SELECT count(*) FROM junction").fetchone()
    self.available = expected == (str(actual),)

  def ahead(self, way_id: int, along_m: float, forward: bool, distance_m: float) -> JunctionResult:
    """O(log N + K) indexed range, K returned junctions; caller supplies an unambiguous way position.

    Includes a junction exactly at the position or horizon. Does not wrap closed
    ways or guess a continuation at way boundaries. No full-way/per-frame scan.
    """
    if not self.available or type(forward) is not bool or not all(math.isfinite(x) for x in (along_m, distance_m)) or distance_m <= 0:
      return JunctionResult()
    row = self.db.execute("SELECT length, directions, complete, circular FROM junction_way WHERE way = ?", (way_id,)).fetchone()
    if row is None:
      return JunctionResult()
    length, directions, complete, circular = row
    if not complete or circular or not 0 <= along_m <= length or not directions & (1 if forward else 2):
      return JunctionResult()
    covered = min(distance_m, length - along_m if forward else along_m)
    lo, hi = (along_m, along_m + covered) if forward else (along_m - covered, along_m)
    order = "ASC" if forward else "DESC"
    rows = self.db.execute(f"SELECT * FROM junction WHERE way = ? AND along >= ? AND along <= ? ORDER BY along {order}", (way_id, lo - 1e-7, hi + 1e-7))
    junctions = []
    try:
      for _, along, node, lat, lon, fp, bp, fc, bc, cross in rows:
        decoded = json.loads(cross)
        if not isinstance(decoded, list) or (not decoded and (fp or bp)):
          return JunctionResult()
        approaches = []
        for record in decoded:
          if (not isinstance(record, list) or len(record) != 6 or type(record[0]) is not int or record[0] <= 0
              or not isinstance(record[1], str) or not record[1] or any(type(flag) is not bool for flag in record[2:])):
            return JunctionResult()
          approaches.append(CrossApproach(*record))
        junctions.append(Junction(node, along, lat / 1e7, lon / 1e7, abs(along - along_m), bool(fp if forward else bp),
                                  bool(fc if forward else bc), tuple(approaches)))
    except (sqlite3.Error, ValueError, TypeError):
      return JunctionResult()
    return JunctionResult(covered >= distance_m, tuple(junctions), covered)
