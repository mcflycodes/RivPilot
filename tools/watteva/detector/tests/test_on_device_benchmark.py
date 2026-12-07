"""Supervisor and child-guard tests for on_device_benchmark.py (no GPU, no device, no params written).

Two stand-ins are used: `fake_benchmark_worker.py` replaces the worker with scripted results (gate-logic tests), and
`fake_gpu_backend_worker.py` runs the REAL worker and guard code with only load_oob/Tensor faked (lifetime, barrier,
environment and serialisation tests).
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tools.watteva.detector import on_device_benchmark as odb

HERE = Path(__file__).resolve().parent
FAKE_WORKER = HERE / "fake_benchmark_worker.py"
FAKE_GPU_WORKER = HERE / "fake_gpu_backend_worker.py"
REPO_ROOT = HERE.parents[3]
CONFIG_PATHS = ("worker_script", "compiler_script", "offroad_param", "params_dir")


def _write_params(params_dir: Path) -> dict[str, bytes]:
  params_dir.mkdir(parents=True, exist_ok=True)
  values = {"IsOffroad": b"1", "IsDriverViewEnabled": b"0", "ChestnutRetry": b"0", "ModelRunnerTypeCache": b"1"}
  for k, v in values.items():
    (params_dir / k).write_bytes(v)
  return values


def _config(tmp_path: Path, env: dict[str, str] | None = None, **overrides) -> "odb.BenchmarkConfig":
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
    run_margin_s=3.0, worker_script=FAKE_WORKER, child_env_extra=dict(env or {}),
  )
  for k, v in overrides.items():
    setattr(cfg, k, v)
  return cfg


def _tree(root: Path) -> dict[str, bytes]:
  return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _gone(pid: int) -> bool:
  """True when the pid no longer exists or is a zombie (killed, not yet reaped by its new parent)."""
  try:
    os.kill(pid, 0)
  except ProcessLookupError:
    return True
  try:
    state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
  except OSError:
    return True
  return state in ("Z", "X")


def _wait_gone(pids: list[int], timeout_s: float) -> list[int]:
  deadline = time.monotonic() + timeout_s
  while time.monotonic() < deadline and not all(_gone(p) for p in pids):
    time.sleep(0.02)
  return [p for p in pids if not _gone(p)]


def _wait_file(path: Path, timeout_s: float, proc: subprocess.Popen | None = None) -> None:
  deadline = time.monotonic() + timeout_s
  while not path.exists():
    if proc is not None and proc.poll() is not None:
      out, err = proc.communicate()
      raise AssertionError(f"process exited early ({proc.returncode}) before {path.name}: {out!r} {err!r}")
    assert time.monotonic() < deadline, f"{path} never appeared"
    time.sleep(0.02)


def _pids(piddir: Path) -> list[int]:
  return [int(p.read_text()) for p in piddir.glob("*.pid")]


def _start_supervisor_cli(tmp_path: Path, overrides: dict, cli: list[str]) -> subprocess.Popen:
  """Drive the real supervisor CLI in a subprocess; BenchmarkConfig defaults are overridden through an env JSON."""
  ov = dict(overrides)
  for k in CONFIG_PATHS:
    if k in ov:
      ov[k] = str(ov[k])
  code = "\n".join([
    "import functools, json, os, sys; from pathlib import Path",
    "from tools.watteva.detector import on_device_benchmark as odb",
    "ov = json.loads(os.environ['ODB_TEST_OVERRIDES'])",
    f"for k in {CONFIG_PATHS!r}:",
    "  if k in ov: ov[k] = Path(ov[k])",
    "odb.BenchmarkConfig = functools.partial(odb.BenchmarkConfig, **ov)",
    "sys.exit(odb.main(sys.argv[1:]))",
  ])
  env = os.environ | {"PYTHONPATH": str(REPO_ROOT), "PYTHONDONTWRITEBYTECODE": "1", "ODB_TEST_OVERRIDES": json.dumps(ov)}
  return subprocess.Popen([sys.executable, "-c", code, *cli], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(REPO_ROOT))


def _cli_fixture(tmp_path: Path, worker: Path, env: dict[str, str], *, phase_seconds: str = "20", fps: str = "2") -> tuple[dict, list[str], Path]:
  _write_params(tmp_path / "params")
  work = tmp_path / "work"
  work.mkdir(exist_ok=True)
  (work / "det.pkl").write_bytes(b"x" * 2048)
  (work / "load.pkl").write_bytes(b"y" * 2048)
  params_dir = tmp_path / "params"
  overrides = {
    "worker_script": worker, "offroad_param": params_dir / "IsOffroad", "params_dir": params_dir, "child_env_extra": env, "warmup_iters": 1,
    "launch_margin_s": 10.0, "probe_timeout_s": 10.0, "run_margin_s": 5.0,
  }
  cli = [
    "--onnx", str(work / "det.onnx"), "--pkl", str(work / "det.pkl"), "--work-root", str(work), "--openpilot-root", str(tmp_path),
    "--load-pkl", f"driving={work / 'load.pkl'}", "--phase-seconds", phase_seconds, "--standalone-iters", "3", "--fps", fps,
  ]
  return overrides, cli, work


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


# --------------------------------------------------------------------------- healthy run and mutation audit (scripted worker)


def test_healthy_fake_run_passes_gate_and_writes_only_under_work_root(tmp_path: Path) -> None:
  values = _write_params(tmp_path / "params")
  decoy = tmp_path / "decoy"
  decoy.mkdir()
  (decoy / "keep").write_bytes(b"k")
  log_path = tmp_path / "launch.log"
  cfg = _config(tmp_path, env={"FAKE_WORKER_LOG": str(log_path), "FAKE_WORKER_SLEEP": "0.05"})
  before = _tree(tmp_path)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  after = _tree(tmp_path)

  assert result["gate_pass"] is True, result["reasons"]
  assert result["params_changed"] == {} and result["children_exited"] is True and result["scratch_leftovers"] == []
  assert result["driving_model_p99_delta_ms"] == 0.0
  assert result["standalone_detector_qcom_ms"]["count"] == 5
  assert all(result["coverage"][r]["ok"] for r in ("driving", "dmonitoring")), result["coverage"]
  # launch order: probe (3 models), standalone, baseline (2 load generators), treatment (3)
  launches = log_path.read_text().split("\n")
  assert set(launches[:3]) == {"probe detector", "probe driving", "probe dmonitoring"}
  assert launches[3] == "standalone detector"
  assert set(launches[4:6]) == {"baseline driving", "baseline dmonitoring"}
  assert set(launches[6:9]) == {"treatment driving", "treatment dmonitoring", "treatment detector"}
  # mutation audit: params byte-identical, decoy untouched, every new or changed file under the work root, scratch dirs removed
  for k, v in values.items():
    assert (tmp_path / "params" / k).read_bytes() == v
  changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
  assert changed and all(k.startswith("work/") for k in changed if k != "launch.log"), changed
  allowed_dirs = ("work/workers/", "work/logs/", "work/cache/")
  for k in changed - {"launch.log"}:
    assert k.startswith(allowed_dirs) or k in ("work/result.json",), k
  assert not (cfg.work_root / "tmp").exists() and not (cfg.work_root / "home").exists()
  assert (tmp_path / "params" / "IsDriverViewEnabled").read_bytes() == b"0"


# --------------------------------------------------------------------------- missing / failed streams


@pytest.mark.parametrize(
  ("mode", "target", "expect"),
  [
    ("empty", "treatment:driving", "samples"),
    ("crash", "treatment:detector", "exited before ready"),
    ("nan", "baseline:driving", "non-finite"),
    ("slow", "treatment:detector", "Hz"),
    ("incomplete", "treatment:dmonitoring", "complete"),
    ("not_finite", "standalone:detector", "finite"),
    ("p99_high", "treatment:driving", "p99"),
  ],
)
def test_absent_or_failed_streams_fail_the_gate(tmp_path: Path, mode: str, target: str, expect: str) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_WORKER_SLEEP": "0.05", "FAKE_WORKER_MODE": mode, "FAKE_WORKER_MODE_TARGET": target})
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is False
  assert any(expect in r for r in result["reasons"]), result["reasons"]
  assert result["children_exited"] is True and result["params_changed"] == {}


def test_probe_failure_refuses_before_any_timed_phase(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  log_path = tmp_path / "launch.log"
  cfg = _config(tmp_path, env={"FAKE_WORKER_LOG": str(log_path), "FAKE_WORKER_SLEEP": "0.05", "FAKE_WORKER_MODE": "crash",
                               "FAKE_WORKER_MODE_TARGET": "probe:driving"})
  with pytest.raises(RuntimeError, match="not ready"):
    odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert "standalone detector" not in log_path.read_text()
  assert not (cfg.work_root / "workers" / "probe.start").exists()  # the start is never released when a worker dies before ready


def test_evaluate_gate_fails_closed_on_empty_inputs() -> None:
  cfg = odb.BenchmarkConfig(onnx_path=Path("a"), pkl_path=Path("b"))
  gate = odb.evaluate_gate({}, {}, {}, cfg, {}, [])
  assert gate["gate_pass"] is False
  assert any("absent" in r for r in gate["reasons"])
  empty = odb._validate_stream({"status": "present", "samples_ms": [], "completed": True, "exit_code": 0, "outputs_finite": True}, 10, None)
  assert empty["healthy"] is False and empty["latency_ms"]["count"] == 0
  assert any("ready" in p for p in empty["problems"]) and any("timestamps" in p for p in empty["problems"])


# --------------------------------------------------------------------------- measurement window and coverage rule (B3)


def _stream(t0: float, n: int, period: float, ms: float = 5.0, **extra) -> dict:
  times = [round(t0 + i * period, 4) for i in range(n)]
  s = {
    "status": "present", "exit_code": 0, "completed": True, "ready": True, "outputs_finite": True, "achieved_hz": 1.0 / period, "rate_hz": 1.0 / period,
    "samples_ms": [ms] * n, "samples_t": times, "late_frac": 0.0,
    "window": {"t_start_planned": t0, "t_end_planned": round(t0 + n * period, 4), "t_first_step": times[0],
               "t_last_step_end": round(times[-1] + ms / 1000.0, 4)},
  }
  s.update(extra)
  return odb._validate_stream(s, 1, None)


def test_coverage_rule_requires_sustained_load_across_the_detector_window() -> None:
  cfg = odb.BenchmarkConfig(onnx_path=Path("a"), pkl_path=Path("b"))
  det = _stream(100.0, 60, 0.5)  # detector 2 Hz for 30 s: window [100, 129.5]
  assert odb.coverage_report(det, _stream(100.0, 600, 0.05), cfg)["ok"]  # load 20 Hz for the same 30 s
  late = odb.coverage_report(det, _stream(101.0, 600, 0.05), cfg)  # load started 1 s after the detector
  assert not late["ok"] and any("started" in p for p in late["problems"])
  early = odb.coverage_report(det, _stream(100.0, 500, 0.05), cfg)  # load stopped 5 s before the detector
  assert not early["ok"] and any("ended" in p for p in early["problems"])
  disjoint = odb.coverage_report(_stream(100.45, 4, 0.05), _stream(99.0, 4, 0.05), cfg)  # the reviewer's reproduction: 0.45 s apart
  assert not disjoint["ok"] and disjoint["overlap_frac"] == 0.0
  gappy_times = [100.0 + i * 0.05 for i in range(200)] + [115.0 + i * 0.05 for i in range(300)]  # 5 s pause in the middle
  gappy = _stream(100.0, 1, 0.05)
  gappy["samples_t"] = gappy_times
  gappy["samples_ms"] = [5.0] * len(gappy_times)
  gappy["window"]["t_last_step_end"] = gappy_times[-1] + 0.005
  paused = odb.coverage_report(det, gappy, cfg)
  assert not paused["ok"] and any("paused" in p for p in paused["problems"]) and paused["max_gap_s"] == pytest.approx(5.05, abs=0.01)
  assert odb.coverage_report(det, {"samples_ms": [1.0]}, cfg)["ok"] is False  # no timestamps: fail closed


def test_gate_rejects_treatment_streams_that_do_not_overlap() -> None:
  cfg = odb.BenchmarkConfig(onnx_path=Path("a"), pkl_path=Path("b"), detector_fps=2.0)
  standalone = {"detector": _stream(10.0, 5, 0.01)}
  baseline = {"driving": _stream(50.0, 600, 0.05), "dmonitoring": _stream(50.0, 600, 0.05)}
  good = {"driving": _stream(100.0, 600, 0.05), "dmonitoring": _stream(100.0, 600, 0.05), "detector": _stream(100.0, 60, 0.5)}
  assert odb.evaluate_gate(standalone, baseline, good, cfg, {}, [])["gate_pass"] is True
  disjoint = dict(good, detector=_stream(130.0, 60, 0.5))  # every stream healthy on its own, but the detector ran after the load ended
  gate = odb.evaluate_gate(standalone, baseline, disjoint, cfg, {}, [])
  assert gate["gate_pass"] is False
  assert gate["checks"]["treatment_driving_covers_detector_window"] is False
  assert any("did not cover the detector window" in r for r in gate["reasons"])


def test_validate_stream_rejects_streams_that_do_not_span_their_window() -> None:
  full = _stream(100.0, 600, 0.05)
  assert odb._validate_stream(dict(full), 1, None, duration_s=30.0)["healthy"] is True
  two_hz = _stream(100.0, 60, 0.5)  # a slow stream's last step starts one period before the end: still spans the window
  assert odb._validate_stream(dict(two_hz), 1, None, duration_s=30.0)["healthy"] is True
  short = _stream(100.0, 10, 0.05)
  short["window"]["t_end_planned"] = 130.0  # planned 30 s, stepped for 0.5 s
  stopped = odb._validate_stream(short, 1, None, duration_s=30.0)
  assert stopped["healthy"] is False and any("before the planned end" in p for p in stopped["problems"])
  late = _stream(101.0, 580, 0.05)
  late["window"]["t_start_planned"] = 100.0
  assert any("after the common start" in p for p in odb._validate_stream(late, 1, None, duration_s=30.0)["problems"])
  early = _stream(100.0, 600, 0.05)
  early["window"]["t_first_step"] = 99.0
  assert any("before the common start" in p for p in odb._validate_stream(early, 1, None)["problems"])
  no_end = _stream(100.0, 600, 0.05)
  del no_end["window"]["t_end_planned"]
  assert any("planned end" in p for p in odb._validate_stream(no_end, 1, None, duration_s=30.0)["problems"])


# --------------------------------------------------------------------------- real worker with a fake GPU backend (B1, B2, B3, N1, N2)


def test_real_worker_end_to_end_with_fake_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  _write_params(tmp_path / "params")
  piddir = tmp_path / "pids"
  piddir.mkdir()
  monkeypatch.setenv("PROFILE", "1")  # an inherited profiling configuration must never reach a child
  monkeypatch.setenv("VIZ", "1")
  monkeypatch.setenv("FAKE_LEAK_CANARY", "1")
  cfg = _config(tmp_path, env={"FAKE_GPU_PIDDIR": str(piddir)}, worker_script=FAKE_GPU_WORKER, warmup_iters=2)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is True, result["reasons"]
  treatment = result["phases"]["treatment"]
  for role, s in treatment.items():
    assert s["healthy"], (role, s["problems"])
    assert isinstance(s["pkl"], str) and s["ready"] is True and len(s["samples_t"]) == len(s["samples_ms"]) > 0
    assert s["window"]["t_first_step"] >= s["window"]["t_start_planned"]
  assert all(result["coverage"][r]["ok"] for r in ("driving", "dmonitoring")), result["coverage"]
  assert result["coverage"]["driving"]["overlap_frac"] >= 0.95
  facts = json.loads((piddir / "treatment-detector.env").read_text())
  assert facts["PROFILE"] == "0" and facts["VIZ"] == "0" and facts["DEBUG"] == "0" and facts["canary_present"] is False
  work = str(cfg.work_root)
  assert facts["HOME"].startswith(work) and facts["TMPDIR"].startswith(work) and facts["cwd"].startswith(work) and facts["tempdir"].startswith(work)
  assert facts["pgid_is_self"] is True
  assert _wait_gone(_pids(piddir), 2.0) == []


def test_delayed_detector_load_is_held_at_the_barrier_not_measured_disjointly(tmp_path: Path) -> None:
  """The reviewer's case: detector load 0.6 s slower than the load generators, 0.2 s windows. Now everyone waits for it."""
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_GPU_LOAD_SLEEP": "treatment:detector=0.6"}, worker_script=FAKE_GPU_WORKER, phase_seconds=0.5,
                detector_fps=10.0)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is True, result["reasons"]
  t = result["phases"]["treatment"]
  for role in ("driving", "dmonitoring"):
    assert t[role]["window"]["t_first_step"] >= t["detector"]["window"]["t_ready"], "load generators were timed before the detector was ready"
    assert result["coverage"][role]["ok"] and result["coverage"][role]["overlap_frac"] >= 0.95, result["coverage"][role]


def test_worker_not_ready_within_margin_fails_the_phase_without_releasing_the_start(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  piddir = tmp_path / "pids"
  piddir.mkdir()
  cfg = _config(tmp_path, env={"FAKE_GPU_PIDDIR": str(piddir), "FAKE_GPU_LOAD_SLEEP": "treatment:detector=30"}, worker_script=FAKE_GPU_WORKER,
                launch_margin_s=1.0)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is False
  assert any("barrier failed" in r and "not ready" in r for r in result["reasons"]), result["reasons"]
  assert not (cfg.work_root / "workers" / "treatment.start").exists()
  assert result["children_exited"] is True and _wait_gone(_pids(piddir), 2.0) == []


def test_real_worker_load_failure_is_an_unhealthy_stream(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_GPU_LOAD_FAIL": "treatment:driving"}, worker_script=FAKE_GPU_WORKER)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is False
  assert any("exited before ready" in r or "fake load failure" in r for r in result["reasons"]), result["reasons"]


def test_real_worker_nan_outputs_fail_the_gate(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_GPU_NAN": "treatment:detector"}, worker_script=FAKE_GPU_WORKER)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is False and any("finite" in r for r in result["reasons"]), result["reasons"]


# --------------------------------------------------------------------------- child environment (B2)


def test_child_env_is_an_explicit_allowlist_with_profiling_forced_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  monkeypatch.setenv("PROFILE", "1")
  monkeypatch.setenv("VIZ", "2")
  monkeypatch.setenv("DEBUG", "4")
  monkeypatch.setenv("CAPTURE_PROCESS_REPLAY", "1")
  monkeypatch.setenv("SOME_RANDOM_VARIABLE", "x")
  monkeypatch.setenv("PATH", "/usr/bin")
  cfg = _config(tmp_path, env={"FAKE_WORKER_SLEEP": "0.1", "PROFILE": "1"})  # even a test extra cannot re-enable profiling
  env = odb._child_env(cfg, {"VIZ": "1", "DEV": "QCOM"})
  assert env["PROFILE"] == "0" and env["VIZ"] == "0" and env["DEBUG"] == "0" and env["CAPTURE_PROCESS_REPLAY"] == "0"
  assert env["BEAM"] == "0" and env["PARALLEL"] == "0" and env["PYTHONDONTWRITEBYTECODE"] == "1"
  assert "SOME_RANDOM_VARIABLE" not in env and env["PATH"] == "/usr/bin" and env["DEV"] == "QCOM" and env["FAKE_WORKER_SLEEP"] == "0.1"
  work = str(cfg.work_root)
  for key in ("HOME", "TMPDIR", "TMP", "TEMP", "XDG_CACHE_HOME", "CACHEDB"):
    assert env[key].startswith(work), (key, env[key])
  assert set(env) - set(odb.FORCED_CHILD_ENV) - set(odb.INHERITED_CHILD_ENV) <= {
    "PYTHONPATH", "HOME", "XDG_CACHE_HOME", "CACHEDB", "TMPDIR", "TMP", "TEMP", "DEV", "FAKE_WORKER_SLEEP",
  }


# --------------------------------------------------------------------------- compiler confinement (N2)


def _fake_compiler(tmp_path: Path, body: list[str]) -> Path:
  compiler = tmp_path / "fake_compile.py"
  compiler.write_text("\n".join(["import json, os, sys, tempfile, time, pathlib", *body]), encoding="utf-8")
  return compiler


def test_compiler_runs_from_the_scratch_tmp_which_is_removed_afterwards(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_WORKER_SLEEP": "0.05"})
  cfg.pkl_path.unlink()
  cfg.onnx_path.write_bytes(b"onnx")
  facts_path = cfg.work_root / "compile_facts.json"
  cfg.compiler_script = _fake_compiler(tmp_path, [
    "with tempfile.TemporaryFile(dir='.') as fh: fh.write(b'buffers')",  # what the pinned dump_pickle does
    "facts = dict(cwd=os.getcwd(), tmpdir=tempfile.gettempdir(), home=os.environ.get('HOME'), argv=sys.argv, profile=os.environ.get('PROFILE'))",
    f"pathlib.Path({str(facts_path)!r}).write_text(json.dumps(facts))",
    "pathlib.Path(sys.argv[2]).write_bytes(b'z' * 2048)",
  ])
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is True, result["reasons"]
  facts = json.loads(facts_path.read_text())
  scratch = str(cfg.work_root / "tmp")
  assert facts["cwd"] == scratch and facts["tmpdir"] == scratch and facts["home"] == str(cfg.work_root / "home") and facts["profile"] == "0"
  assert facts["argv"][1:] == [str(cfg.onnx_path), str(cfg.pkl_path), "--out-of-band", "--benchmark-runs", "1"]
  assert not (cfg.work_root / "tmp").exists() and result["scratch_leftovers"] == []


def test_files_left_in_the_scratch_directories_fail_the_gate(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_WORKER_SLEEP": "0.05"})
  cfg.pkl_path.unlink()
  cfg.onnx_path.write_bytes(b"onnx")
  cfg.compiler_script = _fake_compiler(tmp_path, [
    "pathlib.Path('leftover.bin').write_bytes(b'x')",
    "pathlib.Path(os.environ['HOME'], '.something').write_bytes(b'y')",
    "pathlib.Path(sys.argv[2]).write_bytes(b'z' * 2048)",
  ])
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is False
  assert sorted(result["scratch_leftovers"]) == ["home/.something", "tmp/leftover.bin"]
  assert any("unexpected files" in r for r in result["reasons"])
  assert not (cfg.work_root / "tmp").exists() and not (cfg.work_root / "home").exists()


# --------------------------------------------------------------------------- offroad flip during every phase


@pytest.mark.parametrize("flip", ["compile:compile", "probe:detector", "probe:dmonitoring", "standalone:detector", "baseline:driving", "treatment:detector"])
def test_offroad_flip_during_phase_aborts_before_next_launch(tmp_path: Path, flip: str) -> None:
  _write_params(tmp_path / "params")
  log_path = tmp_path / "launch.log"
  piddir = tmp_path / "pids"
  piddir.mkdir()
  sleep_s = 1.5
  cfg = _config(tmp_path, env={"FAKE_WORKER_LOG": str(log_path), "FAKE_WORKER_PIDDIR": str(piddir), "FAKE_WORKER_SLEEP": str(sleep_s),
                               "FAKE_WORKER_FLIP_AT": flip}, phase_seconds=sleep_s)
  phase, role = flip.split(":")
  if phase == "compile":
    cfg.pkl_path.unlink()
    cfg.onnx_path.write_bytes(b"onnx")
    cfg.compiler_script = _fake_compiler(tmp_path, [
      f"pathlib.Path({str(piddir / 'compile.pid')!r}).write_text(str(os.getpid()))",
      f"pathlib.Path({str(cfg.offroad_param)!r}).write_bytes(b'0')",
      f"time.sleep({sleep_s})",
      "pathlib.Path(sys.argv[2]).write_bytes(b'z' * 2048)",
    ])
  t0 = time.monotonic()
  with pytest.raises(odb.BenchmarkAborted) as info:
    odb.run_parked_benchmark(cfg, log=lambda _m: None)
  elapsed = time.monotonic() - t0
  assert info.value.exit_code == odb.EXIT_ABORTED_OFFROAD
  order = ["probe", "standalone", "baseline", "treatment"]
  completed_before = order.index(phase) if phase in order else 0  # phases that ran to completion before the flip
  per_phase = sleep_s + odb.BARRIER_LEAD_S + 0.5  # work + barrier lead + process start-up
  assert elapsed < completed_before * per_phase + 1.0, f"abort took {elapsed:.1f}s; watchdog did not cut the phase short"
  launches = log_path.read_text().split("\n") if log_path.exists() else []
  later = order[order.index(phase) + 1 :] if phase in order else order
  assert not any(line.startswith(p + " ") for line in launches for p in later), launches
  assert _wait_gone(_pids(piddir), 2.0) == []  # every launched child is gone
  assert info.value.result is not None and info.value.result["children_exited"] is True


def test_offroad_flip_between_phases_is_caught_immediately_before_launch(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  log_path = tmp_path / "launch.log"
  cfg = _config(tmp_path, env={"FAKE_WORKER_LOG": str(log_path), "FAKE_WORKER_SLEEP": "0.05", "FAKE_WORKER_FLIP_AFTER": "standalone:detector"})
  with pytest.raises(odb.BenchmarkAborted) as info:
    odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert info.value.exit_code == odb.EXIT_ABORTED_OFFROAD
  assert "baseline" not in log_path.read_text()


# --------------------------------------------------------------------------- termination signals and SIGKILL of the supervisor (B1)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_termination_signal_tears_down_workers_and_leaves_params_alone(tmp_path: Path, sig: signal.Signals) -> None:
  piddir = tmp_path / "pids"
  piddir.mkdir()
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_WORKER, {"FAKE_WORKER_PIDDIR": str(piddir), "FAKE_WORKER_SLEEP": "20"})
  values = {k: (tmp_path / "params" / k).read_bytes() for k in ("IsOffroad", "IsDriverViewEnabled", "ChestnutRetry", "ModelRunnerTypeCache")}
  proc = _start_supervisor_cli(tmp_path, overrides, cli)
  try:
    _wait_file(piddir / "probe-detector.pid", 15.0, proc)
    time.sleep(0.2)
    proc.send_signal(sig)
    out, err = proc.communicate(timeout=15.0)
  finally:
    if proc.poll() is None:
      proc.kill()
  assert proc.returncode == odb.EXIT_ABORTED_SIGNAL, (out, err)
  assert sig.name in err
  assert _wait_gone(_pids(piddir), 2.0) == []
  result = json.loads((work / "result.json").read_text())
  assert result["gate_pass"] is False and sig.name in result["aborted"]
  assert result["children_exited"] is True and result["params_changed"] == {}
  for k, v in values.items():
    assert (tmp_path / "params" / k).read_bytes() == v


@pytest.mark.parametrize("stage", ["compile", "model_load", "blocked_step", "paced_sleep"])
def test_supervisor_sigkill_takes_every_child_with_it(tmp_path: Path, stage: str) -> None:
  """SIGKILL skips every finally/atexit in the supervisor; the children must still die on their own, at every stage."""
  piddir = tmp_path / "pids"
  piddir.mkdir()
  env = {"FAKE_GPU_PIDDIR": str(piddir)}
  wait_for = "probe-detector.pid"
  if stage == "model_load":
    env["FAKE_GPU_LOAD_SLEEP"] = "probe:detector=60"
  elif stage == "blocked_step":
    env["FAKE_GPU_STEP_BLOCK"] = "probe:detector"
  elif stage == "paced_sleep":
    wait_for = "treatment-detector.pid"
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_GPU_WORKER, env, phase_seconds="2", fps="1")
  if stage == "compile":
    (work / "det.pkl").unlink()
    (work / "det.onnx").write_bytes(b"onnx")
    overrides["compiler_script"] = _fake_compiler(tmp_path, [
      f"pathlib.Path({str(piddir / 'compile.pid')!r}).write_text(str(os.getpid()))",
      "time.sleep(60)",
      "pathlib.Path(sys.argv[2]).write_bytes(b'z' * 2048)",
    ])
    wait_for = "compile.pid"
  proc = _start_supervisor_cli(tmp_path, overrides, cli)
  try:
    _wait_file(piddir / wait_for, 30.0, proc)
    if stage == "paced_sleep":
      time.sleep(1.2)  # past load, warmup, barrier and the first step: the detector is sleeping between 1 Hz steps
    pids = _pids(piddir)
    live = [p for p in pids if not _gone(p)]  # earlier phases' workers have legitimately finished by now
    assert live, pids
    proc.kill()  # SIGKILL: no handler, no finally, no atexit
    proc.wait(timeout=5.0)
    (tmp_path / "params" / "IsOffroad").write_bytes(b"0")  # the vehicle may go onroad right after; nothing may still be running
    assert _wait_gone(pids, 2.0) == [], "children survived the supervisor's SIGKILL"
  finally:
    if proc.poll() is None:
      proc.kill()
    for p in _pids(piddir):
      try:
        os.killpg(p, signal.SIGKILL)
      except ProcessLookupError:
        pass


# --------------------------------------------------------------------------- child guard on its own (B1)


def _spawn_real_worker(tmp_path: Path, env: dict[str, str], *, parent_pid: int, deadline_s: float) -> tuple[subprocess.Popen, Path]:
  _write_params(tmp_path / "params")
  work = tmp_path / "work"
  for d in ("workers", "tmp", "home"):
    (work / d).mkdir(parents=True, exist_ok=True)
  cfg = odb.BenchmarkConfig(onnx_path=work / "x.onnx", pkl_path=work / "x.pkl", work_root=work, openpilot_root=tmp_path,
                            offroad_param=tmp_path / "params" / "IsOffroad", params_dir=tmp_path / "params", child_env_extra=env)
  result = work / "workers" / "probe-detector.json"
  cmd = [
    sys.executable, "-B", str(FAKE_GPU_WORKER), "--worker", "--role", "detector", "--phase", "probe", "--pkl", str(work / "x.pkl"),
    "--result", str(result), "--offroad-param", str(cfg.offroad_param), "--parent-pid", str(parent_pid), "--deadline-s", str(deadline_s),
    "--rate", "0", "--duration", "0", "--iters", "3", "--warmup", "1",
  ]
  proc = subprocess.Popen(cmd, env=odb._child_env(cfg), cwd=str(work / "tmp"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          start_new_session=True)
  return proc, result


def test_child_guard_kills_a_blocked_worker_when_offroad_flips_without_any_supervisor(tmp_path: Path) -> None:
  piddir = tmp_path / "pids"
  piddir.mkdir()
  proc, result = _spawn_real_worker(tmp_path, {"FAKE_GPU_PIDDIR": str(piddir), "FAKE_GPU_STEP_BLOCK": "probe:detector"},
                                    parent_pid=os.getpid(), deadline_s=60.0)
  try:
    _wait_file(piddir / "probe-detector.pid", 15.0, proc)
    time.sleep(0.3)  # inside the blocked run() of the warmup step
    (tmp_path / "params" / "IsOffroad").write_bytes(b"0")
    proc.wait(timeout=3.0)
  finally:
    if proc.poll() is None:
      os.killpg(proc.pid, signal.SIGKILL)
  assert proc.returncode == -signal.SIGKILL
  data = json.loads(result.read_text())
  assert data["offroad_tripped"] is True and data["completed"] is False and "not offroad" in data["error"]


def test_child_guard_enforces_its_own_deadline_during_a_blocked_step(tmp_path: Path) -> None:
  piddir = tmp_path / "pids"
  piddir.mkdir()
  t0 = time.monotonic()
  proc, result = _spawn_real_worker(tmp_path, {"FAKE_GPU_PIDDIR": str(piddir), "FAKE_GPU_STEP_BLOCK": "probe:detector"},
                                    parent_pid=os.getpid(), deadline_s=0.8)
  try:
    proc.wait(timeout=5.0)
  finally:
    if proc.poll() is None:
      os.killpg(proc.pid, signal.SIGKILL)
  assert proc.returncode == -signal.SIGKILL and time.monotonic() - t0 < 4.0
  assert "deadline" in json.loads(result.read_text())["error"]


def test_child_guard_refuses_a_parent_that_is_not_the_supervisor(tmp_path: Path) -> None:
  proc, result = _spawn_real_worker(tmp_path, {}, parent_pid=1, deadline_s=60.0)
  proc.wait(timeout=10.0)
  assert proc.returncode == -signal.SIGKILL
  assert "supervisor disappeared" in json.loads(result.read_text())["error"]


def test_child_dies_with_its_parent_thread_even_while_blocked(tmp_path: Path) -> None:
  """PR_SET_PDEATHSIG: an intermediate parent spawns the worker and then exits without any cleanup."""
  piddir = tmp_path / "pids"
  piddir.mkdir()
  _write_params(tmp_path / "params")
  work = tmp_path / "work"
  for d in ("workers", "tmp", "home"):
    (work / d).mkdir(parents=True, exist_ok=True)
  cfg = odb.BenchmarkConfig(onnx_path=work / "x.onnx", pkl_path=work / "x.pkl", work_root=work, openpilot_root=tmp_path,
                            offroad_param=tmp_path / "params" / "IsOffroad", params_dir=tmp_path / "params",
                            child_env_extra={"FAKE_GPU_PIDDIR": str(piddir), "FAKE_GPU_STEP_BLOCK": "probe:detector"})
  worker_cmd = [
    sys.executable, "-B", str(FAKE_GPU_WORKER), "--worker", "--role", "detector", "--phase", "probe", "--pkl", str(work / "x.pkl"),
    "--result", str(work / "workers" / "probe-detector.json"), "--offroad-param", str(cfg.offroad_param), "--deadline-s", "60",
    "--rate", "0", "--duration", "0", "--iters", "3", "--warmup", "1",
  ]
  parent_code = "\n".join([
    "import json, os, subprocess, sys, time",
    "cmd = json.loads(sys.argv[1]) + ['--parent-pid', str(os.getpid())]",
    "p = subprocess.Popen(cmd, env=json.loads(sys.argv[2]), cwd=sys.argv[3], start_new_session=True)",
    f"while not os.path.exists({str(piddir / 'probe-detector.pid')!r}): time.sleep(0.02)",
    "time.sleep(0.3)",
    "os._exit(0)",  # no cleanup of any kind
  ])
  parent = subprocess.run([sys.executable, "-c", parent_code, json.dumps(worker_cmd), json.dumps(odb._child_env(cfg)), str(work / "tmp")],
                          timeout=30.0, check=False)
  assert parent.returncode == 0
  pids = _pids(piddir)
  assert pids
  try:
    assert _wait_gone(pids, 2.0) == [], "worker survived its parent's exit"
  finally:
    for p in pids:
      try:
        os.killpg(p, signal.SIGKILL)
      except ProcessLookupError:
        pass


def test_child_modes_require_parent_pid_and_deadline(tmp_path: Path) -> None:
  with pytest.raises(SystemExit):
    odb.main(["--worker", "--role", "detector", "--phase", "probe", "--pkl", "x", "--result", "y", "--rate", "0"])
  with pytest.raises(SystemExit):
    odb.main(["--guard-run", "--parent-pid", str(os.getpid()), "--", "script.py"])


# --------------------------------------------------------------------------- refusals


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
