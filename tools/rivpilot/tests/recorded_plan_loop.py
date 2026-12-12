"""Closed-loop planner probe using sanitized recorded velocity/position shapes.

The fixture contains twelve consecutive ten-second quiet windows from nine rlogs:
engaged, no pedals/lead/shouldStop, |action acceleration| < .5, speed > 10 m/s.
Only speed-normalized trajectories, model time coordinates and demeaned action
noise are retained. GPS, route IDs, absolute times and action offsets are absent.

Real LongitudinalPlanner.update, SubMaster, switching, final selection and published
authority run each frame. As in ClosedLoop, MPC and unrelated SLA/curve controllers
are deterministic seams; this is not a vehicle/model closed-loop simulation. Shape
windows repeat, scaled to simulated speed, with a separate preferred-speed action.
"""
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np

from .test_combined_r12 import ClosedLoop, arb, CV
from .test_combined_r10 import road_evidence

PREFERENCES = ((40., 65.), (48., 65.), (55., 65.), (30., 45.), (25., 35.), (30., 40.))


def samples():
  path = Path(__file__).with_name('fixtures') / 'combined_recorded_plans.json.gz'
  assert hashlib.sha256(path.read_bytes()).hexdigest() == 'f6de86c3999f3bb4fa4d92275efb5efec2df08d972f6a959a83801e0199b7601'
  with gzip.open(path, 'rt') as f:
    return json.load(f)['samples']


def recorded_run(monkeypatch, sample, preferred=48., cruise=65., seconds=120., road_class=None, noisy=True):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  v = preferred * CV.MPH_TO_MS
  r.source['carState'].vCruise = cruise * CV.MPH_TO_KPH
  md = r.source['modelV2']
  md.position.t = sample['times']
  rows = []
  for frame in range(round(seconds / .05)):
    # Seed an entry before the road class resolves: motorway policy must also
    # recover authority retained from an admission before a motorway transition.
    highway = (road_class if road_class is not None else sample['road_class']) if frame >= 3 else ''
    evidence = arb.MapEvidence.CLEAR if frame >= 3 else arb.MapEvidence.UNKNOWN
    r.p.combined_speed.map.evidence = lambda now=None, highway=highway, evidence=evidence: road_evidence(evidence, highway, r.t)
    r.source['carState'].vEgo = v
    r.source['carState'].aEgo = rows[-1]['a'] if rows else 0.
    noise = sample['action_noise'][frame % len(sample['plans'])] if noisy else 0.
    raw = -.8 if frame < 3 else float(np.clip(.2 * (preferred * CV.MPH_TO_MS - v), -.1, .1)) + noise
    md.action.desiredAcceleration = raw
    md.action.shouldStop = False
    plan = sample['plans'][frame % len(sample['plans'])]
    md.velocity.x = (np.asarray(plan['v']) * v).tolist()
    md.position.x = (np.asarray(plan['x']) * v).tolist()
    a, stop, authority, reason = r.advance()
    assert not stop
    rows.append({'frame': frame, 'mph': v / CV.MPH_TO_MS, 'a': a, 'model': authority, 'raw': raw, 'reason': reason})
    v = max(0., v + a * .05)
  return rows


def main():
  import argparse
  from pytest import MonkeyPatch

  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--output', type=Path, required=True)
  parser.add_argument('--seconds', type=float, default=120.)
  parser.add_argument('--road-classes', nargs='+', default=['motorway', 'primary', 'trunk'])
  args = parser.parse_args()
  results = []
  for sample in samples():
    for road_class in args.road_classes:
      for preferred, cruise in PREFERENCES:
        with MonkeyPatch.context() as patch:
          rows = recorded_run(patch, sample, preferred, cruise, args.seconds, road_class)
        results.append({'sample': sample['id'], 'source_road': sample['road_class'], 'road': road_class, 'preferred': preferred,
                        'cruise': cruise, 'mean_end_mph': float(np.mean([r['mph'] for r in rows[-200:]])),
                        'model_frames': sum(r['model'] for r in rows),
                        'handbacks': sum(a['model'] and not b['model'] for a, b in zip(rows, rows[1:], strict=False))})
  args.output.write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
  main()
