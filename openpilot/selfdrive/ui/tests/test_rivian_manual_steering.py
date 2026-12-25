"""Synthetic Rivian CAN through selfdrived, the comma four alert selector and its draw calls."""
import os
from unittest.mock import patch

from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.tests import test_rivian_admission

os.environ.setdefault("RAYLIB_BACKEND", "headless")

from openpilot.selfdrive.ui.mici.onroad import alert_renderer as hud
from openpilot.selfdrive.ui.sunnypilot.ui_state import DeviceSP, OnroadBrightness
from openpilot.selfdrive.ui.ui_state import UIStatus, ui_state


class TestManualSteering(OpenpilotTestCase):
  def setUp(self):
    self.loop = test_rivian_admission.TestRivianControlLoop()
    self.loop.setUp()
    self.loop.engage(True)
    sm = self.loop.controls.sm
    sm.updated["selfdriveState"] = True
    sm.recv_frame.update(carState=2, selfdriveState=2, selfdriveStateSP=2)
    self.enterContext(patch.multiple(ui_state, started=True, _started_frame=1, CP=self.loop.t.CP, sm=sm,
                                    status=UIStatus.ENGAGED, onroad_brightness=OnroadBrightness.SCREEN_OFF, onroad_brightness_timer=0))
    self.enterContext(patch.object(ui_state, "add_offroad_transition_callback"))
    self.enterContext(patch.object(ui_state, "onroad_brightness_handle_alerts"))
    self.enterContext(patch.object(hud.SpeedLimitAlertRenderer, "__init__", return_value=None))
    self.enterContext(patch.object(hud.AlertRenderer, "_load_icons"))
    self.enterContext(patch.object(hud, "UnifiedLabel"))
    self.renderer = hud.AlertRenderer()
    self.enterContext(patch.object(hud.gui_app, "font"))
    self.enterContext(patch.object(hud, "measure_text_cached", return_value=hud.rl.Vector2(406, 37)))
    self.enterContext(patch.object(hud.rl, "draw_rectangle"))
    self.draw = self.enterContext(patch.object(hud.rl, "draw_text_ex"))

  def notice(self, detail=""):
    ui_state.status = UIStatus(self.loop.status)
    self.assertIsInstance(self.renderer.will_render()[0], hud.ManualSteeringNotice)
    self.draw.reset_mock()
    self.assertTrue(self.renderer.render(hud.rl.Rectangle(72, 0, 464, 240)))
    calls = self.draw.call_args_list
    self.assertEqual([c.args[1] for c in calls], ["Manual Steering Required", "Cruise Active"] + ([detail] if detail else []))
    for c in calls:
      _, _, pos, size, _, tint = c.args
      self.assertTrue(72 <= pos.x <= 536 - 406 and 0 <= pos.y <= 100 - size)
      self.assertGreaterEqual(size, 20)
      self.assertEqual(tint.a, 255)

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
      self.assertIsNone(self.renderer.will_render()[0])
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
        self.notice(title if fault and frame <= duration else "")
    self.assertEqual(DeviceSP.set_onroad_brightness(ui_state, True, 6., 18., 30.), 18.)
    r.controls.sm["longitudinalPlan"].shouldStop = False
    for t.speed in (0., .3, 1., 5., 15.):
      r.cycle()
      self.assertTrue(r.cc.longActive and not r.cc.latActive)
      self.notice()
    t.stalk = 1
    r.cycle()
    r.check_off()
    ui_state.status = UIStatus(r.status)
    off = self.renderer.will_render()[0]
    assert off is not None
    self.assertEqual(off.text1, "RivPilot Off")
    t.stalk, t.acc = 0, False
    for _ in range(10):
      r.cycle()
    r.engage(True)
    ui_state.status = UIStatus(r.status)
    self.assertIsNone(self.renderer.will_render()[0])

  def test_priority_and_clear(self):
    r = self.loop
    r.t.speed, r.t.angle = 0., 100.
    r.cycle()
    r.cycle()
    self.notice()
    sm = r.controls.sm
    ss = sm["selfdriveState"].as_builder()
    with patch.dict(sm.data, selfdriveState=ss):
      ss.alertType, ss.alertStatus, ss.alertSize = "fcw/permanent", "critical", "full"
      ss.alertText1, ss.alertText2 = "BRAKE!", "Risk of Collision"
      urgent = self.renderer.will_render()[0]
      assert urgent is not None
      self.assertEqual((urgent.text1, urgent.text2, urgent.status), ("BRAKE!", "Risk of Collision", hud.AlertStatus.critical))
      with (patch.object(self.renderer, "_draw_background"), patch.object(hud.SpeedLimitAlertRenderer, "update"),
            patch.object(self.renderer, "_draw_text") as text):
        self.draw.reset_mock()
        self.renderer.render(hud.rl.Rectangle(72, 0, 464, 240))
        self.assertEqual(text.call_args.args[0], urgent)
        self.draw.assert_not_called()
      ss.alertType, ss.alertStatus, ss.alertSize = "e2eChime/permanent", "normal", "none"
      ss.alertText1 = "Car Ahead Moved"
      self.notice("Car Ahead Moved")
    for status in (UIStatus.ENGAGED, UIStatus.DISENGAGED, UIStatus.LAT_ONLY, UIStatus.OVERRIDE):
      ui_state.status = status
      self.assertIsNone(self.renderer.will_render()[0])
    ui_state.status = UIStatus.LONG_ONLY
    for service in ("carState", "selfdriveState", "selfdriveStateSP"):
      with patch.dict(sm.alive, {service: False}):
        self.assertIsNone(self.renderer.will_render()[0])
    with patch.object(ui_state, "started", False):
      self.assertIsNone(self.renderer.will_render()[0])
    cs = sm["carState"].as_builder()
    cs.cruiseState.enabled = False
    with patch.dict(sm.data, carState=cs):
      self.assertIsNone(self.renderer.will_render()[0])

  def test_moving_fault_is_not_a_release(self):
    r = self.loop
    r.t.eac_status, r.t.eac_error_code = 2, 1
    r.cycle()
    self.assertEqual(r.status, "engaged")
    self.assertFalse(r.cc.latActive)
    ui_state.status = UIStatus(r.status)
    self.assertNotIsInstance(self.renderer.will_render()[0], hud.ManualSteeringNotice)
