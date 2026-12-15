#!/usr/bin/env python3
import math
import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.personality import RECOVERY_FAR_SCALE, personality_index
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, LongitudinalPlanSource
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan, should_stop, smooth_value
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog

from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP, LongitudinalPlanSource as TargetSource
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import HANDBACK_MIN_SPEED  # device-patch combined-speed
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import CREDIBLE, Backing, MapEvidence  # device-patch speed-guard
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import backing_of as arb_backing  # device-patch speed-guard
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import arbiter_inputs, radar_ok  # device-patch speed-guard
from openpilot.cereal import custom  # device-patch speed-guard
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import (CombinedSpeedControl, closing_lead,
                                                                               lead_closing_speed, service_ok,
                                                                                switch_model)  # device-patch combined-speed
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import final_limiter, speed_guard  # device-patch speed-guard

J_CRUISE_VALS = [1.6, 1.2, 0.8, 0.6]
J_CRUISE_BP = [0., 10.0, 25., 40.]
A_CRUISE_MIN = -0.5
A_FORCE_DECEL_MIN = -1.2  # unresponsive driver, soft disable
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]
CAP_SOURCES = frozenset((TargetSource.curveSpeed, TargetSource.sccVision, TargetSource.sccMap))
TARGET_SOURCE_NAMES = {value: name for name, value in TargetSource.schema.enumerants.items()}

# sunnypilot "Use Legacy (Chill) Speed Control" on: the cruise limits of the Chill planner that upstream
# removed in #39097, restored unchanged.
A_CRUISE_MAX_VALS = [1.6, 1.2, 0.8, 0.6]
A_CRUISE_MAX_BP = [0., 10.0, 25., 40.]
_A_TOTAL_MAX_V = [1.7, 3.2]
_A_TOTAL_MAX_BP = [20., 40.]
# With the model out, cruise is the only way Curve Speed Control, Smart Cruise Control (map and vision) and Speed Limit
# Assist can slow the car, and they plan for more than A_CRUISE_MIN (map 1.2, vision 1.0, curve 1.8 m/s^2). While one
# of them sets the target, allow the pre-#39060 limit. A lower set speed on the stalk keeps the gentle A_CRUISE_MIN.
A_CRUISE_MIN_SPEED_CAP = -1.2

# "Use Legacy (Chill) Speed Control" can be switched while driving (a tap on the MAX box). The planner picks it up within half
# a second, never below MODEL_SWITCH_MIN_SPEED while openpilot is controlling the speed (switching off at a red light
# with no lead would set off towards the set speed), and eases the change in at MODEL_SWITCH_JERK instead of jumping.
MODEL_SWITCH_REFRESH_FRAMES = 10  # 0.5 s at the 20 Hz planner rate
# device-patch combined-speed: the same figure the arbiter hands the model back above (5 m/s, about 11 mph); the
# on-screen tap needs 20 mph / 30 km/h, this is the backstop
MODEL_SWITCH_MIN_SPEED = HANDBACK_MIN_SPEED
MODEL_SWITCH_JERK = 1.0  # m/s^3
SPEED_RECOVERY_DEFICIT = speed_guard.DEFICIT_V  # the same 3 mph entry as speedBelowTarget
SPEED_RECOVERY_MIN_EGO = 25.0 * CV.MPH_TO_MS
SPEED_RECOVERY_MIN_TARGET = 40.0 * CV.MPH_TO_MS
SPEED_RECOVERY_BRAKE_ACCEL = -0.02  # m/s^2: tolerate tiny dither, preserve early model braking
SPEED_RECOVERY_NEAR_ACCEL = 0.4  # m/s^2 in the maintenance region, recovery only
SPEED_RECOVERY_NEAR_DEFICIT = 4.0 * CV.MPH_TO_MS
SPEED_RECOVERY_FULL_DEFICIT = 8.0 * CV.MPH_TO_MS
SPEED_RECOVERY_JERK = 0.2  # m/s^3 upward only; vetoes remain immediate
SPEED_RECOVERY_CLEAR_S = 1.0  # continuous eligible time after any revocation
COMBINED_STOP_JERK = 8.0  # m/s^3: 0.4 m/s^2 per model frame; soft stop entry without positive cruise easing
# PR #35 follow-up raw-exit hold study: longer quiet-track confirmation reduces
# noise cycling; retain the shorter hold for dropouts and departed leads.
COMBINED_LEAD_TRACK_HOLD = 1.5  # seconds continuously at <=0.1 m/s closing
COMBINED_LEAD_LOST_HOLD = .75  # maximum remaining hold without a usable track
HOLD_STOP_ACCEL = 0.0  # device-patch combined-speed: a held stop asks for no acceleration and keeps shouldStop


def get_max_accel(v_ego):
  return np.interp(v_ego, A_CRUISE_MAX_BP, A_CRUISE_MAX_VALS)


def limit_accel_in_turns(v_ego, angle_steers, CP):
  # leave room in the total grip budget for the lateral acceleration of the current turn
  a_total_max = np.interp(v_ego, _A_TOTAL_MAX_BP, _A_TOTAL_MAX_V)
  a_y = v_ego ** 2 * angle_steers * CV.DEG_TO_RAD / (CP.steerRatio * CP.wheelbase)
  return math.sqrt(max(a_total_max ** 2 - a_y ** 2, 0.))


def get_cruise_accel(v_cruise, v_ego, a_cruise_prev, a_target_prev, dt, max_accel=ACCEL_MAX, min_accel=A_CRUISE_MIN):
  target_accel = smooth_value(v_cruise - v_ego, a_cruise_prev, tau=1.0, dt=dt)
  target_accel = np.clip(target_accel, min_accel, max_accel)
  j_cruise = np.interp(v_ego, J_CRUISE_BP, J_CRUISE_VALS)
  target_accel = float(np.clip(target_accel, min(a_cruise_prev, a_target_prev) - j_cruise * dt, a_cruise_prev + j_cruise * dt))

  return target_accel


class LongitudinalPlanner(LongitudinalPlannerSP):
  def __init__(self, CP, CP_SP, init_v=0.0, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    LongitudinalPlannerSP.__init__(self, self.CP, CP_SP, self.mpc)
    self.fcw = False
    self.dt = dt
    self.accel_boost = AccelBoost()
    self.combined_stock_boost = AccelBoost()  # continuous Autospeed filter history for the admission timing ceiling
    self.curve_speed = CurveSpeed(dt)
    # Model off ("Use Legacy (Chill) Speed Control" on): the model's acceleration request is left out of the planner,
    # as in the old Chill mode. A key that was never written (fresh params, simulations, replay) reads as off, so the
    # model stays on, the upstream behaviour.
    self.params = Params()
    self.legacy_off = self._read_model_controls_speed()  # the setting: True leaves the model available to the planner
    # device-patch combined-speed: with the setting off, RivPilot's arbiter decides each frame whether the model is in
    self.combined_speed = CombinedSpeedControl(self.params)
    self.model_controls_speed = self.legacy_off and not self.combined_speed.enabled
    self.combined_recovering = False
    self.combined_stop_braking = False
    self.combined_stop_easing = False
    self.combined_entry_easing = False  # ordinary admission: 8 m/s^3, capped by the Autospeed model candidate
    self.combined_lead_guard_remaining = 0.
    self.combined_lead_brake_remaining = 0.
    self.combined_active = False  # the arbiter decides (setting on, Legacy off)
    self.hold_stop = False  # a held stop (stop sign, stopped lead) stays in the candidates whoever has the speed
    self.model_valid = True
    self.model_switch_frame = 0
    self.model_switch_blending = False
    # what the planner actually sent last frame. The easing works from this, not from a_prev: Smart Cruise Control
    # and Speed Limit Assist overwrite output_a_target with their own decel before a_prev is taken.
    self.model_switch_prev_a = init_a
    # device-patch speed-guard: the final-limiter explanation and the no-silent-slowdown guard (speed_guard.py)
    self.speed_guard = speed_guard.SpeedGuard()
    self.guard = speed_guard.IDLE
    self.final_limiter = final_limiter.FinalLimiter()
    self.speed_recovery_enabled = True
    self.speed_recovering = False
    self.speed_recovery_saturated = False
    self.speed_recovery_target = None
    self.speed_recovery_clear_s = 0.

    self.v_desired_filter = FirstOrderFilter(init_v, 2.0, self.dt)
    self.a_cruise = init_a
    self.output_a_target = init_a
    self.output_should_stop = False

    self.v_desired_trajectory = np.zeros(CONTROL_N)
    self.a_desired_trajectory = np.zeros(CONTROL_N)
    self.j_desired_trajectory = np.zeros(CONTROL_N)

  def _read_model_controls_speed(self) -> bool:
    # the setting is "Use Legacy (Chill) Speed Control": off (the default) leaves the model in charge of the speed
    return not self.params.get_bool("LegacySpeedControl")

  def _update_model_controls_speed(self, sm, v_ego: float, reset_state: bool) -> None:
    """The upstream switching path, at its upstream place in the frame: the Legacy setting is applied on its refresh
    frame, above the backstop speed. With RivPilot's combined speed setting on (and Legacy off) nothing is decided
    here; `_arbitrate_model_controls_speed` decides after the solve."""
    refresh = self.model_switch_frame % MODEL_SWITCH_REFRESH_FRAMES == 0
    if refresh:
      self.legacy_off = self._read_model_controls_speed()
      self.combined_speed.read_params()  # device-patch combined-speed
      recovery = self.params.get("RivPilotSpeedRecovery", return_default=True)
      self.speed_recovery_enabled = recovery is None or bool(recovery)
      self.personality_speed_offset = self.params.get_bool("RivPilotPersonalitySpeedOffset")
    self.model_switch_frame += 1
    was_combined = self.combined_active
    self.combined_active = self.combined_speed.enabled and self.legacy_off  # device-patch combined-speed
    if self.combined_active:
      if not was_combined:
        self.combined_stock_boost.reset()
      return
    self.hold_stop = False
    # `combined_recovering` is left to finish: switching the setting off while acceleration is being restored after a
    # hold (a departure) keeps the upward ramp; it is never set with the setting off, so the upstream path is unchanged
    self.combined_stop_braking = self.combined_stop_easing = self.combined_entry_easing = False
    if refresh:
      wanted = self.legacy_off
      # device-patch combined-speed: when the combined setting is switched off mid-drive the model comes back in at
      # any speed, as the arbiter's own switching rule lets it in (controller.switch_model); only leaving it out
      # keeps the backstop speed. With the setting never on, `was_combined` is False and this is the upstream rule.
      if wanted != self.model_controls_speed and (reset_state or v_ego >= MODEL_SWITCH_MIN_SPEED or (wanted and was_combined)):
        if wanted and was_combined and not reset_state:
          # the model comes in on the frame the setting falls: acceleration rises from the value sent at the switch
          # rate (a departure's hand-back ramp continues), as the hand-back easing that the switch ends did
          self.combined_recovering = True
        self.model_controls_speed = wanted
        # ease in only while openpilot is controlling the speed; otherwise the state reset below covers it
        self.model_switch_blending = not reset_state
        # the boost only acts on the model's request and is not updated while it is left out: start it from zero
        self.accel_boost.reset()
    self.combined_speed.driver_intent.update(sm)  # consume button edges even while OFF
    self.combined_speed.idle(sm.logMonoTime['modelV2'] / 1e9, self.model_controls_speed)

  def _arbitrate_model_controls_speed(self, sm, v_ego: float, reset_state: bool, fcw: bool, nonmodel_target: float, curve_clear: bool = False) -> None:
    """device-patch combined-speed: the arbiter decides every frame who has the speed. Runs after the solve, so
    `fcw` is this cycle's collision warning."""
    if not self.combined_active:
      return
    decision = self.combined_speed.update(sm, long_active=not reset_state, fcw=fcw, now=sm.logMonoTime['modelV2'] / 1e9,
                                          model_valid=self.model_valid, longitudinal_valid=self.combined_mpc_valid, nonmodel_target=nonmodel_target,
                                          retain_lead_brake=getattr(self, 'combined_lead_brake_remaining', 0.) > 1e-6,
                                          guard_recover=getattr(self, 'guard', speed_guard.IDLE).recover, curve_clear=curve_clear)  # device-patch speed-guard
    switch = switch_model(self.model_controls_speed, decision.model_controls_speed, decision.hard, decision.go, reset_state, v_ego)
    if switch.switched:
      self.model_controls_speed = switch.model_controls_speed
      # eased in only while openpilot is controlling the speed (otherwise the state reset covers it) and never for a
      # hard request
      self.model_switch_blending = switch.blending
      # the boost only acts on the model's request and is not updated while it is left out: start it from zero
      self.accel_boost.reset()
      # Use the strict 8 m/s^3 rate through zero AND braking: no slower second
      # stage that postpones an ordinary model brake relative to Autospeed.
      self.combined_entry_easing = (self.combined_speed.acceleration_allowed and switch.model_controls_speed
                                   and switch.blending and sm['modelV2'].action.desiredAcceleration < 0)
    stop_braking = decision.stop_braking and sm['modelV2'].action.desiredAcceleration < 0
    if stop_braking and not self.combined_stop_braking and not reset_state:
      # Every new strict/confirmed firm stop starts from coasting or existing braking,
      # even long after a hand-back. Bound the remaining soft-brake transition.
      self.model_switch_prev_a = min(self.model_switch_prev_a, 0.)
      self.model_switch_blending = self.combined_stop_easing = True
    self.combined_stop_braking = stop_braking
    if decision.hard:
      self.model_switch_blending = False
      self.combined_stop_easing = self.combined_entry_easing = False
    elif not decision.model_controls_speed:
      self.combined_stop_easing = self.combined_entry_easing = False
    self.hold_stop = decision.hold_stop
    self.combined_speed.applied(self.model_controls_speed)

  def _recover_model_speed(self, sm, reset_state, target, model_accel, curve_offset, mpc_source, previous):
    """Raise only a nonbraking Autospeed candidate; all other candidates still take the minimum.

    Share SpeedGuard's current-frame explanations, not its alert/allowance timer.
    Enter beyond 3 mph after continuously clear inputs; fade toward the 1 mph exit.
    Safety exits revoke this frame, including during arrival or re-admission.
    """
    recovering = getattr(self, 'speed_recovering', False)
    self.speed_recovering = False
    cs = sm['carState']
    long_active = not reset_state and self.CP.openpilotLongitudinalControl and sm['selfdriveState'].enabled
    target_prev = getattr(self, 'speed_recovery_target', None)
    fresh_target = math.isfinite(target) and target_prev is not None and abs(target - target_prev) > speed_guard.TARGET_INCREASE_V
    if not long_active or target - cs.vEgo <= speed_guard.RESOLVED_V or fresh_target:
      self.speed_recovery_saturated = False
    # A target change is not a veto: retain earned clearance and active recovery.
    # A lower target immediately reduces the scheduled ceiling (or resolves the
    # deficit); braking and every other gate below still revoke this frame.
    if math.isfinite(target):
      self.speed_recovery_target = target
    if (self.combined_speed.enabled or not self.model_controls_speed
        or not getattr(self, 'speed_recovery_enabled', False)):
      self.speed_recovery_clear_s = 0.
      return model_accel
    try:
      override = bool(sm['carControl'].cruiseControl.override)
    except KeyError:
      self.speed_recovery_clear_s = 0.
      return model_accel  # Missing driver intent cannot authorize recovery.
    inputs = arbiter_inputs(sm, not reset_state, self.mpc.crash_cnt > 0, self.combined_speed.evidence,
                           self.model_valid, self.combined_mpc_valid, nonmodel_target=target)
    turn_limit = limit_accel_in_turns(cs.vEgo, cs.steeringAngleDeg - sm['vehicleParameters'].angleOffsetDeg, self.CP)
    guard_inputs = speed_guard.GuardInputs(
      long_active=long_active,
      v_ego=cs.vEgo, a_ego=cs.aEgo, base_target=target, base_source=TARGET_SOURCE_NAMES.get(self.source, 'unknown'),
      a_final=model_accel, model_in=True, backing=arb_backing(inputs), combined_active=False,
      mpc_lead=(mpc_source in (LongitudinalPlanSource.lead0, LongitudinalPlanSource.lead1)
                and any(getattr(sm['radarState'], name).present for name in ('leadOne', 'leadTwo'))),
      lead_guard=inputs.lead_reason or closing_lead(sm), lead_stopped_close=inputs.lead_stopped_close,
      base_is_curve_cap=self.source in CAP_SOURCES, base_is_limit_cap=self.source == TargetSource.speedLimitAssist,
      curve_offset=curve_offset, turn_accel_limit=turn_limit, hold_stop=self.hold_stop, standstill=cs.standstill,
      inputs_healthy=(inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
                      and all(service_ok(sm, name) for name in ('carControl', 'carState', 'controlsState', 'selfdriveState', 'vehicleParameters'))),
      gas_pressed=cs.gasPressed, brake_pressed=cs.brakePressed,
      override=override, force_decel=sm['controlsState'].forceDecel)
    reasons = self.speed_guard._reasons(guard_inputs, progress=False)
    if recovering and speed_guard.Reason.ACTUATOR_SATURATION in reasons:
      self.speed_recovery_saturated = True
    # The floors tolerate only float32 serialization roundoff (1 micrometre/s).
    if (not guard_inputs.long_active
        or not all(math.isfinite(v) for v in (target, cs.vEgo, cs.aEgo, model_accel, curve_offset, previous, turn_limit, self.a_cruise))
        or cs.vEgo + 1e-6 < SPEED_RECOVERY_MIN_EGO or target + 1e-6 < SPEED_RECOVERY_MIN_TARGET
        or inputs.model_should_stop or inputs.model_accel < SPEED_RECOVERY_BRAKE_ACCEL or model_accel < SPEED_RECOVERY_BRAKE_ACCEL
        or reasons or getattr(self, 'speed_recovery_saturated', False)):
      self.speed_recovery_clear_s = 0.
      return model_accel
    self.speed_recovery_clear_s = min(SPEED_RECOVERY_CLEAR_S, getattr(self, 'speed_recovery_clear_s', 0.) + self.dt)
    if self.speed_recovery_clear_s + 1e-9 < SPEED_RECOVERY_CLEAR_S:
      return model_accel
    deficit = target - cs.vEgo
    threshold = speed_guard.RESOLVED_V if recovering else SPEED_RECOVERY_DEFICIT
    if deficit <= threshold:
      if recovering:
        self.speed_recovery_clear_s = 0.
      return model_accel
    # The near region contains a small maintenance excursion, including re-entry
    # at 3 mph. Beyond 8 mph use the profile-scaled cruise cap and cruise ramp.
    # Smoothstep joins the two regimes without a slope discontinuity.
    blend = float(np.clip((deficit - SPEED_RECOVERY_NEAR_DEFICIT) /
                          (SPEED_RECOVERY_FULL_DEFICIT - SPEED_RECOVERY_NEAR_DEFICIT), 0., 1.))
    blend = blend * blend * (3. - 2. * blend)
    cruise_cap = get_max_accel(cs.vEgo)
    scale = (RECOVERY_FAR_SCALE.get(personality_index(sm["selfdriveState"].personality), .5)
             if getattr(self, "personality_speed_offset", False) else 1.)
    cruise_jerk = float(np.interp(cs.vEgo, J_CRUISE_BP, J_CRUISE_VALS))
    ceiling = SPEED_RECOVERY_NEAR_ACCEL + blend * scale * (cruise_cap - SPEED_RECOVERY_NEAR_ACCEL)
    jerk = SPEED_RECOVERY_JERK + blend * (cruise_jerk - SPEED_RECOVERY_JERK)
    # Fade the recovery ceiling across the existing 3-to-1 mph hysteresis band.
    # It meets zero at the exit, rather than carrying a cruise-sized command into
    # a hand-back. The model itself is never capped. No shaping survives a veto.
    fraction = min(1., max(0., (deficit - speed_guard.RESOLVED_V) /
                              (SPEED_RECOVERY_DEFICIT - speed_guard.RESOLVED_V)))
    bounded = min(self.a_cruise, get_max_accel(cs.vEgo), turn_limit, ceiling * fraction, previous + jerk * self.dt)
    self.speed_recovering = bounded > model_accel
    if recovering and not self.speed_recovering:
      self.speed_recovery_clear_s = 0.
    return max(model_accel, bounded)

  def _explain_and_guard(self, sm, reset_state: bool, base_target: float, candidates, winner: str, limiter: str, mpc_lead: bool,
                         lead_guard: bool, curve_offset: float, turn_accel_limit: float) -> None:
    """device-patch speed-guard: publish why the final acceleration is what it is, and run the no-silent-slowdown guard
    on it. Runs after the final selection; the guard's `recover` is applied by the arbiter on the next frame."""
    if not hasattr(self, 'speed_guard'):  # fixtures that build the planner without __init__
      self.speed_guard = speed_guard.SpeedGuard()
    if not hasattr(self, 'guard'):
      self.guard = speed_guard.IDLE
    combined = self.combined_speed
    decision = combined.output if self.combined_active else None
    inputs = combined.inputs
    backing = decision.backing if decision is not None else arb_backing(combined.inputs) if combined.inputs is not None else None
    if not self.combined_active and self.model_controls_speed:
      # Autospeed: the model is always in; classify its request on the same evidence the arbiter would see
      try:
        inputs = arbiter_inputs(sm, not reset_state, self.fcw, combined.evidence, self.model_valid,
                                getattr(self, 'combined_mpc_valid', True))
        backing = arb_backing(inputs)
      except (KeyError, AttributeError):
        backing = Backing.REQUEST
    backing = backing if backing is not None else Backing.NONE
    # A map/junction-backed refusal is an arbiter decision, not an uncertain
    # model slowdown. It does not excuse an unrelated failure to make progress.
    evidence_refusal = decision is not None and decision.suppressed and not self.model_controls_speed
    # Only an unresolved model request belongs to the no-evidence classification.
    would = arb_backing(inputs) if self.combined_active and inputs is not None and not self.model_controls_speed else backing
    request_pending = (not evidence_refusal and would not in CREDIBLE and would is not Backing.NONE
                       and inputs is not None and inputs.model_accel < 0.)
    uncorroborated = (not evidence_refusal and backing in (Backing.STRICT_STOP, Backing.DEVELOPING)
                      and inputs is not None and not inputs.lead_reason
                      and inputs.map_evidence is not MapEvidence.CONTROL_AHEAD)
    cs = sm['carState']
    try:
      override = bool(sm['carControl'].cruiseControl.override)
    except KeyError:
      override = False
    authority, retained = final_limiter.FinalLimiter.authority(self.model_controls_speed, self.combined_active, backing)
    self.final_limiter = final_limiter.FinalLimiter(
      base_target=float(base_target), base_source=getattr(self, 'source', TargetSource.cruise), candidates=list(candidates), winner=winner,
      limiter=limiter, stop_owner=next((c.kind for c in candidates if c.should_stop), final_limiter.NONE),
      model_valid=bool(self.model_valid), radar_valid=radar_ok(sm), mpc_valid=bool(getattr(self, 'combined_mpc_valid', True)),
      plan_valid=bool(inputs.plan_valid) if inputs is not None else True, model_authority=authority, model_retained=retained,
      model_refused=bool(evidence_refusal),
      lead_guard_remaining=float(self.combined_lead_guard_remaining), lead_brake_remaining=float(self.combined_lead_brake_remaining),
      recovering=bool(getattr(self, 'combined_recovering', False) or getattr(self, 'speed_recovering', False)), blending=bool(self.model_switch_blending),
      guard_recovery=bool(self.guard.recovery), a_final=float(self.output_a_target))
    self.guard = self.speed_guard.update(speed_guard.GuardInputs(
      long_active=not reset_state and bool(self.CP.openpilotLongitudinalControl), v_ego=float(cs.vEgo), a_ego=float(cs.aEgo),
      base_target=float(base_target), base_source=TARGET_SOURCE_NAMES.get(self.source, 'unknown'), base_is_curve_cap=self.source in CAP_SOURCES,
      base_is_limit_cap=self.source == TargetSource.speedLimitAssist,
      a_final=float(self.output_a_target),
      model_in=bool(self.model_controls_speed), backing=backing, combined_active=bool(self.combined_active),
      mpc_lead=mpc_lead, lead_guard=lead_guard, lead_stopped_close=bool(inputs.lead_stopped_close) if inputs is not None else False,
      curve_offset=float(curve_offset), turn_accel_limit=turn_accel_limit, hold_stop=bool(self.hold_stop),
      go=bool(decision.go) if decision is not None else False, standstill=bool(cs.standstill),
      inputs_healthy=self.final_limiter.inputs_healthy, gas_pressed=bool(cs.gasPressed), brake_pressed=bool(cs.brakePressed), override=override,
      force_decel=bool(sm['controlsState'].forceDecel), uncorroborated_stop=uncorroborated,
      recovering_ramp=bool(getattr(self, 'combined_recovering', False) or getattr(self, 'speed_recovering', False)), request_pending=bool(request_pending),
      clearance=bool(inputs.guard_clearance) if inputs is not None else False))
    events = getattr(self, 'events_sp', None)
    if events is not None and hasattr(events, 'add'):
      if self.guard.alert:
        events.add(custom.OnroadEventSP.EventName.speedBelowTarget)
      if self.guard.uncertain_active:
        events.add(custom.OnroadEventSP.EventName.uncertainStop)

  def update(self, sm):
    LongitudinalPlannerSP.update(self, sm)

    v_ego = sm['carState'].vEgo
    personality = sm['selfdriveState'].personality
    v_cruise_kph = min(sm['carState'].vCruise, V_CRUISE_MAX)
    v_cruise = v_cruise_kph * CV.KPH_TO_MS
    if sm['controlsState'].forceDecel:
      v_cruise = 0.0

    long_control_off = sm['controlsState'].longControlState == LongCtrlState.off

    # Reset current state when not engaged, or user is controlling the speed
    reset_state = long_control_off if self.CP.openpilotLongitudinalControl else not sm['selfdriveState'].enabled
    # PCM cruise speed may be updated a few cycles later, check if initialized
    v_cruise_initialized = sm['carState'].vCruise != V_CRUISE_UNSET
    reset_state = reset_state or not v_cruise_initialized
    self.model_valid = service_ok(sm, 'modelV2')  # device-patch combined-speed

    self._update_model_controls_speed(sm, v_ego, reset_state)

    if reset_state or not self.model_controls_speed or self.combined_speed.enabled:
      self.speed_recovering = False
      self.speed_recovery_clear_s = 0.
    if reset_state:
      self.speed_recovery_saturated = False
      self.speed_recovery_target = None
      self.model_switch_blending = False
      self.combined_recovering = self.combined_entry_easing = False
      self.v_desired_filter.x = v_ego
      self.output_a_target = np.clip(sm['carState'].aEgo, ACCEL_MIN, ACCEL_MAX)
      self.a_cruise = self.output_a_target
      self.accel_boost.reset()
      if self.combined_active:
        self.combined_stock_boost.reset()
      self.curve_speed.reset()

    # Prevent divergence, smooth in current v_ego
    self.v_desired_filter.x = max(0.0, self.v_desired_filter.update(v_ego))

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    # Get new v_cruise and a_target from Smart Cruise Control and Speed Limit Assist
    prev_output_a_target = self.output_a_target  # the cruise law's lower bound, before update_targets reseeds it
    v_cruise, self.output_a_target = LongitudinalPlannerSP.update_targets(self, sm, self.v_desired_filter.x, self.output_a_target, v_cruise)

    self.mpc.set_weights(prev_accel_constraint, personality=personality)
    if self.CP.openpilotLongitudinalControl:
      self.mpc.set_cur_state(self.v_desired_filter.x, self.output_a_target)
      self.mpc.update(sm['modelV2'], sm['radarState'], personality=personality)
    else:
      self.mpc.set_cur_state(v_ego, sm['carState'].aEgo)
      self.mpc.update(None, sm['radarState'], personality=personality)

    self.combined_mpc_valid = (getattr(self.mpc, 'solution_status', 0) == 0 and getattr(self.mpc, 'solve_valid', True)
                               and all(np.all(np.isfinite(a)) for a in (self.mpc.v_solution, self.mpc.a_solution, self.mpc.j_solution)))
    self.v_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.v_solution)
    self.a_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.a_solution)
    self.j_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC[:-1], self.mpc.j_solution)

    # TODO counter is only needed because radar is glitchy, remove once radar is gone
    self.fcw = self.mpc.crash_cnt > 2 and not sm['carState'].standstill
    if self.fcw:
      cloudlog.info("FCW triggered")
    mpc_source = self.mpc.source  # device-patch speed-guard: the MPC's own source, before the minimum overwrites it

    curve_offset = self.curve_speed.update(sm['modelV2'], sm['vehicleParameters'].roll)
    # device-patch combined-speed: after the solve, so the arbiter sees this cycle's collision warning
    self._arbitrate_model_controls_speed(sm, v_ego, reset_state, fcw=self.mpc.crash_cnt > 0, nonmodel_target=v_cruise,
                                         curve_clear=(math.isfinite(curve_offset) and curve_offset >= 0.
                                                      and self.source not in CAP_SOURCES))

    # Save starting point for next iteration
    a_prev = self.output_a_target

    action_t =  self.CP.longitudinalActuatorDelay + DT_MDL
    output_a_target_mpc = get_accel_from_plan(self.v_desired_trajectory, self.a_desired_trajectory, CONTROL_N_T_IDX,
                                              action_t=action_t)
    output_should_stop_mpc = should_stop(v_ego, output_a_target_mpc)
    output_a_target_e2e = sm['modelV2'].action.desiredAcceleration + curve_offset
    output_should_stop_e2e = sm['modelV2'].action.shouldStop
    stock_model = output_a_target_e2e
    if self.combined_active and self.combined_speed.acceleration_allowed:
      stock_model = self.combined_stock_boost.update(sm, output_a_target_e2e, curve_offset)

    # Combined's continuous OFF ceiling also feeds retained lead braking.
    if sm['modelV2'].action.desiredAcceleration < SPEED_RECOVERY_BRAKE_ACCEL:
      stock_model = min(sm['modelV2'].action.desiredAcceleration, stock_model)

    min_accel = A_FORCE_DECEL_MIN if sm['controlsState'].forceDecel else A_CRUISE_MIN
    turn_accel_limit = math.inf  # device-patch speed-guard
    if self.model_controls_speed:
      max_accel = ACCEL_MAX
    else:
      steer_angle_without_offset = sm['carState'].steeringAngleDeg - sm['vehicleParameters'].angleOffsetDeg
      turn_accel_limit = limit_accel_in_turns(v_ego, steer_angle_without_offset, self.CP)
      max_accel = min(get_max_accel(v_ego), turn_accel_limit)
      if self.source != TargetSource.cruise:
        min_accel = min(min_accel, A_CRUISE_MIN_SPEED_CAP)
    self.a_cruise = get_cruise_accel(v_cruise, v_ego, self.a_cruise, prev_output_a_target, self.dt, max_accel, min_accel)
    cruise_should_stop = should_stop(v_ego, self.a_cruise)

    if self.combined_active:
      # Nonfinite solver/action values are not candidates; retain every available finite brake.
      output_a_target_mpc = output_a_target_mpc if math.isfinite(output_a_target_mpc) else 0.
      output_a_target_e2e = output_a_target_e2e if math.isfinite(output_a_target_e2e) else 0.

    # device-patch speed-guard: every candidate carries its kind for the final-limiter explanation
    candidates = [(output_a_target_mpc, self.mpc.source, output_should_stop_mpc, final_limiter.MPC),
                  (self.a_cruise, LongitudinalPlanSource.cruise, cruise_should_stop, final_limiter.CRUISE)]

    remaining = getattr(self, 'combined_lead_guard_remaining', 0.)
    rate = lead_closing_speed(sm) if self.combined_active else None
    if self.combined_active and not reset_state:
      qualifying = closing_lead(sm) or (remaining > 1e-6 and closing_lead(sm, retaining=True))
      hold = COMBINED_LEAD_TRACK_HOLD if rate is not None else COMBINED_LEAD_LOST_HOLD
      self.combined_lead_guard_remaining = hold if qualifying else max(0., min(remaining, hold) - self.dt)
    else:
      self.combined_lead_guard_remaining = 0.
    lead_guard = self.combined_lead_guard_remaining > 1e-6
    if lead_guard:
      # OFF boost is nonnegative for every filter history. Bound by the raw
      # candidate, independently of ON's authority-dependent boost resets.
      raw_model = output_a_target_e2e
      target = min(raw_model, 0.) if math.isfinite(raw_model) else 0.
      comfort = max(target, prev_output_a_target - MODEL_SWITCH_JERK * self.dt) if prev_output_a_target > 0. else target
      bound = min(comfort, raw_model) if math.isfinite(raw_model) else target
      if rate is not None and rate <= .3 and not closing_lead(sm):
        # Outside the original entry envelope: approach 0.15 m/s closing without
        # overshooting it and cycling between model braking and positive cruise.
        settling = max(bound, -max(0., rate - .15))
        bound = min(settling, prev_output_a_target + MODEL_SWITCH_JERK * self.dt)
      source = self.mpc.source if self.mpc.source in (LongitudinalPlanSource.lead0, LongitudinalPlanSource.lead1) else LongitudinalPlanSource.e2e
      candidates.append((bound, source, output_should_stop_e2e, final_limiter.LEAD_GUARD))

    # Corroborated braking outside the urgent envelope uses its own release timer.
    # A single noisy quiet frame must not alternate a brake with positive cruise.
    # Use the same quiet-track / loss holds and taper; leave the urgent guard intact.
    brake_remaining = getattr(self, 'combined_lead_brake_remaining', 0.)
    if self.combined_active and not reset_state and sm['modelV2'].action.desiredAcceleration < 0.:
      brake_hold = COMBINED_LEAD_TRACK_HOLD if rate is not None else COMBINED_LEAD_LOST_HOLD
      self.combined_lead_brake_remaining = (brake_hold if self.combined_speed.lead_braking
                                            else max(0., min(brake_remaining, brake_hold) - self.dt))
    else:
      self.combined_lead_brake_remaining = 0.
    lead_brake = self.combined_lead_brake_remaining > 1e-6
    if lead_brake and not lead_guard:
      raw_brake = min(output_a_target_e2e, sm['modelV2'].action.desiredAcceleration, 0.)
      # Outside the urgent envelope, use the ordinary entry ramp and OFF ceiling.
      # Confirmed closure must never receive positive acceleration.
      bound = min(max(raw_brake, prev_output_a_target - COMBINED_STOP_JERK * self.dt), stock_model, 0.)
      if self.combined_speed.output.hard or not self.combined_speed.acceleration_allowed:
        bound = raw_brake
      if rate is not None and rate <= .3:
        settling = max(bound, -max(0., rate - .15))
        bound = min(settling, prev_output_a_target + MODEL_SWITCH_JERK * self.dt)
      candidates.append((bound, LongitudinalPlanSource.e2e, output_should_stop_e2e, final_limiter.LEAD_BRAKE))

    if self.model_controls_speed:
      if self.combined_active and not self.combined_speed.acceleration_allowed:
        # Do not feed invalid plans into the boost filters or let curve offsets erase an available brake.
        raw = sm['modelV2'].action.desiredAcceleration
        output_a_target_e2e = min(output_a_target_e2e, raw if math.isfinite(raw) else 0., 0.)
        self.accel_boost.reset()
      else:
        output_a_target_e2e = self.accel_boost.update(sm, output_a_target_e2e, curve_offset)
      if self.combined_active and (self.combined_speed.output.hard or self.combined_speed.output.stop_braking):
        # Boost/curve history must not erase a strict/confirmed brake before its bounded easing.
        raw_brake = sm['modelV2'].action.desiredAcceleration
        if math.isfinite(raw_brake):
          output_a_target_e2e = min(output_a_target_e2e, raw_brake)
      if self.combined_active and not self.model_valid:
        # device-patch combined-speed: an invalid or stale model may brake, never accelerate
        output_a_target_e2e = min(output_a_target_e2e, 0.0)
      if self.model_switch_blending:
        # just switched on: bring the model's braking in gradually. Only the model's request is held back;
        # braking for a lead car is never delayed.
        jerk = COMBINED_STOP_JERK if self.combined_active and (self.combined_stop_easing or self.combined_entry_easing) else MODEL_SWITCH_JERK
        floor = self.model_switch_prev_a - jerk * self.dt
        eased_e2e = max(output_a_target_e2e, floor)
        if self.combined_active and (self.combined_entry_easing or self.combined_stop_easing):
          # Safety wins when the 8 m/s^3 comfort ramp would brake later than
          # Autospeed. Its continuous boost history bounds the exception, rather
          # than resetting the filter and snapping to the raw request.
          eased_e2e = min(eased_e2e, stock_model)
        self.model_switch_blending = eased_e2e != output_a_target_e2e
        output_a_target_e2e = eased_e2e
      output_a_target_e2e = self._recover_model_speed(sm, reset_state, v_cruise, output_a_target_e2e,
                                                       curve_offset, mpc_source, prev_output_a_target)
      # Preserve braking beyond the recovery dither band after all adjustments,
      # before the minimum with cruise/MPC. Keep recovery and easing inside the band.
      raw_model_accel = sm['modelV2'].action.desiredAcceleration
      if raw_model_accel < SPEED_RECOVERY_BRAKE_ACCEL:
        output_a_target_e2e = min(raw_model_accel, output_a_target_e2e)
      candidates.append((output_a_target_e2e, LongitudinalPlanSource.e2e, output_should_stop_e2e, final_limiter.MODEL))
    else:
      self.speed_recovery_clear_s = 0.  # No earned clearance across a model bypass.
    if self.combined_active and not self.model_controls_speed and math.isfinite(curve_offset) and curve_offset < 0.:
      # Curve braking is independent of the model's speed authority. Preserve its
      # offset only: neither refused model drag nor its stop flag may leak back in.
      curve_brake = min(curve_offset, 0.)
      candidates.append((curve_brake, LongitudinalPlanSource.e2e, should_stop(v_ego, curve_brake), final_limiter.CURVE))
    if self.hold_stop:
      # device-patch combined-speed: a held stop (mapped stop sign until the driver goes, stopped lead close ahead)
      # stays whoever has the speed, so a hand-back to cruise cannot set off
      candidates.append((HOLD_STOP_ACCEL, LongitudinalPlanSource.e2e, True, final_limiter.HOLD_STOP))

    output_a_target, self.mpc.source, _, winner = min(candidates, key=lambda c: c[0])
    limiter = final_limiter.LIMIT_NONE  # device-patch speed-guard: what bounds the winner after the minimum
    if self.model_switch_blending and not self.model_controls_speed:
      # just switched off: the model's braking went away, so let the acceleration rise gradually. This only ever
      # asks for less acceleration than the plan, never less braking.
      eased = min(output_a_target, self.model_switch_prev_a + MODEL_SWITCH_JERK * self.dt)
      self.model_switch_blending = eased != output_a_target
      limiter = final_limiter.LIMIT_HANDBACK if eased != output_a_target else limiter
      output_a_target = eased
    if self.combined_active and not self.combined_speed.acceleration_allowed:
      # Applies to cruise as well as model/MPC, after easing: degraded inputs never propel the vehicle.
      limiter = final_limiter.LIMIT_INVALID if output_a_target > 0. else limiter
      output_a_target = min(output_a_target, 0.)
      self.combined_recovering = True
    elif lead_guard or lead_brake:
      self.combined_recovering = True  # ease the release too; no acceleration jump after a dropout
    elif getattr(self, 'combined_recovering', False):
      # Restore acceleration from the value actually sent, never the cruise state that ran ahead while inhibited.
      eased = min(output_a_target, prev_output_a_target + MODEL_SWITCH_JERK * self.dt)
      self.combined_recovering = eased != output_a_target
      limiter = final_limiter.LIMIT_RECOVERY if eased != output_a_target else limiter
      output_a_target = eased
    self.output_should_stop = any(should_stop for _, _, should_stop, _ in candidates)
    self.output_a_target = np.clip(output_a_target, ACCEL_MIN, ACCEL_MAX)
    self.model_switch_prev_a = float(self.output_a_target)

    self.v_desired_filter.x = self.v_desired_filter.x + self.dt * (self.output_a_target + a_prev) / 2.0

    # device-patch speed-guard: explain the final acceleration and watch for a silent slowdown, after the selection
    self._explain_and_guard(sm, reset_state, v_cruise, [final_limiter.Candidate(kind, float(a), bool(stop)) for a, _, stop, kind in candidates],
                            winner, limiter,
                            mpc_lead=mpc_source in (LongitudinalPlanSource.lead0, LongitudinalPlanSource.lead1) and bool(sm['radarState'].leadOne.present),
                            lead_guard=lead_guard or lead_brake, curve_offset=float(curve_offset), turn_accel_limit=turn_accel_limit)

  def publish(self, sm, pm):
    plan_send = messaging.new_message('longitudinalPlan')

    plan_send.valid = sm.all_checks()

    longitudinalPlan = plan_send.longitudinalPlan
    longitudinalPlan.modelMonoTime = sm.logMonoTime['modelV2']
    longitudinalPlan.processingDelay = (plan_send.logMonoTime - sm.logMonoTime['modelV2']) / 1e9
    longitudinalPlan.solverExecutionTime = self.mpc.solve_time

    longitudinalPlan.speeds = self.v_desired_trajectory.tolist()
    longitudinalPlan.accels = self.a_desired_trajectory.tolist()
    longitudinalPlan.jerks = self.j_desired_trajectory.tolist()

    longitudinalPlan.hasLead = sm['radarState'].leadOne.present
    longitudinalPlan.longitudinalPlanSource = self.mpc.source
    longitudinalPlan.fcw = self.fcw

    longitudinalPlan.aTarget = float(self.output_a_target)
    longitudinalPlan.shouldStop = bool(self.output_should_stop)
    longitudinalPlan.allowBrake = True

    pm.send('longitudinalPlan', plan_send)

    # only where openpilot controls the speed, as the on-device set speed colour. device-patch combined-speed: the
    # arbiter's choice is published in combinedSpeed, not here; this stays the Legacy setting as the planner applies it
    model_speed_off = (not self.model_controls_speed and self.CP.openpilotLongitudinalControl
                       and not (self.combined_speed.enabled and self.legacy_off))
    self.publish_longitudinal_plan_sp(sm, pm, model_speed_off=model_speed_off)
