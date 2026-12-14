"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import ast
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize('path', ['openpilot/selfdrive/modeld/modeld.py', 'openpilot/sunnypilot/modeld_v2/modeld.py'])
@pytest.mark.parametrize('v_ego, denominator', [(0.0, 6.25), (1.0, 6.25), (2.0, 6.25), (2.5, 6.25), (3.0, 9.0)])
@pytest.mark.parametrize('action', [-0.1, 0.0, 0.1])
def test_action_curvature_floor(path, v_ego, denominator, action):
  """Exercise the production conversion before smoothing/standstill hold, without loading GPU runners.

  Match comma #39182 and sunnypilot #2091: bound amplification of either steering direction at crawl speed.
  The standstill hold is downstream of this conversion and must remain unchanged.
  """
  tree = ast.parse((ROOT / path).read_text())
  conversions = [node.value for node in ast.walk(tree)
                 if isinstance(node, ast.Assign)
                 and any(isinstance(target, ast.Name) and target.id == 'desired_curvature' for target in node.targets)
                 and isinstance(node.value, ast.BinOp) and isinstance(node.value.op, ast.Div)
                 and "model_output['action']" in ast.unparse(node.value)]
  assert len(conversions) == 1
  expression = compile(ast.Expression(conversions[0]), path, 'eval')
  actual = eval(expression, {'model_output': {'action': np.array([[action, 0.0]])}, 'v_ego': v_ego})
  assert actual == pytest.approx(action / denominator)
