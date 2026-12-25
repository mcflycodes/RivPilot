"""Synthetic Rivian requests through the port, card admission and both engagement machines."""
import math
from types import SimpleNamespace
from unittest.mock import Mock, patch

from opendbc.car import structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.rivian.stalk import STALK_MIN_REQUEST_SPEED
from opendbc.car.rivian.tests.harness_sim import DT_NS
from openpilot.cereal import log
from openpilot.common.parameterized import parameterized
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
    for kph, expected in ((8.04, False), (8.05, True)):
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
