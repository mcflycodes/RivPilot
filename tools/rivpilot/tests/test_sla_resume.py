"""One-carState-frame ordering window for an otherwise unmarked selection change."""
from types import SimpleNamespace
import unittest

from .test_sla import DT_MDL, MPH, STEP, MessageRig, speed_limit_assist

Button = speed_limit_assist.ButtonType


class TestResumeOrdering(unittest.TestCase):
  def rig(self):
    r = MessageRig('setUp')
    r.setUp()
    self.addCleanup(r.doCleanups)
    r.sm['liveMapDataSP'].speedLimit = 65 * MPH
    r.drive(STEP, 65)
    r.freeze()
    r.drive(3., 65)
    r.sm.recv_frame = {'carState': 100}
    r.sm['carState'].buttonEvents = []
    return r

  def step(self, r, *, advance=True, buttons=()):
    if advance:
      r.sm.recv_frame['carState'] += 1
    r.sm['carState'].buttonEvents = [SimpleNamespace(type=b, pressed=False) for b in buttons]
    return r.drive(DT_MDL, 65)[1]

  def test_resume_one_carstate_frame_late_preserves_target(self):
    for accumulated in (False, True):
      r = self.rig()
      r.set_speed = 30.  # Restored selection arrives before any button indication.
      self.assertAlmostEqual(self.step(r), 74.75)
      self.assertIsNone(r.planner.fresh_limit.manual_since)
      self.assertEqual(r.planner.sla_shadow_sample["intent"], "none")
      for _ in range(3):  # Re-reading the same carState cannot spend the one-frame window.
        self.assertAlmostEqual(self.step(r, advance=False), 74.75)
      if accumulated:
        r.sm['selfdriveStateSP'] = SimpleNamespace(buttonsPressed=0, buttonsReleaseToggle=1 << int(Button.resumeCruise))
        target = self.step(r)
      else:
        target = self.step(r, buttons=(Button.resumeCruise,))
      self.assertAlmostEqual(target, 74.75)
      self.assertIsNone(r.planner.fresh_limit.manual_since)
      self.assertAlmostEqual(self.step(r), 74.75)
      r.doCleanups()

  def test_unmarked_change_without_resume_commits_on_next_carstate(self):
    r = self.rig()
    r.set_speed = 30.
    self.assertAlmostEqual(self.step(r), 74.75)
    action_time = r.now
    for _ in range(3):
      self.assertAlmostEqual(self.step(r, advance=False), 74.75)
    self.assertAlmostEqual(self.step(r), 30.)
    self.assertEqual(r.planner.fresh_limit.manual_since, action_time)
    self.assertEqual(r.planner.sla_shadow_sample["intent"], "selectionOverride")
    self.assertAlmostEqual(self.step(r, buttons=(Button.resumeCruise,)), 30.)  # Too late to undo a choice.

  def test_explicit_buttons_win_without_deferral(self):
    for buttons in ((Button.decelCruise,), (Button.resumeCruise, Button.decelCruise), (Button.accelCruise,), (Button.setCruise,)):
      r = self.rig()
      r.set_speed = 30.
      self.assertAlmostEqual(self.step(r, buttons=buttons), 30.)
      self.assertIsNotNone(r.planner.fresh_limit.manual_since)
      r.doCleanups()

  def test_pending_change_does_not_delay_forced_zero_or_a_speed_button(self):
    r = self.rig()
    r.set_speed = 30.
    self.assertAlmostEqual(self.step(r), 74.75)
    r.tick()
    self.assertEqual(r.planner.update_targets(r.sm, 65 * MPH, 0., 0.)[0], 0.)
    self.assertAlmostEqual(self.step(r, advance=False, buttons=(Button.decelCruise,)), 30.)

  def test_disengagement_discards_pending_change(self):
    r = self.rig()
    r.set_speed = 30.
    self.assertAlmostEqual(self.step(r), 74.75)
    r.drive(DT_MDL, 65, engaged=False)
    self.assertAlmostEqual(self.step(r), 65.)
    self.assertIsNone(r.planner.fresh_limit.manual_since)
    self.assertAlmostEqual(self.step(r), 65.)

  def test_stuck_lkas_bit_does_not_mask_delayed_resume(self):
    from opendbc.car import structs
    from openpilot.sunnypilot.selfdrive.selfdrived.button_state_tracker import ButtonStateTracker
    for accumulated in (False, True):
      r = self.rig()
      tracker = ButtonStateTracker()
      cs = structs.CarState()
      cs.buttonEvents = [structs.CarState.ButtonEvent(type=Button.lkas, pressed=True)]
      tracker.update(cs)  # Enhanced MADS emits this press without a release.
      cs.buttonEvents = []
      tracker.update(cs)
      state = SimpleNamespace()
      tracker.publish(state)
      r.sm['selfdriveStateSP'] = state
      self.assertEqual(state.buttonsPressed, 1 << int(Button.lkas))
      r.set_speed = 30.
      self.assertAlmostEqual(self.step(r), 74.75)
      self.assertIsNotNone(r.planner.fresh_limit.pending_selection)
      self.assertAlmostEqual(self.step(r, advance=False), 74.75)
      if accumulated:
        cs.buttonEvents = [structs.CarState.ButtonEvent(type=Button.resumeCruise, pressed=False)]
        tracker.update(cs)
        tracker.publish(state)
        target = self.step(r)
      else:
        target = self.step(r, buttons=(Button.resumeCruise,))
      self.assertAlmostEqual(target, 74.75)
      self.assertIsNone(r.planner.fresh_limit.manual_since)
      self.assertIsNone(r.planner.fresh_limit.pending_selection)
      self.assertEqual(state.buttonsPressed, 1 << int(Button.lkas))
      self.assertAlmostEqual(self.step(r), 74.75)
      r.doCleanups()

  def test_non_cruise_events_do_not_spend_resume_window(self):
    for button in (Button.lkas, Button.gapAdjustCruise):
      r = self.rig()
      r.set_speed = 30.
      self.assertAlmostEqual(self.step(r, buttons=(button,)), 74.75)
      self.assertAlmostEqual(self.step(r, advance=False, buttons=(button,)), 74.75)
      self.assertAlmostEqual(self.step(r, buttons=(Button.resumeCruise,)), 74.75)
      self.assertIsNone(r.planner.fresh_limit.manual_since)
      r.doCleanups()
