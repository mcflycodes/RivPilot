"""The planner's side of combined speed control: settings, message inputs, GPS hand-in and publication.

The planner calls `read_params` on its half-second refresh, `update` every frame (after the lead MPC has solved, so
the collision warning is this cycle's) before the arbitration between cruise, lead and model, or `idle` when the
setting is off, and `publish` when it sends longitudinalPlanSP. Everything that decides is in arbiter.py;
everything that reads the map is in map_corroboration.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from opendbc.car import structs
from openpilot.cereal import custom
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.exception_guard import log_exception
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import (HANDBACK_MIN_SPEED, ArbiterInputs, ArbiterOutput, Hold,
                                                                                MapEvidence, Reason, SpeedArbiter, reset_evidence, model_ask)
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import (Evidence, MapCorroboration, MAX_SAMPLE_AGE_S,
                                                                                      MAX_HORIZONTAL_ACCURACY_M, MAX_BEARING_ACCURACY_DEG,
                                                                                      MIN_BEARING_SPEED, stopping_horizon_m)

PARAM = "RivPilotCombinedSpeed"
PLAN_POINTS = 33  # ModelConstants.IDX_N: a complete model plan
GPS_SERVICE = "gpsLocationSP"  # the fused 20 Hz fix the map bridge also uses
LEAD_STOPPED_V = 0.5  # m/s: the radar lead is standing
LEAD_STOPPED_DISTANCE_M = 15.0  # m: close enough that a departure would be into it
LEAD_REASON_HEADWAY_S = 2.5  # s: a lead inside this headway is a reason for the model's slowdown ...
LEAD_REASON_MIN_DISTANCE_M = 30.0  # m: ... or inside this at low speed ...
LEAD_REASON_MAX_DISTANCE_M = 50.0
LEAD_REASON_MAX_HEADWAY_S = 5.0
LEAD_REASON_CLOSING_V = 0.5
LEAD_REASON_SPEED_MARGIN = 3.0  # m/s: a forecast much slower than the lead is not explained by following it
ButtonType = structs.CarState.ButtonEvent.Type
GO_BUTTONS = (ButtonType.accelCruise, ButtonType.resumeCruise)  # the resume path selfdrived uses

ReasonMsg = custom.LongitudinalPlanSP.CombinedSpeed.Reason
MapEvidenceMsg = custom.LongitudinalPlanSP.CombinedSpeed.MapEvidence
HoldMsg = custom.LongitudinalPlanSP.CombinedSpeed.Hold

REASON_TO_MSG = {
  Reason.NONE: ReasonMsg.none,
  Reason.HARD_BRAKE: ReasonMsg.hardBrake,
  Reason.FCW: ReasonMsg.fcw,
  Reason.STANDSTILL: ReasonMsg.standstill,
  Reason.STOP_AHEAD: ReasonMsg.stopAhead,
  Reason.SLOWING: ReasonMsg.slowing,
  Reason.BRAKING: ReasonMsg.braking,
  Reason.MODEL_STOP: ReasonMsg.modelStop,
  Reason.UNMAPPED_STOP: ReasonMsg.unmappedStop,
}
EVIDENCE_TO_MSG = {
  MapEvidence.UNKNOWN: MapEvidenceMsg.unknown,
  MapEvidence.CONTROL_AHEAD: MapEvidenceMsg.controlAhead,
  MapEvidence.CLEAR: MapEvidenceMsg.clear,
  MapEvidence.EXCLUDED: MapEvidenceMsg.excluded,
}
HOLD_TO_MSG = {Hold.NONE: HoldMsg.none, Hold.SIGN: HoldMsg.sign, Hold.LIGHT: HoldMsg.light}

OFF = ArbiterOutput(True, Reason.NONE, hard=False, go=False, asking=False, suppressed=False)


@dataclass(frozen=True, slots=True)
class Switch:
  model_controls_speed: bool
  blending: bool  # ease the change in over the planner's MODEL_SWITCH_JERK
  switched: bool


def switch_model(current: bool, wanted: bool, hard: bool, go: bool, reset_state: bool, v_ego: float) -> Switch:
  """Whether the planner may apply a change of who has the speed this frame.

  The model may come in at any speed. It is only left out below HANDBACK_MIN_SPEED while openpilot controls the
  speed when the stop is released (`go`); otherwise a stop in progress would set off towards the set speed (the
  Legacy tap has the same backstop). A change is eased in unless nothing is being controlled (the planner resets its
  state anyway) or the request is hard (collision warning, hard braking), which is never delayed.
  """
  if wanted == current:
    return Switch(current, False, False)
  if not (reset_state or wanted or go or v_ego >= HANDBACK_MIN_SPEED):
    return Switch(current, False, False)
  return Switch(wanted, blending=not reset_state and not hard, switched=True)


def service_ok(sm, service: str) -> bool:
  """The message is alive and valid this frame; a SubMaster without those tables (tests, replay) counts as fine."""
  alive = getattr(sm, "alive", None)
  valid = getattr(sm, "valid", None)
  ok = True
  if isinstance(alive, dict):
    ok = ok and bool(alive.get(service, True))
  if isinstance(valid, dict):
    ok = ok and bool(valid.get(service, True))
  return ok


def radar_ok(sm) -> bool:
  try:
    radar = sm["radarState"]
  except KeyError:
    return False
  if not service_ok(sm, "radarState"):
    return False
  errors = radar.radarErrors
  if errors.canError or errors.radarFault or errors.wrongConfig or errors.radarUnavailableTemporary:
    return False
  return all(not lead.present or all(math.isfinite(float(value)) for value in
             (lead.dRel, lead.vLead, lead.aLeadK, lead.aLeadTau, lead.modelProb)) for lead in (radar.leadOne, radar.leadTwo))


def driver_go(cs) -> bool:
  """The driver's positive go: the gas, or a resume/accelerate press (selfdrived's resume path)."""
  if cs.gasPressed:
    return True
  return any(be.type == ButtonType.resumeCruise or (be.pressed and be.type == ButtonType.accelCruise) for be in cs.buttonEvents)


class DriverIntent:
  """Consume selfdrived's 100 Hz button indications exactly once at the model rate."""
  def __init__(self):
    self.release_toggle = None

  def update(self, sm) -> bool:
    go = driver_go(sm['carState'])
    try:
      state = sm['selfdriveStateSP']
    except KeyError:
      return go
    toggle = int(state.buttonsReleaseToggle)
    releases = 0 if self.release_toggle is None else toggle ^ self.release_toggle
    self.release_toggle = toggle
    mask = sum(1 << int(button) for button in GO_BUTTONS)
    return go or bool((int(state.buttonsPressed) | releases) & mask)


def closing_lead(sm, *, retaining: bool = False) -> bool:
  """Urgent closing envelope, independently of model authority.

  A >0.3 m/s margin rejects relative-speed noise. TTC <15 s covers the native
  8 s approach before MPC braking; 2 s headway covers nearby slower traffic.
  Once active, closing >0.1 m/s retains the guard. The planner times quiet
  reported tracks separately from track loss; neither changes this raw rule.
  """
  try:
    radar = sm['radarState']
    v_ego = float(sm['carState'].vEgo)
  except KeyError:
    return False
  if not math.isfinite(v_ego):
    return False
  for lead in (radar.leadOne, radar.leadTwo):
    gap, speed = float(lead.dRel), float(lead.vLead)
    if not lead.present or not all(map(math.isfinite, (gap, speed))) or gap < 0.:
      continue
    closing = v_ego - speed
    if (retaining and closing > .1) or (not retaining and closing > .3 and (gap < 15. * closing or gap < 2. * v_ego)):
      return True
  return False


def lead_braking(sm, *, retaining: bool = False, relevant: bool = False) -> bool:
  """Real closing evidence for ANY model brake, including weak motorway requests.

  Match the guard's >0.3 / >0.1 m/s entry/retention margins. Inside five seconds
  the lead may explain braking before the urgent guard's TTC / two-second envelope.
  A firm (<=-1 m/s^2) model brake and a forecast-relevant lead also corroborate
  smaller positive closure: neither alone is sufficient. Apply the brake on that
  frame without latching model authority. There is no provisional admission cap.
  """
  if not radar_ok(sm) or not service_ok(sm, 'modelV2') or sm['modelV2'].action.desiredAcceleration >= 0.:
    return False
  v_ego = float(sm['carState'].vEgo)
  return any(lead.present and lead.radar and 0. <= lead.dRel <= max(LEAD_REASON_MAX_DISTANCE_M, LEAD_REASON_MAX_HEADWAY_S * v_ego)
             and (v_ego - lead.vLead > (.1 if retaining else .3)
                  or (relevant and sm['modelV2'].action.desiredAcceleration <= -1. and v_ego > lead.vLead))
             for lead in (sm['radarState'].leadOne, sm['radarState'].leadTwo))


def lead_closing_speed(sm) -> float | None:
  """Fastest finite closing radar track; used only to taper an already active guard."""
  try:
    radar, v_ego = sm['radarState'], float(sm['carState'].vEgo)
  except KeyError:
    return None
  rates = [v_ego - float(lead.vLead) for lead in (radar.leadOne, radar.leadTwo)
           if lead.present and math.isfinite(float(lead.vLead)) and math.isfinite(float(lead.dRel)) and float(lead.dRel) >= 0.]
  return max(rates) if rates and math.isfinite(v_ego) else None


def lead_is_reason(radar, v_ego: float, v_target: float, model_target: float | None = None) -> bool:
  """Retain nearby following, actual closing, or a forecast consistent with a slower lead.

  Beyond five seconds / 50 m a lead cannot keep an unrelated preference. Inside
  that bound, a pulling-away lead only explains a forecast within 3 m/s of its
  speed. The independent radar MPC continues following after hand-back.
  """
  forecast = v_ego if model_target is None else model_target
  for lead in (radar.leadOne, radar.leadTwo):
    if not lead.present:
      continue
    gap, speed = float(lead.dRel), float(lead.vLead)
    if not math.isfinite(gap) or not 0. <= gap <= max(LEAD_REASON_MAX_DISTANCE_M, LEAD_REASON_MAX_HEADWAY_S * v_ego):
      continue
    if not math.isfinite(speed):
      return True  # invalid radar blocks reset independently too
    if gap <= max(LEAD_REASON_MIN_DISTANCE_M, LEAD_REASON_HEADWAY_S * v_ego) or speed < v_ego - LEAD_REASON_CLOSING_V:
      return True
    if math.isfinite(v_target) and speed < v_target - .1 and forecast >= speed - LEAD_REASON_SPEED_MARGIN:
      return True
  return False


def lead_stopped_close(sm) -> bool:
  try:
    radar = sm["radarState"]
  except KeyError:
    return False
  # A secondary vision-only hypothesis must not indefinitely veto a driver
  # release. Keep the primary stop protection; require radar matching for leadTwo.
  return any(bool(lead.present) and (index == 0 or bool(lead.radar))
             and float(lead.vLead) < LEAD_STOPPED_V and 0.0 <= float(lead.dRel) < LEAD_STOPPED_DISTANCE_M
             for index, lead in enumerate((radar.leadOne, radar.leadTwo)))


def arbiter_inputs(sm, long_active: bool, fcw: bool, evidence: Evidence, model_valid: bool = True, longitudinal_valid: bool = True,
                   driver_release: bool = False, nonmodel_target: float | None = None) -> ArbiterInputs:
  """One frame's inputs from the planner's messages. A short or missing plan is not a stop request."""
  cs = sm['carState']
  md = sm['modelV2']
  v_ego = float(cs.vEgo)
  x = md.position.x
  v = md.velocity.x
  times = list(md.position.t)
  plan_valid = (len(times) == PLAN_POINTS and all(math.isfinite(float(t)) for t in times)
                and all(b > a for a, b in zip(times, times[1:], strict=False)) and times[0] >= 0.
                and len(x) == PLAN_POINTS and len(v) == PLAN_POINTS
                and all(math.isfinite(float(a)) for a in (*x, *v)))
  plan_x_end = float(x[-1]) if plan_valid else 0.0
  plan_v_min = float(min(v)) if plan_valid else v_ego
  if not (math.isfinite(plan_x_end) and math.isfinite(plan_v_min)):
    plan_valid, plan_x_end, plan_v_min = False, 0.0, v_ego
  accel = float(md.action.desiredAcceleration)
  action_valid = math.isfinite(accel)
  if not action_valid:
    accel = 0.0
  # Require a genuinely settled, lower positive speed for the non-stop exception. Use
  # the last two seconds, not just the final point; accelerating or falling tails remain
  # ambiguous and cannot veto braking. A 5 m/s floor leaves crawl approaches admitted.
  tail = [float(speed) for t, speed in zip(times, v, strict=False) if plan_valid and t >= times[-1] - 2.]
  settled = bool(plan_valid and tail and min(tail) >= 5. and max(tail) - min(tail) <= .02
                 and abs(float(v[-1]) - tail[0]) <= .01 and float(v[-1]) < v_ego - .5)
  target = nonmodel_target if nonmodel_target is not None else float(getattr(cs, 'vCruise', 0.)) / 3.6
  try:
    lead_reason = lead_is_reason(sm['radarState'], v_ego, target, float(v[-1]) if plan_valid else v_ego)
  except KeyError:
    lead_reason = False
  return ArbiterInputs(nonmodel_target=target, plan_tail_min=min(tail) if tail else 0., plan_tail_max=max(tail) if tail else 0.,
                       lead_reason=lead_reason,
                       junction_clear=(getattr(evidence, "junction_clear", False) and evidence.highway in {"primary", "trunk", "secondary"}
                                       and evidence.horizon_m >= stopping_horizon_m(v_ego)),
                       v_ego=v_ego, long_active=long_active, model_accel=accel, model_should_stop=bool(md.action.shouldStop),
                       plan_x_end=plan_x_end, plan_v_min=plan_v_min, plan_valid=plan_valid, fcw=fcw,
                       map_evidence=evidence.kind, motorway=evidence.highway == "motorway", standstill=bool(cs.standstill), model_valid=model_valid,
                       longitudinal_valid=longitudinal_valid and radar_ok(sm) and plan_valid and action_valid,
                       control_kind=evidence.control_kind if evidence.kind is MapEvidence.CONTROL_AHEAD else "",
                       control_distance_m=float(evidence.distance_m), control_id=evidence.control_id, plan_settled=settled,
                       plan_v_start=float(v[0]) if plan_valid else 0., plan_v_end=float(v[-1]) if plan_valid else 0.,
                       plan_end_accel=(float(v[-1]) - float(v[-6])) / (times[-1] - times[-6]) if plan_valid else 0.,
                       driver_go=driver_release or driver_go(cs), lead_stopped_close=lead_stopped_close(sm))


class CombinedSpeedControl:
  def __init__(self, params, map_corroboration: MapCorroboration | None = None):
    self.params = params
    self.enabled = self._read()
    self.map = map_corroboration if map_corroboration is not None else MapCorroboration.from_directory()
    self.arbiter = SpeedArbiter()
    self.driver_intent = DriverIntent()
    self.output = OFF
    self.lead_braking = False
    self.active = False  # the arbiter decided this frame (setting on, Legacy off)
    self.model_valid = True
    self.acceleration_allowed = False
    self.evidence = self.map.evidence()
    self._refusal_logged = False
    self.inputs: ArbiterInputs | None = None  # this frame's arbiter inputs (the speed guard reads the evidence behind the decision)

  def _read(self) -> bool:
    try:
      return self.params.get_bool(PARAM) is True
    except Exception:
      log_exception(self, "Combined speed opt-in read failed")
      # Experimental longitudinal behavior requires an explicit, readable opt-in.
      return False

  def read_params(self) -> None:
    self.enabled = self._read()

  def _feed_gps(self, sm, now: float) -> bool:
    timestamps = getattr(sm, "logMonoTime", {})
    for service in (GPS_SERVICE, "gpsLocationExternal"):
      stamp = timestamps.get(service, 0) / 1e9
      if stamp <= 0 or not -.1 <= now - stamp <= MAX_SAMPLE_AGE_S or not service_ok(sm, service):
        continue
      try:
        gps = sm[service]
      except KeyError:
        continue
      usable = (gps.hasFix and (service != GPS_SERVICE or gps.gpsOK)
                and all(math.isfinite(v) for v in (gps.latitude, gps.longitude, gps.bearingDeg, gps.speed, gps.horizontalAccuracy))
                and 0 < gps.horizontalAccuracy <= MAX_HORIZONTAL_ACCURACY_M
                and -90 < gps.latitude < 90 and -180 <= gps.longitude <= 180)
      if not usable:
        continue
      self.map.submit(gps.latitude, gps.longitude, gps.bearingDeg, gps.speed, gps.horizontalAccuracy, gps.bearingAccuracyDeg,
                      True, stamp)
      return (gps.speed >= MIN_BEARING_SPEED and math.isfinite(gps.bearingAccuracyDeg)
              and 0 <= gps.bearingAccuracyDeg <= MAX_BEARING_ACCURACY_DEG)
    # Neither source can support a current road class; do not refresh old evidence.
    self.map.submit(0., 0., 0., 0., 0., 0., False, now)
    return False

  def idle(self, now: float, model_controls_speed: bool) -> ArbiterOutput:
    """The setting is off or Legacy is on: the arbiter does not decide; publish what the planner is doing."""
    self.arbiter.reset()
    self.lead_braking = False
    self.active = False
    self.inputs = None
    self.evidence = self.map.evidence(now)
    self.output = ArbiterOutput(model_controls_speed, Reason.NONE, hard=False, go=False, asking=False, suppressed=False)
    return self.output

  def update(self, sm, long_active: bool, fcw: bool, now: float, model_valid: bool = True, longitudinal_valid: bool = True,
             nonmodel_target: float | None = None, retain_lead_brake: bool = False, guard_recover: bool = False, curve_clear: bool = False) -> ArbiterOutput:
    """`now` is the planner's monotonic time in seconds, the clock of the message timestamps. `fcw` must be this
    cycle's solve. `guard_recover` is the speed guard's request for cruise (speed_guard.py)."""
    self.active = True
    self.model_valid = model_valid
    gps_valid = self._feed_gps(sm, now)
    self.evidence = self.map.evidence(now)
    inputs = arbiter_inputs(sm, long_active, fcw, self.evidence, model_valid, longitudinal_valid, self.driver_intent.update(sm), nonmodel_target)
    # CLEAR is necessary but insufficient: no track, current GPS/map proof over the
    # stopping horizon, healthy nonbraking forecasts, and no curve or driver action.
    evidence = self.evidence
    no_track = not any(getattr(sm['radarState'], name).present for name in ('leadOne', 'leadTwo'))
    clearance = (gps_valid and self.map.available and evidence.kind is MapEvidence.CLEAR
                 and not evidence.status.startswith("held:")
                 and -.1 <= now - evidence.mono_time <= MAX_SAMPLE_AGE_S
                 and evidence.horizon_m >= stopping_horizon_m(inputs.v_ego)
                 and curve_clear and no_track and not retain_lead_brake
                 and reset_evidence(inputs) and inputs.model_accel >= 0. and not model_ask(inputs).any
                 and not sm['carState'].gasPressed and not sm['carState'].brakePressed
                 and not sm['controlsState'].forceDecel)
    inputs = replace(inputs, guard_recover=guard_recover, guard_clearance=clearance)
    self.inputs = inputs
    self.lead_braking = (long_active and inputs.model_valid and inputs.longitudinal_valid
                         and lead_braking(sm, retaining=self.lead_braking or retain_lead_brake, relevant=inputs.lead_reason))
    self.acceleration_allowed = inputs.model_valid and inputs.longitudinal_valid
    self.output = self.arbiter.update(inputs)
    if self.output.suppressed and not self._refusal_logged:
      cloudlog.warning(f"combined speed: slowdown refused by the map/road gate ({self.evidence.kind.value}, {self.evidence.status}, {self.evidence.highway}) "
                       + f"at {float(sm['carState'].vEgo):.1f} m/s; no mapped control, strict stop, confirmed firm brake or hard request admits it")
    self._refusal_logged = self.output.suppressed
    return self.output

  def applied(self, model_controls_speed: bool) -> None:
    """Publish and retain the authority actually accepted by the planner's switching rule."""
    self.arbiter.model_controls_speed = model_controls_speed
    self.output = replace(self.output, model_controls_speed=model_controls_speed,
                          suppressed=self.output.suppressed and not model_controls_speed)

  def publish(self, msg) -> None:
    """Fill longitudinalPlanSP.combinedSpeed."""
    msg.enabled = bool(self.enabled and self.active)
    msg.modelControls = bool(self.output.model_controls_speed)
    msg.reason = REASON_TO_MSG[self.output.reason]
    msg.mapEvidence = EVIDENCE_TO_MSG[self.evidence.kind]
    msg.mapAvailable = bool(self.map.available)
    msg.mapControlDistance = float(self.evidence.distance_m)
    msg.mapControlKind = self.evidence.control_kind or ""
    msg.mapStatus = (("motorway:" if self.output.suppressed and self.evidence.highway == "motorway" else "")
                     + (self.evidence.status or ""))
    msg.mapLookaheadDistance = float(self.evidence.horizon_m)
    msg.asking = bool(self.output.asking)
    msg.suppressed = bool(self.output.suppressed)
    msg.go = bool(self.output.go)
    msg.hold = HOLD_TO_MSG[self.output.hold]
    msg.holdStop = bool(self.output.hold_stop)
    msg.modelValid = bool(self.model_valid)
