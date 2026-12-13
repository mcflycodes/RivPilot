"""Bounded offline evaluation of candidate stop-sign and traffic-light detectors.

Inputs: C3's OSM coverage CSVs (`stops.csv`, `unmapped-stops.csv`, `crossings.csv`,
optional `crossing-review.csv`), per-segment `qlog.zst` (speed, lead) and `fcamera.hevc`.

Ground truth is a proxy: an OSM-mapped control the truck stopped at or passed. All
accuracy figures are "proxy, unverified by eye" until someone checks the contact sheet.

Privacy: frames are decoded and scored locally (PyAV + ONNXRuntime CPU). Only metrics and
progress text go to stdout; frames go only into local PNG contact sheets under
`<archive>/detector/contact_sheets/`.

Budget: `--max-wall-s` is a soft budget with cooperative cancellation. No new segment is
started after it, segments still decoding stop at their next frame and are discarded (counted
as partial). If a worker has still not responded `--hard-grace-s` after the budget, the pool is
abandoned: its threads are not joined, the results are written from what completed, and the CLI
exits with code 3 through `os._exit` so the stuck threads cannot block the exit (a blocked decoder
or ONNXRuntime call cannot be interrupted from Python). The external `timeout` remains the hard
stop; keep it.

Exact command (repo root, 8 host threads = workers x (ORT + decode threads), hard stop after 30 minutes):

  timeout 1800 python -m tools.rivpilot.detector.evaluate \\
    --archive-root <archive> --repo-root <repo> --workers 2 --ort-threads 2 --decode-threads 2 \\
    --sample-fps 4 --max-wall-s 1500
"""

import argparse
import csv
import html
import json
import math
import os
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from tools.rivpilot.detector.models import (
  CANDIDATES,
  COMMA_FRAME_BUDGET_MS,
  DM_MODEL_MS,
  DRIVING_MODEL_MS,
  BaseDetector,
  Detection,
  create_detector,
)
from tools.rivpilot.detector.video import COMMA_CAMERA_FPS, decode_sampled_frames

DEFAULT_ARCHIVE_ROOT = Path("./archive")
DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ROUTES = ("f0000002", "f0000004", "f000000b", "f0000006")

SEG_S = 60.0
SCORE_FLOOR = 0.25  # detectors run at this floor; thresholds are swept afterwards
THRESHOLDS = (0.3, 0.4, 0.5, 0.6)
GATE_M = 150.0  # a detection counts only within this many metres before the control (or after it)
EPISODE_GAP_S = 1.0  # detection frames closer than this form one episode / count as adjacent
MATCH_MIN_IOU = 0.1  # boxes in adjacent frames are the same object at this IoU (or centre-inside)
HIGHWAY_MIN_MPS = 20.0  # highway negatives never drop below this speed (about 45 mph)
NIGHT_LUMA = 60.0  # median frame mean-luma (0..255) below this marks a window or segment as night
THUMB_W, THUMB_H = 672, 380

CATEGORIES = ("osm_signal_stop", "osm_signal_green_pass", "osm_stop_sign", "unmapped_nolead_stop")
TARGET_LABEL = {"osm_signal_stop": "traffic_light", "osm_signal_green_pass": "traffic_light", "osm_stop_sign": "stop_sign"}


@dataclass
class EvalWindow:
  event_id: str
  category: str
  route: str
  segment: int
  event_sec: float
  depart_sec: float | None
  has_lead_at_stop: bool
  approach_peak_mps: float
  osm_node_id: str = ""
  review_note: str = ""

  @property
  def t_event(self) -> float:
    """Approximate route time (segment * 60 s + seconds into segment)."""
    return self.segment * SEG_S + self.event_sec

  def rel_ranges(self) -> list[tuple[float, float]]:
    """Seconds relative to the event that get sampled: approach, a capped dwell, and departure."""
    if self.category == "osm_signal_green_pass":
      return [(-8.5, 2.0)]
    ranges = [(-11.0, 3.0)]
    if self.depart_sec is None:
      if self.category != "osm_stop_sign":
        ranges.append((3.0, 12.0))
      return ranges
    dep = self.depart_sec - self.event_sec
    dwell_end = min(dep - 3.0, 20.0)
    if dwell_end > 3.0:
      ranges.append((3.0, dwell_end))
    ranges.append((max(3.0, dep - 3.0), dep + 3.0))
    return ranges

  def contains(self, t_abs: float) -> bool:
    rel = t_abs - self.t_event
    return any(lo - 1e-3 <= rel <= hi + 1e-3 for lo, hi in self.rel_ranges())


@dataclass
class FrameRecord:
  t_abs: float
  segment: int
  ts: float
  dets: dict[str, list[Detection]]
  luma: float = 128.0


@dataclass
class ContactTile:
  category: str
  title: str
  subtitle: str
  thumb_rgb: np.ndarray
  orig_wh: tuple[int, int]
  model_dets: dict[str, list[Detection]]


@dataclass
class SegmentResult:
  route: str
  segment: int
  frames: list[FrameRecord] = field(default_factory=list)
  tile_candidates: dict[tuple[str, str], tuple[float, ContactTile]] = field(default_factory=dict)
  bench_frames: list[np.ndarray] = field(default_factory=list)
  seconds: float = 0.0
  cancelled: bool = False


# --------------------------------------------------------------------------- pure helpers


def split_abs_range_by_segment(t0: float, t1: float) -> list[tuple[int, float, float]]:
  """Split an absolute route-time range into (segment, start_s, end_s) pieces."""
  out: list[tuple[int, float, float]] = []
  if t1 <= t0:
    return out
  seg = int(math.floor(max(t0, 0.0) / SEG_S))
  while seg * SEG_S < t1:
    lo = max(t0, seg * SEG_S) - seg * SEG_S
    hi = min(t1, (seg + 1) * SEG_S) - seg * SEG_S
    if hi > lo:
      out.append((seg, round(lo, 3), round(hi, 3)))
    seg += 1
  return out


def count_episodes(times: list[float], gap_s: float = EPISODE_GAP_S, min_frames: int = 1) -> int:
  """Number of clusters of timestamps (gaps > `gap_s` split them) with at least `min_frames` members."""
  if not times:
    return 0
  ts = sorted(times)
  sizes = [1]
  for a, b in zip(ts, ts[1:], strict=False):
    if b - a > gap_s:
      sizes.append(1)
    else:
      sizes[-1] += 1
  return sum(1 for n in sizes if n >= min_frames)


def max_score(dets: list[Detection], label: str) -> float:
  return max((d.score for d in dets if d.label == label), default=0.0)


def box_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
  ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
  iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
  inter = ix * iy
  union = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1]) + max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1]) - inter
  return inter / union if union > 0.0 else 0.0


def boxes_match(a: tuple[float, float, float, float], b: tuple[float, float, float, float], min_iou: float = MATCH_MIN_IOU) -> bool:
  """Same object across two nearby frames: IoU >= min_iou, or either box's centre inside the other."""
  if box_iou(a, b) >= min_iou:
    return True
  for src, dst in ((a, b), (b, a)):
    cx, cy = 0.5 * (src[0] + src[2]), 0.5 * (src[1] + src[3])
    if dst[0] <= cx <= dst[2] and dst[1] <= cy <= dst[3]:
      return True
  return False


def _scored_boxes(fr: FrameRecord, mkey: str, label: str, thr: float) -> list[tuple[float, float, float, float]]:
  return [d.box_xyxy for d in fr.dets[mkey] if d.label == label and d.score >= thr]


def persistent_hit(frames: list[FrameRecord], mkey: str, label: str, thr: float, gap_s: float = EPISODE_GAP_S) -> bool:
  """Two detections of the same object at most `gap_s` apart (frames sorted by time)."""
  prev: tuple[float, list[tuple[float, float, float, float]]] | None = None
  for fr in sorted(frames, key=lambda f: f.t_abs):
    boxes = _scored_boxes(fr, mkey, label, thr)
    if not boxes:
      continue
    if prev is not None and fr.t_abs - prev[0] <= gap_s and any(boxes_match(a, b) for a in prev[1] for b in boxes):
      return True
    prev = (fr.t_abs, boxes)
  return False


def count_persistent_episodes(keyed_frames: list[tuple[float, FrameRecord]], mkey: str, label: str, thr: float, gap_s: float = EPISODE_GAP_S) -> int:
  """Episodes (clusters of detection frames split by gaps > gap_s) in which some adjacent pair shows the same object."""
  episodes = 0
  cluster: list[tuple[float, list[tuple[float, float, float, float]]]] = []
  for t, fr in sorted(keyed_frames, key=lambda x: x[0]):
    boxes = _scored_boxes(fr, mkey, label, thr)
    if not boxes:
      continue
    if cluster and t - cluster[-1][0] > gap_s:
      episodes += int(any(boxes_match(a, b) for (_, p), (_, q) in zip(cluster, cluster[1:], strict=False) for a in p for b in q))
      cluster = []
    cluster.append((t, boxes))
  if cluster:
    episodes += int(any(boxes_match(a, b) for (_, p), (_, q) in zip(cluster, cluster[1:], strict=False) for a in p for b in q))
  return episodes


def frame_luma(rgb: np.ndarray) -> float:
  """Mean BT.601 luma of a 1/8-subsampled frame: a lighting statistic, not an image."""
  sub = rgb[::8, ::8].astype(np.float32)
  return round(float((0.299 * sub[..., 0] + 0.587 * sub[..., 1] + 0.114 * sub[..., 2]).mean()), 1)


def lighting_of(lumas: list[float]) -> str:
  return "unknown" if not lumas else ("night" if float(np.median(lumas)) < NIGHT_LUMA else "day")


def majority_colour(colours: list[str | None]) -> str | None:
  """Most common known light colour (ties: red > yellow > green); None if none is known."""
  known = [c for c in colours if c in ("red", "yellow", "green")]
  if not known:
    return None
  return max(("red", "yellow", "green"), key=lambda c: (known.count(c), -("red", "yellow", "green").index(c)))


def recall_at(scores: list[float], thresholds: tuple[float, ...] = THRESHOLDS) -> dict[str, float]:
  n = max(len(scores), 1)
  return {f"{t:.1f}": round(sum(1 for s in scores if s >= t) / n, 3) for t in thresholds}


class RouteKinematics:
  """Route-time speed/lead arrays assembled from per-segment qlogs, with distance lookups."""

  def __init__(self) -> None:
    self.t = np.zeros(0)
    self.v = np.zeros(0)
    self.lead = np.zeros(0, dtype=bool)
    self._cum = np.zeros(0)

  def add(self, seg: int, kin: dict[str, np.ndarray]) -> None:
    if len(kin["times"]) == 0:
      return
    t = np.concatenate([self.t, kin["times"].astype(np.float64) + seg * SEG_S])
    order = np.argsort(t, kind="stable")
    self.t = t[order]
    self.v = np.concatenate([self.v, kin["speeds"].astype(np.float64)])[order]
    self.lead = np.concatenate([self.lead, kin["leads"]])[order]
    if len(self.t) >= 2:
      self._cum = np.concatenate([[0.0], np.cumsum(0.5 * (self.v[1:] + self.v[:-1]) * np.diff(self.t))])
    else:
      self._cum = np.zeros(len(self.t))

  def odo(self, t_abs: float) -> float:
    if len(self.t) < 2:
      return float("nan")
    return float(np.interp(t_abs, self.t, self._cum))

  def dist_before(self, t_abs: float, t_event: float) -> float:
    """Metres travelled from `t_abs` to `t_event` (0 at or after the event; NaN if unknown)."""
    if t_abs >= t_event:
      return 0.0
    if len(self.t) < 2 or t_abs < self.t[0] - 1.0 or t_event > self.t[-1] + 1.0:
      return float("nan")
    return max(0.0, self.odo(t_event) - self.odo(t_abs))

  def window_stats(self, t_event: float) -> tuple[bool, float]:
    """(lead within 22 m near the stop, peak speed over the 15 s before it)."""
    if len(self.t) == 0:
      return False, 0.0
    near = (self.t >= t_event - 2.0) & (self.t <= t_event + 3.0)
    pre = (self.t >= t_event - 15.0) & (self.t <= t_event)
    return bool(np.any(self.lead[near])), round(float(self.v[pre].max()) if np.any(pre) else 0.0, 2)

  def depart_after(self, t_event: float, max_wait_s: float = 120.0) -> float | None:
    mask = (self.t >= t_event) & (self.t <= t_event + max_wait_s) & (self.v > 0.8)
    return float(self.t[mask][0]) if np.any(mask) else None

  def min_speed(self, t0: float, t1: float) -> float:
    m = (self.t >= t0) & (self.t <= t1)
    return float(self.v[m].min()) if np.any(m) else 0.0


# --------------------------------------------------------------------------- qlog parsing


def _load_capnp_log(repo_root: Path) -> Any:
  import capnp

  capnp.remove_import_hook()
  return capnp.load(
    str(repo_root / "openpilot/cereal/log.capnp"),
    imports=[
      str(repo_root / "openpilot/cereal"),
      str(repo_root / "openpilot/cereal/include"),
      str(repo_root / "opendbc_repo/opendbc/car"),
    ],
  )


def _parse_segment_kinematics(qlog_path: Path, log_capnp: Any) -> dict[str, np.ndarray]:
  """Speed and lead (radar leadOne within 22 m) per carState sample of one segment qlog.

  Times are seconds from the segment's `startOfRoute`/`startOfSegment` sentinel, as C3's
  coverage CSVs use. (A qlog's first event is `initData`, stamped at route start, so it
  must not be used as the segment's zero.)
  """
  import capnp
  import zstandard as zstd

  with open(qlog_path, "rb") as fh:
    raw = zstd.ZstdDecompressor().stream_reader(fh).read()
  start: float | None = None
  first_other: float | None = None
  times: list[float] = []
  speeds: list[float] = []
  leads: list[bool] = []
  cur_lead = False
  try:
    for ev in log_capnp.Event.read_multiple_bytes(raw):
      w = ev.which()
      t = ev.logMonoTime * 1e-9
      if w == "initData":
        continue
      if first_other is None:
        first_other = t
      if w == "sentinel" and start is None and str(ev.sentinel.type) in ("startOfRoute", "startOfSegment"):
        start = t
      elif w == "radarState":
        l1 = ev.radarState.leadOne
        cur_lead = bool(l1.present) and float(l1.dRel) < 22.0
      elif w == "carState":
        times.append(t)
        speeds.append(float(ev.carState.vEgo))
        leads.append(cur_lead)
  except capnp.KjException:
    pass
  t0 = start if start is not None else (first_other or 0.0)
  return {
    "times": np.array(times, dtype=np.float64) - t0,
    "speeds": np.array(speeds, dtype=np.float64),
    "leads": np.array(leads, dtype=bool),
  }


# --------------------------------------------------------------------------- plan


def _route_full(name: str, routes: tuple[str, ...]) -> bool:
  return any(name.startswith(r) for r in routes)


def _read_csv(path: Path) -> list[dict[str, str]]:
  if not path.exists():
    return []
  with open(path, newline="") as fh:
    return list(csv.DictReader(fh))


def _even_pick(items: list[Any], k: int) -> list[Any]:
  if len(items) <= k:
    return list(items)
  idx = sorted({int(i) for i in np.linspace(0, len(items) - 1, num=k)})
  return [items[i] for i in idx]


def build_eval_plan(
  archive_root: Path,
  repo_root: Path,
  routes: tuple[str, ...] = DEFAULT_ROUTES,
  stop_sign_all_routes: bool = True,
  max_green_passes: int = 20,
  max_unmapped: int = 15,
  max_highway_segs: int = 6,
  log: Any = print,
) -> tuple[list[EvalWindow], list[tuple[str, int]], dict[str, RouteKinematics]]:
  realdata = archive_root / "realdata"
  osm = archive_root / "osm-coverage"
  log_capnp = _load_capnp_log(repo_root)
  kin_by_route: dict[str, RouteKinematics] = {}
  loaded: set[tuple[str, int]] = set()

  def has_fcam(route: str, seg: int) -> bool:
    return (realdata / f"{route}--{seg}" / "fcamera.hevc").exists()

  def kin(route: str, segs: list[int]) -> RouteKinematics:
    rk = kin_by_route.setdefault(route, RouteKinematics())
    for s in segs:
      if (route, s) in loaded or s < 0:
        continue
      loaded.add((route, s))
      qp = realdata / f"{route}--{s}" / "qlog.zst"
      if qp.exists():
        rk.add(s, _parse_segment_kinematics(qp, log_capnp))
    return rk

  reviews = {(r["route"], int(r["segment"]), r["node_id"]): r["outcome"] for r in _read_csv(osm / "crossing-review.csv")}
  windows: list[EvalWindow] = []
  event_segs: set[tuple[str, int]] = set()
  stop_sign_seen: set[tuple[str, str, int]] = set()

  def wants(route: str, category: str) -> bool:
    return _route_full(route, routes) or (category == "osm_stop_sign" and stop_sign_all_routes)

  def add(category: str, row: dict[str, str], source: str, depart: bool) -> None:
    route, seg, sec = row["route"], int(row["segment"]), float(row["second"])
    if not has_fcam(route, seg):
      return
    rk = kin(route, [seg - 1, seg, seg + 1])
    t_ev = seg * SEG_S + sec
    has_lead, peak = rk.window_stats(t_ev)
    if category == "osm_signal_green_pass":
      has_lead, peak = False, round(float(row["speed_mps"]), 2)
    if category == "unmapped_nolead_stop" and (has_lead or peak < 4.0):
      return
    dep_abs = rk.depart_after(t_ev) if depart else None
    node = row.get("node_id", "") or ""
    windows.append(
      EvalWindow(
        event_id=f"{source}_{route[:8]}_{seg}_{sec:.1f}",
        category=category,
        route=route,
        segment=seg,
        event_sec=sec,
        depart_sec=None if dep_abs is None else round(dep_abs - seg * SEG_S, 2),
        has_lead_at_stop=has_lead,
        approach_peak_mps=peak,
        osm_node_id=node,
        review_note=reviews.get((route, seg, node), ""),
      )
    )

  stops = _read_csv(osm / "stops.csv")
  for row in stops:
    event_segs.add((row["route"], int(row["segment"])))
  for row in stops:
    cls = row["classification"]
    if cls == "signal" and wants(row["route"], "osm_signal_stop"):
      add("osm_signal_stop", row, "sigstop", depart=True)
    elif cls == "stop" and wants(row["route"], "osm_stop_sign"):
      stop_sign_seen.add((row["route"], row.get("node_id", ""), int(row["segment"])))
      add("osm_stop_sign", row, "stopsign", depart=True)

  unmapped_rows = _read_csv(osm / "unmapped-stops.csv") or [r for r in stops if r["classification"] == "unmapped"]
  unmapped_rows = [r for r in unmapped_rows if wants(r["route"], "unmapped_nolead_stop")]
  n_before = len(windows)
  for row in unmapped_rows:
    add("unmapped_nolead_stop", row, "unmapped", depart=True)
  um = windows[n_before:]
  windows[n_before:] = _even_pick(um, max_unmapped)

  crossings = _read_csv(osm / "crossings.csv")
  green_rows: list[dict[str, str]] = []
  for row in crossings:
    event_segs.add((row["route"], int(row["segment"])))
    if row["kind"] == "stop" and wants(row["route"], "osm_stop_sign"):
      key = (row["route"], row.get("node_id", ""), int(row["segment"]))
      if key in stop_sign_seen:
        continue
      stop_sign_seen.add(key)
      add("osm_stop_sign", row, "stopcross", depart=False)
    elif (
      row["kind"] == "signal"
      and row["at_speed"] == "True"
      and float(row["speed_mps"]) >= 8.0
      and wants(row["route"], "osm_signal_green_pass")
    ):
      green_rows.append(row)
  for row in _even_pick(green_rows, max_green_passes):
    add("osm_signal_green_pass", row, "greenpass", depart=False)

  # Open-highway negatives on the target routes: no OSM event within +/-1 segment, fast throughout.
  blocked = {(r, s + d) for r, s in event_segs for d in (-1, 0, 1)}
  cands: list[tuple[str, int]] = []
  for d in sorted(realdata.iterdir()):
    if "--" not in d.name or not _route_full(d.name, routes):
      continue
    route, s_str = d.name.rsplit("--", 1)
    key = (route, int(s_str))
    if key not in blocked and (d / "fcamera.hevc").exists() and (d / "qlog.zst").exists():
      cands.append(key)
  qualifying: list[tuple[str, int]] = []
  for r, s in sorted(cands):
    rk = kin(r, [s])
    m = (rk.t >= s * SEG_S) & (rk.t < (s + 1) * SEG_S)
    if np.sum(m) >= 300 and float(rk.v[m].min()) >= HIGHWAY_MIN_MPS:
      qualifying.append((r, s))
  # Spread the pick across routes so day and night drives are both represented.
  q_routes = sorted({r for r, _ in qualifying})
  per_route = math.ceil(max_highway_segs / max(len(q_routes), 1))
  highway = []
  for r in q_routes:
    highway += _even_pick([k for k in qualifying if k[0] == r], per_route)
  highway = highway[:max_highway_segs]
  scanned = len(cands)
  log(
    f"plan: {len(windows)} event windows; highway negatives {len(highway)} of {len(qualifying)} qualifying "
    + f"(>= {HIGHWAY_MIN_MPS} m/s throughout; scanned {scanned} segments)"
  )
  return windows, highway, kin_by_route


# --------------------------------------------------------------------------- contact sheet


MODEL_PALETTE = {"nanodet_plus_m_416": (56, 189, 248), "yolox_tiny": (250, 204, 21), "dfine_n": (192, 132, 252)}
SHORT_NAMES = {"nanodet_plus_m_416": "ND", "yolox_tiny": "YX", "dfine_n": "DF"}


def _thumb(frame_rgb: np.ndarray) -> np.ndarray:
  return np.asarray(Image.fromarray(frame_rgb).resize((THUMB_W, THUMB_H), Image.Resampling.BILINEAR))


def _draw_tile(tile: ContactTile, min_score: float) -> Image.Image:
  sx = THUMB_W / float(tile.orig_wh[0])
  sy = THUMB_H / float(tile.orig_wh[1])
  header_h = 46
  canvas = Image.new("RGB", (THUMB_W, THUMB_H + header_h), (20, 24, 30))
  img = Image.fromarray(tile.thumb_rgb).copy()
  draw = ImageDraw.Draw(img)
  for mkey, dets in tile.model_dets.items():
    color = MODEL_PALETTE.get(mkey, (255, 255, 255))
    for det in dets:
      if det.score < min_score:
        continue
      x1, y1, x2, y2 = det.box_xyxy
      draw.rectangle([x1 * sx, y1 * sy, x2 * sx, y2 * sy], outline=color, width=2)
      col = f":{det.light_color}" if det.light_color and det.light_color != "unknown" else ""
      cap = f"{SHORT_NAMES.get(mkey, mkey[:2])} {'TL' if det.label == 'traffic_light' else 'STOP'}{col} {det.score:.2f}"
      ty = max(2.0, y1 * sy - 14.0)
      draw.rectangle([x1 * sx, ty, x1 * sx + len(cap) * 6 + 6, ty + 13], fill=(15, 18, 24))
      draw.text((x1 * sx + 3, ty + 1), cap, fill=color)
  canvas.paste(img, (0, header_h))
  hdraw = ImageDraw.Draw(canvas)
  hdraw.text((8, 6), tile.title[:100], fill=(241, 245, 249))
  hdraw.text((8, 25), tile.subtitle[:110], fill=(148, 163, 184))
  return canvas


def _save_contact_grid(tiles: list[ContactTile], out_path: Path, min_score: float, cols: int = 2) -> int:
  if not tiles:
    return 0
  rendered = [_draw_tile(t, min_score) for t in tiles]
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


def _write_contact_html(out_dir: Path, grids: list[tuple[str, str, int, str]], summary: dict[str, Any]) -> Path:
  html_path = out_dir / "index.html"
  sections = []
  for title, filename, count, note in grids:
    if count == 0:
      continue
    sections.append(
      f"<section><h2>{html.escape(title)} ({count} tiles)</h2><p>{html.escape(note)}</p>"
      + f"<img src='{html.escape(filename)}' alt='{html.escape(title)}' style='max-width:100%;border:1px solid #334155'/></section>"
    )
  body = "".join(
    [
      "<!doctype html><html lang='en'><head><meta charset='utf-8'/><title>C4 detector spot-check</title>",
      "<style>body{background:#0f172a;color:#e2e8f0;font-family:system-ui,sans-serif;margin:24px;line-height:1.45}",
      "section{margin-bottom:36px} code{background:#1e293b;padding:2px 6px;border-radius:4px}</style></head><body>",
      "<h1>C4 stop-sign / traffic-light detector: spot-check sample</h1>",
      "<p>Generated locally; no frame was viewed by the agent. Every accuracy figure in <code>results.md</code> is ",
      "<em>proxy, unverified by eye</em> until checked here. Tiles are a stratified sample: for each category, events ",
      "NanoDet-Plus caught and events it missed (at its default threshold), plus the highest-scoring highway false positives.</p>",
      "<p><strong>Boxes:</strong> <span style='color:#38bdf8'>ND = NanoDet-Plus-m 416</span> | ",
      "<span style='color:#facc15'>YX = YOLOX-Tiny 416</span> | <span style='color:#c084fc'>DF = D-FINE-N 640</span>. ",
      f"Boxes drawn at score &ge; {summary['tile_min_score']}.</p>",
      "<p><strong>What to check:</strong> is there really a signal / stop sign in view? Are boxes on it? ",
      "Is the light colour label right? Are highway boxes on something that is not a control?</p>",
      f"<p>Sample rate <code>{summary['sample_fps']} fps</code>; frames scored <code>{summary['total_frames_decoded']}</code>.</p>",
      *sections,
      "</body></html>",
    ]
  )
  html_path.write_text(body, encoding="utf-8")
  return html_path


# --------------------------------------------------------------------------- latency


def benchmark_host_cpu_latency(weights_dir: Path, frames: list[np.ndarray], n: int = 30) -> dict[str, dict[str, float]]:
  """Per-frame host CPU latency (1 and 4 ORT threads) on real 1344x760 frames, after the pool is idle."""
  stats: dict[str, dict[str, float]] = {}
  frames = frames[:n]
  if not frames:
    return stats
  for mkey in CANDIDATES:
    for mode, threads in (("1t", 1), ("4t", 4)):
      det = create_detector(mkey, weights_dir, score_thresh=SCORE_FLOOR, intra_op_threads=threads)
      for f in frames[:5]:
        det.predict(f)
      res = [det.predict(f) for f in frames]
      inf = np.array([r.infer_ms for r in res])
      tot = np.array([r.total_ms for r in res])
      stats.setdefault(mkey, {}).update(
        {
          f"{mode}_infer_p50_ms": round(float(np.percentile(inf, 50)), 1),
          f"{mode}_infer_p95_ms": round(float(np.percentile(inf, 95)), 1),
          f"{mode}_total_p50_ms": round(float(np.percentile(tot, 50)), 1),
          f"{mode}_total_p95_ms": round(float(np.percentile(tot, 95)), 1),
        }
      )
  return stats


# --------------------------------------------------------------------------- metrics


def compute_metrics(
  windows: list[EvalWindow],
  frames_by_route: dict[str, list[FrameRecord]],
  kin_by_route: dict[str, RouteKinematics],
  highway: list[tuple[str, int]],
  sample_fps: float,
  gate_m: float = GATE_M,
) -> tuple[dict[str, Any], dict[str, dict[str, bool]], dict[str, str]]:
  """Proxy accuracy per model, per-window hit flags at each model's default threshold, window lighting.

  Distance-gated claims (recall, 2-frame recall, first-detection distance) use approach frames
  only (before the event, within `gate_m` of it, with a known distance from the qlog); windows
  without a known approach distance are counted in `n_unknown_distance` and excluded from them.
  Dwell/departure (frames at or after the event) is reported separately.
  """
  model_keys = list(CANDIDATES)
  hits: dict[str, dict[str, bool]] = {k: {} for k in model_keys}
  metrics: dict[str, Any] = {}

  win_frames: dict[str, list[tuple[float, float, FrameRecord]]] = {}
  win_known: dict[str, bool] = {}  # the qlog covers the approach, so distances before the event are known
  for w in windows:
    rk = kin_by_route.get(w.route, RouteKinematics())
    win_known[w.event_id] = not math.isnan(rk.dist_before(w.t_event - 1.0, w.t_event))
    sel = []
    for fr in frames_by_route.get(w.route, []):
      if w.contains(fr.t_abs):
        sel.append((fr.t_abs - w.t_event, rk.dist_before(fr.t_abs, w.t_event), fr))
    win_frames[w.event_id] = sel
  win_light = {w.event_id: lighting_of([fr.luma for _, _, fr in win_frames[w.event_id]]) for w in windows}

  hw_set = set(highway)
  route_idx = {r: i for i, r in enumerate(sorted(frames_by_route))}
  hw_frames = [(r, fr) for r, frs in frames_by_route.items() for fr in frs if (r, fr.segment) in hw_set]
  seg_light = {
    key: lighting_of([fr.luma for r, fr in hw_frames if (r, fr.segment) == key]) for key in {(r, fr.segment) for r, fr in hw_frames}
  }
  for mkey in model_keys:
    thr0 = CANDIDATES[mkey].default_score_thresh
    m: dict[str, Any] = {"status": "proxy, unverified by eye", "default_threshold": thr0}
    for cat in CATEGORIES:
      ws = [w for w in windows if w.category == cat]
      target = TARGET_LABEL.get(cat)
      tgt_scores, other_scores, first_dist, n_frames = [], [], [], 0
      persist: dict[str, int] = {}  # windows with >= 2 gated frames at or above each threshold
      tl_any = ss_any = 0
      col = dict.fromkeys(("red_stopped", "stopped_den", "green_depart", "depart_den", "green_pass", "red_pass", "pass_den"), 0)
      n_eligible = n_unknown = n_after = after_hits = any_hits = 0
      for w in ws:
        sel = win_frames[w.event_id]
        n_frames += len(sel)
        # Approach: before the event, known distance, within gate_m. After: dwell, departure or pass-through.
        gated = [(rel, d, fr) for rel, d, fr in sel if rel < 0.0 and not math.isnan(d) and d <= gate_m]
        after = [(rel, d, fr) for rel, d, fr in sel if rel >= 0.0]
        eligible = win_known[w.event_id]  # a window with no approach detections still counts as a miss
        tl = max((max_score(fr.dets[mkey], "traffic_light") for _, _, fr in gated), default=0.0)
        ss = max((max_score(fr.dets[mkey], "stop_sign") for _, _, fr in gated), default=0.0)
        if target is None:
          tl_after = max((max_score(fr.dets[mkey], "traffic_light") for _, _, fr in after), default=0.0)
          ss_after = max((max_score(fr.dets[mkey], "stop_sign") for _, _, fr in after), default=0.0)
          tl_any += max(tl, tl_after) >= thr0
          ss_any += max(ss, ss_after) >= thr0
          hits[mkey][w.event_id] = max(tl, tl_after) >= thr0 or max(ss, ss_after) >= thr0
          continue
        t_after = max((max_score(fr.dets[mkey], target) for _, _, fr in after), default=0.0)
        if after:
          n_after += 1
          after_hits += t_after >= thr0
        t_s, o_s = (tl, ss) if target == "traffic_light" else (ss, tl)
        any_hits += max(t_s, t_after) >= thr0
        hits[mkey][w.event_id] = t_s >= thr0
        if eligible:
          n_eligible += 1
          tgt_scores.append(t_s)
          gated_frames = [fr for _, _, fr in gated]
          for t in (*THRESHOLDS, thr0):
            key = "default" if t == thr0 and t not in THRESHOLDS else f"{t:.1f}"
            persist[key] = persist.get(key, 0) + int(persistent_hit(gated_frames, mkey, target, t))
          other_scores.append(o_s if t_s < thr0 else 0.0)
          firsts = [d for rel, d, fr in sorted(gated, key=lambda x: x[0]) if max_score(fr.dets[mkey], target) >= thr0]
          if firsts:
            first_dist.append(firsts[0])
        else:
          n_unknown += 1
        if target == "traffic_light":  # colour claims are time-gated, not distance-gated: every window counts
          colours = [
            (rel, d.light_color) for rel, _, fr in gated + after for d in fr.dets[mkey] if d.label == "traffic_light" and d.score >= thr0
          ]
          if cat == "osm_signal_stop" and not w.has_lead_at_stop:
            dep = (w.depart_sec - w.event_sec) if w.depart_sec is not None else 12.0
            stopped = majority_colour([c for rel, c in colours if 0.0 <= rel <= dep - 1.0])
            if stopped is not None:
              col["stopped_den"] += 1
              col["red_stopped"] += stopped in ("red", "yellow")
            if w.depart_sec is not None:
              near_dep = majority_colour([c for rel, c in colours if dep - 2.5 <= rel <= dep + 3.0])
              if near_dep is not None:
                col["depart_den"] += 1
                col["green_depart"] += near_dep == "green"
          elif cat == "osm_signal_green_pass":
            approach = majority_colour([c for rel, c in colours if rel < 0.0])
            if approach is not None:
              col["pass_den"] += 1
              col["green_pass"] += approach == "green"
              col["red_pass"] += approach == "red"
      entry: dict[str, Any] = {"n": len(ws), "frames": n_frames}
      by_light: dict[str, dict[str, int]] = {}
      for w in ws:
        b = by_light.setdefault(win_light[w.event_id], {"n": 0, "hits_at_default": 0})
        b["n"] += 1
        b["hits_at_default"] += int(bool(hits[mkey].get(w.event_id)))
      entry["by_lighting"] = dict(sorted(by_light.items()))
      if target is None:
        entry.update(
          {
            "any_control_at_default": int(sum(hits[mkey][w.event_id] for w in ws)),
            "traffic_light_at_default": int(tl_any),
            "stop_sign_at_default": int(ss_any),
          }
        )
      else:
        entry.update(
          {
            "n_eligible": n_eligible,  # windows with a known approach distance: the denominator of every approach claim
            "n_unknown_distance": n_unknown,
            "recall_at_default": round(sum(s >= thr0 for s in tgt_scores) / max(n_eligible, 1), 3) if n_eligible else None,
            "hits_at_default": int(sum(s >= thr0 for s in tgt_scores)),
            "recall_at": recall_at(tgt_scores) if n_eligible else dict.fromkeys((f"{t:.1f}" for t in THRESHOLDS), None),
            "recall_2frames_at": {k: round(v / max(n_eligible, 1), 3) if n_eligible else None for k, v in sorted(persist.items())},
            "wrong_class_only_at_default": int(sum(s >= thr0 for s in other_scores)),
            "median_first_detection_m": round(float(np.median(first_dist)), 1) if first_dist else None,
            "n_with_after_frames": n_after,  # dwell / departure / pass-through frames (at or after the event)
            "after_hits_at_default": int(after_hits),
            "any_phase_hits_at_default": int(any_hits),
          }
        )
        if cat == "osm_signal_stop":
          entry["n_no_lead"] = sum(1 for w in ws if not w.has_lead_at_stop)
          entry["majority_red_or_yellow_while_stopped_no_lead"] = f"{col['red_stopped']}/{col['stopped_den']}"
          entry["n_no_lead_stopped_colour_read"] = col["stopped_den"]
          entry["majority_green_near_departure_no_lead"] = f"{col['green_depart']}/{col['depart_den']}"
          entry["n_no_lead_departure_colour_read"] = col["depart_den"]
        if cat == "osm_signal_green_pass":
          entry["majority_green_on_approach"] = f"{col['green_pass']}/{col['pass_den']}"
          entry["majority_red_on_approach"] = f"{col['red_pass']}/{col['pass_den']}"
          entry["n_approach_colour_read"] = col["pass_den"]
      m[cat] = entry

    # Highway negatives: any target-class box is a false positive.
    hours = len(hw_frames) / sample_fps / 3600.0
    hw: dict[str, Any] = {"n_segments": len(highway), "frames": len(hw_frames), "minutes": round(hours * 60.0, 1)}
    for label, short in (("traffic_light", "tl"), ("stop_sign", "ss")):
      for t in (*THRESHOLDS, thr0):
        key = "default" if t == thr0 and t not in THRESHOLDS else f"{t:.1f}"
        # Offset each route so episodes never merge across routes.
        keyed = [(route_idx[r] * 1e6 + fr.t_abs, fr) for r, fr in hw_frames]
        fp_times = [tk for tk, fr in keyed if max_score(fr.dets[mkey], label) >= t]
        n_ep, n_ep2 = count_episodes(fp_times), count_persistent_episodes(keyed, mkey, label, t)
        hw[f"{short}_fp_frames_per_1k@{key}"] = round(1000.0 * len(fp_times) / max(len(hw_frames), 1), 1)
        hw[f"{short}_fp_episodes@{key}"] = n_ep
        hw[f"{short}_fp_episodes_per_hour@{key}"] = round(n_ep / hours, 1) if hours > 0 else None
        hw[f"{short}_fp_2frame_episodes@{key}"] = n_ep2  # adjacent (<= EPISODE_GAP_S) frames showing the same box
        hw[f"{short}_fp_2frame_episodes_per_hour@{key}"] = round(n_ep2 / hours, 1) if hours > 0 else None
    by_light_hw: dict[str, dict[str, Any]] = {}
    for light in sorted(set(seg_light.values())):
      frs = [(r, fr) for r, fr in hw_frames if seg_light[(r, fr.segment)] == light]
      lh = len(frs) / sample_fps / 3600.0
      b: dict[str, Any] = {"segments": sum(1 for v in seg_light.values() if v == light), "frames": len(frs)}
      keyed_l = [(route_idx[r] * 1e6 + fr.t_abs, fr) for r, fr in frs]
      for t in (thr0, 0.5, 0.6):
        key = "default" if t == thr0 else f"{t:.1f}"
        fp_t = [tk for tk, fr in keyed_l if max_score(fr.dets[mkey], "traffic_light") >= t]
        n_ep2 = count_persistent_episodes(keyed_l, mkey, "traffic_light", t)
        b[f"tl_fp_frames_per_1k@{key}"] = round(1000.0 * len(fp_t) / max(len(frs), 1), 1)
        b[f"tl_fp_2frame_episodes@{key}"] = n_ep2
        b[f"tl_fp_2frame_episodes_per_hour@{key}"] = round(n_ep2 / lh, 1) if lh > 0 else None
      by_light_hw[light] = b
    hw["by_lighting"] = by_light_hw
    m["open_highway_negatives"] = hw
    metrics[mkey] = m
  return metrics, hits, win_light


# --------------------------------------------------------------------------- run


class ProgressLog:
  def __init__(self, path: Path) -> None:
    self.path = path
    self.t0 = time.monotonic()
    self._lock = threading.Lock()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")

  def __call__(self, msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} +{time.monotonic() - self.t0:7.1f}s {msg}"
    with self._lock:
      print(line, flush=True)
      with open(self.path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def drain_pool(
  work: list[Any],
  process: Callable[[Any], SegmentResult],
  workers: int,
  max_wall_s: float,
  hard_grace_s: float,
  t0: float,
  log: Callable[[str], None],
  on_result: Callable[[SegmentResult], None],
  stop_event: threading.Event,
) -> dict[str, Any]:
  """Run `process` over `work` (items are `((route, seg), ...)`) on a thread pool with a soft wall budget.

  At `max_wall_s` after `t0` no new item starts and `stop_event` is set so workers stop at their next frame
  (their partial result is discarded). If any worker has still not returned `hard_grace_s` later the pool is
  abandoned: `shutdown(wait=False)` and the threads are never joined, because a blocked decoder or inference
  call cannot be interrupted from Python. The caller must then exit with `os._exit` (see `main`) since the
  interpreter would otherwise join those threads at exit. Returns done/skipped/partial/truncated/abandoned.
  """
  done = skipped = partial = 0
  truncated = abandoned = False
  t_loop = time.monotonic()
  pool = ThreadPoolExecutor(max_workers=workers)
  try:
    pending: dict[Future[SegmentResult], tuple[str, int]] = {}
    it = iter(work)
    for item in it:
      pending[pool.submit(process, item)] = item[0]
      if len(pending) >= workers * 2:
        break
    while pending:
      over_budget = time.monotonic() - t0 >= max_wall_s
      if over_budget and not stop_event.is_set():
        truncated = True
        stop_event.set()
        log(f"budget reached: cancelling {len(pending)} in-flight segments")
      if over_budget and time.monotonic() - t0 >= max_wall_s + hard_grace_s:
        log(f"hard grace reached: abandoning {len(pending)} unresponsive segments")
        abandoned = True
        skipped += len(pending)
        pending.clear()
        break
      elapsed_total = time.monotonic() - t0
      next_check = (max_wall_s + hard_grace_s if over_budget else max_wall_s) - elapsed_total  # budget or hard-grace boundary
      finished, _ = wait(list(pending), timeout=min(30.0, max(0.05, next_check)), return_when=FIRST_COMPLETED)
      if not finished:
        if not over_budget:
          log(f"heartbeat: {done}/{len(work)} segments done, {len(pending)} in flight")
        continue
      for fut in finished:
        key = pending.pop(fut)
        res = fut.result()
        if res.cancelled:
          partial += 1
          log(f"cancelled: {key[0][:8]}--{key[1]} (partial frames discarded)")
          continue
        done += 1
        on_result(res)
        elapsed = time.monotonic() - t_loop
        eta = elapsed / done * (len(work) - done)
        log(
          f"[{done}/{len(work)}] {key[0][:8]}--{key[1]} frames={len(res.frames)} {res.seconds:.1f}s; "
          + f"elapsed {elapsed:.0f}s eta {eta:.0f}s"
        )
        if time.monotonic() - t0 < max_wall_s:
          nxt = next(it, None)
          if nxt is not None:
            pending[pool.submit(process, nxt)] = nxt[0]
        else:
          truncated = True
    skipped += sum(1 for _ in it) + partial
  finally:
    # Never block on threads that ignored the stop: they cannot be interrupted, only abandoned.
    pool.shutdown(wait=not abandoned, cancel_futures=True)
  return {"done": done, "skipped": skipped, "partial": partial, "truncated": truncated, "abandoned": abandoned}


def run_evaluation(
  archive_root: Path = DEFAULT_ARCHIVE_ROOT,
  repo_root: Path = DEFAULT_REPO_ROOT,
  routes: tuple[str, ...] = DEFAULT_ROUTES,
  sample_fps: float = 4.0,
  workers: int = 4,
  ort_threads: int = 2,
  decode_threads: int = 2,
  max_wall_s: float = 1500.0,
  max_highway_segs: int = 12,
  out_dir: Path | None = None,
  hard_grace_s: float = 60.0,
) -> dict[str, Any]:
  weights_dir = archive_root / "detector" / "weights"
  out_dir = out_dir or archive_root / "detector"
  sheets_dir = out_dir / "contact_sheets"
  realdata = archive_root / "realdata"
  log = ProgressLog(out_dir / "progress.log")
  log(
    f"start: routes={','.join(routes)} fps={sample_fps} workers={workers} ort_threads={ort_threads} "
    + f"decode_threads={decode_threads} budget={max_wall_s:.0f}s loadavg={os.getloadavg()[0]:.1f}"
  )
  model_keys = list(CANDIDATES)
  for k in model_keys:
    create_detector(k, weights_dir, intra_op_threads=1)  # materialise sanitised ONNX once

  windows, highway, kin_by_route = build_eval_plan(archive_root, repo_root, routes, max_highway_segs=max_highway_segs, log=log)
  for cat in CATEGORIES:
    log(f"plan: {cat}: {sum(1 for w in windows if w.category == cat)}")

  # Segment work list: local [start, end] intervals per (route, seg).
  seg_iv: dict[tuple[str, int], list[tuple[float, float]]] = {}
  seg_windows: dict[tuple[str, int], list[EvalWindow]] = {}
  for w in windows:
    for lo, hi in w.rel_ranges():
      for seg, a, b in split_abs_range_by_segment(w.t_event + lo, w.t_event + hi):
        if (realdata / f"{w.route}--{seg}" / "fcamera.hevc").exists():
          seg_iv.setdefault((w.route, seg), []).append((a, b))
          if w not in seg_windows.setdefault((w.route, seg), []):
            seg_windows[(w.route, seg)].append(w)
  for r, s in highway:
    seg_iv[(r, s)] = [(0.0, SEG_S)]
  work = sorted(seg_iv.items(), key=lambda kv: (kv[0] in set(highway), kv[0]))  # events first, highway last
  log(f"plan: {len(work)} segments to decode ({len(highway)} highway)")

  local = threading.local()
  hw_set = set(highway)
  stop_event = threading.Event()  # set at the budget: workers stop at their next frame

  def process(item: tuple[tuple[str, int], list[tuple[float, float]]]) -> SegmentResult:
    (route, seg), ivs = item
    t_start = time.monotonic()
    if stop_event.is_set():
      return SegmentResult(route=route, segment=seg, cancelled=True)
    if not hasattr(local, "dets"):
      local.dets = {
        k: create_detector(k, weights_dir, score_thresh=SCORE_FLOOR, intra_op_threads=ort_threads) for k in model_keys
      }
    dets: dict[str, BaseDetector] = local.dets
    res = SegmentResult(route=route, segment=seg)
    vpath = realdata / f"{route}--{seg}" / "fcamera.hevc"
    lo = min(a for a, _ in ivs)
    hi = max(b for _, b in ivs)
    for sf in decode_sampled_frames(vpath, sample_fps=sample_fps, start_s=lo, end_s=hi, decode_threads=decode_threads):
      if stop_event.is_set():
        res.cancelled = True
        break
      if not any(a - 1e-3 <= sf.timestamp_s <= b + 1e-3 for a, b in ivs):
        continue
      md = {k: d.predict(sf.rgb).detections for k, d in dets.items()}
      t_abs = seg * SEG_S + sf.timestamp_s
      res.frames.append(FrameRecord(t_abs=t_abs, segment=seg, ts=sf.timestamp_s, dets=md, luma=frame_luma(sf.rgb)))
      if len(res.bench_frames) < 3:
        res.bench_frames.append(sf.rgb)
      h, w_ = sf.rgb.shape[:2]
      for w in seg_windows.get((route, seg), []):
        if not w.contains(t_abs):
          continue
        rel = t_abs - w.t_event
        target = TARGET_LABEL.get(w.category)
        labels = (target,) if target else ("traffic_light", "stop_sign")
        best = max((max_score(v, lab) for v in md.values() for lab in labels), default=0.0)
        title = f"{w.category} | {route[:8]}--{seg} @ {sf.timestamp_s:.1f}s (event {rel:+.1f}s)"
        sub = (
          f"{'lead' if w.has_lead_at_stop else 'no lead'}, v_peak {w.approach_peak_mps:.1f} m/s, "
          + f"osm node {w.osm_node_id or 'none'}{', ' + w.review_note if w.review_note else ''}"
        )
        # Candidate 1: highest-scoring frame. Candidate 2: approach frame nearest event-2 s (shown for misses).
        for kind, rank in (("best", best), ("approach", -abs(rel + 2.0))):
          prev = res.tile_candidates.get((w.event_id, kind))
          if prev is None or rank > prev[0]:
            tile = ContactTile(w.category, title, sub, _thumb(sf.rgb), (w_, h), md)
            res.tile_candidates[(w.event_id, kind)] = (rank, tile)
      if (route, seg) in hw_set:
        fp = max((d.score for v in md.values() for d in v), default=0.0)
        key = (f"hw_{route}_{seg}", f"fp{int(sf.timestamp_s // 20)}")  # top FP per 20 s slice
        prev = res.tile_candidates.get(key)
        if fp >= SCORE_FLOOR and (prev is None or fp > prev[0]):
          tile = ContactTile("highway_fp", f"highway negative | {route[:8]}--{seg} @ {sf.timestamp_s:.1f}s",
                             f"max score {fp:.2f}; >= {HIGHWAY_MIN_MPS:.0f} m/s throughout, no OSM control within one segment",
                             _thumb(sf.rgb), (w_, h), md)
          res.tile_candidates[key] = (fp, tile)
    res.seconds = time.monotonic() - t_start
    return res

  frames_by_route: dict[str, list[FrameRecord]] = {}
  tiles: dict[tuple[str, str], tuple[float, ContactTile]] = {}
  bench_frames: list[np.ndarray] = []

  def on_result(res: SegmentResult) -> None:
    frames_by_route.setdefault(res.route, []).extend(res.frames)
    bench_frames.extend(res.bench_frames[: max(0, 30 - len(bench_frames))])
    for k, v in res.tile_candidates.items():
      if k not in tiles or v[0] > tiles[k][0]:
        tiles[k] = v

  drained = drain_pool(work, process, workers, max_wall_s, hard_grace_s, log.t0, log, on_result, stop_event)
  done, skipped, partial, truncated, abandoned = (drained[k] for k in ("done", "skipped", "partial", "truncated", "abandoned"))
  if truncated:
    log(f"budget reached: {skipped} segments not processed ({partial} cancelled in flight)")
  if abandoned:
    log("pool abandoned: results below exclude the unresponsive segments; the CLI will exit with os._exit(3)")
  for frs in frames_by_route.values():
    frs.sort(key=lambda f: f.t_abs)
  total_frames = sum(len(v) for v in frames_by_route.values())

  log("latency: host CPU benchmark (pool idle)")
  latency = benchmark_host_cpu_latency(weights_dir, bench_frames)
  log("metrics: computing proxy accuracy")
  metrics, hits, win_light = compute_metrics(windows, frames_by_route, kin_by_route, highway, sample_fps)

  # Stratified contact sheet: per category up to 4 NanoDet hits (best frame) and 4 misses (approach frame).
  primary = "nanodet_plus_m_416"
  grid_specs: list[tuple[str, str, list[ContactTile], str]] = []
  for cat, title in (
    ("osm_stop_sign", "OSM stop signs"),
    ("osm_signal_stop", "OSM signal stops"),
    ("osm_signal_green_pass", "OSM signals passed at speed"),
    ("unmapped_nolead_stop", "Unmapped stops with no lead"),
  ):
    ws = [w for w in windows if w.category == cat]
    hit_ws = _even_pick([w for w in ws if hits[primary].get(w.event_id)], 4)
    miss_ws = _even_pick([w for w in ws if not hits[primary].get(w.event_id)], 4)
    sel = [tiles[(w.event_id, "best")][1] for w in hit_ws if (w.event_id, "best") in tiles]
    sel += [tiles[(w.event_id, "approach")][1] for w in miss_ws if (w.event_id, "approach") in tiles]
    note = f"{len(hit_ws)} NanoDet hits (highest-scoring frame), then {len(miss_ws)} misses (frame about 2 s before the event)."
    grid_specs.append((title, f"{cat}.png", sel, note))
  hw_tiles = sorted((v for k, v in tiles.items() if k[0].startswith("hw_")), key=lambda x: -x[0])[:8]
  grid_specs.append(("Open-highway false positives", "highway_false_positives.png", [t for _, t in hw_tiles],
                     "Highest-scoring frames on highway negatives (any model, score >= 0.25)."))
  rendered = []
  for title, fname, sel, note in grid_specs:
    rendered.append((title, fname, _save_contact_grid(sel, sheets_dir / fname, SCORE_FLOOR), note))

  summary: dict[str, Any] = {
    "evaluation_note": "All accuracy figures are proxy, unverified by eye.",
    "routes": list(routes),
    "sample_fps": sample_fps,
    "source_fps": COMMA_CAMERA_FPS,
    "score_floor": SCORE_FLOOR,
    "gate_m": GATE_M,
    "truncated": truncated,
    "max_wall_s": max_wall_s,
    "segments_processed": done,
    "segments_skipped": skipped,
    "segments_cancelled": partial,
    "pool_abandoned": abandoned,
    "total_frames_decoded": total_frames,
    "wall_s": round(time.monotonic() - log.t0, 1),
    "tile_min_score": SCORE_FLOOR,
    "candidates": {
      k: {**asdict(v), "gflops": v.gflops, "est_comma_gpu_ms_range": v.est_comma_gpu_ms_range} for k, v in CANDIDATES.items()
    },
    "comma_reference": {"driving_model_ms": DRIVING_MODEL_MS, "dm_model_ms": DM_MODEL_MS, "frame_budget_ms": COMMA_FRAME_BUDGET_MS},
    "host_cpu_latency": latency,
    "proxy_accuracy": metrics,
    "highway_segments": [f"{r}--{s}" for r, s in highway],
    "windows": [
      asdict(w) | {
        "lighting": win_light[w.event_id],
        "approach_distance_known": not math.isnan(kin_by_route.get(w.route, RouteKinematics()).dist_before(w.t_event - 1.0, w.t_event)),
        "approach_hits_at_default": {k: hits[k].get(w.event_id) for k in model_keys},
      }
      for w in windows
    ],
    "night_luma_threshold": NIGHT_LUMA,
  }
  html_path = _write_contact_html(sheets_dir, rendered, summary)
  summary["contact_sheet_html"] = str(html_path)
  (out_dir / "results.json").write_text(json.dumps(summary, indent=2, default=float) + "\n", encoding="utf-8")
  log(f"done: {total_frames} frames, results.json and {html_path}")
  return summary


def main() -> None:
  p = argparse.ArgumentParser(description="Bounded offline C4 detector feasibility evaluation.")
  p.add_argument("--archive-root", type=Path, default=DEFAULT_ARCHIVE_ROOT)
  p.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
  p.add_argument("--routes", nargs="*", default=list(DEFAULT_ROUTES))
  p.add_argument("--sample-fps", type=float, default=4.0)
  p.add_argument("--workers", type=int, default=4)
  p.add_argument("--ort-threads", type=int, default=2)
  p.add_argument("--decode-threads", type=int, default=2)
  p.add_argument("--max-wall-s", type=float, default=1500.0)
  p.add_argument("--max-highway-segs", type=int, default=12)
  p.add_argument("--out-dir", type=Path, default=None)
  p.add_argument("--hard-grace-s", type=float, default=60.0, help="After the budget, abandon workers that have not stopped within this")
  a = p.parse_args()
  summary = run_evaluation(a.archive_root, a.repo_root, tuple(a.routes), a.sample_fps, a.workers, a.ort_threads,
                           a.decode_threads, a.max_wall_s, a.max_highway_segs, a.out_dir, a.hard_grace_s)
  if summary.get("pool_abandoned"):
    # Abandoned worker threads would be joined by the interpreter at exit and could block forever; skip that.
    print("pool abandoned after the hard grace: exiting with code 3 without joining unresponsive threads", flush=True)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(3)


if __name__ == "__main__":
  main()
