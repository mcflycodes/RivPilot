#!/usr/bin/env python3
import argparse
import fcntl
import shlex
import subprocess
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import BinaryIO

from common import CAMERAS, DEFAULT_ARCHIVE, DEVICE_ROOT, LOGS, REFERENCES, SEGMENT

SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]
OFFROAD_CHECK = """
onroad=$(cat /data/params/d/IsOnroad 2>/dev/null)
case "$onroad" in
  0) ;;
  1) exit 75 ;;
  "") [ "$(cat /data/params/d/IsOffroad 2>/dev/null)" = 1 ] || exit 75 ;;
  *) exit 75 ;;
esac
"""
PAUSED = 75


def ssh(host: str, command: str) -> list[str]:
  return ["ssh", *SSH_OPTIONS, host, OFFROAD_CHECK + command]


def wait_offroad(host: str) -> None:
  while subprocess.run(ssh(host, "exit 0"), check=False).returncode != 0:
    print(f"{host}: waiting for confirmed offroad status", flush=True)
    time.sleep(15)


def run_transfer(host: str, command: list[str], stdin: BinaryIO | int = subprocess.DEVNULL) -> int:
  with subprocess.Popen(command, stdin=stdin) as proc:
    try:
      while True:
        try:
          return proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
          if subprocess.run(ssh(host, "exit 0"), check=False).returncode != 0:
            return PAUSED
    finally:
      if proc.poll() is None:
        proc.terminate()
        try:
          proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
          proc.kill()
          proc.wait()


def rsync_route(host: str, destination: Path, files: list[str]) -> int:
  remote_path = "sh -c " + shlex.quote(OFFROAD_CHECK + 'exec rsync "$@"') + " sh"
  command = [
    "rsync", "-rt", "--partial", "--partial-dir=.rsync-partial", "--ignore-existing",
    "--from0", "--files-from=-", "--info=stats1", "-e", shlex.join(["ssh", *SSH_OPTIONS]),
    "--rsync-path", remote_path, f"{host}:{DEVICE_ROOT}/", f"{destination}/",
  ]
  with tempfile.TemporaryFile(dir=destination.parent) as file_list:
    file_list.write(("\0".join(files) + "\0").encode())
    file_list.seek(0)
    return run_transfer(host, command, file_list)


def scp_route(host: str, destination: Path, files: list[str]) -> int:
  for name in files:
    target = destination / name
    if target.exists():
      continue
    wait_offroad(host)
    partial = target.parent / ".scp-partial" / target.name
    partial.parent.mkdir(parents=True, exist_ok=True)
    result = run_transfer(host, ["scp", "-pq", *SSH_OPTIONS, f"{host}:{DEVICE_ROOT}/{name}", str(partial)])
    if result:
      return result
    partial.replace(target)
  return 0


def inventory(host: str) -> dict[str, list[str]]:
  command = f"cd {DEVICE_ROOT} && find . -mindepth 1 -maxdepth 2 -type f -printf '%P\\0'"
  result = subprocess.run(ssh(host, command), capture_output=True, check=True)
  routes: dict[str, list[str]] = defaultdict(list)
  for name in result.stdout.decode().split("\0"):
    segment_dir, _, filename = name.partition("/")
    match = SEGMENT.fullmatch(segment_dir)
    if match and filename in LOGS | CAMERAS:
      routes[match[1]].append(name)
  return routes


def sync(host: str, destination: Path, logs_only: bool) -> int:
  wait_offroad(host)
  while True:
    try:
      routes = inventory(host)
      break
    except subprocess.CalledProcessError as exc:
      if exc.returncode != PAUSED:
        raise
      wait_offroad(host)
  refs = sorted((route for route in routes if route[:8] in REFERENCES), key=lambda route: list(REFERENCES).index(route[:8]))
  others = sorted(set(routes) - set(refs))
  print(f"Device routes ({len(routes)}): {', '.join(sorted(routes))}", flush=True)
  missing = sorted(REFERENCES.keys() - {route[:8] for route in refs})
  print(f"Reference routes absent: {', '.join(missing) or 'none'}", flush=True)
  for route in refs:
    segments = sorted({int(file.split('/')[0].rsplit('--', 1)[1]) for file in routes[route]})
    print(f"{route}: device segments {segments}", flush=True)

  wait_offroad(host)
  transport = subprocess.run(ssh(host, "command -v rsync"), stdout=subprocess.DEVNULL, check=False)
  while transport.returncode == PAUSED:
    wait_offroad(host)
    transport = subprocess.run(ssh(host, "command -v rsync"), stdout=subprocess.DEVNULL, check=False)
  if transport.returncode not in (0, 1):
    return transport.returncode
  copy = rsync_route if transport.returncode == 0 else scp_route
  print(f"Transport: {'rsync' if copy == rsync_route else 'scp'}", flush=True)
  phases = [("reference logs", refs, LOGS)]
  if not logs_only:
    phases.append(("reference forward cameras", refs, {"fcamera.hevc"}))
  phases.append(("other logs", others, LOGS))
  if not logs_only:
    phases.append(("remaining cameras", refs + others, CAMERAS))
  failed = False
  for phase, ordered_routes, names in phases:
    print(f"Phase: {phase}", flush=True)
    for route in ordered_routes:
      files = sorted(file for file in routes[route] if file.split('/')[1] in names and not (destination / file).exists())
      if not files:
        continue
      print(f"{route}: {len(files)} files", flush=True)
      while True:
        wait_offroad(host)
        result = copy(host, destination, files)
        if result == 0:
          break
        if result == PAUSED or subprocess.run(ssh(host, "exit 0"), check=False).returncode != 0:
          continue
        print(f"{route}: transfer exited with status {result}. Rerun to retry files still on the device.", flush=True)
        failed = True
        break
  return int(failed)


def main() -> int:
  parser = argparse.ArgumentParser(description="Archive openpilot drive data over SSH while offroad.")
  parser.add_argument("--host", choices=["comma", "comma-relay"], help="Default: try local Wi-Fi, then the relay")
  parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
  parser.add_argument("--logs-only", action="store_true")
  args = parser.parse_args()
  host = args.host or "comma"
  if args.host is None and subprocess.run(ssh(host, "exit 0"), check=False).returncode == 255:
    host = "comma-relay"
  destination = args.archive.resolve() / "realdata"
  destination.mkdir(parents=True, exist_ok=True)
  with (args.archive / ".sync.lock").open("a") as lock:
    try:
      fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
      parser.error(f"An archive sync is already running for {args.archive}")
    return sync(host, destination, args.logs_only or host == "comma-relay")


if __name__ == "__main__":
  raise SystemExit(main())
