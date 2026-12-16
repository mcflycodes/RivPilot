#!/usr/bin/env python3
"""Exercise the six trial model artifacts and the selected model manager model on the internal GPU while parked.

The selected model must be the exact file the trial build tested (its sha256 in the verified manifest), not
whatever the online catalog lists now.
"""

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
from pathlib import Path
import pickle
import stat
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
PARAMS = Path('/data/params/d')
MODEL_DIR = 'openpilot/selfdrive/modeld/models'
CAMERAS = ('1344x760', '1928x1208')
NETWORKS = ('driving_tinygrad.pkl', 'dmonitoring_model_tinygrad.pkl')
WARPS = tuple(f'{mode}_warp_{size}_tinygrad.pkl' for mode in ('driving', 'dm') for size in CAMERAS)
WARMUPS = 3
SAMPLES = 40
FRAME_BUDGET_MS = 50.0
ACTIVE_BUNDLE = 'ModelManager_ActiveBundle'
MODEL_ROOT = Path('/data/media/0/models')


def digest(path):
  with path.open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_offroad(params):
  if (params / 'IsOffroad').read_bytes() != b'1':
    raise RuntimeError('The local manager must report offroad throughout this check')


def verified_file(root, files, relative_path):
  path = root / relative_path
  if path.is_symlink() or digest(path) != files[relative_path]['sha256']:
    raise ValueError(f'Trial digest mismatch for {relative_path}')
  return path


def selected_model(params, model_root, manifest):
  """The model manager's selected driving model, only if it is the file this trial build tested."""
  tested = manifest['model_runtimes']['model_manager']
  name, expected = tested['artifact'], tested['sha256']
  wanted = f'{name} (sha256 {expected}, recorded in the verified trial manifest)'
  raw = params / ACTIVE_BUNDLE
  if not raw.is_file():
    raise ValueError(f'No model is selected in the model manager: select and download {wanted}')
  models = json.loads(raw.read_text()).get('models') or []
  artifacts = [model.get('artifact') or {} for model in models]
  if [artifact.get('fileName') for artifact in artifacts] != [name] or artifacts[0].get('chunks'):
    selected = ', '.join(str(artifact.get('fileName')) for artifact in artifacts) or 'none'
    raise ValueError(f'The selected model ({selected}) is not the one this trial build tested: {wanted}')
  listed = (artifacts[0].get('downloadUri') or {}).get('sha256')
  if listed != expected:
    raise ValueError(f'The selected bundle lists sha256 {listed} for {name}: the catalog has changed, the build tested {wanted}')
  path = model_root / name
  if path.is_symlink() or not path.is_file():
    raise ValueError(f'{path} is not a downloaded regular file: download {wanted}')
  actual = digest(path)
  if actual != expected:
    raise ValueError(f'The installed {name} has sha256 {actual}, which is not the tested {wanted}: do not drive it')
  return path, expected


def check_arrays(actual, expected, warp, diagnostic=False):
  if actual.keys() != expected.keys():
    raise ValueError('Model output keys differ from the reference')
  summary = {}
  for name, reference in expected.items():
    output = actual[name]
    if output.shape != reference.shape or not np.isfinite(reference).all():
      raise ValueError(f'Invalid output shape or nonfinite values for {name}')
    finite = np.isfinite(output)
    if not diagnostic and not finite.all():
      raise ValueError(f'Nonfinite values for {name}')
    if warp:
      matched = np.abs(output.astype(np.int16) - reference.astype(np.int16)) <= 1
    elif np.issubdtype(reference.dtype, np.inexact):
      matched = np.isclose(output, reference, rtol=0.06, atol=0.08, equal_nan=False)
    else:
      matched = output == reference
    error = np.abs(output[finite].astype(np.float64) - reference[finite])
    summary[name] = {'mismatched': int(np.count_nonzero(~(matched & finite))), 'max_abs_error': float(error.max()) if error.size else None}
  return summary


def frame_budgets(times):
  return {size: sum(times[name] for name in NETWORKS + tuple(warp for warp in WARPS if size in warp))
          for size in CAMERAS}


def check_case(model_path, references, gpu, warp):
  from tinygrad.codegen.compile import lower_and_compile
  from tinygrad_repo.examples.openpilot.helpers import allocate_inputs, load_pickle

  if warp:
    with model_path.open('rb') as stream:
      compiled = pickle.load(stream)
  else:
    compiled = load_pickle(model_path, out_of_band=True)
  specs = compiled['input_specs']
  run = compiled['run']
  run.captured._linear = lower_and_compile(run.captured._linear)
  outputs = {} if warp else allocate_inputs(compiled['output_specs'])
  return {name: run_fixture(path, specs, run, outputs, gpu, warp, name == 'scene') for name, path in references.items()}


def run_fixture(reference, specs, run, outputs, gpu, warp, timed):
  from tinygrad_repo.examples.openpilot.helpers import allocate_inputs

  with np.load(reference, allow_pickle=False) as fixture:
    values = {key.removeprefix('input__'): fixture[key] for key in fixture if key.startswith('input__')}
    expected = {key.removeprefix('output__'): fixture[key] for key in fixture if key.startswith('output__')}
  if values.keys() != specs.keys():
    raise ValueError(f'Input keys differ from fixture {reference.name}')

  def populate(arrays):
    for key, array in arrays.items():
      if array.shape != values[key].shape or array.dtype != values[key].dtype:
        raise ValueError(f'Input shape or dtype mismatch for {reference.name} {key}')
      array[:] = values[key]

  inputs = allocate_inputs(specs, populate)
  if warp:
    def call():
      return {'warp': run(**inputs).realize()}
  else:
    def call():
      run(output_buffers=outputs, **inputs)
      return outputs

  for _ in range(WARMUPS if timed else 0):
    check_offroad(PARAMS)
    call()
    gpu.synchronize()
  check_offroad(PARAMS)
  result = call()
  gpu.synchronize()
  arrays = check_arrays({key: value.numpy() for key, value in result.items()}, expected, warp, diagnostic=not timed)
  if not timed:
    return {'arrays': arrays}

  samples = []
  for _ in range(SAMPLES):
    check_offroad(PARAMS)
    gpu.synchronize()
    start = time.perf_counter_ns()
    call()
    gpu.synchronize()
    samples.append((time.perf_counter_ns() - start) / 1e6)
  return {'arrays': arrays, 'p95_ms': float(np.quantile(samples, 0.95))}


def check_selected(path, expected):
  """sunnypilot's device check: the selected model replays its recorded check frame bit for bit on this GPU."""
  from openpilot.sunnypilot.modeld_v2 import mock_parity

  if mock_parity.ON_MOCK:
    raise RuntimeError('The selected model check must run on the real GPU')
  try:
    mock_parity.check(str(path))
  except mock_parity.ParityError as exc:
    raise RuntimeError(f'Selected model check frame failed: {exc}') from exc
  if digest(path) != expected:
    raise ValueError(f'{path.name} changed during the check')
  return {'artifact': path.name, 'sha256': expected, 'check_frame': 'bit-identical'}


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--manifest-sha256', required=True, help='Trusted manifest digest from the downloaded trial receipt')
  args = parser.parse_args()

  try:
    check_offroad(PARAMS)
    if not Path('/AGNOS').is_file() or not stat.S_ISCHR(Path('/dev/kgsl-3d0').stat().st_mode):
      raise RuntimeError('An AGNOS device with the real QCOM GPU is required')
    manifest_path = ROOT / 'rivpilot-manifest.json'
    if digest(manifest_path) != args.manifest_sha256:
      raise ValueError('Manifest digest does not match the verified trial receipt')
    manifest = json.loads(manifest_path.read_text())
    files = manifest['files']
    selected, selected_sha256 = selected_model(PARAMS, MODEL_ROOT, manifest)
    artifacts = {name: (verified_file(ROOT, files, f'{MODEL_DIR}/{name}'), {
      fixture: verified_file(ROOT, files, f'qcom-reference/{name}.{fixture}.npz') for fixture in ('scene', 'random')
    }) for name in NETWORKS + WARPS}

    os.environ.pop('PROFILE', None)
    os.environ.pop('VIZ', None)
    os.environ.update(DEV='QCOM', CACHELEVEL='0', OPENPILOT_HACKS='1')
    # Match launcher's module aliases without creating symlinks or writing params.
    sys.path[:0] = [str(ROOT), str(ROOT / 'tinygrad_repo')]
    from tinygrad import Device

    gpu = Device['QCOM']
    if type(getattr(gpu, 'iface', None)).__name__ != 'KGSLIface':
      raise RuntimeError('Expected the real KGSL interface')
    cases = {name: check_case(*paths, gpu, name in WARPS) for name, paths in artifacts.items()}
    budget = frame_budgets({name: case['scene']['p95_ms'] for name, case in cases.items()})
    check_offroad(PARAMS)
    model_manager = check_selected(selected, selected_sha256)
    check_offroad(PARAMS)
    passed = (all(not array['mismatched'] for case in cases.values() for array in case['scene']['arrays'].values())
              and all(ms <= FRAME_BUDGET_MS for ms in budget.values()))
    print(json.dumps({'passed': passed, 'cases': cases, 'model_manager': model_manager, 'combined_p95_ms_by_camera': budget,
                      'frame_budget_ms': FRAME_BUDGET_MS}, indent=2))
    return 0 if passed else 1
  except (OSError, ValueError, RuntimeError, KeyError, TypeError, pickle.UnpicklingError) as exc:
    print(f'Model acceptance failed: {exc}', file=sys.stderr)
    return 1


if __name__ == '__main__':
  sys.exit(main())
