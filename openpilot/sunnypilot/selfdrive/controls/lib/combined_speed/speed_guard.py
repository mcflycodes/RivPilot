"""A backstop for unexplained speed deficits, not a braking admission gate.

After >3 mph deficit for >5 s, alert unless fresh positive clearance and healthy
nonbraking evidence permit a handback. Every braking admission remains available.
Recovery is cancelled immediately when clearance is lost or a slowing reason appears.
No renewable refusal timer exists. Uncorroborated strict/developing stops are announced
without ever expiring the brake. Alert episode identity is carried
through alert selection to soundd, where a selected episode starts its chime once.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import math
import secrets

from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import CREEP_V, PLANNER_DT, Backing

DEFICIT_MPH = 3.0  # the deficit threshold
DEFICIT_V = DEFICIT_MPH * CV.MPH_TO_MS  # 1.34 m/s
DEFICIT_S = 5.0  # an unexplained deficit longer than this is a silent slowdown
RESOLVED_MPH = 1.0  # the deficit is resolved within this of the target (the "track +/-1 mph" acceptance)
RESOLVED_V = RESOLVED_MPH * CV.MPH_TO_MS
PROGRESS_ACCEL = 0.2  # m/s^2: the planner is accelerating towards the target this frame
PROGRESS_RATE = 0.1  # m/s^2: the measured speed trend over PROGRESS_WINDOW_S that counts as progress
PROGRESS_WINDOW_S = 1.0
ALLOWANCE_RAMP_ACCEL = 0.3  # m/s^2: the cruise ramp expected to close the deficit after engage or a target increase
ALLOWANCE_MIN_S = 5.0
ALLOWANCE_MAX_S = 30.0
TARGET_INCREASE_V = 0.5  # m/s: a base-target rise that restarts the progress allowance
LIMIT_TRANSITION_S = 5.0  # s after the base target fell: the truck is slowing to a new cap
EXPLAINED_RESET_S = 1.0  # s of continuous explanation that ends an unexplained count (a flickering track does not)
RECOVERY_ALERT_S = 5.0  # s of recovery without progress before the alert
SATURATION_ACCEL = 0.3  # m/s^2 commanded above measured ...
SATURATION_S = 2.0  # ... for this long: the truck is not delivering (grade, load); not the planner's doing
NO_MOTION_S = 5.0  # s after a confirmed go without the truck moving
CHIME_S = 1.0  # the alert's chime plays for the first second of an episode (soundd plays a single-shot sound once)
CURVE_OFFSET_ACCEL = -0.05  # m/s^2: the model's curve offset is slowing the truck
TURN_ACCEL_LIMIT = PROGRESS_ACCEL  # the cruise law's grip budget in a turn leaves less than this: a curve cap
SESSION_NONCE = secrets.randbits(64)  # one identity per plannerd process; counters may restart
FRAMES = round(1. / PLANNER_DT)


class State(Enum):
  IDLE = "idle"
  EXPLAINED = "explained"
  WATCHING = "watching"
  RECOVERING = "recovering"
  ALERTING = "alerting"
  NO_MOTION = "noMotion"


class Reason(Enum):  # the capnp SpeedGuard.Reason names
  LEAD_CONSTRAINT = "leadConstraint"
  CURVE_CAP = "curveCap"
  LIMIT_TRANSITION = "limitTransition"
  IDENTIFIED_CONTROL = "identifiedControl"
  DRIVER_ACTION = "driverAction"
  FORCED_SLOWDOWN = "forcedSlowdown"
  DEGRADED_INPUTS = "degradedInputs"
  ACTUATOR_SATURATION = "actuatorSaturation"
  BOUNDED_RECOVERY = "boundedRecovery"
  CREDIBLE_STOP = "credibleStop"
  STANDSTILL = "standstill"
  HOLD = "hold"
  PROGRESS_ALLOWANCE = "progressAllowance"


@dataclass(frozen=True, slots=True)
class GuardInputs:
  long_active: bool  # openpilot is controlling the speed
  v_ego: float
  a_ego: float
  base_target: float  # m/s: the effective base target; <= 0 or non-finite means none
  base_source: str  # LongitudinalPlanSource name of the cap that set it
  a_final: float  # m/s^2: the acceleration the planner sends this frame
  model_in: bool  # the model's request is in the planner's minimum
  backing: Backing  # what backs the model's authority (NONE when it is not in)
  combined_active: bool  # the arbiter decides: recovery is possible
  mpc_lead: bool  # the MPC candidate follows a lead
  lead_guard: bool  # the closing-lead guard or the corroborated lead brake is active
  base_is_curve_cap: bool = False  # planner compares capnp enum values, not display names
  base_is_limit_cap: bool = False  # only a binding SLA cap can explain a limit transition
  lead_stopped_close: bool = False
  curve_offset: float = 0.  # the model's curve offset this frame
  turn_accel_limit: float = math.inf  # the cruise law's grip budget in the current turn (model out)
  hold_stop: bool = False
  go: bool = False  # a confirmed release or departure is published
  standstill: bool = False
  inputs_healthy: bool = True
  gas_pressed: bool = False
  brake_pressed: bool = False
  override: bool = False  # the driver overrides the speed
  force_decel: bool = False
  uncorroborated_stop: bool = False  # strict or developing model stop with no mapped control and no lead
  recovering_ramp: bool = False  # the planner's own acceleration ramp (after a hold, an inhibition, a hand-back)
  clearance: bool = False  # positive current-frame clearance AND no model braking request
  request_pending: bool = False  # diagnostic only: an unbacked request never extends recovery


@dataclass(frozen=True, slots=True)
class GuardOutput:
  state: State = State.IDLE
  deficit: float = 0.
  deficit_s: float = 0.  # unexplained deficit time
  reasons: tuple[Reason, ...] = ()
  alert: bool = False
  chime: bool = False
  uncertain_stop: bool = False  # raw current-frame classification
  uncertain_active: bool = False  # debounced visual/sound episode; diagnostic only
  recovery: bool = False  # cruise authority restored in this episode
  recover: bool = False  # the arbiter input: expedite a cleared, nonbraking handback
  episodes: int = 0
  session_nonce: int = field(default_factory=lambda: SESSION_NONCE)
  uncertain_episodes: int = 0
  allowance_remaining: float = 0.
  no_motion_s: float = 0.

  def publish(self, msg) -> None:
    """Fill longitudinalPlanSP.speedGuard."""
    msg.state = self.state.value
    msg.deficit = _finite(self.deficit)
    msg.deficitSeconds = _finite(self.deficit_s)
    wire = msg.init("reasons", len(self.reasons))
    for i, reason in enumerate(self.reasons):
      wire[i] = reason.value
    msg.alert = bool(self.alert)
    msg.chime = bool(self.chime)
    msg.uncertainStop = bool(self.uncertain_active)
    msg.uncertainEpisodes = self.uncertain_episodes
    msg.recovery = bool(self.recovery)
    msg.episodes = int(self.episodes)
    msg.sessionNonce = self.session_nonce
    msg.allowanceRemaining = _finite(self.allowance_remaining)
    msg.noMotionSeconds = _finite(self.no_motion_s)


IDLE = GuardOutput()


@dataclass(slots=True)
class SpeedGuard:
  state: State = State.IDLE
  unexplained_frames: int = 0
  explained_frames: int = 0
  # Preserve the original control timer: alert-only allowance accounting must
  # never advance recovery eligibility or change the next arbitration.
  recovery_unexplained_frames: int = 0
  recovery_explained_frames: int = 0
  uncertain_episodes: int = 0
  uncertain_active: bool = False
  uncertain_clear_frames: int = 0
  allowance_frames: int = 0  # the bounded progress allowance left
  recovery: bool = False
  recovery_frames: int = 0  # frames since recovery began without progress
  alert_frames: int = 0  # frames the alert has been shown this episode
  no_motion_frames: int = 0
  no_motion_alerted: bool = False
  episodes: int = 0
  episode_active: bool = False
  limit_transition_frames: int = 0
  saturation_frames: int = 0
  long_active_prev: bool = False
  base_target_prev: float = 0.
  speeds: deque = field(default_factory=lambda: deque(maxlen=FRAMES + 1))
  output: GuardOutput = IDLE

  def reset(self) -> None:
    episodes, uncertain_episodes = self.episodes, self.uncertain_episodes
    self.__init__()
    self.episodes, self.uncertain_episodes = episodes, uncertain_episodes

  def update(self, inputs: GuardInputs) -> GuardOutput:
    if not inputs.long_active:
      if self.state is not State.IDLE and self.state is not State.EXPLAINED:
        self._log_resolution("openpilot stopped controlling the speed", inputs)
      self.reset()
      self.output = GuardOutput(episodes=self.episodes, uncertain_episodes=self.uncertain_episodes)
      return self.output
    target_ok = math.isfinite(inputs.base_target) and inputs.base_target > 0. and math.isfinite(inputs.v_ego)
    deficit = inputs.base_target - inputs.v_ego if target_ok else 0.
    engaged = not self.long_active_prev
    self.long_active_prev = True
    self.speeds.append(inputs.v_ego)
    # the bounded progress allowance restarts on engage and on a base-target increase; a drop starts a limit transition
    if engaged or (target_ok and inputs.base_target > self.base_target_prev + TARGET_INCREASE_V):
      self.allowance_frames = round(min(ALLOWANCE_MAX_S, max(ALLOWANCE_MIN_S, max(0., deficit) / ALLOWANCE_RAMP_ACCEL)) / PLANNER_DT)
    elif inputs.base_is_limit_cap and target_ok and inputs.base_target < self.base_target_prev - TARGET_INCREASE_V:
      self.limit_transition_frames = round(LIMIT_TRANSITION_S / PLANNER_DT)
    if not inputs.base_is_limit_cap:
      self.limit_transition_frames = 0  # A stalk-bound frame cannot inherit SLA evidence.
    self.base_target_prev = inputs.base_target if target_ok else self.base_target_prev
    trend = inputs.v_ego - self.speeds[0] if len(self.speeds) > FRAMES else 0.
    progress = inputs.a_final >= PROGRESS_ACCEL or trend >= PROGRESS_RATE * PROGRESS_WINDOW_S
    saturated = inputs.a_final >= PROGRESS_ACCEL and inputs.a_ego < inputs.a_final - SATURATION_ACCEL
    self.saturation_frames = self.saturation_frames + 1 if saturated else 0

    reasons = self._reasons(inputs, progress)
    self.limit_transition_frames = max(0, self.limit_transition_frames - 1)
    uncertain_stop = inputs.model_in and inputs.uncorroborated_stop
    # Debounce a flickering developing classification without delaying visibility.
    if uncertain_stop:
      if not self.uncertain_active:
        self.uncertain_episodes += 1
      self.uncertain_active = True
      self.uncertain_clear_frames = 0
    else:
      self.uncertain_clear_frames += 1
      if self.uncertain_clear_frames * PLANNER_DT >= EXPLAINED_RESET_S:
        self.uncertain_active = False
    driver = inputs.gas_pressed or inputs.brake_pressed or inputs.override
    in_deficit = deficit > DEFICIT_V

    # --- the confirmed-go / no-motion timeout (its own timer, the same alert) -------------------------------------------
    waiting = inputs.go and inputs.v_ego <= CREEP_V and not inputs.lead_stopped_close and not inputs.hold_stop and not driver
    self.no_motion_frames = self.no_motion_frames + 1 if waiting else 0
    if not waiting:
      self.no_motion_alerted = False
    no_motion = self.no_motion_frames * PLANNER_DT > NO_MOTION_S

    # --- the deficit episode ------------------------------------------------------------------------------------------
    unexplained = in_deficit and not reasons
    if unexplained:
      self.recovery_unexplained_frames += 1
      self.recovery_explained_frames = 0
    elif in_deficit:
      self.recovery_explained_frames += 1
      if self.recovery_explained_frames * PLANNER_DT >= EXPLAINED_RESET_S:
        self.recovery_unexplained_frames = 0
    real_reasons = [r for r in reasons if r not in (Reason.PROGRESS_ALLOWANCE, Reason.BOUNDED_RECOVERY)]
    if unexplained:
      self.unexplained_frames += 1
      self.explained_frames = 0
    elif in_deficit and real_reasons:
      self.explained_frames += 1
      if self.explained_frames * PLANNER_DT >= EXPLAINED_RESET_S:
        self.unexplained_frames = 0
    elif in_deficit:
      self.explained_frames = 0  # allowance pauses; it is not a real explanation
    if Reason.PROGRESS_ALLOWANCE in reasons:
      self.allowance_frames = max(0, self.allowance_frames - 1)
    resolved = deficit <= RESOLVED_V or driver
    if resolved and self.state in (State.WATCHING, State.RECOVERING, State.ALERTING):
      self._log_resolution("the driver acted" if driver else "the speed is back at the target", inputs)
    if resolved:
      self.episode_active = False
      self.unexplained_frames = self.explained_frames = 0
      self.recovery_unexplained_frames = self.recovery_explained_frames = 0
      self.recovery_frames = self.alert_frames = 0
      self.recovery = False
    elif self.state is State.ALERTING and real_reasons and self.explained_frames * PLANNER_DT >= EXPLAINED_RESET_S:
      self._log_resolution(f"explained by {', '.join(r.value for r in reasons)}", inputs)
      self.alert_frames = 0
      self.episode_active = False
    # No renewable refusal timer: each frame needs affirmative clearance. A new
    # reason or lost proof revokes recovery immediately, before the next arbitration.
    recovery_allowed = (inputs.combined_active and inputs.inputs_healthy and inputs.clearance
                        and not driver and not any(r not in (Reason.PROGRESS_ALLOWANCE, Reason.BOUNDED_RECOVERY)
                                                   for r in reasons))
    if not recovery_allowed:
      self.recovery = False
      self.recovery_frames = 0

    past_threshold = self.unexplained_frames * PLANNER_DT > DEFICIT_S
    recovery_threshold = self.recovery_unexplained_frames * PLANNER_DT > DEFICIT_S
    if recovery_threshold and not self.recovery and recovery_allowed:
      self.recovery = True
      self.recovery_frames = 0
      if not self.episode_active:
        self.episodes += 1
        self.episode_active = True
      cloudlog.warning(self._describe(deficit, inputs) + ": restoring cruise authority")
    elif self.recovery:
      self.recovery_frames = 0 if progress or not unexplained else self.recovery_frames + 1
    alerting_now = past_threshold and (not recovery_allowed or not self.recovery
                                       or (self.recovery and self.recovery_frames * PLANNER_DT > RECOVERY_ALERT_S))
    was_alerting = self.alert_frames > 0
    if alerting_now and not was_alerting:
      if not self.episode_active:
        self.episodes += 1
        self.episode_active = True
      cloudlog.warning(self._describe(deficit, inputs) + f", recovery {'failed' if self.recovery else 'not yet eligible'}: alerting the driver")
    if no_motion and not self.no_motion_alerted:
      self.no_motion_alerted = True
      self.episodes += 1
      cloudlog.warning(f"speed guard: confirmed go without motion for {self.no_motion_frames * PLANNER_DT:.1f} s: alerting the driver")
    # once shown, the alert stays until the episode resolves (speed back, driver, a second of explanation, disengage):
    # a reason flickering for a frame neither clears it nor restarts its chime
    deficit_alert = alerting_now or (was_alerting and past_threshold)
    self.alert_frames = self.alert_frames + 1 if deficit_alert else 0
    alert = deficit_alert or no_motion
    chime = ((deficit_alert and self.alert_frames * PLANNER_DT <= CHIME_S)
             or (no_motion and (self.no_motion_frames - round(NO_MOTION_S / PLANNER_DT)) * PLANNER_DT <= CHIME_S))

    if no_motion:
      state = State.NO_MOTION
    elif alert:
      state = State.ALERTING
    elif self.recovery:
      state = State.RECOVERING
    elif unexplained:
      state = State.WATCHING
    elif in_deficit:
      state = State.EXPLAINED
    else:
      state = State.IDLE
    self.state = state
    self.output = GuardOutput(state=state, deficit=deficit, deficit_s=self.unexplained_frames * PLANNER_DT, reasons=tuple(reasons),
                              alert=alert, chime=chime, uncertain_stop=uncertain_stop, uncertain_active=self.uncertain_active, recovery=self.recovery,
                              recover=self.recovery and recovery_allowed, episodes=self.episodes, uncertain_episodes=self.uncertain_episodes,
                              allowance_remaining=self.allowance_frames * PLANNER_DT, no_motion_s=self.no_motion_frames * PLANNER_DT)
    return self.output

  def _reasons(self, inputs: GuardInputs, progress: bool) -> list[Reason]:
    reasons = []
    if inputs.standstill or inputs.v_ego <= CREEP_V:
      reasons.append(Reason.STANDSTILL)
    if inputs.hold_stop:
      reasons.append(Reason.HOLD)
    if inputs.gas_pressed or inputs.brake_pressed or inputs.override:
      reasons.append(Reason.DRIVER_ACTION)
    if inputs.force_decel:
      reasons.append(Reason.FORCED_SLOWDOWN)
    if not inputs.inputs_healthy:
      reasons.append(Reason.DEGRADED_INPUTS)
    if inputs.lead_guard or inputs.mpc_lead or inputs.lead_stopped_close or (inputs.model_in and inputs.backing is Backing.LEAD):
      reasons.append(Reason.LEAD_CONSTRAINT)
    if inputs.curve_offset <= CURVE_OFFSET_ACCEL or inputs.base_is_curve_cap or inputs.turn_accel_limit < TURN_ACCEL_LIMIT:
      reasons.append(Reason.CURVE_CAP)
    if self.limit_transition_frames > 0:
      reasons.append(Reason.LIMIT_TRANSITION)
    if inputs.model_in and inputs.backing is Backing.CONTROL:
      reasons.append(Reason.IDENTIFIED_CONTROL)
    if inputs.model_in and inputs.backing in (Backing.HARD, Backing.STRICT_STOP, Backing.DEVELOPING, Backing.STANDSTILL):
      reasons.append(Reason.CREDIBLE_STOP)
    if self.saturation_frames * PLANNER_DT >= SATURATION_S:
      reasons.append(Reason.ACTUATOR_SATURATION)
    if progress and self.allowance_frames > 0:
      reasons.append(Reason.PROGRESS_ALLOWANCE)
    elif inputs.recovering_ramp and inputs.a_final >= 0.:
      reasons.append(Reason.BOUNDED_RECOVERY)
    return reasons

  def _describe(self, deficit: float, inputs: GuardInputs) -> str:
    return (f"speed guard: unexplained deficit {deficit * CV.MS_TO_MPH:.1f} mph below {inputs.base_target * CV.MS_TO_MPH:.0f} mph "
            + f"({inputs.base_source}) for {self.unexplained_frames * PLANNER_DT:.1f} s, model backing {inputs.backing.value}")

  def _log_resolution(self, how: str, inputs: GuardInputs) -> None:
    deficit = max(0., inputs.base_target - inputs.v_ego) * CV.MS_TO_MPH
    cloudlog.warning(f"speed guard: {self.state.value} episode resolved: {how} (deficit {deficit:.1f} mph)")


def _finite(value: float) -> float:
  value = float(value)
  return value if math.isfinite(value) else 0.
