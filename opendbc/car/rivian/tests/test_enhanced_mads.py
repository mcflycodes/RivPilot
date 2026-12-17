"""Synthetic AdventurePilot enhanced-MADS scenarios using sunnypilot's existing flags."""
import unittest

from opendbc.car.rivian.tests.harness_sim import Truck
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience


class TestEnhancedMads(unittest.TestCase):
  def setUp(self):
    self.t = Truck()
    self.t.CP.alternativeExperience = Experience.ENABLE_MADS
    self.t.safety.set_mads_params(True, False, False)
    self.t.run(20)

  def stalk(self, *requests):
    result = []
    for request in requests:
      self.t.stalk = request
      self.t.step(mads_available=True)
      result.append([b.pressed for b in self.t.car_state.buttonEvents if b.type == "lkas"])
    return result

  def test_detents_and_hold(self):
    self.assertEqual(self.stalk(1, 1, 1, 0, 1, 0), [[], [], [], [True], [], [True]])
    self.assertEqual(self.stalk(1, 2, 1, 0, 3, 4, 0), [[]] * 7)

  def test_batched_frames_and_missing_release(self):
    grant = self.t.CS.grant
    cs = self.t.car_state

    def batch(*requests, gap=0):
      messages = [{"VDM_UserAdasRequest": request, "VDM_AdasStatus_Counter": (grant.counter + gap + i + 1) % 15}
                  for i, request in enumerate(requests)]
      return [b.type for b in grant.update(cs, messages, grant.last_time + 10_000_000, False, False)]

    self.assertEqual(batch(1, 1, 2, 1, 0), ["cancel"])
    self.assertEqual(batch(1), [])
    self.assertEqual(batch(), [])
    self.assertEqual(batch(0, gap=1), [])
    self.assertFalse(grant.granted)
    self.assertEqual(batch(1, 0), ["lkas"])
    grant.session = True
    self.assertEqual(batch(1, 2, 1, 0, gap=1), ["cancel"])
    self.assertFalse(grant.granted)
    grant.session = False
    self.assertEqual(batch(1, 0), [])
    for _ in range(74):
      self.assertEqual(batch(0), [])
    self.assertEqual(batch(1, 0), ["lkas"])

  def test_neutral_requires_continuous_frames_and_recovers(self):
    for gap in (1, 15, 90):
      self.t.acc = True
      self.stalk(0, 1)
      self.t.acc = False
      self.stalk(*([0] * 70))
      self.t.frame += gap
      self.stalk(*([0] * 10))
      self.assertEqual(self.stalk(1, 0), [[], []])
      self.stalk(*([0] * 74))
      self.assertEqual(self.stalk(1, 0), [[], [True]])

  def test_held_light_press_cannot_outlive_permission(self):
    self.assertFalse(any(self.stalk(*([1] * 105), 0)))
    self.assertFalse(self.t.CS.grant.granted)

  def test_acc_cancel_never_toggles(self):
    for mode in (0, Experience.MADS_DISENGAGE_LATERAL_ON_BRAKE, Experience.MADS_PAUSE_LATERAL_ON_BRAKE):
      self.t.CP.alternativeExperience = Experience.ENABLE_MADS | mode
      self.t.acc = True
      self.assertEqual(self.stalk(0, 1), [[], []])
      self.t.acc = False
      self.assertEqual(self.stalk(1, 1, 0), [[], [], []])

  def test_shift_requires_neutral(self):
    for attr, value in (("gear_request", 2), ("gear", 2), ("speed", 0.)):
      old = getattr(self.t, attr)
      setattr(self.t, attr, value)
      self.assertEqual(self.stalk(1, 1), [[], []])
      setattr(self.t, attr, old)
      self.assertEqual(self.stalk(1, 1, 0), [[], [], []])

  def test_duplicate_gap_and_relay(self):
    t = self.t
    # Injecting our own TX on the camera bus trips the Panda relay check. Isolate the host decoder.
    t.safety = None
    physical = t.bus_frames
    for bus in (2, 192):
      t.bus_frames = lambda: [msg for msg in physical() if msg[0] != 0x162]
      for request in (0, 1, 1, 0):
        msg = t._msg("pt", "VDM_AdasSts", bus, {"VDM_UserAdasRequest": request})
        t.step(extra_rx=[msg], mads_available=True)
        self.assertFalse(t.car_state.buttonEvents)
    t.bus_frames = physical
    self.assertEqual(self.stalk(1, 1, 0), [[], [], []])
    self.stalk(1)
    t.frame += 15
    self.assertEqual(self.stalk(0), [[]])
    t.frame -= 1
    self.assertEqual(self.stalk(1, 1, 0), [[], [], []])

  def test_refusal_blocks_until_new_edge(self):
    t = self.t
    self.stalk(1, 0)
    t.run(10, enabled=False, lat_active=True, mads_available=True)
    self.assertTrue(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    t.echo = [msg for msg in t.sent if msg[0] == 0x110]
    self.assertEqual(self.stalk(1, 0), [[False], []])
    t.step(enabled=False, lat_active=True, mads_available=True)
    self.assertFalse(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    self.assertEqual(self.stalk(1, 0), [[], []])
    self.stalk(*([0] * 74))
    self.assertEqual(self.stalk(1, 0), [[], [True]])
