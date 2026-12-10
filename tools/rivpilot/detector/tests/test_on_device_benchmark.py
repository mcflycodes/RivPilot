"""Supervisor, watchdog-unit and child-guard tests for on_device_benchmark.py (no GPU, no device, no params written).

Three stand-ins are used: `fake_benchmark_worker.py` replaces the worker with scripted results (gate-logic tests),
`fake_gpu_backend_worker.py` runs the REAL worker and guard code with only load_oob/Tensor faked (lifetime, barrier,
environment and serialisation tests), and `fake_systemd.py` stands in for `systemd-run --user` / `systemctl --user`
(unit construction, state verification, kill paths). The tests at the end use the host's real user systemd when it
is available and skip cleanly otherwise.
"""

import functools
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from tools.rivpilot.detector import on_device_benchmark as odb

HERE = Path(__file__).resolve().parent
FAKE_WORKER = HERE / "fake_benchmark_worker.py"
FAKE_GPU_WORKER = HERE / "fake_gpu_backend_worker.py"
WATCHDOG = HERE.parent / "parked_watchdog.py"
FAKE_SYSTEMD = HERE / "fake_systemd.py"
BENCH = HERE.parent / "on_device_benchmark.py"
REPO_ROOT = HERE.parents[3]
CONFIG_PATHS = ("worker_script", "compiler_script", "offroad_param", "params_dir", "cgroup_root")


def _fake_systemd(tmp_path: Path, *, record_argv: bool = False) -> dict:
  """Wrapper scripts for `systemd-run` and `systemctl` that run fake_systemd.py against a state dir under tmp_path."""
  state = tmp_path / "systemd-state"
  state.mkdir(exist_ok=True)
  bindir = tmp_path / "systemd-bin"
  bindir.mkdir(exist_ok=True)
  for tool in ("systemd-run", "systemctl"):
    record = f'printf \'%s\\n\' "$0" "$@" > "{state}/last-{tool}.argv"; ' if record_argv else ""
    (bindir / tool).write_text(f'#!/bin/sh\n{record}FAKE_SYSTEMD_STATE="{state}" exec "{sys.executable}" -B "{FAKE_SYSTEMD}" {tool} "$@"\n')
    (bindir / tool).chmod(0o700)
  (state / "cgroup").mkdir(exist_ok=True)
  (state / "cgroup" / "cgroup.controllers").write_text("memory pids\n")
  return {"systemd_run": str(bindir / "systemd-run"), "systemctl": str(bindir / "systemctl"), "cgroup_root": state / "cgroup", "state": state}


def _fake_units(state: Path) -> dict[str, dict]:
  out = {}
  for f in (state / "units").glob("*.json") if (state / "units").exists() else []:
    try:
      out[f.stem] = json.loads(f.read_text())
    except ValueError:
      pass
  return out


def _live_fake_units(state: Path) -> list[str]:
  return sorted(u for u, d in _fake_units(state).items() if d.get("ActiveState") in ("active", "activating", "deactivating"))


def _wait_no_live_fake_units(state: Path, timeout_s: float = 3.0) -> list[str]:
  deadline = time.monotonic() + timeout_s
  while _live_fake_units(state) and time.monotonic() < deadline:
    time.sleep(0.02)
  return _live_fake_units(state)


def _fake_members(state: Path) -> list[int]:
  """Every live process that fake systemd would count in any unit's cgroup (marker scan), plus every recorded main pid."""
  sys.path.insert(0, str(HERE))
  import fake_systemd

  os.environ["FAKE_SYSTEMD_STATE"] = str(state)
  pids: set[int] = set()
  for unit, data in _fake_units(state).items():
    pids.update(fake_systemd.members(unit))
    main = int(data.get("MainPID", "0") or 0)
    if main and not _gone(main):
      pids.add(main)
  return sorted(pids)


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
    run_margin_s=3.0, worker_script=FAKE_WORKER, child_env_extra=dict(env or {}), watchdog_ready_timeout_s=5.0,
  )
  fake = _fake_systemd(tmp_path)
  for k in ("systemd_run", "systemctl", "cgroup_root"):
    setattr(cfg, k, fake[k])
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


def _kill_all(pids: list[int]) -> None:
  for p in pids:
    for fn in (os.killpg, os.kill):
      try:
        fn(p, signal.SIGKILL)
      except (ProcessLookupError, PermissionError):
        pass


def _start_supervisor_cli(tmp_path: Path, overrides: dict, cli: list[str], extra_env: dict[str, str] | None = None) -> subprocess.Popen:
  """Drive the real supervisor CLI in a subprocess; BenchmarkConfig defaults are overridden through an env JSON."""
  ov = dict(overrides)
  for k in CONFIG_PATHS:
    if k in ov:
      ov[k] = str(ov[k])
  code = "\n".join([
    "import functools, json, os, sys; from pathlib import Path",
    "from tools.rivpilot.detector import on_device_benchmark as odb",
    "ov = json.loads(os.environ['ODB_TEST_OVERRIDES'])",
    f"for k in {CONFIG_PATHS!r}:",
    "  if k in ov: ov[k] = Path(ov[k])",
    "odb.BenchmarkConfig = functools.partial(odb.BenchmarkConfig, **ov)",
    "sys.exit(odb.main(sys.argv[1:]))",
  ])
  env = os.environ | {"PYTHONPATH": str(REPO_ROOT), "PYTHONDONTWRITEBYTECODE": "1", "ODB_TEST_OVERRIDES": json.dumps(ov)} | (extra_env or {})
  return subprocess.Popen([sys.executable, "-c", code, *cli], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(REPO_ROOT))


def _start_watchdog(tmp_path: Path, fake: dict, *, supervisor_pid: int | None = None, unit_glob: str = "rivpilot-bench-t-*",
                    poll_s: float = 0.05) -> tuple[subprocess.Popen, dict[str, Path]]:
  """Run parked_watchdog.py directly (the test process, or `supervisor_pid`, stands in for the supervisor)."""
  offroad = tmp_path / "params" / "IsOffroad"
  offroad.parent.mkdir(exist_ok=True)
  if not offroad.exists():
    offroad.write_bytes(b"1")
  logs = tmp_path / "wdlogs"
  logs.mkdir(exist_ok=True)
  paths = {"offroad": offroad, "ready": logs / "watchdog.ready", "note": logs / "watchdog.note", "stop": logs / "watchdog.stop"}
  pid = supervisor_pid or os.getpid()
  args = [
    sys.executable, "-B", "-I", str(WATCHDOG), "--supervisor-pid", str(pid), "--supervisor-start", odb.proc_start_time(pid), "--offroad-param",
    str(offroad), "--unit-glob", unit_glob, "--systemctl", fake["systemctl"], "--ready", str(paths["ready"]), "--note", str(paths["note"]),
    "--stop-file", str(paths["stop"]), "--poll-s", str(poll_s),
  ]
  proc = subprocess.Popen(args, env={"PATH": os.environ["PATH"]}, cwd=str(tmp_path), start_new_session=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)
  return proc, paths


def _start_fake_unit(fake: dict, unit: str, cmd: list[str], *, runtime_max_s: float = 60.0, env: dict[str, str] | None = None,
                     cwd: Path | None = None) -> None:
  """Start a unit through the fake systemd-run exactly as the supervisor does (env -i wrapper), without --wait."""
  argv = [fake["systemd_run"], "--user", "--quiet", f"--unit={unit}", "-p", "KillMode=control-group", "-p", f"RuntimeMaxSec={int(runtime_max_s)}s",
          "--", "/usr/bin/env", "-i", *[f"{k}={v}" for k, v in (env or {"PATH": os.environ["PATH"]}).items()], *cmd]
  subprocess.run(argv, check=True, cwd=str(cwd) if cwd else None, timeout=30.0)


def _cli_fixture(tmp_path: Path, worker: Path, env: dict[str, str], *, phase_seconds: str = "20", fps: str = "2",
                 fake: dict | None = None) -> tuple[dict, list[str], Path]:
  """`fake` = the fake systemd wrappers (default: create them); pass `fake={}` to use the host's real user systemd."""
  _write_params(tmp_path / "params")
  if fake is None:
    fake = _fake_systemd(tmp_path)
  work = tmp_path / "work"
  work.mkdir(exist_ok=True)
  (work / "det.pkl").write_bytes(b"x" * 2048)
  (work / "load.pkl").write_bytes(b"y" * 2048)
  (work / "dm.pkl").write_bytes(b"y" * 2048)
  params_dir = tmp_path / "params"
  overrides = {
    "worker_script": worker, "offroad_param": params_dir / "IsOffroad", "params_dir": params_dir, "child_env_extra": env, "warmup_iters": 1,
    "launch_margin_s": 10.0, "probe_timeout_s": 10.0, "run_margin_s": 5.0, "watchdog_ready_timeout_s": 5.0,
    **{k: fake[k] for k in ("systemd_run", "systemctl", "cgroup_root") if k in fake},
  }
  cli = [
    "--onnx", str(work / "det.onnx"), "--pkl", str(work / "det.pkl"), "--work-root", str(work), "--openpilot-root", str(tmp_path),
    "--load-pkl", f"driving={work / 'load.pkl'}", "--load-pkl", f"dmonitoring={work / 'dm.pkl'}", "--phase-seconds", phase_seconds,
    "--standalone-iters", "3", "--fps", fps,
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
  # positive control for the cleanup check: the watchdog unit was verified gone through systemd and the note says it was asked to stop
  assert result["units"]["watchdog"]["verified"] is True and result["units"]["watchdog"]["gone"] is True and result["cleanup_failed"] is None
  assert result["checks"]["cleanup_verified"] is True and result["watchdog"]["tripped"] is False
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
  changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k) and not k.startswith(("systemd-state/", "systemd-bin/"))}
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
    "samples_ms": [ms] * n, "samples_t": times, "late_frac": 0.0, "unit": {"unit": "u.service", "gone": True, "result": "success"},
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


def test_gate_requires_both_load_generator_roles_in_baseline_and_treatment() -> None:
  """Review case: delete dmonitoring from both phases; every remaining stream is healthy, the gate must still fail."""
  cfg = odb.BenchmarkConfig(onnx_path=Path("a"), pkl_path=Path("b"), detector_fps=2.0)
  standalone = {"detector": _stream(10.0, 5, 0.01)}
  baseline = {"driving": _stream(50.0, 600, 0.05), "dmonitoring": _stream(50.0, 600, 0.05)}
  treatment = {"driving": _stream(100.0, 600, 0.05), "dmonitoring": _stream(100.0, 600, 0.05), "detector": _stream(100.0, 60, 0.5)}
  assert odb.evaluate_gate(standalone, baseline, treatment, cfg, {}, [])["gate_pass"] is True
  no_dm = odb.evaluate_gate(standalone, {"driving": baseline["driving"]}, {k: v for k, v in treatment.items() if k != "dmonitoring"}, cfg, {}, [])
  assert no_dm["gate_pass"] is False
  assert no_dm["checks"]["baseline_dmonitoring_healthy"] is False and no_dm["checks"]["treatment_dmonitoring_healthy"] is False
  assert any("dmonitoring: stream absent" in r for r in no_dm["reasons"]), no_dm["reasons"]
  only_treatment = odb.evaluate_gate(standalone, {"driving": baseline["driving"]}, treatment, cfg, {}, [])
  assert only_treatment["gate_pass"] is False and only_treatment["checks"]["baseline_dmonitoring_healthy"] is False
  no_unit = dict(treatment, dmonitoring=dict(treatment["dmonitoring"]))
  no_unit["dmonitoring"] = odb._validate_stream({k: v for k, v in no_unit["dmonitoring"].items() if k != "unit"}, 1, None)
  assert odb.evaluate_gate(standalone, baseline, no_unit, cfg, {}, [])["gate_pass"] is False
  not_gone = dict(treatment, driving=odb._validate_stream(dict(treatment["driving"], unit={"unit": "u", "gone": False, "result": "success"}), 1, None))
  assert odb.evaluate_gate(standalone, baseline, not_gone, cfg, {}, [])["gate_pass"] is False


def test_config_without_both_load_roles_is_refused_or_marked_incomplete(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_WORKER_SLEEP": "0.05"})
  cfg.load_pkls = {"driving": cfg.load_pkls["driving"]}  # what `--load-pkl driving=PATH` alone used to produce
  with pytest.raises(RuntimeError, match="dmonitoring"):
    odb.run_parked_benchmark(cfg, log=lambda _m: None)
  cfg.allow_incomplete_roles = True
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is False and result["acceptance"].startswith("incomplete")
  assert any("never an acceptance pass" in r for r in result["reasons"]) and any("dmonitoring" in r for r in result["reasons"])


def test_config_rejects_non_finite_or_oversized_timing(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  for field, value in (("phase_seconds", float("inf")), ("phase_seconds", float("nan")), ("phase_seconds", 0.0), ("phase_seconds", 601.0),
                       ("compile_timeout_s", 1e9), ("launch_margin_s", float("inf")), ("detector_fps", float("inf")), ("load_rate_hz", -1.0)):
    with pytest.raises(RuntimeError, match=field):
      _config(tmp_path, **{field: value}).validate()
  _config(tmp_path).validate()


def test_symlinked_work_root_subdir_is_refused(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path)
  elsewhere = tmp_path / "elsewhere"
  elsewhere.mkdir()
  (cfg.work_root / "logs").symlink_to(elsewhere)
  with pytest.raises(RuntimeError, match="symlink"):
    odb.run_parked_benchmark(cfg, log=lambda _m: None)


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


@pytest.mark.parametrize("when,flip", [("work", "compile:compile")] + [
  (when, flip) for when in ("launch", "work")
  for flip in ("probe:detector", "probe:dmonitoring", "standalone:detector", "baseline:driving", "treatment:detector")
])
def test_offroad_flip_during_phase_aborts_before_next_launch(tmp_path: Path, when: str, flip: str,
                                                           record_property: Callable[[str, float], None]) -> None:
  _write_params(tmp_path / "params")
  log_path = tmp_path / "launch.log"
  piddir = tmp_path / "pids"
  piddir.mkdir()
  flip_time = tmp_path / "flip.time"
  sleep_s = 1.5
  cfg = _config(tmp_path, env={"FAKE_WORKER_LOG": str(log_path), "FAKE_WORKER_PIDDIR": str(piddir), "FAKE_WORKER_SLEEP": str(sleep_s),
                               "FAKE_WORKER_FLIP_AT": f"{when}:{flip}", "FAKE_WORKER_FLIP_TIME": str(flip_time)}, phase_seconds=sleep_s)
  phase = flip.split(":", maxsplit=1)[0]
  workers_dir = cfg.work_root / "workers"
  if phase == "compile":
    cfg.pkl_path.unlink()
    cfg.onnx_path.write_bytes(b"onnx")
    cfg.compiler_script = _fake_compiler(tmp_path, [
      f"pathlib.Path({str(piddir / 'compile.pid')!r}).write_text(str(os.getpid()))",
      f"pathlib.Path({str(flip_time)!r}).write_text(str(time.monotonic()))",
      f"pathlib.Path({str(cfg.offroad_param)!r}).write_bytes(b'0')",
      f"time.sleep({sleep_s})",
      "pathlib.Path(sys.argv[2]).write_bytes(b'z' * 2048)",
    ])
  with pytest.raises(odb.BenchmarkAborted) as info:
    odb.run_parked_benchmark(cfg, log=lambda _m: None)
  elapsed = time.monotonic() - float(flip_time.read_text())
  record_property("flip_to_teardown_s", elapsed)
  assert info.value.exit_code == odb.EXIT_ABORTED_OFFROAD
  order = ["probe", "standalone", "baseline", "treatment"]
  launches = log_path.read_text().split("\n") if log_path.exists() else []
  later = order[order.index(phase) + 1 :] if phase in order else order
  assert not any(line.startswith(p + " ") for line in launches for p in later), launches
  assert _wait_gone(_pids(piddir), 2.0) == []  # every launched child is gone
  assert info.value.result is not None and info.value.result["children_exited"] is True
  if when == "launch":
    assert not (workers_dir / f"{phase}.start").exists(), f"released {phase} after a launch-time offroad flip"
  # The fakes publish these artifacts only after a full work interval.
  completed = sorted(path.name for path in workers_dir.glob(f"{phase}-*.json"))
  if phase == "compile" and cfg.pkl_path.exists():
    completed.append(cfg.pkl_path.name)
  assert not completed, f"watchdog did not cut {flip} short: {completed} were written"
  # Budget three times the old 1 s slack for the flip through teardown alone.
  assert elapsed < 3.0, f"{flip}: abort and teardown took {elapsed:.2f}s after the flip"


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
  fake = _fake_systemd(tmp_path)
  state = fake["state"]
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_GPU_WORKER, env, phase_seconds="2", fps="1", fake=fake)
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
    assert _wait_gone(_fake_members(state), 2.0) == [], "a unit member survived the supervisor's SIGKILL"
    assert _wait_no_live_fake_units(state) == [], "the watchdog did not stop every unit after the supervisor died"
    note = json.loads((work / "logs" / "watchdog.note").read_text())
    assert note["tripped"] is True and "supervisor" in note["reason"] and note["units_live_after_kill"] == []
  finally:
    if proc.poll() is None:
      proc.kill()
    _kill_all(_pids(piddir) + _fake_members(state))


# --------------------------------------------------------------------------- descendants and blocked workloads (round 3 B1, B2)




def _helper_clang(tmp_path: Path, piddir: Path, helper: str) -> Path:
  """A `clang` on PATH that records its pid and sleeps; `setsid` makes it leave the compiler's session, as a double-forked helper would."""
  bindir = tmp_path / "bin"
  bindir.mkdir(exist_ok=True)
  clang = bindir / "clang"
  clang.write_text("\n".join([
    f"#!{sys.executable}",
    "import os, time, pathlib",
    "os.setsid()" if helper == "setsid" else "pass",
    f"pathlib.Path({str(piddir / 'clang.pid')!r}).write_text(str(os.getpid()))",
    "time.sleep(60)",
  ]), encoding="utf-8")
  clang.chmod(0o700)
  return bindir


def _compile_with_helper(tmp_path: Path, piddir: Path, overrides: dict, work: Path) -> None:
  (work / "det.pkl").unlink()
  (work / "det.onnx").write_bytes(b"onnx")
  overrides["compiler_script"] = _fake_compiler(tmp_path, [
    "import subprocess",
    f"pathlib.Path({str(piddir / 'compile.pid')!r}).write_text(str(os.getpid()))",
    "subprocess.check_output(['clang', '-x', 'c', '-'], input=b'/* inert */')",  # the pinned compiler_cpu.py call shape
    "pathlib.Path(sys.argv[2]).write_bytes(b'z' * 2048)",
  ])


@pytest.mark.parametrize("helper", ["same_group", "setsid"])
def test_supervisor_sigkill_kills_compiler_helper_descendants(tmp_path: Path, helper: str) -> None:
  """Round-3 case: the compiler runs a `clang` helper from PATH (as the pinned ClangCompiler does); it must not survive."""
  piddir = tmp_path / "pids"
  piddir.mkdir()
  bindir = _helper_clang(tmp_path, piddir, helper)
  fake = _fake_systemd(tmp_path)
  state = fake["state"]
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_WORKER, {"FAKE_WORKER_SLEEP": "0.05"}, fake=fake)
  _compile_with_helper(tmp_path, piddir, overrides, work)
  proc = _start_supervisor_cli(tmp_path, overrides, cli, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
  try:
    _wait_file(piddir / "clang.pid", 30.0, proc)
    compile_pid, clang_pid = int((piddir / "compile.pid").read_text()), int((piddir / "clang.pid").read_text())
    assert not _gone(clang_pid)
    proc.kill()  # SIGKILL: no handler, no finally, no atexit in the supervisor
    proc.wait(timeout=5.0)
    (tmp_path / "params" / "IsOffroad").write_bytes(b"0")
    assert _wait_gone([compile_pid, clang_pid], 2.0) == [], "the clang helper survived the supervisor's SIGKILL"
    assert _wait_gone(_fake_members(state), 2.0) == []
    note = json.loads((work / "logs" / "watchdog.note").read_text())
    assert note["tripped"] is True and "supervisor" in note["reason"] and note["units_live_after_kill"] == []
  finally:
    if proc.poll() is None:
      proc.kill()
    _kill_all(_pids(piddir) + _fake_members(state))


@pytest.mark.parametrize("helper", ["same_group", "setsid"])
@pytest.mark.parametrize("then", ["nothing", "offroad"])
def test_watchdog_unit_sigkill_with_live_supervisor_still_cleans_helpers(tmp_path: Path, helper: str, then: str) -> None:
  """Review round-4 B1: the watchdog process is SIGKILLed while the supervisor runs a compile with a clang helper. The
  supervisor must notice, stop the compile unit through systemd (helper included) and only then report children_exited."""
  piddir = tmp_path / "pids"
  piddir.mkdir()
  bindir = _helper_clang(tmp_path, piddir, helper)
  fake = _fake_systemd(tmp_path)
  state = fake["state"]
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_WORKER, {"FAKE_WORKER_SLEEP": "0.05"}, fake=fake)
  _compile_with_helper(tmp_path, piddir, overrides, work)
  proc = _start_supervisor_cli(tmp_path, overrides, cli, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
  try:
    _wait_file(piddir / "clang.pid", 30.0, proc)
    compile_pid, clang_pid = int((piddir / "compile.pid").read_text()), int((piddir / "clang.pid").read_text())
    watchdog_pid = json.loads((work / "logs" / "watchdog.ready").read_text())["watchdog_pid"]
    os.kill(watchdog_pid, signal.SIGKILL)
    if then == "offroad":
      (tmp_path / "params" / "IsOffroad").write_bytes(b"0")
    assert _wait_gone([compile_pid, clang_pid], 3.0) == [], f"the {helper} clang helper survived the watchdog's SIGKILL"
    out, err = proc.communicate(timeout=20.0)
    allowed = (odb.EXIT_ABORTED_WATCHDOG,) if then == "nothing" else (odb.EXIT_ABORTED_WATCHDOG, odb.EXIT_ABORTED_OFFROAD)
    assert proc.returncode in allowed, (out, err)
    result = json.loads((work / "result.json").read_text())
    assert result["children_exited"] is True and result["children_left"] == [] and result["gate_pass"] is False
    assert result["units"]["compile"]["gone"] is True and result["units"]["compile"]["leftover_pids"] == []
    assert result["units"]["watchdog"]["gone"] is True
    assert "watchdog unit" in result["aborted"] or "IsOffroad" in result["aborted"] or "not offroad" in result["aborted"], result["aborted"]
    assert _fake_members(state) == [] and _live_fake_units(state) == []
  finally:
    if proc.poll() is None:
      proc.kill()
    _kill_all(_pids(piddir) + _fake_members(state))


def test_blocked_import_before_any_guard_does_not_survive_supervisor_death(tmp_path: Path) -> None:
  """Round-3 case: the workload hangs inside `import numpy` before any in-process guard exists."""
  piddir = tmp_path / "pids"
  piddir.mkdir()
  stub = tmp_path / "numpy.py"  # tmp_path is the children's openpilot_root, hence first on their PYTHONPATH
  stub.write_text("\n".join([
    "import os, time, pathlib",
    f"pathlib.Path({str(piddir / 'import.pid')!r}).write_text(str(os.getpid()))",
    "time.sleep(60)",
  ]), encoding="utf-8")
  fake = _fake_systemd(tmp_path)
  state = fake["state"]
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_GPU_WORKER, {}, fake=fake)
  proc = _start_supervisor_cli(tmp_path, overrides, cli)
  blocked: list[int] = []
  try:
    _wait_file(piddir / "import.pid", 30.0, proc)
    blocked.append(int((piddir / "import.pid").read_text()))
    time.sleep(0.2)
    assert not _gone(blocked[0])
    proc.kill()
    proc.wait(timeout=5.0)
    (tmp_path / "params" / "IsOffroad").write_bytes(b"0")
    assert _wait_gone(blocked, 2.0) == [], "a workload blocked in an import survived the supervisor's SIGKILL"
    assert _wait_gone(_fake_members(state), 2.0) == []
  finally:
    if proc.poll() is None:
      proc.kill()
    _kill_all(blocked + _fake_members(state))


def _gil_hold_script(tmp_path: Path, marker: Path) -> Path:
  """Review probe: a native call that holds the GIL, so no Python guard thread in that process can run."""
  script = tmp_path / "gil_hold.py"
  script.write_text("\n".join([
    "import ctypes, pathlib, os",
    f"pathlib.Path({str(marker)!r}).write_text(str(os.getpid()))",
    "ctypes.PyDLL(None).sleep(60)",
  ]), encoding="utf-8")
  return script


def _guard_run_cmd(tmp_path: Path, script: Path, deadline_s: float) -> list[str]:
  return [sys.executable, "-B", str(BENCH), "--guard-run", "--offroad-param", str(tmp_path / "params" / "IsOffroad"), "--supervisor-pid",
          str(os.getpid()), "--deadline-s", str(deadline_s), "--", str(script)]


@pytest.mark.parametrize("trigger", ["offroad", "deadline", "supervisor"])
def test_gil_held_native_call_is_stopped_by_the_unit_or_the_watchdog(tmp_path: Path, trigger: str) -> None:
  """Round-3 case under the new ownership: the unit's RuntimeMaxSec (deadline) or the watchdog unit's kill (offroad flip,
  supervisor death) stops a workload whose guard thread can never run."""
  marker = tmp_path / "gil.pid"
  fake = _fake_systemd(tmp_path)
  script = _gil_hold_script(tmp_path, marker)
  (tmp_path / "params").mkdir()
  (tmp_path / "params" / "IsOffroad").write_bytes(b"1")
  dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True) if trigger == "supervisor" else None
  wd, paths = _start_watchdog(tmp_path, fake, supervisor_pid=dummy.pid if dummy else None)
  try:
    _wait_file(paths["ready"], 5.0, wd)
    t_launch = time.monotonic()
    _start_fake_unit(fake, "rivpilot-bench-t-gil.service", _guard_run_cmd(tmp_path, script, 60.0), runtime_max_s=1 if trigger == "deadline" else 60)
    _wait_file(marker, 15.0)
    gil_pid = int(marker.read_text())
    if trigger == "offroad":
      time.sleep(0.1)
      t_flip = time.monotonic()
      paths["offroad"].write_bytes(b"0")
      assert _wait_gone([gil_pid], 1.0) == [], "a GIL-holding workload survived the offroad flip"
      assert time.monotonic() - t_flip < 0.8
      expected = 3
    elif trigger == "supervisor":
      dummy.kill()
      assert _wait_gone([gil_pid], 1.0) == [], "a GIL-holding workload survived the supervisor's death"
      expected = 4
    else:
      assert _wait_gone([gil_pid], 2.5) == [], "a GIL-holding workload survived its RuntimeMaxSec"
      assert time.monotonic() - t_launch < 3.5
      paths["stop"].write_bytes(b"1")
      expected = 0
    out, _ = wd.communicate(timeout=10.0)
    assert wd.returncode == expected, out
    deadline = time.monotonic() + 2.0
    while not paths["note"].exists() and time.monotonic() < deadline:
      time.sleep(0.02)
    note = json.loads(paths["note"].read_text())
    if trigger != "deadline":
      assert note["tripped"] is True and note["units_live_after_kill"] == [] and note["cleanup_after_detection_s"] < 2.0, note
    assert _wait_no_live_fake_units(fake["state"]) == []
  finally:
    _kill_all([wd.pid])  # the watchdog and any writer child it forked
    if dummy is not None and dummy.poll() is None:
      dummy.kill()
    _kill_all(([int(marker.read_text())] if marker.exists() else []) + _fake_members(fake["state"]))


@pytest.mark.parametrize("supervisor", ["running", "frozen"])
def test_offroad_flip_during_gil_held_compile_via_cli(tmp_path: Path, supervisor: str) -> None:
  """With the supervisor frozen (SIGSTOP: alive, unable to act) only the watchdog unit can stop a compile that holds the
  GIL in a native call; the in-process guard thread never gets to run."""
  marker = tmp_path / "gil.pid"
  fake = _fake_systemd(tmp_path)
  state = fake["state"]
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_WORKER, {"FAKE_WORKER_SLEEP": "0.05"}, fake=fake)
  (work / "det.pkl").unlink()
  (work / "det.onnx").write_bytes(b"onnx")
  overrides["compiler_script"] = _gil_hold_script(tmp_path, marker)
  proc = _start_supervisor_cli(tmp_path, overrides, cli)
  try:
    _wait_file(marker, 30.0, proc)
    gil_pid = int(marker.read_text())
    if supervisor == "frozen":
      os.kill(proc.pid, signal.SIGSTOP)
      time.sleep(0.1)
    (tmp_path / "params" / "IsOffroad").write_bytes(b"0")
    assert _wait_gone([gil_pid], 1.0) == [], f"a GIL-holding compile survived the offroad flip with the supervisor {supervisor}"
    if supervisor == "frozen":
      deadline = time.monotonic() + 5.0
      while time.monotonic() < deadline and not (work / "logs" / "watchdog.note").exists():
        time.sleep(0.02)
      note = json.loads((work / "logs" / "watchdog.note").read_text())
      assert note["tripped"] is True and "IsOffroad" in note["reason"] and note["units_live_after_kill"] == [], note
      proc.kill()
      proc.communicate(timeout=15.0)
    else:
      out, err = proc.communicate(timeout=15.0)
      assert proc.returncode == odb.EXIT_ABORTED_OFFROAD, (out, err)
      result = json.loads((work / "result.json").read_text())
      assert result["children_exited"] is True and result["units"]["compile"]["gone"] is True
    assert _wait_gone(_fake_members(state), 2.0) == []
  finally:
    if proc.poll() is None:
      proc.kill()
    _kill_all(([int(marker.read_text())] if marker.exists() else []) + _fake_members(state))


# --------------------------------------------------------------------------- the watchdog unit on its own (round 4 B2)


@pytest.mark.parametrize("trigger", ["offroad", "supervisor", "deadline"])
def test_blocked_startup_write_does_not_stop_the_watchdog_from_monitoring(tmp_path: Path, trigger: str) -> None:
  """Review round-4 B2: the ready-file write blocks forever (a FIFO with no reader at the .tmp path). The watchdog must
  keep monitoring and still kill the unit on an offroad flip or supervisor death; the unit's RuntimeMaxSec is systemd's."""
  fake = _fake_systemd(tmp_path)
  marker = tmp_path / "work.pid"
  (tmp_path / "wdlogs").mkdir()
  os.mkfifo(tmp_path / "wdlogs" / "watchdog.ready.tmp")
  dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True) if trigger == "supervisor" else None
  wd, paths = _start_watchdog(tmp_path, fake, supervisor_pid=dummy.pid if dummy else None)
  try:
    time.sleep(0.3)
    assert wd.poll() is None and not paths["ready"].exists(), "the ready file should be stuck behind the FIFO"
    work_cmd = [sys.executable, "-c", f"import os, time, pathlib; pathlib.Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(60)"]
    _start_fake_unit(fake, "rivpilot-bench-t-work.service", work_cmd, runtime_max_s=1 if trigger == "deadline" else 60)
    _wait_file(marker, 10.0)
    work_pid = int(marker.read_text())
    if trigger == "offroad":
      paths["offroad"].write_bytes(b"0")
      expected = 3
    elif trigger == "supervisor":
      dummy.kill()
      expected = 4
    else:
      expected = None
    assert _wait_gone([work_pid], 2.5) == [], f"the workload survived ({trigger}) while the watchdog's startup write was blocked"
    if expected is not None:
      out, _ = wd.communicate(timeout=10.0)
      assert wd.returncode == expected, out
    assert _wait_no_live_fake_units(fake["state"]) == []
  finally:
    _kill_all([wd.pid])  # the watchdog and any writer child it forked
    if dummy is not None and dummy.poll() is None:
      dummy.kill()
    _kill_all(([int(marker.read_text())] if marker.exists() else []) + _fake_members(fake["state"]))


def test_blocked_note_write_does_not_delay_the_kill(tmp_path: Path) -> None:
  fake = _fake_systemd(tmp_path)
  marker = tmp_path / "work.pid"
  (tmp_path / "wdlogs").mkdir()
  os.mkfifo(tmp_path / "wdlogs" / "watchdog.note.tmp")
  wd, paths = _start_watchdog(tmp_path, fake)
  try:
    _wait_file(paths["ready"], 5.0, wd)
    work_cmd = [sys.executable, "-c", f"import os, time, pathlib; pathlib.Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(60)"]
    _start_fake_unit(fake, "rivpilot-bench-t-work.service", work_cmd)
    _wait_file(marker, 10.0)
    work_pid = int(marker.read_text())
    paths["offroad"].write_bytes(b"0")
    assert _wait_gone([work_pid], 1.0) == []
    out, _ = wd.communicate(timeout=5.0)
    assert wd.returncode == 3 and not paths["note"].exists(), out
  finally:
    _kill_all([wd.pid])
    _kill_all(([int(marker.read_text())] if marker.exists() else []) + _fake_members(fake["state"]))


def test_supervisor_refuses_to_start_workloads_when_the_watchdog_never_confirms(tmp_path: Path) -> None:
  """The fail-closed handshake: no ready file within watchdog_ready_timeout_s means no workload unit is ever started."""
  piddir = tmp_path / "pids"
  piddir.mkdir()
  fake = _fake_systemd(tmp_path)
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_WORKER, {"FAKE_WORKER_PIDDIR": str(piddir), "FAKE_WORKER_SLEEP": "0.05"}, fake=fake)
  overrides["watchdog_ready_timeout_s"] = 1.5
  (work / "logs").mkdir()
  os.mkfifo(work / "logs" / "watchdog.ready.tmp")
  proc = _start_supervisor_cli(tmp_path, overrides, cli)
  out, err = proc.communicate(timeout=30.0)
  assert proc.returncode == odb.EXIT_REFUSED and "did not confirm monitoring" in err, (out, err)
  assert _pids(piddir) == [] and not any("probe" in u or "compile" in u for u in _fake_units(fake["state"])), _fake_units(fake["state"])
  assert _live_fake_units(fake["state"]) == [] and _fake_members(fake["state"]) == []


def test_watchdog_unit_stops_cleanly_on_request_and_records_a_note(tmp_path: Path) -> None:
  fake = _fake_systemd(tmp_path)
  wd, paths = _start_watchdog(tmp_path, fake)
  _wait_file(paths["ready"], 5.0, wd)
  paths["stop"].write_bytes(b"1")
  out, _ = wd.communicate(timeout=5.0)
  assert wd.returncode == 0, out
  deadline = time.monotonic() + 2.0
  while not paths["note"].exists() and time.monotonic() < deadline:
    time.sleep(0.02)
  note = json.loads(paths["note"].read_text())
  assert note["tripped"] is False and "stop requested" in note["reason"]


def test_watchdog_refuses_bad_arguments_and_a_dead_supervisor(tmp_path: Path) -> None:
  fake = _fake_systemd(tmp_path)
  dead = subprocess.Popen([sys.executable, "-c", "pass"])
  dead.wait()
  wd, _ = _start_watchdog(tmp_path, fake, supervisor_pid=os.getpid(), poll_s=0.5)
  assert wd.wait(timeout=5.0) == 9  # poll interval above the documented maximum
  args = [sys.executable, "-B", "-I", str(WATCHDOG), "--supervisor-pid", str(dead.pid), "--supervisor-start", "1", "--offroad-param",
          str(tmp_path / "params" / "IsOffroad"), "--unit-glob", "x-*", "--systemctl", fake["systemctl"], "--ready", str(tmp_path / "r"),
          "--note", str(tmp_path / "n"), "--stop-file", str(tmp_path / "s")]
  assert subprocess.run(args, timeout=5.0, check=False).returncode == 4


# --------------------------------------------------------------------------- unit construction, verification and preflight (fake systemd)


def test_units_are_started_with_the_documented_systemd_properties(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_WORKER_SLEEP": "0.05"})
  fake = _fake_systemd(tmp_path, record_argv=True)  # after _config: same state dir, recording wrappers
  for k in ("systemd_run", "systemctl", "cgroup_root"):
    setattr(cfg, k, fake[k])
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is True, result["reasons"]
  argv = (fake["state"] / "last-systemd-run.argv").read_text().splitlines()[1:]  # the last unit started: treatment-detector
  assert argv[:3] == ["--user", "--wait", "--quiet"]
  unit = next(a for a in argv if a.startswith("--unit="))[len("--unit="):]
  assert unit == f"{result['unit_glob'][:-1]}treatment-detector.service" and unit.startswith("rivpilot-bench-")
  assert f"--working-directory={cfg.work_root / 'tmp'}" in argv
  props = [argv[i + 1] for i, a in enumerate(argv) if a == "-p"]
  assert "KillMode=control-group" in props and "SendSIGKILL=yes" in props and f"TimeoutStopSec={odb.UNIT_STOP_TIMEOUT_S}s" in props
  runtime = next(p for p in props if p.startswith("RuntimeMaxSec="))
  assert runtime.endswith("s") and int(runtime[len("RuntimeMaxSec="):-1]) >= cfg.launch_margin_s + cfg.run_margin_s
  assert f"StandardOutput=append:{cfg.work_root / 'logs' / 'treatment-detector.log'}" in props and any(p.startswith("StandardError=append:") for p in props)
  sep = argv.index("--")
  assert argv[sep + 1 : sep + 3] == ["/usr/bin/env", "-i"]
  env_pairs = dict(a.split("=", 1) for a in argv[sep + 3 :] if "=" in a and not a.startswith("-"))
  assert env_pairs["PROFILE"] == "0" and env_pairs["VIZ"] == "0" and env_pairs["HOME"] == str(cfg.work_root / "home")
  assert "--supervisor-pid" in argv and argv[argv.index("--supervisor-pid") + 1] == str(os.getpid())
  summaries = result["units"]
  assert set(summaries) >= {"probe-detector", "standalone-detector", "baseline-driving", "treatment-detector", "watchdog"}
  assert all(u["gone"] and u["verified"] and u["leftover_pids"] == [] for u in summaries.values()), summaries
  assert all(u["result"] == "success" for n, u in summaries.items() if n != "watchdog"), summaries
  assert (cfg.work_root / "logs" / "units.json").exists() and _live_fake_units(fake["state"]) == []


def test_unit_runner_propagates_exit_status_and_verifies_the_cgroup(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path)
  sup = odb.SystemdUnits(cfg, lambda _m: None)
  sup.preflight()
  rec = sup.start("x", [sys.executable, "-c", "import sys; sys.exit(5)"], {"PATH": os.environ["PATH"]}, cfg.work_root / "tmp", cfg.work_root / "x.log", 30.0)
  rec.proc.wait(timeout=10.0)
  summary = sup.finish(rec)
  assert rec.proc.returncode == 5 and summary["result"] == "exit-code" and summary["exec_main_status"] == "5"
  assert summary["gone"] is True and summary["leftover_pids"] == [] and sup.terminate_all() == []
  marker = tmp_path / "helper.pid"
  helper_code = f"import os, time, pathlib; os.setsid(); pathlib.Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(60)"
  leader = [sys.executable, "-c", "\n".join(["import subprocess, sys, time", f"subprocess.Popen([sys.executable, '-c', {helper_code!r}])", "time.sleep(0.3)"])]
  rec = sup.start("leader", leader, {"PATH": os.environ["PATH"]}, cfg.work_root / "tmp", cfg.work_root / "l.log", 30.0)
  _wait_file(marker, 10.0)
  helper = int(marker.read_text())
  rec.proc.wait(timeout=10.0)  # the leader exits normally; KillMode=control-group takes the setsid helper with it
  assert _wait_gone([helper], 3.0) == []
  assert sup.finish(rec)["gone"] is True


def test_leftover_processes_in_a_unit_cgroup_fail_the_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  """State verification: whatever systemd-run returned, a non-empty cgroup.procs is a child that is still alive."""
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_WORKER_SLEEP": "0.05"})
  monkeypatch.setattr(odb.SystemdUnits, "cgroup_pids", lambda self, cg: [4242] if "treatment-driving" in cg else None)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is False and result["children_exited"] is False and "treatment-driving" in result["children_left"]
  assert result["units"]["treatment-driving"]["leftover_pids"] == [4242] and result["units"]["treatment-driving"]["gone"] is False
  assert any("children still alive" in r for r in result["reasons"]) and any("not verified gone" in r for r in result["reasons"])


@pytest.mark.parametrize("fault", ["show_error", "still_live"])
def test_unverified_or_live_watchdog_at_the_end_fails_the_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
  """Review round-5 case: once the stop file exists, systemd's answer about the watchdog unit is an error (or says it is still
  active after kill and stop). The run must not pass: children_exited false, a cleanup reason, and a non-zero CLI exit."""
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path, env={"FAKE_WORKER_SLEEP": "0.05"})
  original = odb.SystemdUnits.show

  def show(self, unit):
    st = original(self, unit)
    if unit == self.watchdog_unit and self.watchdog_paths()["stop"].exists():
      if fault == "show_error":
        return {"error": "Failed to connect to bus: transport endpoint is not connected"}
      return dict(st, ActiveState="active", SubState="running")
    return st

  monkeypatch.setattr(odb.SystemdUnits, "show", show)
  result = odb.run_parked_benchmark(cfg, log=lambda _m: None)
  assert result["gate_pass"] is False and result["children_exited"] is False and "watchdog" in result["children_left"]
  assert result["checks"]["cleanup_verified"] is False and any("cleanup not verified" in r for r in result["reasons"]), result["reasons"]
  wdr = result["units"]["watchdog"]
  if fault == "show_error":
    assert wdr["verified"] is False and wdr["gone"] is False and "could not be verified" in result["cleanup_failed"]
  else:
    assert wdr["verified"] is True and wdr["gone"] is False and "still 'active'" in result["cleanup_failed"]
  assert all(u["gone"] for n, u in result["units"].items() if n != "watchdog"), result["units"]  # the workload units themselves were fine
  # the CLI maps that result to a non-zero exit
  monkeypatch.setattr(odb, "BenchmarkConfig", functools.partial(odb.BenchmarkConfig, **{k: getattr(cfg, k) for k in cfg.__dict__ if k not in (
    "onnx_path", "pkl_path", "work_root", "openpilot_root", "load_pkls", "detector_fps", "standalone_iters", "phase_seconds", "allow_incomplete_roles")}))
  rc = odb.main(["--onnx", str(cfg.onnx_path), "--pkl", str(cfg.pkl_path), "--work-root", str(cfg.work_root), "--openpilot-root", str(cfg.openpilot_root),
                 *[a for role, pkl in cfg.load_pkls.items() for a in ("--load-pkl", f"{role}={pkl}")], "--phase-seconds", "1", "--standalone-iters", "5"])
  assert rc == odb.EXIT_GATE_FAIL
  assert json.loads((cfg.work_root / "result.json").read_text())["gate_pass"] is False


def test_cgroup_pids_includes_nested_sub_cgroups(tmp_path: Path) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path)
  sup = odb.SystemdUnits(cfg, lambda _m: None)
  cg = cfg.cgroup_root / "x.service"
  (cg / "nested" / "deeper").mkdir(parents=True)
  (cg / "cgroup.procs").write_text("")
  (cg / "nested" / "cgroup.procs").write_text("4242\n")
  (cg / "nested" / "deeper" / "cgroup.procs").write_text("4243\n4244\n")
  assert sup.cgroup_pids("/x.service") == [4242, 4243, 4244]
  assert sup.cgroup_pids("/absent.service") is None
  (cg / "nested" / "cgroup.procs").write_text("not-a-pid")
  assert sup.cgroup_pids("/x.service") == [-1]


def test_preflight_refuses_without_a_usable_user_systemd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  _write_params(tmp_path / "params")
  cfg = _config(tmp_path)
  bad = tmp_path / "bad-systemctl"
  bad.write_text("#!/bin/sh\necho offline\nexit 1\n")
  bad.chmod(0o700)
  with pytest.raises(RuntimeError, match="is-system-running"):
    odb.run_parked_benchmark(odb.BenchmarkConfig(**{**cfg.__dict__, "systemctl": str(bad)}), log=lambda _m: None)
  monkeypatch.setenv("FAKE_SYSTEMD_RUN_FAIL", "1")
  with pytest.raises(RuntimeError, match="probe failed"):
    odb.run_parked_benchmark(cfg, log=lambda _m: None)
  monkeypatch.delenv("FAKE_SYSTEMD_RUN_FAIL")
  with pytest.raises(RuntimeError, match="cgroup2"):
    odb.run_parked_benchmark(odb.BenchmarkConfig(**{**cfg.__dict__, "cgroup_root": tmp_path / "nocg"}), log=lambda _m: None)
  with pytest.raises(RuntimeError, match="watchdog script"):
    odb.BenchmarkConfig(**{**cfg.__dict__, "watchdog_script": tmp_path / "missing.py"}).validate()
  monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
  monkeypatch.setattr(odb.os, "getuid", lambda: 999999)
  with pytest.raises(RuntimeError, match="XDG_RUNTIME_DIR"):
    odb.run_parked_benchmark(cfg, log=lambda _m: None)


def test_child_guard_kill_does_not_wait_for_a_blocked_diagnostic_write(tmp_path: Path) -> None:
  code = "\n".join([
    "import subprocess, sys, threading, time",
    f"sys.path.insert(0, {str(REPO_ROOT)!r})",
    "import importlib.util",
    f"spec = importlib.util.spec_from_file_location('odb', {str(BENCH)!r}); odb = importlib.util.module_from_spec(spec); spec.loader.exec_module(odb)",
    "dead = subprocess.Popen([sys.executable, '-c', 'pass']); dead.wait()",
    "def stuck(reason): threading.Event().wait()",  # a write that never completes
    f"guard = odb.ChildGuard(dead.pid, __import__('pathlib').Path({str(tmp_path / 'nope')!r}), 60.0, stuck)",
    "guard.install()",  # trips at once: the supervisor pid is gone
    "time.sleep(60)",
  ])
  t0 = time.monotonic()
  proc = subprocess.run([sys.executable, "-B", "-c", code], env={"PATH": os.environ["PATH"]}, start_new_session=True, timeout=10.0, check=False)
  assert proc.returncode == -signal.SIGKILL and time.monotonic() - t0 < 3.0


# --------------------------------------------------------------------------- child guard on its own (backstop)


def _spawn_real_worker(tmp_path: Path, env: dict[str, str], *, supervisor_pid: int, deadline_s: float) -> tuple[subprocess.Popen, Path]:
  _write_params(tmp_path / "params")
  work = tmp_path / "work"
  for d in ("workers", "tmp", "home"):
    (work / d).mkdir(parents=True, exist_ok=True)
  cfg = odb.BenchmarkConfig(onnx_path=work / "x.onnx", pkl_path=work / "x.pkl", work_root=work, openpilot_root=tmp_path,
                            offroad_param=tmp_path / "params" / "IsOffroad", params_dir=tmp_path / "params", child_env_extra=env)
  result = work / "workers" / "probe-detector.json"
  cmd = [
    sys.executable, "-B", str(FAKE_GPU_WORKER), "--worker", "--role", "detector", "--phase", "probe", "--pkl", str(work / "x.pkl"),
    "--result", str(result), "--offroad-param", str(cfg.offroad_param), "--supervisor-pid", str(supervisor_pid), "--deadline-s", str(deadline_s),
    "--rate", "0", "--duration", "0", "--iters", "3", "--warmup", "1",
  ]
  proc = subprocess.Popen(cmd, env=odb._child_env(cfg), cwd=str(work / "tmp"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          start_new_session=True)
  return proc, result


def test_child_guard_kills_a_blocked_worker_when_offroad_flips_without_any_supervisor(tmp_path: Path) -> None:
  piddir = tmp_path / "pids"
  piddir.mkdir()
  proc, result = _spawn_real_worker(tmp_path, {"FAKE_GPU_PIDDIR": str(piddir), "FAKE_GPU_STEP_BLOCK": "probe:detector"},
                                    supervisor_pid=os.getpid(), deadline_s=60.0)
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
                                    supervisor_pid=os.getpid(), deadline_s=0.8)
  try:
    proc.wait(timeout=5.0)
  finally:
    if proc.poll() is None:
      os.killpg(proc.pid, signal.SIGKILL)
  assert proc.returncode == -signal.SIGKILL and time.monotonic() - t0 < 4.0
  assert "deadline" in json.loads(result.read_text())["error"]


def test_child_guard_refuses_a_supervisor_pid_that_is_gone(tmp_path: Path) -> None:
  dead = subprocess.Popen([sys.executable, "-c", "pass"])
  dead.wait()
  proc, result = _spawn_real_worker(tmp_path, {}, supervisor_pid=dead.pid, deadline_s=60.0)
  proc.wait(timeout=10.0)
  assert proc.returncode == -signal.SIGKILL
  assert "supervisor disappeared" in json.loads(result.read_text())["error"]


def test_child_dies_with_its_parent_thread_even_while_blocked(tmp_path: Path) -> None:
  """PR_SET_PDEATHSIG backstop: an intermediate parent spawns the worker and then exits without any cleanup."""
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
    "cmd = json.loads(sys.argv[1]) + ['--supervisor-pid', str(os.getpid())]",
    "p = subprocess.Popen(cmd, env=json.loads(sys.argv[2]), cwd=sys.argv[3], start_new_session=True)",
    f"while not os.path.exists({str(piddir / 'probe-detector.pid')!r}): time.sleep(0.02)",
    "time.sleep(0.3)",
    "os._exit(0)",  # no cleanup of any kind
  ])
  parent = subprocess.Popen([sys.executable, "-c", parent_code, json.dumps(worker_cmd), json.dumps(odb._child_env(cfg)), str(work / "tmp")],
                            env={"PATH": os.environ["PATH"]})
  parent.wait(timeout=20.0)
  pids = _pids(piddir)
  assert pids
  try:
    assert _wait_gone(pids, 2.0) == [], "worker outlived its parent thread"
  finally:
    _kill_all(pids)


# --------------------------------------------------------------------------- the host's real user systemd (skipped when unavailable)


def _real_systemd_available() -> str | None:
  env = odb._systemd_env()
  if "XDG_RUNTIME_DIR" not in env:
    return "XDG_RUNTIME_DIR is unset and /run/user/<uid> does not exist"
  try:
    state = subprocess.run(["systemctl", "--user", "is-system-running"], env=env, capture_output=True, text=True, timeout=10.0, check=False)
  except (OSError, subprocess.TimeoutExpired) as exc:
    return f"systemctl --user unusable: {exc}"
  if state.stdout.strip() not in odb.SYSTEMD_OK_STATES:
    return f"user manager state {state.stdout.strip()!r}"
  if not Path(odb.ENV_BINARY).exists() or not (odb.DEFAULT_CGROUP_ROOT / "cgroup.controllers").exists():
    return "no /usr/bin/env or no cgroup2 root"
  probe = subprocess.run(["systemd-run", "--user", "--wait", "--collect", "--quiet", f"--unit=rivpilot-test-probe-{os.getpid()}.service", "/bin/true"],
                         env=env, capture_output=True, text=True, timeout=30.0, check=False)
  return None if probe.returncode == 0 else f"systemd-run --user probe failed: {probe.stderr.strip()}"


real_systemd = pytest.mark.skipif(_real_systemd_available() is not None, reason=f"real user systemd: {_real_systemd_available()}")


def _real_units(glob: str) -> list[str]:
  out = subprocess.run(["systemctl", "--user", "list-units", "--plain", "--no-legend", "--all", glob], env=odb._systemd_env(), capture_output=True,
                       text=True, timeout=10.0, check=False).stdout
  return [line.split()[0] for line in out.splitlines() if line.strip()]


def _real_cleanup(pid: int) -> None:
  env = odb._systemd_env()
  for glob in (f"rivpilot-bench-*-{pid}-*", f"rivpilot-watchdog-*-{pid}.service"):
    subprocess.run(["systemctl", "--user", "stop", glob], env=env, capture_output=True, timeout=30.0, check=False)
    subprocess.run(["systemctl", "--user", "reset-failed", glob], env=env, capture_output=True, timeout=30.0, check=False)


@real_systemd
def test_real_systemd_end_to_end_run_leaves_no_unit_behind(tmp_path: Path) -> None:
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_WORKER, {"FAKE_WORKER_SLEEP": "0.05"}, phase_seconds="1", fake={})
  proc = _start_supervisor_cli(tmp_path, overrides, cli)
  try:
    out, err = proc.communicate(timeout=120.0)
    assert proc.returncode == 0, (out, err)
    result = json.loads((work / "result.json").read_text())
    assert result["gate_pass"] is True, result["reasons"]
    assert result["children_exited"] is True and all(u["gone"] and u["verified"] for u in result["units"].values()), result["units"]
    assert result["units"]["treatment-driving"]["control_group"].endswith(f"{result['unit_glob'][:-1]}treatment-driving.service")
    assert result["watchdog"]["tripped"] is False
    assert _real_units(f"rivpilot-bench-*-{proc.pid}-*") == [] and _real_units(f"rivpilot-watchdog-*-{proc.pid}.service") == []
  finally:
    if proc.poll() is None:
      proc.kill()
    _real_cleanup(proc.pid)


@real_systemd
@pytest.mark.parametrize("fault", ["supervisor_sigkill", "watchdog_sigkill_then_offroad"])
def test_real_systemd_kills_a_setsid_helper_whatever_dies(tmp_path: Path, fault: str) -> None:
  """Both round-4 blockers against the host's real systemd: a compile with a setsid clang helper, then either the supervisor
  is SIGKILLed (the watchdog unit must stop the compile unit) or the watchdog process is SIGKILLed and IsOffroad flips (the
  supervisor must stop it through systemd and verify the cgroup)."""
  piddir = tmp_path / "pids"
  piddir.mkdir()
  bindir = _helper_clang(tmp_path, piddir, "setsid")
  overrides, cli, work = _cli_fixture(tmp_path, FAKE_WORKER, {"FAKE_WORKER_SLEEP": "0.05"}, fake={})
  _compile_with_helper(tmp_path, piddir, overrides, work)
  proc = _start_supervisor_cli(tmp_path, overrides, cli, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
  try:
    _wait_file(piddir / "clang.pid", 60.0, proc)
    compile_pid, clang_pid = int((piddir / "compile.pid").read_text()), int((piddir / "clang.pid").read_text())
    assert not _gone(clang_pid)
    if fault == "supervisor_sigkill":
      proc.kill()
      proc.wait(timeout=5.0)
      (tmp_path / "params" / "IsOffroad").write_bytes(b"0")
      assert _wait_gone([compile_pid, clang_pid], 3.0) == [], "the setsid helper survived the supervisor's SIGKILL under real systemd"
      deadline = time.monotonic() + 5.0
      while time.monotonic() < deadline and not (work / "logs" / "watchdog.note").exists():
        time.sleep(0.05)
      note = json.loads((work / "logs" / "watchdog.note").read_text())
      assert note["tripped"] is True and "supervisor" in note["reason"] and note["units_live_after_kill"] == [], note
    else:
      watchdog_pid = json.loads((work / "logs" / "watchdog.ready").read_text())["watchdog_pid"]
      os.kill(watchdog_pid, signal.SIGKILL)
      (tmp_path / "params" / "IsOffroad").write_bytes(b"0")
      assert _wait_gone([compile_pid, clang_pid], 3.0) == [], "the setsid helper survived under real systemd after the watchdog was killed"
      out, err = proc.communicate(timeout=60.0)
      assert proc.returncode in (odb.EXIT_ABORTED_OFFROAD, odb.EXIT_ABORTED_WATCHDOG), (out, err)
      result = json.loads((work / "result.json").read_text())
      assert result["children_exited"] is True and result["units"]["compile"]["gone"] is True and result["units"]["compile"]["leftover_pids"] == []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and _real_units(f"rivpilot-bench-*-{proc.pid}-*"):
      time.sleep(0.05)
    live = _real_units(f"rivpilot-bench-*-{proc.pid}-*")
    assert live == [] or fault == "supervisor_sigkill", live  # after a supervisor SIGKILL a failed unit may stay loaded until reset-failed
  finally:
    if proc.poll() is None:
      proc.kill()
    _kill_all(_pids(piddir))
    _real_cleanup(proc.pid)
