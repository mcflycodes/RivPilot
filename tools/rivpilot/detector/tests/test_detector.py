"""Unit and smoke tests for tools/rivpilot/detector."""

import time
from pathlib import Path

import av

import numpy as np
import onnx
import pytest
from onnx import TensorProto, helper, numpy_helper
from PIL import Image, ImageDraw

from tools.rivpilot.detector import (
  CANDIDATES,
  COCO_STOP_SIGN_ID,
  COCO_TRAFFIC_LIGHT_ID,
  YoloxDetector,
  classify_light_color,
  create_detector,
  decode_sampled_frames,
  nms_boxes,
  sanitize_onnx_for_tinygrad,
)
from tools.rivpilot.detector.evaluate import (
  EvalWindow,
  FrameRecord,
  RouteKinematics,
  _load_capnp_log,
  _parse_segment_kinematics,
  box_iou,
  boxes_match,
  compute_metrics,
  count_episodes,
  count_persistent_episodes,
  lighting_of,
  majority_colour,
  persistent_hit,
  split_abs_range_by_segment,
)
from tools.rivpilot.detector.models import (
  DM_MODEL_GMACS,
  DM_MODEL_MS,
  DRIVING_MODEL_GMACS,
  DRIVING_MODEL_MS,
  Detection,
  estimate_comma_gpu_ms,
)
from tools.rivpilot.detector.report import render
from tools.rivpilot.detector.on_device_benchmark import assert_offroad, summarize_latencies_ms
from tools.rivpilot.detector.tinygrad_check import compare_outputs

ARCHIVE_WEIGHTS_DIR = Path("./archive/detector/weights")


def _make_vertical_signal_crop(
  active: str,
  overexpose_core: bool = False,
  size_hw: tuple[int, int] = (48, 20),
) -> np.ndarray:
  h, w = size_hw
  crop = np.full((h, w, 3), 24, dtype=np.uint8)
  centers = {"red": h // 6, "yellow": h // 2, "green": (5 * h) // 6}
  colors = {
    "red": (245, 30, 30),
    "yellow": (250, 205, 20),
    "green": (10, 235, 190),  # North American cyan-green traffic LED
  }
  cy = centers[active]
  cx = w // 2
  yy, xx = np.ogrid[:h, :w]
  dist2 = (yy - cy) ** 2 + (xx - cx) ** 2
  halo_r2 = max(4, (min(w, h // 3) // 2) ** 2)
  crop[dist2 <= halo_r2] = colors[active]
  if overexpose_core:
    core_r2 = max(1, halo_r2 // 3)
    crop[dist2 <= core_r2] = (252, 250, 248)
  return crop


def test_classify_light_color_vertical_and_overexposed() -> None:
  for expected in ("red", "yellow", "green"):
    crop = _make_vertical_signal_crop(expected, overexpose_core=False)
    res = classify_light_color(crop)
    assert res.color == expected
    assert res.confidence > 0.35

  overexp_red = _make_vertical_signal_crop("red", overexpose_core=True)
  res_over = classify_light_color(overexp_red)
  assert res_over.color == "red"


def test_classify_light_color_horizontal_and_unknown() -> None:
  horiz = np.full((18, 48, 3), 20, dtype=np.uint8)
  horiz[4:14, 34:44] = (15, 230, 140)
  assert classify_light_color(horiz).color == "green"

  tiny = np.full((4, 4, 3), 255, dtype=np.uint8)
  assert classify_light_color(tiny).color == "unknown"

  dark = np.full((30, 14, 3), 22, dtype=np.uint8)
  assert classify_light_color(dark).color == "unknown"


def test_pyav_decode_sampled_frames(tmp_path: Path) -> None:
  video_path = tmp_path / "synthetic_road.mp4"
  width, height, fps, n_frames = 320, 180, 20, 40

  with av.open(str(video_path), mode="w") as container:
    stream = container.add_stream("mpeg4", rate=fps)
    stream.width = width
    stream.height = height
    stream.pix_fmt = "yuv420p"
    for i in range(n_frames):
      arr = np.full((height, width, 3), (i * 5) % 255, dtype=np.uint8)
      frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
      for packet in stream.encode(frame):
        container.mux(packet)
    for packet in stream.encode():
      container.mux(packet)

  sampled = list(decode_sampled_frames(video_path, sample_fps=4.0, source_fps=20.0))
  assert [sf.frame_index for sf in sampled] == [0, 5, 10, 15, 20, 25, 30, 35]
  assert sampled[0].rgb.shape == (height, width, 3)
  assert sampled[2].timestamp_s == pytest.approx(0.5)

  windowed = list(decode_sampled_frames(video_path, sample_fps=4.0, source_fps=20.0, start_s=0.5, end_s=1.25))
  assert [sf.frame_index for sf in windowed] == [10, 15, 20, 25]


def test_nms_boxes_deduplicates_overlapping() -> None:
  boxes = np.array(
    [
      [10.0, 10.0, 50.0, 50.0],
      [12.0, 12.0, 52.0, 52.0],
      [100.0, 100.0, 140.0, 140.0],
    ],
    dtype=np.float32,
  )
  scores = np.array([0.75, 0.92, 0.60], dtype=np.float32)
  keep = nms_boxes(boxes, scores, iou_thresh=0.45)
  assert keep == [1, 2]


def _build_synthetic_yolox_onnx(path: Path) -> Path:
  """Create a minimal valid ONNX detector matching YOLOX-Tiny [1, 3549, 85] output."""
  out_table = np.zeros((1, 3549, 85), dtype=np.float32)
  # Anchor index 0 (stride 8, grid (0,0)): place a traffic light at x=[96..136], y=[64..160] in 416x416 space
  # Center (116, 112) -> tx = 116/8 = 14.5, ty = 112/8 = 14.0; wh=(40, 96) -> tw=ln(5), th=ln(12)
  out_table[0, 0, 0] = 14.5
  out_table[0, 0, 1] = 14.0
  out_table[0, 0, 2] = float(np.log(5.0))
  out_table[0, 0, 3] = float(np.log(12.0))
  out_table[0, 0, 4] = 0.95
  out_table[0, 0, 5 + COCO_TRAFFIC_LIGHT_ID] = 0.92

  # Anchor index 1 (stride 8, grid (1,0)): place a stop sign at x=[240..304], y=[96..160]
  # Center (272, 128) -> tx = 272/8 - 1 = 33.0, ty = 128/8 = 16.0; wh=(64, 64) -> tw=ln(8), th=ln(8)
  out_table[0, 1, 0] = 33.0
  out_table[0, 1, 1] = 16.0
  out_table[0, 1, 2] = float(np.log(8.0))
  out_table[0, 1, 3] = float(np.log(8.0))
  out_table[0, 1, 4] = 0.94
  out_table[0, 1, 5 + COCO_STOP_SIGN_ID] = 0.90

  const_init = numpy_helper.from_array(out_table, name="const_pred")
  zero_scale = numpy_helper.from_array(np.array([0.0], dtype=np.float32), name="zero_scale")

  inp = helper.make_tensor_value_info("images", TensorProto.FLOAT, [1, 3, 416, 416])
  out = helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 3549, 85])

  # ReduceMean(images) * 0 + const_pred keeps input connected in ONNXRuntime
  n_mean = helper.make_node("ReduceMean", inputs=["images"], outputs=["img_mean"], keepdims=0)
  n_zero = helper.make_node("Mul", inputs=["img_mean", "zero_scale"], outputs=["img_zero"])
  n_add = helper.make_node("Add", inputs=["const_pred", "img_zero"], outputs=["output"])

  graph = helper.make_graph(
    [n_mean, n_zero, n_add],
    "synthetic_yolox",
    [inp],
    [out],
    initializer=[const_init, zero_scale],
  )
  model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
  model.ir_version = 8
  onnx.save(model, str(path))
  return path


def test_detector_end_to_end_smoke_and_sanitize(tmp_path: Path) -> None:
  raw_onnx = _build_synthetic_yolox_onnx(tmp_path / "raw_synth.onnx")
  clean_onnx = sanitize_onnx_for_tinygrad(raw_onnx, tmp_path / "clean_synth.onnx", {"images": [1, 3, 416, 416]})
  det = YoloxDetector(clean_onnx, input_hw=(416, 416), score_thresh=0.40, intra_op_threads=1)

  # Build a 416x416 synthetic scene with a green vertical signal at [96..136, 64..160]
  scene = np.full((416, 416, 3), 80, dtype=np.uint8)
  scene[64:160, 96:136] = _make_vertical_signal_crop("green", size_hw=(96, 40))

  res = det.predict(scene)
  assert res.total_ms > 0.0
  labels = {d.label: d for d in res.detections}
  assert "traffic_light" in labels
  assert "stop_sign" in labels
  assert labels["traffic_light"].light_color == "green"
  assert labels["traffic_light"].box_xyxy == pytest.approx((96.0, 64.0, 136.0, 160.0), abs=1.0)


@pytest.mark.skipif(not ARCHIVE_WEIGHTS_DIR.exists(), reason="Local archive detector weights not present")
def test_real_candidate_weights_smoke() -> None:
  img = Image.new("RGB", (640, 480), (135, 170, 210))
  draw = ImageDraw.Draw(img)
  draw.rectangle([0, 260, 640, 480], fill=(70, 75, 80))
  # Draw a plausible red octagon stop sign
  pts = [(420, 140), (460, 140), (488, 168), (488, 208), (460, 236), (420, 236), (392, 208), (392, 168)]
  draw.polygon(pts, fill=(210, 25, 25), outline=(245, 245, 245))
  arr = np.asarray(img)

  for key in CANDIDATES:
    det = create_detector(key, ARCHIVE_WEIGHTS_DIR, intra_op_threads=1)
    out = det.predict(arr)
    assert out.infer_ms > 0.0
    assert isinstance(out.detections, list)


def test_on_device_safety_gate_and_summary(tmp_path: Path) -> None:
  p_off = tmp_path / "IsOffroad"
  # Fail-closed when missing
  with pytest.raises(RuntimeError, match="missing"):
    assert_offroad(p_off)

  # Fail-closed when empty, 0, or anything but the single byte '1' (no whitespace)
  for bad in (b"", b"0\n", b"1\n", b" 1\n"):
    p_off.write_bytes(bad)
    with pytest.raises(RuntimeError, match="not offroad"):
      assert_offroad(p_off)

  # Passes only when exactly b'1'
  p_off.write_bytes(b"1")
  assert_offroad(p_off)

  stats = summarize_latencies_ms([10.0, 12.0, 14.0, 20.0])
  assert stats["count"] == 4
  assert stats["p50_ms"] == pytest.approx(13.0)
  assert stats["max_ms"] == pytest.approx(20.0)


# --------------------------------------------------------------------------- evaluation logic

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_split_abs_range_by_segment() -> None:
  assert split_abs_range_by_segment(110.0, 125.0) == [(1, 50.0, 60.0), (2, 0.0, 5.0)]
  assert split_abs_range_by_segment(-3.0, 2.0) == [(0, 0.0, 2.0)]
  assert split_abs_range_by_segment(5.0, 5.0) == []


def test_count_episodes_with_persistence() -> None:
  times = [0.0, 0.25, 0.5, 10.0, 20.0, 20.25]
  assert count_episodes(times, gap_s=1.0) == 3
  assert count_episodes(times, gap_s=1.0, min_frames=2) == 2
  assert count_episodes([], gap_s=1.0) == 0


def test_majority_colour_and_lighting() -> None:
  assert majority_colour(["green", "green", "red", "unknown"]) == "green"
  assert majority_colour(["red", "green"]) == "red"  # ties favour the conservative colour
  assert majority_colour(["unknown", None]) is None
  assert lighting_of([20.0, 30.0, 200.0]) == "night"
  assert lighting_of([120.0, 130.0]) == "day"
  assert lighting_of([]) == "unknown"


def test_eval_window_ranges_cap_dwell_and_cover_departure() -> None:
  w = EvalWindow("e", "osm_signal_stop", "r", 2, 10.0, 70.0, False, 12.0)
  assert w.rel_ranges() == [(-11.0, 3.0), (3.0, 20.0), (57.0, 63.0)]
  assert w.contains(120.0 + 10.0 - 11.0)
  assert not w.contains(120.0 + 10.0 + 40.0)  # mid-dwell beyond the cap is not sampled
  assert w.contains(120.0 + 10.0 + 60.0)
  green = EvalWindow("g", "osm_signal_green_pass", "r", 0, 30.0, None, False, 15.0)
  assert green.rel_ranges() == [(-8.5, 2.0)]


def test_route_kinematics_distance_and_departure() -> None:
  rk = RouteKinematics()
  t = np.arange(0.0, 60.0, 0.1)
  v = np.where(t < 30.0, 10.0, 0.0)
  v[t > 45.0] = 2.0
  rk.add(1, {"times": t, "speeds": v, "leads": np.zeros(len(t), dtype=bool)})
  assert rk.dist_before(60.0 + 20.0, 60.0 + 25.0) == pytest.approx(50.0, abs=0.6)
  assert rk.dist_before(60.0 + 31.0, 60.0 + 30.0) == 0.0
  assert np.isnan(rk.dist_before(5.0, 60.0 + 10.0))  # before the loaded data
  assert rk.depart_after(60.0 + 31.0) == pytest.approx(60.0 + 45.1, abs=0.15)


@pytest.mark.skipif(not (REPO_ROOT / "openpilot/cereal/log.capnp").exists(), reason="cereal schema not present")
def test_parse_segment_kinematics_zero_is_segment_sentinel(tmp_path: Path) -> None:
  """Regression: a qlog's first event is initData stamped at route start, not segment start."""
  import zstandard as zstd

  log = _load_capnp_log(REPO_ROOT)
  msgs = []
  init = log.Event.new_message(logMonoTime=int(1000e9))
  init.init("initData")
  msgs.append(init)
  sent = log.Event.new_message(logMonoTime=int(2200e9))
  sent.init("sentinel").type = "startOfSegment"
  msgs.append(sent)
  for i, (dt, v) in enumerate(((0.5, 5.0), (10.0, 0.0))):
    cs = log.Event.new_message(logMonoTime=int((2200.0 + dt) * 1e9) + i)
    cs.init("carState").vEgo = v
    msgs.append(cs)
  path = tmp_path / "qlog.zst"
  path.write_bytes(zstd.ZstdCompressor().compress(b"".join(m.to_bytes() for m in msgs)))

  kin = _parse_segment_kinematics(path, log)
  assert kin["times"].tolist() == pytest.approx([0.5, 10.0], abs=1e-6)
  assert kin["speeds"].tolist() == [5.0, 0.0]


def _det(label: str, score: float, colour: str | None = None) -> Detection:
  return Detection(label=label, class_id=9 if label == "traffic_light" else 11, score=score,
                   box_xyxy=(1.0, 1.0, 20.0, 40.0), light_color=colour)


def test_compute_metrics_proxy_recall_fp_and_report() -> None:
  keys = list(CANDIDATES)
  rk = RouteKinematics()
  t = np.arange(0.0, 60.0, 0.1)
  rk.add(0, {"times": t, "speeds": np.full(len(t), 10.0), "leads": np.zeros(len(t), dtype=bool)})
  hit = EvalWindow("hit", "osm_signal_green_pass", "r", 0, 30.0, None, False, 10.0)
  miss = EvalWindow("miss", "osm_signal_green_pass", "r", 0, 50.0, None, False, 10.0)
  frames = []
  for ts in np.arange(20.0, 52.0, 0.25):
    dets = [_det("traffic_light", 0.55, "green")] if 26.0 <= ts <= 27.0 else []  # 30-40 m before "hit"
    frames.append(FrameRecord(t_abs=float(ts), segment=0, ts=float(ts), dets={k: list(dets) for k in keys}, luma=30.0))
  hw = [
    FrameRecord(t_abs=60.0 + ts, segment=1, ts=ts, dets={k: [_det("traffic_light", 0.7)] if ts in (5.0, 5.25, 30.0) else [] for k in keys})
    for ts in np.arange(0.0, 60.0, 0.25).tolist()
  ]
  metrics, hits, light = compute_metrics([hit, miss], {"r": frames + hw}, {"r": rk}, [("r", 1)], sample_fps=4.0)
  m = metrics["nanodet_plus_m_416"]
  gp = m["osm_signal_green_pass"]
  assert gp["n"] == 2 and gp["hits_at_default"] == 1
  assert gp["recall_at"]["0.5"] == 0.5 and gp["recall_at"]["0.6"] == 0.0
  assert gp["recall_2frames_at"]["0.5"] == 0.5
  assert gp["median_first_detection_m"] == pytest.approx(40.0, abs=1.5)
  assert gp["majority_green_on_approach"] == "1/1"
  assert hits["nanodet_plus_m_416"] == {"hit": True, "miss": False}
  assert light["hit"] == "night"
  hwm = m["open_highway_negatives"]
  assert hwm["frames"] == 240 and hwm["minutes"] == 1.0
  assert hwm["tl_fp_episodes_per_hour@0.6"] == pytest.approx(120.0)  # 2 episodes in one minute
  assert hwm["tl_fp_2frame_episodes_per_hour@0.6"] == pytest.approx(60.0)

  summary = {
    "routes": ["r"], "total_frames_decoded": len(frames) + len(hw), "sample_fps": 4.0, "segments_processed": 2,
    "wall_s": 1.0, "truncated": False, "gate_m": 150.0, "contact_sheet_html": "x.html", "host_cpu_latency": {},
    "comma_reference": {"driving_model_ms": DRIVING_MODEL_MS, "dm_model_ms": DM_MODEL_MS, "frame_budget_ms": 50.0},
    "candidates": {k: {**v.__dict__, "gflops": v.gflops, "est_comma_gpu_ms_range": v.est_comma_gpu_ms_range} for k, v in CANDIDATES.items()},
    "proxy_accuracy": metrics,
  }
  text = render(summary)
  assert "proxy, unverified by eye" in text
  assert "NanoDet-Plus-m (416x416)" in text
  assert "unvalidated" in text and "not GPU occupancy" in text
  assert "(2 in 1 min)" in text  # raw episode counts next to extrapolated per-hour rates
  assert gp["n_eligible"] == 2 and gp["n_unknown_distance"] == 0


def test_estimate_comma_gpu_ms_calibration() -> None:
  lo, hi = estimate_comma_gpu_ms(DRIVING_MODEL_GMACS)
  assert lo == pytest.approx(DRIVING_MODEL_MS, abs=0.1)
  assert estimate_comma_gpu_ms(DM_MODEL_GMACS)[1] == pytest.approx(DM_MODEL_MS, abs=0.1)
  assert lo <= hi
  nd = CANDIDATES["nanodet_plus_m_416"]
  assert nd.est_comma_gpu_ms_range[0] > 13.0  # more than the ~13 ms left per 50 ms frame
  assert CANDIDATES["dfine_n"].tinygrad_status == "fail"


def _box_det(label: str, score: float, box: tuple[float, float, float, float], colour: str | None = None) -> Detection:
  return Detection(label=label, class_id=9 if label == "traffic_light" else 11, score=score, box_xyxy=box, light_color=colour)


def test_box_matching_and_persistence_rules() -> None:
  a, b, far = (10.0, 10.0, 30.0, 50.0), (12.0, 11.0, 31.0, 52.0), (200.0, 10.0, 220.0, 50.0)
  assert box_iou(a, b) > 0.7 and box_iou(a, far) == 0.0
  assert boxes_match(a, b) and not boxes_match(a, far)
  assert boxes_match((0.0, 0.0, 100.0, 100.0), (40.0, 40.0, 42.0, 42.0))  # centre inside: same object, box shrank
  keys = list(CANDIDATES)
  mk = keys[0]

  def fr(t: float, box: tuple[float, float, float, float] | None, score: float = 0.9) -> FrameRecord:
    dets = [_box_det("traffic_light", score, box)] if box else []
    return FrameRecord(t_abs=t, segment=0, ts=t, dets={k: list(dets) for k in keys})

  assert persistent_hit([fr(0.0, a), fr(0.25, b)], mk, "traffic_light", 0.5)
  assert not persistent_hit([fr(0.0, a), fr(0.25, far)], mk, "traffic_light", 0.5)  # different objects
  assert not persistent_hit([fr(0.0, a), fr(2.0, b)], mk, "traffic_light", 0.5)  # not adjacent (> 1 s)
  assert persistent_hit([fr(0.0, a), fr(0.25, None), fr(0.75, b)], mk, "traffic_light", 0.5)  # gap frame within 1 s is fine
  assert not persistent_hit([fr(0.0, a, 0.4), fr(0.25, b, 0.4)], mk, "traffic_light", 0.5)  # below threshold
  keyed = [(0.0, fr(0.0, a)), (0.25, fr(0.25, b)), (5.0, fr(5.0, a)), (5.5, fr(5.5, far)), (30.0, fr(30.0, a))]
  assert count_episodes([t for t, _ in keyed]) == 3
  assert count_persistent_episodes(keyed, mk, "traffic_light", 0.5) == 1  # only the first cluster shows one object twice


def test_metrics_separate_approach_from_dwell_and_require_adjacency() -> None:
  """Regression from review: detections only after the event, 5 s apart, must not count as approach recall."""
  keys = list(CANDIDATES)
  w = EvalWindow("e", "osm_signal_stop", "r", 0, 30.0, 90.0, False, 10.0)
  rk = RouteKinematics()
  t = np.arange(0.0, 121.0, 0.1)
  rk.add(0, {"times": t, "speeds": np.full(t.shape, 30.0), "leads": np.zeros(t.shape, dtype=bool)})
  det = _box_det("traffic_light", 0.9, (1.0, 1.0, 20.0, 40.0), "green")
  frames = [FrameRecord(ts, 0, ts, {k: [det] for k in keys}) for ts in (87.0, 92.0)]
  m, hits, _ = compute_metrics([w], {"r": frames}, {"r": rk}, [], 4.0)
  e = m[keys[0]]["osm_signal_stop"]
  assert e["n"] == 1 and e["n_eligible"] == 1 and e["n_unknown_distance"] == 0
  assert e["recall_at_default"] == 0.0 and e["recall_2frames_at"]["0.5"] == 0.0 and e["hits_at_default"] == 0
  assert e["median_first_detection_m"] is None
  assert e["n_with_after_frames"] == 1 and e["after_hits_at_default"] == 1 and e["any_phase_hits_at_default"] == 1
  assert hits[keys[0]] == {"e": False}

  # Two approach detections 5 s apart within the gate: recall yes, 2-frame no (not adjacent).
  frames2 = [FrameRecord(ts, 0, ts, {k: [det] for k in keys}) for ts in (24.0, 29.0)]
  m2, _, _ = compute_metrics([w], {"r": frames2}, {"r": rk}, [], 4.0)
  e2 = m2[keys[0]]["osm_signal_stop"]
  assert e2["recall_at_default"] == 1.0 and e2["recall_2frames_at"]["0.5"] == 0.0

  # No qlog at all: the window has no known approach distance and is excluded from distance-gated claims.
  m3, _, _ = compute_metrics([w], {"r": frames2}, {}, [], 4.0)
  e3 = m3[keys[0]]["osm_signal_stop"]
  assert e3["n_eligible"] == 0 and e3["n_unknown_distance"] == 1 and e3["recall_at_default"] is None
  assert e3["recall_at"]["0.5"] is None and e3["hits_at_default"] == 0


def test_tinygrad_compare_outputs_is_strict() -> None:
  a = np.zeros((1, 5, 4), dtype=np.float32)
  ok = compare_outputs(["out"], [a], ["out"], [a + 1e-5], True)
  assert ok["status"] == "ok" and ok["max_abs_diff_vs_ort"] == pytest.approx(1e-5, abs=1e-7)
  assert compare_outputs(["out"], [a], ["out"], [a], False)["status"] == "fail"  # JIT not captured
  assert "count" in compare_outputs(["out"], [a], ["out", "x"], [a, a], True)["reasons"][0]
  assert any("names" in r for r in compare_outputs(["out"], [a], ["other"], [a], True)["reasons"])
  assert any("shape" in r for r in compare_outputs(["out"], [a], ["out"], [a[:, :3]], True)["reasons"])
  nan = a.copy()
  nan[0, 0, 0] = np.nan
  assert any("non-finite" in r for r in compare_outputs(["out"], [a], ["out"], [nan], True)["reasons"])
  assert any("atol" in r for r in compare_outputs(["out"], [a], ["out"], [a + 0.01], True)["reasons"])


def test_tinygrad_compare_outputs_needs_finite_evidence_on_both_sides() -> None:
  a = np.zeros((1, 5, 4), dtype=np.float32)
  ref_nan = a.copy()
  ref_nan[0, 1, 1] = np.nan
  verdict = compare_outputs(["out"], [ref_nan], ["out"], [a], True)  # reviewer's case: NaN in the ONNXRuntime reference
  assert verdict["status"] == "fail" and any("reference" in r for r in verdict["reasons"]), verdict
  inf = a.copy()
  inf[0, 0, 0] = np.inf
  assert compare_outputs(["out"], [inf], ["out"], [inf], True)["status"] == "fail"  # inf - inf would be NaN
  assert compare_outputs(["y"], [np.array([np.nan])], ["y"], [np.array([0.0])], True)["status"] == "fail"


def test_tinygrad_compare_outputs_rejects_non_finite_tolerance() -> None:
  from tools.rivpilot.detector.tinygrad_check import _finite_positive

  a = np.zeros((1, 5, 4), dtype=np.float32)
  for bad in (float("nan"), float("inf"), 0.0, -1e-3, True):
    with pytest.raises(ValueError, match="finite positive"):
      compare_outputs(["out"], [a], ["out"], [a], True, atol=bad)
  for bad_text in ("nan", "inf", "0", "-1"):
    with pytest.raises(Exception, match="finite positive"):
      _finite_positive(bad_text)
  assert _finite_positive("1e-3") == 1e-3


def test_weights_manifest_covers_candidates_and_matches_archive() -> None:
  import hashlib
  import json

  manifest = json.loads((Path(__file__).resolve().parents[1] / "weights_manifest.json").read_text(encoding="utf-8"))
  entries = {e["file"]: e for e in manifest["files"]}
  for spec in CANDIDATES.values():
    assert spec.onnx_filename in entries, spec.onnx_filename
    assert entries[spec.onnx_filename]["license"] == spec.license_spdx
  for e in manifest["files"]:
    assert len(e["sha256"]) == 64 and e["size"] > 0 and e["verified"] and e["sanitization"]
    local = ARCHIVE_WEIGHTS_DIR / e["file"]
    if local.exists():
      assert local.stat().st_size == e["size"], e["file"]
      with open(local, "rb") as fh:
        assert hashlib.file_digest(fh, "sha256").hexdigest() == e["sha256"], e["file"]


def test_drain_pool_abandons_unresponsive_workers_instead_of_blocking() -> None:
  import threading

  from tools.rivpilot.detector.evaluate import SegmentResult, drain_pool

  release = threading.Event()
  stop_event = threading.Event()

  def process(item: tuple[tuple[str, int], list]) -> SegmentResult:
    (route, seg), _ = item
    if seg == 2:  # a worker that ignores the stop: simulates a blocked decoder or inference call
      release.wait(60.0)
    return SegmentResult(route=route, segment=seg)

  work = [(("r", 1), []), (("r", 2), []), (("r", 3), [])]
  got: list[SegmentResult] = []
  logs: list[str] = []
  out: dict = {}

  def run() -> None:
    out.update(drain_pool(work, process, 2, 0.3, 0.3, time.monotonic(), logs.append, got.append, stop_event))

  t = threading.Thread(target=run, daemon=True)
  t.start()
  t.join(timeout=5.0)
  try:
    assert not t.is_alive(), "drain_pool blocked on the unresponsive worker"
    assert out["abandoned"] is True and out["truncated"] is True and stop_event.is_set()
    assert out["done"] == 2 and out["skipped"] >= 1
    assert any("abandoning" in m for m in logs)
  finally:
    release.set()
