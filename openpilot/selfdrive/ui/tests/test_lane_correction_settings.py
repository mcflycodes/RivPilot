"""RivPilot: the lane centering switch on the device's own screens. It is chosen while parked, a press is the one
way a screen stores it on, and it is not turned on beside what an earlier build's Blendful switch left in the
settings store. There is no Blendful switch on any screen."""
import base64
import contextlib
import multiprocessing
import os
import threading
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

import raylib_nb as rl

import openpilot.cereal.messaging as messaging
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction as core
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CONFIRMED, REJECTED, RETIRED_KEY, UNCONFIRMED
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import hold, hold_store, leave, put_file, put_folder, start_environment, \
                                                                             store_busy, store_pair, store_tuning, values_folder
from openpilot.sunnypilot.sunnylink.parked_only import RemoteWriteRefused
from openpilot.system.ui.lib.application import MousePos

CENTERING = "LaneCenteringEnabled"
PRESSES = "lane_correction_presses"  # the thread that stores what was pressed


def landed():
  """Every press made so far has been dealt with: stored and read back, or not stored."""
  assert lane_correction.presses.wait(20), "a press was never dealt with"


def shown_by_a_frame_that_read_the_store() -> bool:
  """Whether the screen shows lane centering on, by a frame that read the store. A frame that finds the store busy
  shows the pair read last, and here that is the one from before the press: the remote settings service stores
  its count of saves straight after the switch, from a process of its own."""
  lane_correction._shown = (None, None)
  deadline = time.monotonic() + 10.0
  while lane_correction.pair() == (None, None) and time.monotonic() < deadline:
    time.sleep(0.001)
  return lane_correction.stored_on()


REAL_DEVICE = lane_correction.device


def cp(brand):
  return SimpleNamespace(brand=brand, steerControlType="torque", dashcamOnly=False, flags=0, steerActuatorDelay=0.1, notCar=False)


def device_state(started, valid=True):
  """What the device sends twice a second, as the screen's loop receives it."""
  msg = messaging.new_message("deviceState")
  msg.valid = valid
  msg.deviceState.started = started
  return msg.as_reader()


def panda_states(ignition):
  msg = messaging.new_message("pandaStates", 1)
  msg.pandaStates[0].pandaType = log.PandaState.PandaType.dos
  msg.pandaStates[0].ignitionLine = ignition
  return msg.as_reader()


class Asked:
  """What each thread asks of the settings store while this is open: every read of the switch, of what an earlier
  build left, or of IsOffroad, with how long it was willing to wait for a write in progress; every wait for the
  lock a writer takes; and every write of the switch that reaches the store."""
  def __init__(self):
    self.of_the_store: list[tuple[str, str, Any]] = []
    self.storing, self.most_storing = 0, 0

  def __enter__(self):
    read, lock, put_bool, store = core.read_switches, core.selection_lock, Params.put_bool, lane_correction.store
    whole, all_of_it = core.reading, core.configuration

    def read_switches(params, keys, wait=0.0):
      self.of_the_store.append((threading.current_thread().name, "read", wait))
      return read(params, keys, wait)

    def reading(params=None, wait=0.0):
      # the pair, the record of the parked choice and the hold, in one read
      self.of_the_store.append((threading.current_thread().name, "read", wait))
      return whole(params, wait)

    def configuration(params, wait=0.0):
      # the same with lane centering's seven own settings, in one read: what a frame and turning it on ask for
      self.of_the_store.append((threading.current_thread().name, "read", wait))
      return all_of_it(params, wait)

    def selection_lock(params, timeout=None):
      self.of_the_store.append((threading.current_thread().name, "lock", timeout))
      return lock(params, timeout)

    def put(params, key, value, block=False):
      if key == CENTERING:
        self.of_the_store.append((threading.current_thread().name, "write", value))
      put_bool(params, key, value, block)

    def one_press(params, key, state):
      self.storing += 1
      self.most_storing = max(self.most_storing, self.storing)
      try:
        return store(params, key, state)
      finally:
        self.storing -= 1

    self.patchers = [patch.object(core, "read_switches", read_switches), patch.object(core, "selection_lock", selection_lock),
                     patch.object(core, "reading", reading), patch.object(core, "configuration", configuration),
                     patch.object(lane_correction, "configuration", configuration),
                     patch.object(Params, "put_bool", put), patch.object(lane_correction, "store", one_press)]
    for patcher in self.patchers:
      patcher.start()
    return self

  def __exit__(self, *exc):
    for patcher in self.patchers:
      patcher.stop()

  def by(self, thread):
    return [(what, detail) for name, what, detail in self.of_the_store if name == thread]


class Store:
  """What the switch writes its own value to after a press, with the test looking on. It is put around whatever the
  screen gave the switch, not in its place: the write goes on to that, lands before the next line of the test, and
  is kept. `before_write` runs when the switch comes to write, which is after its press was handled."""
  def __init__(self, given):
    self.given = given
    self.writes = []
    self.before_write = None

  def put_bool(self, key, value, block=False):
    self.writes.append((key, value))
    if self.before_write is not None:
      self.before_write()
    self.given.put_bool(key, value, block=True)

  def __getattr__(self, name):
    return getattr(self.given, name)


def press_on_a_screen(contending, barrier, results):
  """A process of its own, as the device's screens are: a press that turns lane centering on. Its write is held,
  after all it read, until the other process is at its own write too, or for as long as the barrier allows."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  with reaching_turn_on(lane_correction, contending) as contended, held_before_writing(barrier) as together:
    lane_correction.press(True)
    landed()
    shown = shown_by_a_frame_that_read_the_store()
  results.put(("screen", shown, ui_state.params.get(CENTERING), list(together), list(contended)))


def remote_write(contending, barrier, results):
  """A process of its own, as the remote settings service is: a save that turns lane centering on, held the same way.
  It takes its turn for everything the request holds of lane centering, here the switch alone, before it comes
  to turn_on: it is met where it asks for that turn, so that either of the two may be the one to get it."""
  from openpilot.sunnypilot.sunnylink import parked_only
  from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
  with patch.object(sunnylinkd, "device_state", lambda: (False, 0.0)), \
       patch.object(sunnylinkd, "device_started", lambda: False), \
       reaching_turn_on(parked_only, contending, "selection_lock") as contended, held_before_writing(barrier) as together:
    try:
      sunnylinkd.saveParams({CENTERING: base64.b64encode(b"1").decode()})
      saved = True
    except RemoteWriteRefused:
      saved = False
  results.put(("remote", saved, Params().get(CENTERING), list(together), list(contended)))


class held_before_writing:
  def __init__(self, barrier):
    self.barrier, self.together, self.real = barrier, [], Params.put_bool

  def __enter__(self):
    def put_bool(params, key, value, block=False):
      if value and key == CENTERING:
        try:
          self.barrier.wait()
          self.together.append(True)
        except threading.BrokenBarrierError:
          self.together.append(False)
      self.real(params, key, value, block)
    self.patcher = patch.object(Params, "put_bool", put_bool)
    self.patcher.start()
    return self.together

  def __exit__(self, *exc):
    self.patcher.stop()


class reaching_turn_on:
  """Proves a worker reached its real turn_on, before the selection lock can make it lose without a store write.
  `at`: where it is met, for a worker that takes its turn before it comes to turn_on: where it asks for that turn."""
  def __init__(self, module, barrier, at="turn_on"):
    self.module, self.barrier, self.reached, self.at = module, barrier, [], at

  def __enter__(self):
    real = getattr(self.module, self.at)

    def turn_on(*args, **kwargs):
      try:
        self.barrier.wait()
        self.reached.append(True)
      except threading.BrokenBarrierError:
        self.reached.append(False)
      return real(*args, **kwargs)

    self.patcher = patch.object(self.module, self.at, turn_on)
    self.patcher.start()
    return self.reached

  def __exit__(self, *exc):
    self.patcher.stop()


class Screen:
  """One screen's lane centering switch, big or small, driven the way the screen drives it, and the screen of the
  driving model's settings beside it, where an earlier build had its Blendful switch."""
  def __init__(self, small):
    from openpilot.selfdrive.ui.ui_state import ui_state
    self.small, self.ui_state = small, ui_state
    self.steering: Any
    self.models: Any
    switch: Any
    widget: Any
    if small:
      from openpilot.selfdrive.ui.mici.layouts.settings import driving
      from openpilot.selfdrive.ui.sunnypilot.mici.layouts import models
      self.steering, self.models = driving.DrivingLayoutMici(), models.ModelsLayoutMici()
      switch = widget = dict(self.steering._refresh_toggles)[CENTERING]
    else:
      from openpilot.selfdrive.ui.sunnypilot.layouts.settings import models, steering
      self.steering, self.models = steering.SteeringLayout(), models.ModelsLayout()
      switch = self.steering._lane_centering_toggle.action_item
      widget = switch.toggle
    self.switch: Any = switch
    self.widget: Any = widget
    self.store = Store(self.widget.params)
    self.widget.params = self.store

  def update(self):
    self.steering._update_state()
    self.models._update_state()
    if self.small and self.ui_state.CP is not None and self.ui_state.CP.brand == "rivian":
      self.switch.refresh()  # the small screen re-reads its switches when the panel is shown

  def shown(self):
    return self.switch._checked if self.small else self.switch.get_state()

  def enabled(self):
    return bool(self.switch.enabled)

  def text(self):
    return self.switch.value if self.small else self.steering._lane_centering_toggle.description

  def says_to_restart(self):
    return "restart" in self.text().lower()

  def press(self, force=False, before_own_write=None):
    """A touch on the switch, released: the widget's own handling of it, all of it, and then the press dealt with
    by the thread that stores it. `force` is a touch that gets through although the screen shows it locked.
    `before_own_write` happens after the press was stored and before the widget stores its own value, if it
    stores one: the widget comes to that as soon as the press is handed over, so it is held there until then."""
    if not (force or self.enabled()):
      return
    self.touch(None if before_own_write is None else lambda: (landed(), before_own_write()))
    landed()
    self.update()

  def touch(self, before_own_write=None):
    """The touch alone, as the screen's loop handles it: it does not wait for the press to be stored."""
    self.store.before_write = before_own_write
    try:
      self.widget._handle_mouse_release(MousePos(0, 0))
    finally:
      self.store.before_write = None


class Screens(OpenpilotTestCase):
  """A Rivian, parked, with the screens' own state stood in for: `car` sets what the screen takes the car and the
  drive to be."""
  def setup_method(self):
    self.setup_screens()

  def setup_screens(self):
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.system.ui.lib.application import gui_app
    # no window in tests: widgets get stand-in fonts and textures
    for name in ("font", "texture"):
      patcher = patch.object(gui_app, name, return_value=MagicMock())
      patcher.start()
      self.addCleanup(patcher.stop)
    # a notice opens its description, which is measured; and labels look for emoji in an asset this needs none of
    for patcher in (patch.object(rl, "measure_text_ex", return_value=rl.Vector2(10, 10)),
                    patch("openpilot.system.ui.widgets.label.replace_emoji", lambda text, chars: (text, {}))):
      patcher.start()
      self.addCleanup(patcher.stop)
    self.ui_state = ui_state
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)  # as the manager stores it while parked
    store_tuning(self.params)  # and each of lane centering's seven own settings, at its default: it is turned on only beside all of them
    self.car(brand="rivian", offroad=True, tinygrad=True)
    # the device state the screen's loop last received: just arrived, and saying what the screen takes the drive to be
    patcher = patch.object(lane_correction, "device", lambda: (bool(self.ui_state.started), 0.0))
    patcher.start()
    self.addCleanup(patcher.stop)
    self.addCleanup(landed)  # before anything above is undone

  @contextlib.contextmanager
  def another_writer(self):
    """Another writer in the middle of turning lane centering on: the lock every such writer takes is held until
    the test lets it go, and a press waits for it as long as that takes."""
    held, let_go = threading.Event(), threading.Event()

    def hold():
      with core.selection_lock(self.params, timeout=20):
        held.set()
        let_go.wait(60)

    thread = threading.Thread(target=hold)
    with patch.object(core, "LOCK_TIMEOUT", 60.0):
      thread.start()
      try:
        assert held.wait(20)
        yield let_go.set
        let_go.set()
        thread.join(20)
        landed()
      finally:
        let_go.set()
        thread.join(20)

  def car(self, brand=None, offroad=None, tinygrad=None):
    """`tinygrad`: which of the two model runtimes the manager launches, the one for the Default model (False) or
    the one that runs every other model (True). Nothing on these screens goes by it."""
    for name, value in (("CP", None if brand is None else cp(brand)), ("started", None if offroad is None else not offroad)):
      if value is not None:
        patcher = patch.object(self.ui_state, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
    if tinygrad is not None:
      runner = custom.ModelManagerSP.Runner.tinygrad if tinygrad else custom.ModelManagerSP.Runner.stock
      self.params.put("ModelRunnerTypeCache", int(runner), block=True)
    patcher = patch.object(self.ui_state, "params", self.params)
    patcher.start()
    self.addCleanup(patcher.stop)

  def press(self, state):
    """A press handled and dealt with. What the switch then shows, and whether the press was stored."""
    landed()
    del lane_correction.presses.results[:]  # only the last few are kept: start from none
    lane_correction.press(state)
    landed()
    return lane_correction.stored_on(), (CENTERING, state, CONFIRMED) in lane_correction.presses.results

  def stored(self):
    """The pair as read from the store: what an earlier build left of its Blendful switch, and lane centering."""
    return core.stored(self.params)

  def file(self, key=CENTERING):
    """Exactly what that file holds, or None for no file."""
    path = self.params.get_param_path(key)
    if not os.path.lexists(path):
      return None
    with open(path, "rb") as f:
      return f.read()

  def store(self, left, centering):
    """`left`: what an earlier build left of its Blendful switch, None for nothing. `centering`: the switch as the
    store stores it, None for never stored."""
    store_pair(self.params, left, centering)

  def screen(self, small, left=None, centering=False):
    """A screen opened on the given stored values: by default nothing left by an earlier build, and lane centering
    off as the manager stores it at a start that found nothing stored."""
    self.store(left, centering)
    screen = Screen(small)
    screen.update()
    return screen


class TestLaneCenteringSwitch(Screens):
  def open_on(self, small, left, centering):
    """A screen opened on a store whose lane centering file holds exactly `centering`. None is no file at all: a
    switch never stored, which is also how a start finds it after a build without the setting has deleted it."""
    leave(self.params, left)
    put_file(self.params, CENTERING, centering)
    screen = Screen(small)
    screen.update()
    return screen

  def test_no_screen_has_a_blendful_switch(self):
    assert self.params.get_default_value(CENTERING) is False and RETIRED_KEY.encode() not in self.params.all_keys()
    for small in (False, True):
      for brand in ("rivian", "toyota"):
        for tinygrad in (True, False):
          with self.subTest(small=small, brand=brand, tinygrad=tinygrad):
            self.car(brand=brand, tinygrad=tinygrad)
            screen = self.screen(small)
            for layout in (screen.models, screen.steering):
              assert not [name for name in vars(layout) if "blendful" in name.lower()], vars(layout).keys()
            assert self.file(RETIRED_KEY) is None, "and opening them stores nothing for it"

  def test_off_until_pressed_on_while_parked(self):
    # Stored off, as the manager stores it at a start that found nothing, or no file at all. Shown off, nothing
    # selected, and nothing a screen does stores it but a press that turns it on, made while parked: not opening
    # the screen, not redrawing it, not a touch while driving, and not a touch the store's own parked record does
    # not bear out. Whatever driving model is in use
    for small in (False, True):
      for stored in (b"0", None):
        for tinygrad in (True, False):
          with self.subTest(small=small, stored=stored, tinygrad=tinygrad):
            self.car(tinygrad=tinygrad)
            screen = self.open_on(small, None, stored)
            assert not screen.shown() and not lane_correction.stored_on()
            # shown off either way. To a steering process only the stored one is somebody's off; no file is not on
            assert self.stored() == (False, False if stored else None) and core.selection(self.params) == core.NONE
            held = core.configuration(self.params)
            assert held is not None and held.pair == (False, False), "as a screen reads it"
            assert screen.enabled() and not screen.says_to_restart() and lane_correction.notice() == ""
            for _ in range(3):
              screen.update()
            assert self.file() == stored and screen.store.writes == []
            with patch.object(self.ui_state, "started", True):  # driving: locked, and a touch that gets through stores nothing
              screen.update()
              assert not screen.enabled()
              screen.press()
              screen.press(force=True)
              assert self.file() == stored and not screen.shown()
            screen.update()
            self.params.put_bool("IsOffroad", False, block=True)  # the manager has recorded a drive: nothing is stored
            screen.press(force=True)
            assert self.file() == stored and not screen.shown() and core.selection(self.params) == core.NONE
            self.params.put_bool("IsOffroad", True, block=True)
            screen.press()  # the driver's own press, parked: the one thing a screen turns it on by
            assert self.file() == b"1" and screen.shown()
            assert self.stored() == (False, True) and core.selection(self.params) == core.CENTERING
            screen.press()  # and off again is stored as off, not removed
            assert self.file() == b"0" and not screen.shown() and core.selection(self.params) == core.NONE
            assert self.file(RETIRED_KEY) is None

  def test_not_turned_on_beside_a_setting_of_its_own_that_is_missing_or_cannot_be_used(self):
    # review follow-up: a press turned it on beside a setting of its own that was missing, or stored as no value
    # of it, and steering selected it at once: a configuration the next start would have stored off
    gain = "LaneCenteringGain"
    for small in (False, True):
      for contents in (None, b"5.0", b""):
        with self.subTest(small=small, gain=contents):
          put_file(self.params, gain, contents)
          screen = self.open_on(small, None, b"0")
          screen.press()
          assert lane_correction.presses.results[-1] == (CENTERING, True, REJECTED)
          assert self.file() == b"0" and not screen.shown() and core.selection(self.params) == core.NONE
          assert self.file(core.CHOICE_KEY) is None and self.file(gain) == contents, "nothing was stored"
          # that setting pressed to a value of its own, parked, and then the switch: on, and kept by the starts after it
          assert lane_correction.store(self.params, gain, 0.6) == CONFIRMED
          screen.press()
          assert lane_correction.presses.results[-1] == (CENTERING, True, CONFIRMED)
          assert self.file() == b"1" and screen.shown() and core.selection(self.params) == core.CENTERING
          from openpilot.sunnypilot.system.params_migration import settle_lane_centering
          with start_environment():
            assert settle_lane_centering(self.params) == core.KEPT
          screen.press()
          assert self.file() == b"0" and not screen.shown()

  def test_on_beside_a_setting_of_its_own_that_is_missing_or_cannot_be_used_is_shown_off(self):
    # review follow-up: steering selected lane centering on a default in place of a setting of its own that was
    # missing, or stored as no value of it. It does not now, and the screen shows what steering does: off, though
    # the switch's own file says on beside its record. A press turns nothing on beside that setting. The setting
    # stored again while parked stores lane centering off first, and a press then turns it on
    gain = "LaneCenteringGain"
    for small in (False, True):
      for contents in (None, b"5.0", b""):
        with self.subTest(small=small, gain=contents):
          screen = self.screen(small, None, True)
          assert screen.shown() and lane_correction.stored_on() and core.selection(self.params) == core.CENTERING
          put_file(self.params, gain, contents)
          screen.update()
          assert not screen.shown() and not lane_correction.stored_on() and lane_correction.pair() == (False, None)
          assert core.selection(self.params) == core.NONE and core.snapshot(self.params) == (False, None)
          assert lane_correction.notice() == "" and screen.enabled()
          screen.press()
          assert lane_correction.presses.results[-1] == (CENTERING, True, REJECTED) and not screen.shown()
          assert self.file() == b"1" and self.file(core.CHOICE_KEY) == b"1" and self.file(gain) == contents, "nothing was stored"
          assert lane_correction.store(self.params, gain, 0.6) == CONFIRMED
          assert self.file() == b"0" and self.file(core.CHOICE_KEY) is None, "stored off first, as a start would have stored it"
          screen.update()
          assert not screen.shown() and core.selection(self.params) == core.NONE
          screen.press()
          assert lane_correction.presses.results[-1] == (CENTERING, True, CONFIRMED)
          assert self.file() == b"1" and screen.shown() and core.selection(self.params) == core.CENTERING
          screen.press()
          assert self.file() == b"0" and not screen.shown()

  def test_a_setting_pressed_after_a_start_that_could_store_nothing_turns_nothing_on(self):
    # review follow-up: the switch on beside its record, one setting of its own missing, and a start that could
    # store nothing and holds lane centering off in its environment alone. That setting pressed to a value while
    # parked completed the configuration, and the start after it kept lane centering on with nobody choosing it
    from openpilot.sunnypilot.system.params_migration import settle_lane_centering
    gain = "LaneCenteringGain"
    with start_environment():
      for parked in (True, False):
        with self.subTest(parked=parked):
          self.store(None, True)
          put_file(self.params, gain, None)
          os.environ[core.HOLD_ENV] = "1"  # all that start could do
          assert self.file() == b"1" and self.file(core.CHOICE_KEY) == b"1" and not core.off_in_store(self.params)
          assert core.selection(self.params) == core.NONE
          self.params.put_bool("IsOffroad", parked, block=True)
          outcome = lane_correction.store(self.params, gain, 0.2)
          if parked:
            # stored off first, as that start would have stored it, and only then the setting
            assert outcome == CONFIRMED and self.file(gain) == b"0.2"
            assert self.file() == b"0" and self.file(core.CHOICE_KEY) is None and core.off_in_store(self.params)
          else:
            assert outcome == REJECTED and self.file(gain) is None, "a drive has started: nothing is stored, and neither is off"
            assert self.file() == b"1" and self.file(core.CHOICE_KEY) == b"1"
          del os.environ[core.HOLD_ENV]  # the start after it: a new manager process
          assert settle_lane_centering(self.params) != core.KEPT
          assert core.selection(self.params) == core.NONE and self.file() == b"0"
          os.environ.pop(core.HOLD_ENV, None)
    self.params.put_bool("IsOffroad", True, block=True)

  def test_one_that_is_not_a_plain_on_shows_off_and_is_turned_on_only_by_a_press(self):
    # Empty, as a write cut short leaves it, or anything else that is not exactly on or off: not on, shown off, and
    # nothing runs. A press while parked stores a plain on. Nothing else stores anything
    for small in (False, True):
      for held in (b"", b"2", b"1\n", b"11", b"true"):
        with self.subTest(small=small, held=held):
          screen = self.open_on(small, None, held)
          assert not screen.shown() and not lane_correction.stored_on()
          assert self.stored() == (False, None) and core.selection(self.params) == core.NONE
          for _ in range(3):
            screen.update()
          assert self.file() == held and screen.store.writes == [], "showing it stores nothing"
          with patch.object(self.ui_state, "started", True):
            screen.update()
            screen.press(force=True)
            assert self.file() == held and not screen.shown()
          screen.update()
          assert self.file() == held and screen.enabled()
          screen.press()
          assert self.file() == b"1" and screen.shown() and core.selection(self.params) == core.CENTERING

  def test_not_turned_on_beside_what_an_earlier_build_left(self):
    # The file an earlier build kept its Blendful switch in, still in the store and not plainly off: on, or nothing
    # that can be read. Lane centering is shown off and locked, the screen says to restart, and no touch turns it
    # on. Nothing a screen does writes or removes the leftover: a start does (settle_at_start, then the store's
    # own clearing), and after it the switch can be turned on
    ways = (("on", lambda: leave(self.params, True)), ("empty", lambda: leave(self.params, b"")), ("a 2", lambda: leave(self.params, b"2")),
            ("a 0 and a line end", lambda: leave(self.params, b"0\n")), ("a folder", lambda: put_folder(self.params, RETIRED_KEY)))
    for small in (False, True):
      for name, spoil in ways:
        with self.subTest(small=small, left=name):
          screen = self.screen(small)
          spoil()
          before = self.file(RETIRED_KEY) if name != "a folder" else None
          screen.update()
          assert not screen.shown() and not screen.enabled() and screen.says_to_restart()
          assert lane_correction.refused(True) and not lane_correction.changeable()
          screen.press()
          screen.press(force=True)
          assert self.press(True) == (False, False), "nor a press that reached the helper itself"
          lane_correction.presses.submit(self.params, CENTERING, True)  # nor one handed straight to the thread that stores
          landed()
          assert lane_correction.presses.results[-1] == (CENTERING, True, REJECTED)
          assert self.file() == b"0" and core.selection(self.params) == core.NONE
          if name == "a folder":
            assert os.path.isdir(self.params.get_param_path(RETIRED_KEY))
          else:
            assert self.file(RETIRED_KEY) == before, "the screen leaves the leftover alone"
          # the start: the leftover is gone, nothing was stored on in its place, and a press now turns it on
          put_file(self.params, RETIRED_KEY, None)
          screen.update()
          assert not screen.shown() and screen.enabled() and not screen.says_to_restart()
          screen.press()
          assert self.file() == b"1" and screen.shown() and core.selection(self.params) == core.CENTERING
    # one left plainly off is not in the way
    for small in (False, True):
      screen = self.screen(small, left=False)
      assert screen.enabled() and not screen.says_to_restart()
      screen.press()
      assert self.stored() == (False, True) and self.file(RETIRED_KEY) == b"0"

  def test_stored_on_beside_what_an_earlier_build_left_is_shown_not_running_and_can_be_turned_off(self):
    # As an update from a build that had both on leaves the store until the first start has settled it: nothing
    # runs. The switch shows what is stored, says to restart, and can be turned off, not back on
    for small in (False, True):
      for left in (True, b"2"):
        with self.subTest(small=small, left=left):
          screen = self.screen(small, left=left, centering=True)
          assert core.selection(self.params) == core.NONE and core.held_off(self.params)
          assert screen.shown() and screen.enabled() and screen.says_to_restart()
          for _ in range(3):
            screen.update()
          assert self.file() == b"1" and screen.store.writes == [], "looking at the screen changes nothing"
          screen.press()
          assert self.file() == b"0" and not screen.shown() and not screen.enabled(), "and it cannot be turned back on beside it"
          screen.press(force=True)
          assert self.file() == b"0" and core.selection(self.params) == core.NONE

  def test_stored_on_without_the_record_of_a_parked_choice_is_shown_off_and_a_press_chooses_it(self):
    # What a build that declared it on by default left until the first start has stored it off, or any write that
    # is not the parked choice: the switch file says on and nothing runs. The screen shows off, says nothing of a
    # restart, and a press while parked turns it on as a choice. Looking at the screen stores nothing
    for small in (False, True):
      for left in (None, False):
        with self.subTest(small=small, left=left):
          store_pair(self.params, left, True, chosen=False)
          screen = Screen(small)
          for _ in range(3):
            screen.update()
          assert self.file() == b"1" and self.file(core.CHOICE_KEY) is None and screen.store.writes == []
          assert self.stored() == (False, None) and core.selection(self.params) == core.NONE
          assert not screen.shown() and screen.enabled() and not screen.says_to_restart() and lane_correction.notice() == ""
          assert not lane_correction.stored_on() and lane_correction.changeable()
          with patch.object(self.ui_state, "started", True):  # and not while driving
            screen.update()
            screen.press()
            screen.press(force=True)
            assert self.file(core.CHOICE_KEY) is None and not screen.shown()
          screen.update()
          screen.press()
          assert lane_correction.presses.results[-1] == (CENTERING, True, CONFIRMED)
          assert self.file() == b"1" and self.file(core.CHOICE_KEY) == b"1" and screen.shown()
          assert self.stored() == (False, True) and core.selection(self.params) == core.CENTERING
          screen.press()
          assert self.file() == b"0" and self.file(core.CHOICE_KEY) is None and not screen.shown(), "and off takes the record with it"

  def test_held_off_is_shown_off_and_locked_until_a_start_settles_it(self):
    # A start that had to store lane centering off and could not holds it off: in the store, or for the processes
    # of that start. Whatever the switch and its record say, nothing runs, the screen shows off and says to
    # restart, and no touch turns it on. Nothing a screen does lifts the hold: a start does, and after it the
    # switch can be turned on
    ways = (("in the store", lambda: hold(self.params, True), lambda: hold(self.params, None)),
            ("in the store, as something that is no plain value", lambda: hold(self.params, b""), lambda: hold(self.params, None)),
            ("for the processes of this start", lambda: os.environ.__setitem__(core.HOLD_ENV, "1"), lambda: os.environ.pop(core.HOLD_ENV)))
    for small in (False, True):
      for name, hold_it, lift in ways:
        for centering in (True, False):
          with self.subTest(small=small, held=name, centering=centering):
            screen = self.screen(small, centering=centering)
            hold_it()
            screen.update()
            assert core.selection(self.params) == core.NONE and lane_correction.held()
            assert not screen.shown() and not screen.enabled() and screen.says_to_restart()
            assert lane_correction.notice() == lane_correction.HELD and lane_correction.short_notice() == "restart while parked"
            assert lane_correction.refused(True) and not lane_correction.changeable()
            before = self.file(), self.file(core.CHOICE_KEY), self.file(core.HOLD_KEY)
            screen.press()
            screen.press(force=True)
            assert self.press(True) == (False, False), "nor a press that reached the helper itself"
            lane_correction.presses.submit(self.params, CENTERING, True)  # nor one handed straight to the thread that stores
            landed()
            assert lane_correction.presses.results[-1] == (CENTERING, True, REJECTED)
            assert (self.file(), self.file(core.CHOICE_KEY), self.file(core.HOLD_KEY)) == before, "the screen changes none of it"
            assert core.selection(self.params) == core.NONE
            # the start: it stores the switch off, takes the record away and lifts the hold. Then a press turns it on
            lift()
            store_pair(self.params, None, False)
            screen.update()
            assert not screen.shown() and screen.enabled() and not screen.says_to_restart() and lane_correction.notice() == ""
            screen.press()
            assert self.file() == b"1" and screen.shown() and core.selection(self.params) == core.CENTERING
    # beside a leftover the screen says what the leftover says: either way it is a restart
    screen = self.screen(False, left=True, centering=False)
    hold(self.params, True)
    screen.update()
    assert lane_correction.notice() == lane_correction.LEFTOVER and not screen.enabled()
    hold(self.params, None)

  def test_locked_while_driving(self):
    for left, centering in ((None, True), (None, False), (True, False), (True, True), (False, True)):
      for small in (False, True):
        with self.subTest(left=left, centering=centering, small=small), patch.object(self.ui_state, "started", True):
          screen = self.screen(small, left, centering)
          assert not screen.enabled()
          screen.press()
          screen.press(force=True)
          assert self.params.get(CENTERING) is centering and screen.shown() == centering

  def test_a_store_that_cannot_be_read_allows_nothing_to_be_turned_on(self):
    class Unreadable:
      def get(self, key, return_default=False):
        raise OSError("unreadable")

      get_bool = get_param_path = get

    with patch.object(self.ui_state, "params", Unreadable()), patch.object(lane_correction, "_shown", (None, None)):
      assert lane_correction.pair() == (None, None)
      assert not lane_correction.stored_on()
      assert not lane_correction.changeable()
      assert lane_correction.refused(True)
      assert lane_correction.press(True) is False
      assert not lane_correction.presses.busy(), "nothing was handed over to be stored"
      assert lane_correction.notice() == "", "and a store that says nothing says nothing of a leftover"

  def test_not_shown_on_another_car_and_nothing_is_stored_there(self):
    for brand in ("toyota", "honda"):
      for left, centering in ((None, False), (None, True), (True, True)):
        with self.subTest(brand=brand, left=left, centering=centering):
          self.car(brand=brand, offroad=True)
          screen = self.screen(False, left, centering)
          for item in (screen.steering._lane_centering_toggle, screen.steering._lane_centering_settings_button):
            assert not item.is_visible
          small = self.screen(True, left, centering)
          assert not small.switch.is_visible
          for _ in range(3):
            screen.update()
            small.update()
          assert self.params.get(CENTERING) is centering and screen.store.writes == [] and small.store.writes == []

  def test_a_press_and_a_remote_write_that_turn_it_on_together(self):
    # A press on the switch while the remote settings service turns it on too, each in a process of its own and
    # each held at its write until the other is at its own. Each takes its turn under the one lock, so they are
    # never at their writes together, and both find it stored on.
    from opendbc.car.structs import car
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    self.params.put_bool("IsOffroad", True, block=True)
    ctx = multiprocessing.get_context("fork")
    for _ in range(2):
      self.store(None, False)
      contending, barrier, results = ctx.Barrier(2, timeout=30), ctx.Barrier(2, timeout=0.3), ctx.Queue()
      with patch.object(core, "LOCK_TIMEOUT", 20.0):  # a loaded host: the second waits out the first's held write
        processes = [ctx.Process(target=press_on_a_screen, args=(contending, barrier, results)),
                     ctx.Process(target=remote_write, args=(contending, barrier, results))]
        for process in processes:
          process.start()
      got = {who: (accepted, stored, together, contended) for who, accepted, stored, together, contended in
             (results.get(timeout=60) for _ in processes)}
      for process in processes:
        process.join(10)
      assert all(process.exitcode == 0 for process in processes), [(process.pid, process.exitcode) for process in processes]
      assert got["screen"][3] == [True] and got["remote"][3] == [True], ("both reached turn_on", got)
      assert got["screen"][0] is True and got["remote"][0] is True, got
      assert self.stored() == (False, True)
      # One of them was at its write, alone. The other read only once that one had stored, found lane centering
      # on as that parked choice, and wrote nothing (review follow-up). Without the lock both are at their writes together
      assert got["screen"][2] + got["remote"][2] == [False], "the two were at their writes together"

  def test_a_press_made_while_the_setting_is_being_changed_elsewhere_stores_nothing(self):
    self.store(None, False)
    with patch.object(core, "LOCK_TIMEOUT", 0.05), core.selection_lock(self.params):
      assert self.press(True) == (False, False)
      assert self.params.get(CENTERING) is False
      self.params.put_bool(CENTERING, True, block=True)
      assert self.press(False) == (False, True) and self.params.get(CENTERING) is False, "turning it off waits for nobody"
    assert self.press(True) == (True, True) and self.params.get(CENTERING) is True

  def test_a_drive_that_starts_while_a_press_waits_its_turn(self):
    self.store(None, False)
    held = threading.Event()

    def another_writer():
      with core.selection_lock(self.params):
        held.set()
        time.sleep(0.2)
        self.ui_state.started = True  # the drive starts while the press is waiting

    thread = threading.Thread(target=another_writer)
    thread.start()
    assert held.wait(5)
    assert self.press(True) == (False, False)
    thread.join(5)
    assert self.params.get(CENTERING) is False

  def remote(self, **values):
    """A Sunnylink save, start to finish."""
    from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
    sunnylinkd.saveParams({key: base64.b64encode(b"1" if value else b"0").decode() for key, value in values.items()})

  def rivian_for_sunnylink(self):
    from opendbc.car.structs import car
    from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    self.params.put_bool("IsOffroad", True, block=True)
    # These are expected successful remote writes while parked: Sunnylink has fresh, valid started=False evidence.
    for name, value in (("device_state", lambda: (False, 0.0)), ("device_started", lambda: False)):
      patcher = patch.object(sunnylinkd, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)

  def test_a_remote_change_right_after_the_press_was_handled_is_kept(self):
    # The driver presses the switch. The press is handled and stored. Before the widget is done with the touch,
    # Sunnylink changes it the other way, a request it is right to accept. Whatever the widget does after that,
    # with the value it was pressed to, must not undo it: not put it back on, and not turn it back off
    self.rivian_for_sunnylink()
    for small in (False, True):
      for pressed_to in (True, False):
        with self.subTest(small=small, pressed_to=pressed_to):
          screen = self.screen(small, centering=not pressed_to)
          handled = []

          def change_remotely(pressed_to=pressed_to, handled=handled):
            handled.append(self.params.get(CENTERING))
            self.remote(**{CENTERING: not pressed_to})
            assert self.params.get(CENTERING) is (not pressed_to)

          screen.press(before_own_write=change_remotely)
          assert handled == [pressed_to], "the press itself had gone through, and the widget came to store its own value after it"
          assert self.params.get(CENTERING) is (not pressed_to) and screen.shown() is (not pressed_to)

  def test_the_switch_stores_nothing_of_its_own(self):
    # every value stored for the setting from a screen goes through the press: the widget's own write does not
    # reach the store, on either screen, for a press either way
    real = Params.put_bool
    for small in (False, True):
      with self.subTest(small=small):
        screen = self.screen(small)
        for turned_to in (True, False):
          stored_by = []

          def put_bool(params, name, value, block=False, stored_by=stored_by, real=real):
            stored_by.append((name, value, threading.current_thread().name))
            real(params, name, value, block)

          del screen.store.writes[:]
          with patch.object(Params, "put_bool", put_bool):
            screen.press()
          assert self.params.get(CENTERING) is turned_to
          assert [name for name, _ in screen.store.writes] == [CENTERING], "the widget did come to write"
          # turned on, the record that it was chosen while parked is stored straight before it, by the press as well
          record = [(core.CHOICE_KEY, True, PRESSES)] if turned_to else []
          assert stored_by == [*record, (CENTERING, turned_to, PRESSES)], "one write reached the store, and the widget's own was not it"
          assert self.file(core.CHOICE_KEY) == (b"1" if turned_to else None)


class TestPressesOffTheLoop(Screens):
  """The screen's loop draws every frame and must not wait for the settings store: not for another writer, not for
  a write in progress, not for the disk. A press is stored by a thread of its own, and shown once it is read back."""

  def test_the_loop_asks_the_store_for_nothing_it_would_have_to_wait_for(self):
    for small in (False, True):
      with self.subTest(small=small):
        screen = self.screen(small)
        loop = threading.current_thread().name
        with Asked() as asked:
          for turned_to in (True, False):
            for _ in range(5):
              screen.update()
            screen.touch()
            for _ in range(5):
              screen.update()
            landed()
            screen.update()
            assert screen.shown() is turned_to and self.params.get(CENTERING) is turned_to
        by_the_loop = asked.by(loop)
        assert len(by_the_loop) > 20 and set(by_the_loop) == {("read", 0.0)}, set(by_the_loop)
        by_the_press = asked.by(PRESSES)
        assert [detail for what, detail in by_the_press if what == "write"] == [True, False]
        assert [what for what, _ in by_the_press].count("lock") == 1, "turning it on takes its turn, turning it off does not"
        assert {name for name, _, _ in asked.of_the_store} == {loop, PRESSES}

  def test_a_touch_is_handled_at_once_while_another_writer_holds_the_lock(self):
    # The press has to wait for the other writer. The loop does not: the touch is handled, frames go on being
    # drawn with the switch as stored, and the press lands when the other writer is done
    for small in (False, True):
      with self.subTest(small=small):
        screen = self.screen(small)
        with self.another_writer() as let_go:
          start = time.monotonic()
          screen.touch()
          handled = time.monotonic() - start
          assert lane_correction.presses.busy(), "handed over, and waiting for the lock"
          for _ in range(50):
            screen.update()
            assert not screen.shown() and self.params.get(CENTERING) is False, "shown as stored: not on yet"
            assert not screen.enabled(), "no second press while one is being stored"
          assert lane_correction.presses.busy() and handled < 5.0, handled  # far less: the bound is only against a hang
          let_go()
          landed()
        screen.update()
        assert screen.shown() and self.params.get(CENTERING) is True and screen.enabled()
        assert lane_correction.presses.results[-1] == (CENTERING, True, CONFIRMED)

  def test_frames_do_not_wait_while_the_store_is_writing(self):
    # The store's own lock, held as it is for the length of every write of any value. What is shown is what was
    # read last, and nothing waits
    for small in (False, True):
      screen = self.screen(small, centering=True)
      loop = threading.current_thread().name
      with store_busy(self.params), Asked() as asked:
        start = time.monotonic()
        for _ in range(60):
          screen.update()
          assert lane_correction.stored_on() and lane_correction.pair() == (False, True), "the pair read last"
          assert lane_correction.changeable() and not screen.says_to_restart()
        took = time.monotonic() - start
        assert set(asked.by(loop)) == {("read", 0.0)} and took < 10.0, took  # a bound against waiting on every read, no more
      screen.update()
      assert self.stored() == (False, True) and screen.shown()
      # a screen that opens while the store is busy has read nothing yet: it shows off, and nothing can be changed
      with patch.object(lane_correction, "_shown", (None, None)), store_busy(self.params):
        assert not lane_correction.stored_on() and not lane_correction.changeable() and lane_correction.refused(True)
        assert lane_correction.notice() == ""

  def test_presses_are_stored_one_at_a_time_in_the_order_they_were_made(self):
    self.store(None, False)
    with Asked() as asked, self.another_writer() as let_go:
      # pressed on and off again before either is stored: what is stored at the end is the last of them
      assert lane_correction.press(True) is False and lane_correction.press(False) is False
      assert lane_correction.presses.busy()
      let_go()
      landed()
    assert lane_correction.presses.results[-2:] == [(CENTERING, True, CONFIRMED), (CENTERING, False, CONFIRMED)]
    assert self.params.get(CENTERING) is False and asked.most_storing == 1
    assert [detail for what, detail in asked.by(PRESSES) if what == "write"] == [True, False]
    # a run of them: stored in order, never two at once, and what is stored at the end is what they come to
    run = [True, False, True, True, False, True]
    with Asked() as asked, self.another_writer() as let_go:
      for state in run:
        lane_correction.presses.submit(self.params, CENTERING, state)
      let_go()
      landed()
    assert asked.most_storing == 1
    assert lane_correction.presses.results[-len(run):] == [(CENTERING, state, CONFIRMED) for state in run]
    # each is stored in its turn. The fourth turns on what the third turned on: confirmed as it reads, and nothing
    # is written for it (review follow-up: turning it on again stores nothing)
    assert [detail for what, detail in asked.by(PRESSES) if what == "write"] == [True, False, True, False, True]
    assert self.stored() == (False, True)
    # and nothing but lane centering's switch and its own settings is ever stored from there
    lane_correction.presses.submit(self.params, RETIRED_KEY, True)
    lane_correction.presses.submit(self.params, "IsMetric", True)
    landed()
    assert [outcome for _, _, outcome in lane_correction.presses.results[-2:]] == [UNCONFIRMED, UNCONFIRMED]
    assert self.file(RETIRED_KEY) is None and self.params.get("IsMetric") is None

  def test_a_press_in_a_process_forked_off_the_screens_is_stored_there(self):
    # the thread that stores presses does not come along into a forked process, and its locks may be as they were
    self.store(None, False)
    lane_correction.press(True)
    landed()
    assert self.params.get(CENTERING) is True
    ctx = multiprocessing.get_context("fork")
    results = ctx.Queue()

    def in_the_fork():
      lane_correction.press(False)
      results.put((lane_correction.presses.wait(20), lane_correction.stored_on()))

    process = ctx.Process(target=in_the_fork)
    process.start()
    assert results.get(timeout=30) == (True, False)
    process.join(10)
    assert self.params.get(CENTERING) is False


class TestPressesAreReadBack(Screens):
  """Nothing is shown as stored, by a screen, until it has been read back from the store: a write that fails does
  not say so."""

  def _press_does_not_land(self, screen, turning_on, nothing_lands=False):
    path = self.params.get_param_path(CENTERING)
    before, held = self.stored(), None if os.path.isdir(path) else self.file()
    screen.press(force=True)
    assert lane_correction.presses.results[-1] == (CENTERING, turning_on, REJECTED)
    assert os.path.isdir(path) or self.file() == held, "the switch holds what it held"
    if turning_on:
      assert self.stored() == before and not screen.shown() and self.file(core.CHOICE_KEY) is None
    elif nothing_lands:
      # a store that takes no write and no removal at all: everything is as it was, and that is what is shown
      assert self.stored() == before == (False, True) and screen.shown() and self.file(core.CHOICE_KEY) == b"1"
    else:
      # Off was asked for while parked, and the switch could not be stored off. It still says on, and is no choice
      # any more: the record of the parked choice was taken away, so nothing is selected and the screen shows off
      assert before == (False, True) and self.stored() == (False, None) and self.file(core.CHOICE_KEY) is None
      assert not core.centering_choice(self.stored())[0] and not screen.shown()

  def test_a_write_the_store_drops_is_not_shown(self):
    real = Params.put_bool
    for small in (False, True):
      for turning_on in (True, False):
        with self.subTest(small=small, turning_on=turning_on):
          screen = self.screen(small, centering=not turning_on)

          def dropped(params, name, value, block=False, real=real):
            if name != CENTERING:
              real(params, name, value, block)

          with patch.object(Params, "put_bool", dropped):
            self._press_does_not_land(screen, turning_on)
          # either way the screen shows off now, and a press turns it on, parked, as a choice
          screen.press()
          assert lane_correction.presses.results[-1] == (CENTERING, True, CONFIRMED) and screen.shown()
          assert self.stored() == (False, True)

  def test_a_write_the_real_store_cannot_make_is_not_shown(self):
    for small in (False, True):
      with self.subTest(small=small, way="a folder where the value's file goes"):
        screen = self.screen(small)
        put_folder(self.params, CENTERING)
        screen.update()
        self._press_does_not_land(screen, True)
        assert os.path.isdir(self.params.get_param_path(CENTERING))
        put_file(self.params, CENTERING, b"0")
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    for small in (False, True):
      for turning_on in (True, False):
        with self.subTest(small=small, turning_on=turning_on, way="values that may not be written"):
          screen = self.screen(small, centering=not turning_on)
          os.chmod(folder, 0o555)
          try:
            self._press_does_not_land(screen, turning_on, nothing_lands=True)
          finally:
            os.chmod(folder, 0o775)


class TestTheScreensOwnLoop(Screens):
  """With the screen's own state as its loop makes it from what the device sends, and not stood in for: parked,
  for a write, is a device state that is valid and just arrived and says no drive has started, the screen's own
  drive state, and IsOffroad stored as exactly on. All asked last of all, after everything the write had to wait
  for and right before it, by the thread that makes it."""

  def setup_method(self):
    self.setup_screens()
    for name, value in (("sm", messaging.SubMaster(list(self.ui_state.sm.services))), ("ignition", False),
                        ("panda_type", self.ui_state.panda_type), ("light_sensor", self.ui_state.light_sensor)):
      patcher = patch.object(self.ui_state, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)
    patcher = patch.object(lane_correction, "device", REAL_DEVICE)
    patcher.start()
    self.addCleanup(patcher.stop)
    self.addCleanup(landed)

  def loop(self, started, screen=None, ignition=None, valid=True, age=0.0):
    """One turn of the screen's loop on what the device sent: received, the screen's state made from it, the
    screens brought up to date. `age` is how long ago it was received, for a loop that has not turned since."""
    msgs = [device_state(started, valid), panda_states(started if ignition is None else ignition)]
    self.ui_state.sm.update_msgs(time.monotonic() - age, msgs)
    self.ui_state._update_state()
    if screen is not None:
      screen.update()

  def neither_way_is_stored(self):
    """A press that turns it on and a press that turns it off, both handed over to be stored: neither is. Leaves
    lane centering stored on."""
    self.store(None, False)
    assert not lane_correction.refused(True), "the screen itself would let it through"
    assert self.press(True) == (False, False)
    assert self.stored() == (False, False)
    self.store(None, True)
    assert not lane_correction.refused(False) and self.press(False) == (True, False)
    assert self.stored() == (False, True)

  def test_nothing_is_stored_without_a_device_state_that_says_parked_now(self):
    self.store(None, False)
    assert REAL_DEVICE() is None and self.ui_state.is_offroad(), "nothing received yet"
    assert self.press(True) == (False, False), "nothing received yet"
    self.loop(False)
    state = REAL_DEVICE()
    assert self.ui_state.started is False and state is not None and state[0] is False and 0.0 <= state[1] < 1.0
    assert self.press(True) == (True, True)
    assert self.press(False) == (False, True)
    for name, turn in (("marked invalid", {"valid": False}), ("old: the loop has stopped", {"age": lane_correction.PARKED_FRESH + 1.0}),
                       ("from a clock ahead of this one", {"age": -5.0}),
                       ("a drive started, ignition not seen yet", {"started": True, "ignition": False})):
      with self.subTest(name):
        self.loop(**{"started": False, **turn})
        assert self.ui_state.is_offroad(), "by the screen's own drive state alone it would have gone through"
        self.neither_way_is_stored()
        self.loop(False, age=lane_correction.PARKED_FRESH / 2)
        assert self.press(False) == (False, True)
    assert lane_correction.PARKED_FRESH == 2.0, "the device state is sent twice a second"

  def test_nothing_is_stored_unless_is_offroad_is_stored_as_exactly_on(self):
    self.loop(False)
    for name, spoil in (("never stored", lambda: self.params.remove("IsOffroad")), ("off", lambda: self.params.put_bool("IsOffroad", False, block=True)),
                        ("empty", lambda: put_file(self.params, "IsOffroad", b"")), ("with a line end", lambda: put_file(self.params, "IsOffroad", b"1\n")),
                        ("not a file", lambda: put_folder(self.params, "IsOffroad"))):
      with self.subTest(name):
        put_file(self.params, "IsOffroad", b"1")
        spoil()
        self.loop(False)
        self.neither_way_is_stored()
    put_file(self.params, "IsOffroad", b"1")
    self.loop(False)
    assert self.press(False) == (False, True)

  def test_a_drive_that_starts_while_a_press_waits_for_another_writer(self):
    # Parked, the switch is touched. Another writer holds the lock, so the press waits. The loop goes on turning,
    # and on one of its turns the drive has started. The other writer finishes. The press is next, and stores nothing
    for small in (False, True):
      for starts in (True, False):
        with self.subTest(small=small, starts=starts):
          self.loop(False)
          screen = self.screen(small)
          with self.another_writer() as let_go:
            screen.touch()
            for _ in range(10):
              self.loop(False, screen)
              assert lane_correction.presses.busy() and not screen.shown()
            if starts:
              self.loop(True, screen)
              assert self.ui_state.started and self.params.get_bool("IsOffroad"), "the manager has not stored the drive yet"
            let_go()
            landed()
          self.loop(starts, screen)
          assert lane_correction.presses.results[-1] == (CENTERING, True, REJECTED if starts else CONFIRMED)
          assert self.params.get(CENTERING) is (not starts) and screen.shown() is (not starts)
          assert screen.enabled() is (not starts), "locked while driving"

  def test_a_drive_that_starts_right_before_the_write(self):
    # Either way the switch was pressed: the press is held where it asks whether the car is parked, the loop
    # receives the start of a drive, and the press goes on from there
    asks = lane_correction.parked_now
    for small in (False, True):
      for turning_on in (True, False):
        for how in ("the device says so", "the manager stored it", "it does not start"):
          with self.subTest(small=small, turning_on=turning_on, how=how):
            self.params.put_bool("IsOffroad", True, block=True)
            self.loop(False)
            screen = self.screen(small, centering=not turning_on)
            about_to_ask, go_on = threading.Event(), threading.Event()

            def parked_now(params, asks=asks, about_to_ask=about_to_ask, go_on=go_on):
              about_to_ask.set()
              assert go_on.wait(20)
              return asks(params)

            with patch.object(lane_correction, "parked_now", parked_now):
              screen.touch()
              assert about_to_ask.wait(20)
              self.loop(False, screen)
              assert screen.shown() is (not turning_on), "nothing is shown before it is stored"
              if how == "the device says so":
                self.loop(True, screen)
              elif how == "the manager stored it":
                self.params.put_bool("IsOffroad", False, block=True)
              else:
                self.loop(False, screen)
              go_on.set()
              landed()
            stored_it = how == "it does not start"
            assert lane_correction.presses.results[-1] == (CENTERING, turning_on, CONFIRMED if stored_it else REJECTED)
            assert self.params.get(CENTERING) is (turning_on if stored_it else not turning_on)
            self.loop(how == "the device says so", screen)
            assert screen.shown() is (turning_on if stored_it else not turning_on)

  # --- parked is asked after everything a press has to wait for

  def _held_during(self, module, name, wanted):
    """Holds the first call of that function that `wanted` picks, on the thread that makes it, after it has done
    its work and before it returns: what happens meanwhile happens during the wait that call may be. Gives the
    event that says it is there and the one that lets it go on."""
    real, there, go_on, held = getattr(module, name), threading.Event(), threading.Event(), []

    def waited_for(*args, **kwargs):
      result = real(*args, **kwargs)
      if wanted(*args, **kwargs) and not held:
        held.append(True)
        there.set()
        assert go_on.wait(20)
      return result

    patcher = patch.object(module, name, waited_for)
    patcher.start()
    return there, go_on, patcher

  def test_a_drive_that_starts_while_the_leftover_is_read(self):
    # Turning it on reads what an earlier build left as out of the way first, and that read may wait for a write
    # in progress. The drive starts during it: the device says so, or the manager has stored it. Parked is asked
    # after that read
    for small in (False, True):
      for how in ("the device says so", "the manager stored it", "it does not start"):
        with self.subTest(small=small, how=how):
          self.params.put_bool("IsOffroad", True, block=True)
          self.loop(False)
          screen = self.screen(small)
          there, go_on, patcher = self._held_during(core, "configuration", lambda params=None, wait=0.0: wait > 0.0)
          try:
            screen.touch()
            assert there.wait(20), "the leftover is read, by a read that may wait"
            self.loop(False, screen)
            assert not screen.shown(), "nothing is shown before it is stored"
            if how == "the device says so":
              self.loop(True, screen)
              assert self.params.get_bool("IsOffroad"), "the manager has not stored the drive yet"
            elif how == "the manager stored it":
              self.params.put_bool("IsOffroad", False, block=True)
              assert not self.ui_state.started, "the screen has not been told yet"
            else:
              self.loop(False, screen)
            go_on.set()
            landed()
          finally:
            go_on.set()
            patcher.stop()
          stored_it = how == "it does not start"
          assert lane_correction.presses.results[-1] == (CENTERING, True, CONFIRMED if stored_it else REJECTED)
          assert self.params.get(CENTERING) is stored_it and self.file(RETIRED_KEY) is None
          self.loop(how == "the device says so", screen)
          assert screen.shown() is stored_it

  def test_the_device_state_is_looked_at_after_the_stores_parked_record(self):
    # Whichever way the switch was pressed. The drive starts while the store's own record is read, which still says
    # parked: the manager stores it only after the device has said so. The device state is looked at after it
    for small in (False, True):
      for turning_on in (True, False):
        for starts in (True, False):
          with self.subTest(small=small, turning_on=turning_on, starts=starts):
            self.params.put_bool("IsOffroad", True, block=True)
            self.loop(False)
            screen = self.screen(small, centering=not turning_on)
            there, go_on, patcher = self._held_during(lane_correction, "stored_now", lambda params, name: name == "IsOffroad")
            try:
              screen.touch()
              assert there.wait(20), "IsOffroad is read from the store before each write"
              self.loop(starts, screen)
              if starts:
                assert self.params.get_bool("IsOffroad")
              go_on.set()
              landed()
            finally:
              go_on.set()
              patcher.stop()
            assert lane_correction.presses.results[-1] == (CENTERING, turning_on, REJECTED if starts else CONFIRMED)
            assert self.params.get(CENTERING) is (turning_on if not starts else not turning_on)

  def test_a_press_that_lands_while_the_store_stays_busy_is_shown_as_soon_as_it_can_be_read(self):
    # The write lands, and other writers keep the store's lock for longer than the press waits to read its value
    # back. It is not called stored and not called not stored, and the switch shows what the store holds as soon
    # as the loop can read it
    real = Params.put_bool
    for small in (False, True):
      for turning_on in (True, False):
        with self.subTest(small=small, turning_on=turning_on):
          self.loop(False)
          screen = self.screen(small, centering=not turning_on)
          holders = []

          def then_busy(params, name, value, block=False, real=real, holders=holders):
            real(params, name, value, block)
            if name == CENTERING:
              holders.append(hold_store(params, core.WRITER_WAIT + 1.0))

          with patch.object(Params, "put_bool", then_busy):
            screen.touch()
            landed()
          assert lane_correction.presses.results[-1] == (CENTERING, turning_on, UNCONFIRMED)
          assert self.params.get(CENTERING) is turning_on, "it landed"
          self.loop(False, screen)
          assert lane_correction.presses.busy() is False
          if turning_on:
            # the store is busy: a frame goes by what was read last, and so does the small screen's switch when it
            # re-reads its own value, as it does when its panel is shown
            assert lane_correction.stored_on() is False
            assert not screen.shown()
          # turned off, the press went on to take the record of the parked choice away, which waits for the store
          # like any write: by the time it is done the store may be read again, and off is what a frame reads
          for holder in holders:
            holder.join(10)
          self.loop(False, screen)
          assert screen.shown() is turning_on and lane_correction.stored_on() is turning_on
