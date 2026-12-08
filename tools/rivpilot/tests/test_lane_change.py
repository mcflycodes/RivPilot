"""Real DesireHelper and ALC decisions; only parameter storage is replaced on the host."""
import csv
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, mock

from . import host_env
from openpilot.cereal import log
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
                         steeringTorque=torque, steeringPressed=abs(torque) > 1., steeringAngleDeg=0.,
                         leftBlindspot=False, rightBlindspot=False, brakePressed=False)


def step(dh, cs, frames=1, active=True, prob=1., edge=False):
  for _ in range(frames):
    dh.update(cs, active, prob, edge, edge)
  return dh.lane_change_state


def replay(name, cls=DesireHelper):
  dh = helper(cls=cls)
  starts = arms = 0
  for row in csv.DictReader((FIXTURES / f'{name}.csv').open()):
    values = {k: float(v) for k, v in row.items()}
    cs = SimpleNamespace(**{k: v for k, v in values.items() if k not in ('latActive', 'laneChangeProb', 'leftEdge', 'rightEdge')})
    old = dh.lane_change_state
    dh.update(cs, bool(values['latActive']), values['laneChangeProb'], bool(values['leftEdge']), bool(values['rightEdge']))
    starts += old != START and dh.lane_change_state == START
    arms += old != PRE and dh.lane_change_state == PRE
  return arms, starts


class TestLaneChange(TestCase):
  def test_deliberate_highway_both_directions(self):
    for brand in ('rivian', 'other'):
      for side, sign in [('left', 1), ('right', -1)]:
        dh = helper(brand=brand)
        cs = state(side)
        assert step(dh, cs) == PRE
        cs.steeringTorque = sign * (2.1 if brand == 'rivian' else 1.1)
        cs.steeringPressed = True
        assert step(dh, cs, 5) == PRE  # 0.25 seconds is too short.
        assert step(dh, cs) == START  # 0.30 seconds, not more than one model cycle late.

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
      dh, cs = helper(mode), state()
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
    assert replay('c4_turn') == (1, 0)
    assert replay('d8_first') == (1, 0)
    assert replay('d8_second') == (1, 0)

  def test_held_torque_requires_release(self):
    for side, sign in [('left', 1), ('right', -1)]:
      dh = helper()
      cs = state(side, 4 * sign)
      assert step(dh, cs, 40) == PRE
      cs.steeringTorque = 0.
      cs.steeringPressed = False
      step(dh, cs)
      cs.steeringTorque = 4 * sign
      cs.steeringPressed = True
      assert step(dh, cs, 6) == START

  def test_resting_and_short_pulses(self):
    for torque in (0.73, 1.21, 1.73, 2.0):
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
      assert step(dh, cs, 5) == PRE
      cs.steeringTorque, cs.steeringPressed = 0., False
      step(dh, cs)

  def test_obstacles_never_accept_or_queue_nudge(self):
    for side, sign in [('left', 1), ('right', -1)]:
      for block in ('edge', 'bsm'):
        dh, cs = helper(), state(side)
        step(dh, cs)
        cs.steeringTorque, cs.steeringPressed = 4 * sign, True
        cs.leftBlindspot = cs.rightBlindspot = block == 'bsm'
        assert step(dh, cs, 40, edge=block == 'edge') == PRE
        cs.leftBlindspot = cs.rightBlindspot = False
        assert step(dh, cs, 40) == PRE
        cs.steeringTorque, cs.steeringPressed = 0., False
        step(dh, cs)
        cs.steeringTorque, cs.steeringPressed = 4 * sign, True
        assert step(dh, cs, 6) == START

  def test_finish_abort_and_timeout_are_one_shot(self):
    for mode in range(7):
      for end in ('finish', 'timeout', 'counter', 'inactive', 'slow', 'signal', 'direction', 'hazards'):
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
        else:
          cs.leftBlinker = end == 'hazards'
          cs.rightBlinker = end != 'signal'
          step(dh, cs)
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

  def test_timer_modes_without_nudge(self):
    for mode in range(1, 7):
      dh, cs = helper(mode), state()
      assert step(dh, cs, 65) == START
      step(dh, cs, 11, prob=0.)
      assert step(dh, cs, 240) == OFF

  def test_pre_cancel_consumes_activation(self):
    dh, cs = helper(), state()
    step(dh, cs)
    step(dh, cs, active=False)
    assert step(dh, cs, 30) == OFF

  def test_off_unchanged_and_low_speed_turn_after_change(self):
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
    for name in ('c3_4', 'c9', 'd6_7', 'd10'):
      arms, starts = replay(name)
      assert arms <= 1, (name, arms, starts)
      assert starts <= 1, (name, arms, starts)
      assert starts == 0, (name, arms, starts)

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
      assert replay(name) == (1, 0)
