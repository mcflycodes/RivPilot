"""The comma four HUD's set-speed box: the driver's SET speed always, the planner's TARGET beside it when they differ.

Pure functions over real longitudinalPlanSP messages; no raylib, no UI state.
"""
import math

import pytest

from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import (SetSpeedLayout, TargetLine, set_speed_layout, set_speed_value,
                                                                       target_line)

AlertSize = log.SelfdriveState.AlertSize
MPH = CV.MPH_TO_MS


def cruise_kph(mph):
  """The cruise's stored selection for a set speed in mph: km/h rounded to 0.1 (56 mph is 90.1 km/h)."""
  return round(mph * CV.MPH_TO_KPH, 1)


class SM:
  def __init__(self, plan, alive=True, valid=True):
    self.plan = plan
    self.alive = {'longitudinalPlanSP': alive}
    self.valid = {'longitudinalPlanSP': valid}

  def __getitem__(self, service):
    assert service == 'longitudinalPlanSP'
    return self.plan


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
  return SM(msg.as_reader().longitudinalPlanSP, **sm_kwargs)


def line(sm, set_mph=56, metric=False, received=True, engaged=True, set_kph=None):
  return target_line(sm, received, engaged, cruise_kph(set_mph) if set_kph is None else set_kph, metric)


# SET vs TARGET

def test_no_second_line_when_the_planner_aims_for_the_selection():
  assert line(plan(cruise_kph(56) * CV.KPH_TO_MS)) is None


def test_a_held_stale_limit_is_the_target_not_the_set_speed():
  # the drive that started this: a held 25 mph limit +15% capped at 29 while the driver had 56 selected
  sm = plan(29 * MPH, 'speedLimitAssist', assist_target=29 * MPH, limit=25 * MPH, stale=True)
  assert line(sm) == TargetLine('LIMIT', 29, held=True)
  assert line(sm).text == 'LIMIT 29 HELD'
  assert set_speed_value(cruise_kph(56), False) == 56  # the big number stays the selection


@pytest.mark.parametrize('source, kind', [
  ('speedLimitAssist', 'LIMIT'),
  ('curveSpeed', 'CURVE'),
  ('sccVision', 'CURVE'),
  ('sccMap', 'MAP'),
  ('cruise', 'TARGET'),  # the cruise source below the selection without Assist: named only as the target
])
def test_the_source_names_the_target(source, kind):
  assert line(plan(38 * MPH, source)) == TargetLine(kind, 38)


def test_an_assist_shaped_cruise_target_is_a_limit():
  # the Assist ceiling folded into the cruise target leaves the source as cruise
  assert line(plan(40 * MPH, 'cruise', assist_target=40 * MPH, limit=35 * MPH)).text == 'LIMIT 40'


def test_a_sign_confirmed_raise_above_the_selection():
  sm = plan(52 * MPH, 'cruise', assist_target=52 * MPH, limit=45 * MPH, sign=True, raised=True)
  assert line(sm, set_mph=45).text == 'SIGN 52'


def test_a_stale_confirmation_is_a_held_limit_not_a_sign():
  sm = plan(52 * MPH, 'speedLimitAssist', assist_target=52 * MPH, limit=45 * MPH, sign=True, stale=True)
  assert line(sm, set_mph=60).text == 'LIMIT 52 HELD'


def test_without_the_final_limiter_the_assist_target_is_used():
  assert line(plan(None, assist_target=29 * MPH, limit=25 * MPH, stale=True)).text == 'LIMIT 29 HELD'
  assert line(plan(None)) is None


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
  sm = plan(29 * MPH, 'speedLimitAssist', assist_target=29 * MPH, limit=25 * MPH, stale=True)
  assert line(sm, metric=True).text == 'LIMIT 47 HELD'
  assert set_speed_value(cruise_kph(56), True) == 90


@pytest.mark.parametrize('target_kph, shown', [(89, False), (88, True)])  # 0.6 and 1.2 mph under 90 km/h
def test_metric_threshold_is_still_one_mph(target_kph, shown):
  result = line(plan(target_kph * CV.KPH_TO_MS, 'curveSpeed'), set_kph=90., metric=True)
  assert (result == TargetLine('CURVE', target_kph)) if shown else result is None


# gating

@pytest.mark.parametrize('kwargs', [{'received': False}, {'engaged': False}, {'set_kph': 255.}, {'set_kph': -1.}, {'set_kph': 0.}],
                         ids=['not-received', 'disengaged', 'cruise-unset', 'cruise-unavailable', 'cruise-zero'])
def test_nothing_without_a_live_engaged_selection(kwargs):
  assert line(plan(29 * MPH, 'speedLimitAssist'), **kwargs) is None


@pytest.mark.parametrize('sm_kwargs', [{'alive': False}, {'valid': False}], ids=['dead', 'invalid'])
def test_nothing_from_a_dead_or_invalid_plan(sm_kwargs):
  assert line(plan(29 * MPH, 'speedLimitAssist', **sm_kwargs)) is None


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
