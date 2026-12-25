"""RivPilot: lane centering is the one optional steering correction, and it is added only to a command that holds
nothing but the model's own steering. The settings rule, what an earlier build's Blendful switch left in the store
counts for, what a start keeps, what the model process says about each command it publishes, and what controlsd
accepts as said about the command it reads."""
import collections
import fcntl
import itertools
import math
import multiprocessing
import os
import random
import re
import stat
import struct
import threading
import time
from typing import Any
from unittest import mock

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import custom, log
from openpilot.common.params import ParamKeyFlag, Params, UnknownKeyName
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (CENTERING, CENTERING_KEY, CONFIRMED, KEPT, KEYS, NONE, NOT_ON,
                                                                          NOT_SETTLED, REJECTED, RETIRED_KEY, TURNED_OFF, UNCONFIRMED,
                                                                          CommandHistory, CommandProofs, LaneCorrection,
                                                                          centering_selected, held_off, publish_command, read_back,
                                                                          read_back_value, read_switches, selected, selection,
                                                                          selection_lock, settle_at_start, stamp_command, store_value,
                                                                          stored, turn_off, turn_on)
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import BusyOnceWritten, SwitchFiles, hold_store, leave, put_file, \
                                                                             put_folder, put_link, store_busy, store_pair, \
                                                                             store_switch, values_folder


class FakeParams(SwitchFiles):
  """A stand-in store. The pair is files, as it is read: what an earlier build left of its Blendful switch, and
  lane centering's own. `unreadable` ones are something no value can be read from."""
  def __init__(self, retired=False, centering=True, unreadable=()):
    self.keep({RETIRED_KEY: retired, CENTERING_KEY: centering}, unreadable)
    self.writes = 0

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
  before its command, naming the command's own log time unless told otherwise. `blendful_history`: as a model
  process of a build that had Blendful said of a command that held some of it. No process of this build says it,
  and a log of such a build still holds it."""
  sp = messaging.new_message('modelDataV2SP')
  sp.valid = valid
  sp.logMonoTime = model_v2_msg.logMonoTime - 1 if log_time is None else log_time
  stamp_command(sp.modelDataV2SP, model_v2_msg.modelV2, model_v2_msg.logMonoTime if names is None else names)
  if blendful_history:
    sp.modelDataV2SP.command.laneCorrection = LaneCorrection.blendful
  return sp


def free(proofs, model_v2_msg) -> bool:
  """controlsd asking about the command in a message it read."""
  return proofs.says_none(model_v2_msg.modelV2, model_v2_msg.logMonoTime)


def restarted(model_v2_msg):
  """What a model process started later publishes when it reuses that message's frame id, frame timestamp and
  curvature: the same contents in another message, made later."""
  return command(model_v2_msg.modelV2.frameId, model_v2_msg.modelV2.action.desiredCurvature, model_v2_msg.modelV2.timestampEof)


def raw(params, key: str) -> bytes | None:
  """That setting's file as it is: None when there is none."""
  try:
    with open(os.path.join(values_folder(params), key), "rb") as f:
      return f.read()
  except FileNotFoundError:
    return None


def raw_or_none(params, key: str) -> bytes | None:
  """The same, with None for anything that is not a file that can be read."""
  try:
    return raw(params, key)
  except OSError:
    return None


class TestSettings(OpenpilotTestCase):
  def test_only_a_plain_on_beside_a_plain_off_selects_lane_centering(self):
    values = (True, False, None, 1, 0, "1", "0", b"1", 1.0)
    for retired, centering in itertools.product(values, repeat=2):
      with self.subTest(retired=retired, centering=centering):
        assert selected(retired, centering) == (CENTERING if centering is True and retired is False else NONE)
    assert {selected(retired, centering) for retired, centering in itertools.product(values, repeat=2)} == {CENTERING, NONE}, \
           "nothing in this build is selected by the leftover"

  def test_each_stored_pair(self):
    for retired, centering, expected in ((False, True, CENTERING), (True, False, NONE), (True, True, NONE), (False, False, NONE)):
      with self.subTest(retired=retired, centering=centering):
        params = FakeParams(retired, centering)
        assert selection(params) == expected
        assert centering_selected(params) == (expected == CENTERING)
        assert held_off(params) == (retired and centering)

  def test_a_setting_that_cannot_be_read_selects_nothing(self):
    for unreadable in ((RETIRED_KEY,), (CENTERING_KEY,), (RETIRED_KEY, CENTERING_KEY)):
      for retired, centering in itertools.product((True, False), repeat=2):
        with self.subTest(unreadable=unreadable, retired=retired, centering=centering):
          params = FakeParams(retired, centering, unreadable)
          assert None in stored(params)
          assert selection(params) == NONE
          assert not centering_selected(params)
          # on, beside a leftover that is not known to be off: held off until a start has settled it
          assert held_off(params) == (centering and CENTERING_KEY not in unreadable)

  def test_a_value_that_is_not_a_bool_selects_nothing(self):
    for bad in (None, 1, "1", b"1"):
      for key, other in ((RETIRED_KEY, CENTERING_KEY), (CENTERING_KEY, RETIRED_KEY)):
        with self.subTest(bad=bad, key=key):
          params = FakeParams(retired=False, centering=False)
          params.values[other] = key == RETIRED_KEY  # what would select lane centering, were the bad one a plain value
          params.values[key] = bad
          assert selection(params) == NONE

  def test_the_real_store_has_no_blendful_and_lane_centering_only_where_it_was_stored_on(self):
    # A fresh install, or a store a build without lane centering has cleaned out: nothing is selected
    params = Params()
    assert params.get_default_value(CENTERING_KEY) is False
    for ask in (params.get, params.get_bool, params.remove, params.get_default_value, params.get_type,
                lambda key: params.put_bool(key, True), lambda key: params.put(key, True)):
      with self.assertRaises(UnknownKeyName):  # the store has no such setting: nothing reads it, nothing stores it
        ask(RETIRED_KEY)
    assert RETIRED_KEY.encode() not in params.all_keys() and CENTERING_KEY.encode() in params.all_keys()
    assert not os.path.lexists(params.get_param_path(CENTERING_KEY)) and raw(params, RETIRED_KEY) is None
    assert stored(params) == (False, False) and selection(params) == NONE and not held_off(params)
    # What an earlier build left, on, beside a lane centering that was never stored: nothing. This build runs
    # nothing for the leftover, and a device that had Blendful on has not chosen lane centering
    leave(params, True)
    assert stored(params) == (True, False) and selection(params) == NONE and not centering_selected(params) and not held_off(params)
    # Both stored on, where an earlier build ran neither: neither here. Nothing is rewritten to settle it by a read
    params.put_bool(CENTERING_KEY, True, block=True)
    assert stored(params) == (True, True) and selection(params) == NONE and held_off(params) and not centering_selected(params)
    assert raw(params, RETIRED_KEY) == b"1" and raw(params, CENTERING_KEY) == b"1"
    params.put_bool(CENTERING_KEY, False, block=True)
    assert selection(params) == NONE
    # lane centering only by its own stored on, beside a leftover that is off or not there
    leave(params, False)
    assert selection(params) == NONE
    params.put_bool(CENTERING_KEY, True, block=True)
    assert stored(params) == (False, True) and selection(params) == CENTERING and centering_selected(params) and not held_off(params)
    leave(params, None)
    assert stored(params) == (False, True) and centering_selected(params)

  def test_nothing_here_writes_a_setting(self):
    for retired, centering in itertools.product((True, False), repeat=2):
      params = FakeParams(retired, centering)
      before = dict(params.values)
      centering_selected(params)
      held_off(params)
      selection(params)
      stored(params)
      lane_correction.Selection(params, 5, 0.0).ask(1.0)
      assert params.writes == 0 and params.values == before
    params = Params()
    store_pair(params, True, True)
    before = {name: raw(params, name) for name in os.listdir(values_folder(params))}
    for read in (centering_selected, held_off, selection, stored, lane_correction.snapshot):
      read(params)
    assert before == {name: raw(params, name) for name in os.listdir(values_folder(params))}, "a read settles nothing: a start does"


class WrittenByAnotherThread:
  """The real store, read by this thread while another thread writes it. After each read of one of the pair's
  files the writer is handed the next of `batches` to store, one setting at a time, and the reader waits for it:
  until it has stored them, or for `patience` when something keeps it from storing. `held` is every pair the store
  has held, in order. `landed` is how many of the writes had been stored when the reader stopped waiting for them."""
  def __init__(self, batches, patience=0.1):
    self.params = Params()
    self.batches = [list(batch) for batch in batches]
    self.patience = patience
    self.now = dict(zip(KEYS, stored(self.params), strict=True))
    self.held = [(self.now[RETIRED_KEY], self.now[CENTERING_KEY])]
    self.landed = 0
    self.writers: list[threading.Thread] = []
    self._read = lane_correction._switch
    self._hook = mock.patch.object(lane_correction, "_switch", self._switch)
    self._hook.start()

  def _switch(self, values, key):
    value = self._read(values, key)
    if key in KEYS and self.batches:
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
      store_switch(store, key, value)
      self.now[key] = value
      self.held.append((self.now[RETIRED_KEY], self.now[CENTERING_KEY]))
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
  """The pair a process acts on is one the store held at one moment, whatever is written while it is read. The
  leftover is written by nothing in this build. Whatever does write it, an installer putting old settings back
  through a store that still has the setting, is a writer like any other to a read."""

  def _store(self, retired, centering):
    store_pair(Params(), retired, centering)

  def test_four_writes_inside_one_read_select_nothing_that_was_never_stored(self):
    # Both off. The leftover is read as off. Both are turned on. Lane centering is read as on. Both are turned off
    # again. The leftover, read a second time, is off as before. Off and on, lane centering selected, was never stored
    for first, second, never in ((RETIRED_KEY, CENTERING_KEY, (False, True)), (CENTERING_KEY, RETIRED_KEY, (True, False))):
      for read in (stored, selection, centering_selected, held_off):
        with self.subTest(first=first, read=read.__name__):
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
    # The same from both on: on, [both off], off, [both on], on again would be the leftover off and lane centering on
    for first, second, never in ((RETIRED_KEY, CENTERING_KEY, (True, False)), (CENTERING_KEY, RETIRED_KEY, (False, True))):
      with self.subTest(first=first):
        self._store(True, True)
        store = WrittenByAnotherThread([[(first, False), (second, False)], [(second, True), (first, True)]])
        pair = stored(store)
        store.finish()
        assert never not in store.held and pair in store.held, f"read {pair}, which the store never held"
        self._store(True, True)
        store = WrittenByAnotherThread([[(first, False), (second, False)], [(second, True), (first, True)]])
        assert not centering_selected(store)
        store.finish()

  def test_whatever_is_handed_over_during_a_read_waits_until_it_is_over(self):
    # Any writes of either of the pair, by a writer that takes no lock of ours, handed over after each of the two
    # reads: the pair read is the one stored when the read began, and every write is stored after it
    rng = random.Random(7)
    writes = [(key, value) for key in KEYS for value in (True, False)]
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
    known = 1 - KEYS.index(key)
    assert read_switches(params, (key,)) == (None,)
    pair = lane_correction.snapshot(params)
    assert pair is not None and pair[KEYS.index(key)] is None and isinstance(pair[known], bool)
    assert stored(params) == pair and selection(params) == NONE
    assert not centering_selected(params)
    assert lane_correction.centering_choice(pair) == (False, False), "not selected, and not plainly turned off either"
    assert None in lane_correction.Selection(params, 100, 0.0).pair
    if key == RETIRED_KEY:
      before = raw(params, CENTERING_KEY)
      assert turn_on(params) == REJECTED and raw(params, CENTERING_KEY) == before, "not known is not off"
    assert not read_back(params, key, True) and not read_back(params, key, False)

  def test_a_switch_that_cannot_be_read_is_not_its_default_and_not_off(self):
    # Through the store, a value that cannot be read is given as if it had never been stored: as its default, off.
    # A leftover taken for off would let lane centering be turned on, and run, beside a value nobody could read
    params = Params()
    ran = set()
    for key, other in ((CENTERING_KEY, RETIRED_KEY), (RETIRED_KEY, CENTERING_KEY)):
      for how in self.UNREADABLE:
        for value in (False, True):
          with self.subTest(key=key, how=how, other=value):
            self._store(False, False)
            store_switch(params, other, value)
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
    assert stored(params) == (False, None)
    put_file(params, CENTERING_KEY, b"0")

  def test_a_switch_that_holds_anything_but_a_plain_1_or_0_is_not_known(self):
    # The store reads every value that is not exactly 1 as off. Off is a statement: a leftover read as off from a
    # file holding something else, beside lane centering on, would select lane centering
    params = Params()
    for key, other in ((RETIRED_KEY, CENTERING_KEY), (CENTERING_KEY, RETIRED_KEY)):
      for contents in self.MALFORMED:
        for value in (False, True):
          with self.subTest(key=key, contents=contents[:8], other=value):
            self._store(False, False)
            store_switch(params, other, value)
            put_file(params, key, contents)
            self._selects_nothing(params, key)
    self._store(False, True)
    put_file(params, RETIRED_KEY, b"2")
    assert stored(params) == (None, True) and not centering_selected(params) and held_off(params)
    put_file(params, CENTERING_KEY, b"2")
    assert params.get_bool(CENTERING_KEY) is False and params.get(CENTERING_KEY, return_default=True) is False, "as the store reads it"
    # exactly 1 and exactly 0 are the two values, however they got there
    for retired, centering in itertools.product((b"0", b"1"), repeat=2):
      put_file(params, RETIRED_KEY, retired)
      put_file(params, CENTERING_KEY, centering)
      assert stored(params) == (retired == b"1", centering == b"1")
      assert stored(params)[1] == params.get_bool(CENTERING_KEY)

  def test_an_empty_switch_is_not_known(self):
    # An empty file is what a write cut short leaves. The store gives it as never stored, which is off. It is not
    # known here: not on, and for the leftover not an off that lets lane centering run
    params = Params()
    for key, other in ((RETIRED_KEY, CENTERING_KEY), (CENTERING_KEY, RETIRED_KEY)):
      for value in (False, True):
        with self.subTest(key=key, other=value):
          self._store(False, False)
          store_switch(params, other, value)
          put_file(params, key, b"")
          self._selects_nothing(params, key)
    self._store(False, False)
    put_file(params, CENTERING_KEY, b"")
    assert params.get(CENTERING_KEY, return_default=True) is False, "as the store reads it"
    assert stored(params) == (False, None) and not centering_selected(params)
    leave(params, True)
    assert stored(params) == (True, None) and selection(params) == NONE

  def test_a_switch_never_stored_is_off_and_only_when_the_values_were_opened(self):
    params = Params()
    for retired, centering in itertools.product((None, False, True), repeat=2):
      with self.subTest(retired=retired, centering=centering):
        self._store(retired, centering)
        assert os.path.lexists(os.path.join(values_folder(params), RETIRED_KEY)) != (retired is None)
        assert os.path.lexists(params.get_param_path(CENTERING_KEY)) != (centering is None)
        expected = (False if retired is None else retired, False if centering is None else centering)
        assert stored(params) == expected == lane_correction.snapshot(params)
        assert selection(params) == selected(*expected)
        assert centering_selected(params) == (centering is True and not retired), "only by its own stored on"
    self._store(None, None)
    assert stored(params) == (False, False) and selection(params) == NONE, "a fresh install: nothing"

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

    # Never stored is off whatever is declared, or was declared by the build that last ran: no default, of this
    # build or of another, turns lane centering on, and none stands in for the leftover
    class Declares:
      def __init__(self, declares):
        self.declares = declares

      def get_param_path(self, key=""):
        return params.get_param_path(key)

      def get_default_value(self, key):
        if isinstance(self.declares, Exception):
          raise self.declares
        return self.declares

    for declares in (None, True, b"1", "1", 1, 0, False, OSError("no defaults to be had")):
      assert stored(Declares(declares)) == (False, False) and selection(Declares(declares)) == NONE, declares
      assert not centering_selected(Declares(declares))
    params.put_bool(CENTERING_KEY, True, block=True)
    assert stored(Declares(False)) == (False, True) and centering_selected(Declares(False)), "stored on is on"
    params.remove(CENTERING_KEY)

  def test_a_read_that_fails_does_not_wait_and_a_busy_store_is_nothing_else(self):
    # The two are told apart: None is a write in progress and nothing else, and only that is ever waited for
    params = Params()
    self._store(False, True)
    with store_busy(params):
      assert lane_correction.snapshot(params) is None and read_switches(params, (RETIRED_KEY,)) is None
    put_folder(params, RETIRED_KEY)
    start = time.monotonic()
    assert lane_correction.snapshot(params, 5.0) == (None, True) and time.monotonic() - start < 1.0
    with store_busy(params):
      assert lane_correction.snapshot(params) is None, "busy comes first: nothing is read while a write is in progress"
    put_file(params, RETIRED_KEY, b"0")
    assert stat.S_ISREG(os.stat(os.path.join(values_folder(params), RETIRED_KEY)).st_mode) and stored(params) == (False, True)

  def test_the_lock_taken_is_the_one_every_store_write_holds(self):
    # What makes the pair one moment's: the store's writers wait for the lock the read holds. Held here as the read
    # holds it, a put, a remove, a put of some other key and the cleanup that deletes the leftover all wait, and go
    # through once it is given up
    params = Params()
    self._store(True, False)
    path = os.path.join(lane_correction._store_root(params), lane_correction.STORE_LOCK_NAME)
    assert os.path.isfile(path), "the store's own lock file, made when it stored a value"

    def values():
      return [raw(params, RETIRED_KEY), *(params.get(key, return_default=True) for key in (CENTERING_KEY, "LaneCenteringSingleLine", "IsMetric"))]

    changes = {
      "a put": lambda store: store.put_bool(CENTERING_KEY, True, block=True),
      "a remove": lambda store: store.remove(CENTERING_KEY),
      "a put of another key": lambda store: store.put_bool("IsMetric", not params.get_bool("IsMetric"), block=True),
      "a put that does not wait for its result": lambda store: store.put_bool("LaneCenteringSingleLine", True),
      "the cleanup of files the store has no setting for": lambda store: store.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START),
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
    assert raw(params, RETIRED_KEY) is None, "the cleanup deleted the leftover: the store has no setting of that name"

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
      assert selection(params) == NONE and not centering_selected(params) and not held_off(params)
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
    assert selection(NoFolder()) == NONE and not centering_selected(NoFolder()), "what the store's own reads say is not asked"

    class Gone(NoFolder):
      def get_param_path(self, key=""):
        return "/no/such/folder/d"

    assert lane_correction.snapshot(Gone()) == (None, None) == stored(Gone()) and selection(Gone()) == NONE

  def test_what_controlsd_takes_from_each_pair(self):
    # selected: lane centering on and the leftover off. Plainly off: both read, and both off. Nothing else is either
    for retired, centering in itertools.product((True, False, None), repeat=2):
      assert lane_correction.centering_choice((retired, centering)) == (retired is False and centering is True,
                                                                        retired is False and centering is False)
    for retired, centering in itertools.product((True, False, None, 0, 1, "1"), repeat=2):
      pair = stored(FakeParams(retired, centering))
      assert pair == (retired if isinstance(retired, bool) else None, centering if isinstance(centering, bool) else None)
    for unreadable in ((RETIRED_KEY,), (CENTERING_KEY,), (RETIRED_KEY, CENTERING_KEY)):
      for retired, centering in itertools.product((True, False), repeat=2):
        assert lane_correction.centering_choice(stored(FakeParams(retired, centering, unreadable))) == (False, False)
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

    def leftover_is_a_folder():
      put_folder(params, RETIRED_KEY)
      return lambda: put_file(params, RETIRED_KEY, b"0")

    def leftover_is_on():
      put_file(params, RETIRED_KEY, b"1")
      return lambda: put_file(params, RETIRED_KEY, None)

    def switch_is_empty():
      put_file(params, CENTERING_KEY, b"")
      return lambda: put_file(params, CENTERING_KEY, b"1")

    for break_it in (no_folder, folder_is_a_file, no_lock_file, leftover_is_a_folder, leftover_is_on, switch_is_empty):
      with self.subTest(break_it.__name__):
        self._store(False, True)
        chosen = lane_correction.Selection(params, 10**6, 0.0, seconds=10.0**6)
        assert chosen.pair == (False, True)
        mend = break_it()
        try:
          start = time.monotonic()
          assert lane_correction.snapshot(params) is not None, "not a store that is busy"
          assert lane_correction.snapshot(params, 5.0) is not None and time.monotonic() - start < 1.0, "and not waited for"
          chosen.ask(1.0)
          assert chosen.owed == 0 and chosen.pair != (False, True) and selected(*chosen.pair) == NONE
          assert lane_correction.centering_choice(chosen.pair) == (False, False), "and not a plain off that is eased out"
          assert selection(params) == NONE and not centering_selected(params)
        finally:
          mend()
        chosen.ask(2.0)
        assert chosen.pair == (False, True)

  def test_the_clock_is_recorded_in_a_replay_and_the_one_that_only_runs_forward_on_the_road(self):
    assert lane_correction.REPLAY == ("REPLAY" in os.environ)
    with mock.patch.object(lane_correction, "REPLAY", False):
      before = time.monotonic()
      assert before <= lane_correction.cycle_time(5_000_000_000) <= time.monotonic(), "whatever log time it is handed"
    with mock.patch.object(lane_correction, "REPLAY", True), \
         mock.patch.object(lane_correction.time, "monotonic", side_effect=AssertionError("a replay read the wall clock")):
      assert abs(lane_correction.cycle_time(5_000_000_000) - 5.0) < 1e-9 and lane_correction.cycle_time(0) == 0.0
      assert abs(lane_correction.cycle_time(5_010_000_000) - lane_correction.cycle_time(5_000_000_000) - 0.01) < 1e-9
    # played faster or slower than the drive, the pair last read stands in for the same recorded frames
    params = Params()
    self._store(False, True)
    for pause in (0.0, 0.001):
      with mock.patch.object(lane_correction, "REPLAY", True):
        eof = 90_000_000_000
        chosen = lane_correction.Selection(params, 20, lane_correction.cycle_time(eof))
        with store_busy(params):
          chosen.ask(lane_correction.cycle_time(eof))
          stood = []
          for _ in range(40):
            eof += 60_000_000  # as recorded: a little slower than the twenty frames a second the frame limit allows for
            time.sleep(pause)
            chosen.frame(lane_correction.cycle_time(eof))
            stood.append(chosen.pair == (False, True))
        assert stood == [True] * 16 + [False] * 24, (pause, stood)  # 0.96 s after the miss it stands, 1.02 s after it does not

  def test_a_reader_racing_a_writer_never_gets_a_pair_that_was_not_stored(self):
    # A writer going round the four writes as fast as the store lets it, and a reader taking pairs meanwhile, with
    # and without waiting. The store only ever holds three of the four pairs
    for first, second, never in ((RETIRED_KEY, CENTERING_KEY, (False, True)), (CENTERING_KEY, RETIRED_KEY, (True, False))):
      with self.subTest(first=first):
        self._store(False, False)
        stop = threading.Event()
        rounds = [0]

        def write(first=first, second=second, stop=stop, rounds=rounds):
          store = Params()
          while not stop.is_set():
            for key, value in ((first, True), (second, True), (second, False), (first, False)):
              store_switch(store, key, value)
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
  results.put((name, str(turn_on(store)), store.together))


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


class TestTurningItOn(OpenpilotTestCase):
  """A screen, a remote write and a backup being put back turn lane centering on through turn_on, in different
  processes, and nothing else stores it on."""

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
        outcome = turn_on(store)
        assert outcome == (CONFIRMED if allowed else REJECTED) and bool(outcome) == allowed
        assert self.params.get(CENTERING_KEY) is allowed and raw(self.params, CENTERING_KEY) == (b"1" if allowed else b"0")
        assert store.changes == ([("put_bool", CENTERING_KEY, True)] if allowed else []), "nothing else is ever stored by it"
        assert raw(self.params, RETIRED_KEY) == left, "the leftover is not written, and not removed: the next start settles it"
        if allowed:
          assert turn_on(self.params) == CONFIRMED and centering_selected(self.params), "on already: stored again, nothing changes"
        else:
          assert not centering_selected(self.params)
    for spoil in (lambda: put_folder(self.params, RETIRED_KEY), lambda: put_link(self.params, RETIRED_KEY, CENTERING_KEY),
                  lambda: put_link(self.params, RETIRED_KEY, "nowhere")):
      self.store(None, False)
      spoil()
      assert turn_on(self.params) == REJECTED and self.params.get(CENTERING_KEY) is False
    put_file(self.params, RETIRED_KEY, None)
    self.store(False, False)
    with store_busy(self.params), mock.patch.object(lane_correction, "WRITER_WAIT", 0.05):
      store = Watched(self.params)
      assert turn_on(store) == REJECTED and store.changes == [], "busy for as long as a writer waits: not known to be off"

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
    assert seen == [(False, False), (False, False)]
    with selection_lock(self.params):  # given up afterwards, both times
      pass
    assert os.path.exists(lock_file)

  def test_nothing_is_stored_when_it_cannot_be_done_safely(self):
    # the lock held elsewhere for longer than a writer waits
    with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.05), selection_lock(self.params):
      assert not turn_on(self.params)
    assert stored(self.params) == (False, False)
    assert turn_on(self.params)
    self.store(False, False)

    class Broken:
      def __init__(self, params, fail):
        self.params, self.fail = params, fail

      def __getattr__(self, name):
        if name == self.fail:
          raise OSError(name)
        return getattr(self.params, name)

    for fail in ("put_bool", "get_param_path"):  # the write failing, no place for the lock
      assert not turn_on(Broken(self.params, fail)), fail
      assert stored(self.params) == (False, False)
    put_folder(self.params, RETIRED_KEY)  # the leftover unreadable
    assert not turn_on(self.params) and self.params.get(CENTERING_KEY) is False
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
    assert not turn_on(store) and store.asked == [(CENTERING_KEY, True)] and stored(self.params) == (False, False)
    self.store(False, True)
    store = self.Dropped(self.params)
    assert not turn_off(store) and store.asked == [(CENTERING_KEY, False)] and stored(self.params) == (False, True)
    assert turn_off(self.params) and self.params.get(CENTERING_KEY) is False, "and one that lands is"

  def test_the_real_store_failing_to_write_is_not_reported_as_stored(self):
    # Something in the way of the value's file that the store cannot replace: its write fails, and it says nothing
    with self.subTest(way="a folder where the file goes"):
      put_folder(self.params, CENTERING_KEY)
      self.params.put_bool(CENTERING_KEY, True, block=True)  # the store's own write: no error, and nothing stored
      assert os.path.isdir(self.params.get_param_path(CENTERING_KEY))
      assert not turn_on(self.params) and not turn_off(self.params)
      assert os.path.isdir(self.params.get_param_path(CENTERING_KEY))
      put_file(self.params, CENTERING_KEY, b"0")
      assert turn_on(self.params) and stored(self.params) == (False, True)
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    with self.subTest(way="values that may not be written"):
      self.store(False, False)
      os.chmod(folder, 0o555)
      try:
        assert not turn_on(self.params)
        assert stored(self.params) == (False, False)
      finally:
        os.chmod(folder, 0o775)
      assert turn_on(self.params)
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
        assert turn_off(store) == CONFIRMED and store.changes == [("put_bool", CENTERING_KEY, False)]
        assert self.params.get(CENTERING_KEY) is False and raw(self.params, RETIRED_KEY) == left
        assert turn_off(self.params), "off already: stored again, nothing changes"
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
    assert turn_off(self.params, lambda: True) and self.params.get(CENTERING_KEY) is False

  def test_the_stores_read_lock_is_not_held_while_a_value_is_written(self):
    # A write needs the store's lock to itself. Held here across one, shared, the write would never finish
    for change in (turn_on, turn_off):
      self.store(False, False)
      done = []
      writer = threading.Thread(target=lambda change=change, done=done: done.append(change(self.params)))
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
    # check is the only thing that can see it, so it is asked after that read and straight before the write
    order: list[tuple] = []
    parked = [True]
    read, put_bool = lane_correction.read_switches, Params.put_bool

    def reading(params, keys, wait=0.0):
      held = read(params, keys, wait)
      order.append(("read", keys, wait))
      parked[0] = False  # the drive starts during the wait: after what was read, before the write
      return held

    def still_parked():
      order.append(("asked", parked[0]))
      return parked[0]

    def writing(params, name, value, block=False):
      order.append(("write", name, value))
      put_bool(params, name, value, block)

    with mock.patch.object(lane_correction, "read_switches", reading), mock.patch.object(Params, "put_bool", writing):
      assert turn_on(self.params, still_parked) == REJECTED
      # one reading, of the leftover, and then the caller's check: last, and no write after it
      assert order == [("read", (RETIRED_KEY,), lane_correction.WRITER_WAIT), ("asked", False)]
      assert stored(self.params) == (False, False), "nothing was stored"
      # turning it off waits for nothing before the check, and the write comes straight after it
      parked[0] = True
      self.params.put_bool(CENTERING_KEY, True, block=True)
      del order[:]
      assert turn_off(self.params, still_parked) == CONFIRMED and order == [("asked", True), ("write", CENTERING_KEY, False)]
      parked[0] = False
      assert turn_off(self.params, still_parked) == REJECTED and order[2:] == [("asked", False)]
    # with no drive starting: read, asked, written, in that order
    self.store(False, False)
    del order[:]
    parked[0] = True

    def only_reading(params, keys, wait=0.0):
      order.append(("read", keys, wait))
      return read(params, keys, wait)

    with mock.patch.object(lane_correction, "read_switches", only_reading), mock.patch.object(Params, "put_bool", writing):
      assert turn_on(self.params, still_parked) == CONFIRMED
    assert order == [("read", (RETIRED_KEY,), lane_correction.WRITER_WAIT), ("asked", True), ("write", CENTERING_KEY, True)]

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
    assert turn_on(store) == REJECTED and store.asked == [(key, True)], "a turning on that never landed is not on"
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
        outcome = change(store)
        assert self.params.get(CENTERING_KEY) is value, "it landed"
        assert outcome == UNCONFIRMED and not outcome, "and is called neither saved nor not saved"
        store.settle()
        assert read_back(self.params, CENTERING_KEY, value) == CONFIRMED
        # another writer that is done in less than a writer waits is waited out
        self.store(False, not value)
        store = BusyOnceWritten(self.params, 0.05)
        assert change(store) == CONFIRMED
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
        results[name] = turn_on(stores[name])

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


class TestAtAStart(OpenpilotTestCase):
  """settle_at_start, which the manager runs at every start before the store deletes the files it has no setting
  for: lane centering stays on only as the whole configuration an earlier build ran it with, and nothing at a
  start ever stores it on."""

  SPOILED_NUMBERS = (b"", b"abc", b"nan", b"inf", b"-inf", b"0.3x", b"1" * 65)
  SPOILED_SWITCHES = (b"", b"2", b"true", b"1\n")
  LEFT_UNREADABLE = (b"", b"2", b"1\n", b"0\n", b"00", b"off", b"\x00")

  def setup_method(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS, TUNING_KEYS
    self.params = Params()
    self.tuning = TUNING_KEYS
    assert set(TUNING_KEYS) == set(TUNING) and len(TUNING_KEYS) == 7 and set(PARAM_KEYS) == {CENTERING_KEY, *TUNING_KEYS}

  def configure(self, retired, centering, missing=(), spoiled=None):
    """The store as a start finds it: the leftover, the switch (bytes for something that is no plain value), and
    lane centering's seven own settings, each as somebody set it and none at its default, but for those `missing`
    or `spoiled`."""
    for key, (default, value, held) in TUNING.items():
      if key in missing:
        self.params.remove(key)
      elif raw_or_none(self.params, key) != held:
        self.params.put(key, value, block=True)
        assert raw(self.params, key) == held and value != default
    for key, contents in (spoiled or {}).items():
      put_file(self.params, key, contents)
    store_pair(self.params, retired, centering if centering is None or isinstance(centering, bool) else None)
    if isinstance(centering, bytes):
      put_file(self.params, CENTERING_KEY, centering)

  def files(self):
    folder = values_folder(self.params)
    return {name: raw(self.params, name) for name in os.listdir(folder) if os.path.isfile(os.path.join(folder, name))}

  def settle(self, params=None):
    """One start's step, with what it asked the store to change."""
    store = Watched(self.params if params is None else params)
    return settle_at_start(store, self.tuning), store.changes

  def test_kept_only_as_the_whole_configuration_it_ran_with(self):
    # The switch exactly on, the leftover not there or exactly off, and all seven of its own settings stored as
    # readable values: what an earlier build ran lane centering with. All eight are left byte for byte
    eight = {CENTERING_KEY: b"1", **{key: held for key, (_, _, held) in TUNING.items()}}
    assert eight["LaneCenteringOffset"] == b"0.29" and len(eight) == 8
    for retired in (None, False):
      with self.subTest(retired=retired):
        self.configure(retired, True)
        before = self.files()
        assert {key: before[key] for key in eight} == eight
        for _ in range(3):  # and at every start after it
          assert self.settle() == (KEPT, [])
          assert self.files() == before
          assert centering_selected(self.params) and not held_off(self.params)
    # at their defaults they are as much a configuration: a stored default is a stored value like any other
    for key, (default, _, _) in TUNING.items():
      self.params.put(key, default, block=True)
    assert self.settle() == (KEPT, []) and centering_selected(self.params)

  def test_on_beside_a_leftover_that_is_on_is_turned_off(self):
    # Both stored on: an earlier build ran neither, or, where it did not look, both. Neither is a choice of lane
    # centering alone. Off is stored, its own settings and the leftover are left as they are
    self.configure(True, True)
    before = self.files()
    assert held_off(self.params) and not centering_selected(self.params)
    assert self.settle() == (TURNED_OFF, [("put_bool", CENTERING_KEY, False)])
    assert self.files() == before | {CENTERING_KEY: b"0"} and raw(self.params, RETIRED_KEY) == b"1"
    assert not centering_selected(self.params) and not held_off(self.params)
    assert self.settle() == (NOT_ON, []), "a second start finds nothing to do"
    assert self.files() == before | {CENTERING_KEY: b"0"}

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
        assert self.settle() == (TURNED_OFF, [("put_bool", CENTERING_KEY, False)])
        assert raw(self.params, CENTERING_KEY) == b"0" and not centering_selected(self.params)
        assert {key: raw(self.params, key) for key in TUNING} == {key: held for key, (_, _, held) in TUNING.items()}
        assert self.settle() == (NOT_ON, [])
    put_file(self.params, RETIRED_KEY, None)

  def test_a_switch_that_survived_on_its_own_is_turned_off(self):
    # On, with no leftover in the way, and one of its own settings missing or not a readable value: not the
    # configuration anything ran with. Intent is never inferred from the switch alone
    cases: list[tuple[tuple, dict]] = [((key,), {}) for key in TUNING] + [(tuple(TUNING), {}), (("LaneCenteringOffset", "LaneCenteringGain"), {})]
    for key, (default, _, _) in TUNING.items():
      cases += [((), {key: contents}) for contents in (self.SPOILED_SWITCHES if isinstance(default, bool) else self.SPOILED_NUMBERS)]
    for retired in (None, False):
      for missing, spoiled in cases:
        with self.subTest(retired=retired, missing=missing, spoiled=spoiled):
          self.configure(retired, True, missing, spoiled)
          before = self.files()
          assert not set(missing) & set(before)
          assert self.settle() == (TURNED_OFF, [("put_bool", CENTERING_KEY, False)])
          assert self.files() == before | {CENTERING_KEY: b"0"}, "nothing of its own settings is put there, changed or removed"
          assert not centering_selected(self.params)
          assert self.settle() == (NOT_ON, [])
    for way in ("a folder", "a link"):
      with self.subTest(way=way):
        self.configure(False, True)
        if way == "a folder":
          put_folder(self.params, "LaneCenteringOffset")
        else:
          put_file(self.params, "elsewhere", b"0.29")
          put_link(self.params, "LaneCenteringOffset", "elsewhere")
        assert self.settle() == (TURNED_OFF, [("put_bool", CENTERING_KEY, False)]) and not centering_selected(self.params)
        put_file(self.params, "LaneCenteringOffset", None)
    # a store that cannot say what type a setting is has verified nothing
    self.configure(False, True)

    class NoTypes(Watched):
      def cpp2python(self, key, value):
        raise UnknownKeyName(key)

    store = NoTypes(self.params)
    assert settle_at_start(store, self.tuning) == TURNED_OFF and store.changes == [("put_bool", CENTERING_KEY, False)]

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
    # A link is not followed, so what the switch holds is not known. Beside a whole configuration with no leftover
    # it is left: it is not on to anything that reads it. Anywhere else it may hold on, and is replaced by off
    elsewhere = os.path.join(os.path.dirname(values_folder(self.params)), "elsewhere")
    with open(elsewhere, "wb") as f:
      f.write(b"1")
    path = self.params.get_param_path(CENTERING_KEY)
    for retired, missing, left in ((None, (), True), (False, (), True), (True, (), False), (b"2", (), False), (None, ("LaneCenteringGain",), False)):
      with self.subTest(retired=retired, missing=missing):
        self.configure(retired, None, missing)
        put_link(self.params, CENTERING_KEY, elsewhere)
        assert read_switches(self.params, (CENTERING_KEY,)) == (None,) and not centering_selected(self.params)
        outcome, changes = self.settle()
        if left:
          assert (outcome, changes) == (NOT_ON, []) and os.path.islink(path)
        else:
          assert (outcome, changes) == (TURNED_OFF, [("put_bool", CENTERING_KEY, False)])
          assert not os.path.islink(path) and raw(self.params, CENTERING_KEY) == b"0"
        assert not centering_selected(self.params)
        put_file(self.params, CENTERING_KEY, None)
    with open(elsewhere, "rb") as f:
      assert f.read() == b"1", "what the link led to is not written through it"

  def test_nothing_at_a_start_stores_it_on(self):
    # Every state of the pair with its own settings whole or not: the only things ever asked of the store are off,
    # or the switch removed, and it reads on afterwards only where it was kept
    states = (None, False, True, b"", b"2")
    for retired, centering, missing in itertools.product(states, states, ((), ("LaneCenteringOffset",), tuple(TUNING))):
      with self.subTest(retired=retired, centering=centering, missing=missing):
        self.configure(retired, centering, missing)
        outcome, changes = self.settle()
        assert set(changes) <= {("put_bool", CENTERING_KEY, False), ("remove", CENTERING_KEY)}
        kept = centering is True and retired in (None, False) and not missing
        assert (outcome == KEPT) == kept and outcome in (KEPT, NOT_ON, TURNED_OFF)
        assert (lane_correction.stored_now(self.params, CENTERING_KEY) is True) == kept
        assert centering_selected(self.params) == kept
        assert outcome != TURNED_OFF or centering is True, "only a switch that was on is turned off"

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
    # Why the order matters. The cleanup alone, on both stored on, would leave lane centering on by itself: a
    # selection nobody made
    self.configure(True, True)
    assert not centering_selected(self.params)
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
    assert centering_selected(self.params), "the cleanup by itself would turn it on"

  def test_a_store_that_cannot_be_read_keeps_nothing_on(self):
    # Busy for as long as a start waits, with a whole configuration stored: what cannot be verified is not kept
    self.configure(False, True)
    with mock.patch.object(lane_correction, "START_WAIT", 0.05):
      holder = hold_store(self.params, 0.4)
      start = time.monotonic()
      outcome, changes = self.settle()
      holder.join(10)
    assert (outcome, changes) == (TURNED_OFF, [("put_bool", CENTERING_KEY, False)]) and time.monotonic() - start < 5.0
    assert raw(self.params, CENTERING_KEY) == b"0"
    # inside the wait a start has, it is read
    assert lane_correction.START_WAIT == 2.0
    self.configure(False, True)
    holder = hold_store(self.params, 0.3)
    assert self.settle() == (KEPT, [])
    holder.join(10)

    # no folder of values to open, or none to be told of: nothing is verified, and nothing but off is asked for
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
        assert settle_at_start(store, self.tuning) == NOT_SETTLED
      assert store.changes == [("put_bool", CENTERING_KEY, False), ("remove", CENTERING_KEY)]
      assert not centering_selected(store), "and a reader of that store selects nothing"

  def test_where_off_cannot_be_stored_the_switch_is_removed(self):
    class Dropped(Watched):
      """A store whose writes do not land, and say nothing."""
      def put_bool(self, key, value, block=False):
        self.changes.append(("put_bool", key, value))

    class Stuck(Dropped):
      def remove(self, key):
        self.changes.append(("remove", key))

    class Raising(Watched):
      def put_bool(self, key, value, block=False):
        self.changes.append(("put_bool", key, value))
        raise OSError("no space left")

    for kind in (Dropped, Raising):
      self.configure(True, True)
      store = kind(self.params)
      assert settle_at_start(store, self.tuning) == TURNED_OFF
      assert store.changes == [("put_bool", CENTERING_KEY, False), ("remove", CENTERING_KEY)]
      assert raw(self.params, CENTERING_KEY) is None and stored(self.params) == (True, False), "not stored is off"
    # neither lands: not settled, and for as long as the leftover is there every reader holds lane centering off
    self.configure(True, True)
    store = Stuck(self.params)
    assert settle_at_start(store, self.tuning) == NOT_SETTLED
    assert store.changes == [("put_bool", CENTERING_KEY, False), ("remove", CENTERING_KEY)]
    assert raw(self.params, CENTERING_KEY) == b"1" and held_off(self.params) and not centering_selected(self.params)
    assert turn_on(self.params) == REJECTED
    if os.geteuid() == 0:
      return
    # the real store with values that may not be written: the cleanup cannot delete the leftover there either
    folder = os.path.realpath(values_folder(self.params))
    os.chmod(folder, 0o555)
    try:
      assert self.settle() == (NOT_SETTLED, [("put_bool", CENTERING_KEY, False), ("remove", CENTERING_KEY)])
      self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
      assert raw(self.params, RETIRED_KEY) == b"1" and not centering_selected(self.params)
    finally:
      os.chmod(folder, 0o775)
    assert self.settle() == (TURNED_OFF, [("put_bool", CENTERING_KEY, False)])

  def test_the_manager_settles_it_before_the_cleanup_and_never_fails_a_start_over_it(self):
    from openpilot.sunnypilot.system import params_migration
    from openpilot.system.manager import manager
    with open(manager.__file__) as f:
      source = f.read()
    init = source[source.index("def manager_init("):]
    assert init.count("settle_lane_centering(params)") == 1 and source.count("settle_lane_centering") == 2  # imported, and called once
    assert init.index("migrate_rivpilot(params)") < init.index("settle_lane_centering(params)") < init.index("params.clear_all(")
    # the manager's own step: the outcome, logged, and never an exception
    self.configure(True, True)
    assert params_migration.settle_lane_centering(self.params) == TURNED_OFF and raw(self.params, CENTERING_KEY) == b"0"
    self.configure(False, True)
    assert params_migration.settle_lane_centering(self.params) == KEPT and raw(self.params, CENTERING_KEY) == b"1"
    self.configure(True, False)
    assert params_migration.settle_lane_centering(self.params) == NOT_ON and raw(self.params, CENTERING_KEY) == b"0"
    # whatever goes wrong inside it, the start goes on, and lane centering is not left on unverified
    self.configure(False, True)
    with mock.patch.object(lane_correction, "settle_at_start", side_effect=RuntimeError("broken")):
      assert params_migration.settle_lane_centering(self.params) == "failed"
    assert raw(self.params, CENTERING_KEY) == b"0"

    class Broken:
      def __getattr__(self, name):
        raise OSError(name)

    assert params_migration.settle_lane_centering(Broken()) in ("failed", NOT_SETTLED)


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
  def test_a_process_keeps_nothing_but_the_last_log_time_it_named(self):
    history = CommandHistory()
    assert vars(history) == {"published": 0}, "no record of a correction: a model process of this build adds none"

  def test_a_model_process_of_this_build_only_ever_says_none_or_nothing(self):
    for curvature in (0.0, -0.0, 1e-9, 0.00123, -0.2, 1 / 3, float("nan")):
      cmd = command(curvature=curvature)
      for named in (True, False):
        sp = messaging.new_message('modelDataV2SP')
        stamp_command(sp.modelDataV2SP, cmd.modelV2, cmd.logMonoTime, named)
        assert sp.modelDataV2SP.command.laneCorrection == ("none" if named else "unknown")
    # the value a build that had Blendful used is still in the schema, so that its logs read, and nothing here sets it
    assert int(LaneCorrection.blendful) == 2 and int(LaneCorrection.none) == 1 and int(LaneCorrection.unknown) == 0
    with open(lane_correction.__file__) as f:
      source = f.read()
    assert "LaneCorrection.blendful" not in source and source.count("LaneCorrection.none") == 2  # said in one place, accepted in one

  def test_statement_names_the_message_bit_for_bit(self):
    for curvature in (0.0, -0.0, 1e-9, 0.00123, -0.2, 1 / 3):
      with self.subTest(curvature=curvature):
        cmd = command(frame=4_000_000_000, curvature=curvature, timestamp=2**63 + 5, log_time=2**62 + 7)
        sp = statement(cmd).modelDataV2SP
        assert sp.command.logMonoTime == cmd.logMonoTime == 2**62 + 7
        assert sp.command.frameId == cmd.modelV2.frameId == 4_000_000_000
        assert sp.command.timestampEof == cmd.modelV2.timestampEof == 2**63 + 5
        assert struct.pack('<f', sp.command.desiredCurvature) == struct.pack('<f', cmd.modelV2.action.desiredCurvature)
        assert sp.command.laneCorrection == "none"

  def test_a_message_that_says_nothing_reads_as_unknown(self):
    # an older build's modelDataV2SP, or one nothing was stamped into: unknown is the zero value of the field, and
    # no message is named
    assert int(LaneCorrection.unknown) == 0
    assert custom.ModelDataV2SP.Command.schema.fields['laneCorrection'].proto.slot.defaultValue.enum == 0
    empty = messaging.new_message('modelDataV2SP').modelDataV2SP
    assert empty.command.laneCorrection == "unknown" and empty.command.logMonoTime == 0
    with custom.ModelDataV2SP.from_bytes(custom.ModelDataV2SP.new_message().to_bytes()) as old:
      assert old.command.laneCorrection == "unknown" and old.command.logMonoTime == 0

  def test_the_fields_blendful_wrote_are_still_read_and_never_written(self):
    # Wire compatibility: a message a build with Blendful logged still decodes, field for field, with the schema of
    # this build. Nothing in this build sets any of them
    fields = custom.ModelDataV2SP.schema.fields
    slots = {name: fields[name].proto.ordinal.explicit for name in ("blendfulCurvature", "blendfulTrust", "modelCurvature",
                                                                    "blendfulGoingAround", "blendfulLeftProb", "blendfulRightProb",
                                                                    "blendfulLaneWidth", "command")}
    assert slots == {"blendfulCurvature": 3, "blendfulTrust": 4, "modelCurvature": 5, "blendfulGoingAround": 6, "blendfulLeftProb": 7,
                     "blendfulRightProb": 8, "blendfulLaneWidth": 9, "command": 10}
    old = custom.ModelDataV2SP.new_message(blendfulCurvature=0.25, blendfulTrust=0.5, modelCurvature=-0.125, blendfulGoingAround=True,
                                           blendfulLeftProb=0.75, blendfulRightProb=0.375, blendfulLaneWidth=3.5)
    old.command.laneCorrection = LaneCorrection.blendful
    with custom.ModelDataV2SP.from_bytes(old.to_bytes()) as read:
      assert (read.blendfulCurvature, read.blendfulTrust, read.modelCurvature, read.blendfulGoingAround, read.blendfulLeftProb,
              read.blendfulRightProb, read.blendfulLaneWidth) == (0.25, 0.5, -0.125, True, 0.75, 0.375, 3.5)
      assert read.command.laneCorrection == "blendful"
    # what this build publishes leaves every one of them at its zero value
    pm = FakePubMaster()
    sp = messaging.new_message('modelDataV2SP')
    sp.valid = True
    publish_command(pm, command(frame=9, curvature=0.004), sp, CommandHistory())
    with log.Event.from_bytes(pm.sent[0][1]) as sent:
      said = sent.modelDataV2SP
      assert (said.blendfulCurvature, said.blendfulTrust, said.modelCurvature, said.blendfulGoingAround, said.blendfulLeftProb,
              said.blendfulRightProb, said.blendfulLaneWidth) == (0.0, 0.0, 0.0, False, 0.0, 0.0, 0.0)

  def test_statement_is_sent_and_logged_before_its_command(self):
    pm = FakePubMaster()
    sp = messaging.new_message('modelDataV2SP')
    sp.valid = True
    cmd = command(frame=9, curvature=0.004)
    publish_command(pm, cmd, sp, CommandHistory())
    assert [service for service, _ in pm.sent] == ['modelDataV2SP', 'modelV2']
    with log.Event.from_bytes(pm.sent[0][1]) as first, log.Event.from_bytes(pm.sent[1][1]) as second:
      assert first.logMonoTime < second.logMonoTime
      assert first.modelDataV2SP.command.logMonoTime == second.logMonoTime
      assert first.modelDataV2SP.command.frameId == second.modelV2.frameId == 9
      assert first.modelDataV2SP.command.laneCorrection == "none"
      proofs = CommandProofs()
      proofs.add(first)
      assert proofs.says_none(second.modelV2, second.logMonoTime)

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
    # leaves each process only through publish_command, with the one history that process keeps, and neither
    # process has anything of Blendful left to run: the default model's, and the one that runs every other model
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
      assert "lendful" not in source and "modelCurvature" not in source, "nothing computes it, and none of its telemetry is set"
      assert source.count("command_history") == 2 and ".note(" not in source  # made once, used once
      assert 'get_bool("LaneCentering' not in source and "CENTERING_KEY" not in source, "lane centering is not the model process's to read"
    with open(stock.__file__) as f:
      source = f.read()
    assert "publish_command(pm, modelv2_send, mdv2sp_send, command_history)" in source
    assert source.count("command_history = CommandHistory()") == 1
    with open(tinygrad.__file__) as f:
      source = f.read()
    assert "lane_correction.publish_command(pm, modelv2_send, mdv2sp_send, command_history)" in source
    assert source.count("command_history = lane_correction.CommandHistory()") == 1
    used = set(re.findall(r"lane_correction\.(\w+)", source)) - {"py"}  # but for the file's name in a comment
    assert used == {"CommandHistory", "publish_command"}, "the model process uses nothing else of it: no switch, no store"
    # what the model's own output is turned into a command by takes nothing that could add to it
    import inspect
    made_by = inspect.signature(tinygrad.ModelState.get_action_from_model)
    assert list(made_by.parameters) == ["self", "model_output", "prev_action", "lat_action_t", "long_action_t", "v_ego", "lat_smoothing"]

  def test_nothing_of_blendful_is_left_to_run_draw_or_switch(self):
    # The files that computed it and drew it are gone, and nothing imports them or names its setting
    import openpilot
    root = os.path.dirname(os.path.abspath(openpilot.__file__))
    for gone in ("sunnypilot/modeld_v2/blendful.py", "selfdrive/ui/sunnypilot/onroad/blendful.py"):
      assert not os.path.lexists(os.path.join(root, gone)), gone
    with open(os.path.join(root, "common/params_keys.h")) as f:
      assert "Blendful" not in f.read(), "the store has no such setting"
    allowed = {  # the only places the name is still written out, and none of them runs or stores anything for it
      "sunnypilot/selfdrive/controls/lib/lane_correction.py",  # RETIRED_KEY, read to keep lane centering off beside it
    }
    quoted = []
    for folder, _, names in os.walk(root):
      if "/tests" in folder or "/test/" in folder + "/" or "/site-packages" in folder:
        continue
      for name in names:
        if name.endswith(".py") and not name.startswith("test_"):
          path = os.path.join(folder, name)
          with open(path, errors="replace") as f:
            source = f.read()
          if '"Blendful"' in source or "'Blendful'" in source or "BlendfulRenderer" in source or "import blendful" in source:
            quoted.append(os.path.relpath(path, root))
    assert set(quoted) == allowed, quoted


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
    assert proofs.says_none(cmd.as_reader().modelV2, cmd.as_reader().logMonoTime)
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
    # A model process said none about a command. A process started after it, in a log of a build that ran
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
    assert not proofs.says_none(cmd.modelV2, 0)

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
      assert not proofs.says_none(junk, cmd.logMonoTime)
    times: tuple[Any, ...] = (None, "now", -1, 0, math.nan)
    for junk in times:
      assert not proofs.says_none(cmd.modelV2, junk)


def _bits(model_v2_msg) -> bytes:
  return struct.pack('<f', model_v2_msg.modelV2.action.desiredCurvature)
