"""Candidate ONNX object detectors for stop signs and traffic lights."""

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import onnx
import onnxruntime as ort
from PIL import Image

from tools.rivpilot.detector.color import LightColor, classify_light_color

COCO_TRAFFIC_LIGHT_ID = 9
COCO_STOP_SIGN_ID = 11
TARGET_CLASS_NAMES: dict[int, Literal["traffic_light", "stop_sign"]] = {
  COCO_TRAFFIC_LIGHT_ID: "traffic_light",
  COCO_STOP_SIGN_ID: "stop_sign",
}


# Comma GPU planning heuristic: UNVALIDATED, not a timing bound. It scales a detector's
# multiply-accumulate count by two measured ms/GMAC ratios, which ignores memory traffic,
# kernel count, fp16 behaviour and QCOM codegen quality; only `on_device_benchmark.py` on
# the parked device can measure the real number. Both reference models were profiled on
# this host with `onnx` shape inference (Conv + MatMul/Gemm multiply-accumulates only),
# and both timings are on-device measurements from a local benchmark (route and date omitted):
#   driving model: stock `driving_supercombo.onnx` = 0.962 GMACs; ~22 ms per frame
#     (measured with the GWM V9 model, whose graph is not in this repo, so the ratio
#     assumes GWM V9 costs about the same as the stock model: a mismatched-model caveat);
#   driver-monitoring model: `dmonitoring_model.onnx` = 0.412 GMACs; ~15 ms per frame.
# Both timings include each model's warp/readback overhead, as a detector would. The two
# per-frame times are execution times of separate processes; their sum is not GPU occupancy.
DRIVING_MODEL_GMACS = 0.962
DRIVING_MODEL_MS = 22.0
DM_MODEL_GMACS = 0.412
DM_MODEL_MS = 15.0
COMMA_FRAME_BUDGET_MS = 50.0


def estimate_comma_gpu_ms(gmacs: float) -> tuple[float, float]:
  """Planning heuristic only (unvalidated): scale measured ms/GMAC of the driving and DM models to a detector's MACs."""
  lo = gmacs * DRIVING_MODEL_MS / DRIVING_MODEL_GMACS
  hi = gmacs * DM_MODEL_MS / DM_MODEL_GMACS
  return round(min(lo, hi), 1), round(max(lo, hi), 1)


@dataclass(frozen=True)
class CandidateSpec:
  key: str
  display_name: str
  family: Literal["nanodet", "yolox", "dfine"]
  license_spdx: str
  source_repo: str
  onnx_filename: str
  input_hw: tuple[int, int]
  params_m: float
  gmacs: float  # Conv + MatMul/Gemm MACs at input_hw, measured from the ONNX graph
  default_score_thresh: float
  onnx_export: str
  tinygrad_status: Literal["ok", "fail"]
  tinygrad_notes: str

  @property
  def gflops(self) -> float:
    return round(2.0 * self.gmacs, 2)

  @property
  def est_comma_gpu_ms_range(self) -> tuple[float, float]:
    return estimate_comma_gpu_ms(self.gmacs)


_TG_CHECK = "tinygrad_check.py on the openpilot tinygrad pin (1d3d5eb), DEV=CPU:X86"

CANDIDATES: dict[str, CandidateSpec] = {
  "nanodet_plus_m_416": CandidateSpec(
    key="nanodet_plus_m_416",
    display_name="NanoDet-Plus-m (416x416)",
    family="nanodet",
    license_spdx="Apache-2.0",
    source_repo="RangiLyu/nanodet",
    onnx_filename="nanodet-plus-m_416_clean.onnx",
    input_hw=(416, 416),
    params_m=1.19,
    gmacs=0.762,
    default_score_thresh=0.35,
    onnx_export="official release ONNX; duplicate initializer inputs stripped, input pinned to 1x3x416x416",
    tinygrad_status="ok",
    tinygrad_notes=f"Builds, JIT-captures (116 kernels) and matches ONNXRuntime to 4e-5 ({_TG_CHECK}). QCOM codegen untested.",
  ),
  "yolox_tiny": CandidateSpec(
    key="yolox_tiny",
    display_name="YOLOX-Tiny (416x416)",
    family="yolox",
    license_spdx="Apache-2.0",
    source_repo="Megvii-BaseDetection/YOLOX",
    onnx_filename="yolox_tiny.onnx",
    input_hw=(416, 416),
    params_m=5.05,
    gmacs=3.206,
    default_score_thresh=0.35,
    onnx_export="official release ONNX (static 1x3x416x416)",
    tinygrad_status="ok",
    tinygrad_notes=f"Builds, JIT-captures (81 kernels) and matches ONNXRuntime to 8e-5 ({_TG_CHECK}). QCOM codegen untested.",
  ),
  "dfine_n": CandidateSpec(
    key="dfine_n",
    display_name="D-FINE-N (640x640)",
    family="dfine",
    license_spdx="Apache-2.0",
    source_repo="Peterande/D-FINE (onnx-community/dfine_n_coco-ONNX)",
    onnx_filename="dfine_n_coco_640.onnx",
    input_hw=(640, 640),
    params_m=3.70,
    gmacs=3.717,  # lower bound: two MatMul nodes have unresolved shapes
    default_score_thresh=0.32,
    onnx_export="onnx-community export; input pinned to 1x3x640x640; GridSample, ScatterND, TopK, GatherElements",
    tinygrad_status="fail",
    tinygrad_notes=(
      f"OnnxRunner fails: 'RuntimeError: can't setitem on a tensor with other uses' (ScatterND) ({_TG_CHECK}). "
      + "Would need graph surgery before it could run on the comma."
    ),
  ),
}


@dataclass(frozen=True)
class Detection:
  label: Literal["traffic_light", "stop_sign"]
  class_id: int
  score: float
  box_xyxy: tuple[float, float, float, float]
  light_color: LightColor | None = None
  light_color_conf: float | None = None


@dataclass(frozen=True)
class FrameDetections:
  detections: list[Detection]
  preprocess_ms: float
  infer_ms: float
  postprocess_ms: float
  color_ms: float
  total_ms: float


def sanitize_onnx_for_tinygrad(
  src_path: Path,
  dst_path: Path,
  fixed_inputs: dict[str, list[int]] | None = None,
) -> Path:
  """Strip duplicate initializer inputs and optionally pin static input shapes."""
  model = onnx.load(str(src_path))
  init_names = {init.name for init in model.graph.initializer}
  kept_inputs = [inp for inp in model.graph.input if inp.name not in init_names]
  del model.graph.input[:]
  model.graph.input.extend(kept_inputs)

  if fixed_inputs:
    for inp in model.graph.input:
      if inp.name in fixed_inputs:
        dims = fixed_inputs[inp.name]
        for idx, dim_val in enumerate(dims):
          inp.type.tensor_type.shape.dim[idx].ClearField("dim_param")
          inp.type.tensor_type.shape.dim[idx].dim_value = dim_val

  dst_path.parent.mkdir(parents=True, exist_ok=True)
  onnx.save(model, str(dst_path))
  return dst_path


def nms_boxes(boxes_xyxy: np.ndarray, scores: np.ndarray, iou_thresh: float = 0.45) -> list[int]:
  """Standard greedy Non-Maximum Suppression on [N, 4] xyxy boxes."""
  if len(boxes_xyxy) == 0:
    return []
  x1 = boxes_xyxy[:, 0]
  y1 = boxes_xyxy[:, 1]
  x2 = boxes_xyxy[:, 2]
  y2 = boxes_xyxy[:, 3]
  areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
  order = scores.argsort()[::-1]

  keep: list[int] = []
  while order.size > 0:
    i = int(order[0])
    keep.append(i)
    if order.size == 1:
      break
    rest = order[1:]
    xx1 = np.maximum(x1[i], x1[rest])
    yy1 = np.maximum(y1[i], y1[rest])
    xx2 = np.minimum(x2[i], x2[rest])
    yy2 = np.minimum(y2[i], y2[rest])
    inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
    iou = inter / np.maximum(areas[i] + areas[rest] - inter, 1e-6)
    order = rest[iou <= iou_thresh]
  return keep


class BaseDetector:
  """Base ONNXRuntime CPU detector wrapper with traffic-light colour classification."""

  def __init__(
    self,
    onnx_path: Path,
    input_hw: tuple[int, int],
    score_thresh: float = 0.35,
    nms_thresh: float = 0.45,
    intra_op_threads: int = 0,
  ) -> None:
    self.onnx_path = Path(onnx_path)
    self.input_hw = input_hw
    self.score_thresh = score_thresh
    self.nms_thresh = nms_thresh

    sess_opts = ort.SessionOptions()
    if intra_op_threads > 0:
      sess_opts.intra_op_num_threads = intra_op_threads
      sess_opts.inter_op_num_threads = 1
    self.session = ort.InferenceSession(
      str(self.onnx_path),
      sess_options=sess_opts,
      providers=["CPUExecutionProvider"],
    )
    self.input_name = self.session.get_inputs()[0].name

  def _preprocess(self, frame_rgb: np.ndarray) -> tuple[np.ndarray, dict[str, float]]:
    raise NotImplementedError

  def _decode(
    self,
    raw_outputs: list[np.ndarray],
    meta: dict[str, float],
    orig_hw: tuple[int, int],
    score_thresh: float,
  ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    raise NotImplementedError

  def predict(self, frame_rgb: np.ndarray, score_thresh: float | None = None) -> FrameDetections:
    thresh = self.score_thresh if score_thresh is None else score_thresh
    h, w = frame_rgb.shape[:2]

    t0 = time.perf_counter()
    blob, meta = self._preprocess(frame_rgb)
    t1 = time.perf_counter()
    raw_outputs = self.session.run(None, {self.input_name: blob})
    t2 = time.perf_counter()
    boxes, scores, class_ids = self._decode(raw_outputs, meta, (h, w), thresh)

    # Class-wise NMS over target classes only
    kept_dets: list[tuple[int, float, tuple[float, float, float, float]]] = []
    for target_cid in TARGET_CLASS_NAMES:
      cmask = class_ids == target_cid
      if not np.any(cmask):
        continue
      cboxes = boxes[cmask]
      cscores = scores[cmask]
      keep_idx = nms_boxes(cboxes, cscores, self.nms_thresh)
      for idx in keep_idx:
        bx1 = float(np.clip(cboxes[idx, 0], 0.0, float(w)))
        by1 = float(np.clip(cboxes[idx, 1], 0.0, float(h)))
        bx2 = float(np.clip(cboxes[idx, 2], 0.0, float(w)))
        by2 = float(np.clip(cboxes[idx, 3], 0.0, float(h)))
        if (bx2 - bx1) >= 2.0 and (by2 - by1) >= 2.0:
          kept_dets.append((target_cid, float(cscores[idx]), (bx1, by1, bx2, by2)))
    t3 = time.perf_counter()

    detections: list[Detection] = []
    for cid, sc, (bx1, by1, bx2, by2) in sorted(kept_dets, key=lambda x: x[1], reverse=True):
      label = TARGET_CLASS_NAMES[cid]
      lcolor: LightColor | None = None
      lconf: float | None = None
      if cid == COCO_TRAFFIC_LIGHT_ID:
        ix1, iy1 = max(0, int(np.floor(bx1))), max(0, int(np.floor(by1)))
        ix2, iy2 = min(w, int(np.ceil(bx2))), min(h, int(np.ceil(by2)))
        crop = frame_rgb[iy1:iy2, ix1:ix2]
        cres = classify_light_color(crop)
        lcolor = cres.color
        lconf = cres.confidence
      detections.append(
        Detection(
          label=label,
          class_id=cid,
          score=round(sc, 4),
          box_xyxy=(round(bx1, 1), round(by1, 1), round(bx2, 1), round(by2, 1)),
          light_color=lcolor,
          light_color_conf=lconf,
        )
      )
    t4 = time.perf_counter()

    return FrameDetections(
      detections=detections,
      preprocess_ms=(t1 - t0) * 1e3,
      infer_ms=(t2 - t1) * 1e3,
      postprocess_ms=(t3 - t2) * 1e3,
      color_ms=(t4 - t3) * 1e3,
      total_ms=(t4 - t0) * 1e3,
    )


class YoloxDetector(BaseDetector):
  """Megvii YOLOX ONNX detector (0.1.1rc0 BGR [0..255] letterbox convention)."""

  def __init__(
    self,
    onnx_path: Path,
    input_hw: tuple[int, int] = (416, 416),
    score_thresh: float = 0.35,
    nms_thresh: float = 0.45,
    intra_op_threads: int = 0,
  ) -> None:
    super().__init__(onnx_path, input_hw, score_thresh, nms_thresh, intra_op_threads)
    grids = []
    strides = []
    for stride in (8, 16, 32):
      gh, gw = input_hw[0] // stride, input_hw[1] // stride
      xv, yv = np.meshgrid(np.arange(gw, dtype=np.float32), np.arange(gh, dtype=np.float32))
      grid = np.stack((xv, yv), axis=2).reshape(-1, 2)
      grids.append(grid)
      strides.append(np.full((grid.shape[0], 1), float(stride), dtype=np.float32))
    self._grids = np.concatenate(grids, axis=0)
    self._strides = np.concatenate(strides, axis=0)

  def _preprocess(self, frame_rgb: np.ndarray) -> tuple[np.ndarray, dict[str, float]]:
    h, w = frame_rgb.shape[:2]
    ih, iw = self.input_hw
    ratio = min(ih / h, iw / w)
    nh, nw = max(1, int(h * ratio)), max(1, int(w * ratio))
    resized = np.asarray(Image.fromarray(frame_rgb).resize((nw, nh), Image.Resampling.BILINEAR))
    padded = np.full((ih, iw, 3), 114, dtype=np.uint8)
    padded[:nh, :nw] = resized[:, :, ::-1]  # RGB -> BGR
    blob = np.ascontiguousarray(padded.transpose(2, 0, 1), dtype=np.float32)[None]
    return blob, {"ratio": ratio}

  def _decode(
    self,
    raw_outputs: list[np.ndarray],
    meta: dict[str, float],
    orig_hw: tuple[int, int],
    score_thresh: float,
  ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    pred = raw_outputs[0][0]
    target_cols = pred[:, 4:5] * pred[:, [5 + COCO_TRAFFIC_LIGHT_ID, 5 + COCO_STOP_SIGN_ID]]
    best_local = target_cols.argmax(axis=1)
    best_scores = target_cols.max(axis=1)
    mask = best_scores >= score_thresh
    if not np.any(mask):
      return np.zeros((0, 4), dtype=np.float32), np.zeros((0,), dtype=np.float32), np.zeros((0,), dtype=np.int32)

    sub = pred[mask]
    grids = self._grids[mask]
    strides = self._strides[mask]
    xy = (sub[:, :2] + grids) * strides
    wh = np.exp(np.clip(sub[:, 2:4], -10.0, 10.0)) * strides
    ratio = meta["ratio"]
    x1y1 = (xy - 0.5 * wh) / ratio
    x2y2 = (xy + 0.5 * wh) / ratio
    boxes = np.concatenate([x1y1, x2y2], axis=1)
    cids = np.where(best_local[mask] == 0, COCO_TRAFFIC_LIGHT_ID, COCO_STOP_SIGN_ID).astype(np.int32)
    return boxes, best_scores[mask], cids


class NanoDetPlusDetector(BaseDetector):
  """RangiLyu NanoDet-Plus ONNX detector (GFL distribution regression head)."""

  _MEAN = np.array([103.53, 116.28, 123.675], dtype=np.float32)
  _STD = np.array([57.375, 57.12, 58.395], dtype=np.float32)
  _BINS = np.arange(8, dtype=np.float32)

  def __init__(
    self,
    onnx_path: Path,
    input_hw: tuple[int, int] = (416, 416),
    score_thresh: float = 0.35,
    nms_thresh: float = 0.45,
    intra_op_threads: int = 0,
  ) -> None:
    super().__init__(onnx_path, input_hw, score_thresh, nms_thresh, intra_op_threads)
    centers = []
    strides = []
    for stride in (8, 16, 32, 64):
      gh = int(np.ceil(input_hw[0] / stride))
      gw = int(np.ceil(input_hw[1] / stride))
      xv, yv = np.meshgrid(np.arange(gw, dtype=np.float32), np.arange(gh, dtype=np.float32))
      center = np.stack((xv, yv), axis=-1).reshape(-1, 2) * float(stride)
      centers.append(center)
      strides.append(np.full((center.shape[0], 1), float(stride), dtype=np.float32))
    self._centers = np.concatenate(centers, axis=0)
    self._strides = np.concatenate(strides, axis=0)

  def _preprocess(self, frame_rgb: np.ndarray) -> tuple[np.ndarray, dict[str, float]]:
    h, w = frame_rgb.shape[:2]
    ih, iw = self.input_hw
    resized = np.asarray(Image.fromarray(frame_rgb).resize((iw, ih), Image.Resampling.BILINEAR))
    bgr = resized[:, :, ::-1].astype(np.float32)
    norm = (bgr - self._MEAN) / self._STD
    blob = np.ascontiguousarray(norm.transpose(2, 0, 1))[None]
    return blob, {"sx": w / float(iw), "sy": h / float(ih)}

  def _decode(
    self,
    raw_outputs: list[np.ndarray],
    meta: dict[str, float],
    orig_hw: tuple[int, int],
    score_thresh: float,
  ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    pred = raw_outputs[0][0]
    target_cols = pred[:, [COCO_TRAFFIC_LIGHT_ID, COCO_STOP_SIGN_ID]]
    best_local = target_cols.argmax(axis=1)
    best_scores = target_cols.max(axis=1)
    mask = best_scores >= score_thresh
    if not np.any(mask):
      return np.zeros((0, 4), dtype=np.float32), np.zeros((0,), dtype=np.float32), np.zeros((0,), dtype=np.int32)

    reg = pred[mask, 80:].reshape(-1, 4, 8)
    reg_exp = np.exp(reg - reg.max(axis=-1, keepdims=True))
    reg_prob = reg_exp / reg_exp.sum(axis=-1, keepdims=True)
    dist = (reg_prob * self._BINS).sum(axis=-1) * self._strides[mask]
    ctrs = self._centers[mask]

    sx, sy = meta["sx"], meta["sy"]
    x1 = (ctrs[:, 0] - dist[:, 0]) * sx
    y1 = (ctrs[:, 1] - dist[:, 1]) * sy
    x2 = (ctrs[:, 0] + dist[:, 2]) * sx
    y2 = (ctrs[:, 1] + dist[:, 3]) * sy
    boxes = np.stack([x1, y1, x2, y2], axis=1)
    cids = np.where(best_local[mask] == 0, COCO_TRAFFIC_LIGHT_ID, COCO_STOP_SIGN_ID).astype(np.int32)
    return boxes, best_scores[mask], cids


class DFineDetector(BaseDetector):
  """D-FINE (RT-DETR successor) ONNX detector."""

  def __init__(
    self,
    onnx_path: Path,
    input_hw: tuple[int, int] = (640, 640),
    score_thresh: float = 0.32,
    nms_thresh: float = 0.50,
    intra_op_threads: int = 0,
  ) -> None:
    super().__init__(onnx_path, input_hw, score_thresh, nms_thresh, intra_op_threads)

  def _preprocess(self, frame_rgb: np.ndarray) -> tuple[np.ndarray, dict[str, float]]:
    ih, iw = self.input_hw
    resized = np.asarray(Image.fromarray(frame_rgb).resize((iw, ih), Image.Resampling.BILINEAR))
    blob = np.ascontiguousarray(resized.transpose(2, 0, 1), dtype=np.float32)[None] * (1.0 / 255.0)
    return blob, {}

  def _decode(
    self,
    raw_outputs: list[np.ndarray],
    meta: dict[str, float],
    orig_hw: tuple[int, int],
    score_thresh: float,
  ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    logits = raw_outputs[0][0]
    pred_boxes = raw_outputs[1][0]
    target_logits = logits[:, [COCO_TRAFFIC_LIGHT_ID, COCO_STOP_SIGN_ID]]
    probs = 1.0 / (1.0 + np.exp(-np.clip(target_logits, -30.0, 30.0)))
    best_local = probs.argmax(axis=1)
    best_scores = probs.max(axis=1)
    mask = best_scores >= score_thresh
    if not np.any(mask):
      return np.zeros((0, 4), dtype=np.float32), np.zeros((0,), dtype=np.float32), np.zeros((0,), dtype=np.int32)

    h, w = orig_hw
    b = pred_boxes[mask]
    cx, cy, bw, bh = b[:, 0], b[:, 1], b[:, 2], b[:, 3]
    x1 = (cx - 0.5 * bw) * w
    y1 = (cy - 0.5 * bh) * h
    x2 = (cx + 0.5 * bw) * w
    y2 = (cy + 0.5 * bh) * h
    boxes = np.stack([x1, y1, x2, y2], axis=1)
    cids = np.where(best_local[mask] == 0, COCO_TRAFFIC_LIGHT_ID, COCO_STOP_SIGN_ID).astype(np.int32)
    return boxes, best_scores[mask], cids


def create_detector(
  candidate_key: str,
  weights_dir: Path,
  score_thresh: float | None = None,
  intra_op_threads: int = 0,
) -> BaseDetector:
  """Instantiate one of the registered candidate detectors from local weights."""
  if candidate_key not in CANDIDATES:
    raise ValueError(f"Unknown candidate {candidate_key!r}; expected one of {sorted(CANDIDATES)}")
  spec = CANDIDATES[candidate_key]
  onnx_path = Path(weights_dir) / spec.onnx_filename
  if not onnx_path.exists():
    # Auto-generate sanitized static ONNX if raw download is present
    if candidate_key == "nanodet_plus_m_416" and (Path(weights_dir) / "nanodet-plus-m_416.onnx").exists():
      sanitize_onnx_for_tinygrad(
        Path(weights_dir) / "nanodet-plus-m_416.onnx",
        onnx_path,
        {"data": [1, 3, 416, 416]},
      )
    elif candidate_key == "dfine_n" and (Path(weights_dir) / "dfine_n_coco.onnx").exists():
      sanitize_onnx_for_tinygrad(
        Path(weights_dir) / "dfine_n_coco.onnx",
        onnx_path,
        {"pixel_values": [1, 3, 640, 640]},
      )
    else:
      raise FileNotFoundError(f"Missing ONNX weights for {candidate_key}: {onnx_path}")

  thresh = spec.default_score_thresh if score_thresh is None else score_thresh
  if spec.family == "nanodet":
    return NanoDetPlusDetector(onnx_path, spec.input_hw, score_thresh=thresh, intra_op_threads=intra_op_threads)
  if spec.family == "yolox":
    return YoloxDetector(onnx_path, spec.input_hw, score_thresh=thresh, intra_op_threads=intra_op_threads)
  if spec.family == "dfine":
    return DFineDetector(onnx_path, spec.input_hw, score_thresh=thresh, intra_op_threads=intra_op_threads)
  raise ValueError(f"Unsupported family: {spec.family}")
