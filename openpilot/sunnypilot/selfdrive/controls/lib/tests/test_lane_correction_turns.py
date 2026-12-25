"""RivPilot: one writer at a time at lane centering's switch, its record and its seven own settings, and what each
of them leaves when another is in the middle of its own.

Every interleaving here is made by the test, step by step: a writer is stopped straight before one named change it
asks of the store, the other writer runs to its end, and the first goes on. Nothing is left to timing. Where two
processes are used, each waits for the other's event.

- A steering process selects lane centering only as the whole configuration: the switch, its record, nothing
  holding it off, and each of its seven own settings stored as a value it can use, read at one moment.
- A setting stored alone completes no choice, whoever stores it and whatever its environment says.
- Lane centering turned off is off, whatever a writer that was turning it on at that moment still had to store.
- It comes on only with the settings it was read with, or was asked to come on with."""
import contextlib
import fcntl
import multiprocessing
import os
import threading
from typing import Any
from unittest import mock

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS, TUNING_RANGES, tuning_usable
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (CENTERING_KEY, CHOICE_KEY, CONFIRMED, HOLD_ENV, HOLD_KEY, KEPT, NOT_ON,
                                                                         REJECTED, TURNED_OFF, UNCONFIRMED, Selection, Steering,
                                                                         centering_choice, centering_selected, configuration, off_in_store,
                                                                         selection_lock, settle_at_start, snapshot, steering, store_value, stored,
                                                                         turn_off, turn_on)
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import (PARKED, TUNING, hold, is_held, leave, put_file, raw, start_environment,
                                                                              store_busy, store_centering, store_tuning)

GAIN, DEADBAND = "LaneCenteringGain", "LaneCenteringDeadband"
CHOSEN = {key: value for key, (_default, value, _held) in TUNING.items()}  # the seven as store_tuning(chosen=True) stores them


def spoiled(key: str) -> tuple[bytes | None, ...]:
  """Everything one of lane centering's own settings can be stored as that is no value it can be used with: not
  there, empty, text, a number just past either end of its range, and for its one switch anything but 1 or 0."""
  if key not in TUNING_RANGES:
    return None, b"", b"2", b"True", b"0.5"
  _default, low, high = TUNING_RANGES[key]
  return None, b"", b"abc", b"nan", b"inf", str(low - 0.01).encode(), str(high + 0.01).encode()


class Watched:
  """The real store, with every change asked of it through this handle noted, in order, before it is made."""
  def __init__(self, params=None):
    self.params, self.changes = Params() if params is None else params, []

  def _before(self, noted) -> None:
    self.changes.append(noted)

  def put_bool(self, key, value, block=False):
    self._before(("put_bool", key, value))
    self.params.put_bool(key, value, block=True)

  def put(self, key, value, block=False):
    self._before(("put", key, value))
    self.params.put(key, value, block=True)

  def remove(self, key):
    key = key.decode() if isinstance(key, bytes) else key
    self._before(("remove", key))
    self.params.remove(key)

  def __getattr__(self, name):
    return getattr(self.params, name)


class Paused(Watched):
  """The real store as one writer uses it, with that writer stopped straight before one change it asks for
  (`before`, as Watched notes it) while `meanwhile` runs to its end: all another writer does in between. Once."""
  def __init__(self, before, meanwhile, params=None):
    super().__init__(params)
    self.before, self.meanwhile, self.paused = before, meanwhile, 0

  def _before(self, noted) -> None:
    if noted == self.before and not self.paused:
      self.paused += 1
      self.meanwhile()
    super()._before(noted)


class RecordStays(Watched):
  """A store in which the record of the parked choice can be neither removed nor stored off, and nothing says so.
  Everything else is stored as ever, the switch included."""
  def put_bool(self, key, value, block=False):
    if key == CHOICE_KEY and value is False:
      self._before(("put_bool", key, value))
      return
    super().put_bool(key, value, block)

  def remove(self, key):
    if (key.decode() if isinstance(key, bytes) else key) == CHOICE_KEY:
      self._before(("remove", CHOICE_KEY))
      return
    super().remove(key)


class NoHoldEither(RecordStays):
  """One in which the hold does not land either."""
  def put_bool(self, key, value, block=False):
    if key == HOLD_KEY:
      self._before(("put_bool", key, value))
      return
    super().put_bool(key, value, block)


class NothingOfItLands(Watched):
  """A store in which nothing lands that would keep lane centering off: not its switch, its record or its hold,
  stored or removed. Every other setting is stored as ever."""
  OWN = (CENTERING_KEY, CHOICE_KEY, HOLD_KEY)

  def put_bool(self, key, value, block=False):
    if key in self.OWN:
      self._before(("put_bool", key, value))
      return
    super().put_bool(key, value, block)

  def remove(self, key):
    if (key.decode() if isinstance(key, bytes) else key) in self.OWN:
      self._before(("remove", key))
      return
    super().remove(key)


class StaysOnceOn(Paused):
  """A store in which, once the switch was stored on, neither it nor its record can be stored off or removed.
  With `hold_lands` False the hold does not land in it either."""
  on, hold_lands = False, True

  def put_bool(self, key, value, block=False):
    if (self.on and key in (CENTERING_KEY, CHOICE_KEY) and value is False) or (key == HOLD_KEY and not self.hold_lands):
      self._before(("put_bool", key, value))
      return
    super().put_bool(key, value, block)
    self.on = self.on or (key, value) == (CENTERING_KEY, True)

  def remove(self, key):
    if self.on and (key.decode() if isinstance(key, bytes) else key) in (CENTERING_KEY, CHOICE_KEY):
      self._before(("remove", key))
      return
    super().remove(key)


@contextlib.contextmanager
def no_file_made(name: str):
  """While this lasts a file of that name cannot be made or added to by opening it, by anything in this process:
  the hold's own file, which is all that is left to a store that takes no write, or the writers' lock file, which
  a writer turning lane centering off says so in. Reading it, and locking it, go on as ever."""
  real_open = os.open

  def refuse(path, flags, *args, **kwargs):
    if isinstance(path, str) and os.path.basename(path) == name and flags & (os.O_APPEND | os.O_TRUNC):
      raise OSError("cannot write that file")
    return real_open(path, flags, *args, **kwargs)

  with mock.patch.object(os, "open", refuse):
    yield


@contextlib.contextmanager
def store_held_elsewhere(params, most: float = 10.0):
  """Another writer in the middle of a write: the store's own lock, held on a thread of its own until this ends,
  and for no longer than `most` seconds whatever happens here, so that nothing that waits for it waits for good."""
  taken, done = threading.Event(), threading.Event()

  def held():
    with store_busy(params):
      taken.set()
      done.wait(most)

  thread = threading.Thread(target=held, daemon=True)
  thread.start()
  assert taken.wait(5)
  try:
    yield
  finally:
    done.set()
    thread.join(most + 5)


@contextlib.contextmanager
def no_patience():
  """A writer that waits next to no time for another's turn: what it does when it cannot have one, without the wait."""
  with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.02):
    yield


def turned_off_said(params) -> int:
  """How many times a writer without a turn has said that it turned lane centering off (the lock file's length)."""
  try:
    return os.path.getsize(lane_correction._lock_path(params))
  except FileNotFoundError:
    return 0


class Stored(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)
    self.clear()
    self.environment = start_environment()
    self.environment.__enter__()

  def teardown_method(self):
    self.environment.__exit__(None, None, None)
    self.clear()

  def clear(self):
    for key in (CENTERING_KEY, CHOICE_KEY, *TUNING_KEYS):
      self.params.remove(key)
    hold(self.params, None)
    leave(self.params, None)

  def chosen(self, on: bool = True) -> None:
    """Lane centering's seven own settings stored as somebody set them, and lane centering on as a parked choice
    beside them, or off."""
    self.clear()
    store_tuning(self.params, chosen=True)
    if on:
      assert turn_on(self.params, PARKED) == CONFIRMED and centering_selected(self.params)
    else:
      store_centering(self.params, False)

  def own(self) -> dict[str, Any]:
    return {key: self.params.get(key) for key in TUNING_KEYS}

  def a_start(self) -> str:
    """The start after this: a new manager process, with nothing in its environment from the one before."""
    os.environ.pop(HOLD_ENV, None)
    return settle_at_start(self.params, tuple(TUNING_KEYS), tuning_usable)


class TestSteeringSelectsOnlyTheWholeConfiguration(Stored):
  def test_a_setting_of_its_own_that_is_missing_or_not_usable_selects_nothing(self):
    # review finding: the switch on beside its record, and one of its seven own settings gone or stored as
    # something it cannot be used with. A start stores that off. Until then the steering process selected it, with
    # the declared default in the setting's place: a configuration nobody chose
    now = 0.0
    for key, (_default, _value, held) in TUNING.items():
      for contents in spoiled(key):
        with self.subTest(key=key, contents=contents):
          self.chosen()
          selection = Selection(self.params, 100, now)
          assert selection.pair == (False, True) and centering_choice(selection.pair) == (True, False) and not selection.lost
          put_file(self.params, key, contents)
          now += 1.0
          selection.ask(now)  # the settings refresh
          assert selection.pair == (False, None) and selection.owed == 0, "read, and neither on nor off"
          assert centering_choice(selection.pair) == (False, False), "not selected, and not the driver's plain choice of off either"
          assert snapshot(self.params) == (False, None) and stored(self.params) == (False, None)
          assert not centering_selected(self.params) and lane_correction.selection(self.params) == lane_correction.NONE
          assert Selection(self.params, 100, now).pair == (False, None), "nor by a steering process that starts now"
          held_now = configuration(self.params)
          assert held_now is not None and held_now.read.pair == (False, True) and not held_now.whole and not held_now.chosen
          assert selection.lost, "a reading found the choice not whole: this process has none from here on"
          # review finding: with the one thing that was not usable put back as it was, the next refresh selected
          # lane centering again. Nobody turned it on again, parked: the setting put back alone is no choice
          put_file(self.params, key, held)
          assert centering_selected(self.params), "the store reads as the whole choice again"
          for later in (0.25, 0.5):
            selection.ask(now + later)
            assert selection.owed == 0 and selection.pair == (False, None) and selection.own is None, "and it selects nothing"
            assert centering_choice(selection.pair) == (False, False)
    self.chosen()
    # a start, with one of them spoiled: stored off, as the steering process already took it
    put_file(self.params, GAIN, b"5.0")
    assert not centering_selected(self.params) and self.a_start() == TURNED_OFF
    assert stored(self.params) == (False, False) and self.params.get(CHOICE_KEY) is None

  def test_whatever_else_keeps_it_from_running_still_does(self):
    # the whole configuration is one more thing asked, beside everything asked before: none of it is asked less
    self.chosen()
    for name, make, pair in (("no record", lambda: put_file(self.params, CHOICE_KEY, None), (False, None)),
                             ("held off", lambda: hold(self.params, True), (False, None)),
                             ("a leftover on", lambda: leave(self.params, True), (True, True)),
                             ("a leftover that cannot be read", lambda: leave(self.params, b"2"), (None, True)),
                             ("off", lambda: put_file(self.params, CENTERING_KEY, b"0"), (False, False))):
      with self.subTest(case=name):
        self.chosen()
        make()
        assert snapshot(self.params) == pair and not centering_selected(self.params)
    # and off is off, whatever its own settings are: nothing is asked of them for a switch that is not on
    self.chosen(on=False)
    put_file(self.params, GAIN, None)
    assert snapshot(self.params) == (False, False) == stored(self.params) and centering_choice(stored(self.params)) == (False, True)

  def test_the_steering_loop_waits_for_nothing_to_read_them(self):
    # All eleven files are read in the one read a settings refresh already made, which never waits: with a write
    # in progress it comes back at once with nothing, and the pair read last stands, as before
    self.chosen()
    waited: list[float] = []
    real = lane_correction._read

    def read(params, keys, wait, one):
      waited.append(wait)
      return real(params, keys, wait, one)

    with mock.patch.object(lane_correction, "_read", read):
      selection = Selection(self.params, 3, 0.0)
      selection.ask(0.1)
      for frame in range(5):
        selection.frame(0.1 + 0.01 * frame)
      assert waited == [0.0, 0.0], "one read at the start and one at the refresh, each waiting for nothing, and none on a frame"
      with store_held_elsewhere(self.params):
        selection.ask(1.0)
        assert selection.owed == 1 and selection.pair == (False, True), "the store was busy: the pair read last stands"
        selection.frame(1.01)
        assert selection.owed == 2 and selection.pair == (False, True)
      selection.frame(1.02)
      assert selection.owed == 0 and selection.pair == (False, True)
      assert waited == [0.0] * 5
      # and one that is not whole is taken as soon as it is read, and stands in for nothing
      put_file(self.params, DEADBAND, None)
      selection.ask(2.0)
      assert selection.pair == (False, None)
      with store_held_elsewhere(self.params):
        selection.ask(3.0)
        assert selection.owed == 1 and selection.pair == (False, None)
      assert set(waited) == {0.0}


  def test_what_it_steers_with_is_what_was_read_with_the_switch(self):
    # review finding: all seven settings were judged in the reading that selected lane centering, and only the
    # pair was handed on. The steering process then read each setting again, on its own, at a later moment. What
    # selects it and what it steers with are one reading now: the seven go with the pair
    self.chosen()
    held = steering(self.params)
    assert held == Steering((False, True), CHOSEN) and held.pair == snapshot(self.params)
    assert held.own is not None and [type(held.own[key]) for key in TUNING_KEYS] == [type(CHOSEN[key]) for key in TUNING_KEYS]
    selection = Selection(self.params, 100, 0.0)
    assert selection.pair == (False, True) and selection.own == CHOSEN
    # a setting stored since is not steered with before the pair it belongs to is read
    self.params.put(GAIN, 0.4, block=True)
    assert selection.own == CHOSEN, "between refreshes it is the seven it read"
    selection.ask(1.0)
    assert selection.pair == (False, True) and selection.own == {**CHOSEN, GAIN: 0.4}
    # wherever the pair selects nothing there is nothing to steer with: off, not whole, held off, a leftover, no record
    now = 1.0
    for name, make, pair in (("off", lambda: put_file(self.params, CENTERING_KEY, b"0"), (False, False)),
                             ("a setting out of its range", lambda: put_file(self.params, GAIN, b"5.0"), (False, None)),
                             ("a setting missing", lambda: put_file(self.params, DEADBAND, None), (False, None)),
                             ("the switch missing", lambda: put_file(self.params, CENTERING_KEY, None), (False, None)),
                             ("no record", lambda: put_file(self.params, CHOICE_KEY, None), (False, None)),
                             ("held off", lambda: hold(self.params, True), (False, None)),
                             ("a leftover on", lambda: leave(self.params, True), (True, True))):
      with self.subTest(case=name):
        self.chosen()
        now += 1.0
        selection = Selection(self.params, 100, now)
        assert selection.pair == (False, True) and selection.own == CHOSEN
        make()
        now += 1.0
        selection.ask(now)
        assert selection.pair == pair and selection.own is None
        # a switch stored off is somebody's off. Anything else that ends it is the choice lost, to the process that
        # had it selected, and to one that starts now wherever the record is still stored or something holds it off
        # (Steering.left): put back, what is missing would read as the choice again
        assert selection.lost == (name != "off")
        assert steering(self.params) == Steering(pair, None, name != "no record")
        starting = Selection(self.params, 100, now)
        assert starting.own is None and starting.lost == (name not in ("off", "no record"))
    # and with no record and no hold in the store there is no choice to lose, for a process that had none: off,
    # nothing stored at all, or a switch that is no plain value. Only turning it on, parked, makes one of that
    for switch, pair in ((b"0", (False, False)), (None, (False, None)), (b"2", (False, None)), (b"1", (False, None))):
      with self.subTest(no_record_beside=switch):
        self.chosen(on=False)
        put_file(self.params, CENTERING_KEY, switch)
        assert steering(self.params) == Steering(pair, None, False) and not Selection(self.params, 100, now).lost

  def test_while_the_store_is_busy_the_seven_stand_and_fall_with_the_pair(self):
    # the pair read last stands in for a newer one while a write is in progress. So do the seven it was read with,
    # and no others: a setting whose file changed meanwhile is not steered with beside the pair read before it
    self.chosen()
    selection = Selection(self.params, 3, 0.0)
    assert selection.own == CHOSEN
    with store_held_elsewhere(self.params):
      put_file(self.params, GAIN, b"5.0")  # as something that takes no lock leaves it: out of its range
      selection.ask(1.0)
      assert selection.owed == 1 and selection.pair == (False, True) and selection.own == CHOSEN
      for frame in range(2):
        selection.frame(1.0)
        assert selection.pair == (False, True) and selection.own == CHOSEN, frame
      selection.frame(1.0)
      assert selection.pair == (None, None) and selection.own is None, "the pair stood in for long enough: both are gone"
    selection.frame(1.0)
    assert selection.owed == 0 and selection.pair == (False, None) and selection.own is None, "read: not whole, and nothing to steer with"
    assert selection.lost, "found by a reading, once the store could be read: not by the store having been busy"
    put_file(self.params, GAIN, b"0.4")
    selection.ask(2.0)
    assert selection.pair == (False, None) and selection.own is None, "usable again is no parked choice: nothing is selected"

    # the store busy for as long, with the choice whole behind it: nothing was lost, and it is read as it stands
    self.chosen()
    selection = Selection(self.params, 3, 0.0)
    with store_held_elsewhere(self.params):
      selection.ask(1.0)
      for _frame in range(3):
        selection.frame(1.0)
      assert selection.pair == (None, None) and selection.own is None and not selection.lost
    selection.frame(1.0)
    assert selection.owed == 0 and selection.pair == (False, True) and selection.own == CHOSEN and not selection.lost

  def test_a_pair_that_says_on_without_the_seven_selects_nothing(self):
    # what steering() hands on never says on without the seven that made it so, whatever a reading claims
    self.chosen()
    whole = configuration(self.params)
    assert whole is not None and whole.chosen

    class OnWithout(lane_correction.Configuration):
      """A reading whose pair says on while it holds no seven: nothing configuration() gives, made up here."""
      @property
      def pair(self):
        return False, True

    for claimed in (OnWithout(whole.read, None, whole.each), OnWithout(whole.read, None)):
      with mock.patch.object(lane_correction, "configuration", return_value=claimed):
        assert steering(self.params) == Steering((False, None), None, True) and snapshot(self.params) == (False, None)
        selection = Selection(self.params, 100, 0.0)
        assert selection.pair == (False, None) and selection.own is None and centering_choice(selection.pair) == (False, False)
        assert selection.lost


class TestASettingAloneCompletesNoChoice(Stored):
  def test_stored_by_a_writer_that_inherited_nothing_from_the_start(self):
    # review finding: the switch on beside its record, one setting of its own missing or not usable, and a start
    # whose every attempt to keep lane centering off came to nothing in the store. Its own processes hold it off
    # by their environment. A writer that was not started by it has nothing there, read the store as lane centering
    # running, and stored the one setting: the configuration was whole, and the start after that kept it on
    for key, (_default, value, _held) in TUNING.items():
      for contents in spoiled(key)[:1] + spoiled(key)[-1:]:
        with self.subTest(key=key, contents=contents):
          self.chosen()
          put_file(self.params, key, contents)
          assert HOLD_ENV not in os.environ and not off_in_store(self.params), "nothing in the store or here says it is off"
          assert not centering_selected(self.params)
          store = Watched(self.params)
          assert store_value(store, key, value, PARKED) == CONFIRMED
          # stored off first, as that start would have stored it, and only then the setting
          assert store.changes == [("put_bool", CENTERING_KEY, False), ("remove", CHOICE_KEY), ("put", key, value)]
          assert self.own() == CHOSEN and stored(self.params) == (False, False) and self.params.get(CHOICE_KEY) is None
          assert off_in_store(self.params) and not is_held(self.params)
          for _ in range(2):
            assert self.a_start() == NOT_ON and not centering_selected(self.params)
          # and it is on again once somebody turns it on, parked
          assert turn_on(self.params, PARKED) == CONFIRMED and self.a_start() == KEPT

  def test_where_it_cannot_be_stored_off_the_setting_is_not_stored(self):
    # the same writer on a store that takes nothing that would keep lane centering off, the hold's own file included
    for key, (_default, value, _held) in TUNING.items():
      with self.subTest(key=key):
        self.chosen()
        put_file(self.params, key, None)
        store = NothingOfItLands(self.params)
        with no_file_made(HOLD_KEY):
          assert store_value(store, key, value, PARKED) == REJECTED
        assert ("put", key, value) not in store.changes and raw(self.params, key) is None, "what would complete it is not written"
        assert [change for change in store.changes if change[0] == "put"] == []
        assert self.a_start() == TURNED_OFF and not centering_selected(self.params), "and the start after it has all it needs to store it off"

  def test_a_setting_of_a_configuration_that_is_on_and_whole_is_stored_beside_it(self):
    # what the check must not take away: lane centering on as the whole parked choice, and one of its settings changed
    self.chosen()
    store = Watched(self.params)
    assert store_value(store, GAIN, 0.4, PARKED) == CONFIRMED and store.changes == [("put", GAIN, 0.4)]
    assert centering_selected(self.params) and self.a_start() == KEPT and self.params.get(GAIN) == 0.4

  def test_each_setting_is_stored_in_a_turn(self):
    # no other writer turns lane centering on, or stores another of its settings, between what a write of one read
    # and the write: it takes the turn a writer turning it on takes
    self.chosen(on=False)
    with selection_lock(self.params) as turn:
      with no_patience():
        store = Watched(self.params)
        assert store_value(store, GAIN, 0.4, PARKED) == REJECTED and store.changes == [], "another writer has the turn"
        assert turn_on(Watched(self.params), PARKED) == REJECTED
      assert self.params.get(GAIN) == CHOSEN[GAIN] and stored(self.params) == (False, False)
      # and whoever has the turn stores in it, without waiting for itself
      assert store_value(self.params, GAIN, 0.4, PARKED, within=turn) == CONFIRMED
      assert turn_on(self.params, PARKED, within=turn) == CONFIRMED
    assert not turn.covers(self.params), "a turn that is over is no turn"
    assert store_value(self.params, GAIN, 0.3, PARKED, within=turn) == CONFIRMED, "so a turn of its own is taken"
    assert self.params.get(GAIN) == 0.3 and centering_selected(self.params)


class TestTurnedOffWhileAnotherWriterTurnsItOn(Stored):
  # where the writer turning it on is stopped: straight before each of its two writes, and after its last one,
  # straight before everything is read once more
  BEFORE_THE_RECORD = ("put_bool", CHOICE_KEY, True)
  BEFORE_THE_SWITCH = ("put_bool", CENTERING_KEY, True)
  AFTER_THE_SWITCH = "after the switch"

  def enable(self, stopped_at, meanwhile) -> tuple[Any, Paused]:
    """One writer turning lane centering on, stopped once at that step while `meanwhile` runs, then going on."""
    if stopped_at != self.AFTER_THE_SWITCH:
      store = Paused(stopped_at, meanwhile, self.params)
      return turn_on(store, PARKED), store
    store = Paused(None, meanwhile, self.params)
    real, asked = lane_correction.configuration, []

    def read(params, wait=0.0):
      asked.append(wait)
      if len(asked) == 2:  # the first is what it goes by; the second comes after its last write
        assert store.changes[-1] == self.BEFORE_THE_SWITCH and self.params.get(CENTERING_KEY) is True
        meanwhile()
      return real(params, wait)

    with mock.patch.object(lane_correction, "configuration", read):
      outcome = turn_on(store, PARKED)
    assert len(asked) == 2
    return outcome, store

  def test_it_is_off_however_far_the_other_writer_had_got(self):
    # review finding: a writer stopped after it stored the record and before the switch. Another turns lane
    # centering off: the switch is stored and read back off, and the record cannot be taken away. That was
    # reported as saved. The first writer went on, stored the switch, and reported lane centering on
    for stopped_at in (self.BEFORE_THE_RECORD, self.BEFORE_THE_SWITCH, self.AFTER_THE_SWITCH):
      for store_of_the_other in (Watched, RecordStays):
        with self.subTest(stopped_at=stopped_at, other=store_of_the_other.__name__):
          self.chosen(on=False)
          said, disabled = turned_off_said(self.params), []

          def turn_it_off(store_of_the_other=store_of_the_other, disabled=disabled):
            other = store_of_the_other()
            disabled.append((turn_off(other, PARKED), other.changes, self.params.get(CENTERING_KEY)))

          enabled, store = self.enable(stopped_at, turn_it_off)
          assert store.paused == (0 if stopped_at == self.AFTER_THE_SWITCH else 1) and len(disabled) == 1
          outcome, changes, switch_then = disabled[0]
          assert outcome == CONFIRMED and switch_then is False, "off was stored and read back: it is reported as saved"
          assert changes[0] == ("put_bool", CENTERING_KEY, False)
          assert turned_off_said(self.params) == said + 1, "and said to the writer whose turn it was"
          # the writer that was turning it on does not report it on, and leaves nothing on behind it
          assert enabled == REJECTED and not enabled
          assert stored(self.params) == (False, False) and self.params.get(CENTERING_KEY) is False
          assert self.params.get(CHOICE_KEY) is None, "the record is taken away by whichever of them can"
          assert not centering_selected(self.params) and Selection(self.params, 100, 0.0).pair == (False, False)
          # review finding: where its own record could not be taken away, the writer that turned it off reported
          # that as saved and left the rest to the other writer. It holds lane centering off itself there
          # where a record stood and could not be taken away, that is: one not stored yet was never in its way
          assert is_held(self.params) == (store_of_the_other is RecordStays and stopped_at != self.BEFORE_THE_RECORD)
          assert self.own() == CHOSEN
          for _ in range(2):
            assert self.a_start() == NOT_ON and not centering_selected(self.params)
          # a writer that turns it on after that is a later choice, and is not kept from it
          assert turn_on(self.params, PARKED) == CONFIRMED and centering_selected(self.params)

  @contextlib.contextmanager
  def switch_not_read_back(self, seen: list):
    """While this lasts, a writer that reads back a switch it stored on meets a store that is busy for as long
    as that read waits: another writer's write in progress, held on a thread of its own and given up as soon as
    the read has come back. What the read made of it is appended to `seen`."""
    real = lane_correction.read_back

    def read_back(params, key, value, *args, **kwargs):
      if (key, value) != (CENTERING_KEY, True):
        return real(params, key, value, *args, **kwargs)
      with store_held_elsewhere(self.params):
        seen.append(real(params, key, value, *args, **kwargs))
      return seen[-1]

    with mock.patch.object(lane_correction, "read_back", read_back):
      yield

  def test_a_confirmed_off_stands_where_the_other_writer_could_not_read_its_switch_back(self):
    # review finding: a writer turning lane centering on has read everything and has its turn. Lane centering is
    # turned off, and that is confirmed. The first writer stores the record, stores the switch, finds the store
    # busy when it reads the switch back, and answered not confirmed there, before it asked whether lane centering
    # had been turned off. The record and the switch stood, and the next start kept lane centering on for good
    for stopped_at in (self.BEFORE_THE_RECORD, self.BEFORE_THE_SWITCH):
      for store_of_the_other in (Watched, RecordStays):
        with self.subTest(stopped_at=stopped_at, other=store_of_the_other.__name__):
          self.chosen(on=False)
          said = turned_off_said(self.params)
          disabled: list[Any] = []
          seen: list[Any] = []

          def turn_it_off(store_of_the_other=store_of_the_other, disabled=disabled):
            disabled.append(turn_off(store_of_the_other(), PARKED))
            assert self.params.get(CENTERING_KEY) is False

          with self.switch_not_read_back(seen):
            enabled, store = self.enable(stopped_at, turn_it_off)
          assert store.paused == 1 and disabled == [CONFIRMED], "off was stored, read back and reported as saved"
          assert turned_off_said(self.params) == said + 1
          if stopped_at == self.BEFORE_THE_RECORD:
            # it had said so before the switch was to be written: the switch is never stored on at all
            assert seen == [] and self.BEFORE_THE_SWITCH not in store.changes
          else:
            assert seen == [UNCONFIRMED], "the switch was stored on, and the store was too busy to read it back"
            assert store.changes.index(self.BEFORE_THE_SWITCH) < store.changes.index(("put_bool", CENTERING_KEY, False)), "stored off again"
          # the writer that was turning it on reports nothing on, and nothing it stored is left to be kept
          assert enabled == REJECTED and not enabled
          assert stored(self.params) == (False, False) and self.params.get(CENTERING_KEY) is False and self.params.get(CHOICE_KEY) is None
          assert not centering_selected(self.params) and Selection(self.params, 100, 0.0).pair == (False, False)
          assert is_held(self.params) == (store_of_the_other is RecordStays and stopped_at != self.BEFORE_THE_RECORD) and self.own() == CHOSEN
          for _ in range(2):
            assert self.a_start() == NOT_ON and not centering_selected(self.params), "the next start keeps nothing on"
          # turning it on after that, parked, is a later choice
          assert turn_on(self.params, PARKED) == CONFIRMED and centering_selected(self.params) and self.a_start() == KEPT

  def test_turned_off_before_it_stored_anything_it_stores_nothing(self):
    # the writer turning it on is stopped at its first parked check, after everything it goes by was read. It asks
    # again before the record, so not even the record is stored after an off
    for was in (False, None, "on without its record"):
      with self.subTest(switch_was=was):
        self.chosen(on=False)
        if was is None:
          put_file(self.params, CENTERING_KEY, None)
        elif was is not False:
          put_file(self.params, CENTERING_KEY, b"1")
        disabled: list[Any] = []

        def parked(disabled=disabled) -> bool:
          if not disabled:
            disabled.append(turn_off(Watched(), PARKED))
          return True

        store = Watched(self.params)
        assert turn_on(store, parked) == REJECTED and disabled == [CONFIRMED]
        assert [change for change in store.changes if change[2:] == (True,)] == [], "nothing of a choice was stored"
        assert stored(self.params) == (False, False) and self.params.get(CHOICE_KEY) is None and not is_held(self.params)
        assert self.a_start() == NOT_ON and turn_on(self.params, PARKED) == CONFIRMED

  def test_where_what_it_stored_cannot_be_taken_back_it_is_held_off(self):
    # the same, where the writer that was turning it on can neither store its switch off again nor take the record
    # away, and the one that turned it off could not take the record away either. Lane centering is held off
    # (HOLD_KEY) until a start settles it, whether or not the switch could be read back.
    # review finding: the writer that turned it off reported that as saved before anything held it off, and where
    # the other writer's hold did not land the switch and its record stayed on behind a saved off. It holds lane
    # centering off itself before it answers, and where its hold does not land it does not answer saved
    for read_back in (True, False):
      for hold_lands in (True, False):
        with self.subTest(read_back=read_back, hold_lands=hold_lands):
          self.chosen(on=False)
          disabled: list[Any] = []
          seen: list[Any] = []

          def turn_it_off(disabled=disabled, hold_lands=hold_lands):
            other = RecordStays() if hold_lands else NoHoldEither()
            disabled.append(turn_off(other, PARKED))
            assert ("put_bool", HOLD_KEY, True) in other.changes and is_held(self.params) == hold_lands, "before it answered"

          store = StaysOnceOn(self.BEFORE_THE_SWITCH, turn_it_off, self.params)
          store.hold_lands = hold_lands
          with contextlib.ExitStack() as stack:
            if not read_back:
              stack.enter_context(self.switch_not_read_back(seen))
            if not hold_lands:
              stack.enter_context(no_file_made(HOLD_KEY))  # nor by making its file
            enabled = turn_on(store, PARKED)
          assert store.paused == 1 and seen == ([] if read_back else [UNCONFIRMED])
          assert self.params.get(CENTERING_KEY) is True and self.params.get(CHOICE_KEY) is True, "neither could be taken back"
          if hold_lands:
            assert disabled == [CONFIRMED], "saved: the store holds it off, whatever the other writer stores after that"
            assert ("put_bool", HOLD_KEY, True) not in store.changes, "and nothing was left to the other writer"
            assert enabled == REJECTED and is_held(self.params) and not centering_selected(self.params)
            assert Selection(self.params, 100, 0.0).pair == (False, None)
            assert self.a_start() == TURNED_OFF and stored(self.params) == (False, False) and not is_held(self.params)
            assert self.params.get(CHOICE_KEY) is None and self.a_start() == NOT_ON
          else:
            assert disabled == [UNCONFIRMED] and not disabled[0], "not reported as saved: nothing it could store keeps it off"
            assert ("put_bool", HOLD_KEY, True) in store.changes, "the other writer could not hold it off either"
            assert enabled == UNCONFIRMED and not enabled, "never reported as saved, and never as not saved"
            assert centering_selected(self.params) and not is_held(self.params), "left on, and neither of them said otherwise"
          self.clear()

  def test_off_is_reported_as_saved_only_where_the_store_keeps_it_off_by_itself(self):
    # review finding: every way the writer turning it off can be placed, against a writer turning it on that can
    # take nothing back once its switch is on, and cannot hold lane centering off. Reported as saved, lane centering
    # is off and stays off, whatever that writer stores after it. Where nothing it could store keeps it off, it is
    # not reported as saved
    for stopped_at in (self.BEFORE_THE_RECORD, self.BEFORE_THE_SWITCH):
      for store_of_the_other in (Watched, RecordStays, NoHoldEither):
        for told in (True, False):
          with self.subTest(stopped_at=stopped_at, other=store_of_the_other.__name__, told=told):
            self.chosen(on=False)
            said, disabled = turned_off_said(self.params), []

            def turn_it_off(store_of_the_other=store_of_the_other, told=told, disabled=disabled):
              with contextlib.ExitStack() as stack:
                if not told:
                  stack.enter_context(no_file_made(lane_correction.LOCK_NAME))
                disabled.append(turn_off(store_of_the_other(), PARKED))
              assert self.params.get(CENTERING_KEY) is False

            store = StaysOnceOn(stopped_at, turn_it_off, self.params)
            store.hold_lands = False
            with no_file_made(HOLD_KEY):  # the hold lands only through a store that takes it: not NoHoldEither, not this writer's
              enabled = turn_on(store, PARKED)
            assert store.paused == 1 and len(disabled) == 1 and turned_off_said(self.params) == said + told
            record_gone = stopped_at == self.BEFORE_THE_RECORD or store_of_the_other is Watched
            holds = store_of_the_other is not NoHoldEither
            if (told and record_gone) or holds:
              assert disabled == [CONFIRMED]
              assert is_held(self.params) == (holds and not (told and record_gone)), "held off exactly where telling and the record did not do"
              assert not enabled and not centering_selected(self.params), "off, whatever the other writer stored after it"
              assert lane_correction.off_in_store(self.params) is True
              assert Selection(self.params, 100, 0.0).own is None
              assert self.a_start() in (NOT_ON, TURNED_OFF) and stored(self.params) == (False, False) and not is_held(self.params)
              assert self.params.get(CHOICE_KEY) is None and self.a_start() == NOT_ON
            else:
              assert disabled == [UNCONFIRMED] and not disabled[0], "neither saved nor not saved"
              assert not is_held(self.params)
              # and that is the truth of it: the other writer, told of nothing it could act on in time, left it on
              assert not enabled or centering_selected(self.params)
              assert enabled != REJECTED or not centering_selected(self.params)
            self.clear()

  def test_turned_off_straight_after_the_other_writer_had_its_turn_and_before_it_did_anything(self):
    # review finding: a writer counted what had been turned off from after it had the writers' lock. One that
    # turned lane centering off found the lock taken, said so at once, and was done before the first writer had
    # counted: its off was where that turn started from, and lane centering was turned on over it, with no store
    # failing anywhere. The count is taken before the lock is asked for
    real = fcntl.flock

    def off_once_the_lock_is_had(disabled: list):
      def flock(fd, operation):
        real(fd, operation)
        if os.fstat(fd).st_ino == os.stat(lane_correction._lock_path(self.params)).st_ino and not disabled:
          disabled.append(None)  # once, and not by the writer turning it off, which never has this lock
          disabled[0] = turn_off(Watched(), PARKED)
      return mock.patch.object(lane_correction.fcntl, "flock", flock)

    for was_on in (False, True):
      with self.subTest(turning_on=True, was_on=was_on):
        self.chosen(on=was_on)
        said, disabled = turned_off_said(self.params), []
        store = Watched(self.params)
        with off_once_the_lock_is_had(disabled):
          enabled = turn_on(store, PARKED)
        assert disabled == [CONFIRMED] and turned_off_said(self.params) == said + 1, "said to the writer that had the lock"
        assert enabled == REJECTED and store.changes == [], "nothing is turned on, or stored at all, over that off"
        assert stored(self.params) == (False, False) and self.params.get(CHOICE_KEY) is None and not centering_selected(self.params)
        assert not is_held(self.params) and self.a_start() == NOT_ON
        # an off that was over before the turn was asked for is no part of it: turning it on then is a later choice
        assert turn_on(self.params, PARKED) == CONFIRMED and centering_selected(self.params)
    # the turn itself says so, to whoever stores in it
    self.chosen(on=False)
    disabled = []
    with off_once_the_lock_is_had(disabled), selection_lock(self.params) as turn:
      assert disabled == [CONFIRMED] and turn.turned_off_since()
      store = Watched(self.params)
      assert turn_on(store, PARKED, within=turn) == REJECTED and store.changes == []
      # a setting of its own is still stored in that turn: beside lane centering off it completes nothing
      assert store_value(self.params, GAIN, 0.4, PARKED, within=turn) == CONFIRMED
    assert stored(self.params) == (False, False) and self.params.get(GAIN) == 0.4
    # and the writer turning it off, where it gets the turn itself: nothing said, nothing to miss
    self.chosen()
    said = turned_off_said(self.params)
    assert turn_off(self.params, PARKED) == CONFIRMED and turned_off_said(self.params) == said

  def test_where_the_other_writer_cannot_be_told_it_is_held_off(self):
    # the lock file cannot be added to, so the writer whose turn it is learns nothing from it: lane centering is
    # held off in the store instead, which that writer reads before it reports anything, and a start settles
    for stopped_at in (self.BEFORE_THE_RECORD, self.BEFORE_THE_SWITCH, self.AFTER_THE_SWITCH):
      for store_of_the_other in (Watched, RecordStays):
        with self.subTest(stopped_at=stopped_at, other=store_of_the_other.__name__):
          self.chosen(on=False)
          said, disabled = turned_off_said(self.params), []

          def turn_it_off(store_of_the_other=store_of_the_other, disabled=disabled):
            with no_file_made(lane_correction.LOCK_NAME):
              disabled.append(turn_off(store_of_the_other(), PARKED))

          enabled, _store = self.enable(stopped_at, turn_it_off)
          assert disabled == [CONFIRMED] and turned_off_said(self.params) == said and is_held(self.params)
          assert enabled == REJECTED and stored(self.params)[1] is not True and not centering_selected(self.params)
          assert self.params.get(CENTERING_KEY) is False and self.params.get(CHOICE_KEY) is None
          assert turn_on(self.params, PARKED) == REJECTED, "held off until a start settles it"
          assert self.a_start() == NOT_ON and not is_held(self.params) and not centering_selected(self.params)
          assert turn_on(self.params, PARKED) == CONFIRMED

  def test_where_it_can_be_neither_told_nor_held_off_it_is_not_reported_as_saved(self):
    # nothing is left that keeps the other writer's switch from standing: turning it off is then not confirmed,
    # with the switch read back as off, and it is never reported as saved beside lane centering left on
    for stopped_at in (self.BEFORE_THE_RECORD, self.BEFORE_THE_SWITCH, self.AFTER_THE_SWITCH):
      with self.subTest(stopped_at=stopped_at):
        self.chosen(on=False)
        disabled: list[Any] = []

        def turn_it_off(disabled=disabled):
          with no_file_made(lane_correction.LOCK_NAME), no_file_made(HOLD_KEY):
            disabled.append(turn_off(NoHoldEither(), PARKED))
          assert self.params.get(CENTERING_KEY) is False

        enabled, _store = self.enable(stopped_at, turn_it_off)
        assert disabled == [UNCONFIRMED] and not disabled[0], "neither saved nor not saved: the page is told to look again"
        assert not is_held(self.params)
        if stopped_at == self.AFTER_THE_SWITCH:
          # the writer turning it on reads its own switch as off after that, and reports nothing on
          assert enabled == REJECTED and stored(self.params) == (False, False)
        else:
          assert enabled == CONFIRMED and centering_selected(self.params), "the later write stands, and nobody was told otherwise"

  def test_turned_off_with_no_other_writer_about_takes_the_turn_and_says_nothing(self):
    self.chosen()
    said = turned_off_said(self.params)
    assert turn_off(self.params, PARKED) == CONFIRMED and turned_off_said(self.params) == said
    assert stored(self.params) == (False, False) and not is_held(self.params)
    # in a turn of the caller's own it says nothing either, and waits for nothing
    self.chosen()
    with selection_lock(self.params) as turn:
      assert turn_off(self.params, PARKED, within=turn) == CONFIRMED and not turn.turned_off_since()
    assert turned_off_said(self.params) == said and stored(self.params) == (False, False)
    # with the record left behind and no other writer about, nothing is held off: no later write can make it on
    self.chosen()
    assert turn_off(RecordStays(self.params), PARKED) == CONFIRMED
    assert stored(self.params) == (False, False) and not is_held(self.params) and self.params.get(CHOICE_KEY) is True
    assert self.a_start() == NOT_ON and self.params.get(CHOICE_KEY) is None

  def test_a_turn_learns_only_of_what_was_turned_off_since_it_began(self):
    self.chosen(on=False)
    with selection_lock(self.params):
      assert turn_off(Params(), PARKED) == CONFIRMED  # said to this turn, and to no later one
    with selection_lock(self.params) as turn:
      assert not turn.turned_off_since()
      assert turn_off(Params(), PARKED) == CONFIRMED
      assert turn.turned_off_since()
      # and the turn does not turn on what was turned off while it had other things to store
      store = Watched(self.params)
      assert turn_on(store, PARKED, within=turn) == REJECTED and store.changes == []
    assert turn.turned_off_since() and not turn.covers(self.params), "a turn that is over says so of itself"
    assert turn_on(self.params, PARKED) == CONFIRMED

  def test_a_refused_turn_off_says_nothing_and_changes_nothing(self):
    self.chosen()
    with selection_lock(self.params) as turn:
      store = Watched()
      assert turn_off(store, lambda: False) == REJECTED and store.changes == [] and not turn.turned_off_since()
    assert centering_selected(self.params)

  def test_two_processes(self):
    # the same with each writer a process of its own, as a settings screen and the remote settings service are:
    # one stopped straight before it stores the switch on, until the other has turned lane centering off
    ctx = multiprocessing.get_context("fork")
    for record_stays in (False, True):
      with self.subTest(record_stays=record_stays):
        self.chosen(on=False)
        at_the_switch, turned_off, results = ctx.Event(), ctx.Event(), ctx.Queue()
        enabling = ctx.Process(target=_turn_on_stopped_before_the_switch, args=(at_the_switch, turned_off, results))
        enabling.start()
        assert at_the_switch.wait(30), "the first writer is at its last write, with the record stored"
        assert self.params.get(CHOICE_KEY) is True and self.params.get(CENTERING_KEY) is False
        disabling = ctx.Process(target=_turn_off_in_this_process, args=(record_stays, results))
        disabling.start()
        assert results.get(timeout=30) == ("off", str(CONFIRMED))
        disabling.join(30)
        turned_off.set()
        assert results.get(timeout=30) == ("on", str(REJECTED))
        enabling.join(30)
        assert enabling.exitcode == 0 and disabling.exitcode == 0
        assert stored(self.params) == (False, False) and self.params.get(CHOICE_KEY) is None
        assert is_held(self.params) == record_stays, "held off by the writer that could not take its record away"
        assert self.a_start() == NOT_ON and not is_held(self.params)


def _turn_on_stopped_before_the_switch(at_the_switch, go_on, results):
  def wait_for_the_other():
    at_the_switch.set()
    assert go_on.wait(30)

  results.put(("on", str(turn_on(Paused(("put_bool", CENTERING_KEY, True), wait_for_the_other), PARKED))))


def _turn_off_in_this_process(record_stays, results):
  results.put(("off", str(turn_off(RecordStays() if record_stays else Params(), PARKED))))


class TestItComesOnOnlyWithTheSettingsItWasReadWith(Stored):
  def test_turned_on_only_with_the_settings_it_was_asked_to_come_on_with(self):
    self.chosen(on=False)
    for intended in ({GAIN: 0.8}, {**CHOSEN, DEADBAND: 0.05}, {GAIN: 1}, {"LaneCenteringSingleLine": 1}, {"LaneCenteringSingleLine": 1.0},
                     {GAIN: "0.2"}, {GAIN: None}, {"NotOneOfThem": 1.0}, 5, [GAIN], "LaneCenteringGain"):
      with self.subTest(intended=intended):
        store = Watched(self.params)
        assert turn_on(store, PARKED, intended) == REJECTED and store.changes == [], "nothing is stored for another configuration"
        assert stored(self.params) == (False, False)
    for intended in (None, {}, {GAIN: CHOSEN[GAIN]}, dict(CHOSEN)):
      with self.subTest(intended=intended):
        store_centering(self.params, False)
        assert turn_on(self.params, PARKED, intended) == CONFIRMED and centering_selected(self.params)
        # and on already, it is confirmed only as that configuration too
        assert turn_on(self.params, PARKED, intended) == CONFIRMED
        assert turn_on(self.params, PARKED, {GAIN: 0.8}) == REJECTED and centering_selected(self.params), "refused, and left as it was"

  def test_a_setting_changed_under_it_by_something_that_takes_no_turn(self):
    # Every writer of this build stores a setting in a turn. Something that goes round them all, and changes one
    # between what turning it on read and its last write, leaves a configuration nobody chose: it is not left on
    for stopped_at in TestTurnedOffWhileAnotherWriterTurnsItOn.BEFORE_THE_RECORD, TestTurnedOffWhileAnotherWriterTurnsItOn.BEFORE_THE_SWITCH:
      for name, change in (("another usable value", lambda: Params().put(GAIN, 0.8, block=True)),
                           ("taken away", lambda: put_file(self.params, GAIN, None)),
                           ("out of range", lambda: put_file(self.params, DEADBAND, b"7.0"))):
        with self.subTest(stopped_at=stopped_at, change=name):
          self.chosen(on=False)
          store = Paused(stopped_at, change, self.params)
          assert turn_on(store, PARKED) == REJECTED and store.paused == 1
          assert stored(self.params) == (False, False) and self.params.get(CHOICE_KEY) is None and not centering_selected(self.params)
          assert self.a_start() == NOT_ON
    # on already, and changed between its two readings: not confirmed as the configuration it was asked about
    self.chosen()
    real, asked = lane_correction.configuration, []

    def read(params, wait=0.0):
      asked.append(wait)
      if len(asked) == 2:
        Params().put(GAIN, 0.8, block=True)
      return real(params, wait)

    with mock.patch.object(lane_correction, "configuration", read):
      store = Watched(self.params)
      assert turn_on(store, PARKED) == REJECTED and store.changes == [] and len(asked) == 2
