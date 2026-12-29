"""Trial #110 scenarios through the native sunnypilot and Rivian state machines."""
import random
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from opendbc.car import structs
from opendbc.car.rivian.tests.harness_sim import Truck
from openpilot.cereal import log
from openpilot.selfdrive.car.car_events import CarEvents
from openpilot.selfdrive.selfdrived.events import Events, ET
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.sunnypilot.mads.helpers import get_mads_limited_brands, set_alternative_experience, set_car_specific_params
from openpilot.sunnypilot.mads.mads import ModularAssistiveDrivingSystem, EventName as E, EventNameSP as SP, State
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP


class Samples(dict):
  def __init__(self):
    panda = SimpleNamespace(safetyModel=structs.CarParams.SafetyModel.rivian, controlsAllowedLateral=True, ignitionLine=False, ignitionCan=True)
    super().__init__(pandaStates=[panda])
    self.frame = 0
    self.updated = {"pandaStates": True}
    self.recv_frame = {"pandaStates": 0}
    self.recv_time = {}
    self.valid = {"pandaStates": True}

  def publish_panda_permissions(self, safety):
    ps = self["pandaStates"][0]
    ps.controlsAllowed = safety.get_controls_allowed()
    ps.controlsAllowedLongitudinal = safety.get_controls_allowed()
    ps.controlsAllowedLateral = bool(safety.get_controls_allowed() or safety.get_controls_allowed_lateral())
    assert (ps.controlsAllowed, ps.controlsAllowedLongitudinal, ps.controlsAllowedLateral) == (
      safety.get_controls_allowed(),
      safety.get_controls_allowed(),
      bool(safety.get_controls_allowed() or safety.get_controls_allowed_lateral()),
    )


class Rig:
  def __init__(self, mode=0, unified=True, angle=True, kit=False, enabled=True):
    self.truck = Truck(angle=angle, long_kit=kit, alpha_long=kit)
    self.CP, self.CP_SP = self.truck.CP, self.truck.CP_SP
    self.params = Mock()
    self.params.get.return_value = mode
    self.params.get_bool.side_effect = {"Mads": enabled, "MadsMainCruiseAllowed": True, "MadsUnifiedEngagementMode": unified}.get
    set_car_specific_params(self.CP, self.CP_SP, self.params)
    set_alternative_experience(self.CP, self.CP_SP, self.params)
    self.truck.safety.set_mads_params(enabled, mode == 2 or not angle, mode == 1 and angle)
    self.car_events = CarEvents(self.CP)
    self.events, self.events_sp = Events(), EventsSP()
    self.sm = Samples()
    self.initialized = True
    self.enabled = False
    self.CS_prev = structs.CarState()
    self.state_machine = StateMachine()
    self.mads = ModularAssistiveDrivingSystem(self)
    self.truck.run(20)

  def step(self, *events, allowed=None, fresh=True, loss=False, expect_torque_brake_refusal=False):
    t = self.truck
    t.step(mads_enabled=self.mads.enabled, enabled=self.enabled, lat_active=self.mads.active, mads_available=self.mads.enabled_toggle,
           long_active=self.enabled and self.CP.openpilotLongitudinalControl, accel=.25, allow_refused=expect_torque_brake_refusal)
    if expect_torque_brake_refusal:
      # The unchanged torque controller sends the previous nonzero request on this edge.
      assert t.refused == [(0x160, 0)]
    cs = t.car_state
    if loss:
      cs.buttonEvents = [structs.CarState.ButtonEvent(type="lkas", pressed=False)]
    self.events.clear()
    self.events_sp.clear()
    for name in self.car_events.update(cs, self.CS_prev, structs.CarControl()).names:
      self.events.add(name)
    if cs.brakePressed:
      self.events.add(E.pedalPressed)
    for event in events:
      self.events.add(event)
    self.sm.frame += 1
    self.sm.updated["pandaStates"] = fresh
    if fresh:
      self.sm.recv_frame["pandaStates"] = self.sm.frame
      if self.sm["pandaStates"]:
        self.sm.publish_panda_permissions(t.safety)
        if allowed is not None:
          self.sm["pandaStates"][0].controlsAllowedLateral = allowed
    self.mads.check_rivian_permission(cs)
    self.enabled, _ = self.state_machine.update(self.events)
    self.mads.update(cs)
    if fresh:
      t.safety.safety_heartbeat(self.enabled)
      t.safety.safety_heartbeat_mads(self.mads.enabled)
    self.CS_prev = cs

  def tap(self, *events):
    self.truck.stalk = 1
    self.step()
    self.truck.stalk = 0
    self.step(*events)


class TestMads(unittest.TestCase):
  def test_torque_defaults_and_angle_opt_out(self):
    for kit in (False, True):
      r = Rig(angle=False, kit=kit)
      self.assertTrue(get_mads_limited_brands(r.CP, r.CP_SP, r.params))
      r.params.put.assert_called_once_with("MadsSteeringMode", 2, block=True)
      r.params.put_bool.assert_called_once_with("MadsUnifiedEngagementMode", True, block=True)
      self.assertEqual(r.CP.alternativeExperience, 3072)
      r = Rig(enabled=False, kit=kit)
      r.tap()
      self.assertFalse(r.mads.enabled or r.CS_prev.buttonEvents)
      self.assertEqual(r.CP.alternativeExperience, 0)

  def test_torque_retains_native_mismatch_handling(self):
    for kit in (False, True):
      r = Rig(angle=False, kit=kit)
      r.truck.acc = True
      r.step()
      self.assertTrue(r.enabled and r.mads.active)
      for _ in range(3):
        r.step(allowed=False)
      self.assertTrue(r.enabled and r.mads.active)
      self.assertEqual(r.mads.lateral_mismatch_counter, 0)
      r.truck.acc = False
      r.truck.brake = True
      r.step(expect_torque_brake_refusal=kit)
      self.assertFalse(r.enabled or r.mads.enabled)

  def test_angle_mismatch_even_with_mads_disabled(self):
    r = Rig(enabled=False)
    r.truck.acc = True
    r.step()
    r.step(allowed=False)
    self.assertTrue(r.enabled)
    r.step(allowed=False)
    self.assertFalse(r.enabled)
    self.assertTrue(r.events.has(E.controlsMismatch))

  def test_stalk_and_unified(self):
    for unified in (False, True):
      r = Rig(unified=unified)
      r.step()
      self.assertFalse(r.mads.enabled)
      r.tap()
      self.assertTrue(r.mads.active)
      self.assertFalse(r.enabled)
      r.tap()
      self.assertFalse(r.mads.enabled)
      r.truck.stalk = 3
      r.truck.acc = True
      r.step()
      r.truck.stalk = 0
      self.assertTrue(r.enabled)
      self.assertEqual(r.mads.active, unified)
      r.tap()
      self.assertFalse(r.enabled or r.mads.enabled)
      r.truck.acc = False
      r.step()
      self.assertFalse(r.mads.enabled or r.events_sp.has(SP.manualLongitudinalRequired))

  def test_up_ends_both_on_contact(self):
    for mode in range(3):
      for cruise in (True, False):
        for detent in (1, 2):
          r = Rig(mode, kit=True)
          t = r.truck
          if cruise:
            t.stalk = 3
            r.step()
            t.stalk = 0
            t.acc = True
            r.step()
          else:
            r.tap()
          r.step(E.laneChange)
          self.assertTrue(r.mads.active)
          t.stalk = detent
          r.step(E.laneChange)
          self.assertFalse(r.enabled or r.mads.enabled)
          self.assertFalse(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
          self.assertEqual(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
          alerts = r.events_sp.create_alerts(r.state_machine.current_alert_types)
          r.mads.update_rivian_alerts(alerts, set())
          self.assertEqual([a.alert_text_1 for a in alerts], ["RivPilot Off"])
          t.acc = False
          for t.stalk in (1, 2, 2, 1, 0):
            r.step()
            self.assertFalse(r.enabled or r.mads.enabled or r.events.has(E.controlsMismatch))
            self.assertFalse(r.events_sp.has(SP.manualSteeringRequired))
          for _ in range(74):
            r.step()
          r.tap()
          self.assertTrue(r.mads.active)
          self.assertFalse(r.enabled)
          r.tap()
          self.assertFalse(r.mads.enabled)

  def test_cancel_late_acm_and_reengage(self):
    for enabled in (True, False):
      r = Rig(enabled=enabled)
      t = r.truck
      t.acc = True
      r.step()
      for t.stalk, t.acc in ((1, True), (0, False), (0, True), (0, False)):
        r.step()
        self.assertFalse(r.enabled or r.mads.enabled)
      self.assertTrue(t.CS.grant.wait_neutral)
      t.stalk = 3
      r.step()
      t.stalk = 0
      t.acc = True
      r.step()
      self.assertTrue(r.enabled)
      self.assertEqual(r.mads.active, enabled)

  def test_up_during_brake_and_shift(self):
    for mode in range(3):
      r = Rig(mode)
      r.tap()
      r.step()
      r.truck.brake = True
      r.tap()
      r.truck.brake = False
      r.step()
      self.assertFalse(r.mads.enabled)
    for gear in (1, 2):
      r = Rig()
      r.tap()
      r.truck.gear = gear
      r.truck.stalk = 1
      r.step()
      self.assertFalse(r.mads.enabled)
      r.truck.gear = 4
      r.step()
      r.truck.stalk = 0
      r.step()
      self.assertFalse(r.mads.enabled)

  def test_low_speed_down_preserves_steering_up_cancels(self):
    for speed in (0., 1.5):
      for up in (1, 2):
        r = Rig()
        r.tap()
        r.truck.speed = speed
        for r.truck.stalk in (0, 3, 0, 4, 0):
          r.step()
          self.assertTrue(r.mads.active)
          self.assertFalse(r.enabled or r.events_sp.has(SP.manualSteeringRequired))
        r.truck.stalk = up
        r.step()
        self.assertFalse(r.enabled or r.mads.enabled)
        self.assertTrue(r.events_sp.has(SP.manualSteeringRequired))
        self.assertFalse(r.truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])

  def test_repeat_clicks_restart_neutral_time(self):
    for up in (1, 2):
      r = Rig()
      r.tap()
      r.step()
      r.truck.stalk = up
      r.step()
      r.truck.stalk = 0
      r.step()
      for idle in (10, 73):
        for _ in range(idle):
          r.step()
        r.tap()
        self.assertFalse(r.enabled or r.mads.enabled)
      for _ in range(74):
        r.step()
      r.tap()
      self.assertTrue(r.mads.active)
      self.assertFalse(r.enabled)

  def test_gear_pause_and_first_cruise_after_park(self):
    for steering in (True, False):
      r = Rig()
      t = r.truck
      if steering:
        r.tap()
      t.speed = 0.
      r.step()
      t.gear = t.gear_request = 1
      r.step()
      self.assertEqual(r.mads.state_machine.state, State.paused if steering else State.disabled)
      self.assertFalse(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      alerts = r.events_sp.create_alerts(r.state_machine.current_alert_types)
      self.assertFalse(any(a.alert_text_1 or a.audible_alert for a in alerts))
      t.gear = t.gear_request = 4
      r.step(fresh=False)
      self.assertFalse(r.mads.active)
      r.step()
      self.assertEqual(r.mads.active, steering)
      t.speed = 15.
      for _ in range(30):
        r.step()
      t.stalk = 3
      r.step()
      self.assertEqual(t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 3)
      t.stalk = 0
      t.acc = True
      r.step()
      self.assertTrue(r.enabled and r.mads.active)

  def test_brakes(self):
    for mode in range(3):
      for cruise in (True, False):
        r = Rig(mode)
        self.assertEqual(r.CP.alternativeExperience, (1024, 5120, 3072)[mode])
        r.truck.acc = cruise
        if cruise:
          r.step()
        else:
          r.tap()
        r.truck.brake = True
        r.truck.acc = False
        for _ in range(4):
          r.step()
          self.assertEqual((r.mads.enabled, r.mads.active), (mode != 2, mode == 0))
        r.truck.brake = False
        r.step()
        self.assertEqual(r.mads.active, mode != 2)

  def test_fault_precedence_and_reentry(self):
    for cruise in (True, False):
      for fault in (E.accFaulted, E.controlsMismatch, E.steerUnavailable, E.canError):
        r = Rig(1)
        r.tap()
        r.truck.acc = cruise
        r.step()
        r.truck.brake = True
        r.step(fault)
        self.assertFalse(r.enabled or r.mads.enabled)
        self.assertTrue(ET.IMMEDIATE_DISABLE in r.state_machine.current_alert_types)
        r.truck.brake = False
        r.step()
        self.assertFalse(r.mads.enabled)

  def test_blocked_entry_and_override(self):
    r = Rig()
    r.tap(E.accFaulted)
    self.assertFalse(r.mads.enabled)
    r.tap()
    r.step(E.steerOverride)
    self.assertEqual(r.mads.state_machine.state, State.overriding)
    r.step()
    self.assertEqual(r.mads.state_machine.state, State.enabled)
    r.step(E.commIssue)
    self.assertEqual(r.mads.state_machine.state, State.softDisabling)
    for _ in range(300):
      r.step(E.commIssue)
    self.assertFalse(r.mads.enabled)

  def test_loss_on_edge_and_while_paused(self):
    for pause in (True, False):
      r = Rig(1)
      if pause:
        r.tap()
        r.truck.brake = True
        r.step()
        self.assertEqual(r.mads.state_machine.state, State.paused)
      else:
        r.truck.acc = True
      r.step(loss=True)
      self.assertFalse(r.enabled or r.mads.enabled)
      r.truck.brake = False
      r.step()
      self.assertFalse(r.enabled or r.mads.enabled)

  def test_permission_with_and_without_acc(self):
    for cruise in (True, False):
      for loss in ("denied", "missing", "timeout", "restart", "echo"):
        r = Rig()
        r.tap()
        r.truck.acc = cruise
        r.step()
        if loss == "denied":
          r.step(allowed=False)
          for _ in range(10):
            r.step(fresh=False)
          r.step(allowed=True)
          r.step(allowed=False)
          self.assertTrue(r.mads.active)
          r.step(allowed=False)
        elif loss == "timeout":
          for _ in range(26):
            r.step(fresh=False)
        elif loss == "echo":
          r.step(loss=True)
        else:
          if loss == "missing":
            r.sm["pandaStates"] = []
          else:
            r.sm["pandaStates"][0].safetyModel = structs.CarParams.SafetyModel.silent
          r.step()
        self.assertFalse(r.enabled or r.mads.enabled)
        self.assertTrue(r.events.has(E.controlsMismatch))

  def test_shutdown_idle_refusal_either_order(self):
    for paused in (True, False):
      for refusal_first in (True, False):
        r = Rig(1)
        t = r.truck
        t.acc = not paused
        if paused:
          r.tap()
          t.brake = True
        t.speed = 0.
        r.step()
        self.assertTrue(r.mads.enabled)
        self.assertEqual(r.mads.active, not paused)
        ps = r.sm["pandaStates"][0]
        idle = t._msg("pt", "ACM_lkaHbaCmd", 192, {"ACM_lkaActToi": 0, "ACM_lkaStrToqReq": 0})
        if refusal_first:
          t.echo = [idle]
          r.step()
          self.assertFalse(t.CS.torque_tx_refused or r.events.has(E.controlsMismatch))
          self.assertTrue(r.mads.enabled)
        ps.ignitionCan = False
        if refusal_first:
          ps.safetyModel = structs.CarParams.SafetyModel.noOutput
          r.step(E.controlsMismatch, loss=True)
        else:
          r.step()
        self.assertFalse(r.enabled or r.mads.enabled or r.events.has(E.controlsMismatch))
        t.echo = [idle]
        ps.safetyModel = structs.CarParams.SafetyModel.noOutput
        r.step(E.controlsMismatch, loss=True)
        self.assertFalse(r.enabled or r.mads.enabled or r.events.has(E.controlsMismatch))
        self.assertFalse(r.events.create_alerts(r.state_machine.current_alert_types))
        self.assertFalse(r.events_sp.create_alerts(r.state_machine.current_alert_types))

  def test_shutdown_requires_known_fresh_ignition_off(self):
    for fault in ("line", "can", "unknown", "invalid", "stale", "empty", "extra", "silent"):
      r = Rig()
      r.tap()
      r.truck.speed = 0.
      r.truck.gear = 1
      ps = r.sm["pandaStates"][0]
      ps.ignitionCan = fault == "can"
      ps.ignitionLine = fault == "line"
      ps.safetyModel = structs.CarParams.SafetyModel.noOutput
      if fault == "unknown":
        ps.ignitionCan = None
      elif fault == "empty":
        r.sm["pandaStates"] = []
      elif fault == "extra":
        r.sm["pandaStates"].append(ps)
      elif fault == "silent":
        ps.safetyModel = structs.CarParams.SafetyModel.silent
      elif fault == "invalid":
        r.sm.valid["pandaStates"] = False
      elif fault == "stale":
        r.sm.frame += 26
      r.step(fresh=fault != "stale", loss=True)
      self.assertTrue(r.events.has(E.controlsMismatch), fault)
      self.assertTrue(ET.IMMEDIATE_DISABLE in r.state_machine.current_alert_types)

  def test_moving_permission_loss_is_immediate(self):
    for fault in ("unplug", "mode", "ignition", "torque", "active", "angle"):
      r = Rig()
      r.tap()
      r.step()
      t = r.truck
      ps = r.sm["pandaStates"][0]
      if fault == "unplug":
        r.sm["pandaStates"] = []
      elif fault == "mode":
        ps.safetyModel = structs.CarParams.SafetyModel.noOutput
      elif fault == "ignition":
        ps.ignitionCan = False
      elif fault == "angle":
        t.echo = [t._msg("pt", "ACM_SteeringControl", 192, {"ACM_EacEnabled": 1})]
      else:
        t.echo = [t._msg("pt", "ACM_lkaHbaCmd", 192, {"ACM_lkaActToi": int(fault == "active"), "ACM_lkaStrToqReq": int(fault == "torque")}),
                  t._msg("pt", "ACM_lkaHbaCmd", 192, {"ACM_lkaActToi": 0, "ACM_lkaStrToqReq": 0})]
      r.step()
      self.assertFalse(r.mads.enabled, fault)
      self.assertTrue(r.events.has(E.controlsMismatch), fault)
      alerts = r.events.create_alerts(r.state_machine.current_alert_types)
      self.assertTrue(any(a.audible_alert == log.SelfdriveState.AudibleAlert.warningImmediateSystem for a in alerts), fault)
      ps.ignitionCan = True
      r.step()
      self.assertFalse(r.mads.enabled)

  def test_parking_and_faults(self):
    for event in (E.doorOpen, E.seatbeltNotLatched, E.wrongGear, E.reverseGear):
      r = Rig()
      r.tap()
      r.truck.speed = 0.
      r.step(event)
      self.assertEqual(r.mads.state_machine.state, State.paused)
      r.step()
      self.assertTrue(r.mads.active)
    r = Rig()
    r.tap()
    r.step(E.wrongGear)
    self.assertEqual(r.mads.state_machine.state, State.softDisabling)
    r.step(E.parkBrake)
    self.assertFalse(r.mads.enabled)

  def test_stale_car_state_and_loss_during_soft_disable(self):
    r = Rig()
    r.tap()
    r.tap()
    r.events.clear()
    r.events_sp.clear()
    r.mads.update(r.CS_prev)
    self.assertFalse(r.mads.enabled)
    for _ in range(75):
      r.step()
    r.tap()
    self.assertTrue(r.mads.active)
    r.step(E.commIssue)
    r.step(loss=True)
    self.assertFalse(r.mads.enabled)

  def test_acc_exclusions(self):
    r = Rig()
    r.step(E.buttonEnable, E.accFaulted)
    self.assertFalse(r.mads.enabled)
    r.tap()
    for event in (E.buttonCancel, E.belowEngageSpeed, E.speedTooLow, E.cruiseDisabled, E.manualRestart):
      r.step(event)
      self.assertTrue(r.mads.active)

  def test_resume_needs_a_fresh_grant(self):
    for engaged in (True, False):
      r = Rig(1)
      r.tap()
      r.truck.brake = True
      r.step()
      r.truck.safety.safety_heartbeat_mads(engaged)
      r.truck.brake = False
      r.step(fresh=False)
      self.assertFalse(r.mads.active)
      r.step()
      self.assertEqual(r.mads.active, engaged)
      r.step()
      self.assertEqual(r.mads.enabled, engaged)

  def test_random_agreement(self):
    rng = random.Random(110)
    for mode in range(3):
      for kit in (False, True):
        r = Rig(mode, kit=kit)
        t = r.truck
        for i in range(5000):
          if rng.random() < .02:
            t.brake = not t.brake
          if t.brake:
            t.acc = False
          elif rng.random() < .02:
            t.acc = not t.acc
          t.stalk = 1 if rng.random() < .03 else (3 if t.acc and not r.enabled else 0)
          r.step(fresh=i % 10 == 0)
          if i % 100 == 0:
            t.safety.safety_heartbeat_check()
          if t.CS.grant.cancel:
            self.assertFalse(r.enabled or r.mads.enabled)
            t.acc = False
          else:
            self.assertEqual(r.enabled, t.acc)
          if r.mads.active:
            self.assertTrue(r.mads.enabled)
            self.assertTrue(t.safety.get_controls_allowed() or t.safety.get_controls_allowed_lateral(), (mode, kit, i))
