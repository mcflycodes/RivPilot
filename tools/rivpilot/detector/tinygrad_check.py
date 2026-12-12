#!/usr/bin/env python3
"""Host-side tinygrad feasibility check for the C4 candidate detectors.

Loads each candidate ONNX through tinygrad's `OnnxRunner` (the same loader that
openpilot's `compile_onnx.py` uses), captures it with `TinyJit`, and compares the
outputs against ONNXRuntime on one synthetic, deterministic input. It needs no GPU
and no system C compiler: run it on tinygrad's built-in x86 backend.

A candidate is "ok" only if all of these hold: the JIT captured, the output names,
count and shapes match ONNXRuntime exactly, every output is finite, and the maximum
absolute difference is within `--atol` (default 1e-3). Anything else is "fail" with
the reasons listed.

Exact command (from the repo root; any checkout with a populated `tinygrad_repo`):

  PYTHONDONTWRITEBYTECODE=1 DEV=CPU:X86 \\
  PYTHONPATH=<repo>:<repo>/tinygrad_repo \\
  python -m tools.rivpilot.detector.tinygrad_check --weights-dir <archive>/detector/weights

A pass here means the graph builds, schedules and JIT-captures without mid-graph
host realization and matches ONNXRuntime. It does not prove QCOM (Adreno) codegen
or timing; `on_device_benchmark.py` covers that on the parked device.
"""

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np

from tools.rivpilot.detector.models import CANDIDATES, create_detector

DEFAULT_ATOL = 1e-3


def synthetic_frame(h: int = 760, w: int = 1344, seed: int = 7) -> np.ndarray:
  """Deterministic road-like RGB frame (sky, road, a red octagon, a lit signal head)."""
  rng = np.random.default_rng(seed)
  frame = np.zeros((h, w, 3), dtype=np.uint8)
  frame[: h // 2] = (135, 170, 210)
  frame[h // 2 :] = (70, 75, 80)
  frame = np.clip(frame.astype(np.int16) + rng.integers(-12, 12, frame.shape), 0, 255).astype(np.uint8)
  yy, xx = np.ogrid[:h, :w]
  frame[((yy - 300) ** 2 + (xx - 1000) ** 2) <= 40**2] = (205, 25, 25)
  frame[180:260, 600:630] = (25, 25, 25)
  frame[((yy - 192) ** 2 + (xx - 615) ** 2) <= 9**2] = (245, 30, 30)
  return frame


def compare_outputs(
  ort_names: list[str],
  ort_out: list[np.ndarray],
  tg_names: list[str],
  tg_out: list[np.ndarray],
  jit_captured: bool,
  atol: float = DEFAULT_ATOL,
) -> dict[str, Any]:
  """Strict verdict: names, count and shapes must match; reference, candidate and every difference must be finite and within `atol`.

  `atol` must itself be a finite positive number: a NaN or infinite tolerance would disable the comparison, so it is rejected.
  """
  if not isinstance(atol, int | float) or isinstance(atol, bool) or not math.isfinite(atol) or atol <= 0:
    raise ValueError(f"atol must be a finite positive number, got {atol!r}")
  reasons: list[str] = []
  if not jit_captured:
    reasons.append("TinyJit did not capture")
  if len(ort_out) != len(tg_out):
    reasons.append(f"output count {len(tg_out)} != ONNXRuntime {len(ort_out)}")
  if list(ort_names) != list(tg_names):
    reasons.append(f"output names {list(tg_names)} != ONNXRuntime {list(ort_names)}")
  diffs: list[float] = []
  for name, a, b in zip(ort_names, ort_out, tg_out, strict=False):
    if tuple(a.shape) != tuple(b.shape):
      reasons.append(f"{name}: shape {tuple(b.shape)} != ONNXRuntime {tuple(a.shape)}")
      continue
    if not np.all(np.isfinite(a)):
      reasons.append(f"{name}: ONNXRuntime reference has non-finite values (no evidence to compare against)")
      continue
    if not np.all(np.isfinite(b)):
      reasons.append(f"{name}: non-finite values")
      continue
    diff = float(np.max(np.abs(a.astype(np.float64) - b.astype(np.float64)))) if a.size else 0.0
    if not math.isfinite(diff):
      reasons.append(f"{name}: non-finite difference")
      continue
    diffs.append(diff)
  max_diff = max(diffs) if diffs else None
  if max_diff is not None and not (max_diff <= atol):  # written so a NaN can never pass
    reasons.append(f"max abs diff {max_diff:.3g} > atol {atol:g}")
  if max_diff is None and not reasons:
    reasons.append("no comparable outputs")
  return {"status": "ok" if not reasons else "fail", "reasons": reasons, "max_abs_diff_vs_ort": None if max_diff is None else round(max_diff, 6), "atol": atol}


def check_candidate(key: str, weights_dir: Path, atol: float = DEFAULT_ATOL) -> dict[str, Any]:
  from tinygrad import Device, GlobalCounters, Tensor, TinyJit
  from tinygrad.nn.onnx import OnnxRunner

  det = create_detector(key, weights_dir, intra_op_threads=2)
  blob, _ = det._preprocess(synthetic_frame())
  ort_names = [o.name for o in det.session.get_outputs()]
  ort_out = det.session.run(None, {det.input_name: blob})

  result: dict[str, Any] = {"candidate": key, "onnx": det.onnx_path.name, "device": None}
  t0 = time.perf_counter()
  try:
    runner = OnnxRunner(det.onnx_path)
    result["device"] = Device.DEFAULT
    inp = Tensor(blob).realize()

    @TinyJit
    def run(x: Tensor) -> list[Tensor]:
      return [o.realize() for o in runner({det.input_name: x}).values()]

    tg_names = list(runner({det.input_name: inp}).keys())
    outs: list[Tensor] = []
    for _ in range(3):  # third call replays the captured JIT
      GlobalCounters.reset()
      outs = run(inp)
    tg_out = [o.numpy() for o in outs]
    verdict = compare_outputs(ort_names, list(ort_out), tg_names, tg_out, run.captured is not None, atol)
    result.update(
      {
        **verdict,
        "jit_captured": run.captured is not None,
        "kernels_per_call": int(GlobalCounters.kernel_count),
        "output_shapes": {n: list(o.shape) for n, o in zip(tg_names, tg_out, strict=False)},
      }
    )
    if verdict["status"] == "fail":
      result["error"] = "; ".join(verdict["reasons"])
  except Exception as exc:  # report any loader/scheduler failure as a finding
    result.update({"status": "fail", "reasons": [f"{type(exc).__name__}: {str(exc)[:300]}"], "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
  result["seconds"] = round(time.perf_counter() - t0, 1)
  return result


def _finite_positive(text: str) -> float:
  value = float(text)
  if not math.isfinite(value) or value <= 0:
    raise argparse.ArgumentTypeError(f"must be a finite positive number, got {text!r}")
  return value


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--weights-dir", type=Path, required=True)
  parser.add_argument("--candidates", nargs="*", default=list(CANDIDATES))
  parser.add_argument("--atol", type=_finite_positive, default=DEFAULT_ATOL, help="Finite positive absolute tolerance")
  parser.add_argument("--output-json", type=Path, default=None)
  args = parser.parse_args()

  results = [check_candidate(k, args.weights_dir, args.atol) for k in args.candidates]
  text = json.dumps(results, indent=2)
  print(text)
  if args.output_json is not None:
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
  main()
