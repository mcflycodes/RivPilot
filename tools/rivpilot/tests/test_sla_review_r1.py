"""Review regressions: bounded approach braking and limit-derived authority."""
from types import SimpleNamespace
from unittest import mock

import pytest

from .test_sla import MessageRig, MPH, STEP, DT_MDL, LimitSource, PlanSource, speed_limit_assist
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import OffsetType


@pytest.fixture
def rig():
  r = MessageRig('setUp')
  r.setUp()
  yield r
  r.doCleanups()


@pytest.mark.parametrize('phase,ego', [('grace', 60), ('hold', 51.75), ('hold', 45), ('sign', 80), ('acquire', 60)])
def test_no_distance_or_lost_data_preserves_acceleration(rig, phase, ego):
  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  if phase == 'acquire':
    rig.sm['liveMapDataSP'].speedLimitValid = False
    rig.drive(STEP, ego)
    assert rig.sla.output_a_target == 0.
    rig.sm['liveMapDataSP'].speedLimitValid = True
  if phase == 'grace':
    rig.sm['liveMapDataSP'].speedLimit = 65 * MPH
    rig.sm['liveMapDataSP'].speedLimitAheadValid = True
    rig.sm['liveMapDataSP'].speedLimitAhead = 45 * MPH
    rig.sm['liveMapDataSP'].speedLimitAheadDistance = 30.
  rig.drive(STEP, ego)
  if phase in ('grace', 'hold'):
    rig.freeze()
    rig.drive(DT_MDL if phase == 'grace' else STEP, ego)
  assert rig.sla.output_a_target == 0.
  assert rig.planner.output_a_target == 0.


@pytest.mark.parametrize('distance', [1., 30.])
def test_approach_acceleration_never_below_rivian_floor(rig, distance):
  sla = rig.sla
  sla.state = speed_limit_assist.SpeedLimitAssistState.adapting
  sla.v_ego, sla._speed_limit_final_last, sla._distance = 30., 20., distance
  assert sla.get_a_target_from_control() == pytest.approx(-1.2)


@pytest.mark.parametrize('sign,offset_type', [(25., OffsetType.fixed), (30., OffsetType.fixed), (15., OffsetType.percentage)])
def test_negative_offset_cannot_create_stop_target(rig, sign, offset_type):
  res = rig.planner.resolver
  res.offset_type, res.offset_value, res.is_metric = offset_type, -30, False
  res.params.put('SpeedLimitOffsetType', int(offset_type))
  res.params.put('SpeedLimitValueOffset', -30)
  rig.set_speed = 80
  rig.sm['liveMapDataSP'].speedLimit = sign * MPH
  expected = min(sign * MPH, speed_limit_assist.LIMIT_MIN_SPEED)
  assert rig.drive(STEP, 60)[1] * MPH == pytest.approx(expected)
  assert res.speed_limit_final == pytest.approx(expected)
  rig.freeze()
  assert rig.drive(STEP, 60)[1] * MPH == pytest.approx(expected)


def test_stalk_bound_frames_keep_cruise_source(rig):
  rig.sm['liveMapDataSP'].speedLimit = 65 * MPH
  assert rig.drive(STEP, 60, 40)[1] == pytest.approx(40)
  assert rig.planner.source == PlanSource.cruise
  assert rig.sla.output_v_target / MPH == pytest.approx(74.75)
  rig.freeze()
  assert rig.drive(STEP, 60)[1] == pytest.approx(40)
  assert rig.planner.source == PlanSource.cruise
  assert rig.drive(DT_MDL, 60, 80)[1] == pytest.approx(74.75)
  assert rig.planner.source == PlanSource.speedLimitAssist


def test_resume_qualified_cap_applies_on_first_frame(rig):
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 60, 80, engaged=False)
  rig.sm['carState'].buttonEvents = [SimpleNamespace(type=speed_limit_assist.ButtonType.resumeCruise, pressed=False)]
  for _ in range(11):
    assert rig.drive(DT_MDL, 60)[1] == pytest.approx(51.75)
    assert rig.planner.source == PlanSource.speedLimitAssist


def test_unknown_current_limit_can_anticipate_lower_sign(rig):
  res = rig.planner.resolver
  res.v_ego = 30.
  rig.sm['liveMapDataSP'].speedLimitAheadDistance = 50.
  res._calculate_map_data_limits(rig.sm, 0., 20.)
  assert res.limit_solutions[LimitSource.map] == 20.
  assert res.distance_solutions[LimitSource.map] == 50.


def test_ahead_offset_floor_applies_to_braking_distance(rig):
  res = rig.planner.resolver
  res.v_ego, res.offset_type, res.offset_value, res.is_metric = 20., OffsetType.fixed, -30, False
  # 230 m is inside the old stop-target lookahead (240 m), outside the safe floor's lookahead (~205 m).
  rig.sm['liveMapDataSP'].speedLimitAheadDistance = 230.
  res._calculate_map_data_limits(rig.sm, 30., 25 * MPH)
  assert res.limit_solutions[LimitSource.map] == 30.


@pytest.mark.parametrize('target', [0., -1., float('nan'), float('inf')])
def test_hud_hides_nonpositive_or_invalid_target(rig, target):
  from openpilot.selfdrive.ui.sunnypilot.onroad.sla_target import sla_target_display
  assist = SimpleNamespace(effectiveTargetValid=True, vTarget=target, appliedLimit=20., stale=False)
  rig.sm['longitudinalPlanSP'] = SimpleNamespace(speedLimit=SimpleNamespace(assist=assist))
  rig.sm.alive['longitudinalPlanSP'] = rig.sm.valid['longitudinalPlanSP'] = True
  assert sla_target_display(rig.sm, True, True, False) is None


def test_main_planner_loss_hold_does_not_seed_braking(rig, monkeypatch):
  from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup, Source
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 51.75, 80)
  rig.freeze()
  rig.drive(STEP, 51.75)
  actual_update = LongitudinalPlannerSP.update_targets
  planner, sm = _setup(monkeypatch, False, lead=0.)
  monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets', actual_update)
  for name in ('sla', 'resolver', 'scc', 'fresh_limit', 'events_sp'):
    setattr(planner, name, getattr(rig.planner, name))
  for name in ('carControl', 'carStateSP', 'liveMapDataSP', 'gpsLocation'):
    sm[name] = rig.sm[name]
  sm.alive, sm.valid, sm.recv_time = rig.sm.alive, rig.sm.valid, rig.sm.recv_time
  sm['carState'].vCruise = sm['carState'].vCruiseCluster = 80 * MPH * 3.6
  sm['carState'].vEgo = planner.v_desired_filter.x = 51.75 * MPH
  planner.mpc.source = Source.cruise
  with mock.patch.object(planner.mpc, 'set_cur_state', wraps=planner.mpc.set_cur_state) as initial:
    planner.update(sm)
  assert initial.call_args.args[1] == pytest.approx(0., abs=.01)
  assert planner.output_a_target == pytest.approx(0., abs=.05)


def test_sla_source_drives_guard_limit_evidence(rig, monkeypatch):
  """Real SLA arbitration -> main planner -> guard -> capnp publication, including stalk tap-down."""
  from openpilot.cereal import custom
  from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup, Source
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import speed_guard as sg
  rig.sm['liveMapDataSP'].speedLimit = 65 * MPH
  rig.drive(STEP, 40, 60)
  actual_update = LongitudinalPlannerSP.update_targets
  planner, sm = _setup(monkeypatch, False, lead=0.)
  monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets', actual_update)
  for name in ('sla', 'resolver', 'scc', 'fresh_limit', 'events_sp'):
    setattr(planner, name, getattr(rig.planner, name))
  for name in ('carControl', 'carStateSP', 'liveMapDataSP', 'gpsLocation'):
    sm[name] = rig.sm[name]
  sm.alive, sm.valid, sm.recv_time = rig.sm.alive, rig.sm.valid, rig.sm.recv_time

  def frame(selection, ego):
    rig.drive(DT_MDL, ego, selection)
    sm['carState'].vCruise = sm['carState'].vCruiseCluster = selection * MPH * 3.6
    sm['carState'].vEgo = planner.v_desired_filter.x = ego * MPH
    planner.mpc.source = Source.cruise
    planner.update(sm)
    wire = custom.LongitudinalPlanSP.new_message()
    planner.final_limiter.publish(wire.finalLimiter)
    planner.guard.publish(wire.speedGuard)
    return wire

  frame(60, 40)
  wire = frame(40, 40)  # A falling stalk target is not a limit transition.
  assert rig.sla.is_active
  assert isinstance(planner.source, int)
  assert planner.source == PlanSource.cruise
  assert wire.finalLimiter.baseSource.raw == PlanSource.cruise
  assert sg.Reason.LIMIT_TRANSITION not in planner.guard.reasons
  assert sg.Reason.CURVE_CAP not in planner.guard.reasons

  frame(80, 40)
  rig.sm['liveMapDataSP'].speedLimit = 25 * MPH
  rig.drive(STEP, 24, 80)
  for _ in range(40):
    wire = frame(80, 24)
    assert planner.source == PlanSource.speedLimitAssist
    assert wire.finalLimiter.baseSource.raw == PlanSource.speedLimitAssist
    assert wire.finalLimiter.baseTarget / MPH == pytest.approx(28.75, abs=1e-4)
    assert sg.Reason.LIMIT_TRANSITION in planner.guard.reasons
    assert not wire.speedGuard.alert
    assert planner.sla.output_a_target == pytest.approx(planner.sla.a_ego)
    assert planner.sla.output_a_target >= -1.2

  wire = frame(20, 20)  # Stalk binding also revokes an in-flight limit explanation.
  assert planner.source == PlanSource.cruise
  assert sg.Reason.LIMIT_TRANSITION not in planner.guard.reasons
  assert not wire.speedGuard.alert
