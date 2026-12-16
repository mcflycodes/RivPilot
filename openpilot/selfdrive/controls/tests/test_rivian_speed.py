import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from opendbc.can.packer import CANPacker
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.lib.rivian_speed import CameraLimit, RivianSpeed


class TestRivianSpeed(unittest.TestCase):
  def setUp(self):
    self.now = 10.
    self.count = 0
    self.packer = CANPacker("rivian_primary_actuator")
    self.cp = SimpleNamespace(brand="rivian", openpilotLongitudinalControl=True, longitudinalActuatorDelay=0.3)
    self.params = {"SpeedLimitMode": 3, "SpeedLimitOffsetType": 2, "SpeedLimitValueOffset": 15, "RivPilotPersonalitySpeedOffset": True}
    self.speed = self.create()
    self.camera = self.speed.camera

  def create(self):
    params = SimpleNamespace(get=lambda key, **kwargs: self.params.get(key), put=self.params.__setitem__)
    with patch.object(messaging, "sub_sock"):
      return RivianSpeed.create(self.cp, params)

  def feed(self, speed, n=23, units=1, bus=1, corrupt=False, status=0, age=0., valid=True, ego=20.):
    for _ in range(n):
      self.now += .1
      event = messaging.new_message("can", 2)
      event.valid = valid
      event.logMonoTime = round((self.now - age - .001) * 1e9)
      values = {"ACM_tsrSpdDisClsMain": speed, "ACM_tsrCmd_Counter": self.count, "ACM_tsrStatus": status}
      self.count = (self.count + 1) % 15
      for frame, (name, signals) in zip(event.can, [("Cluster", {"Cluster_Unit": units}), ("ACM_tsrCmd", values)], strict=True):
        address, data, src = self.packer.make_can_msg(name, bus, signals)
        if corrupt and name == "ACM_tsrCmd":
          data = bytes([data[0] ^ 1]) + data[1:]
        frame.address, frame.dat, frame.src = address, data, src
      self.camera.update([event], self.now, ego)

  def test_first_sign_hold_and_reset(self):
    self.feed(40, 19)
    self.assertEqual(self.speed.cap(30., "standard"), 30.)
    self.feed(40, 5)
    self.assertAlmostEqual(self.camera.limit, 40 * CV.MPH_TO_MS)
    self.assertTrue(self.camera.live)
    self.feed(0)
    self.camera.update([], self.now + 500, 0.)
    self.assertFalse(self.camera.live)
    self.assertAlmostEqual(self.camera.limit, 40 * CV.MPH_TO_MS)
    self.assertEqual(self.create().camera.limit, 0.)

  def test_plausibility(self):
    for units, low, high in [(1, 13, 75), (0, 20, 130)]:
      self.camera = CameraLimit()
      for bad in (1, low - 1, high + 1, 253, 254, 255):
        self.feed(bad, units=units)
        self.assertEqual(self.camera.limit, 0.)
      for raw in (low, high):
        self.feed(raw, units=units)
        self.assertAlmostEqual(self.camera.limit, raw * (CV.MPH_TO_MS if units else CV.KPH_TO_MS))

  def test_large_drop(self):
    self.feed(65)
    self.feed(50, 100)
    self.feed(0, 10)
    self.feed(50)
    self.assertAlmostEqual(self.camera.limit, 65 * CV.MPH_TO_MS)
    self.feed(0)
    self.feed(50)
    self.assertAlmostEqual(self.camera.limit, 50 * CV.MPH_TO_MS)
    self.feed(40)
    self.assertAlmostEqual(self.camera.limit, 40 * CV.MPH_TO_MS)

  def test_separate_sign_or_fault(self):
    self.feed(65)
    self.feed(45)
    self.feed(0)
    self.count = (self.count + 1) % 15
    self.feed(45)
    self.assertAlmostEqual(self.camera.limit, 65 * CV.MPH_TO_MS)
    self.feed(65)
    self.feed(45)
    self.assertAlmostEqual(self.camera.limit, 45 * CV.MPH_TO_MS)

  def test_distance(self):
    self.feed(65)
    self.feed(45)
    self.feed(0, 800, ego=40.)
    self.feed(45)
    self.assertAlmostEqual(self.camera.limit, 65 * CV.MPH_TO_MS)

  def test_faults_never_raise(self):
    rng = random.Random(728)
    self.feed(25)
    for _ in range(100):
      fault = rng.choice([{"age": 1.}, {"valid": False}, {"corrupt": True}, {"status": 1}, {"bus": 0}])
      self.feed(rng.randrange(26, 76), **fault)
      self.assertAlmostEqual(self.camera.limit, 25 * CV.MPH_TO_MS)

  def test_flicker(self):
    self.feed(35)
    for _ in range(4):
      self.feed(55, 15)
      self.feed(65, 10)
    self.assertAlmostEqual(self.camera.limit, 35 * CV.MPH_TO_MS)

  def test_profiles_and_fixed_percentage(self):
    self.feed(50)
    for profile, pct in (("aggressive", 15), ("standard", 8), ("relaxed", 0), ("unknown", 0)):
      expected = 50 * CV.MPH_TO_MS * (1 + pct / 100)
      self.assertAlmostEqual(self.speed.cap(40., profile), expected)
    self.params.update(RivPilotPersonalitySpeedOffset=False, SpeedLimitValueOffset=12)
    speed = self.create()
    speed.camera = self.camera
    self.assertAlmostEqual(speed.cap(40., "relaxed"), 56 * CV.MPH_TO_MS)
    self.params.update(SpeedLimitOffsetType=1)
    speed = self.create()
    speed.camera = self.camera
    self.assertEqual(speed.cap(40., "aggressive"), self.camera.limit)

  def test_information_and_stock(self):
    for mode, longitudinal in ((1, True), (2, True), (3, False)):
      self.cp.openpilotLongitudinalControl = longitudinal
      self.params.update(SpeedLimitMode=mode)
      speed = self.create()
      speed.camera.limit = 10.
      self.assertEqual(speed.cap(35., "standard"), 35.)

  def test_hud_state(self):
    self.feed(55)
    with patch.object(messaging, "drain_sock", return_value=[]), patch("time.monotonic", return_value=self.now):
      self.speed.update(10.)
      live = self.params["RivianCameraLimit"]
      self.assertGreater(live, 0)
      self.feed(0)
      self.speed.update(10.)
      self.assertEqual(self.params["RivianCameraLimit"], -live)

  def test_planner_invariants_and_bypass(self):
    rng = random.Random(45)
    sm = {k: getattr(messaging.new_message(k), k) for k in ("carState", "selfdriveState", "controlsState", "radarState",
                                                             "modelV2", "vehicleParameters")}
    sm["controlsState"].longControlState = "pid"
    sm["carState"].vEgo = 30.
    sm["modelV2"].init("leadsV3", 2)
    sm["modelV2"].action.desiredAcceleration = 1.
    stock, bypass, limited = (LongitudinalPlanner(self.cp, init_v=30.) for _ in range(3))
    for brand, mode in (("toyota", 3), ("rivian", 0)):
      self.cp.brand = brand
      self.params.update(SpeedLimitMode=mode)
      disabled = self.create()
      self.assertIsNone(disabled)
      for _ in range(100):
        sm["carState"].vCruise = rng.uniform(10., 200.)
        stock.update(sm)
        bypass.update(sm, disabled)
        self.assertEqual(stock.output_a_target, bypass.output_a_target)
        self.assertEqual(stock.a_cruise, bypass.a_cruise)
        self.camera.limit = rng.uniform(5.5, 36.)
        with patch.object(self.speed, "cap", wraps=self.speed.cap) as cap:
          limited.update(sm, self.speed)
          cruise, profile = cap.call_args.args
          target = self.speed.cap(cruise, profile)
          self.assertLessEqual(target, min(sm["carState"].vCruise, 145.) * CV.KPH_TO_MS)
          self.assertGreaterEqual(limited.a_cruise, -0.5)

  def test_cruise_ramp(self):
    from openpilot.selfdrive.controls.lib.longitudinal_planner import get_cruise_accel
    self.feed(25)
    accel = 0.
    for _ in range(60):
      previous = accel
      accel = get_cruise_accel(self.speed.cap(35., "relaxed"), 30., previous, previous, .05)
      self.assertGreaterEqual(accel, -.5)
      self.assertLessEqual(previous - accel, .04)
    self.assertEqual(accel, -.5)
