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
from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import (Box, OffsetSettings, OffsetTracker, SelectionTracker, SetSpeedFade,
                                                                       SetSpeedLayout, TargetLine, compact_boxes, fit_text, long_control_active,
                                                                       set_speed_layout, set_speed_value, speed_offset, speed_value, target_line,
                                                                       torque_bar_envelope)
from openpilot.selfdrive.ui.sunnypilot.onroad.sla_target import sla_target_display
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import OffsetType

from . import host_env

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
  # the drive that started this: a held 25 mph limit +15% capped at 29 while the driver had 56 selected
  return plan(29 * MPH, 'speedLimitAssist', assist_target=29 * MPH, limit=25 * MPH, stale=True)


# SET vs TARGET

def test_no_second_line_when_the_planner_aims_for_the_selection():
  assert line(plan(cruise_kph(56) * CV.KPH_TO_MS)) is None


def test_a_held_stale_limit_is_the_target_not_the_set_speed():
  assert line(held_cap()) == TargetLine('LIMIT', 29, held=True)
  assert line(held_cap()).text == 'LIMIT 29 HELD'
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
  assert line(plan(40 * MPH, 'speedLimitAssist', assist_target=40 * MPH, limit=35 * MPH)).text == 'LIMIT 40'
  # the Assist ceiling folded into the cruise target leaves the source as cruise
  assert line(plan(40 * MPH, 'cruise', assist_target=40 * MPH, limit=35 * MPH)).text == 'LIMIT 40'


def test_a_sign_confirmed_raise_above_the_selection():
  sm = plan(52 * MPH, 'cruise', assist_target=52 * MPH, limit=45 * MPH, sign=True, raised=True)
  assert line(sm, set_mph=45).text == 'SIGN 52'


def test_a_stale_confirmation_is_a_held_limit_not_a_sign():
  sm = plan(52 * MPH, 'speedLimitAssist', assist_target=52 * MPH, limit=45 * MPH, sign=True, stale=True)
  assert line(sm, set_mph=60).text == 'LIMIT 52 HELD'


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
  assert line(plan(None, assist_target=29 * MPH, limit=25 * MPH, stale=True)).text == 'LIMIT 29 HELD'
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
  assert line(SM({'longitudinalPlanSP': plan_sp})).text == 'LIMIT 29 HELD'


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
  assert line(held_cap(), metric=True).text == 'LIMIT 47 HELD'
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
  assert line(frame, long_active=long_control_active(controls(), True, True, True)).text == 'LIMIT 29 HELD'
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


def owner_params(**values):
  """The owner's offset settings: 15% with the profile offset off unless changed."""
  return host_env.MemoryParams({'SpeedLimitOffsetType': int(OffsetType.percentage), 'SpeedLimitValueOffset': 15,
                                'RivPilotPersonalitySpeedOffset': False} | values)


def sp_hud(sm, clock, set_kph=None, params=None):
  """The renderer's state and its production SP methods, bound to it."""
  model = model_functions()
  class Base:
    def _update_state(self):
      pass
  namespace = {'rl': rl_stub(clock), 'target_line': target_line, 'long_control_active': long_control_active,
               'sla_target_display': sla_target_display, 'lateral_mode': SimpleNamespace(update=lambda: None, wheel_tint=None),
               'MODEL_OFF_COLOR': 'off', 'REFUSED_COLOR': 'red', 'REFUSED_LABEL': 'NO MAP', 'MODEL_ACTIVE_COLOR': 'amber',
               'UNKNOWN_MAP_LABEL': 'MAP ?', 'SWITCH_AFTER_SHOWN_S': 0.5, 'MAX_SHOWING_ALPHA': 0.5, 'MAX_TAP_WIDTH': 162,
               'MAX_TAP_HEIGHT': 150, 'super': lambda: Base(), 'MousePos': tuple, 'OffsetSettings': OffsetSettings,
               'speed_offset': speed_offset, 'OFFSET_PARAMS_PERIOD': 1., 'OffsetTracker': OffsetTracker,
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
                        _set_speed_layout=SetSpeedLayout.FULL, _status=SimpleNamespace(weight=lambda _s: 0.),
                        _draw_set_speed_compact=lambda rect, alpha: None, _params=owner_params() if params is None else params,
                        _offset_settings=None, _offset_read_time=float('-inf'), _offset_tracker=OffsetTracker())
  for name in ('_update_state', '_handle_mouse_press', '_handle_mouse_release', '_max_showing', '_max_tap_rect', '_max_tap_ctx'):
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
  # exactly the held 25 mph limit +15%, as the planner publishes it
  SimpleNamespace(speedLimit=SimpleNamespace(assist=assist(vTarget=25 * 1.15 * MPH)), finalLimiter=SimpleNamespace(baseTarget=25 * 1.15 * MPH,
                                                                                                                  baseSource=3)),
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
  assert hud.set_speed_target.text == 'LIMIT 25 +15% HELD'


# C2: the first carState frame with ACC off hides the target

def test_an_acc_off_car_state_hides_the_target_before_the_controls_catch_up():
  frame = plan(25 * 1.15 * MPH, 'speedLimitAssist', assist_target=25 * 1.15 * MPH, limit=25 * MPH, stale=True).services['longitudinalPlanSP']
  hud = sp_hud(planner_sm(frame), Clock())
  hud._update_state()
  assert hud.set_speed_target.text == 'LIMIT 25 +15% HELD'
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


# the LIMIT line names the qualified limit and the offset in effect, in every driving profile

Personality = log.LongitudinalPersonality
PROFILE_PERCENT = {'aggressive': 15, 'standard': 8, 'relaxed': 0}


def f32(v):
  return float(np.float32(v))


def profile(name, on=True, offset_type=OffsetType.percentage, value=15):
  """The offset the HUD derives from the settings and the live selfdriveState.personality."""
  return speed_offset(OffsetSettings(int(offset_type), value, on), getattr(Personality, name))


def assist_frame(limit, offset_target, set_kph, active=True, **kw):
  """What the planner publishes for a qualified limit (m/s, float32 as the map sends it) and the offset target it applied:
  its target is that offset target capped by the selection, both float32 on the wire."""
  target = min(offset_target, set_kph * CV.KPH_TO_MS)
  source = 'speedLimitAssist' if offset_target < set_kph * CV.KPH_TO_MS else 'cruise'
  return plan(target, source, assist_target=target, limit=limit, active=active, **kw)


def applied(limit_mph, name):
  """A limit in mph and the offset target the planner applies for it under the profile."""
  limit = f32(limit_mph * MPH)
  return limit, profile(name).target(limit, False)


def limit_line(limit_mph, name, set_mph, shown=None, settled=True, **kw):
  """The line for a limit in mph when the planner has applied `name`'s offset and the HUD reads `shown`'s (default the same)."""
  limit, offset_target = applied(limit_mph, name)
  frame = assist_frame(limit, offset_target, cruise_kph(set_mph), **kw)
  return target_line(frame, True, True, cruise_kph(set_mph), False, True, profile(shown or name), settled)


def text(result):
  return None if result is None else (result.text, result.applies)


@pytest.mark.parametrize('name, expected', [
  ('aggressive', ('LIMIT 75 +15%', False)),  # 86 is above the 85 selection: the line no longer vanishes, and it is not yellow
  ('standard', ('LIMIT 75 +8%', True)),  # 81 caps the 85 selection; the number is the posted limit, not 81
  ('relaxed', ('LIMIT 75', True)),  # no offset: just the limit
], ids=['aggressive', 'standard', 'relaxed'])
def test_every_profile_shows_the_limit_and_its_offset(name, expected):
  assert text(limit_line(75, name, 85)) == expected


@pytest.mark.parametrize('limit_mph, name, set_mph, applies', [
  (70, 'aggressive', 85, True),  # 80.5: well below the selection
  (70, 'aggressive', 81, True),  # 80.5: half a mph below is still a cap, and yellow
  (60, 'standard', 65, True),  # 64.8: a fifth of a mph below
  (50, 'standard', 55, True),  # 54
  (75, 'relaxed', 76, True),  # 75
  (75, 'standard', 81, True),  # 81.0 under a stored 81.03 (130.4 km/h): a real cap, however small
  (75, 'standard', 82, True),
  (60, 'aggressive', 69, False),  # 69: equal
  (50, 'standard', 54, False),  # 54: equal
  (75, 'relaxed', 75, False),  # 75: equal
  (75, 'aggressive', 85, False),  # 86.25: above, capped by the selection
], ids=lambda v: str(v))
def test_yellow_whenever_the_limit_lowers_the_speed_neutral_only_at_the_selection(limit_mph, name, set_mph, applies):
  result = limit_line(limit_mph, name, set_mph)
  assert result.kind == 'LIMIT' and result.limit == limit_mph and result.applies is applies
  assert result.offset == (f"+{PROFILE_PERCENT[name]}%" if PROFILE_PERCENT[name] else "")


def test_the_line_shows_whatever_the_profile_at_any_selection():
  for name in PROFILE_PERCENT:
    for set_mph in range(30, 86):
      result = limit_line(45, name, set_mph)
      _, offset_target = applied(45, name)
      assert result is not None and result.limit == 45, (name, set_mph)
      assert result.applies == (offset_target < cruise_kph(set_mph) * CV.KPH_TO_MS - sst.AT_SELECTION), (name, set_mph)


def test_a_sign_confirmed_limit_names_the_limit_and_offset():
  limit, offset_target = applied(45, 'aggressive')
  sm = plan(offset_target, 'cruise', assist_target=offset_target, limit=limit, sign=True, raised=True, active=True)
  assert text(target_line(sm, True, True, cruise_kph(45), False, True, profile('aggressive'))) == ('SIGN 45 +15%', True)  # the raise applies
  at_selection = assist_frame(limit, offset_target, cruise_kph(51), sign=True)
  assert text(target_line(at_selection, True, True, cruise_kph(51), False, True, profile('aggressive'))) == ('SIGN 45 +15%', False)


@pytest.mark.parametrize('source, kind', [('curveSpeed', 'CURVE'), ('sccVision', 'CURVE'), ('sccMap', 'MAP')])
def test_a_curve_or_map_cap_is_never_a_limit(source, kind):
  # the source is classified first: a curve or map cap within 1 mph of the selection shows nothing, never a neutral limit
  limit = f32(75 * MPH)
  for target_mph, expected in [(84.5, None), (cruise_kph(85) * CV.KPH_TO_MS / MPH, None), (70., (f'{kind} 70', True))]:
    frame = plan(target_mph * MPH, source, assist_target=cruise_kph(85) * CV.KPH_TO_MS, limit=limit, active=True)
    assert text(target_line(frame, True, True, cruise_kph(85), False, True, profile('aggressive'))) == expected, target_mph


# the offset in effect: the profile's while the toggle is on with a percentage offset, else the configured one

@pytest.mark.parametrize('settings, personality, shown', [
  (OffsetSettings(int(OffsetType.percentage), 15, True), 'aggressive', '+15%'),
  (OffsetSettings(int(OffsetType.percentage), 15, True), 'standard', '+8%'),
  (OffsetSettings(int(OffsetType.percentage), 15, True), 'relaxed', ''),
  (OffsetSettings(int(OffsetType.percentage), 10, False), 'relaxed', '+10%'),  # toggle off: the configured offset
  (OffsetSettings(int(OffsetType.percentage), -10, False), 'aggressive', '-10%'),
  (OffsetSettings(int(OffsetType.fixed), 5, True), 'relaxed', '+5'),  # a fixed offset ignores the toggle
  (OffsetSettings(int(OffsetType.fixed), -3, False), 'standard', '-3'),
  (OffsetSettings(int(OffsetType.off), 15, True), 'aggressive', ''),
], ids=['aggr', 'std', 'relaxed', 'toggle-off', 'negative', 'fixed', 'fixed-negative', 'off'])
def test_the_offset_in_effect(settings, personality, shown):
  assert speed_offset(settings, getattr(Personality, personality)).text == shown


@pytest.mark.parametrize('settings, shown', [
  (OffsetSettings(int(OffsetType.percentage), 10, False), 'LIMIT 60 +10%'),
  (OffsetSettings(int(OffsetType.fixed), 5, True), 'LIMIT 60 +5'),
  (OffsetSettings(int(OffsetType.off), 15, True), 'LIMIT 60'),
])
def test_offset_types_on_the_line(settings, shown):
  offset = speed_offset(settings, Personality.aggressive)
  limit = f32(60 * MPH)
  frame = assist_frame(limit, offset.target(limit, False), cruise_kph(85))
  assert target_line(frame, True, True, cruise_kph(85), False, True, offset).text == shown


def resolver_target(offset_type, value, toggle, personality, metric, limit):
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver
  resolver = SpeedLimitResolver.__new__(SpeedLimitResolver)
  resolver.offset_type, resolver.offset_value, resolver.personality_offset = offset_type, value, toggle
  resolver.personality, resolver.is_metric = personality, metric
  return resolver._offset_target(limit)


def test_the_offset_target_matches_the_resolver():
  # the HUD's own limit plus offset is the resolver's, bit for bit, for every type, profile, value, unit and a sweep of limits
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import effective_offset_value
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import LIMIT_MIN_SPEED
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import HOLD
  from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD
  assert (sst.LIMIT_MIN_SPEED, sst.LIMIT_HOLD, sst.PARAMS_UPDATE_PERIOD) == (LIMIT_MIN_SPEED, HOLD, PARAMS_UPDATE_PERIOD)
  for offset_type in (0, 1, 2):
    for toggle in (False, True):
      for personality in (0, 1, 2, 7):
        for value in (-30, -8, 0, 5, 15, 30):
          for metric in (False, True):
            offset = speed_offset(OffsetSettings(offset_type, value, toggle), personality)
            if offset_type == OffsetType.percentage:
              assert offset.value == effective_offset_value(offset_type, value, toggle, personality)
            for limit in (5., 8.33, 12., 20.1, 33.5, 37.):
              assert offset.target(limit, metric) == resolver_target(offset_type, value, toggle, personality, metric, limit)


def test_a_displayed_offset_always_reproduces_the_applied_targets_speed():
  # property: over limits, offsets and units, the planner applies one offset and the HUD may read any other. A line that
  # names an offset always reproduces the published target's displayed speed; the applied one is always named.
  rng = np.random.default_rng(85)
  checked = named_other = 0
  for _ in range(3000):
    metric = bool(rng.integers(2))
    unit = CV.KPH_TO_MS if metric else MPH
    limit = f32(int(rng.integers(10, 130 if metric else 80)) * unit)
    applied_type, applied_value = int(rng.integers(1, 3)), int(rng.integers(-30, 31))
    shown_type = applied_type if rng.integers(4) else int(rng.integers(0, 3))
    shown_value = applied_value + int(rng.choice([-2, -1, 0, 0, 0, 1, 2]))
    target = f32(resolver_target(applied_type, applied_value, False, 0, metric, limit))
    set_kph = 250.
    frame = assist_frame(limit, target, set_kph)
    for shown_offset, is_applied in ((speed_offset(OffsetSettings(applied_type, applied_value, False), 0), True),
                                     (speed_offset(OffsetSettings(shown_type, max(-30, min(30, shown_value)), False), 0), False)):
      result = target_line(frame, True, True, set_kph, metric, True, shown_offset)
      assert result is not None and result.applies
      if is_applied and not shown_offset.floored(limit, metric):  # the floor, not the offset, sets a floored target
        assert result.kind == 'LIMIT' and result.offset == shown_offset.text, (limit, applied_type, applied_value, metric)
      if result.kind == 'LIMIT':
        shown_target = f32(shown_offset.target(limit, metric))  # as it would be published
        assert speed_value(shown_target, metric) == speed_value(target, metric) == result.value
        named_other += not is_applied and shown_target != target
      else:
        assert result.kind == 'TARGET' and result.value == speed_value(target, metric)
      checked += 1
  assert checked == 6000 and named_other == 0  # a different offset never passes as the applied one


@pytest.mark.parametrize('limit_kph, applied_offset, shown_offset', [
  (30, (2, -8), (0, 0)),  # floored at 8.33 m/s: not the 30 km/h (8.333) limit with no offset
  (30, (2, 0), (2, -1)),  # 30 km/h with none is not -1% floored to 8.33
  (40, (2, -26), (2, -25)),  # both floored: the offset did not set the target
  (53, (1, -23), (1, -25)),
], ids=lambda v: str(v))
def test_the_resolvers_floor_is_never_an_offset(limit_kph, applied_offset, shown_offset):
  limit = f32(limit_kph * CV.KPH_TO_MS)
  target = f32(resolver_target(*applied_offset, False, 0, True, limit))
  frame = assist_frame(limit, target, 120.)
  for offset_type, value in (applied_offset, shown_offset):
    offset = speed_offset(OffsetSettings(offset_type, value, False), 0)
    result = target_line(frame, True, True, 120., True, True, offset)
    named = f'LIMIT {limit_kph} {offset.text}'.strip()
    expected = f'TARGET {speed_value(target, True)}' if offset.floored(limit, True) or (offset_type, value) != applied_offset else named
    assert result.text == expected, (offset_type, value)


def test_a_close_offset_is_not_the_applied_one():
  # applied +8% on a 43 mph limit is 46.44 mph; +9% would be 46.87 (a different speed on screen): never LIMIT 43 +9%
  limit = f32(43 * MPH)
  frame = assist_frame(limit, profile('standard').target(limit, False), cruise_kph(85))
  nine = speed_offset(OffsetSettings(int(OffsetType.percentage), 9, False), Personality.standard)
  assert text(target_line(frame, True, True, cruise_kph(85), False, True, nine)) == ('TARGET 46', True)
  assert text(target_line(frame, True, True, cruise_kph(85), False, True, profile('standard'))) == ('LIMIT 43 +8%', True)


@pytest.mark.parametrize('values, settings', [
  ({'SpeedLimitOffsetType': 2, 'SpeedLimitValueOffset': 15, 'RivPilotPersonalitySpeedOffset': True}, OffsetSettings(2, 15, True)),
  ({'SpeedLimitOffsetType': 9, 'SpeedLimitValueOffset': 200, 'RivPilotPersonalitySpeedOffset': False}, OffsetSettings(2, 30, False)),
  ({'SpeedLimitOffsetType': '1', 'SpeedLimitValueOffset': '-5', 'RivPilotPersonalitySpeedOffset': False}, OffsetSettings(1, -5, False)),
  ({}, None),  # nothing stored, or a store that failed open: unknown, never the defaults
  ({'SpeedLimitOffsetType': 2, 'SpeedLimitValueOffset': 15}, None),
  ({'SpeedLimitOffsetType': '', 'SpeedLimitValueOffset': 15, 'RivPilotPersonalitySpeedOffset': True}, None),
  ({'SpeedLimitOffsetType': 2, 'SpeedLimitValueOffset': 'junk', 'RivPilotPersonalitySpeedOffset': True}, None),
  ({'SpeedLimitOffsetType': 2, 'SpeedLimitValueOffset': 15, 'RivPilotPersonalitySpeedOffset': 'junk'}, None),
  ({'SpeedLimitOffsetType': True, 'SpeedLimitValueOffset': 15, 'RivPilotPersonalitySpeedOffset': True}, None),
], ids=['owner', 'out-of-range', 'strings', 'empty', 'toggle-missing', 'empty-type', 'junk-value', 'junk-toggle', 'bool-type'])
def test_offset_settings_read(values, settings):
  assert OffsetSettings.read(host_env.MemoryParams(values)) == settings


def test_an_unknown_offset_shows_the_target_as_before():
  assert speed_offset(OffsetSettings(int(OffsetType.percentage), 15, True), None) is None
  assert speed_offset(OffsetSettings(int(OffsetType.percentage), 15, True), 'junk') is None
  assert speed_offset(OffsetSettings(int(OffsetType.percentage), 15, True), 7).text == ''  # an unknown profile authorizes none
  limit, offset_target = applied(75, 'standard')
  assert text(target_line(assist_frame(limit, offset_target, cruise_kph(85)), True, True, cruise_kph(85), False, True, None)) == ('LIMIT 81', True)
  limit, offset_target = applied(75, 'aggressive')
  assert target_line(assist_frame(limit, offset_target, cruise_kph(85)), True, True, cruise_kph(85), False, True, None) is None


# units

@pytest.mark.parametrize('limit_kph, name, set_kph, expected', [
  (100, 'standard', 120, ('LIMIT 100 +8%', True)),
  (100, 'aggressive', 110, ('LIMIT 100 +15%', False)),  # 115 above the selection
  (80, 'relaxed', 100, ('LIMIT 80', True)),
  (75 * CV.MPH_TO_KPH, 'standard', 140, ('LIMIT 121 +8%', True)),  # a limit posted in mph reads in km/h, rounded
  (89.6, 'aggressive', 100, ('LIMIT 90 +15%', False)),  # 103: above
  (89.4, 'standard', 100, ('LIMIT 89 +8%', True)),  # 96.6
], ids=['std', 'aggr-above', 'relaxed', 'mph-sign', 'round-up', 'round-down'])
def test_metric_names_the_limit_in_kmh(limit_kph, name, set_kph, expected):
  limit = f32(limit_kph * CV.KPH_TO_MS)
  frame = assist_frame(limit, profile(name).target(limit, True), set_kph)
  assert text(target_line(frame, True, True, set_kph, True, True, profile(name))) == expected


def test_a_fixed_offset_is_in_the_huds_units():
  offset = speed_offset(OffsetSettings(int(OffsetType.fixed), 5, False), Personality.standard)
  limit = f32(100 * CV.KPH_TO_MS)
  frame = assist_frame(limit, offset.target(limit, True), 120.)
  assert target_line(frame, True, True, 120., True, True, offset).text == 'LIMIT 100 +5'
  # the same frame read as mph would claim 5 mph: that is not the target, so the line reads the target instead
  assert target_line(frame, True, True, 120., False, True, offset).text == 'TARGET 65'


# a profile change: the planner applies the new offset only after its qualification hold

def test_the_offset_tracker():
  tracker = OffsetTracker()
  owner = OffsetSettings(int(OffsetType.percentage), 15, True)
  assert tracker.settled(0)
  tracker.update(owner, profile('aggressive'), 10 * 10**9)  # the first offset seen is the planner's already
  assert tracker.settled(0)
  tracker.update(owner, profile('standard'), 20 * 10**9)  # a distance-button press
  assert not tracker.settled(20 * 10**9 + sst.PROFILE_SETTLE_NS - 1) and tracker.settled(20 * 10**9 + sst.PROFILE_SETTLE_NS)
  tracker.update(owner, None, 21 * 10**9)  # an unknown offset changes nothing
  tracker.update(None, None, 21 * 10**9)
  assert tracker.settled(20 * 10**9 + sst.PROFILE_SETTLE_NS)
  tracker.update(owner, profile('relaxed'), 21 * 10**9)  # pressed again: the hold restarts
  assert not tracker.settled(20 * 10**9 + sst.PROFILE_SETTLE_NS)
  off = OffsetSettings(int(OffsetType.percentage), 15, False)
  tracker.update(off, speed_offset(off, Personality.relaxed), 30 * 10**9)  # a settings change waits for the planner's params poll
  assert not tracker.settled(30 * 10**9 + sst.SETTINGS_SETTLE_NS - 1) and tracker.settled(30 * 10**9 + sst.SETTINGS_SETTLE_NS)
  tracker.update(OffsetSettings(2, 15, True), profile('aggressive'), 40 * 10**9)  # toggle back on in Aggressive: still +15%
  assert tracker.settled(40 * 10**9)
  tracker.update(OffsetSettings(2, 10, True), profile('standard'), 50 * 10**9)  # a settings change that changes the offset
  assert not tracker.settled(50 * 10**9 + sst.SETTINGS_SETTLE_NS - 1) and tracker.settled(50 * 10**9 + sst.SETTINGS_SETTLE_NS)


@pytest.mark.parametrize('limit_mph, start, end, during, after', [
  # the planner still at 85 under the old +15%: +8% would cap at 81, so nothing until it does, then yellow
  (75, 'aggressive', 'standard', None, ('LIMIT 75 +8%', True)),
  # still capping at 81 under the old +8%: that cap is the target; then the new offset at the selection, once settled
  (75, 'standard', 'aggressive', ('TARGET 81', True), ('LIMIT 75 +15%', False)),
  (75, 'relaxed', 'aggressive', ('TARGET 75', True), ('LIMIT 75 +15%', False)),
  (75, 'standard', 'relaxed', ('TARGET 81', True), ('LIMIT 75', True)),
  # both offsets put the target above the selection: which one applies is invisible, so nothing until the new one settles
  (80, 'aggressive', 'standard', None, ('LIMIT 80 +8%', False)),
  (80, 'standard', 'aggressive', None, ('LIMIT 80 +15%', False)),
], ids=lambda v: str(v))
def test_a_profile_switch_while_the_new_offset_qualifies(limit_mph, start, end, during, after):
  set_kph = cruise_kph(85)
  for applied_name, offset_settled, expected in ((start, False, during), (end, False, None if after[1] is False else after),
                                                 (end, True, after)):
    limit, offset_target = applied(limit_mph, applied_name)
    frame = assist_frame(limit, offset_target, set_kph)
    assert text(target_line(frame, True, True, set_kph, False, True, profile(end), offset_settled)) == expected, applied_name


def test_a_target_held_below_a_new_limit_is_the_target():
  # a camera limit only tightens: a 55 cap stays while a 75 limit is applied, so the line must not read LIMIT 75 +8%
  limit, held = f32(75 * MPH), f32(55 * 1.08 * MPH)
  frame = plan(held, 'speedLimitAssist', assist_target=held, limit=limit, active=True)
  assert target_line(frame, True, True, cruise_kph(85), False, True, profile('standard')).text == 'TARGET 59'


# stale, missing or invalid: nothing new

def test_a_stale_limit_that_caps_is_held_and_one_that_does_not_shows_nothing():
  assert text(limit_line(75, 'standard', 85, stale=True)) == ('LIMIT 75 +8% HELD', True)
  assert limit_line(75, 'aggressive', 85, stale=True) is None  # not lowering and not fresh: nothing, as before


@pytest.mark.parametrize('kwargs', [{'received': False}, {'long_active': False}, {'settled': False}, {'set_kph': 255.}, {'set_kph': 0.}],
                         ids=['not-received', 'long-inactive', 'unsettled', 'cruise-unset', 'cruise-zero'])
def test_a_limit_that_does_not_lower_the_speed_has_the_same_gating(kwargs):
  limit, offset_target = applied(75, 'aggressive')
  frame = assist_frame(limit, offset_target, cruise_kph(85))
  args = {'received': True, 'long_active': True, 'settled': True, 'set_kph': cruise_kph(85)} | kwargs
  assert target_line(frame, args['received'], args['long_active'], args['set_kph'], False, args['settled'], profile('aggressive')) is None


NO_VALUE = object()
INVALID_INPUTS = [
  ('vTarget', NO_VALUE), ('vTarget', math.nan), ('vTarget', math.inf), ('vTarget', 0.), ('vTarget', -5.), ('vTarget', 255. / 3.6),
  ('vTarget', 'junk'), ('vTarget', None),
  ('appliedLimit', NO_VALUE), ('appliedLimit', 0.), ('appliedLimit', math.nan), ('appliedLimit', math.inf), ('appliedLimit', -5.),
  ('appliedLimit', 255. / 3.6), ('appliedLimit', 'junk'),
  ('effectiveTargetValid', NO_VALUE), ('effectiveTargetValid', False), ('effectiveTargetValid', 1),
  ('stale', NO_VALUE), ('stale', True), ('stale', 0), ('stale', None),
  ('active', NO_VALUE), ('active', False), ('active', 1),
]


def invalid_assist(target, field, bad):
  fields = {'effectiveTargetValid': True, 'vTarget': target, 'appliedLimit': f32(75 * MPH), 'stale': False, 'signConfirmed': False,
            'active': True}
  if bad is NO_VALUE:
    del fields[field]
  else:
    fields[field] = bad
  return SimpleNamespace(**fields)


@pytest.mark.parametrize('field, bad', INVALID_INPUTS, ids=lambda v: 'absent' if v is NO_VALUE else str(v))
def test_no_new_line_at_the_selection_without_every_valid_input(field, bad):
  set_kph = cruise_kph(85)
  base = f32(set_kph * CV.KPH_TO_MS)
  for source in (0, 3):  # cruise, speedLimitAssist
    plan_sp = SimpleNamespace(speedLimit=SimpleNamespace(assist=invalid_assist(base, field, bad)),
                              finalLimiter=SimpleNamespace(baseTarget=base, baseSource=source))
    assert target_line(SM({'longitudinalPlanSP': plan_sp}), True, True, set_kph, False, True, profile('aggressive')) is None, source
  valid = SimpleNamespace(speedLimit=SimpleNamespace(assist=invalid_assist(base, 'signConfirmed', False)),
                          finalLimiter=SimpleNamespace(baseTarget=base, baseSource=0))
  assert target_line(SM({'longitudinalPlanSP': valid}), True, True, set_kph, False, True, profile('aggressive')).text == 'LIMIT 75 +15%'


# a held (stale) cap is a valid HELD line, and a cap needs no active flag: everything else must still be valid
@pytest.mark.parametrize('field, bad', [i for i in INVALID_INPUTS if i[0] != 'active' and i != ('stale', True)],
                         ids=lambda v: 'absent' if v is NO_VALUE else str(v))
def test_a_cap_never_names_a_limit_without_every_valid_input(field, bad):
  # below the selection the line may still show the target, as before, but never a limit and offset
  limit, offset_target = applied(75, 'standard')
  target = f32(offset_target)
  plan_sp = SimpleNamespace(speedLimit=SimpleNamespace(assist=invalid_assist(target, field, bad)),
                            finalLimiter=SimpleNamespace(baseTarget=target, baseSource=3))
  result = target_line(SM({'longitudinalPlanSP': plan_sp}), True, True, cruise_kph(85), False, True, profile('standard'))
  assert result is None or result.limit is None


def test_a_dead_plan_shows_no_limit():
  limit, offset_target = applied(75, 'aggressive')
  for sm_kwargs in ({'alive': False}, {'valid': False}):
    frame = assist_frame(limit, offset_target, cruise_kph(85), **sm_kwargs)
    assert target_line(frame, True, True, cruise_kph(85), False, True, profile('aggressive')) is None


# the HUD: the offset read from the params and the live profile, its tracker, the line's text and colour

def profile_sm(frame, name, now_ns=2 * 10**9):
  sm = planner_sm(frame, plan_ns=now_ns)
  ss = messaging.new_message('selfdriveState')
  ss.selfdriveState.state = 'enabled'
  ss.selfdriveState.enabled = ss.selfdriveState.active = True
  ss.selfdriveState.personality = name
  sm.services['selfdriveState'] = ss.as_reader().selfdriveState
  sm.logMonoTime['selfdriveState'] = now_ns
  return sm


def test_the_hud_reads_the_profile_and_the_params():
  clock = Clock()
  limit, aggressive = applied(75, 'aggressive')
  _, standard = applied(75, 'standard')
  at_max = assist_frame(limit, aggressive, cruise_kph(85)).services['longitudinalPlanSP']
  capped = assist_frame(limit, standard, cruise_kph(85)).services['longitudinalPlanSP']
  params = owner_params(RivPilotPersonalitySpeedOffset=True)
  hud = sp_hud(profile_sm(at_max, 'aggressive'), clock, set_kph=cruise_kph(85), params=params)
  hud._update_state()
  assert text(hud.set_speed_target) == ('LIMIT 75 +15%', False)
  assert hud._set_speed_held_time == clock.now  # the box stays up with it
  # the button to Standard: the planner still aims for 85 under +15% while +8% qualifies, so nothing, frame by frame
  for ms in range(0, 2250, 250):
    hud.ui_state.sm = profile_sm(at_max, 'standard', 3 * 10**9 + ms * 10**6)
    hud._update_state()
    assert hud.set_speed_target is None, ms
  hud.ui_state.sm = profile_sm(capped, 'standard', 5_250_000_000)  # applied: 81
  hud._update_state()
  assert text(hud.set_speed_target) == ('LIMIT 75 +8%', True)
  # the toggle turned off: read on the next params period, not every frame; the configured 15% does not give 81
  params.put_bool('RivPilotPersonalitySpeedOffset', False)
  clock.now += 0.5
  hud._update_state()
  assert text(hud.set_speed_target) == ('LIMIT 75 +8%', True)
  clock.now += 0.5
  hud._update_state()
  assert text(hud.set_speed_target) == ('TARGET 81', True)


@pytest.mark.parametrize('params', [None, host_env.MemoryParams({}),
                                    host_env.MemoryParams({'SpeedLimitOffsetType': '', 'SpeedLimitValueOffset': '',
                                                           'RivPilotPersonalitySpeedOffset': None})],
                         ids=['raises', 'empty', 'failed-open'])
def test_the_hud_shows_the_target_as_before_without_readable_params(params):
  class Broken:
    def get(self, *a, **kw):
      raise OSError('params')
    get_bool = get
  limit, standard = applied(75, 'standard')
  capped = assist_frame(limit, standard, cruise_kph(85)).services['longitudinalPlanSP']
  hud = sp_hud(profile_sm(capped, 'standard'), Clock(), set_kph=cruise_kph(85), params=Broken() if params is None else params)
  hud._update_state()
  assert text(hud.set_speed_target) == ('LIMIT 81', True)
  _, aggressive = applied(75, 'aggressive')
  hud.ui_state.sm = profile_sm(assist_frame(limit, aggressive, cruise_kph(85)).services['longitudinalPlanSP'], 'aggressive')
  hud._update_state()
  assert hud.set_speed_target is None


# the renderer's two draw paths, run from its source over a recording raylib stand-in

INTER_SEMIBOLD_SIGNS = INTER_SEMIBOLD | {'+': 0.6, '%': 0.8}  # generous estimates for the two glyphs not measured above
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
                                     and not any(t.id in ('WHEEL_WHITE', 'WHEEL_GREEN', 'WHEEL_ORANGE') for t in n.targets))
            or (isinstance(n, ast.ClassDef) and n.name == 'FontSizes')]
  measure = inter(INTER_SEMIBOLD_SIGNS)
  namespace = {'rl': rl, 'dataclass': dataclass, 'fit_text': fit_text, 'TargetLine': TargetLine, 'Box': Box, 'compact_boxes': compact_boxes,
               'torque_bar_envelope': torque_bar_envelope, 'tr': lambda t: t, 'Colors': None,
               'measure_text_cached': lambda font, t, size: SimpleNamespace(x=measure(t, size), y=size)}
  exec(compile(ast.Module(body=[n for n in wanted if not (isinstance(n, ast.Assign) and n.targets[0].id == 'COLORS')], type_ignores=[]),
               MICI, 'exec'), namespace)
  hud = SimpleNamespace(set_speed_target=target, _font_semi_bold='semibold', _font_display='display', set_speed_label=None,
                        _set_speed_text_and_colors=lambda alpha: ('85', Color(255, 255, 255, 230), Color(255, 255, 255, 230)))
  for name in ('_draw_target', '_draw_set_speed_compact', '_target_color', '_fit'):
    function = method(MICI, 'HudRenderer', name, namespace)
    setattr(hud, name, function if isinstance(function, staticmethod) else (lambda f: lambda *a: f(hud, *a))(function))
  return hud, namespace


@pytest.mark.parametrize('line, color', [
  (TargetLine('LIMIT', 85, False, 75, '+15%', applies=False), Color(255, 255, 255, 178)),
  (TargetLine('LIMIT', 81, False, 75, '+8%'), Color(255, 214, 10, 255)),
  (TargetLine('LIMIT', 133, True, 121, '+10%'), Color(255, 214, 10, 255)),  # the longest metric line, held
  (TargetLine('TARGET', 81), Color(255, 214, 10, 255)),
], ids=['neutral', 'yellow', 'long-held', 'target'])
def test_the_full_size_line_draws_its_text_and_colour_clear_of_the_camera_sign(line, color):
  rl = Raylib()
  hud, ns = renderer(line, rl)
  hud._draw_target(17, 150, 1.)
  (_, pill, pill_color), (_, drawn, pos, size, text_color) = rl.calls
  assert text_color == color and pill_color == Color(0, 0, 0, 170)
  assert pill.x == 17 and pill.x + pill.width <= 17 + ns['TARGET_MAX_WIDTH'] < 205  # the SP HUD's camera sign is at x + 205
  assert 'rect.x + 205, rect.y + 145)' in (ROOT / MICI_SP).read_text()
  assert drawn == line.text if len(line.text) <= 14 else (drawn.replace('.', '') in line.text and size >= ns['TARGET_MIN_FONT'])
  assert inter(INTER_SEMIBOLD_SIGNS)(drawn, size) <= pill.width - 2 * ns['TARGET_PAD_X'] + 1e-9
  rl.calls.clear()
  hud._draw_target(17, 150, 0.5)  # fading with the box
  assert rl.calls[1][4].a == color.a // 2 or rl.calls[1][4].a == int(color.a * 0.5)


@pytest.mark.parametrize('line, color', [
  (TargetLine('LIMIT', 85, False, 75, '+15%', applies=False), Color(255, 255, 255, 178)),
  (TargetLine('SIGN', 52, False, 45, '+15%'), Color(255, 214, 10, 255)),
], ids=['neutral', 'yellow'])
def test_the_compact_line_draws_kind_over_limit_and_offset(line, color):
  rl = Raylib()
  hud, _ = renderer(line, rl)
  rect = SimpleNamespace(x=MICI_VIEW.x, y=MICI_VIEW.y, width=MICI_VIEW.w, height=MICI_VIEW.h)
  hud._draw_set_speed_compact(rect, 1.)
  number, below = compact_boxes(MICI_VIEW, torque_bar_envelope(MICI_VIEW))
  texts = [c for c in rl.calls if c[0] == 'text']
  pills = [c for c in rl.calls if c[0] == 'pill']
  assert [t[1] for t in texts] == ['85', line.kind, line.value_text]
  assert all(t[4] == color for t in texts[1:])
  assert len(pills) == 1 and (pills[0][1].x, pills[0][1].y, pills[0][1].width, pills[0][1].height) == (below.x, below.y, below.w, below.h)
  for _, drawn, pos, size, _ in texts[1:]:
    assert below.x <= pos.x and pos.x + inter(INTER_SEMIBOLD_SIGNS)(drawn, size) <= below.right


@pytest.mark.parametrize('value_text', ['75 +15%', '121 +8%', '45 +15%'])
def test_the_compact_value_line_fits_its_column_whole(value_text):
  number, below = compact_boxes(MICI_VIEW, torque_bar_envelope(MICI_VIEW))
  assert fit_text(inter(INTER_SEMIBOLD_SIGNS), value_text, 16, 11, below.w - 2 * 4)[0] == value_text
