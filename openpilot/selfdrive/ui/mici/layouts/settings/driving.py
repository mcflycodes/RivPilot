from openpilot.cereal import log

from openpilot.system.ui.widgets.scroller import NavScroller
from openpilot.selfdrive.ui.mici.widgets.button import BigButton, BigParamControl, BigMultiParamToggle
from openpilot.system.ui.lib.application import gui_app
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.selfdrive.ui.sunnypilot import lane_correction, rivian_camera, rivian_gap
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.mici.layouts.settings.initial_cruise_speed import InitialCruiseSpeedButton

PERSONALITY_TO_INT = log.LongitudinalPersonality.schema.enumerants


class CameraButton(BigButton):
  def __init__(self, offset):
    super().__init__("limit offset" if offset else "speed limits",
                     description=rivian_camera.OFFSET_HELP if offset else rivian_camera.MODE_HELP)
    self.offset = offset
    self.set_visible(rivian_camera.is_rivian)
    self.set_enabled(ui_state.is_offroad)
    self.refresh()

  def refresh(self):
    self.set_value(rivian_camera.label(self.offset))

  def _handle_mouse_release(self, mouse_pos):
    rivian_camera.cycle(self.offset)
    self.refresh()


class GapButton(BigButton):
  def __init__(self, key):
    super().__init__(rivian_gap.TITLES[key].lower(), description=rivian_gap.HELP[key])
    self.key = key
    self.set_visible(rivian_camera.is_rivian)
    self.set_enabled(ui_state.is_offroad)
    self.refresh()

  def refresh(self):
    self.set_value(rivian_gap.label(self.key))

  def _handle_mouse_release(self, mouse_pos):
    rivian_gap.cycle(self.key)
    self.refresh()


class DrivingLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()

    self._personality_toggle = BigMultiParamToggle("driving personality", "LongitudinalPersonality", ["aggressive", "standard", "relaxed"],
                                                   description="Standard is recommended.\n" +
                                                               "Aggressive uses firmer gas and braking.\n" +
                                                               "Relaxed uses gentler acceleration.\n" +
                                                               "Use the steering wheel distance button on supported cars.")
    self._initial_cruise_speed = InitialCruiseSpeedButton()
    self._initial_cruise_speed.set_visible(lambda: ui_state.CP is not None and ui_state.has_longitudinal_control and not ui_state.CP.pcmCruise)
    ldw_toggle = BigParamControl("lane departure warnings", "IsLdwEnabled",
                                 description="Warn when you drift across a detected lane line.\n" +
                                             "Only above 31 mph (50 km/h), with no turn signal.")
    always_on_dm_toggle = BigParamControl("always-on driver monitor", "AlwaysOnDM", description="Monitor the driver even when RivPilot is not engaged.")
    enable_openpilot = BigParamControl("enable RivPilot", "OpenpilotEnabledToggle", toggle_callback=restart_needed_callback,
                                       description="Enable to use RivPilot driver assistance.\n" +
                                                   "Disable to use your car's stock driver assistance.")


    def lane_centering_pressed(checked):
      # The press is stored from here, off this loop, and the switch's own write is dropped. The switch goes on
      # showing what is stored: it moves when the press has landed
      shown = lane_correction.press("LaneCenteringEnabled", checked)
      if shown != checked:
        lane_centering_toggle.set_checked(shown)

    lane_centering_toggle = BigParamControl("lane centering", "LaneCenteringEnabled", toggle_callback=lane_centering_pressed,
                                            description="Keep the car in the middle of the painted lane.\n" +
                                                        "Steps aside for lane changes, turn signals and your steering.\n" +
                                                        "Can only be changed while parked.\n" +
                                                        "Only one of lane centering and Blendful can be on.")
    lane_correction.only_through_press(lane_centering_toggle)
    lane_centering_toggle.set_visible(rivian_camera.is_rivian)
    # One of lane centering and Blendful at a time: off to on only while Blendful is off
    lane_centering_toggle.set_enabled(lambda: lane_correction.changeable("LaneCenteringEnabled"))
    self._lane_centering_toggle = lane_centering_toggle

    self._camera_buttons = [CameraButton(False), CameraButton(True)]
    self._gap_buttons = [GapButton(key) for key in rivian_gap.TITLES]
    self._scroller.add_widgets([
      self._personality_toggle,
      self._initial_cruise_speed,
      *self._camera_buttons,
      *self._gap_buttons,
      lane_centering_toggle,
      always_on_dm_toggle,
      ldw_toggle,
      enable_openpilot,
    ])

    # Toggle lists
    self._refresh_toggles = (
      ("IsLdwEnabled", ldw_toggle),
      ("AlwaysOnDM", always_on_dm_toggle),
      ("LaneCenteringEnabled", lane_centering_toggle),
      ("OpenpilotEnabledToggle", enable_openpilot),
    )

    enable_openpilot.set_enabled(lambda: not ui_state.engaged)
    always_on_dm_toggle.set_enabled(not ui_state.params.get_bool("AlwaysOnDMLock"))

    if ui_state.params.get_bool("ShowDebugInfo"):
      gui_app.set_show_touches(True)
      gui_app.set_show_fps(True)

    ui_state.add_engaged_transition_callback(self._update_toggles)

  def _update_state(self):
    super()._update_state()

    if rivian_camera.is_rivian():
      self._lane_centering_toggle.set_checked(lane_correction.stored_on("LaneCenteringEnabled"))  # as stored, press or no press
      notice = lane_correction.short_notice("LaneCenteringEnabled")
      if self._lane_centering_toggle.value != notice:
        self._lane_centering_toggle.set_value(notice)

    if ui_state.sm.updated["selfdriveState"]:
      personality = PERSONALITY_TO_INT[ui_state.sm["selfdriveState"].personality]
      if personality != ui_state.personality and ui_state.started:
        self._personality_toggle.set_value(self._personality_toggle._options[personality])
      ui_state.personality = personality

  def show_event(self):
    super().show_event()
    self._update_toggles()

  def _update_toggles(self):
    ui_state.update_params()
    self._initial_cruise_speed.refresh()
    for button in self._camera_buttons + self._gap_buttons:
      button.refresh()

    if ui_state.CP is not None:
      self._personality_toggle.set_visible(ui_state.has_longitudinal_control)

    # Refresh toggles from params to mirror external changes
    for key, item in self._refresh_toggles:
      item.set_checked(ui_state.params.get_bool(key))
