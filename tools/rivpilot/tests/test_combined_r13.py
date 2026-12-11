"""Recorded-plan recovery, renewed stops, strict warnings and driver-release debounce."""
import ast
from pathlib import Path

import numpy as np
import pytest

from .recorded_plan_loop import recorded_run, samples, PREFERENCES
from .test_combined_r12 import ClosedLoop, arb, custom, _stop_at, _model_go


@pytest.mark.parametrize('sample', samples(), ids=lambda s: s['id'])
@pytest.mark.parametrize('preferred,cruise', PREFERENCES)
def test_recorded_motorway_shapes_recover_cruise(monkeypatch, sample, preferred, cruise):
  rows = recorded_run(monkeypatch, sample, preferred, cruise, seconds=60., road_class='motorway')
  assert np.mean([r['mph'] for r in rows[-200:]]) >= cruise - .5
  assert not any(r['model'] for r in rows[-200:])
  assert rows[2]['model']  # retained authority, not a refusal that never tested reset
  for prev, row in zip(rows, rows[1:], strict=False):
    if prev['model'] and not row['model']:
      assert row['a'] <= prev['a'] + .05 + 1e-8


def plateau_run(monkeypatch, plateau_s):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  md = r.source['modelV2']
  v, distance, rows = 20., 0., []
  for frame in range(800):
    plateau = 60 <= frame < 60 + round(plateau_s / .05)
    r.source['carState'].vEgo = v
    r.source['carState'].standstill = v < .01
    md.action.desiredAcceleration = 0. if plateau else -1.2
    md.action.shouldStop = v < .5
    md.velocity.x = [v] * 33 if plateau else [max(0., v * (1. - i / 32)) for i in range(33)]
    md.position.x = [max(1., v * 5.) * i / 32 for i in range(33)]
    a, stop, authority, reason = r.advance()
    rows.append({'frame': frame, 'v': v, 'a': a, 'stop': stop, 'authority': authority, 'reason': reason, 'plateau': plateau})
    if v < .01:
      break
    next_v = max(0., v + a * .05)
    distance += (v + next_v) * .025
    v = next_v
  assert v < .01
  return distance, rows


@pytest.mark.parametrize('plateau_s', [1., 2., 3.])
def test_strict_stop_after_plateau_has_no_second_braking_ramp(monkeypatch, plateau_s):
  _, rows = plateau_run(monkeypatch, plateau_s)
  resumed = rows[60 + round(plateau_s / .05)]
  assert resumed['authority'] and -1.2 - 1e-6 <= resumed['a'] <= 0.  # OFF ceiling may beat the comfort ramp
  assert rows[resumed['frame'] + 2]['a'] <= -1.2 + 1e-6
  assert resumed['reason'] == 'unmappedStop'  # fast bounded easing without mislabeling a soft brake as hard
  for row in rows:
    if not row['plateau']:
      assert row['authority'] and row['a'] <= 0.
      assert row['stop'] == (row['v'] < .5)  # the model's own shouldStop (v < 0.5 here); the stop is only held from STOPPED_V, a crawl is not a forced stop


@pytest.mark.parametrize('nonstop_frames', [1, 2, 3, 4, 5, 6])
def test_driver_release_requires_six_valid_nonstop_frames(monkeypatch, nonstop_frames):
  from opendbc.car import structs
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CONTROL_AHEAD)
  _stop_at(r.p, r.source, 'stop')
  for _ in range(6):
    assert r.advance()[1:3] == (True, True)
  r.source['selfdriveStateSP'].buttonsPressed = 1 << int(structs.CarState.ButtonEvent.Type.accelCruise)
  assert not r.advance()[1]
  r.source['selfdriveStateSP'].buttonsPressed = 0
  _model_go(r.source)
  for _ in range(nonstop_frames):
    assert not r.advance()[1]
  md = r.source['modelV2']
  md.action.shouldStop = True
  md.action.desiredAcceleration = -1.
  md.velocity.x = np.linspace(0., 5., 33).tolist()  # soft flag flicker, not a stopped tail
  for frame in range(8):
    a, stop, authority, _ = r.advance()
    expected_hold = nonstop_frames == 6 and frame >= 2
    assert stop == expected_hold
    assert authority == expected_hold
    if expected_hold:
      assert a <= 0.  # existing soft crawl hold is unchanged (NB5)


def test_invalid_frame_interrupts_release_reset(monkeypatch):
  from opendbc.car import structs
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CONTROL_AHEAD)
  _stop_at(r.p, r.source, 'stop')
  r.advance()
  r.source['selfdriveStateSP'].buttonsPressed = 1 << int(structs.CarState.ButtonEvent.Type.accelCruise)
  r.advance()
  r.source['selfdriveStateSP'].buttonsPressed = 0
  _model_go(r.source)
  for _ in range(5):
    r.advance()
  assert r.advance(radar_valid=False)[0] <= 0.
  for _ in range(5):
    r.advance()
  r.source['modelV2'].action.shouldStop = True
  r.source['modelV2'].action.desiredAcceleration = -1.
  r.source['modelV2'].velocity.x = np.linspace(0., 5., 33).tolist()
  for _ in range(8):
    assert r.advance()[1:3] == (False, False)


def test_only_strict_unmapped_stop_warns_and_warning_clears(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  path = Path(__file__).resolve().parents[3] / 'openpilot/selfdrive/ui/sunnypilot/onroad/model_speed_button.py'
  fn = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'model_map_warning')
  scope = {}
  exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), scope)
  md = r.source['modelV2']
  for strict in (False, True, False):
    md.action.desiredAcceleration = -.4
    md.velocity.x = [0.] * 33 if strict else [20.] * 33
    authority = r.advance()[2]
    if strict:
      assert authority
    msg = custom.LongitudinalPlanSP.new_message()
    r.p.combined_speed.publish(msg.combinedSpeed)
    assert scope['model_map_warning']({'longitudinalPlanSP': msg}, True, True) == strict
  msg.combinedSpeed.modelControls = False
  msg.combinedSpeed.suppressed = True
  assert not scope['model_map_warning']({'longitudinalPlanSP': msg}, True, True)
