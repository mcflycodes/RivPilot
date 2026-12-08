"""Rivian lane-change hand-back and measured-plan recovery, at 100 Hz."""
import math

import numpy as np

from openpilot.cereal import log, custom
from openpilot.common.realtime import DT_CTRL

MANUAL_STEERING_RATE = 5.0  # deg/s; wheel motion prevents hands-off escalation.
COUNTER_TORQUE = 1.0
DRIVER_TAKEOVER_TORQUE = 2.5
NUDGE_RELEASE_TORQUE = 1.2
NUDGE_RELEASE_SAMPLES = 30
COUNTER_TORQUE_SAMPLES = 5
BLINKER_OFF_TIME = 1.0
PLAN_CLEAR_FRAMES = 10  # Distinct 20 Hz model publications, not repeated 100 Hz samples.
MAX_LATERAL_VELOCITY = 0.25  # m/s relative to the detected lane; a steady offset is allowed.
MAX_PLAN_ACCEL_ERROR = 0.3  # m/s^2 from path curvature relative to the detected lane.
MAX_COMMAND_ACCEL_ERROR = 0.3  # m/s^2 relative to detected lane curvature.
MIN_LANE_PROB = 0.5


def bsm_data_valid(sm):
  return sm.valid['carStateSP'] and sm.alive['carStateSP'] and sm['carStateSP'].bsmValid


def wheel_touch_active(sm):
  return (sm.valid['carStateSP'] and sm.alive['carStateSP'] and
          sm['carStateSP'].wheelTouchValid and sm['carStateSP'].wheelTouched)


def lane_change_data_event(cs, bsm_valid=False, paused=False):
  if not paused and not bsm_valid and cs.leftBlinker != cs.rightBlinker:
    return custom.OnroadEventSP.EventName.laneChangeDataUnavailable
  return None


def lane_keeping_plan(model, speed, commanded_curvature=None):
  """Fail closed on missing/uncertain geometry; a low desire probability alone is insufficient."""
  try:
    if not math.isfinite(speed) or not 0 <= speed <= 100:
      return False
    if len(model.laneLines) != 4 or len(model.laneLineProbs) != 4:
      return False
    if not all(math.isfinite(p) and MIN_LANE_PROB <= p <= 1 for p in (model.laneLineProbs[1], model.laneLineProbs[2])):
      return False
    horizon = max(20., 2. * speed)
    xs = np.linspace(0., horizon, 9)
    paths = []
    for line in (model.laneLines[1], model.laneLines[2], model.position):
      x, y = np.asarray(line.x), np.asarray(line.y)
      if len(x) < 3 or len(x) != len(y) or not np.isfinite(x).all() or not np.isfinite(y).all():
        return False
      if not np.all(np.diff(x) > 0) or x[0] > 0.5 or x[-1] < horizon:
        return False
      paths.append(np.interp(xs, x, y))
    left, right, path = paths
    width = right - left
    if not np.all((width >= 2.6) & (width <= 4.5)):
      return False
    centre = 0.5 * (left + right)
    offset = path - centre
    if np.any(np.abs(offset) > width / 2 - 1.08):
      return False
    relative_slope = np.gradient(offset, xs)
    velocity = max(speed, 5.)
    if np.max(np.abs(relative_slope)) * velocity > MAX_LATERAL_VELOCITY:
      return False
    if np.max(np.abs(np.gradient(relative_slope, xs))) * velocity ** 2 > MAX_PLAN_ACCEL_ERROR:
      return False
    # The vehicle must be inside the lane, not still straddling a boundary after
    # a model lane-line reassignment. 1.08 m is the existing vehicle edge margin.
    if abs(centre[0]) > width[0] / 2 - 1.08:
      return False
    # Compare the actuator plan with the lane bend, rather than requiring a
    # straight road. This also rejects a stale action with an otherwise clean path.
    near = xs <= max(10., speed)
    lane_curvature = 2. * float(np.polyfit(xs[near], centre[near], 2)[0])
    command = float(model.action.desiredCurvature if commanded_curvature is None else commanded_curvature)
    return bool(math.isfinite(command) and abs(command - lane_curvature) * max(speed, 5.) ** 2 <= MAX_COMMAND_ACCEL_ERROR)
  except (AttributeError, IndexError, TypeError, ValueError):
    return False


class LaneChangeOverride:
  def __init__(self):
    self.direction = log.LaneChangeDirection.none
    self.paused = False
    self.off_time = 0.0
    self.clear_frames = 0
    self.last_model_id = None
    self.release_samples = 0
    self.takeover_armed = False
    self.counter_samples = 0
    self.off_samples = 0
    self.was_enabled = None
    self.pause_samples = 0
    self.hands_off_samples = 0

  @property
  def pause_event(self):
    if not self.paused:
      return None
    return (custom.OnroadEventSP.EventName.laneChangePausedTakeControl
            if self.pause_samples >= 300 and self.off_samples > 0 and self.hands_off_samples >= 200 else
            custom.OnroadEventSP.EventName.laneChangePaused)

  def clear_inactive_alerts(self, manager):
    # AlertManager otherwise retains the critical alert's four-second minimum,
    # even after the driver starts steering or the plan recovers.
    if self.pause_event != custom.OnroadEventSP.EventName.laneChangePausedTakeControl:
      manager.alerts.pop('laneChangePausedTakeControl/warning', None)
    if self.paused:
      manager.alerts.pop('laneChangeDataUnavailable/warning', None)
    if not self.paused:
      manager.alerts.pop('laneChangePaused/warning', None)

  def update_from_state(self, enabled, mads, cs, sm):
    return self.update(
      mads.enabled if mads.enabled_toggle else enabled, cs, sm['modelV2'],
      sm.valid['modelV2'] and sm.alive['modelV2'] and sm.valid['modelDataV2SP'] and sm.alive['modelDataV2SP'],
      sm['modelDataV2SP'].laneTurnDirection != custom.ModelDataV2SP.TurnDirection.none,
      sm.logMonoTime['modelV2'],
      sm['lateralManeuverPlan'].desiredCurvature if sm.valid['lateralManeuverPlan'] else None,
      bsm_valid=bsm_data_valid(sm), wheel_touch=wheel_touch_active(sm))

  def update(self, enabled, cs, model, model_valid=True, turn_desire=False, model_id=None, commanded_curvature=None, bsm_valid=False, wheel_touch=False):
    was_paused = self.paused
    reenabled = enabled and self.was_enabled is False
    self.was_enabled = enabled
    changing = model.meta.laneChangeState in (log.LaneChangeState.laneChangeStarting,
                                              log.LaneChangeState.laneChangeFinishing)
    prob = model.meta.desireState
    desire_none = model.meta.laneChangeState == log.LaneChangeState.off and not turn_desire
    completed = (model_valid and desire_none and len(prob) > 4 and
                 math.isfinite(prob[3] + prob[4]) and prob[3] + prob[4] < 0.02)
    # Normal completion releases the maneuver guard before unrelated torque/BSM
    # can trigger it. Only paused/disengaged maneuvers need geometric recovery.
    if not self.paused and enabled and not reenabled and completed:
      self.direction = log.LaneChangeDirection.none
      self.release_samples = self.counter_samples = self.clear_frames = 0
      self.takeover_armed = False
    if changing and model_valid and self.direction == log.LaneChangeDirection.none:
      self.release_samples = self.counter_samples = self.clear_frames = 0
      self.takeover_armed = False
      self.direction = model.meta.laneChangeDirection
    if self.direction != log.LaneChangeDirection.none and not bsm_valid:
      self.paused = True

    # Disengagement cannot retract a model pulse. Preserve protection until the
    # same measured recovery checks pass, including pulses first seen disabled.
    if not enabled and self.direction != log.LaneChangeDirection.none:
      self.paused = True
    if reenabled and self.direction != log.LaneChangeDirection.none:
      self.paused = True

    new_model = model_id is not None and (self.last_model_id is None or model_id > self.last_model_id)
    if new_model:
      self.last_model_id = model_id
    elif model_id != self.last_model_id:
      model_valid = False
    occupied = False
    if self.direction != log.LaneChangeDirection.none:
      left = self.direction == log.LaneChangeDirection.left
      directional_torque = cs.steeringTorque * (1 if left else -1)
      self.release_samples = min(NUDGE_RELEASE_SAMPLES, self.release_samples + 1) if directional_torque < NUDGE_RELEASE_TORQUE else 0
      self.takeover_armed |= self.release_samples >= NUDGE_RELEASE_SAMPLES
      self.counter_samples = min(COUNTER_TORQUE_SAMPLES, self.counter_samples + 1) if directional_torque <= -COUNTER_TORQUE else 0
      opposed = self.counter_samples >= COUNTER_TORQUE_SAMPLES
      same_direction_takeover = self.takeover_armed and directional_torque >= DRIVER_TAKEOVER_TORQUE
      occupied = cs.leftBlindspot if left else cs.rightBlindspot
      if opposed or same_direction_takeover or occupied:
        self.paused = True
        self.clear_frames = 0

    signal_off = not cs.leftBlinker and not cs.rightBlinker
    self.off_samples = min(300, self.off_samples + 1) if signal_off else 0
    self.off_time = self.off_samples * DT_CTRL
    driver_released = not cs.steeringPressed and abs(cs.steeringTorque) < COUNTER_TORQUE
    hands_off = (driver_released and not wheel_touch and
                 abs(cs.steeringRateDeg) < MANUAL_STEERING_RATE)
    self.pause_samples = self.pause_samples + 1 if was_paused else 0
    self.hands_off_samples = min(200, self.hands_off_samples + 1) if self.paused and hands_off else 0
    if self.direction == log.LaneChangeDirection.none and not self.paused:
      self.clear_frames = 0
      return False
    desire_none = model.meta.laneChangeState == log.LaneChangeState.off and not turn_desire
    settled = (model_valid and bsm_valid and desire_none and len(prob) > 4 and
               math.isfinite(prob[3] + prob[4]) and prob[3] + prob[4] < 0.02 and
               driver_released and not occupied)
    if not settled:
      self.clear_frames = 0
    elif new_model:
      self.clear_frames = min(PLAN_CLEAR_FRAMES, self.clear_frames + 1) if lane_keeping_plan(model, cs.vEgo, commanded_curvature) else 0

    if new_model and self.off_time >= BLINKER_OFF_TIME and self.clear_frames >= PLAN_CLEAR_FRAMES:
      self.paused = False
      self.direction = log.LaneChangeDirection.none
      self.release_samples = self.counter_samples = 0
      self.takeover_armed = False
      self.pause_samples = self.hands_off_samples = 0
    return self.paused
