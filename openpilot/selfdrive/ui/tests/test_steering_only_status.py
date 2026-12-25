"""Steering-only consumers use sunnypilot's separate MADS status."""
import os
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from openpilot.cereal import log, custom
from openpilot.selfdrive.monitoring.policy import DriverMonitoring
from openpilot.selfdrive.monitoring.test_monitoring import _build_sm
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.tests.test_mads_ext import Rig, State
from openpilot.selfdrive.ui.soundd import check_selfdrive_timeout_alert, SELFDRIVE_STATE_TIMEOUT
from openpilot.sunnypilot.mads.helpers import rivian_steering_engaged


class TestSteeringOnlyStatus(unittest.TestCase):
  def test_status_and_timeout(self):
    with patch.dict(os.environ, SCALE="1"):
      from openpilot.selfdrive.ui.sunnypilot.ui_state import UIStateSP

    r = Rig()
    ss = log.SelfdriveState.new_message()
    sp = custom.SelfdriveStateSP.new_message()
    sp.mads.available = True
    r.sm.update(selfdriveState=ss, selfdriveStateSP=sp)
    r.sm.recv_time = {"selfdriveState": time.monotonic() - SELFDRIVE_STATE_TIMEOUT - 1}
    for cruise, steering, expected in ((False, False, "disengaged"), (True, False, "long_only"),
                                       (True, True, "engaged"), (False, True, "lat_only")):
      ss.enabled, sp.mads.enabled = cruise, steering
      self.assertEqual(UIStateSP.update_status(ss, sp, []), expected)
      self.assertEqual(check_selfdrive_timeout_alert(r.sm), cruise or steering)
    sp.mads.state = State.paused
    self.assertEqual(UIStateSP.update_status(ss, sp, []), "override")

  def test_steering_monitoring_even_when_actuation_pauses(self):
    sm = _build_sm(False, False, False, True)
    sm["selfdriveStateSP"] = SimpleNamespace(mads=SimpleNamespace(enabled=True))
    for angle in (True, False):
      r = Rig(angle=angle)
      sm["pandaStates"] = r.CP.safetyConfigs
      dm = DriverMonitoring()
      dm.run_step(sm, steering_engaged=rivian_steering_engaged(sm))
      self.assertEqual(dm.op_engaged_prev, angle)
      self.assertFalse(dm.driver_interacting)

  def test_single_off_notice(self):
    for cruise in (True, False):
      r = Rig()
      if cruise:
        r.cruise()
        self.assertTrue(r.enabled and r.mads.active)
      else:
        r.tap()
      r.step()
      am = AlertManager()
      requests = (1, 2, 1, 0, 1, 0) + (0,) * 74 + (1, 0)
      for frame, request in enumerate(requests, start=1):
        r.truck.stalk = request
        if frame == 2:
          r.truck.acc = False
        r.step()
        clear = set()
        types = r.state_machine.current_alert_types
        alerts = r.events_sp.create_alerts(types)
        r.mads.update_rivian_alerts(alerts, clear)
        alerts += r.events.create_alerts(types)
        am.add_many(frame, alerts)
        am.process_alerts(frame, clear)
        sounds = [a for a in alerts if a.audible_alert == log.SelfdriveState.AudibleAlert.disengage]
        self.assertEqual(len(sounds), int(frame == 1))
        self.assertEqual(am.current_alert.event_type == "rivianOff", frame < len(requests))
      self.assertTrue(r.mads.active)

  def test_cruise_off_notice(self):
    for end in ("pause", "toggle", "resume", "loss", "expire"):
      r = Rig(1)
      r.cruise()
      self.assertTrue(r.enabled and r.mads.active)
      r.truck.acc = False
      r.step()
      am = AlertManager()
      alerts = r.events_sp.create_alerts(r.state_machine.current_alert_types)
      r.mads.update_rivian_alerts(alerts, set())
      am.add_many(1, alerts)
      am.process_alerts(1, set())
      self.assertEqual(am.current_alert.event_type, "rivianCruiseOff")
      self.assertEqual(am.current_alert.audible_alert, log.SelfdriveState.AudibleAlert.disengage)
      if end == "expire":
        am.process_alerts(299, set())
        self.assertEqual(am.current_alert.event_type, "rivianCruiseOff")
        am.process_alerts(302, set())
      else:
        if end == "toggle":
          r.tap()
        elif end == "resume":
          r.cruise()
          self.assertTrue(r.enabled and r.mads.active)
        else:
          r.truck.brake = end == "pause"
          r.step(loss=end == "loss")
        clear = set()
        r.mads.update_rivian_alerts([], clear)
        am.process_alerts(3, clear)
      self.assertNotEqual(am.current_alert.event_type, "rivianCruiseOff", end)
