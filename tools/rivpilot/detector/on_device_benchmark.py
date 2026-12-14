#!/usr/bin/env python3
"""Parked on-device GPU contention benchmark (tinygrad QCOM) for the C4 candidate detector.

IMPORTANT: DO NOT RUN WITHOUT owner's explicit approval. The owner must confirm, at the moment the
script is started, that the truck is stationary and in Park with openpilot not engaged, and
must stay with the device for the whole run. `IsOffroad=1` is required but is NOT that
confirmation: it only means openpilot is not started (manager has not launched the onroad
processes); it says nothing about the gear selector or whether the truck is moving.

Process ownership: systemd owns every workload tree. Each child (the compiler and every worker)
runs as a transient systemd user unit `rivpilot-bench-<run>-<name>.service` started with
`systemd-run --user --wait --unit=... -p KillMode=control-group -p RuntimeMaxSec=<deadline>
-p SendSIGKILL=yes -p TimeoutStopSec=2 -p StandardOutput=append:<log> -- /usr/bin/env -i K=V ... CMD`.
Everything the child starts, however it forks or calls setsid (the compiler's clang helpers
included), is in the unit's cgroup, and systemd kills the whole cgroup when the unit is stopped
or its RuntimeMaxSec passes, whatever happened to this supervisor or to the watchdog. The
supervisor never claims a child is gone on the strength of a process exit: it asks systemd
(`systemctl --user show -p ActiveState,SubState,...`) and reads the unit's `cgroup.procs`, and
anything still there is reported in `children_left` and fails the gate. If `systemd-run --user`
is unavailable (`systemctl --user is-system-running` not `running`/`degraded`, no
XDG_RUNTIME_DIR and no /run/user/<uid>, no cgroup2 root, or a probe unit that fails to start),
the benchmark refuses to run (exit 2). There is no fallback to plain child processes.

Fail-closed checks, watchdog unit (independent of the supervisor AND of every workload):
before the first workload unit exists the supervisor starts `parked_watchdog.py` (standard
library only, `python -B -I`, never imports numpy, tinygrad or openpilot) as its own transient
unit `rivpilot-watchdog-<run>.service` and waits for its ready handshake; no handshake within
10 s means nothing else is started (exit 2). Every 50 ms the watchdog requires the supervisor
to be alive (pid plus kernel start time, so a reused pid does not count) and IsOffroad to read
exactly the byte `1` (missing, unreadable, empty, partial or any other value counts as onroad).
On any trip it runs `systemctl --user kill --signal=SIGKILL 'rivpilot-bench-<run>-*'` and
`systemctl --user stop` on the same glob, repeating until `list-units` shows none of them live,
and only then records what it did. The watchdog never blocks on diagnostic I/O: its ready file
and its note are written by short-lived forked children it never waits for, so a stuck write
can delay a diagnostic, never the monitoring loop or the kill. Detection lags the real event by
up to one poll period plus scheduling delay; `cleanup_after_detection_s` in the note is the time
from noticing the trip to systemd reporting no live workload unit (measured, not a bound).

Fail-closed checks, supervisor side: `/data/params/d/IsOffroad` must exist and contain exactly
the byte `1` before anything starts; a watchdog thread re-reads it every 100 ms for the whole
run, also checks that the watchdog unit is still running, and a synchronous re-check happens
immediately before every launch and after every wait. Any failure stops every workload unit
through systemd and aborts: exit 3 when IsOffroad changed, exit 6 when the watchdog unit ended.
SIGTERM, SIGHUP and SIGINT do the same (exit 4).

Fail-closed checks, in-process backstop: each workload also arms `PR_SET_PDEATHSIG` (its
parent is the systemd user manager), verifies the supervisor pid is alive, and runs a guard
thread that every 100 ms re-reads IsOffroad, re-checks the supervisor and enforces the same
deadline, all before any optional import. It is a backstop only: it cannot run while the
workload holds the GIL in native code or is still inside an import, which is why enforcement is
systemd's (RuntimeMaxSec on every unit, the watchdog unit's kill). Its diagnostic write is
bounded (200 ms) and it SIGKILLs its own process group afterwards whatever happened to the write.

Design (differs from the first version on purpose): the production driving model is NOT
launched and no openpilot param is ever written. Both `modeld` variants write ChestnutLoading,
ChestnutActive, ChestnutRetry and OnroadCycleRequested even with `--demo`, and the sunnypilot
runner helper writes ModelRunnerTypeCache, so launching them from a benchmark would mutate
device state outside the benchmark's scope. Instead the supervisor (this process, which never
imports tinygrad or openpilot) runs three kinds of bounded child processes, each as its own
transient systemd user unit with an explicitly built environment (see CHILD ENVIRONMENT below):

1. compile: `tinygrad_repo/examples/openpilot/compile_onnx.py --out-of-band` with openpilot's
   QCOM flags, executed as its own unit inside a guard process (`--guard-run`) with cwd and
   TMPDIR under the work root (the compiler's `dump_pickle` creates a temporary file in its cwd;
   the compiler's clang helper processes are in the unit's cgroup and die with it).
2. load generators: the stock driving model pickle (`driving_tinygrad.pkl`) and the driver
   monitoring pickle (`dmonitoring_model_tinygrad.pkl`), loaded with the same `load_oob` the
   production processes use, run at 20 Hz on zero inputs in their own processes.
3. detector: the compiled candidate pickle, run at `--fps` (treatment) or unpaced (standalone).

Measurement protocol (every phase): all workers of the phase load their model and warm up,
then write a ready file; only when every worker is ready does the supervisor release a start
file with a common CLOCK_MONOTONIC start and end time; workers sleep until the start and run
until the end, recording the monotonic time of every step. A worker that is not ready within
the launch margin fails the phase (the start is never released and the others are killed).
Coverage rule for the treatment phase: with D = [first detector step start, last detector step
end], every load generator must have started no later than D.start + 0.25 s, must have ended no
earlier than D.end - 0.25 s, must have no gap longer than 1 s between consecutive steps inside
D, and must overlap at least 95 % of D. Anything else fails the gate, so a pass can only come
from the detector running while both load generators were sustaining their rate.

Phases: readiness probe of every pickle; standalone detector timing; baseline (load generators
only); treatment (load generators + detector). Gate: driving-model p99 <= 35 ms with the
detector, p99 increase <= 3 ms for every load generator, deadline-miss fraction no worse than
+0.1 %, the detector achieved >= 80 % of its target rate, the coverage rule above, every stream
complete, healthy and sufficiently sampled, every child exited, no unexpected file under the
scratch directories, and the audited params unchanged. Both load-generator roles, `driving` and
`dmonitoring`, must be configured and present, healthy and covering in the baseline AND the
treatment; a missing role is a gate failure, never a pass. `--allow-incomplete-roles` runs with
fewer roles for diagnosis only and its result is marked `acceptance: incomplete`, never a pass.
A missing, failed, interrupted, empty, non-finite, never-ready or non-overlapping stream fails
the gate, and so does a stream whose unit systemd does not report as finished with result
`success` and an empty cgroup.

WHAT THIS BENCHMARK DOES NOT MEASURE: it measures synthetic-workload GPU-kernel contention
between the two stock pickles and the candidate, with the truck parked. It does not run camerad,
the ISP, VisionIPC warps, the real `modeld`/`dmonitoringmodeld` processes, their real-time
scheduling or the rest of the onroad process set, and it uses the stock driving pickle, not the
GWM V9 model the truck drives with (assumed to cost about the same; unverified). It says nothing
about thermal behaviour over a drive, about the detector's accuracy, or about what happens when
openpilot starts while a detector is running: the containment here (systemd units, the watchdog
unit, IsOffroad polling, the in-process backstop) protects the benchmark run itself and is not
the design of the onroad integration. Containment is only as good as the device's systemd user
manager and cgroup tree; the tests exercise it against a stand-in and against the host's own
user systemd, not against the device's systemd 255 on kernel 4.9. Detection lags an onroad
transition by up to one 50 ms poll plus scheduling delay, and the recorded cleanup time is a
measurement under host conditions, not a guarantee under device scheduling pressure. A pass is
necessary, not sufficient, for an onroad trial; it is not a bound on GWM V9.

CHILD ENVIRONMENT: every child's environment is built from scratch (allowlist of a few
inherited variables, see INHERITED_CHILD_ENV) and profiling/visualisation/debug features of
tinygrad are force-disabled (FORCED_CHILD_ENV always wins, even over test extras). With
PROFILE=1 the pinned QCOM backend writes the GPU's global idle timer in
/sys/class/kgsl/kgsl-3d0/idle_timer and only restores a hard-coded value from an atexit hook
that a SIGKILL skips, so an inherited PROFILE or VIZ could have left global GPU state changed.

Device files this script and its children can create or modify (complete, audited list; all
under `--work-root`, default /data/tmp/c4): see WRITE_PATHS below. Nothing under /data/params
is written; AUDITED_PARAMS are read before and after and any change fails the gate. The
compiler and the workers run with cwd, TMPDIR and HOME under the work root; those directories
are removed at the end of the run and any file found in them first is reported and fails the gate.
Outside the work root the run leaves the normal traces of transient systemd user units: unit and cgroup
records in the user manager while units run (a unit that failed or was killed stays listed as
`failed` until `reset-failed`, which the script runs; after a hard kill, recovery below runs it),
and journal entries for every unit start, stop, runtime limit and failure, including the unit's
command line with its allowlisted paths. `stop` and `reset-failed` remove runtime records, not
journal history; the script does not touch the journal.

Exact commands (NOT run as part of C4; `<comma>` is the device's SSH host):

  # host, from the workspace: copy only the model, this script and the watchdog (same directory)
  ssh <comma> 'mkdir -p /data/tmp/c4'
  scp archive/detector/weights/nanodet-plus-m_416_clean.onnx \\
      checkout/tools/rivpilot/detector/on_device_benchmark.py \\
      checkout/tools/rivpilot/detector/parked_watchdog.py <comma>:/data/tmp/c4/

  # device: owner confirms the truck is stationary, in Park, openpilot not engaged
  cat /data/params/d/IsOffroad; echo        # must print exactly 1; the script refuses otherwise
  systemctl --user is-system-running        # must print running (or degraded); the script refuses otherwise
  cd /data/tmp/c4 && env -i PATH="$PATH" HOME="$HOME" XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" \\
      PYTHONDONTWRITEBYTECODE=1 /usr/local/venv/bin/python -B \\
      /data/tmp/c4/on_device_benchmark.py --onnx /data/tmp/c4/nanodet-plus-m_416_clean.onnx \\
      --pkl /data/tmp/c4/nanodet_416_qcom.pkl --work-root /data/tmp/c4 --fps 2 --phase-seconds 30

  # host: fetch the result, then clean up the device
  scp <comma>:/data/tmp/c4/result.json archive/detector/on_device_result.json
  ssh <comma> 'systemctl --user list-units --all "rivpilot-*"; rm -rf /data/tmp/c4'

Recovery after a hard kill (SIGKILL of the supervisor, power loss, SSH drop):

  systemctl --user list-units --all 'rivpilot-bench-*' 'rivpilot-watchdog-*'
                                     # expected: nothing active. When the supervisor dies the watchdog unit
                                     # stops every rivpilot-bench-* unit; when the watchdog dies the supervisor
                                     # does; every unit also has its own RuntimeMaxSec. A unit may be listed as
                                     # `failed` (loaded, no process) until reset-failed below.
  systemctl --user stop 'rivpilot-bench-*' 'rivpilot-watchdog-*'          # kills every remaining cgroup, if any
  systemctl --user reset-failed 'rivpilot-bench-*' 'rivpilot-watchdog-*'  # unload the records
  pgrep -af "on_device_benchmark|parked_watchdog|clang"                  # expected empty
  cat /data/params/d/IsOffroad; echo                   # this script never writes params; expect it unchanged
  rm -rf /data/tmp/c4                                  # the only device directory the script writes to
"""

import argparse
import atexit
import ctypes
import json
import math
import os
import runpy
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

OFFROAD_PARAM_PATH = Path("/data/params/d/IsOffroad")
PARAMS_DIR = Path("/data/params/d")
DEFAULT_WORK_ROOT = Path("/data/tmp/c4")
DEFAULT_OPENPILOT_ROOT = Path("/data/openpilot")
MODELS_SUBDIR = Path("openpilot/selfdrive/modeld/models")
COMPILER_SUBPATH = Path("tinygrad_repo/examples/openpilot/compile_onnx.py")
WATCHDOG_SCRIPT_NAME = "parked_watchdog.py"  # must sit next to this file on the device
UNIT_PREFIX = "rivpilot-bench"  # every workload unit is rivpilot-bench-<run>-<name>.service
WATCHDOG_UNIT_PREFIX = "rivpilot-watchdog"  # the watchdog unit is rivpilot-watchdog-<run>.service (outside the workload glob)
ENV_BINARY = "/usr/bin/env"  # `env -i K=V ... CMD` gives every unit exactly the environment built below
DEFAULT_CGROUP_ROOT = Path("/sys/fs/cgroup")
SYSTEMD_OK_STATES = ("running", "degraded")  # `systemctl --user is-system-running`; degraded = some unrelated user unit failed
UNIT_LIVE_STATES = ("active", "activating", "deactivating", "reloading")
REQUIRED_LOAD_ROLES = ("driving", "dmonitoring")  # the acceptance gate needs both in baseline and treatment
MAX_PHASE_S = 600.0  # documented maximum for any window, timeout or margin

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
  "workers/<phase>-<role>.json and .tmp (worker results), workers/<phase>-<role>.ready, workers/<phase>.start (barrier files)",
  "logs/<phase>-<role>.log, logs/compile.log and logs/compile.guard (unit stdout and stderr, in-process guard notes)",
  "logs/watchdog.log, logs/watchdog.ready, logs/watchdog.note, logs/watchdog.stop (+ .tmp; the watchdog unit's output, handshake, note, stop request)",
  "logs/units.json and .tmp (what systemd reported for every unit: result, exit status, leftover pids)",
  "tmp/ (cwd, TMPDIR, TMP and TEMP of every child; the compiler's temporary pickle buffer lives here; removed at the end)",
  "home/ (HOME of every child; expected to stay empty; removed at the end; any file found in it fails the gate)",
)

# The only inherited variables a child receives. Everything else (PROFILE, VIZ, DEBUG, ...) is dropped.
INHERITED_CHILD_ENV = ("PATH", "LANG", "LC_ALL", "LD_LIBRARY_PATH", "USER", "LOGNAME", "AGNOS_VERSION")

# Applied last to every child environment, so nothing (not even a test extra) can re-enable them.
# PROFILE/VIZ: pinned ops_qcom.py writes /sys/class/kgsl/kgsl-3d0/idle_timer when PROFILE is set and
# device.py writes a profile file at exit. DEBUG/DEBUG_GC: verbose output and GC hooks. CAPTURE_PROCESS_REPLAY
# and VALIDATE_WITH_CPU: extra files and CPU work. BEAM: kernel search that writes to the cache and burns
# minutes. PARALLEL=0: no compile helper processes, so a child is a single process its guard can account for.
FORCED_CHILD_ENV = {
  "PROFILE": "0",
  "VIZ": "0",
  "DEBUG": "0",
  "DEBUG_GC": "0",
  "CAPTURE_PROCESS_REPLAY": "0",
  "VALIDATE_WITH_CPU": "0",
  "BEAM": "0",
  "PARALLEL": "0",
  "PYTHONDONTWRITEBYTECODE": "1",
  "PYTHONNOUSERSITE": "1",
  "PYTHONUNBUFFERED": "1",
  "OMP_NUM_THREADS": "1",
  "MKL_NUM_THREADS": "1",
  "OPENBLAS_NUM_THREADS": "1",
  "NUMEXPR_NUM_THREADS": "1",
}

WATCHDOG_PERIOD_S = 0.1
CHILD_GUARD_PERIOD_S = 0.1
WATCHDOG_POLL_S = 0.05  # the watchdog unit's poll period (parked_watchdog.py); detection lags an event by up to one period plus scheduling
WATCHDOG_READY_TIMEOUT_S = 10.0  # the watchdog must confirm it is monitoring before any workload unit is started
SYSTEMCTL_TIMEOUT_S = 10.0
UNIT_STOP_TIMEOUT_S = 2  # TimeoutStopSec: SIGTERM, then SIGKILL of the whole cgroup after this many seconds
UNIT_START_SETTLE_S = 2.0  # how long to wait for systemd to report a freshly started unit's cgroup
TRIP_WRITE_BOUND_S = 0.2  # the in-process guard waits at most this long for its diagnostic write before killing
BARRIER_LEAD_S = 0.5  # the common start is this far after the last worker reported ready
WINDOW_EDGE_SLACK_S = 0.25  # a timed stream may start/stop this much (plus one period) inside its planned window
READY_POLL_S = 0.02
LOAD_RATE_HZ = 20.0
EXIT_GATE_FAIL = 1
EXIT_REFUSED = 2
EXIT_ABORTED_OFFROAD = 3
EXIT_ABORTED_SIGNAL = 4
EXIT_WORKER_ORPHANED = 5
EXIT_ABORTED_WATCHDOG = 6  # the watchdog unit ended while workloads were running
WORKER_SAMPLE_CAP = 20000
PR_SET_PDEATHSIG = 1  # linux/prctl.h


class BenchmarkAborted(RuntimeError):
  def __init__(self, reason: str, exit_code: int) -> None:
    super().__init__(reason)
    self.exit_code = exit_code
    self.result: dict[str, Any] | None = None


_SUPERVISORS: list["SystemdUnits"] = []


def _terminate_registered_supervisors() -> None:
  """atexit backstop: no child outlives the supervisor even if teardown was skipped."""
  for sup in _SUPERVISORS:
    sup.terminate_all()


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
  import numpy as np  # lazy: the module must import without numpy so children can arm their guards first

  arr = np.asarray(samples_ms, dtype=np.float64)
  return {
    "count": int(arr.size),
    "mean_ms": round(float(arr.mean()), 2),
    "p50_ms": round(float(np.percentile(arr, 50)), 2),
    "p95_ms": round(float(np.percentile(arr, 95)), 2),
    "p99_ms": round(float(np.percentile(arr, 99)), 2),
    "max_ms": round(float(arr.max()), 2),
  }


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
  tmp = path.with_suffix(path.suffix + ".tmp")
  tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
  os.replace(tmp, path)


# --------------------------------------------------------------------------- supervisor side


class ParkedWatchdog:
  """Supervisor-side monitor thread: re-reads IsOffroad every `period_s` and runs `liveness` (the watchdog unit must still be
  running); on any failure calls `on_trip` once and stays tripped, remembering which exit code the failure maps to."""

  def __init__(self, param_path: Path, on_trip: Callable[[str], None], period_s: float = WATCHDOG_PERIOD_S,
               liveness: Callable[[], str | None] | None = None) -> None:
    self.param_path = param_path
    self.period_s = period_s
    self._on_trip = on_trip
    self._liveness = liveness
    self._lock = threading.Lock()
    self._stop = threading.Event()
    self.tripped = threading.Event()
    self.reason: str | None = None
    self.exit_code = EXIT_ABORTED_OFFROAD
    self._thread = threading.Thread(target=self._run, name="parked-watchdog", daemon=True)

  def start(self) -> None:
    assert_offroad(self.param_path)
    self._thread.start()

  def stop(self) -> None:
    self._stop.set()
    if self._thread.is_alive():
      self._thread.join(timeout=2.0)

  def check(self) -> None:
    """Synchronous fail-closed check for use immediately before every launch and after every wait."""
    if self.tripped.is_set():
      raise BenchmarkAborted(f"watchdog tripped: {self.reason}", self.exit_code)
    try:
      assert_offroad(self.param_path)
    except RuntimeError as exc:
      self._trip(str(exc))
      raise BenchmarkAborted(f"offroad check failed before launch: {exc}", EXIT_ABORTED_OFFROAD) from exc
    lost = self._liveness() if self._liveness else None
    if lost:
      self._trip(lost, EXIT_ABORTED_WATCHDOG)
      raise BenchmarkAborted(lost, EXIT_ABORTED_WATCHDOG)

  def _trip(self, reason: str, exit_code: int = EXIT_ABORTED_OFFROAD) -> None:
    with self._lock:
      if self.tripped.is_set():
        return
      self.reason = reason
      self.exit_code = exit_code
      self.tripped.set()
    self._on_trip(reason)

  def _run(self) -> None:
    while not self._stop.is_set():
      try:
        assert_offroad(self.param_path)
      except Exception as exc:  # any read failure is a trip, never a pass
        self._trip(str(exc))
        return
      lost = self._liveness() if self._liveness else None
      if lost:
        self._trip(lost, EXIT_ABORTED_WATCHDOG)
        return
      self._stop.wait(self.period_s)


def _systemd_env() -> dict[str, str]:
  """The supervisor's environment for systemctl/systemd-run; XDG_RUNTIME_DIR defaults to /run/user/<uid> when it exists."""
  env = dict(os.environ)
  if "XDG_RUNTIME_DIR" not in env:
    candidate = f"/run/user/{os.getuid()}"
    if os.path.isdir(candidate):
      env["XDG_RUNTIME_DIR"] = candidate
  return env


def proc_start_time(pid: int) -> str | None:
  """Kernel start time of `pid` (field 22 of /proc/<pid>/stat); None when the pid is absent or a zombie."""
  try:
    stat = Path(f"/proc/{pid}/stat").read_bytes()
    fields = stat[stat.rindex(b")") + 2 :].split()
    return None if fields[0] in (b"Z", b"X") else fields[19].decode()
  except (OSError, ValueError, IndexError):
    return None


@dataclass
class UnitRecord:
  name: str
  unit: str
  proc: subprocess.Popen[bytes]  # `systemd-run --wait`: exits with the unit's main process status once the unit is down
  control_group: str | None = None
  state: dict[str, str] = field(default_factory=dict)
  leftover_pids: list[int] = field(default_factory=list)
  verified: bool = False
  gone: bool = False  # verified through systemd: not live, and the unit's cgroup has no process

  def summary(self) -> dict[str, Any]:
    st = self.state
    return {
      "unit": self.unit, "systemd_run_rc": self.proc.poll(), "control_group": self.control_group, "active_state": st.get("ActiveState"),
      "sub_state": st.get("SubState"), "result": st.get("Result"), "exec_main_status": st.get("ExecMainStatus"), "exec_main_code": st.get("ExecMainCode"),
      "leftover_pids": self.leftover_pids, "verified": self.verified, "gone": self.gone,
    }


class SystemdUnits:
  """Runs every child as a transient systemd user unit and verifies, through systemd, that each one is gone.

  systemd owns the process tree: KillMode=control-group kills everything in the unit's cgroup (helpers that called
  setsid or double-forked included) when the unit is stopped or its RuntimeMaxSec passes, whatever happened to the
  supervisor or the watchdog. The supervisor asks systemd (`systemctl --user kill/stop`) and then checks the unit's
  ActiveState and its cgroup.procs before it ever claims that a child is gone; anything left is reported and fails the gate.
  """

  SHOW_PROPS = "ActiveState,SubState,LoadState,ControlGroup,MainPID,Result,ExecMainStatus,ExecMainCode"

  def __init__(self, cfg: "BenchmarkConfig", log: Callable[[str], None]) -> None:
    self.cfg = cfg
    self._log = log
    self._lock = threading.Lock()
    self._records: list[UnitRecord] = []
    self.run_id = f"{time.strftime('%Y%m%d%H%M%S')}-{os.getpid()}"
    self.prefix = f"{UNIT_PREFIX}-{self.run_id}"
    self.unit_glob = f"{self.prefix}-*"
    self.watchdog_unit = f"{WATCHDOG_UNIT_PREFIX}-{self.run_id}.service"
    self.watchdog: UnitRecord | None = None
    self.watchdog_note: dict[str, Any] = {}
    self._env = _systemd_env()

  # -- systemctl plumbing

  def systemctl(self, *args: str, timeout: float = SYSTEMCTL_TIMEOUT_S) -> tuple[int, str]:
    try:
      done = subprocess.run([self.cfg.systemctl, "--user", *args], env=self._env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
      return 127, f"{type(exc).__name__}: {exc}"
    return done.returncode, (done.stdout + done.stderr).strip()

  def show(self, unit: str) -> dict[str, str]:
    code, out = self.systemctl("show", "-p", self.SHOW_PROPS, unit)
    if code != 0:
      return {"error": out}
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)

  def cgroup_pids(self, control_group: str) -> list[int] | None:
    """Pids in the unit's cgroup and every sub-cgroup; None when the cgroup no longer exists; [-1] when it cannot be read."""
    cg = self.cfg.cgroup_root / control_group.lstrip("/")
    if not cg.is_dir():
      return None
    try:
      return [int(x) for procs in sorted(cg.rglob("cgroup.procs")) for x in procs.read_text().split()]
    except (OSError, ValueError):
      return [-1]

  def preflight(self) -> None:
    """Refuse to run unless the user manager, systemd-run, env and the cgroup tree are usable. There is no fallback."""
    if "XDG_RUNTIME_DIR" not in self._env:
      raise RuntimeError("Refusing: XDG_RUNTIME_DIR is unset and /run/user/<uid> does not exist; `systemctl --user` cannot reach the user manager.")
    code, state = self.systemctl("is-system-running")
    if state.split()[-1:] != [state] or state not in SYSTEMD_OK_STATES:
      hint = "the benchmark only runs as transient systemd user units; it never falls back to plain child processes"
      raise RuntimeError(f"Refusing: `systemctl --user is-system-running` reports {state!r} (rc {code}); need one of {SYSTEMD_OK_STATES} ({hint}).")
    if not Path(ENV_BINARY).exists():
      raise RuntimeError(f"Refusing: {ENV_BINARY} not found")
    if not (self.cfg.cgroup_root / "cgroup.controllers").exists():
      raise RuntimeError(f"Refusing: {self.cfg.cgroup_root} is not a cgroup2 root (no cgroup.controllers); unit cgroups could not be verified.")
    probe = f"{self.prefix}-preflight.service"
    argv = [self.cfg.systemd_run, "--user", "--wait", "--collect", "--quiet", f"--unit={probe}", "-p", "RuntimeMaxSec=30s", "--", "/bin/true"]
    try:
      done = subprocess.run(argv, env=self._env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60.0, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
      raise RuntimeError(f"Refusing: `{self.cfg.systemd_run} --user` is unusable: {exc}") from exc
    if done.returncode != 0:
      raise RuntimeError(f"Refusing: `{self.cfg.systemd_run} --user --wait` probe failed (rc {done.returncode}): {(done.stdout + done.stderr).strip()[:500]}")

  # -- workload units

  def start(self, name: str, cmd: list[str], env: dict[str, str], cwd: Path, log_path: Path, runtime_max_s: float,
            unit: str | None = None) -> UnitRecord:
    """Start `cmd` as the transient unit `<prefix>-<name>.service` with exactly `env`, bounded by RuntimeMaxSec."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cwd.mkdir(parents=True, exist_ok=True)
    unit = unit or f"{self.prefix}-{name}.service"
    argv = [
      self.cfg.systemd_run, "--user", "--wait", "--quiet", f"--unit={unit}", f"--working-directory={cwd}",
      "-p", "KillMode=control-group", "-p", f"RuntimeMaxSec={math.ceil(runtime_max_s)}s", "-p", "SendSIGKILL=yes",
      "-p", f"TimeoutStopSec={UNIT_STOP_TIMEOUT_S}s", "-p", f"StandardOutput=append:{log_path}", "-p", f"StandardError=append:{log_path}",
      "--", ENV_BINARY, "-i", *[f"{k}={v}" for k, v in env.items()], *cmd,
    ]
    proc = subprocess.Popen(argv, env=self._env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    rec = UnitRecord(name, unit, proc)
    with self._lock:
      self._records.append(rec)
    deadline = time.monotonic() + UNIT_START_SETTLE_S
    while time.monotonic() < deadline:  # learn the unit's cgroup as soon as systemd reports it (a unit that already ended has none)
      st = self.show(unit)
      if st.get("ControlGroup"):
        rec.control_group = st["ControlGroup"]
        break
      if proc.poll() is not None:
        break
      time.sleep(0.02)
    self._log(f"started {name} as {unit} (cgroup {rec.control_group})")
    return rec

  def verify(self, rec: UnitRecord) -> bool:
    """Through systemd: the unit is not live and its cgroup holds no process. Never trusts a process's own exit."""
    st = self.show(rec.unit)
    rec.state = st
    rec.control_group = st.get("ControlGroup") or rec.control_group
    pids = self.cgroup_pids(rec.control_group) if rec.control_group else None
    rec.leftover_pids = list(pids or [])
    rec.verified = "error" not in st
    rec.gone = rec.verified and st.get("ActiveState") not in UNIT_LIVE_STATES and not rec.leftover_pids
    return rec.gone

  def kill(self, rec: UnitRecord) -> None:
    self.systemctl("kill", "--signal=SIGKILL", rec.unit)
    self.systemctl("stop", rec.unit)
    self._wait_runner(rec)

  @staticmethod
  def _wait_runner(rec: UnitRecord, timeout_s: float = 5.0) -> None:
    try:
      rec.proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:  # systemd-run itself stuck: it is not the unit; drop it
      rec.proc.kill()
      rec.proc.wait(timeout=5.0)

  def finish(self, rec: UnitRecord) -> dict[str, Any]:
    """After the runner exited: verify through systemd, then unload a failed unit. Returns the unit record for the result."""
    if not self.verify(rec):
      self.kill(rec)
      self.verify(rec)
    self.systemctl("reset-failed", rec.unit)
    return rec.summary()

  def terminate_all(self) -> list[str]:
    """Kill and stop every unit of this run that is not verified gone, then verify each. Returns the names still not gone."""
    with self._lock:
      pending = [r for r in self._records if not r.gone]
    if pending:
      self.systemctl("kill", "--signal=SIGKILL", self.unit_glob)
      self.systemctl("stop", self.unit_glob)
    for rec in pending:
      self._wait_runner(rec)
      if not self.verify(rec):
        self.kill(rec)
        self.verify(rec)
      self.systemctl("reset-failed", rec.unit)
    return [rec.name for rec in pending if not rec.gone]

  def all_gone(self) -> bool:
    with self._lock:
      return all(rec.gone for rec in self._records)

  def summaries(self) -> dict[str, Any]:
    with self._lock:
      return {rec.name: rec.summary() for rec in self._records}

  # -- the watchdog unit

  def watchdog_paths(self) -> dict[str, Path]:
    logs = self.cfg.work_root / "logs"
    return {"log": logs / "watchdog.log", "ready": logs / "watchdog.ready", "note": logs / "watchdog.note", "stop": logs / "watchdog.stop"}

  def start_watchdog(self) -> None:
    """Start the watchdog unit and wait for its ready handshake; refuse (nothing else started yet) if it does not report."""
    paths = self.watchdog_paths()
    for key in ("ready", "note", "stop"):
      paths[key].unlink(missing_ok=True)
    start = proc_start_time(os.getpid())
    if start is None:
      raise RuntimeError("Refusing: cannot read this process's start time from /proc")
    cmd = [
      self.cfg.python, "-B", "-I", str(self.cfg.watchdog_script), "--supervisor-pid", str(os.getpid()), "--supervisor-start", start,
      "--offroad-param", str(self.cfg.offroad_param), "--unit-glob", self.unit_glob, "--systemctl", self.cfg.systemctl,
      "--ready", str(paths["ready"]), "--note", str(paths["note"]), "--stop-file", str(paths["stop"]), "--poll-s", str(WATCHDOG_POLL_S),
    ]
    env = {k: self._env[k] for k in ("PATH", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "LANG", "LC_ALL") if k in self._env}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"})
    rec = self.start("watchdog", cmd, env, self.cfg.work_root, paths["log"], self.cfg.run_bound_s(), unit=self.watchdog_unit)
    with self._lock:  # the watchdog is not a workload: it is not in the kill glob and not a `children_exited` item
      self._records.remove(rec)
    self.watchdog = rec
    deadline = time.monotonic() + self.cfg.watchdog_ready_timeout_s
    while not paths["ready"].exists():
      if rec.proc.poll() is not None or time.monotonic() > deadline:
        self.stop_watchdog()
        limit = f"{self.cfg.watchdog_ready_timeout_s:.0f} s (rc {rec.proc.poll()}); see {paths['log']}"
        raise RuntimeError(f"Refusing: the watchdog unit {self.watchdog_unit} did not confirm monitoring within {limit}")
      time.sleep(READY_POLL_S)
    self._log(f"watchdog unit {self.watchdog_unit} is monitoring IsOffroad and pid {os.getpid()}")

  def watchdog_failure(self) -> str | None:
    rec = self.watchdog
    if rec is None or rec.proc.poll() is None:
      return None
    return f"the watchdog unit {rec.unit} ended (rc {rec.proc.returncode}) while the benchmark was running"

  def stop_watchdog(self) -> dict[str, Any]:
    """Ask the watchdog to finish (stop file), then make sure its unit is gone; returns its note (may be empty)."""
    rec = self.watchdog
    if rec is None:
      return {}
    paths = self.watchdog_paths()
    try:
      paths["stop"].write_bytes(b"1")
    except OSError:
      pass
    try:
      rec.proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
      pass
    if not self.verify(rec):
      self.kill(rec)
      self.verify(rec)
    self.systemctl("reset-failed", rec.unit)
    self.watchdog_note = _load_note(paths["note"])
    return self.watchdog_note

  def watchdog_cleanup_failure(self) -> str | None:
    """Why the watchdog unit cannot be considered gone: unverified (systemd gave no answer) or still live. None when gone."""
    rec = self.watchdog
    if rec is None or rec.gone:
      return None
    if not rec.verified:
      return f"watchdog unit {rec.unit}: systemd state could not be verified ({rec.state.get('error', 'no answer')})"
    return f"watchdog unit {rec.unit}: still {rec.state.get('ActiveState')!r} with pids {rec.leftover_pids} after kill and stop"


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
  launch_margin_s: float = 120.0  # allowed for model load and warmup before the start is released
  run_margin_s: float = 30.0  # allowed beyond the timed window before a worker is killed
  python: str = sys.executable
  worker_script: Path = field(default_factory=lambda: Path(__file__).resolve())
  guard_script: Path = field(default_factory=lambda: Path(__file__).resolve())  # runs the compiler under --guard-run
  watchdog_script: Path = field(default_factory=lambda: Path(__file__).resolve().with_name(WATCHDOG_SCRIPT_NAME))
  systemd_run: str = "systemd-run"
  systemctl: str = "systemctl"
  cgroup_root: Path = DEFAULT_CGROUP_ROOT
  watchdog_ready_timeout_s: float = WATCHDOG_READY_TIMEOUT_S
  allow_incomplete_roles: bool = False  # diagnostic runs without both load generators: never an acceptance pass
  compiler_script: Path | None = None
  child_env_extra: dict[str, str] = field(default_factory=dict)  # test instrumentation only; FORCED_CHILD_ENV still wins
  driving_p99_max_ms: float = 35.0
  p99_delta_max_ms: float = 3.0
  late_frac_delta_max: float = 0.001
  min_rate_frac: float = 0.8
  min_sample_frac: float = 0.5
  min_window_frac: float = 0.9  # a timed stream must have run at least this fraction of its planned window
  overlap_slack_s: float = 0.25  # coverage rule: load generators may start/end this close to the detector window
  max_load_gap_s: float = 1.0  # coverage rule: longest allowed pause between load-generator steps inside the detector window
  min_overlap_frac: float = 0.95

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
    for sub in ("workers", "logs", "cache", "tmp", "home"):
      if (self.work_root / sub).is_symlink():
        raise RuntimeError(f"Refusing: {self.work_root / sub} is a symlink; the work root must be a fresh plain directory.")
    bounded = {
      "phase_seconds": self.phase_seconds, "load_rate_hz": self.load_rate_hz, "detector_fps": self.detector_fps,
      "compile_timeout_s": self.compile_timeout_s, "probe_timeout_s": self.probe_timeout_s, "launch_margin_s": self.launch_margin_s,
      "run_margin_s": self.run_margin_s,
    }
    for name, value in bounded.items():
      if not isinstance(value, int | float) or isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise RuntimeError(f"Refusing: {name}={value!r} must be a finite positive number.")
    for name in ("phase_seconds", "probe_timeout_s", "launch_margin_s", "run_margin_s"):
      if bounded[name] > MAX_PHASE_S:
        raise RuntimeError(f"Refusing: {name}={bounded[name]} exceeds the maximum of {MAX_PHASE_S:.0f} s.")
    if self.compile_timeout_s > 6 * MAX_PHASE_S:
      raise RuntimeError(f"Refusing: compile_timeout_s={self.compile_timeout_s} exceeds the maximum of {6 * MAX_PHASE_S:.0f} s.")
    if self.standalone_iters <= 0 or self.standalone_iters > 10000 or self.warmup_iters < 0 or self.warmup_iters > 1000:
      raise RuntimeError("Refusing: standalone_iters must be in 1..10000 and warmup_iters in 0..1000.")
    if not self.watchdog_script.exists():
      raise RuntimeError(f"Refusing: watchdog script {self.watchdog_script} not found; copy {WATCHDOG_SCRIPT_NAME} next to this script.")
    missing = [r for r in REQUIRED_LOAD_ROLES if r not in self.resolved_load_pkls()]
    if missing and not self.allow_incomplete_roles:
      hint = "pass --allow-incomplete-roles for a diagnostic run that can never pass the gate"
      raise RuntimeError(f"Refusing: load-generator roles {missing} are missing; the acceptance gate needs {list(REQUIRED_LOAD_ROLES)} ({hint}).")

  def missing_roles(self) -> list[str]:
    return [r for r in REQUIRED_LOAD_ROLES if r not in self.resolved_load_pkls()]

  def run_bound_s(self) -> float:
    """RuntimeMaxSec of the watchdog unit: generous upper bound on the whole run, after which systemd ends it regardless."""
    per_phase = self.launch_margin_s + self.probe_timeout_s + self.phase_seconds + self.run_margin_s + self.standalone_iters * 1.0 + BARRIER_LEAD_S
    return self.compile_timeout_s + 4 * per_phase + 60.0

  @property
  def scratch_tmp(self) -> Path:
    return self.work_root / "tmp"

  @property
  def scratch_home(self) -> Path:
    return self.work_root / "home"


def _child_env(cfg: BenchmarkConfig, extra: dict[str, str] | None = None) -> dict[str, str]:
  """Explicit child environment: a short inherited allowlist, our paths, caller extras, then the forced values."""
  cache = cfg.work_root / "cache"
  env = {k: os.environ[k] for k in INHERITED_CHILD_ENV if k in os.environ}
  env.update(
    {
      "PYTHONPATH": f"{cfg.openpilot_root}:{cfg.openpilot_root / 'tinygrad_repo'}",
      "HOME": str(cfg.scratch_home),
      "XDG_CACHE_HOME": str(cache),
      "CACHEDB": str(cache / "tinygrad" / "cache.db"),
      "TMPDIR": str(cfg.scratch_tmp),
      "TMP": str(cfg.scratch_tmp),
      "TEMP": str(cfg.scratch_tmp),
    }
  )
  env.update(cfg.child_env_extra)
  if extra:
    env.update(extra)
  env.update(FORCED_CHILD_ENV)
  return env


def _validate_stream(stream: dict[str, Any], min_count: int, min_hz: float | None, duration_s: float = 0.0) -> dict[str, Any]:
  """Attach `problems` and `healthy` to a worker stream; an absent, interrupted or never-ready stream is never healthy."""
  problems: list[str] = []
  if stream.get("status") == "missing":
    problems.append("no result file (worker never completed)")
  if stream.get("timed_out"):
    problems.append("worker exceeded its timeout and was killed")
  if stream.get("exit_code") != 0:
    problems.append(f"worker exit code {stream.get('exit_code')!r}")
  if not stream.get("completed"):
    problems.append("worker did not mark its run complete")
  if stream.get("ready") is not True:
    problems.append("worker never reported ready")
  if stream.get("offroad_tripped"):
    problems.append("worker saw IsOffroad != 1")
  if stream.get("error"):
    problems.append(f"worker error: {stream['error']}")
  unit = stream.get("unit")
  if not isinstance(unit, dict):
    problems.append("no systemd unit record for this worker")
  else:
    if unit.get("gone") is not True:
      problems.append(f"unit {unit.get('unit')} not verified gone (state {unit.get('active_state')!r}, leftover pids {unit.get('leftover_pids')})")
    if unit.get("result") != "success":
      problems.append(f"unit result {unit.get('result')!r} (exec status {unit.get('exec_main_status')!r})")
  samples = stream.get("samples_ms")
  if not isinstance(samples, list) or len(samples) < min_count:
    problems.append(f"only {0 if not isinstance(samples, list) else len(samples)} samples, need >= {min_count}")
  elif not all(isinstance(s, int | float) and math.isfinite(s) and s > 0.0 for s in samples):
    problems.append("non-finite or non-positive latency samples")
  times = stream.get("samples_t")
  if not isinstance(times, list) or not isinstance(samples, list) or len(times) != len(samples):
    problems.append("missing or mismatched step timestamps")
  elif not all(isinstance(t, int | float) and math.isfinite(t) for t in times) or any(b < a for a, b in zip(times, times[1:], strict=False)):
    problems.append("step timestamps are not finite and non-decreasing")
  win = stream.get("window")
  win_keys = ("t_start_planned", "t_first_step", "t_last_step_end")
  if not isinstance(win, dict) or not all(isinstance(win.get(k), int | float) and math.isfinite(win[k]) for k in win_keys):
    problems.append("missing or non-finite measurement window")
  else:
    if win["t_last_step_end"] < win["t_first_step"]:
      problems.append("measurement window ends before it starts")
    if win["t_first_step"] < win["t_start_planned"] - 0.01:
      problems.append("worker stepped before the common start")
    if duration_s > 0:  # a timed stream must span its planned window, within one period plus the slack at each end
      rate = stream.get("rate_hz")
      period = (1.0 / rate) if isinstance(rate, int | float) and rate > 0 else 0.0
      t_end_planned = win.get("t_end_planned")
      if not isinstance(t_end_planned, int | float) or not math.isfinite(t_end_planned):
        problems.append("missing planned end of the measurement window")
      else:
        late_start = win["t_first_step"] - win["t_start_planned"]
        early_stop = t_end_planned - win["t_last_step_end"]
        if late_start > period + WINDOW_EDGE_SLACK_S:
          problems.append(f"first step {late_start:.2f} s after the common start")
        if early_stop > period + WINDOW_EDGE_SLACK_S:
          problems.append(f"stopped {early_stop:.2f} s before the planned end of the window")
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


def coverage_report(det: dict[str, Any], load: dict[str, Any], cfg: BenchmarkConfig) -> dict[str, Any]:
  """Did `load` sustain its activity across the detector's whole measurement window? Fails closed on missing data."""
  try:
    d0, d1 = float(det["window"]["t_first_step"]), float(det["window"]["t_last_step_end"])
    lt = [float(t) for t in load["samples_t"]]
    l0, l1 = lt[0], float(load["window"]["t_last_step_end"])
  except (KeyError, TypeError, ValueError, IndexError):
    return {"ok": False, "problems": ["missing window or step timestamps"]}
  problems: list[str] = []
  if d1 <= d0:
    problems.append("detector window is empty")
  lead_s = round(d0 - l0, 3)  # > 0: load started before the detector
  trail_s = round(l1 - d1, 3)  # > 0: load ended after the detector
  overlap = max(0.0, min(d1, l1) - max(d0, l0))
  overlap_frac = round(overlap / (d1 - d0), 4) if d1 > d0 else 0.0
  gaps = [b - a for a, b in zip(lt, lt[1:], strict=False) if b > d0 and a < d1]
  max_gap_s = round(max(gaps), 3) if gaps else (round(d1 - d0, 3) if d1 > d0 else 0.0)
  if lead_s < -cfg.overlap_slack_s:
    problems.append(f"load started {-lead_s:.2f} s after the detector window began (> {cfg.overlap_slack_s} s)")
  if trail_s < -cfg.overlap_slack_s:
    problems.append(f"load ended {-trail_s:.2f} s before the detector window ended (> {cfg.overlap_slack_s} s)")
  if max_gap_s > cfg.max_load_gap_s:
    problems.append(f"load paused {max_gap_s:.2f} s inside the detector window (> {cfg.max_load_gap_s} s)")
  if overlap_frac < cfg.min_overlap_frac:
    problems.append(f"load overlapped only {overlap_frac:.1%} of the detector window (< {cfg.min_overlap_frac:.0%})")
  return {
    "ok": not problems, "problems": problems, "lead_s": lead_s, "trail_s": trail_s, "overlap_frac": overlap_frac, "max_gap_s": max_gap_s,
    "detector_window_s": round(d1 - d0, 3),
  }


def evaluate_gate(
  standalone: dict[str, dict[str, Any]],
  baseline: dict[str, dict[str, Any]],
  treatment: dict[str, dict[str, Any]],
  cfg: BenchmarkConfig,
  params_changed: dict[str, Any],
  children_left: list[str],
  aborted: str | None = None,
  scratch_leftovers: list[str] | None = None,
  cleanup_failed: str | None = None,
) -> dict[str, Any]:
  """Every check must pass; absent, unhealthy or non-overlapping streams fail closed, and so does unverified cleanup."""
  checks: dict[str, bool] = {}
  reasons: list[str] = []
  coverage: dict[str, Any] = {}
  # Every required role must be present (healthy and covering) in both phases; extra roles are checked too.
  load_roles = sorted(set(REQUIRED_LOAD_ROLES) | set(baseline) | {r for r in treatment if r != "detector"})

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
    cov = coverage_report(det, t, cfg) if det is not None else {"ok": False, "problems": ["no healthy detector stream"]}
    coverage[role] = cov
    checks[f"treatment_{role}_covers_detector_window"] = bool(cov["ok"])
    if not cov["ok"]:
      reasons.append(f"treatment/{role} did not cover the detector window: " + "; ".join(cov["problems"]))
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
  checks["cleanup_verified"] = cleanup_failed is None
  if cleanup_failed:
    reasons.append(f"cleanup not verified: {cleanup_failed}")
  checks["no_unexpected_scratch_files"] = not scratch_leftovers
  if scratch_leftovers:
    reasons.append(f"unexpected files under the scratch directories: {scratch_leftovers[:10]}")
  checks["not_aborted"] = aborted is None
  if aborted:
    reasons.append(f"aborted: {aborted}")
  if cfg.missing_roles():
    checks["required_load_roles_configured"] = False
    reasons.append(f"diagnostic run without {cfg.missing_roles()}: never an acceptance pass")
  return {"gate_pass": bool(checks) and all(checks.values()), "checks": checks, "reasons": reasons, "coverage": coverage}


def _reset_scratch(cfg: BenchmarkConfig) -> None:
  for d in (cfg.scratch_tmp, cfg.scratch_home):
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)


def _collect_and_remove_scratch(cfg: BenchmarkConfig) -> list[str]:
  """List every file left under tmp/ and home/ (expected none), then remove both directories."""
  leftovers: list[str] = []
  for d in (cfg.scratch_tmp, cfg.scratch_home):
    if d.exists():
      leftovers.extend(str(p.relative_to(cfg.work_root)) for p in sorted(d.rglob("*")) if not p.is_dir())
    shutil.rmtree(d, ignore_errors=True)
  return leftovers


def run_parked_benchmark(cfg: BenchmarkConfig, log: Callable[[str], None] = print) -> dict[str, Any]:
  """Supervise the whole benchmark. Raises BenchmarkAborted (offroad trip or signal) or RuntimeError (refused)."""
  cfg.validate()
  assert_offroad(cfg.offroad_param)
  for d in ("workers", "logs", "cache"):
    (cfg.work_root / d).mkdir(parents=True, exist_ok=True)
  _reset_scratch(cfg)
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
    "measures": "synthetic-workload GPU-kernel contention (stock pickles + candidate); not the camera pipeline, not GWM V9",
    "acceptance": "incomplete (diagnostic run without " + ", ".join(cfg.missing_roles()) + ")" if cfg.missing_roles() else "full",
    "params_before": params_before,
    "phases": {},
    "aborted": None,
    "gate_pass": False,
  }

  sup = SystemdUnits(cfg, log)
  sup.preflight()
  result["run_id"] = sup.run_id
  result["unit_glob"] = sup.unit_glob
  if not _SUPERVISORS:
    atexit.register(_terminate_registered_supervisors)
  _SUPERVISORS.append(sup)
  wd = ParkedWatchdog(cfg.offroad_param, on_trip=lambda reason: (log(f"WATCHDOG TRIP: {reason}"), sup.terminate_all()), liveness=sup.watchdog_failure)

  def on_signal(signum: int, _frame: Any) -> None:
    raise BenchmarkAborted(f"received {signal.Signals(signum).name}", EXIT_ABORTED_SIGNAL)

  handled = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
  previous = {sig: signal.signal(sig, on_signal) for sig in handled}
  children_left: list[str] = []
  try:
    sup.start_watchdog()  # must be monitoring before the first workload unit exists
    wd.start()
    _compile_if_needed(cfg, sup, wd, log)
    result["phases"]["probe"] = _run_phase(cfg, sup, wd, log, "probe", [("detector", cfg.pkl_path), *load_pkls.items()], iters=3, warmup=1,
                                           ready_timeout_s=cfg.probe_timeout_s, run_timeout_s=cfg.run_margin_s)
    for role, stream in result["phases"]["probe"].items():
      if not stream["healthy"]:
        raise RuntimeError(f"model {role} ({stream.get('pkl')}) is not ready: {'; '.join(stream['problems'])}")
    result["phases"]["standalone"] = _run_phase(cfg, sup, wd, log, "standalone", [("detector", cfg.pkl_path)], iters=cfg.standalone_iters,
                                                warmup=cfg.warmup_iters, ready_timeout_s=cfg.launch_margin_s,
                                                run_timeout_s=cfg.standalone_iters * 1.0 + cfg.run_margin_s)
    result["phases"]["baseline"] = _run_phase(cfg, sup, wd, log, "baseline", list(load_pkls.items()), rate_hz=cfg.load_rate_hz,
                                              duration_s=cfg.phase_seconds, warmup=cfg.warmup_iters, ready_timeout_s=cfg.launch_margin_s,
                                              run_timeout_s=cfg.phase_seconds + cfg.run_margin_s)
    treatment_jobs = [*load_pkls.items(), ("detector", cfg.pkl_path)]
    result["phases"]["treatment"] = _run_phase(cfg, sup, wd, log, "treatment", treatment_jobs, rate_hz=cfg.load_rate_hz,
                                               duration_s=cfg.phase_seconds, warmup=cfg.warmup_iters, ready_timeout_s=cfg.launch_margin_s,
                                               run_timeout_s=cfg.phase_seconds + cfg.run_margin_s)
  except BenchmarkAborted as exc:
    result["aborted"] = str(exc)
    result["exit_code"] = exc.exit_code
    exc.result = result
    raise
  finally:
    for sig in handled:  # a second signal must not interrupt the teardown
      signal.signal(sig, signal.SIG_IGN)
    wd.stop()
    children_left = sup.terminate_all()  # kills what is left and verifies every unit through systemd (state + empty cgroup)
    result["watchdog"] = sup.stop_watchdog()
    result["cleanup_failed"] = sup.watchdog_cleanup_failure()  # unknown or live watchdog state is a child still alive, never a pass
    if result["cleanup_failed"]:
      children_left.append("watchdog")
    for sig, prev in previous.items():
      signal.signal(sig, prev)
    result["params_after"] = snapshot_params(cfg.params_dir)
    result["params_changed"] = {k: (params_before[k], result["params_after"][k]) for k in params_before if params_before[k] != result["params_after"][k]}
    result["children_exited"] = not children_left and sup.all_gone()
    result["children_left"] = children_left
    result["units"] = sup.summaries()
    if sup.watchdog is not None:
      result["units"]["watchdog"] = sup.watchdog.summary()
    _write_json_atomic(cfg.work_root / "logs" / "units.json", result["units"])
    result["scratch_leftovers"] = _collect_and_remove_scratch(cfg)

  phases = result["phases"]
  gate = evaluate_gate(phases.get("standalone", {}), phases.get("baseline", {}), phases.get("treatment", {}), cfg, result["params_changed"],
                       children_left, scratch_leftovers=result["scratch_leftovers"], cleanup_failed=result["cleanup_failed"])
  result.update(gate)
  det_t = phases["treatment"].get("detector", {})
  result["standalone_detector_qcom_ms"] = phases["standalone"]["detector"]["latency_ms"]
  result["concurrent_detector_qcom_ms"] = det_t.get("latency_ms", summarize_latencies_ms([]))
  result["driving_model_p99_delta_ms"] = (
    round(phases["treatment"]["driving"]["latency_ms"]["p99_ms"] - phases["baseline"]["driving"]["latency_ms"]["p99_ms"], 2)
    if "driving" in phases["treatment"] and "driving" in phases["baseline"] else None
  )
  return result


def _guard_args(cfg: BenchmarkConfig, deadline_s: float) -> list[str]:
  # The in-process backstop polls the supervisor's pid (its parent is the systemd user manager).
  return ["--offroad-param", str(cfg.offroad_param), "--supervisor-pid", str(os.getpid()), "--deadline-s", str(deadline_s)]


def _compile_if_needed(cfg: BenchmarkConfig, sup: SystemdUnits, wd: ParkedWatchdog, log: Callable[[str], None]) -> None:
  if cfg.pkl_path.exists() and cfg.pkl_path.stat().st_size > 1024:
    log(f"compile: using cached {cfg.pkl_path}")
    return
  compiler = cfg.compiler_script or (cfg.openpilot_root / COMPILER_SUBPATH)
  if not compiler.exists():
    raise RuntimeError(f"Refusing: compiler {compiler} not found")
  if not cfg.onnx_path.exists():
    raise RuntimeError(f"Refusing: ONNX {cfg.onnx_path} not found")
  env = _child_env(cfg, {"DEV": "QCOM", "IMAGE": "1", "FLOAT16": "1", "NOLOCALS": "1", "JIT_BATCH_SIZE": "0", "OPENPILOT_HACKS": "1"})
  # The compiler runs as its own systemd unit (systemd owns the whole cgroup, clang helpers included) and inside a guard
  # process (in-process backstop), from the scratch tmp directory: its dump_pickle creates a temporary file in the cwd.
  cmd = [
    cfg.python, "-B", str(cfg.guard_script), "--guard-run", *_guard_args(cfg, cfg.compile_timeout_s + 5.0),
    "--guard-note", str(cfg.work_root / "logs" / "compile.guard"), "--",
    str(compiler), str(cfg.onnx_path), str(cfg.pkl_path), "--out-of-band", "--benchmark-runs", "1",
  ]
  wd.check()
  rec = sup.start("compile", cmd, env, cfg.scratch_tmp, cfg.work_root / "logs" / "compile.log", cfg.compile_timeout_s + 5.0)
  code, timed_out = _wait_supervised(sup, wd, rec, cfg.compile_timeout_s)
  unit = sup.finish(rec)
  if timed_out or code != 0 or not unit["gone"] or unit["result"] != "success":
    log_hint = cfg.work_root / "logs" / "compile.log"
    raise RuntimeError(f"compile failed (exit {code!r}, timed_out={timed_out}, unit result {unit['result']!r}, gone={unit['gone']}); see {log_hint}")
  if not (cfg.pkl_path.exists() and cfg.pkl_path.stat().st_size > 1024):
    raise RuntimeError(f"compile produced no usable pickle at {cfg.pkl_path}")
  log(f"compile: wrote {cfg.pkl_path}")


def _wait_supervised(sup: SystemdUnits, wd: ParkedWatchdog, rec: UnitRecord, timeout_s: float) -> tuple[int | None, bool]:
  """Poll a unit's runner so the watchdog and signals stay responsive; stop the unit at the timeout."""
  deadline = time.monotonic() + timeout_s
  while rec.proc.poll() is None:
    if wd.tripped.is_set():
      sup.kill(rec)
      raise BenchmarkAborted(f"watchdog tripped: {wd.reason}", wd.exit_code)
    if time.monotonic() > deadline:
      sup.kill(rec)
      return rec.proc.poll(), True
    time.sleep(0.05)
  wd.check()  # a child that died because IsOffroad changed must surface as an offroad abort, not a child failure
  return rec.proc.returncode, False


def _run_phase(
  cfg: BenchmarkConfig,
  sup: SystemdUnits,
  wd: ParkedWatchdog,
  log: Callable[[str], None],
  phase: str,
  jobs: list[tuple[str, Path]],
  *,
  rate_hz: float = 0.0,
  duration_s: float = 0.0,
  iters: int = 0,
  warmup: int = 1,
  ready_timeout_s: float,
  run_timeout_s: float,
) -> dict[str, dict[str, Any]]:
  """Launch one worker per (role, pkl), wait until every one is ready, release a common start, wait, validate every stream."""
  log(f"phase {phase}: starting {[r for r, _ in jobs]}")
  workers_dir = cfg.work_root / "workers"
  start_path = workers_dir / f"{phase}.start"
  start_path.unlink(missing_ok=True)
  child_deadline_s = ready_timeout_s + BARRIER_LEAD_S + run_timeout_s + 5.0  # the child's own backstop, slightly after ours
  procs: dict[str, UnitRecord] = {}
  paths: dict[str, Path] = {}
  ready_paths: dict[str, Path] = {}
  for role, pkl in jobs:
    role_rate = cfg.detector_fps if role == "detector" else rate_hz
    role_rate = 0.0 if iters else role_rate
    result_path = workers_dir / f"{phase}-{role}.json"
    ready_path = result_path.with_suffix(".ready")
    result_path.unlink(missing_ok=True)
    ready_path.unlink(missing_ok=True)
    cmd = [
      cfg.python, "-B", str(cfg.worker_script), "--worker", "--role", role, "--phase", phase, "--pkl", str(pkl), "--result", str(result_path),
      *_guard_args(cfg, child_deadline_s), "--rate", str(role_rate), "--duration", str(duration_s), "--iters", str(iters), "--warmup", str(warmup),
    ]
    wd.check()  # immediately before every launch
    procs[role] = sup.start(f"{phase}-{role}", cmd, _child_env(cfg), cfg.scratch_tmp, cfg.work_root / "logs" / f"{phase}-{role}.log", child_deadline_s)
    paths[role] = result_path
    ready_paths[role] = ready_path

  # Readiness barrier: nobody is timed until everybody has loaded and warmed up.
  not_ready = set(procs)
  exited_early: list[str] = []
  ready_deadline = time.monotonic() + ready_timeout_s
  while not_ready and not exited_early and time.monotonic() < ready_deadline:
    if wd.tripped.is_set():
      raise BenchmarkAborted(f"watchdog tripped: {wd.reason}", wd.exit_code)
    for role in sorted(not_ready):
      if ready_paths[role].exists():
        not_ready.discard(role)
      elif procs[role].proc.poll() is not None:
        exited_early.append(role)
    time.sleep(READY_POLL_S)
  if not_ready or exited_early:
    why = f"{sorted(not_ready)} not ready within {ready_timeout_s:.0f} s" if not exited_early else f"{exited_early} exited before ready"
    log(f"phase {phase}: barrier failed: {why}; start never released, killing the phase")
    for rec in procs.values():
      sup.kill(rec)
    streams: dict[str, dict[str, Any]] = {}
    for role in procs:
      stream = _load_stream(paths[role])
      stream.update({"exit_code": procs[role].proc.returncode, "timed_out": role in not_ready, "role": role, "phase": phase,
                     "pkl": str(dict(jobs)[role]), "barrier_failed": why, "unit": sup.finish(procs[role])})
      stream["ready"] = False if role in not_ready else stream.get("ready")
      streams[role] = _validate_stream(stream, 1, None, duration_s)
      streams[role]["problems"].insert(0, f"barrier failed: {why}")
    wd.check()
    return streams

  wd.check()  # immediately before releasing the timed window
  t_start = time.monotonic() + BARRIER_LEAD_S
  t_end = t_start + duration_s if duration_s > 0 else None
  _write_json_atomic(start_path, {"phase": phase, "t_start": t_start, "t_end": t_end, "released_at": time.monotonic(),
                                  "wall_clock": time.strftime("%Y-%m-%dT%H:%M:%S")})
  end_text = "open" if t_end is None else f"{t_end:.3f}"
  log(f"phase {phase}: all {len(procs)} ready, window released: start {t_start:.3f} end {end_text}")

  deadline = t_start + run_timeout_s
  streams = {}
  for role, rec in procs.items():
    code, timed_out = _wait_supervised(sup, wd, rec, max(0.0, deadline - time.monotonic()))
    stream = _load_stream(paths[role])
    stream.update({"exit_code": code, "timed_out": timed_out, "role": role, "phase": phase, "pkl": str(dict(jobs)[role]), "unit": sup.finish(rec)})
    role_rate = 0.0 if iters else (cfg.detector_fps if role == "detector" else rate_hz)
    min_count = iters if iters else int(math.ceil(duration_s * role_rate * cfg.min_sample_frac))
    min_hz = None if not role_rate else cfg.min_rate_frac * role_rate
    streams[role] = _validate_stream(stream, max(min_count, 1), min_hz, duration_s)
    log(f"phase {phase}: {role} {'healthy' if streams[role]['healthy'] else 'UNHEALTHY: ' + '; '.join(streams[role]['problems'])} "
        + f"p99 {streams[role]['latency_ms']['p99_ms']} ms n={streams[role]['latency_ms']['count']}")
  wd.check()
  return streams


def _load_note(path: Path) -> dict[str, Any]:
  """A JSON note (the watchdog's); `{}` when missing or unreadable."""
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return {}
  return data if isinstance(data, dict) else {}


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


# --------------------------------------------------------------------------- child side


def _arm_parent_death_signal() -> None:
  """Ask the kernel to SIGKILL this process when the thread that forked it exits (Linux only)."""
  if not sys.platform.startswith("linux"):
    raise RuntimeError("parent-death signal is only available on Linux; refusing to run a child without it")
  libc = ctypes.CDLL(None, use_errno=True)
  if libc.prctl(PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0) != 0:
    err = ctypes.get_errno()
    raise RuntimeError(f"prctl(PR_SET_PDEATHSIG) failed: errno {err} ({os.strerror(err)})")


class ChildGuard:
  """In-process backstop (the enforcement is systemd's: the unit's RuntimeMaxSec and the watchdog unit's kill).

  Arms PR_SET_PDEATHSIG (the parent is the systemd user manager, or whatever started this process in a test), verifies
  the supervisor pid is alive, then polls every 100 ms: supervisor alive, IsOffroad exactly b'1', own wall deadline not
  exceeded. On any failure `on_trip` runs (best effort, bounded) and the whole process group, this process included,
  is SIGKILLed. It cannot run while this process holds the GIL in native code; that case is the unit's to stop.
  """

  def __init__(self, supervisor_pid: int, offroad_param: Path, deadline_s: float, on_trip: Callable[[str], None]) -> None:
    self.supervisor_pid = supervisor_pid
    self.offroad_param = offroad_param
    self.deadline_s = deadline_s
    self._on_trip = on_trip
    self._armed_at = time.monotonic()
    self._lock = threading.Lock()
    self._tripped = False
    self._thread = threading.Thread(target=self._run, name="child-guard", daemon=True)

  def install(self) -> None:
    _arm_parent_death_signal()
    self.check()  # the parent may have died between fork and prctl
    self._thread.start()

  def failure(self) -> str | None:
    if proc_start_time(self.supervisor_pid) is None:
      return f"supervisor disappeared (pid {self.supervisor_pid} is gone)"
    try:
      assert_offroad(self.offroad_param)
    except Exception as exc:  # any read failure is a trip
      return str(exc)
    if self.deadline_s > 0 and time.monotonic() - self._armed_at > self.deadline_s:
      return f"child deadline of {self.deadline_s:.1f} s exceeded"
    return None

  def check(self) -> None:
    reason = self.failure()
    if reason is not None:
      self.trip(reason)

  def trip(self, reason: str) -> None:
    """Never returns: gives the diagnostic write at most TRIP_WRITE_BOUND_S, then SIGKILLs this process group.

    The kill never waits on the write: it runs in a helper thread and is abandoned if it blocks (a lock, a slow disk).
    """
    with self._lock:
      if self._tripped:
        while True:
          time.sleep(1.0)
      self._tripped = True
    writer = threading.Thread(target=self._on_trip, args=(reason,), name="trip-write", daemon=True)
    writer.start()
    writer.join(TRIP_WRITE_BOUND_S)
    if os.getpgrp() == os.getpid():  # we lead our own group (systemd starts a unit's main process in its own session)
      os.killpg(os.getpgrp(), signal.SIGKILL)
    os.kill(os.getpid(), signal.SIGKILL)
    os._exit(EXIT_WORKER_ORPHANED)

  def _run(self) -> None:
    while True:
      self.check()
      time.sleep(CHILD_GUARD_PERIOD_S)


def worker_main(args: argparse.Namespace) -> int:
  """Child process: load one out-of-band pickle on the GPU and run it paced or unpaced; never touches params."""
  result_path = Path(args.result)
  ready_path = result_path.with_suffix(".ready")
  start_path = result_path.parent / f"{args.phase}.start"
  offroad_param = Path(args.offroad_param)
  out: dict[str, Any] = {
    "role": args.role, "phase": args.phase, "pkl": str(args.pkl), "pid": os.getpid(), "rate_hz": args.rate, "duration_s": args.duration,
    "target_iters": args.iters, "deadline_s": args.deadline_s, "samples_ms": [], "samples_t": [], "late": 0, "ready": False, "window": None,
    "completed": False, "offroad_tripped": False, "outputs_finite": None, "error": None,
  }
  write_lock = threading.Lock()

  def write() -> None:
    with write_lock:
      _write_json_atomic(result_path, out)

  def on_trip(reason: str) -> None:
    out["error"] = reason
    out["offroad_tripped"] = "offroad" in reason.lower()
    write()

  guard = ChildGuard(args.supervisor_pid, offroad_param, args.deadline_s, on_trip)
  try:
    guard.install()  # before numpy, tinygrad or openpilot: a blocked import is already covered by the backstop too
    import numpy as np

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
    guard.check()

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
      guard.check()
      step()

    # Readiness barrier: report ready, then wait for the supervisor's common start.
    out["ready"] = True
    t_ready = time.monotonic()
    _write_json_atomic(ready_path, {"pid": os.getpid(), "t_ready": t_ready})
    start: dict[str, Any] | None = None
    while start is None:
      guard.check()
      if start_path.exists():
        try:
          start = json.loads(start_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
          start = None
      if start is None:
        time.sleep(READY_POLL_S)
    t_start = float(start["t_start"])
    t_end = None if start.get("t_end") is None else float(start["t_end"])
    while (remaining := t_start - time.monotonic()) > 0:
      guard.check()
      time.sleep(min(remaining, CHILD_GUARD_PERIOD_S))

    period = 1.0 / args.rate if args.rate > 0 else 0.0
    next_t = t_start
    n = 0
    t_first: float | None = None
    t_last_end = t_start
    while True:
      guard.check()
      if args.iters and n >= args.iters:
        break
      if not args.iters and (t_end is None or time.monotonic() >= t_end):
        break
      t_step = time.monotonic()
      ms = step()
      t_last_end = time.monotonic()
      t_first = t_step if t_first is None else t_first
      n += 1
      if len(out["samples_ms"]) < WORKER_SAMPLE_CAP:
        out["samples_ms"].append(round(ms, 3))
        out["samples_t"].append(round(t_step, 4))
      if period:
        next_t += period
        sleep_s = next_t - time.monotonic()
        if sleep_s > 0:
          while (sleep_s := next_t - time.monotonic()) > 0:  # sleep in guard-sized slices
            guard.check()
            time.sleep(min(sleep_s, CHILD_GUARD_PERIOD_S))
        else:
          out["late"] += 1
          next_t = time.monotonic()
    t_first = t_start if t_first is None else t_first
    elapsed = t_last_end - t_first
    out.update(
      {
        "count": n, "elapsed_s": round(elapsed, 3), "achieved_hz": round(n / elapsed, 3) if elapsed > 0 else 0.0,
        "late_frac": round(out["late"] / n, 5) if n else 1.0, "outputs_finite": finite, "completed": True,
        "window": {"t_ready": round(t_ready, 4), "t_start_planned": round(t_start, 4), "t_end_planned": None if t_end is None else round(t_end, 4),
                   "t_first_step": round(t_first, 4), "t_last_step_end": round(t_last_end, 4)},
      }
    )
    guard.check()
    write()
    return 0
  except SystemExit:
    raise
  except Exception as exc:  # report, never swallow: the supervisor fails the stream
    out["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
    write()
    return 1


def guard_run_main(args: argparse.Namespace, script_argv: list[str]) -> int:
  """Run another script (the compiler) in this process under the child guard, as if by `python script args`."""
  if not script_argv:
    raise SystemExit("--guard-run needs `-- SCRIPT [ARGS...]`")
  note_path = Path(args.guard_note) if args.guard_note else None

  def on_trip(reason: str) -> None:
    if note_path is not None:
      note_path.parent.mkdir(parents=True, exist_ok=True)
      with open(note_path, "a", encoding="utf-8") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} guard trip: {reason}\n")

  guard = ChildGuard(args.supervisor_pid, Path(args.offroad_param), args.deadline_s, on_trip)
  guard.install()
  script = Path(script_argv[0]).resolve()
  sys.argv = [str(script), *script_argv[1:]]
  sys.path.insert(0, str(script.parent))
  code = 0
  try:
    runpy.run_path(str(script), run_name="__main__")
  except SystemExit as exc:
    code = 0 if exc.code is None else (exc.code if isinstance(exc.code, int) else 1)
  guard.check()  # a script that returned normally still may not report success after a trip condition
  return code


# --------------------------------------------------------------------------- cli


def _parse_load_pkl(spec: str) -> tuple[str, Path]:
  role, _, path = spec.partition("=")
  if not role or not path or role == "detector":
    raise argparse.ArgumentTypeError("expected ROLE=PATH with ROLE != detector")
  return role, Path(path)


def main(argv: list[str] | None = None) -> int:
  argv = list(sys.argv[1:] if argv is None else argv)
  script_argv: list[str] = []
  if "--" in argv:
    idx = argv.index("--")
    argv, script_argv = argv[:idx], argv[idx + 1 :]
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
  parser.add_argument("--allow-incomplete-roles", action="store_true",
                      help="Diagnostic run without both load generators; the result is marked incomplete and can never pass the gate")
  # child modes (internal)
  parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
  parser.add_argument("--guard-run", action="store_true", help=argparse.SUPPRESS)
  parser.add_argument("--guard-note", default="", help=argparse.SUPPRESS)
  parser.add_argument("--role", default="", help=argparse.SUPPRESS)
  parser.add_argument("--phase", default="", help=argparse.SUPPRESS)
  parser.add_argument("--result", default="", help=argparse.SUPPRESS)
  parser.add_argument("--offroad-param", default=str(OFFROAD_PARAM_PATH), help=argparse.SUPPRESS)
  parser.add_argument("--supervisor-pid", type=int, default=0, help=argparse.SUPPRESS)
  parser.add_argument("--deadline-s", type=float, default=0.0, help=argparse.SUPPRESS)
  parser.add_argument("--rate", type=float, default=0.0, help=argparse.SUPPRESS)
  parser.add_argument("--duration", type=float, default=0.0, help=argparse.SUPPRESS)
  parser.add_argument("--iters", type=int, default=0, help=argparse.SUPPRESS)
  parser.add_argument("--warmup", type=int, default=1, help=argparse.SUPPRESS)
  args = parser.parse_args(argv)

  if args.worker or args.guard_run:
    if args.supervisor_pid <= 0 or args.deadline_s <= 0:
      parser.error("child modes require --supervisor-pid and a positive --deadline-s")
    if args.guard_run:
      return guard_run_main(args, script_argv)
    return worker_main(args)
  if args.onnx is None or args.pkl is None:
    parser.error("--onnx and --pkl are required")
  cfg = BenchmarkConfig(
    onnx_path=args.onnx, pkl_path=args.pkl, work_root=args.work_root, openpilot_root=args.openpilot_root, load_pkls=dict(args.load_pkl),
    detector_fps=args.fps, standalone_iters=args.standalone_iters, phase_seconds=args.phase_seconds, allow_incomplete_roles=args.allow_incomplete_roles,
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
