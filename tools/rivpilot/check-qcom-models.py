"""Compare trial model pickles with CPU references while the build mock is active."""

import hashlib
import json
import os
from pathlib import Path
import pickle

import numpy as np
import onnxruntime as ort
from tinygrad_repo.examples.openpilot.compile_onnx import onnx_metadata
from tinygrad_repo.examples.openpilot.compile_warp import NV12Frame, make_frame_prepare, make_luma_warp
from tinygrad_repo.examples.openpilot.helpers import allocate_inputs, load_pickle
from tinygrad import Context, Device, Tensor
from tinygrad.nn.onnx import OnnxRunner

from openpilot.common.transformations.camera import _ar_ox_fisheye, _os_fisheye
from openpilot.common.transformations.model import DM_INPUT_SIZE, MEDMODEL_INPUT_SIZE
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info

MODELS = Path('openpilot/selfdrive/modeld/models')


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


def compare_model(onnx, compiled):
  source, pkl = MODELS / onnx, MODELS / compiled
  model = load_pickle(pkl, out_of_band=True)
  specs, outputs = model['input_specs'], model['output_specs']
  assert all(device == 'QCOM' for _, _, device in (specs | outputs).values())
  properties, shapes = onnx_metadata(source)
  assert model['metadata'] == {'metadata': properties, 'output_shapes': shapes, 'input_shapes': {k: v[0] for k, v in specs.items()}}

  values = generated_input(specs)
  buffers = allocate_inputs(outputs)
  model['run'](output_buffers=buffers, **allocate(specs, values))
  Device.default.synchronize()
  measured = {name: buffer.numpy().copy() for name, buffer in buffers.items()}

  with Context(DEV='CPU:LLVM', IMAGE=0, FLOAT16=0):
    cpu = OnnxRunner(source)({name: Tensor(value, device='CPU') for name, value in values.items()})
    reference = {name: tensor.numpy() for name, tensor in cpu.items()}

  options = ort.SessionOptions()
  options.intra_op_num_threads = 2
  options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
  session = ort.InferenceSession(str(source), options, providers=['CPUExecutionProvider'])
  ort_errors = {}
  cpu_errors = {}
  for descriptor, expected in zip(session.get_outputs(), session.run(None, values), strict=True):
    name = descriptor.name
    assert isinstance(expected, np.ndarray)
    actual = measured[name]
    ort_errors[name] = compare_arrays(actual, expected)
    cpu_errors[name] = compare_arrays(actual, reference[name])
    print(f'{compiled} {name}: tinygrad CPU {cpu_errors[name]}, ONNX Runtime CPU {ort_errors[name]}', flush=True)
  return {'sha256': sha256(pkl), 'onnx_sha256': sha256(source), 'input_shapes': {k: v[0] for k, v in specs.items()},
          'output_shapes': shapes, 'onnx_metadata': properties, 'tinygrad_cpu': cpu_errors, 'onnxruntime_cpu': ort_errors,
          'rtol': 0.06, 'atol': 0.08}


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
  return name, {'sha256': sha256(pkl), 'input_shapes': {k: v[0] for k, v in specs.items()}, 'output_shape': actual.shape,
                'tinygrad_cpu': {'warp': {'max_abs_error': int(np.max(error)), 'mismatched': int(np.count_nonzero(error > 1)),
                                         'elements': error.size}}, 'atol': 1}


if __name__ == '__main__':
  device = Device['QCOM'].arch
  assert device is not None and device.split(',')[0] == 'a630'
  files = {compiled: compare_model(onnx, compiled) for onnx, compiled in
           (('driving_supercombo.onnx', 'driving_tinygrad.pkl'), ('dmonitoring_model.onnx', 'dmonitoring_model_tinygrad.pkl'))}
  files.update(compare_warp(camera, monitoring) for camera in (_ar_ox_fisheye, _os_fisheye) for monitoring in (False, True))
  cpu_parity = all(error['mismatched'] == 0 for record in files.values() for error in record['tinygrad_cpu'].values())
  if not cpu_parity:
    print('::warning::QCOM model outputs differ from the pinned tinygrad CPU reference. This trial requires investigation before install.')
  report = json.dumps({
    'device': device, 'mock_commit': os.environ['QCOM_MOCK_COMMIT'], 'host_target': os.environ['HCQ_RUNTIME_DEV'],
    'cpu_parity': cpu_parity, 'files': files,
  }, sort_keys=True, indent=2, allow_nan=False) + '\n'
  Path('qcom-model-verification.json').write_text(report)
  print(report)
