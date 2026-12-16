import os
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

from opendbc.car.rivian.values import RivianFlags
from openpilot.common.params import Params, ParamKeyFlag
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.mici.layouts.settings import rivian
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
