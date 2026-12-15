"""Offline stop-sign and traffic-light detector feasibility toolkit (Chunk C4)."""

from tools.rivpilot.detector.color import LightColor, LightColorResult, classify_light_color
from tools.rivpilot.detector.models import (
  CANDIDATES,
  COCO_STOP_SIGN_ID,
  COCO_TRAFFIC_LIGHT_ID,
  BaseDetector,
  CandidateSpec,
  Detection,
  DFineDetector,
  FrameDetections,
  NanoDetPlusDetector,
  YoloxDetector,
  create_detector,
  nms_boxes,
  sanitize_onnx_for_tinygrad,
)
from tools.rivpilot.detector.video import SampledFrame, decode_sampled_frames

__all__ = [
  "CANDIDATES",
  "COCO_STOP_SIGN_ID",
  "COCO_TRAFFIC_LIGHT_ID",
  "BaseDetector",
  "CandidateSpec",
  "DFineDetector",
  "Detection",
  "FrameDetections",
  "LightColor",
  "LightColorResult",
  "NanoDetPlusDetector",
  "SampledFrame",
  "YoloxDetector",
  "classify_light_color",
  "create_detector",
  "decode_sampled_frames",
  "nms_boxes",
  "sanitize_onnx_for_tinygrad",
]
