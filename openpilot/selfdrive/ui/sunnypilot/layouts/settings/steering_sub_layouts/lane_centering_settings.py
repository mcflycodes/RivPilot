"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from collections.abc import Callable
import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot import lane_correction
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.sunnypilot.widgets.list_view import option_item_sp, toggle_item_sp, LineSeparatorSP
from openpilot.system.ui.widgets.network import NavButton
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.system.ui.widgets import Widget


def lane_centering_offset_label(value: int) -> str:
  # Stored in the openpilot frame where positive is to the right, but say so in words
  if value == 0:
    return tr("centered")
  side = tr("right") if value > 0 else tr("left")
  amount = f"{abs(value)} cm" if ui_state.is_metric else f"{abs(value) / 2.54:.1f} in"
  return f"{amount} {side}"


def centering_strength_label(value: int) -> str:
  if value == 60:
    return tr("60% (default)")
  if value == 0:
    return tr("off")
  return f"{value}%"


def deadband_label(value: int) -> str:
  if value == 0:
    return tr("off, always correcting")
  amount = f"{value} cm" if ui_state.is_metric else f"{value / 2.54:.1f} in"
  if value == 2:
    return amount + " " + tr("(default)")
  return amount


def e2e_authority_label(value: int) -> str:
  if value == 0:
    return tr("always center")
  if value == 100:
    return tr("model decides")
  return f"{value}%"


def single_line_distance_label(value: int) -> str:
  # Stored in the model's own distances, where 1.5 m is the car's normal place in a lane, so it is
  # shown as a step either side of normal rather than as a gap to the paint
  if value == 150:
    return tr("normal")
  step = abs(value - 150)
  amount = f"{step} cm" if ui_state.is_metric else f"{step / 2.54:.1f} in"
  return f"{amount} " + (tr("further from the line") if value > 150 else tr("closer to the line"))


class LaneCenteringSettingsLayout(Widget):
  def __init__(self, back_btn_callback: Callable):
    super().__init__()
    self._back_button = NavButton(tr("Back"))
    self._back_button.set_click_callback(back_btn_callback)

    items = self._initialize_items()
    self._scroller = Scroller(items, line_separator=False, spacing=0)

  def _initialize_items(self):
    self._offset = option_item_sp(
      param="LaneCenteringOffset",
      title=lambda: tr("Position in Lane"),
      min_value=-30,
      max_value=30,
      value_change_step=1,
      description=lambda: (tr("Sit deliberately off the middle of the lane. The car is never aimed closer than ")
                           + ("1.1 m" if ui_state.is_metric else "3.6 ft") + tr(" to either line, so a large offset in a narrow lane is trimmed back.")),
      use_float_scaling=True,
      label_callback=lane_centering_offset_label,
    )
    self._e2e_authority = option_item_sp(
      param="LaneCenteringE2EAuthority",
      title=lambda: tr("Let the Model Sit Off Center"),
      min_value=0,
      max_value=100,
      value_change_step=10,
      description=lambda: tr("How much freedom the driving model keeps to sit well off the middle of the lane when it is sure of " +
                             "itself, which usually means it is avoiding something. At 100% it gets its way on a straight road. " +
                             "At 0% the car is centered regardless. This only applies to large departures; small ones are always " +
                             "corrected. It has no effect in a curve: there the model is given no say whatever this is set to, " +
                             "because sitting well off the middle in a bend is usually cutting the corner, and the push back " +
                             "toward the middle is kept gentle instead. It has no effect in One-Line Mode either, which has " +
                             "no lane middle to measure a departure from."),
      use_float_scaling=True,
      label_callback=e2e_authority_label,
    )

    # Both this and the tolerance below stay on screen: what suits one car, model and road does not
    # suit the next. Like every setting here they can only change while parked.
    self._strength = option_item_sp(
      param="LaneCenteringGain",
      title=lambda: tr("Centering Strength"),
      min_value=0,
      max_value=100,
      value_change_step=10,
      description=lambda: tr("Sets how hard the car is pulled back toward the middle of the lane. Higher means it sits closer to " +
                             "the middle but works harder to get there. 60% suits the cars and roads tested so far. Lower feels " +
                             "smoother than it is: 30% is too weak to hold against a road crown and leaves the car sitting off " +
                             "center all day."),
      use_float_scaling=True,
      label_callback=centering_strength_label,
    )

    self._deadband = option_item_sp(
      param="LaneCenteringDeadband",
      title=lambda: tr("Close Enough To Center"),
      min_value=0,
      max_value=15,
      value_change_step=1,
      description=lambda: tr("How far off the middle of the lane the car is allowed to sit before lane centering does " +
                             "anything about it. Smaller sits closer to the middle. It does not make the car calmer: a " +
                             "wide tolerance lets the car drift to the edge and get kicked back, which reverses more " +
                             "often, not less. Road testing settled on 2 cm."),
      use_float_scaling=True,
      label_callback=deadband_label,
    )

    self._single_line = toggle_item_sp(
      param="LaneCenteringSingleLine",
      title=lambda: tr("One-Line Mode"),
      description=lambda: tr("When only one lane line is clearly visible, such as on an on-ramp with a faded edge line or a town " +
                             "street with a center line and a bare curb, keep the car from sitting too close to that line. It only " +
                             "ever moves the car away from the visible line, never past the middle of the lane, never close to " +
                             "a road edge it is sure of on the other side, and not at all when it cannot see anything there. " +
                             "Unlike the rest of lane centering, what it adds is not eased out: it is taken away at once when " +
                             "the mode stops acting, and when the other line comes back only as much is kept as centering " +
                             "between the two lines asks for. The steering limits still keep the wheel moving smoothly. " +
                             "Position in Lane and Let the Model Sit Off Center do not apply in this mode. Experimental."),
    )
    self._edge_distance = option_item_sp(
      param="LaneCenteringSingleLineEdgeDist",
      title=lambda: tr("One-Line Mode: Edge Line"),
      min_value=120,
      max_value=180,
      value_change_step=5,
      description=lambda: tr("How far One-Line Mode keeps the car from a visible line at the edge of the road, as a step " +
                             "either side of the car's normal place in a lane."),
      use_float_scaling=True,
      label_callback=single_line_distance_label,
    )
    self._lane_distance = option_item_sp(
      param="LaneCenteringSingleLineLaneDist",
      title=lambda: tr("One-Line Mode: Center or Lane Line"),
      min_value=120,
      max_value=180,
      value_change_step=5,
      description=lambda: tr("How far One-Line Mode keeps the car from a visible center line or line between lanes, as a step " +
                             "either side of the car's normal place in a lane. When it cannot tell which kind of line it is, " +
                             "the closer of the two settings is used."),
      use_float_scaling=True,
      label_callback=single_line_distance_label,
    )

    self._items = [
      self._offset,
      LineSeparatorSP(40),
      self._e2e_authority,
      LineSeparatorSP(40),
      self._strength,
      LineSeparatorSP(40),
      self._deadband,
      LineSeparatorSP(40),
      self._single_line,
      LineSeparatorSP(40),
      self._edge_distance,
      LineSeparatorSP(40),
      self._lane_distance,
    ]
    # None of these controls stores its own value: a touch is handed to the thread that stores the lane correction
    # switches, which asks that the car is parked right before the write and reads the value back
    self._settings = [item for item in self._items if not isinstance(item, LineSeparatorSP)]
    self._options = [item.action_item for item in self._settings if item is not self._single_line]
    for control in (*self._options, self._single_line.action_item.toggle):
      lane_correction.stored_through_press(control)
    return self._items

  @staticmethod
  def _stored_step(control) -> int:
    """What an option control has to show: what lane centering uses for the stored value (the default for one that
    is no finite number, the end of its range for one outside it), in the control's own steps and held to the
    control's range. Held to lane centering's range before it is scaled, so no stored value is too large to
    scale. Rounded, since a stored 0.29 is a hair under 29 hundredths as a float."""
    value = lane_correction.tuning_shown(control.params, control.param_key)
    return int(min(max(round(value * 100.0), control.min_value), control.max_value))

  def _update_state(self):
    super()._update_state()
    # Steering settings: locked while driving, as the Sunnylink page and the device's remote-write guard do, and
    # from the moment the device says a drive has started, whether or not the screen has seen the ignition yet.
    # Locked as well while a touch is still being stored
    changeable = lane_correction.tuning_changeable()
    for item in self._settings:
      item.action_item.set_enabled(changeable)
    # Shown as stored, whoever stored it: a control moves when its touch has landed and been read back, one that
    # did not land leaves it where it was, and a value changed from elsewhere is what the next touch steps from
    for control in self._options:
      control.current_value = self._stored_step(control)
    stored_single_line = lane_correction.tuning_stored(self._single_line.action_item.toggle.params, "LaneCenteringSingleLine")
    if isinstance(stored_single_line, bool):
      self._single_line.action_item.set_state(stored_single_line)
    single_line = self._single_line.action_item.get_state()
    self._edge_distance.set_visible(single_line)
    self._lane_distance.set_visible(single_line)

  def _render(self, rect):
    self._back_button.set_position(self._rect.x, self._rect.y + 20)
    self._back_button.render()
    # subtract button
    content_rect = rl.Rectangle(rect.x, rect.y + self._back_button.rect.height + 40, rect.width, rect.height - self._back_button.rect.height - 40)
    self._scroller.render(content_rect)

  def show_event(self):
    self._scroller.show_event()
