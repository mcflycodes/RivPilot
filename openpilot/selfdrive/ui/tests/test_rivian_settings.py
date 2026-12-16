import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot import rivian_camera as camera


class TestRivianSettings(OpenpilotTestCase):
  def test_offroad_only(self):
    params = Params()
    cp = SimpleNamespace(brand="rivian")
    state = SimpleNamespace(params=params, CP=cp, is_offroad=lambda: False)
    with patch.object(camera, "ui_state", state):
      self.assertEqual(camera.label(False), "information")
      self.assertEqual(camera.label(True), "profile")
      camera.cycle(False)
      camera.cycle(True)
      self.assertIsNone(params.get("SpeedLimitMode"))
      self.assertIsNone(params.get("SpeedLimitOffsetType"))
      state.is_offroad = lambda: True
      camera.cycle(False)
      camera.cycle(True)
      self.assertEqual(params.get("SpeedLimitMode"), 3)
      self.assertEqual(params.get("SpeedLimitValueOffset"), 0)
      self.assertFalse(params.get_bool("RivPilotPersonalitySpeedOffset"))
      cp.brand = "toyota"
      camera.cycle(False)
      self.assertEqual(params.get("SpeedLimitMode"), 3)

  def test_stale_and_units(self):
    sm = MagicMock()
    resolver = sm.__getitem__.return_value.speedLimit.resolver
    resolver.speedLimitLast = 50 * CV.MPH_TO_MS
    resolver.speedLimitLastValid = True
    state = SimpleNamespace(sm=sm, is_metric=False, started=True, received_since_started=lambda _: True)
    with patch.object(camera, "ui_state", state), patch.object(camera, "rl") as rl, patch.object(camera, "measure_text_cached"):
      rect = SimpleNamespace(x=0, y=0, width=464)
      sm.all_checks.return_value = False
      camera.draw_camera_limit(rect, None)
      rl.draw_rectangle.assert_not_called()
      sm.all_checks.return_value = True
      for live, expected in ((True, ["LIMIT", "50"]), (False, ["HELD", "80"])):
        resolver.speedLimitValid = live
        state.is_metric = not live
        rl.reset_mock()
        camera.draw_camera_limit(rect, None)
        self.assertEqual([call.args[1] for call in rl.draw_text_ex.call_args_list], expected)
