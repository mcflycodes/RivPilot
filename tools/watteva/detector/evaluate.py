"""Offline evaluation of candidate stop-sign and traffic-light detectors on archived drives.

Privacy contract: processes local `fcamera.hevc` frames strictly in local Python/ONNXRuntime
and writes PNG contact sheets + JSON metrics to `./archive/detector/`.
Never uploads data or emits frame pixels to stdout.
"""

import argparse
import csv
import html
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import capnp
import numpy as np
import zstandard as zstd
from PIL import Image, ImageDraw

from tools.watteva.detector.models import (
  CANDIDATES,
  BaseDetector,
  Detection,
  create_detector,
)
from tools.watteva.detector.video import COMMA_CAMERA_FPS, decode_sampled_frames

DEFAULT_ARCHIVE_ROOT = Path("./archive")
DEFAULT_REPO_ROOT = Path(".")


@dataclass
class EvalWindow:
  event_id: str
  category: str  # "osm_signal_stop", "osm_stop_sign", "osm_signal_green_pass", "unmapped_nolead_stop"
  route: str
  segment: int
  event_sec: float
  depart_sec: float | None
  expected_label: str | None  # "traffic_light", "stop_sign", or None
  has_lead_at_stop: bool
  approach_peak_mps: float
  osm_node_id: str


@dataclass
class ContactTile:
  category: str
  title: str
  subtitle: str
  frame_rgb: np.ndarray
  model_dets: dict[str, list[Detection]]


def _load_capnp_log(repo_root: Path) -> Any:
  capnp.remove_import_hook()
  return capnp.load(
    str(repo_root / "openpilot/cereal/log.capnp"),
    imports=[
      str(repo_root / "openpilot/cereal"),
      str(repo_root / "openpilot/cereal/include"),
      str(repo_root / "opendbc_repo/opendbc/car"),
    ],
  )


def _parse_segment_kinematics(qlog_path: Path, log_capnp: Any) -> dict[str, Any]:
  """Extract 10 Hz speed, lead presence, and standstill intervals from a segment `qlog.zst`."""
  with open(qlog_path, "rb") as fh:
    raw = zstd.ZstdDecompressor().stream_reader(fh).read()

  t0: float | None = None
  times: list[float] = []
  speeds: list[float] = []
  leads: list[bool] = []
  drels: list[float] = []
  should_stops: list[bool] = []

  cur_lead = False
  cur_drel = 999.0
  cur_ss = False
  in_drive = True

  try:
    for ev in log_capnp.Event.read_multiple_bytes(raw):
      w = ev.which()
      t = ev.logMonoTime * 1e-9
      if t0 is None:
        t0 = t
      rel_t = t - t0
      if w == "radarState":
        l1 = ev.radarState.leadOne
        cur_lead = bool(l1.present)
        cur_drel = float(l1.dRel) if cur_lead else 999.0
      elif w == "drivingModelData":
        cur_ss = bool(ev.drivingModelData.action.shouldStop)
      elif w == "carState":
        cs = ev.carState
        in_drive = str(cs.gearShifter) == "drive"
        if in_drive:
          times.append(rel_t)
          speeds.append(float(cs.vEgo))
          leads.append(cur_lead and cur_drel < 22.0)
          drels.append(cur_drel)
          should_stops.append(cur_ss)
  except capnp.KjException:
    pass

  return {
    "times": np.array(times, dtype=np.float32),
    "speeds": np.array(speeds, dtype=np.float32),
    "leads": np.array(leads, dtype=bool),
    "drels": np.array(drels, dtype=np.float32),
    "should_stops": np.array(should_stops, dtype=bool),
  }


def _speed_at(kin: dict[str, Any], sec: float) -> float:
  t = kin["times"]
  if len(t) == 0:
    return 0.0
  idx = int(np.clip(np.searchsorted(t, sec), 0, len(t) - 1))
  return float(kin["speeds"][idx])


def _distance_to_event_m(kin: dict[str, Any], t_from: float, t_to: float) -> float:
  """Integrate vEgo between `t_from` and `t_to` within a segment."""
  if t_to <= t_from or len(kin["times"]) < 2:
    return 0.0
  t = kin["times"]
  v = kin["speeds"]
  mask = (t >= t_from) & (t <= t_to)
  if np.sum(mask) < 2:
    return float(_speed_at(kin, 0.5 * (t_from + t_to)) * (t_to - t_from))
  return float(np.trapezoid(v[mask], t[mask]))


def _find_departure_sec(kin: dict[str, Any], stop_sec: float) -> float | None:
  t = kin["times"]
  v = kin["speeds"]
  mask = (t >= stop_sec) & (v > 0.8)
  if not np.any(mask):
    return None
  return round(float(t[mask][0]), 2)


def _lead_near_stop(kin: dict[str, Any], stop_sec: float) -> tuple[bool, float]:
  t = kin["times"]
  v = kin["speeds"]
  leads = kin["leads"]
  mask_stop = (t >= stop_sec - 2.0) & (t <= stop_sec + 3.0)
  has_lead = bool(np.any(leads[mask_stop])) if np.any(mask_stop) else False
  mask_pre = (t >= max(0.0, stop_sec - 15.0)) & (t <= stop_sec)
  peak_v = float(v[mask_pre].max()) if np.any(mask_pre) else 0.0
  return has_lead, round(peak_v, 2)


def build_eval_plan(
  archive_root: Path,
  repo_root: Path,
  max_green_passes: int = 20,
  max_highway_segs: int = 12,
) -> tuple[list[EvalWindow], list[tuple[str, int]], dict[tuple[str, int], dict[str, Any]]]:
  """Construct evaluation windows from C3 OSM coverage CSVs + qlogs."""
  realdata = archive_root / "realdata"
  osm_dir = archive_root / "osm-coverage"
  log_capnp = _load_capnp_log(repo_root)

  kin_cache: dict[tuple[str, int], dict[str, Any]] = {}

  def get_kin(route: str, seg: int) -> dict[str, Any]:
    key = (route, seg)
    if key not in kin_cache:
      qp = realdata / f"{route}--{seg}" / "qlog.zst"
      if qp.exists():
        kin_cache[key] = _parse_segment_kinematics(qp, log_capnp)
      else:
        kin_cache[key] = {
          "times": np.zeros((0,), dtype=np.float32),
          "speeds": np.zeros((0,), dtype=np.float32),
          "leads": np.zeros((0,), dtype=bool),
          "drels": np.zeros((0,), dtype=np.float32),
          "should_stops": np.zeros((0,), dtype=bool),
        }
    return kin_cache[key]

  def has_fcam(route: str, seg: int) -> bool:
    return (realdata / f"{route}--{seg}" / "fcamera.hevc").exists()

  windows: list[EvalWindow] = []
  occupied_segs: set[tuple[str, int]] = set()

  stops_csv = osm_dir / "stops.csv"
  crossings_csv = osm_dir / "crossings.csv"

  stop_sign_keys: set[tuple[str, int, int]] = set()

  if stops_csv.exists():
    with open(stops_csv, newline="") as fh:
      for row in csv.DictReader(fh):
        route = row["route"]
        seg = int(row["segment"])
        sec = float(row["second"])
        cls = row["classification"]
        occupied_segs.add((route, seg))
        if not has_fcam(route, seg):
          continue
        kin = get_kin(route, seg)
        has_lead, peak_v = _lead_near_stop(kin, sec)
        if sec < 12.0 and has_fcam(route, seg - 1):
          prev_kin = get_kin(route, seg - 1)
          if len(prev_kin["speeds"]) > 0:
            peak_v = max(peak_v, float(prev_kin["speeds"][-150:].max()))
        depart_s = _find_departure_sec(kin, sec)

        if cls == "signal":
          windows.append(
            EvalWindow(
              event_id=f"sig_stop_{route}_{seg}_{int(sec)}",
              category="osm_signal_stop",
              route=route,
              segment=seg,
              event_sec=sec,
              depart_sec=depart_s,
              expected_label="traffic_light",
              has_lead_at_stop=has_lead,
              approach_peak_mps=peak_v,
              osm_node_id=row.get("node_id", ""),
            )
          )
        elif cls == "stop":
          stop_sign_keys.add((route, seg, int(round(sec / 5.0))))
          windows.append(
            EvalWindow(
              event_id=f"stop_sign_{route}_{seg}_{int(sec)}",
              category="osm_stop_sign",
              route=route,
              segment=seg,
              event_sec=sec,
              depart_sec=depart_s,
              expected_label="stop_sign",
              has_lead_at_stop=has_lead,
              approach_peak_mps=peak_v,
              osm_node_id=row.get("node_id", ""),
            )
          )
        elif cls == "unmapped" and not has_lead and peak_v >= 4.0:
          windows.append(
            EvalWindow(
              event_id=f"unmapped_{route}_{seg}_{int(sec)}",
              category="unmapped_nolead_stop",
              route=route,
              segment=seg,
              event_sec=sec,
              depart_sec=depart_s,
              expected_label=None,
              has_lead_at_stop=False,
              approach_peak_mps=peak_v,
              osm_node_id="",
            )
          )

  if crossings_csv.exists():
    green_candidates: list[dict[str, str]] = []
    with open(crossings_csv, newline="") as fh:
      for row in csv.DictReader(fh):
        route = row["route"]
        seg = int(row["segment"])
        sec = float(row["second"])
        kind = row["kind"]
        at_speed = row["at_speed"] == "True"
        occupied_segs.add((route, seg))
        if not has_fcam(route, seg):
          continue
        if kind == "stop":
          bucket = (route, seg, int(round(sec / 5.0)))
          if bucket not in stop_sign_keys:
            stop_sign_keys.add(bucket)
            kin = get_kin(route, seg)
            has_lead, peak_v = _lead_near_stop(kin, sec)
            windows.append(
              EvalWindow(
                event_id=f"stop_cross_{route}_{seg}_{int(sec)}",
                category="osm_stop_sign",
                route=route,
                segment=seg,
                event_sec=sec,
                depart_sec=None,
                expected_label="stop_sign",
                has_lead_at_stop=has_lead,
                approach_peak_mps=max(peak_v, float(row["speed_mps"])),
                osm_node_id=row.get("node_id", ""),
              )
            )
        elif kind == "signal" and at_speed and float(row["speed_mps"]) >= 8.0:
          green_candidates.append(row)

    # Deterministic even stride across green-pass candidates
    if green_candidates:
      idxs = np.linspace(0, len(green_candidates) - 1, num=min(max_green_passes, len(green_candidates)), dtype=int)
      seen_idx: set[int] = set()
      for i in idxs:
        ii = int(i)
        if ii in seen_idx:
          continue
        seen_idx.add(ii)
        row = green_candidates[ii]
        route = row["route"]
        seg = int(row["segment"])
        sec = float(row["second"])
        windows.append(
          EvalWindow(
            event_id=f"sig_green_{route}_{seg}_{int(sec)}",
            category="osm_signal_green_pass",
            route=route,
            segment=seg,
            event_sec=sec,
            depart_sec=None,
            expected_label="traffic_light",
            has_lead_at_stop=False,
            approach_peak_mps=round(float(row["speed_mps"]), 2),
            osm_node_id=row.get("node_id", ""),
          )
        )

  # Select pure open-highway negative control segments (vEgo >= 25 m/s continuously, no OSM events)
  all_fcam_segs: list[tuple[str, int]] = []
  for d in sorted(realdata.iterdir()):
    if d.is_dir() and "--" in d.name and (d / "fcamera.hevc").exists() and (d / "qlog.zst").exists():
      r, s_str = d.name.rsplit("--", 1)
      key = (r, int(s_str))
      if key not in occupied_segs:
        all_fcam_segs.append(key)

  pure_highway: list[tuple[str, int]] = []
  # Check evenly spaced candidates to avoid scanning all 471 segments twice
  stride = max(1, len(all_fcam_segs) // (max_highway_segs * 4))
  for route, seg in all_fcam_segs[::stride]:
    kin = get_kin(route, seg)
    if len(kin["speeds"]) >= 500 and float(kin["speeds"].min()) >= 25.0:
      pure_highway.append((route, seg))
      if len(pure_highway) >= max_highway_segs:
        break

  return windows, pure_highway, kin_cache


def _draw_tile(tile: ContactTile, thumb_w: int = 672, thumb_h: int = 380) -> Image.Image:
  """Render one annotated contact-sheet tile in memory via Pillow."""
  orig_h, orig_w = tile.frame_rgb.shape[:2]
  sx = thumb_w / float(orig_w)
  sy = thumb_h / float(orig_h)

  header_h = 46
  canvas = Image.new("RGB", (thumb_w, thumb_h + header_h), (20, 24, 30))
  img = Image.fromarray(tile.frame_rgb).resize((thumb_w, thumb_h), Image.Resampling.BILINEAR)
  draw = ImageDraw.Draw(img)

  model_palette = {
    "nanodet_plus_m_416": (56, 189, 248),  # cyan
    "yolox_tiny": (250, 204, 21),          # amber
    "dfine_n": (192, 132, 252),            # violet
  }
  short_names = {
    "nanodet_plus_m_416": "ND",
    "yolox_tiny": "YX",
    "dfine_n": "DF",
  }

  label_y_offset = 0
  for mkey, dets in tile.model_dets.items():
    color = model_palette.get(mkey, (255, 255, 255))
    tag_prefix = short_names.get(mkey, mkey[:2].upper())
    for det in dets:
      x1, y1, x2, y2 = det.box_xyxy
      rx1, ry1 = x1 * sx, y1 * sy
      rx2, ry2 = x2 * sx, y2 * sy
      draw.rectangle([rx1, ry1, rx2, ry2], outline=color, width=2)
      cls_short = "TL" if det.label == "traffic_light" else "STOP"
      col_str = f":{det.light_color}" if det.light_color and det.light_color != "unknown" else ""
      caption = f"{tag_prefix} {cls_short}{col_str} {det.score:.2f}"
      ty = max(2.0, ry1 - 14.0 - label_y_offset)
      draw.rectangle([rx1, ty, rx1 + len(caption) * 6 + 6, ty + 13], fill=(15, 18, 24))
      draw.text((rx1 + 3, ty + 1), caption, fill=color)
    if dets:
      label_y_offset = (label_y_offset + 13) % 26

  canvas.paste(img, (0, header_h))
  hdraw = ImageDraw.Draw(canvas)
  hdraw.text((8, 6), tile.title[:88], fill=(241, 245, 249))
  hdraw.text((8, 25), tile.subtitle[:96], fill=(148, 163, 184))
  return canvas


def _save_contact_grid(tiles: list[ContactTile], out_path: Path, cols: int = 2) -> int:
  if not tiles:
    return 0
  rendered = [_draw_tile(t) for t in tiles]
  tw, th = rendered[0].size
  pad = 8
  rows = (len(rendered) + cols - 1) // cols
  sheet = Image.new("RGB", (cols * tw + (cols + 1) * pad, rows * th + (rows + 1) * pad), (11, 14, 18))
  for idx, im in enumerate(rendered):
    r, c = divmod(idx, cols)
    sheet.paste(im, (pad + c * (tw + pad), pad + r * (th + pad)))
  out_path.parent.mkdir(parents=True, exist_ok=True)
  sheet.save(out_path, format="PNG", optimize=True)
  return len(rendered)


def _write_contact_html(out_dir: Path, grids: list[tuple[str, str, int]], summary: dict[str, Any]) -> Path:
  html_path = out_dir / "index.html"
  sections = []
  for title, filename, count in grids:
    if count == 0:
      continue
    sections.append(
      "".join(
        [
          f"<section><h2>{html.escape(title)} ({count} tiles)</h2>",
          f"<p><a href='{html.escape(filename)}'>{html.escape(filename)}</a></p>",
          f"<img src='{html.escape(filename)}' alt='{html.escape(title)}' style='max-width:100%;border:1px solid #334155;border-radius:6px;'/>",
          "</section>",
        ]
      )
    )
  legend = "".join(
    [
      "<p><strong>Box legend:</strong> ",
      "<span style='color:#38bdf8'>ND = NanoDet-Plus-m (416x416)</span> | ",
      "<span style='color:#facc15'>YX = YOLOX-Tiny (416x416)</span> | ",
      "<span style='color:#c084fc'>DF = D-FINE-N (640x640)</span></p>",
    ]
  )
  body = "".join(
    [
      "<!doctype html><html lang='en'><head><meta charset='utf-8'/>",
      "<title>C4 Detector Spot-Check Contact Sheets</title>",
      "<style>body{background:#0f172a;color:#e2e8f0;font-family:system-ui,sans-serif;margin:24px;line-height:1.45}",
      "a{color:#38bdf8} section{margin-bottom:36px} code{background:#1e293b;padding:2px 6px;border-radius:4px}</style>",
      "</head><body>",
      "<h1>Chunk C4 — Stop-Sign &amp; Traffic-Light Detector Contact Sheets</h1>",
      "<p>Generated locally on <code>build-host</code> without viewing frames in model context. ",
      "All metrics in C4 are reported as <em>proxy, unverified by eye</em> until spot-checked here.</p>",
      legend,
      f"<p>Sample rate: <code>{summary['sample_fps']} FPS</code> | ",
      f"Evaluated road frames: <code>{summary['total_frames_decoded']}</code></p>",
      *sections,
      "</body></html>",
    ]
  )
  html_path.write_text(body, encoding="utf-8")
  return html_path


def benchmark_host_cpu_latency(
  detectors_mt: dict[str, BaseDetector],
  detectors_1t: dict[str, BaseDetector],
  sample_frames: list[np.ndarray],
) -> dict[str, dict[str, float]]:
  """Measure host CPU latency (p50, p95, mean) on real 1344x760 frames."""
  stats: dict[str, dict[str, float]] = {}
  frames = sample_frames[:80]
  if not frames:
    return stats

  for mkey in detectors_mt:
    for mode, det in (("host_default_threads", detectors_mt[mkey]), ("single_thread", detectors_1t[mkey])):
      for wf in frames[:8]:
        det.predict(wf)
      infer_ms = []
      total_ms = []
      color_ms = []
      for f in frames:
        res = det.predict(f)
        infer_ms.append(res.infer_ms)
        total_ms.append(res.total_ms)
        color_ms.append(res.color_ms)
      arr_inf = np.array(infer_ms, dtype=np.float64)
      arr_tot = np.array(total_ms, dtype=np.float64)
      arr_col = np.array(color_ms, dtype=np.float64)
      stats.setdefault(mkey, {}).update(
        {
          f"{mode}_infer_mean_ms": round(float(arr_inf.mean()), 2),
          f"{mode}_infer_p50_ms": round(float(np.percentile(arr_inf, 50)), 2),
          f"{mode}_infer_p95_ms": round(float(np.percentile(arr_inf, 95)), 2),
          f"{mode}_total_mean_ms": round(float(arr_tot.mean()), 2),
          f"{mode}_total_p50_ms": round(float(np.percentile(arr_tot, 50)), 2),
          f"{mode}_total_p95_ms": round(float(np.percentile(arr_tot, 95)), 2),
          f"{mode}_color_mean_ms": round(float(arr_col.mean()), 3),
        }
      )
  return stats


def _earliest_dist_m(
  hit_frames: list[tuple[float, int, float, list[Detection]]],
  win: EvalWindow,
  kin_cache: dict[tuple[str, int], dict[str, Any]],
) -> float:
  if not hit_frames:
    return 0.0
  rt0, sg0, ts0, _ = hit_frames[0]
  if rt0 >= 0.0:
    return 0.0
  if sg0 == win.segment:
    return _distance_to_event_m(kin_cache[(win.route, win.segment)], ts0, win.event_sec)
  d1 = _distance_to_event_m(kin_cache[(win.route, sg0)], ts0, 60.0)
  d2 = _distance_to_event_m(kin_cache[(win.route, win.segment)], 0.0, win.event_sec)
  return d1 + d2


def run_evaluation(
  archive_root: Path = DEFAULT_ARCHIVE_ROOT,
  repo_root: Path = DEFAULT_REPO_ROOT,
  sample_fps: float = 4.0,
) -> dict[str, Any]:
  weights_dir = archive_root / "detector" / "weights"
  out_dir = archive_root / "detector"
  sheets_dir = out_dir / "contact_sheets"
  realdata = archive_root / "realdata"

  model_keys = list(CANDIDATES.keys())
  detectors_mt = {k: create_detector(k, weights_dir, intra_op_threads=0) for k in model_keys}
  detectors_1t = {k: create_detector(k, weights_dir, intra_op_threads=1) for k in model_keys}

  windows, highway_segs, kin_cache = build_eval_plan(archive_root, repo_root)

  # Group required decode intervals per (route, seg) so each HEVC file is decoded once
  seg_intervals: dict[tuple[str, int], list[tuple[float, float]]] = {}
  for w in windows:
    t_start = w.event_sec - (8.5 if w.category == "osm_signal_green_pass" else 11.0)
    t_end = (w.depart_sec + 3.0) if w.depart_sec is not None else (w.event_sec + 3.0)
    if t_start < 0.0 and (realdata / f"{w.route}--{w.segment - 1}" / "fcamera.hevc").exists():
      seg_intervals.setdefault((w.route, w.segment - 1), []).append((max(0.0, 60.0 + t_start), 60.0))
      t_start = 0.0
    seg_intervals.setdefault((w.route, w.segment), []).append((max(0.0, t_start), min(60.5, t_end)))

  for r, s in highway_segs:
    seg_intervals[(r, s)] = [(0.0, 60.5)]

  # Frame result store: (route, seg, frame_idx) -> (ts, {model_key: list[Detection]})
  frame_preds: dict[tuple[str, int, int], tuple[float, dict[str, list[Detection]]]] = {}
  bench_frames: list[np.ndarray] = []
  # Store lightweight candidate tiles for contact sheets
  fp_tiles: list[tuple[float, ContactTile]] = []
  window_best_frames: dict[str, tuple[float, np.ndarray, str, float, dict[str, list[Detection]]]] = {}

  # Index which windows care about each (route, seg)
  seg_to_windows: dict[tuple[str, int], list[tuple[EvalWindow, float]]] = {}
  for w in windows:
    seg_to_windows.setdefault((w.route, w.segment), []).append((w, 0.0))
    t_start = w.event_sec - (8.5 if w.category == "osm_signal_green_pass" else 11.0)
    if t_start < 0.0 and (w.route, w.segment - 1) in seg_intervals:
      seg_to_windows.setdefault((w.route, w.segment - 1), []).append((w, -60.0))

  highway_set = set(highway_segs)
  total_frames_decoded = 0

  for (route, seg), intervals in sorted(seg_intervals.items()):
    min_s = min(iv[0] for iv in intervals)
    max_s = max(iv[1] for iv in intervals)
    vpath = realdata / f"{route}--{seg}" / "fcamera.hevc"
    if not vpath.exists():
      continue

    for sf in decode_sampled_frames(vpath, sample_fps=sample_fps, start_s=min_s, end_s=max_s):
      if not any(iv[0] - 1e-3 <= sf.timestamp_s <= iv[1] + 1e-3 for iv in intervals):
        continue
      total_frames_decoded += 1
      if len(bench_frames) < 80:
        bench_frames.append(sf.rgb)

      mdets = {mkey: detectors_mt[mkey].predict(sf.rgb).detections for mkey in model_keys}
      frame_preds[(route, seg, sf.frame_index)] = (sf.timestamp_s, mdets)

      # Track contact-sheet tile for event windows (prefer frame with highest combined target score)
      for w, time_offset in seg_to_windows.get((route, seg), []):
        rel_to_ev = (sf.timestamp_s + time_offset) - w.event_sec
        t_lo = -8.5 if w.category == "osm_signal_green_pass" else -11.0
        t_hi = ((w.depart_sec - w.event_sec) + 3.0) if w.depart_sec is not None else 3.0
        if not (t_lo <= rel_to_ev <= t_hi):
          continue
        score_sum = sum((d.score for det_list in mdets.values() for d in det_list), 0.0)
        # Prefer frames slightly before event_sec when no model fires so owner sees the approach scene
        proximity_bonus = max(0.0, 0.25 - 0.05 * abs(rel_to_ev + 2.0))
        rank_val = score_sum + proximity_bonus
        prev = window_best_frames.get(w.event_id)
        if prev is None or rank_val > prev[0]:
          window_best_frames[w.event_id] = (rank_val, sf.rgb, f"{route}--{seg}", sf.timestamp_s, mdets)

      # Track false-positive tiles on open-highway negative controls
      if (route, seg) in highway_set:
        max_fp = max((d.score for det_list in mdets.values() for d in det_list), default=0.0)
        if max_fp > 0.0:
          tile = ContactTile(
            category="highway_fp",
            title=f"HIGHWAY FP | {route} seg {seg} @ {sf.timestamp_s:.2f}s",
            subtitle=f"max_score={max_fp:.2f} (open highway >=25 m/s, 0 OSM controls)",
            frame_rgb=sf.rgb,
            model_dets=mdets,
          )
          fp_tiles.append((max_fp, tile))
          fp_tiles.sort(key=lambda x: x[0], reverse=True)
          if len(fp_tiles) > 24:
            fp_tiles.pop()

  latency_stats = benchmark_host_cpu_latency(detectors_mt, detectors_1t, bench_frames)

  # Aggregate proxy accuracy metrics per model
  model_metrics: dict[str, dict[str, Any]] = {}
  episode_records: list[dict[str, Any]] = []

  for mkey in model_keys:
    # 1. OSM-mapped signal stops
    sig_stops = [w for w in windows if w.category == "osm_signal_stop"]
    sig_stops_nolead = [w for w in sig_stops if not w.has_lead_at_stop]
    sig_hit = 0
    sig_nolead_hit = 0
    sig_wrong_cls = 0
    sig_lookahead_m: list[float] = []
    sig_red_on_stop = 0
    sig_green_on_depart = 0
    sig_depart_den = 0

    # 2. OSM-mapped stop signs
    stop_signs = [w for w in windows if w.category == "osm_stop_sign"]
    ss_hit = 0
    ss_wrong_cls = 0
    ss_lookahead_m: list[float] = []

    # 3. OSM-mapped signal pass-throughs at speed (proxy green)
    green_passes = [w for w in windows if w.category == "osm_signal_green_pass"]
    gp_hit = 0
    gp_green_color = 0
    gp_red_color = 0
    gp_lookahead_m: list[float] = []

    # 4. Unmapped no-lead road stops
    unmapped_stops = [w for w in windows if w.category == "unmapped_nolead_stop"]
    um_tl = 0
    um_ss = 0
    um_any = 0

    for w in windows:
      # Gather chronological (rel_sec_to_event, seg, ts_in_seg, list[Detection]) for this window
      w_frames: list[tuple[float, int, float, list[Detection]]] = []
      t_lo = -8.5 if w.category == "osm_signal_green_pass" else -11.0
      t_hi = ((w.depart_sec - w.event_sec) + 3.0) if w.depart_sec is not None else 3.0
      for seg_cand, offset in ((w.segment - 1, -60.0), (w.segment, 0.0)):
        for (r_k, s_k, _f_idx), (ts, mdets) in frame_preds.items():
          if r_k == w.route and s_k == seg_cand:
            rel_t = (ts + offset) - w.event_sec
            if t_lo <= rel_t <= t_hi:
              w_frames.append((rel_t, seg_cand, ts, mdets[mkey]))
      w_frames.sort(key=lambda x: x[0])

      tl_frames = [(rt, sg, ts, [d for d in ds if d.label == "traffic_light"]) for rt, sg, ts, ds in w_frames]
      tl_frames = [x for x in tl_frames if x[3]]
      ss_frames = [(rt, sg, ts, [d for d in ds if d.label == "stop_sign"]) for rt, sg, ts, ds in w_frames]
      ss_frames = [x for x in ss_frames if x[3]]

      if w.category == "osm_signal_stop":
        has_tl = len(tl_frames) > 0
        has_ss = len(ss_frames) > 0
        if has_tl:
          sig_hit += 1
          if not w.has_lead_at_stop:
            sig_nolead_hit += 1
          sig_lookahead_m.append(_earliest_dist_m(tl_frames, w, kin_cache))
        if has_ss and not has_tl:
          sig_wrong_cls += 1

        # Colour check during approach/stopped [t_stop - 6s, min(t_stop + 4s, depart - 1s)]
        stop_end_rel = (w.depart_sec - w.event_sec - 1.0) if w.depart_sec is not None else 3.0
        stop_colors = [
          d.light_color
          for rt, _, _, ds in tl_frames
          if -6.0 <= rt <= max(1.0, stop_end_rel)
          for d in ds
        ]
        if not w.has_lead_at_stop and any(c in ("red", "yellow") for c in stop_colors):
          sig_red_on_stop += 1

        if w.depart_sec is not None and not w.has_lead_at_stop:
          sig_depart_den += 1
          dep_rel = w.depart_sec - w.event_sec
          dep_colors = [
            d.light_color
            for rt, _, _, ds in tl_frames
            if (dep_rel - 2.5) <= rt <= (dep_rel + 3.0)
            for d in ds
          ]
          if "green" in dep_colors:
            sig_green_on_depart += 1

      elif w.category == "osm_stop_sign":
        has_ss = len(ss_frames) > 0
        has_tl = len(tl_frames) > 0
        if has_ss:
          ss_hit += 1
          ss_lookahead_m.append(_earliest_dist_m(ss_frames, w, kin_cache))
        if has_tl and not has_ss:
          ss_wrong_cls += 1

      elif w.category == "osm_signal_green_pass":
        if tl_frames:
          gp_hit += 1
          gp_lookahead_m.append(_earliest_dist_m(tl_frames, w, kin_cache))
          pass_colors = [d.light_color for _, _, _, ds in tl_frames for d in ds]
          if "green" in pass_colors:
            gp_green_color += 1
          elif "red" in pass_colors:
            gp_red_color += 1

      elif w.category == "unmapped_nolead_stop":
        if tl_frames:
          um_tl += 1
        if ss_frames:
          um_ss += 1
        if tl_frames or ss_frames:
          um_any += 1

      if mkey == model_keys[0]:
        episode_records.append(
          {
            "event_id": w.event_id,
            "category": w.category,
            "route": w.route,
            "segment": w.segment,
            "event_sec": w.event_sec,
            "has_lead_at_stop": w.has_lead_at_stop,
            "approach_peak_mps": w.approach_peak_mps,
            "osm_node_id": w.osm_node_id,
          }
        )

    # 5. Open-highway negative controls
    hw_frames = 0
    hw_fp_tl_frames = 0
    hw_fp_ss_frames = 0
    for (r_k, s_k, _), (_, mdets) in frame_preds.items():
      if (r_k, s_k) in highway_set:
        hw_frames += 1
        ds = mdets[mkey]
        if any(d.label == "traffic_light" for d in ds):
          hw_fp_tl_frames += 1
        if any(d.label == "stop_sign" for d in ds):
          hw_fp_ss_frames += 1

    hw_hours = (hw_frames / sample_fps) / 3600.0 if hw_frames > 0 else 1.0
    model_metrics[mkey] = {
      "status": "proxy, unverified by eye",
      "osm_signal_stops": {
        "n_all": len(sig_stops),
        "hits_all": sig_hit,
        "proxy_recall_all": round(sig_hit / max(len(sig_stops), 1), 3),
        "n_no_lead": len(sig_stops_nolead),
        "hits_no_lead": sig_nolead_hit,
        "proxy_recall_no_lead": round(sig_nolead_hit / max(len(sig_stops_nolead), 1), 3),
        "stop_sign_misclass": sig_wrong_cls,
        "median_lookahead_m": round(float(np.median(sig_lookahead_m)), 1) if sig_lookahead_m else 0.0,
        "red_or_yellow_while_stopped_nolead": f"{sig_red_on_stop}/{len(sig_stops_nolead)}",
        "green_near_departure_nolead": f"{sig_green_on_depart}/{sig_depart_den}",
      },
      "osm_signal_green_passes": {
        "n": len(green_passes),
        "hits": gp_hit,
        "proxy_recall": round(gp_hit / max(len(green_passes), 1), 3),
        "green_color_hits": gp_green_color,
        "red_color_false": gp_red_color,
        "green_among_detected": round(gp_green_color / max(gp_hit, 1), 3),
        "median_lookahead_m": round(float(np.median(gp_lookahead_m)), 1) if gp_lookahead_m else 0.0,
      },
      "osm_stop_signs": {
        "n": len(stop_signs),
        "hits": ss_hit,
        "proxy_recall": round(ss_hit / max(len(stop_signs), 1), 3),
        "traffic_light_misclass": ss_wrong_cls,
        "median_lookahead_m": round(float(np.median(ss_lookahead_m)), 1) if ss_lookahead_m else 0.0,
      },
      "unmapped_nolead_road_stops": {
        "n": len(unmapped_stops),
        "any_control_detected": um_any,
        "stop_sign_detected": um_ss,
        "traffic_light_detected": um_tl,
      },
      "open_highway_negatives": {
        "n_segments": len(highway_segs),
        "n_frames": hw_frames,
        "highway_minutes": round((hw_frames / sample_fps) / 60.0, 1),
        "fp_stop_sign_frames": hw_fp_ss_frames,
        "fp_stop_sign_per_1k_frames": round(1000.0 * hw_fp_ss_frames / max(hw_frames, 1), 2),
        "fp_stop_sign_per_hour": round(hw_fp_ss_frames / hw_hours, 1),
        "fp_traffic_light_frames": hw_fp_tl_frames,
        "fp_traffic_light_per_1k_frames": round(1000.0 * hw_fp_tl_frames / max(hw_frames, 1), 2),
        "fp_traffic_light_per_hour": round(hw_fp_tl_frames / hw_hours, 1),
      },
    }

  # Build contact sheets by category
  cat_tiles: dict[str, list[ContactTile]] = {
    "osm_stop_sign": [],
    "osm_signal_stop": [],
    "osm_signal_green_pass": [],
    "unmapped_nolead_stop": [],
  }
  for w in windows:
    best = window_best_frames.get(w.event_id)
    if best is None:
      continue
    _, rgb, seg_label, ts, mdets = best
    lead_str = "lead" if w.has_lead_at_stop else "no-lead"
    cat_tiles[w.category].append(
      ContactTile(
        category=w.category,
        title=f"{w.category} | {seg_label} @ {ts:.2f}s (ev {w.event_sec:.1f}s)",
        subtitle=f"{lead_str}, v_peak={w.approach_peak_mps:.1f} m/s, osm_node={w.osm_node_id or 'none'}",
        frame_rgb=rgb,
        model_dets=mdets,
      )
    )

  grid_specs = [
    ("OSM-Mapped Stop Signs", "stop_signs_grid.png", cat_tiles["osm_stop_sign"][:12]),
    ("OSM-Mapped Traffic-Signal Stops", "signal_stops_grid.png", cat_tiles["osm_signal_stop"][:18]),
    ("OSM-Mapped Green Signal Pass-Throughs", "signal_green_passes_grid.png", cat_tiles["osm_signal_green_pass"][:20]),
    ("Unmapped No-Lead Road Stops", "unmapped_nolead_stops_grid.png", cat_tiles["unmapped_nolead_stop"][:18]),
    ("Open-Highway False Positives (>= 25 m/s)", "highway_false_positives_grid.png", [t for _, t in fp_tiles[:18]]),
  ]
  rendered_grids: list[tuple[str, str, int]] = []
  for title, fname, tiles in grid_specs:
    cnt = _save_contact_grid(tiles, sheets_dir / fname, cols=2)
    rendered_grids.append((title, fname, cnt))

  summary = {
    "evaluation_note": "All precision/recall/agreement figures are proxy, unverified by eye until owner spot-checks contact_sheets/index.html.",
    "sample_fps": sample_fps,
    "source_fps": COMMA_CAMERA_FPS,
    "total_frames_decoded": total_frames_decoded,
    "candidates": {k: asdict(v) for k, v in CANDIDATES.items()},
    "host_cpu_latency": latency_stats,
    "proxy_accuracy": model_metrics,
    "highway_segments": [f"{r}--{s}" for r, s in highway_segs],
    "evaluated_episodes_count": len(episode_records),
    "contact_sheets_dir": str(sheets_dir),
  }
  html_path = _write_contact_html(sheets_dir, rendered_grids, summary)
  summary["contact_sheet_html"] = str(html_path)

  out_dir.mkdir(parents=True, exist_ok=True)
  (out_dir / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
  return summary


def main() -> None:
  parser = argparse.ArgumentParser(description="Run offline C4 detector feasibility evaluation.")
  parser.add_argument("--archive-root", type=Path, default=DEFAULT_ARCHIVE_ROOT)
  parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
  parser.add_argument("--sample-fps", type=float, default=4.0)
  args = parser.parse_args()

  summary = run_evaluation(args.archive_root, args.repo_root, args.sample_fps)
  print(f"Decoded {summary['total_frames_decoded']} road frames at {summary['sample_fps']} FPS.")
  print(f"Saved metrics to {args.archive_root / 'detector' / 'results.json'}")
  print(f"Saved contact sheets to {summary['contact_sheet_html']}")


if __name__ == "__main__":
  main()
