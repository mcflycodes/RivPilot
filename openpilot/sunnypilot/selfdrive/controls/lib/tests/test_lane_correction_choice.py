"""RivPilot: lane centering is on only as a choice made while the car was parked. Turning it on and off, and what a
start keeps of it: a switch that is on without the record of that choice, or beside anything an earlier build
left, or without its own settings whole, comes up off, and a switch that cannot be stored off is held off."""
import contextlib
import itertools
import multiprocessing
import os
import re
import threading
import time
from typing import Any
from unittest import mock

from openpilot.common.params import ParamKeyFlag, Params, UnknownKeyName
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (CENTERING_KEY, CHOICE_KEY, CONFIRMED, HOLD_ENV, HOLD_KEY, KEPT, KEYS, NOT_ON,
                                                                         NOT_SETTLED, REJECTED, RETIRED_KEY, TURNED_OFF, UNCONFIRMED,
                                                                         centering_selected, held_off, latch_off, read_back, read_switches,
                                                                         selection_lock, settle_at_start, stored, turn_off, turn_on)
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import (PARKED, TUNING, BusyOnceWritten, hold, hold_store, is_held, put_file,
                                                                              put_folder, put_link, raw, raw_or_none, record_choice,
                                                                              start_environment, store_busy, store_pair, values_folder)


class HeldBeforeWrite:
  """The store as one writer uses it. Its write that turns lane centering on is held, after everything it read,
  until every writer sharing `barrier` is at its own such write, or until it has waited as long as the barrier
  allows."""
  def __init__(self, barrier):
    self.params = Params()
    self.barrier = barrier
    self.together: bool | None = None  # whether the others were at their writes too. None: never got to its write

  def put_bool(self, key, value, block=False):
    if value:
      try:
        self.barrier.wait()
        self.together = True
      except threading.BrokenBarrierError:
        self.together = False
    self.params.put_bool(key, value, block=True)

  def __getattr__(self, name):
    return getattr(self.params, name)


def _turn_on_in_this_process(name, barrier, results):
  store = HeldBeforeWrite(barrier)
  results.put((name, str(turn_on(store, PARKED)), store.together))


class Watched:
  """The real store, with every change asked of it through this handle noted, in order, before it is made."""
  def __init__(self, params):
    self.params, self.changes = params, []

  def put_bool(self, key, value, block=False):
    self.changes.append(("put_bool", key, value))
    self.params.put_bool(key, value, block=True)

  def put(self, key, value, block=False):
    self.changes.append(("put", key, value))
    self.params.put(key, value, block=True)

  def remove(self, key):
    self.changes.append(("remove", key))
    self.params.remove(key)

  def __getattr__(self, name):
    return getattr(self.params, name)


ON = [("put_bool", CHOICE_KEY, True), ("put_bool", CENTERING_KEY, True)]  # all turn_on ever asks of the store, in order
OFF = [("put_bool", CENTERING_KEY, False), ("remove", CHOICE_KEY)]  # and turn_off, of a switch that was a parked choice


class TestTurningItOn(OpenpilotTestCase):
  """A screen, a remote write and a backup being put back turn lane centering on through turn_on, in different
  processes, and nothing else stores it on. It stores the record of the parked choice with the switch, and
  turn_off takes the record away with it."""

  def setup_method(self):
    self.params = Params()
    self.store(False, False)

  def store(self, retired, centering):
    store_pair(self.params, retired, centering)

  def test_stored_only_while_nothing_an_earlier_build_left_says_otherwise(self):
    # Not through the store, which has no such setting and would give a value it cannot read as off
    for left, allowed in ((None, True), (b"0", True), (b"1", False), (b"", False), (b"2", False), (b"0\n", False), (b"1\n", False),
                          (b"00", False), (b"true", False), (b"off", False)):
      with self.subTest(left=left):
        self.store(left, False)
        store = Watched(self.params)
        outcome = turn_on(store, PARKED)
        assert outcome == (CONFIRMED if allowed else REJECTED) and bool(outcome) == allowed
        assert self.params.get(CENTERING_KEY) is allowed and raw(self.params, CENTERING_KEY) == (b"1" if allowed else b"0")
        assert store.changes == (ON if allowed else []), "the record, then the switch, and nothing else is ever stored by it"
        assert raw(self.params, CHOICE_KEY) == (b"1" if allowed else None)
        assert raw(self.params, RETIRED_KEY) == left, "the leftover is not written, and not removed: the next start settles it"
        if allowed:
          assert turn_on(self.params, PARKED) == CONFIRMED and centering_selected(self.params), "on already: stored again, nothing changes"
        else:
          assert not centering_selected(self.params)
    for spoil in (lambda: put_folder(self.params, RETIRED_KEY), lambda: put_link(self.params, RETIRED_KEY, CENTERING_KEY),
                  lambda: put_link(self.params, RETIRED_KEY, "nowhere")):
      self.store(None, False)
      spoil()
      assert turn_on(self.params, PARKED) == REJECTED and self.params.get(CENTERING_KEY) is False
    put_file(self.params, RETIRED_KEY, None)
    self.store(False, False)
    with store_busy(self.params), mock.patch.object(lane_correction, "WRITER_WAIT", 0.05):
      store = Watched(self.params)
      assert turn_on(store, PARKED) == REJECTED and store.changes == [], "busy for as long as a writer waits: not known to be off"

  def test_the_callers_own_check_is_made_under_the_lock(self):
    lock_file = lane_correction._lock_path(self.params)
    seen = []

    def parked():
      # nobody else can have the lock while this runs
      with self.assertRaises(TimeoutError), selection_lock(self.params, timeout=0.02):
        pass
      seen.append(stored(self.params))
      return len(seen) > 1

    assert not turn_on(self.params, parked) and stored(self.params) == (False, False)
    assert turn_on(self.params, parked) and stored(self.params) == (False, True)
    # asked once and refused, then before the record and again before the switch: nothing is on until the last
    assert seen == [(False, False), (False, False), (False, False)]
    with selection_lock(self.params):  # given up afterwards, both times
      pass
    assert os.path.exists(lock_file)

  def test_nothing_is_stored_when_it_cannot_be_done_safely(self):
    # the lock held elsewhere for longer than a writer waits
    with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.05), selection_lock(self.params):
      assert not turn_on(self.params, PARKED)
    assert stored(self.params) == (False, False)
    assert turn_on(self.params, PARKED)
    self.store(False, False)

    class Broken:
      def __init__(self, params, fail):
        self.params, self.fail = params, fail

      def __getattr__(self, name):
        if name == self.fail:
          raise OSError(name)
        return getattr(self.params, name)

    for fail in ("put_bool", "get_param_path"):  # the write failing, no place for the lock
      assert not turn_on(Broken(self.params, fail), PARKED), fail
      assert stored(self.params) == (False, False)
    put_folder(self.params, RETIRED_KEY)  # the leftover unreadable
    assert not turn_on(self.params, PARKED) and self.params.get(CENTERING_KEY) is False
    put_file(self.params, RETIRED_KEY, b"0")

    def fails():
      raise RuntimeError("cannot tell whether parked")
    assert not turn_on(self.params, fails) and stored(self.params) == (False, False)

  # --- review follow-up: a write that failed does not say so, so nothing counts as stored until it is read back

  class Dropped:
    """The store when its writes fail: the write is asked for and nothing is stored, and nothing says so. That is
    all the store's caller is ever told about a write that could not be made."""
    def __init__(self, params):
      self.params, self.asked = params, []

    def put_bool(self, key, value, block=False):
      self.asked.append((key, value))

    def __getattr__(self, name):
      return getattr(self.params, name)

  def test_a_write_that_does_not_land_is_not_reported_as_stored(self):
    self.store(False, False)
    store = self.Dropped(self.params)
    # the record did not land, so the switch is not even asked for: it is never on without its record
    assert not turn_on(store, PARKED) and store.asked == [(CHOICE_KEY, True)] and stored(self.params) == (False, False)
    self.store(False, True)
    store = self.Dropped(self.params)
    assert not turn_off(store) and store.asked == [(CENTERING_KEY, False)]
    # off was asked for and allowed. The switch still says on, and is no choice any more: its record went
    assert raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, CHOICE_KEY) is None
    assert stored(self.params) == (False, None) and not centering_selected(self.params)
    assert turn_off(self.params) and self.params.get(CENTERING_KEY) is False, "and one that lands is"

  def test_the_real_store_failing_to_write_is_not_reported_as_stored(self):
    # Something in the way of the value's file that the store cannot replace: its write fails, and it says nothing
    with self.subTest(way="a folder where the file goes"):
      put_folder(self.params, CENTERING_KEY)
      self.params.put_bool(CENTERING_KEY, True, block=True)  # the store's own write: no error, and nothing stored
      assert os.path.isdir(self.params.get_param_path(CENTERING_KEY))
      assert not turn_on(self.params, PARKED) and not turn_off(self.params)
      assert os.path.isdir(self.params.get_param_path(CENTERING_KEY))
      put_file(self.params, CENTERING_KEY, b"0")
      assert turn_on(self.params, PARKED) and stored(self.params) == (False, True)
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    with self.subTest(way="values that may not be written"):
      self.store(False, False)
      os.chmod(folder, 0o555)
      try:
        assert not turn_on(self.params, PARKED)
        assert stored(self.params) == (False, False)
      finally:
        os.chmod(folder, 0o775)
      assert turn_on(self.params, PARKED)
      os.chmod(folder, 0o555)
      try:
        assert not turn_off(self.params)
        assert stored(self.params) == (False, True)
      finally:
        os.chmod(folder, 0o775)
      assert turn_off(self.params) and stored(self.params) == (False, False)

  def test_turning_it_off(self):
    # never refused for what an earlier build left: on, not known, or not there
    for left in (b"1", b"0", b"", b"2", None):
      with self.subTest(left=left):
        self.store(left, True)
        store = Watched(self.params)
        assert turn_off(store) == CONFIRMED and store.changes == OFF
        assert self.params.get(CENTERING_KEY) is False and raw(self.params, RETIRED_KEY) == left
        assert raw(self.params, CHOICE_KEY) is None, "the record of the choice goes with the switch"
        store = Watched(self.params)
        assert turn_off(store) and store.changes == OFF[:1], "off already: stored again, nothing changes"
    put_folder(self.params, RETIRED_KEY)
    self.params.put_bool(CENTERING_KEY, True, block=True)
    assert turn_off(self.params) and self.params.get(CENTERING_KEY) is False
    put_file(self.params, RETIRED_KEY, b"1")
    # the lock a writer turning it on holds taken elsewhere: off is stored all the same, and waits for nobody
    self.params.put_bool(CENTERING_KEY, True, block=True)
    with selection_lock(self.params):
      start = time.monotonic()
      assert turn_off(self.params) and time.monotonic() - start < 0.5
    # the caller's own check comes first, and decides
    self.store(True, True)
    seen = []
    assert not turn_off(self.params, lambda seen=seen: bool(seen.append(stored(self.params))))
    assert seen == [(True, True)] and stored(self.params) == (True, True)

    def fails():
      raise RuntimeError("cannot tell whether parked")
    assert not turn_off(self.params, fails) and stored(self.params) == (True, True)
    assert raw(self.params, CHOICE_KEY) == b"1", "refused by the caller's check: nothing was touched, the record included"
    assert turn_off(self.params, lambda: True) and self.params.get(CENTERING_KEY) is False and raw(self.params, CHOICE_KEY) is None

  def test_the_stores_read_lock_is_not_held_while_a_value_is_written(self):
    # A write needs the store's lock to itself. Held here across one, shared, the write would never finish
    for change in (turn_on, turn_off):
      self.store(False, False)
      done = []
      writer = threading.Thread(target=lambda change=change, done=done: done.append(change(self.params, PARKED)))
      start = time.monotonic()
      writer.start()
      writer.join(10)
      assert done == [CONFIRMED] and time.monotonic() - start < 5.0

  # --- review follow-up: the caller's check comes last of all, after everything a write waits for, and what became
  # --- of a write is told by the byte the store holds: confirmed, rejected, or not confirmed

  def test_only_a_confirmed_write_is_true(self):
    assert CONFIRMED and not REJECTED and not UNCONFIRMED
    assert (CONFIRMED, REJECTED, UNCONFIRMED) == ("confirmed", "rejected", "unconfirmed")
    assert len({CONFIRMED, REJECTED, UNCONFIRMED}) == 3

  def test_the_callers_check_comes_after_everything_the_write_waits_for(self):
    # A drive that starts while the leftover is being read, which can wait for a write in progress. The caller's
    # check is the only thing that can see it, so it is asked after that read and straight before each write
    order: list[tuple] = []
    parked = [True]
    read, put_bool = lane_correction.reading, Params.put_bool

    def reading_then_driving(params, wait=0.0):
      held = read(params, wait)
      order.append(("read", wait))
      parked[0] = False  # the drive starts during the wait: after what was read, before the write
      return held

    def still_parked():
      order.append(("asked", parked[0]))
      return parked[0]

    def writing(params, name, value, block=False):
      order.append(("write", name, value))
      put_bool(params, name, value, block)

    with mock.patch.object(lane_correction, "reading", reading_then_driving), mock.patch.object(Params, "put_bool", writing):
      assert turn_on(self.params, still_parked) == REJECTED
      # one reading, of the leftover and the hold, and then the caller's check: last, and no write after it
      assert order == [("read", lane_correction.WRITER_WAIT), ("asked", False)]
      assert stored(self.params) == (False, False) and raw(self.params, CHOICE_KEY) is None, "nothing was stored"
      # turning it off waits for nothing before the check, and the write comes straight after it
      parked[0] = True
      self.params.put_bool(CENTERING_KEY, True, block=True)
      del order[:]
      assert turn_off(self.params, still_parked) == CONFIRMED and order == [("asked", True), ("write", CENTERING_KEY, False)]
      parked[0] = False
      assert turn_off(self.params, still_parked) == REJECTED and order[2:] == [("asked", False)]
    # with no drive starting: read, then asked straight before the record, and asked again straight before the switch
    self.store(False, False)
    del order[:]
    parked[0] = True

    def only_reading(params, wait=0.0):
      order.append(("read", wait))
      return read(params, wait)

    with mock.patch.object(lane_correction, "reading", only_reading), mock.patch.object(Params, "put_bool", writing):
      assert turn_on(self.params, still_parked) == CONFIRMED
    assert order == [("read", lane_correction.WRITER_WAIT), ("asked", True), ("write", CHOICE_KEY, True),
                     ("asked", True), ("write", CENTERING_KEY, True)]

  def test_a_drive_that_starts_between_the_record_and_the_switch_leaves_neither(self):
    answers = iter((True, False))
    store = Watched(self.params)
    assert turn_on(store, lambda: next(answers)) == REJECTED
    assert store.changes == [("put_bool", CHOICE_KEY, True), ("remove", CHOICE_KEY)], "the record is taken away again, the switch never asked for"
    assert raw(self.params, CHOICE_KEY) is None and stored(self.params) == (False, False)
    # the same beside a switch that was already stored on with no record, where the record is what would select it
    store_pair(self.params, False, True, chosen=False)
    assert stored(self.params) == (False, None)
    asked = []
    assert turn_on(self.params, lambda: bool(asked.append(stored(self.params)))) == REJECTED
    assert asked == [(False, None)] and raw(self.params, CHOICE_KEY) is None, "parked is asked before the record is stored"
    assert turn_on(self.params, PARKED) == CONFIRMED and stored(self.params) == (False, True), "and turned on while parked it is a choice"

  def test_it_is_never_stored_on_without_a_parked_check_that_says_exactly_yes(self):
    # The check is not optional. Without one that can be called nothing is asked of the store at all
    for check in (None, True, 1, "parked", object()):
      with self.subTest(check=check):
        store = Watched(self.params)
        assert turn_on(store, check) == REJECTED and store.changes == []  # ty: ignore[invalid-argument-type]
        assert stored(self.params) == (False, False) and raw(self.params, CHOICE_KEY) is None
    with self.assertRaises(TypeError):
      turn_on(self.params)  # ty: ignore[missing-argument]
    # one that answers anything but exactly True is a refusal, however true it looks
    for answer in (False, None, 0, 1, "yes", [True], object()):
      with self.subTest(answer=answer):
        store = Watched(self.params)
        assert turn_on(store, lambda answer=answer: answer) == REJECTED and store.changes == []  # ty: ignore[invalid-argument-type]
        assert stored(self.params) == (False, False)
    assert turn_on(self.params, lambda: True) == CONFIRMED
    # every caller in this tree hands it its own: a screen's press, and a remote write or a backup being put back
    root = os.path.normpath(os.path.join(os.path.dirname(lane_correction.__file__), "..", "..", "..", ".."))
    callers = []
    for folder, _, names in os.walk(root):
      if os.sep + "tests" in folder:
        continue
      for name in (name for name in names if name.endswith(".py")):
        with open(os.path.join(folder, name), errors="replace") as f:
          source = f.read()
        for call in re.findall(r"(?<!def )(?<![\w.])turn_on\(([^()\n]+)\)", source):
          callers.append(name)
          assert [part.strip() for part in call.split(",")] == ["params", "parked"], f"{name}: turn_on({call})"
    assert sorted(callers) == ["lane_correction.py", "parked_only.py"], callers

  def test_it_is_not_stored_on_while_held_off_and_only_a_start_lifts_that(self):
    for contents in (b"1", b"", b"2"):
      hold(self.params, contents)
      store = Watched(self.params)
      assert turn_on(store, PARKED) == REJECTED and store.changes == [] and stored(self.params) == (False, False)
    put_folder(self.params, HOLD_KEY)
    assert turn_on(self.params, PARKED) == REJECTED
    put_file(self.params, HOLD_KEY, None)
    hold(self.params, True)
    assert turn_off(self.params, PARKED) == CONFIRMED and raw(self.params, HOLD_KEY) == b"1", "turning it off lifts nothing"
    hold(self.params, False)
    assert turn_on(self.params, PARKED) == CONFIRMED

  def test_a_switch_that_cannot_be_stored_off_selects_nothing_once_off_was_asked_for(self):
    # failed off write: the store drops the write of off, or cannot make it. The record is taken away, which alone
    # leaves the switch selecting nothing, here and after any number of starts and cleanups
    class OffDropped(Watched):
      def put_bool(self, key, value, block=False):
        self.changes.append(("put_bool", key, value))
        if key != CENTERING_KEY:
          self.params.put_bool(key, value, block=True)

    self.store(False, True)
    store = OffDropped(self.params)
    assert turn_off(store, PARKED) == REJECTED and store.changes == OFF
    assert raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, CHOICE_KEY) is None and raw(self.params, HOLD_KEY) is None
    assert stored(self.params) == (False, None) and not centering_selected(self.params)
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
    assert not centering_selected(self.params)

    # the record cannot be taken away either, by removing it or by storing it off: held off instead
    class NothingLands(Watched):
      def put_bool(self, key, value, block=False):
        self.changes.append(("put_bool", key, value))

      def remove(self, key):
        self.changes.append(("remove", key))

    self.store(False, True)
    store = NothingLands(self.params)
    assert turn_off(store, PARKED) == REJECTED
    assert store.changes == [*OFF, ("put_bool", CHOICE_KEY, False), ("put_bool", HOLD_KEY, True)]
    assert raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, CHOICE_KEY) == b"1", "neither could be changed"
    assert raw(self.params, HOLD_KEY) == b"1", "so the hold's own file was made, which needs none of what failed"
    assert stored(self.params) == (False, None) and not centering_selected(self.params)
    assert turn_on(self.params, PARKED) == REJECTED, "and it is not turned on again before a start has settled it"
    # a write of off that lands needs no hold, even where the record stays
    put_file(self.params, HOLD_KEY, None)

    class RecordStays(Watched):
      def put_bool(self, key, value, block=False):
        self.changes.append(("put_bool", key, value))
        if key == CENTERING_KEY:
          self.params.put_bool(key, value, block=True)

      def remove(self, key):
        self.changes.append(("remove", key))

    store = RecordStays(self.params)
    assert turn_off(store, PARKED) == CONFIRMED and store.changes == [*OFF, ("put_bool", CHOICE_KEY, False)]
    assert raw(self.params, HOLD_KEY) is None and stored(self.params) == (False, False)

  def test_a_value_read_this_instant_waits_for_nothing_and_is_never_a_default(self):
    # what a caller's last check reads the store's own parked record with
    stored_now = lane_correction.stored_now
    for contents, held in ((b"1", True), (b"0", False), (b"", None), (b"1\n", None), (b"2", None), (None, None)):
      with self.subTest(contents=contents):
        put_file(self.params, "IsOffroad", contents)
        assert stored_now(self.params, "IsOffroad") is held
    put_folder(self.params, "IsOffroad")
    assert stored_now(self.params, "IsOffroad") is None
    put_file(self.params, "IsOffroad", b"1")
    with store_busy(self.params):  # a write in progress: not waited for, and the value read as it is
      start = time.monotonic()
      assert stored_now(self.params, "IsOffroad") is True and time.monotonic() - start < 0.2
    for key in KEYS:  # never stored: off to what reads the pair, and no value here
      put_file(self.params, key, None)
      assert read_switches(self.params, (key,)) == (False,) and stored_now(self.params, key) is None
      put_file(self.params, key, b"0")

    class Nowhere:
      def get_param_path(self, key=""):
        return os.path.join("/no/such/folder/d", key)

    assert stored_now(Nowhere(), "IsOffroad") is None

  def test_a_write_is_confirmed_only_by_the_byte_the_store_holds(self):
    # A switch that was never stored reads as off wherever the pair is read. Not here: a write of off that never
    # landed would be confirmed by a switch that is merely not there
    key = CENTERING_KEY
    put_file(self.params, key, None)
    assert read_switches(self.params, (key,)) == (False,), "off, to anything that reads the pair"
    assert read_back(self.params, key, False) == REJECTED and read_back(self.params, key, True) == REJECTED
    store = self.Dropped(self.params)
    assert turn_off(store) == REJECTED and store.asked == [(key, False)], "written, dropped, and not confirmed by its not being there"
    assert not os.path.lexists(self.params.get_param_path(key))
    store = self.Dropped(self.params)
    assert turn_on(store, PARKED) == REJECTED and store.asked == [(CHOICE_KEY, True)], "a turning on that never landed is not on"
    assert not os.path.lexists(self.params.get_param_path(key)) and read_switches(self.params, (key,)) == (False,)
    assert turn_off(self.params) == CONFIRMED and read_back(self.params, key, False) == CONFIRMED
    # everything else a switch's file can be
    for contents, on, off in ((b"1", CONFIRMED, REJECTED), (b"0", REJECTED, CONFIRMED), (b"", REJECTED, REJECTED), (b"1\n", REJECTED, REJECTED),
                              (b"11", REJECTED, REJECTED), (b"true", REJECTED, REJECTED)):
      with self.subTest(contents=contents):
        put_file(self.params, key, contents)
        assert (read_back(self.params, key, True), read_back(self.params, key, False)) == (on, off)
    put_folder(self.params, key)
    assert read_back(self.params, key, True) == REJECTED == read_back(self.params, key, False), "there, and no value"
    put_link(self.params, key, "IsOffroad")
    self.params.put_bool("IsOffroad", True, block=True)
    assert read_back(self.params, key, True) != CONFIRMED, "a link to a file that holds it is not the switch holding it"
    put_file(self.params, key, b"1")

  def test_a_write_that_cannot_be_read_back_is_neither_saved_nor_not_saved(self):
    # The store could not be read at all: its lock busy for as long as a writer waits, or nothing to open
    key = CENTERING_KEY
    put_file(self.params, key, b"1")
    with store_busy(self.params):
      assert read_back(self.params, key, True, 0.05) == UNCONFIRMED == read_back(self.params, key, False, 0.05)
    assert read_back(self.params, key, True) == CONFIRMED

    class Nowhere:
      def __init__(self, params):
        self.params = params

      def get_param_path(self, key=""):
        return os.path.join("/no/such/folder/d", key)

      def __getattr__(self, name):
        return getattr(self.params, name)

    assert read_back(Nowhere(self.params), key, True) == UNCONFIRMED
    if os.geteuid() != 0:
      path = self.params.get_param_path(key)
      os.chmod(path, 0)
      try:
        assert read_back(self.params, key, True) == UNCONFIRMED, "it may hold it: it cannot be opened"
      finally:
        os.chmod(path, 0o600)

  def test_a_write_that_lands_while_the_store_stays_busy_is_not_called_unsaved(self):
    # The write lands, and then other writers have the store's lock for longer than this one waits to read its
    # value back. It is stored. Calling it not saved would be as wrong as calling it saved without looking
    assert lane_correction.WRITER_WAIT == 0.25
    for change, value in ((turn_on, True), (turn_off, False)):
      with self.subTest(change=change.__name__):
        self.store(False, not value)
        store = BusyOnceWritten(self.params, lane_correction.WRITER_WAIT + 0.75)
        outcome = change(store, PARKED)
        assert self.params.get(CENTERING_KEY) is value, "it landed"
        assert outcome == UNCONFIRMED and not outcome, "and is called neither saved nor not saved"
        store.settle()
        assert read_back(self.params, CENTERING_KEY, value) == CONFIRMED
        # another writer that is done in less than a writer waits is waited out
        self.store(False, not value)
        store = BusyOnceWritten(self.params, 0.05)
        assert change(store, PARKED) == CONFIRMED
        store.settle()

  def test_the_lock_file_is_not_one_of_the_stored_values(self):
    with selection_lock(self.params):
      pass
    lock_file = lane_correction._lock_path(self.params)
    values = os.path.normpath(self.params.get_param_path())
    assert os.path.dirname(lock_file) == os.path.dirname(values) and os.path.basename(lock_file) == lane_correction.LOCK_NAME
    assert lane_correction.LOCK_NAME not in os.listdir(values)
    assert stored(self.params) == (False, False)

  def test_two_writers_turning_it_on_take_turns(self):
    # Each writer is held at its write, after all it read, until the other is at its own write too. Without the lock
    # both get there together. With it the second cannot read until the first has stored, so they never are
    for _ in range(2):
      self.store(False, False)
      barrier = threading.Barrier(2, timeout=0.3)  # less than a writer waits for the lock
      stores = {name: HeldBeforeWrite(barrier) for name in ("a screen", "a remote write")}
      results: dict[str, Any] = {}

      def writer(name, stores=stores, results=results):
        results[name] = turn_on(stores[name], PARKED)

      threads = [threading.Thread(target=writer, args=(name,)) for name in stores]
      for thread in threads:
        thread.start()
      for thread in threads:
        thread.join(10)
      assert list(results.values()) == [CONFIRMED, CONFIRMED] and stored(self.params) == (False, True)
      assert [store.together for store in stores.values()] == [False, False], "never at their writes together"

  def test_two_writers_in_two_processes_take_turns(self):
    # the same, with each writer a process of its own, as a settings screen and the remote settings service are
    ctx = multiprocessing.get_context("fork")
    self.store(False, False)
    barrier, results = ctx.Barrier(2, timeout=0.3), ctx.Queue()
    processes = [ctx.Process(target=_turn_on_in_this_process, args=(name, barrier, results)) for name in ("a screen", "a remote write")]
    for process in processes:
      process.start()
    got = {name: (outcome, together) for name, outcome, together in (results.get(timeout=20) for _ in processes)}
    for process in processes:
      process.join(10)
      assert process.exitcode == 0
    assert set(got.values()) == {(str(CONFIRMED), False)} and stored(self.params) == (False, True)


class Dropped(Watched):
  """A store whose writes of a switch do not land, and say nothing."""
  def put_bool(self, key, value, block=False):
    self.changes.append(("put_bool", key, value))


class Stuck(Dropped):
  """One that cannot remove a value either."""
  def remove(self, key):
    self.changes.append(("remove", key))


class RaisingWrite(Watched):
  """A store whose writes of a switch fail, and say so."""
  def put_bool(self, key, value, block=False):
    self.changes.append(("put_bool", key, value))
    raise OSError("no space left")


class Raising(RaisingWrite):
  """One that cannot remove a value either, and says so."""
  def remove(self, key):
    self.changes.append(("remove", key))
    raise OSError("read-only")


def start_defaults(params) -> None:
  """What the manager does after the cleanup at every start, for lane centering's eight settings: the declared
  default stored for each that has none. (test_the_whole_start_as_the_manager_runs_it runs the manager's own.)"""
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS
  for key in PARAM_KEYS:
    if (default := params.get_default_value(key)) is not None and params.get(key) is None:
      params.put(key, default, block=True)


SWITCH_OFF = [("put_bool", CENTERING_KEY, False)]  # all a start asks of the store for a switch it stores off
CHOICE_GONE = [("remove", CHOICE_KEY)]  # and for the record of the choice beside it
# everything a start asks of a store in which nothing lands: off, the switch removed, the record removed and
# stored off, and the hold, which it then makes as a file of its own
EVERYTHING = [*SWITCH_OFF, ("remove", CENTERING_KEY), *CHOICE_GONE, ("put_bool", CHOICE_KEY, False), ("put_bool", HOLD_KEY, True)]


class TestAtAStart(OpenpilotTestCase):
  """settle_at_start, which the manager runs at every start before the store deletes the files it has no setting
  for and before it stores the default of every setting that is missing: lane centering stays on only as the
  whole configuration that was chosen while parked, nothing at a start ever stores it on, and where it cannot be
  stored off it is held off through the cleanup, the processes of that start, and the starts after it."""

  SPOILED_NUMBERS = (b"", b"abc", b"nan", b"inf", b"-inf", b"0.3x", b"1" * 65)
  SPOILED_SWITCHES = (b"", b"2", b"true", b"1\n")
  LEFT_UNREADABLE = (b"", b"2", b"1\n", b"0\n", b"00", b"off", b"\x00")
  OUT_OF_RANGE = {"LaneCenteringOffset": (-0.31, 0.5), "LaneCenteringE2EAuthority": (-0.1, 1.1), "LaneCenteringGain": (-0.1, 1.01, 5.0),
                  "LaneCenteringDeadband": (-0.01, 0.16), "LaneCenteringSingleLineEdgeDist": (1.19, 1.81, 0.0),
                  "LaneCenteringSingleLineLaneDist": (1.19, 1.81)}

  def setup_method(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS, TUNING_KEYS, tuning_usable
    self.params = Params()
    self.tuning = TUNING_KEYS
    self.usable = tuning_usable
    os.environ.pop(HOLD_ENV, None)  # as a start finds its environment. The test's own is put back after it
    assert set(TUNING_KEYS) == set(TUNING) and len(TUNING_KEYS) == 7 and set(PARAM_KEYS) == {CENTERING_KEY, *TUNING_KEYS}

  def configure(self, retired, centering, missing=(), spoiled=None, chosen=None, held=None):
    """The store as a start finds it: the leftover, the switch (bytes for something that is no plain value), the
    record of the parked choice (there beside a switch that is on unless `chosen` says otherwise), the hold, and
    lane centering's seven own settings, each as somebody set it and none at its default, but for those `missing`
    or `spoiled`. Nothing in the environment holds lane centering off."""
    os.environ.pop(HOLD_ENV, None)
    for key, (default, value, held_bytes) in TUNING.items():
      if key in missing:
        self.params.remove(key)
      elif raw_or_none(self.params, key) != held_bytes:
        put_file(self.params, key, None)
        self.params.put(key, value, block=True)
        assert raw(self.params, key) == held_bytes and value != default
    for key, contents in (spoiled or {}).items():
      put_file(self.params, key, contents)
    store_pair(self.params, retired, centering if centering is None or isinstance(centering, bool) else None, chosen)
    if isinstance(centering, bytes):
      put_file(self.params, CENTERING_KEY, centering)
    hold(self.params, held)

  def files(self):
    folder = values_folder(self.params)
    return {name: raw(self.params, name) for name in os.listdir(folder) if os.path.isfile(os.path.join(folder, name))}

  def settle(self, params=None):
    """One start's step, with what it asked the store to change."""
    store = Watched(self.params if params is None else params)
    return settle_at_start(store, self.tuning, self.usable), store.changes

  def cleanup(self):
    """The rest of what the manager does to the store at a start: the files it has no setting for deleted, the
    declared default stored for every setting that has none, and, where this start could not store lane centering
    off, everything that keeps it off tried once more."""
    from openpilot.sunnypilot.system import params_migration
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
    start_defaults(self.params)
    params_migration.hold_lane_centering_off(self.params)

  def restart(self):
    """A start after this one: a new manager process, with nothing in its environment from the one before."""
    os.environ.pop(HOLD_ENV, None)
    outcome = self.settle()
    self.cleanup()
    return outcome

  def never_on(self, starts=3):
    """Through this start's cleanup and defaults, in the processes it starts, and through the starts after it:
    lane centering is not selected, a steering process that starts reads nothing selected, and it reads as on
    again only once it is turned on, parked."""
    self.cleanup()
    assert not centering_selected(self.params) and lane_correction.Selection(self.params, 100, 0.0).pair[1] is not True
    for _ in range(starts):
      outcome, _ = self.restart()
      assert outcome != KEPT
      assert not centering_selected(self.params) and lane_correction.Selection(self.params, 100, 0.0).pair[1] is not True

  def test_kept_only_as_the_whole_configuration_that_was_chosen_while_parked(self):
    # The switch exactly on, the record that it was turned on while parked exactly on, nothing holding it off, the
    # leftover not there or exactly off, and all seven of its own settings stored as values of their own type and
    # range. All nine are left byte for byte
    nine = {CENTERING_KEY: b"1", CHOICE_KEY: b"1", **{key: held for key, (_, _, held) in TUNING.items()}}
    assert nine["LaneCenteringOffset"] == b"0.29" and len(nine) == 9
    for retired in (None, False):
      with self.subTest(retired=retired):
        self.configure(retired, True)
        before = self.files()
        assert {key: before[key] for key in nine} == nine
        for _ in range(3):  # and at every start after it
          assert self.settle() == (KEPT, [])
          assert self.files() == before
          assert centering_selected(self.params) and not held_off(self.params)
    # at their defaults they are as much a configuration, once it was chosen: a stored default is a stored value
    for key, (default, _, _) in TUNING.items():
      self.params.put(key, default, block=True)
    assert self.settle() == (KEPT, []) and centering_selected(self.params)
    # and it is the one turn_on leaves: turned on while parked, it is kept at the starts after it
    assert turn_off(self.params, PARKED) == CONFIRMED and self.settle() == (NOT_ON, [])
    assert turn_on(self.params, PARKED) == CONFIRMED
    for _ in range(3):
      assert self.restart() == (KEPT, []) and centering_selected(self.params)
    # a hold that is stored as a plain off holds nothing
    self.configure(False, True, held=False)
    assert self.settle() == (KEPT, [])

  def test_the_switch_and_all_seven_settings_without_the_record_are_no_choice(self):
    # What a build that declared lane centering on left: the switch stored on by default, and every one of its own
    # settings stored, by somebody or as its default. That is all eight valid values, and nothing in them says
    # anyone chose it. Off is stored, and it stays off until it is turned on, parked
    for retired in (None, False):
      for at_defaults in (False, True):
        with self.subTest(retired=retired, at_defaults=at_defaults):
          self.configure(retired, True, chosen=False)
          if at_defaults:
            for key, (default, _, _) in TUNING.items():
              self.params.put(key, default, block=True)
          before = self.files()
          assert CHOICE_KEY not in before and before[CENTERING_KEY] == b"1" and set(TUNING) <= set(before)
          assert not centering_selected(self.params), "not selected even before the start has stored it off"
          assert self.settle() == (TURNED_OFF, SWITCH_OFF)
          assert self.files() == before | {CENTERING_KEY: b"0"}, "its own settings are left as they are"
          self.never_on()
          assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None
          assert turn_on(self.params, PARKED) == CONFIRMED and self.restart() == (KEPT, [])
    # a record that is anything but exactly on is no record
    for contents in (b"0", b"", b"2", b"1\n", b"11", b"true"):
      with self.subTest(record=contents):
        self.configure(False, True, chosen=contents)
        outcome, changes = self.settle()
        assert outcome == TURNED_OFF and changes[:1] == SWITCH_OFF and set(changes[1:]) <= {*CHOICE_GONE}
        assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) in (None, b"0")
        self.never_on(1)
    for spoil in (lambda: put_folder(self.params, CHOICE_KEY), lambda: put_link(self.params, CHOICE_KEY, CENTERING_KEY)):
      self.configure(False, True, chosen=False)
      spoil()
      outcome, _ = self.settle()
      # a folder in the record's place cannot be removed or written over: the switch is off, and it is held off as well
      assert outcome == TURNED_OFF and raw(self.params, CENTERING_KEY) == b"0" and not centering_selected(self.params)
      put_file(self.params, CHOICE_KEY, None)
      put_file(self.params, HOLD_KEY, None)

  def test_once_turned_off_nothing_but_a_parked_choice_turns_it_on_again(self):
    # Turned on while parked, then turned off: the record went with the switch
    self.configure(False, False)
    assert turn_on(self.params, PARKED) == CONFIRMED and self.restart() == (KEPT, [])
    assert turn_off(self.params, PARKED) == CONFIRMED
    assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None
    assert self.restart() == (NOT_ON, [])
    # The switch found stored on again with all seven settings, as a build that declares it on by default leaves it
    # where it finds no value, or as any write that is not turn_on would: no choice, and stored off
    for lost in (False, True):
      if lost:
        self.params.remove(CENTERING_KEY)
      self.params.put_bool(CENTERING_KEY, True, block=True)
      assert not centering_selected(self.params)
      assert self.settle() == (TURNED_OFF, SWITCH_OFF)
      self.never_on()
    # Even where the record outlived the switch being off: a start takes it away, as the record of nothing, so a
    # switch stored on afterwards has none beside it
    self.configure(False, False)
    record_choice(self.params, True)
    assert self.settle() == (NOT_ON, CHOICE_GONE) and raw(self.params, CHOICE_KEY) is None
    self.params.put_bool(CENTERING_KEY, True, block=True)
    assert not centering_selected(self.params) and self.settle() == (TURNED_OFF, SWITCH_OFF)
    # and a start that stores the switch off takes the record away with it
    self.configure(True, True)
    assert self.settle() == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE]) and raw(self.params, CHOICE_KEY) is None
    self.cleanup()
    self.params.put_bool(CENTERING_KEY, True, block=True)
    assert not centering_selected(self.params) and self.restart()[0] == TURNED_OFF

  def test_on_beside_a_leftover_that_is_on_is_turned_off(self):
    # Both stored on: an earlier build ran neither, or, where it did not look, both. Neither is a choice of lane
    # centering alone. Off is stored and the record taken away, its own settings and the leftover are left as they are
    self.configure(True, True)
    before = self.files()
    assert held_off(self.params) and not centering_selected(self.params)
    assert self.settle() == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE])
    after = {key: value for key, value in before.items() if key != CHOICE_KEY} | {CENTERING_KEY: b"0"}
    assert self.files() == after and raw(self.params, RETIRED_KEY) == b"1"
    assert not centering_selected(self.params) and not held_off(self.params)
    assert self.settle() == (NOT_ON, []), "a second start finds nothing to do"
    assert self.files() == after
    self.never_on()

  def test_on_beside_a_leftover_that_cannot_be_read_is_turned_off(self):
    spoils: dict = {contents: (lambda contents=contents: put_file(self.params, RETIRED_KEY, contents)) for contents in self.LEFT_UNREADABLE}
    spoils.update({"a folder": lambda: put_folder(self.params, RETIRED_KEY),
                   "a link to a file that holds off": lambda: put_link(self.params, RETIRED_KEY, "LaneCenteringSingleLineOff"),
                   "a link to nothing": lambda: put_link(self.params, RETIRED_KEY, "nowhere"),
                   "a pipe": lambda: os.mkfifo(os.path.join(values_folder(self.params), RETIRED_KEY))})
    put_file(self.params, "LaneCenteringSingleLineOff", b"0")
    for name, spoil in spoils.items():
      with self.subTest(left=name):
        put_file(self.params, RETIRED_KEY, None)
        self.configure(None, True)
        spoil()
        assert self.settle() == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE])
        assert raw(self.params, CENTERING_KEY) == b"0" and not centering_selected(self.params)
        assert {key: raw(self.params, key) for key in TUNING} == {key: held for key, (_, _, held) in TUNING.items()}
        assert self.settle() == (NOT_ON, [])
    put_file(self.params, RETIRED_KEY, None)

  def test_a_switch_without_its_whole_configuration_is_turned_off_and_defaults_do_not_bring_it_back(self):
    # On as a parked choice, with no leftover in the way, and one of its own settings missing, not a readable value
    # or out of its range: not the configuration that was chosen. Off is stored and the record taken away, so the
    # defaults the manager stores next for what is missing complete nothing
    cases: list[tuple[tuple, dict]] = [((key,), {}) for key in TUNING] + [(tuple(TUNING), {}), (("LaneCenteringOffset", "LaneCenteringGain"), {})]
    for key, (default, _, _) in TUNING.items():
      cases += [((), {key: contents}) for contents in (self.SPOILED_SWITCHES if isinstance(default, bool) else self.SPOILED_NUMBERS)]
    for key, values in self.OUT_OF_RANGE.items():
      cases += [((), {key: repr(value).encode()}) for value in values]
    for retired in (None, False):
      for missing, spoiled in cases:
        with self.subTest(retired=retired, missing=missing, spoiled=spoiled):
          self.configure(retired, True, missing, spoiled)
          before = self.files()
          assert not set(missing) & set(before)
          assert self.settle() == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE])
          after = {key: value for key, value in before.items() if key != CHOICE_KEY} | {CENTERING_KEY: b"0"}
          assert self.files() == after, "nothing of its own settings is put there, changed or removed"
          assert not centering_selected(self.params)
          assert self.settle() == (NOT_ON, [])
          if missing and retired is None:
            self.never_on(1)  # the defaults are stored for what was missing, and it stays off
            assert all(raw(self.params, key) is not None for key in missing)
          for key in spoiled:
            put_file(self.params, key, None)
    # the ends of each range are within it, and what a control that steps in hundredths stores for an end is that end
    for key, contents in (("LaneCenteringOffset", b"0.30000000000000004"), ("LaneCenteringOffset", b"-0.3"), ("LaneCenteringGain", b"1.0"),
                          ("LaneCenteringGain", b"0.0"), ("LaneCenteringDeadband", b"0.15000000000000002"),
                          ("LaneCenteringSingleLineEdgeDist", b"1.2"), ("LaneCenteringSingleLineLaneDist", b"1.8")):
      with self.subTest(key=key, end=contents):
        self.configure(False, True, spoiled={key: contents})
        assert self.settle() == (KEPT, [])
        put_file(self.params, key, None)
    for way in ("a folder", "a link"):
      with self.subTest(way=way):
        self.configure(False, True)
        if way == "a folder":
          put_folder(self.params, "LaneCenteringOffset")
        else:
          put_file(self.params, "elsewhere", b"0.29")
          put_link(self.params, "LaneCenteringOffset", "elsewhere")
        assert self.settle() == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE]) and not centering_selected(self.params)
        put_file(self.params, "LaneCenteringOffset", None)
    # a store that cannot say what type a setting is has verified nothing
    self.configure(False, True)

    class NoTypes(Watched):
      def cpp2python(self, key, value):
        raise UnknownKeyName(key)

    store = NoTypes(self.params)
    assert settle_at_start(store, self.tuning, self.usable) == TURNED_OFF and store.changes == [*SWITCH_OFF, *CHOICE_GONE]
    # and one asked without the check of each value's range still asks for every value to be readable
    self.configure(False, True, spoiled={"LaneCenteringGain": b"5.0"})
    assert settle_at_start(self.params, self.tuning) == KEPT, "the range is the caller's to hand over, and the manager does"
    from openpilot.sunnypilot.system import params_migration
    assert params_migration.settle_lane_centering(self.params) == TURNED_OFF

  def test_a_switch_that_is_not_on_is_left_as_it_is(self):
    # Missing, off, or anything that is no plain on: nothing to keep and nothing to turn off, whatever the leftover
    # holds and whatever is stored of its own settings. Blendful on with lane centering off is this: nothing
    # replaces Blendful with lane centering
    for retired in (None, False, True, b"2", b""):
      for centering in (None, False, b"", b"2", b"1\n", b"11", b"on"):
        for missing in ((), ("LaneCenteringOffset",), tuple(TUNING)):
          with self.subTest(retired=retired, centering=centering, missing=missing):
            self.configure(retired, centering, missing)
            before = self.files()
            assert self.settle() == (NOT_ON, [])
            assert self.files() == before
            assert not centering_selected(self.params) and stored(self.params)[1] is not True
    self.configure(True, False)
    put_folder(self.params, CENTERING_KEY)
    assert self.settle() == (NOT_ON, []) and os.path.isdir(self.params.get_param_path(CENTERING_KEY))
    put_file(self.params, CENTERING_KEY, None)

  def test_a_switch_that_cannot_be_opened_is_left_only_beside_a_whole_configuration(self):
    # A link is not followed, so what the switch holds is not known. Beside a whole configuration, with the record
    # of a parked choice and no leftover, it is left: it is not on to anything that reads it. Anywhere else it may
    # hold on, and is replaced by off
    elsewhere = os.path.join(os.path.dirname(values_folder(self.params)), "elsewhere")
    with open(elsewhere, "wb") as f:
      f.write(b"1")
    path = self.params.get_param_path(CENTERING_KEY)
    for retired, missing, chosen, left in ((None, (), True, True), (False, (), True, True), (True, (), True, False), (b"2", (), True, False),
                                           (None, ("LaneCenteringGain",), True, False), (None, (), None, False), (False, (), None, False)):
      with self.subTest(retired=retired, missing=missing, chosen=chosen):
        self.configure(retired, None, missing, chosen=chosen)
        put_link(self.params, CENTERING_KEY, elsewhere)
        assert read_switches(self.params, (CENTERING_KEY,)) == (None,) and not centering_selected(self.params)
        outcome, changes = self.settle()
        if left:
          assert (outcome, changes) == (NOT_ON, []) and os.path.islink(path)
        else:
          assert (outcome, changes) == (TURNED_OFF, SWITCH_OFF + (CHOICE_GONE if chosen else []))
          assert not os.path.islink(path) and raw(self.params, CENTERING_KEY) == b"0"
        assert not centering_selected(self.params)
        put_file(self.params, CENTERING_KEY, None)
    with open(elsewhere, "rb") as f:
      assert f.read() == b"1", "what the link led to is not written through it"

  def test_nothing_at_a_start_stores_it_on(self):
    # Every state of the pair, the record and the hold, with its own settings whole or not: the only things ever
    # asked of the store are off, the switch or the record or the hold removed, or a hold, and it reads on
    # afterwards only where it was kept
    states = (None, False, True, b"", b"2")
    allowed = {("put_bool", CENTERING_KEY, False), ("remove", CENTERING_KEY), ("remove", CHOICE_KEY), ("put_bool", CHOICE_KEY, False),
               ("put_bool", HOLD_KEY, True), ("remove", HOLD_KEY), ("put_bool", HOLD_KEY, False)}
    for retired, centering, missing in itertools.product(states, states, ((), ("LaneCenteringOffset",))):
      for chosen, held in ((None, None), (False, None), (True, None), (None, True), (True, True), (True, b"")):
        with self.subTest(retired=retired, centering=centering, missing=missing, chosen=chosen, held=held):
          self.configure(retired, centering, missing, chosen=chosen, held=held)
          on_before = raw_or_none(self.params, CENTERING_KEY) == b"1"
          outcome, changes = self.settle()
          assert set(changes) <= allowed
          kept = centering is True and chosen is not False and held is None and retired in (None, False) and not missing
          assert (outcome == KEPT) == kept and outcome in (KEPT, NOT_ON, TURNED_OFF)
          assert (lane_correction.stored_now(self.params, CENTERING_KEY) is True) == kept
          assert centering_selected(self.params) == kept
          assert outcome != TURNED_OFF or on_before, "only a switch that was on is turned off"
          assert kept or raw_or_none(self.params, CHOICE_KEY) != b"1", "and no record of a choice is left beside one that is not kept"

  def test_then_the_store_deletes_the_leftover_and_lane_centering_can_be_chosen(self):
    # The manager's next step. After it the store holds nothing of Blendful, which is also what an earlier build
    # finds if the device is taken back to it: no value, so its own default
    for retired, centering, after in ((True, True, b"0"), (True, False, b"0"), (True, None, None), (b"2", True, b"0"), (False, True, b"1")):
      with self.subTest(retired=retired, centering=centering):
        self.configure(retired, centering)
        outcome, _ = self.settle()
        assert outcome == {b"1": KEPT, b"0": TURNED_OFF if centering else NOT_ON, None: NOT_ON}[after]
        self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
        assert raw(self.params, RETIRED_KEY) is None and RETIRED_KEY not in os.listdir(values_folder(self.params))
        assert raw(self.params, CENTERING_KEY) == after and centering_selected(self.params) == (after == b"1")
        assert {key: raw(self.params, key) for key in TUNING} == {key: held for key, (_, _, held) in TUNING.items()}
        assert self.settle() == ((KEPT if after == b"1" else NOT_ON), []), "the start after it"
        if after != b"1":  # off until somebody turns it on, which nothing stands in the way of now
          assert turn_on(self.params, lambda: False) == REJECTED and not centering_selected(self.params)
          assert turn_on(self.params, lambda: True) == CONFIRMED and centering_selected(self.params)
          assert self.settle() == (KEPT, [])
    # Why the order matters. The cleanup alone, on both stored on as a choice, would leave lane centering on by
    # itself: a selection nobody made. The record does not save that: the record is there
    self.configure(True, True)
    assert not centering_selected(self.params)
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
    assert centering_selected(self.params), "the cleanup by itself would turn it on"
    # and the cleanup deletes neither the record nor the hold: the store has a setting for each
    self.configure(False, True, held=True)
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
    assert raw(self.params, CHOICE_KEY) == b"1" and raw(self.params, HOLD_KEY) == b"1"

  def test_a_store_that_cannot_be_read_keeps_nothing_on(self):
    # Busy for as long as a start waits, with a whole configuration stored: what cannot be verified is not kept
    self.configure(False, True)
    with mock.patch.object(lane_correction, "START_WAIT", 0.05):
      holder = hold_store(self.params, 0.4)
      start = time.monotonic()
      outcome, changes = self.settle()
      holder.join(10)
    assert (outcome, changes) == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE]) and time.monotonic() - start < 5.0
    assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None
    # inside the wait a start has, it is read
    assert lane_correction.START_WAIT == 2.0
    self.configure(False, True)
    holder = hold_store(self.params, 0.3)
    assert self.settle() == (KEPT, [])
    holder.join(10)

    # no folder of values to open, or none to be told of: nothing is verified, everything that could keep it off is
    # asked for, and with nothing to write to it is still held off for the processes of this start
    class Nowhere(Watched):
      def get_param_path(self, key=""):
        return os.path.join("/no/such/folder/d", key)

    class Unasked(Watched):
      def get_param_path(self, key=""):
        raise OSError("no store")

    for kind in (Nowhere, Unasked):
      self.configure(False, True)
      store = kind(self.params)
      with mock.patch.object(lane_correction, "START_WAIT", 0.05):
        assert settle_at_start(store, self.tuning, self.usable) == NOT_SETTLED
      assert store.changes == EVERYTHING
      assert os.environ.get(HOLD_ENV) == "1"
      assert not centering_selected(store), "and a reader of that store selects nothing"
      assert not centering_selected(self.params), "nor does one of the store those writes went to, in a process of this start"

  def test_where_off_cannot_be_stored_the_switch_is_removed(self):
    for kind in (Dropped, RaisingWrite):
      self.configure(True, True)
      store = kind(self.params)
      assert settle_at_start(store, self.tuning, self.usable) == TURNED_OFF
      assert store.changes == [*SWITCH_OFF, ("remove", CENTERING_KEY), *CHOICE_GONE]
      assert raw(self.params, CENTERING_KEY) is None and stored(self.params) == (True, False), "not stored is off"
      assert raw(self.params, CHOICE_KEY) is None and raw(self.params, HOLD_KEY) is None and HOLD_ENV not in os.environ
      self.never_on()

  def test_where_the_switch_cannot_be_made_off_it_is_held_off_through_cleanup_start_and_restart(self):
    # Off cannot be stored and the switch cannot be removed. The cleanup then deletes the leftover that was
    # in the way, and the manager stores the default of every setting of its own that was missing. Neither may
    # leave what is stored reading as a choice: not in this start, not in its processes, not at the next start
    for retired, missing, chosen in ((True, (), True), (b"2", (), True), (False, ("LaneCenteringGain",), True), (None, tuple(TUNING), True),
                                     (True, ("LaneCenteringOffset",), True), (False, (), False), (True, (), False)):
      for kind in (Stuck, Raising):
        with self.subTest(retired=retired, missing=missing, chosen=chosen, kind=kind.__name__):
          self.configure(retired, True, missing, chosen=chosen)
          store = kind(self.params)
          assert settle_at_start(store, self.tuning, self.usable) == NOT_SETTLED
          assert store.changes == [c for c in EVERYTHING if chosen or c[1] != CHOICE_KEY]
          # nothing the store was asked for landed: the switch is on, and its record is there if it was
          assert raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, CHOICE_KEY) == (b"1" if chosen else None)
          # held off in the store, by a file of its own that needed neither a write through the store nor a
          # removal, and in the environment every process of this start inherits
          assert raw(self.params, HOLD_KEY) == b"1" and os.environ.get(HOLD_ENV) == "1"
          assert is_held(self.params) and not centering_selected(self.params)
          # the cleanup of the conflict, and the defaults for what was missing, as the store does them by itself
          self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
          start_defaults(self.params)
          assert raw(self.params, RETIRED_KEY) is None and all(raw(self.params, key) is not None for key in TUNING)
          assert raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, HOLD_KEY) == b"1", "the cleanup does not lift the hold"
          assert not centering_selected(self.params), "all eight are stored and valid now, and it is still not selected"
          assert lane_correction.Selection(self.params, 100, 0.0).pair == (False, None), "a steering process that starts now"
          assert turn_on(self.params, PARKED) == REJECTED, "and it cannot be turned on before a start has settled it"
          # a process that did not inherit the environment goes by the store alone, and reads the same
          del os.environ[HOLD_ENV]
          assert not centering_selected(self.params) and turn_on(self.params, PARKED) == REJECTED
          # the next start, with a store that still cannot store off: still held, whatever is whole by now
          assert settle_at_start(kind(self.params), self.tuning, self.usable) == NOT_SETTLED
          self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
          start_defaults(self.params)
          del os.environ[HOLD_ENV]
          assert not centering_selected(self.params) and raw(self.params, HOLD_KEY) == b"1" and raw(self.params, CENTERING_KEY) == b"1"
          # and the start after that, with a store that works: stored off, the record gone, and only then the hold lifted
          outcome, changes = self.settle()
          assert outcome == TURNED_OFF and changes == [*SWITCH_OFF, *(CHOICE_GONE if chosen else []), ("remove", HOLD_KEY)]
          assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None and raw(self.params, HOLD_KEY) is None
          self.never_on()
          assert turn_on(self.params, PARKED) == CONFIRMED and self.restart() == (KEPT, []), "until it is chosen again, parked"

  def test_a_start_that_could_not_settle_it_tries_again_after_the_cleanup(self):
    # What the manager does last (params_migration.hold_lane_centering_off): after a start in which nothing at all
    # landed, not even a hold, everything is tried once more once the cleanup and the defaults are done. A store
    # that takes a write by then holds it off for the starts after this one as well
    from openpilot.sunnypilot.system import params_migration
    real_open = os.open

    def no_hold_file(path, flags, *args, **kwargs):
      if isinstance(path, str) and os.path.basename(path) == HOLD_KEY and flags & os.O_CREAT:
        raise OSError("cannot make the hold's file")
      return real_open(path, flags, *args, **kwargs)

    for retired, missing in ((True, ()), (False, ("LaneCenteringGain",))):
      with self.subTest(retired=retired, missing=missing):
        self.configure(retired, True, missing)
        with mock.patch.object(os, "open", no_hold_file):
          assert settle_at_start(Stuck(self.params), self.tuning, self.usable) == NOT_SETTLED
        before = self.files()
        assert before[CENTERING_KEY] == b"1" and before[CHOICE_KEY] == b"1" and HOLD_KEY not in before, "nothing landed in the store"
        assert os.environ.get(HOLD_ENV) == "1" and not centering_selected(self.params), "held for the processes of this start"
        self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
        start_defaults(self.params)
        params_migration.hold_lane_centering_off(self.params)
        assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None and raw(self.params, HOLD_KEY) == b"1"
        self.never_on()
    # a start that settled it has nothing in its environment, and nothing is touched
    self.configure(False, True)
    assert self.settle() == (KEPT, [])
    before = self.files()
    store = Watched(self.params)
    params_migration.hold_lane_centering_off(store)
    assert store.changes == [] and self.files() == before and centering_selected(self.params)
    # and it never raises

    class Broken:
      def __getattr__(self, name):
        raise OSError(name)

    os.environ[HOLD_ENV] = "1"
    params_migration.hold_lane_centering_off(Broken())

  def test_each_thing_that_can_fail_at_a_start_and_what_then_holds_it_off(self):
    # One at a time and together: storing off, removing the switch, removing the record, storing the record off,
    # storing the hold, and making the hold's own file. Whatever fails, lane centering is not selected afterwards,
    # through the cleanup and the defaults, in the processes of that start
    faults = ("off", "remove switch", "remove record", "record off", "hold", "hold file")

    class Faulty(Watched):
      def __init__(self, params, failing):
        super().__init__(params)
        self.failing = failing

      def put_bool(self, key, value, block=False):
        self.changes.append(("put_bool", key, value))
        if {CENTERING_KEY: "off", CHOICE_KEY: "record off", HOLD_KEY: "hold"}.get(key) not in self.failing:
          self.params.put_bool(key, value, block=True)

      def remove(self, key):
        self.changes.append(("remove", key))
        if {CENTERING_KEY: "remove switch", CHOICE_KEY: "remove record"}.get(key) not in self.failing:
          self.params.remove(key)

    real_open = os.open

    def no_hold_file(path, flags, *args, **kwargs):
      if isinstance(path, str) and os.path.basename(path) == HOLD_KEY and flags & os.O_CREAT:
        raise OSError("cannot make the hold's file")
      return real_open(path, flags, *args, **kwargs)

    for count in range(len(faults) + 1):
      for failing in itertools.combinations(faults, count):
        for retired, missing in ((True, ()), (False, ("LaneCenteringGain",))):
          with self.subTest(failing=failing, retired=retired, missing=missing):
            self.configure(retired, True, missing)
            store = Faulty(self.params, failing)
            with mock.patch.object(os, "open", no_hold_file) if "hold file" in failing else contextlib.nullcontext():
              outcome = settle_at_start(store, self.tuning, self.usable)
            switch_off = not {"off", "remove switch"} <= set(failing)
            record_gone = not {"remove record", "record off"} <= set(failing)
            hold_stored = not {"hold", "hold file"} <= set(failing)
            assert outcome == (TURNED_OFF if switch_off else NOT_SETTLED)
            assert (raw(self.params, CENTERING_KEY) in (b"0", None)) == switch_off
            assert (raw(self.params, CHOICE_KEY) in (b"0", None)) == record_gone
            # held in the store wherever either could not be done and a hold could be stored, and never otherwise
            assert (raw(self.params, HOLD_KEY) == b"1") == (not (switch_off and record_gone) and hold_stored)
            # said in the environment wherever the switch could not be made off, which nothing can keep from being said
            assert (os.environ.get(HOLD_ENV) == "1") == (not switch_off)
            # the cleanup and the defaults by themselves, with nothing tried again: held in this start's processes
            self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
            start_defaults(self.params)
            assert not centering_selected(self.params), "in the processes of this start, whatever failed"
            assert lane_correction.Selection(self.params, 100, 0.0).pair[1] is not True
            if switch_off or record_gone or hold_stored:
              # anything that landed in the store keeps it off for a process without the environment as well
              with start_environment():
                assert not centering_selected(self.params)
            # and with the manager's last step, at the starts after this one, whatever failed
            self.never_on(1)
            put_file(self.params, HOLD_KEY, None)

  def test_a_hold_is_lifted_only_by_a_start_that_finds_the_switch_not_on_and_the_record_gone(self):
    # held, with everything else a chosen, whole configuration: not kept. Stored off, the record taken away, and
    # then the hold lifted, in that order
    for held in (True, b"", b"2", b"1\n"):
      with self.subTest(held=held):
        self.configure(False, True, held=held)
        assert not centering_selected(self.params)
        assert self.settle() == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE, ("remove", HOLD_KEY)])
        assert raw(self.params, HOLD_KEY) is None and raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None
        self.never_on(1)
    # held beside a switch that is off: the hold is lifted, and the switch stays off
    self.configure(False, False, held=True)
    assert self.settle() == (NOT_ON, [("remove", HOLD_KEY)]) and raw(self.params, HOLD_KEY) is None
    # a hold that cannot be removed is stored off, which holds nothing
    self.configure(False, True, held=True)

    class HoldStays(Watched):
      def remove(self, key):
        self.changes.append(("remove", key))
        if key != HOLD_KEY:
          self.params.remove(key)

    store = HoldStays(self.params)
    assert settle_at_start(store, self.tuning, self.usable) == TURNED_OFF
    assert store.changes == [*SWITCH_OFF, *CHOICE_GONE, ("remove", HOLD_KEY), ("put_bool", HOLD_KEY, False)]
    assert raw(self.params, HOLD_KEY) == b"0" and not is_held(self.params)
    # a hold is never lifted while the record could not be taken away, even with the switch off
    self.configure(False, True, held=True)

    class RecordStays(Watched):
      def remove(self, key):
        self.changes.append(("remove", key))
        if key != CHOICE_KEY:
          self.params.remove(key)

      def put_bool(self, key, value, block=False):
        self.changes.append(("put_bool", key, value))
        if key != CHOICE_KEY:
          self.params.put_bool(key, value, block=True)

    store = RecordStays(self.params)
    assert settle_at_start(store, self.tuning, self.usable) == TURNED_OFF
    assert store.changes == [*SWITCH_OFF, *CHOICE_GONE, ("put_bool", CHOICE_KEY, False)], "the hold is there already, and is left"
    assert raw(self.params, HOLD_KEY) == b"1" and raw(self.params, CHOICE_KEY) == b"1" and raw(self.params, CENTERING_KEY) == b"0"
    # so a switch stored on afterwards beside that record is still not selected, and not kept
    self.params.put_bool(CENTERING_KEY, True, block=True)
    assert not centering_selected(self.params) and settle_at_start(RecordStays(self.params), self.tuning, self.usable) == TURNED_OFF
    assert not centering_selected(self.params)
    # held by the environment of this very start: nothing is kept either
    self.configure(False, True)
    os.environ[HOLD_ENV] = "1"
    assert self.settle() == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE])

  def test_the_real_store_with_values_that_may_not_be_written(self):
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    # Nothing can be stored, removed or made there: not off, not the record, not a hold. The cleanup cannot delete
    # the leftover there either, nor can a default be stored, so what is stored stays what it was: not whole
    self.configure(True, True)
    folder = os.path.realpath(values_folder(self.params))
    os.chmod(folder, 0o555)
    try:
      assert self.settle() == (NOT_SETTLED, EVERYTHING)
      assert os.environ.get(HOLD_ENV) == "1" and raw(self.params, HOLD_KEY) is None
      self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
      assert raw(self.params, RETIRED_KEY) == b"1" and not centering_selected(self.params)
      del os.environ[HOLD_ENV]
      assert not centering_selected(self.params), "the leftover is still in the way of it, for a process without the environment"
    finally:
      os.chmod(folder, 0o775)
    assert self.settle() == (TURNED_OFF, [*SWITCH_OFF, *CHOICE_GONE])

  def test_the_manager_settles_it_before_the_cleanup_and_never_fails_a_start_over_it(self):
    from openpilot.sunnypilot.system import params_migration
    from openpilot.system.manager import manager
    with open(manager.__file__) as f:
      source = f.read()
    init = source[source.index("def manager_init("):]
    assert init.count("settle_lane_centering(params)") == 1 and source.count("settle_lane_centering") == 2  # imported, and called once
    assert init.index("migrate_rivpilot(params)") < init.index("settle_lane_centering(params)") < init.index("params.clear_all(")
    assert init.index("settle_lane_centering(params)") < init.index("params.get_default_value(k)"), "and before any default is stored"
    # and where that start could not store it off, everything is tried once more after the cleanup and the defaults
    assert init.count("hold_lane_centering_off(params)") == 1 and source.count("hold_lane_centering_off") == 2
    assert init.index("params.clear_all(") < init.index("params.get_default_value(k)") < init.index("hold_lane_centering_off(params)")
    # the manager's own step: the outcome, logged, and never an exception
    self.configure(True, True)
    assert params_migration.settle_lane_centering(self.params) == TURNED_OFF and raw(self.params, CENTERING_KEY) == b"0"
    self.configure(False, True)
    assert params_migration.settle_lane_centering(self.params) == KEPT and raw(self.params, CENTERING_KEY) == b"1"
    self.configure(False, True, chosen=False)
    assert params_migration.settle_lane_centering(self.params) == TURNED_OFF and raw(self.params, CENTERING_KEY) == b"0"
    self.configure(True, False)
    assert params_migration.settle_lane_centering(self.params) == NOT_ON and raw(self.params, CENTERING_KEY) == b"0"
    assert HOLD_ENV not in os.environ
    # whatever goes wrong inside it, the start goes on, and lane centering is not left on unverified: stored off,
    # the record taken away, and held off in the store and for the processes of this start
    self.configure(False, True)
    with mock.patch.object(lane_correction, "settle_at_start", side_effect=RuntimeError("broken")):
      assert params_migration.settle_lane_centering(self.params) == "failed"
    assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None and raw(self.params, HOLD_KEY) == b"1"
    assert os.environ.pop(HOLD_ENV) == "1"
    self.never_on()

    class Broken:
      def __getattr__(self, name):
        raise OSError(name)

    assert params_migration.settle_lane_centering(Broken()) in ("failed", NOT_SETTLED)
    assert os.environ.pop(HOLD_ENV) == "1", "with no store at all it is still said to the processes of this start"
    # latch_off by itself: each of its steps, whatever became of the others
    self.configure(False, True)
    latch_off(Stuck(self.params))
    assert raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, HOLD_KEY) == b"1" and os.environ.pop(HOLD_ENV) == "1"
    assert not centering_selected(self.params)

  def test_the_whole_start_as_the_manager_runs_it(self):
    # manager_init itself, on the real store: each state a start can find, the cleanup and the defaults after it,
    # and what a steering process started by that manager then reads
    from openpilot.system.manager import manager
    cases = (("chosen and whole", {"retired": False, "centering": True}, True),
             ("seeded on, all eight stored", {"retired": False, "centering": True, "chosen": False}, False),
             ("seeded on, nothing else stored", {"retired": None, "centering": True, "chosen": False, "missing": tuple(TUNING)}, False),
             ("chosen beside Blendful on", {"retired": True, "centering": True}, False),
             ("chosen, a setting missing", {"retired": False, "centering": True, "missing": ("LaneCenteringGain",)}, False),
             ("only Blendful on", {"retired": True, "centering": False}, False),
             ("held", {"retired": False, "centering": True, "held": True}, False),
             ("nothing stored", {"retired": None, "centering": None, "missing": tuple(TUNING)}, False))
    with mock.patch.object(manager, "save_bootlog"), mock.patch.object(manager, "register", return_value="0" * 16), \
         mock.patch.object(manager, "migrate_rivpilot"):
      for name, state, on in cases:
        for store in (None, Stuck):
          with self.subTest(case=name, store=store):
            self.configure(**state)
            was_on = raw(self.params, CENTERING_KEY) == b"1"
            if store is None:
              manager.manager_init()
            else:
              # the same start with a store in which no write or removal of a switch lands
              real = manager.settle_lane_centering
              with mock.patch.object(manager, "settle_lane_centering", lambda params, real=real, store=store: real(store(params))):
                manager.manager_init()
            assert raw(self.params, RETIRED_KEY) is None, "the cleanup ran"
            assert all(raw(self.params, key) is not None for key in TUNING), "and the defaults were stored"
            assert self.params.get("Version") is not None, "and the rest of the start went on"
            kept = on and store is None
            if store is Stuck and was_on and not on:
              assert os.environ.get(HOLD_ENV) == "1" and raw(self.params, HOLD_KEY) == b"1"
            elif store is Stuck and on:
              assert HOLD_ENV not in os.environ and raw(self.params, CENTERING_KEY) == b"1", "nothing had to be changed, so nothing failed"
              kept = True
            assert centering_selected(self.params) == kept
            assert (lane_correction.Selection(self.params, 100, 0.0).pair[1] is True) == kept, "what a steering process started now reads"
            if not kept:
              with start_environment():  # and a process that did not inherit this start's environment
                assert not centering_selected(self.params)
            os.environ.pop(HOLD_ENV, None)
            put_file(self.params, HOLD_KEY, None)
