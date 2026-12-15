"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from collections.abc import Callable
from enum import IntEnum

import raylib_nb as rl
from openpilot.selfdrive.ui.sunnypilot.layouts.settings.cruise_sub_layouts.speed_limit_policy import SpeedLimitPolicyLayout
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode as SpeedLimitMode
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import OffsetType as SpeedLimitOffsetType
from openpilot.system.ui.lib.multilang import tr
from openpilot.sunnypilot.selfdrive.controls.lib.personality import SPEED_OFFSET_PERCENT, personality_index
from openpilot.system.ui.sunnypilot.widgets import get_highlighted_description
from openpilot.system.ui.sunnypilot.widgets.list_view import multiple_button_item_sp, option_item_sp, simple_button_item_sp, toggle_item_sp, LineSeparatorSP
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.network import NavButton
from openpilot.system.ui.widgets.scroller_tici import Scroller

SPEED_LIMIT_MODE_BUTTONS = [tr("Off"), tr("Info"), tr("Warning"), tr("Assist")]
SPEED_LIMIT_OFFSET_TYPE_BUTTONS = [tr("None"), tr("Fixed"), tr("%")]
SET_SPEED_CEILING_BUTTONS = [tr("Always"), tr("Highways"), tr("Never")]

SPEED_LIMIT_MODE_DESCRIPTIONS = [
  tr("Off: Disables Speed Limit Assist; no speed-limit cap."),
  tr("Information: Displays the current road's speed limit."),
  tr("Warning: Provides a warning when exceeding the current road's speed limit."),
  tr("Assist: Adjusts the vehicle's cruise speed based on the current road's speed limit when operating the +/- buttons."),
]

SPEED_LIMIT_OFFSET_DESCRIPTIONS = [
  tr("None: No Offset"),
  tr("Fixed: Adds a fixed offset [Speed Limit + Offset]"),
  tr("Percent: Adds a percent offset [Speed Limit + (Offset % Speed Limit)]"),
]


class PanelType(IntEnum):
  SETTINGS = 0
  POLICY = 1


class SpeedLimitSettingsLayout(Widget):
  def __init__(self, back_btn_callback: Callable):
    super().__init__()
    self._current_panel = PanelType.SETTINGS

    self._back_button = NavButton(tr("Back"))
    self._back_button.set_click_callback(back_btn_callback)

    self._policy_layout = SpeedLimitPolicyLayout(lambda: self._set_current_panel(PanelType.SETTINGS))

    items = self._initialize_items()
    self._scroller = Scroller(items, line_separator=False, spacing=0)

  def _initialize_items(self):
    self._speed_limit_mode = multiple_button_item_sp(
      title=lambda: tr("Speed Limit Assist"),
      description=self._get_mode_description,
      buttons=SPEED_LIMIT_MODE_BUTTONS,
      param="SpeedLimitMode",
      button_width=380,
    )

    self._source_button = simple_button_item_sp(
      button_text=lambda: tr("Customize Source"),
      button_width=720,
      callback=lambda: self._set_current_panel(PanelType.POLICY)
    )

    self._speed_limit_offset_type = multiple_button_item_sp(
      title=lambda: tr("Speed Limit Offset"),
      description="",
      buttons=SPEED_LIMIT_OFFSET_TYPE_BUTTONS,
      param="SpeedLimitOffsetType",
      button_width=450,
    )

    self._speed_limit_value_offset = option_item_sp(
      title="",
      param="SpeedLimitValueOffset",
      min_value=-30,
      max_value=30,
      description=self._get_offset_description,
      label_callback=self._get_offset_label,
    )

    self._personality_offset = toggle_item_sp(
      title=lambda: tr("Driving Profile Speed Offset"),
      description=lambda: tr("With percent offsets: Aggressive +15%, Standard +8%, Relaxed 0%. " +
                             "Off uses your configured offset. Existing speed-limit qualification still applies. " +
                             "In every offset mode it also scales speed recovery's catch-up by profile; off, all use full catch-up."),
      param="RivPilotPersonalitySpeedOffset",
    )

    self._loss_chime = toggle_item_sp(
      title=lambda: tr("Speed Limit Data Loss Chime"),
      description=lambda: tr("Play a gentle chime when speed limit data is lost. The holding-speed alert always appears."),
      param="SpeedLimitAssistLossChime",
    )

    self._sign_confirmed_raise = toggle_item_sp(
      title=lambda: tr("Sign-Confirmed Raise"),
      description=lambda: tr("No effect while Set Speed Ceiling is Always. With Highways or Never: " +
                             "Assist may exceed your set speed, up to the limit plus offset, once the map limit and a fresh " +
                             "camera sign read exactly the same value. It holds up to 5 mi (8 km) on the same road while the " +
                             "camera shows no sign. Back to your set speed on a different reading, a camera fault, a limit or " +
                             "road change, Resume or disengagement. Change while parked."),
      param="SpeedLimitSignConfirmedRaise",
    )

    self._set_speed_ceiling = multiple_button_item_sp(
      title=lambda: tr("Set Speed Ceiling"),
      description=lambda: tr("Whether Speed Limit Assist may go above your set speed. Always: never above it (default). " +
                             "Highways: the set speed caps at limits of 65 mph (105 km/h) and above; below that Assist may go " +
                             "to the limit plus offset. Never: limit plus offset, whatever the set speed. With Sign-Confirmed Raise on, " +
                             "going above also needs a sign confirmation: the camera and the map agreed, held up to 5 mi (8 km) " +
                             "while the camera shows no sign. Change while parked."),
      buttons=SET_SPEED_CEILING_BUTTONS,
      param="RivPilotSetSpeedCeiling",
      button_width=380,
    )

    items = [
      self._speed_limit_mode,
      LineSeparatorSP(40),
      self._source_button,
      LineSeparatorSP(40),
      self._speed_limit_offset_type,
      self._speed_limit_value_offset,
      self._personality_offset,
      self._loss_chime,
      self._sign_confirmed_raise,
      self._set_speed_ceiling,
    ]
    return items

  def _set_current_panel(self, panel: PanelType):
    self._current_panel = panel
    if panel == PanelType.POLICY:
      self._policy_layout.show_event()

  @staticmethod
  def _get_mode_description():
    return get_highlighted_description(ui_state.params, "SpeedLimitMode", SPEED_LIMIT_MODE_DESCRIPTIONS)

  @staticmethod
  def _get_offset_description():
    description = get_highlighted_description(ui_state.params, "SpeedLimitOffsetType", SPEED_LIMIT_OFFSET_DESCRIPTIONS)
    if (ui_state.params.get_bool("RivPilotPersonalitySpeedOffset") and
        ui_state.params.get("SpeedLimitOffsetType", return_default=True) == int(SpeedLimitOffsetType.percentage)):
      personality = (ui_state.sm["selfdriveState"].personality if ui_state.sm.seen["selfdriveState"]
                     else ui_state.params.get("LongitudinalPersonality", return_default=True))
      offset = SPEED_OFFSET_PERCENT.get(personality_index(personality), 0)
      description += tr(" Active profile offset: ") + f"+{offset}%"
    return description

  @staticmethod
  def _get_offset_label(value):
    offset_type = int(ui_state.params.get("SpeedLimitOffsetType", return_default=True))
    unit = tr("km/h") if ui_state.is_metric else tr("mph")

    if offset_type == int(SpeedLimitOffsetType.percentage):
      return f"{value}%"
    elif offset_type == int(SpeedLimitOffsetType.fixed):
      return f"{value} {unit}"
    return str(value)

  def _update_state(self):
    super()._update_state()

    speed_limit_mode_param = ui_state.params.get("SpeedLimitMode", return_default=True)
    if ui_state.CP is not None and ui_state.CP_SP is not None:
      brand = ui_state.CP.brand
      has_long = ui_state.has_longitudinal_control
      has_icbm = ui_state.has_icbm

      """
          Speed Limit Assist is available when:
          - has_long or has_icbm, and
          - is not a release branch or not a disallowed brand
      """
      sla_disallow_in_release = brand == "tesla" and ui_state.is_sp_release
      # device-patch sla-rivian: match helpers.py; Rivian can select Assist.
      sla_available = (has_long or has_icbm) and not sla_disallow_in_release

      if not sla_available and speed_limit_mode_param == int(SpeedLimitMode.assist):
        ui_state.params.put("SpeedLimitMode", int(SpeedLimitMode.warning))

    else:
      sla_available = False

    if not sla_available:
      self._speed_limit_mode.action_item.set_enabled_buttons({
        int(SpeedLimitMode.off),
        int(SpeedLimitMode.information),
        int(SpeedLimitMode.warning),
      })
    else:
      self._speed_limit_mode.action_item.set_enabled_buttons(None)

    self._set_speed_ceiling.action_item.set_enabled(ui_state.is_offroad())  # like sunnylink: only while parked
    offset_type = ui_state.params.get("SpeedLimitOffsetType", return_default=True)
    self._speed_limit_value_offset.set_visible(offset_type != int(SpeedLimitOffsetType.off))

  def _render(self, rect):
    if self._current_panel == PanelType.POLICY:
      self._policy_layout.render(rect)
      return

    self._back_button.set_position(self._rect.x, self._rect.y + 20)
    self._back_button.render()

    content_rect = rl.Rectangle(rect.x, rect.y + self._back_button.rect.height + 40, rect.width, rect.height - self._back_button.rect.height - 40)
    self._scroller.render(content_rect)

  def show_event(self):
    self._current_panel = PanelType.SETTINGS
    self._scroller.show_event()
    self._speed_limit_mode.show_description(True)

  def hide_event(self):
    self._current_panel = PanelType.SETTINGS
    self._scroller.hide_event()
