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
NUDGE_HOLD_TIME = 0.3  # Directional torque must persist, never a latched/queued nudge.
RIVIAN_NUDGE_TORQUE = 1.2  # Nm; provisional pending a labeled drive. Directional driver confirmation.
RIVIAN_NUDGE_HOLD_TIME = 0.1  # Two consecutive 20 Hz samples while signalled and clear.
RIVIAN_CONFIRM_COUNTER_TORQUE = 2.0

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
    self.prev_signal = False
    self.prev_lateral_active = False
    self.held_nudge = False
    self.car_brand = car_brand
    self.blinker_ready = True
    self.blinker_off_time = 0.0
    self.nudge_released = False
    self.nudge_time = 0.0
    self.previous_torque = None
    self.desire = log.Desire.none
    self.alc = AutoLaneChangeController(self)
    self.lane_turn_controller = LaneTurnController(self)
    self.lane_turn_direction = TurnDirection.none
    self.turn_frames = 0
    self.turn_repulse = 98

  @staticmethod
  def get_lane_change_direction(CS):
    return LaneChangeDirection.left if CS.leftBlinker else LaneChangeDirection.right

  def update(self, carstate, lateral_active, lane_change_prob, left_edge_detected=False, right_edge_detected=False, bsm_valid=False):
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

    starting = self.lane_change_state == LaneChangeState.laneChangeStarting
    # A tap's lamps can end before the manoeuvre. Keep the committed direction for
    # counter-torque detection; signal-off must neither reverse it nor cancel it.
    direction = self.lane_change_direction if starting else self.get_lane_change_direction(carstate)
    same_direction = one_blinker and direction == self.lane_change_direction
    directional_torque = carstate.steeringTorque * (1 if direction == LaneChangeDirection.left else -1)
    nudge_high = (directional_torque > RIVIAN_NUDGE_TORQUE if self.car_brand == "rivian" else
                  carstate.steeringPressed and directional_torque > 0)
    confirming = self.lane_change_state == LaneChangeState.preLaneChange
    counter_threshold = RIVIAN_CONFIRM_COUNTER_TORQUE if confirming and self.car_brand == "rivian" else 0.0
    counter_torque = carstate.steeringPressed and (starting or same_direction) and directional_torque < -counter_threshold
    early_held_start = starting and self.held_nudge and self.lane_change_timer + DT_MDL <= LANE_CHANGE_START_TIME + 1e-9
    turn_angle = self.car_brand == "rivian" and (confirming or early_held_start) and \
                 abs(carstate.steeringAngleDeg) > RIVIAN_LANE_CHANGE_MAX_ANGLE
    turn_or_brake = turn_angle or (confirming and
                                  (self.car_brand == "rivian" or self.alc.lane_change_set_timer == AutoLaneChangeMode.NUDGE) and
                                  carstate.brakePressed)

    # Lane turn controller update
    self.lane_turn_controller.update_lane_turn(blindspot_left=carstate.leftBlindspot, blindspot_right=carstate.rightBlindspot,
                                               left_blinker=carstate.leftBlinker, right_blinker=carstate.rightBlinker, v_ego=v_ego)
    self.lane_turn_direction = self.lane_turn_controller.get_turn_direction()

    if not lateral_active or self.lane_change_timer > LANE_CHANGE_TIME_MAX or self.alc.lane_change_set_timer == AutoLaneChangeMode.OFF or \
       (self.car_brand == "rivian" and not bsm_valid) or \
       (self.lane_change_state != LaneChangeState.off and
        ((not starting and not same_direction) or below_lane_change_speed or counter_torque or turn_or_brake)):
      self.lane_change_state = LaneChangeState.off
      self.lane_change_direction = LaneChangeDirection.none
      self.lane_change_timer = 0.0
    else:
      if self.lane_change_state == LaneChangeState.off and one_blinker and not self.prev_one_blinker and self.blinker_ready and not below_lane_change_speed:
        self.lane_change_state = LaneChangeState.preLaneChange
        self.lane_change_timer = 0.0
        self.blinker_ready = False  # Consume even a cancelled preLaneChange; only a fresh activation can retry.
        self.nudge_time = 0.0
        blindspot_at_onset = carstate.leftBlindspot if carstate.leftBlinker else carstate.rightBlindspot
        edge_at_onset = left_edge_detected if carstate.leftBlinker else right_edge_detected
        # Engagement with an existing signal is not a new held-nudge gesture.
        # A fresh nudge after engagement remains available through the release path.
        held_onset = self.prev_lateral_active and not self.prev_signal
        self.held_nudge = nudge_high
        self.nudge_released = not nudge_high or (held_onset and not blindspot_at_onset)
        # Preserve the existing fresh-rise sample credit; pre-held torque starts
        # at zero and must persist for the full hold interval after signal onset.
        if self.car_brand == "rivian" and self.previous_torque is not None:
          previous_directional = self.previous_torque * (1 if direction == LaneChangeDirection.left else -1)
          if nudge_high and previous_directional <= RIVIAN_NUDGE_TORQUE and not blindspot_at_onset:
            self.nudge_released = True
            self.held_nudge = False
            self.nudge_time = 0.0 if edge_at_onset else DT_MDL
        # Initialize lane change direction to prevent UI alert flicker
        self.lane_change_direction = self.get_lane_change_direction(carstate)

      elif self.lane_change_state == LaneChangeState.preLaneChange:
        # Update lane change direction
        self.lane_change_direction = self.get_lane_change_direction(carstate)

        if not nudge_high:
          self.held_nudge = False
          self.nudge_released = True
          self.nudge_time = 0.0
        elif self.nudge_released:
          self.nudge_time += DT_MDL
        hold_time = RIVIAN_NUDGE_HOLD_TIME if self.car_brand == "rivian" and not self.held_nudge else NUDGE_HOLD_TIME
        torque_applied = self.nudge_time >= hold_time

        blindspot_detected = ((carstate.leftBlindspot and self.lane_change_direction == LaneChangeDirection.left) or
                              (carstate.rightBlindspot and self.lane_change_direction == LaneChangeDirection.right))

        edge_detected = ((left_edge_detected and self.lane_change_direction == LaneChangeDirection.left) or
                         (right_edge_detected and self.lane_change_direction == LaneChangeDirection.right))

        self.alc.update_lane_change(blindspot_detected, edge_detected, carstate.brakePressed, torque_applied)

        if self.alc.lane_change_blocked:
          # Never carry torque duration across an obstacle. After an edge clears,
          # a held nudge may qualify using only newly measured clear-side samples.
          # Blind-spot clearance still requires release and a new nudge.
          self.nudge_released = self.nudge_released and not blindspot_detected
          self.nudge_time = 0.0

        # Rivian always requires the driver's nudge, including when a legacy timer
        # setting remains stored. A timeout is never steering consent.
        timer_allowed = self.car_brand != "rivian" and self.alc.auto_lane_change_allowed
        if (torque_applied or timer_allowed) and not self.alc.lane_change_blocked:
          self.lane_change_state = LaneChangeState.laneChangeStarting
          self.lane_change_timer = 0.0

      elif self.lane_change_state == LaneChangeState.laneChangeStarting:
        self.lane_change_timer += DT_MDL

        if lane_change_prob < 0.02 and self.lane_change_timer >= LANE_CHANGE_START_TIME:
          self.lane_change_timer = 0.0
          self.lane_change_state = LaneChangeState.off
          self.lane_change_direction = LaneChangeDirection.none

    self.prev_signal = one_blinker
    self.prev_lateral_active = lateral_active
    self.prev_one_blinker = one_blinker and lateral_active
    self.previous_torque = carstate.steeringTorque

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
