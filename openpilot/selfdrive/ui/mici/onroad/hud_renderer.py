import math
import raylib_nb as rl
from dataclasses import dataclass
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.mici.onroad import DIMMED_ICON_ALPHA, glow_highlight_texture
from openpilot.selfdrive.ui.mici.onroad.status import StatusFade, lerp_color
from openpilot.selfdrive.ui.mici.onroad.torque_bar import TorqueBar
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus, ChestnutState
from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import (Box, SetSpeedFade, SetSpeedLayout, TargetLine, compact_boxes,
                                                                       fit_text, set_speed_layout, torque_bar_envelope)
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget
from openpilot.common.filter_simple import FirstOrderFilter


# Constants
SET_SPEED_NA = 255
KM_TO_MILE = 0.621371
CRUISE_DISABLED_CHAR = '–'

SET_SPEED_PERSISTENCE = 2.5  # seconds
WHEEL_SIZE = 52
WHEEL_WHITE = rl.Color(255, 255, 255, 255)
WHEEL_GREEN = rl.Color(0, 255, 64, 255)
WHEEL_ORANGE = rl.Color(255, 115, 0, 255)
# the planner's effective target, on its own line under the set speed: yellow on a dark pill, unlike the white camera sign
TARGET_COLOR = rl.Color(255, 214, 10, 255)
# a qualified limit that is not lowering the speed (its offset target at or above the set speed): shown, but not yellow
TARGET_NEUTRAL_COLOR = rl.Color(255, 255, 255, 178)
TARGET_PILL_COLOR = rl.Color(0, 0, 0, 170)
TARGET_PAD_X = 8
TARGET_MAX_WIDTH = 180  # the full-size pill at x + 17 ends clear of the camera sign at x + 205
TARGET_MIN_FONT = 16
TARGET_PILL_HEIGHT = 28
COMPACT_PAD = 4
COMPACT_MIN_FONT = 11


@dataclass(frozen=True)
class FontSizes:
  current_speed: int = 176
  speed_unit: int = 66
  max_speed: int = 36
  set_speed: int = 112
  set_speed_compact: int = 44
  compact_line: int = 16
  target: int = 22


@dataclass(frozen=True)
class Colors:
  WHITE = rl.WHITE
  WHITE_TRANSLUCENT = rl.Color(255, 255, 255, 200)


FONT_SIZES = FontSizes()
COLORS = Colors()


class HudRenderer(Widget):
  def __init__(self):
    super().__init__()
    """Initialize the HUD renderer."""
    self.is_cruise_set: bool = False
    self.is_cruise_available: bool = True
    self.set_speed: float = SET_SPEED_NA
    self._set_speed_changed_time: float = 0  # the driver's last real set-speed change (the MAX-box tap waits on it)
    self._set_speed_held_time: float = float('-inf')  # last frame something (a target line, an Assist cap) held the box up
    self.speed: float = 0.0
    self.v_ego_cluster_seen: bool = False
    self._engaged: bool = False
    self._chestnut_fade_time: float = 0

    self._can_draw_top_icons = True
    self._show_wheel_critical = False

    self._font_bold: rl.Font = gui_app.font(FontWeight.BOLD)
    self._font_medium: rl.Font = gui_app.font(FontWeight.MEDIUM)
    self._font_semi_bold: rl.Font = gui_app.font(FontWeight.SEMI_BOLD)
    self._font_display: rl.Font = gui_app.font(FontWeight.DISPLAY)

    self._torque_bar = TorqueBar()

    self._txt_wheel: rl.Texture = gui_app.texture('icons_mici/wheel.png', WHEEL_SIZE, WHEEL_SIZE)
    self._txt_wheel_highlight = glow_highlight_texture('icons_mici/wheel.png', WHEEL_SIZE)
    self._txt_chestnut: rl.Texture = gui_app.texture('icons_mici/chestnut.png', 48, 36)
    self._txt_chestnut_green: rl.Texture = gui_app.texture('icons_mici/chestnut_green.png', 48, 36)
    self._txt_chestnut_orange: rl.Texture = gui_app.texture('icons_mici/chestnut_orange.png', 61, 36)
    self._chestnut_icon: rl.Texture | None = None
    self._status = StatusFade(0.1)
    self._wheel_critical_filter = FirstOrderFilter(0, 0.1, 1 / gui_app.target_fps)
    self._wheel_angle_filter = FirstOrderFilter(0, 0.1, 1 / gui_app.target_fps)
    self.wheel_tint: rl.Color | None = None  # optional RGB tint for the non-critical wheel
    self._wheel_hit_rect: rl.Rectangle | None = None  # padded tap target, set while drawing the wheel
    self.set_speed_tint: rl.Color | None = None  # optional RGB tint for the set speed number
    self.set_speed_label: str | None = None  # optional text in place of MAX under the set speed
    self.set_speed_target: TargetLine | None = None  # optional line under the box: the planner's effective target, when it differs
    self._set_speed_layout = SetSpeedLayout.FULL

    self._set_speed_alpha_filter = FirstOrderFilter(0.0, 0.1, 1 / gui_app.target_fps)
    self._set_speed_fade = SetSpeedFade(self._set_speed_alpha_filter)
    self._set_speed_alpha = 0.0
    self._chestnut_alpha_filter = FirstOrderFilter(0.0, 0.1, 1 / gui_app.target_fps)

  def set_wheel_critical_icon(self, critical: bool):
    """Set the wheel icon to critical or normal state."""
    self._show_wheel_critical = critical

  def angle_tap_consumed(self) -> bool:
    # Generic hook: did a wheel tap get consumed this frame (so the road view should not also
    # navigate home)? Base has no tap handling; the sunnypilot mici hud overrides this.
    return False

  def set_torque_bar_hidden(self, hidden: bool):
    self._torque_bar.set_hidden(hidden)

  def hud_tap_consumed(self) -> bool:
    # Generic hook: did a tap on a HUD element (the MAX box) get consumed this frame, so the road view
    # should not also navigate home? Base has no tap handling; the sunnypilot mici hud overrides this.
    return False

  def set_can_draw_top_icons(self, can_draw_top_icons: bool):
    """Set whether to draw the top part of the HUD."""
    self._can_draw_top_icons = can_draw_top_icons

  def set_alert_size(self, alert_size: int | None) -> None:
    """The size of the alert on screen, or None: the set speed stays up, compact, under a small one."""
    self._set_speed_layout = set_speed_layout(alert_size)

  def drawing_top_icons(self) -> bool:
    # whether we're drawing any top icons currently
    return bool(self._set_speed_alpha > 1e-2)

  def _update_state(self) -> None:
    """Update HUD state based on car state and controls state."""
    sm = ui_state.sm
    if not ui_state.received_since_started("carState"):
      self.is_cruise_set = False
      self.set_speed = SET_SPEED_NA
      self.speed = 0.0
      return

    car_state = sm['carState']

    set_speed = car_state.vCruiseCluster
    engaged = sm['selfdriveState'].enabled
    if (set_speed != self.set_speed and engaged) or (engaged and not self._engaged):
      self._set_speed_changed_time = rl.get_time()
    if engaged != self._engaged:
      self._chestnut_fade_time = rl.get_time() if engaged else 0
    self._engaged = engaged
    self.set_speed = set_speed
    self.is_cruise_set = 0 < self.set_speed < SET_SPEED_NA
    self.is_cruise_available = self.set_speed != -1

    v_ego_cluster = car_state.vEgoCluster
    self.v_ego_cluster_seen = self.v_ego_cluster_seen or v_ego_cluster != 0.0
    v_ego = v_ego_cluster if self.v_ego_cluster_seen else car_state.vEgo
    speed_conversion = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
    self.speed = max(0.0, v_ego * speed_conversion)

  def _render(self, rect: rl.Rectangle) -> None:
    """Render HUD elements to the screen."""

    self._torque_bar.render(rect)

    if self.is_cruise_set:
      self._draw_set_speed(rect)

    self._draw_model_source(rect)

  def render_steering_wheel(self, rect: rl.Rectangle) -> None:
    """Draw the steering wheel centered at the bottom of rect, after render() has updated state."""
    self._draw_steering_wheel(rect)

  def _draw_model_source(self, rect: rl.Rectangle) -> None:
    loading = ui_state.chestnut_state == ChestnutState.LOADING
    if loading:
      icon = self._txt_chestnut
      opacity = 0.35 + 0.65 * (0.5 - 0.5 * math.cos(rl.get_time() * 6.0))
    elif ui_state.chestnut_state in (ChestnutState.UNCOMPILED, ChestnutState.FAILED):
      icon = self._txt_chestnut_orange
      opacity = 1.0
    elif ui_state.chestnut_state == ChestnutState.ACTIVE:
      icon = self._txt_chestnut_green
      opacity = 1.0
    else:
      return

    if icon is not self._chestnut_icon:
      self._chestnut_fade_time = rl.get_time()
      self._chestnut_icon = icon
    visible = loading or rl.get_time() - self._chestnut_fade_time < SET_SPEED_PERSISTENCE
    alpha = self._chestnut_alpha_filter.update(visible)
    if alpha < 1e-2:
      return

    pos = rl.Vector2(rect.x + 14, rect.y + rect.height - 10 - icon.height)
    rl.draw_texture_ex(icon, pos, 0.0, 1.0, rl.Color(255, 255, 255, int(255 * opacity * alpha)))

  def _draw_steering_wheel(self, rect: rl.Rectangle) -> None:
    engaged = self._status.weight(UIStatus.ENGAGED) + self._status.weight(UIStatus.LAT_ONLY)
    critical = self._wheel_critical_filter.update(self._show_wheel_critical) * engaged
    status_color = self._status.color({UIStatus.ENGAGED: self.wheel_tint or WHEEL_GREEN, UIStatus.OVERRIDE: WHEEL_WHITE, UIStatus.DISENGAGED: WHEEL_WHITE})
    wheel_color = lerp_color(status_color, WHEEL_ORANGE, critical)
    wheel_txt = self._txt_wheel

    # pos
    pos_x = int(rect.x + rect.width / 2)
    pos_y = int(rect.y + rect.height - 10 - wheel_txt.height / 2)
    # ease between the live angle and rest on ignition changes; carState keeps its last angle once stopped
    rotation = -ui_state.sm['carState'].steeringAngleDeg * self._wheel_angle_filter.update(ui_state.started and ui_state.received_since_started('carState'))

    # padded tap target around the (center-anchored) wheel, for the sunnypilot angle/torque toggle
    tap_pad = 25
    self._wheel_hit_rect = rl.Rectangle(pos_x - wheel_txt.width / 2 - tap_pad, pos_y - wheel_txt.height / 2 - tap_pad,
                                        wheel_txt.width + 2 * tap_pad, wheel_txt.height + 2 * tap_pad)

    alpha = 255 * (1 - (1 - DIMMED_ICON_ALPHA) * self._status.weight(UIStatus.DISENGAGED))
    rl.draw_texture_pro(wheel_txt, rl.Rectangle(0, 0, wheel_txt.width, wheel_txt.height),
                        rl.Rectangle(pos_x, pos_y, wheel_txt.width, wheel_txt.height),
                        rl.Vector2(wheel_txt.width / 2, wheel_txt.height / 2), rotation, rl.Color(wheel_color.r, wheel_color.g, wheel_color.b, int(alpha)))
    rl.draw_texture_pro(self._txt_wheel_highlight, rl.Rectangle(0, 0, wheel_txt.width, wheel_txt.height),
                        rl.Rectangle(pos_x, pos_y, wheel_txt.width, wheel_txt.height),
                        rl.Vector2(wheel_txt.width / 2, wheel_txt.height / 2), rotation, rl.Color(255, 255, 255, int(alpha * engaged)))

  def _draw_set_speed(self, rect: rl.Rectangle) -> None:
    """Draw the MAX speed indicator box."""
    # a mid or full alert takes the box off at once; a change of layout fades it in again rather than moving it on screen
    now = rl.get_time()
    showing = 0 < now - self._set_speed_changed_time < SET_SPEED_PERSISTENCE or now - self._set_speed_held_time < SET_SPEED_PERSISTENCE
    alpha = self._set_speed_fade.update(showing, self._set_speed_layout)
    alpha = self._set_speed_alpha = alpha * (1 - self._status.weight(UIStatus.DISENGAGED))
    if alpha < 1e-2:
      return
    if self._set_speed_layout is SetSpeedLayout.COMPACT:
      self._draw_set_speed_compact(rect, alpha)
      return

    x = rect.x
    y = rect.y

    # draw drop shadow
    circle_radius = 162 // 2
    rl.draw_circle_gradient(rl.Vector2(x + circle_radius, y + circle_radius), circle_radius,
                            rl.Color(0, 0, 0, int(255 / 2 * alpha)), rl.BLANK)

    set_speed_text, set_speed_color, max_color = self._set_speed_text_and_colors(alpha)
    rl.draw_text_ex(
      self._font_display,
      set_speed_text,
      rl.Vector2(x + 13 + 4, y + 3 - 8 - 3 + 4),
      FONT_SIZES.set_speed,
      0,
      set_speed_color,
    )

    max_text = self.set_speed_label if self.set_speed_label is not None else tr("MAX")
    rl.draw_text_ex(
      self._font_semi_bold,
      max_text,
      rl.Vector2(x + 25, y + FONT_SIZES.set_speed - 7 + 4),
      FONT_SIZES.max_speed,
      0,
      max_color,
    )
    self._draw_target(x + 17, y + 150, alpha)

  def _set_speed_text_and_colors(self, alpha: float) -> tuple[str, rl.Color, rl.Color]:
    # rl.WHITE is a plain tuple, not a Color, so the default is spelled out
    r, g, b = (self.set_speed_tint.r, self.set_speed_tint.g, self.set_speed_tint.b) if self.set_speed_tint is not None else (255, 255, 255)
    set_speed = self.set_speed * (KM_TO_MILE if self.is_cruise_set and not ui_state.is_metric else 1)
    text = CRUISE_DISABLED_CHAR if not self.is_cruise_set else str(round(set_speed))
    return text, rl.Color(r, g, b, int(255 * 0.9 * alpha)), rl.Color(255, 255, 255, int(255 * 0.9 * alpha))

  def _draw_set_speed_compact(self, rect: rl.Rectangle, alpha: float) -> None:
    """Below a small alert's text: a column in the bottom left, left of the torque bar at its largest. The set speed,
    then the target pill (kind over value) or the MAX label, each shrunk to fit the column."""
    text, set_speed_color, max_color = self._set_speed_text_and_colors(alpha)
    view = Box(rect.x, rect.y, rect.width, rect.height)
    number, below = compact_boxes(view, torque_bar_envelope(view))
    if number.w <= 0:
      return
    text, size = self._fit(self._font_display, text, FONT_SIZES.set_speed_compact, number.w)
    rl.draw_text_ex(self._font_display, text, rl.Vector2(number.x, number.y), size, 0, set_speed_color)

    target = self.set_speed_target
    if target is None:
      label = self.set_speed_label if self.set_speed_label is not None else tr("MAX")
      label, size = self._fit(self._font_semi_bold, label, FONT_SIZES.compact_line, below.w)
      rl.draw_text_ex(self._font_semi_bold, label, rl.Vector2(number.x, below.y), size, 0, max_color)
      return
    inner = below.w - 2 * COMPACT_PAD
    size = min(self._fit(self._font_semi_bold, line, FONT_SIZES.compact_line, inner)[1] for line in (target.kind, target.value_text))
    lines = [self._fit(self._font_semi_bold, line, size, inner)[0] for line in (target.kind, target.value_text)]
    pill = rl.Color(TARGET_PILL_COLOR.r, TARGET_PILL_COLOR.g, TARGET_PILL_COLOR.b, int(TARGET_PILL_COLOR.a * alpha))
    rl.draw_rectangle_rounded(rl.Rectangle(below.x, below.y, below.w, below.h), 0.3, 8, pill)
    color = self._target_color(target, alpha)
    line_h = below.h / 2
    for i, line in enumerate(lines):
      line_size = measure_text_cached(self._font_semi_bold, line, size)
      rl.draw_text_ex(self._font_semi_bold, line, rl.Vector2(below.x + COMPACT_PAD, below.y + i * line_h + (line_h - line_size.y) / 2),
                      size, 0, color)

  @staticmethod
  def _fit(font: rl.Font, text: str, size: int, width: float) -> tuple[str, int]:
    # shrink to fit, and at the smallest size cut the text short, so nothing ever leaves the column
    return fit_text(lambda t, s: measure_text_cached(font, t, s).x, text, size, COMPACT_MIN_FONT, width)

  @staticmethod
  def _target_color(target: TargetLine, alpha: float) -> rl.Color:
    # yellow while the target applies (a cap or raise at least 1 mph off the set speed), neutral for a limit that is not
    base = TARGET_COLOR if target.applies else TARGET_NEUTRAL_COLOR
    return rl.Color(base.r, base.g, base.b, int(base.a * alpha))

  def _draw_target(self, x: float, y: float, alpha: float) -> None:
    if self.set_speed_target is None:
      return
    text, font_size = fit_text(lambda t, s: measure_text_cached(self._font_semi_bold, t, s).x, self.set_speed_target.text,
                               FONT_SIZES.target, TARGET_MIN_FONT, TARGET_MAX_WIDTH - 2 * TARGET_PAD_X)
    size = measure_text_cached(self._font_semi_bold, text, font_size)
    pill = rl.Color(TARGET_PILL_COLOR.r, TARGET_PILL_COLOR.g, TARGET_PILL_COLOR.b, int(TARGET_PILL_COLOR.a * alpha))
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, size.x + 2 * TARGET_PAD_X, TARGET_PILL_HEIGHT), 0.5, 8, pill)
    rl.draw_text_ex(self._font_semi_bold, text, rl.Vector2(x + TARGET_PAD_X, y + (TARGET_PILL_HEIGHT - size.y) / 2),
                    font_size, 0, self._target_color(self.set_speed_target, alpha))

  def _draw_current_speed(self, rect: rl.Rectangle) -> None:
    """Draw the current vehicle speed and unit."""
    speed_text = str(round(self.speed))
    speed_text_size = measure_text_cached(self._font_bold, speed_text, FONT_SIZES.current_speed)
    speed_pos = rl.Vector2(rect.x + rect.width / 2 - speed_text_size.x / 2, 180 - speed_text_size.y / 2)
    rl.draw_text_ex(self._font_bold, speed_text, speed_pos, FONT_SIZES.current_speed, 0, COLORS.WHITE)

    unit_text = tr("km/h") if ui_state.is_metric else tr("mph")
    unit_text_size = measure_text_cached(self._font_medium, unit_text, FONT_SIZES.speed_unit)
    unit_pos = rl.Vector2(rect.x + rect.width / 2 - unit_text_size.x / 2, 290 - unit_text_size.y / 2)
    rl.draw_text_ex(self._font_medium, unit_text, unit_pos, FONT_SIZES.speed_unit, 0, COLORS.WHITE_TRANSLUCENT)
