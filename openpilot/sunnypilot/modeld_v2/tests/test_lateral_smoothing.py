import math

import numpy as np

from openpilot.cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.drive_helpers import lateral_timing
from openpilot.selfdrive.modeld.modeld import get_action_from_model
from openpilot.sunnypilot.modeld_v2.modeld import ModelState


class TestLateralSmoothing(OpenpilotTestCase):
  def test_schedule_and_delay(self):
    for speed, expected in ((0., .4), (2., .4), (5., .2), (6.5, .1), (8., 0.), (30., 0.)):
      delay, tau = lateral_timing("rivian", speed, .15)
      self.assertAlmostEqual(tau, expected)
      self.assertAlmostEqual(delay, .15 + expected)
      self.assertEqual(lateral_timing("toyota", speed, .15), (.15, 0.))

  def test_model_override(self):
    for brand, speed, post_fof, expected in (("rivian", 1., True, .4), ("rivian", 5., True, .3),
                                             ("rivian", 1., False, .3), ("toyota", 1., True, .3)):
      delay, tau = lateral_timing(brand, speed, .1, .3, post_fof)
      self.assertEqual(tau, expected)
      self.assertAlmostEqual(delay, .1 + expected)

  def test_action_hold_floor_and_filter(self):
    state = ModelState.__new__(ModelState)
    state.generation = 12
    state.MIN_LAT_CONTROL_SPEED = .3
    state.LONG_SMOOTH_SECONDS = 0.
    output = {"action": np.array([[.125, 0.]])}
    prev = log.ModelDataV2.Action(desiredCurvature=-.01)
    for speed, expected in ((.2, -.01), (1., .02 - .03 * math.exp(-DT_MDL / .4)), (8., .125 / 64)):
      delay, tau = lateral_timing("rivian", speed, .15)
      for action_fn in (state.get_action_from_model, get_action_from_model):
        action = action_fn(output, prev, delay, .2, speed, tau)
        self.assertAlmostEqual(action.desiredCurvature, expected)
