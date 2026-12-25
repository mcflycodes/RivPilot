"""
RivPilot: which stored settings select lane centering on a Rivian, and the statement every steering command carries.

Lane centering is the one optional feature that nudges the steering command toward the middle of the lane. It is
added in controlsd, to the command it reads from the model process. Earlier builds had a second one, Blendful,
added inside the model process, and a Rivian with both on could get both in the same steering frame. This build
has no Blendful: no process computes it, no screen and no remote write stores it, a backup does not put it back,
and the settings store has no setting of that name. What is left of it here is what keeps its removal from
turning lane centering on, and what keeps a command from a build that had it out of lane centering's hands.

The switch. Lane centering runs only where its switch is stored on. Nothing but a stored value of exactly on
selects it, and one function stores that: turn_on(), for a screen, a remote write and a backup being put back,
each of which must hand it a check that the car is parked: without one it stores nothing. A switch that is
missing is not a choice, and neither is what an earlier build ran by default. Stored values go missing without
anyone choosing that: a build that does not have the setting deletes it when it starts, and going back to one
and forward again leaves nothing stored. What is found then is off, here and in the default the manager stores
at the next start, until it is turned on again, parked.

turn_on() stores it on only as the whole configuration a start keeps (below): each of lane centering's seven own
settings stored as a value of its own type within its own range, read at the same moment as everything else it
goes by, before anything is stored and once more after the switch (configuration()). A setting that is missing
or cannot be used refuses it. What would be turned off at the next start is not turned on at this one. Where
lane centering is on already as that whole parked choice, turn_on() stores nothing: turn_off() waits for no
turn, and a record stored again after it had read could put back what turn_off() had just taken away.

Selected only as that whole configuration, too. Everything that acts on the switch reads the seven settings with
it, at the same moment: the steering process, when it refreshes its settings (Selection), and the screens. A
switch that is on beside its record with a setting of its own missing, unreadable or out of range selects
nothing, from then until it is turned on again as a whole. And what the steering process steers with is those
seven as that one reading held them (steering(), Selection.own): the values that made the configuration whole,
handed on with the pair. It reads none of them a second time. Read again, one could have been stored in between
as something that selects nothing, and be steered with all the same, as its default or as the end of its range.

One writer at a time (Turn). Whoever stores the switch, its record or one of the seven does so in a turn, held
from before anything it goes by is read until its last write was read back, across every process that uses the
store: a screen, a remote write, a backup being put back. A request or a backup that holds several of them
stores them all in one turn (sunnylink/parked_only.py), and names to turn_on() the settings lane centering is
to come on with: it comes on only with exactly those stored, and stays on only where all seven still read as
they did before anything was stored. turn_off() alone never waits for a turn. Where one is free it takes it.
Where another writer has the turn it stores off all the same and tells that writer, which asks before each of
its own writes and again once its switch has landed, whether or not it could read that switch back, and stores
it off again: turning it off is not undone by a writer that was already on its way to turning it on. That writer
counts what was turned off from before it asked for its turn, so an off said the moment it had the lock is not
taken for where its turn began. And turn_off() leans on that writer for nothing it reports: it answers saved only
where the store by itself keeps lane centering off after it, whatever the other writer goes on to store. That is
its own switch read back as off and then either that writer told with the record read as gone, or lane centering
held off (HOLD_KEY) where the writer could not be told or the record could not be taken away. Where none of
that could be had, it answers not confirmed, never saved.

The record of the choice. A switch that is stored on does not say who stored it. A build that declared lane
centering on by default stored on wherever it found no value, and every start stores the declared default of each
of lane centering's own settings that is missing, so the switch and all seven of them being stored proves no
choice at all. So turn_on() stores a second value, the record that the switch was turned on while parked
(CHOICE_KEY), straight before the switch itself. The store declares no default for it, so no start stores it,
and nothing else in this tree writes it as on. The switch counts as on only beside that record: stored on without
it, it selects nothing, shows as off, and is stored off at the next start. turn_on() never stores the record
beside such a switch either, nor beside one it cannot read: that would select lane centering the moment the
record landed, before the last parked check. It stores that switch off first, so that lane centering only ever
comes on with the switch, the last thing written. turn_off() takes the record away with
the switch, so a switch that was turned off does not come back on with anything a later build or a start stores.
A build without this record deletes it at its start, as a file it has no setting for, so going back to one and
forward again always leaves lane centering off until it is chosen again, parked.

Held off. Where lane centering had to be stored off and could not be, neither by storing off, nor by removing
the switch, nor by taking the record away, it is held off by a value of its own (HOLD_KEY), which no reader takes
lane centering as on beside and turn_on() stores nothing beside. Only a later start lifts it, and only after the
switch reads as not on and the record as gone. The start that could not settle it also says so in the
environment of every process it goes on to start (HOLD_ENV), which needs no write to the store at all. So what
the store's cleanup and the manager's defaults do afterwards, in that start or a later one, cannot turn it on:
the leftover going away, or a missing setting getting its default.

What an earlier build left. Such a build stored its Blendful switch in a file of that name (RETIRED_KEY). This
build never writes that file and the store deletes it at the next start, as it deletes every file it has no
setting for. Lane centering must not come on because that file went away: with both stored on neither ran
there, and with only Blendful on lane centering was not what was chosen. So the file is read once more before
it is deleted (settle_at_start), and while it is in the store every reader still reads it beside the switch:
lane centering is selected only while the file is not there or holds exactly off. Lane centering is kept on
across a start only as the whole configuration that was chosen: its switch stored exactly on, the record of the
parked choice stored exactly on beside it, nothing holding it off, the leftover not there or stored exactly off,
and each of its own settings stored as a value of its own type within its own range. A switch that survived
without that is stored off at the start, and stays off until it is turned on, parked. So is a switch that could
not be read at that start, whatever is stored beside it: left alone it would be on beside its record as soon as
it read again, with no start having seen the two together. Nothing at a start ever stores it on.

What shows it was no choice is kept until the store holds it off. The leftover, and a setting of its own that is
missing, are what a start tells an unchosen switch by, and the store's cleanup deletes the one while the manager's
defaults fill in the other. Where a start could store nothing that keeps lane centering off, not off, not the
record taken away, not the hold, neither is done to them (off_in_store, and params_migration and the manager,
which go by it): a start that ends there, by a crash or a power cut, leaves the next one everything this one
went by.

The two are read as one pair, as the store held them at one moment (snapshot()): under the lock the store itself
holds while it changes any value, so no write, by any writer, lands between the reads. The record of the choice
and the hold are read at that same moment, and the pair's second half says on only for the switch on beside the
record with nothing holding it off (Reading.pair), and with all seven of lane centering's own settings, read at
that moment too, usable (Configuration.pair). Each is read from its
own file and counts as on or off only when that file holds exactly that. A file that cannot be read, or holds
anything else, is not known, which selects nothing: it is never taken for a default or for off. Only a file that
is not there, in a folder that was opened, counts as something it does not hold. For the leftover that is off:
nothing an earlier build left. For the switch it is not on, anywhere, and a screen shows it off. To a steering
process it is not a stored off either (steering()): off is what somebody stored, a file that holds exactly that,
and only that lets what lane centering was adding be eased out. A switch that went missing was turned off by
nobody, and what was being added is taken out at once.

The steering process never waits for that lock. While a write is in progress the pair read last stands, for a
second at most on the clock of the process's own cycle, or the same in frames if that comes first (Selection).
A read that fails for any other reason is not waited out: nothing is selected from that frame on.

A choice that was lost does not come back by itself. A steering process that reads, from a store that is not
busy, that the choice it was steering with is not whole any more, or that a record of one stands beside
something that keeps it from being one, selects nothing from that reading on, whatever it reads later
(Selection.lost): its switch gone or not readable, its record gone, a setting of its own missing or not usable,
a leftover, a hold. The switch or the setting put back is not a choice made while parked. controlsd then asks
the store, once and without waiting for it, to hold lane centering off (HOLD_KEY), so that no other process and
no later start takes what was put back for the choice. The next start stores lane centering off and lifts the
hold, and it is on again only once it is turned on, parked. A switch read as stored off is none of this: that
is somebody's off, eased out, and turned on again while parked it is selected again. Neither is a store that is
busy.

A screen or a remote write checks that the car is parked last of all, after everything it had to wait for, and
takes nothing as stored that it has not read back as the byte it wrote (turn_on(), turn_off(), read_back()): the
store does not tell its caller that a write failed. A write that could not be read back is neither: it is
reported as not confirmed, never as saved and never as not saved.

Lane centering's own settings (its position in the lane, its strength and the rest: everything it reads but its
main switch) are stored the same way by a screen, by a remote write and by a backup being put back
(store_value()): parked asked last of all, by a check that waits for nothing, and nothing counted as saved that
was not read back from the setting's own file as the bytes written. One is stored in a turn, like the switch.
One thing is read first: that the write cannot
make a switch read as a choice at the next start that is none now. A setting that is missing is what tells a
start that a switch found on beside its record was never the whole configuration that was chosen, and where a
start could store nothing that keeps lane centering off, it leaves that setting missing for the next one to go
by (off_in_store). Storing the setting then would complete what nobody chose. So one of them is stored only
where the store by itself keeps lane centering off, or where lane centering runs at that moment as the whole
parked choice a start keeps, all seven settings usable before the write (_own_setting_settled). That is asked
of the store alone, so it holds for a writer with nothing of that start in its environment. Anywhere else lane
centering is first stored off, as that start would have
stored it, and the setting is written only once that was read back. It then stays off until it is turned on,
parked, after the start that lifts the hold.

A backup being made holds lane centering as on only for the same whole configuration, and takes all of it from
one reading (configuration()): the switch, the record, the hold, the leftover and the seven settings as the
store held them at one moment. Collected one after the other, a setting read before a change and a switch read
after it would go into the backup as a choice that was never made together. The seven settings go into a backup
from that one reading whether lane centering is on or off, and the reading is made in a turn, so never in the
middle of another writer's changes.

Whether a write can land during a read at all. The pair is read for steering only by controlsd, which runs only
during a drive, and which stores one thing only, during a drive or ever: the hold, where it found its choice
lost. Every other writer this tree has checks that the car is parked right before each write: the screens, a
remote write, a backup being put back (sunnylink/parked_only.py), and the manager settles what an earlier build
left and sets a missing value to its default, off, before any drive. So a write reaches a running reader only
when its check passed while parked and the write itself was held up past the start of the drive. Nothing here
leans on that. The pair is one moment's whatever is written, by however many writers, in whatever order. The
limit is a value put into the store's folder without the store, as a file: that takes no lock. The statement
checked on every command does not depend on the settings and holds then as well.

The command. The model process says, for every command it publishes, what that command holds beside the model's
own steering. It says so in modelDataV2SP, sent before the modelV2 that carries the command, and names that one
message: by the log time it was made with, and by the frame id, frame timestamp and curvature it carries. The
clock that log time is read from only runs forward, so a message made later, by this process or by one started
after it, has another. Both model processes of this build add nothing and say none. controlsd adds lane
centering only to a command it holds exactly that statement for. Any other command gets no correction on that
frame, and what lane centering was adding is dropped at once, not faded: nothing said, a statement about a
different message, one that does not name a message, one whose own event does not hold up, or one that says
Blendful, as a build that had it said of its commands and a recording of such a drive still does. A model process
that starts again and sends the same frame, timestamp and curvature sends a different message, which nothing said
earlier is about.

A statement is about one message and is never read as leave to do anything later. controlsd keeps the last two
it received only because the two messages arrive separately: the command it reads may be the one before the
newest statement. What a statement said is not lost when it is dropped to make room: a message named by a
dropped statement, or older than one, is never let through afterwards (CommandProofs.add).

Cars other than a Rivian: lane centering never runs there, and nothing else is added to the command.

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
from typing import Any, NamedTuple

from openpilot.cereal import custom

CENTERING_KEY = "LaneCenteringEnabled"
# The record that the switch was turned on while parked: stored exactly on by turn_on() alone, straight before the
# switch, and taken away by turn_off() and by a start that stores the switch off. The store declares no default
# for it, so the manager never stores it, and a build that does not have it deletes it at its start
CHOICE_KEY = "LaneCenteringParkedChoice"
# Lane centering held off, whatever the switch and the record say: stored where it had to be stored off and could
# not be. Anything in its file but a plain off holds. Only a start lifts it. No declared default either
HOLD_KEY = "LaneCenteringHeldOff"
# The same, said in the environment by the start that could not settle it, to every process it starts afterwards
HOLD_ENV = "RIVPILOT_LANE_CENTERING_HELD_OFF"
# The file an earlier build kept its Blendful switch in. Not a setting of this build: nothing here writes it, the
# store has no such key and deletes the file at the next start. It is only ever read, beside the switch
RETIRED_KEY = "Blendful"
KEYS = (RETIRED_KEY, CENTERING_KEY)

NONE = "none"
CENTERING = "centering"

KEPT = "kept"            # settle_at_start: lane centering was stored on as a whole configuration, and is left so
NOT_ON = "not on"        # it was not stored on: there is nothing a start could take for a choice
TURNED_OFF = "turned off"  # it was stored on without that, and is stored off now, or not stored at all
NOT_SETTLED = "not settled"  # it could not be read, or could not be stored off: it is held off instead (HOLD_KEY, HOLD_ENV)

LaneCorrection = custom.ModelDataV2SP.Command.LaneCorrection
PROOFS_KEPT = 2
LOCK_NAME = ".lane_correction.lock"
LOCK_TIMEOUT = 1.0  # s, the longest a writer waits for another's turn to end. A turn is a few reads and writes
STORE_LOCK_NAME = ".lock"  # the store's own: Params::put, remove and clearAll hold it while they change a value
SNAPSHOT_WAIT = 0.05  # s, the longest a reader that may wait does so for a write in progress to finish
WRITER_WAIT = 0.25  # s, the same for a writer, which reads right before and right after its own write
START_WAIT = 2.0  # s, the same for a start (settle_at_start), which has nothing to keep up with yet
PARKED_FRESH = 2.0  # s, how old the device state a parked-only write is made on may be. It is sent twice a second
VALUE_MOST = 64  # bytes, the longest value store_value() writes and reads back: a number or a switch is far shorter
SELECTION_PATIENCE = 1.0  # s, how long the pair last read stands in for a newer one while the store is busy
OWN_SETTINGS = 7  # how many settings of its own lane centering has beside its switch (lane_centering.TUNING_KEYS)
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
_WHOLE = "its own settings"  # settle_at_start: asked beside the pair, at the same moment
_MISSING = "the switch is not there"  # reading(): asked beside the switch, at the same moment (Reading.missing)


# ***** the settings *****

def selected(retired, centering) -> str:
  """What the pair selects: lane centering, only with its switch a plain True and what an earlier build left a
  plain False. Anything else is nothing: nothing in this build runs for the leftover."""
  if centering is True and retired is False:
    return CENTERING
  return NONE


def _store_root(params) -> str:
  """The folder the store keeps its own lock file in: the one above its values."""
  return os.path.dirname(os.path.normpath(params.get_param_path()))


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


def _switch(values: int, key: str) -> bool | None:
  """One of the pair, from its own file in the opened folder of values. On is a regular file that holds exactly
  1, off one that holds exactly 0. A file that is not there, in a folder that was opened, is off, whatever any
  build declares or declared as a default: lane centering runs only where it is stored on, and a leftover that
  is not there is nothing an earlier build left. Anything else is not known, and never taken for a default or
  for off: a file that cannot be opened or read, a link, a folder, an empty file, any other contents."""
  return _known(_file(values, key))


def _known(held: bool | str) -> bool | None:
  """What _file() found, as a switch: on, off (a file that is not there included), or None for not known."""
  if held is _ABSENT:
    return False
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
  No write lands while it is held here, whoever makes it: a screen, a remote write, a backup being put back.
  They are read from the files themselves, not through the store, which gives a value it could
  not read, or could not make sense of, as if it had never been stored.

  None, and only then, when a write was in progress: the lock was busy for all of `wait`, and with no `wait` it
  is not waited for at all. The caller may ask again. Anything else that goes wrong is no such thing and is
  answered at once: a lock file or a folder of values that cannot be opened gives every switch as not known."""
  held = _read(params, keys, wait, _switch)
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


def held_at_this_start() -> bool:
  """Whether the start this process came from could not settle lane centering, and holds it off (HOLD_ENV)."""
  return bool(os.environ.get(HOLD_ENV))


class Reading(NamedTuple):
  """Everything lane centering's selection rests on, as the store held it at one moment."""
  retired: bool | None  # what an earlier build left of its Blendful switch: on, off or not there, or None for not known
  switch: bool | None   # lane centering's switch as stored, the same way. On here is not yet a choice
  chosen: bool          # the record that the switch was turned on while parked holds exactly on
  held: bool            # lane centering is held off: HOLD_KEY holds anything but a plain off, or HOLD_ENV is set
  missing: bool = False  # the switch's own file is not there. `switch` is False then, and nobody stored that off

  @property
  def pair(self) -> tuple[bool | None, bool | None]:
    """(what an earlier build left, lane centering), as every reader takes it. Lane centering is on only for the
    switch stored on beside the record of the parked choice, with nothing holding it off. It is off for the
    switch stored off or not stored. Anything else is None, which selects nothing and is not off either: a
    switch that is on without the record, as a default once stored it, or one that is held off, or not known."""
    if self.switch is False:
      return self.retired, False
    return self.retired, True if self.switch is True and self.chosen and not self.held else None


def _one(values: int, key: str) -> Any:
  if key is _MISSING:
    return _file(values, CENTERING_KEY) is _ABSENT
  return _switch(values, key) if key in KEYS else _file(values, key)


def _as_read(retired: bool | None, switch: bool | None, choice: Any, hold: Any, missing: Any = False) -> Reading:
  """A Reading of what _one() gave: the record counts only as exactly on, and the hold holds as anything but a
  file that is not there or holds a plain off, and wherever this start says so. `missing`: the switch's own file
  was not there, at that same moment."""
  return Reading(retired, switch, choice is True, (hold is not _ABSENT and hold is not False) or held_at_this_start(), missing is True)


_NOTHING_KNOWN = Reading(None, None, False, True)  # of a store that could not be read at all: nothing known, and held


def reading(params, wait: float = 0.0) -> Reading | None:
  """What an earlier build left, the switch, the record of the parked choice and the hold, read at one moment
  under the store's own lock, as read_switches reads. None only when a write was in progress. A store that
  could not be read at all gives nothing as known, and held."""
  held = _read(params, (*KEYS, CHOICE_KEY, HOLD_KEY, _MISSING), wait, _one)
  if held is None:
    return None
  if isinstance(held, str):
    return _NOTHING_KNOWN
  return _as_read(*held)


def _own() -> tuple[tuple[str, ...], Callable[[str, Any], bool]]:
  """The names of lane centering's seven own settings, and what says of a value of one of them that it is of the
  setting's own type and within its own range. They are the controller's (lane_centering), which imports this
  file, so they are asked for when they are needed. Raises where they cannot be had: whoever asks then has no
  whole configuration to go by, and stores nothing."""
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS, tuning_usable
  own = tuple(TUNING_KEYS)
  if len(own) != OWN_SETTINGS or len(set(own)) != OWN_SETTINGS or CENTERING_KEY in own or not callable(tuning_usable):
    raise ValueError("lane centering's own settings are not the seven this file goes by")
  return own, tuning_usable


class Configuration(NamedTuple):
  """Everything a parked choice of lane centering consists of, as the store held all of it at one moment: the
  switch, the record, the hold and what an earlier build left (`read`), and lane centering's seven own settings."""
  read: Reading
  own: dict[str, Any] | None  # each own setting's stored value, by name: only where every one of the seven is stored as a
                              # value of its own type within its own range (_stored_values). None otherwise
  each: dict[str, Any] | None = None  # those of the seven that are stored as a value of the setting's type at all, by name,
                                      # whatever its range and however many of them there are. None: not read

  @property
  def whole(self) -> bool:
    """Each of the seven own settings is stored as a value that can be used."""
    return self.own is not None

  @property
  def chosen(self) -> bool:
    """Lane centering runs as the whole configuration that was chosen while parked: what a start keeps on
    (settle_at_start), and nothing less."""
    return self.whole and selected(*self.read.pair) == CENTERING

  @property
  def pair(self) -> tuple[bool | None, bool | None]:
    """(what an earlier build left, lane centering), as every reader that acts on it takes it: Reading.pair, and
    lane centering on only as the whole configuration. A switch on beside its record with a setting of its own
    missing or not usable is None: it selects nothing, and it is not off either."""
    retired, centering = self.read.pair
    return retired, None if centering is True and not self.whole else centering


def _configuration(params, wait: float) -> Configuration | str | None:
  """configuration(), telling a store that could not be read (_FAILED) from one that was."""
  own, usable = _own()

  def at_once(values: int, key: str) -> Any:
    return _each_stored(params, values, own) if key is _WHOLE else _one(values, key)

  held = _read(params, (*KEYS, CHOICE_KEY, HOLD_KEY, _MISSING, _WHOLE), wait, at_once)
  if held is None or isinstance(held, str):
    return held
  retired, switch, choice, hold, missing, each = held
  whole = len(each) == len(own) and all(usable(key, value) is True for key, value in each.items())
  return Configuration(_as_read(retired, switch, choice, hold, missing), dict(each) if whole else None, each)


def configuration(params, wait: float = 0.0) -> Configuration | None:
  """The whole of it at one moment, under the store's own lock: what reading() reads, and with it the value of
  each of lane centering's seven own settings. Read one after the other, the switch and its record could be
  from one moment and a setting from another, with a write by any writer in between, and what came of it would
  be a configuration nobody chose together. For what has to judge all of it as one: turning lane centering on,
  and a backup being made.

  None only when a write was in progress for all of `wait`. A store that could not be read at all, or own
  settings that could not be named, give nothing as known, held, and not whole. With no `wait` it waits for
  nothing, which is how a steering process reads it (snapshot)."""
  try:
    held = _configuration(params, wait)
  except Exception:
    held = _FAILED
  return Configuration(_NOTHING_KNOWN, None) if isinstance(held, str) else held


class Steering(NamedTuple):
  """What a steering process acts on, all of it from one reading of the store (configuration)."""
  pair: tuple[bool | None, bool | None]  # (what an earlier build left, lane centering): Configuration.pair
  own: dict[str, Any] | None  # lane centering's seven own settings, by name, as that same reading held them: where the
                              # pair selects lane centering, and only there. None wherever it selects nothing
  left: bool = False  # the pair selects nothing, and the record of a parked choice is stored all the same, or lane
                      # centering is held off, as it also is by a store that cannot be read: what was chosen is not
                      # whole, and what is missing put back would make it read as chosen again (Selection)


def steering(params, wait: float = 0.0) -> Steering | None:
  """The pair a steering process acts on and, where that pair selects lane centering, the seven own settings it
  is to steer with: the very values that were read with the switch and its record, at that one moment, and
  found usable there (Configuration.own). They are what made the configuration whole, so they are what is
  steered with, and nothing read at another moment is: a setting read again afterwards could have been stored
  since, by any writer, as something that would have selected nothing. Where the pair selects nothing there are
  none. None only when a write was in progress for all of `wait`, and with no `wait` nothing is waited for.

  To a steering process a switch that is not there is not off. It selects nothing, as everywhere, and it is None
  in this pair, not False: off is what somebody stored, a file that holds exactly that, and only that lets what
  lane centering was adding be eased out (centering_choice). A switch that went missing was not turned off by
  anybody, and what was being added is taken out at once."""
  held = configuration(params, wait)
  if held is None:
    return None
  retired, centering = held.pair
  if selected(retired, centering) == CENTERING:
    if held.whole and held.own is not None:
      return Steering((retired, centering), dict(held.own))
    centering = None  # on without the seven: Configuration.pair gives no such pair. Nothing is selected
  if centering is False and held.read.missing:
    centering = None
  return Steering((retired, centering), None, held.read.chosen or held.read.held)


def snapshot(params, wait: float = 0.0) -> tuple[bool | None, bool | None] | None:
  """The pair (what an earlier build left, lane centering) as the store held it at one moment, as a steering
  process takes it (steering): lane centering on only as the whole configuration that was chosen, and off only
  for a switch stored off. Its seven own settings are read at that same moment, under the same lock and with the
  same wait, so a switch that is on beside its record with one of them missing or not usable selects nothing:
  what a start would store off is not steered with until then. A switch that is not there is None too: not on,
  and not stored off either. None only when a write was in progress."""
  held = steering(params, wait)
  return None if held is None else held.pair


def stored(params) -> tuple[bool | None, bool | None]:
  """The pair as the store held it at one moment, for a reader that may wait a little for a write in progress.
  One that is not known is None, and so are both when no pair could be had. None selects nothing."""
  pair = snapshot(params, SNAPSHOT_WAIT)
  return (None, None) if pair is None else pair


def selection(params) -> str:
  return selected(*stored(params))


def held_off(params) -> bool:
  """Lane centering chosen beside a leftover that is not plainly off: it does not run, and a start stores it
  off (settle_at_start)."""
  retired, centering = stored(params)
  return centering is True and retired is not False


def centering_selected(params) -> bool:
  """Lane centering is what the settings select."""
  return selection(params) == CENTERING


def centering_choice(pair: tuple[bool | None, bool | None]) -> tuple[bool, bool]:
  """What controlsd takes from a pair: whether it selects lane centering, and, when it does not, whether that is
  plainly the driver's choice of no correction: both read, and both off. Only then may what lane centering was
  adding be eased out. A leftover that is on, anything that cannot be read, or a switch that is not there, which
  is None in a steering process's pair (steering), is no such choice, and what lane centering was adding is taken
  out at once."""
  retired, centering = pair
  return selected(retired, centering) == CENTERING, retired is False and centering is False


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
  """The pair the steering process acts on: the last one it read as the store held it at one moment, lane
  centering's seven own settings with it (steering). Where that pair selects lane centering, `own` holds those
  seven as that same reading held them, and they are what the process steers with: it reads none of them
  anywhere else. They stand and fall with the pair: kept while it stands in for a newer one, gone when it is.
  It is read when the process refreshes its settings, and
  on the frames after only while one is owed, never on every frame. That
  process runs a loop that must not wait, so it never waits for the store. When a new
  reading is asked for while a write is in progress, the pair read last goes on standing and the store is asked
  again on every frame. It stands until the earlier of two limits, both counted from the first time the store
  was busy and neither started over by its being busy again or by another refresh: `seconds` on the caller's
  clock, and `frames` frames. After that nothing is selected until a pair is read.

  Only a write in progress is waited out like that. A pair that could not be read for any other reason is an
  answer, taken at once: its switches are not known, and nothing is selected.

  `now` is the caller's clock in seconds, the same one on every call: cycle_time(). A clock that has gone
  backwards since the first miss ends the standing pair too. A process that has not read a pair yet has nothing
  selected.

  What was lost does not come back by itself (`lost`). A reading that was had, and neither selects lane centering
  nor holds its switch stored off, is a choice that is not whole any more where the reading before it selected
  lane centering, or where the record of a parked choice is still stored or lane centering is held off
  (Steering.left): its switch gone or unreadable, its record gone, a setting of its own missing or not usable, a
  leftover, a hold, a store that cannot be read. From that reading on this process selects nothing, whatever it
  reads later: the switch or the setting put back alone is not a choice made while parked, and this process
  cannot tell one from the other. Nothing is stored here, for that or for anything else: this only ever reads.
  The steering process that owns it asks the store to hold lane centering off
  (lane_centering.LaneCenteringController), so that no other process and no later start takes what was put back
  for the choice either. A store that is busy is none of this. The pair read last stands in for the time above,
  and what is read after it is judged as any other reading. Neither is a switch read as stored off, which is
  somebody's off, nor a store with no record and no hold in front of a process that had nothing selected: there
  is no choice in it to lose, and none comes of it but by turning lane centering on, parked (turn_on). The
  states a writer of this build passes through on its way are a switch stored off, with its record or without,
  and the whole choice: none of them reads as a choice lost. The one that would is turn_on's record beside a
  switch that was not stored at all, for the one write until the switch lands, and a start stores every switch
  that is missing. A steering process that read at that very moment would take it for lost and have it held off:
  off, until the next start."""
  def __init__(self, params, frames: int, now: float, seconds: float = SELECTION_PATIENCE):
    self._params = params
    self._frames = max(int(frames), 0)
    self._seconds = seconds
    self.pair: tuple[bool | None, bool | None] = (None, None)
    self.own: dict[str, Any] | None = None  # the seven the pair was read with, where it selects lane centering
    self.owed = 0  # how many times in a row the store has been asked for a newer pair and was busy. 0: none is owed
    self._missed_at = 0.0  # the caller's clock the first of those times
    self.lost = False  # a reading found the choice not whole: nothing is selected by this process again
    self._on = False  # the reading had last selected lane centering
    self.ask(now)

  def ask(self, now: float) -> None:
    """At each settings refresh: a newer pair is wanted, now if the store has one, else on the frames after."""
    self._take(now)

  def frame(self, now: float) -> None:
    """Once every frame. Asks again while a pair is owed, and costs nothing otherwise."""
    if self.owed:
      self._take(now)

  def _take(self, now: float) -> None:
    held = steering(self._params)
    if held is not None:
      self._read(held)
      return
    if not self.owed:
      self._missed_at = now
    self.owed += 1
    if self.owed > self._frames or not 0.0 <= now - self._missed_at < self._seconds:
      self.pair, self.own = (None, None), None

  def _read(self, held: Steering) -> None:
    """A reading that was had. Whether it selects lane centering, and whether it shows the choice lost."""
    pair, own = held.pair, held.own
    on, stored_off = centering_choice(pair)
    on = on and own is not None
    if not on and not stored_off and (held.left or self._on):
      self.lost = True
    self._on = on
    if on and self.lost:
      pair, own = (pair[0], None), None  # put back, and not chosen again: neither on nor a stored off
    self.pair, self.own, self.owed = pair, own, 0


def _lock_path(params) -> str:
  """Beside the store's own lock file, not among the values: one file for each store, whichever process asks."""
  return os.path.join(_store_root(params), LOCK_NAME)


def _turned_off(fd: int) -> int:
  """How many times lane centering has been turned off by a writer that could not have a turn: the length of the
  lock file, to which each such writer adds one byte (_say_turned_off). It only ever grows."""
  return os.fstat(fd).st_size


class Turn:
  """One writer's turn at lane centering's switch, its record and its seven own settings: open for as long as
  the lock is held (selection_lock). Whoever stores any of them does so in a turn, one at a time across every
  process and thread using the store, so what one turn read is still what the store holds when it writes, and a
  backup being put back stores all it holds of lane centering in one turn.

  One writer does not wait for a turn: the one turning lane centering off, where another has the turn
  (turn_off). It says so to that writer instead, in the lock file, and the writer whose turn it is asks here
  before it reports lane centering as on (turned_off_since).

  `said` is how many times that had been said when this writer asked for its turn: read before the lock was
  asked for the first time, never after it was had. A writer turning lane centering off that found the lock
  taken says so at once, which can be before the writer that took it has done anything else. Counted from after
  the lock was had, that off would be part of where this turn started from, and be turned on over."""
  def __init__(self, params, fd: int, said: int):
    self._root = _store_root(params)
    self._fd: int | None = fd
    self._offs = said

  def covers(self, params) -> bool:
    """Whether this turn is still open, and is a turn at that store."""
    try:
      return self._fd is not None and _store_root(params) == self._root
    except Exception:
      return False

  def turned_off_since(self) -> bool:
    """Whether a writer without a turn has turned lane centering off since this turn began. True as well where
    that cannot be told, and for a turn that is over."""
    try:
      return self._fd is None or _turned_off(self._fd) != self._offs
    except Exception:
      return True

  def end(self) -> None:
    self._fd = None


@contextmanager
def selection_lock(params, timeout: float | None = None) -> Generator[Turn]:
  """A writer's turn (Turn): held from before anything it goes by is read until the last thing it stores has
  been read back. One holder at a time across every process and thread using the store. Raises when it cannot be
  had in time: the caller then stores nothing. It is not the store's own lock, which a write needs for itself and
  nothing here holds across one. It goes with the process that holds it."""
  fd = os.open(_lock_path(params), os.O_RDWR | os.O_CREAT, 0o600)
  turn: Turn | None = None
  try:
    said = _turned_off(fd)  # before the lock is asked for: an off said from here on is one this turn began before
    deadline = time.monotonic() + (LOCK_TIMEOUT if timeout is None else timeout)
    while True:
      try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
      except BlockingIOError:
        if time.monotonic() >= deadline:
          raise TimeoutError("lane correction settings are being changed elsewhere") from None
        time.sleep(0.002)
    turn = Turn(params, fd, said)
    yield turn
  finally:
    if turn is not None:
      turn.end()
    os.close(fd)  # gives the lock up


@contextmanager
def _turn(params, within: Turn | None = None) -> Generator[Turn]:
  """The turn a writer stores in: `within`, where its caller already has one at this store, and otherwise one of
  its own, waited for no longer than LOCK_TIMEOUT. A turn is not taken twice: the second would wait for the first."""
  if isinstance(within, Turn) and within.covers(params):
    yield within
  else:
    with selection_lock(params) as turn:
      yield turn


@contextmanager
def _turn_if_free(params) -> Generator[Turn | None]:
  """A turn, where no other writer has one this instant. None where one has, or where the lock cannot be had for
  any other reason. It waits for nothing: for the writer turning lane centering off."""
  fd: int | None = None
  turn: Turn | None = None
  try:
    try:
      fd = os.open(_lock_path(params), os.O_RDWR | os.O_CREAT, 0o600)
      said = _turned_off(fd)
      fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
      turn = Turn(params, fd, said)
    except Exception:
      turn = None
    yield turn
  finally:
    if turn is not None:
      turn.end()
    if fd is not None:
      os.close(fd)  # gives the lock up, where it was had


def _say_turned_off(params) -> bool:
  """Said by a writer that turns lane centering off without a turn, to whoever has the turn: one byte added to
  the lock file, which that writer reads the length of when its turn begins and again before it reports lane
  centering as on (Turn.turned_off_since). It needs no lock and no write to the store. True once it was added."""
  try:
    fd = os.open(_lock_path(params), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o600)
  except Exception:
    return False
  try:
    before = os.fstat(fd).st_size
    return os.write(fd, b"0") == 1 and os.fstat(fd).st_size > before
  except Exception:
    return False
  finally:
    os.close(fd)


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


def _peek(params, key: str) -> bool | str:
  """What one value's own file holds this instant, as _file() tells it, waiting for nothing, or _FAILED when the
  folder of values could not be opened. For reading back a write of a value that stands alone."""
  try:
    values = os.open(os.path.normpath(params.get_param_path()), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
  except Exception:
    return _FAILED
  try:
    return _file(values, key)
  except Exception:
    return _FAILED
  finally:
    os.close(values)


def _gone(held: bool | str) -> bool:
  """Read, and not on: a plain off, or no file."""
  return held is False or held is _ABSENT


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


def _own_setting_settled(params, wait: float | None = None) -> bool | None:
  """Whether storing one of lane centering's own settings now can make nothing of what is stored read as a
  choice that it is not. A start keeps lane centering on only as a whole configuration (settle_at_start), and a
  setting of its own that is missing or cannot be used is one of the things that shows a start that a switch
  found on beside its record was no such configuration. A write of that setting takes that away. So one is
  made only where, read at one moment, either holds:

  - the store by itself keeps lane centering off at any later start, as off_in_store tells it: the switch off
    or not there, the record off or not there, or the hold there. Nothing a setting is stored as changes that;
  - or lane centering runs now as the whole parked choice a start keeps: the switch on beside its record,
    nothing holding it off, in the store or by this start (HOLD_ENV), what an earlier build left not there or
    off, and each of its seven own settings stored, before this write, as a value of its own type within its
    own range. A setting changed there is a setting of a configuration that is on, and stays on.

  False for anything else, which is lane centering not running while nothing in the store says so: held off by
  this start alone, which could not store it off, or beside a leftover, or a switch or a record that cannot be
  read, or the switch on beside its record with a setting of its own missing or not usable. That last one is
  asked of the store alone, so a writer that was not started by the start that held lane centering off, and has
  nothing of it in its environment, is told the same. None where the store could not be read, or stayed busy
  for all of `wait` (WRITER_WAIT where none is given): that is not known. Raises where the seven cannot be named."""
  own, usable = _own()

  def at_once(values: int, key: str) -> Any:
    return _complete(params, values, own, usable) if key is _WHOLE else _file(values, key)

  held = _read(params, (RETIRED_KEY, CENTERING_KEY, CHOICE_KEY, HOLD_KEY, _WHOLE), WRITER_WAIT if wait is None else wait, at_once)
  if not isinstance(held, tuple):
    return None
  retired, switch, choice, hold, whole = held
  if _gone(switch) or _gone(choice) or hold is True or hold is _NOT_PLAIN:
    return True
  return bool(switch is True and choice is True and _gone(hold) and _gone(retired) and whole is True and not held_at_this_start())


def _settle_in_store(params) -> None:
  """What a start does to a switch it does not keep, done by a writer that finds lane centering not running
  with nothing in the store saying so: the switch stored off, the record taken away, and the hold stored where
  either could not be. Each is tried whatever became of the other."""
  off = gone = False
  try:
    off = _store_off(params)
  except Exception:
    pass
  try:
    gone = _revoke_choice(params)
  except Exception:
    pass
  if not (off and gone):
    _latch_hold(params)


def store_value(params, key: str, value: Any, still_allowed: Callable[[], bool] | None = None, within: Turn | None = None) -> Outcome:
  """One write of one of lane centering's own settings, by a settings screen, a remote write or a backup being
  put back, and what became of it. In this order, each step only after the one before:

  - the bytes the store will write for `value`, as the store itself makes them. A number that is not finite, a
    value the store has no bytes for (not of the setting's type, say), or more of them than are read back, is not written at all;
  - a turn (Turn): `within`, where the caller has one, or one of its own, waited for no longer than
    LOCK_TIMEOUT. Without one nothing is written. So no other writer turns lane centering on, or stores a
    setting of its own, between what is read next and the write;
  - that the write can make nothing read as a choice that is not one (_own_setting_settled). Where lane
    centering is not running and nothing in the store says so, it is first stored off as a start would have
    stored it (_settle_in_store), after `still_allowed`, and the setting is written only once the store was
    read as keeping it off. Where that cannot be told, a store that cannot be read or stays busy, nothing is
    written. This is the one step that can wait: for a write in progress, and no longer than WRITER_WAIT each
    time it reads;
  - `still_allowed`, the caller's own check, which must wait for nothing (that no drive has started, say). It
    comes last of all and straight before the write, after everything that waited;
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
    with _turn(params, within):
      if key in _own()[0]:
        settled = _own_setting_settled(params)
        if settled is False:
          if still_allowed is not None and not still_allowed():
            return REJECTED
          _settle_in_store(params)
          settled = _own_setting_settled(params)
        if settled is not True:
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


def _revoke_choice(params) -> bool:
  """The record of the parked choice taken away: removed, or where it cannot be removed stored off. True only
  once it was read as not there or off. Nothing is written where it already reads so."""
  if _gone(_peek(params, CHOICE_KEY)):
    return True
  for revoke in (lambda: params.remove(CHOICE_KEY), lambda: params.put_bool(CHOICE_KEY, False, block=True)):
    try:
      revoke()
    except Exception:
      pass
    if _gone(_peek(params, CHOICE_KEY)):
      return True
  return False


def _latched(params) -> bool:
  """The hold read as there: a file that was opened and holds anything but a plain off. One that could not be
  opened is not known to be there, to whoever has to make it: a reader takes that same file as holding."""
  held = _peek(params, HOLD_KEY)
  return held is True or held is _NOT_PLAIN


def off_in_store(params, wait: float = START_WAIT) -> bool:
  """Whether the store by itself keeps a later start from leaving lane centering on, whatever is deleted from it
  or stored in it in between: the leftover going away, a missing setting of its own getting its default. A start
  keeps lane centering only with its switch on, the record of the parked choice on and no hold (settle_at_start),
  so the store keeps it off once any of the three is otherwise, read at one moment: the switch off or not there,
  the record off or not there, or the hold there.

  Each counts only as it was read from its own file. A store or a file that could not be read says nothing, so
  this is False then, and so is a hold that could not be opened: it may not be there at the next start. What the
  environment says (HOLD_ENV) does not count either. It is gone with the processes of this start."""
  try:
    held = _read(params, (CENTERING_KEY, CHOICE_KEY, HOLD_KEY), wait, _file)
  except Exception:
    return False
  if not isinstance(held, tuple):
    return False
  switch, choice, hold = held
  return _gone(switch) or _gone(choice) or hold is True or hold is _NOT_PLAIN


def _latch_hold(params) -> bool:
  """Lane centering held off in the store (HOLD_KEY): through the store, or where that does not land by making
  the file itself, which needs nothing the store's own write needs. True once it was read back as holding."""
  def make() -> None:
    fd = os.open(os.path.join(os.path.normpath(params.get_param_path()), HOLD_KEY),
                 os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
      os.write(fd, b"1")
      os.fsync(fd)
    finally:
      os.close(fd)

  if _latched(params):
    return True
  for latch in (lambda: params.put_bool(HOLD_KEY, True, block=True), make):
    try:
      latch()
    except Exception:
      pass
    if _latched(params):
      return True
  return False


def _lift_hold(params) -> bool:
  """The hold taken out of the store: removed, or where it cannot be removed stored off. For a start alone, and
  only after the switch read as not on and the record as gone."""
  if _gone(_peek(params, HOLD_KEY)):
    return True
  for lift in (lambda: params.remove(HOLD_KEY), lambda: params.put_bool(HOLD_KEY, False, block=True)):
    try:
      lift()
    except Exception:
      pass
    if _gone(_peek(params, HOLD_KEY)):
      return True
  return False


def _as_intended(own: dict[str, Any] | None, intended: Any) -> bool:
  """Whether lane centering's own settings, as one reading held them, are the ones it is to be turned on with:
  each one `intended` names stored as that very value, of that very type. With nothing intended, anything whole
  will do. What cannot be compared is not as intended."""
  if intended is None:
    return True
  try:
    return own is not None and all(key in own and type(own[key]) is type(value) and own[key] == value for key, value in dict(intended).items())
  except Exception:
    return False


def _turn_on(params, parked: Callable[[], bool], turn: Turn, intended: Any = None) -> Outcome:
  """turn_on(), in its turn. In this order, each step only after the one before:

  - that no writer without a turn has turned lane centering off since this turn began (Turn.turned_off_since):
    a turn that stored other things first, a backup being put back, does not turn on what was turned off while
    it did;
  - everything at one moment (configuration): what an earlier build left read as not there or off, nothing
    holding lane centering off, and each of its seven own settings stored as a value of its own type within its
    own range, and as the value `intended` names for it, where it names any. Without all of that nothing is
    stored: what a start would not keep is not turned on, and neither is a configuration other than the one that
    was asked for. This is the only step before a write that can wait: for a write in progress, and no longer
    than WRITER_WAIT;
  - `parked`, which must answer exactly True;
  - where lane centering is on already as that whole parked choice, nothing is stored at all. Everything is
    read once more, and it is confirmed only as it reads then. A writer turning it off waits for no turn, and
    anything stored here after it had read could put back what that writer took away;
  - a switch that does not read as off stored off and read as not on, and `parked` again. That is a switch
    stored on without its record, as a default once left it, and one that cannot be read and may hold on. Its
    record would select lane centering the moment it landed: before the last parked check, and for good if this
    stopped there or the record could not be taken away again. Storing it off selects nothing less: it selected
    nothing as it was. Where it cannot be made to read as not on, nothing else is written;
  - whether lane centering was turned off since this turn began, once more, and then the record of the parked
    choice stored on, and read back. It is stored before the switch so that the switch is never on without it,
    and beside a switch that reads as not on it selects nothing yet;
  - whether it was turned off, a third time, now that the record is stored: where it was, the record is taken
    away again and the switch is not written. Then `parked` again, last of all and straight before the switch,
    so that nothing any write before it waited for can have gone by since. Then the switch stored on, and read
    back;
  - whether it was turned off, whatever became of reading the switch back, and where it was read back,
    everything at one moment once more before that is asked. It is confirmed only where that reads as the whole
    parked choice, with its seven own settings exactly as they were read at the first step, and nobody has
    turned it off: the switch on beside its record, nothing holding it off, the leftover out of the way and all
    seven settings the ones it was turned on with. Where it reads as anything else, or it was turned off, the
    switch is stored off again and the record taken away.

  Turning it off is asked about after every write of this turn, and before it answers anything about a switch
  it wrote. A writer turning lane centering off waits for no turn, says so once its own write of the switch is
  behind it, and takes the record away after that (_turn_off). So one that had said so before this turn's
  record was read back is seen before the switch is written, and nothing is stored on. One that says so later
  takes the record away after this turn stored it, and is seen once the switch has landed, also where the
  switch could not be read back: a switch that may have landed on is not left beside its record because the
  store was too busy to read. It is stored off, and where neither that nor taking the record away can be read,
  lane centering is held off (HOLD_KEY) until a start settles it.

  So lane centering comes on with the last write, the switch, and with nothing before it, and stays on only as
  the configuration that was read before anything was stored. What stops before that, a parked check that
  fails, a write that does not land, or this process ending, leaves a switch that is not on. A record that was
  stored and a switch that then was not leaves the record with nothing to be the record of: it is taken away
  again, and where that fails it stands beside a switch that is not on, which the next start takes it away from.

  The record is never written beside a switch that is on. The only thing taken away on the way is a record
  this call stored itself, or one that stood beside a switch that was not on as a parked choice."""
  try:
    if turn.turned_off_since():
      return REJECTED
    held = configuration(params, WRITER_WAIT)
    if held is None or held.read.retired is not False or held.read.held or not held.whole or not _as_intended(held.own, intended):
      return REJECTED
    read, own = held.read, held.own
    if parked() is not True:
      return REJECTED
  except Exception:
    return REJECTED
  if read.switch is True and read.chosen:
    try:
      held = configuration(params, WRITER_WAIT)
    except Exception:
      held = None
    if held is None:
      return UNCONFIRMED
    return CONFIRMED if held.chosen and held.own == own else REJECTED
  if read.switch is not False:
    try:
      if not _store_off(params) or parked() is not True:
        return REJECTED
    except Exception:
      return REJECTED
  if turn.turned_off_since():
    return REJECTED  # turned off while this turn read and waited: nothing of a choice is stored after that
  try:
    params.put_bool(CHOICE_KEY, True, block=True)
  except Exception:
    pass  # what became of it is read back
  try:
    recorded = read_back(params, CHOICE_KEY, True)
  except Exception:
    recorded = UNCONFIRMED
  if recorded is not CONFIRMED:
    # The switch is not written without its record. Beside a switch that is not on nothing is on, whatever became
    # of the record
    _revoke_choice(params)
    return REJECTED
  # Asked with the record stored and the switch not yet written. Whoever turned lane centering off and said so
  # before this point is seen here, and the switch is not written. Whoever says so after it takes the record away
  # after it was stored here, since that is the last thing such a writer does
  if turn.turned_off_since():
    _revoke_choice(params)
    return REJECTED
  try:
    still_parked = parked() is True
  except Exception:
    still_parked = False
  if not still_parked:
    _revoke_choice(params)
    return REJECTED
  try:
    params.put_bool(CENTERING_KEY, True, block=True)
  except Exception:
    pass  # what became of it is read back
  try:
    outcome = read_back(params, CENTERING_KEY, True)
  except Exception:
    outcome = UNCONFIRMED
  # Whether a writer turned it off without waiting for this turn is asked after the switch, whatever became of
  # reading it back: a switch that could not be read back may have landed, on, beside the record. Such a writer
  # says so once its own write of the switch is behind it, so one that has not said so by now reads this turn's
  # switch back afterwards, and one that has is not overruled by a switch that landed after its own
  turned_off = turn.turned_off_since()
  if not turned_off and outcome is not CONFIRMED:
    if outcome is REJECTED:
      _revoke_choice(params)
    return outcome
  if not turned_off:
    # All of it once more, at one moment: a setting of its own may have been stored since the first reading, by
    # something that takes no turn. And only after that, once more, whether it was turned off
    try:
      held = configuration(params, WRITER_WAIT)
    except Exception:
      held = None
    turned_off = turn.turned_off_since()
    if held is None and not turned_off:
      return UNCONFIRMED
    if held is not None and held.chosen and held.own == own and not turned_off:
      return CONFIRMED
  off = gone = False
  try:
    off = _store_off(params)
  except Exception:
    pass
  try:
    gone = _revoke_choice(params)
  except Exception:
    pass
  if off or gone:
    return REJECTED  # read as not on, or with no record: nothing is selected
  if turned_off:
    try:
      if _latch_hold(params):
        return REJECTED  # turned off, and what this turn stored could not be taken back: held off until a start settles it
    except Exception:
      pass
  return UNCONFIRMED  # not known


def turn_on(params, parked: Callable[[], bool], intended: Any = None, within: Turn | None = None) -> Outcome:
  """The one way lane centering is ever stored on: for a settings screen, a remote write and a backup being put
  back. `parked` is the caller's own check that the car is parked now, which must wait for nothing. It is not
  optional: called without one that can be called, this stores nothing, and only an answer of exactly True
  counts. In a turn (Turn: `within`, where the caller has one, or one of its own), and with nothing else in
  between: what an earlier build left read as not there or stored off, nothing holding lane centering off and
  all seven of its own settings stored as values that can be used, `parked`, a switch that is on without its
  record or cannot be read stored off first, the record of the parked choice stored on and read back, `parked`
  again and last of all, the switch stored on, and read back, and all of it read once more at one moment
  (_turn_on). Lane centering comes on with that last write and with nothing before it, and only as a
  configuration the next start keeps. Where it is on already as that, nothing is stored.

  `intended` names values of its own settings that it is to be turned on with: a backup being put back names
  all seven as the backup holds them, a request the ones it holds. It is turned on only where each of those is
  stored as that very value when everything is first read, and it stays on only where all seven still read as
  they did then once the switch has landed. So what comes on is the configuration that was asked for, and
  never whatever another writer left in its place.

  CONFIRMED when all of it was read as the whole parked choice. REJECTED when the store does not hold the
  choice: a leftover is on or not known, or lane centering is held off, which the next start settles; a setting
  of its own is missing or cannot be used, which storing that setting while parked, or the default a start
  stores for one that is missing, puts right; a setting is not stored as `intended`; another writer turned lane
  centering off while this one had its turn; `parked` failed; no turn could be had; or a write did not land.
  UNCONFIRMED when one was written and what the store holds could not be read."""
  if not callable(parked):
    return REJECTED
  try:
    with _turn(params, within) as turn:
      return _turn_on(params, parked, turn, intended)
  except Exception:
    return REJECTED


def _turn_off(params, still_allowed: Callable[[], bool] | None, in_turn: bool) -> Outcome:
  """turn_off(), in a turn or without one. In this order:

  - the caller's own check, which decides alone, and straight after it the switch stored off;
  - without a turn, another writer has one, and may be about to store the switch on: it is told that lane
    centering was turned off (_say_turned_off), after this writer's own write of the switch. That writer asks
    before it reports lane centering as on, and stores it off again (_turn_on);
  - the switch read back, after that;
  - the record of the parked choice taken away, whatever became of the switch;
  - the hold stored (HOLD_KEY), where the switch was not read back as off and the record could not be taken
    away, and, without a turn, wherever the other writer could not be told or the record could not be taken
    away: nothing short of the hold then keeps a switch that writer stores afterwards from standing as a choice.

  Without a turn, off is reported as saved only where the store by itself keeps lane centering off whatever
  the writer whose turn it is still stores, and that writer is relied on for nothing. That is one of two
  things, each read from the store. The record read as gone, with that writer told first: it stores the record
  before it asks, and asks before it stores its switch, so a record it stores after this one took it away is
  never followed by its switch, and a switch it stores selects nothing without the record. Or the hold read as
  there, which nothing is selected beside until a start settles it. Where neither could be had, a record that
  stays and a hold that does not land, the switch read back as off may not stay off: that writer may be past
  its last question and about to store its switch on, beside its record, with nothing it can take back
  either. That is reported as not confirmed, never as saved."""
  try:
    if still_allowed is not None and not still_allowed():
      return REJECTED
  except Exception:
    return REJECTED
  try:
    params.put_bool(CENTERING_KEY, False, block=True)
  except Exception:
    pass
  told = in_turn or _say_turned_off(params)
  try:
    outcome = read_back(params, CENTERING_KEY, False)
  except Exception:
    outcome = UNCONFIRMED
  gone = held = False
  try:
    gone = _revoke_choice(params)
  except Exception:
    pass
  stands = in_turn or (told and gone)  # no other writer is on its way, or none of them can make a choice of what it stores
  try:
    if not stands or (not gone and outcome is not CONFIRMED):
      held = _latch_hold(params)
  except Exception:
    pass
  return UNCONFIRMED if outcome is CONFIRMED and not stands and not held else outcome


def turn_off(params, still_allowed: Callable[[], bool] | None = None, within: Turn | None = None) -> Outcome:
  """A settings screen, a remote write or a backup being put back turning lane centering off: the caller's own
  check, the write straight after it, and the value read back. It waits for no other writer and is refused for
  nothing but the caller's own check. CONFIRMED, REJECTED or UNCONFIRMED as for turn_on, by the switch.

  It is made in a turn (Turn) where one is free this instant, or the caller has one (`within`): no writer is
  then in the middle of turning lane centering on, and none begins until this is done. Where another writer has
  the turn it is made all the same, and that writer is told (_turn_off): whatever it was about to store, lane
  centering is not on when both are done, and a writer that had read it as on does not report it so. A switch
  that writer stores after this one has said so is stored off again by that writer itself.

  The record of the parked choice goes with it, whatever became of the switch: once off was asked for and
  allowed, nothing may count as a choice of on any more, so a switch that could not be stored off still selects
  nothing, and is stored off at the next start. Where the switch was not read back as off and the record could
  not be taken away either, lane centering is held off instead (HOLD_KEY) until a start settles it. So it is
  where another writer had the turn and either could not be told or had a record this one could not take away.
  And where it could not be held off then either, turning it off is reported as not confirmed, even with the
  switch read back as off: it is reported as saved only where the store keeps it off without that writer."""
  if isinstance(within, Turn) and within.covers(params):
    return _turn_off(params, still_allowed, True)
  with _turn_if_free(params) as turn:
    return _turn_off(params, still_allowed, turn is not None)


def latch_off(params) -> None:
  """For a start that could not even run settle_at_start: everything that keeps lane centering off, each tried
  whatever became of the others. The switch stored off or removed, the record of the parked choice taken away,
  the hold stored, and the hold said in the environment of the processes this one starts. Never raises."""
  os.environ[HOLD_ENV] = "1"
  for step in (lambda: _store_off(params), lambda: _revoke_choice(params), lambda: _latch_hold(params)):
    try:
      step()
    except Exception:
      pass


# ***** a start *****

_NO_VALUE: Any = object()  # of one of lane centering's own settings: not stored as a value of the setting's type


def _stored_value(params, values: int, key: str) -> Any:
  """One of lane centering's own settings as stored, where it is stored as a value that can be read: a regular
  file, not empty, that the store makes a value of the setting's type from. A number is a finite one, and a
  switch holds exactly on or off. _NO_VALUE for anything else. In the opened folder of values, with the store's
  lock held by the caller."""
  held = _held(values, key)
  if not isinstance(held, bytes) or not 0 < len(held) <= VALUE_MOST:
    return _NO_VALUE
  try:
    value = params.cpp2python(key, held)
  except Exception:
    return _NO_VALUE
  if isinstance(value, bool):
    if held not in (b"0", b"1"):
      return _NO_VALUE
  elif not isinstance(value, (int, float)) or not math.isfinite(value):
    return _NO_VALUE
  return value


def _each_stored(params, values: int, tuning: tuple[str, ...]) -> dict[str, Any]:
  """Those of lane centering's own settings that are stored as a value that can be read (_stored_value), by
  name, all of them from the one moment the caller holds the store's lock for."""
  found: dict[str, Any] = {}
  for key in tuning:
    value = _stored_value(params, values, key)
    if value is not _NO_VALUE:
      found[key] = value
  return found


def _stored_values(params, values: int, tuning: tuple[str, ...], usable: Callable[[str, Any], bool] | None = None) -> dict[str, Any] | None:
  """The value of each of lane centering's own settings, by name, where every one of them is stored as a value
  that can be read (_stored_value). `usable`, where given, is asked of each value as well: that it is of the
  setting's own type and within its own range (lane_centering.tuning_usable). None where any one of them is not
  that. In the opened folder of values, with the store's lock held by the caller."""
  found: dict[str, Any] = {}
  for key in tuning:
    value = _stored_value(params, values, key)
    if value is _NO_VALUE or (usable is not None and usable(key, value) is not True):
      return None
    found[key] = value
  return found


def _complete(params, values: int, tuning: tuple[str, ...], usable: Callable[[str, Any], bool] | None = None) -> bool:
  """Whether each of lane centering's own settings is stored as a value that can be used (_stored_values)."""
  return _stored_values(params, values, tuning, usable) is not None


def _store_off(params) -> bool:
  """The switch made to read as not on: stored off, or where off cannot be stored, removed. True only once it
  was read as off or as not there."""
  for store in (lambda: params.put_bool(CENTERING_KEY, False, block=True), lambda: params.remove(CENTERING_KEY)):
    try:
      store()
    except Exception:
      pass
    if _gone(_peek(params, CENTERING_KEY)):
      return True
  return False


def settle_at_start(params, tuning: tuple[str, ...], usable: Callable[[str, Any], bool] | None = None) -> str:
  """Once at every start, before the store deletes the files it has no setting for and before the manager stores
  the default of every setting that is missing, and so before anything of this build has read a setting: what an
  earlier build left is read for the last time, and lane centering is kept on only as the whole configuration
  that was chosen. `tuning` names lane centering's own settings, and `usable` says of a value of one of them
  whether it is of the setting's type and within its range.

  Lane centering is left stored on (KEPT) only when, read at one moment, its switch holds exactly on, the record
  that it was turned on while parked holds exactly on, nothing holds it off, the leftover is not there or holds
  exactly off, and each of its own settings is stored as a value that can be used (_complete). The switch and its
  settings without the record are not that: a build that declared lane centering on stored the switch on by
  default, and every start stores the default of each setting that is missing. Neither is a switch on beside a
  leftover that is on or cannot be read, nor one with a setting of its own missing, unreadable or out of range,
  nor anything at all while lane centering is held off. Such a switch is stored off, and read back as not on
  (TURNED_OFF): where off cannot be stored, its file is removed, and a switch that is not stored is off. The
  record of the choice is taken away with it, so that nothing stored later can stand beside it as a choice. The
  values of its own settings are left as they are. A switch that could not be read at all is treated the same,
  whatever is stored beside it: it may hold on, and left as it is it would be on beside its record the moment it
  read again, in this start's processes or at a later start, with no start having seen the two together. So is a
  store that could not be read at all, busy for all of START_WAIT or with nothing to open: what cannot be
  verified is not kept.

  Where the switch could not be made to read as not on (NOT_SETTLED), lane centering is held off: by the record
  being taken away, which alone leaves a switch that is on selecting nothing, by HOLD_KEY in the store, which
  every reader and turn_on() go by and which the store's cleanup does not touch, and by HOLD_ENV for every
  process this start goes on to start, which needs no write at all. A hold is stored as well where the switch
  was stored off and the record could not be taken away. So the leftover being deleted straight after, and a
  missing setting getting its default, cannot make what is left read as a choice: not in this start's processes
  and not at the next start, which finds the hold, keeps nothing on, and lifts the hold only once the switch
  reads as not on and the record as gone.

  Nothing here stores lane centering on. A switch that is not on is left as it is (NOT_ON): missing, off, or
  anything else that is no plain on, it selects nothing, whatever the leftover holds. A record found beside it is
  taken away, since it is the record of nothing, and where it cannot be, lane centering is held off as above. The
  leftover itself is not removed here. The store removes it straight after, with every other file it has no
  setting for."""
  def at_once(values: int, key: str) -> Any:
    return _complete(params, values, tuning, usable) if key is _WHOLE else _file(values, key)

  try:
    held = _read(params, (RETIRED_KEY, CENTERING_KEY, CHOICE_KEY, HOLD_KEY, _WHOLE), START_WAIT, at_once)
    if isinstance(held, tuple):
      retired, centering, choice, hold, complete = held
      holding = not _gone(hold) or held_at_this_start()
      whole = _gone(retired) and complete is True and choice is True and not holding
      if centering is True and whole:
        return KEPT
      if _gone(centering) or centering is _NOT_PLAIN:
        if not _revoke_choice(params):
          _latch_hold(params)  # a record that stays would make a choice of a switch stored on later by anything
        elif not _gone(hold):
          _lift_hold(params)
        return NOT_ON
  except Exception:
    pass
  off = False
  try:
    off = _store_off(params)
    if _revoke_choice(params) and off:
      _lift_hold(params)
      return TURNED_OFF
    _latch_hold(params)
  except Exception:
    pass
  if off:
    return TURNED_OFF
  os.environ[HOLD_ENV] = "1"
  return NOT_SETTLED


# ***** the model process *****

class CommandHistory:
  """What a model process keeps between commands: the log time of the newest one it has published. Never
  cleared: only a new process starts clean."""
  def __init__(self):
    self.published = 0


def stamp_command(sp, model_v2, log_mono_time: int, named: bool = True) -> None:
  """Say in modelDataV2SP what the command in one modelV2 message holds, naming the message: `log_mono_time`
  is the log time of the event that carries this modelV2. Nothing that identifies the message may change after
  this. A model process of this build adds nothing to the model's own steering, and says none. `named=False`
  says nothing about it: unknown."""
  command = sp.command
  command.logMonoTime = log_mono_time
  command.frameId = model_v2.frameId
  command.timestampEof = model_v2.timestampEof
  command.desiredCurvature = model_v2.action.desiredCurvature
  command.laneCorrection = LaneCorrection.none if named else LaneCorrection.unknown


def publish_command(pm, model_v2_send, sp_send, history: CommandHistory) -> None:
  """Both model processes publish the command through here. The statement goes out first, so that whichever
  command controlsd reads, the statement about it is already there to be read. It is logged before its
  command for the same reason: a replay feeds messages in log time order. A process names each log time once:
  a command whose log time is not after the last one it published is sent with nothing said for it."""
  log_mono_time = int(model_v2_send.logMonoTime)
  named = log_mono_time > history.published
  history.published = max(history.published, log_mono_time)
  stamp_command(sp_send.modelDataV2SP, model_v2_send.modelV2, log_mono_time, named)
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
    something, dropped to make room, would leave a later one calling the same command clean with nothing to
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

  def says_none(self, model_v2, log_mono_time: int) -> bool:
    """True only for the command in a message a received statement names exactly and says holds nothing beside
    the model's own steering. One that says Blendful, as a build that had it could, is not that. `log_mono_time`
    is the log time of the event this modelV2 was read from. A command older than one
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
