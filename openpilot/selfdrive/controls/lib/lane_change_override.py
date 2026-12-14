"""Rivian lane-change hand-back and measured-plan recovery, at 100 Hz."""
import math

import numpy as np

from openpilot.cereal import log, custom
from opendbc.car.structs import car
from opendbc.car.vehicle_model import VehicleModel
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import LaneCenteringController
from openpilot.sunnypilot.selfdrive.controls.lib.lateral_target import shaped_target
from openpilot.sunnypilot.selfdrive.controls.lib.rivian_offtrack import RivianOfftrack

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
# A pause ends only through a measured release: the lane-keeping plan (above) or the driver's own path
# (below). There is no release on age, at a stop, on a gear change or on an engagement edge: a stale
# command, unknown blind spots or an unfinished maneuver may outlive all of those.
DRIVER_AGREEMENT_FRAMES = 10  # Distinct 20 Hz model publications on which the resume command matches the driven path.
DRIVER_AGREEMENT_MIN_SPEED = 5.0  # m/s; below this the angle-derived curvature is noise and no lane change runs.
PAUSE_QUIET_TIME = 5.0  # s after which the pause shows as a small persistent indication instead of the orange prompt.
ESCALATION_MIN_SPEED = 2.5  # m/s; the siren needs a vehicle moving in Drive with valid speed, not a stop or creep.
HANDS_OFF_SAMPLES = 200
PAUSE_ESCALATION_SAMPLES = 300
# AlertManager keys the pause events as EventsSP names them; the enum values are integers.
PAUSE_ALERT_KEYS = {
  custom.OnroadEventSP.EventName.laneChangePaused: 'laneChangePaused/warning',
  custom.OnroadEventSP.EventName.laneChangePausedQuiet: 'laneChangePausedQuiet/warning',
  custom.OnroadEventSP.EventName.laneChangePausedTakeControl: 'laneChangePausedTakeControl/warning',
}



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


def published_shaping(sm):
  """controlsd's laneShaping, or None when the message is invalid or stale, or comes from a publisher without the
  field. Cap'n Proto reads an absent struct as all zeros, which would pass for 'centering off, off-track off'."""
  if not (sm.valid['carControlSP'] and sm.alive['carControlSP']):
    return None
  msg = sm['carControlSP']
  if not msg._has('laneShaping'):
    return None
  return msg.laneShaping


class PublishedShaping:
  """A Params-shaped view of the settings controlsd published, so the guard's controllers parse and clip them
  with their own get_params, exactly as controlsd's did."""
  FIELDS = ('centeringEnabled', 'offset', 'e2eAuthority', 'gain', 'deadband', 'singleLine', 'edgeLineDistance', 'laneLineDistance', 'offtrackGain')
  KEYS = {'LaneCenteringEnabled': 'centeringEnabled', 'LaneCenteringOffset': 'offset', 'LaneCenteringE2EAuthority': 'e2eAuthority',
          'LaneCenteringGain': 'gain', 'LaneCenteringDeadband': 'deadband', 'LaneCenteringSingleLine': 'singleLine',
          'LaneCenteringSingleLineEdgeDist': 'edgeLineDistance', 'LaneCenteringSingleLineLaneDist': 'laneLineDistance',
          'RivianOfftrackCompensationGain': 'offtrackGain'}

  def __init__(self):
    self.values = dict.fromkeys(self.FIELDS, 0.)

  @classmethod
  def snapshot(cls, shaping):
    if shaping is None:
      return None
    values = tuple(getattr(shaping, field) for field in cls.FIELDS)
    return values if all(math.isfinite(float(v)) for v in values) else None

  def load(self, shaping):
    self.values = {field: getattr(shaping, field) for field in self.FIELDS}

  def get_bool(self, key):
    if key == 'RivianOfftrackCompensationEnabled':
      return self.values['offtrackGain'] > 0.
    return bool(self.values[self.KEYS[key]])

  def get(self, key, return_default=False):
    return float(self.values[self.KEYS[key]])


class LaneChangeOverride:
  def __init__(self, CP=None):
    self.VM = VehicleModel(CP) if CP is not None else None
    # controlsd's own shaping of a selected command, configured only from the settings controlsd publishes as
    # in force for its next control update (carControlSP.laneShaping), never from this process's read of Params,
    # and held in the state controlsd's controllers have while lateral is off. Without CarParams (off-device)
    # the shaping is unavailable.
    self.published = PublishedShaping()
    self.lane_centering = LaneCenteringController(self.published)
    self.rivian_offtrack = RivianOfftrack(CP, self.published) if CP is not None else None
    self.shaping_snapshot = None
    self.resume_prev = None  # controlsd's previous target at the next frame: the accel-clamped measured curvature
    self.direction = log.LaneChangeDirection.none
    self.paused = False
    self.pause_reason: str | None = None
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
    self.agreement_frames = 0

  @property
  def pause_event(self):
    if not self.paused:
      return None
    # hands_off_samples only accrues while enabled and moving in Drive with valid speed, so the
    # siren cannot fire at a stop, creeping, in Park/Reverse, without a speed or when MADS is off.
    if self.pause_samples >= PAUSE_ESCALATION_SAMPLES and self.off_samples > 0 and self.hands_off_samples >= HANDS_OFF_SAMPLES:
      return custom.OnroadEventSP.EventName.laneChangePausedTakeControl
    if self.pause_samples * DT_CTRL >= PAUSE_QUIET_TIME:
      return custom.OnroadEventSP.EventName.laneChangePausedQuiet
    return custom.OnroadEventSP.EventName.laneChangePaused

  def _release(self):
    self.paused = False
    self.pause_reason = None
    self.direction = log.LaneChangeDirection.none
    self.release_samples = self.counter_samples = self.clear_frames = self.agreement_frames = 0
    self.takeover_armed = False
    self.pause_samples = self.hands_off_samples = 0

  def clear_inactive_alerts(self, manager):
    # AlertManager otherwise retains an alert's minimum display time (four seconds for the critical
    # one), even after the driver starts steering, the pause ends or the presentation changes.
    current = PAUSE_ALERT_KEYS[self.pause_event] if self.paused else None
    for alert in PAUSE_ALERT_KEYS.values():
      if alert != current:
        manager.alerts.pop(alert, None)
    if self.paused:
      manager.alerts.pop('laneChangeDataUnavailable/warning', None)

  def measured_curvature(self, cs, lp, lp_valid):
    """The curvature controlsd attributes to the current steering angle, with its VehicleModel, offset and roll.

    None unless the estimate is usable: the message must be fresh and valid, the payload must declare itself
    valid (paramsd reports that separately, from the steer ratio, stiffness, offset and roll ranges), and every
    input must be finite and plausible. A distorted model would make a false path agree with a false command."""
    if self.VM is None or not lp_valid or not lp.valid:
      return None
    if not (lp.steerRatioValid and lp.stiffnessFactorValid and lp.angleOffsetValid):
      return None
    inputs = (lp.steerRatio, lp.stiffnessFactor, lp.angleOffsetDeg, lp.roll, cs.steeringAngleDeg, cs.vEgo)
    if not all(math.isfinite(x) for x in inputs) or lp.steerRatio <= 0.1 or lp.stiffnessFactor <= 0.1:
      return None
    self.VM.update_params(lp.stiffnessFactor, lp.steerRatio)
    return -self.VM.calc_curvature(math.radians(cs.steeringAngleDeg - lp.angleOffsetDeg), cs.vEgo, lp.roll)

  def apply_shaping(self, shaping):
    """Take controlsd's published settings. None, or a value that is not finite, leaves the shaping unavailable.
    Returns True when the snapshot changed, so an agreement count built on other settings is discarded."""
    snapshot = PublishedShaping.snapshot(shaping) if self.rivian_offtrack is not None else None
    if snapshot is None:
      self.shaping_snapshot = None
      return False
    if snapshot == self.shaping_snapshot:
      return False
    self.shaping_snapshot = snapshot
    self.published.load(shaping)
    self.lane_centering.get_params()
    self.rivian_offtrack.get_params()
    return True

  def first_resume_target(self, command, model, cs, model_valid, roll):
    """The curvature controlsd would steer to on the first resumed frame, exactly as its pipeline produces it: the
    command through lane centering from its reset state (lateral off resets it every frame, as on any fresh
    engagement) and off-track compensation, by the code controlsd runs with the settings it published, then
    clip_curvature from the previous target controlsd carries while paused (the accel-clamped measured curvature
    of the previous frame). Returns (shaped, final, limited); (None, None, True) when the shaping or that history
    is unknown. Both the shaped target and the final one are held to the bound: the rate limit alone would make
    the final one agree with almost any command (at 25 m/s a frame may move 8e-5 1/m, 0.05 m/s^2), while the
    acceleration and curvature clamps can move the final one away from the driver's path."""
    if self.rivian_offtrack is None or self.shaping_snapshot is None or self.resume_prev is None:
      return None, None, True
    self.lane_centering.reset()
    shaped = shaped_target(command, self.lane_centering, self.rivian_offtrack, model, cs, True, model_valid)
    self.lane_centering.reset()
    final, limited = clip_curvature(cs.vEgo, self.resume_prev, shaped, roll)
    return shaped, final, limited

  def update_from_state(self, enabled, mads, cs, sm):
    lp_valid = sm.valid['vehicleParameters'] and sm.alive['vehicleParameters']
    lp = sm['vehicleParameters'] if lp_valid else None
    return self.update(
      mads.enabled if mads.enabled_toggle else enabled, cs, sm['modelV2'],
      sm.valid['modelV2'] and sm.alive['modelV2'] and sm.valid['modelDataV2SP'] and sm.alive['modelDataV2SP'],
      sm['modelDataV2SP'].laneTurnDirection != custom.ModelDataV2SP.TurnDirection.none,
      sm.logMonoTime['modelV2'],
      sm['lateralManeuverPlan'].desiredCurvature if sm.valid['lateralManeuverPlan'] else None,
      bsm_valid=bsm_data_valid(sm), wheel_touch=wheel_touch_active(sm),
      actual_curvature=self.measured_curvature(cs, lp, lp_valid),
      shaping=published_shaping(sm),
      roll=lp.roll if lp_valid else float('nan'))

  def update(self, enabled, cs, model, model_valid=True, turn_desire=False, model_id=None, commanded_curvature=None, bsm_valid=False, wheel_touch=False,
             actual_curvature=None, shaping=None, roll=0.):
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

      # Describe the original hand-back only. Prefer blind-spot information on simultaneous triggers.
      if self.paused and not was_paused:
        if not bsm_valid:
          self.pause_reason = 'bsm_unavailable'
        elif occupied:
          self.pause_reason = 'occupied'
        elif not enabled or reenabled:
          self.pause_reason = 'assist'
        elif opposed:
          self.pause_reason = 'countersteer'
        elif same_direction_takeover:
          self.pause_reason = 'strong_steering'

    signal_off = not cs.leftBlinker and not cs.rightBlinker
    self.off_samples = min(300, self.off_samples + 1) if signal_off else 0
    self.off_time = self.off_samples * DT_CTRL
    driver_released = not cs.steeringPressed and abs(cs.steeringTorque) < COUNTER_TORQUE
    hands_off = (driver_released and not wheel_touch and
                 abs(cs.steeringRateDeg) < MANUAL_STEERING_RATE)
    speed_valid = cs.canValid and math.isfinite(cs.vEgo)
    in_drive = cs.gearShifter == car.CarState.GearShifter.drive
    moving = speed_valid and not cs.standstill and cs.vEgo >= ESCALATION_MIN_SPEED and in_drive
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

    # The driver's own path as the reference, for roads without lane lines and hands that stay on the
    # wheel: the target controlsd would steer to on the first resumed frame (the maneuver plan when valid,
    # else the model action, shaped as controlsd shapes it) must be within the agreement bound of the
    # curvature it attributes to the current steering angle. Resuming then behaves as any fresh engagement,
    # with every limit intact, and starts within 0.3 m/s^2 of the driver's path; driver torque still
    # overrides. Both blind spots must be clear and known: after an interrupted change the vehicle may
    # sit between lanes, next to either.
    command = model.action.desiredCurvature if commanded_curvature is None else commanded_curvature
    settings_changed = self.apply_shaping(shaping)
    path_known = actual_curvature is not None and math.isfinite(actual_curvature) and math.isfinite(roll)
    if path_known and math.isfinite(command):
      shaped, final, limited = self.first_resume_target(command, model, cs, model_valid, roll)
    else:
      shaped, final, limited = None, None, True
    bound = MAX_COMMAND_ACCEL_ERROR / cs.vEgo ** 2 if speed_valid and cs.vEgo > 0. else 0.
    agreement = (maneuver_over and bsm_valid and not cs.leftBlindspot and not cs.rightBlindspot and
                 speed_valid and not cs.standstill and in_drive and cs.vEgo >= DRIVER_AGREEMENT_MIN_SPEED and
                 self.off_time >= BLINKER_OFF_TIME and shaped is not None and math.isfinite(shaped) and not limited and
                 abs(shaped - actual_curvature) <= bound and abs(final - actual_curvature) <= bound)
    # What controlsd carries into the next frame while paused: lateral off resets its target to the measured
    # curvature, through the same limits (prev == new, so only the acceleration and curvature clamps act).
    self.resume_prev = clip_curvature(cs.vEgo, actual_curvature, actual_curvature, roll)[0] if path_known and speed_valid else None
    if not agreement or settings_changed:
      self.agreement_frames = 0
    elif new_model:
      self.agreement_frames = min(DRIVER_AGREEMENT_FRAMES, self.agreement_frames + 1)
    driver_agreed = new_model and self.agreement_frames >= DRIVER_AGREEMENT_FRAMES

    if self.off_time >= BLINKER_OFF_TIME and not occupied and (measured or driver_agreed):
      self._release()
    return self.paused
