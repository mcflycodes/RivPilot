"""Compare a run's outputs with another run's (parity between backends) or with what the car's model logged."""
import json
from pathlib import Path

import numpy as np

from tools.rivpilot.jetlink_bench.backends import Layout
from tools.rivpilot.jetlink_bench.pack import PACKED_FIELDS, Pack

PLAN_WIDTH, PLAN_STEPS = 15, 33
POSITION_X, VELOCITY_X, ACCELERATION_X = 0, 3, 6
T_IDXS = np.array([10.0 * (i / 32) ** 2 for i in range(PLAN_STEPS)])
# the gate JetLink's own parity script applies between a backend and the CPU: see parity()
MIN_CORRELATION, MAX_RELATIVE_ERROR = 0.999, 0.1


def save_outputs(path: str | Path, outputs: np.ndarray, frame_ids: list[int], statuses: list[str], layout: Layout, info: dict) -> None:
  np.savez_compressed(path, outputs=outputs, frame_id=np.array(frame_ids, np.int64), status=np.array(statuses),
                      meta=json.dumps({'name': layout.name, 'output_slices': layout.output_slices, 'hidden_range': layout.hidden_range, 'backend': info}))


def load_outputs(path: str | Path) -> dict:
  with np.load(path) as data:
    meta = json.loads(str(data['meta']))
    return {'outputs': data['outputs'], 'frame_id': data['frame_id'], 'status': data['status'],
            'slices': {k: tuple(v) for k, v in meta['output_slices'].items()}, 'name': meta['name'], 'backend': meta['backend']}


def parity(a: dict, b: dict, warmup: int = 0) -> dict:
  """Slice by slice agreement of two runs over the frames both answered, matched by frame id.

  A slice passes with a correlation of at least 0.999, or, when it barely moves, a largest error within 10% of its
  largest value. This follows the rule of JetLink's scripts/verify_parity.py but pools each slice instead of testing
  every column, so it is a coarser gate than upstream's; `max_abs_error` is reported for anything stricter.
  """
  _ids, ia, ib = np.intersect1d(a['frame_id'], b['frame_id'], return_indices=True)
  keep = np.isfinite(a['outputs'][ia]).all(axis=1) & np.isfinite(b['outputs'][ib]).all(axis=1)
  keep[:warmup] = False
  x, y = a['outputs'][ia][keep], b['outputs'][ib][keep]
  result: dict = {'frames_compared': int(keep.sum()), 'frames_in_a': len(a['frame_id']), 'frames_in_b': len(b['frame_id']), 'slices': {}}
  for name, (start, stop) in sorted(a['slices'].items(), key=lambda item: item[1]):
    if name in ('hidden_state', 'pad') or b['slices'].get(name) != (start, stop) or not len(x):
      continue
    u, v = x[:, start:stop].astype(np.float64).ravel(), y[:, start:stop].astype(np.float64).ravel()
    error, scale = float(np.abs(u - v).max()), float(max(np.abs(u).max(), np.abs(v).max()))
    correlation = float(np.corrcoef(u, v)[0, 1]) if u.std() > 1e-9 and v.std() > 1e-9 else None
    passed = (correlation is not None and correlation >= MIN_CORRELATION) or error <= MAX_RELATIVE_ERROR * scale
    result['slices'][name] = {'correlation': correlation, 'max_abs_error': error, 'largest_value': scale, 'passed': bool(passed)}
  result['identical'] = bool(len(x)) and bool(np.array_equal(x, y))
  result['passed'] = bool(result['slices']) and all(s['passed'] for s in result['slices'].values())
  return result


def plan(outputs: np.ndarray, slices: dict[str, tuple[int, int]]) -> np.ndarray:
  """The plan's means, (frames, 33, 15), from output vectors."""
  start, _stop = slices['plan']
  return outputs[:, start:start + PLAN_STEPS * PLAN_WIDTH].reshape(-1, PLAN_STEPS, PLAN_WIDTH)


def plan_acceleration(velocity: np.ndarray, acceleration: np.ndarray, action_t: np.ndarray) -> np.ndarray:
  """The acceleration each plan asks for at its action time (get_accel_from_plan, before smoothing and limits)."""
  at = np.array([np.interp(t, T_IDXS, v) for t, v in zip(action_t, velocity, strict=True)])
  return 2 * (at - velocity[:, 0]) / action_t - acceleration[:, 0]


def requested_acceleration(run: dict, long_action_t: np.ndarray) -> np.ndarray:
  """What each output asks the car to do, before smoothing, as modeld's get_action_from_model reads it: the action
  head's acceleration where the model has one, else the plan's."""
  if 'action' in run['slices']:
    return run['outputs'][:, run['slices']['action'][0] + 1].astype(np.float64)
  plans = plan(run['outputs'], run['slices'])
  return plan_acceleration(plans[:, :, VELOCITY_X], plans[:, :, ACCELERATION_X], long_action_t)


def smooth(values: np.ndarray, first: float, tau: float = 0.3, dt: float = 0.05) -> np.ndarray:
  """modeld's smooth_value over a run, started from `first`; a frame with no output holds the last value."""
  alpha, previous, out = 1 - np.exp(-dt / tau), first, np.empty(len(values))
  for i, value in enumerate(values):
    if np.isfinite(value):
      previous = alpha * value + (1 - alpha) * previous
    out[i] = previous
  return out


def _errors(mine: np.ndarray, logged: np.ndarray) -> dict:
  difference = np.abs(mine.astype(np.float64) - logged.astype(np.float64))
  flat_a, flat_b = mine.astype(np.float64).ravel(), logged.astype(np.float64).ravel()
  correlation = float(np.corrcoef(flat_a, flat_b)[0, 1]) if flat_a.std() > 1e-9 and flat_b.std() > 1e-9 else None
  return {'mean_abs_error': float(difference.mean()), 'p95_abs_error': float(np.percentile(difference, 95)),
          'max_abs_error': float(difference.max()), 'correlation': correlation}


def versus_logged(run: dict, pack: Pack, warmup: int = 100) -> dict:
  """How far a replay is from what the car's own model logged for the same frames.

  Only meaningful when the replayed model is the one that drove: then it measures the replay path (recorded video,
  rebuilt inputs, CPU arithmetic), and bounds how much of any difference between models is the path's own.
  The first `warmup` frames are left out: the replay starts with an empty history, the car did not.
  """
  _ids, ir, ip = np.intersect1d(run['frame_id'], pack.frame_id, return_indices=True)
  keep = np.isfinite(run['outputs'][ir]).all(axis=1)
  keep[:warmup] = False
  if not keep.any():
    return {'frames_compared': 0}
  # the acceleration request is smoothed frame to frame, so it is rebuilt over every matched frame before any is left out
  matched = {'outputs': run['outputs'][ir], 'slices': run['slices']}
  requested = smooth(requested_acceleration(matched, pack.packed[ip, PACKED_FIELDS['action_t'][0] + 1]), float(pack.logged['desired_acceleration'][ip[0]]))
  requested_error = _errors(requested[keep], pack.logged['desired_acceleration'][ip][keep])
  ir, ip = ir[keep], ip[keep]
  mine = plan(run['outputs'][ir], run['slices'])
  logged = pack.logged
  long_t = pack.packed[ip, PACKED_FIELDS['action_t'][0] + 1]
  result: dict = {'frames_compared': len(ir), 'warmup_frames_excluded': warmup, 'requested_acceleration': requested_error}
  for name, column in (('plan_position_x', POSITION_X), ('plan_velocity_x', VELOCITY_X), ('plan_acceleration_x', ACCELERATION_X)):
    result[name] = _errors(mine[:, :, column], logged[name.split('_')[1]][ip])
    result[name]['by_horizon_s'] = {f'{T_IDXS[k]:.2f}': float(np.abs(mine[:, k, column] - logged[name.split('_')[1]][ip][:, k]).mean())
                                    for k in (0, 10, 20, 26, 32)}
  result['plan_requested_acceleration'] = _errors(plan_acceleration(mine[:, :, VELOCITY_X], mine[:, :, ACCELERATION_X], long_t),
                                                  plan_acceleration(logged['velocity'][ip], logged['acceleration'][ip], long_t))
  if 'lead_prob' in run['slices']:
    start, stop = run['slices']['lead_prob']
    result['lead_probability'] = _errors(1 / (1 + np.exp(-run['outputs'][ir][:, start:stop].astype(np.float64))), logged['lead_prob'][ip])
  return result
