"""Synthetic Rivian requests through the port, card admission and both engagement machines."""
import math
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

from opendbc.car import structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.rivian.stalk import STALK_MIN_REQUEST_SPEED
from opendbc.car.rivian.tests.harness_sim import DT_NS
from openpilot.cereal import log
from openpilot.common.parameterized import parameterized, parameterized_class
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.rivian_admission import CONTROL_AGE_NS, RivianAdmission, RivianControlSession, moving_in_drive
from openpilot.selfdrive.car.tests.test_rivian_ext import make_car
from openpilot.selfdrive.controls.controlsd import Controls
from openpilot.selfdrive.controls.tests.test_controlsd_lane_centering import make_controls
from openpilot.selfdrive.pandad import can_list_to_can_capnp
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

  def make_card_cycle(self, boot_offset=0):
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

    self.assertEqual(t.CP.safetyConfigs[0].safetyParam, 5)

    elapsed = 0

    def cycle(active, packets=None, delay=0):
      nonlocal elapsed
      elapsed += delay
      now = (t.frame + 1) * DT_NS + elapsed
      sm.data["carControl"] = command.as_reader() if active else structs.CarControl().as_reader()
      sm.logMonoTime.update(carControl=now - 1, carControlSP=now - 1, onroadEvents=now - 1)
      raw = []
      if packets is None:
        packets = [(now, t.bus_frames())]
      for stamp, frames in packets:
        event = log.Event.new_message(valid=True, logMonoTime=stamp + boot_offset if stamp else 0)
        can = event.init("can", len(frames))
        for f, (addr, dat, bus) in zip(can, frames, strict=True):
          f.address, f.dat, f.src = addr, dat, bus
        raw.append(event.to_bytes())
      with patch("openpilot.selfdrive.car.card.time") as clock, patch("openpilot.cereal.messaging.drain_sock_raw", return_value=raw):
        clock.clock_gettime_ns.return_value = now + boot_offset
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

    return t, cycle

  def test_card_sendcan_with_retained_commands(self):
    t, cycle = self.make_card_cycle()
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

  def assert_commands(self, t, enabled):
    self.assertEqual(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"], enabled)
    long = t.sent_values("ACM_longitudinalRequest")
    self.assertEqual(long["ACM_longInterfaceEnable"], enabled)
    if enabled:
      self.assertGreater(long["ACM_AccelerationRequest"], 0.)
    else:
      self.assertEqual(long["ACM_AccelerationRequest"], 0.)
      lka = t.sent_values("ACM_lkaHbaCmd")
      self.assertEqual((lka["ACM_lkaActToi"], lka["ACM_lkaStrToqReq"]), (0, 0))
      relay = t.sent_values("VDM_AdasSts", 2)
      if relay:
        self.assertNotIn(relay["VDM_UserAdasRequest"], (3, 4))

  @parameterized.expand(["down_first", "acc_first", "same_packet", "tied_packets", "regressed", "missing_time", "future", "stale", "duplicate_acc"])
  def test_card_packet_order(self, order):
    # A fixed offset between boot time (pandad) and monotonic time (controls).
    t, cycle = self.make_card_cycle(boot_offset=1_000_000_000 if order == "down_first" else 0)
    t.speed = 10.
    for _ in range(20):
      cycle(False)
    t.stalk, t.acc = 3, True
    now = (t.frame + 1) * DT_NS
    earlier = now - 4_000_000
    frames = t.bus_frames()
    status = [f for f in frames if f[0] == 0x100 and f[2] == 2]
    rest = [f for f in frames if f not in status]
    self.assertEqual(len(status), 1)
    packets = {
      "down_first": [(earlier, rest), (now, status)],
      "acc_first": [(earlier, status), (now, rest)],
      "same_packet": [(now, frames)],
      "tied_packets": [(now, rest), (now, status)],
      "regressed": [(now, status), (earlier, rest)],
      "missing_time": [(earlier, rest), (0, status)],
      "future": [(earlier, rest), (now + 1, status)],
      "stale": [(earlier, rest), (now, status)],
      "duplicate_acc": [(earlier, frames), (now, status)],
    }[order]
    cs = cycle(False, packets, delay=50_000_000 if order == "stale" else 0)
    self.assertTrue(cs.cruiseState.enabled)
    accepted = order == "down_first"
    self.assertEqual(cs.blockPcmEnable, not accepted)
    if not accepted:
      self.assert_commands(t, False)
    # Even a subsequent fresh command asking for both axes must not activate a rejected session.
    for t.stalk in (3, 0, 0):
      cycle(True)
      self.assert_commands(t, accepted)

  @parameterized.expand([4, 5])
  def test_card_acc_after_status_gap(self, gap):
    t, cycle = self.make_card_cycle()
    for _ in range(20):
      cycle(False)
    t.stalk = 3
    cycle(False)
    t.stalk = 0
    for _ in range(gap - 1):
      frames = [f for f in t.bus_frames() if not (f[0] == 0x100 and f[2] == 2)]
      cycle(False, [((t.frame + 1) * DT_NS, frames)])
    t.acc = True
    self.assertEqual(cycle(False).blockPcmEnable, gap == 5)
    cycle(True)
    self.assert_commands(t, gap == 4)

  @parameterized.expand(["first_packet", "stationary"])
  def test_card_unrequested_acc(self, start):
    t, cycle = self.make_card_cycle()
    if start == "stationary":
      t.speed = 0.
      for _ in range(20):
        cycle(False)
    t.acc = True
    if start == "first_packet":
      # The port registers messages lazily on its first update. Send ACC from
      # packet one, then check the first parsed high status and all repeats.
      self.assertEqual(t.frame, 0)
      self.assertTrue(cycle(True).blockPcmEnable)
      self.assert_commands(t, False)
    for _ in range(20):
      cs = cycle(True)
      self.assertTrue(cs.cruiseState.enabled and cs.blockPcmEnable)
      self.assert_commands(t, False)
    t.speed = 10.
    for _ in range(5):
      self.assertTrue(cycle(True).blockPcmEnable)
      self.assert_commands(t, False)

  @parameterized.expand([499_999_999, 500_000_000, 500_000_001])
  def test_card_acc_deadline(self, delay):
    t, cycle = self.make_card_cycle()
    for _ in range(20):
      cycle(False)
    t.stalk = 3
    press = (t.frame + 1) * DT_NS
    cycle(False)
    for _ in range(49):
      cycle(False)
    t.acc = True
    # Drain one cycle later so processing time cannot stand in for the ACC timestamp.
    cs = cycle(False, [(press + delay, t.bus_frames())], delay=DT_NS)
    self.assertEqual(cs.blockPcmEnable, delay >= 500_000_000)
    t.stalk = 0
    cycle(True)
    self.assert_commands(t, delay < 500_000_000)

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

  @parameterized.expand([(kit, detent, phase, hold) for kit in (False, True) for detent in (1, 2)
                         for phase in range(10) for hold in (0, 1, 5)])
  def test_brake_cancel_first_request(self, kit, detent, phase, hold):
    # 10 Hz reports and heartbeats against 100 Hz CAN. A short tap can fit between reports.
    r = Rig(1, kit=kit)
    t = r.truck

    def step():
      r.step(fresh=r.sm.frame % 10 == phase)

    t.stalk = 1
    step()
    t.stalk = 0
    for _ in range(12):
      step()
    self.assertTrue(r.mads.active and t.safety.get_controls_allowed_lateral())
    t.brake = True
    for _ in range(4):
      step()
      self.assertTrue(r.mads.enabled and not r.mads.active)
    t.stalk = detent
    step()
    self.assert_idle(r)
    t.stalk = 0
    # Let Panda receive the disengaged heartbeat before brake release.
    for _ in range(12):
      step()
      self.assert_idle(r)
    t.brake = False
    cruise = hold == 0
    for _ in range(12 if cruise else 63):
      step()
      self.assert_idle(r)
      self.assertFalse(t.safety.get_controls_allowed_lateral())
    self.assertFalse(r.sm["pandaStates"][0].controlsAllowedLateral)

    t.stalk = 3 if cruise else 1
    for _ in range(hold or 1):
      step()
      self.assertFalse(r.enabled or r.mads.enabled)
    t.stalk, t.acc = 0, cruise
    for _ in range(22):
      step()
      self.assertTrue(t.safety.get_controls_allowed_lateral())
      self.assertEqual((r.enabled, r.mads.active), (cruise, True))
      self.assertFalse(r.events.has(E.controlsMismatch))
    self.assertTrue(r.admission.lat.active and t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    self.assertEqual(r.admission.long.active, cruise)
    if kit:
      self.assertEqual(t.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"], cruise)

  @parameterized.expand([False, True])
  def test_brake_stop_invalidates_only_that_pause(self, kit):
    r = Rig(1, kit=kit)
    t = r.truck
    r.cruise()
    for _ in range(4):
      r.step()
    for t.speed in (0., 0., 15.):
      r.step()
      self.assertTrue(r.enabled and r.mads.active)
    t.acc = False
    for minimum in (1., 0., 1.):
      t.brake = True
      for t.speed in (minimum, 1., 4., 15.):
        r.step()
        self.assertTrue(r.mads.enabled and not r.mads.active)
        self.assertFalse(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      t.brake = False
      r.step()
      self.assertTrue(t.safety.get_controls_allowed_lateral())
      for _ in range(12):
        r.step()
        if minimum == 0.:
          self.assert_idle(r)
      if minimum == 0.:
        r.tap()
        for _ in range(4):
          r.step()
      self.assertTrue(r.mads.active and t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertFalse(r.enabled)

  @parameterized.expand(["denied", "no_report", "lost"])
  def test_brake_pause_lost_permission(self, reason):
    r = Rig(1, kit=True)
    r.cruise()
    for _ in range(4):
      r.step()
    t = r.truck
    t.brake, t.acc = True, False
    for _ in range(4):
      r.step()
    self.assertTrue(r.mads.enabled and not r.mads.active)
    t.brake = False
    for _ in range(25):
      r.step(fresh=False)
      self.assertTrue(r.mads.enabled and not r.mads.active)
      self.assertFalse(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    r.step(fresh=reason != "no_report", allowed=reason != "denied", loss=reason == "lost")
    self.assertTrue(r.events.has(E.controlsMismatch))
    self.assert_idle(r)
    for _ in range(12):
      r.step()
      self.assert_idle(r)

  def test_gesture_during_pending_pause_cancels(self):
    r = Rig(1)
    r.tap()
    for _ in range(5):
      r.step()
    r.truck.brake = True
    r.step()
    r.truck.brake = False
    # Up during a pause cancels on contact, even if no new Panda sample arrived.
    for _ in range(3):
      r.step(fresh=False)
    for r.truck.stalk in (1, 0):
      r.step(fresh=False)
      self.assert_idle(r)
    self.assertFalse(any(b.type == "lkas" and b.pressed for b in r.CS_prev.buttonEvents))
    for _ in range(80):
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

  @parameterized.expand([1, 3, 4])
  def test_hold_through_rolling_brake_release(self, held):
    r = Rig(1, kit=True)
    t = r.truck
    r.cruise()
    for _ in range(4):
      r.step()
    self.assertTrue(r.enabled and r.mads.active)
    t.brake, t.acc = True, False
    r.step()
    t.stalk = held
    r.step()
    t.brake = False
    for t.stalk in (held, held, 0, 0):
      r.step(allowed=True)
      self.assert_idle(r)
    t.acc = True
    r.step(allowed=True)
    self.assert_idle(r)
    t.acc = False
    r.step()
    r.cruise()
    self.assertTrue(r.enabled and r.mads.active)

  def test_five_mph_boundary(self):
    r = Rig(kit=True)
    # Neither the 0.01 km/h CAN signals nor Float32 carState can encode exactly 5 mph.
    floor = 5 * CV.MPH_TO_MS
    cs = SimpleNamespace(canValid=True, canTimeout=False, gearShifter=r.CS_prev.gearShifter, standstill=False, vEgoRaw=floor, vEgo=floor)
    self.assertTrue(moving_in_drive(cs, r.CP))
    cs.vEgo = math.nextafter(floor, 0.)
    self.assertFalse(moving_in_drive(cs, r.CP))
    for kph, expected in ((8.04, False), (8.05, False), (8.06, True)):
      r = Rig(kit=True)
      r.truck.speed = kph * CV.KPH_TO_MS
      for _ in range(20):
        r.step()
      r.cruise()
      self.assertEqual((r.enabled, r.mads.active), (expected, expected))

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
    for t.speed in (0., .5, 2., 5., 10.):
      r.step()
      self.assertTrue(r.enabled and r.mads.active)
      self.assertTrue(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertGreater(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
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


class RivianControlLoop(OpenpilotTestCase):
  """100 Hz synthetic CAN. Deliver published messages in process order, with a one-cycle command delay."""
  mode = 0
  mads_enabled = True

  def setUp(self):
    with patch.dict(os.environ, SCALE="1"):
      from openpilot.selfdrive.ui.sunnypilot.ui_state import UIStateSP
    self.ui = UIStateSP
    params = Params()
    params.put_bool("Mads", self.mads_enabled, block=True)
    params.put_bool("MadsUnifiedEngagementMode", True, block=True)
    params.put("MadsSteeringMode", self.mode, block=True)
    self.t, self.card = make_car(angle=True, long_kit=True, alpha_long=True, check_safety=False)
    self.card.initialized_prev = True
    self.sd = SelfdriveD(self.t.CP, self.card.CP_SP_capnp)
    self.sd.initialized, self.sd.startup_event = True, None
    self.sd.rk = Mock(lagging=False)
    self.controls = Controls()
    self.controls.get_params_sp(self.controls.sm)
    self.messages = {}
    for process in (self.card, self.sd, self.controls):
      process.pm = Mock(send=self.messages.__setitem__)
      sm = process.sm
      sm.update = Mock()
      for service in sm.services:
        sm.valid[service] = sm.alive[service] = sm.freq_ok[service] = True
    self.card.sm.seen["onroadEvents"] = True
    self.sd.sm.data["deviceState"] = log.DeviceState.new_message(freeSpacePercent=80)
    self.sd.sm.data["extrinsicsCalibration"] = log.ExtrinsicsCalibration.new_message(calStatus="calibrated")
    panda = log.PandaState.new_message(safetyModel="rivian", safetyParam=5, ignitionCan=True, controlsAllowed=True,
                                       controlsAllowedLateral=True, alternativeExperience=self.t.CP.alternativeExperience)
    self.sd.sm.data["pandaStates"] = [panda]
    sm = self.controls.sm
    sm.valid["lateralManeuverPlan"] = False
    sm.data["vehicleParameters"] = log.VehicleParameters.new_message(stiffnessFactor=1., steerRatio=self.t.CP.steerRatio)
    sm.data["longitudinalPlan"] = log.LongitudinalPlan.new_message(aTarget=.25)
    self.card.sm.logMonoTime.update(carControl=10_000_000_000, carControlSP=10_000_000_000)
    for _ in range(20):
      self.cycle()

  def deliver(self, sm, *services):
    for service in services:
      msg = self.messages[service].as_reader()
      sm.data[service] = getattr(msg, service)
      sm.valid[service] = msg.valid
      sm.logMonoTime[service] = msg.logMonoTime

  def cycle(self, stale=None, first=None, age=CONTROL_AGE_NS, frozen=None, panda_age=0, panda_updated=True):
    self.t.frame += 1
    now = 10_000_000_000 + self.t.frame * DT_NS
    self.card.sm.frame = self.sd.sm.frame = self.t.frame
    self.sd.sm.updated["pandaStates"] = panda_updated
    if panda_updated:
      self.sd.sm.recv_frame["pandaStates"] = self.t.frame
      self.sd.sm.logMonoTime["pandaStates"] = now - panda_age
    with patch("time.monotonic", return_value=now / 1e9), patch("time.monotonic_ns", return_value=now), \
         patch("time.clock_gettime_ns", return_value=now):
      raw = can_list_to_can_capnp(self.t.bus_frames())
      with patch("openpilot.cereal.messaging.drain_sock_raw", return_value=[raw]):
        self.card.step()
      with log.Event.from_bytes(self.messages["sendcan"]) as event:
        self.t.sent = [(f.address, f.dat, f.src) for f in event.sendcan]
      with patch("openpilot.cereal.messaging.recv_one", return_value=self.messages["carState"].as_reader()):
        self.sd.step()
      self.deliver(self.card.sm, "onroadEvents")
      sm = self.controls.sm
      self.deliver(sm, "carState", "selfdriveState", "selfdriveStateSP", "onroadEvents")
      self.status = self.ui.update_status(sm["selfdriveState"], sm["selfdriveStateSP"], sm["onroadEvents"])
      if stale:
        if frozen is not None:
          sm.data[stale] = frozen
        sm.logMonoTime[stale] = now - age
      if first:
        # A newer carState arrives between selfdrived accepting and controlsd reading that acceptance.
        cs = sm["carState"].as_builder()
        if first == "brake":
          cs.brakePressed = True
        else:
          cs.vEgoRaw = 2.
        sm.data["carState"] = cs.as_reader()
      self.controls.publish(*self.controls.state_control())
      self.controls.run_ext(sm, self.controls.pm)
      self.deliver(self.card.sm, "carControl", "carControlSP")
      self.deliver(self.sd.sm, "carControl", "controlsState")
      self.cc = self.card.sm["carControl"]

  def engage(self, cruise, first=None):
    self.t.stalk = 3 if cruise else 1
    self.cycle()
    self.t.stalk, self.t.acc = 0, cruise
    self.cycle(first=first)
    self.assertEqual(self.status, "engaged" if cruise else "lat_only", self.sd.events.names)
    if not first:
      for _ in range(3):
        self.cycle()
      self.assertTrue(self.cc.latActive)
      self.assertTrue(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertEqual(self.cc.longActive, cruise)

  def check_steering_only(self):
    self.assertTrue(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    long = self.t.sent_values("ACM_longitudinalRequest")
    self.assertEqual((long["ACM_longInterfaceEnable"], long["ACM_AccelerationRequest"]), (0, 0))

  def check_cruise_rejection(self, reason):
    self.assertTrue(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    self.t.eac_status = 2  # EPAS acknowledges the ongoing steering request
    self.assertEqual(self.status, "lat_only")
    if reason == "dip":
      self.t.speed = 2.24  # just above 5 mph
    for _ in range(20):
      self.cycle()
      self.check_steering_only()
    self.t.stalk = 3
    self.cycle()
    self.assertEqual(self.t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 3)
    self.t.stalk, self.t.acc = 0, True
    # Delay only the enable publication to controlsd. Its previous sample stays
    # fresh, but the new command reaches card exactly at the 100 ms deadline.
    if reason == "timeout":
      frozen = self.controls.sm["selfdriveState"]
      for age in range(DT_NS, CONTROL_AGE_NS, DT_NS):
        self.cycle(stale="selfdriveState", frozen=frozen, age=age)
        self.assertTrue(self.sd.enabled and not self.cc.enabled)
        self.check_steering_only()
    self.cycle()
    self.assertTrue(self.sd.enabled and self.cc.enabled and self.cc.longActive)
    self.check_steering_only()
    if reason == "dip":
      self.t.speed = 2.23  # below the floor before card receives the command
    self.cycle()
    self.check_steering_only()
    self.assertTrue(self.card.CC_prev.cruiseControl.cancel)
    self.assertTrue(self.card.admission.cruise_denied)
    self.cycle()
    self.assertTrue(self.messages["carState"].carState.carNotReady)
    self.assertEqual(self.status, "lat_only")
    ss = self.messages["selfdriveState"].selfdriveState
    self.assertEqual(ss.alertText1, "Cruise Off, Steering Stays On")
    self.assertEqual(ss.alertSound, log.SelfdriveState.AudibleAlert.disengage)
    self.t.speed = 15.
    for _ in range(12):
      self.assertFalse(self.sd.enabled or self.cc.enabled or self.cc.longActive or self.cc.cruiseControl.resume)
      self.assertTrue(self.cc.latActive and self.cc.cruiseControl.cancel)
      self.check_steering_only()
      self.cycle()
    self.t.acc = False
    for _ in range(4):
      self.cycle()
      self.check_steering_only()
    self.engage(True)
    self.assertTrue(self.t.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"])

  def check_off(self):
    self.assertFalse(self.cc.enabled or self.cc.latActive or self.cc.longActive or self.cc.actuators.accel or self.cc.cruiseControl.resume)
    self.assertFalse(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    long = self.t.sent_values("ACM_longitudinalRequest")
    self.assertEqual((long["ACM_longInterfaceEnable"], long["ACM_AccelerationRequest"]), (0, 0))
    self.assertEqual(self.status, "disengaged", self.messages["selfdriveState"].selfdriveState.alertType)
    self.assertFalse(self.sd.mads.active or self.sd.enabled)

  def check_refusal(self, cruise):
    self.assertFalse(self.cc.enabled or self.cc.latActive or self.cc.longActive or self.cc.actuators.accel)
    self.assertEqual(self.cc.cruiseControl.cancel, cruise)
    self.cycle()
    self.check_off()
    ss = self.messages["selfdriveState"].selfdriveState
    self.assertEqual(ss.alertSound, log.SelfdriveState.AudibleAlert.warningImmediateSystem)
    self.assertEqual(ss.alertType, "controlsMismatch/immediateDisable")
    for _ in range(12):
      self.cycle()
      self.check_off()


@parameterized_class(("mads_enabled", "mode"), [(False, 0), (True, 0), (True, 1), (True, 2)])
class TestRivianActiveCruise(RivianControlLoop):
  def run_to_press(self, stopped, stale):
    self.engage(True)
    self.t.eac_status = 2
    if stopped:
      self.t.speed = 0.
      self.controls.sm["longitudinalPlan"].shouldStop = True
    self.t.send_tracks = not stale
    # Engagement ends on a complete track set. The port times out at 500 ms.
    for _ in range(50):
      self.cycle()
    self.assertEqual(self.card.rivian.CS.radar_ready, not stale)
    self.assertEqual(self.messages["radarTracks"].radarTracks.errors.radarUnavailableTemporary, stale)

  def radar_cycle(self):
    # Forward the latest track errors as radard would, one cycle after card publishes them.
    self.sd.sm.data["radarState"] = log.RadarState.new_message(radarErrors=self.messages["radarTracks"].radarTracks.errors)
    self.cycle()

  @parameterized.expand([(stopped, radar, detent) for stopped in (False, True) for radar in ("fresh", "stale", "delayed") for detent in (0, 3, 4)])
  def test_down_during_cruise(self, stopped, radar, detent):
    stale = radar != "fresh"
    self.run_to_press(stopped, stale)
    self.t.stalk = detent
    if radar == "delayed":
      self.cycle()  # the port can block the press before selfdrived sees radar loss
    else:
      self.radar_cycle()
    self.assertEqual(self.t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 0 if stale else detent)
    self.assertEqual(self.card.rivian.CC.engage_request_blocked, stale and bool(detent))
    self.assertFalse(self.card.admission.cruise_denied)
    self.t.stalk = 0
    for _ in range(3):
      self.radar_cycle()
      self.assertFalse(self.messages["carState"].carState.carNotReady)
      self.assertEqual(self.messages["selfdriveState"].selfdriveState.state, "softDisabling" if stale else "enabled")
      self.assertEqual(self.sd.events.has(E.radarTempUnavailable), stale)
      self.assertTrue(self.cc.longActive and self.cc.latActive)
      self.assertFalse(self.cc.cruiseControl.cancel or self.cc.cruiseControl.resume)
      self.assertTrue(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      request = self.t.sent_values("ACM_longitudinalRequest")
      self.assertTrue(request["ACM_longInterfaceEnable"])
      accel = request["ACM_AccelerationRequest"]
      if stopped:
        self.assertLess(accel, 0.)
      elif stale:
        self.assertEqual(accel, 0.)
      else:
        self.assertGreater(accel, 0.)

    self.t.send_tracks = True
    for _ in range(6):
      self.radar_cycle()
      self.assertTrue(self.cc.longActive and self.cc.latActive)
      if stopped:
        self.assertLess(self.t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
    self.assertEqual(self.messages["selfdriveState"].selfdriveState.state, "enabled")
    if not stopped:
      self.assertGreater(self.t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
    self.t.stalk = 1
    self.radar_cycle()
    self.check_off()

  def test_persistent_radar_loss_ends_hold(self):
    self.run_to_press(stopped=True, stale=True)
    self.t.stalk = 3
    self.radar_cycle()
    self.t.stalk = 0
    self.assertEqual(self.messages["selfdriveState"].selfdriveState.state, "softDisabling")
    for _ in range(self.sd.state_machine.soft_disable_timer):
      self.radar_cycle()
      self.assertLess(self.t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
    self.assertFalse(self.sd.enabled)
    self.t.send_tracks = True
    for _ in range(10):
      self.radar_cycle()
      self.check_off()


class TestRivianControlLoop(RivianControlLoop):
  @parameterized.expand([(cruise, reason) for cruise in (False, True) for reason in ("brake", "dip")])
  def test_refused_first_command(self, cruise, reason):
    self.engage(cruise, first=reason)
    self.check_refusal(cruise)

  @parameterized.expand([(mode, service) for mode in ("steering", "cruise", "hold")
                         for service in ("selfdriveState", "selfdriveStateSP", "carState")])
  def test_session_loss(self, mode, service):
    cruise = mode != "steering"
    self.engage(cruise)
    if mode == "hold":
      self.t.speed = 0.
      self.controls.sm["longitudinalPlan"].shouldStop = True
      for _ in range(6):
        self.cycle()
      self.assertTrue(self.cc.longActive)
      self.assertLess(self.t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
    self.cycle(stale=service)
    self.check_refusal(cruise)
    self.t.acc, self.t.speed = False, 15.
    for _ in range(20):
      self.cycle()
      self.check_off()
    self.engage(cruise)

  def test_prolonged_stale_then_recovery(self):
    self.engage(False)
    frozen = self.controls.sm["selfdriveStateSP"]
    self.cycle(stale="selfdriveStateSP", frozen=frozen)
    for i in range(1, 36):
      self.cycle(stale="selfdriveStateSP", age=CONTROL_AGE_NS + i * DT_NS, frozen=frozen)
      self.check_off()
    for _ in range(10):
      self.cycle()
      self.check_off()
    self.engage(False)

  @parameterized.expand([1, 2])
  def test_keep_steering_and_driver_cancel(self, detent):
    self.engage(True)
    self.t.acc, self.t.brake = False, True
    for _ in range(3):
      self.cycle()
      self.assertEqual(self.status, "lat_only")
      self.assertTrue(self.cc.latActive)
      self.assertTrue(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertFalse(self.t.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"])
    self.t.stalk = detent
    self.cycle()
    self.check_off()
    self.t.stalk, self.t.brake = 0, False
    for _ in range(12):
      self.cycle()
      self.check_off()

  def test_dead_control_socket_then_fresh_command(self):
    self.engage(True)
    active, active_sp = self.cc, self.card.sm["carControlSP"]
    self.card.sm.alive["carControl"] = False
    self.card.sm.logMonoTime["carControl"] -= CONTROL_AGE_NS
    self.cycle()
    self.assertFalse(self.t.sent)
    self.assertEqual(self.status, "disengaged")
    self.card.sm.alive["carControl"] = True
    # An enabled publisher missed the off state and sent a new packet.
    self.card.sm.data.update(carControl=active, carControlSP=active_sp)
    self.cycle()
    self.check_off()

  def test_fresh_stop_and_driver_cancel(self):
    self.engage(True)
    self.t.speed = 0.
    self.controls.sm["longitudinalPlan"].shouldStop = True
    for _ in range(6):
      self.cycle()
    for _ in range(25):
      self.cycle(stale="selfdriveState", age=CONTROL_AGE_NS - 1)
      self.assertEqual(self.status, "engaged")
      self.assertTrue(self.cc.longActive)
      self.assertLess(self.t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
    self.t.stalk = 1
    self.cycle()
    self.check_off()
    self.assertTrue(self.cc.cruiseControl.cancel)
    self.assertFalse(self.sd.events.has(E.controlsMismatch))

  @parameterized.expand(["request", "park", "reverse", "neutral", "carControl", "carControlSP"])
  def test_revocation_under_brake_until_acknowledged(self, reason):
    self.engage(True)
    self.t.brake, self.t.acc = True, False
    self.cycle()
    self.assertEqual(self.status, "lat_only")
    active = self.cc, self.card.sm["carControlSP"]
    if reason == "request":
      self.t.gear_request = 2
      self.cycle()
      self.t.gear_request = 4
    elif reason in ("park", "reverse", "neutral"):
      gear = {"park": 1, "reverse": 2, "neutral": 3}[reason]
      frames = self.t.bus_frames
      with patch.object(self.t, "bus_frames", lambda: [self.t._msg("pt", "VDM_PropStatus", 0, {"VDM_Prndl_Status": gear}), *frames()]):
        self.cycle()
      self.assertEqual(self.sd.CS_prev.gearShifter, "drive")
    else:
      # 99 ms at state_update, 101 ms at apply. The next command is fresh again.
      apply = self.card.controls_update
      now = 10_000_000_000 + (self.t.frame + 1) * DT_NS
      self.card.sm.logMonoTime[reason] = now - CONTROL_AGE_NS + 1_000_000

      def delayed(*args):
        with patch("time.monotonic", return_value=(now + 2_000_000) / 1e9):
          apply(*args)

      with patch.object(self.card, "controls_update", delayed):
        self.cycle()
      self.assertFalse(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.cycle()
    self.check_off()
    for _ in range(3):
      # Simulate controls missing the off publication. Repeat cancel even if latActive is masked.
      cc = active[0].as_builder()
      cc.latActive = False
      self.card.sm.data.update(carControl=cc.as_reader(), carControlSP=active[1])
      self.cycle()
      self.assertTrue(any(b.type == "cancel" for b in self.sd.CS_prev.buttonEvents))
      self.check_off()
    self.t.brake = False
    for _ in range(5):
      self.cycle()
      self.check_off()
    self.engage(False)

  @parameterized.expand(["dip", "timeout"])
  def test_cruise_rejected_while_steering(self, reason):
    self.engage(False)
    self.check_cruise_rejection(reason)

  @parameterized.expand([False, True])
  def test_brake_with_delayed_stock_acc_withdrawal(self, delayed_command):
    self.engage(True)
    active, stamp = self.cc, self.card.sm.logMonoTime["carControl"]
    self.t.brake = True
    for _ in range(4):
      self.cycle()
      self.assertEqual(self.status, "lat_only")
      self.check_steering_only()
      if delayed_command:
        # Card keeps the last pre-brake command through release, still within 100 ms.
        self.card.sm.data["carControl"] = active
        self.card.sm.logMonoTime["carControl"] = stamp
    self.t.brake, self.t.acc = False, delayed_command
    for _ in range(4):
      self.cycle()
      self.assertEqual(self.status, "lat_only")
      self.assertTrue(self.cc.latActive)
      self.assertEqual(self.cc.cruiseControl.cancel, delayed_command)
      self.check_steering_only()


class TestRivianBrakePause(RivianControlLoop):
  mode = 1

  def pause(self, cruise):
    self.engage(cruise)
    self.t.brake, self.t.acc = True, False
    for _ in range(4):
      self.cycle()
      self.check_paused()

  @parameterized.expand(["dip", "timeout"])
  def test_cruise_rejected_after_resume(self, reason):
    self.pause(True)
    self.t.brake = False
    for _ in range(5):
      self.cycle()
    self.check_cruise_rejection(reason)

  def test_sustained_pause_and_release_at_stop(self):
    self.pause(False)
    self.t.speed = 0.
    for _ in range(100):
      self.cycle()
      self.check_paused()
    self.t.brake = False
    for self.t.speed in (0., 0., 5., 15.):
      self.cycle()
      self.check_off()

  @parameterized.expand([False, True])
  def test_brake_stop_then_moving_release(self, cruise):
    self.pause(cruise)
    for self.t.speed in (0., 1., 3., 0., *[i / 10 for i in range(51)]):
      self.cycle()
      self.check_paused()
    self.assertTrue(moving_in_drive(self.sd.CS_prev, self.t.CP))
    self.t.brake = False
    self.cycle()
    self.check_off()
    self.assertEqual(self.messages["selfdriveState"].selfdriveState.alertText1, "RivPilot Off")
    for _ in range(12):
      self.cycle()
      self.check_off()
    assert self.controls.rivian_session is not None
    self.assertFalse(self.sd.mads.enabled or self.controls.rivian_session.paused or self.card.admission.pause_time)
    self.assertIsNone(self.card.admission.cancel_time)
    self.t.speed = 15.
    self.cycle()
    self.engage(cruise)

  @parameterized.expand([False, True])
  def test_brake_cancel_then_permission_mismatch(self, cruise):
    self.pause(True)
    self.t.speed, self.t.stalk = 0., 2
    self.cycle()
    self.check_off()
    self.assertEqual(self.messages["selfdriveState"].selfdriveState.alertText1, "RivPilot Off")
    self.t.stalk, self.t.speed = 0, 15.
    panda = self.sd.sm["pandaStates"][0]
    panda.controlsAllowedLateral = False
    for _ in range(76):
      self.cycle()
      self.check_off()
    self.t.brake = False
    for _ in range(4):
      self.cycle()
      self.check_off()
    # The new request supplies native permission between publications.
    self.t.stalk = 3 if cruise else 1
    self.cycle(panda_updated=False)
    self.t.stalk, self.t.acc = 0, cruise
    self.cycle(panda_updated=False)
    self.assertEqual(self.status, "engaged" if cruise else "lat_only")
    panda.controlsAllowedLateral = True
    for _ in range(4):
      self.cycle()
    self.assertTrue(self.cc.latActive and self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    panda.controlsAllowedLateral = False
    self.cycle()
    self.assertTrue(self.sd.mads.active)
    self.cycle()
    self.assertTrue(self.sd.events.has(E.controlsMismatch))
    self.assertFalse(self.sd.mads.enabled or self.sd.enabled or self.cc.latActive or self.cc.longActive)
    self.assertEqual(self.cc.cruiseControl.cancel, cruise)
    for _ in range(5):
      self.cycle()
      self.assertFalse(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertFalse(self.t.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"])
      self.assertEqual(self.card.CC_prev.cruiseControl.cancel, cruise)

  def check_paused(self):
    self.assertEqual(self.status, "override", self.sd.events.names)
    self.assertTrue(self.sd.mads.enabled)
    self.assertFalse(self.sd.mads.active or self.sd.enabled or self.cc.latActive or self.cc.longActive)
    self.assertFalse(self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    self.assertFalse(self.t.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"])
    self.assertFalse(self.t.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"])

  @parameterized.expand([False, True])
  def test_resume_steering_only_after_post_release_report(self, cruise):
    self.pause(cruise)
    self.t.brake = False
    for i in range(6):
      self.cycle(panda_age=i * DT_NS)
      self.check_paused()
    self.cycle()
    for _ in range(4):
      self.cycle()
      self.assertEqual(self.status, "lat_only")
      self.assertTrue(self.cc.latActive and self.t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertFalse(self.cc.enabled or self.cc.longActive or self.cc.cruiseControl.resume)
      self.assertFalse(self.t.sent_values("ACM_longitudinalRequest")["ACM_longInterfaceEnable"])

  @parameterized.expand(["stopped", "slow", "brake_again", "gear", "up1", "up2", "down", "denied", "heartbeat", "restart",
                         "stale", "panda_restart", "panda_fault", "card_restart", "bad_speed"])
  def test_pause_cannot_survive_interruption(self, reason):
    panda = self.sd.sm["pandaStates"][0]
    panda.uptime = 30
    self.pause(True)
    self.t.brake = False
    self.cycle()
    self.check_paused()
    if reason in ("stopped", "slow"):
      self.t.speed = 0. if reason == "stopped" else 2.
    elif reason == "brake_again":
      self.t.brake = True
    elif reason == "gear":
      self.t.gear_request = 2
    elif reason in ("up1", "up2", "down"):
      self.t.stalk = {"up1": 1, "up2": 2, "down": 3}[reason]
    elif reason == "denied":
      panda.controlsAllowedLateral = False
    elif reason == "heartbeat":
      panda.heartbeatLost = True
    elif reason == "restart":
      self.controls.rivian_session = RivianControlSession()
    elif reason == "panda_restart":
      panda.uptime = 1
    elif reason == "panda_fault":
      panda.faultStatus = "faultTemp"
    elif reason == "card_restart":
      self.card.admission = RivianAdmission(self.t.CI)
    elif reason == "bad_speed":
      self.t.speed_vdm = 1.
    self.cycle(panda_age=250_000_000 if reason == "stale" else DT_NS if reason == "restart" else 0)
    self.t.stalk, self.t.gear_request, self.t.brake, self.t.speed, self.t.speed_vdm = 0, 4, False, 15., None
    panda.controlsAllowedLateral, panda.heartbeatLost, panda.faultStatus = True, False, "none"
    for _ in range(10):
      self.cycle()
      self.check_off()
