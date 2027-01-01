"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from itertools import product

from opendbc.car import structs
from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.common.parameterized import parameterized
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper, LaneChangeState, LaneChangeDirection
from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeController, AutoLaneChangeMode, \
  AUTO_LANE_CHANGE_TIMER, ONE_SECOND_DELAY, EDGE_DELAY
from openpilot.common.test import OpenpilotTestCase

AUTO_LANE_CHANGE_TIMER_COMBOS = [
  (AutoLaneChangeMode.NUDGELESS, AUTO_LANE_CHANGE_TIMER[AutoLaneChangeMode.NUDGELESS]),
  (AutoLaneChangeMode.HALF_SECOND, AUTO_LANE_CHANGE_TIMER[AutoLaneChangeMode.HALF_SECOND]),
  (AutoLaneChangeMode.ONE_SECOND, AUTO_LANE_CHANGE_TIMER[AutoLaneChangeMode.ONE_SECOND]),
  (AutoLaneChangeMode.TWO_SECONDS, AUTO_LANE_CHANGE_TIMER[AutoLaneChangeMode.TWO_SECONDS]),
  (AutoLaneChangeMode.THREE_SECONDS, AUTO_LANE_CHANGE_TIMER[AutoLaneChangeMode.THREE_SECONDS])
]


class TestAutoLaneChangeController(OpenpilotTestCase):
  def setup_method(self):
    self.DH = DesireHelper()
    self.alc = AutoLaneChangeController(self.DH)

  def _reset_states(self):
    self.alc.lane_change_bsm_delay = False
    self.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGE
    self.lane_change_wait_timer = 0.0
    self.prev_brake_pressed = False
    self.prev_lane_change = False

  def test_reset(self):
    """Test that reset correctly sets timers back to default."""
    # Set some non-default values
    self.alc.lane_change_wait_timer = 2.0
    self.alc.prev_brake_pressed = True

    # Set the DesireHelper to trigger a reset
    self.DH.lane_change_state = LaneChangeState.off
    self.DH.lane_change_direction = LaneChangeDirection.none

    # Call reset
    self.alc.reset()

    # Check values were reset
    assert self.alc.lane_change_wait_timer == 0.0
    assert not self.alc.prev_brake_pressed

  @parameterized.expand([(AutoLaneChangeMode.OFF, ), (AutoLaneChangeMode.NUDGE, )])

  def test_off_and_nudge_mode(self, timer_state):
    """Test the default OFF and NUDGE mode behavior."""
    self._reset_states()
    # Setup mode
    self.alc.lane_change_bsm_delay = False  # BSM delay off
    self.alc.lane_change_set_timer = timer_state

    # Update controller
    num_updates = int(5.0 / DT_MDL)
    for _ in range(num_updates):  # Run for 5 seconds
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # Mode should not allow lane change immediately
    assert not self.alc.auto_lane_change_allowed

  def test_nudgeless_mode(self):
    """Test the NUDGELESS mode behavior."""
    self._reset_states()
    # Setup NUDGELESS mode
    self.alc.lane_change_bsm_delay = False  # BSM delay off
    self.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGELESS

    # Update controller once to read params
    self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # Update multiple times to exceed the timer threshold
    for _ in range(1):  # Should exceed 0.1s with multiple DT_MDL updates
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # Now lane change should be allowed
    assert self.alc.lane_change_wait_timer > self.alc.lane_change_delay
    assert self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_timers(self, timer_state, timer_delay):
    self._reset_states()
    self.alc.lane_change_bsm_delay = False  # BSM delay off
    self.alc.lane_change_set_timer = timer_state

    # Update controller once
    self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # The timer should still be below the threshold after one update
    assert not self.alc.auto_lane_change_allowed

    # Update enough times to exceed the threshold (seconds / DT_MDL)
    num_updates = int(timer_delay / DT_MDL) + 1  # Add one extra updates to ensure we exceed the threshold
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # Now lane change should be allowed
    assert self.alc.lane_change_wait_timer > self.alc.lane_change_delay
    assert self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_brake_pressed_disables_auto_lane_change(self, timer_state, timer_delay):
    """Test that pressing the brake disables auto lane change."""
    self._reset_states()
    # Setup auto lane change mode
    self.alc.lane_change_bsm_delay = False
    self.alc.lane_change_set_timer = timer_state
    num_updates = int(timer_delay / DT_MDL) + 1  # Add one extra updates to ensure we exceed the threshold

    # Update with brake pressed for 1 second
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=True)

    # Even though it is an auto lane change mode, lane change should be disallowed due to brake pressed prior initiating lane change
    assert not self.alc.auto_lane_change_allowed

    # Check that prev_brake_pressed is saved
    assert self.alc.prev_brake_pressed

    # Even releasing brake shouldn't allow auto lane change
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    assert not self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_blindspot_detected_with_bsm_delay(self, timer_state, timer_delay):
    """Test behavior when blindspot is detected with BSM delay enabled."""
    # Blindspot detected - should prevent auto lane change
    self._reset_states()
    self.alc.lane_change_bsm_delay = True  # BSM delay on
    self.alc.lane_change_set_timer = timer_state

    # Update with blindspot detected - this should prevent auto lane change
    self.alc.update_lane_change(blindspot_detected=True, edge_detected=False, brake_pressed=False)
    assert not self.alc.auto_lane_change_allowed

    # Keep updating with blindspot detected - should still prevent auto lane change
    num_updates = int(timer_delay / DT_MDL) + 1  # Add one extra updates to ensure we exceed the threshold
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=True, edge_detected=False, brake_pressed=False)
    assert not self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_blindspot_detected_then_undetected_with_bsm_delay(self, timer_state, timer_delay):
    """Test behavior when blindspot is detected then undetected with BSM delay enabled."""
    # Blindspot clears - should allow auto lane change after sufficient time
    self._reset_states()
    self.alc.lane_change_bsm_delay = True
    self.alc.lane_change_set_timer = timer_state

    # First update with blindspot detected to set the negative timer
    self.alc.update_lane_change(blindspot_detected=True, edge_detected=False, brake_pressed=False)
    assert not self.alc.auto_lane_change_allowed

    # Now update with blindspot cleared - should start incrementing timer from negative value
    num_updates = int((timer_delay + abs(ONE_SECOND_DELAY)) / DT_MDL) + 1
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # After sufficient updates with no blindspot, auto lane change should be allowed
    assert self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_disallow_continuous_auto_lane_change(self, timer_state, timer_delay):
    self._reset_states()
    self.alc.lane_change_bsm_delay = False  # BSM delay off
    self.alc.lane_change_set_timer = timer_state
    num_updates = int(timer_delay / DT_MDL) + 1  # Add one extra updates to ensure we exceed the threshold

    # Update enough times to exceed the threshold (seconds / DT_MDL)
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # Now lane change should be allowed
    assert self.alc.lane_change_wait_timer > self.alc.lane_change_delay
    assert self.alc.auto_lane_change_allowed

    # Simulate lane change is initiated
    self.DH.lane_change_state = LaneChangeState.laneChangeStarting
    self.alc.update_state()

    # Simulate lane change is completed, and one_blinker stays on
    self.DH.lane_change_state = LaneChangeState.preLaneChange
    self.alc.update_state()

    # Update enough times to exceed the threshold (seconds / DT_MDL)
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    assert not self.alc.auto_lane_change_allowed

  def test_auto_lane_change_mode_off_disallows_lane_change(self):
    """Test that OFF mode never allows auto lane change."""
    self._reset_states()
    self.alc.lane_change_bsm_delay = False
    self.alc.lane_change_set_timer = AutoLaneChangeMode.OFF

    # Simulate updates for a long period of time (e.g., 10 seconds)
    num_updates = int(10.0 / DT_MDL)
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # Lane change should never be allowed
    assert not self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_edge_detected_delays_auto_lane_change(self, timer_state, timer_delay):
    """Test that road edge detection adds delay to auto lane change."""
    self._reset_states()
    self.alc.lane_change_bsm_delay = False
    self.alc.lane_change_set_timer = timer_state

    # Update with edge detected - should prevent auto lane change
    self.alc.update_lane_change(blindspot_detected=False, edge_detected=True, brake_pressed=False)
    assert not self.alc.auto_lane_change_allowed

    # Keep updating with edge detected - timer keeps resetting, should stay disallowed
    num_updates = int(timer_delay / DT_MDL) + 1
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=True, brake_pressed=False)
    assert not self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_edge_detected_then_cleared_allows_after_delay(self, timer_state, timer_delay):
    """Test that auto lane change is allowed after edge clears plus extra delay."""
    self._reset_states()
    self.alc.lane_change_bsm_delay = False
    self.alc.lane_change_set_timer = timer_state

    # First update with edge detected to set the negative timer
    self.alc.update_lane_change(blindspot_detected=False, edge_detected=True, brake_pressed=False)
    assert not self.alc.auto_lane_change_allowed

    # Now update with edge cleared - should start incrementing timer from negative value
    num_updates = int((timer_delay + abs(EDGE_DELAY)) / DT_MDL) + 1
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    # After sufficient updates with no edge, auto lane change should be allowed
    assert self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_edge_and_bsm_combined_uses_worst_delay(self, timer_state, timer_delay):
    """Test that when both BSM and edge are detected, the worst (longest) delay wins."""
    self._reset_states()
    self.alc.lane_change_bsm_delay = True
    self.alc.lane_change_set_timer = timer_state

    # Update with both blindspot and edge detected
    self.alc.update_lane_change(blindspot_detected=True, edge_detected=True, brake_pressed=False)
    assert not self.alc.auto_lane_change_allowed

    # Clear both - need to wait out the worst delay
    worst_delay = max(abs(ONE_SECOND_DELAY), abs(EDGE_DELAY))
    num_updates = int((timer_delay + worst_delay) / DT_MDL) + 1
    for _ in range(num_updates):
      self.alc.update_lane_change(blindspot_detected=False, edge_detected=False, brake_pressed=False)

    assert self.alc.auto_lane_change_allowed

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_nudge_overrides_edge_in_lane_change_blocked(self, timer_state, timer_delay):
    """Test that lane_change_blocked is False when nudge applied with edge-only."""
    self._reset_states()
    self.alc.lane_change_set_timer = timer_state

    # Edge detected, no nudge - should be blocked
    self.alc.update_lane_change(blindspot_detected=False, edge_detected=True, brake_pressed=False, torque_applied=False)
    assert self.alc.lane_change_blocked

    # Edge detected, nudge applied - should NOT be blocked
    self.alc.update_lane_change(blindspot_detected=False, edge_detected=True, brake_pressed=False, torque_applied=True)
    assert not self.alc.lane_change_blocked

  @parameterized.expand(AUTO_LANE_CHANGE_TIMER_COMBOS)
  def test_nudge_does_not_override_bsm_in_lane_change_blocked(self, timer_state, timer_delay):
    """Test that lane_change_blocked stays True when BSM detected even with nudge."""
    self._reset_states()
    self.alc.lane_change_set_timer = timer_state

    # BSM detected with nudge - should still be blocked
    self.alc.update_lane_change(blindspot_detected=True, edge_detected=False, brake_pressed=False, torque_applied=True)
    assert self.alc.lane_change_blocked


class TestRoadEdgeLaneChangeWarningSignal(OpenpilotTestCase):
  @staticmethod
  def make_helper(mode: int) -> DesireHelper:
    params = Params()
    params.put("AutoLaneChangeTimer", mode, block=True)
    params.put_bool("LaneTurnDesire", False, block=True)
    return DesireHelper()

  @parameterized.expand(list(product((AutoLaneChangeMode.NUDGE, AutoLaneChangeMode.HALF_SECOND, AutoLaneChangeMode.ONE_SECOND),
                                     (False, True))))
  def test_warning_before_start_and_through_blinker_tail(self, mode: int, left: bool):
    dh = self.make_helper(mode)
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=left, rightBlinker=not left)
    edges = (left, not left)
    waiting = (False, False) if mode == AutoLaneChangeMode.NUDGE else edges

    for _ in range(25):
      dh.update(cs, True, 1.0, *edges)
      assert dh.lane_change_state == LaneChangeState.preLaneChange
      assert dh.road_edge_lane_change_blocks(*edges) == waiting
    assert dh.alc.lane_change_blocked
    assert not dh.alc.auto_lane_change_allowed

    cs.steeringPressed = True
    cs.steeringTorque = 1.0 if left else -1.0
    dh.update(cs, True, 1.0, *edges)
    assert dh.lane_change_state == LaneChangeState.laneChangeStarting
    assert dh.desire == (log.Desire.laneChangeLeft if left else log.Desire.laneChangeRight)
    assert dh.road_edge_lane_change_blocks(*edges) == (False, False)

    cs.steeringPressed = False
    for _ in range(15):
      dh.update(cs, True, 0.0, *edges)
      assert dh.road_edge_lane_change_blocks(*edges) == (False, False)
    assert dh.lane_change_state == LaneChangeState.preLaneChange

    cs.leftBlinker = cs.rightBlinker = False
    dh.update(cs, True, 0.0, *edges)
    assert dh.lane_change_state == LaneChangeState.off
    assert dh.road_edge_lane_change_blocks(*edges) == (False, False)

    cs.leftBlinker, cs.rightBlinker = edges
    dh.update(cs, True, 1.0, *edges)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    assert dh.road_edge_lane_change_blocks(*edges) == waiting

  @parameterized.expand(list(product([mode for mode, _ in AUTO_LANE_CHANGE_TIMER_COMBOS], (False, True), (False, True))))
  def test_nudge_before_or_with_blinker_has_no_road_edge_warning(self, mode: int, left: bool, early_nudge: bool):
    dh = self.make_helper(mode)
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS)
    edges = (left, not left)
    direction = LaneChangeDirection.left if left else LaneChangeDirection.right
    cs.steeringTorque = 1.0 if left else -1.0
    cs.steeringPressed = early_nudge
    for _ in range(3):
      dh.update(cs, True, 1.0, *edges)
      assert dh.lane_change_state == LaneChangeState.off
      assert dh.steering_pressed == early_nudge

    cs.leftBlinker, cs.rightBlinker = edges
    cs.steeringPressed = True
    signaled_blocks = []
    warning_cycles = 0
    for state in (LaneChangeState.preLaneChange, LaneChangeState.laneChangeStarting):
      dh.update(cs, True, 1.0, *edges)
      assert dh.lane_change_state == state
      assert dh.lane_change_direction == direction
      assert dh.steering_pressed

      left_block, right_block = dh.road_edge_lane_change_blocks(*edges)
      signaled_blocks.append(left_block if left else right_block)
      blindspot = cs.leftBlindspot if left else cs.rightBlindspot
      warning_cycles += int(dh.lane_change_state == LaneChangeState.preLaneChange and
                            not blindspot and (left_block if left else right_block))

    assert dh.desire == (log.Desire.laneChangeLeft if left else log.Desire.laneChangeRight)
    assert not dh.alc.lane_change_blocked
    assert not dh.alc.auto_lane_change_allowed
    self.assertEqual(signaled_blocks, [False, False], "signaled-side blocks on entry and start")
    self.assertEqual(warning_cycles, 0)

  @parameterized.expand([(mode,) for mode, _ in AUTO_LANE_CHANGE_TIMER_COMBOS])
  def test_auto_mode_warns_on_fresh_blinker_without_nudge(self, mode: int):
    dh = self.make_helper(mode)
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, rightBlinker=True)
    dh.update(cs, True, 1.0, False, True)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    assert dh.road_edge_lane_change_blocks(False, True) == (False, True)

  def test_nudge_with_direction_change_on_return_to_pre_lane_change(self):
    dh = self.make_helper(AutoLaneChangeMode.NUDGELESS)
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=True)
    dh.update(cs, True, 1.0, True, True)
    cs.steeringPressed = True
    cs.steeringTorque = 1.0
    dh.update(cs, True, 1.0, True, True)
    assert dh.lane_change_state == LaneChangeState.laneChangeStarting

    cs.leftBlinker = False
    cs.rightBlinker = True
    cs.steeringTorque = -1.0
    for _ in range(15):
      dh.update(cs, True, 0.0, True, True)
      assert dh.road_edge_lane_change_blocks(True, True) == (False, False)
      if dh.lane_change_state == LaneChangeState.preLaneChange:
        break
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    assert dh.lane_change_direction == LaneChangeDirection.right
    assert dh.steering_pressed

  def test_side_selectivity_and_inactive_or_off(self):
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=True)
    dh = self.make_helper(AutoLaneChangeMode.HALF_SECOND)
    dh.update(cs, True, 1.0, False, True)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    assert dh.road_edge_lane_change_blocks(False, True) == (False, True)

    dh.update(cs, False, 1.0, False, True)
    assert dh.lane_change_state == LaneChangeState.off
    assert dh.road_edge_lane_change_blocks(False, True) == (False, False)

    dh = self.make_helper(AutoLaneChangeMode.OFF)
    dh.update(cs, True, 1.0, True, False)
    assert dh.lane_change_state == LaneChangeState.off
    assert dh.road_edge_lane_change_blocks(True, False) == (False, False)

  def test_nudge_clears_edge_warning_while_blindspot_still_blocks(self):
    dh = self.make_helper(AutoLaneChangeMode.HALF_SECOND)
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=True, leftBlindspot=True)
    dh.update(cs, True, 1.0, True, False)
    assert dh.road_edge_lane_change_blocks(True, False) == (True, False)

    cs.steeringPressed = True
    cs.steeringTorque = 1.0
    dh.update(cs, True, 1.0, True, False)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    assert dh.alc.lane_change_blocked
    assert dh.road_edge_lane_change_blocks(True, False) == (False, False)

    cs.steeringPressed = False
    dh.update(cs, True, 1.0, True, False)
    assert dh.road_edge_lane_change_blocks(True, False) == (True, False)

  @parameterized.expand([(AutoLaneChangeMode.NUDGE,), (AutoLaneChangeMode.ONE_SECOND,)])
  def test_reading_warning_does_not_change_lane_change_controls(self, mode: int):
    observed = self.make_helper(mode)
    control = self.make_helper(mode)
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, rightBlinker=True, steeringTorque=-1.0)

    for frame in range(65):
      cs.steeringPressed = frame == 5
      cs.rightBlinker = frame != 25
      probability = 1.0 if frame < 10 else 0.0
      observed.update(cs, True, probability, False, True)
      control.update(cs, True, probability, False, True)
      observed.road_edge_lane_change_blocks(False, True)
      assert observed.lane_change_state == control.lane_change_state
      assert observed.lane_change_direction == control.lane_change_direction
      assert observed.lane_change_timer == control.lane_change_timer
      assert observed.desire == control.desire
      assert observed.alc.lane_change_blocked == control.alc.lane_change_blocked
      assert observed.alc.auto_lane_change_allowed == control.alc.auto_lane_change_allowed


class TestLaneChangeNudgeTorqueThreshold(OpenpilotTestCase):
  @staticmethod
  def make_helper(brand: str = "rivian", mode: int = AutoLaneChangeMode.NUDGE) -> DesireHelper:
    params = Params()
    params.put("CarParams", structs.CarParams(brand=brand).to_bytes(), block=True)
    return TestRoadEdgeLaneChangeWarningSignal.make_helper(mode)

  @parameterized.expand([(True,), (False,)])
  def test_light_nudge_starts_within_two_model_frames(self, left: bool):
    dh = self.make_helper()
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=left, rightBlinker=not left,
                          steeringPressed=False, steeringTorque=0.85 if left else -0.85)
    assert dh.alc.lane_change_set_timer == AutoLaneChangeMode.NUDGE
    dh.update(cs, True, 1.0)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    dh.update(cs, True, 1.0)
    self.assertEqual(dh.lane_change_state, LaneChangeState.laneChangeStarting)
    assert dh.desire == (log.Desire.laneChangeLeft if left else log.Desire.laneChangeRight)
    assert not dh.steering_pressed

  @parameterized.expand(list(product((True, False), (0.6, -0.85))))
  def test_light_touch_or_opposite_torque_does_not_start(self, left: bool, signed_torque: float):
    dh = self.make_helper()
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=left, rightBlinker=not left,
                          steeringPressed=False, steeringTorque=signed_torque if left else -signed_torque)
    for _ in range(20):
      dh.update(cs, True, 1.0)
      assert dh.lane_change_state == LaneChangeState.preLaneChange
      assert dh.desire == log.Desire.none

  def test_strong_torque_without_blinker_does_not_start(self):
    dh = self.make_helper()
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, steeringPressed=False, steeringTorque=1.5)
    for _ in range(10):
      dh.update(cs, True, 1.0)
      assert dh.lane_change_state == LaneChangeState.off
      assert dh.desire == log.Desire.none

  def test_warning_and_nudge_share_model_rate_hysteresis(self):
    dh = self.make_helper(mode=AutoLaneChangeMode.HALF_SECOND)
    # Keep the lane change pending so each update exposes the warning decision.
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=True, leftBlindspot=True, steeringPressed=False)
    samples = (
      (0.85, False, True),  # One sample does not latch.
      (0.6, False, True),
      (0.85, False, True),
      (0.85, True, False),
      (0.6, True, True),  # The latch survives one dip, but current torque cannot request a nudge.
      (0.6, False, True),
    )
    for torque, latched, warns in samples:
      cs.steeringTorque = torque
      dh.update(cs, True, 1.0, True, False)
      assert dh.lane_change_state == LaneChangeState.preLaneChange
      assert dh._lc_nudge_pressed == latched
      self.assertEqual(dh.road_edge_lane_change_blocks(True, False), (warns, False))

    cs.leftBlindspot = False
    cs.steeringTorque = 0.85
    dh.update(cs, True, 1.0, True, False)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    dh.update(cs, True, 1.0, True, False)
    assert dh.lane_change_state == LaneChangeState.laneChangeStarting

  def test_held_torque_at_engagement_requires_release_and_repress(self):
    dh = self.make_helper()
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=True, steeringPressed=False, steeringTorque=0.85)
    for _ in range(5):
      dh.update(cs, False, 1.0)
      assert dh.lane_change_state == LaneChangeState.off
    dh.update(cs, True, 1.0)
    assert dh.lane_change_state == LaneChangeState.preLaneChange

    # Isolated dips immediately after engagement do not release the held press.
    for torque in (0.75, 0.85, 0.85, 0.75, 0.85, 0.85):
      cs.steeringTorque = torque
      dh.update(cs, True, 1.0)
      self.assertEqual(dh.lane_change_state, LaneChangeState.preLaneChange)

    cs.steeringTorque = 0.75
    for _ in range(2):
      dh.update(cs, True, 1.0)
      assert dh.lane_change_state == LaneChangeState.preLaneChange
    cs.steeringTorque = 0.85
    dh.update(cs, True, 1.0)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    dh.update(cs, True, 1.0)
    self.assertEqual(dh.lane_change_state, LaneChangeState.laneChangeStarting)

  @parameterized.expand(list(product((True, False), (0.85, 1.5, 3.0))))
  def test_single_model_sample_spike_does_not_start(self, left: bool, torque: float):
    dh = self.make_helper()
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=left, rightBlinker=not left, steeringPressed=False)
    dh.update(cs, True, 1.0)
    for value in (torque if left else -torque, *([0.0] * 10)):
      cs.steeringTorque = value
      dh.update(cs, True, 1.0)
      self.assertEqual(dh.lane_change_state, LaneChangeState.preLaneChange)
      assert dh.desire == log.Desire.none

  @parameterized.expand(list(product((1, 3, 5), range(5))))
  def test_short_physical_pulse_does_not_start_at_any_phase(self, pulse_ticks: int, phase: int):
    dh = self.make_helper()
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=True, steeringPressed=False)
    dh.update(cs, True, 1.0)
    # card updates at 100 Hz. Modeld takes one sample every five card ticks.
    card_tick = 0.01
    model_ticks = round(DT_MDL / card_tick)
    pulse_start = model_ticks
    for tick in range(50):
      cs.steeringTorque = 3.0 if pulse_start <= tick < pulse_start + pulse_ticks else 0.0
      if tick % model_ticks == phase:
        dh.update(cs, True, 1.0)
        self.assertEqual(dh.lane_change_state, LaneChangeState.preLaneChange)
        assert dh.desire == log.Desire.none

  @parameterized.expand([(phase,) for phase in range(5)])
  def test_sustained_light_press_starts_on_second_sample(self, phase: int):
    dh = self.make_helper()
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=True, steeringPressed=False)
    dh.update(cs, True, 1.0)
    model_ticks = round(DT_MDL / 0.01)
    press_start = model_ticks
    high_samples = 0
    start_delay_ticks = None
    for tick in range(20):
      cs.steeringTorque = 0.85 if tick >= press_start else 0.0
      if tick % model_ticks == phase:
        high_samples += int(tick >= press_start)
        dh.update(cs, True, 1.0)
        if dh.lane_change_state == LaneChangeState.laneChangeStarting:
          start_delay_ticks = tick - press_start
          break
    self.assertEqual(high_samples, 2)
    self.assertEqual(start_delay_ticks, model_ticks + phase)

  @parameterized.expand([(0.3,), (0.85,)])
  def test_opposite_torque_does_not_carry_into_new_direction(self, rebound: float):
    dh = self.make_helper()
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, leftBlinker=True, steeringPressed=False, steeringTorque=-0.85)
    for _ in range(3):
      dh.update(cs, True, 1.0)
      assert dh.lane_change_state == LaneChangeState.preLaneChange
    assert dh._lc_nudge_pressed

    cs.steeringTorque = rebound
    dh.update(cs, True, 1.0)
    self.assertEqual(dh.lane_change_state, LaneChangeState.preLaneChange)
    assert dh.desire == log.Desire.none
    dh.update(cs, True, 1.0)
    expected = LaneChangeState.laneChangeStarting if rebound == 0.85 else LaneChangeState.preLaneChange
    self.assertEqual(dh.lane_change_state, expected)

  def test_other_brands_keep_the_global_steering_pressed_gate(self):
    dh = self.make_helper(brand="toyota")
    cs = structs.CarState(vEgo=65 * CV.MPH_TO_MS, rightBlinker=True, steeringPressed=False, steeringTorque=-1.5)
    for _ in range(10):
      dh.update(cs, True, 1.0)
      assert dh.lane_change_state == LaneChangeState.preLaneChange

    cs.steeringPressed = True
    dh.update(cs, True, 1.0)
    assert dh.lane_change_state == LaneChangeState.laneChangeStarting
