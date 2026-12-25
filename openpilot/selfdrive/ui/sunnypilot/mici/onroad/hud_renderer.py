"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.mici.onroad.hud_renderer import KM_TO_MILE, SET_SPEED_PERSISTENCE, HudRenderer, _draw_text
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.sunnypilot import rivian_camera
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.blind_spot_indicators = BlindSpotIndicators()
    self._sp_engaged: bool = False
    self._manual_since: int | None = None

  @staticmethod
  def _use_rivian_set_speed() -> bool:
    cp = ui_state.CP
    return cp is not None and cp.brand == "rivian" and cp.openpilotLongitudinalControl

  def _show_rivian_set_speed(self) -> bool:
    # The steering-only engagement and a remembered vCruiseCluster can outlast ACC.
    sm = ui_state.sm
    services = ["carState", "selfdriveState"]
    return (self.is_cruise_set and self._engaged and all(ui_state.received_since_started(s) for s in services) and
            sm.all_checks(services) and sm["carState"].cruiseState.enabled)

  def _rivian_set_speed_text(self) -> str:
    return str(round(self.set_speed if ui_state.is_metric else self.set_speed * KM_TO_MILE))

  def _update_state(self) -> None:
    super()._update_state()
    self.blind_spot_indicators.update()

    sp_engaged = ui_state.engaged
    if sp_engaged != self._sp_engaged:
      self._chestnut_fade_time = rl.get_time() if sp_engaged else 0
    self._sp_engaged = sp_engaged

  def drawing_top_icons(self) -> bool:
    # The Rivian layout reserves the left column when navigation is open.
    return not self._use_rivian_set_speed() and super().drawing_top_icons()

  def _draw_set_speed(self, rect: rl.Rectangle) -> None:
    if not self._use_rivian_set_speed():
      super()._draw_set_speed(rect)
      return
    if not self._can_draw_top_icons:
      self._personality_alpha_filter.x = 0.
      return

    compact = rect.width < rivian_camera.MICI_NARROW_WIDTH
    # Keep the speed and profile above the blind-spot indicators. In the nav layout,
    # x < 92 belongs to the driver-monitoring and longitudinal icons.
    x = rect.x + (92 if compact else 17)
    if self._show_rivian_set_speed():
      _draw_text(self._font_display, self._rivian_set_speed_text(), rl.Vector2(x, rect.y + 2), 47 if compact else 68, 1., rect)
      _draw_text(self._font_semi_bold, tr("MAX"), rl.Vector2(x + 2, rect.y + (49 if compact else 67)), 19 if compact else 24, 1., rect)

    show_profile = self._show_personality and 0 < rl.get_time() - self._set_speed_changed_time < SET_SPEED_PERSISTENCE
    alpha = self._personality_alpha_filter.update(show_profile)
    if alpha > 1e-2:
      left = x if compact else rect.x + 166
      right = rect.x + rect.width - (22 if compact else 143)
      text = tr(self._personality)
      font_size = 19 if compact else 35
      width = measure_text_cached(self._font_bold, text, font_size).x
      if width > right - left:
        font_size = max(1, int(font_size * (right - left) / width))
        width = measure_text_cached(self._font_bold, text, font_size).x
      # Leave room for the speed-limit thought bubble and keep the profile steady as the limit changes.
      _draw_text(self._font_bold, text, rl.Vector2((left + right - width) / 2, rect.y + (75 if compact else 35)), font_size, alpha, rect)

  def render_steering_wheel(self, rect: rl.Rectangle) -> None:
    # Cruise and MADS arrive on separate sockets. Confirm a new cruise-only
    # indication with a fresh pair before drawing it, but clear it immediately.
    if not ui_state.rivian_manual_steering:
      self._manual_since = None
    elif self._manual_since is None:
      self._manual_since = ui_state.sm.frame

    if (self._can_draw_top_icons and self._manual_since is not None and
        min(ui_state.sm.recv_frame["selfdriveState"], ui_state.sm.recv_frame["selfdriveStateSP"]) > self._manual_since):
      # Keep the caption with the wheel in both layouts, below the last distance bar.
      super().render_steering_wheel(rl.Rectangle(rect.x, rect.y, rect.width, rect.height - 16))
      text, size = "MANUAL", 14
      width = measure_text_cached(self._font_bold, text, size).x
      x, y = rect.x + (rect.width - width) / 2, rect.y + rect.height - 22
      rl.draw_rectangle_rounded(rl.Rectangle(x - 4, y - 2, width + 8, 21), 0.4, 8, rl.Color(255, 185, 55, 255))
      rl.draw_text_ex(self._font_bold, text, rl.Vector2(x, y), size, 0, rl.BLACK)
      return
    super().render_steering_wheel(rect)
    if self._use_rivian_set_speed() and not self._can_draw_top_icons and self._show_rivian_set_speed():
      # Alerts own the camera viewport. Keep MAX in the gap between the DM and lead icons.
      text = f"{tr('MAX')} {self._rivian_set_speed_text()}"
      size = 13
      width = measure_text_cached(self._font_semi_bold, text, size).x
      rl.draw_text_ex(self._font_semi_bold, text, rl.Vector2(rect.x + (rect.width - width) / 2, rect.y + 64), size, 0, rl.WHITE)

  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(rect)
    rivian_set_speed = self._use_rivian_set_speed()
    blind_spot_rect = rect
    if rivian_set_speed and rect.width < rivian_camera.MICI_NARROW_WIDTH:
      # Move the left blind-spot graphic clear of the wheel and distance bars in the camera column.
      blind_spot_rect = rl.Rectangle(rect.x + 40, rect.y, rect.width - 40, rect.height)
    self.blind_spot_indicators.render(blind_spot_rect)
    if self._can_draw_top_icons and ui_state.received_since_started("selfdriveState"):
      ss = ui_state.sm["selfdriveState"]
      if ss.alertType == "e2eChime/permanent" and ss.alertText1:
        self._draw_e2e_chime(rect, ss.alertText1)

    if self._can_draw_top_icons and rivian_camera.is_rivian():
      if rivian_set_speed:
        rivian_camera.draw_camera_limit(rect, self._font_bold, mici=True)
        return
      if self.is_cruise_set and self.drawing_top_icons() and (self._personality_alpha_filter.x > 1e-2 or rect.width < rivian_camera.MICI_NARROW_WIDTH):
        return
      rivian_camera.draw_camera_limit(rect, self._font_bold, mici=True, rivian_hud=False)

  def _draw_e2e_chime(self, rect: rl.Rectangle, text: str) -> None:
    compact = rect.width < rivian_camera.MICI_NARROW_WIDTH
    left_column = 80 if compact else 0  # Navigation puts the driver and cruise icons in the camera viewport.
    available_width = rect.width - left_column
    center_x = rect.x + left_column + available_width / 2
    size = 30 if compact else 40
    y = rect.y + (103 if compact else 114)
    line_height = size + 6
    pad_x, pad_y = 12, 6
    font = self._font_semi_bold
    lines = [text]
    if compact and measure_text_cached(font, text, size).x + 2 * pad_x > available_width:
      lines = text.rsplit(" ", 1)

    bounds = [measure_text_cached(font, line, size) for line in lines]
    width = max(b.x for b in bounds)
    height = (len(lines) - 1) * line_height + max(b.y for b in bounds)
    badge = rl.Rectangle(center_x - width / 2 - pad_x, y - pad_y, width + 2 * pad_x, height + 2 * pad_y)
    rl.draw_rectangle_rounded(badge, 0.5, 8, rl.Color(0, 0, 0, 210))
    for line, b in zip(lines, bounds, strict=True):
      rl.draw_text_ex(font, line, rl.Vector2(center_x - b.x / 2, y), size, 0, rl.WHITE)
      y += line_height
