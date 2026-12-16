#!/usr/bin/env python3
import raylib_nb as rl
import select
import sys

from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.text import wrap_text
from openpilot.system.ui.widgets import Widget

# Constants
if gui_app.big_ui():
  PROGRESS_BAR_WIDTH = 1000
  PROGRESS_BAR_HEIGHT = 20
  TEXTURE_SIZE = 360
  WRAPPED_SPACING = 50
  CENTERED_SPACING = 150
  LOGO_SIZE = (1000, 500)
  RING_SIZE = 96
  RING_GAP = 48
else:
  PROGRESS_BAR_WIDTH = 268
  PROGRESS_BAR_HEIGHT = 10
  TEXTURE_SIZE = 140
  WRAPPED_SPACING = 10
  CENTERED_SPACING = 20
  LOGO_SIZE = (340, 170)
  RING_SIZE = 30
  RING_GAP = 10
DEGREES_PER_SECOND = 360.0  # one full rotation per second
MARGIN_H = 100
FONT_SIZE = 96
LINE_HEIGHT = 104
DARKGRAY = rl.Color(55, 55, 55, 255)


def clamp(value, min_value, max_value):
  return max(min(value, max_value), min_value)


# RivPilot: the logo drawn large with a small loading ring under it. With status text the logo and ring shrink to the
# height of sunnypilot's spinner (TEXTURE_SIZE), so every line of text sits exactly where it did there.
HEAD_HEIGHT = LOGO_SIZE[1] + RING_GAP + RING_SIZE
TEXT_SCALE = TEXTURE_SIZE / HEAD_HEIGHT


def layout(height: float, lines: int, progress: bool) -> tuple[float, float, float]:
  """(scale of the logo and ring, top of the logo, top of the progress bar or first text line)."""
  scale = TEXT_SCALE if lines else 1.0
  head = HEAD_HEIGHT * scale
  if lines:
    total = head + WRAPPED_SPACING + lines * LINE_HEIGHT
  elif progress:
    total = head + WRAPPED_SPACING + PROGRESS_BAR_HEIGHT
  else:
    total = head
  top = (height - total) / 2.0
  return scale, top, top + head + WRAPPED_SPACING


class Spinner(Widget):
  def __init__(self):
    super().__init__()
    self._logo = {1.0: gui_app.texture("rivpilot/logo.png", *LOGO_SIZE),
                  TEXT_SCALE: gui_app.texture("rivpilot/logo.png", round(LOGO_SIZE[0] * TEXT_SCALE), round(LOGO_SIZE[1] * TEXT_SCALE))}
    self._ring = {1.0: gui_app.texture("images/spinner_track.png", RING_SIZE, RING_SIZE, alpha_premultiply=True),
                  TEXT_SCALE: gui_app.texture("images/spinner_track.png", round(RING_SIZE * TEXT_SCALE), round(RING_SIZE * TEXT_SCALE),
                                              alpha_premultiply=True)}
    self._rotation = 0.0
    self._progress: int | None = None
    self._wrapped_lines: list[str] = []

  def set_text(self, text: str) -> None:
    if text.isdigit():
      self._progress = clamp(int(text), 0, 100)
      self._wrapped_lines = []
    else:
      self._progress = None
      self._wrapped_lines = wrap_text(text, FONT_SIZE, gui_app.width - MARGIN_H)

  def _render(self, rect: rl.Rectangle):
    scale, top, y_pos = layout(rect.height, len(self._wrapped_lines), self._progress is not None)
    logo, ring = self._logo[scale], self._ring[scale]
    ring_size = ring.width
    center = rl.Vector2(rect.width / 2.0, top + logo.height + RING_GAP * scale + ring_size / 2.0)

    delta_time = rl.get_frame_time()
    self._rotation = (self._rotation + DEGREES_PER_SECOND * delta_time) % 360.0

    # Draw the static logo and the rotating spinner under it
    rl.draw_texture_v(logo, rl.Vector2(round((rect.width - logo.width) / 2.0), round(top)), rl.WHITE)
    rl.draw_texture_pro(ring, rl.Rectangle(0, 0, ring_size, ring_size), rl.Rectangle(center.x, center.y, ring_size, ring_size),
                        rl.Vector2(ring_size / 2.0, ring_size / 2.0), self._rotation, rl.WHITE)

    # Display the progress bar or text based on user input
    if self._progress is not None:
      bar = rl.Rectangle(center.x - PROGRESS_BAR_WIDTH / 2.0, y_pos, PROGRESS_BAR_WIDTH, PROGRESS_BAR_HEIGHT)
      rl.draw_rectangle_rounded(bar, 1, 10, DARKGRAY)

      bar.width *= self._progress / 100.0
      rl.draw_rectangle_rounded(bar, 1, 10, rl.WHITE)
    elif self._wrapped_lines:
      for i, line in enumerate(self._wrapped_lines):
        text_size = measure_text_cached(gui_app.font(), line, FONT_SIZE)
        rl.draw_text_ex(gui_app.font(), line, rl.Vector2(center.x - text_size.x / 2, y_pos + i * LINE_HEIGHT),
                        FONT_SIZE, 0.0, rl.WHITE)


def _read_stdin():
  """Non-blocking read of available lines from stdin."""
  lines = []
  while True:
    rlist, _, _ = select.select([sys.stdin], [], [], 0.0)
    if not rlist:
      break
    line = sys.stdin.readline().strip()
    if line == "":
      break
    lines.append(line)
  return lines


def main():
  gui_app.init_window("Spinner")
  spinner = Spinner()
  for _ in gui_app.render():
    text_list = _read_stdin()
    if text_list:
      spinner.set_text(text_list[-1])

    spinner.render(rl.Rectangle(0, 0, gui_app.width, gui_app.height))


if __name__ == "__main__":
  main()
