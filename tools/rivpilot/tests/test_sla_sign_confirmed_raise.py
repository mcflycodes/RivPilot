"""Build 6 sign-confirmed raise: exact camera and map agreement may lift the build-4 selection ceiling.

Every schedule runs the real resolver, FreshLimit, SLA state machine and planner (test_sla.MessageRig);
the camera reading is the carStateSP display field the Rivian observer publishes.
"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from .test_sla import MessageRig, MPH, STEP, DT_MDL, HOLD_FRAMES, PlanSource, speed_limit_assist
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import sign_confirmed_raise
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import PARAM, SignConfirmedRaise, agrees

ROOT = Path(__file__).resolve().parents[3]
BUILD4 = {'limit': 65, 'selection': 60, 'target': 60.}  # min(selection, 65 x 1.15 = 74.75, 85)
RAISED = 74.75


def camera(rig, mph):
  state = rig.sm['carStateSP']
  state.rivianCameraLimitValid = mph > 0
  state.rivianCameraLimit = mph * MPH


def enable(rig, on=True):
  rig.sla.params.put_bool(PARAM, on)
  rig.planner.sign_raise.frame = -1  # read on the next frame, as the 3 s cadence would


def published(rig):
  rig.sm.all_checks = lambda **kwargs: True
  for component in (rig.planner.scc.vision, rig.planner.scc.map, rig.planner.scc.curve):
    component.state = 0
    component.is_enabled = component.is_active = False
    component.current_lat_acc = component.max_pred_lat_acc = component.lat_accel_target = 0.
  rig.planner.scc.governor.load = rig.planner.scc.governor.ceiling = 0.
  rig.planner.scc.governor.is_active = False
  rig.planner.e2e_alerts_helper = SimpleNamespace(green_light_alert=False, lead_depart_alert=False)
  pm = Mock()
  rig.planner.publish_longitudinal_plan_sp(rig.sm, pm)
  return pm.send.call_args.args[1].longitudinalPlanSP.speedLimit.assist


@pytest.fixture
def rig():
  r = MessageRig('setUp')
  r.setUp()
  r.set_speed = BUILD4['selection']
  r.sm['liveMapDataSP'].speedLimit = BUILD4['limit'] * MPH
  r.sm['liveMapDataSP'].roadName = 'Ute Highway'
  enable(r)
  r.drive(DT_MDL, 55)  # engaged before any sign: a reading present at engagement is the driver's ceiling, not a confirmation
  yield r
  r.doCleanups()


def raise_now(rig):
  camera(rig, 65)
  assert rig.drive(STEP, 55)[1] == pytest.approx(RAISED)
  assert rig.planner.sign_raise.active


def test_exact_agreement_raises_to_limit_plus_offset(rig):
  raise_now(rig)
  assert rig.planner.source == PlanSource.speedLimitAssist
  assert rig.planner.output_v_target == pytest.approx(RAISED * MPH)
  assist = published(rig)
  assert assist.signConfirmed and assist.signConfirmedRaise and assist.effectiveTargetValid and not assist.stale
  assert assist.vTarget / MPH == pytest.approx(RAISED)
  assert assist.appliedLimit / MPH == pytest.approx(65)
  assert hud(rig, assist) == (pytest.approx(RAISED * MPH), 'LIMIT 65 RAISED', False, True)


def hud(rig, assist):
  from openpilot.selfdrive.ui.sunnypilot.onroad.sla_target import sla_target_display
  rig.sm['longitudinalPlanSP'] = SimpleNamespace(speedLimit=SimpleNamespace(assist=assist))
  rig.sm.alive['longitudinalPlanSP'] = rig.sm.valid['longitudinalPlanSP'] = True
  return sla_target_display(rig.sm, True, True, False)


def test_agreed_limit_below_the_selection_is_the_set_speed_too(rig):
  # owner: on agreement the limit plus offset is the effective set speed in both directions; down is the build-4 cap
  rig.set_speed = 80
  camera(rig, 65)
  assert rig.drive(STEP, 70)[1] == pytest.approx(RAISED)  # 74.75 < 80: the same target as the map alone gives today
  assert rig.planner.sign_raise.active and not rig.planner.sign_raise.above_selection
  assist = published(rig)
  assert assist.signConfirmed and not assist.signConfirmedRaise
  assert hud(rig, assist) == (pytest.approx(RAISED * MPH), 'LIMIT 65', False, True)  # the set-speed box reads 75 SIGN, no RAISED
  camera(rig, 0)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)
  assert published(rig).signConfirmed  # held while the same limit stays qualified, as a raise is
  rig.sm['liveMapDataSP'].speedLimit = 55 * MPH  # the limit changes without the camera: the map alone, no SIGN
  rig.drive(STEP, 60)
  assist = published(rig)
  assert rig.planner.output_v_target / MPH == pytest.approx(55 * 1.15) and not assist.signConfirmed
  assert hud(rig, assist) == (pytest.approx(55 * 1.15 * MPH), 'LIMIT 55', False, False)


def test_raise_survives_camera_expiry_while_the_same_limit_stays_qualified(rig):
  raise_now(rig)
  camera(rig, 0)  # the truck's reading expires about 20 s after the sign
  assert rig.drive(30., 70)[1] == pytest.approx(RAISED)
  assert published(rig).signConfirmed and published(rig).signConfirmedRaise


@pytest.mark.parametrize('reading', [60, 55, 70, 64.999, 65.001])
def test_disagreement_or_lower_camera_never_raises(rig, reading):
  camera(rig, reading)
  assert rig.drive(STEP, 55)[1] == pytest.approx(BUILD4['target'])
  assert not rig.planner.sign_raise.active
  assert not published(rig).signConfirmedRaise


def test_float32_transport_of_the_same_whole_number_still_agrees():
  assert agrees(float(np.float32(65 * MPH)), 65 * MPH)
  assert agrees(float(np.float32(45 * CV.KPH_TO_MS)), 45 / 3.6)
  # a whole km/h value never passes for a whole mph value, float32 transport included: the closest pair is 64 mph / 103 km/h
  for mph in range(1, 160):
    for kph in range(1, 256):
      assert not agrees(float(np.float32(mph * CV.MPH_TO_MS)), float(np.float32(kph * CV.KPH_TO_MS))), (mph, kph)
    assert agrees(float(np.float32(mph * CV.MPH_TO_MS)), mph * CV.MPH_TO_MS)
  assert not agrees(0., 65 * MPH) and not agrees(65 * MPH, 0.) and not agrees(float('nan'), 65 * MPH)


@pytest.mark.parametrize('how', ['invalid', 'absent', 'dead', 'nan'])
def test_missing_camera_keeps_the_selection_ceiling(rig, how):
  if how == 'invalid':
    camera(rig, 0)
  elif how == 'absent':
    rig.sm['carStateSP'] = SimpleNamespace(speedLimit=0.)
  elif how == 'dead':
    camera(rig, 65)
    rig.sm.alive['carStateSP'] = False
  else:
    camera(rig, 65)
    rig.sm['carStateSP'].rivianCameraLimit = float('nan')
  assert rig.drive(STEP, 55)[1] == pytest.approx(BUILD4['target'])
  assert not rig.planner.sign_raise.active


def test_missing_map_never_raises_on_the_camera_alone(rig):
  rig.sm['liveMapDataSP'].speedLimitValid = False
  camera(rig, 65)
  assert rig.drive(STEP, 55)[1] == pytest.approx(60)
  assert not rig.planner.sign_raise.active


def test_stale_map_drops_at_once_with_no_retained_raised_cap(rig):
  raise_now(rig)
  rig.freeze()
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # first grace frame
  assert not rig.planner.sign_raise.active
  assert rig.targets(HOLD_FRAMES * 3, v_ego_mph=70) == [60.] * HOLD_FRAMES * 3  # grace, then loss retention capped by selection
  assert published(rig).stale and not published(rig).signConfirmed and not published(rig).signConfirmedRaise
  rig.mapd_publishing = True  # the same reading is still fresh: a map-side drop ends with the map requalified
  assert rig.drive(STEP, 55)[1] == pytest.approx(RAISED)


def test_limit_change_drops_until_the_camera_reads_the_new_limit(rig):
  raise_now(rig)
  rig.sm['liveMapDataSP'].speedLimit = 75 * MPH  # the camera still reads 65 for a while
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.drive(STEP, 70)[1] == pytest.approx(60)  # 75 qualified, camera 65 disagrees
  assert not rig.planner.sign_raise.active
  camera(rig, 75)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(85)  # 75 x 1.15 = 86.25, capped by the vehicle ceiling
  assert rig.planner.sign_raise.active


def test_camera_reads_the_new_sign_before_the_map_catches_up(rig):
  raise_now(rig)
  camera(rig, 75)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # a different reading drops the hold
  rig.sm['liveMapDataSP'].speedLimit = 75 * MPH
  assert rig.drive(STEP, 70)[1] == pytest.approx(85)  # the reading that differed is the fresh agreement


def test_ceiling_is_respected(rig):
  rig.sm['liveMapDataSP'].speedLimit = 80 * MPH
  camera(rig, 80)
  assert rig.drive(STEP, 70)[1] == pytest.approx(85)
  assert rig.planner.sign_raise.active


def test_selection_above_the_raise_is_not_a_raise(rig):
  rig.set_speed = 80
  raise_now(rig)
  assert not rig.planner.sign_raise.above_selection
  assert not published(rig).signConfirmedRaise


def test_resume_drops_and_needs_a_reading_not_present_at_the_action(rig):
  raise_now(rig)
  rig.sm['carState'].buttonEvents = [SimpleNamespace(type=speed_limit_assist.ButtonType.resumeCruise, pressed=False)]
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  rig.sm['carState'].buttonEvents = []
  assert rig.targets(50, v_ego_mph=70) == [60.] * 50  # the same reading cannot confirm again
  camera(rig, 0)
  assert rig.targets(50, v_ego_mph=70) == [60.] * 50
  camera(rig, 65)  # the next sign
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_disengage_drops_and_reengagement_requalifies_on_a_fresh_reading(rig):
  raise_now(rig)
  assert rig.drive(DT_MDL, 70, engaged=False)[1] == pytest.approx(60)
  assert not rig.planner.sign_raise.active
  assert rig.drive(STEP, 70)[1] == pytest.approx(60)  # engaged again with the old reading present
  camera(rig, 0)
  rig.drive(DT_MDL, 70)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_lowered_selection_drops_and_a_higher_selection_keeps(rig):
  raise_now(rig)
  assert rig.drive(DT_MDL, 70, set_by_hand=59)[1] == pytest.approx(59)
  assert rig.targets(20, v_ego_mph=70) == [59.] * 20
  camera(rig, 0)
  rig.drive(DT_MDL, 70)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)
  assert rig.drive(DT_MDL, 70, set_by_hand=66)[1] == pytest.approx(RAISED)
  assert rig.planner.sign_raise.active and rig.planner.sign_raise.above_selection


def test_another_road_with_the_same_limit_does_not_carry_the_hold(rig):
  raise_now(rig)
  camera(rig, 0)
  rig.sm['liveMapDataSP'].roadName = 'Hover Street'
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20


def test_other_lowering_sources_still_win(rig):
  raise_now(rig)
  rig.planner.scc.vision = SimpleNamespace(output_v_target=40 * MPH, output_a_target=-1.)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(40)
  assert rig.planner.source == PlanSource.sccVision
  rig.tick()
  assert rig.planner.update_targets(rig.sm, 70 * MPH, 0., 0.)[0] == 0.  # forced zero


def test_toggle_off_mid_drive_drops_and_toggle_on_needs_a_new_agreement(rig):
  raise_now(rig)
  enable(rig, False)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert not rig.planner.sign_raise.active and rig.planner.sign_raise.confirmed is None
  enable(rig, True)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)  # the reading and the limit agree now


def test_contained_failure_drops_the_raise_and_keeps_the_target(rig, monkeypatch):
  raise_now(rig)
  monkeypatch.setattr(sign_confirmed_raise, 'camera_reading', Mock(side_effect=RuntimeError('boom')))
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert not rig.planner.sign_raise.active and rig.sla.is_active


def schedule(rig, readings):
  """Per-frame (target, source, a_target, assist state) over a schedule with the camera as given."""
  trace = []
  for mph, limit, selection, seconds, engaged in [(0, 65, 60, 1., True), (65, 65, 60, STEP, True), (65, 65, 60, 1., True), (0, 65, 60, 1., True),
                                                   (65, 75, 60, STEP, True), (75, 75, 60, 1., True), (75, 75, 59, 1., True),
                                                   (75, 0, 59, STEP, True), (75, 75, 59, STEP, False), (75, 75, 59, STEP, True)]:
    camera(rig, mph if readings else 0)
    rig.sm['liveMapDataSP'].speedLimitValid = limit > 0
    rig.sm['liveMapDataSP'].speedLimit = (limit or 65) * MPH
    for _ in range(int(round(seconds / DT_MDL))):
      state, target = rig.drive(DT_MDL, 70, set_by_hand=selection if selection != rig.set_speed else None, engaged=engaged)
      trace.append((round(target, 4), rig.planner.source, rig.planner.output_a_target, state))
  return trace


def test_toggle_off_is_todays_behaviour_frame_for_frame():
  traces = []
  for readings in (False, True):
    r = MessageRig('setUp')
    r.setUp()
    try:
      r.set_speed = 60
      traces.append(schedule(r, readings))
      assert not r.planner.sign_raise.active
    finally:
      r.doCleanups()
  assert traces[0] == traces[1]
  assert all(target <= 60 for target, *_ in traces[0])
  assert any(target == 60 for target, *_ in traces[0]) and any(target == 59 for target, *_ in traces[0])


def test_toggle_on_differs_only_by_raises_above_the_selection():
  r = MessageRig('setUp')
  r.setUp()
  try:
    r.set_speed = 60
    off = schedule(r, True)
  finally:
    r.doCleanups()
  r = MessageRig('setUp')
  r.setUp()
  try:
    r.set_speed = 60
    enable(r)
    on = schedule(r, True)
  finally:
    r.doCleanups()
  assert len(on) == len(off)
  assert any(a != b for a, b in zip(on, off, strict=True))
  for (target_on, *_rest_on), (target_off, *_rest_off) in zip(on, off, strict=True):
    assert target_on >= target_off
    assert target_on == target_off or (target_on > 60 and target_on <= 85)


def test_shadow_observer_keeps_the_build4_contract(rig):
  raise_now(rig)
  sample = rig.planner.sla_shadow_sample
  assert sample['valid'] and sample['slaTarget'] == pytest.approx(60 * MPH)
  assert not hasattr(rig.planner.sla_shadow, 'sign_raise')


def test_param_registered_off_by_default_and_in_every_settings_surface():
  from tools.rivpilot.tests.host_env import _key_table
  assert _key_table()[PARAM.encode()] == ('BOOL', b'0')
  key_line = next(line for line in (ROOT / 'openpilot/common/params_keys.h').read_text().splitlines() if f'"{PARAM}"' in line)
  assert 'PERSISTENT | BACKUP' in key_line
  mici = (ROOT / 'openpilot/selfdrive/ui/mici/layouts/settings/driving.py').read_text()
  tici = (ROOT / 'openpilot/selfdrive/ui/sunnypilot/layouts/settings/cruise_sub_layouts/speed_limit_settings.py').read_text()
  schema = (ROOT / 'openpilot/sunnypilot/sunnylink/settings_ui.json').read_text()
  for text in (mici, tici, schema):
    assert f'"{PARAM}"' in text
  schema_text = (ROOT / 'openpilot/cereal/custom.capnp').read_text()
  assert 'signConfirmed @10 :Bool;' in schema_text and 'signConfirmedRaise @11 :Bool;' in schema_text
  from openpilot.sunnypilot.system.rivpilot_defaults import RIVIAN_DEFAULTS
  assert PARAM not in RIVIAN_DEFAULTS  # opt-in: never migrated on


def test_descriptor_hands_each_planner_its_own_state():
  class Planner:
    sign_raise = SignConfirmedRaise()
  a, b = Planner(), Planner()
  assert a.sign_raise is a.sign_raise and a.sign_raise is not b.sign_raise
  assert isinstance(Planner.sign_raise, SignConfirmedRaise)


# Owner direction: the camera sign is one input, never the only one. Without a qualified map limit it changes nothing.

def camera_only_schedule(r, readings):
  """A drive where the map never qualifies at a moment the camera could matter: missing, then qualified and lost."""
  trace = []
  for mph, map_valid, publishing, seconds in [(65, False, True, STEP), (45, False, True, 1.), (0, True, True, STEP), (65, True, False, STEP),
                                               (45, True, False, 1.), (75, True, False, 1.), (0, True, False, 1.), (65, True, False, STEP)]:
    camera(r, mph if readings else 0)
    r.sm['liveMapDataSP'].speedLimitValid = map_valid
    if publishing:
      r.mapd_publishing = True
    else:
      r.freeze()
    for _ in range(int(round(seconds / DT_MDL))):
      r.drive(DT_MDL, 62)
      fresh = r.planner.fresh_limit
      trace.append((round(r.planner.output_v_target / MPH, 4), r.planner.source, r.sla.state, fresh.deadline is not None or fresh.applied is None,
                    r.planner.sign_raise.active))
  return trace


@pytest.mark.parametrize('selection', [60, 70])
def test_camera_alone_never_changes_the_target(selection):
  traces = []
  for readings in (False, True):
    r = MessageRig('setUp')
    r.setUp()
    try:
      r.set_speed = selection
      r.sm['liveMapDataSP'].speedLimit = 65 * MPH
      enable(r)
      r.drive(DT_MDL, 62)
      traces.append(camera_only_schedule(r, readings))
    finally:
      r.doCleanups()
  assert traces[0] == traces[1]
  assert not any(row[4] for row in traces[0])  # the map was never qualified at a frame with an agreeing fresh reading
  assert {row[0] for row in traces[0]} <= {float(selection), 60., 70.}


def test_camera_below_a_qualified_map_never_lowers(rig):
  rig.set_speed = 80
  camera(rig, 45)
  assert rig.drive(STEP, 70)[1] == pytest.approx(RAISED)  # min(80, 65 x 1.15): the map alone, as today
  assert rig.planner.fresh_limit.applied[1] == pytest.approx(65 * MPH)
  camera(rig, 0)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_camera_with_a_stale_map_cannot_raise_or_lower(rig):
  camera(rig, 0)
  assert rig.drive(STEP, 55)[1] == pytest.approx(60)  # qualified map, no reading: the selection caps
  rig.freeze()
  rig.drive(STEP, 55)  # grace over, the loss hold carries the limit-derived target under the selection
  assert rig.planner.fresh_limit.applied is None and rig.planner.fresh_limit.last_target is not None  # the loss hold
  for reading in (65, 45, 75):
    camera(rig, reading)
    assert rig.targets(20, v_ego_mph=55) == [60.] * 20
    assert not rig.planner.sign_raise.active
  rig.set_speed = 55
  assert rig.drive(DT_MDL, 50, set_by_hand=55)[1] == pytest.approx(55)  # the selection still caps the hold
  camera(rig, 65)
  assert rig.targets(20, v_ego_mph=50) == [55.] * 20
