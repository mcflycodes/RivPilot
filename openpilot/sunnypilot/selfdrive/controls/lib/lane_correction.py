"""
RivPilot: Blendful and lane centering are never in the same Rivian steering command.

Two optional features nudge the steering command toward the middle of the lane. Blendful adds its correction
inside the model process (sunnypilot/modeld_v2), to the command that process publishes. Lane centering adds its
own in controlsd, to the command it reads. Each used to read only its own setting, on its own timer, so a
Rivian with both on got both in the same steering frame, added together.

Two things keep them apart. Neither is a record one process leaves for another to act on later.

The settings. On a Rivian one of the two runs only when it is stored on and the other is stored off. Both on,
or a value that cannot be read, selects neither, and the drive runs on the model's own steering. Each process
reads both settings itself and nothing rewrites either one: both choices stay as the driver stored them. A
screen or a remote write turns one on through turn_on() alone, which reads the other and stores this one under
a lock every such writer takes, in whatever process, so two of them cannot each find the other off.

The two are read as one pair, as the store held them at one moment (snapshot()): under the lock the store itself
holds while it changes any value, so no write of either setting, by any writer, lands between the two reads. A
pair put together from two moments could be one that was never stored, and select a correction nobody chose.
Each is read from its own file and counts as on or off only when that file holds exactly that. A file that
cannot be read, or holds anything else, is not known, which selects nothing: it is never taken for the default,
as the store itself takes it. Only a switch that was never stored counts as something it does not hold, and that
is off, for both of them: Blendful by its declared default, lane centering whatever is declared for it.

Lane centering is on only where it was turned on. Nothing but a stored value of exactly on selects it, and the
only things that store one are the writers below, each of which asks that the car is parked: a screen, a remote
write, a backup being put back. A switch that is missing is not a choice, and neither is what an earlier build
ran by default. Stored values go missing without anyone choosing that: a build that does not have the setting
deletes it when it starts, and going back to one and forward again leaves nothing stored. What is found then is
off, here and in the default the manager stores at the next start, until it is turned on again, parked.

The two steering processes never wait for that lock. While a write is in progress the pair read last stands,
for a second at most on the clock of the process's own cycle, or the same in frames if that comes first
(Selection). A read that fails for any other reason is not waited out: nothing is selected from that frame on.

A screen or a remote write checks that the car is parked last of all, after everything it had to wait for, and
takes nothing as stored that it has not read back as the byte it wrote (turn_on(), turn_off(), read_back()): the
store does not tell its caller that a write failed. A write that could not be read back is neither: it is
reported as not confirmed, never as saved and never as not saved.

Lane centering's own settings (its position in the lane, its strength and the rest: everything it reads but its
main switch) are stored the same way by a screen and by a remote write (store_value()): parked asked last of all,
by a check that waits for nothing, and nothing counted as saved that was not read back from the setting's own
file as the bytes written. Each of them stands alone, so there is no other setting to read first and no turn to
take.

Whether a write can land during a read at all. The pair is read for steering only by controlsd and the model
process, which run only during a drive. Every writer this tree has checks that the car is parked right before
each write of either setting: the screens, a remote write, a backup being put back (sunnylink/parked_only.py), and
the manager sets a missing value to its default, off for both, before any drive. So a write reaches a running reader only when
its check passed while parked and the write itself was held up past the start of the drive, and each such
operation has one write in flight at most: several writes inside one read would take as many operations, all
held up at once. Nothing here leans on that. The pair is one moment's whatever is written, by however many
writers, in whatever order. The limit is a value put into the store's folder without the store, as a file: that
takes no lock. The statement checked on every command does not depend on the settings and holds then as well.

The command. Settings are read at different moments by two processes, so they cannot be what keeps one
steering frame clean. The model process says, for every command it publishes, whether it has ever run Blendful.
It says so in modelDataV2SP, sent before the modelV2 that carries the command, and names that one message: by
the log time it was made with, and by the frame id, frame timestamp and curvature it carries. The clock that
log time is read from only runs forward, so a message made later, by this process or by one started after it,
has another. controlsd adds lane centering only to a command it holds exactly that statement for, saying none.
Any other command gets no correction on that frame, and what lane centering was adding is dropped at once, not
faded: nothing said, a statement about a different message, one that does not name a message, an older
build's, one whose own event does not hold up, or Blendful. A model process that starts again and sends the
same frame, timestamp and curvature sends a different message, which nothing said earlier is about. Once a
model process has run Blendful it says so for the rest of its life. The command is smoothed against the one
before it and held at a standstill, so a share of an old correction has no frame on which it is certainly gone.

A statement is about one message and is never read as leave to do anything later. controlsd keeps the last two
it received only because the two messages arrive separately: the command it reads may be the one before the
newest statement. What a statement said is not lost when it is dropped to make room: a message named by a
dropped statement, or older than one, is never let through afterwards (CommandProofs.add).

Cars other than a Rivian are as before. Lane centering never runs there and Blendful follows its own setting.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import fcntl
import math
import os
import stat
import struct
import time
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

from openpilot.cereal import custom

BLENDFUL_KEY = "Blendful"
CENTERING_KEY = "LaneCenteringEnabled"
KEYS = (BLENDFUL_KEY, CENTERING_KEY)

NONE = "none"
BLENDFUL = "blendful"
CENTERING = "centering"

LaneCorrection = custom.ModelDataV2SP.Command.LaneCorrection
PROOFS_KEPT = 2
LOCK_NAME = ".lane_correction.lock"
LOCK_TIMEOUT = 1.0  # s, the longest a writer waits for another to finish. One holds it for a read and a write
STORE_LOCK_NAME = ".lock"  # the store's own: Params::put, remove and clearAll hold it while they change a value
SNAPSHOT_WAIT = 0.05  # s, the longest a reader that may wait does so for a write in progress to finish
WRITER_WAIT = 0.25  # s, the same for a writer, which reads right before and right after its own write
PARKED_FRESH = 2.0  # s, how old the device state a parked-only write is made on may be. It is sent twice a second
VALUE_MOST = 64  # bytes, the longest value store_value() writes and reads back: a number or a switch is far shorter
SELECTION_PATIENCE = 1.0  # s, how long the pair last read stands in for a newer one while the store is busy
REPLAY = "REPLAY" in os.environ  # set by the replay harness for the processes it runs

class Outcome(str):
  """What became of a write of one of the two switches (turn_on, turn_off). As a truth value it is true only for
  a write that was confirmed, so nothing that merely tests it can take another outcome for stored."""
  __slots__ = ()

  def __bool__(self) -> bool:
    return str(self) == "confirmed"


CONFIRMED = Outcome("confirmed")      # read back from the store as the byte that was written
REJECTED = Outcome("rejected")        # the store does not hold it: nothing was written, or what was read back is not it
UNCONFIRMED = Outcome("unconfirmed")  # handed to the store, and what the store holds could not be read: it may hold it

_ABSENT = "absent"        # of one switch's file: not there, in a folder that was opened
_NOT_PLAIN = "not plain"  # there, and not a regular file holding exactly 1 or 0
_UNREAD = "unread"        # could not be opened or read
_FAILED = "failed"        # of a whole reading: the lock file or the folder of values could not be opened


# ***** the settings *****

def other(key: str) -> str:
  return CENTERING_KEY if key == BLENDFUL_KEY else BLENDFUL_KEY


def selected(blendful, centering) -> str:
  """Which correction two setting values select. Anything but one plain True and one plain False is neither."""
  if blendful is True and centering is False:
    return BLENDFUL
  if centering is True and blendful is False:
    return CENTERING
  return NONE


def _store_root(params) -> str:
  """The folder the store keeps its own lock file in: the one above its values."""
  return os.path.dirname(os.path.normpath(params.get_param_path()))


def _declared(params, key: str) -> bool | None:
  """What a switch that was never stored counts as: its declared default, if it has one."""
  try:
    value = params.get_default_value(key)
  except Exception:
    return None
  return value if isinstance(value, bool) else None


def _file(values: int, key: str) -> bool | str:
  """What one switch's own file holds, in the opened folder of values: True for a regular file that holds exactly
  1, False for one that holds exactly 0, and otherwise which of the other things it is."""
  try:
    fd = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=values)
  except FileNotFoundError:
    return _ABSENT
  except OSError:
    return _UNREAD
  try:
    if not stat.S_ISREG(os.fstat(fd).st_mode):
      return _NOT_PLAIN
    held = os.read(fd, 2)
  except OSError:
    return _UNREAD
  finally:
    os.close(fd)
  return True if held == b"1" else False if held == b"0" else _NOT_PLAIN


def never_stored(params, key: str) -> bool | None:
  """What a switch that was never stored counts as. Lane centering: off, and not by its declared default, so
  that no default declared for it, here or by another build, can turn it on. It runs only where it is stored
  on. Blendful: its declared default, which is off."""
  if key == CENTERING_KEY:
    return False
  return _declared(params, key)


def _switch(params, values: int, key: str) -> bool | None:
  """One switch, from its own file in the opened folder of values. On is a regular file that holds exactly 1,
  off one that holds exactly 0. A file that is not there, in a folder that was opened, is a switch never stored
  (never_stored): off, for lane centering. Anything else is not known, and never taken for a default or for
  off: a file that cannot be opened or read, a link, a folder, an empty file, any other contents."""
  held = _file(values, key)
  if held is _ABSENT:
    return never_stored(params, key)
  return held if isinstance(held, bool) else None


def _read(params, keys: tuple[str, ...], wait: float, one: Callable[[int, str], Any]) -> tuple | str | None:
  """`one` of each key's file, all at one moment: while holding, shared, the lock the store takes for itself
  whenever it changes a value. None when that lock was busy for all of `wait`, _FAILED when the lock file or the
  folder of values could not be opened."""
  try:
    values_path = os.path.normpath(params.get_param_path())
    lock = os.open(os.path.join(_store_root(params), STORE_LOCK_NAME), os.O_RDONLY | os.O_CREAT | os.O_CLOEXEC, 0o775)
  except Exception:
    return _FAILED
  try:
    deadline = time.monotonic() + wait
    while True:
      try:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        break
      except BlockingIOError:
        if time.monotonic() >= deadline:
          return None
        time.sleep(0.0005)
    values = os.open(values_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
      return tuple(one(values, key) for key in keys)
    finally:
      os.close(values)
  except Exception:
    return _FAILED
  finally:
    os.close(lock)  # gives the lock up


def read_switches(params, keys: tuple[str, ...], wait: float = 0.0) -> tuple[bool | None, ...] | None:
  """Those switches as the store held them at one moment, each True, False, or None when it is not known (_switch).

  Read one after the other with nothing held, they could come from different moments: any number of writes can
  land between two reads, and reading again cannot tell a value that never changed from one changed and put
  back. So all are read while this holds, shared, the lock the store takes for itself whenever it changes a
  value: every put, remove and clear, of any key, by any process, holds it across the change (common/params.cc).
  No write lands while it is held here, whoever makes it: a screen, a remote write, a backup being put back,
  turning one off. They are read from the files themselves, not through the store, which gives a value it could
  not read, or could not make sense of, as if it had never been stored.

  None, and only then, when a write was in progress: the lock was busy for all of `wait`, and with no `wait` it
  is not waited for at all. The caller may ask again. Anything else that goes wrong is no such thing and is
  answered at once: a lock file or a folder of values that cannot be opened gives every switch as not known."""
  held = _read(params, keys, wait, lambda values, key: _switch(params, values, key))
  return (None,) * len(keys) if isinstance(held, str) else held


def read_back(params, key: str, value: bool, wait: float = WRITER_WAIT) -> Outcome:
  """What became of a write of `value` to one switch, by what the store holds for it now. The store reports
  nothing to its caller, so a write that failed does not say so, and neither does one that landed.

  CONFIRMED only for the byte itself, read from the switch's own file: a switch that is not there is not its
  declared default here, since a write that never landed would then read as a default that happens to match.
  REJECTED when the store was read and does not hold it: another value, no file, something that is no value.
  UNCONFIRMED when the store could not be read: its lock was busy for all of `wait`, or a file or folder could
  not be opened. The write may have landed, and the caller must not say that it did or that it did not."""
  held = _read(params, (key,), wait, _file)
  if held is None or isinstance(held, str) or held[0] is _UNREAD:
    return UNCONFIRMED
  return CONFIRMED if held[0] is value else REJECTED


def snapshot(params, wait: float = 0.0) -> tuple[bool | None, bool | None] | None:
  """The two settings (Blendful, lane centering) as the store held them at one moment: read_switches. None only
  when a write was in progress."""
  pair = read_switches(params, KEYS, wait)
  return None if pair is None else (pair[0], pair[1])


def stored(params) -> tuple[bool | None, bool | None]:
  """The two settings as the store held them at one moment, for a reader that may wait a little for a write in
  progress. One that is not known is None, and so are both when no pair could be had. None selects nothing."""
  pair = snapshot(params, SNAPSHOT_WAIT)
  return (None, None) if pair is None else pair


def selection(params) -> str:
  return selected(*stored(params))


def in_conflict(params) -> bool:
  """Both stored on: neither runs on a Rivian until one of them is turned off."""
  blendful, centering = stored(params)
  return blendful is True and centering is True


def centering_selected(params) -> bool:
  """Lane centering is the one the settings select."""
  return selection(params) == CENTERING


def centering_choice(pair: tuple[bool | None, bool | None]) -> tuple[bool, bool]:
  """What controlsd takes from a pair: whether it selects lane centering, and, when it does not, whether that is
  plainly the driver's choice of no correction at all: both read, and both off. Only then may what lane centering
  was adding be eased out. Both on, Blendful on, or a setting that cannot be read is no such choice: nothing of
  lane centering's may stay in the command while it is not known that nothing else goes in."""
  blendful, centering = pair
  return selected(blendful, centering) == CENTERING, blendful is False and centering is False


def blendful_selected(params, brand: str) -> bool:
  """On a Rivian Blendful runs only when the settings select it. Other cars follow the Blendful setting alone, as
  before. The model process asks through BlendfulSwitch, which does not wait for the store."""
  if brand != 'rivian':
    return bool(params.get_bool(BLENDFUL_KEY))
  return selection(params) == BLENDFUL


def cycle_time(recorded: int) -> float:
  """The time, in seconds, a steering process counts the patience below on. On the road it is the clock that only
  runs forward. In a replay it is `recorded`, the log time in nanoseconds of what drives the process's cycle
  there: for controlsd the message its loop waits on, for the model process the end of the camera frame. A replay
  runs as fast or as slow as it can, so its own clock says nothing of how much of the drive has gone by."""
  return recorded * 1e-9 if REPLAY else time.monotonic()


def on_recorded_time() -> bool:
  """Whether cycle_time() is recorded time, as in a replay. What is counted on it then is when the settings are
  read again as well as how long a pair stands in: read again by the replay's own clock, a replay run faster
  than the drive would go many recorded seconds without a refresh, and one run slower would refresh early."""
  return REPLAY


class Selection:
  """The pair of settings one of the two steering processes acts on: the last one it read as the store held it at
  one moment. Those processes run a loop that must not wait, so they never wait for the store. When a new
  reading is asked for while a write is in progress, the pair read last goes on standing and the store is asked
  again on every frame. It stands until the earlier of two limits, both counted from the first time the store
  was busy and neither started over by its being busy again or by another refresh: `seconds` on the caller's
  clock, and `frames` frames. After that nothing is selected until a pair is read.

  Only a write in progress is waited out like that. A pair that could not be read for any other reason is an
  answer, taken at once: its switches are not known, and nothing is selected.

  `now` is the caller's clock in seconds, the same one on every call: cycle_time(). A clock that has gone
  backwards since the first miss ends the standing pair too. A process that has not read a pair yet has nothing
  selected."""
  def __init__(self, params, frames: int, now: float, seconds: float = SELECTION_PATIENCE):
    self._params = params
    self._frames = max(int(frames), 0)
    self._seconds = seconds
    self.pair: tuple[bool | None, bool | None] = (None, None)
    self.owed = 0  # how many times in a row the store has been asked for a newer pair and was busy. 0: none is owed
    self._missed_at = 0.0  # the caller's clock the first of those times
    self.ask(now)

  def ask(self, now: float) -> None:
    """At each settings refresh: a newer pair is wanted, now if the store has one, else on the frames after."""
    self._take(now)

  def frame(self, now: float) -> None:
    """Once every frame. Asks again while a pair is owed, and costs nothing otherwise."""
    if self.owed:
      self._take(now)

  def _take(self, now: float) -> None:
    pair = snapshot(self._params)
    if pair is not None:
      self.pair, self.owed = pair, 0
      return
    if not self.owed:
      self._missed_at = now
    self.owed += 1
    if self.owed > self._frames or not 0.0 <= now - self._missed_at < self._seconds:
      self.pair = (None, None)


class BlendfulSwitch:
  """The model process's Blendful switch. On a Rivian it is on only while the settings select Blendful, read as
  one pair (Selection). Other cars follow the Blendful setting alone, as before. `now` is cycle_time() of the
  camera frame."""
  def __init__(self, params, brand: str, frames: int, now: float):
    self._params = params
    self._selection = Selection(params, frames, now) if brand == 'rivian' else None
    self._alone = False
    if self._selection is None:
      self.refresh(now)

  def refresh(self, now: float) -> None:
    """Each time the process refreshes its settings."""
    if self._selection is not None:
      self._selection.ask(now)
    else:
      self._alone = bool(self._params.get_bool(BLENDFUL_KEY))

  def frame(self, now: float) -> bool:
    """Once every model frame: whether Blendful runs on it."""
    if self._selection is None:
      return self._alone
    self._selection.frame(now)
    return selected(*self._selection.pair) == BLENDFUL


def may_turn_on(params, key: str, wait: float = WRITER_WAIT) -> bool:
  """A settings screen or a remote write on a Rivian: one of the two may be turned on only while the other is
  known to be stored off (read_switches). Not known is not off. Nothing turns the other off for the driver.
  Turning either off is always allowed."""
  held = read_switches(params, (other(key),), wait)
  return held is not None and held[0] is False


def _lock_path(params) -> str:
  """Beside the store's own lock file, not among the values: one file for each store, whichever process asks."""
  return os.path.join(_store_root(params), LOCK_NAME)


@contextmanager
def selection_lock(params, timeout: float | None = None) -> Generator[None]:
  """Held from before the other setting is read until this one is stored. One holder at a time across every
  process and thread using the store. Raises when it cannot be had in time: the caller then stores nothing.
  It is not the store's own lock, which a write needs for itself and nothing here holds across one."""
  fd = os.open(_lock_path(params), os.O_RDWR | os.O_CREAT, 0o600)
  try:
    deadline = time.monotonic() + (LOCK_TIMEOUT if timeout is None else timeout)
    while True:
      try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
      except BlockingIOError:
        if time.monotonic() >= deadline:
          raise TimeoutError("lane correction settings are being changed elsewhere") from None
        time.sleep(0.002)
    yield
  finally:
    os.close(fd)  # gives the lock up


def stored_now(params, key: str) -> bool | None:
  """What one value's own file holds this instant, waiting for nothing: True for exactly 1, False for exactly 0,
  None for anything else, a file that is not there included. For a check made straight before a write, of a
  value that stands alone (IsOffroad, the store's own record that no drive has started): one file is replaced in
  one step, so it needs no lock to be read whole, and a lock would be one more thing to wait for."""
  try:
    values = os.open(os.path.normpath(params.get_param_path()), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
  except Exception:
    return None
  try:
    held = _file(values, key)
  except Exception:
    return None
  finally:
    os.close(values)
  return held if isinstance(held, bool) else None


def parked_by_device(state: tuple[bool, float] | None) -> bool:
  """Whether a writer's own device state says the car is parked now. `state` is whether a drive had started in the
  last valid deviceState the writer received and how many seconds ago that arrived, or None when it has none:
  never received, or the last one marked invalid. Parked only when it says no drive has started and is no older
  than PARKED_FRESH. The stored parked record alone is not enough: the manager turns it off only after it has
  seen the device state change, so at the start of a drive it still reads parked. The same for every writer of
  lane centering's own settings: a screen, a remote write and a backup being put back."""
  try:
    return state is not None and not state[0] and 0.0 <= state[1] <= PARKED_FRESH
  except Exception:
    return False


def _held(values: int, key: str) -> bytes | str:
  """What one value's own file holds, in the opened folder of values: its bytes, for a regular file, and
  otherwise which of the other things it is. No more is read than a value stored through store_value() can be
  long, and one byte beyond: a file that holds more is then not equal to any such value."""
  try:
    fd = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=values)
  except FileNotFoundError:
    return _ABSENT
  except OSError:
    return _UNREAD
  try:
    if not stat.S_ISREG(os.fstat(fd).st_mode):
      return _NOT_PLAIN
    return os.read(fd, VALUE_MOST + 1)
  except OSError:
    return _UNREAD
  finally:
    os.close(fd)


def read_back_value(params, key: str, written: bytes, wait: float = WRITER_WAIT) -> Outcome:
  """What became of a write of the bytes `written` to one value that stands alone, by what the store holds for
  it now: as read_back() tells it of a switch. CONFIRMED only for those very bytes, read from the value's own
  file. REJECTED when the store was read and does not hold them: other bytes, no file, something that is no
  value. UNCONFIRMED when the store could not be read: its lock was busy for all of `wait`, or a file or folder
  could not be opened. The write may have landed then, and the caller must not say that it did or did not."""
  held = _read(params, (key,), wait, _held)
  if held is None or isinstance(held, str) or held[0] is _UNREAD:
    return UNCONFIRMED
  return CONFIRMED if isinstance(held[0], bytes) and held[0] == written else REJECTED


def store_value(params, key: str, value: Any, still_allowed: Callable[[], bool] | None = None) -> Outcome:
  """One write of one value that stands alone, by a settings screen or a remote write, and what became of it:
  one of lane centering's own settings, which select nothing together and need no other setting read first. In
  this order, each step only after the one before:

  - the bytes the store will write for `value`, as the store itself makes them. A number that is not finite, a
    value the store has no bytes for (not of the setting's type, say), or more of them than are read back, is not written at all;
  - `still_allowed`, the caller's own check, which must wait for nothing (that no drive has started, say). It
    comes last of all and straight before the write, and nothing before it waits;
  - the write, and the bytes read back from the value's own file (read_back_value).

  CONFIRMED when they were read back. REJECTED when the store does not hold them: nothing was written, or what
  was read back is something else. UNCONFIRMED when it was written and could not be read back."""
  attempted = False
  written = b""
  try:
    if isinstance(value, float) and not math.isfinite(value):
      return REJECTED  # no number: lane centering would read it as the declared default, whatever was meant
    made = params.python2cpp(type(value), params.get_type(key), value, key)
    written = made.encode() if isinstance(made, str) else bytes(made)
    if not 0 < len(written) <= VALUE_MOST:
      return REJECTED
    if still_allowed is not None and not still_allowed():
      return REJECTED
    attempted = True
    params.put(key, value, block=True)
  except Exception:
    if not attempted:
      return REJECTED
  try:
    return read_back_value(params, key, written)
  except Exception:
    return UNCONFIRMED


def _write(params, key: str, value: bool, needed: dict[str, bool], still_allowed: Callable[[], bool] | None) -> Outcome:
  """One write of one switch, and what became of it. In this order, each step only after the one before:

  - `needed`, switches that must be stored as exactly those values, all read at one moment. This is the only
    step before the write that can wait: for a write in progress, and no longer than WRITER_WAIT;
  - `still_allowed`, the caller's own check, which must wait for nothing (that no drive has started, say). It
    comes last of all, so that nothing the write was waiting for can have gone by since the caller looked;
  - the write, and the value read back (read_back)."""
  attempted = False
  try:
    if needed and read_switches(params, tuple(needed), WRITER_WAIT) != tuple(needed.values()):
      return REJECTED
    if still_allowed is not None and not still_allowed():
      return REJECTED
    attempted = True
    params.put_bool(key, value, block=True)
  except Exception:
    if not attempted:
      return REJECTED
  try:
    return read_back(params, key, value)
  except Exception:
    return UNCONFIRMED


def turn_on(params, key: str, still_allowed: Callable[[], bool] | None = None) -> Outcome:
  """The one way a settings screen or a remote write turns Blendful or lane centering on, on a Rivian. Under
  the lock, and with nothing else in between: the other setting read as stored off, the caller's own check
  (parked, say) after that and last of all, this one stored on, and read back (_write). CONFIRMED when it was
  read back on. REJECTED when the store does not hold it: the other is on or not known, the caller's check
  failed, the lock could not be had, or the write did not land. UNCONFIRMED when it was written and could not be
  read back."""
  try:
    with selection_lock(params):
      return _write(params, key, True, {other(key): False}, still_allowed)
  except Exception:
    return REJECTED


def turn_off(params, key: str, still_allowed: Callable[[], bool] | None = None) -> Outcome:
  """A settings screen or a remote write turning one of the two off, on a Rivian: the caller's own check, the
  write straight after it, and the value read back (_write). It waits for no other writer and is never refused
  for the other setting's sake: that is how both on is cleared. CONFIRMED, REJECTED or UNCONFIRMED as for
  turn_on."""
  return _write(params, key, False, {}, still_allowed)


# ***** the model process *****

class CommandHistory:
  """What this model process has done: whether it has ever run Blendful, and the log time of the newest command
  it has published. Neither is ever cleared: only a new process starts clean."""
  def __init__(self):
    self.blendful = False
    self.published = 0

  def note(self, enabled: bool, correction: float) -> None:
    """Once per model frame, after the command is computed: the Blendful switch that frame ran with, and what
    Blendful added. A correction that is not exactly zero counts whatever the switch says, a NaN included."""
    if enabled or correction != 0.0:
      self.blendful = True


def stamp_command(sp, model_v2, log_mono_time: int, blendful_history: bool, named: bool = True) -> None:
  """Say in modelDataV2SP what the command in one modelV2 message holds, naming the message: `log_mono_time`
  is the log time of the event that carries this modelV2. Nothing that identifies the message may change after
  this. `named=False` says nothing about it: unknown."""
  command = sp.command
  command.logMonoTime = log_mono_time
  command.frameId = model_v2.frameId
  command.timestampEof = model_v2.timestampEof
  command.desiredCurvature = model_v2.action.desiredCurvature
  if not named:
    command.laneCorrection = LaneCorrection.unknown
  else:
    command.laneCorrection = LaneCorrection.blendful if blendful_history else LaneCorrection.none


def publish_command(pm, model_v2_send, sp_send, history: CommandHistory) -> None:
  """Both model processes publish the command through here. The statement goes out first, so that whichever
  command controlsd reads, the statement about it is already there to be read. It is logged before its
  command for the same reason: a replay feeds messages in log time order. A process names each log time once:
  a command whose log time is not after the last one it published is sent with nothing said for it."""
  log_mono_time = int(model_v2_send.logMonoTime)
  named = log_mono_time > history.published
  history.published = max(history.published, log_mono_time)
  stamp_command(sp_send.modelDataV2SP, model_v2_send.modelV2, log_mono_time, history.blendful, named)
  if sp_send.logMonoTime >= log_mono_time:
    sp_send.logMonoTime = max(log_mono_time - 1, 0)
  pm.send('modelDataV2SP', sp_send)
  pm.send('modelV2', model_v2_send)


# ***** controlsd *****

class CommandProofs:
  """The statements controlsd has received, each about one published modelV2 message."""
  def __init__(self):
    # the message's log time, frame id, frame timestamp, its curvature as the 32 bits it was sent in, what it holds
    self._proofs: deque[tuple[int, int, int, bytes, int]] = deque(maxlen=PROOFS_KEPT)
    self._newest = 0  # log time of the newest command asked about
    self._forgotten = 0  # newest log time a statement named that is no longer kept

  def add(self, event) -> None:
    """A modelDataV2SP event as received, envelope and all. One that names a message changes nothing when it is
    read again. Two that name the same message and differ in anything leave it unknown. One that does not hold up as a statement is
    kept as saying unknown: an event not marked valid, one with no log time of its own, one that names no
    message, or one logged after the message it names. The model process logs each before its command.
    One that names no message takes a place of its own every time one is received, as one about another message
    would: there is no message it could share with another. So what is kept about an earlier command is never
    kept longer because later statements lost their names, as they do in a replay that could not carry them over
    (process_replay.StepTimes).

    Only the last few are kept, and what one said must not be lost with it: a statement that a command holds
    Blendful, dropped to make room, would leave a later one calling the same command clean with nothing to
    contradict it. So the log time of every named statement that is dropped is remembered as a mark, and a
    statement naming that log time or an older one is kept as saying unknown. Whatever was said about a message
    is then either all still here or that message can no longer be let through. The model process names its
    messages in rising order, so nothing it sends in the order it sends it is affected."""
    try:
      command = event.modelDataV2SP.command
      named = int(command.logMonoTime)
      proof = (named, int(command.frameId), int(command.timestampEof), _bits(command.desiredCurvature), int(command.laneCorrection.raw))
      sound = bool(event.valid) and 0 < int(event.logMonoTime) <= named
    except Exception:
      return
    if not sound or 0 < named <= self._forgotten:
      proof = (*proof[:4], int(LaneCorrection.unknown))
    for i, kept in enumerate(self._proofs):
      if named > 0 and kept[0] == proof[0]:
        if kept != proof:
          self._proofs[i] = (*kept[:4], int(LaneCorrection.unknown))
        return
    if len(self._proofs) == self._proofs.maxlen:
      self._forgotten = max(self._forgotten, self._proofs[0][0])
    self._proofs.append(proof)

  def free_of_blendful(self, model_v2, log_mono_time: int) -> bool:
    """True only for the command in a message a received statement names exactly and says holds nothing of
    Blendful. `log_mono_time` is the log time of the event this modelV2 was read from. A command older than one
    already asked about is not let through: commands are read in the order they were published."""
    try:
      asked = (int(log_mono_time), int(model_v2.frameId), int(model_v2.timestampEof), _bits(model_v2.action.desiredCurvature))
    except Exception:
      return False
    if asked[0] <= 0 or asked[0] < self._newest:
      return False
    self._newest = asked[0]
    for kept in self._proofs:
      if kept[0] == asked[0]:
        return bool(kept[:4] == asked and kept[4] == int(LaneCorrection.none))
    return False


def _bits(curvature: float) -> bytes:
  return struct.pack('<f', curvature)
