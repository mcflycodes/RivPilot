"""Result-level stand-in for on_device_benchmark.py's worker mode: same CLI and barrier protocol, no GPU.

Used for gate-logic tests where the content of a stream is scripted. Behaviour is driven by variables passed
through BenchmarkConfig.child_env_extra (the child environment is an allowlist):

FAKE_WORKER_LOG            append "<phase> <role>" when launched (launch order evidence)
FAKE_WORKER_PIDDIR         write <phase>-<role>.pid so tests can verify the process is gone
FAKE_WORKER_SLEEP          seconds of pretend work after the common start (default 0.2)
FAKE_WORKER_FLIP_AT        "<when>:<phase>:<role>" -> write b"0" to --offroad-param at launch or at the start of work
FAKE_WORKER_FLIP_TIME      optional path for the monotonic timestamp immediately before that flip
FAKE_WORKER_FLIP_AFTER     "<phase>:<role>" -> write the result, then b"0" to --offroad-param, then exit
FAKE_WORKER_MODE           healthy | empty | nan | crash | slow | p99_high | incomplete | not_finite
FAKE_WORKER_MODE_TARGET    "<phase>:<role>" the MODE applies to (default: every worker)
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

LATENCY_MS = {"driving": 22.0, "dmonitoring": 15.0, "detector": 9.0}


def main() -> int:
  p = argparse.ArgumentParser()
  for name in ("--role", "--phase", "--pkl", "--result", "--offroad-param"):
    p.add_argument(name, required=True)
  p.add_argument("--worker", action="store_true")
  p.add_argument("--supervisor-pid", type=int, default=0)
  p.add_argument("--deadline-s", type=float, default=0.0)
  p.add_argument("--rate", type=float, default=0.0)
  p.add_argument("--duration", type=float, default=0.0)
  p.add_argument("--iters", type=int, default=0)
  p.add_argument("--warmup", type=int, default=1)
  a = p.parse_args()
  key = f"{a.phase}:{a.role}"

  def flip_offroad(when: str) -> None:
    if os.environ.get("FAKE_WORKER_FLIP_AT") == f"{when}:{key}":
      if timestamp := os.environ.get("FAKE_WORKER_FLIP_TIME"):
        Path(timestamp).write_text(str(time.monotonic()), encoding="utf-8")
      Path(a.offroad_param).write_bytes(b"0")

  if log := os.environ.get("FAKE_WORKER_LOG"):
    with open(log, "a", encoding="utf-8") as fh:
      fh.write(f"{a.phase} {a.role}\n")
  if piddir := os.environ.get("FAKE_WORKER_PIDDIR"):
    Path(piddir, f"{a.phase}-{a.role}.pid").write_text(str(os.getpid()), encoding="utf-8")
  flip_offroad("launch")
  mode = os.environ.get("FAKE_WORKER_MODE", "healthy")
  if (target := os.environ.get("FAKE_WORKER_MODE_TARGET")) and target != key:
    mode = "healthy"
  if mode == "crash":
    return 1

  # Barrier protocol: report ready, wait for the common start, sleep until it.
  result = Path(a.result)
  result.with_suffix(".ready").write_text(json.dumps({"pid": os.getpid(), "t_ready": time.monotonic()}), encoding="utf-8")
  start_path = result.parent / f"{a.phase}.start"
  while not start_path.exists():
    time.sleep(0.01)
  start = json.loads(start_path.read_text(encoding="utf-8"))
  t_start = float(start["t_start"])
  while time.monotonic() < t_start:
    time.sleep(0.005)
  flip_offroad("work")
  time.sleep(float(os.environ.get("FAKE_WORKER_SLEEP", "0.2")))

  n = a.iters if a.iters else int(round(a.duration * a.rate))
  base = LATENCY_MS.get(a.role, 10.0)
  if mode == "p99_high":
    base = 40.0
  samples = [round(base + 0.01 * (i % 7), 3) for i in range(n)]
  step = (1.0 / a.rate) if a.rate else 0.01
  times = [round(t_start + i * step, 4) for i in range(n)]
  if mode == "empty":
    samples, times = [], []
  if mode == "nan":
    samples = [float("nan")] * n
  achieved = a.rate if a.rate else (n / 0.5)
  if mode == "slow":
    achieved = a.rate * 0.5
  t_last_end = (times[-1] if times else t_start) + base / 1000.0
  if a.duration:
    t_last_end = max(t_last_end, t_start + a.duration)
  out = {
    "role": a.role, "phase": a.phase, "pkl": a.pkl, "pid": os.getpid(), "rate_hz": a.rate, "duration_s": a.duration, "target_iters": a.iters,
    "samples_ms": samples, "samples_t": times, "count": len(samples), "elapsed_s": a.duration or 0.5, "achieved_hz": achieved, "late": 0,
    "late_frac": 0.0, "ready": True,
    "window": {"t_ready": t_start - 0.5, "t_start_planned": t_start, "t_end_planned": start.get("t_end"), "t_first_step": t_start,
               "t_last_step_end": round(t_last_end, 4)},
    "outputs_finite": mode != "not_finite", "completed": mode != "incomplete", "offroad_tripped": False, "error": None,
  }
  result.write_text(json.dumps(out), encoding="utf-8")
  if os.environ.get("FAKE_WORKER_FLIP_AFTER") == key:
    Path(a.offroad_param).write_bytes(b"0")
  return 0


if __name__ == "__main__":
  sys.exit(main())
