"""Build 6 sign-confirmed raise: exact camera and map agreement may lift the build-4 selection ceiling.

Every schedule runs the real resolver, FreshLimit, SLA state machine and planner (test_sla.MessageRig);
the camera reading is the carStateSP display field the Rivian observer publishes.
"""
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from .test_sla import MessageRig, Messages, MPH, STEP, DT_MDL, HOLD_FRAMES, PlanSource, speed_limit_assist
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import sign_confirmed_raise
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import (PARAM, MAX_HOLD_DISTANCE, NONE_REARM_SECONDS,
                                                                                            SignConfirmedRaise, agrees)

ROOT = Path(__file__).resolve().parents[3]
BUILD4 = {'limit': 65, 'selection': 60, 'target': 60.}  # min(selection, 65 x 1.15 = 74.75, 85)
RAISED = 74.75
LAPSE = NONE_REARM_SECONDS + 0.5  # a lapse to "none" long enough that the next reading is new evidence
Button = speed_limit_assist.ButtonType


def camera(rig, mph, fault=False):
  """The camera this frame: a reading in mph, 0 for the natural lapse to "none" (a sound message), or a fault."""
  state = rig.sm['carStateSP']
  state.rivianCameraLimitValid = mph > 0 and not fault
  state.rivianCameraLimit = mph * MPH if not fault else 0.
  state.rivianCameraFault = fault
  if not hasattr(state, 'rivianCameraFaultCount'):
    state.rivianCameraFaultCount = 0  # one observer, generation and session as card publishes them
    state.rivianCameraSession = 1


def lapse(rig, v_ego_mph=70):
  """A lapse to "none" long enough to re-arm; the hold, if any, survives it."""
  camera(rig, 0)
  return rig.drive(LAPSE, v_ego_mph)


def store(rig, on):
  """Store the setting as the device does: a param file holding "1" or "0" (the planner reads the stored bytes)."""
  params = rig.sla.params
  if params.param_dir is None:
    params.param_dir = tempfile.mkdtemp(prefix='params-')
    rig.addCleanup(shutil.rmtree, params.param_dir, True)
  params.put_bool(PARAM, on)


def enable(rig, on=True, ceiling=None):
  store(rig, on)
  rig.planner.sign_raise.frame = -1  # read on the next frame, as the 3 s cadence would
  # Build 11: the set speed is the ceiling by default, whatever this setting is. These tests exercise the raise where
  # the ceiling setting allows it (2, never cap) and the build-4 contract with both off (0, always cap);
  # test_sla_set_speed_ceiling.py covers every combination.
  rig.sla.params.put('RivPilotSetSpeedCeiling', (2 if on else 0) if ceiling is None else ceiling)
  rig.planner.set_speed_ceiling.frame = -1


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
  camera(r, 0)
  r.drive(LAPSE, 55)  # engaged before any sign: a reading present at engagement is the driver's ceiling, not a confirmation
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
  assert hud(rig, assist) == (pytest.approx(RAISED * MPH), 'LIMIT 65 RAISED', False, pytest.approx(65 * MPH))  # the box shows the limit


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
  assert hud(rig, assist) == (pytest.approx(RAISED * MPH), 'LIMIT 65', False, pytest.approx(65 * MPH))  # the box reads 65 SIGN, no RAISED
  camera(rig, 0)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)
  assert published(rig).signConfirmed  # held while the same limit stays qualified, as a raise is
  rig.sm['liveMapDataSP'].speedLimit = 55 * MPH  # the limit changes without the camera: the map alone, no SIGN
  rig.drive(STEP, 60)
  assist = published(rig)
  assert rig.planner.output_v_target / MPH == pytest.approx(55 * 1.15) and not assist.signConfirmed
  assert hud(rig, assist) == (pytest.approx(55 * 1.15 * MPH), 'LIMIT 55', False, 0.)


def test_natural_lapse_to_none_holds_the_raise(rig):
  raise_now(rig)
  camera(rig, 0)  # the truck's reading lapses to "none" about 20 s after the sign, on a sound message
  assert rig.drive(30., 70)[1] == pytest.approx(RAISED)
  assert rig.planner.sign_raise.event == 'lapse'
  assert published(rig).signConfirmed and published(rig).signConfirmedRaise
  assert hud(rig, published(rig))[1:] == ('LIMIT 65 RAISED', False, pytest.approx(65 * MPH))


@pytest.mark.parametrize('how', ['flag', 'dead', 'not_valid', 'absent', 'nan', 'invalid_code'])
def test_camera_fault_cancels_at_once(rig, how):
  raise_now(rig)
  if how == 'flag':
    camera(rig, 0, fault=True)
  elif how == 'dead':
    rig.sm.alive['carStateSP'] = False
  elif how == 'not_valid':
    rig.sm.valid['carStateSP'] = False
  elif how == 'absent':
    rig.sm['carStateSP'] = SimpleNamespace(speedLimit=0.)
  elif how == 'nan':
    rig.sm['carStateSP'].rivianCameraLimit = float('nan')
  else:
    camera(rig, 255)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:fault' and not rig.planner.sign_raise.active
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  assert not published(rig).signConfirmed


def test_a_reading_after_a_fault_is_a_fresh_agreement(rig):
  raise_now(rig)
  camera(rig, 0, fault=True)
  assert rig.drive(1., 70)[1] == pytest.approx(60)
  camera(rig, 65)  # the observer recovers on the same sign: map and camera agree again
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)
  assert rig.planner.sign_raise.event == 'confirm'


def test_distance_bound_expires_the_hold_until_the_next_sign(rig):
  raise_now(rig)
  camera(rig, 0)
  frames_to_bound = int(MAX_HOLD_DISTANCE / (70 * MPH * DT_MDL))
  assert rig.targets(frames_to_bound - 5, v_ego_mph=70) == [RAISED] * (frames_to_bound - 5)  # held to just under 8 km
  around = []
  for _ in range(10):
    around.append((rig.drive(DT_MDL, 70)[1], rig.planner.sign_raise.event))
  assert around[0][0] == pytest.approx(RAISED) and around[-1][0] == pytest.approx(60)  # 8 km since the sign, no new agreement
  assert [e for _, e in around].count('cancel:distance') == 1 and rig.planner.sign_raise.inhibit == 0.
  assert sorted((t for t, _ in around), reverse=True) == [t for t, _ in around]
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  camera(rig, 65)  # a reading within the re-arm minimum of the bound is not yet new evidence
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  lapse(rig)
  camera(rig, 65)  # the next sign
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)
  assert rig.planner.sign_raise.event == 'confirm'


def test_a_standstill_does_not_spend_the_distance_bound(rig):
  raise_now(rig)
  camera(rig, 0)
  assert rig.targets(100, v_ego_mph=0) == [RAISED] * 100
  assert rig.planner.sign_raise.distance == pytest.approx(0.)


def test_a_repeated_agreeing_sign_restarts_the_distance(rig):
  raise_now(rig)
  camera(rig, 0)
  half = int(MAX_HOLD_DISTANCE / 2 / (70 * MPH * DT_MDL))
  rig.targets(half, v_ego_mph=70)
  camera(rig, 65)  # a repeater sign
  rig.drive(DT_MDL, 70)
  assert rig.planner.sign_raise.distance == pytest.approx(0.)
  camera(rig, 0)
  assert rig.targets(half + 10, v_ego_mph=70) == [RAISED] * (half + 10)


@pytest.mark.parametrize('reading', [75, 55, 45, 64])
def test_a_different_valid_reading_cancels_whether_higher_or_lower(rig, reading):
  raise_now(rig)
  camera(rig, reading)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:reading' and not rig.planner.sign_raise.active
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20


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
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_lowered_selection_drops_and_a_higher_selection_keeps(rig):
  raise_now(rig)
  assert rig.drive(DT_MDL, 70, set_by_hand=59)[1] == pytest.approx(59)
  assert rig.planner.sign_raise.event == 'cancel:driver'
  assert rig.targets(20, v_ego_mph=70) == [59.] * 20
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)
  assert rig.drive(DT_MDL, 70, set_by_hand=66)[1] == pytest.approx(RAISED)
  assert rig.planner.sign_raise.active and rig.planner.sign_raise.above_selection


# B3: any minus/decel event cancels, the event itself, including one clamped at the cruise minimum and selfdrived's
# accumulated indications; the inhibition then survives faulted and short "none" intervals and only new evidence re-arms.

def press(rig, button, pressed=False):
  rig.sm['carState'].buttonEvents = [SimpleNamespace(type=button, pressed=pressed)]
  state, target = rig.drive(DT_MDL, 70)
  rig.sm['carState'].buttonEvents = []
  return target


def test_minus_event_clamped_at_the_minimum_cancels(rig):
  rig.set_speed = 20  # the cruise minimum: a minus press changes nothing numerically
  lapse(rig, 55)
  camera(rig, 65)
  assert rig.drive(STEP, 55)[1] == pytest.approx(RAISED)
  assert rig.planner.sign_raise.above_selection
  assert press(rig, Button.decelCruise) == pytest.approx(20)
  assert rig.planner.sign_raise.event == 'cancel:driver' and not rig.planner.sign_raise.active
  assert rig.targets(40, v_ego_mph=55) == [20.] * 40  # the unchanged reading cannot re-confirm


@pytest.mark.parametrize('pressed', [True, False])
def test_minus_event_edges_cancel_the_raise(rig, pressed):
  raise_now(rig)
  assert press(rig, Button.decelCruise, pressed) == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:driver'


def test_accumulated_minus_indication_cancels(rig):
  raise_now(rig)
  rig.sm['selfdriveStateSP'] = SimpleNamespace(buttonsPressed=1 << int(Button.decelCruise), buttonsReleaseToggle=0)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:driver'
  rig.sm['selfdriveStateSP'].buttonsPressed = 0
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)  # new evidence confirmed
  rig.sm['selfdriveStateSP'].buttonsReleaseToggle = 1 << int(Button.decelCruise)  # a release-only indication
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:driver'


def test_inhibition_survives_faulted_and_short_none_intervals(rig):
  raise_now(rig)
  press(rig, Button.decelCruise)
  camera(rig, 0, fault=True)
  rig.drive(5., 70)
  camera(rig, 65)  # the observer recovers on the same reading: no new evidence
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  camera(rig, 0)
  rig.drive(NONE_REARM_SECONDS - 0.5, 70)  # a lapse shorter than the minimum
  camera(rig, 65)
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  rig.sm.alive['carStateSP'] = False  # a dead interval, however long, never re-arms
  rig.drive(10., 70)
  rig.sm.alive['carStateSP'] = True
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  camera(rig, 0, fault=True)
  rig.drive(10., 70)
  camera(rig, 65)
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20


def test_inhibition_rearms_on_a_different_reading_or_a_real_lapse(rig):
  raise_now(rig)
  press(rig, Button.decelCruise)
  camera(rig, 75)  # a different reading: new evidence, but it disagrees with the map
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.inhibit is None
  rig.sm['liveMapDataSP'].speedLimit = 75 * MPH
  assert rig.drive(STEP, 70)[1] == pytest.approx(85)  # 75 x 1.15 capped by the ceiling
  press(rig, Button.decelCruise)
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  lapse(rig)
  camera(rig, 75)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(85)
  assert rig.planner.sign_raise.event == 'confirm'


# B2: a road transition ends the hold and needs camera evidence acquired after it; an unknown road holds nothing.

def test_another_road_with_the_same_limit_does_not_carry_the_hold(rig):
  raise_now(rig)
  camera(rig, 0)
  rig.sm['liveMapDataSP'].roadName = 'Hover Street'
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:road'
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20


def test_road_change_needs_a_reading_acquired_after_the_transition(rig):
  raise_now(rig)  # the camera still reads 65 on the new road
  rig.sm['liveMapDataSP'].roadName = 'Hover Street'
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # no same-frame re-confirmation from the unchanged reading
  assert rig.planner.sign_raise.event == 'cancel:road'
  assert rig.targets(40, v_ego_mph=70) == [60.] * 40
  camera(rig, 0, fault=True)
  rig.drive(5., 70)
  camera(rig, 65)
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20  # a faulted interval is not new evidence either
  lapse(rig)
  camera(rig, 65)  # the first sign on the new road
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_road_change_back_and_forth_does_not_restore_the_hold(rig):
  raise_now(rig)
  camera(rig, 0)
  rig.sm['liveMapDataSP'].roadName = 'Hover Street'
  rig.drive(DT_MDL, 70)
  rig.sm['liveMapDataSP'].roadName = 'Ute Highway'
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20


@pytest.mark.parametrize('identity', ['', '  ', None])
def test_unknown_road_holds_nothing_and_needs_continuous_agreement(rig, identity):
  rig.sm['liveMapDataSP'].roadName = identity
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)  # agreement on every frame
  assert rig.targets(20, v_ego_mph=70) == [RAISED] * 20
  camera(rig, 0)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # the lapse that a named road holds through
  assert rig.planner.sign_raise.event == 'cancel:road'
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_road_identity_is_the_name_this_mapd_publishes():
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import road_identity
  schema = (ROOT / 'openpilot/cereal/custom.capnp').read_text()
  live_map = schema[schema.index('struct LiveMapDataSP'):]
  live_map = live_map[:live_map.index('}')]
  assert 'roadName @5 :Text;' in live_map and 'wayId' not in live_map and 'ref' not in live_map  # nothing more reliable exposed
  assert road_identity({'liveMapDataSP': SimpleNamespace(roadName=' Ute Highway ')}) == 'Ute Highway'
  assert road_identity({'liveMapDataSP': SimpleNamespace(roadName=None)}) == ''
  assert road_identity({}) == ''


def test_other_lowering_sources_still_win(rig):
  raise_now(rig)
  rig.planner.scc.vision = SimpleNamespace(output_v_target=40 * MPH, output_a_target=-1.)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(40)
  assert rig.planner.source == PlanSource.sccVision
  rig.tick()
  assert rig.planner.update_targets(rig.sm, 70 * MPH, 0., 0.)[0] == 0.  # forced zero


def test_toggle_off_mid_drive_drops_and_toggle_on_needs_a_new_agreement(rig):
  toggle_confirmation_only(rig, 2)


def test_toggle_mid_drive_under_the_always_ceiling_never_goes_above(rig):
  toggle_confirmation_only(rig, 0)


def toggle_confirmation_only(rig, ceiling):
  """Only the confirmation setting changes; the ceiling setting stays where it is. With the ceiling on Never (2) a
  target above the selection then rests on the live qualified limit alone; with Always (0) it is never above."""
  sign_raise, cap = rig.planner.sign_raise, rig.planner.set_speed_ceiling
  raise_now(rig)  # confirmation on, ceiling Never
  assert sign_raise.active and sign_raise.above_selection and cap.above_selection
  enable(rig, True, ceiling=ceiling)
  above = RAISED if ceiling == 2 else 60
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(above)
  assert sign_raise.active and sign_raise.above_selection == (ceiling == 2) and cap.above_selection == (ceiling == 2)
  enable(rig, False, ceiling=ceiling)  # confirmation off
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(above)  # Never: any live qualified limit now suffices
  assert not sign_raise.active and sign_raise.confirmed is None and not sign_raise.above_selection
  assert cap.above_selection == (ceiling == 2) and cap.mode == ceiling
  assert rig.targets(100, 70) == [above] * 100
  enable(rig, True, ceiling=ceiling)  # confirmation on again: the held agreement is gone, a new one is needed
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # the first frame on is the producer identity's first sighting
  assert not sign_raise.active and not cap.above_selection
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(above)  # the reading and the limit agree, under a continuous identity
  assert sign_raise.active and sign_raise.above_selection == (ceiling == 2) and cap.mode == ceiling


def fail_once(rig, monkeypatch):
  """One exception from camera_state on the next frame, the real function afterwards."""
  real = sign_confirmed_raise.camera_state
  calls = {'n': 0}

  def flaky(sm, now):
    calls['n'] += 1
    if calls['n'] == 1:
      raise RuntimeError('boom')
    return real(sm, now)
  monkeypatch.setattr(sign_confirmed_raise, 'camera_state', flaky)


def test_contained_failure_drops_the_raise_and_keeps_the_target(rig, monkeypatch):
  raise_now(rig)
  fail_once(rig, monkeypatch)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert not rig.planner.sign_raise.active and rig.sla.is_active and rig.planner.sign_raise.event == 'cancel:error'
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20  # R1: the reading present at the failure is inhibited
  assert rig.planner.sign_raise.inhibit == pytest.approx(65 * MPH)
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_contained_failure_keeps_the_driver_inhibition(rig, monkeypatch):
  """R1 repro: confirmed 65 with selection 60 -> 74.75; Resume -> 60, inhibited; an exception -> 60; the next frame with the
  unchanged 65 reading must stay at 60."""
  raise_now(rig)
  assert press(rig, Button.resumeCruise) == pytest.approx(60)
  assert rig.planner.sign_raise.inhibit == pytest.approx(65 * MPH)
  fail_once(rig, monkeypatch)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # the frame after the exception
  assert rig.planner.sign_raise.inhibit == pytest.approx(65 * MPH) and not rig.planner.sign_raise.active
  assert rig.targets(40, v_ego_mph=70) == [60.] * 40
  camera(rig, 75)  # new evidence: a different reading, which disagrees with the map
  assert rig.targets(5, v_ego_mph=70) == [60.] * 5 and rig.planner.sign_raise.inhibit is None
  rig.sm['liveMapDataSP'].speedLimit = 75 * MPH
  assert rig.drive(STEP, 70)[1] == pytest.approx(85)


def test_contained_failure_keeps_the_road_inhibition_and_an_unreadable_camera_needs_a_lapse(rig, monkeypatch):
  raise_now(rig)
  rig.sm['liveMapDataSP'].roadName = 'Hover Street'
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # road inhibition of the unchanged 65
  monkeypatch.setattr(sign_confirmed_raise, 'camera_state', Mock(side_effect=RuntimeError('boom')))
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # the camera cannot be read at all at the failure
  monkeypatch.undo()
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  assert rig.planner.sign_raise.inhibit is not None
  camera(rig, 75)  # a different reading alone does not re-arm an unreadable inhibition (value 0)
  rig.sm['liveMapDataSP'].speedLimit = 75 * MPH
  assert rig.targets(int(STEP / DT_MDL), v_ego_mph=70) == [60.] * int(STEP / DT_MDL)
  lapse(rig)
  camera(rig, 75)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(85)


# R2: a fault that came and went between two planner frames is in the observer's fault generation.

def test_a_fault_between_two_planner_frames_cancels(rig):
  raise_now(rig)
  state = rig.sm['carStateSP']
  state.rivianCameraFaultCount += 1  # the observer faulted and recovered between our samples: the reading is valid again
  assert state.rivianCameraLimitValid and not state.rivianCameraFault
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:fault'
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)  # the same generation again: the reading is a fresh agreement
  assert rig.planner.sign_raise.event == 'confirm'
  state.rivianCameraFaultCount += 5
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:fault'


# F1: the producer's identity (session, generation) must be continuous for the whole hold.

def test_missing_generation_metadata_cancels_and_its_return_restores_nothing(rig):
  """F1 (a) repro: an active 65 agreement with selection 60; the generation disappears, then returns as 7."""
  raise_now(rig)
  state = rig.sm['carStateSP']
  del state.rivianCameraFaultCount  # a message without the generation (an older card)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:health' and rig.planner.sign_raise.health is None
  assert rig.planner.sign_raise.inhibit == pytest.approx(65 * MPH)
  assert rig.targets(5, v_ego_mph=70) == [60.] * 5
  state.rivianCameraFaultCount = 7  # the metadata returns: first seen, nothing authorised, nothing re-established
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20  # the unchanged 65 stays inhibited
  assert rig.planner.sign_raise.health == (1, 7)
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)  # new evidence under a continuous identity
  state.rivianCameraFaultCount = 8
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:fault'


def test_a_session_without_identity_cancels_too(rig):
  raise_now(rig)
  rig.sm['carStateSP'].rivianCameraSession = 0  # the field reads 0 on a message written before it existed
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:health'
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  rig.sm['carStateSP'].rivianCameraSession = 1
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_nothing_is_acquired_without_a_producer_identity(rig):
  """A reading with no session or generation is not evidence: the raise needs an observer it can follow."""
  for strip in ('generation', 'session', 'zero'):
    lapse(rig)
    state = rig.sm['carStateSP']
    saved = (state.rivianCameraFaultCount, state.rivianCameraSession)
    camera(rig, 65)
    if strip == 'generation':
      del state.rivianCameraFaultCount
    elif strip == 'session':
      del state.rivianCameraSession
    else:
      state.rivianCameraSession = 0
    assert rig.targets(int(STEP / DT_MDL), v_ego_mph=70) == [60.] * int(STEP / DT_MDL), strip
    assert not rig.planner.sign_raise.active and rig.planner.sign_raise.event == ''
    state.rivianCameraFaultCount, state.rivianCameraSession = saved
    assert rig.targets(5, v_ego_mph=70) == [60.] * 5, strip  # the identity's return re-establishes nothing
    lapse(rig)
    camera(rig, 65)
    assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED), strip  # the identity's first appearance with nothing held is fine
    camera(rig, 75)  # a disagreeing reading drops the hold cleanly for the next round
    rig.drive(DT_MDL, 70)


def test_a_replacement_observer_cancels_a_hold(rig):
  """F1 (b) repro: a replacement observer restarts at generation 1: previous (session A, 1), replacement (session B, 1),
  sound 'none' -> the hold must not survive."""
  raise_now(rig)
  state = rig.sm['carStateSP']
  state.rivianCameraFaultCount = 1
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:fault'
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)  # a reading after a fault is a fresh agreement, generation 1 continuous
  camera(rig, 0)
  rig.drive(5 * DT_MDL, 70)
  assert rig.planner.sign_raise.active
  state.rivianCameraSession = 2  # a new observer object, its generation also 1
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:fault'
  assert rig.planner.sign_raise.health == (2, 1)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)  # a fresh agreement with the new observer
  state.rivianCameraSession = 3  # and again while the agreeing reading is present
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:fault'


def test_a_session_change_with_nothing_held_is_a_first_sighting(rig):
  camera(rig, 0)
  rig.sm['carStateSP'].rivianCameraSession = 5
  rig.drive(DT_MDL, 70)
  assert rig.planner.sign_raise.event == '' and rig.planner.sign_raise.health == (5, 0)
  lapse(rig)  # evidence under the new identity
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_the_generation_wraps_with_the_session_unchanged(rig):
  raise_now(rig)
  state = rig.sm['carStateSP']
  state.rivianCameraFaultCount = 0xFFFFFFFF
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:fault'
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)
  state.rivianCameraFaultCount = 0  # the UInt32 wrapped
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:fault'


# G1: re-arm evidence is validated before it counts.

def test_a_lapse_without_a_producer_identity_is_no_evidence(rig):
  """G1 (a) repro: confirmed 65/selection 60 -> 74.75; 'none' and the generation disappear -> 60; 2.5 s of 'none' with no
  identity; identity plus 65 return -> must not confirm."""
  raise_now(rig)
  state = rig.sm['carStateSP']
  camera(rig, 0)
  del state.rivianCameraFaultCount
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:health'
  assert rig.targets(int(LAPSE / DT_MDL), v_ego_mph=70) == [60.] * int(LAPSE / DT_MDL)
  assert rig.planner.sign_raise.none_since is None  # nothing accumulated without an identity
  state.rivianCameraFaultCount = 0
  camera(rig, 65)
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20  # the 65 under a returned identity: still inhibited
  assert rig.planner.sign_raise.inhibit == 0.  # "none" was present at the cancel: only a validated lapse re-arms
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)  # a validated lapse under a continuous identity


def test_a_gap_inside_a_lapse_resets_it_and_keeps_the_inhibition(rig):
  """G1 (b) repro: Resume -> 60; one 'none' frame; the clock advances 3 s; the same 65 returns: the gap frame is 60 and
  so is the next frame (the inhibition survives the gap)."""
  raise_now(rig)
  assert press(rig, Button.resumeCruise) == pytest.approx(60)
  camera(rig, 0)
  rig.drive(DT_MDL, 70)
  skip_time(rig, 3.0)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # the gap frame
  assert rig.planner.sign_raise.inhibit == pytest.approx(65 * MPH) and rig.planner.sign_raise.event != 'rearm'
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20  # and the frames after it
  camera(rig, 0)
  rig.drive(LAPSE / 2, 70)
  skip_time(rig, 1.0)  # a gap in the middle of a lapse resets what was accumulated
  rig.drive(LAPSE / 2 + DT_MDL, 70)
  camera(rig, 65)
  assert rig.targets(5, v_ego_mph=70) == [60.] * 5
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


@pytest.mark.parametrize('how', ['fault', 'generation', 'session', 'gap', 'no_identity'])
def test_a_different_reading_re_arms_only_with_sound_provenance(rig, how):
  raise_now(rig)
  assert press(rig, Button.resumeCruise) == pytest.approx(60)
  state = rig.sm['carStateSP']
  camera(rig, 75)  # a different valid reading, which disagrees with the 65 map
  if how == 'fault':
    camera(rig, 75, fault=True)
  elif how == 'generation':
    state.rivianCameraFaultCount += 1
  elif how == 'session':
    state.rivianCameraSession += 1
  elif how == 'gap':
    skip_time(rig, 1.0)
  else:
    state.rivianCameraSession = 0
  rig.drive(DT_MDL, 70)
  assert rig.planner.sign_raise.event != 'rearm' and rig.planner.sign_raise.inhibit == pytest.approx(65 * MPH)
  if how == 'no_identity':
    state.rivianCameraSession = 1
    camera(rig, 0)
    rig.drive(DT_MDL, 70)  # the identity's first sighting is not yet continuous
    assert rig.planner.sign_raise.inhibit == pytest.approx(65 * MPH)
  camera(rig, 75)
  rig.drive(DT_MDL, 70)  # the frame after: provenance is continuous again
  assert rig.planner.sign_raise.event == 'rearm' and rig.planner.sign_raise.inhibit is None
  rig.sm['liveMapDataSP'].speedLimit = 75 * MPH
  assert rig.drive(STEP, 70)[1] == pytest.approx(85)


def test_a_lapse_with_a_fault_or_identity_change_in_it_restarts(rig):
  raise_now(rig)
  assert press(rig, Button.resumeCruise) == pytest.approx(60)
  state = rig.sm['carStateSP']
  for disturb in ('fault', 'generation', 'session'):
    camera(rig, 0)
    rig.drive(LAPSE / 2, 70)
    if disturb == 'fault':
      camera(rig, 0, fault=True)
      rig.drive(DT_MDL, 70)
      camera(rig, 0)
    elif disturb == 'generation':
      state.rivianCameraFaultCount += 1
    else:
      state.rivianCameraSession += 1
    rig.drive(LAPSE / 2 + DT_MDL, 70)
    camera(rig, 65)
    assert rig.targets(5, v_ego_mph=70) == [60.] * 5, disturb
    assert rig.planner.sign_raise.inhibit == pytest.approx(65 * MPH), disturb
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


# F2: the measured speed must be live (alive, valid, fresh, finite) before an agreement is acquired or continued.

def break_car_state(rig, how):
  if how == 'missing':
    rig.measured_speed_patch = lambda sm_, now: rig.real_measured_speed({'carState': SimpleNamespace()}, now)
  elif how == 'nan':
    rig.measured_speed_patch = lambda sm_, now: float('nan')
  elif how == 'dead':
    rig.liveness = ('alive', False)
  elif how == 'invalid':
    rig.liveness = ('valid', False)
  elif how == 'stale':
    rig.liveness = ('stale', 2.0)


@pytest.fixture
def unhealthy(rig, monkeypatch):
  """A rig whose carState can be broken in a named way, applied every frame."""
  real_update = rig.planner.sign_raise.update
  rig.real_measured_speed = sign_confirmed_raise.measured_speed
  rig.liveness = None
  rig.measured_speed_patch = None

  def update(sm, *args, **kwargs):
    if rig.liveness is not None:
      kind, value = rig.liveness
      if kind == 'stale':
        sm.recv_time['carState'] = rig.now - value
      else:
        getattr(sm, kind)['carState'] = value
    monkeypatch.setattr(sign_confirmed_raise, 'measured_speed', rig.measured_speed_patch or rig.real_measured_speed)
    return real_update(sm, *args, **kwargs)
  monkeypatch.setattr(rig.planner.sign_raise, 'update', update)
  return rig


@pytest.mark.parametrize('how', ['missing', 'nan', 'dead', 'invalid', 'stale'])
def test_acquisition_needs_a_live_measured_speed(unhealthy, how):
  rig = unhealthy
  break_car_state(rig, how)
  camera(rig, 65)
  assert rig.targets(int(STEP / DT_MDL), v_ego_mph=70) == [60.] * int(STEP / DT_MDL)
  assert not rig.planner.sign_raise.active and rig.planner.sign_raise.inhibit is None


@pytest.mark.parametrize('how', ['dead', 'invalid', 'stale', 'nan'])
def test_a_hold_cancels_when_the_car_state_goes_unhealthy(unhealthy, how):
  rig = unhealthy
  raise_now(rig)
  camera(rig, 0)
  rig.drive(5 * DT_MDL, 70)
  break_car_state(rig, how)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:speed' and rig.planner.sign_raise.inhibit == 0.
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20
  rig.liveness = rig.measured_speed_patch = None
  rig.sm.alive['carState'] = rig.sm.valid['carState'] = True
  camera(rig, 65)  # healthy again, but the cancel inhibited "none": a reading needs a real lapse first
  assert rig.targets(5, v_ego_mph=70) == [60.] * 5
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


def test_a_dead_car_state_reading_zero_does_not_keep_a_hold(unhealthy):
  """F2 repro: a dead and invalid carState with speed 0 kept the hold and counted zero travel."""
  rig = unhealthy
  raise_now(rig)
  camera(rig, 0)
  rig.sm['carState'].vEgo = 0.
  rig.liveness = ('alive', False)
  rig.sm.valid['carState'] = False
  assert rig.drive(DT_MDL, 0)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:speed'


def test_startup_and_normal_operation_are_unaffected(rig):
  """The first frames after the toggle comes on, with the car's messages live, acquire at once."""
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED) and rig.planner.sign_raise.event == 'confirm'
  camera(rig, 0)
  assert rig.targets(100, v_ego_mph=70) == [RAISED] * 100  # 5 s at 20 Hz, a lapse held
  assert rig.planner.sign_raise.distance == pytest.approx(70 * MPH * 100 * DT_MDL, rel=1e-6)


def test_measured_speed_needs_a_live_message():
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import measured_speed
  sm = Messages({'carState': SimpleNamespace(vEgo=20.)}, now=100.)
  assert measured_speed(sm, 100.) == 20. and measured_speed(sm, 101.) == 20.
  assert np.isnan(measured_speed(sm, 102.))  # stale
  sm.valid['carState'] = False
  assert np.isnan(measured_speed(sm, 100.))
  sm.valid['carState'], sm.alive['carState'] = True, False
  assert np.isnan(measured_speed(sm, 100.))
  assert np.isnan(measured_speed({}, 100.))


# R3: the hold distance is the measured speed times the elapsed monotonic time; it fails closed, never open.

def skip_time(rig, seconds):
  rig.frame += int(round(seconds / DT_MDL))  # the next tick lands this much later


def test_distance_is_measured_speed_times_elapsed_time(rig):
  raise_now(rig)
  camera(rig, 0)
  rig.drive(DT_MDL, 70)
  assert rig.planner.sign_raise.distance == pytest.approx(70 * MPH * DT_MDL, rel=1e-6)
  skip_time(rig, 0.3)
  rig.drive(DT_MDL, 70)  # 0.35 s elapsed, under the gap bound
  assert rig.planner.sign_raise.distance == pytest.approx(70 * MPH * (DT_MDL + 0.35), rel=1e-6) and rig.planner.sign_raise.active


def test_reviewer_gap_repro_drops_the_hold_instead_of_holding(rig):
  """7,990 m into the hold the clock advances 1.05 s at 30 m/s: the old code counted 1.5 m and held; now the travel is
  unaccounted and the hold is dropped, with the reading present inhibited."""
  raise_now(rig)
  camera(rig, 0)
  rig.planner.sign_raise.distance = 7990.
  skip_time(rig, 1.0)
  assert rig.drive(DT_MDL, 30. / MPH)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:gap' and rig.planner.sign_raise.inhibit == 0.
  camera(rig, 65)
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20  # the lapse before the reading was too short
  lapse(rig)
  camera(rig, 65)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(RAISED)


@pytest.mark.parametrize('gap', [0.55, 2.0, 30.])
def test_an_unaccounted_gap_between_updates_drops_the_hold(rig, gap):
  raise_now(rig)
  skip_time(rig, gap)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)  # even with the agreeing reading still present
  assert rig.planner.sign_raise.event == 'cancel:gap'
  assert rig.targets(20, v_ego_mph=70) == [60.] * 20


@pytest.mark.parametrize('speed', [float('nan'), float('inf'), None, 'unavailable'])
def test_a_nonfinite_or_unavailable_speed_drops_the_hold(rig, monkeypatch, speed):
  raise_now(rig)
  real = sign_confirmed_raise.measured_speed
  if speed == 'unavailable':
    monkeypatch.setattr(sign_confirmed_raise, 'measured_speed', lambda sm, now: real({}, now))
  else:
    monkeypatch.setattr(sign_confirmed_raise, 'measured_speed', lambda sm, now: float('nan') if speed is None else speed)
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert rig.planner.sign_raise.event == 'cancel:speed' and rig.targets(20, v_ego_mph=70) == [60.] * 20


def test_measured_speed_validation():
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import measured_speed
  live = lambda cs: Messages({'carState': cs}, now=100.)  # noqa: E731
  assert np.isnan(measured_speed({}, 100.))
  assert np.isnan(measured_speed(live(SimpleNamespace()), 100.))
  assert np.isnan(measured_speed(live(SimpleNamespace(vEgo='fast')), 100.))
  assert np.isnan(measured_speed(live(SimpleNamespace(vEgo=float('inf'))), 100.))
  assert measured_speed(live(SimpleNamespace(vEgo=-3.)), 100.) == -3.


def test_reverse_travel_counts_by_magnitude(rig, monkeypatch):
  raise_now(rig)
  camera(rig, 0)
  monkeypatch.setattr(sign_confirmed_raise, 'measured_speed', lambda sm, now: -20.)
  rig.drive(DT_MDL, 70)
  assert rig.planner.sign_raise.distance == pytest.approx(20. * DT_MDL) and rig.planner.sign_raise.active
  rig.planner.sign_raise.distance = MAX_HOLD_DISTANCE - 0.5
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60) and rig.planner.sign_raise.event == 'cancel:distance'


def test_the_planner_speed_argument_is_not_the_distance_source(rig):
  """The distance comes from carState.vEgo, not from the speed the planner was handed."""
  raise_now(rig)
  camera(rig, 0)
  rig.sm['carState'].vEgo = 0.
  rig.drive(DT_MDL, 70)
  original = rig.planner.sign_raise.distance
  rig.drive = lambda seconds, v, **kw: MessageRig.drive(rig, seconds, v, **kw)  # the rig sets vEgo from v each call
  rig.drive(DT_MDL, 70)
  assert rig.planner.sign_raise.distance == pytest.approx(original + 70 * MPH * DT_MDL)


def schedule(rig, readings):
  """Per-frame (target, source, a_target, assist state) over a schedule with the camera as given."""
  trace = []
  for mph, limit, selection, seconds, engaged in [(0, 65, 60, LAPSE, True), (65, 65, 60, STEP, True), (65, 65, 60, 1., True), (0, 65, 60, 1., True),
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
  assert 'rivianCameraFault @9 :Bool;' in schema_text and 'rivianCameraFaultCount @10 :UInt32;' in schema_text
  assert 'rivianCameraSession @11 :UInt32;' in schema_text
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


# NB1: the map-source guard. A qualified limit from any other source (the car's own sign field) never confirms.

def test_a_qualified_non_map_source_limit_never_confirms(rig):
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Policy
  rig.sla.params.put('SpeedLimitPolicy', int(Policy.combined))
  rig.planner.resolver.policy = int(Policy.combined)
  rig.sm['liveMapDataSP'].speedLimitValid = False  # no map limit: the car source carries the same 65
  rig.sm['carStateSP'].speedLimit = 65 * MPH
  lapse(rig, 55)
  assert rig.planner.fresh_limit.applied is not None and rig.planner.fresh_limit.applied[0] != sign_confirmed_raise.SpeedLimitSource.map
  camera(rig, 65)
  assert rig.targets(40, v_ego_mph=55) == [60.] * 40  # exact agreement with a car-source limit: the selection still caps
  assert not rig.planner.sign_raise.active and rig.planner.sign_raise.event == ''
  rig.sm['liveMapDataSP'].speedLimitValid = True  # the map source takes over with the same value: the agreement is now map-backed
  rig.sm['carStateSP'].speedLimit = 0.
  assert rig.drive(STEP, 55)[1] == pytest.approx(RAISED)
  assert rig.planner.fresh_limit.applied[0] == sign_confirmed_raise.SpeedLimitSource.map


def mici_update_state(rig, assist):
  """Run the comma four HUD's production _update_state over a stub renderer with raylib and the widgets stubbed out."""
  from .test_pr50_review_r1 import method
  from openpilot.selfdrive.ui.sunnypilot.onroad.camera_limit import camera_limit_speed
  from openpilot.selfdrive.ui.sunnypilot.onroad.speed_limit_sign import sign_state
  from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import SelectionTracker, long_control_active, target_line
  from openpilot.selfdrive.ui.sunnypilot.onroad.sla_target import sla_target_display
  # the final-limiter explanation as the full planner publishes it: the effective base target and the cap that set it
  rig.sm['longitudinalPlanSP'] = SimpleNamespace(speedLimit=SimpleNamespace(assist=assist), finalLimiter=SimpleNamespace(
    baseTarget=float(rig.planner.output_v_target), baseSource=int(rig.planner.source)))
  rig.sm.alive['longitudinalPlanSP'] = rig.sm.valid['longitudinalPlanSP'] = True
  # openpilot longitudinal actively commanding; the planner frame logged well after the selection last changed
  # selfdrived active, keeping the driving profile the planner reads from the same message
  previous = rig.sm.get('selfdriveState')
  rig.sm['selfdriveState'] = SimpleNamespace(active=True, **({'personality': previous.personality} if hasattr(previous, 'personality') else {}))
  rig.sm['carControl'].longActive = True
  rig.sm['carState'].cruiseState = SimpleNamespace(enabled=True)
  for service in ('carState', 'selfdriveState', 'carControl'):
    rig.sm.alive[service] = rig.sm.valid[service] = True
  rig.sm.logMonoTime = {'carState': 10**9, 'longitudinalPlanSP': 2 * 10**9}
  ui_state = SimpleNamespace(sm=rig.sm, is_metric=False, received_since_started=lambda _s: True, engaged=True)
  namespace = {'rl': SimpleNamespace(get_time=lambda: 1.), 'ui_state': ui_state, 'target_line': target_line, 'sla_target_display': sla_target_display,
               'long_control_active': long_control_active, 'camera_limit_speed': camera_limit_speed, 'sign_state': sign_state,
               'lateral_mode': SimpleNamespace(update=lambda: None, wheel_tint=None), 'MODEL_OFF_COLOR': 'off', 'REFUSED_COLOR': 'red',
               'REFUSED_LABEL': 'NO MAP', 'MODEL_ACTIVE_COLOR': 'amber', 'UNKNOWN_MAP_LABEL': 'MAP?',
               'model_map_warning': lambda *a: False, 'model_map_unknown': lambda *a: False, 'model_has_speed': lambda *a: False,
               '__class__': type('Base', (), {'_update_state': lambda self: None})}

  class Base:
    def _update_state(self):
      pass
  namespace['super'] = lambda: Base()
  hud_path = 'openpilot/selfdrive/ui/sunnypilot/mici/onroad/hud_renderer.py'
  update = method(hud_path, 'HudRendererSP', '_update_state', namespace)
  log_fault = method(hud_path, 'HudRendererSP', '_log_hud_exception', namespace)
  # the base read the driver's selection from carState.vCruiseCluster, in km/h
  renderer = SimpleNamespace(set_speed=rig.set_speed * MPH * CV.MS_TO_KPH, is_cruise_set=True, set_speed_label=None, _engaged=True,
                             set_speed_target=None, _set_speed_changed_time=0., _set_speed_held_time=float('-inf'), _selection=SelectionTracker(),
                             blind_spot_indicators=SimpleNamespace(update=lambda: None), lane_centering_indicator=SimpleNamespace(update=lambda: None),
                             model_speed_button=SimpleNamespace(refresh=lambda: None, visible=lambda: False, model_on=False), _sp_engaged=True)
  renderer._log_hud_exception = lambda context: log_fault(renderer, context)
  update(renderer)
  return renderer


def test_mici_set_speed_box_keeps_the_selection_and_shows_the_target(rig):
  """The comma four's big set-speed number is always the driver's selection; the planner's target goes on its own line."""
  raise_now(rig)
  assist = published(rig)
  renderer = mici_update_state(rig, assist)
  assert renderer.set_speed == pytest.approx(60 * MPH * CV.MS_TO_KPH) and renderer.set_speed_label is None and renderer.is_cruise_set
  # the confirmed limit and the planner's published target (limit plus offset), above the selection: a yellow raise
  assert (renderer.set_speed_target.text, renderer.set_speed_target.applies) == ('SIGN 65 (75)', True)
  assert renderer._set_speed_held_time == 1.  # the box stays up while the target differs
  assert renderer._set_speed_changed_time == 0.  # without touching the set-speed-changed time (the MAX-box tap waits on it)
  assert assist.vTarget / MPH == pytest.approx(RAISED)  # the planner's target stays offset-inclusive
  rig.set_speed = 80
  camera(rig, 0)
  rig.drive(DT_MDL, 70)
  renderer = mici_update_state(rig, published(rig))  # adopted below the selection: the box reads 80, the sign caps at 75
  assert renderer.set_speed == pytest.approx(80 * MPH * CV.MS_TO_KPH) and renderer.set_speed_label is None
  assert (renderer.set_speed_target.text, renderer.set_speed_target.applies) == ('SIGN 65 (75)', True)
  camera(rig, 75)  # a different reading: no confirmation, the Assist target still caps the selection
  rig.drive(DT_MDL, 70)
  renderer = mici_update_state(rig, published(rig))
  assert renderer.set_speed == pytest.approx(80 * MPH * CV.MS_TO_KPH) and renderer.set_speed_label is None
  assert (renderer.set_speed_target.text, renderer.set_speed_target.applies) == ('LIMIT 65 (75)', True)
  assert rig.planner.output_v_target == pytest.approx(RAISED * MPH)
  rig.set_speed = 75  # 74.75 still caps a 75 selection, if only by a quarter mph: yellow, with the target it applies
  rig.drive(DT_MDL, 70)
  line = mici_update_state(rig, published(rig)).set_speed_target
  assert (line.text, line.applies) == ('LIMIT 65 (75)', True)
  rig.set_speed = 74  # below the offset target: the planner aims for the selection itself, so the limit shows neutral
  rig.drive(DT_MDL, 70)
  line = mici_update_state(rig, published(rig)).set_speed_target
  assert (line.text, line.applies) == ('LIMIT 65', False)


@pytest.mark.parametrize('set_kph, expected', [
  (74.0, ('SIGN 40 (46)', True)),  # 46 mph stored as 74.0 km/h (45.98 mph): 40 + 15% raises it by 0.02 mph, and says so
  (75.6, ('SIGN 40 (46)', True)),  # 47 mph (46.98): the confirmed 46 caps it
  (72.4, ('SIGN 40 (46)', True)),  # 45 mph (44.99): a raise
  (74.03, ('SIGN 40', False)),  # a selection that is exactly 46.0 mph: the planner aims for it, the sign shows neutral
], ids=['46', '47', '45', 'exact-46'])
def test_mici_line_for_a_sign_confirmed_limit_near_the_selection(rig, set_kph, expected):
  """A confirmed 40 mph sign at +15% (46 mph) around a 46 mph selection, through the real planner and the HUD update: the
  numbers are the published limit and target, yellow while the target differs from the selection at all."""
  from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import speed_value
  rig.set_speed = (46 * MPH * CV.MS_TO_KPH if set_kph == 74.03 else set_kph) * CV.KPH_TO_MS / MPH
  rig.sm['liveMapDataSP'].speedLimit = 40 * MPH
  rig.drive(STEP, 45)
  camera(rig, 40)
  rig.drive(STEP, 45)
  assist = published(rig)
  line = mici_update_state(rig, assist).set_speed_target
  assert (line.text, line.applies) == expected
  assert line.limit == speed_value(assist.appliedLimit, False) == 40 and line.value == speed_value(rig.planner.output_v_target, False)
  assert assist.signConfirmed and rig.planner.output_v_target == pytest.approx(46 * MPH)  # 40 + 15%: a cap, a raise or the selection
