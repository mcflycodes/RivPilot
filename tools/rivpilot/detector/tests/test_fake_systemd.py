import fcntl
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.rivpilot.detector.tests import fake_systemd


def test_stop_does_not_overwrite_monitor_final_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  monkeypatch.setenv("FAKE_SYSTEMD_STATE", str(tmp_path))
  unit = "stop-race.service"
  fake_systemd.save(unit, {"ActiveState": "active", "SubState": "running"})
  stop_thread = threading.current_thread()
  stop_read_state = threading.Event()
  finalize_blocked_or_done = threading.Event()
  real_load = fake_systemd.load
  real_flock = fcntl.flock

  def load_after_finalize_attempt(name: str) -> dict | None:
    data = real_load(name)
    if threading.current_thread() is stop_thread and not stop_read_state.is_set():
      stop_read_state.set()
      assert finalize_blocked_or_done.wait(timeout=5)
    return data

  def observe_finalize_lock(fd: int, operation: int) -> None:
    if threading.current_thread() is not stop_thread and operation == fcntl.LOCK_EX:
      try:
        return real_flock(fd, operation | fcntl.LOCK_NB)
      except BlockingIOError:
        finalize_blocked_or_done.set()
    return real_flock(fd, operation)

  def finalize() -> None:
    assert stop_read_state.wait(timeout=5)
    try:
      fake_systemd.finalize(unit, "signal", 9, "killed")
    finally:
      finalize_blocked_or_done.set()

  # Without the lock, finalization completes between stop's read and write.
  # With the lock, finalization blocks until stop commits its state change.
  monkeypatch.setattr(fake_systemd, "load", load_after_finalize_attempt)
  monkeypatch.setattr(fcntl, "flock", observe_finalize_lock)
  monkeypatch.setattr(fake_systemd, "time", SimpleNamespace(monotonic=iter((0.0, 11.0)).__next__))
  with ThreadPoolExecutor(max_workers=1) as executor:
    monitor = executor.submit(finalize)
    monkeypatch.setattr(fake_systemd, "signal_members", lambda *_: monitor.result(timeout=5))
    assert fake_systemd.systemctl(["stop", unit]) == 0

  state = real_load(unit)
  assert state is not None and state["ActiveState"] == "failed"
