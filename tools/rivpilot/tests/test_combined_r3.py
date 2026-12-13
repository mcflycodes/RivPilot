"""Round-3 planner regressions, including the production SubMaster interface."""
from unittest.mock import Mock

import pytest

from openpilot.cereal import messaging, custom
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import (
  _setup_combined, _stop_at, _model_go, arb, Evidence, MODEL_SWITCH_JERK,
)
from .test_combined_safety import frame


@pytest.mark.parametrize('combined', [False, True])
@pytest.mark.parametrize('engaged', [False, True])
def test_real_submaster_planner_multiple_frames(monkeypatch, combined, engaged):
  p, messages = _setup_combined(monkeypatch, raw=.0)
  p.params.combined = combined
  p.model_controls_speed = not combined
  messages['controlsState'].longControlState = 'pid' if engaged else 'off'
  messages['selfdriveState'].enabled = engaged
  monkeypatch.setattr(messaging, 'Poller', Mock)
  monkeypatch.setattr(messaging, 'sub_sock', lambda *args, **kwargs: Mock())
  services = ['carState', 'radarState', 'modelV2', 'controlsState', 'selfdriveState', 'vehicleParameters', 'selfdriveStateSP']
  sm = messaging.SubMaster(services)
  for i in range(12):
    events = []
    for service in services:
      event = messaging.new_message(service)
      if service != 'selfdriveStateSP':
        setattr(event, service, messages[service])
      event.valid = True
      event.logMonoTime = int((100. + i * .05) * 1e9)
      events.append(event.as_reader())
    sm.update_msgs(100. + i * .05, events)
    p.update(sm)
    assert p.combined_active == combined
    assert p.output_a_target >= 0.
    assert not p.output_should_stop
    msg = custom.LongitudinalPlanSP.new_message()
    p.combined_speed.publish(msg.combinedSpeed)
    assert msg.combinedSpeed.modelControls == p.model_controls_speed


@pytest.mark.parametrize('dip', ['accel', 'radar'])
@pytest.mark.parametrize('cancel', ['brake', 'fcw', 'lead'])
def test_confirmed_go_latched_through_crawl_dip(monkeypatch, dip, cancel):
  p, sm = _setup_combined(monkeypatch)
  _stop_at(p, sm, 'signal')
  for _ in range(10):
    frame(p, sm, authority=True, stopped=True, accel=0.)
  _model_go(sm)
  for i in range(arb.GO_CONFIRM_FRAMES):
    held = i < arb.GO_CONFIRM_FRAMES - 1
    frame(p, sm, authority=held, stopped=held, ceiling=1.)
  assert p.combined_speed.output.go
  sm['carState'].vEgo = .5
  if dip == 'accel':
    sm['modelV2'].action.desiredAcceleration = .05
  else:
    sm.alive = {'radarState': False}
  for _ in range(8):
    frame(p, sm, authority=False, stopped=False, ceiling=0. if dip == 'radar' else 1.)
    assert p.combined_speed.output.go and not p.hold_stop
  if cancel == 'brake':
    sm['modelV2'].action.desiredAcceleration = -3.
  elif cancel == 'fcw':
    p.mpc.crash_cnt = 1
  else:
    sm['radarState'].leadOne.present = True
    sm['radarState'].leadOne.vLead = 0.
    sm['radarState'].leadOne.dRel = 5.
  frame(p, sm, authority=True, stopped=True, accel=-3. if cancel == 'brake' else 0.)
  assert not p.combined_speed.output.go


def test_invalid_recovery_respects_acceleration_jerk(monkeypatch):
  p, sm = _setup_combined(monkeypatch, raw=.0, v_ego=20.)
  sm.valid = {'radarState': False}
  for _ in range(80):
    frame(p, sm, authority=False, stopped=False, accel=0.)
  sm.valid = {'radarState': True}
  previous = 0.
  for _ in range(40):
    frame(p, sm, authority=False, stopped=False)
    assert 0. <= p.output_a_target <= previous + MODEL_SWITCH_JERK * p.dt + 1e-9
    assert not p.output_should_stop and not p.model_controls_speed
    previous = float(p.output_a_target)
  assert previous > .5


@pytest.mark.parametrize('evidence', [arb.MapEvidence.CLEAR, arb.MapEvidence.UNKNOWN])
def test_degraded_mild_brake_is_not_a_hard_request(monkeypatch, evidence):
  p, sm = _setup_combined(monkeypatch, raw=-.4, v_ego=27.)
  p.combined_speed.map.evidence = lambda now=None: Evidence(evidence)
  sm.valid = {'radarState': False}
  for _ in range(12):
    frame(p, sm, authority=False, stopped=False, ceiling=0.)
    assert not p.combined_speed.output.hard
    assert p.combined_speed.output.reason is not arb.Reason.HARD_BRAKE


@pytest.mark.parametrize('kind', ['stop', 'signal', ''])
@pytest.mark.parametrize('button', ['resumeCruise', 'accelCruise'])
@pytest.mark.parametrize('path', ['pressed', 'toggle'])
def test_accumulated_driver_release_survives_model_sampling(monkeypatch, kind, button, path):
  from opendbc.car import structs
  p, sm = _setup_combined(monkeypatch)
  state = custom.SelfdriveStateSP.new_message()
  sm['selfdriveStateSP'] = state
  _stop_at(p, sm, kind)
  for _ in range(10):
    frame(p, sm, authority=True, stopped=True, accel=0.)
  # No direct event remains at the model frame; selfdrived saw the 100 Hz button edge.
  mask = 1 << int(getattr(structs.CarState.ButtonEvent.Type, button))
  if path == 'pressed':
    state.buttonsPressed = mask
  else:
    state.buttonsReleaseToggle = mask
  _model_go(sm)
  for _ in range(8):
    frame(p, sm, authority=False, stopped=False, ceiling=1.)
    assert p.combined_speed.output.go
    state.buttonsPressed = 0


@pytest.mark.parametrize('covered_to,expected', [(700., arb.MapEvidence.UNKNOWN), (1200., arb.MapEvidence.CLEAR)])
def test_full_horizon_coverage_controls_planner(monkeypatch, tmp_path, covered_to, expected):
  from tools.rivpilot.osm import testing
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import open_lookup, GpsSample
  # Retain geometry independently of coverage, including the final partial edge of the stopping horizon.
  monkeypatch.setattr(testing, 'PADDING_CELLS', range(-30, 31))
  path = testing.build_road_db(tmp_path / 'road.sqlite3', covered_to=covered_to)
  evidence = open_lookup([path])(GpsSample(*testing.position(650.), 90., 10., 100.))
  assert evidence.kind is expected
  p, sm = _setup_combined(monkeypatch, raw=-1., v_ego=10.)
  p.combined_speed.map.evidence = lambda now=None: evidence
  sm['modelV2'].position.x = [float(i) for i in range(33)]  # no kinematic stop inside this horizon
  sm['modelV2'].velocity.x = [9.] * 33  # non-stop slowdown: coverage still controls its admission
  for i in range(12):
    admitted = expected is arb.MapEvidence.UNKNOWN and i >= arb.ENTER_CONFIRM_FRAMES - 1
    frame(p, sm, authority=admitted, stopped=False)
    assert not p.combined_speed.output.hard
    if expected is arb.MapEvidence.CLEAR:
      assert p.output_a_target >= 0. and p.combined_speed.output.suppressed


def test_off_reference_records_base_and_preservation_policy():
  import json
  from pathlib import Path
  root = Path(__file__).resolve().parents[3]
  reference = root / 'openpilot/sunnypilot/selfdrive/controls/lib/tests/model_controls_speed_off_reference.json'
  assert json.loads(reference.read_text())['base'] == 'cc791d7044cf1423b0ae5c8599fd6b71a92c9ec8'
  assert json.loads(reference.read_text())['policy'] == 'braking-preservation-v2'


def test_driver_contract_is_documented():
  from pathlib import Path
  root = Path(__file__).resolve().parents[3]
  doc = (root / 'docs/COMBINED_SPEED.md').read_text()
  for section in ('## Settings and telemetry', '## Attribution', '## Limitations'):
    assert section in doc
  assert 'no road validation' in doc.lower()
  assert 'driver attention is required at every intersection' in doc.lower()
  assert 'RivianResumeEnabled' in doc


@pytest.mark.parametrize('evidence', [arb.MapEvidence.CLEAR, arb.MapEvidence.UNKNOWN])
def test_degraded_soft_ask_keeps_map_gate_and_strong_brake(monkeypatch, evidence):
  p, sm = _setup_combined(monkeypatch, raw=-1., v_ego=20.)
  p.combined_speed.map.evidence = lambda now=None: Evidence(evidence)
  sm.valid = {'radarState': False}
  previous = 0.
  for i in range(12):
    admitted = evidence is arb.MapEvidence.UNKNOWN and i >= arb.ENTER_CONFIRM_FRAMES - 1
    frame(p, sm, authority=admitted, stopped=False, ceiling=0.)
    assert not p.combined_speed.output.hard
    assert p.output_a_target == pytest.approx(-1. if admitted else 0.)
    previous = float(p.output_a_target)
  assert previous < 0. if evidence is arb.MapEvidence.UNKNOWN else previous == 0.
