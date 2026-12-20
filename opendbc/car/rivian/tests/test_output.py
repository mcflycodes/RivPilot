"""RivPilot: the xnor angle harness and its longitudinal upgrade, on a simulated truck. See harness_sim.py."""
import json
import math
import unittest
from unittest import mock

from opendbc.car import structs
from opendbc.car.rivian import acc_fault_recorder
from opendbc.car.rivian.ext_controller import EAC_RECOVER_FRAMES, MIN_TORQUE_FRAMES, TOI_BLIP_FRAMES, TOI_MAX_ANGLE_FRAMES
from opendbc.car.rivian.harness import HarnessControllerParams, R1T_WHEELBASE
from opendbc.car.rivian.harness_carstate import TOI_FAULT_FRAMES
from opendbc.car.rivian.harness_controller import ACM_ENGAGE_TIMEOUT_FRAMES
from opendbc.car.rivian.tests.harness_sim import R1S_VIN, R1T_VIN, Truck
from opendbc.car.rivian.values import CAR, CarControllerParams
from opendbc.car.vehicle_model import VehicleModel

GearShifter = structs.CarState.GearShifter

PLATFORM_WHEELBASE = CAR.RIVIAN_R1.config.specs.wheelbase


class TestUpstreamPath(unittest.TestCase):
  def test_no_angle_frames_without_the_harness(self):
    # the stock ACM still sends 0x100 and 0x110 here: openpilot's copies would collide with them
    truck = Truck(angle=False)
    truck.engage_acc()
    for i in range(50):
      truck.step(lat_active=True, torque=0.3)
      expected = [(0x120, 0), (0x162, 2)] + ([(0x321, 2)] if i % 5 == 4 else [])
      self.assertEqual(truck.sent_addrs(), sorted(expected))
    self.assertGreater(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"], 0)


class TestAngleSteering(unittest.TestCase):
  def setUp(self):
    self.truck = Truck()

  def _steer(self):
    return self.truck.sent_values("ACM_SteeringControl")

  def _status(self):
    return self.truck.sent_values("ACM_Status", 0)["ACM_FeatureStatus"]

  def _torque(self):
    return self.truck.sent_values("ACM_lkaHbaCmd")

  def test_replacement_streams_never_stop(self):
    # the harness cuts the stock ACM's 0x100 and 0x110, so ours go out every frame whether engaged or not
    truck = self.truck
    for acc in (False, True):
      truck.acc = acc
      for _ in range(20):
        truck.step()
        self.assertTrue((0x100, 0) in truck.sent_addrs())
        self.assertTrue((0x110, 0) in truck.sent_addrs())
        self.assertTrue((0x120, 0) in truck.sent_addrs())
        self.assertEqual(self._steer()["ACM_EacEnabled"], 0)
        # not steering: 0x100 mirrors the stock cruise state
        self.assertEqual(self._status(), int(acc))
        self.assertEqual(self._torque()["ACM_lkaStrToqReq"], 0)
        self.assertEqual(self._torque()["ACM_lkaActToi"], 0)

  def test_counters_are_continuous(self):
    truck = self.truck
    truck.engage_acc()
    last = None
    for i in range(60):
      truck.step(lat_active=i > 10, curvature=0.001)
      counter = self._steer()["ACM_SteeringControl_Counter"]
      self.assertEqual(counter, truck.sent_values("ACM_Status", 0)["ACM_Status_Counter"])
      if last is not None:
        self.assertEqual(counter, (last + 1) % 15)
      last = counter

  def test_first_engaged_cycle(self):
    truck = self.truck
    truck.run(10)
    self.assertTrue(truck.car_state.canValid)
    self.assertEqual(truck.car_state.gearShifter, GearShifter.drive)
    truck.engage_acc()
    self.assertTrue(truck.car_state.cruiseState.enabled)
    truck.step(lat_active=True)
    self.assertEqual(self._steer()["ACM_EacEnabled"], 1)
    self.assertEqual(self._status(), 2)  # HWP unlocks the angle request
    self.assertEqual(self._torque()["ACM_lkaActToi"], 0)
    self.assertFalse(truck.refused)

  def test_follows_curvature_inside_the_panda_limits(self):
    # every frame goes through the panda safety mode: Truck.step raises if one would be refused
    for speed in (0.0, 3.0, 8.0, 15.0, 25.0, 35.0):
      for curvature in (0.0005, -0.004, 0.05):
        truck = Truck(vin=R1S_VIN)
        truck.speed = speed
        truck.run(5)
        truck.engage_acc()
        truck.run(500, lat_active=True, curvature=curvature)
        self.assertEqual(truck.eac_status, 2, (speed, curvature))
        if speed > 1:
          VM = VehicleModel(truck.CP)
          wanted = math.degrees(VM.get_steer_from_curvature(-curvature, speed, 0.))
          self.assertEqual(math.copysign(1, truck.angle), math.copysign(1, wanted))
          self.assertLessEqual(abs(truck.angle), abs(wanted) + 0.1)
          if abs(curvature * speed ** 2) < 1.0:
            self.assertAlmostEqual(truck.angle, wanted, delta=0.11)

  def test_angle_step_never_exceeds_the_fixed_ceiling(self):
    # The panda refuses a step of more than MAX_ANGLE_RATE per frame at any speed. Truck.step raises on a refused
    # frame, so this also proves the panda takes every frame of a hard reversal across the speed range.
    max_rate = HarnessControllerParams.ANGLE_LIMITS.MAX_ANGLE_RATE
    reached = 0
    for speed in (0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 9.0, 12.0, 20.0, 30.0, 40.0):
      truck = Truck(vin=R1S_VIN)
      truck.speed = speed
      truck.run(5)
      truck.engage_acc()
      last = None
      largest = 0.0
      for i in range(600):
        truck.step(lat_active=True, curvature=0.2 if (i // 150) % 2 == 0 else -0.2)
        cmd = truck.sent_values("ACM_SteeringControl")
        if cmd["ACM_EacEnabled"] and last is not None:
          largest = max(largest, abs(cmd["ACM_SteeringAngleRequest"] - last))
        last = cmd["ACM_SteeringAngleRequest"] if cmd["ACM_EacEnabled"] else None
      self.assertLessEqual(largest, max_rate + 1e-6, speed)
      reached += largest > max_rate - 0.11
    # at low speed the ceiling is what binds
    self.assertGreaterEqual(reached, 3)

  def test_r1t_asks_for_its_longer_wheelbase(self):
    angles = {}
    for vin in (R1S_VIN, R1T_VIN):
      truck = Truck(vin=vin)
      truck.speed = 5.0
      truck.engage_acc()
      truck.run(300, lat_active=True, curvature=0.01)
      angles[vin] = truck.angle
    self.assertAlmostEqual(angles[R1T_VIN] / angles[R1S_VIN], R1T_WHEELBASE / PLATFORM_WHEELBASE, delta=0.01)

  def test_live_parameters_shift_the_request(self):
    truck = self.truck
    truck.engage_acc()
    truck.run(200, lat_active=True)
    self.assertAlmostEqual(truck.angle, 0.0, delta=0.05)
    truck.CC.update_live_params(0.0, 1.5)
    truck.run(200, lat_active=True)
    self.assertAlmostEqual(truck.angle, 1.5, delta=0.05)

  def test_brake_drops_the_angle_request_on_the_same_frame(self):
    # carControl lags the pedal by a frame or two. The panda does not: it would refuse a 0x110 still asking for angle
    truck = self.truck
    truck.engage_acc()
    truck.run(50, lat_active=True, curvature=0.002)
    truck.brake = True
    truck.step(lat_active=True, curvature=0.002)
    self.assertEqual(self._steer()["ACM_EacEnabled"], 0)
    self.assertEqual(self._status(), 1)
    self.assertFalse(truck.refused)

  def test_cruise_dropping_drops_the_angle_request_on_the_same_frame(self):
    truck = self.truck
    truck.engage_acc()
    truck.run(50, lat_active=True, curvature=0.002)
    truck.acc = False
    truck.step(lat_active=True, curvature=0.002)
    self.assertEqual(self._steer()["ACM_EacEnabled"], 0)
    self.assertEqual(self._status(), 0)

  def test_steers_only_in_drive(self):
    truck = self.truck
    truck.engage_acc()
    for gear in (1, 2, 3, 0):
      truck.gear = gear
      truck.run(5, lat_active=True, torque=0.5)
      self.assertEqual(self._steer()["ACM_EacEnabled"], 0)
      self.assertEqual(self._torque()["ACM_lkaStrToqReq"], 0)

  def test_reported_torque_is_what_was_applied(self):
    # on angle the torque channel is idle: reporting the request would wind up the lateral controller
    truck = self.truck
    truck.engage_acc()
    actuators = truck.step(lat_active=True, torque=0.8)
    for _ in range(20):
      actuators = truck.step(lat_active=True, torque=0.8, curvature=0.001)
    self.assertEqual(actuators.torque, 0)
    self.assertEqual(actuators.torqueOutputCan, 0)
    self.assertAlmostEqual(actuators.steeringAngleDeg, truck.angle, delta=0.11)

  def test_wheel_touch(self):
    truck = self.truck
    truck.engage_acc()
    touches = []
    for i in range(10):
      truck.step(lat_active=i >= 5)
      touch = truck.sent_values("SCCM_WheelTouch")
      if touch is not None:
        touches.append(touch["SCCM_WheelTouch_HandsOn"])
    self.assertEqual(touches, [0, 1])

  def _override(self, frames=30):
    truck = self.truck
    truck.epas_follows = False
    truck.eac_status = 1
    truck.driver_torque = 6.0
    truck.hands_on_level = 2
    truck.run(frames, lat_active=True, torque=0.5)

  def test_driver_override_hands_over_to_torque(self):
    truck = self.truck
    truck.engage_acc()
    truck.run(50, lat_active=True)
    self._override()
    self.assertTrue(truck.CC.erc.torque_active)
    self.assertEqual(self._steer()["ACM_EacEnabled"], 0)
    self.assertEqual(self._status(), 1)
    self.assertEqual(self._torque()["ACM_lkaActToi"], 1)
    self.assertGreater(self._torque()["ACM_lkaStrToqReq"], 0)
    self.assertTrue(truck.car_state.steeringPressed)

  def test_hands_back_to_angle_once_the_wheel_is_released(self):
    truck = self.truck
    truck.engage_acc()
    truck.run(50, lat_active=True)
    self._override(frames=MIN_TORQUE_FRAMES + 10)
    truck.driver_torque = 0.0
    truck.hands_on_level = 1
    truck.epas_follows = True
    truck.run(100, lat_active=True, torque=0.1)
    self.assertFalse(truck.CC.erc.torque_active)
    self.assertEqual(self._steer()["ACM_EacEnabled"], 1)
    self.assertEqual(self._torque()["ACM_lkaStrToqReq"], 0)
    self.assertEqual(self._torque()["ACM_lkaActToi"], 0)

  def test_engage_on_torque_while_the_epas_is_not_ready(self):
    truck = self.truck
    truck.epas_follows = False
    truck.eac_status = 0
    truck.engage_acc()
    truck.run(5, lat_active=True, torque=0.3)
    self.assertTrue(truck.CC.erc.torque_active)
    self.assertEqual(self._steer()["ACM_EacEnabled"], 0)

  def test_falls_back_to_torque_when_the_epas_never_takes_the_angle(self):
    truck = self.truck
    truck.epas_follows = False
    truck.engage_acc()
    truck.run(EAC_RECOVER_FRAMES, lat_active=True)
    self.assertFalse(truck.CC.erc.torque_active)
    truck.run(2, lat_active=True, torque=0.3)
    self.assertTrue(truck.CC.erc.torque_active)

  def test_high_angle_release_pattern_passes_the_panda(self):
    # held at a high angle on torque, the request is released for two frames about every second so the EPAS does
    # not latch a fault, and the torque resumes where it was. The panda has to let every one of those frames out.
    truck = self.truck
    truck.speed = 3.0
    truck.angle = 200.0
    truck.engage_acc()
    self._override(frames=20)
    self.assertTrue(truck.CC.erc.torque_active)
    pattern = ""
    held = []
    for _ in range(5 * (TOI_MAX_ANGLE_FRAMES + TOI_BLIP_FRAMES)):
      truck.step(lat_active=True, torque=1.0)
      cmd = self._torque()
      pattern += str(int(cmd["ACM_lkaActToi"]))
      if cmd["ACM_lkaActToi"] == 0:
        self.assertEqual(cmd["ACM_lkaStrToqReq"], 0)
      else:
        held.append(cmd["ACM_lkaStrToqReq"])
    runs = [len(run) for run in pattern.strip("1").split("1") if run]
    self.assertGreaterEqual(len(runs), 4)
    self.assertEqual(set(runs), {TOI_BLIP_FRAMES})
    # the torque does not restart from zero after a release
    self.assertGreater(min(held[-2 * TOI_MAX_ANGLE_FRAMES:]), 50)

  def test_latched_torque_fault_is_released_and_reported_only_if_it_stays(self):
    truck = self.truck
    truck.engage_acc()
    self._override()
    truck.toi_fault = True
    released = False
    for i in range(TOI_FAULT_FRAMES + 2):
      truck.step(lat_active=True, torque=0.5)
      released |= self._torque()["ACM_lkaActToi"] == 0
      self.assertEqual(truck.car_state.steerFaultTemporary, i >= TOI_FAULT_FRAMES)
    self.assertTrue(released)
    truck.toi_fault = False
    truck.step(lat_active=True, torque=0.5)
    self.assertFalse(truck.car_state.steerFaultTemporary)

  def test_torque_fault_is_ignored_while_the_angle_channel_steers(self):
    truck = self.truck
    truck.engage_acc()
    truck.run(20, lat_active=True)
    truck.toi_fault = True
    truck.run(TOI_FAULT_FRAMES + 20, lat_active=True)
    self.assertFalse(truck.car_state.steerFaultTemporary)

  def test_epas_faults(self):
    truck = self.truck
    truck.engage_acc()
    truck.run(20, lat_active=True)
    # the EAC shows error codes while it is idle on this harness: only a fault while it is steering
    truck.epas_follows = False
    truck.eac_status, truck.eac_error_code = 1, 5
    truck.step()
    self.assertFalse(truck.car_state.steerFaultTemporary)
    truck.eac_status = 2
    truck.step()
    self.assertTrue(truck.car_state.steerFaultTemporary)
    self.assertFalse(truck.car_state.steeringDisengage)
    truck.eac_error_code = 12  # the driver overrode the angle request
    truck.step()
    self.assertTrue(truck.car_state.steeringDisengage)
    truck.eac_status, truck.eac_error_code = 4, 0
    truck.step()
    self.assertTrue(truck.car_state.steerFaultPermanent)

  def test_refused_torque_frame_restarts_the_ramp(self):
    truck = self.truck
    truck.engage_acc()
    self._override(frames=60)
    before = self._torque()["ACM_lkaStrToqReq"]
    self.assertGreater(before, 2 * CarControllerParams.STEER_DELTA_UP)
    # the panda echoes a frame it refused on bus 192
    refused = truck.packers["pt"].make_can_msg("ACM_lkaHbaCmd", 192, {"ACM_lkaStrToqReq": before, "ACM_lkaActToi": 1})
    truck.safety.set_desired_torque_last(0)
    truck.safety.set_rt_torque_last(0)
    truck.step(lat_active=True, torque=0.5, extra_rx=[refused])
    self.assertTrue(truck.CS.torque_tx_refused)
    self.assertLessEqual(self._torque()["ACM_lkaStrToqReq"], CarControllerParams.STEER_DELTA_UP)
    self.assertTrue(truck.car_state.canValid)
    truck.run(30, lat_active=True, torque=0.5)
    self.assertFalse(truck.CS.torque_tx_refused)


class TestLongitudinal(unittest.TestCase):
  def setUp(self):
    self.truck = Truck(long_kit=True, alpha_long=True)

  def _accel(self):
    return self.truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"]

  def test_standstill_release_requires_consecutive_requests(self):
    truck = self.truck
    truck.speed = 0
    truck.engage_acc()
    truck.step(long_active=True, long_state="stopping", accel=-0.2)
    for request in (0.1, 0.6, 0.24, 0.25):
      truck.run(19, long_active=True, long_state="pid", accel=request)
      self.assertAlmostEqual(self._accel(), -0.2, places=2)
    truck.step(long_active=True, long_state="pid", accel=0.25)
    self.assertAlmostEqual(self._accel(), 0.25, places=2)
    truck.step(long_active=True, long_state="pid", accel=-1.)
    self.assertAlmostEqual(self._accel(), -1., places=2)

  def test_release_latched_until_next_stop_request(self):
    truck = self.truck
    truck.speed = 0
    truck.engage_acc()
    truck.step(long_active=True, long_state="stopping", accel=-0.2)
    truck.run(20, long_active=True, long_state="pid", accel=0.5)
    self.assertAlmostEqual(self._accel(), 0.5, places=2)
    truck.step(long_active=True, long_state="pid", accel=0.1)
    self.assertAlmostEqual(self._accel(), 0.1, places=2)
    truck.step(long_active=True, long_state="stopping", accel=0.)
    self.assertAlmostEqual(self._accel(), -0.2, places=2)
    truck.step(long_active=True, long_state="pid", accel=0.1)
    self.assertAlmostEqual(self._accel(), -0.2, places=2)

  def test_zero_speed_crawl_does_not_arm_hold(self):
    truck = self.truck
    truck.speed = 0
    truck.engage_acc()
    truck.step(long_active=True, long_state="pid", accel=0.1)
    self.assertAlmostEqual(self._accel(), 0.1, places=2)

  def test_standstill_handback_resets_release(self):
    for override in (dict(long_active=False), dict(long_active=True, cancel=True)):
      truck = self.truck
      truck.speed = 0
      truck.engage_acc()
      truck.step(long_active=True, long_state="stopping", accel=-0.2)
      truck.run(19, long_active=True, long_state="pid", accel=0.5)
      truck.step(accel=0.5, **override)
      self.assertEqual(self._accel(), 0.)
      truck.step(long_active=True, long_state="pid", accel=0.1)
      self.assertAlmostEqual(self._accel(), 0.1, places=2)

  def test_stale_radar_cannot_qualify_release(self):
    truck = self.truck
    truck.speed = 0
    truck.engage_acc()
    truck.step(long_active=True, long_state="stopping", accel=-0.2)
    truck.send_tracks = False
    truck.run(55, long_active=True, long_state="pid", accel=-1.)
    self.assertAlmostEqual(self._accel(), -1., places=2)
    truck.run(25, long_active=True, long_state="pid", accel=0.5)
    self.assertAlmostEqual(self._accel(), -0.2, places=2)
    while truck.frame % 5:
      truck.step(long_active=True, long_state="pid", accel=0.5)
    truck.send_tracks = True
    truck.run(19, long_active=True, long_state="pid", accel=0.5)
    self.assertAlmostEqual(self._accel(), -0.2, places=2)

    truck.step(long_active=True, long_state="pid", accel=0.5)
    self.assertAlmostEqual(self._accel(), 0.1, places=2)  # radar recovery limits output to 20%

  def test_moving_bypasses_hold(self):
    truck = self.truck
    truck.speed = 0
    truck.engage_acc()
    truck.step(long_active=True, long_state="stopping", accel=-0.2)
    truck.step(long_active=True, long_state="pid", accel=0.1)
    truck.speed = 0.01 / 3.6  # first nonzero ESP speed (0.01 km/h)
    for request in (0.1, -1.):
      truck.step(long_active=True, long_state="pid", accel=request)
      self.assertAlmostEqual(self._accel(), request, places=2)

  def test_no_longitudinal_request_without_the_upgrade(self):
    for kwargs in (dict(alpha_long=True), dict(long_kit=True, alpha_long=False)):
      truck = Truck(**kwargs)
      truck.engage_acc()
      truck.run(20, lat_active=True, long_active=True, accel=1.0)
      self.assertNotIn((0x160, 0), truck.sent_addrs())

  def test_drag_feedforward(self):
    truck = self.truck
    truck.engage_acc()
    for speed, feedforward in ((0.0, 0.0), (0.8, 0.0), (5.0, 0.17), (13.0, 0.12), (35.0, 0.08)):
      truck.speed = speed
      truck.run(200, lat_active=True, long_active=True, accel=0.5)
      self.assertAlmostEqual(self._accel(), 0.5 + feedforward, delta=0.011, msg=speed)

  def test_request_stays_inside_the_panda_limits(self):
    truck = self.truck
    truck.engage_acc()
    for accel, expected in ((5.0, HarnessControllerParams.ACCEL_MAX), (-9.0, HarnessControllerParams.ACCEL_MIN)):
      truck.run(5, lat_active=True, long_active=True, accel=accel)
      self.assertAlmostEqual(self._accel(), expected, delta=0.011)

  def test_request_is_zero_whenever_the_panda_would_refuse_it(self):
    # the panda drops longitudinal on the pedal or the cruise state a frame or two before carControl catches up
    for change in (dict(brake=True), dict(gas=10.0), dict(acc=False)):
      truck = Truck(long_kit=True, alpha_long=True)
      truck.engage_acc()
      truck.run(20, lat_active=True, long_active=True, accel=1.0)
      self.assertGreater(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.9)
      for name, value in change.items():
        setattr(truck, name, value)
      truck.step(lat_active=True, long_active=True, accel=1.0)
      self.assertEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0, change)
      self.assertFalse(truck.refused)

  def test_request_is_zero_while_inactive(self):
    truck = self.truck
    truck.run(5, accel=1.0)
    self.assertEqual(self._accel(), 0)
    truck.engage_acc()
    truck.run(5, accel=1.0)
    self.assertEqual(self._accel(), 0)

  def _cancel_sequence(self, truck):
    seen = []
    for i in range(8):
      truck.step(cancel=i < 6)
      status = truck.sent_values("VDM_AdasSts", 2)
      seen.append((status["VDM_UserAdasRequest"], status["VDM_AdasInterfaceStatus"]))
    return seen

  def test_cancel_sequence(self):
    # the ACM is told the driver canceled: "available" for 5 frames, then "unavailable"
    for kwargs in (dict(), dict(long_kit=True, alpha_long=True)):
      truck = Truck(**kwargs)
      truck.engage_acc()
      self.assertEqual(self._cancel_sequence(truck), [(1, 1)] * 5 + [(0, 0)] * 3)
      # and it starts over for the next cancel
      self.assertEqual(self._cancel_sequence(truck)[:5], [(1, 1)] * 5)

  def test_engage_request_is_withheld_while_openpilot_would_refuse(self):
    truck = self.truck
    truck.run(5)
    truck.CC.openpilot_engageable = False
    truck.stalk = 3
    truck.step()
    self.assertEqual(truck.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 0)
    self.assertTrue(truck.CC.engage_request_blocked)
    # reported once per press
    truck.CC.engage_request_blocked = False
    truck.run(10)
    self.assertFalse(truck.CC.engage_request_blocked)
    # a cancel always passes
    truck.stalk = 1
    truck.step()
    self.assertEqual(truck.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 1)
    # and so does the request once openpilot would engage
    truck.CC.openpilot_engageable = True
    truck.stalk = 0
    truck.step()
    truck.stalk = 3
    truck.step()
    self.assertEqual(truck.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 3)
    self.assertFalse(truck.CC.engage_request_blocked)

  def test_engage_request_is_not_withheld_once_in_acc(self):
    truck = self.truck
    truck.engage_acc()
    truck.CC.openpilot_engageable = False
    truck.stalk = 4
    truck.step()
    self.assertEqual(truck.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 4)

  def _press(self, truck, frames=ACM_ENGAGE_TIMEOUT_FRAMES + 2):
    truck.run(5)
    truck.stalk = 3
    truck.run(3)
    truck.stalk = 0
    truck.run(frames)
    return truck.CC.engage_request_refused

  def test_declined_press_below_the_minimum_speed(self):
    truck = self.truck
    truck.speed = 6.0
    self.assertEqual(self._press(truck), 'lowSpeed')

  def test_declined_press_while_the_acm_is_not_ready(self):
    truck = self.truck
    truck.speed = 6.0
    truck.acm_supervisor = 3
    self.assertEqual(self._press(truck), 'notReady')

  def test_declined_press_for_another_reason_stays_quiet(self):
    self.assertIsNone(self._press(self.truck))

  def test_accepted_press(self):
    truck = self.truck
    truck.speed = 6.0
    truck.run(5)
    truck.stalk = 3
    truck.run(3)
    truck.acc = True
    truck.stalk = 0
    truck.run(ACM_ENGAGE_TIMEOUT_FRAMES + 2)
    self.assertIsNone(truck.CC.engage_request_refused)

  def test_gear_selection_is_not_a_declined_press(self):
    truck = self.truck
    truck.speed = 0.0
    self.assertIsNone(self._press(truck))
    self.assertFalse(truck.CC.engage_request_blocked)


class TestAccFaultRecorder(unittest.TestCase):
  def _events(self, log):
    return [json.loads(call.args[0]) for call in log.error.call_args_list]

  def test_healthy_drive_logs_nothing(self):
    with mock.patch.object(acc_fault_recorder, "carlog") as log:
      truck = Truck(long_kit=True, alpha_long=True)
      truck.engage_acc()
      truck.run(300, lat_active=True, long_active=True, accel=0.3)
      self.assertEqual(self._events(log), [])

  def test_fault_dumps_the_command_and_response(self):
    with mock.patch.object(acc_fault_recorder, "carlog") as log:
      truck = Truck(long_kit=True, alpha_long=True)
      truck.engage_acc()
      truck.run(100, lat_active=True, long_active=True, accel=0.3)
      truck.vdm_fault = 3  # VDM_AdasFaultStatus_Imps_Cmd
      truck.run(acc_fault_recorder.POST_FRAMES + 5, lat_active=True, long_active=True, accel=0.3)
      self.assertTrue(truck.car_state.accFaulted)
      events = self._events(log)
    self.assertEqual(len(events), 1)
    event = events[0]
    self.assertEqual(event["event"], "rivian_acc_fault_snapshot")
    self.assertEqual(event["reason"], "acc_faulted")
    self.assertEqual(event["frames"], len(event["accel"]))
    self.assertEqual(event["vdm_fault"][-1], 3)
    self.assertEqual(event["vdm_fault"][0], 0)
    self.assertAlmostEqual(event["accel"][0], 0.4, delta=0.011)
    self.assertEqual(event["allowed"][0], 1)

  def test_latched_acm_is_reported_once(self):
    with mock.patch.object(acc_fault_recorder, "carlog") as log:
      truck = Truck()
      truck.acm_supervisor = 3
      truck.run(acc_fault_recorder.LATCH_FRAMES + acc_fault_recorder.POST_FRAMES + 50)
      events = self._events(log)
      self.assertEqual([e["reason"] for e in events], ["acc_latched"])
      truck.acm_supervisor = 1
      truck.run(2)
      self.assertEqual(self._events(log)[-1]["event"], "rivian_acc_latch_cleared")

  def test_normal_in_park(self):
    with mock.patch.object(acc_fault_recorder, "carlog") as log:
      truck = Truck()
      truck.gear = truck.gear_request = 1
      truck.speed = 0.0
      truck.acm_supervisor = 3
      truck.run(acc_fault_recorder.LATCH_FRAMES + acc_fault_recorder.POST_FRAMES + 50)
      self.assertEqual(self._events(log), [])


if __name__ == "__main__":
  unittest.main()
