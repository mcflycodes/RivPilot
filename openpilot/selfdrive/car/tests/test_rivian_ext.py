"""RivPilot: card with a Rivian on the xnor angle harness, on a simulated truck (no drive data)."""
from unittest.mock import MagicMock, Mock

from openpilot.cereal import log
from opendbc.car import structs
from opendbc.car.structs import car
import openpilot.cereal.messaging as messaging
from opendbc.car.rivian.radar_interface import RadarInterface
from opendbc.car.rivian.tests.harness_sim import Truck
from opendbc.car.rivian.values import RivianFlags, RivianSafetyFlags
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.card import Car
from openpilot.selfdrive.car.rivian_ext import RivianHarness

EventName = log.OnroadEvent.EventName
SafetyModel = car.CarParams.SafetyModel


def onroad_events(*names):
  msg = messaging.new_message('onroadEvents', len(names))
  for i, name in enumerate(names):
    msg.onroadEvents[i].name = name
    msg.onroadEvents[i].noEntry = True
  return msg.onroadEvents


def make_car(**kwargs):
  Params().put_bool("OpenpilotEnabledToggle", True)
  truck = Truck(**kwargs)
  card = Car(CI=truck.CI, RI=RadarInterface(truck.CP, truck.CP_SP))
  if truck.safety is not None:
    # the panda is set up from the CarParams card publishes
    cfg = truck.CP.safetyConfigs[0]
    truck.safety.set_safety_hooks(cfg.safetyModel.raw, cfg.safetyParam)
    truck.safety.init_tests()
  return truck, card


class TestCreate(OpenpilotTestCase):
  def test_not_a_rivian(self):
    from opendbc.car.car_helpers import interfaces
    from opendbc.car.honda.values import CAR
    from opendbc.car import gen_empty_fingerprint
    CI_cls = interfaces[CAR.HONDA_CIVIC]
    CI = CI_cls(CI_cls.get_params(CAR.HONDA_CIVIC, gen_empty_fingerprint(), [], False, False, False), structs.CarParamsSP())
    assert RivianHarness.create(CI, Params()) is None

  def test_rivian_without_the_harness_is_upstream(self):
    truck, card = make_car(angle=False, check_safety=False)
    assert card.rivian is None
    assert truck.CP.flags == 0
    assert truck.CP.safetyConfigs[0].safetyParam == 0

  def test_rivian_with_the_harness(self):
    truck, card = make_car(angle=True, check_safety=False)
    assert card.rivian is not None
    assert truck.CP.flags & RivianFlags.ANGLE_HARNESS


class TestCarParams(OpenpilotTestCase):
  """What card hands pandad and controlsd for the truck: the angle harness, and nothing the panda cannot check."""

  def test_reboot_without_marker(self):
    _, card = make_car(angle=True, check_safety=False)
    card.params.remove("CarParamsCache")
    card.params.remove("CarParamsPersistent")  # an intervening unidentified car must not erase the guard
    other, _ = make_car(angle=False, check_safety=False)
    self.assertTrue(other.CP.passive)
    self.assertEqual(other.CP.safetyConfigs[0].safetyModel, SafetyModel.noOutput)

  def test_build11_and_different_car(self):
    from openpilot.selfdrive.selfdrived.events import EVENTS, ET, NormalPermanentAlert
    previous = Truck(check_safety=False).CP
    previous.flags = 2
    Params().put("CarParamsPersistent", previous.to_bytes(), block=True)
    missing, _ = make_car(angle=False, check_safety=False)
    self.assertTrue(missing.CP.passive)
    callback = EVENTS[EventName.dashcamMode][ET.PERMANENT]
    assert callable(callback)
    alert = callback(missing.CP, structs.CarState(), MagicMock(), False, 0, None)
    assert isinstance(alert, NormalPermanentAlert)
    self.assertTrue("Angle Harness" in alert.alert_text_2)
    from opendbc.car.rivian.tests.harness_sim import R1S_VIN
    other, _ = make_car(angle=False, vin=R1S_VIN, check_safety=False)
    self.assertFalse(other.CP.passive)

  def test_late_marker_survives_reboot(self):
    from unittest.mock import patch
    truck, card = make_car(angle=False, check_safety=False)
    with patch.object(messaging, "drain_sock_raw", return_value=[]), \
         patch("openpilot.selfdrive.car.card.can_capnp_to_list", return_value=[(10000000, truck.bus_frames() + [(0x1310, bytes(8), 1)])]):
      card.state_update()
    self.assertTrue(truck.CI.unexpected_angle)
    missing, _ = make_car(angle=False, check_safety=False)
    self.assertTrue(missing.CP.passive)

  def test_corrupt_angle_memory(self):
    for value in ("", "bogus", "A" * 64, "f" * 63, "g" * 64, "cleared "):
      Params().put("RivianAngleHarnessMemory", value, block=True)
      truck, _ = make_car(angle=False, check_safety=False)
      self.assertTrue(truck.CP.passive, value)

  def test_owner_reset_and_reconfirmation(self):
    _, card = make_car(angle=True, check_safety=False)
    card.params.put("RivianAngleHarnessMemory", "cleared", block=True)
    torque, _ = make_car(angle=False, check_safety=False)
    self.assertFalse(torque.CP.passive)
    confirmed, _ = make_car(angle=True, check_safety=False)
    self.assertFalse(confirmed.CP.passive)
    missing, _ = make_car(angle=False, check_safety=False)
    self.assertTrue(missing.CP.passive)

  def test_stale_controls_clear_stream(self):
    truck, card = make_car(angle=True, check_safety=False)
    card.initialized_prev = True
    card.pm = Mock()
    card.sm = MagicMock()
    card.sm.all_alive.return_value = False
    card.controls_update(truck.car_state, structs.CarControl(), structs.CarControlSP())
    card.controls_update(truck.car_state, structs.CarControl(), structs.CarControlSP())
    card.pm.send.assert_called_once()
    channel, data = card.pm.send.call_args.args
    self.assertEqual(channel, "sendcan")
    with log.Event.from_bytes(data) as event:
      self.assertFalse(event.valid or len(event.sendcan))

  def test_stale_controls_revoke_grant(self):
    from opendbc.safety import ALTERNATIVE_EXPERIENCE as AE
    truck, card = make_car(angle=True, check_safety=False)
    truck.CP.alternativeExperience = int(AE.ENABLE_MADS)
    truck.run(10)
    truck.engage_acc()
    grant = truck.CI.CS.harness.grant
    self.assertTrue(grant.granted)
    card.initialized_prev = True
    card.pm = Mock()
    card.sm = MagicMock()
    card.sm.all_alive.return_value = False
    card.controls_update(truck.car_state, structs.CarControl(), structs.CarControlSP())
    truck.step(lat_active=True, mads_available=True)
    self.assertTrue(grant.blocked and not grant.granted)
    self.assertFalse(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])

  def test_pandad_release_requires_fresh_request(self):
    from unittest.mock import patch
    import msgq
    from opendbc.safety import ALTERNATIVE_EXPERIENCE as AE
    truck, card = make_car(angle=True, check_safety=False)
    truck.CP.alternativeExperience = int(AE.ENABLE_MADS)
    truck.run(10)
    truck.engage_acc()
    grant = truck.CI.CS.harness.grant
    self.assertTrue(grant.granted)
    sender = msgq.pub_sock("rivianSteeringRelease")
    assert card.rivian is not None
    card.rivian.release.receive(non_blocking=True)  # register after the publisher connects
    sender.send(b"\x01")
    with patch.object(messaging, "drain_sock_raw", return_value=[]), \
         patch("openpilot.selfdrive.car.card.can_capnp_to_list", return_value=[(truck.frame * 10000000, truck.bus_frames())]):
      card.state_update()
    truck.run(5, lat_active=True, mads_available=True)
    self.assertTrue(grant.blocked and not grant.granted)
    self.assertFalse(truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"])
    truck.acc = False
    truck.step()
    truck.engage_acc()
    self.assertTrue(grant.granted and not grant.blocked)

  def test_extra_flags_preserve_angle_mads(self):
    from openpilot.sunnypilot.mads.helpers import rivian_angle
    cp = Truck(check_safety=False).CP
    cp.flags |= 1 << 16
    self.assertTrue(rivian_angle(cp))
    cp.flags |= RivianFlags.GEN2.value
    self.assertFalse(rivian_angle(cp))

  def test_late_angle_kit_radar_is_recoverable(self):
    truck, card = make_car(angle=True, long_kit=True, alpha_long=True, radar=False, check_safety=False)
    assert not truck.CP.passive and card.rivian is not None
    assert truck.CP.safetyConfigs[0].safetyModel == SafetyModel.rivian

  def test_shutdown_flushes_the_stream(self):
    _, card = make_car(angle=True, check_safety=False)
    card.pm = Mock()
    card.step = Mock(side_effect=KeyboardInterrupt)
    with self.assertRaises(KeyboardInterrupt):
      card.card_thread()
    card.pm.send.assert_called_once()
    channel, data = card.pm.send.call_args.args
    assert channel == 'sendcan'
    with log.Event.from_bytes(data) as event:
      assert not event.valid and len(event.sendcan) == 0

  def test_safety_config(self):
    for long_kit, alpha_long in ((False, False), (True, False), (True, True)):
      make_car(angle=True, long_kit=long_kit, alpha_long=alpha_long, check_safety=False)
      CP = car.CarParams.from_bytes(Params().get("CarParams"))
      with CP as CP:
        assert CP.brand == "rivian"
        assert not CP.passive
        assert not CP.dashcamOnly
        assert len(CP.safetyConfigs) == 1
        cfg = CP.safetyConfigs[0]
        assert cfg.safetyModel == SafetyModel.rivian
        assert cfg.safetyParam & RivianSafetyFlags.ANGLE_CONTROL
        assert bool(cfg.safetyParam & RivianSafetyFlags.LONG_CONTROL) == (long_kit and alpha_long)
        assert CP.openpilotLongitudinalControl == (long_kit and alpha_long)
        # the angle request is built in the car port: controlsd keeps its stock torque controller
        assert CP.steerControlType == car.CarParams.SteerControlType.torque
        assert CP.wheelbase > 3.4  # R1T, from the VIN

  def test_alpha_long_needs_the_kit(self):
    truck, _ = make_car(angle=True, long_kit=False, alpha_long=True, check_safety=False)
    assert not truck.CP.openpilotLongitudinalControl
    assert not truck.CP.safetyConfigs[0].safetyParam & RivianSafetyFlags.LONG_CONTROL


class TestFirstControlCycle(OpenpilotTestCase):
  """From the first frame card sends, every frame is one the panda accepts, in its car safety mode."""

  def _run(self, long_kit, alpha_long):
    truck, card = make_car(angle=True, long_kit=long_kit, alpha_long=alpha_long)
    safety = truck.safety
    CC = car.CarControl.new_message().as_reader()
    sent = set()
    for frame in range(300):
      truck.frame = frame
      if frame == 100:
        truck.acc = True  # the driver engages ACC: the panda allows controls on this edge
      if frame == 110:
        cc = car.CarControl.new_message()
        cc.enabled = True
        cc.latActive = True
        cc.longActive = alpha_long
        cc.actuators.curvature = 0.002
        cc.actuators.accel = 0.5
        CC = cc.as_reader()
      msgs = truck.bus_frames()
      safety.set_timer(frame * 10_000)
      for addr, dat, bus in msgs:
        assert safety.safety_rx_hook(libsafety_py.make_CANPacket(addr, bus, dat)), hex(addr)
      CS, _ = card.CI.update([(frame * 10_000_000, msgs)])
      card.rivian.update_state(CS)
      assert CS.canValid or frame < 50, frame
      card.rivian.update_controls(onroad_events())
      _, can_sends = card.CI.apply(CC, structs.CarControlSP(), frame * 10_000_000)
      for addr, dat, bus in can_sends:
        assert safety.safety_tx_hook(libsafety_py.make_CANPacket(addr, bus, dat)), f"frame {frame}: {hex(addr)} refused"
        sent.add((addr, bus))
      if frame == 0:
        # the harness has cut the stock ACM's frames: ours are there from the first cycle
        assert {(0x100, 0), (0x110, 0)} <= {(a, b) for a, _, b in can_sends}
      truck.sent = [(a, bytes(d), b) for a, d, b in can_sends]
      if frame > 150:
        cmd = truck.sent_values("ACM_SteeringControl")
        assert cmd is not None and cmd["ACM_EacEnabled"] == 1, frame
      steer = truck.sent_values("ACM_SteeringControl")
      if steer is not None and steer["ACM_EacEnabled"]:
        truck.eac_status = 2
        truck.angle = steer["ACM_SteeringAngleRequest"]
    assert safety.get_controls_allowed()
    return sent

  def test_stock_longitudinal(self):
    sent = self._run(long_kit=False, alpha_long=False)
    assert (0x160, 0) not in sent

  def test_openpilot_longitudinal(self):
    sent = self._run(long_kit=True, alpha_long=True)
    assert (0x160, 0) in sent


class TestEngagementFeedback(OpenpilotTestCase):
  def setup_method(self):
    self.truck, self.card = make_car(angle=True, long_kit=True, alpha_long=True, check_safety=False)
    self.ext = self.card.rivian

  def _state(self):
    CS = car.CarState.new_message()
    self.ext.update_state(CS)
    return CS

  def test_nothing_to_report(self):
    CS = self._state()
    assert not CS.buttonEnable and not CS.carNotReady

  def test_blocked_press(self):
    self.ext.CC.engage_request_blocked = True
    CS = self._state()
    assert not CS.buttonEnable and CS.carNotReady
    assert not self._state().carNotReady  # one frame

  def test_declined_press(self):
    for reason in ('notReady', 'lowSpeed'):
      self.ext.CC.engage_request_refused = reason
      CS = self._state()
      assert not CS.buttonEnable and CS.carNotReady
      assert not self._state().carNotReady

  def test_engagement_feedback_consumed_while_cruising(self):
    for blocked, refused in ((True, None), (False, "notReady"), (False, "lowSpeed")):
      self.ext.CC.engage_request_blocked = blocked
      self.ext.CC.engage_request_refused = refused
      CS = car.CarState.new_message()
      CS.cruiseState.enabled = True
      self.ext.update_state(CS)
      assert not CS.buttonEnable and not CS.carNotReady
      assert not self._state().carNotReady  # no delayed feedback after ACC turns off

  def test_turn_pause_is_reported_while_it_lasts(self):
    assert not self._state().lowSpeedAlert
    self.ext.CC.turn_pause_warn = True
    assert self._state().lowSpeedAlert and self._state().lowSpeedAlert
    assert not self._state().carNotReady
    self.ext.CC.turn_pause_warn = False
    assert not self._state().lowSpeedAlert

  def test_turn_pause_alert_is_worded_for_the_truck(self):
    from openpilot.selfdrive.selfdrived.events import EVENTS, ET, EventName, below_steer_speed_alert
    assert EVENTS[EventName.belowSteerSpeed] == {ET.WARNING: below_steer_speed_alert}
    alert = below_steer_speed_alert(self.card.CP, car.CarState.new_message(), self.ext.sm, False, 0, None)
    assert alert.alert_text_1 == "Steering Paused"
    assert "Below" not in alert.alert_text_1 + alert.alert_text_2

  def test_gear_selection_is_not_an_engage_attempt(self):
    self.ext.CS.stalk_gear_operation = True
    self.ext.CC.engage_request_blocked = True
    self.ext.CC.engage_request_refused = 'notReady'
    CS = self._state()
    assert not CS.buttonEnable and not CS.carNotReady

  def test_engageable_follows_no_entry_events(self):
    self.ext.update_controls(onroad_events())
    assert self.ext.CC.openpilot_engageable
    self.ext.update_controls(onroad_events(EventName.doorOpen))
    assert not self.ext.CC.openpilot_engageable

  def test_resume_param(self):
    assert not self.ext.CS.resume_enabled
    Params().put_bool("RivianResumeEnabled", True)
    self.ext.read_params()
    assert self.ext.CS.resume_enabled

  def test_live_params_reach_the_car_port(self):
    msg = messaging.new_message('vehicleParameters')
    msg.vehicleParameters.roll = 0.02
    msg.vehicleParameters.angleOffsetDeg = 1.5
    seen = []
    self.ext.CC.update_live_params = lambda roll, offset: seen.append((roll, offset))
    self.ext.sm.update_msgs(0.0, [msg.as_reader()])
    self.ext.sm.update = lambda timeout=0: None
    self.ext.sm.all_checks = lambda services=None: True
    self.ext.update_controls(onroad_events())
    assert len(seen) == 1
    self.assertAlmostEqual(seen[0][0], 0.02, places=5)
    self.assertAlmostEqual(seen[0][1], 1.5, places=5)
