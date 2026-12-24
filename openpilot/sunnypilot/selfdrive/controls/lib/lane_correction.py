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

Whether a write can land during a read at all. The pair is read for steering only by controlsd and the model
process, which run only during a drive. Every writer this tree has checks that the car is parked right before
each write of either setting: the screens, a remote write, a backup being put back (sunnylink/parked_only.py), and
the manager sets a missing value to its default before any drive. So a write reaches a running reader only when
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
newest statement.

Cars other than a Rivian are as before. Lane centering never runs there and Blendful follows its own setting.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import fcntl
import os
import struct
import time
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager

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
SNAPSHOT_WAIT = 0.05  # s, the longest a reader that may wait (a screen, a remote write) does so for a write to finish
SELECTION_PATIENCE = 1.0  # s, how long the pair last read stands in for a newer one the store could not give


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


def _read(params, key: str) -> bool | None:
  try:
    value = params.get(key, return_default=True)
  except Exception:
    return None
  return value if isinstance(value, bool) else None


def _store_root(params) -> str:
  """The folder the store keeps its own lock file in: the one above its values."""
  return os.path.dirname(os.path.normpath(params.get_param_path()))


def snapshot(params, wait: float = 0.0) -> tuple[bool | None, bool | None] | None:
  """The two settings (Blendful, lane centering) as the store held them at one moment, an unset one as its declared
  default and one that cannot be read as None. Or None, when no such pair could be had.

  Read one after the other, the two could come from different moments: any number of writes can land between
  two reads, and reading again cannot tell a value that never changed from one changed and put back. So both
  are read while this holds, shared, the lock the store takes for itself whenever it changes a value: every put,
  remove and clear, of any key, by any process, holds it across the change (common/params.cc). No write lands
  while it is held here, whoever makes it: a screen, a remote write, a backup being put back, turning one off.

  It never waits longer than `wait` for a write in progress to finish, and with no `wait` not at all: None then.
  It holds the lock for two reads, so a writer waits for it no longer than it would for another writer. A store
  that has no such lock to take gives None."""
  try:
    fd = os.open(os.path.join(_store_root(params), STORE_LOCK_NAME), os.O_RDONLY | os.O_CREAT, 0o775)
  except Exception:
    return None
  try:
    deadline = time.monotonic() + wait
    while True:
      try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        break
      except BlockingIOError:
        if time.monotonic() >= deadline:
          return None
        time.sleep(0.0005)
    return _read(params, BLENDFUL_KEY), _read(params, CENTERING_KEY)
  except Exception:
    return None
  finally:
    os.close(fd)  # gives the lock up


def stored(params) -> tuple[bool | None, bool | None]:
  """The two settings as the store held them at one moment (snapshot()), for a reader that may wait a little for
  a write in progress: a screen, a remote write. One that cannot be read is None, and so are both when no such
  pair could be had. None selects nothing."""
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


class Selection:
  """The pair of settings one of the two steering processes acts on: the last one it read as the store held it at
  one moment. Those processes run a loop that must not wait, so they never wait for the store. When a new
  reading is asked for while a write is in progress, the pair read last goes on standing and the store is asked
  again on every frame. If it still has not given one after `patience` frames, nothing is selected until it does.

  The pair that stands in was itself stored at one moment, a few seconds earlier at most, which is how old a pair
  between two refreshes is anyway. A process that has not read one yet has nothing selected."""
  def __init__(self, params, patience: int):
    self._params = params
    self._patience = max(int(patience), 0)
    self.pair: tuple[bool | None, bool | None] = (None, None)
    self.owed = 0  # how many times in a row the store has been asked for a newer pair and had none. 0: none is owed
    self.ask()

  def ask(self) -> None:
    """At each settings refresh: a newer pair is wanted, now if the store has one, else on the frames after."""
    self.owed = max(self.owed, 1)
    self._take()

  def frame(self) -> None:
    """Once every frame. Asks again while a pair is owed, and costs nothing otherwise."""
    if self.owed:
      self.owed += 1
      self._take()

  def _take(self) -> None:
    pair = snapshot(self._params)
    if pair is not None:
      self.pair, self.owed = pair, 0
    elif self.owed > self._patience:
      self.pair = (None, None)


class BlendfulSwitch:
  """The model process's Blendful switch. On a Rivian it is on only while the settings select Blendful, read as
  one pair (Selection). Other cars follow the Blendful setting alone, as before."""
  def __init__(self, params, brand: str, patience: int):
    self._params = params
    self._selection = Selection(params, patience) if brand == 'rivian' else None
    self._alone = False
    if self._selection is None:
      self.refresh()

  def refresh(self) -> None:
    """Each time the process refreshes its settings."""
    if self._selection is not None:
      self._selection.ask()
    else:
      self._alone = bool(self._params.get_bool(BLENDFUL_KEY))

  def frame(self) -> bool:
    """Once every model frame: whether Blendful runs on it."""
    if self._selection is None:
      return self._alone
    self._selection.frame()
    return selected(*self._selection.pair) == BLENDFUL


def may_turn_on(params, key: str) -> bool:
  """A settings screen or a remote write on a Rivian: one of the two may be turned on only while the other is
  stored off. Nothing turns the other off for the driver. Turning either off is always allowed."""
  try:
    return params.get(other(key), return_default=True) is False
  except Exception:
    return False


def _lock_path(params) -> str:
  """Beside the store's own lock file, not among the values: one file for each store, whichever process asks."""
  return os.path.join(os.path.dirname(os.path.normpath(params.get_param_path())), LOCK_NAME)


@contextmanager
def selection_lock(params, timeout: float | None = None) -> Generator[None]:
  """Held from before the other setting is read until this one is stored. One holder at a time across every
  process and thread using the store. Raises when it cannot be had in time: the caller then stores nothing."""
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


def turn_on(params, key: str, still_allowed: Callable[[], bool] | None = None) -> bool:
  """The one way a settings screen or a remote write turns Blendful or lane centering on, on a Rivian. Under
  the lock, and with nothing else in between: the caller's own last check (parked, say), the other setting read
  as stored off, this one stored on. True when it was stored. False when it was not: the other is on or cannot
  be read, the caller's check failed, or the lock or the store could not be had. Nothing is stored then."""
  try:
    with selection_lock(params):
      if still_allowed is not None and not still_allowed():
        return False
      if not may_turn_on(params, key):
        return False
      params.put_bool(key, True, block=True)
      return True
  except Exception:
    return False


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

  def add(self, event) -> None:
    """A modelDataV2SP event as received, envelope and all. One that names a message changes nothing when it is
    read again. Two that name the same message and differ in anything leave it unknown. One that does not hold up as a statement is
    kept as saying unknown: an event not marked valid, one with no log time of its own, one that names no
    message, or one logged after the message it names. The model process logs each before its command.
    One that names no message takes a place of its own every time one is received, as one about another message
    would: there is no message it could share with another. So what is kept about an earlier command is never
    kept longer because later statements lost their names, as they do in a replay that could not carry them over
    (process_replay.StepTimes)."""
    try:
      command = event.modelDataV2SP.command
      named = int(command.logMonoTime)
      proof = (named, int(command.frameId), int(command.timestampEof), _bits(command.desiredCurvature), int(command.laneCorrection.raw))
      sound = bool(event.valid) and 0 < int(event.logMonoTime) <= named
    except Exception:
      return
    if not sound:
      proof = (*proof[:4], int(LaneCorrection.unknown))
    for i, kept in enumerate(self._proofs):
      if named > 0 and kept[0] == proof[0]:
        if kept != proof:
          self._proofs[i] = (*kept[:4], int(LaneCorrection.unknown))
        return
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
