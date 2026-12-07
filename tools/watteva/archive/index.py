#!/usr/bin/env python3
import argparse
import bz2
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any, TypedDict

import capnp
import zstandard

from common import CAMERAS, DEFAULT_ARCHIVE, LOGS, REFERENCES, SEGMENT

NANOSECONDS = 1_000_000_000
EARLIEST_START = datetime(2016, 1, 1, tzinfo=UTC)


class SegmentEntry(TypedDict):
  number: int
  files: list[str]


class RouteEntry(TypedDict):
  route: str
  start_utc: str | None
  start_clock_suspect: bool | None
  duration_seconds: float | None
  duration_complete: bool | None
  segment_count: int
  missing_segments_through_last: list[int]
  reference: str | None
  segments: list[SegmentEntry]


class ArchiveIndex(TypedDict):
  route_count: int
  segment_count: int
  routes: list[RouteEntry]
  reference_routes_absent_from_archive: dict[str, str]


@cache
def event_schema() -> Any:
  repo = Path(__file__).resolve().parents[3]
  return capnp.load(str(repo / "openpilot/cereal/log.capnp"), imports=[str(repo / "opendbc_repo/opendbc/car")]).Event


def log_bytes(path: Path) -> bytes:
  if path.suffix not in (".bz2", ".zst"):
    return path.read_bytes()
  new_decoder = bz2.BZ2Decompressor if path.suffix == ".bz2" else zstandard.ZstdDecompressor().decompressobj
  decoder = new_decoder()
  data = bytearray()
  with path.open("rb") as source:
    while chunk := source.read(8192):
      while chunk:
        if decoder.eof:
          decoder = new_decoder()
        try:
          data.extend(decoder.decompress(chunk))
        except (OSError, zstandard.ZstdError):
          if not data:
            raise
          return bytes(data)
        chunk = decoder.unused_data
  return bytes(data)


def log_timing(path: Path) -> tuple[int, float, bool]:
  # Loggerd copies the same route init event to each segment's two logs.
  events = iter(event_schema().read_multiple_bytes(log_bytes(path)))
  init = next(events, None)
  if init is None or init.which() != "initData":
    raise ValueError("missing route init timestamp")
  end = init.logMonoTime
  try:
    for event in events:
      if event.which() == "sentinel" and event.sentinel.type == "endOfRoute":
        return init.initData.wallTimeNanos, (event.logMonoTime - init.logMonoTime) / NANOSECONDS, True
      end = max(end, event.logMonoTime)
  except capnp.KjException:
    if end == init.logMonoTime:
      raise
    print(f"Using readable log prefix from {path.name} in {path.parent.name}", file=sys.stderr)
  return init.initData.wallTimeNanos, (end - init.logMonoTime) / NANOSECONDS, False


def build_index(archive: Path) -> ArchiveIndex:
  routes: dict[str, dict[int, list[str]]] = defaultdict(dict)
  for folder in (archive / "realdata").iterdir():
    match = SEGMENT.fullmatch(folder.name)
    if match and folder.is_dir():
      files = sorted(file.name for file in folder.iterdir() if file.name in LOGS | CAMERAS and file.is_file())
      if files:
        routes[match[1]][int(match[2])] = files

  entries: list[RouteEntry] = []
  latest_start = datetime.now(UTC) + timedelta(days=1)
  for route, segments in sorted(routes.items()):
    best = None
    for number, files in sorted(segments.items(), reverse=True):
      for name in sorted(LOGS.intersection(files), key=lambda filename: (not filename.startswith("qlog"), filename)):
        log_path = archive / "realdata" / f"{route}--{number}" / name
        try:
          timing = log_timing(log_path)
        except (OSError, EOFError, ValueError, capnp.KjException, zstandard.ZstdError) as exc:
          print(f"Timing unavailable from {log_path.name} in {log_path.parent.name}: {type(exc).__name__}", file=sys.stderr)
          continue
        if best is None or timing[2] or timing[1] > best[1]:
          best = timing
        if timing[2]:
          break
      if best is not None and (best[1] > 0 or best[2]):
        break
    start = duration = complete = clock_suspect = None
    if best is not None:
      wall_time, duration, complete = best
      timestamp = datetime.fromtimestamp(wall_time / NANOSECONDS, tz=UTC)
      start = timestamp.isoformat(timespec="milliseconds")
      clock_suspect = not EARLIEST_START <= timestamp <= latest_start
    entries.append({
      "route": route,
      "start_utc": start,
      "start_clock_suspect": clock_suspect,
      "duration_seconds": round(duration, 3) if duration is not None else None,
      "duration_complete": complete,
      "segment_count": len(segments),
      "missing_segments_through_last": [number for number in range(max(segments) + 1) if number not in segments],
      "reference": REFERENCES.get(route),
      "segments": [{"number": number, "files": files} for number, files in sorted(segments.items())],
    })
  return {
    "route_count": len(entries),
    "segment_count": sum(entry["segment_count"] for entry in entries),
    "routes": entries,
    "reference_routes_absent_from_archive": {route: note for route, note in REFERENCES.items() if route not in routes},
  }


def markdown(index: ArchiveIndex) -> str:
  lines = [
    "# Drive archive", "",
    f"{index['route_count']} routes and {index['segment_count']} archived segments.", "",
    "Start times are UTC. A suspect device clock flags dates before 2016 or more than one day ahead of the indexer.",
    "Durations without a route-end marker are lower bounds from the available logs.", "",
    "| Route | Start (UTC) | Duration (s) | Archived segments | Reference |",
    "|---|---|---:|---:|---|",
  ]
  for entry in index["routes"]:
    duration = entry["duration_seconds"]
    duration_text = "Unknown" if duration is None else f"{'' if entry['duration_complete'] else '≥'}{duration:.3f}"
    start = entry["start_utc"] or "Unknown"
    if entry["start_clock_suspect"]:
      start += " (suspect device clock)"
    lines.append(
      f"| {entry['route']} | {start} | {duration_text} | {entry['segment_count']} | {entry['reference'] or ''} |"
    )

  absent = index["reference_routes_absent_from_archive"]
  if absent:
    lines.extend(["", "## Reference routes absent from the archive", ""])
    lines.extend(f"- {route} {note}" for route, note in absent.items())

  for entry in index["routes"]:
    lines.extend(["", f"## {entry['route']}", ""])
    if missing := entry["missing_segments_through_last"]:
      lines.extend([f"Missing through the last archived segment: {', '.join(map(str, missing))}.", ""])
    lines.extend(["| Segment | Files |", "|---:|---|"])
    for segment in entry["segments"]:
      lines.append(f"| {segment['number']} | {', '.join(segment['files'])} |")
  return "\n".join(lines) + "\n"


def main() -> None:
  parser = argparse.ArgumentParser(description="Index local openpilot drive data.")
  parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
  args = parser.parse_args()
  index = build_index(args.archive)
  (args.archive / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
  (args.archive / "index.md").write_text(markdown(index), encoding="utf-8")


if __name__ == "__main__":
  main()
