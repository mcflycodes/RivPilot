"""The comma four HUD's set-speed box: the driver's SET speed always, the planner's TARGET beside it when they differ.

Pure functions over real cereal messages; no raylib, no UI state.
"""
import math
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.sunnypilot.onroad import set_speed_target as sst
from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import (Box, SelectionTracker, SetSpeedFade, SetSpeedLayout, TargetLine,
                                                                       compact_boxes, long_control_active, set_speed_layout, set_speed_value,
                                                                       target_line, torque_bar_envelope)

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


def plan(target=None, source='cruise', assist_target=None, limit=0., stale=False, sign=False, raised=False, **sm_kwargs):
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
  assert long_control_active(SM({}), True, True) is False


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

def controls(state='enabled', long_active=True, override=False, **sm_kwargs):
  ss = messaging.new_message('selfdriveState')
  ss.selfdriveState.state = state
  ss.selfdriveState.enabled = state in ('preEnabled', 'enabled', 'softDisabling', 'overriding')
  ss.selfdriveState.active = state in ('enabled', 'softDisabling', 'overriding')
  cc = messaging.new_message('carControl')
  cc.carControl.enabled = ss.selfdriveState.enabled
  cc.carControl.longActive = long_active
  cc.carControl.cruiseControl.override = override
  return SM({'selfdriveState': ss.as_reader().selfdriveState, 'carControl': cc.as_reader().carControl}, **sm_kwargs)


def test_long_control_active_only_while_commanding():
  assert long_control_active(controls(), True, True)
  # preEnabled: selfdriveState.enabled but not active, even if controlsd already calls it longActive
  assert not long_control_active(controls('preEnabled'), True, True)
  assert not long_control_active(controls(long_active=False), True, True)  # a gas override or ACC cancel
  assert not long_control_active(controls(override=True), True, True)
  assert not long_control_active(controls('disabled', long_active=False), True, True)
  assert not long_control_active(controls(), False, True)
  assert not long_control_active(controls(), True, False)
  assert not long_control_active(controls(alive=False), True, True)


def test_an_acc_cancel_hides_the_target_despite_a_stale_plan_frame():
  frame = held_cap()  # the last planner frame still carries the cap
  assert line(frame, long_active=long_control_active(controls(), True, True)).text == 'LIMIT 29 HELD'
  cancelled = controls('disabled', long_active=False)
  assert line(frame, long_active=long_control_active(cancelled, True, True)) is None
  assert line(frame, long_active=long_control_active(controls('preEnabled'), True, True)) is None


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
