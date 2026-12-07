#!/usr/bin/env python3
"""Sentinel: a tiny watchdog process that owns one workload process tree for the parked benchmark.

Standard library only (os, signal, subprocess, sys, time, json). It runs no workload code and imports
nothing heavy, so it is never blocked by the workload's imports, native calls or the GIL. The supervisor
(`on_device_benchmark.py`) starts one sentinel per child; the sentinel starts the workload in a new session
and process group and then, every POLL_S (50 ms):

- reaps exited children (it is a sub-reaper: every orphaned descendant of the workload reparents to it),
- requires its parent to still be the supervisor (and also gets SIGTERM from PR_SET_PDEATHSIG if it dies),
- requires the IsOffroad param file to read exactly b"1" (missing, unreadable, empty, partial or any other
  value counts as onroad),
- enforces the phase deadline, and
- notices a workload that exited while descendants are still alive.

On any trip it SIGKILLs the workload's process group, then every remaining descendant found by walking
/proc (processes that called setsid are still descendants by parent pid; once orphaned they reparent here),
reaps them, and only then writes the note file with the reason. Killing never waits on a write or a lock.
Worst-case reaction time: one poll period plus the param read and the kill, under 200 ms; it is measured
and recorded as `reaction_s` in the note.

Exit code: the workload's own exit code when it ended by itself and left nothing behind; otherwise one of
the EXIT_TRIP_* codes below. The note (`--note`) is written right after the workload starts (so the
supervisor can find the workload's group even if the sentinel itself is killed) and again at the end.

The token @SENTINEL_PID@ in the workload command is replaced with the sentinel's pid, so the workload's
in-process guard can watch its real parent.
"""

import json
import os
import signal
import subprocess
import sys
import time

POLL_S = 0.05
REACTION_BOUND_S = 0.2
KILL_SETTLE_S = 3.0
PR_SET_PDEATHSIG = 1
PR_SET_CHILD_SUBREAPER = 36
PID_TOKEN = "@SENTINEL_PID@"

EXIT_TRIP_OFFROAD = 3
EXIT_TRIP_SUPERVISOR = 4
EXIT_TRIP_DEADLINE = 6
EXIT_TRIP_ORPHANS = 7
EXIT_TRIP_SIGNAL = 8
EXIT_SENTINEL_SETUP = 9

_pending_signal: list[str] = []


def _prctl(option: int, arg: int) -> None:
  import ctypes

  libc = ctypes.CDLL(None, use_errno=True)
  if libc.prctl(option, arg, 0, 0, 0) != 0:
    err = ctypes.get_errno()
    raise OSError(err, f"prctl({option}) failed: {os.strerror(err)}")


def _offroad_ok(path: str) -> bool:
  try:
    with open(path, "rb") as fh:
      return fh.read() == b"1"
  except Exception:
    return False


def _descendants(root: int) -> list[int]:
  """Every live process below `root` by parent-pid chain, from /proc."""
  children: dict[int, list[int]] = {}
  for entry in os.listdir("/proc"):
    if not entry.isdigit():
      continue
    try:
      with open(f"/proc/{entry}/stat", "rb") as fh:
        stat = fh.read()
    except OSError:
      continue
    try:
      ppid = int(stat[stat.rindex(b")") + 2 :].split()[1])
    except (ValueError, IndexError):
      continue
    children.setdefault(ppid, []).append(int(entry))
  out: list[int] = []
  stack = [root]
  while stack:
    kids = children.get(stack.pop(), [])
    out.extend(kids)
    stack.extend(kids)
  return out


def _reap(exit_codes: dict[int, int]) -> None:
  while True:
    try:
      pid, status = os.waitpid(-1, os.WNOHANG)
    except ChildProcessError:
      return
    if pid == 0:
      return
    exit_codes[pid] = os.waitstatus_to_exitcode(status)


def _kill_tree(workload_pid: int, exit_codes: dict[int, int]) -> tuple[list[int], list[int]]:
  """SIGKILL the workload's group, then every remaining descendant, reaping as we go. Returns (killed, remaining)."""
  killed: set[int] = set()
  try:
    os.killpg(workload_pid, signal.SIGKILL)
    killed.add(workload_pid)
  except ProcessLookupError:
    pass
  quiet = 0
  deadline = time.monotonic() + KILL_SETTLE_S
  while time.monotonic() < deadline:
    _reap(exit_codes)
    desc = _descendants(os.getpid())
    for pid in desc:
      try:
        os.kill(pid, signal.SIGKILL)
        killed.add(pid)
      except ProcessLookupError:
        pass
    if desc:
      quiet = 0
    else:
      quiet += 1
      if quiet >= 2:
        break
    time.sleep(0.01)
  _reap(exit_codes)
  return sorted(killed), _descendants(os.getpid())


def _write_note(path: str, note: dict) -> None:
  try:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
      json.dump(note, fh, indent=1)
    os.replace(tmp, path)
  except OSError:
    pass


def _on_signal(signum: int, _frame) -> None:
  _pending_signal.append(signal.Signals(signum).name)


def main(argv: list[str]) -> int:
  if "--" not in argv:
    print("usage: parked_sentinel.py --supervisor-pid N --offroad-param PATH --deadline-s S --note PATH [--poll-s S] -- CMD...", file=sys.stderr)
    return EXIT_SENTINEL_SETUP
  idx = argv.index("--")
  opts, cmd = argv[:idx], argv[idx + 1 :]
  args: dict[str, str] = {}
  for i in range(0, len(opts) - 1, 2):
    args[opts[i]] = opts[i + 1]
  try:
    supervisor_pid = int(args["--supervisor-pid"])
    offroad_param = args["--offroad-param"]
    deadline_s = float(args["--deadline-s"])
    note_path = args["--note"]
    poll_s = float(args.get("--poll-s", str(POLL_S)))
  except (KeyError, ValueError) as exc:
    print(f"sentinel: bad arguments: {exc}", file=sys.stderr)
    return EXIT_SENTINEL_SETUP
  if not cmd or supervisor_pid <= 0 or not (0 < deadline_s < float("inf")) or not (0 < poll_s <= REACTION_BOUND_S / 2):
    print("sentinel: need a command, a positive supervisor pid, a finite positive deadline and a poll interval <= 100 ms", file=sys.stderr)
    return EXIT_SENTINEL_SETUP

  t0 = time.monotonic()
  note: dict = {
    "sentinel_pid": os.getpid(), "supervisor_pid": supervisor_pid, "poll_s": poll_s, "deadline_s": deadline_s, "tripped": False, "reason": None,
    "workload_pid": None, "workload_exit_code": None, "killed": [], "remaining": [], "reaction_s": None, "elapsed_s": None,
  }
  # Lifetime protection first, before anything else can block.
  try:
    _prctl(PR_SET_CHILD_SUBREAPER, 1)
    _prctl(PR_SET_PDEATHSIG, int(signal.SIGTERM))
  except OSError as exc:
    print(f"sentinel: {exc}", file=sys.stderr)
    return EXIT_SENTINEL_SETUP
  for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(sig, _on_signal)
  if os.getppid() != supervisor_pid:  # the supervisor died between fork and prctl
    note.update(tripped=True, reason="supervisor was already gone when the sentinel started", elapsed_s=0.0)
    _write_note(note_path, note)
    return EXIT_TRIP_SUPERVISOR
  if not _offroad_ok(offroad_param):
    note.update(tripped=True, reason="IsOffroad was not exactly b'1' when the sentinel started", elapsed_s=0.0)
    _write_note(note_path, note)
    return EXIT_TRIP_OFFROAD

  cmd = [str(os.getpid()) if a == PID_TOKEN else a.replace(PID_TOKEN, str(os.getpid())) for a in cmd]
  try:
    proc = subprocess.Popen(cmd, start_new_session=True, stdin=subprocess.DEVNULL)
  except OSError as exc:
    note.update(tripped=True, reason=f"could not start the workload: {exc}", elapsed_s=round(time.monotonic() - t0, 4))
    _write_note(note_path, note)
    return EXIT_SENTINEL_SETUP
  note["workload_pid"] = proc.pid
  _write_note(note_path, note)

  exit_codes: dict[int, int] = {}
  reason: str | None = None
  code = 0
  t_detect = 0.0
  while True:
    _reap(exit_codes)
    if _pending_signal:
      reason, code = f"signal {_pending_signal[0]} (supervisor stop request or supervisor death)", EXIT_TRIP_SIGNAL
    elif os.getppid() != supervisor_pid:
      reason, code = f"supervisor disappeared (ppid {os.getppid()} != {supervisor_pid})", EXIT_TRIP_SUPERVISOR
    elif not _offroad_ok(offroad_param):
      reason, code = "IsOffroad is not exactly b'1' (missing, unreadable or changed): treated as onroad", EXIT_TRIP_OFFROAD
    elif time.monotonic() - t0 > deadline_s:
      reason, code = f"deadline of {deadline_s:.1f} s exceeded", EXIT_TRIP_DEADLINE
    elif proc.pid in exit_codes:
      leftovers = _descendants(os.getpid())
      if leftovers:
        reason, code = f"workload exited but {len(leftovers)} descendant process(es) were still running", EXIT_TRIP_ORPHANS
      else:
        note.update(workload_exit_code=exit_codes[proc.pid], elapsed_s=round(time.monotonic() - t0, 4))
        _write_note(note_path, note)
        return exit_codes[proc.pid]
    if reason is not None:
      t_detect = time.monotonic()
      break
    time.sleep(poll_s)

  killed, remaining = _kill_tree(proc.pid, exit_codes)
  reaction = round(time.monotonic() - t_detect, 4)
  note.update(
    tripped=True, reason=reason, workload_exit_code=exit_codes.get(proc.pid), killed=killed, remaining=remaining, reaction_s=reaction,
    elapsed_s=round(time.monotonic() - t0, 4),
  )
  _write_note(note_path, note)
  return code


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
