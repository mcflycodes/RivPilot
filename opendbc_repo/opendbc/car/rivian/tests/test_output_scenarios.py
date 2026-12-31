"""Synthetic scenarios inspired by AdventurePilot e056f4d3a5. No recorded frames."""
import hashlib
import random
import unittest

from opendbc.car.rivian.tests.harness_sim import R1S_VIN, R1T_VIN, Truck


def torque_stream(kit, long, mads):
  truck = Truck(angle=False, long_kit=kit, alpha_long=long, check_safety=False)
  truck.acc = True
  for i in range(600):
    truck.speed = 5 + (i % 300) / 10
    truck.angle = (i % 240) - 120
    truck.driver_torque = (i % 40 - 20) / 10
    truck.brake = 250 <= i < 256
    truck.stalk = 1 if i == 550 else 0
    active = 20 <= i < 500
    truck.toi_fault = 50 <= i < 65
    truck.toi_active = not 135 <= i < 190
    if i >= 530:
      truck.speed = 0
      truck.gear = 2 if i >= 580 else 4
    refused = [truck._msg("pt", "ACM_lkaHbaCmd", 192, {"ACM_lkaActToi": 1})] if i == 90 else []
    result = truck.step(lat_active=active, long_active=active and long, cancel=500 <= i < 510, extra_rx=refused,
                        torque=(i % 200 - 100) / 100, accel=0.2 if active else 0, mads_available=mads)
    yield result.to_bytes()
    for addr, dat, bus in truck.sent:
      yield addr.to_bytes(2, 'big') + bytes([bus, len(dat)]) + dat


class TestOutputScenarios(unittest.TestCase):
  def test_torque_parity(self):
    # Ordered address, bus, length and all payload bytes from unmodified sunnypilot bce48b3348.
    self.assertEqual(len(BASELINE), 8)
    for config, expected in BASELINE.items():
      self.assertEqual(hashlib.sha256(b''.join(torque_stream(*config))).hexdigest(), expected, config)

  def test_standstill(self):
    truck = Truck(long_kit=True, alpha_long=True)
    truck.speed = 0
    truck.engage_acc()
    for gear in (4, 1, 2, 3, 4):
      truck.gear = gear
      truck.step(lat_active=True)
      self.assertEqual(bool(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"]), gear == 4)
    for request in (-0.2, -1., -0.2):
      truck.step(long_active=True, accel=request)
      self.assertAlmostEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], request, delta=0.01)

  def test_standstill_request_changes_and_override(self):
    truck = Truck(long_kit=True, alpha_long=True)
    truck.speed = 0
    truck.engage_acc()
    truck.step(long_active=True, long_state="stopping", accel=-0.2)
    # Neither chatter nor a short burst releases the brake.
    for request in (-0.2, 0., -0.2, 0.1, -0.8, 0., 0.6):
      truck.run(10, long_active=True, long_state="pid", accel=request)
      self.assertAlmostEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], min(request, -0.2), delta=0.01)
    truck.gas = 10
    truck.step(long_active=True, long_state="pid", accel=0.6)
    self.assertEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)

  def test_cancel_and_brake_stop_both_channels(self):
    truck = Truck(long_kit=True, alpha_long=True)
    truck.engage_acc()
    controls = dict(lat_active=True, long_active=True, accel=1., curvature=0.001)
    truck.run(20, **controls)
    for cancel, brake in ((True, False), (False, True), (False, False)):
      truck.brake = brake
      truck.step(cancel=cancel, **controls)
      self.assertEqual(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"], 0)
      self.assertEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)
    truck.acc = False
    truck.step()
    truck.engage_acc()
    truck.step(**controls)
    self.assertGreater(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0)

  def test_torque_dropout(self):
    truck = Truck()
    truck.eac_status = 0
    truck.engage_acc()
    truck.run(60, lat_active=True, torque=0.1)
    truck.toi_active = False
    requests = []
    for _ in range(120):
      truck.step(lat_active=True, torque=0.1)
      requests.append(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"])
    self.assertTrue(all(requests[:25]))
    self.assertGreaterEqual(requests.count(0), 4)
    self.assertTrue(truck.car_state.steerFaultTemporary)
    truck.toi_active = True
    truck.run(10, lat_active=True, torque=0.1)
    self.assertFalse(truck.car_state.steerFaultTemporary)
    self.assertGreater(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"], 0)

  def test_stale_radar_preserves_only_braking(self):
    truck = Truck(long_kit=True, alpha_long=True)
    truck.run(10)
    truck.engage_acc()
    truck.step(long_active=True, accel=.5)
    truck.send_tracks = False
    truck.run(55, long_active=True, accel=.5)
    for request in (.5, -1., -.3, 0.):
      truck.step(long_active=True, accel=request)
      self.assertAlmostEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], min(request, 0.), places=2)
    truck.acc = False
    truck.step()
    truck.stalk = 3
    truck.step()
    self.assertEqual(truck.sent_values("VDM_AdasSts")["VDM_UserAdasRequest"], 0)
    truck.acc = True
    truck.step(long_active=True, accel=-1.)
    self.assertEqual(truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)

  def test_radar_recovery_ramp(self):
    truck = Truck(long_kit=True, alpha_long=True)
    truck.run(10)
    truck.engage_acc()

    def request(accel):
      truck.step(long_active=True, accel=accel)
      return truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"]

    full = request(1.)
    braking = request(-1.)
    truck.send_tracks = False
    truck.run(55, long_active=True, accel=1.)
    self.assertEqual(request(1.), 0.)
    truck.send_tracks = True
    while truck.frame % 5:
      self.assertEqual(request(1.), 0.)
    self.assertLess(request(1.), full * .1)
    self.assertEqual(request(-1.), braking)
    values = [request(1.) for _ in range(100)]
    self.assertEqual(values, sorted(values))
    self.assertAlmostEqual(values[47], full * .5, delta=.05)
    self.assertEqual(values[-1], full)

  def test_random_stalls_and_bursts(self):
    rng = random.Random(157)
    for speed in (2., 5., 10., 20., 30.):
      truck = Truck()
      truck.speed = speed
      truck.run(20)
      truck.engage_acc()
      now = truck.frame * 10_000_000
      for i in range(2000):
        if i % 20 == 0:
          curvature = rng.choice((-1, 1)) * rng.uniform(.04, .1)
        phase = i % 20
        if phase == 0:
          stall = rng.randint(40, 75)
          burst = min(5, stall // 10 - 1)  # only drain frames that could have accumulated at 100 Hz
        gap = stall if phase == 0 else rng.randint(1, 2) if phase <= burst else 10
        now += gap * 1_000_000
        truck.step(lat_active=True, curvature=curvature, now_ns=now)
        self.assertTrue(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])

  def test_random_drives(self):
    for vin in (R1T_VIN, R1S_VIN):
      for long in (False, True):
        rng = random.Random(417)
        truck = Truck(vin=vin, long_kit=long, alpha_long=long)
        truck.engage_acc()
        for i in range(10000):
          if i % 80 == 0:
            accel = rng.uniform(-1.8, 1.6)
            curvature = rng.uniform(-1, 1) * min(0.04, 2.2 / max(truck.speed ** 2, 1))
            torque = rng.uniform(-0.6, 0.6)
          truck.speed = min(35, max(0, truck.speed + accel / 100))
          truck.driver_torque = 2.5 if 300 <= i % 1000 < 350 else 0.
          truck.hands_on_level = 2 if truck.driver_torque else 1
          truck.step(lat_active=True, long_active=long, torque=torque, curvature=curvature, accel=accel)
          self.assertFalse(truck.CC.permission_lost)


BASELINE = {
  (False, False, False): "b19ad04e140de5c96145e33df1faf73dab7a092d7a461d5c647996164cbc79b0",
  (False, False, True): "c22d46192ec70acb6fd4cc8f45bd1013638484a114eba0f4d1e14cb8ea1114d2",
  (False, True, False): "8483f6a7eee679d05fb34dc32d56f2401a6b998e2c3e61df0656b23f23d3175c",
  (False, True, True): "e70bf975bbad92e8aec130c9051bef2642c7aa461d1d213b1575f2dd7a497ba2",
  (True, False, False): "b19ad04e140de5c96145e33df1faf73dab7a092d7a461d5c647996164cbc79b0",
  (True, False, True): "c22d46192ec70acb6fd4cc8f45bd1013638484a114eba0f4d1e14cb8ea1114d2",
  (True, True, False): "8483f6a7eee679d05fb34dc32d56f2401a6b998e2c3e61df0656b23f23d3175c",
  (True, True, True): "e70bf975bbad92e8aec130c9051bef2642c7aa461d1d213b1575f2dd7a497ba2",
}
