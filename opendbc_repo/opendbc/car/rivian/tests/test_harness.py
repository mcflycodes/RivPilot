"""Synthetic harness matrix adapted from AdventurePilot dev-src e056f4d3a5 and RivPilot 7f194120ab."""
import unittest
from unittest.mock import patch

from opendbc.car import structs
from opendbc.car.car_helpers import get_car
from opendbc.car.can_definitions import CanData
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.rivian.harness import finish_harness_fingerprint
from opendbc.car.rivian.harness_carstate import BSM_TIMEOUT_NS, MAX_SET_SPEED, MIN_SET_SPEED, WHEEL_BUTTONS_TIMEOUT_NS
from opendbc.car.rivian.carstate import CarState
from opendbc.car.rivian.interface import CarInterface
from opendbc.car.rivian.radar_interface import RadarInterface
from opendbc.car.rivian.tests.harness_sim import DT_NS, R1S_VIN, R1T_VIN, Truck, fingerprint, get_params
from opendbc.car.rivian.values import CAR, RivianFlags
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP

ButtonType = structs.CarState.ButtonEvent.Type


class TestHarnessDetection(unittest.TestCase):
  def test_matrix(self):
    for angle in (False, True):
      for kit in (False, True):
        for alpha in (False, True):
          for vin in (R1T_VIN, R1S_VIN, ""):
            truck = Truck(angle, kit, alpha, vin)
            cp, sp = truck.CP, truck.CP_SP
            self.assertEqual(bool(cp.flags & RivianFlags.ANGLE_HARNESS), angle)
            self.assertEqual(bool(sp.flags & RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE), kit)
            self.assertFalse(cp.dashcamOnly)
            self.assertEqual(cp.radarUnavailable, not kit)
            self.assertEqual(len(cp.safetyConfigs), 1)
            long = alpha and (not angle or kit)
            self.assertEqual(cp.openpilotLongitudinalControl, long)
            self.assertEqual(cp.safetyConfigs[0].safetyParam, 4 * angle + long)
            self.assertAlmostEqual(cp.wheelbase, 3.45 if angle and vin == R1T_VIN else 3.08, places=5)
            CarInterface(cp.as_reader(), sp)
            truck.step()
            self.assertTrue(truck.sent)
            if angle:
              truck.step(lat_active=True, long_active=True, torque=1, accel=1)
              self.assertTrue((0x110, 0) in truck.sent_addrs())

  def test_malformed_markers_stay_passive(self):
    for addr in (0x1310, 0x131a):
      fp = fingerprint(True, True, radar=True)
      fp[1][addr] = 1
      cp = CarInterface.get_params(CAR.RIVIAN_R1, fp, [], True, False, False)
      self.assertTrue(cp.dashcamOnly)
      self.assertFalse(cp.openpilotLongitudinalControl)

  def test_padded_kit_marker_and_invalid_radar_dlc(self):
    fp = fingerprint(True, True)
    fp[1].update({0x131a: 8, 0x500: 1})
    cp = CarInterface.get_params(CAR.RIVIAN_R1, fp, [], True, False, False)
    sp = CarInterface.get_params_sp(cp, CAR.RIVIAN_R1, fp, [], True, False, False)
    self.assertTrue(sp.flags & RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE)
    self.assertFalse(cp.radarUnavailable)
    self.assertTrue(cp.openpilotLongitudinalControl)

  def test_cold_start(self):
    for angle in (True, False):
      truck = Truck(angle, True, True)
      state, _ = truck.CI.update([(DT_NS, [])])
      self.assertFalse(state.canValid)
      self.assertFalse(state.cruiseState.enabled)
      self.assertFalse(state.buttonEvents)
      self.assertFalse(truck.CS.increase_button)

  def test_wrong_bus(self):
    fp = fingerprint(True, True)
    fp[0].update(fp[1])
    fp[1].clear()
    cp = CarInterface.get_params(CAR.RIVIAN_R1, fp, [], False, False, False)
    sp = CarInterface.get_params_sp(cp, CAR.RIVIAN_R1, fp, [], False, False, False)
    self.assertEqual((cp.flags, sp.flags), (0, 0))

  def test_gen2(self):
    truck = Truck(True, True, True, gen2=True)
    self.assertEqual(truck.CP.flags, RivianFlags.GEN2)
    self.assertTrue(truck.CP.dashcamOnly)
    truck.step(lat_active=True)
    self.assertFalse(truck.sent)

  def test_fingerprint_budget_with_fast_can(self):
    packets = iter([[[CanData(0x321, bytes(7), 0)]] * 4 for _ in range(20)])
    fp = fingerprint()
    with patch("time.monotonic", return_value=0.):
      finish_harness_fingerprint(fp, lambda wait_for_one=False: next(packets))
    self.assertEqual(fp, fingerprint())

  def test_cold_marker_after_warm_budget(self):
    packets = iter([[[CanData(0x321, bytes(7), 0)]]] * 100 + [[[CanData(0x1310, bytes(8), 1)]]])
    fp = (CAR.RIVIAN_R1, fingerprint(), "", [], structs.CarParams.FingerprintSource.can, True)
    with patch("opendbc.car.car_helpers.fingerprint", return_value=fp), patch.dict("os.environ", REPLAY=""):
      ci = get_car(lambda wait_for_one=False: next(packets), lambda msgs: None, lambda enabled: None, False, False)
    self.assertTrue(ci.CP.flags & RivianFlags.ANGLE_HARNESS)

  def test_interface_owns_fingerprint(self):
    self.assertTrue(callable(getattr(CarInterface, "configure_fingerprint", None)))

  def test_late_angle_marker(self):
    for kit in (False, True):
      truck = Truck(False, kit)
      truck.run(10)
      truck.step(extra_rx=[(0x1310, bytes(8), 1)], lat_active=True, torque=.5)
      for _ in range(5):
        self.assertTrue(truck.car_state.steerFaultPermanent)
        self.assertFalse(truck.sent)
        truck.step(lat_active=True, torque=.5)

  def test_marker_during_extended_detection_and_cached_loss(self):
    cache = None
    for marker in (True, False, False):
      packets = iter([[[CanData(0x321, bytes(7), 0)]], [[CanData(0x1310, bytes(8), 1)]] if marker else []])
      fp = (CAR.RIVIAN_R1, fingerprint(), "", [], structs.CarParams.FingerprintSource.can, True)
      with patch("opendbc.car.car_helpers.fingerprint", return_value=fp), patch("time.monotonic", side_effect=[0., .1, .2, 3., 4., 5.]):
        ci = get_car(lambda wait_for_one=False, packets=packets: next(packets, []), lambda msgs: None, lambda enabled: None, False, False, cache)
      self.assertEqual(bool(ci.CP.flags & RivianFlags.ANGLE_HARNESS), marker)
      if not marker:
        self.assertTrue(ci.CP.dashcamOnly)
      cache = ci.CP.as_reader()

  def test_missing_stalk_recovers_without_replaying(self):
    for angle in (False, True):
      truck = Truck(angle, True, False)
      truck.run(20)
      original = truck.bus_frames
      truck.bus_frames = lambda original=original: [m for m in original() if m[0] != 0x162]
      for _ in range(20):
        truck.step()
        self.assertNotIn((0x162, 2), truck.sent_addrs())
      truck.bus_frames = original
      truck.run(20)
      self.assertTrue(truck.car_state.canValid)
      self.assertFalse(truck.CS.permission_lost)
      if not truck.CP.dashcamOnly:
        self.assertTrue((0x162, 2) in truck.sent_addrs())

  def test_gen2_kit(self):
    for alpha in (True, False):
      cp, sp = get_params(False, True, alpha, gen2=True)
      self.assertTrue(sp.flags & RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE)
      self.assertFalse(cp.radarUnavailable)
      self.assertTrue(cp.alphaLongitudinalAvailable)
      self.assertEqual(cp.openpilotLongitudinalControl, alpha)
      self.assertEqual(cp.safetyConfigs[0].safetyParam, int(alpha))

  def test_missing_radar(self):
    for angle in (False, True):
      truck = Truck(angle, True, True, radar=False)
      truck.step()
      self.assertFalse(truck.CP.radarUnavailable)
      self.assertFalse(truck.car_state.accFaulted)
      self.assertTrue(truck.CP.openpilotLongitudinalControl)
      radar = RadarInterface(truck.CP, truck.CP_SP)
      for frame in range(0, 101, 5):
        result = radar.update([(frame * DT_NS, [])])
        if frame >= 50 or angle:
          self.assertTrue(result.errors.radarUnavailableTemporary)
        else:
          self.assertIsNone(result)
      tracks = [(addr, bytes(8), 1) for addr in range(0x500, 0x520)]
      for start, missing in ((110, 0), (180, -1)):
        result = radar.update([(start * DT_NS, tracks)])
        self.assertFalse(any(result.errors.to_dict().values()))
        tracks[missing] = (tracks[missing][0], bytes(1), 1)
        result = radar.update([((start + 50) * DT_NS, tracks)])
        self.assertTrue(result.errors.radarUnavailableTemporary)
        tracks[missing] = (tracks[missing][0], bytes(8), 1)
        result = radar.update([((start + 55) * DT_NS, tracks)])
        self.assertFalse(any(result.errors.to_dict().values()))

      for frame in range(300, 550, 5):
        result = radar.update([(frame * DT_NS, [])])
        self.assertTrue(result.errors.radarUnavailableTemporary)
      result = radar.update([(550 * DT_NS, tracks)])
      self.assertFalse(any(result.errors.to_dict().values()))

  def test_late_tracks_gate_only_longitudinal(self):
    truck = Truck(True, True, True, radar=False)
    self.assertFalse(truck.CP.dashcamOnly)
    truck.run(20)
    truck.acc = True
    for present, frames in ((False, 10), (True, 10), (False, 51), (True, 10)):
      truck.send_tracks = present
      truck.run(frames, lat_active=True, long_active=True, accel=.5)
      self.assertEqual(bool(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"]), present)
      self.assertTrue(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])

  def test_stalk_hold_gap(self):
    for angle in (False, True):
      truck = Truck(angle, True, True)
      truck.run(10)
      truck.stalk = 4
      truck.step()
      original = truck.bus_frames
      truck.bus_frames = lambda original=original: [m for m in original() if m[0] != 0x162]
      truck.run(4)
      self.assertEqual(truck.CS.stalk_down_counter, 5)
      assert isinstance(truck.CI.CS, CarState)
      self.assertFalse(truck.CI.CS.vdm_adas_status)
      truck.step()
      self.assertEqual(truck.CS.stalk_down_counter, 0)

  def test_refused_torque_without_acc(self):
    truck = Truck()
    truck.run(5)
    truck.step(extra_rx=[truck._msg("pt", "ACM_lkaHbaCmd", 192, {"ACM_lkaStrToqReq": 2, "ACM_lkaActToi": 1})])
    self.assertTrue(truck.CS.permission_lost)

  def test_idle_torque_echo_does_not_hide_a_request(self):
    truck = Truck()
    truck.run(5)
    idle = truck._msg("pt", "ACM_lkaHbaCmd", 192, {"ACM_lkaStrToqReq": 0, "ACM_lkaActToi": 0})
    for torque, active in ((0, 0), (0, 1), (-1, 0), (1, 1)):
      echo = truck._msg("pt", "ACM_lkaHbaCmd", 192, {"ACM_lkaStrToqReq": torque, "ACM_lkaActToi": active})
      truck.step(extra_rx=[idle, echo, idle])
      self.assertEqual(truck.CS.torque_tx_refused, bool(torque or active))
      self.assertEqual(truck.CS.permission_lost, bool(torque or active))

  def test_refused_controls(self):
    truck = Truck(True, True, True)
    truck.engage_acc()
    for name, values in (("ACM_SteeringControl", {"ACM_EacEnabled": 1}), ("ACM_Status", {"ACM_FeatureStatus": 2}),
                         ("ACM_lkaHbaCmd", {"ACM_lkaStrToqReq": 1, "ACM_lkaActToi": 1})):
      truck.CS.torque_probe_sent = True
      truck.step(extra_rx=[truck._msg("pt", name, 192, values)])
      self.assertTrue(truck.CS.permission_lost, name)
      truck.step()
      self.assertFalse(truck.CS.permission_lost)
    for lost in (False, True):
      truck.step(extra_rx=[truck._msg("pt", "ACM_longitudinalRequest", 192, {"ACM_AccelerationRequest": 1})])
      self.assertEqual(truck.CS.permission_lost, lost)


class TestStalk(unittest.TestCase):
  """The ACC stalk is also the gear selector: a gear selection must never reach the ACM as an ACC request."""

  def _relayed(self, truck):
    return truck.CI.CS.vdm_adas_status[-1]["VDM_UserAdasRequest"]

  def test_requests_while_driving_are_relayed(self):
    for kwargs in (dict(), dict(long_kit=True, alpha_long=True)):
      truck = Truck(**kwargs)
      truck.run(5)
      for request in (3, 4, 0, 1, 2):
        truck.stalk = request
        truck.step()
        self.assertEqual(self._relayed(truck), request)

  def test_gear_selection_is_not_an_acc_request(self):
    truck = Truck()
    truck.speed = 0.0
    truck.run(5)
    truck.stalk = 3
    truck.step()
    self.assertEqual(self._relayed(truck), 0)
    self.assertTrue(truck.CS.stalk_gear_operation)
    # still held as the truck pulls away: it stays a gear selection until the stalk is released
    truck.speed = 10.0
    truck.run(20)
    self.assertEqual(self._relayed(truck), 0)
    truck.stalk = 0
    truck.step()
    truck.stalk = 3
    truck.step()
    self.assertEqual(self._relayed(truck), 3)

  def test_not_in_drive(self):
    truck = Truck()
    for gear, gear_request in ((2, 2), (3, 3), (1, 1), (4, 2)):
      truck.gear, truck.gear_request = gear, gear_request
      truck.stalk = 0
      truck.step()
      truck.stalk = 4
      truck.step()
      self.assertEqual(self._relayed(truck), 0, (gear, gear_request))

  def test_stop_and_go_keeps_resume_and_cancel(self):
    truck = Truck()
    truck.engage_acc()
    truck.speed = 0.0
    truck.run(5)
    for request in (4, 0, 1):
      truck.stalk = request
      truck.step()
      self.assertEqual(self._relayed(truck), request)


class TestSetSpeed(unittest.TestCase):
  angle = True

  def setUp(self):
    self.truck = Truck(angle=self.angle, long_kit=True, alpha_long=True)
    self.truck.speed = 60 * CV.MPH_TO_MS

  def _set_speed_mph(self):
    return self.truck.car_state.cruiseState.speed * CV.MS_TO_MPH

  def _click(self, button, frames=1):
    setattr(self.truck, button, True)
    self.truck.run(frames)
    setattr(self.truck, button, False)
    self.truck.run(2)

  def test_follows_the_cluster_speed_until_acc_is_on(self):
    truck = self.truck
    truck.run(10)
    self.assertAlmostEqual(self._set_speed_mph(), 60, delta=0.1)
    truck.speed = 40 * CV.MPH_TO_MS
    truck.run(100)
    self.assertAlmostEqual(self._set_speed_mph(), 40, delta=0.5)
    truck.engage_acc()
    truck.speed = 30 * CV.MPH_TO_MS
    truck.run(100)
    self.assertAlmostEqual(self._set_speed_mph(), 40, delta=0.5)

  def test_no_set_speed_without_openpilot_longitudinal(self):
    truck = Truck(long_kit=True, alpha_long=False)
    truck.increase = True
    truck.run(10)
    self.assertEqual(truck.car_state.cruiseState.speed, -1)

  def test_buttons(self):
    truck = self.truck
    truck.run(10)
    truck.engage_acc()
    start = self._set_speed_mph()
    self._click("increase")
    self.assertAlmostEqual(self._set_speed_mph(), start + 1, delta=0.01)
    self._click("decrease")
    self._click("decrease")
    self.assertAlmostEqual(self._set_speed_mph(), start - 1, delta=0.01)
    # held: to the next multiple of 5
    self._click("increase", frames=70)
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.01)
    self._click("decrease", frames=70)
    self.assertAlmostEqual(self._set_speed_mph(), 60, delta=0.01)

  def test_metric(self):
    truck = self.truck
    truck.metric = True
    truck.speed = 100 * CV.KPH_TO_MS
    truck.run(10)
    truck.engage_acc()
    self._click("increase")
    self.assertAlmostEqual(truck.car_state.cruiseState.speed * CV.MS_TO_KPH, 101, delta=0.1)
    self._click("increase", frames=70)
    self.assertAlmostEqual(truck.car_state.cruiseState.speed * CV.MS_TO_KPH, 110, delta=0.1)

  def test_limits(self):
    truck = self.truck
    truck.speed = 5.0
    truck.run(10)
    self.assertAlmostEqual(truck.car_state.cruiseState.speed, MIN_SET_SPEED, places=5)
    truck.speed = 84 * CV.MPH_TO_MS
    truck.run(10)
    truck.engage_acc()
    for _ in range(5):
      self._click("increase")
    self.assertAlmostEqual(truck.car_state.cruiseState.speed, MAX_SET_SPEED, places=5)

  def test_stalk_press_raises_the_set_speed_to_the_current_speed(self):
    truck = self.truck
    truck.run(10)
    truck.engage_acc()
    self._click("decrease", frames=70)
    self.assertAlmostEqual(self._set_speed_mph(), 55, delta=0.01)
    truck.stalk = 3
    truck.run(3)
    self.assertAlmostEqual(self._set_speed_mph(), 60, delta=0.1)
    # never down
    truck.stalk = 0
    truck.run(3)
    self._click("increase", frames=70)
    truck.stalk = 3
    truck.run(3)
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.01)

  def test_forward_lost_during_a_held_button(self):
    # the parser keeps the last frame for good: a forward that stops mid-press must not read as a held button
    for button, sign in (("increase", 1), ("decrease", -1)):
      truck = self.truck = Truck(angle=self.angle, long_kit=True, alpha_long=True)
      truck.speed = 60 * CV.MPH_TO_MS
      truck.run(10)
      truck.engage_acc()
      setattr(truck, button, True)
      truck.run(5)
      self.assertAlmostEqual(self._set_speed_mph(), 60 + sign, delta=0.01)
      truck.send_buttons = False
      truck.run(1000)
      self.assertAlmostEqual(self._set_speed_mph(), 60 + sign, delta=0.01, msg=button)
      self.assertFalse(truck.CS.increase_button or truck.CS.decrease_button)
      self.assertEqual(truck.CS.increase_counter + truck.CS.decrease_counter, 0)

      # the forward comes back still showing the button down: not a new press, and not a held one
      truck.send_buttons = True
      truck.run(200)
      self.assertAlmostEqual(self._set_speed_mph(), 60 + sign, delta=0.01, msg=button)
      # after a release the button works again
      setattr(truck, button, False)
      truck.run(3)
      self._click(button)
      self.assertAlmostEqual(self._set_speed_mph(), 60 + 2 * sign, delta=0.01, msg=button)

  def test_twenty_hz_forward(self):
    truck = self.truck
    truck.run(10)
    truck.engage_acc()
    truck.increase = True
    for frame in range(66):
      truck.send_buttons = frame % 5 == 0
      truck.step()
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.01)

  def test_repeat_requires_new_frame_at_hold_threshold(self):
    truck = self.truck
    truck.run(10)
    truck.engage_acc()
    truck.increase = True
    truck.run(65)
    truck.send_buttons = False
    truck.run(4)
    self.assertAlmostEqual(self._set_speed_mph(), 61, delta=0.01)
    truck.send_buttons = True
    truck.step()
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.01)
    truck.frame += 30  # no updates at all until after the stale threshold
    truck.run(80)
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.01)

  def test_short_gap_in_the_forward_is_not_a_timeout(self):
    truck = self.truck
    truck.run(10)
    truck.engage_acc()
    truck.increase = True
    truck.run(5)
    truck.send_buttons = False
    truck.run(WHEEL_BUTTONS_TIMEOUT_NS // DT_NS)
    self.assertTrue(truck.CS.increase_button)
    truck.step()
    self.assertFalse(truck.CS.increase_button)

  def test_button_down_before_the_first_frame_is_not_a_press(self):
    truck = self.truck
    truck.increase = True
    truck.decrease = True
    truck.run(10)
    truck.engage_acc()
    truck.run(200)
    self.assertAlmostEqual(self._set_speed_mph(), 60, delta=0.1)

  def test_no_gap_event_from_a_stale_forward(self):
    truck = self.truck
    truck.run(10)
    truck.send_buttons = False
    truck.run(WHEEL_BUTTONS_TIMEOUT_NS // DT_NS + 2)
    self.assertFalse(truck.car_state.buttonEvents)

  def _scroll_events(self, counter):
    self.truck.scroll = counter
    self.truck.step()
    events = self.truck.car_state.buttonEvents
    self.assertFalse(any(event.pressed for event in events))
    return [event.type for event in events]

  def test_scroll_starts_at_received_baseline_and_keeps_direction(self):
    self.truck.scroll = 37
    self.truck.step()
    self.assertEqual(self._scroll_events(37), [])
    self.assertEqual(self._scroll_events(38), [ButtonType.leftBlinker])
    self.assertEqual(self._scroll_events(38), [])
    self.assertEqual(self._scroll_events(37), [ButtonType.rightBlinker])

  def test_scroll_wraps_through_255_in_both_directions(self):
    self.truck.scroll = 0
    self.truck.run(10)
    for counter, expected in (
      (1, [ButtonType.leftBlinker]), (2, [ButtonType.leftBlinker]),
      (0, [ButtonType.rightBlinker] * 2), (255, [ButtonType.rightBlinker]),
      (255, []), (255, []), (254, [ButtonType.rightBlinker]),
      (255, [ButtonType.leftBlinker]), (0, [ButtonType.leftBlinker]),
      (255, [ButtonType.rightBlinker]), (0, [ButtonType.leftBlinker]),
    ):
      with self.subTest(counter=counter, expected=expected):
        self.assertEqual(self._scroll_events(counter), expected)

  def test_scroll_emits_one_release_per_detent_in_a_jump(self):
    self.truck.scroll = 0
    self.truck.run(10)
    self.assertEqual(self._scroll_events(3), [ButtonType.leftBlinker] * 3)
    self.assertEqual(self._scroll_events(254), [ButtonType.rightBlinker] * 5)
    self.assertEqual(self._scroll_events(254), [])

  def test_scroll_ignores_glitches_and_resyncs(self):
    self.truck.scroll = 0
    self.truck.run(10)
    self.assertEqual(self._scroll_events(50), [])
    self.assertEqual(self._scroll_events(51), [ButtonType.leftBlinker])
    self.assertEqual(self._scroll_events(10), [])
    self.assertEqual(self._scroll_events(0), [])
    self.assertEqual(self._scroll_events(1), [ButtonType.leftBlinker])

  def test_scroll_keeps_frame_order_in_a_can_batch(self):
    truck = self.truck
    truck.scroll = 0
    truck.run(10)
    packer = truck.packers["alt"]
    truck.send_buttons = False
    forwards = [packer.make_can_msg("WheelButtons_Fwd", 1, {"RightButton_Scroll": counter}) for counter in (1, 2, 1)]
    truck.step(extra_rx=forwards)
    self.assertEqual([(b.type, b.pressed) for b in truck.car_state.buttonEvents],
                     [(ButtonType.leftBlinker, False), (ButtonType.leftBlinker, False), (ButtonType.rightBlinker, False)])
    self.assertEqual(self._scroll_events(1), [])

  def test_scroll_is_quiet_while_stale_and_recovers_from_counter_reset(self):
    truck = self.truck
    truck.scroll = 10
    truck.run(10)
    truck.send_buttons = False
    for counter in range(WHEEL_BUTTONS_TIMEOUT_NS // DT_NS + 2):
      self.assertEqual(self._scroll_events(counter), [])
    truck.send_buttons = True
    self.assertEqual(self._scroll_events(0), [])
    self.assertEqual(self._scroll_events(1), [ButtonType.leftBlinker])

  def _drive_then_cancel(self):
    truck = self.truck
    truck.run(10)
    truck.engage_acc()
    self._click("increase", frames=70)  # 65 mph
    truck.acc = False
    truck.speed = 40 * CV.MPH_TO_MS
    truck.run(100)
    self.assertAlmostEqual(self._set_speed_mph(), 40, delta=0.5)

  def _hold_down(self, frames=60):
    truck = self.truck
    truck.stalk = 4
    truck.step()
    truck.acc = True
    truck.run(frames)
    truck.stalk = 0
    truck.run(2)

  def test_resume_is_off_unless_the_host_turns_it_on(self):
    self._drive_then_cancel()
    self._hold_down()
    self.assertAlmostEqual(self._set_speed_mph(), 40, delta=0.5)

  def test_resume(self):
    self.truck.CS.resume_enabled = True
    self._drive_then_cancel()
    self._hold_down()
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.01)
    # used up: a second hold in the same session does nothing
    self._click("decrease", frames=70)
    self._hold_down()
    self.assertAlmostEqual(self._set_speed_mph(), 60, delta=0.01)

  def test_resume_with_a_missing_frame(self):
    self.truck.CS.resume_enabled = True
    self._drive_then_cancel()
    original = self.truck.bus_frames
    gap = self.truck.frame + 30
    self.truck.bus_frames = lambda original=original: [m for m in original() if m[0] != 0x162 or self.truck.frame != gap]
    self._hold_down()
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.01)

  def test_stop_and_go_resume(self):
    self.truck.CS.resume_enabled = True
    self._drive_then_cancel()
    self.truck.engage_acc()
    self.truck.speed = 0
    self.truck.run(100)
    self._hold_down()
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.01)

  def test_resume_needs_the_stalk_held(self):
    self.truck.CS.resume_enabled = True
    self._drive_then_cancel()
    self._hold_down(frames=20)
    self.assertAlmostEqual(self._set_speed_mph(), 40, delta=0.5)

  def test_interrupted_hold_does_not_leave_resume_armed(self):
    self.truck.CS.resume_enabled = True
    self._drive_then_cancel()
    truck = self.truck
    # ACC comes on with the stalk fully down, and the stalk is let go before the hold completes
    self._hold_down(frames=20)
    self.assertAlmostEqual(self._set_speed_mph(), 40, delta=0.5)
    self.assertFalse(truck.CS._resume_eligible)
    # much later in the same ACC session a full press is a plain press, not the rest of that hold
    truck.run(300)
    truck.stalk = 4
    truck.run(80)
    truck.stalk = 0
    truck.run(2)
    self.assertAlmostEqual(self._set_speed_mph(), 40, delta=0.5)
    self.assertIsNotNone(truck.CS.last_active_set_speed)


class TestBlindSpot(unittest.TestCase):
  def test_nothing_without_the_longitudinal_upgrade(self):
    truck = Truck()
    truck.run(10)
    self.assertFalse(truck.car_state.leftBlindspot)
    self.assertFalse(truck.car_state.rightBlindspot)

  def test_forwarded_indicator(self):
    for alpha_long in (False, True):
      truck = Truck(long_kit=True, alpha_long=alpha_long)
      for left, right in ((0, 0), (1, 0), (0, 2), (2, 1), (0, 0)):
        truck.bsm_left, truck.bsm_right = left, right
        truck.run(3)
        self.assertEqual(truck.car_state.leftBlindspot, left != 0)
        self.assertEqual(truck.car_state.rightBlindspot, right != 0)
        self.assertTrue(truck.car_state.canValid)

  def test_never_seen_is_not_blocking(self):
    # an upgrade that does not forward the indicator must not block every lane change
    truck = Truck(long_kit=True)
    truck.send_bsm = False
    truck.run(200)
    self.assertFalse(truck.car_state.leftBlindspot)
    self.assertFalse(truck.car_state.rightBlindspot)
    self.assertTrue(truck.car_state.canValid)

  def test_a_forward_that_goes_quiet_blocks_both_sides(self):
    truck = Truck(long_kit=True)
    truck.run(20)
    truck.send_bsm = False
    quiet_frames = BSM_TIMEOUT_NS // DT_NS
    truck.run(quiet_frames)
    self.assertFalse(truck.car_state.leftBlindspot)
    truck.run(2)
    self.assertTrue(truck.car_state.leftBlindspot)
    self.assertTrue(truck.car_state.rightBlindspot)
    self.assertTrue(truck.car_state.canValid)
    truck.send_bsm = True
    truck.run(2)
    self.assertFalse(truck.car_state.leftBlindspot)
    self.assertFalse(truck.car_state.rightBlindspot)


class TestTorqueKit(TestSetSpeed):
  angle = False

  def test_stalk_press_raises_the_set_speed_to_the_current_speed(self):
    truck = self.truck
    truck.run(10)
    truck.engage_acc()
    truck.speed = 65 * CV.MPH_TO_MS
    truck.stalk = 3
    truck.run(49)
    self.assertAlmostEqual(self._set_speed_mph(), 60, delta=0.1)
    truck.step()
    self.assertAlmostEqual(self._set_speed_mph(), 65, delta=0.1)
