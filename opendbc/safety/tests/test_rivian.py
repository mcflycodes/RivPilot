#!/usr/bin/env python3
import unittest

import numpy as np

from opendbc.car.lateral import get_max_angle_delta_vm, get_max_angle_vm
from opendbc.car.rivian.interface import CarInterface
from opendbc.car.rivian.harness import HarnessControllerParams
from opendbc.car.rivian.tests.harness_sim import DT_NS, Truck
from opendbc.car.structs import CarParams
from opendbc.car.vehicle_model import VehicleModel
import opendbc.safety.tests.common as common
from opendbc.safety import ALTERNATIVE_EXPERIENCE as AE
from opendbc.safety.tests.libsafety import libsafety_py
from opendbc.car.rivian.values import RivianSafetyFlags


class TestRivianSafetyBase(common.CarSafetyTest, common.DriverTorqueSteeringSafetyTest, common.LongitudinalAccelSafetyTest,
                           common.VehicleSpeedSafetyTest):

  MADS = False
  BRAKE_DISENGAGES = False
  BRAKE_PAUSES = False

  def setUp(self):
    super().setUp()
    self.safety.set_mads_params(self.MADS, self.BRAKE_DISENGAGES, self.BRAKE_PAUSES)

  def _rx_invalid(self, msg, err_msg):
    # The shared invariant compares all non-RX state. Rivian also revokes lateral permission.
    self.safety.set_controls_allowed_lateral(False)
    return super()._rx_invalid(msg, err_msg)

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

  def _user_gas_msg(self, gas, speed=0, gear=4, gear_request=0):
    # VDM_Prndl_Status: 1 park, 2 reverse, 3 neutral, 4 drive. VDM_Prndl_Request: 0 none, then the same
    values = {"VDM_AcceleratorPedalPosition": gas, "VDM_VehicleSpeed": speed * 3.6,
              "VDM_PropStatus_Counter": self.cnt_speed_2 % 15, "VDM_VehicleSpeedQ": 1,
              "VDM_Prndl_Status": gear, "VDM_Prndl_Request": gear_request}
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

  def test_stock_stalk_authorization(self):
    def relay(request):
      return self._tx(self.packer.make_can_msg_safety("VDM_AdasSts", 2, {"VDM_UserAdasRequest": request}))

    for request in (2, 3, 4):
      self._reset_safety_hooks()
      self.safety.set_timer(0)
      self.assertFalse(relay(request))
      self.assertTrue(self._rx(self.packer.make_can_msg_safety("VDM_AdasSts", 0, {"VDM_UserAdasRequest": request})))
      self.assertTrue(relay(request))
      self.safety.set_timer(200001)
      self.assertFalse(relay(request))
      self.safety.safety_tick()
      self.safety.set_timer(1)
      self.assertFalse(relay(request))
      self.assertTrue(relay(1))

  def test_unsupported_params(self):
    for param, sp in ((2, 0), (6, 0), (8, 0), (0xffff, 0), (0, 1), (5, 1)):
      self.safety.set_current_safety_param_sp(sp)
      self.safety.set_safety_hooks(self.SAFETY_MODEL, param)
      self.safety.set_controls_allowed(True)
      for addr, bus in TestRivianAngleLongitudinalSafety.TX_MSGS:
        size = {0x160: 5, 0x321: 7}.get(addr, 8)
        self.assertFalse(self._tx(common.make_msg(bus, addr, size)), (param, sp, addr))
    self.safety.set_current_safety_param_sp(0)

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

  # The inherited pause scenarios model a host that is still engaged at release.
  def test_brake_disengage_with_control_request(self):
    self.safety.safety_heartbeat_mads(True)
    super().test_brake_disengage_with_control_request()

  def test_pause_lateral_on_brake(self):
    self.safety.safety_heartbeat_mads(True)
    super().test_pause_lateral_on_brake()

  def test_pause_lateral_on_brake_with_pressed_and_released(self):
    self.safety.safety_heartbeat_mads(True)
    super().test_pause_lateral_on_brake_with_pressed_and_released()

  # limits come from the vehicle model, there are no breakpoint rates
  STEER_ANGLE_MAX = 500
  DEG_TO_CAN = 10
  LATERAL_FREQUENCY = 100

  MAX_ANGLE_DELTA_CAN = 25  # RIVIAN_MAX_ANGLE_DELTA
  STALK_REQUEST_MAX_AGE = 200_000  # us, RIVIAN_STALK_REQUEST_MAX_AGE

  MAX_RELEASE_FRAMES = 2
  MIN_FRAMES_BETWEEN_RELEASES = 2

  cnt_angle_cmd = 100  # times 10 ms: the first request of a test is not at the very start of the timer
  cnt_stalk = 0
  cnt_angle_meas = 0

  def setUp(self):
    self.VM = VehicleModel(CarInterface.get_non_essential_params("RIVIAN_R1"))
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

  def _stalk_msg(self, request, counter=None):
    """The VDM's own frame: what the driver is doing with the stalk"""
    values = {"VDM_UserAdasRequest": request, "VDM_AdasStatus_Counter": self.cnt_stalk % 15 if counter is None else counter}
    self.__class__.cnt_stalk += 1
    return self.packer.make_can_msg_safety("VDM_AdasSts", 0, values)

  def _relayed_stalk_msg(self, request, interface_status=0):
    """openpilot's copy of it for the ACM"""
    values = {"VDM_UserAdasRequest": request, "VDM_AdasInterfaceStatus": interface_status}
    return self.packer.make_can_msg_safety("VDM_AdasSts", 2, values)

  def _stalk(self, request, t):
    self.safety.set_timer(t)
    self.assertTrue(self._rx(self._stalk_msg(request)))

  def _relay_allowed(self, request, t):
    self.safety.set_timer(t)
    return self._tx(self._relayed_stalk_msg(request))

  def test_adas_status(self):
    # idle and cancel are relayed whatever the stalk does: they can only withhold or end ACC
    for controls_allowed in (True, False):
      self.safety.set_controls_allowed(controls_allowed)
      for interface_status in range(4):
        for request in (0, 1):
          self.assertTrue(self._tx(self._relayed_stalk_msg(request, interface_status)))

  def test_relayed_request_openpilot_made_up(self):
    # nothing but idle and cancel while the stalk has not moved
    for controls_allowed in (True, False):
      self.safety.set_controls_allowed(controls_allowed)
      for t in (0, 1, self.STALK_REQUEST_MAX_AGE, 10 * self.STALK_REQUEST_MAX_AGE):
        self._stalk(0, t)
        for request in range(2, 8):
          self.assertFalse(self._relay_allowed(request, t), (t, request))
        self.assertFalse(any(self.safety.get_rivian_stalk_request_seen(r) for r in range(1, 5)))

  def test_relayed_request_follows_the_stalk(self):
    t = 1_000_000
    for request in (2, 3, 4):
      t += 10 * self.STALK_REQUEST_MAX_AGE
      self._stalk(request, t)
      # that request, and no other
      for other in range(2, 8):
        self.assertEqual(other == request, self._relay_allowed(other, t), (request, other))
      # for as long as the stalk makes it
      for _ in range(100):
        t += 10_000
        self._stalk(request, t)
        self.assertTrue(self._relay_allowed(request, t))

  def test_relayed_request_goes_stale(self):
    for request in (2, 3, 4):
      t0 = 5_000_000 * request
      self._stalk(request, t0)
      self._stalk(0, t0 + 10_000)
      self.assertTrue(self._relay_allowed(request, t0 + self.STALK_REQUEST_MAX_AGE - 1))
      self.assertTrue(self._relay_allowed(request, t0 + self.STALK_REQUEST_MAX_AGE))
      self.assertFalse(self._relay_allowed(request, t0 + self.STALK_REQUEST_MAX_AGE + 1))
      self.assertFalse(self._relay_allowed(request, t0 + 100 * self.STALK_REQUEST_MAX_AGE))
      # idle and cancel are never stale
      self.assertTrue(self._relay_allowed(0, t0 + 100 * self.STALK_REQUEST_MAX_AGE))
      self.assertTrue(self._relay_allowed(1, t0 + 100 * self.STALK_REQUEST_MAX_AGE))

  def test_relayed_request_through_the_first_detent(self):
    # a full press passes the first detent: the relay of that frame may reach the panda after the stalk moved on
    t = 3_000_000
    self._stalk(3, t)
    self._stalk(4, t + 10_000)
    self.assertTrue(self._relay_allowed(3, t + 15_000))
    self.assertTrue(self._relay_allowed(4, t + 15_000))
    self.assertFalse(self._relay_allowed(2, t + 15_000))
    self.assertFalse(self._relay_allowed(3, t + self.STALK_REQUEST_MAX_AGE + 1))
    self.assertTrue(self._relay_allowed(4, t + self.STALK_REQUEST_MAX_AGE + 1))

  def test_relayed_request_repeated_through_a_stall(self):
    # pandad repeats the last relayed frame for a short while when card stalls. A repeat is checked like any
    # other frame: taken while the driver's request is recent, refused once it is not.
    t = 7_000_000
    self._stalk(4, t)
    accepted = [self._relay_allowed(4, t + 25_000 + 10_000 * i) for i in range(40)]
    last = (self.STALK_REQUEST_MAX_AGE - 25_000) // 10_000
    self.assertEqual(accepted, [i <= last for i in range(40)])
    self.assertGreaterEqual(last + 1, 15)  # pandad's longest fill

  def test_relayed_request_expires_for_good(self):
    # The timer is 32 bits of microseconds and comes around after a little over an hour. A request the stalk
    # made once must not count again when it does.
    period = 2 ** 32
    for request in (2, 3, 4):
      for forgets in ("relay", "rx"):
        t = 13_000_000
        self._stalk(request, t)
        self.assertTrue(self.safety.get_rivian_stalk_request_seen(request))
        if forgets == "relay":
          # asked about too late: refused, and forgotten
          self.assertTrue(self._relay_allowed(request, t + self.STALK_REQUEST_MAX_AGE))
          self.assertTrue(self.safety.get_rivian_stalk_request_seen(request))
          self.assertFalse(self._relay_allowed(request, t + self.STALK_REQUEST_MAX_AGE + 1))
        else:
          # never asked about: any checked frame from the car forgets it once it is too old
          self.safety.set_timer(t + self.STALK_REQUEST_MAX_AGE)
          self.assertTrue(self._rx(self._speed_msg(0)))
          self.assertTrue(self.safety.get_rivian_stalk_request_seen(request))
          self.safety.set_timer(t + self.STALK_REQUEST_MAX_AGE + 1)
          self.assertTrue(self._rx(self._speed_msg(0)))
        self.assertFalse(self.safety.get_rivian_stalk_request_seen(request), (request, forgets))
        # one full timer period after the stalk moved, the timer reads as it did then
        for later in (0, 1, 100_000, self.STALK_REQUEST_MAX_AGE):
          self.assertFalse(self._relay_allowed(request, (t + period + later) % period), (request, forgets, later))
        # and stays forgotten through frames from the car at that time
        self.assertTrue(self._rx(self._speed_msg(0)))
        self.assertTrue(self._rx(self._stalk_msg(0)))
        self.assertFalse(self._relay_allowed(request, (t + period + 50_000) % period))
        # only the stalk moving again brings it back
        self._stalk(request, t + 60_000)
        self.assertTrue(self._relay_allowed(request, t + 60_000))
        self._stalk(0, t + 1_000_000)

  def test_relayed_requests_are_forgotten_when_the_car_goes_quiet(self):
    # No frame from the car means nothing in the mode runs to forget a request by its age. The rx check's
    # timeout does it, so the request cannot count again one timer period later.
    period = 2 ** 32
    lag_us = 1_000_000
    for request in (2, 3, 4):
      for stale in range(self.safety.get_rx_checks_len()):
        self._reset_safety_hooks()
        t = 13_000_000
        self._stalk(request, t)
        # a tick with every checked message fresh enough changes nothing
        self.safety.set_timer(t + 100_000)
        self.safety.set_rx_checks_received(stale, lag_us)
        self.safety.safety_tick()
        self.assertTrue(self.safety.safety_config_valid())
        self.assertTrue(self.safety.get_rivian_stalk_request_seen(request))
        # one of them is late: the car has gone quiet
        self.safety.set_rx_checks_received(stale, lag_us + 1)
        self.safety.safety_tick()
        self.assertFalse(self.safety.safety_config_valid())
        self.assertFalse(self.safety.get_rivian_stalk_request_seen(request), (request, stale))
        for later in (0, 1, 100_000, self.STALK_REQUEST_MAX_AGE):
          self.assertFalse(self._relay_allowed(request, (t + period + later) % period), (request, later))
        # the stalk moving again brings it back
        self._stalk(request, t + 3_000_000)
        self.assertTrue(self._relay_allowed(request, t + 3_000_000 + 1))

  def test_relayed_request_window_across_the_timer_rollover(self):
    period = 2 ** 32
    for request in (2, 3, 4):
      for before in (1, 1_000, self.STALK_REQUEST_MAX_AGE - 1, self.STALK_REQUEST_MAX_AGE):
        t = period - before
        self._stalk(request, t)
        for age, allowed in ((before - 1, True), (before, True), (self.STALK_REQUEST_MAX_AGE, True), (self.STALK_REQUEST_MAX_AGE + 1, False),
                             (self.STALK_REQUEST_MAX_AGE, False)):
          self.assertEqual(allowed, self._relay_allowed(request, (t + age) % period), (request, before, age))

  def test_one_request_expiring_leaves_the_others(self):
    t = 15_000_000
    self._stalk(3, t)
    self._stalk(4, t + 150_000)
    self.assertFalse(self._relay_allowed(3, t + 200_001))
    self.assertTrue(self._relay_allowed(4, t + 200_001))
    self.assertFalse(self._relay_allowed(4, t + 350_001))
    # idle and cancel were never a matter of time
    for request in (0, 1):
      self.assertTrue(self._relay_allowed(request, t + 2 ** 31))

  def test_relayed_request_undefined_values(self):
    # 5 to 7 are not requests the stalk makes: never relayed, even if a frame from the VDM carried one
    t = 9_000_000
    for request in (5, 6, 7):
      self._stalk(request, t)
      self.assertFalse(self._relay_allowed(request, t))

  def test_relayed_request_needs_a_valid_stalk_frame(self):
    t = 11_000_000
    self.safety.set_timer(t)
    msg = self._stalk_msg(3)
    msg[0].data[0] ^= 0xFF
    self.assertFalse(self._rx(msg))
    self.assertFalse(self._relay_allowed(3, t))
    self._stalk(3, t)
    self.assertTrue(self._relay_allowed(3, t))

  def test_stalk_frame_checksum_and_counter(self):
    self.safety.set_controls_allowed(True)
    for counter in range(15):
      self.assertTrue(self._rx(self._stalk_msg(0, counter=counter)))
    self.assertTrue(self.safety.get_controls_allowed())
    for _ in range(common.MAX_WRONG_COUNTERS + 1):
      self._rx(self._stalk_msg(0, counter=3))
    self.assertFalse(self.safety.get_controls_allowed())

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

        # safety: max_delta_can = (max_delta_deg * DEG_TO_CAN) + 1, and never more than the fixed ceiling
        max_delta_can = int(get_max_angle_delta_vm(speed, self.VM, HarnessControllerParams) * self.DEG_TO_CAN) + 1
        max_delta_can = min(max_delta_can, self.MAX_ANGLE_DELTA_CAN)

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

  def test_angle_rate_ceiling(self):
    # The vehicle model's jerk limit allows a larger step the slower the truck goes. The step is capped at the
    # rate openpilot limits itself to, at every speed and from any angle.
    self.assertEqual(self.MAX_ANGLE_DELTA_CAN, round(HarnessControllerParams.ANGLE_LIMITS.MAX_ANGLE_RATE * self.DEG_TO_CAN))
    binds = 0
    for speed in np.linspace(0, 40, 81):
      speed = max(self._round_speed(speed), 1)
      vm_delta_can = int(get_max_angle_delta_vm(speed, self.VM, HarnessControllerParams) * self.DEG_TO_CAN) + 1
      max_delta_can = min(vm_delta_can, self.MAX_ANGLE_DELTA_CAN)
      binds += vm_delta_can > self.MAX_ANGLE_DELTA_CAN
      for start_can in (0, 40, -40):
        for sign in (-1, 1):
          for delta_can, should_tx in ((max_delta_can - 1, True), (max_delta_can, True), (max_delta_can + 1, False),
                                       (self.MAX_ANGLE_DELTA_CAN + 1, False)):
            self.safety.set_controls_allowed(True)
            self._reset_speed_measurement(speed + 1)
            self._reset_angle_measurement(self._can_to_deg(start_can))
            self.safety.set_desired_angle_last(start_can)
            angle_can = start_can + sign * delta_can
            self.assertEqual(should_tx, self._tx(self._angle_cmd_msg(self._can_to_deg(angle_can), True)), (speed, start_can, sign, delta_can))
            # an accepted request is the new reference, a refused one puts it back at the measured angle
            self.assertEqual(angle_can if should_tx else start_can, self.safety.get_desired_angle_last())
    # the ceiling is the tighter of the two over the low speed range, the jerk limit above it
    self.assertGreater(binds, 5)
    self.assertLess(binds, 40)

  def test_angle_rate_ceiling_violation_resets_to_the_measured_angle(self):
    self.safety.set_controls_allowed(True)
    self._reset_speed_measurement(1)
    self._reset_angle_measurement(3)
    self.safety.set_desired_angle_last(100)
    self.assertFalse(self._tx(self._angle_cmd_msg(self._can_to_deg(100 + self.MAX_ANGLE_DELTA_CAN + 1), True)))
    self.assertEqual(30, self.safety.get_desired_angle_last())
    # and the EPAS's range bounds that reference
    for meas, expected in ((600, 5000), (-600, -5000)):
      self._reset_angle_measurement(meas)
      self.safety.set_desired_angle_last(0)
      self.assertFalse(self._tx(self._angle_cmd_msg(self._can_to_deg(self.MAX_ANGLE_DELTA_CAN + 1), True)))
      self.assertEqual(expected, self.safety.get_desired_angle_last())

  def test_recovery_after_the_reference_is_reset_to_the_measured_angle(self):
    # After a refused step the request is measured from where the wheel is. Following the wheel from there is
    # accepted at once; the old reference counts for nothing, in either direction.
    for meas_deg, old_can in ((3, 100), (-12, 400), (40, -300)):
      meas_can = meas_deg * 10
      self._angle_setup(1_000_000)
      self._reset_angle_measurement(meas_deg)
      self.safety.set_desired_angle_last(old_can)
      step = self.MAX_ANGLE_DELTA_CAN + 1
      self.assertFalse(self._angle_at(1_010_000, old_can + (step if old_can > meas_can else -step)))
      self.assertEqual(meas_can, self.safety.get_desired_angle_last())
      # the old reference is too far from the wheel now
      self.assertFalse(self._angle_at(1_020_000, old_can))
      self.assertEqual(meas_can, self.safety.get_desired_angle_last())
      # from the wheel: accepted, and the ramp goes on from there at the full rate
      for i, sign in enumerate((1, 1, -1, -1, -1)):
        target = self.safety.get_desired_angle_last() + sign * self.MAX_ANGLE_DELTA_CAN
        self.assertTrue(self._angle_at(1_030_000 + i * 10_000, target), (meas_deg, i))
        self.assertEqual(target, self.safety.get_desired_angle_last())

  def test_angle_rate_ceiling_only_while_requesting(self):
    # not steering, the request follows the measured angle however far that is from the last request
    self.safety.set_controls_allowed(True)
    self._reset_speed_measurement(1)
    self._reset_angle_measurement(0)
    self.safety.set_desired_angle_last(200)
    self.assertTrue(self._tx(self._angle_cmd_msg(0, False)))

  # *** the angle request moves no faster than time passes ***

  ANGLE_UNIT_US = 400          # RIVIAN_ANGLE_UNIT_US
  ANGLE_FRAME_US = 10_000      # RIVIAN_ANGLE_FRAME_US
  ANGLE_CREDIT_MAX_US = 20_000  # RIVIAN_ANGLE_CREDIT_MAX_US
  TIMER_PERIOD = 2 ** 32

  def _angle_setup(self, t=1_000_000, credit=None, angle_can=0):
    """Steering allowed at walking pace, where the vehicle model allows any step. The wheel and the last request
    at angle_can, and this much unspent time at t (all of it by default)."""
    self.safety.set_controls_allowed(True)
    self._reset_speed_measurement(1)
    self._reset_angle_measurement(self._can_to_deg(angle_can))
    self.safety.set_desired_angle_last(angle_can)
    self.safety.set_rivian_angle_credit(self.ANGLE_CREDIT_MAX_US if credit is None else credit, t % self.TIMER_PERIOD)
    # the count of requests per quarter second is another check, with tests of its own
    self.safety.set_rt_angle_window(t % self.TIMER_PERIOD)

  def _angle_at(self, t, angle_can, enabled=True):
    """Returns whether a request for angle_can at time t (us) is accepted."""
    self.safety.set_timer(t % self.TIMER_PERIOD)
    return self._tx(self._angle_cmd_msg(self._can_to_deg(angle_can), enabled, increment_timer=False))

  def _ramp(self, times, step=None):
    """A request that moves by a full frame's worth at each of these times. Returns which were accepted."""
    step = self.MAX_ANGLE_DELTA_CAN if step is None else step
    accepted = []
    for t in times:
      target = self.safety.get_desired_angle_last() + step
      accepted.append(self._angle_at(t, target))
      if not accepted[-1]:
        # the wheel has followed the request so far
        self.safety.set_desired_angle_last(target - step)
    return accepted

  def test_angle_time_constants(self):
    self.assertEqual(self.ANGLE_FRAME_US, self.ANGLE_UNIT_US * self.MAX_ANGLE_DELTA_CAN)
    self.assertEqual(self.ANGLE_FRAME_US, 1e6 / self.LATERAL_FREQUENCY)
    self.assertEqual(self.ANGLE_CREDIT_MAX_US, 2 * self.ANGLE_FRAME_US)

  def test_angle_movement_costs_time(self):
    t = 5_000_000
    for credit in (0, 399, 400, 401, 3999, 4000, 4001, 9999, 10_000, 10_001, 20_000):
      for sign in (-1, 1):
        units = min(credit // self.ANGLE_UNIT_US, self.MAX_ANGLE_DELTA_CAN)
        # one unit more than the time buys
        self._angle_setup(t, credit)
        self.assertFalse(self._angle_at(t, sign * (units + 1)), credit)
        self.assertEqual(credit, self.safety.get_rivian_angle_credit())
        self.assertEqual(0, self.safety.get_desired_angle_last())
        # exactly what it buys, and it is spent
        self._angle_setup(t, credit)
        self.assertTrue(self._angle_at(t, sign * units), credit)
        self.assertEqual(credit - units * self.ANGLE_UNIT_US, self.safety.get_rivian_angle_credit())
        # standing still is free
        self.assertTrue(self._angle_at(t, sign * units))
        self.assertEqual(credit - units * self.ANGLE_UNIT_US, self.safety.get_rivian_angle_credit())

  def test_angle_time_is_earned_as_it_passes_and_only_so_much_is_kept(self):
    t = 5_000_000
    for credit, elapsed, expected in ((0, 0, 0), (0, 1, 1), (0, 9_999, 9_999), (5_000, 5_000, 10_000), (0, 19_999, 19_999), (0, 20_000, 20_000),
                                      (0, 20_001, 20_000), (19_999, 1, 20_000), (19_999, 2, 20_000), (20_000, 0, 20_000), (1, 20_000, 20_000),
                                      (20_000, 1_000_000, 20_000), (0, 2 ** 31, 20_000), (0, 2 ** 32 - 1, 20_000)):
      self._angle_setup(t, credit)
      self.assertTrue(self._angle_at(t + elapsed, 0))
      self.assertEqual(expected, self.safety.get_rivian_angle_credit(), (credit, elapsed))
      # and it is not earned twice
      self.assertTrue(self._angle_at(t + elapsed, 0))
      self.assertEqual(expected, self.safety.get_rivian_angle_credit(), (credit, elapsed))

  def test_closely_spaced_angle_requests(self):
    # All the time kept, then requests 1 ms apart, each for a full frame's worth. Two frame periods are kept and
    # 1 ms passes: the second is accepted, the third is not, and from then on movement is what the time buys.
    t = 7_000_000
    self._angle_setup(t)
    self.assertEqual([True, True, False, False, False], self._ramp([t, t + 1_000, t + 2_000, t + 3_000, t + 4_000]))
    # the same instant: two, never three, and not even one unit more
    self._angle_setup(t)
    self.assertEqual([True, True, False], self._ramp([t, t, t]))
    self._angle_setup(t)
    self.assertEqual([True, True], self._ramp([t, t]))
    self.assertFalse(self._angle_at(t, self.safety.get_desired_angle_last() + 1))
    # nothing kept: one frame period has to pass first
    self._angle_setup(t, credit=0)
    self.assertEqual([False, False, True, False, False, True], self._ramp([t, t + 9_999, t + 10_000, t + 10_001, t + 19_999, t + 20_000]))

  def test_angle_movement_is_bounded_by_the_time_that_passed(self):
    # however the frames are spaced and whatever they ask for, what is accepted over any stretch of time is no
    # more than that time buys, plus the two frame periods that can be kept
    rng = np.random.default_rng(0)
    for spacing in (0, 100, 1_000, 2_500, 5_000, 9_000, 10_000, 30_000):
      t = 3_000_000
      self._angle_setup(t)
      accepted = []  # (time, units moved)
      for _ in range(400):
        t += int(rng.integers(0, 2 * spacing + 1))
        step = int(rng.integers(1, self.MAX_ANGLE_DELTA_CAN + 6)) * int(rng.choice((-1, 1)))
        last = self.safety.get_desired_angle_last()
        if self._angle_at(t, last + step):
          self.assertLessEqual(abs(step), self.MAX_ANGLE_DELTA_CAN)
          accepted.append((t, abs(step)))
        else:
          self.safety.set_desired_angle_last(last)
      if spacing >= 2_500:
        self.assertGreater(len(accepted), 50, spacing)
      for i in range(len(accepted)):
        moved = 0
        for j in range(i, len(accepted)):
          moved += accepted[j][1]
          bought = (accepted[j][0] - accepted[i][0] + self.ANGLE_CREDIT_MAX_US) / self.ANGLE_UNIT_US
          self.assertLessEqual(moved, bought, (spacing, i, j))

  def test_angle_requests_at_the_full_rate_with_scheduling_jitter(self):
    # openpilot at its own rate limit for seconds on end, the frames not evenly spaced: none is refused
    patterns = {
      "even": [10_000],
      "early and late by half a frame": [5_000, 15_000],
      "late by most of a frame, then on time": [18_000, 2_000],
      "a whole frame late, both at once": [20_000, 0],
      "late, then three on time": [16_000, 4_000, 10_000, 10_000],
      "a little off every frame": [9_000, 11_500, 9_500, 10_000, 8_500, 11_500],
    }
    for name, intervals in patterns.items():
      self.assertEqual(0, sum(intervals) % self.ANGLE_FRAME_US, name)
      t = 9_000_000
      self._angle_setup(t, angle_can=-4000)
      times = []
      for i in range(300):
        times.append(t)
        t += intervals[i % len(intervals)]
      self.assertTrue(all(self._ramp(times)), name)

    # below the full rate there is room for more: a whole frame late and two more with it
    t = 9_000_000
    self._angle_setup(t)
    times = [t + 30_000 * (i // 3) for i in range(300)]
    self.assertTrue(all(self._ramp(times, step=16)))

    # frames that keep coming faster than time passes are refused once what was kept is used up
    t = 9_000_000
    self._angle_setup(t, angle_can=-4000)
    accepted = self._ramp([t + 9_900 * i for i in range(300)])
    self.assertTrue(all(accepted[:100]))
    self.assertFalse(all(accepted))

  def test_angle_requests_after_a_keepalive_fill(self):
    # card stalls while ramping at the full rate. pandad repeats its last frame (rivian_keepalive.h): 25 ms after
    # it, then every 10 ms. card's next frame comes right behind a fill and moves on by a full frame's worth.
    t = 4_000_000
    self._angle_setup(t)
    self.assertTrue(all(self._ramp([t + 10_000 * i for i in range(50)])))
    t += 10_000 * 49
    held = self.safety.get_desired_angle_last()
    fills = [t + 25_000 + 10_000 * i for i in range(6)]
    for fill in fills:
      self.assertTrue(self._angle_at(fill, held))
    t = fills[-1] + 500
    # card's frame, and the one it had queued behind it, then back on schedule
    self.assertEqual([True, True], self._ramp([t, t + 200]))
    self.assertTrue(all(self._ramp([t + 10_000 * i for i in range(1, 50)])))
    # a third frame in that burst would have been more than the time that passed
    self._angle_setup(t)
    self.assertEqual([True, True, False], self._ramp([t, t + 200, t + 400]))

  def test_angle_time_is_not_spent_on_a_refused_request_or_while_not_steering(self):
    t = 6_000_000
    # refused for another reason: no permission to steer
    self._angle_setup(t, credit=10_000)
    self.safety.set_controls_allowed(False)
    self.safety.set_controls_allowed_lateral(False)
    self.assertFalse(self._angle_at(t, 10))
    self.assertEqual(10_000, self.safety.get_rivian_angle_credit())
    # past the EPAS's range, which the vehicle model check does not know
    self._angle_setup(t, credit=10_000, angle_can=4990)
    self._reset_angle_measurement(499)
    self.assertFalse(self._angle_at(t, 5010))
    self.assertEqual(10_000, self.safety.get_rivian_angle_credit())
    # not steering: the request follows the wheel for free, however far
    self._angle_setup(t, credit=10_000)
    self._reset_angle_measurement(30)
    self.assertTrue(self._angle_at(t, 300, enabled=False))
    self.assertEqual(10_000, self.safety.get_rivian_angle_credit())
    # and time is earned meanwhile
    self.assertTrue(self._angle_at(t + 4_000, 300, enabled=False))
    self.assertEqual(14_000, self.safety.get_rivian_angle_credit())

  def test_angle_time_across_the_timer_rollover(self):
    # the timer is 32 bits of microseconds. Time that passes across its rollover counts as it is
    t = self.TIMER_PERIOD - 4_000
    self._angle_setup(t, credit=0)
    self.assertEqual([False, True], self._ramp([t + 9_999, t + 10_000]))
    self._angle_setup(t)
    times = [t + 10_000 * i for i in range(100)]
    self.assertTrue(all(self._ramp(times)))
    # A whole timer period and a little more since the last request looks like a little: less time than
    # really passed, never more
    t = 8_000_000
    self._angle_setup(t, credit=0)
    self.assertFalse(self._angle_at(t + self.TIMER_PERIOD + 3_000, 8))
    self._angle_setup(t, credit=0)
    self.assertTrue(self._angle_at(t + self.TIMER_PERIOD + 3_000, 7))
    self.assertEqual(200, self.safety.get_rivian_angle_credit())

  def test_angle_time_after_the_mode_is_set(self):
    # nothing kept and no last request: whatever the timer says then, no more than two frame periods
    for t in (0, 1, 15_000, 3_000_000, 2 ** 31, self.TIMER_PERIOD - 1):
      self._reset_safety_hooks()
      self.assertEqual(0, self.safety.get_rivian_angle_credit())
      self.safety.set_controls_allowed(True)
      self._reset_speed_measurement(1)
      self._reset_angle_measurement(0)
      self.safety.set_timer(t)
      self.assertTrue(self._tx(self._angle_cmd_msg(0, True, increment_timer=False)))
      self.assertEqual(min(t, self.ANGLE_CREDIT_MAX_US), self.safety.get_rivian_angle_credit())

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

  def test_no_lateral_only_permission_without_mads(self):
    if self.MADS:
      return
    self._rx(self._pcm_status_msg(True))
    self._rx(self._pcm_status_msg(False))
    self.assertFalse(self.safety.get_controls_allowed_lateral())

  def test_torque_release_without_controls_allowed(self):
    torque = self._ramp_torque()
    self.safety.set_controls_allowed(False)
    self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
    self.safety.set_controls_allowed(True)
    self.assertFalse(self._tx(self._torque_cmd_msg(torque)))


class TestRivianAngleStockSafety(TestRivianAngleSafetyBase):

  LONGITUDINAL = False


class TestRivianAngleLongitudinalSafety(TestRivianAngleSafetyBase):

  SAFETY_PARAM = RivianSafetyFlags.ANGLE_CONTROL | RivianSafetyFlags.LONG_CONTROL

  TX_MSGS = [[0x100, 0], [0x110, 0], [0x120, 0], [0x321, 2], [0x160, 0], [0x162, 2]]
  RELAY_MALFUNCTION_ADDRS = {0: (0x100, 0x110, 0x120, 0x160), 2: (0x321, 0x162)}
  FWD_BLACKLISTED_ADDRS = {0: [0x321, 0x162], 2: [0x100, 0x110, 0x120, 0x160]}


class TestRivianMadsSafetyBase(TestRivianAngleSafetyBase):
  """RivPilot MADS: steering may be on without ACC. Everything the angle harness tests check still holds."""

  MADS = True
  LONGITUDINAL = False
  BRAKE_DISENGAGES = False
  BRAKE_PAUSES = False

  STALK_MIN_SPEED = 2.0  # m/s, RIVIAN_STALK_MIN_SPEED

  def _truck(self, speed=10., gear=4, gear_request=0):
    """Both speed sources and the gear, as the bus says them"""
    self._reset_speed_measurement(speed)
    self.assertTrue(self._rx(self._user_gas_msg(0, speed, gear, gear_request)))

  def _stalk_up(self, driving=True):
    if driving:
      self._truck()
    self.assertTrue(self._rx(self._stalk_msg(0)))
    self.assertTrue(self._rx(self._stalk_msg(1)))
    self.assertTrue(self._rx(self._stalk_msg(0)))

  def _lateral(self):
    return self.safety.get_controls_allowed_lateral()

  def _steering_accepted(self, controls_allowed=None, speed=10):
    """An active angle request, the status that unlocks it, and a torque request are all accepted."""
    if speed is not None:
      self._reset_speed_measurement(speed)
    self._reset_angle_measurement(0)
    if controls_allowed is not None:
      self.safety.set_controls_allowed(controls_allowed)
    self.safety.set_desired_angle_last(0)
    self.safety.set_desired_torque_last(0)
    self.safety.set_rt_torque_last(0)
    angle = self._tx(self._angle_cmd_msg(0, True))
    status = self._tx(self._acm_status_cmd_msg(2))
    torque = self._tx(self._torque_cmd_msg(self.MAX_RATE_UP))
    self.assertEqual(angle, status)
    self.assertEqual(angle, torque)
    return angle

  def test_nothing_without_a_request(self):
    self.assertFalse(self._lateral())
    self.assertFalse(self._steering_accepted())

  def test_stalk_up_grants_steering_without_acc(self):
    self._stalk_up()
    self.assertTrue(self._lateral())
    self.assertFalse(self.safety.get_controls_allowed())
    self.assertTrue(self._steering_accepted())
    # and never longitudinal
    self.assertFalse(self._tx(self._accel_msg(0.5)))

  def test_only_the_first_detent_up_and_only_its_rising_edge(self):
    self._truck()
    for request in (2, 3, 4, 5, 6, 7):
      self._rx(self._stalk_msg(0))
      self._rx(self._stalk_msg(request))
      self.assertFalse(self._lateral(), request)
    # held from before the mode was set: no edge, no grant
    self._reset_safety_hooks()
    self._truck()
    self.safety.set_rivian_stalk_up_prev(True)
    self._rx(self._stalk_msg(1))
    self.assertFalse(self._lateral())

  def _press_up(self):
    """The stalk goes up one detent and stays there. Returns whether the panda then accepts steering."""
    self._rx(self._stalk_msg(0))
    self._rx(self._stalk_msg(1))
    return self._lateral()

  def test_gear_selection_is_not_a_request_to_steer(self):
    # stationary, creeping, in another gear, or with another gear asked for: the stalk is selecting a gear
    cases = [(speed, 4, 0, speed >= self.STALK_MIN_SPEED) for speed in (0., 1., self.STALK_MIN_SPEED - 0.01, self.STALK_MIN_SPEED, 10., 30.)]
    cases += [(10., gear, 0, False) for gear in (0, 1, 2, 3, 5)]            # not in Drive: undefined, park, reverse, neutral
    cases += [(10., 4, request, request == 4) for request in (1, 2, 3, 4, 5)]  # shifting out of Drive
    cases += [(10., 2, 4, False), (10., 1, 4, False)]                        # shifting into Drive, not there yet
    for speed, gear, gear_request, granted in cases:
      self._reset_safety_hooks()
      self._truck(speed, gear, gear_request)
      self.assertEqual(granted, self._press_up(), (speed, gear, gear_request))
      # the permission itself: an active angle request, the status that unlocks it and a torque request
      self._reset_angle_measurement(0)
      self.safety.set_desired_angle_last(0)
      self.assertEqual(granted, self._tx(self._angle_cmd_msg(0, True)), (speed, gear, gear_request))
      self.assertEqual(granted, self._tx(self._acm_status_cmd_msg(2)), (speed, gear, gear_request))
      self.assertEqual(granted, self._tx(self._torque_cmd_msg(self.MAX_RATE_UP)), (speed, gear, gear_request))

  def test_slowest_wheel_decides(self):
    # one fast sample among slow ones is not driving
    self._truck(self.STALK_MIN_SPEED - 0.5)
    self._rx(self._speed_msg(self.STALK_MIN_SPEED + 0.5))
    self.assertFalse(self._press_up())

  def test_held_stalk_never_becomes_a_request(self):
    # pushed up at a stop to select a gear and still held when the truck is under way in Drive
    self._truck(0., gear=2)
    self.assertFalse(self._press_up())
    for speed in (1., 3., 10.):
      self._truck(speed)
      for _ in range(20):
        self._rx(self._stalk_msg(1))
      self.assertFalse(self._lateral(), speed)
    # any other held position, then up: still the same movement of the stalk
    self._reset_safety_hooks()
    self._truck(0.)
    self._rx(self._stalk_msg(0))
    self._rx(self._stalk_msg(3))
    self._truck(10.)
    self._rx(self._stalk_msg(1))
    self.assertFalse(self._lateral())
    # back to idle first, then it is a request
    self._rx(self._stalk_msg(0))
    self._rx(self._stalk_msg(1))
    self.assertTrue(self._lateral())

  def test_request_held_through_a_stop_stays_a_request(self):
    # a push that began as a request is not turned into a gear selection by what happens while it is held,
    # and grants once only
    self._truck()
    self.assertTrue(self._press_up())
    self.safety.set_controls_allowed_lateral(False)
    self._truck(0.)
    self._rx(self._stalk_msg(1))
    self.assertFalse(self._lateral())
    self._rx(self._stalk_msg(0))
    self.assertFalse(self._press_up())

  def test_reversing(self):
    for speed in (0., 1., 3., 10.):
      self._reset_safety_hooks()
      self._truck(speed, gear=2)
      self.assertFalse(self._press_up(), speed)
      self.assertFalse(self._steering_accepted(speed=None))

  def test_stalk_up_with_acc_on_is_a_cancel_not_a_request(self):
    self._rx(self._pcm_status_msg(True))
    self.assertTrue(self.safety.get_controls_allowed())
    self.safety.set_controls_allowed_lateral(False)
    self._stalk_up()
    self.assertFalse(self._lateral())

  def test_up_after_host_cancel_is_a_request_not_a_toggle(self):
    self._stalk_up()
    for ticks in (0, 2, 3):
      self.safety.safety_heartbeat_mads(False)
      for _ in range(ticks):
        self.safety.safety_heartbeat_check()
      self.assertEqual(self._lateral(), ticks < 3)
      self._stalk_up()
      self.assertTrue(self._lateral())
      self.assertFalse(self.safety.get_controls_allowed())

  def test_acc_engaging_grants_both(self):
    self._rx(self._pcm_status_msg(False))
    self._rx(self._pcm_status_msg(True))
    self.assertTrue(self.safety.get_controls_allowed())
    self.assertTrue(self._lateral())
    # ACC staying on is no new request
    self.safety.set_controls_allowed_lateral(False)
    self._rx(self._pcm_status_msg(True))
    self.assertFalse(self._lateral())

  def test_steering_stays_when_acc_drops(self):
    self._rx(self._pcm_status_msg(True))
    self._rx(self._pcm_status_msg(False))
    self.assertFalse(self.safety.get_controls_allowed())
    self.assertTrue(self._lateral())
    self.assertTrue(self._steering_accepted())
    self.assertFalse(self._tx(self._accel_msg(0.5)))

  def test_stalk_rx_checks(self):
    self._stalk_up()
    self.assertTrue(self._lateral())
    # bad checksum: steering without ACC ends, and so do stock controls
    self.safety.set_controls_allowed(True)
    msg = self._stalk_msg(0)
    msg[0].data[0] ^= 0xff
    self.assertFalse(self._rx(msg))
    self.assertFalse(self._lateral())
    self.assertFalse(self.safety.get_controls_allowed())

    # a request with a bad checksum grants nothing
    self._reset_safety_hooks()
    self._rx(self._stalk_msg(0))
    msg = self._stalk_msg(1)
    msg[0].data[0] ^= 0xff
    self.assertFalse(self._rx(msg))
    self.assertFalse(self._lateral())

    # stuck counter
    self._reset_safety_hooks()
    for counter in (1, 2):
      self.assertTrue(self._rx(self._stalk_msg(0, counter=counter)))
    self.safety.set_controls_allowed_lateral(True)
    for _ in range(common.MAX_WRONG_COUNTERS - 1):
      self.assertTrue(self._rx(self._stalk_msg(0, counter=2)))
      self.assertTrue(self._lateral())
    self.assertFalse(self._rx(self._stalk_msg(0, counter=2)))
    self.assertFalse(self._lateral())

  def test_missing_rx_messages_end_it(self):
    for elapsed in (0, int(2e6)):
      self._reset_safety_hooks()
      self.safety.set_timer(elapsed)
      self.safety.set_controls_allowed_lateral(True)
      self.safety.safety_tick()
      self.assertFalse(self._lateral())

  def test_openpilot_not_steering_ends_it(self):
    # the panda's 1 Hz tick: openpilot has to report steering engaged within a few seconds, and keep doing so
    tick = self.safety.safety_heartbeat_check

    self.safety.safety_heartbeat_mads(False)
    self._stalk_up()
    tick()
    tick()
    self.assertTrue(self._lateral())
    tick()
    self.assertFalse(self._lateral())

    # reported in time: it stays, for as long as that lasts
    self._stalk_up()
    tick()
    tick()
    self.safety.safety_heartbeat_mads(True)
    for _ in range(10):
      tick()
    self.assertTrue(self._lateral())
    self.safety.safety_heartbeat_mads(False)
    tick()
    tick()
    self.assertTrue(self._lateral())
    tick()
    self.assertFalse(self._lateral())

    # a new request starts the wait again
    self._stalk_up()
    tick()
    tick()
    self._stalk_up()
    tick()
    tick()
    self.assertTrue(self._lateral())
    tick()
    self.assertFalse(self._lateral())

  def test_two_heartbeats(self):
    # Steering only: openpilot reports steering engaged and ACC not. The ACM is in ACC all the same, because
    # openpilot's cancel did not take. The watchdog on controls_allowed is the upstream one and still fires,
    # and steering stays.
    tick = self.safety.safety_heartbeat_check
    self._truck()
    self._rx(self._pcm_status_msg(False))
    self._rx(self._pcm_status_msg(True))
    self.assertTrue(self.safety.get_controls_allowed())
    self.assertTrue(self._lateral())
    self.safety.safety_heartbeat(False)
    self.safety.safety_heartbeat_mads(True)
    tick()
    tick()
    self.assertTrue(self.safety.get_controls_allowed())
    tick()
    self.assertFalse(self.safety.get_controls_allowed())
    for _ in range(10):
      self._rx(self._pcm_status_msg(True))  # ACC still on: no new edge, no new permission
      tick()
    self.assertFalse(self.safety.get_controls_allowed())
    self.assertTrue(self._lateral())
    self.assertTrue(self._steering_accepted())
    if self.LONGITUDINAL:
      self.assertFalse(self._tx(self._accel_msg(0.5)))

    # the other way round: ACC reported engaged alone does not keep steering without ACC
    self._reset_safety_hooks()
    self._stalk_up()
    self.safety.safety_heartbeat(True)
    self.safety.safety_heartbeat_mads(False)
    tick()
    tick()
    tick()
    self.assertFalse(self._lateral())

  def test_heartbeats_survive_a_mode_change(self):
    self.safety.safety_heartbeat_mads(True)
    self._reset_safety_hooks()
    self._stalk_up()
    for _ in range(5):
      self.safety.safety_heartbeat_check()
    self.assertTrue(self._lateral())

  def test_speed_mismatch_ends_it(self):
    # the angle limits go by speed, so two speed sources that disagree end steering without ACC as well
    for speed_2, allowed in ((20, True), (22, True), (22.01, False), (17.99, False), (30, False)):
      self._reset_speed_measurement(20)
      self.safety.set_controls_allowed_lateral(True)
      self._rx(self._speed_msg_2(speed_2))
      self.assertEqual(allowed, self._lateral(), speed_2)

  def test_brake(self):
    self._stalk_up()
    self.safety.safety_heartbeat_mads(True)
    self.assertTrue(self._steering_accepted())
    self._rx(self._user_brake_msg(True))
    if self.BRAKE_DISENGAGES:
      self.assertFalse(self._lateral())
      self.assertFalse(self._steering_accepted())
      # a request with the brake down is refused, and releasing the brake brings nothing back
      self._stalk_up()
      self.assertFalse(self._lateral())
      self._rx(self._user_brake_msg(False))
      self.assertFalse(self._lateral())
      self.assertFalse(self._steering_accepted())
    elif self.BRAKE_PAUSES:
      self.assertFalse(self._lateral())
      self.assertFalse(self._steering_accepted())
      # frames that ask for nothing still pass, so the streams never break
      self.assertTrue(self._tx(self._angle_cmd_msg(0, False)))
      self.assertTrue(self._tx(self._acm_status_cmd_msg(0)))
      self.assertTrue(self._tx(self._torque_cmd_msg(0, steer_req=0)))
      self._rx(self._user_brake_msg(False))
      self.assertTrue(self._steering_accepted())
    else:
      self.assertTrue(self._lateral())
      self.assertTrue(self._steering_accepted())

  def test_request_while_braking(self):
    self.safety.safety_heartbeat_mads(True)
    self._truck()
    self.assertTrue(self._rx(self._user_brake_msg(True)))
    self._stalk_up(driving=False)
    self.assertEqual(self._lateral(), not (self.BRAKE_DISENGAGES or self.BRAKE_PAUSES))
    self._rx(self._user_brake_msg(False))
    self.assertEqual(self._lateral(), not self.BRAKE_DISENGAGES)

  def test_brake_with_acc_holding_the_truck(self):
    # stopped, ACC stays engaged with the brake pedal down: that is stock steering permission, never suspended
    self._stalk_up()
    self._rx(self._user_brake_msg(True))
    self.assertTrue(self._steering_accepted(controls_allowed=True))


class TestRivianMadsSafety(TestRivianMadsSafetyBase):
  pass


class TestRivianMadsDisengageOnBrakeSafety(TestRivianMadsSafetyBase):
  SAFETY_PARAM = RivianSafetyFlags.ANGLE_CONTROL
  BRAKE_DISENGAGES = True

  def test_stopped_acc_edge_with_brake_held(self):
    self._truck(speed=0.)
    self._rx(self._user_brake_msg(True))
    self._rx(self._pcm_status_msg(True))
    self.assertFalse(self._lateral())
    self._rx(self._pcm_status_msg(False))
    self.assertFalse(self._steering_accepted(speed=0))
    self._rx(self._user_brake_msg(False))
    self.assertFalse(self._steering_accepted(speed=0))


class TestRivianMadsPauseOnBrakeSafety(TestRivianMadsSafetyBase):
  SAFETY_PARAM = RivianSafetyFlags.ANGLE_CONTROL
  BRAKE_PAUSES = True

  def test_no_resume_after_heartbeat_disengages(self):
    self._stalk_up()
    self.safety.safety_heartbeat_mads(True)
    self._rx(self._user_brake_msg(True))
    self.safety.safety_heartbeat_mads(False)
    self._stalk_up(driving=False)
    self._rx(self._user_brake_msg(False))
    self.assertFalse(self._lateral())
    self.safety.safety_heartbeat_mads(True)
    self._rx(self._stalk_msg(0))
    self.assertFalse(self._steering_accepted())
    self._stalk_up()
    self.assertTrue(self._steering_accepted())


class TestRivianMadsBothBrakeFlagsSafety(TestRivianMadsDisengageOnBrakeSafety):
  """Both brake settings at once: the stricter one applies."""
  BRAKE_PAUSES = True

  def test_raw_brake_flags(self):
    # set_mads_params selects just one option. Exercise both raw bits before mode initialization.
    self.safety.mads_apply_alternative_experience(1024 | 2048 | 4096)
    self._reset_safety_hooks()
    self.test_brake()


class TestRivianMadsLongitudinalSafety(TestRivianMadsSafetyBase):
  SAFETY_PARAM = RivianSafetyFlags.ANGLE_CONTROL | RivianSafetyFlags.LONG_CONTROL
  LONGITUDINAL = True

  TX_MSGS = [[0x100, 0], [0x110, 0], [0x120, 0], [0x321, 2], [0x160, 0], [0x162, 2]]
  RELAY_MALFUNCTION_ADDRS = {0: (0x100, 0x110, 0x120, 0x160), 2: (0x321, 0x162)}
  FWD_BLACKLISTED_ADDRS = {0: [0x321, 0x162], 2: [0x100, 0x110, 0x120, 0x160]}


class TestRivianMadsNeedsTheAngleHarness(TestRivianStockSafety):
  """Stock sunnypilot MADS retains ACC activation, but cannot request steering via the stalk."""
  MADS = True

  def test_no_lateral_only_permission(self):
    values = {"VDM_UserAdasRequest": 1}
    self._rx(self.packer.make_can_msg_safety("VDM_AdasSts", 0, {"VDM_UserAdasRequest": 0}))
    self._rx(self.packer.make_can_msg_safety("VDM_AdasSts", 0, values))
    self.assertFalse(self.safety.get_controls_allowed_lateral())
    self.safety.set_mads_params(False, False, False)
    self._rx(self._pcm_status_msg(True))
    self.assertFalse(self.safety.get_controls_allowed_lateral())
    self._rx(self._pcm_status_msg(False))
    self.assertFalse(self._tx(self._torque_cmd_msg(self.MAX_RATE_UP)))


class TestRivianStagedStalkSafety(unittest.TestCase):
  def setUp(self):
    self.truck = Truck(long_kit=True, alpha_long=True)
    self.safety = self.truck.safety
    self.safety.set_alternative_experience(AE.ENABLE_MADS | AE.RIVIAN_STAGED_STALK | AE.MADS_DISENGAGE_LATERAL_ON_BRAKE)
    self.safety.safety_mads_alternative_experience()
    self.truck.run(10)

  def _stalk(self, request, offset_ns=0):
    self.truck.stalk = request
    self.truck.step(now_ns=self.truck.frame * DT_NS + offset_ns)
    return self.safety.get_controls_allowed_lateral()

  def _tx(self, name, **values):
    if name == "ACM_SteeringControl":
      values.setdefault("ACM_SteeringAngleRequest", 0)
    if name == "ACM_lkaHbaCmd":
      values.setdefault("ACM_lkaStrToqReq", 0)
    addr, dat, bus = self.truck._msg("pt", name, 0, values)
    return self.safety.safety_tx_hook(libsafety_py.make_CANPacket(addr, bus, dat))

  def test_staged_permissions_and_heartbeat(self):
    self.assertFalse(self._stalk(3))
    self.truck.acc = True
    self.assertFalse(self._stalk(3))
    self.safety.safety_heartbeat(True)
    for cycle in range(1000):
      self.assertFalse(self._stalk(3))
      if cycle % 10 == 0:
        self.safety.safety_heartbeat_check()
      self.assertTrue(self.safety.get_controls_allowed())
      self.assertTrue(self._tx("ACM_longitudinalRequest", ACM_AccelerationRequest=.25))
    self.assertTrue(self._tx("ACM_SteeringControl", ACM_EacEnabled=0))
    self.assertFalse(self._tx("ACM_SteeringControl", ACM_EacEnabled=1))
    self.assertFalse(self._tx("ACM_Status", ACM_FeatureStatus=2))
    self.assertFalse(self._tx("ACM_lkaHbaCmd", ACM_lkaStrToqReq=1))
    self.assertFalse(self._tx("ACM_lkaHbaCmd", ACM_lkaActToi=1))

    self.assertTrue(self._stalk(4))
    self.assertEqual(self.safety.get_mads_button_press(), 1)
    self.assertTrue(self._tx("ACM_SteeringControl", ACM_EacEnabled=1))
    self.assertTrue(self._tx("ACM_Status", ACM_FeatureStatus=2))
    self.assertTrue(self._tx("ACM_lkaHbaCmd", ACM_lkaActToi=1, ACM_lkaStrToqReq=1))
    self.assertFalse(self._tx("ACM_SteeringControl", ACM_EacEnabled=1, ACM_SteeringAngleRequest=3))
    self.assertTrue(self._stalk(4))
    self.assertEqual(self.safety.get_mads_button_press(), 0)
    for _ in range(3):
      self.safety.safety_heartbeat_check()
    self.assertFalse(self.safety.get_controls_allowed_lateral())
    self.assertTrue(self.safety.get_controls_allowed())
    self.assertFalse(self._stalk(3))
    self.assertFalse(self._stalk(4))
    self.assertFalse(self._stalk(0))
    self.assertTrue(self._stalk(4))
    self.safety.safety_heartbeat_mads(True)
    self.assertFalse(self._stalk(2))
    self.assertFalse(self._tx("ACM_SteeringControl", ACM_EacEnabled=1))
    self.assertFalse(self._tx("ACM_Status", ACM_FeatureStatus=2))
    self.truck.acc = False
    self.assertFalse(self._stalk(0))
    self.assertFalse(self.safety.get_controls_allowed())

  def test_up_one_grants_including_with_acc(self):
    for cruise in (False, True):
      self.truck.acc = cruise
      self.assertFalse(self._stalk(0))
      self.assertTrue(self._stalk(1))
      self.assertEqual(self.safety.get_mads_button_press(), 1)
      self.assertTrue(self._stalk(1))
      self.assertEqual(self.safety.get_mads_button_press(), 0)
      self.assertTrue(self._tx("ACM_SteeringControl", ACM_EacEnabled=1))
      self.assertEqual(self.safety.get_controls_allowed(), cruise)
      self.assertFalse(self._stalk(2))
      for _ in range(75):
        self.assertFalse(self._stalk(0))

  def test_up_one_requires_three_quarters_of_a_second_after_cancel(self):
    for neutral_frames in (74, 75):
      self.assertFalse(self._stalk(2))
      self.assertFalse(self._stalk(1))
      for _ in range(neutral_frames):
        self.assertFalse(self._stalk(0))
      self.assertEqual(self._stalk(1), neutral_frames == 75)

  def test_unrelated_experience_bit_does_not_change_staged_mode(self):
    for staged in (False, True):
      self.truck.acc = False
      self._stalk(0)
      mode = AE.ENABLE_MADS | 1 | (AE.RIVIAN_STAGED_STALK if staged else 0)
      self.safety.set_alternative_experience(mode)
      self.safety.safety_mads_alternative_experience()
      self.truck.acc = True
      self.assertEqual(self._stalk(0), not staged)
      self.assertTrue(self.safety.get_controls_allowed())

  def test_up_one_release_restores_expired_grant_only_for_a_valid_click(self):
    for frames, drive, granted in ((2, True, True), (99, True, True), (100, True, False), (60, False, False)):
      self.safety.set_controls_allowed_lateral(False)
      self._stalk(0)
      for frame in range(frames):
        self._stalk(1)
        if frame % 10 == 0:
          self.safety.safety_heartbeat_check()
      self.assertEqual(self.safety.get_controls_allowed_lateral(), frames == 2)
      self.truck.gear = 4 if drive else 2
      self.assertEqual(self._stalk(0), granted)
      self.assertEqual(self.safety.get_mads_button_press(), int(granted and frames > 2))

  def test_stalk_rearm_requires_fresh_checked_neutral(self):
    def rx(request, counter, ts):
      addr, dat, bus = self.truck.packers["pt"].make_can_msg(
        "VDM_AdasSts", 0, {"VDM_UserAdasRequest": request, "VDM_AdasStatus_Counter": counter})
      self.safety.set_timer(ts)
      self.assertTrue(self.safety.safety_rx_hook(libsafety_py.make_CANPacket(addr, bus, dat)))
      return self.safety.get_controls_allowed_lateral()

    self.assertFalse(rx(0, 10, 100_000))
    self.assertTrue(rx(1, 11, 110_000))
    for _ in range(3):
      self.safety.safety_heartbeat_check()
    self.assertFalse(rx(1, 12, 160_001))
    self.assertFalse(rx(0, 13, 170_001))

    cases = ((10, 11, 50_001, False), (12, 14, 10_000, False), (15, 1, 10_000, False), (2, 3, 50_000, True))
    for i, (neutral, pressed, gap, granted) in enumerate(cases, start=2):
      self.assertFalse(rx(0, neutral, i * 100_000))
      self.assertEqual(rx(4, pressed, i * 100_000 + gap), granted)

  def test_brake_on_first_detent_does_not_arm_full_press(self):
    self.truck.brake = True
    self.assertFalse(self._stalk(3))
    self.truck.brake = False
    self.assertFalse(self._stalk(4))
    self.assertFalse(self._stalk(0))
    self.assertTrue(self._stalk(4))

  def test_down_two_grant_can_be_refreshed_by_acm_through_500_ms(self):
    for delay, offset, speed in ((5, 0, 20), (49, 0, 20), (50, 0, 2), (50, 1000, 20), (51, 0, 20), (50, 0, 1.99)):
      t = self.truck
      t.acc = False
      t.speed = 20
      self._stalk(0)
      self.assertTrue(self._stalk(4))
      t.speed = speed
      for _ in range(delay - 1):
        self._stalk(0)
      if delay > 5:
        for _ in range(3):
          self.safety.safety_heartbeat_check()
      t.acc = True
      on_time = delay <= 50 and offset == 0
      granted = on_time and speed >= 2
      self.assertEqual(self._stalk(0, offset), granted)
      self.assertEqual(self.safety.get_mads_button_press(), int(granted and delay > 5))
      if on_time and speed < 2:
        self.safety.safety_heartbeat_mads(True)
        t.speed = 2
        t.run(10)
        self.assertTrue(self.safety.get_controls_allowed_lateral())

  def test_down_two_at_acc_hold_waits_for_speed_and_mads_heartbeat(self):
    for interrupt in (None, "upTwo", "brake", "gear", "acc"):
      t = self.truck
      t.acc = True
      t.speed = 0
      t.run(10)
      self.assertFalse(self._stalk(3))
      self.assertFalse(self._stalk(4))
      self.assertFalse(self._tx("ACM_SteeringControl", ACM_EacEnabled=1))
      self.assertFalse(self._stalk(2 if interrupt == "upTwo" else 0))
      t.brake = interrupt == "brake"
      t.gear_request = 2 if interrupt == "gear" else 4
      t.acc = interrupt != "acc"
      self.assertFalse(self._stalk(0))
      t.brake = False
      t.gear_request = 4
      t.acc = True
      t.speed = 2.0
      t.run(10)
      self.assertFalse(self.safety.get_controls_allowed_lateral())
      self.safety.safety_heartbeat_mads(True)
      self.assertEqual(self._stalk(0), interrupt is None)
      self.assertFalse(self._stalk(2))
      self.safety.safety_heartbeat_mads(False)
      self._stalk(0)

  def test_rejected_stalk_does_not_grant_when_held(self):
    for speed, gear, target, brake in ((1.9, 4, 4, False), (20, 2, 4, False), (20, 4, 2, False), (20, 4, 4, True)):
      with self.subTest(speed=speed, gear=gear, target=target, brake=brake):
        t = self.truck
        t.speed, t.gear, t.gear_request, t.brake = speed, gear, target, brake
        t.run(10)
        self.assertFalse(self._stalk(1))
        self.assertFalse(self._stalk(0))
        self.assertFalse(self._stalk(3))
        self.assertFalse(self._stalk(4))
        t.speed, t.gear, t.gear_request, t.brake = 20, 4, 4, False
        t.run(10)
        self.assertFalse(self.safety.get_controls_allowed_lateral())
        self.assertFalse(self._stalk(0))
        self.assertTrue(self._stalk(4))
        self.safety.safety_heartbeat_mads(True)
        self.assertFalse(self._stalk(2))
        self.safety.safety_heartbeat_mads(False)
        self.assertFalse(self._stalk(0))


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
