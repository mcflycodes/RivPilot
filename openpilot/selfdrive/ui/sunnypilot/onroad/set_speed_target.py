"""What the comma four's set-speed box shows: the driver's SET speed, and the planner's TARGET when it differs.

The big number is always the driver's cruise selection (carState.vCruiseCluster). While openpilot longitudinal control
is actually active, and once the planner has caught up with the selection, a planner effective base target
(longitudinalPlanSP.finalLimiter.baseTarget) at least 1 mph from the selection gets a compact line under the box that
names it and why, for example CURVE 41, MAP 35 or TARGET 44. Planners without the final-limiter explanation, or messages
without it, fall back to the Assist target.

A Speed Limit Assist target (LIMIT, or SIGN for a sign-confirmed limit) names the qualified limit the planner publishes
(assist.appliedLimit) and, when it rounds differently, the target the planner publishes beside it in brackets:
LIMIT 75 (81), LIMIT 25 (29) HELD, SIGN 40 (46). Only published facts are shown: no offset is named or inferred. The line
is visible exactly when main shows one, with one addition: a fresh, active limit whose target is closer to the selection
than 1 mph, yellow while it is below the selection beyond float32 precision (or a reported sign raise above it), and as
LIMIT 75 in a neutral colour when the planner aims for the selection itself (the planner is not lowering the speed). The
limit is named only when every field that depends on is a real value of its type (booleans that are bools, speeds that
are finite floats); otherwise the line is main's.

The box stays up under small alerts, compact in the bottom left and clear of the torque bar at its largest, and is
taken off at once (no fade over the alert) under mid and full alerts.

Pure: no raylib or UI state, so the host gates test it directly. Nothing here raises on a missing or malformed message.
"""
import math
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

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
ASSIST_MATCH = 0.1  # m/s: the base target is the Assist's own target (float32 on the wire)
# a planner frame logged this soon after the selection changed may still carry the old selection (plannerd runs at 20 Hz)
SELECTION_SETTLE_NS = 200_000_000

LIMIT, SIGN, CURVE, MAP, TARGET = "LIMIT", "SIGN", "CURVE", "MAP", "TARGET"
HELD = "HELD"
# the planner aims for the selection itself: Rivian's vCruiseCluster is its vCruise (no speedCluster), and the target is
# float32 on the wire (about 4e-6 m/s at 40 m/s), so a target this close to the selection is not lowering or raising it
AT_SELECTION = 0.001  # m/s
# the planner's own ceiling on an Assist target (assist_safety.target_ceiling: the Rivian's 85 mph maximum set speed, within
# cruise V_CRUISE_MAX 145 km/h). A selection stored at or above it (85 mph as 136.8 km/h) is aimed for at the ceiling,
# which is not a cap by the limit.
PLANNER_CEILING = min(85 * CV.MPH_TO_MS, 145 * CV.KPH_TO_MS)

# the mici torque bar at its largest (torque_bar.py TorqueBar._render at |torque| = 1, full alpha); the end caps reach past
# the angle span (its own TODO), so the envelope adds the cap radius on both sides
TORQUE_ANGLE_SPAN = 12.7  # degrees on a 476 px wide view
TORQUE_VIEW_WIDTH = 476
TORQUE_LINE_RADIUS = 1200
TORQUE_LINE_MAX_OFFSET = 26
TORQUE_LINE_MAX_HEIGHT = 56
TORQUE_CAP_RADIUS = 7

# compact set speed: a column in the bottom left, left of the torque bar, below a small alert's text
COMPACT_MARGIN_X = 17
COMPACT_GAP = 4  # to the torque bar
COMPACT_TOP = 100  # above the bottom of the view
COMPACT_NUMBER_HEIGHT = 46
COMPACT_BOTTOM_MARGIN = 12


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


class SetSpeedFade:
  """The box's opacity. A mid or full alert takes it off at once, with no fade drawn over the alert; any change of
  layout starts the fade again from nothing, so the box never moves while it is on screen."""

  def __init__(self, alpha_filter):
    self.filter = alpha_filter  # a FirstOrderFilter
    self.layout = SetSpeedLayout.FULL

  def update(self, showing: bool, layout: SetSpeedLayout) -> float:
    if layout is not self.layout:
      self.layout = layout
      self.filter.x = 0.
    if layout is SetSpeedLayout.HIDDEN:
      self.filter.x = 0.
      return 0.
    return self.filter.update(showing)


@dataclass(frozen=True)
class Box:
  x: float
  y: float
  w: float
  h: float

  @property
  def right(self) -> float:
    return self.x + self.w

  @property
  def bottom(self) -> float:
    return self.y + self.h

  def overlaps(self, other: "Box") -> bool:
    return self.x < other.right and other.x < self.right and self.y < other.bottom and other.y < self.bottom


def torque_bar_envelope(rect: Box, scale: float = 1.0) -> Box:
  """Bounding box of the torque bar at full torque in a view: the annular sector it is drawn in, plus its end caps, down
  to the bottom of the view."""
  radius, height = TORQUE_LINE_RADIUS * scale, TORQUE_LINE_MAX_HEIGHT * scale
  half_span = math.radians(TORQUE_ANGLE_SPAN * min(1.0, rect.w / (TORQUE_VIEW_WIDTH * scale)) / 2)
  cx = rect.x + rect.w / 2
  cy = rect.bottom + radius - TORQUE_LINE_MAX_OFFSET * scale
  half_width = (radius + height) * math.sin(half_span) + TORQUE_CAP_RADIUS * scale
  top = cy - radius - height
  return Box(cx - half_width, top, 2 * half_width, max(rect.bottom, cy - radius * math.cos(half_span)) - top)


def compact_boxes(rect: Box, bar: Box) -> tuple[Box, Box]:
  """(set speed number, target or label) for the compact layout: one column left of the torque bar."""
  x = rect.x + COMPACT_MARGIN_X
  w = max(0., min(rect.right, bar.x - COMPACT_GAP) - x)
  number = Box(x, rect.bottom - COMPACT_TOP, w, COMPACT_NUMBER_HEIGHT)
  below_y = number.bottom + 2
  return number, Box(x, below_y, w, max(0., rect.bottom - COMPACT_BOTTOM_MARGIN - below_y))


ELIDE = "."  # an abbreviation mark the app font always has (no ellipsis glyph is guaranteed)


def fit_text(measure, text: str, size: int, min_size: int, width: float) -> tuple[str, int]:
  """The text and font size to draw in a column width: the largest size down to min_size that fits, then, at min_size,
  the text cut short with an abbreviation mark ("LIM."), or nothing at all. measure(text, size) is the drawn width.
  Whatever comes back is never wider than the column."""
  size = max(size, min_size)
  while size > min_size and measure(text, size) > width:
    size -= 1
  if measure(text, size) <= width:
    return text, size
  for end in range(len(text) - 1, 0, -1):
    short = text[:end].rstrip() + ELIDE
    if measure(short, size) <= width:
      return short, size
  return "", size


@dataclass(frozen=True)
class TargetLine:
  kind: str  # LIMIT, SIGN, CURVE, MAP or TARGET
  value: int  # the target in the driver's units
  held: bool = False  # Speed Limit Assist holding through data loss or grace
  limit: int | None = None  # LIMIT and SIGN: the qualified limit (assist.appliedLimit) in the driver's units
  # the target lowers or raises the speed (yellow); False: a qualified limit shown whose target is the selection (neutral)
  applies: bool = True
  # LIMIT and SIGN: the qualified limit as published (m/s, unrounded), for comparing it with another reading; not compared
  limit_ms: float | None = field(default=None, compare=False, repr=False)

  @property
  def number_text(self) -> str:
    if self.limit is None:
      return f"{self.value}"
    # the target beside the limit only when it lowers or raises the speed and reads differently
    return f"{self.limit}" + (f" ({self.value})" if self.applies and self.value != self.limit else "")

  @property
  def value_text(self) -> str:
    return self.number_text + (f" {HELD}" if self.held else "")

  @property
  def compact_lines(self) -> tuple[str, str]:
    """The two lines of the compact column: a held limit and its target are too wide for one, so HELD joins the kind."""
    if self.limit is not None and self.held:
      return f"{self.kind} {HELD}", self.number_text
    return self.kind, self.value_text

  @property
  def text(self) -> str:
    return f"{self.kind} {self.value_text}"


def set_speed_value(set_speed_kph: float, metric: bool) -> int:
  """The set speed as the HUD prints it."""
  return round(set_speed_kph if metric else set_speed_kph * KM_TO_MILE)


def speed_value(v: float, metric: bool) -> int:
  return round(v * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH))


def _field(obj, name, default=None):
  try:
    value = getattr(obj, name, default)
  except Exception:  # Missing or unreadable fields are expected every HUD frame on older schemas.
    return default
  return default if value is None else value


def _speed(value) -> float:
  try:
    return float(value)
  except (TypeError, ValueError):
    return math.nan


def _valid_speed(v: float) -> bool:
  return math.isfinite(v) and 0. < v < V_MAX


def _source_name(source) -> str:
  if isinstance(source, int):
    return SOURCE_NAMES.get(source, "")
  return str(source) if source is not None else ""


def _service_ok(sm, service: str) -> bool:
  try:
    return bool(sm.alive[service] and sm.valid[service])
  except (AttributeError, KeyError, TypeError):
    return False


def long_control_active(sm, received_car_state: bool, received_car_control: bool, received_selfdrive: bool) -> bool:
  """openpilot longitudinal control is actually commanding: the car's own cruise is engaged (carState.cruiseState.enabled,
  what the Rivian carcontroller gates on), selfdrived is active (not preEnabled) and controlsd's longActive holds without
  an override. The first carState frame with ACC off clears it, before selfdriveState or carControl catch up, whatever
  the planner last published."""
  if not received_car_state or not received_car_control or not received_selfdrive:
    return False
  if not all(_service_ok(sm, service) for service in ('carState', 'carControl', 'selfdriveState')):
    return False
  try:
    car_state, selfdrive, car_control = sm['carState'], sm['selfdriveState'], sm['carControl']
  except (KeyError, TypeError):
    return False
  if not _field(_field(car_state, 'cruiseState'), 'enabled', False):
    return False
  override = _field(_field(car_control, 'cruiseControl'), 'override', False)
  return bool(_field(selfdrive, 'active', False) and _field(car_control, 'longActive', False) and not override)


class SelectionTracker:
  """When the driver's selection last changed, on the carState log clock. A planner frame logged before that plus
  SELECTION_SETTLE_NS may still have been planned from the old selection, so no target is read from it."""

  def __init__(self):
    self.set_speed_kph: float | None = None
    self.changed_ns = 0

  def update(self, set_speed_kph: float, car_state_ns: int) -> None:
    if set_speed_kph != self.set_speed_kph:
      self.set_speed_kph = set_speed_kph
      self.changed_ns = car_state_ns

  def settled(self, plan_ns: int) -> bool:
    return plan_ns >= self.changed_ns + SELECTION_SETTLE_NS


def _assist_caps(target: float, assist) -> bool:
  """The base target is the Assist's own target, behind a qualified limit."""
  if not _field(assist, 'effectiveTargetValid', False):
    return False
  limit, v_target = _speed(_field(assist, 'appliedLimit', 0.)), _speed(_field(assist, 'vTarget', 0.))
  return _valid_speed(limit) and _valid_speed(v_target) and abs(target - v_target) < ASSIST_MATCH


def _kind(target: float, source: str, assist) -> tuple[str, bool]:
  stale = bool(_field(assist, 'stale', False))
  if source in ("speedLimitAssist", "cruise") and _assist_caps(target, assist):
    return (SIGN if _field(assist, 'signConfirmed', False) and not stale else LIMIT), stale
  if source == "speedLimitAssist":
    return TARGET, stale  # Assist's output with no qualified limit behind it
  if source in ("curveSpeed", "sccVision"):
    return CURVE, False
  if source == "sccMap":
    return MAP, False
  return TARGET, False


CAP_SOURCES = ("curveSpeed", "sccVision", "sccMap")  # caps that are never the Assist's: no Assist label on their target


def _legacy_line(plan, assist, set_speed_kph: float, metric: bool) -> TargetLine | None:
  """The line as main shows it: the planner's effective target, when it is at least 1 mph from the set speed, with no limit
  named. Missing or unreadable final-limiter telemetry falls back to the Assist target, except that a curve or map target
  that cannot be read never becomes the Assist's."""
  limiter = _field(plan, 'finalLimiter')
  target, source = _speed(_field(limiter, 'baseTarget', math.nan)), _source_name(_field(limiter, 'baseSource'))
  if not _valid_speed(target):
    if source in CAP_SOURCES:
      return None
    # no final-limiter explanation (an older planner or schema): the Assist target, if Assist has one
    target = _speed(_field(assist, 'vTarget', math.nan))
    if not (_field(assist, 'effectiveTargetValid', False) and _valid_speed(target)):
      return None
    source = "speedLimitAssist"
  if abs(target - set_speed_kph * CV.KPH_TO_MS) < TARGET_THRESHOLD - SET_QUANTUM:
    return None
  value = speed_value(target, metric)
  if value == set_speed_value(set_speed_kph, metric):
    return None  # never a second line repeating the set speed
  kind, held = _kind(target, source, assist)
  return TargetLine(kind, value, held)


def _real_speed(value) -> float:
  """A published speed that is a finite real float (not an int, a bool or a numeric string) and a real speed, else NaN."""
  if not isinstance(value, (float, np.floating)):
    return math.nan
  value = float(value)
  return value if _valid_speed(value) else math.nan


@dataclass(frozen=True)
class AssistFacts:
  """The published fields a line naming the limit depends on, every one a real value of its type."""
  target: float  # finalLimiter.baseTarget, m/s
  source: str  # finalLimiter.baseSource
  limit: float  # assist.appliedLimit, m/s
  stale: bool
  active: bool
  raised: bool  # assist.signConfirmedRaise: the planner reports a sign raise above the selection


def _assist_facts(plan, assist) -> AssistFacts | None:
  """The facts, or None when any is missing or not a real value of its type: booleans that are bools (type(x) is bool),
  speeds that are finite real floats. effectiveTargetValid must be True."""
  limiter = _field(plan, 'finalLimiter')
  target, limit = _real_speed(_field(limiter, 'baseTarget')), _real_speed(_field(assist, 'appliedLimit'))
  v_target = _real_speed(_field(assist, 'vTarget'))
  flags = {name: _field(assist, name) for name in ('effectiveTargetValid', 'stale', 'active', 'signConfirmed', 'signConfirmedRaise')}
  if math.isnan(target) or math.isnan(limit) or math.isnan(v_target) or any(type(flag) is not bool for flag in flags.values()):
    return None
  if flags['effectiveTargetValid'] is not True:
    return None
  return AssistFacts(target, _source_name(_field(limiter, 'baseSource')), limit, flags['stale'], flags['active'],
                     flags['signConfirmedRaise'])


def target_line(sm, received: bool, long_active: bool, set_speed_kph: float, metric: bool, settled: bool = True) -> TargetLine | None:
  """The line under the set speed. Visible exactly when main shows it (the planner's effective target at least 1 mph from
  the set speed), except that a fresh, active Assist limit also shows when its target is closer: yellow while it is below
  the set speed at all (and not the planner's ceiling) or a reported sign raise is above it, neutral (applies=False) when
  it is the set speed or the ceiling at or below it, and nothing otherwise. An Assist line names its qualified limit, and
  its target when they differ, only when every field that depends on is valid and its colour has one of those reasons;
  otherwise the line is main's.

  received: longitudinalPlanSP arrived since going onroad. long_active: long_control_active(). settled: the planner frame
  is newer than the last selection change (SelectionTracker)."""
  if not received or not long_active or not settled or not 0. < set_speed_kph < 255. or not _service_ok(sm, 'longitudinalPlanSP'):
    return None
  try:
    plan = sm['longitudinalPlanSP']
  except (KeyError, TypeError):
    return None
  assist = _field(_field(plan, 'speedLimit'), 'assist')
  legacy = _legacy_line(plan, assist, set_speed_kph, metric)
  facts = _assist_facts(plan, assist)
  if facts is None:
    return legacy
  kind, held = _kind(facts.target, facts.source, assist)  # the source first, as on main: a curve or map cap is never a limit
  if kind not in (LIMIT, SIGN):
    return legacy
  named = TargetLine(kind, speed_value(facts.target, metric), held, speed_value(facts.limit, metric), limit_ms=facts.limit)
  selection = set_speed_kph * CV.KPH_TO_MS
  caps = facts.target < min(selection, PLANNER_CEILING) - AT_SELECTION  # below the selection, and not the planner's ceiling
  raises = facts.raised and facts.target > selection  # a confirmed sign raise the planner reports above the selection
  if legacy is not None:
    # main shows this line (held or not): named by its limit when its colour has a reason, else main's line exactly
    return named if caps or raises else legacy
  if facts.stale or not facts.active:
    return None  # only a fresh, active limit adds a line
  if caps or raises:
    return named  # yellow: a cap below the selection by any amount, or a reported raise above it
  at_selection = abs(facts.target - selection) <= AT_SELECTION
  at_ceiling = abs(facts.target - PLANNER_CEILING) <= AT_SELECTION and selection >= PLANNER_CEILING - AT_SELECTION
  if at_selection or at_ceiling:
    # the planner aims for the selection itself (or its ceiling, at or below it): the limit is not lowering the speed
    return TargetLine(kind, named.value, held, named.limit, applies=False, limit_ms=facts.limit)
  return None  # above the selection with no reported raise: nothing new
