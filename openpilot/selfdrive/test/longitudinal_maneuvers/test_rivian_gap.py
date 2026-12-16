from itertools import permutations
from unittest.mock import patch

import numpy as np

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.lib.rivian_gap import DEFAULTS, FOLLOW, PROFILES, STOP
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_T_FOLLOW
from openpilot.selfdrive.test.longitudinal_maneuvers import maneuver


def rivian_planner(cp, cp_sp, init_v):
  cp.brand = "rivian"
  cp.openpilotLongitudinalControl = True
  return LongitudinalPlanner(cp, cp_sp, init_v=init_v)


def settings():
  params = Params()
  for stop in (60, 45):
    params.put(STOP, stop, block=True)
    for name, offset in zip(PROFILES, (0, -10, -20), strict=True):
      if stop == 45:
        params.put(FOLLOW[name], offset, block=True)
      else:
        offset = DEFAULTS[FOLLOW[name]]
      yield name, log.LongitudinalPersonality.schema.enumerants[name], offset, stop


class TestRivianGap(OpenpilotTestCase):
  @patch.object(maneuver, "LongitudinalPlanner", rivian_planner)
  def test_maneuvers(self):
    for profile, personality, offset, stop in settings():
      for name, speed, times, speeds, prob in (
        ("stop8", 8, [0, 5, 9], [8, 8, 0], None),
        ("stop13", 13, [0, 5, 11.5], [13, 13, 0], None),
        ("stop25", 25, [0, 5, 17.5], [25, 25, 0], None),
        ("cut-in", 20, [0, 2, 2.05], [15, 15, 15], [0, 0, 1]),
        ("restart", 10, [0, 5, 10, 21, 26], [10, 10, 0, 0, 10], None),
        ("hard", 20, [0, 5, 10], [20, 20, 0], None),
      ):
        with self.subTest(profile=profile, stop=stop, name=name):
          case = maneuver.Maneuver(name, 33., initial_speed=speed, initial_distance_lead=6 + 1.25 * speed,
                                   personality=personality, lead_relevancy=True,
                                   cruise_values=[speed] * len(times), breakpoints=times, speed_lead_values=speeds,
                                   prob_lead_values=prob or [1.] * len(times))
          valid, _ = case.evaluate()
          gap = (case.x_lead[:len(case.t)] - case.x_ego)[case.lead_present]
          print("result", profile, stop, name, round(min(gap), 3), round(-min(case.a_ego), 3))
          assert case.planner.mpc.gap is not None
          assert case.planner.mpc.gap.offsets[profile] == offset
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

  @patch.object(maneuver, "LongitudinalPlanner", rivian_planner)
  def test_settled(self):
    for profile, personality, offset, stop in settings():
      for speed in (10., 20., 30.):
        case = maneuver.Maneuver("steady lead", 100., initial_speed=speed, initial_distance_lead=6 + speed * 1.45,
                                 personality=personality, lead_relevancy=True, speed_lead_values=[speed, speed],
                                 cruise_values=[speed + 2, speed + 2])
        valid, logs = case.evaluate()
        gap = logs[-1, -1]
        target = speed * get_T_FOLLOW(personality) * (1 + offset / 100) + (stop / 10 if speed == 10 else 6)
        print("settled", profile, stop, speed, round(gap, 3), round(target, 3))
        assert valid and abs(gap - target) < .1
        assert np.ptp(logs[-40:, -1]) < .05

  @patch.object(maneuver, "LongitudinalPlanner", rivian_planner)
  def test_profile_switch(self):
    params = Params()
    profiles = log.LongitudinalPersonality.schema.enumerants
    stock_peaks, adjusted_peaks = [], []
    for start, end in permutations(PROFILES, 2):
      jumps = []
      for offsets in ((0, 0, 0), (0, -5, -10), (0, -10, -20), (20, -20, -20)):
        for name, value in zip(PROFILES, offsets, strict=True):
          params.put(FOLLOW[name], value, block=True)
        initial_time = get_T_FOLLOW(profiles[start]) * (1 + offsets[PROFILES.index(start)] / 100)
        case = maneuver.Maneuver("profile switch", 14., initial_speed=20., initial_distance_lead=6 + 20 * initial_time,
                                 personality=profiles[start], lead_relevancy=True, speed_lead_values=[20., 20.], cruise_values=[25., 25.])
        step = case._step

        def switch(i, case=case, end=end, step=step):
          if i == 100:
            case.personality = profiles[end]
          step(i)

        with patch.object(case, "_step", switch):
          valid, _ = case.evaluate()
        assert valid and case.planner.mpc.gap is not None
        expected = get_T_FOLLOW(profiles[end]) * (1 + offsets[PROFILES.index(end)] / 100)
        self.assertAlmostEqual(case.planner.mpc.gap.follow_time, expected)
        jumps.append(abs(case.a_ego[101] - case.a_ego[100]))
        peaks = adjusted_peaks if any(offsets) else stock_peaks
        peaks.append(max(abs(np.diff(case.a_ego[100:]))))
      print("switch", start, end, [float(v) for v in jumps])
      assert max(jumps[1:]) <= jumps[0] + 1e-5
    # Stock Relaxed and Standard share one time target. Compare the full ramp
    # against the largest stock transition, as well as each switch frame above.
    print("peak step", max(stock_peaks), max(adjusted_peaks))
    assert max(adjusted_peaks) <= max(stock_peaks)
