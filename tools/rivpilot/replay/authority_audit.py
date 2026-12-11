"""Recorded under-target exposure, NOT counterfactual vehicle trajectories.

All policies see the same recorded speed and non-model target. Only their model-authority
mask differs. Actual time/distance under a different controller cannot be recovered from
open-loop logs. No observed stop/mapped control is not proof that an UNKNOWN road is clear.
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

DT = .05
MPH = 2.2369362920544


def read(path):
  with path.open() as f:
    return list(csv.DictReader(f))


def yes(row, field):
  return row[field] == 'True'


def horizon(v):
  return min(1000., max(60., 1.1 * (v * v / 2.4 + v * 4.85) + 25.))


def reason(r):
  if yes(r, 'hold_stop'):
    return 'hold'
  if yes(r, 'hard'):
    return 'hard'
  if yes(r, 'should_stop') or float(r['plan_v_min']) < 1.:
    return 'stop_bound'
  if float(r['model_accel']) < 0 and not yes(r, 'plan_settled'):
    return 'ambiguous'
  if yes(r, 'asking'):
    return 'other_ask_' + r['evidence']
  return 'persistence'


def eligible_mask(rows):
  # Ground-truth recorded stops ahead along distance travelled, plus mapped controls.
  # Do not project an observed stop through an unobserved travel gap (>1 s).
  distance = 0.
  path = []
  for r in rows:
    distance += float(r['v_ego']) * DT
    path.append(distance)
  next_stop = None
  flags = [False] * len(rows)
  for i in range(len(rows) - 1, -1, -1):
    r = rows[i]
    v = float(r['v_ego'])
    if i + 1 < len(rows) and float(rows[i + 1]['t']) - float(r['t']) > 1.:
      next_stop = None
    if v < .5:
      next_stop = path[i]
    stop = next_stop is not None and next_stop - path[i] <= horizon(v)
    lead = yes(r, 'lead') and float(r['lead_d']) <= max(50., 5. * v)
    control = r['evidence'] == 'control_ahead'
    flags[i] = yes(r, 'long_active') and not yes(r, 'gas') and not yes(r, 'brake') and v > 5. and not (stop or lead or control)
  return flags


def breakdown(rows):
  seconds = Counter()
  episodes = defaultdict(list)
  details = []
  start = None
  entry = None
  for i, r in enumerate(rows):
    model = yes(r, 'long_active') and yes(r, 'arb_model')
    if model:
      seconds[reason(r)] += DT
      if start is None:
        start, entry = i, reason(r)
    elif start is not None:
      episodes[entry].append((i - start) * DT)
      details.append({'segment': rows[start]['segment'], 'seg_s': rows[start]['seg_s'], 'admitted_by': entry,
                      'seconds': round((i - start) * DT, 2)})
      start = None
  if start is not None:
    episodes[entry].append((len(rows) - start) * DT)
    details.append({'segment': rows[start]['segment'], 'seg_s': rows[start]['seg_s'], 'admitted_by': entry,
                    'seconds': round((len(rows) - start) * DT, 2)})
  return {'episode_details': details, 'seconds_by_current_reason': {k: round(v, 2) for k, v in seconds.items()},
          'admissions': {k: {'count': len(v), 'total_s': round(sum(v), 2), 'mean_s': round(sum(v) / len(v), 2), 'max_s': round(max(v), 2)}
                         for k, v in episodes.items()}}


def exposure(rows, eligible, authority):
  out = {}
  for mph in (5, 10):
    indexes = [i for i, r in enumerate(rows) if eligible[i] and authority[i]
               and (float(r['nonmodel_target']) - float(r['v_ego'])) * MPH >= mph]
    out[str(mph)] = {'seconds': round(len(indexes) * DT, 2), 'metres': round(sum(float(rows[i]['v_ego']) * DT for i in indexes), 2)}
  return out


def stretches(rows, eligible):
  runs = []
  run = []

  def flush():
    if run:
      first = rows[run[0]]
      entry = run[0]
      while entry and yes(rows[entry - 1], 'arb_model') and yes(rows[entry - 1], 'long_active'):
        entry -= 1
      runs.append({'route': first['route'], 'segment': first['segment'], 'seg_s': first['seg_s'],
                   'admitted_by': reason(rows[entry]), 'seconds': round(len(run) * DT, 2), 'metres': round(sum(float(rows[i]['v_ego']) * DT for i in run), 2),
                   'mean_mph': round(sum(float(rows[i]['v_ego']) * MPH for i in run) / len(run), 2),
                   'target_mph': round(sum(float(rows[i]['nonmodel_target']) * MPH for i in run) / len(run), 2),
                   'reasons': dict(Counter(reason(rows[i]) for i in run))})

  for i, r in enumerate(rows):
    if eligible[i] and yes(r, 'arb_model') and (float(r['nonmodel_target']) - float(r['v_ego'])) * MPH >= 5.:
      if run and float(r['t']) - float(rows[run[-1]]['t']) > .1:
        flush()
        run = []
      run.append(i)
    else:
      flush()
      run = []
  flush()
  return runs


def audit(r5, r4, current=None):
  policies = {'round4': read(r4), 'round5': read(r5)}
  if current:
    policies['round6'] = read(current)
  common = policies['round5']
  result = {'limitation': __doc__, 'routes': {}, 'longest_round5': []}
  for name, rows in policies.items():
    assert [(r['route'], r['t']) for r in rows] == [(r['route'], r['t']) for r in common], name
  for route in sorted({r['route'] for r in common}):
    rows = [r for r in common if r['route'] == route]
    eligible = eligible_mask(rows)
    masks = {'main_legacy_on': [False] * len(rows), 'main_legacy_off': [yes(r, 'long_active') for r in rows]}
    for name, fs in policies.items():
      masks[name] = [yes(r, 'arb_model') for r in fs if r['route'] == route]
    result['routes'][route] = {
      'round5_breakdown': breakdown(rows),
      'recorded_under_target': exposure(rows, eligible, [True] * len(rows)),
      'model_authorized_under_target': {name: exposure(rows, eligible, mask) for name, mask in masks.items()},
      'target_sources': dict(Counter(r['target_source'] for r, ok in zip(rows, eligible, strict=True) if ok)),
    }
    result['longest_round5'] += stretches(rows, eligible)
  result['longest_round5'] = sorted(result['longest_round5'], key=lambda x: x['seconds'], reverse=True)[:10]
  return result


def main():
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument('--round5', type=Path, required=True)
  p.add_argument('--round4', type=Path, required=True)
  p.add_argument('--current', type=Path)
  args = p.parse_args()
  print(json.dumps(audit(args.round5, args.round4, args.current), indent=2))


if __name__ == '__main__':
  main()
