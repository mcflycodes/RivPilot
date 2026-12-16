import os
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

from opendbc.car.rivian.values import RivianFlags
from openpilot.common.params import Params, ParamKeyFlag
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.mici.layouts.settings import rivian
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer
from openpilot.common.filter_simple import FirstOrderFilter
import raylib_nb as rl
from openpilot.selfdrive.ui.mici.widgets.button import BigButton


class TestRivianSettings(OpenpilotTestCase):
  def test_offroad_only(self):
    params = Params()
    cp = SimpleNamespace(brand="rivian", flags=RivianFlags.ANGLE_HARNESS)
    state = SimpleNamespace(params=params, CP=cp, is_offroad=lambda: False)
    with patch.object(rivian, "ui_state", state), patch.object(BigButton, "__init__", return_value=None), patch.object(BigButton, "set_value"):
      buttons = rivian.rivian_settings()
      for item in buttons:
        self.assertTrue(item._supported())
        item._handle_mouse_release(None)
        self.assertIsNone(params.get(item.key))
      state.is_offroad = lambda: True
      for item in buttons:
        item._handle_mouse_release(None)
      self.assertEqual(params.get("SpeedLimitMode"), 3)
      self.assertEqual(params.get("SpeedLimitValueOffset"), 0)
      self.assertFalse(params.get_bool("RivPilotPersonalitySpeedOffset"))
      self.assertFalse(params.get_bool("RivianMads"))
      self.assertEqual(params.get("RivianMadsSteeringMode"), 1)
      cp.flags = 0
      self.assertFalse(buttons[-1]._supported())
      cp.brand = "toyota"
      self.assertFalse(any(item._supported() for item in buttons))

  def test_display_cleared_between_drives(self):
    params = Params()
    params.put("RivianCameraLimit", -10000, block=True)
    params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)
    self.assertIsNone(params.get("RivianCameraLimit"))

  def test_transient_banner_takes_priority(self):
    hud = HudRenderer.__new__(HudRenderer)
    hud.is_cruise_set = True
    hud._set_speed_alpha = 1.
    hud._personality_alpha_filter = FirstOrderFilter(1., 0.1, 0.05)
    hud._camera_limit = 20000
    hud._camera_poll = 4.95
    with patch.dict(rivian.ui_state.sm.alive, longitudinalPlan=False), \
         patch.object(rivian.ui_state.params, "get", return_value=0) as get, \
         patch.object(rivian.ui_state, "started", True), patch.object(rivian.ui_state, "started_time", 5.), \
         patch.object(rivian.ui_state, "received_since_started", return_value=False) as received, \
         patch("time.monotonic", return_value=5.1) as clock:
      hud._draw_camera_limit(rl.Rectangle(0, 0, 464, 240))
      hud._personality_alpha_filter.x = 0.
      hud._draw_camera_limit(rl.Rectangle(0, 0, 275, 240))
      get.assert_not_called()
      hud._draw_camera_limit(rl.Rectangle(0, 0, 464, 240))
      get.assert_not_called()
      received.return_value = True
      hud._draw_camera_limit(rl.Rectangle(0, 0, 464, 240))
      get.assert_not_called()
      rivian.ui_state.sm.alive["longitudinalPlan"] = True
      for _ in range(5):
        hud._draw_camera_limit(rl.Rectangle(0, 0, 464, 240))
      get.assert_called_once_with("RivianCameraLimit")
      clock.return_value = 5.4
      hud._draw_camera_limit(rl.Rectangle(0, 0, 464, 240))
      self.assertEqual(get.call_count, 2)
