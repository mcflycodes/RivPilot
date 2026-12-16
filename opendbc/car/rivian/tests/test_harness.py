"""RivPilot: the xnor angle harness and its longitudinal upgrade, on a simulated truck. See harness_sim.py."""
import json
import math
import unittest
from unittest import mock

from opendbc.car import Bus, structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.rivian import acc_fault_recorder
from opendbc.car.rivian.ext_controller import EAC_RECOVER_FRAMES, MIN_TORQUE_FRAMES, TOI_BLIP_FRAMES, TOI_MAX_ANGLE_FRAMES
from opendbc.car.rivian.torque_rt import TORQUE_PROBE
from opendbc.car.rivian.harness import MADS_DISENGAGE, MADS_PAUSE, MADS_REMAIN_ACTIVE, HarnessControllerParams, R1T_WHEELBASE, apply_mads
from opendbc.car.rivian.harness_carstate import BSM_TIMEOUT_NS, MAX_SET_SPEED, MIN_SET_SPEED, TOI_FAULT_FRAMES, WHEEL_BUTTONS_TIMEOUT_NS
from opendbc.car.rivian.harness_controller import ACM_ENGAGE_TIMEOUT_FRAMES
from opendbc.car.rivian.interface import CarInterface
from opendbc.car.rivian.radar_interface import RadarInterface
from opendbc.car.rivian.tests.harness_sim import DT_NS, R1S_VIN, R1T_VIN, Truck, fingerprint, get_params
from opendbc.car.rivian.values import CAR, CarControllerParams, RivianFlags, RivianSafetyFlags
from opendbc.car.vehicle_model import VehicleModel

ButtonType = structs.CarState.ButtonEvent.Type
GearShifter = structs.CarState.GearShifter

ANGLE = RivianFlags.ANGLE_HARNESS
LONG = RivianFlags.LONG_HARNESS
PLATFORM_WHEELBASE = CAR.RIVIAN_R1.config.specs.wheelbase


class TestHarnessDetection(unittest.TestCase):
  def test_no_harness_is_the_upstream_port(self):
    for alpha_long in (False, True):
      CP = get_params(alpha_long=alpha_long, vin=R1T_VIN)
      CI = CarInterface(CP)
      self.assertEqual(CP.flags, 0)
      self.assertEqual(CP.safetyConfigs[0].safetyParam, RivianSafetyFlags.LONG_CONTROL if alpha_long else 0)
      self.assertEqual(CP.openpilotLongitudinalControl, alpha_long)
      self.assertTrue(CP.alphaLongitudinalAvailable)
      self.assertTrue(CP.radarUnavailable)
      self.assertFalse(CP.steerAtStandstill)
      self.assertAlmostEqual(CP.steerLimitTimer, 0.4)
      self.assertAlmostEqual(CP.longitudinalActuatorDelay, 0.35)
      self.assertEqual(CP.stopAccel, 0)
      self.assertAlmostEqual(CP.wheelbase, PLATFORM_WHEELBASE, places=5)
      self.assertIsNone(getattr(CI.CS, "harness", 0))
      self.assertIsNone(getattr(CI.CC, "harness", 0))
      self.assertEqual(set(CI.can_parsers), {Bus.pt, Bus.adas, Bus.cam})

  def test_longitudinal_upgrade_alone_changes_nothing(self):
    CP = get_params(long_kit=True, alpha_long=True)
    self.assertEqual(CP.flags, 0)
    self.assertEqual(CP.safetyConfigs[0].safetyParam, RivianSafetyFlags.LONG_CONTROL)
    self.assertTrue(CP.radarUnavailable)

  def test_markers_on_another_bus_are_ignored(self):
    for bus in (0, 2):
      fp = fingerprint()
      fp[bus].update({0x1310: 8, 0x131a: 8})
      CP = CarInterface.get_params(CAR.RIVIAN_R1, fp, [], False, False, False)
      self.assertEqual(CP.flags, 0)
      self.assertEqual(CP.safetyConfigs[0].safetyParam, 0)

  def test_angle_harness(self):
    for alpha_long in (False, True):
      CP = get_params(angle=True, alpha_long=alpha_long)
      CI = CarInterface(CP)
      self.assertEqual(CP.flags, ANGLE)
      # openpilot longitudinal needs the longitudinal upgrade on this harness
      self.assertEqual(CP.safetyConfigs[0].safetyParam, RivianSafetyFlags.ANGLE_CONTROL)
      self.assertFalse(CP.openpilotLongitudinalControl)
      self.assertFalse(CP.alphaLongitudinalAvailable)
      self.assertTrue(CP.radarUnavailable)
      self.assertTrue(CP.steerAtStandstill)
      self.assertEqual(CP.steerControlType, structs.CarParams.SteerControlType.torque)
      self.assertEqual(len(CP.safetyConfigs), 1)
      self.assertEqual(set(CI.can_parsers), {Bus.pt, Bus.adas, Bus.cam, Bus.main})

  def test_angle_harness_with_longitudinal_upgrade(self):
    for alpha_long in (False, True):
      CP = get_params(angle=True, long_kit=True, alpha_long=alpha_long)
      CI = CarInterface(CP)
      self.assertEqual(CP.flags, ANGLE | LONG)
      expected = RivianSafetyFlags.ANGLE_CONTROL | (RivianSafetyFlags.LONG_CONTROL if alpha_long else 0)
      self.assertEqual(CP.safetyConfigs[0].safetyParam, expected)
      self.assertEqual(CP.openpilotLongitudinalControl, alpha_long)
      self.assertTrue(CP.alphaLongitudinalAvailable)
      self.assertTrue(CP.radarUnavailable)  # no radar tracks seen: leads from the camera alone
      self.assertAlmostEqual(CP.longitudinalActuatorDelay, 0.3)
      self.assertAlmostEqual(CP.stopAccel, -0.2)
      self.assertEqual(set(CI.can_parsers), {Bus.pt, Bus.adas, Bus.cam, Bus.main, Bus.alt})

  def test_r1t_wheelbase_from_vin(self):
    r1t = CarInterface(get_params(angle=True, vin=R1T_VIN)).CP
    self.assertAlmostEqual(r1t.wheelbase, R1T_WHEELBASE, places=5)
    self.assertAlmostEqual(r1t.centerToFront, R1T_WHEELBASE * CAR.RIVIAN_R1.config.specs.centerToFrontRatio, places=5)
    reference = get_params(angle=True)
    self.assertAlmostEqual(r1t.rotationalInertiaPerMass / reference.rotationalInertiaPerMass, (R1T_WHEELBASE / PLATFORM_WHEELBASE) ** 2, places=5)

  def test_everything_else_keeps_the_platform_wheelbase(self):
    for vin in (R1S_VIN, "", "0" * 17, "7FCTG", "7PDTGAAA0PN000000", "7FCSGAAA0PN000000"):
      self.assertAlmostEqual(CarInterface(get_params(angle=True, vin=vin)).CP.wheelbase, PLATFORM_WHEELBASE, places=5, msg=vin)
    # and an R1T without the harness is the upstream port
    self.assertAlmostEqual(CarInterface(get_params(vin=R1T_VIN)).CP.wheelbase, PLATFORM_WHEELBASE, places=5)
    # the limits the panda mirrors never see a VIN
    self.assertAlmostEqual(CarInterface.get_non_essential_params(CAR.RIVIAN_R1).wheelbase, PLATFORM_WHEELBASE, places=5)

  def test_radar_only_when_its_tracks_are_seen(self):
    # the upgrade forwards the radar: use it when it is there at startup
    CP = get_params(angle=True, long_kit=True, alpha_long=True, radar=True)
    self.assertFalse(CP.radarUnavailable)
    RI = RadarInterface(CP)
    self.assertIsNotNone(RI.rcp)
    # radar tracks on bus 1 mean nothing without the upgrade, or without the angle harness: upstream
    for kwargs in ({"angle": True}, {}, {"long_kit": True}):
      CP = get_params(radar=True, **kwargs)
      self.assertTrue(CP.radarUnavailable, kwargs)
      self.assertIsNone(RadarInterface(CP).rcp)

  def test_read_only_car_params(self):
    """controlsd, plannerd and the rest build their own interface from the CarParams card published, which they
    cannot write to. It has to build and run from that copy, with the values card gave it."""
    for angle, long_kit, alpha_long, vin in ((False, False, False, R1T_VIN), (True, False, False, R1T_VIN), (True, True, True, R1T_VIN),
                                             (True, True, True, R1S_VIN)):
      published = CarInterface(get_params(angle, long_kit, alpha_long, vin=vin)).CP.as_reader()
      CI = CarInterface(published)
      self.assertAlmostEqual(CI.CP.wheelbase, 3.45 if (angle and vin == R1T_VIN) else 3.08, places=5)
      CC = structs.CarControl().as_reader()
      for frame in range(5):
        CI.update([])
        CI.apply(CC, frame * 10_000_000)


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


class TestStalk(unittest.TestCase):
  """The ACC stalk is also the gear selector: a gear selection must never reach the ACM as an ACC request."""

  def _relayed(self, truck):
    return truck.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"]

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


class TestMads(unittest.TestCase):
  """Steering that stays on without ACC. The simulated panda checks every frame sent, so each of these also
  shows the car port and the panda agreeing on when that is allowed."""

  MADS = RivianFlags.MADS
  PAUSE = RivianFlags.MADS_PAUSE_ON_BRAKE
  DISENGAGE = RivianFlags.MADS_DISENGAGE_ON_BRAKE

  def _steering(self, truck):
    return (truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"], truck.sent_values("ACM_Status", 0)["ACM_FeatureStatus"])

  def _toggles(self, truck):
    return [be for be in truck.car_state.buttonEvents if be.type == ButtonType.lkas and be.pressed]

  def _lost(self, truck):
    return [be for be in truck.car_state.buttonEvents if be.type == ButtonType.lkas and not be.pressed]

  def _panda_allows(self, truck):
    return bool(truck.safety.get_controls_allowed_lateral())

  def _stalk_up(self, truck):
    """One push up and back. Returns how many toggle requests it made."""
    truck.stalk = 1
    truck.step()
    toggles = len(self._toggles(truck))
    truck.run(3)
    toggles += len(self._toggles(truck))
    truck.stalk = 0
    truck.step()
    return toggles + len(self._toggles(truck))

  def _lat_only(self, truck, frames=1):
    # what controlsd asks for while steering without ACC: lateral active, openpilot not enabled
    truck.run(frames, lat_active=True, enabled=False, curvature=0.001)

  def test_set_by_the_host_only(self):
    for kwargs in (dict(angle=True), dict(angle=True, long_kit=True, alpha_long=True)):
      CP = get_params(**kwargs)
      self.assertFalse(CP.flags & (self.MADS | self.PAUSE | self.DISENGAGE))
      self.assertFalse(CP.safetyConfigs[0].safetyParam & (8 | 16 | 32))

    for mode, flags in ((MADS_REMAIN_ACTIVE, self.MADS), (MADS_PAUSE, self.MADS | self.PAUSE), (MADS_DISENGAGE, self.MADS | self.DISENGAGE),
                        (7, self.MADS | self.DISENGAGE)):
      CP = get_params(angle=True)
      before = (CP.flags, CP.safetyConfigs[0].safetyParam)
      apply_mads(CP, True, mode)
      self.assertEqual(CP.flags, before[0] | flags)
      # the panda's bits are the same bits
      self.assertEqual(CP.safetyConfigs[0].safetyParam, before[1] | flags)
      self.assertEqual(int(RivianSafetyFlags.MADS | RivianSafetyFlags.MADS_PAUSE_ON_BRAKE | RivianSafetyFlags.MADS_DISENGAGE_ON_BRAKE),
                       int(self.MADS | self.PAUSE | self.DISENGAGE))

    # off, or no angle harness: nothing at all
    for kwargs, enabled in ((dict(angle=True), False), (dict(), True), (dict(long_kit=True), True)):
      CP = get_params(**kwargs)
      before = CP.to_dict()
      apply_mads(CP, enabled, MADS_PAUSE)
      self.assertEqual(CP.to_dict(), before)

  def test_off_is_the_baseline(self):
    truck = Truck()
    truck.run(5)
    self.assertEqual(self._stalk_up(truck), 0)
    self._lat_only(truck, 5)
    self.assertEqual(self._steering(truck), (0, 0))
    # and with ACC it steers and stops exactly as before
    truck.engage_acc()
    truck.run(5, lat_active=True, curvature=0.001)
    self.assertEqual(self._steering(truck), (1, 2))
    truck.acc = False
    truck.step(lat_active=True, curvature=0.001)
    self.assertEqual(self._steering(truck), (0, 0))

  def test_stalk_up_asks_once_and_steering_follows_the_host(self):
    for kwargs in (dict(), dict(long_kit=True, alpha_long=True)):
      truck = Truck(mads=MADS_REMAIN_ACTIVE, **kwargs)
      truck.run(5)
      # not before the driver asks
      self._lat_only(truck)
      self.assertEqual(self._steering(truck), (0, 0))
      self.assertEqual(self._stalk_up(truck), 1)
      # the host has not taken it up yet
      truck.step()
      self.assertEqual(self._steering(truck), (0, 0))
      self._lat_only(truck, 50)
      self.assertEqual(self._steering(truck), (1, 2))
      self.assertNotEqual(truck.sent_values("ACM_SteeringControl")["ACM_SteeringAngleRequest"], 0)
      # the lane symbol on the cluster shows
      self.assertEqual(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaSymbolState"], 3)
      # never any acceleration
      request = truck.sent_values("ACM_longitudinalRequest")
      if truck.CP.openpilotLongitudinalControl:
        self.assertEqual((request["ACM_AccelerationRequest"], request["ACM_longInterfaceEnable"]), (0, 0))
      else:
        self.assertIsNone(request)
      # the second push is the host's cue to turn it off: it stops asking, and the streams go quiet
      self.assertEqual(self._stalk_up(truck), 1)
      self.assertEqual(self._steering(truck), (0, 0))

  def test_gear_selection_is_not_a_request(self):
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.speed = 0.0
    truck.run(5)
    self.assertEqual(self._stalk_up(truck), 0)
    # held from a stop as the truck pulls away
    truck.stalk = 1
    truck.step()
    truck.speed = 10.0
    truck.run(20)
    self.assertFalse(self._toggles(truck))
    truck.stalk = 0
    truck.step()
    # not in Drive
    for gear, gear_request in ((2, 2), (3, 3), (1, 1), (4, 2)):
      truck.gear, truck.gear_request = gear, gear_request
      self.assertEqual(self._stalk_up(truck), 0, (gear, gear_request))
    truck.gear, truck.gear_request = 4, 4
    self.assertEqual(self._stalk_up(truck), 1)

  def test_gear_selection_gets_no_permission_from_the_panda_either(self):
    # (speed, gear, gear asked for): stationary, creeping, reversing, shifting
    for speed, gear, gear_request in ((0.0, 4, 4), (1.0, 4, 0), (0.0, 2, 2), (3.0, 2, 2), (10.0, 2, 2), (10.0, 4, 2), (0.0, 1, 4), (10.0, 3, 3)):
      truck = Truck(mads=MADS_REMAIN_ACTIVE)
      truck.speed, truck.gear, truck.gear_request = speed, gear, gear_request
      truck.run(5)
      self.assertEqual(self._stalk_up(truck), 0, (speed, gear, gear_request))
      self.assertFalse(truck.CS.lateral_grant.granted)
      self.assertFalse(self._panda_allows(truck), (speed, gear, gear_request))
      # and the car port asks for nothing, whatever the host wants
      self._lat_only(truck, 5)
      self.assertEqual(self._steering(truck), (0, 0))

  def test_held_stalk_gets_no_permission(self):
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.speed, truck.gear, truck.gear_request = 0.0, 2, 2
    truck.run(5)
    truck.stalk = 1
    truck.run(5)
    # into Drive and away with the stalk still up
    truck.gear, truck.gear_request = 4, 4
    for speed in (0.5, 2.0, 5.0, 12.0):
      truck.speed = speed
      truck.run(20)
      self.assertFalse(self._toggles(truck))
      self.assertFalse(truck.CS.lateral_grant.granted)
      self.assertFalse(self._panda_allows(truck))
    truck.stalk = 0
    truck.run(2)
    self.assertEqual(self._stalk_up(truck), 1)
    self.assertTrue(self._panda_allows(truck))

  def test_car_port_and_panda_agree_across_the_speed_floor(self):
    # the car port asks at 5 mph and above, the panda grants from a little below: the car port never counts on a
    # permission the panda did not give
    for speed in (1.5, 1.9, 2.0, 2.1, 2.2, 2.3, 2.5, 5.0):
      truck = Truck(mads=MADS_REMAIN_ACTIVE)
      truck.speed = speed
      truck.run(10)
      asked = self._stalk_up(truck) == 1
      self.assertEqual(asked, speed >= 5 * CV.MPH_TO_MS, speed)
      self.assertEqual(asked, truck.CS.lateral_grant.granted)
      if asked:
        self.assertTrue(self._panda_allows(truck), speed)
      self.assertEqual(self._panda_allows(truck), speed >= 2.0, speed)

  def _steering_only(self, **kwargs):
    truck = Truck(mads=MADS_REMAIN_ACTIVE, **kwargs)
    truck.run(5)
    self.assertEqual(self._stalk_up(truck), 1)
    self._lat_only(truck, 30)
    self.assertEqual(self._steering(truck), (1, 2))
    return truck

  def _assert_lost_and_quiet(self, truck):
    """Reported once, nothing asked for from then on, and only a new push of the stalk brings it back."""
    self.assertEqual(len(self._lost(truck)), 1)
    self.assertFalse(truck.CS.lateral_grant.granted)
    self.assertEqual(self._steering(truck), (0, 0))
    for _ in range(50):
      self._lat_only(truck)  # raises if the panda refuses anything
      self.assertFalse(self._lost(truck))
      self.assertEqual(self._steering(truck), (0, 0))
    self.assertEqual(self._stalk_up(truck), 1)
    self._lat_only(truck, 10)
    self.assertEqual(self._steering(truck), (1, 2))

  def test_permission_lost_in_the_panda(self):
    # the panda restarts, or its watchdog fires: nothing on the bus says so. Its first refusal does.
    truck = self._steering_only()
    truck.safety.set_controls_allowed_lateral(False)
    truck.step(lat_active=True, enabled=False, curvature=0.001, allow_refused=True)
    self.assertTrue((0x110, 0) in truck.refused)
    self.assertTrue((0x100, 0) in truck.refused)
    self._lat_only(truck)
    self._assert_lost_and_quiet(truck)

  def test_permission_lost_on_a_corrupted_frame(self):
    # one frame of a checked message with a bad checksum: the panda ends steering, the car port's parser just
    # drops the frame
    truck = self._steering_only()
    addr, dat, bus = truck._msg("pt", "ESP_Status", 0, {"ESP_Vehicle_Speed": truck.speed * CV.MS_TO_KPH, "ESP_Vehicle_Speed_Q": 1})
    corrupted = (addr, bytes([dat[0] ^ 0xFF]) + bytes(dat[1:]), bus)
    truck.step(lat_active=True, enabled=False, curvature=0.001, extra_rx=[corrupted], allow_refused=True)
    self.assertFalse(self._panda_allows(truck))
    self.assertTrue(truck.refused)
    self._lat_only(truck)
    self._assert_lost_and_quiet(truck)

  def test_permission_lost_on_refused_torque(self):
    # steering on torque (driver override) when the permission goes: the refused torque frame says so
    truck = self._steering_only()
    refused = truck.packers["pt"].make_can_msg("ACM_lkaHbaCmd", 192, {"ACM_lkaStrToqReq": 10, "ACM_lkaActToi": 1})
    truck.step(lat_active=True, enabled=False, curvature=0.001, extra_rx=[refused])
    self.assertEqual(len(self._lost(truck)), 1)
    self.assertEqual(self._steering(truck), (0, 0))
    # with ACC on one refused torque frame is the torque limiter's business first, as in the baseline
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.engage_acc()
    truck.run(20, lat_active=True, curvature=0.001)
    truck.step(lat_active=True, curvature=0.001, extra_rx=[refused])
    self.assertFalse(self._lost(truck))
    self.assertTrue(truck.CS.lateral_grant.granted)

  def _torque_fallback_with_acc(self, **kwargs):
    """ACC on, the EPAS never takes the angle: steering on the torque channel, with a torque well off zero."""
    truck = Truck(mads=MADS_REMAIN_ACTIVE, **kwargs)
    truck.epas_follows = False
    truck.eac_status = 0
    truck.engage_acc()
    truck.run(150, lat_active=True, long_active=True, torque=0.5, accel=0.3)
    self.assertTrue(truck.CC.erc.torque_active)
    # neither of the frames whose refusal shows a loss on the angle channel asks for anything
    self.assertEqual(self._steering(truck), (0, 1))
    torque = truck.sent_values("ACM_lkaHbaCmd")
    self.assertGreater(torque["ACM_lkaStrToqReq"], 50)
    self.assertEqual(torque["ACM_lkaActToi"], 1)
    return truck

  def test_permissions_lost_on_torque_with_acc_on(self):
    # Both permissions go inside the panda and nothing on the bus says so. The first refused torque frame could be
    # the torque limiter's; the probe that follows it is refused too, and that could not. Bound: the panda
    # refuses in 2 control cycles, then nothing more is asked of it while the ACM stays in ACC for 6 s.
    for kwargs in (dict(), dict(long_kit=True, alpha_long=True)):
      truck = self._torque_fallback_with_acc(**kwargs)
      truck.safety.set_controls_allowed(False)
      truck.safety.set_controls_allowed_lateral(False)
      refused_cycles = 0
      lost = 0
      for _ in range(10):
        truck.step(lat_active=True, long_active=True, torque=0.5, accel=0.3, allow_refused=True)
        refused_cycles += bool(truck.refused)
        lost += len(self._lost(truck))
        if truck.CS.lateral_grant.blocked:
          break
      self.assertEqual(lost, 1)
      self.assertTrue(truck.CS.lateral_grant.blocked)
      self.assertFalse(truck.refused)
      self.assertEqual(refused_cycles, 2)
      for _ in range(600):
        # Truck.step raises on a refused frame
        truck.step(lat_active=True, long_active=True, torque=0.5, accel=0.3)
        self.assertTrue(truck.acc)
        self.assertFalse(self._lost(truck))
        self.assertEqual(self._steering(truck), (0, 1))
        torque = truck.sent_values("ACM_lkaHbaCmd")
        self.assertEqual((torque["ACM_lkaStrToqReq"], torque["ACM_lkaActToi"]), (0, 0))
        request = truck.sent_values("ACM_longitudinalRequest")
        if request is not None:
          self.assertEqual(request["ACM_AccelerationRequest"], 0)

  def test_torque_limiter_recovery_with_acc_on_is_not_a_loss(self):
    # The panda refuses a torque frame for its own limits, with its permissions in place: its memory is zeroed
    # (here from outside, as after a real-time limit refusal). One refused cycle, the probe goes through, the
    # ramp starts again, and nothing is reported. Over and over, with the driver turning the wheel either way.
    for driver_torque, torque in ((0.0, 0.5), (0.0, -0.5), (6.0, 0.5), (-6.0, -0.5)):
      truck = self._torque_fallback_with_acc()
      truck.driver_torque = driver_torque
      controls = dict(lat_active=True, long_active=True, torque=torque, accel=0.3)
      truck.run(150, **controls)
      for _ in range(8):
        truck.safety.set_desired_torque_last(0)
        truck.safety.set_rt_torque_last(0)
        truck.step(allow_refused=True, **controls)
        self.assertEqual(truck.refused, [(0x120, 0)])
        truck.step(**controls)
        probe = truck.sent_values("ACM_lkaHbaCmd")
        self.assertEqual((probe["ACM_lkaStrToqReq"], probe["ACM_lkaActToi"]), (-TORQUE_PROBE if driver_torque < 0 else TORQUE_PROBE, 1))
        for _ in range(80):
          truck.step(**controls)
          self.assertFalse(self._lost(truck))
        self.assertFalse(truck.CS.lateral_grant.blocked)
        self.assertTrue(truck.CS.lateral_grant.granted)
        self.assertTrue(truck.CC.erc.torque_active)
        self.assertGreater(abs(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"]), 50)

  def _zero_torque_with_long(self):
    """Torque fallback with openpilot longitudinal, ACC on, and the steering torque run down to exactly zero:
    no steering frame asks the panda for anything it could refuse."""
    truck = self._torque_fallback_with_acc(long_kit=True, alpha_long=True)
    truck.run(100, lat_active=True, long_active=True, torque=0.0, accel=0.3)
    self.assertTrue(truck.CC.erc.torque_active)
    self.assertEqual(self._steering(truck), (0, 1))
    self.assertEqual(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"], 0)
    self.assertNotEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
    return truck

  def test_permissions_lost_at_zero_torque_with_openpilot_longitudinal(self):
    # Both permissions go inside the panda. The only frame it refuses is the acceleration request. One refused
    # cycle could be timing (the driver's foot, a keepalive fill); a second in a row with the ACM in ACC and
    # no pedal down could not. Bound: 2 refused control cycles, then nothing more is asked of the panda while
    # the ACM stays in ACC for 6 s. Accelerating and, separately, braking.
    for accel in (0.5, -1.0):
      truck = self._zero_torque_with_long()
      controls = dict(lat_active=True, long_active=True, torque=0.0, accel=accel)
      truck.run(20, **controls)
      truck.safety.set_controls_allowed(False)
      truck.safety.set_controls_allowed_lateral(False)
      refused_cycles = 0
      lost = 0
      for _ in range(10):
        truck.step(allow_refused=True, **controls)
        if truck.refused:
          self.assertEqual(truck.refused, [(0x160, 0)])
        refused_cycles += bool(truck.refused)
        lost += len(self._lost(truck))
        if truck.CS.lateral_grant.blocked:
          break
      self.assertEqual(lost, 1, accel)
      self.assertTrue(truck.CS.lateral_grant.blocked)
      self.assertFalse(truck.refused)
      self.assertEqual(refused_cycles, 2)
      for _ in range(600):
        # Truck.step raises on a refused frame
        truck.step(**controls)
        self.assertTrue(truck.acc)
        self.assertFalse(self._lost(truck))
        self.assertEqual(self._steering(truck), (0, 1))
        torque = truck.sent_values("ACM_lkaHbaCmd")
        self.assertEqual((torque["ACM_lkaStrToqReq"], torque["ACM_lkaActToi"]), (0, 0))
        self.assertEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)

  def test_ordinary_longitudinal_operation_is_not_a_loss(self):
    # Accelerating, braking, the driver's foot on either pedal, the ACM leaving ACC by itself: nothing is
    # refused (Truck.step raises if anything is) and nothing is reported.
    truck = self._zero_torque_with_long()

    def run(frames, accel):
      for _ in range(frames):
        truck.step(lat_active=truck.acc, long_active=truck.acc, torque=0.0, accel=accel)
        self.assertFalse(self._lost(truck))

    for accel in (2.0, -3.5, 0.3, -0.3, 5.0, -9.0, 0.0, 1.0):
      run(30, accel)
      request = truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"]
      self.assertTrue(-3.5 <= request <= 2.0)
      if abs(accel) >= 1.0:
        self.assertNotEqual(request, 0)
    truck.gas = 20.0
    run(50, 1.0)
    self.assertEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
    truck.gas = 0.0
    run(50, 1.0)
    self.assertNotEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
    # the ACM leaves ACC while openpilot accelerates, and again while it brakes
    for accel in (1.0, -2.0):
      truck.acc = False
      run(30, accel)
      truck.engage_acc()
      run(50, accel)
      self.assertNotEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
    # the driver brakes, which ends ACC
    truck.brake = True
    truck.acc = False
    run(30, -1.0)
    truck.brake = False
    run(30, -1.0)
    truck.engage_acc()
    run(50, 0.5)
    self.assertFalse(truck.CS.lateral_grant.blocked)
    self.assertTrue(truck.CS.lateral_grant.granted)
    self.assertEqual(truck.CS.long_refused_cycles, 0)

  def test_an_acceleration_request_refused_for_timing_is_not_a_loss(self):
    # What the panda refuses without having taken its permission back: the pedal or the ACM changed between the
    # car port reading the bus and sending, or while pandad repeated the last frame for a stalled card. The
    # refused frames come back, here from outside. One cycle of them, however many frames, is not a loss.
    truck = self._zero_torque_with_long()
    controls = dict(lat_active=True, long_active=True, torque=0.0, accel=0.5)
    refused = truck.packers["pt"].make_can_msg("ACM_longitudinalRequest", 192, {"ACM_AccelerationRequest": 0.5, "ACM_longInterfaceEnable": 1})
    for frames in (1, 15):
      for _ in range(5):
        truck.step(extra_rx=[refused] * frames, **controls)
        self.assertEqual(truck.CS.long_refused_cycles, 1)
        self.assertFalse(self._lost(truck))
        truck.run(3, **controls)
        self.assertEqual(truck.CS.long_refused_cycles, 0)
    # a refused request of zero is none (the panda never refuses that one)
    zero = truck.packers["pt"].make_can_msg("ACM_longitudinalRequest", 192, {"ACM_AccelerationRequest": 0.0, "ACM_longInterfaceEnable": 1})
    truck.run(10, extra_rx=[zero], **controls)
    self.assertEqual(truck.CS.long_refused_cycles, 0)
    # Cycle after cycle of them while the driver's foot is on a pedal or the ACM is out of ACC: the car port
    # asks for nothing then, these are not its requests
    truck.gas = 20.0
    for _ in range(20):
      truck.step(extra_rx=[refused], **controls)
      self.assertFalse(self._lost(truck))
    truck.gas = 0.0
    truck.run(5, **controls)
    truck.acc = False
    truck.brake = True
    for _ in range(20):
      truck.step(extra_rx=[refused])
      self.assertFalse(self._lost(truck))
    truck.brake = False
    for _ in range(20):
      truck.step(extra_rx=[refused])
      self.assertFalse(self._lost(truck))
    self.assertFalse(truck.CS.lateral_grant.blocked)
    # two cycles in a row with the ACM in ACC and no pedal down: that is one
    truck.engage_acc()
    truck.run(20, **controls)
    truck.step(extra_rx=[refused], **controls)
    self.assertFalse(self._lost(truck))
    truck.step(extra_rx=[refused], **controls)
    self.assertEqual(len(self._lost(truck)), 1)
    self.assertTrue(truck.CS.lateral_grant.blocked)

  def test_without_mads_a_refused_torque_frame_restarts_as_in_the_baseline(self):
    # the probe is a question only MADS acts on the answer to
    restart = {}
    for mads in (None, MADS_REMAIN_ACTIVE):
      truck = Truck() if mads is None else Truck(mads=mads)
      truck.epas_follows = False
      truck.eac_status = 0
      truck.engage_acc()
      controls = dict(lat_active=True, torque=0.5)
      truck.run(150, **controls)
      self.assertGreater(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"], 50)
      truck.safety.set_desired_torque_last(0)
      truck.safety.set_rt_torque_last(0)
      truck.step(allow_refused=True, **controls)
      self.assertEqual(truck.refused, [(0x120, 0)])
      truck.step(**controls)
      restart[mads] = truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"]
      self.assertEqual(truck.CS.torque_probe_sent, mads is not None)
      # a refused frame the size of the probe means nothing without MADS
      echo = truck.packers["pt"].make_can_msg("ACM_lkaHbaCmd", 192, {"ACM_lkaStrToqReq": TORQUE_PROBE, "ACM_lkaActToi": 1})
      if mads is None:
        truck.step(extra_rx=[echo], **controls)
        self.assertFalse(self._lost(truck))
        self.assertFalse(truck.CS.lateral_grant.blocked)
        truck.run(60, **controls)
        self.assertGreater(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"], 50)
    self.assertEqual(restart, {None: CarControllerParams.STEER_DELTA_UP, MADS_REMAIN_ACTIVE: TORQUE_PROBE})

  def _high_angle_torque_with_acc(self):
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.speed = 3.0
    truck.angle = 200.0
    truck.epas_follows = False
    truck.eac_status = 0
    truck.engage_acc()
    return truck

  def test_permissions_lost_as_the_torque_request_is_released_at_a_high_angle(self):
    # Held at a high angle on torque, the request is released for two frames about every second (so the EPAS
    # does not latch a fault). A release that falls on the frame of the probe sends no probe; the ramp then
    # starts again, is refused, and the probe follows. For a loss at every point around a release, bound:
    # the panda refuses in at most 3 control cycles and the loss is seen within 6 cycles of the first of them.
    controls = dict(lat_active=True, torque=1.0)
    truck = self._high_angle_torque_with_acc()
    released = []
    for _ in range(3 * (TOI_MAX_ANGLE_FRAMES + TOI_BLIP_FRAMES)):
      truck.step(**controls)
      if not truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"]:
        released.append(truck.frame - 1)
    release = [f for f in released if f - 1 not in released][-1]
    self.assertEqual(released[-TOI_BLIP_FRAMES:], [release + i for i in range(TOI_BLIP_FRAMES)])

    collided = 0
    for offset in range(-6, 3):
      truck = self._high_angle_torque_with_acc()
      while truck.frame < release + offset:
        truck.step(**controls)
      truck.safety.set_controls_allowed(False)
      truck.safety.set_controls_allowed_lateral(False)
      first_refused = None
      refused_cycles = 0
      sent = []
      while not truck.CS.lateral_grant.blocked:
        truck.step(allow_refused=True, **controls)
        torque = truck.sent_values("ACM_lkaHbaCmd")
        sent.append((torque["ACM_lkaStrToqReq"], torque["ACM_lkaActToi"], bool(truck.refused)))
        refused_cycles += bool(truck.refused)
        if truck.refused and first_refused is None:
          first_refused = len(sent)
        self.assertLessEqual(refused_cycles, 3, (offset, sent))
        if first_refused is not None:
          self.assertLessEqual(len(sent) - first_refused, 6, (offset, sent))
      # the frame after the first refusal was a release, not the probe
      assert first_refused is not None
      collided += sent[first_refused][1] == 0
      self.assertEqual(len(self._lost(truck)), 1)
      for _ in range(100):
        truck.step(**controls)
        torque = truck.sent_values("ACM_lkaHbaCmd")
        self.assertEqual((torque["ACM_lkaStrToqReq"], torque["ACM_lkaActToi"]), (0, 0))
    self.assertGreater(collided, 0)

  def test_a_refused_frame_the_size_of_the_probe_long_after_it_is_not_a_loss(self):
    truck = self._torque_fallback_with_acc()
    refused = truck.packers["pt"].make_can_msg("ACM_lkaHbaCmd", 192, {"ACM_lkaStrToqReq": TORQUE_PROBE, "ACM_lkaActToi": 1})
    truck.step(lat_active=True, long_active=True, torque=0.5, accel=0.3, extra_rx=[refused])
    self.assertFalse(self._lost(truck))
    # that refusal sends a probe; the same echo while it is recent is a loss
    truck.step(lat_active=True, long_active=True, torque=0.5, accel=0.3, extra_rx=[refused])
    self.assertEqual(len(self._lost(truck)), 1)

  def test_speed_sources_disagree(self):
    # the car port sees this itself and has stopped asking by the time the panda ends steering: no frame refused
    for delta, lost in ((1.5, False), (-1.5, False), (2.5, True), (-2.5, True)):
      truck = self._steering_only()
      truck.speed_vdm = truck.speed + delta
      self._lat_only(truck)  # raises if the panda refuses anything
      self.assertEqual(lost, not self._panda_allows(truck), delta)
      self.assertEqual(lost, len(self._lost(truck)) == 1, delta)
      self.assertEqual(self._steering(truck), ((0, 0) if lost else (1, 2)), delta)
      if lost:
        truck.speed_vdm = None
        self._lat_only(truck, 20)
        self.assertEqual(self._steering(truck), (0, 0))
        self.assertEqual(self._stalk_up(truck), 1)

  def test_bus_goes_invalid(self):
    truck = self._steering_only()
    with mock.patch.object(type(truck.CI.can_parsers[Bus.pt]), "can_valid", new_callable=mock.PropertyMock, return_value=False):
      self._lat_only(truck)
      self.assertEqual(len(self._lost(truck)), 1)
      self.assertEqual(self._steering(truck), (0, 0))
      self._lat_only(truck)
      self.assertFalse(self._lost(truck))

  def test_loss_and_a_stalk_push_in_the_same_update(self):
    # the two speed sources disagree while the driver pushes the stalk: the loss comes first. No request is
    # passed on, nothing is asked of the panda, and the host is told
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.run(5)
    truck.speed_vdm = truck.speed + 3.0
    truck.run(5)
    self.assertFalse(self._lost(truck))
    truck.stalk = 1
    truck.step()
    self.assertFalse(self._toggles(truck))
    self.assertEqual(len(self._lost(truck)), 1)
    self.assertFalse(truck.CS.lateral_grant.granted)
    self.assertTrue(truck.CS.lateral_grant.blocked)
    # whatever the host asks for
    for _ in range(20):
      self._lat_only(truck)
      self.assertEqual(self._steering(truck), (0, 0))
      self.assertFalse(self._toggles(truck) or self._lost(truck))
    truck.stalk = 0
    truck.step()
    # pushed again while they still disagree: the same
    self.assertEqual(self._stalk_up(truck), 0)
    self.assertFalse(truck.CS.lateral_grant.granted)
    # They agree again. Nothing comes back by itself, and the push made back then does not count now
    truck.speed_vdm = None
    for _ in range(100):
      self._lat_only(truck)
      self.assertEqual(self._steering(truck), (0, 0))
      self.assertFalse(self._toggles(truck))
    # a new, deliberate push does
    self.assertEqual(self._stalk_up(truck), 1)
    self.assertFalse(truck.CS.lateral_grant.blocked)
    self._lat_only(truck, 10)
    self.assertEqual(self._steering(truck), (1, 2))
    self.assertTrue(self._panda_allows(truck))

  def test_stalk_held_through_a_loss_is_not_a_request_afterwards(self):
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.run(5)
    truck.speed_vdm = truck.speed + 3.0
    truck.stalk = 1
    truck.run(10)
    truck.speed_vdm = None
    truck.run(50)
    self.assertFalse(self._toggles(truck))
    self._lat_only(truck, 10)
    self.assertEqual(self._steering(truck), (0, 0))

  def _acc_steering(self, **kwargs):
    truck = Truck(mads=MADS_REMAIN_ACTIVE, **kwargs)
    truck.engage_acc()
    truck.run(30, lat_active=True, long_active=True, curvature=0.001, accel=0.5)
    self.assertEqual(self._steering(truck), (1, 2))
    return truck

  def _assert_blocked_with_acc_on(self, truck):
    """Told once. With the ACM still in ACC and the host still asking, nothing that needs the panda's permission
    is sent, for as long as that lasts: Truck.step raises on a refused frame."""
    self.assertEqual(len(self._lost(truck)), 1)
    self.assertTrue(truck.CS.lateral_grant.blocked)
    self.assertFalse(truck.safety.get_controls_allowed() or truck.safety.get_controls_allowed_lateral())
    for _ in range(300):
      truck.step(lat_active=True, long_active=True, curvature=0.001, accel=0.5)
      self.assertTrue(truck.acc)
      self.assertEqual(self._steering(truck), (0, 1))
      self.assertFalse(self._lost(truck))
      request = truck.sent_values("ACM_longitudinalRequest")
      if request is not None:
        self.assertEqual(request["ACM_AccelerationRequest"], 0)
    # ACC off and on again is a new permission, from the panda too
    truck.acc = False
    truck.run(5)
    truck.engage_acc()
    truck.run(10, lat_active=True, long_active=True, curvature=0.001, accel=0.5)
    self.assertEqual(self._steering(truck), (1, 2))
    self.assertFalse(truck.CS.lateral_grant.blocked)

  def test_speed_sources_disagree_with_acc_on(self):
    # the panda ends its permission for ACC too, and the ACM stays in ACC. Not one frame is refused
    for kwargs in (dict(), dict(long_kit=True, alpha_long=True)):
      truck = self._acc_steering(**kwargs)
      truck.speed_vdm = truck.speed - 3.0
      truck.step(lat_active=True, long_active=True, curvature=0.001, accel=0.5)
      self.assertEqual(self._steering(truck), (0, 1))
      truck.speed_vdm = None
      self._assert_blocked_with_acc_on(truck)

  def test_corrupted_frame_with_acc_on(self):
    # the panda's refusal of the next cycle is the only sign of it: one cycle refused, and no more
    for kwargs in (dict(), dict(long_kit=True, alpha_long=True)):
      truck = self._acc_steering(**kwargs)
      addr, dat, bus = truck._msg("pt", "ESP_Status", 0, {"ESP_Vehicle_Speed": truck.speed * CV.MS_TO_KPH, "ESP_Vehicle_Speed_Q": 1})
      corrupted = (addr, bytes([dat[0] ^ 0xFF]) + bytes(dat[1:]), bus)
      truck.step(lat_active=True, long_active=True, curvature=0.001, accel=0.5, extra_rx=[corrupted], allow_refused=True)
      self.assertTrue((0x110, 0) in truck.refused)
      truck.step(lat_active=True, long_active=True, curvature=0.001, accel=0.5)
      self.assertEqual(self._steering(truck), (0, 1))
      self._assert_blocked_with_acc_on(truck)

  def test_loss_as_the_acm_enters_acc(self):
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.run(5)
    truck.speed_vdm = truck.speed + 3.0
    truck.run(5)
    truck.acc = True
    truck.step(lat_active=True, curvature=0.001)
    self.assertEqual(len(self._lost(truck)), 1)
    for _ in range(50):
      truck.step(lat_active=True, curvature=0.001)
      self.assertEqual(self._steering(truck), (0, 1))
      self.assertFalse(self._lost(truck))

  def test_without_mads_a_loss_changes_nothing(self):
    # the baseline: no report, and steering goes by the ACM's cruise state alone
    truck = Truck()
    truck.engage_acc()
    truck.run(30, lat_active=True, curvature=0.001)
    truck.speed_vdm = truck.speed - 3.0
    truck.step(lat_active=True, curvature=0.001, allow_refused=True)
    self.assertFalse(self._lost(truck))
    self.assertFalse(truck.CS.lateral_grant.blocked)
    self.assertEqual(self._steering(truck), (1, 2))

  def test_nothing_reported_without_a_permission_to_lose(self):
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.speed_vdm = truck.speed + 5
    truck.run(20)
    self.assertFalse(self._lost(truck))

  def test_with_acc_on_stalk_up_only_cancels_and_steering_stays(self):
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.engage_acc()
    truck.run(20, lat_active=True, curvature=0.001)
    truck.stalk = 1
    truck.step(lat_active=True, curvature=0.001)
    self.assertFalse(self._toggles(truck))
    self.assertEqual(truck.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 1)
    # the ACM leaves ACC with the stalk still up: no request appears from the held stalk, and steering never blinks
    truck.acc = False
    for _ in range(5):
      truck.step(lat_active=True, enabled=False, curvature=0.001)
      self.assertFalse(self._toggles(truck))
      self.assertEqual(self._steering(truck), (1, 2))
    truck.stalk = 0
    self._lat_only(truck, 20)
    self.assertEqual(self._steering(truck), (1, 2))

  def test_steers_only_in_drive(self):
    truck = Truck(mads=MADS_REMAIN_ACTIVE)
    truck.run(5)
    self._stalk_up(truck)
    for gear in (1, 2, 3, 0):
      truck.gear = gear
      self._lat_only(truck, 5)
      self.assertEqual(self._steering(truck), (0, 0))

  def test_brake(self):
    for mode in (MADS_REMAIN_ACTIVE, MADS_PAUSE, MADS_DISENGAGE):
      with self.subTest(mode=mode):
        truck = Truck(mads=mode)
        truck.run(5)
        self._stalk_up(truck)
        self._lat_only(truck, 20)
        self.assertEqual(self._steering(truck), (1, 2))
        # the same frame the pedal goes down, before the host can react
        truck.brake = True
        self._lat_only(truck)
        self.assertEqual(self._steering(truck), ((1, 2) if mode == MADS_REMAIN_ACTIVE else (0, 0)))
        self._lat_only(truck, 20)
        if mode == MADS_DISENGAGE:
          # nothing is granted with the pedal down
          self.assertEqual(self._stalk_up(truck), 0)
        truck.brake = False
        self._lat_only(truck, 5)
        self.assertEqual(self._steering(truck), ((0, 0) if mode == MADS_DISENGAGE else (1, 2)))
        if mode == MADS_DISENGAGE:
          self.assertEqual(self._stalk_up(truck), 1)
          self._lat_only(truck, 5)
          self.assertEqual(self._steering(truck), (1, 2))

  def test_brake_with_acc(self):
    # braking ends ACC. What happens to steering is the same setting
    for mode in (MADS_REMAIN_ACTIVE, MADS_PAUSE, MADS_DISENGAGE):
      with self.subTest(mode=mode):
        truck = Truck(mads=mode, long_kit=True, alpha_long=True)
        truck.engage_acc()
        truck.run(20, lat_active=True, long_active=True, curvature=0.001, accel=0.5)
        truck.brake = True
        truck.step(lat_active=True, long_active=True, curvature=0.001, accel=0.5)
        self.assertEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
        self.assertEqual(self._steering(truck)[0], 1 if mode == MADS_REMAIN_ACTIVE else 0)
        truck.acc = False
        self._lat_only(truck, 5)
        truck.brake = False
        self._lat_only(truck, 5)
        self.assertEqual(self._steering(truck), ((0, 0) if mode == MADS_DISENGAGE else (1, 2)))

  def test_read_only_car_params(self):
    # every process but card builds the interface from the published, read-only CarParams
    CP = get_params(angle=True, long_kit=True, alpha_long=True, vin=R1T_VIN)
    apply_mads(CP, True, MADS_PAUSE)
    CI = CarInterface(CP.as_reader())
    self.assertTrue(CI.CP.flags & self.MADS)
    apply_mads(CI.CP, False)


class TestLongitudinal(unittest.TestCase):
  def setUp(self):
    self.truck = Truck(long_kit=True, alpha_long=True)

  def _accel(self):
    return self.truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"]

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


class TestSetSpeed(unittest.TestCase):
  def setUp(self):
    self.truck = Truck(long_kit=True, alpha_long=True)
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
      truck = self.truck = Truck(long_kit=True, alpha_long=True)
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

  def test_gap_button(self):
    truck = self.truck
    truck.run(10)
    self.assertEqual(len(truck.car_state.buttonEvents), 0)
    truck.scroll = 3
    truck.step()
    self.assertEqual([b.type for b in truck.car_state.buttonEvents], [ButtonType.gapAdjustCruise])
    truck.step()
    self.assertEqual(len(truck.car_state.buttonEvents), 0)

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
