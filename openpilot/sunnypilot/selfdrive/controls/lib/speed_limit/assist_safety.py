"""RivPilot SLA boundary: finite inputs, driver intent, tested configuration and failure containment."""
import math

from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.sunnypilot.exception_guard import log_exception
from opendbc.car.structs import car
from opendbc.sunnypilot.car.rivian.carstate_ext import MAX_SET_SPEED, MIN_SET_SPEED

State = custom.LongitudinalPlanSP.SpeedLimit.AssistState
BUTTONS = (car.CarState.ButtonEvent.Type.accelCruise, car.CarState.ButtonEvent.Type.decelCruise,
           car.CarState.ButtonEvent.Type.resumeCruise, car.CarState.ButtonEvent.Type.setCruise)
RESUME_BUTTON = car.CarState.ButtonEvent.Type.resumeCruise
BUTTON_MASK = sum(1 << int(b) for b in BUTTONS)


def target_ceiling():
  # Cruise imports SLA during initialization.
  from openpilot.selfdrive.car.cruise import V_CRUISE_MAX
  return min(MAX_SET_SPEED, V_CRUISE_MAX * CV.KPH_TO_MS)


def finite(value, default=0.):
  try:
    value = float(value)
    return value if math.isfinite(value) else default
  except (TypeError, ValueError, OverflowError):
    return default


def bounded_param(params, key, low, high, default):
  """Clamp on every read, including malformed values; no onroad write to the param store."""
  try:
    value = int(params.get(key, return_default=True))
  except (TypeError, ValueError, OverflowError):
    return default
  return max(low, min(high, value))


def supported(CP, CP_SP):
  return CP.brand == "rivian" and CP.openpilotLongitudinalControl and CP.pcmCruise and CP_SP.pcmCruiseSpeed


def inactive(sla):
  sla.state = State.inactive
  sla.is_active = sla.is_enabled = False
  sla.output_v_target = 255.
  sla.reported_v_target = 255.
  sla.output_a_target = 0.


def update(planner, sm, v_ego, a_ego, v_cruise, cluster, engaged, override, now=None, intent_now=None):
  """One exception boundary around resolver, qualification, SLA and loss-cap application."""
  planner.sla_update_faulted = False  # Per-frame observation, independent of control recovery state.
  selection = max(0., finite(v_cruise))
  fresh = planner.fresh_limit
  previous = fresh.last_target
  notified_before = fresh.loss_notified
  combined = getattr(planner, "combined_speed", None)
  hold_release = bool(combined is not None and combined.active and (combined.output.hold_stop or combined.output.go))
  try:
    if getattr(planner.sla, "rivpilot_supported", False) and engaged and not fresh.engaged_prev:
      # Rivian PCM cruise initializes from current cluster speed, bounded by its normal set-speed range.
      # Keep that engagement baseline separate from both stored selection and a qualified SLA target.
      fresh.engagement_target = min(target_ceiling(), max(MIN_SET_SPEED, finite(getattr(sm['carState'], 'vEgoCluster', v_ego))))
    planner.resolver.update(v_ego, sm)
    sla = planner.sla
    if not getattr(sla, "rivpilot_supported", False):
      # Upstream confirmation behavior outside the tested Rivian PCM-long configuration.
      resolver = planner.resolver
      sla.update(engaged, override, v_ego, a_ego, cluster, resolver.speed_limit,
                 resolver.speed_limit_final_last, resolver.speed_limit_valid or resolver.speed_limit_last_valid,
                 resolver.distance, planner.events_sp)
      sla.reported_v_target = sla.output_v_target
      return selection
    fresh = planner.fresh_limit
    limit = fresh.update(sm, planner.resolver, engaged, now=now)
    manual = fresh.driver_override(sm, cluster, engaged, now=intent_now, hold_release=hold_release)
    sla.rivpilot_ignore_selection_change = fresh.ignore_selection_change
    if fresh.rearmed or (fresh.faulted and fresh.applied is not None and not manual):
      sla.state = State.pending
      fresh.faulted = False
    sla.update(engaged, override, v_ego, a_ego, cluster, limit, fresh.speed_limit_final,
               limit > 0., fresh.distance, planner.events_sp)
    if manual:
      inactive(sla)
      fresh.faulted = False
    if not getattr(sla, "enabled", True):
      fresh.faulted = False
    sla.output_v_target = min(target_ceiling(), finite(sla.output_v_target)) if sla.is_active else 255.
    target = fresh.cruise_target(sla, selection)
    if (sla.is_active or fresh.faulted) and fresh.notify_loss():
      planner.events_sp.add(custom.OnroadEventSP.EventName.speedLimitDataLost)
    if (sla.is_active or fresh.faulted) and fresh.applied is None:
      sla.reported_v_target = target  # Publish the effective target without altering source arbitration.
    else:
      sla.reported_v_target = sla.output_v_target
    return min(target_ceiling(), target) if sla.is_active else target
  except Exception as error:
    # Never let a failed limit subsystem take MPC lead braking or DM slowdown out with plannerd.
    planner.sla_update_faulted = True
    log_exception(planner, getattr(planner, "sla_fault_context", "Speed Limit Assist failed closed"), error)
    inactive(planner.sla)
    planner.fresh_limit.last_target = previous
    planner.fresh_limit.faulted = True
    planner.fresh_limit.applied = planner.fresh_limit.deadline = None
    planner.fresh_limit.candidate = planner.fresh_limit.candidate_since = None
    try:
      if planner.fresh_limit.driver_override(sm, cluster, engaged, now=intent_now, hold_release=hold_release) or not engaged:
        previous = planner.fresh_limit.last_target = None
        planner.fresh_limit.faulted = False
    except Exception:
      pass  # Even a damaged intent input cannot escape the failure boundary.
    for name in ("speed_limit", "speed_limit_last", "speed_limit_final", "speed_limit_final_last", "speed_limit_offset", "distance"):
      setattr(planner.resolver, name, 0.)
    fresh.loss_notified = notified_before
    fresh.loss_pending = previous is not None
    if fresh.notify_loss():
      planner.events_sp.add(custom.OnroadEventSP.EventName.speedLimitDataLost)
    target = previous if previous is not None else (
      fresh.engagement_target if engaged and fresh.engagement_target is not None else selection)
    planner.sla.reported_v_target = target
    return target if selection > 0. else selection
