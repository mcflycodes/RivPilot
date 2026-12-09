"""Offline conservative junction compilation, separate from existing control direction inference."""
from __future__ import annotations

import json
import math
import sqlite3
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
APPROACH_M = 60.0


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


def compile_junctions(db: sqlite3.Connection) -> None:
  # Resolve degree once on the host, not via a graph query for every way node.
  classes = ','.join('?' for _ in CROSS_HIGHWAYS)
  junction_nodes = {node for node, in db.execute(f"""
    SELECT node FROM (
      SELECT e.a AS node, e.b AS neighbor FROM edge e JOIN way w ON w.id=e.way WHERE w.highway IN ({classes})
      UNION ALL
      SELECT e.b AS node, e.a AS neighbor FROM edge e JOIN way w ON w.id=e.way WHERE w.highway IN ({classes})
    ) GROUP BY node HAVING count(DISTINCT neighbor) >= 3
  """, (*sorted(CROSS_HIGHWAYS), *sorted(CROSS_HIGHWAYS)))}
  @lru_cache(maxsize=32768)
  def branches(node: int) -> tuple[Branch, ...]:
    rows = db.execute("""SELECT e.way, e.a, e.b, e.ax, e.ay, e.bx, e.by, e.directions, w.highway
                         FROM edge e JOIN way w ON w.id = e.way WHERE e.a = ? OR e.b = ?""", (node, node))
    return tuple(Branch(w, b if a == node else a, math.hypot(*local_xy(bx / E7, by / E7, ax / E7, ay / E7)),
                        a == node, d, h) for w, a, b, ax, ay, bx, by, d, h in rows)

  def ordinary(node: int) -> tuple[Branch, ...]:
    return tuple(b for b in branches(node) if b.highway in CROSS_HIGHWAYS)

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

  def evidence(junction: int, first: Branch) -> tuple[bool, tuple[tuple[int, str, bool | None], ...]]:
    """A direction-compatible stop/yield before the first upstream intersection.

    Untagged approach signs infer arrival only when this junction is uniquely
    nearer (15 m margin); shared-node signs never infer cross-road priority.
    """
    previous, node, distance, leg = junction, first.node, first.length, first
    seen = {junction}
    found: list[tuple[int, str, bool | None]] = []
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
        # A tag at another intersection may control that intersection, not ours.
        if not at_junction and direction is not False:
          keys = ("direction", "stop:direction", "give_way:direction", "traffic_signals:direction")
          inferred = not any(k in tags for k in keys) and other_junction_distance(node, previous, distance + 15) > distance + 15
          found.append((node, hw, True if direction is True or inferred else None))
          stopped |= hw in ("stop", "give_way") and (direction is True or inferred)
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
  def node_evidence(node: int) -> tuple[tuple[Branch, bool, tuple[tuple[int, str, bool | None], ...]], ...]:
    return tuple((b, *evidence(node, b)) for b in ordinary(node))

  circular = {w for w, in db.execute("SELECT way FROM junction_way WHERE circular = 1")}
  rows = db.execute("SELECT way, a, b, ax, ay, bx, by FROM edge ORDER BY way, id")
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
      signal = any(kind == "traffic_signals" for _, _, found in evidence_rows for _, kind, _ in found)
      priority = sum(b.way == way for b, _, _ in evidence_rows) <= 2 and bool(cross) and all(stopped for b, stopped, _ in cross if b.incoming)
      # No legal incoming cross branch is not positive priority evidence (diverges
      # and uncertain tagging remain unknown). Roundabouts require later policy.
      priority &= any(b.incoming for b, _, _ in cross) and way not in circular and all(b.way not in circular for b, _, _ in cross)
      own = [any(found for b, _, found in evidence_rows if b.way == way and b.incoming and (not b.outward_forward) == f)
             for f in (True, False)]
      fc, bc = (shared or signal or c for c in own)
      payload = [(b.way, b.highway, not b.outward_forward, b.incoming, any(e[2] is True for e in found), found) for b, stopped, found in cross]
      db.execute("INSERT INTO junction VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (way, position, node, y, x, priority and not fc, priority and not bc, fc, bc, json.dumps(payload, separators=(",", ":"))))
  db.execute("INSERT INTO metadata VALUES ('junction_version', ?)", (JUNCTION_VERSION,))
