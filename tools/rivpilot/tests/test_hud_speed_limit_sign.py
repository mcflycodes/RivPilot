"""The comma four's speed-limit sign: top right, left of the status dot, the one display of the speed limit.

What it shows is decided from the set-speed line (PR #85's target_line) and the camera reading, so it is visible,
yellow and held exactly when that line is; where it goes is checked with the app's Inter metrics. The draw code runs
from its source over a recording raylib stand-in, as the set-speed line's tests do.
"""
import ast
import math
import re
from collections import namedtuple
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.sunnypilot.onroad import speed_limit_sign as sls
from openpilot.selfdrive.ui.sunnypilot.onroad.camera_limit import camera_limit_label, camera_limit_value
from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import Box, TargetLine
from openpilot.selfdrive.ui.sunnypilot.onroad.speed_limit_sign import (CAMERA, MAP, SignState, names_limit, plate_white,
                                                                       set_speed_keepout, sign_layout, sign_right, sign_state)

from .test_hud_set_speed_target import (INTER_BOLD, INTER_SEMIBOLD, MICI, MICI_SP, MICI_VIEW, ROOT, Clock, assist_frame, both, cruise_kph,
                                        f32, fields_plan, fuzz_plan, optional, planner_sm, sp_hud, strict_facts)
from .test_pr50_review_r1 import method

MPH = CV.MPH_TO_MS
DRAW = 'openpilot/selfdrive/ui/sunnypilot/mici/onroad/speed_limit_sign.py'
NAV_VIEW = Box(0, 0, 536 - 261, 240)  # the navigation panel takes the right of the screen and the side panel moves into the view


def measure(table):
  # letters the tables do not list (the plate's captions) at a generous width
  return lambda text, size: sum(table.get(c, 0.8) for c in text) * size


SEMIBOLD, BOLD = measure(INTER_SEMIBOLD), measure(INTER_BOLD)


def keepout(view, set_speed):
  return set_speed_keepout(view, BOLD(set_speed, 112), 162, 150)


def layout(state, view=MICI_VIEW, set_speed='85'):
  return sign_layout(view, keepout(view, set_speed), state, SEMIBOLD)


# what the sign shows

CAP = TargetLine('LIMIT', 81, False, 75)
NOT_CAPPING = TargetLine('LIMIT', 85, False, 75, applies=False)
HELD_CAP = TargetLine('LIMIT', 29, True, 25)


@pytest.mark.parametrize('line, camera, expected', [
  (NOT_CAPPING, 75, SignState(75, CAMERA)),  # Aggressive at MAX 85: the limit, no badge
  (CAP, 75, SignState(75, CAMERA, 81)),  # Standard: capped at 81
  (TargetLine('LIMIT', 75, False, 75), None, SignState(75, MAP, 75)),  # a cap that rounds to the limit is still yellow
  (CAP, 65, SignState(75, MAP, 81, camera=65)),  # the camera reads another sign: the map's limit, and the camera's tag
  (CAP, None, SignState(75, MAP, 81)),
  (HELD_CAP, None, SignState(25, MAP, 29, held=True)),
  (TargetLine('SIGN', 46, False, 40), None, SignState(40, CAMERA, 46)),  # a sign-confirmed limit is the camera's
  (TargetLine('SIGN', 90, False, 85), 85, SignState(85, CAMERA, 90)),  # a reported raise above the selection
  (None, 75, SignState(75, CAMERA)),  # the camera alone: its reading, no badge
  (TargetLine('CURVE', 41), 75, SignState(75, CAMERA)),  # a curve line stays under MAX; the sign is the camera's
  (TargetLine('LIMIT', 81, True), 75, SignState(75, CAMERA)),  # main's unnamed line: no limit to put on the plate
  (TargetLine('MAP', 35), None, None),
  (None, None, None),
], ids=['aggressive', 'standard', 'cap-at-limit', 'disagree', 'map-only', 'held', 'sign', 'raise', 'camera-only', 'curve', 'unnamed',
        'map-cap', 'nothing'])
def test_what_the_sign_shows(line, camera, expected):
  assert sign_state(line, camera, False) == expected
  metric = sign_state(line, camera, True)
  assert metric is None if expected is None else metric == SignState(**{**expected.__dict__, 'metric': True})


def test_only_a_line_that_names_a_limit_moves_to_the_sign():
  assert names_limit(CAP) and names_limit(TargetLine('SIGN', 46, False, 40)) and names_limit(NOT_CAPPING)
  assert not any(names_limit(line) for line in (None, TargetLine('LIMIT', 81), TargetLine('CURVE', 41), TargetLine('MAP', 35),
                                                TargetLine('TARGET', 44)))


class CameraSM(dict):
  alive = {'carStateSP': True}
  valid = {'carStateSP': True}


def test_the_camera_reading_keeps_the_chips_rules():
  sm = CameraSM(carStateSP=custom.CarStateSP.new_message(rivianCameraLimit=65 * MPH, rivianCameraLimitValid=True))
  assert camera_limit_value(sm, True, False) == 65 and camera_limit_value(sm, True, True) == 105
  assert camera_limit_label(sm, True, False) == 'camera 65'
  assert camera_limit_value(sm, False, False) is None  # nothing received since going onroad
  for state in (custom.CarStateSP.new_message(rivianCameraLimit=65 * MPH, rivianCameraLimitValid=False),
                custom.CarStateSP.new_message(rivianCameraLimit=math.nan, rivianCameraLimitValid=True),
                custom.CarStateSP.new_message(rivianCameraLimit=0., rivianCameraLimitValid=True)):
    assert camera_limit_value(CameraSM(carStateSP=state), True, False) is None
  assert camera_limit_value(CameraSM(), True, False) is None and camera_limit_value(CameraSM(carStateSP=SimpleNamespace()), True, False) is None
  dead = CameraSM(carStateSP=sm['carStateSP'])
  dead.alive = {'carStateSP': False}
  assert camera_limit_value(dead, True, False) is None


def valid_plan(rng, set_kph):
  """A published Assist frame with every field valid, around the selection: the line's own fuzz rarely makes one."""
  selection = set_kph * CV.KPH_TO_MS
  target = f32(optional(rng, [selection, selection - 0.4 * MPH, selection - 4 * MPH, selection - 9 * MPH, selection + 3 * MPH]))
  flags = {name: bool(rng.integers(2)) for name in ('stale', 'active', 'signConfirmed', 'signConfirmedRaise')}
  limiter = {'baseTarget': target, 'baseSource': int(optional(rng, [0, 3, 3]))}
  assist = {'effectiveTargetValid': True, 'vTarget': target, 'appliedLimit': f32(optional(rng, [25, 40, 70, 75]) * MPH), **flags}
  return fields_plan(target, limiter['baseSource'], **{k: v for k, v in assist.items() if k != 'vTarget'}), limiter, assist


def test_differential_the_sign_shows_what_the_line_names_and_nothing_more():
  # over the line's own fuzz: the sign carries a limit exactly when PR #85's line names one, yellow (a badge) exactly when
  # that line is yellow, held exactly when it is held; where main shows no line, only a fresh, valid, active limit
  rng = np.random.default_rng(86)
  counts = {'none': 0, 'neutral': 0, 'badge': 0, 'held': 0, 'added': 0}
  for i in range(4000):
    set_kph = optional(rng, [cruise_kph(45), cruise_kph(81), cruise_kph(85), 136.8, 100.])
    sm, limiter, assist = fuzz_plan(rng, set_kph) if i % 2 else valid_plan(rng, set_kph)
    line, main_line = both(sm, set_kph)
    camera = optional(rng, [None, None, line.limit if line is not None and line.limit is not None else None, 65])
    state = sign_state(line, camera, False)
    where = (i, set_kph, limiter, assist, line, main_line, camera, state)
    if not names_limit(line):
      assert state == (None if camera is None else SignState(camera, CAMERA)), where
      counts['none'] += 1
      continue
    assert (state.value, state.held) == (line.limit, line.held), where
    assert (state.target is not None) == line.applies and state.target in (None, line.value), where
    assert state.source == (CAMERA if camera == line.limit or (line.kind == 'SIGN' and camera is None) else MAP), where
    assert state.camera == (None if camera in (None, line.limit) else camera), where
    target, selection = limiter['baseTarget'], set_kph * CV.KPH_TO_MS
    if state.target is not None:  # the badge: a real cap below the selection, or a reported raise above it
      assert target < selection or assist['signConfirmedRaise'] is True, where
    if main_line is None:  # no line on main: only a fresh, valid, active limit
      assert strict_facts(limiter, assist) and assist['stale'] is False and assist['active'] is True, where
      counts['added'] += 1
    counts['badge' if state.target is not None else 'neutral'] += 1
    counts['held'] += state.held
  assert min(counts.values()) > 10, counts


def test_the_hud_update_decides_the_sign_from_its_line():
  hud = sp_hud(planner_sm(assist_frame(75, 1.08, cruise_kph(85)).services['longitudinalPlanSP']), Clock(), set_kph=cruise_kph(85))
  hud._update_state()
  assert hud.set_speed_target.text == 'LIMIT 75 (81)' and hud._sign_state == SignState(75, MAP, 81)
  hud.ui_state.sm.services['carStateSP'] = custom.CarStateSP.new_message(rivianCameraLimit=75 * MPH, rivianCameraLimitValid=True)
  hud.ui_state.sm.alive['carStateSP'] = hud.ui_state.sm.valid['carStateSP'] = True
  hud._update_state()
  assert hud._sign_state == SignState(75, CAMERA, 81)
  hud.ui_state.sm = planner_sm(assist_frame(75, 1.15, cruise_kph(85)).services['longitudinalPlanSP'])  # not capping
  hud._update_state()
  assert hud._sign_state == SignState(75, MAP)


# where it goes

def blind_spot_top():
  src = (ROOT / 'openpilot/selfdrive/ui/sunnypilot/onroad/blind_spot_indicators.py').read_text()
  return int(re.search(r'BLIND_SPOT_Y_OFFSET = (\d+)', src).group(1))


def test_the_dot_constants_are_the_status_dots():
  src = (ROOT / 'openpilot/selfdrive/ui/mici/onroad/confidence_ball.py').read_text()
  assert 'status_dot_radius = 16' in src and 'margin = 10' in src
  assert 'dot_x = self._rect.x + self._rect.width - margin - status_dot_radius' in src
  assert (sls.DOT_RADIUS, sls.DOT_MARGIN) == (16, 10) and sls.DOT_GAP > sls.DOT_SHADOW


SET_SPEEDS = ['20', '45', '85', '100', '118', '137', '145']  # 2-digit mph, 3-digit km/h (the cruise's 145 km/h maximum)
STATES = [SignState(75, CAMERA), SignState(75, MAP, 81, camera=65), SignState(25, MAP, 29, held=True, camera=105),
          SignState(5, CAMERA, 9), SignState(100, MAP, 100, held=True, camera=99), SignState(65, CAMERA, 85, camera=105)]


@pytest.mark.parametrize('metric', [False, True], ids=['mph', 'kmh'])
@pytest.mark.parametrize('state', STATES, ids=lambda s: f'{s.value}-{s.target}-{s.camera}-{"held" if s.held else ""}')
def test_the_sign_sits_left_of_the_dot_clear_of_everything(state, metric):
  state = SignState(**{**state.__dict__, 'metric': metric})
  if metric:  # km/h: three digits everywhere
    state = SignState(**{**state.__dict__, 'value': state.value + 40, 'target': state.target and state.target + 40,
                         'camera': state.camera and state.camera + 40})
  view = MICI_VIEW
  dot_left = view.right - sls.DOT_COLUMN
  for set_speed in SET_SPEEDS:
    lay = layout(state, view, set_speed)
    assert lay is not None, set_speed
    boxes = lay.boxes()
    w = sls.ROUND_D if metric else sls.PLATE_W
    assert (lay.plate.w, lay.plate.y) == (w, view.y + sls.SIGN_TOP)  # level with the dot at its highest
    for box in boxes:
      assert view.x <= box.x and view.y <= box.y and box.bottom <= view.bottom
      assert box.right <= sign_right(view) and box.right + sls.DOT_SHADOW < dot_left  # the dot and its shadow, at any height
      assert not box.overlaps(keepout(view, set_speed))  # the set-speed number and its tap target
      assert box.bottom < blind_spot_top()  # above the right blind-spot indicator and the horizon
    assert max(b.right for b in boxes) == pytest.approx(sign_right(view))  # flush with the gap: the same place every frame
    extras = [b for b in (lay.badge, lay.tag) if b is not None]
    for i, a in enumerate(extras + [lay.plate]):
      for b in (extras + [lay.plate])[i + 1:]:
        assert not a.overlaps(b), (a, b)
    for extra in extras:  # beside the plate, within its height
      assert extra.right <= lay.plate.x - sls.EXTRA_GAP + 1e-9 and lay.plate.y <= extra.y and extra.bottom <= lay.plate.bottom
    assert (lay.badge is not None) == (state.target is not None) and (lay.tag is not None) == (state.camera is not None)
    assert (lay.held is not None) == state.held
    if lay.held is not None:
      assert lay.plate.x < lay.held.x and lay.held.right < lay.plate.right and lay.held.y < lay.plate.bottom < lay.held.bottom


def test_the_same_sign_has_the_same_place():
  a, b = layout(SignState(75, CAMERA)), layout(SignState(105, MAP, 115, camera=99, held=True))
  assert a.plate == b.plate and a.disc == b.disc
  assert layout(SignState(75, CAMERA), set_speed='45').plate == layout(SignState(75, CAMERA), set_speed='85').plate


def test_a_view_too_narrow_shows_no_sign():
  # the navigation panel leaves 275 px: the sign would reach into the set-speed corner, so the line keeps the limit
  for state in (SignState(75, CAMERA), SignState(75, MAP, 81, camera=65), SignState(100, MAP, metric=True)):
    assert layout(state, NAV_VIEW, '85') is None
  assert layout(SignState(75, CAMERA), Box(72, 0, 200, 240)) is None


def test_the_plate_number_fits_inside_the_plate():
  consts = draw_namespace(Raylib())  # the draw module's own sizes
  for text in ('5', '75', '85', '100', '120', '145'):
    for width, size in ((sls.PLATE_W - 12, consts['NUMBER_FONT_PLATE']), (sls.ROUND_D - 22, consts['NUMBER_FONT_ROUND'])):
      while size > consts['NUMBER_MIN_FONT'] and BOLD(text, size) > width:
        size -= 1
      assert BOLD(text, size) <= width, (text, width)


def test_the_plate_is_toned_down_in_the_dark():
  assert plate_white(-1) == plate_white(math.nan) == plate_white(60.) == plate_white(sls.LIGHT_DAY) == sls.PLATE_DAY
  assert plate_white(0.) == plate_white(sls.LIGHT_NIGHT) == sls.PLATE_NIGHT < sls.PLATE_DAY
  assert sls.PLATE_NIGHT < plate_white(15.) < sls.PLATE_DAY
  src = (ROOT / 'openpilot/selfdrive/ui/ui_state.py').read_text()
  assert 'self.light_sensor = max(100.0 - cam_state.exposureValPercent, 0.0)' in src  # brighter is more light; -1 unknown


# the renderer, run from its source over a recording raylib stand-in

Color = namedtuple('Color', 'r g b a')
YELLOW = (255, 214, 10)


class Raylib:
  Color = staticmethod(Color)

  def __init__(self):
    self.calls = []

  @staticmethod
  def Rectangle(x, y, w, h):
    return Box(x, y, w, h)

  @staticmethod
  def Vector2(x, y):
    return SimpleNamespace(x=x, y=y)

  def __getattr__(self, name):
    if not name.startswith('draw_'):
      raise AttributeError(name)
    return lambda *args: self.calls.append((name, *args))

  def texts(self):
    return [c[2] for c in self.calls if c[0] == 'draw_text_ex']


def font_measure(font, text, size):
  return SimpleNamespace(x=(BOLD if font in ('bold', 'display') else SEMIBOLD)(text, size), y=size)


def draw_namespace(rl):
  tree = ast.parse((ROOT / DRAW).read_text())
  body = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
  namespace = {name: getattr(sls, name) for name in dir(sls) if not name.startswith('__')} | {'rl': rl, 'measure_text_cached': font_measure}
  exec(compile(ast.Module(body=body, type_ignores=[]), DRAW, 'exec'), namespace)
  return namespace


def sp_render(state, line, can_draw=True, view=MICI_VIEW, light=60., set_speed='85'):
  """HudRendererSP._render, _layout_sign and _draw_target from source; the base renderer draws the set-speed box, whose full
  layout draws the line under it through _draw_target."""
  rl = Raylib()
  hud = SimpleNamespace(_sign_state=state, _sign_layout='stale', set_speed_target=line, _can_draw_top_icons=can_draw, is_cruise_set=True,
                        _font_bold='bold', _font_display='display', _font_semi_bold='semibold',
                        _set_speed_text_and_colors=lambda alpha: (set_speed, None, None),
                        blind_spot_indicators=SimpleNamespace(render=lambda rect: None),
                        lane_centering_indicator=SimpleNamespace(render=lambda rect: None))

  class Base:
    def _render(self, rect):
      hud._draw_target(rect.x + 17, rect.y + 150, 1.)

    def _draw_target(self, x, y, alpha):
      if hud.set_speed_target is not None:  # as the base: no line, nothing drawn
        rl.calls.append(('line', hud.set_speed_target.text))

  namespace = {'rl': rl, 'Box': Box, 'names_limit': names_limit, 'sign_layout': sign_layout, 'set_speed_keepout': set_speed_keepout,
               'plate_white': plate_white, 'draw_speed_limit_sign': draw_namespace(rl)['draw_speed_limit_sign'],
               'measure_text_cached': font_measure, 'FONT_SIZES': SimpleNamespace(set_speed=112), 'MAX_TAP_WIDTH': 162,
               'MAX_TAP_HEIGHT': 150, 'ui_state': SimpleNamespace(light_sensor=light), 'super': lambda: Base()}
  for name in ('_render', '_layout_sign', '_draw_target'):
    setattr(hud, name, (lambda f: lambda *a: f(hud, *a))(method(MICI_SP, 'HudRendererSP', name, namespace)))
  hud._render(SimpleNamespace(x=view.x, y=view.y, width=view.w, height=view.h))
  return hud, rl


def plate_fill(rl):
  return next(c for c in rl.calls if c[0] in ('draw_rectangle_rounded', 'draw_circle_v'))[-1]


def test_the_sign_replaces_the_limit_line_and_the_camera_chip():
  hud, rl = sp_render(SignState(75, MAP, 81), CAP)
  assert ('line', 'LIMIT 75 (81)') not in rl.calls  # no LIMIT line under MAX
  assert not any(t.startswith('camera') for t in rl.texts())  # and no camera chip
  assert rl.texts() == ['SPEED', 'LIMIT', '75', '81']
  plate = next(c for c in rl.calls if c[0] == 'draw_rectangle_rounded')[1]
  assert plate == hud._sign_layout.plate == layout(SignState(75, MAP, 81)).plate
  badge = [c for c in rl.calls if c[0] == 'draw_rectangle_rounded' and c[-1][:3] == YELLOW]
  assert len(badge) == 1 and badge[0][1] == hud._sign_layout.badge
  assert [c[-1] for c in rl.calls if c[0] == 'draw_text_ex' and c[2] == '81'] == [Color(0, 0, 0, 255)]  # black on yellow
  assert any(c[0] == 'draw_triangle_fan' for c in rl.calls)  # the map pin
  source = (ROOT / MICI_SP).read_text()
  assert 'draw_camera_limit' not in source and 'rect.x + 205' not in source


@pytest.mark.parametrize('line', [None, NOT_CAPPING], ids=['camera-only', 'not-capping'])
def test_no_badge_unless_the_line_is_yellow(line):
  _, rl = sp_render(sign_state(line, 75, False), line)
  assert not any(c[-1][:3] == YELLOW for c in rl.calls if c[0] == 'draw_rectangle_rounded')
  assert rl.texts() == ['SPEED', 'LIMIT', '75'] and not any(c[0] == 'line' for c in rl.calls)
  assert not any(c[0] == 'draw_triangle_fan' for c in rl.calls)  # the camera's glyph, no pin


@pytest.mark.parametrize('line', [TargetLine('CURVE', 41), TargetLine('MAP', 35), TargetLine('TARGET', 44), TargetLine('LIMIT', 81, True)],
                         ids=lambda line: line.text)
def test_lines_that_name_no_limit_stay_under_the_set_speed(line):
  _, rl = sp_render(sign_state(line, 75, False), line)
  assert ('line', line.text) in rl.calls and rl.texts() == ['SPEED', 'LIMIT', '75']


def test_the_sign_hides_under_an_alert_and_the_line_keeps_the_limit():
  hud, rl = sp_render(SignState(75, MAP, 81), CAP, can_draw=False)
  assert hud._sign_layout is None and rl.texts() == [] and ('line', 'LIMIT 75 (81)') in rl.calls
  assert [c for c in rl.calls if c[0] != 'line'] == []


def test_a_view_too_narrow_keeps_the_line():
  hud, rl = sp_render(SignState(75, MAP, 81), CAP, view=NAV_VIEW)
  assert hud._sign_layout is None and rl.calls == [('line', 'LIMIT 75 (81)')]


def test_no_sign_without_a_limit():
  hud, rl = sp_render(None, TargetLine('CURVE', 41))
  assert hud._sign_layout is None and rl.calls == [('line', 'CURVE 41')]


def test_a_held_limit_is_dimmed_with_a_held_tag():
  hud, rl = sp_render(SignState(25, MAP, 29, held=True), HELD_CAP)
  assert rl.texts() == ['SPEED', 'LIMIT', '25', '29', 'HELD'] and ('line', HELD_CAP.text) not in rl.calls
  assert plate_fill(rl).a == int(255 * sls.HELD_ALPHA)
  held = [c for c in rl.calls if c[0] == 'draw_rectangle_rounded'][-1]
  assert held[1] == hud._sign_layout.held and held[-1].a > 200  # the tag itself is not dimmed
  _, fresh = sp_render(SignState(25, MAP, 29), CAP)
  assert plate_fill(fresh).a == 255 and 'HELD' not in fresh.texts()


def test_a_disagreeing_camera_gets_its_own_tag():
  hud, rl = sp_render(SignState(75, MAP, 81, camera=65), CAP)
  assert rl.texts() == ['SPEED', 'LIMIT', '75', '81', '65']
  tag = [c for c in rl.calls if c[0] == 'draw_rectangle_rounded' and c[1] == hud._sign_layout.tag]
  assert len(tag) == 1 and tag[0][-1] == Color(0, 0, 0, 170)  # the target line's dark pill


def test_km_h_draws_a_round_red_ring_sign():
  hud, rl = sp_render(SignState(100, CAMERA, 110, metric=True), TargetLine('LIMIT', 110, False, 100), set_speed='120')
  rings = [c for c in rl.calls if c[0] == 'draw_ring']
  assert len(rings) == 1 and rings[0][-1][:3] == (214, 20, 26)
  assert rl.texts() == ['100', '110'] and hud._sign_layout.plate.w == sls.ROUND_D


@pytest.mark.parametrize('light, white', [(60., sls.PLATE_DAY), (-1., sls.PLATE_DAY), (2., sls.PLATE_NIGHT)], ids=['day', 'unknown', 'night'])
def test_the_renderer_tones_the_plate_by_the_light(light, white):
  _, rl = sp_render(SignState(75, CAMERA), None, light=light)
  assert plate_fill(rl)[:3] == (white, white, white)


def test_the_renderer_never_raises_on_a_bad_state():
  hud, rl = sp_render(SimpleNamespace(metric=False), CAP)  # a state the layout cannot read
  assert hud._sign_layout is None and rl.calls == [('line', 'LIMIT 75 (81)')]


def test_the_base_draws_the_line_through_draw_target():
  # the full-size box draws the line only through _draw_target, which the SP renderer overrides for the sign
  src = (ROOT / MICI).read_text()
  assert 'self._draw_target(x + 17, y + 150, alpha)' in src
  draw_set_speed = ast.get_source_segment(src, next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == '_draw_set_speed'))
  assert draw_set_speed.count('_draw_target') == 1
