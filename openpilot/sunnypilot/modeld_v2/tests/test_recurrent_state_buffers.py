"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import ast
import base64
import importlib
import pickle
import sys
import types
from pathlib import Path

import numpy as np
import pytest

# comma openpilot #39534 (e335ebf4): a native model's next_* state outputs were views of the state inputs the same
# run reads, so the model wrote its next state over the state it was reading. The adapter now keeps separate
# buffers and modeld swaps them after the output sync. The adapter is exercised with tinygrad stood in by numpy
# arrays, so the test collects and runs without a GPU runtime, as test_action_curvature_floor does.
ROOT = Path(__file__).resolve().parents[4]
ADAPTERS = "openpilot.sunnypilot.modeld_v2.model_adapters"
TINYGRAD_USERS = (ADAPTERS, "openpilot.sunnypilot.modeld_v2.compile_modeld", "openpilot.sunnypilot.modeld_v2.stock_dependencies")
STUBBED = ("tinygrad", "tinygrad.device", "tinygrad.dtype", "tinygrad.tensor", "tinygrad.uop", "tinygrad.uop.ops",
           "tinygrad.engine", "tinygrad.engine.jit", "tinygrad.helpers", "tinygrad.nn", "tinygrad.nn.onnx")
STATES = {"state_img_q": (1, 2, 8), "state_desire_q": (1, 3), "state_feat_q": (1, 4)}  # Cheddar's three state pairs
HOST = {"desire": (1, 100, 8), "traffic_convention": (1, 2)}
MODELD_V2 = "openpilot/sunnypilot/modeld_v2/modeld.py"
STOCK_MODELD = "openpilot/selfdrive/modeld/modeld.py"
SWAP = "self.input_queues[name], self.outputs[next_name] = self.outputs[next_name], self.input_queues[name]"


class FakeTensor:
  """A device buffer stood in by a numpy array: what the adapter does with a state tensor, and nothing more."""

  def __init__(self, data, device=None, dtype=None):
    self.array = np.asarray(data)
    self.device = device

  shape = property(lambda self: self.array.shape)
  dtype = property(lambda self: self.array.dtype)

  def realize(self):
    return self

  def contiguous(self):
    return self

  def assign(self, value):
    self.array[...] = value
    return self

  def numpy(self):
    return self.array


class Placeholder:
  DEFAULT = "CPU"  # Device.DEFAULT is read at import time


def _stub(name):
  module = types.ModuleType(name)
  module.__path__ = []
  module.__getattr__ = lambda attr: Placeholder
  return module


class FakeRun:
  """The model: reads each state input, writes state + 1 to its next_* output, counts its calls in outputs."""
  input_names = ["host", *STATES, "output_buffers"]

  def __init__(self):
    self.calls = 0

  def __call__(self, host, output_buffers, **inputs):
    self.calls += 1
    for name in STATES:
      output_buffers[f"next_{name}"].numpy()[...] = inputs[name].numpy() + 1
    output_buffers["outputs"].numpy()[...] = self.calls


def make_jits():
  specs = {"new_img": ((1, 12, 128, 256), "uint8", "CPU")} | {n: (s, "float32", "CPU") for n, s in (HOST | STATES).items()}
  outputs = {"outputs": ((1, 8), "float32", "CPU")} | {f"next_{n}": (s, "float32", "CPU") for n, s in STATES.items()}
  slices = base64.b64encode(pickle.dumps({"lead": slice(0, 8)})).decode()
  return {"input_specs": specs, "output_specs": outputs, "run": FakeRun(),
          "metadata": {"output_shapes": {n: s for n, (s, _, _) in outputs.items()}, "metadata": {"output_slices": slices}}}


@pytest.fixture
def adapter():
  saved = {name: sys.modules.get(name) for name in (*STUBBED, *TINYGRAD_USERS)}
  for name in STUBBED:
    sys.modules[name] = _stub(name)
  sys.modules["tinygrad"].Tensor = sys.modules["tinygrad.tensor"].Tensor = FakeTensor
  for name in TINYGRAD_USERS:
    sys.modules.pop(name, None)
  try:
    module = importlib.import_module(ADAPTERS)
    yield module.NativeTinygradAdapter(make_jits(), 1928, 1208, "CPU", "CPU", "CPU")
  finally:
    for name, module in saved.items():
      if module is None:
        sys.modules.pop(name, None)
      else:
        sys.modules[name] = module


def state_arrays(adapter):
  return {name: (adapter.input_queues[name].numpy(), adapter.outputs[next_name].numpy()) for name, next_name in adapter.state_pairs.items()}


def test_state_buffers_are_separate(adapter):
  assert adapter.state_pairs == {name: f"next_{name}" for name in STATES}
  for name, (state, next_state) in state_arrays(adapter).items():
    assert state.shape == next_state.shape == STATES[name]
    assert adapter.input_queues[name] is not adapter.outputs[f"next_{name}"]
    assert not np.shares_memory(state, next_state)


def test_run_reads_its_input_intact_and_swap_hands_the_output_over(adapter):
  for run in (1, 2, 3):
    adapter.run()
    for name, (state, next_state) in state_arrays(adapter).items():
      np.testing.assert_array_equal(state, run - 1, err_msg=f"{name}: the run wrote over the state it was reading")
      np.testing.assert_array_equal(next_state, run)
    previous = {name: adapter.outputs[next_name] for name, next_name in adapter.state_pairs.items()}
    adapter.swap_states()
    for name, next_name in adapter.state_pairs.items():
      assert adapter.input_queues[name] is previous[name]  # the next input is the previous output's buffer
      np.testing.assert_array_equal(adapter.input_queues[name].numpy(), run)
      assert not np.shares_memory(adapter.input_queues[name].numpy(), adapter.outputs[next_name].numpy())


def test_warmup_reset_zeroes_both_sets(adapter):
  adapter.run()
  adapter.swap_states()
  adapter.run()
  adapter.packed_input[:3] = 7
  assert all(np.any(a) for arrays in state_arrays(adapter).values() for a in arrays)
  adapter.reset_warmup_buffers()
  for state, next_state in state_arrays(adapter).values():
    assert not np.any(state) and not np.any(next_state)
  assert not np.any(adapter.packed_input)


def run_method(path):
  tree = ast.parse((ROOT / path).read_text())
  model_state = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ModelState")
  return next(node for node in model_state.body if isinstance(node, ast.FunctionDef) and node.name == "run")


def numpy_sync_lines(run):
  return [node.lineno for node in ast.walk(run)
          if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "numpy"]


def test_modeld_v2_swaps_after_the_output_sync():
  run = run_method(MODELD_V2)
  swaps = [node.lineno for node in ast.walk(run) if isinstance(node, ast.Call) and ast.unparse(node) == "self.adapter.swap_states()"]
  assert len(swaps) == 1
  assert swaps[0] > max(numpy_sync_lines(run))


def test_stock_modeld_swaps_after_the_output_sync():
  run = run_method(STOCK_MODELD)
  swaps = [node.lineno for node in ast.walk(run) if isinstance(node, ast.Assign) and ast.unparse(node).replace("(", "").replace(")", "") == SWAP]
  assert len(swaps) == 1
  assert swaps[0] > max(numpy_sync_lines(run))


@pytest.mark.parametrize("path", [MODELD_V2, STOCK_MODELD, "openpilot/sunnypilot/modeld_v2/model_adapters.py"])
def test_no_next_state_output_is_a_view_of_its_input(path):
  source = (ROOT / path).read_text()
  assert "self.outputs[next_name] = input_view(" not in source
