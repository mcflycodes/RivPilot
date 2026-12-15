"""Round-5 composed planner/button regressions; no vehicle or private route dependency."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from . import host_env  # noqa: F401
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup_combined, _stop_at, _model_go, _plan, arb, Evidence
from openpilot.cereal import custom, messaging
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_planner import COMBINED_STOP_JERK
from openpilot.selfdrive.car.cruise import VCruiseHelper
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import FreshLimit
from opendbc.car import structs
from .test_combined_safety import frame, sla_planner as _sla_planner
from .test_sla import MPH

@pytest.fixture
def sla_planner(monkeypatch):
  yield from _sla_planner.__wrapped__(monkeypatch)


Button = structs.CarState.ButtonEvent.Type


def cruise_helper(monkeypatch, set_mph=80.):
  # Params/brand-specific setup is irrelevant; all button timers and speed selection are production code.
  monkeypatch.setattr('openpilot.sunnypilot.selfdrive.car.cruise_ext.Params', lambda: SimpleNamespace(get_bool=lambda k: False, get=lambda *a, **kw: 1))
  c = VCruiseHelper(structs.CarParams(pcmCruise=False), structs.CarParamsSP(pcmCruiseSpeed=True))
  c.v_cruise_kph = c.v_cruise_cluster_kph = set_mph * CV.MPH_TO_KPH
  return c


@pytest.mark.parametrize('kind', ['stop', 'signal', ''])
@pytest.mark.parametrize('button', [Button.accelCruise, Button.resumeCruise])
@pytest.mark.parametrize('path', ['direct', 'accumulated'])
def test_release_clears_held_sla_and_keeps_set_speed_for_four_seconds(sla_planner, monkeypatch, kind, button, path):
  # The fixture freezes map data: raising selection 65 -> 80 releases the held SLA cap.
  p, sm, r = sla_planner
  c = cruise_helper(monkeypatch)
  cs = messaging.new_message('carState').carState
  cs.vCruise = cs.vCruiseCluster = float(c.v_cruise_kph)
  cs.cruiseState.available = True
  sm['carState'] = cs
  sm['selfdriveStateSP'] = custom.SelfdriveStateSP.new_message()
  _stop_at(p, sm, kind)
  cs.vCruise = cs.vCruiseCluster = float(c.v_cruise_kph)
  for _ in range(60):
    r.tick()
    r.feed_gps()
    frame(p, sm, authority=True, stopped=True, ceiling=0.)
  assert p.output_v_target == pytest.approx(80 * MPH)
  assert p.fresh_limit.hold_released
  _model_go(sm)
  toggle = 0
  for i in range(80):
    # Real capnp edges, including Rivian's release-only resume event when RivianResumeEnabled is on.
    events = []
    if button == Button.accelCruise and i == 0:
      events = [{'type': int(button), 'pressed': True}]
    if i == 1:
      events = [{'type': int(button), 'pressed': False}]
      toggle ^= 1 << int(button)
    cs.buttonEvents = events
    plan = custom.LongitudinalPlanSP.new_message()
    p.combined_speed.publish(plan.combinedSpeed)
    c.update_speed_limit_assist(False, plan)
    c.update_v_cruise(cs, True, False)
    cs.vCruise = cs.vCruiseCluster = float(c.v_cruise_kph)
    state = sm['selfdriveStateSP']
    state.buttonsPressed = (1 << int(button)) if i == 0 else 0
    state.buttonsReleaseToggle = toggle
    if path == 'accumulated':
      cs.buttonEvents = []  # edge already gone at the 20 Hz sample
    else:
      state.buttonsPressed = state.buttonsReleaseToggle = 0
    r.tick()
    r.feed_gps()
    p.update(sm)
    msg = custom.LongitudinalPlanSP.new_message()
    p.combined_speed.publish(msg.combinedSpeed)
    assert msg.combinedSpeed.modelControls == p.model_controls_speed
    assert p.output_v_target == pytest.approx(80 * MPH)
    assert p.fresh_limit.hold_released
    assert not p.sla_update_faulted
    assert p.fresh_limit.manual_since is None
    assert c.v_cruise_kph == pytest.approx(80 * CV.MPH_TO_KPH)
    if i >= 1:
      assert not p.output_should_stop and p.combined_speed.output.go


def test_plus_without_hold_keeps_main_speed_choice(sla_planner, monkeypatch):
  p, sm, r = sla_planner
  c = cruise_helper(monkeypatch, 65.)
  cs = messaging.new_message('carState').carState
  cs.vEgo = 20.
  cs.vCruise = cs.vCruiseCluster = float(c.v_cruise_kph)
  cs.cruiseState.available = True
  sm['carState'] = cs
  for _ in range(60):
    r.tick()
    r.feed_gps()
    p.update(sm)
  for pressed in (True, False):
    cs.buttonEvents = [{'type': int(Button.accelCruise), 'pressed': pressed}]
    c.update_v_cruise(cs, True, False)
    cs.vCruise = cs.vCruiseCluster = float(c.v_cruise_kph)
    r.tick()
    r.feed_gps()
    p.update(sm)
  assert c.v_cruise_kph == pytest.approx(round(65 * CV.MPH_TO_KPH + 1.6, 1))
  assert p.fresh_limit.manual_since is None
  assert p.output_v_target == pytest.approx(c.v_cruise_kph * CV.KPH_TO_MS)


@pytest.mark.parametrize('button', [Button.accelCruise, Button.resumeCruise])
def test_capnp_and_int_sla_buttons_are_equivalent(button):
  outcomes = []
  for capnp in (False, True):
    f = FreshLimit()
    f.engaged_prev = True
    f.selection_prev = 80.
    if capnp:
      cs = messaging.new_message('carState').carState
      cs.buttonEvents = [{'type': int(button), 'pressed': False}]
    else:
      cs = SimpleNamespace(buttonEvents=[SimpleNamespace(type=int(button), pressed=False)])
    outcomes.append(f.driver_override({'carState': cs}, 80., True, now=10.))
  assert outcomes == [False, False]


@pytest.mark.parametrize('accel', [-1., -1.9])
@pytest.mark.parametrize('should_stop', [False, True])
def test_three_valid_soft_stop_frames_revoke_go(monkeypatch, accel, should_stop):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, '')
  frame(p, sm, authority=True, stopped=True, accel=0.)
  _model_go(sm)
  for i in range(6):
    frame(p, sm, authority=i < 5, stopped=i < 5)
  sm['carState'].vEgo = .52
  sm['modelV2'].action.desiredAcceleration = accel
  sm['modelV2'].action.shouldStop = should_stop
  _plan(sm, 0., 3.)
  for i in range(10):
    frame(p, sm, authority=i >= 2, stopped=i >= 2, ceiling=0. if i >= 2 else 1.)
    assert p.combined_speed.output.go == (i < 2)
  assert p.output_a_target < 0.


@pytest.mark.parametrize('duration', [1, 2])
def test_brief_stop_dips_keep_go(monkeypatch, duration):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, '')
  p.update(sm)
  _model_go(sm)
  for _ in range(6):
    p.update(sm)
  for _ in range(3):
    sm['modelV2'].action.shouldStop = True
    sm['modelV2'].action.desiredAcceleration = -1.
    for _ in range(duration):
      frame(p, sm, authority=False, stopped=False)
      assert p.combined_speed.output.go
    _model_go(sm)
    frame(p, sm, authority=False, stopped=False)
    assert p.combined_speed.output.go


@pytest.mark.parametrize('driver', [False, True])
def test_late_sign_revokes_only_model_go(monkeypatch, driver):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, '')
  p.update(sm)
  _model_go(sm)
  sm['carState'].buttonEvents = [structs.CarState.ButtonEvent(type=Button.accelCruise, pressed=True)] if driver else []
  for _ in range(6):
    p.update(sm)
  sm['carState'].buttonEvents = []
  assert p.combined_speed.output.go
  p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CONTROL_AHEAD, 'stop', 5.)
  for _ in range(20):
    frame(p, sm, authority=not driver, stopped=not driver, ceiling=1.01 if driver else 0.)
    assert p.combined_speed.output.go == driver


def run_stop_rig(monkeypatch, brake=-1.):
  """Real SubMaster, planner and 100 Hz LongControl; deterministic MPC and ideal vehicle integration."""
  p, source = _setup_combined(monkeypatch, cruise=1., lead=1.)
  source['selfdriveStateSP'] = custom.SelfdriveStateSP.new_message()
  _stop_at(p, source, '')
  monkeypatch.setattr(messaging, 'Poller', Mock)
  monkeypatch.setattr(messaging, 'sub_sock', lambda *a, **kw: Mock())
  services = ['carState', 'radarState', 'modelV2', 'controlsState', 'selfdriveState', 'vehicleParameters', 'selfdriveStateSP']
  sm = messaging.SubMaster(services)
  clock = 100.

  def step():
    nonlocal clock
    clock += .05
    messages = []
    for name in services:
      event = messaging.new_message(name)
      setattr(event, name, source[name])
      event.valid = True
      event.logMonoTime = int(clock * 1e9)
      messages.append(event.as_reader())
    sm.update_msgs(clock, messages)
    p.update(sm)
    out = custom.LongitudinalPlanSP.new_message()
    p.combined_speed.publish(out.combinedSpeed)
    assert out.combinedSpeed.modelControls == p.model_controls_speed
    return float(p.output_a_target), bool(p.output_should_stop), bool(out.combinedSpeed.modelControls)

  for _ in range(100):
    assert step()[1]
  _model_go(source)
  for _ in range(60):
    step()
  assert p.combined_speed.output.go
  from openpilot.selfdrive.controls.lib.longcontrol import LongControl, LongCtrlState
  p.CP.stopAccel = -.2  # Rivian interface's production stopping target and integral gain
  p.CP.longitudinalTuning.kiBP = [0.]
  p.CP.longitudinalTuning.kiV = [.2]
  control = LongControl(p.CP, structs.CarParamsSP())
  control.long_control_state = LongCtrlState.pid
  control.last_output_accel = 1.
  source['carState'].aEgo = 1.
  speed, distance, peak = .52, 0., .52
  rows = []
  source['carState'].standstill = False
  source['modelV2'].action.shouldStop = True
  source['modelV2'].action.desiredAcceleration = brake
  _plan(source, 0., 3.)
  for i in range(400):
    source['carState'].vEgo = speed
    accel, stop, authority = step()
    start_speed = speed
    for _ in range(5):
      applied = float(control.update(True, source['carState'], accel, stop, (-3.5, 2.)))
      new_speed = max(0., speed + applied * .01)
      distance += .5 * (speed + new_speed) * .01
      peak = max(peak, new_speed)
      speed = new_speed
      source['carState'].vEgo = speed
      source['carState'].aEgo = applied
    rows.append((i, start_speed, accel, stop, authority, speed, distance, applied))
    if speed == 0.:
      break
  assert speed == 0., 'rig never stopped'
  return peak, distance, rows


@pytest.mark.parametrize('brake', [-1., -1.9])
def test_real_submaster_soft_stop_rig(monkeypatch, brake):
  peak, distance, rows = run_stop_rig(monkeypatch, brake)
  assert peak <= .621
  assert distance < 1.2
  for row in rows:
    _, _, accel, stop, authority, _, _, _ = row
    assert stop == authority == (row[0] >= 2)
    if stop:
      assert accel <= 0.


@pytest.mark.parametrize('hold', [False, True])
@pytest.mark.parametrize('button', ['plus', 'resume'])
def test_rivian_can_decoder_keeps_release_speed(monkeypatch, hold, button):
  from opendbc.car import Bus
  from opendbc.sunnypilot.car.rivian.carstate_ext import CarStateExt
  import importlib
  monkeypatch.setattr(importlib.import_module('openpilot.common.params'), 'Params',
                      lambda: SimpleNamespace(get_bool=lambda k: k == 'RivianResumeEnabled'))
  cp = structs.CarParams(openpilotLongitudinalControl=True)
  ext = CarStateExt(cp, structs.CarParamsSP())
  ext.set_speed = 80 * MPH
  ext.last_active_set_speed = 85 * MPH
  ext._prev_cruise_enabled = True
  ext._frames_since_acc_on = 100
  ext.combined_hold = hold
  cs = structs.CarState()
  cs.cruiseState.enabled = True
  parsers = {
    Bus.pt: SimpleNamespace(vl={'VDM_AdasSts': {'VDM_UserAdasRequest': 4 if button == 'resume' else 0}}),
    Bus.adas: SimpleNamespace(vl={'Cluster': {'Cluster_Unit': 1}}),
    Bus.alt: SimpleNamespace(vl={'WheelButtons_Fwd': {'RightButton_Scroll': 255, 'RightButton_LeftClick': 0,
                                                    'RightButton_RightClick': 2 if button == 'plus' else 0}}),
  }
  seen = []
  for _ in range(80):
    seen.extend(ext.update_longitudinal_upgrade(cs, parsers))
    if button == 'plus':
      ext.combined_hold = False  # planner already released; long press must remain consumed
  if hold:
    assert ext.set_speed == pytest.approx(80 * MPH)
  else:
    assert ext.set_speed > 80 * MPH
  assert any(e.type == (Button.accelCruise if button == 'plus' else Button.resumeCruise) for e in seen)


@pytest.mark.parametrize('direct_first', [False, True])
def test_release_echo_is_consumed_but_next_plus_is_a_speed_choice(sla_planner, direct_first):
  # The fixture freezes map data: raising selection 65 -> 80 releases the held SLA cap.
  p, sm, r = sla_planner
  cs = messaging.new_message('carState').carState
  sm['carState'] = cs
  _stop_at(p, sm, 'stop')
  cs.vCruise = cs.vCruiseCluster = 80 * CV.MPH_TO_KPH
  state = custom.SelfdriveStateSP.new_message()
  sm['selfdriveStateSP'] = state

  def step():
    r.tick()
    r.feed_gps()
    p.update(sm)
    assert not p.sla_update_faulted

  for _ in range(60):
    step()
  _model_go(sm)
  mask = 1 << int(Button.accelCruise)
  cs.buttonEvents = [{'type': int(Button.accelCruise), 'pressed': True}]
  state.buttonsPressed = mask
  step()
  assert p.fresh_limit.manual_since is None and p.combined_speed.output.go
  state.buttonsPressed = 0
  for i in range(2):
    direct = (i == 0) == direct_first
    cs.buttonEvents = [{'type': int(Button.accelCruise), 'pressed': False}] if direct else []
    if not direct:
      state.buttonsReleaseToggle = mask
    step()
    assert p.fresh_limit.manual_since is None
    assert p.output_v_target == pytest.approx(80 * MPH)
    assert p.fresh_limit.hold_released
    if direct:
      # Same received carState can be read by several planner frames.
      for _ in range(3):
        step()
        assert p.fresh_limit.manual_since is None
        assert p.output_v_target == pytest.approx(80 * MPH)
        assert p.fresh_limit.hold_released
  cs.vEgo = 2.
  cs.standstill = False
  cs.buttonEvents = []
  step()  # the published release window ends above 1.5 m/s
  cs.buttonEvents = [{'type': int(Button.accelCruise), 'pressed': True}]
  state.buttonsPressed = mask
  step()
  assert p.fresh_limit.manual_since is None


def test_held_plus_cannot_rearm_go_after_confirmed_stop(monkeypatch):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, 'stop')
  sm['selfdriveStateSP'] = custom.SelfdriveStateSP.new_message()
  p.update(sm)
  _model_go(sm)
  sm['selfdriveStateSP'].buttonsPressed = 1 << int(Button.accelCruise)
  frame(p, sm, authority=False, stopped=False)
  for _ in range(6):
    frame(p, sm, authority=False, stopped=False)
  sm['modelV2'].action.shouldStop = True
  sm['modelV2'].action.desiredAcceleration = -1.
  for i in range(20):
    frame(p, sm, authority=i >= 2, stopped=i >= 2, ceiling=0. if i >= 2 else None)
    assert p.combined_speed.output.go == (i < 2)


def test_speed_press_during_model_go_is_not_a_driver_hold_release(monkeypatch):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, '')
  p.update(sm)
  _model_go(sm)
  for _ in range(6):
    p.update(sm)
  sm['carState'].buttonEvents = [structs.CarState.ButtonEvent(type=Button.accelCruise, pressed=True)]
  frame(p, sm, authority=False, stopped=False)
  sm['carState'].buttonEvents = []
  p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CONTROL_AHEAD, 'stop', 5.)
  frame(p, sm, authority=True, stopped=True, ceiling=0.)


@pytest.mark.parametrize('invalid_frames', [1, 8, arb.RELEASE_EXPIRE_FRAMES])
def test_invalid_radar_press_is_latched_until_valid_or_expiry(monkeypatch, invalid_frames):
  # A press while the radar is invalid is not swallowed: it is held, with the stop, and departs on the first valid
  # frame. If the inputs stay invalid for RELEASE_EXPIRE_FRAMES the press lapses and a fresh one is needed.
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, 'stop')
  state = custom.SelfdriveStateSP.new_message()
  sm['selfdriveStateSP'] = state
  p.update(sm)
  _model_go(sm)
  sm.valid = {'radarState': False}
  state.buttonsPressed = 1 << int(Button.accelCruise)
  for _ in range(invalid_frames):
    frame(p, sm, authority=True, stopped=True, ceiling=0.)
    state.buttonsPressed = 0
  sm.valid = {'radarState': True}
  if invalid_frames < arb.RELEASE_EXPIRE_FRAMES:
    frame(p, sm, authority=False, stopped=False)
    return
  for _ in range(8):
    frame(p, sm, authority=True, stopped=True, ceiling=0.)  # lapsed: a fresh press is needed
  state.buttonsPressed = 1 << int(Button.accelCruise)
  frame(p, sm, authority=False, stopped=False)


@pytest.mark.parametrize('mph,peak', [(37., -1.63), (28., -1.80)])
@pytest.mark.parametrize('evidence', list(arb.MapEvidence))
def test_missing_map_control_admitted_on_first_braking_frame(monkeypatch, mph, peak, evidence):
  # Recorded approaches to a signal and a stop sign: early plan still ends above zero.
  p, sm = _setup_combined(monkeypatch, raw=0., v_ego=mph * CV.MPH_TO_MS)
  sm['radarState'].leadOne.present = False
  p.combined_speed.map.evidence = lambda now=None: Evidence(evidence)
  for _ in range(40):
    frame(p, sm, authority=False, stopped=False, ceiling=1. + 1e-9)
  for i in range(60):
    raw = max(peak, -.02 - i * .04)
    sm['modelV2'].action.desiredAcceleration = raw
    v = sm['carState'].vEgo
    sm['modelV2'].velocity.x = [max(0., v - .2 * j / 3.2) for j in range(33)]
    before = float(p.output_a_target)
    frame(p, sm, authority=True, stopped=False, ceiling=1. + 1e-9)
    msg = custom.LongitudinalPlanSP.new_message()
    p.combined_speed.publish(msg.combinedSpeed)
    strict = v * v <= -2 * raw * float(sm['modelV2'].position.x[-1])
    assert msg.combinedSpeed.reason == ('unmappedStop' if strict and evidence in (arb.MapEvidence.CLEAR, arb.MapEvidence.EXCLUDED)
                                      else ('stopAhead' if raw > arb.MODEL_BRAKE_ACCEL else 'braking'))
    assert not p.combined_speed.output.hard
    if i == 0:
      # no entry eases through positive cruise acceleration at the switch rate: a mapped stop starts its bounded ramp
      # at or below coasting, an ordinary entry brings positive acceleration to coasting at COMBINED_STOP_JERK first
      assert min(before, 0.) - COMBINED_STOP_JERK * DT_MDL - 1e-9 <= p.output_a_target <= max(0., before - COMBINED_STOP_JERK * DT_MDL) + 1e-9
  assert p.output_a_target == pytest.approx(peak)


def test_clear_highway_nonstop_slowdown_still_refused(monkeypatch):
  p, sm = _setup_combined(monkeypatch, raw=-1., v_ego=65 * CV.MPH_TO_MS)
  p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CLEAR)
  sm['modelV2'].velocity.x = [max(48., 65. - j) * CV.MPH_TO_MS for j in range(33)]
  for _ in range(80):
    frame(p, sm, authority=False, stopped=False, ceiling=1. + 1e-9)
    assert p.combined_speed.output.suppressed


def test_clear_phantom_stop_admitted_and_driver_gas_releases(monkeypatch):
  p, sm = _setup_combined(monkeypatch, raw=-1., v_ego=15.)
  sm['radarState'].leadOne.present = False
  p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CLEAR)
  sm['modelV2'].velocity.x = [max(0., 15. - j) for j in range(33)]
  frame(p, sm, authority=True, stopped=False, ceiling=1. + 1e-9)
  _stop_at(p, sm, '')
  for _ in range(10):
    frame(p, sm, authority=True, stopped=True, ceiling=0.)
  _model_go(sm)
  sm['carState'].gasPressed = True
  frame(p, sm, authority=False, stopped=False, ceiling=1. + 1e-9)


@pytest.mark.parametrize('kind', ['stop', 'signal'])
def test_immediate_mapped_stop_admission_still_enforces_hold(monkeypatch, kind):
  p, sm = _setup_combined(monkeypatch, raw=-.2, v_ego=15.)
  p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CONTROL_AHEAD, kind, 5.)
  sm['modelV2'].velocity.x = [15. - .2 * j for j in range(33)]
  frame(p, sm, authority=True, stopped=False, ceiling=1. + 1e-9)
  _stop_at(p, sm, kind)
  for _ in range(10):
    frame(p, sm, authority=True, stopped=True, ceiling=0.)
  assert p.combined_speed.output.hold == (arb.Hold.SIGN if kind == 'stop' else arb.Hold.LIGHT)


def test_stop_admitted_while_cached_clear_follows_unknown(monkeypatch):
  from .test_combined_speed import Clock, submit, mc
  p, sm = _setup_combined(monkeypatch, raw=0., v_ego=15.)
  clock = Clock()
  answers = [Evidence(arb.MapEvidence.CLEAR, mono_time=100., status='clear_mapped_road'),
             Evidence(arb.MapEvidence.UNKNOWN, status='no_road_match')]
  mapper = mc.MapCorroboration(lambda sample: answers.pop(0), clock=clock, start_thread=False)
  p.combined_speed.map = mapper
  submit(mapper, clock)
  mapper.step()
  sm.logMonoTime['modelV2'] = int(clock.t * 1e9)
  frame(p, sm, authority=False, stopped=False, ceiling=1. + 1e-9)
  clock.t += .5
  submit(mapper, clock)
  mapper.step()
  assert mapper.evidence().status == 'held:no_road_match'
  sm.logMonoTime['modelV2'] = int(clock.t * 1e9)
  sm['modelV2'].action.desiredAcceleration = -.1
  sm['modelV2'].velocity.x = [15. - .2 * j for j in range(33)]
  frame(p, sm, authority=True, stopped=False, ceiling=1. + 1e-9)
  clock.t += 2.
  sm.logMonoTime['modelV2'] = int(clock.t * 1e9)
  assert mapper.evidence().kind == arb.MapEvidence.UNKNOWN
  frame(p, sm, authority=True, stopped=False, ceiling=1. + 1e-9)


@pytest.mark.parametrize('evidence', list(arb.MapEvidence))
@pytest.mark.parametrize('tail', ['accelerating', 'weak_brake', 'below_floor', 'dip_and_recover'])
def test_ambiguous_braking_is_admitted_immediately(monkeypatch, evidence, tail):
  p, sm = _setup_combined(monkeypatch, raw=0., v_ego=25.)
  for _ in range(20):
    frame(p, sm, authority=False, stopped=False, ceiling=1. + 1e-9)
  sm['modelV2'].action.desiredAcceleration = -.001
  p.combined_speed.map.evidence = lambda now=None: Evidence(evidence)
  profiles = {
    'accelerating': [25. + j * .01 for j in range(33)],
    'weak_brake': [25. - j * .001 for j in range(33)],
    'below_floor': [4.9] * 33,
    'dip_and_recover': [20.] * 28 + [20., 19., 18., 19., 20.],
  }
  sm['modelV2'].velocity.x = profiles[tail]
  before = float(p.output_a_target)
  frame(p, sm, authority=True, stopped=False, ceiling=1. + 1e-9)
  assert not p.combined_speed.output.hard
  # whatever the map says: a mapped stop from at or below coasting, anything else one firm step towards coasting
  assert min(before, 0.) - COMBINED_STOP_JERK * DT_MDL - 1e-9 <= p.output_a_target <= max(0., before - COMBINED_STOP_JERK * DT_MDL) + 1e-9
