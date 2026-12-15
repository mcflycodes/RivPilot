"""The comma four HUD's set-speed box: the driver's SET speed always, the planner's TARGET beside it when they differ.

Pure functions over real cereal messages; no raylib, no UI state.
"""
import ast
import math
import re
from collections import namedtuple
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.sunnypilot.onroad import set_speed_target as sst
from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import (Box, SelectionTracker, SetSpeedFade, SetSpeedLayout, TargetLine,
                                                                       compact_boxes, fit_text, long_control_active, set_speed_layout,
                                                                       set_speed_value, speed_value, target_line, torque_bar_envelope)
from openpilot.selfdrive.ui.sunnypilot.onroad.sla_target import sla_target_display
from openpilot.selfdrive.ui.sunnypilot.onroad.camera_limit import camera_limit_speed
from openpilot.selfdrive.ui.sunnypilot.onroad.speed_limit_sign import sign_state

from .test_pr50_review_r1 import method

ROOT = Path(__file__).resolve().parents[3]
AlertSize = log.SelfdriveState.AlertSize
MPH = CV.MPH_TO_MS
MICI_VIEW = Box(72, 0, 536 - 72, 240)  # the camera view beside the side panel, as it is whenever an alert shows


def cruise_kph(mph):
  """The cruise's stored selection for a set speed in mph: km/h rounded to 0.1 (56 mph is 90.1 km/h)."""
  return round(mph * CV.MPH_TO_KPH, 1)


class SM:
  def __init__(self, services, alive=True, valid=True):
    self.services = services
    self.alive = dict.fromkeys(services, alive)
    self.valid = dict.fromkeys(services, valid)

  def __getitem__(self, service):
    return self.services[service]


def plan(target=None, source='cruise', assist_target=None, limit=0., stale=False, sign=False, raised=False, active=False, **sm_kwargs):
  """target / assist_target in m/s; a None target leaves the final-limiter explanation unpublished (an older planner)."""
  msg = messaging.new_message('longitudinalPlanSP')
  p = msg.longitudinalPlanSP
  if target is not None:
    p.finalLimiter.baseTarget = target
    p.finalLimiter.baseSource = source
  if assist_target is not None:
    a = p.speedLimit.assist
    a.effectiveTargetValid = True
    a.vTarget = assist_target
    a.appliedLimit = limit
    a.stale = stale
    a.signConfirmed = sign
    a.signConfirmedRaise = raised
    a.active = active
  return SM({'longitudinalPlanSP': msg.as_reader().longitudinalPlanSP}, **sm_kwargs)


def line(sm, set_mph=56, metric=False, received=True, long_active=True, settled=True, set_kph=None):
  return target_line(sm, received, long_active, cruise_kph(set_mph) if set_kph is None else set_kph, metric, settled)


def held_cap():
  # the case that started this: a held low limit plus the offset capped the speed far below the selection
  return plan(29 * MPH, 'speedLimitAssist', assist_target=29 * MPH, limit=25 * MPH, stale=True)


# SET vs TARGET

def test_no_second_line_when_the_planner_aims_for_the_selection():
  assert line(plan(cruise_kph(56) * CV.KPH_TO_MS)) is None


def test_a_held_stale_limit_is_the_target_not_the_set_speed():
  assert line(held_cap()) == TargetLine('LIMIT', 29, held=True, limit=25)  # the qualified limit and the target it holds
  assert line(held_cap()).text == 'LIMIT 25 (29) HELD'
  assert set_speed_value(cruise_kph(56), False) == 56  # the big number stays the selection


@pytest.mark.parametrize('source, kind', [
  ('curveSpeed', 'CURVE'),
  ('sccVision', 'CURVE'),
  ('sccMap', 'MAP'),
  ('cruise', 'TARGET'),
])
def test_the_source_names_the_target(source, kind):
  assert line(plan(38 * MPH, source)) == TargetLine(kind, 38)


def test_an_assist_cap_with_a_qualified_limit_is_a_limit():
  assert line(plan(40 * MPH, 'speedLimitAssist', assist_target=40 * MPH, limit=35 * MPH)).text == 'LIMIT 35 (40)'
  # the Assist ceiling folded into the cruise target leaves the source as cruise
  assert line(plan(40 * MPH, 'cruise', assist_target=40 * MPH, limit=35 * MPH)).text == 'LIMIT 35 (40)'


def test_a_sign_confirmed_raise_above_the_selection():
  sm = plan(52 * MPH, 'cruise', assist_target=52 * MPH, limit=45 * MPH, sign=True, raised=True)
  assert line(sm, set_mph=45).text == 'SIGN 45 (52)'


def test_a_stale_confirmation_is_a_held_limit_not_a_sign():
  sm = plan(52 * MPH, 'speedLimitAssist', assist_target=52 * MPH, limit=45 * MPH, sign=True, stale=True)
  assert line(sm, set_mph=60).text == 'LIMIT 45 (52) HELD'


# B5: LIMIT only for a qualified Assist limit behind that very target

def test_a_pass_through_cruise_target_is_never_a_limit():
  # Assist valid with no qualified limit (its no-limit selection): not a LIMIT
  assert line(plan(50 * MPH, 'cruise', assist_target=50 * MPH, limit=0.)).text == 'TARGET 50'
  # Assist has a limit, but the base target is not Assist's own target
  assert line(plan(50 * MPH, 'cruise', assist_target=60 * MPH, limit=55 * MPH)).text == 'TARGET 50'
  # a curve cap below an Assist limit is the curve's
  assert line(plan(41 * MPH, 'curveSpeed', assist_target=50 * MPH, limit=45 * MPH)).text == 'CURVE 41'


def test_assist_output_without_a_qualified_limit_is_a_plain_target():
  assert line(plan(29 * MPH, 'speedLimitAssist', assist_target=29 * MPH, limit=0., stale=True)).text == 'TARGET 29 HELD'


def test_a_set_press_never_flashes_a_target_from_the_previous_selection():
  tracker = SelectionTracker()
  tracker.update(cruise_kph(56), 1_000_000_000)
  ss = 2_000_000_000
  assert tracker.settled(ss)
  # the driver presses + to 60; the planner frame on screen was planned for 56 (an Assist-valid pass-through)
  tracker.update(cruise_kph(60), ss)
  stale_frame = plan(cruise_kph(56) * CV.KPH_TO_MS, 'cruise', assist_target=cruise_kph(56) * CV.KPH_TO_MS, limit=0.)
  for plan_ns in (ss - 10_000_000, ss + 50_000_000, ss + sst.SELECTION_SETTLE_NS - 1):
    assert line(stale_frame, set_mph=60, settled=tracker.settled(plan_ns)) is None
  # once a frame from after the change arrives it carries 60: still nothing
  assert tracker.settled(ss + sst.SELECTION_SETTLE_NS)
  assert line(plan(cruise_kph(60) * CV.KPH_TO_MS, 'cruise'), set_mph=60, settled=True) is None
  # an unchanged selection does not restart the window
  tracker.update(cruise_kph(60), ss + 10**9)
  assert tracker.changed_ns == ss


# B3: never raise, fall back to the Assist target

def test_without_the_final_limiter_the_assist_target_is_used():
  assert line(plan(None, assist_target=29 * MPH, limit=25 * MPH, stale=True)).text == 'LIMIT 29 HELD'  # missing telemetry: main's line exactly
  assert line(plan(None)) is None


def assist(**kw):
  fields = {'effectiveTargetValid': True, 'vTarget': 29 * MPH, 'appliedLimit': 25 * MPH, 'stale': True, 'signConfirmed': False}
  return SimpleNamespace(**(fields | kw))


@pytest.mark.parametrize('plan_sp', [
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist()), finalLimiter=None),
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist())),  # an old schema: no finalLimiter at all
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist()), finalLimiter=SimpleNamespace()),  # no fields
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist()), finalLimiter=SimpleNamespace(baseTarget=None, baseSource=None)),
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist()), finalLimiter=SimpleNamespace(baseTarget=math.nan, baseSource=3)),
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist()), finalLimiter=SimpleNamespace(baseTarget='junk', baseSource='junk')),
], ids=['none', 'missing', 'no-fields', 'none-fields', 'nan', 'junk'])
def test_a_missing_or_broken_final_limiter_falls_back_to_assist(plan_sp):
  assert line(SM({'longitudinalPlanSP': plan_sp})).text == 'LIMIT 29 HELD'  # missing telemetry: main's line exactly


@pytest.mark.parametrize('plan_sp', [
  None,
  SimpleNamespace(),
  SimpleNamespace(speedLimit=None, finalLimiter=None),
  SimpleNamespace(speedLimit=SimpleNamespace(assist=SimpleNamespace(vTarget=math.nan, effectiveTargetValid=True))),
], ids=['none', 'empty', 'none-fields', 'nan-assist'])
def test_nothing_to_show_never_raises(plan_sp):
  assert line(SM({'longitudinalPlanSP': plan_sp})) is None


def test_a_missing_service_never_raises():
  assert line(SM({})) is None
  assert long_control_active(SM({}), True, True, True) is False


@pytest.mark.parametrize('bad', [0., -1., math.nan, math.inf, 255. / 3.6], ids=['zero', 'negative', 'nan', 'inf', 'unset'])
def test_an_unusable_target_shows_nothing(bad):
  assert line(plan(bad, 'speedLimitAssist')) is None


# the 1 mph threshold

@pytest.mark.parametrize('target_mph, shown', [
  (55.0, True),  # 1 mph under the selection (the cruise stores 56 mph as 90.1 km/h: 0.99 mph apart)
  (55.2, False),
  (56.6, False),
  (57.0, True),  # above, as a sign raise would be
  (56.0, False),
])
def test_one_mph_threshold(target_mph, shown):
  assert (line(plan(target_mph * MPH, 'curveSpeed')) is not None) == shown


def test_never_a_second_line_reading_the_set_speed():
  # 1 mph apart but rounding to the same number: 56.49 vs 55.5 both read 56
  assert line(plan(55.5 * MPH, 'curveSpeed'), set_kph=56.49 * CV.MPH_TO_KPH) is None


# units

def test_metric_target_in_kmh():
  assert line(held_cap(), metric=True).text == 'LIMIT 40 (47) HELD'
  assert set_speed_value(cruise_kph(56), True) == 90


@pytest.mark.parametrize('target_kph, shown', [(89, False), (88, True)])  # 0.6 and 1.2 mph under 90 km/h
def test_metric_threshold_is_still_one_mph(target_kph, shown):
  result = line(plan(target_kph * CV.KPH_TO_MS, 'curveSpeed'), set_kph=90., metric=True)
  assert (result == TargetLine('CURVE', target_kph)) if shown else result is None


# gating

@pytest.mark.parametrize('kwargs', [{'received': False}, {'long_active': False}, {'settled': False}, {'set_kph': 255.}, {'set_kph': -1.},
                                    {'set_kph': 0.}],
                         ids=['not-received', 'long-inactive', 'unsettled', 'cruise-unset', 'cruise-unavailable', 'cruise-zero'])
def test_nothing_without_a_live_active_selection(kwargs):
  assert line(held_cap(), **kwargs) is None


@pytest.mark.parametrize('sm_kwargs', [{'alive': False}, {'valid': False}], ids=['dead', 'invalid'])
def test_nothing_from_a_dead_or_invalid_plan(sm_kwargs):
  assert line(plan(29 * MPH, 'speedLimitAssist', **sm_kwargs)) is None


# B4: only while openpilot longitudinal is actually commanding

def controls(state='enabled', long_active=True, override=False, cruise=True, **sm_kwargs):
  cs = messaging.new_message('carState')
  cs.carState.cruiseState.enabled = cruise
  ss = messaging.new_message('selfdriveState')
  ss.selfdriveState.state = state
  ss.selfdriveState.enabled = state in ('preEnabled', 'enabled', 'softDisabling', 'overriding')
  ss.selfdriveState.active = state in ('enabled', 'softDisabling', 'overriding')
  cc = messaging.new_message('carControl')
  cc.carControl.enabled = ss.selfdriveState.enabled
  cc.carControl.longActive = long_active
  cc.carControl.cruiseControl.override = override
  return SM({'carState': cs.as_reader().carState, 'selfdriveState': ss.as_reader().selfdriveState, 'carControl': cc.as_reader().carControl},
            **sm_kwargs)


def test_long_control_active_only_while_commanding():
  assert long_control_active(controls(), True, True, True)
  # preEnabled: selfdriveState.enabled but not active, even if controlsd already calls it longActive
  assert not long_control_active(controls('preEnabled'), True, True, True)
  assert not long_control_active(controls(long_active=False), True, True, True)  # a gas override or ACC cancel
  assert not long_control_active(controls(override=True), True, True, True)
  assert not long_control_active(controls('disabled', long_active=False), True, True, True)
  assert not long_control_active(controls(), True, False, True)
  assert not long_control_active(controls(), True, True, False)
  assert not long_control_active(controls(), False, True, True)  # no carState yet
  assert not long_control_active(controls(cruise=False), True, True, True)  # the car's ACC is off
  assert not long_control_active(controls(alive=False), True, True, True)


def test_an_acc_cancel_hides_the_target_despite_a_stale_plan_frame():
  frame = held_cap()  # the last planner frame still carries the cap
  assert line(frame, long_active=long_control_active(controls(), True, True, True)).text == 'LIMIT 25 (29) HELD'
  cancelled = controls('disabled', long_active=False)
  assert line(frame, long_active=long_control_active(cancelled, True, True, True)) is None
  assert line(frame, long_active=long_control_active(controls('preEnabled'), True, True, True)) is None


# the alert-size visibility rule

@pytest.mark.parametrize('size, layout', [
  (None, SetSpeedLayout.FULL),
  (AlertSize.none, SetSpeedLayout.FULL),
  (AlertSize.small, SetSpeedLayout.COMPACT),  # SLA prompts, speed below target, uncertain stop: the box stays up
  (AlertSize.mid, SetSpeedLayout.HIDDEN),
  (AlertSize.full, SetSpeedLayout.HIDDEN),
], ids=['no-alert', 'none', 'small', 'mid', 'full'])
def test_set_speed_layout_follows_the_alert_size(size, layout):
  assert set_speed_layout(size) is layout


# B2: mid and full alerts take the box off at once

def fade():
  return SetSpeedFade(FirstOrderFilter(0., 0.1, 1 / 60))


def settle(f, layout, frames=120):
  for _ in range(frames):
    alpha = f.update(True, layout)
  return alpha


@pytest.mark.parametrize('size', [AlertSize.mid, AlertSize.full], ids=['mid', 'full'])
@pytest.mark.parametrize('start', [SetSpeedLayout.FULL, SetSpeedLayout.COMPACT], ids=['from-full', 'from-compact'])
def test_a_mid_or_full_alert_stops_drawing_the_box_on_its_first_frame(size, start):
  f = fade()
  assert settle(f, start) > 0.99
  hidden = set_speed_layout(size)
  assert [f.update(True, hidden) for _ in range(30)] == [0.] * 30  # no fade-out drawn over the alert
  assert f.filter.x == 0.
  after = [f.update(True, SetSpeedLayout.FULL) for _ in range(3)]  # back: fades in from nothing
  assert 0. < after[0] < after[1] < after[2] < 0.5


def test_a_layout_change_never_moves_the_box_while_it_is_on_screen():
  f = fade()
  assert settle(f, SetSpeedLayout.FULL) > 0.99
  assert f.update(True, SetSpeedLayout.COMPACT) < 0.2  # starts over in the new place
  assert settle(f, SetSpeedLayout.COMPACT) > 0.99
  assert f.update(True, SetSpeedLayout.FULL) < 0.2


# B1: the compact layout and the torque bar at its largest

def test_torque_bar_constants_match_the_renderer():
  # the renderer cannot be imported on the host (raylib and UI state): its geometry is checked in the source
  src = (ROOT / 'openpilot/selfdrive/ui/mici/onroad/torque_bar.py').read_text()
  assert f'TORQUE_ANGLE_SPAN = {sst.TORQUE_ANGLE_SPAN}' in src
  assert f'rect.width / ({sst.TORQUE_VIEW_WIDTH} * self._scale)' in src
  assert f'torque_line_radius = {sst.TORQUE_LINE_RADIUS} * self._scale' in src
  assert re.search(rf'torque_line_offset = np\.interp\(.*\[22 \* self\._scale, {sst.TORQUE_LINE_MAX_OFFSET} \* self\._scale\]\)', src)
  assert re.search(rf'torque_line_height = np\.interp\(.*\[14 \* self\._scale, {sst.TORQUE_LINE_MAX_HEIGHT} \* self\._scale\]\)', src)
  assert f'cap_radius={sst.TORQUE_CAP_RADIUS} * self._scale' in src
  assert 'cy = rect.y + rect.height + torque_line_radius - torque_line_offset' in src
  assert 'mid_r = torque_line_radius + torque_line_height / 2' in src


def test_the_torque_bar_envelope_on_the_mici_view():
  bar = torque_bar_envelope(MICI_VIEW)
  # measured from torque_bar.arc_bar_pts at |torque| = 1: x 162.3-445.7, y 158.0-221.0 (caps reach 6.3 px past the span)
  assert bar.y == pytest.approx(158.)
  assert bar.x <= 162.3 and bar.right >= 445.7 and bar.bottom >= 221.


@pytest.mark.parametrize('width', [464, 440, 400, 300], ids=['mici', 'narrower', 'narrow', 'narrowest'])
def test_the_compact_set_speed_never_overlaps_the_torque_bar_at_max_torque(width):
  view = Box(MICI_VIEW.x, MICI_VIEW.y, width, MICI_VIEW.h)
  bar = torque_bar_envelope(view)
  number, below = compact_boxes(view, bar)
  for box in (number, below):
    assert not box.overlaps(bar)
    assert box.right <= bar.x - sst.COMPACT_GAP
    assert view.x <= box.x and box.bottom <= view.bottom


def test_the_compact_column_on_the_mici_view():
  number, below = compact_boxes(MICI_VIEW, torque_bar_envelope(MICI_VIEW))
  assert number.w > 60 and below.h >= 36  # room for 130 at 44 px and two 16 px lines
  assert number.y >= 138  # under a small alert's text


# B1 residual: the compact column's text never leaves the column

# Advance widths per pixel of font size, measured with raylib from the app's Inter fonts (loaded at 200 px and scaled, as
# gui_app does; raylib does not kern, so a string is the sum of its glyphs). The fonts are LFS objects the host gates do
# not have, so their metrics are kept here.
INTER_SEMIBOLD = {' ': 0.205, '.': 0.24, '0': 0.55, '1': 0.395, '2': 0.51, '3': 0.535, '4': 0.55, '5': 0.52, '6': 0.535,
                  '7': 0.485, '8': 0.53, '9': 0.535, 'A': 0.595, 'B': 0.54, 'C': 0.61, 'D': 0.595, 'E': 0.5, 'F': 0.48, 'G': 0.62,
                  'H': 0.61, 'I': 0.225, 'J': 0.46, 'K': 0.555, 'L': 0.465, 'M': 0.745, 'N': 0.61, 'O': 0.64, 'P': 0.53, 'Q': 0.64,
                  'R': 0.535, 'S': 0.535, 'T': 0.545, 'U': 0.605, 'V': 0.595, 'W': 0.83, 'X': 0.57, 'Y': 0.58, 'Z': 0.535,
                  '?': 0.445, '-': 0.38, '–': 0.41}
INTER_BOLD = {' ': 0.19, '.': 0.245, '0': 0.565, '1': 0.4, '2': 0.52, '3': 0.54, '4': 0.56, '5': 0.53, '6': 0.545, '7': 0.49,
              '8': 0.545, '9': 0.545, '–': 0.41}


def inter(table):
  return lambda text, size: sum(table[c] for c in text) * size


COMPACT_TEXTS = [(INTER_BOLD, '130', 44), (INTER_BOLD, '56', 44), (INTER_BOLD, '–', 44), (INTER_SEMIBOLD, 'MAX', 16),
                 (INTER_SEMIBOLD, 'NO MAP', 16), (INTER_SEMIBOLD, 'MAP ?', 16), (INTER_SEMIBOLD, 'TARGET', 16),
                 (INTER_SEMIBOLD, '115 HELD', 16), (INTER_SEMIBOLD, 'LIMIT', 16), (INTER_SEMIBOLD, 'CURVE', 16)]


def test_fit_text_shrinks_then_shortens_and_never_overflows():
  measure = inter(INTER_SEMIBOLD)
  assert fit_text(measure, 'LIMIT', 16, 11, 200) == ('LIMIT', 16)
  text, size = fit_text(measure, 'LIMIT', 16, 11, 30)
  assert text == 'LIMIT' and size < 16 and measure(text, size) <= 30
  text, size = fit_text(measure, '115 HELD', 16, 11, 40)  # cut short at the smallest size
  assert size == 11 and text.startswith('115 ') and text.endswith('.') and measure(text, size) <= 40
  assert fit_text(measure, 'LIMIT', 16, 11, 2) == ('', 11)  # nothing fits: nothing drawn
  for width in range(120):
    for table, text, size in COMPACT_TEXTS:
      fitted, fitted_size = fit_text(inter(table), text, size, 11, width)
      assert inter(table)(fitted, fitted_size) <= width
      assert fitted_size >= 11


@pytest.mark.parametrize('width', [464, 400, 330, 300, 280, 250], ids=lambda w: f'view-{w}')
def test_the_compact_text_measures_inside_its_column(width):
  view = Box(MICI_VIEW.x, MICI_VIEW.y, width, MICI_VIEW.h)
  number, below = compact_boxes(view, torque_bar_envelope(view))
  inner = below.w - 2 * 4  # the pill's padding (COMPACT_PAD)
  for table, text, size in COMPACT_TEXTS:
    box_w = number.w if size == 44 else inner
    fitted, fitted_size = fit_text(inter(table), text, size, 11, box_w)
    assert inter(table)(fitted, fitted_size) <= max(0., box_w)
  if width == MICI_VIEW.w:  # the real view: everything whole, at full size
    assert all(fit_text(inter(table), text, size, 11, number.w if size == 44 else inner) == (text, size)
               for table, text, size in COMPACT_TEXTS)


def test_the_hud_draws_the_compact_text_through_fit_text():
  src = (ROOT / 'openpilot/selfdrive/ui/mici/onroad/hud_renderer.py').read_text()
  assert 'return fit_text(lambda t, s: measure_text_cached(font, t, s).x, text, size, COMPACT_MIN_FONT, width)' in src
  assert re.search(r'^COMPACT_MIN_FONT = 11$', src, re.M)


# the HUD's production update over a stub renderer (no window, raylib stubbed)

MICI_SP = 'openpilot/selfdrive/ui/sunnypilot/mici/onroad/hud_renderer.py'
MICI = 'openpilot/selfdrive/ui/mici/onroad/hud_renderer.py'
MODEL_SPEED = 'openpilot/selfdrive/ui/sunnypilot/onroad/model_speed_button.py'
MODEL_FUNCTIONS = ('model_has_speed', 'model_refused', 'model_map_warning', 'model_map_unknown')


def model_functions():
  """model_speed_button.py's planner readers, run from its source (the module needs raylib and the UI state); each is
  self-contained, as the combined-speed tests also run them one at a time."""
  tree = ast.parse((ROOT / MODEL_SPEED).read_text())
  body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in MODEL_FUNCTIONS]
  assert {n.name for n in body} == set(MODEL_FUNCTIONS)
  namespace = {}
  exec(compile(ast.Module(body=body, type_ignores=[]), MODEL_SPEED, 'exec'), namespace)
  return namespace


class Clock:
  def __init__(self, now=100.):
    self.now = now

  def __call__(self):
    return self.now


def rl_stub(clock):
  return SimpleNamespace(get_time=clock, Vector2=lambda x, y: (x, y), Rectangle=lambda x, y, w, h: (x, y, w, h),
                         check_collision_point_rec=lambda p, r: r[0] <= p[0] <= r[0] + r[2] and r[1] <= p[1] <= r[1] + r[3])


class Button:
  def __init__(self, model_on=True):
    self.model_on = model_on
    self.toggles = 0

  def refresh(self):
    pass

  @staticmethod
  def visible():
    return True

  def toggle(self):
    self.model_on = not self.model_on
    self.toggles += 1
    return True


def sp_hud(sm, clock, set_kph=None):
  """The renderer's state and its production SP methods, bound to it."""
  model = model_functions()
  class Base:
    def _update_state(self):
      pass
  namespace = {'rl': rl_stub(clock), 'target_line': target_line, 'long_control_active': long_control_active,
               'sla_target_display': sla_target_display, 'camera_limit_speed': camera_limit_speed, 'sign_state': sign_state,
               'lateral_mode': SimpleNamespace(update=lambda: None, wheel_tint=None),
               'MODEL_OFF_COLOR': 'off', 'REFUSED_COLOR': 'red', 'REFUSED_LABEL': 'NO MAP', 'MODEL_ACTIVE_COLOR': 'amber',
               'UNKNOWN_MAP_LABEL': 'MAP ?', 'SWITCH_AFTER_SHOWN_S': 0.5, 'MAX_SHOWING_ALPHA': 0.5, 'MAX_TAP_WIDTH': 162,
               'MAX_TAP_HEIGHT': 150, 'super': lambda: Base(), 'MousePos': tuple,
               'ui_state': SimpleNamespace(sm=sm, is_metric=False, received_since_started=lambda _s: True, engaged=True),
               **{name: model[name] for name in ('model_has_speed', 'model_map_warning', 'model_map_unknown')}}
  ui_state = namespace['ui_state']
  hud = SimpleNamespace(ui_state=ui_state, set_speed=cruise_kph(56) if set_kph is None else set_kph, is_cruise_set=True, set_speed_label=None,
                        set_speed_tint=None, _engaged=True, set_speed_target=None, _set_speed_changed_time=clock.now,
                        _set_speed_held_time=float('-inf'), _selection=SelectionTracker(), _sp_engaged=True,
                        blind_spot_indicators=SimpleNamespace(update=lambda: None),
                        lane_centering_indicator=SimpleNamespace(update=lambda: None), model_speed_button=Button(),
                        _rect=SimpleNamespace(x=0, y=0), _wheel_hit_rect=None, _angle_tap_armed=False, _angle_tap_consumed=False,
                        _max_tap_armed=False, _max_was_showing=False, _hud_tap_consumed=False, _can_draw_top_icons=True,
                        _set_speed_alpha=0., _set_speed_fade=SetSpeedFade(FirstOrderFilter(0., 0.1, 1 / 20)),
                        _set_speed_layout=SetSpeedLayout.FULL, _status=SimpleNamespace(weight=lambda _s: 0.), _sign_state=None,
                        _draw_set_speed_compact=lambda rect, alpha: None)
  for name in ('_log_hud_exception', '_update_state', '_handle_mouse_press', '_handle_mouse_release', '_max_showing', '_max_tap_rect', '_max_tap_ctx'):
    setattr(hud, name, (lambda f: lambda *a: f(hud, *a))(method(MICI_SP, 'HudRendererSP', name, namespace)))
  # the base's fade over the same clock; the box is drawn in its compact place so nothing real is drawn
  base = method(MICI, 'HudRenderer', '_draw_set_speed', {'rl': rl_stub(clock), 'SET_SPEED_PERSISTENCE': 2.5,
                                                          'UIStatus': SimpleNamespace(DISENGAGED='disengaged'),
                                                          'SetSpeedLayout': SimpleNamespace(COMPACT=SetSpeedLayout.FULL)})
  hud._draw_set_speed = lambda: base(hud, None)
  return hud


def planner_sm(plan_sp, cruise=True, plan_ns=2 * 10**9):
  sm = SM({'longitudinalPlanSP': plan_sp, **controls(cruise=cruise).services})
  sm.logMonoTime = {'carState': 10**9, 'longitudinalPlanSP': plan_ns}
  return sm


# C1: a partial planner message never raises in the HUD update

FIELD_LIMITED = [
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist()), finalLimiter=SimpleNamespace(baseTarget=29 * MPH, baseSource=3)),
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist())),
  SimpleNamespace(combinedSpeed=None),
  SimpleNamespace(combinedSpeed=SimpleNamespace()),
  SimpleNamespace(combinedSpeed=SimpleNamespace(enabled=True)),
  SimpleNamespace(combinedSpeed=SimpleNamespace(enabled=True, modelControls=None, reason=None, mapEvidence=None, suppressed=None)),
  SimpleNamespace(),
  None,
]
FIELD_LIMITED_IDS = ['no-combined-speed', 'assist-only', 'combined-none', 'combined-empty', 'combined-enabled-only', 'combined-none-fields',
                     'empty', 'none']


@pytest.mark.parametrize('plan_sp', FIELD_LIMITED, ids=FIELD_LIMITED_IDS)
def test_model_speed_readers_never_raise_on_a_partial_planner_message(plan_sp):
  model = model_functions()
  for name in ('model_has_speed', 'model_refused', 'model_map_warning', 'model_map_unknown'):
    assert model[name](SM({'longitudinalPlanSP': plan_sp}), True, True) is False
    assert model[name](SM({}), True, True) is False  # no planner message at all


def test_model_speed_readers_still_read_a_full_message():
  model = model_functions()
  msg = messaging.new_message('longitudinalPlanSP')
  combined = msg.longitudinalPlanSP.combinedSpeed
  combined.enabled = combined.modelControls = combined.suppressed = True
  combined.reason = 'unmappedStop'
  combined.mapEvidence = 'unknown'
  sm = SM({'longitudinalPlanSP': msg.as_reader().longitudinalPlanSP})
  assert all(model[name](sm, True, True) for name in ('model_has_speed', 'model_refused', 'model_map_warning', 'model_map_unknown'))
  assert not any(model[name](sm, True, False) for name in ('model_has_speed', 'model_map_warning'))


@pytest.mark.parametrize('plan_sp', FIELD_LIMITED, ids=FIELD_LIMITED_IDS)
def test_the_hud_update_never_raises_on_a_partial_planner_message(plan_sp):
  hud = sp_hud(planner_sm(plan_sp), Clock())
  assert hud.model_speed_button.visible() and hud.set_speed_tint is None  # the combined-speed readers run
  hud._update_state()
  assert hud.set_speed == cruise_kph(56) and hud.set_speed_label is None


def test_the_hud_shows_the_assist_target_from_the_field_limited_shape():
  hud = sp_hud(planner_sm(FIELD_LIMITED[0]), Clock())
  hud._update_state()
  assert hud.set_speed_target.text == 'LIMIT 29 HELD'  # missing telemetry: main's line exactly


# C2: the first carState frame with ACC off hides the target

def test_an_acc_off_car_state_hides_the_target_before_the_controls_catch_up():
  frame = held_cap().services['longitudinalPlanSP']
  hud = sp_hud(planner_sm(frame), Clock())
  hud._update_state()
  assert hud.set_speed_target.text == 'LIMIT 25 (29) HELD'
  # ACC off on the car: carState says so first; selfdriveState and carControl still say active, alive and valid
  sm = planner_sm(frame, cruise=False)
  assert sm['selfdriveState'].active and sm['carControl'].longActive and sm.alive['carControl'] and sm.valid['selfdriveState']
  hud.ui_state.sm = sm
  hud._update_state()
  assert hud.set_speed_target is None
  assert hud.set_speed == cruise_kph(56) and hud.is_cruise_set  # the SET number is the base's, unchanged


# C3: a held target never blocks the MAX-box tap

def test_a_tap_switches_while_a_target_is_continuously_shown():
  clock = Clock(100.)
  hud = sp_hud(planner_sm(plan(38 * MPH, 'curveSpeed').services['longitudinalPlanSP']), clock)  # a persistent curve target
  changed = hud._set_speed_changed_time  # the last real set-speed change
  for _ in range(80):  # 4 s at 20 Hz, past the 2.5 s the box shows after a change
    hud._update_state()
    hud._draw_set_speed()
    assert hud.set_speed_target.text == 'CURVE 38'
    assert hud._set_speed_changed_time == changed  # the target never touches the set-speed-changed time
    clock.now += 0.05
  assert clock.now - changed > 2.5 and hud._set_speed_alpha > 0.99  # still up: held by the target line
  assert hud._max_showing()
  on_box = SimpleNamespace(x=60, y=60)  # a MousePos over the MAX box
  hud._handle_mouse_press(on_box)
  hud._handle_mouse_release(on_box)
  assert hud.model_speed_button.toggles == 1 and not hud.model_speed_button.model_on
  assert hud._set_speed_changed_time == clock.now and hud._hud_tap_consumed  # the tap's own refresh, as before


def test_the_box_lingers_after_the_target_clears_then_fades():
  clock = Clock(100.)
  hud = sp_hud(planner_sm(plan(38 * MPH, 'curveSpeed').services['longitudinalPlanSP']), clock)
  clock.now = 110.
  hud._update_state()
  hud._draw_set_speed()
  hud.set_speed_target = None
  hud._set_speed_fade.filter.x = 1.
  clock.now = 112.  # 2 s after the last target frame: still up
  hud._draw_set_speed()
  assert hud._set_speed_alpha > 0.5
  clock.now = 113.  # 3 s: fading away
  for _ in range(40):
    hud._draw_set_speed()
  assert hud._set_speed_alpha < 0.01


# a Speed Limit Assist line names the published limit and, when it reads differently, the published target: no offset is
# named or inferred, in any driving profile

def f32(v):
  return float(np.float32(v))


def assist_frame(limit_mph, factor, set_kph, active=True, **kw):
  """What the planner publishes for a qualified limit (float32 on the wire) under an offset factor: its target is the offset
  target capped by the selection and by the planner's own ceiling."""
  limit = f32(limit_mph * MPH)
  selection = min(set_kph * CV.KPH_TO_MS, sst.PLANNER_CEILING)
  target = f32(min(limit * factor, selection))
  source = 'speedLimitAssist' if limit * factor < selection else 'cruise'
  return plan(target, source, assist_target=target, limit=limit, active=active, **kw)


def limit_line(limit_mph, factor, set_mph, **kw):
  return target_line(assist_frame(limit_mph, factor, cruise_kph(set_mph), **kw), True, True, cruise_kph(set_mph), False)


def text(result):
  return None if result is None else (result.text, result.applies)


@pytest.mark.parametrize('factor, expected', [
  (1.15, ('LIMIT 75', False)),  # Aggressive: 86.25 is above the 85 selection, so the planner aims for 85: shown, not yellow
  (1.08, ('LIMIT 75 (81)', True)),  # Standard: the posted limit, and the 81 the planner applies below the 85 selection
  (1.0, ('LIMIT 75', True)),  # Relaxed: the target is the limit
], ids=['aggressive', 'standard', 'relaxed'])
def test_every_profile_shows_the_limit(factor, expected):
  assert text(limit_line(75, factor, 85)) == expected


@pytest.mark.parametrize('limit_mph, factor, set_mph, expected', [
  (70, 1.15, 85, ('LIMIT 70 (81)', True)),  # 80.5
  (60, 1.08, 65, ('LIMIT 60 (65)', True)),  # 64.8: a fifth of a mph below the selection is a cap
  (75, 1.08, 81, ('LIMIT 75 (81)', True)),  # 81.0 under 81 mph stored as 130.4 km/h (81.03)
  (75, 1.08, 82, ('LIMIT 75 (81)', True)),
  (75, 1.004, 85, ('LIMIT 75', True)),  # 75.3 reads as the limit: one number, yellow
  (60, 1.15, 69, ('LIMIT 60', False)),  # 69: the planner aims for the selection
  (75, 1.0, 75, ('LIMIT 75', False)),
  (75, 1.15, 85, ('LIMIT 75', False)),
], ids=lambda v: str(v))
def test_yellow_whenever_the_target_is_below_the_selection(limit_mph, factor, set_mph, expected):
  assert text(limit_line(limit_mph, factor, set_mph)) == expected


def test_every_number_is_the_published_limit_or_target_at_any_selection():
  for factor in (1.0, 1.08, 1.15, 0.9):
    for set_mph in range(30, 86):
      frame = assist_frame(45, factor, cruise_kph(set_mph))
      a = frame.services['longitudinalPlanSP']
      target, limit = a.finalLimiter.baseTarget, a.speedLimit.assist.appliedLimit
      result = target_line(frame, True, True, cruise_kph(set_mph), False)
      assert (result.kind, result.limit, result.value) == ('LIMIT', speed_value(limit, False), speed_value(target, False)), (factor, set_mph)
      capping = target < min(cruise_kph(set_mph) * CV.KPH_TO_MS, sst.PLANNER_CEILING) - sst.AT_SELECTION
      assert result.applies == capping, (factor, set_mph)
      expected = f'LIMIT 45 ({result.value})' if capping and result.value != 45 else 'LIMIT 45'
      assert result.text == expected, (factor, set_mph)


@pytest.mark.parametrize('set_kph, raised, expected', [
  (75.6, False, ('SIGN 40 (46)', True)),  # 47 mph: a confirmed 40 + 15% caps it
  (74.0, True, ('SIGN 40 (46)', True)),  # 46 mph stored as 74.0 km/h (45.98 mph): 46.0 raises it, by 0.02 mph
  (46 * MPH * CV.MS_TO_KPH, False, ('SIGN 40', False)),  # exactly 46 mph: the planner aims for the selection
  (72.4, True, ('SIGN 40 (46)', True)),  # 45 mph: a raise above the selection stays yellow
], ids=['47', '46-stored', '46-exact', '45'])
def test_a_sign_confirmed_limit_near_the_selection(set_kph, raised, expected):
  limit, target = f32(40 * MPH), f32(40 * MPH * 1.15)
  sm = plan(target, 'cruise', assist_target=target, limit=limit, sign=True, raised=raised, active=True)
  assert text(target_line(sm, True, True, set_kph, False)) == expected


@pytest.mark.parametrize('above, raised, expected', [
  (0.0005, True, ('SIGN 40 (46)', True)),  # a reported raise is yellow however small
  (0.0005, False, ('SIGN 40', False)),  # float32 noise above the selection without a reported raise is the selection
  (0.002, False, None),  # above the selection with no reported raise: nothing new
  (-0.0005, True, ('SIGN 40', False)),  # at the selection: nothing is raised
  (-0.002, False, ('SIGN 40 (46)', True)),  # a cap, however small
], ids=lambda v: str(v))
def test_a_reported_raise_is_always_yellow(above, raised, expected):
  set_kph = 74.0
  target = set_kph * CV.KPH_TO_MS + above  # a plain float: the published value exactly
  plan_sp = SimpleNamespace(finalLimiter=SimpleNamespace(baseTarget=target, baseSource=0), speedLimit=SimpleNamespace(assist=SimpleNamespace(
    effectiveTargetValid=True, vTarget=target, appliedLimit=f32(40 * MPH), stale=False, active=True, signConfirmed=True,
    signConfirmedRaise=raised)))
  assert text(target_line(SM({'longitudinalPlanSP': plan_sp}), True, True, set_kph, False)) == expected


@pytest.mark.parametrize('source, kind', [('curveSpeed', 'CURVE'), ('sccVision', 'CURVE'), ('sccMap', 'MAP')])
def test_a_curve_or_map_cap_is_never_a_limit(source, kind):
  # the source is classified first, as before: a curve or map cap is never a limit, and within 1 mph shows nothing
  limit = f32(75 * MPH)
  for target_mph, expected in [(84.5, None), (cruise_kph(85) * CV.KPH_TO_MS / MPH, None), (70., (f'{kind} 70', True))]:
    frame = plan(target_mph * MPH, source, assist_target=cruise_kph(85) * CV.KPH_TO_MS, limit=limit, active=True)
    assert text(target_line(frame, True, True, cruise_kph(85), False)) == expected, target_mph


def test_a_target_held_below_a_new_limit_is_shown_with_it():
  # a camera limit only tightens: a 59 cap stays while a 75 limit is applied, and the line says both
  limit, held = f32(75 * MPH), f32(55 * 1.08 * MPH)
  frame = plan(held, 'speedLimitAssist', assist_target=held, limit=limit, active=True)
  assert text(target_line(frame, True, True, cruise_kph(85), False)) == ('LIMIT 75 (59)', True)


def test_a_stale_limit_that_caps_is_held_and_one_that_does_not_shows_nothing():
  assert text(limit_line(75, 1.08, 85, stale=True)) == ('LIMIT 75 (81) HELD', True)
  assert limit_line(75, 1.15, 85, stale=True) is None  # not lowering and not fresh: nothing, as before
  assert limit_line(75, 1.15, 85, active=False) is None  # not active: nothing


@pytest.mark.parametrize('limit_kph, factor, set_kph, expected', [
  (100, 1.08, 120, ('LIMIT 100 (108)', True)),
  (100, 1.15, 110, ('LIMIT 100', False)),
  (80, 1.0, 100, ('LIMIT 80', True)),
  (75 * CV.MPH_TO_KPH, 1.08, 140, ('LIMIT 121 (130)', True)),  # a limit posted in mph reads in km/h, rounded
  (89.6, 1.0, 100, ('LIMIT 90', True)),
  (89.4, 1.0, 100, ('LIMIT 89', True)),
], ids=['std', 'aggr-above', 'relaxed', 'mph-sign', 'round-up', 'round-down'])
def test_metric_names_the_limit_in_kmh(limit_kph, factor, set_kph, expected):
  frame = assist_frame(limit_kph * CV.KPH_TO_MS / MPH, factor, set_kph)
  assert text(target_line(frame, True, True, set_kph, True)) == expected


@pytest.mark.parametrize('kwargs', [{'received': False}, {'long_active': False}, {'settled': False}, {'set_kph': 255.}, {'set_kph': 0.}],
                         ids=['not-received', 'long-inactive', 'unsettled', 'cruise-unset', 'cruise-zero'])
def test_a_limit_at_the_selection_has_the_same_gating(kwargs):
  frame = assist_frame(75, 1.15, cruise_kph(85))
  args = {'received': True, 'long_active': True, 'settled': True, 'set_kph': cruise_kph(85)} | kwargs
  assert target_line(frame, args['received'], args['long_active'], args['set_kph'], False, args['settled']) is None


def test_a_dead_plan_shows_no_limit():
  for sm_kwargs in ({'alive': False}, {'valid': False}):
    assert limit_line(75, 1.15, 85, **sm_kwargs) is None


NO_VALUE = object()
INVALID_INPUTS = [
  ('vTarget', NO_VALUE), ('vTarget', math.nan), ('vTarget', math.inf), ('vTarget', 0.), ('vTarget', -5.), ('vTarget', 255. / 3.6),
  ('vTarget', 'junk'), ('vTarget', None), ('vTarget', '37.9'), ('vTarget', True),
  ('appliedLimit', NO_VALUE), ('appliedLimit', 0.), ('appliedLimit', math.nan), ('appliedLimit', math.inf), ('appliedLimit', -5.),
  ('appliedLimit', 255. / 3.6), ('appliedLimit', 'junk'), ('appliedLimit', '33.5'), ('appliedLimit', True),
  ('effectiveTargetValid', NO_VALUE), ('effectiveTargetValid', False), ('effectiveTargetValid', 1), ('effectiveTargetValid', 'True'),
  ('stale', NO_VALUE), ('stale', True), ('stale', 0), ('stale', None), ('stale', 'False'),
  ('active', NO_VALUE), ('active', False), ('active', 1), ('active', 'True'),
]


EXTRA_INVALID = [('signConfirmed', 'False'), ('signConfirmed', 1), ('signConfirmed', NO_VALUE), ('signConfirmedRaise', 'True'),
                 ('signConfirmedRaise', NO_VALUE), ('vTarget', 38), ('appliedLimit', 33)]  # ints are not the published floats


def main_module():
  """main's set_speed_target (4a519536), pinned: the line the PR must match wherever it adds nothing."""
  import hashlib
  code = (Path(__file__).with_name('fixtures') / 'set_speed_target_4a519536.txt').read_text()
  assert hashlib.sha256(code.encode()).hexdigest() == 'efc83c7d177745dbeefd87ba0034325bbfc7ec245f3786a6a7ada118f0222810'
  namespace = {'__name__': __name__}
  exec(compile(code, '<main-4a519536-set_speed_target>', 'exec'), namespace)
  return SimpleNamespace(**namespace)


MAIN = main_module()


def mains(line, main_line) -> bool:
  """The PR's line is main's line exactly: none when main shows none, else the same kind, target and HELD, no limit, yellow."""
  if line is None or main_line is None:
    return line is None and main_line is None
  return (line.text, line.limit, line.applies) == (main_line.text, None, True) and (line.kind, line.value, line.held) == \
         (main_line.kind, main_line.value, main_line.held)


def invalid_assist(target, field, bad):
  fields = {'effectiveTargetValid': True, 'vTarget': target, 'appliedLimit': f32(75 * MPH), 'stale': False, 'signConfirmed': False,
            'signConfirmedRaise': False, 'active': True}
  if bad is NO_VALUE:
    del fields[field]
  else:
    fields[field] = bad
  return SimpleNamespace(**fields)


def invalid_plan(target, source, field, bad):
  return SM({'longitudinalPlanSP': SimpleNamespace(speedLimit=SimpleNamespace(assist=invalid_assist(target, field, bad)),
                                                   finalLimiter=SimpleNamespace(baseTarget=target, baseSource=source))})


@pytest.mark.parametrize('field, bad', INVALID_INPUTS, ids=lambda v: 'absent' if v is NO_VALUE else str(v))
def test_no_new_line_at_the_selection_without_every_valid_input(field, bad):
  set_kph = cruise_kph(85)
  base = f32(min(set_kph * CV.KPH_TO_MS, sst.PLANNER_CEILING))
  for source in (0, 3):  # cruise, speedLimitAssist
    assert target_line(invalid_plan(base, source, field, bad), True, True, set_kph, False) is None, source
  assert text(target_line(invalid_plan(base, 0, 'signConfirmed', False), True, True, set_kph, False)) == ('LIMIT 75', False)


# a held cap, or an inactive one main shows, is still named: those booleans are valid
@pytest.mark.parametrize('field, bad', [i for i in INVALID_INPUTS if i not in (('stale', True), ('active', False))] + EXTRA_INVALID,
                         ids=lambda v: 'absent' if v is NO_VALUE else str(v))
def test_a_cap_never_names_a_limit_without_every_valid_input(field, bad):
  # with any field invalid the line is main's, exactly: never a limit named, never a line main would not show
  for target_mph, source in ((75 * 1.08, 3), (84.5, 3), (75 * 1.08, 0)):
    target = f32(target_mph * MPH)
    sm = invalid_plan(target, source, field, bad)
    assert mains(target_line(sm, True, True, cruise_kph(85), False), MAIN.target_line(sm, True, True, cruise_kph(85), False)), target_mph
  valid = target_line(invalid_plan(f32(75 * 1.08 * MPH), 3, 'signConfirmed', False), True, True, cruise_kph(85), False)
  assert text(valid) == ('LIMIT 75 (81)', True)


# the PR adds a line only for a fresh, valid, active limit; everywhere else the line shows exactly when main's does

def fields_plan(target, source, set_target=None, **assist_fields):
  fields = {'effectiveTargetValid': True, 'vTarget': target if set_target is None else set_target, 'appliedLimit': f32(70 * MPH),
            'stale': False, 'active': True, 'signConfirmed': False, 'signConfirmedRaise': False} | assist_fields
  return SM({'longitudinalPlanSP': SimpleNamespace(finalLimiter=SimpleNamespace(baseTarget=target, baseSource=source),
                                                   speedLimit=SimpleNamespace(assist=SimpleNamespace(**fields)))})


def both(sm, set_kph):
  return target_line(sm, True, True, set_kph, False), MAIN.target_line(sm, True, True, set_kph, False)


@pytest.mark.parametrize('raised', [False, True])
def test_a_target_above_the_selection_is_yellow_only_for_a_reported_raise(raised):
  # MAX 80 (128.7 km/h, 79.97 mph) and a published 80.2 mph: main shows nothing; without a reported raise neither does the PR
  sm = fields_plan(80.2 * MPH, 0, appliedLimit=f32(75 * MPH), signConfirmed=raised, signConfirmedRaise=raised)
  line, main_line = both(sm, cruise_kph(80))
  assert main_line is None and text(line) == (('SIGN 75 (80)', True) if raised else None)
  # one main shows (82 under 80) keeps main's unnamed line unless the planner reports the raise
  line, main_line = both(fields_plan(82. * MPH, 0, appliedLimit=f32(75 * MPH), signConfirmed=raised, signConfirmedRaise=raised), cruise_kph(80))
  assert text(line) == (('SIGN 75 (82)', True) if raised else (main_line.text, True)) and (raised or line.limit is None)


@pytest.mark.parametrize('target', [136.8 * CV.KPH_TO_MS, f32(136.8 * CV.KPH_TO_MS), sst.PLANNER_CEILING, f32(sst.PLANNER_CEILING),
                                    (136.8 * CV.KPH_TO_MS + sst.PLANNER_CEILING) / 2], ids=['selection', 'selection-f32', 'ceiling',
                                                                                         'ceiling-f32', 'between'])
def test_a_target_at_the_stored_selection_or_the_ceiling_is_neutral(target):
  # 85 mph stored as 136.8 km/h (38.0 m/s) sits 0.0016 m/s above the planner's 85 mph ceiling: either one is not a cap
  line, main_line = both(fields_plan(target, 0, appliedLimit=f32(75 * MPH)), 136.8)
  assert main_line is None and text(line) == ('LIMIT 75', False)


def test_a_stale_cap_within_1_mph_stays_hidden_as_on_main():
  # a stale 70 mph limit holding 80.5 under 81 (130.4 km/h): main shows nothing, and so does the PR
  sm = fields_plan(f32(70 * 1.15 * MPH), 3, stale=True)
  assert both(sm, cruise_kph(81)) == (None, None)
  # the same held cap under 85, which main shows: named, with HELD
  line, main_line = both(sm, cruise_kph(85))
  assert (main_line.text, text(line)) == ('LIMIT 81 HELD', ('LIMIT 70 (81) HELD', True))
  # and a fresh one under 81 is the one addition: a cap, however small
  assert both(fields_plan(f32(70 * 1.15 * MPH), 3), cruise_kph(81))[1] is None
  assert text(both(fields_plan(f32(70 * 1.15 * MPH), 3), cruise_kph(81))[0]) == ('LIMIT 70 (81)', True)


@pytest.mark.parametrize('target', ['37.9', '38.0', b'38', 38, True], ids=['str', 'str-selection', 'bytes', 'int', 'bool'])
def test_a_base_target_that_is_not_a_float_adds_nothing(target):
  for set_kph in (cruise_kph(85), 136.8):  # at the selection, and the selection 85 mph
    sm = fields_plan(target, 0, set_target=f32(38.))
    line, main_line = both(sm, set_kph)
    assert mains(line, main_line), (target, set_kph)
  sm = fields_plan(target, 3, set_target=f32(38.))
  assert mains(*both(sm, cruise_kph(95)))  # main shows a line for a parseable string: the PR shows the same, unnamed


@pytest.mark.parametrize('source', [1, 2, 4, 'curveSpeed', 'sccMap'])
@pytest.mark.parametrize('target', [math.nan, math.inf, None, 'junk', -1.], ids=['nan', 'inf', 'none', 'junk', 'negative'])
def test_an_unreadable_curve_or_map_target_never_becomes_the_assists(source, target):
  # main falls through to the Assist's 81; that would label a curve or map cap as the limit's: the PR shows nothing
  sm = fields_plan(target, source, set_target=f32(75 * 1.08 * MPH), appliedLimit=f32(75 * MPH))
  line, main_line = both(sm, cruise_kph(85))
  assert line is None and main_line.text == 'LIMIT 81'


def test_missing_final_limiter_telemetry_keeps_mains_fallback():
  for plan_sp in (SimpleNamespace(speedLimit=SimpleNamespace(assist=assist())),
                  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist()), finalLimiter=SimpleNamespace(baseTarget=math.nan, baseSource=3)),
                  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist(active=True, signConfirmedRaise=False)), finalLimiter=None)):
    line, main_line = both(SM({'longitudinalPlanSP': plan_sp}), cruise_kph(56))
    assert mains(line, main_line) and line.text == 'LIMIT 29 HELD'


@pytest.mark.parametrize('field, bad', [('active', 'True'), ('active', 1), ('signConfirmed', 'False'), ('signConfirmed', 0),
                                        ('signConfirmedRaise', 'False'), ('stale', 'False'), ('effectiveTargetValid', 'True')],
                         ids=lambda v: repr(v))
def test_a_flag_that_is_not_a_bool_never_gets_the_new_format(field, bad):
  for target_mph, set_mph in ((75 * 1.08, 81), (75 * 1.08, 85), (85, 85), (75 * 1.15, 81)):  # near, far, at, above
    sm = fields_plan(f32(target_mph * MPH), 3 if target_mph * MPH < cruise_kph(set_mph) * CV.KPH_TO_MS else 0, appliedLimit=f32(75 * MPH),
                     **({'signConfirmed': True} | {field: bad}))
    line, main_line = both(sm, cruise_kph(set_mph))
    assert mains(line, main_line), (target_mph, set_mph, line, main_line)


def optional(rng, values):
  return values[int(rng.integers(len(values)))]


def fuzz_plan(rng, set_kph):
  selection = set_kph * CV.KPH_TO_MS
  near = [selection, selection - 0.0005, selection - 0.002, selection + 0.0005, selection + 0.002, selection - 0.3 * MPH,
          selection - 0.95 * MPH, selection - 1.2 * MPH, selection - 6 * MPH, selection + 6 * MPH, selection + 0.2 * MPH,
          selection + 0.6 * MPH, sst.PLANNER_CEILING, sst.PLANNER_CEILING + 0.0005, sst.PLANNER_CEILING - 0.0005]
  floats = near + [f32(v) for v in near]
  target = optional(rng, floats * 3 + [math.nan, math.inf, -1., 0., None, '37.9', 'junk', 30, True, NO_VALUE])
  limiter = {'baseTarget': target, 'baseSource': optional(rng, [0, 0, 3, 3, 1, 2, 4, 9, 'curveSpeed', 'cruise', 'junk', None, NO_VALUE])}
  booleans = [True, False, True, False, 1, 0, 'True', 'False', None, NO_VALUE]
  limits = [f32(70 * MPH), f32(75 * MPH), f32(40 * MPH)] * 4 + [0., math.nan, '33.5', 33, NO_VALUE]
  v_target = target if isinstance(target, float) and rng.integers(4) else optional(rng, floats + [math.nan, '38', 38, NO_VALUE])
  assist = {'effectiveTargetValid': optional(rng, [True] * 20 + booleans), 'vTarget': v_target, 'appliedLimit': optional(rng, limits),
            'stale': optional(rng, [False] * 12 + booleans), 'active': optional(rng, [True] * 12 + booleans),
            'signConfirmed': optional(rng, [False] * 12 + booleans), 'signConfirmedRaise': optional(rng, [False] * 12 + booleans)}
  def namespace(d):
    return SimpleNamespace(**{k: v for k, v in d.items() if v is not NO_VALUE})
  parts = {'finalLimiter': namespace(limiter), 'speedLimit': SimpleNamespace(assist=namespace(assist))}
  if not rng.integers(15):
    del parts['finalLimiter']
  return SM({'longitudinalPlanSP': SimpleNamespace(**parts)}), limiter, assist


def strict_facts(limiter, assist):
  """An independent statement of what makes a published Assist line valid."""
  def speed(v):
    return type(v) is float and math.isfinite(v) and 0. < v < 255. / 3.6
  flags = ('effectiveTargetValid', 'stale', 'active', 'signConfirmed', 'signConfirmedRaise')
  return (speed(limiter.get('baseTarget')) and speed(assist.get('vTarget')) and speed(assist.get('appliedLimit'))
          and all(type(assist.get(f)) is bool for f in flags) and assist['effectiveTargetValid'] is True)


def test_differential_the_pr_adds_lines_only_for_a_fresh_valid_active_limit():
  rng = np.random.default_rng(85)
  counts = {'same': 0, 'named': 0, 'added': 0, 'raise': 0, 'neutral': 0, 'suppressed': 0, 'none': 0}
  for i in range(12000):
    set_kph = optional(rng, [cruise_kph(45), cruise_kph(46), 74.0, cruise_kph(81), cruise_kph(85), 136.8, 100.])
    sm, limiter, assist = fuzz_plan(rng, set_kph)
    line, main_line = both(sm, set_kph)
    where = (i, set_kph, limiter, assist, line, main_line)
    fresh = strict_facts(limiter, assist) and assist['stale'] is False and assist['active'] is True
    source = sst._source_name(limiter.get('baseSource'))
    if line is None and main_line is None:
      counts['none'] += 1
    elif line is None:  # only main's fall-through from an unreadable curve or map target to the Assist's
      assert source in sst.CAP_SOURCES and not sst._valid_speed(sst._speed(limiter.get('baseTarget', math.nan))), where
      counts['suppressed'] += 1
    elif main_line is None:  # an addition: only a fresh, valid, active limit
      assert fresh and line.kind in ('LIMIT', 'SIGN') and line.limit is not None, where
      counts['neutral' if not line.applies else 'raise' if limiter['baseTarget'] > set_kph * CV.KPH_TO_MS else 'added'] += 1
    elif line.limit is None:
      assert mains(line, main_line), where
      counts['same'] += 1
    else:  # main's line, named by its limit: only with every field valid, the same kind, target and HELD
      assert strict_facts(limiter, assist) and line.applies, where
      assert (line.kind, line.value, line.held) == (main_line.kind, main_line.value, main_line.held), where
      counts['named'] += 1
    if line is not None and line.limit is not None:
      assert line.limit == speed_value(assist['appliedLimit'], False) and line.value == speed_value(limiter['baseTarget'], False), where
      target, selection = limiter['baseTarget'], set_kph * CV.KPH_TO_MS
      caps = target < min(selection, sst.PLANNER_CEILING) - 0.001
      raises = assist['signConfirmedRaise'] is True and target > selection
      at_selection = abs(target - selection) <= 0.001 or (abs(target - sst.PLANNER_CEILING) <= 0.001 and selection >= sst.PLANNER_CEILING - 0.001)
      if line.applies:  # yellow: a real cap below the selection, or a confirmed raise the planner reports above it
        assert caps or raises, where
        assert target <= selection or raises, where  # never yellow above the selection without a confirmed raise
      else:  # neutral: the selection (or the ceiling at or below it), not a cap
        assert at_selection and not caps and main_line is None, where
  assert min(counts.values()) > 10, counts

def test_the_hud_shows_a_limit_that_is_not_lowering_and_keeps_the_box_up():
  clock = Clock()
  at_max = assist_frame(75, 1.15, cruise_kph(85)).services['longitudinalPlanSP']
  hud = sp_hud(planner_sm(at_max), clock, set_kph=cruise_kph(85))
  hud._update_state()
  assert text(hud.set_speed_target) == ('LIMIT 75', False)
  assert hud._set_speed_held_time == clock.now  # the box stays up with it
  hud.ui_state.sm = planner_sm(assist_frame(75, 1.08, cruise_kph(85)).services['longitudinalPlanSP'])
  hud._update_state()
  assert text(hud.set_speed_target) == ('LIMIT 75 (81)', True)


def test_the_planner_ceiling_is_the_planners():
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import target_ceiling
  assert sst.PLANNER_CEILING == target_ceiling()


def test_a_selection_above_the_planner_ceiling_is_aimed_for_at_the_ceiling():
  # 85 mph stored as 136.8 km/h (85.004 mph): the planner aims for its 85 mph ceiling, not a cap by the 75 limit
  ceiling = f32(sst.PLANNER_CEILING)
  frame = plan(ceiling, 'speedLimitAssist', assist_target=ceiling, limit=f32(75 * MPH), active=True)
  assert text(target_line(frame, True, True, 136.8, False)) == ('LIMIT 75', False)
  # a cap a hair below the ceiling is still a cap
  below = f32(sst.PLANNER_CEILING - 0.01)
  frame = plan(below, 'speedLimitAssist', assist_target=below, limit=f32(75 * MPH), active=True)
  assert text(target_line(frame, True, True, 136.8, False)) == ('LIMIT 75 (85)', True)


def test_the_hud_reads_no_offset():
  # the line comes from the published plan alone: the SP renderer reads no offset or profile setting for it
  source = (ROOT / MICI_SP).read_text() + (ROOT / 'openpilot/selfdrive/ui/sunnypilot/onroad/set_speed_target.py').read_text()
  for name in ('SpeedLimitOffsetType', 'SpeedLimitValueOffset', 'RivPilotPersonalitySpeedOffset', 'SPEED_OFFSET_PERCENT', 'personality'):
    assert name not in source, name


# the renderer's two draw paths, run from its source over a recording raylib stand-in

# generous estimates for the brackets, from Inter SemiBold's advance widths (0.393 em) on the table's own scale
INTER_SEMIBOLD_LINE = INTER_SEMIBOLD | {'(': 0.33, ')': 0.33}
Color = namedtuple('Color', 'r g b a')


class Raylib:
  def __init__(self):
    self.calls = []

  Color = staticmethod(Color)
  Font = object

  @staticmethod
  def Rectangle(x, y, w, h):
    return SimpleNamespace(x=x, y=y, width=w, height=h)

  @staticmethod
  def Vector2(x, y):
    return SimpleNamespace(x=x, y=y)

  def draw_rectangle_rounded(self, rect, roundness, segments, color):
    self.calls.append(('pill', rect, color))

  def draw_text_ex(self, font, text, pos, size, spacing, color):
    self.calls.append(('text', text, pos, size, color))


def renderer(target, rl):
  """The mici renderer's constants and its draw methods, from its source, over the stand-in."""
  tree = ast.parse((ROOT / MICI).read_text())
  wanted = [n for n in tree.body if (isinstance(n, ast.Assign) and all(isinstance(t, ast.Name) and t.id.isupper() for t in n.targets)
                                     and n.targets[0].id != 'COLORS')
            or (isinstance(n, ast.ClassDef) and n.name == 'FontSizes')]
  measure = inter(INTER_SEMIBOLD_LINE)
  namespace = {'rl': rl, 'dataclass': dataclass, 'fit_text': fit_text, 'Box': Box, 'compact_boxes': compact_boxes, 'TargetLine': TargetLine,
               'torque_bar_envelope': torque_bar_envelope, 'tr': lambda t: t,
               'measure_text_cached': lambda font, t, size: SimpleNamespace(x=measure(t, size), y=size)}
  exec(compile(ast.Module(body=wanted, type_ignores=[]), MICI, 'exec'), namespace)
  hud = SimpleNamespace(set_speed_target=target, _font_semi_bold='semibold', _font_display='display', set_speed_label=None,
                        _set_speed_text_and_colors=lambda alpha: ('85', Color(255, 255, 255, 230), Color(255, 255, 255, 230)))
  for name in ('_draw_target', '_draw_set_speed_compact', '_target_color', '_fit'):
    function = method(MICI, 'HudRenderer', name, namespace)
    setattr(hud, name, function if isinstance(function, staticmethod) else (lambda f: lambda *a: f(hud, *a))(function))
  return hud, namespace


YELLOW, NEUTRAL = Color(255, 214, 10, 255), Color(255, 255, 255, 178)
LINES = [
  (TargetLine('LIMIT', 85, False, 75, applies=False), 'LIMIT 75', NEUTRAL),
  (TargetLine('LIMIT', 81, False, 75), 'LIMIT 75 (81)', YELLOW),
  (TargetLine('LIMIT', 75, False, 75), 'LIMIT 75', YELLOW),
  (TargetLine('LIMIT', 130, True, 121), 'LIMIT 121 (130) HELD', YELLOW),  # the longest metric line
  (TargetLine('SIGN', 46, False, 40), 'SIGN 40 (46)', YELLOW),
  (TargetLine('TARGET', 81), 'TARGET 81', YELLOW),
]


@pytest.mark.parametrize('line, drawn_text, color', LINES, ids=lambda v: v if isinstance(v, str) else None)
def test_the_full_size_line_draws_its_text_and_colour_clear_of_the_camera_sign(line, drawn_text, color):
  rl = Raylib()
  hud, ns = renderer(line, rl)
  hud._draw_target(17, 150, 1.)
  (_, pill, pill_color), (_, drawn, pos, size, text_color) = rl.calls
  assert line.text == drawn == drawn_text and text_color == color and pill_color == Color(0, 0, 0, 170)
  assert pill.x == 17 and pill.x + pill.width <= 17 + ns['TARGET_MAX_WIDTH'] < 205
  assert 'draw_camera_limit' not in (ROOT / MICI_SP).read_text()  # the camera chip is gone: the sign is in the top right
  assert size >= ns['TARGET_MIN_FONT'] and inter(INTER_SEMIBOLD_LINE)(drawn, size) <= pill.width - 2 * ns['TARGET_PAD_X'] + 1e-9
  rl.calls.clear()
  hud._draw_target(17, 150, 0.5)  # fading with the box
  assert rl.calls[1][4].a == int(color.a * 0.5)


@pytest.mark.parametrize('line, drawn_text, color', LINES, ids=lambda v: v if isinstance(v, str) else None)
def test_the_compact_line_draws_kind_over_limit_and_target(line, drawn_text, color):
  rl = Raylib()
  hud, _ = renderer(line, rl)
  rect = SimpleNamespace(x=MICI_VIEW.x, y=MICI_VIEW.y, width=MICI_VIEW.w, height=MICI_VIEW.h)
  hud._draw_set_speed_compact(rect, 1.)
  _, below = compact_boxes(MICI_VIEW, torque_bar_envelope(MICI_VIEW))
  texts = [c for c in rl.calls if c[0] == 'text']
  pills = [c for c in rl.calls if c[0] == 'pill']
  head, number = line.compact_lines
  assert [t[1] for t in texts] == ['85', head, number]
  assert (head, number) == (('LIMIT HELD', '121 (130)') if line.held else (line.kind, line.value_text))
  assert all(t[4] == color for t in texts[1:])
  assert len(pills) == 1 and (pills[0][1].x, pills[0][1].y, pills[0][1].width, pills[0][1].height) == (below.x, below.y, below.w, below.h)
  for _, drawn, pos, size, _ in texts[1:]:  # whole, never cut short, and inside the column
    assert '.' not in drawn and below.x <= pos.x and pos.x + inter(INTER_SEMIBOLD_LINE)(drawn, size) <= below.right
