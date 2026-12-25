"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import ast
import math
import unittest
from pathlib import Path

from openpilot.common.parameterized import parameterized

ROOT = Path(__file__).resolve().parents[4]
MODELS = {
  "modeld": ROOT / "openpilot/selfdrive/modeld/modeld.py",
  "modeld_v2": ROOT / "openpilot/sunnypilot/modeld_v2/modeld.py",
}
SPEED_DENOMINATORS = [(0.0, 6.25), (1.0, 6.25), (2.0, 6.25), (2.5, 6.25), (3.0, 9.0)]


class TestActionCurvatureFloor(unittest.TestCase):
  @parameterized.expand([(model, speed, denominator, action)
                         for model in MODELS for speed, denominator in SPEED_DENOMINATORS for action in (-0.1, 0.0, 0.1)])
  def test_action_curvature_floor(self, model, speed, denominator, action):
    """Evaluate the production action conversion before smoothing and standstill hold, without importing either runner."""
    path = MODELS[model]
    tree = ast.parse(path.read_text(), filename=str(path))
    conversions = [node.value for function in ast.walk(tree)
                   if isinstance(function, ast.FunctionDef) and function.name == "get_action_from_model"
                   for node in ast.walk(function)
                   if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "desired_curvature" for t in node.targets)
                   and isinstance(node.value, ast.BinOp) and isinstance(node.value.op, ast.Div)
                   and "model_output['action']" in ast.unparse(node.value)]
    self.assertEqual(len(conversions), 1, model)
    expression = compile(ast.Expression(conversions[0]), str(path), "eval")
    output = {"action": {(0, 0): action, (0, 1): 0.0}}
    actual = eval(expression, {"__builtins__": {"max": max}, "model_output": output, "v_ego": speed})
    expected = action / denominator
    if not math.isclose(actual, expected, rel_tol=1e-12):
      self.fail(f"{model} speed={speed} action={action} curvature={actual} expected={expected}")
