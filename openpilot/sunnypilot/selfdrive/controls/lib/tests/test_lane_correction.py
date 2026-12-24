"""RivPilot: Blendful and lane centering are never in the same Rivian steering command. The settings rule, what the
model process says about each command it publishes, and what controlsd accepts as said about the command it reads."""
import collections
import contextlib
import fcntl
import itertools
import math
import multiprocessing
import os
import random
import struct
import tempfile
import threading
import time
from typing import Any
from unittest import mock

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (BLENDFUL, BLENDFUL_KEY, CENTERING, CENTERING_KEY, NONE,
                                                                          CommandHistory, CommandProofs, LaneCorrection,
                                                                          blendful_selected, centering_selected, in_conflict,
                                                                          may_turn_on, publish_command, selected, selection,
                                                                          selection_lock, stamp_command, stored, turn_on)


class FakeParams:
  def __init__(self, blendful=False, centering=True, unreadable=()):
    self.values = {BLENDFUL_KEY: blendful, CENTERING_KEY: centering}
    self.unreadable = set(unreadable)
    self.writes = 0
    self.folder = tempfile.TemporaryDirectory()  # a real folder: the pair is read under the store's lock file

  def get_param_path(self, key=""):
    return os.path.join(self.folder.name, "d", key)

  def get(self, key, return_default=False):
    if key in self.unreadable:
      raise OSError("unreadable")
    return self.values[key]

  def get_bool(self, key):
    return bool(self.get(key))

  def put(self, *args, **kwargs):
    self.writes += 1

  put_bool = put_nonblocking = put_bool_nonblocking = remove = put


class FakePubMaster:
  def __init__(self):
    self.sent = []

  def send(self, service, msg):
    self.sent.append((service, msg.to_bytes()))


_log_times = itertools.count(1_000_000_000, 50_000_000)  # each used once, and each later than the last, as the clock gives them


def command(frame=1, curvature=0.001, timestamp=None, log_time=None):
  """A modelV2 event: one published message, with a log time of its own."""
  msg = messaging.new_message('modelV2')
  msg.logMonoTime = next(_log_times) if log_time is None else log_time
  msg.modelV2.frameId = frame
  msg.modelV2.timestampEof = frame * 50_000_000 if timestamp is None else timestamp
  msg.modelV2.action.desiredCurvature = curvature
  return msg


def statement(model_v2_msg, blendful_history=False, valid=True, log_time=None, names=None):
  """What a model process says about that message, as the event controlsd receives: marked valid, logged just
  before its command, naming the command's own log time unless told otherwise."""
  sp = messaging.new_message('modelDataV2SP')
  sp.valid = valid
  sp.logMonoTime = model_v2_msg.logMonoTime - 1 if log_time is None else log_time
  stamp_command(sp.modelDataV2SP, model_v2_msg.modelV2, model_v2_msg.logMonoTime if names is None else names, blendful_history)
  return sp


def free(proofs, model_v2_msg) -> bool:
  """controlsd asking about the command in a message it read."""
  return proofs.free_of_blendful(model_v2_msg.modelV2, model_v2_msg.logMonoTime)


@contextlib.contextmanager
def store_busy(params):
  """As while the store is in the middle of changing a value: its own lock, held as a writer holds it."""
  fd = os.open(os.path.join(lane_correction._store_root(params), lane_correction.STORE_LOCK_NAME), os.O_RDONLY | os.O_CREAT, 0o775)
  try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    yield
  finally:
    os.close(fd)


def restarted(model_v2_msg):
  """What a model process started later publishes when it reuses that message's frame id, frame timestamp and
  curvature: the same contents in another message, made later."""
  return command(model_v2_msg.modelV2.frameId, model_v2_msg.modelV2.action.desiredCurvature, model_v2_msg.modelV2.timestampEof)


class TestSettings(OpenpilotTestCase):
  def test_only_one_plain_on_and_one_plain_off_selects_anything(self):
    values = (True, False, None, 1, 0, "1", "0", b"1", 1.0)
    for blendful, centering in itertools.product(values, repeat=2):
      with self.subTest(blendful=blendful, centering=centering):
        if blendful is True and centering is False:
          assert selected(blendful, centering) == BLENDFUL
        elif centering is True and blendful is False:
          assert selected(blendful, centering) == CENTERING
        else:
          assert selected(blendful, centering) == NONE

  def test_each_stored_pair(self):
    for blendful, centering, expected in ((False, True, CENTERING), (True, False, BLENDFUL), (True, True, NONE), (False, False, NONE)):
      with self.subTest(blendful=blendful, centering=centering):
        params = FakeParams(blendful, centering)
        assert selection(params) == expected
        assert centering_selected(params) == (expected == CENTERING)
        assert blendful_selected(params, "rivian") == (expected == BLENDFUL)
        assert in_conflict(params) == (blendful and centering)

  def test_a_setting_that_cannot_be_read_selects_nothing(self):
    for unreadable in ((BLENDFUL_KEY,), (CENTERING_KEY,), (BLENDFUL_KEY, CENTERING_KEY)):
      for blendful, centering in itertools.product((True, False), repeat=2):
        with self.subTest(unreadable=unreadable, blendful=blendful, centering=centering):
          params = FakeParams(blendful, centering, unreadable)
          assert None in stored(params)
          assert selection(params) == NONE
          assert not centering_selected(params)
          assert not blendful_selected(params, "rivian")
          assert not in_conflict(params)

  def test_a_value_that_is_not_a_bool_selects_nothing(self):
    for bad in (None, 1, "1", b"1"):
      for key in (BLENDFUL_KEY, CENTERING_KEY):
        with self.subTest(bad=bad, key=key):
          params = FakeParams(blendful=False, centering=False)
          params.values[lane_correction.other(key)] = False
          params.values[key] = bad
          assert selection(params) == NONE

  def test_the_real_store_with_its_declared_defaults(self):
    # A fresh install: lane centering is declared on and Blendful off, so lane centering is the one selected
    params = Params()
    assert stored(params) == (False, True)
    assert selection(params) == CENTERING
    params.put_bool(BLENDFUL_KEY, True, block=True)
    # A device that already had Blendful on meets the new lane centering default: both on, so neither, until the
    # driver turns one off. Nothing is rewritten to settle it.
    assert stored(params) == (True, True)
    assert selection(params) == NONE and in_conflict(params)
    assert not centering_selected(params) and not blendful_selected(params, "rivian")
    params.put_bool(CENTERING_KEY, False, block=True)
    assert selection(params) == BLENDFUL and blendful_selected(params, "rivian")

  def test_nothing_here_writes_a_setting(self):
    for blendful, centering in itertools.product((True, False), repeat=2):
      params = FakeParams(blendful, centering)
      before = dict(params.values)
      for brand in ("rivian", "toyota"):
        blendful_selected(params, brand)
      centering_selected(params)
      in_conflict(params)
      selection(params)
      for key in lane_correction.KEYS:
        may_turn_on(params, key)
      assert params.writes == 0 and params.values == before

  def test_other_cars_follow_the_blendful_setting_alone(self):
    for brand in ("toyota", "honda", "tesla", "", "mock"):
      for blendful, centering in itertools.product((True, False), repeat=2):
        with self.subTest(brand=brand, blendful=blendful, centering=centering):
          assert blendful_selected(FakeParams(blendful, centering), brand) == blendful
    # and with lane centering unreadable, which is not theirs to read
    assert blendful_selected(FakeParams(True, True, unreadable=(CENTERING_KEY,)), "toyota")

  def test_one_may_be_turned_on_only_while_the_other_is_stored_off(self):
    for key in lane_correction.KEYS:
      other = lane_correction.other(key)
      assert lane_correction.other(other) == key and other != key
      for other_value, allowed in ((False, True), (True, False), (None, False), (0, False), ("0", False)):
        with self.subTest(key=key, other_value=other_value):
          params = FakeParams()
          params.values[other] = other_value
          assert may_turn_on(params, key) == allowed
      assert not may_turn_on(FakeParams(False, False, unreadable=(other,)), key)


class WrittenByAnotherThread:
  """The real store, read by this thread while another thread writes it. After each read of one of the two settings
  the writer is handed the next of `batches` to store, one setting at a time, and the reader waits for it: until
  it has stored them, or for `patience` when something keeps it from storing. `held` is every pair the store has
  held, in order. `landed` is how many of the writes had been stored when the reader stopped waiting for them."""
  def __init__(self, batches, patience=0.1):
    self.params = Params()
    self.batches = [list(batch) for batch in batches]
    self.patience = patience
    self.now = {key: self.params.get(key, return_default=True) for key in (BLENDFUL_KEY, CENTERING_KEY)}
    self.held = [(self.now[BLENDFUL_KEY], self.now[CENTERING_KEY])]
    self.landed = 0
    self.writers: list[threading.Thread] = []

  def get(self, key, *args, **kwargs):
    value = self.params.get(key, *args, **kwargs)
    if key in (BLENDFUL_KEY, CENTERING_KEY) and self.batches:
      done = threading.Event()
      before = self.writers[-1] if self.writers else None
      writer = threading.Thread(target=self._write, args=(self.batches.pop(0), before, done))
      self.writers.append(writer)
      writer.start()
      done.wait(self.patience)
      self.landed = len(self.held) - 1
    return value

  def _write(self, batch, before, done):
    if before is not None:
      before.join()  # the batches are stored in the order they were handed over
    store = Params()
    for key, value in batch:
      store.put_bool(key, value, block=True)
      self.now[key] = value
      self.held.append((self.now[BLENDFUL_KEY], self.now[CENTERING_KEY]))
    done.set()

  def finish(self):
    """The read is over: every write still waiting is stored now."""
    for writer in self.writers:
      writer.join(10)
      assert not writer.is_alive()

  def __getattr__(self, name):
    return getattr(self.params, name)


class TestSettingsAtOneMoment(OpenpilotTestCase):
  """The pair a process acts on is one the store held at one moment, whatever is written while it is read."""

  def _store(self, blendful, centering):
    params = Params()
    params.put_bool(BLENDFUL_KEY, blendful, block=True)
    params.put_bool(CENTERING_KEY, centering, block=True)

  def test_four_writes_inside_one_read_select_nothing_that_was_never_stored(self):
    # Both off. Blendful is read as off. Both are turned on. Lane centering is read as on. Both are turned off again.
    # Blendful, read a second time, is off as before. Off and on, lane centering selected, was never stored
    for first, second, never in ((BLENDFUL_KEY, CENTERING_KEY, (False, True)), (CENTERING_KEY, BLENDFUL_KEY, (True, False))):
      for read in (stored, selection, centering_selected, lambda store: blendful_selected(store, "rivian"), in_conflict):
        with self.subTest(first=first, read=getattr(read, "__name__", "blendful_selected")):
          self._store(False, False)
          store = WrittenByAnotherThread([[(first, True), (second, True)], [(second, False), (first, False)]])
          result = read(store)
          store.finish()
          assert len(store.held) == 5 and store.held[0] == store.held[-1] == (False, False) and store.held[2] == (True, True)
          assert never not in store.held
          if read is stored:
            assert result in store.held, f"read {result}, which the store never held"
          assert result in ((False, False), NONE, False), f"selected {result} from a pair that was never stored"
          assert store.landed == 0, "no write is stored between the two reads: the writer waits until the pair is read"

  def test_four_writes_from_both_on_select_nothing_that_was_never_stored(self):
    # The same from both on: on, [both off], off, [both on], on again would be Blendful on and lane centering off
    for first, second, never in ((BLENDFUL_KEY, CENTERING_KEY, (True, False)), (CENTERING_KEY, BLENDFUL_KEY, (False, True))):
      with self.subTest(first=first):
        self._store(True, True)
        store = WrittenByAnotherThread([[(first, False), (second, False)], [(second, True), (first, True)]])
        pair = stored(store)
        store.finish()
        assert never not in store.held and pair in store.held, f"read {pair}, which the store never held"
        self._store(True, True)
        store = WrittenByAnotherThread([[(first, False), (second, False)], [(second, True), (first, True)]])
        assert not blendful_selected(store, "rivian")
        store.finish()
        self._store(True, True)
        store = WrittenByAnotherThread([[(first, False), (second, False)], [(second, True), (first, True)]])
        assert not centering_selected(store)
        store.finish()

  def test_whatever_is_handed_over_during_a_read_waits_until_it_is_over(self):
    # Any writes of either setting, by a writer that takes no lock of ours, handed over after each of the two reads:
    # the pair read is the one stored when the read began, and every write is stored after it
    rng = random.Random(7)
    writes = [(key, value) for key in (BLENDFUL_KEY, CENTERING_KEY) for value in (True, False)]
    for case in range(12):
      first = (rng.random() < 0.5, rng.random() < 0.5)
      self._store(*first)
      store = WrittenByAnotherThread([[rng.choice(writes) for _ in range(rng.randint(1, 3))] for _ in range(2)], patience=0.03)
      pair = stored(store)
      store.finish()
      assert pair == first == store.held[0] and store.landed == 0, case
      assert stored(Params()) == store.held[-1], case

  def test_the_lock_taken_is_the_one_every_store_write_holds(self):
    # What makes the pair one moment's: the store's writers wait for the lock the read holds. Held here as the read
    # holds it, a put of either setting, a remove and a put of some other key all wait, and go through once it is
    # given up
    params = Params()
    self._store(False, False)
    path = os.path.join(lane_correction._store_root(params), lane_correction.STORE_LOCK_NAME)
    assert os.path.isfile(path), "the store's own lock file, made when it stored the two values"

    def values():
      return [params.get(key, return_default=True) for key in (BLENDFUL_KEY, CENTERING_KEY, "IsMetric")]

    changes = {
      "a put": lambda store: store.put_bool(BLENDFUL_KEY, True, block=True),
      "a remove": lambda store: store.remove(BLENDFUL_KEY),
      "a put of another key": lambda store: store.put_bool("IsMetric", not params.get_bool("IsMetric"), block=True),
      "a put that does not wait for its result": lambda store: store.put_bool(CENTERING_KEY, True),
    }
    for name, change in changes.items():
      with self.subTest(name):
        fd = os.open(path, os.O_RDONLY)
        try:
          fcntl.flock(fd, fcntl.LOCK_SH)
          before = values()
          store = Params()
          writer = threading.Thread(target=change, args=(store,))
          writer.start()
          time.sleep(0.15)
          assert values() == before, f"{name} was stored while the lock was held"
        finally:
          os.close(fd)
        writer.join(10)
        deadline = time.monotonic() + 10
        while values() == before and time.monotonic() < deadline:
          time.sleep(0.005)
        assert values() != before, f"{name} was never stored"
        del store

  def test_a_write_in_progress_is_waited_for_no_longer_than_asked(self):
    params = Params()
    self._store(False, True)
    with store_busy(params):
      start = time.monotonic()
      assert lane_correction.snapshot(params) is None
      assert time.monotonic() - start < 0.05, "with no wait asked for, it does not wait at all"
      start = time.monotonic()
      assert lane_correction.snapshot(params, 0.1) is None
      assert 0.1 <= time.monotonic() - start < 0.5
      start = time.monotonic()
      assert stored(params) == (None, None) and time.monotonic() - start < 0.5
      assert selection(params) == NONE and not centering_selected(params) and not in_conflict(params)
      assert not blendful_selected(params, "rivian")
    assert lane_correction.snapshot(params) == (False, True) == stored(params) and centering_selected(params)

    # a reader that may wait gets the pair when the write finishes inside its wait
    held = threading.Event()

    def write():
      with store_busy(params):
        held.set()
        time.sleep(0.03)

    writer = threading.Thread(target=write)
    writer.start()
    assert held.wait(5)
    start = time.monotonic()
    assert lane_correction.snapshot(params, 2.0) == (False, True) and time.monotonic() - start < 1.0
    writer.join(10)

  def test_a_store_with_no_lock_to_take_selects_nothing(self):
    class NoFolder:
      def get(self, key, return_default=False):
        return key == CENTERING_KEY

      def get_bool(self, key):
        return self.get(key)

    assert lane_correction.snapshot(NoFolder()) is None and stored(NoFolder()) == (None, None)
    assert selection(NoFolder()) == NONE and not centering_selected(NoFolder()) and not blendful_selected(NoFolder(), "rivian")
    assert blendful_selected(NoFolder(), "toyota") is False  # another car reads the one setting, as before

    class Gone(NoFolder):
      def get_param_path(self, key=""):
        return "/no/such/folder/d"

    assert lane_correction.snapshot(Gone()) is None and stored(Gone()) == (None, None) and selection(Gone()) == NONE

  def test_what_controlsd_takes_from_each_pair(self):
    # selected: lane centering on and Blendful off. Plainly off: both read, and both off. Nothing else is either
    for blendful, centering in itertools.product((True, False, None), repeat=2):
      assert lane_correction.centering_choice((blendful, centering)) == (blendful is False and centering is True,
                                                                         blendful is False and centering is False)
    for blendful, centering in itertools.product((True, False, None, 0, 1, "1"), repeat=2):
      pair = stored(FakeParams(blendful, centering))
      assert pair == (blendful if isinstance(blendful, bool) else None, centering if isinstance(centering, bool) else None)
    for unreadable in ((BLENDFUL_KEY,), (CENTERING_KEY,), (BLENDFUL_KEY, CENTERING_KEY)):
      for blendful, centering in itertools.product((True, False), repeat=2):
        assert lane_correction.centering_choice(stored(FakeParams(blendful, centering, unreadable))) == (False, False)
    assert lane_correction.centering_choice((None, None)) == (False, False)

  def test_a_process_that_cannot_wait_keeps_its_last_pair_for_a_while_then_selects_nothing(self):
    params = Params()
    self._store(False, True)
    chosen = lane_correction.Selection(params, 5)
    assert chosen.pair == (False, True) and chosen.owed == 0
    with mock.patch.object(lane_correction, "snapshot", side_effect=AssertionError("the store was asked")):
      for _ in range(10):
        chosen.frame()  # with nothing owed a frame does not go to the store at all
    self._store(True, True)
    assert chosen.pair == (False, True), "between refreshes it is the pair it read"

    with store_busy(params):
      start = time.monotonic()
      chosen.ask()
      assert chosen.pair == (False, True) and chosen.owed == 1
      for frame in range(1, 5):
        chosen.frame()
        assert chosen.pair == (False, True), frame
      chosen.frame()
      assert chosen.pair == (None, None), "after five frames of asking, nothing is selected"
      for _ in range(200):
        chosen.frame()
        assert chosen.pair == (None, None)
      assert time.monotonic() - start < 0.5, "and none of that waited for the store"
    chosen.frame()
    assert chosen.pair == (True, True) and chosen.owed == 0, "the first frame the store can be read on"

    # a refresh that comes round again while a pair is still owed does not start the count over
    self._store(False, True)
    chosen.ask()
    assert chosen.pair == (False, True)
    with store_busy(params):
      chosen.ask()
      chosen.frame()
      chosen.frame()
      chosen.ask()
      chosen.frame()
      chosen.frame()
      assert chosen.pair == (False, True)
      chosen.frame()
      assert chosen.pair == (None, None)

    # a process that starts while a write is in progress has nothing selected, and reads the pair once it can
    with store_busy(params):
      new = lane_correction.Selection(params, 5)
      assert new.pair == (None, None) and new.owed == 1
      new.frame()
      assert new.pair == (None, None)
    new.frame()
    assert new.pair == (False, True) and new.owed == 0

    # with no patience at all, nothing ever stands in
    strict = lane_correction.Selection(params, 0)
    assert strict.pair == (False, True)
    with store_busy(params):
      strict.ask()
      assert strict.pair == (None, None)

  def test_the_model_process_switch_follows_the_pair_without_waiting(self):
    params = Params()
    self._store(True, False)
    switch = lane_correction.BlendfulSwitch(params, "rivian", 3)
    assert switch.frame() is True
    self._store(True, True)
    assert switch.frame() is True, "read at a refresh, not on every frame"
    switch.refresh()
    assert switch.frame() is False, "both on: neither runs"
    self._store(True, False)
    switch.refresh()
    assert switch.frame() is True
    with store_busy(params):
      start = time.monotonic()
      switch.refresh()
      assert [switch.frame() for _ in range(4)] == [True, True, False, False], "it stands for a while, then Blendful is off"
      assert time.monotonic() - start < 0.5
    assert switch.frame() is True
    with store_busy(params):
      assert lane_correction.BlendfulSwitch(params, "rivian", 3).frame() is False, "a process that has read nothing yet"

    # any other car: the Blendful setting alone, read at each refresh, with no pair and no lock
    class Alone:
      def __init__(self):
        self.on, self.reads = True, 0

      def get_bool(self, key):
        assert key == BLENDFUL_KEY
        self.reads += 1
        return self.on

    alone = Alone()
    switch = lane_correction.BlendfulSwitch(alone, "toyota", 3)
    assert switch.frame() is True and alone.reads == 1
    alone.on = False
    assert switch.frame() is True and alone.reads == 1
    switch.refresh()
    assert switch.frame() is False and alone.reads == 2

  def test_a_reader_racing_a_writer_never_gets_a_pair_that_was_not_stored(self):
    # A writer going round the four writes as fast as the store lets it, and a reader taking pairs meanwhile, with
    # and without waiting. The store only ever holds three of the four pairs
    for first, second, never in ((BLENDFUL_KEY, CENTERING_KEY, (False, True)), (CENTERING_KEY, BLENDFUL_KEY, (True, False))):
      with self.subTest(first=first):
        self._store(False, False)
        stop = threading.Event()
        rounds = [0]

        def write(first=first, second=second, stop=stop, rounds=rounds):
          store = Params()
          while not stop.is_set():
            for key, value in ((first, True), (second, True), (second, False), (first, False)):
              store.put_bool(key, value, block=True)
            rounds[0] += 1

        writer = threading.Thread(target=write)
        writer.start()
        params = Params()
        seen: collections.Counter = collections.Counter()
        deadline = time.monotonic() + 0.6
        while time.monotonic() < deadline:
          seen[lane_correction.snapshot(params)] += 1
          seen[lane_correction.snapshot(params, 0.05)] += 1
        stop.set()
        writer.join(10)
        assert never not in seen, seen
        assert set(seen) <= {None, (False, False), (True, True), (not never[0], not never[1])}, seen
        assert sum(n for pair, n in seen.items() if pair is not None) > 50 and rounds[0] >= 3, (seen, rounds)


class HeldBeforeWrite:
  """The store as one writer uses it. Its write that turns a setting on is held, after everything it read, until
  every writer sharing `barrier` is at its own such write, or until it has waited as long as the barrier allows."""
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


def _turn_on_in_this_process(key, barrier, results):
  store = HeldBeforeWrite(barrier)
  results.put((key, turn_on(store, key), store.together))


class TestTurningOneOn(OpenpilotTestCase):
  """A screen and a remote write turn Blendful or lane centering on through turn_on, in different processes."""

  def setup_method(self):
    self.params = Params()
    self.store(False, False)

  def store(self, blendful, centering):
    self.params.put_bool(BLENDFUL_KEY, blendful, block=True)
    self.params.put_bool(CENTERING_KEY, centering, block=True)

  def test_stored_only_while_the_other_is_off(self):
    for key, other in ((BLENDFUL_KEY, CENTERING_KEY), (CENTERING_KEY, BLENDFUL_KEY)):
      self.store(False, False)
      assert turn_on(self.params, key) and self.params.get(key) is True and self.params.get(other) is False
      assert turn_on(self.params, key), "on already, the other off: stored again, nothing changes"
      assert not turn_on(self.params, other) and self.params.get(other) is False
      self.store(True, True)
      assert not turn_on(self.params, key) and stored(self.params) == (True, True), "never turns the other off"
      # the other never stored: read as its declared default
      self.store(False, False)
      self.params.remove(other)
      assert turn_on(self.params, key) == (other == BLENDFUL_KEY)
      assert self.params.get(other) is None

  def test_the_callers_own_check_is_made_under_the_lock(self):
    lock_file = lane_correction._lock_path(self.params)
    seen = []

    def parked():
      # nobody else can have the lock while this runs
      with self.assertRaises(TimeoutError), selection_lock(self.params, timeout=0.02):
        pass
      seen.append(stored(self.params))
      return len(seen) > 1

    assert not turn_on(self.params, BLENDFUL_KEY, parked) and stored(self.params) == (False, False)
    assert turn_on(self.params, BLENDFUL_KEY, parked) and stored(self.params) == (True, False)
    assert seen == [(False, False), (False, False)]
    with selection_lock(self.params):  # given up afterwards, both times
      pass
    assert os.path.exists(lock_file)

  def test_nothing_is_stored_when_it_cannot_be_done_safely(self):
    # the lock held elsewhere for longer than a writer waits
    with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.05), selection_lock(self.params):
      assert not turn_on(self.params, BLENDFUL_KEY)
    assert stored(self.params) == (False, False)
    assert turn_on(self.params, BLENDFUL_KEY)
    self.store(False, False)

    class Broken:
      def __init__(self, params, fail):
        self.params, self.fail = params, fail

      def __getattr__(self, name):
        if name == self.fail:
          raise OSError(name)
        return getattr(self.params, name)

    for fail in ("get", "put_bool", "get_param_path"):  # the other unreadable, the write failing, no place for the lock
      assert not turn_on(Broken(self.params, fail), BLENDFUL_KEY), fail
      assert stored(self.params) == (False, False)

    def fails():
      raise RuntimeError("cannot tell whether parked")
    assert not turn_on(self.params, BLENDFUL_KEY, fails) and stored(self.params) == (False, False)

  def test_the_lock_file_is_not_one_of_the_stored_values(self):
    with selection_lock(self.params):
      pass
    lock_file = lane_correction._lock_path(self.params)
    values = os.path.normpath(self.params.get_param_path())
    assert os.path.dirname(lock_file) == os.path.dirname(values) and os.path.basename(lock_file) == lane_correction.LOCK_NAME
    assert lane_correction.LOCK_NAME not in os.listdir(values)
    assert stored(self.params) == (False, False)

  def test_two_writers_that_would_both_have_found_the_other_off(self):
    # Each writer is held at its write, after all it read, until the other is at its own write too. Without the lock
    # both get there, each having read the other as off, and both are stored. With it the second cannot read until
    # the first has stored, so they are never there together and only one is stored.
    for _ in range(5):
      self.store(False, False)
      barrier = threading.Barrier(2, timeout=0.3)  # less than a writer waits for the lock
      stores = {key: HeldBeforeWrite(barrier) for key in (BLENDFUL_KEY, CENTERING_KEY)}
      results: dict[str, bool] = {}

      def writer(key, stores=stores, results=results):
        results[key] = turn_on(stores[key], key)

      threads = [threading.Thread(target=writer, args=(key,)) for key in stores]
      for thread in threads:
        thread.start()
      for thread in threads:
        thread.join(10)
      assert sorted(results.values()) == [False, True]
      assert stored(self.params) == (results[BLENDFUL_KEY], results[CENTERING_KEY]) and not in_conflict(self.params)
      assert sorted(str(store.together) for store in stores.values()) == ["False", "None"]

  def test_two_writers_in_two_processes(self):
    # the same, with each writer a process of its own, as a settings screen and the remote settings service are
    ctx = multiprocessing.get_context("fork")
    for _ in range(5):
      self.store(False, False)
      barrier, results = ctx.Barrier(2, timeout=0.3), ctx.Queue()
      processes = [ctx.Process(target=_turn_on_in_this_process, args=(key, barrier, results)) for key in (BLENDFUL_KEY, CENTERING_KEY)]
      for process in processes:
        process.start()
      got = {key: (stored_it, together) for key, stored_it, together in (results.get(timeout=20) for _ in processes)}
      for process in processes:
        process.join(10)
        assert process.exitcode == 0
      assert sorted(stored_it for stored_it, _ in got.values()) == [False, True]
      assert stored(self.params) == (got[BLENDFUL_KEY][0], got[CENTERING_KEY][0]) and not in_conflict(self.params)
      assert sorted(str(together) for _, together in got.values()) == ["False", "None"]


class TestModelProcess(OpenpilotTestCase):
  def test_a_new_process_has_no_blendful_history(self):
    assert CommandHistory().blendful is False

  def test_history_is_never_cleared(self):
    for first in ((True, 0.0), (False, 1e-9), (False, -1e-9), (True, 1e-4), (False, math.nan), (False, math.inf)):
      with self.subTest(first=first):
        history = CommandHistory()
        history.note(False, 0.0)
        assert not history.blendful
        history.note(*first)
        assert history.blendful
        # Blendful turned off, its correction back at exactly zero, for a long time: the command it shaped was
        # smoothed into the ones after it, so the process goes on saying so
        for _ in range(10_000):
          history.note(False, 0.0)
        assert history.blendful

  def test_off_and_adding_nothing_stays_clean(self):
    history = CommandHistory()
    for _ in range(10_000):
      history.note(False, 0.0)
      history.note(False, -0.0)
    assert not history.blendful

  def test_statement_names_the_message_bit_for_bit(self):
    for curvature in (0.0, -0.0, 1e-9, 0.00123, -0.2, 1 / 3):
      for history in (False, True):
        with self.subTest(curvature=curvature, history=history):
          cmd = command(frame=4_000_000_000, curvature=curvature, timestamp=2**63 + 5, log_time=2**62 + 7)
          sp = statement(cmd, history).modelDataV2SP
          assert sp.command.logMonoTime == cmd.logMonoTime == 2**62 + 7
          assert sp.command.frameId == cmd.modelV2.frameId == 4_000_000_000
          assert sp.command.timestampEof == cmd.modelV2.timestampEof == 2**63 + 5
          assert struct.pack('<f', sp.command.desiredCurvature) == struct.pack('<f', cmd.modelV2.action.desiredCurvature)
          assert sp.command.laneCorrection == ("blendful" if history else "none")

  def test_a_message_that_says_nothing_reads_as_unknown(self):
    # an older build's modelDataV2SP, or one nothing was stamped into: unknown is the zero value of the field, and
    # no message is named
    assert int(LaneCorrection.unknown) == 0
    assert custom.ModelDataV2SP.Command.schema.fields['laneCorrection'].proto.slot.defaultValue.enum == 0
    empty = messaging.new_message('modelDataV2SP').modelDataV2SP
    assert empty.command.laneCorrection == "unknown" and empty.command.logMonoTime == 0
    with custom.ModelDataV2SP.from_bytes(custom.ModelDataV2SP.new_message().to_bytes()) as old:
      assert old.command.laneCorrection == "unknown" and old.command.logMonoTime == 0

  def test_statement_is_sent_and_logged_before_its_command(self):
    for blendful in (False, True):
      pm = FakePubMaster()
      sp = messaging.new_message('modelDataV2SP')
      sp.valid = True
      cmd = command(frame=9, curvature=0.004)
      history = CommandHistory()
      history.note(blendful, 0.0)
      publish_command(pm, cmd, sp, history)
      assert [service for service, _ in pm.sent] == ['modelDataV2SP', 'modelV2']
      with log.Event.from_bytes(pm.sent[0][1]) as first, log.Event.from_bytes(pm.sent[1][1]) as second:
        assert first.logMonoTime < second.logMonoTime
        assert first.modelDataV2SP.command.logMonoTime == second.logMonoTime
        assert first.modelDataV2SP.command.frameId == second.modelV2.frameId == 9
        assert first.modelDataV2SP.command.laneCorrection == ("blendful" if blendful else "none")
        proofs = CommandProofs()
        proofs.add(first)
        assert proofs.free_of_blendful(second.modelV2, second.logMonoTime) == (not blendful)

  def test_statement_made_after_its_command_is_still_logged_first(self):
    # however the two messages were created, a replay that feeds a log in time order gives controlsd the statement first
    cmd = command(frame=3, log_time=int(time.monotonic() * 1e9))
    sp = messaging.new_message('modelDataV2SP')
    assert sp.logMonoTime >= cmd.logMonoTime
    pm = FakePubMaster()
    publish_command(pm, cmd, sp, CommandHistory())
    with log.Event.from_bytes(pm.sent[0][1]) as first, log.Event.from_bytes(pm.sent[1][1]) as second:
      assert first.which() == 'modelDataV2SP' and second.which() == 'modelV2'
      assert first.logMonoTime == second.logMonoTime - 1

  def test_a_process_names_each_log_time_once(self):
    # Two commands with one log time, or one with an earlier log time than the last: nothing is said for it. The
    # clock gives every message a later time, so this is a process that is not publishing what it made
    history = CommandHistory()
    pm = FakePubMaster()

    def said(cmd):
      sp = messaging.new_message('modelDataV2SP')
      sp.valid = True
      publish_command(pm, cmd, sp, history)
      with log.Event.from_bytes(pm.sent[-2][1]) as first:
        return str(first.modelDataV2SP.command.laneCorrection)

    first = command(frame=1)
    assert said(first) == "none"
    assert said(command(frame=2, log_time=first.logMonoTime)) == "unknown"
    assert said(command(frame=3, log_time=first.logMonoTime - 5)) == "unknown"
    assert said(command(frame=4, log_time=0)) == "unknown"
    later = command(frame=5)
    assert said(later) == "none"
    assert history.published == later.logMonoTime

  def test_both_model_processes_publish_the_command_only_through_here(self):
    # The two main loops need camera frames and a model to run, so their wiring is read from the source: the command
    # leaves each process only through publish_command, with the one history that process keeps. The stock runtime
    # never notes anything in its history, and the tinygrad runtime notes the Blendful it ran on that same frame.
    from openpilot.selfdrive.modeld import modeld as stock
    from openpilot.sunnypilot.modeld_v2 import modeld as tinygrad
    for module in (stock, tinygrad):
      with open(module.__file__) as f:
        source = f.read()
      assert "pm.send('modelV2'" not in source and 'pm.send("modelV2"' not in source
      assert "pm.send('modelDataV2SP'" not in source and 'pm.send("modelDataV2SP"' not in source
      assert source.count("publish_command(") == 1
      assert "mdv2sp_send.valid = modelv2_send.valid" in source  # the statement's event is as valid as its command's
      assert "stamp_command" not in source and ".published" not in source
    with open(stock.__file__) as f:
      source = f.read()
    assert "publish_command(pm, modelv2_send, mdv2sp_send, command_history)" in source
    assert source.count("command_history = CommandHistory()") == 1
    assert source.count("command_history") == 2 and ".note(" not in source  # made once, used once: never noted in
    assert "Blendful" not in source.replace("no Blendful", "")  # this runtime has none to run
    with open(tinygrad.__file__) as f:
      source = f.read()
    assert "lane_correction.publish_command(pm, modelv2_send, mdv2sp_send, command_history)" in source
    assert source.count("blendful_switch = lane_correction.BlendfulSwitch(params, CP.brand, ") == 1  # read as one pair
    assert source.count("blendful_switch.refresh()") == 1 and source.count("blendful_enabled = blendful_switch.frame()") == 1
    assert "blendful_selected" not in source and 'params.get_bool("Blendful")' not in source
    run_blendful = source.index("partial(blendful.update, model_output, v_ego, blendful_active, enabled=blendful_enabled)")
    note = source.index("command_history.note(blendful_enabled, blendful.curvature)")
    publish = source.index("lane_correction.publish_command(")
    assert run_blendful < note < publish
    assert source.count("blendful_enabled =") == 1  # on every frame, only what the switch says
    assert source.count("command_history = lane_correction.CommandHistory()") == 1
    assert "command_history.blendful" not in source


class TestCommandProofs(OpenpilotTestCase):
  def test_nothing_received_authorizes_nothing(self):
    proofs = CommandProofs()
    assert not free(proofs, command())
    assert not free(proofs, messaging.new_message('modelV2'))

  def test_exact_statement_saying_none_is_accepted(self):
    proofs = CommandProofs()
    cmd = command(frame=5, curvature=-0.0031)
    proofs.add(statement(cmd))
    assert free(proofs, cmd)
    assert proofs.free_of_blendful(cmd.as_reader().modelV2, cmd.as_reader().logMonoTime)
    for _ in range(5):  # the same message, read on each control frame until the next one comes
      assert free(proofs, cmd)

  def test_blendful_or_unknown_is_refused(self):
    cmd = command(frame=5)
    proofs = CommandProofs()
    proofs.add(statement(cmd, blendful_history=True))
    assert not free(proofs, cmd)
    for value in (LaneCorrection.unknown, LaneCorrection.blendful, 3, 7, 65535):
      with self.subTest(value=value):
        sp = statement(cmd)
        sp.modelDataV2SP.command.laneCorrection = value
        with log.Event.from_bytes(sp.to_bytes()) as received:  # a newer build's value reads as a number with no name
          proofs = CommandProofs()
          proofs.add(received)
          assert not free(proofs, cmd)

  def test_a_statement_about_another_command_is_refused(self):
    cmd = command(frame=5, curvature=0.002)
    for frame, curvature, timestamp in ((4, 0.002, None), (6, 0.002, None), (5, 0.002, 5 * 50_000_000 + 1),
                                        (5, float(np.nextafter(np.float32(0.002), np.float32(1.0))), None),
                                        (5, -0.002, None), (5, 0.0, None)):
      with self.subTest(frame=frame, curvature=curvature, timestamp=timestamp):
        # in a message of its own, and (what no model process does) in one with the very same log time
        for log_time in (None, cmd.logMonoTime):
          other = command(frame, curvature, timestamp, log_time=log_time)
          proofs = CommandProofs()
          proofs.add(statement(other))
          assert not free(proofs, cmd)
          assert free(CommandProofs(), other) is False
          proofs = CommandProofs()
          proofs.add(statement(other))
          assert free(proofs, other)

  def test_the_same_contents_in_another_message_are_another_command(self):
    # A model process that never ran Blendful said none about a command. A process started after it, running
    # Blendful, publishes the same frame id, frame timestamp and curvature, and its command is read before its own
    # statement arrives. What was said about the first message says nothing about the second
    first = command(frame=77, curvature=0.0004)
    proofs = CommandProofs()
    proofs.add(statement(first))
    assert free(proofs, first)
    second = restarted(first)
    assert (second.modelV2.frameId, second.modelV2.timestampEof) == (first.modelV2.frameId, first.modelV2.timestampEof)
    assert _bits(second) == _bits(first) and second.logMonoTime > first.logMonoTime
    for _ in range(5):
      assert not free(proofs, second)
    proofs.add(statement(second, blendful_history=True))  # its own statement, late
    assert not free(proofs, second)
    # and the same reuse by a process that has not run Blendful is accepted once that process says so itself
    proofs = CommandProofs()
    proofs.add(statement(first))
    assert not free(proofs, second)
    proofs.add(statement(second))
    assert free(proofs, second)

  def test_a_statement_that_names_no_message_authorizes_nothing(self):
    # what this build's predecessor said: frame id, frame timestamp and curvature right, saying none, no log time
    cmd = command(frame=5, curvature=0.002)
    for names in (0, cmd.logMonoTime - 1, cmd.logMonoTime + 1):
      with self.subTest(names=names):
        proofs = CommandProofs()
        proofs.add(statement(cmd, names=names, log_time=1))
        assert not free(proofs, cmd)
    # and a command read without a log time of its own is never let through, whatever is held
    proofs = CommandProofs()
    unnamed = command(frame=5, curvature=0.002, log_time=0)
    proofs.add(statement(unnamed, log_time=0))
    proofs.add(statement(unnamed, log_time=1))
    assert not free(proofs, unnamed)
    assert not proofs.free_of_blendful(cmd.modelV2, 0)

  def test_an_event_that_does_not_hold_up_authorizes_nothing(self):
    cmd = command(frame=5, curvature=0.002)
    sound = CommandProofs()
    sound.add(statement(cmd))
    assert free(sound, cmd)
    for name, sp in (("not marked valid", statement(cmd, valid=False)),
                     ("no log time of its own", statement(cmd, log_time=0)),
                     ("logged after the message it names", statement(cmd, log_time=cmd.logMonoTime + 1))):
      with self.subTest(name):
        proofs = CommandProofs()
        proofs.add(sp)
        assert not free(proofs, cmd)
        proofs.add(statement(cmd))  # a sound one about the same message does not undo it: the two differ
        assert not free(proofs, cmd)
        # and it spoils a sound one already held
        proofs = CommandProofs()
        proofs.add(statement(cmd))
        proofs.add(sp)
        assert not free(proofs, cmd)
    # logged at the very time of its command: what a replay makes of the pair, and still before it
    proofs = CommandProofs()
    proofs.add(statement(cmd, log_time=cmd.logMonoTime))
    assert free(proofs, cmd)
    # another kind of event altogether, or the bare struct with no envelope
    proofs = CommandProofs()
    proofs.add(cmd)
    proofs.add(statement(cmd).modelDataV2SP)
    assert not free(proofs, cmd) and len(proofs._proofs) == 0

  def test_commands_are_taken_in_the_order_they_were_published(self):
    proofs = CommandProofs()
    first, second = command(frame=1), command(frame=2)
    proofs.add(statement(first))
    proofs.add(statement(second))
    assert free(proofs, first) and free(proofs, second)
    assert not free(proofs, first)  # an older message after a newer one: two processes publishing at once
    assert free(proofs, second)

  def test_zero_and_negative_zero_are_different_commands(self):
    plus = command(curvature=0.0)
    proofs = CommandProofs()
    proofs.add(statement(plus))
    assert not free(proofs, command(curvature=-0.0, log_time=plus.logMonoTime))

  def test_a_nan_command_matches_only_its_own_statement(self):
    cmd = command(curvature=math.nan)
    proofs = CommandProofs()
    proofs.add(statement(cmd))
    assert free(proofs, cmd)  # named bit for bit; controlsd's own limits deal with the NaN
    assert not free(proofs, command(curvature=0.0, log_time=cmd.logMonoTime))

  def test_an_empty_statement_does_not_match_an_empty_command(self):
    proofs = CommandProofs()
    proofs.add(messaging.new_message('modelDataV2SP'))
    assert not free(proofs, messaging.new_message('modelV2'))
    empty = messaging.new_message('modelV2')
    empty.logMonoTime = 0
    assert not free(proofs, empty)

  def test_only_the_last_two_are_kept(self):
    commands = [command(frame=i, curvature=0.001 * i) for i in range(1, 6)]
    for i in range(len(commands)):
      for back in (0, 1, 2):
        # the newest, and the one before it for a command read just before its successor's statement arrived
        if i - back < 0:
          continue
        proofs = CommandProofs()
        for sent in commands[:i + 1]:
          proofs.add(statement(sent))
        assert free(proofs, commands[i - back]) == (back < 2)
        assert len(proofs._proofs) == min(i + 1, lane_correction.PROOFS_KEPT)
    assert lane_correction.PROOFS_KEPT == 2

  def test_a_statement_that_names_no_message_takes_a_place_of_its_own(self):
    # Two statements about two other messages push out what was kept about the command controlsd still holds. Two
    # that name no message do the same, as the replay harness leaves a statement it could not carry over: nothing
    # may be kept longer for having lost its name
    for contents in ("different", "the same"):
      for names in ("their own messages", "no message"):
        with self.subTest(contents=contents, names=names):
          held = command(frame=1)
          proofs = CommandProofs()
          proofs.add(statement(held))
          assert free(proofs, held)
          for i in (2, 3):
            about = command(frame=i if contents == "different" else 9, curvature=0.002)
            proofs.add(statement(about, names=None if names == "their own messages" else 0))
            assert free(proofs, held) == (i == 2), "the second one takes the place of the statement about the held command"
          assert len(proofs._proofs) == lane_correction.PROOFS_KEPT == 2
          assert not free(proofs, held)

  def test_the_same_statement_read_again_changes_nothing(self):
    proofs = CommandProofs()
    first, second = command(frame=1), command(frame=2)
    one, two = statement(first), statement(second)
    proofs.add(one)
    proofs.add(two)
    for _ in range(50):  # controlsd runs five times per model frame and reads the conflated socket each time
      proofs.add(two)
    assert free(proofs, first) and free(proofs, second)

  def test_two_statements_that_disagree_about_one_message_leave_it_unknown(self):
    cmd = command(frame=8, curvature=0.003)
    for first, second in ((False, True), (True, False)):
      proofs = CommandProofs()
      proofs.add(statement(cmd, first))
      proofs.add(statement(cmd, second))
      assert not free(proofs, cmd)
      proofs.add(statement(cmd, False))  # and saying none again does not bring it back
      assert not free(proofs, cmd)
    # one log time named with other contents: two processes publishing, or a replay mixing two runs
    for other in (command(frame=8, curvature=0.004, log_time=cmd.logMonoTime), command(frame=9, curvature=0.003, log_time=cmd.logMonoTime),
                  command(frame=8, curvature=0.003, timestamp=1, log_time=cmd.logMonoTime)):
      proofs = CommandProofs()
      proofs.add(statement(cmd))
      proofs.add(statement(other))
      assert not free(proofs, cmd)
      assert not free(proofs, other)

  def test_a_restarted_model_process_is_judged_by_its_own_statements(self):
    # One model process ran Blendful and said so. Its replacement starts clean and says none, about its own commands:
    # those are accepted, and nothing the first one published is.
    proofs = CommandProofs()
    old = [command(frame=100 + i, curvature=0.002) for i in range(3)]
    for cmd in old:
      proofs.add(statement(cmd, blendful_history=True))
      assert not free(proofs, cmd)
    new = command(frame=1, curvature=0.002, timestamp=103 * 50_000_000)
    assert not free(proofs, new)  # nothing said about it yet
    proofs.add(statement(new))
    assert free(proofs, new)
    # and the other way round: clean statements kept from before do not cover a process that now runs Blendful
    proofs = CommandProofs()
    proofs.add(statement(command(frame=7)))
    after = command(frame=8)
    assert not free(proofs, after)
    proofs.add(statement(after, blendful_history=True))
    assert not free(proofs, after)

  def test_a_message_that_cannot_be_read_is_ignored(self):
    proofs = CommandProofs()
    cmd = command(frame=2)
    proofs.add(statement(cmd))
    for junk in (None, object(), messaging.new_message('modelV2').modelV2, "modelDataV2SP", messaging.new_message('carState')):
      proofs.add(junk)
    assert free(proofs, cmd)
    for junk in (None, object(), messaging.new_message('modelDataV2SP').modelDataV2SP):
      assert not proofs.free_of_blendful(junk, cmd.logMonoTime)
    times: tuple[Any, ...] = (None, "now", -1, 0, math.nan)
    for junk in times:
      assert not proofs.free_of_blendful(cmd.modelV2, junk)


def _bits(model_v2_msg) -> bytes:
  return struct.pack('<f', model_v2_msg.modelV2.action.desiredCurvature)
