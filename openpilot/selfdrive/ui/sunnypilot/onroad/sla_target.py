"""Display the planner's authorized Assist target, never an unqualified resolver value.

Returns (target m/s, limit label, stale, sign-confirmed): sign-confirmed while an exact camera and map agreement
makes the limit plus offset the effective set speed (build 6, opt-in), so the HUD can label the set-speed box SIGN."""
import math

from openpilot.common.constants import CV


def sla_target_display(sm, received, engaged, metric):
  if not received or not engaged or not sm.alive['longitudinalPlanSP'] or not sm.valid['longitudinalPlanSP']:
    return None
  assist = sm['longitudinalPlanSP'].speedLimit.assist
  if not assist.effectiveTargetValid or not math.isfinite(assist.vTarget) or not 0. < assist.vTarget < 255. / 3.6:
    return None
  limit = assist.appliedLimit
  label = f"LIMIT {round(limit * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH))}" if math.isfinite(limit) and limit > 0. else "NO LIMIT"
  if assist.stale:
    label += " STALE"
  confirmed = bool(getattr(assist, "signConfirmed", False)) and not assist.stale
  if confirmed and getattr(assist, "signConfirmedRaise", False):
    label += " RAISED"  # build 6: the effective set speed is above the driver's selection
  return assist.vTarget, label, assist.stale, confirmed
