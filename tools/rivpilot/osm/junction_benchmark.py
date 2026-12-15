"""Reproducible host benchmark of the optional junction range API (no GPS or private routes)."""
from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import statistics
import time
from pathlib import Path

from .lookup import ControlMap


def benchmark(path: Path, repeats: int = 10000) -> dict:
  with sqlite3.connect(path) as db:
    # Size accounting is exact occupied SQLite pages, independent of free space.
    sizes = dict(db.execute('SELECT name, sum(pgsize) FROM dbstat GROUP BY name'))
    ways = db.execute('SELECT way, length, directions FROM junction_way WHERE complete=1 AND circular=0 ORDER BY way').fetchall()
    counts = {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('junction', 'junction_way')}
  if not ways:
    raise ValueError('No complete ways to benchmark')
  queries = []
  stride = max(1, len(ways) // min(repeats, len(ways)))
  for way, length, directions in ways[::stride][:repeats]:
    forward = bool(directions & 1)
    queries.append((way, 0.0 if forward else length, forward, min(length, 1000.0)))
  times, returned = [], []
  with ControlMap(path) as m:
    start = time.perf_counter_ns()
    m.next_junctions(*queries[0])  # includes the one-time row-count integrity check
    first_query_us = (time.perf_counter_ns() - start) / 1000
    for i in range(repeats):
      q = queries[i % len(queries)]
      start = time.perf_counter_ns()
      result = m.next_junctions(*q)
      times.append((time.perf_counter_ns() - start) / 1000)
      returned.append(len(result.junctions))
  times.sort()
  added = sum(sizes.get(t, 0) for t in ('junction', 'junction_way'))
  return {'host_arch': platform.machine(), 'queries': repeats, 'distinct_queries': len(queries),
          'file_bytes': path.stat().st_size, 'extension_table_bytes': added, 'counts': counts, 'first_query_us': first_query_us,
          'microseconds': {'median': statistics.median(times), 'p95': times[int(.95 * len(times))],
                           'p99': times[int(.99 * len(times))], 'max': max(times)},
          'max_junctions_returned': max(returned), 'mean_junctions_returned': statistics.mean(returned),
          'assumptions': 'Reused connection, 2 MiB SQLite cache, host page cache; not an ARM/device measurement.'}


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('database', type=Path)
  parser.add_argument('--repeats', type=int, default=10000)
  args = parser.parse_args()
  if args.repeats <= 0:
    parser.error('--repeats must be positive')
  print(json.dumps(benchmark(args.database, args.repeats), indent=2))


if __name__ == '__main__':
  main()
