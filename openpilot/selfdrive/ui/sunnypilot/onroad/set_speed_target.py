"""What the comma four's set-speed box shows: the driver's SET speed, and the planner's TARGET when it differs.

The big number is always the driver's cruise selection (carState.vCruiseCluster). When the planner's effective base
target (longitudinalPlanSP.finalLimiter.baseTarget: the selection capped or raised by Speed Limit Assist, curve or map
control, or a held limit) differs from it by at least 1 mph, a compact line under the box names that target and why,
for example LIMIT 38, LIMIT 29 HELD, SIGN 50, CURVE 41, MAP 35 or TARGET 44. Planners without the final-limiter
explanation fall back to the Assist target.

The box stays up under small alerts, compact below their text, and is hidden only under mid and full alerts.

Pure: no raylib or UI state, so the host gates test it directly.
"""
import math
from dataclasses import dataclass
from enum import Enum

from openpilot.cereal import custom, log
from openpilot.common.constants import CV

AlertSize = log.SelfdriveState.AlertSize
Source = custom.LongitudinalPlanSP.LongitudinalPlanSource
SOURCE_NAMES = {value: name for name, value in Source.schema.enumerants.items()}

KM_TO_MILE = 0.621371  # the HUD's own conversion of the set speed
V_MAX = 255. / 3.6  # m/s: at or above this nothing is a real target (the cruise's unset value)
TARGET_THRESHOLD = CV.MPH_TO_MS  # 1 mph
# the cruise stores the selection rounded to 0.1 km/h (56 mph is 90.1 km/h), so a target exactly 1 mph off can read 0.99 mph off
SET_QUANTUM = 0.05 * CV.KPH_TO_MS

LIMIT, SIGN, CURVE, MAP, TARGET = "LIMIT", "SIGN", "CURVE", "MAP", "TARGET"
HELD = "HELD"


class SetSpeedLayout(Enum):
  FULL = "full"  # top left, full size: no alert on screen
  COMPACT = "compact"  # bottom left, small: below a small alert's text
  HIDDEN = "hidden"  # a mid or full alert covers the screen


def set_speed_layout(alert_size) -> SetSpeedLayout:
  """Where the set-speed box goes for the alert on screen (its size, or None for no alert)."""
  if alert_size is None or alert_size == AlertSize.none:
    return SetSpeedLayout.FULL
  if alert_size == AlertSize.small:
    return SetSpeedLayout.COMPACT
  return SetSpeedLayout.HIDDEN


@dataclass(frozen=True)
class TargetLine:
  kind: str  # LIMIT, SIGN, CURVE, MAP or TARGET
  value: int  # the target in the driver's units
  held: bool = False  # a Speed Limit Assist limit held through data loss or grace

  @property
  def text(self) -> str:
    return f"{self.kind} {self.value}" + (f" {HELD}" if self.held else "")


def set_speed_value(set_speed_kph: float, metric: bool) -> int:
  """The set speed as the HUD prints it."""
  return round(set_speed_kph if metric else set_speed_kph * KM_TO_MILE)


def speed_value(v: float, metric: bool) -> int:
  return round(v * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH))


def _valid_speed(v) -> bool:
  return math.isfinite(v) and 0. < v < V_MAX


def _source_name(source) -> str:
  return SOURCE_NAMES.get(source, "") if isinstance(source, int) else str(source)


def _kind(source: str, assist) -> tuple[str, bool]:
  # the cruise source differs from the selection only when Speed Limit Assist shaped it (a ceiling, raise or hold)
  if source == "speedLimitAssist" or (source == "cruise" and assist.effectiveTargetValid):
    return (SIGN if assist.signConfirmed and not assist.stale else LIMIT), bool(assist.stale)
  if source in ("curveSpeed", "sccVision"):
    return CURVE, False
  if source == "sccMap":
    return MAP, False
  return TARGET, False


def target_line(sm, received: bool, engaged: bool, set_speed_kph: float, metric: bool) -> TargetLine | None:
  """The planner's effective target, when it is at least 1 mph from the driver's set speed; otherwise None."""
  if not received or not engaged or not 0. < set_speed_kph < 255.:
    return None
  if not sm.alive['longitudinalPlanSP'] or not sm.valid['longitudinalPlanSP']:
    return None
  plan = sm['longitudinalPlanSP']
  assist = plan.speedLimit.assist
  target, source = plan.finalLimiter.baseTarget, _source_name(plan.finalLimiter.baseSource)
  if not _valid_speed(target):
    if not (assist.effectiveTargetValid and _valid_speed(assist.vTarget)):
      return None
    target, source = assist.vTarget, "speedLimitAssist"  # a planner without the final-limiter explanation
  if abs(target - set_speed_kph * CV.KPH_TO_MS) < TARGET_THRESHOLD - SET_QUANTUM:
    return None
  value = speed_value(target, metric)
  if value == set_speed_value(set_speed_kph, metric):
    return None  # never a second line repeating the set speed
  kind, held = _kind(source, assist)
  return TargetLine(kind, value, held)
