"""Native MPC safety regression: ideal 20 Hz plant, real planner/update and SubMaster.

This deliberately runs separately from the compiler-free suite. Only Params, map
lookup, socket transport and unrelated SP cap controllers are isolated. Acceleration
is applied without actuator lag; these are planner regressions, not road validation.
"""
import gzip
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tools.rivpilot.tests import host_env
# Fail collection, never skip or install a substitute, if the native solver is absent.
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import acados_ocp_solver_pyx as native
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner, CONTROL_N_T_IDX
from openpilot.selfdrive.controls.lib.drive_helpers import get_accel_from_plan
from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP, LongitudinalPlanSource
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import CombinedSpeedControl
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import MapCorroboration
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import MapEvidence
from openpilot.cereal import messaging, custom
from opendbc.car import structs

DT = .05
MPH = .44704
REPORT = Path(os.environ.get('ACADOS_REPORT_DIR', 'acados-report'))


class Rig:
  def __init__(self, patch, enabled, speed=29.):
    assert native.__file__.endswith('.so'), native.__file__
    params = host_env.MemoryParams({'RivPilotCombinedSpeed': enabled})
    patch.setattr('openpilot.selfdrive.controls.lib.longitudinal_planner.Params', lambda: params)
    patch.setattr(LongitudinalPlannerSP, '__init__', lambda self, *args: setattr(self, 'source', LongitudinalPlanSource.cruise))
    patch.setattr(LongitudinalPlannerSP, 'update', lambda self, sm: None)
    patch.setattr(LongitudinalPlannerSP, 'update_targets', lambda self, sm, v, a, cruise: (cruise, a))
    patch.setattr('openpilot.selfdrive.controls.lib.longitudinal_planner.CombinedSpeedControl',
                  lambda p: CombinedSpeedControl(p, MapCorroboration(None, start_thread=False)))
    patch.setattr(messaging, 'Poller', Mock)
    patch.setattr(messaging, 'sub_sock', lambda *args, **kwargs: Mock())
    cp = structs.CarParams(openpilotLongitudinalControl=True, longitudinalActuatorDelay=.35, steerRatio=15., wheelbase=3.)
    self.p = LongitudinalPlanner(cp, structs.CarParamsSP(), init_v=speed)
    assert type(self.p.mpc) is LongitudinalMpc
    assert type(self.p.mpc.solver) is native.AcadosOcpSolverCython
    self.services = ['carState', 'radarState', 'modelV2', 'controlsState', 'selfdriveState', 'vehicleParameters', 'selfdriveStateSP']
    self.sm = messaging.SubMaster(self.services)
    self.source = {s: getattr(messaging.new_message(s), s) for s in self.services}
    self.source['carState'].vCruise = 65 * MPH * 3.6
    self.source['controlsState'].longControlState = 'pid'
    self.source['selfdriveState'].enabled = True
    self.source['selfdriveState'].personality = 'standard'
    self.source['modelV2'].init('leadsV3', 2)
    self.t = 100.
    self.evidence = MapEvidence.CLEAR
    self.road = 'motorway'
    self.p.combined_speed.map.evidence = lambda now=None: SimpleNamespace(
      kind=self.evidence, control_kind='signal' if self.evidence == MapEvidence.CONTROL_AHEAD else '', distance_m=150.,
      applies=True, mono_time=self.t, status='', horizon_m=400., highway=self.road)
    self.speed, self.accel, self.distance = speed, 0., 0.

  def step(self, raw=0., gap=None, lead_v=0., lead_a=0., stop_plan=False, recorded=None):
    self.t += DT
    cs = self.source['carState']
    cs.vEgo, cs.aEgo, cs.standstill = self.speed, self.accel, self.speed < .01
    md = self.source['modelV2']
    times = np.linspace(0., 10., 33)
    md.position.t = times.tolist()
    md.velocity.x = (np.linspace(self.speed, 0., 33) if stop_plan else np.full(33, max(0., self.speed - 1.))).tolist()
    md.position.x = (times * max(1., self.speed - 1.)).tolist()
    if recorded:
      md.position.t = recorded['times']
      md.velocity.x = (np.asarray(recorded['plan']['v']) * self.speed).tolist()
      md.position.x = (np.asarray(recorded['plan']['x']) * self.speed).tolist()
    md.action.desiredAcceleration = raw
    md.action.shouldStop = stop_plan and self.speed < .5
    lead = self.source['radarState'].leadOne
    lead.present = gap is not None
    lead.dRel, lead.vLead, lead.vRel = gap or 0., lead_v, lead_v - self.speed
    lead.aLeadK, lead.aLeadTau, lead.modelProb = lead_a, 1.5, 1.
    # Consistent model/radar acceleration, with confidence enabling the real FCW path.
    for ml in md.leadsV3:
      ml.a = [lead_a] * 6
    events = []
    for s in self.services:
      event = messaging.new_message(s)
      setattr(event, s, self.source[s])
      event.valid, event.logMonoTime = True, int(self.t * 1e9)
      events.append(event.as_reader())
    self.sm.update_msgs(self.t, events)
    self.p.update(self.sm)
    assert self.p.combined_mpc_valid
    a = float(self.p.output_a_target)
    assert np.isfinite(a)
    mpc_a = float(get_accel_from_plan(self.p.v_desired_trajectory, self.p.a_desired_trajectory, CONTROL_N_T_IDX, action_t=.4))
    pub = custom.LongitudinalPlanSP.new_message()
    self.p.combined_speed.publish(pub.combinedSpeed)
    assert pub.combinedSpeed.modelControls == self.p.model_controls_speed
    closing = self.speed - lead_v
    row = {'t': self.t, 'v': self.speed, 'a': a, 'x': self.distance, 'gap': gap, 'lead_v': lead_v, 'closing': closing,
               'ttc': gap / closing if gap is not None and closing > 1e-6 else None,
               'fcw': bool(self.p.fcw), 'model': bool(self.p.model_controls_speed), 'mpc_a': mpc_a,
               'stop': bool(self.p.output_should_stop), 'reason': str(pub.combinedSpeed.reason), 'solve_s': float(self.p.mpc.solve_time)}
    next_v = max(0., self.speed + DT * a)
    self.distance += (self.speed + next_v) * DT / 2
    self.speed, self.accel = next_v, a
    return row

  def handback(self, enabled, pause=8.):
    # Enter before a motorway match, then provide affirmative nonbraking reset.
    self.road = ''
    self.evidence = MapEvidence.UNKNOWN
    for _ in range(8):
      self.step(-.8)
    if enabled:
      assert self.p.model_controls_speed
    self.road = 'motorway'
    self.evidence = MapEvidence.CLEAR
    for _ in range(round((1. + pause) / DT)):
      self.step()
    if enabled:
      assert not self.p.model_controls_speed
    # Start the comparison at exactly the requested speed, retaining planner history.
    self.distance = 0.


def summary(rows):
  gaps = [r['gap'] for r in rows if r['gap'] is not None]
  ttcs = [r['ttc'] for r in rows if r['ttc'] is not None]
  stopped = next((r for r in rows if r['v'] < .01), None)
  return {'min_gap': min(gaps) if gaps else None, 'min_ttc': min(ttcs) if ttcs else None,
              'peak_decel': -min(r['a'] for r in rows), 'fcw': any(r['fcw'] for r in rows),
              'stop_distance': stopped['x'] if stopped else None, 'end_mph': rows[-1]['v'] / MPH,
              'max_closing_accel': max((r['a'] for r in rows if r['gap'] is not None and r['closing'] > .01), default=None),
              'brake_time': next((i * DT for i, r in enumerate(rows) if r['a'] < -.1), None),
              'frames': len(rows), 'max_solve_ms': 1000 * max(r['solve_s'] for r in rows)}


def save(name, runs):
  REPORT.mkdir(parents=True, exist_ok=True)
  report = {mode: {'summary': summary(rows), 'rows': rows} for mode, rows in runs.items()}
  (REPORT / f'{name}.json').write_text(json.dumps(report, indent=2) + '\n')
  brief = {mode: value['summary'] for mode, value in report.items()}
  print(name, json.dumps(brief))
  if os.environ.get('GITHUB_STEP_SUMMARY'):
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
      f.write(f'### {name}\n```json\n{json.dumps(brief, indent=2)}\n```\n')
  return brief


@pytest.mark.parametrize('scenario', ['closing', 'queue', 'cut_in', 'signal'])
def test_lead_comparison(scenario):
  runs = {}
  for enabled in (False, True):
    with pytest.MonkeyPatch.context() as patch:
      r = Rig(patch, enabled)
      r.handback(enabled)
      r.speed = r.p.v_desired_filter.x = 29.
      lead_v = 26. if scenario == 'cut_in' else 24.
      lead_x = 25. if scenario == 'cut_in' else 40.
      if scenario == 'signal':
        r.evidence = MapEvidence.CONTROL_AHEAD
      rows = []
      for _ in range(800):
        lead_a = -2. if scenario in ('queue', 'signal') and lead_v > 0. else 0.
        rows.append(r.step(-1.2, lead_x - r.distance, lead_v, lead_a, stop_plan=scenario == 'signal'))
        next_lead_v = max(0., lead_v + DT * lead_a)
        lead_x += (lead_v + next_lead_v) * DT / 2
        lead_v = next_lead_v
        if r.speed < .01 and lead_v == 0.:
          rows.append(r.step(-1.2, lead_x - r.distance, lead_v, stop_plan=scenario == 'signal'))
          break
      runs['ON' if enabled else 'OFF'] = rows
  stats = save(scenario, runs)
  on, off = stats['ON'], stats['OFF']
  # Absolute limits are independent of the baseline; comparisons allow only numeric noise.
  assert on['min_gap'] >= 5.
  assert on['min_ttc'] >= 2.
  assert on['min_gap'] >= off['min_gap'] - .001
  assert on['min_ttc'] >= off['min_ttc'] - .001
  assert on['max_closing_accel'] <= 1e-6
  assert not on['fcw'] or off['fcw']
  assert on['brake_time'] <= .5
  if scenario in ('queue', 'signal'):
    assert on['stop_distance'] is not None
  # The initial motorway gate refuses the request; sustained -1.2 is admitted after
  # three frames in r14. Do not mislabel this as an indefinitely refused request.
  if scenario != 'signal':
    assert not runs['ON'][0]['model']
  for row in runs['ON']:
    assert row['a'] <= max(-3.5, row['mpc_a']) + 1e-6


@pytest.mark.parametrize('pause', [2., 8.])
def test_renewed_stop(pause):
  runs = {}
  for enabled in (False, True):
    with pytest.MonkeyPatch.context() as patch:
      r = Rig(patch, enabled, speed=20.)
      r.handback(enabled, pause)
      r.speed = r.p.v_desired_filter.x = 20.
      rows = []
      for _ in range(800):
        rows.append(r.step(-1.8, stop_plan=True))
        if rows[-1]['v'] < .01:
          break
      runs['ON' if enabled else 'OFF'] = rows
  stats = save(f'renewed_{pause:g}s', runs)
  assert stats['ON']['stop_distance'] is not None
  assert stats['ON']['stop_distance'] <= 20.**2 / (2 * 1.8) + 3.  # existing stub probe's bound
  previous = 0.
  for row in runs['ON'][:10]:
    assert previous - .4 - 1e-6 <= row['a'] <= 0.
    previous = row['a']
  assert runs['ON'][4]['a'] == pytest.approx(-1.8)


@pytest.mark.parametrize('window', [0, 1, 2])
def test_recorded_recovery(window):
  fixture = Path(__file__).parents[1] / 'tests/fixtures/combined_recorded_plans.json.gz'
  assert hashlib.sha256(fixture.read_bytes()).hexdigest() == 'f6de86c3999f3bb4fa4d92275efb5efec2df08d972f6a959a83801e0199b7601'
  sample = json.loads(gzip.decompress(fixture.read_bytes()))['samples'][window]
  runs = {}
  for enabled in (False, True):
    with pytest.MonkeyPatch.context() as patch:
      r = Rig(patch, enabled, speed=48 * MPH)
      rows = []
      for frame in range(2400):
        r.road = '' if frame < 3 else 'motorway'
        r.evidence = MapEvidence.UNKNOWN if frame < 3 else MapEvidence.CLEAR
        i = frame % len(sample['plans'])
        raw = -.8 if frame < 3 else float(np.clip(.2 * (48 * MPH - r.speed), -.1, .1)) + sample['action_noise'][i]
        rows.append(r.step(raw, recorded={'times': sample['times'], 'plan': sample['plans'][i]}))
      runs['ON' if enabled else 'OFF'] = rows
  stats = save(f'recorded_{window}', runs)
  assert np.mean([r['v'] / MPH for r in runs['ON'][-200:]]) >= 64.5
  assert not any(r['model'] for r in runs['ON'][-200:])
  assert not stats['ON']['fcw']
