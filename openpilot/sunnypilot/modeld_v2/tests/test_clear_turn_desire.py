"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace
from typing import cast

import numpy as np
from opendbc.car.structs import car
from tinygrad.tensor import Tensor

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.sunnypilot.modeld_v2.constants import ModelConstants
from openpilot.sunnypilot.modeld_v2.modeld import ModelState, clear_finished_turn


class TestClearTurnDesire(OpenpilotTestCase):
  def test_clears_only_turn_history(self):
    desire_q = Tensor(np.ones((100, 1, 8), np.float32)).contiguous().realize()
    img_q = Tensor(np.ones((10, 8), np.float32)).contiguous().realize()
    model = SimpleNamespace(constants=SimpleNamespace(DESIRE_LEN=8), adapter=SimpleNamespace(input_queues={'desire_q': desire_q, 'img_q': img_q}))
    ModelState.clear_turn_desire(cast(ModelState, model))
    history = desire_q.numpy()
    assert (history[..., 1:3] == 0).all()
    assert (history[..., [0, 3, 4, 5, 6, 7]] == 1).all()
    assert (img_q.numpy() == 1).all()

  def test_clears_after_desire_helper_ends_turn_and_model_settles(self):
    params = Params()
    params.put("LaneTurnDesire", True, block=True)
    params.put("LaneTurnValue", 20.0, block=True)
    dh = DesireHelper()
    car_state = car.CarState(vEgo=5.0, leftBlinker=True)
    dh.turn_repulse = 2

    desire_q = Tensor(np.ones((4, 1, 8), np.float32)).contiguous().realize()
    model = ModelState.__new__(ModelState)
    model.constants = ModelConstants()
    model.adapter = SimpleNamespace(input_queues={'desire_q': desire_q})

    desire_state = [0.0] * 8
    dh.update(car_state, True, 0.0)
    assert dh.desire == log.Desire.turnLeft
    turn_active = dh.turn_frames > 0
    dh.update(car_state, True, 0.0)
    assert dh.desire == log.Desire.none  # One-frame gap to allow another turn pulse.
    pending = clear_finished_turn(turn_active, dh.turn_frames, desire_state, model, None)
    assert not pending
    assert (desire_q.numpy() == 1).all()

    turn_active = dh.turn_frames > 0
    car_state.leftBlinker = False
    dh.update(car_state, True, 0.0)
    assert dh.desire == log.Desire.none
    desire_state[log.Desire.turnLeft] = 0.2
    pending = clear_finished_turn(turn_active, dh.turn_frames, desire_state, model, None)
    assert pending
    assert (desire_q.numpy() == 1).all()

    desire_state[log.Desire.turnLeft] = 0.0
    assert not clear_finished_turn(pending, dh.turn_frames, desire_state, model, None)
    assert (desire_q.numpy()[..., 1:3] == 0).all()
    assert (desire_q.numpy()[..., [0, 3, 4, 5, 6, 7]] == 1).all()
