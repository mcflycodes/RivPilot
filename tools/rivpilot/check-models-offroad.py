#!/usr/bin/env python3
"""Exercise the six trial model artifacts on the internal GPU while parked."""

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


def check_arrays(actual, expected, warp):
  if actual.keys() != expected.keys():
    raise ValueError('Model output keys differ from the reference')
  summary = {}
  for name, reference in expected.items():
    output = actual[name]
    if output.shape != reference.shape or not np.isfinite(output).all() or not np.isfinite(reference).all():
      raise ValueError(f'Invalid output shape or nonfinite values for {name}')
    if warp:
      matched = np.abs(output.astype(np.int16) - reference.astype(np.int16)) <= 1
    elif np.issubdtype(reference.dtype, np.inexact):
      matched = np.isclose(output, reference, rtol=0.06, atol=0.08, equal_nan=False)
    else:
      matched = output == reference
    summary[name] = int(np.count_nonzero(~matched))
  return summary


def frame_budgets(times):
  return {size: sum(times[name] for name in NETWORKS + tuple(warp for warp in WARPS if size in warp))
          for size in CAMERAS}


def check_case(model_path, reference_path, gpu, warp):
  from tinygrad_repo.examples.openpilot.helpers import allocate_inputs, load_pickle

  with np.load(reference_path, allow_pickle=False) as fixture:
    values = {key.removeprefix('input__'): fixture[key] for key in fixture if key.startswith('input__')}
    expected = {key.removeprefix('output__'): fixture[key] for key in fixture if key.startswith('output__')}
  if warp:
    with model_path.open('rb') as stream:
      compiled = pickle.load(stream)
  else:
    compiled = load_pickle(model_path, out_of_band=True)
  specs = compiled['input_specs']
  if values.keys() != specs.keys():
    raise ValueError(f'Input keys differ from fixture for {model_path.name}')

  def populate(arrays):
    for key, array in arrays.items():
      if array.shape != values[key].shape or array.dtype != values[key].dtype:
        raise ValueError(f'Input shape or dtype mismatch for {model_path.name} {key}')
      array[:] = values[key]

  inputs = allocate_inputs(specs, populate)
  if warp:
    def call():
      return {'warp': compiled['run'](**inputs).realize()}
  else:
    outputs = allocate_inputs(compiled['output_specs'])

    def call():
      compiled['run'](output_buffers=outputs, **inputs)
      return outputs

  for _ in range(WARMUPS):
    check_offroad(PARAMS)
    call()
    gpu.synchronize()
  outputs = call()
  gpu.synchronize()
  mismatch = check_arrays({key: value.numpy() for key, value in outputs.items()}, expected, warp)

  samples = []
  for _ in range(SAMPLES):
    check_offroad(PARAMS)
    gpu.synchronize()
    start = time.perf_counter_ns()
    call()
    gpu.synchronize()
    samples.append((time.perf_counter_ns() - start) / 1e6)
  return {'mismatched': mismatch, 'p95_ms': float(np.quantile(samples, 0.95))}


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
    artifacts = {name: (verified_file(ROOT, files, f'{MODEL_DIR}/{name}'),
                        verified_file(ROOT, files, f'qcom-reference/{name}.npz')) for name in NETWORKS + WARPS}

    os.environ.update(DEV='QCOM', CACHELEVEL='0', OPENPILOT_HACKS='1')
    # Match launcher's module aliases without creating symlinks or writing params.
    sys.path[:0] = [str(ROOT), str(ROOT / 'tinygrad_repo')]
    from tinygrad import Device

    gpu = Device['QCOM']
    if type(getattr(gpu, 'iface', None)).__name__ != 'KGSLIface':
      raise RuntimeError('Expected the real KGSL interface')
    cases = {name: check_case(*paths, gpu, name in WARPS) for name, paths in artifacts.items()}
    budget = frame_budgets({name: case['p95_ms'] for name, case in cases.items()})
    check_offroad(PARAMS)
    passed = all(not any(case['mismatched'].values()) for case in cases.values()) and all(ms <= FRAME_BUDGET_MS for ms in budget.values())
    print(json.dumps({'passed': passed, 'cases': cases, 'combined_p95_ms_by_camera': budget, 'frame_budget_ms': FRAME_BUDGET_MS}, indent=2))
    return 0 if passed else 1
  except (OSError, ValueError, RuntimeError, KeyError, TypeError, pickle.UnpicklingError) as exc:
    print(f'Model acceptance failed: {exc}', file=sys.stderr)
    return 1


if __name__ == '__main__':
  sys.exit(main())
