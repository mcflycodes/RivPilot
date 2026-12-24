"""RivPilot: the Blendful and lane centering switches on the device's own screens. On a Rivian they are chosen one
at a time, while parked, and neither screen turns the other one off for the driver. Other cars are as before."""
import os
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot import lane_correction
from openpilot.system.ui.lib.application import MousePos

BLENDFUL, CENTERING = "Blendful", "LaneCenteringEnabled"


def cp(brand):
  return SimpleNamespace(brand=brand, steerControlType="torque", dashcamOnly=False, flags=0, steerActuatorDelay=0.1)


class Store:
  """The settings store as a switch uses it. Writes land before the next line of the test and are kept."""
  def __init__(self):
    self.params = Params()
    self.writes = []

  def put_bool(self, key, value, block=False):
    self.writes.append((key, value))
    self.params.put_bool(key, value, block=True)

  def __getattr__(self, name):
    return getattr(self.params, name)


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
    self.store = Store()
    for switch in self.switches.values():
      (switch if small else switch.toggle).params = self.store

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

  def press(self, key, force=False):
    """A touch on the switch. `force` is a touch that gets through although the screen shows it locked."""
    if not (force or self.enabled(key)):
      return
    switch = self.switches[key] if self.small else self.switches[key].toggle
    switch._handle_mouse_release(MousePos(0, 0))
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
