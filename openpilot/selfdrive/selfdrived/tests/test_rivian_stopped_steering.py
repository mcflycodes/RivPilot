"""Stopped steering continuity at the published CAN boundary and through the native safety hooks."""
from functools import partial
from unittest.mock import patch

from opendbc.car.rivian.turn_pause import RESUME_FRAMES
from openpilot.common.params import Params
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.tests import test_rivian_admission
from openpilot.selfdrive.selfdrived.tests.test_mads_ext import E, Rig
from openpilot.sunnypilot.selfdrive.controls.lib.blinker_pause_lateral import BlinkerPauseLateral


def steering(t):
  angle = t.sent_values("ACM_SteeringControl")
  torque = t.sent_values("ACM_lkaHbaCmd")
  return angle["ACM_EacEnabled"] if angle else 0, torque["ACM_lkaActToi"], torque["ACM_lkaStrToqReq"]


OFF = (0, 0, 0)


class TestStoppedLoop(OpenpilotTestCase):
  def setUp(self):
    self.loop = test_rivian_admission.TestRivianControlLoop()
    self.loop.setUp()
    self.t = self.loop.t

  def check_release(self, cruise):
    r = self.loop
    self.assertEqual(steering(self.t), OFF)
    self.assertFalse(r.cc.latActive or r.sd.mads.enabled)
    self.assertEqual(r.status, "long_only" if cruise else "disengaged")
    self.assertEqual(r.cc.enabled, cruise)
    self.assertEqual(r.cc.longActive, cruise)
    self.assertFalse(r.cc.cruiseControl.cancel)
    if cruise:
      self.assertNotIn("Cruise and Steering Off", r.messages["selfdriveState"].selfdriveState.alertText2)
      self.assertLess(self.t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)

  def test_delayed_inhibition_on_roll(self):
    r, t = self.loop, self.t
    r.engage(True)
    t.speed = 0.
    r.controls.blinker_pause_lateral.enabled = True
    r.controls.blinker_pause_lateral.blinker_off_timer = .015
    r.cycle()
    self.assertFalse(r.cc.latActive)
    self.assertTrue(steering(t)[0])  # card still applied the previous moving command
    t.speed = .3
    for _ in range(6):
      r.cycle()
      self.assertEqual(steering(t), OFF)
      self.assertTrue(r.cc.longActive)
      self.assertFalse(r.cc.latActive)
      self.assertEqual(r.status, "long_only")

  def test_retained_commands_and_cruise_alert(self):
    r, t = self.loop, self.t
    r.engage(True)
    for _ in range(20):  # allow the initial engagement chime to finish
      r.cycle()
    commands = r.cc, r.card.sm["carControlSP"]
    t.angle, t.speed = 100., 0.
    r.cycle()
    for t.speed in (0., .3, 5., 15.):
      r.card.sm.data.update(carControl=commands[0], carControlSP=commands[1])
      r.cycle()
      self.assertEqual(steering(t), OFF)
      self.assertEqual(r.status, "long_only")
      self.assertFalse(r.cc.latActive or r.cc.cruiseControl.cancel)
      self.assertTrue(r.cc.longActive)
      self.assertEqual(r.messages["selfdriveState"].selfdriveState.alertText2, "Manual Steering Required")

  def test_cancel_on_turn_release(self):
    r, t = self.loop, self.t
    r.engage(True)
    t.angle, t.speed = 100., 0.
    r.cycle()
    self.assertTrue(t.CC.turn_pause.paused)
    t.stalk, t.speed = 1, .3
    r.cycle()
    r.check_off()
    self.assertTrue(r.cc.cruiseControl.cancel)
    self.assertFalse(r.sd.events.has(E.controlsMismatch))

  @parameterized.expand([(cruise, cause) for cruise in (False, True) for cause in ("angle", "torque", "roll", "fault", "blinker")])
  def test_interrupted_stop(self, cruise, cause):
    r, t = self.loop, self.t
    r.engage(cruise)
    r.controls.sm["longitudinalPlan"].shouldStop = True
    t.speed = 0.
    for _ in range(6):
      r.cycle()
      self.assertTrue(steering(t)[0])

    if cause == "fault":
      t.eac_status, t.eac_error_code = 2, 1
      r.cycle()
      self.assertTrue(r.sd.events.has(E.steerTempUnavailableSilent))
      t.eac_status, t.eac_error_code = 1, 0
      r.cycle()
    elif cause == "blinker":
      pause = r.controls.blinker_pause_lateral
      pause.enabled, pause.min_speed, pause.reengage_delay = True, 10, 1
      pack = t._msg

      def signal(packer, name, bus, values):
        if name == "IndicatorLights":
          values["TurnLightLeft"] = 1
        return pack(packer, name, bus, values)

      with patch.object(t, "_msg", signal):
        r.cycle()
      self.assertEqual(pause.blinker_off_timer, 1)
      r.cycle()
    else:
      t.angle = 100.
      r.cycle()
      self.assertTrue(t.CC.turn_pause.paused)
      if cause == "roll":
        t.speed = .3
      else:
        t.angle, t.eac_status = 20., int(cause == "angle")

    self.assertEqual(steering(t), OFF)
    for frame in range(105):
      r.cycle()
      self.assertEqual(steering(t), OFF, (cause, frame))
    self.check_release(cruise)
    for t.speed in (.3, 1., 5., 15.):
      r.cycle()
      self.assertEqual(steering(t), OFF)
      self.assertFalse(r.cc.latActive)
      self.assertEqual(r.cc.longActive, cruise)
    if cruise:
      t.stalk = 1
      r.cycle()
      r.check_off()
      t.stalk, t.acc = 0, False
    t.angle, t.eac_status = 0., 1
    for _ in range(10):
      r.cycle()
    r.engage(cruise)


class TestStoppedNative(OpenpilotTestCase):
  def engage(self, cruise=True, angle=True, torque=0.):
    r = Rig(kit=True, angle=angle)
    t = r.truck
    self.enterContext(patch.object(t, "step", partial(t.step, torque=torque)))
    if cruise:
      r.cruise()
    else:
      r.tap()
    for _ in range(5):
      r.step()
    return r, t

  @parameterized.expand([(cruise, torque, cause) for cruise in (False, True) for torque in (0., .3) for cause in ("angle", "torque", "roll")])
  def test_turn(self, cruise, torque, cause):
    r, t = self.engage(cruise, torque=torque)
    self.assertTrue(steering(t)[0])
    t.angle, t.speed = 100., 0.
    r.long_state = "stopping"
    r.step()
    self.assertTrue(t.CC.turn_pause.paused)
    self.assertEqual(steering(t), OFF)
    if cause == "roll":
      t.speed = .3
    else:
      t.angle, t.eac_status = 20., int(cause == "angle")
    for frame in range(RESUME_FRAMES + 5):
      r.step()
      self.assertEqual(steering(t), OFF, (cause, frame))
      self.assertEqual(r.enabled, cruise)
    self.assertFalse(r.mads.enabled)
    if cruise and cause != "roll":
      r.long_state = "pid"
      for _ in range(19):
        r.step()
        self.assertLess(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
      r.step()
      self.assertGreater(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
    for t.speed in (.3, 1., 5., 20.):
      r.step()
      self.assertEqual(steering(t), OFF)

  @parameterized.expand([(angle, torque) for angle in (False, True) for torque in (0., .3)])
  def test_fault(self, angle, torque):
    r, t = self.engage(angle=angle, torque=torque)
    self.assertNotEqual(steering(t), OFF)
    t.speed, t.eac_status, t.eac_error_code = 0., 2, 1
    r.step()
    self.assertTrue(r.events.has(E.steerTempUnavailableSilent))
    t.eac_status, t.eac_error_code = 1, 0
    for t.speed in (0., 0., .3, 1., 20.):
      r.step()
      self.assertEqual(steering(t), OFF)
      self.assertTrue(r.enabled)
    self.assertFalse(r.mads.enabled)

  @parameterized.expand([(angle, moving) for angle in (False, True) for moving in (False, True)])
  def test_pause_ends_on_entry_to_stop(self, angle, moving):
    r, t = self.engage(angle=angle, torque=.2)
    # Simulate a one-cycle controlsd inhibition while MADS remains engaged.
    step = t.step
    with patch.object(t, "step", lambda **kw: step(**(kw | {"lat_active": False}))):
      r.step()
    self.assertEqual(steering(t), OFF)
    if not moving:
      t.speed = 0.
    for _ in range(4):
      r.step()
      self.assertEqual(steering(t) != OFF, moving)
      self.assertTrue(r.enabled)
      self.assertEqual(r.mads.active, moving)

  def test_continuous_torque_through_stop_and_release_blip(self):
    r, t = self.engage(torque=.25)
    self.assertTrue(steering(t)[0])
    t.driver_torque, t.hands_on_level = 2., 2
    for _ in range(12):
      r.step()
    self.assertTrue(steering(t)[1])
    t.speed, t.toi_fault, t.eac_status = 0., True, 1
    samples = []
    for _ in range(10):
      r.step()
      self.assertTrue(t.CC.erc.torque_active and r.mads.active)
      samples.append(steering(t))
    self.assertEqual(samples.count(OFF), 2)
    self.assertTrue(samples[-1][1])
    t.driver_torque, t.hands_on_level, t.toi_fault = 0., 1, False
    for _ in range(150):
      r.step()
      self.assertTrue(r.mads.active and r.enabled)
    self.assertTrue(steering(t)[0])

  @parameterized.expand([(False, True), (True, False), (True, True)])
  def test_blinker_expiry(self, angle, cruise):
    r, t = self.engage(angle=angle, cruise=cruise, torque=.2)
    pause = BlinkerPauseLateral()
    pause.enabled, pause.min_speed, pause.reengage_delay = True, 10, 1
    t.speed = 0.
    r.step()
    self.assertEqual(steering(t) != OFF, angle)
    self.assertTrue(r.mads.active)
    step = t.step

    def signal_step(lat_active, **kw):
      paused = pause.update(t.car_state)
      return step(lat_active=lat_active and not paused, **kw)

    with patch.object(t, "step", signal_step):
      for i in range(105):
        t.car_state.leftBlinker = i == 0
        r.step()
        self.assertEqual(steering(t), OFF)
        self.assertEqual(r.enabled, cruise)
    self.assertLessEqual(pause.blinker_off_timer, 0)
    self.assertFalse(r.mads.enabled)

  def test_coupled_cruise(self):
    r = Rig(kit=True, enabled=False)
    t = r.truck
    r.cruise()
    for _ in range(5):
      r.step()
    t.speed = 0.
    for _ in range(5):
      r.step()
      self.assertTrue(r.enabled and steering(t)[0])
    t.eac_status, t.eac_error_code = 2, 1
    r.step()
    t.eac_status, t.eac_error_code = 1, 0
    for t.speed in (0., .3, 20.):
      r.step()
      self.assertEqual(steering(t), OFF)
      self.assertFalse(r.enabled)
    t.acc = False
    for _ in range(5):
      r.step()
    r.cruise()
    for _ in range(5):
      r.step()
    self.assertTrue(r.enabled and steering(t)[0])

  def test_moving_turn_and_blip(self):
    r, t = self.engage(False, torque=.25)
    t.speed, t.angle = 6., 100.
    samples = []
    for _ in range(100):
      r.step()
      self.assertTrue(r.mads.active and t.CC.erc.torque_active)
      samples.append(steering(t))
    self.assertEqual(samples.count(OFF), 2)
    self.assertTrue(samples[-1][1])
    t.angle = 0.
    for _ in range(100):
      r.step()
      self.assertTrue(r.mads.active)
    self.assertTrue(steering(t)[0])


class TestLowSpeedLoop(OpenpilotTestCase):
  def start(self, angle, mads=True):
    r = test_rivian_admission.TestRivianControlLoop()
    make = test_rivian_admission.make_car

    def make_profile(**kwargs):
      Params().put_bool("Mads", mads, block=True)
      return make(**(kwargs | {"angle": angle}))

    with patch.object(test_rivian_admission, "make_car", make_profile):
      r.setUp()
    t = r.t
    r.sd.sm["pandaStates"][0].safetyParam = t.CP.safetyConfigs[0].safetyParam
    self.assertEqual(t.CP.steerAtStandstill, angle)
    self.assertEqual(r.sd.mads.enabled_toggle, mads)
    return r, t

  def cruise(self, r, t):
    t.stalk = 3
    r.cycle()
    t.stalk, t.acc = 0, True
    for _ in range(20):
      r.cycle()
    self.assertEqual(r.status, "engaged")
    self.assertNotEqual(steering(t), OFF)

  @parameterized.expand([(a, m) for a in (False, True) for m in (False, True)])
  def test_uninterrupted(self, angle, mads):
    r, t = self.start(angle, mads)
    if not angle:
      t.stalk = 1
      r.cycle()
      t.stalk = 0
      for _ in range(5):
        r.cycle()
        self.assertEqual(r.status, "disengaged")
        self.assertEqual(steering(t), OFF)

    self.cruise(r, t)
    plan = r.controls.sm["longitudinalPlan"]
    for _ in range(2):
      plan.shouldStop = True
      for t.speed in (1., .2, 0., 0., 0., 0.):
        r.cycle()
        self.assertTrue(r.cc.longActive and r.cc.enabled)
        self.assertEqual(r.status, "engaged")
        self.assertFalse(r.cc.cruiseControl.cancel)
        self.assertNotIn("manualSteeringRequired", r.messages["selfdriveState"].selfdriveState.alertType)
      self.assertEqual(r.cc.latActive, angle)
      self.assertEqual(steering(t) != OFF, angle)
      long = t.sent_values("ACM_longitudinalRequest")
      self.assertTrue(long["ACM_longInterfaceEnable"])
      self.assertLessEqual(long["ACM_AccelerationRequest"], 0.)
      plan.shouldStop = False
      for _ in range(30):
        r.cycle()
        self.assertEqual(steering(t) != OFF, angle)
        self.assertTrue(r.cc.longActive)
      self.assertGreater(t.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"], 0.)
      for t.speed in (.2, 1., 5., 15.):
        r.cycle()
        self.assertTrue(r.cc.longActive)
        self.assertEqual(r.status, "engaged")
      self.assertNotEqual(steering(t), OFF)

  @parameterized.expand([(a, m, c) for a in (False, True) for m in (False, True)
                         for c in ("first_fault", "fault", "blinker", "delayed", "cancel", "stale", "moving")])
  def test_creep(self, angle, mads, cause):
    r, t = self.start(angle, mads)
    self.cruise(r, t)
    t.speed = 0.
    for _ in range(5):
      r.cycle()
    t.speed = 6. if cause == "moving" else 1.
    if cause != "first_fault":
      for _ in range(8):
        r.cycle()
      self.assertNotEqual(steering(t), OFF)
    if cause in ("first_fault", "fault", "moving"):
      t.eac_status, t.eac_error_code = 2, 1
      r.cycle()
      self.assertTrue(r.controls.sm["carState"].steerFaultTemporary)
      if cause != "moving":
        self.assertEqual(steering(t), OFF)
        if mads:
          alert = r.messages["selfdriveState"].selfdriveState
          self.assertEqual(alert.alertType, "steerTempUnavailableSilent/warning")
          self.assertEqual(alert.alertText2, "Manual Steering Required")
      t.eac_status, t.eac_error_code = 1, 0
    elif cause in ("blinker", "delayed"):
      pause = r.controls.blinker_pause_lateral
      pause.enabled, pause.blinker_off_timer = True, .015
      r.cycle()
      self.assertFalse(r.cc.latActive)
      if cause == "delayed":
        t.speed = 15.
    elif cause == "cancel":
      t.stalk = 1
    else:
      r.card.sm.logMonoTime["carControl"] -= test_rivian_admission.CONTROL_AGE_NS
    if cause == "moving":
      for _ in range(5):
        r.cycle()
      self.assertNotEqual(steering(t), OFF)
      self.assertEqual(r.status, "engaged")
      self.assertEqual(r.messages["selfdriveState"].selfdriveState.alertText2, "")
      return
    cruise = mads and cause not in ("cancel", "stale")
    speed = t.speed
    for t.speed in (speed, speed, 2., 5., 15.):
      r.cycle()
      self.assertEqual(steering(t), OFF)
      self.assertFalse(r.cc.latActive)
      self.assertEqual(r.cc.longActive, cruise)
      self.assertEqual(r.status, "long_only" if cruise else "disengaged")
      if cruise:
        self.assertEqual(r.messages["selfdriveState"].selfdriveState.alertText2, "Manual Steering Required")
      t.stalk = 0

  @parameterized.expand([(m, c) for m in (False, True) for c in ("blinker", "fault", "cancel", "stale", "unproven", "turn")
                         if m or c != "turn"])
  def test_interruption_inside_cutoff(self, mads, cause):
    r, t = self.start(False, mads)
    self.cruise(r, t)
    t.speed = 0.
    for _ in range(6):
      r.cycle()
    self.assertEqual(r.status, "engaged")
    self.assertEqual(steering(t), OFF)
    if cause == "blinker":
      pause = r.controls.blinker_pause_lateral
      pause.enabled, pause.blinker_off_timer = True, .015
    elif cause == "fault":
      t.eac_status, t.eac_error_code = 2, 1
    elif cause == "turn":
      t.angle = 100.
    elif cause == "cancel":
      t.stalk = 1
    elif cause == "stale":
      r.card.sm.logMonoTime["carControlSP"] -= test_rivian_admission.CONTROL_AGE_NS
    else:
      r.card.sm.logMonoTime["carControl"] += 1
    r.cycle()
    t.eac_status, t.eac_error_code, t.angle, t.stalk = 1, 0, 0., 0
    cruise = mads and cause not in ("cancel", "stale")
    for t.speed in (0., .2, 1., 5., 15.):
      r.cycle()
      self.assertEqual(steering(t), OFF)
      self.assertFalse(r.cc.latActive)
      self.assertEqual(r.cc.longActive, cruise)
      self.assertEqual(r.status, "long_only" if cruise else "disengaged")

  @parameterized.expand([(a, m) for a in (False, True) for m in (False, True)])
  def test_late_creep_inhibition(self, angle, mads):
    r, t = self.start(angle, mads)
    self.cruise(r, t)
    t.speed = 0.
    for _ in range(5):
      r.cycle()
    t.speed = 1.
    for _ in range(10):
      r.cycle()
    self.assertNotEqual(steering(t), OFF)
    active = r.cc, r.card.sm["carControlSP"]
    pause = r.controls.blinker_pause_lateral
    pause.enabled, pause.blinker_off_timer = True, .015
    r.cycle()
    self.assertFalse(r.cc.latActive)
    inhibited = r.cc, r.card.sm["carControlSP"]
    sm = r.card.sm
    stamp = sm.logMonoTime["carControl"]
    t.speed = 15.
    for _ in range(3):  # card still has the active pair as the truck rolls away
      sm.data.update(carControl=active[0], carControlSP=active[1])
      sm.logMonoTime.update(carControl=stamp - 10_000_000, carControlSP=stamp - 10_000_000)
      r.cycle()
    sm.data.update(carControl=inhibited[0], carControlSP=inhibited[1])
    sm.logMonoTime.update(carControl=stamp, carControlSP=stamp)
    for _ in range(4):
      r.cycle()
      self.assertEqual(steering(t), OFF)
      self.assertFalse(r.cc.latActive)
      self.assertEqual(r.status, "long_only" if mads else "disengaged")

  @parameterized.expand([(a, m) for a in (False, True) for m in (False, True)])
  def test_mads_disagreement_on_loss(self, angle, mads):
    r, t = self.start(angle, mads)
    self.cruise(r, t)
    sp = r.card.sm["carControlSP"].as_builder()
    sp.mads.available = not mads
    r.card.sm.data["carControlSP"] = sp.as_reader()
    t.speed, t.eac_status, t.eac_error_code = 0., 2, 1
    r.cycle()
    self.assertEqual(r.status, "disengaged")
    self.assertFalse(r.cc.enabled or r.cc.latActive)
    self.assertEqual(steering(t), OFF)

  @parameterized.expand([(False,), (True,)])
  def test_stale_active_across_cutoff(self, mads):
    r, t = self.start(False, mads)
    self.cruise(r, t)
    sm = r.card.sm
    active = r.cc, sm["carControlSP"]
    stamp = sm.logMonoTime["carControl"]
    for t.speed in (0., 0., 1., 5.):
      sm.data.update(carControl=active[0], carControlSP=active[1])
      sm.logMonoTime.update(carControl=stamp, carControlSP=stamp)
      r.cycle()
      self.assertEqual(steering(t), OFF)
      self.assertTrue(r.cc.longActive)
    r.cycle()
    self.assertTrue(steering(t)[1])

  @parameterized.expand([(a, m) for a in (False, True) for m in (False, True)])
  def test_turn_at_creep(self, angle, mads):
    r, t = self.start(angle, mads)
    self.cruise(r, t)
    t.speed = 0.
    for _ in range(5):
      r.cycle()
    t.speed = 1.
    for _ in range(10):
      r.cycle()
    t.angle = 100.
    r.cycle()
    # Only the MADS torque-only limit cuts both channels while rolling.
    # On the angle kit the torque channel continues through a rolling turn.
    interrupted = mads and not angle
    self.assertEqual(steering(t) == OFF, interrupted)
    t.angle = 20.
    for _ in range(RESUME_FRAMES + 5):
      r.cycle()
      self.assertEqual(r.status, "long_only" if interrupted else "engaged")
      self.assertTrue(r.cc.longActive)
      if interrupted:
        self.assertEqual(steering(t), OFF)
    self.assertEqual(steering(t) == OFF, interrupted)

  @parameterized.expand([(False,), (True,)])
  def test_permanent_fault_priority(self, mads):
    r, t = self.start(True, mads)
    self.cruise(r, t)
    t.speed = 0.
    for _ in range(5):
      r.cycle()
    t.speed, t.eac_status = 1., 4
    r.cycle()
    self.assertEqual(r.messages["selfdriveState"].selfdriveState.alertType, "steerUnavailable/immediateDisable")
    self.assertEqual(steering(t), OFF)
    self.assertEqual(r.status, "disengaged")
