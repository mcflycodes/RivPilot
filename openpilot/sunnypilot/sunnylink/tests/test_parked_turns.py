"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

RivPilot: a backup being put back, or a remote request, stores everything it holds of lane centering in one turn
(lane_correction.Turn), and lane centering comes on from it only with the settings it holds. What another writer
does while it is at work, and what is left where it stops part way. Every interleaving is made by the test: the
writer is stopped at one named step, the other runs to its end, and the first goes on.
"""
import base64
import contextlib
import os
import threading
import time
from typing import Any
from unittest import mock

from opendbc.car.structs import car

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS, tuning_usable
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (CENTERING_KEY, CHOICE_KEY, CONFIRMED, HOLD_ENV, HOLD_KEY, KEPT, NOT_ON,
                                                                         REJECTED, TURNED_OFF, centering_selected, off_in_store, selection_lock,
                                                                         settle_at_start, store_value, stored, turn_off, turn_on)
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import PARKED, hold, is_held, leave, put_file, start_environment
from openpilot.sunnypilot.sunnylink import parked_only
from openpilot.sunnypilot.sunnylink.backups import manager as backup_manager
from openpilot.sunnypilot.sunnylink.backups.manager import BackupManagerSP
from openpilot.sunnypilot.sunnylink.parked_only import RemoteWriteRefused, schema_rules

OFFSET, GAIN, DEADBAND = "LaneCenteringOffset", "LaneCenteringGain", "LaneCenteringDeadband"
# lane centering's seven own settings as the backup holds them, and as the store holds them once it is put back
SENT = {OFFSET: "0.29", "LaneCenteringE2EAuthority": "0.3", GAIN: "0.2", DEADBAND: "0.1",
        "LaneCenteringSingleLine": "True", "LaneCenteringSingleLineEdgeDist": "1.7", "LaneCenteringSingleLineLaneDist": "1.3"}
BACKUPS: dict[str, Any] = {OFFSET: 0.29, "LaneCenteringE2EAuthority": 0.3, GAIN: 0.2, DEADBAND: 0.1,
                           "LaneCenteringSingleLine": True, "LaneCenteringSingleLineEdgeDist": 1.7, "LaneCenteringSingleLineLaneDist": 1.3}
# and as the device held them before: each another value than the backup's
OWN: dict[str, Any] = {OFFSET: 0.1, "LaneCenteringE2EAuthority": 0.5, GAIN: 0.5, DEADBAND: 0.05,
                       "LaneCenteringSingleLine": False, "LaneCenteringSingleLineEdgeDist": 1.5, "LaneCenteringSingleLineLaneDist": 1.6}


def _b64(value: str) -> str:
  return base64.b64encode(value.encode()).decode()


# a backup of lane centering on as a whole parked choice, with the gain as 0.2
CHOSEN_BACKUP = {CENTERING_KEY: _b64("True"), CHOICE_KEY: _b64("True"), **{key: _b64(text) for key, text in SENT.items()}}


def just_parked():
  """A writer's own device state: valid, just arrived, and saying no drive has started."""
  return False, 0.0


class Seen:
  """What a backup restore takes for its own subscriber to the device state: parked, now."""
  def wait(self, seconds):
    pass

  def __call__(self):
    return just_parked()


class Ended(BaseException):
  """The process ending in the middle of what it was doing: nothing that catches an error catches this."""


@contextlib.contextmanager
def no_patience():
  """A writer that waits next to no time for another's turn: what it does when it cannot have one, without the wait.
  Not for a request that turns lane centering off: what that does must be seen with the wait a writer really has."""
  with mock.patch.object(lane_correction, "LOCK_TIMEOUT", 0.02):
    yield


@contextlib.contextmanager
def waits_noted(at_first=None):
  """While this lasts, every time the thread that asked for this waits for something another writer has, a turn
  or the store, is counted in what this gives, a list, before it waits. `at_first` runs the first time, before
  that wait: all that goes on elsewhere while this thread waits. A writer waits by sleeping between tries."""
  asking, real, waits = threading.current_thread(), time.sleep, []

  def sleep(seconds):
    if threading.current_thread() is asking:
      waits.append(seconds)
      if len(waits) == 1 and at_first is not None:
        at_first()
    real(seconds)

  with mock.patch.object(lane_correction.time, "sleep", sleep):
    yield waits


def turned_off_said(params) -> int:
  """How many times a writer without a turn has said that it turned lane centering off (the lock file's length)."""
  try:
    return os.path.getsize(lane_correction._lock_path(params))
  except FileNotFoundError:
    return 0


class Device(OpenpilotTestCase):
  def setup_method(self):
    assert list(SENT) == list(TUNING_KEYS) == list(BACKUPS) == list(OWN) and not [key for key in OWN if OWN[key] == BACKUPS[key]]
    self.manager = BackupManagerSP.__new__(BackupManagerSP)
    self.params = self.manager.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    patcher = mock.patch.object(backup_manager, "DeviceStateSeen", Seen)
    patcher.start()
    self.addCleanup(patcher.stop)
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

  def device(self, on: bool) -> None:
    """The device as it was: lane centering's seven own settings as its driver set them, and lane centering on as
    that driver's parked choice beside them, or off."""
    self.clear()
    for key, value in OWN.items():
      self.params.put(key, value, block=True)
    if on:
      assert turn_on(self.params, PARKED) == CONFIRMED and centering_selected(self.params)
    else:
      assert turn_off(self.params, PARKED) == CONFIRMED

  def held(self) -> dict[str, Any]:
    return {key: self.params.get(key) for key in (CENTERING_KEY, *TUNING_KEYS)}

  def a_start(self) -> str:
    """The start after this: a new manager process, with nothing in its environment from the one before."""
    os.environ.pop(HOLD_ENV, None)
    return settle_at_start(self.params, tuple(TUNING_KEYS), tuning_usable)

  def restore_stopped_before_the_switch(self, meanwhile, refused: str | None):
    """The chosen backup put back, stopped once everything but the switch is stored, straight before turn_on,
    while `meanwhile` runs to its end: all another writer does in between."""
    real, stopped = parked_only.turn_on, []

    def turn_on_after(*args, **kwargs):
      assert {key: self.params.get(key) for key in TUNING_KEYS} == BACKUPS and self.params.get(CENTERING_KEY) is False
      stopped.append(1)
      meanwhile()
      return real(*args, **kwargs)

    with mock.patch.object(parked_only, "turn_on", turn_on_after):
      if refused is None:
        self.manager._apply_config(dict(CHOSEN_BACKUP))
      else:
        with self.assertRaisesRegex(RemoteWriteRefused, refused):
          self.manager._apply_config(dict(CHOSEN_BACKUP))
    assert stopped == [1]

  def off_and_stays_off(self) -> None:
    assert self.params.get(CENTERING_KEY) is False and self.params.get(CHOICE_KEY) is None and stored(self.params) == (False, False)
    assert not centering_selected(self.params) and lane_correction.Selection(self.params, 100, 0.0).pair == (False, False)
    for _ in range(2):
      assert self.a_start() == NOT_ON and not centering_selected(self.params)


class TestABackupPutBackBesideAnotherWriter(Device):
  NOT_ON_AGAIN = f"not saved: {CENTERING_KEY} could not be stored; saved: {', '.join(TUNING_KEYS)}; not saved from {CENTERING_KEY} on"

  def test_put_back_alone_it_comes_on_with_exactly_what_the_backup_holds(self):
    for was_on in (False, True):
      with self.subTest(was_on=was_on):
        self.device(was_on)
        with mock.patch.object(parked_only, "turn_on", wraps=parked_only.turn_on) as turned_on:
          self.manager._apply_config(dict(CHOSEN_BACKUP))
        assert self.held() == {CENTERING_KEY: True, **BACKUPS} and centering_selected(self.params) and self.a_start() == KEPT
        # turn_on was told all seven, and was handed the turn everything before it was stored in
        (_params, _parked, intended), named = turned_on.call_args
        assert intended == BACKUPS and [type(value) for value in intended.values()] == [type(value) for value in BACKUPS.values()]
        assert isinstance(named["within"], lane_correction.Turn) and not named["within"].covers(self.params), "and the turn is over"
        with selection_lock(self.params, 0.05):
          pass

  def test_another_writer_saves_a_setting_and_turns_it_off_before_the_switch_is_put_back(self):
    # review finding: the backup holds lane centering on with a gain of 0.2. Its settings are stored, and before
    # the switch another parked writer saves a gain of 0.8 and turns lane centering off. The restore then turned
    # on whatever was there: on, with 0.8, after it was turned off, and reported as saved
    for was_on in (False, True):
      with self.subTest(was_on=was_on):
        self.device(was_on)
        did: list[Any] = []

        def another_writer(did=did):
          other = Params()
          with no_patience():
            did.append(store_value(other, GAIN, 0.8, PARKED))
          did.append(turn_off(other, PARKED))

        self.restore_stopped_before_the_switch(another_writer, self.NOT_ON_AGAIN)
        # the other writer's setting had no turn and was not stored, and it was told so; its off was stored, and stands
        assert did == [REJECTED, CONFIRMED]
        assert self.held() == {CENTERING_KEY: False, **BACKUPS}, "off, and never on with a setting nobody chose it with"
        self.off_and_stays_off()
        assert not is_held(self.params)

  def test_a_remote_request_does_the_same(self):
    # the other writer as the remote settings service is: one request that holds the setting and the switch as off.
    # Off is stored first and waits for no turn. The setting has none, and the request says which of the two it saved.
    # With the wait a writer really has: off is stored, reported and said to the other writer before the first wait
    self.device(False)
    written: list[str] = []
    unconfirmed: list[str] = []
    said, before_the_wait = turned_off_said(self.params), []

    def another_writer():
      with waits_noted(lambda: before_the_wait.append((list(written), turned_off_said(self.params)))) as waits, \
           self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {GAIN} could not be stored; saved: {CENTERING_KEY}; " +
                                                      f"not saved from {GAIN} on"):
        parked_only.write_guarded({GAIN: 0.8, CENTERING_KEY: False}, Params(), schema_rules(), "test", written, unconfirmed=unconfirmed,
                                  device=just_parked)
      assert waits, "its setting did wait for a turn, as long as a writer waits"

    self.restore_stopped_before_the_switch(another_writer, self.NOT_ON_AGAIN)
    assert before_the_wait == [([CENTERING_KEY], said + 1)], "off waited for nothing"
    assert written == [CENTERING_KEY] and unconfirmed == []
    assert self.held() == {CENTERING_KEY: False, **BACKUPS}
    self.off_and_stays_off()

  def test_a_setting_changed_round_every_writer_before_the_switch(self):
    # Something that takes no turn stores another gain between the backup's settings and its switch: before
    # turn_on reads anything, and between its two writes. What is there is not what the backup holds, and is not
    # turned on
    self.device(False)
    self.restore_stopped_before_the_switch(lambda: Params().put(GAIN, 0.8, block=True), self.NOT_ON_AGAIN)
    assert self.held() == {CENTERING_KEY: False, **BACKUPS, GAIN: 0.8}
    self.off_and_stays_off()
    for write in ((CHOICE_KEY, True), (CENTERING_KEY, True)):
      with self.subTest(before=write):
        self.device(False)
        real, changed = Params.put_bool, []

        def put_bool(params, key, value, block=False, write=write, real=real, changed=changed):
          if (key, value) == write and not changed:
            changed.append(1)
            Params().put(GAIN, 0.8, block=True)
          real(params, key, value, block)

        with mock.patch.object(Params, "put_bool", put_bool), self.assertRaisesRegex(RemoteWriteRefused, self.NOT_ON_AGAIN):
          self.manager._apply_config(dict(CHOSEN_BACKUP))
        assert changed == [1] and self.held() == {CENTERING_KEY: False, **BACKUPS, GAIN: 0.8}
        self.off_and_stays_off()

  def test_no_other_writer_stores_any_of_it_while_the_backup_is_put_back(self):
    # from the first of its own settings to the switch: one turn. Another writer's setting, and another writer
    # turning lane centering on, wait for it, and store nothing if it lasts longer than they wait
    for was_on in (False, True):
      with self.subTest(was_on=was_on):
        self.device(was_on)
        real, tried = Params.put, {}

        def put(params, key, value, block=False, real=real, tried=tried):
          if key in TUNING_KEYS and key not in tried:
            assert self.params.get(CENTERING_KEY) is False, "it is off before the first of them is stored"
            other, another = Params(), OFFSET if key != OFFSET else DEADBAND
            before = other.get(another)
            with no_patience():
              tried[key] = (store_value(other, another, OWN[another], PARKED), turn_on(other, PARKED), other.get(another) == before)
            assert stored(self.params) == (False, False)
          real(params, key, value, block)

        with mock.patch.object(Params, "put", put):
          self.manager._apply_config(dict(CHOSEN_BACKUP))
        assert tried == dict.fromkeys(TUNING_KEYS, (REJECTED, REJECTED, True))
        assert self.held() == {CENTERING_KEY: True, **BACKUPS} and self.a_start() == KEPT


class TestABackupThatStopsPartWay(Device):
  def test_it_is_left_off_and_not_on_beside_some_of_the_backups_settings(self):
    # Lane centering is on, as the device's own parked choice. A backup of another whole configuration is put back,
    # and one of its settings does not land. Lane centering stayed on, with the settings stored before that one from
    # the backup and the rest the device's own: a configuration nobody chose
    for at, failing in enumerate(TUNING_KEYS):
      for ends in (False, True):
        with self.subTest(failing=failing, ends=ends):
          self.device(True)
          real = Params.put

          def put(params, key, value, block=False, failing=failing, ends=ends, real=real):
            if key == failing:
              if ends:
                raise Ended  # the process ends there: the device loses power, say
              return  # or the write does not land, and nothing says so
            real(params, key, value, block)

          with mock.patch.object(Params, "put", put):
            if ends:
              with self.assertRaises(Ended):
                self.manager._apply_config(dict(CHOSEN_BACKUP))
            else:
              before = ", ".join(TUNING_KEYS[:at]) or "nothing"
              with self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {failing} could not be stored; saved: {before}; not saved from {failing} on"):
                self.manager._apply_config(dict(CHOSEN_BACKUP))
          mixed = {key: (BACKUPS if index < at else OWN)[key] for index, key in enumerate(TUNING_KEYS)}
          assert self.held() == {CENTERING_KEY: False, **mixed}
          self.off_and_stays_off()
          with selection_lock(self.params, 0.05):
            pass  # the turn went with what stopped
          # put back again, whole: on, with exactly the backup's
          self.manager._apply_config(dict(CHOSEN_BACKUP))
          assert self.held() == {CENTERING_KEY: True, **BACKUPS} and self.a_start() == KEPT

  def test_where_it_cannot_be_stored_off_first_none_of_its_settings_is_stored(self):
    self.device(True)
    real = Params.put_bool

    def put_bool(params, key, value, block=False):
      if (key, value) != (CENTERING_KEY, False):
        real(params, key, value, block)

    with mock.patch.object(Params, "put_bool", put_bool), \
         self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {CENTERING_KEY} could not be stored; saved: nothing; not saved from {OFFSET} on"):
      self.manager._apply_config(dict(CHOSEN_BACKUP))
    assert self.held() == {CENTERING_KEY: True, **OWN}, "its settings are as they were"
    assert self.params.get(CHOICE_KEY) is None and not centering_selected(self.params), "and the switch, left without its record, selects nothing"
    assert self.a_start() == TURNED_OFF and stored(self.params) == (False, False)

  def test_a_request_that_turns_it_off_stores_that_before_its_settings(self):
    # a remote request that holds another setting, settings of lane centering and its switch as off, in that order,
    # and stops at one of the settings: off is not lost with what came after. It was stored before all of them
    self.device(True)
    real, written = Params.put, []

    def put(params, key, value, block=False):
      if key != DEADBAND:
        real(params, key, value, block)

    with mock.patch.object(Params, "put", put), \
         self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {DEADBAND} could not be stored; saved: {CENTERING_KEY}, IsMetric, {GAIN}; " +
                                                    f"not saved from {DEADBAND} on"):
      parked_only.write_guarded({"IsMetric": True, GAIN: 0.8, DEADBAND: 0.1, CENTERING_KEY: False}, self.params, schema_rules(), "test", written,
                                device=just_parked)
    assert written == [CENTERING_KEY, "IsMetric", GAIN] and self.held() == {CENTERING_KEY: False, **OWN, GAIN: 0.8}
    self.off_and_stays_off()

  def test_off_is_stored_before_anything_else_a_request_holds(self):
    # review finding: off was moved in front of lane centering's own settings only. A setting that has nothing to
    # do with lane centering still stood before it, and its write is time in which a drive can start or another
    # writer can turn lane centering on. The off asked for while parked was then refused before it was tried, or
    # stored over a choice made after the request, and lane centering was left on behind a request that said off
    real = Params.put
    for meanwhile in ("a drive starts", "another writer turns it on", "nothing"):
      for behind in ({"IsMetric": True}, {"IsMetric": True, "LongitudinalPersonality": 2}, {"IsMetric": True, GAIN: 0.8}):
        with self.subTest(meanwhile=meanwhile, behind=list(behind)):
          self.device(True)
          self.params.remove("IsMetric")
          written, state, seen, others = [], [just_parked()], [], []

          def put(params, key, value, block=False, meanwhile=meanwhile, state=state, seen=seen, others=others):
            seen.append((key, self.params.get(CENTERING_KEY), self.params.get(CHOICE_KEY)))
            real(params, key, value, block)
            if key == "IsMetric" and meanwhile == "a drive starts":
              state[0] = (True, 0.0)
            elif key == "IsMetric" and meanwhile == "another writer turns it on":
              with no_patience():
                others.append(turn_on(Params(), PARKED))  # a choice made after the off, by somebody else, parked

          request = {**behind, CENTERING_KEY: False}  # off last, as a page or a backup may hold it
          refused = None
          with mock.patch.object(Params, "put", put):
            try:
              parked_only.write_guarded(dict(request), self.params, schema_rules(), "test", written, device=lambda state=state: state[0])
            except RemoteWriteRefused as e:
              refused = str(e)
          # off was stored, read back and counted before the first of the others was handed to the store
          assert written[0] == CENTERING_KEY and seen[0] == ("IsMetric", False, None), (written, seen)
          assert self.params.get("IsMetric") is True
          if meanwhile == "another writer turns it on" and GAIN not in behind:
            # after the off, so it stands: the request's off was not stored over a choice made after it
            assert others == [CONFIRMED] and refused is None and centering_selected(self.params) and written == list(request)[-1:] + list(behind)
          else:
            # with a setting of lane centering still to store, the request has the writers' turn until that is
            # stored, and nobody turns lane centering on in the middle of it
            assert others == ([REJECTED] if meanwhile == "another writer turns it on" else [])
            assert stored(self.params) == (False, False) and self.params.get(CHOICE_KEY) is None and not centering_selected(self.params)
            if meanwhile == "a drive starts" and GAIN in behind:
              # what still needs the car parked is stopped there, and off is not among what was not saved
              assert refused is not None and f"saved: {CENTERING_KEY}, IsMetric; not saved from {GAIN} on" in refused, refused
              assert self.params.get(GAIN) == OWN[GAIN]
            else:
              assert refused is None and written == list(request)[-1:] + list(behind)
              assert GAIN not in behind or self.params.get(GAIN) == 0.8
            self.off_and_stays_off()


class TestARequestThatTurnsItOnWithSettings(Device):
  def test_it_comes_on_with_exactly_the_settings_the_request_holds(self):
    request = {DEADBAND: 0.1, "IsMetric": True, GAIN: 0.8, CENTERING_KEY: True}
    for was_on in (False, True):
      with self.subTest(was_on=was_on):
        self.device(was_on)
        written: list[str] = []
        real, tried = Params.put, []

        def put(params, key, value, block=False, real=real, tried=tried):
          if key == GAIN:  # stopped between its two settings, while another writer tries its own
            assert self.params.get(CENTERING_KEY) is False and self.params.get(DEADBAND) == 0.1
            other = Params()
            with no_patience():
              tried.extend((store_value(other, OFFSET, 0.2, PARKED), turn_on(other, PARKED)))
          real(params, key, value, block)

        with mock.patch.object(Params, "put", put), mock.patch.object(parked_only, "turn_on", wraps=parked_only.turn_on) as turned_on:
          parked_only.write_guarded(dict(request), self.params, schema_rules(), "test", written, device=just_parked)
        assert tried == [REJECTED, REJECTED] and written == [DEADBAND, "IsMetric", GAIN, CENTERING_KEY]
        assert self.held() == {CENTERING_KEY: True, **OWN, DEADBAND: 0.1, GAIN: 0.8} and centering_selected(self.params)
        (_params, _parked, intended), named = turned_on.call_args
        assert intended == {DEADBAND: 0.1, GAIN: 0.8} and isinstance(named["within"], lane_correction.Turn)
        assert self.a_start() == KEPT
    # the switch alone: nothing is named, and whatever whole configuration is stored is the one that is turned on
    self.device(False)
    with mock.patch.object(parked_only, "turn_on", wraps=parked_only.turn_on) as turned_on:
      parked_only.write_guarded({CENTERING_KEY: True}, self.params, schema_rules(), "test", [], device=just_parked)
    assert turned_on.call_args.args[2] is None and self.held() == {CENTERING_KEY: True, **OWN}

  def test_settings_alone_are_stored_beside_a_switch_the_request_leaves_alone(self):
    for was_on in (False, True):
      with self.subTest(was_on=was_on):
        self.device(was_on)
        written: list[str] = []
        with mock.patch.object(parked_only, "turn_on", side_effect=AssertionError("turned on")), \
             mock.patch.object(parked_only, "turn_off", side_effect=AssertionError("turned off")):
          parked_only.write_guarded({GAIN: 0.8, DEADBAND: 0.1}, self.params, schema_rules(), "test", written, device=just_parked)
        assert written == [GAIN, DEADBAND] and self.held() == {CENTERING_KEY: was_on, **OWN, GAIN: 0.8, DEADBAND: 0.1}
        assert centering_selected(self.params) is was_on and self.a_start() == (KEPT if was_on else NOT_ON)

  def test_with_no_turn_to_be_had_nothing_of_it_is_stored_but_off(self):
    self.device(True)
    with selection_lock(self.params) as turn:  # another writer, for longer than this one waits
      for request, refused, saved in (({GAIN: 0.8}, GAIN, []), ({CENTERING_KEY: True, GAIN: 0.8}, GAIN, []),
                                      ({GAIN: 0.8, CENTERING_KEY: False}, GAIN, [CENTERING_KEY])):
        with self.subTest(request=request):
          written: list[str] = []
          before_the_wait: list[Any] = []
          # the request that turns it off is run with the wait a writer really has: off is stored before any of it
          patience = contextlib.nullcontext() if CENTERING_KEY in saved else no_patience()

          def at_the_first_wait(written=written, noted=before_the_wait):
            noted.append((list(written), self.params.get(CENTERING_KEY)))

          with patience, waits_noted(at_the_first_wait) as waits, \
               self.assertRaisesRegex(RemoteWriteRefused, f"not saved: {refused} could not be stored"):
            parked_only.write_guarded(dict(request), Params(), schema_rules(), "test", written, device=just_parked)
          assert waits and before_the_wait == [(saved, CENTERING_KEY not in saved)], "what it stored, it stored before it waited"
          assert written == saved and self.params.get(GAIN) == OWN[GAIN]
          assert self.params.get(CENTERING_KEY) is (CENTERING_KEY not in saved)
      assert turn.turned_off_since(), "the writer whose turn it was is told of the off"
    self.off_and_stays_off()
    # the switch as off and nothing else: stored at once, with nothing waited for at all
    self.device(True)
    with selection_lock(self.params) as turn, waits_noted() as waits:
      written = []
      parked_only.write_guarded({CENTERING_KEY: False}, Params(), schema_rules(), "test", written, device=just_parked)
      assert written == [CENTERING_KEY] and waits == [] and turn.turned_off_since() and self.params.get(CENTERING_KEY) is False
    self.off_and_stays_off()
    # and with no other writer about it is stored in a turn of its own, which says nothing to anybody
    self.device(True)
    said = turned_off_said(self.params)
    with waits_noted() as waits, mock.patch.object(parked_only, "turn_off", wraps=parked_only.turn_off) as turned_off:
      parked_only.write_guarded({CENTERING_KEY: False, GAIN: 0.8}, self.params, schema_rules(), "test", [], device=just_parked)
    assert waits == [] and turned_off_said(self.params) == said and isinstance(turned_off.call_args.kwargs["within"], lane_correction.Turn)
    assert self.held() == {CENTERING_KEY: False, **OWN, GAIN: 0.8}
    self.off_and_stays_off()


class TestARemoteOffWhileABackupIsBeingPutBack(Device):
  NOT_ON_AGAIN = TestABackupPutBackBesideAnotherWriter.NOT_ON_AGAIN

  @contextlib.contextmanager
  def a_backup_being_put_back(self):
    """The chosen backup being put back by another writer, on a thread of its own: stopped, with its turn, once
    everything but the switch is stored and straight before it turns lane centering on. What this gives lets it
    run to its end, once, and gives what it raised, or None where it raised nothing."""
    real = parked_only.turn_on
    reached, released, ended = threading.Event(), threading.Event(), []

    def restore():
      try:
        self.manager._apply_config(dict(CHOSEN_BACKUP))
        ended.append(None)
      except BaseException as e:
        ended.append(e)

    restoring = threading.Thread(target=restore, daemon=True)

    def turn_on_once_let(*args, **kwargs):
      if threading.current_thread() is restoring:
        assert {key: self.params.get(key) for key in TUNING_KEYS} == BACKUPS and self.params.get(CENTERING_KEY) is False
        reached.set()
        assert released.wait(60)
      return real(*args, **kwargs)

    def go_on():
      released.set()
      restoring.join(60)
      assert not restoring.is_alive() and len(ended) == 1
      return ended[0]

    with mock.patch.object(parked_only, "turn_on", turn_on_once_let):
      restoring.start()
      try:
        assert reached.wait(60), ended
        yield go_on
      finally:
        go_on()

  def test_an_off_asked_for_while_parked_is_stored_before_a_drive_can_start(self):
    # review finding: a remote request that turns lane centering off waited for its turn first, up to a second,
    # behind a backup being put back. In that second the backup turned lane centering on, a drive started, and
    # the off, asked for while parked, failed its own parked check: lane centering was on for that drive
    for was_on in (False, True):
      with self.subTest(was_on=was_on):
        self.device(was_on)
        driving: list[int] = []
        restored: list[Any] = []
        written: list[str] = []
        unconfirmed: list[str] = []
        refused: list[str] = []
        with self.a_backup_being_put_back() as go_on:
          def meanwhile(go_on=go_on, restored=restored, driving=driving):
            # all a second leaves time for: the backup turns lane centering on, and then the drive starts
            restored.append(go_on())
            driving.append(1)
            self.params.put_bool("IsOffroad", False, block=True)

          with waits_noted(meanwhile) as waits:
            try:
              parked_only.write_guarded({CENTERING_KEY: False}, Params(), schema_rules(), "test", written, unconfirmed=unconfirmed,
                                        device=lambda driving=driving: (bool(driving), 0.0))
            except RemoteWriteRefused as e:
              refused.append(str(e))
          selected_then = centering_selected(self.params)
          if not restored:
            meanwhile()
        try:
          assert waits == [], "off waited for the other writer's turn"
          assert refused == [] and written == [CENTERING_KEY] and unconfirmed == [], "asked for while parked, it is stored"
          assert not selected_then and not centering_selected(self.params), "and lane centering is not on in the drive that follows"
          # the backup was told, turned nothing on, and says so
          assert isinstance(restored[0], RemoteWriteRefused) and self.NOT_ON_AGAIN in str(restored[0])
          assert self.held() == {CENTERING_KEY: False, **BACKUPS}
          self.off_and_stays_off()
        finally:
          self.params.put_bool("IsOffroad", True, block=True)

  def test_what_it_holds_beside_off_waits_for_its_turn_after_off_is_stored(self):
    # the same request with a setting of lane centering's own: off first and at once, said to the writer that has
    # the turn, and only then the wait for a turn for the setting, which it gets once the backup has stopped
    self.device(True)
    said = turned_off_said(self.params)
    written: list[str] = []
    seen: list[Any] = []
    with self.a_backup_being_put_back() as go_on:
      def meanwhile():
        seen.append((list(written), turned_off_said(self.params), self.params.get(CENTERING_KEY)))
        seen.append(go_on())

      with waits_noted(meanwhile) as waits:
        parked_only.write_guarded({GAIN: 0.8, CENTERING_KEY: False}, Params(), schema_rules(), "test", written, device=just_parked)
    assert waits and seen[0] == ([CENTERING_KEY], said + 1, False), "off was stored, reported and said before anything was waited for"
    assert isinstance(seen[1], RemoteWriteRefused) and self.NOT_ON_AGAIN in str(seen[1]), "the backup turned nothing on"
    assert written == [CENTERING_KEY, GAIN] and self.held() == {CENTERING_KEY: False, **BACKUPS, GAIN: 0.8}
    self.off_and_stays_off()


class TestAStartThatCouldStoreNothing(Device):
  def test_a_backup_of_a_setting_alone_completes_no_choice_whoever_puts_it_back(self):
    # review finding: the switch on beside its record, one setting of its own missing, and a start that could store
    # nothing. A restore that was not started by that start has nothing in its environment that says so. It put
    # the one setting back, and the start after it kept lane centering on with nobody choosing it
    for name, sent in (("the backup does not hold the switch", {}), ("the backup holds the switch as off", {CENTERING_KEY: _b64("0")})):
      with self.subTest(case=name):
        self.device(True)
        put_file(self.params, GAIN, None)
        assert HOLD_ENV not in os.environ and not off_in_store(self.params) and not centering_selected(self.params)
        self.manager._apply_config({**sent, GAIN: _b64("0.2")})
        assert self.held() == {CENTERING_KEY: False, **OWN, GAIN: 0.2} and off_in_store(self.params)
        self.off_and_stays_off()

  def test_a_whole_chosen_backup_put_back_there_is_that_backups_choice(self):
    self.device(True)
    put_file(self.params, GAIN, None)
    self.manager._apply_config(dict(CHOSEN_BACKUP))
    assert self.held() == {CENTERING_KEY: True, **BACKUPS} and self.a_start() == KEPT


class TestABackupMadeBesideAnotherWriter(Device):
  def made_by_another(self) -> dict[str, str]:
    making = BackupManagerSP.__new__(BackupManagerSP)
    making.params = Params()
    with no_patience():
      return making._collect_config_data()

  def test_made_while_another_backup_is_being_put_back_it_holds_none_of_what_is_half_stored(self):
    # One backup is being put back and has stored some of its seven settings. A backup made at that moment read
    # them as they were: some from the backup, some the device's own, which is a configuration nobody chose. It is
    # made in a turn now, has none while the other is at work, and holds none of the seven, and lane centering off
    for was_on in (False, True):
      with self.subTest(was_on=was_on):
        self.device(was_on)
        real, made = Params.put, []

        def put(params, key, value, block=False, real=real, made=made):
          if key == DEADBAND:
            assert self.params.get(GAIN) == BACKUPS[GAIN] and self.params.get(DEADBAND) == OWN[DEADBAND], "half of it is stored"
            made.append(self.made_by_another())
          real(params, key, value, block)

        with mock.patch.object(Params, "put", put):
          self.manager._apply_config(dict(CHOSEN_BACKUP))
        assert len(made) == 1 and self.held() == {CENTERING_KEY: True, **BACKUPS}
        own = {key: value for key, value in made[0].items() if key.startswith("LaneCentering")}
        assert own == {CENTERING_KEY: _b64("False"), HOLD_KEY: _b64("True")}
        # and one made once it is done holds all of it, on
        after = self.made_by_another()
        assert {key: value for key, value in after.items() if key.startswith("LaneCentering")} == \
               {CENTERING_KEY: _b64("True"), CHOICE_KEY: _b64("True"), **{key: _b64(text) for key, text in SENT.items()}}

  def test_off_it_holds_the_seven_as_they_were_at_one_moment(self):
    # review finding: lane centering off, and a backup that collects its settings one at a time while another
    # writer changes two of them. One had been collected before the change and one after: the backup held one
    # writer's gain beside the other's deadband
    self.device(False)
    collect, changed = backup_manager.get_param_as_byte, []

    def collect_then_changed(name, *args, **kwargs):
      value = collect(name, *args, **kwargs)
      if name == GAIN and not changed:
        other = Params()
        changed.extend((store_value(other, GAIN, 0.8, PARKED), store_value(other, DEADBAND, 0.1, PARKED)))
      return value

    with mock.patch.object(backup_manager, "get_param_as_byte", collect_then_changed):
      made = self.manager._collect_config_data()
    assert changed == [CONFIRMED, CONFIRMED]
    own = {key: value for key, value in made.items() if key.startswith("LaneCentering")}
    assert own == {CENTERING_KEY: _b64("False"), **{key: _b64(str(value)) for key, value in {**OWN, GAIN: 0.8, DEADBAND: 0.1}.items()}}
    # put back where nothing of lane centering is stored: off, with those seven
    self.clear()
    self.manager._apply_config(made)
    assert self.held() == {CENTERING_KEY: False, **OWN, GAIN: 0.8, DEADBAND: 0.1}
    self.off_and_stays_off()
