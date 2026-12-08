from openpilot.cereal import log, custom
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeController, AutoLaneChangeMode
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import LaneTurnController

LaneChangeState = log.LaneChangeState
LaneChangeDirection = log.LaneChangeDirection
TurnDirection = custom.ModelDataV2SP.TurnDirection

LANE_CHANGE_SPEED_MIN = 20 * CV.MPH_TO_MS
LANE_CHANGE_TIME_MAX = 10.
LANE_CHANGE_START_TIME = 0.5
BLINKER_REARM_TIME = 1.0  # Both signals continuously off; brief gaps do not authorize another attempt.
NUDGE_HOLD_TIME = 0.3  # Fresh directional torque must persist, never a latched/queued nudge.
RIVIAN_NUDGE_TORQUE = 2.0  # Nm; archive derivation and limitations: docs/LANE_CHANGE.md.

RIVIAN_LANE_CHANGE_MAX_ANGLE = 15.0  # Degrees at the wheel; reject a hand turn before confirming.

TURN_DESIRES = {
  TurnDirection.none: log.Desire.none,
  TurnDirection.turnLeft: log.Desire.turnLeft,
  TurnDirection.turnRight: log.Desire.turnRight,
}

class DesireHelper:
  def __init__(self, car_brand=""):
    self.lane_change_state = LaneChangeState.off
    self.lane_change_direction = LaneChangeDirection.none
    self.lane_change_timer = 0.0
    self.prev_one_blinker = False
    self.car_brand = car_brand
    self.blinker_ready = True
    self.blinker_off_time = 0.0
    self.nudge_released = False
    self.nudge_time = 0.0
    self.desire = log.Desire.none
    self.alc = AutoLaneChangeController(self)
    self.lane_turn_controller = LaneTurnController(self)
    self.lane_turn_direction = TurnDirection.none
    self.turn_frames = 0
    self.turn_repulse = 98

  @staticmethod
  def get_lane_change_direction(CS):
    return LaneChangeDirection.left if CS.leftBlinker else LaneChangeDirection.right

  def update(self, carstate, lateral_active, lane_change_prob, left_edge_detected=False, right_edge_detected=False):
    self.alc.update_params()
    self.lane_turn_controller.update_params()
    v_ego = carstate.vEgo
    one_blinker = carstate.leftBlinker != carstate.rightBlinker
    below_lane_change_speed = v_ego < LANE_CHANGE_SPEED_MIN

    if not carstate.leftBlinker and not carstate.rightBlinker:
      self.blinker_off_time += DT_MDL
      if self.blinker_off_time >= BLINKER_REARM_TIME:
        self.blinker_ready = True
    else:
      self.blinker_off_time = 0.0

    direction = self.get_lane_change_direction(carstate)
    same_direction = one_blinker and direction == self.lane_change_direction
    directional_torque = carstate.steeringTorque * (1 if direction == LaneChangeDirection.left else -1)
    nudge_high = (directional_torque > RIVIAN_NUDGE_TORQUE if self.car_brand == "rivian" else
                  carstate.steeringPressed and directional_torque > 0)
    confirming = self.lane_change_state == LaneChangeState.preLaneChange
    counter_threshold = RIVIAN_NUDGE_TORQUE if confirming and self.car_brand == "rivian" else 0.0
    counter_torque = carstate.steeringPressed and same_direction and directional_torque < -counter_threshold
    turn_or_brake = confirming and ((self.car_brand == "rivian" and abs(carstate.steeringAngleDeg) > RIVIAN_LANE_CHANGE_MAX_ANGLE) or
                                   (self.alc.lane_change_set_timer == AutoLaneChangeMode.NUDGE and carstate.brakePressed))

    # Lane turn controller update
    self.lane_turn_controller.update_lane_turn(blindspot_left=carstate.leftBlindspot, blindspot_right=carstate.rightBlindspot,
                                               left_blinker=carstate.leftBlinker, right_blinker=carstate.rightBlinker, v_ego=v_ego)
    self.lane_turn_direction = self.lane_turn_controller.get_turn_direction()

    if not lateral_active or self.lane_change_timer > LANE_CHANGE_TIME_MAX or self.alc.lane_change_set_timer == AutoLaneChangeMode.OFF or \
       (self.lane_change_state != LaneChangeState.off and (not same_direction or below_lane_change_speed or counter_torque or turn_or_brake)):
      self.lane_change_state = LaneChangeState.off
      self.lane_change_direction = LaneChangeDirection.none
      self.lane_change_timer = 0.0
    else:
      if self.lane_change_state == LaneChangeState.off and one_blinker and not self.prev_one_blinker and self.blinker_ready and not below_lane_change_speed:
        self.lane_change_state = LaneChangeState.preLaneChange
        self.lane_change_timer = 0.0
        self.blinker_ready = False  # Consume even a cancelled preLaneChange; only a fresh activation can retry.
        self.nudge_released = not nudge_high
        self.nudge_time = 0.0
        # Initialize lane change direction to prevent UI alert flicker
        self.lane_change_direction = self.get_lane_change_direction(carstate)

      elif self.lane_change_state == LaneChangeState.preLaneChange:
        # Update lane change direction
        self.lane_change_direction = self.get_lane_change_direction(carstate)

        if not nudge_high:
          self.nudge_released = True
          self.nudge_time = 0.0
        elif self.nudge_released:
          self.nudge_time += DT_MDL
        torque_applied = self.nudge_time >= NUDGE_HOLD_TIME

        blindspot_detected = ((carstate.leftBlindspot and self.lane_change_direction == LaneChangeDirection.left) or
                              (carstate.rightBlindspot and self.lane_change_direction == LaneChangeDirection.right))

        edge_detected = ((left_edge_detected and self.lane_change_direction == LaneChangeDirection.left) or
                         (right_edge_detected and self.lane_change_direction == LaneChangeDirection.right))

        self.alc.update_lane_change(blindspot_detected, edge_detected, carstate.brakePressed, torque_applied)

        if self.alc.lane_change_blocked:
          # Do not queue driver intent behind an obstacle; require release and another nudge.
          self.nudge_released = False
          self.nudge_time = 0.0

        if (torque_applied or self.alc.auto_lane_change_allowed) and not self.alc.lane_change_blocked:
          self.lane_change_state = LaneChangeState.laneChangeStarting
          self.lane_change_timer = 0.0

      elif self.lane_change_state == LaneChangeState.laneChangeStarting:
        self.lane_change_timer += DT_MDL

        if lane_change_prob < 0.02 and self.lane_change_timer >= LANE_CHANGE_START_TIME:
          self.lane_change_timer = 0.0
          self.lane_change_state = LaneChangeState.off
          self.lane_change_direction = LaneChangeDirection.none

    self.prev_one_blinker = one_blinker and lateral_active

    if self.lane_turn_direction != TurnDirection.none:
      self.turn_frames += 1
      self.desire = TURN_DESIRES[self.lane_turn_direction] if self.turn_frames % self.turn_repulse else log.Desire.none
    else:
      self.turn_frames = 0
      self.desire = log.Desire.none
      if self.lane_change_state == LaneChangeState.laneChangeStarting:
        if self.lane_change_direction == LaneChangeDirection.left:
          self.desire = log.Desire.laneChangeLeft
        elif self.lane_change_direction == LaneChangeDirection.right:
          self.desire = log.Desire.laneChangeRight

    self.alc.update_state()
