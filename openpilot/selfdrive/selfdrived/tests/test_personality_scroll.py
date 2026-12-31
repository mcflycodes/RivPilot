import threading
from unittest.mock import Mock, call

from opendbc.car.rivian.tests.harness_sim import Truck
from opendbc.car.rivian.values import SCROLL_PROFILE_DOWN_BUTTON, SCROLL_PROFILE_UP_BUTTON
from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.common.parameterized import parameterized
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD, apply_profile_scroll_events, resolve_thread_personality, step_personality_for_wheel

RELAXED = int(log.LongitudinalPersonality.relaxed)
STANDARD = int(log.LongitudinalPersonality.standard)
AGGRESSIVE = int(log.LongitudinalPersonality.aggressive)
UP = SCROLL_PROFILE_UP_BUTTON
DOWN = SCROLL_PROFILE_DOWN_BUTTON
ButtonType = car.CarState.ButtonEvent.Type


class TestPersonalityScroll(OpenpilotTestCase):
  @parameterized.expand([
    (RELAXED, 1, STANDARD), (STANDARD, 1, AGGRESSIVE), (AGGRESSIVE, 1, AGGRESSIVE),
    (AGGRESSIVE, -1, STANDARD), (STANDARD, -1, RELAXED), (RELAXED, -1, RELAXED),
  ])
  def test_directional_steps(self, current: int, direction: int, expected: int):
    assert step_personality_for_wheel(current, direction) == expected

  def test_invalid_personality_is_left_unchanged(self):
    assert step_personality_for_wheel(3, 1) == 3

  @parameterized.expand([
    (RELAXED, [DOWN, DOWN], RELAXED, False),
    (AGGRESSIVE, [UP, UP], AGGRESSIVE, False),
    (RELAXED, [UP, UP], AGGRESSIVE, True),
    (RELAXED, [UP, UP, DOWN], STANDARD, True),
    (RELAXED, [DOWN, UP], STANDARD, True),
    (STANDARD, [UP, DOWN], STANDARD, False),
    (RELAXED, [ButtonType.accelCruise, ButtonType.cancel, ButtonType.gapAdjustCruise], RELAXED, False),
  ])
  def test_batch_clamps_in_arrival_order(self, current: int, button_types, expected: int, changed: bool):
    cs = car.CarState.new_message(buttonEvents=[{"type": t, "pressed": False} for t in button_types])
    assert apply_profile_scroll_events(current, cs.buttonEvents) == (expected, changed)

  def test_pressed_events_are_ignored(self):
    cs = car.CarState.new_message(buttonEvents=[{"type": UP, "pressed": True}, {"type": DOWN, "pressed": True}])
    assert apply_profile_scroll_events(STANDARD, cs.buttonEvents) == (STANDARD, False)

  def test_pending_write_ignores_lagging_values_and_acknowledges_target(self):
    for old in (STANDARD, RELAXED):
      assert resolve_thread_personality(old, AGGRESSIVE, RELAXED, AGGRESSIVE, 0.2) == (AGGRESSIVE, RELAXED, AGGRESSIVE)
    assert resolve_thread_personality(AGGRESSIVE, AGGRESSIVE, RELAXED, AGGRESSIVE, 0.2) == (AGGRESSIVE, AGGRESSIVE, None)

  def test_settings_change_and_pending_timeout(self):
    assert resolve_thread_personality(RELAXED, AGGRESSIVE, AGGRESSIVE, None, 0.) == (RELAXED, RELAXED, None)
    assert resolve_thread_personality(STANDARD, AGGRESSIVE, STANDARD, None, 0.) == (AGGRESSIVE, STANDARD, None)
    assert resolve_thread_personality(STANDARD, AGGRESSIVE, RELAXED, AGGRESSIVE, 1.) == (STANDARD, STANDARD, None)

  def test_repeated_pending_value_is_not_a_premature_acknowledgment(self):
    earlier_values = frozenset((RELAXED, STANDARD))
    assert resolve_thread_personality(RELAXED, RELAXED, RELAXED, RELAXED, 0.2, earlier_values) == (RELAXED, RELAXED, RELAXED)
    assert resolve_thread_personality(STANDARD, RELAXED, RELAXED, RELAXED, 0.3, earlier_values) == (RELAXED, RELAXED, RELAXED)
    assert resolve_thread_personality(RELAXED, RELAXED, RELAXED, RELAXED, 1., earlier_values) == (RELAXED, RELAXED, None)

  @staticmethod
  def make_selfdrive(brand: str, longitudinal: bool):
    selfdrive = SelfdriveD.__new__(SelfdriveD)
    selfdrive.CP = car.CarParams.new_message(brand=brand, openpilotLongitudinalControl=longitudinal)
    selfdrive.params = Mock(wraps=Params())
    selfdrive.events = Events()
    selfdrive.personality = selfdrive._personality_param = RELAXED
    selfdrive.CS_prev = car.CarState.new_message()
    selfdrive._personality_lock = threading.Lock()
    selfdrive._personality_pending = None
    return selfdrive

  def test_clamped_or_net_unchanged_batches_do_not_write_or_alert(self):
    selfdrive = self.make_selfdrive("rivian", True)
    cs = car.CarState.new_message(buttonEvents=[{"type": DOWN}])
    selfdrive.update_personality(cs)
    cs.buttonEvents = [{"type": UP}, {"type": DOWN}]
    selfdrive.update_personality(cs)
    selfdrive.personality = AGGRESSIVE
    cs.buttonEvents = [{"type": UP}]
    selfdrive.update_personality(cs)
    assert not selfdrive.events.names
    selfdrive.params.put.assert_not_called()

  def test_multiple_detents_write_and_alert_once(self):
    selfdrive = self.make_selfdrive("rivian", True)
    cs = car.CarState.new_message(buttonEvents=[{"type": UP}, {"type": UP}])
    selfdrive.update_personality(cs)
    assert selfdrive.personality == AGGRESSIVE
    assert selfdrive.events.names == [log.OnroadEvent.EventName.personalityChanged]
    assert selfdrive.params.put.call_args_list == [call("LongitudinalPersonality", AGGRESSIVE, block=False)]
    assert selfdrive._personality_pending is not None

  def test_rivian_without_longitudinal_and_other_brands(self):
    cs = car.CarState.new_message(buttonEvents=[{"type": UP}, {"type": ButtonType.gapAdjustCruise}])
    rivian = self.make_selfdrive("rivian", False)
    rivian.update_personality(cs)
    rivian.params.put.assert_not_called()
    assert not rivian.events.names

    other = self.make_selfdrive("toyota", True)
    other.personality = AGGRESSIVE
    other.update_personality(cs)
    assert other.personality == RELAXED
    other.params.put.assert_called_once_with("LongitudinalPersonality", RELAXED)

  def test_redelivered_scroll_does_not_step_write_or_alert_twice(self):
    selfdrive = self.make_selfdrive("rivian", True)
    cs = car.CarState.new_message(buttonEvents=[{"type": UP, "pressed": False}])
    selfdrive.update_personality(cs)
    self.assertEqual(selfdrive.personality, STANDARD)
    assert selfdrive.events.names == [log.OnroadEvent.EventName.personalityChanged]

    selfdrive.CS_prev = cs
    selfdrive.events.clear()
    selfdrive.update_personality(cs)
    self.assertEqual(selfdrive.personality, STANDARD)
    assert not selfdrive.events.names
    selfdrive.params.put.assert_called_once_with("LongitudinalPersonality", STANDARD, block=False)

  def test_distinct_fresh_scroll_messages_step_twice(self):
    selfdrive = self.make_selfdrive("rivian", True)
    for expected in (STANDARD, AGGRESSIVE):
      cs = car.CarState.new_message(buttonEvents=[{"type": UP, "pressed": False}])
      selfdrive.events.clear()
      selfdrive.update_personality(cs)
      self.assertEqual(selfdrive.personality, expected)
      assert selfdrive.events.names == [log.OnroadEvent.EventName.personalityChanged]
      selfdrive.CS_prev = cs
    assert selfdrive.params.put.call_args_list == [
      call("LongitudinalPersonality", STANDARD, block=False),
      call("LongitudinalPersonality", AGGRESSIVE, block=False),
    ]

  def test_redelivered_gap_button_does_not_step_twice(self):
    selfdrive = self.make_selfdrive("toyota", True)
    cs = car.CarState.new_message(buttonEvents=[{"type": ButtonType.gapAdjustCruise, "pressed": False}])
    selfdrive.update_personality(cs)
    self.assertEqual(selfdrive.personality, STANDARD)
    selfdrive.CS_prev = cs
    selfdrive.events.clear()
    selfdrive.update_personality(cs)
    self.assertEqual(selfdrive.personality, STANDARD)
    assert not selfdrive.events.names
    selfdrive.params.put.assert_called_once_with("LongitudinalPersonality", STANDARD)

  def test_new_detent_during_a_param_read_wins(self):
    selfdrive = self.make_selfdrive("rivian", True)
    cs = car.CarState.new_message(buttonEvents=[{"type": UP}])
    selfdrive.update_personality(cs)
    assert selfdrive.personality == STANDARD

    selfdrive.CS_prev = cs

    def read_old_value(*args, **kwargs):
      fresh = car.CarState.new_message(buttonEvents=[{"type": UP}])
      selfdrive.update_personality(fresh)
      return STANDARD

    selfdrive.params.get.side_effect = read_old_value
    selfdrive.sync_personality_param()
    assert selfdrive.personality == AGGRESSIVE
    selfdrive.params.get.side_effect = None
    selfdrive.params.get.return_value = AGGRESSIVE
    selfdrive.sync_personality_param()
    assert selfdrive._personality_pending is None
    assert selfdrive._personality_param == AGGRESSIVE

  def test_can_counter_to_profile(self):
    truck = Truck(long_kit=True, alpha_long=True)
    truck.scroll = 0
    truck.run(10)
    personality = RELAXED
    for counter, expected, changed in (
      (255, RELAXED, False), (0, STANDARD, True), (1, AGGRESSIVE, True),
      (2, AGGRESSIVE, False), (0, RELAXED, True), (3, AGGRESSIVE, True),
      (50, AGGRESSIVE, False), (49, STANDARD, True), (49, STANDARD, False),
    ):
      truck.scroll = counter
      truck.step()
      personality, actual_change = apply_profile_scroll_events(personality, truck.car_state.buttonEvents)
      assert (personality, actual_change) == (expected, changed)
