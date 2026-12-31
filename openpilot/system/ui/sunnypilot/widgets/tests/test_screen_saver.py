import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")

import raylib_nb as rl
from PIL import Image

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.sunnypilot.widgets.screen_saver import MAX_LOGO_BYTES, MAX_LOGO_DIMENSION, ScreenSaverSP

WIDTH, HEIGHT = 536, 240


class TestScreenSaver(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    if not rl.is_window_ready():
      rl.init_window(WIDTH, HEIGHT, "Screen saver test")
      cls.addClassCleanup(rl.close_window)

  def setUp(self):
    temp = Path(self.enterContext(TemporaryDirectory()))
    self.path = temp / "logo.png"
    self.enterContext(patch.object(Paths, "branding_root", return_value=str(temp)))
    self.enterContext(patch.object(gui_app, "font", return_value=rl.get_font_default()))
    self.enterContext(patch.object(rl, "get_frame_time", return_value=1 / 60))
    self.saver = ScreenSaverSP(Params(str(temp / "params")))
    self.saver.set_rect(rl.Rectangle(0, 0, WIDTH, HEIGHT))
    self.addCleanup(self.saver.hide_event)

  def assert_text_fallback(self):
    self.saver.initialize()
    self.saver._update_state()
    with patch.object(rl, "draw_text_ex") as draw_text, patch.object(rl, "draw_texture_ex") as draw_texture:
      self.saver._render(self.saver.rect)
    draw_texture.assert_not_called()
    draw_text.assert_called_once()
    self.assertEqual(draw_text.call_args.args[1], "RivPilot")
    self.saver.hide_event()

  def test_missing_logo(self):
    self.assert_text_fallback()
    self.assertFalse(self.path.exists())

  def test_corrupt_logo(self):
    self.path.write_bytes(b"not an image")
    self.assert_text_fallback()
    Image.new("RGBA", (80, 40), "white").save(self.path)
    data = bytearray(self.path.read_bytes())
    data[data.index(b"IDAT") + 4] ^= 1
    self.path.write_bytes(data)
    self.assert_text_fallback()

  def test_oversized_logo(self):
    with self.path.open("wb") as file:
      file.truncate(MAX_LOGO_BYTES + 1)
    self.assert_text_fallback()
    Image.new("RGBA", (MAX_LOGO_DIMENSION + 1, 1), "white").save(self.path)
    self.assert_text_fallback()

  def test_empty_unreadable_or_nonregular_logo(self):
    self.path.touch()
    self.assert_text_fallback()
    with patch("builtins.open", side_effect=PermissionError):
      self.assert_text_fallback()
    self.path.unlink()
    os.mkfifo(self.path)
    self.assert_text_fallback()

  def test_valid_logo_loads_once_per_start_and_releases_on_hide(self):
    Image.new("RGBA", (800, 400), "white").save(self.path)
    with patch.object(rl, "load_texture_from_image", wraps=rl.load_texture_from_image) as upload:
      self.saver.initialize()
      self.saver.initialize()
      self.saver._update_state()
      upload.assert_called_once()
      self.assertEqual((self.saver.logo_width, self.saver.logo_height), (160, 80))
      with patch.object(rl, "draw_texture_ex") as draw_texture, patch.object(rl, "draw_text_ex") as draw_text:
        self.saver._render(self.saver.rect)
      draw_text.assert_not_called()
      draw_texture.assert_called_once()
      self.assertIs(draw_texture.call_args.args[-1], self.saver.color)

    with patch.object(rl, "unload_texture", wraps=rl.unload_texture) as unload:
      self.saver.hide_event()
      self.saver.hide_event()
      unload.assert_called_once()
    self.path.unlink()
    self.assert_text_fallback()

  def test_bounces_using_logo_dimensions(self):
    Image.new("RGBA", (400, 800), "white").save(self.path)
    self.saver.initialize()
    edges = set()
    for _ in range(600):
      self.saver._update_state()
      self.assertEqual((self.saver.logo_width, self.saver.logo_height), (40, 80))
      x, y = self.saver.x, self.saver.y
      right, bottom = WIDTH - self.saver.logo_width, HEIGHT - self.saver.logo_height
      self.assertTrue(0 <= x <= right and 0 <= y <= bottom)
      if x in (0, right):
        edges.add(("x", x))
      if y in (0, bottom):
        edges.add(("y", y))
    self.assertEqual(len(edges), 4)

  def test_tint_changes_only_on_bounce(self):
    Image.new("RGBA", (80, 40), "white").save(self.path)
    self.saver.initialize()
    initial_color = self.saver.color
    self.saver._update_state()
    self.assertIs(self.saver.color, initial_color)

    self.saver.x = WIDTH - self.saver.logo_width
    with patch("random.randint", return_value=0) as hue:
      self.saver._update_state()
      bounce_color = self.saver.color
      self.assertNotEqual((bounce_color.r, bounce_color.g, bounce_color.b), (initial_color.r, initial_color.g, initial_color.b))
      self.saver._update_state()
      self.assertIs(self.saver.color, bounce_color)
      hue.assert_called_once()
