"""Measure lookup time and peak RSS on deterministic public-map approach positions."""

from __future__ import annotations

import argparse
import math
import os
import random
import resource
import sqlite3
import statistics
from contextlib import ExitStack, closing
from pathlib import Path
from time import perf_counter_ns

from .lookup import CELL, E7, ControlMap, local_xy, lookup_across

Query = tuple[int, float, float, float, float]


def _queries(paths: list[Path], sample_size: int) -> list[Query]:
  random_source = random.Random(31415)
  queries = []
  for index, path in enumerate(paths):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db, ControlMap(path) as controls:
      # Uniformly sample by OSM node ID order, then shuffle to exercise tile cache misses.
      sites = db.execute("SELECT id, lat, lon FROM control WHERE kind IN ('signal', 'stop', 'all_way_stop') ORDER BY id").fetchall()
      selected = random_source.sample(sites, min(len(sites), sample_size))
      for node, lat, lon in selected:
        edges = controls._tile(lon // CELL, lat // CELL).adjacent.get(node, [])
        for edge in edges:
          if edge.b == node and edge.directions & 1:
            sx, sy = edge.ax, edge.ay
          elif edge.a == node and edge.directions & 2:
            sx, sy = edge.bx, edge.by
          else:
            continue
          dx, dy = local_xy(lon / E7, lat / E7, sx / E7, sy / E7)
          distance = math.hypot(dx, dy)
          if distance >= 4:
            fraction = min(0.65, 55 / distance)
            queries.append((index, (lat + fraction * (sy - lat)) / E7, (lon + fraction * (sx - lon)) / E7, math.degrees(math.atan2(dx, dy)) % 360, 13.0))
            break
  random_source.shuffle(queries)
  return queries


def _measure(maps: list[ControlMap], queries: list[Query]) -> tuple[list[int], int]:
  latencies = []
  hits = 0
  for _, lat, lon, heading, mps in queries:
    start = perf_counter_ns()
    result = lookup_across(maps, lat, lon, heading, mps)
    latencies.append(perf_counter_ns() - start)
    hits += result.control is not None
  return latencies, hits


def _summarize(label: str, times: list[int], hits: int) -> str:
  p95 = sorted(times)[math.ceil(0.95 * len(times)) - 1]
  return f"{label} | {len(times)} | {hits} | {statistics.median(times) / 1e6:.3f} | " + f"{p95 / 1e6:.3f} | {max(times) / 1e6:.3f}"


def _rss_mib() -> float:
  resident_pages = int(Path("/proc/self/statm").read_text().split()[1])
  return resident_pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)


def benchmark(paths: list[Path], per_state: int) -> None:
  queries = _queries(paths, per_state)
  if not queries:
    raise ValueError("No public-map approach positions could be sampled")
  baseline = _rss_mib()
  with ExitStack() as stack:
    maps = [stack.enter_context(ControlMap(path)) for path in paths]
    varied, varied_hits = _measure(maps, queries)
    repeated = [query for query in queries if query[0] == 0][:24] or queries[:24]
    _measure(maps, repeated)
    warm, warm_hits = _measure(maps, repeated * 50)
    resident = _rss_mib()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
  print("Workload | Queries | Returned controls | Median ms | p95 ms | Max ms")
  print("---|---:|---:|---:|---:|---:")
  print(_summarize("Shuffled approaches across states", varied, varied_hits))
  print(_summarize("Repeated local approaches", warm, warm_hits))
  print(f"\nLinux process RSS {baseline:.1f} MiB before opening the query connections and {resident:.1f} MiB after querying.")
  print(f"Peak RSS {peak / 1024:.1f} MiB, including sample setup.")


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("databases", nargs="+", type=Path)
  parser.add_argument("--per-state", type=int, default=750, help="Number of candidate approach sites to sample per database")
  args = parser.parse_args()
  if args.per_state < 1:
    parser.error("--per-state must be positive")
  benchmark(args.databases, args.per_state)


if __name__ == "__main__":
  main()
