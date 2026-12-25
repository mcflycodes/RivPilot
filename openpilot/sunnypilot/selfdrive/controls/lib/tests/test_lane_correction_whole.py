"""RivPilot: lane centering is turned on, kept on and backed up only as the whole configuration that was chosen
while the car was parked: its switch, the record of that choice and all seven of its own settings, read as the
store held them at one moment. Turning it on beside a setting that is missing or cannot be used, turning it on
again while another writer turns it off, storing one of its settings after a start that could store nothing, and
a start that cannot even name its settings."""
import contextlib
import itertools
import os
import sys
import threading
from typing import Any
from unittest import mock

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_KEYS, tuning_usable
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import (CENTERING_KEY, CHOICE_KEY, CONFIRMED, HOLD_ENV, HOLD_KEY, KEPT, NOT_ON,
                                                                         REJECTED, RETIRED_KEY, TURNED_OFF, UNCONFIRMED, Configuration, Reading,
                                                                         centering_selected, configuration, off_in_store, settle_at_start,
                                                                         store_value, turn_off, turn_on)
# the module, not its classes: a test class named here would be collected, and run, a second time
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_lane_correction_choice as choice
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import (PARKED, TUNING, hold, hold_store, put_file, put_folder, raw,
                                                                              start_environment, store_pair, store_tuning)

GAIN = "LaneCenteringGain"
SWITCH_AMONG_THEM = "LaneCenteringSingleLine"
# what one of lane centering's own settings can be stored as that is no value of it: not there, empty, no number,
# not a finite one, and a number outside every one of their ranges. For the switch among them: not on and not off
UNUSABLE = {**{key: (None, b"", b"abc", b"nan", b"5.0") for key in TUNING if key != SWITCH_AMONG_THEM}, SWITCH_AMONG_THEM: (None, b"", b"2", b"true")}
SWITCHES = {"off": (False, None), "not stored": (None, None), "on with no record": (True, False)}  # the switch, and `chosen` for store_pair
ALL_SEVEN = {key: value for key, (_, value, _) in TUNING.items()}  # each as somebody set it, as the store gives it


class OffDropped(choice.Watched):
  """The store as a writer turning lane centering off finds it when its write of the switch does not land, and
  says nothing: everything else it asks for is done."""
  def put_bool(self, key, value, block=False):
    self.changes.append(("put_bool", key, value))
    if key != CENTERING_KEY:
      self.params.put_bool(key, value, block=True)


@contextlib.contextmanager
def cannot_be_imported(name: str):
  """While this lasts that module cannot be imported, by anything that asks for it by name: as on a start whose
  copy of that file is damaged. Only that one name is touched, and it is put back as it was."""
  modules: dict[str, Any] = sys.modules
  before = modules.get(name)
  modules[name] = None  # an import of it is refused
  try:
    yield
  finally:
    if before is None:
      modules.pop(name, None)
    else:
      modules[name] = before


def whole_choice(params) -> bool:
  """Lane centering runs as the whole configuration that was chosen while parked, by one reading of all of it."""
  held = configuration(params)
  return held is not None and held.chosen


class TestTurnedOnOnlyAsAWholeConfiguration(OpenpilotTestCase):
  """turn_on stores lane centering on only beside all seven of its own settings stored as values that can be
  used, read at one moment with everything else it goes by, and stores nothing where it is on already."""

  def setup_method(self):
    self.params = Params()
    store_tuning(self.params, chosen=True)
    store_pair(self.params, False, False)

  def steering_reads_on(self) -> bool:
    return lane_correction.Selection(self.params, 100, 0.0).pair[1] is True

  def test_these_are_its_seven_own_settings(self):
    own, usable = lane_correction._own()
    assert own == tuple(TUNING_KEYS) and set(own) == set(TUNING) and len(own) == lane_correction.OWN_SETTINGS == 7 and usable is tuning_usable
    assert set(UNUSABLE) == set(own) and CENTERING_KEY not in own

  def test_it_is_not_turned_on_beside_a_setting_of_its_own_that_is_missing_or_cannot_be_used(self):
    # review follow-up: turn_on read the switch, the record, the hold and the leftover, and none of its own
    # settings. With one of them missing, or stored as 5.0, it stored the record and the switch and steering
    # selected lane centering at once: a configuration the next start would store off
    for (switch, (centering, chosen)), (key, spoils) in itertools.product(SWITCHES.items(), UNUSABLE.items()):
      for contents in spoils:
        with self.subTest(switch=switch, key=key, contents=contents):
          store_tuning(self.params, chosen=True)
          store_pair(self.params, False, centering, chosen)
          put_file(self.params, key, contents)
          before = raw(self.params, CENTERING_KEY)
          store, asked = choice.Watched(self.params), []
          assert turn_on(store, lambda asked=asked: asked.append(1) is None) == REJECTED
          assert store.changes == [] and asked == [], "nothing is asked of the store, and parked is not even asked"
          assert raw(self.params, CENTERING_KEY) == before and raw(self.params, CHOICE_KEY) is None and raw(self.params, key) == contents
          assert not centering_selected(self.params) and not self.steering_reads_on()
          # Parked, and explicit: that setting is stored as a value of its own, and then lane centering is turned
          # on. What that leaves is what the starts after it keep
          assert store_value(self.params, key, TUNING[key][0], PARKED) == CONFIRMED
          assert turn_on(self.params, PARKED) == CONFIRMED and centering_selected(self.params) and self.steering_reads_on()
          assert settle_at_start(self.params, TUNING_KEYS, tuning_usable) == KEPT
          assert turn_off(self.params, PARKED) == CONFIRMED
    # one that is missing gets its declared default at every start, as ever: turned on after that, it is whole
    for key in TUNING:
      with self.subTest(default_for=key):
        store_pair(self.params, False, False)
        put_file(self.params, key, None)
        assert turn_on(self.params, PARKED) == REJECTED and not centering_selected(self.params)
        choice.start_defaults(self.params)
        assert turn_on(self.params, PARKED) == CONFIRMED and settle_at_start(self.params, TUNING_KEYS, tuning_usable) == KEPT

  def test_every_one_of_the_seven_is_asked_for(self):
    # each of them alone decides it, whichever the other six are
    for key in TUNING:
      for others_at_default in (False, True):
        with self.subTest(key=key, others_at_default=others_at_default):
          for name in TUNING:
            put_file(self.params, name, None)
          store_tuning(self.params, chosen=not others_at_default)
          store_pair(self.params, False, False)
          put_file(self.params, key, None)
          held = configuration(self.params)
          assert held is not None and held.own is None and not held.whole and not held.chosen
          assert turn_on(self.params, PARKED) == REJECTED and not centering_selected(self.params)
          store_tuning(self.params)  # that one stored, at its default
          held = configuration(self.params)
          assert held is not None and held.whole and set(held.own or {}) == set(TUNING)
          assert turn_on(self.params, PARKED) == CONFIRMED

  def test_a_setting_that_stops_being_usable_before_the_switch_lands_leaves_it_off(self):
    # All seven are read before anything is stored. One of them changed after that, by something that goes round
    # every writer here, is seen by the reading after the switch: off is stored again, and the record goes
    for key, spoils in UNUSABLE.items():
      for contents in spoils:
        with self.subTest(key=key, contents=contents):
          store_tuning(self.params, chosen=True)
          store_pair(self.params, False, False)
          store, asked = choice.Watched(self.params), []

          def parked(asked=asked, key=key, contents=contents):
            asked.append(centering_selected(self.params))
            if len(asked) == 2:  # the last check, straight before the switch: everything turn_on read is behind it
              put_file(self.params, key, contents)
            return True

          assert turn_on(store, parked) == REJECTED
          assert store.changes == [*choice.ON, ("put_bool", CENTERING_KEY, False), ("remove", CHOICE_KEY)]
          assert asked == [False, False] and raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None
          assert not centering_selected(self.params) and not self.steering_reads_on()
          assert settle_at_start(self.params, TUNING_KEYS, tuning_usable) == NOT_ON

  def test_turning_it_on_again_stores_nothing_a_writer_turning_it_off_took_away(self):
    # review follow-up, each step made by the test and none left to timing. Lane centering is on as a parked
    # choice. A writer turning it on again has read that. Another writer turns it off, which waits for no lock:
    # its write of the switch is dropped and it takes the record away, so lane centering is off. The first
    # writer then stored the record again, beside the switch that still said on, which selected lane centering
    # at once, before its last parked check, and for good where it ended there
    for then in ("goes on", "ends at its next parked check", "is refused at its next parked check"):
      with self.subTest(then=then):
        store_pair(self.params, False, True)
        assert centering_selected(self.params) and whole_choice(self.params)
        store, other, asked = choice.Watched(self.params), OffDropped(self.params), []

        def parked(asked=asked, other=other, then=then):
          asked.append(centering_selected(self.params))
          if len(asked) == 1:
            assert turn_off(other, PARKED) == REJECTED and other.changes == choice.OFF
            assert raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, CHOICE_KEY) is None
            assert not centering_selected(self.params), "off was asked for, parked, and it is off"
            return True
          if then == "ends at its next parked check":
            raise choice.Ended
          return then == "goes on"

        try:
          outcome: Any = turn_on(store, parked)
        except choice.Ended:
          outcome = "ended"
        assert store.changes == [], "nothing was stored by the writer that had read it as on"
        assert asked == [True], "and at no parked check after the other writer's was anything selected"
        assert outcome == REJECTED, "it is not on, and is not reported as on"
        assert raw(self.params, CHOICE_KEY) is None and not centering_selected(self.params) and not self.steering_reads_on()
        with lane_correction.selection_lock(self.params, timeout=0.5):  # the lock was given up
          pass
        # and the start after it stores the switch off: nothing reads as a choice
        assert settle_at_start(self.params, TUNING_KEYS, tuning_usable) == TURNED_OFF
        assert raw(self.params, CENTERING_KEY) == b"0" and not centering_selected(self.params)

  def test_a_writer_turning_it_off_between_the_record_and_the_switch_leaves_it_off(self):
    # the same writer, landing straight before the switch of one that turns it on from off: the record it takes
    # away is the one just stored, so the switch that then lands is on without it, and is stored off again
    for switch_write_lands in (False, True):
      with self.subTest(switch_write_lands=switch_write_lands):
        store_pair(self.params, False, False)
        store, asked = choice.Watched(self.params), []
        other = choice.Watched(self.params) if switch_write_lands else OffDropped(self.params)

        def parked(asked=asked, other=other):
          asked.append(centering_selected(self.params))
          if len(asked) == 2:
            assert raw(self.params, CHOICE_KEY) == b"1"
            assert turn_off(other, PARKED) == CONFIRMED and raw(self.params, CHOICE_KEY) is None
          return True

        assert turn_on(store, parked) == REJECTED
        assert asked == [False, False] and store.changes == [*choice.ON, ("put_bool", CENTERING_KEY, False)]
        assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None
        assert not centering_selected(self.params) and not self.steering_reads_on()
        assert settle_at_start(self.params, TUNING_KEYS, tuning_usable) == NOT_ON

  def test_a_refused_turning_on_again_leaves_a_choice_that_stands(self):
    # review follow-up: on already as a parked choice, and the parked check answers yes and then no, as when a
    # drive starts. The record was stored again and then taken away for the check that failed: a request that
    # was refused turned lane centering off, as the drive began
    answers: dict[str, Any] = {"yes, then no": iter((True, False, False, False)), "no": iter((False,) * 4),
                               "yes, then cannot tell": iter((True, None, None, None))}
    for how, answer in answers.items():
      with self.subTest(parked=how):
        store_pair(self.params, False, True)
        nine = {key: raw(self.params, key) for key in (CENTERING_KEY, CHOICE_KEY, *TUNING)}
        store = choice.Watched(self.params)
        outcome = turn_on(store, lambda answer=answer: next(answer))
        assert outcome == (REJECTED if how == "no" else CONFIRMED)
        assert store.changes == [] and {key: raw(self.params, key) for key in nine} == nine, "nothing was stored, and nothing taken away"
        assert centering_selected(self.params) and self.steering_reads_on()
        assert settle_at_start(self.params, TUNING_KEYS, tuning_usable) == KEPT

    def fails():
      raise RuntimeError("cannot tell whether parked")

    store = choice.Watched(self.params)
    assert turn_on(store, fails) == REJECTED and store.changes == [] and centering_selected(self.params)

  def test_turning_it_on_again_is_confirmed_only_by_what_the_store_holds_then(self):
    # nothing is written, so there is nothing to read back but the whole of it, once more, after the parked check
    store_pair(self.params, False, True)
    assert turn_on(self.params, PARKED) == CONFIRMED
    # a setting of its own gone since: it is on, and is not the configuration a start keeps. Not turned on again
    put_file(self.params, GAIN, None)
    store = choice.Watched(self.params)
    assert turn_on(store, PARKED) == REJECTED and store.changes == []
    store_tuning(self.params)
    assert turn_on(self.params, PARKED) == CONFIRMED
    # the store busy for as long as a writer waits, after the parked check: not known, and nothing was stored
    holders = []

    def parked_then_busy():
      holders.append(hold_store(self.params, 2.5))
      return True

    store = choice.Watched(self.params)
    with mock.patch.object(lane_correction, "WRITER_WAIT", 0.05):
      assert turn_on(store, parked_then_busy) == UNCONFIRMED and store.changes == []
    for holder in holders:
      holder.join(10)
    assert centering_selected(self.params) and turn_on(self.params, PARKED) == CONFIRMED


class TestTheWholeOfItAtOneMoment(OpenpilotTestCase):
  """configuration(): the switch, the record, the hold, the leftover and lane centering's seven own settings, as
  the store held all of them at one moment, whoever writes while they are read."""

  def setup_method(self):
    self.params = Params()
    store_tuning(self.params, chosen=True)
    store_pair(self.params, False, False)

  def test_what_it_gives(self):
    held = configuration(self.params)
    assert held == Configuration(Reading(False, False, False, False), ALL_SEVEN, ALL_SEVEN) and held.whole and not held.chosen
    assert held.pair == (False, False)
    assert {key: type(value) for key, value in ALL_SEVEN.items()} == {key: bool if key == SWITCH_AMONG_THEM else float for key in TUNING}
    store_pair(self.params, False, True)
    held = configuration(self.params)
    assert held == Configuration(Reading(False, True, True, False), ALL_SEVEN, ALL_SEVEN) and held.whole and held.chosen
    assert held.pair == (False, True)
    # what a start keeps on is exactly what it calls chosen
    assert settle_at_start(self.params, TUNING_KEYS, tuning_usable) == KEPT
    for spoil, restore in ((lambda: hold(self.params, True), lambda: hold(self.params, None)),
                           (lambda: put_file(self.params, RETIRED_KEY, b"1"), lambda: put_file(self.params, RETIRED_KEY, None)),
                           (lambda: put_file(self.params, CHOICE_KEY, None), lambda: put_file(self.params, CHOICE_KEY, b"1")),
                           (lambda: put_file(self.params, GAIN, b"5.0"), lambda: put_file(self.params, GAIN, b"0.2"))):
      spoil()
      held = configuration(self.params)
      assert held is not None and not held.chosen and held.read == lane_correction.reading(self.params)
      restore()
      assert whole_choice(self.params)
    with start_environment():
      os.environ[HOLD_ENV] = "1"
      held = configuration(self.params)
      assert held is not None and held.read.held and held.whole and not held.chosen
    for key, spoils in UNUSABLE.items():
      for contents in spoils:
        with self.subTest(key=key, contents=contents):
          put_file(self.params, key, contents)
          held = configuration(self.params)
          assert held is not None and held.own is None and not held.whole and not held.chosen
          assert held.read == Reading(False, True, True, False), "the four are as they were stored"
          # and the pair every reader acts on, the steering process among them, is not on with them: nor is it off
          assert held.pair == (False, None) and lane_correction.snapshot(self.params) == (False, None)
          others = {name: value for name, value in ALL_SEVEN.items() if name != key}
          assert held.each is not None and {name: value for name, value in held.each.items() if name != key} == others, "the other six, read with it"
          put_file(self.params, key, TUNING[key][2])
    put_folder(self.params, GAIN)
    assert not whole_choice(self.params), "something in a setting's place that is no file"
    put_file(self.params, GAIN, b"0.2")
    assert whole_choice(self.params)

  def test_a_store_that_is_busy_or_cannot_be_read(self):
    holder = hold_store(self.params, 0.6)
    assert configuration(self.params) is None and configuration(self.params, 0.05) is None, "a write in progress: asked again"
    holder.join(10)
    assert configuration(self.params, 0.05) is not None

    class Nowhere(choice.Watched):
      def get_param_path(self, key=""):
        return os.path.join("/no/such/folder/d", key)

    nothing = Configuration(Reading(None, None, False, True), None)
    assert configuration(Nowhere(self.params)) == nothing and not nothing.whole and not nothing.chosen and nothing.read.held
    # its own settings cannot be named: nothing is known, and nothing is turned on or backed up as a choice
    store_pair(self.params, False, True)
    with cannot_be_imported("openpilot.sunnypilot.selfdrive.controls.lib.lane_centering"):
      assert configuration(self.params) == nothing
      store = choice.Watched(self.params)
      assert turn_on(store, PARKED) == REJECTED and store.changes == []
      assert store_value(store, GAIN, 0.3, PARKED) == REJECTED and store.changes == [] and raw(self.params, GAIN) == b"0.2"
    assert whole_choice(self.params)

  def test_no_write_lands_between_the_switch_and_its_settings(self):
    # Another writer stores one of the settings and turns lane centering on while all of it is being read. Read
    # one after the other, the setting came from before that writer and the switch from after it: on, beside a
    # value it was never on with. Here the writer waits until all of it is read
    started, done = threading.Event(), threading.Event()
    read_one, reader = lane_correction._held, threading.current_thread()
    writers: list[threading.Thread] = []
    waited: list[bool] = []

    def write():
      store = Params()
      assert store_value(store, GAIN, 0.8, PARKED) == CONFIRMED
      assert turn_on(store, PARKED) == CONFIRMED
      done.set()

    def one(values, key):
      held = read_one(values, key)
      if threading.current_thread() is reader and not started.is_set():  # the first of the seven, read by this thread
        started.set()
        writers.append(threading.Thread(target=write, daemon=True))
        writers[0].start()
        waited.append(done.wait(0.3))
      return held

    with mock.patch.object(lane_correction, "_held", one):
      first = configuration(self.params)
      writers[0].join(20)
      assert done.is_set() and not writers[0].is_alive()
    assert waited == [False], "the writer stored nothing while it was being read"
    assert first == Configuration(Reading(False, False, False, False), ALL_SEVEN, ALL_SEVEN), "all of it as before that writer"
    after = configuration(self.params)
    as_stored_after = {**ALL_SEVEN, GAIN: 0.8}
    assert after == Configuration(Reading(False, True, True, False), as_stored_after, as_stored_after) and after.chosen, "and then all of it as after"


class TestItsOwnSettingsCompleteNoChoice(OpenpilotTestCase):
  """store_value writes one of lane centering's own settings only where that can make nothing read as a choice at
  a later start that is none now: after a start that could store nothing that keeps lane centering off, the
  setting it left missing is all that shows the next start that the switch was never a whole configuration."""

  # The store as a start finds it, a start as the manager runs it, and the starts after it, as the tests of a start
  # make them. Their class is named only in here: named in the module, its tests would be collected a second time
  at_a_start: Any = choice.TestAtAStart
  OTHER_FILE = at_a_start.OTHER_FILE
  configure = at_a_start.configure
  files = at_a_start.files
  settle = at_a_start.settle
  cleanup = at_a_start.cleanup
  restart = at_a_start.restart
  never_on = at_a_start.never_on
  unsettled_start = at_a_start.unsettled_start
  STEPS = ("settle_lane_centering", "keep_lane_centering_evidence", "hold_lane_centering_off")

  def setup_method(self):
    self.params = Params()
    self.tuning = TUNING_KEYS
    self.usable = tuning_usable
    os.environ.pop(HOLD_ENV, None)  # as a start finds its environment. The test's own is put back after it

  @contextlib.contextmanager
  def a_manager(self):
    from openpilot.system.manager import manager
    with mock.patch.object(manager, "save_bootlog"), mock.patch.object(manager, "register", return_value="0" * 16), \
         mock.patch.object(manager, "migrate_rivpilot"):
      yield manager

  def test_a_setting_stored_after_a_start_that_could_store_nothing_turns_nothing_on(self):
    # review follow-up: the switch on beside its record, one setting of its own missing, and a start that could
    # store nothing: not off, not the record taken away, no hold. It holds lane centering off in its environment
    # and leaves that setting missing. The store takes writes again, and that setting alone is stored, parked:
    # by a screen, a remote write or a backup that holds it without the switch, all through store_value. That
    # completed the configuration, and the start after it, with nothing in its environment, kept it on
    with self.a_manager() as manager:
      for missing, ends in itertools.product(((GAIN,), (SWITCH_AMONG_THEM,), ("LaneCenteringOffset", GAIN)), (True, False)):
        with self.subTest(missing=missing, ends=ends):
          self.configure(False, True, missing=missing)
          self.unsettled_start(manager, self.STEPS, ends)
          assert raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, CHOICE_KEY) == b"1" and raw(self.params, HOLD_KEY) is None
          assert all(raw(self.params, key) is None for key in missing), "what shows it was no choice is where it was"
          assert os.environ.get(HOLD_ENV) == "1" and not centering_selected(self.params) and not off_in_store(self.params)
          for nth, key in enumerate(missing):
            store = choice.Watched(self.params)
            assert store_value(store, key, TUNING[key][1], PARKED) == CONFIRMED and raw(self.params, key) == TUNING[key][2]
            # stored off first, as that start would have stored it, and only then the setting
            settled = [] if nth else [*choice.SWITCH_OFF, *choice.CHOICE_GONE]
            assert store.changes == [*settled, ("put", key, TUNING[key][1])]
            assert off_in_store(self.params) and raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None
            assert not centering_selected(self.params)
          # the start after it, before any other cleanup: a new manager process, nothing in its environment
          del os.environ[HOLD_ENV]
          manager.manager_init()
          assert HOLD_ENV not in os.environ and not centering_selected(self.params), "not kept: nobody turned it on"
          assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None and raw(self.params, HOLD_KEY) is None
          assert all(raw(self.params, key) == TUNING[key][2] for key in missing), "the settings are as they were stored"
          self.never_on(1)
          # parked, and explicit: it comes back on only by being turned on, and is kept from then on
          assert turn_on(self.params, PARKED) == CONFIRMED and self.restart() == (KEPT, [])

  def test_the_setting_is_not_stored_where_lane_centering_cannot_be_stored_off_first(self):
    # the same start, and a store that still takes nothing that keeps lane centering off: the setting stays missing
    self.configure(False, True, missing=(GAIN,))
    os.environ[HOLD_ENV] = "1"  # as that start left its environment
    store = choice.NothingOfItLands(self.params)
    with choice.no_hold_file():
      assert store_value(store, GAIN, 0.2, PARKED) == REJECTED
    assert store.changes == choice.EVERYTHING, "everything that keeps it off was tried, and the setting never asked for"
    assert raw(self.params, GAIN) is None and raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, CHOICE_KEY) == b"1"
    assert not off_in_store(self.params) and not centering_selected(self.params)
    # nothing at all is asked of the store before the caller's own check has said parked
    store, asked = choice.NothingOfItLands(self.params), []
    assert store_value(store, GAIN, 0.2, lambda: bool(asked.append(1))) == REJECTED and store.changes == [] and asked == [1]
    # parked when it was stored off, and a drive started by the check straight before the setting: off, and no setting
    answers = iter((True, False))
    store = choice.Watched(self.params)
    assert store_value(store, GAIN, 0.2, lambda: next(answers)) == REJECTED
    assert store.changes == [*choice.SWITCH_OFF, *choice.CHOICE_GONE] and raw(self.params, GAIN) is None and off_in_store(self.params)
    # where only the hold's own file can be made, that is what keeps it off, and the setting is stored after it
    self.configure(False, True, missing=(GAIN,))
    os.environ[HOLD_ENV] = "1"
    store = choice.NothingOfItLands(self.params)
    assert store_value(store, GAIN, 0.2, PARKED) == CONFIRMED and store.changes == [*choice.EVERYTHING, ("put", GAIN, 0.2)]
    assert raw(self.params, HOLD_KEY) == b"1" and raw(self.params, CENTERING_KEY) == b"1" and raw(self.params, CHOICE_KEY) == b"1"
    assert off_in_store(self.params)
    del os.environ[HOLD_ENV]
    assert not centering_selected(self.params) and turn_on(self.params, PARKED) == REJECTED, "held off until a start settles it"
    outcome, changes = self.settle()
    assert outcome == TURNED_OFF and changes == [*choice.SWITCH_OFF, *choice.CHOICE_GONE, ("remove", HOLD_KEY)]
    self.never_on(1)
    assert turn_on(self.params, PARKED) == CONFIRMED and self.restart() == (KEPT, [])

  def test_where_a_setting_may_be_stored_as_it_is(self):
    # _own_setting_settled, over everything the four files can hold: the store by itself keeps lane centering off
    # (off_in_store), or lane centering runs now as a parked choice. Nothing else, and nothing that is not known
    settled = lane_correction._own_setting_settled
    self.configure(False, False)
    files = (None, b"0", b"1", b"", b"2")
    seen = 0
    for retired, switch, record, held, by_this_start in itertools.product(files, files, files, files, (False, True)):
      case = f"leftover {retired!r}, switch {switch!r}, record {record!r}, hold {held!r}, held by this start {by_this_start}"
      for key, contents in ((RETIRED_KEY, retired), (CENTERING_KEY, switch), (CHOICE_KEY, record), (HOLD_KEY, held)):
        put_file(self.params, key, contents)
      with start_environment():
        if by_this_start:
          os.environ[HOLD_ENV] = "1"
        kept_off = switch in (None, b"0") or record in (None, b"0") or held not in (None, b"0")
        runs = (switch, record) == (b"1", b"1") and held in (None, b"0") and retired in (None, b"0") and not by_this_start
        assert kept_off is off_in_store(self.params) and runs is centering_selected(self.params) and not (kept_off and runs), case
        assert settled(self.params) is (kept_off or runs), case
        seen += 1
    assert seen == 2 * 5 ** 4
    for key in (RETIRED_KEY, HOLD_KEY):
      put_file(self.params, key, None)
    for key in (CENTERING_KEY, CHOICE_KEY):
      put_file(self.params, key, b"1")
    assert settled(self.params) is True
    # a store that cannot be read, or stays busy, is not known: nothing is stored there

    class Nowhere(choice.Watched):
      def get_param_path(self, key=""):
        return os.path.join("/no/such/folder/d", key)

    store = Nowhere(self.params)
    assert settled(store) is None and store_value(store, GAIN, 0.3, PARKED) == REJECTED and store.changes == []
    holder = hold_store(self.params, 2.5)
    store = choice.Watched(self.params)
    with mock.patch.object(lane_correction, "WRITER_WAIT", 0.05):
      assert settled(self.params) is None and settled(self.params, 0.01) is None
      assert store_value(store, GAIN, 0.3, PARKED) == REJECTED and store.changes == []
    holder.join(10)
    assert raw(self.params, GAIN) == b"0.2" and settled(self.params) is True

  def test_what_storing_a_setting_asks_of_the_store_in_each_state(self):
    # Nothing but the setting, wherever the store keeps lane centering off by itself or it runs as a parked
    # choice: on, off, on without its record, held off in the store. And first everything a start would have
    # stored, wherever it does not run and nothing in the store says so
    put = [("put", GAIN, 0.3)]
    off_first = [*choice.SWITCH_OFF, *choice.CHOICE_GONE, *put]
    cases = (("on as a parked choice", {"retired": False, "centering": True}, False, put, True),
             ("on as a parked choice, nothing left", {"retired": None, "centering": True}, False, put, True),
             ("off", {"retired": False, "centering": False}, False, put, False),
             ("off, held off by this start", {"retired": False, "centering": False}, True, put, False),
             ("on with no record", {"retired": False, "centering": True, "chosen": False}, False, put, False),
             ("on with no record, held off by this start", {"retired": False, "centering": True, "chosen": False}, True, put, False),
             ("chosen, held off in the store", {"retired": False, "centering": True, "held": True}, False, put, False),
             ("chosen, held off by this start alone", {"retired": False, "centering": True}, True, off_first, False),
             ("chosen beside Blendful on", {"retired": True, "centering": True}, False, off_first, False),
             ("chosen beside a leftover that cannot be read", {"retired": b"2", "centering": True}, False, off_first, False),
             ("a switch that cannot be read beside the record", {"retired": False, "centering": b"2", "chosen": True}, False, off_first, False))
    for name, state, by_this_start, asked, runs in cases:
      with self.subTest(case=name):
        self.configure(**state)
        if by_this_start:
          os.environ[HOLD_ENV] = "1"
        assert centering_selected(self.params) is runs
        store = choice.Watched(self.params)
        assert store_value(store, GAIN, 0.3, PARKED) == CONFIRMED and store.changes == asked and raw(self.params, GAIN) == b"0.3"
        assert centering_selected(self.params) is runs, "a setting stored turns nothing on, and turns off nothing that runs"
        os.environ.pop(HOLD_ENV, None)
        assert (self.restart()[0] == KEPT) is runs and centering_selected(self.params) is runs

  def test_its_own_settings_get_no_default_from_a_start_that_cannot_even_name_them(self):
    # review follow-up: the manager asks the controller's own file for the seven names it stores no default for.
    # Where that file could not be imported it withheld none, and filled in the very setting that showed the
    # switch was no choice. The start that could not import it could not settle lane centering either
    from openpilot.sunnypilot.system import params_migration
    name = "openpilot.sunnypilot.selfdrive.controls.lib.lane_centering"
    seven = frozenset(key.encode() for key in TUNING)
    assert params_migration.LANE_CENTERING_OWN_SETTINGS == tuple(TUNING_KEYS) and len(seven) == 7
    assert params_migration.withheld_defaults(True) == seven
    with cannot_be_imported(name):
      with self.assertRaises(ImportError):
        from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS  # noqa: F401
      assert params_migration.withheld_defaults(True) == seven, "withheld all the same"
      assert params_migration.withheld_defaults(False) == frozenset()
    missing = (GAIN, SWITCH_AMONG_THEM)
    with self.a_manager() as manager:
      for ends in (True, False):
        with self.subTest(ends=ends):
          self.configure(False, True, missing=missing)
          self.params.remove("Version")
          with cannot_be_imported(name):
            self.unsettled_start(manager, self.STEPS, ends)
          after = self.files()
          assert after[CENTERING_KEY] == b"1" and after[CHOICE_KEY] == b"1" and HOLD_KEY not in after
          assert all(key not in after for key in missing), "no default was stored for what shows it was no choice"
          assert all(key in after for key in TUNING if key not in missing)
          assert os.environ.get(HOLD_ENV) == "1" and not centering_selected(self.params)
          assert (self.params.get("Version") is None) is ends, "and the rest of the start went on, where it was not cut short"
          # the start after it can name them, and its store takes what it is asked: stored off, and never kept
          del os.environ[HOLD_ENV]
          manager.manager_init()
          assert HOLD_ENV not in os.environ and not centering_selected(self.params)
          assert raw(self.params, CENTERING_KEY) == b"0" and raw(self.params, CHOICE_KEY) is None
          assert all(raw(self.params, key) is not None for key in TUNING), "and now each gets its default"
          self.never_on(1)
          assert turn_on(self.params, PARKED) == CONFIRMED and self.restart() == (KEPT, [])
