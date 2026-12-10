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
     The stop itself is only held (`hold_stop`, the planner's shouldStop candidate) once the truck has actually
     stopped: carState.standstill, or below STOPPED_V. A crawl at or below CREEP_V (a queue, a creeping lead) is
     never turned into a forced stop; the model, the lead MPC and cruise decide it as they would with Autospeed. The
     one exception is an unreleased mapped stop sign still ahead inside its window: that stop is held at any crawl
     speed, so the sign cannot be rolled through. Once the driver has released it, a dip past it is not held again
     while that sign stays in the window.
     What releases the stop depends on what the map says the stop is (R7):
       - a mapped stop sign (SIGN_KINDS within HOLD_CONTROL_DISTANCE_M): held until a positive driver action, a
         resume/accelerate press or the gas (R6). The model's go signal never releases it, and neither does a
         hand-back to cruise: `hold_stop` tells the planner to keep the stop candidate in whatever has the speed.
       - a mapped light (LIGHT_KINDS) or an unmapped stop: the model's go releases it (R5), its plan stretched past
         GO_PLAN_X for GO_CONFIRM_FRAMES with an acceleration request. Then the lead MPC or the cruise ramp does the
         pull-away, which is firmer than the model's own.
       - a lead stopped close ahead blocks any departure (`lead_stopped_close`), whoever has the speed.
       - a driver release that the model does not accept (it keeps the speed with a braking request, or its inputs
         stay invalid) expires after RELEASE_EXPIRE_FRAMES: the stop is held again and a fresh press is needed, so a
         press is never applied minutes later on a stale release. A press while the model or radar is invalid is
         latched and takes effect on the first valid frame within that time.
  3. ask: the model's plan reaches a standstill inside its 10 s horizon, slows by SLOW_PLAN_FRACTION of the current
     speed, or asks for MODEL_BRAKE_ACCEL or more braking. An ask is honoured after ENTER_CONFIRM_FRAMES when the map
     gate allows it:
       - UNKNOWN (no database, no fix, no road match, ambiguous, coverage not proven): honoured. Without evidence
         either way the model is trusted, as Autospeed trusts it today.
       - CONTROL_AHEAD (a mapped signal, stop or crossing on this road, in our direction or of unresolved direction,
         ahead or just passed): honoured.
       - CLEAR never vetoes a stop-bound request: it is admitted immediately with normal planner easing.
         Absence on the map only filters slowdowns demonstrably settling at a lower positive speed.
         Ambiguous or conflicting braking predictions enter immediately, before zero enters the horizon.
       - Stop-bound requests enter immediately in every map state, including EXCLUDED.
         EXCLUDED retains the directional-control filter for non-stop slowdowns.
       - A confident motorway match refuses NEW ambiguous admissions, except mapped controls or confirmed braking;
         strict/hard evidence and independent lead MPC braking always retain priority.
         Ramps, surface roads and unknown classes use the ordinary P4 gate.
  4. Once admitted, braking is retained across map/road/forecast changes. One second of affirmative valid
     nonbraking reset evidence above HANDBACK_MIN_SPEED, or the confirmed standstill release, hands back. Authority
     never persists without a reason (build 4, 2026-12-10): the model's authority is classified every frame
     (`backing`), and three retention paths are bounded above HANDBACK_MIN_SPEED with valid inputs, no lead reason,
     no mapped control ahead and no strict stop evidence:
       - reason none (no current request the gate honours: a non-braking request, a demonstrably settled lower speed,
         a braking request the motorway gate refuses after a transition) hands back after NO_REASON_FRAMES.
       - an ambiguous weak admission on CLEAR/EXCLUDED (negative action, no ask, no strict evidence) is provisional:
         after AMBIGUOUS_CLEAR_FRAMES without becoming evidence-backed it is handed back, and the ambiguous clause is
         inhibited until the model actually asks, strict evidence, a lead, a mapped control or UNKNOWN appears.
       - the speed guard (`guard_recover`, speed_guard.py) can ask for cruise: only credible backing (hard, standstill,
         strict stop, mapped control, lead, a bounded developing stop) keeps or admits the model while it does.
     Every bounded hand-back uses the planner's ordinary switch easing; admission timing is unchanged.
Invalid sources never authorize departure or acceleration. Available braking candidates are retained; only true hard requests bypass map gating and easing.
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
STOPPED_V = 0.3  # m/s: actually stopped (drive_helpers.should_stop uses the same figure); a stop is only held from here
HANDBACK_MIN_SPEED = 5.0  # m/s, about 11 mph: below this the model is only handed back when the stop is released
# --- timing, in 20 Hz planner frames ---------------------------------------------------------------------------------
ENTER_CONFIRM_FRAMES = 3  # 0.15 s of asking before the model comes in (hard requests come in at once)
GO_CONFIRM_FRAMES = 6  # 0.3 s of a stretched plan before a stop hold is released, as the chime
EXIT_CLEAR_FRAMES = 20  # 1.0 s without an ask before the model is handed back
MOTORWAY_BRAKE_ACCEL = -1.0  # m/s^2: sustained firm braking cannot be treated as ordinary motorway drag
MOTORWAY_BRAKE_FRAMES = 3  # 0.15 s of valid requests; strict/hard and mapped controls need no confirmation
MOTORWAY_MODERATE_FRAMES = 5  # 0.25 s at MODEL_BRAKE_ACCEL; archived refusals reach -0.82, not -1.0
RELEASE_RESET_FRAMES = 6  # a new soft stop may revoke a driver release only after 0.3 s of valid non-stop
RELEASE_EXPIRE_FRAMES = 40  # 2 s: a release the model has not accepted (no hand-back) lapses; a fresh press is needed
MODEL_MIN_DWELL_FRAMES = 40  # 2 s: no flapping around a threshold
CLEAR_DROP_FRAMES = 10  # 0.5 s (one lookup period) of definite clear drops an admitted ask while moving
# --- bounded retention (build 4): authority never persists without a reason ------------------------------------------
NO_REASON_FRAMES = 120  # 6 s: the model keeps the speed with no request the gate honours (reason none), then hands back
AMBIGUOUS_CLEAR_FRAMES = 120  # 6 s: an ambiguous weak admission on CLEAR/EXCLUDED must become evidence-backed, else it is handed back
DEVELOPING_STOP_FRAMES = 200  # 10 s, one plan horizon: a developing stop (plan dropping, tail still falling) must produce strict evidence
DEVELOPING_TAIL_ACCEL = -0.1  # m/s^2: the plan's tail is still losing speed
# --- mapped controls at a standstill -----------------------------------------------------------------------------------
SIGN_KINDS = frozenset({"stop", "all_way_stop"})  # R6: never proceed on its own
LIGHT_KINDS = frozenset({"signal", "signalized_crossing", "flashing", "ramp_meter", "level_crossing", "emergency", "other_signal"})  # R5
HOLD_CONTROL_DISTANCE_M = 30.0  # a standstill this close before a mapped control, or just past it, is a stop at that control
PASSED_CONTROL_DISTANCE_M = 15.0  # tools/rivpilot/osm/lookup.py RETAIN_BEHIND_M: a control passed within this is still reported
CONTROL_MEMORY_FRAMES = 40  # at most 2 s of UNKNOWN at the 20 Hz planner rate
CONTROL_MEMORY_TRAVEL_M = 15.0  # or this much travel without identifying the control
PLANNER_DT = 0.05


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
  UNMAPPED_STOP = "unmapped_stop"


class Hold(Enum):
  NONE = "none"  # an unmapped stop: the model's go releases it
  SIGN = "sign"  # a mapped stop sign: only the driver releases it
  LIGHT = "light"  # a mapped light: the model's go releases it


class Backing(Enum):
  """What backs the model's authority this frame. The first six are credible: evidence that the truck should be slower
  than its target. REQUEST and RETAINED are not reasons (modelControls/asking/reason none are never reasons)."""
  NONE = "none"  # the model is not in
  HARD = "hard"  # collision warning or hard braking request
  STANDSTILL = "standstill"
  STRICT_STOP = "strict_stop"  # shouldStop, a plan reaching a standstill, or a kinematic stop within the plan distance
  CONTROL = "control"  # a mapped signal, stop or crossing ahead
  LEAD = "lead"  # a lead explains the request
  DEVELOPING = "developing"  # the plan drops by the slowing amount and its tail is still falling; bounded to one horizon
  REQUEST = "request"  # an ask or ambiguous braking with none of the above
  RETAINED = "retained"  # no current request the gate honours


CREDIBLE = frozenset({Backing.HARD, Backing.STANDSTILL, Backing.STRICT_STOP, Backing.CONTROL, Backing.LEAD, Backing.DEVELOPING})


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
  control_id: int | None = None  # OSM node ID; never infer identity from distance
  driver_go: bool = False  # a resume or accelerate press, or the gas: the driver's positive go
  nonmodel_target: float = 0.
  plan_tail_min: float = 0.
  plan_tail_max: float = 0.
  lead_reason: bool = False
  plan_settled: bool = False  # demonstrably settles at a lower positive speed, computed from the whole plan tail
  plan_v_start: float = 0.0  # model-relative speed baseline; vEgo and model velocity can be biased
  plan_v_end: float = 0.0
  plan_end_accel: float = 0.0  # terminal velocity trend over the last five plan intervals
  motorway: bool = False  # confident current-road match; links and unknown classes use P4
  lead_stopped_close: bool = False  # radar lead present, stopped, within a car length or two
  guard_recover: bool = False  # the speed guard asks for cruise: only credible backing keeps or admits the model


@dataclass(frozen=True, slots=True)
class ArbiterOutput:
  model_controls_speed: bool
  reason: Reason
  hard: bool  # the request is hard this frame: never eased
  go: bool  # the stop is released: hand back even below HANDBACK_MIN_SPEED
  asking: bool  # the model asked to slow or stop this frame
  suppressed: bool  # it asked, the map gate refused, and it is not in
  hold: Hold = Hold.NONE  # what kind of stop is being held, while standing
  hold_stop: bool = False  # keep the stop candidate until the appropriate confirmed go (only once actually stopped)
  stop_braking: bool = False  # strict/mapped/confirmed braking: start the bounded brake ramp at <= 0
  backing: Backing = Backing.NONE  # what backs the model's authority this frame
  guard_refused: bool = False  # the speed guard refused or ended non-credible model authority this frame

  @property
  def credible(self) -> bool:
    return self.backing in CREDIBLE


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
  hard = inputs.fcw or inputs.model_accel <= HARD_BRAKE_ACCEL
  if not inputs.model_valid or (not inputs.longitudinal_valid and inputs.model_accel >= 0):
    return Ask(hard=hard, fcw=inputs.fcw, stop_ahead=False, slowing=False, braking=False, model_stop=False)
  moving = inputs.v_ego > CREEP_V
  stop_ahead = inputs.plan_valid and moving and inputs.plan_v_min < STOP_PLAN_V
  drop = inputs.v_ego - inputs.plan_v_min
  slowing = inputs.plan_valid and moving and drop >= max(SLOW_PLAN_MIN_DELTA, SLOW_PLAN_FRACTION * inputs.v_ego)
  braking = inputs.model_accel <= MODEL_BRAKE_ACCEL
  return Ask(hard=hard, fcw=inputs.fcw, stop_ahead=stop_ahead, slowing=slowing, braking=braking, model_stop=inputs.model_should_stop)


def ambiguous_stop_bound(inputs: ArbiterInputs) -> bool:
  """A negative action whose plan does not demonstrably settle at a lower positive speed: a possible stop."""
  return (inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
          and inputs.model_accel < 0 and not inputs.plan_settled)


def stop_bound(inputs: ArbiterInputs, ambiguous_inhibited: bool = False) -> bool:
  """Admit stops and ambiguous braking; only a demonstrably settled slowdown may be filtered.

  A finite horizon cannot exclude a later stop. Conflicting action/trajectory predictions
  and weak early braking therefore count as possible stops, without entry confirmation.
  Degraded inputs retain the existing fail-safe candidate/authority handling. On CLEAR/EXCLUDED
  the ambiguous clause is inhibited once a provisional admission expired without becoming
  evidence-backed (AMBIGUOUS_CLEAR_FRAMES); an ask, strict evidence, a lead, a control or
  UNKNOWN lifts the inhibition before this is called.
  """
  return strict_stop_bound(inputs) or (not ambiguous_inhibited and ambiguous_stop_bound(inputs))


def developing_stop(inputs: ArbiterInputs, ask: Ask) -> bool:
  """The plan drops by the slowing-ask amount and its tail is still losing speed: a stop may lie beyond the horizon.
  Credible only for DEVELOPING_STOP_FRAMES; a real stop enters the horizon within one."""
  return ask.slowing and inputs.plan_end_accel < DEVELOPING_TAIL_ACCEL


def strict_stop_bound(inputs: ArbiterInputs) -> bool:
  """Positive stop evidence, including a kinematic stop inside the planned distance."""
  return inputs.model_valid and inputs.plan_valid and (
    inputs.model_should_stop or inputs.plan_v_min < STOP_PLAN_V
    or (inputs.model_accel < 0 and inputs.plan_x_end > 0
        and inputs.v_ego * inputs.v_ego <= -2 * inputs.model_accel * inputs.plan_x_end))


def action_only_preference(inputs: ArbiterInputs) -> bool:
  """A weak action contradicted by an effectively constant-speed forecast on CLEAR.

  This only preserves an already confirmed hand-back, never authorizes one.
  Actual forecast speed loss, a control, lead or stronger brake ends the inhibition.
  The tight trajectory tolerance deliberately excludes ambiguous dipping plans.
  """
  return (inputs.map_evidence is MapEvidence.CLEAR and not inputs.lead_reason
          and inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
          and inputs.model_accel > MOTORWAY_BRAKE_ACCEL and not strict_stop_bound(inputs)
          and inputs.plan_v_min >= max(HANDBACK_MIN_SPEED, inputs.plan_v_start - .01)
          and abs(inputs.plan_v_end - inputs.plan_v_start) <= .01
          and inputs.plan_tail_max - inputs.plan_tail_min <= .02 and abs(inputs.plan_end_accel) <= .01)


def reset_evidence(inputs: ArbiterInputs) -> bool:
  """A settled, non-stopping plan relative to its own initial speed, not biased car speed.

  Small action/tail noise is normal at cruise. A continuing speed loss, strict stop,
  invalid input or genuine braking cannot count toward the one-second confirmation.
  Keep lead/control approaches and forecasts still recovering from a speed loss: a
  locally flat tail alone cannot prove that their reason for slowing has ended.
  """
  tolerance = max(.3, .02 * inputs.plan_v_start)
  # Recorded cruise trajectories have small intermediate dips and recovering tails.
  # Relax ONLY on confidently matched motorways; the same relaxation on surface
  # roads creates gaps at real stops. Strict/lead/control/validity guards stay intact.
  dip = .3 if inputs.motorway else .1
  return (inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
          and inputs.model_accel >= -.1 - 1e-6 and not strict_stop_bound(inputs)
          and inputs.plan_v_min >= inputs.plan_v_start - dip
          and (inputs.motorway or inputs.plan_tail_max <= inputs.plan_v_start + tolerance)
          and not inputs.lead_reason and inputs.map_evidence is not MapEvidence.CONTROL_AHEAD
          and inputs.plan_tail_min >= inputs.plan_v_start - tolerance
          and abs(inputs.plan_end_accel) <= .1 and inputs.plan_tail_max - inputs.plan_tail_min <= .25)


def backing_of(inputs: ArbiterInputs) -> Backing:
  """What would back the model's authority on these inputs, statelessly (Autospeed, where the model is always in, and
  the replay). The arbiter's own classification also bounds a developing stop to one horizon."""
  if not inputs.long_active:
    return Backing.NONE
  ask = model_ask(inputs)
  standstill_like = inputs.standstill or inputs.v_ego <= CREEP_V
  stopping = stop_bound(inputs)
  allowed = map_allows(inputs.map_evidence) or stopping
  if inputs.motorway and inputs.map_evidence is not MapEvidence.CONTROL_AHEAD and not strict_stop_bound(inputs):
    allowed = False  # the motorway gate's sustained-brake exception is stateful; the arbiter's own classification has it
  return SpeedArbiter._classify(inputs, ask, standstill_like, strict_stop_bound(inputs), developing_stop(inputs, ask),
                                (ask.any or stopping) and allowed)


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


@dataclass(slots=True)
class ControlState:
  """Identity-scoped stop/release memory; replaced atomically on a map transition."""
  control_id: int | None = None
  hold: Hold = Hold.NONE
  released: bool = False
  driver_released: bool = False
  sign_released: bool = False
  go_latched: bool = False
  go_frames: int = 0
  stop_request_frames: int = 0
  release_stop_cleared: bool = False
  release_clear_frames: int = 0
  release_seen_clear: bool = False
  release_frames: int = 0
  control_unknown_frames: int = 0
  control_unknown_travel: float = 0.


class SpeedArbiter:
  def __init__(self) -> None:
    self.control = ControlState()
    self.departing = False  # accepted departure survives loss/change of the mapped control
    self.model_controls_speed = False
    self.reason = Reason.NONE
    self.enter_frames = 0
    self.clear_frames = 0
    self.reset_confirmed = False
    self.dwell_frames = 0
    self.driver_go_prev = False
    self.motorway_brake_frames = 0
    self.motorway_moderate_frames = 0
    self.stopped_latched = False  # the truck has actually stopped (standstill or below STOPPED_V) since it last crept above CREEP_V
    self.backing = Backing.NONE
    self.no_reason_frames = 0  # consecutive frames the model kept the speed with reason none (bounded retention)
    self.ambiguous_frames = 0  # consecutive frames an ambiguous weak admission on CLEAR/EXCLUDED has stayed unbacked
    self.ambiguous_inhibited = False  # the ambiguous clause is off on CLEAR/EXCLUDED until the model asks or evidence appears
    self.developing_frames = 0  # frames a developing stop has backed the model without strict evidence

  def reset(self) -> None:
    """Openpilot is not controlling the speed: start from cruise next time it is."""
    self.__init__()

  def update(self, inputs: ArbiterInputs) -> ArbiterOutput:
    if not inputs.long_active:
      self.reset()
      return ArbiterOutput(False, Reason.NONE, hard=False, go=False, asking=False, suppressed=False)
    self._update_inhibition(inputs)

    driver_go = inputs.driver_go and not self.driver_go_prev
    self.driver_go_prev = inputs.driver_go
    ask = model_ask(inputs)
    firm_brake = inputs.model_valid and inputs.plan_valid and inputs.model_accel <= MOTORWAY_BRAKE_ACCEL
    self.motorway_brake_frames = self.motorway_brake_frames + 1 if firm_brake else 0
    moderate_brake = inputs.model_valid and inputs.plan_valid and inputs.model_accel <= MODEL_BRAKE_ACCEL
    self.motorway_moderate_frames = self.motorway_moderate_frames + 1 if moderate_brake else 0
    sustained_brake = self.motorway_brake_frames >= MOTORWAY_BRAKE_FRAMES or self.motorway_moderate_frames >= MOTORWAY_MODERATE_FRAMES
    standstill_like = inputs.standstill or inputs.v_ego <= CREEP_V
    # The stop is only held once actually stopped. A crawl (creeping behind a lead, a dip past a released sign, the
    # last metres of a stop approach) keeps the model in on the standstill tier without forcing shouldStop; the hold
    # re-arms when the truck comes to rest and disarms once it is clearly moving again.
    if inputs.standstill or inputs.v_ego < STOPPED_V:
      self.stopped_latched = True
    elif not standstill_like:
      self.stopped_latched = False

    # UNKNOWN bridges bounded lookup outages. Replacing a control discards all
    # node-specific state, but a departure already accepted by the planner is not
    # owned by that node. Only a new unreleased sign ahead cancels it here.
    in_window = inputs.map_evidence is MapEvidence.CONTROL_AHEAD and -PASSED_CONTROL_DISTANCE_M <= inputs.control_distance_m <= HOLD_CONTROL_DISTANCE_M
    if inputs.map_evidence is MapEvidence.UNKNOWN:
      self.control.control_unknown_frames += 1
      self.control.control_unknown_travel += max(0., inputs.v_ego) * PLANNER_DT
      forget_control = self.control.control_id is not None and (self.control.control_unknown_frames > CONTROL_MEMORY_FRAMES
                        or self.control.control_unknown_travel > CONTROL_MEMORY_TRAVEL_M)
    else:
      self.control.control_unknown_frames = 0
      self.control.control_unknown_travel = 0.
      forget_control = ((self.control.control_id is not None and not in_window)
                        or (in_window and inputs.control_id != self.control.control_id))
    if forget_control:
      new_hold = control_at_standstill(inputs)
      if inputs.map_evidence is MapEvidence.UNKNOWN and self.control.hold is Hold.SIGN and not self.departing:
        # Expire identity/permissions, not an unresolved stop requirement. No new
        # control has been observed: map loss cannot turn SIGN into model-go LIGHT.
        new_hold = Hold.SIGN
      self.control = ControlState(control_id=inputs.control_id if in_window else None, hold=new_hold)
      if self.control.hold is Hold.SIGN and inputs.control_distance_m >= 0.:
        self.departing = False

    # Hold kind and positive go are latched independently. A brief invalid frame inhibits acceleration
    # in the planner but does not withdraw a confirmed departure and force another six-frame stop.
    if not standstill_like:
      self.departing = False
      self.control.hold = Hold.NONE
      self.control.released = self.control.driver_released = self.control.go_latched = False
      self.control.release_frames = 0
    elif not self.control.driver_released:
      mapped_hold = control_at_standstill(inputs)
      if mapped_hold is Hold.SIGN and self.control.hold is not Hold.SIGN:
        self.control.hold = Hold.SIGN
        self.departing = False
        self.control.released = False  # a model go cannot release a late mapped sign
      elif self.control.hold is Hold.NONE:
        self.control.hold = mapped_hold

    go_now = (standstill_like and inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
              and inputs.plan_x_end > GO_PLAN_X and not inputs.model_should_stop
              and inputs.model_accel > GO_ACCEL and not ask.any)
    self.control.go_frames = self.control.go_frames + 1 if go_now else 0
    model_go = self.control.go_frames >= GO_CONFIRM_FRAMES and self.control.hold is not Hold.SIGN
    valid_stop = (inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
                  and (inputs.model_should_stop or (inputs.model_accel <= MODEL_BRAKE_ACCEL and inputs.plan_v_min < STOP_PLAN_V)))
    # A driver release consumes the old stop request. Only a new, valid onset may
    # revoke it; hard braking/FCW/close lead still revoke on the very same frame.
    release_clear = (self.control.released or self.departing) and not valid_stop and inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
    self.control.release_clear_frames = self.control.release_clear_frames + 1 if release_clear else 0
    if release_clear:
      self.control.release_seen_clear = True
    if self.control.release_clear_frames >= RELEASE_RESET_FRAMES:
      self.control.release_stop_cleared = True
    # A near-zero first point is normal while pulling away. A renewed shouldStop
    # with an entire stopped tail is stronger evidence than a soft action/flag flicker.
    renewed_stop = self.control.release_seen_clear and inputs.model_should_stop and inputs.plan_tail_max < STOP_PLAN_V and inputs.plan_v_end <= .5
    fresh_stop = valid_stop and (not self.control.driver_released or self.control.release_stop_cleared or renewed_stop)
    self.control.stop_request_frames = self.control.stop_request_frames + 1 if fresh_stop and (self.control.released or self.departing) else 0
    # A release the model has not accepted lapses: while it keeps the speed (a braking request it will not drop, or
    # inputs that stay invalid) the press is not a departure, and a later frame must not depart on it.
    self.control.release_frames = self.control.release_frames + 1 if self.control.released and standstill_like and self.model_controls_speed else 0
    expired = self.control.release_frames >= RELEASE_EXPIRE_FRAMES
    if expired:
      # the lapsed release is cleared first, so a fresh press on this very frame is a new release
      self.control.released = self.control.driver_released = self.control.go_latched = False
      self.control.go_frames = 0
      self.control.release_frames = 0
    if ask.hard or inputs.lead_stopped_close or self.control.stop_request_frames >= ENTER_CONFIRM_FRAMES:
      self.departing = False
      self.control.released = self.control.driver_released = self.control.go_latched = False
      self.control.go_frames = 0
      self.control.release_frames = 0
    elif standstill_like and (driver_go or (model_go and inputs.model_valid and inputs.longitudinal_valid)):
      # the driver's press is latched whatever the inputs say this frame; it takes effect on a valid frame
      if not self.control.released:
        self.control.driver_released = driver_go
        if driver_go and self.control.hold is Hold.SIGN:
          self.control.sign_released = inputs.control_id is not None
        self.control.release_stop_cleared = False
        self.control.release_clear_frames = 0
        self.control.release_seen_clear = False
      self.control.released = True
    go = standstill_like and (self.departing or (self.control.released and (self.control.go_latched or (inputs.model_valid and inputs.longitudinal_valid))))
    if go:
      self.control.go_latched = True
    # An unreleased mapped stop sign still ahead is held at any crawl speed inside its window (R6: the truck stops
    # at the sign, whatever the model does); a released or passed sign only once actually stopped again.
    sign_ahead = self.control.hold is Hold.SIGN and not self.control.driver_released and not self.control.sign_released and inputs.control_distance_m >= 0.
    hold_stop = standstill_like and not go and (self.stopped_latched or sign_ahead)

    reset = reset_evidence(inputs)
    if not reset and not (self.reset_confirmed and action_only_preference(inputs)):
      self.reset_confirmed = False
    strict = strict_stop_bound(inputs)
    stopping = stop_bound(inputs, self.ambiguous_inhibited) and not self.reset_confirmed
    allowed = map_allows(inputs.map_evidence) or stopping
    # W limits NEW admissions only. Existing braking authority survives every road/map transition.
    if (inputs.motorway and inputs.map_evidence is not MapEvidence.CONTROL_AHEAD
        and not strict_stop_bound(inputs) and not sustained_brake):
      allowed = False
    elif inputs.motorway and sustained_brake:
      allowed = True
    request = (ask.any or stopping) and (ask.hard or not self.reset_confirmed)
    unmapped_stop = inputs.map_evidence in (MapEvidence.CLEAR, MapEvidence.EXCLUDED) and strict and allowed
    reason = Reason.UNMAPPED_STOP if unmapped_stop and not ask.hard else (
      Reason.STOP_AHEAD if stopping and not ask.any else ask.reason)
    # What would back the model's authority this frame, credible or not (the request classification is the same
    # whether it is in or not, so the guard's refusal is judged on the same evidence as retention).
    developing = developing_stop(inputs, ask) and self.developing_frames < DEVELOPING_STOP_FRAMES
    backing = self._classify(inputs, ask, standstill_like, strict, developing, request and allowed)
    # The guard asks for cruise: only credible backing keeps or admits the model. Hard requests are never refused.
    guard_refused = inputs.guard_recover and backing not in CREDIBLE and not ask.hard
    # Bounded retention above the hand-back speed with valid inputs and no evidence-backed reason (see the docstring).
    unbacked = (not standstill_like and inputs.model_valid and inputs.longitudinal_valid and inputs.plan_valid
                and not inputs.lead_reason and inputs.map_evidence is not MapEvidence.CONTROL_AHEAD and not strict
                and inputs.v_ego >= HANDBACK_MIN_SPEED)

    if self.model_controls_speed:
      self.dwell_frames += 1
      self.clear_frames = self.clear_frames + 1 if reset and not standstill_like else 0
      if ask.hard:
        self.reason = ask.reason
      elif standstill_like:
        self.reason = Reason.STANDSTILL
      elif request and allowed:
        self.reason = reason
      else:
        self.reason = Reason.NONE  # authority may persist, but a past stop is not current telemetry
      # No map/settling threshold may discard ongoing braking. Confirm affirmative reset
      # for a full second; the existing stop-release latch remains the standstill exception.
      quiet = self.clear_frames >= EXIT_CLEAR_FRAMES and inputs.v_ego >= HANDBACK_MIN_SPEED
      released = go and inputs.model_accel >= 0
      # reason none: the model keeps the speed with no request the gate honours (a non-braking request, a demonstrably
      # settled lower speed, a braking request the motorway gate refuses after a transition) for NO_REASON_FRAMES at
      # most. Then cruise has it back, eased as any hand-back. The speed guard acts sooner on a real deficit.
      no_reason = unbacked and self.reason is Reason.NONE
      self.no_reason_frames = self.no_reason_frames + 1 if no_reason else 0
      expired = no_reason and self.no_reason_frames >= NO_REASON_FRAMES
      # an ambiguous weak admission on CLEAR/EXCLUDED is provisional: it must become evidence-backed
      ambiguous_only = (unbacked and backing is Backing.REQUEST and not ask.any
                        and inputs.map_evidence in (MapEvidence.CLEAR, MapEvidence.EXCLUDED))
      self.ambiguous_frames = self.ambiguous_frames + 1 if ambiguous_only else 0
      if ambiguous_only and self.ambiguous_frames >= AMBIGUOUS_CLEAR_FRAMES:
        expired = True
        self.ambiguous_inhibited = True
      self.developing_frames = self.developing_frames + 1 if backing is Backing.DEVELOPING else (0 if strict else self.developing_frames)
      if not ask.hard and (released or quiet or expired or guard_refused):
        self.departing = released
        self.model_controls_speed = False
        self.reset_confirmed = quiet
        self.reason = Reason.NONE
        self.enter_frames = 0
        self.dwell_frames = 0
        self.no_reason_frames = self.ambiguous_frames = 0
    else:
      self.no_reason_frames = self.ambiguous_frames = 0
      if ask.hard:
        self._enter(ask.reason)
      elif standstill_like and not go:
        self._enter(Reason.STANDSTILL)
      elif guard_refused:
        self.enter_frames = 0  # the guard holds cruise: nothing short of credible evidence admits the model
      elif not go and inputs.motorway and sustained_brake:
        self._enter(ask.reason)
      elif not go and stopping and allowed:
        self._enter(reason)  # never delay a possible stop because the map lacks its control
      elif not go and request and allowed:
        self.enter_frames += 1
        if self.enter_frames >= ENTER_CONFIRM_FRAMES:
          self._enter(ask.reason)
      else:
        self.enter_frames = 0
      if not self.model_controls_speed:
        self.developing_frames = 0 if strict or not developing_stop(inputs, ask) else self.developing_frames

    if go and not self.model_controls_speed:
      self.departing = True

    self.backing = backing if self.model_controls_speed else Backing.NONE
    suppressed = request and not ask.hard and not allowed and not standstill_like and not self.model_controls_speed
    return ArbiterOutput(self.model_controls_speed, self.reason, hard=ask.hard, go=go, asking=request, suppressed=suppressed,
                         hold=self.control.hold, hold_stop=hold_stop,
                         stop_braking=self.model_controls_speed and (strict or (inputs.motorway and sustained_brake)
                                                                    or inputs.map_evidence is MapEvidence.CONTROL_AHEAD),
                         backing=self.backing, guard_refused=guard_refused and not self.model_controls_speed)

  def _update_inhibition(self, inputs: ArbiterInputs) -> None:
    """The ambiguous clause is inhibited on CLEAR/EXCLUDED only until the model actually asks, strict evidence, a lead,
    a mapped control or UNKNOWN appears, or the truck slows to a crawl."""
    if not self.ambiguous_inhibited:
      return
    ask = model_ask(inputs)
    if (ask.any or strict_stop_bound(inputs) or inputs.lead_reason or inputs.fcw
        or inputs.map_evidence in (MapEvidence.UNKNOWN, MapEvidence.CONTROL_AHEAD) or inputs.v_ego <= CREEP_V):
      self.ambiguous_inhibited = False

  @staticmethod
  def _classify(inputs: ArbiterInputs, ask: Ask, standstill_like: bool, strict: bool, developing: bool, honoured: bool) -> Backing:
    if ask.hard:
      return Backing.HARD
    if standstill_like:
      return Backing.STANDSTILL
    if strict:
      return Backing.STRICT_STOP
    if inputs.map_evidence is MapEvidence.CONTROL_AHEAD:
      return Backing.CONTROL
    if inputs.lead_reason:
      return Backing.LEAD
    if developing:
      return Backing.DEVELOPING
    return Backing.REQUEST if honoured else Backing.RETAINED

  def _enter(self, reason: Reason) -> None:
    self.model_controls_speed = True
    self.reason = reason
    self.enter_frames = 0
    self.clear_frames = 0
    self.dwell_frames = 0
