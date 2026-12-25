"""Interactions between brake pauses, stopped steering releases and cruise refusals."""
import math
from types import SimpleNamespace
from unittest.mock import patch

from opendbc.car.rivian.stalk import STALK_MIN_REQUEST_SPEED
from opendbc.car.rivian.tests.harness_sim import DT_NS
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience
from openpilot.common.parameterized import parameterized
from openpilot.selfdrive.car.rivian_admission import CONTROL_AGE_NS, RivianAdmission, RivianControlSession, eligible_for_entry
from openpilot.selfdrive.car.rivian_steering import STEERING_OFF
from openpilot.selfdrive.selfdrived.tests.test_mads_ext import Rig, SP
from openpilot.selfdrive.selfdrived.tests.test_rivian_stopped_steering import LowSpeedLoop, OFF, steering


def button(r, kind):
  return any(b.type == kind for b in r.sd.CS_prev.buttonEvents)


class TestJointRestart(LowSpeedLoop):
  def test_strict_entry(self):
    r = Rig()
    floor = STALK_MIN_REQUEST_SPEED
    above = math.nextafter(floor, math.inf)
    cs = SimpleNamespace(canValid=True, canTimeout=False, gearShifter=r.CS_prev.gearShifter, standstill=False)
    for cs.vEgo, cs.vEgoRaw in ((floor, above), (above, floor), (above, above)):
      self.assertEqual(eligible_for_entry(cs, r.CP), min(cs.vEgo, cs.vEgoRaw) == above)

  @parameterized.expand(["steering", "cruise", "hold", "one_stop"])
  def test_stopped_pause(self, phase):
    r, t = self.start(True, mode=1)
    r.engage(phase != "steering")
    if phase == "hold":
      r.controls.sm["longitudinalPlan"].shouldStop = True
      t.speed = 0.
      for _ in range(6):
        r.cycle()
      self.assertTrue(steering(t)[0])
      self.assertLess(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
    t.brake = True
    for _ in range(4):
      r.cycle()
      r.check_paused()
      if t.acc:
        self.assertTrue(r.card.CC_prev.cruiseControl.cancel)
        self.assertEqual(t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 1)
    t.acc = False
    for t.speed in ([0., *([15.] * 20)] if phase == "one_stop" else [0.] * 100):
      r.cycle()
      r.check_paused()
      self.assertTrue(r.card.admission.pause_stopped)
      self.assertFalse(button(r, STEERING_OFF) or button(r, "cancel"))
    t.brake = False
    r.cycle()
    r.check_off()
    self.assertTrue(button(r, "cancel"))
    self.assertTrue(r.sd.events_sp.has(SP.manualSteeringRequired))
    self.assertEqual(r.messages["selfdriveState"].selfdriveState.alertText1, "RivPilot Off")
    for t.speed in (.3, 1., 5., 15., 15.):
      r.cycle()
      r.check_off()
      self.assertFalse(button(r, STEERING_OFF) or r.sd.events_sp.has(SP.manualSteeringRequired))
    self.assertIsNone(r.card.admission.cancel_time)

  @parameterized.expand([(kit, cruise) for kit in (False, True) for cruise in (False, True)])
  def test_first_gesture_between_reports(self, kit, cruise):
    r = Rig(1, kit=kit)
    t = r.truck
    r.tap()
    for _ in range(6):
      r.step()
    t.brake = True
    for t.speed in (15., 0., 0., 0.):
      r.step()
      self.assertTrue(r.mads.brake_pause)
    t.brake = False
    for t.speed in (0., .3, 1., *([15.] * 8)):
      r.step(allowed=False)
      self.assertFalse(r.enabled or r.mads.enabled)
      self.assertEqual(steering(t), OFF)
    t.stalk = 3 if cruise else 1
    r.step(fresh=False)
    t.stalk, t.acc = 0, cruise
    r.step(fresh=False)
    self.assertFalse(r.sm["pandaStates"][0].controlsAllowedLateral)
    self.assertEqual((r.enabled, r.mads.active), (cruise, True))
    for _ in range(5):
      r.step()
      self.assertTrue(r.sm["pandaStates"][0].controlsAllowedLateral)
    self.assertTrue(steering(t)[0])
    self.assertEqual(r.admission.long.active, cruise)

  @parameterized.expand([False, True])
  def test_keep_steering_interrupted_under_brake(self, cruise):
    r, t = self.start(True)
    r.engage(cruise)
    t.brake, t.acc, t.speed = True, False, 0.
    for _ in range(5):
      r.cycle()
      r.check_steering_only()
    t.angle = 100.
    r.cycle()
    self.assertTrue(t.CC.turn_pause.paused)
    t.angle = 0.
    for i in range(6):
      r.cycle()
      if i == 0:
        self.assertTrue(button(r, STEERING_OFF))
      self.assertFalse(button(r, "cancel") or r.card.admission.denied)
      self.assertIsNone(r.card.admission.cancel_time)
      r.check_off()

  def drop_cruise_command(self, r):
    # An off command withdraws admission while selfdrived and the ACM
    # still request cruise. The next enabled command lacks a fresh edge.
    cc = r.cc.as_builder()
    cc.enabled = cc.longActive = False
    cc.actuators.accel = 0.
    r.card.sm.data["carControl"] = cc.as_reader()
    r.cycle()
    if not r.t.CP.steerAtStandstill and not r.sd.mads.enabled_toggle:
      # A missing enabled demand also breaks native cutoff continuity.
      # Coupled mode must cancel in this cycle, before any retry.
      self.assertTrue(button(r, "cancel") and r.cc.cruiseControl.cancel)
      self.assertFalse(r.cc.enabled or r.sd.enabled)
    else:
      self.assertTrue(r.cc.enabled)
    self.assertFalse(r.card.admission.long.active)

  @parameterized.expand([(m, order) for m in (0, 1) for order in (-1, 0, 1)])
  def test_adjacent_refusal(self, mode, order):
    r, t = self.start(True, mode=mode)
    r.engage(True)
    t.speed = 0.
    r.cycle()
    # Loss of both steering channels is observed one cycle after the turn.
    for frame in range(3):
      t.angle = 100. if frame == 1 else 0.
      if frame == 1 + order:
        self.drop_cruise_command(r)
      else:
        r.cycle()
      if frame >= 1:
        self.assertEqual(steering(t), OFF)
    for _ in range(3):
      r.cycle()
      self.assertEqual(steering(t), OFF)
    r.check_off()
    self.assertFalse(r.sd.CS_prev.carNotReady or r.card.admission.cruise_denied)
    self.assertTrue(r.cc.cruiseControl.cancel)

  def release(self, angle, mode=0, kit=True):
    r, t = self.start(angle, mode=mode, kit=kit)
    self.cruise(r, t)
    t.speed = 0.
    for _ in range(4):
      r.cycle()
    active = r.cc, r.card.sm["carControlSP"]
    t.angle = 100.
    for _ in range(2 if angle else 1):
      r.cycle()
    self.assertEqual(r.status, "long_only")
    self.assertEqual(steering(t), OFF)
    t.angle = 0.
    return r, t, active

  @parameterized.expand([(a, k) for a in (False, True) for k in (False, True)])
  def test_long_only_refusal(self, angle, kit):
    r, t, _ = self.release(angle, kit=kit)
    for _ in range(4):
      r.cycle()
    self.assertFalse(r.card.admission.continuity.releasing)
    self.drop_cruise_command(r)
    r.cycle()
    self.assertTrue(r.card.admission.denied)
    r.cycle()
    self.assertTrue(button(r, "cancel"))
    self.assertFalse(r.sd.CS_prev.carNotReady or r.cc.enabled or r.sd.mads.enabled)
    self.assertEqual(r.messages["selfdriveState"].selfdriveState.alertText2, "Cruise and Steering Off")
    self.assertEqual(steering(t), OFF)

  def rejected(self, mode):
    r, t = self.start(True, mode=mode)
    r.engage(False)
    t.stalk = 3
    r.cycle()
    t.stalk, t.acc = 0, True
    r.cycle()
    t.speed = 2.23
    r.cycle()
    self.assertTrue(r.card.admission.cruise_denied)
    return r, t

  def test_stop_after_rejection(self):
    r, t = self.rejected(0)
    r.cycle()
    self.assertTrue(r.sd.CS_prev.carNotReady)
    self.assertEqual(r.status, "lat_only")
    t.speed = 0.
    r.cycle()
    r.check_steering_only()
    t.angle = 100.
    for _ in range(8):
      r.cycle()
      self.assertTrue(r.cc.cruiseControl.cancel and r.card.CC_prev.cruiseControl.cancel)
      relay = t.sent_values("VDM_AdasSts", 2)
      self.assertTrue(relay["VDM_UserAdasRequest"] == 1 or relay["VDM_AdasInterfaceStatus"] == 0)
      self.assertFalse(r.sd.CS_prev.carNotReady)
      self.assertEqual(steering(t), OFF)
    r.check_off()
    t.acc = False
    r.cycle()
    self.assertFalse(r.cc.cruiseControl.cancel)

  @parameterized.expand([3, 4])
  def test_blocked_down_after_steering_release(self, detent):
    r, t, _ = self.release(True, mode=1)
    r.controls.sm["longitudinalPlan"].shouldStop = True
    t.send_tracks = False
    for _ in range(51):
      r.cycle()
    t.stalk = detent
    r.cycle()
    self.assertTrue(r.card.rivian.CC.engage_request_blocked)
    self.assertEqual(t.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"], 0)
    t.stalk = 0
    for _ in range(4):
      r.cycle()
      self.assertFalse(r.sd.CS_prev.carNotReady or r.cc.cruiseControl.cancel)
      self.assertEqual(r.status, "long_only")
      self.assertEqual(steering(t), OFF)
      self.assertLess(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)

  def test_interruption_precedes_brake(self):
    r, t = self.start(True, mode=1)
    r.engage(False)
    t.speed, t.angle = 0., 100.
    r.cycle()
    self.assertTrue(t.CC.turn_pause.paused)
    t.brake, t.angle = True, 0.
    r.cycle()
    self.assertTrue(button(r, STEERING_OFF))
    for t.speed in (0., 1., 5., 15.):
      r.cycle()
      self.assertFalse(r.card.admission.pause_time or r.sd.mads.brake_pause)
      r.check_off()
    t.brake = False
    for _ in range(5):
      r.cycle()
      r.check_off()

  @parameterized.expand([(a, mode, phase, detent) for a, mode in ((True, 0), (True, 1), (True, 2), (False, 2))
                         for phase in ("pause", "release", "long_only", "refusal", "pending") for detent in (1, 2)
                         if (phase != "pause" or mode == 1) and (phase != "refusal" or a)])
  def test_up_priority(self, angle, mode, phase, detent):
    if phase == "pause":
      r, t = self.start(True, mode=1)
      r.pause(True)
      t.speed = 0.
      r.cycle()
      r.check_paused()
    elif phase == "refusal":
      r, t = self.rejected(mode)
    else:
      r, t, _ = self.release(angle, mode)
      if phase == "release":
        self.assertTrue(r.card.admission.continuity.releasing)
      else:
        for _ in range(3):
          r.cycle()
        self.assertFalse(r.card.admission.continuity.releasing)
        if phase == "pending":
          t.gear_request = 2
          r.cycle()
          t.gear_request = 4
          self.assertIsNotNone(r.card.admission.cancel_time)
    t.stalk = detent
    r.cycle()
    self.assertTrue(button(r, "cancel"))
    self.assertFalse(button(r, STEERING_OFF) or r.sd.CS_prev.carNotReady)
    self.assertFalse(r.sd.enabled or r.sd.mads.enabled or r.cc.enabled or r.cc.latActive)
    self.assertEqual(steering(t), OFF)
    t.stalk, t.acc, t.brake, t.speed = 0, False, False, 15.
    for _ in range(76):
      r.cycle()
      self.assertEqual(r.status, "disengaged")
      self.assertEqual(steering(t), OFF)
    a = r.card.admission
    self.assertIsNone(a.cancel_time)
    self.assertFalse(a.cruise_denied or a.denied or a.pause_time or a.release_time or a.continuity.releasing)
    if angle:
      r.engage(False)
    else:
      # Native torque has no standalone light-tap engagement.
      self.cruise(r, t)

  @parameterized.expand([(a, gear, request) for a in (False, True) for gear in (1, 2, 3) for request in (False, True)])
  def test_gear_during_release(self, angle, gear, request):
    r, t, active = self.release(angle)
    self.assertTrue(r.card.admission.continuity.releasing)
    frames = t.bus_frames
    if request:
      t.gear_request = gear
      r.cycle()
      t.gear_request = 4
    else:
      with patch.object(t, "bus_frames", lambda: [t._msg("pt", "VDM_PropStatus", 0, {"VDM_Prndl_Status": gear}), *frames()]):
        r.cycle()
    self.assertEqual(r.sd.CS_prev.gearShifter, "drive")
    self.assertTrue(button(r, "cancel"))
    for t.speed in (0., .3, 1., 15.):
      r.card.sm.data.update(carControl=active[0], carControlSP=active[1])
      r.cycle()
      self.assertTrue(button(r, "cancel"))
      self.assertFalse(button(r, STEERING_OFF))
      self.assertFalse(r.card.CC_prev.enabled or r.cc.enabled or r.sd.mads.enabled)
      self.assertEqual(steering(t), OFF)
    r.cycle()
    self.assertIsNone(r.card.admission.cancel_time)
    r.cycle()
    self.assertFalse(button(r, "cancel"))

  @parameterized.expand([(c, s) for c in (False, True) for s in ("carControl", "carControlSP")])
  def test_expiry_at_first_stop(self, cruise, service):
    r, t = self.start(True, mode=1)
    r.engage(cruise)
    t.speed = 0.
    now = 10_000_000_000 + (t.frame + 1) * DT_NS
    r.card.sm.logMonoTime[service] = now - CONTROL_AGE_NS + 1_000_000
    apply = r.card.controls_update

    def delayed(*args):
      with patch("time.monotonic", return_value=(now + 2_000_000) / 1e9):
        apply(*args)

    with patch.object(r.card, "controls_update", delayed):
      r.cycle()
    self.assertEqual(steering(t), OFF)
    self.assertIsNotNone(r.card.admission.cancel_time)
    for t.speed in (.3, 1., 5., 15., 15.):
      r.cycle()
      r.check_off()
      self.assertFalse(button(r, STEERING_OFF))
    self.assertIsNone(r.card.admission.cancel_time)

  @parameterized.expand([(a, m, k, action) for a, m in ((False, False), (False, True), (True, False))
                         for k in (False, True) for action in ("brake", "refuse", "cancel", "fault")])
  def test_non_pause_profiles(self, angle, mads, kit, action):
    r, t = self.start(angle, mads, kit, mode=1)
    self.assertFalse(t.CP.alternativeExperience & Experience.MADS_PAUSE_LATERAL_ON_BRAKE)
    self.cruise(r, t)
    t.speed = 0.
    for _ in range(4):
      r.cycle()
      self.assertFalse(r.card.admission.pause_time)
    self.assertEqual(steering(t) != OFF, angle)
    if action == "brake":
      t.brake = True
    elif action == "refuse":
      self.drop_cruise_command(r)
    elif action == "cancel":
      t.stalk = 2
    else:
      t.eac_status, t.eac_error_code = 2, 1
    r.cycle()
    t.brake, t.stalk, t.eac_status, t.eac_error_code = False, 0, 1, 0
    for t.speed in (0., .3, 1., 15., 15.):
      r.cycle()
      self.assertEqual(steering(t), OFF)
      self.assertFalse(r.card.admission.pause_time or r.sd.mads.enabled)
      self.assertEqual(r.cc.enabled, mads and action == "fault")

  @parameterized.expand([(a, m, k, action) for a, m in ((False, False), (False, True), (True, False))
                         for k in (False, True) for action in ("brake", "refuse", "cancel")])
  def test_native_stop(self, angle, mads, kit, action):
    r = Rig(1, angle=angle, enabled=mads, kit=kit)
    t = r.truck
    self.assertFalse(t.CP.alternativeExperience & Experience.MADS_PAUSE_LATERAL_ON_BRAKE)
    r.cruise()
    for _ in range(6):
      r.step()
    t.speed = 0.
    r.step()
    if action == "brake":
      t.brake, t.acc = True, False
    elif action == "refuse":
      r.admission.long.clear()
    else:
      t.stalk = 1
    r.step()
    t.brake, t.stalk = False, 0
    for t.speed in (0., .3, 1., 5., 15.):
      r.step()
      self.assertFalse(r.enabled or r.mads.enabled or r.admission.pause_time)
      self.assertEqual(steering(t), OFF)

  @parameterized.expand([(p, s) for p in ("card", "controls") for s in ("pause", "release")])
  def test_restart_during_teardown(self, process, state):
    if state == "pause":
      r, t = self.start(True, mode=1)
      r.pause(True)
      t.speed = 0.
      r.cycle()
      r.check_paused()
    else:
      r, t, _ = self.release(True, mode=1)
      self.assertTrue(r.card.admission.continuity.releasing)
    if process == "card":
      r.card.admission = RivianAdmission(t.CI)
    else:
      r.controls.rivian_session = RivianControlSession()
    for _ in range(3):
      r.cycle()
      self.assertEqual(steering(t), OFF)
    t.brake = False
    for t.speed in (0., .3, 1., 5., 15.):
      r.cycle()
      r.check_off()
