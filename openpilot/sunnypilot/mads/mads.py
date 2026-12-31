"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from copy import copy

from openpilot.cereal import log, custom
from openpilot.common.realtime import DT_CTRL

from opendbc.car import structs
from opendbc.car.hyundai.values import HyundaiFlags
from opendbc.safety import ALTERNATIVE_EXPERIENCE
from openpilot.common.params import Params
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake, read_steering_mode_param, MADS_NO_ACC_MAIN_BUTTON, rivian_angle
from openpilot.sunnypilot.mads.state import StateMachine, GEARS_ALLOW_PAUSED_SILENT

State = custom.ModularAssistiveDrivingSystem.ModularAssistiveDrivingSystemState
ButtonType = structs.CarState.ButtonEvent.Type
EventName = log.OnroadEvent.EventName
EventNameSP = custom.OnroadEventSP.EventName
GearShifter = structs.CarState.GearShifter
SafetyModel = structs.CarParams.SafetyModel

SET_SPEED_BUTTONS = (ButtonType.accelCruise, ButtonType.resumeCruise, ButtonType.decelCruise, ButtonType.setCruise)
IGNORED_SAFETY_MODES = (SafetyModel.silent, SafetyModel.noOutput)


class ModularAssistiveDrivingSystem:
  def __init__(self, selfdrive):
    self.CP = selfdrive.CP
    self.CP_SP = selfdrive.CP_SP
    self.params = selfdrive.params

    self.enabled = False
    self.active = False
    self.available = False
    self.lateral_mismatch_counter = 0
    self.longitudinal_mismatch_counter = 0
    self.resume_confirmed = False
    self.rivian_shutdown = False
    self.staged_steering_off = False
    self.allow_always = False
    self.no_main_cruise = False
    self.selfdrive = selfdrive
    self.selfdrive.enabled_prev = False
    self.rivian_angle = rivian_angle(self.CP)
    self.staged_stalk = bool(self.CP.alternativeExperience & ALTERNATIVE_EXPERIENCE.RIVIAN_STAGED_STALK)
    self.state_machine = StateMachine(self, rivian_angle=self.rivian_angle)
    self.events = self.selfdrive.events
    self.events_sp = self.selfdrive.events_sp
    self.disengage_on_accelerator = Params().get_bool("DisengageOnAccelerator")
    if self.CP.brand == "hyundai":
      if self.CP.flags & (HyundaiFlags.HAS_LDA_BUTTON | HyundaiFlags.CANFD):
        self.allow_always = True
    if self.CP.brand == "tesla":
      self.allow_always = True

    if self.CP.brand in MADS_NO_ACC_MAIN_BUTTON:
      self.no_main_cruise = True

    # read params on init
    self.enabled_toggle = self.params.get_bool("Mads")
    self.steering_mode_on_brake = read_steering_mode_param(self.CP, self.CP_SP, self.params)
    self.read_params()

  def read_params(self):
    self.main_enabled_toggle = self.params.get_bool("MadsMainCruiseAllowed")
    self.unified_engagement_mode = not self.staged_stalk and self.params.get_bool("MadsUnifiedEngagementMode")

  def pedal_pressed_non_gas_pressed(self, CS: structs.CarState) -> bool:
    # ignore `pedalPressed` events caused by gas presses
    if self.events.has(EventName.pedalPressed) and not (CS.gasPressed and not self.selfdrive.CS_prev.gasPressed and self.disengage_on_accelerator):
      return True

    return False

  def should_silent_lkas_enable(self, CS: structs.CarState) -> bool:
    if self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE and (CS.brakePressed or CS.regenBraking or self.pedal_pressed_non_gas_pressed(CS)):
      return False

    if self.events_sp.contains_in_list(GEARS_ALLOW_PAUSED_SILENT):
      return False

    return True

  def block_unified_engagement_mode(self) -> bool:
    # UEM disabled
    if not self.unified_engagement_mode:
      return True

    if self.enabled:
      return True

    if self.selfdrive.enabled and self.selfdrive.enabled_prev:
      return True

    return False

  def get_wrong_car_mode(self, alert_only: bool) -> None:
    if alert_only:
      if self.events.has(EventName.wrongCarMode):
        self.replace_event(EventName.wrongCarMode, EventNameSP.wrongCarModeAlertOnly)
    else:
      self.events.remove(EventName.wrongCarMode)

  def transition_paused_state(self):
    if self.state_machine.state != State.paused:
      self.events_sp.add(EventNameSP.silentLkasDisable)

  def replace_event(self, old_event: int, new_event: int):
    self.events.remove(old_event)
    self.events_sp.add(new_event)

  def update_rivian_alerts(self, alerts, clear_types):
    if self.rivian_angle and self.staged_stalk and any(alert.alert_type == "lkasEnable/enable" for alert in alerts):
      # Defend against a manual engagement overlapping an otherwise separate silent resume.
      alerts[:] = [alert for alert in alerts if alert.alert_type != "silentLkasEnable/enable"]
      # Expire the steering-off alert so it cannot return after the engagement alert ends.
      clear_types.add(ET.USER_DISABLE)

    # Keep the native manual-speed warning and cancel chime together. End it immediately
    # when steering pauses, disengages, or ACC returns. EventsSP shares alert instances.
    if self.selfdrive.enabled or self.enabled:
      clear_types.add("rivianOff")
    if self.selfdrive.enabled or not self.active:
      clear_types.add("rivianCruiseOff")
    for i, alert in enumerate(alerts):
      if alert.alert_type == "manualSteeringRequired/userDisable" and not self.staged_steering_off:
        notice = copy(alert)
        notice.event_type = "rivianOff"
        notice.alert_text_1 = "RivPilot Off"
        notice.alert_text_2 = "Cruise and Steering Off"
        alerts[i] = notice
      if alert.alert_type == "manualLongitudinalRequired/warning":
        notice = copy(alert)
        notice.event_type = "rivianCruiseOff"
        notice.alert_text_1 = "Cruise Off, Steering Stays On"
        notice.audible_alert = log.SelfdriveState.AudibleAlert.disengage
        notice.duration = int(3 / DT_CTRL)
        alerts[i] = notice

  def check_rivian_permission(self, CS):
    """Run before either state machine so a loss also ends ACC on this cycle."""
    if not self.rivian_angle or self.CP.passive:
      return

    sm = self.selfdrive.sm
    states = sm["pandaStates"]
    fresh = sm.valid["pandaStates"] and 0 <= sm.frame - sm.recv_frame["pandaStates"] <= 25
    # pandad switches the single Rivian Panda to NO_OUTPUT at power-down.
    # Neither a missing Panda nor an unexpected safety mode proves ignition off.
    ignition_off = (fresh and len(states) == 1 and states[0].safetyModel in (SafetyModel.rivian, SafetyModel.noOutput)
                    and states[0].ignitionLine is False and states[0].ignitionCan is False)
    self.rivian_shutdown = ignition_off and CS.standstill
    if self.rivian_shutdown:
      # selfdrived may already have reported the NO_OUTPUT mode change.
      while self.events.has(EventName.controlsMismatch):
        self.events.remove(EventName.controlsMismatch)
      self.events.remove(EventName.pcmEnable)
      self.events.remove(EventName.buttonEnable)
      self.selfdrive.state_machine.state = log.SelfdriveState.OpenpilotState.disabled
      self.state_machine.state = State.disabled
      self.enabled = self.active = self.resume_confirmed = False
      self.selfdrive.enabled_prev = False
      self.lateral_mismatch_counter = 0
      self.longitudinal_mismatch_counter = 0
      return

    cancel = any(be.type == ButtonType.cancel for be in CS.buttonEvents)
    if cancel or (self.staged_stalk and CS.blockPcmEnable):
      self.events.remove(EventName.pcmEnable)
      self.events.remove(EventName.buttonEnable)
      if cancel and (self.enabled or self.selfdrive.enabled):
        self.events_sp.add(EventNameSP.manualSteeringRequired)

    pandas = [ps for ps in states if ps.safetyModel not in IGNORED_SAFETY_MODES]
    missing = not fresh or len(pandas) != 1 or pandas[0].safetyModel != SafetyModel.rivian
    lost = any(be.type == ButtonType.lkas and not be.pressed for be in CS.buttonEvents)
    # A pause can outlive the heartbeat that granted it. Wait for a new Panda
    # publication on release before sending any more steering requests.
    resuming = self.state_machine.state == State.paused and not (CS.brakePressed or CS.regenBraking)
    # In staged mode bit 0 confirms lateral only with longitudinal off. Active steering during ACC is
    # monitored by the car-side permission-loss checks, including refused steering echoes.
    lateral_visible = not missing and (not self.staged_stalk or not pandas[0].controlsAllowed)
    self.resume_confirmed = lateral_visible and sm.updated["pandaStates"] and pandas[0].controlsAllowedLateral
    lateral_expected = self.active or (self.selfdrive.enabled and not self.staged_stalk) or resuming
    if not lateral_expected or not lateral_visible or (self.staged_stalk and cancel):
      self.lateral_mismatch_counter = 0
    elif sm.updated["pandaStates"]:
      self.lateral_mismatch_counter = 0 if pandas[0].controlsAllowedLateral else self.lateral_mismatch_counter + 1

    if not (self.staged_stalk and self.selfdrive.enabled) or missing or cancel:
      self.longitudinal_mismatch_counter = 0
    elif sm.updated["pandaStates"]:
      self.longitudinal_mismatch_counter = 0 if pandas[0].controlsAllowed else self.longitudinal_mismatch_counter + 1

    # A transient ignition drop at speed must never release active control silently.
    if (missing or lost or max(self.lateral_mismatch_counter, self.longitudinal_mismatch_counter) >= 2 or
        (ignition_off and (self.active or self.selfdrive.enabled))):
      self.events.add(EventName.controlsMismatch)

  def data_sample(self):
    # When the safety and selfdrived do not agree on controls_allowed_lateral
    # we want to disengage sunnypilot. However the status from the panda goes through
    # another socket other than the CAN messages and one can arrive earlier than the other.
    # Therefore we allow a mismatch for two samples, then we trigger the disengagement.
    if not self.active or self.selfdrive.enabled:
      self.lateral_mismatch_counter = 0
    elif any(not ps.controlsAllowedLateral for ps in self.selfdrive.sm['pandaStates']
             if ps.safetyModel not in IGNORED_SAFETY_MODES):
      self.lateral_mismatch_counter += 1

  def update_events(self, CS: structs.CarState):
    if not self.selfdrive.enabled and self.enabled:
      if CS.standstill:
        if self.events.has(EventName.doorOpen):
          self.replace_event(EventName.doorOpen, EventNameSP.silentDoorOpen)
          self.transition_paused_state()
        if self.events.has(EventName.seatbeltNotLatched):
          self.replace_event(EventName.seatbeltNotLatched, EventNameSP.silentSeatbeltNotLatched)
          self.transition_paused_state()
      if self.events.has(EventName.wrongGear) and (CS.vEgo < 2.5 or CS.gearShifter == GearShifter.reverse):
        self.replace_event(EventName.wrongGear, EventNameSP.silentWrongGear)
        self.transition_paused_state()
      if self.events.has(EventName.reverseGear):
        self.replace_event(EventName.reverseGear, EventNameSP.silentReverseGear)
        self.transition_paused_state()
      if self.events.has(EventName.brakeHold):
        self.replace_event(EventName.brakeHold, EventNameSP.silentBrakeHold)
        self.transition_paused_state()
      if self.events.has(EventName.parkBrake) and not self.rivian_angle:
        self.replace_event(EventName.parkBrake, EventNameSP.silentParkBrake)
        self.transition_paused_state()

      if self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE:
        if CS.brakePressed or CS.regenBraking or self.pedal_pressed_non_gas_pressed(CS):
          self.transition_paused_state()

      self.events.remove(EventName.preEnableStandstill)
      self.events.remove(EventName.belowEngageSpeed)
      self.events.remove(EventName.speedTooLow)
      self.events.remove(EventName.cruiseDisabled)
      self.events.remove(EventName.manualRestart)
      if not self.rivian_angle:
        self.events.remove(EventName.espActive)

    selfdrive_enable_events = self.events.has(EventName.pcmEnable) or self.events.has(EventName.buttonEnable)
    set_speed_btns_enable = any(be.type in SET_SPEED_BUTTONS for be in CS.buttonEvents)

    # wrongCarMode alert only or actively block control
    self.get_wrong_car_mode(selfdrive_enable_events or set_speed_btns_enable)

    if selfdrive_enable_events:
      if self.pedal_pressed_non_gas_pressed(CS):
        self.events_sp.add(EventNameSP.pedalPressedAlertOnly)

      if self.block_unified_engagement_mode():
        self.events.remove(EventName.pcmEnable)
        self.events.remove(EventName.buttonEnable)
    else:
      if self.main_enabled_toggle and not self.rivian_angle:
        if CS.cruiseState.available and not self.selfdrive.CS_prev.cruiseState.available:
          self.events_sp.add(EventNameSP.lkasEnable)

    for be in CS.buttonEvents:
      if be.type == ButtonType.cancel and not self.rivian_angle:
        if not self.selfdrive.enabled and self.selfdrive.enabled_prev:
          self.events_sp.add(EventNameSP.manualLongitudinalRequired)
      if self.rivian_angle:
        if CS is self.selfdrive.CS_prev:
          continue
        if self.staged_stalk:
          if (be.type == ButtonType.lkas and be.pressed and not self.enabled and not CS.brakePressed and
              (self.selfdrive.enabled or not CS.cruiseState.enabled)):
            self.events_sp.add(EventNameSP.lkasEnable)
          continue
        if self.selfdrive.enabled or self.selfdrive.enabled_prev:
          continue
      if be.type == ButtonType.lkas and be.pressed and (CS.cruiseState.available or self.allow_always):
        if self.enabled:
          if self.selfdrive.enabled:
            self.events_sp.add(EventNameSP.manualSteeringRequired)
          else:
            self.events_sp.add(EventNameSP.lkasDisable)
        else:
          self.events_sp.add(EventNameSP.lkasEnable)

    if not CS.cruiseState.available and not self.no_main_cruise:
      self.events.remove(EventName.buttonEnable)
      if self.selfdrive.CS_prev.cruiseState.available:
        self.events_sp.add(EventNameSP.lkasDisable)

    if self.steering_mode_on_brake == MadsSteeringModeOnBrake.DISENGAGE:
      if self.pedal_pressed_non_gas_pressed(CS) or (self.rivian_angle and CS.brakePressed):
        if self.enabled:
          self.events_sp.add(EventNameSP.lkasDisable)
        else:
          # block lkasEnable if being sent, then send pedalPressedAlertOnly event
          if self.events_sp.contains(EventNameSP.lkasEnable):
            self.events_sp.remove(EventNameSP.lkasEnable)
            self.events_sp.add(EventNameSP.pedalPressedAlertOnly)

    if self.rivian_angle:
      if not self.selfdrive.enabled or (CS.brakePressed and self.steering_mode_on_brake != MadsSteeringModeOnBrake.REMAIN_ACTIVE):
        self.events.remove(EventName.pcmEnable)
        self.events.remove(EventName.buttonEnable)
      if CS.brakePressed and not self.enabled and self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE:
        self.events_sp.remove(EventNameSP.lkasEnable)

    if self.should_silent_lkas_enable(CS):
      if self.state_machine.state == State.paused and (not self.rivian_angle or self.resume_confirmed):
        self.events_sp.add(EventNameSP.silentLkasEnable)

    if self.lateral_mismatch_counter >= 200:
      self.events_sp.add(EventNameSP.controlsMismatchLateral)

    self.events.remove(EventName.pcmDisable)
    self.events.remove(EventName.buttonCancel)
    self.events.remove(EventName.pedalPressed)
    self.events.remove(EventName.wrongCruiseMode)

  def update(self, CS: structs.CarState):
    if self.rivian_shutdown:
      return
    self.staged_steering_off = (self.staged_stalk and self.enabled and CS is not self.selfdrive.CS_prev and
                                any(be.type == ButtonType.altButton2 and be.pressed for be in CS.buttonEvents) and
                                not self.events_sp.has(EventNameSP.manualSteeringRequired))
    if self.staged_steering_off:
      self.events_sp.add(EventNameSP.manualSteeringRequired)
    if self.rivian_angle and self.events_sp.has(EventNameSP.manualSteeringRequired):
      # Explicit off takes precedence over brake and gear pauses. Keep immediate faults.
      self.events.remove(EventName.buttonCancel)
      self.events.remove(EventName.pcmDisable)
      self.events.remove(EventName.pedalPressed)
    elif self.enabled_toggle:
      if not self.rivian_angle:
        self.data_sample()
      self.update_events(CS)

    if not self.enabled_toggle:
      return

    if not self.CP.passive and self.selfdrive.initialized:
      was_active = self.active
      self.enabled, self.active = self.state_machine.update()
      # The MADS state machine normally leaves engagement alerts to active cruise.
      if (self.rivian_angle and self.staged_stalk and self.selfdrive.enabled and not was_active and self.active and
          self.events_sp.has(EventNameSP.lkasEnable)):
        alert_types = self.selfdrive.state_machine.current_alert_types
        if ET.ENABLE not in alert_types:
          alert_types.append(ET.ENABLE)

    if self.staged_stalk and CS is not self.selfdrive.CS_prev and CS.carNotReady:
      self.selfdrive.state_machine.current_alert_types.append(ET.NO_ENTRY)

    if self.rivian_angle and self.active and self.selfdrive.enabled_prev and not self.selfdrive.enabled:
      self.events_sp.add(EventNameSP.manualLongitudinalRequired)

    # Copy of previous SelfdriveD states for MADS events handling
    self.selfdrive.enabled_prev = self.selfdrive.enabled
