from unittest.mock import patch

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.lib.rivian_gap import FOLLOW, STOP
from openpilot.selfdrive.test.longitudinal_maneuvers import maneuver


def rivian_planner(cp, cp_sp, init_v):
  cp.brand = "rivian"
  cp.openpilotLongitudinalControl = True
  return LongitudinalPlanner(cp, cp_sp, init_v=init_v)


class TestRivianGap(OpenpilotTestCase):
  @patch.object(maneuver, "LongitudinalPlanner", rivian_planner)
  def test_maneuvers(self):
    params = Params()
    for offset, stop in ((0, 60), (-10, 55), (-20, 45)):
      params.put(FOLLOW, offset, block=True)
      params.put(STOP, stop, block=True)
      for name, speed, times, speeds, prob in (
        ("stop8", 8, [0, 5, 9], [8, 8, 0], None),
        ("stop13", 13, [0, 5, 11.5], [13, 13, 0], None),
        ("stop25", 25, [0, 5, 17.5], [25, 25, 0], None),
        ("cut-in", 20, [0, 2, 2.05], [15, 15, 15], [0, 0, 1]),
        ("restart", 10, [0, 5, 10, 16, 21], [10, 10, 0, 0, 10], None),
        ("hard", 20, [0, 5, 10], [20, 20, 0], None),
      ):
        with self.subTest(offset=offset, name=name):
          case = maneuver.Maneuver(name, 27., initial_speed=speed, initial_distance_lead=6 + 1.25 * speed,
                                   personality=log.LongitudinalPersonality.aggressive, lead_relevancy=True,
                                   cruise_values=[speed] * len(times), breakpoints=times, speed_lead_values=speeds,
                                   prob_lead_values=prob or [1.] * len(times))
          valid, _ = case.evaluate()
          gap = (case.x_lead[:len(case.t)] - case.x_ego)[case.lead_present]
          print(name, offset, round(min(gap), 3), round(-min(case.a_ego), 3))
          assert case.planner.mpc.gap is not None
          assert case.planner.mpc.gap.offset == offset
          assert valid and min(gap) > .4
          if name == "restart":
            assert min(case.v_ego) == 0 and case.v_ego[-1] > 5.
          elif name != "cut-in":
            assert case.v_ego[-1] < .1

  @patch.object(maneuver, "LongitudinalPlanner", rivian_planner)
  def test_gate_transitions(self):
    Params().put(STOP, 45, block=True)
    case = maneuver.Maneuver("set speed crosses gate twice", 20., initial_speed=10., initial_distance_lead=18.5,
                             personality=log.LongitudinalPersonality.aggressive, lead_relevancy=True,
                             breakpoints=[0., 5., 5.05, 12., 12.05], speed_lead_values=[10.] * 5,
                             cruise_values=[15., 15., 12., 12., 15.])
    valid, _ = case.evaluate()
    assert valid
    for i, t in enumerate(case.t[:-1]):
      if 5. <= t <= 8.1 or 12. <= t <= 15.1:
        assert abs(case.a_ego[i + 1] - case.a_ego[i]) < .05
    assert case.planner.mpc.gap is not None and case.planner.mpc.gap.active_reduction == 0.
