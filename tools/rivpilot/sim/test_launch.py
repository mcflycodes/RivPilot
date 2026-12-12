"""Host/native synthetic matrix; launch timings are reported, physical deficit has loose sanity bounds."""
from dataclasses import replace
from fnmatch import fnmatch
import json
import os
from pathlib import Path
import re
import sys

import pytest

from tools.rivpilot.sim.launch import PERSONALITIES, SCENARIOS, assert_safety, decode_longitudinal, run_case, save_report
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
  if scenario == 'green' and not combined:
    # Guard the qualitative physical deficit, not launch improvement targets.
    # Unlike positive_stationary_s (<.1 m/s), this excludes ideal-plant crawl.
    stationary = case['metrics']['positive_no_motion_s']
    assert stationary < .2 if ideal else stationary > .5
  if scenario == 'stationary_flicker':
    flicker = [r for r in rows if .55 <= r['t'] < .95]
    assert {r['model_should_stop'] for r in flicker} == {False, True}
    assert all(r['v'] == r['x'] == 0. for r in rows if r['t'] < .95)
    assert all(r['can'] <= 0. for r in flicker)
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


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('accel', [-3.5, -.2, 0., .1, .5, 2.])
def test_wire_decoder_against_production_packer(accel, enabled):
  from opendbc.can import CANPacker
  from opendbc.car.rivian.riviancan import create_longitudinal
  message = create_longitudinal(CANPacker('rivian_primary_actuator'), 0, accel, enabled)
  decoded = decode_longitudinal([message])
  assert decoded.accel == pytest.approx(accel, abs=.005)
  assert decoded.interface_enable == int(enabled)
  assert decoded.hold_request == 0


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


def wire_command(accel, enable, hold):
  from opendbc.can import CANPacker
  packet = CANPacker('rivian_primary_actuator').make_can_msg('ACM_longitudinalRequest', 0, {
    'ACM_AccelerationRequest': accel, 'ACM_longInterfaceEnable': enable, 'ACM_VehicleHoldRequest': hold,
  })
  return decode_longitudinal([packet])


def apply_wire(plant, command):
  plant.step(command.accel, interface_enable=command.interface_enable, hold_request=command.hold_request)


@pytest.mark.parametrize('enable', range(4))
@pytest.mark.parametrize('hold', range(4))
def test_wire_control_fields(enable, hold):
  command = wire_command(.73, enable, hold)
  assert (command.accel, command.interface_enable, command.hold_request) == (.73, enable, hold)


@pytest.mark.parametrize('enable', [0, 2, 3])
@pytest.mark.parametrize('accel', [-2., 2.])
@pytest.mark.parametrize('speed', [0., 1.])
def test_disabled_interface_ignores_acceleration(enable, accel, speed):
  plant = RivianPlant(PlantConfig.ideal(), speed=speed)
  command = wire_command(accel, enable, 0)
  for _ in range(50):
    apply_wire(plant, command)
    assert plant.applied == 0.
    assert plant.v == speed


@pytest.mark.parametrize('frames', [10, 80])
def test_disable_flushes_pending_and_active_propulsion(frames):
  plant = RivianPlant()
  for _ in range(frames):
    apply_wire(plant, wire_command(2., 1, 0))
  apply_wire(plant, wire_command(2., 0, 0))
  assert plant.applied == 0. and plant.a <= 0.
  for _ in range(100):
    apply_wire(plant, wire_command(0., 1, 0))
    assert plant.applied == 0. and plant.a <= 0.
  if frames == 10:
    assert plant.x == plant.v == 0.


@pytest.mark.parametrize('enable', [0, 1])
@pytest.mark.parametrize('speed', [0., 1.])
@pytest.mark.parametrize('grade', [-.05, .05])
def test_can_hold_overrides_propulsion_and_releases(enable, speed, grade):
  plant = RivianPlant(PlantConfig(grade=grade), speed=speed)
  hold = wire_command(2., enable, 1)
  for _ in range(150):
    apply_wire(plant, hold)
    assert plant.a <= 0.
  assert plant.v == 0. and plant.brake_held
  if speed == 0.:
    assert plant.x == 0.
  # Hold cleared, but zero acceleration cannot revive the discarded +2 request.
  for _ in range(10):
    apply_wire(plant, wire_command(0., 1, 0))
    assert plant.v == 0.
  for _ in range(100):
    apply_wire(plant, wire_command(2., 1, 0))
  assert plant.v > 0. and not plant.brake_held


def test_workflow_covers_loaded_harness_dependencies():
  # Exercise the imports when this test runs alone as well as after the matrix.
  run_case('green')
  root = Path(__file__).resolve().parents[3]
  workflow = (root / '.github/workflows/acados-lead.yaml').read_text()
  patterns = re.findall(r"^      - '([^']+)'", workflow, re.M)
  missing = set()
  for module in list(sys.modules.values()):
    filename = getattr(module, '__file__', None)
    if not filename:
      continue
    path = Path(filename).resolve()
    if not path.is_file() or not path.is_relative_to(root) or '.venv' in path.parts:
      continue
    relative = path.relative_to(root).as_posix()
    if not any(fnmatch(relative, pattern) for pattern in patterns):
      missing.add(relative)
  assert not missing, f'Imported dependencies missing from workflow path filter: {sorted(missing)}'
