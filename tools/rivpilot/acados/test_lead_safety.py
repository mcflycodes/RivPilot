"""Native MPC safety regression: ideal 20 Hz plant, real planner/update and SubMaster.

This deliberately runs separately from the compiler-free suite. Only Params, map
lookup, socket transport and unrelated SP cap controllers are isolated. The default
plant is ideal; one case adds actuator lag. These are planner regressions, not road validation.
"""
from copy import deepcopy
import gzip
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from tools.rivpilot.tests import host_env
# Fail collection, never skip or install a substitute, if the native solver is absent.
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import acados_ocp_solver_pyx as native
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import long_mpc
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner, CONTROL_N_T_IDX, get_cruise_accel, ACCEL_MAX, ACCEL_MIN, A_CRUISE_MIN
from openpilot.selfdrive.controls.lib.drive_helpers import get_accel_from_plan
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner
from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP, LongitudinalPlanSource
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import CombinedSpeedControl, closing_lead
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import MapCorroboration, Evidence
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import MapEvidence
from openpilot.cereal import messaging, custom
from opendbc.car import structs

DT = .05
MPH = .44704
REPORT = Path(os.environ.get('ACADOS_REPORT_DIR', 'acados-report'))


class Rig:
  def __init__(self, patch, enabled, speed=29., lag=0., personality='standard'):
    self.lag = lag
    assert native.__file__.endswith('.so'), native.__file__
    params = host_env.MemoryParams({'RivPilotCombinedSpeed': enabled})
    patch.setattr(planner, 'Params', lambda: params)
    patch.setattr(LongitudinalPlannerSP, '__init__', lambda self, *args: setattr(self, 'source', LongitudinalPlanSource.cruise))
    patch.setattr(LongitudinalPlannerSP, 'update', lambda self, sm: None)
    patch.setattr(LongitudinalPlannerSP, 'update_targets', lambda self, sm, v, a, cruise: (cruise, a))
    patch.setattr(planner, 'CombinedSpeedControl',
                  lambda p: CombinedSpeedControl(p, MapCorroboration(None, start_thread=False)))
    patch.setattr(messaging, 'Poller', Mock)
    patch.setattr(messaging, 'sub_sock', lambda *args, **kwargs: Mock())
    cp = structs.CarParams(openpilotLongitudinalControl=True, longitudinalActuatorDelay=.35, steerRatio=15., wheelbase=3.)
    self.p = LongitudinalPlanner(cp, structs.CarParamsSP(), init_v=speed)
    assert type(self.p.mpc) is LongitudinalMpc
    assert type(self.p.mpc.solver) is native.AcadosOcpSolverCython
    self.services = ['carControl', 'carState', 'radarState', 'modelV2', 'controlsState', 'selfdriveState', 'vehicleParameters', 'selfdriveStateSP']
    self.sm = messaging.SubMaster(self.services)
    self.source = {s: getattr(messaging.new_message(s), s) for s in self.services}
    self.source['carState'].vCruise = 65 * MPH * 3.6
    self.source['controlsState'].longControlState = 'pid'
    self.source['selfdriveState'].enabled = True
    self.source['selfdriveState'].personality = personality
    self.source['modelV2'].init('leadsV3', 2)
    self.t = 100.
    self.evidence = MapEvidence.CLEAR
    self.road = 'motorway'
    self.p.combined_speed.map.evidence = lambda now=None: Evidence(
      kind=self.evidence, control_kind='signal' if self.evidence == MapEvidence.CONTROL_AHEAD else '', distance_m=150.,
      applies=True, mono_time=self.t, status='', horizon_m=400., highway=self.road)
    self.speed, self.accel, self.distance = speed, 0., 0.
    self.lead_tau = 1.5
    self.shadow_boost = AccelBoost()

  def step(self, raw=0., gap=None, lead_v=0., lead_a=0., stop_plan=False, recorded=None, track='leadOne',
           radar_valid=True, model_lead_a=None, ego_launch=False):
    self.t += DT
    cs = self.source['carState']
    cs.vEgo, cs.aEgo, cs.standstill = self.speed, self.accel, self.speed < .01
    md = self.source['modelV2']
    times = np.linspace(0., 10., 33)
    md.position.t = times.tolist()
    md.velocity.x = (np.linspace(self.speed, 0., 33) if stop_plan else np.full(33, max(0., self.speed - 1.))).tolist()
    md.position.x = (times * max(1., self.speed - 1.)).tolist()
    if ego_launch:
      md.velocity.x = (self.speed + .8 * times).tolist()
      md.position.x = (self.speed * times + .4 * times**2).tolist()
    if recorded:
      md.position.t = recorded['times']
      md.velocity.x = (np.asarray(recorded['plan']['v']) * self.speed).tolist()
      md.position.x = (np.asarray(recorded['plan']['x']) * self.speed).tolist()
    md.action.desiredAcceleration = raw
    md.action.shouldStop = stop_plan and self.speed < .5
    self.source['radarState'].leadOne.present = self.source['radarState'].leadTwo.present = False
    lead = getattr(self.source['radarState'], track)
    lead.present = gap is not None
    lead.radar = gap is not None  # these scenarios inject a matched radar track
    lead.dRel, lead.vLead, lead.vRel = gap or 0., lead_v, lead_v - self.speed
    # radard Track.update: first-order tau filter, rc=.45 s, DT=.05 s.
    self.lead_tau = 1.5 if abs(lead_a) < .5 else .9 * self.lead_tau
    lead.aLeadK, lead.aLeadTau, lead.modelProb = lead_a, self.lead_tau, 1.
    # Consistent model/radar acceleration, with confidence enabling the real FCW path.
    for ml in md.leadsV3:
      ml.a = [lead_a if model_lead_a is None else model_lead_a] * 6
    events = []
    for s in self.services:
      event = messaging.new_message(s)
      setattr(event, s, self.source[s])
      event.valid, event.logMonoTime = s != 'radarState' or radar_valid, int(self.t * 1e9)
      events.append(event.as_reader())
    self.sm.update_msgs(self.t, events)
    curve = deepcopy(self.p.curve_speed)
    previous_cruise, previous_output = self.p.a_cruise, self.p.output_a_target
    self.p.update(self.sm)
    assert self.p.combined_mpc_valid
    a = float(self.p.output_a_target)
    assert np.isfinite(a)
    mpc_a = float(get_accel_from_plan(self.p.v_desired_trajectory, self.p.a_desired_trajectory, CONTROL_N_T_IDX, action_t=.4))
    curve_offset = curve.update(self.sm['modelV2'], self.sm['vehicleParameters'].roll)
    stock_model = self.shadow_boost.update(self.sm, self.sm['modelV2'].action.desiredAcceleration + curve_offset, curve_offset)
    stock_cruise = get_cruise_accel(self.sm['carState'].vCruise / 3.6, self.sm['carState'].vEgo,
                                   previous_cruise, previous_output, DT, ACCEL_MAX, A_CRUISE_MIN)
    stock_bound = float(np.clip(min(stock_model, stock_cruise, mpc_a), ACCEL_MIN, ACCEL_MAX))
    if self.p.combined_active and closing_lead(self.sm):
      assert a <= stock_bound + 1e-6
      if previous_output > 0. and a < previous_output - DT - 1e-6:
        # The history-independent raw bound takes priority over comfort, even
        # when this particular shadow-OFF history would permit a softer entry.
        raw_bound = min(raw + curve_offset, stock_cruise, mpc_a)
        assert raw_bound < previous_output - DT + 1e-6
    pub = custom.LongitudinalPlanSP.new_message()
    self.p.combined_speed.publish(pub.combinedSpeed)
    assert pub.combinedSpeed.modelControls == self.p.model_controls_speed
    closing = self.speed - lead_v
    row = {'t': self.t, 'v': self.speed, 'a': a, 'x': self.distance, 'gap': gap, 'lead_v': lead_v, 'closing': closing,
               'ttc': gap / closing if gap is not None and closing > 1e-6 else None,
               'fcw': bool(self.p.fcw), 'guard': self.p.combined_lead_guard_remaining > 1e-6,
               'off_same_state': stock_bound, 'off_model': stock_model, 'previous_a': previous_output,
               'envelope': closing_lead(self.sm), 'source': str(self.p.mpc.source), 'lead_tau': self.lead_tau,
               'model': bool(self.p.model_controls_speed), 'mpc_a': mpc_a,
               'stop': bool(self.p.output_should_stop), 'reason': str(pub.combinedSpeed.reason), 'solve_s': float(self.p.mpc.solve_time)}
    applied = a if not self.lag else self.accel + DT / self.lag * (a - self.accel)
    row['applied_a'] = applied
    next_v = max(0., self.speed + DT * applied)
    self.distance += (self.speed + next_v) * DT / 2
    self.speed, self.accel = next_v, applied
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
  phase = [r['ttc'] for r in rows[10:] if r['ttc'] is not None and r['closing'] > .3]
  stopped = next((r for r in rows if r['v'] < .01), None)
  after_lead = [r for r in rows if 'after_lead_event_s' in r]
  signs = [np.sign(r['a']) for r in rows if abs(r['a']) > .01]
  lengths, active = [], 0
  for row in rows:
    if row['guard']:
      active += 1
    elif active:
      lengths.append(active * DT)
      active = 0
  if active:
    lengths.append(active * DT)
  return {'guard_episode_p90_s': float(np.percentile(lengths, 90)) if lengths else 0.,
              'accel_sign_changes': sum(bool(a != b) for a, b in zip(signs, signs[1:], strict=False)),
              'guard_toggles': sum(a['guard'] != b['guard'] for a, b in zip(rows, rows[1:], strict=False)),
              'peak_step': max((abs(a['a'] - b['a']) for a, b in zip(rows, rows[1:], strict=False)), default=0.),
              'min_gap': min(gaps) if gaps else None, 'min_ttc': min(ttcs) if ttcs else None,
              'closing_phase_ttc': min(phase) if phase else None,
              'peak_decel': -min(r['a'] for r in rows), 'fcw': any(r['fcw'] for r in rows),
              'stop_distance': stopped['x'] if stopped else None, 'end_mph': rows[-1]['v'] / MPH,
              'max_closing_accel': max((r['a'] for r in rows if r['gap'] is not None and r['closing'] > .01), default=None),
              'brake_time': next((i * DT for i, r in enumerate(rows) if r['a'] < -.1), None),
              'handback_s': next((r['after_lead_event_s'] for r in after_lead if not r['model']), None),
              'recovery_s': next((r['after_lead_event_s'] for r in after_lead if r['v'] / MPH >= 64.5), None),
              'recovery_64_s': next((r['after_lead_event_s'] for r in after_lead if r['v'] / MPH >= 64.), None),
              'below_60_after_lead_s': DT * sum(r['v'] / MPH < 60. for r in after_lead),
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
        raw = -1.2 if r.speed > lead_v + .01 else 0.
        rows.append(r.step(raw, lead_x - r.distance, lead_v, lead_a, stop_plan=scenario == 'signal'))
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
  assert on['closing_phase_ttc'] >= off['closing_phase_ttc'] - .001
  assert on['max_closing_accel'] <= 1e-6
  assert on['max_closing_accel'] <= off['max_closing_accel'] + 1e-6
  assert not on['fcw'] or off['fcw']
  assert on['brake_time'] <= .5
  if scenario in ('queue', 'signal'):
    assert on['stop_distance'] is not None
  # The guard brakes on frame zero without admitting authority (mapped control excepted).
  assert runs['ON'][0]['model'] == (scenario == 'signal')
  assert runs['ON'][0]['a'] <= -1.2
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
  # PR31 accepted ramp cost: 1.773 m at 20 m/s, rounded up to a 1.8 m tolerance.
  assert stats['ON']['stop_distance'] <= stats['OFF']['stop_distance'] + 1.8
  previous = 0.
  for row in runs['ON'][:10]:
    # Strict stops use the same OFF timing exception as ordinary admission.
    assert min(previous - .4, row['off_model'], row['mpc_a']) - 1e-6 <= row['a'] <= 0.
    assert row['a'] <= row['off_same_state'] + 1e-6
    previous = row['a']
  assert runs['ON'][4]['a'] == pytest.approx(-1.8)
  on_target = next(i for i, row in enumerate(runs['ON']) if row['a'] <= -1.78)
  off_target = next(i for i, row in enumerate(runs['OFF']) if row['a'] <= -1.78)
  assert on_target <= off_target + 1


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


@pytest.mark.parametrize('event', ['lane_change', 'pull_away', 'flicker'])
def test_native_post_lead_recovery(event):
  fixture = Path(__file__).parents[1] / 'tests/fixtures/combined_recorded_plans.json.gz'
  fixture = fixture.with_name('combined_post_lead_plan.json.gz')
  assert hashlib.sha256(fixture.read_bytes()).hexdigest() == '97d37fafa9b1871893855827aa7bd3e7a31e85dff0fd966345d7c9d30827a61a'
  sample = json.loads(gzip.decompress(fixture.read_bytes()))
  runs = {}
  for mode, enabled in [('MAIN', True), ('OFF', False), ('ON', True)]:
    with pytest.MonkeyPatch.context() as patch:
      previous_hold(patch, mode)
      r = Rig(patch, enabled, speed=65 * MPH)
      lead_x = 50.
      rows = []
      for n in range(1600):
        i = n % len(sample['plans'])
        lead_v = r.speed - 2. if n < 40 else r.speed + 3.
        present = n < 40 or event == 'pull_away' or (event == 'flicker' and n < 60 and n % 4 != 0)
        raw = float(np.clip(.2 * (48 * MPH - r.speed), -.1, .1)) + sample['action_noise'][i]
        rows.append(r.step(raw, lead_x - r.distance if present else None, lead_v,
                           recorded={'times': sample['times'], 'plan': sample['plans'][i]}))
        if n >= 40:
          rows[-1]['after_lead_event_s'] = (n - 40) * DT
        lead_x += lead_v * DT
      runs[mode] = rows
  stats = save('post_lead_' + event, runs)
  assert stats['ON']['handback_s'] <= 2.
  assert not any(row['model'] for row in runs['ON'][80:])
  assert min(row['v'] / MPH for row in runs['ON'][40:]) >= 60.
  assert np.mean([row['v'] / MPH for row in runs['ON'][-200:]]) >= 64.5
  assert stats['ON']['min_gap'] >= stats['OFF']['min_gap'] - .001
  assert stats['ON']['closing_phase_ttc'] >= stats['OFF']['closing_phase_ttc'] - .001

  if event == 'lane_change':
    assert stats['ON']['recovery_64_s'] <= stats['MAIN']['recovery_64_s'] + .2 + 1e-6


@pytest.mark.parametrize('scenario', ['hard_brake', 'lost', 'flickering', 'radar_invalid', 'stationary',
                                     'late_model_zero', 'late_model_positive', 'lead_two', 'aggressive', 'lag'])
def test_native_edge_cases(scenario):
  runs = {}
  for enabled in (False, True):
    with pytest.MonkeyPatch.context() as patch:
      r = Rig(patch, enabled, lag=.25 if scenario == 'lag' else 0.,
              personality='aggressive' if scenario == 'aggressive' else 'standard')
      # Equal initial physical and solver states: no speed teleport with leftover acceleration.
      lead_v = 0. if scenario == 'stationary' else 24.
      lead_x = 80. if scenario == 'stationary' else 30. if scenario == 'hard_brake' else 40.
      rows = []
      for n in range(600):
        lead_a = -4. if scenario == 'hard_brake' and lead_v > 0. else 0.
        gap = lead_x - r.distance
        visible = not (scenario == 'lost' and 20 <= n < 30 or scenario == 'flickering' and 20 <= n < 50 and n % 3 == 0)
        raw = 0. if scenario == 'late_model_zero' else .2 if scenario == 'late_model_positive' else -1.2
        if r.speed <= lead_v + .01:
          raw = 0.
        row = r.step(raw, gap if visible else None, lead_v, lead_a, track='leadTwo' if scenario == 'lead_two' else 'leadOne',
                     radar_valid=not (scenario == 'radar_invalid' and 20 <= n < 30))
        row['physical_gap'] = gap
        rows.append(row)
        next_lead_v = max(0., lead_v + DT * lead_a)
        lead_x += (lead_v + next_lead_v) * DT / 2
        lead_v = next_lead_v
        if gap <= 0. or r.speed < .01:
          break
      runs['ON' if enabled else 'OFF'] = rows
  stats = save('edge_' + scenario, runs)
  on, off = stats['ON'], stats['OFF']
  assert on['min_gap'] >= off['min_gap'] - .001
  assert on['closing_phase_ttc'] >= off['closing_phase_ttc'] - .001
  assert on['max_closing_accel'] <= off['max_closing_accel'] + 1e-6
  assert not on['fcw'] or off['fcw']
  assert min(r['physical_gap'] for r in runs['ON']) >= min(r['physical_gap'] for r in runs['OFF']) - .001
  # Late stationary detection and severe braking can be physically unavoidable
  # at the stock -3.5 m/s² limit: retain contact/FCW evidence, never call that safe.
  if scenario == 'lead_two':
    assert all(r['model'] for r in runs['ON'][2:])
    assert runs['ON'][-1]['gap'] >= runs['OFF'][-1]['gap'] - .001
    assert runs['ON'][0]['source'] == '2'  # cereal lead1 (radar track two), not e2e
  if scenario in ('stationary', 'hard_brake'):
    assert on['fcw'] and off['fcw']
  else:
    assert on['min_gap'] >= 5.
  for row in runs['ON']:
    assert row['a'] <= max(-3.5, row['mpc_a']) + 1e-6


@pytest.mark.parametrize('delta', [.5, 1.])
@pytest.mark.parametrize('headway', [1.6, 2.])
def test_native_guard_settling(delta, headway):
  runs = {}
  for enabled in (False, True):
    with pytest.MonkeyPatch.context() as patch:
      r = Rig(patch, enabled)
      lead_v, lead_x = 29. - delta, 29. * headway
      rows = []
      for _ in range(1200):
        rows.append(r.step(-.15, lead_x - r.distance, lead_v))
        lead_x += lead_v * DT
      runs['ON' if enabled else 'OFF'] = rows
  stats = save(f'settling_{delta}_{headway}', runs)
  assert stats['ON']['guard_toggles'] <= 2
  assert stats['ON']['accel_sign_changes'] <= stats['OFF']['accel_sign_changes'] + 2
  assert stats['ON']['min_gap'] >= 5.
  assert stats['ON']['min_ttc'] >= 2.
  assert not stats['ON']['fcw']
  assert not any(r['model'] for r in runs['ON'])


@pytest.mark.parametrize('missing', [10, 15, 16, 30])
@pytest.mark.parametrize('raw', [-.3, -.5])
def test_native_guard_only_dropout(missing, raw):
  runs = {}
  for mode, enabled in [('MAIN', True), ('OFF', False), ('ON', True)]:
    with pytest.MonkeyPatch.context() as patch:
      previous_hold(patch, mode)
      r = Rig(patch, enabled)
      lead_v, lead_x = 27., 50.
      rows = []
      for n in range(400):
        gap = lead_x - r.distance
        row = r.step(raw if r.speed > lead_v else 0., gap if not 20 <= n < 20 + missing else None, lead_v)
        row['physical_gap'] = gap
        rows.append(row)
        lead_x += lead_v * DT
      runs[mode] = rows
  stats = save(f'guard_dropout_{missing}_{abs(raw)}', runs)
  assert not any(r['model'] for r in runs['ON'])
  assert all(r['guard'] for r in runs['ON'][20:34]) if missing >= 15 else all(r['guard'] for r in runs['ON'][20:30])
  if missing >= 16:
    assert not runs['ON'][35]['guard']
  assert min(r['physical_gap'] for r in runs['ON']) >= 5.
  assert stats['ON']['min_ttc'] >= 2.
  assert not stats['ON']['fcw']

  # No-track timing and output remain the previous policy through dropout.
  for before, after in zip(runs['MAIN'][:20 + missing], runs['ON'][:20 + missing], strict=True):
    assert before['guard'] == after['guard']
    assert before['a'] == pytest.approx(after['a'], abs=1e-7)


@pytest.mark.parametrize('ttc', [16., 20.])
def test_native_lead_outside_entry_envelope(ttc):
  runs = {}
  for enabled in (False, True):
    with pytest.MonkeyPatch.context() as patch:
      r = Rig(patch, enabled, speed=25.)
      lead_v, lead_x = 21., 4. * ttc
      rows = []
      for _ in range(800):
        rows.append(r.step(-.4 if r.speed > lead_v else 0., lead_x - r.distance, lead_v))
        lead_x += lead_v * DT
      runs['ON' if enabled else 'OFF'] = rows
  stats = save(f'outside_envelope_{ttc}', runs)
  assert not runs['ON'][0]['guard']
  # Corroborated model braking can now resolve closure before the urgent envelope
  # is reached. Require braking, not an eventual guard entry made unnecessary by it.
  assert any(r['a'] < 0. for r in runs['ON'])
  assert stats['ON']['min_gap'] >= 5.
  assert stats['ON']['min_ttc'] >= 2.
  assert not stats['ON']['fcw']


def previous_hold(patch, mode):
  # The pre-R5 main policy is the same raw guard with a 0.75 s track hold.
  # Setting that duration reproduces its countdown exactly, including loss;
  # compare the timer change without a pinned historical planner or git checkout.
  if mode == 'MAIN':
    patch.setattr(planner, 'COMBINED_LEAD_TRACK_HOLD', .75)


def test_native_noisy_settling():
  # Archive-measured marginal sigma and lag-one correlation, stationary AR(1).
  rng = np.random.default_rng(404)
  noise = [float(rng.normal(0., .29))]
  for _ in range(5999):
    noise.append(.47 * noise[-1] + float(rng.normal(0., .29 * np.sqrt(1. - .47 ** 2))))
  assert .27 < np.std(noise) < .31
  assert .43 < np.corrcoef(noise[:-1], noise[1:])[0, 1] < .51
  runs = {}
  for mode, enabled in [('MAIN', True), ('ON', True), ('OFF', False)]:
    with pytest.MonkeyPatch.context() as patch:
      previous_hold(patch, mode)
      r = Rig(patch, enabled)
      r.handback(enabled)
      r.speed, r.distance = 29., 0.
      lead_v, lead_x = 28.3, 1.8 * 29.
      rows = []
      for error in noise:
        # A slower-preferring model levels out at its preferred speed; OFF
        # must not receive an artificial constant brake all the way to standstill.
        raw = float(np.clip(.2 * (48. * MPH - r.speed), -.15, .15))
        row = r.step(raw, lead_x - r.distance, lead_v + error)
        row['radar_error'] = error
        row['measured_closing'] = row['closing']
        row['closing'] = row['v'] - lead_v
        row['ttc'] = row['gap'] / row['closing'] if row['closing'] > 1e-6 else None
        rows.append(row)
        lead_x += lead_v * DT
      runs[mode] = rows
  stats = save('noisy_settling', runs)
  # Require at least a halving, leaving margin around the study's ~64% reduction.
  assert stats['ON']['guard_toggles'] <= .5 * stats['MAIN']['guard_toggles']
  assert stats['ON']['accel_sign_changes'] <= .5 * stats['MAIN']['accel_sign_changes']
  # Longer quiet confirmation intentionally lengthens episodes; safe spacing and
  # the separately tested short no-track release replace the old p90 cap.
  assert stats['ON']['min_gap'] >= stats['MAIN']['min_gap'] - 1e-6
  assert stats['ON']['min_gap'] >= 5.
  assert not stats['ON']['fcw']


def test_native_admission_ramp_starts_from_coasting():
  # Ordinary entry uses 8 m/s^3 unless the continuously updated OFF candidate
  # requires earlier braking. Surface road, no map control, no stop in the plan.
  with pytest.MonkeyPatch.context() as patch:
    r = Rig(patch, True, speed=25.)
    r.road = ''
    r.evidence = MapEvidence.CLEAR
    times = np.linspace(0., 10., 33)
    rising = {'times': times.tolist(), 'plan': {'v': (1. + .004 * times).tolist(), 'x': (times * (1. + .002 * times)).tolist()}}
    # a mild, continuing decline: not settled at a lower speed, no stop inside the horizon, not kinematically a stop
    falling = {'times': times.tolist(), 'plan': {'v': (1. - .01 * times).tolist(), 'x': (times * (1. - .005 * times)).tolist()}}
    rows = [r.step(.3, recorded=rising) for _ in range(40)]
    assert not rows[-1]['model'] and rows[-1]['a'] > .5  # cruise, accelerating towards the set speed
    rows += [r.step(-1.2, recorded=falling) for _ in range(60)]
    save('admission_ramp', {'ON': rows})
  admitted = next(i for i, row in enumerate(rows) if row['model'])
  assert 40 <= admitted <= 40 + 3
  pre = rows[admitted - 1]['a']
  # Include the pre-admission frame; the only jerk exception is the same-frame OFF candidate.
  assert rows[admitted]['a'] <= max(0., pre - planner.COMBINED_STOP_JERK * DT) + 1e-6
  reached = next(i for i, row in enumerate(rows) if row['a'] <= -1.2 + .02)
  assert reached <= admitted + int(np.ceil((pre + 1.2) / (planner.COMBINED_STOP_JERK * DT))) + 1
  for before, after in zip(rows[admitted - 1:reached], rows[admitted:reached + 1], strict=False):
    limit = planner.COMBINED_STOP_JERK
    assert after['a'] >= min(before['a'] - limit * DT, after['off_model'], after['mpc_a']) - 1e-6
    assert after['a'] <= after['off_same_state'] + 1e-6


def test_native_shadow_off_filter_history():
  with pytest.MonkeyPatch.context() as patch:
    r = Rig(patch, True, speed=25., personality='aggressive')
    r.handback(True)
    rows = []
    fast = {'times': np.linspace(0., 10., 33).tolist(),
            'plan': {'v': [1.1] * 33, 'x': np.linspace(0., 11., 33).tolist()}}
    for n in range(120):
      # Alternate plans without resetting the OFF shadow, across ON resets.
      row = r.step(.5, 40., r.speed - 5., recorded=fast if n % 40 < 20 else None)
      rows.append(row)
    save('shadow_off_history', {'ON': rows})


# Pinned fd4930f9 lead computation: compare identical native planner/plant histories.
def baseline_process_lead(self, model_lead, radar_lead):
  v_ego = self.x0[1]
  if radar_lead is not None and radar_lead.present:
    x_lead = radar_lead.dRel
    v_lead = radar_lead.vLead
    a_lead = radar_lead.aLeadK
    a_lead_tau = radar_lead.aLeadTau
    model_prob = radar_lead.modelProb
  else:
    # Fake a fast lead car, so mpc can keep running in the same mode
    x_lead = 50.0
    v_lead = v_ego + 10.0
    a_lead = 0.0
    a_lead_tau = long_mpc._LEAD_ACCEL_TAU
    model_prob = 0.0

  # MPC will not converge if immediate crash is expected
  # Clip lead distance to what is still possible to brake for
  min_x_lead = long_mpc.MIN_X_LEAD_FACTOR * (v_ego + v_lead) * (v_ego - v_lead) / (-long_mpc.ACCEL_MIN * 2)
  x_lead = np.clip(x_lead, min_x_lead, 1e8)
  v_lead = np.clip(v_lead, 0.0, 1e8)
  a_lead = np.clip(a_lead, -10., 5.)

  # radar only lead traj estimate
  a_radar = a_lead * np.exp(-a_lead_tau * (long_mpc.T_IDXS**2) / 2.)
  radar_xv = self.integrate_lead(x_lead, v_lead, a_radar)

  if model_lead is not None and model_prob > 0.5:
    a_model = np.interp(long_mpc.T_IDXS, long_mpc.ModelConstants.LEAD_T_IDXS, np.clip(model_lead.a, -10., long_mpc.CLIP_MODEL_LEAD_ACCEL))
    a_lead_traj = np.clip(a_model + (a_lead - a_model[0]) * long_mpc.RADAR_RESIDUAL_W, -10., np.maximum(a_radar, long_mpc.CLIP_MODEL_LEAD_ACCEL))
    lead_xv = self.integrate_lead(x_lead, v_lead, a_lead_traj)

    # smoothly fall back to the more pessimistic radar trajectory when radar requires hard braking
    x_obs_radar = radar_xv[:, 0] + long_mpc.get_stopped_equivalence_factor(radar_xv[:, 1], brake=-long_mpc.ACCEL_MIN)
    a_req = v_ego**2 / (2. * max(np.min(x_obs_radar) - long_mpc.STOP_DISTANCE, 0.5))
    w = np.interp(a_req, long_mpc.LEAD_FALLBACK_RANGE, [0.0, 1.0])
    if w > 0.0:
      x_obs_fused_comfort = lead_xv[:, 0] + long_mpc.get_stopped_equivalence_factor(lead_xv[:, 1])
      x_obs_radar_comfort = radar_xv[:, 0] + long_mpc.get_stopped_equivalence_factor(radar_xv[:, 1])
      pessimistic = np.where((x_obs_radar_comfort < x_obs_fused_comfort)[:, None], radar_xv, lead_xv)
      lead_xv = (1.0 - w) * lead_xv + w * pessimistic
    return lead_xv

  return radar_xv



@pytest.mark.parametrize('enabled', [False, True], ids=['combined_off', 'combined_on'])
@pytest.mark.parametrize('scenario', ['short_gap_braking', 'short_gap_hard_braking', 'stopped_40mph', 'optimistic_launch'])
def test_native_radar_fallback(scenario, enabled):
  runs = {}
  for version in ('BEFORE', 'AFTER'):
    with pytest.MonkeyPatch.context() as patch:
      if version == 'BEFORE':
        patch.setattr(LongitudinalMpc, 'process_lead', baseline_process_lead)
      speed = 0. if scenario == 'optimistic_launch' else 40. * MPH
      r = Rig(patch, enabled, speed=speed, personality='aggressive')
      braking = scenario.startswith('short_gap')
      lead_v = speed if braking else 0.
      lead_x = speed * 1.5 if braking else 80. if scenario == 'stopped_40mph' else 6.
      rows = []
      for n in range(400):
        # Optimistic vision requests +2 m/s² while radar observes braking or
        # a stationary lead for three seconds, then a gentle actual launch.
        decel = 5. if scenario == 'short_gap_hard_braking' else 3.5
        lead_a = (-decel if lead_v > 0. else 0.) if braking else (
          .6 if scenario == 'optimistic_launch' and n >= 60 else 0.)
        row = r.step(.5, lead_x - r.distance, lead_v, lead_a, model_lead_a=2.,
                     ego_launch=scenario == 'optimistic_launch')
        rows.append(row)
        next_lead_v = max(0., lead_v + DT * lead_a)
        lead_x += (lead_v + next_lead_v) * DT / 2
        lead_v = next_lead_v
      runs[version] = rows
  stats = save(f'radar_fallback_{scenario}_{enabled}', runs)
  before, after = stats['BEFORE'], stats['AFTER']
  assert after['min_gap'] >= before['min_gap'] - .001
  # Pin the measured minimum-TTC changes (seconds), including the reviewed
  # -3.5 m/s² tradeoff. No arbitrary regression above a 2 s floor is allowed.
  min_ttc_delta = {'short_gap_braking': -.030, 'short_gap_hard_braking': .165,
                   'stopped_40mph': .034, 'optimistic_launch': .001}[scenario]
  if before['min_ttc'] is not None:
    assert after['min_ttc'] is None or after['min_ttc'] >= before['min_ttc'] + min_ttc_delta - .001
  # Also bound same-timestamp loss while both histories are materially closing.
  # The -3.5 case measured -0.148729 s; other cases showed no paired loss.
  paired_ttc_delta = -.150 if scenario == 'short_gap_braking' else 0.
  for b, a in zip(runs['BEFORE'], runs['AFTER'], strict=True):
    if b['ttc'] is not None and a['ttc'] is not None and b['closing'] > .3 and a['closing'] > .3:
      assert a['ttc'] >= b['ttc'] + paired_ttc_delta - .001
  assert after['min_gap'] > long_mpc.CRASH_DISTANCE
  assert not after['fcw']
  if scenario == 'optimistic_launch':
    # The ideal plant integrates small solver residuals: bound pre-launch
    # travel to 3 cm, and require less motion than the pinned fallback.
    assert max(row['x'] for row in runs['AFTER'][:60]) < .03
    assert runs['AFTER'][59]['x'] <= runs['BEFORE'][59]['x'] + 1e-6
    assert runs['AFTER'][-1]['x'] > 1.
