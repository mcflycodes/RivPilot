"""RivPilot: the high angle pause (turn_pause.py) on a simulated truck.

The turn below is synthetic. Its shape is the one seen on the road: openpilot steers into a turn that needs more
wheel than the limit, steering drops at the limit, the wheel springs back a few degrees, the driver takes the
wheel through the turn and lets it unwind quickly.
"""
import unittest
from types import SimpleNamespace

from opendbc.car.rivian.ext_controller import PANDA_MAX_STEP, REENTRY_HOLD_FRAMES, REENTRY_RELAX_FRAMES, REENTRY_STEP
from opendbc.car.rivian.tests.harness_sim import Truck
from opendbc.car.rivian.turn_pause import RESUME_ANGLE_DEG, RESUME_FRAMES, RESUME_RATE_DPS, WARN_FREE_FRAMES, TurnPause
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience
from opendbc.sunnypilot.car.rivian.mads import MAX_STEERING_ANGLE

TURN = 0.05      # 1/m, needs far more wheel than the limit at this speed
SPEED = 6.0      # m/s
SPRING_BACK = 1.2  # deg per frame the released wheel unwinds at


class NoPause:
  """The limit as it was: no memory."""
  paused = resumed = warn = False

  def update(self, cs, wanted):
    return False

  def reset(self):
    return False


def mads_truck(pause=True):
  truck = Truck()
  truck.CP.alternativeExperience = Experience.ENABLE_MADS
  truck.safety.set_mads_params(True, False, False)
  truck.speed = SPEED
  if not pause:
    truck.CC.turn_pause = NoPause()
  truck.run(20, mads_available=True)
  truck.acc = True
  truck.step(mads_available=True)
  return truck


def steer(truck, frames=1, curvature=TURN, torque=0.0, on_frame=None):
  """Steering wanted for some frames. Returns what went out each frame: (angle enabled, angle request, torque request bit)."""
  out = []
  for _ in range(frames):
    truck.step(lat_active=True, mads_available=True, curvature=curvature, torque=torque)
    cmd = truck.sent_values("ACM_SteeringControl")
    out.append((int(cmd["ACM_EacEnabled"]), cmd["ACM_SteeringAngleRequest"], int(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"])))
    if on_frame is not None:
      on_frame(truck)
  return out


def into_the_limit(truck):
  """openpilot steers into the turn, hands off, until steering drops. Returns the frames it took."""
  for frame in range(400):
    if not steer(truck)[0][0] and frame > 5:
      return frame
  raise AssertionError("never reached the limit")


def spring_back(truck):
  truck.angle += SPRING_BACK if truck.angle < 0 else -SPRING_BACK
  truck.angle_rate = SPRING_BACK * 100


def entries(out):
  return sum(1 for prev, cur in zip(out, out[1:], strict=False) if (cur[0] or cur[2]) and not (prev[0] or prev[2]))


class TestTurnPauseOnTheTruck(unittest.TestCase):
  def test_the_limit_alone_drops_out_and_snaps_back(self):
    # what is being fixed, reproduced with the pause taken out
    truck = mads_truck(pause=False)
    into_the_limit(truck)
    self.assertGreaterEqual(abs(truck.angle), MAX_STEERING_ANGLE)
    out = steer(truck, 300, on_frame=lambda t: spring_back(t) if t.eac_status != 2 else None)
    self.assertGreaterEqual(entries(out), 3)
    # and each return throws the request from where the wheel is back towards the limit
    jumps = [abs(b[1] - a[1]) for a, b in zip(out, out[1:], strict=False) if b[0] and not a[0]]
    self.assertGreater(min(jumps), 1.0)

  def test_one_pause_for_the_whole_turn(self):
    truck = mads_truck()
    into_the_limit(truck)
    self.assertTrue(truck.CC.turn_pause.paused)
    # nobody has the wheel: the driver is told at once
    self.assertTrue(truck.CC.turn_pause_warn)

    # the wheel springs back inside the limit, hands off
    out = steer(truck, 12, on_frame=spring_back)
    self.assertLess(abs(truck.angle), MAX_STEERING_ANGLE)
    # the driver takes it through the turn, far past the limit, and lets it unwind fast
    truck.driver_torque, truck.hands_on_level = -2.5, 2
    for target, rate in ((-200.0, -1.5), (-10.0, 2.0)):
      while (truck.angle > target) if rate < 0 else (truck.angle < target):
        truck.angle += rate
        truck.angle_rate = rate * 100
        out += steer(truck)
    self.assertFalse(truck.CC.turn_pause_warn)
    self.assertEqual(entries([(0, 0, 0)] + out), 0)
    self.assertTrue(all(not eac and not trq for eac, _, trq in out))
    self.assertEqual(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaSymbolState"], 0)
    self.assertEqual(truck.sent_values("ACM_Status", 0)["ACM_FeatureStatus"], 1)  # the ACC mirror, not Hwp

    # still off while the driver holds the wheel, however long
    truck.angle_rate = 0.0
    self.assertFalse(any(eac or trq for eac, _, trq in steer(truck, 3 * RESUME_FRAMES)))

    # hands off, wheel still: steering returns after the dwell, from where the wheel is, and gently
    truck.driver_torque, truck.hands_on_level = 0.0, 1
    wheel = truck.angle
    out = steer(truck, RESUME_FRAMES + 20)
    first = next(i for i, (eac, _, trq) in enumerate(out) if eac or trq)
    self.assertGreaterEqual(first, RESUME_FRAMES - 1)
    self.assertFalse(truck.CC.turn_pause.paused)
    self.assertEqual(out[first][0], 1)  # on the angle channel: nobody is holding the wheel
    self.assertAlmostEqual(out[first][1], wheel, delta=REENTRY_STEP + 0.11)

    out = out[first:] + steer(truck, REENTRY_HOLD_FRAMES + REENTRY_RELAX_FRAMES + 100)
    # the turn it is still asked for takes it back to the limit in the end, where it pauses again, once
    last = next(i for i, (eac, _, _) in enumerate(out) if not eac)
    self.assertGreater(last, REENTRY_HOLD_FRAMES)
    self.assertFalse(any(eac or trq for eac, _, trq in out[last:]))
    self.assertTrue(truck.CC.turn_pause.paused)
    out = out[:last]
    steps = [abs(b[1] - a[1]) for a, b in zip(out, out[1:], strict=False)]
    self.assertLessEqual(max(steps[:REENTRY_HOLD_FRAMES - 1]), REENTRY_STEP + 0.11)
    # then it eases up: no step is more than a little larger than the one before
    self.assertLessEqual(max(b - a for a, b in zip(steps, steps[1:], strict=False)), 0.21)
    self.assertLessEqual(max(steps), PANDA_MAX_STEP + 1e-6)

  def test_no_return_into_a_moving_or_held_wheel(self):
    for held, rate, angle in ((True, 0.0, 10.0), (False, RESUME_RATE_DPS + 5, 10.0), (False, 0.0, RESUME_ANGLE_DEG + 2)):
      truck = mads_truck()
      into_the_limit(truck)
      truck.angle, truck.angle_rate = -angle, rate
      truck.driver_torque, truck.hands_on_level = (2.5, 2) if held else (0.0, 1)
      out = steer(truck, 4 * RESUME_FRAMES)
      self.assertFalse(any(eac or trq for eac, _, trq in out), (held, rate, angle))
      self.assertTrue(truck.CC.turn_pause.paused)

  def test_an_interrupted_dwell_starts_again(self):
    truck = mads_truck()
    into_the_limit(truck)
    truck.angle = -10.0
    steer(truck, RESUME_FRAMES - 5, curvature=0.0)
    truck.angle_rate = RESUME_RATE_DPS + 20
    steer(truck, 1, curvature=0.0)
    truck.angle_rate = 0.0
    self.assertFalse(any(eac for eac, _, _ in steer(truck, RESUME_FRAMES - 5, curvature=0.0)))
    self.assertTrue(any(eac for eac, _, _ in steer(truck, 10, curvature=0.0)))

  def test_driver_who_lets_go_is_told_it_is_still_off(self):
    truck = mads_truck()
    into_the_limit(truck)
    truck.driver_torque, truck.hands_on_level = -2.5, 2
    truck.angle = -150.0
    steer(truck, 30)
    self.assertFalse(truck.CC.turn_pause_warn)
    truck.driver_torque, truck.hands_on_level = 0.0, 1
    steer(truck, WARN_FREE_FRAMES - 10)
    self.assertFalse(truck.CC.turn_pause_warn)
    steer(truck, 20)
    self.assertTrue(truck.CC.turn_pause_warn)
    # not when steering is not wanted anyway
    truck.step(lat_active=False, mads_available=True)
    self.assertFalse(truck.CC.turn_pause_warn)

  def test_below_the_limit_nothing_changes(self):
    # the same drive with and without the pause, driver overrides included: every frame sent is identical
    trucks = [mads_truck(pause=True), mads_truck(pause=False)]
    for i in range(1500):
      sent = []
      for truck in trucks:
        truck.driver_torque = 2.5 if 300 <= i % 500 < 350 else 0.0
        truck.hands_on_level = 2 if truck.driver_torque else 1
        # trucks share the panda: check the frames of the first, compare the second to them
        truck.safety = truck.safety if truck is trucks[0] else None
        truck.step(lat_active=i % 700 > 20, mads_available=True, torque=0.2,
                   curvature=0.012 * (1 if (i // 250) % 2 else -1))
        sent.append(truck.sent)
        self.assertLess(abs(truck.angle), MAX_STEERING_ANGLE)
      self.assertEqual(sent[0], sent[1], i)
    self.assertFalse(trucks[0].CC.turn_pause.paused)
    self.assertGreater(max(abs(t.angle) for t in trucks), 30)

  def test_without_mads_there_is_no_limit_and_no_pause(self):
    truck = Truck()
    truck.speed = 3.0
    truck.engage_acc()
    truck.run(300, lat_active=True, curvature=TURN)
    self.assertGreater(abs(truck.angle), MAX_STEERING_ANGLE + 50)
    self.assertEqual(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"], 1)
    self.assertFalse(truck.CC.turn_pause.paused)
    self.assertFalse(truck.CC.turn_pause_warn)

  def test_return_on_torque_starts_from_zero(self):
    # the EPAS is not ready for an angle request when steering returns: the torque channel takes it, from nothing
    truck = mads_truck()
    into_the_limit(truck)
    truck.angle = -5.0
    truck.epas_follows = False
    truck.eac_status = 0
    out = []
    for _ in range(RESUME_FRAMES + 30):
      steer(truck, torque=0.5, curvature=0.0)
      out.append(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"])
    active = [t for t in out if t != 0]
    self.assertTrue(active)
    self.assertLessEqual(abs(active[0]), 3)
    self.assertLessEqual(max(abs(b - a) for a, b in zip(out, out[1:], strict=False)), 3)


class TestTurnPause(unittest.TestCase):
  @staticmethod
  def cs(angle, rate=0.0, pressed=False):
    return SimpleNamespace(steeringAngleDeg=angle, steeringRateDeg=rate, steeringPressed=pressed)

  def test_trips_at_the_limit_either_way(self):
    for sign in (1, -1):
      pause = TurnPause()
      self.assertFalse(pause.update(self.cs(sign * (MAX_STEERING_ANGLE - 0.1)), True))
      self.assertTrue(pause.update(self.cs(sign * MAX_STEERING_ANGLE), True))
      self.assertTrue(pause.update(self.cs(sign * (MAX_STEERING_ANGLE - 5)), True))

  def test_never_allows_what_the_limit_refuses(self):
    pause = TurnPause()
    for angle in list(range(0, 200, 7)) + list(range(200, -200, -11)) + [0] * 200:
      paused = pause.update(self.cs(angle), True)
      self.assertTrue(paused or abs(angle) < MAX_STEERING_ANGLE)
    self.assertFalse(pause.paused)

  def test_warns_at_once_when_nobody_holds_the_wheel_at_the_limit(self):
    # a hand that brushed the wheel a moment earlier does not delay it
    pause = TurnPause()
    pause.update(self.cs(80, pressed=True), True)
    pause.update(self.cs(85), True)
    self.assertFalse(pause.warn)
    pause.update(self.cs(MAX_STEERING_ANGLE), True)
    self.assertTrue(pause.warn)
    # the driver takes it: quiet until it has been let go for a while
    pause.update(self.cs(120, pressed=True), True)
    self.assertFalse(pause.warn)
    for _ in range(WARN_FREE_FRAMES - 1):
      pause.update(self.cs(120), True)
      self.assertFalse(pause.warn)
    pause.update(self.cs(120), True)
    self.assertTrue(pause.warn)

  def test_driver_turning_past_the_limit_is_not_warned(self):
    pause = TurnPause()
    for angle in range(60, 200, 2):
      pause.update(self.cs(angle, rate=200, pressed=True), True)
      self.assertFalse(pause.warn)
    self.assertTrue(pause.paused)

  def test_resumes_once_and_says_so_for_one_frame(self):
    pause = TurnPause()
    pause.update(self.cs(120), True)
    seen = [(pause.update(self.cs(5), True), pause.resumed) for _ in range(RESUME_FRAMES + 5)]
    self.assertEqual(seen[RESUME_FRAMES - 2], (True, False))
    self.assertEqual(seen[RESUME_FRAMES - 1], (False, True))
    self.assertEqual(seen[RESUME_FRAMES], (False, False))

  def test_reset(self):
    pause = TurnPause()
    pause.update(self.cs(120), True)
    self.assertFalse(pause.reset())
    self.assertFalse(pause.paused or pause.warn or pause.resumed)


if __name__ == "__main__":
  unittest.main()
