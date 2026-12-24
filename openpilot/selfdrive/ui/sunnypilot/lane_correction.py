"""
RivPilot: the Blendful and lane centering switches on the device's own screens, on a Rivian, and lane
centering's own settings on the screen that customizes it.

Only one of the two runs on a Rivian, so there they are chosen one at a time, while parked. A switch that is on
can always be turned off. One that is off can be turned on only while the other is off: the screen does not
turn the other off for the driver. With both stored on, neither is running, and both screens say so.

The screen's own loop never waits for the settings store. What it shows is read without waiting, and a press is
handed to a thread of its own, which stores it and reads it back. The switch shows what is stored, so it moves
when the press has landed and not before, and a press that did not land leaves it where it was. One that could
not be read back is not taken either way: the switch shows what the store holds as soon as it can be read.

Lane centering's own settings (TUNING_KEYS: everything it reads but its main switch) are stored the same way,
whatever the car: parked-only, the control's own write handed to that thread (ThroughPress), parked asked last of
all and straight before the write, and the control showing what is stored, whoever stored it. They are locked
by the device state as well as by the screen's own drive state, which says parked until it has seen the
ignition: a drive the device has started locks them at once.

Other cars are not touched by any of the rest: lane centering is not shown there and Blendful is as before.
"""
import os
import queue
import threading
import time
from typing import Any

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS, tuning_value
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import PARKED_FRESH, parked_by_device  # noqa: F401
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import BLENDFUL_KEY, CENTERING_KEY, KEYS, UNCONFIRMED, Outcome, other, snapshot, \
                                                                         store_value, stored_now, turn_off, turn_on

NAMES = {BLENDFUL_KEY: "Blendful", CENTERING_KEY: "Lane Centering"}
CONFLICT = "Blendful and Lane Centering are both on, so neither is running. Turn one of them off."
PARKED_ONLY = "On a Rivian only one of Blendful and Lane Centering can be on, and they can only be changed while parked."
PARKED_KEY = "IsOffroad"  # the store's own record that no drive has started, which the manager keeps

_shown: tuple[bool | None, bool | None] = (None, None)  # the pair last read, shown while the store is busy


def is_rivian() -> bool:
  return ui_state.CP is not None and ui_state.CP.brand == "rivian"


def pair() -> tuple[bool | None, bool | None]:
  """The two settings as stored, for the screen to show, read without waiting. While something is being stored
  the pair read last is shown. One that cannot be read is None, which shows as off and allows nothing."""
  global _shown
  held = snapshot(ui_state.params)
  if held is not None:
    _shown = held
  return _shown


def stored_on(key: str) -> bool:
  return pair()[KEYS.index(key)] is True


def _may_turn_on(key: str) -> bool:
  return pair()[KEYS.index(other(key))] is False


def in_conflict() -> bool:
  return pair() == (True, True)


def changeable(key: str) -> bool:
  """On a Rivian: only while parked, off to on only while the other is off, and not while a press is still being
  stored."""
  return ui_state.is_offroad() and not presses.busy() and (stored_on(key) or _may_turn_on(key))


def notice(key: str) -> str:
  """What to tell the driver beside the switch, on a Rivian. Empty when there is nothing to say."""
  if in_conflict():
    return CONFLICT
  if not stored_on(key) and not _may_turn_on(key):
    return f"Turn off {NAMES[other(key)]} first. Only one of the two can be on."
  return ""


def short_notice(key: str) -> str:
  """The same, for the small screen's one line beside a switch."""
  if in_conflict():
    return "both on: neither runs"
  if not stored_on(key) and not _may_turn_on(key):
    return f"turn off {NAMES[other(key)].lower()} first"
  return ""


def refused(key: str, turning_on: bool) -> bool:
  """Whether a press may not go through, on a Rivian, by what the screen knows: while driving, or off to on while
  the other is not known to be off. The screens also lock the switch, from the stored values, but those can
  change between two frames. What is asked here is asked again, of the store, right before anything is stored."""
  return bool(not ui_state.is_offroad() or (turning_on and not _may_turn_on(key)))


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
  """The last thing asked before each write of either setting, or of one of lane centering's own, on the thread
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
  """The presses on the two switches and on lane centering's own settings, stored one at a time and in the order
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
  and straight before the write (parked_now). Turning one on goes through turn_on: under the lock a remote write
  takes for the same thing, so a screen and a remote write cannot each turn theirs on, with the other read as off
  first, which may wait, and parked asked after it. What became of the write, as turn_on and turn_off tell it:
  confirmed only when the value was read back from the store. One of lane centering's own settings is stored
  as the value it was pressed to, parked asked the same way and the value read back the same way (store_value)."""
  def parked() -> bool:
    return parked_now(params)

  if key in TUNING_KEYS:
    return store_value(params, key, state, parked)
  return turn_on(params, key, parked) if state else turn_off(params, key, parked)


presses = Presses()


class OwnWrite:
  """The store a switch for one of the two settings writes its own value to. A switch calls back when it is
  pressed, and afterwards stores the value it was pressed to. On a Rivian the press is stored by the presses'
  thread alone, under the lock, and that is the only write a screen makes: the switch's own, made with a value
  that was judged earlier, could land after a remote change and put this one back on beside the other, or undo
  the change. It is dropped here. On any other car the switch stores its value as it always has."""
  def __init__(self, params):
    self._params = params

  def put_bool(self, key: str, value: bool, block: bool = False) -> None:
    if key in KEYS and is_rivian():
      return
    self._params.put_bool(key, value, block)

  def __getattr__(self, name):
    return getattr(self._params, name)


def only_through_press(switch) -> None:
  """For the widget that stores a switch's value: on a Rivian, press() is the only thing that stores it."""
  switch.params = OwnWrite(switch.params)


def press(key: str, state: bool) -> bool:
  """A switch was pressed to `state`. Called before the switch comes to store its own value, and returns what the
  switch has to show. On a Rivian this is the only place a screen stores either setting (see OwnWrite), and it
  does not store it here: a press that may go through by what the screen knows is handed to the presses'
  thread, and the screen's loop goes on. What comes back is what is stored now, which is what the switch goes on
  showing until the press has landed and been read back. A press that may not go through, or does not land,
  leaves what is stored as it was."""
  if not is_rivian():
    return state
  if not refused(key, state):
    presses.submit(ui_state.params, key, state)
  return stored_on(key)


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
