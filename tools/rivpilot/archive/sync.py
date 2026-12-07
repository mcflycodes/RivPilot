#!/usr/bin/env python3
import argparse
import fcntl
import os
import shlex
import signal
import subprocess
import tempfile
import time
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from common import CAMERAS, DEFAULT_ARCHIVE, DEVICE_ROOT, LOGS, REFERENCES, SEGMENT

SSH_OPTIONS = (
  "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=1",
  "-o", "ControlMaster=auto", "-o", "ControlPersist=15s", "-o", "ControlPath=control-%n",
)
DEFERRED = 2
PAUSED = 75
SSH_UNREACHABLE = 255
SETTLE_SECONDS = 60
RELAY = "comma-relay"


def offroad_check(params: str = "/data/params/d") -> str:
  return f"""
params={shlex.quote(params)}
[ "$(cat "$params/IsOnroad" 2>/dev/null)" != 1 ] || exit {PAUSED}
[ "$(cat "$params/IsOffroad" 2>/dev/null)" = 1 ] || exit {PAUSED}
"""


@dataclass(frozen=True)
class Device:
  host: str
  scratch: Path

  def ssh(self, command: str) -> list[str]:
    return ["ssh", *SSH_OPTIONS, self.host, offroad_check() + command]

  def control(self, operation: str) -> int:
    try:
      return subprocess.run(
        ["ssh", *SSH_OPTIONS, "-O", operation, self.host], cwd=self.scratch, timeout=2,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
      ).returncode
    except subprocess.TimeoutExpired:
      return SSH_UNREACHABLE

  def status(self) -> int:
    timeout = 2 if self.control("check") == 0 else 8
    try:
      return subprocess.run(self.ssh("exit 0"), cwd=self.scratch, timeout=timeout, stderr=subprocess.DEVNULL, check=False).returncode
    except subprocess.TimeoutExpired:
      return SSH_UNREACHABLE

  def reachable(self) -> bool:
    for attempt in range(3):
      if self.status() != SSH_UNREACHABLE:
        return True
      if attempt < 2:
        time.sleep(1)
    return False

  def wait_offroad(self) -> None:
    while self.status() != 0:
      print(f"{self.host}: waiting for confirmed offroad status", flush=True)
      time.sleep(15)

  def close(self) -> None:
    self.control("exit")


@dataclass(frozen=True)
class RemoteFile:
  name: str
  size: int
  mtime: int

  def matches(self, local: Path) -> bool:
    try:
      info = local.stat()
    except FileNotFoundError:
      return False
    # Rsync's default quick check compares whole-second timestamps.
    return local.is_file() and info.st_size == self.size and info.st_mtime_ns // 1_000_000_000 == self.mtime


def run_transfer(device: Device, command: list[str], stdin: BinaryIO | int = subprocess.DEVNULL) -> int:
  failures = 0
  with subprocess.Popen(command, stdin=stdin, cwd=device.scratch, start_new_session=True) as proc:
    try:
      while True:
        try:
          return proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
          status = device.status()
          failures = failures + 1 if status else 0
          # A device veto takes precedence over tolerating a transient SSH failure.
          if status == PAUSED or failures >= 2:
            return PAUSED
    finally:
      if proc.poll() is None:
        # Stop the transport and its SSH client together.
        with suppress(ProcessLookupError):
          os.killpg(proc.pid, signal.SIGTERM)
        try:
          proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
          with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
          proc.wait()


def rsync_command(device: Device, destination: Path) -> list[str]:
  remote_path = "sh -c " + shlex.quote(offroad_check() + 'exec rsync "$@"') + " sh"
  return [
    "rsync", "-rt", "--partial", "--partial-dir=.rsync-partial",
    "--from0", "--files-from=-", "--info=stats1", "-e", shlex.join(["ssh", *SSH_OPTIONS]),
    "--rsync-path", remote_path, f"{device.host}:{DEVICE_ROOT}/", f"{destination}/",
  ]


def rsync_route(device: Device, destination: Path, files: list[RemoteFile]) -> int:
  with tempfile.TemporaryFile(dir=device.scratch) as file_list:
    file_list.write(("\0".join(file.name for file in files) + "\0").encode())
    file_list.seek(0)
    return run_transfer(device, rsync_command(device, destination), file_list)


def scp_command(device: Device, name: str, partial: Path) -> list[str]:
  return ["scp", "-pq", *SSH_OPTIONS, f"{device.host}:{DEVICE_ROOT}/{name}", str(partial)]


def scp_route(device: Device, destination: Path, files: list[RemoteFile]) -> int:
  for file in files:
    target = destination / file.name
    if file.matches(target):
      continue
    if device.status() != 0:
      return PAUSED
    partial = target.parent / ".scp-partial" / target.name
    partial.parent.mkdir(parents=True, exist_ok=True)
    result = run_transfer(device, scp_command(device, file.name, partial))
    if result:
      return result
    if not file.matches(partial):
      print(f"{file.name}: source metadata changed during copy; rerun to refresh", flush=True)
      return 1
    partial.replace(target)
  return 0


def inventory(device: Device, logs_only: bool = False) -> tuple[dict[str, list[RemoteFile]], int]:
  command = f"cd {DEVICE_ROOT} && date +%s && find . -mindepth 2 -maxdepth 2 -type f -printf '%s %T@ %P\\0'"
  result = subprocess.run(device.ssh(command), cwd=device.scratch, capture_output=True, check=True, timeout=15)
  clock, _, records = result.stdout.decode().partition("\n")
  settled_before = int(clock) - SETTLE_SECONDS
  routes: dict[str, list[RemoteFile]] = defaultdict(list)
  deferred = 0
  names = LOGS if logs_only else LOGS | CAMERAS
  for record in filter(None, records.split("\0")):
    size, timestamp, name = record.split(" ", 2)
    segment_dir, _, filename = name.partition("/")
    match = SEGMENT.fullmatch(segment_dir)
    if match and filename in names:
      files = routes[match[1]]
      mtime = int(timestamp.split(".")[0])
      if mtime < settled_before:
        files.append(RemoteFile(name, int(size), mtime))
      else:
        deferred += 1
  return routes, deferred


def read_inventory(device: Device, logs_only: bool = False) -> tuple[dict[str, list[RemoteFile]], int]:
  while True:
    device.wait_offroad()
    try:
      return inventory(device, logs_only)
    except subprocess.TimeoutExpired:
      print(f"{device.host}: inventory timed out; waiting to retry", flush=True)
    except subprocess.CalledProcessError as exc:
      if exc.returncode not in (PAUSED, SSH_UNREACHABLE):
        raise
      print(f"{device.host}: inventory interrupted; waiting to retry", flush=True)
    time.sleep(2)


def sync(device: Device, destination: Path, logs_only: bool) -> int:
  updated = refetched = 0
  incomplete: set[str] = set()
  while True:
    try:
      routes, deferred = read_inventory(device, logs_only)
    except (subprocess.CalledProcessError, ValueError) as exc:
      print(f"{device.host}: could not read device inventory ({exc.__class__.__name__})", flush=True)
      return 1
    refs = [route for route in REFERENCES if route in routes]
    others = sorted(set(routes) - set(refs))
    print(f"Device routes ({len(routes)}): {', '.join(sorted(routes))}", flush=True)
    print(f"Reference routes absent: {', '.join(sorted(REFERENCES.keys() - routes.keys())) or 'none'}", flush=True)
    print(f"Files deferred until settled: {deferred}", flush=True)

    try:
      transport = subprocess.run(
        device.ssh("command -v rsync"), cwd=device.scratch, timeout=8, stdout=subprocess.DEVNULL, check=False,
      ).returncode
    except subprocess.TimeoutExpired:
      continue
    if transport in (PAUSED, SSH_UNREACHABLE):
      continue
    if transport not in (0, 1):
      print(f"{device.host}: could not check for rsync (status {transport})", flush=True)
      return 1
    copy = rsync_route if transport == 0 else scp_route
    phases = [("reference logs", refs, LOGS)]
    if not logs_only:
      phases.append(("reference forward cameras", refs, {"fcamera.hevc"}))
    phases.append(("other logs", others, LOGS))
    if not logs_only:
      phases.append(("remaining cameras", refs + others, CAMERAS))

    interrupted = False
    for phase, ordered_routes, names in phases:
      print(f"Phase: {phase}", flush=True)
      for route in ordered_routes:
        files = sorted(
          (file for file in routes[route] if file.name.split("/")[1] in names and not file.matches(destination / file.name)),
          key=lambda file: file.name,
        )
        if not files:
          continue
        if device.status() != 0:
          interrupted = True
          break
        existing = {file.name for file in files if (destination / file.name).is_file()}
        print(f"{route}: {len(files)} files ({len(existing)} existing files need refresh)", flush=True)
        result = copy(device, destination, files)
        completed = {file.name for file in files if file.matches(destination / file.name)}
        updated += len(completed)
        refetched += len(completed & existing)
        incomplete.difference_update(completed)
        if result in (PAUSED, SSH_UNREACHABLE) or (result and device.status() != 0):
          interrupted = True
          break
        if result or len(completed) != len(files):
          incomplete.update(file.name for file in files if file.name not in completed)
          print(f"{route}: incomplete transfer (status {result}); rerun to refresh remaining files", flush=True)
      if interrupted:
        break
    if not interrupted:
      print(f"Reconciliation: {updated - refetched} new, {refetched} re-fetched, {len(incomplete)} incomplete, {deferred} deferred", flush=True)
      if deferred:
        print(f"rerun in >={SETTLE_SECONDS} s to collect {deferred} deferred files", flush=True)
      if incomplete:
        return 1
      return DEFERRED if deferred else 0
    print(f"{device.host}: copy paused; refreshing inventory before resuming", flush=True)


def main() -> int:
  parser = argparse.ArgumentParser(description="Archive openpilot drive data over SSH while offroad.")
  parser.add_argument("--host", choices=["comma", RELAY], help="Default: comma")
  parser.add_argument("--allow-relay", action="store_true", help="Use the logs-only relay if local SSH is unavailable at startup")
  parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
  parser.add_argument("--scratch", type=Path, default=DEFAULT_ARCHIVE.parent / "scratchpad", help="Parent directory for SSH control sockets")
  parser.add_argument("--logs-only", action="store_true")
  args = parser.parse_args()
  destination = args.archive.resolve() / "realdata"
  destination.mkdir(parents=True, exist_ok=True)
  args.scratch.mkdir(parents=True, exist_ok=True)
  with (args.archive / ".sync.lock").open("a") as lock:
    try:
      fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
      parser.error(f"An archive sync is already running for {args.archive}")
    # Use a relative control socket name to fit the Unix socket path limit.
    with tempfile.TemporaryDirectory(prefix="archive-ssh-", dir=args.scratch) as scratch:
      device = Device(args.host or "comma", Path(scratch))
      if args.host is None and args.allow_relay and not device.reachable():
        device = Device(RELAY, Path(scratch))
      try:
        return sync(device, destination, args.logs_only or device.host == RELAY)
      finally:
        device.close()


if __name__ == "__main__":
  raise SystemExit(main())
