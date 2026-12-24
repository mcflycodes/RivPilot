"""RivPilot: the Blendful and lane centering switches on the device's own screens. On a Rivian they are chosen one
at a time, while parked, and neither screen turns the other one off for the driver. Other cars are as before."""
import base64
import multiprocessing
import os
import threading
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot import lane_correction
from openpilot.sunnypilot.sunnylink.parked_only import RemoteWriteRefused
from openpilot.system.ui.lib.application import MousePos

BLENDFUL, CENTERING = "Blendful", "LaneCenteringEnabled"


def cp(brand):
  return SimpleNamespace(brand=brand, steerControlType="torque", dashcamOnly=False, flags=0, steerActuatorDelay=0.1)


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


def press_on_a_screen(key, barrier, results):
  """A process of its own, as the device's screens are: a press that turns `key` on. Its write is held, after all it
  read, until the other process is at its own write too, or for as long as the barrier allows."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  with held_before_writing(barrier) as together:
    shown = lane_correction.press(key, True)
  results.put(("screen", shown, ui_state.params.get(key), list(together)))


def remote_write(key, barrier, results):
  """A process of its own, as the remote settings service is: a save that turns `key` on, held the same way."""
  from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
  with held_before_writing(barrier) as together:
    try:
      sunnylinkd.saveParams({key: base64.b64encode(b"1").decode()})
      saved = True
    except RemoteWriteRefused:
      saved = False
  results.put(("remote", saved, Params().get(key), list(together)))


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
    """A touch on the switch, released: the widget's own handling of it, all of it. `force` is a touch that gets
    through although the screen shows it locked. `before_own_write` happens after the press was handled and before
    the widget stores its own value, if it stores one."""
    if not (force or self.enabled(key)):
      return
    self.widgets[key].params.before_write = before_own_write
    try:
      self.widgets[key]._handle_mouse_release(MousePos(0, 0))
    finally:
      self.widgets[key].params.before_write = None
    self.update()


class TestLaneCorrectionSettings(OpenpilotTestCase):
  def setup_method(self):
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
    self.car(brand="rivian", offroad=True, tinygrad=True)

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

  def test_defaults_select_lane_centering_and_lock_blendful(self):
    for small in (False, True):
      screen = self.screen(small)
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
      screen = self.screen(small)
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

  def test_another_car_is_as_before(self):
    # lane centering is not shown there and its stored value, on by default, does not lock Blendful
    for small in (False, True):
      for offroad in (True, False):
        with self.subTest(small=small, offroad=offroad):
          self.car(brand="toyota", offroad=offroad, tinygrad=True)
          screen = self.screen(small)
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
      barrier, results = ctx.Barrier(2, timeout=0.3), ctx.Queue()
      processes = [ctx.Process(target=press_on_a_screen, args=(on_screen, barrier, results)),
                   ctx.Process(target=remote_write, args=(remote, barrier, results))]
      for process in processes:
        process.start()
      got = {who: (accepted, stored, together) for who, accepted, stored, together in (results.get(timeout=30) for _ in processes)}
      for process in processes:
        process.join(10)
      assert sorted((got["screen"][0], got["remote"][0])) == [False, True], got
      assert self.params.get(on_screen) is got["screen"][0] and self.params.get(remote) is got["remote"][0]
      assert not (self.params.get(BLENDFUL) and self.params.get(CENTERING))
      assert got["screen"][2] + got["remote"][2] == [False], "the two were at their writes together"

  def test_a_press_made_while_the_settings_are_being_changed_elsewhere_stores_nothing(self):
    from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction as core
    for key in (BLENDFUL, CENTERING):
      self.store(False, False)
      with patch.object(core, "LOCK_TIMEOUT", 0.05), core.selection_lock(self.params):
        assert lane_correction.press(key, True) is False
        assert self.params.get(key) is False
        self.params.put_bool(key, True, block=True)
        assert lane_correction.press(key, False) is False and self.params.get(key) is False, "turning one off waits for nobody"
      assert lane_correction.press(key, True) is True and self.params.get(key) is True

  def test_a_drive_that_starts_while_a_press_waits_its_turn(self):
    from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction as core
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
    assert lane_correction.press(CENTERING, True) is False
    thread.join(5)
    assert self.params.get(CENTERING) is False and self.params.get(BLENDFUL) is False

  def remote(self, **values):
    """A Sunnylink save, start to finish."""
    from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
    sunnylinkd.saveParams({key: base64.b64encode(b"1" if value else b"0").decode() for key, value in values.items()})

  def rivian_for_sunnylink(self):
    from opendbc.car.structs import car
    self.params.put("CarParamsPersistent", car.CarParams.new_message(brand="rivian").to_bytes(), block=True)
    self.params.put_bool("IsOffroad", True, block=True)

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

            def put_bool(params, name, value, block=False, stored_by=stored_by, real=real, own=screen.widgets[key].params):
              stored_by.append((name, value, own.writes[-1:] == [(name, value)]))
              real(params, name, value, block)

            del screen.widgets[key].params.writes[:]
            with patch.object(Params, "put_bool", put_bool):
              screen.press(key)
            assert self.params.get(key) is turned_to
            assert screen.widgets[key].params.writes == [(key, turned_to)], "the widget did come to write"
            assert stored_by == [(key, turned_to, False)], "one write reached the store, made before the widget's own"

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

