"""Conservative raster coverage of an OSM extract polygon (no geometry dependency)."""
from bisect import bisect_right
from collections import defaultdict
import math

from tools.rivpilot.osm.lookup import CELL, E7


def interior_cells(geometry: dict, cells: set[tuple[int, int]]) -> set[tuple[int, int]]:
  """Keep cells wholly inside the polygon; reject every cell touching any boundary.

  Scan lines avoid a point-in-polygon walk per cell. Boundary edge bounding boxes
  deliberately over-exclude diagonal corners. Date-line edges are conservative:
  a long crossing edge excludes its entire longitude span rather than inventing
  topology where the existing planar road compiler cannot establish it.
  """
  polygons = geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [geometry['coordinates']]
  rows = defaultdict(list)
  for x, y in cells:
    rows[y].append(x)
  scale = E7 / CELL
  scaled = [[[(float(x) * scale, float(y) * scale) for x, y, *_ in ring] for ring in poly] for poly in polygons]
  result = set()
  for y, xs in rows.items():
    crossings = []
    boundary = []
    for poly in scaled:
      rings = []
      for ring in poly:
        cuts = []
        for (ax, ay), (bx, by) in zip(ring, ring[1:], strict=False):
          if min(ay, by) <= y + 1 and max(ay, by) >= y:
            boundary.append((math.floor(min(ax, bx)) - 1, math.floor(max(ax, bx))))
          if (ay > y + .5) != (by > y + .5):
            cuts.append(ax + (bx - ax) * (y + .5 - ay) / (by - ay))
        rings.append(sorted(cuts))
      crossings.append(rings)
    for x in xs:
      if any(lo <= x <= hi for lo, hi in boundary):
        continue
      if any(bisect_right(rings[0], x + .5) % 2 and not any(bisect_right(hole, x + .5) % 2 for hole in rings[1:]) for rings in crossings):
        result.add((x, y))
  return result
