"""RivPilot MADS: steering that stays on without the car's cruise control (opendbc/car/rivian/mads.py).

Nothing here exists for any car but a Rivian on the xnor angle harness with MADS on: create() returns None
and selfdrived runs exactly as upstream.

No message changes. Steering without ACC is published with fields selfdriveState already has:

  ACC and steering (upstream)   enabled, active, state as upstream
  steering only                 active and state from the lateral state machine below, enabled False
  steering only, suspended      state stays, active False: gear, door, seatbelt, or the brake pedal

controlsd steers on `active` and accelerates on `enabled`, so it needs no change. The lateral state machine
is a second instance of selfdrived's own, fed the same events minus the ones that only concern ACC.

The panda can take its permissions back at any time. The car port sees that, stops asking on the same frame
and reports it as an lkas button release (opendbc/car/rivian/mads.py). That comes before anything else in the
same frame: it ends steering, and ACC with it if ACC is on, at once with the takeover alert, and nothing is
turned on by a stalk push or by ACC coming on in that frame. After it only a new push of the stalk, or ACC
engaged anew, turns steering on again.

ACC going off while steering stays on is said to the driver with an alert made here, because upstream has no
event for it. The UI shows steering alone in a color of its own (ui/ui_state.py).
"""
from openpilot.cereal import log
from opendbc.car import structs
from opendbc.car.rivian.values import RivianFlags
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Events, Priority, VisualAlert
from openpilot.selfdrive.selfdrived.state import StateMachine, State

EventName = log.OnroadEvent.EventName
ButtonType = structs.CarState.ButtonEvent.Type
GearShifter = structs.CarState.GearShifter

# These end, refuse or modify ACC. Steering has its own on and off.
LONGITUDINAL_ONLY = frozenset((
  EventName.pcmEnable, EventName.buttonEnable, EventName.pcmDisable, EventName.buttonCancel, EventName.pedalPressed,
  EventName.wrongCruiseMode, EventName.belowEngageSpeed, EventName.speedTooLow, EventName.cruiseDisabled,
  EventName.preEnableStandstill, EventName.manualRestart, EventName.resumeRequired, EventName.gasPressedOverride,
))

GEAR_PAUSE_SPEED = 2.5  # m/s. Out of Drive below this is parking or a three-point turn, above it a fault


ACC_OFF_NOTICE = "madsCruiseOff"


def acc_off_alert() -> Alert:
  """ACC has gone off and steering has not. The chime is the one for ACC going off, which the event that ended it
  plays; this is the text that says what is left."""
  alert = Alert("Cruise Off", "Steering Stays On", AlertStatus.normal, AlertSize.mid, Priority.LOW, VisualAlert.none, AudibleAlert.none, 3.)
  alert.alert_type = f"{ACC_OFF_NOTICE}/permanent"
  # a type of its own, so that it can be taken down when it is no longer true (Mads.clear_alert_types)
  alert.event_type = ACC_OFF_NOTICE
  return alert


class Mads:
  @staticmethod
  def create(CP: structs.CarParams) -> 'Mads | None':
    if CP.brand != "rivian" or not (CP.flags & RivianFlags.ANGLE_HARNESS) or not (CP.flags & RivianFlags.MADS):
      return None
    return Mads(CP)

  def __init__(self, CP: structs.CarParams) -> None:
    self.disengage_on_brake = bool(CP.flags & RivianFlags.MADS_DISENGAGE_ON_BRAKE)
    self.pause_on_brake = bool(CP.flags & RivianFlags.MADS_PAUSE_ON_BRAKE)
    self.lateral = StateMachine()
    self.paused = False
    self.enabled_prev = False
    self.alerts: list[Alert] = []  # for selfdrived to show, this frame
    self.clear_alert_types: set[str] = set()  # and to take down

  @property
  def armed(self) -> bool:
    return self.lateral.state != State.disabled

  def state(self, stock_state):
    """What selfdriveState.state says. Not disabled while steering is on or suspended, which is also what keeps
    the panda's permission alive (pandad's heartbeat)."""
    return self.lateral.state if stock_state == State.disabled else stock_state

  @staticmethod
  def permission_lost(CS: structs.CarState) -> bool:
    return any(be.type == ButtonType.lkas and not be.pressed for be in CS.buttonEvents)

  def add_events(self, CS: structs.CarState, events: Events) -> None:
    """Runs before selfdrived's own state machine. The panda has taken its permissions back: openpilot's own
    event for the panda and openpilot disagreeing, which ends whatever is on at once and refuses anything that
    would come on in this frame."""
    if self.permission_lost(CS):
      events.add(EventName.controlsMismatch)

  def update(self, CS: structs.CarState, events: Events, stock: StateMachine, enabled: bool, active: bool) -> bool:
    """Runs right after selfdrived's own state machine. Returns selfdriveState.active."""
    braking = CS.brakePressed or CS.regenBraking
    lost = self.permission_lost(CS)
    # the car port reports the stalk pushed up one detent with ACC off, in Drive and moving, as an lkas press.
    # Never together with a loss, and if it ever were, the loss comes first
    toggle = not enabled and not lost and any(be.type == ButtonType.lkas and be.pressed for be in CS.buttonEvents)
    self.alerts = []

    lat_events = Events()
    lat_events.events = [e for e in events.events if e not in LONGITUDINAL_ONLY]
    self.paused = self.armed and not enabled and self._pause(CS, lat_events, braking)

    was_armed = self.armed
    if lost:
      # Ends at once, whatever else is going on, and nothing comes on. add_events has put the event in already
      if EventName.controlsMismatch not in lat_events.events:
        lat_events.add(EventName.controlsMismatch)
    elif was_armed:
      if toggle or (self.disengage_on_brake and braking and EventName.pedalPressed in events.events):
        lat_events.add(EventName.pcmDisable)
    elif (toggle or (enabled and not self.enabled_prev)) and not (self.disengage_on_brake and braking):
      # steering comes on with ACC, or on its own with the stalk. Anything that would refuse openpilot refuses it
      lat_events.add(EventName.pcmEnable)
    was_enabled = self.enabled_prev
    self.enabled_prev = enabled

    _, lat_active = self.lateral.update(lat_events)

    if not enabled:
      # the chime for steering going on or off by itself
      if self.armed != was_armed and not lost:
        events.add(EventName.pcmEnable if self.armed else EventName.pcmDisable)
      if self.armed and was_enabled and not self.paused:
        self.alerts.append(acc_off_alert())
      # selfdrived builds its alerts from its own state machine: lend it the lateral one's while ACC is off
      types = [t for t in self.lateral.current_alert_types if not (self.paused and t == ET.WARNING)]
      stock.current_alert_types += [t for t in types if t not in stock.current_alert_types]
      if stock.state == State.disabled:
        stock.soft_disable_timer = self.lateral.soft_disable_timer

    # "Steering Stays On" is true only while it does: not once the driver turns it off, it is suspended or
    # ended, or ACC is on again
    steering_only = self.armed and not enabled and not self.paused
    self.clear_alert_types = set() if steering_only else {ACC_OFF_NOTICE}

    return active or (lat_active and not self.paused)

  def _pause(self, CS: structs.CarState, lat_events: Events, braking: bool) -> bool:
    """Steering without ACC is suspended, without an alert, and comes back by itself. The events that would
    otherwise end it are taken off the lateral state machine's list for as long as that lasts."""
    silent = set()
    if CS.gearShifter == GearShifter.reverse or CS.vEgo < GEAR_PAUSE_SPEED:
      silent |= {EventName.wrongGear, EventName.reverseGear} & set(lat_events.events)
    if CS.standstill:
      silent |= {EventName.doorOpen, EventName.seatbeltNotLatched} & set(lat_events.events)
    lat_events.events = [e for e in lat_events.events if e not in silent]
    return bool(silent) or (self.pause_on_brake and braking)
