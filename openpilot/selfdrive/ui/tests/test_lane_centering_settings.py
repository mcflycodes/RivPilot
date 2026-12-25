"""RivPilot: the lane centering switches on the device's own screens. Rivian only, and locked while driving. And
its own settings on the screen that customizes it: stored only while parked, by the thread that stores the lane
correction switches, and shown as stored."""
import math
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot import lane_correction
from openpilot.selfdrive.ui.tests import test_lane_correction_settings as screens
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction as core
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS, TUNING_KEYS
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CONFIRMED, REJECTED, UNCONFIRMED
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import hold_store, put_file, put_folder, store_busy, values_folder
from openpilot.system.ui.lib.application import MousePos

PRESSES = screens.PRESSES
SINGLE_LINE = "LaneCenteringSingleLine"
# another value for each, on its control's own steps, as a remote write might store it
ELSEWHERE = {"LaneCenteringOffset": 0.2, "LaneCenteringE2EAuthority": 0.3, "LaneCenteringGain": 0.2, "LaneCenteringDeadband": 0.1,
             SINGLE_LINE: True, "LaneCenteringSingleLineEdgeDist": 1.7, "LaneCenteringSingleLineLaneDist": 1.3}


def cp(brand):
  return SimpleNamespace(brand=brand, steerControlType="torque", dashcamOnly=False, flags=0)


def param_key(item):
  action = item.action_item
  return getattr(action, "param_key", None) or action.toggle.param_key


class TestLaneCenteringSettings(OpenpilotTestCase):
  def setup_method(self):
    from openpilot.system.ui.lib.application import gui_app
    # no window in tests: widgets get stand-in fonts and textures
    for name in ("font", "texture"):
      patcher = patch.object(gui_app, name, return_value=MagicMock())
      patcher.start()
      self.addCleanup(patcher.stop)
    self.params = Params()
    for key in PARAM_KEYS:
      self.params.put(key, self.params.get_default_value(key), block=True)

  def test_big_screen_steering_panel(self):
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings import steering
    from openpilot.selfdrive.ui.ui_state import ui_state

    layout = steering.SteeringLayout()
    rows = (layout._lane_centering_toggle, layout._lane_centering_settings_button, layout._lane_centering_separator)
    assert not layout._lane_centering_toggle.action_item.get_state(), "off until it is turned on"
    for brand, shown in (("rivian", True), ("toyota", False), (None, False)):
      for offroad in (True, False):
        with self.subTest(brand=brand, offroad=offroad), \
             patch.object(ui_state, "CP", cp(brand) if brand else None), patch.object(ui_state, "started", not offroad):
          layout._update_state()
          assert all(row.is_visible == shown for row in rows)
          assert layout._lane_centering_toggle.action_item.enabled == offroad

  def test_big_screen_customize_panel_is_locked_while_driving(self):
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import lane_centering_settings as sub
    from openpilot.system.ui.sunnypilot.widgets.list_view import LineSeparatorSP

    layout = sub.LaneCenteringSettingsLayout(lambda: None)
    items = [item for item in layout._items if not isinstance(item, LineSeparatorSP)]
    # every setting the controller reads other than the main switch, and nothing else
    assert {param_key(item) for item in items} == set(PARAM_KEYS) - {"LaneCenteringEnabled"}
    for offroad in (True, False):
      # the device state the screen's loop last received: just arrived, and saying what the screen takes the drive to be
      with patch.object(sub.ui_state, "started", not offroad), patch.object(lane_correction, "device", lambda offroad=offroad: (not offroad, 0.0)):
        layout._update_state()
        assert all(item.action_item.enabled == offroad for item in items)
    # and without a device state to go by, whatever the screen's own drive state says
    with patch.object(sub.ui_state, "started", False), patch.object(lane_correction, "device", lambda: None):
      layout._update_state()
      assert not any(item.action_item.enabled for item in items)

  def test_comma_four_toggle(self):
    from openpilot.selfdrive.ui.mici.layouts.settings import driving
    from openpilot.selfdrive.ui.ui_state import ui_state

    layout = driving.DrivingLayoutMici()
    toggle = dict(layout._refresh_toggles)["LaneCenteringEnabled"]
    assert not toggle._checked, "off until it is turned on"
    for brand, shown in (("rivian", True), ("toyota", False), (None, False)):
      for offroad in (True, False):
        with self.subTest(brand=brand, offroad=offroad), \
             patch.object(ui_state, "CP", cp(brand) if brand else None), patch.object(ui_state, "started", not offroad):
          assert toggle.is_visible == shown
          assert toggle.enabled == offroad

  def test_model_authority_setting_says_it_has_no_effect_in_a_curve(self):
    # In a curve the model gets no say whatever this is set to. The setting's own text has to say so, on the
    # device and in the Sunnylink schema.
    import json
    from pathlib import Path
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import lane_centering_settings as sub
    from openpilot.sunnypilot.sunnylink import parked_only

    layout = sub.LaneCenteringSettingsLayout(lambda: None)
    assert param_key(layout._e2e_authority) == "LaneCenteringE2EAuthority"
    device = layout._e2e_authority.description
    assert "no effect in a curve" in device and "straight road" in device

    def items(node):
      if isinstance(node, dict):
        if node.get("key") == "LaneCenteringE2EAuthority" and "description" in node:
          yield node
        for value in node.values():
          yield from items(value)
      elif isinstance(node, list):
        for value in node:
          yield from items(value)

    schema = json.loads((Path(parked_only.__file__).parent / "settings_ui.json").read_text())
    found = list(items(schema))
    assert len(found) == 1
    assert "no effect in a curve" in found[0]["description"] and "straight road" in found[0]["description"]
    # nor in One-Line Mode, which ignores it: said on the setting itself, not only on the mode
    assert "no effect in One-Line Mode" in device and "no effect in One-Line Mode" in found[0]["description"]

  def test_one_line_mode_says_how_it_differs_from_the_rest(self):
    # One-Line Mode keeps clear of a road edge on the far side, drops what it adds instead of easing it out, and
    # hands over only what two-line centering asks for. The main switch says the two-line rule has that exception.
    import json
    from pathlib import Path
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings import steering
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import lane_centering_settings as sub
    from openpilot.sunnypilot.sunnylink import parked_only

    layout = sub.LaneCenteringSettingsLayout(lambda: None)
    assert param_key(layout._single_line) == "LaneCenteringSingleLine"
    wanted = ("road edge", "not eased out", "taken away at once", "only as much is kept as centering between the two lines asks for",
              "Position in Lane and Let the Model Sit Off Center do not apply")
    device = layout._single_line.description
    assert all(text in device for text in wanted)
    assert "unless One-Line Mode is on" in steering.SteeringLayout()._lane_centering_toggle.description

    def texts(node, key):
      if isinstance(node, dict):
        if node.get("key") == key and "description" in node:
          yield " ".join((node["description"] + " " + node.get("details", "")).split())
        for value in node.values():
          yield from texts(value, key)
      elif isinstance(node, list):
        for value in node:
          yield from texts(value, key)

    schema = json.loads((Path(parked_only.__file__).parent / "settings_ui.json").read_text())
    mode = list(texts(schema, "LaneCenteringSingleLine"))
    assert len(mode) == 1 and all(text in mode[0] for text in wanted)
    main = list(texts(schema, "LaneCenteringEnabled"))
    assert len(main) == 1 and "unless One-Line Mode is on" in main[0] and "One-Line Mode is the exception" in main[0]


class Panel:
  """The big screen's Customize Lane Centering panel, driven the way the screen drives it."""
  def __init__(self):
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts import lane_centering_settings as sub
    from openpilot.system.ui.sunnypilot.widgets.list_view import LineSeparatorSP
    self.layout = sub.LaneCenteringSettingsLayout(lambda: None)
    self.items = {param_key(item): item for item in self.layout._items if not isinstance(item, LineSeparatorSP)}
    assert tuple(sorted(self.items)) == tuple(sorted(TUNING_KEYS))
    self.frame()

  def frame(self):
    self.layout._update_state()

  def widget(self, key):
    action = self.items[key].action_item
    return action.toggle if key == SINGLE_LINE else action

  def enabled(self, key):
    return bool(self.items[key].action_item.enabled)

  def shown(self, key):
    action = self.items[key].action_item
    return action.get_state() if key == SINGLE_LINE else action.current_value / 100.0

  def next(self, key):
    """What one touch on the control turns it to, from what it shows."""
    if key == SINGLE_LINE:
      return not self.shown(key)
    action = self.items[key].action_item
    step = action.value_change_step
    return (action.current_value + step if action.current_value + step <= action.max_value else action.current_value - step) / 100.0

  def touch(self, key, force=False):
    """A touch on the control, released: the widget's own handling of it, all of it. It does not wait for the value
    to be stored. `force` is one that gets through although the screen shows the control locked, as it does when
    a drive starts between two frames."""
    if not (force or self.enabled(key)):
      return
    if key == SINGLE_LINE:
      self.widget(key)._handle_mouse_release(MousePos(0, 0))
    else:
      self.widget(key).set_value(round(self.next(key) * 100.0))

  def press(self, key, force=False):
    """The touch, the press dealt with by the thread that stores it, and one more frame."""
    self.touch(key, force)
    screens.landed()
    self.frame()


class Writes:
  """Every write of one of the seven that reaches the store while this is open: which thread made it, the setting,
  the value and whether it waited for the disk."""
  def __init__(self, before=None):
    self.made: list[tuple[str, str, object, bool]] = []
    self.before = before

  def __enter__(self):
    put, put_bool = Params.put, Params.put_bool

    def writing(real):
      def write(params, key, value, block=False):
        if key in TUNING_KEYS:
          if self.before is not None:
            self.before(key)
          self.made.append((threading.current_thread().name, key, value, block))
        real(params, key, value, block)
      return write

    self.patchers = [patch.object(Params, "put", writing(put)), patch.object(Params, "put_bool", writing(put_bool))]
    for patcher in self.patchers:
      patcher.start()
    return self

  def __exit__(self, *exc):
    for patcher in self.patchers:
      patcher.stop()


class TuningScreens(screens.Screens):
  """A Rivian, parked, the seven stored as their declared defaults, and the screen's own state stood in for."""
  def setup_method(self):
    self.setup_screens()
    self.defaults()
    del lane_correction.presses.results[:]

  def defaults(self):
    for key in TUNING_KEYS:
      self.params.put(key, self.params.get_default_value(key), block=True)

  def held(self):
    return {key: self.params.get(key) for key in TUNING_KEYS}

  def drive(self, started):
    patcher = patch.object(self.ui_state, "started", started)
    patcher.start()
    self.addCleanup(patcher.stop)


class TestCustomizeLaneCentering(TuningScreens):
  def test_each_touch_is_stored_by_the_presses_thread_and_shown_once_read_back(self):
    panel = Panel()
    loop = threading.current_thread().name
    for key in TUNING_KEYS:
      with self.subTest(key=key):
        assert panel.enabled(key) and panel.shown(key) == self.params.get(key) == self.params.get_default_value(key)
        turned_to = panel.next(key)
        del lane_correction.presses.results[:]
        with Writes() as writes, patch.object(core, "read_back_value", wraps=core.read_back_value) as read_back:
          panel.touch(key)
          screens.landed()
          assert writes.made == [(PRESSES, key, turned_to, True)], "one write, by that thread and not by the loop, and it waited for the disk"
          assert [call.args[1] for call in read_back.call_args_list] == [key], "read back"
        assert lane_correction.presses.results == [(key, turned_to, CONFIRMED)] and self.params.get(key) == turned_to
        panel.frame()
        assert panel.shown(key) == turned_to and panel.enabled(key)
        assert loop != PRESSES

  def test_a_control_stores_nothing_of_its_own(self):
    # The widget's own write goes to what the screen gave it in place of the store, and that hands the value over
    panel = Panel()
    for key in TUNING_KEYS:
      store = panel.widget(key).params
      assert isinstance(store, lane_correction.ThroughPress)
      before = self.held()
      with patch.object(lane_correction.presses, "submit") as submit:
        if key == SINGLE_LINE:
          store.put_bool(key, True)
        else:
          store.put(key, ELSEWHERE[key])
        assert submit.call_args_list[0].args[1:] == (key, ELSEWHERE[key]) and len(submit.call_args_list) == 1
      assert self.held() == before, "handed over, not written"
    # any other setting written through it is written as it always was
    store = panel.widget("LaneCenteringGain").params
    store.put("LongitudinalPersonality", 2, block=True)
    store.put_bool("IsMetric", True, block=True)
    assert self.params.get("LongitudinalPersonality") == 2 and self.params.get("IsMetric") is True
    assert store.get("LaneCenteringGain") == self.params.get("LaneCenteringGain"), "and it is read through it"

  def test_locked_while_driving_and_a_touch_that_gets_through_stores_nothing(self):
    panel = Panel()
    self.drive(True)
    panel.frame()
    for key in TUNING_KEYS:
      with self.subTest(key=key):
        before = self.held()
        assert not panel.enabled(key)
        with Writes() as writes:
          panel.press(key)  # locked: nothing happens
          panel.press(key, force=True)  # and one that got through is not even handed over
          assert writes.made == [] and lane_correction.presses.results == []
        assert self.held() == before and panel.shown(key) == before[key]

  def test_a_write_that_does_not_land_is_not_shown(self):
    panel = Panel()
    real = Params.put
    for key in TUNING_KEYS:
      with self.subTest(key=key, way="the store drops it"):
        before, turned_to = self.held(), panel.next(key)
        del lane_correction.presses.results[:]
        with patch.object(Params, "put", lambda params, name, value, block=False, dropped=key: None if name == dropped else real(params, name, value, block)):
          panel.press(key)
        assert lane_correction.presses.results == [(key, turned_to, REJECTED)]
        assert self.held() == before and panel.shown(key) == before[key] and panel.enabled(key)
    if os.geteuid() == 0:
      return  # whoever may write anywhere cannot be kept from writing the values
    folder = os.path.realpath(values_folder(self.params))
    for key in TUNING_KEYS:
      with self.subTest(key=key, way="values that may not be written"):
        before, turned_to = self.held(), panel.next(key)
        del lane_correction.presses.results[:]
        os.chmod(folder, 0o555)
        try:
          panel.press(key)
        finally:
          os.chmod(folder, 0o775)
        assert lane_correction.presses.results == [(key, turned_to, REJECTED)]
        assert self.held() == before and panel.shown(key) == before[key]
        panel.press(key)
        assert self.params.get(key) == turned_to == panel.shown(key), "and one that lands is"

  def test_a_touch_that_lands_while_the_store_stays_busy_is_shown_as_soon_as_it_can_be_read(self):
    panel = Panel()
    real = Params.put
    for key in TUNING_KEYS:
      with self.subTest(key=key):
        turned_to = panel.next(key)
        was = panel.shown(key)
        holders = []

        def put(params, name, value, block=False, busy=key, holders=holders):
          real(params, name, value, block)
          if name == busy:
            holders.append(hold_store(params, core.WRITER_WAIT + 0.75))

        del lane_correction.presses.results[:]
        with patch.object(Params, "put", put):
          panel.touch(key)
          screens.landed()
        assert lane_correction.presses.results == [(key, turned_to, UNCONFIRMED)], "neither stored nor not stored, as far as the press knows"
        panel.frame()  # the store's own lock is still held: what a control shows is read without it
        assert panel.shown(key) == turned_to != was and self.params.get(key) == turned_to, "shown as stored"
        for holder in holders:
          holder.join(10)
        panel.frame()
        assert panel.shown(key) == turned_to and panel.enabled(key)

  def test_a_value_changed_elsewhere_is_shown_and_the_next_touch_steps_from_it(self):
    panel = Panel()
    for key in TUNING_KEYS:
      with self.subTest(key=key):
        Params().put(key, ELSEWHERE[key], block=True)  # a remote write, say, with the panel open
        panel.frame()
        assert panel.shown(key) == ELSEWHERE[key]
        turned_to = panel.next(key)
        panel.press(key)
        assert self.params.get(key) == turned_to == panel.shown(key)
        if key != SINGLE_LINE:
          step = panel.items[key].action_item.value_change_step / 100.0
          assert math.isclose(abs(turned_to - ELSEWHERE[key]), step, abs_tol=1e-9), "one step from what is stored"

  def test_what_is_shown_is_what_lane_centering_reads(self):
    panel = Panel()
    gain, offset = panel.items["LaneCenteringGain"].action_item, panel.items["LaneCenteringOffset"].action_item
    # every value a control can store shows as itself: 0.29 is a hair under 29 hundredths as a float
    for control in (gain, offset, panel.items["LaneCenteringDeadband"].action_item, panel.items["LaneCenteringSingleLineEdgeDist"].action_item):
      for step in range(control.min_value, control.max_value + 1, control.value_change_step):
        self.params.put(control.param_key, step / 100.0, block=True)
        panel.frame()
        assert control.current_value == step, (control.param_key, step)
    # stored outside the control's range, by something else: held to the range, so that a touch steps within it
    for stored, shown in ((5.0, 100), (-3.0, 0), (0.123, 12)):
      self.params.put("LaneCenteringGain", stored, block=True)
      panel.frame()
      assert gain.current_value == shown
    # never stored, or nothing that can be made sense of: the declared default, as lane centering reads it
    for contents in (None, b"", b"a lot", b"0.6.1"):
      self.params.put("LaneCenteringGain", 0.2, block=True)
      panel.frame()
      put_file(self.params, "LaneCenteringGain", contents)
      panel.frame()
      assert gain.current_value == 60, contents
    put_folder(self.params, "LaneCenteringGain")
    panel.frame()
    assert gain.current_value == 60
    put_file(self.params, "LaneCenteringGain", b"nan")  # not a number at all: the default, as lane centering reads it
    panel.frame()
    assert gain.current_value == 60
    # the switch among them, and the two rows it opens
    for contents, on in ((b"1", True), (b"0", False), (None, False), (b"yes", False)):
      put_file(self.params, SINGLE_LINE, contents)
      panel.frame()
      assert panel.shown(SINGLE_LINE) is on
      assert panel.items["LaneCenteringSingleLineEdgeDist"].is_visible == on == panel.items["LaneCenteringSingleLineLaneDist"].is_visible

  def test_a_touch_is_handled_at_once_and_frames_do_not_wait_while_the_store_is_writing(self):
    panel = Panel()
    for key in TUNING_KEYS:
      with self.subTest(key=key):
        was, turned_to = panel.shown(key), panel.next(key)
        with store_busy(self.params):  # the store's own lock, held as it is for the length of every write of any value
          start = time.monotonic()
          panel.touch(key)
          for _ in range(50):
            panel.frame()
            assert panel.shown(key) == was and self.params.get(key) == was, "shown as stored: not changed yet"
            assert not any(panel.enabled(other) for other in TUNING_KEYS), "no second touch while one is being stored"
            assert not lane_correction.changeable(), "nor a press on the switch"
          took = time.monotonic() - start
          assert lane_correction.presses.busy() and took < 10.0, took  # far less: the bound is only against a hang
        screens.landed()
        panel.frame()
        assert panel.shown(key) == turned_to == self.params.get(key) and panel.enabled(key)
        assert lane_correction.presses.results[-1] == (key, turned_to, CONFIRMED)

  def test_touches_are_stored_one_at_a_time_in_the_order_they_were_made(self):
    panel = Panel()
    order = [key for key in TUNING_KEYS if key != SINGLE_LINE]
    turned_to = {key: panel.next(key) for key in order}
    with Writes() as writes:
      with store_busy(self.params):
        for key in order:
          panel.touch(key, force=True)  # touches that got through before the screen locked its controls
        assert len(writes.made) <= 1, "the first is at its write, waiting for the store, and the rest wait behind it"
      screens.landed()
    assert [(key, value) for _, key, value, _ in writes.made] == [(key, turned_to[key]) for key in order]
    assert {thread for thread, *_ in writes.made} == {PRESSES}
    assert self.held() == {**turned_to, SINGLE_LINE: False}

  def test_a_stored_value_that_is_no_number_or_far_out_of_range_shows_as_what_lane_centering_uses(self):
    # What is shown for a stored value: its default where it is no number, and the end of its range where it lies
    # outside it (tuning_value). Lane centering itself steers with no such value: beside one it is not selected
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import TUNING_RANGES, tuning_value
    panel = Panel()
    for key, (default, low, high) in TUNING_RANGES.items():
      control = panel.items[key].action_item
      for was in (low, 0.0 if low <= 0.0 <= high else high):  # what the control showed before
        for contents in (b"nan", b"inf", b"-inf", b"1e308", b"-1e308", b"1.7976931348623157e308", b"1e307", b"-1e307", b"1e400", b"5e-324"):
          with self.subTest(key=key, was=was, contents=contents):
            self.params.put(key, was, block=True)
            panel.frame()
            assert panel.shown(key) == was
            put_file(self.params, key, contents)
            panel.frame()  # no stored value is too large to scale
            held_to = tuning_value(key, self.params.get(key, return_default=True))
            assert held_to in (default, low, high) or contents == b"5e-324", "its default, or an end of its range"
            assert math.isclose(panel.shown(key), held_to, abs_tol=1e-9), f"shows {panel.shown(key)} for what is held to {held_to}"
            assert control.min_value <= control.current_value <= control.max_value
      self.params.put(key, default, block=True)
    # zero shown, then no number stored: the default lane centering then uses, and not the zero shown before
    self.params.put("LaneCenteringGain", 0.0, block=True)
    panel.frame()
    assert panel.shown("LaneCenteringGain") == 0.0
    put_file(self.params, "LaneCenteringGain", b"nan")
    panel.frame()
    assert panel.shown("LaneCenteringGain") == 0.6


class TestCustomizeLaneCenteringOnTheScreensOwnLoop(TuningScreens):
  """With the screen's own state as its loop makes it from what the device sends, and not stood in for. Parked, for
  the seven as for the switch, is a device state that is valid and just arrived and says no drive has
  started, the screen's own drive state, and IsOffroad stored as exactly on: asked right before the write, by the
  thread that makes it."""

  def setup_method(self):
    self.setup_screens()
    for name, value in (("sm", messaging.SubMaster(list(self.ui_state.sm.services))), ("ignition", False),
                        ("panda_type", self.ui_state.panda_type), ("light_sensor", self.ui_state.light_sensor)):
      patcher = patch.object(self.ui_state, name, value)
      patcher.start()
      self.addCleanup(patcher.stop)
    patcher = patch.object(lane_correction, "device", screens.REAL_DEVICE)
    patcher.start()
    self.addCleanup(patcher.stop)
    self.addCleanup(screens.landed)
    self.defaults()
    del lane_correction.presses.results[:]

  def loop(self, started, panel=None, ignition=None, valid=True, age=0.0):
    """One turn of the screen's loop on what the device sent. `age` is how long ago it was received."""
    msgs = [screens.device_state(started, valid), screens.panda_states(started if ignition is None else ignition)]
    self.ui_state.sm.update_msgs(time.monotonic() - age, msgs)
    self.ui_state._update_state()
    if panel is not None:
      panel.frame()

  def nothing_is_stored(self, panel, key, locked=True):
    before = self.held()
    del lane_correction.presses.results[:]
    with Writes() as writes:
      assert panel.enabled(key) is not locked
      panel.press(key, force=True)
      assert writes.made == [], f"written: {writes.made}"
    assert self.held() == before and panel.shown(key) == before[key]
    return lane_correction.presses.results

  def test_a_drive_the_device_has_started_locks_all_seven_before_the_ignition_is_seen(self):
    # The device state says a drive has started. The screen's own drive state waits for the ignition as well, and
    # says parked until then. The manager turns its stored parked record off only after it has seen the device state
    for is_offroad in (True, False):
      for key in TUNING_KEYS:
        with self.subTest(key=key, is_offroad_still_stored=is_offroad):
          self.params.put_bool("IsOffroad", is_offroad, block=True)
          self.loop(False)
          panel = Panel()
          assert panel.enabled(key)
          self.loop(True, panel, ignition=False)
          assert self.ui_state.sm["deviceState"].started and self.ui_state.is_offroad(), "by the screen's own drive state alone it would be changeable"
          assert self.nothing_is_stored(panel, key) == [], "locked, and a touch that got through is not even handed over"
          assert not lane_correction.tuning_changeable() and not lane_correction.parked_shown()
    # parked again, by all three: changeable again, and stored
    self.params.put_bool("IsOffroad", True, block=True)
    for key in TUNING_KEYS:
      self.loop(False, panel)
      turned_to = panel.next(key)
      panel.press(key)
      assert self.params.get(key) == turned_to

  def test_nothing_is_stored_without_a_device_state_that_says_parked_now(self):
    assert screens.REAL_DEVICE() is None and self.ui_state.is_offroad(), "nothing received yet"
    panel = Panel()
    for key in TUNING_KEYS:
      assert self.nothing_is_stored(panel, key) == [], "nothing received yet"
    for name, turn in (("marked invalid", {"valid": False}), ("old: the loop has stopped", {"age": lane_correction.PARKED_FRESH + 1.0}),
                       ("from a clock ahead of this one", {"age": -5.0}), ("a drive started, ignition not seen yet", {"started": True, "ignition": False}),
                       ("a drive", {"started": True})):
      for key in TUNING_KEYS:
        with self.subTest(name, key=key):
          self.loop(False, panel)
          assert panel.enabled(key)
          self.loop(**{"started": False, **turn}, panel=panel)
          assert self.nothing_is_stored(panel, key) == []
    for key in TUNING_KEYS:
      self.loop(False, panel, age=lane_correction.PARKED_FRESH / 2)
      turned_to = panel.next(key)
      panel.press(key)
      assert self.params.get(key) == turned_to, "a device state half as old as may be: stored"

  def test_nothing_is_stored_unless_is_offroad_is_stored_as_exactly_on(self):
    # The screen does not read the stored parked record to lock its controls. The thread that stores a touch does,
    # right before the write
    self.loop(False)
    panel = Panel()
    for name, spoil in (("never stored", lambda: self.params.remove("IsOffroad")), ("off", lambda: self.params.put_bool("IsOffroad", False, block=True)),
                        ("empty", lambda: put_file(self.params, "IsOffroad", b"")), ("with a line end", lambda: put_file(self.params, "IsOffroad", b"1\n")),
                        ("not a file", lambda: put_folder(self.params, "IsOffroad"))):
      for key in TUNING_KEYS:
        with self.subTest(name, key=key):
          put_file(self.params, "IsOffroad", b"1")
          self.loop(False, panel)
          turned_to = panel.next(key)
          spoil()
          assert self.nothing_is_stored(panel, key, locked=False) == [(key, turned_to, REJECTED)], "handed over, and not stored"
    put_file(self.params, "IsOffroad", b"1")
    self.loop(False, panel)
    turned_to = panel.next("LaneCenteringGain")
    panel.press("LaneCenteringGain")
    assert self.params.get("LaneCenteringGain") == turned_to

  def test_parked_is_asked_by_the_thread_that_stores_it_and_straight_before_the_write(self):
    self.loop(False)
    panel = Panel()
    for key in TUNING_KEYS:
      with self.subTest(key=key):
        order: list[tuple] = []
        parked_now, cast = lane_correction.parked_now, Params.python2cpp

        def asked(params, parked_now=parked_now, order=order):
          answer = parked_now(params)
          order.append(("parked", threading.current_thread().name, answer))
          return answer

        def bytes_made(params, *args, cast=cast, order=order):
          order.append(("bytes", threading.current_thread().name))
          return cast(params, *args)

        self.loop(False, panel)
        turned_to = panel.next(key)
        with patch.object(lane_correction, "parked_now", asked), patch.object(Params, "python2cpp", bytes_made), \
             Writes(before=lambda name, order=order: order.append(("write", threading.current_thread().name))):
          panel.press(key)
        # the bytes for the value, parked, the write (which makes its bytes again inside the store): nothing between the last two
        assert order == [("bytes", PRESSES), ("parked", PRESSES, True), ("write", PRESSES), ("bytes", PRESSES)], order
        assert self.params.get(key) == turned_to

  def test_a_drive_that_starts_after_the_touch_was_handed_over_is_seen_right_before_the_write(self):
    # Parked, the control is touched and the touch handed over. The drive starts before the thread comes to store
    # it: the device says so, with the ignition not yet seen and the stored parked record still on
    self.loop(False)
    panel = Panel()
    cast = Params.python2cpp
    for key in TUNING_KEYS:
      with self.subTest(key=key):
        self.loop(False, panel)
        before, turned_to = self.held(), panel.next(key)
        started = threading.Event()

        def bytes_made(params, *args, started=started):
          made = cast(params, *args)  # the last thing the thread does before it asks whether the car is parked
          if not started.is_set():
            self.loop(True, ignition=False)
            started.set()
          return made

        del lane_correction.presses.results[:]
        with patch.object(Params, "python2cpp", bytes_made), Writes() as writes:
          assert panel.enabled(key)
          panel.touch(key)
          screens.landed()
          assert started.is_set() and writes.made == []
        assert self.ui_state.is_offroad() and self.params.get("IsOffroad") is True, "only the device state says so"
        assert lane_correction.presses.results == [(key, turned_to, REJECTED)] and self.held() == before
        panel.frame()
        assert panel.shown(key) == before[key] and not panel.enabled(key)
