"""RivPilot: Blendful and lane centering are never in the same Rivian steering command. The settings rule, what the
model process says about each command it publishes, and what controlsd accepts as said about the command it reads."""
import collections
import fcntl
import itertools
import math
import multiprocessing
import os
import random
import stat
import struct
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
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (BLENDFUL, BLENDFUL_KEY, CENTERING, CENTERING_KEY, CONFIRMED, NONE,
                                                                          REJECTED, UNCONFIRMED, CommandHistory, CommandProofs,
                                                                          LaneCorrection, blendful_selected, centering_selected,
                                                                          in_conflict, may_turn_on, publish_command, read_back,
                                                                          read_back_value, read_switches, selected, selection,
                                                                          selection_lock, stamp_command, store_value, stored, turn_off,
                                                                          turn_on)
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import BusyOnceWritten, SwitchFiles, put_file, put_folder, put_link, \
                                                                             store_busy, values_folder


class FakeParams(SwitchFiles):
  """A stand-in store. The two switches are files, as they are read: `unreadable` ones are something no value can
  be read from. The store's own reads, which another car's Blendful goes by, give what `values` holds."""
  def __init__(self, blendful=False, centering=True, unreadable=()):
    self.keep({BLENDFUL_KEY: blendful, CENTERING_KEY: centering}, unreadable)
    self.unreadable = set(unreadable)
    self.writes = 0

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
    # A fresh install, or a store a build without lane centering has cleaned out: both are declared off, so nothing
    # is selected. Lane centering is on only where it was turned on
    params = Params()
    assert params.get_default_value(BLENDFUL_KEY) is False and params.get_default_value(CENTERING_KEY) is False
    assert not os.path.lexists(params.get_param_path(CENTERING_KEY)) and not os.path.lexists(params.get_param_path(BLENDFUL_KEY))
    assert stored(params) == (False, False)
    assert selection(params) == NONE and not in_conflict(params)
    assert not centering_selected(params) and not blendful_selected(params, "rivian")
    # Blendful stored on beside a lane centering that was never stored: Blendful, as beside one stored off. A
    # device that had Blendful on is not held up by a lane centering nobody turned on
    params.put_bool(BLENDFUL_KEY, True, block=True)
    assert stored(params) == (True, False)
    assert selection(params) == BLENDFUL and blendful_selected(params, "rivian") and not in_conflict(params)
    assert not centering_selected(params)
    # Both stored on: neither, until the driver turns one off. Nothing is rewritten to settle it.
    params.put_bool(CENTERING_KEY, True, block=True)
    assert stored(params) == (True, True)
    assert selection(params) == NONE and in_conflict(params)
    assert not centering_selected(params) and not blendful_selected(params, "rivian")
    params.put_bool(CENTERING_KEY, False, block=True)
    assert selection(params) == BLENDFUL and blendful_selected(params, "rivian")
    # and lane centering only by its own stored on, with Blendful off
    params.put_bool(BLENDFUL_KEY, False, block=True)
    assert selection(params) == NONE
    params.put_bool(CENTERING_KEY, True, block=True)
    assert stored(params) == (False, True) and selection(params) == CENTERING and centering_selected(params)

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
  """The real store, read by this thread while another thread writes it. After each read of one of the two
  switches' files the writer is handed the next of `batches` to store, one setting at a time, and the reader
  waits for it: until it has stored them, or for `patience` when something keeps it from storing. `held` is every
  pair the store has held, in order. `landed` is how many of the writes had been stored when the reader stopped
  waiting for them."""
  def __init__(self, batches, patience=0.1):
    self.params = Params()
    self.batches = [list(batch) for batch in batches]
    self.patience = patience
    self.now = {key: self.params.get(key, return_default=True) for key in (BLENDFUL_KEY, CENTERING_KEY)}
    self.held = [(self.now[BLENDFUL_KEY], self.now[CENTERING_KEY])]
    self.landed = 0
    self.writers: list[threading.Thread] = []
    self._read = lane_correction._switch
    self._hook = mock.patch.object(lane_correction, "_switch", self._switch)
    self._hook.start()

  def _switch(self, params, values, key):
    value = self._read(params, values, key)
    if params is self and key in (BLENDFUL_KEY, CENTERING_KEY) and self.batches:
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
    self._hook.stop()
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

  # --- review follow-up: the two are read from their own files, and only a plain 1 or 0 is a value

  UNREADABLE = ("a folder", "a link to a file that holds 1", "a link to nothing", "a pipe", "no permission to read")
  MALFORMED = (b"2", b"1\n", b"0\n", b"11", b"10", b"01", b" 1", b"true", b"True", b"\x00", b"\x01", b"on", b"1" * 4096)

  def _spoil(self, params, key, how):
    """That switch's file made into something no value can be read from. False when this user cannot make it so."""
    path = os.path.join(values_folder(params), key)
    if how == "a folder":
      put_folder(params, key)
    elif how == "a link to a file that holds 1":
      with open(path + ".elsewhere", "wb") as f:
        f.write(b"1")
      put_link(params, key, path + ".elsewhere")
    elif how == "a link to nothing":
      put_link(params, key, path + ".nowhere")
    elif how == "a pipe":
      put_file(params, key, None)
      os.mkfifo(path)
    elif how == "no permission to read":
      put_file(params, key, b"1")
      os.chmod(path, 0)
      try:
        with open(path, "rb"):
          return False  # this user reads it all the same
      except PermissionError:
        pass
    else:
      put_file(params, key, how)
    return True

  def _selects_nothing(self, params, key):
    """Everything that acts on the pair, with `key` not known: nothing is selected, and nothing is turned on."""
    known = 1 - lane_correction.KEYS.index(key)
    assert read_switches(params, (key,)) == (None,)
    pair = lane_correction.snapshot(params)
    assert pair is not None and pair[lane_correction.KEYS.index(key)] is None and isinstance(pair[known], bool)
    assert stored(params) == pair and selection(params) == NONE
    assert not centering_selected(params) and not blendful_selected(params, "rivian") and not in_conflict(params)
    assert lane_correction.centering_choice(pair) == (False, False), "not selected, and not plainly turned off either"
    assert None in lane_correction.Selection(params, 100, 0.0).pair
    assert lane_correction.BlendfulSwitch(params, "rivian", 20, 0.0).frame(0.0) is False
    assert not may_turn_on(params, lane_correction.other(key)), "not known is not off"
    assert not turn_on(params, lane_correction.other(key))
    assert not read_back(params, key, True) and not read_back(params, key, False)

  def test_a_switch_that_cannot_be_read_is_not_its_default_and_not_off(self):
    # Through the store, a value that cannot be read is given as if it had never been stored: as its default, off.
    # Off would let the other one be turned on, and run, beside a value nobody could read
    params = Params()
    ran = set()
    for key, others in ((CENTERING_KEY, (False, True)), (BLENDFUL_KEY, (False, True))):
      for how in self.UNREADABLE:
        for value in others:
          with self.subTest(key=key, how=how, other=value):
            self._store(False, False)
            params.put_bool(lane_correction.other(key), value, block=True)
            if not self._spoil(params, key, how):
              continue
            ran.add(how)
            self._selects_nothing(params, key)
            self._spoil(params, key, b"0")
    assert ran >= set(self.UNREADABLE[:4]), ran
    # what the store itself makes of one of them, which is why it is not asked
    self._store(False, False)
    put_folder(params, CENTERING_KEY)
    assert params.get(CENTERING_KEY, return_default=True) is False and params.get_bool(CENTERING_KEY) is False
    assert params.get_bool(BLENDFUL_KEY) is False
    assert stored(params) == (False, None)
    put_file(params, CENTERING_KEY, b"0")

  def test_a_switch_that_holds_anything_but_a_plain_1_or_0_is_not_known(self):
    # The store reads every value that is not exactly 1 as off. Off is a choice: Blendful read as off from a file
    # holding something else, beside lane centering on, selected lane centering
    params = Params()
    for key in (BLENDFUL_KEY, CENTERING_KEY):
      for contents in self.MALFORMED:
        for value in (False, True):
          with self.subTest(key=key, contents=contents[:8], other=value):
            self._store(False, False)
            params.put_bool(lane_correction.other(key), value, block=True)
            put_file(params, key, contents)
            self._selects_nothing(params, key)
    self._store(False, True)
    put_file(params, BLENDFUL_KEY, b"2")
    assert params.get_bool(BLENDFUL_KEY) is False and params.get(BLENDFUL_KEY, return_default=True) is False, "as the store reads it"
    assert stored(params) == (None, True) and not centering_selected(params)
    # exactly 1 and exactly 0 are the two values, however they got there
    for blendful, centering in itertools.product((b"0", b"1"), repeat=2):
      put_file(params, BLENDFUL_KEY, blendful)
      put_file(params, CENTERING_KEY, centering)
      assert stored(params) == (blendful == b"1", centering == b"1")
      assert stored(params) == (params.get_bool(BLENDFUL_KEY), params.get_bool(CENTERING_KEY))

  def test_an_empty_switch_is_not_known(self):
    # An empty file is what a write cut short leaves. The store gives it as never stored, which is off. It is not
    # known here: not on, and not an off that lets the other one run
    params = Params()
    for key in (BLENDFUL_KEY, CENTERING_KEY):
      for value in (False, True):
        with self.subTest(key=key, other=value):
          self._store(False, False)
          params.put_bool(lane_correction.other(key), value, block=True)
          put_file(params, key, b"")
          self._selects_nothing(params, key)
    self._store(False, False)
    put_file(params, CENTERING_KEY, b"")
    assert params.get(CENTERING_KEY, return_default=True) is False, "as the store reads it"
    assert stored(params) == (False, None) and not centering_selected(params)
    params.put_bool(BLENDFUL_KEY, True, block=True)
    assert stored(params) == (True, None) and selection(params) == NONE, "Blendful does not run beside it either"

  def test_a_switch_never_stored_is_off_and_only_when_the_values_were_opened(self):
    params = Params()
    assert params.get_default_value(BLENDFUL_KEY) is False and params.get_default_value(CENTERING_KEY) is False
    for blendful, centering in itertools.product((None, False, True), repeat=2):
      with self.subTest(blendful=blendful, centering=centering):
        self._store(bool(blendful), bool(centering))
        if blendful is None:
          params.remove(BLENDFUL_KEY)
        if centering is None:
          params.remove(CENTERING_KEY)
        assert os.path.lexists(params.get_param_path(BLENDFUL_KEY)) != (blendful is None)
        expected = (False if blendful is None else blendful, False if centering is None else centering)
        assert stored(params) == expected == lane_correction.snapshot(params)
        assert selection(params) == selected(*expected)
        assert centering_selected(params) == (centering is True and not blendful), "only by its own stored on"
    params.remove(BLENDFUL_KEY)
    params.remove(CENTERING_KEY)
    assert stored(params) == (False, False) and selection(params) == NONE, "a fresh install: neither"

    # not even off is taken when the folder the values are in could not be opened: nothing says the files are not there
    values = values_folder(params)
    os.rename(values, values + ".away")
    try:
      assert lane_correction.snapshot(params) == (None, None) == stored(params) and selection(params) == NONE
      open(values, "wb").close()  # something that is not a folder in its place
      assert lane_correction.snapshot(params) == (None, None)
      os.unlink(values)
      os.symlink(values + ".nowhere", values)
      assert lane_correction.snapshot(params) == (None, None)
      os.unlink(values)
    finally:
      os.rename(values + ".away", values)
    assert stored(params) == (False, False)

    # Blendful never stored is its declared default, and not known where it declares none. Lane centering never
    # stored is off whatever is declared for it: no default, of this build or of another, turns it on
    class Undeclared:
      def __init__(self, declares):
        self.declares = declares

      def get_param_path(self, key=""):
        return params.get_param_path(key)

      def get_default_value(self, key):
        if isinstance(self.declares, Exception):
          raise self.declares
        return self.declares

    for declares in (None, b"1", "1", 1, 0, OSError("no defaults to be had")):
      assert stored(Undeclared(declares)) == (None, False), declares
      assert lane_correction.never_stored(Undeclared(declares), CENTERING_KEY) is False
    assert stored(Undeclared(True)) == (True, False) and stored(Undeclared(False)) == (False, False)
    assert lane_correction.never_stored(Undeclared(True), CENTERING_KEY) is False, "declared on, and still off"
    assert lane_correction.never_stored(Undeclared(True), BLENDFUL_KEY) is True
    assert selection(Undeclared(True)) == BLENDFUL and not centering_selected(Undeclared(True))
    params.put_bool(CENTERING_KEY, True, block=True)
    assert stored(Undeclared(False)) == (False, True), "stored on is on"
    params.remove(CENTERING_KEY)

  def test_a_read_that_fails_does_not_wait_and_a_busy_store_is_nothing_else(self):
    # The two are told apart: None is a write in progress and nothing else, and only that is ever waited for
    params = Params()
    self._store(False, True)
    with store_busy(params):
      assert lane_correction.snapshot(params) is None and read_switches(params, (BLENDFUL_KEY,)) is None
    put_folder(params, BLENDFUL_KEY)
    start = time.monotonic()
    assert lane_correction.snapshot(params, 5.0) == (None, True) and time.monotonic() - start < 1.0
    with store_busy(params):
      assert lane_correction.snapshot(params) is None, "busy comes first: nothing is read while a write is in progress"
    put_file(params, BLENDFUL_KEY, b"0")
    assert stat.S_ISREG(os.stat(params.get_param_path(BLENDFUL_KEY)).st_mode) and stored(params) == (False, True)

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

    assert lane_correction.snapshot(NoFolder()) == (None, None) == stored(NoFolder()), "an answer, not a store that is busy"
    assert selection(NoFolder()) == NONE and not centering_selected(NoFolder()) and not blendful_selected(NoFolder(), "rivian")
    assert blendful_selected(NoFolder(), "toyota") is False  # another car reads the one setting, as before

    class Gone(NoFolder):
      def get_param_path(self, key=""):
        return "/no/such/folder/d"

    assert lane_correction.snapshot(Gone()) == (None, None) == stored(Gone()) and selection(Gone()) == NONE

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
    # the frame limit alone: the clock handed in does not move
    params = Params()
    self._store(False, True)
    chosen = lane_correction.Selection(params, 5, 0.0)
    assert chosen.pair == (False, True) and chosen.owed == 0
    with mock.patch.object(lane_correction, "snapshot", side_effect=AssertionError("the store was asked")):
      for _ in range(10):
        chosen.frame(0.0)  # with nothing owed a frame does not go to the store at all
    self._store(True, True)
    assert chosen.pair == (False, True), "between refreshes it is the pair it read"

    with store_busy(params):
      start = time.monotonic()
      chosen.ask(0.0)
      assert chosen.pair == (False, True) and chosen.owed == 1
      for frame in range(1, 5):
        chosen.frame(0.0)
        assert chosen.pair == (False, True), frame
      chosen.frame(0.0)
      assert chosen.pair == (None, None), "after five frames of asking, nothing is selected"
      for _ in range(200):
        chosen.frame(0.0)
        assert chosen.pair == (None, None)
      assert time.monotonic() - start < 0.5, "and none of that waited for the store"
    chosen.frame(0.0)
    assert chosen.pair == (True, True) and chosen.owed == 0, "the first frame the store can be read on"

    # a refresh that comes round again while a pair is still owed does not start the count over: it is one more miss
    self._store(False, True)
    chosen.ask(0.0)
    assert chosen.pair == (False, True)
    with store_busy(params):
      chosen.ask(0.0)
      chosen.frame(0.0)
      chosen.frame(0.0)
      chosen.ask(0.0)
      chosen.frame(0.0)
      assert chosen.pair == (False, True) and chosen.owed == 5
      chosen.frame(0.0)
      assert chosen.pair == (None, None)

    # a process that starts while a write is in progress has nothing selected, and reads the pair once it can
    with store_busy(params):
      new = lane_correction.Selection(params, 5, 0.0)
      assert new.pair == (None, None) and new.owed == 1
      new.frame(0.0)
      assert new.pair == (None, None)
    new.frame(0.0)
    assert new.pair == (False, True) and new.owed == 0

    # with no patience at all, nothing ever stands in
    for strict in (lane_correction.Selection(params, 0, 0.0), lane_correction.Selection(params, 100, 0.0, seconds=0.0)):
      assert strict.pair == (False, True)
      with store_busy(params):
        strict.ask(0.0)
        assert strict.pair == (None, None)

  def test_the_pair_that_stands_in_ends_a_second_after_the_first_miss_or_at_the_frame_limit(self):
    # Whichever comes first, counted from the first time the store was found busy, on the clock handed in
    params = Params()
    self._store(False, True)
    assert lane_correction.SELECTION_PATIENCE == 1.0

    def standing(frames, times, first=1000.0):
      """How many of the frames at those times, after a refresh at `first` that found the store busy, the pair stood on."""
      chosen = lane_correction.Selection(params, frames, first - 10.0)
      with store_busy(params):
        chosen.ask(first)
        assert chosen.pair == (False, True)
        stood = []
        for now in times:
          chosen.frame(first + now)
          stood.append(chosen.pair == (False, True))
        assert stood == sorted(stood, reverse=True), "once ended it stays ended while the store is busy"
      chosen.frame(first + 99.0)
      assert chosen.pair == (False, True) and chosen.owed == 0
      return sum(stood)

    assert standing(100, [1.2]) == 0, "one frame, 1.2 s after the miss: the loop stalled, and the pair is too old"
    assert standing(100, [0.5, 1.7]) == 1
    assert standing(100, [0.999, 1.0, 1.001]) == 1, "a second is the end of it"
    assert standing(100, [i / 128 for i in range(1, 200)]) == 99, "frames faster than the limit allows for: the frame limit"
    assert standing(100, [i / 64 for i in range(1, 200)]) == 63, "slower frames: the second"
    assert standing(20, [i / 16 for i in range(1, 60)]) == 15, "the model process at 16 frames a second: the second"
    assert standing(20, [i / 32 for i in range(1, 60)]) == 19, "at 32: its twenty frames"
    assert standing(100, [0.0] * 150) == 99, "a clock that stands still: the frame limit"
    irregular = [0.005, 0.055, 0.355, 0.367, 0.567, 0.657, 0.957, 1.007, 1.012, 1.312]
    assert standing(100, irregular) == 7
    assert standing(100, [0.2, 0.1]) == 2, "a clock that stepped back, but not past the first miss, is still inside the second"
    assert standing(100, [0.2, -0.1, 0.3]) == 1, "one that went back before the first miss ends it"
    assert standing(100, [0.2, float("nan"), 0.3]) == 1, "and so does a time that is not one"

  def test_another_refresh_or_another_miss_never_starts_the_wait_over(self):
    params = Params()
    self._store(False, True)
    chosen = lane_correction.Selection(params, 1000, 0.0)
    with store_busy(params):
      for now in (10.0, 10.3, 10.6, 10.9):
        chosen.ask(now)  # refresh after refresh, each finding the store busy
        chosen.frame(now + 0.05)
        assert chosen.pair == (False, True), now
      chosen.ask(11.0)
      assert chosen.pair == (None, None), "a second after the first miss, not after the last"
    # read again, a later miss starts a wait of its own
    chosen.ask(20.0)
    assert chosen.pair == (False, True)
    with store_busy(params):
      chosen.ask(30.0)
      chosen.frame(30.9)
      assert chosen.pair == (False, True)
      chosen.frame(31.0)
      assert chosen.pair == (None, None)

  def test_a_read_that_fails_is_an_answer_and_is_never_waited_out(self):
    # Only a write in progress is waited out. A lock file, a folder of values or a switch's file that cannot be read
    # is not one: the pair that stood is dropped on that very ask, however long the patience
    params = Params()
    values, lock = values_folder(params), os.path.join(lane_correction._store_root(params), lane_correction.STORE_LOCK_NAME)

    def no_folder():
      os.rename(values, values + ".away")
      return lambda: os.rename(values + ".away", values)

    def folder_is_a_file():
      os.rename(values, values + ".away")
      open(values, "wb").close()
      return lambda: (os.unlink(values), os.rename(values + ".away", values))

    def no_lock_file():
      os.rename(lock, lock + ".away")
      os.symlink("/no/such/folder/lock", lock)  # opening it fails, and creating it too
      return lambda: (os.unlink(lock), os.rename(lock + ".away", lock))

    def switch_is_a_folder():
      put_folder(params, BLENDFUL_KEY)
      return lambda: put_file(params, BLENDFUL_KEY, b"0")

    def switch_is_empty():
      put_file(params, CENTERING_KEY, b"")
      return lambda: put_file(params, CENTERING_KEY, b"1")

    for break_it in (no_folder, folder_is_a_file, no_lock_file, switch_is_a_folder, switch_is_empty):
      with self.subTest(break_it.__name__):
        self._store(False, True)
        chosen = lane_correction.Selection(params, 10**6, 0.0, seconds=10.0**6)
        switch = lane_correction.BlendfulSwitch(params, "rivian", 10**6, 0.0)
        assert chosen.pair == (False, True)
        mend = break_it()
        try:
          start = time.monotonic()
          assert lane_correction.snapshot(params) is not None, "not a store that is busy"
          assert lane_correction.snapshot(params, 5.0) is not None and time.monotonic() - start < 1.0, "and not waited for"
          chosen.ask(1.0)
          assert chosen.owed == 0 and None in chosen.pair and selected(*chosen.pair) == NONE
          assert selection(params) == NONE and not centering_selected(params) and not blendful_selected(params, "rivian")
          switch.refresh(1.0)
          assert switch.frame(1.0) is False
        finally:
          mend()
        chosen.ask(2.0)
        assert chosen.pair == (False, True)
    # the same store with Blendful selected: the model process's switch goes off on the frame a read fails
    self._store(True, False)
    switch = lane_correction.BlendfulSwitch(params, "rivian", 10**6, 0.0)
    assert switch.frame(0.0) is True
    put_folder(params, CENTERING_KEY)
    switch.refresh(0.1)
    assert switch.frame(0.1) is False
    put_file(params, CENTERING_KEY, b"0")

  def test_the_clock_is_recorded_in_a_replay_and_the_one_that_only_runs_forward_on_the_road(self):
    assert lane_correction.REPLAY == ("REPLAY" in os.environ)
    with mock.patch.object(lane_correction, "REPLAY", False):
      before = time.monotonic()
      assert before <= lane_correction.cycle_time(5_000_000_000) <= time.monotonic(), "whatever log time it is handed"
    with mock.patch.object(lane_correction, "REPLAY", True), \
         mock.patch.object(lane_correction.time, "monotonic", side_effect=AssertionError("a replay read the wall clock")):
      assert abs(lane_correction.cycle_time(5_000_000_000) - 5.0) < 1e-9 and lane_correction.cycle_time(0) == 0.0
      assert abs(lane_correction.cycle_time(5_010_000_000) - lane_correction.cycle_time(5_000_000_000) - 0.01) < 1e-9
    # played faster or slower than the drive, the model process's switch stands for the same recorded frames
    params = Params()
    self._store(True, False)
    for pause in (0.0, 0.001):
      with mock.patch.object(lane_correction, "REPLAY", True):
        eof = 90_000_000_000
        switch = lane_correction.BlendfulSwitch(params, "rivian", 20, lane_correction.cycle_time(eof))
        with store_busy(params):
          switch.refresh(lane_correction.cycle_time(eof))
          ran = []
          for _ in range(40):
            eof += 60_000_000  # as recorded: a little slower than the twenty frames a second the frame limit allows for
            time.sleep(pause)
            ran.append(switch.frame(lane_correction.cycle_time(eof)))
        assert ran == [True] * 16 + [False] * 24, (pause, ran)  # 0.96 s after the miss it stands, 1.02 s after it does not

  def test_the_model_process_switch_follows_the_pair_without_waiting(self):
    params = Params()
    self._store(True, False)
    switch = lane_correction.BlendfulSwitch(params, "rivian", 3, 0.0)
    assert switch.frame(0.0) is True
    self._store(True, True)
    assert switch.frame(0.0) is True, "read at a refresh, not on every frame"
    switch.refresh(0.0)
    assert switch.frame(0.0) is False, "both on: neither runs"
    self._store(True, False)
    switch.refresh(0.0)
    assert switch.frame(0.0) is True
    with store_busy(params):
      start = time.monotonic()
      switch.refresh(0.0)
      assert [switch.frame(0.0) for _ in range(4)] == [True, True, False, False], "it stands for a while, then Blendful is off"
      assert time.monotonic() - start < 0.5
    assert switch.frame(0.0) is True
    with store_busy(params):
      assert lane_correction.BlendfulSwitch(params, "rivian", 3, 0.0).frame(0.0) is False, "a process that has read nothing yet"

    # any other car: the Blendful setting alone, read at each refresh, with no pair and no lock
    class Alone:
      def __init__(self):
        self.on, self.reads = True, 0

      def get_bool(self, key):
        assert key == BLENDFUL_KEY
        self.reads += 1
        return self.on

    alone = Alone()
    switch = lane_correction.BlendfulSwitch(alone, "toyota", 3, 0.0)
    assert switch.frame(0.0) is True and alone.reads == 1
    alone.on = False
    assert switch.frame(0.0) is True and alone.reads == 1
    switch.refresh(0.0)
    assert switch.frame(0.0) is False and alone.reads == 2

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
  results.put((key, bool(turn_on(store, key)), store.together))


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
      # the other never stored: off, for either of them, and it stays not stored
      self.store(False, False)
      self.params.remove(other)
      assert turn_on(self.params, key) and self.params.get(key) is True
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

    for fail in ("put_bool", "get_param_path"):  # the write failing, no place for the lock
      assert not turn_on(Broken(self.params, fail), BLENDFUL_KEY), fail
      assert stored(self.params) == (False, False)
    put_folder(self.params, CENTERING_KEY)  # the other unreadable
    assert not turn_on(self.params, BLENDFUL_KEY) and self.params.get(BLENDFUL_KEY) is False
    put_file(self.params, CENTERING_KEY, b"0")

    def fails():
      raise RuntimeError("cannot tell whether parked")
    assert not turn_on(self.params, BLENDFUL_KEY, fails) and stored(self.params) == (False, False)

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
    for key in (BLENDFUL_KEY, CENTERING_KEY):
      with self.subTest(key=key):
        self.store(False, False)
        store = self.Dropped(self.params)
        assert not turn_on(store, key) and store.asked == [(key, True)] and stored(self.params) == (False, False)
        self.store(True, True)
        store = self.Dropped(self.params)
        assert not turn_off(store, key) and store.asked == [(key, False)] and stored(self.params) == (True, True)
        assert turn_off(self.params, key) and self.params.get(key) is False, "and one that lands is"

  def test_the_real_store_failing_to_write_is_not_reported_as_stored(self):
    # Something in the way of the value's file that the store cannot replace: its write fails, and it says nothing
    for key in (BLENDFUL_KEY, CENTERING_KEY):
      with self.subTest(key=key, way="a folder where the file goes"):
        self.store(False, False)
        put_folder(self.params, key)
        self.params.put_bool(key, True, block=True)  # the store's own write: no error, and nothing stored
        assert os.path.isdir(self.params.get_param_path(key))
        assert not turn_on(self.params, key) and not turn_off(self.params, key)
        assert os.path.isdir(self.params.get_param_path(key))
        put_file(self.params, key, b"0")
        assert turn_on(self.params, key) and stored(self.params)[lane_correction.KEYS.index(key)] is True
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    for key in (BLENDFUL_KEY, CENTERING_KEY):
      with self.subTest(key=key, way="values that may not be written"):
        self.store(False, False)
        os.chmod(folder, 0o555)
        try:
          assert not turn_on(self.params, key)
          assert stored(self.params) == (False, False)
        finally:
          os.chmod(folder, 0o775)
        assert turn_on(self.params, key)
        os.chmod(folder, 0o555)
        try:
          assert not turn_off(self.params, key)
          assert stored(self.params)[lane_correction.KEYS.index(key)] is True
        finally:
          os.chmod(folder, 0o775)
        assert turn_off(self.params, key) and stored(self.params) == (False, False)

  def test_turning_one_off(self):
    for key, other in ((BLENDFUL_KEY, CENTERING_KEY), (CENTERING_KEY, BLENDFUL_KEY)):
      with self.subTest(key=key):
        # never refused for the other's sake: this is how both on is cleared
        self.store(True, True)
        assert turn_off(self.params, key) and self.params.get(key) is False and self.params.get(other) is True
        assert turn_off(self.params, key), "off already: stored again, nothing changes"
        # the other not known, or the lock a writer turning one on holds taken elsewhere: off is stored all the same
        put_folder(self.params, other)
        self.params.put_bool(key, True, block=True)
        assert turn_off(self.params, key) and self.params.get(key) is False
        put_file(self.params, other, b"1")
        self.params.put_bool(key, True, block=True)
        with selection_lock(self.params):
          start = time.monotonic()
          assert turn_off(self.params, key) and time.monotonic() - start < 0.5
        # the caller's own check comes first, and decides
        self.store(True, True)
        seen = []
        assert not turn_off(self.params, key, lambda seen=seen: bool(seen.append(stored(self.params))))
        assert seen == [(True, True)] and stored(self.params) == (True, True)

        def fails():
          raise RuntimeError("cannot tell whether parked")
        assert not turn_off(self.params, key, fails) and stored(self.params) == (True, True)
        assert turn_off(self.params, key, lambda: True) and self.params.get(key) is False

  def test_one_is_turned_on_only_while_the_other_is_known_to_be_off(self):
    # Not through the store, which gives a value it cannot read as off or as its default
    for key, other in ((BLENDFUL_KEY, CENTERING_KEY), (CENTERING_KEY, BLENDFUL_KEY)):
      for contents in (b"", b"2", b"0\n", b"1", None):
        with self.subTest(key=key, other_holds=contents):
          self.store(False, False)
          put_file(self.params, other, contents)
          allowed = contents is None  # never stored: off, for either of them
          assert may_turn_on(self.params, key) == allowed and bool(turn_on(self.params, key)) == allowed
          assert (self.params.get(key) is True) == allowed
      self.store(False, False)
      with store_busy(self.params), mock.patch.object(lane_correction, "WRITER_WAIT", 0.05):
        assert not may_turn_on(self.params, key), "busy for as long as a writer waits: not known to be off"

  def test_the_stores_read_lock_is_not_held_while_a_value_is_written(self):
    # A write needs the store's lock to itself. Held here across one, shared, the write would never finish
    for change in (turn_on, turn_off):
      self.store(False, False)
      done = []
      writer = threading.Thread(target=lambda change=change, done=done: done.append(change(self.params, BLENDFUL_KEY)))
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
    # A drive that starts while the other switch is being read, which can wait for a write in progress. The caller's
    # check is the only thing that can see it, so it is asked after that read and straight before the write
    for key in (BLENDFUL_KEY, CENTERING_KEY):
      with self.subTest(key=key):
        self.store(False, False)
        order: list[tuple] = []
        parked = [True]
        read, put_bool = lane_correction.read_switches, Params.put_bool

        def reading(params, keys, wait=0.0, read=read, order=order, parked=parked):
          held = read(params, keys, wait)
          order.append(("read", keys, wait))
          parked[0] = False  # the drive starts during the wait: after what was read, before the write
          return held

        def still_parked(order=order, parked=parked):
          order.append(("asked", parked[0]))
          return parked[0]

        def writing(params, name, value, block=False, put_bool=put_bool, order=order):
          order.append(("write", name, value))
          put_bool(params, name, value, block)

        with mock.patch.object(lane_correction, "read_switches", reading), mock.patch.object(Params, "put_bool", writing):
          assert turn_on(self.params, key, still_parked) == REJECTED
          # one reading, of the other switch, and then the caller's check: last, and no write after it
          assert order == [("read", (lane_correction.other(key),), lane_correction.WRITER_WAIT), ("asked", False)]
          assert (self.params.get(BLENDFUL_KEY), self.params.get(CENTERING_KEY)) == (False, False), "nothing was stored"
          # turning one off waits for nothing before the check, and the write comes straight after it
          del order[:]
          parked[0] = True
          self.store(True, True)
          del order[:]
          assert turn_off(self.params, key, still_parked) == CONFIRMED and order == [("asked", True), ("write", key, False)]
          parked[0] = False
          assert turn_off(self.params, lane_correction.other(key), still_parked) == REJECTED and order[2:] == [("asked", False)]
        # with no drive starting: read, asked, written, in that order
        self.store(False, False)
        del order[:]
        parked[0] = True
        with mock.patch.object(Params, "put_bool", writing):
          assert turn_on(self.params, key, still_parked) == CONFIRMED and order == [("asked", True), ("write", key, True)]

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
    for key in (BLENDFUL_KEY, CENTERING_KEY):  # never stored: off to what reads the pair, and no value here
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
    for key in (BLENDFUL_KEY, CENTERING_KEY):
      with self.subTest(key=key):
        self.store(False, False)
        put_file(self.params, key, None)
        assert read_switches(self.params, (key,)) == (False,), "off, to anything that reads the pair"
        assert read_back(self.params, key, False) == REJECTED and read_back(self.params, key, True) == REJECTED
        store = self.Dropped(self.params)
        assert turn_off(store, key) == REJECTED and store.asked == [(key, False)], "written, dropped, and not confirmed by its not being there"
        assert not os.path.lexists(self.params.get_param_path(key))
        store = self.Dropped(self.params)
        assert turn_on(store, key) == REJECTED and store.asked == [(key, True)], "a turning on that never landed is not on"
        assert not os.path.lexists(self.params.get_param_path(key)) and read_switches(self.params, (key,)) == (False,)
        assert turn_off(self.params, key) == CONFIRMED and read_back(self.params, key, False) == CONFIRMED
    # everything else a switch's file can be
    key = BLENDFUL_KEY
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
    put_file(self.params, BLENDFUL_KEY, b"1")
    with store_busy(self.params):
      assert read_back(self.params, BLENDFUL_KEY, True, 0.05) == UNCONFIRMED == read_back(self.params, BLENDFUL_KEY, False, 0.05)
    assert read_back(self.params, BLENDFUL_KEY, True) == CONFIRMED

    class Nowhere:
      def __init__(self, params):
        self.params = params

      def get_param_path(self, key=""):
        return os.path.join("/no/such/folder/d", key)

      def __getattr__(self, name):
        return getattr(self.params, name)

    assert read_back(Nowhere(self.params), BLENDFUL_KEY, True) == UNCONFIRMED
    if os.geteuid() != 0:
      path = self.params.get_param_path(BLENDFUL_KEY)
      os.chmod(path, 0)
      try:
        assert read_back(self.params, BLENDFUL_KEY, True) == UNCONFIRMED, "it may hold it: it cannot be opened"
      finally:
        os.chmod(path, 0o600)

  def test_a_write_that_lands_while_the_store_stays_busy_is_not_called_unsaved(self):
    # The write lands, and then other writers have the store's lock for longer than this one waits to read its
    # value back. It is stored. Calling it not saved would be as wrong as calling it saved without looking
    assert lane_correction.WRITER_WAIT == 0.25
    for change, value in ((turn_on, True), (turn_off, False)):
      for key in (BLENDFUL_KEY, CENTERING_KEY):
        with self.subTest(change=change.__name__, key=key):
          self.store(*((False, False) if value else (True, True)))
          store = BusyOnceWritten(self.params, lane_correction.WRITER_WAIT + 0.75)
          outcome = change(store, key)
          assert self.params.get(key) is value, "it landed"
          assert outcome == UNCONFIRMED and not outcome, "and is called neither saved nor not saved"
          store.settle()
          assert read_back(self.params, key, value) == CONFIRMED
          # another writer that is done in less than a writer waits is waited out
          self.store(*((False, False) if value else (True, True)))
          store = BusyOnceWritten(self.params, 0.05)
          assert change(store, key) == CONFIRMED
          store.settle()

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
        results[key] = bool(turn_on(stores[key], key))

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


# lane centering's own settings, each with its declared default and another value of its type, as the store writes them
TUNING = {"LaneCenteringOffset": (0.0, 0.29, b"0.29"), "LaneCenteringE2EAuthority": (1.0, 0.3, b"0.3"), "LaneCenteringGain": (0.6, 0.2, b"0.2"),
          "LaneCenteringDeadband": (0.02, 0.1, b"0.1"), "LaneCenteringSingleLine": (False, True, b"1"),
          "LaneCenteringSingleLineEdgeDist": (1.5, 1.7, b"1.7"), "LaneCenteringSingleLineLaneDist": (1.5, 1.3, b"1.3")}


class TestStoringAValueThatStandsAlone(OpenpilotTestCase):
  """A screen and a remote write store each of lane centering's own settings through store_value: the caller's
  check last of all, and nothing counted as stored that was not read back as the bytes written."""

  def setup_method(self):
    self.params = Params()
    for key, (default, _, _) in TUNING.items():
      assert self.params.get_default_value(key) == default
      self.params.put(key, default, block=True)

  def held(self, key):
    with open(self.params.get_param_path(key), "rb") as f:
      return f.read()

  class Dropped:
    """The store when its writes fail: the write is asked for and nothing is stored, and nothing says so."""
    def __init__(self, params):
      self.params, self.asked = params, []

    def put(self, key, value, block=False):
      self.asked.append((key, value, block))

    def __getattr__(self, name):
      return getattr(self.params, name)

  def test_these_are_every_setting_lane_centering_reads_but_its_main_switch(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS, TUNING_KEYS
    assert set(TUNING_KEYS) == set(TUNING) == set(PARAM_KEYS) - {CENTERING_KEY} and len(TUNING_KEYS) == 7
    assert not set(TUNING_KEYS) & set(lane_correction.KEYS)

  def test_each_is_stored_and_read_back_as_the_bytes_written(self):
    for key, (default, value, written) in TUNING.items():
      with self.subTest(key=key):
        outcome = store_value(self.params, key, value)
        assert outcome == CONFIRMED and outcome and self.held(key) == written and self.params.get(key) == value
        assert read_back_value(self.params, key, written) == CONFIRMED
        assert store_value(self.params, key, default) == CONFIRMED and self.params.get(key) == default
        assert store_value(self.params, key, default) == CONFIRMED, "the value it already holds: written again, and read back"

  def test_the_write_waits_for_the_disk(self):
    asked = self.Dropped(self.params)
    store_value(asked, "LaneCenteringGain", 0.2)
    assert asked.asked == [("LaneCenteringGain", 0.2, True)]

  def test_the_callers_check_is_asked_last_and_straight_before_the_write(self):
    for key, (default, value, _) in TUNING.items():
      with self.subTest(key=key):
        order: list[tuple] = []
        parked = [True]
        put, read = Params.put, lane_correction._read

        def still_parked(order=order, parked=parked):
          order.append(("asked", parked[0]))
          return parked[0]

        def writing(params, name, new, block=False, put=put, order=order):
          order.append(("write", name, new, block))
          put(params, name, new, block)

        def reading(*args, read=read, order=order):
          order.append(("read",))
          return read(*args)

        with mock.patch.object(Params, "put", writing), mock.patch.object(lane_correction, "_read", reading):
          assert store_value(self.params, key, value, still_parked) == CONFIRMED
          # the store is read under its lock, which can wait, only after the write: nothing before the check waits
          assert order == [("asked", True), ("write", key, value, True), ("read",)]
          del order[:]
          parked[0] = False  # a drive has started
          assert store_value(self.params, key, default, still_parked) == REJECTED
          assert order == [("asked", False)], "no write after a check that failed, and nothing read back"
        assert self.params.get(key) == value, "nothing was stored"

        def fails():
          raise RuntimeError("cannot tell whether parked")
        assert store_value(self.params, key, default, fails) == REJECTED and self.params.get(key) == value

  def test_a_write_that_does_not_land_is_not_reported_as_stored(self):
    for key, (default, value, _) in TUNING.items():
      with self.subTest(key=key):
        store = self.Dropped(self.params)
        outcome = store_value(store, key, value)
        assert outcome == REJECTED and not outcome and store.asked == [(key, value, True)] and self.params.get(key) == default
        # and not by a default that happens to match it: a setting never stored is its declared default to lane centering
        put_file(self.params, key, None)
        assert self.params.get(key, return_default=True) == default
        store = self.Dropped(self.params)
        assert store_value(store, key, default) == REJECTED and store.asked == [(key, default, True)]
        assert not os.path.lexists(self.params.get_param_path(key))
        assert store_value(self.params, key, default) == CONFIRMED

  def test_the_real_store_failing_to_write_is_not_reported_as_stored(self):
    for key, (default, value, _) in TUNING.items():
      with self.subTest(key=key, way="a folder where the file goes"):
        put_folder(self.params, key)
        self.params.put(key, value, block=True)  # the store's own write: no error, and nothing stored
        assert os.path.isdir(self.params.get_param_path(key))
        assert store_value(self.params, key, value) == REJECTED and os.path.isdir(self.params.get_param_path(key))
        put_file(self.params, key, b"0")
        assert store_value(self.params, key, default) == CONFIRMED
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    for key, (default, value, _) in TUNING.items():
      with self.subTest(key=key, way="values that may not be written"):
        os.chmod(folder, 0o555)
        try:
          assert store_value(self.params, key, value) == REJECTED and self.params.get(key) == default
        finally:
          os.chmod(folder, 0o775)
        assert store_value(self.params, key, value) == CONFIRMED and self.params.get(key) == value

  def test_a_value_is_confirmed_only_by_the_very_bytes_written(self):
    key = "LaneCenteringGain"
    for contents, outcome in ((b"0.2", CONFIRMED), (b"0.20", REJECTED), (b"0.2\n", REJECTED), (b" 0.2", REJECTED), (b"0.6", REJECTED), (b"", REJECTED),
                              (b"0.2" + b"0" * 80, REJECTED), (None, REJECTED)):
      with self.subTest(contents=contents):
        put_file(self.params, key, contents)
        assert read_back_value(self.params, key, b"0.2") == outcome
    put_folder(self.params, key)
    assert read_back_value(self.params, key, b"0.2") == REJECTED, "there, and no value"
    put_link(self.params, key, "LaneCenteringDeadband")
    self.params.put("LaneCenteringDeadband", 0.2, block=True)
    assert self.held("LaneCenteringDeadband") == b"0.2"
    assert read_back_value(self.params, key, b"0.2") != CONFIRMED, "a link to a file that holds it is not the setting holding it"
    put_file(self.params, key, b"0.6")
    # a switch among them: exactly its byte
    for contents, on, off in ((b"1", CONFIRMED, REJECTED), (b"0", REJECTED, CONFIRMED), (b"11", REJECTED, REJECTED), (b"true", REJECTED, REJECTED)):
      put_file(self.params, "LaneCenteringSingleLine", contents)
      assert (read_back_value(self.params, "LaneCenteringSingleLine", b"1"), read_back_value(self.params, "LaneCenteringSingleLine", b"0")) == (on, off)

  def test_a_value_the_store_has_no_bytes_for_is_not_written(self):
    store = self.Dropped(self.params)
    for key, value in (("LaneCenteringGain", 1), ("LaneCenteringGain", "0.2"), ("LaneCenteringGain", True), ("LaneCenteringGain", None),
                       ("LaneCenteringSingleLine", 1), ("LaneCenteringSingleLine", 1.0), ("LaneCenteringSingleLine", "1"),
                       ("NoSuchSettingAtAll", 0.2)):
      with self.subTest(key=key, value=value):
        asked = []
        assert store_value(store, key, value, lambda asked=asked: asked.append(1) or True) == REJECTED
        assert store.asked == [] and asked == [], "not written, and the caller's check not even reached"
    # nor one longer than is ever read back
    assert lane_correction.VALUE_MOST == 64
    assert store_value(store, "CarParamsPersistent", b"x" * 65) == REJECTED and store.asked == []
    assert store_value(self.params, "CarParamsPersistent", b"") == REJECTED, "nor an empty one, which the store reads as none"

  def test_a_write_that_cannot_be_read_back_is_neither_saved_nor_not_saved(self):
    key = "LaneCenteringGain"
    put_file(self.params, key, b"0.2")
    with store_busy(self.params):
      assert read_back_value(self.params, key, b"0.2", 0.05) == UNCONFIRMED == read_back_value(self.params, key, b"0.6", 0.05)
    assert read_back_value(self.params, key, b"0.2") == CONFIRMED

    class Nowhere:
      def __init__(self, params):
        self.params = params

      def get_param_path(self, key=""):
        return os.path.join("/no/such/folder/d", key)

      def __getattr__(self, name):
        return getattr(self.params, name)

    assert read_back_value(Nowhere(self.params), key, b"0.2") == UNCONFIRMED
    outcome = store_value(Nowhere(self.params), key, 0.3)
    assert self.params.get(key) == 0.3 and outcome == UNCONFIRMED and not outcome, "it landed, and could not be read back"
    if os.geteuid() != 0:
      path = self.params.get_param_path(key)
      os.chmod(path, 0)
      try:
        assert read_back_value(self.params, key, b"0.3") == UNCONFIRMED, "it may hold it: it cannot be opened"
      finally:
        os.chmod(path, 0o600)

  def test_a_write_that_lands_while_the_store_stays_busy_is_not_called_unsaved(self):
    assert lane_correction.WRITER_WAIT == 0.25
    for key, (default, value, written) in TUNING.items():
      with self.subTest(key=key):
        store = BusyOnceWritten(self.params, lane_correction.WRITER_WAIT + 0.75, keys=TUNING)
        outcome = store_value(store, key, value)
        assert self.params.get(key) == value, "it landed"
        assert outcome == UNCONFIRMED and not outcome, "and is called neither saved nor not saved"
        store.settle()
        assert read_back_value(self.params, key, written) == CONFIRMED
        # another writer that is done in less than a writer waits is waited out
        store = BusyOnceWritten(self.params, 0.05, keys=TUNING)
        assert store_value(store, key, default) == CONFIRMED
        store.settle()

  def test_a_write_that_breaks_off_is_judged_by_what_the_store_holds(self):
    key, put = "LaneCenteringGain", Params.put

    def lands_and_raises(params, name, value, block=False):
      put(params, name, value, block)
      raise RuntimeError("after it landed")

    def raises(params, name, value, block=False):
      raise RuntimeError("before anything was written")

    with mock.patch.object(Params, "put", lands_and_raises):
      assert store_value(self.params, key, 0.2) == CONFIRMED and self.params.get(key) == 0.2
    with mock.patch.object(Params, "put", raises):
      assert store_value(self.params, key, 0.3) == REJECTED and self.params.get(key) == 0.2

  def test_the_stores_read_lock_is_not_held_while_a_value_is_written(self):
    # the store takes its own lock for the write: a writer that still held it from a read would wait for itself
    start = time.monotonic()
    assert store_value(self.params, "LaneCenteringGain", 0.2) == CONFIRMED and time.monotonic() - start < 5.0

  def test_a_number_that_is_not_finite_is_not_written(self):
    store = self.Dropped(self.params)
    for value in (math.nan, math.inf, -math.inf):
      for key in TUNING:
        if key == "LaneCenteringSingleLine":
          continue
        with self.subTest(key=key, value=value):
          asked: list[int] = []
          assert store_value(store, key, value, lambda asked=asked: asked.append(1) or True) == REJECTED
          assert store.asked == [] and asked == [], "not written, and the caller's check not even reached"
          assert store_value(self.params, key, value) == REJECTED and self.held(key) not in (b"nan", b"inf", b"-inf")
    # the largest numbers there are are numbers: stored as given, and held to the range where they are used
    assert store_value(self.params, "LaneCenteringGain", 1e308) == CONFIRMED and store_value(self.params, "LaneCenteringGain", -1e308) == CONFIRMED

  def test_parked_by_a_writers_own_device_state(self):
    fresh = lane_correction.PARKED_FRESH
    assert fresh == 2.0
    for state, parked in (((False, 0.0), True), ((False, fresh), True), ((False, fresh / 2), True), ((False, fresh + 0.001), False),
                          ((True, 0.0), False), ((False, -0.001), False), ((False, math.nan), False), ((False, math.inf), False),
                          (None, False)):
      with self.subTest(state=state):
        assert lane_correction.parked_by_device(state) is parked
    malformed: tuple[Any, ...] = ((), (False, None), "parked")
    for invalid in malformed:
      with self.subTest(state=invalid):
        assert lane_correction.parked_by_device(invalid) is False

  def test_what_lane_centering_uses_for_whatever_is_stored(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS, TUNING_RANGES, LaneCenteringController, tuning_value
    assert set(TUNING_RANGES) == set(TUNING_KEYS) - {"LaneCenteringSingleLine"}
    reader = LaneCenteringController(self.params, available=False)
    for key, (default, low, high) in TUNING_RANGES.items():
      assert self.params.get_default_value(key) == default and low <= default <= high
      for contents, used in ((b"nan", default), (b"inf", default), (b"-inf", default), (b"", default), (None, default), (b"not a number", default),
                             (b"1e308", high), (b"-1e308", low), (b"1e400", default), (str(low).encode(), low), (str(high).encode(), high)):
        with self.subTest(key=key, contents=contents):
          put_file(self.params, key, contents)
          assert tuning_value(key, self.params.get(key, return_default=True)) == used
          assert reader._float_param(key) == used, "the controller reads it the same way"
      put_folder(self.params, key)
      assert reader._float_param(key) == default
      put_file(self.params, key, None)
    for raw in (None, "x", [], object()):
      assert tuning_value("LaneCenteringGain", raw) == 0.6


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
    # asked again at each refresh and on each frame, on the clock of the camera frame it is about to run on
    clock = "lane_correction.cycle_time(meta_main.timestamp_eof)"
    assert source.count(f"blendful_switch.refresh({clock})") == 1 and source.count(f"blendful_enabled = blendful_switch.frame({clock})") == 1
    assert source.count(clock) == 3 and "time.monotonic()" not in source[source.index("blendful_switch = "):source.index("blendful_enabled = ")]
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

  # --- review follow-up: a statement dropped to make room must not leave a later one about its command unopposed

  def test_what_a_dropped_statement_said_still_stands(self):
    # A holds Blendful, says the first statement. Two statements about two other messages take both places. Then
    # one that calls A clean arrives. With the first forgotten there was nothing left to contradict it
    for between in ("their own messages", "no message"):
      with self.subTest(between=between):
        held = command(frame=1)
        others = [command(frame=i, curvature=0.002) for i in (2, 3)]
        proofs = CommandProofs()
        proofs.add(statement(held, blendful_history=True))
        assert not free(proofs, held)
        for about in others:
          proofs.add(statement(about, names=None if between == "their own messages" else 0))
        proofs.add(statement(held))
        assert not free(proofs, held), "a command said to hold Blendful was let through"
        for _ in range(3):
          proofs.add(statement(held))
          assert not free(proofs, held)
    # whatever the first one said: clean, then dropped, then said to hold Blendful, and clean again
    for first, later in itertools.product((False, True), repeat=2):
      held = command(frame=1)
      proofs = CommandProofs()
      proofs.add(statement(held, blendful_history=first))
      for i in (2, 3):
        proofs.add(statement(command(frame=i)))
      proofs.add(statement(held, blendful_history=later))
      proofs.add(statement(held))
      assert not free(proofs, held), (first, later)

  def test_nothing_older_than_a_dropped_statement_is_let_through(self):
    # every statement that names a dropped one's message or an older one is kept as unknown, in whatever order they come
    rng = random.Random(11)
    for case in range(300):
      commands = [command(frame=i, curvature=0.001 * i) for i in range(1, 7)]
      said: dict[int, set] = collections.defaultdict(set)
      everything, proofs = CommandProofs(), CommandProofs()
      with mock.patch.object(lane_correction, "PROOFS_KEPT", 10**9):
        everything = CommandProofs()
      asked = sorted(rng.sample(range(len(commands)), 3))
      events: list[tuple[str, int, bool | None]] = [("say", rng.randrange(len(commands)), rng.random() < 0.3) for _ in range(rng.randint(2, 9))]
      events += [("ask", i, None) for i in asked]
      rng.shuffle(events)
      order = iter(asked)
      for kind, i, blendful in events:
        if kind == "say":
          said[i].add(blendful)
          for cache in (everything, proofs):
            cache.add(statement(commands[i], blendful_history=blendful))
        else:
          i = next(order)  # commands are asked about in the order they were published
          bounded, unbounded = free(proofs, commands[i]), free(everything, commands[i])
          assert not bounded or unbounded, (case, events)
          assert unbounded == (said[i] == {False}), (case, events)

  def test_statements_in_the_order_the_model_process_sends_them_are_all_accepted(self):
    # rising log times, one statement before each command: the mark left by a dropped statement is always behind
    proofs = CommandProofs()
    for i in range(1, 200):
      sent = command(frame=i, curvature=0.0001 * i)
      proofs.add(statement(sent))
      assert free(proofs, sent), i
      assert proofs._forgotten < sent.logMonoTime
    assert len(proofs._proofs) == lane_correction.PROOFS_KEPT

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
