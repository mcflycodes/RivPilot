"""Round-2 counterexamples through production planner update and binary publication.

Only MPC solver output and unrelated SP controllers use the existing planner seam.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import custom
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import (
  _setup_combined, _stop_at, _model_go, _plan, ButtonType, structs, arb, Evidence,
)
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import map_corroboration as mc
from tools.rivpilot.osm.testing import build_road_db, position


def frame(planner, sm, *, authority, stopped, accel=None, ceiling=None):
  planner.update(sm)
  msg = custom.LongitudinalPlanSP.new_message()
  planner.combined_speed.publish(msg.combinedSpeed)
  with custom.LongitudinalPlanSP.from_bytes(msg.to_bytes()) as wire:
    assert wire.combinedSpeed.modelControls == planner.model_controls_speed == authority
    assert not wire.combinedSpeed.suppressed or not authority
    assert wire.combinedSpeed.holdStop == planner.hold_stop
  assert planner.output_should_stop == stopped
  if accel is not None:
    assert planner.output_a_target == pytest.approx(accel)
  if ceiling is not None:
    assert planner.output_a_target <= ceiling


def test_sign_resume_cannot_override_hard_braking(monkeypatch):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, 'stop')
  for _ in range(10):
    frame(p, sm, authority=True, stopped=True, accel=0.)
  sm['carState'].buttonEvents = [structs.CarState.ButtonEvent(type=ButtonType.resumeCruise, pressed=True)]
  sm['modelV2'].action.desiredAcceleration = -3.
  for _ in range(8):
    frame(p, sm, authority=True, stopped=True, accel=-3.)
    assert not p.combined_speed.output.go
    sm['carState'].buttonEvents = []


@pytest.mark.parametrize('kind', ['signal', ''])
@pytest.mark.parametrize('plan', ['short', 'missing', 'valid'])
def test_light_and_unmapped_hold_every_frame_until_confirmed_go(monkeypatch, kind, plan):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, kind)
  for _ in range(10):
    frame(p, sm, authority=True, stopped=True, accel=0.)
  _model_go(sm)
  if plan == 'short':
    _plan(sm, 0., 10.)
  elif plan == 'missing':
    sm['modelV2'].position.x = []
  for i in range(8):
    confirmed = plan == 'valid' and i >= arb.GO_CONFIRM_FRAMES - 1
    frame(p, sm, authority=not confirmed, stopped=not confirmed, ceiling=None if confirmed else 0.)
    assert p.combined_speed.output.go == confirmed
    if confirmed:
      assert p.output_a_target > 0.


@pytest.mark.parametrize('invalid', ['model', 'radar', 'radar_nan', 'radar_fault', 'mpc', 'plan', 'plan_nan', 'plan_time', 'mpc_nan', 'mpc_reset', 'accel_nan'])
@pytest.mark.parametrize('stopped', [False, True])
def test_invalid_inputs_block_all_acceleration_and_go_for_eight_frames(monkeypatch, invalid, stopped):
  p, sm = _setup_combined(monkeypatch, v_ego=0. if stopped else 20.)
  _plan(sm, 20., 200.)
  if stopped:
    _stop_at(p, sm, 'signal')
    for _ in range(10):
      frame(p, sm, authority=True, stopped=True, accel=0.)
  _model_go(sm)
  if not stopped:
    _plan(sm, 20., 200.)  # moving non-stop plan; NB2 deliberately admits valid strict stops during a radar/MPC fault
  if invalid in ('model', 'radar'):
    service = 'modelV2' if invalid == 'model' else 'radarState'
    sm.valid = {service: False}
    sm.alive = {service: False}
  elif invalid == 'radar_nan':
    sm['radarState'].leadOne.dRel = float('nan')
  elif invalid == 'radar_fault':
    sm['radarState'].radarErrors.radarFault = True
  elif invalid == 'mpc':
    p.mpc.solution_status = 1
  elif invalid == 'mpc_nan':
    p.mpc.a_solution[0] = float('nan')
  elif invalid == 'mpc_reset':
    p.mpc.solve_valid = False
  elif invalid == 'plan_time':
    sm['modelV2'].position.t = []
  elif invalid == 'plan':
    sm['modelV2'].velocity.x = []
  elif invalid == 'plan_nan':
    sm['modelV2'].position.x[4] = float('nan')
  else:
    sm['modelV2'].action.desiredAcceleration = float('nan')
  for _ in range(8):
    frame(p, sm, authority=stopped, stopped=stopped, ceiling=0.)
    assert not p.combined_speed.output.go
  # A model braking request remains available even while cruise had authority.
  sm['modelV2'].action.desiredAcceleration = -3.
  for _ in range(8):
    frame(p, sm, authority=True, stopped=stopped, accel=-3.)


def test_crawl_authority_and_publication_follow_the_backstop(monkeypatch):
  p, sm = _setup_combined(monkeypatch, raw=-1., v_ego=4.)
  _plan(sm, 4., 30.)
  for _ in range(60):
    frame(p, sm, authority=True, stopped=False, ceiling=1.)
  p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CLEAR)
  for _ in range(12):
    frame(p, sm, authority=True, stopped=False, accel=-1.)
  sm['carState'].vEgo = 5.
  # A continuing crawl stop request cannot be dropped by CLEAR even above the backstop.
  frame(p, sm, authority=True, stopped=False, ceiling=0.)


def test_full_horizon_boundary_650_to_700_is_unknown_and_admits_braking(monkeypatch, tmp_path):
  lookup = mc.open_lookup([build_road_db(tmp_path / 'boundary.sqlite3', covered_to=700.)])
  lat, lon = position(650.)
  evidence = lookup(mc.GpsSample(lat, lon, 90., 10., 100.))
  p, sm = _setup_combined(monkeypatch, raw=-1., v_ego=10.)
  _plan(sm, 10., 90.)
  sm['modelV2'].velocity.x = [10. - j / 16. for j in range(33)]  # continuing deceleration, not a settled slowdown
  # A new uncovered-horizon result must also invalidate an earlier CLEAR in the live map wrapper.
  now = [100.]
  pending = [Evidence(arb.MapEvidence.CLEAR, mono_time=100.)]
  live_map = mc.MapCorroboration(lambda sample: pending[0], clock=lambda: now[0], start_thread=False)
  live_map.submit(lat, lon, 90., 10., 1., 1., True, 100.)
  live_map.step()
  assert live_map.evidence().kind is arb.MapEvidence.CLEAR
  pending[0] = evidence
  live_map.step()
  p.combined_speed.map = live_map
  sm.logMonoTime = {'modelV2': 100_000_000_000}
  for _ in range(40):
    frame(p, sm, authority=True, stopped=False, ceiling=1.)
  assert evidence.kind is arb.MapEvidence.UNKNOWN
  assert evidence.horizon_m > 124.
  assert p.output_a_target == pytest.approx(-1.)


@pytest.fixture
def sla_planner(monkeypatch):
  from .test_sla import MessageRig, MPH, STEP
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
  from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _publication_fields
  r = MessageRig('setUp')
  r.setUp()
  try:
    r.set_speed = 65.
    r.sm['liveMapDataSP'].speedLimit = 65 * MPH
    r.drive(STEP, 50)
    actual_targets = LongitudinalPlannerSP.update_targets
    p, sm = _setup_combined(monkeypatch)
    _publication_fields(p)
    monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets', actual_targets)
    # Only unrelated curve/E2E-alert updates are bypassed; preserve per-frame event clearing.
    monkeypatch.setattr(LongitudinalPlannerSP, 'update', lambda self, sm: self.events_sp.clear())
    for name in ('sla', 'resolver', 'scc', 'fresh_limit', 'events_sp'):
      setattr(p, name, getattr(r.planner, name))
    for name in ('carControl', 'carStateSP', 'liveMapDataSP', 'gpsLocation'):
      sm[name] = r.sm[name]
    sm.alive, sm.valid, sm.recv_time = r.sm.alive, r.sm.valid, r.sm.recv_time
    sm.recv_frame = {'carState': 100}
    sm['carState'].vCruise = sm['carState'].vCruiseCluster = 65 * MPH * 3.6
    for component in (p.scc.vision, p.scc.map, p.scc.curve):
      component.state = 0
      component.is_enabled = component.is_active = False
      component.current_lat_acc = component.max_pred_lat_acc = component.lat_accel_target = 0.
    p.scc.governor.load = p.scc.governor.ceiling = 0.
    p.scc.governor.is_active = False
    r.freeze()
    yield p, sm, r
  finally:
    r.doCleanups()


@pytest.mark.parametrize('chime', [False, True])
def test_combined_on_delivers_sla_loss_alert_and_chime_every_frame(sla_planner, monkeypatch, chime, tmp_path):
  from unittest.mock import Mock
  from openpilot.cereal import log
  from openpilot.common.params import Params
  from openpilot.sunnypilot.selfdrive.selfdrived import events
  from .test_sla import MPH
  p, sm, r = sla_planner
  params = Params(str(tmp_path))
  params.put_bool('SpeedLimitAssistLossChime', chime)
  monkeypatch.setattr(events, 'PARAMS', params)
  notifications = 0
  for i in range(60):
    r.tick()
    r.feed_gps()
    frame(p, sm, authority=False, stopped=False, ceiling=1.)
    assert p.output_v_target == pytest.approx(74.75 * MPH)
    pm = Mock()
    p.publish_longitudinal_plan_sp(sm, pm)
    with log.Event.from_bytes(pm.send.call_args.args[1].to_bytes()) as wire:
      plan = wire.longitudinalPlanSP
      assert plan.combinedSpeed.enabled and not plan.combinedSpeed.modelControls
      receiver = events.EventsSP()
      receiver.add_from_msg(plan.events)
      alerts = receiver.create_alerts([events.ET.WARNING], [r.CP, sm['carState'], {'longitudinalPlanSP': plan}, False, 0, None])
      alerts = [a for a in alerts if a.alert_type.startswith('speedLimitDataLost/')]
      assert len(alerts) == int(i == 40)
      notifications += len(alerts)
      if alerts:
        assert plan.speedLimit.assist.heldTarget == pytest.approx(74.75 * MPH)
        assert alerts[0].alert_text_1 == 'Speed limit data lost, holding 75 mph'
        assert alerts[0].audible_alert == (events.AudibleAlertSP.promptSingleLow if chime else events.AudibleAlert.none)
  assert notifications == 1


@pytest.mark.parametrize('resume', [False, True])
def test_combined_on_preserves_resume_ordering(sla_planner, resume):
  from .test_sla import MPH
  p, sm, r = sla_planner
  for _ in range(60):
    r.tick()
    r.feed_gps()
    frame(p, sm, authority=False, stopped=False, ceiling=1.)
  sm['carState'].vCruise = sm['carState'].vCruiseCluster = 30 * MPH * 3.6
  for _ in range(5):
    r.tick()
    frame(p, sm, authority=False, stopped=False, ceiling=1.)
    assert p.output_v_target == pytest.approx(74.75 * MPH)
    assert p.fresh_limit.manual_since is None
  sm.recv_frame['carState'] += 1
  if resume:
    sm['selfdriveStateSP'] = SimpleNamespace(buttonsPressed=0, buttonsReleaseToggle=1 << int(ButtonType.resumeCruise))
  for _ in range(8):
    r.tick()
    frame(p, sm, authority=False, stopped=False, ceiling=1.)
    assert p.output_v_target == pytest.approx((74.75 if resume else 30.) * MPH)
    assert (p.fresh_limit.manual_since is None) == resume
    sm['carState'].buttonEvents = []


def test_go_confirmation_restarts_after_each_invalid_frame(monkeypatch):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, 'signal')
  for _ in range(10):
    frame(p, sm, authority=True, stopped=True, accel=0.)
  _model_go(sm)
  for _ in range(3):
    for _ in range(arb.GO_CONFIRM_FRAMES - 1):
      frame(p, sm, authority=True, stopped=True, accel=0.)
      assert not p.combined_speed.output.go
    sm.valid = {'modelV2': False}
    frame(p, sm, authority=True, stopped=True, accel=0.)
    assert not p.combined_speed.output.go
    sm.valid = {'modelV2': True}
  for i in range(arb.GO_CONFIRM_FRAMES):
    confirmed = i == arb.GO_CONFIRM_FRAMES - 1
    frame(p, sm, authority=not confirmed, stopped=not confirmed, ceiling=None if confirmed else 0.)
    assert p.combined_speed.output.go == confirmed


def test_invalid_radar_preserves_available_mpc_braking(monkeypatch):
  from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC
  p, sm = _setup_combined(monkeypatch, raw=.5, lead=-2.5)
  sm.alive = {'radarState': False}
  for _ in range(8):
    frame(p, sm, authority=False, stopped=False, accel=-2.5)
    p.mpc = DeterministicMPC(-2.5)
