"""RivPilot: the Blendful and lane centering switches on the device's own screens. On a Rivian they are chosen one
at a time, while parked, and neither screen turns the other one off for the driver. Other cars are as before."""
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
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction as core
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CONFIRMED, REJECTED, UNCONFIRMED
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import hold_store, put_file, put_folder, store_busy, values_folder
from openpilot.sunnypilot.sunnylink.parked_only import RemoteWriteRefused
from openpilot.system.ui.lib.application import MousePos

BLENDFUL, CENTERING = "Blendful", "LaneCenteringEnabled"
PRESSES = "lane_correction_presses"  # the thread that stores what was pressed


def landed():
  """Every press made so far has been dealt with: stored and read back, or not stored."""
  assert lane_correction.presses.wait(20), "a press was never dealt with"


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
  """What each thread asks of the settings store while this is open: every read of the two switches or of
  IsOffroad, with how long it was willing to wait for a write in progress; every wait for the lock a writer
  takes; and every write of either switch that reaches the store."""
  def __init__(self):
    self.of_the_store: list[tuple[str, str, Any]] = []
    self.storing, self.most_storing = 0, 0

  def __enter__(self):
    read, lock, put_bool, store = core.read_switches, core.selection_lock, Params.put_bool, lane_correction.store

    def read_switches(params, keys, wait=0.0):
      self.of_the_store.append((threading.current_thread().name, "read", wait))
      return read(params, keys, wait)

    def selection_lock(params, timeout=None):
      self.of_the_store.append((threading.current_thread().name, "lock", timeout))
      return lock(params, timeout)

    def put(params, key, value, block=False):
      if key in (BLENDFUL, CENTERING):
        self.of_the_store.append((threading.current_thread().name, "write", (key, value)))
      put_bool(params, key, value, block)

    def one_press(params, key, state):
      self.storing += 1
      self.most_storing = max(self.most_storing, self.storing)
      try:
        return store(params, key, state)
      finally:
        self.storing -= 1

    self.patchers = [patch.object(core, "read_switches", read_switches), patch.object(core, "selection_lock", selection_lock),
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
  """What a switch writes its own value to after a press, with the test looking on. It is put around whatever the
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


class Stores:
  """The four switches' stores, as one."""
  def __init__(self, stores):
    self.stores = stores

  @property
  def writes(self):
    return [write for store in self.stores.values() for write in store.writes]


def press_on_a_screen(key, contending, barrier, results):
  """A process of its own, as the device's screens are: a press that turns `key` on. Its write is held, after all it
  read, until the other process is at its own write too, or for as long as the barrier allows."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  with reaching_turn_on(lane_correction, contending) as contended, held_before_writing(barrier) as together:
    lane_correction.press(key, True)
    landed()
    shown = lane_correction.stored_on(key)
  results.put(("screen", shown, ui_state.params.get(key), list(together), list(contended)))


def remote_write(key, contending, barrier, results):
  """A process of its own, as the remote settings service is: a save that turns `key` on, held the same way."""
  from openpilot.sunnypilot.sunnylink import parked_only
  from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
  with patch.object(sunnylinkd, "device_state", lambda: (False, 0.0)), \
       patch.object(sunnylinkd, "device_started", lambda: False), \
       reaching_turn_on(parked_only, contending) as contended, held_before_writing(barrier) as together:
    try:
      sunnylinkd.saveParams({key: base64.b64encode(b"1").decode()})
      saved = True
    except RemoteWriteRefused:
      saved = False
  results.put(("remote", saved, Params().get(key), list(together), list(contended)))


class held_before_writing:
  def __init__(self, barrier):
    self.barrier, self.together, self.real = barrier, [], Params.put_bool

  def __enter__(self):
    def put_bool(params, key, value, block=False):
      if value and key in (BLENDFUL, CENTERING):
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
  """Proves a worker reached its real turn_on, before the selection lock can make it lose without a store write."""
  def __init__(self, module, barrier):
    self.module, self.barrier, self.reached = module, barrier, []

  def __enter__(self):
    real = self.module.turn_on

    def turn_on(*args, **kwargs):
      try:
        self.barrier.wait()
        self.reached.append(True)
      except threading.BrokenBarrierError:
        self.reached.append(False)
      return real(*args, **kwargs)

    self.patcher = patch.object(self.module, "turn_on", turn_on)
    self.patcher.start()
    return self.reached

  def __exit__(self, *exc):
    self.patcher.stop()


class Screen:
  """One screen's pair of switches, big or small, driven the way the screen drives them."""
  def __init__(self, small):
    from openpilot.selfdrive.ui.ui_state import ui_state
    self.small, self.ui_state = small, ui_state
    self.steering: Any
    self.models: Any
    self.switches: dict[str, Any]
    if small:
      from openpilot.selfdrive.ui.mici.layouts.settings import driving
      from openpilot.selfdrive.ui.sunnypilot.mici.layouts import models
      self.steering, self.models = driving.DrivingLayoutMici(), models.ModelsLayoutMici()
      self.switches = {CENTERING: dict(self.steering._refresh_toggles)[CENTERING], BLENDFUL: self.models.blendful_toggle}
    else:
      from openpilot.selfdrive.ui.sunnypilot.layouts.settings import models, steering
      self.steering, self.models = steering.SteeringLayout(), models.ModelsLayout()
      self.switches = {CENTERING: self.steering._lane_centering_toggle.action_item, BLENDFUL: self.models.blendful_toggle.action_item}
    self.widgets = {key: (switch if small else switch.toggle) for key, switch in self.switches.items()}
    for widget in self.widgets.values():
      widget.params = Store(widget.params)
    self.store = Stores({key: widget.params for key, widget in self.widgets.items()})

  def update(self):
    self.steering._update_state()
    self.models._update_state()
    if self.small:  # the small screen re-reads its switches when the panel is shown
      for switch in self.switches.values():
        if self.ui_state.CP is not None and self.ui_state.CP.brand == "rivian":
          switch.refresh()

  def shown(self, key):
    switch = self.switches[key]
    return switch._checked if self.small else switch.get_state()

  def enabled(self, key):
    return bool(self.switches[key].enabled)

  def text(self, key):
    if self.small:
      return self.switches[key].value
    item = self.steering._lane_centering_toggle if key == CENTERING else self.models.blendful_toggle
    return item.description

  def press(self, key, force=False, before_own_write=None):
    """A touch on the switch, released: the widget's own handling of it, all of it, and then the press dealt with
    by the thread that stores it. `force` is a touch that gets through although the screen shows it locked.
    `before_own_write` happens after the press was stored and before the widget stores its own value, if it
    stores one: the widget comes to that as soon as the press is handed over, so it is held there until then."""
    if not (force or self.enabled(key)):
      return
    self.touch(key, None if before_own_write is None else lambda: (landed(), before_own_write()))
    landed()
    self.update()

  def touch(self, key, before_own_write=None):
    """The touch alone, as the screen's loop handles it: it does not wait for the press to be stored."""
    self.widgets[key].params.before_write = before_own_write
    try:
      self.widgets[key]._handle_mouse_release(MousePos(0, 0))
    finally:
      self.widgets[key].params.before_write = None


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
    self.car(brand="rivian", offroad=True, tinygrad=True)
    # the device state the screen's loop last received: just arrived, and saying what the screen takes the drive to be
    patcher = patch.object(lane_correction, "device", lambda: (bool(self.ui_state.started), 0.0))
    patcher.start()
    self.addCleanup(patcher.stop)
    self.addCleanup(landed)  # before anything above is undone

  @contextlib.contextmanager
  def another_writer(self):
    """Another writer in the middle of turning one of the two on: the lock every such writer takes is held until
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
    for name, value in (("CP", None if brand is None else cp(brand)), ("started", None if offroad is None else not offroad),
                        ("active_runner_tinygrad", tinygrad)):
      if value is not None:
        patcher = patch.object(self.ui_state, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
    patcher = patch.object(self.ui_state, "params", self.params)
    patcher.start()
    self.addCleanup(patcher.stop)

  def press(self, key, state):
    """A press handled and dealt with. What the switch then shows, and whether the press was stored."""
    landed()
    del lane_correction.presses.results[:]  # only the last few are kept: start from none
    lane_correction.press(key, state)
    landed()
    return lane_correction.stored_on(key), (key, state, CONFIRMED) in lane_correction.presses.results

  def stored(self):
    return self.params.get(BLENDFUL, return_default=True), self.params.get(CENTERING, return_default=True)

  def store(self, blendful, centering):
    self.params.put_bool(BLENDFUL, blendful, block=True)
    self.params.put_bool(CENTERING, centering, block=True)

  def screen(self, small, blendful=None, centering=None):
    """A screen opened on the given stored values, or on the declared defaults, which the manager stores at boot."""
    if blendful is None:
      blendful, centering = self.params.get_default_value(BLENDFUL), self.params.get_default_value(CENTERING)
    self.store(blendful, centering)
    screen = Screen(small)
    screen.update()
    return screen


class TestLaneCorrectionSettings(Screens):
  def open_on(self, small, blendful, centering):
    """A screen opened on a store whose lane centering file holds exactly `centering`. None is no file at all: a
    switch never stored, which is also how a start finds it after a build without the setting has deleted it."""
    self.params.put_bool(BLENDFUL, blendful, block=True)
    put_file(self.params, CENTERING, centering)
    screen = Screen(small)
    screen.update()
    return screen

  def held(self, key=CENTERING):
    """Exactly what that switch's own file holds, or None for no file."""
    path = self.params.get_param_path(key)
    if not os.path.lexists(path):
      return None
    with open(path, "rb") as f:
      return f.read()

  def test_defaults_select_neither(self):
    # As the manager stores them at a start that found nothing stored: both off. Neither runs, both switches show
    # off, and either can be turned on. Looking at the screens stores nothing
    assert self.params.get_default_value(BLENDFUL) is False and self.params.get_default_value(CENTERING) is False
    for small in (False, True):
      with self.subTest(small=small):
        screen = self.screen(small)
        assert self.stored() == (False, False) and core.selection(self.params) == core.NONE
        assert not screen.shown(CENTERING) and screen.enabled(CENTERING)
        assert not screen.shown(BLENDFUL) and screen.enabled(BLENDFUL)
        for _ in range(3):
          screen.update()
        assert self.held() == b"0" and self.held(BLENDFUL) == b"0" and screen.store.writes == []
        screen.press(CENTERING)  # the driver's own press, parked: the one thing a screen turns it on by
        assert self.held() == b"1" and screen.shown(CENTERING) and core.selection(self.params) == core.CENTERING

  def test_lane_centering_never_stored_is_off_until_pressed_on_while_parked(self):
    # No file at all. Shown off, nothing selected, and nothing a screen does stores it but a press that turns it
    # on, made while parked: not opening the screen, not redrawing it, not a touch while driving, and not a touch
    # the store's own parked record does not bear out
    for small in (False, True):
      with self.subTest(small=small):
        screen = self.open_on(small, False, None)
        assert not screen.shown(CENTERING) and not lane_correction.stored_on(CENTERING)
        assert core.stored(self.params) == (False, False) and core.selection(self.params) == core.NONE
        assert screen.enabled(CENTERING) and screen.enabled(BLENDFUL) and not screen.shown(BLENDFUL)
        for key in (BLENDFUL, CENTERING):
          assert "first" not in screen.text(key).lower() and "both on" not in screen.text(key).lower()
        for _ in range(3):
          screen.update()
        assert self.held() is None and screen.store.writes == []
        with patch.object(self.ui_state, "started", True):  # driving: locked, and a touch that gets through stores nothing
          screen.update()
          assert not screen.enabled(CENTERING)
          screen.press(CENTERING)
          screen.press(CENTERING, force=True)
          assert self.held() is None and not screen.shown(CENTERING)
        screen.update()
        self.params.put_bool("IsOffroad", False, block=True)  # the manager has recorded a drive: nothing is stored
        screen.press(CENTERING, force=True)
        assert self.held() is None and not screen.shown(CENTERING) and core.selection(self.params) == core.NONE
        self.params.put_bool("IsOffroad", True, block=True)
        screen.press(CENTERING)  # parked
        assert self.held() == b"1" and screen.shown(CENTERING)
        assert core.stored(self.params) == (False, True) and core.selection(self.params) == core.CENTERING
        assert not screen.enabled(BLENDFUL) and "lane centering first" in screen.text(BLENDFUL).lower()
        screen.press(CENTERING)  # and off again is stored as off, not removed
        assert self.held() == b"0" and not screen.shown(CENTERING) and core.selection(self.params) == core.NONE

  def test_blendful_stored_on_beside_lane_centering_never_stored(self):
    # Blendful is the one stored on, and runs. Lane centering shows off and is locked like one stored off beside
    # it: it is not turned on by a touch, and turning Blendful off does not turn it on either
    for small in (False, True):
      with self.subTest(small=small):
        screen = self.open_on(small, True, None)
        assert core.stored(self.params) == (True, False) and core.selection(self.params) == core.BLENDFUL
        assert screen.shown(BLENDFUL) and screen.enabled(BLENDFUL)
        assert not screen.shown(CENTERING) and not screen.enabled(CENTERING)
        assert "blendful first" in screen.text(CENTERING).lower() and "both on" not in screen.text(CENTERING).lower()
        screen.press(CENTERING)
        screen.press(CENTERING, force=True)
        assert self.held() is None and self.held(BLENDFUL) == b"1"
        screen.press(BLENDFUL)
        assert self.held(BLENDFUL) == b"0" and self.held() is None, "turning Blendful off stores nothing for lane centering"
        assert core.selection(self.params) == core.NONE and not screen.shown(CENTERING) and screen.enabled(CENTERING)

  def test_lane_centering_that_is_not_a_plain_on_shows_off_and_is_turned_on_only_by_a_press(self):
    # Empty, as a write cut short leaves it, or anything else that is not exactly on or off: not on, shown off, and
    # nothing runs. A press while parked stores a plain on. Nothing else stores anything
    for small in (False, True):
      for held in (b"", b"2", b"1\n", b"11", b"true"):
        with self.subTest(small=small, held=held):
          screen = self.open_on(small, False, held)
          assert not screen.shown(CENTERING) and not lane_correction.stored_on(CENTERING)
          assert core.stored(self.params) == (False, None) and core.selection(self.params) == core.NONE
          assert not screen.enabled(BLENDFUL), "Blendful is not turned on beside a switch nobody can read"
          for _ in range(3):
            screen.update()
          assert self.held() == held and screen.store.writes == [], "showing it stores nothing"
          with patch.object(self.ui_state, "started", True):
            screen.update()
            screen.press(CENTERING, force=True)
            assert self.held() == held and not screen.shown(CENTERING)
          screen.update()
          assert self.held() == held and screen.enabled(CENTERING)
          screen.press(CENTERING)
          assert self.held() == b"1" and screen.shown(CENTERING) and core.selection(self.params) == core.CENTERING

  def test_lane_centering_on_locks_blendful(self):
    for small in (False, True):
      screen = self.screen(small, False, True)
      assert self.stored() == (False, True)
      assert screen.shown(CENTERING) and screen.enabled(CENTERING)
      assert not screen.shown(BLENDFUL) and not screen.enabled(BLENDFUL)
      assert "lane centering first" in screen.text(BLENDFUL).lower()
      screen.press(BLENDFUL)  # locked: nothing happens
      screen.press(BLENDFUL, force=True)  # and a touch that got through is taken back
      assert self.stored() == (False, True) and not screen.shown(BLENDFUL)
      assert all(value == self.params.get(key) for key, value in screen.store.writes), "nothing but what was stored"

  def test_choosing_the_other_one_takes_two_presses_by_the_driver(self):
    for small in (False, True):
      screen = self.screen(small, False, True)
      screen.press(CENTERING)
      assert self.stored() == (False, False)
      assert screen.enabled(BLENDFUL) and screen.enabled(CENTERING)
      screen.press(BLENDFUL)
      assert self.stored() == (True, False)
      assert screen.shown(BLENDFUL) and not screen.shown(CENTERING)
      assert not screen.enabled(CENTERING) and "blendful first" in screen.text(CENTERING).lower()
      screen.press(CENTERING)
      screen.press(CENTERING, force=True)
      assert self.stored() == (True, False), "lane centering stays off, and Blendful is not turned off for the driver"
      # and back again
      screen.press(BLENDFUL)
      assert self.stored() == (False, False)
      screen.press(CENTERING)
      assert self.stored() == (False, True)

  def test_both_stored_on_is_shown_and_either_can_be_turned_off(self):
    # a device that had Blendful on before lane centering existed, or a restored backup
    for first in (BLENDFUL, CENTERING):
      for small in (False, True):
        screen = self.screen(small, True, True)
        assert screen.shown(BLENDFUL) and screen.shown(CENTERING), "shown as stored"
        assert screen.enabled(BLENDFUL) and screen.enabled(CENTERING)
        for key in (BLENDFUL, CENTERING):
          assert "both on" in screen.text(key).lower() and "neither" in screen.text(key).lower()
        assert self.stored() == (True, True), "looking at the screens changes nothing"
        screen.press(first)
        assert self.stored() == (first != BLENDFUL, first != CENTERING)
        for key in (BLENDFUL, CENTERING):
          assert "both on" not in screen.text(key).lower()
        assert not screen.enabled(first), "and it cannot be turned back on beside the other"

  def test_blendful_left_on_under_the_default_model_can_be_seen_and_turned_off(self):
    self.car(tinygrad=False)
    for small in (False, True):
      screen = self.screen(small, True, True)
      assert screen.shown(BLENDFUL) and screen.enabled(BLENDFUL)
      screen.press(BLENDFUL)
      assert self.stored() == (False, True)
      assert not screen.enabled(BLENDFUL)
      # off, and the Default model cannot run it: not to be turned on even with lane centering off
      screen.press(CENTERING)
      assert self.stored() == (False, False) and not screen.enabled(BLENDFUL)

  def test_locked_while_driving(self):
    for blendful, centering in ((False, True), (True, False), (True, True), (False, False)):
      for small in (False, True):
        with self.subTest(blendful=blendful, centering=centering, small=small), patch.object(self.ui_state, "started", True):
          screen = self.screen(small, blendful, centering)
          for key in (BLENDFUL, CENTERING):
            assert not screen.enabled(key)
            screen.press(key)
            screen.press(key, force=True)
          assert self.stored() == (blendful, centering)
          assert screen.shown(BLENDFUL) == blendful and screen.shown(CENTERING) == centering

  def test_a_setting_that_cannot_be_read_allows_nothing_to_be_turned_on(self):
    class Unreadable:
      def get(self, key, return_default=False):
        raise OSError("unreadable")

      get_bool = get

    with patch.object(self.ui_state, "params", Unreadable()):
      for key in (BLENDFUL, CENTERING):
        assert not lane_correction.stored_on(key)
        assert not lane_correction.changeable(key)
        assert lane_correction.refused(key, True)
        assert lane_correction.press(key, True) is False
        assert not lane_correction.presses.busy(), "nothing was handed over to be stored"

  def test_a_switch_whose_stored_value_is_not_a_plain_on_or_off_locks_the_other(self):
    # The store gives a value it cannot read as its default, which is off. Off would let the other be turned on
    for small in (False, True):
      for key in (BLENDFUL, CENTERING):
        for spoil in (lambda key: put_folder(self.params, key), lambda key: put_file(self.params, key, b""),
                      lambda key: put_file(self.params, key, b"2"), lambda key: put_file(self.params, key, b"0\n")):
          with self.subTest(small=small, key=key):
            other = lane_correction.other(key)
            put_file(self.params, key, b"0")
            screen = self.screen(small, False, False)
            spoil(key)
            screen.update()
            assert not lane_correction.stored_on(key) and not screen.enabled(other)
            screen.press(other, force=True)
            assert self.params.get(other) is False, "turned on beside a switch nobody could read"
            assert lane_correction.refused(other, True)
            put_file(self.params, key, b"0")

  def test_another_car_is_as_before(self):
    # lane centering is not shown there and its stored value, here on, does not lock Blendful
    for small in (False, True):
      for offroad in (True, False):
        with self.subTest(small=small, offroad=offroad):
          self.car(brand="toyota", offroad=offroad, tinygrad=True)
          screen = self.screen(small, False, True)
          assert not screen.shown(BLENDFUL) and screen.enabled(BLENDFUL)
          assert "lane centering" not in screen.text(BLENDFUL).lower() and "parked" not in screen.text(BLENDFUL).lower()
          screen.press(BLENDFUL)
          assert self.stored() == (True, True)
          assert screen.shown(BLENDFUL) and screen.enabled(BLENDFUL)
          assert screen.store.writes == [(BLENDFUL, True)]
          screen.press(BLENDFUL)
          assert self.stored() == (False, True)
          # the Default model: shown off and locked whatever is stored, as before
          self.store(True, True)
          self.car(tinygrad=False)
          screen.update()
          assert not screen.shown(BLENDFUL) and not screen.enabled(BLENDFUL)
          assert self.stored() == (True, True)

  def test_a_press_and_a_remote_write_that_would_both_have_found_the_other_off(self):
    # A press on one switch while the remote settings service turns the other on, each in a process of its own and
    # each held at its write until the other is at its own. Both read the other as off beforehand. They are never
    # at their writes together, only one is stored, and the one that lost shows and reports what is stored.
    from opendbc.car.structs import car
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    self.params.put_bool("IsOffroad", True, block=True)
    ctx = multiprocessing.get_context("fork")
    for on_screen, remote in ((CENTERING, BLENDFUL), (BLENDFUL, CENTERING)) * 2:
      self.store(False, False)
      contending, barrier, results = ctx.Barrier(2, timeout=30), ctx.Barrier(2, timeout=0.3), ctx.Queue()
      processes = [ctx.Process(target=press_on_a_screen, args=(on_screen, contending, barrier, results)),
                   ctx.Process(target=remote_write, args=(remote, contending, barrier, results))]
      for process in processes:
        process.start()
      got = {who: (accepted, stored, together, contended) for who, accepted, stored, together, contended in
             (results.get(timeout=30) for _ in processes)}
      for process in processes:
        process.join(10)
      assert all(process.exitcode == 0 for process in processes), [(process.pid, process.exitcode) for process in processes]
      assert got["screen"][3] == [True] and got["remote"][3] == [True], ("both reached turn_on", got)
      assert sorted((got["screen"][0], got["remote"][0])) == [False, True], got
      assert self.params.get(on_screen) is got["screen"][0] and self.params.get(remote) is got["remote"][0]
      assert not (self.params.get(BLENDFUL) and self.params.get(CENTERING))
      assert got["screen"][2] + got["remote"][2] == [False], "the two were at their writes together"

  def test_a_press_made_while_the_settings_are_being_changed_elsewhere_stores_nothing(self):
    for key in (BLENDFUL, CENTERING):
      self.store(False, False)
      with patch.object(core, "LOCK_TIMEOUT", 0.05), core.selection_lock(self.params):
        assert self.press(key, True) == (False, False)
        assert self.params.get(key) is False
        self.params.put_bool(key, True, block=True)
        assert self.press(key, False) == (False, True) and self.params.get(key) is False, "turning one off waits for nobody"
      assert self.press(key, True) == (True, True) and self.params.get(key) is True

  def test_a_drive_that_starts_while_a_press_waits_its_turn(self):
    self.store(False, False)
    held = threading.Event()

    def another_writer():
      with core.selection_lock(self.params):
        held.set()
        time.sleep(0.2)
        self.ui_state.started = True  # the drive starts while the press is waiting

    thread = threading.Thread(target=another_writer)
    thread.start()
    assert held.wait(5)
    assert self.press(CENTERING, True) == (False, False)
    thread.join(5)
    assert self.params.get(CENTERING) is False and self.params.get(BLENDFUL) is False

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

  def test_a_remote_switch_to_the_other_one_right_after_the_press_was_handled(self):
    # The driver turns one on. The press is handled and stored. Before the widget is done with the touch, Sunnylink
    # switches to the other one: this one off, the other on, a request it is right to accept. Whatever the widget
    # does after that, with the value it was pressed to, must not put this one back on beside the other.
    self.rivian_for_sunnylink()
    for small in (False, True):
      for pressed, remote_on in ((CENTERING, BLENDFUL), (BLENDFUL, CENTERING)):
        with self.subTest(small=small, pressed=pressed):
          screen = self.screen(small, False, False)
          handled = []

          def switch_remotely(pressed=pressed, remote_on=remote_on, handled=handled):
            handled.append(self.params.get(pressed))
            self.remote(**{pressed: False, remote_on: True})
            assert self.params.get(pressed) is False and self.params.get(remote_on) is True

          screen.press(pressed, before_own_write=switch_remotely)
          assert handled == [True], "the press itself had gone through, and the widget came to store its own value after it"
          assert not (self.params.get(BLENDFUL) and self.params.get(CENTERING)), "both on, after a remote switch that was saved"
          assert self.params.get(pressed) is False and self.params.get(remote_on) is True
          assert not screen.shown(pressed) and screen.shown(remote_on)

  def test_a_remote_change_right_after_a_press_that_turned_one_off_is_kept(self):
    # the widget's own write of the off it was pressed to must not undo a remote on that came after the press
    self.rivian_for_sunnylink()
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        with self.subTest(small=small, key=key):
          screen = self.screen(small, key == BLENDFUL, key == CENTERING)
          screen.press(key, before_own_write=lambda key=key: self.remote(**{key: True}))
          assert self.params.get(key) is True and self.params.get(lane_correction.other(key)) is False
          assert screen.shown(key)

  def test_on_a_rivian_a_switch_stores_nothing_of_its_own(self):
    # every value stored for either setting from a screen goes through the press: the widget's own write does not
    # reach the store, on either screen, for a press either way
    real = Params.put_bool
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        with self.subTest(small=small, key=key):
          screen = self.screen(small, False, False)
          for turned_to in (True, False):
            stored_by = []

            def put_bool(params, name, value, block=False, stored_by=stored_by, real=real):
              stored_by.append((name, value, threading.current_thread().name))
              real(params, name, value, block)

            del screen.widgets[key].params.writes[:]
            with patch.object(Params, "put_bool", put_bool):
              screen.press(key)
            assert self.params.get(key) is turned_to
            assert [name for name, _ in screen.widgets[key].params.writes] == [key], "the widget did come to write"
            assert stored_by == [(key, turned_to, PRESSES)], "one write reached the store, and the widget's own was not it"

  def test_on_another_car_a_switch_stores_its_own_value_as_before(self):
    real = Params.put_bool
    self.car(brand="toyota", offroad=True)
    for small in (False, True):
      screen = self.screen(small, False, True)
      for turned_to in (True, False):
        stored_by = []

        def put_bool(params, name, value, block=False, stored_by=stored_by, real=real, own=screen.widgets[BLENDFUL].params):
          stored_by.append((name, value, own.writes[-1:] == [(name, value)]))
          real(params, name, value, block)

        del screen.widgets[BLENDFUL].params.writes[:]
        with patch.object(Params, "put_bool", put_bool), \
             patch("openpilot.sunnypilot.selfdrive.controls.lib.lane_correction.selection_lock", side_effect=AssertionError("locked")):
          screen.press(BLENDFUL)
        assert stored_by == [(BLENDFUL, turned_to, True)], "the widget's own write, and only that"
        assert self.stored() == (turned_to, True)


class TestPressesOffTheLoop(Screens):
  """The screen's loop draws every frame and must not wait for the settings store: not for another writer, not for
  a write in progress, not for the disk. A press is stored by a thread of its own, and shown once it is read back."""

  def test_the_loop_asks_the_store_for_nothing_it_would_have_to_wait_for(self):
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        with self.subTest(small=small, key=key):
          screen = self.screen(small, False, False)
          loop = threading.current_thread().name
          with Asked() as asked:
            for turned_to in (True, False):
              for _ in range(5):
                screen.update()
              screen.touch(key)
              for _ in range(5):
                screen.update()
              landed()
              screen.update()
              assert screen.shown(key) is turned_to and self.params.get(key) is turned_to
          by_the_loop = asked.by(loop)
          assert len(by_the_loop) > 20 and set(by_the_loop) == {("read", 0.0)}, set(by_the_loop)
          by_the_press = asked.by(PRESSES)
          assert [detail for what, detail in by_the_press if what == "write"] == [(key, True), (key, False)]
          assert [what for what, _ in by_the_press].count("lock") == 1, "turning one on takes its turn, turning one off does not"
          assert {name for name, _, _ in asked.of_the_store} == {loop, PRESSES}

  def test_a_touch_is_handled_at_once_while_another_writer_holds_the_lock(self):
    # The press has to wait for the other writer. The loop does not: the touch is handled, frames go on being
    # drawn with the switch as stored, and the press lands when the other writer is done
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        with self.subTest(small=small, key=key):
          screen = self.screen(small, False, False)
          with self.another_writer() as let_go:
            start = time.monotonic()
            screen.touch(key)
            handled = time.monotonic() - start
            assert lane_correction.presses.busy(), "handed over, and waiting for the lock"
            for _ in range(50):
              screen.update()
              assert not screen.shown(key) and self.params.get(key) is False, "shown as stored: not on yet"
              assert not screen.enabled(BLENDFUL) and not screen.enabled(CENTERING), "no second press while one is being stored"
            assert lane_correction.presses.busy() and handled < 5.0, handled  # far less: the bound is only against a hang
            let_go()
            landed()
          screen.update()
          assert screen.shown(key) and self.params.get(key) is True and screen.enabled(key)
          assert lane_correction.presses.results[-1] == (key, True, CONFIRMED)

  def test_frames_do_not_wait_while_the_store_is_writing(self):
    # The store's own lock, held as it is for the length of every write of any value. What is shown is what was
    # read last, and nothing waits
    for small in (False, True):
      screen = self.screen(small, False, True)
      loop = threading.current_thread().name
      with store_busy(self.params), Asked() as asked:
        start = time.monotonic()
        for _ in range(60):
          screen.update()
          assert lane_correction.stored_on(CENTERING) and not lane_correction.stored_on(BLENDFUL), "the pair read last"
          assert "lane centering first" in screen.text(BLENDFUL).lower()
          assert lane_correction.in_conflict() is False and lane_correction.changeable(CENTERING)
        took = time.monotonic() - start
        assert set(asked.by(loop)) == {("read", 0.0)} and took < 10.0, took  # a bound against waiting on every read, no more
      screen.update()
      assert self.stored() == (False, True) and screen.shown(CENTERING)
      # a screen that opens while the store is busy has read nothing yet: both show off, and nothing can be changed
      with patch.object(lane_correction, "_shown", (None, None)), store_busy(self.params):
        for key in (BLENDFUL, CENTERING):
          assert not lane_correction.stored_on(key) and not lane_correction.changeable(key) and lane_correction.refused(key, True)

  def test_presses_are_stored_one_at_a_time_in_the_order_they_were_made(self):
    for first, second in ((CENTERING, BLENDFUL), (BLENDFUL, CENTERING)):
      with self.subTest(first=first):
        self.store(False, False)
        with Asked() as asked, self.another_writer() as let_go:
          # both pressed on before either is stored: each was off when the other was pressed
          assert lane_correction.press(first, True) is False and lane_correction.press(second, True) is False
          assert lane_correction.presses.busy()
          let_go()
          landed()
        assert lane_correction.presses.results[-2:] == [(first, True, CONFIRMED), (second, True, REJECTED)]
        assert self.params.get(first) is True and self.params.get(second) is False
        assert asked.most_storing == 1
        assert [detail for what, detail in asked.by(PRESSES) if what == "write"] == [(first, True)]
    # a run of them: stored in order, never two at once, and what is stored at the end is what they come to
    self.store(False, False)
    run = [(CENTERING, True), (CENTERING, False), (BLENDFUL, True), (CENTERING, True), (BLENDFUL, False), (CENTERING, True)]
    with Asked() as asked, self.another_writer() as let_go:
      for key, state in run:
        lane_correction.presses.submit(self.params, key, state)
      let_go()
      landed()
    assert asked.most_storing == 1
    assert lane_correction.presses.results[-len(run):] == [(*press, REJECTED if i == 3 else CONFIRMED) for i, press in enumerate(run)]
    assert self.stored() == (False, True)

  def test_a_press_in_a_process_forked_off_the_screens_is_stored_there(self):
    # the thread that stores presses does not come along into a forked process, and its locks may be as they were
    self.store(False, False)
    lane_correction.press(CENTERING, True)
    landed()
    assert self.params.get(CENTERING) is True
    ctx = multiprocessing.get_context("fork")
    results = ctx.Queue()

    def in_the_fork():
      lane_correction.press(CENTERING, False)
      results.put((lane_correction.presses.wait(20), lane_correction.stored_on(CENTERING)))

    process = ctx.Process(target=in_the_fork)
    process.start()
    assert results.get(timeout=30) == (True, False)
    process.join(10)
    assert self.params.get(CENTERING) is False


class TestPressesAreReadBack(Screens):
  """Nothing is shown as stored, by a screen, until it has been read back from the store: a write that fails does
  not say so."""

  def _press_does_not_land(self, screen, key, turning_on):
    before = self.stored()
    screen.press(key, force=True)
    assert lane_correction.presses.results[-1] == (key, turning_on, REJECTED)
    assert self.stored() == before and screen.shown(key) is (not turning_on)

  def test_a_write_the_store_drops_is_not_shown(self):
    real = Params.put_bool
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        for turning_on in (True, False):
          with self.subTest(small=small, key=key, turning_on=turning_on):
            screen = self.screen(small, key == BLENDFUL and not turning_on, key == CENTERING and not turning_on)

            def dropped(params, name, value, block=False, real=real):
              if name not in (BLENDFUL, CENTERING):
                real(params, name, value, block)

            with patch.object(Params, "put_bool", dropped):
              self._press_does_not_land(screen, key, turning_on)
            screen.press(key)
            assert lane_correction.presses.results[-1] == (key, turning_on, CONFIRMED) and screen.shown(key) is turning_on

  def test_a_write_the_real_store_cannot_make_is_not_shown(self):
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        with self.subTest(small=small, key=key, way="a folder where the value's file goes"):
          screen = self.screen(small, False, False)
          put_folder(self.params, key)
          screen.update()
          self._press_does_not_land(screen, key, True)
          assert os.path.isdir(self.params.get_param_path(key))
          put_file(self.params, key, b"0")
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        for turning_on in (True, False):
          with self.subTest(small=small, key=key, turning_on=turning_on, way="values that may not be written"):
            screen = self.screen(small, key == BLENDFUL and not turning_on, key == CENTERING and not turning_on)
            os.chmod(folder, 0o555)
            try:
              self._press_does_not_land(screen, key, turning_on)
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
    """A press that turns one on and a press that turns one off, both handed over to be stored: neither is. Leaves
    lane centering stored on."""
    self.store(False, False)
    for key in (BLENDFUL, CENTERING):
      assert not lane_correction.refused(key, True), "the screen itself would let it through"
      assert self.press(key, True) == (False, False)
    assert self.stored() == (False, False)
    self.store(False, True)
    assert not lane_correction.refused(CENTERING, False) and self.press(CENTERING, False) == (True, False)
    assert self.stored() == (False, True)

  def test_nothing_is_stored_without_a_device_state_that_says_parked_now(self):
    self.store(False, False)
    assert REAL_DEVICE() is None and self.ui_state.is_offroad(), "nothing received yet"
    assert self.press(CENTERING, True) == (False, False), "nothing received yet"
    self.loop(False)
    state = REAL_DEVICE()
    assert self.ui_state.started is False and state is not None and state[0] is False and 0.0 <= state[1] < 1.0
    assert self.press(CENTERING, True) == (True, True)
    assert self.press(CENTERING, False) == (False, True)
    for name, turn in (("marked invalid", {"valid": False}), ("old: the loop has stopped", {"age": lane_correction.PARKED_FRESH + 1.0}),
                       ("from a clock ahead of this one", {"age": -5.0}),
                       ("a drive started, ignition not seen yet", {"started": True, "ignition": False})):
      with self.subTest(name):
        self.loop(**{"started": False, **turn})
        assert self.ui_state.is_offroad(), "by the screen's own drive state alone it would have gone through"
        self.neither_way_is_stored()
        self.loop(False, age=lane_correction.PARKED_FRESH / 2)
        assert self.press(CENTERING, False) == (False, True)
    assert lane_correction.PARKED_FRESH == 2.0, "the device state is sent twice a second"

  def test_nothing_is_stored_unless_is_offroad_is_stored_as_exactly_on(self):
    self.loop(False)
    for name, spoil in (("never stored", lambda: self.params.remove("IsOffroad")), ("off", lambda: self.params.put_bool("IsOffroad", False, block=True)),
                        ("empty", lambda: put_file(self.params, "IsOffroad", b"")), ("with a line end", lambda: put_file(self.params, "IsOffroad", b"1\n")),
                        ("not a file", lambda: put_folder(self.params, "IsOffroad"))):
      with self.subTest(name):
        put_file(self.params, "IsOffroad", b"1")
        spoil()
        self.neither_way_is_stored()
    put_file(self.params, "IsOffroad", b"1")
    assert self.press(CENTERING, False) == (False, True)

  def test_a_drive_that_starts_while_a_press_waits_for_another_writer(self):
    # Parked, the switch is touched. Another writer holds the lock, so the press waits. The loop goes on turning,
    # and on one of its turns the drive has started. The other writer finishes. The press is next, and stores nothing
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        for starts in (True, False):
          with self.subTest(small=small, key=key, starts=starts):
            self.loop(False)
            screen = self.screen(small, False, False)
            with self.another_writer() as let_go:
              screen.touch(key)
              for _ in range(10):
                self.loop(False, screen)
                assert lane_correction.presses.busy() and not screen.shown(key)
              if starts:
                self.loop(True, screen)
                assert self.ui_state.started and self.params.get_bool("IsOffroad"), "the manager has not stored the drive yet"
              let_go()
              landed()
            self.loop(starts, screen)
            assert lane_correction.presses.results[-1] == (key, True, REJECTED if starts else CONFIRMED)
            assert self.params.get(key) is (not starts) and screen.shown(key) is (not starts)
            assert screen.enabled(key) is (not starts), "locked while driving"

  def test_a_drive_that_starts_right_before_the_write(self):
    # Either way the switch was pressed: the press is held where it asks whether the car is parked, the loop
    # receives the start of a drive, and the press goes on from there
    asks = lane_correction.parked_now
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        for turning_on in (True, False):
          for how in ("the device says so", "the manager stored it", "it does not start"):
            with self.subTest(small=small, key=key, turning_on=turning_on, how=how):
              self.params.put_bool("IsOffroad", True, block=True)
              self.loop(False)
              screen = self.screen(small, key == BLENDFUL and not turning_on, key == CENTERING and not turning_on)
              about_to_ask, go_on = threading.Event(), threading.Event()

              def parked_now(params, asks=asks, about_to_ask=about_to_ask, go_on=go_on):
                about_to_ask.set()
                assert go_on.wait(20)
                return asks(params)

              with patch.object(lane_correction, "parked_now", parked_now):
                screen.touch(key)
                assert about_to_ask.wait(20)
                self.loop(False, screen)
                assert screen.shown(key) is (not turning_on), "nothing is shown before it is stored"
                if how == "the device says so":
                  self.loop(True, screen)
                elif how == "the manager stored it":
                  self.params.put_bool("IsOffroad", False, block=True)
                go_on.set()
                landed()
              stored_it = how == "it does not start"
              assert lane_correction.presses.results[-1] == (key, turning_on, CONFIRMED if stored_it else REJECTED)
              assert self.params.get(key) is (turning_on if stored_it else not turning_on)
              self.loop(how == "the device says so", screen)
              assert screen.shown(key) is (turning_on if stored_it else not turning_on)

  # --- review follow-up: parked is asked after everything a press has to wait for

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

  def test_a_drive_that_starts_while_the_other_switch_is_read(self):
    # Turning one on reads the other as off first, and that read may wait for a write in progress. The drive
    # starts during it: the device says so, or the manager has stored it. Parked is asked after that read
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        for how in ("the device says so", "the manager stored it", "it does not start"):
          with self.subTest(small=small, key=key, how=how):
            self.params.put_bool("IsOffroad", True, block=True)
            self.loop(False)
            screen = self.screen(small, False, False)
            other = BLENDFUL if key == CENTERING else CENTERING
            there, go_on, patcher = self._held_during(core, "read_switches", lambda params, keys, wait=0.0, other=other: keys == (other,) and wait > 0.0)
            try:
              screen.touch(key)
              assert there.wait(20), "the other switch is read, by a read that may wait"
              self.loop(False, screen)
              assert not screen.shown(key), "nothing is shown before it is stored"
              if how == "the device says so":
                self.loop(True, screen)
                assert self.params.get_bool("IsOffroad"), "the manager has not stored the drive yet"
              elif how == "the manager stored it":
                self.params.put_bool("IsOffroad", False, block=True)
                assert not self.ui_state.started, "the screen has not been told yet"
              go_on.set()
              landed()
            finally:
              go_on.set()
              patcher.stop()
            stored_it = how == "it does not start"
            assert lane_correction.presses.results[-1] == (key, True, CONFIRMED if stored_it else REJECTED)
            assert self.params.get(key) is stored_it and self.params.get(other) is False
            self.loop(how == "the device says so", screen)
            assert screen.shown(key) is stored_it

  def test_the_device_state_is_looked_at_after_the_stores_parked_record(self):
    # Whichever way the switch was pressed. The drive starts while the store's own record is read, which still says
    # parked: the manager stores it only after the device has said so. The device state is looked at after it
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        for turning_on in (True, False):
          for starts in (True, False):
            with self.subTest(small=small, key=key, turning_on=turning_on, starts=starts):
              self.params.put_bool("IsOffroad", True, block=True)
              self.loop(False)
              screen = self.screen(small, key == BLENDFUL and not turning_on, key == CENTERING and not turning_on)
              there, go_on, patcher = self._held_during(lane_correction, "stored_now", lambda params, name: name == "IsOffroad")
              try:
                screen.touch(key)
                assert there.wait(20), "IsOffroad is read from the store before each write"
                if starts:
                  self.loop(True, screen)
                  assert self.params.get_bool("IsOffroad")
                go_on.set()
                landed()
              finally:
                go_on.set()
                patcher.stop()
              assert lane_correction.presses.results[-1] == (key, turning_on, REJECTED if starts else CONFIRMED)
              assert self.params.get(key) is (turning_on if not starts else not turning_on)

  def test_a_press_that_lands_while_the_store_stays_busy_is_shown_as_soon_as_it_can_be_read(self):
    # The write lands, and other writers keep the store's lock for longer than the press waits to read its value
    # back. It is not called stored and not called not stored, and the switch shows what the store holds as soon
    # as the loop can read it
    real = Params.put_bool
    for small in (False, True):
      for key in (CENTERING, BLENDFUL):
        for turning_on in (True, False):
          with self.subTest(small=small, key=key, turning_on=turning_on):
            self.loop(False)
            screen = self.screen(small, key == BLENDFUL and not turning_on, key == CENTERING and not turning_on)
            holders = []

            def then_busy(params, name, value, block=False, real=real, holders=holders):
              real(params, name, value, block)
              if name in (BLENDFUL, CENTERING):
                holders.append(hold_store(params, core.WRITER_WAIT + 1.0))

            with patch.object(Params, "put_bool", then_busy):
              screen.touch(key)
              landed()
            assert lane_correction.presses.results[-1] == (key, turning_on, UNCONFIRMED)
            assert self.params.get(key) is turning_on, "it landed"
            self.loop(False, screen)
            # the store is busy: a frame goes by what was read last. The small screen's switch has re-read its own
            # value on the way, as it does when its panel is shown, and that read waits for nothing: it shows it
            assert lane_correction.stored_on(key) is (not turning_on) and lane_correction.presses.busy() is False
            assert screen.shown(key) is (turning_on if small else not turning_on)
            for holder in holders:
              holder.join(10)
            self.loop(False, screen)
            assert screen.shown(key) is turning_on and lane_correction.stored_on(key) is turning_on
