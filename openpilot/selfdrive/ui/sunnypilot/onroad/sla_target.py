"""Display the planner's authorized Assist target, never an unqualified resolver value.

Returns (target m/s, limit label, stale, confirmed limit): the confirmed limit is the adopted map limit in m/s while an
exact camera and map agreement holds (build 6, opt-in) and the limit is a sane value, else 0. The HUD then shows that
limit as the set speed with the label SIGN; the target stays the planner's offset-inclusive target."""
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
  confirmed = bool(getattr(assist, "signConfirmed", False)) and not assist.stale and math.isfinite(limit) and 0. < limit < 255. / 3.6
  if confirmed and getattr(assist, "signConfirmedRaise", False):
    label += " RAISED"  # build 6: the effective set speed is above the driver's selection
  return assist.vTarget, label, assist.stale, float(limit) if confirmed else 0.
