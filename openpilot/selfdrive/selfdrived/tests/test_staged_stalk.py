import itertools
import random
import unittest
from unittest.mock import Mock, patch

from opendbc.car import structs
from opendbc.car.rivian.stalk import ACC_MIN_ENGAGE_SPEED
from opendbc.car.rivian.tests.harness_sim import Truck
from opendbc.safety import ALTERNATIVE_EXPERIENCE as AE
from openpilot.cereal import custom, log
from openpilot.common.params import ParamKeyFlag, Params
from openpilot.selfdrive.car.car_events import CarEvents
from openpilot.selfdrive.car.rivian_ext import RivianHarness
from openpilot.selfdrive.controls.lib.longcontrol import LongControl
from openpilot.selfdrive.selfdrived.events import ET, Events
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.selfdrive.selfdrived.tests.test_mads_ext import Samples
from openpilot.sunnypilot.mads.helpers import set_alternative_experience
from openpilot.sunnypilot.mads.mads import EventName as E, ModularAssistiveDrivingSystem, State
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP


class StagedRig:
  def __init__(self, staged=True, brake_mode=0, kit=True, angle=True, mads=True):
    self.truck = Truck(angle=angle, long_kit=kit, alpha_long=kit, check_safety=True)
    t = self.truck
    self.CP, self.CP_SP = t.CP, t.CP_SP
    self.settings = {"Mads": mads, "MadsUnifiedEngagementMode": True, "RivianStagedStalkEngagement": staged}
    self.params = Mock()
    self.params.get_bool.side_effect = lambda key: self.settings.get(key, False)
    self.params.get.return_value = brake_mode
    set_alternative_experience(self.CP, self.CP_SP, self.params)
    t.safety.set_alternative_experience(self.CP.alternativeExperience)
    t.safety.safety_mads_alternative_experience()
    with patch("openpilot.selfdrive.car.rivian_ext.messaging.SubMaster"), patch("openpilot.selfdrive.car.rivian_ext.msgq.sub_sock"):
      self.harness = RivianHarness(t.CI, self.params) if angle else None
    self.car_events = CarEvents(self.CP)
    self.events, self.events_sp = Events(), EventsSP()
    self.sm = Samples()
    self.initialized = True
    self.enabled = False
    self.CS_prev = structs.CarState()
    self.state_machine = StateMachine()
    self.mads = ModularAssistiveDrivingSystem(self)
    self.lo = LongControl(self.CP, self.CP_SP)
    self.lat_active = self.cancel = False
    self.relay = 0
    self.accel = 0.0
    self.alerts: list[str] = []
    t.run(20)

  def step(self, request=0, *extra_events, should_stop=False, stock_brake_cancel=True):
    t = self.truck
    t.stalk = request
    if t.brake and stock_brake_cancel:
      t.acc = False
    self.lat_active = self.mads.active
    self.cancel = self.CS_prev.cruiseState.enabled and not self.enabled
    accel = float(self.lo.update(self.enabled, self.CS_prev, 0.5, should_stop, (-3.5, 2.0)))
    t.step(
      mads_enabled=self.mads.enabled,
      enabled=self.enabled,
      lat_active=self.lat_active,
      mads_available=True,
      long_active=self.enabled,
      accel=accel,
      long_state=self.lo.long_control_state,
      cancel=self.cancel,
      curvature=0.004,
    )
    assert not t.refused
    cs = t.car_state
    assert self.harness is not None
    self.harness.update_state(cs)
    self.relay = t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"]
    self.accel = t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"]

    self.events.clear()
    self.events_sp.clear()
    self.events.add_from_msg(self.car_events.update(cs, self.CS_prev, structs.CarControl()).to_msg())
    for event in extra_events:
      self.events.add(event)
    if cs.brakePressed and (not self.CS_prev.brakePressed or not cs.standstill):
      self.events.add(E.pedalPressed)

    self.sm.frame += 1
    fresh = self.sm.frame % 10 == 0
    self.sm.updated["pandaStates"] = fresh
    if fresh:
      self.sm.recv_frame["pandaStates"] = self.sm.frame
      ps = self.sm["pandaStates"][0]
      ps.controlsAllowedLateral = t.safety.get_controls_allowed_lateral()
      if not self.mads.staged_stalk:
        ps.controlsAllowedLateral |= t.safety.get_controls_allowed()
    self.mads.check_rivian_permission(cs)
    self.enabled, _ = self.state_machine.update(self.events)
    self.mads.update(cs)
    alerts = self.events_sp.create_alerts(self.state_machine.current_alert_types)
    self.mads.update_rivian_alerts(alerts, set())
    self.alerts = [alert.alert_text_1 for alert in alerts if alert.alert_text_1]
    self.CS_prev = cs
    t.CC.openpilot_engageable = not (self.events.contains(ET.NO_ENTRY) or self.events_sp.contains(ET.NO_ENTRY))
    if fresh:
      t.safety.safety_heartbeat(self.enabled)
      t.safety.safety_heartbeat_mads(self.mads.enabled)
      t.safety.safety_heartbeat_check()

    # Model an ACM reading the relayed VDM, with status acknowledged on the next cycle.
    if self.relay == 1:
      t.acc = False
    elif self.relay in (3, 4) and not t.brake and not t.acm_supervisor and t.gear == t.gear_request == 4:
      if t.speed >= ACC_MIN_ENGAGE_SPEED:
        t.acc = True
      if self.relay == 4 and t.acc:
        t.acc_hold = False

  def mode(self):
    return self.enabled, self.mads.enabled

  def start(self, mode):
    for request in {0: (0,), 1: (1, 0), 2: (3, 0), 3: (4, 0)}[mode]:
      self.step(request)
    self.step()

  def eac_enabled(self):
    return bool(self.truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])


class TestStagedStalk(unittest.TestCase):
  def test_param_and_drive_snapshot(self):
    params = Params()
    self.assertFalse(params.get_default_value("RivianStagedStalkEngagement"))
    for flag in (ParamKeyFlag.PERSISTENT, ParamKeyFlag.BACKUP):
      self.assertIn(b"RivianStagedStalkEngagement", params.all_keys(flag))
    for staged, brake_mode, kit, angle, mads in (
      (False, 0, True, True, True),
      (True, 0, False, True, True),
      (True, 0, True, False, True),
      (True, 0, True, True, False),
      (True, 0, True, True, True),
    ):
      r = StagedRig(staged, brake_mode, kit, angle, mads)
      expected = staged and kit and angle and mads
      self.assertEqual(bool(r.CP.alternativeExperience & AE.RIVIAN_STAGED_STALK), expected)
      self.assertEqual(r.mads.staged_stalk, expected)
      if angle:
        assert r.harness is not None
        self.assertEqual(r.truck.CS.grant.staged, expected)
        self.assertEqual(r.truck.CS.resume_enabled, expected)
        r.settings["RivianStagedStalkEngagement"] = not staged
        r.settings["RivianResumeEnabled"] = True
        r.harness.read_params()
        r.mads.read_params()
        self.assertEqual(r.truck.CS.grant.staged, expected)
        self.assertEqual(r.mads.unified_engagement_mode, not expected)
        self.assertTrue(r.truck.CS.resume_enabled)

  def test_mode_selection_matrix(self):
    from openpilot.selfdrive.ui.sunnypilot.ui_state import UIStateSP

    actions = ((1,), (2,), (3,), (4,), (3, 4), (4,) * 50, (4,) * 150, (3, 4, 3))
    for start, gesture in itertools.product(range(4), actions):
      with self.subTest(start=start, gesture=gesture[:3], frames=len(gesture)):
        r = StagedRig()
        r.start(start)
        t = r.truck
        speed = t.CS.set_speed
        texts = []
        relays = []
        for request in (*gesture, 0, 0, 0):
          r.step(request)
          relays.append(r.relay)
          texts.extend(r.alerts)
          if start >= 2 and gesture != (2,):
            self.assertTrue(r.enabled and t.car_state.cruiseState.enabled and t.acc)
            self.assertFalse(r.cancel)
            self.assertEqual(t.CS.set_speed, speed)
        expected = {1: (start >= 2, True), 2: (False, False), 3: (True, False), 4: (True, True)}[max(gesture)]
        self.assertEqual(r.mode(), expected)
        self.assertEqual(r.lat_active, expected[1])
        self.assertEqual(r.eac_enabled(), expected[1])
        ss = log.SelfdriveState.new_message(enabled=r.enabled)
        sp = custom.SelfdriveStateSP.new_message(mads={"available": True, "enabled": r.mads.enabled})
        status = {(False, False): "disengaged", (False, True): "lat_only", (True, False): "long_only", (True, True): "engaged"}
        self.assertEqual(UIStateSP.update_status(ss, sp, []), status[expected])
        if start >= 2 and gesture != (2,):
          self.assertEqual(set(relays), {0})
        if gesture == (2,):
          self.assertEqual(texts.count("RivPilot Off"), int(start != 0))
          if start >= 2:
            self.assertIn(1, relays)
        else:
          self.assertNotIn("RivPilot Off", texts)
        if gesture == (3,) and start in (1, 3):
          self.assertEqual(texts.count("Automatic Lane Centering is OFF"), 1)

  def test_long_only_permissions_and_down_one_release_boundary(self):
    r = StagedRig()
    t = r.truck
    r.step(3)
    self.assertEqual(r.relay, 3)
    for _ in range(1000):
      r.step()
      self.assertEqual(r.mode(), (True, False))
      self.assertFalse(r.eac_enabled() or r.events.has(E.controlsMismatch) or r.cancel)
      self.assertTrue(t.safety.get_controls_allowed())
      self.assertFalse(t.safety.get_controls_allowed_lateral())
    r.step(4)
    for request in (4, 3, 3, 0):
      r.step(request)
      self.assertTrue(r.lat_active and r.eac_enabled())
    r.step(3)  # one neutral frame was sufficient to re-arm
    self.assertTrue(r.lat_active and r.eac_enabled())
    r.step()
    self.assertEqual(r.mode(), (True, False))
    self.assertEqual(r.mads.state_machine.state, State.disabled)
    self.assertEqual(r.alerts, ["Automatic Lane Centering is OFF"])
    for _ in range(1000):
      r.step()
      self.assertEqual(r.mode(), (True, False))
      self.assertFalse(r.eac_enabled() or r.events.has(E.controlsMismatch) or r.cancel)
    self.assertFalse(t.safety.get_controls_allowed_lateral())

  def test_long_only_can_reenter_after_permission_loss(self):
    r = StagedRig()
    r.start(2)
    t = r.truck
    t.speed_vdm = t.speed + 3
    r.step()
    self.assertTrue(r.events.has(E.controlsMismatch))
    self.assertEqual(r.mode(), (False, False))
    self.assertEqual(r.accel, 0)
    r.step()
    t.speed_vdm = None
    for _ in range(10):
      r.step()
    r.start(2)
    self.assertEqual(r.mode(), (True, False))
    self.assertGreater(r.accel, 0)

  def test_cancel_and_up_rearm(self):
    r = StagedRig()
    r.start(3)
    for request in (1, 2, 1, 3, 4, 0):
      r.step(request)
      if request == 2:
        self.assertEqual(r.mode(), (False, False))
        self.assertFalse(r.eac_enabled())
    for idle in (0, 73, 74):
      for _ in range(idle):
        r.step()
      r.step(1)
      r.step()
      self.assertEqual(r.mode(), (False, idle == 74))
    r.step(1)
    r.step()
    self.assertEqual(r.mode(), (False, True))

  def test_up_one_release_after_provisional_permission_expires(self):
    r = StagedRig()
    r.start(2)
    for _ in range(60):
      r.step(1)
      self.assertEqual(r.mode(), (True, False))
      self.assertEqual(r.relay, 0)
    self.assertFalse(r.truck.safety.get_controls_allowed_lateral())
    r.step()
    self.assertEqual(r.mode(), (True, True))
    r.step()
    self.assertTrue(r.eac_enabled())

  def test_no_entry_and_refused_acm(self):
    for request, fault in itertools.product((3, 4), ("noEntry", "radar", "acm", "lowSpeed", "gear", "stopped")):
      with self.subTest(request=request, fault=fault):
        r = StagedRig()
        t = r.truck
        if fault == "gear":
          t.gear_request = 2
        if fault in ("lowSpeed", "stopped"):
          t.speed = 4.0 if fault == "lowSpeed" else 0.0
        if fault == "radar":
          t.send_tracks = False
        if fault == "acm":
          t.acm_supervisor = 3
        for _ in range(100):
          r.step(0, *((E.doorOpen,) if fault == "noEntry" else ()))
        r.step(request)
        self.assertEqual(r.relay, request if fault in ("acm", "lowSpeed") else 0)
        not_ready = t.car_state.carNotReady
        for _ in range(120):
          r.step()
          not_ready |= t.car_state.carNotReady
          self.assertEqual(r.mode(), (False, False))
          self.assertFalse(t.acc or r.eac_enabled())
        self.assertEqual(not_ready, fault in ("noEntry", "radar", "acm", "lowSpeed"))

  def test_brake_modes(self):
    for start, mode, stock_cancel in itertools.product((2, 3), range(3), (False, True)):
      with self.subTest(start=start, mode=mode, stock_cancel=stock_cancel):
        r = StagedRig(brake_mode=mode)
        r.start(start)
        for _ in range(10):
          r.step()
        t = r.truck
        t.brake = True
        r.step(stock_brake_cancel=stock_cancel)
        self.assertFalse(r.enabled or t.safety.get_controls_allowed() or r.accel)
        self.assertEqual(r.mads.active, start == 3 and mode == 0)
        self.assertEqual("Cruise Off, Steering Stays On" in r.alerts, start == 3 and mode == 0)
        for request in (0, 1, 0, 4, 0):
          r.step(request)
          self.assertFalse(r.enabled)
          self.assertEqual(r.mads.active, start == 3 and mode == 0)
        t.brake = False
        for _ in range(20):
          r.step()
        self.assertEqual(r.mode(), (False, start == 3 and mode != 2))
        self.assertEqual(r.eac_enabled(), start == 3 and mode != 2)

  def test_hold_resume_at_exactly_fifty_frames(self):
    r = StagedRig()
    t = r.truck
    r.start(3)
    t.CS.set_speed = 29
    for request in (2, 0, 0):
      r.step(request)
    self.assertEqual(t.CS.last_active_set_speed, 29)

    for _ in range(20):
      r.step(4)
    r.step()
    self.assertEqual(r.mode(), (True, True))
    current_speed = r.CS_prev.vEgoCluster
    self.assertEqual(t.CS.set_speed, current_speed)
    self.assertEqual(t.CS.last_active_set_speed, 29)
    for request in (2, 0, 0):
      r.step(request)
    self.assertEqual(r.mode(), (False, False))
    t.speed = 15
    for _ in range(120):
      r.step()
    for _ in range(49):
      r.step(4)
      self.assertEqual(t.CS.set_speed, r.CS_prev.vEgoCluster)
    r.step(4)
    self.assertEqual(t.CS.set_speed, current_speed)
    self.assertIsNone(t.CS.last_active_set_speed)
    t.CS.set_speed = 18
    for _ in range(100):
      r.step(4)
      self.assertEqual(t.CS.set_speed, 18)
    r.step()
    for _ in range(150):
      r.step(4)
      self.assertEqual(t.CS.set_speed, 18)
    self.assertEqual(r.mode(), (True, True))

  def test_stop_and_go_uses_physical_hold_and_normal_longcontrol(self):
    r = StagedRig()
    t = r.truck
    r.start(3)
    t.CS.last_active_set_speed = 29
    t.speed = 0
    t.acc_hold = True
    for _ in range(100):
      r.step(should_stop=True)
    for _ in range(25):
      r.step()
      self.assertLess(r.accel, 0)
    self.assertTrue(t.car_state.cruiseState.standstill)
    r.step(4)
    self.assertEqual(r.relay, 4)
    self.assertLess(r.accel, 0)
    r.step(4)
    self.assertFalse(t.car_state.cruiseState.standstill)
    for _ in range(18):
      r.step(4)
      self.assertLess(r.accel, 0)
    for _ in range(30):
      r.step(4)
    self.assertGreater(r.accel, 0)
    self.assertEqual(t.CS.set_speed, 29)
    self.assertEqual(r.mode(), (True, True))

  def test_randomized_real_safety_agreement(self):
    gestures = ((0,), (1, 0), (1, 2, 1, 0), (3, 0), (4, 3, 0), (3, 4, 3, 0), (4, 0))
    for staged, seed in itertools.product((False, True), range(4)):
      rng = random.Random(seed)
      r = StagedRig(staged, brake_mode=seed % 3)
      t = r.truck
      sequence = []
      previous = 0
      for frame in range(5000):
        if not sequence:
          sequence = list(rng.choice(gestures)) + [0] * rng.randrange(1, 20)
          if rng.random() < 0.08:
            t.brake = not t.brake
          t.gear_request = rng.choice((2, 4)) if not any(r.mode()) else 4
        request = sequence.pop(0)
        cruise, lateral = r.mode()
        old_speed = t.CS.set_speed
        r.step(request)
        detail = staged, seed, frame, previous, request
        if r.eac_enabled() or t.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"]:
          self.assertTrue(r.lat_active, detail)
        self.assertFalse(r.enabled and not t.car_state.cruiseState.enabled, detail)
        self.assertFalse(r.events.has(E.controlsMismatch), detail)
        if not any((cruise, lateral)) and t.CS.stalk_gear_operation:
          self.assertEqual(r.mode(), (False, False), detail)
        if staged:
          if request == 2:
            self.assertEqual(r.mode(), (False, False), detail)
          if cruise and request in (1, 4) and not t.brake:
            self.assertTrue(r.enabled and t.acc and not r.cancel, detail)
            self.assertGreaterEqual(t.CS.set_speed, old_speed, detail)
          if lateral and not r.mads.enabled and not t.brake:
            self.assertTrue(request == 2 or (request == 0 and previous == 3), detail)
          if r.mads.active:
            self.assertTrue(t.safety.get_controls_allowed_lateral(), detail)
        previous = request
