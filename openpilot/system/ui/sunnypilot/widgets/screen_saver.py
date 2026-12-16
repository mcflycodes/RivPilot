"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from __future__ import annotations

import io
import os
import random
import stat
import time
from pathlib import Path

import numpy as np
import raylib_nb as rl

from openpilot.common.hardware import HARDWARE
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget

MAX_LOGO_BYTES = 5 * 1024 * 1024
MAX_LOGO_DIMENSION = 4096
MAX_LOGO_PIXELS = 4_000_000


class ScreenSaverSP(Widget):
  def __init__(self, params: Params | None = None):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
    self._params = params or Params()
    self._is_mici = HARDWARE.get_device_type() == 'mici' or (HARDWARE.get_device_type() == "pc" and os.getenv("BIG") != "1")

    self.x = 0.0
    self.y = 100.0
    self.vx = 120.0 if self._is_mici else 300.0
    self.vy = 70.0 if self._is_mici else 200.0
    self._hue = 150
    self.color = rl.color_from_hsv(self._hue, 1, 1)

    self.text = "RivPilot"
    self.font_size = 50 if self._is_mici else 200
    self._logo_texture: rl.Texture | None = None
    self._start_time = None
    self._dismiss = False
    self._screensaver_timeout = 300
    self._hit_last_frame = False

  @property
  def is_active(self) -> bool:
    return self._start_time is not None and not self._dismiss

  @property
  def was_dismissed(self) -> bool:
    return self._dismiss

  def initialize(self):
    self._screensaver_timeout = self._params.get("ScreenSaverTimeout", return_default=True)
    if self._start_time is None:
      self._logo_texture = self._load_logo_texture()
      self._start_time = time.monotonic()
    self._dismiss = False

  def _load_logo_texture(self) -> rl.Texture | None:
    path = Path(Paths.branding_root()) / "logo.png"
    try:
      # A nonblocking open also lets us reject a FIFO before trying to read it.
      with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_LOGO_BYTES:
          return None
        data = file.read(MAX_LOGO_BYTES + 1)
      if len(data) > MAX_LOGO_BYTES:
        return None

      from PIL import Image

      # Check the header and chunk checksums before decoding pixels from the same bytes.
      with Image.open(io.BytesIO(data), formats=("PNG",)) as probe:
        width, height = probe.size
        if min(width, height) <= 0 or max(width, height) > MAX_LOGO_DIMENSION or width * height > MAX_LOGO_PIXELS:
          return None
        probe.verify()
      with Image.open(io.BytesIO(data), formats=("PNG",)) as source:
        logo = source.convert("RGBA")
      bounds = logo.getchannel("A").getbbox()
      if bounds is None:
        return None
      logo = logo.crop(bounds)
      fraction = 0.4 if self._is_mici else 1.0 / 3.0
      logo.thumbnail((int(self.rect.width * fraction), int(self.rect.height * fraction)), Image.Resampling.LANCZOS)

      # Keep the pixel buffer alive through upload and use the same raylib binding as the window.
      pixels = np.array(logo, dtype=np.uint8)
      image = rl.Image(pixels, logo.width, logo.height, 1, rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8)
      texture = rl.load_texture_from_image(image)
      return texture if texture.id else None
    except Exception:
      return None

  def hide_event(self):
    super().hide_event()
    if self._logo_texture is not None:
      rl.unload_texture(self._logo_texture)
      self._logo_texture = None
    self._dismiss = False
    self._start_time = None

  def _handle_mouse_release(self, mouse_pos):
    self._dismiss = True
    self._start_time = None
    gui_app.pop_widget()
    return super()._handle_mouse_release(mouse_pos)

  def _update_state(self):
    super()._update_state()

    if self._logo_texture is None:
      self.font = gui_app.font(FontWeight.AUDIOWIDE)
      text_size = measure_text_cached(self.font, self.text, self.font_size, 0)
      self.logo_width, self.logo_height = text_size.x, text_size.y
    else:
      self.logo_width, self.logo_height = self._logo_texture.width, self._logo_texture.height

    if self._start_time and time.monotonic() - self._start_time > self._screensaver_timeout:
      self._dismiss = True
      self._start_time = None

    dt = rl.get_frame_time()

    self.x += self.vx * dt
    self.y += self.vy * dt

    hit_x = hit_y = False
    if self.x + self.logo_width > self.rect.width:
      self.vx *= -1
      self.x = self.rect.width - self.logo_width
      hit_x = True
    elif self.x < 0:
      self.vx *= -1
      self.x = 0
      hit_x = True

    if self.y + self.logo_height > self.rect.height:
      self.vy *= -1
      self.y = self.rect.height - self.logo_height
      hit_y = True
    elif self.y < 0:
      self.vy *= -1
      self.y = 0
      hit_y = True

    hit = hit_x or hit_y
    if hit and not self._hit_last_frame:
      while self._hue_dist((new_hue := random.randint(0, 360)), self._hue) < 120:
        pass
      self._hue = new_hue
      self.color = rl.color_from_hsv(self._hue, 1, 1)
    self._hit_last_frame = hit

  @staticmethod
  def _hue_dist(a, b):
    d = abs(a - b)
    return min(d, 360 - d)

  def _render(self, rect: rl.Rectangle):
    self.set_rect(rect)
    rl.clear_background(rl.BLACK)
    position = rl.Vector2(int(self.x), int(self.y))
    if self._logo_texture is not None:
      rl.draw_texture_ex(self._logo_texture, position, 0, 1, self.color)
    else:
      rl.draw_text_ex(self.font, self.text, position, self.font_size, 0, self.color)
    return -1
