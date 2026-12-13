"""Reproduce main's pins, then regenerate only references changed by brake preservation.

Run from the checkout root with the gate Python environment. All scenarios are
synthetic. Prints divergence counts for review; no archive data is consumed.
"""
import ast
import hashlib
import json
from pathlib import Path
import subprocess

import pytest

from tools.rivpilot.tests.braking_reference import baseline_update, baseline_boost
from tools.rivpilot.tests import test_combined_off_trace as trace
from tools.rivpilot.tests.test_speed_guard import i25_run
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture

BASE = 'cc791d7044cf1423b0ae5c8599fd6b71a92c9ec8'
OFF = Path(fixture.__file__).with_name('model_controls_speed_off_reference.json')
I25 = Path('tools/rivpilot/tests/fixtures/speed_guard_main_baseline.json')
TRACE = Path(trace.__file__)


def git_text(path):
  return subprocess.check_output(['git', 'show', f'{BASE}:{path}'], text=True)


def off_rows(patch):
  p, sm = fixture._setup(patch, True, raw=-1.)
  rows = []
  for on, speed, engaged, raw in fixture._scenario():
    p.params.model_controls_speed = on
    sm['carState'].vEgo = speed
    sm['controlsState'].longControlState = 'pid' if engaged else 'off'
    sm['modelV2'].action.desiredAcceleration = raw
    p.update(sm)
    rows.append([bool(p.model_controls_speed), bool(p.model_switch_blending), float(p.output_a_target),
                 bool(p.output_should_stop), int(p.mpc.source)])
  return rows


def run():
  with pytest.MonkeyPatch.context() as patch:
    off, guard = off_rows(patch), i25_run(patch)
  traces, digests = {}, {}
  for seed in (1, 2, 3):
    with pytest.MonkeyPatch.context() as patch:
      traces[seed] = trace.trace(patch, seed)
    with pytest.MonkeyPatch.context() as patch:
      packed = trace.trace(patch, seed, exact=True)
    digests[seed] = [trace.digest(traces[seed]), hashlib.sha256(packed).hexdigest()]
  return off, guard, traces, digests


def main():
  root = Path.cwd()
  original_off = json.loads(git_text(OFF.relative_to(root)))
  original_guard = json.loads(git_text(I25))
  original_trace = git_text(TRACE.relative_to(root))
  pins = {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(original_trace).body
          if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)}
  old_update, old_boost = baseline_update(), baseline_boost()
  with pytest.MonkeyPatch.context() as patch:
    patch.setattr(LongitudinalPlanner, 'update', old_update)
    patch.setattr(AccelBoost, 'update', old_boost)
    before_off, before_guard, before_trace, before_digests = run()
  assert before_off == original_off['rows'], 'main no longer reproduces the original OFF JSON'
  for key in ('mph', 'a'):
    assert abs(before_guard[-1][key] - original_guard['last'][key]) < 1e-8
  for seed, (rounded, exact) in before_digests.items():
    assert rounded == pins['DIGESTS'][seed] and exact == pins['EXACT_DIGESTS'][seed]
  off, guard, traces, digests = run()
  identity = {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in (
    'openpilot/selfdrive/controls/lib/longitudinal_planner.py', 'openpilot/selfdrive/controls/lib/accel_boost.py')}
  metadata = {'base': BASE, 'policy': 'braking-preservation-v2', 'source_sha256': identity}
  header = json.dumps({**metadata, 'original_base': original_off['base']}, indent=2)
  OFF.write_text(header[:-2] + ',\n  \"rows\": [\n' + ',\n'.join('    ' + json.dumps(row) for row in off) + '\n  ]\n}\n')
  # Timing/serialization measurements in the old guard fixture are unrelated;
  # retain that immutable fixture in Git history, not as new measured results.
  I25.write_text(json.dumps({**metadata, 'revision': BASE, 'original_revision': original_guard['revision'],
                            'frames': len(guard), 'first': guard[0], 'last': guard[-1],
                            'model_frames': sum(r['model'] for r in guard)}, indent=2) + '\n')
  text = TRACE.read_text()
  for seed, (rounded, exact) in digests.items():
    text = text.replace(trace.DIGESTS[seed], rounded).replace(trace.EXACT_DIGESTS[seed], exact)
  TRACE.write_text(text)
  report = {'off_json': {'frames': len(off), 'changed_rows': sum(a != b for a, b in zip(before_off, off, strict=True)),
                         'max_accel_delta': max(abs(a[2] - b[2]) for a, b in zip(before_off, off, strict=True))},
            'i25': {'before_last': before_guard[-1], 'after_last': guard[-1],
                    'changed_accel_frames': sum(a['a'] != b['a'] for a, b in zip(before_guard, guard, strict=True))},
            'traces': {seed: {'changed_rows': sum(a != b for a, b in zip(before_trace[seed], traces[seed], strict=True)),
                              'rounded_sha256': vals[0], 'exact_sha256': vals[1]} for seed, vals in digests.items()}}
  print(json.dumps(report, indent=2))


if __name__ == '__main__':
  main()
