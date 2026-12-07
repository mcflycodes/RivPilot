#!/usr/bin/env python3
"""Parked on-device GPU contention benchmark (tinygrad QCOM) for the C4 candidate detector.

IMPORTANT: DO NOT RUN WITHOUT owner's explicit approval. The owner must confirm, at the moment the
script is started, that the truck is stationary and in Park with openpilot not engaged, and
must stay with the device for the whole run. `IsOffroad=1` is required but is NOT that
confirmation: it only means openpilot is not started (manager has not launched the onroad
processes); it says nothing about the gear selector or whether the truck is moving.

Fail-closed checks: `/data/params/d/IsOffroad` must exist and contain exactly the byte `1`
before anything starts; a watchdog thread re-reads it every 100 ms for the whole run and a
synchronous re-read happens immediately before every process launch. Any other value, or a
missing file, kills every worker process group and aborts (exit 3). SIGTERM, SIGHUP and SIGINT
do the same (exit 4). Every worker also re-reads the param on every iteration, exits if the
supervisor disappears, and stops on its own after its bounded duration, so a hard kill of the
supervisor cannot leave GPU work running for longer than one phase.

Design (differs from the first version on purpose): the production driving model is NOT
launched and no openpilot param is ever written. Both `modeld` variants write ChestnutLoading,
ChestnutActive, ChestnutRetry and OnroadCycleRequested even with `--demo`, and the sunnypilot
runner helper writes ModelRunnerTypeCache, so launching them from a benchmark would mutate
device state outside the benchmark's scope. Instead the supervisor (this process, which never
imports tinygrad or openpilot) runs three kinds of bounded worker processes:

1. compile: `tinygrad_repo/examples/openpilot/compile_onnx.py --out-of-band` with openpilot's
   QCOM flags, compiler cache redirected under the work root.
2. load generators: the stock driving model pickle (`driving_tinygrad.pkl`) and the driver
   monitoring pickle (`dmonitoring_model_tinygrad.pkl`), loaded with the same `load_oob` the
   production processes use, run at 20 Hz on zero inputs in their own processes.
3. detector: the compiled candidate pickle, run at `--fps` (treatment) or unpaced (standalone).

Phases: readiness probe of every pickle; standalone detector timing; baseline (load generators
only); treatment (load generators + detector). Gate: driving-model p99 <= 35 ms with the
detector, p99 increase <= 3 ms for every load generator, deadline-miss fraction no worse than
+0.1 %, the detector achieved >= 80 % of its target rate, every stream complete, healthy and
sufficiently sampled, every child exited, and the audited params unchanged. A missing, failed,
interrupted, empty or non-finite stream fails the gate.

Trade-off: the load generators stand in for the real `modeld` + `dmonitoringmodeld` +
`camerad` pipeline. They reproduce the GPU kernels of the two models but not the camera ISP,
VisionIPC warps or the real-time scheduling of the production processes, and the stock
driving pickle stands in for the GWM V9 model the truck drives with (assumed to cost about
the same; unverified). The numbers therefore bound GPU-kernel contention, not the full
pipeline; a pass here is necessary, not sufficient, for an onroad trial.

Device files this script and its children can create or modify (complete, audited list; all
under `--work-root`, default /data/tmp/c4): see WRITE_PATHS below. Nothing under
/data/params is written; AUDITED_PARAMS are read before and after and any change fails the gate.

Exact commands (NOT run as part of C4; `<comma>` is the device's SSH host):

  # host, from the workspace: copy only the model and this script
  ssh <comma> 'mkdir -p /data/tmp/c4'
  scp archive/detector/weights/nanodet-plus-m_416_clean.onnx \\
      checkout/tools/watteva/detector/on_device_benchmark.py <comma>:/data/tmp/c4/

  # device: owner confirms the truck is stationary, in Park, openpilot not engaged
  cat /data/params/d/IsOffroad; echo        # must print exactly 1; the script refuses otherwise
  cd /data/openpilot && PYTHONDONTWRITEBYTECODE=1 /usr/local/venv/bin/python -B \\
      /data/tmp/c4/on_device_benchmark.py --onnx /data/tmp/c4/nanodet-plus-m_416_clean.onnx \\
      --pkl /data/tmp/c4/nanodet_416_qcom.pkl --work-root /data/tmp/c4 --fps 2 --phase-seconds 30

  # host: fetch the result, then clean up the device
  scp <comma>:/data/tmp/c4/result.json archive/detector/on_device_result.json
  ssh <comma> 'pgrep -af on_device_benchmark.py; rm -rf /data/tmp/c4'

Recovery after a hard kill (SIGKILL of the supervisor, power loss, SSH drop):

  pgrep -af on_device_benchmark.py                     # workers stop by themselves within one phase
  pkill -TERM -f on_device_benchmark.py; sleep 3; pkill -KILL -f on_device_benchmark.py   # only if any remain
  cat /data/params/d/IsOffroad; echo                   # this script never writes params; expect it unchanged
  rm -rf /data/tmp/c4                                  # the only device directory the script writes to
"""

import argparse
import atexit
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

OFFROAD_PARAM_PATH = Path("/data/params/d/IsOffroad")
PARAMS_DIR = Path("/data/params/d")
DEFAULT_WORK_ROOT = Path("/data/tmp/c4")
DEFAULT_OPENPILOT_ROOT = Path("/data/openpilot")
MODELS_SUBDIR = Path("openpilot/selfdrive/modeld/models")
COMPILER_SUBPATH = Path("tinygrad_repo/examples/openpilot/compile_onnx.py")

# Read before and after the run, never written. Any difference fails the gate.
AUDITED_PARAMS = (
  "IsOffroad",
  "IsDriverViewEnabled",
  "ChestnutLoading",
  "ChestnutActive",
  "ChestnutRetry",
  "OnroadCycleRequested",
  "ModelRunnerTypeCache",
  "ModelManager_ActiveBundle",
)

# Every path the supervisor, the compile step or a worker can create or modify, relative to the
# work root. Python bytecode is suppressed with PYTHONDONTWRITEBYTECODE=1 in every child.
WRITE_PATHS = (
  "result.json and result.json.tmp (supervisor result)",
  "<--pkl> (compiled detector; must be under the work root)",
  "cache/tinygrad/cache.db plus sqlite -journal/-wal (tinygrad compiler cache, via XDG_CACHE_HOME and CACHEDB)",
  "workers/<phase>-<role>.json and .tmp (worker results)",
  "logs/<phase>-<role>.log and logs/compile.log (child stdout and stderr)",
)

WATCHDOG_PERIOD_S = 0.1
LOAD_RATE_HZ = 20.0
EXIT_GATE_FAIL = 1
EXIT_REFUSED = 2
EXIT_ABORTED_OFFROAD = 3
EXIT_ABORTED_SIGNAL = 4
EXIT_WORKER_ORPHANED = 5
WORKER_SAMPLE_CAP = 20000


class BenchmarkAborted(RuntimeError):
  def __init__(self, reason: str, exit_code: int) -> None:
    super().__init__(reason)
    self.exit_code = exit_code
    self.result: dict[str, Any] | None = None


_SUPERVISORS: list["WorkerSupervisor"] = []


def _terminate_registered_supervisors() -> None:
  """atexit backstop: no child outlives the supervisor even if teardown was skipped."""
  for sup in _SUPERVISORS:
    sup.terminate_all(grace_s=1.0)


def assert_offroad(param_path: Path = OFFROAD_PARAM_PATH) -> None:
  """Fail-closed: require the param file to exist and contain exactly b'1' (no whitespace)."""
  if not param_path.exists():
    raise RuntimeError(f"Refusing to run benchmark: {param_path} is missing (cannot confirm offroad).")
  val = param_path.read_bytes()
  if val != b"1":
    raise RuntimeError(f"Refusing to run benchmark: {param_path} is {val!r}, expected exactly b'1' (vehicle is not offroad).")


def snapshot_params(params_dir: Path, names: tuple[str, ...] = AUDITED_PARAMS) -> dict[str, str | None]:
  """Read-only snapshot of the audited params: latin-1 text, or None when the file does not exist."""
  out: dict[str, str | None] = {}
  for name in names:
    p = params_dir / name
    out[name] = p.read_bytes().decode("latin-1") if p.exists() else None
  return out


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


# --------------------------------------------------------------------------- supervisor side


class ParkedWatchdog:
  """Re-reads IsOffroad every `period_s`; on any failure calls `on_trip` once and stays tripped."""

  def __init__(self, param_path: Path, on_trip: Callable[[str], None], period_s: float = WATCHDOG_PERIOD_S) -> None:
    self.param_path = param_path
    self.period_s = period_s
    self._on_trip = on_trip
    self._lock = threading.Lock()
    self._stop = threading.Event()
    self.tripped = threading.Event()
    self.reason: str | None = None
    self._thread = threading.Thread(target=self._run, name="parked-watchdog", daemon=True)

  def start(self) -> None:
    assert_offroad(self.param_path)
    self._thread.start()

  def stop(self) -> None:
    self._stop.set()
    if self._thread.is_alive():
      self._thread.join(timeout=2.0)

  def check(self) -> None:
    """Synchronous fail-closed check for use immediately before every launch."""
    if self.tripped.is_set():
      raise BenchmarkAborted(f"offroad watchdog tripped: {self.reason}", EXIT_ABORTED_OFFROAD)
    try:
      assert_offroad(self.param_path)
    except RuntimeError as exc:
      self._trip(str(exc))
      raise BenchmarkAborted(f"offroad check failed before launch: {exc}", EXIT_ABORTED_OFFROAD) from exc

  def _trip(self, reason: str) -> None:
    with self._lock:
      if self.tripped.is_set():
        return
      self.reason = reason
      self.tripped.set()
    self._on_trip(reason)

  def _run(self) -> None:
    while not self._stop.is_set():
      try:
        assert_offroad(self.param_path)
      except Exception as exc:  # any read failure is a trip, never a pass
        self._trip(str(exc))
        return
      self._stop.wait(self.period_s)


class WorkerSupervisor:
  """Starts every child in its own session and process group and can kill them all, verifying they exit."""

  def __init__(self, log: Callable[[str], None]) -> None:
    self._log = log
    self._lock = threading.Lock()
    self._procs: list[tuple[str, subprocess.Popen[bytes]]] = []

  def spawn(self, name: str, cmd: list[str], env: dict[str, str], cwd: Path, log_path: Path) -> subprocess.Popen[bytes]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as fh:
      proc = subprocess.Popen(cmd, env=env, cwd=str(cwd), stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    with self._lock:
      self._procs.append((name, proc))
    self._log(f"spawned {name} pid {proc.pid}")
    return proc

  @staticmethod
  def _signal_group(proc: subprocess.Popen[bytes], sig: int) -> None:
    try:
      os.killpg(proc.pid, sig)
    except ProcessLookupError:
      pass

  def kill(self, proc: subprocess.Popen[bytes], grace_s: float = 3.0) -> None:
    if proc.poll() is None:
      self._signal_group(proc, signal.SIGTERM)
      try:
        proc.wait(timeout=grace_s)
      except subprocess.TimeoutExpired:
        self._signal_group(proc, signal.SIGKILL)
        proc.wait(timeout=5.0)

  def terminate_all(self, grace_s: float = 3.0) -> list[str]:
    """SIGTERM every live process group, then SIGKILL stragglers. Returns names still alive (expected empty)."""
    with self._lock:
      procs = list(self._procs)
    for _, proc in procs:
      if proc.poll() is None:
        self._signal_group(proc, signal.SIGTERM)
    deadline = time.monotonic() + grace_s
    for _, proc in procs:
      if proc.poll() is None:
        try:
          proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
          self._signal_group(proc, signal.SIGKILL)
    for _, proc in procs:
      if proc.poll() is None:
        try:
          proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
          pass
    return [name for name, proc in procs if proc.poll() is None]

  def all_exited(self) -> bool:
    with self._lock:
      return all(proc.poll() is not None for _, proc in self._procs)


@dataclass
class BenchmarkConfig:
  onnx_path: Path
  pkl_path: Path
  work_root: Path = DEFAULT_WORK_ROOT
  openpilot_root: Path = DEFAULT_OPENPILOT_ROOT
  load_pkls: dict[str, Path] = field(default_factory=dict)  # role -> pickle; empty = stock driving + DM pickles
  load_rate_hz: float = LOAD_RATE_HZ
  detector_fps: float = 2.0
  standalone_iters: int = 80
  phase_seconds: float = 30.0
  warmup_iters: int = 10
  offroad_param: Path = OFFROAD_PARAM_PATH
  params_dir: Path = PARAMS_DIR
  compile_timeout_s: float = 900.0
  probe_timeout_s: float = 180.0
  launch_margin_s: float = 120.0  # allowed beyond a phase's duration for model load and warmup
  python: str = sys.executable
  worker_script: Path = field(default_factory=lambda: Path(__file__).resolve())
  compiler_script: Path | None = None
  driving_p99_max_ms: float = 35.0
  p99_delta_max_ms: float = 3.0
  late_frac_delta_max: float = 0.001
  min_rate_frac: float = 0.8
  min_sample_frac: float = 0.5

  def resolved_load_pkls(self) -> dict[str, Path]:
    if self.load_pkls:
      return dict(self.load_pkls)
    models = self.openpilot_root / MODELS_SUBDIR
    return {"driving": models / "driving_tinygrad.pkl", "dmonitoring": models / "dmonitoring_model_tinygrad.pkl"}

  def validate(self) -> None:
    root = self.work_root.resolve()
    for label, p in (("--pkl", self.pkl_path),):
      if not p.resolve().is_relative_to(root):
        raise RuntimeError(f"Refusing: {label} {p} is not under the work root {root}; the script only writes under the work root.")
    if self.phase_seconds <= 0 or self.detector_fps <= 0 or self.standalone_iters <= 0:
      raise RuntimeError("Refusing: phase_seconds, detector_fps and standalone_iters must be positive.")


def _child_env(cfg: BenchmarkConfig, extra: dict[str, str] | None = None) -> dict[str, str]:
  cache = cfg.work_root / "cache"
  env = os.environ.copy()
  env.update(
    {
      "PYTHONPATH": f"{cfg.openpilot_root}:{cfg.openpilot_root / 'tinygrad_repo'}",
      "PYTHONDONTWRITEBYTECODE": "1",
      "XDG_CACHE_HOME": str(cache),
      "CACHEDB": str(cache / "tinygrad" / "cache.db"),
    }
  )
  if extra:
    env.update(extra)
  return env


def _validate_stream(stream: dict[str, Any], min_count: int, min_hz: float | None) -> dict[str, Any]:
  """Attach `problems` and `healthy` to a worker stream; an absent or interrupted stream is never healthy."""
  problems: list[str] = []
  if stream.get("status") == "missing":
    problems.append("no result file (worker never completed)")
  if stream.get("timed_out"):
    problems.append("worker exceeded its timeout and was killed")
  if stream.get("exit_code") != 0:
    problems.append(f"worker exit code {stream.get('exit_code')!r}")
  if not stream.get("completed"):
    problems.append("worker did not mark its run complete")
  if stream.get("offroad_tripped"):
    problems.append("worker saw IsOffroad != 1")
  if stream.get("error"):
    problems.append(f"worker error: {stream['error']}")
  samples = stream.get("samples_ms")
  if not isinstance(samples, list) or len(samples) < min_count:
    problems.append(f"only {0 if not isinstance(samples, list) else len(samples)} samples, need >= {min_count}")
  elif not all(isinstance(s, int | float) and math.isfinite(s) and s > 0.0 for s in samples):
    problems.append("non-finite or non-positive latency samples")
  if stream.get("outputs_finite") is not True:
    problems.append("model outputs were not all finite")
  if min_hz is not None and not (isinstance(stream.get("achieved_hz"), int | float) and stream["achieved_hz"] >= min_hz):
    problems.append(f"achieved {stream.get('achieved_hz')!r} Hz, need >= {min_hz:.2f} Hz")
  stream["problems"] = problems
  stream["healthy"] = not problems
  if isinstance(samples, list):
    stream["latency_ms"] = summarize_latencies_ms([float(s) for s in samples if isinstance(s, int | float) and math.isfinite(s)])
  else:
    stream["latency_ms"] = summarize_latencies_ms([])
  return stream


def evaluate_gate(
  standalone: dict[str, dict[str, Any]],
  baseline: dict[str, dict[str, Any]],
  treatment: dict[str, dict[str, Any]],
  cfg: BenchmarkConfig,
  params_changed: dict[str, Any],
  children_left: list[str],
  aborted: str | None = None,
) -> dict[str, Any]:
  """Every check must pass; absent or unhealthy streams fail closed."""
  checks: dict[str, bool] = {}
  reasons: list[str] = []
  load_roles = sorted(set(baseline) | {r for r in treatment if r != "detector"})

  def need(name: str, streams: dict[str, dict[str, Any]], role: str) -> dict[str, Any] | None:
    s = streams.get(role)
    ok = s is not None and bool(s.get("healthy"))
    checks[f"{name}_{role}_healthy"] = ok
    if not ok:
      reasons.append(f"{name}/{role}: " + ("stream absent" if s is None else "; ".join(s.get("problems", ["unhealthy"]))))
    return s if ok else None

  need("standalone", standalone, "detector")
  det = need("treatment", treatment, "detector")
  if not load_roles:
    checks["load_generators_present"] = False
    reasons.append("no load-generator streams")
  for role in load_roles:
    b = need("baseline", baseline, role)
    t = need("treatment", treatment, role)
    if b is None or t is None:
      continue
    p99_b, p99_t = b["latency_ms"]["p99_ms"], t["latency_ms"]["p99_ms"]
    delta = round(p99_t - p99_b, 2)
    checks[f"{role}_p99_delta_ok"] = delta <= cfg.p99_delta_max_ms
    if not checks[f"{role}_p99_delta_ok"]:
      reasons.append(f"{role}: p99 rose {delta} ms (> {cfg.p99_delta_max_ms})")
    late_b, late_t = float(b.get("late_frac", 1.0)), float(t.get("late_frac", 1.0))
    checks[f"{role}_late_frac_ok"] = late_t <= late_b + cfg.late_frac_delta_max
    if not checks[f"{role}_late_frac_ok"]:
      reasons.append(f"{role}: deadline misses {late_t:.4f} vs {late_b:.4f} baseline")
    if role == "driving":
      checks["driving_p99_ok"] = p99_t <= cfg.driving_p99_max_ms
      if not checks["driving_p99_ok"]:
        reasons.append(f"driving: p99 {p99_t} ms with detector (> {cfg.driving_p99_max_ms})")
  if "driving" not in load_roles:
    checks["driving_p99_ok"] = False
    reasons.append("no driving-model stream")
  if det is not None:
    checks["detector_rate_ok"] = det["achieved_hz"] >= cfg.min_rate_frac * cfg.detector_fps
    if not checks["detector_rate_ok"]:
      reasons.append(f"detector achieved {det['achieved_hz']} Hz of {cfg.detector_fps}")
  checks["params_unchanged"] = not params_changed
  if params_changed:
    reasons.append(f"audited params changed: {sorted(params_changed)}")
  checks["children_exited"] = not children_left
  if children_left:
    reasons.append(f"children still alive: {children_left}")
  checks["not_aborted"] = aborted is None
  if aborted:
    reasons.append(f"aborted: {aborted}")
  return {"gate_pass": bool(checks) and all(checks.values()), "checks": checks, "reasons": reasons}


def run_parked_benchmark(cfg: BenchmarkConfig, log: Callable[[str], None] = print) -> dict[str, Any]:
  """Supervise the whole benchmark. Raises BenchmarkAborted (offroad trip or signal) or RuntimeError (refused)."""
  cfg.validate()
  assert_offroad(cfg.offroad_param)
  for d in ("workers", "logs", "cache"):
    (cfg.work_root / d).mkdir(parents=True, exist_ok=True)
  load_pkls = cfg.resolved_load_pkls()
  for role, pkl in load_pkls.items():
    if not pkl.exists() or pkl.stat().st_size <= 1024:
      raise RuntimeError(f"Refusing: load pickle {role}={pkl} is missing or a git-LFS pointer; pass --load-pkl {role}=PATH to a compiled pickle.")
  params_before = snapshot_params(cfg.params_dir)
  result: dict[str, Any] = {
    "onnx_path": str(cfg.onnx_path),
    "pkl_path": str(cfg.pkl_path),
    "work_root": str(cfg.work_root),
    "load_pkls": {k: str(v) for k, v in load_pkls.items()},
    "load_rate_hz": cfg.load_rate_hz,
    "detector_target_fps": cfg.detector_fps,
    "phase_seconds": cfg.phase_seconds,
    "params_before": params_before,
    "phases": {},
    "aborted": None,
    "gate_pass": False,
  }

  sup = WorkerSupervisor(log)
  if not _SUPERVISORS:
    atexit.register(_terminate_registered_supervisors)
  _SUPERVISORS.append(sup)
  wd = ParkedWatchdog(cfg.offroad_param, on_trip=lambda reason: (log(f"WATCHDOG TRIP: {reason}"), sup.terminate_all()))

  def on_signal(signum: int, _frame: Any) -> None:
    raise BenchmarkAborted(f"received {signal.Signals(signum).name}", EXIT_ABORTED_SIGNAL)

  handled = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
  previous = {sig: signal.signal(sig, on_signal) for sig in handled}
  children_left: list[str] = []
  try:
    wd.start()
    _compile_if_needed(cfg, sup, wd, log)
    result["phases"]["probe"] = _run_phase(cfg, sup, wd, log, "probe", [("detector", cfg.pkl_path), *load_pkls.items()], iters=3, warmup=1,
                                           timeout_s=cfg.probe_timeout_s)
    for role, stream in result["phases"]["probe"].items():
      if not stream["healthy"]:
        raise RuntimeError(f"model {role} ({stream.get('pkl')}) is not ready: {'; '.join(stream['problems'])}")
    result["phases"]["standalone"] = _run_phase(cfg, sup, wd, log, "standalone", [("detector", cfg.pkl_path)], iters=cfg.standalone_iters,
                                                warmup=cfg.warmup_iters, timeout_s=cfg.standalone_iters * 1.0 + cfg.launch_margin_s)
    result["phases"]["baseline"] = _run_phase(cfg, sup, wd, log, "baseline", list(load_pkls.items()), rate_hz=cfg.load_rate_hz,
                                              duration_s=cfg.phase_seconds, warmup=cfg.warmup_iters,
                                              timeout_s=cfg.phase_seconds + cfg.launch_margin_s)
    treatment_jobs = [*load_pkls.items(), ("detector", cfg.pkl_path)]
    result["phases"]["treatment"] = _run_phase(cfg, sup, wd, log, "treatment", treatment_jobs, rate_hz=cfg.load_rate_hz,
                                               duration_s=cfg.phase_seconds, warmup=cfg.warmup_iters,
                                               timeout_s=cfg.phase_seconds + cfg.launch_margin_s)
  except BenchmarkAborted as exc:
    result["aborted"] = str(exc)
    result["exit_code"] = exc.exit_code
    exc.result = result
    raise
  finally:
    for sig in handled:  # a second signal must not interrupt the teardown
      signal.signal(sig, signal.SIG_IGN)
    wd.stop()
    children_left = sup.terminate_all()
    for sig, prev in previous.items():
      signal.signal(sig, prev)
    result["params_after"] = snapshot_params(cfg.params_dir)
    result["params_changed"] = {k: (params_before[k], result["params_after"][k]) for k in params_before if params_before[k] != result["params_after"][k]}
    result["children_exited"] = not children_left
    result["children_left"] = children_left

  phases = result["phases"]
  gate = evaluate_gate(phases.get("standalone", {}), phases.get("baseline", {}), phases.get("treatment", {}), cfg, result["params_changed"],
                       children_left)
  result.update(gate)
  det_t = phases["treatment"].get("detector", {})
  result["standalone_detector_qcom_ms"] = phases["standalone"]["detector"]["latency_ms"]
  result["concurrent_detector_qcom_ms"] = det_t.get("latency_ms", summarize_latencies_ms([]))
  result["driving_model_p99_delta_ms"] = (
    round(phases["treatment"]["driving"]["latency_ms"]["p99_ms"] - phases["baseline"]["driving"]["latency_ms"]["p99_ms"], 2)
    if "driving" in phases["treatment"] and "driving" in phases["baseline"] else None
  )
  return result


def _compile_if_needed(cfg: BenchmarkConfig, sup: WorkerSupervisor, wd: ParkedWatchdog, log: Callable[[str], None]) -> None:
  if cfg.pkl_path.exists() and cfg.pkl_path.stat().st_size > 1024:
    log(f"compile: using cached {cfg.pkl_path}")
    return
  compiler = cfg.compiler_script or (cfg.openpilot_root / COMPILER_SUBPATH)
  if not compiler.exists():
    raise RuntimeError(f"Refusing: compiler {compiler} not found")
  if not cfg.onnx_path.exists():
    raise RuntimeError(f"Refusing: ONNX {cfg.onnx_path} not found")
  env = _child_env(cfg, {"DEV": "QCOM", "IMAGE": "1", "FLOAT16": "1", "NOLOCALS": "1", "JIT_BATCH_SIZE": "0", "OPENPILOT_HACKS": "1"})
  cmd = [cfg.python, "-B", str(compiler), str(cfg.onnx_path), str(cfg.pkl_path), "--out-of-band", "--benchmark-runs", "1"]
  wd.check()
  proc = sup.spawn("compile", cmd, env, cfg.openpilot_root, cfg.work_root / "logs" / "compile.log")
  code, timed_out = _wait_supervised(sup, wd, proc, cfg.compile_timeout_s)
  if timed_out or code != 0:
    raise RuntimeError(f"compile failed (exit {code!r}, timed_out={timed_out}); see {cfg.work_root / 'logs' / 'compile.log'}")
  if not (cfg.pkl_path.exists() and cfg.pkl_path.stat().st_size > 1024):
    raise RuntimeError(f"compile produced no usable pickle at {cfg.pkl_path}")
  log(f"compile: wrote {cfg.pkl_path}")


def _wait_supervised(sup: WorkerSupervisor, wd: ParkedWatchdog, proc: subprocess.Popen[bytes], timeout_s: float) -> tuple[int | None, bool]:
  """Poll a child so the watchdog and signals stay responsive; kill it at the timeout."""
  deadline = time.monotonic() + timeout_s
  while proc.poll() is None:
    if wd.tripped.is_set():
      sup.kill(proc)
      raise BenchmarkAborted(f"offroad watchdog tripped: {wd.reason}", EXIT_ABORTED_OFFROAD)
    if time.monotonic() > deadline:
      sup.kill(proc)
      return proc.poll(), True
    time.sleep(0.05)
  if wd.tripped.is_set():  # the watchdog thread may have killed it before this loop noticed
    raise BenchmarkAborted(f"offroad watchdog tripped: {wd.reason}", EXIT_ABORTED_OFFROAD)
  return proc.returncode, False


def _run_phase(
  cfg: BenchmarkConfig,
  sup: WorkerSupervisor,
  wd: ParkedWatchdog,
  log: Callable[[str], None],
  phase: str,
  jobs: list[tuple[str, Path]],
  *,
  rate_hz: float = 0.0,
  duration_s: float = 0.0,
  iters: int = 0,
  warmup: int = 1,
  timeout_s: float,
) -> dict[str, dict[str, Any]]:
  """Launch one worker per (role, pkl) concurrently, wait for all, validate every stream."""
  log(f"phase {phase}: starting {[r for r, _ in jobs]}")
  procs: dict[str, subprocess.Popen[bytes]] = {}
  paths: dict[str, Path] = {}
  for role, pkl in jobs:
    role_rate = cfg.detector_fps if role == "detector" else rate_hz
    role_rate = 0.0 if iters else role_rate
    result_path = cfg.work_root / "workers" / f"{phase}-{role}.json"
    if result_path.exists():
      result_path.unlink()
    cmd = [
      cfg.python, "-B", str(cfg.worker_script), "--worker", "--role", role, "--phase", phase, "--pkl", str(pkl), "--result", str(result_path),
      "--offroad-param", str(cfg.offroad_param), "--parent-pid", str(os.getpid()), "--rate", str(role_rate), "--duration", str(duration_s),
      "--iters", str(iters), "--warmup", str(warmup),
    ]
    wd.check()  # immediately before every launch
    procs[role] = sup.spawn(f"{phase}-{role}", cmd, _child_env(cfg), cfg.openpilot_root, cfg.work_root / "logs" / f"{phase}-{role}.log")
    paths[role] = result_path
  deadline = time.monotonic() + timeout_s
  streams: dict[str, dict[str, Any]] = {}
  for role, proc in procs.items():
    code, timed_out = _wait_supervised(sup, wd, proc, max(0.0, deadline - time.monotonic()))
    stream = _load_stream(paths[role])
    stream.update({"exit_code": code, "timed_out": timed_out, "role": role, "phase": phase, "pkl": str(dict(jobs)[role])})
    role_rate = 0.0 if iters else (cfg.detector_fps if role == "detector" else rate_hz)
    min_count = iters if iters else int(math.ceil(duration_s * role_rate * cfg.min_sample_frac))
    min_hz = None if not role_rate else cfg.min_rate_frac * role_rate
    streams[role] = _validate_stream(stream, max(min_count, 1), min_hz)
    log(f"phase {phase}: {role} {'healthy' if streams[role]['healthy'] else 'UNHEALTHY: ' + '; '.join(streams[role]['problems'])} "
        + f"p99 {streams[role]['latency_ms']['p99_ms']} ms n={streams[role]['latency_ms']['count']}")
  if wd.tripped.is_set():
    raise BenchmarkAborted(f"offroad watchdog tripped: {wd.reason}", EXIT_ABORTED_OFFROAD)
  return streams


def _load_stream(path: Path) -> dict[str, Any]:
  if not path.exists():
    return {"status": "missing"}
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
  except (OSError, ValueError) as exc:
    return {"status": "invalid", "error": f"unreadable result: {exc}"}
  if not isinstance(data, dict):
    return {"status": "invalid", "error": "result is not a JSON object"}
  data.setdefault("status", "present")
  return data


# --------------------------------------------------------------------------- worker side


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
  tmp = path.with_suffix(path.suffix + ".tmp")
  tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
  os.replace(tmp, path)


def worker_main(args: argparse.Namespace) -> int:
  """Child process: load one out-of-band pickle on the GPU and run it paced or unpaced; never touches params."""
  result_path = Path(args.result)
  offroad_param = Path(args.offroad_param)
  out: dict[str, Any] = {
    "role": args.role, "phase": args.phase, "pkl": args.pkl, "pid": os.getpid(), "rate_hz": args.rate, "duration_s": args.duration,
    "target_iters": args.iters, "samples_ms": [], "late": 0, "completed": False, "offroad_tripped": False, "outputs_finite": None, "error": None,
  }

  def guard() -> None:
    if os.getppid() != args.parent_pid:
      out["error"] = "supervisor disappeared"
      _write_json_atomic(result_path, out)
      sys.exit(EXIT_WORKER_ORPHANED)
    try:
      assert_offroad(offroad_param)
    except RuntimeError as exc:
      out["offroad_tripped"] = True
      out["error"] = str(exc)
      _write_json_atomic(result_path, out)
      sys.exit(EXIT_ABORTED_OFFROAD)

  try:
    guard()
    from openpilot.selfdrive.modeld.helpers import load_oob
    from tinygrad.tensor import Tensor

    jits = load_oob(Path(args.pkl))
    run_fn = jits["run"]
    tensors: dict[str, Any] = {}
    host_bufs: dict[str, Any] = {}
    for name, (shape, dtype, dev) in jits["input_specs"].items():
      host_np = np.zeros(shape, dtype=dtype)
      host_bufs[name] = Tensor(host_np, device="NPY")._buffer()
      tensors[name] = Tensor(host_np, device=dev).realize()
    outputs = {name: Tensor(np.zeros(shape, dtype=dtype), device=dev).realize() for name, (shape, dtype, dev) in jits["output_specs"].items()}
    guard()

    finite = True

    def step() -> float:
      nonlocal finite
      t0 = time.perf_counter()
      for name, t in tensors.items():
        t._buffer().copy_from(host_bufs[name])
      run_fn(output_buffers=outputs, **tensors)
      for out_t in outputs.values():
        arr = out_t.numpy()
        if not np.all(np.isfinite(arr)):
          finite = False
      return (time.perf_counter() - t0) * 1e3

    for _ in range(max(0, args.warmup)):
      guard()
      step()
    period = 1.0 / args.rate if args.rate > 0 else 0.0
    t_start = time.monotonic()
    next_t = t_start
    n = 0
    while True:
      guard()
      if args.iters and n >= args.iters:
        break
      if not args.iters and time.monotonic() - t_start >= args.duration:
        break
      ms = step()
      n += 1
      if len(out["samples_ms"]) < WORKER_SAMPLE_CAP:
        out["samples_ms"].append(round(ms, 3))
      if period:
        next_t += period
        sleep_s = next_t - time.monotonic()
        if sleep_s > 0:
          time.sleep(sleep_s)
        else:
          out["late"] += 1
          next_t = time.monotonic()
    elapsed = time.monotonic() - t_start
    out.update(
      {
        "count": n, "elapsed_s": round(elapsed, 3), "achieved_hz": round(n / elapsed, 3) if elapsed > 0 else 0.0,
        "late_frac": round(out["late"] / n, 5) if n else 1.0, "outputs_finite": finite, "completed": True,
      }
    )
    guard()
    _write_json_atomic(result_path, out)
    return 0
  except SystemExit:
    raise
  except Exception as exc:  # report, never swallow: the supervisor fails the stream
    out["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
    _write_json_atomic(result_path, out)
    return 1


# --------------------------------------------------------------------------- cli


def _parse_load_pkl(spec: str) -> tuple[str, Path]:
  role, _, path = spec.partition("=")
  if not role or not path or role == "detector":
    raise argparse.ArgumentTypeError("expected ROLE=PATH with ROLE != detector")
  return role, Path(path)


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description="Parked comma four GPU contention benchmark for the C4 detector (supervisor and worker modes).")
  parser.add_argument("--onnx", type=Path, help="Sanitized static ONNX model under the work root")
  parser.add_argument("--pkl", type=Path, help="Compiled tinygrad QCOM pickle (created if missing); must be under the work root")
  parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT, help="The only directory the script writes to")
  parser.add_argument("--openpilot-root", type=Path, default=DEFAULT_OPENPILOT_ROOT)
  parser.add_argument("--load-pkl", type=_parse_load_pkl, action="append", default=[],
                      help="ROLE=PATH load generator pickle (repeatable); default: stock driving and dmonitoring pickles")
  parser.add_argument("--fps", type=float, default=2.0, help="Detector rate during the treatment phase")
  parser.add_argument("--phase-seconds", type=float, default=30.0, help="Seconds per baseline/treatment window")
  parser.add_argument("--standalone-iters", type=int, default=80)
  parser.add_argument("--output-json", type=Path, default=None, help="Default: <work-root>/result.json")
  # worker mode (internal)
  parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
  parser.add_argument("--role", default="", help=argparse.SUPPRESS)
  parser.add_argument("--phase", default="", help=argparse.SUPPRESS)
  parser.add_argument("--result", default="", help=argparse.SUPPRESS)
  parser.add_argument("--offroad-param", default=str(OFFROAD_PARAM_PATH), help=argparse.SUPPRESS)
  parser.add_argument("--parent-pid", type=int, default=0, help=argparse.SUPPRESS)
  parser.add_argument("--rate", type=float, default=0.0, help=argparse.SUPPRESS)
  parser.add_argument("--duration", type=float, default=0.0, help=argparse.SUPPRESS)
  parser.add_argument("--iters", type=int, default=0, help=argparse.SUPPRESS)
  parser.add_argument("--warmup", type=int, default=1, help=argparse.SUPPRESS)
  args = parser.parse_args(argv)

  if args.worker:
    return worker_main(args)
  if args.onnx is None or args.pkl is None:
    parser.error("--onnx and --pkl are required")
  cfg = BenchmarkConfig(
    onnx_path=args.onnx, pkl_path=args.pkl, work_root=args.work_root, openpilot_root=args.openpilot_root, load_pkls=dict(args.load_pkl),
    detector_fps=args.fps, standalone_iters=args.standalone_iters, phase_seconds=args.phase_seconds,
  )
  output_json = args.output_json or (cfg.work_root / "result.json")
  if not output_json.resolve().is_relative_to(cfg.work_root.resolve()):
    print(f"REFUSED: --output-json {output_json} is not under the work root {cfg.work_root}", file=sys.stderr)
    return EXIT_REFUSED

  def write(result: dict[str, Any]) -> None:
    output_json.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(output_json, result)
    print(json.dumps({k: v for k, v in result.items() if k != "phases"}, indent=2))

  try:
    result = run_parked_benchmark(cfg)
  except BenchmarkAborted as exc:
    print(f"ABORTED: {exc}", file=sys.stderr)
    write((exc.result or {}) | {"aborted": str(exc), "gate_pass": False, "exit_code": exc.exit_code})
    return exc.exit_code
  except RuntimeError as exc:
    print(f"REFUSED: {exc}", file=sys.stderr)
    write({"refused": str(exc), "gate_pass": False, "exit_code": EXIT_REFUSED})
    return EXIT_REFUSED
  write(result)
  return 0 if result["gate_pass"] else EXIT_GATE_FAIL


if __name__ == "__main__":
  sys.exit(main())
