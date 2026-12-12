"""Driver speed-up releases stale authority; live signs still cap and fresh data re-caps."""
from types import SimpleNamespace
from unittest import mock

import pytest

from .test_sla import MessageRig, MPH, STEP, DT_MDL, speed_limit_assist
from openpilot.cereal import log
from openpilot.selfdrive.ui.sunnypilot.onroad.sla_target import sla_target_display

Button = speed_limit_assist.ButtonType


@pytest.fixture
def rig():
  r = MessageRig('setUp')
  r.setUp()
  r.set_speed = 46.
  r.sm['liveMapDataSP'].speedLimit = 25 * MPH
  assert r.drive(STEP, 30)[1] == pytest.approx(28.75)
  yield r
  r.doCleanups()


@pytest.mark.parametrize('phase', [DT_MDL, STEP])
@pytest.mark.parametrize('action', ['accel', 'selection', 'accumulated'])
def test_held_cap_releases_to_selection_and_fresh_limit_recaps(rig, phase, action):
  rig.freeze()
  rig.drive(phase, 30)
  if action == 'accel':
    rig.sm['carState'].buttonEvents = [SimpleNamespace(type=Button.accelCruise, pressed=True)]
  elif action == 'accumulated':
    rig.sm['selfdriveStateSP'] = SimpleNamespace(buttonsPressed=0, buttonsReleaseToggle=1 << int(Button.accelCruise))
  else:
    rig.set_speed = 56.
  assert rig.drive(DT_MDL, 30)[1] == pytest.approx(rig.set_speed)
  assert rig.sla.reported_v_target / MPH == pytest.approx(rig.set_speed)
  rig.sm['carState'].buttonEvents = []
  assert rig.drive(76., 30)[1] == pytest.approx(rig.set_speed)
  rig.mapd_publishing = True
  rig.sm['liveMapDataSP'].speedLimit = 20 * MPH
  assert rig.drive(1., 30)[1] == pytest.approx(rig.set_speed)
  assert rig.drive(STEP, 30)[1] == pytest.approx(23.)
  assert not rig.planner.fresh_limit.hold_released


@pytest.mark.parametrize('action', ['none', 'minus', 'decrease'])
def test_no_release_without_speed_up(rig, action):
  rig.freeze()
  rig.drive(STEP, 30)
  if action == 'minus':
    rig.sm['carState'].buttonEvents = [SimpleNamespace(type=Button.decelCruise, pressed=True)]
  elif action == 'decrease':
    rig.set_speed = 40.
  assert rig.drive(STEP, 30)[1] == pytest.approx(28.75)
  assert not rig.planner.fresh_limit.hold_released


def test_fresh_cap_and_a_retained_accel_event_do_not_release(rig):
  rig.sm['carState'].buttonEvents = [SimpleNamespace(type=Button.accelCruise, pressed=True)]
  rig.set_speed = 56.
  assert rig.drive(DT_MDL, 30)[1] == pytest.approx(28.75)
  rig.freeze()
  assert rig.drive(STEP, 30)[1] == pytest.approx(28.75)
  assert not rig.planner.fresh_limit.hold_released


def test_wire_and_hud_show_selection_after_release(rig):
  rig.freeze()
  rig.drive(STEP, 30)
  rig.set_speed = 56.
  rig.drive(DT_MDL, 30)
  rig.sm.all_checks = lambda **kwargs: True
  for component in (rig.planner.scc.vision, rig.planner.scc.map, rig.planner.scc.curve):
    component.state = 0
    component.is_enabled = component.is_active = False
    component.current_lat_acc = component.max_pred_lat_acc = component.lat_accel_target = 0.
  rig.planner.scc.governor.load = rig.planner.scc.governor.ceiling = 0.
  rig.planner.scc.governor.is_active = False
  rig.planner.e2e_alerts_helper = SimpleNamespace(green_light_alert=False, lead_depart_alert=False)
  pm = mock.Mock()
  rig.planner.publish_longitudinal_plan_sp(rig.sm, pm)
  with log.Event.from_bytes(pm.send.call_args.args[1].to_bytes()) as wire:
    plan = wire.longitudinalPlanSP
    assert plan.speedLimit.assist.vTarget / MPH == pytest.approx(56.)
    assert plan.speedLimit.assist.heldTarget == 0.
    rig.sm['longitudinalPlanSP'] = plan
    rig.sm.alive['longitudinalPlanSP'] = rig.sm.valid['longitudinalPlanSP'] = True
    assert sla_target_display(rig.sm, True, True, False)[0] / MPH == pytest.approx(56.)


@pytest.mark.parametrize('combined', [False, True])
def test_main_planner_release_keeps_other_safety_constraints(rig, monkeypatch, combined):
  from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup, _setup_combined, Source
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
  rig.freeze()
  rig.drive(STEP, 30)
  actual_update = LongitudinalPlannerSP.update_targets
  planner, sm = _setup_combined(monkeypatch, raw=0., lead=-1.) if combined else _setup(monkeypatch, False, raw=0., lead=-1.)
  monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets', actual_update)
  for name in ('sla', 'resolver', 'scc', 'fresh_limit', 'events_sp'):
    setattr(planner, name, getattr(rig.planner, name))
  for name in ('carControl', 'carStateSP', 'liveMapDataSP', 'gpsLocation'):
    sm[name] = rig.sm[name]
  sm.alive, sm.valid, sm.recv_time = rig.sm.alive, rig.sm.valid, rig.sm.recv_time
  sm['carState'].vCruise = sm['carState'].vCruiseCluster = 56 * MPH * 3.6
  sm['carState'].vEgo = planner.v_desired_filter.x = 30 * MPH
  planner.mpc.source = Source.lead0
  planner.update(sm)
  assert planner.fresh_limit.hold_released
  assert planner.sla.reported_v_target / MPH == pytest.approx(56.)
  assert planner.output_v_target / MPH == pytest.approx(56.)
  assert planner.output_a_target <= 0.  # Releasing SLA does not override lead braking.


@pytest.mark.parametrize('action', ['accel', 'selection'])
def test_live_lower_candidate_blocks_release_and_applies_on_time(rig, action):
  rig.set_speed = 80.
  rig.sm['liveMapDataSP'].speedLimit = 65 * MPH
  assert rig.drive(STEP, 60)[1] == pytest.approx(74.75)
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(DT_MDL, 60)
  since = rig.planner.fresh_limit.candidate_since
  if action == 'accel':
    rig.sm['carState'].buttonEvents = [SimpleNamespace(type=Button.accelCruise, pressed=True)]
  else:
    rig.set_speed = 85.
  assert rig.drive(DT_MDL, 60)[1] == pytest.approx(74.75)
  assert not rig.planner.fresh_limit.hold_released
  rig.sm['carState'].buttonEvents = []
  while rig.now < since + 2. - DT_MDL / 2:
    assert rig.sla.reported_v_target / MPH == pytest.approx(74.75)
    rig.drive(DT_MDL, 60)
  assert rig.sla.reported_v_target / MPH == pytest.approx(51.75)
  assert rig.now <= since + 2. + DT_MDL / 2


@pytest.mark.parametrize('action', ['accel', 'selection'])
def test_live_same_limit_recovery_blocks_release(rig, action):
  rig.set_speed = 60.
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 50)
  rig.mapd_publishing = False
  rig.sm['liveMapDataSP'].solutionExpiryMonoTime = round(rig.now * 1e9)
  rig.drive(DT_MDL, 50)
  rig.mapd_publishing = True
  rig.drive(DT_MDL, 50)
  f = rig.planner.fresh_limit
  assert f.recovering and f.deadline is not None and f.candidate is not None
  if action == 'accel':
    rig.sm['carState'].buttonEvents = [SimpleNamespace(type=Button.accelCruise, pressed=True)]
  else:
    rig.set_speed = 70.
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(51.75)
  assert not f.hold_released and not f.hold_release_event
  assert rig.drive(STEP, 50)[1] == pytest.approx(51.75)


@pytest.mark.parametrize('phase', [DT_MDL, STEP], ids=['stale', 'lost'])
@pytest.mark.parametrize('selection', [40., 51.75], ids=['below-cap', 'at-cap'])
def test_release_requires_selection_above_cap_then_follows_further_raises(rig, phase, selection):
  rig.set_speed = selection
  rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  rig.drive(STEP, 50)
  rig.freeze()
  rig.drive(phase, 50)
  rig.sm['carState'].buttonEvents = [SimpleNamespace(type=Button.accelCruise, pressed=True)]
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(selection)
  assert not rig.planner.fresh_limit.hold_released
  rig.sm['carState'].buttonEvents = []
  rig.set_speed = 51.75
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(51.75)
  assert not rig.planner.fresh_limit.hold_released
  rig.set_speed = 52.
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(52.)
  assert rig.planner.fresh_limit.hold_released
  rig.set_speed = 60.
  assert rig.drive(DT_MDL, 50)[1] == pytest.approx(60.)
