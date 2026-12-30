import math
import random
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from opendbc.can.packer import CANPacker
from openpilot.cereal import custom, messaging
from openpilot.common.test import OpenpilotTestCase
from openpilot.common.constants import CV
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.lib.rivian_speed import CameraLimit, LARGE_DROP, RivianSpeed


class TestRivianSpeed(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.now = 10.
    self.clock_offset = 0.
    self.count = 0
    self.packer = CANPacker("rivian_primary_actuator")
    self.cp = SimpleNamespace(brand="rivian", pcmCruise=False, openpilotLongitudinalControl=True, longitudinalActuatorDelay=0.3)
    self.params: dict = {"SpeedLimitMode": 3, "SpeedLimitOffsetType": 2, "SpeedLimitValueOffset": 15, "RivPilotPersonalitySpeedOffset": True}
    self.speed = self.create()
    self.camera = self.speed.camera

  def create(self):
    params = SimpleNamespace(get=lambda key, **kwargs: self.params.get(key), put=self.params.__setitem__)
    with patch.object(messaging, "sub_sock"):
      return RivianSpeed.create(self.cp, params)

  def feed(self, speed, n=23, units=1, bus=1, corrupt=False, status=0, age=0., valid=True, ego=20.):
    for _ in range(n):
      self.now += .1
      event = messaging.new_message("can", 2)
      event.valid = valid
      event.logMonoTime = round((self.now + self.clock_offset - age - .001) * 1e9)
      values = {"ACM_tsrSpdDisClsMain": speed, "ACM_tsrCmd_Counter": self.count, "ACM_tsrStatus": status}
      self.count = (self.count + 1) % 15
      for frame, (name, signals) in zip(event.can, [("Cluster", {"Cluster_Unit": units}), ("ACM_tsrCmd", values)], strict=True):
        address, data, src = self.packer.make_can_msg(name, bus, signals)
        if corrupt and name == "ACM_tsrCmd":
          data = bytes([data[0] ^ 1]) + data[1:]
        frame.address, frame.dat, frame.src = address, data, src
      events = [event]
      if age:
        newest = messaging.new_message("can", 0)
        newest.valid = True
        newest.logMonoTime = round((self.now + self.clock_offset) * 1e9)
        events.append(newest)
      self.camera.update(events, self.now, ego)

  def test_first_sign_hold_and_reset(self):
    self.feed(40, 19)
    self.assertEqual(self.speed.cap(30., "standard"), 30.)
    self.feed(40, 5)
    self.assertAlmostEqual(self.camera.limit, 40 * CV.MPH_TO_MS)
    self.assertTrue(self.camera.live)
    self.feed(0)
    self.camera.update([], self.now + 500, 0.)
    self.assertFalse(self.camera.live)
    self.assertAlmostEqual(self.camera.limit, 40 * CV.MPH_TO_MS)
    self.assertEqual(self.create().camera.limit, 0.)

  def test_plausibility(self):
    for units, low, high in [(1, 13, 85), (0, 20, 140)]:
      self.camera = CameraLimit()
      for bad in (1, low - 1, high + 1, 253, 254, 255):
        self.feed(bad, units=units)
        self.assertEqual(self.camera.limit, 0.)
      for raw in (low, high):
        self.feed(raw, units=units)
        self.assertAlmostEqual(self.camera.limit, raw * (CV.MPH_TO_MS if units else CV.KPH_TO_MS))

  def test_highway_drop_retracted(self):
    self.feed(70)
    self.feed(55, 50, ego=30.)
    self.assertAlmostEqual(self.camera.limit, 70 * CV.MPH_TO_MS)
    self.assertFalse(self.camera.live)
    self.feed(70, 10, ego=30.)
    self.assertAlmostEqual(self.camera.limit, 70 * CV.MPH_TO_MS)
    self.assertFalse(self.camera.live)
    self.feed(70, 15, ego=30.)
    self.assertTrue(self.camera.live)

  def test_highway_drop_deadline(self):
    for units, high, low, scale in [(1, 70, 60, CV.MPH_TO_MS), (0, 110, 95, CV.KPH_TO_MS)]:
      for following in (low, 0, None):
        self.camera = CameraLimit()
        self.feed(high, units=units)
        self.feed(low, 24, units=units, ego=30.)
        self.assertAlmostEqual(self.camera.limit, high * scale)
        if following is None:
          self.camera.update([], self.now + 3.5, 30.)
        else:
          self.feed(following, 34, units=units, ego=30.)
        self.assertAlmostEqual(self.camera.limit, low * scale)
        self.assertEqual(self.camera.live, following == low)

  def test_highway_drop_exceptions(self):
    for low, start, end in [(61, 30., 30.), (60, 24., 24.), (45, 30., 29.8)]:
      self.camera = CameraLimit()
      self.feed(70)
      self.feed(low, 1, ego=start)
      self.feed(low, 22, ego=end)
      self.assertAlmostEqual(self.camera.limit, low * CV.MPH_TO_MS)
    self.feed(15, 80, ego=30.)
    self.assertIsNotNone(self.camera.pending)

  def test_highway_drop_brief_return_cannot_veto(self):
    self.feed(70)
    self.feed(55, 55, ego=30.)
    self.feed(70, 2, ego=30.)
    self.feed(0, 5, ego=30.)
    self.assertAlmostEqual(self.camera.limit, 55 * CV.MPH_TO_MS)
    self.assertFalse(self.camera.live)

  def test_highway_drop_second_sign(self):
    self.feed(75)
    self.feed(60, ego=30.)
    self.feed(45, ego=30.)
    self.assertAlmostEqual(self.camera.limit, 45 * CV.MPH_TO_MS)
    self.feed(45, ego=30.)
    self.assertAlmostEqual(self.camera.limit, 45 * CV.MPH_TO_MS)

  def test_large_drop(self):
    self.feed(80)
    self.feed(50, 100)
    self.feed(0, 10)
    self.feed(50)
    self.assertAlmostEqual(self.camera.limit, 80 * CV.MPH_TO_MS)
    self.feed(0)
    self.feed(50)
    self.assertAlmostEqual(self.camera.limit, 50 * CV.MPH_TO_MS)
    self.feed(21)
    self.assertAlmostEqual(self.camera.limit, 21 * CV.MPH_TO_MS)

  def test_metric_drop_boundary(self):
    threshold = math.ceil(LARGE_DROP * CV.MS_TO_KPH)
    self.assertEqual(threshold, 49)
    self.feed(130, units=0)
    self.feed(130 - threshold, units=0)
    self.assertAlmostEqual(self.camera.limit, 130 * CV.KPH_TO_MS)
    self.feed(131 - threshold, units=0)
    self.assertAlmostEqual(self.camera.limit, (131 - threshold) * CV.KPH_TO_MS)

  def test_transport_keeps_confirmation_without_separating(self):
    self.feed(65)
    self.feed(30)
    for separated in (False, True):
      if separated:
        self.feed(0)
      self.count = (self.count + 1) % 15
      self.feed(30, 1)
      self.feed(30, 1, age=1.)
      self.now += .3
      distance = self.camera.distance
      self.camera.update([], self.now, 20.)
      self.assertAlmostEqual(self.camera.distance, distance + 6.)
      self.assertEqual(self.camera.separated, separated)
      self.feed(30)
      self.assertAlmostEqual(self.camera.limit, (30 if separated else 65) * CV.MPH_TO_MS)

  def test_bad_sign_cancels_confirmation(self):
    for bad in ({"corrupt": True}, {"status": 1}, {"units": 0}):
      self.camera = CameraLimit()
      self.feed(65)
      self.feed(30)
      self.feed(0)
      self.feed(30, 1, **bad)
      self.assertIsNone(self.camera.pending)
      self.assertFalse(self.camera.separated)
      self.assertEqual(self.camera.distance, 0.)
      self.feed(30)
      self.assertAlmostEqual(self.camera.limit, 65 * CV.MPH_TO_MS)
      self.feed(65)
      self.feed(30)
      self.assertAlmostEqual(self.camera.limit, 65 * CV.MPH_TO_MS)

  def test_two_lower_signs(self):
    for blank in (0, 23):
      self.camera = CameraLimit()
      self.feed(75)
      self.feed(35, 23 if blank else 85)
      self.assertAlmostEqual(self.camera.limit, 75 * CV.MPH_TO_MS)
      self.feed(0, blank)
      self.feed(30)
      self.assertAlmostEqual(self.camera.limit, 30 * CV.MPH_TO_MS)

  def test_one_sign_read_two_ways(self):
    for frames in (22, 42):
      self.camera = CameraLimit()
      self.feed(75)
      self.feed(35, frames, ego=33.)
      self.feed(30, 22, ego=33.)
      self.assertAlmostEqual(self.camera.limit, 75 * CV.MPH_TO_MS)
      # Continuing to display the same second reading is not another sign.
      self.feed(30, 100, ego=33.)
      self.assertAlmostEqual(self.camera.limit, 75 * CV.MPH_TO_MS)

  def test_direct_change_requires_stability_and_travel(self):
    self.feed(75)
    self.feed(35, 100, ego=0.)
    for _ in range(4):
      self.feed(30, 18, ego=0.)
      self.feed(35, 23, ego=0.)
    self.feed(30, 40, ego=0.)
    self.assertAlmostEqual(self.camera.limit, 75 * CV.MPH_TO_MS)

  def test_same_sign_long_window(self):
    self.feed(75)
    self.feed(35)
    self.feed(0, 5900, ego=20.)
    self.feed(35)
    self.assertAlmostEqual(self.camera.limit, 35 * CV.MPH_TO_MS)

  def test_same_sign_expires(self):
    self.feed(75)
    self.feed(35)
    self.feed(0, 6010, ego=0.)
    self.feed(35)
    self.assertAlmostEqual(self.camera.limit, 75 * CV.MPH_TO_MS)

  def test_first_stamp_far_future(self):
    self.clock_offset = 10000.
    self.feed(80, 1)
    self.clock_offset = 0.
    self.feed(50, 26)
    self.assertTrue(self.camera.live)
    self.assertAlmostEqual(self.camera.limit, 50 * CV.MPH_TO_MS)

  def test_backward_clock_epoch(self):
    self.clock_offset = 3600.
    self.feed(60)
    self.clock_offset = 0.
    self.feed(50, 1)
    self.assertGreater(self.camera.last_can, 3600.)
    self.feed(50, 10)
    self.assertFalse(self.camera.live)
    self.feed(50, 16)
    self.assertTrue(self.camera.live)
    self.assertAlmostEqual(self.camera.limit, 50 * CV.MPH_TO_MS)

  def test_one_future_stamp_recovers(self):
    self.feed(60)
    self.clock_offset = 10000.
    self.feed(80, 1)
    self.clock_offset = 0.
    self.feed(50, 10)
    self.assertFalse(self.camera.live)
    self.feed(50, 16)
    self.assertTrue(self.camera.live)
    self.assertAlmostEqual(self.camera.limit, 50 * CV.MPH_TO_MS)

  def test_can_clock_offset_and_silence(self):
    self.feed(75)
    self.clock_offset = 3600.
    self.feed(60)
    self.assertAlmostEqual(self.camera.limit, 60 * CV.MPH_TO_MS)
    self.feed(80, age=1.)
    self.assertAlmostEqual(self.camera.limit, 60 * CV.MPH_TO_MS)
    self.feed(60)
    self.assertTrue(self.camera.live)
    for _ in range(25):
      self.now += .1
      self.camera.update([], self.now, 20.)
    self.assertFalse(self.camera.live)
    self.assertAlmostEqual(self.camera.limit, 60 * CV.MPH_TO_MS)
    self.feed(30)
    self.assertAlmostEqual(self.camera.limit, 60 * CV.MPH_TO_MS)
    self.feed(0)
    self.feed(25)
    self.assertAlmostEqual(self.camera.limit, 25 * CV.MPH_TO_MS)

  def test_expired_blank(self):
    self.feed(75)
    self.feed(35)
    self.feed(0, 1810, ego=0.)
    self.feed(30)
    self.assertAlmostEqual(self.camera.limit, 75 * CV.MPH_TO_MS)

  def test_startup_backlog_and_fault_counts(self):
    with patch.object(messaging, "drain_sock_raw") as discard, patch.object(messaging, "drain_sock", return_value=[]) as drain, \
         patch("openpilot.selfdrive.controls.lib.rivian_speed.cloudlog.warning") as log, patch("time.monotonic", return_value=20.) as clock:
      self.speed.update(10.)
      discard.assert_called_once_with(self.speed.sock)
      drain.assert_not_called()
      self.camera._fault("counter")
      self.speed.update(10.)
      self.camera._fault("counter")
      self.camera._fault("counter")
      self.speed.update(10.)
      log.assert_called_once()
      clock.return_value = 81.
      self.speed.update(10.)
      assert "'counter': 2" in log.call_args.args[0]
      self.assertEqual(log.call_count, 2)

  def test_exception_retains_accepted_limit(self):
    self.feed(40)
    self.speed.first_update = False
    def raise_after_change(*args):
      self.camera.limit = 30.
      raise RuntimeError
    with patch.object(messaging, "drain_sock", return_value=[]), patch("time.monotonic", return_value=self.now), \
         patch("openpilot.selfdrive.controls.lib.rivian_speed.cloudlog.exception") as log:
      with patch.object(self.camera, "update", side_effect=raise_after_change):
        self.speed.update(10.)
        self.assertFalse(self.camera.live)
        self.assertAlmostEqual(self.speed.cap(35., "relaxed"), 40 * CV.MPH_TO_MS)
      log.assert_called_once()

  def test_distance(self):
    self.feed(65)
    self.feed(35)
    self.feed(0, 800, ego=40.)
    self.feed(30)
    self.assertAlmostEqual(self.camera.limit, 65 * CV.MPH_TO_MS)

  def test_faults_never_raise(self):
    rng = random.Random(728)
    self.feed(25)
    for _ in range(100):
      fault = rng.choice([{"age": 1.}, {"valid": False}, {"corrupt": True}, {"status": 1}, {"bus": 0}])
      self.feed(rng.randrange(26, 86), **fault)
      self.assertAlmostEqual(self.camera.limit, 25 * CV.MPH_TO_MS)

  def test_flicker(self):
    self.feed(35)
    for _ in range(4):
      self.feed(55, 15)
      self.feed(65, 10)
    self.assertAlmostEqual(self.camera.limit, 35 * CV.MPH_TO_MS)

  def test_profiles_and_fixed_percentage(self):
    self.feed(50)
    for profile, pct in (("aggressive", 15), ("standard", 8), ("relaxed", 0), ("unknown", 0)):
      expected = 50 * CV.MPH_TO_MS * (1 + pct / 100)
      self.assertAlmostEqual(self.speed.cap(40., profile), expected)
    self.params.update(RivPilotSpeedRelaxed=30, RivPilotSpeedStandard=5, RivPilotSpeedAggressive=31)
    speed = self.create()
    speed.camera.limit = 20.
    state = messaging.new_message("selfdriveState").selfdriveState
    for profile, pct in (("aggressive", 15), ("standard", 5), ("relaxed", 30)):
      state.personality = profile
      self.assertAlmostEqual(speed.cap(40., state.personality), 20 * (1 + pct / 100))
      self.assertEqual(speed.cap(19., profile), 19.)
    self.params.update(RivPilotPersonalitySpeedOffset=False, SpeedLimitValueOffset=12)
    speed = self.create()
    speed.camera = self.camera
    self.assertAlmostEqual(speed.cap(40., "relaxed"), 56 * CV.MPH_TO_MS)
    self.params.update(SpeedLimitOffsetType=1)
    speed = self.create()
    speed.camera = self.camera
    self.assertEqual(speed.cap(40., "aggressive"), self.camera.limit)

  def test_information_and_stock(self):
    for mode, longitudinal in ((1, True), (2, True), (3, False)):
      self.cp.openpilotLongitudinalControl = longitudinal
      self.params.update(SpeedLimitMode=mode)
      speed = self.create()
      speed.camera.limit = 10.
      self.assertEqual(speed.cap(35., "standard"), 35.)

  def test_bad_offset(self):
    for value in (None, "bad", [], True, math.nan):
      self.params.update(RivPilotPersonalitySpeedOffset=False, SpeedLimitValueOffset=value)
      speed = self.create()
      speed.camera.limit = 10.
      self.assertAlmostEqual(speed.cap(35., "standard"), 11.5)

  def test_hud_state_and_restart(self):
    planner = LongitudinalPlanner(self.cp, custom.CarParamsSP.new_message())
    planner.camera_speed = self.speed
    pm = MagicMock()
    for value, live in ((55, True), (0, False)):
      self.feed(value)
      planner.publish_longitudinal_plan_sp(MagicMock(all_checks=lambda **kwargs: True), pm)
      plan = pm.send.call_args.args[1].longitudinalPlanSP
      self.assertFalse(plan.speedLimit.assist.enabled)
      self.assertEqual(plan.speedLimit.resolver.speedLimitValid, live)
      self.assertAlmostEqual(plan.speedLimit.resolver.speedLimitLast, 55 * CV.MPH_TO_MS, places=5)
    # Losing the display subscriber cannot erase or change a held ceiling.
    pm.send.side_effect = OSError
    with self.assertRaises(OSError):
      planner.publish_longitudinal_plan_sp(MagicMock(all_checks=lambda **kwargs: True), pm)
    self.assertAlmostEqual(self.speed.cap(35., "relaxed"), 55 * CV.MPH_TO_MS)
    pm.send.side_effect = None
    planner.camera_speed = self.create()
    planner.publish_longitudinal_plan_sp(MagicMock(all_checks=lambda **kwargs: True), pm)
    self.assertFalse(pm.send.call_args.args[1].longitudinalPlanSP.speedLimit.resolver.speedLimitLastValid)

  def test_defaults(self):
    for invalid in (None, 4, -1, "3", [], True, 3.0):
      self.params = {"SpeedLimitMode": invalid}
      speed = self.create()
      self.assertFalse(speed.assist)
      self.assertIsNone(speed.offset)

  def test_planner_invariants_and_bypass(self):
    from openpilot.common.params import Params
    from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
    params = Params()
    for key in ("RivPilotFollowRelaxed", "RivPilotFollowStandard", "RivPilotFollowAggressive"):
      params.put(key, 0, block=True)
    for key in ("SmartCruiseControlVision", "SmartCruiseControlMap"):
      params.put_bool(key, True, block=True)
    params.put("SpeedLimitMode", 3, block=True)
    params.put("SpeedLimitPolicy", 3, block=True)
    rng = random.Random(45)
    sm = {k: getattr(messaging.new_message(k), k) for k in ("carState", "selfdriveState", "controlsState", "radarState",
                                                            "modelV2", "vehicleParameters", "carControl")}
    sm["controlsState"].longControlState = "pid"
    sm["carState"].vEgo = 30.
    sm["modelV2"].init("leadsV3", 2)
    sm["modelV2"].action.desiredAcceleration = 1.
    bypass, limited = (LongitudinalPlanner(self.cp, custom.CarParamsSP.new_message(), init_v=30.) for _ in range(2))
    bypass.camera_speed = self.create()
    limited.camera_speed = self.speed
    # Compare against sunnypilot with StopHold active and optional speed targets off.
    params.put("SpeedLimitMode", 0, block=True)
    for key in ("SmartCruiseControlVision", "SmartCruiseControlMap"):
      params.put_bool(key, False, block=True)
    reference_cp = SimpleNamespace(**vars(self.cp))
    reference_cp.brand = "toyota"
    stock = LongitudinalPlanner(reference_cp, custom.CarParamsSP.new_message(), init_v=30.)
    for key in ("carStateSP", "liveMapDataSP", "gpsLocation"):
      sm[key] = getattr(messaging.new_message(key), key)
    for i in range(100):
      sm["carState"].vCruise = rng.uniform(10., 200.)
      sm["modelV2"].action.shouldStop = i % 10 == 0
      stock.update(sm)
      bypass.update(sm)
      self.assertIsInstance(bypass.curve_speed, CurveSpeed)
      self.assertEqual(stock.output_a_target, bypass.output_a_target)
      self.assertEqual(stock.output_should_stop, bypass.output_should_stop)
      self.assertEqual(stock.a_cruise, bypass.a_cruise)
      np.testing.assert_array_equal(stock.v_desired_trajectory, bypass.v_desired_trajectory)
      np.testing.assert_array_equal(stock.j_desired_trajectory, bypass.j_desired_trajectory)
      np.testing.assert_array_equal(stock.a_desired_trajectory, bypass.a_desired_trajectory)
      self.camera.limit = rng.uniform(5.5, 36.)
      with patch.object(self.speed, "cap", wraps=self.speed.cap) as cap:
        limited.update(sm)
        cap.assert_called_once()
        cruise, profile = cap.call_args.args
        self.assertEqual(limited.output_v_target, self.speed.cap(cruise, profile))
        self.assertLessEqual(limited.output_v_target, min(sm["carState"].vCruise, 145.) * CV.KPH_TO_MS)
        self.assertGreaterEqual(limited.a_cruise, -0.5)

  def test_plannerd(self):
    from openpilot.common.params import Params
    from openpilot.selfdrive.controls import plannerd
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.helpers import set_speed_limit_assist_availability
    params = Params()
    sp = custom.CarParamsSP.new_message()
    params.put("SpeedLimitMode", 3, block=True)
    self.assertFalse(set_speed_limit_assist_availability(self.cp, sp, params))
    self.assertEqual(params.get("SpeedLimitMode"), 3)
    sm = MagicMock(frame=1, logMonoTime={"modelV2": 0}, updated={"modelV2": True})
    sm.all_checks.return_value = True
    sm.update.side_effect = [None, StopIteration]
    messages = {k: getattr(messaging.new_message(k), k) for k in ("carState", "selfdriveState", "controlsState", "radarState",
                                                                  "modelV2", "vehicleParameters", "carControl")}
    messages["modelV2"].init("leadsV3", 2)
    messages["carState"].vCruise = 120.
    sm.__getitem__.side_effect = messages.__getitem__
    self.feed(50)
    with patch.object(plannerd, "config_realtime_process"), patch.object(plannerd, "Params", return_value=MagicMock()), \
         patch.object(messaging, "log_from_bytes", side_effect=[self.cp, sp]), patch.object(messaging, "PubMaster") as pm, \
         patch.object(messaging, "SubMaster", return_value=sm) as sub, patch.object(RivianSpeed, "create", return_value=self.speed), \
         patch.object(self.speed, "update") as update, self.assertRaises(StopIteration):
      plannerd.main()
    update.assert_called_once()
    self.assertNotIn("liveMapDataSP", sub.call_args.args[0])
    plans = {service: getattr(msg, service) for service, msg in (call.args for call in pm.return_value.send.call_args_list)}
    self.assertAlmostEqual(plans["longitudinalPlanSP"].vTarget, self.speed.cap(120 * CV.KPH_TO_MS, messages["selfdriveState"].personality), places=5)
    assert "longitudinalPlan" in plans

  def test_generic_assist_cannot_change_selection(self):
    from openpilot.sunnypilot.selfdrive.car.cruise_ext import VCruiseHelperSP
    plan = custom.LongitudinalPlanSP.new_message()
    plan.speedLimit.assist.state = "active"
    plan.speedLimit.resolver.speedLimitLastValid = True
    plan.speedLimit.resolver.speedLimitFinalLast = 30.
    for brand, expected in (("rivian", 70.), ("toyota", 108.)):
      self.cp.brand = brand
      helper = VCruiseHelperSP(self.cp, custom.CarParamsSP.new_message())
      helper.v_cruise_kph = helper.v_cruise_cluster_kph = 70
      helper.update_speed_limit_assist(True, plan)
      helper.update_speed_limit_assist_v_cruise_non_pcm()
      self.assertEqual(helper.v_cruise_kph, expected)

  def test_other_brand(self):
    self.cp.brand = "toyota"
    self.assertIsNone(self.create())
    planner = LongitudinalPlanner(self.cp, custom.CarParamsSP.new_message())
    self.assertFalse(planner.rivian)
    self.assertIsNotNone(planner.scc)
    self.assertIsNotNone(planner.resolver)
    self.assertIsNotNone(planner.sla)

  def test_cap_release_matches_normal_cruise(self):
    sm = {k: getattr(messaging.new_message(k), k) for k in ("carState", "selfdriveState", "controlsState", "radarState",
                                                            "modelV2", "vehicleParameters", "carControl")}
    sm["controlsState"].longControlState = "pid"
    sm["carState"].vEgo = 30.
    sm["modelV2"].init("leadsV3", 2)
    sm["selfdriveState"].personality = "relaxed"
    normal, capped = (LongitudinalPlanner(self.cp, custom.CarParamsSP.new_message(), init_v=30.) for _ in range(2))
    capped.camera_speed = self.speed
    self.feed(90, units=0)
    for i in range(100):
      if i == 30:
        self.feed(120, units=0)
      sm["modelV2"].action.desiredAcceleration = 1. if i < 80 else -.2
      sm["carState"].vCruise = 90. if i < 30 else 120.
      normal.update(sm)
      sm["carState"].vCruise = 120.
      capped.update(sm)
      self.assertEqual(normal.a_cruise, capped.a_cruise)
      self.assertEqual(normal.output_a_target, capped.output_a_target)
      if i == 60:
        self.assertGreater(capped.output_a_target, 0.)
    self.assertLess(capped.output_a_target, 0.)

  def test_cruise_ramp(self):
    from openpilot.selfdrive.controls.lib.longitudinal_planner import get_cruise_accel
    self.feed(25)
    accel = 0.
    for _ in range(60):
      previous = accel
      accel = get_cruise_accel(self.speed.cap(35., "relaxed"), 30., previous, previous, .05)
      self.assertGreaterEqual(accel, -.5)
      self.assertLessEqual(previous - accel, .04)
    self.assertEqual(accel, -.5)
