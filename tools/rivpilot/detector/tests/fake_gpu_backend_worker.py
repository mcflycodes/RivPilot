"""Runs the REAL child code of on_device_benchmark.py (worker and guard modes) with the GPU backend faked in-process.

Only `openpilot.selfdrive.modeld.helpers.load_oob` and `tinygrad.tensor.Tensor` are replaced; argument parsing,
ChildGuard (parent-death signal, offroad and deadline guard), the readiness barrier, pacing, timestamps and result
writing are the product code. Knobs come through BenchmarkConfig.child_env_extra (the child environment is an
allowlist, so plain inherited variables never reach the child):

FAKE_GPU_PIDDIR       write <phase>-<role>.pid and <phase>-<role>.env (environment facts) when the model loads
FAKE_GPU_LOAD_SLEEP   "<phase>:<role>=<seconds>" sleep inside load_oob (slow model load)
FAKE_GPU_LOAD_FAIL    "<phase>:<role>" load_oob raises
FAKE_GPU_STEP_BLOCK   "<phase>:<role>" the model's run() never returns (a blocked GPU call)
FAKE_GPU_STEP_S       seconds per run() (default 0.002)
FAKE_GPU_NAN          "<phase>:<role>" outputs contain NaN
"""

import importlib.util
import json
import os
import sys
import tempfile
import time
import types
from pathlib import Path

import numpy as np


def _arg(name: str) -> str:
  return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else ""


KEY = f"{_arg('--phase')}:{_arg('--role')}"


def _knob(name: str) -> str | None:
  value = os.environ.get(name)
  if not value:
    return None
  target, _, payload = value.partition("=")
  return (payload or "1") if target == KEY else None


class Tensor:
  def __init__(self, data, device=None):
    self._np = np.array(data, copy=True)
    self.device = device

  def _buffer(self):
    return self

  def realize(self):
    return self

  def copy_from(self, src):
    self._np[...] = src._np

  def numpy(self):
    return self._np


def load_oob(path):
  if piddir := os.environ.get("FAKE_GPU_PIDDIR"):
    Path(piddir, f"{_arg('--phase')}-{_arg('--role')}.pid").write_text(str(os.getpid()), encoding="utf-8")
    facts = {
      "PROFILE": os.environ.get("PROFILE"), "VIZ": os.environ.get("VIZ"), "DEBUG": os.environ.get("DEBUG"), "HOME": os.environ.get("HOME"),
      "TMPDIR": os.environ.get("TMPDIR"), "cwd": os.getcwd(), "tempdir": tempfile.gettempdir(), "canary_present": "FAKE_LEAK_CANARY" in os.environ,
      "pgid_is_self": os.getpgrp() == os.getpid(), "pkl": str(path),
    }
    Path(piddir, f"{_arg('--phase')}-{_arg('--role')}.env").write_text(json.dumps(facts), encoding="utf-8")
  if (sleep_s := _knob("FAKE_GPU_LOAD_SLEEP")) is not None:
    time.sleep(float(sleep_s))
  if _knob("FAKE_GPU_LOAD_FAIL"):
    raise RuntimeError("fake load failure")
  step_s = float(os.environ.get("FAKE_GPU_STEP_S", "0.002"))
  block = _knob("FAKE_GPU_STEP_BLOCK") is not None
  nan = _knob("FAKE_GPU_NAN") is not None

  def run(output_buffers, **inputs):
    if block:
      time.sleep(3600.0)
    time.sleep(step_s)
    for t in output_buffers.values():
      t._np[...] = np.nan if nan else 0.5

  return {"run": run, "input_specs": {"x": ((1, 4), np.float32, "FAKE")}, "output_specs": {"y": ((1, 2), np.float32, "FAKE")}}


def _module(name: str, **attrs) -> None:
  mod = types.ModuleType(name)
  for k, v in attrs.items():
    setattr(mod, k, v)
  sys.modules[name] = mod


for _name in ("openpilot", "openpilot.selfdrive", "openpilot.selfdrive.modeld", "tinygrad"):
  _module(_name)
_module("openpilot.selfdrive.modeld.helpers", load_oob=load_oob)
_module("tinygrad.tensor", Tensor=Tensor)

if __name__ == "__main__":
  # Load the module by file, as the device does (`python on_device_benchmark.py`), not through the package __init__:
  # that would import onnxruntime, which drops a `.ses` marker in $TMPDIR and would trip the scratch-leftover audit.
  spec = importlib.util.spec_from_file_location("on_device_benchmark", Path(__file__).resolve().parents[1] / "on_device_benchmark.py")
  assert spec is not None and spec.loader is not None
  odb = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(odb)
  sys.exit(odb.main())
