"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl
from openpilot.selfdrive.ui.sunnypilot.onroad.camera_limit import camera_limit_speed

from opendbc.car.rivian.values import RivianFlags
from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import Box, SelectionTracker, fit_text, long_control_active, target_line
from openpilot.selfdrive.ui.sunnypilot.onroad.speed_limit_sign import (camera_text, names_limit, plate_white, set_speed_keepout, sign_layout,
                                                                      sign_state)
from openpilot.selfdrive.ui.sunnypilot.mici.onroad.speed_limit_sign import draw_speed_limit_sign
from openpilot.selfdrive.ui.sunnypilot.onroad.sla_target import sla_target_display
from openpilot.common.params import Params
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import (FONT_SIZES, TARGET_MAX_WIDTH, TARGET_MIN_FONT, TARGET_NEUTRAL_COLOR, TARGET_PAD_X,
                                                            TARGET_PILL_COLOR, TARGET_PILL_HEIGHT, HudRenderer)
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.sunnypilot.onroad.lane_centering_indicator import LaneCenteringIndicator
from openpilot.selfdrive.ui.sunnypilot.onroad.lateral_mode import lateral_mode
from openpilot.selfdrive.ui.sunnypilot.onroad.model_speed_button import (ModelSpeedButton, MODEL_OFF_COLOR, MODEL_ACTIVE_COLOR, REFUSED_COLOR,
                                                                        REFUSED_LABEL, model_has_speed, model_map_warning, model_map_unknown, UNKNOWN_MAP_LABEL)
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import MousePos
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached

# tap target over the MAX box in the top-left corner (the box is about 162 px wide and ends near 145 px down)
MAX_TAP_WIDTH = 162
MAX_TAP_HEIGHT = 150
# the camera's CAM text when the sign is not drawn: in the line's row under the set speed, after the line when it fits
CAMERA_TEXT_GAP = 6
CAMERA_TEXT_MARGIN = 8
# a tap switches Use Legacy (Chill) Speed Control only once the MAX box has been on screen this long, so a quick
# double tap on a hidden box (or a tap just after the switch) only shows it
SWITCH_AFTER_SHOWN_S = 0.5
MAX_SHOWING_ALPHA = 0.5


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.blind_spot_indicators = BlindSpotIndicators()
    self.lane_centering_indicator = LaneCenteringIndicator(compact=True)
    # comma 4 angle/torque tap toggle on the wheel icon (backend is device-agnostic; this is the trigger)
    self._params = Params()
    self._angle_tap_armed = False
    self._angle_tap_consumed = False
    self._sp_engaged: bool = False
    # comma 4 Use Legacy (Chill) Speed Control switch on the MAX box: first tap shows the box, a second tap switches
    self.model_speed_button = ModelSpeedButton()
    self._max_tap_armed = False
    self._max_was_showing = False
    self._hud_tap_consumed = False
    self._selection = SelectionTracker()
    # the speed-limit sign in the top right: what it shows (from the line and the camera), and where, this frame
    self._sign_state = None
    self._sign_layout = None
    self._sign_drawn = False  # this frame: the sign was drawn, so the line under the set speed leaves it the limit
    self._line_right = None  # this frame: the right edge of the line drawn under the set speed, if any

  def _log_hud_exception(self, context: str) -> None:
    try:
      from openpilot.sunnypilot.exception_guard import log_exception
      log_exception(self, context)
    except Exception:
      pass  # Rendering must continue even if the logger cannot be imported.

  def _update_state(self) -> None:
    super()._update_state()
    self.blind_spot_indicators.update()
    self.lane_centering_indicator.update()
    lateral_mode.update()
    self.wheel_tint = lateral_mode.wheel_tint
    self.model_speed_button.refresh()
    self.set_speed_tint = MODEL_OFF_COLOR if self.model_speed_button.visible() and not self.model_speed_button.model_on else None
    # RivPilot combined speed control: amber set speed, and the box stays on screen, while the model has the speed;
    # red and NO MAP while the model asked to slow or stop and the map gate refused it (the driver makes any real stop)
    received = ui_state.received_since_started("longitudinalPlanSP")
    combined_visible = self.set_speed_tint is None and self.model_speed_button.visible()
    self.set_speed_label = None
    if combined_visible and model_map_warning(ui_state.sm, received, self._engaged):
      self.set_speed_tint = REFUSED_COLOR
      self.set_speed_label = REFUSED_LABEL
      self._set_speed_changed_time = rl.get_time()
    elif combined_visible and model_map_unknown(ui_state.sm, received, self._engaged):
      self.set_speed_tint = MODEL_ACTIVE_COLOR
      self.set_speed_label = UNKNOWN_MAP_LABEL
      self._set_speed_changed_time = rl.get_time()
    elif combined_visible and model_has_speed(ui_state.sm, received, self._engaged):
      self.set_speed_tint = MODEL_ACTIVE_COLOR
      self._set_speed_changed_time = rl.get_time()

    # The big number stays the driver's own selection (the base reads carState.vCruiseCluster). The planner's effective
    # target goes on its own line when it is at least 1 mph off (a curve, map or other cap), an Assist target at any
    # distance (named by its qualified limit: a cap, a held cap or a sign raise), and a fresh limit whose target is the
    # selection in a neutral colour; the box stays up for as long as that, or an Assist ceiling, applies.
    # Only while openpilot is actually commanding longitudinal (not preEnabled, not after an ACC cancel), and never from a
    # planner frame older than the last selection change. The UI must never raise onroad: any failure shows no line.
    try:
      sm = ui_state.sm
      log_ns = getattr(sm, 'logMonoTime', None) or {}
      self._selection.update(self.set_speed, log_ns.get('carState', 0))
      line = target_line(sm, received, long_control_active(sm, ui_state.received_since_started("carState"),
                                                           ui_state.received_since_started("carControl"),
                                                           ui_state.received_since_started("selfdriveState")),
                         self.set_speed, ui_state.is_metric, self._selection.settled(log_ns.get('longitudinalPlanSP', 0)))
    except Exception:
      self._log_hud_exception("HUD target line failed")
      line = None
    self.set_speed_target = line
    try:
      camera = camera_limit_speed(ui_state.sm, ui_state.received_since_started("carStateSP"))
      self._sign_state = sign_state(line, camera, ui_state.is_metric)
    except Exception:
      self._log_hud_exception("HUD speed sign state failed")
      self._sign_state = None
    try:
      assist_applies = sla_target_display(ui_state.sm, received, self._engaged, ui_state.is_metric) is not None
    except Exception:
      self._log_hud_exception("HUD Assist display failed")
      assist_applies = False
    # holds the box up without touching the set-speed-changed time, which only a real selection change (or a tap) moves:
    # the MAX-box tap waits half a second after that, and a held box must still switch on a tap
    if line is not None or assist_applies:
      self._set_speed_held_time = rl.get_time()

    sp_engaged = ui_state.engaged
    if sp_engaged != self._sp_engaged:
      self._chestnut_fade_time = rl.get_time() if sp_engaged else 0
    self._sp_engaged = sp_engaged

  def _render(self, rect: rl.Rectangle) -> None:
    # The sign goes first: the line under the set speed leaves it a limit only when it was really drawn this frame. Like
    # the camera chip before it, it hides while any alert shows (the compact set speed keeps its limit text). The UI must
    # never raise onroad: a sign that cannot be laid out or drawn leaves the limit to the line and the camera to CAM text.
    self._sign_layout, self._sign_drawn, self._line_right = None, False, None
    shown = self._can_draw_top_icons and self._sign_state is not None
    if shown:
      try:
        self._sign_layout = self._layout_sign(rect)
        if self._sign_layout is not None:
          draw_speed_limit_sign(self._sign_state, self._sign_layout, plate_white(ui_state.light_sensor),
                                (self._font_bold, self._font_display, self._font_semi_bold))
          self._sign_drawn = True
      except Exception:
        self._log_hud_exception("HUD speed sign drawing failed")
        self._sign_drawn = False
    super()._render(rect)
    if shown and not self._sign_drawn:
      try:
        self._draw_camera_text(rect)
      except Exception:
        self._log_hud_exception("HUD camera text drawing failed")
    self.blind_spot_indicators.render(rect)
    self.lane_centering_indicator.render(rect)

  def _layout_sign(self, rect: rl.Rectangle):
    view = Box(rect.x, rect.y, rect.width, rect.height)
    number = measure_text_cached(self._font_display, self._set_speed_text_and_colors(1.0)[0], FONT_SIZES.set_speed).x if self.is_cruise_set else 0.
    keepout = set_speed_keepout(view, number, MAX_TAP_WIDTH, MAX_TAP_HEIGHT)
    return sign_layout(view, keepout, self._sign_state, lambda text, size: measure_text_cached(self._font_semi_bold, text, size).x)

  def _draw_target(self, x: float, y: float, alpha: float) -> None:
    # the sign carries a line that names a limit; CURVE, MAP, TARGET and unnamed lines stay under the set speed
    if self._sign_drawn and names_limit(self.set_speed_target):
      return
    super()._draw_target(x, y, alpha)
    if self.set_speed_target is not None:
      self._line_right = x + self._pill_width(self.set_speed_target.text)

  def _pill_width(self, text: str) -> float:
    # as the base draws the line: shrunk to fit its pill, and padded
    def measure(t: str, s: int) -> float:
      return measure_text_cached(self._font_semi_bold, t, s).x
    fitted, size = fit_text(measure, text, FONT_SIZES.target, TARGET_MIN_FONT, TARGET_MAX_WIDTH - 2 * TARGET_PAD_X)
    return measure(fitted, size) + 2 * TARGET_PAD_X

  def _camera_text_origin(self, rect: rl.Rectangle, width: float) -> tuple[float, float] | None:
    """Where the CAM text goes: in the line's place under the set speed; with a line, beside it when both fit, else
    beside the MAX label above it. Under the line would meet the steering wheel at the bottom left (it is there when the
    navigation panel is open), so when neither fits there is no CAM text (None)."""
    x, y = rect.x + 17, rect.y + 150
    if self._line_right is None:
      return x, y
    right = rect.x + rect.width - CAMERA_TEXT_MARGIN
    if self._line_right + CAMERA_TEXT_GAP + width <= right:
      return self._line_right + CAMERA_TEXT_GAP, y
    label = self.set_speed_label if self.set_speed_label is not None else tr("MAX")
    label_right = rect.x + 25 + measure_text_cached(self._font_semi_bold, label, FONT_SIZES.max_speed).x
    if label_right + 2 * CAMERA_TEXT_GAP + width <= right:
      return label_right + 2 * CAMERA_TEXT_GAP, y - TARGET_PILL_HEIGHT - CAMERA_TEXT_GAP
    return None

  def _draw_camera_text(self, rect: rl.Rectangle) -> None:
    """The camera's reading when the sign is not drawn, in the line's style and a neutral colour, as the chip showed it."""
    text = camera_text(self._sign_state)
    if text is None:
      return
    size = measure_text_cached(self._font_semi_bold, text, FONT_SIZES.target)
    width = size.x + 2 * TARGET_PAD_X
    origin = self._camera_text_origin(rect, width)
    if origin is None:
      return
    x, y = origin
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, width, TARGET_PILL_HEIGHT), 0.5, 8, TARGET_PILL_COLOR)
    rl.draw_text_ex(self._font_semi_bold, text, rl.Vector2(x + TARGET_PAD_X, y + (TARGET_PILL_HEIGHT - size.y) / 2), FONT_SIZES.target, 0,
                    TARGET_NEUTRAL_COLOR)

  def _torque_toggle_ctx(self) -> bool:
    # C4 wheel is display-only for Experimental (no shared ExpButton), so unlike the big-UI path
    # the tap is NOT gated on Experimental mode. Allow whenever: angle-harness Rivian, master
    # switch on, and MADS actively steering.
    cp = ui_state.CP
    if cp is None or cp.brand != "rivian" or not (cp.flags & RivianFlags.ANGLE_HARNESS):
      return False
    if not self._params.get_bool("RivianEnableAngleSteering"):
      return False
    sm = ui_state.sm
    return ui_state.received_since_started("carControl") and sm["carControl"].latActive

  def _max_tap_rect(self) -> rl.Rectangle:
    return rl.Rectangle(self._rect.x, self._rect.y, MAX_TAP_WIDTH, MAX_TAP_HEIGHT)

  def _max_tap_ctx(self) -> bool:
    # only where the MAX box can be drawn: openpilot speed control, cruise set, engaged and no alert covering it
    return self.model_speed_button.visible() and self.is_cruise_set and self._engaged and self._can_draw_top_icons

  def _max_showing(self) -> bool:
    # the drawn alpha, which upstream also fades out while disengaged
    return (self._set_speed_alpha > MAX_SHOWING_ALPHA and
            rl.get_time() - self._set_speed_changed_time >= SWITCH_AFTER_SHOWN_S)

  def _handle_mouse_press(self, mouse_pos: MousePos) -> None:
    # arm a wheel tap only if the press lands on the wheel and the toggle is currently allowed
    self._angle_tap_armed = (self._wheel_hit_rect is not None and
                             rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), self._wheel_hit_rect) and
                             self._torque_toggle_ctx())
    # the wheel wins where the two targets touch
    self._max_tap_armed = (not self._angle_tap_armed and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), self._max_tap_rect()) and
                           self._max_tap_ctx())
    # judged at the press, so the switch needs the box to have been on screen when the driver touched it
    self._max_was_showing = self._max_tap_armed and self._max_showing()

  def _handle_mouse_release(self, mouse_pos: MousePos) -> None:
    # a genuine tap = press + release both on the same target; act and consume the tap so the road view does not
    # also navigate to the home screen (checked via angle_tap_consumed() and hud_tap_consumed()).
    if self._angle_tap_armed and self._wheel_hit_rect is not None and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), self._wheel_hit_rect):
      self._params.put_bool("RivianForceTorqueSteerReq", not self._params.get_bool("RivianForceTorqueSteerReq"))
      self._angle_tap_consumed = True
    elif self._max_tap_armed and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), self._max_tap_rect()):
      # first tap shows the box; a tap while it is showing switches the model (if fast enough etc).
      # Either way the box shows for its usual 2.5 s, in the new colour after a switch.
      if self._max_was_showing:
        self.model_speed_button.toggle()
        # the amber model tint, if any, comes back from the planner on the next frame
        self.set_speed_tint = MODEL_OFF_COLOR if not self.model_speed_button.model_on else None
      self._set_speed_changed_time = rl.get_time()
      self._hud_tap_consumed = True
    self._angle_tap_armed = False
    self._max_tap_armed = False
    self._max_was_showing = False

  def angle_tap_consumed(self) -> bool:
    consumed, self._angle_tap_consumed = self._angle_tap_consumed, False
    return consumed

  def hud_tap_consumed(self) -> bool:
    consumed, self._hud_tap_consumed = self._hud_tap_consumed, False
    return consumed
