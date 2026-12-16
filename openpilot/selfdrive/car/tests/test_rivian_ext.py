"""RivPilot: card with a Rivian on the xnor angle harness, on a simulated truck (no drive data)."""
from openpilot.cereal import log
from opendbc.car.structs import car
import openpilot.cereal.messaging as messaging
from opendbc.car.rivian.harness import MADS_DISENGAGE, MADS_PAUSE, MADS_REMAIN_ACTIVE
from opendbc.car.rivian.radar_interface import RadarInterface
from opendbc.car.rivian.tests.harness_sim import Truck
from opendbc.car.rivian.values import RivianFlags, RivianSafetyFlags
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.card import Car
from openpilot.selfdrive.car.car_events import CarEvents
from openpilot.selfdrive.car.rivian_ext import RivianHarness
from openpilot.selfdrive.selfdrived import rivian_ext as selfdrived_ext
from openpilot.selfdrive.selfdrived.events import ET, Events
from openpilot.selfdrive.selfdrived.mads_ext import Mads
from openpilot.selfdrive.selfdrived.state import StateMachine

EventName = log.OnroadEvent.EventName
State = log.SelfdriveState.OpenpilotState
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
  card = Car(CI=truck.CI, RI=RadarInterface(truck.CP))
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
    CI = CI_cls(CI_cls.get_params(CAR.HONDA_CIVIC, gen_empty_fingerprint(), [], False, False, False))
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
      CS = card.CI.update([(frame * 10_000_000, msgs)])
      card.rivian.update_state(CS)
      assert CS.canValid or frame < 50, frame
      card.rivian.update_controls(onroad_events())
      _, can_sends = card.CI.apply(CC, frame * 10_000_000)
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
    assert CS.buttonEnable and not CS.carNotReady
    assert not self._state().buttonEnable  # one frame

  def test_declined_press(self):
    for reason in ('notReady', 'lowSpeed'):
      self.ext.CC.engage_request_refused = reason
      CS = self._state()
      assert CS.buttonEnable and CS.carNotReady
      assert not self._state().buttonEnable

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


class TestSelfdrivedFilter(OpenpilotTestCase):
  """The feedback event can show an alert. It can never engage openpilot."""

  def setup_method(self):
    self.truck, _ = make_car(angle=True, check_safety=False)
    self.CP = self.truck.CP

  def _events(self, CS):
    events = Events()
    events.add_from_msg([])
    car_events = CarEvents(self.CP)
    CS_prev = car.CarState.new_message()
    for e in car_events.update(CS, CS_prev, car.CarControl.new_message()).events:
      events.add(e)
    return events

  def _cs(self, **kwargs):
    CS = car.CarState.new_message(**kwargs)
    CS.gearShifter = car.CarState.GearShifter.drive
    CS.cruiseState.available = True
    return CS

  def test_alone_it_is_dropped_and_does_not_engage(self):
    events = self._events(self._cs(buttonEnable=True))
    assert EventName.buttonEnable in events.events
    selfdrived_ext.filter_events(self.CP, events)
    assert EventName.buttonEnable not in events.events
    sm = StateMachine()
    sm.update(events)
    assert sm.state == State.disabled

  def test_with_a_reason_it_shows_the_no_entry_alert(self):
    events = self._events(self._cs(buttonEnable=True, carNotReady=True))
    selfdrived_ext.filter_events(self.CP, events)
    assert EventName.buttonEnable in events.events
    assert events.contains(ET.NO_ENTRY)
    sm = StateMachine()
    sm.update(events)
    assert sm.state == State.disabled
    assert ET.NO_ENTRY in sm.current_alert_types

  def test_other_cars_are_untouched(self):
    for truck in (Truck(angle=False, check_safety=False),):
      events = self._events(self._cs(buttonEnable=True))
      before = list(events.events)
      selfdrived_ext.filter_events(truck.CP, events)
      assert events.events == before
    CP = car.CarParams.new_message(brand="honda", flags=2)
    events = self._events(self._cs(buttonEnable=True))
    before = list(events.events)
    selfdrived_ext.filter_events(CP, events)
    assert events.events == before


MADS_FLAGS = RivianFlags.MADS | RivianFlags.MADS_PAUSE_ON_BRAKE | RivianFlags.MADS_DISENGAGE_ON_BRAKE


class TestMadsParams(OpenpilotTestCase):
  """card puts the MADS setting in the CarParams it publishes, for the car port, selfdrived and the panda alike."""

  def _published(self, **kwargs):
    make_car(check_safety=False, **kwargs)
    with car.CarParams.from_bytes(Params().get("CarParams")) as CP:
      return CP.flags, CP.safetyConfigs[0].safetyParam

  def test_on_by_default_on_the_angle_harness(self):
    flags, safety_param = self._published(angle=True)
    assert flags & MADS_FLAGS == RivianFlags.MADS
    assert safety_param & MADS_FLAGS == RivianSafetyFlags.MADS

  def test_brake_setting(self):
    for mode, expected in ((MADS_REMAIN_ACTIVE, RivianFlags.MADS), (MADS_PAUSE, RivianFlags.MADS | RivianFlags.MADS_PAUSE_ON_BRAKE),
                           (MADS_DISENGAGE, RivianFlags.MADS | RivianFlags.MADS_DISENGAGE_ON_BRAKE)):
      Params().put("RivianMadsSteeringMode", mode)
      flags, safety_param = self._published(angle=True, long_kit=True, alpha_long=True)
      assert flags & MADS_FLAGS == expected
      assert safety_param & MADS_FLAGS == expected

  def test_off(self):
    Params().put_bool("RivianMads", False)
    flags, safety_param = self._published(angle=True)
    assert not flags & MADS_FLAGS
    assert not safety_param & MADS_FLAGS
    with car.CarParams.from_bytes(Params().get("CarParams")) as CP:
      assert Mads.create(CP) is None

  def test_never_without_the_angle_harness(self):
    for long_kit in (False, True):
      assert self._published(angle=False, long_kit=long_kit) == (0, 0)

  def test_not_while_passive(self):
    # openpilot off: the panda stays in no output, and nothing is added to that
    Params().put_bool("OpenpilotEnabledToggle", False)
    truck = Truck(angle=True, check_safety=False)
    Car(CI=truck.CI, RI=RadarInterface(truck.CP))
    with car.CarParams.from_bytes(Params().get("CarParams")) as CP:
      assert CP.passive
      assert CP.safetyConfigs[0].safetyModel == SafetyModel.noOutput
      assert CP.safetyConfigs[0].safetyParam == 0


class MadsDrive:
  """card, selfdrived's two state machines, what controlsd and pandad make of selfdriveState, and the panda, on
  the simulated truck. The panda has to accept every frame card sends."""

  def __init__(self, mode=MADS_REMAIN_ACTIVE, **kwargs):
    Params().put("RivianMadsSteeringMode", mode)
    self.truck, self.card = make_car(angle=True, **kwargs)
    self.safety = self.truck.safety
    with car.CarParams.from_bytes(Params().get("CarParams")) as CP:
      mads = Mads.create(CP)
    assert mads is not None
    self.mads: Mads = mads
    self.car_events = CarEvents(self.truck.CP)
    self.stock = StateMachine()
    self.CS_prev = car.CarState.new_message()
    self.CC = car.CarControl.new_message()
    self.enabled = self.active = False
    self.state = State.disabled
    self.events = Events()
    self.extra_events: tuple = ()   # what the rest of selfdrived adds
    self.corrupted: list = []       # frames on the bus that fail their checks, for the next step only
    self.refused: list = []         # what the panda refused in the last step
    self.refused_total = 0
    self.refused_cycles = 0         # control cycles in which it refused anything
    self.torque = 0.0               # what controlsd asks of the torque channel
    self.accel = 0.0                # and of openpilot longitudinal, while enabled
    self.epas_takes_angle = True    # False: the EPAS never takes the angle request, steering falls back to torque
    self.allow_refused = False      # a refused frame is a test failure unless the test expects it

  def step(self):
    truck, safety = self.truck, self.safety
    frame = truck.frame
    msgs = truck.bus_frames()
    safety.set_timer(frame * 10_000)
    for addr, dat, bus in msgs:
      assert safety.safety_rx_hook(libsafety_py.make_CANPacket(addr, bus, dat)), hex(addr)
    for addr, dat, bus in self.corrupted:
      assert not safety.safety_rx_hook(libsafety_py.make_CANPacket(addr, bus, dat)), hex(addr)
    # card reads the same bus, and what the panda refused to send comes back to it on bus 192
    msgs = msgs + self.corrupted + [(addr, dat, 192) for addr, dat, _ in self.refused]
    self.corrupted = []
    CS = self.card.CI.update([(frame * 10_000_000, msgs)])
    self.card.rivian.update_state(CS)

    # selfdrived
    events = Events()
    if CS.canValid:
      for e in self.car_events.update(CS, self.CS_prev, self.CC).events:
        events.add(e)
      if CS.brakePressed and (not self.CS_prev.brakePressed or not CS.standstill):
        events.add(EventName.pedalPressed)
    else:
      events.add(EventName.canError)
    for e in self.extra_events:
      events.add(e)
    selfdrived_ext.filter_events(self.truck.CP, events)
    self.events = events
    self.mads.add_events(CS, events)
    self.enabled, self.active = self.stock.update(events)
    self.active = self.mads.update(CS, events, self.stock, self.enabled, self.active)
    self.state = self.mads.state(self.stock.state)
    self.CS_prev = CS

    # pandad's two heartbeats at 10 Hz (pandad.cc), the panda's own check of them at 1 Hz
    if frame % 10 == 0:
      safety.safety_heartbeat(self.enabled)
      safety.safety_heartbeat_lateral(self.enabled or self.state != State.disabled)
    if frame % 100 == 0:
      safety.safety_heartbeat_check()

    # controlsd
    self.CC = car.CarControl.new_message()
    self.CC.enabled = self.enabled
    self.CC.latActive = self.active and not CS.steerFaultTemporary and not CS.steerFaultPermanent
    self.CC.actuators.curvature = 0.001
    self.CC.actuators.torque = self.torque
    self.CC.longActive = self.enabled and self.truck.CP.openpilotLongitudinalControl
    self.CC.actuators.accel = self.accel
    self.CC.cruiseControl.cancel = CS.cruiseState.enabled and not self.enabled

    self.card.rivian.update_controls(onroad_events())
    _, can_sends = self.card.CI.apply(self.CC.as_reader(), frame * 10_000_000)
    self.refused = [(addr, bytes(dat), bus) for addr, dat, bus in can_sends
                    if not safety.safety_tx_hook(libsafety_py.make_CANPacket(addr, bus, dat))]
    self.refused_total += len(self.refused)
    self.refused_cycles += bool(self.refused)
    assert self.allow_refused or not self.refused, f"frame {frame}: {[hex(a) for a, _, _ in self.refused]} refused"
    truck.sent = [(a, bytes(d), b) for a, d, b in can_sends]
    steer = truck.sent_values("ACM_SteeringControl")
    if steer["ACM_EacEnabled"] and self.epas_takes_angle:
      truck.eac_status = 2
      truck.angle = steer["ACM_SteeringAngleRequest"]
    elif truck.eac_status == 2:
      truck.eac_status = 1
    truck.frame += 1
    return bool(steer["ACM_EacEnabled"])

  def run(self, frames, steering=None):
    for _ in range(frames):
      steers = self.step()
      if steering is not None:
        assert steers == steering, self.truck.frame

  def stalk_up(self):
    self.truck.stalk = 1
    self.run(5)
    self.truck.stalk = 0
    self.run(5)


class TestMadsEndToEnd(OpenpilotTestCase):
  def test_stalk_on_and_off(self):
    d = MadsDrive()
    d.run(100, steering=False)
    d.stalk_up()
    assert d.active and not d.enabled
    # well past the few seconds the panda waits for openpilot to say it is engaged
    d.run(1000, steering=True)
    assert d.safety.get_controls_allowed_lateral() and not d.safety.get_controls_allowed()
    d.stalk_up()
    assert not d.active and d.state == State.disabled
    # openpilot stopped using the permission, so the panda takes it back
    d.run(400, steering=False)
    assert not d.safety.get_controls_allowed_lateral()
    # and gives it again on the next push
    d.stalk_up()
    d.run(500, steering=True)

  def test_with_acc(self):
    d = MadsDrive()
    d.run(100)
    d.truck.acc = True
    d.run(20)
    assert d.enabled and d.active and d.mads.armed
    d.run(300, steering=True)
    # the driver cancels ACC with the stalk: steering stays, and openpilot is no longer enabled
    d.truck.stalk = 1
    d.run(3, steering=True)
    d.truck.acc = False
    d.run(3, steering=True)
    d.truck.stalk = 0
    d.run(1000, steering=True)
    assert d.active and not d.enabled
    assert not d.safety.get_controls_allowed() and d.safety.get_controls_allowed_lateral()
    # ACC again
    d.truck.acc = True
    d.run(300, steering=True)
    assert d.enabled

  def test_gear_selection_asks_for_nothing_anywhere(self):
    # the stalk pushed up at a stop, creeping, in reverse, or while shifting: neither the panda nor openpilot
    # takes it for a request to steer, and holding it into Drive and up to speed does not make it one
    for speed, gear, gear_request in ((0.0, 4, 4), (1.0, 4, 4), (0.0, 2, 2), (3.0, 2, 2), (10.0, 4, 2), (0.0, 1, 4)):
      d = MadsDrive()
      d.truck.speed, d.truck.gear, d.truck.gear_request = speed, gear, gear_request
      d.run(100)
      d.truck.stalk = 1
      d.run(20, steering=False)
      assert not d.safety.get_controls_allowed_lateral(), (speed, gear, gear_request)
      assert not d.mads.armed
      d.truck.gear = d.truck.gear_request = 4
      d.truck.speed = 15.0
      d.run(300, steering=False)
      assert not d.safety.get_controls_allowed_lateral(), (speed, gear, gear_request)
      assert not d.mads.armed and d.state == State.disabled
      # let go and pushed again, under way in Drive: now it is
      d.truck.stalk = 0
      d.run(5)
      d.stalk_up()
      d.run(300, steering=True)

  def test_a_permission_openpilot_does_not_take_up_lapses(self):
    # openpilot refuses to turn steering on (here: a door is open), the panda granted it
    d = MadsDrive()
    d.run(100)
    d.extra_events = (EventName.doorOpen,)
    d.run(20)
    d.stalk_up()
    assert d.safety.get_controls_allowed_lateral()
    assert not d.mads.armed
    d.run(400, steering=False)
    assert not d.safety.get_controls_allowed_lateral()

  def _steering_only(self, **kwargs):
    d = MadsDrive(**kwargs)
    d.run(100)
    d.stalk_up()
    d.run(300, steering=True)
    assert d.active and not d.enabled
    return d

  def _assert_taken_over(self, d, refused_cycles):
    """Steering has ended with the takeover alert, the panda refused frames for at most that many control
    cycles, and nothing but a new push of the stalk brings steering back."""
    assert not d.active and not d.mads.armed and d.state == State.disabled
    assert EventName.controlsMismatch in d.events.events
    alerts = d.events.create_alerts(d.stock.current_alert_types, [d.truck.CP, d.CS_prev, None, False, 0, None])
    assert "TAKE CONTROL IMMEDIATELY" in [a.alert_text_1 for a in alerts]
    assert not d.safety.get_controls_allowed_lateral()
    # one cycle is the angle request and the status that unlocks it
    assert d.refused_total <= 2 * refused_cycles, d.refused_total
    d.allow_refused = False
    d.run(600, steering=False)
    assert d.state == State.disabled and not d.safety.get_controls_allowed_lateral()
    d.stalk_up()
    d.run(300, steering=True)
    assert d.active and not d.enabled

  def test_transient_invalid_rx(self):
    # one corrupted frame of a message the panda checks. The panda ends steering; card's parser only drops the
    # frame. The panda's refusal of the next steering frame is what tells openpilot.
    d = self._steering_only()
    truck = d.truck
    addr, dat, bus = truck._msg("pt", "ESP_Status", 0, {"ESP_Vehicle_Speed": truck.speed * 3.6, "ESP_Vehicle_Speed_Q": 1})
    d.corrupted = [(addr, bytes([dat[0] ^ 0xFF]) + bytes(dat[1:]), bus)]
    d.allow_refused = True
    d.step()
    assert not d.safety.get_controls_allowed_lateral()
    assert d.refused
    assert not d.step()
    self._assert_taken_over(d, refused_cycles=1)

  def test_speed_disagreement(self):
    # card sees this on the bus itself and stops asking on the same frame the panda ends steering
    d = self._steering_only()
    d.truck.speed_vdm = d.truck.speed + 3.0
    assert not d.step()
    d.truck.speed_vdm = None
    self._assert_taken_over(d, refused_cycles=0)

  def test_permission_lost_in_the_panda(self):
    # nothing on the bus says so: the panda restarted in the same mode, or its own watchdog fired
    d = self._steering_only()
    d.safety.set_controls_allowed_lateral(False)
    d.allow_refused = True
    d.step()
    assert d.refused
    assert not d.step()
    self._assert_taken_over(d, refused_cycles=1)

  def test_permission_lost_with_acc_on(self):
    # With ACC on the panda allows steering on ACC's account, so nothing is refused and nothing shows. When ACC
    # goes off, steering does not stay: one refused cycle, then the takeover alert.
    d = MadsDrive()
    d.run(100)
    d.truck.acc = True
    d.run(300, steering=True)
    d.safety.set_controls_allowed_lateral(False)
    d.run(300, steering=True)
    assert d.enabled
    d.truck.acc = False
    d.allow_refused = True
    d.step()
    assert d.refused
    assert not d.step()
    self._assert_taken_over(d, refused_cycles=1)

  def _with_acc(self, **kwargs):
    d = MadsDrive(**kwargs)
    d.run(100)
    d.truck.acc = True
    d.run(300, steering=True)
    assert d.enabled and d.active and d.mads.armed
    return d

  def _assert_taken_over_with_acc_on(self, d, refused_cycles, alert=True, on_angle=True):
    """Steering and ACC have ended in openpilot with the takeover alert, and the panda refused frames in at most
    that many control cycles. The ACM stays in ACC (this truck ignores the cancel request): nothing that needs
    the panda's permission is sent for as long as it does, and only ACC engaged anew brings anything back."""
    assert not d.enabled and not d.active and not d.mads.armed and d.state == State.disabled
    if alert:
      assert EventName.controlsMismatch in d.events.events
      alerts = d.events.create_alerts(d.stock.current_alert_types, [d.truck.CP, d.CS_prev, None, False, 0, None])
      assert "TAKE CONTROL IMMEDIATELY" in [a.alert_text_1 for a in alerts]
    assert not d.safety.get_controls_allowed() and not d.safety.get_controls_allowed_lateral()
    assert d.refused_cycles <= refused_cycles, d.refused_cycles
    d.allow_refused = False
    for _ in range(600):
      assert not d.step()
      assert d.truck.acc and d.state == State.disabled
      request = d.truck.sent_values("ACM_longitudinalRequest")
      if request is not None:
        assert request["ACM_AccelerationRequest"] == 0
      torque = d.truck.sent_values("ACM_lkaHbaCmd")
      assert (torque["ACM_lkaStrToqReq"], torque["ACM_lkaActToi"]) == (0, 0)
    assert d.refused_cycles <= refused_cycles
    d.truck.acc = False
    d.run(50, steering=False)
    d.truck.acc = True
    d.run(300, steering=True if on_angle else None)
    assert d.enabled and d.active

  def test_speed_disagreement_with_acc_on(self):
    # The panda ends both permissions and the ACM stays in ACC. card sees the disagreement on the bus itself:
    # not one frame is refused (bound: 0 cycles), and openpilot ends steering and ACC at once.
    for kwargs in ({}, {"long_kit": True, "alpha_long": True}):
      d = self._with_acc(**kwargs)
      d.truck.speed_vdm = d.truck.speed + 3.0
      assert not d.step()
      d.truck.speed_vdm = None
      self._assert_taken_over_with_acc_on(d, refused_cycles=0)

  def test_speed_disagreement_that_lasts_with_acc_on(self):
    for kwargs in ({}, {"long_kit": True, "alpha_long": True}):
      d = self._with_acc(**kwargs)
      d.truck.speed_vdm = d.truck.speed + 3.0
      assert not d.step()
      assert EventName.controlsMismatch in d.events.events
      d.run(300, steering=False)
      assert d.state == State.disabled
      d.truck.speed_vdm = None
      self._assert_taken_over_with_acc_on(d, refused_cycles=0, alert=False)

  def test_transient_invalid_rx_with_acc_on(self):
    # One corrupted frame of a message the panda checks, which card's parser only drops. The panda's refusal of
    # that cycle's frames is the only sign: one refused cycle (bound: 1), then nothing more is asked.
    for kwargs in ({}, {"long_kit": True, "alpha_long": True}):
      d = self._with_acc(**kwargs)
      truck = d.truck
      addr, dat, bus = truck._msg("pt", "ESP_Status", 0, {"ESP_Vehicle_Speed": truck.speed * 3.6, "ESP_Vehicle_Speed_Q": 1})
      d.corrupted = [(addr, bytes([dat[0] ^ 0xFF]) + bytes(dat[1:]), bus)]
      d.allow_refused = True
      d.step()
      assert d.refused and d.refused_cycles == 1
      assert not d.step()
      assert not d.refused
      self._assert_taken_over_with_acc_on(d, refused_cycles=1)

  def test_both_permissions_lost_in_the_panda_with_acc_on(self):
    # nothing on the bus says so: the panda restarted in the same mode
    d = self._with_acc()
    d.safety.set_controls_allowed(False)
    d.safety.set_controls_allowed_lateral(False)
    d.allow_refused = True
    d.step()
    assert d.refused
    assert not d.step()
    self._assert_taken_over_with_acc_on(d, refused_cycles=1)

  def test_both_permissions_lost_on_torque_with_acc_on(self):
    # The EPAS never takes the angle, so steering is on the torque channel: the angle request and the status
    # frame ask for nothing, and their refusal cannot show a loss. Both permissions go inside the panda. The
    # first refused torque frame could be the torque limiter's; the probe after it is refused too (bound: 2
    # refused cycles), then the takeover alert and nothing more while the ACM stays in ACC for 6 s.
    for kwargs in ({}, {"long_kit": True, "alpha_long": True}):
      d = MadsDrive(**kwargs)
      d.epas_takes_angle = False
      d.truck.eac_status = 0
      d.torque = 0.5
      d.run(100)
      d.truck.acc = True
      d.run(300, steering=False)
      assert d.enabled and d.active and d.truck.CC.erc.torque_active
      assert d.truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"] > 50
      d.safety.set_controls_allowed(False)
      d.safety.set_controls_allowed_lateral(False)
      d.allow_refused = True
      d.step()
      d.step()
      assert d.refused_cycles == 2
      d.step()
      assert not d.refused
      self._assert_taken_over_with_acc_on(d, refused_cycles=2, on_angle=False)
      assert d.truck.CC.erc.torque_active and d.refused_cycles == 2

  def test_both_permissions_lost_at_zero_torque_with_openpilot_longitudinal(self):
    # Torque channel, the torque asked for exactly zero: no steering frame asks the panda for anything. Both
    # permissions go inside the panda, and the acceleration request is all it refuses. Two refused cycles in a
    # row (bound: 2), then the takeover alert and nothing more while the ACM stays in ACC for 6 s.
    # Accelerating and, separately, braking.
    for accel in (0.5, -1.0):
      d = MadsDrive(long_kit=True, alpha_long=True)
      d.epas_takes_angle = False
      d.truck.eac_status = 0
      d.accel = accel
      d.run(100)
      d.truck.acc = True
      d.run(300, steering=False)
      assert d.enabled and d.active and d.truck.CC.erc.torque_active
      assert d.truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"] == 0
      assert d.truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"] != 0
      d.safety.set_controls_allowed(False)
      d.safety.set_controls_allowed_lateral(False)
      d.allow_refused = True
      d.step()
      assert [a for a, _, _ in d.refused] == [0x160]
      d.step()
      assert d.refused_cycles == 2
      d.step()
      assert not d.refused
      self._assert_taken_over_with_acc_on(d, refused_cycles=2, on_angle=False)
      assert d.refused_cycles == 2

  def test_openpilot_longitudinal_and_acc_ending_go_unnoticed(self):
    # accelerating and braking, then the ACM leaving ACC under each: nothing refused, no takeover
    d = MadsDrive(long_kit=True, alpha_long=True)
    d.run(100)
    for accel in (1.0, -2.0):
      d.accel = accel
      d.truck.acc = True
      d.run(300, steering=True)
      assert d.enabled and d.truck.sent_values("ACM_longitudinalRequest")["ACM_AccelerationRequest"] != 0
      d.truck.acc = False
      d.run(100, steering=True)
      assert not d.enabled and d.active and d.mads.armed
      assert EventName.controlsMismatch not in d.events.events
    assert d.refused_total == 0

  def test_torque_limiter_recovery_with_acc_on_goes_unnoticed(self):
    # a torque frame refused for the panda's own limits, permissions in place: openpilot stays engaged
    d = MadsDrive()
    d.epas_takes_angle = False
    d.truck.eac_status = 0
    d.torque = 0.5
    d.run(100)
    d.truck.acc = True
    d.run(300, steering=False)
    for _ in range(5):
      d.safety.set_desired_torque_last(0)
      d.safety.set_rt_torque_last(0)
      d.allow_refused = True
      d.step()
      assert [a for a, _, _ in d.refused] == [0x120]
      d.allow_refused = False
      d.run(100, steering=False)
      assert d.enabled and d.active and d.mads.armed
      assert EventName.controlsMismatch not in d.events.events
      assert d.truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"] > 50
    assert d.refused_cycles == 5

  def test_loss_and_stalk_push_together(self):
    # the two speed sources disagree as the driver pushes the stalk. The panda grants nothing, card passes no
    # request on, selfdrived arms nothing: no steering-only state, no frame refused
    d = MadsDrive()
    d.run(100)
    d.truck.speed_vdm = d.truck.speed + 3.0
    d.truck.stalk = 1
    for _ in range(5):
      assert not d.step()
      assert not d.active and not d.mads.armed and d.state == State.disabled
    d.truck.stalk = 0
    d.run(5, steering=False)
    assert not d.safety.get_controls_allowed_lateral()
    # pushed while they still disagree: the same
    d.stalk_up()
    assert not d.active and not d.mads.armed
    # They agree again. That brings nothing back; a new, deliberate push does
    d.truck.speed_vdm = None
    d.run(600, steering=False)
    assert not d.mads.armed and d.state == State.disabled
    d.stalk_up()
    d.run(300, steering=True)
    assert d.active and not d.enabled
    assert d.refused_total == 0

  def test_loss_on_the_frame_of_the_push_while_steering(self):
    # steering only; the push that would turn it off comes with a loss: the takeover alert, not the quiet chime
    d = self._steering_only()
    d.truck.speed_vdm = d.truck.speed + 3.0
    d.truck.stalk = 1
    assert not d.step()
    d.truck.speed_vdm = None
    d.truck.stalk = 0
    d.run(5, steering=False)
    assert not d.active and not d.mads.armed and d.state == State.disabled
    assert d.refused_total == 0
    d.run(600, steering=False)
    d.stalk_up()
    d.run(300, steering=True)

  def test_acc_that_openpilot_did_not_engage_and_cannot_cancel(self):
    # Steering only. The ACM goes into ACC, openpilot refuses to engage and asks the ACM to cancel, and the
    # ACM stays in ACC. The panda allowed longitudinal on the ACM entering ACC; its watchdog (upstream's) has
    # to take that back, with steering armed all the while.
    for kwargs in ({}, {"long_kit": True, "alpha_long": True}):
      d = self._steering_only(**kwargs)
      d.extra_events = (EventName.wrongCruiseMode,)
      d.truck.acc = True
      d.step()
      assert d.safety.get_controls_allowed()
      cancels = 0
      for _ in range(1500):
        assert d.step()
        assert not d.enabled and d.active
        cancels += d.truck.sent_values("VDM_AdasSts", 2)["VDM_UserAdasRequest"] == 1
        request = d.truck.sent_values("ACM_longitudinalRequest")
        if request is not None:
          assert (request["ACM_AccelerationRequest"], request["ACM_longInterfaceEnable"]) == (0, 0)
        if d.truck.frame % 100 == 99 and d.truck.frame > 800:
          assert not d.safety.get_controls_allowed(), d.truck.frame
      assert cancels > 0
      assert d.truck.acc
      assert not d.safety.get_controls_allowed()
      assert d.safety.get_controls_allowed_lateral()

  def test_openpilot_stops_reporting_steering(self):
    # selfdrived gone: pandad reports neither heartbeat as engaged (pandad.cc), and the panda ends steering
    d = self._steering_only()
    for _ in range(4):
      d.safety.safety_heartbeat(False)
      d.safety.safety_heartbeat_lateral(False)
      d.safety.safety_heartbeat_check()
    assert not d.safety.get_controls_allowed_lateral()

  def test_reverse_suspends_and_drive_resumes(self):
    d = MadsDrive()
    d.run(100)
    d.stalk_up()
    d.run(100, steering=True)
    d.truck.speed = 0.0
    d.run(50)
    d.truck.gear = d.truck.gear_request = 2  # Reverse
    d.run(1000, steering=False)
    assert d.mads.armed and d.mads.paused and d.state == State.enabled
    # the panda still holds the permission, so steering can come back without the driver asking again
    assert d.safety.get_controls_allowed_lateral()
    d.truck.gear = d.truck.gear_request = 4
    d.truck.speed = 5.0
    d.run(20)
    d.run(300, steering=True)

  def test_brake(self):
    for mode in (MADS_REMAIN_ACTIVE, MADS_PAUSE, MADS_DISENGAGE):
      d = MadsDrive(mode)
      d.run(100)
      d.stalk_up()
      d.run(100, steering=True)
      d.truck.brake = True
      d.run(600, steering=(mode == MADS_REMAIN_ACTIVE))
      assert d.mads.armed == (mode != MADS_DISENGAGE)
      assert d.safety.get_controls_allowed_lateral() == (mode != MADS_DISENGAGE)
      d.truck.brake = False
      d.run(5)
      d.run(300, steering=(mode != MADS_DISENGAGE))

  def test_openpilot_longitudinal_never_accelerates_without_acc(self):
    d = MadsDrive(long_kit=True, alpha_long=True)
    d.run(100)
    d.stalk_up()
    for _ in range(500):
      assert d.step()
      request = d.truck.sent_values("ACM_longitudinalRequest")
      assert (request["ACM_AccelerationRequest"], request["ACM_longInterfaceEnable"]) == (0, 0)

  def test_off_is_the_baseline(self):
    Params().put_bool("RivianMads", False)
    truck, _ = make_car(angle=True)
    assert not truck.CP.flags & MADS_FLAGS
    with car.CarParams.from_bytes(Params().get("CarParams")) as CP:
      assert Mads.create(CP) is None
    truck.run(50)
    truck.stalk = 1
    truck.run(5)
    assert not [be for be in truck.car_state.buttonEvents if be.type == car.CarState.ButtonEvent.Type.lkas]
    assert not truck.safety.get_controls_allowed_lateral()
