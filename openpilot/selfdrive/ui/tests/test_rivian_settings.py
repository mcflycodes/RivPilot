import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

os.environ.setdefault("RAYLIB_BACKEND", "headless")

from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot import rivian_camera as camera


class TestRivianSettings(OpenpilotTestCase):
  def test_departure_message_is_visible_when_screen_off_timer_expires(self):
    from openpilot.cereal import log
    from openpilot.selfdrive.ui.sunnypilot.ui_state import DeviceSP, OnroadBrightness

    ss = log.SelfdriveState.new_message(alertType="e2eChime/permanent")
    state = SimpleNamespace(sm={"selfdriveState": ss}, started=True,
                            onroad_brightness_timer=0, onroad_brightness=OnroadBrightness.SCREEN_OFF)
    self.assertEqual(DeviceSP.set_onroad_brightness(state, True, 6., 10., 10.), 0.)
    ss.alertText1 = "Green Light"
    self.assertEqual(DeviceSP.set_onroad_brightness(state, True, 6., 10., 10.), 10.)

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
    with (patch.object(HudRenderer, "_render"), patch.object(camera, "is_rivian", return_value=True),
          patch.object(hud, "_use_rivian_set_speed", return_value=False), patch.object(camera, "draw_camera_limit") as draw):
      hud._render(camera.rl.Rectangle(0, 0, 464, 240))
      hud._personality_alpha_filter.x = 0.
      hud._render(camera.rl.Rectangle(0, 0, 275, 240))
      draw.assert_not_called()
      rect = camera.rl.Rectangle(0, 0, 464, 240)
      hud._render(rect)
      draw.assert_called_once_with(rect, hud._font_bold, mici=True, rivian_hud=False)

  def test_persistent_max_and_profile_share_top_with_sign(self):
    from openpilot.selfdrive.ui.sunnypilot.mici.onroad import hud_renderer as hud_module
    hud = hud_module.HudRendererSP.__new__(hud_module.HudRendererSP)
    hud.blind_spot_indicators = MagicMock()
    hud._font_bold = hud._font_display = hud._font_semi_bold = MagicMock()
    hud._torque_bar = MagicMock()
    hud._personality = "standard"
    hud._personality_alpha_filter = FirstOrderFilter(0., 0.1, 1 / 60)
    hud._engaged = hud._sp_engaged = True
    hud.set_speed = 120
    hud.v_ego_cluster_seen = False
    hud._set_speed_changed_time = 1.
    hud._show_personality = False
    car_state = SimpleNamespace(vCruiseCluster=120, vEgoCluster=25, cruiseState=SimpleNamespace(enabled=True))
    selfdrive_state = SimpleNamespace(enabled=True, personality="standard", alertType="")
    sm = MagicMock()
    sm.__getitem__.side_effect = {"carState": car_state, "selfdriveState": selfdrive_state}.__getitem__
    cp = SimpleNamespace(brand="rivian", openpilotLongitudinalControl=True)
    state = SimpleNamespace(CP=cp, sm=sm, engaged=True, rivian_manual_steering=False, is_metric=False, received_since_started=lambda _: True)

    with (patch.object(hud_module, "ui_state", state), patch.object(camera, "ui_state", state),
          patch.object(hud_module.HudRenderer, "_draw_model_source"),
          patch("openpilot.selfdrive.ui.mici.onroad.hud_renderer.ui_state", state),
          patch.object(hud_module.rl, "get_time", return_value=20.) as clock,
          patch.object(hud_module, "measure_text_cached", return_value=SimpleNamespace(x=90)),
          patch.object(hud_module, "_draw_text") as text, patch.object(camera, "draw_camera_limit") as sign):
      for width, metric, speed in ((464, False, "75"), (275, True, "120")):
        with self.subTest(width=width):
          hud._can_draw_top_icons = True
          state.is_metric = metric
          selfdrive_state.personality = "standard"
          hud._update_state()
          clock.return_value += 5.
          hud._personality_alpha_filter.x = 0.
          text.reset_mock()
          sign.reset_mock()
          rect = camera.rl.Rectangle(0, 0, width, 240)
          hud._render(rect)
          self.assertEqual([call.args[1] for call in text.call_args_list], [speed, "MAX"])
          sign.assert_called_once_with(rect, hud._font_bold, mici=True)
          self.assertFalse(hud.drawing_top_icons())
          blind_spot_rect = hud.blind_spot_indicators.render.call_args.args[0]
          self.assertEqual(blind_spot_rect.x, 40 if width == 275 else 0)
          self.assertEqual(blind_spot_rect.x + blind_spot_rect.width, width)

          selfdrive_state.personality = "aggressive"
          hud._update_state()
          clock.return_value += 0.1
          text.reset_mock()
          hud._render(rect)
          self.assertEqual([call.args[1] for call in text.call_args_list], [speed, "MAX", "aggressive"])

      selfdrive_state.alertType = "e2eChime/permanent"
      selfdrive_state.alertText1 = "Car Ahead Moved"
      with patch.object(hud, "_draw_e2e_chime") as chime:
        hud._render(rect)
        chime.assert_called_once_with(rect, "Car Ahead Moved")
        chime.reset_mock()
        hud._can_draw_top_icons = False
        hud._render(rect)
        chime.assert_not_called()
      selfdrive_state.alertType = ""

      hud._can_draw_top_icons = False
      text.reset_mock()
      sign.reset_mock()
      hud._render(rect)
      text.assert_not_called()
      sign.assert_not_called()
      with (patch.object(hud_module.HudRenderer, "render_steering_wheel"),
            patch.object(hud_module.rl, "draw_text_ex") as draw):
        hud.render_steering_wheel(camera.rl.Rectangle(0, 0, 72, 240))
        self.assertEqual(draw.call_args.args[1], "MAX 120")

      hud._can_draw_top_icons = True
      for selfdrive_enabled, acc_enabled in ((False, True), (True, False), (False, False)):
        selfdrive_state.enabled, car_state.cruiseState.enabled = selfdrive_enabled, acc_enabled
        hud._update_state()
        clock.return_value += 5.
        text.reset_mock()
        hud._render(rect)
        self.assertFalse(any(call.args[1] == "MAX" for call in text.call_args_list))

      with patch.object(hud_module.HudRenderer, "_draw_set_speed") as base_draw:
        for cp.brand, cp.openpilotLongitudinalControl in (("toyota", True), ("rivian", False)):
          hud._draw_set_speed(rect)
        self.assertEqual(base_draw.call_count, 2)

  def test_stale_and_units(self):
    sm = MagicMock()
    resolver = sm.__getitem__.return_value.speedLimit.resolver
    resolver.speedLimitLast = 50 * CV.MPH_TO_MS
    resolver.speedLimitLastValid = True
    state = SimpleNamespace(sm=sm, is_metric=False, started=True, received_since_started=lambda _: True)
    with (patch.object(camera, "ui_state", state), patch.object(camera, "rl") as rl,
          patch.object(camera, "_draw_memory_bubble") as bubble,
          patch.object(camera, "measure_text_cached", return_value=SimpleNamespace(x=42))):
      rect = SimpleNamespace(x=0, y=0, width=464)
      sm.all_checks.return_value = False
      camera.draw_camera_limit(rect, None)
      rl.draw_rectangle.assert_not_called()
      bubble.assert_not_called()
      sm.all_checks.return_value = True
      resolver.speedLimitLastValid = False
      camera.draw_camera_limit(rect, None)
      rl.draw_rectangle.assert_not_called()
      bubble.assert_not_called()
      resolver.speedLimitLastValid = True

      for mici, width in ((False, 2160), (True, 464), (True, 275)):
        for metric, speed in ((False, "50"), (True, "80")):
          with self.subTest(mici=mici, width=width, metric=metric):
            rect.width = width
            state.is_metric = metric
            resolver.speedLimitValid = True
            rl.reset_mock()
            bubble.reset_mock()
            camera.draw_camera_limit(rect, None, mici=mici)
            bubble.assert_not_called()
            sign_rectangles = rl.draw_rectangle.call_args_list.copy()
            self.assertEqual(sign_rectangles[-1].args[-1], rl.WHITE)
            self.assertEqual([call.args[1] for call in rl.draw_text_ex.call_args_list], ["LIMIT", speed])

            resolver.speedLimitValid = False
            rl.reset_mock()
            camera.draw_camera_limit(rect, None, mici=mici)
            bubble.assert_called_once()
            self.assertEqual(rl.draw_rectangle.call_args_list, sign_rectangles)
            self.assertEqual([call.args[1] for call in rl.draw_text_ex.call_args_list], ["LIMIT", speed])


  def test_remembered_limit_draws_inside_each_viewport(self):
    from openpilot.selfdrive.ui.mici.onroad import confidence_ball

    rl = camera.rl
    sm = MagicMock()
    resolver = sm.__getitem__.return_value.speedLimit.resolver
    resolver.speedLimitLast = 110 / CV.MS_TO_KPH
    resolver.speedLimitLastValid = True
    state = SimpleNamespace(sm=sm, is_metric=True, started=True, received_since_started=lambda _: True)

    rl.init_window(2200, 270, "camera limit")
    try:
      font = rl.get_font_default()
      with patch.object(camera, "ui_state", state):
        # Each viewport has an offset so drawing outside it appears in the capture.
        for mici, width, sign_size, corner, center in (
          (True, 464, (84, 88), (425, 114), (307, 34)),
          (True, 275, (68, 60), (275, 86), (263, 98)),
          (False, 2160, (84, 88), (2121, 122), (2145, 92)),
        ):
          with self.subTest(mici=mici, width=width):
            rect = rl.Rectangle(12, 16, width, 240)
            captures = []
            for live in (True, False):
              resolver.speedLimitValid = live
              with patch.object(rl, "rl_translatef", wraps=rl.rl_translatef) as translate:
                rl.begin_drawing()
                rl.clear_background(rl.WHITE)
                camera.draw_camera_limit(rect, font, mici=mici)
                rl.end_drawing()
                if live:
                  translate.assert_not_called()
                else:
                  translate.assert_called_once_with(*center, 0)
              captures.append(rl.cpu.screen()[::-1, :, :3].copy())

            live_sign, remembered_sign = captures
            bottom_y, right_x = corner[1], corner[0]
            sign_width, sign_height = sign_size
            sign_area = np.s_[bottom_y - sign_height:bottom_y, right_x - sign_width:right_x]
            np.testing.assert_array_equal(live_sign[sign_area], remembered_sign[sign_area])

            ys, xs = np.where(np.any(live_sign != remembered_sign, axis=-1))
            self.assertGreater(xs.size, 0)
            self.assertGreaterEqual(xs.min() - rect.x, 4)
            self.assertGreaterEqual(ys.min() - rect.y, 4)
            self.assertGreaterEqual(rect.x + rect.width - (xs.max() + 1), 4)
            self.assertGreaterEqual(rect.y + rect.height - (ys.max() + 1), 4)
            if mici and width >= camera.MICI_NARROW_WIDTH:
              inset = confidence_ball.STATUS_DOT_RADIUS + confidence_ball.STATUS_DOT_MARGIN
              glow = confidence_ball.STATUS_DOT_RADIUS + max(confidence_ball.SHADOW_QUANTILES) * confidence_ball.SHADOW_SIGMA
              travel = rl.Rectangle(rect.x + rect.width - inset - glow, rect.y + inset + confidence_ball.SHADOW_OFFSET - glow,
                                    2 * glow, rect.height - 2 * inset + 2 * glow)
              bubble_with_clearance = rl.Rectangle(xs.min() - 4, ys.min() - 4, xs.max() - xs.min() + 9, ys.max() - ys.min() + 9)
              self.assertFalse(rl.check_collision_recs(bubble_with_clearance, travel))
    finally:
      rl.close_window()


  def test_confidence_ball_hides_before_navigation_draw(self):
    from openpilot.selfdrive.ui.mici.onroad import confidence_ball

    ball = confidence_ball.ConfidenceBall()
    self.assertEqual(ball._alpha_filter.x, 1.)
    ball.set_hidden(True, immediate=True)
    with patch.object(confidence_ball, "draw_circle_gradient") as draw:
      ball._render(None)
      draw.assert_not_called()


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
