"""Offline conservative junction compilation, separate from existing control direction inference."""
from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable
from functools import lru_cache
from itertools import groupby
from typing import NamedTuple

from .junctions import JUNCTION_VERSION
from .lookup import E7, local_xy

# Deliberately excludes service (including driveway/parking_aisle), track, road,
# busway and all non-motor roads. Links are real branches, never name-collapsed.
CROSS_HIGHWAYS = frozenset({
  "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
  "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
})
QUERY_HIGHWAYS = frozenset({"primary", "trunk", "secondary", "primary_link", "trunk_link", "secondary_link"})
APPROACH_M = 60.0
EXTRACTION_EVIDENCE_SCHEMA = """
CREATE TABLE junction_evidence(junction INTEGER NOT NULL, way INTEGER NOT NULL, toward_forward INTEGER NOT NULL,
                               control INTEGER NOT NULL, kind TEXT NOT NULL, applies INTEGER, tag_bearing REAL,
                               PRIMARY KEY(junction, way, toward_forward, control)) WITHOUT ROWID;
"""


class ControlEvidence(NamedTuple):
  node: int
  kind: str
  applies: bool | None
  tag_bearing: float | None


class Branch(NamedTuple):
  way: int
  node: int
  length: float
  outward_forward: bool
  directions: int
  highway: str

  @property
  def incoming(self) -> bool:
    return bool(self.directions & (2 if self.outward_forward else 1))


def compile_junctions(db: sqlite3.Connection, tag_bearing: Callable[[dict[str, str]], float | None]) -> None:
  # All retained motor-road branches establish topology. Class exclusions must
  # never erase their controls, and minor branches remain visible for phase 2.
  junction_nodes = {node for node, in db.execute("""
    SELECT node FROM (
      SELECT a AS node, b AS neighbor FROM edge
      UNION ALL
      SELECT b AS node, a AS neighbor FROM edge
    ) GROUP BY node HAVING count(DISTINCT neighbor) >= 3
  """)}

  @lru_cache(maxsize=32768)
  def branches(node: int) -> tuple[Branch, ...]:
    rows = db.execute("""SELECT e.way, e.a, e.b, e.ax, e.ay, e.bx, e.by, e.directions, w.highway
                         FROM edge e JOIN way w ON w.id = e.way WHERE e.a = ? OR e.b = ?""", (node, node))
    return tuple(Branch(w, b if a == node else a, math.hypot(*local_xy(bx / E7, by / E7, ax / E7, ay / E7)),
                        a == node, d, h) for w, a, b, ax, ay, bx, by, d, h in rows)

  def is_junction(node: int) -> bool:
    return node in junction_nodes

  @lru_cache(maxsize=8192)
  def control(node: int) -> dict[str, str]:
    row = db.execute("SELECT tags FROM control WHERE id = ?", (node,)).fetchone()
    return json.loads(row[0]) if row else {}

  def applies(tags: dict[str, str], toward_forward: bool) -> bool | None:
    kind = tags.get("highway")
    specific = {"stop": "stop:direction", "give_way": "give_way:direction", "traffic_signals": "traffic_signals:direction"}.get(kind, "")
    values = {tags[k].strip().lower() for k in ("direction", specific) if k in tags}
    if not values:
      return None
    if values == {"both"}:
      return True
    if values in ({"forward"}, {"backward"}):
      return values == ({"forward"} if toward_forward else {"backward"})
    return None  # conflicting/compass/unsupported tags never prove priority

  def other_junction_distance(origin: int, previous: int, limit: float) -> float:
    distance = 0.0
    seen = {previous}
    while origin not in seen and distance <= limit:
      seen.add(origin)
      if is_junction(origin):
        return distance
      onward = [b for b in branches(origin) if b.node != previous]
      if not onward:
        return math.inf
      if len(onward) != 1:
        return 0.0  # uncertain branch, not proof that no other junction exists
      b = onward[0]
      previous, origin = origin, b.node
      distance += b.length
    return math.inf if distance > limit else 0.0

  def evidence(junction: int, first: Branch) -> tuple[bool, tuple[ControlEvidence, ...]]:
    """A direction-compatible stop/yield before the first upstream intersection.

    Untagged approach signs infer arrival only when this junction is uniquely
    nearer (15 m margin); shared-node signs never infer cross-road priority.
    """
    previous, node, distance, leg = junction, first.node, first.length, first
    seen = {junction}
    found: list[ControlEvidence] = []
    stopped = False
    while distance <= APPROACH_M and node not in seen and leg.incoming:
      seen.add(node)
      tags = control(node)
      hw = tags.get("highway")
      at_junction = is_junction(node)
      if hw in ("stop", "give_way", "traffic_signals"):
        direction = applies(tags, not leg.outward_forward)
        attached = branches(node)
        oriented = len({b.way for b in attached}) == 1 or (
          len(attached) == 2 and attached[0].outward_forward != attached[1].outward_forward)
        if not oriented:
          direction = None
        # A sign at another intersection cannot prove our priority. Preserve it
        # as possible control evidence before ending the approach search.
        all_way = hw == "stop" and tags.get("stop") == "all"
        if at_junction:
          found.append(ControlEvidence(node, "all_way_stop" if all_way else hw, None, tag_bearing(tags)))
        if not at_junction and (direction is not False or all_way):
          keys = ("direction", "stop:direction", "give_way:direction", "traffic_signals:direction")
          inferred = not any(k in tags for k in keys) and other_junction_distance(node, previous, distance + 15) > distance + 15
          found.append(ControlEvidence(node, "all_way_stop" if all_way else hw,
                                       True if direction is True or inferred else direction, tag_bearing(tags)))
          stopped |= hw in ("stop", "give_way") and not all_way and (direction is True or inferred)
      if at_junction:
        break
      onward = [b for b in branches(node) if b.node != previous]
      if len(onward) != 1:
        break
      leg = onward[0]
      previous, node = node, leg.node
      distance += leg.length
    return stopped, tuple(found)

  @lru_cache(maxsize=32768)
  def node_evidence(node: int) -> tuple[tuple[Branch, bool, tuple[ControlEvidence, ...]], ...]:
    rows = tuple((b, *evidence(node, b)) for b in branches(node))
    db.executemany("INSERT OR IGNORE INTO junction_evidence VALUES (?, ?, ?, ?, ?, ?, ?)",
                   ((node, b.way, not b.outward_forward, e.node, e.kind, e.applies, e.tag_bearing) for b, _, found in rows for e in found))
    return rows

  circular = {w for w, in db.execute("SELECT way FROM junction_way WHERE circular = 1")}
  classes = ','.join('?' for _ in QUERY_HIGHWAYS)
  rows = db.execute(f"""SELECT e.way, a, b, ax, ay, bx, by FROM edge e JOIN way w ON w.id=e.way
                        WHERE w.highway IN ({classes}) ORDER BY e.way, e.id""", tuple(sorted(QUERY_HIGHWAYS)))
  for way, edges in groupby(rows, key=lambda r: r[0]):
    along = 0.0
    positions = []
    last = None
    for _, a, b, ax, ay, bx, by in edges:
      if last is None:
        positions.append((a, ax, ay, 0.0))
      elif a != last:
        db.execute("UPDATE junction_way SET complete = 0 WHERE way = ?", (way,))
      along += math.hypot(*local_xy(bx / E7, by / E7, ax / E7, ay / E7))
      positions.append((b, bx, by, along))
      last = b
    db.execute("UPDATE junction_way SET length = ? WHERE way = ?", (along, way))
    for node, x, y, position in positions:
      if not is_junction(node):
        continue
      evidence_rows = node_evidence(node)
      cross = [(b, stopped, found) for b, stopped, found in evidence_rows if b.way != way]
      shared = control(node).get("highway") in ("stop", "give_way", "traffic_signals")
      global_control = any(e.kind in ("traffic_signals", "all_way_stop") for _, _, found in evidence_rows for e in found)
      minor_control = any(found for b, _, found in cross if b.highway not in CROSS_HIGHWAYS)
      major_cross = [(b, stopped) for b, stopped, _ in cross if b.highway in CROSS_HIGHWAYS]
      priority = sum(b.way == way for b, _, _ in evidence_rows) <= 2 and bool(major_cross) and all(s for b, s in major_cross if b.incoming)
      # No legal incoming cross branch is not positive priority evidence (diverges
      # and uncertain tagging remain unknown). Roundabouts require later policy.
      priority &= any(b.incoming for b, _ in major_cross) and way not in circular and all(b.way not in circular for b, _, _ in cross)
      own = [any(found for b, _, found in evidence_rows if b.way == way and b.incoming and (not b.outward_forward) == f)
             for f in (True, False)]
      fc, bc = (shared or global_control or minor_control or c for c in own)
      payload = [(b.way, b.highway, not b.outward_forward, b.incoming, any(e.applies is True for e in found), b.highway not in CROSS_HIGHWAYS)
                 for b, _, found in cross]
      db.execute("INSERT INTO junction VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (way, position, node, y, x, priority and not fc, priority and not bc, fc, bc, json.dumps(payload, separators=(",", ":"))))
  db.execute("INSERT INTO metadata VALUES ('junction_version', ?)", (JUNCTION_VERSION,))
  db.execute("INSERT INTO metadata SELECT 'junction_count', count(*) FROM junction")
