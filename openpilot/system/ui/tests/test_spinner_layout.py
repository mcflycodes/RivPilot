"""RivPilot's large spinner logo must never push status text lower than sunnypilot's spinner put it."""
import importlib
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.setdefault("SCALE", "1.0")

from openpilot.system.ui.lib import application  # noqa: E402

SCREENS = {False: 240, True: 1080}  # comma four (536x240) and the larger layout (2160x1080)


def spinner_module(big: bool):
  with patch.object(application, "BIG_UI", big), patch.object(application.HARDWARE, "get_device_type", return_value="pc"):
    from openpilot.system.ui import spinner
    return importlib.reload(spinner)


class TestSpinnerLayout(unittest.TestCase):
  def test_text_starts_where_sunnypilots_spinner_put_it(self):
    for big, height in SCREENS.items():
      sp = spinner_module(big)
      self.assertEqual(sp.TEXTURE_SIZE, 360 if big else 140)
      for lines in (1, 2, 3, 6, 12):
        with self.subTest(big=big, lines=lines):
          # sunnypilot: a TEXTURE_SIZE spinner, WRAPPED_SPACING, then the lines, the whole group centered
          base_total = sp.TEXTURE_SIZE + sp.WRAPPED_SPACING + lines * sp.LINE_HEIGHT
          base_y = (height - base_total) / 2.0 + sp.TEXTURE_SIZE + sp.WRAPPED_SPACING
          scale, top, y = sp.layout(height, lines, progress=False)
          self.assertAlmostEqual(y, base_y)
          self.assertAlmostEqual(sp.HEAD_HEIGHT * scale, sp.TEXTURE_SIZE)
          self.assertLess(scale, 1.0)

  def test_logo_stays_large_and_on_screen_without_text(self):
    for big, height in SCREENS.items():
      sp = spinner_module(big)
      self.assertGreater(sp.LOGO_SIZE[1], sp.TEXTURE_SIZE)  # larger than sunnypilot's logo
      for progress in (False, True):
        with self.subTest(big=big, progress=progress):
          scale, top, y = sp.layout(height, 0, progress)
          self.assertEqual(scale, 1.0)
          self.assertGreaterEqual(top, 0)
          bottom = y + sp.PROGRESS_BAR_HEIGHT if progress else top + sp.HEAD_HEIGHT
          self.assertLessEqual(bottom, height)

  @classmethod
  def tearDownClass(cls):
    spinner_module(False)


if __name__ == "__main__":
  unittest.main()
