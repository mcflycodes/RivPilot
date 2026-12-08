"""The planner's side of combined speed control: settings, message inputs, GPS hand-in and publication.

The planner calls `read_params` on its half-second refresh, `update` every frame before the arbitration between
cruise, lead and model, and `publish` when it sends longitudinalPlanSP. Everything that decides is in arbiter.py;
everything that reads the map is in map_corroboration.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from openpilot.cereal import custom
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import (HANDBACK_MIN_SPEED, ArbiterInputs, ArbiterOutput, MapEvidence,
                                                                                Reason, SpeedArbiter)
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import MapCorroboration

PARAM = "RivPilotCombinedSpeed"
PLAN_POINTS = 33  # ModelConstants.IDX_N: a complete model plan
GPS_SERVICE = "gpsLocationSP"  # the fused 20 Hz fix the map bridge also uses

ReasonMsg = custom.LongitudinalPlanSP.CombinedSpeed.Reason
MapEvidenceMsg = custom.LongitudinalPlanSP.CombinedSpeed.MapEvidence

REASON_TO_MSG = {
  Reason.NONE: ReasonMsg.none,
  Reason.HARD_BRAKE: ReasonMsg.hardBrake,
  Reason.FCW: ReasonMsg.fcw,
  Reason.STANDSTILL: ReasonMsg.standstill,
  Reason.STOP_AHEAD: ReasonMsg.stopAhead,
  Reason.SLOWING: ReasonMsg.slowing,
  Reason.BRAKING: ReasonMsg.braking,
  Reason.MODEL_STOP: ReasonMsg.modelStop,
}
EVIDENCE_TO_MSG = {
  MapEvidence.UNKNOWN: MapEvidenceMsg.unknown,
  MapEvidence.CONTROL_AHEAD: MapEvidenceMsg.controlAhead,
  MapEvidence.CLEAR: MapEvidenceMsg.clear,
  MapEvidence.EXCLUDED: MapEvidenceMsg.excluded,
}

OFF = ArbiterOutput(True, Reason.NONE, hard=False, go=False, asking=False, suppressed=False)


@dataclass(frozen=True, slots=True)
class Switch:
  model_controls_speed: bool
  blending: bool  # ease the change in over the planner's MODEL_SWITCH_JERK
  switched: bool


def switch_model(current: bool, wanted: bool, hard: bool, go: bool, reset_state: bool, v_ego: float) -> Switch:
  """Whether the planner may apply a change of who has the speed this frame.

  The model may come in at any speed. It is only left out below HANDBACK_MIN_SPEED while openpilot controls the
  speed when the model itself says go from the stop; otherwise a stop in progress would set off towards the set
  speed (the Legacy tap has the same backstop). A change is eased in unless nothing is being controlled (the planner
  resets its state anyway) or the request is hard (collision warning, hard braking), which is never delayed.
  """
  if wanted == current:
    return Switch(current, False, False)
  if not (reset_state or wanted or go or v_ego >= HANDBACK_MIN_SPEED):
    return Switch(current, False, False)
  return Switch(wanted, blending=not reset_state and not hard, switched=True)


def arbiter_inputs(sm, long_active: bool, fcw: bool, map_evidence: MapEvidence) -> ArbiterInputs:
  """One frame's inputs from the planner's messages. A short or missing plan is not a stop request."""
  cs = sm['carState']
  md = sm['modelV2']
  v_ego = float(cs.vEgo)
  x = md.position.x
  v = md.velocity.x
  plan_valid = len(x) == PLAN_POINTS and len(v) == PLAN_POINTS
  plan_x_end = float(x[-1]) if plan_valid else 0.0
  plan_v_min = float(min(v)) if plan_valid else v_ego
  if not (math.isfinite(plan_x_end) and math.isfinite(plan_v_min)):
    plan_valid, plan_x_end, plan_v_min = False, 0.0, v_ego
  accel = float(md.action.desiredAcceleration)
  if not math.isfinite(accel):
    accel = 0.0
  return ArbiterInputs(v_ego=v_ego, long_active=long_active, model_accel=accel, model_should_stop=bool(md.action.shouldStop),
                       plan_x_end=plan_x_end, plan_v_min=plan_v_min, plan_valid=plan_valid, fcw=fcw,
                       map_evidence=map_evidence, standstill=bool(cs.standstill))


class CombinedSpeedControl:
  def __init__(self, params, map_corroboration: MapCorroboration | None = None):
    self.params = params
    self.enabled = self._read()
    self.map = map_corroboration if map_corroboration is not None else MapCorroboration.from_directory()
    self.arbiter = SpeedArbiter()
    self.output = OFF
    self.evidence = self.map.evidence()

  def _read(self) -> bool:
    return bool(self.params.get_bool(PARAM))

  def read_params(self) -> None:
    self.enabled = self._read()

  def _feed_gps(self, sm, now: float) -> None:
    if GPS_SERVICE not in sm.recv_frame or sm.recv_frame[GPS_SERVICE] <= 0:
      return
    gps = sm[GPS_SERVICE]
    self.map.submit(gps.latitude, gps.longitude, gps.bearingDeg, gps.speed, gps.horizontalAccuracy, gps.bearingAccuracyDeg,
                    bool(gps.hasFix and gps.gpsOK), sm.logMonoTime[GPS_SERVICE] / 1e9)

  def update(self, sm, long_active: bool, fcw: bool, now: float) -> ArbiterOutput:
    """`now` is the planner's monotonic time in seconds, the clock of the message timestamps."""
    if not self.enabled:
      self.arbiter.reset()
      self.evidence = self.map.evidence(now)
      self.output = OFF
      return self.output
    self._feed_gps(sm, now)
    self.evidence = self.map.evidence(now)
    self.output = self.arbiter.update(arbiter_inputs(sm, long_active, fcw, self.evidence.kind))
    return self.output

  def publish(self, msg) -> None:
    """Fill longitudinalPlanSP.combinedSpeed."""
    msg.enabled = bool(self.enabled)
    msg.modelControls = bool(self.output.model_controls_speed)
    msg.reason = REASON_TO_MSG[self.output.reason]
    msg.mapEvidence = EVIDENCE_TO_MSG[self.evidence.kind]
    msg.mapAvailable = bool(self.map.available)
    msg.mapControlDistance = float(self.evidence.distance_m)
    msg.mapControlKind = self.evidence.control_kind or ""
    msg.mapStatus = self.evidence.status or ""
    msg.asking = bool(self.output.asking)
    msg.suppressed = bool(self.output.suppressed)
    msg.go = bool(self.output.go)
