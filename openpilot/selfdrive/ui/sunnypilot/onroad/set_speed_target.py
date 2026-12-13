"""What the comma four's set-speed box shows: the driver's SET speed, and the planner's TARGET when it differs.

The big number is always the driver's cruise selection (carState.vCruiseCluster). While openpilot longitudinal control
is actually active, and once the planner has caught up with the selection, a planner effective base target
(longitudinalPlanSP.finalLimiter.baseTarget) at least 1 mph from the selection gets a compact line under the box that
names it and why, for example CURVE 41, MAP 35 or TARGET 44. Planners without the final-limiter explanation, or messages
without it, fall back to the Assist target.

An Assist cap names the qualified limit and the offset in effect instead of the offset target, so the number reads as
the posted limit: LIMIT 35 +8%, LIMIT 25 +15% HELD, SIGN 45 +15%, in yellow whenever its target differs from the
selection at all. It needs every Assist input valid, and the published target must be exactly that limit plus that
offset (to serialization precision, and the same rounded speed); otherwise it reads TARGET and the target, as while a
new profile's offset is still qualifying.

A fresh, active Assist limit whose offset target is at or above the selection, so that the planner aims for the selection
itself, still shows, in every profile: the same LIMIT line in a neutral colour. As the planner does not publish which
offset it has applied, that line waits until an offset change has had time to qualify (OffsetTracker), and otherwise
shows nothing, as before.

The box stays up under small alerts, compact in the bottom left and clear of the torque bar at its largest, and is
taken off at once (no fade over the alert) under mid and full alerts.

Pure: no raylib or UI state, so the host gates test it directly. Nothing here raises on a missing or malformed message.
"""
import math
import struct
from dataclasses import dataclass, replace
from enum import Enum

from openpilot.cereal import custom, log
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.personality import SPEED_OFFSET_PERCENT, personality_index
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import OffsetType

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
# the resolver's floor on an offset target (speed_limit_assist.LIMIT_MIN_SPEED): an offset never lowers a sign below this
LIMIT_MIN_SPEED = 8.33
# the published target is limit plus offset when within this: the HUD repeats the resolver's arithmetic on the same float32
# limit and rounds it to float32 as the planner publishes it, so they agree exactly (float32 resolution is about 4e-6 m/s
# at 40 m/s); it must also round to the same displayed speed. Tight enough that LIMIT_MIN_SPEED (8.33) is not a 30 km/h
# limit (8.333).
OFFSET_MATCH = 0.001  # m/s
# the planner aims for the selection itself: Rivian's vCruiseCluster is its vCruise (no speedCluster), float32 on the wire
AT_SELECTION = 0.01  # m/s
# how long an offset change takes to reach the planner's applied target: limit_freshness.HOLD after the planner reads it,
# from the same selfdriveState for a profile change, within sunnypilot.PARAMS_UPDATE_PERIOD for a settings change
LIMIT_HOLD = 2.
PARAMS_UPDATE_PERIOD = 3.
PROFILE_SETTLE_NS = int((LIMIT_HOLD + 0.25) * 1e9)
SETTINGS_SETTLE_NS = int((PARAMS_UPDATE_PERIOD + LIMIT_HOLD + 0.5) * 1e9)
# the resolver's bounds on the offset params (assist_safety.bounded_param: type 0-2, value -30 to 30)
OFFSET_TYPE_BOUNDS = (0, 2)
OFFSET_VALUE_BOUNDS = (-30, 30)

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


def _bounded(value, low, high) -> int | None:
  """The resolver's clamp, or None for a missing or unparseable value (which the resolver would replace with a default)."""
  if value is None or isinstance(value, bool):
    return None
  try:
    return max(low, min(high, int(value)))
  except (TypeError, ValueError, OverflowError):
    return None


@dataclass(frozen=True)
class OffsetSettings:
  """The Speed Limit Assist offset params, bounded as the resolver bounds them."""
  offset_type: int = int(OffsetType.off)
  value: int = 0  # percent, or the driver's units for a fixed offset
  personality_offset: bool = False  # RivPilotPersonalitySpeedOffset: the driving profile sets a percentage offset

  @staticmethod
  def read(params) -> "OffsetSettings | None":
    """The stored settings, or None when any is empty or unparseable (a store that failed open): no offset is known then,
    and the HUD shows the target as before. Never the param defaults, which need not be what the planner uses."""
    offset_type = _bounded(params.get("SpeedLimitOffsetType"), *OFFSET_TYPE_BOUNDS)
    value = _bounded(params.get("SpeedLimitValueOffset"), *OFFSET_VALUE_BOUNDS)
    toggle = params.get("RivPilotPersonalitySpeedOffset")
    if offset_type is None or value is None or not isinstance(toggle, bool):
      return None
    return OffsetSettings(offset_type, value, toggle)


@dataclass(frozen=True)
class SpeedOffset:
  """The offset the resolver applies to a qualified limit: percent of it, or a fixed amount in the driver's units."""
  offset_type: int
  value: int

  def _offset(self, limit: float, metric: bool) -> float:
    if self.offset_type == OffsetType.fixed:
      return self.value * (CV.KPH_TO_MS if metric else CV.MPH_TO_MS)
    if self.offset_type == OffsetType.percentage:
      return self.value * 0.01 * limit
    return 0.

  def target(self, limit: float, metric: bool) -> float:
    """limit plus this offset in m/s, as speed_limit_resolver._offset_target computes it."""
    return max(min(limit, LIMIT_MIN_SPEED), limit + self._offset(limit, metric))

  def floored(self, limit: float, metric: bool) -> bool:
    """The resolver's floor, not this offset, sets the target: a negative offset on a low limit. The line cannot then
    say the offset took it there."""
    return limit + self._offset(limit, metric) < min(limit, LIMIT_MIN_SPEED)

  @property
  def text(self) -> str:
    """+15% or +5 (mph or km/h, as the set speed); nothing for no offset."""
    if self.value == 0 or self.offset_type not in (OffsetType.fixed, OffsetType.percentage):
      return ""
    return f"{self.value:+d}" + ("%" if self.offset_type == OffsetType.percentage else "")


def speed_offset(settings: OffsetSettings, personality) -> SpeedOffset | None:
  """The offset in effect: the driving profile's percentage while RivPilotPersonalitySpeedOffset is on with a percentage
  offset type (speed_limit_resolver.effective_offset_value; an unknown profile authorizes none), else the configured one.
  personality is the live selfdriveState.personality the planner uses; None when the profile is needed and unreadable."""
  if settings.personality_offset and settings.offset_type == OffsetType.percentage:
    try:
      return SpeedOffset(settings.offset_type, SPEED_OFFSET_PERCENT.get(personality_index(personality), 0))
    except (TypeError, ValueError, OverflowError):
      return None
  return SpeedOffset(settings.offset_type, settings.value)


class OffsetTracker:
  """When the offset in effect last changed, on the log clock, and so from which planner frame on the planner has applied
  it (it publishes only the result, and an offset target at or above the selection hides which offset that was). A profile
  change applies LIMIT_HOLD after the selfdriveState that carries it; a settings change may first wait for the planner's
  params poll. The first offset seen is the planner's already. An unknown offset changes nothing."""

  def __init__(self):
    self.offset: SpeedOffset | None = None
    self.settings: OffsetSettings | None = None
    self.settled_ns = 0

  def update(self, settings: OffsetSettings | None, offset: "SpeedOffset | None", now_ns: int) -> None:
    if offset is None or settings is None:
      return
    if self.offset is not None and offset != self.offset:
      settle = PROFILE_SETTLE_NS if settings == self.settings else SETTINGS_SETTLE_NS
      self.settled_ns = max(self.settled_ns, now_ns + settle)
    self.offset, self.settings = offset, settings

  def settled(self, plan_ns: int) -> bool:
    return plan_ns >= self.settled_ns


@dataclass(frozen=True)
class TargetLine:
  kind: str  # LIMIT, SIGN, CURVE, MAP or TARGET
  value: int  # the target in the driver's units
  held: bool = False  # Speed Limit Assist holding through data loss or grace
  limit: int | None = None  # LIMIT and SIGN: the qualified limit in the driver's units, shown in place of the target
  offset: str = ""  # with limit: the offset in effect, "+15%"
  # the target is at least 1 mph off the selection, so its cap or raise applies (yellow); False: a qualified limit shown
  # that is not lowering the speed (neutral)
  applies: bool = True

  @property
  def value_text(self) -> str:
    number = f"{self.value}" if self.limit is None else " ".join(t for t in (f"{self.limit}", self.offset) if t)
    return number + (f" {HELD}" if self.held else "")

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
  except Exception:  # a schema without the field, or a message that cannot be read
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


def _assist_inputs(assist) -> tuple[float, bool] | None:
  """(applied limit m/s, stale) when every Assist input a named limit depends on is present and valid: effectiveTargetValid
  and stale real booleans, appliedLimit and vTarget finite real speeds. Otherwise None."""
  valid, stale = _field(assist, 'effectiveTargetValid'), _field(assist, 'stale')
  limit, v_target = _speed(_field(assist, 'appliedLimit', math.nan)), _speed(_field(assist, 'vTarget', math.nan))
  if valid is not True or not isinstance(stale, bool) or not (_valid_speed(limit) and _valid_speed(v_target)):
    return None
  return limit, stale


def _float32(v: float) -> float:
  """v as the planner publishes it (Float32): so a value on a rounding boundary rounds the same way on screen."""
  try:
    return struct.unpack('f', struct.pack('f', v))[0]
  except (OverflowError, struct.error):
    return math.nan


def _reproduces(expected: float, target: float, metric: bool) -> bool:
  """The target is limit plus this offset: to serialization precision, and the same speed on screen."""
  expected = _float32(expected)
  return abs(expected - target) <= OFFSET_MATCH and speed_value(expected, metric) == speed_value(target, metric)


def target_line(sm, received: bool, long_active: bool, set_speed_kph: float, metric: bool, settled: bool = True,
                offset: SpeedOffset | None = None, offset_settled: bool = True) -> TargetLine | None:
  """The planner's effective target, when it is at least 1 mph from the driver's set speed, with an Assist cap that is
  exactly the qualified limit plus the offset in effect named as that limit and offset (at any distance from the set
  speed); else a fresh limit whose offset target is at or above the set speed (applies=False); otherwise None.

  received: longitudinalPlanSP arrived since going onroad. long_active: long_control_active(). settled: the planner frame
  is newer than the last selection change (SelectionTracker). offset: speed_offset(), the offset in effect; without it
  LIMIT and SIGN show the target (as before the offset was shown) and a limit that is not lowering shows nothing.
  offset_settled: the planner frame is late enough to have applied that offset (OffsetTracker)."""
  if not received or not long_active or not settled or not 0. < set_speed_kph < 255. or not _service_ok(sm, 'longitudinalPlanSP'):
    return None
  try:
    plan = sm['longitudinalPlanSP']
  except (KeyError, TypeError):
    return None
  assist = _field(_field(plan, 'speedLimit'), 'assist')
  limiter = _field(plan, 'finalLimiter')
  target, source = _speed(_field(limiter, 'baseTarget', math.nan)), _source_name(_field(limiter, 'baseSource'))
  if not _valid_speed(target):
    # no final-limiter explanation (an older planner or schema): the Assist target, if Assist has one
    target = _speed(_field(assist, 'vTarget', math.nan))
    if not (_field(assist, 'effectiveTargetValid', False) and _valid_speed(target)):
      return None
    source = "speedLimitAssist"
  set_speed = set_speed_kph * CV.KPH_TO_MS
  value = speed_value(target, metric)
  # never a second line repeating the set speed
  near = abs(target - set_speed) < TARGET_THRESHOLD - SET_QUANTUM or value == set_speed_value(set_speed_kph, metric)
  kind, held = _kind(target, source, assist)  # the source first: a curve or map cap is never a limit
  inputs = _assist_inputs(assist) if kind in (LIMIT, SIGN) else None
  if offset is None or inputs is None:
    return None if near else TargetLine(kind, value, held)
  limit, stale = inputs
  if offset.floored(limit, metric):
    return None if near else TargetLine(TARGET, value, held)
  expected = offset.target(limit, metric)
  named = TargetLine(kind, value, held, speed_value(limit, metric), offset.text)
  if abs(target - set_speed) <= AT_SELECTION:
    # the planner aims for the selection itself: a limit that is not lowering the speed, shown only while fresh and active
    # and only with an offset it has had time to apply that puts the offset target at or above the selection
    if stale or _field(assist, 'active') is not True or not offset_settled or _float32(expected) < set_speed - AT_SELECTION:
      return None
    return replace(named, value=set_speed_value(set_speed_kph, metric), applies=False)
  if _reproduces(expected, target, metric):
    return named  # a cap below the selection (or a confirmed raise above it), however small
  return None if near else TargetLine(TARGET, value, held)  # not this limit and offset: the target itself
