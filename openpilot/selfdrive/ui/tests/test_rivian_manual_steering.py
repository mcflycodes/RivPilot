"""Synthetic Rivian CAN through selfdrived, the comma four alert selector and its draw calls."""
import os
import signal
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from unittest.mock import patch

from openpilot.cereal import log, messaging
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.tests import test_rivian_admission

# The UI singleton chooses its scale at import time. Keep the caller's settings intact.
with patch.dict(os.environ):
  os.environ.setdefault("RAYLIB_BACKEND", "headless")
  os.environ.setdefault("SCALE", "1")

  from openpilot.selfdrive.ui.mici.onroad import alert_renderer as hud, hud_renderer
  from openpilot.selfdrive.ui.mici.onroad.augmented_road_view import AugmentedRoadView
  from openpilot.selfdrive.ui.sunnypilot.mici.onroad.hud_renderer import HudRendererSP
  from openpilot.selfdrive.ui.sunnypilot.ui_state import DeviceSP, OnroadBrightness
  from openpilot.selfdrive.ui.ui_state import UIStatus, ui_state
  from openpilot.system.ui.lib import application, text_measure


@contextmanager
def road_window():
  # init_window replaces draw_text_ex and (when scaled) begin_scissor_mode,
  # saving both originals on the module. Restore even a partially initialized window.
  with ExitStack() as stack:
    stack.enter_context(patch.dict(os.environ, RAYLIB_BACKEND="headless"))
    stack.enter_context(patch.dict(vars(hud.rl)))
    stack.enter_context(patch.object(text_measure, "_cache", {}))
    stack.enter_context(patch.object(hud_renderer, "_text_shadows", {}))
    for sig in (signal.SIGTERM, signal.SIGINT):
      stack.callback(signal.signal, sig, signal.getsignal(sig))
    app = hud.gui_app
    # Text shadows read back at least one physical pixel per logical pixel.
    # Keep the full backing buffer even when the scissor coordinates are scaled down.
    if app._scale < 1:
      stack.enter_context(patch.multiple(app, _scaled_width=app.width, _scaled_height=app.height))
    stack.callback(app.close)
    with patch.object(application, "atexit"):
      app.init_window("manual steering")
    yield


class TestManualSteering(OpenpilotTestCase):
  def engage(self, cruise=True, brake_pause=False):
    r = test_rivian_admission.TestRivianBrakePause() if brake_pause else test_rivian_admission.TestRivianControlLoop()
    r.setUp()
    r.engage(cruise)
    sm = r.controls.sm
    sm.updated["selfdriveState"] = True
    sm.recv_frame.update(carState=2, selfdriveState=2, selfdriveStateSP=2)
    self.enterContext(patch.multiple(ui_state, started=True, _started_frame=1, CP=r.t.CP, sm=sm,
                                    status=UIStatus(r.status), onroad_brightness=OnroadBrightness.SCREEN_OFF, onroad_brightness_timer=0))
    return r

  @parameterized.expand(["turn", "blinker", "fault"])
  def test_stopped_release_through_departure(self, cause):
    r = self.engage()
    t = r.t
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
    r = self.engage()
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

  @parameterized.expand([0, 20])
  def test_moving_fault_is_not_a_release(self, delay):
    r = self.engage()
    sm = r.controls.sm
    self.assertEqual(sm["selfdriveState"].alertSound, "engage")
    for _ in range(delay):
      r.cycle()
    if delay:
      self.assertEqual(sm["selfdriveState"].alertSound, "none")
    r.t.eac_status, r.t.eac_error_code = 2, 1
    r.cycle()
    self.assertGreater(sm["carState"].vEgoRaw, 0.)
    self.assertTrue(sm["carState"].steerFaultTemporary)
    self.assertEqual(r.status, "engaged")
    self.assertTrue(r.cc.longActive and not r.cc.latActive)
    ui_state.status = UIStatus(r.status)
    self.assertFalse(ui_state.rivian_manual_steering)
    if delay:
      ss = sm["selfdriveState"]
      self.assertEqual((ss.alertType, ss.alertSize, ss.alertSound), ("steerTempUnavailableSilent/warning", "small", "prompt"))
      self.assertEqual((ss.alertText1, ss.alertText2), ("Steering Assist Temporarily Unavailable", ""))
      alert = hud.onroad_alert()
      assert alert is not None
      self.assertEqual((alert.alert_type, alert.text1, alert.text2), (ss.alertType, ss.alertText1, ""))
      self.assertEqual(alert.size, log.SelfdriveState.AlertSize.small)
      self.assertEqual((alert.status, alert.visual_alert), (hud.AlertStatus.userPrompt, "steerRequired"))

  def test_stale_stopped_fault_keeps_warning(self):
    r = self.engage()
    r.t.speed, r.t.eac_status, r.t.eac_error_code = 0., 2, 1
    r.cycle()
    sm = r.controls.sm
    ui_state.status = UIStatus(r.status)
    self.assertTrue(ui_state.rivian_manual_steering)
    published = sm["selfdriveState"].to_dict()
    fault = hud.onroad_alert()
    assert fault is not None
    self.assertEqual(fault.alert_type, "steerTempUnavailableSilent/warning")
    self.assertEqual((fault.text1, fault.text2), ("Steering Assist Temporarily Unavailable", "Manual Steering Required"))
    self.assertEqual((fault.status, fault.visual_alert), (hud.AlertStatus.userPrompt, "steerRequired"))
    with patch.dict(sm.alive, selfdriveStateSP=False):
      self.assertFalse(ui_state.rivian_manual_steering)
      self.assertEqual(hud.onroad_alert(), replace(fault, text2=""))
      self.assertEqual(sm["selfdriveState"].to_dict(), published)
      # get_alert normally constructs a fresh object. Reuse one to catch in-place edits too.
      with patch.object(hud, "get_alert", return_value=fault):
        self.assertIsNot(hud.onroad_alert(), fault)
        self.assertEqual(fault.text2, "Manual Steering Required")

      critical = sm["selfdriveState"].as_builder()
      critical.alertStatus = "critical"
      with patch.dict(sm.data, selfdriveState=critical):
        self.assertEqual(hud.onroad_alert(), replace(fault, status=hud.AlertStatus.critical))
    self.assertEqual(hud.onroad_alert(), fault)

  @parameterized.expand(["brake_pause", "turn_pause", "steering_only"])
  def test_immediate_off_notice(self, cause):
    r = self.engage(cruise=cause != "steering_only", brake_pause=cause == "brake_pause")
    if cause == "brake_pause":
      r.t.brake, r.t.acc = True, False
      r.cycle()
      r.check_paused()
      self.assertIsNone(hud.onroad_alert())
    else:
      r.t.speed, r.t.angle = 0., 100.
      r.cycle()
      self.assertTrue(r.t.CC.turn_pause.paused)
      self.assertEqual(r.status, "lat_only" if cause == "steering_only" else "engaged")
    if cause != "steering_only":
      r.t.stalk = 1
    r.cycle()
    r.check_off()
    ui_state.status = UIStatus(r.status)
    self.assertFalse(ui_state.rivian_manual_steering)
    ss = r.controls.sm["selfdriveState"]
    self.assertEqual((ss.alertType, ss.alertSound), ("manualSteeringRequired/userDisable", "disengage"))
    off = hud.onroad_alert()
    assert off is not None
    self.assertEqual((off.text1, off.text2), ("RivPilot Off", "Cruise and Steering Off"))

  @parameterized.expand([0.75, 1.])
  def test_window_cleanup_on_init_error(self, scale):
    app, rl = hud.gui_app, hud.rl
    keys = ("draw_text_ex", "begin_scissor_mode", "_orig_draw_text_ex", "_orig_begin_scissor_mode")

    def bindings():
      return {key: vars(rl)[key] for key in keys if key in vars(rl)}

    before = bindings()
    patch_scissor = app._patch_scissor_mode

    def fail_after_patch():
      patch_scissor()
      self.assertIsNot(rl.draw_text_ex, before["draw_text_ex"])
      if scale != 1:
        self.assertIsNot(rl.begin_scissor_mode, before["begin_scissor_mode"])
      raise RuntimeError("window setup failed")

    with patch.multiple(app, _scale=scale, _patch_scissor_mode=fail_after_patch):
      with self.assertRaisesRegex(RuntimeError, "window setup failed"), road_window():
        self.fail("window setup should have failed")
    self.assertFalse(rl.is_window_ready())
    self.assertEqual(bindings(), before)

  def test_road_view(self):
    ui_services = ui_state.sm.services
    r = self.engage()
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
    sm = messaging.SubMaster(ui_services)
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
    self.enterContext(road_window())
    rl = hud.rl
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
