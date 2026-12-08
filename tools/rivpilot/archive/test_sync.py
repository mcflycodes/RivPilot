import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import sync
from sync import PAUSED, SSH_UNREACHABLE, Device, RemoteFile


@pytest.mark.parametrize("offroad", ["1", "0", None, "garbage"])
@pytest.mark.parametrize("onroad", ["1", "0", "", None])
@pytest.mark.parametrize("transport", ["status", "rsync"])
def test_offroad_check_under_sh(tmp_path, monkeypatch, offroad, onroad, transport):
  params = tmp_path / "params with spaces"
  params.mkdir()
  for name, value in (("IsOffroad", offroad), ("IsOnroad", onroad)):
    if value is not None:
      (params / name).write_text(value)
  guard = sync.offroad_check(str(params))
  if transport == "rsync":
    sender = tmp_path / "rsync"
    sender.write_text("#!/bin/sh\nprintf '%s ' \"$@\"\n")
    sender.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    monkeypatch.setattr(sync, "offroad_check", lambda: guard)
    command = sync.rsync_command(Device("comma", tmp_path), tmp_path)
    shell_command = command[command.index("--rsync-path") + 1] + " --server --sender"
    success = b"--server --sender "
  else:
    shell_command = guard + "printf allowed"
    success = b"allowed"
  result = subprocess.run(["sh", "-c", shell_command], capture_output=True, check=False)
  allowed = offroad == "1" and onroad != "1"
  assert result.returncode == (0 if allowed else PAUSED)
  assert result.stdout == (success if allowed else b"")


@pytest.mark.parametrize("master_open,deadline", [(True, 2), (False, 8)])
@pytest.mark.parametrize("times_out", [False, True])
def test_status_timeout_depends_on_shared_master(tmp_path, monkeypatch, master_open, deadline, times_out):
  calls = []

  def run(command, *, timeout, **kwargs):
    calls.append(timeout)
    assert "ConnectTimeout=8" in command
    if len(calls) == 1:
      assert command[-3:] == ["-O", "check", "comma"]
      return subprocess.CompletedProcess(command, 0 if master_open else SSH_UNREACHABLE)
    assert command[-1].endswith("exit 0")
    if times_out:
      raise subprocess.TimeoutExpired(command, timeout)
    return subprocess.CompletedProcess(command, 0)

  monkeypatch.setattr(sync.subprocess, "run", run)
  assert Device("comma", tmp_path).status() == (SSH_UNREACHABLE if times_out else 0)
  assert calls == [2, deadline]


def test_copy_commands_pull_and_share_ssh(tmp_path):
  device = Device("comma", tmp_path)
  name = "f0000001--0123456789--0/qlog.zst"
  rsync = sync.rsync_command(device, tmp_path)
  scp = sync.scp_command(device, name, tmp_path / name)
  assert rsync[-2:] == ["comma:/data/media/0/realdata/", f"{tmp_path}/"]
  assert scp[-2:] == [f"comma:/data/media/0/realdata/{name}", str(tmp_path / name)]
  assert "--ignore-existing" not in rsync
  assert "--partial" in rsync
  for command in (rsync, scp):
    tokens = " ".join(command).split()
    assert not any(token.startswith(("--delete", "--remove-source-files", "--append")) for token in tokens)
    assert "ControlMaster=auto" in tokens and "ControlPath=control-%n" in tokens


def test_inventory_holds_recent_files(tmp_path, monkeypatch):
  route = "f0000001--0123456789"
  name = f"{route}--0/rlog.zst"
  data = f"1000\n20 900.5 {name}\0"
  data += f"12 999.5 {route}--1/rlog.zst\0"
  data += f"15 999.5 {route}--1/fcamera.hevc\0"

  def run(command, **kwargs):
    assert "-printf '%s %T@ %P\\0'" in command[-1]
    return subprocess.CompletedProcess(command, 0, stdout=data.encode())

  monkeypatch.setattr(sync.subprocess, "run", run)
  device = Device("comma", tmp_path)
  assert sync.inventory(device) == ({route: [RemoteFile(name, 20, 900)]}, 2)
  assert sync.inventory(device, logs_only=True) == ({route: [RemoteFile(name, 20, 900)]}, 1)


def test_scp_refreshes_short_file_after_verifying_partial(tmp_path, monkeypatch):
  device = Device("comma", tmp_path)
  file = RemoteFile("f0000001--0123456789--0/qlog.zst", 2, 900)
  local = tmp_path / file.name
  local.parent.mkdir()
  local.write_bytes(b"x")
  attempts = iter((b"y", b"yy"))

  def transfer(device, command):
    partial = Path(command[-1])
    partial.write_bytes(next(attempts))
    os.utime(partial, (file.mtime, file.mtime))
    return 0

  monkeypatch.setattr(Device, "status", lambda self: 0)
  monkeypatch.setattr(sync, "run_transfer", transfer)
  assert sync.scp_route(device, tmp_path, [file]) == 1
  assert local.read_bytes() == b"x"
  assert sync.scp_route(device, tmp_path, [file]) == 0
  assert file.matches(local)
  assert sync.scp_route(device, tmp_path, [file]) == 0


def test_phase_order_and_pause_resume(tmp_path, monkeypatch, capsys):
  device = Device("comma", tmp_path)
  reference = "f0000001--0123456789"
  same_counter = "f0000001--aaaaaaaaaa"
  routes = {
    route: [RemoteFile(f"{route}--0/{name}", 2, 900) for name in ("qlog.zst", "fcamera.hevc", "ecamera.hevc")]
    for route in (reference, same_counter)
  }
  # One file has the right mtime but is short, another has only a stale mtime.
  short = tmp_path / routes[reference][0].name
  short.parent.mkdir()
  short.write_bytes(b"x")
  os.utime(short, (900, 900))
  stale = tmp_path / routes[reference][1].name
  stale.write_bytes(b"xx")
  os.utime(stale, (899, 899))

  inventory_calls = []
  waits = []
  copies = []

  def inventory(device, logs_only):
    inventory_calls.append(device.host)
    if len(inventory_calls) == 1:
      raise subprocess.CalledProcessError(SSH_UNREACHABLE, "ssh")
    return routes, 0

  def copy(device, destination, files):
    copies.append(tuple(file.name for file in files))
    for file in files:
      local = destination / file.name
      local.parent.mkdir(exist_ok=True)
      local.write_bytes(b"xx")
      os.utime(local, (file.mtime, file.mtime))
    return PAUSED if len(copies) == 1 else 0

  def run(command, **kwargs):
    assert command[-1].endswith("command -v rsync")
    return subprocess.CompletedProcess(command, 0)

  monkeypatch.setattr(sync, "inventory", inventory)
  monkeypatch.setattr(sync.subprocess, "run", run)
  monkeypatch.setattr(sync.time, "sleep", lambda _: None)
  monkeypatch.setattr(Device, "wait_offroad", lambda self: waits.append(self.host))
  monkeypatch.setattr(Device, "status", lambda self: 0)
  monkeypatch.setattr(sync, "rsync_route", copy)
  assert sync.sync(device, tmp_path, False) == 0
  assert len(inventory_calls) == len(waits) == 3
  assert copies == [
    (f"{reference}--0/qlog.zst",),
    (f"{reference}--0/fcamera.hevc",),
    (f"{same_counter}--0/qlog.zst",),
    (f"{reference}--0/ecamera.hevc",),
    (f"{same_counter}--0/ecamera.hevc", f"{same_counter}--0/fcamera.hevc"),
  ]
  output = capsys.readouterr().out
  assert "inventory interrupted; waiting to retry" in output
  assert "copy paused; refreshing inventory" in output
  assert "4 new, 2 re-fetched, 0 incomplete, 0 deferred" in output


@pytest.mark.parametrize("polls", [
  [PAUSED],
  [SSH_UNREACHABLE, SSH_UNREACHABLE],
  [SSH_UNREACHABLE, 0, SSH_UNREACHABLE, PAUSED],
])
def test_inflight_copy_stops_on_veto_or_consecutive_failures(tmp_path, monkeypatch, polls):
  device = Device("comma", tmp_path)
  remaining = iter(polls)
  monkeypatch.setattr(Device, "status", lambda self: next(remaining))
  start = time.monotonic()
  assert sync.run_transfer(device, [sys.executable, "-c", "import time; time.sleep(30)"]) == PAUSED
  assert list(remaining) == []
  assert time.monotonic() - start < len(polls) + 3


@pytest.mark.parametrize("status_after_error", [0, SSH_UNREACHABLE])
def test_other_transfer_error_checks_offroad_before_resuming(tmp_path, monkeypatch, capsys, status_after_error):
  device = Device("comma", tmp_path)
  route = "f0000001--0123456789"
  file = RemoteFile(f"{route}--0/qlog.zst", 2, 900)
  polls = iter([SSH_UNREACHABLE, 0, status_after_error, 0])
  events = []

  def status(self):
    result = next(polls)
    events.append(("status", result))
    return result

  def copy(device, destination, files):
    assert events[-1] == ("status", 0)
    events.append("copy")
    if events.count("copy") == 1:
      return 23
    target = destination / file.name
    target.parent.mkdir()
    target.write_bytes(b"xx")
    os.utime(target, (file.mtime, file.mtime))
    return 0

  monkeypatch.setattr(sync, "read_inventory", lambda device, logs_only: ({route: [file]}, 0))
  monkeypatch.setattr(sync.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 0))
  monkeypatch.setattr(Device, "status", status)
  monkeypatch.setattr(sync, "rsync_route", copy)
  assert sync.sync(device, tmp_path, False) == int(status_after_error == 0)
  assert events[:4] == [("status", SSH_UNREACHABLE), ("status", 0), "copy", ("status", status_after_error)]
  assert events.count("copy") == (1 if status_after_error == 0 else 2)
  assert ("incomplete transfer (status 23)" in capsys.readouterr().out) == (status_after_error == 0)


def test_deferred_files_have_distinct_exit_status(tmp_path, monkeypatch, capsys):
  monkeypatch.setattr(sync, "read_inventory", lambda device, logs_only: ({}, 3))
  monkeypatch.setattr(sync.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 0))
  assert sync.sync(Device("comma", tmp_path), tmp_path, False) == 2
  assert "rerun in >=60 s to collect 3 deferred files" in capsys.readouterr().out


@pytest.mark.parametrize("flags,probes,host,logs_only", [
  ([], [], "comma", False),
  (["--allow-relay"], [SSH_UNREACHABLE] * 3, "comma-relay", True),
  (["--allow-relay"], [SSH_UNREACHABLE, SSH_UNREACHABLE, 0], "comma", False),
  (["--allow-relay"], [SSH_UNREACHABLE, PAUSED], "comma", False),
  (["--host", "comma-relay"], [], "comma-relay", True),
])
def test_relay_is_opt_in_and_retries_local(tmp_path, monkeypatch, flags, probes, host, logs_only):
  seen = []
  remaining = iter(probes)
  monkeypatch.setattr(Device, "status", lambda self: next(remaining))
  monkeypatch.setattr(Device, "close", lambda self: None)
  monkeypatch.setattr(sync.time, "sleep", lambda _: None)
  monkeypatch.setattr(sync, "sync", lambda device, destination, logs: seen.append((device.host, destination, logs)) or 0)
  monkeypatch.setattr(sys, "argv", ["sync.py", "--archive", str(tmp_path), "--scratch", str(tmp_path), *flags])
  assert sync.main() == 0
  assert seen == [(host, tmp_path / Path("realdata"), logs_only)]
  assert list(remaining) == []
