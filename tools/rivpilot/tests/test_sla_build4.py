"""Build-4 selection ceiling, qualification, provenance and approach contract."""
from types import SimpleNamespace

import pytest

from .test_sla import MessageRig, MPH, STEP, DT_MDL, LimitSource, PlanSource, speed_limit_assist
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import FreshLimit


@pytest.fixture
def rig():
  r = MessageRig('setUp')
  r.setUp()
  yield r
  r.doCleanups()


@pytest.mark.parametrize('selection,limit,expected', [(40, 65, 40), (80, 45, 51.75), (90, 85, 85)])
def test_qualified_target_ceiling(rig, selection, limit, expected):
  rig.set_speed = selection
  rig.sm['liveMapDataSP'].speedLimit = limit * MPH
  assert rig.drive(STEP, 50)[1] == pytest.approx(expected)


def test_no_limit_uses_selection(rig):
  rig.set_speed = 60
  rig.sm['liveMapDataSP'].speedLimitValid = False
  assert rig.drive(STEP, 30)[1] == pytest.approx(60)


@pytest.mark.parametrize('button', [speed_limit_assist.ButtonType.accelCruise, speed_limit_assist.ButtonType.decelCruise,
                                    speed_limit_assist.ButtonType.setCruise, speed_limit_assist.ButtonType.resumeCruise])
def test_buttons_keep_assist_and_ceiling(rig, button):
  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 50)
  rig.sm['carState'].buttonEvents = [SimpleNamespace(type=button, pressed=False)]
  rig.set_speed = 40
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(40)
  assert rig.sla.is_active
  rig.set_speed = 80
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(51.75)


def test_loss_retention_cannot_exceed_selection(rig):
  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 50)
  rig.freeze()
  assert rig.drive(STEP, 50)[1] == pytest.approx(51.75)
  rig.set_speed = 40
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(40)
  rig.set_speed = 80
  assert rig.drive(DT_MDL, 50)[1] <= 51.75


def test_sla_cruise_tie_keeps_cap_source(rig):
  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 60)
  assert rig.planner.source == PlanSource.speedLimitAssist
  assert rig.planner.output_a_target == 0.  # No approach distance: preserve acceleration continuity.


def test_offset_change_requires_full_qualification(rig):
  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 50)
  rig.planner.resolver.offset_value = 20
  rig.planner.resolver.params.put("SpeedLimitValueOffset", "20")
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(51.75)
  assert rig.drive(STEP, 50)[1] == pytest.approx(54)


def test_negative_offset_read(rig):
  rig.planner.resolver.params.put('SpeedLimitValueOffset', '-15')
  rig.planner.resolver.frame = 0
  rig.planner.resolver.update_params()
  assert rig.planner.resolver.offset_value == -15


def test_forced_zero_preserves_retained_target():
  fresh = FreshLimit()
  fresh.last_target = 20
  sla = SimpleNamespace(is_active=True)
  assert fresh.cruise_target(sla, 0) == 0
  assert fresh.last_target == 20


def test_distance_acceleration_used(rig):
  sla = rig.sla
  sla.state = speed_limit_assist.SpeedLimitAssistState.adapting
  sla.v_ego, sla._speed_limit_final_last, sla._distance = 25., 20., 200.
  assert sla.get_a_target_from_control() == pytest.approx(-0.5625)


def test_lower_limit_approach_includes_offset_and_hold(rig):
  resolver = rig.planner.resolver
  resolver.v_ego = 30.
  resolver.offset_type = 1  # fixed, metric
  resolver.is_metric = True
  resolver.offset_value = -18  # 5 m/s below the sign
  rig.sm['liveMapDataSP'].speedLimitAheadDistance = 250.
  resolver._calculate_map_data_limits(rig.sm, 30., 25.)
  # Braking to 20 m/s needs 250 m plus the two-second qualification lead.
  assert resolver.limit_solutions[LimitSource.map] == pytest.approx(25.)
  assert resolver.distance_solutions[LimitSource.map] == pytest.approx(250.)


def test_increased_limit_is_not_anticipated(rig):
  resolver = rig.planner.resolver
  resolver.v_ego = 35.
  rig.sm['liveMapDataSP'].speedLimitAheadDistance = 1.
  resolver._calculate_map_data_limits(rig.sm, 20., 30.)
  assert resolver.limit_solutions[LimitSource.map] == pytest.approx(20.)


@pytest.mark.parametrize('metric,stale,label', [(False, False, 'LIMIT 45'), (True, False, 'LIMIT 72'),
                                               (False, True, 'LIMIT 45 STALE')])
def test_hud_effective_target_and_sign(rig, metric, stale, label):
  from openpilot.selfdrive.ui.sunnypilot.onroad.sla_target import sla_target_display
  assist = SimpleNamespace(effectiveTargetValid=True, vTarget=40 * MPH, appliedLimit=45 * MPH, stale=stale)
  rig.sm['longitudinalPlanSP'] = SimpleNamespace(speedLimit=SimpleNamespace(assist=assist))
  rig.sm.alive['longitudinalPlanSP'] = rig.sm.valid['longitudinalPlanSP'] = True
  assert sla_target_display(rig.sm, True, True, metric) == (40 * MPH, label, stale, False)
  assert sla_target_display(rig.sm, True, False, metric) is None
  rig.sm.alive['longitudinalPlanSP'] = False
  assert sla_target_display(rig.sm, True, True, metric) is None


def test_limit_increase_preserves_other_caps(rig):
  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = 25 * MPH
  rig.drive(STEP, 40)
  rig.planner.scc.vision = SimpleNamespace(output_v_target=15 * MPH, output_a_target=-2.)
  rig.sm['liveMapDataSP'].speedLimit = 65 * MPH
  assert rig.drive(STEP, 40)[1] == pytest.approx(15)
  assert rig.planner.output_a_target == -2.
  rig.tick()
  assert rig.planner.update_targets(rig.sm, 40 * MPH, 0., 0.)[0] == 0.


def test_hud_publication_tracks_grace_loss_and_selection(rig):
  from unittest.mock import Mock
  rig.sm.all_checks = lambda **kwargs: True
  for component in (rig.planner.scc.vision, rig.planner.scc.map, rig.planner.scc.curve):
    component.state = 0
    component.is_enabled = component.is_active = False
    component.current_lat_acc = component.max_pred_lat_acc = component.lat_accel_target = 0.
  rig.planner.scc.governor.load = rig.planner.scc.governor.ceiling = 0.
  rig.planner.scc.governor.is_active = False
  rig.planner.e2e_alerts_helper = SimpleNamespace(green_light_alert=False, lead_depart_alert=False)

  def published():
    pm = Mock()
    rig.planner.publish_longitudinal_plan_sp(rig.sm, pm)
    return pm.send.call_args.args[1].longitudinalPlanSP.speedLimit.assist

  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 50)
  assert published().effectiveTargetValid
  assert not published().stale
  rig.freeze()
  rig.drive(DT_MDL, 50)
  assert published().stale  # persistent from first grace frame, before the loss chime
  rig.drive(STEP, 50)
  rig.set_speed = 30
  rig.drive(DT_MDL, 50)
  assist = published()
  assert assist.vTarget / MPH == pytest.approx(30)
  assert assist.heldTarget / MPH == pytest.approx(30)
  assert assist.appliedLimit / MPH == pytest.approx(45)
  assert assist.stale
  rig.drive(DT_MDL, 50, engaged=False)
  assert not published().effectiveTargetValid


def test_selection_increase_during_loss_grace_cannot_raise_target(rig):
  rig.set_speed = 40
  rig.sm['liveMapDataSP'].speedLimit = 65 * MPH
  rig.drive(STEP, 50)
  rig.freeze()
  rig.set_speed = 80
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(74.75)
  assert rig.drive(STEP, 50)[1] == pytest.approx(74.75)
  rig.mapd_publishing = True
  assert rig.drive(1., 50)[1] == pytest.approx(74.75)
  assert rig.drive(STEP, 50)[1] == pytest.approx(74.75)


def test_enabling_assist_after_loss_cannot_authorize_a_stale_limit(rig):
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode
  rig.set_speed = 80
  rig.sla.enabled = False
  rig.sla.params.put('SpeedLimitMode', int(Mode.warning))
  rig.sla.frame = 0
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 50)
  rig.freeze()
  rig.sla.params.put('SpeedLimitMode', int(Mode.assist))
  rig.sla.frame = 0
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(80)
  assert rig.drive(STEP, 50)[1] == pytest.approx(80)
  rig.mapd_publishing = True
  assert rig.drive(STEP, 50)[1] == pytest.approx(51.75)


@pytest.mark.parametrize('loss_duration', [DT_MDL, STEP])
def test_loss_keeps_original_authorization_when_selection_moves_down_then_up(rig, loss_duration):
  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 50)
  rig.freeze()
  rig.drive(loss_duration, 50)
  rig.set_speed = 40
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(40)
  rig.set_speed = 80
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(51.75)
