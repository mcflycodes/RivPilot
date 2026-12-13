"""Real DesireHelper and ALC decisions; only parameter storage is replaced on the host."""
import csv
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, mock

from . import host_env
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.common.constants import CV
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.sunnypilot.selfdrive.controls.lib import auto_lane_change, lane_turn_desire

START = log.LaneChangeState.laneChangeStarting
OFF = log.LaneChangeState.off
PRE = log.LaneChangeState.preLaneChange
FIXTURES = Path(__file__).with_name('lane_change_fixtures')


def helper(mode=0, brand='rivian', cls=DesireHelper):
  params = host_env.MemoryParams({'AutoLaneChangeTimer': mode, 'AutoLaneChangeBsmDelay': True,
                                 'LaneTurnDesire': True, 'LaneTurnValue': 19, 'IsMetric': False})
  with mock.patch.object(auto_lane_change, 'Params', return_value=params), \
       mock.patch.object(lane_turn_desire, 'Params', return_value=params):
    dh = cls()  # Also usable for replaying the unmodified base class.
  dh.car_brand = brand
  return dh


def state(side='left', torque=0., speed=27.):
  return SimpleNamespace(vEgo=speed, leftBlinker=side == 'left', rightBlinker=side == 'right',
                         steeringTorque=torque, canValid=True, steeringPressed=abs(torque) > 1., steeringAngleDeg=0., steeringRateDeg=0.,
                         leftBlindspot=False, rightBlindspot=False, brakePressed=False, standstill=False,
                         gearShifter=car.CarState.GearShifter.drive)


def step(dh, cs, frames=1, active=True, prob=1., edge=False, bsm_valid=True):
  for _ in range(frames):
    dh.update(cs, active, prob, edge, edge, bsm_valid=bsm_valid)
  return dh.lane_change_state


def replay(name, cls=DesireHelper, activation_consumed=False):
  dh = helper(cls=cls)
  if activation_consumed:
    dh.blinker_ready = False
    dh.prev_one_blinker = True
  starts = arms = 0
  for row in csv.DictReader((FIXTURES / f'{name}.csv').open()):
    values = {k: float(v) for k, v in row.items()}
    cs = SimpleNamespace(**{k: v for k, v in values.items() if k not in ('latActive', 'laneChangeProb', 'leftEdge', 'rightEdge')})
    cs.canValid = True  # Historical trimmed fixtures predate the CAN-health column.
    old = dh.lane_change_state
    dh.update(cs, bool(values['latActive']), values['laneChangeProb'], bool(values['leftEdge']), bool(values['rightEdge']),
              **({'bsm_valid': True} if isinstance(dh, DesireHelper) else {}))
    starts += old != START and dh.lane_change_state == START
    arms += old != PRE and dh.lane_change_state == PRE
  return arms, starts


class TestLaneChange(TestCase):
  def test_early_tap_nudge_at_35_mph_and_pre_signal_torque(self):
    for side, sign in [('left', 1), ('right', -1)]:
      dh = helper()
      step(dh, state('none', speed=35 / 2.2369362921), 20)
      cs = state(side, 1.3 * sign, speed=35 / 2.2369362921)
      assert step(dh, cs) == PRE
      assert step(dh, cs) == START
      dh = helper()
      step(dh, state('none', 1.73 * sign), 20)
      assert step(dh, state(side, 1.73 * sign), 6) == PRE
      assert step(dh, state(side, 1.73 * sign)) == START

  def test_deliberate_highway_both_directions(self):
    for brand in ('rivian', 'other'):
      for side, sign in [('left', 1), ('right', -1)]:
        dh = helper(brand=brand)
        cs = state(side)
        assert step(dh, cs) == PRE
        cs.steeringTorque = sign * (2.1 if brand == 'rivian' else 1.1)
        cs.steeringPressed = True
        assert step(dh, cs, 1 if brand == "rivian" else 5) == PRE
        assert step(dh, cs) == START  # Two Rivian samples; six samples on other ports.

  def test_controller_obstacles_cannot_be_overridden(self):
    for mode in range(7):
      dh = helper(mode)
      for bsm, edge in [(True, False), (False, True), (True, True)]:
        dh.alc.update_lane_change(bsm, edge, False, torque_applied=True)
        assert dh.alc.lane_change_blocked

  def test_counter_torque_both_directions(self):
    for side, sign in [('left', 1), ('right', -1)]:
      dh, cs = helper(), state(side)
      step(dh, cs)
      cs.steeringTorque, cs.steeringPressed = 4 * sign, True
      assert step(dh, cs, 6) == START
      cs.steeringTorque = -1.1 * sign
      assert step(dh, cs) == OFF
      assert dh.desire == log.Desire.none

  def test_hand_turn_consumes_confirmation(self):
    for side, sign in [('left', 1), ('right', -1)]:
      for angle in (15.01, -15.01, 30., -30.):
        dh, cs = helper(), state(side, 0.4, 35 / 2.23694)
        assert step(dh, cs, 160) == PRE
        cs.vEgo = 26 / 2.23694
        cs.steeringTorque, cs.steeringPressed = 3.5 * sign, True
        cs.steeringAngleDeg = angle
        assert step(dh, cs) == OFF
        assert step(dh, cs, 20) == OFF
        cs.steeringAngleDeg = 0.
        assert step(dh, cs, 40) == OFF
        step(dh, state('none'), 20)
        cs = state(side)
        assert step(dh, cs) == PRE
        cs.steeringTorque, cs.steeringPressed = 2.1 * sign, True
        cs.steeringAngleDeg = 15.0
        assert step(dh, cs, 6) == START

  def test_angle_gate_timer_and_platform_scope(self):
    for mode in range(1, 6):
      dh, cs = helper(mode), state()
      step(dh, cs)
      cs.steeringAngleDeg = 16.
      assert step(dh, cs, 100) == OFF
    dh, cs = helper(brand='other'), state()
    step(dh, cs)
    cs.steeringAngleDeg = 30.
    cs.steeringTorque, cs.steeringPressed = 1.1, True
    assert step(dh, cs, 6) == START  # No Rivian angle calibration on other ports.

  def test_brake_consumes_nudge_confirmation(self):
    for side in ('left', 'right'):
      dh, cs = helper(), state(side)
      step(dh, cs)
      cs.brakePressed = True
      assert step(dh, cs) == OFF
      cs.brakePressed = False
      cs.steeringTorque, cs.steeringPressed = (2.1 if side == 'left' else -2.1), True
      assert step(dh, cs, 20) == OFF
    dh, cs = helper(), state()
    step(dh, cs)
    cs.steeringTorque, cs.steeringPressed = 2.1, True
    assert step(dh, cs, 6) == START
    cs.brakePressed = True
    assert step(dh, cs) == START  # Braking after confirmation does not undo a model pulse.
    for mode in range(1, 6):
      dh, cs = helper(mode, brand='other'), state()
      step(dh, cs)
      cs.brakePressed = True
      assert step(dh, cs, 100) == PRE  # Existing timer brake latch, not the nudge cancel rule.

  def test_confirmation_counter_magnitude_and_direction(self):
    for side, sign in [('left', 1), ('right', -1)]:
      dh, cs = helper(), state(side)
      step(dh, cs)
      cs.steeringTorque, cs.steeringPressed = -1.25 * sign, True
      assert step(dh, cs, 20) == PRE
      cs.steeringTorque = -2.0 * sign
      assert step(dh, cs, 20) == PRE
      cs.steeringTorque = -2.01 * sign
      assert step(dh, cs) == OFF
      # The nudge sign must hold even when the independent counter-torque abort is inactive.
      dh, cs = helper(), state(side)
      step(dh, cs)
      cs.steeringTorque, cs.steeringPressed = -4. * sign, False
      assert step(dh, cs, 20) == PRE
      cs.steeringTorque = 2.1 * sign
      assert step(dh, cs, 6) == START  # Rivian confirmation uses raw torque, not steeringPressed.

  def test_fresh_hand_turn_and_genuine_highway_replays(self):
    # This window starts during the signal already consumed by the c3 approach;
    # creating a fresh activation here would not reproduce the recorded turn.
    assert replay('c4_turn', activation_consumed=True) == (0, 0)
    assert replay('d8_first') == (1, 1)
    assert replay('d8_second') == (1, 0)

  def test_held_torque_counts_only_signalled_samples(self):
    # Held torque now qualifies without release, using only signalled samples.
    for brand, samples in [('rivian', 6), ('toyota', 6)]:
      for side, sign in [('left', 1), ('right', -1)]:
        dh = helper(brand=brand)
        assert step(dh, state('none', 4 * sign), 100) == OFF
        cs = state(side, 4 * sign)
        assert step(dh, cs, samples) == PRE
        assert step(dh, cs) == START

  def test_resting_and_short_pulses(self):
    for torque in (0.73, 1.0, 1.19, 1.2):
      dh = helper()
      cs = state()
      step(dh, cs)
      cs.steeringTorque, cs.steeringPressed = torque, True
      assert step(dh, cs, 100) == PRE
    dh = helper()
    cs = state()
    step(dh, cs)
    for _ in range(10):
      cs.steeringTorque, cs.steeringPressed = 4., True
      assert step(dh, cs) == PRE
      cs.steeringTorque, cs.steeringPressed = 0., False
      step(dh, cs)

  def test_obstacles_never_accept_or_queue_nudge(self):
    for side, sign in [('left', 1), ('right', -1)]:
      # A block lasting only the signal-on sample must not contribute even one
      # sample to confirmation after clearance.
      for block in ('edge', 'bsm'):
        dh = helper()
        step(dh, state('none'))
        cs = state(side, 4 * sign)
        cs.leftBlindspot = cs.rightBlindspot = block == 'bsm'
        assert step(dh, cs, edge=block == 'edge') == PRE
        cs.leftBlindspot = cs.rightBlindspot = False
        assert step(dh, cs) == PRE
        if block == 'edge':
          assert step(dh, cs) == START
        else:
          assert step(dh, cs, 20) == PRE
          step(dh, state(side))
          assert step(dh, cs, 2) == START
      dh = helper()
      step(dh, state('none', 4 * sign))
      cs = state(side, 4 * sign)
      assert step(dh, cs, edge=True) == PRE
      assert step(dh, cs, 5) == PRE
      assert step(dh, cs) == START  # All six clear-side samples are required.
      for block in ('edge', 'bsm'):
        dh, cs = helper(), state(side)
        step(dh, cs)
        cs.steeringTorque, cs.steeringPressed = 4 * sign, True
        cs.leftBlindspot = cs.rightBlindspot = block == 'bsm'
        assert step(dh, cs, 40, edge=block == 'edge') == PRE
        cs.leftBlindspot = cs.rightBlindspot = False
        if block == 'edge':
          assert step(dh, cs) == PRE  # No blocked duration carries across clearance.
          assert step(dh, cs) == START
          continue
        assert step(dh, cs, 40) == PRE
        cs.steeringTorque, cs.steeringPressed = 0., False
        step(dh, cs)
        cs.steeringTorque, cs.steeringPressed = 4 * sign, True
        assert step(dh, cs, 6) == START

  def test_finish_abort_and_timeout_are_one_shot(self):
    for mode in range(7):
      for end in ('finish', 'timeout', 'counter', 'inactive', 'slow'):
        dh, cs = helper(mode), state()
        step(dh, cs)
        cs.steeringTorque, cs.steeringPressed = 4., True
        assert step(dh, cs, 6) == START
        if end == 'finish':
          step(dh, cs, 11, prob=0.)
        elif end == 'timeout':
          step(dh, cs, 202)
        elif end == 'counter':
          cs.steeringTorque = -1.1
          assert step(dh, cs) == OFF
        elif end == 'inactive':
          step(dh, cs, active=False)
        elif end == 'slow':
          cs.vEgo = 0.
          step(dh, cs)
          assert dh.desire == log.Desire.turnLeft
        assert dh.lane_change_state == OFF
        cs = state('left', 4.)
        assert step(dh, cs, 240) == OFF
        # A flash gap or hazards cannot reset the one-shot.
        assert step(dh, state('none'), 19) == OFF
        assert step(dh, cs, 20) == OFF
        hazards = state()
        hazards.rightBlinker = True
        step(dh, hazards, 30)
        assert step(dh, cs, 20) == OFF
        step(dh, state('none'), 20)
        cs = state()
        assert step(dh, cs) == PRE
        cs.steeringTorque, cs.steeringPressed = 4., True
        assert step(dh, cs, 6) == START

  def test_tap_signal_ends_without_aborting_committed_change(self):
    for side, sign in [('left', 1), ('right', -1)]:
      for lamps in ('none', 'left', 'right', 'hazards'):
        dh, cs = helper(), state(side)
        step(dh, cs)
        cs.steeringTorque, cs.steeringPressed = 4 * sign, True
        assert step(dh, cs, 6) == START
        direction, desire = dh.lane_change_direction, dh.desire
        cs = state(lamps)
        if lamps == 'hazards':
          cs.leftBlinker = cs.rightBlinker = True
        assert step(dh, cs, 60) == START
        assert dh.lane_change_direction == direction
        assert dh.desire == desire
        assert step(dh, cs, 11, prob=0.) == OFF
        # A signal change during a committed manoeuvre never queues another one.
        cs.steeringTorque, cs.steeringPressed = 4 * sign, True
        assert step(dh, cs, 60) == OFF

  def test_counter_torque_after_tap_ends_uses_committed_direction(self):
    for side, sign in [('left', 1), ('right', -1)]:
      dh, cs = helper(), state(side)
      step(dh, cs)
      cs.steeringTorque, cs.steeringPressed = 4 * sign, True
      assert step(dh, cs, 6) == START
      cs = state('none', 1.1 * sign)
      assert step(dh, cs) == START
      cs.steeringTorque = -1.1 * sign
      assert step(dh, cs) == OFF

  def test_signal_must_remain_on_until_nudge_confirmed(self):
    for side, sign in [('left', 1), ('right', -1)]:
      dh, cs = helper(), state(side)
      assert step(dh, cs) == PRE
      cs.steeringTorque, cs.steeringPressed = 4 * sign, True
      assert step(dh, cs) == PRE
      cs.leftBlinker = cs.rightBlinker = False
      assert step(dh, cs, 10) == OFF

  def test_opposite_cancel_requires_full_off_interval_and_new_nudge(self):
    for side, opposite, sign in [('left', 'right', -1), ('right', 'left', 1)]:
      for off_frames in (0, 2, 10, 12, 19):
        dh = helper()
        assert step(dh, state(side)) == PRE
        step(dh, state('none'), off_frames)
        # Even a fresh, strong nudge cannot authorize an opposite cancel flash
        # before a full second with both signals off.
        assert step(dh, state(opposite), 10) == OFF
        assert step(dh, state(opposite, 4 * sign), 60) == OFF
        step(dh, state('none'), 20)
        assert step(dh, state(opposite), 60) == PRE
        cs = state(opposite, 4 * sign)
        cs.leftBlindspot = opposite == 'left'
        cs.rightBlindspot = opposite == 'right'
        assert step(dh, cs, 20) == PRE
        cs.leftBlindspot = cs.rightBlindspot = False
        assert step(dh, cs, 20) == PRE  # No queued intent after BSM clears.
        step(dh, state(opposite))
        assert step(dh, cs, 6) == START

  def test_timer_modes_without_nudge(self):
    for mode in range(1, 7):
      dh, cs = helper(mode, brand='other'), state()
      assert step(dh, cs, 65) == START
      step(dh, cs, 11, prob=0.)
      assert step(dh, cs, 240) == OFF

  def test_rivian_legacy_timer_settings_still_require_nudge(self):
    for mode in range(7):
      dh, cs = helper(mode), state()
      assert step(dh, cs, 100) == PRE
      cs.steeringTorque, cs.steeringPressed = 4., True
      assert step(dh, cs, 6) == START

  def test_pre_cancel_consumes_activation(self):
    dh, cs = helper(), state()
    step(dh, cs)
    step(dh, cs, active=False)
    assert step(dh, cs, 30) == OFF

  def test_off_unchanged_and_low_speed_turn_after_change(self):
    for brand in ('rivian', 'toyota'):
      for side, sign, desire in [('left', 1, log.Desire.turnLeft), ('right', -1, log.Desire.turnRight)]:
        for mph in (0., 18.99, 19., 19.99):
          dh = helper(brand=brand)
          cs = state('none', 4 * sign, mph * CV.MPH_TO_MS)
          assert step(dh, cs, 20) == OFF
          cs.leftBlinker, cs.rightBlinker = side == 'left', side == 'right'
          assert step(dh, cs, 20) == OFF
          assert dh.desire == (desire if mph < 19 else log.Desire.none)
    dh, cs = helper(-1), state('left', 4.)
    assert step(dh, cs, 100) == OFF
    cs.vEgo = 0.
    step(dh, cs)
    assert dh.desire == log.Desire.turnLeft
    dh, cs = helper(), state()
    step(dh, cs)
    cs.steeringTorque, cs.steeringPressed = 4., True
    step(dh, cs, 6)
    step(dh, cs, 11, prob=0.)
    cs.steeringTorque, cs.steeringPressed = 0., False
    assert step(dh, cs, 100) == OFF
    cs.vEgo = 0.
    assert step(dh, cs, 400) == OFF
    assert dh.desire == log.Desire.turnLeft
    cs.vEgo = 5.
    assert step(dh, cs) == OFF
    assert dh.desire == log.Desire.turnLeft

  def test_incident_replays(self):
    # d10 may enter START, but must abort during the guarded start window (tested below).
    # c9 and d6_7 still reach the angle abort before confirmation.
    for name in ('c3_4', 'c9', 'd6_7', 'd10'):
      arms, starts = replay(name)
      assert arms <= 1, (name, arms, starts)
      assert starts <= 1, (name, arms, starts)
      assert starts == (1 if name in ("c3_4", "d10") else 0), (name, arms, starts)

  def test_base_replay_regression(self):
    # Exact public-base source snapshots keep replay portable to the gate's git-free copy.

    def baseline_module(path):
      module = types.ModuleType('lane_change_baseline')
      source = (FIXTURES / path).read_bytes()
      exec(compile(source, path, 'exec'), module.__dict__)
      return module

    alc = baseline_module('base_auto_lane_change.txt')
    dh = baseline_module('base_desire_helper.txt')

    class BaseController(alc.AutoLaneChangeController):
      def __init__(self, *args):
        with mock.patch.object(alc, 'Params', auto_lane_change.Params):
          super().__init__(*args)

    dh.AutoLaneChangeController = BaseController
    for name, expected in [('c3_4', (4, 4)), ('c9', (1, 1)), ('d6_7', (4, 2)), ('d10', (3, 2))]:
      assert replay(name, dh.DesireHelper) == expected
      assert replay(name) == (1, 1 if name in ("c3_4", "d10") else 0)


def test_edge_clearance_counts_only_clear_samples_for_preheld_torque():
  for brand in ('rivian', 'toyota'):
    for side, sign in [('left', 1), ('right', -1)]:
      dh = helper(brand=brand)
      cs = state('none', 4 * sign)
      step(dh, cs)
      cs.leftBlinker, cs.rightBlinker = side == 'left', side == 'right'
      assert step(dh, cs, 10, edge=True) == PRE
      assert step(dh, cs) == PRE
      assert step(dh, cs, 10) == START



def test_bsm_then_edge_cannot_reauthorize_a_held_nudge():
  for brand in ('rivian', 'toyota'):
    dh = helper(brand=brand)
    cs = state()
    step(dh, cs)
    cs.steeringTorque, cs.steeringPressed, cs.leftBlindspot = 4., True, True
    assert step(dh, cs, 10, edge=True) == PRE
    cs.leftBlindspot = False
    assert step(dh, cs, 10, edge=True) == PRE
    assert step(dh, cs, 20) == PRE
    cs.steeringTorque, cs.steeringPressed = 0., False
    step(dh, cs)
    cs.steeringTorque, cs.steeringPressed = 4., True
    assert step(dh, cs, 10) == START


def test_held_nudge_21_mph_turn_ramp_aborts():
  for side, sign in [('left', 1), ('right', -1)]:
    for ramp_after_start in (False, True):
      dh = helper()
      step(dh, state('none', 4 * sign))
      cs = state(side, 4 * sign, 21 * CV.MPH_TO_MS)
      assert step(dh, cs) == PRE
      if ramp_after_start:
        assert step(dh, cs, 6) == START
        # Releasing after commitment must not remove the held-start angle guard.
        cs.steeringTorque, cs.steeringPressed = 0., False
      for angle in (3., 6., 9., 12., 15.):
        cs.steeringAngleDeg = angle * sign
        assert step(dh, cs) == (START if ramp_after_start else PRE)
      cs.steeringAngleDeg = 18. * sign
      assert step(dh, cs) == OFF
      assert dh.desire == log.Desire.none
      cs.steeringAngleDeg = 0.
      assert step(dh, cs, 40) == OFF  # The consumed signal cannot retry.


def test_held_nudge_lane_change_profile_completes():
  for side, sign in [('left', 1), ('right', -1)]:
    dh = helper()
    step(dh, state('none', 4 * sign))
    cs = state(side, 4 * sign, 21 * CV.MPH_TO_MS)
    assert step(dh, cs, 6) == PRE
    assert step(dh, cs) == START
    for angle in (2., 4., 6., 8., 8., 6., 4., 2., 0., 0.):
      cs.steeringAngleDeg = angle * sign
      assert step(dh, cs) == START
    assert step(dh, cs, prob=0.) == OFF
    assert dh.desire == log.Desire.none


def test_held_start_angle_guard_window_and_fresh_nudge_unchanged():
  for held in (False, True):
    for elapsed_frames in (9, 10):
      dh = helper()
      step(dh, state('none', 4. if held else 0.))
      cs = state('left', 4.)
      assert step(dh, cs) == PRE
      assert step(dh, cs, 6 if held else 1) == START
      assert step(dh, cs, elapsed_frames) == START
      cs.steeringAngleDeg = 15.01
      # At 0.50 s held starts still abort; at 0.55 s the guard has expired.
      assert step(dh, cs) == (OFF if held and elapsed_frames == 9 else START)


def test_engagement_with_existing_signal_requires_fresh_nudge():
  for brand in ('rivian', 'toyota'):
    for side, sign in [('left', 1), ('right', -1)]:
      for signal_already_on in (False, True):
        dh = helper(brand=brand)
        cs = state(side if signal_already_on else 'none', 4 * sign)
        assert step(dh, cs, 20, active=False) == OFF
        cs.leftBlinker, cs.rightBlinker = side == 'left', side == 'right'
        assert step(dh, cs, 40) == PRE
        cs.steeringTorque, cs.steeringPressed = 0., False
        assert step(dh, cs) == PRE
        cs.steeringTorque, cs.steeringPressed = 4 * sign, True
        assert step(dh, cs, 1 if brand == 'rivian' else 5) == PRE
        assert step(dh, cs) == START


def test_d10_held_nudge_aborts_before_developing():
  dh = helper()
  starts = aborts = 0
  for row in csv.DictReader((FIXTURES / 'd10.csv').open()):
    v = {k: float(value) for k, value in row.items()}
    cs = SimpleNamespace(**v)
    old, elapsed = dh.lane_change_state, dh.lane_change_timer
    dh.update(cs, bool(v['latActive']), v['laneChangeProb'], bool(v['leftEdge']), bool(v['rightEdge']), bsm_valid=True)
    starts += old != START and dh.lane_change_state == START
    if old == START and dh.lane_change_state == OFF:
      assert dh.held_nudge
      assert abs(cs.steeringAngleDeg) > 15
      assert elapsed + 0.05 <= 0.5
      aborts += 1
  assert starts == aborts == 1
