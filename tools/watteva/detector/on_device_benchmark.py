#!/usr/bin/env python3
"""Parked on-device GPU benchmark (`tinygrad` QCOM) for the C4 candidate detector.

IMPORTANT: DO NOT RUN WITHOUT owner's explicit approval AND THE TRUCK PARKED OFFROAD.
Fail-closed safety check: requires `/data/params/d/IsOffroad` to exist and equal `1`
(`IsOnroad` does not exist on this AdventurePilot build). The check repeats before
compiling, before every timed iteration and throughout both sampling phases.

What it measures on the comma (Qualcomm GPU via tinygrad's QCOM backend):
1. Compiles (or loads cached) the candidate ONNX detector with openpilot's QCOM flags
   (`DEV=QCOM IMAGE=1 FLOAT16=1 NOLOCALS=1 JIT_BATCH_SIZE=0 OPENPILOT_HACKS=1`), as the
   `modeld` SConscript does.
2. Standalone detector GPU/wall execution time (p50, p95, p99, max ms).
3. Concurrent A/B contention while offroad:
   - Temporarily sets `IsDriverViewEnabled=1` so `manager` runs `camerad` and
     `dmonitoringmodeld` with controls off, and launches the active driving model
     (`openpilot.sunnypilot.modeld_v2.modeld`, or stock `modeld --demo`).
   - Phase A (baseline): `modelV2.modelExecutionTime`, `modelV2.frameDropPerc` and
     `driverStateV2.gpuExecutionTime` without the detector.
   - Phase B: the same with the detector running on the GPU at `--fps`.
   - Always restores `IsDriverViewEnabled` to its previous value and stops the spawned `modeld`.
   Gate: driving-model p99 <= 35 ms, p99 increase <= 3 ms, frame drops no worse than +0.1 %.

Device changes it makes: files under `/data/tmp/c4/` (model, compiled pickle, JSON) and a
temporary `IsDriverViewEnabled` flip, restored on exit. Rollback if interrupted hard:
`echo -n 0 > /data/params/d/IsDriverViewEnabled` (only if it was 0 before) and `rm -rf /data/tmp/c4`.

Exact commands (NOT run as part of C4; `<comma>` is the device's SSH host):

  # host, from the workspace: copy only the model and this script
  ssh <comma> 'mkdir -p /data/tmp/c4'
  scp archive/detector/weights/nanodet-plus-m_416_clean.onnx \
      checkout/tools/watteva/detector/on_device_benchmark.py <comma>:/data/tmp/c4/

  # device, truck parked and offroad
  cat /data/params/d/IsOffroad          # must print 1; the script refuses otherwise
  cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python /data/tmp/c4/on_device_benchmark.py \
      --onnx /data/tmp/c4/nanodet-plus-m_416_clean.onnx --pkl /data/tmp/c4/nanodet_416_qcom.pkl \
      --fps 2 --phase-seconds 30 --output-json /data/tmp/c4/result.json

  # host: fetch the result, then clean up the device
  scp <comma>:/data/tmp/c4/result.json archive/detector/on_device_result.json
  ssh <comma> 'rm -rf /data/tmp/c4'
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

OFFROAD_PARAM_PATH = Path("/data/params/d/IsOffroad")


def assert_offroad(param_path: Path = OFFROAD_PARAM_PATH) -> None:
  """Fail-closed offroad check: require `/data/params/d/IsOffroad` to exist and equal `'1'`."""
  if not param_path.exists():
    raise RuntimeError(f"Refusing to run benchmark: {param_path} is missing (cannot confirm offroad).")
  val = param_path.read_bytes().strip()
  if val != b"1":
    raise RuntimeError(f"Refusing to run benchmark: {param_path} is {val!r}, expected b'1' (vehicle is not offroad).")


def summarize_latencies_ms(samples_ms: list[float]) -> dict[str, float]:
  if not samples_ms:
    return {"count": 0, "mean_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0}
  arr = np.asarray(samples_ms, dtype=np.float64)
  return {
    "count": int(arr.size),
    "mean_ms": round(float(arr.mean()), 2),
    "p50_ms": round(float(np.percentile(arr, 50)), 2),
    "p95_ms": round(float(np.percentile(arr, 95)), 2),
    "p99_ms": round(float(np.percentile(arr, 99)), 2),
    "max_ms": round(float(arr.max()), 2),
  }


def compile_detector_oob(onnx_path: Path, pkl_path: Path, openpilot_root: Path) -> Path:
  """Compile an ONNX detector to an out-of-band tinygrad QCOM pickle if not cached."""
  assert_offroad()
  if pkl_path.exists() and pkl_path.stat().st_size > 1024:
    return pkl_path

  compiler = openpilot_root / "tinygrad_repo/examples/openpilot/compile_onnx.py"
  env = os.environ.copy()
  env.update(
    {
      "PYTHONPATH": f"{openpilot_root}:{openpilot_root / 'tinygrad_repo'}",
      "DEV": "QCOM",
      "IMAGE": "1",
      "FLOAT16": "1",
      "NOLOCALS": "1",
      "JIT_BATCH_SIZE": "0",
      "OPENPILOT_HACKS": "1",
    }
  )
  pkl_path.parent.mkdir(parents=True, exist_ok=True)
  cmd = [
    "taskset",
    "-c",
    "0-7",
    sys.executable,
    str(compiler),
    str(onnx_path),
    str(pkl_path),
    "--out-of-band",
    "--benchmark-runs",
    "1",
  ]
  subprocess.run(cmd, env=env, check=True)
  return pkl_path


def _load_qcom_runner(pkl_path: Path) -> tuple[Any, dict[str, Any], dict[str, Any], dict[str, Any]]:
  from openpilot.selfdrive.modeld.helpers import load_oob
  from tinygrad.tensor import Tensor

  jits = load_oob(pkl_path, chestnut=False)
  inp_name, (inp_shape, inp_dtype, inp_dev) = next(iter(jits["input_specs"].items()))
  host_np = np.zeros(inp_shape, dtype=inp_dtype)
  host_buf = Tensor(host_np, device="NPY")._buffer()
  tensor_inputs = {inp_name: Tensor(host_np, device=inp_dev).realize()}
  outputs = {
    name: Tensor(np.zeros(shape, dtype=dtype), device=dev).realize()
    for name, (shape, dtype, dev) in jits["output_specs"].items()
  }
  return jits["run"], tensor_inputs, {inp_name: host_buf}, outputs


def _sample_cereal_window(duration_s: float) -> dict[str, Any]:
  from openpilot.cereal import messaging

  sm = messaging.SubMaster(["modelV2", "driverStateV2"])
  model_ms: list[float] = []
  dm_gpu_ms: list[float] = []
  drop_percs: list[float] = []

  t_end = time.monotonic() + duration_s
  while time.monotonic() < t_end:
    assert_offroad()
    sm.update(100)
    if sm.updated["modelV2"]:
      mv2 = sm["modelV2"]
      model_ms.append(float(mv2.modelExecutionTime) * 1e3)
      drop_percs.append(float(mv2.frameDropPerc))
    if sm.updated["driverStateV2"]:
      ds = sm["driverStateV2"]
      dm_gpu_ms.append(float(ds.gpuExecutionTime) * 1e3)

  return {
    "modelV2_execution_ms": summarize_latencies_ms(model_ms),
    "modelV2_max_frame_drop_perc": round(float(max(drop_percs, default=0.0)), 3),
    "driverStateV2_gpu_ms": summarize_latencies_ms(dm_gpu_ms),
  }


def run_parked_benchmark(
  onnx_path: Path,
  pkl_path: Path,
  openpilot_root: Path,
  detector_fps: float = 4.0,
  standalone_iters: int = 80,
  phase_seconds: float = 30.0,
) -> dict[str, Any]:
  assert_offroad()
  compile_detector_oob(onnx_path, pkl_path, openpilot_root)
  run_fn, tensor_inputs, host_bufs, outputs = _load_qcom_runner(pkl_path)
  inp_name = next(iter(tensor_inputs))

  # 1. Warmup + standalone GPU timing
  for _ in range(10):
    tensor_inputs[inp_name]._buffer().copy_from(host_bufs[inp_name])
    run_fn(output_buffers=outputs, **tensor_inputs)
    for out_t in outputs.values():
      _ = out_t.numpy()

  standalone_ms: list[float] = []
  for _ in range(standalone_iters):
    assert_offroad()
    t0 = time.perf_counter()
    tensor_inputs[inp_name]._buffer().copy_from(host_bufs[inp_name])
    run_fn(output_buffers=outputs, **tensor_inputs)
    for out_t in outputs.values():
      _ = out_t.numpy()
    standalone_ms.append((time.perf_counter() - t0) * 1e3)

  # 2. Concurrent A/B benchmark with camerad + dmonitoringmodeld + active modeld
  from openpilot.cereal import custom
  from openpilot.common.params import Params
  from openpilot.sunnypilot.models.helpers import get_active_model_runner

  params = Params()
  had_driver_view = params.get_bool("IsDriverViewEnabled")
  modeld_proc: subprocess.Popen[bytes] | None = None

  try:
    if not had_driver_view:
      params.put_bool("IsDriverViewEnabled", True)
      time.sleep(3.0)  # allow camerad + dmonitoringmodeld to attach VisionIPC

    use_sp_tinygrad = get_active_model_runner(params, True) == custom.ModelManagerSP.Runner.tinygrad
    modeld_cmd = (
      [sys.executable, "-m", "openpilot.sunnypilot.modeld_v2.modeld"]
      if use_sp_tinygrad
      else [sys.executable, "-m", "openpilot.selfdrive.modeld.modeld", "--demo"]
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = f"{openpilot_root}:{openpilot_root / 'tinygrad_repo'}"
    modeld_proc = subprocess.Popen(modeld_cmd, cwd=str(openpilot_root), env=env)
    time.sleep(5.0)  # let modeld warm up and clear initial frame-drop filter

    baseline = _sample_cereal_window(phase_seconds)

    stop_ev = threading.Event()
    concurrent_det_ms: list[float] = []
    period_s = 1.0 / max(detector_fps, 0.5)

    def _detector_loop() -> None:
      next_t = time.monotonic()
      while not stop_ev.is_set():
        t0 = time.perf_counter()
        tensor_inputs[inp_name]._buffer().copy_from(host_bufs[inp_name])
        run_fn(output_buffers=outputs, **tensor_inputs)
        for out_t in outputs.values():
          _ = out_t.numpy()
        concurrent_det_ms.append((time.perf_counter() - t0) * 1e3)
        next_t += period_s
        sleep_s = next_t - time.monotonic()
        if sleep_s > 0:
          stop_ev.wait(sleep_s)
        else:
          next_t = time.monotonic()

    worker = threading.Thread(target=_detector_loop, daemon=True)
    worker.start()
    try:
      with_detector = _sample_cereal_window(phase_seconds)
    finally:
      stop_ev.set()
      worker.join(timeout=3.0)

  finally:
    if modeld_proc is not None and modeld_proc.poll() is None:
      modeld_proc.terminate()
      try:
        modeld_proc.wait(timeout=5.0)
      except subprocess.TimeoutExpired:
        modeld_proc.kill()
    if not had_driver_view:
      params.put_bool("IsDriverViewEnabled", False)

  p99_delta = round(
    with_detector["modelV2_execution_ms"]["p99_ms"] - baseline["modelV2_execution_ms"]["p99_ms"],
    2,
  )
  passed = (
    with_detector["modelV2_execution_ms"]["p99_ms"] <= 35.0
    and p99_delta <= 3.0
    and with_detector["modelV2_max_frame_drop_perc"] <= baseline["modelV2_max_frame_drop_perc"] + 0.1
  )

  return {
    "onnx_path": str(onnx_path),
    "pkl_path": str(pkl_path),
    "detector_target_fps": detector_fps,
    "standalone_detector_qcom_ms": summarize_latencies_ms(standalone_ms),
    "concurrent_detector_qcom_ms": summarize_latencies_ms(concurrent_det_ms),
    "baseline_without_detector": baseline,
    "treatment_with_detector": with_detector,
    "driving_model_p99_delta_ms": p99_delta,
    "gate_pass": passed,
  }


def main() -> None:
  parser = argparse.ArgumentParser(description="Parked comma four GPU contention benchmark for C4 detector.")
  parser.add_argument("--onnx", type=Path, required=True, help="Path to sanitized static ONNX model under /data/tmp/")
  parser.add_argument("--pkl", type=Path, required=True, help="Output path for compiled tinygrad QCOM pickle")
  parser.add_argument("--openpilot-root", type=Path, default=Path("/data/openpilot"))
  parser.add_argument("--fps", type=float, default=2.0, help="Target detector rate during concurrent phase")
  parser.add_argument("--phase-seconds", type=float, default=30.0, help="Seconds per A/B measurement window")
  parser.add_argument("--output-json", type=Path, default=Path("/data/tmp/c4/result.json"))
  args = parser.parse_args()

  try:
    result = run_parked_benchmark(
      onnx_path=args.onnx,
      pkl_path=args.pkl,
      openpilot_root=args.openpilot_root,
      detector_fps=args.fps,
      phase_seconds=args.phase_seconds,
    )
  except RuntimeError as exc:
    print(f"ABORTED: {exc}", file=sys.stderr)
    sys.exit(2)

  args.output_json.parent.mkdir(parents=True, exist_ok=True)
  args.output_json.write_text(json.dumps(result, indent=2), encoding="utf-8")
  print(json.dumps(result, indent=2))


if __name__ == "__main__":
  main()
