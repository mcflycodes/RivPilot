"""Rivian lane-change hand-back and measured-plan recovery, at 100 Hz."""
import math

import numpy as np

from openpilot.cereal import log, custom
from opendbc.car.structs import car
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
# A pause the measured path cannot clear (no lane lines, a stop, a driver who keeps steering because
# lateral is held off) must still end. Every end below keeps the lamps-off and clear-blind-spot gates.
PAUSE_RECOVERY_TIME = 5.0  # s paused: the interrupted maneuver is over once the model no longer predicts it.
PAUSE_TIME_MAX = 30.0  # s paused: the end no longer waits for the model (stale, invalid or still predicting).
STANDSTILL_RELEASE_TIME = 1.0  # s of confirmed standstill: nothing is mid-maneuver at a stop.
ESCALATION_MIN_SPEED = 2.5  # m/s; the siren needs a vehicle moving in Drive with valid speed, not a stop or creep.
HANDS_OFF_SAMPLES = 200
PAUSE_ESCALATION_SAMPLES = 300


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
    if not math.isfinite(speed) or not -0.5 <= speed <= 100:
      return False
    speed = max(speed, 0.)  # A stopped vehicle's filtered speed sits a few mm/s either side of zero.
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
    self.standstill_samples = 0

  @property
  def pause_event(self):
    if not self.paused:
      return None
    # hands_off_samples only accrues while enabled and moving in Drive with valid speed, so the
    # siren cannot fire at a stop, creeping, in Park/Reverse, without a speed or when MADS is off.
    return (custom.OnroadEventSP.EventName.laneChangePausedTakeControl
            if self.pause_samples >= PAUSE_ESCALATION_SAMPLES and self.off_samples > 0 and self.hands_off_samples >= HANDS_OFF_SAMPLES else
            custom.OnroadEventSP.EventName.laneChangePaused)

  def _release(self):
    self.paused = False
    self.direction = log.LaneChangeDirection.none
    self.release_samples = self.counter_samples = self.clear_frames = 0
    self.takeover_armed = False
    self.pause_samples = self.hands_off_samples = 0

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
    desire_none = model.meta.laneChangeState == log.LaneChangeState.off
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
    speed_valid = cs.canValid and math.isfinite(cs.vEgo)
    stopped = speed_valid and cs.standstill
    parked = cs.gearShifter in (car.CarState.GearShifter.park, car.CarState.GearShifter.reverse)
    moving = (speed_valid and not cs.standstill and cs.vEgo >= ESCALATION_MIN_SPEED and
              cs.gearShifter == car.CarState.GearShifter.drive)
    self.standstill_samples = min(int(STANDSTILL_RELEASE_TIME / DT_CTRL), self.standstill_samples + 1) if stopped else 0
    self.pause_samples = self.pause_samples + 1 if was_paused else 0
    # Reset, not suspended, at a stop: moving off again needs a fresh two seconds without hands.
    self.hands_off_samples = (min(HANDS_OFF_SAMPLES, self.hands_off_samples + 1)
                              if self.paused and hands_off and enabled and moving else 0)
    if self.direction == log.LaneChangeDirection.none and not self.paused:
      self.clear_frames = 0
      return False
    desire_none = model.meta.laneChangeState == log.LaneChangeState.off and not turn_desire
    maneuver_over = (model_valid and desire_none and len(prob) > 4 and
                     math.isfinite(prob[3] + prob[4]) and prob[3] + prob[4] < 0.02)
    settled = maneuver_over and bsm_valid and driver_released and not occupied
    if not settled:
      self.clear_frames = 0
    elif new_model:
      self.clear_frames = min(PLAN_CLEAR_FRAMES, self.clear_frames + 1) if lane_keeping_plan(model, cs.vEgo, commanded_curvature) else 0

    measured = new_model and self.clear_frames >= PLAN_CLEAR_FRAMES
    # Bounded ends. Lateral is held off while paused, so the driver must steer, which the measured
    # path reads as "not released"; roads without lane lines and stops never satisfy its geometry.
    # The lane change itself cannot restart: the helper is off while lateral is inactive.
    pause_age = self.pause_samples * DT_CTRL
    custody = pause_age >= PAUSE_RECOVERY_TIME and maneuver_over
    # A fresh model that still predicts the change keeps a stop paused; a stale or invalid one cannot.
    standstill = self.standstill_samples * DT_CTRL >= STANDSTILL_RELEASE_TIME and (maneuver_over or not model_valid)
    cycled = reenabled and maneuver_over  # A deliberate MADS off/on with the lamps off, once the pulse is gone.
    capped = pause_age >= PAUSE_TIME_MAX
    escapable = custody or standstill or cycled or capped
    lamps_clear = self.off_time >= BLINKER_OFF_TIME and not occupied
    if parked or (lamps_clear and (measured or escapable)):
      self._release()
    return self.paused
