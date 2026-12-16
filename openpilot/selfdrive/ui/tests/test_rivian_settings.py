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

  def test_fresh_manager_defaults(self):
    params = Params()
    for key in ("SpeedLimitMode", "SpeedLimitOffsetType", "SpeedLimitValueOffset", "RivPilotPersonalitySpeedOffset"):
      params.put(key, params.get_default_value(key), block=True)
    state = SimpleNamespace(params=params, CP=SimpleNamespace(brand="rivian"), is_offroad=lambda: True)
    with patch.object(camera, "ui_state", state):
      self.assertEqual(camera.label(False), "information")
      camera.cycle(False)
      self.assertEqual(camera.label(False), "assist")
      self.assertEqual(camera.label(True), "profile")

  def test_transient_banner_takes_priority(self):
    from openpilot.selfdrive.ui.sunnypilot.mici.onroad.hud_renderer import HudRendererSP, HudRenderer
    hud = HudRendererSP.__new__(HudRendererSP)
    hud.is_cruise_set = hud._can_draw_top_icons = True
    hud._set_speed_alpha = 1.
    hud._personality_alpha_filter = MagicMock(x=1.)
    hud.blind_spot_indicators = MagicMock()
    hud._font_bold = MagicMock()
    with patch.object(HudRenderer, "_render"), patch.object(camera, "is_rivian", return_value=True), patch.object(camera, "draw_camera_limit") as draw:
      hud._render(camera.rl.Rectangle(0, 0, 464, 240))
      hud._personality_alpha_filter.x = 0.
      hud._render(camera.rl.Rectangle(0, 0, 275, 240))
      draw.assert_not_called()
      hud._render(camera.rl.Rectangle(0, 0, 464, 240))
      draw.assert_called_once()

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


class TestGapSettings(OpenpilotTestCase):
  def test_gap_buttons(self):
    from openpilot.selfdrive.ui.sunnypilot import rivian_gap as gap
    state = SimpleNamespace(params=Params(), CP=SimpleNamespace(brand="rivian"), is_offroad=lambda: False)
    with patch.object(camera, "ui_state", state), patch.object(gap, "ui_state", state):
      for name, follow, speed in (("relaxed", "0% (stock)", "+0%"), ("standard", "5% closer", "+8%"), ("aggressive", "10% closer", "+15%")):
        assert gap.label(gap.FOLLOW[name]) == follow
        assert gap.label(gap.SPEED[name]) == speed
      for key, choices in gap.CHOICES.items():
        gap.cycle(key)
        assert state.params.get(key) is None
        state.is_offroad = lambda: True
        seen = set()
        for _ in choices:
          gap.cycle(key)
          seen.add(state.params.get(key))
        assert seen == set(choices)
        state.is_offroad = lambda: False
