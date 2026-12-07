"""Supervisor tests for on_device_benchmark.py with fake workers (no GPU, no device, no params written)."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tools.watteva.detector import on_device_benchmark as odb

FAKE_WORKER = Path(__file__).resolve().parent / "fake_benchmark_worker.py"
REPO_ROOT = Path(__file__).resolve().parents[4]


def _write_params(params_dir: Path) -> dict[str, bytes]:
  params_dir.mkdir(parents=True, exist_ok=True)
  values = {"IsOffroad": b"1", "IsDriverViewEnabled": b"0", "ChestnutRetry": b"0", "ModelRunnerTypeCache": b"1"}
  for k, v in values.items():
    (params_dir / k).write_bytes(v)
  return values


def _config(tmp_path: Path, **overrides) -> "odb.BenchmarkConfig":
  work = tmp_path / "work"
  work.mkdir(exist_ok=True)
  pkl = work / "det.pkl"
  pkl.write_bytes(b"x" * 2048)  # "compiled" already: no compile step
  models = tmp_path / "models"
  models.mkdir(exist_ok=True)
  for name in ("driving", "dm"):
    (models / f"{name}.pkl").write_bytes(b"y" * 2048)
  cfg = odb.BenchmarkConfig(
    onnx_path=work / "det.onnx", pkl_path=pkl, work_root=work, openpilot_root=tmp_path,
    load_pkls={"driving": models / "driving.pkl", "dmonitoring": models / "dm.pkl"}, detector_fps=2.0, standalone_iters=5, phase_seconds=1.0,
    warmup_iters=0, offroad_param=tmp_path / "params" / "IsOffroad", params_dir=tmp_path / "params", launch_margin_s=5.0, probe_timeout_s=5.0,
    worker_script=FAKE_WORKER,
  )
  for k, v in overrides.items():
    setattr(cfg, k, v)
  return cfg


def _tree(root: Path) -> dict[str, bytes]:
  return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# --------------------------------------------------------------------------- offroad gate


def test_assert_offroad_requires_literal_1(tmp_path: Path) -> None:
  p = tmp_path / "IsOffroad"
  with pytest.raises(RuntimeError, match="missing"):
    odb.assert_offroad(p)
  for bad in (b"", b"0", b"0\n", b"1\n", b" 1\n", b"01", b"1 ", b"true"):
    p.write_bytes(bad)
    with pytest.raises(RuntimeError, match="not offroad"):
      odb.assert_offroad(p)
  p.write_bytes(b"1")
  odb.assert_offroad(p)


# --------------------------------------------------------------------------- healthy run and mutation audit


def test_healthy_fake_run_passes_gate_and_writes_only_under_work_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  values = _write_params(tmp_path / "params")
  decoy = tmp_path / "decoy"
  decoy.mkdir()
  (decoy / "keep").write_bytes(b"k")
  log_path = tmp_path / "launch.log"
  monkeypatch.setenv("FAKE_WORKER_LOG", str(log_path))
  monkeypatch.setenv("FAKE_WORKER_SLEEP", "0.05")
  cfg = _config(tmp_path)
  before = _tree(tmp_path)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  after = _tree(tmp_path)

  assert result["gate_pass"] is True, result["reasons"]
  assert result["params_changed"] == {} and result["children_exited"] is True
  assert result["driving_model_p99_delta_ms"] == 0.0
  assert result["standalone_detector_qcom_ms"]["count"] == 5
  # launch order: probe (3 models), standalone, baseline (2 load generators), treatment (3)
  launches = log_path.read_text().split("\n")
  assert set(launches[:3]) == {"probe detector", "probe driving", "probe dmonitoring"}
  assert launches[3] == "standalone detector"
  assert set(launches[4:6]) == {"baseline driving", "baseline dmonitoring"}
  assert set(launches[6:9]) == {"treatment driving", "treatment dmonitoring", "treatment detector"}
  # mutation audit: params byte-identical, decoy untouched, every new or changed file under the work root
  for k, v in values.items():
    assert (tmp_path / "params" / k).read_bytes() == v
  changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
  assert changed and all(k.startswith("work/") for k in changed if k != "launch.log"), changed
  allowed_dirs = ("work/workers/", "work/logs/", "work/cache/")
  for k in changed - {"launch.log"}:
    assert k.startswith(allowed_dirs) or k in ("work/result.json",), k
  assert (tmp_path / "params" / "IsDriverViewEnabled").read_bytes() == b"0"


# --------------------------------------------------------------------------- missing / failed streams


@pytest.mark.parametrize(
  ("mode", "target", "expect"),
  [
    ("empty", "treatment:driving", "samples"),
    ("crash", "treatment:detector", "no result file"),
    ("nan", "baseline:driving", "non-finite"),
    ("slow", "treatment:detector", "Hz"),
    ("incomplete", "treatment:dmonitoring", "complete"),
    ("not_finite", "standalone:detector", "finite"),
    ("p99_high", "treatment:driving", "p99"),
  ],
)
def test_absent_or_failed_streams_fail_the_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, target: str, expect: str) -> None:
  _write_params(tmp_path / "params")
  monkeypatch.setenv("FAKE_WORKER_SLEEP", "0.05")
  monkeypatch.setenv("FAKE_WORKER_MODE", mode)
  monkeypatch.setenv("FAKE_WORKER_MODE_TARGET", target)
  result = odb.run_parked_benchmark(_config(tmp_path), log=lambda _m: None)
  assert result["gate_pass"] is False
  assert any(expect in r for r in result["reasons"]), result["reasons"]
  assert result["children_exited"] is True and result["params_changed"] == {}


def test_probe_failure_refuses_before_any_timed_phase(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  _write_params(tmp_path / "params")
  log_path = tmp_path / "launch.log"
  monkeypatch.setenv("FAKE_WORKER_LOG", str(log_path))
  monkeypatch.setenv("FAKE_WORKER_SLEEP", "0.05")
  monkeypatch.setenv("FAKE_WORKER_MODE", "crash")
  monkeypatch.setenv("FAKE_WORKER_MODE_TARGET", "probe:driving")
  with pytest.raises(RuntimeError, match="not ready"):
    odb.run_parked_benchmark(_config(tmp_path), log=lambda _m: None)
  assert "standalone detector" not in log_path.read_text()


def test_evaluate_gate_fails_closed_on_empty_inputs() -> None:
  cfg = odb.BenchmarkConfig(onnx_path=Path("a"), pkl_path=Path("b"))
  gate = odb.evaluate_gate({}, {}, {}, cfg, {}, [])
  assert gate["gate_pass"] is False
  assert any("absent" in r for r in gate["reasons"])
  empty = odb._validate_stream({"status": "present", "samples_ms": [], "completed": True, "exit_code": 0, "outputs_finite": True}, 10, None)
  assert empty["healthy"] is False and empty["latency_ms"]["count"] == 0


# --------------------------------------------------------------------------- offroad flip during every phase


@pytest.mark.parametrize("flip", ["compile:compile", "probe:detector", "probe:dmonitoring", "standalone:detector", "baseline:driving", "treatment:detector"])
def test_offroad_flip_during_phase_aborts_before_next_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flip: str) -> None:
  _write_params(tmp_path / "params")
  log_path = tmp_path / "launch.log"
  piddir = tmp_path / "pids"
  piddir.mkdir()
  monkeypatch.setenv("FAKE_WORKER_LOG", str(log_path))
  monkeypatch.setenv("FAKE_WORKER_PIDDIR", str(piddir))
  sleep_s = 1.5
  monkeypatch.setenv("FAKE_WORKER_SLEEP", str(sleep_s))  # the watchdog (100 ms) must cut this short
  monkeypatch.setenv("FAKE_WORKER_FLIP_AT", flip)
  cfg = _config(tmp_path, phase_seconds=sleep_s)
  phase, role = flip.split(":")
  if phase == "compile":
    cfg.pkl_path.unlink()
    cfg.onnx_path.write_bytes(b"onnx")
    compiler = tmp_path / "fake_compile.py"
    compiler.write_text(
      "\n".join([
        "import sys, time, pathlib",
        f"pathlib.Path({str(cfg.offroad_param)!r}).write_bytes(b'0')",
        f"time.sleep({sleep_s})",
        "pathlib.Path(sys.argv[2]).write_bytes(b'z' * 2048)",
      ]),
      encoding="utf-8",
    )
    cfg.compiler_script = compiler
  t0 = time.monotonic()
  with pytest.raises(odb.BenchmarkAborted) as info:
    odb.run_parked_benchmark(cfg, log=lambda _m: None)
  elapsed = time.monotonic() - t0
  assert info.value.exit_code == odb.EXIT_ABORTED_OFFROAD
  order = ["probe", "standalone", "baseline", "treatment"]
  completed_before = order.index(phase) if phase in order else 0  # phases that ran to completion before the flip
  assert elapsed < completed_before * sleep_s + 1.0, f"abort took {elapsed:.1f}s; watchdog did not cut the phase short"
  launches = log_path.read_text().split("\n") if log_path.exists() else []
  later = order[order.index(phase) + 1 :] if phase in order else order
  assert not any(line.startswith(p + " ") for line in launches for p in later), launches
  for pid_file in piddir.glob("*.pid"):  # every launched worker is gone
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
      os.kill(pid, 0)
  assert info.value.result is not None and info.value.result["children_exited"] is True


def test_offroad_flip_between_phases_is_caught_immediately_before_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  _write_params(tmp_path / "params")
  log_path = tmp_path / "launch.log"
  monkeypatch.setenv("FAKE_WORKER_LOG", str(log_path))
  monkeypatch.setenv("FAKE_WORKER_SLEEP", "0.05")
  monkeypatch.setenv("FAKE_WORKER_FLIP_AFTER", "standalone:detector")
  with pytest.raises(odb.BenchmarkAborted) as info:
    odb.run_parked_benchmark(_config(tmp_path), log=lambda _m: None)
  assert info.value.exit_code == odb.EXIT_ABORTED_OFFROAD
  assert "baseline" not in log_path.read_text()


# --------------------------------------------------------------------------- termination signals


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_termination_signal_tears_down_workers_and_leaves_params_alone(tmp_path: Path, sig: signal.Signals) -> None:
  values = _write_params(tmp_path / "params")
  work = tmp_path / "work"
  work.mkdir()
  (work / "det.pkl").write_bytes(b"x" * 2048)
  piddir = tmp_path / "pids"
  piddir.mkdir()
  env = os.environ | {
    "PYTHONPATH": str(REPO_ROOT), "FAKE_WORKER_PIDDIR": str(piddir), "FAKE_WORKER_SLEEP": "20", "PYTHONDONTWRITEBYTECODE": "1",
  }
  # The supervisor is driven through its real CLI; only the worker script is faked.
  params_dir = tmp_path / "params"
  overrides = f"worker_script=Path({str(FAKE_WORKER)!r}), offroad_param=Path({str(params_dir / 'IsOffroad')!r}), params_dir=Path({str(params_dir)!r})"
  code = "\n".join([
    "import functools, sys; from pathlib import Path",
    "from tools.watteva.detector import on_device_benchmark as odb",
    f"odb.BenchmarkConfig = functools.partial(odb.BenchmarkConfig, {overrides})",
    "sys.exit(odb.main(sys.argv[1:]))",
  ])
  cmd = [
    sys.executable, "-c", code, "--onnx", str(work / "det.onnx"), "--pkl", str(work / "det.pkl"), "--work-root", str(work), "--openpilot-root", str(tmp_path),
    "--load-pkl", f"driving={work / 'det.pkl'}", "--phase-seconds", "20", "--standalone-iters", "3",
  ]
  proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(REPO_ROOT))
  try:
    deadline = time.monotonic() + 15.0
    while not (piddir / "probe-detector.pid").exists():
      assert proc.poll() is None, proc.communicate()
      assert time.monotonic() < deadline, "supervisor never launched the first worker"
      time.sleep(0.05)
    time.sleep(0.2)
    proc.send_signal(sig)
    out, err = proc.communicate(timeout=15.0)
  finally:
    if proc.poll() is None:
      proc.kill()
  assert proc.returncode == odb.EXIT_ABORTED_SIGNAL, (out, err)
  assert sig.name in err
  for pid_file in piddir.glob("*.pid"):
    with pytest.raises(ProcessLookupError):
      os.kill(int(pid_file.read_text()), 0)
  result = json.loads((work / "result.json").read_text())
  assert result["gate_pass"] is False and sig.name in result["aborted"]
  assert result["children_exited"] is True and result["params_changed"] == {}
  for k, v in values.items():
    assert (tmp_path / "params" / k).read_bytes() == v


def test_refuses_pkl_outside_work_root(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, pkl_path=tmp_path / "elsewhere.pkl")
  with pytest.raises(RuntimeError, match="not under the work root"):
    odb.run_parked_benchmark(cfg, log=lambda _m: None)


def test_refuses_lfs_pointer_load_pickle(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path)
  cfg.load_pkls["driving"].write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 1\n")
  with pytest.raises(RuntimeError, match="LFS pointer"):
    odb.run_parked_benchmark(cfg, log=lambda _m: None)
