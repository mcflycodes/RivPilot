from openpilot.cereal import log

from openpilot.system.ui.widgets.scroller import NavScroller
from openpilot.selfdrive.ui.mici.widgets.button import BigParamControl, BigMultiParamToggle
from openpilot.system.ui.lib.application import gui_app
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.mici.layouts.settings.initial_cruise_speed import InitialCruiseSpeedButton

PERSONALITY_TO_INT = log.LongitudinalPersonality.schema.enumerants


class DrivingLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()

    self._personality_toggle = BigMultiParamToggle("driving personality", "LongitudinalPersonality", ["aggressive", "standard", "relaxed"],
                                                   description="Standard is recommended.\n" +
                                                               "Aggressive follows closer, with firmer gas and braking.\n" +
                                                               "Relaxed follows at the same distance as Standard, with gentler acceleration.\n" +
                                                               "Use the steering wheel distance button on supported cars.")
    self._initial_cruise_speed = InitialCruiseSpeedButton()
    self._initial_cruise_speed.set_visible(lambda: ui_state.CP is not None and ui_state.has_longitudinal_control and not ui_state.CP.pcmCruise)
    self._speed_limit_mode = BigMultiParamToggle("Speed Limit Assist", "SpeedLimitMode", ["off", "info", "warning", "assist"],
                                                description="Off: no speed-limit cap. Assist: cap at the map limit plus offset,\n" +
                                                            "never above your selected speed unless set speed ceiling allows it.")
    self._speed_limit_mode.set_enabled(lambda: ui_state.is_offroad())
    self._personality_offset_toggle = BigParamControl("driving profile speed offset", "RivPilotPersonalitySpeedOffset",
                                                      description="On by default. When Speed Limit Offset Type is Percentage,\n" +
                                                                  "the speed-limit offset follows your driving personality:\n" +
                                                                  "Aggressive +15%, Standard +8%, Relaxed 0%. Off uses your configured offset.\n" +
                                                                  "When speed recovery is active, this setting also changes catch-up\n" +
                                                                  "acceleration well below target in every offset mode.\n" +
                                                                  "With the setting off, all profiles use Aggressive's full catch-up.")
    self._personality_offset_toggle.set_enabled(lambda: ui_state.is_offroad())
    self._sign_confirmed_raise_toggle = BigParamControl("sign-confirmed raise", "SpeedLimitSignConfirmedRaise",
                                                        description="Off by default. No effect while set speed ceiling is Always.\n" +
                                                                    "With Highways or Never, on: Assist may exceed your set speed, up to the\n" +
                                                                    "limit plus offset, once the map limit and a fresh camera sign read\n" +
                                                                    "exactly the same value. It holds up to 5 mi (8 km) on the same road\n" +
                                                                    "while the camera shows no sign. Back to your set speed on a\n" +
                                                                    "different reading, a camera fault, a limit or road change, Resume\n" +
                                                                    "or disengagement.")
    self._sign_confirmed_raise_toggle.set_enabled(lambda: ui_state.is_offroad())
    self._set_speed_ceiling = BigMultiParamToggle("set speed ceiling", "RivPilotSetSpeedCeiling", ["always", "highways", "never"],
                                                  description="Whether Speed Limit Assist may go above your set speed.\n" +
                                                              "Always (default): never above it.\n" +
                                                              "Highways: capped at limits of 65 mph (105 km/h) and above;\n" +
                                                              "below that Assist may go to the limit plus offset.\n" +
                                                              "Never: limit plus offset, whatever the set speed.\n" +
                                                              "With sign-confirmed raise on, going above also needs\n" +
                                                              "a sign confirmation: the camera and the map agreed,\n" +
                                                              "held up to 5 mi (8 km) while the camera shows no sign.\n" +
                                                              "Change it while parked.")
    self._set_speed_ceiling.set_enabled(lambda: ui_state.is_offroad())
    self._curve_speed_toggle = BigParamControl("curve speed control", "CurveSpeedControl")
    self._combined_speed_toggle = BigParamControl("combined speed control", "RivPilotCombinedSpeed",
                                                  description="Experimental, off by default. Offline replay evidence only;\n" +
                                                              "not validated on the road. Change it while parked.\n" +
                                                              "On: cruise holds the set speed and follows a lead car;\n" +
                                                              "the driving model gets the speed only for a stop or slowdown ahead,\n" +
                                                              "at a standstill or on a collision warning. The set speed shows amber\n" +
                                                              "while the model has it. Absence on the map never prevents a model stop.\n" +
                                                              "NO MAP marks stops without map confirmation and refused non-stop\n" +
                                                              "slowdowns. Override a phantom stop with the gas.\n" +
                                                              "Off: ordinary Autospeed (model longitudinal). Legacy is a separate explicit choice.")
    self._model_controls_speed_toggle = BigParamControl("use legacy (chill) speed control", "LegacySpeedControl",
                                                        description="On: cruise holds the set speed and slows only for a lead car.\n" +
                                                                    "It will not slow for stop lights, stop signs or curves.\n" +
                                                                    "Above 20 mph (30 km/h), tap MAX to show it, then again to switch.\n" +
                                                                    "The set speed and distance bars are light blue while it is on.")
    ldw_toggle = BigParamControl("lane departure warnings", "IsLdwEnabled",
                                 description="Warn when you drift across a detected lane line.\n" +
                                             "Only above 31 mph (50 km/h), with no turn signal.")
    always_on_dm_toggle = BigParamControl("always-on driver monitor", "AlwaysOnDM", description="Monitor the driver even when sunnypilot is not engaged.")
    green_light_chime = BigParamControl("green light chime", "GreenLightAlert")
    enable_openpilot = BigParamControl("enable RivPilot", "OpenpilotEnabledToggle", toggle_callback=restart_needed_callback,
                                       description="Enable to use RivPilot driver assistance.\n" +
                                                   "Disable to use your car's stock driver assistance.")


    self._scroller.add_widgets([
      self._personality_toggle,
      self._initial_cruise_speed,
      self._speed_limit_mode,
      self._personality_offset_toggle,
      self._sign_confirmed_raise_toggle,
      self._set_speed_ceiling,
      self._curve_speed_toggle,
      self._combined_speed_toggle,
      self._model_controls_speed_toggle,
      always_on_dm_toggle,
      ldw_toggle,
      green_light_chime,
      enable_openpilot,
    ])

    # Toggle lists
    self._refresh_toggles = (
      ("RivPilotPersonalitySpeedOffset", self._personality_offset_toggle),
      ("SpeedLimitSignConfirmedRaise", self._sign_confirmed_raise_toggle),
      ("CurveSpeedControl", self._curve_speed_toggle),
      ("RivPilotCombinedSpeed", self._combined_speed_toggle),
      ("LegacySpeedControl", self._model_controls_speed_toggle),
      ("IsLdwEnabled", ldw_toggle),
      ("AlwaysOnDM", always_on_dm_toggle),
      ("GreenLightAlert", green_light_chime),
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
    mode = ui_state.params.get("SpeedLimitMode", return_default=True) or 0
    mode = max(0, min(len(self._speed_limit_mode._options) - 1, mode))
    self._speed_limit_mode.set_value(self._speed_limit_mode._options[mode])
    ceiling = ui_state.params.get("RivPilotSetSpeedCeiling", return_default=True) or 0
    ceiling = ceiling if isinstance(ceiling, int) and 0 <= ceiling < len(self._set_speed_ceiling._options) else 0
    self._set_speed_ceiling.set_value(self._set_speed_ceiling._options[ceiling])

    # CP gating: personality and curve speed control only apply with OP longitudinal control.
    # Hide-only -- do NOT delete the param (that clobbers a value set via sunnylink); the
    # refresh loop below mirrors the param back into the widget when it's shown again.
    rivian_long = ui_state.CP is not None and ui_state.CP.brand == "rivian" and ui_state.has_longitudinal_control
    self._speed_limit_mode.set_visible(rivian_long)
    self._personality_offset_toggle.set_visible(rivian_long)
    self._sign_confirmed_raise_toggle.set_visible(rivian_long)
    self._set_speed_ceiling.set_visible(rivian_long)
    if ui_state.CP is not None:
      long_avail = ui_state.has_longitudinal_control
      for w in (self._personality_toggle, self._curve_speed_toggle, self._combined_speed_toggle, self._model_controls_speed_toggle):
        w.set_visible(long_avail)
      # like the sunnylink setting, these only change while parked
      self._model_controls_speed_toggle.set_enabled(lambda: ui_state.is_offroad())
      self._combined_speed_toggle.set_enabled(lambda: ui_state.is_offroad())

    # Refresh toggles from params to mirror external changes
    for key, item in self._refresh_toggles:
      item.set_checked(ui_state.params.get_bool(key))
