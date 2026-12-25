"""What the pinned Panda itself permits while the Rivian host refuses a stock ACC rising edge.

Synthetic inputs through the production car port, CAN packers, card admission, both engagement machines and
the production safety library. No permission is set from here: each one is read back after the library's own
RX, TX, heartbeat and tick entry points ran, in the order the Panda runs them. The firmware around the library
(USB, the heartbeat that stops arriving, the relay) is not part of this.
"""
import unittest

from opendbc.car import structs
from opendbc.car.rivian.harness_controller import create_acm_status, create_angle_steering
from opendbc.car.rivian.tests.harness_sim import R1T_VIN, get_params
from opendbc.car.rivian.values import RivianSafetyFlags
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.parameterized import parameterized
from openpilot.selfdrive.selfdrived.tests.test_mads_ext import Rig
from openpilot.sunnypilot.mads.helpers import set_alternative_experience, set_car_specific_params

# safety.h heartbeat_check_copy and mads.h mads_heartbeat_engaged_check: the check that finds a permission
# unreported for the third time in a row ends it
HEARTBEAT_LIMIT = 3
# host cycles between two of the Panda's 1 Hz checks (panda/board/main.c)
SECOND = 100
NONE = (False, False)

# MADS off, cruise engaging steering with it, and steering engaged only on its own
ENGAGEMENT = [
  ("mads_off", {"enabled": False}),
  ("mads_unified", {"enabled": True, "unified": True}),
  ("mads_separate", {"enabled": True, "unified": False}),
]
# and the two brake settings other than steering through the brake. Without the angle harness the port allows
# only the second, whatever is asked for.
PROFILES = [*ENGAGEMENT, ("mads_pause", {"enabled": True, "mode": 1}), ("mads_disengage", {"enabled": True, "mode": 2})]
# At rest in Drive with no gesture, after a down gesture released or still held, with the brake held, and
# moving with no gesture at all
CASES = ["stopped", "stopped_down", "stopped_down_held", "stopped_brake_held", "moving"]


class Watch:
  """The production safety library as the Truck calls it. Notes what the Panda held at each TX hook call."""
  def __init__(self, lib):
    self.lib = lib
    self.judged = {}

  def __getattr__(self, name):
    return getattr(self.lib, name)

  def set_timer(self, now):
    # the Truck sets the time once, at the start of every cycle
    self.judged = {}
    self.lib.set_timer(now)

  def safety_tx_hook(self, packet):
    held = permissions(self.lib)
    passed = bool(self.lib.safety_tx_hook(packet))
    self.judged[(packet[0].addr, packet[0].bus)] = (held, passed)
    return passed


def permissions(safety):
  return bool(safety.get_controls_allowed()), bool(safety.get_controls_allowed_lateral())


def configuration(safety):
  return (safety.get_current_safety_mode(), safety.get_current_safety_param(), safety.get_current_safety_param_sp(),
          safety.safety_a.setup.alternative_experience, bool(safety.get_enable_mads()), bool(safety.get_disengage_lateral_on_brake()),
          bool(safety.get_pause_lateral_on_brake()))


def reported(safety):
  """The two engagement reports of the last heartbeat, as the Panda holds them."""
  return bool(safety.safety_a.state.heartbeat_engaged), bool(safety.safety_a.state.heartbeat_engaged_mads)


class TestRivianNativeRefusal(unittest.TestCase):
  def rig(self, **kwargs):
    r = Rig(**kwargs)
    r.truck.safety = Watch(r.truck.safety)
    return r

  def granted(self, r):
    """What a stock ACC rising edge gives, with the truck as it is now.

    Controls at any speed, with the brake held at rest too (safety.h pcm_cruise_check). Steering with them
    wherever the Panda runs MADS (mads.h), except with the brake down under the pause setting, or under the
    disengage setting with the angle harness (rivian.h rivian_check_brake_grant)."""
    experience = r.CP.alternativeExperience
    angle = r.CP.safetyConfigs[0].safetyParam & RivianSafetyFlags.ANGLE_CONTROL
    withheld = r.truck.brake and (experience & Experience.MADS_PAUSE_LATERAL_ON_BRAKE or
                                  (angle and experience & Experience.MADS_DISENGAGE_LATERAL_ON_BRAKE))
    return True, bool(experience & Experience.ENABLE_MADS) and not withheld

  def steering_frames(self, t):
    names = ("ACM_lkaHbaCmd", "ACM_Status", "ACM_SteeringControl") if t.CC else ("ACM_lkaHbaCmd",)
    return [(t.packers["pt"].dbc.name_to_msg[name].address, 0) for name in names]

  def assert_refused(self, r, held):
    """The host asked for nothing this cycle. The Panda held `held` as it judged each of those frames, and passed them."""
    t = r.truck
    s = t.safety
    self.assertFalse(r.enabled or r.mads.enabled or r.mads.active)
    self.assertEqual(reported(s), NONE)
    self.assertEqual(permissions(s), held)
    self.assertEqual(t.refused, [])
    for frame in self.steering_frames(t):
      self.assertEqual(s.judged[frame], (held, True), frame)
    lka = t.sent_values("ACM_lkaHbaCmd")
    self.assertEqual((lka["ACM_lkaActToi"], lka["ACM_lkaStrToqReq"]), (0, 0))
    if t.CC:
      self.assertEqual(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"], 0)
      self.assertNotEqual(t.sent_values("ACM_Status")["ACM_FeatureStatus"], 2)
    if r.CP.openpilotLongitudinalControl:
      long = t.sent_values("ACM_longitudinalRequest")
      self.assertEqual((long["ACM_longInterfaceEnable"], long["ACM_AccelerationRequest"]), (0, 0))
    relay = t.sent_values("VDM_AdasSts", 2)
    if relay:
      self.assertNotIn(relay["VDM_UserAdasRequest"], (3, 4))

  def would_pass(self, r):
    """Active steering requests, packed as the port packs them, put to the Panda's TX hook. No permission changes by asking."""
    t = r.truck
    packer = t.packers["pt"]
    torque = packer.make_can_msg("ACM_lkaHbaCmd", 0, {"ACM_lkaHbaCmd_Counter": t.frame % 15, "ACM_lkaStrToqReq": 1, "ACM_lkaActToi": 1})
    requests = [torque]
    if t.CC:
      requests += [create_acm_status(packer, t.frame, 2), create_angle_steering(packer, t.frame, t.angle, True)]
    held = permissions(t.safety)
    passed = [bool(t.safety.lib.safety_tx_hook(libsafety_py.make_CANPacket(addr, bus, bytes(dat)))) for addr, dat, bus in requests]
    self.assertEqual(permissions(t.safety), held)
    return passed

  def stock_acc_rises(self, case, **kwargs):
    """Up to and including the cycle in which the stock ACM reports ACC with no admissible request from the driver."""
    r = self.rig(**kwargs)
    t = r.truck
    if case != "moving":
      t.speed = 0.
    t.brake = case == "stopped_brake_held"
    for _ in range(5):
      r.step()
      self.assert_refused(r, NONE)
    self.assertEqual(str(r.CS_prev.gearShifter), "drive")
    self.assertEqual(r.CS_prev.standstill, case != "moving")
    if case.startswith("stopped_down"):
      t.stalk = 3
      r.step()
      self.assert_refused(r, NONE)
      t.stalk = 4 if case == "stopped_down_held" else 0
    self.assertFalse(t.safety.get_cruise_engaged_prev())
    t.acc = True
    r.step()
    self.assertTrue(t.safety.get_cruise_engaged_prev() and r.CS_prev.cruiseState.enabled)
    return r

  def second(self, r, refused=None):
    """One second of host cycles, then the Panda's 1 Hz heartbeat check and tick. Returns what it held going in."""
    for _ in range(SECOND):
      r.step()
      if refused is not None:
        self.assert_refused(r, refused)
    held = permissions(r.truck.safety)
    r.truck.safety.safety_heartbeat_check()
    r.truck.safety.safety_tick()
    return held

  @parameterized.expand([(angle, kit, enabled, mode) for angle in (True, False) for kit in (False, True)
                         for enabled in (True, False) for mode in range(3)])
  def test_rig_configures_the_panda_as_production_does(self, angle, kit, enabled, mode):
    r = Rig(mode, angle=angle, kit=kit, enabled=enabled)
    s = r.truck.safety
    # card: the alternative experience starts at zero and only the two MADS helpers add to it
    CP, CP_SP = get_params(angle, kit, kit, vin=R1T_VIN, radar=True)
    CP.alternativeExperience = 0
    set_alternative_experience(CP, CP_SP, r.params)
    set_car_specific_params(CP, CP_SP, r.params)
    self.assertEqual(len(CP.safetyConfigs), 1)
    cfg = CP.safetyConfigs[0]
    production = (cfg.safetyModel.raw, cfg.safetyParam, CP_SP.safetyParam, CP.alternativeExperience)
    rig = r.CP.safetyConfigs[0]
    self.assertEqual((rig.safetyModel.raw, rig.safetyParam, r.CP_SP.safetyParam, r.CP.alternativeExperience), production)
    self.assertEqual(cfg.safetyModel.raw, structs.CarParams.SafetyModel.rivian)
    self.assertEqual(cfg.safetyParam, RivianSafetyFlags.ANGLE_CONTROL * angle | RivianSafetyFlags.LONG_CONTROL * kit)

    # what selfdrived compares with pandaStates, and the three settings the Panda takes from it
    flags = (enabled, enabled and (mode == 2 or not angle), enabled and mode == 1 and angle)
    self.assertEqual(flags, tuple(bool(CP.alternativeExperience & flag) for flag in (
      Experience.ENABLE_MADS, Experience.MADS_DISENGAGE_LATERAL_ON_BRAKE, Experience.MADS_PAUSE_LATERAL_ON_BRAKE)))
    self.assertEqual(configuration(s), production + flags)

    # pandad from fingerprinting: the alternative experience and the sunnypilot parameter, then the mode
    self.assertEqual(s.set_safety_hooks(structs.CarParams.SafetyModel.elm327, 1), 0)
    s.safety_alternative_experience(CP.alternativeExperience)
    s.safety_param_sp(CP_SP.safetyParam)
    s.safety_mads_alternative_experience()
    self.assertEqual(s.set_safety_hooks(cfg.safetyModel.raw, cfg.safetyParam), 0)
    self.assertEqual(configuration(s), production + flags)
    self.assertEqual(permissions(s), NONE)

  @parameterized.expand([(case, angle, kit, name, profile) for case in CASES for angle in (True, False) for kit in (False, True)
                         for name, profile in PROFILES])
  def test_panda_grants_while_host_sends_idle(self, case, angle, kit, _, profile):
    r = self.stock_acc_rises(case, angle=angle, kit=kit, **profile)
    t = r.truck
    granted = self.granted(r)
    # the same cycle: the edge arrived, the Panda granted, and it judged the idle frames with the permission held
    self.assert_refused(r, granted)
    self.assertEqual(t.safety.get_heartbeat_engaged_mismatches(), 0)
    for _ in range(10):
      r.step()
      self.assert_refused(r, granted)
    if case != "moving":
      # A brake released without the host reporting steering hands nothing back, and the truck rolls away in
      # the same ACC session. The Panda holds what it gave. The host still asks for nothing.
      for t.brake, t.speed in ((False, 0.), (False, 15.)):
        for _ in range(10):
          r.step()
          self.assert_refused(r, granted)
      self.assertFalse(r.CS_prev.standstill or r.CS_prev.brakePressed)

  @parameterized.expand([(case, angle, name, profile) for case in ("stopped", "moving") for angle in (True, False)
                         for name, profile in ENGAGEMENT])
  def test_idle_output_is_not_the_pandas_refusal(self, case, angle, _, profile):
    # Without a permission the Panda refuses each active request, so the question below can fail.
    r = self.rig(angle=angle, **profile)
    r.step()
    self.assertEqual(permissions(r.truck.safety), NONE)
    self.assertFalse(any(self.would_pass(r)))

    # With the stock ACC edge it would pass each of them. The host sent none.
    r = self.stock_acc_rises(case, angle=angle, **profile)
    self.assert_refused(r, self.granted(r))
    self.assertTrue(all(self.would_pass(r)))

  @parameterized.expand([(case, name, profile) for case in ("stopped", "moving") for name, profile in ENGAGEMENT])
  def test_unreported_permission_expires_and_stays_gone(self, case, _, profile):
    r = self.stock_acc_rises(case, **profile)
    t = r.truck
    s = t.safety
    granted = held = self.granted(r)
    for check in range(1, 2 * HEARTBEAT_LIMIT + 1):
      # ACC stays on and the host stays out for the whole second
      self.second(r, held)
      self.assertTrue(s.get_cruise_engaged_prev() and r.CS_prev.cruiseState.enabled)
      self.assertFalse(s.safety_a.state.safety_rx_checks_invalid)
      if check < HEARTBEAT_LIMIT:
        self.assertEqual((permissions(s), s.get_heartbeat_engaged_mismatches()), (granted, check))
      else:
        # ended by the third check, and no later report of the same ACC session brings either back
        held = NONE
        self.assertEqual((permissions(s), s.get_heartbeat_engaged_mismatches()), (NONE, HEARTBEAT_LIMIT if check == HEARTBEAT_LIMIT else 0))
    self.assertFalse(any(self.would_pass(r)))

    # Only another rising edge is a new permission. The host refuses that one as well.
    t.acc = False
    r.step()
    self.assert_refused(r, NONE)
    t.acc = True
    r.step()
    self.assert_refused(r, granted)

  @parameterized.expand(ENGAGEMENT)
  def test_reported_permission_is_kept(self, name, profile):
    r = self.rig(**profile)
    t = r.truck
    s = t.safety
    r.cruise()
    granted = self.granted(r)
    self.assertTrue(r.enabled)
    self.assertEqual(permissions(s), granted)
    for check in range(1, 2 * HEARTBEAT_LIMIT + 1):
      held = self.second(r)
      self.assertEqual(reported(s), (True, profile.get("unified", False)))
      self.assertEqual((r.enabled, r.mads.enabled), reported(s))
      # each report keeps its own permission: steering not reported engaged goes the way it does above
      lateral = granted[1] and (r.mads.enabled or check < HEARTBEAT_LIMIT)
      self.assertEqual((permissions(s), s.get_heartbeat_engaged_mismatches()), ((True, lateral), 0))
      self.assertTrue(s.get_cruise_engaged_prev())
      self.assertFalse(s.safety_a.state.safety_rx_checks_invalid)
      steering = r.mads.active if granted[1] else r.enabled
      self.assertEqual(t.sent_values("ACM_SteeringControl")["ACM_EacEnabled"], steering)
      self.assertEqual(t.sent_values("ACM_Status")["ACM_FeatureStatus"] == 2, steering)
      for frame in self.steering_frames(t):
        self.assertEqual(s.judged[frame], (held, True), frame)
    self.assertEqual(steering, name != "mads_separate")


if __name__ == "__main__":
  unittest.main()
