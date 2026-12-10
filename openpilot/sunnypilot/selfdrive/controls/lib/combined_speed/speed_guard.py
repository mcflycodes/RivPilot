"""No-silent-slowdown guard: a sustained speed deficit below the effective base target must have a reason.

Build 4 (2026-12-10). Owner mandate: drive the set speed or the limit; slow only for a real reason (a lead, a curve, a
light or stop, the driver, a forced slowdown). The motivating case is the I-25 decay of the 2026-12-09 drive: 64 s of
weak model braking (about -0.13 m/s^2) on a straight, empty, clear motorway took the truck from 62 to 42 mph against
an 80 mph selection, with the model's plan never reaching a stop. Nothing announced it; the owner overrode with the gas.

Pure decision logic, like the arbiter: the planner builds a `GuardInputs` every 20 Hz frame after its final selection
and reads back a `GuardOutput`. The guard never commands acceleration itself. Its one control output, `recover`, is an
arbiter input (`ArbiterInputs.guard_recover`): while set, only credible backing (hard, standstill, strict stop, mapped
control, lead, a bounded developing stop) keeps or admits the model, so cruise has the speed back through the planner's
ordinary switch easing and cruise ramp. It never overrides the lead MPC, a credible stop, a hold, a curve cap, the
driver or a forced slowdown: those are reasons, and the arbiter admits credible evidence whatever the guard says.

The rule (starting thresholds, to validate on the road):
  - deficit: vEgo more than DEFICIT_MPH below the effective base target (the driver's selection capped by SLA, curve and
    map caps) while openpilot controls the speed.
  - unexplained: no evidence-backed reason this frame. Reasons: lead constraint, curve cap, limit transition, identified
    (mapped) control, driver action, forced slowdown, degraded inputs, actuator saturation, bounded recovery (the planner
    is accelerating and the speed is rising, within a bounded allowance), a credible stop (the model's own strict stop
    evidence, or a developing stop for at most one plan horizon), a standstill, a hold. modelControls, asking and
    reason none are NOT reasons.
  - after more than DEFICIT_S of unexplained deficit: restore cruise authority (`recover`) when combined speed control
    is deciding and the inputs are healthy; otherwise, or when the deficit still does not shrink RECOVERY_ALERT_S after
    recovery began, show the persistent "Speed below target / Check road / take control" alert with one chime per
    episode. The alert stays until the deficit resolves (within RESOLVED_MPH of the target), a reason explains it for a
    second, the driver acts, or openpilot stops controlling the speed. Start and resolution are logged. Once the speed
    is back, the refusal of non-credible model authority is kept while the same unbacked request lasts and for
    RECOVERY_HOLD_S after it ends, so the slowdown is not readmitted into a saw-tooth; the driver's pedal ends it.
  - bounded progress allowance: after engage or a base-target increase, frames in which the speed is rising (or the
    planner is accelerating) are excused for the time the cruise ramp needs, ALLOWANCE_MIN_S to ALLOWANCE_MAX_S; frames
    without progress still count.
  - confirmed-go / no-motion timeout: a published release or departure (`go`) after which the truck does not move for
    NO_MOTION_S, with no stopped lead close ahead and no driver pedal, raises the same alert (separate timer).
  - uncertain stop: the model stopping on its own strict evidence with no mapped control and no lead is visible
    (`uncertainStop`, the "Uncertain stop ahead" alert) and never overridden.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import math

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
RECOVERY_HOLD_S = 30.0  # s non-credible model authority stays refused after the deficit resolves and the unbacked request ends
SATURATION_ACCEL = 0.3  # m/s^2 commanded above measured ...
SATURATION_S = 2.0  # ... for this long: the truck is not delivering (grade, load); not the planner's doing
NO_MOTION_S = 5.0  # s after a confirmed go without the truck moving
CHIME_S = 1.0  # the alert's chime plays for the first second of an episode (soundd plays a single-shot sound once)
CURVE_OFFSET_ACCEL = -0.05  # m/s^2: the model's curve offset is slowing the truck
TURN_ACCEL_LIMIT = PROGRESS_ACCEL  # the cruise law's grip budget in a turn leaves less than this: a curve cap
CAP_SOURCES = ("curveSpeed", "sccVision", "sccMap")  # LongitudinalPlanSource names that are curve caps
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
  uncorroborated_stop: bool = False  # strict model stop evidence with no mapped control and no lead
  recovering_ramp: bool = False  # the planner's own acceleration ramp (after a hold, an inhibition, a hand-back)
  request_pending: bool = False  # the model asks for a slowdown no evidence backs (in or refused): the refusal is kept


@dataclass(frozen=True, slots=True)
class GuardOutput:
  state: State = State.IDLE
  deficit: float = 0.
  deficit_s: float = 0.  # unexplained deficit time
  reasons: tuple[Reason, ...] = ()
  alert: bool = False
  chime: bool = False
  uncertain_stop: bool = False
  recovery: bool = False  # cruise authority restored in this episode
  recover: bool = False  # the arbiter input: refuse non-credible model authority
  episodes: int = 0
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
    msg.uncertainStop = bool(self.uncertain_stop)
    msg.recovery = bool(self.recovery)
    msg.episodes = int(self.episodes)
    msg.allowanceRemaining = _finite(self.allowance_remaining)
    msg.noMotionSeconds = _finite(self.no_motion_s)


IDLE = GuardOutput()


@dataclass(slots=True)
class SpeedGuard:
  state: State = State.IDLE
  unexplained_frames: int = 0
  explained_frames: int = 0
  allowance_frames: int = 0  # the bounded progress allowance left
  recovery: bool = False
  recovery_frames: int = 0  # frames since recovery began without progress
  hold_frames: int = 0  # frames the recovery refusal is still held after resolution
  alert_frames: int = 0  # frames the alert has been shown this episode
  no_motion_frames: int = 0
  no_motion_alerted: bool = False
  episodes: int = 0
  limit_transition_frames: int = 0
  saturation_frames: int = 0
  long_active_prev: bool = False
  base_target_prev: float = 0.
  speeds: deque = field(default_factory=lambda: deque(maxlen=FRAMES + 1))
  output: GuardOutput = IDLE

  def reset(self) -> None:
    episodes = self.episodes
    self.__init__()
    self.episodes = episodes

  def update(self, inputs: GuardInputs) -> GuardOutput:
    if not inputs.long_active:
      if self.state is not State.IDLE and self.state is not State.EXPLAINED:
        self._log_resolution("openpilot stopped controlling the speed", inputs)
      self.reset()
      self.output = GuardOutput(episodes=self.episodes)
      return self.output
    target_ok = math.isfinite(inputs.base_target) and inputs.base_target > 0. and math.isfinite(inputs.v_ego)
    deficit = inputs.base_target - inputs.v_ego if target_ok else 0.
    engaged = not self.long_active_prev
    self.long_active_prev = True
    self.speeds.append(inputs.v_ego)
    # the bounded progress allowance restarts on engage and on a base-target increase; a drop starts a limit transition
    if engaged or (target_ok and inputs.base_target > self.base_target_prev + TARGET_INCREASE_V):
      self.allowance_frames = round(min(ALLOWANCE_MAX_S, max(ALLOWANCE_MIN_S, max(0., deficit) / ALLOWANCE_RAMP_ACCEL)) / PLANNER_DT)
    elif target_ok and inputs.base_target < self.base_target_prev - TARGET_INCREASE_V:
      self.limit_transition_frames = round(LIMIT_TRANSITION_S / PLANNER_DT)
    self.base_target_prev = inputs.base_target if target_ok else self.base_target_prev
    trend = inputs.v_ego - self.speeds[0] if len(self.speeds) > FRAMES else 0.
    progress = inputs.a_final >= PROGRESS_ACCEL or trend >= PROGRESS_RATE * PROGRESS_WINDOW_S
    saturated = inputs.a_final >= PROGRESS_ACCEL and inputs.a_ego < inputs.a_final - SATURATION_ACCEL
    self.saturation_frames = self.saturation_frames + 1 if saturated else 0

    reasons = self._reasons(inputs, progress)
    self.limit_transition_frames = max(0, self.limit_transition_frames - 1)
    uncertain_stop = inputs.model_in and inputs.uncorroborated_stop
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
      self.unexplained_frames += 1
      self.explained_frames = 0
    elif in_deficit:
      self.explained_frames += 1
      if self.explained_frames * PLANNER_DT >= EXPLAINED_RESET_S:
        self.unexplained_frames = 0
    if Reason.PROGRESS_ALLOWANCE in reasons:
      self.allowance_frames = max(0, self.allowance_frames - 1)
    resolved = deficit <= RESOLVED_V or driver
    if resolved and self.state in (State.WATCHING, State.RECOVERING, State.ALERTING):
      self._log_resolution("the driver acted" if driver else "the speed is back at the target", inputs)
    if resolved:
      self.unexplained_frames = self.explained_frames = 0
      self.recovery_frames = self.alert_frames = 0
      if self.recovery:
        self.hold_frames = round(RECOVERY_HOLD_S / PLANNER_DT) if not driver else 0
      self.recovery = False
    elif self.state is State.ALERTING and reasons and self.explained_frames * PLANNER_DT >= EXPLAINED_RESET_S:
      self._log_resolution(f"explained by {', '.join(r.value for r in reasons)}", inputs)
      self.alert_frames = 0
    if driver:
      self.hold_frames = 0
    elif inputs.request_pending and self.hold_frames > 0:
      self.hold_frames = round(RECOVERY_HOLD_S / PLANNER_DT)  # the same unbacked request is not readmitted while it lasts
    else:
      self.hold_frames = max(0, self.hold_frames - 1)

    past_threshold = self.unexplained_frames * PLANNER_DT > DEFICIT_S
    if past_threshold and not self.recovery and inputs.combined_active and inputs.inputs_healthy:
      self.recovery = True
      self.recovery_frames = 0
      self.episodes += 1
      cloudlog.warning(self._describe(deficit, inputs) + ": restoring cruise authority")
    elif self.recovery:
      self.recovery_frames = 0 if progress or not unexplained else self.recovery_frames + 1
    alerting_now = past_threshold and (not inputs.combined_active or not inputs.inputs_healthy
                                       or (self.recovery and self.recovery_frames * PLANNER_DT > RECOVERY_ALERT_S))
    was_alerting = self.alert_frames > 0
    if alerting_now and not was_alerting:
      if not self.recovery:
        self.episodes += 1
      cloudlog.warning(self._describe(deficit, inputs) + f", recovery {'failed' if self.recovery else 'not possible'}: alerting the driver")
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
                              alert=alert, chime=chime, uncertain_stop=uncertain_stop, recovery=self.recovery,
                              recover=(self.recovery or self.hold_frames > 0) and not driver, episodes=self.episodes,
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
    if inputs.curve_offset <= CURVE_OFFSET_ACCEL or inputs.base_source in CAP_SOURCES or inputs.turn_accel_limit < TURN_ACCEL_LIMIT:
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
