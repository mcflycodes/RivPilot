"""Draws the comma four's speed-limit sign from a SignState and its SignLayout (onroad/speed_limit_sign.py decides both).

A white US plate (SPEED LIMIT over the number) in mph, a round red-ring sign in km/h. The badge and tags use the HUD's
own target-pill language: the yellow badge in the target line's yellow with a black number, and dark translucent pills
with neutral text for the camera tag and HELD.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot.onroad.speed_limit_sign import (BADGE_FONT, CAMERA, HELD_ALPHA, HELD_FONT, TAG_FONT, TAG_GLYPH,
                                                                       TAG_GLYPH_GAP, TAG_PAD, SignLayout, SignState)
from openpilot.system.ui.lib.text_measure import measure_text_cached

INK = (0, 0, 0)
RING = (214, 20, 26)
BADGE_COLOR = (255, 214, 10)  # the target line's yellow (mici hud_renderer TARGET_COLOR)
PILL = (0, 0, 0, 170)  # the target line's pill (TARGET_PILL_COLOR)
NEUTRAL = (255, 255, 255, 178)  # the target line's neutral text (TARGET_NEUTRAL_COLOR)
DISC = (0, 0, 0, 200)
CAPTION_FONT = 12
NUMBER_FONT_PLATE, NUMBER_FONT_ROUND, NUMBER_MIN_FONT = 40, 34, 20


def _color(rgb, a=255, alpha=1.0) -> rl.Color:
  return rl.Color(rgb[0], rgb[1], rgb[2], int(a * alpha))


def _rgba(rgba, alpha=1.0) -> rl.Color:
  return _color(rgba[:3], rgba[3], alpha)


def _fit(font, text: str, size: int, width: float) -> int:
  while size > NUMBER_MIN_FONT and measure_text_cached(font, text, size).x > width:
    size -= 1
  return size


def _centered(font, text: str, cx: float, y: float, size: int, color: rl.Color) -> None:
  m = measure_text_cached(font, text, size)
  rl.draw_text_ex(font, text, rl.Vector2(cx - m.x / 2, y), size, 0, color)


def draw_camera_glyph(cx: float, cy: float, s: float, color: rl.Color, hole: rl.Color) -> None:
  """A small camera, s wide: body, viewfinder bump and lens."""
  h = s * 0.66
  rl.draw_rectangle_rounded(rl.Rectangle(cx - s * 0.22, cy - h / 2 - s * 0.14, s * 0.44, s * 0.2), 0.4, 4, color)
  rl.draw_rectangle_rounded(rl.Rectangle(cx - s / 2, cy - h / 2, s, h), 0.35, 6, color)
  rl.draw_circle_v(rl.Vector2(cx, cy + s * 0.02), s * 0.22, hole)
  rl.draw_circle_v(rl.Vector2(cx, cy + s * 0.02), s * 0.11, color)


def draw_pin_glyph(cx: float, cy: float, s: float, color: rl.Color, hole: rl.Color) -> None:
  """A map pin, s tall."""
  r = s * 0.3
  top = cy - s / 2 + r
  rl.draw_circle_v(rl.Vector2(cx, top), r, color)
  rl.draw_triangle_fan([rl.Vector2(cx, cy + s / 2), rl.Vector2(cx + r * 0.86, top + r * 0.5), rl.Vector2(cx - r * 0.86, top + r * 0.5)], 3, color)
  rl.draw_circle_v(rl.Vector2(cx, top), r * 0.42, hole)


def draw_speed_limit_sign(state: SignState, layout: SignLayout, white: int, fonts) -> None:
  """fonts: (bold, display, semi_bold)."""
  bold, display, semi_bold = fonts
  alpha = HELD_ALPHA if state.held else 1.0
  plate, ink = layout.plate, _color(INK, alpha=alpha)
  fill = _color((white, white, white), alpha=alpha)
  text = str(state.value)
  if state.metric:
    centre = rl.Vector2(plate.x + plate.w / 2, plate.y + plate.h / 2)
    rl.draw_circle_v(centre, plate.w / 2, fill)
    rl.draw_ring(centre, plate.w / 2 - 8, plate.w / 2 - 1, 0, 360, 48, _color(RING, alpha=alpha))
    size = _fit(display, text, NUMBER_FONT_ROUND, plate.w - 22)
    m = measure_text_cached(display, text, size)
    rl.draw_text_ex(display, text, rl.Vector2(centre.x - m.x / 2, centre.y - m.y / 2), size, 0, ink)
  else:
    rl.draw_rectangle_rounded(rl.Rectangle(plate.x, plate.y, plate.w, plate.h), 0.16, 8, fill)
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(plate.x + 3, plate.y + 3, plate.w - 6, plate.h - 6), 0.14, 8, 2.5, ink)
    cx = plate.x + plate.w / 2
    _centered(bold, "SPEED", cx, plate.y + 8, CAPTION_FONT, ink)
    _centered(bold, "LIMIT", cx, plate.y + 20, CAPTION_FONT, ink)
    size = _fit(display, text, NUMBER_FONT_PLATE, plate.w - 12)
    _centered(display, text, cx, plate.y + 33 + (NUMBER_FONT_PLATE - size) / 2, size, ink)

  x, y, r = layout.disc
  rl.draw_circle_v(rl.Vector2(x, y), r, _rgba(DISC, alpha))
  glyph, hole = _color((255, 255, 255), alpha=alpha), _color(INK, alpha=alpha)
  if state.source == CAMERA:
    draw_camera_glyph(x, y + 1, r * 1.1, glyph, hole)
  else:
    draw_pin_glyph(x, y, r * 1.3, glyph, hole)

  if layout.badge is not None and state.target is not None:
    b, label = layout.badge, str(state.target)
    m = measure_text_cached(semi_bold, label, BADGE_FONT)
    rl.draw_rectangle_rounded(rl.Rectangle(b.x, b.y, b.w, b.h), 0.5, 8, _color(BADGE_COLOR, alpha=alpha))
    rl.draw_text_ex(semi_bold, label, rl.Vector2(b.x + (b.w - m.x) / 2, b.y + (b.h - m.y) / 2), BADGE_FONT, 0, ink)

  if layout.tag is not None and state.camera is not None:
    t, label = layout.tag, str(state.camera)
    m = measure_text_cached(semi_bold, label, TAG_FONT)
    rl.draw_rectangle_rounded(rl.Rectangle(t.x, t.y, t.w, t.h), 0.5, 8, _rgba(PILL))
    draw_camera_glyph(t.x + TAG_PAD + TAG_GLYPH / 2, t.y + t.h / 2 + 1, TAG_GLYPH - 1, _rgba(NEUTRAL), _color(INK))
    rl.draw_text_ex(semi_bold, label, rl.Vector2(t.x + TAG_PAD + TAG_GLYPH + TAG_GLYPH_GAP, t.y + (t.h - m.y) / 2), TAG_FONT, 0, _rgba(NEUTRAL))

  if layout.held is not None:
    hb = layout.held
    m = measure_text_cached(semi_bold, "HELD", HELD_FONT)
    rl.draw_rectangle_rounded(rl.Rectangle(hb.x, hb.y, hb.w, hb.h), 0.5, 8, _color(INK, 220))
    rl.draw_text_ex(semi_bold, "HELD", rl.Vector2(hb.x + (hb.w - m.x) / 2, hb.y + (hb.h - m.y) / 2), HELD_FONT, 0, _color((255, 255, 255)))
