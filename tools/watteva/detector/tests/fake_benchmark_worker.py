"""Stand-in for on_device_benchmark.py's worker mode: same CLI, no GPU, behaviour driven by env vars.

FAKE_WORKER_LOG            append "<phase> <role>" when launched (launch order evidence)
FAKE_WORKER_PIDDIR         write <phase>-<role>.pid so tests can verify the process is gone
FAKE_WORKER_SLEEP          seconds to sleep before writing the result (default 0.2)
FAKE_WORKER_FLIP_AT        "<phase>:<role>" -> write b"0" to --offroad-param right after launch, then sleep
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
  p.add_argument("--parent-pid", type=int, default=0)
  p.add_argument("--rate", type=float, default=0.0)
  p.add_argument("--duration", type=float, default=0.0)
  p.add_argument("--iters", type=int, default=0)
  p.add_argument("--warmup", type=int, default=1)
  a = p.parse_args()
  key = f"{a.phase}:{a.role}"
  if log := os.environ.get("FAKE_WORKER_LOG"):
    with open(log, "a", encoding="utf-8") as fh:
      fh.write(f"{a.phase} {a.role}\n")
  if piddir := os.environ.get("FAKE_WORKER_PIDDIR"):
    Path(piddir, f"{a.phase}-{a.role}.pid").write_text(str(os.getpid()), encoding="utf-8")
  if os.environ.get("FAKE_WORKER_FLIP_AT") == key:
    Path(a.offroad_param).write_bytes(b"0")
  time.sleep(float(os.environ.get("FAKE_WORKER_SLEEP", "0.2")))

  mode = os.environ.get("FAKE_WORKER_MODE", "healthy")
  if (target := os.environ.get("FAKE_WORKER_MODE_TARGET")) and target != key:
    mode = "healthy"
  if mode == "crash":
    return 1
  n = a.iters if a.iters else int(round(a.duration * a.rate))
  base = LATENCY_MS.get(a.role, 10.0)
  if mode == "p99_high":
    base = 40.0
  samples = [round(base + 0.01 * (i % 7), 3) for i in range(n)]
  if mode == "empty":
    samples = []
  if mode == "nan":
    samples = [float("nan")] * n
  achieved = a.rate if a.rate else (n / 0.5)
  if mode == "slow":
    achieved = a.rate * 0.5
  out = {
    "role": a.role, "phase": a.phase, "pkl": a.pkl, "pid": os.getpid(), "rate_hz": a.rate, "duration_s": a.duration, "target_iters": a.iters,
    "samples_ms": samples, "count": len(samples), "elapsed_s": a.duration or 0.5, "achieved_hz": achieved, "late": 0, "late_frac": 0.0,
    "outputs_finite": mode != "not_finite", "completed": mode != "incomplete", "offroad_tripped": False, "error": None,
  }
  Path(a.result).write_text(json.dumps(out), encoding="utf-8")
  if os.environ.get("FAKE_WORKER_FLIP_AFTER") == key:
    Path(a.offroad_param).write_bytes(b"0")
  return 0


if __name__ == "__main__":
  sys.exit(main())
