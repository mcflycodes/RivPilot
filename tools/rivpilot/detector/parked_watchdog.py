#!/usr/bin/env python3
"""Parked watchdog: a transient systemd user unit whose only job is to stop the benchmark's workload units.

Standard library only (os, signal, subprocess, sys, time, json). It runs no workload code and imports nothing heavy,
so it is never blocked by a workload's imports, native calls or GIL. The supervisor (`on_device_benchmark.py`) starts
it as its own transient unit (`rivpilot-watchdog-<run>`) before any workload unit, and every workload runs as a
transient unit `rivpilot-bench-<run>-<name>` that systemd owns (KillMode=control-group, RuntimeMaxSec=<deadline>).
Every POLL_S (50 ms) this process:

- requires the supervisor to be alive (pid present with the recorded start time; a reused pid does not count),
- requires the IsOffroad param file to read exactly b"1" (missing, unreadable, empty, partial or any other value
  counts as onroad), and
- exits cleanly (code 0) once the supervisor has written the stop file.

On any trip it asks systemd to kill every workload unit (`systemctl --user kill --signal=SIGKILL <glob>` then
`systemctl --user stop <glob>`), repeating until `list-units` shows none of them active or KILL_SETTLE_S has passed.
Because systemd kills the unit's whole cgroup, a helper that called setsid, forked or double-forked dies too, whatever
happened to the supervisor or to this process. Only after the kill does it record what it did, and every file it
writes (the ready file at start, the note at the end) is written by a short-lived forked child that this process never
waits on: a blocked write can delay a diagnostic, never the monitoring loop or the kill.

`cleanup_after_detection_s` in the note is the time from noticing the trip to systemd reporting no active workload
unit; detection itself can lag the real event by up to one poll period plus scheduling delay, which this process
cannot measure. Exit code: 0 stop requested, 3 offroad, 4 supervisor gone, 9 setup refused.
"""

import json
import os
import signal
import subprocess
import sys
import time

POLL_S = 0.05
MAX_POLL_S = 0.1
KILL_SETTLE_S = 5.0  # bounds the retry loop between rounds, not the systemctl calls themselves: each can take up to SYSTEMCTL_TIMEOUT_S
SYSTEMCTL_TIMEOUT_S = 10.0  # worst case for one kill round (list, kill, stop, list) with a stalled manager is four timeouts, about 40 s
LIVE_STATES = ("active", "activating", "deactivating", "reloading")

EXIT_STOPPED = 0
EXIT_TRIP_OFFROAD = 3
EXIT_TRIP_SUPERVISOR = 4
EXIT_SETUP = 9

_pending_signal: list[str] = []


def _offroad_ok(path: str) -> bool:
  try:
    with open(path, "rb") as fh:
      return fh.read() == b"1"
  except Exception:
    # Trip immediately: logging here could block the kill. The watchdog records the trip afterwards.
    return False


def proc_start_time(pid: int) -> str | None:
  """The kernel start time of `pid` (field 22 of /proc/<pid>/stat), or None when the pid does not exist."""
  try:
    with open(f"/proc/{pid}/stat", "rb") as fh:
      stat = fh.read()
    fields = stat[stat.rindex(b")") + 2 :].split()
    if fields[0] in (b"Z", b"X"):
      return None
    return fields[19].decode()
  except (OSError, ValueError, IndexError):
    return None


def _supervisor_alive(pid: int, start_time: str) -> bool:
  return proc_start_time(pid) == start_time


def _write_in_child(path: str, data: dict) -> None:
  """Write `data` to `path` (tmp + rename) from a forked child; the caller never waits for it."""
  try:
    pid = os.fork()
  except OSError:
    return
  if pid != 0:
    return
  try:
    devnull = os.open(os.devnull, os.O_RDWR)  # the child must not hold the unit's stdout/stderr open while it blocks
    for fd in (0, 1, 2):
      os.dup2(devnull, fd)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
      json.dump(data, fh, indent=1)
    os.replace(tmp, path)
  finally:
    os._exit(0)


def _reap() -> None:
  while True:
    try:
      pid, _ = os.waitpid(-1, os.WNOHANG)
    except ChildProcessError:
      return
    if pid == 0:
      return


def _systemctl(systemctl: str, *args: str) -> tuple[int, str]:
  try:
    done = subprocess.run([systemctl, "--user", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=SYSTEMCTL_TIMEOUT_S, check=False)
  except (OSError, subprocess.TimeoutExpired) as exc:
    return 127, f"{type(exc).__name__}: {exc}"
  return done.returncode, (done.stdout + done.stderr).strip()


def live_units(systemctl: str, glob: str) -> list[str]:
  """Names of the units matching `glob` that systemd still reports as live (active, activating, deactivating)."""
  code, out = _systemctl(systemctl, "list-units", "--plain", "--no-legend", "--all", glob)
  if code != 0:
    return [f"list-units failed: {out}"]
  live: list[str] = []
  for line in out.splitlines():
    fields = line.split()
    if len(fields) >= 3 and fields[2] in LIVE_STATES:
      live.append(fields[0])
  return live


def kill_units(systemctl: str, glob: str) -> tuple[list[str], list[dict]]:
  """SIGKILL and stop every unit matching `glob` until none is live or KILL_SETTLE_S passes. Returns (still live, actions)."""
  actions: list[dict] = []
  deadline = time.monotonic() + KILL_SETTLE_S
  remaining = live_units(systemctl, glob)
  while True:
    for verb in (("kill", "--signal=SIGKILL"), ("stop",)):
      code, out = _systemctl(systemctl, *verb, glob)
      actions.append({"cmd": [*verb, glob], "rc": code, "out": out[:500]})
    remaining = live_units(systemctl, glob)
    if not remaining or time.monotonic() > deadline:
      return remaining, actions
    time.sleep(0.05)


def _on_signal(signum: int, _frame) -> None:
  _pending_signal.append(signal.Signals(signum).name)


def main(argv: list[str]) -> int:
  args: dict[str, str] = {}
  for i in range(0, len(argv) - 1, 2):
    args[argv[i]] = argv[i + 1]
  try:
    supervisor_pid = int(args["--supervisor-pid"])
    supervisor_start = args["--supervisor-start"]
    offroad_param = args["--offroad-param"]
    unit_glob = args["--unit-glob"]
    systemctl = args["--systemctl"]
    ready_path = args["--ready"]
    note_path = args["--note"]
    stop_path = args["--stop-file"]
    poll_s = float(args.get("--poll-s", str(POLL_S)))
  except (KeyError, ValueError) as exc:
    print(f"watchdog: bad arguments: {exc}", file=sys.stderr)
    return EXIT_SETUP
  if supervisor_pid <= 0 or not supervisor_start or not (0 < poll_s <= MAX_POLL_S) or "*" not in unit_glob:
    print("watchdog: need a positive supervisor pid with its start time, a poll interval <= 100 ms and a unit glob", file=sys.stderr)
    return EXIT_SETUP
  for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(sig, _on_signal)

  t0 = time.monotonic()
  note: dict = {
    "watchdog_pid": os.getpid(), "supervisor_pid": supervisor_pid, "unit_glob": unit_glob, "poll_s": poll_s, "tripped": False, "reason": None,
    "exit_code": None, "units_live_after_kill": [], "kill_actions": [], "cleanup_after_detection_s": None, "elapsed_s": None,
  }
  if not _supervisor_alive(supervisor_pid, supervisor_start):
    print("watchdog: the supervisor is already gone", file=sys.stderr)
    return EXIT_TRIP_SUPERVISOR
  if not _offroad_ok(offroad_param):
    print("watchdog: IsOffroad is not exactly b'1'", file=sys.stderr)
    return EXIT_TRIP_OFFROAD
  # Monitoring starts now; the ready file is only a diagnostic for the supervisor's handshake and is written by a child.
  _write_in_child(ready_path, {"watchdog_pid": os.getpid(), "t_ready": time.monotonic()})

  reason: str | None = None
  code = EXIT_STOPPED
  while True:
    _reap()
    if _pending_signal:
      reason, code = f"signal {_pending_signal[0]}", EXIT_TRIP_SUPERVISOR
    elif os.path.exists(stop_path):
      note.update(reason="stop requested by the supervisor", exit_code=EXIT_STOPPED, elapsed_s=round(time.monotonic() - t0, 4))
      _write_in_child(note_path, note)
      return EXIT_STOPPED
    elif not _supervisor_alive(supervisor_pid, supervisor_start):
      reason, code = f"supervisor pid {supervisor_pid} is gone", EXIT_TRIP_SUPERVISOR
    elif not _offroad_ok(offroad_param):
      reason, code = "IsOffroad is not exactly b'1' (missing, unreadable or changed): treated as onroad", EXIT_TRIP_OFFROAD
    if reason is not None:
      break
    time.sleep(poll_s)

  t_detect = time.monotonic()
  remaining, actions = kill_units(systemctl, unit_glob)
  note.update(
    tripped=True, reason=reason, exit_code=code, units_live_after_kill=remaining, kill_actions=actions,
    cleanup_after_detection_s=round(time.monotonic() - t_detect, 4), elapsed_s=round(time.monotonic() - t0, 4),
  )
  _write_in_child(note_path, note)
  return code


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
