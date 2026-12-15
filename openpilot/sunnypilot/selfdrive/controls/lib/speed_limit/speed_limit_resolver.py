"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

import openpilot.cereal.messaging as messaging
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.common.gps import get_gps_location_service
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD
from openpilot.sunnypilot.selfdrive.controls.lib.personality import Personality, SPEED_OFFSET_PERCENT, personality_index
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import LIMIT_ADAPT_ACC
from openpilot.sunnypilot.exception_guard import log_exception
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import camera_priority
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode, Policy, OffsetType
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import LIMIT_MIN_SPEED
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import bounded_param, finite  # device-patch sla-safety
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import HOLD, message_is_live, solution_is_unexpired  # device-patch sla-safety
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import road_identity

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source

ALL_SOURCES = tuple(SpeedLimitSource.schema.enumerants.values())


def effective_offset_value(offset_type, offset_value, personality_offset, personality):
  """Shared live and shadow offset; an unknown profile never authorizes overage."""
  if personality_offset and offset_type == OffsetType.percentage:
    return SPEED_OFFSET_PERCENT.get(personality_index(personality), 0)
  return offset_value


class SpeedLimitResolver:
  limit_solutions: dict[custom.LongitudinalPlanSP.SpeedLimit.Source, float]
  distance_solutions: dict[custom.LongitudinalPlanSP.SpeedLimit.Source, float]
  v_ego: float
  speed_limit: float
  speed_limit_last: float
  speed_limit_final: float
  speed_limit_final_last: float
  distance: float
  source: custom.LongitudinalPlanSP.SpeedLimit.Source
  speed_limit_offset: float

  def __init__(self, *, rivian_map_only=False):
    # The supported Rivian ignores the stored policy. Outside Assist mode it is map only; in Assist mode the camera
    # sign reading outranks the map through the camera_priority arbiter (owner decision, 2026-12-15).
    self.rivian_map_only = rivian_map_only
    self.params = Params()
    self.frame = -1
    self.camera_priority = camera_priority.CameraPriority() if rivian_map_only else None
    self.camera_priority_active = False
    self._update_camera_priority_params()

    self._gps_location_service = get_gps_location_service(self.params)
    self.limit_solutions = {}  # Store for speed limit solutions from different sources
    self.distance_solutions = {}  # Store for distance to current speed limit start for different sources

    self.policy = bounded_param(self.params, "SpeedLimitPolicy", 0, 4, 4)  # device-patch sla-safety
    self._policy_to_sources_map = {
      Policy.car_state_only: [SpeedLimitSource.car],
      Policy.map_data_only: [SpeedLimitSource.map],
      Policy.car_state_priority: [SpeedLimitSource.car, SpeedLimitSource.map],
      Policy.map_data_priority: [SpeedLimitSource.map, SpeedLimitSource.car],
      Policy.combined: [SpeedLimitSource.car, SpeedLimitSource.map],
    }
    self.source = SpeedLimitSource.none
    for source in ALL_SOURCES:
      self._reset_limit_sources(source)

    self.is_metric = self.params.get_bool("IsMetric")
    self.offset_type = bounded_param(self.params, "SpeedLimitOffsetType", 0, 2, 0)  # device-patch sla-safety
    self.offset_value = bounded_param(self.params, "SpeedLimitValueOffset", -30, 30, 0)  # device-patch sla-safety

    self.personality_offset = self.params.get_bool("RivPilotPersonalitySpeedOffset")
    self.personality = Personality.standard

    self.speed_limit = 0.
    self.speed_limit_last = 0.
    self.speed_limit_final = 0.
    self.speed_limit_final_last = 0.
    self.speed_limit_offset = 0.

  def update_speed_limit_states(self) -> None:
    self.speed_limit_final = self._offset_target(self.speed_limit)

    if self.speed_limit > 0.:
      self.speed_limit_last = self.speed_limit
      self.speed_limit_final_last = self.speed_limit_final

  @property
  def speed_limit_valid(self) -> bool:
    return self.speed_limit > 0.

  @property
  def speed_limit_last_valid(self) -> bool:
    return self.speed_limit_last > 0.

  def _update_camera_priority_params(self) -> None:
    if getattr(self, "camera_priority", None) is None:
      return
    self.camera_priority_active = self.params.get("SpeedLimitMode", return_default=True) == Mode.assist

  @property
  def raising_sources(self) -> tuple:
    """Sources whose qualified limit may replace the retained cap (FreshLimit.may_raise): the map, and under camera
    priority the camera reading the arbiter accepted, published as the car source."""
    if getattr(self, "camera_priority_active", False):
      return SpeedLimitSource.map, SpeedLimitSource.car
    return (SpeedLimitSource.map,)

  @property
  def quiet_loss(self) -> bool:
    """Losing the camera's limit to its natural lapse (a reading goes to "none" about 20 s after every sign) is shown
    once without a chime. False once any camera fault has been seen since the camera's answer last stood for the
    qualification time without one (camera_priority.py, invariant I4): that loss is data loss."""
    arbiter = getattr(self, "camera_priority", None)
    return bool(getattr(self, "camera_priority_active", False)) and arbiter is not None and not arbiter.fault_in_episode

  def update_params(self):
    if self.frame % int(PARAMS_UPDATE_PERIOD / DT_MDL) == 0:
      self._update_camera_priority_params()
      self.personality_offset = self.params.get_bool("RivPilotPersonalitySpeedOffset")
      self.policy = bounded_param(self.params, "SpeedLimitPolicy", 0, 4, 4)  # device-patch sla-safety
      self.is_metric = self.params.get_bool("IsMetric")
      self.offset_type = bounded_param(self.params, "SpeedLimitOffsetType", 0, 2, 0)  # device-patch sla-safety
      self.offset_value = bounded_param(self.params, "SpeedLimitValueOffset", -30, 30, 0)  # device-patch sla-safety

  def _get_speed_limit_offset(self, speed_limit=None) -> float:
    if self.offset_type == OffsetType.off:
      return 0
    elif self.offset_type == OffsetType.fixed:
      return float(self.offset_value * (CV.KPH_TO_MS if self.is_metric else CV.MPH_TO_MS))
    elif self.offset_type == OffsetType.percentage:
      value = effective_offset_value(self.offset_type, self.offset_value, getattr(self, "personality_offset", False),
                                     getattr(self, "personality", -1))
      return float(value * 0.01 * (self.speed_limit if speed_limit is None else speed_limit))
    else:
      raise NotImplementedError("Offset not supported")

  def _offset_target(self, sign: float) -> float:
    # An offset may lower a sign, but may never turn SLA into a stop controller.
    return max(min(sign, LIMIT_MIN_SPEED), sign + self._get_speed_limit_offset(sign)) if sign > 0. else 0.

  def _reset_limit_sources(self, source: custom.LongitudinalPlanSP.SpeedLimit.Source) -> None:
    self.limit_solutions[source] = 0.
    self.distance_solutions[source] = 0.

  def _get_from_car_state(self, sm: messaging.SubMaster) -> None:
    self._reset_limit_sources(SpeedLimitSource.car)
    # device-patch sla-safety: an invalid numeric/envelope never competes with a live source.
    value = finite(sm['carStateSP'].speedLimit)
    self.limit_solutions[SpeedLimitSource.car] = value if 0. < value < 255. / 3.6 and message_is_live(sm, "carStateSP", time.monotonic()) else 0.
    self.distance_solutions[SpeedLimitSource.car] = 0.

  def _get_from_map_data(self, sm: messaging.SubMaster) -> None:
    self._reset_limit_sources(SpeedLimitSource.map)
    self.map_current_limit = 0.
    self.map_next = 0., 0.  # the map's next limit and the distance to it
    self.map_ahead = 0., 0.  # the same, once within anticipation distance of it
    self._process_map_data(sm)

  def _process_map_data(self, sm: messaging.SubMaster) -> None:
    gps_data = sm[self._gps_location_service]
    map_data = sm['liveMapDataSP']

    # device-patch sla-safety: select only usable envelopes; stale map bytes must not shadow car limits.
    now = time.monotonic()
    if not (message_is_live(sm, "liveMapDataSP", now) and solution_is_unexpired(sm, now)
            and message_is_live(sm, self._gps_location_service, now, 3.) and gps_data.hasFix):
      return
    speed_limit = finite(map_data.speedLimit) if map_data.speedLimitValid else 0.
    next_speed_limit = finite(map_data.speedLimitAhead) if map_data.speedLimitAheadValid else 0.
    speed_limit = speed_limit if 0. < speed_limit < 255. / 3.6 else 0.
    next_speed_limit = next_speed_limit if 0. < next_speed_limit < 255. / 3.6 else 0.

    self.map_current_limit = speed_limit  # where the car is, before any anticipation of a lower limit ahead
    self._calculate_map_data_limits(sm, speed_limit, next_speed_limit)

  def _calculate_map_data_limits(self, sm: messaging.SubMaster, speed_limit: float, next_speed_limit: float) -> None:
    map_data = sm['liveMapDataSP']

    distance_since_fix = self.v_ego * max(0., time.monotonic() - sm.recv_time[self._gps_location_service])  # device-patch sla-safety
    distance_to_speed_limit_ahead = max(0., map_data.speedLimitAheadDistance - distance_since_fix)

    self.limit_solutions[SpeedLimitSource.map] = speed_limit
    self.distance_solutions[SpeedLimitSource.map] = 0.

    # Anticipate only a lower sign, using the offset target and enough distance to
    # qualify it before braking must start. Never authorize an increase before its sign.
    ahead_target = self._offset_target(next_speed_limit)
    if next_speed_limit > 0.:
      self.map_next = next_speed_limit, distance_to_speed_limit_ahead
    if 0. < next_speed_limit and ahead_target < self.v_ego:
      braking_distance = max(0., (ahead_target ** 2 - self.v_ego ** 2) / (2. * LIMIT_ADAPT_ACC))
      if distance_to_speed_limit_ahead <= braking_distance + self.v_ego * HOLD:
        # Camera priority compares this with the camera reading in force (camera_priority.py); the map's own
        # anticipation, below, only ever compares it with the map's current limit.
        self.map_ahead = next_speed_limit, distance_to_speed_limit_ahead
        if next_speed_limit < (speed_limit if speed_limit > 0. else self.v_ego):
          self.limit_solutions[SpeedLimitSource.map] = next_speed_limit
          self.distance_solutions[SpeedLimitSource.map] = distance_to_speed_limit_ahead

  def _get_source_solution_according_to_policy(self) -> custom.LongitudinalPlanSP.SpeedLimit.Source:
    if self.rivian_map_only:
      return SpeedLimitSource.map if self.limit_solutions[SpeedLimitSource.map] > 0. else SpeedLimitSource.none
    sources_for_policy = self._policy_to_sources_map[Policy(self.policy)]

    if Policy(self.policy) != Policy.combined:
      # They are ordered in the order of preference, so we pick the first that's non-zero
      for source in sources_for_policy:
        if self.limit_solutions[source] > 0.:
          return source
      return SpeedLimitSource.none

    sources_with_limits = [(s, limit) for s, limit in [(s, self.limit_solutions[s]) for s in sources_for_policy] if limit > 0.]
    if sources_with_limits:
      return min(sources_with_limits, key=lambda x: x[1])[0]

    return SpeedLimitSource.none

  def _resolve_limit_sources(self, sm: messaging.SubMaster) -> tuple[float, float, custom.LongitudinalPlanSP.SpeedLimit.Source]:
    """Get limit solutions from each data source"""
    self._get_from_car_state(sm)
    self._get_from_map_data(sm)

    source = self._get_source_solution_according_to_policy()
    if getattr(self, "camera_priority", None) is not None:
      source = self._apply_camera_priority(sm, source)
    speed_limit = self.limit_solutions[source] if source else 0.
    distance = self.distance_solutions[source] if source else 0.

    return speed_limit, distance, source

  def _apply_camera_priority(self, sm: messaging.SubMaster, source):
    """In Assist mode on the supported Rivian, let the arbiter put an accepted camera reading in place of the map
    solution, as the car source. A failure in the arbiter resets it and keeps the map answer."""
    arbiter = self.camera_priority
    if not self.camera_priority_active:
      if arbiter.last_now is not None:
        arbiter.reset()
      return source
    map_limit = self.limit_solutions[SpeedLimitSource.map]
    try:
      choice, limit = arbiter.update(sm, map_limit, road_identity(sm), self.v_ego, time.monotonic(),
                                     self.map_current_limit, self.distance_solutions[SpeedLimitSource.map],
                                     float(getattr(self, "applied_limit", 0.)), self.map_ahead[0], *self.map_next)
    except Exception as error:
      arbiter.reset()
      arbiter.distrust()
      log_exception(self, "Camera priority failed closed", error)
      return source
    if choice != camera_priority.CAMERA:
      if limit == map_limit:
        return source
      if limit > 0. and abs(limit - self.map_next[0]) < 1e-3 and limit != self.map_current_limit:
        # The upcoming map limit, taken up in place of a higher camera reading.
        self.limit_solutions[SpeedLimitSource.map], self.distance_solutions[SpeedLimitSource.map] = self.map_next
        return SpeedLimitSource.map
      if limit == 0.:
        # The resolver's anticipation declined (it would have raised the target before its sign, where the map has
        # no limit for the car's position): no map limit.
        self.limit_solutions[SpeedLimitSource.map] = self.distance_solutions[SpeedLimitSource.map] = 0.
        return SpeedLimitSource.none
      return source
    self.limit_solutions[SpeedLimitSource.car] = limit
    self.distance_solutions[SpeedLimitSource.car] = 0.
    return SpeedLimitSource.car

  def update(self, v_ego: float, sm: messaging.SubMaster) -> None:
    self.v_ego = v_ego
    self.update_params()
    if self.personality_offset and self.offset_type == OffsetType.percentage:
      # Same live message as MPC: no parameter polling delay on distance-button changes.
      self.personality = sm["selfdriveState"].personality

    self.speed_limit, self.distance, self.source = self._resolve_limit_sources(sm)
    self.speed_limit_offset = self._get_speed_limit_offset()

    self.update_speed_limit_states()

    self.frame += 1
