import bz2
import random
from datetime import UTC, datetime, timedelta

import pytest

import zstandard

from index import NANOSECONDS, build_index, event_schema, log_timing, markdown


def test_index_reads_route_timing_from_surviving_segments(tmp_path):
  schema = event_schema()
  init = schema.new_message(logMonoTime=NANOSECONDS)
  init.init("initData").wallTimeNanos = 1_700_000_000 * NANOSECONDS
  end = schema.new_message(logMonoTime=125 * NANOSECONDS)
  end.init("sentinel").type = "endOfRoute"
  init_data = init.to_bytes()
  data = init_data + end.to_bytes()

  route = "f0000001--0123456789"
  segment = tmp_path / "realdata" / f"{route}--2"
  (segment / ".rsync-partial").mkdir(parents=True)
  (segment / ".rsync-partial" / "ecamera.hevc").touch()
  (segment / "fcamera.hevc").touch()
  (segment / "qlog.zst").write_bytes(zstandard.ZstdCompressor().compress(data))
  (segment / "rlog.bz2").write_bytes(bz2.compress(data))

  index = build_index(tmp_path)
  assert index["route_count"] == 1
  assert index["segment_count"] == 1
  entry = index["routes"][0]
  assert entry["route"] == route
  assert entry["start_utc"] == "2023-11-14T22:13:20.000+00:00"
  assert entry["start_clock_suspect"] is False
  assert entry["duration_seconds"] == 124
  assert entry["duration_complete"] is True
  assert entry["missing_segments_through_last"] == [0, 1]
  assert entry["segments"] == [{"number": 2, "files": ["fcamera.hevc", "qlog.zst", "rlog.bz2"]}]
  assert entry["reference"] and "Synthetic tunnel" in entry["reference"]
  assert "f0000007--0123456789" in index["reference_routes_absent_from_archive"]
  assert "| 2 | fcamera.hevc, qlog.zst, rlog.bz2 |" in markdown(index)

  (segment / "qlog.zst").write_bytes(b"invalid")
  assert build_index(tmp_path)["routes"][0]["duration_seconds"] == 124

  (segment / "rlog.bz2").write_bytes(bz2.compress(init_data))
  entry = build_index(tmp_path)["routes"][0]
  assert entry["duration_seconds"] == 0
  assert entry["duration_complete"] is False

  segment_end = schema.new_message(logMonoTime=120 * NANOSECONDS)
  segment_end.init("sentinel").type = "endOfSegment"
  (segment / "rlog.bz2").write_bytes(bz2.compress(init_data + segment_end.to_bytes() + b"\xff" * 8))
  entry = build_index(tmp_path)["routes"][0]
  assert entry["duration_seconds"] == 119
  assert entry["duration_complete"] is False


@pytest.mark.parametrize("suffix,compress", [
  ("bz2", bz2.compress),
  ("zst", zstandard.ZstdCompressor(write_checksum=True).compress),
])
def test_truncated_compressed_log_preserves_readable_events(tmp_path, suffix, compress):
  schema = event_schema()
  init = schema.new_message(logMonoTime=NANOSECONDS)
  init.init("initData").wallTimeNanos = 1_700_000_000 * NANOSECONDS
  end_segment = schema.new_message(logMonoTime=125 * NANOSECONDS)
  end_segment.init("sentinel").type = "endOfSegment"
  # Enough incompressible data to span several compression blocks before truncation.
  path = tmp_path / f"qlog.{suffix}"
  data = init.to_bytes() + end_segment.to_bytes() + random.Random(42).randbytes(1_000_000)
  path.write_bytes(compress(data)[:-4096])
  assert log_timing(path) == (1_700_000_000 * NANOSECONDS, 124.0, False)


@pytest.mark.parametrize("wall_time", [0, int((datetime.now(UTC) + timedelta(days=2)).timestamp()) * NANOSECONDS])
def test_implausible_clock_and_same_counter_without_reference(tmp_path, wall_time):
  route = "f0000001--aaaaaaaaaa"
  segment = tmp_path / "realdata" / f"{route}--0"
  segment.mkdir(parents=True)
  init = event_schema().new_message(logMonoTime=NANOSECONDS)
  init.init("initData").wallTimeNanos = wall_time
  (segment / "qlog").write_bytes(init.to_bytes())
  index = build_index(tmp_path)
  assert index["routes"][0]["start_clock_suspect"] is True
  assert index["routes"][0]["reference"] is None
  assert "f0000001--0123456789" in index["reference_routes_absent_from_archive"]
  assert "(suspect device clock)" in markdown(index)
