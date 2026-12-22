"""RivPilot parked 12 V monitor (opt-in, RivPilot12VMonitor).

While the car is off, hardwared feeds this the harness voltage the panda already reports (peripheralState.voltage).
It keeps a small rotating CSV of one-minute aggregates and events, so the car's own 12 V top-up cycle and a failing
12 V battery can be read back later, and it raises an offroad alert when the 12 V ran low while parked.

With the setting on, PowerMonitoring replaces the offroad time limit and the instant low-voltage cutoff with a
filtered one: the device shuts down after the filtered voltage stays below SHUTDOWN_FLOOR_V for SHUTDOWN_FLOOR_S,
or within seconds once the raw voltage holds below HARD_FLOOR_V. With the setting off nothing here runs.

Protection only counts fresh, distinct, plausible peripheralState reports, and it is kept apart from the log and the
alert so that a failure there cannot weaken it. The stock rules stay in charge until the reports have run without a
gap for RELIABLE_S; after a gap they take over again once STALE_FALLBACK_S has passed, and isolated reports during
that time do not extend it. Any tick whose protection update failed also uses the stock rules. Every file and param
write (log rows, alerts) happens on a background thread, never on the shutdown decision path.

Monitor and alert only: it reads a value pandad already publishes, transmits nothing on CAN and adds no messages.
All voltages are as read by the device at the harness, which can sit a little below the battery terminal.
"""
import csv
import datetime
import io
import os
import queue
import re
import threading
import time
from dataclasses import dataclass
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
HARD_FLOOR_V = 11.0      # shut down within seconds once the raw voltage holds below this, whatever the timer
HARD_FLOOR_CONFIRM_S = 5.  # how long, and over how many consecutive valid samples, the raw voltage must hold there
HARD_FLOOR_CONFIRM_N = 5
LOW_EVENT_V = 11.8       # log a low-voltage event and alert after LOW_EVENT_S below this
LOW_EVENT_S = 10 * 60.
TOPUP_START_V = 13.0     # a top-up: the filtered voltage holds at charging level for TOPUP_SUSTAIN_S
TOPUP_END_V = 12.7       # and ends when it holds below this for TOPUP_SUSTAIN_S
TOPUP_SUSTAIN_S = 2 * 60.

LOW_PASS_K = 0.011        # as PowerMonitoring's CAR_VOLTAGE_LOW_PASS_K: about 45 s at hardwared's 2 Hz
PLAUSIBLE_V = (6., 18.)  # a harness reading outside this is a bad sample (0 V from a lost reading, say), not the 12 V
FRESH_S = 1.5            # a peripheralState older than this (or with pandaStates older than this) is not a sample
GAP_RESET_S = 2.         # with no valid report for longer than this, the stream is broken: filter and holds restart
RELIABLE_S = 30.         # the 12 V rules take over only after this long of reports without a gap
STALE_FALLBACK_S = 120.  # after a reliable stream breaks, the stock rules take over again this long after its last report

HEADER = ("time_utc", "kind", "v_min", "v_mean", "v_max", "v_filtered", "ignition", "detail")
FILE_RE = re.compile(r"^12v-(\d{6})\.csv$")
ERROR_LOG_INTERVAL_S = 600.


def wall_time() -> float:
  """Wall-clock seconds, only to timestamp log rows and alerts; every timer here runs on time.monotonic."""
  return datetime.datetime.now(datetime.UTC).timestamp()


def fresh_voltage(sm, voltage: float | None, now: float) -> tuple[float, int] | None:
  """(harness voltage in mV, the report's logMonoTime) if this tick has a fresh, valid peripheralState and
  pandaStates, else None. The report time lets the monitor count each report once.

  SubMaster keeps the last message, so a panda that stopped talking would otherwise read as a steady voltage."""
  if voltage is None or not sm.valid["peripheralState"] or not sm.valid["pandaStates"]:
    return None
  if now - sm.recv_time["peripheralState"] > FRESH_S or now - sm.recv_time["pandaStates"] > FRESH_S:
    return None
  return voltage, sm.logMonoTime["peripheralState"]


def plausible(voltage_mV: float | None) -> float | None:
  """The voltage in V if it is a believable 12 V reading, else None."""
  if voltage_mV is None:
    return None
  v = voltage_mV / 1e3
  return v if PLAUSIBLE_V[0] <= v <= PLAUSIBLE_V[1] else None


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


class Writer:
  """Runs log rows and alert writes on a background thread, so no file or param I/O happens in hardwared's loop or
  on the shutdown decision path. Bounded: jobs are dropped, not queued without limit, if the disk stalls."""
  def __init__(self, log: RotatingCsv, maxsize: int = 1000):
    self.log = log
    self.queue: queue.Queue = queue.Queue(maxsize)
    self.thread: threading.Thread | None = None
    self.dropped = 0
    self.last_error_log = -ERROR_LOG_INTERVAL_S

  def _put(self, job) -> None:
    if self.thread is None:
      self.thread = threading.Thread(target=self._run, name="twelve_volt_writer", daemon=True)
      self.thread.start()
    try:
      self.queue.put_nowait(job)
    except queue.Full:
      self.dropped += 1

  def write(self, row) -> None:
    self._put(row)

  def call(self, fn) -> None:
    self._put(fn)

  def drain(self, timeout: float) -> bool:
    """Wait until every job queued so far is done, with one deadline of `timeout` s overall. For tests and tools."""
    if self.thread is None:
      return True
    deadline = time.perf_counter() + timeout
    done = threading.Event()
    try:
      self.queue.put(done, timeout=timeout)
    except queue.Full:
      return False
    return done.wait(max(0., deadline - time.perf_counter()))

  def close(self, timeout: float = 5.) -> None:
    """Finish the queued jobs and stop the thread, waiting at most `timeout` s. For tests and tools."""
    if self.thread is not None:
      try:
        self.queue.put(None, timeout=timeout)
      except queue.Full:
        return
      self.thread.join(timeout)
      self.thread = None

  def _run(self) -> None:
    while True:
      job = self.queue.get()
      if job is None:
        return
      if isinstance(job, threading.Event):
        job.set()
        continue
      try:
        job() if callable(job) else self.log.write(job)
      except Exception:
        now = time.perf_counter()
        if now - self.last_error_log >= ERROR_LOG_INTERVAL_S:
          self.last_error_log = now
          cloudlog.exception("12 V monitor: log or alert write failed")


@dataclass
class Protection:
  """This tick's protection result: whether the 12 V rules may replace the stock ones, and why the 12 V is too low
  to stay on (or None)."""
  bypass: bool
  reason: str | None


class TwelveVoltMonitor:
  def __init__(self, log_dir: str | None = None):
    self.csv = Writer(RotatingCsv(log_dir or LOG_DIR))
    # protection: pure arithmetic on validated samples
    self.last_report: int | None = None
    self.last_valid: float | None = None
    self.run_start = 0.
    self.reliable = False
    self.grace_from: float | None = None
    self.floor_carry: float | None = None  # the 10-minute floor's start, kept across a gap in a low stretch
    self.filtered_v: float | None = None
    self.floor_hold = Hold(SHUTDOWN_FLOOR_S)
    self.hard_hold = Hold(HARD_FLOOR_CONFIRM_S)
    self.hard_count = 0
    self.reason: str | None = None
    # log and alert
    self.active = False
    self.low_hold = Hold(LOW_EVENT_S)
    self.low_armed = True
    self.topup_on = Hold(TOPUP_SUSTAIN_S)
    self.topup_off = Hold(TOPUP_SUSTAIN_S)
    self.topup = False
    self.topup_start_wall = 0.
    self.session_start_mono = 0.
    self.shutdown_recorded = False
    self.last_record_error = -ERROR_LOG_INTERVAL_S
    self._reset_bucket()

  # --- protection

  def _restart(self) -> None:
    """Forget the filter and every hold: after a gap in valid samples nothing counts as continuous."""
    self.filtered_v = None
    self.floor_hold.reset()
    self.hard_hold.reset()
    self.hard_count = 0
    self.low_hold.reset()
    self.topup_on.reset()
    self.topup_off.reset()
    self.reason = None

  def _protect(self, voltage_v: float | None, ignition: bool, now: float) -> Protection | None:
    if ignition:
      self._forget()
      return None  # the stock rules never shut down with ignition on
    if self.last_valid is not None and now - self.last_valid > GAP_RESET_S:
      # the stream broke: the grace runs from its last report and is not renewed until the stream is reliable again
      if self.reliable:
        self.grace_from = self.last_valid
      self.reliable = False
      self.last_valid = None
      low = self.filtered_v is not None and self.filtered_v < SHUTDOWN_FLOOR_V
      self.floor_carry = self.floor_hold.since if low else None
      self._restart()
    if voltage_v is not None:
      if self.last_valid is None:
        self.run_start = now
        # still low after the gap: the low stretch goes on, so a flickering stream cannot restart the 10 minutes
        if self.floor_carry is not None and voltage_v < SHUTDOWN_FLOOR_V:
          self.floor_hold.since = self.floor_carry
        self.floor_carry = None
      self.last_valid = now
      self.filtered_v = voltage_v if self.filtered_v is None else \
        voltage_v * LOW_PASS_K + self.filtered_v * (1 - LOW_PASS_K)
      self.hard_count = self.hard_count + 1 if voltage_v < HARD_FLOOR_V else 0
      hard = self.hard_hold.update(voltage_v < HARD_FLOOR_V, now) and self.hard_count >= HARD_FLOOR_CONFIRM_N
      floor = self.floor_hold.update(self.filtered_v < SHUTDOWN_FLOOR_V, now)
      if hard:
        self.reason = f"below {HARD_FLOOR_V:.1f} V"
      elif floor:
        self.reason = f"below {SHUTDOWN_FLOOR_V:.1f} V for {SHUTDOWN_FLOOR_S / 60:.0f} min"
      else:
        self.reason = None
      if not self.reliable and now - self.run_start >= RELIABLE_S:
        self.reliable = True
        self.grace_from = None
    bypass = self.reliable or (self.grace_from is not None and now - self.grace_from <= STALE_FALLBACK_S)
    return Protection(bypass, self.reason if bypass else None)

  def _forget(self) -> None:
    self.last_valid = None
    self.reliable = False
    self.grace_from = None
    self.floor_carry = None
    self._restart()

  # --- log and alert

  def _reset_bucket(self) -> None:
    self.bucket_start_mono: float | None = None
    self.bucket_start_wall = 0.
    self.bucket_n = 0
    self.bucket_sum = 0.
    self.bucket_min = float("inf")
    self.bucket_max = float("-inf")
    self.bucket_ignition = False

  def _event(self, wall: float, kind: str, filtered_v: float | None, detail: str = "") -> None:
    self.csv.write((utc(wall), kind, "", "", "", volts(filtered_v), "", detail))
    self.csv.call(lambda: cloudlog.event("rivpilot_12v", kind=kind, filtered_v=filtered_v, detail=detail))

  def _flush_bucket(self) -> None:
    if self.bucket_n:
      self.csv.write((utc(self.bucket_start_wall), "minute", volts(self.bucket_min), volts(self.bucket_sum / self.bucket_n),
                      volts(self.bucket_max), "", int(self.bucket_ignition), ""))
    self._reset_bucket()

  def _end_session(self, wall: float, reason: str) -> None:
    if not self.active:
      return
    self._flush_bucket()
    self._event(wall, "stop", self.filtered_v, reason)
    self.active = False
    self.low_armed = True
    self.topup = False
    self.shutdown_recorded = False

  def _alert(self, wall: float, what: str) -> None:
    text = f"{time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(wall))}, {what}"
    self.csv.call(lambda: set_offroad_alert(ALERT, True, extra_text=text))

  def _record(self, voltage_v: float | None, ignition: bool, now: float, wall: float) -> None:
    if ignition:
      if self.active:
        self.bucket_ignition = True
        self._end_session(wall, "ignition on")
      return
    if voltage_v is None:
      return

    if not self.active:
      self.active = True
      self.session_start_mono = now
      self._event(wall, "start", self.filtered_v, "car off")

    if self.bucket_start_mono is not None and now - self.bucket_start_mono >= AGGREGATE_S:
      self._flush_bucket()
    if self.bucket_start_mono is None:
      self.bucket_start_mono = now
      self.bucket_start_wall = wall
    self.bucket_n += 1
    self.bucket_sum += voltage_v
    self.bucket_min = min(self.bucket_min, voltage_v)
    self.bucket_max = max(self.bucket_max, voltage_v)

    filtered_v = self.filtered_v
    assert filtered_v is not None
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

  # --- interface for PowerMonitoring

  def update(self, sample: tuple[float, int] | None, ignition: bool, now: float, wall: float) -> Protection | None:
    """One hardwared tick: fresh_voltage()'s (mV, report time) or None, monotonic and wall time in s.

    Returns this tick's protection, or None with ignition on. An exception here means no protection this tick; a
    failure in the log or alert is caught on its own and leaves the protection result standing."""
    voltage_v = None
    if sample is not None and sample[1] != self.last_report:  # each report counts once, however many ticks see it
      self.last_report = sample[1]
      voltage_v = plausible(sample[0])
    protection = self._protect(voltage_v, ignition, now)
    try:
      self._record(voltage_v, ignition, now, wall)
    except Exception:
      if now - self.last_record_error >= ERROR_LOG_INTERVAL_S:
        self.last_record_error = now
        cloudlog.exception("12 V monitor: log or alert failed")
    return protection

  def stop(self, wall: float, reason: str = "setting turned off") -> None:
    self._end_session(wall, reason)
    self._forget()

  def record_shutdown(self, wall: float, reason: str) -> None:
    """Called once when the device decides to shut down for low voltage: queue the alert for next time and the log
    rows. Nothing here waits: the writer thread has until the device powers off."""
    if self.shutdown_recorded:
      return
    self.shutdown_recorded = True
    self._alert(wall, f"{reason}: the device shut down to protect it")
    self._flush_bucket()
    self._event(wall, "low_voltage_shutdown", self.filtered_v, reason)
