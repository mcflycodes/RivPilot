"""Compare a run's outputs with another run's (parity between backends) or with what the car's model logged.

An outputs file says what it answers: the identity of the inputs it was sent (every frame id, packed float and
camera byte), the model files, the layout, the code that ran, and each frame's status. A comparison is only made
between files that answer the same inputs with the same model and layout, and only when every frame was answered
validly in both. Anything else is reported as a problem, not averaged around: agreement over the one frame two
unrelated runs happen to share is not parity.
"""
import json
import re
from pathlib import Path

import numpy as np

from tools.rivpilot.jetlink_bench import private
from tools.rivpilot.jetlink_bench.backends import Layout
from tools.rivpilot.jetlink_bench.pack import PACKED_FIELDS, Pack

FORMAT = 3
PLAN_WIDTH, PLAN_STEPS = 15, 33
POSITION_X, VELOCITY_X, ACCELERATION_X = 0, 3, 6
T_IDXS = np.array([10.0 * (i / 32) ** 2 for i in range(PLAN_STEPS)])
# the gate JetLink's own parity script applies between a backend and the CPU: see parity()
MIN_CORRELATION, MAX_RELATIVE_ERROR = 0.999, 0.1
# statuses whose frame carries the model's output for the frame that was sent
ANSWERED = ('ok', 'late')
INPUT_KINDS = ('pack', 'synthetic')
# how a run knows its model files are the ones named
VERIFIED_LOCALLY = 'files hashed by this tool before the run'
REPORTED_BY_SERVER = 'hash asked of a server and reported back by it: not verified by this tool'
STAND_IN = 'synthetic stand-in: no real model ran'
VERIFICATIONS = (VERIFIED_LOCALLY, REPORTED_BY_SERVER, STAND_IN)
MIN_FRAMES = 10


def _sha256(value) -> bool:
  return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def _count(value) -> bool:
  return isinstance(value, int) and not isinstance(value, bool) and value > 0


def provenance(run: dict, label: str = 'the run') -> list[str]:
  """What is missing from a run's account of itself. Outputs that do not say in full which inputs they answer,
  which model files, which code made them and whether the run they came from was accepted are not evidence, and
  a field that is absent is never read as a field that agrees."""
  problems = []
  def part(key: str) -> dict:
    value = run.get(key)
    return value if isinstance(value, dict) else {}
  inputs, model, runner, verdict = part('inputs'), part('model'), part('runner'), part('verdict')
  if not _sha256(inputs.get('sha256')):
    problems.append('no identity of the inputs (inputs.sha256)')
  if not _sha256(inputs.get('source_sha256')):
    problems.append('no identity of the source the inputs came from (inputs.source_sha256)')
  for key in ('frames_sent', 'source_frames'):
    if not _count(inputs.get(key)):
      problems.append(f"no count inputs.{key}")
  if inputs.get('kind') not in INPUT_KINDS or not isinstance(inputs.get('recorded'), bool):
    problems.append('the inputs do not say whether they are a recorded pack or synthetic frames')
  if not model or not all(isinstance(k, str) and _sha256(v) for k, v in model.items()):
    problems.append('no sha256 for every model file')
  if run.get('verification') not in VERIFICATIONS:
    problems.append('no statement of how the model files were verified')
  described = 'revision' in runner and 'dirty' in runner and isinstance(runner['dirty'], bool | None)
  if not _sha256(runner.get('package_sha256')) or not runner.get('run_id') or not described:
    problems.append('no identity of the code that made it (runner revision, dirty, package_sha256, run_id)')
  if not _count(run.get('frames_requested')):
    problems.append('no count of the frames asked for')
  if run.get('mode') not in ('cadence', 'throughput'):
    problems.append('no statement of cadence or throughput')
  if not isinstance(verdict.get('passed'), bool) or not isinstance(verdict.get('problems'), list):
    problems.append('no verdict of the run it came from')
  return [f"{label}: {problem}" for problem in problems]


def save_outputs(path: str | Path, outputs: np.ndarray, frame_ids: list[int], statuses: list[str], layout: Layout, info: dict,
                 inputs: dict, model: dict, runner: dict, requested: int, mode: str, verdict: dict, verification: str) -> Path:
  """Write a run's output vectors with everything that says what they answer, including the verdict on the run:
  the outputs of a rejected run are kept for diagnosis, and say they were rejected. Never replaces a file."""
  if not (len(outputs) == len(frame_ids) == len(statuses)):
    raise ValueError(f"{len(outputs)} outputs, {len(frame_ids)} frame ids and {len(statuses)} statuses")
  meta = {'format': FORMAT, 'name': layout.name, 'output_nelem': layout.output_nelem, 'output_slices': layout.output_slices,
          'hidden_range': layout.hidden_range, 'backend': info, 'inputs': inputs, 'model': model, 'verification': verification,
          'runner': runner, 'frames_requested': requested, 'mode': mode,
          'verdict': {'passed': verdict.get('passed'), 'problems': verdict.get('problems')}}
  incomplete = provenance(meta, 'outputs')
  if incomplete:
    raise ValueError('outputs are not written without their full provenance: ' + '; '.join(incomplete))
  written, _sha256 = private.write_npz(path, outputs=np.asarray(outputs, np.float32), frame_id=np.array(frame_ids, np.int64),
                                       status=np.array(statuses), meta=private.dumps(meta, indent=None))
  return written


def load_outputs(path: str | Path) -> dict:
  with np.load(path) as data:
    meta = json.loads(str(data['meta']))
    if meta.get('format') != FORMAT:
      why = 'Earlier files lack the verdict of their run or their full provenance: make the run again, or read them with the revision that wrote them'
      raise ValueError(f"{path}: outputs format {meta.get('format', 1)}, this tool reads {FORMAT}. {why}")
    return {'outputs': data['outputs'], 'frame_id': data['frame_id'], 'status': data['status'].astype(str),
            'slices': {k: tuple(v) for k, v in meta['output_slices'].items()}, 'output_nelem': meta['output_nelem'],
            'hidden_range': tuple(meta['hidden_range']) if meta['hidden_range'] else None, 'name': meta['name'],
            'backend': meta['backend'], 'inputs': meta.get('inputs'), 'model': meta.get('model'), 'verification': meta.get('verification'),
            'runner': meta.get('runner'), 'frames_requested': meta.get('frames_requested'), 'mode': meta.get('mode'),
            'verdict': meta.get('verdict')}


def coverage(run: dict, label: str = 'the run') -> list[str]:
  """What stops a run's outputs from standing for its inputs: provenance that is incomplete, a run that was itself
  rejected, frames never recorded, frames with no valid answer."""
  problems = provenance(run, label)
  if problems:
    return problems
  if run['verdict']['passed'] is not True:
    problems.append(f"{label}: the run was rejected when it was made: {'; '.join(map(str, run['verdict']['problems'])) or 'no reason recorded'}")
  outputs, status = np.asarray(run['outputs']), np.asarray(run['status']).astype(str)
  if outputs.ndim != 2 or outputs.shape[1] != run['output_nelem']:
    problems.append(f"{label}: outputs are {outputs.shape}, the layout says {run['output_nelem']} values a frame")
    return problems
  if not (len(outputs) == len(run['frame_id']) == len(status)):
    problems.append(f"{label}: {len(outputs)} outputs, {len(run['frame_id'])} frame ids, {len(status)} statuses")
    return problems
  if len(outputs) == 0:
    problems.append(f"{label}: no frames")
  if len(outputs) != run['frames_requested'] or len(outputs) != run['inputs']['frames_sent']:
    problems.append(f"{label}: {len(outputs)} frames recorded of {run['frames_requested']} asked for ({run['inputs']['frames_sent']} sent)")
  if len(set(np.asarray(run['frame_id']).tolist())) != len(run['frame_id']):
    problems.append(f"{label}: frame ids repeat")
  invalid = {s: int((status == s).sum()) for s in sorted(set(status.tolist())) if s not in ANSWERED}
  if invalid:
    problems.append(f"{label}: frames without a valid answer: {invalid}")
  not_finite = int((~np.isfinite(outputs).all(axis=1) & np.isin(status, ANSWERED)).sum())
  if not_finite:
    problems.append(f"{label}: {not_finite} frames marked answered hold values that are not finite")
  return problems


def parity(a: dict, b: dict, warmup: int = 0, min_frames: int = MIN_FRAMES) -> dict:
  """Slice by slice agreement of two runs of the same inputs through the same model.

  Refused, with the reasons, unless both answer the same input identity with the same model files and the same
  layout, cover the same frames in the same order, and answered every one validly.

  A slice passes with a correlation of at least 0.999, or, when it barely moves, a largest error within 10% of its
  largest value. This follows the rule of JetLink's scripts/verify_parity.py but pools each slice instead of testing
  every column, so it is a coarser gate than upstream's; `max_abs_error` is reported for anything stricter.
  """
  if not isinstance(warmup, int) or warmup < 0 or not isinstance(min_frames, int) or min_frames < 1:
    raise ValueError('warmup must not be negative and min_frames must be at least 1')
  problems = coverage(a, 'a') + coverage(b, 'b')
  result: dict = {'frames_in_a': len(a['frame_id']), 'frames_in_b': len(b['frame_id']), 'warmup_frames_excluded': warmup,
                  'frames_compared': 0, 'slices': {}, 'identical': False}
  if not problems:
    # provenance() has held both identities to be present and well formed: equal now means the same, not both absent
    if a['inputs']['sha256'] != b['inputs']['sha256']:
      problems.append('the two runs answer different inputs')
    if a['model'] != b['model']:
      problems.append(f"the two runs are not the same model files: {a['model']} and {b['model']}")
    if (a['output_nelem'], a['slices'], a['hidden_range']) != (b['output_nelem'], b['slices'], b['hidden_range']):
      problems.append('the two runs lay their outputs out differently')
    if not problems and not np.array_equal(a['frame_id'], b['frame_id']):
      problems.append('the two runs do not cover the same frames in the same order')
    # what the comparison rests on, so that a parity of made-up frames or of unverified weights is not read as more
    result['inputs'] = {'kind': a['inputs']['kind'], 'recorded': a['inputs']['recorded'] and b['inputs']['recorded']}
    result['model_verification'] = {'a': a['verification'], 'b': b['verification']}
    result['weights_verified_on_both_sides'] = a['verification'] == b['verification'] == VERIFIED_LOCALLY
    result['runners'] = {'a': a['runner'], 'b': b['runner']}
  if not problems:
    x, y = a['outputs'][warmup:], b['outputs'][warmup:]
    result['frames_compared'] = len(x)
    if len(x) < min_frames:
      problems.append(f"only {len(x)} frames to compare, fewer than {min_frames}")
  if not problems:
    for name, (start, stop) in sorted(a['slices'].items(), key=lambda item: item[1]):
      if name in ('hidden_state', 'pad'):
        continue   # the hidden state stays on the backend and is zero in both; pad carries nothing
      u, v = x[:, start:stop].astype(np.float64).ravel(), y[:, start:stop].astype(np.float64).ravel()
      error, scale = float(np.abs(u - v).max()), float(max(np.abs(u).max(), np.abs(v).max()))
      correlation = float(np.corrcoef(u, v)[0, 1]) if u.std() > 1e-9 and v.std() > 1e-9 else None
      passed = (correlation is not None and correlation >= MIN_CORRELATION) or error <= MAX_RELATIVE_ERROR * scale
      result['slices'][name] = {'correlation': correlation, 'max_abs_error': error, 'largest_value': scale, 'passed': bool(passed)}
    result['identical'] = bool(np.array_equal(x, y))
    if not result['slices']:
      problems.append('the layout names no output slice to compare')
    problems += [f"slice {name} disagrees" for name, s in result['slices'].items() if not s['passed']]
  result['problems'] = problems
  result['passed'] = not problems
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
  """Error statistics over the values present on both sides, with the count of those that were not.

  A logged value can be absent: a lead the car's model did not report is NaN in the pack. Those are counted and
  left out, never averaged in, and a metric with nothing to compare has null statistics.
  """
  u, v = np.asarray(mine, np.float64).ravel(), np.asarray(logged, np.float64).ravel()
  present = np.isfinite(u) & np.isfinite(v)
  result: dict = {'values_compared': int(present.sum()), 'values_missing': int((~present).sum()),
                  'mean_abs_error': None, 'p95_abs_error': None, 'max_abs_error': None, 'correlation': None}
  if present.any():
    u, v = u[present], v[present]
    difference = np.abs(u - v)
    result.update({'mean_abs_error': float(difference.mean()), 'p95_abs_error': float(np.percentile(difference, 95)),
                   'max_abs_error': float(difference.max()),
                   'correlation': float(np.corrcoef(u, v)[0, 1]) if u.std() > 1e-9 and v.std() > 1e-9 else None})
  return result


LOGGED_NEEDED = ('position', 'velocity', 'acceleration', 'desired_acceleration')


def versus_logged(run: dict, pack: Pack, warmup: int = 100) -> dict:
  """How far a replay is from what the car's own model logged for the same frames.

  Only meaningful when the replayed model is the one that drove: then it measures the replay path (recorded video,
  rebuilt inputs, CPU arithmetic), and bounds how much of any difference between models is the path's own.
  The first `warmup` frames are left out: the replay starts with an empty history, the car did not.

  Refused, with the reasons, unless the run answers exactly this pack and answered every frame of it validly.
  Each metric says how many values it compared and how many were absent from the log.
  """
  if not isinstance(warmup, int) or warmup < 0:
    raise ValueError('warmup must not be negative')
  problems = coverage(run)
  if not _sha256(pack.identity_sha256):
    problems.append('the pack has no identity')
  if not problems:
    if run['inputs']['kind'] != 'pack' or run['inputs']['sha256'] != pack.identity_sha256:
      problems.append('the run does not answer this pack')
    elif not np.array_equal(run['frame_id'], pack.frame_id):
      problems.append('the run does not cover every frame of the pack in order')
  absent_fields = [name for name in LOGGED_NEEDED if name not in pack.logged]
  if absent_fields:
    problems.append(f"the pack has no logged {', '.join(absent_fields)}")
  if 'plan' not in run.get('slices', {}):
    problems.append('the layout names no plan slice')
  n = len(pack.frame_id)
  result: dict = {'valid': not problems, 'problems': problems, 'frames_in_pack': n, 'warmup_frames_excluded': min(warmup, n),
                  'frames_compared': 0, 'logged_fields_absent': absent_fields}
  if problems:
    return result
  if n <= warmup:
    result.update({'valid': False, 'problems': [f"the pack's {n} frames are all inside the warmup of {warmup}"]})
    return result
  logged, long_t = pack.logged, pack.packed[:, PACKED_FIELDS['action_t'][0] + 1]
  # the acceleration request is smoothed frame to frame, so it is rebuilt over every frame before any is left out
  requested = smooth(requested_acceleration(run, long_t), float(logged['desired_acceleration'][0]))
  keep = slice(warmup, None)
  mine = plan(run['outputs'][keep], run['slices'])
  result['frames_compared'] = len(mine)
  result['requested_acceleration'] = _errors(requested[keep], logged['desired_acceleration'][keep])
  for name, column in (('plan_position_x', POSITION_X), ('plan_velocity_x', VELOCITY_X), ('plan_acceleration_x', ACCELERATION_X)):
    theirs = logged[name.split('_')[1]][keep]
    result[name] = _errors(mine[:, :, column], theirs)
    result[name]['by_horizon_s'] = {f'{T_IDXS[k]:.2f}': _errors(mine[:, k, column], theirs[:, k])['mean_abs_error'] for k in (0, 10, 20, 26, 32)}
  result['plan_requested_acceleration'] = _errors(plan_acceleration(mine[:, :, VELOCITY_X], mine[:, :, ACCELERATION_X], long_t[keep]),
                                                  plan_acceleration(logged['velocity'][keep], logged['acceleration'][keep], long_t[keep]))
  if 'lead_prob' in run['slices'] and 'lead_prob' in logged:
    start, stop = run['slices']['lead_prob']
    result['lead_probability'] = _errors(1 / (1 + np.exp(-run['outputs'][keep][:, start:stop].astype(np.float64))), logged['lead_prob'][keep])
  return result
