import calendar
import csv
import os
import time
import tempfile
from unittest import mock

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.hardware.power_monitoring import PowerMonitoring, DELAY_SHUTDOWN_TIME_S
from openpilot.system.hardware.twelve_volt import (ALERT, HARD_FLOOR_V, LOW_EVENT_S, LOW_EVENT_V, PARAM, SHUTDOWN_FLOOR_S,
                                                   SHUTDOWN_FLOOR_V, RotatingCsv, TwelveVoltMonitor)

DT = 0.5  # hardwared's tick
WALL0 = 1_800_000_000.  # wall clock at monotonic 0


def parse(stamp):
  return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))


class Clock:
  def __init__(self):
    self.t = 10_000.

  def monotonic(self):
    return self.t

  def wall(self):
    return WALL0 + self.t


class TwelveVoltCase(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    self.tmp = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmp.cleanup)
    self.log_dir = os.path.join(self.tmp.name, "12v")
    self.clock = Clock()
    for target, value in (("time.monotonic", self.clock.monotonic), ("openpilot.system.hardware.twelve_volt.wall_time", self.clock.wall),
                          ("openpilot.system.hardware.twelve_volt.LOG_DIR", self.log_dir),
                          ("openpilot.system.hardware.power_monitoring.HARDWARE.get_current_power_draw", lambda: 0)):
      patcher = mock.patch(target, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def enable(self, on=True):
    self.params.put_bool(PARAM, on, block=True)

  def drive(self, pms, volts, seconds, ignition=False, off_ts=None, dt=DT, monitor=True, in_car=True):
    """Run hardwared's power calls; return each PowerMonitoring's first shutdown time after off_ts (or None)."""
    pms = pms if isinstance(pms, list) else [pms]
    first: list[float | None] = [None] * len(pms)
    for _ in range(round(seconds / dt)):
      self.clock.t += dt
      for i, pm in enumerate(pms):
        pm.calculate(volts * 1e3, ignition)
        if monitor:
          pm.monitor_12v(volts * 1e3, ignition)
        if pm.should_shutdown(ignition, in_car, off_ts, True) and first[i] is None:
          first[i] = self.clock.t - (off_ts or 0)
    return first if len(first) > 1 else first[0]

  def rows(self):
    out = []
    for name in sorted(os.listdir(self.log_dir)):
      with open(os.path.join(self.log_dir, name)) as f:
        out += list(csv.DictReader(f))
    return out

  def events(self, kind=None):
    return [r for r in self.rows() if r["kind"] != "minute" and (kind is None or r["kind"] == kind)]


class TestSettingOff(TwelveVoltCase):
  def test_off_is_the_stock_behaviour(self):
    """With the setting off, the monitor call changes nothing: same filter, same decisions, nothing written."""
    stock, monitored = PowerMonitoring(), PowerMonitoring()
    off_ts = self.clock.t
    self.params.put("MaxTimeOffroad", 30, block=True)
    for volts, seconds, ignition in ((12.6, 120, True), (12.4, 200, False), (11.6, 400, False), (12.4, 100, False), (12.3, 1900, False)):
      for _ in range(round(seconds / DT)):
        self.clock.t += DT
        stock.calculate(volts * 1e3, ignition)
        monitored.calculate(volts * 1e3, ignition)
        monitored.monitor_12v(volts * 1e3, ignition)
        assert stock.car_voltage_mV == monitored.car_voltage_mV
        assert stock.should_shutdown(ignition, True, off_ts, True) == monitored.should_shutdown(ignition, True, off_ts, True)
    assert not os.path.exists(self.log_dir)
    assert self.params.get(ALERT) is None

  def test_off_keeps_the_stock_cutoffs(self):
    pm = PowerMonitoring()
    off_ts = self.clock.t
    # stock: 11.6 V filtered is below the stock 11.8 V cutoff, so it shuts down as soon as the 300 s gate opens
    assert self.drive(pm, 11.6, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts) == DELAY_SHUTDOWN_TIME_S + DT

  def test_turning_it_off_stops_the_log(self):
    self.enable()
    pm = PowerMonitoring()
    self.drive(pm, 12.4, 90, off_ts=self.clock.t)
    self.enable(False)
    self.drive(pm, 12.4, 90, off_ts=self.clock.t)
    assert [e["kind"] for e in self.events()] == ["start", "stop"]
    assert self.events("stop")[0]["detail"] == "setting turned off"
    assert len([r for r in self.rows() if r["kind"] == "minute"]) == 2  # one full minute, then the partial one


class TestStayingOn(TwelveVoltCase):
  def test_offroad_time_limit_is_bypassed(self):
    self.params.put("MaxTimeOffroad", 5, block=True)  # minutes
    off_ts = self.clock.t
    stock = PowerMonitoring()
    assert self.drive(stock, 12.4, 3600, off_ts=off_ts, dt=60) is not None

    self.enable()
    self.clock.t = off_ts = 10_000.
    pm = PowerMonitoring()
    pm.car_battery_capacity_uWh = 0  # the energy estimate is not used either
    assert self.drive(pm, 12.4, 31 * 3600, off_ts=off_ts, dt=120) is None  # past the 30 h default too

  def test_filtered_cutoff_waits_for_ten_minutes(self):
    self.enable()
    off_ts = self.clock.t
    pm = PowerMonitoring()
    volts = (SHUTDOWN_FLOOR_V + HARD_FLOOR_V) / 2
    shutdown = self.drive(pm, volts, 30 * 60, off_ts=off_ts)
    assert shutdown is not None
    # the filter takes a while to fall below the floor, then the floor must hold for the full 10 minutes
    assert SHUTDOWN_FLOOR_S < shutdown < SHUTDOWN_FLOOR_S + 120

  def test_recovery_restarts_the_timer(self):
    self.enable()
    off_ts = self.clock.t
    pm = PowerMonitoring()
    volts = (SHUTDOWN_FLOOR_V + HARD_FLOOR_V) / 2
    assert self.drive(pm, volts, SHUTDOWN_FLOOR_S - 60, off_ts=off_ts) is None
    assert self.drive(pm, 14.0, 180, off_ts=off_ts) is None  # a top-up lifts it back above the floor
    assert self.drive(pm, volts, SHUTDOWN_FLOOR_S - 60, off_ts=off_ts) is None
    assert self.drive(pm, volts, 180, off_ts=off_ts) is not None

  def test_between_floor_and_stock_cutoff_stays_on(self):
    self.enable()
    off_ts = self.clock.t
    pm = PowerMonitoring()
    assert self.drive(pm, (SHUTDOWN_FLOOR_V + LOW_EVENT_V) / 2, 3600, off_ts=off_ts, dt=2) is None

  def test_hard_floor_shuts_down_at_once(self):
    self.enable()
    off_ts = self.clock.t
    pm = PowerMonitoring()
    shutdown = self.drive(pm, HARD_FLOOR_V - 1, 15 * 60, off_ts=off_ts)
    assert shutdown is not None and shutdown < SHUTDOWN_FLOOR_S
    assert shutdown == DELAY_SHUTDOWN_TIME_S + DT  # only the stock offroad delay holds it

  def test_stock_gates_still_apply(self):
    self.enable()
    pm = PowerMonitoring()
    off_ts = self.clock.t
    assert self.drive(pm, HARD_FLOOR_V - 1, 15 * 60, off_ts=off_ts, in_car=False) is None
    assert self.drive(pm, HARD_FLOOR_V - 1, 60, ignition=True, off_ts=off_ts) is None
    self.params.put_bool("DisablePowerDown", True, block=True)
    assert self.drive(pm, HARD_FLOOR_V - 1, 15 * 60, off_ts=off_ts) is None
    self.params.put_bool("DisablePowerDown", False, block=True)
    self.params.put_bool("ForcePowerDown", True, block=True)
    assert self.drive(pm, 12.6, 1, off_ts=self.clock.t) is not None
    assert self.events("low_voltage_shutdown") == []

  def test_low_voltage_shutdown_is_logged_and_alerted_once(self):
    self.enable()
    pm = PowerMonitoring()
    off_ts = self.clock.t
    self.drive(pm, HARD_FLOOR_V - 1, 10 * 60, off_ts=off_ts)
    shutdowns = self.events("low_voltage_shutdown")
    assert len(shutdowns) == 1
    assert shutdowns[0]["detail"] == f"below {HARD_FLOOR_V:.1f} V"
    alert = self.params.get(ALERT)
    assert alert is not None and "shut down" in alert["extra"] and "UTC" in alert["extra"]

  def test_monitor_failure_falls_back_to_stock(self):
    self.enable()
    pm = PowerMonitoring()
    off_ts = self.clock.t
    with mock.patch.object(pm.twelve_volt, "low_voltage_reason", side_effect=RuntimeError):
      assert self.drive(pm, 11.6, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts) == DELAY_SHUTDOWN_TIME_S + DT


class TestEvents(TwelveVoltCase):
  def test_minute_aggregates_and_ignition(self):
    self.enable()
    pm = PowerMonitoring()
    off_ts = self.clock.t
    for volts in (12.0, 12.2, 12.4):
      self.drive(pm, volts, 20, off_ts=off_ts)
    self.drive(pm, 12.6, 10, off_ts=off_ts)
    self.drive(pm, 13.9, 5, ignition=True, off_ts=off_ts)  # the drive starts: flush and stop
    minutes = [r for r in self.rows() if r["kind"] == "minute"]
    assert len(minutes) == 2
    assert (minutes[0]["v_min"], minutes[0]["v_max"], minutes[0]["ignition"]) == ("12.000", "12.400", "0")
    assert abs(float(minutes[0]["v_mean"]) - 12.2) < 0.01
    assert (minutes[1]["v_min"], minutes[1]["ignition"]) == ("12.600", "1")
    assert [e["kind"] for e in self.events()] == ["start", "stop"]
    assert self.events("stop")[0]["detail"] == "ignition on"

  def test_nothing_runs_with_ignition_on(self):
    self.enable()
    pm = PowerMonitoring()
    self.drive(pm, 10.0, 15 * 60, ignition=True, off_ts=self.clock.t)
    assert not os.path.exists(self.log_dir)
    assert self.params.get(ALERT) is None

  def test_topup_cycle(self):
    self.enable()
    pm = PowerMonitoring()
    off_ts = self.clock.t
    self.drive(pm, 12.2, 5 * 60, off_ts=off_ts)
    rise = self.clock.wall()
    self.drive(pm, 14.0, 30 * 60, off_ts=off_ts)
    fall = self.clock.wall()
    self.drive(pm, 12.2, 10 * 60, off_ts=off_ts)
    assert [e["kind"] for e in self.events()] == ["start", "topup_start", "topup_end"]
    start, end = self.events("topup_start")[0], self.events("topup_end")[0]
    # stamped when the filtered voltage crossed, which trails the step by the low-pass filter
    assert 0 <= parse(start["time_utc"]) - rise < 120
    assert 0 <= parse(end["time_utc"]) - fall < 120
    assert end["detail"].startswith("lasted ")
    assert self.params.get(ALERT) is None

  def test_short_spike_is_not_a_topup(self):
    self.enable()
    pm = PowerMonitoring()
    off_ts = self.clock.t
    self.drive(pm, 12.2, 10 * 60, off_ts=off_ts, dt=2)
    self.drive(pm, 14.0, 60, off_ts=off_ts)
    self.drive(pm, 12.2, 5 * 60, off_ts=off_ts)
    assert self.events("topup_start") == []

  def test_low_voltage_event_alerts_once_until_a_topup(self):
    self.enable()
    pm = PowerMonitoring()
    off_ts = self.clock.t
    low = (LOW_EVENT_V + SHUTDOWN_FLOOR_V) / 2
    assert self.drive(pm, low, LOW_EVENT_S + 5 * 60, off_ts=off_ts, dt=2) is None
    assert len(self.events("low_voltage")) == 1
    alert = self.params.get(ALERT)
    assert alert is not None and alert["extra"].endswith(f"below {LOW_EVENT_V:.1f} V for 10 min")
    self.drive(pm, low, 2 * LOW_EVENT_S, off_ts=off_ts, dt=2)
    assert len(self.events("low_voltage")) == 1  # still the same low stretch
    self.drive(pm, 14.0, 30 * 60, off_ts=off_ts, dt=2)
    self.drive(pm, low, 2 * LOW_EVENT_S, off_ts=off_ts, dt=2)
    assert len(self.events("low_voltage")) == 2

  def test_brief_dip_is_not_a_low_event(self):
    self.enable()
    pm = PowerMonitoring()
    off_ts = self.clock.t
    for _ in range(4):
      self.drive(pm, LOW_EVENT_V - 0.3, LOW_EVENT_S / 2, off_ts=off_ts, dt=2)
      self.drive(pm, 12.6, 5 * 60, off_ts=off_ts, dt=2)
    assert self.events("low_voltage") == []

  def test_write_errors_never_raise(self):
    with open(os.path.join(self.tmp.name, "file"), "w") as f:
      f.write("not a directory")
    monitor = TwelveVoltMonitor(os.path.join(self.tmp.name, "file", "12v"))
    for i in range(300):
      monitor.update(12.0e3, 12.0e3, False, 100. + i, WALL0 + i)


class TestRotation(OpenpilotTestCase):
  def test_size_cap_drops_the_oldest(self):
    with tempfile.TemporaryDirectory() as d:
      log = RotatingCsv(d, file_cap=400, total_cap=2000)
      for i in range(500):
        log.write(("2026-01-01T00:00:00Z", "minute", "12.000", "12.100", "12.200", "", 0, f"row {i}"))
        sizes = {name: os.path.getsize(os.path.join(d, name)) for name in os.listdir(d)}
        assert sum(sizes.values()) <= 2000
        assert max(sizes.values()) <= 400
      names = sorted(os.listdir(d))
      seqs = [int(n[4:10]) for n in names]
      assert len(names) >= 4
      assert seqs == list(range(seqs[0], seqs[0] + len(names))) and seqs[0] > 0  # contiguous, oldest gone
      with open(os.path.join(d, names[-1])) as f:
        rows = list(csv.DictReader(f))
      assert rows[-1]["detail"] == "row 499"
      for name in names:
        with open(os.path.join(d, name)) as f:
          assert f.readline().startswith("time_utc,kind,")

  def test_resumes_numbering_after_restart(self):
    with tempfile.TemporaryDirectory() as d:
      RotatingCsv(d).write(("t", "start", "", "", "", "12.000", "", ""))
      RotatingCsv(d).write(("t", "start", "", "", "", "12.000", "", ""))
      assert sorted(os.listdir(d)) == ["12v-000000.csv", "12v-000001.csv"]
