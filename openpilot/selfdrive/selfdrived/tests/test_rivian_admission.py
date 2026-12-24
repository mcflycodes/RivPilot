"""Synthetic Rivian requests through the port, card admission and both engagement machines."""
import math
from unittest.mock import Mock, patch

from opendbc.car import structs

from opendbc.car.rivian.stalk import STALK_MIN_REQUEST_SPEED
from opendbc.car.rivian.tests.harness_sim import DT_NS
from openpilot.cereal import log
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.rivian_admission import CONTROL_AGE_NS, RivianAdmission, RivianControlSession, moving_in_drive
from openpilot.selfdrive.car.tests.test_rivian_ext import make_car
from openpilot.selfdrive.controls.tests.test_controlsd_lane_centering import make_controls
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.selfdrive.selfdrived.tests.test_mads_ext import E, Rig


class TestRivianAdmission(OpenpilotTestCase):
  def assert_idle(self, r):
    t = r.truck
    self.assertFalse(r.enabled or r.mads.enabled or r.mads.active)
    lka = t.sent_values("ACM_lkaHbaCmd")
    self.assertEqual((lka["ACM_lkaActToi"], lka["ACM_lkaStrToqReq"]), (0, 0))
    if t.CC:
      self.assertEqual(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"], 0)
      self.assertNotEqual(t.sent_values("ACM_Status")["ACM_FeatureStatus"], 2)
    if r.CP.openpilotLongitudinalControl:
      long = t.sent_values("ACM_longitudinalRequest")
      self.assertEqual((long["ACM_longInterfaceEnable"], long["ACM_AccelerationRequest"]), (0, 0))
    relay = t.sent_values("VDM_AdasSts", 2)
    if relay:
      self.assertNotIn(relay["VDM_UserAdasRequest"], (3, 4))

  def test_replay_starts_without_can(self):
    _, card = make_car(angle=True, check_safety=False)
    with patch("openpilot.selfdrive.car.card.REPLAY", True), patch("openpilot.cereal.messaging.drain_sock_raw", return_value=[]):
      cs, _, _ = card.state_update()
    self.assertTrue(cs.blockPcmEnable)
    assert card.admission is not None
    self.assertFalse(card.admission.moving)

  def test_card_sendcan_with_retained_commands(self):
    t, card = make_car(angle=True, long_kit=True, alpha_long=True, check_safety=False)
    card.initialized_prev = True
    card.pm = Mock()
    sm = card.sm
    sm.update = Mock()
    sm.alive.update(carControl=True, carControlSP=True, onroadEvents=True)
    sm.valid.update(carControl=True, carControlSP=True, onroadEvents=True)
    command = structs.CarControl()
    command.enabled = command.latActive = command.longActive = True
    command.actuators.accel = 1.
    command.actuators.curvature = .002

    def cycle(active):
      now = (t.frame + 1) * DT_NS
      sm.data["carControl"] = command.as_reader() if active else structs.CarControl().as_reader()
      sm.logMonoTime.update(carControl=now - 1, carControlSP=now - 1, onroadEvents=now - 1)
      with patch("openpilot.selfdrive.car.card.time") as clock, patch("openpilot.cereal.messaging.drain_sock_raw", return_value=[]), \
           patch("openpilot.selfdrive.car.card.can_capnp_to_list", return_value=[(now, t.bus_frames())]):
        clock.monotonic_ns.return_value = now
        clock.monotonic.return_value = now / 1e9
        cs, _, _ = card.state_update()
        card.controls_update(cs, sm["carControl"], sm["carControlSP"])
      t.frame += 1
      channel, data = card.pm.send.call_args.args
      self.assertEqual(channel, "sendcan")
      with log.Event.from_bytes(data) as event:
        t.sent = [(f.address, f.dat, f.src) for f in event.sendcan]
      return cs

    for _ in range(20):
      cycle(False)
    t.speed, t.stalk = 0., 3
    cycle(False)
    self.assertEqual(t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 0)
    t.acc = True
    for t.speed, t.stalk in ((0., 3), (20., 3), (20., 0)):
      self.assertTrue(cycle(True).blockPcmEnable)
      self.assertFalse(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      long = t.sent_values("ACM_longitudinalRequest")
      self.assertEqual((long["ACM_longInterfaceEnable"], long["ACM_AccelerationRequest"]), (0, 0))
    t.acc = False
    for _ in range(5):
      cycle(False)
    t.stalk = 3
    cycle(False)
    self.assertEqual(t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 3)
    t.stalk, t.acc = 0, True
    self.assertFalse(cycle(False).blockPcmEnable)
    cycle(True)
    self.assertTrue(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    self.assertGreater(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)

  def test_stopped_in_drive_then_drive_away(self):
    for angle in (True, False):
      for kit in (True, False):
        for enabled in (True, False):
          for hold in (True, False):
            with self.subTest(angle=angle, kit=kit, enabled=enabled, hold=hold):
              r = Rig(angle=angle, kit=kit, enabled=enabled)
              t = r.truck
              t.speed = 0.
              r.step()
              self.assertEqual(str(r.CS_prev.gearShifter), "drive")
              t.stalk = 3
              r.step()
              self.assert_idle(r)
              t.stalk = 4 if hold else 0
              t.acc = True
              r.step()
              self.assert_idle(r)
              t.speed = 15.
              for _ in range(55):
                r.step()
                self.assert_idle(r)
              t.stalk = 0
              r.step(E.buttonEnable, E.pcmEnable)
              self.assert_idle(r)
              t.acc = False
              r.step()
              r.cruise()
              self.assertTrue(r.enabled)
              self.assertEqual(r.mads.active, enabled)

  def test_retained_acc_and_restarts(self):
    for enabled in (False, True):
      r = Rig(kit=True, enabled=enabled)
      t = r.truck
      t.acc = True
      r.step()
      self.assert_idle(r)
      r.admission = RivianAdmission(t.CI)
      for t.stalk in (3, 3, 0, 4, 0):
        r.step()
        self.assert_idle(r)
      t.acc = False
      r.step()
      r.cruise()
      for _ in range(5):
        r.step()
      self.assertTrue(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertGreater(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
      # A new card receives active commands from the previous session.
      r.admission = RivianAdmission(t.CI)
      r.step()
      self.assertFalse(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertEqual(t.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"], 0)

  def test_gear_exit_ends_both_even_for_one_frame(self):
    for gear in (1, 2, 3, 0):
      for cruise in (True, False):
        r = Rig(kit=True)
        t = r.truck
        if cruise:
          r.cruise()
        else:
          r.tap()
        for _ in range(3):
          r.step()
        self.assertTrue(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
        t.gear = gear
        r.step()
        self.assert_idle(r)
        t.gear = 4
        for _ in range(5):
          r.step()
          self.assert_idle(r)
        t.acc = False
        r.step()
        r.cruise()
        self.assertTrue(r.enabled and r.mads.active)

  def test_bad_edge_cannot_be_completed_later(self):
    for reason in ("low", "shift", "stale", "brake", "invalid_speed", "not_ready", "timeout", "stop_before_ack"):
      with self.subTest(reason=reason):
        r = Rig(kit=True)
        t = r.truck
        t.stalk = 4
        if reason == "low":
          t.speed = 2.
        elif reason == "shift":
          t.gear_request = 2
        elif reason == "stale":
          t.frame += 6
        elif reason == "brake":
          t.brake = True
        elif reason == "invalid_speed":
          t.speed_vdm = 1.
        elif reason == "not_ready":
          r.ready = False
        r.step()
        if reason in ("timeout", "stop_before_ack"):
          self.assertEqual(t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 4)
          if reason == "stop_before_ack":
            t.speed = 0.
          for _ in range(51 if reason == "timeout" else 1):
            r.step()
        else:
          self.assert_idle(r)
        t.speed, t.gear_request, t.brake, t.speed_vdm, r.ready = 20., 4, False, None, True
        for t.stalk in (4, 3, 0):
          t.acc = True
          r.step()
          self.assert_idle(r)

  def test_light_tap_requires_moving_contact_and_release(self):
    for speeds in ((0., 15., 15.), (15., 0., 15.), (15., 15., 0.)):
      r = Rig()
      t = r.truck
      for t.stalk, t.speed in zip((1, 1, 0), speeds, strict=True):
        r.step()
        self.assert_idle(r)
      t.speed = 15.
      for _ in range(80):
        r.step()
        self.assert_idle(r)
      r.tap()
      self.assertTrue(r.mads.active)

  def test_car_state_must_advance_with_recent_panda_status(self):
    r = Rig()
    sd = SelfdriveD.__new__(SelfdriveD)
    sd.CP, sd.mads, sd.CS_prev = r.CP, r.mads, r.CS_prev
    sd.car_state_sock = Mock()
    sd.last_car_state_time = 0
    sd.initialized, sd.enabled = True, False
    sd.sm = Mock()
    sd.sm.valid = {"pandaStates": True}
    now = 1_000_000_000
    with patch("openpilot.selfdrive.selfdrived.selfdrived.time") as clock, patch("openpilot.cereal.messaging.recv_one") as recv:
      clock.monotonic_ns.return_value = now
      for stamp, age, valid, accepted in ((now - CONTROL_AGE_NS, 0, True, False), (now - 3, 250_000_000, True, False),
                                          (now - 2, 0, False, False), (now - 1, 0, True, True), (now - 1, 0, True, False)):
        recv.return_value = log.Event.new_message(carState=r.CS_prev, valid=valid, logMonoTime=stamp)
        sd.sm.logMonoTime = {"pandaStates": now - age}
        sd.data_sample()
        self.assertEqual(sd.mads.car_state_fresh, accepted)
      recv.return_value = None
      sd.data_sample()
      self.assertFalse(sd.mads.car_state_fresh)

  def test_no_stale_state_or_command(self):
    r = Rig(kit=True)
    r.mads.car_state_fresh = False
    r.tap()
    self.assert_idle(r)
    r.cruise()
    self.assert_idle(r)
    r = Rig(kit=True)
    r.cruise()
    r.truck.speed = 0.  # before the first active command makes it back to card
    for _ in range(3):
      r.step()
    self.assertFalse(r.enabled or r.mads.enabled)
    r.truck.speed = 15.
    for _ in range(5):
      r.step()
      self.assertEqual(r.truck.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"], 0)
      self.assertFalse(r.truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    r = Rig(kit=True)
    r.cruise()
    for _ in range(4):
      r.step()
    for r.command_age in (CONTROL_AGE_NS, DT_NS):
      r.step()
      self.assertEqual(r.truck.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"], 0)
      self.assertFalse(r.truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])

  def test_brake_preferences_at_stop_and_roll_away(self):
    for mode in range(3):
      r = Rig(mode, kit=True)
      t = r.truck
      r.cruise()
      for _ in range(5):
        r.step()
      t.brake, t.acc, t.speed = True, False, 0.
      r.step()
      self.assertEqual(r.mads.enabled, mode != 2)
      self.assertEqual(r.mads.active, mode == 0)
      t.brake = False
      for t.speed in (0., 0., 15., 15.):
        r.step()
        self.assertEqual(r.mads.active, mode == 0)
        self.assertEqual(bool(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"]), mode == 0)
        self.assertFalse(t.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"])

  def test_fresh_gesture_and_permission_after_pause(self):
    r = Rig(1)
    r.tap()
    for _ in range(5):
      r.step()
    r.truck.brake = True
    r.step()
    r.truck.brake = False
    # Wait for the paused heartbeat to clear the port before attempting a new tap.
    for _ in range(3):
      r.step(fresh=False)
    for r.truck.stalk in (1, 0):
      r.step(fresh=False)
      self.assert_idle(r)
    self.assertTrue(any(b.type == "lkas" and b.pressed for b in r.CS_prev.buttonEvents))
    for _ in range(12):
      r.step(allowed=True)
      self.assert_idle(r)
    r.tap()
    self.assertTrue(r.mads.active)

  def test_missing_speed_and_batched_stalk(self):
    for missing in (0x208, 0x150, 0x38f, 0x100, None):
      r = Rig(kit=True)
      t = r.truck
      frames = t.bus_frames

      def incomplete(missing=missing, frames=frames, t=t):
        messages = frames()
        if missing is None:
          return [*messages, t._msg("pt", "VDM_AdasSts", 0, {"VDM_UserAdasRequest": 0})]
        return [msg for msg in messages if msg[0] != missing]

      with patch.object(t, "bus_frames", incomplete):
        if missing is not None:
          for _ in range(5):
            r.step()
        t.stalk = 3
        r.step()
        relays = [dat[7] & 7 for addr, dat, bus in t.sent if addr == 0x162 and bus == 2]
        self.assertEqual(relays, [0, 0] if missing is None else [0])
      t.acc = True
      r.step()
      self.assert_idle(r)

  def test_floor_and_nonfinite(self):
    r = Rig()
    cs = r.CS_prev
    for field in ("vEgo", "vEgoRaw"):
      for speed in (0., -1., math.nan, math.inf, STALK_MIN_REQUEST_SPEED - .001):
        setattr(cs, field, speed)
        self.assertFalse(moving_in_drive(cs, r.CP))
      setattr(cs, field, STALK_MIN_REQUEST_SPEED + .001)
      self.assertTrue(moving_in_drive(cs, r.CP))
    r.CP.minEnableSpeed = 10.
    self.assertFalse(moving_in_drive(cs, r.CP))

  def test_engaged_stop_keeps_hold_until_normal_release_conditions(self):
    r = Rig(kit=True)
    t = r.truck
    r.cruise()
    for _ in range(5):
      r.step()
    t.speed = 0.
    r.long_state = "stopping"
    for _ in range(5):
      r.step()
      self.assertTrue(r.enabled and r.mads.active)
      self.assertLess(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
    r.long_state = "pid"
    for _ in range(19):
      r.step()
      self.assertLess(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
    t.stalk = 1
    r.step()
    self.assert_idle(r)

  def test_controlsd_restart_and_stopped_reentry(self):
    controls, sm = make_controls()
    controls.rivian_session = RivianControlSession()
    for speed, enabled, expect in ((15., True, False), (0., False, False), (0., True, False), (15., True, False),
                                   (15., False, False), (15., True, True), (0., True, True)):
      cs = sm["carState"]
      cs.vEgo = cs.vEgoRaw = speed
      cs.standstill = speed == 0
      sm["selfdriveState"].enabled = sm["selfdriveState"].active = cs.cruiseState.enabled = enabled
      cc, _ = controls.state_control()
      self.assertEqual((cc.enabled, cc.latActive), (expect, expect))
      if not expect:
        self.assertFalse(cc.longActive or cc.actuators.accel)
