"""RivPilot's logo as a drop-in for a title label: same set_position()/render() and a font_size for layout math."""
import raylib_nb as rl

from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.widgets import Widget

HOME_LOGO = "rivpilot/logo_wide.png"


class RivPilotLogo(Widget):
  def __init__(self, asset: str, size: tuple[int, int], top_offset: int = 0):
    super().__init__()
    self._texture = gui_app.texture(asset, *size)
    self._top_offset = top_offset  # a text label's top padding, which callers already allow for
    self.set_rect(rl.Rectangle(0, 0, self._texture.width, self._texture.height))

  @property
  def font_size(self) -> int:
    return self._top_offset + self._texture.height

  def _render(self, _):
    rl.draw_texture_v(self._texture, rl.Vector2(round(self._rect.x), round(self._rect.y + self._top_offset)), rl.WHITE)
