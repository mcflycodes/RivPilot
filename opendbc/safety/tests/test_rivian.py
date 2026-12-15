#!/usr/bin/env python3
import unittest

import numpy as np

from opendbc.car.lateral import get_max_angle_delta_vm, get_max_angle_vm
from opendbc.car.rivian.ext_controller import get_safety_CP
from opendbc.car.rivian.harness import HarnessControllerParams
from opendbc.car.structs import CarParams
from opendbc.car.vehicle_model import VehicleModel
import opendbc.safety.tests.common as common
from opendbc.car.rivian.values import RivianSafetyFlags


class TestRivianSafetyBase(common.CarSafetyTest, common.DriverTorqueSteeringSafetyTest, common.LongitudinalAccelSafetyTest,
                           common.VehicleSpeedSafetyTest):

  DBC = "rivian_primary_actuator"
  SAFETY_MODEL = CarParams.SafetyModel.rivian

  TX_MSGS = [[0x120, 0], [0x321, 2], [0x162, 2]]
  RELAY_MALFUNCTION_ADDRS = {0: (0x120,), 2: (0x321, 0x162)}
  FWD_BLACKLISTED_ADDRS = {0: [0x321, 0x162], 2: [0x120]}

  MAX_TORQUE_LOOKUP = [9, 17], [350, 250]
  DYNAMIC_MAX_TORQUE = True
  MAX_RATE_UP = 3
  MAX_RATE_DOWN = 5

  MAX_RT_DELTA = 125

  DRIVER_TORQUE_ALLOWANCE = 100
  DRIVER_TORQUE_FACTOR = 2

  cnt_speed = 0
  cnt_speed_2 = 0
  cnt_torque = 0
  cnt_brake = 0
  cnt_pcm = 0

  RX_QUALITY_FLAGS = {
    "ESP_Status": {"ESP_Vehicle_Speed_Q": (1,)},
    "VDM_PropStatus": {"VDM_VehicleSpeedQ": (1,)},
    "iBESP2": {"iBESP2_BrakePedalApplied_Q": (1,)},
  }

  def _torque_driver_msg(self, torque):
    values = {"EPAS_TorsionBarTorque": torque / 100.0, "EPAS_SystemStatus_Counter": self.cnt_torque % 15}
    self.__class__.cnt_torque += 1
    return self.packer.make_can_msg_safety("EPAS_SystemStatus", 0, values)

  def _torque_cmd_msg(self, torque, steer_req=1):
    values = {"ACM_lkaStrToqReq": torque, "ACM_lkaActToi": steer_req}
    return self.packer.make_can_msg_safety("ACM_lkaHbaCmd", 0, values)

  def _speed_msg(self, speed):
    values = {"ESP_Vehicle_Speed": speed * 3.6, "ESP_Status_Counter": self.cnt_speed % 15, "ESP_Vehicle_Speed_Q": 1}
    self.__class__.cnt_speed += 1
    return self.packer.make_can_msg_safety("ESP_Status", 0, values)

  def _speed_msg_2(self, speed):
    # Rivian has a dynamic max torque limit based on speed, so it checks two sources
    return self._user_gas_msg(0, speed)

  def _user_brake_msg(self, brake):
    values = {"iBESP2_BrakePedalApplied": brake, "iBESP2_BrakePedalApplied_Q": 1,
              "iBESP2_AliveCounter": self.cnt_brake % 15}
    self.__class__.cnt_brake += 1
    return self.packer.make_can_msg_safety("iBESP2", 0, values)

  def _user_gas_msg(self, gas, speed=0):
    values = {"VDM_AcceleratorPedalPosition": gas, "VDM_VehicleSpeed": speed * 3.6,
              "VDM_PropStatus_Counter": self.cnt_speed_2 % 15, "VDM_VehicleSpeedQ": 1}
    self.__class__.cnt_speed_2 += 1
    return self.packer.make_can_msg_safety("VDM_PropStatus", 0, values)

  def _pcm_status_msg(self, enable):
    values = {"ACM_FeatureStatus": enable, "ACM_Unkown1": 1, "ACM_Status_Counter": self.cnt_pcm % 15}
    self.__class__.cnt_pcm += 1
    return self.packer.make_can_msg_safety("ACM_Status", 2, values)

  def _accel_msg(self, accel: float):
    values = {"ACM_AccelerationRequest": accel}
    return self.packer.make_can_msg_safety("ACM_longitudinalRequest", 0, values)

  def test_wheel_touch(self):
    # For hiding hold wheel alert on engage
    for controls_allowed in (True, False):
      self.safety.set_controls_allowed(controls_allowed)
      values = {
        "SCCM_WheelTouch_HandsOn": 1 if controls_allowed else 0,
        "SCCM_WheelTouch_CapacitiveValue": 100 if controls_allowed else 0,
        "SCCM_WheelTouch_Calibration": 100,
      }
      self.assertTrue(self._tx(self.packer.make_can_msg_safety("SCCM_WheelTouch", 2, values)))


class TestRivianStockSafety(TestRivianSafetyBase):

  LONGITUDINAL = False

  def test_adas_status(self):
    # For canceling stock ACC
    for controls_allowed in (True, False):
      self.safety.set_controls_allowed(controls_allowed)
      for interface_status in range(4):
        values = {"VDM_AdasInterfaceStatus": interface_status}
        self.assertTrue(self._tx(self.packer.make_can_msg_safety("VDM_AdasSts", 2, values)))


class TestRivianLongitudinalSafety(TestRivianSafetyBase):

  SAFETY_PARAM = RivianSafetyFlags.LONG_CONTROL

  TX_MSGS = [[0x120, 0], [0x321, 2], [0x160, 0]]
  RELAY_MALFUNCTION_ADDRS = {0: (0x120, 0x160), 2: (0x321,)}
  FWD_BLACKLISTED_ADDRS = {0: [0x321], 2: [0x120, 0x160]}


class TestRivianNoHarnessContract(TestRivianStockSafety):
  """RivPilot: without the angle harness flag the safety mode must stay exactly upstream's."""

  def test_torque_release_is_not_held(self):
    # the angle harness tolerance for a released torque request does not exist here
    self.safety.set_controls_allowed(True)
    for torque in (3, 6, 9, 12):
      self.assertTrue(self._tx(self._torque_cmd_msg(torque)))
    self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
    self.assertFalse(self._tx(self._torque_cmd_msg(12)))

  def test_angle_messages_blocked(self):
    for controls_allowed in (True, False):
      self.safety.set_controls_allowed(controls_allowed)
      self.assertFalse(self._tx(self.packer.make_can_msg_safety("ACM_SteeringControl", 0, {})))
      self.assertFalse(self._tx(self.packer.make_can_msg_safety("ACM_Status", 0, {})))

  def test_measured_angle_not_received(self):
    self._rx(self.packer.make_can_msg_safety("EPAS_AdasStatus", 0, {"EPAS_InternalSas": 10}))
    self.assertEqual(0, self.safety.get_angle_meas_min())
    self.assertEqual(0, self.safety.get_angle_meas_max())


class TestRivianAngleSafetyBase(TestRivianSafetyBase, common.AngleSteeringSafetyTest):
  """RivPilot: the xnor angle harness. openpilot sends ACM_Status and ACM_SteeringControl in place of the stock ACM."""

  SAFETY_PARAM = RivianSafetyFlags.ANGLE_CONTROL

  TX_MSGS = [[0x100, 0], [0x110, 0], [0x120, 0], [0x321, 2], [0x162, 2]]
  RELAY_MALFUNCTION_ADDRS = {0: (0x100, 0x110, 0x120), 2: (0x321, 0x162)}
  FWD_BLACKLISTED_ADDRS = {0: [0x321, 0x162], 2: [0x100, 0x110, 0x120]}

  # limits come from the vehicle model, there are no breakpoint rates
  STEER_ANGLE_MAX = 500
  DEG_TO_CAN = 10
  LATERAL_FREQUENCY = 100

  MAX_RELEASE_FRAMES = 2
  MIN_FRAMES_BETWEEN_RELEASES = 2

  cnt_angle_cmd = 0
  cnt_angle_meas = 0

  def setUp(self):
    self.VM = VehicleModel(get_safety_CP())
    super().setUp()

  def _angle_cmd_msg(self, angle: float, enabled: bool, increment_timer: bool = True):
    values = {"ACM_SteeringAngleRequest": angle, "ACM_EacEnabled": enabled}
    if increment_timer:
      self.safety.set_timer(self.cnt_angle_cmd * int(1e6 / self.LATERAL_FREQUENCY))
      self.__class__.cnt_angle_cmd += 1
    return self.packer.make_can_msg_safety("ACM_SteeringControl", 0, values)

  def _angle_meas_msg(self, angle: float, counter=None):
    values = {"EPAS_InternalSas": angle, "EPAS_AdasStatus_Counter": self.cnt_angle_meas % 15 if counter is None else counter}
    self.__class__.cnt_angle_meas += 1
    return self.packer.make_can_msg_safety("EPAS_AdasStatus", 0, values)

  def _acm_status_cmd_msg(self, feature_status):
    return self.packer.make_can_msg_safety("ACM_Status", 0, {"ACM_FeatureStatus": feature_status})

  def _get_steer_cmd_angle_max(self, speed):
    return get_max_angle_vm(max(speed, 1), self.VM, HarnessControllerParams)

  def _can_to_deg(self, can_val):
    return can_val / self.DEG_TO_CAN

  @staticmethod
  def _round_speed(speed):
    """Round speed through CAN encoding to match what safety computes after its 1 m/s fudge"""
    speed_kph_can = round((speed + 1) * 3.6 / 0.01) * 0.01
    stored = round(speed_kph_can / 3.6 * 1000)
    return max(stored / 1000.0 - 1.0, 1.0)

  def test_angle_cmd_when_enabled(self):
    # the vehicle model limits are tested in test_lateral_accel_limit and test_lateral_jerk_limit
    pass

  def test_lateral_accel_limit(self):
    for speed in np.linspace(0, 40, 100):
      speed = max(self._round_speed(speed), 1)
      for sign in (-1, 1):
        self.safety.set_controls_allowed(True)
        self._reset_speed_measurement(speed + 1)

        # safety: max_angle_can = (max_angle_deg * DEG_TO_CAN) + 1
        max_angle_can = int(get_max_angle_vm(speed, self.VM, HarnessControllerParams) * self.DEG_TO_CAN) + 1
        max_angle_can = min(max_angle_can, self.STEER_ANGLE_MAX * self.DEG_TO_CAN)

        # at limit
        self.safety.set_desired_angle_last(max_angle_can * sign)
        self.assertTrue(self._tx(self._angle_cmd_msg(self._can_to_deg(max_angle_can) * sign, True)))

        # 1 unit above limit
        above_can = max_angle_can + 1
        above_deg = self._can_to_deg(above_can) * sign
        self._tx(self._angle_cmd_msg(above_deg, True))
        self.assertFalse(self._tx(self._angle_cmd_msg(above_deg, True)))

  def test_absolute_angle_limit(self):
    # at low speed the vehicle model allows more than the EPAS's range
    self._reset_speed_measurement(0)
    max_can = self.STEER_ANGLE_MAX * self.DEG_TO_CAN
    for sign in (-1, 1):
      for angle_can, should_tx in ((max_can - 1, True), (max_can, True), (max_can + 1, False)):
        self.safety.set_controls_allowed(True)
        self.safety.set_desired_angle_last(angle_can * sign)
        self.assertEqual(should_tx, self._tx(self._angle_cmd_msg(self._can_to_deg(angle_can) * sign, True)), (sign, angle_can))

  def test_lateral_jerk_limit(self):
    for speed in np.linspace(0, 40, 100):
      speed = max(self._round_speed(speed), 1)
      for sign in (-1, 1):
        self.safety.set_controls_allowed(True)
        self._reset_speed_measurement(speed + 1)
        self._tx(self._angle_cmd_msg(0, True))

        # safety: max_delta_can = (max_delta_deg * DEG_TO_CAN) + 1
        max_delta_can = int(get_max_angle_delta_vm(speed, self.VM, HarnessControllerParams) * self.DEG_TO_CAN) + 1

        # within limits
        self.assertTrue(self._tx(self._angle_cmd_msg(self._can_to_deg(max_delta_can) * sign, True)))
        self.assertTrue(self._tx(self._angle_cmd_msg(self._can_to_deg(max_delta_can) * sign, True)))
        self.assertTrue(self._tx(self._angle_cmd_msg(0, True)))

        # too high rate
        above_can = max_delta_can + 1
        self.assertFalse(self._tx(self._angle_cmd_msg(self._can_to_deg(above_can) * sign, True)))

        # recover
        self.safety.set_desired_angle_last(round(self._can_to_deg(above_can) * sign * self.DEG_TO_CAN))
        self.assertTrue(self._tx(self._angle_cmd_msg(self._can_to_deg(above_can) * sign, True)))
        self.assertFalse(self._tx(self._angle_cmd_msg(0, True)))
        self.assertTrue(self._tx(self._angle_cmd_msg(0, True)))

  def test_angle_request_needs_controls_allowed(self):
    self._reset_speed_measurement(10)
    self._reset_angle_measurement(0)
    for enable_field in (1, 2, 3):
      # both bits of the enable field count as a request to steer
      msg = self._angle_cmd_msg(0, False)
      msg[0].data[1] |= enable_field << 4
      self.safety.set_controls_allowed(False)
      self.assertFalse(self._tx(msg))

  def test_measured_angle_rx_checks(self):
    for _ in range(10):
      self.assertTrue(self._rx(self._angle_meas_msg(12.3)))
    self.assertEqual(123, self.safety.get_angle_meas_max())

    # bad checksum
    self.safety.set_controls_allowed(True)
    msg = self._angle_meas_msg(12.3)
    msg[0].data[0] ^= 0xff
    self.assertFalse(self._rx(msg))
    self.assertFalse(self.safety.get_controls_allowed())

    # stuck counter
    self._reset_safety_hooks()
    for counter in (1, 2):
      self.assertTrue(self._rx(self._angle_meas_msg(0, counter=counter)))
    self.safety.set_controls_allowed(True)
    for _ in range(common.MAX_WRONG_COUNTERS - 1):
      self.assertTrue(self._rx(self._angle_meas_msg(0, counter=2)))
      self.assertTrue(self.safety.get_controls_allowed())
    self.assertFalse(self._rx(self._angle_meas_msg(0, counter=2)))
    self.assertFalse(self.safety.get_controls_allowed())

  def test_acm_status_cmd(self):
    # 0 = off and 1 = ACC mirror the stock ACM. 2 = HWP unlocks the angle request, only while controls are allowed
    for controls_allowed in (True, False):
      self.safety.set_controls_allowed(controls_allowed)
      for feature_status in range(8):
        should_tx = feature_status in (0, 1) or (feature_status == 2 and controls_allowed)
        self.assertEqual(should_tx, self._tx(self._acm_status_cmd_msg(feature_status)), (controls_allowed, feature_status))

  def _ramp_torque(self, frames=4):
    self.safety.set_controls_allowed(True)
    self.safety.set_desired_torque_last(0)
    self.safety.set_rt_torque_last(0)
    torque = 0
    for _ in range(frames):
      torque += self.MAX_RATE_UP
      self.assertTrue(self._tx(self._torque_cmd_msg(torque)))
    return torque

  def test_torque_release_holds_torque(self):
    # the request is released (zero torque, request bit low) for up to two frames and resumes where it was
    for release_frames in range(1, self.MAX_RELEASE_FRAMES + 1):
      self._reset_safety_hooks()
      torque = self._ramp_torque()
      for _ in range(release_frames):
        self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
      self.assertTrue(self._tx(self._torque_cmd_msg(torque)), release_frames)
      # and the rate limit applies from the held torque
      self.assertFalse(self._tx(self._torque_cmd_msg(torque + self.MAX_RATE_UP + 1)))

  def test_torque_release_holds_smallest_torque(self):
    for torque in (-1, 1):
      self._reset_safety_hooks()
      self.safety.set_controls_allowed(True)
      for _ in range(self.MIN_FRAMES_BETWEEN_RELEASES):
        self.assertTrue(self._tx(self._torque_cmd_msg(torque)))
      self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
      # only reachable in one step from the held torque, not from zero
      self.assertTrue(self._tx(self._torque_cmd_msg(torque * (1 + self.MAX_RATE_UP))))

  def test_torque_release_too_long(self):
    # a longer release is an ordinary drop to zero: nothing is held after it and torque has to ramp again
    torque = self._ramp_torque()
    for _ in range(self.MAX_RELEASE_FRAMES + 1):
      self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
    self.assertFalse(self._tx(self._torque_cmd_msg(torque)))

  def test_torque_release_not_back_to_back(self):
    for frames_between in range(self.MIN_FRAMES_BETWEEN_RELEASES + 2):
      self._reset_safety_hooks()
      torque = self._ramp_torque()
      for _ in range(self.MAX_RELEASE_FRAMES):
        self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
      for _ in range(frames_between):
        self.assertTrue(self._tx(self._torque_cmd_msg(torque)))
      # released again: the torque is only held if enough frames carried the request in between
      self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
      held = frames_between >= self.MIN_FRAMES_BETWEEN_RELEASES
      self.assertEqual(held, self._tx(self._torque_cmd_msg(torque)), frames_between)

  def test_torque_release_needs_established_request(self):
    # a torque that was not built up by frames carrying the request is not held
    self.safety.set_controls_allowed(True)
    for frames in range(self.MIN_FRAMES_BETWEEN_RELEASES + 1):
      self._reset_safety_hooks()
      self.safety.set_controls_allowed(True)
      self.safety.set_desired_torque_last(30 - frames * self.MAX_RATE_UP)
      for i in range(frames):
        self.assertTrue(self._tx(self._torque_cmd_msg(30 - (frames - 1 - i) * self.MAX_RATE_UP)))
      self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
      held = frames >= self.MIN_FRAMES_BETWEEN_RELEASES
      self.assertEqual(held, self._tx(self._torque_cmd_msg(30)), frames)

  def test_torque_release_only_exact_zero_with_request_low(self):
    torque = self._ramp_torque()
    # zero torque with the request bit still high is an ordinary command: nothing is held
    self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=1)))
    self.assertFalse(self._tx(self._torque_cmd_msg(torque)))
    torque = self._ramp_torque()
    # torque with the request bit low is never allowed
    self.assertFalse(self._tx(self._torque_cmd_msg(torque, steer_req=0)))

  def test_torque_release_idle_frames(self):
    # idle frames (zero torque, request low, nothing to hold) pass without counting as a release
    self.safety.set_controls_allowed(True)
    for _ in range(10):
      self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
    torque = self._ramp_torque()
    self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
    self.assertTrue(self._tx(self._torque_cmd_msg(torque)))

  def test_torque_release_without_controls_allowed(self):
    torque = self._ramp_torque()
    self.safety.set_controls_allowed(False)
    self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
    self.safety.set_controls_allowed(True)
    self.assertFalse(self._tx(self._torque_cmd_msg(torque)))


class TestRivianAngleStockSafety(TestRivianAngleSafetyBase):

  LONGITUDINAL = False

  def test_adas_status(self):
    # For canceling stock ACC
    for controls_allowed in (True, False):
      self.safety.set_controls_allowed(controls_allowed)
      for interface_status in range(4):
        values = {"VDM_AdasInterfaceStatus": interface_status}
        self.assertTrue(self._tx(self.packer.make_can_msg_safety("VDM_AdasSts", 2, values)))


class TestRivianAngleLongitudinalSafety(TestRivianAngleSafetyBase):

  SAFETY_PARAM = RivianSafetyFlags.ANGLE_CONTROL | RivianSafetyFlags.LONG_CONTROL

  TX_MSGS = [[0x100, 0], [0x110, 0], [0x120, 0], [0x321, 2], [0x160, 0], [0x162, 2]]
  RELAY_MALFUNCTION_ADDRS = {0: (0x100, 0x110, 0x120, 0x160), 2: (0x321, 0x162)}
  FWD_BLACKLISTED_ADDRS = {0: [0x321, 0x162], 2: [0x100, 0x110, 0x120, 0x160]}

  def test_adas_status(self):
    # openpilot keeps relaying VDM_AdasSts to the ACM under openpilot longitudinal, to cancel or withhold ACC requests
    for controls_allowed in (True, False):
      self.safety.set_controls_allowed(controls_allowed)
      for user_request in range(5):
        values = {"VDM_UserAdasRequest": user_request}
        self.assertTrue(self._tx(self.packer.make_can_msg_safety("VDM_AdasSts", 2, values)))


class TestRivianIgnition(common.CanIgnitionSafetyTest):
  DBC = "rivian_primary_actuator"
  IGNITION_VALUES = range(4)
  IGNITION_ON_VALUES = {1}  # VDM_EpasPowerMode_Drive_On
  IGNITION_COUNTER_MOD = 15

  def _ignition_msg(self, value, counter=None, bus=0):
    return self.packer.make_can_msg_safety("VDM_OutputSignals", bus,
                                           {"VDM_OutputSigs_Counter": counter, "VDM_EpasPowerMode": value})


if __name__ == "__main__":
  unittest.main()
