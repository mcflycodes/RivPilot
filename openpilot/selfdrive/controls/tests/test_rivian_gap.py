from unittest.mock import Mock

import numpy as np

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, get_T_FOLLOW
from openpilot.selfdrive.controls.lib.rivian_gap import DEFAULTS, FOLLOW, STOP, RivianGap, read_gap

Personality = log.LongitudinalPersonality


class TestRivianGap(OpenpilotTestCase):
  def test_invalid(self):
    params = Mock()
    for key, default in DEFAULTS.items():
      for value in (None, "45", b"45", float("nan"), float("inf"), -21, 61, [], 1, True):
        params.get.return_value = value
        assert read_gap(params, key) == default
        params.get.assert_called_with(key, block=False)
      params.get.side_effect = OSError()
      assert read_gap(params, key) == default
      params.get.side_effect = None

  def test_personality(self):
    params = Params()
    params.put(STOP, 45, block=True)
    for name, seconds in (("aggressive", 1.125), ("standard", 1.3775), ("relaxed", 1.45)):
      personality = Personality.schema.enumerants[name]
      base = get_T_FOLLOW(personality)
      gap = RivianGap(params)
      gap.update(50.5, personality, base, 3.)
      assert gap.active_reduction == 1.5
      self.assertAlmostEqual(base * 20 + gap.reference(20) * 30, seconds * 20 - 1.5)
      gap.update(51, personality, base, 3.)
      assert gap.active_reduction == 0.

  def test_nonfinite_gap_reference(self):
    params = Params()
    mpc = LongitudinalMpc()
    mpc.gap = RivianGap(params)
    mpc.gap.update(40, Personality.standard, get_T_FOLLOW(), .05)
    mpc.set_cur_state(10., 0.)
    mpc.v_solution[:] = 11.
    mpc.v_solution[-1] = np.nan
    solver = Mock(wraps=mpc.solver)
    mpc.solver = solver
    for expected in (mpc.gap.reference(10.), 0.):
      solver.set.reset_mock()
      mpc.update(None, log.RadarState())
      refs = [ref[0] for _, key, ref in (call.args for call in solver.set.call_args_list) if key == "yref"]
      assert len(refs) == len(mpc.v_solution) and np.isfinite(refs).all()
      np.testing.assert_allclose(refs, expected)
      mpc.gap.reference = Mock(return_value=np.full_like(mpc.v_solution, np.nan))

  def test_solver_inputs(self):
    params = Params()
    stock, default, closer = LongitudinalMpc(), LongitudinalMpc(), LongitudinalMpc()
    for key in FOLLOW.values():
      params.put(key, 0, block=True)
    default.gap = RivianGap(params)
    params.put(STOP, 45, block=True)
    for key in FOLLOW.values():
      params.put(key, -20, block=True)
    closer.gap = RivianGap(params)
    for personality in (Personality.standard, Personality.aggressive, Personality.relaxed):
      for speed in (20., 10., 0.):
        radar = log.RadarState(leadOne=log.RadarState.LeadData(present=True, dRel=30., vLead=speed, modelProb=1.))
        for mpc in (stock, default, closer):
          if mpc.gap is not None:
            mpc.gap.update(40, personality, get_T_FOLLOW(personality), .05)
          mpc.set_weights(True, personality=personality)
          mpc.set_cur_state(speed, 0.)
          mpc.update(None, radar, personality)
        for attr in ("params", "yref", "x0", "x_sol", "u_sol"):
          assert getattr(stock, attr).tobytes() == getattr(default, attr).tobytes()
        # Previous acceleration follows the changed trajectory on subsequent solves.
        np.testing.assert_array_equal(stock.params[:, [0, 1, 2, 4, 5]], closer.params[:, [0, 1, 2, 4, 5]])
        assert np.any(closer.yref[:, 0]) and not closer.yref[:, 1:].any()
