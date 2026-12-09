"""Same synthetic matrix on host and native CI; timings are reported, never gated."""
from dataclasses import replace
import json
import os
from pathlib import Path

import pytest

from tools.rivpilot.sim.launch import PERSONALITIES, SCENARIOS, assert_safety, decode_accel, run_case, save_report
from tools.rivpilot.sim.rivian_plant import DT, PlantConfig, RivianPlant, stress_configs


@pytest.fixture(scope='module')
def report(tmp_path_factory):
  cases = []
  yield cases
  destination = Path(os.environ['LAUNCH_REPORT_DIR']) if 'LAUNCH_REPORT_DIR' in os.environ else tmp_path_factory.mktemp('launch')
  baseline = Path(os.environ['LAUNCH_BASELINE']) if 'LAUNCH_BASELINE' in os.environ else None
  save_report(destination, cases, baseline)


@pytest.mark.parametrize('scenario', SCENARIOS)
@pytest.mark.parametrize('personality', PERSONALITIES)
@pytest.mark.parametrize('combined', [False, True], ids=['OFF', 'ON'])
@pytest.mark.parametrize('ideal', [False, True], ids=['breakaway', 'ideal'])
def test_launch_matrix(report, scenario, personality, combined, ideal):
  case = run_case(scenario, personality, combined, PlantConfig.ideal() if ideal else PlantConfig(),
                  native=os.environ.get('LAUNCH_NATIVE') == '1')
  report.append(case)  # save failures too
  assert_safety(case)
  rows = case['rows']
  if 'stale' in scenario or 'invalid' in scenario:
    service = scenario.split('_')[0]
    key = service + ('_alive' if 'stale' in scenario else '_valid')
    assert any(not r[key] for r in rows), 'degraded input was not exercised'
    assert rows[-1][key], 'fresh input did not recover'
  if scenario in ('renewed_red', 'lead_restop'):
    assert rows[-1]['v'] == 0., 'renewed stop did not come to rest'
    assert rows[-1]['should_stop']
  if scenario in ('brake', 'gas', 'cancel'):
    key = 'active' if scenario == 'cancel' else scenario
    assert any(not r[key] if scenario == 'cancel' else r[key] for r in rows)
  if scenario == 'sign' and combined:
    assert any(r['combined_hold'] for r in rows[:200])
    assert any(r['combined_go'] for r in rows[200:]), 'driver release did not reach the arbiter'


@pytest.mark.parametrize('config', stress_configs(), ids=lambda p: f'threshold-{p.breakaway}')
@pytest.mark.parametrize('combined', [False, True])
def test_seeded_sweep(report, config, combined):
  case = run_case('green', combined=combined, config=config, native=os.environ.get('LAUNCH_NATIVE') == '1')
  report.append(case)
  assert_safety(case)


@pytest.mark.parametrize('threshold', [0., .5, .7, .9, 1.])
def test_static_threshold_and_ideal_control(threshold):
  plant = RivianPlant(replace(PlantConfig.ideal(), breakaway=threshold))
  for _ in range(150):
    plant.step(threshold)
  assert plant.x == plant.v == 0.
  for _ in range(30):
    plant.step(threshold + .1)
  assert plant.x > 0. and plant.v > 0.


@pytest.mark.parametrize('delay', [.2, .3, .4])
def test_independent_actuator_and_brake_release_delays(delay):
  plant = RivianPlant(replace(PlantConfig.ideal(), actuator_delay=delay, brake_release=.15))
  for _ in range(round((delay + .15) / DT) - 1):
    plant.step(1.)
    assert plant.v == 0.
  plant.step(1.)
  assert plant.v > 0.


def test_grade_load_drag_quantization_and_stop_hold():
  for grade in (-.05, .05):
    plant = RivianPlant(PlantConfig(grade=grade))
    for _ in range(100):
      plant.step(-.2)
    assert plant.v == plant.x == 0.
  light = RivianPlant(replace(PlantConfig.ideal(), inertia=1., moving_drag=.1), speed=1.)
  heavy = RivianPlant(replace(PlantConfig.ideal(), inertia=2., moving_drag=.1), speed=1.)
  light.step(1.)
  heavy.step(1.)
  assert light.a == pytest.approx(2 * heavy.a)
  uphill = RivianPlant(replace(PlantConfig.ideal(), grade=.05), speed=1.)
  uphill.step(0.)
  assert uphill.a < 0.
  sensor = RivianPlant(PlantConfig(wheel_quantum=.05), speed=.024)
  assert sensor.measured_v == 0.
  sensor.v = .026
  assert sensor.wheel_speed() == .05


def test_fixed_seed_and_full_loop_determinism():
  assert stress_configs() == stress_configs()
  assert stress_configs(1) != stress_configs(2)
  assert run_case('green') == run_case('green')


@pytest.mark.parametrize('accel', [-3.5, -.2, 0., .1, .5, 2.])
def test_wire_decoder_against_production_packer(accel):
  from opendbc.can import CANPacker
  from opendbc.car.rivian.riviancan import create_longitudinal
  message = create_longitudinal(CANPacker('rivian_primary_actuator'), 0, accel, True)
  assert decode_accel([message]) == pytest.approx(accel, abs=.005)


def test_safety_oracle_rejects_faults():
  # Ensure injected regression evidence cannot become a false green report.
  baseline = run_case('green')
  for key, value in [('finite', False), ('cap_respected', False), ('pedal_zeroing', False), ('pid_reset', False),
                     ('unauthorized_motion_frames', 1), ('positive_hold_frames', 1), ('min_gap_m', -1.)]:
    bad = {**baseline, 'metrics': {**baseline['metrics'], key: value}}
    with pytest.raises(AssertionError):
      assert_safety(bad)


def test_report_baseline_pairing(tmp_path):
  case = run_case('lead_restop')
  # A saved comparison must match both mode and physical parameters, not just scenario.
  reference = [{**case, 'metrics': {**case['metrics'], 'min_gap_m': case['metrics']['min_gap_m'] + 1.}}]
  baseline = tmp_path / 'baseline.json'
  baseline.write_text(json.dumps(reference))
  save_report(tmp_path, [case], baseline)
  report = json.loads((tmp_path / 'launch.json').read_text())[0]
  assert report['baseline_matched']
  assert report['metrics']['min_gap_m_vs_baseline'] == pytest.approx(-1.)
  case['combined'] = True
  save_report(tmp_path, [case], baseline)
  report = json.loads((tmp_path / 'launch.json').read_text())[0]
  assert not report['baseline_matched']
  assert report['metrics']['min_gap_m_vs_baseline'] is None
