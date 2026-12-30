"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from collections.abc import Callable
import raylib_nb as rl

from opendbc.safety import ALTERNATIVE_EXPERIENCE as AE
from opendbc.sunnypilot.car.tesla.values import MadsScreenButtonType, TeslaFlagsSP
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake, rivian_angle, rivian_staged_stalk_supported
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.network import NavButton
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.system.ui.sunnypilot.widgets.list_view import multiple_button_item_sp, toggle_item_sp

MADS_STEERING_MODE_OPTIONS = [
  (tr("Remain Active"), tr_noop("Remain Active: ALC will remain active when the brake pedal is pressed.")),
  (tr("Pause"), tr_noop("Pause: ALC will pause when the brake pedal is pressed.")),
  (tr("Disengage"), tr_noop("Disengage: ALC will disengage when the brake pedal is pressed.")),
]

MADS_MAIN_CRUISE_BASE_DESC = tr("Note: For vehicles without LFA/LKAS button, disabling this will prevent lateral control engagement.")
MADS_UNIFIED_ENGAGEMENT_MODE_BASE_DESC = "{engage}<br><h4>{note}</h4>".format(
  engage=tr("Engage lateral and longitudinal control with cruise control engagement."),
  note=tr("Note: Once lateral control is engaged via UEM, it will remain engaged until it is manually disabled via the MADS button or car shut off."),
)

STATUS_CHECK_COMPATIBILITY = tr("Start the vehicle to check vehicle compatibility.")
DEFAULT_TO_OFF = tr("This feature defaults to OFF, and does not allow selection due to vehicle limitations.")
DEFAULT_TO_ON = tr("This feature defaults to ON, and does not allow selection due to vehicle limitations.")
STATUS_DISENGAGE_ONLY = tr("This platform only supports Disengage mode due to vehicle limitations.")
STAGED_STALK_DESC = (
  tr("Takes effect on the next drive.")
  + "<br>"
  + tr("Click up once (under 1 second) for steering. Full up turns everything off. Center for 0.75 seconds after canceling.")
  + "<br>"
  + tr("Center for 0.25 seconds before first down, then release to select cruise only.")
  + "<br>"
  + tr("Second down adds steering from about 4.5 mph (2 m/s).")
  + "<br>"
  + tr("With cruise and steering on at a stop, hold second down until the truck starts moving (about 0.5 seconds to request resume).")
  + "<br>"
  + tr("In cruise only below 4.5 mph, second down keeps the hold and alerts once. Use the accelerator to pull away.")
  + "<br>"
  + tr("Gear shifts produce no staged stalk alert.")
)


class MadsSettingsLayout(Widget):
  def __init__(self, back_btn_callback: Callable):
    super().__init__()
    self._back_button = NavButton(tr("Back"))
    self._back_button.set_click_callback(back_btn_callback)
    self._initialize_items()
    self._scroller = Scroller(self.items, line_separator=True, spacing=0)

  def _initialize_items(self):
    self._main_cruise_toggle = toggle_item_sp(
      title=lambda: tr("Toggle with Main Cruise"),
      description=MADS_MAIN_CRUISE_BASE_DESC,
      param="MadsMainCruiseAllowed",
    )
    self._unified_engagement_toggle = toggle_item_sp(
      title=lambda: tr("Unified Engagement Mode (Overridden)") if self._staged_stalk_enabled() else tr("Unified Engagement Mode (UEM)"),
      description=MADS_UNIFIED_ENGAGEMENT_MODE_BASE_DESC,
      param="MadsUnifiedEngagementMode"
    )
    self._staged_stalk_toggle = toggle_item_sp(
      title=lambda: tr("Rivian Staged Stalk Engagement"),
      description=STAGED_STALK_DESC,
      param="RivianStagedStalkEngagement",
    )
    self._steering_mode = multiple_button_item_sp(
      param="MadsSteeringMode",
      title=lambda: tr("Steering Mode on Brake Pedal"),
      description="",
      buttons=[opt[0] for opt in MADS_STEERING_MODE_OPTIONS],
      inline=False,
      button_width=350,
      callback=self._update_steering_mode_description,
    )

    self.items = [
      self._main_cruise_toggle,
      self._unified_engagement_toggle,
      self._staged_stalk_toggle,
      self._steering_mode,
    ]

  def _update_state(self):
    super()._update_state()
    self._update_toggles()

  def _render(self, rect):
    self._back_button.set_position(self._rect.x, self._rect.y + 20)
    self._back_button.render()
    # subtract button
    content_rect = rl.Rectangle(rect.x, rect.y + self._back_button.rect.height + 40, rect.width, rect.height - self._back_button.rect.height - 40)
    self._scroller.render(content_rect)

  def show_event(self):
    self._scroller.show_event()

  @staticmethod
  def _settings_brand() -> str:
    brand = ""
    if ui_state.is_offroad():
      bundle = ui_state.params.get("CarPlatformBundle")
      if isinstance(bundle, dict):
        brand = bundle.get("brand", "")
    if not brand:
      brand = ui_state.CP.brand if ui_state.CP is not None else ""

    return brand

  @staticmethod
  def _mads_limited_settings() -> bool:
    brand = MadsSettingsLayout._settings_brand()
    if brand == "rivian":
      return ui_state.CP is None or not rivian_angle(ui_state.CP)
    elif brand == "tesla":
      if ui_state.CP_SP is None or not ui_state.CP_SP.flags & TeslaFlagsSP.HAS_VEHICLE_BUS:
        return True
      screen_button = int(ui_state.params.get("TeslaMadsScreenButton", return_default=True))
      return screen_button == MadsScreenButtonType.OFF
    return False

  def _update_steering_mode_description(self, button_index: int):
    base_desc = tr("Choose how Automatic Lane Centering (ALC) behaves after the brake pedal is manually pressed in sunnypilot.")
    if ui_state.CP is not None and rivian_angle(ui_state.CP):
      if self._staged_stalk_enabled():
        base_desc = STAGED_STALK_DESC
      else:
        base_desc = tr("Click up once to turn off RivPilot cruise and steering. Leave the stalk centered for 0.75 seconds before tapping up for steering only.")
        base_desc += "<br>" + tr("Another tap restarts the wait. Full up never engages. Press down for cruise without waiting.")
    result = base_desc + "<br><br>"
    for opt in MADS_STEERING_MODE_OPTIONS:
      desc = "<b>" + opt[1] + "</b>" if button_index == MADS_STEERING_MODE_OPTIONS.index(opt) else opt[1]
      result += desc + "<br>"
    self._steering_mode.set_description(result)
    self._steering_mode.show_description(True)

  @staticmethod
  def _staged_stalk_enabled() -> bool:
    cp = ui_state.CP
    if cp is None or not rivian_staged_stalk_supported(cp):
      return False
    if not ui_state.is_offroad():
      return bool(cp.alternativeExperience & AE.RIVIAN_STAGED_STALK)
    return ui_state.params.get_bool("Mads") and ui_state.params.get_bool("RivianStagedStalkEngagement")

  def _update_toggles(self):
    self._update_steering_mode_description(self._steering_mode.action_item.selected_button)
    cp = ui_state.CP
    staged_supported = cp is not None and rivian_staged_stalk_supported(cp)
    self._staged_stalk_toggle.set_visible(staged_supported)
    self._staged_stalk_toggle.action_item.set_enabled(staged_supported and ui_state.is_offroad() and ui_state.params.get_bool("Mads"))
    if self._mads_limited_settings():
      # Rivian restrictions are applied after fingerprinting. A missing CP cannot identify a torque truck.
      if self._settings_brand() == "tesla":
        ui_state.params.remove("MadsMainCruiseAllowed")
        ui_state.params.put_bool("MadsUnifiedEngagementMode", True)
        ui_state.params.put("MadsSteeringMode", MadsSteeringModeOnBrake.DISENGAGE)

      self._main_cruise_toggle.action_item.set_enabled(False)
      self._main_cruise_toggle.action_item.set_state(False)
      self._main_cruise_toggle.set_description("<b>" + DEFAULT_TO_OFF + "</b><br>" + MADS_MAIN_CRUISE_BASE_DESC)

      self._unified_engagement_toggle.action_item.set_enabled(False)
      self._unified_engagement_toggle.action_item.set_state(True)
      self._unified_engagement_toggle.set_description("<b>" + DEFAULT_TO_ON + "</b><br>" + MADS_UNIFIED_ENGAGEMENT_MODE_BASE_DESC)

      self._steering_mode.set_description(STATUS_DISENGAGE_ONLY)
      self._steering_mode.action_item.set_selected_button(MadsSteeringModeOnBrake.DISENGAGE)
      self._steering_mode.action_item.set_enabled_buttons({MadsSteeringModeOnBrake.DISENGAGE})
    else:
      has_main = ui_state.CP is None or not rivian_angle(ui_state.CP)
      self._main_cruise_toggle.action_item.set_enabled(has_main)
      if not has_main:
        self._main_cruise_toggle.action_item.set_state(False)
      self._main_cruise_toggle.set_description(MADS_MAIN_CRUISE_BASE_DESC)

      staged = self._staged_stalk_enabled()
      self._unified_engagement_toggle.action_item.set_enabled(not staged)
      self._unified_engagement_toggle.set_description(tr("Overridden by Rivian Staged Stalk Engagement.") if staged else MADS_UNIFIED_ENGAGEMENT_MODE_BASE_DESC)

      self._steering_mode.action_item.set_enabled(True)
      self._steering_mode.action_item.set_enabled_buttons(None)
