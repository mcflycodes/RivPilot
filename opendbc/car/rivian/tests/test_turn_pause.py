"""RivPilot: the high angle pause of the angle channel (turn_pause.py), and the torque that steers through it, on
a simulated truck. Every frame sent goes through the panda's checks: Truck.step raises on one it would refuse.

The turns below are synthetic. Their shape is the one seen on the road: openpilot steers into a turn that needs
more wheel than the limit, the wheel goes far past it and comes back, sometimes in the driver's hands.
"""
import unittest
from types import SimpleNamespace

from opendbc.car.rivian.ext_controller import (HIGH_ANGLE_CAP_FRAC, MIN_TORQUE_FRAMES, PANDA_MAX_STEP, REENTRY_HOLD_FRAMES, REENTRY_RELAX_FRAMES,
                                               REENTRY_STEP, TOI_BLIP_FRAMES, TOI_DROPOUT_FRAMES, TOI_MAX_ANGLE_FRAMES)
from opendbc.car.rivian.harness import HarnessControllerParams as CCP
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

  def update(self, cs, wanted, max_angle, assisted=False):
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


def into_the_limit(truck, torque=0.0, on_frame=None):
  """openpilot steers into the turn on the angle channel, hands off, until that channel stops at the limit.
  Returns what went out on that frame."""
  for frame in range(400):
    out = steer(truck, torque=torque, on_frame=on_frame)[0]
    if not out[0] and frame > 5:
      return out
  raise AssertionError("never reached the limit")


def torque_sent(truck):
  cmd = truck.sent_values("ACM_lkaHbaCmd")
  return int(cmd["ACM_lkaActToi"]), cmd["ACM_lkaStrToqReq"]


def turn(truck, target, rate, frames=0, torque=0.8, **kwargs):
  """The wheel moves to target at rate (deg per frame), then stays for some frames, steering wanted throughout.
  Returns (angle enabled, torque request bit, torque) for each frame."""
  out = []
  while abs(truck.angle - target) > 1e-6 or frames > 0:
    move = max(-rate, min(rate, target - truck.angle))
    frames -= 0 if move else 1
    truck.angle += move
    truck.angle_rate = move * 100
    eac = steer(truck, torque=torque, **kwargs)[0][0]
    out.append((eac, *torque_sent(truck)))
  return out


def releases(out):
  """Lengths of the runs of frames with the torque request low, between frames with it high."""
  bits = "".join(str(bit) for _, bit, _ in out).strip("0")
  return [len(run) for run in bits.split("1") if run]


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

  def test_torque_carries_the_turn_past_the_limit(self):
    for sign in (-1, 1):
      truck = mads_truck()
      warned = []
      watch = dict(on_frame=lambda t, warned=warned: warned.append(t.CC.turn_pause_warn))
      steer(truck, 2 * WARN_FREE_FRAMES, curvature=0.0, **watch)
      # the angle channel is carrying the turn as the wheel reaches the limit: torque takes over on that very
      # frame, from nothing
      eac, _, bit = into_the_limit(truck, torque=0.8, **watch) if sign < 0 else (0, 0, 1)
      if sign > 0:
        steer(truck, 100, curvature=-TURN, torque=-0.8, **watch)
        self.assertGreaterEqual(truck.angle, MAX_STEERING_ANGLE)
        self.assertFalse(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      self.assertEqual((eac, bit), (0, 1))
      self.assertTrue(truck.CC.turn_pause.paused)
      self.assertTrue(truck.CC.erc.torque_active)
      if sign < 0:
        self.assertLessEqual(abs(torque_sent(truck)[1]), CCP.STEER_DELTA_UP)

      # far past the limit, held there, and back to just outside it, nobody touching the wheel
      kwargs = dict(torque=-sign * 1.0, curvature=-sign * TURN, **watch)
      out = turn(truck, sign * 230.0, 1.0, **kwargs) + turn(truck, sign * 230.0, 1.0, frames=400, **kwargs) + turn(truck, sign * 95.0, 1.0, **kwargs)
      # the angle channel rests throughout, the torque request is up throughout but for the releases
      self.assertFalse(any(eac for eac, _, _ in out))
      runs = releases(out)
      self.assertGreaterEqual(len(runs), 6)
      self.assertEqual(set(runs), {TOI_BLIP_FRAMES})
      self.assertTrue(all(torque == 0 for _, bit, torque in out if not bit))
      # a release comes every so often and no sooner
      held = [len(run) for run in "".join(str(bit) for _, bit, _ in out).split("0") if run]
      self.assertEqual(set(held[1:-1]), {TOI_MAX_ANGLE_FRAMES})
      # torque builds at the usual rate, towards the turn, stays inside the high angle cap, and after a release
      # picks up where it left off
      sent = [torque for _, bit, torque in out if bit]
      self.assertLessEqual(max(abs(b - a) for a, b in zip(sent, sent[1:], strict=False)), CCP.STEER_DELTA_UP)
      steer_max = round(float(CCP.STEER_MAX_LOOKUP[1][0]))
      self.assertEqual(max(sign * -torque for torque in sent), round(steer_max * HIGH_ANGLE_CAP_FRAC))
      self.assertGreaterEqual(min(sign * -torque for torque in sent[150:]), 0)
      # the driver is told nothing: openpilot is steering. The cluster shows it
      self.assertFalse(truck.CC.turn_pause_warn)
      self.assertGreater(len(warned), 800)
      self.assertTrue(truck.CC.turn_pause.paused)
      self.assertEqual(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaSymbolState"], 3)
      self.assertEqual(truck.sent_values("ACM_Status", 0)["ACM_FeatureStatus"], 1)  # Acc, not the Hwp of the angle channel
      self.assertFalse(truck.car_state.steerFaultTemporary)

      # the wheel comes back inside the limit: no more releases, still torque, still no angle
      out = turn(truck, sign * 60.0, 1.0, frames=150, **kwargs)
      self.assertFalse(any(eac for eac, _, _ in out))
      self.assertEqual(releases(out[TOI_MAX_ANGLE_FRAMES:]), [])
      self.assertTrue(truck.CC.turn_pause.paused)
      # not on any frame of it all, the handoff at the limit included, was there a warning
      self.assertFalse(any(warned))

  def test_torque_gives_way_to_a_driver_turning_against_it(self):
    for sign in (-1, 1):
      truck = mads_truck()
      kwargs = dict(torque=-sign * 1.0, curvature=-sign * TURN)
      truck.angle = sign * 60.0
      steer(truck, 20, **kwargs)
      full = turn(truck, sign * 150.0, 1.0, frames=200, **kwargs)[-1][2]
      self.assertEqual(abs(full), round(CCP.STEER_MAX_LOOKUP[1][0] * HIGH_ANGLE_CAP_FRAC))
      # with it: nothing changes. Against it: the torque comes down, a long way, and comes back when the hand eases
      # (torque to the left is positive, and so is the driver's)
      truck.driver_torque, truck.hands_on_level = full / abs(full) * 3.0, 2
      self.assertEqual(turn(truck, sign * 150.0, 1.0, frames=80, **kwargs)[-1][2], full)
      truck.driver_torque = -full / abs(full) * 3.0
      against = [torque for _, bit, torque in turn(truck, sign * 150.0, 1.0, frames=80, **kwargs) if bit]
      self.assertLess(abs(against[-1]), abs(full) / 2)
      self.assertLessEqual(max(abs(b - a) for a, b in zip(against, against[1:], strict=False)), CCP.STEER_DELTA_DOWN)
      truck.driver_torque, truck.hands_on_level = 0.0, 1
      self.assertEqual(turn(truck, sign * 150.0, 1.0, frames=200, **kwargs)[-1][2], full)

  def test_every_release_is_whole_when_the_wheel_hovers_at_the_limit(self):
    truck = mads_truck()
    into_the_limit(truck, torque=0.8)
    # past the limit until the first frame of a release, then inside it on the very next frame
    out = []
    truck.angle = -95.0
    while not out or out[-1][1]:
      out += turn(truck, -95.0, 1.0, frames=1)
    self.assertEqual(len(out) - TOI_MAX_ANGLE_FRAMES, 0)  # the count began at the limit, a frame before these
    truck.angle = -88.0
    out += turn(truck, -88.0, 1.0, frames=20)
    self.assertEqual(releases(out), [TOI_BLIP_FRAMES])
    # then back and forth across it, at every phase of the count
    for period in (3, 7, 31, 45, 88, 89, 90, 91, 92, 130):
      for _ in range(6):
        truck.angle = -91.0
        out += turn(truck, -91.0, 1.0, frames=period)
        truck.angle = -89.0
        out += turn(truck, -89.0, 1.0, frames=period % 5 + 1)
    self.assertFalse(any(eac for eac, _, _ in out))
    runs = releases(out)
    self.assertGreater(len(runs), 8)
    self.assertEqual(set(runs), {TOI_BLIP_FRAMES})
    self.assertTrue(all(torque == 0 for _, bit, torque in out if not bit))
    # never two close together: the request is up at least as long as it takes to count to a release
    held = [len(run) for run in "".join(str(bit) for _, bit, _ in out).split("0") if run]
    self.assertGreaterEqual(min(held[1:-1]), TOI_MAX_ANGLE_FRAMES)
    self.assertTrue(truck.CC.turn_pause.paused)

  def test_no_torque_while_stopped_and_a_fresh_start_when_the_truck_moves(self):
    truck = mads_truck()
    into_the_limit(truck, torque=0.8)
    out = turn(truck, -180.0, 1.0, frames=150)
    self.assertGreater(abs(out[-1][2]), 100)
    # the truck stops with the wheel turned, hands off: no torque at all, the angle channel still resting
    truck.speed = 0.0
    warned = []
    watch = dict(on_frame=lambda t: warned.append(t.CC.turn_pause_warn))
    out = turn(truck, -180.0, 1.0, frames=300, **watch)
    self.assertTrue(truck.car_state.standstill)
    self.assertTrue(all((eac, bit, torque) == (0, 0, 0) for eac, bit, torque in out[2:]))
    self.assertTrue(truck.CC.turn_pause.paused)
    self.assertFalse(truck.CC.erc.torque_active)
    # and no chime for it, however long the stop
    self.assertFalse(any(warned))
    self.assertGreaterEqual(len(warned), 300)
    # it moves off, however slowly: torque comes back from nothing at the usual rate, still no angle
    truck.speed = 0.3
    out = turn(truck, -180.0, 1.0, frames=150, **watch)
    self.assertFalse(any(warned))
    first = next(i for i, (_, bit, _) in enumerate(out) if bit)
    self.assertLessEqual(first, 2)
    self.assertLessEqual(abs(out[first][2]), CCP.STEER_DELTA_UP)
    sent = [0] + [torque for _, bit, torque in out[first:] if bit]
    self.assertLessEqual(max(abs(b - a) for a, b in zip(sent, sent[1:], strict=False)), CCP.STEER_DELTA_UP)
    self.assertGreater(abs(sent[-1]), 100)
    self.assertFalse(any(eac for eac, _, _ in out))

  def test_the_driver_steers_with_the_torque_through_the_turn(self):
    truck = mads_truck()
    into_the_limit(truck, torque=0.8)
    # the driver takes the wheel through the turn and lets it unwind fast
    truck.driver_torque, truck.hands_on_level = -2.5, 2
    out = turn(truck, -200.0, 1.5) + turn(truck, -10.0, 2.0)
    self.assertFalse(any(eac for eac, _, _ in out))
    self.assertEqual(set(releases(out)), {TOI_BLIP_FRAMES})
    self.assertFalse(truck.CC.turn_pause_warn)
    # the angle channel stays off while the driver holds the wheel, however long: torque works with the hand
    out = turn(truck, -10.0, 1.0, frames=3 * RESUME_FRAMES, curvature=0.0)
    self.assertFalse(any(eac for eac, _, _ in out))
    self.assertTrue(all(bit for _, bit, _ in out))
    self.assertTrue(truck.CC.turn_pause.paused)

  def test_the_angle_channel_returns_gently_once_the_wheel_has_settled(self):
    truck = mads_truck()
    into_the_limit(truck, torque=0.8)
    turn(truck, -200.0, 1.5)
    turn(truck, -10.0, 2.0, curvature=0.0, torque=0.1)
    truck.angle_rate = 0.0
    # hands off, wheel still and near the angle wanted: after the dwell the angle channel takes over from the
    # torque channel between one frame and the next, from where the wheel is
    out = steer(truck, RESUME_FRAMES + 20, curvature=0.0, torque=0.1)
    first = next(i for i, (eac, _, _) in enumerate(out) if eac)
    self.assertGreaterEqual(first, RESUME_FRAMES - 1)
    self.assertTrue(all(trq for _, _, trq in out[:first]))
    self.assertFalse(any(trq for _, _, trq in out[first:]))
    self.assertFalse(truck.CC.turn_pause.paused)
    self.assertAlmostEqual(out[first][1], -10.0, delta=REENTRY_STEP + 0.11)

    out = out[first:] + steer(truck, REENTRY_HOLD_FRAMES + REENTRY_RELAX_FRAMES + 100, torque=0.8)
    # the turn it is asked for now takes it back to the limit in the end, where torque takes over again
    last = next(i for i, (eac, _, _) in enumerate(out) if not eac)
    self.assertGreater(last, REENTRY_HOLD_FRAMES)
    self.assertTrue(out[last][2])
    self.assertFalse(any(eac for eac, _, _ in out[last:]))
    self.assertTrue(truck.CC.turn_pause.paused)
    out = out[:last]
    steps = [abs(b[1] - a[1]) for a, b in zip(out, out[1:], strict=False)]
    self.assertLessEqual(max(steps[:REENTRY_HOLD_FRAMES - 1]), REENTRY_STEP + 0.11)
    # then it eases up: no step is more than a little larger than the one before
    self.assertLessEqual(max(b - a for a, b in zip(steps, steps[1:], strict=False)), 0.21)
    self.assertLessEqual(max(steps), PANDA_MAX_STEP + 1e-6)

  def test_losing_the_panda_s_permission_mid_turn_releases_the_request(self):
    for acc in (True, False):
      truck = mads_truck()
      into_the_limit(truck, torque=0.8)
      turn(truck, -180.0, 1.0, frames=150)
      self.assertGreater(abs(torque_sent(truck)[1]), 100)
      if not acc:
        truck.acc = False
        steer(truck, 5, torque=0.8)
        self.assertGreater(abs(torque_sent(truck)[1]), 100)
      # the panda takes its permission back and nothing on the bus says so
      truck.safety.set_controls_allowed(False)
      truck.safety.set_controls_allowed_lateral(False)
      sent = []
      for _ in range(300):
        truck.safety.set_controls_allowed(False)
        truck.safety.set_controls_allowed_lateral(False)
        truck.step(lat_active=True, mads_available=True, curvature=TURN, torque=0.8, allow_refused=True)
        sent.append((*torque_sent(truck), bool(truck.refused)))
      # It refuses the request, and the small one sent to find out why. After that nothing more is asked of it:
      # no request is held against a panda that is not passing it on, which is how the EPAS came to fault.
      refused = [i for i, (_, _, no) in enumerate(sent) if no]
      self.assertLessEqual(len(refused), 2, acc)
      self.assertLessEqual(refused[-1], 3)
      self.assertTrue(all(abs(torque) <= 1 for _, torque, _ in sent[1:]))
      self.assertTrue(all((bit, torque) == (0, 0) for bit, torque, _ in sent[refused[-1] + 1:]), acc)
      self.assertFalse(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
      # the engagement is over, and the pause with it
      self.assertFalse(truck.CC.turn_pause.paused or truck.CC.turn_pause_warn)

  def test_an_epas_that_stops_taking_torque_mid_turn_is_noticed(self):
    truck = mads_truck()
    into_the_limit(truck, torque=0.8)
    out = turn(truck, -180.0, 1.0, frames=120)
    self.assertFalse(truck.CC.turn_pause_warn)
    # the EPAS drops the torque overlay with no fault shown, the requests still accepted by the panda
    truck.toi_active = False
    out = turn(truck, -180.0, 1.0, frames=TOI_DROPOUT_FRAMES - 5)
    self.assertFalse(truck.car_state.steerFaultTemporary or truck.CC.turn_pause_warn)
    # first the request is released, to start the overlay again; every release is the short one
    out = turn(truck, -180.0, 1.0, frames=WARN_FREE_FRAMES)
    self.assertGreaterEqual(len(releases(out)), 2)
    self.assertEqual(set(releases(out)), {TOI_BLIP_FRAMES})
    # it has not come back and nobody has the wheel: the driver is told steering is paused, and the truck
    # reports the steering fault that takes steering off
    self.assertTrue(truck.CC.turn_pause_warn)
    self.assertTrue(truck.car_state.steerFaultTemporary)
    # the overlay comes back: both clear
    truck.toi_active = True
    turn(truck, -180.0, 1.0, frames=10)
    self.assertFalse(truck.CC.turn_pause_warn or truck.car_state.steerFaultTemporary)

  def test_a_truck_without_the_harness_keeps_the_limit_as_it_was(self):
    # torque only: no steering at all past the limit with MADS, and back at once inside it. The frames of this
    # path are also pinned to sunnypilot's byte for byte (test_output_scenarios.test_torque_parity).
    truck = Truck(angle=False)
    truck.CP.alternativeExperience = Experience.ENABLE_MADS
    truck.safety.set_mads_params(True, False, False)
    truck.speed = SPEED
    truck.engage_acc()
    for angle, steering in ((-60.0, True), (-89.9, True), (-90.0, False), (-200.0, False), (-89.9, True), (120.0, False), (30.0, True)):
      truck.angle = angle
      truck.run(40, lat_active=True, mads_available=True, torque=0.5)
      self.assertEqual(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"] != 0, steering, angle)

  def test_no_return_into_a_moving_or_held_wheel(self):
    for held, rate, angle in ((True, 0.0, 10.0), (False, RESUME_RATE_DPS + 5, 10.0), (False, 0.0, RESUME_ANGLE_DEG + 2)):
      truck = mads_truck()
      into_the_limit(truck)
      truck.angle, truck.angle_rate = -angle, rate
      truck.driver_torque, truck.hands_on_level = (2.5, 2) if held else (0.0, 1)
      out = steer(truck, 4 * RESUME_FRAMES, curvature=0.0, torque=0.1)
      self.assertFalse(any(eac for eac, _, _ in out), (held, rate, angle))
      self.assertTrue(all(trq for _, _, trq in out))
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

  def test_moving_off_with_no_torque_behind_the_pause_warns_after_a_second(self):
    truck = mads_truck()
    truck.toi_active = False
    truck.angle = -150.0
    truck.speed = 0.0
    warned = []
    steer(truck, 5 * WARN_FREE_FRAMES, on_frame=lambda t: warned.append(t.CC.turn_pause_warn))
    self.assertTrue(truck.CC.turn_pause.paused and truck.car_state.standstill)
    self.assertFalse(any(warned))
    truck.speed = 2.0
    steer(truck, WARN_FREE_FRAMES - 5)
    self.assertFalse(truck.CC.turn_pause_warn)
    steer(truck, 15)
    self.assertTrue(truck.CC.turn_pause_warn)

  def test_no_warning_while_torque_steers(self):
    truck = mads_truck()
    steer(truck, WARN_FREE_FRAMES, curvature=0.0)
    into_the_limit(truck)
    turn(truck, -150.0, 1.0, frames=5 * WARN_FREE_FRAMES)
    self.assertTrue(truck.CC.turn_pause.paused)
    self.assertFalse(truck.CC.turn_pause_warn)

  def test_one_warning_per_pause_with_no_torque_and_no_hands(self):
    # the EPAS is not taking torque at all; the driver turns the wheel past the limit: nothing to say
    truck = mads_truck()
    truck.toi_active = False
    truck.driver_torque, truck.hands_on_level = -2.5, 2
    steer(truck, 20)
    truck.angle = -150.0
    steer(truck, 30)
    self.assertTrue(truck.CC.turn_pause.paused)
    self.assertFalse(truck.CC.turn_pause_warn)
    # lets go, and nothing is steering: said after a second, not before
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
      self.assertTrue(truck.CC.turn_pause.paused and truck.CC.erc.torque_active)
      # steering is switched off, or the truck leaves Drive, in the middle of the pause
      if how == "off":
        truck.step(lat_active=False, mads_available=True)
      else:
        truck.gear = 1
        steer(truck)
        truck.gear = 4
      self.assertFalse(truck.CC.turn_pause.paused or truck.CC.turn_pause_warn, how)
      self.assertEqual(torque_sent(truck), (0, 0))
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
    out = steer(truck, 4 * RESUME_FRAMES, curvature=0.008)
    self.assertFalse(any(eac for eac, _, _ in out))
    self.assertTrue(all(trq for _, _, trq in out))
    self.assertTrue(truck.CC.turn_pause.paused)
    # just inside the envelope is not enough either: the margin
    truck.angle = -(envelope * ENVELOPE_MARGIN + 0.5)
    self.assertFalse(any(eac for eac, _, _ in steer(truck, 2 * RESUME_FRAMES, curvature=0.008)))
    # the wheel straightens: steering returns, and the panda takes every frame of it
    truck.angle = -(envelope * ENVELOPE_MARGIN - 2.0)
    out = steer(truck, RESUME_FRAMES + 200, curvature=0.008)
    first = next(i for i, (eac, _, _) in enumerate(out) if eac)
    self.assertGreaterEqual(first, RESUME_FRAMES - 1)
    self.assertTrue(all(eac for eac, _, _ in out[first:]))
    self.assertFalse(truck.refused)
    self.assertLess(abs(truck.angle), envelope)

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
    self.assertEqual(torque_sent(truck), (0, 0))
    # released with the wheel still past the limit: the angle channel stays off, torque comes back from nothing
    out = steer(truck, 30, torque=0.8)
    self.assertFalse(any(eac for eac, _, _ in out))
    self.assertTrue(all(trq for _, _, trq in out))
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
    self.assertTrue(out[len(on)][2])  # and torque takes over there, on the same frame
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
    steer(truck, RESUME_FRAMES - 1, curvature=0.0)
    out = steer(truck, 30, curvature=0.004)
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

  def test_torque_stays_smooth_when_the_pause_ends_and_the_epas_is_not_ready_for_angle(self):
    # the EPAS is not ready for an angle request when the pause ends: the torque channel carries on, with no step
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
  def cs(angle, rate=0.0, pressed=False, standstill=False):
    return SimpleNamespace(steeringAngleDeg=angle, steeringRateDeg=rate, steeringPressed=pressed, standstill=standstill)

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
    # hands that were off all along: torque still gets its second from the start of the pause
    pause = TurnPause()
    for _ in range(3 * WARN_FREE_FRAMES):
      pause.update(self.cs(10), True, 500)
    for _ in range(WARN_FREE_FRAMES - 1):
      pause.update(self.cs(MAX_STEERING_ANGLE), True, 500)
      self.assertFalse(pause.warn)
    pause.update(self.cs(MAX_STEERING_ANGLE), True, 500)
    self.assertTrue(pause.warn)

  def test_no_warning_while_stopped_and_a_full_second_after_moving_off(self):
    pause = TurnPause()
    for _ in range(WARN_FREE_FRAMES // 2):
      pause.update(self.cs(120), True, 500)
    for _ in range(5 * WARN_FREE_FRAMES):
      pause.update(self.cs(120, standstill=True), True, 500)
      self.assertFalse(pause.warn)
    for _ in range(WARN_FREE_FRAMES - 1):
      pause.update(self.cs(120), True, 500)
      self.assertFalse(pause.warn)
    pause.update(self.cs(120), True, 500)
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

  def test_no_warning_while_the_epas_takes_torque(self):
    pause = TurnPause()
    for _ in range(3 * WARN_FREE_FRAMES):
      pause.update(self.cs(120), True, 500, True)
      self.assertFalse(pause.warn)
    # the torque stops: a second of nobody steering, then the warning; it ends when the torque is back, for good
    for _ in range(WARN_FREE_FRAMES - 1):
      pause.update(self.cs(120), True, 500, False)
      self.assertFalse(pause.warn)
    pause.update(self.cs(120), True, 500, False)
    self.assertTrue(pause.warn)
    pause.update(self.cs(120), True, 500, True)
    self.assertFalse(pause.warn)
    for _ in range(3 * WARN_FREE_FRAMES):
      pause.update(self.cs(120), True, 500, False)
      self.assertFalse(pause.warn)
    self.assertTrue(pause.paused)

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
