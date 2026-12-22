import calendar
import csv
import os
import time
import tempfile
from types import SimpleNamespace
from unittest import mock

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.hardware import power_monitoring, twelve_volt
from openpilot.system.hardware.power_monitoring import DELAY_SHUTDOWN_TIME_S
from openpilot.system.hardware.twelve_volt import (ALERT, FRESH_S, HARD_FLOOR_CONFIRM_S, HARD_FLOOR_V, LOW_EVENT_S, LOW_EVENT_V, PARAM,
                                                   RELIABLE_S, SHUTDOWN_FLOOR_S, SHUTDOWN_FLOOR_V, STALE_FALLBACK_S, RotatingCsv,
                                                   TwelveVoltMonitor, fresh_voltage)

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

    self.pms: list[power_monitoring.PowerMonitoring] = []
    self.report = 0

  def enable(self, on=True):
    self.params.put_bool(PARAM, on, block=True)

  def make_pm(self):
    pm = power_monitoring.PowerMonitoring()
    self.pms.append(pm)
    self.addCleanup(pm.twelve_volt.csv.close)
    return pm

  def alert(self):
    for pm in self.pms:
      assert pm.twelve_volt.csv.drain(5.)
    return self.params.get(ALERT)

  def drive(self, pms, volts, seconds, ignition=False, off_ts=None, dt=DT, monitor=True, in_car=True, fresh=True, repeat=False):
    """Run hardwared's power calls; return each PowerMonitoring's first shutdown time after off_ts (or None).

    Each tick is a new peripheralState report unless repeat=True (the same report seen again). With fresh=False the
    panda has stopped reporting: the stock filter still sees the cached voltage, the monitor gets None, as
    twelve_volt.fresh_voltage gives it."""
    pms = pms if isinstance(pms, list) else [pms]
    first: list[float | None] = [None] * len(pms)
    for _ in range(round(seconds / dt)):
      self.clock.t += dt
      if not repeat:
        self.report += 1
      for i, pm in enumerate(pms):
        pm.calculate(volts * 1e3, ignition)
        if monitor:
          pm.monitor_12v((volts * 1e3, self.report) if fresh else None, ignition)
        if pm.should_shutdown(ignition, in_car, off_ts, True) and first[i] is None:
          first[i] = self.clock.t - (off_ts or 0)
    return first if len(first) > 1 else first[0]

  def rows(self):
    for pm in self.pms:
      assert pm.twelve_volt.csv.drain(5.)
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
    stock, monitored = self.make_pm(), self.make_pm()
    off_ts = self.clock.t
    self.params.put("MaxTimeOffroad", 30, block=True)
    for volts, seconds, ignition in ((12.6, 120, True), (12.4, 200, False), (11.6, 400, False), (12.4, 100, False), (12.3, 1900, False)):
      for _ in range(round(seconds / DT)):
        self.clock.t += DT
        stock.calculate(volts * 1e3, ignition)
        monitored.calculate(volts * 1e3, ignition)
        monitored.monitor_12v((volts * 1e3, 0), ignition)
        assert stock.car_voltage_mV == monitored.car_voltage_mV
        assert stock.should_shutdown(ignition, True, off_ts, True) == monitored.should_shutdown(ignition, True, off_ts, True)
    assert not os.path.exists(self.log_dir)
    assert self.alert() is None

  def test_off_keeps_the_stock_cutoffs(self):
    pm = self.make_pm()
    off_ts = self.clock.t
    # stock: 11.6 V filtered is below the stock 11.8 V cutoff, so it shuts down as soon as the 300 s gate opens
    assert self.drive(pm, 11.6, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts) == DELAY_SHUTDOWN_TIME_S + DT

  def test_turning_it_off_stops_the_log(self):
    self.enable()
    pm = self.make_pm()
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
    stock = self.make_pm()
    assert self.drive(stock, 12.4, 3600, off_ts=off_ts, dt=60) is not None

    self.enable()
    self.clock.t = off_ts = 10_000.
    pm = self.make_pm()
    pm.car_battery_capacity_uWh = 0  # the energy estimate is not used either
    assert self.drive(pm, 12.4, 2 * 3600, off_ts=off_ts, dt=2) is None

  def test_filtered_cutoff_waits_for_ten_minutes(self):
    self.enable()
    off_ts = self.clock.t
    pm = self.make_pm()
    volts = (SHUTDOWN_FLOOR_V + HARD_FLOOR_V) / 2
    shutdown = self.drive(pm, volts, 30 * 60, off_ts=off_ts)
    assert shutdown is not None
    # the filter takes a while to fall below the floor, then the floor must hold for the full 10 minutes
    assert SHUTDOWN_FLOOR_S < shutdown < SHUTDOWN_FLOOR_S + 120

  def test_recovery_restarts_the_timer(self):
    self.enable()
    off_ts = self.clock.t
    pm = self.make_pm()
    volts = (SHUTDOWN_FLOOR_V + HARD_FLOOR_V) / 2
    assert self.drive(pm, volts, SHUTDOWN_FLOOR_S - 60, off_ts=off_ts) is None
    assert self.drive(pm, 14.0, 180, off_ts=off_ts) is None  # a top-up lifts it back above the floor
    assert self.drive(pm, volts, SHUTDOWN_FLOOR_S - 60, off_ts=off_ts) is None
    assert self.drive(pm, volts, 180, off_ts=off_ts) is not None

  def test_between_floor_and_stock_cutoff_stays_on(self):
    self.enable()
    off_ts = self.clock.t
    pm = self.make_pm()
    assert self.drive(pm, (SHUTDOWN_FLOOR_V + LOW_EVENT_V) / 2, 3600, off_ts=off_ts, dt=2) is None

  def test_hard_floor_shuts_down_at_once(self):
    self.enable()
    off_ts = self.clock.t
    pm = self.make_pm()
    shutdown = self.drive(pm, HARD_FLOOR_V - 1, 15 * 60, off_ts=off_ts)
    assert shutdown is not None and shutdown < SHUTDOWN_FLOOR_S
    assert shutdown == DELAY_SHUTDOWN_TIME_S + DT  # only the stock offroad delay holds it

  def test_stock_gates_still_apply(self):
    self.enable()
    pm = self.make_pm()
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
    pm = self.make_pm()
    off_ts = self.clock.t
    self.drive(pm, HARD_FLOOR_V - 1, 10 * 60, off_ts=off_ts)
    shutdowns = self.events("low_voltage_shutdown")
    assert len(shutdowns) == 1
    assert shutdowns[0]["detail"] == f"below {HARD_FLOOR_V:.1f} V"
    alert = self.alert()
    assert alert is not None and "shut down" in alert["extra"] and "UTC" in alert["extra"]

  def test_protection_failure_uses_the_stock_rules(self):
    self.enable()
    self.params.put("MaxTimeOffroad", 5, block=True)  # minutes
    pm = self.make_pm()
    off_ts = self.clock.t
    with mock.patch.object(pm.twelve_volt, "_protect", side_effect=RuntimeError):
      assert self.drive(pm, 12.4, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts) == DELAY_SHUTDOWN_TIME_S + DT

  def test_no_protection_update_this_tick_uses_the_stock_rules(self):
    self.enable()
    self.params.put("MaxTimeOffroad", 5, block=True)
    pm = self.make_pm()
    off_ts = self.clock.t
    assert self.drive(pm, 12.4, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts) is None
    self.clock.t += DT
    pm.calculate(12.4e3, False)
    assert pm.should_shutdown(False, True, off_ts, True)  # monitor_12v did not run: nothing to bypass with

  def test_log_failure_keeps_the_protection(self):
    self.enable()
    self.params.put("MaxTimeOffroad", 5, block=True)
    pm = self.make_pm()
    off_ts = self.clock.t
    with mock.patch.object(pm.twelve_volt, "_record", side_effect=RuntimeError):
      assert self.drive(pm, 12.4, 20 * 60, off_ts=off_ts) is None
      assert self.drive(pm, HARD_FLOOR_V - 1, 30, off_ts=off_ts) is not None

  def test_late_voltage_collapse(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    assert self.drive(pm, 14.0, DELAY_SHUTDOWN_TIME_S + 100, off_ts=off_ts) is None
    collapse = self.clock.t - off_ts
    shutdown = self.drive(pm, HARD_FLOOR_V - 0.1, 30, off_ts=off_ts)
    assert shutdown is not None and shutdown - collapse <= HARD_FLOOR_CONFIRM_S + 1

  def test_zero_blip_is_ignored(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    volts = HARD_FLOOR_V + 0.05
    assert self.drive(pm, volts, DELAY_SHUTDOWN_TIME_S + 100, off_ts=off_ts) is None
    assert self.drive(pm, 0., DT, off_ts=off_ts) is None
    assert self.drive(pm, volts, 60, off_ts=off_ts) is None
    assert self.events("low_voltage_shutdown") == [] and self.alert() is None

  def test_brief_dip_below_the_hard_floor_is_not_confirmed(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    self.drive(pm, 12.4, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts)
    for _ in range(5):
      assert self.drive(pm, HARD_FLOOR_V - 0.5, HARD_FLOOR_CONFIRM_S - 1, off_ts=off_ts) is None
      assert self.drive(pm, 12.4, 2, off_ts=off_ts) is None

  def test_implausible_values_are_ignored(self):
    self.enable()
    self.params.put("MaxTimeOffroad", 5, block=True)
    pm = self.make_pm()
    off_ts = self.clock.t
    for _ in range(40):
      for volts in (12.4, 0., 25., 3.):
        assert self.drive(pm, volts, DT, off_ts=off_ts) is None
    self.drive(pm, 12.4, 2 * 60, off_ts=off_ts)
    minutes = [r for r in self.rows() if r["kind"] == "minute"]
    assert minutes and all(r["v_min"] == r["v_max"] == "12.400" for r in minutes)
    # only bad readings from here: after the stale period the stock rules (Max Time Offroad) take over
    stale_from = self.clock.t - off_ts
    shutdown = self.drive(pm, 0., STALE_FALLBACK_S + 10, off_ts=off_ts)
    assert shutdown is not None and STALE_FALLBACK_S < shutdown - stale_from <= STALE_FALLBACK_S + 1

  def test_lost_panda_falls_back_to_stock(self):
    self.enable()
    self.params.put("MaxTimeOffroad", 5, block=True)
    pm = self.make_pm()
    off_ts = self.clock.t
    assert self.drive(pm, 12.4, 10 * 60, off_ts=off_ts) is None
    stale_from = self.clock.t - off_ts
    assert self.drive(pm, 12.4, STALE_FALLBACK_S - 10, off_ts=off_ts, fresh=False) is None  # a hiccup: still on
    shutdown = self.drive(pm, 12.4, 30, off_ts=off_ts, fresh=False)
    assert shutdown is not None and STALE_FALLBACK_S < shutdown - stale_from <= STALE_FALLBACK_S + 1
    # DisablePowerDown and ignition still hold the stock rules back
    self.params.put_bool("DisablePowerDown", True, block=True)
    assert self.drive(pm, 12.4, 30, off_ts=off_ts, fresh=False) is None

  def test_gap_with_recovery_restarts_the_shutdown_timer(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    volts = (SHUTDOWN_FLOOR_V + HARD_FLOOR_V) / 2
    assert self.drive(pm, volts, SHUTDOWN_FLOOR_S - 60, off_ts=off_ts) is None
    assert self.drive(pm, volts, 30, off_ts=off_ts, fresh=False) is None
    assert self.drive(pm, 12.4, DT, off_ts=off_ts) is None  # back above the floor after the gap: a new stretch
    assert self.drive(pm, volts, 120, off_ts=off_ts) is None  # counted again from there

  def test_flickering_low_stream_still_shuts_down(self):
    """31 s of low reports, a 3 s gap, again and again: each reconnect is reliable again, but the low stretch is one."""
    self.enable()
    self.params.put("MaxTimeOffroad", 5, block=True)  # expired below, and the energy estimate is empty
    pm = self.make_pm()
    pm.car_battery_capacity_uWh = 0
    off_ts = self.clock.t
    assert self.drive(pm, 12.4, DELAY_SHUTDOWN_TIME_S + 100, off_ts=off_ts) is None
    first_low = self.clock.t - off_ts
    volts = (SHUTDOWN_FLOOR_V + HARD_FLOOR_V) / 2
    shutdown = None
    for _ in range(round(60 * 60 / 34)):
      shutdown = shutdown or self.drive(pm, volts, 31, off_ts=off_ts)
      shutdown = shutdown or self.drive(pm, volts, 3, off_ts=off_ts, fresh=False)
      if shutdown:
        break
    assert shutdown is not None and shutdown - first_low <= SHUTDOWN_FLOOR_S + STALE_FALLBACK_S

  def test_short_gap_is_bridged(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    volts = (SHUTDOWN_FLOOR_V + HARD_FLOOR_V) / 2
    assert self.drive(pm, volts, SHUTDOWN_FLOOR_S - 60, off_ts=off_ts) is None
    assert self.drive(pm, volts, 1, off_ts=off_ts, fresh=False) is None
    assert self.drive(pm, volts, 120, off_ts=off_ts) is not None

  def test_fresh_voltage(self):
    sm = SimpleNamespace(valid={"peripheralState": True, "pandaStates": True}, recv_time={"peripheralState": 100., "pandaStates": 100.},
                         logMonoTime={"peripheralState": 7})
    assert fresh_voltage(sm, 12000, 100. + FRESH_S) == (12000, 7)
    assert fresh_voltage(sm, None, 100.) is None
    assert fresh_voltage(sm, 12000, 100. + FRESH_S + 0.1) is None  # stale peripheralState
    sm.recv_time["peripheralState"] = 105.
    assert fresh_voltage(sm, 12000, 105.) is None  # pandaStates stopped
    sm.recv_time["pandaStates"] = 105.
    sm.valid["pandaStates"] = False
    assert fresh_voltage(sm, 12000, 105.) is None
    sm.valid["pandaStates"] = True
    sm.valid["peripheralState"] = False
    assert fresh_voltage(sm, 12000, 105.) is None

  def test_sparse_low_reports_do_not_keep_it_on(self):
    self.enable()
    self.params.put("MaxTimeOffroad", 5, block=True)  # already expired below: only the 12 V rules keep it on
    pm = self.make_pm()
    off_ts = self.clock.t
    assert self.drive(pm, 12.4, 10 * 60, off_ts=off_ts) is None
    broke = self.clock.t - off_ts
    shutdown = None
    for _ in range(30):  # one low report a minute
      shutdown = shutdown or self.drive(pm, HARD_FLOOR_V - 0.1, DT, off_ts=off_ts)
      shutdown = shutdown or self.drive(pm, HARD_FLOOR_V - 0.1, 60 - DT, off_ts=off_ts, fresh=False)
    assert shutdown is not None and shutdown - broke <= STALE_FALLBACK_S + 1

  def test_bypass_needs_continuous_reports(self):
    self.enable()
    self.params.put("MaxTimeOffroad", 5, block=True)
    pm = self.make_pm()
    off_ts = self.clock.t
    assert self.drive(pm, 12.4, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts) is None
    assert self.drive(pm, 12.4, 60, off_ts=off_ts, fresh=False) is None  # in the grace after a break
    assert self.drive(pm, 12.4, RELIABLE_S + 1, off_ts=off_ts) is None  # continuous again before the grace ran out
    assert self.drive(pm, 12.4, 10 * 60, off_ts=off_ts) is None  # re-armed
    # a fresh park: the stock rules hold until the reports have run for RELIABLE_S
    self.clock.t += 1000
    pm2 = self.make_pm()
    off_ts = self.clock.t - DELAY_SHUTDOWN_TIME_S - 10  # past the stock offroad delay and the 5 min limit
    assert self.drive(pm2, 12.4, DT, off_ts=off_ts) is not None

  def test_repeated_report_counts_once(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    assert self.drive(pm, 12.4, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts) is None
    assert self.drive(pm, HARD_FLOOR_V - 0.5, DT, off_ts=off_ts) is None
    # the same report seen on every tick for twice the confirmation time is one reading, not a confirmed floor
    assert self.drive(pm, HARD_FLOOR_V - 0.5, 2 * HARD_FLOOR_CONFIRM_S, off_ts=off_ts, repeat=True) is None
    # distinct reports confirm it within the usual time (protection still acts during the grace)
    resumed = self.clock.t - off_ts
    shutdown = self.drive(pm, HARD_FLOOR_V - 0.5, 2 * HARD_FLOOR_CONFIRM_S, off_ts=off_ts)
    assert shutdown is not None and shutdown - resumed <= HARD_FLOOR_CONFIRM_S + 1

  def test_shutdown_decision_does_not_wait_for_diagnostics(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    self.drive(pm, 12.4, DELAY_SHUTDOWN_TIME_S + 10, off_ts=off_ts)
    with mock.patch.object(twelve_volt, "set_offroad_alert", side_effect=lambda *a, **k: time.sleep(0.5)) as alert, \
         mock.patch.object(RotatingCsv, "write", side_effect=lambda row: time.sleep(0.5)):
      slowest = 0.
      shutdown = None
      for _ in range(round(2 * HARD_FLOOR_CONFIRM_S / DT)):
        self.clock.t += DT
        self.report += 1
        pm.calculate((HARD_FLOOR_V - 1) * 1e3, False)
        start = time.perf_counter()
        pm.monitor_12v(((HARD_FLOOR_V - 1) * 1e3, self.report), False)
        if pm.should_shutdown(False, True, off_ts, True):
          shutdown = shutdown or self.clock.t
        slowest = max(slowest, time.perf_counter() - start)
      assert shutdown is not None and slowest < 0.2
      assert pm.twelve_volt.csv.drain(10.)
      assert alert.call_count == 1 and "shut down" in alert.call_args.kwargs["extra_text"]


class TestEvents(TwelveVoltCase):
  def test_minute_aggregates_and_ignition(self):
    self.enable()
    pm = self.make_pm()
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
    pm = self.make_pm()
    self.drive(pm, 10.0, 15 * 60, ignition=True, off_ts=self.clock.t)
    assert not os.path.exists(self.log_dir)
    assert self.alert() is None

  def test_topup_cycle(self):
    self.enable()
    pm = self.make_pm()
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
    assert self.alert() is None

  def test_short_spike_is_not_a_topup(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    self.drive(pm, 12.2, 10 * 60, off_ts=off_ts, dt=2)
    self.drive(pm, 14.0, 60, off_ts=off_ts)
    self.drive(pm, 12.2, 5 * 60, off_ts=off_ts)
    assert self.events("topup_start") == []

  def test_low_voltage_event_alerts_once_until_a_topup(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    low = (LOW_EVENT_V + SHUTDOWN_FLOOR_V) / 2
    assert self.drive(pm, low, LOW_EVENT_S + 5 * 60, off_ts=off_ts, dt=2) is None
    assert len(self.events("low_voltage")) == 1
    alert = self.alert()
    assert alert is not None and alert["extra"].endswith(f"below {LOW_EVENT_V:.1f} V for 10 min")
    self.drive(pm, low, 2 * LOW_EVENT_S, off_ts=off_ts, dt=2)
    assert len(self.events("low_voltage")) == 1  # still the same low stretch
    self.drive(pm, 14.0, 30 * 60, off_ts=off_ts, dt=2)
    self.drive(pm, low, 2 * LOW_EVENT_S, off_ts=off_ts, dt=2)
    assert len(self.events("low_voltage")) == 2

  def test_gap_resets_the_low_event(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    low = (LOW_EVENT_V + SHUTDOWN_FLOOR_V) / 2
    self.drive(pm, low, LOW_EVENT_S - 60, off_ts=off_ts, dt=2)
    self.drive(pm, low, LOW_EVENT_S, off_ts=off_ts, dt=2, fresh=False)  # ten minutes with no samples
    self.drive(pm, low, 120, off_ts=off_ts)
    assert self.events("low_voltage") == [] and self.alert() is None

  def test_ignition_flush_does_not_wait_for_the_disk(self):
    self.enable()
    pm = self.make_pm()
    off_ts = self.clock.t
    self.drive(pm, 12.4, 90, off_ts=off_ts)
    with mock.patch.object(RotatingCsv, "write", side_effect=lambda row: time.sleep(0.5)):
      start = time.perf_counter()
      pm.monitor_12v((13.9e3, 0), True)
      assert time.perf_counter() - start < 0.2
      assert pm.twelve_volt.csv.drain(5.)

  def test_brief_dip_is_not_a_low_event(self):
    self.enable()
    pm = self.make_pm()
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
      assert monitor.update((12.0e3, i), False, 100. + i, WALL0 + i) is not None
    assert monitor.csv.drain(5.)
    monitor.csv.close()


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
