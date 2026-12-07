import bz2

import zstandard

from index import NANOSECONDS, build_index, event_schema, markdown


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
  assert entry["duration_seconds"] == 124
  assert entry["duration_complete"] is True
  assert entry["missing_segments_through_last"] == [0, 1]
  assert entry["segments"] == [{"number": 2, "files": ["fcamera.hevc", "qlog.zst", "rlog.bz2"]}]
  assert entry["reference"] and "Synthetic tunnel" in entry["reference"]
  assert "f0000007" in index["reference_routes_absent_from_archive"]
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
