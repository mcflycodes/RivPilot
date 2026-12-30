#!/usr/bin/env python3
"""Start both model runtimes on tinygrad's a630 mock and record the parked-acceptance fixtures.

Runs in the AGNOS build container, where openpilot sees comma hardware, before the tree is stripped, with
DEV=MOCK+QCOM. Usage: check-qcom-models.py MODEL_MANAGER_PKL

1. Stock runtime (no model selected): modeld and dmonitoringmodeld build their ModelState for both cameras,
   then the driving model warms up and runs a frame, as modeld does at start.
2. Fixtures: each packaged network and warp runs a random and a scene input on the mock. Networks are compared
   with tinygrad's CPU run of the ONNX source, warps with the CPU warp. The outputs are saved under
   qcom-reference/ for check-models-offroad.py to compare with the real GPU while parked.
3. Model manager runtime: the downloaded catalog model replays its recorded device check frame bit for bit
   (sunnypilot's mock_parity), then modeld_v2 builds its ModelState for both cameras and warms up.
Writes qcom-model-verification.json.
"""

import hashlib
import json
import os
from pathlib import Path
import pickle
import sys

import numpy as np

MODELS = Path('openpilot/selfdrive/modeld/models')
REFERENCES = Path('qcom-reference')
NETWORKS = {'driving_tinygrad.pkl': 'driving_supercombo.onnx', 'dmonitoring_model_tinygrad.pkl': 'dmonitoring_model.onnx'}
RTOL, ATOL = 0.06, 0.08


def sha256(path):
  with Path(path).open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def finite(outputs):
  return all(np.isfinite(np.asarray(value, dtype=np.float64)).all() for value in outputs.values()
             if isinstance(value, np.ndarray) and value.dtype.kind in 'fiu')


def save_reference(name, fixture, inputs, outputs):
  arrays = {f'input__{key}': value for key, value in inputs.items()}
  arrays.update({f'output__{key}': value for key, value in outputs.items()})
  REFERENCES.mkdir(exist_ok=True)
  np.savez_compressed(REFERENCES / f'{name}.{fixture}.npz', **arrays)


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


def scene_luma(height, width, monitoring):
  y, x = np.ogrid[0:1:height * 1j, -1:1:width * 1j]
  if monitoring:
    # Soft cabin shading and a head-shaped region under a diffuse light source.
    head = np.exp(-((x + 0.15) / 0.38)**4 - ((y - 0.47) / 0.3)**4)
    return 47 + 21 * (1 - y) + 85 * head + 12 * np.cos(2 * x + y)
  below_horizon = (1 + np.tanh(35 * (y - 0.44))) / 2
  lane = np.exp(-((np.abs(x) - (0.05 + 0.72 * (y - 0.44))) / 0.028)**2)
  return (1 - below_horizon) * (177 - 42 * y + 15 * x) + below_horizon * (74 + 24 * y + 68 * lane)


def scene_inputs(specs):
  from openpilot.common.transformations.model import DM_INPUT_SIZE
  values = {name: np.zeros(shape, dtype=dtype) for name, (shape, dtype, _) in specs.items()}
  if 'new_img' in values:
    image = values['new_img']
    image[:, :4] = scene_luma(*image.shape[-2:], monitoring=False)
    image[:, 4:] = 128
    values['traffic_convention'][0] = (1, 0)
    values['action_t'][0] = (0.20, 0.30)
  else:
    width, height = DM_INPUT_SIZE
    values['input_img'][0] = scene_luma(height, width, monitoring=True).ravel()
  # Recurrent states and calibration use modeld's cold-start values.
  return values


def allocate(specs, values):
  from tinygrad_repo.examples.openpilot.helpers import allocate_inputs

  def populate(arrays):
    for name, value in values.items():
      arrays[name][:] = value
  return allocate_inputs(specs, populate)


def evaluate(model, values):
  from tinygrad import Device
  from tinygrad_repo.examples.openpilot.helpers import allocate_inputs
  buffers = allocate_inputs(model['output_specs'])
  model['run'](output_buffers=buffers, **allocate(model['input_specs'], values))
  Device.default.synchronize()
  return {name: buffer.numpy().copy() for name, buffer in buffers.items()}


def compare_arrays(actual, expected):
  assert actual.shape == expected.shape
  if np.issubdtype(expected.dtype, np.inexact):
    matched = np.isclose(actual, expected, rtol=RTOL, atol=ATOL, equal_nan=False)
  else:
    matched = actual == expected
  return {'max_abs_error': float(np.max(np.abs(actual.astype(np.float64) - expected))),
          'mismatched': int(np.count_nonzero(~matched)), 'elements': matched.size}


def check_network(compiled):
  from tinygrad import Context, Tensor
  from tinygrad.nn.onnx import OnnxRunner
  from tinygrad_repo.examples.openpilot.compile_onnx import onnx_metadata
  from tinygrad_repo.examples.openpilot.helpers import load_pickle

  source, pkl = MODELS / NETWORKS[compiled], MODELS / compiled
  model = load_pickle(pkl, out_of_band=True)
  specs = model['input_specs']
  assert all(device == 'QCOM' for _, _, device in (specs | model['output_specs']).values())
  properties, shapes = onnx_metadata(source)
  assert model['metadata'] == {'metadata': properties, 'output_shapes': shapes, 'input_shapes': {k: v[0] for k, v in specs.items()}}

  values, scene = generated_input(specs), scene_inputs(specs)
  measured, scene_measured = evaluate(model, values), evaluate(model, scene)
  with Context(DEV='CPU:LLVM', IMAGE=0, FLOAT16=0):
    cpu = OnnxRunner(source)({name: Tensor(value, device='CPU') for name, value in values.items()})
    reference = {name: tensor.numpy() for name, tensor in cpu.items()}
  errors = {name: compare_arrays(measured[name], expected) for name, expected in reference.items()}
  for name, error in errors.items():
    print(f'{compiled} {name}: tinygrad CPU {error}', flush=True)
  if not finite(measured) or not finite(scene_measured):
    raise ValueError(f'{compiled}: nonfinite outputs on the mock')
  save_reference(compiled, 'random', values, measured)
  save_reference(compiled, 'scene', scene, scene_measured)
  return {'sha256': sha256(pkl), 'onnx_sha256': sha256(source), 'input_shapes': {k: v[0] for k, v in specs.items()},
          'output_shapes': shapes, 'tinygrad_cpu': errors, 'rtol': RTOL, 'atol': ATOL, 'parked_reference': 'mock'}


def check_warp(camera, monitoring):
  from tinygrad import Context
  from tinygrad_repo.examples.openpilot.compile_warp import NV12Frame, make_frame_prepare, make_luma_warp
  from openpilot.common.transformations.model import DM_INPUT_SIZE, MEDMODEL_INPUT_SIZE
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info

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
  scene_frame = np.full(frame_shape, 128, dtype=np.uint8)
  planes = scene_frame.reshape(-1, frame_shape[-1])
  planes[:, :stride * y_height].reshape(-1, y_height, stride)[:, :height, :width] = scene_luma(height, width, monitoring)
  scene = values | {'input_frame': scene_frame}
  with Context(DEV='CPU:LLVM', IMAGE=0, FLOAT16=0):
    cpu_specs = {key: (shape, dtype, 'CPU') for key, (shape, dtype, _) in specs.items()}
    frame = NV12Frame(width, height, stride, y_height, uv_height, frame_shape[-1])

    def cpu_warp(fixture):
      inputs = allocate(cpu_specs, fixture)
      if monitoring:
        return make_luma_warp(frame, *DM_INPUT_SIZE, border_fill=16)(inputs['input_frame'], inputs['M_inv']).numpy()
      warp = make_frame_prepare(frame, *MEDMODEL_INPUT_SIZE)
      return np.stack([warp(inputs['input_frame'][i], inputs['M_inv'][i]).numpy() for i in range(2)])

    expected = cpu_warp(values)
    scene_reference = cpu_warp(scene)
  assert actual.shape == expected.shape
  error = np.abs(actual.astype(np.int16) - expected.astype(np.int16))
  save_reference(name, 'random', values, {'warp': expected})
  save_reference(name, 'scene', scene, {'warp': scene_reference})
  return name, {'sha256': sha256(pkl), 'input_shapes': {k: v[0] for k, v in specs.items()}, 'output_shape': actual.shape,
                'parked_reference': 'tinygrad_cpu', 'atol': 1,
                'tinygrad_cpu': {'warp': {'max_abs_error': int(np.max(error)), 'mismatched': int(np.count_nonzero(error > 1)),
                                         'elements': error.size}}}


def stock_runtime(cameras):
  from openpilot.selfdrive.modeld.constants import ModelConstants
  from openpilot.selfdrive.modeld.dmonitoringmodeld import ModelState as MonitoringState
  from openpilot.selfdrive.modeld.modeld import ModelState as DrivingState

  started = {}
  for camera in cameras:
    driving = DrivingState(camera.width, camera.height, False)
    driving.warmup()
    frames = {key: np.zeros(driving.frame_copy_size, dtype=np.uint8) for key in driving.vision_input_names}
    inputs = {'desire_pulse': np.zeros(ModelConstants.DESIRE_LEN, dtype=np.float32),
              'traffic_convention': np.array([1, 0], dtype=np.float32), 'action_t': np.array([0.2, 0.3], dtype=np.float32)}
    outputs = driving.run(frames, dict.fromkeys(driving.vision_input_names, np.eye(3, dtype=np.float32)), inputs)
    if not finite(outputs):
      raise ValueError(f'modeld: nonfinite outputs at {camera.width}x{camera.height}')
    MonitoringState(camera.width, camera.height)
    started[f'{camera.width}x{camera.height}'] = {'modeld': 'warmup and one frame', 'dmonitoringmodeld': 'loaded'}
    print(f'stock runtime started at {camera.width}x{camera.height}', flush=True)
  return started


def model_manager_runtime(pkl, cameras):
  from openpilot.sunnypilot.modeld_v2 import mock_parity
  mock_parity.check(str(pkl))
  print(f'{pkl.name}: bit-identical to its comma four check frame on the mock', flush=True)
  os.environ['COMBINED_MODEL_PKL'] = str(pkl)
  from openpilot.sunnypilot.modeld_v2.modeld import ModelState
  started = {}
  for camera in cameras:
    ModelState(camera.width, camera.height).warmup()
    started[f'{camera.width}x{camera.height}'] = 'warmup'
    print(f'model manager runtime started at {camera.width}x{camera.height}', flush=True)
  return {'artifact': pkl.name, 'sha256': sha256(pkl), 'check_frame_parity': True, 'modeld_v2': started}


def main(manager_pkl):
  if not os.environ.get('DEV', '').startswith('MOCK+QCOM'):
    raise RuntimeError('run with DEV=MOCK+QCOM')
  from tinygrad import Device
  from openpilot.common.hardware import COMMA_HARDWARE
  from openpilot.common.transformations.camera import _ar_ox_fisheye, _os_fisheye
  assert COMMA_HARDWARE, 'run inside the AGNOS image'
  # Open the mock first: Device caches it, so the runtimes' own DEV=QCOM context gets the mock too.
  gpu = Device['QCOM']
  interface, arch = type(getattr(gpu, 'iface', None)).__name__, str(gpu.arch)
  if interface != 'MOCKIface' or arch.split(',', maxsplit=1)[0] != 'a630':
    raise RuntimeError(f'expected the a630 mock, got {interface} {arch}')
  cameras = (_ar_ox_fisheye, _os_fisheye)

  files = {name: check_network(name) for name in NETWORKS}
  files.update(check_warp(camera, monitoring) for camera in cameras for monitoring in (False, True))
  cpu_parity = all(error['mismatched'] == 0 for record in files.values() for error in record['tinygrad_cpu'].values())
  if not cpu_parity:
    print('::warning::The CPU comparison found QCOM model differences. Run parked GPU acceptance before onroad use.')
  report = {
    'device': arch, 'interface': interface, 'host_target': os.environ.get('HCQ_RUNTIME_DEV', ''),
    'cpu_parity': cpu_parity, 'files': files,
    'stock_runtime': stock_runtime(cameras),
    'model_manager_runtime': model_manager_runtime(Path(manager_pkl), cameras),
  }
  text = json.dumps(report, sort_keys=True, indent=2, allow_nan=False, default=list) + '\n'
  Path('qcom-model-verification.json').write_text(text)
  print(text)


if __name__ == '__main__':
  main(*sys.argv[1:])
