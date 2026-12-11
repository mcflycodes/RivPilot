"""Display the planner's authorized Assist target, never an unqualified resolver value."""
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
  if getattr(assist, "signConfirmedRaise", False):
    label += " RAISED"  # build 6: the target is above the driver's selection on a sign-confirmed raise
  return assist.vTarget, label, assist.stale
