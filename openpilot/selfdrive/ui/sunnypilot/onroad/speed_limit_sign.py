"""The comma four's speed-limit sign: what it shows and where it goes. Pure: no raylib or UI state.

The sign sits in the top right of the road view, left of the status dot's column, and is the one display of the speed
limit: it replaces the camera chip that sat over the path and the LIMIT / SIGN line under the set speed.

What it shows comes only from what the HUD already reads:
- a line from set_speed_target.target_line that names a limit (LIMIT or SIGN with its qualified limit): the plate shows
  that limit, and the line's own rules decide the rest. The yellow badge shows the line's target exactly when the line
  is yellow (TargetLine.applies: a real cap below the selection or a reported sign raise above it), and a held line dims
  the plate under a HELD tag. So the sign is visible, yellow and held exactly when that line is.
- otherwise, the camera's reading (camera_limit.camera_limit_value, the old chip's validity rules): a plate with the
  camera's number and no badge.

A small disc on the plate's corner names the source: a camera when the camera reads the number on the plate (or a SIGN
line, which is a camera and map agreement), else a map pin. A camera reading that differs from the limit in use gets
its own small tag beside the plate. Lines that name no limit (CURVE, MAP, TARGET, and main's unnamed LIMIT line) stay
under the set speed.

Everything is laid out inside the plate's height, left of the plate, so nothing reaches down to the horizon where the
path and lane lines converge, or into the set-speed box's corner. When the view is too narrow for that (the navigation
panel takes most of it) nothing is drawn and the line under the set speed carries the limit, as before.
"""
from dataclasses import dataclass

import numpy as np

from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import LIMIT, SIGN, Box, TargetLine

CAMERA, MAP = "camera", "map"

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


def sign_state(line: TargetLine | None, camera: int | None, metric: bool) -> SignState | None:
  """What the sign shows for the HUD's line (target_line) and the camera's reading (or None), or None for no sign."""
  if names_limit(line):
    agrees = camera == line.limit
    source = CAMERA if agrees or (line.kind == SIGN and camera is None) else MAP
    return SignState(line.limit, source, line.value if line.applies else None, line.held, None if camera is None or agrees else camera, metric)
  if camera is not None:
    return SignState(camera, CAMERA, metric=metric)
  return None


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
