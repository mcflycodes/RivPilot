"""Synthetic motorway-decay immutable-baseline replay and telemetry cost measurement.

Run from an environment with the testing extra and host-only pytest/pycryptodome:
  python tools/rivpilot/replay/speed_guard_baseline.py /path/to/detached/7b736189
The checkout argument supplies ALL product code, schemas and planner fixtures.
No device access, coordinates or recorded route data are used.
"""


def main():
  import os
  import subprocess
  import sys
  import json
  import time
  from unittest.mock import Mock
  from pathlib import Path
  root = Path(sys.argv[1]).resolve()
  os.chdir(root)
  sys.path.insert(0, str(root))
  import pytest
  from tools.rivpilot.tests import host_env  # noqa: F401
  from tools.rivpilot.tests.test_combined_r12 import ClosedLoop, arb
  from openpilot.common.constants import CV
  import numpy as np
  with pytest.MonkeyPatch.context() as patch:
    r = ClosedLoop(patch, arb.MapEvidence.UNKNOWN)
    r.source['carState'].vCruise = 80. * CV.MPH_TO_KPH
    r.source['radarState'].leadOne.present = False
    md = r.source['modelV2']
    times = np.linspace(0., 10., 33)
    md.position.t = times.tolist()
    v = 61.9 * CV.MPH_TO_MS
    rows = []
    timings = []
    for frame in range(1280):
      r.source['carState'].vEgo = v
      r.source['carState'].aEgo = rows[-1]['a'] if rows else 0.
      md.action.desiredAcceleration = -.13
      md.action.shouldStop = False
      md.velocity.x = (v - .13 * times * .5).tolist()
      md.position.x = (v * times - .5 * .13 * .5 * times**2).tolist()
      started = time.perf_counter_ns()
      a, stop, authority, reason = r.advance()
      timings.append((time.perf_counter_ns() - started) / 1000.)
      rows.append({'t': frame * .05, 'mph': v / CV.MPH_TO_MS, 'a': a, 'model': authority, 'stop': stop,
                   'alert': bool(getattr(getattr(r.p, 'guard', None), 'alert', False))})
      v = max(0., v + a * .05)
    from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _publication_fields
    _publication_fields(r.p)
    pm = Mock()
    r.p.publish_longitudinal_plan_sp(r.sm, pm)
    wire = pm.send.call_args.args[1].to_bytes()
    publish_times = []
    for _ in range(1000):
      started = time.perf_counter_ns()
      r.p.publish_longitudinal_plan_sp(r.sm, pm)
      pm.send.call_args.args[1].to_bytes()
      publish_times.append((time.perf_counter_ns() - started) / 1000.)
    print(json.dumps({'revision': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
                      'frames': len(rows), 'first': rows[0], 'last': rows[-1],
                      'model_frames':sum(row['model'] for row in rows), 'stop_frames':sum(row['stop'] for row in rows),
                      'first_alert_s': next((row['t'] for row in rows if row['alert']), None),
                      'message_bytes': len(wire), 'bytes_per_second_20hz':20 * len(wire),
                      'update_us_median':float(np.median(timings)), 'update_us_p95':float(np.percentile(timings,95)),
                      'publish_serialize_us_median':float(np.median(publish_times)),
                      'publish_serialize_us_p95':float(np.percentile(publish_times,95))}))


if __name__ == "__main__":
  main()
