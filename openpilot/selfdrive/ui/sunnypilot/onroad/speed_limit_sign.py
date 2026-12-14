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
the HELD tag on its lower edge all end by y + 98, clear of the status dot, the set-speed number and its tap area. Like
alerts and the set-speed box, it may cover the road view, including the path and lane lines; it is not kept off them.

When the sign is not drawn (the view too narrow because the navigation panel takes most of it, or its drawing failed),
the line under the set speed keeps the limit and the camera's reading follows as a compact CAM text (camera_text) in the
line's style. A drawing that fails midway may leave part of the sign on screen for that frame; the line and the CAM text
are drawn all the same.
"""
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
