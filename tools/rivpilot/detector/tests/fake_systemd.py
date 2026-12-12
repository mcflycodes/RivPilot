#!/usr/bin/env python3
"""A stand-in for `systemd-run --user` and `systemctl --user` with the semantics the benchmark relies on (tests only).

Invoked as `fake_systemd.py systemd-run ...` or `fake_systemd.py systemctl ...` through two wrapper scripts that also set
FAKE_SYSTEMD_STATE (the state directory). What it imitates:

- `systemd-run --user [--wait] [--quiet] [--collect] --unit=U [--working-directory=D] [-p K=V ...] -- CMD...`: starts CMD
  in a new session as unit U. Membership ("the unit's cgroup") is tracked through an environment marker
  FAKE_SYSTEMD_UNIT=U that every descendant inherits, like a cgroup does; because the benchmark runs every unit as
  `/usr/bin/env -i K=V ... CMD`, the marker is inserted right after `-i` (the real cgroup survives `env -i`; the marker
  must too). With --wait the exit status is the main process's (1 when it was killed or timed out), like systemd-run.
- RuntimeMaxSec=Ns: the unit is killed when it passes (Result=timeout). KillMode=control-group: when the main process
  exits, every remaining member is killed. StandardOutput/StandardError=append:PATH are honoured.
- `systemctl --user show -p A,B,... U`, `kill --signal=SIGKILL U|GLOB`, `stop U|GLOB`, `reset-failed U|GLOB`,
  `list-units --plain --no-legend [--all] GLOB` and `is-system-running` (prints `running`).
- The "cgroup" of unit U is `<state>/cgroup/<U>` with a `cgroup.procs` file regenerated from the marker scan on every
  `show`; it is removed once the unit is inactive, as systemd removes a stopped unit's cgroup.

Fault knobs (environment of the systemd-run call): FAKE_SYSTEMD_RUN_FAIL=1 makes systemd-run fail at once (rc 1).
"""

import fcntl
import fnmatch
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager

MARKER = "FAKE_SYSTEMD_UNIT"
LIVE = ("active", "activating", "deactivating")


def state_dir() -> str:
  d = os.environ["FAKE_SYSTEMD_STATE"]
  os.makedirs(os.path.join(d, "units"), exist_ok=True)
  os.makedirs(os.path.join(d, "cgroup"), exist_ok=True)
  with open(os.path.join(d, "cgroup", "cgroup.controllers"), "w") as fh:
    fh.write("memory pids\n")
  return d


def unit_path(unit: str) -> str:
  return os.path.join(state_dir(), "units", unit + ".json")


def cgroup_dir(unit: str) -> str:
  return os.path.join(state_dir(), "cgroup", unit)


def load(unit: str) -> dict | None:
  try:
    with open(unit_path(unit)) as fh:
      return json.load(fh)
  except (OSError, ValueError):
    return None


def save(unit: str, data: dict) -> None:
  tmp = unit_path(unit) + ".tmp"
  with open(tmp, "w") as fh:
    json.dump(data, fh)
  os.replace(tmp, unit_path(unit))


@contextmanager
def lock_unit_state(unit: str) -> Generator[None]:
  # Lock a separate file because save() replaces the unit record's inode.
  with open(unit_path(unit) + ".lock", "a") as lock:
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    yield


def members(unit: str) -> list[int]:
  """Every live process carrying the unit's marker in its environment (what the unit's cgroup would hold)."""
  want = f"{MARKER}={unit}".encode()
  out: list[int] = []
  for entry in os.listdir("/proc"):
    if not entry.isdigit():
      continue
    try:
      with open(f"/proc/{entry}/environ", "rb") as fh:
        env = fh.read()
      with open(f"/proc/{entry}/stat", "rb") as fh:
        st = fh.read()
    except OSError:
      continue
    if st[st.rindex(b")") + 2 :].split()[0] in (b"Z", b"X"):
      continue
    if want in env.split(b"\0"):
      out.append(int(entry))
  return out


def _remove_cgroup(d: str) -> None:
  try:
    for name in os.listdir(d):
      os.unlink(os.path.join(d, name))
    os.rmdir(d)
  except OSError:
    pass


def refresh_cgroup(unit: str) -> None:
  """Regenerate <cgroup>/cgroup.procs from the marker scan, atomically, and only while the unit is still live (checked again
  after the scan, so a `show` that overlaps the unit's end cannot leave a stale file behind); otherwise remove the cgroup."""
  d = cgroup_dir(unit)
  data = load(unit)
  if data is None or data.get("ActiveState") not in LIVE:
    _remove_cgroup(d)
    return
  procs = "".join(f"{p}\n" for p in members(unit))
  data = load(unit)
  if data is None or data.get("ActiveState") not in LIVE:
    _remove_cgroup(d)
    return
  os.makedirs(d, exist_ok=True)
  tmp = os.path.join(d, f".procs-{os.getpid()}")
  with open(tmp, "w") as fh:
    fh.write(procs)
  try:
    os.replace(tmp, os.path.join(d, "cgroup.procs"))
  except OSError:  # the directory went away under us: the unit ended
    pass


def signal_members(unit: str, sig: int) -> None:
  for pid in members(unit):
    try:
      os.kill(pid, sig)
    except ProcessLookupError:
      pass


def matching(pattern: str) -> list[str]:
  units_dir = os.path.join(state_dir(), "units")
  names = [n[:-5] for n in os.listdir(units_dir) if n.endswith(".json")]
  if not pattern.endswith(".service") and "*" not in pattern:
    pattern += ".service"
  return sorted(n for n in names if fnmatch.fnmatchcase(n, pattern) or fnmatch.fnmatchcase(n, pattern + ".service"))


def finalize(unit: str, result: str, rc: int | None, code: str) -> None:
  with lock_unit_state(unit):
    data = load(unit) or {}
    data.update(ActiveState="inactive" if result == "success" else "failed", SubState="dead" if result == "success" else "failed", Result=result,
                ExecMainStatus=str(rc if rc is not None else 0), ExecMainCode=code, ControlGroup="", MainPID="0")
    save(unit, data)
  refresh_cgroup(unit)


def monitor(unit: str, cmd: list[str], props: dict[str, str], cwd: str | None, collect: bool = False) -> int:
  env = dict(os.environ)
  env.pop("FAKE_SYSTEMD_RUN_FAIL", None)
  if cmd[:2] == ["/usr/bin/env", "-i"]:
    cmd = cmd[:2] + [f"{MARKER}={unit}"] + cmd[2:]
  else:
    env[MARKER] = unit
  out_spec = props.get("StandardOutput", "")
  stdout = open(out_spec[len("append:"):], "ab") if out_spec.startswith("append:") else subprocess.DEVNULL
  runtime_max = float(props.get("RuntimeMaxSec", "0").rstrip("s") or 0)
  proc = subprocess.Popen(cmd, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT, start_new_session=True)
  save(unit, {"unit": unit, "LoadState": "loaded", "ActiveState": "active", "SubState": "running", "ControlGroup": f"/{unit}", "MainPID": str(proc.pid),
              "Result": "success", "ExecMainStatus": "0", "ExecMainCode": "0", "monitor_pid": os.getpid(), "started": time.monotonic()})
  refresh_cgroup(unit)
  t0 = time.monotonic()
  result = "success"
  while proc.poll() is None:
    if runtime_max and time.monotonic() - t0 > runtime_max:
      result = "timeout"
      signal_members(unit, signal.SIGKILL)
      proc.kill()
      break
    data = load(unit)
    if data is None or data.get("ActiveState") not in LIVE:  # stopped from the outside (systemctl stop)
      proc.kill()
      result = "signal"
      break
    time.sleep(0.02)
  rc = proc.wait()
  signal_members(unit, signal.SIGKILL)  # KillMode=control-group: nothing in the cgroup outlives the main process
  deadline = time.monotonic() + 3.0
  while members(unit) and time.monotonic() < deadline:
    time.sleep(0.02)
  if result == "success" and rc != 0:
    result = "signal" if rc < 0 else "exit-code"
  finalize(unit, result, abs(rc), "killed" if rc < 0 else "exited")
  if collect:  # --collect: the unit is unloaded as soon as it is done, whatever its result
    os.unlink(unit_path(unit))
  return rc if rc >= 0 else 1


def systemd_run(argv: list[str]) -> int:
  if os.environ.get("FAKE_SYSTEMD_RUN_FAIL"):
    print("Failed to start transient service unit: fake failure", file=sys.stderr)
    return 1
  props: dict[str, str] = {}
  unit = ""
  cwd = None
  wait = False
  collect = False
  i = 0
  while i < len(argv):
    a = argv[i]
    if a == "--":
      i += 1
      break
    if a == "-p":
      k, _, v = argv[i + 1].partition("=")
      props[k] = v
      i += 2
      continue
    if a.startswith("--unit="):
      unit = a[len("--unit="):]
    elif a.startswith("--working-directory="):
      cwd = a[len("--working-directory="):]
    elif a == "--wait":
      wait = True
    elif a == "--collect":
      collect = True
    elif a.startswith("--property="):
      k, _, v = a[len("--property="):].partition("=")
      props[k] = v
    i += 1
  cmd = argv[i:]
  if not unit or not cmd:
    print("fake systemd-run: need --unit and a command", file=sys.stderr)
    return 1
  if not unit.endswith(".service"):
    unit += ".service"
  if load(unit) is not None and (load(unit) or {}).get("ActiveState") in LIVE:
    print(f"Failed to start transient service unit: Unit {unit} already exists.", file=sys.stderr)
    return 1
  if wait:
    return monitor(unit, cmd, props, cwd, collect)
  if os.fork() == 0:  # detach the monitor
    os.setsid()
    sys.exit(monitor(unit, cmd, props, cwd, collect))
  return 0


def systemctl(argv: list[str]) -> int:
  args = [a for a in argv if a != "--user"]
  if not args:
    return 1
  verb, rest = args[0], args[1:]
  if verb == "is-system-running":
    print("running")
    return 0
  if verb == "show":
    props: list[str] = []
    units: list[str] = []
    i = 0
    while i < len(rest):
      if rest[i] == "-p":
        props += rest[i + 1].split(",")
        i += 2
      elif rest[i].startswith("-p"):
        props += rest[i][2:].split(",")
        i += 1
      else:
        units.append(rest[i])
        i += 1
    unit = units[0] if units else ""
    if not unit.endswith(".service"):
      unit += ".service"
    data = load(unit)
    if data is None:
      data = {"LoadState": "not-found", "ActiveState": "inactive", "SubState": "dead", "ControlGroup": "", "MainPID": "0", "Result": "success",
              "ExecMainStatus": "0", "ExecMainCode": "0"}
    else:
      refresh_cgroup(unit)
    for p in props:
      print(f"{p}={data.get(p, '')}")
    return 0
  if verb == "kill":
    patterns = [a for a in rest if not a.startswith("-")]
    sig = signal.SIGTERM
    for a in rest:
      if a.startswith("--signal="):
        sig = getattr(signal, a[len("--signal="):])
    for pattern in patterns:
      for unit in matching(pattern):
        signal_members(unit, sig)
    return 0
  if verb == "stop":
    for pattern in rest:
      for unit in matching(pattern):
        with lock_unit_state(unit):
          data = load(unit)
          if data is None or data.get("ActiveState") not in LIVE:
            continue
          data["ActiveState"] = "deactivating"
          save(unit, data)
        signal_members(unit, signal.SIGKILL)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
          data = load(unit) or {}
          if data.get("ActiveState") not in LIVE:
            break
          monitor_alive = os.path.exists(f"/proc/{data.get('monitor_pid', 0)}")
          if not monitor_alive and not members(unit):
            finalize(unit, "signal", 9, "killed")
            break
          time.sleep(0.02)
    return 0
  if verb == "reset-failed":
    for pattern in rest:
      for unit in matching(pattern):
        data = load(unit)
        if data is not None and data.get("ActiveState") not in LIVE:
          os.unlink(unit_path(unit))
          refresh_cgroup(unit)
    return 0
  if verb == "list-units":
    show_all = "--all" in rest
    patterns = [a for a in rest if not a.startswith("-")]
    for pattern in patterns or ["*"]:
      for unit in matching(pattern):
        data = load(unit) or {}
        if data.get("ActiveState") in LIVE or data.get("ActiveState") == "failed" or show_all:
          print(f"{unit} loaded {data.get('ActiveState')} {data.get('SubState')} fake")
    return 0
  print(f"fake systemctl: unsupported {verb}", file=sys.stderr)
  return 1


if __name__ == "__main__":
  tool, rest = sys.argv[1], sys.argv[2:]
  sys.exit(systemd_run(rest) if tool == "systemd-run" else systemctl(rest))
