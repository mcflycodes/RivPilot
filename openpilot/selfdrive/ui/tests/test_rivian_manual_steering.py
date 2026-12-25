"""Synthetic Rivian CAN through selfdrived, the comma four alert selector and its draw calls."""
import os
import signal
from unittest.mock import patch

from openpilot.cereal import log, messaging
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.tests import test_rivian_admission

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.setdefault("SCALE", "1")

from openpilot.selfdrive.ui.mici.onroad import alert_renderer as hud
from openpilot.selfdrive.ui.mici.onroad.augmented_road_view import AugmentedRoadView
from openpilot.selfdrive.ui.sunnypilot.mici.onroad.hud_renderer import HudRendererSP
from openpilot.selfdrive.ui.sunnypilot.ui_state import DeviceSP, OnroadBrightness
from openpilot.selfdrive.ui.ui_state import UIStatus, ui_state


class TestManualSteering(OpenpilotTestCase):
  def setUp(self):
    self.ui_services = ui_state.sm.services
    self.loop = test_rivian_admission.TestRivianControlLoop()
    self.loop.setUp()
    self.loop.engage(True)
    sm = self.loop.controls.sm
    sm.updated["selfdriveState"] = True
    sm.recv_frame.update(carState=2, selfdriveState=2, selfdriveStateSP=2)
    self.enterContext(patch.multiple(ui_state, started=True, _started_frame=1, CP=self.loop.t.CP, sm=sm,
                                    status=UIStatus.ENGAGED, onroad_brightness=OnroadBrightness.SCREEN_OFF, onroad_brightness_timer=0))

  @parameterized.expand(["turn", "blinker", "fault"])
  def test_stopped_release_through_departure(self, cause):
    r, t = self.loop, self.loop.t
    r.controls.sm["longitudinalPlan"].shouldStop = True
    t.speed = 0.
    for _ in range(6):
      r.cycle()
    if cause == "turn":
      t.angle = 100.
      r.cycle()
      t.angle = 20.
    elif cause == "blinker":
      pause = r.controls.blinker_pause_lateral
      pause.enabled, pause.blinker_off_timer = True, .015
      r.cycle()
      self.assertFalse(r.cc.latActive)
      self.assertEqual(r.status, "engaged")
      self.assertIsNone(hud.onroad_alert())
    else:
      t.eac_status, t.eac_error_code = 2, 1

    fault = cause == "fault"
    title = "Steering Assist Temporarily Unavailable" if fault else "Automatic Lane Centering is OFF"
    duration = 180 if fault else 100
    for frame in range(duration + 2):
      r.cycle()
      t.eac_status, t.eac_error_code = 1, 0
      ss = r.controls.sm["selfdriveState"]
      self.assertEqual(r.status, "long_only")
      self.assertTrue(r.cc.longActive and not r.cc.latActive)
      if frame <= duration:  # AlertManager includes its end frame.
        self.assertEqual(ss.alertType, "steerTempUnavailableSilent/warning" if fault else "manualSteeringRequired/userDisable")
        self.assertEqual((ss.alertText1, ss.alertText2), (title, "Manual Steering Required"))
        self.assertEqual(ss.alertSound, "prompt" if fault else "disengage")
        self.assertEqual(ss.alertSize, "mid")
      else:
        self.assertEqual(ss.alertSize, "none")
        self.assertEqual(ss.alertSound, "none")
      if frame in (0, duration, duration + 1):
        self.assertTrue(ui_state.rivian_manual_steering)
        alert = hud.onroad_alert()
        if frame <= duration:
          assert alert is not None
          self.assertEqual((alert.text1, alert.text2), (title, "Manual Steering Required"))
        else:
          self.assertIsNone(alert)
    self.assertEqual(DeviceSP.set_onroad_brightness(ui_state, True, 6., 18., 30.), 0.)
    r.controls.sm["longitudinalPlan"].shouldStop = False
    for t.speed in (0., .3, 1., 5., 15.):
      r.cycle()
      self.assertTrue(r.cc.longActive and not r.cc.latActive)
      self.assertTrue(ui_state.rivian_manual_steering)
      self.assertIsNone(hud.onroad_alert())
    t.stalk = 1
    r.cycle()
    r.check_off()
    ui_state.status = UIStatus(r.status)
    self.assertFalse(ui_state.rivian_manual_steering)
    off = hud.onroad_alert()
    assert off is not None
    self.assertEqual(off.text1, "RivPilot Off")
    t.stalk, t.acc = 0, False
    for _ in range(10):
      r.cycle()
    r.engage(True)
    ui_state.status = UIStatus(r.status)
    self.assertIsNone(hud.onroad_alert())

  def test_stale_or_cancelled(self):
    r = self.loop
    r.t.speed, r.t.angle = 0., 100.
    r.cycle()
    r.cycle()
    sm = r.controls.sm
    self.assertIsNotNone(hud.onroad_alert())
    for service in ("carState", "selfdriveState", "selfdriveStateSP"):
      for checks in (sm.alive, sm.valid, sm.recv_frame):
        with patch.dict(checks, {service: False}):
          self.assertFalse(ui_state.rivian_manual_steering)
          self.assertIsNone(hud.onroad_alert())
    cs = sm["carState"].as_builder()
    cs.cruiseState.enabled = False
    with patch.dict(sm.data, carState=cs):
      self.assertFalse(ui_state.rivian_manual_steering)
      self.assertIsNone(hud.onroad_alert())

  def test_moving_fault_is_not_a_release(self):
    r = self.loop
    r.t.eac_status, r.t.eac_error_code = 2, 1
    r.cycle()
    self.assertEqual(r.status, "engaged")
    self.assertFalse(r.cc.latActive)
    ui_state.status = UIStatus(r.status)
    self.assertFalse(ui_state.rivian_manual_steering)

  def test_road_view(self):
    r = self.loop
    r.t.speed, r.t.angle = 0., 100.
    r.cycle()
    r.cycle()
    ss = r.controls.sm["selfdriveState"].as_builder()
    sp = r.controls.sm["selfdriveStateSP"].as_builder()
    cs = r.controls.sm["carState"].as_builder()
    cs.vCruiseCluster = 120
    ss.state = "overriding"
    events = [log.OnroadEvent.new_message(overrideLongitudinal=True)]
    self.assertEqual(r.ui.update_status(ss, sp, events), "override")

    # Use the UI subscriptions, including navigation and the camera limit.
    sm = messaging.SubMaster(self.ui_services)
    sm.data.update(selfdriveState=ss, selfdriveStateSP=sp, carState=cs, onroadEvents=events)
    plan = sm["longitudinalPlanSP"].as_builder()
    plan.speedLimit.resolver.speedLimitLastValid = True
    plan.speedLimit.resolver.speedLimitLast = 30.
    sm.data["longitudinalPlanSP"] = plan
    sm.frame = 2
    for service in ("carState", "selfdriveState", "selfdriveStateSP", "longitudinalPlanSP", "navInstruction"):
      sm.valid[service] = sm.alive[service] = sm.freq_ok[service] = sm.updated[service] = True
      sm.recv_frame[service] = sm.frame
    self.enterContext(patch.multiple(ui_state, sm=sm, navigation_enabled=True, nav_destination_set=True, is_metric=True,
                                    has_longitudinal_control=True, onroad_brightness_timer_param=5))
    self.enterContext(patch.object(ui_state, "add_offroad_transition_callback"))
    for sig in (signal.SIGTERM, signal.SIGINT):
      self.addCleanup(signal.signal, sig, signal.getsignal(sig))
    rl = hud.rl
    self.addCleanup(setattr, rl, "draw_text_ex", rl.draw_text_ex)
    hud.gui_app.init_window("manual steering")
    self.addCleanup(hud.gui_app.close)
    view = AugmentedRoadView()
    self.addCleanup(view.close)
    self.assertIsInstance(view._hud_renderer, HudRendererSP)
    draw = self.enterContext(patch.object(rl, "draw_text_ex", wraps=rl.draw_text_ex))

    def render(*, fresh_mads=True):
      ui_state.status = UIStatus(r.ui.update_status(ss, sp, events))
      sm.frame += 1
      sm.recv_frame["selfdriveState"] = sm.frame
      if fresh_mads:
        sm.recv_frame["selfdriveStateSP"] = sm.frame
      draw.reset_mock()
      rl.begin_drawing()
      try:
        rl.clear_background(rl.BLACK)
        view.render(rl.Rectangle(0, 0, 536, 240))
      finally:
        rl.end_drawing()
      return {call.args[1]: call.args for call in draw.call_args_list}

    # During override the published alert still owns the viewport.
    calls = render()
    self.assertTrue("manual steering required" in " ".join(calls))
    self.assertEqual(DeviceSP.set_onroad_brightness(ui_state, True, 6., 18., 30.), 18.)
    alert = view._alert_renderer.will_render()[0]
    assert alert is not None
    self.assertEqual(alert.text2, "Manual Steering Required")
    self.assertEqual(view._content_rect.width, 464)
    sp.mads.enabled = True
    self.assertNotIn("MANUAL", render())
    self.assertIsNone(view._alert_renderer.will_render()[0])

    # A new cruise message paired with the previous MADS sample cannot flash the caption.
    ss.alertType, ss.alertSize, ss.alertText1, ss.alertText2 = "", "none", "", ""
    sp.mads.enabled = False
    self.assertNotIn("MANUAL", render(fresh_mads=False))
    self.assertNotIn("MANUAL", render(fresh_mads=False))
    ui_state.onroad_brightness_timer = 1
    for nav, width, column in ((True, 275, 92), (False, 464, 72)):
      ui_state.nav_destination_set = nav
      ss.personality = "aggressive" if nav else "relaxed"
      render()
      calls = render()
      self.assertIsNone(view._alert_renderer.will_render()[0])
      self.assertEqual(view._content_rect.width, width)
      self.assertEqual(view._confidence_ball._hidden, nav)
      self.assertTrue({"120", "MAX", "LIMIT", "108", str(ss.personality), "MANUAL"} <= calls.keys())
      self.assertNotIn("cruise active", " ".join(calls).lower())
      self.assertEqual(calls["MAX"][3], 19 if nav else 24)
      font, text, pos, size, spacing, _ = calls["MANUAL"]
      bounds = hud.measure_text_cached(font, text, size, spacing)
      self.assertTrue(4 <= pos.x and pos.x + bounds.x + 4 <= column)
      self.assertTrue(216 <= pos.y and pos.y + bounds.y <= 240)
      self.assertEqual(ui_state.onroad_brightness_timer, 0)
      self.assertEqual(DeviceSP.set_onroad_brightness(ui_state, True, 6., 18., 30.), 0.)
      ss.alertType, ss.alertText1 = "e2eChime/permanent", "Car Ahead Moved"
      calls = render()
      self.assertTrue("MANUAL" in calls)
      self.assertTrue(any("Moved" in line for line in calls))
      ss.alertType, ss.alertText1 = "", ""

    ss.state = "enabled"
    self.assertTrue("MANUAL" in render())
    ss.enabled = False
    self.assertNotIn("MANUAL", render())
    ss.enabled = True
    self.assertNotIn("MANUAL", render())
    self.assertTrue("MANUAL" in render())
    sp.mads.enabled = True
    self.assertNotIn("MANUAL", render())
    sp.mads.enabled = False
    ss.alertType, ss.alertStatus, ss.alertSize = "fcw/permanent", "critical", "full"
    ss.alertText1, ss.alertText2 = "BRAKE!", "Risk of Collision"
    render()
    calls = render()
    self.assertNotIn("MANUAL", calls)
    self.assertTrue("brake!" in calls)
    urgent = view._alert_renderer.will_render()[0]
    assert urgent is not None
    self.assertEqual((urgent.text1, urgent.text2, urgent.status), ("BRAKE!", "Risk of Collision", hud.AlertStatus.critical))
