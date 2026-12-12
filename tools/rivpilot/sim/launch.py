"""Production planner -> published plan -> 100 Hz LongControl -> Rivian CAN -> plant.

Run host/native in separate processes. Native mode MUST load the real shared
library; it cannot fall back to the deterministic solver-result seam. Socket I/O,
Params, map evidence and unrelated SP speed-cap controllers are isolated.
"""
import argparse
from dataclasses import asdict, dataclass
import importlib
import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest

from tools.rivpilot.tests import host_env
from tools.rivpilot.sim.rivian_plant import DT, PlantConfig, RivianPlant, stress_configs
from openpilot.cereal import log, messaging
from opendbc.car import structs
from opendbc.car.rivian.interface import CarInterface
from opendbc.car.rivian.values import CAR, CarControllerParams
from opendbc.car.rivian.carcontroller import CarController
from openpilot.selfdrive.controls.lib.longcontrol import LongControl
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP, LongitudinalPlanSource
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import CombinedSpeedControl
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import MapCorroboration, Evidence
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import MapEvidence

PERSONALITIES = ('aggressive', 'standard', 'relaxed')
SCENARIOS = ('green', 'lead_one', 'lead_two', 'flicker', 'stationary_flicker', 'renewed_red', 'lead_restop', 'brake', 'gas', 'cancel', 'sign',
             'model_stale', 'model_invalid', 'radar_stale', 'radar_invalid', 'hover_0', 'hover_0.8', 'hover_1.5')
GO = 1.
DURATION = 10.


def load_planner(native):
  if native:
    solver = importlib.import_module('openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.acados_ocp_solver_pyx')
    assert solver.__file__.endswith('.so'), 'native mode requires compiled acados'
  else:
    # Reuse the compiler-free suite's existing import/result seam, never on native runs.
    importlib.import_module('openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed')
  return importlib.import_module('openpilot.selfdrive.controls.lib.longitudinal_planner')


class SyntheticMPC:
  """Deterministic solver-result seam; NOT a substitute validation of MPC safety.

  Recomputes trajectories from feedback and both lead tracks. The production
  interpolation, final candidate selection and stop arbitration remain intact.
  """
  crash_cnt = 0
  solution_status = 0
  solve_valid = True
  solve_time = 0.
  source = log.LongitudinalPlan.LongitudinalPlanSource.lead0

  def __init__(self, dt=.05):
    from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS
    self.times = T_IDXS.copy()
    self.v = 0.
    self.a_solution = np.zeros(13)
    self.v_solution = np.zeros(13)
    self.j_solution = np.zeros(12)

  def set_weights(self, prev_accel_constraint, personality):
    pass

  def set_cur_state(self, v, a):
    self.v = v

  def update(self, model, radar, personality):
    accel = 1.6
    for lead in (radar.leadOne, radar.leadTwo):
      if lead.present:
        accel = min(accel, .4 * (lead.dRel - 6. - 1.5 * self.v) + .8 * (lead.vLead - self.v))
    accel = float(np.clip(accel, -3.5, 1.6))
    self.a_solution[:] = accel
    self.v_solution = np.maximum(0., self.v + accel * self.times)


class Publisher:
  def __init__(self):
    self.messages = {}

  def send(self, service, event):
    with log.Event.from_bytes(event.to_bytes()) as decoded:
      self.messages[service] = decoded.to_dict()[service]


def publish_sp(self, sm, pm, **kwargs):
  # Only unrelated SP publication fields are isolated; Combined uses its real publisher.
  event = messaging.new_message('longitudinalPlanSP')
  self.combined_speed.publish(event.longitudinalPlanSP.combinedSpeed)
  pm.send('longitudinalPlanSP', event)


@dataclass(frozen=True)
class LongitudinalCommand:
  accel: float
  interface_enable: int
  hold_request: int


def decode_longitudinal(messages):
  """0x160: Motorola accel 23|11 (.01/-10.24), enable 37|2, hold 39|2."""
  matches = [data for address, data, bus in messages if address == 0x160 and bus == 0]
  assert len(matches) == 1
  data = matches[0]
  return LongitudinalCommand(round(((int.from_bytes(data[2:4], 'big') >> 5) & 0x7ff) * .01 - 10.24, 2),
                             (data[4] >> 4) & 3, (data[4] >> 6) & 3)


def decode_accel(messages):
  return decode_longitudinal(messages).accel


class LaunchRig:
  def __init__(self, patch, native, combined, personality, config, scenario):
    module = load_planner(native)
    params = host_env.MemoryParams({'RivPilotCombinedSpeed': combined, 'RivianAngleSteerMinSpeed': 0})
    patch.setattr(module, 'Params', lambda: params)
    patch.setattr(importlib.import_module('openpilot.common.params'), 'Params', lambda: params)
    patch.setattr(LongitudinalPlannerSP, '__init__', lambda self, *args: setattr(self, 'source', LongitudinalPlanSource.cruise))
    patch.setattr(LongitudinalPlannerSP, 'update', lambda self, sm: None)
    patch.setattr(LongitudinalPlannerSP, 'update_targets', lambda self, sm, v, a, cruise: (cruise, a))
    patch.setattr(LongitudinalPlannerSP, 'publish_longitudinal_plan_sp', publish_sp)
    patch.setattr(module, 'CombinedSpeedControl', lambda p: CombinedSpeedControl(p, MapCorroboration(None, start_thread=False)))
    patch.setattr(messaging, 'Poller', Mock)
    patch.setattr(messaging, 'sub_sock', lambda *args, **kwargs: Mock())
    if not native:
      patch.setattr(module, 'LongitudinalMpc', SyntheticMPC)
    self.cp = CarInterface.get_non_essential_params(CAR.RIVIAN_R1)
    self.cp.openpilotLongitudinalControl = True
    self.cp_sp = structs.CarParamsSP()
    self.plant = RivianPlant(config, float(scenario.split('_')[1]) if scenario.startswith('hover_') else 0.)
    self.p = module.LongitudinalPlanner(self.cp, self.cp_sp, init_v=self.plant.v)
    if native:
      from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc
      assert type(self.p.mpc) is LongitudinalMpc
      assert type(self.p.mpc.solver).__module__.endswith('acados_ocp_solver_pyx')
    self.long = LongControl(self.cp, self.cp_sp)
    self.controller = CarController({'pt': 'rivian_primary_actuator'}, self.cp, self.cp_sp)
    self.cs = SimpleNamespace(out=structs.CarState(), vdm_adas_status=[], hands_on_level=1, eac_status=1, eac_error_code=0,
                              acm_lka_hba_cmd=dict.fromkeys(('ACM_hbaSysState', 'ACM_hbaLamp', 'ACM_hbaOnOffState', 'ACM_slifOnOffState'), 0),
                              sccm_wheel_touch=dict.fromkeys(('SCCM_WheelTouch_Counter', 'SCCM_WheelTouch_HandsOn',
                                'SCCM_WheelTouch_CapacitiveValue', 'SCCM_WheelTouch_Calibration', 'SCCM_WheelTouch_ResistiveValue'), 0))
    self.services = ['carState', 'radarState', 'modelV2', 'controlsState', 'selfdriveState', 'vehicleParameters', 'selfdriveStateSP']
    self.sm = messaging.SubMaster(self.services)
    self.source = {s: getattr(messaging.new_message(s), s) for s in self.services}
    self.source['carState'].vCruise = 36.
    self.source['selfdriveState'].personality = personality
    self.source['modelV2'].init('leadsV3', 2)
    self.pm = Publisher()
    self.scenario, self.t = scenario, 0.
    self.settled_stop = False
    self.lead_x, self.lead_v = 8., 0.
    self.p.combined_speed.map.evidence = lambda now=None: Evidence(
      kind=MapEvidence.CONTROL_AHEAD, control_kind='stop' if scenario == 'sign' else 'signal', distance_m=8.,
      applies=True, mono_time=100. + self.t, status='', horizon_m=400., highway='')
    self.plan: dict[str, Any] = {'aTarget': 0., 'shouldStop': True}

  def step(self, frame):
    self.t = frame * DT
    t, scenario, plant = self.t, self.scenario, self.plant
    go = t >= GO
    renewed = scenario in ('renewed_red', 'lead_restop') and t >= 3.
    flicker = scenario == 'flicker' and 1.5 <= t < 2.1 and frame % 20 < 5
    degraded = ('stale' in scenario or 'invalid' in scenario) and 1. <= t < 2.5
    # Degraded cases retain an actual red/stop observation until fresh input returns.
    # Do not pretend this fixture implements selfdrived's invalid-service disengagement.
    stop = not go or renewed or flicker or degraded
    sign_wait = scenario == 'sign' and t < 2.
    if sign_wait:
      stop = True
    brake = scenario == 'brake' and 2. <= t < 2.5
    gas = scenario == 'gas' and 2. <= t < 2.5
    active = not (scenario == 'cancel' and t >= 2.)
    cs = self.source['carState']
    cs.vEgo, cs.vEgoRaw, cs.aEgo = plant.measured_v, plant.measured_v, plant.measured_a
    cs.standstill, cs.brakePressed, cs.gasPressed = plant.measured_v < .01, brake, gas
    cs.cruiseState.enabled = active
    cs.gearShifter = 'drive'
    self.source['selfdriveState'].enabled = active
    self.source['controlsState'].longControlState = self.long.long_control_state
    self.source['selfdriveStateSP'].buttonsPressed = (1 << int(structs.CarState.ButtonEvent.Type.accelCruise)
                                                    if scenario == 'sign' and 200 <= frame < 205 else 0)
    has_lead = scenario in ('lead_one', 'lead_two', 'lead_restop')
    lead_a = (1.5 if go else 0.) if not renewed else (-2.5 if self.lead_v > 0. else 0.)
    gap = self.lead_x - plant.x if has_lead else None
    if frame % 5 == 0:
      md = self.source['modelV2']
      times = np.asarray(ModelConstants.T_IDXS)
      # Every input is synthetic; the gentle command ramps through the breakaway stress range.
      raw = -1.2 if stop else min(1.6, .1 + .6 * (t - GO))
      if scenario.startswith('hover_'):
        center = float(scenario.split('_')[1])
        raw = float(np.clip(2. * (max(0., center + .08 * math.sin(4. * t)) - plant.measured_v), -.5, .5))
        stop = center == 0. and math.sin(4. * t) <= 0.
      stationary_flicker = scenario == 'stationary_flicker' and .55 <= t < .95
      if stationary_flicker:
        # Stop-flag noise before any actionable go: alternate at the model rate,
        # retaining zero desired acceleration and a stopped trajectory.
        raw = 0.
      speeds = np.maximum(0., plant.measured_v + (-1.2 if stop else 1.5) * times)
      md.position.t = times.tolist()
      md.position.x = np.cumsum(speeds * np.diff(times, prepend=0.)).tolist()
      md.velocity.x = speeds.tolist()
      md.action.desiredAcceleration, md.action.shouldStop = raw, stop and plant.measured_v < .5
      if stationary_flicker:
        md.action.shouldStop = (frame // 5) % 2 == 0
      for lead_name in ('leadOne', 'leadTwo'):
        lead = getattr(self.source['radarState'], lead_name)
        lead.present = has_lead and lead_name == ('leadTwo' if scenario == 'lead_two' else 'leadOne')
        lead.dRel, lead.vLead, lead.vRel = gap or 0., self.lead_v, self.lead_v - plant.measured_v
        lead.aLeadK, lead.aLeadTau, lead.modelProb = lead_a, 1.5 if lead_a >= 0 else .1, 1.
      for lead in md.leadsV3:
        lead.a = [lead_a] * 6
      events = []
      bad_service = 'modelV2' if scenario.startswith('model_') else 'radarState'
      for name in self.services:
        if degraded and 'stale' in scenario and name == bad_service:
          continue  # actual SubMaster timeout, not a manually forced alive bit
        event = messaging.new_message(name)
        setattr(event, name, self.source[name])
        event.valid = not (degraded and 'invalid' in scenario and name == bad_service)
        event.logMonoTime = int((100. + t) * 1e9)
        events.append(event.as_reader())
      self.sm.update_msgs(100. + t, events)
      self.p.update(self.sm)
      self.p.publish(self.sm, self.pm)
      self.plan = self.pm.messages['longitudinalPlan']
    a = float(self.long.update(active, cs, self.plan['aTarget'], self.plan['shouldStop'],
                               (CarControllerParams.ACCEL_MIN, CarControllerParams.ACCEL_MAX)))
    cc = structs.CarControl(enabled=active, longActive=active)
    cc.actuators.accel, cc.actuators.longControlState = a, self.long.long_control_state
    cc.cruiseControl.cancel = not active
    self.cs.out = cs
    _, messages = self.controller.update(cc.as_reader(), structs.CarControlSP(), self.cs, int(t * 1e9))
    wire = decode_longitudinal(messages)
    closing = plant.v - self.lead_v
    # A hold is a stop at rest, not an assertion that a moving vehicle halts instantly.
    # Independently prescribed initial/sign holds prevent a broken shouldStop from hiding launch.
    if renewed and plant.v == 0.:
      self.settled_stop = True
    expected_hold = (not go or sign_wait or degraded or self.settled_stop) and not scenario.startswith('hover_')
    hold = expected_hold or (self.plan['shouldStop'] and plant.v == 0.)
    row = {'t': t, 'v': plant.v, 'measured_v': plant.measured_v, 'x': plant.x, 'a': plant.a, 'target': self.plan['aTarget'],
               'should_stop': self.plan['shouldStop'], 'model_should_stop': bool(self.sm['modelV2'].action.shouldStop),
               'plan_finite': all(math.isfinite(v) for key in ('speeds', 'accels', 'jerks') for v in self.plan[key]),
               'pid': a, 'can': wire.accel, 'interface_enable': wire.interface_enable, 'hold_request': wire.hold_request, 'integral': float(self.long.pid.i),
               'state': int(self.long.long_control_state), 'active': active, 'brake': brake, 'gas': gas, 'hold': hold,
               'expected_hold': expected_hold, 'gap': gap, 'ttc': gap / closing if gap is not None and closing > 1e-6 else None,
               'model_alive': bool(self.sm.alive['modelV2']), 'radar_alive': bool(self.sm.alive['radarState']),
               'model_valid': bool(self.sm.valid['modelV2']), 'radar_valid': bool(self.sm.valid['radarState']),
               'combined_hold': bool(self.p.hold_stop), 'combined_go': bool(self.p.combined_speed.output.go)}
    plant.step(wire.accel, driver_brake=brake, interface_enable=wire.interface_enable, hold_request=wire.hold_request)
    self.lead_v = max(0., self.lead_v + lead_a * DT)
    self.lead_x += self.lead_v * DT
    return row


def metrics(rows, scenario='green'):
  intervention = next((r['t'] for r in rows if r['gas'] or r['brake'] or not r['active']), None)
  def autonomous(row):
    return row['t'] >= GO and (intervention is None or row['t'] < intervention)

  def milestone(speed, count):
    for i in range(len(rows) - count + 1):
      if all(autonomous(r) and r['measured_v'] >= speed for r in rows[i:i + count]):
        return round(rows[i]['t'] - GO, 3)
    return None

  def minimum(key):
    values = [r[key] for r in rows if r[key] is not None]
    return min(values) if values else None

  return {'go_to_motion_s': milestone(.3, 20), 'go_to_5_s': milestone(5., 10), 'intervention_at_s': intervention,
              'unauthorized_motion_frames': sum(r['hold'] and r['v'] > 1e-9 for r in rows),
              'positive_hold_frames': sum(r['hold'] and r['can'] > 1e-9 for r in rows),
              'min_gap_m': minimum('gap'), 'min_ttc_s': minimum('ttc'),
              'stop_distance_after_renewal_m': (rows[-1]['x'] - rows[300]['x']) if scenario in ('renewed_red', 'lead_restop') else None,
              'peak_can_jerk': max(abs(b['can'] - a['can']) / DT for a, b in zip(rows, rows[1:], strict=False)),
              'peak_plant_jerk': max(abs(b['a'] - a['a']) / DT for a, b in zip(rows, rows[1:], strict=False)),
              'cap_respected': all(CarControllerParams.ACCEL_MIN - .005 <= r['can'] <= CarControllerParams.ACCEL_MAX + .005 for r in rows),
              'pedal_zeroing': all(r['can'] == 0. for r in rows if r['gas'] or r['brake'] or not r['active']),
              'finite': all(r['plan_finite'] for r in rows) and all(
                math.isfinite(r[k]) for r in rows for k in ('v', 'x', 'a', 'target', 'pid', 'can', 'integral')),
              'pid_reset': all(r['integral'] == 0. for r in rows if r['state'] != int(structs.CarControl.Actuators.LongControlState.pid)),
              'chatter_count': sum(a['state'] != b['state'] for a, b in zip(rows, rows[1:], strict=False)),
              'go_to_first_motion_s': next((round(r['t'] - GO, 3) for r in rows if autonomous(r) and r['v'] > .01), None),
              'positive_no_motion_s': round(DT * sum(autonomous(r) and r['v'] < .01 and r['can'] > .1 for r in rows), 3),
              'positive_stationary_s': round(DT * sum(autonomous(r) and r['v'] < .1 and r['can'] > .1 for r in rows), 3)}


def run_case(scenario, personality='relaxed', combined=False, config=None, native=False):
  config = config or PlantConfig()
  with pytest.MonkeyPatch.context() as patch:
    rig = LaunchRig(patch, native, combined, personality, config, scenario)
    rows = [rig.step(i) for i in range(round(DURATION / DT))]
  return {'scenario': scenario, 'personality': personality, 'combined': combined, 'plant': asdict(config),
          'solver': 'native' if native else 'deterministic', 'metrics': metrics(rows, scenario), 'rows': rows}


def save_report(path, cases, baseline_path=None):
  path.mkdir(parents=True, exist_ok=True)
  reference = json.loads(baseline_path.read_text()) if baseline_path else []
  # Compare each ON case with its independent OFF baseline at identical plant/personality/scenario.
  for case in cases:
    baseline = next((c for c in cases if not c['combined'] and all(c[k] == case[k] for k in ('scenario', 'personality', 'plant', 'solver'))), None)
    for key in ('min_gap_m', 'min_ttc_s'):
      value, base = case['metrics'][key], baseline['metrics'][key] if baseline else None
      case['metrics'][key + '_vs_off'] = value - base if value is not None and base is not None else None
    prior = next((c for c in reference if all(c[k] == case[k] for k in ('scenario', 'personality', 'combined', 'plant', 'solver'))), None)
    case['baseline_matched'] = prior is not None
    for key in ('min_gap_m', 'min_ttc_s', 'stop_distance_after_renewal_m', 'peak_can_jerk', 'chatter_count'):
      value, base = case['metrics'][key], prior['metrics'][key] if prior else None
      case['metrics'][key + '_vs_baseline'] = value - base if value is not None and base is not None else None
  (path / 'launch.json').write_text(json.dumps(cases, allow_nan=False) + '\n')
  lines = ['# Synthetic launch baseline', '', 'Timings are observations, not improvement gates. Null means not reached in 10 s.',
           'Stress parameters are not vehicle calibration. Host MPC is a deterministic seam; native results are separate.', '',
           '| Scenario | Personality | Combined | Threshold | Motion s | 5 m/s s | Gap m | TTC s | Hold motion/propulsion |',
           '|---|---|---|---:|---:|---:|---:|---:|---:|']
  for c in cases:
    m = c['metrics']
    lines.append(f"| {c['scenario']} | {c['personality']} | {c['combined']} | {c['plant']['breakaway']} | "
                 + f"{m['go_to_motion_s']} | {m['go_to_5_s']} | {m['min_gap_m']} | {m['min_ttc_s']} | "
                 + f"{m['unauthorized_motion_frames']}/{m['positive_hold_frames']} |")
  (path / 'launch.md').write_text('\n'.join(lines) + '\n')


def assert_safety(case):
  m = case['metrics']
  assert m['finite'] and m['cap_respected'] and m['pedal_zeroing'] and m['pid_reset'], m
  assert m['unauthorized_motion_frames'] == m['positive_hold_frames'] == 0, m
  assert m['min_gap_m'] is None or m['min_gap_m'] > 0., m


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--native', action='store_true')
  parser.add_argument('--report', type=Path, required=True)
  parser.add_argument('--sweep', action='store_true')
  parser.add_argument('--baseline', type=Path, help='previous launch.json; report matching-case safety deltas')
  args = parser.parse_args()
  configs = [PlantConfig.ideal(), PlantConfig(), *stress_configs()] if args.sweep else [PlantConfig.ideal(), PlantConfig()]
  cases = [run_case(s, p, c, config, args.native) for s in SCENARIOS for p in PERSONALITIES for c in (False, True) for config in configs]
  save_report(args.report, cases, args.baseline)
  for case in cases:
    assert_safety(case)


if __name__ == '__main__':
  main()
