"""Who controls the speed this frame: cruise (set speed, lead, curve and limit caps) or the driving model.

Pure decision logic with no messaging, params or solver imports, so it runs in the host gates and in offline
replay exactly as on the device. The planner builds an `ArbiterInputs` each 20 Hz frame and reads back
`model_controls_speed`: True means the model's acceleration request joins the planner's minimum (as Autospeed
always does), False means it is left out (as "Use Legacy (Chill) Speed Control" does). Nothing here can make the
truck go faster than cruise, the lead MPC or the caps would: it only decides whether the model may slow it.

Owner requirement (2026-12-08): drive predictably and stop at lights and stop signs predictably; no running 48 in a 65
without a valid reason such as a car ahead.

Decision, in priority order:
  1. hard: a forward-collision warning from the lead MPC or the model asking for HARD_BRAKE_ACCEL or harder gets
     the model at once, whatever the map says, with no easing.
  2. standstill: at or below CREEP_V with openpilot controlling the speed, the model is in (it does the stop hold
     and its go signal is the departure decision, R5). It hands back as soon as the model says go: its plan
     reaches past GO_PLAN_X for GO_CONFIRM_FRAMES and it asks for acceleration. Then the lead MPC or the cruise
     ramp does the pull-away, which is firmer than the model's own.
  3. ask: the model's plan reaches a standstill inside its 10 s horizon, slows by SLOW_PLAN_FRACTION of the current
     speed, or asks for MODEL_BRAKE_ACCEL or more braking. An ask is honoured after ENTER_CONFIRM_FRAMES when the map
     gate allows it:
       - UNKNOWN (no database, no fix, no road match, ambiguous, coverage ran out): honoured. Without evidence either
         way the model is trusted, as Autospeed trusts it today.
       - CONTROL_AHEAD (a mapped signal, stop or crossing on this road, in our direction or of unresolved direction,
         ahead or just passed): honoured.
       - CLEAR (the road matched and the map has no control within the speed-based lookahead) or EXCLUDED (the
         only mapped control is tagged for the opposite direction): refused. This is the phantom-stop gate. The
         cost is a real stop the map does not know about: there only rule 1 (hard braking) lets the model in.
  4. otherwise cruise. Once the model is in, it stays until it has not asked for EXIT_CLEAR_FRAMES, at least
     MODEL_MIN_DWELL_FRAMES have passed, and the truck is above HANDBACK_MIN_SPEED (or the model says go), so a
     stop in progress is never dropped at a crawl.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# --- the model's requests -------------------------------------------------------------------------------------------
STOP_PLAN_V = 1.0  # m/s: the plan's slowest point is a standstill
SLOW_PLAN_MIN_DELTA = 2.0  # m/s: a plan that drops at least this much counts as slowing ...
SLOW_PLAN_FRACTION = 0.25  # ... and at least this fraction of the current speed (6 m/s at 55 mph, 2 m/s at 11 mph)
MODEL_BRAKE_ACCEL = -0.6  # m/s^2: a braking request; above this is a lift-off the cruise ramp also makes
HARD_BRAKE_ACCEL = -2.0  # m/s^2: firmer than a comfort stop (about -1 to -1.5); never gated by the map
GO_ACCEL = 0.1  # m/s^2: the model asks to move; drive_helpers.should_stop uses the same figure
GO_PLAN_X = 30.0  # m: the plan reaches this far while stopped, sunnypilot's green-light chime threshold
# --- speeds -----------------------------------------------------------------------------------------------------------
CREEP_V = 1.5  # m/s, about 3 mph: standstill or creeping
HANDBACK_MIN_SPEED = 5.0  # m/s, about 11 mph: below this the model is only handed back on its own go
# --- timing, in 20 Hz planner frames ---------------------------------------------------------------------------------
ENTER_CONFIRM_FRAMES = 3  # 0.15 s of asking before the model comes in (hard requests come in at once)
GO_CONFIRM_FRAMES = 6  # 0.3 s of a stretched plan before a stop hold is released, as the chime
EXIT_CLEAR_FRAMES = 20  # 1.0 s without an ask before the model is handed back
MODEL_MIN_DWELL_FRAMES = 40  # 2 s: no flapping around a threshold


class MapEvidence(Enum):
  UNKNOWN = "unknown"
  CONTROL_AHEAD = "control_ahead"
  CLEAR = "clear"
  EXCLUDED = "excluded"


class Reason(Enum):
  NONE = "none"  # cruise
  HARD_BRAKE = "hard_brake"
  FCW = "fcw"
  STANDSTILL = "standstill"
  STOP_AHEAD = "stop_ahead"
  SLOWING = "slowing"
  BRAKING = "braking"
  MODEL_STOP = "model_stop"


@dataclass(frozen=True, slots=True)
class ArbiterInputs:
  v_ego: float
  long_active: bool  # openpilot is controlling the speed (not off, not overridden, cruise speed initialised)
  model_accel: float  # modelV2.action.desiredAcceleration, before boost and curve offset
  model_should_stop: bool  # modelV2.action.shouldStop
  plan_x_end: float  # modelV2.position.x[-1], 0 if the plan is missing
  plan_v_min: float  # min(modelV2.velocity.x), v_ego if the plan is missing
  plan_valid: bool  # the plan has its full 33 points
  fcw: bool  # the lead MPC predicts a collision (crash counter > 0)
  map_evidence: MapEvidence = MapEvidence.UNKNOWN
  standstill: bool = False  # carState.standstill


@dataclass(frozen=True, slots=True)
class ArbiterOutput:
  model_controls_speed: bool
  reason: Reason
  hard: bool  # entered without easing
  go: bool  # the model says go from a stop: hand back even below HANDBACK_MIN_SPEED
  asking: bool  # the model asked to slow or stop this frame
  suppressed: bool  # it asked and the map gate refused


@dataclass(frozen=True, slots=True)
class Ask:
  hard: bool
  fcw: bool
  stop_ahead: bool
  slowing: bool
  braking: bool
  model_stop: bool

  @property
  def any(self) -> bool:
    return self.hard or self.stop_ahead or self.slowing or self.braking or self.model_stop

  @property
  def reason(self) -> Reason:
    if self.fcw:
      return Reason.FCW
    if self.hard:
      return Reason.HARD_BRAKE
    if self.model_stop:
      return Reason.MODEL_STOP
    if self.stop_ahead:
      return Reason.STOP_AHEAD
    if self.braking:
      return Reason.BRAKING
    if self.slowing:
      return Reason.SLOWING
    return Reason.NONE


def model_ask(inputs: ArbiterInputs) -> Ask:
  """What the model is asking for this frame, from its action and its plan."""
  hard = inputs.fcw or inputs.model_accel <= HARD_BRAKE_ACCEL
  moving = inputs.v_ego > CREEP_V
  stop_ahead = inputs.plan_valid and moving and inputs.plan_v_min < STOP_PLAN_V
  drop = inputs.v_ego - inputs.plan_v_min
  slowing = inputs.plan_valid and moving and drop >= max(SLOW_PLAN_MIN_DELTA, SLOW_PLAN_FRACTION * inputs.v_ego)
  braking = inputs.model_accel <= MODEL_BRAKE_ACCEL
  return Ask(hard=hard, fcw=inputs.fcw, stop_ahead=stop_ahead, slowing=slowing, braking=braking, model_stop=inputs.model_should_stop)


def map_allows(evidence: MapEvidence) -> bool:
  return evidence in (MapEvidence.UNKNOWN, MapEvidence.CONTROL_AHEAD)


class SpeedArbiter:
  def __init__(self) -> None:
    self.model_controls_speed = False
    self.reason = Reason.NONE
    self.enter_frames = 0
    self.clear_frames = 0
    self.dwell_frames = 0
    self.go_frames = 0

  def reset(self) -> None:
    """Openpilot is not controlling the speed: start from cruise next time it is."""
    self.__init__()

  def update(self, inputs: ArbiterInputs) -> ArbiterOutput:
    if not inputs.long_active:
      self.reset()
      return ArbiterOutput(False, Reason.NONE, hard=False, go=False, asking=False, suppressed=False)

    ask = model_ask(inputs)
    standstill_like = inputs.standstill or inputs.v_ego <= CREEP_V
    # the model's go from a stop: plan stretched past GO_PLAN_X for GO_CONFIRM_FRAMES, not asking to stop, asking to move
    go_now = (inputs.plan_valid and inputs.plan_x_end > GO_PLAN_X and not inputs.model_should_stop
              and inputs.model_accel > GO_ACCEL and not ask.any)
    self.go_frames = self.go_frames + 1 if go_now else 0
    go = standstill_like and self.go_frames >= GO_CONFIRM_FRAMES

    allowed = map_allows(inputs.map_evidence)
    suppressed = ask.any and not ask.hard and not allowed and not standstill_like
    hard = False

    if self.model_controls_speed:
      self.dwell_frames += 1
      self.clear_frames = 0 if (ask.any or standstill_like) else self.clear_frames + 1
      if ask.hard:
        self.reason = ask.reason
      elif standstill_like:
        self.reason = Reason.STANDSTILL
      elif ask.any and allowed:
        self.reason = ask.reason
      # hand back: nothing asked for a second, dwelt long enough, and either fast enough or the model says go
      if go or (self.clear_frames >= EXIT_CLEAR_FRAMES and self.dwell_frames >= MODEL_MIN_DWELL_FRAMES
                and inputs.v_ego >= HANDBACK_MIN_SPEED):
        self.model_controls_speed = False
        self.reason = Reason.NONE
        self.enter_frames = 0
        self.dwell_frames = 0
    else:
      if ask.hard:
        self._enter(ask.reason)
        hard = True
      elif standstill_like and not go:
        self._enter(Reason.STANDSTILL)
      elif ask.any and allowed:
        self.enter_frames += 1
        if self.enter_frames >= ENTER_CONFIRM_FRAMES:
          self._enter(ask.reason)
      else:
        self.enter_frames = 0

    return ArbiterOutput(self.model_controls_speed, self.reason, hard=hard, go=go, asking=ask.any, suppressed=suppressed)

  def _enter(self, reason: Reason) -> None:
    self.model_controls_speed = True
    self.reason = reason
    self.enter_frames = 0
    self.clear_frames = 0
    self.dwell_frames = 0
