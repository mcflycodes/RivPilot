"""The comma four's speed-limit sign: what it shows and where it goes. Pure: no raylib or UI state.

The sign sits in the top right of the road view, left of the status dot's column, and is the one display of the speed
limit: it replaces the camera chip that sat over the path and the LIMIT / SIGN line under the set speed.

What it shows comes only from what the HUD already reads:
- a line from set_speed_target.target_line that names a limit (LIMIT or SIGN with its qualified limit): the plate shows
  that limit, and the line's own rules decide the rest. The yellow badge shows the line's target exactly when the line
  is yellow (TargetLine.applies: a real cap below the selection or a reported sign raise above it), and a held line dims
  the plate under a HELD tag. So the sign is visible, yellow and held exactly when that line is.
- otherwise, the camera's reading (camera_limit.camera_limit_speed, the old chip's validity rules): a plate with the
  camera's number and no badge.

A small disc on the plate's corner names the source: a camera when the camera reads the limit on the plate (or a SIGN
line, which is a camera and map agreement), else a map pin. A camera reading that differs from the limit in use gets
its own small tag beside the plate. Agreement is decided on the published speeds, before rounding, with the planner's
own sign-confirmation tolerance: a 50 mph camera sign and an 80 km/h map limit disagree although both print as 50 (or
80). Lines that name no limit (CURVE, MAP, TARGET, and main's unnamed LIMIT line) stay under the set speed.

The sign sits in the top of the view: the plate, the badge and camera tag beside it, the source disc on its corner and
the HELD tag on its lower edge all end by y + 98, far above the bottom 45 % of the view. That static bound is not enough
on its own: a steep climb or a sag can lift the road nearer than 30 m into the top right. So every frame the HUD also
checks the path, lane lines and road edges the model renderer draws, projected from their own model points out to
NEAR_ROAD (near_road_points), against the sign's whole footprint plus FOOTPRINT_MARGIN (covers_near_road). While any of
them is inside, and until the near road has been seen clear for CLEAR_S, the sign is not drawn (NearRoadGate). Like the
set-speed box, the sign may still cover distant road geometry.

When the sign is not drawn (the near road under it, the view too narrow because the navigation panel takes most of it,
or its drawing failed), the line under the set speed keeps the limit and the camera's reading follows as a compact CAM
text (camera_text) in the line's style. A drawing that fails midway may leave part of the sign on screen for that frame;
the line and the CAM text are drawn all the same.
"""
import math
from dataclasses import dataclass

import numpy as np

from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import LIMIT, SIGN, Box, TargetLine, speed_value

CAMERA, MAP = "camera", "map"
CAMERA_TEXT = "CAM"
# m/s: the planner's sign-confirmed raise agreement (sign_confirmed_raise.AGREEMENT_TOLERANCE). Both readings are whole
# numbers converted exactly to m/s and carried as float32 (under 1e-5 m/s of error); the closest whole-mph to whole-km/h
# pair is 5.5e-4 m/s apart, so a reading in one unit never agrees with a different number in the other
AGREEMENT_TOLERANCE = 1e-4

# the status dot (mici ConfidenceBall): radius 16, 10 from the right and top edges at its highest
DOT_RADIUS = 16
DOT_MARGIN = 10
DOT_COLUMN = DOT_MARGIN + 2 * DOT_RADIUS  # from the right edge of the view
DOT_SHADOW = 8  # its drop shadow: offset 2, blur sigma 4 (stacked to 1.53 sigma)
DOT_GAP = 12  # between the sign (its corner disc included) and the dot's column, clear of the shadow
SIGN_TOP = DOT_MARGIN  # level with the top of the dot at its highest

PLATE_W, PLATE_H = 62, 80  # mph: a US speed-limit plate
ROUND_D = 72  # km/h: a round red-ring sign
EXTRA_GAP = 8  # between the plate and the badge or tag beside it
BADGE_H, BADGE_PAD, BADGE_FONT = 30, 9, 24
TAG_H, TAG_PAD, TAG_FONT, TAG_GLYPH, TAG_GLYPH_GAP = 26, 8, 20, 18, 5
HELD_H, HELD_PAD, HELD_FONT = 16, 6, 13
DISC_R = 10  # the source disc, centred on the plate's top-right corner
DISC_INSET_PLATE = 2
DISC_INSET_ROUND = 9
KEEPOUT_PAD = 8  # right of the set-speed number

# the near road the sign never covers: path, lane line and road edge points nearer than NEAR_ROAD, sampled every
# NEAR_SAMPLE along the model's own points, against the sign's footprint grown by FOOTPRINT_MARGIN; after an overlap the
# sign stays off until the near road has been verified clear for CLEAR_S, so a road at the edge of the footprint does not
# make it flicker
NEAR_ROAD = 30.  # m
NEAR_SAMPLE = 0.5  # m
FOOTPRINT_MARGIN = 4  # px
CLEAR_S = 0.5

# the plate's white: toned down in the dark, from the light reading the UI already derives for the screen brightness
# (ui_state.light_sensor: 100 - the road camera's exposure percent, -1 when unknown)
PLATE_DAY, PLATE_NIGHT = 245, 205
LIGHT_NIGHT, LIGHT_DAY = 5., 25.
HELD_ALPHA = 0.55


@dataclass(frozen=True)
class SignState:
  value: int  # the number on the plate, in the driver's units
  source: str  # CAMERA or MAP
  target: int | None = None  # the yellow badge: the planner's target, only while the line is yellow
  held: bool = False  # Speed Limit Assist holding through data loss or grace: dimmed, with a HELD tag
  camera: int | None = None  # a camera reading that differs from the plate
  metric: bool = False
  reading: int | None = None  # the camera's reading, agreeing or not: the CAM text when the sign is not drawn


@dataclass(frozen=True)
class SignLayout:
  plate: Box
  disc: tuple[float, float, float]  # the source disc: centre x, y and radius
  badge: Box | None = None
  tag: Box | None = None
  held: Box | None = None

  def boxes(self) -> list[Box]:
    x, y, r = self.disc
    return [b for b in (self.plate, Box(x - r, y - r, 2 * r, 2 * r), self.badge, self.tag, self.held) if b is not None]


def names_limit(line: TargetLine | None) -> bool:
  """The line names a qualified limit, so the sign carries it."""
  return line is not None and line.kind in (LIMIT, SIGN) and line.limit is not None


def agrees(line: TargetLine, camera_ms: float, metric: bool) -> bool:
  """The camera reads the line's limit: the published speeds within the planner's agreement tolerance (the rounded
  numbers for a line built without its published limit)."""
  if line.limit_ms is None:
    return speed_value(camera_ms, metric) == line.limit
  return abs(camera_ms - line.limit_ms) <= AGREEMENT_TOLERANCE


def sign_state(line: TargetLine | None, camera_ms: float | None, metric: bool) -> SignState | None:
  """What the sign shows for the HUD's line (target_line) and the camera's published reading (m/s, or None), or None
  for no sign. Only the displayed numbers are rounded."""
  camera = None if camera_ms is None else speed_value(camera_ms, metric)
  if names_limit(line):
    same = camera_ms is not None and agrees(line, camera_ms, metric)
    source = CAMERA if same or (line.kind == SIGN and camera_ms is None) else MAP
    return SignState(line.limit, source, line.value if line.applies else None, line.held, None if camera is None or same else camera, metric,
                     camera)
  if camera is not None:
    return SignState(camera, CAMERA, metric=metric, reading=camera)
  return None


def camera_text(state: SignState | None) -> str | None:
  """The camera's reading as a compact line, for when the sign is not drawn: everything the old chip showed."""
  return None if state is None or state.reading is None else f"{CAMERA_TEXT} {state.reading}"


def set_speed_keepout(view: Box, number_width: float, min_width: float, height: float) -> Box:
  """The set-speed box's corner: the number (drawn at x + 17, 4 px of side bearing) and the MAX tap target."""
  return Box(view.x, view.y, max(min_width, 17 + 4 + number_width + KEEPOUT_PAD), height)


def sign_right(view: Box) -> float:
  """The rightmost x of anything the sign draws."""
  return view.right - DOT_COLUMN - DOT_GAP


def sign_layout(view: Box, keepout: Box, state: SignState, measure) -> SignLayout | None:
  """Where the sign and its badge and tags go in a view, or None when they do not fit beside the set-speed corner.
  measure(text, size) is the drawn width of the badge and tag font."""
  w, h = (ROUND_D, ROUND_D) if state.metric else (PLATE_W, PLATE_H)
  inset = DISC_INSET_ROUND if state.metric else DISC_INSET_PLATE
  # the right edge of the whole sign, its corner disc included, is DOT_GAP clear of the dot's column
  right = sign_right(view)
  plate = Box(right - (DISC_R - inset) - w, view.y + SIGN_TOP, w, h)
  disc = (plate.right - inset, plate.y + inset, DISC_R)
  badge = tag = held = None
  if state.target is not None:
    bw = measure(str(state.target), BADGE_FONT) + 2 * BADGE_PAD
    badge = Box(plate.x - EXTRA_GAP - bw, plate.bottom - BADGE_H, bw, BADGE_H)
  if state.camera is not None:
    tw = TAG_PAD + TAG_GLYPH + TAG_GLYPH_GAP + measure(str(state.camera), TAG_FONT) + TAG_PAD
    tag = Box(plate.x - EXTRA_GAP - tw, plate.y, tw, TAG_H)
  if state.held:
    hw = measure("HELD", HELD_FONT) + 2 * HELD_PAD
    held = Box(plate.x + (w - hw) / 2, plate.bottom - HELD_H / 2, hw, HELD_H)
  layout = SignLayout(plate, disc, badge, tag, held)
  for box in layout.boxes():
    if box.x < view.x or box.y < view.y or box.right > right + 1e-9 or box.overlaps(keepout):
      return None
  return layout


def plate_white(light_sensor: float) -> int:
  """The plate's white for the light the UI reads: full by day or when unknown, toned down in the dark."""
  if not light_sensor >= 0:  # unknown (-1) or not a number
    return PLATE_DAY
  return round(float(np.interp(light_sensor, [LIGHT_NIGHT, LIGHT_DAY], [PLATE_NIGHT, PLATE_DAY])))


def near_road_points(lines, transform, offset) -> np.ndarray | None:
  """The screen points of the near road: each line (raw model points, N x 3 in the calibrated frame, with the half width
  and height offset the model renderer draws it with) sampled every NEAR_SAMPLE from 0 to NEAR_ROAD and projected with the
  renderer's car-space transform, plus its draw offset. Points behind the camera are left out. None when the geometry
  cannot be verified: no transform, or a line that is missing, too short, not finite, or not ordered by distance."""
  transform = np.asarray(transform, dtype=np.float64)
  if transform.shape != (3, 3) or not np.all(np.isfinite(transform)) or not np.any(transform):
    return None
  points = []
  for raw, half_width, z_offset in lines:
    raw = np.asarray(raw, dtype=np.float64)
    if raw.ndim != 2 or raw.shape[0] < 2 or raw.shape[1] < 3 or not np.all(np.isfinite(raw[:, :3])):
      return None
    x = raw[:, 0]
    if np.any(np.diff(x) <= 0) or not math.isfinite(half_width) or not math.isfinite(z_offset):
      return None
    end = min(NEAR_ROAD, x[-1])
    if end < max(x[0], 0.):
      continue  # nothing of this line is near
    xs = np.append(np.arange(max(x[0], 0.), end, NEAR_SAMPLE), end)
    ys, zs = np.interp(xs, x, raw[:, 1]), np.interp(xs, x, raw[:, 2]) + z_offset
    for side in (-half_width, half_width):
      points.append(np.stack([xs, ys + side, zs], axis=1))
  if not points:
    return np.empty((0, 2))
  q = transform @ np.concatenate(points).T
  ahead = q[2] > 1e-6
  return (q[:2, ahead] / q[2, ahead]).T + np.asarray(offset, dtype=np.float64)[:2]


def covers_near_road(layout: SignLayout, points: np.ndarray | None) -> bool | None:
  """Whether any near-road point is inside the sign's footprint (every box it draws, grown by FOOTPRINT_MARGIN); None
  when the geometry cannot be verified. A bounding box around the whole footprint filters the points first."""
  if points is None:
    return None
  points = np.asarray(points, dtype=np.float64)
  if points.size == 0:
    return False
  if points.ndim != 2 or points.shape[1] != 2 or not np.all(np.isfinite(points)):
    return None
  m = FOOTPRINT_MARGIN
  boxes = [(b.x - m, b.y - m, b.right + m, b.bottom + m) for b in layout.boxes()]
  x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
  x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
  px, py = points[:, 0], points[:, 1]
  near = points[(px >= x0) & (px <= x1) & (py >= y0) & (py <= y1)]
  if near.size == 0:
    return False
  nx, ny = near[:, 0], near[:, 1]
  return any(bool(np.any((nx >= b[0]) & (nx <= b[2]) & (ny >= b[1]) & (ny <= b[3]))) for b in boxes)


class NearRoadGate:
  """Whether the near road keeps the sign off. An overlap hides it at once; it returns after CLEAR_S of frames verified
  clear. A frame that cannot be verified (covered is None) changes nothing and restarts the clear time: the sign stays
  shown if it was, and stays hidden after a recent overlap, so a road last seen under the sign is never assumed gone."""

  def __init__(self):
    self.blocked = False
    self._clear_since: float | None = None

  def update(self, covered: bool | None, now: float) -> bool:
    if covered is None:
      self._clear_since = None
    elif covered:
      self.blocked, self._clear_since = True, None
    elif self.blocked:
      if self._clear_since is None:
        self._clear_since = now
      if now - self._clear_since >= CLEAR_S:
        self.blocked, self._clear_since = False, None
    return self.blocked
