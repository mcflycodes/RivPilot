from opendbc.car.structs import car
from openpilot.cereal import log, custom, messaging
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
LANE_CHANGE_NUDGE_TORQUE = 0.8  # Nm torsion bar torque for Rivian lane changes

TURN_DESIRES = {
  TurnDirection.none: log.Desire.none,
  TurnDirection.turnLeft: log.Desire.turnLeft,
  TurnDirection.turnRight: log.Desire.turnRight,
}

class DesireHelper:
  def __init__(self):
    self.lane_change_state = LaneChangeState.off
    self.lane_change_direction = LaneChangeDirection.none
    self.lane_change_timer = 0.0
    self._lc_started_this_blinker = False
    self._lc_torque_applied_now = False
    self.prev_one_blinker = False
    self.prev_steering_pressed = False
    self.steering_pressed = False
    self._lc_nudge_cnt = 0
    self._lc_nudge_pressed = False
    self._lc_nudge_side = 0
    self._lc_nudge_release_cnt = 0
    self._lc_nudge_requires_release = False
    self.desire = log.Desire.none
    self.alc = AutoLaneChangeController(self)
    # Both model processes already wait for CarParams before creating DesireHelper.
    car_params = self.alc.params.get("CarParams")
    self._rivian = bool(car_params and messaging.log_from_bytes(car_params, car.CarParams).brand == "rivian")
    self.lane_turn_controller = LaneTurnController(self)
    self.lane_turn_direction = TurnDirection.none
    self.turn_frames = 0
    self.turn_repulse = 98

  @staticmethod
  def get_lane_change_direction(CS):
    return LaneChangeDirection.left if CS.leftBlinker else LaneChangeDirection.right

  def road_edge_lane_change_blocks(self, left_edge: bool, right_edge: bool) -> tuple[bool, bool]:
    # The published edge-block fields drive the selfdrived warning. Control uses the raw RELC edges passed to update().
    show_edge_block = (self.alc.lane_change_set_timer not in (AutoLaneChangeMode.OFF, AutoLaneChangeMode.NUDGE) and
                       self.lane_change_state == LaneChangeState.preLaneChange and
                       not self._lc_started_this_blinker and not self._lc_torque_applied_now)
    return bool(left_edge and show_edge_block), bool(right_edge and show_edge_block)

  def _update_rivian_nudge(self, torque: float, lateral_active: bool) -> None:
    side = int(torque > LANE_CHANGE_NUDGE_TORQUE) - int(torque < -LANE_CHANGE_NUDGE_TORQUE)
    self._lc_nudge_release_cnt = 0 if side else min(2, self._lc_nudge_release_cnt + 1)
    if self._lc_nudge_release_cnt == 2:
      self._lc_nudge_pressed = False
      self._lc_nudge_requires_release = False

    if not lateral_active:
      # A press carried into lateral engagement must be released for two samples.
      if side:
        self._lc_nudge_requires_release = True
      self._lc_nudge_cnt = 0
      self._lc_nudge_side = 0
      self._lc_nudge_pressed = False
    elif not side:
      self._lc_nudge_cnt = 0
    elif side != self._lc_nudge_side:
      # A direction change needs two fresh samples on the new side.
      self._lc_nudge_side = side
      self._lc_nudge_cnt = 1
      self._lc_nudge_pressed = False
    else:
      self._lc_nudge_cnt = min(2, self._lc_nudge_cnt + 1)
      if self._lc_nudge_cnt == 2 and not self._lc_nudge_requires_release:
        self._lc_nudge_pressed = True

  def update(self, carstate, lateral_active, lane_change_prob, left_edge_detected=False, right_edge_detected=False):
    self.alc.update_params()
    self.lane_turn_controller.update_params()
    v_ego = carstate.vEgo
    one_blinker = carstate.leftBlinker != carstate.rightBlinker
    below_lane_change_speed = v_ego < LANE_CHANGE_SPEED_MIN

    # only count steering presses that start after engaging
    self.steering_pressed = lateral_active and carstate.steeringPressed and (self.steering_pressed or not self.prev_steering_pressed)
    self.prev_steering_pressed = carstate.steeringPressed

    if self._rivian:
      self._update_rivian_nudge(carstate.steeringTorque, lateral_active)
    else:
      self._lc_nudge_pressed = self.steering_pressed

    # Require torque in the requested direction even during the release debounce.
    nudge_threshold = LANE_CHANGE_NUDGE_TORQUE if self._rivian else 0.0
    nudge_left = self._lc_nudge_pressed and carstate.steeringTorque > nudge_threshold
    nudge_right = self._lc_nudge_pressed and carstate.steeringTorque < -nudge_threshold

    # Lane turn controller update
    self.lane_turn_controller.update_lane_turn(blindspot_left=carstate.leftBlindspot, blindspot_right=carstate.rightBlindspot,
                                               left_blinker=carstate.leftBlinker, right_blinker=carstate.rightBlinker, v_ego=v_ego)
    self.lane_turn_direction = self.lane_turn_controller.get_turn_direction()

    if not lateral_active or self.lane_change_timer > LANE_CHANGE_TIME_MAX or self.alc.lane_change_set_timer == AutoLaneChangeMode.OFF:
      self.lane_change_state = LaneChangeState.off
      self.lane_change_direction = LaneChangeDirection.none
      self.lane_change_timer = 0.0
    else:
      if self.lane_change_state == LaneChangeState.off and one_blinker and not self.prev_one_blinker and not below_lane_change_speed:
        self.lane_change_state = LaneChangeState.preLaneChange
        self.lane_change_timer = 0.0
        # Initialize lane change direction to prevent UI alert flicker
        self.lane_change_direction = self.get_lane_change_direction(carstate)

      elif self.lane_change_state == LaneChangeState.preLaneChange:
        # Update lane change direction
        self.lane_change_direction = self.get_lane_change_direction(carstate)

        torque_applied = ((nudge_left and self.lane_change_direction == LaneChangeDirection.left) or
                          (nudge_right and self.lane_change_direction == LaneChangeDirection.right))

        blindspot_detected = ((carstate.leftBlindspot and self.lane_change_direction == LaneChangeDirection.left) or
                              (carstate.rightBlindspot and self.lane_change_direction == LaneChangeDirection.right))

        edge_detected = ((left_edge_detected and self.lane_change_direction == LaneChangeDirection.left) or
                         (right_edge_detected and self.lane_change_direction == LaneChangeDirection.right))

        self.alc.update_lane_change(blindspot_detected, edge_detected, carstate.brakePressed, torque_applied)

        if not one_blinker or below_lane_change_speed:
          self.lane_change_state = LaneChangeState.off
          self.lane_change_direction = LaneChangeDirection.none
          self.lane_change_timer = 0.0
        elif (torque_applied or self.alc.auto_lane_change_allowed) and not self.alc.lane_change_blocked:
          self.lane_change_state = LaneChangeState.laneChangeStarting
          self.lane_change_timer = 0.0

      elif self.lane_change_state == LaneChangeState.laneChangeStarting:
        self.lane_change_timer += DT_MDL

        if lane_change_prob < 0.02 and self.lane_change_timer >= LANE_CHANGE_START_TIME:
          self.lane_change_timer = 0.0
          if one_blinker:
            self.lane_change_state = LaneChangeState.preLaneChange
            self.lane_change_direction = self.get_lane_change_direction(carstate)
          else:
            self.lane_change_state = LaneChangeState.off
            self.lane_change_direction = LaneChangeDirection.none

    # Use the final direction so a nudge can suppress the warning on the frame preLaneChange is entered.
    self._lc_torque_applied_now = ((nudge_left and self.lane_change_direction == LaneChangeDirection.left) or
                                   (nudge_right and self.lane_change_direction == LaneChangeDirection.right))

    # The turn signal can stay on after the lane change returns to preLaneChange.
    if not one_blinker or not lateral_active:
      self._lc_started_this_blinker = False
    elif self.lane_change_state in (LaneChangeState.laneChangeStarting, LaneChangeState.laneChangeFinishing):
      self._lc_started_this_blinker = True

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
