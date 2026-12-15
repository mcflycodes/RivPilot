"""The final-limiter explanation: why the planner's acceleration is what it is, published every planner frame.

The planner fills a `FinalLimiter` after its final selection (`longitudinal_planner.py`) and `publish` writes it to
`longitudinalPlanSP.finalLimiter`. Pure data: no messaging or params imports beyond the cereal enums.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import CREDIBLE, Backing

# candidate kinds, as the capnp `FinalLimiter.Candidate.Kind` names
MPC = "mpc"
CRUISE = "cruise"
MODEL = "model"
LEAD_GUARD = "leadGuard"
LEAD_BRAKE = "leadBrake"
HOLD_STOP = "holdStop"
CURVE = "curve"
NONE = "none"
# post-minimum limiters, as the capnp `FinalLimiter.Limiter` names
LIMIT_NONE = "none"
LIMIT_HANDBACK = "handbackEasing"
LIMIT_INVALID = "invalidInputs"
LIMIT_RECOVERY = "recoveryRamp"

AUTHORITY = {  # arbiter backing -> capnp `FinalLimiter.Authority`
  Backing.NONE: "cruise",
  Backing.HARD: "hard",
  Backing.STANDSTILL: "standstill",
  Backing.STRICT_STOP: "strictStop",
  Backing.CONTROL: "mappedControl",
  Backing.LEAD: "lead",
  Backing.DEVELOPING: "developingStop",
  Backing.REQUEST: "request",
  Backing.RETAINED: "retained",
}


@dataclass(frozen=True, slots=True)
class Candidate:
  kind: str
  accel: float
  should_stop: bool


@dataclass(slots=True)
class FinalLimiter:
  base_target: float = 0.  # m/s: the effective base target (driver selection capped by SLA/curve/map caps)
  base_source: int = 0  # LongitudinalPlanSource of the cap that set it
  candidates: list[Candidate] = field(default_factory=list)
  winner: str = NONE
  limiter: str = LIMIT_NONE
  stop_owner: str = NONE
  model_valid: bool = True
  radar_valid: bool = True
  mpc_valid: bool = True
  plan_valid: bool = True
  model_authority: str = "cruise"
  model_retained: bool = False  # the model has the speed without an evidence-backed reason
  model_refused: bool = False  # evidence-backed arbiter refusal, not an uncorroborated slowdown
  lead_guard_remaining: float = 0.
  lead_brake_remaining: float = 0.
  recovering: bool = False
  blending: bool = False
  guard_recovery: bool = False
  a_final: float = 0.

  @property
  def inputs_healthy(self) -> bool:
    return self.model_valid and self.radar_valid and self.mpc_valid and self.plan_valid

  @staticmethod
  def authority(model_in: bool, combined_active: bool, backing: Backing) -> tuple[str, bool]:
    """(capnp Authority name, retained without an evidence-backed reason)."""
    if not model_in:
      return "cruise", False
    if not combined_active and backing not in CREDIBLE:
      return "autospeed", True  # Autospeed: the model is always in; without credible evidence its authority is the setting's
    return AUTHORITY[backing], backing not in CREDIBLE

  def publish(self, msg) -> None:
    """Fill longitudinalPlanSP.finalLimiter."""
    msg.baseTarget = _finite(self.base_target)
    msg.baseSource = self.base_source
    wire = msg.init("candidates", len(self.candidates))
    for slot, candidate in zip(wire, self.candidates, strict=True):
      slot.kind = candidate.kind
      slot.accel = _finite(candidate.accel)
      slot.shouldStop = bool(candidate.should_stop)
    msg.winner = self.winner
    msg.limiter = self.limiter
    msg.stopOwner = self.stop_owner
    msg.modelValid = bool(self.model_valid)
    msg.radarValid = bool(self.radar_valid)
    msg.mpcValid = bool(self.mpc_valid)
    msg.planValid = bool(self.plan_valid)
    msg.inputsHealthy = bool(self.inputs_healthy)
    msg.modelAuthority = self.model_authority
    msg.modelRetained = bool(self.model_retained)
    msg.modelRefused = bool(self.model_refused)
    msg.leadGuardRemaining = _finite(self.lead_guard_remaining)
    msg.leadBrakeRemaining = _finite(self.lead_brake_remaining)
    msg.recovering = bool(self.recovering)
    msg.blending = bool(self.blending)
    msg.guardRecovery = bool(self.guard_recovery)
    msg.aFinal = _finite(self.a_final)


def _finite(value: float) -> float:
  value = float(value)
  return value if math.isfinite(value) else 0.
