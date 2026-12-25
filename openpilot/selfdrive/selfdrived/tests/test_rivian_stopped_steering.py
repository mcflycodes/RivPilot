"""Stopped steering continuity at the published CAN boundary and through the native safety hooks."""
from functools import partial
from unittest.mock import patch

from opendbc.car.rivian.turn_pause import RESUME_FRAMES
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
    self.assertNotEqual(steering(t), OFF)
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


class TestTorqueLoop(OpenpilotTestCase):
  def test_native_standstill_cutoff(self):
    # Torque-only Rivians have no steering-only gesture and cannot steer
    # at standstill. The normal controlsd cutoff interrupts steering there.
    r = test_rivian_admission.TestRivianControlLoop()
    make = test_rivian_admission.make_car
    with patch.object(test_rivian_admission, "make_car", lambda **kw: make(**(kw | {"angle": False}))):
      r.setUp()
    t = r.t
    r.sd.sm["pandaStates"][0].safetyParam = t.CP.safetyConfigs[0].safetyParam
    self.assertFalse(t.CP.steerAtStandstill)
    t.stalk = 1
    r.cycle()
    t.stalk = 0
    for _ in range(5):
      r.cycle()
      self.assertEqual(r.status, "disengaged")
      self.assertEqual(steering(t), OFF)

    for _ in range(2):
      t.stalk = 3
      r.cycle()
      t.stalk, t.acc = 0, True
      for _ in range(5):
        r.cycle()
      self.assertEqual(r.status, "engaged")
      self.assertTrue(steering(t)[1])
      t.speed = 0.
      r.cycle()
      for t.speed in (0., 0., .3, 1., 15.):
        r.cycle()
        self.assertFalse(r.cc.latActive)
        self.assertEqual(steering(t), OFF)
        self.assertTrue(r.cc.longActive)
        self.assertEqual(r.status, "long_only")
      t.stalk = 1
      r.cycle()
      self.assertFalse(r.cc.enabled or r.cc.latActive)
      t.stalk, t.acc = 0, False
      for _ in range(5):
        r.cycle()
