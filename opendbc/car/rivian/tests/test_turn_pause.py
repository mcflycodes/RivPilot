"""RivPilot: the high angle pause (turn_pause.py) on a simulated truck.

The turn below is synthetic. Its shape is the one seen on the road: openpilot steers into a turn that needs more
wheel than the limit, steering drops at the limit, the wheel springs back a few degrees, the driver takes the
wheel through the turn and lets it unwind quickly.
"""
import unittest
from types import SimpleNamespace

from opendbc.car.rivian.ext_controller import MIN_TORQUE_FRAMES, PANDA_MAX_STEP, REENTRY_HOLD_FRAMES, REENTRY_RELAX_FRAMES, REENTRY_STEP
from opendbc.car.rivian.tests.harness_sim import Truck
from opendbc.car.rivian.turn_pause import ENVELOPE_MARGIN, RESUME_ANGLE_DEG, RESUME_FRAMES, RESUME_RATE_DPS, WARN_FREE_FRAMES, TurnPause
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience
from opendbc.sunnypilot.car.rivian.mads import MAX_STEERING_ANGLE

TURN = 0.05      # 1/m, needs far more wheel than the limit at this speed
SPEED = 6.0      # m/s
SPRING_BACK = 1.2  # deg per frame the released wheel unwinds at


class NoPause:
  """The limit as it was: no memory."""
  paused = ramp = warn = False

  def update(self, cs, wanted, max_angle):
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
    steer(truck, WARN_FREE_FRAMES, curvature=0.0)
    into_the_limit(truck)
    self.assertTrue(truck.CC.turn_pause.paused)
    # nobody has had the wheel for a while: the driver is told at once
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

  def test_one_warning_per_pause_after_a_second_hands_off(self):
    # the driver turns the wheel past the limit: nothing to say
    truck = mads_truck()
    truck.driver_torque, truck.hands_on_level = -2.5, 2
    steer(truck, 20)
    truck.angle = -150.0
    steer(truck, 30)
    self.assertTrue(truck.CC.turn_pause.paused)
    self.assertFalse(truck.CC.turn_pause_warn)
    # lets go, and steering is still off: said after a second, not before
    truck.driver_torque, truck.hands_on_level = 0.0, 1
    steer(truck, WARN_FREE_FRAMES - 10)
    self.assertFalse(truck.CC.turn_pause_warn)
    steer(truck, 20)
    self.assertTrue(truck.CC.turn_pause_warn)
    # takes the wheel again: quiet, and it stays quiet for the rest of this pause however the grip comes and goes
    for _ in range(3):
      truck.driver_torque, truck.hands_on_level = -2.5, 2
      steer(truck, 20)
      self.assertFalse(truck.CC.turn_pause_warn)
      truck.driver_torque, truck.hands_on_level = 0.0, 1
      steer(truck, 2 * WARN_FREE_FRAMES)
      self.assertFalse(truck.CC.turn_pause_warn)
    self.assertTrue(truck.CC.turn_pause.paused)

  def test_ending_the_engagement_ends_the_pause(self):
    for how in ("off", "park"):
      truck = mads_truck()
      steer(truck, WARN_FREE_FRAMES, curvature=0.0)
      into_the_limit(truck)
      self.assertTrue(truck.CC.turn_pause.paused and truck.CC.turn_pause_warn)
      # steering is switched off, or the truck leaves Drive, in the middle of the pause
      if how == "off":
        truck.step(lat_active=False, mads_available=True)
      else:
        truck.gear = 1
        steer(truck)
        truck.gear = 4
      self.assertFalse(truck.CC.turn_pause.paused or truck.CC.turn_pause_warn, how)
      # a long time off, wheel straightened by hand meanwhile
      truck.angle = -60.0
      truck.run(3 * RESUME_FRAMES, mads_available=True)
      # the new engagement owes the old pause nothing: steering starts at once, inside the limit as before,
      truck.angle_rate = 0.0
      out = steer(truck, REENTRY_HOLD_FRAMES, curvature=0.0)
      self.assertTrue(all(eac for eac, _, _ in out), how)
      self.assertFalse(truck.CC.turn_pause.paused)
      # but it is still the first steering after a pause: from the wheel, gently
      self.assertAlmostEqual(out[0][1], -60.0, delta=REENTRY_STEP + 0.11)
      steps = [abs(b[1] - a[1]) for a, b in zip(out, out[1:], strict=False)]
      self.assertLessEqual(max(steps), REENTRY_STEP + 0.11)
      self.assertGreater(max(steps), REENTRY_STEP - 0.11)

  def test_no_return_outside_what_the_panda_allows_at_speed(self):
    truck = mads_truck()
    into_the_limit(truck)
    # at speed, the wheel settles inside the pause's own angle but outside what an angle request may be there
    truck.speed = 19.0
    truck.driver_torque, truck.hands_on_level = -2.5, 2
    truck.angle = -42.0
    steer(truck, 100, curvature=0.0)  # the speed estimate catches up
    envelope = truck.CC.erc.angle_envelope(truck.car_state.vEgoRaw)
    self.assertLess(envelope, 42.0)
    self.assertLess(42.0, RESUME_ANGLE_DEG)
    truck.driver_torque, truck.hands_on_level = 0.0, 1
    # every frame goes through the panda: Truck.step raises on one it would refuse
    out = steer(truck, 4 * RESUME_FRAMES, curvature=0.0)
    self.assertFalse(any(eac or trq for eac, _, trq in out))
    self.assertTrue(truck.CC.turn_pause.paused)
    # just inside the envelope is not enough either: the margin
    truck.angle = -(envelope * ENVELOPE_MARGIN + 0.5)
    self.assertFalse(any(eac or trq for eac, _, trq in steer(truck, 2 * RESUME_FRAMES, curvature=0.0)))
    # the wheel straightens: steering returns, and the panda takes every frame of it
    truck.angle = -(envelope * ENVELOPE_MARGIN - 2.0)
    out = steer(truck, RESUME_FRAMES + 200, curvature=0.0)
    first = next(i for i, (eac, _, _) in enumerate(out) if eac)
    self.assertGreaterEqual(first, RESUME_FRAMES - 1)
    self.assertTrue(all(eac for eac, _, _ in out[first:]))
    self.assertFalse(truck.refused)
    self.assertLess(abs(truck.angle), 1.0)

  def test_an_engagement_outside_the_envelope_starts_on_torque(self):
    # no pause involved: the angle channel never starts from a wheel the panda would refuse a request at
    truck = mads_truck()
    truck.speed = 19.0
    truck.angle = -42.0
    truck.run(100, mads_available=True)
    envelope = truck.CC.erc.angle_envelope(truck.car_state.vEgoRaw)
    out = steer(truck, 2 * MIN_TORQUE_FRAMES, curvature=0.008, torque=0.1)
    self.assertFalse(any(eac for eac, _, _ in out))
    self.assertTrue(truck.CC.erc.torque_active)
    # the wheel comes back inside, well past the shortest time on torque: the angle channel takes over, from the
    # wheel, with every frame through the panda
    truck.angle = -(envelope - 1.0)
    out = steer(truck, 100, curvature=0.008, torque=0.1)
    first = next(i for i, (eac, _, _) in enumerate(out) if eac)
    self.assertLessEqual(first, 30)  # the wheel's jump in this test has to leave the EPAS rate window first
    self.assertAlmostEqual(out[first][1], -(envelope - 1.0), delta=0.5)
    self.assertTrue(all(eac for eac, _, _ in out[first:]))
    self.assertTrue(all(abs(angle) < envelope for eac, angle, _ in out if eac))
    self.assertFalse(truck.CC.erc.torque_active or truck.refused)

  def test_engaging_as_the_wheel_crosses_into_the_envelope(self):
    # The wheel is unwinding at speed and comes inside the envelope on the very frame steering starts. The request
    # is rate limited from the angle sent the frame before, which was outside, so the angle channel must not
    # start on this frame. Truck.step raises on a frame the panda would refuse.
    truck = mads_truck()
    truck.speed = 30.0
    truck.run(150, mads_available=True)
    envelope = truck.CC.erc.angle_envelope(truck.car_state.vEgoRaw)
    truck.angle = -(envelope + 1.3)
    truck.run(5, mads_available=True)
    truck.angle = -(envelope - 0.3)
    out = steer(truck, 1, curvature=0.003, torque=0.1)
    self.assertFalse(out[0][0])
    self.assertTrue(truck.CC.erc.torque_active)
    self.assertGreater(abs(truck.CC.erc.apply_angle_last), 0.0)
    # torque has it until the wheel and the last angle sent are both inside; then angle, accepted by the panda
    out = steer(truck, 2 * MIN_TORQUE_FRAMES, curvature=0.003, torque=0.1)
    first = next(i for i, (eac, _, _) in enumerate(out) if eac)
    self.assertGreaterEqual(first, MIN_TORQUE_FRAMES - 2)
    self.assertTrue(all(abs(angle) < envelope for eac, angle, _ in out if eac))
    self.assertFalse(truck.refused)
    # with the wheel inside the frame before as well, steering starts on angle at once
    truck = mads_truck()
    truck.speed = 30.0
    truck.run(150, mads_available=True)
    truck.angle = -(envelope - 0.3)
    truck.run(2, mads_available=True)
    self.assertTrue(steer(truck, 1, curvature=0.003)[0][0])

  def test_brake_and_release_in_a_continuing_turn(self):
    # a brake setting that takes steering away for as long as the pedal is down, in the middle of the turn
    truck = mads_truck()
    into_the_limit(truck)
    self.assertTrue(truck.CC.turn_pause.paused)
    truck.driver_torque, truck.hands_on_level = -2.5, 2
    truck.angle = -140.0
    truck.run(60, mads_available=True)
    self.assertFalse(truck.CC.turn_pause.paused)
    # released with the wheel still past the limit: nothing comes back, and the pause is there again
    out = steer(truck, 30)
    self.assertFalse(any(eac or trq for eac, _, trq in out))
    self.assertTrue(truck.CC.turn_pause.paused)
    # braked again and released inside the limit, turn still wanted, hands off: steering may return as it did
    # before there was a pause, but from the wheel and gently, and at the limit it pauses once more
    truck.run(60, mads_available=True)
    truck.driver_torque, truck.hands_on_level = 0.0, 1
    truck.angle, truck.angle_rate = -70.0, 0.0
    truck.run(3, mads_available=True)
    out = steer(truck, REENTRY_HOLD_FRAMES + 200)
    self.assertTrue(out[0][0])
    self.assertAlmostEqual(out[0][1], -70.0, delta=REENTRY_STEP + 0.11)
    on = [angle for eac, angle, _ in out[:next(i for i, o in enumerate(out) if not o[0])]]
    self.assertLessEqual(max(abs(b - a) for a, b in zip(on, on[1:], strict=False)), REENTRY_STEP + 0.11)
    self.assertEqual(entries(out), 0)
    self.assertTrue(truck.CC.turn_pause.paused)
    self.assertFalse(truck.refused)

  def test_gentle_return_at_speed(self):
    # at speed the jerk limit is the tighter of the two for most of the way: the return never exceeds either
    truck = mads_truck()
    into_the_limit(truck)
    truck.speed = 15.0
    truck.angle = -3.0
    steer(truck, 100, curvature=0.0)
    self.assertFalse(truck.CC.turn_pause.paused)
    out = steer(truck, REENTRY_HOLD_FRAMES + REENTRY_RELAX_FRAMES + 50, curvature=0.012)
    self.assertTrue(all(eac for eac, _, _ in out))
    steps = [abs(b[1] - a[1]) for a, b in zip(out, out[1:], strict=False)]
    self.assertLessEqual(max(steps[:REENTRY_HOLD_FRAMES - 1]), REENTRY_STEP + 0.11)
    self.assertLess(abs(truck.angle), truck.CC.erc.angle_envelope(15.0) + 0.11)
    self.assertGreater(abs(truck.angle), 20.0)
    self.assertFalse(truck.refused)

  def test_an_interrupted_return_stays_gentle(self):
    truck = mads_truck()
    into_the_limit(truck)
    truck.angle = -5.0
    steer(truck, RESUME_FRAMES - 1)
    out = steer(truck, 30)
    self.assertTrue(out[-1][0])
    # steering goes off for a moment a third of a second into the return, and the wheel drifts
    truck.run(5, mads_available=True)
    truck.angle += 3.0
    truck.eac_status = 1
    out = steer(truck, REENTRY_HOLD_FRAMES - 40)
    self.assertTrue(all(eac for eac, _, _ in out))
    steps = [abs(b[1] - a[1]) for a, b in zip(out, out[1:], strict=False)]
    self.assertLessEqual(max(steps), REENTRY_STEP + 0.11)
    # and a driver's hand does not shorten it either
    truck.driver_torque, truck.hands_on_level = 6.0, 2
    steer(truck, 10)
    truck.driver_torque, truck.hands_on_level = 0.0, 1
    self.assertLess(truck.CC.erc.reentry_frames, REENTRY_HOLD_FRAMES)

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
      self.assertFalse(pause.update(self.cs(sign * (MAX_STEERING_ANGLE - 0.1)), True, 500))
      self.assertTrue(pause.update(self.cs(sign * MAX_STEERING_ANGLE), True, 500))
      self.assertTrue(pause.update(self.cs(sign * (MAX_STEERING_ANGLE - 5)), True, 500))

  def test_never_allows_what_the_limit_refuses(self):
    pause = TurnPause()
    for angle in list(range(0, 200, 7)) + list(range(200, -200, -11)) + [0] * 200:
      paused = pause.update(self.cs(angle), True, 500)
      self.assertTrue(paused or abs(angle) < MAX_STEERING_ANGLE)
    self.assertFalse(pause.paused)

  def test_the_envelope_can_only_narrow_the_return(self):
    for max_angle, angle, returns in ((500, 44, True), (500, 46, False), (30, 28, False), (30, 26, True), (0, 0, False)):
      pause = TurnPause()
      pause.update(self.cs(120), True, 500)
      for _ in range(2 * RESUME_FRAMES):
        pause.update(self.cs(angle), True, max_angle)
      self.assertEqual(not pause.paused, returns, (max_angle, angle))

  def test_first_warning_waits_for_a_second_of_no_driver_torque(self):
    pause = TurnPause()
    pause.update(self.cs(80, pressed=True), True, 500)
    for _ in range(WARN_FREE_FRAMES - 1):
      pause.update(self.cs(120), True, 500)
      self.assertFalse(pause.warn)
    pause.update(self.cs(120), True, 500)
    self.assertTrue(pause.warn)
    # hands that were off all along: it is already a second
    pause = TurnPause()
    for _ in range(WARN_FREE_FRAMES):
      pause.update(self.cs(10), True, 500)
    pause.update(self.cs(MAX_STEERING_ANGLE), True, 500)
    self.assertTrue(pause.warn)

  def test_one_warning_per_pause_and_a_fresh_one_for_the_next(self):
    pause = TurnPause()
    for turn in range(2):
      for _ in range(WARN_FREE_FRAMES + 1):
        pause.update(self.cs(120), True, 500)
      self.assertTrue(pause.warn, turn)
      pause.update(self.cs(120, pressed=True), True, 500)
      self.assertFalse(pause.warn)
      for _ in range(3 * WARN_FREE_FRAMES):
        pause.update(self.cs(120), True, 500)
        self.assertFalse(pause.warn)
      for _ in range(RESUME_FRAMES):
        pause.update(self.cs(0), True, 500)
      self.assertFalse(pause.paused)

  def test_driver_turning_past_the_limit_is_not_warned(self):
    pause = TurnPause()
    for angle in range(60, 200, 2):
      pause.update(self.cs(angle, rate=200, pressed=True), True, 500)
      self.assertFalse(pause.warn)
    self.assertTrue(pause.paused)

  def test_a_pause_that_ends_asks_for_a_gentle_start_however_it_ended(self):
    pause = TurnPause()
    pause.update(self.cs(120), True, 500)
    self.assertFalse(pause.ramp)
    seen = [pause.update(self.cs(5), True, 500) for _ in range(RESUME_FRAMES)]
    self.assertEqual(seen, [True] * (RESUME_FRAMES - 1) + [False])
    self.assertTrue(pause.ramp)

    pause = TurnPause()
    pause.update(self.cs(120), True, 500)
    self.assertFalse(pause.update(self.cs(120), False, 500))
    self.assertTrue(pause.ramp)
    self.assertFalse(pause.paused or pause.warn or pause.warned)
    # and with steering not wanted, the wheel going past the limit starts nothing
    self.assertFalse(pause.update(self.cs(200), False, 500))
    self.assertFalse(pause.update(self.cs(60), True, 500))

  def test_no_ramp_without_a_pause(self):
    pause = TurnPause()
    for wanted in (True, False, True):
      pause.update(self.cs(30), wanted, 500)
    self.assertFalse(pause.ramp)

  def test_reset(self):
    pause = TurnPause()
    pause.update(self.cs(120), True, 500)
    self.assertFalse(pause.reset())
    self.assertFalse(pause.paused or pause.warn or pause.ramp)


if __name__ == "__main__":
  unittest.main()
