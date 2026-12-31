import itertools
import os
import random
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast
from unittest.mock import Mock, patch

from opendbc.car import DT_CTRL, structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.rivian import stalk
from opendbc.car.rivian.lateral_grant import DOWN_NEUTRAL_REARM_NS, REARM_NEUTRAL_NS, UP_CLICK_WINDOW_NS
from opendbc.car.rivian.stalk import ACC_MIN_ENGAGE_SPEED, ACM_ENGAGE_WINDOW_NS, LATERAL_ENGAGE_MIN_SPEED_MS, LATERAL_SPEED_SAMPLES, STALK_FRAME_GAP_NS
from opendbc.car.rivian.tests.harness_sim import DT_NS, Truck, decode
from opendbc.safety import ALTERNATIVE_EXPERIENCE as AE
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.cereal import custom, log
from openpilot.cereal.messaging import SubMaster
from openpilot.common.params import ParamKeyFlag, Params
from openpilot.selfdrive.car.car_events import CarEvents
from openpilot.selfdrive.car.rivian_ext import RivianHarness
from openpilot.selfdrive.controls.lib.longcontrol import LongControl
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import ET, Events
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.selfdrive.selfdrived.tests.test_mads_ext import Rig, Samples
from openpilot.selfdrive.ui.soundd import SAMPLE_RATE, Soundd, sound_list
from openpilot.sunnypilot.mads.helpers import set_alternative_experience
from openpilot.sunnypilot.mads.mads import EventName as E, EventNameSP as SP, ModularAssistiveDrivingSystem, State
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
from openpilot.sunnypilot.system.params_migration import migrate_staged_stalk_default
from openpilot.system.manager import manager

AudibleAlert = log.SelfdriveState.AudibleAlert

STAGED_KEY = "RivianStagedStalkEngagement"
MIGRATED_KEY = "RivianStagedStalkDefaultMigrated"


class StagedRig:
  def __init__(self, staged=True, brake_mode=0, kit=True, angle=True, mads=True, acm_delay=1, tx_delay=0, acm_cancel_delay=None):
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
    self.enabled = self.active = False
    self.CS_prev = structs.CarState()
    self.state_machine = StateMachine()
    self.mads = ModularAssistiveDrivingSystem(self)
    self.lo = LongControl(self.CP, self.CP_SP)
    self.lat_active = self.cancel = False
    self.relay = 0
    self.deliver_stalk = True
    self.accel = 0.0
    self.AM = AlertManager()
    self.alert_sounds: list[int] = []
    self.alerts: list[str] = []
    self.alert_reasons: list[str] = []
    t.run(20)
    self.sm.publish_panda_permissions(t.safety)
    t.tx_delay = tx_delay
    self.acm_delay = acm_delay
    self.acm_cancel_delay = acm_delay if acm_cancel_delay is None else acm_cancel_delay
    self.acm_transition: tuple[int, bool] | None = None
    self.unanswered_acc_cycles = 0
    self.acm_fault = False
    self.acm_refusal: str | None = None

  def step(self, request=0, *extra_events, should_stop=False, stock_brake_cancel=True,
           drop_stalk=False, drop_car_state=False, allowed=None, allow_refused=False, now_ns=None):
    t = self.truck
    t.stalk = request
    if t.brake and stock_brake_cancel:
      t.acc = False
      self.acm_transition = None
    # Match the published MADS availability and controlsd's lateral actuator gate.
    mads_available = self.mads.enabled_toggle
    cs = self.CS_prev
    standstill = abs(cs.vEgo) <= max(self.CP.minSteerSpeed, 0.3) or cs.standstill
    lat_active = self.mads.active if mads_available else self.active
    self.lat_active = lat_active and not cs.steerFaultTemporary and not cs.steerFaultPermanent and (not standstill or self.CP.steerAtStandstill)
    self.cancel = self.CS_prev.cruiseState.enabled and not self.enabled
    accel = float(self.lo.update(self.enabled, self.CS_prev, 0.5, should_stop, (-3.5, 2.0)))
    t.step(
      mads_enabled=self.mads.enabled,
      enabled=self.enabled,
      lat_active=self.lat_active,
      mads_available=mads_available,
      long_active=self.enabled,
      accel=accel,
      long_state=self.lo.long_control_state,
      cancel=self.cancel,
      curvature=0.004,
      drop_stalk=drop_stalk,
      allow_refused=allow_refused,
      now_ns=now_ns,
    )
    if self.mads.staged_stalk and not allow_refused:
      angle = t.sent_values("ACM_SteeringControl")
      torque = t.sent_values("ACM_lkaHbaCmd", 0)
      steering_requested = (angle and angle["ACM_EacEnabled"]) or (torque and (torque["ACM_lkaActToi"] or torque["ACM_lkaStrToqReq"]))
      assert not steering_requested or t.safety.get_controls_allowed_lateral()
      assert not t.refused
    cs = t.car_state
    assert self.harness is not None
    self.acm_refusal = t.CC.engage_request_refused
    self.harness.update_state(cs)
    relay = t.sent_values("VDM_AdasSts", 2)
    longitudinal = t.sent_values("ACM_longitudinalRequest")
    self.relay = relay["VDM_UserAdasRequest"] if relay else 0
    self.accel = longitudinal["ACM_AccelerationRequest"] if longitudinal else 0

    self.events.clear()
    self.events_sp.clear()
    self.events.add_from_msg(self.car_events.update(cs, self.CS_prev, structs.CarControl()).to_msg())
    for event in extra_events:
      self.events.add(event)
    if cs.brakePressed and (not self.CS_prev.brakePressed or not cs.standstill):
      self.events.add(E.pedalPressed)

    self.sm.frame += 1
    fresh = self.sm.frame % 10 == 0 or allowed is not None
    self.sm.updated["pandaStates"] = fresh
    if fresh:
      self.sm.recv_frame["pandaStates"] = self.sm.frame
      self.sm.publish_panda_permissions(t.safety)
      if allowed is not None:
        # Inject a denied longitudinal report after checking the simulated wire fields.
        ps = self.sm["pandaStates"][0]
        ps.controlsAllowed = ps.controlsAllowedLongitudinal = allowed
    if not drop_car_state:
      self.mads.check_rivian_permission(cs)
      self.enabled, self.active = self.state_machine.update(self.events)
      self.mads.update(cs)
      types = self.state_machine.current_alert_types
      args = [self.CP, cs, self.sm, False, self.state_machine.soft_disable_timer, log.LongitudinalPersonality.standard]
      alerts = self.events_sp.create_alerts(types, args)
      self.mads.update_rivian_alerts(alerts, set())
      alerts += self.events.create_alerts(types, args)
      self.alerts = [alert.alert_text_1 for alert in alerts if alert.alert_text_1]
      self.alert_reasons = [alert.alert_text_2 for alert in alerts if alert.alert_text_2]
      update_test_alerts(self, cs, self.AM)
      self.alert_sounds.append(self.AM.current_alert.audible_alert)
      self.CS_prev = cs
      t.CC.openpilot_engageable = not (self.events.contains(ET.NO_ENTRY) or self.events_sp.contains(ET.NO_ENTRY))
    if fresh:
      t.safety.safety_heartbeat(self.enabled)
      t.safety.safety_heartbeat_mads(self.mads.enabled)
      t.safety.safety_heartbeat_check()

    if self.mads.staged_stalk:
      assert not self.mads.active or t.safety.get_controls_allowed_lateral()

    # Count acknowledgments from the wire and allow a cancel already in flight to settle.
    if self.relay in (1, 2):
      if self.acm_transition is None or self.acm_transition[1]:
        self.acm_transition = (t.frame + self.acm_cancel_delay - 1, False)
    elif self.relay in (3, 4) and not (t.brake or t.acm_supervisor or self.acm_fault) and t.gear == t.gear_request == 4:
      if t.speed >= ACC_MIN_ENGAGE_SPEED and not t.acc and self.acm_transition is None:
        self.acm_transition = (t.frame + self.acm_delay - 1, True)
      elif self.relay == 4 and t.acc:
        t.acc_hold = False
    accepted_long = longitudinal and longitudinal["ACM_longInterfaceEnable"] and (0x160, 0) not in t.refused
    awaiting_cancel = self.acm_transition is not None and not self.acm_transition[1]
    self.unanswered_acc_cycles = self.unanswered_acc_cycles + 1 if t.acc and not (accepted_long or awaiting_cancel) else 0
    if self.unanswered_acc_cycles >= 5:
      self.acm_fault = True
      t.vdm_fault = 3
      t.acc = False
    if self.acm_transition is not None and t.frame >= self.acm_transition[0]:
      t.acc = self.acm_transition[1]
      self.acm_transition = None

  def batch_stalk(self):
    # Panda sees each physical frame on time. Queue only the host's VDM samples, preserving their counters and timestamps.
    t = self.truck
    update = t.CI.update
    pending = []

    def update_with_batch(packets):
      (timestamp, frames), = packets
      pending.append((timestamp, [frame for frame in frames if frame[0] == 0x162 and frame[2] == 0]))
      current = (timestamp, [frame for frame in frames if not (frame[0] == 0x162 and frame[2] == 0)])
      if self.deliver_stalk:
        batch = [*pending, current]
        pending.clear()
      else:
        batch = [current]
      return update(batch)

    return patch.object(t.CI, "update", update_with_batch)

  def stalk_relays(self):
    msg = self.truck.packers["pt"].dbc.name_to_msg["VDM_AdasSts"]
    return [decode(msg, data) for addr, data, bus in self.truck.sent if addr == msg.address and bus == 2]

  def mode(self):
    return self.enabled, self.mads.enabled

  def start(self, mode):
    for request in {0: (0,), 1: (1, 0), 2: (3, 0), 3: (4, 0)}[mode]:
      self.step(request)
    for _ in range(25):
      self.step()

  def eac_enabled(self):
    values = self.truck.sent_values("ACM_SteeringControl")
    return bool(values and values["ACM_EacEnabled"] and (0x110, 0) not in self.truck.refused)


def update_test_alerts(rig: StagedRig | Rig, cs: structs.CarState, alert_manager: AlertManager) -> None:
  # Run the production alert method without opening SelfdriveD's messaging sockets.
  selfdrive = SelfdriveD.__new__(SelfdriveD)
  selfdrive.CP = rig.CP
  selfdrive.enabled = rig.enabled
  selfdrive.state_machine = rig.state_machine
  selfdrive.events, selfdrive.events_sp = rig.events, rig.events_sp
  selfdrive.mads = rig.mads
  # Samples supplies the frame and message access used by alert callbacks.
  selfdrive.sm = cast(SubMaster, rig.sm)
  selfdrive.personality = log.LongitudinalPersonality.schema.enumerants['standard']
  selfdrive.is_metric = False
  selfdrive.AM = alert_manager
  selfdrive.update_alerts(cs)


class TestStagedStalk(unittest.TestCase):
  def setUp(self):
    # Pool workers run unrelated tests after this one. Restore both safety copies to idle.
    self.addCleanup(self.reset_safety)

  @staticmethod
  def reset_safety():
    safety = libsafety_py.libsafety
    safety.init_tests()
    safety.set_safety_hooks(structs.CarParams.SafetyModel.noOutput, 0)
    safety.safety_heartbeat(False)

  def test_param_and_drive_snapshot(self):
    params = Params(self.enterContext(TemporaryDirectory()))
    self.assertTrue(params.get_default_value("RivianStagedStalkEngagement"))
    for flag in (ParamKeyFlag.PERSISTENT, ParamKeyFlag.BACKUP):
      assert b"RivianStagedStalkEngagement" in params.all_keys(flag)
    assert MIGRATED_KEY.encode() in params.all_keys(ParamKeyFlag.PERSISTENT)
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

  def boot(self, path):
    """Run the production manager boot on a params directory, then read it back as a new process would."""
    with (patch.object(manager, "Params", lambda: Params(path)), patch.object(manager, "save_bootlog"),
          patch.object(manager, "register", return_value="test"), patch.dict(os.environ)):
      manager.manager_init()
    return Params(path)

  def test_migration_turns_staged_on_once(self):
    # unset: fresh install or an older build. False: saved by Build 17 at boot, or an opt-out there.
    for saved in (None, False, True):
      with self.subTest(saved=saved):
        path = self.enterContext(TemporaryDirectory())
        params = Params(path)
        if saved is not None:
          params.put_bool(STAGED_KEY, saved, block=True)
        assert params.get(MIGRATED_KEY) is None

        params = self.boot(path)
        assert params.get_bool(STAGED_KEY)
        assert params.get_bool(MIGRATED_KEY)

        # Every write replaces the file, so an unchanged inode and mtime prove the later boots wrote nothing.
        for choice in (False, True, False):
          params.put_bool(STAGED_KEY, choice, block=True)
          files = [Path(params.get_param_path(key)) for key in (STAGED_KEY, MIGRATED_KEY)]
          before = [(f.stat().st_ino, f.stat().st_mtime_ns) for f in files]
          for _ in range(2):
            params = self.boot(path)
            self.assertEqual(params.get_bool(STAGED_KEY), choice)
            assert params.get_bool(MIGRATED_KEY)
          self.assertEqual([(f.stat().st_ino, f.stat().st_mtime_ns) for f in files], before)

  def test_interrupted_migration_retries(self):
    path = self.enterContext(TemporaryDirectory())
    params = Params(path)
    params.put_bool(STAGED_KEY, False, block=True)
    with patch.object(params, "put_bool"):  # the disk write fails
      migrate_staged_stalk_default(params)
    assert not params.get_bool(STAGED_KEY)
    assert params.get(MIGRATED_KEY) is None

    put_bool = params.put_bool

    def lose_power(key, value, block):
      if key == MIGRATED_KEY:
        raise InterruptedError
      put_bool(key, value, block)

    with patch.object(params, "put_bool", lose_power), self.assertRaises(InterruptedError):
      migrate_staged_stalk_default(params)
    assert params.get_bool(STAGED_KEY)
    assert params.get(MIGRATED_KEY) is None

    params = self.boot(path)
    assert params.get_bool(STAGED_KEY)
    assert params.get_bool(MIGRATED_KEY)

  def test_migrated_param_still_needs_hardware_and_mads(self):
    path = self.enterContext(TemporaryDirectory())
    params = self.boot(path)
    for choice in (True, False):
      params.put_bool(STAGED_KEY, choice, block=True)
      for kit, angle, mads in itertools.product((True, False), repeat=3):
        with self.subTest(choice=choice, kit=kit, angle=angle, mads=mads):
          params.put_bool("Mads", mads, block=True)
          r = StagedRig(params.get_bool(STAGED_KEY), kit=kit, angle=angle, mads=mads)
          expected = choice and kit and angle and mads
          self.assertEqual(r.mads.staged_stalk, expected)
          # Repeat the drive-start decision with the real params instead of the rig's mock.
          r.CP.alternativeExperience = 0
          set_alternative_experience(r.CP, r.CP_SP, params)
          self.assertEqual(bool(r.CP.alternativeExperience & AE.RIVIAN_STAGED_STALK), expected)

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
            assert 1 in relays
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
    for _ in range(24):  # one neutral frame was read in the ease/release sequence above
      r.step()
    r.step(3)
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
    for _ in range(25):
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

  def test_down_one_neutral_boundary_and_review_bounces(self):
    for frames in (24, 25):
      r = StagedRig()
      r.start(3)
      r.step(4)
      for _ in range(frames):
        r.step()
      r.step(3)
      r.step()
      self.assertEqual(r.mode(), (True, frames == 24))
    for start, sequence, expected in (
      (2, (4, 4, 3, 0, 3, 0), (True, True)),
      (3, (4, 0, 3, 0), (True, True)),
      (2, (1, 1, 0, 3, 0), (True, True)),
      (0, (1, 1, 0, 3, 0), (False, True)),
      (3, (2, 0, 3, 0), (False, False)),
    ):
      r = StagedRig()
      r.start(start)
      r.acm_delay = 1
      for request in sequence:
        r.step(request)
        if request == 3:
          self.assertNotEqual(r.relay, 3)
      r.step()
      self.assertEqual(r.mode(), expected)
    for neutral in (74, 75):
      r = StagedRig()
      r.start(3)
      r.step(2)
      for _ in range(neutral):
        r.step()
      r.step(3)
      self.assertEqual(r.relay, 3 if neutral == 75 else 0)

  def test_physical_cancel_with_in_flight_steering(self):
    for delay in (1, 2):
      r = StagedRig(acm_delay=3, tx_delay=delay)
      r.start(3)
      self.assertTrue(r.eac_enabled())
      notices = []
      for i in range(12):
        r.step(2 if not i else 0, allow_refused=True)
        notices.extend(r.alerts)
        self.assertEqual(r.mode(), (False, False))
        self.assertFalse(r.events.has(E.controlsMismatch))
        self.assertEqual(r.truck.refused, [(0x110, 0), (0x100, 0)] if i < delay else [])
        if i == delay:
          self.assertEqual(r.relay, 2)
        if i >= delay + r.acm_delay:
          self.assertFalse(r.truck.acc or r.truck.car_state.cruiseState.enabled)
      self.assertEqual(notices.count("RivPilot Off"), 1)
      self.assertFalse(r.acm_fault)

  def test_steering_off_repeats_until_observed_and_never_auto_resumes(self):
    r = StagedRig()
    r.start(3)
    r.step(3)
    for _ in range(3):
      r.step(drop_car_state=True)
      self.assertFalse(r.truck.CS.grant.granted or r.eac_enabled())
      self.assertTrue(r.mads.enabled)
    r.step()
    self.assertEqual(r.mode(), (True, False))
    self.assertEqual(r.alerts, ["Automatic Lane Centering is OFF"])
    for _ in range(2):  # CarController's MADS acknowledgment follows the carState step.
      r.step()
    self.assertFalse(r.truck.CS.grant.steering_off)
    for field, active, restored, event in (("door_open", True, False, E.doorOpen), ("seatbelt_unlatched", True, False, E.seatbeltNotLatched),
                                           ("gear", 2, 4, E.wrongGear)):
      setattr(r.truck, field, active)
      r.step()
      self.assertTrue(r.events.has(event))
      setattr(r.truck, field, restored)
      r.step()
      self.assertEqual(r.mads.state_machine.state, State.disabled)
      self.assertFalse(r.eac_enabled())
    r.truck.brake = True
    r.step()
    r.truck.brake = False
    r.step()
    self.assertEqual(r.mode(), (False, False))

  def test_down_one_interrupted_by_gap_or_brake(self):
    for brake in (False, True):
      r = StagedRig()
      r.start(3)
      r.step(3)
      r.truck.brake = brake
      r.step(3, drop_stalk=not brake)
      r.truck.brake = False
      r.step()
      self.assertEqual(r.mode(), (not brake, True))
      self.assertNotIn("Automatic Lane Centering is OFF", r.alerts)

  def test_down_one_from_lat_only_keeps_steering_on_refusal(self):
    for cause in (None, "lowSpeed", "notReady"):
      r = StagedRig(acm_delay=3)
      r.start(1)
      t = r.truck
      if cause == "lowSpeed":
        t.speed = 4
      if cause == "notReady":
        t.acm_supervisor = 3
      for _ in range(40):
        r.step()
      r.step(3)
      r.step()
      self.assertTrue(r.mads.active)
      notices = []
      ready = False
      refusals = []
      for _ in range(55):
        r.step()
        notices.extend(r.alerts)
        if r.acm_refusal:
          refusals.append(r.acm_refusal)
        ready |= t.car_state.carNotReady
        self.assertFalse(r.events.has(E.controlsMismatch))
      self.assertEqual(r.mode(), (cause is None, cause is not None))
      self.assertEqual(ready, cause is not None)
      self.assertEqual(refusals, [cause] if cause is not None else [])
      self.assertEqual("Automatic Lane Centering is OFF" in notices, cause is None)
      self.assertFalse(r.acm_fault)

  def test_long_only_watchdog_counts_consecutive_longitudinal_reports(self):
    r = StagedRig()
    r.start(2)
    for permission in (False, True, False):
      r.step(allowed=permission)
      self.assertEqual(r.mode(), (True, False))
      self.assertFalse(r.events.has(E.controlsMismatch))
    r.step(allowed=False)
    self.assertEqual(r.mode(), (False, False))
    self.assertTrue(r.events.has(E.controlsMismatch))

  def test_down_two_acm_deadline_and_fault_model(self):
    for delay in (1, 3, 15, 45, 49, 50, 51):
      with self.subTest(delay=delay):
        r = StagedRig(acm_delay=delay)
        r.step(4)
        notices = []
        for _ in range(115):
          r.step()
          notices.extend(r.alert_reasons)
          self.assertFalse(r.events.has(E.controlsMismatch))
        self.assertEqual(r.mode(), (delay <= 50, delay <= 50))
        self.assertEqual("Car Not Ready" in notices, delay > 50)
        self.assertFalse(r.acm_fault)
        self.assertEqual(r.truck.acc, delay <= 50)

    r = StagedRig(tx_delay=10)
    r.truck.acc = True
    for _ in range(5):
      r.step()
    self.assertTrue(r.acm_fault)
    self.assertFalse(r.truck.acc)

  def test_down_two_preserves_set_speed_when_cruise_is_running(self):
    for frames in (1, 55):
      r = StagedRig()
      r.start(2)
      t = r.truck
      t.speed = 78 * CV.MPH_TO_MS
      t.CS.set_speed = 65 * CV.MPH_TO_MS
      for _ in range(frames):
        r.step(4)
        self.assertEqual(t.CS.set_speed, 65 * CV.MPH_TO_MS)
      r.step()
      self.assertEqual(r.mode(), (True, True))

  def test_manual_steering_engagement_chimes_over_running_cruise(self):
    for requests in ((4,), (3, 4)):
      with self.subTest(requests=requests):
        r = StagedRig()
        r.start(2)
        self.assertEqual(r.mode(), (True, False))
        for request in requests:
          r.step(request)
        self.assertEqual(r.mode(), (True, True))
        self.assertTrue(r.events_sp.has(SP.lkasEnable))
        self.assertEqual(r.alert_sounds[-1], AudibleAlert.engage)
        self.assertEqual(sound_list[r.alert_sounds[-1]][:2], ("engage.wav", 1))

  def test_manual_steering_engagement_chimes_in_overriding_state(self):
    r = StagedRig()
    r.start(2)
    self.assertEqual(r.mode(), (True, False))
    r.step(4, E.steerOverride)
    self.assertEqual(r.mode(), (True, True))
    self.assertEqual(r.mads.state_machine.state, State.overriding)
    self.assertEqual(r.alert_sounds[-1], AudibleAlert.engage)

  def test_manual_steering_chime_wins_over_silent_resume(self):
    r = StagedRig()
    r.start(2)
    # Prime the real alert manager with an expired silent alert. Its existing
    # entry would otherwise win a same-frame tie even though lkasEnable sorts first.
    r.events_sp.add(SP.silentLkasEnable)
    r.state_machine.current_alert_types.append(ET.ENABLE)
    update_test_alerts(r, r.CS_prev, r.AM)
    self.assertEqual(r.AM.current_alert.alert_type, "silentLkasEnable/enable")
    self.assertEqual(r.AM.current_alert.audible_alert, AudibleAlert.none)
    for _ in range(r.AM.current_alert.duration + 1):
      r.step()
    self.assertEqual(r.mode(), (True, False))

    # Force an overlap that the normal manual and paused-resume paths do not emit.
    r.events_sp.add(SP.silentLkasEnable, static=True)
    r.step(4)
    self.assertEqual(r.mode(), (True, True))
    self.assertTrue(r.events_sp.has(SP.silentLkasEnable))
    self.assertTrue(r.events_sp.has(SP.lkasEnable))
    self.assertEqual(r.AM.current_alert.alert_type, "lkasEnable/enable")
    self.assertEqual(r.alert_sounds[-1], AudibleAlert.engage)

  def test_quick_steering_reengagement_finishes_chime_without_disengage(self):
    samples_per_frame = round(SAMPLE_RATE * DT_CTRL)
    for gap_seconds in (0.2, 0.5, 0.7):
      with self.subTest(gap_seconds=gap_seconds):
        r = StagedRig()
        sound = Soundd()
        sound.enabled = False  # Quiet Mode is off.
        r.start(3)
        self.assertEqual(r.mode(), (True, True))

        r.step(3)
        r.step()  # Release the first detent to turn steering off while keeping cruise.
        self.assertEqual(r.mode(), (True, False))
        off_alert = r.AM.current_alert
        self.assertEqual(off_alert.alert_type, "manualSteeringRequired/userDisable")
        self.assertEqual(off_alert.audible_alert, AudibleAlert.disengage)

        for frame in range(round(gap_seconds / DT_CTRL)):
          if frame:
            r.step()
          sound.update_alert(r.AM.current_alert.audible_alert)
          sound.get_sound_data(samples_per_frame)
        self.assertEqual(r.mode(), (True, False))
        self.assertEqual(sound.current_alert, AudibleAlert.disengage)

        played = []
        false_disengage = []
        stale_off_text = []
        for frame in range(round(2.0 / DT_CTRL)):
          r.step(4 if frame == 0 else 0)
          self.assertEqual(r.mode(), (True, True))
          self.assertFalse(r.events_sp.has(SP.manualSteeringRequired))
          alert = r.AM.current_alert
          sound.update_alert(alert.audible_alert)
          if frame == 0:
            self.assertEqual(alert.audible_alert, AudibleAlert.engage)
            self.assertEqual(sound.current_alert, AudibleAlert.engage)
            self.assertEqual(sound.current_sound_frame, 0)
            self.assertEqual(sound_list[sound.current_alert][0], "engage.wav")
          sound.get_sound_data(samples_per_frame)
          played.append((sound.current_alert, sound.current_sound_frame))
          if alert.audible_alert == AudibleAlert.disengage or sound.current_alert == AudibleAlert.disengage:
            false_disengage.append((frame, alert.audible_alert == AudibleAlert.disengage, sound.current_alert == AudibleAlert.disengage))
          if alert.alert_type == off_alert.alert_type or alert.alert_text_1 == off_alert.alert_text_1:
            stale_off_text.append(frame)

        self.assertEqual(false_disengage[:3], [], "(frame, selected disengage, played disengage)")
        self.assertFalse(stale_off_text)
        engage_length = len(sound.loaded_sounds[AudibleAlert.engage])
        expected_playback = [(AudibleAlert.engage, min(samples, engage_length))
                             for samples in range(samples_per_frame, engage_length + samples_per_frame, samples_per_frame)]
        self.assertEqual(played[:len(expected_playback)], expected_playback)
        self.assertEqual(played[len(expected_playback)], (AudibleAlert.none, 0))

  def test_reengagement_clears_existing_user_disable_alert(self):
    r = StagedRig()
    r.start(2)
    r.events_sp.add(SP.manualSteeringRequired)
    r.AM.add_many(r.sm.frame, r.events_sp.create_alerts([ET.USER_DISABLE]))
    r.AM.process_alerts(r.sm.frame, set())
    off_entry = r.AM.alerts["manualSteeringRequired/userDisable"]
    self.assertEqual(r.AM.current_alert.event_type, ET.USER_DISABLE)

    r.events_sp.clear()
    r.events_sp.add(SP.lkasEnable)
    r.state_machine.current_alert_types = [ET.ENABLE]
    r.sm.frame += 10
    self.assertTrue(off_entry.active(r.sm.frame))
    update_test_alerts(r, r.CS_prev, r.AM)
    self.assertEqual(r.AM.current_alert.audible_alert, AudibleAlert.engage)
    self.assertFalse(off_entry.active(r.sm.frame))

    r.AM.process_alerts(r.sm.frame + r.AM.current_alert.duration + 1, set())
    self.assertEqual(r.AM.current_alert.audible_alert, AudibleAlert.none)

  def test_silent_steering_resume_does_not_chime(self):
    r = StagedRig(brake_mode=1)
    r.start(1)
    self.assertEqual(r.mode(), (False, True))
    r.truck.brake = True
    r.step()
    self.assertEqual(r.mads.state_machine.state, State.paused)
    r.truck.brake = False
    for _ in range(10):
      r.step()
      if r.mads.active:
        break
    self.assertTrue(r.mads.active)
    self.assertTrue(r.events_sp.has(SP.silentLkasEnable))
    self.assertFalse(r.events_sp.has(SP.lkasEnable))
    self.assertEqual(r.alert_sounds[-1], AudibleAlert.none)

  def test_non_angle_mads_engagement_over_cruise_does_not_chime(self):
    r = Rig(angle=False)
    alert_manager = AlertManager()
    r.enabled = True
    r.events_sp.add(SP.lkasEnable)
    r.mads.update(r.CS_prev)
    update_test_alerts(r, r.CS_prev, alert_manager)
    self.assertTrue(r.mads.active)
    self.assertNotIn(ET.ENABLE, r.state_machine.current_alert_types)
    self.assertEqual(alert_manager.current_alert.audible_alert, AudibleAlert.none)

  def test_initial_full_engagement_selects_one_chime(self):
    r = StagedRig()
    r.start(3)
    self.assertEqual(r.mode(), (True, True))
    chime_starts = sum(now == AudibleAlert.engage and prev != AudibleAlert.engage
                       for prev, now in itertools.pairwise((AudibleAlert.none, *r.alert_sounds)))
    self.assertEqual(chime_starts, 1)

  def test_stalk_constants_match_panda_header(self):
    header = (Path(stalk.__file__).resolve().parents[2] / "safety/modes/rivian.h").read_text()
    for name, value in (
      ("RIVIAN_STALK_FRAME_GAP_US", STALK_FRAME_GAP_NS // 1000),
      ("RIVIAN_STALK_UP_REARM_US", REARM_NEUTRAL_NS // 1000),
      ("RIVIAN_STALK_UP_CLICK_US", UP_CLICK_WINDOW_NS // 1000),
      ("RIVIAN_STALK_ACM_ENGAGE_US", ACM_ENGAGE_WINDOW_NS // 1000),
      ("RIVIAN_STALK_MIN_SPEED", round(LATERAL_ENGAGE_MIN_SPEED_MS * 1000)),
    ):
      match = re.search(rf"^#define {name} (\d+)U?\b", header, re.MULTILINE)
      assert match is not None
      self.assertEqual(int(match[1]), value)
    declarations = (Path(stalk.__file__).resolve().parents[2] / "safety/declarations.h").read_text()
    speed_factor = re.search(r"^#define VEHICLE_SPEED_FACTOR (\d+)\.0f", declarations, re.MULTILINE)
    sample_count = re.search(r"^#define MAX_SAMPLE_VALS (\d+)", declarations, re.MULTILINE)
    assert speed_factor is not None and sample_count is not None
    self.assertEqual(int(speed_factor[1]), 1000)  # Panda speed samples are in mm/s.
    self.assertEqual(int(sample_count[1]), LATERAL_SPEED_SAMPLES)
    self.assertEqual(DOWN_NEUTRAL_REARM_NS, 25 * 10_000_000)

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
        expected_alert = fault in ("noEntry", "radar", "acm", "lowSpeed")
        self.assertEqual(not_ready, expected_alert)

  def test_gear_selection_into_drive_stays_idle_and_quiet(self):
    for gear in (1, 2, 3):
      with self.subTest(gear=gear):
        r = StagedRig()
        t = r.truck
        t.speed = 0
        t.gear = t.gear_request = gear
        r.step()
        t.gear_request = 4
        for drive, speed, request in ((False, 0, 3), (False, 0, 4), (True, 0, 4), (True, 10, 4), (True, 10, 4)):
          if drive:
            t.gear = 4
          t.speed = speed
          r.step(request)
          self.assertTrue(t.CS.stalk_gear_operation)
          self.assertIsNotNone(t.sent_values("VDM_AdasSts", 2))
          self.assertEqual(r.relay, 0)
          self.assertEqual(r.mode(), (False, False))
          self.assertFalse(t.acc or t.car_state.carNotReady or r.events.has(E.controlsMismatch))
          self.assertNotIn("Car Not Ready", r.alert_reasons)
          self.assertEqual(t.refused, [])
        r.step()
        self.assertFalse(t.CS.stalk_gear_operation)

  def test_gear_operation_preserves_acm_cancel_handshake(self):
    r = StagedRig(acm_cancel_delay=7)
    t = r.truck
    r.start(2)
    self.assertTrue(t.acc)
    t.gear = t.gear_request = 2
    r.step(4)
    self.assertFalse(r.enabled)

    trace = []
    for _ in range(12):
      r.step(4)
      self.assertTrue(t.CS.stalk_gear_operation)
      (relay,) = r.stalk_relays()
      self.assertNotIn(relay["VDM_UserAdasRequest"], (3, 4))
      self.assertEqual(t.refused, [])
      self.assertFalse(t.acm_supervisor or r.acm_fault or t.car_state.carNotReady)
      self.assertFalse(r.events.has(E.controlsMismatch))
      if r.cancel:
        trace.append(relay["VDM_AdasInterfaceStatus"])
        self.assertEqual(relay["VDM_UserAdasRequest"], trace[-1])
      else:
        self.assertEqual(relay["VDM_UserAdasRequest"], 0)
        self.assertFalse(t.acc)
    self.assertGreater(len(trace), 5)
    self.assertEqual(trace[:5], [1] * 5)
    self.assertEqual(trace[5:], [0] * (len(trace) - 5))
    self.assertFalse(t.acc or r.acm_fault)

  def test_brake_modes(self):
    for start, mode, stock_cancel in itertools.product((1, 2, 3), range(3), (False, True)):
      with self.subTest(start=start, mode=mode, stock_cancel=stock_cancel):
        r = StagedRig(brake_mode=mode)
        r.start(start)
        for _ in range(10):
          r.step()
        t = r.truck
        t.brake = True
        r.step(stock_brake_cancel=stock_cancel)
        self.assertFalse(r.enabled or t.safety.get_controls_allowed() or r.accel)
        self.assertEqual(r.mads.active, start != 2 and mode == 0)
        self.assertEqual("Cruise Off, Steering Stays On" in r.alerts, start == 3 and mode == 0)
        for request in (0, 1, 0, 4, 0):
          r.step(request)
          self.assertFalse(r.enabled)
          self.assertEqual(r.mads.active, start != 2 and mode == 0)
        t.brake = False
        for _ in range(20):
          r.step()
        self.assertEqual(r.mode(), (False, start != 2 and mode != 2))
        self.assertEqual(r.eac_enabled(), start != 2 and mode != 2)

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

  def test_down_two_below_lateral_floor_preserves_mode_and_hold(self):
    for start, speed, frames in itertools.product((0, 1, 2), (0.0, LATERAL_ENGAGE_MIN_SPEED_MS - 0.01), (15, 60)):
      with self.subTest(start=start, speed=speed, frames=frames):
        r = StagedRig()
        t = r.truck
        r.start(start)
        t.speed = speed
        t.acc_hold = t.acc
        t.CS.last_active_set_speed = 29
        for _ in range(101):
          r.step(should_stop=True)
        expected = (start >= 2, start in (1, 3))
        self.assertEqual(r.mode(), expected)
        reasons = []
        for press in (4,) * frames + (0,) * 25:
          r.step(press)
          reasons.extend(r.alert_reasons)
          self.assertEqual(r.mode(), expected)
          self.assertNotEqual(r.mads.state_machine.state, State.paused)
          self.assertEqual((r.relay, t.CS.filtered_stalk_request, t.CS._resume_acc_counter), (0, 0, 0))
          self.assertEqual(t.CS.last_active_set_speed, 29)
          self.assertFalse(r.events.has(E.controlsMismatch))
          self.assertEqual(t.acc, expected[0])
          if t.acc:
            self.assertTrue(t.acc_hold)
            self.assertLess(r.accel, 0)
          if speed == 0:
            t.speed = max(0.0, t.speed + r.accel * DT_CTRL)
            self.assertEqual(t.speed, 0)
        self.assertEqual(reasons.count("Car Not Ready"), int(start == 2))
        self.assertAlmostEqual(t.car_state.vEgo, speed, places=2)

  def test_down_two_at_exact_lateral_floor_requires_fresh_press(self):
    r = StagedRig()
    t = r.truck
    r.start(2)
    t.speed = LATERAL_ENGAGE_MIN_SPEED_MS - 0.01
    for _ in range(30):
      r.step()
    r.step(4)
    t.speed = LATERAL_ENGAGE_MIN_SPEED_MS
    for _ in range(30):
      r.step(4)
      self.assertEqual(r.mode(), (True, False))
      self.assertFalse(t.safety.get_controls_allowed_lateral())
    r.step()
    for press in (3, 4, 4):
      r.step(press)
    self.assertEqual(r.mode(), (True, True))
    self.assertTrue(r.mads.active and r.eac_enabled() and t.safety.get_controls_allowed_lateral())

    # Ease out of the second detent while stopping. A return to it in the same pull cannot resume.
    for i in range(1, 101):
      t.speed = LATERAL_ENGAGE_MIN_SPEED_MS * (1 - i / 100)
      r.step(3, should_stop=True)
    t.acc_hold = True
    t.CS.last_active_set_speed = 29
    for _ in range(60):
      r.step(4)
      self.assertEqual((r.relay, t.CS.filtered_stalk_request, t.CS._resume_acc_counter), (0, 0, 0))
      self.assertTrue(t.acc_hold and r.mads.active)
    self.assertEqual(t.CS.last_active_set_speed, 29)

  def engaged_standstill(self):
    r = StagedRig()
    t = r.truck
    r.start(3)
    t.speed = 0
    t.acc_hold = True
    t.CS.last_active_set_speed = 29
    self.assertIs(r.CP.steerAtStandstill, True)
    for _ in range(101):
      r.step(should_stop=True)
      self.assertTrue(t.car_state.standstill and t.car_state.cruiseState.standstill and t.acc)
      self.assertEqual(t.car_state.vEgo, 0)
      self.assertTrue(r.lat_active and r.mads.active and r.eac_enabled())
      self.assertLess(r.accel, 0)
    return r

  def test_engaged_standstill_tap_and_hold_resume(self):
    for release in (16, 51, 52, 60):
      with self.subTest(release=release):
        r = self.engaged_standstill()
        t = r.truck
        set_speed = t.CS.set_speed
        for frame in range(1, release + 45):
          physical = 4 if frame < release else 0
          r.step(physical)
          if frame < 50 or release < 50:
            self.assertTrue(t.acc_hold and t.car_state.standstill)
            self.assertEqual(t.speed, 0)
            self.assertEqual(t.CS.set_speed, set_speed)
            self.assertEqual(t.CS.last_active_set_speed, 29)
            self.assertLess(r.accel, 0)
            self.assertEqual(r.relay, 0)
          else:
            self.assertFalse(t.acc_hold)
            self.assertEqual(t.CS.set_speed, 29)
            self.assertIsNone(t.CS.last_active_set_speed)
            if frame == 50:
              self.assertEqual(r.relay, 4)
            elif frame >= release:
              self.assertEqual(r.relay, 0)
            if frame < 70:
              self.assertLess(r.accel, 0)
          if r.relay == 4:
            self.assertEqual(physical, 4)
          self.assertTrue(r.enabled and r.lat_active and r.mads.active and r.eac_enabled())
          self.assertFalse(any(be.type == "lkas" for be in t.car_state.buttonEvents))
          self.assertFalse(r.events.has(E.controlsMismatch) or t.car_state.carNotReady)
          self.assertEqual(t.refused, [])
          t.speed = max(0.0, t.speed + r.accel * DT_CTRL)
        if release > 50:
          self.assertGreater(t.car_state.vEgo, 0)
          self.assertGreater(r.accel, 0)
        else:
          self.assertEqual(t.car_state.vEgo, 0)

  def test_engaged_standstill_resume_bridges_stalk_batches(self):
    for start, duration in ((2, 1), (10, 2), (30, 3), (49, 4), (52, 2)):
      with self.subTest(start=start, duration=duration):
        r = self.engaged_standstill()
        t = r.truck
        empty = set(range(start, start + duration)) | {17, 23, 24}
        first_counter = t.frame % 15
        counters, resume_frames = [], []
        with r.batch_stalk():
          for frame in range(1, 106):
            r.deliver_stalk = frame not in empty
            r.step(4)
            relays = r.stalk_relays()
            if not r.deliver_stalk:
              self.assertEqual(relays, [])
            counters.extend(relay["VDM_AdasStatus_Counter"] for relay in relays)
            if any(relay["VDM_UserAdasRequest"] == 4 for relay in relays):
              resume_frames.append(frame)
            self.assertTrue(t.CS.grant.resume_only)
            if frame < 50:
              self.assertEqual(t.CS._resume_acc_counter, frame)
              self.assertTrue(t.acc_hold)
              self.assertEqual(t.CS.last_active_set_speed, 29)
            else:
              self.assertTrue(t.CS.resume_only_ready)
              self.assertEqual(t.CS.set_speed, 29)
              self.assertIsNone(t.CS.last_active_set_speed)
            self.assertTrue(r.lat_active and r.mads.active and r.eac_enabled())
            self.assertFalse(r.events.has(E.controlsMismatch) or t.car_state.carNotReady or t.refused)
            t.speed = max(0.0, t.speed + r.accel * DT_CTRL)
          r.step(0)
          self.assertEqual(r.relay, 0)
        self.assertEqual(counters, [(first_counter + i) % 15 for i in range(105)])
        self.assertEqual(resume_frames, [53 if start == 49 else 50])
        self.assertFalse(t.acc_hold)
        self.assertGreater(t.car_state.vEgo, 0)
        self.assertGreater(r.accel, 0)

  def test_engaged_standstill_stalk_gap_freshness_boundary(self):
    for gap, bridged in ((49, True), (51, False)):
      with self.subTest(gap=gap):
        r = self.engaged_standstill()
        t = r.truck
        r.step(4)
        self.assertEqual(t.CS._resume_acc_counter, 1)
        last_stalk = t.CS.grant.last_time
        with r.batch_stalk():
          r.deliver_stalk = False
          r.step(4, now_ns=last_stalk + gap * 1_000_000)
          self.assertEqual(r.stalk_relays(), [])
          self.assertEqual(t.CS.grant.resume_only, bridged)
          self.assertEqual(t.CS._resume_acc_counter, 2 if bridged else 0)

          r.deliver_stalk = True
          timestamp = last_stalk + (gap + 1) * 1_000_000
          for _ in range(95):
            r.step(4, now_ns=timestamp)
            timestamp += DT_NS
            self.assertEqual(t.CS.grant.resume_only, bridged)
            self.assertTrue(r.lat_active and r.mads.active and r.eac_enabled())
            self.assertFalse(r.events.has(E.controlsMismatch) or t.car_state.carNotReady or t.refused)
            if not bridged:
              self.assertEqual(r.relay, 0)
              self.assertEqual(t.CS._resume_acc_counter, 0)
            t.speed = max(0.0, t.speed + r.accel * DT_CTRL)

        self.assertEqual(t.acc_hold, not bridged)
        self.assertEqual(t.CS.last_active_set_speed, None if bridged else 29)
        self.assertEqual(t.car_state.vEgo > 0, bridged)

  def test_engaged_down_two_hold_while_rolling_below_lateral_floor(self):
    r = StagedRig()
    t = r.truck
    r.start(3)
    t.speed = 1.5
    t.CS.last_active_set_speed = 29
    for _ in range(101):
      r.step()
    for request in (4,) * 50 + (0,):
      r.step(request)
      self.assertEqual(r.relay, 0)  # ACM hold is already off while rolling.
      self.assertTrue(r.mads.active and r.eac_enabled() and r.enabled)
      self.assertFalse(t.car_state.carNotReady or r.events.has(E.controlsMismatch))
      self.assertFalse(any(be.type == "lkas" for be in t.car_state.buttonEvents))
    self.assertEqual(t.CS.set_speed, 29)
    self.assertIsNone(t.CS.last_active_set_speed)

  def test_late_acc_cancel_preserves_steering(self):
    for (start, dropout), delay, held in itertools.product(((0, False), (1, False), (2, False), (2, True)), (51, 60, 100), (False, True)):
      with self.subTest(start=start, dropout=dropout, delay=delay, held=held):
        r = StagedRig(acm_delay=3 if start == 2 else delay, acm_cancel_delay=3)
        t = r.truck
        r.start(start)
        if dropout:
          # The existing long-only session ends just as the new, slow ACM request is issued.
          t.acc = False
          r.acm_delay = delay
        keep_cruise = start == 2 and not dropout
        keep_steering = start == 1 or keep_cruise
        old_speed = t.CS.set_speed
        reasons = []
        acm_cancel_frames = 0
        for frame in range(delay + 20):
          r.step(4 if frame == 0 or held else 0)
          reasons.extend(r.alert_reasons)
          acm_cancel_frames += r.relay == 1
          self.assertEqual(r.mode(), (keep_cruise, keep_steering))
          self.assertEqual(r.mads.active, keep_steering)
          self.assertFalse(r.events.has(E.controlsMismatch))
          if not dropout or frame > 0:
            self.assertNotIn("RivPilot Off", r.alerts)
          self.assertFalse(r.acm_fault)
        self.assertEqual(t.acc, keep_cruise)
        self.assertEqual(reasons.count("Car Not Ready"), int(not keep_cruise))
        if keep_cruise:
          self.assertEqual(acm_cancel_frames, 0)
          self.assertEqual(t.CS.set_speed, old_speed)
        else:
          self.assertGreaterEqual(acm_cancel_frames, 1)
          self.assertLessEqual(acm_cancel_frames, 5)
          for _ in range(10):
            r.step()
            self.assertFalse(t.acc)

  def test_randomized_real_safety_agreement(self):
    gestures = ((0,), (1, 0), (1, 2, 1, 0), (3, 0), (4, 3, 0), (3, 4, 3, 0), (4, 0))
    for staged, seed in itertools.product((False, True), range(4)):
      rng = random.Random(seed)
      r = StagedRig(staged, brake_mode=seed % 3)
      t = r.truck
      sequence = []
      previous = 0
      neutral_frames = 25
      for frame in range(5000):
        if not sequence:
          sequence = list(rng.choice(gestures)) + [0] * rng.randrange(1, 35)
          if rng.random() < 0.08:
            t.brake = not t.brake
          t.gear_request = rng.choice((2, 4)) if not any(r.mode()) else 4
        request = sequence.pop(0)
        cruise, lateral = r.mode()
        old_speed = t.CS.set_speed
        down_one_release = request == 0 and t.CS.grant.down_detent == 3
        r.step(request)
        detail = staged, seed, frame, previous, request
        if r.eac_enabled() or t.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"]:
          self.assertTrue(r.lat_active, detail)
        self.assertFalse(r.enabled and not t.car_state.cruiseState.enabled, detail)
        self.assertFalse(r.events.has(E.controlsMismatch), detail)
        if not any((cruise, lateral)) and t.CS.stalk_gear_operation:
          self.assertEqual(r.mode(), (False, False), detail)
        if staged:
          if request == 3 and previous == 0 and neutral_frames < 25:
            self.assertNotEqual(r.relay, 3, detail)
            self.assertNotEqual(t.CS.grant.down_detent, 3, detail)
          if request == 2:
            self.assertEqual(r.mode(), (False, False), detail)
          if cruise and request in (1, 4) and not t.brake:
            self.assertTrue(r.enabled and t.acc and not r.cancel, detail)
            self.assertEqual(t.CS.set_speed, old_speed, detail)
          if lateral and not r.mads.enabled and not t.brake:
            self.assertTrue(request == 2 or down_one_release, detail)
          if r.mads.active:
            self.assertTrue(t.safety.get_controls_allowed_lateral(), detail)
        previous = request
        neutral_frames = neutral_frames + 1 if request == 0 else 0
