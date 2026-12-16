"""Compare trial model pickles with CPU references while the build mock is active."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import pickle
import sys

import numpy as np
import onnxruntime as ort
from tinygrad_repo.examples.openpilot.compile_onnx import onnx_metadata
from tinygrad_repo.examples.openpilot.compile_warp import NV12Frame, make_frame_prepare, make_luma_warp
from tinygrad_repo.examples.openpilot.helpers import allocate_inputs, load_pickle
from tinygrad import Context, Device, Tensor
from tinygrad.nn.onnx import OnnxRunner

from openpilot.common.transformations.camera import _ar_ox_fisheye, _os_fisheye
from openpilot.common.transformations.model import DM_INPUT_SIZE, MEDMODEL_INPUT_SIZE
from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
from openpilot.selfdrive.modeld.parse_model_outputs import Parser
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info

MODELS = Path('openpilot/selfdrive/modeld/models')
REFERENCES = Path('qcom-reference')


def save_reference(name, inputs, outputs):
  arrays = {f'input__{key}': value for key, value in inputs.items()}
  arrays.update({f'output__{key}': value for key, value in outputs.items()})
  REFERENCES.mkdir(exist_ok=True)
  np.savez_compressed(REFERENCES / f'{name}.npz', **arrays)


class SliceUnpickler(pickle.Unpickler):
  def find_class(self, module, name):
    if (module, name) == ('builtins', 'slice'):
      return slice
    raise pickle.UnpicklingError(f'Unexpected output-slice type {module}.{name}')


def physical_outputs(raw, metadata):
  slices = SliceUnpickler(io.BytesIO(base64.b64decode(metadata['output_slices']))).load()
  outs = Parser().parse_outputs({name: raw[:, sl].astype(np.float32) for name, sl in slices.items()})
  times = np.asarray(ModelConstants.T_IDXS) <= 3.0
  # Report raw model actions before longitudinal smoothing at a common 20 m/s.
  return {
    'lateral_path_m_through_3s': outs['plan'][0, times, Plan.POSITION][:, 1],
    'first_lead_distance_m': float(outs['lead'][0, 0, 0, 0]),
    'first_lead_probability': float(outs['lead_prob'][0, 0]),
    'desired_curvature_per_m_at_20mps': float(outs['action'][0, 0]) / 20.0**2,
    'desired_acceleration_mps2': float(outs['action'][0, 1]),
  }


def physical_difference(actual, expected):
  return {name: float(np.max(np.abs(np.asarray(value) - expected[name]))) for name, value in actual.items()}


def evaluate(model, values):
  inputs = allocate(model['input_specs'], values)
  buffers = allocate_inputs(model['output_specs'])
  model['run'](output_buffers=buffers, **inputs)
  Device.default.synchronize()
  return {name: buffer.numpy().copy() for name, buffer in buffers.items()}


def calibrate(paths, model, values, measured, reference, ort_reference):
  props = model['metadata']['metadata']
  raw_cpu = physical_outputs(reference['outputs'], props)
  raw_ort = physical_outputs(ort_reference, props)
  raw_trial = physical_outputs(measured['outputs'], props)
  comparisons = {
    'trial': {'vs_tinygrad_cpu': physical_difference(raw_trial, raw_cpu),
              'vs_onnxruntime_cpu': physical_difference(raw_trial, raw_ort)}
  }
  official_reference = None
  for label, path in zip(('official_1_0', 'rivpilot_build_11_bundled'), paths, strict=True):
    control = load_pickle(path, out_of_band=True)
    assert control['input_specs'] == model['input_specs'] and control['output_specs'] == model['output_specs'], label
    assert control['metadata'] == model['metadata'], label
    outputs = evaluate(control, values)
    if label == 'official_1_0':
      official_reference = outputs
    raw = outputs['outputs']
    values_in_units = physical_outputs(raw, props)
    comparisons[label] = {
      'sha256': sha256(path),
      'tinygrad_cpu': compare_arrays(raw, reference['outputs']),
      'onnxruntime_cpu': compare_arrays(raw, ort_reference),
      'trial_raw': {name: compare_arrays(value, measured[name]) for name, value in outputs.items()},
      'vs_tinygrad_cpu': physical_difference(values_in_units, raw_cpu),
      'vs_onnxruntime_cpu': physical_difference(values_in_units, raw_ort),
      'vs_trial': physical_difference(values_in_units, raw_trial),
    }
  assert official_reference is not None
  return comparisons, official_reference


def sha256(path):
  with path.open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def generated_input(specs):
  rng = np.random.default_rng(42)
  inputs = {}
  for name, (shape, dtype, _) in specs.items():
    dtype = np.dtype(dtype)
    if np.issubdtype(dtype, np.floating):
      inputs[name] = rng.standard_normal(shape).astype(dtype)
    elif dtype == np.dtype(bool):
      inputs[name] = rng.integers(0, 2, size=shape).astype(dtype)
    else:
      inputs[name] = rng.integers(0, 256, size=shape).astype(dtype)
  return inputs


def allocate(specs, values):
  def populate(arrays):
    for name, value in values.items():
      arrays[name][:] = value

  return allocate_inputs(specs, populate)


def compare_model(onnx, compiled, calibration_paths=()):
  source, pkl = MODELS / onnx, MODELS / compiled
  model = load_pickle(pkl, out_of_band=True)
  specs, outputs = model['input_specs'], model['output_specs']
  assert all(device == 'QCOM' for _, _, device in (specs | outputs).values())
  properties, shapes = onnx_metadata(source)
  assert model['metadata'] == {'metadata': properties, 'output_shapes': shapes, 'input_shapes': {k: v[0] for k, v in specs.items()}}

  values = generated_input(specs)
  measured = evaluate(model, values)

  with Context(DEV='CPU:LLVM', IMAGE=0, FLOAT16=0):
    cpu = OnnxRunner(source)({name: Tensor(value, device='CPU') for name, value in values.items()})
    reference = {name: tensor.numpy() for name, tensor in cpu.items()}

  options = ort.SessionOptions()
  options.intra_op_num_threads = 2
  options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
  session = ort.InferenceSession(str(source), options, providers=['CPUExecutionProvider'])
  ort_errors = {}
  cpu_errors = {}
  results = dict(zip((o.name for o in session.get_outputs()), session.run(None, values), strict=True))
  for name, expected in results.items():
    assert isinstance(expected, np.ndarray)
    actual = measured[name]
    ort_errors[name] = compare_arrays(actual, expected)
    cpu_errors[name] = compare_arrays(actual, reference[name])
    print(f'{compiled} {name}: tinygrad CPU {cpu_errors[name]}, ONNX Runtime CPU {ort_errors[name]}', flush=True)
  record = {'sha256': sha256(pkl), 'onnx_sha256': sha256(source), 'input_shapes': {k: v[0] for k, v in specs.items()},
            'output_shapes': shapes, 'onnx_metadata': properties, 'tinygrad_cpu': cpu_errors, 'onnxruntime_cpu': ort_errors,
            'rtol': 0.06, 'atol': 0.08}
  if calibration_paths:
    record['calibration'], parked_reference = calibrate(calibration_paths, model, values, measured, reference, results['outputs'])
    record['parked_reference'] = 'official_1_0_mock'
  else:
    parked_reference = reference
    record['parked_reference'] = 'tinygrad_cpu'
  save_reference(compiled, values, parked_reference)
  return record


def compare_arrays(actual, expected):
  assert actual.shape == expected.shape
  assert np.isfinite(actual).all() and np.isfinite(expected).all()
  if np.issubdtype(expected.dtype, np.inexact):
    matched = np.isclose(actual, expected, rtol=0.06, atol=0.08, equal_nan=False)
  else:
    matched = actual == expected
  return {'max_abs_error': float(np.max(np.abs(actual.astype(np.float64) - expected))),
          'mismatched': int(np.count_nonzero(~matched)), 'elements': matched.size}


def compare_warp(camera, monitoring):
  width, height = camera.width, camera.height
  stride, y_height, uv_height, size = get_nv12_info(width, height)
  name = f"{'dm' if monitoring else 'driving'}_warp_{width}x{height}_tinygrad.pkl"
  pkl = MODELS / name
  with pkl.open('rb') as stream:
    model = pickle.load(stream)
  specs = model['input_specs']
  assert not model['metadata']
  frame_shape = (size,) if monitoring else (2, stride * (y_height + uv_height))
  transform_shape = (3, 3) if monitoring else (2, 3, 3)
  assert specs['input_frame'] == (frame_shape, '|u1', 'QCOM')
  assert specs['M_inv'] == (transform_shape, '<f4', 'NPY' if monitoring else 'QCOM')

  transform = np.array([[1.0, 0.0, 0.25], [0.0, 1.0, 0.75], [0.0, 0.0, 1.0]], dtype=np.float32)
  rng = np.random.default_rng(42)
  values = {'input_frame': rng.integers(0, 256, size=frame_shape, dtype=np.uint8),
            'M_inv': transform if monitoring else np.stack((transform, transform))}
  actual = model['run'](**allocate(specs, values)).numpy()
  with Context(DEV='CPU:LLVM', IMAGE=0, FLOAT16=0):
    cpu_specs = {name: (shape, dtype, 'CPU') for name, (shape, dtype, _) in specs.items()}
    inputs = allocate(cpu_specs, values)
    frame = NV12Frame(width, height, stride, y_height, uv_height, frame_shape[-1])
    if monitoring:
      warp = make_luma_warp(frame, *DM_INPUT_SIZE, border_fill=16)
      expected = warp(inputs['input_frame'], inputs['M_inv']).numpy()
    else:
      warp = make_frame_prepare(frame, *MEDMODEL_INPUT_SIZE)
      expected = np.stack([warp(inputs['input_frame'][i], inputs['M_inv'][i]).numpy() for i in range(2)])
  assert actual.shape == expected.shape
  error = np.abs(actual.astype(np.int16) - expected.astype(np.int16))
  save_reference(name, values, {'warp': expected})
  return name, {'sha256': sha256(pkl), 'input_shapes': {k: v[0] for k, v in specs.items()}, 'output_shape': actual.shape,
                'parked_reference': 'tinygrad_cpu',
                'tinygrad_cpu': {'warp': {'max_abs_error': int(np.max(error)), 'mismatched': int(np.count_nonzero(error > 1)),
                                         'elements': error.size}}, 'atol': 1}


if __name__ == '__main__':
  device = Device['QCOM'].arch
  assert device is not None and device.split(',')[0] == 'a630'
  files = {
    'driving_tinygrad.pkl': compare_model('driving_supercombo.onnx', 'driving_tinygrad.pkl', tuple(map(Path, sys.argv[1:]))),
    'dmonitoring_model_tinygrad.pkl': compare_model('dmonitoring_model.onnx', 'dmonitoring_model_tinygrad.pkl'),
  }
  files.update(compare_warp(camera, monitoring) for camera in (_ar_ox_fisheye, _os_fisheye) for monitoring in (False, True))
  cpu_parity = all(error['mismatched'] == 0 for record in files.values() for error in record['tinygrad_cpu'].values())
  if not cpu_parity:
    print('::warning::The CPU comparison found QCOM model differences. Check the published control and run parked GPU acceptance before onroad use.')
  report = json.dumps({
    'device': device, 'mock_commit': os.environ['QCOM_MOCK_COMMIT'], 'host_target': os.environ['HCQ_RUNTIME_DEV'],
    'cpu_parity': cpu_parity, 'files': files,
  }, sort_keys=True, indent=2, allow_nan=False) + '\n'
  Path('qcom-model-verification.json').write_text(report)
  print(report)
