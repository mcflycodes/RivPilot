"""Who controls the speed this frame: cruise (set speed, lead, curve and limit caps) or the driving model.

Pure decision logic with no messaging, params or solver imports, so it runs in the host gates and in offline
replay exactly as on the device. The planner builds an `ArbiterInputs` each 20 Hz frame and reads back
`model_controls_speed`: True means the model's acceleration request joins the planner's minimum (as Autospeed
always does), False means it is left out (as "Use Legacy (Chill) Speed Control" does). Nothing here can make the
truck go faster than cruise, the lead MPC or the caps would: it only decides whether the model may slow it, and
whether a stop is held.

Owner requirement (2026-12-08): drive predictably and stop at lights and stop signs predictably; no running 48 in a 65
without a valid reason such as a car ahead. Requirements R5 (lights: stop on red, go on green), R6 (stop signs: stop,
never proceed on its own) and R7 (signs and lights are separate behaviours) shape the standstill rules.

Decision, in priority order:
  1. hard: a forward-collision warning from the lead MPC or the model asking for HARD_BRAKE_ACCEL or harder gets
     the model at once, whatever the map says, with no easing. `hard` is reported every frame the request is hard,
     so the planner can cancel an easing in progress.
  2. standstill: at or below CREEP_V with openpilot controlling the speed, the model is in (it does the stop hold).
     What releases the stop depends on what the map says the stop is (R7):
       - a mapped stop sign (SIGN_KINDS within HOLD_CONTROL_DISTANCE_M): held until a positive driver action, a
         resume/accelerate press or the gas (R6). The model's go signal never releases it, and neither does a
         hand-back to cruise: `hold_stop` tells the planner to keep the stop candidate in whatever has the speed.
       - a mapped light (LIGHT_KINDS) or an unmapped stop: the model's go releases it (R5), its plan stretched past
         GO_PLAN_X for GO_CONFIRM_FRAMES with an acceleration request. Then the lead MPC or the cruise ramp does the
         pull-away, which is firmer than the model's own.
       - a lead stopped close ahead blocks any departure (`lead_stopped_close`), whoever has the speed.
  3. ask: the model's plan reaches a standstill inside its 10 s horizon, slows by SLOW_PLAN_FRACTION of the current
     speed, or asks for MODEL_BRAKE_ACCEL or more braking. An ask is honoured after ENTER_CONFIRM_FRAMES when the map
     gate allows it:
       - UNKNOWN (no database, no fix, no road match, ambiguous, coverage not proven): honoured. Without evidence
         either way the model is trusted, as Autospeed trusts it today.
       - CONTROL_AHEAD (a mapped signal, stop or crossing on this road, in our direction or of unresolved direction,
         ahead or just passed): honoured.
       - CLEAR (the road matched and the map has no control within the stopping horizon) or EXCLUDED (the only
         mapped control is tagged for the opposite direction): refused, and reported as `suppressed`. This is the
         phantom-stop gate. The cost is a real stop the map does not know about: there only rule 1 (hard braking)
         lets the model in, and the driver has to brake. An admitted ask is dropped again when the map turns
         definitely clear for CLEAR_DROP_FRAMES while the truck is still moving.
  4. otherwise cruise. Once the model is in, it stays until it has not asked for EXIT_CLEAR_FRAMES, at least
     MODEL_MIN_DWELL_FRAMES have passed, and the truck is above HANDBACK_MIN_SPEED (or the stop is released), so a
     stop in progress is never dropped at a crawl.
Invalid sources never authorize departure or acceleration. Available braking is retained without easing.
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
HANDBACK_MIN_SPEED = 5.0  # m/s, about 11 mph: below this the model is only handed back when the stop is released
# --- timing, in 20 Hz planner frames ---------------------------------------------------------------------------------
ENTER_CONFIRM_FRAMES = 3  # 0.15 s of asking before the model comes in (hard requests come in at once)
GO_CONFIRM_FRAMES = 6  # 0.3 s of a stretched plan before a stop hold is released, as the chime
EXIT_CLEAR_FRAMES = 20  # 1.0 s without an ask before the model is handed back
MODEL_MIN_DWELL_FRAMES = 40  # 2 s: no flapping around a threshold
CLEAR_DROP_FRAMES = 10  # 0.5 s (one lookup period) of definite clear drops an admitted ask while moving
# --- mapped controls at a standstill -----------------------------------------------------------------------------------
SIGN_KINDS = frozenset({"stop", "all_way_stop"})  # R6: never proceed on its own
LIGHT_KINDS = frozenset({"signal", "signalized_crossing", "flashing", "ramp_meter", "level_crossing", "emergency", "other_signal"})  # R5
HOLD_CONTROL_DISTANCE_M = 30.0  # a standstill this close before a mapped control, or just past it, is a stop at that control
PASSED_CONTROL_DISTANCE_M = 15.0  # tools/rivpilot/osm/lookup.py RETAIN_BEHIND_M: a control passed within this is still reported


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


class Hold(Enum):
  NONE = "none"  # an unmapped stop: the model's go releases it
  SIGN = "sign"  # a mapped stop sign: only the driver releases it
  LIGHT = "light"  # a mapped light: the model's go releases it


@dataclass(frozen=True, slots=True)
class ArbiterInputs:
  v_ego: float
  long_active: bool  # openpilot is controlling the speed (not off, not overridden, cruise speed initialised)
  model_accel: float  # modelV2.action.desiredAcceleration, before boost and curve offset
  model_should_stop: bool  # modelV2.action.shouldStop
  plan_x_end: float  # modelV2.position.x[-1], 0 if the plan is missing
  plan_v_min: float  # min(modelV2.velocity.x), v_ego if the plan is missing
  plan_valid: bool  # the plan has its full 33 points
  fcw: bool  # the lead MPC predicts a collision (crash counter > 0), from this cycle's solve
  map_evidence: MapEvidence = MapEvidence.UNKNOWN
  standstill: bool = False  # carState.standstill
  longitudinal_valid: bool = True  # radar/MPC and finite action/plan inputs permit acceleration
  model_valid: bool = True  # modelV2 is alive and valid this frame
  control_kind: str = ""  # the lookup's control kind behind CONTROL_AHEAD (signal, stop, all_way_stop, ...)
  control_distance_m: float = 0.0  # m along the road to it, negative once passed
  driver_go: bool = False  # a resume or accelerate press, or the gas: the driver's positive go
  lead_stopped_close: bool = False  # radar lead present, stopped, within a car length or two


@dataclass(frozen=True, slots=True)
class ArbiterOutput:
  model_controls_speed: bool
  reason: Reason
  hard: bool  # the request is hard this frame: never eased
  go: bool  # the stop is released: hand back even below HANDBACK_MIN_SPEED
  asking: bool  # the model asked to slow or stop this frame
  suppressed: bool  # it asked, the map gate refused, and it is not in
  hold: Hold = Hold.NONE  # what kind of stop is being held, while standing
  hold_stop: bool = False  # keep the stop candidate until the appropriate confirmed go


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


NO_ASK = Ask(False, False, False, False, False, False)


def model_ask(inputs: ArbiterInputs) -> Ask:
  """What the model is asking for this frame, from its action and its plan. A collision warning is a hard ask even
  with the model invalid; an available negative acceleration is retained while degraded."""
  if not inputs.model_valid or not inputs.longitudinal_valid:
    # Degraded inputs cannot authorize acceleration, but an available brake is never gated or eased.
    return Ask(hard=inputs.fcw or inputs.model_accel < 0., fcw=inputs.fcw, stop_ahead=False, slowing=False,
               braking=inputs.model_accel < 0., model_stop=False)
  hard = inputs.fcw or inputs.model_accel <= HARD_BRAKE_ACCEL
  moving = inputs.v_ego > CREEP_V
  stop_ahead = inputs.plan_valid and moving and inputs.plan_v_min < STOP_PLAN_V
  drop = inputs.v_ego - inputs.plan_v_min
  slowing = inputs.plan_valid and moving and drop >= max(SLOW_PLAN_MIN_DELTA, SLOW_PLAN_FRACTION * inputs.v_ego)
  braking = inputs.model_accel <= MODEL_BRAKE_ACCEL
  return Ask(hard=hard, fcw=inputs.fcw, stop_ahead=stop_ahead, slowing=slowing, braking=braking, model_stop=inputs.model_should_stop)


def map_allows(evidence: MapEvidence) -> bool:
  return evidence in (MapEvidence.UNKNOWN, MapEvidence.CONTROL_AHEAD)


def control_at_standstill(inputs: ArbiterInputs) -> Hold:
  """What a standstill here is a stop at, from the map: a mapped control just ahead or just passed."""
  if inputs.map_evidence is not MapEvidence.CONTROL_AHEAD:
    return Hold.NONE
  if not -PASSED_CONTROL_DISTANCE_M <= inputs.control_distance_m <= HOLD_CONTROL_DISTANCE_M:
    return Hold.NONE
  if inputs.control_kind in SIGN_KINDS:
    return Hold.SIGN
  if inputs.control_kind in LIGHT_KINDS:
    return Hold.LIGHT
  return Hold.NONE


class SpeedArbiter:
  def __init__(self) -> None:
    self.model_controls_speed = False
    self.reason = Reason.NONE
    self.enter_frames = 0
    self.clear_frames = 0
    self.dwell_frames = 0
    self.go_frames = 0
    self.clear_evidence_frames = 0
    self.hold = Hold.NONE
    self.released = False  # the driver released a sign hold during this standstill

  def reset(self) -> None:
    """Openpilot is not controlling the speed: start from cruise next time it is."""
    self.__init__()

  def update(self, inputs: ArbiterInputs) -> ArbiterOutput:
    if not inputs.long_active:
      self.reset()
      return ArbiterOutput(False, Reason.NONE, hard=False, go=False, asking=False, suppressed=False)

    ask = model_ask(inputs)
    standstill_like = inputs.standstill or inputs.v_ego <= CREEP_V

    # --- what kind of stop this is, latched while standing (R7) ---
    if standstill_like:
      if self.hold is Hold.NONE and not self.released:
        self.hold = control_at_standstill(inputs)  # the map may answer a lookup period after the stop: upgrade only
      if self.hold is Hold.SIGN and inputs.driver_go and not ask.hard and inputs.model_valid and inputs.longitudinal_valid:
        self.hold = Hold.NONE  # R6: only the driver releases a stop sign
        self.released = True
    else:
      self.hold = Hold.NONE
      self.released = False

    # the model's go from a stop: plan stretched past GO_PLAN_X for GO_CONFIRM_FRAMES, not asking to stop, asking to move
    go_now = (standstill_like and inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
              and inputs.plan_x_end > GO_PLAN_X and not inputs.model_should_stop
              and inputs.model_accel > GO_ACCEL and not ask.any)
    self.go_frames = self.go_frames + 1 if go_now else 0
    model_go = standstill_like and self.go_frames >= GO_CONFIRM_FRAMES
    if self.hold is Hold.SIGN:
      go = False  # R6
    elif standstill_like and self.released:
      go = not inputs.lead_stopped_close  # the driver's go, R6
    else:
      go = model_go and not inputs.lead_stopped_close  # R5, and no departure into a stopped lead
    go = go and not ask.hard and inputs.model_valid and inputs.longitudinal_valid
    hold_stop = standstill_like and not go

    allowed = map_allows(inputs.map_evidence)
    definitely_clear = inputs.map_evidence in (MapEvidence.CLEAR, MapEvidence.EXCLUDED)
    self.clear_evidence_frames = self.clear_evidence_frames + 1 if definitely_clear else 0

    if self.model_controls_speed:
      self.dwell_frames += 1
      self.clear_frames = 0 if (ask.any or standstill_like) else self.clear_frames + 1
      if ask.hard:
        self.reason = ask.reason
      elif standstill_like:
        self.reason = Reason.STANDSTILL
      elif ask.any and allowed:
        self.reason = ask.reason
      # hand back: the stop is released; or nothing asked for a second, dwelt long enough and fast enough; or the
      # map turned definitely clear under an admitted ask while still moving (the phantom gate, applied late)
      quiet = self.clear_frames >= EXIT_CLEAR_FRAMES and self.dwell_frames >= MODEL_MIN_DWELL_FRAMES and inputs.v_ego >= HANDBACK_MIN_SPEED
      dropped = inputs.v_ego >= HANDBACK_MIN_SPEED and not standstill_like and self.clear_evidence_frames >= CLEAR_DROP_FRAMES
      if not ask.hard and (go or quiet or dropped):
        self.model_controls_speed = False
        self.reason = Reason.NONE
        self.enter_frames = 0
        self.dwell_frames = 0
    else:
      if ask.hard:
        self._enter(ask.reason)
      elif standstill_like and not go:
        self._enter(Reason.STANDSTILL)
      elif ask.any and allowed:
        self.enter_frames += 1
        if self.enter_frames >= ENTER_CONFIRM_FRAMES:
          self._enter(ask.reason)
      else:
        self.enter_frames = 0

    suppressed = ask.any and not ask.hard and not allowed and not standstill_like and not self.model_controls_speed
    return ArbiterOutput(self.model_controls_speed, self.reason, hard=ask.hard, go=go, asking=ask.any, suppressed=suppressed,
                         hold=self.hold, hold_stop=hold_stop)

  def _enter(self, reason: Reason) -> None:
    self.model_controls_speed = True
    self.reason = reason
    self.enter_frames = 0
    self.clear_frames = 0
    self.dwell_frames = 0
