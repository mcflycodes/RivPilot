"""RivPilot: steering without the car's cruise control has a UI status and a color of its own."""
import os
os.environ.setdefault("RAYLIB_BACKEND", "headless")

import raylib_nb as rl
from openpilot.cereal import log, messaging
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.mici.onroad.status import StatusFade
from openpilot.selfdrive.ui.onroad.augmented_road_view import BORDER_COLORS
from openpilot.selfdrive.ui.ui_state import STEERING_ONLY_RGB, UIStatus, ui_state

State = log.SelfdriveState.OpenpilotState


class FakeSM:
  def __init__(self, enabled, active, state):
    msg = messaging.new_message('selfdriveState')
    msg.selfdriveState.enabled = enabled
    msg.selfdriveState.active = active
    msg.selfdriveState.state = state
    self.data = {"selfdriveState": msg.selfdriveState}
    self.updated = {"selfdriveState": True}
    self.frame = 0

  def __getitem__(self, name):
    return self.data[name]


class TestSteeringOnlyStatus(OpenpilotTestCase):
  def setup_method(self):
    self.saved = (ui_state.sm, ui_state.started, ui_state.status, ui_state._engaged_prev, ui_state._started_prev)
    ui_state.started = ui_state._started_prev = True

  def teardown_method(self):
    ui_state.sm, ui_state.started, ui_state.status, ui_state._engaged_prev, ui_state._started_prev = self.saved

  def _status(self, enabled, active, state):
    ui_state.sm = FakeSM(enabled, active, state)  # ty: ignore[invalid-assignment]
    ui_state._engaged_prev = ui_state.engaged
    ui_state._update_status()
    return ui_state.status

  def test_status(self):
    assert self._status(False, False, State.disabled) == UIStatus.DISENGAGED
    # upstream: enabled, with or without active
    assert self._status(True, True, State.enabled) == UIStatus.ENGAGED
    assert self._status(True, False, State.softDisabling) == UIStatus.ENGAGED
    assert self._status(True, False, State.overriding) == UIStatus.OVERRIDE
    assert self._status(True, False, State.preEnabled) == UIStatus.OVERRIDE
    # steering without ACC (selfdrived/mads_ext.py), and suspended
    assert self._status(False, True, State.enabled) == UIStatus.STEERING_ONLY
    assert self._status(False, False, State.enabled) == UIStatus.DISENGAGED
    assert self._status(False, False, State.overriding) == UIStatus.OVERRIDE

  def test_acc_going_off_changes_the_status(self):
    assert self._status(True, True, State.enabled) == UIStatus.ENGAGED
    assert self._status(False, True, State.enabled) == UIStatus.STEERING_ONLY

  def test_border_has_a_color_of_its_own(self):
    assert set(BORDER_COLORS) == set(UIStatus)
    colors = [(c.r, c.g, c.b) for c in BORDER_COLORS.values()]
    assert len(set(colors)) == len(colors)

  def test_small_screen_colors(self):
    # the widgets of the small screen give a color for each upstream status only
    green, white, grey = rl.Color(0, 255, 64, 255), rl.Color(255, 255, 255, 255), rl.Color(200, 200, 200, 128)
    colors = {UIStatus.ENGAGED: green, UIStatus.OVERRIDE: white, UIStatus.DISENGAGED: grey}
    seen = {}
    for args, status in (((True, True, State.enabled), UIStatus.ENGAGED), ((False, True, State.enabled), UIStatus.STEERING_ONLY),
                         ((False, False, State.disabled), UIStatus.DISENGAGED)):
      assert self._status(*args) == status
      fade = StatusFade(0.1)
      c = fade.color(colors)
      seen[status] = (c.r, c.g, c.b, c.a)
      # as bright and as present as engaged
      assert fade.weight(UIStatus.ENGAGED) == (0.0 if status == UIStatus.DISENGAGED else 1.0)
      assert fade.weight(UIStatus.DISENGAGED) == (1.0 if status == UIStatus.DISENGAGED else 0.0)
    assert seen[UIStatus.ENGAGED] == (0, 255, 64, 255)
    assert seen[UIStatus.STEERING_ONLY] == (*STEERING_ONLY_RGB, 255)
    assert seen[UIStatus.DISENGAGED] == (200, 200, 200, 128)
    assert colors.keys() == {UIStatus.ENGAGED, UIStatus.OVERRIDE, UIStatus.DISENGAGED}  # the caller's dict is left alone
