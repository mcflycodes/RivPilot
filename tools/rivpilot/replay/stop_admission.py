"""Audit stop admission and the cost in formerly refused non-stop episodes from replay CSVs.

Onset is the first active, non-gas, recorded e2e negative target AND negative model
request in the 60 seconds before each model-driven (or mapped, system-driven) stop.
This deliberately includes early weak braking; it does not move onset to a detector
threshold. Delay is to first arbiter authority, not applied vehicle braking.
"""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path


def rows(path):
  with path.open() as f:
    return list(csv.DictReader(f))


def clock(row):
  return int(row['segment']) * 60 + float(row['seg_s'])


def audit(before, after):
  old = rows(before / 'frames.csv')
  new = rows(after / 'frames.csv')
  assert [(r['route'], r['t']) for r in old] == [(r['route'], r['t']) for r in new]
  events = rows(after / 'events.csv')
  stops = []
  for event in events:
    if event['kind'] != 'stop' or not ('system (model)' in event['recorded'] or
                                     event['control']):
      continue
    end = clock(event)
    approach = [r for r in new if r['route'] == event['route'] and 0 <= end - clock(r) <= 60]
    onset = next((r for r in approach if r['long_active'] == 'True' and r['gas'] == 'False' and
                  r['rec_source'] == 'e2e' and float(r['rec_a_target']) < 0 and float(r['model_accel']) < 0), None)
    if onset is None:
      if 'system (model)' not in event['recorded']:
        continue
      stops.append({'route': event['route'], 'segment': event['segment'], 'stop_s': event['seg_s'], 'delay_frames': None})
      continue
    remaining = [r for r in approach if float(r['t']) >= float(onset['t'])]
    delay = next((i for i, r in enumerate(remaining) if r['arb_model'] == 'True'), None)
    stops.append({'route': event['route'], 'segment': event['segment'], 'stop_s': event['seg_s'],
                  'mapped_control_at_stop': event['control'], 'onset_segment': onset['segment'],
                  'onset_s': onset['seg_s'], 'onset_mph': float(onset['v_ego']) * 2.2369362921,
                  'terminal_accel': float(onset['plan_end_accel']), 'evidence': onset['evidence'], 'delay_frames': delay})
  drags = []
  stop_times = [(e['route'], clock(e)) for e in events if e['kind'] == 'stop']
  approach_overlaps = []
  for event in rows(before / 'events.csv'):
    if event['kind'] != 'slowdown' or 'refused' not in event['arbiter']:
      continue
    start = clock(event)
    matched = [(a, b) for a, b in zip(old, new, strict=True) if a['route'] == event['route'] and
               start <= clock(a) <= start + float(event['duration_s'])]
    admitted = sum(a['suppressed'] == 'True' and b['arb_model'] == 'True' for a, b in matched)
    if admitted:
      destination = approach_overlaps if any(route == event['route'] and 0 <= end - start <= 30 for route, end in stop_times) else drags
      destination.append({'route': event['route'], 'segment': event['segment'], 's': event['seg_s'],
                    'from_mph': event['v_start_mph'], 'minimum_mph': event['v_min_mph'], 'readmitted_frames': admitted})
  per_state = {state: dict(Counter(str(s['delay_frames']) for s in stops if s.get('evidence') == state))
               for state in sorted({s.get('evidence', 'missing') for s in stops})}
  return {'onset_definition': __doc__, 'delay_distribution_by_map_state': per_state, 'stops': stops,
          'delay_distribution_frames': dict(Counter(str(s['delay_frames']) for s in stops)),
          'readmitted_nonstop_events': drags, 'slowdown_events_overlapping_stop_approaches': approach_overlaps,
          'cost_events_by_route': dict(Counter(d['route'] for d in drags))}


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--before', type=Path, required=True)
  parser.add_argument('--after', type=Path, required=True)
  args = parser.parse_args()
  print(json.dumps(audit(args.before, args.after), indent=2))


if __name__ == '__main__':
  main()
