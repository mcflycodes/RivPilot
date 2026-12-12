"""Traffic-light state (colour) heuristic on RGB bounding-box crops.

Designed for comma four narrow-road (`os04c10`, 1344x760) crops:
- Handles saturated/overexposed LED cores by combining 3-zone vertical luminance
  contrast (top=red, middle=yellow, bottom=green on vertical signal housings)
  with HSV chromaticity of the surrounding lens halo.
- Covers North American blue-green traffic LEDs (~500 nm, hue 75..195 deg).
- Falls back to whole-crop chromaticity when the box is horizontal/square, and
  returns `"unknown"` when crops are too small or lack contrast.
"""

from dataclasses import dataclass
from typing import Literal

import numpy as np

LightColor = Literal["red", "yellow", "green", "unknown"]

MIN_CROP_SIDE_PX = 6
VERTICAL_ASPECT_RATIO = 1.30


@dataclass(frozen=True)
class LightColorResult:
  color: LightColor
  confidence: float
  scores: dict[str, float]


def _rgb_to_hsv_deg(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
  """Vectorized RGB uint8/float [0..255] -> (hue_deg [0..360), sat [0..1], val [0..1])."""
  arr = rgb.astype(np.float32) / 255.0
  r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
  cmax = np.maximum(np.maximum(r, g), b)
  cmin = np.minimum(np.minimum(r, g), b)
  delta = cmax - cmin

  hue = np.zeros_like(cmax)
  nz = delta > 1e-6

  mask_r = nz & (cmax == r)
  mask_g = nz & (cmax == g) & ~mask_r
  mask_b = nz & ~mask_r & ~mask_g

  hue[mask_r] = (60.0 * ((g[mask_r] - b[mask_r]) / delta[mask_r])) % 360.0
  hue[mask_g] = 60.0 * (((b[mask_g] - r[mask_g]) / delta[mask_g]) + 2.0)
  hue[mask_b] = 60.0 * (((r[mask_b] - g[mask_b]) / delta[mask_b]) + 4.0)

  sat = np.where(cmax > 1e-6, delta / np.maximum(cmax, 1e-6), 0.0)
  return hue, sat, cmax


def _trim_border(crop_rgb: np.ndarray, frac: float = 0.14) -> np.ndarray:
  h, w = crop_rgb.shape[:2]
  dy = int(round(h * frac)) if h >= 10 else 0
  dx = int(round(w * frac)) if w >= 10 else 0
  if h - 2 * dy < 4:
    dy = 0
  if w - 2 * dx < 4:
    dx = 0
  return crop_rgb[dy : h - dy, dx : w - dx]


def _color_masks(hue: np.ndarray, sat: np.ndarray, val: np.ndarray) -> dict[str, np.ndarray]:
  lit = (val >= 0.32) & (sat >= 0.22)
  red = lit & ((hue <= 16.0) | (hue >= 335.0))
  yellow = lit & (hue > 16.0) & (hue <= 52.0)
  # North American LED green lenses span emerald to cyan-green (~80..195 deg).
  green = (val >= 0.30) & (sat >= 0.18) & (hue >= 75.0) & (hue <= 195.0)
  return {"red": red, "yellow": yellow, "green": green}


def classify_light_color(crop_rgb: np.ndarray) -> LightColorResult:
  """Classify a traffic-light RGB crop into red, yellow, green, or unknown."""
  if crop_rgb.ndim != 3 or crop_rgb.shape[2] < 3:
    return LightColorResult("unknown", 0.0, {"red": 0.0, "yellow": 0.0, "green": 0.0})

  h, w = crop_rgb.shape[:2]
  if min(h, w) < MIN_CROP_SIDE_PX:
    return LightColorResult("unknown", 0.0, {"red": 0.0, "yellow": 0.0, "green": 0.0})

  inner = _trim_border(crop_rgb[..., :3])
  ih, iw = inner.shape[:2]
  hue, sat, val = _rgb_to_hsv_deg(inner)
  masks = _color_masks(hue, sat, val)

  # Chromatic energy weighted by brightness and saturation across the inner crop
  weight = sat * (val**1.5)
  total_px = float(ih * iw)
  chroma_scores = {
    name: float(weight[mask].sum() / max(total_px * 0.08, 1.0))
    for name, mask in masks.items()
  }

  # Excess channel signal helps when auto-exposure partially desaturates an LED halo
  rgb_f = inner.astype(np.float32) / 255.0
  r, g, b = rgb_f[..., 0], rgb_f[..., 1], rgb_f[..., 2]
  bright_mask = val >= 0.45
  if np.any(bright_mask):
    red_excess = float(np.clip(r - np.maximum(g, b * 1.05), 0.0, 1.0)[bright_mask].mean())
    yellow_excess = float(np.clip(np.minimum(r, g) - b - 0.35 * np.abs(r - g), 0.0, 1.0)[bright_mask].mean())
    green_excess = float(np.clip(np.maximum(g, 0.7 * g + 0.3 * b) - r * 1.10, 0.0, 1.0)[bright_mask].mean())
  else:
    red_excess = yellow_excess = green_excess = 0.0

  scores = {
    "red": 0.70 * chroma_scores["red"] + 0.30 * (red_excess * 2.5),
    "yellow": 0.70 * chroma_scores["yellow"] + 0.30 * (yellow_excess * 2.5),
    "green": 0.70 * chroma_scores["green"] + 0.30 * (green_excess * 2.5),
  }

  # Standard vertical 3-aspect housing: top=red, middle=yellow, bottom=green.
  # Even if the LED core clips to white (sat ~ 0), the active third has markedly
  # higher p90 brightness and matching halo colour than the two unlit thirds.
  if h >= VERTICAL_ASPECT_RATIO * w and ih >= 9:
    t1 = max(1, ih // 3)
    t2 = max(t1 + 1, (2 * ih) // 3)
    zones = {
      "red": (slice(0, t1), "red"),
      "yellow": (slice(t1, t2), "yellow"),
      "green": (slice(t2, ih), "green"),
    }
    zone_v90: dict[str, float] = {}
    zone_chroma: dict[str, float] = {}
    for zname, (yslice, cname) in zones.items():
      zval = val[yslice, :]
      zw = weight[yslice, :]
      zm = masks[cname][yslice, :]
      zone_v90[zname] = float(np.percentile(zval, 90))
      zpx = float(zval.size)
      zone_chroma[zname] = float(zw[zm].sum() / max(zpx * 0.12, 1.0))

    v_vals = np.array([zone_v90["red"], zone_v90["yellow"], zone_v90["green"]], dtype=np.float32)
    v_median_other = {
      "red": float(0.5 * (zone_v90["yellow"] + zone_v90["green"])),
      "yellow": float(0.5 * (zone_v90["red"] + zone_v90["green"])),
      "green": float(0.5 * (zone_v90["red"] + zone_v90["yellow"])),
    }
    if float(v_vals.max()) >= 0.40:
      for cname in ("red", "yellow", "green"):
        contrast = max(0.0, zone_v90[cname] - v_median_other[cname])
        scores[cname] = 0.45 * scores[cname] + 0.35 * zone_chroma[cname] + 0.20 * (contrast * 2.2)

  ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
  best_color, best_score = ordered[0]
  second_score = ordered[1][1]

  # Require minimum absolute evidence and margin over runner-up
  if best_score < 0.08 or (best_score - second_score) < 0.025:
    return LightColorResult("unknown", 0.0, {k: round(v, 4) for k, v in scores.items()})

  total = sum(scores.values()) + 1e-6
  margin_ratio = (best_score - second_score) / max(best_score, 1e-6)
  conf = float(np.clip(0.5 * (best_score / total) + 0.5 * margin_ratio, 0.0, 1.0))
  typed_color: LightColor = best_color  # type: ignore[assignment]
  return LightColorResult(typed_color, round(conf, 4), {k: round(v, 4) for k, v in scores.items()})
