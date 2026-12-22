"""RivPilot parked 12 V monitor (opt-in, RivPilot12VMonitor).

While the car is off, hardwared feeds this the harness voltage the panda already reports (peripheralState.voltage).
It keeps a small rotating CSV of one-minute aggregates and events, so the car's own 12 V top-up cycle and a failing
12 V battery can be read back later, and it raises an offroad alert when the 12 V ran low while parked.

With the setting on, PowerMonitoring replaces the offroad time limit and the instant low-voltage cutoff with a
filtered one: the device shuts down only after the filtered voltage stays below SHUTDOWN_FLOOR_V for
SHUTDOWN_FLOOR_S, or at once below HARD_FLOOR_V. With the setting off nothing here runs.

Monitor and alert only: it reads a value pandad already publishes, transmits nothing on CAN and adds no messages.
All voltages are as read by the device at the harness, which can sit a little below the battery terminal.
"""
import csv
import datetime
import io
import os
import re
import time
from pathlib import Path

from openpilot.common.hardware import PC
from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert

PARAM = "RivPilot12VMonitor"
ALERT = "Offroad_RivPilot12VLow"
HELP = "Stay on while the car is off to log its 12 V battery and warn if it runs low; shut down only if it stays low."

LOG_DIR = str(Path(Paths.comma_home()) / "media" / "0" / "rivpilot" / "12v") if PC else "/data/media/0/rivpilot/12v"
FILE_CAP_BYTES = 1_000_000    # about ten days of minute rows per file
TOTAL_CAP_BYTES = 10_000_000  # oldest files are dropped to stay under this
AGGREGATE_S = 60.

SHUTDOWN_FLOOR_V = 11.4  # shut down after the filtered voltage stays below this for SHUTDOWN_FLOOR_S
SHUTDOWN_FLOOR_S = 10 * 60.
HARD_FLOOR_V = 11.0      # shut down at once below this, whatever the timer
LOW_EVENT_V = 11.8       # log a low-voltage event and alert after LOW_EVENT_S below this
LOW_EVENT_S = 10 * 60.
TOPUP_START_V = 13.0     # a top-up: the filtered voltage holds at charging level for TOPUP_SUSTAIN_S
TOPUP_END_V = 12.7       # and ends when it holds below this for TOPUP_SUSTAIN_S
TOPUP_SUSTAIN_S = 2 * 60.

HEADER = ("time_utc", "kind", "v_min", "v_mean", "v_max", "v_filtered", "ignition", "detail")
FILE_RE = re.compile(r"^12v-(\d{6})\.csv$")
ERROR_LOG_INTERVAL_S = 600.


def wall_time() -> float:
  """Wall-clock seconds, only to timestamp log rows and alerts; every timer here runs on time.monotonic."""
  return datetime.datetime.now(datetime.UTC).timestamp()


def utc(wall: float) -> str:
  return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(wall))


def volts(v: float | None) -> str:
  return "" if v is None else f"{v:.3f}"


class Hold:
  """True once a condition has held continuously for `duration` seconds."""
  def __init__(self, duration: float):
    self.duration = duration
    self.since: float | None = None

  def update(self, condition: bool, now: float) -> bool:
    if not condition:
      self.since = None
      return False
    if self.since is None:
      self.since = now
    return now - self.since >= self.duration

  def reset(self) -> None:
    self.since = None


class RotatingCsv:
  """Appends CSV rows to 12v-NNNNNN.csv files of at most file_cap bytes, keeping at most total_cap bytes in all.

  Files are numbered rather than dated, so a wrong device clock cannot reorder or drop the wrong file."""
  def __init__(self, directory: str, file_cap: int = FILE_CAP_BYTES, total_cap: int = TOTAL_CAP_BYTES):
    assert file_cap <= total_cap
    self.directory = directory
    self.file_cap = file_cap
    self.total_cap = total_cap
    self.current: str | None = None
    self.current_size = 0

  def _files(self) -> list[tuple[int, str, int]]:
    """(sequence, path, size) of every log file, oldest first."""
    files = []
    for entry in os.scandir(self.directory):
      m = FILE_RE.match(entry.name)
      if m and entry.is_file():
        files.append((int(m.group(1)), entry.path, entry.stat().st_size))
    return sorted(files)

  def _open_next(self) -> None:
    os.makedirs(self.directory, exist_ok=True)
    files = self._files()
    seq = files[-1][0] + 1 if files else 0
    # drop the oldest files so that the new file, once full, still fits under the total cap
    total = sum(size for _, _, size in files)
    while files and total + self.file_cap > self.total_cap:
      _, path, size = files.pop(0)
      os.remove(path)
      total -= size
    self.current = os.path.join(self.directory, f"12v-{seq:06d}.csv")
    header = self._format(HEADER)
    with open(self.current, "w") as f:
      f.write(header)
    self.current_size = len(header.encode())

  @staticmethod
  def _format(row) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(row)
    return buf.getvalue()

  def write(self, row) -> None:
    line = self._format(row)
    size = len(line.encode())
    if self.current is None or not os.path.exists(self.current) or self.current_size + size > self.file_cap:
      self._open_next()
    assert self.current is not None
    with open(self.current, "a") as f:
      f.write(line)
    self.current_size += size


class TwelveVoltMonitor:
  def __init__(self, log_dir: str | None = None):
    self.csv = RotatingCsv(log_dir or LOG_DIR)
    self.active = False
    self.floor_hold = Hold(SHUTDOWN_FLOOR_S)
    self.floor_held = False
    self.low_hold = Hold(LOW_EVENT_S)
    self.low_armed = True
    self.topup_on = Hold(TOPUP_SUSTAIN_S)
    self.topup_off = Hold(TOPUP_SUSTAIN_S)
    self.topup = False
    self.topup_start_wall = 0.
    self.session_start_mono = 0.
    self.shutdown_recorded = False
    self.last_error_log = -ERROR_LOG_INTERVAL_S
    self._reset_bucket()

  def _reset_bucket(self) -> None:
    self.bucket_start_mono: float | None = None
    self.bucket_start_wall = 0.
    self.bucket_n = 0
    self.bucket_sum = 0.
    self.bucket_min = float("inf")
    self.bucket_max = float("-inf")
    self.bucket_ignition = False

  def _write(self, row) -> None:
    try:
      self.csv.write(row)
    except Exception:
      now = time.monotonic()
      if now - self.last_error_log >= ERROR_LOG_INTERVAL_S:
        self.last_error_log = now
        cloudlog.exception("12 V monitor: log write failed")

  def _event(self, wall: float, kind: str, filtered_v: float | None, detail: str = "") -> None:
    self._write((utc(wall), kind, "", "", "", volts(filtered_v), "", detail))
    cloudlog.event("rivpilot_12v", kind=kind, filtered_v=filtered_v, detail=detail)

  def _flush_bucket(self) -> None:
    if self.bucket_n:
      self._write((utc(self.bucket_start_wall), "minute", volts(self.bucket_min), volts(self.bucket_sum / self.bucket_n),
                   volts(self.bucket_max), "", int(self.bucket_ignition), ""))
    self._reset_bucket()

  def _end_session(self, wall: float, filtered_v: float | None, reason: str) -> None:
    if not self.active:
      return
    self._flush_bucket()
    self._event(wall, "stop", filtered_v, reason)
    self.active = False
    self.floor_hold.reset()
    self.floor_held = False
    self.low_hold.reset()
    self.low_armed = True
    self.topup_on.reset()
    self.topup_off.reset()
    self.topup = False
    self.shutdown_recorded = False

  def _alert(self, wall: float, what: str) -> None:
    set_offroad_alert(ALERT, True, extra_text=f"{time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(wall))}, {what}")

  def stop(self, wall: float, reason: str = "setting turned off") -> None:
    self._end_session(wall, None, reason)

  def update(self, voltage_mV: float | None, filtered_mV: float, ignition: bool, now: float, wall: float) -> None:
    """One hardwared tick: raw and low-passed harness voltage in mV, monotonic and wall time in seconds."""
    filtered_v = filtered_mV / 1e3
    if ignition:
      if self.active:
        self.bucket_ignition = True
        self._end_session(wall, filtered_v, "ignition on")
      return
    if voltage_mV is None:  # no panda: nothing to measure, and nothing to time a shutdown on
      self.floor_hold.reset()
      self.floor_held = False
      return

    if not self.active:
      self.active = True
      self.session_start_mono = now
      self._event(wall, "start", filtered_v, "car off")

    voltage_v = voltage_mV / 1e3
    if self.bucket_start_mono is not None and now - self.bucket_start_mono >= AGGREGATE_S:
      self._flush_bucket()
    if self.bucket_start_mono is None:
      self.bucket_start_mono = now
      self.bucket_start_wall = wall
    self.bucket_n += 1
    self.bucket_sum += voltage_v
    self.bucket_min = min(self.bucket_min, voltage_v)
    self.bucket_max = max(self.bucket_max, voltage_v)

    self.floor_held = self.floor_hold.update(filtered_v < SHUTDOWN_FLOOR_V, now)

    if self.low_hold.update(filtered_v < LOW_EVENT_V, now) and self.low_armed:
      self.low_armed = False
      self._event(wall, "low_voltage", filtered_v, f"below {LOW_EVENT_V:.1f} V for {LOW_EVENT_S / 60:.0f} min")
      self._alert(wall, f"below {LOW_EVENT_V:.1f} V for {LOW_EVENT_S / 60:.0f} min")

    if not self.topup:
      if self.topup_on.update(filtered_v >= TOPUP_START_V, now):
        assert self.topup_on.since is not None
        self.topup = True
        self.topup_off.reset()
        self.low_armed = True  # a top-up came: a later low stretch is a new event
        self.topup_start_wall = wall - (now - self.topup_on.since)
        detail = "already charging when logging started" if self.topup_on.since == self.session_start_mono else ""
        self._event(self.topup_start_wall, "topup_start", filtered_v, detail)
    elif self.topup_off.update(filtered_v < TOPUP_END_V, now):
      assert self.topup_off.since is not None
      self.topup = False
      self.topup_on.reset()
      end_wall = wall - (now - self.topup_off.since)
      self._event(end_wall, "topup_end", filtered_v, f"lasted {(end_wall - self.topup_start_wall) / 60:.0f} min")

  def low_voltage_reason(self, filtered_mV: float) -> str | None:
    """Why the 12 V is too low to stay on, or None. Only meaningful while update() runs (setting on, car off)."""
    if filtered_mV < HARD_FLOOR_V * 1e3:
      return f"below {HARD_FLOOR_V:.1f} V"
    if self.floor_held:
      return f"below {SHUTDOWN_FLOOR_V:.1f} V for {SHUTDOWN_FLOOR_S / 60:.0f} min"
    return None

  def record_shutdown(self, wall: float, filtered_mV: float, reason: str) -> None:
    """Called once when the device decides to shut down for low voltage: log it and leave an alert for next time."""
    if self.shutdown_recorded:
      return
    self.shutdown_recorded = True
    self._flush_bucket()
    self._event(wall, "low_voltage_shutdown", filtered_mV / 1e3, reason)
    self._alert(wall, f"{reason}: the device shut down to protect it")
