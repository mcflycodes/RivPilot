"""RivPilot MADS: selfdrived's lateral state machine (selfdrived/mads_ext.py)."""
from openpilot.cereal import log
from opendbc.car.structs import car
from opendbc.car.rivian.harness import MADS_DISENGAGE, MADS_PAUSE, MADS_REMAIN_ACTIVE, apply_mads
from opendbc.car.rivian.tests.harness_sim import get_params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import ET, Events
from openpilot.selfdrive.selfdrived.mads_ext import LONGITUDINAL_ONLY, Mads
from openpilot.selfdrive.selfdrived.state import ACTIVE_STATES, ENABLED_STATES, SOFT_DISABLE_TIME, StateMachine

EventName = log.OnroadEvent.EventName
State = log.SelfdriveState.OpenpilotState
ButtonType = car.CarState.ButtonEvent.Type
GearShifter = car.CarState.GearShifter


def make_cp(mode=MADS_REMAIN_ACTIVE, mads=True, **kwargs):
  CP = get_params(angle=True, **kwargs)
  apply_mads(CP, mads, mode)
  return CP


class Selfdrived:
  """The part of selfdrived.step() that MADS hooks into."""

  def __init__(self, mode=MADS_REMAIN_ACTIVE):
    mads = Mads.create(make_cp(mode))
    assert mads is not None
    self.mads: Mads = mads
    self.stock = StateMachine()
    self.enabled = self.active = False
    self.events = Events()

  def step(self, *names, stalk=False, lost=False, speed=20.0, gear=GearShifter.drive, brake=False, standstill=False):
    CS = car.CarState.new_message(vEgo=speed, gearShifter=gear, brakePressed=brake, standstill=standstill)
    if stalk:
      CS.buttonEvents = [car.CarState.ButtonEvent(pressed=True, type=ButtonType.lkas)]
    if lost:
      CS.buttonEvents = [car.CarState.ButtonEvent(pressed=False, type=ButtonType.lkas)]
    self.events = Events()
    for name in names:
      self.events.add(name)
    if brake:
      self.events.add(EventName.pedalPressed)
    self.enabled, self.active = self.stock.update(self.events)
    self.active = self.mads.update(CS.as_reader(), self.events, self.stock, self.enabled, self.active)
    return self.active

  @property
  def state(self):
    return self.mads.state(self.stock.state)

  @property
  def alert_types(self):
    return self.stock.current_alert_types

  def arm(self):
    assert self.step(stalk=True)
    assert self.step()
    return self


class TestCreate(OpenpilotTestCase):
  def test_only_a_rivian_on_the_angle_harness_with_mads_on(self):
    assert Mads.create(make_cp()) is not None
    assert Mads.create(make_cp(mads=False)) is None
    assert Mads.create(get_params()) is None
    assert Mads.create(get_params(long_kit=True)) is None
    # another brand whose own flags happen to have the same bits set
    assert Mads.create(car.CarParams.new_message(brand="honda", flags=2 | 8)) is None

  def test_reads_the_published_car_params(self):
    with car.CarParams.from_bytes(make_cp(MADS_PAUSE).to_bytes()) as CP:
      mads = Mads.create(CP)
    assert mads is not None and mads.pause_on_brake and not mads.disengage_on_brake


class TestUpstreamIsUnchanged(OpenpilotTestCase):
  """pandad, driver monitoring, the UI and hardwared read `enabled or active`, or `state` not disabled, so that
  steering without ACC counts as engaged. Upstream those are the same test as `enabled` alone."""

  def test_active_or_not_disabled_means_enabled(self):
    states = set(State.schema.enumerants.values())
    assert set(ENABLED_STATES) == states - {State.disabled}
    assert set(ACTIVE_STATES) <= set(ENABLED_STATES)

  def test_state_machine_never_reports_active_without_enabled(self):
    sm = StateMachine()
    for names in ((EventName.pcmEnable,), (), (EventName.steerOverride,), (EventName.overheat,), (), (EventName.pcmDisable,), (),
                  (EventName.pcmEnable, EventName.preEnableStandstill), (EventName.preEnableStandstill,), (), (EventName.canError,)):
      events = Events()
      for name in names:
        events.add(name)
      enabled, active = sm.update(events)
      assert enabled or not active
      assert enabled == (sm.state != State.disabled)


class TestSteeringWithoutAcc(OpenpilotTestCase):
  def test_nothing_until_asked(self):
    sd = Selfdrived()
    for _ in range(10):
      assert not sd.step()
    assert sd.state == State.disabled
    assert not sd.mads.armed

  def test_stalk_turns_steering_on_and_off(self):
    sd = Selfdrived()
    assert sd.step(stalk=True)
    # openpilot is not enabled: controlsd steers on active and accelerates on enabled
    assert not sd.enabled
    assert sd.state == State.enabled
    assert ET.ENABLE in sd.alert_types and EventName.pcmEnable in sd.events.events  # the engage chime
    assert sd.step()
    assert ET.WARNING in sd.alert_types  # steering warnings show while it steers
    assert not sd.step(stalk=True)
    assert sd.state == State.disabled
    assert ET.USER_DISABLE in sd.alert_types and EventName.pcmDisable in sd.events.events  # the disengage chime
    assert not sd.step()
    assert sd.alert_types == [ET.PERMANENT]

  def test_comes_on_with_acc_and_stays_when_acc_goes(self):
    sd = Selfdrived()
    assert sd.step(EventName.pcmEnable)
    assert sd.enabled and sd.mads.armed
    assert sd.step()
    for name in (EventName.pcmDisable, EventName.buttonCancel):
      sd = Selfdrived()
      sd.step(EventName.pcmEnable)
      assert sd.step(name)
      assert not sd.enabled
      assert sd.state == State.enabled
      assert ET.USER_DISABLE in sd.alert_types  # ACC going off still chimes
      assert sd.step()

  def test_stalk_with_acc_on_is_not_a_toggle(self):
    # the car port does not report it with ACC on. Even if it did, it would change nothing
    sd = Selfdrived()
    sd.step(EventName.pcmEnable)
    assert sd.step(stalk=True)
    assert sd.enabled and sd.mads.armed

  def test_what_refuses_openpilot_refuses_steering(self):
    for name in (EventName.doorOpen, EventName.seatbeltNotLatched, EventName.wrongGear, EventName.calibrationInvalid, EventName.canError):
      sd = Selfdrived()
      assert not sd.step(name, stalk=True), name
      assert not sd.mads.armed
      assert ET.NO_ENTRY in sd.alert_types

  def test_acc_only_conditions_do_not_touch_steering(self):
    for name in sorted(LONGITUDINAL_ONLY - {EventName.pcmEnable, EventName.buttonEnable}):
      sd = Selfdrived().arm()
      for _ in range(int(2 * SOFT_DISABLE_TIME / DT_CTRL)):
        assert sd.step(name), name
      assert sd.state == State.enabled
      # and none of them stops it coming on
      sd = Selfdrived()
      assert sd.step(name, stalk=True), name

  def test_an_engage_event_alone_never_turns_steering_on(self):
    # only openpilot actually enabling does, or the stalk
    sd = Selfdrived()
    assert not sd.step(EventName.buttonEnable, EventName.doorOpen)
    assert not sd.enabled and not sd.mads.armed

  def test_immediate_disable(self):
    sd = Selfdrived().arm()
    assert not sd.step(EventName.canError)
    assert sd.state == State.disabled
    assert ET.IMMEDIATE_DISABLE in sd.alert_types
    # it does not come back by itself
    assert not sd.step()

  def test_soft_disable(self):
    sd = Selfdrived().arm()
    frames = int(SOFT_DISABLE_TIME / DT_CTRL)
    for i in range(frames):
      assert sd.step(EventName.overheat), i
      assert sd.state == State.softDisabling
      assert ET.SOFT_DISABLE in sd.alert_types
      # the countdown the alert shows
      assert sd.stock.soft_disable_timer == frames - i
    assert not sd.step(EventName.overheat)
    assert sd.state == State.disabled

  def test_driver_steering_is_an_override_not_an_end(self):
    sd = Selfdrived().arm()
    assert sd.step(EventName.steerOverride)
    assert sd.state == State.overriding
    assert sd.step()
    assert sd.state == State.enabled

  def test_state_follows_openpilot_while_it_is_enabled(self):
    sd = Selfdrived()
    sd.step(EventName.pcmEnable)
    sd.step(EventName.steerOverride)
    assert sd.stock.state == State.overriding and sd.state == State.overriding
    for state in ENABLED_STATES:
      assert sd.mads.state(state) == state


class TestPause(OpenpilotTestCase):
  """Suspended, not ended: no alert, and steering returns by itself."""

  def _paused(self, sd, *names, **kwargs):
    for _ in range(int(2 * SOFT_DISABLE_TIME / DT_CTRL)):
      assert not sd.step(*names, **kwargs)
      # still engaged as far as the panda's heartbeat goes, and nothing to show
      assert sd.state == State.enabled and sd.mads.armed and sd.mads.paused
      assert sd.alert_types == [ET.PERMANENT]
    assert sd.step()
    assert not sd.mads.paused

  def test_reverse_and_park(self):
    self._paused(Selfdrived().arm(), EventName.wrongGear, EventName.reverseGear, gear=GearShifter.reverse, speed=1.0)
    self._paused(Selfdrived().arm(), EventName.wrongGear, gear=GearShifter.park, speed=0.0, standstill=True)

  def test_out_of_drive_at_speed_is_a_fault(self):
    sd = Selfdrived().arm()
    sd.step(EventName.wrongGear, gear=GearShifter.neutral, speed=20.0)
    assert sd.state == State.softDisabling and not sd.mads.paused

  def test_door_and_seatbelt_at_a_stop(self):
    for name in (EventName.doorOpen, EventName.seatbeltNotLatched):
      self._paused(Selfdrived().arm(), name, speed=0.0, standstill=True)
      sd = Selfdrived().arm()
      sd.step(name)
      assert sd.state == State.softDisabling, name

  def test_parking_brake_is_not_a_suspension(self):
    # the Rivian car port has no parking brake signal and never raises this. If it ever does, it is upstream's
    sd = Selfdrived().arm()
    sd.step(EventName.parkBrake)
    assert not sd.mads.paused

  def test_not_while_acc_is_on(self):
    # with ACC on these are openpilot's own disengagements, for steering too
    sd = Selfdrived()
    sd.step(EventName.pcmEnable)
    sd.step(EventName.doorOpen, speed=0.0, standstill=True)
    assert sd.stock.state == State.softDisabling and sd.mads.lateral.state == State.softDisabling
    assert not sd.mads.paused


class TestBrake(OpenpilotTestCase):
  def test_leaves_steering_on(self):
    sd = Selfdrived(MADS_REMAIN_ACTIVE).arm()
    for _ in range(300):
      assert sd.step(brake=True)
    assert sd.step(stalk=True, brake=True) is False  # the stalk still turns it off

  def test_suspends_steering(self):
    sd = Selfdrived(MADS_PAUSE).arm()
    for _ in range(300):
      assert not sd.step(brake=True)
      assert sd.mads.armed and sd.mads.paused
    assert sd.step()

  def test_ends_steering(self):
    sd = Selfdrived(MADS_DISENGAGE).arm()
    assert not sd.step(brake=True)
    assert sd.state == State.disabled
    assert ET.USER_DISABLE in sd.alert_types
    # not back when the pedal comes up, and no turning it on with the pedal down
    assert not sd.step()
    assert not sd.step(stalk=True, brake=True)
    assert not sd.mads.armed
    assert sd.step(stalk=True)

  def test_ends_steering_with_acc(self):
    sd = Selfdrived(MADS_DISENGAGE)
    sd.step(EventName.pcmEnable)
    assert not sd.step(EventName.pcmDisable, brake=True)
    assert not sd.enabled and not sd.mads.armed

  def test_enabled_is_never_set_by_mads(self):
    for mode in (MADS_REMAIN_ACTIVE, MADS_PAUSE, MADS_DISENGAGE):
      sd = Selfdrived(mode)
      for stalk, brake in ((True, False), (False, False), (False, True), (False, False), (True, False), (True, False)):
        sd.step(stalk=stalk, brake=brake)
        assert not sd.enabled
        assert sd.stock.state == State.disabled


class TestPermissionLost(OpenpilotTestCase):
  """The car port reports the panda's permission to steer without ACC being lost as an lkas button release."""

  def test_ends_steering_at_once_with_the_takeover_alert(self):
    sd = Selfdrived().arm()
    assert not sd.step(lost=True)
    assert sd.state == State.disabled and not sd.mads.armed
    assert EventName.controlsMismatch in sd.events.events
    assert ET.IMMEDIATE_DISABLE in sd.alert_types
    alerts = sd.events.create_alerts(sd.alert_types, [None, None, None, False, 0, None])
    assert [a.alert_text_1 for a in alerts if a.event_type == ET.IMMEDIATE_DISABLE] == ["TAKE CONTROL IMMEDIATELY"]
    # not the chime for the driver turning it off
    assert EventName.pcmDisable not in sd.events.events

  def test_stays_off_until_asked_for_again(self):
    sd = Selfdrived().arm()
    sd.step(lost=True)
    for _ in range(500):
      assert not sd.step()
      assert sd.state == State.disabled
      assert EventName.controlsMismatch not in sd.events.events
    assert sd.step(stalk=True)
    assert sd.mads.armed

  def test_while_suspended(self):
    sd = Selfdrived().arm()
    sd.step(EventName.wrongGear, gear=GearShifter.reverse, speed=0.0, standstill=True)
    assert sd.mads.paused
    sd.step(EventName.wrongGear, lost=True, gear=GearShifter.reverse, speed=0.0, standstill=True)
    assert not sd.mads.armed
    # back in Drive it does not come back by itself
    assert not sd.step()

  def test_while_soft_disabling(self):
    sd = Selfdrived().arm()
    sd.step(EventName.doorOpen)
    assert sd.state == State.softDisabling
    sd.step(EventName.doorOpen, lost=True)
    assert sd.state == State.disabled

  def test_with_acc_on_steering_ends_with_acc(self):
    sd = Selfdrived()
    sd.step(EventName.pcmEnable)
    assert sd.step() and sd.mads.armed
    # nothing is said and openpilot goes on as upstream would
    assert sd.step(lost=True)
    assert sd.enabled and not sd.mads.armed
    assert EventName.controlsMismatch not in sd.events.events
    assert sd.step()
    # ACC off: steering goes with it
    assert not sd.step(EventName.pcmDisable)
    assert sd.state == State.disabled
    assert not sd.mads.alerts

  def test_nothing_to_lose(self):
    sd = Selfdrived()
    assert not sd.step(lost=True)
    assert not sd.events.events


class TestAccOffNotice(OpenpilotTestCase):
  def _acc_then_off(self, mode=MADS_REMAIN_ACTIVE, **kwargs):
    sd = Selfdrived(mode)
    sd.step(EventName.pcmEnable)
    sd.step()
    assert not sd.mads.alerts
    sd.step(EventName.pcmDisable, **kwargs)
    return sd

  def test_said_once_when_acc_goes_off_and_steering_stays(self):
    sd = self._acc_then_off()
    assert sd.active and not sd.enabled
    assert [(a.alert_text_1, a.alert_text_2) for a in sd.mads.alerts] == [("Cruise Off", "Steering Stays On")]
    # the chime is upstream's for ACC going off
    assert ET.USER_DISABLE in sd.alert_types
    sd.step()
    assert not sd.mads.alerts

  def test_alert_manager_shows_it(self):
    from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
    sd = self._acc_then_off()
    AM = AlertManager()
    AM.add_many(0, list(sd.mads.alerts))
    AM.process_alerts(0, set())
    assert AM.current_alert.alert_text_2 == "Steering Stays On"
    AM.process_alerts(int(3. / DT_CTRL) + 1, set())
    assert AM.current_alert.alert_text_2 == ""

  def test_not_when_steering_goes_too(self):
    sd = self._acc_then_off(MADS_DISENGAGE, brake=True)
    assert not sd.active and not sd.mads.alerts
    sd = self._acc_then_off(MADS_PAUSE, brake=True)
    assert not sd.active and not sd.mads.alerts

  def test_not_for_steering_alone(self):
    sd = Selfdrived().arm()
    for _ in range(5):
      sd.step()
      assert not sd.mads.alerts
