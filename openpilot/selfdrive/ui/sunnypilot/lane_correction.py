"""
RivPilot: the lane centering switch on the device's own screens, and lane centering's own settings on the screen
that customizes it.

Lane centering is chosen while parked. It is on only where it was turned on: a press while parked is the one way
a screen stores it on, and nothing else in this build does for the screen. A switch that is on can always be
turned off, while parked. The switch shows on only for a stored on that has the record of such a choice beside
it (lane_correction.CHOICE_KEY in the controls library): a switch stored on without it, as an earlier build's
default left it, is not running and shows as off. So does one that is on beside its record with a setting of its
own missing or not usable: the steering process does not select it either, and the next start stores it off.

An earlier build had a second switch, Blendful, and this build has none. Where the file that build stored it in
is still in the settings store and does not say off, lane centering is not running and cannot be turned on: with
both on neither ran there, and its going away must not start one. The next start settles that and stores lane
centering off (lane_correction.settle_at_start in the controls library), so the screen says to restart, and the
switch can be turned on after that.

Where lane centering had to be stored off and could not be, it is held off until a start settles it
(lane_correction.HOLD_KEY). So it is where the steering process found, during a drive, that the parked choice was
not whole any more: its switch or its record gone, or a setting of its own missing or not usable. It is not
running then, shows as off and cannot be turned on, and the screen says to restart, as for a leftover.

The screen's own loop never waits for the settings store. What it shows is read without waiting, and a press is
handed to a thread of its own, which stores it and reads it back. The switch shows what is stored, so it moves
when the press has landed and not before, and a press that did not land leaves it where it was. One that could
not be read back is not taken either way: the switch shows what the store holds as soon as it can be read.

Lane centering's own settings (TUNING_KEYS: everything it reads but its main switch) are stored the same way,
whatever the car: parked-only, the control's own write handed to that thread (ThroughPress), parked asked last of
all and straight before the write, and the control showing what is stored, whoever stored it. They are locked
by the device state as well as by the screen's own drive state, which says parked until it has seen the
ignition: a drive the device has started locks them at once.

Lane centering is not shown on a car other than a Rivian, and never runs there.
"""
import os
import queue
import threading
import time
from typing import Any

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS, tuning_value
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import PARKED_FRESH, parked_by_device  # noqa: F401
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CENTERING_KEY, UNCONFIRMED, Outcome, configuration, store_value, \
                                                                         stored_now, turn_off, turn_on

LEFTOVER = "A setting an earlier build left is still stored, so Lane Centering is not running and cannot be turned on. " + \
           "Restart the device while parked, then turn it on."
HELD = "Lane Centering is held off and cannot be turned on: its setting could not be saved as off, or was found incomplete " + \
       "during a drive. Restart the device while parked, then turn it on."
PARKED_KEY = "IsOffroad"  # the store's own record that no drive has started, which the manager keeps

_shown: tuple[bool | None, bool | None] = (None, None)  # the pair last read, shown while the store is busy
_held: bool = False  # whether lane centering was held off in that same reading


def is_rivian() -> bool:
  return ui_state.CP is not None and ui_state.CP.brand == "rivian"


def pair() -> tuple[bool | None, bool | None]:
  """What an earlier build left and lane centering, as stored, for the screen to show, read without waiting.
  Lane centering is on only for its switch stored on as a parked choice with nothing holding it off and all
  seven of its own settings usable, read at the same moment: what the steering process selects
  (lane_correction.Configuration.pair). While something is being stored the pair read last is shown. One that
  cannot be read is None, which shows as off and allows nothing."""
  global _shown, _held
  held = configuration(ui_state.params)
  if held is not None:
    _shown, _held = held.pair, held.read.held
  return _shown


def held() -> bool:
  """Lane centering is held off until a start settles it, by the reading the pair shown came from."""
  pair()
  return _held


def stored_on() -> bool:
  return pair()[1] is True


def _may_turn_on() -> bool:
  """Only while what an earlier build left is known to be not there or off, and nothing holds lane centering off:
  not known is not off."""
  return pair()[0] is False and not _held


def changeable() -> bool:
  """Only while parked, off to on only with nothing an earlier build left in the way, and not while a press is
  still being stored."""
  return ui_state.is_offroad() and not presses.busy() and (stored_on() or _may_turn_on())


def _leftover_in_the_way() -> bool:
  """What an earlier build left is in the store and is not plainly off: on, or there and not readable while the
  switch beside it is. A store that could not be read at all says nothing of it."""
  retired, centering = pair()
  return retired is True or (retired is None and centering is not None)


def _held_off() -> bool:
  """Held off until a start settles it, in a store that could be read: one that could not says nothing of it."""
  retired, centering = pair()
  return _held and (retired is not None or centering is not None)


def notice() -> str:
  """What to tell the driver beside the switch. Empty when there is nothing to say."""
  return LEFTOVER if _leftover_in_the_way() else HELD if _held_off() else ""


def short_notice() -> str:
  """The same, for the small screen's one line beside the switch."""
  return "restart while parked" if _leftover_in_the_way() or _held_off() else ""


def refused(turning_on: bool) -> bool:
  """Whether a press may not go through, by what the screen knows: while driving, or off to on while an earlier
  build's leftover is not known to be out of the way or lane centering is held off. The screens also lock the
  switch, from the stored values, but those can change between two frames. What is asked here is asked again, of
  the store, right before anything is stored."""
  return bool(not ui_state.is_offroad() or (turning_on and not _may_turn_on()))


def device() -> tuple[bool, float] | None:
  """The device state the screen's own loop last received: whether a drive has started, and how many seconds ago
  it arrived. None when there is none to go by: never received, no longer arriving, or marked invalid."""
  sm = ui_state.sm
  if not sm.seen["deviceState"] or not sm.alive["deviceState"] or not sm.valid["deviceState"]:
    return None
  return bool(sm["deviceState"].started), time.monotonic() - sm.recv_time["deviceState"]


def parked_shown() -> bool:
  """Parked, by what the screen's own loop last received, reading no file and waiting for nothing: a device state
  that is valid and fresh and says no drive has started, and the screen's own drive state. The screen's own says
  parked until it has seen the ignition as well, so a drive the device has already started is told from the
  device state. None to go by is not parked."""
  try:
    return parked_by_device(device()) and bool(ui_state.is_offroad())
  except Exception:
    return False


def parked_now(params) -> bool:
  """The last thing asked before each write of the switch, or of one of lane centering's own settings, on the thread
  that makes it, and it waits for nothing: parked, by IsOffroad read from the store as exactly on, and then by a
  device state that is valid and fresh and by the screen's own drive state, which are looked at last
  (parked_shown). Everything a write has to wait for comes before this (store), so a drive that starts during
  any of that is seen here. A screen whose loop has stopped has no fresh device state, and stores nothing."""
  try:
    if stored_now(params, PARKED_KEY) is not True:
      return False
    return parked_shown()
  except Exception:
    return False


class Presses:
  """The presses on the switch and on lane centering's own settings, stored one at a time and in the order
  they were made, on a thread of their own: storing one waits for other writers and for the disk, and the screen's
  loop must not."""
  def __init__(self):
    self._begin()

  def _begin(self) -> None:
    self._pid = os.getpid()
    self._queue: queue.Queue = queue.Queue()
    self._idle = threading.Condition()
    self._waiting = 0
    self._thread: threading.Thread | None = None
    self.results: list[tuple[str, Any, Outcome]] = []  # the last few: the setting, what it was pressed to, what became of it

  def submit(self, params, key: str, state: Any) -> None:
    if self._pid != os.getpid():  # a process forked off this one has no thread, and may have its locks as they were
      self._begin()
    with self._idle:
      self._waiting += 1
    self._queue.put((params, key, state))
    if self._thread is None or not self._thread.is_alive():
      self._thread = threading.Thread(target=self._run, name="lane_correction_presses", daemon=True)
      self._thread.start()

  def busy(self) -> bool:
    return self._pid == os.getpid() and self._waiting > 0

  def wait(self, timeout: float | None = None) -> bool:
    """Until every press made so far has been dealt with. For a caller that may wait: never the screen's loop."""
    with self._idle:
      return self._idle.wait_for(lambda: self._waiting == 0, timeout)

  def _run(self) -> None:
    while True:
      params, key, state = self._queue.get()
      try:
        outcome = store(params, key, state)
      except Exception:
        outcome = UNCONFIRMED  # of a press that broke off no one knows how far it got
      finally:
        del self.results[:-7]
        self.results.append((key, state, outcome))
        with self._idle:
          self._waiting -= 1
          self._idle.notify_all()


def store(params, key: str, state: Any) -> Outcome:
  """One press, stored: on the presses' thread, whichever way the switch was pressed. Parked is asked last of all
  and straight before the write (parked_now). Turning lane centering on goes through turn_on, the one thing that
  stores it on: in the turn a remote write takes for the same thing, with what an earlier build left read as
  out of the way and all seven of lane centering's own settings read as usable first, which may wait, and parked
  asked after it. What became of the write, as turn_on and turn_off tell it: confirmed only when the value was
  read back from the store. One of lane centering's own settings is stored as the value it was pressed to,
  parked asked the same way and the value read back the same way (store_value), and only where storing it can
  make nothing read as a choice at a later start that is none now. Nothing else is stored from here."""
  def parked() -> bool:
    return parked_now(params)

  if key in TUNING_KEYS:
    return store_value(params, key, state, parked)
  if key != CENTERING_KEY:
    raise ValueError(key)
  return turn_on(params, parked) if state else turn_off(params, parked)


presses = Presses()


class OwnWrite:
  """The store the lane centering switch writes its own value to, and reads it from. A switch calls back when it
  is pressed, and afterwards stores the value it was pressed to. The press is stored by the presses' thread
  alone, under the lock, and that is the only write a screen makes of it: the switch's own, made with a value
  that was judged earlier, could land after a remote change and undo it, and would store on without asking that
  the car is parked. It is dropped here, on every car. A switch also reads its own value when it is made and
  when its panel is shown. What it is given is what the screen shows everywhere else (stored_on): the switch
  file alone says on for a switch that is no choice, or that is held off."""
  def __init__(self, params):
    self._params = params

  def put_bool(self, key: str, value: bool, block: bool = False) -> None:
    if key == CENTERING_KEY:
      return
    self._params.put_bool(key, value, block)

  def get_bool(self, key: str, *args, **kwargs) -> bool:
    if key == CENTERING_KEY:
      return stored_on()
    return self._params.get_bool(key, *args, **kwargs)

  def __getattr__(self, name):
    return getattr(self._params, name)


def only_through_press(switch) -> None:
  """For the widget that stores the switch's value: press() is the only thing that stores it."""
  switch.params = OwnWrite(switch.params)


def press(state: bool) -> bool:
  """The switch was pressed to `state`. Called before the switch comes to store its own value, and returns what
  the switch has to show. This is the only place a screen stores the setting (see OwnWrite), and it does not
  store it here: a press that may go through by what the screen knows is handed to the presses' thread, and the
  screen's loop goes on. What comes back is what is stored now, which is what the switch goes on showing until
  the press has landed and been read back. A press that may not go through, or does not land, leaves what is
  stored as it was."""
  if not refused(state):
    presses.submit(ui_state.params, CENTERING_KEY, state)
  return stored_on()


# ***** lane centering's own settings *****

def tuning_changeable() -> bool:
  """Whether the controls for lane centering's own settings take a touch: only while parked, by the device state
  and the screen's own (parked_shown), and not while a press is still being stored. What is asked here is asked
  again, with the stored parked record, right before anything is stored."""
  return parked_shown() and not presses.busy()


def tuning_stored(params, key: str) -> Any:
  """What is stored for one of lane centering's own settings, as lane centering itself reads it: through the
  store, which gives the declared default for one that was never stored or cannot be made sense of. It is read
  without waiting. None when even that could not be had."""
  try:
    return params.get(key, return_default=True)
  except Exception:
    return None


def tuning_shown(params, key: str) -> float:
  """What a control for one of lane centering's numbers has to show: what lane centering uses for what is stored
  (tuning_value), so a stored value that is no number shows as the default in use and not as what was shown
  before, and one far outside the range shows as the end of the range it is held to."""
  return tuning_value(key, tuning_stored(params, key))


class ThroughPress:
  """The store a control for one of lane centering's own settings writes its value to. The control's own write is
  not made: the value is handed to the presses' thread, which stores it only if the car is parked right then and
  reads it back. That is the only write a screen makes of such a setting. A touch that gets through while the
  screen already knows a drive has started is dropped here. Any other key is written as the control wrote it."""
  def __init__(self, params):
    self._params = params

  def _press(self, key: str, value: Any) -> None:
    if parked_shown():
      presses.submit(self._params, key, value)

  def put(self, key: str, value: Any, block: bool = False) -> None:
    if key in TUNING_KEYS:
      self._press(key, value)
    else:
      self._params.put(key, value, block)

  def put_bool(self, key: str, value: bool, block: bool = False) -> None:
    if key in TUNING_KEYS:
      self._press(key, bool(value))
    else:
      self._params.put_bool(key, value, block)

  def __getattr__(self, name):
    return getattr(self._params, name)


def stored_through_press(control) -> None:
  """For the widget that stores the value of one of lane centering's own settings: the presses' thread stores it."""
  control.params = ThroughPress(control.params)
