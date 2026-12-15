"""RivPilot SLA boundary: finite inputs, driver intent, tested configuration and failure containment."""
import math

from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.sunnypilot.exception_guard import log_exception
from opendbc.car.structs import car
from opendbc.sunnypilot.car.rivian.carstate_ext import MAX_SET_SPEED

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
  try:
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
    limit = fresh.update(sm, planner.resolver, engaged and getattr(sla, "enabled", True), now=now)
    planner.resolver.applied_limit = fresh.retained_limit  # camera priority's large-drop reference on the next frame
    # Build 4: selection is a ceiling on every frame, including Resume and button echoes.
    # Cruise owns button interpretation; no speed-selection gesture disables Assist.
    fresh.driver_override(sm, cluster, engaged, now=intent_now)
    sla.rivpilot_ignore_selection_change = True
    if fresh.faulted and fresh.applied is not None:
      sla.state = State.pending
      fresh.faulted = False
    sla.update(engaged, override, v_ego, a_ego, cluster, limit, fresh.speed_limit_final,
               limit > 0., fresh.distance, planner.events_sp)
    if not getattr(sla, "enabled", True):
      fresh.faulted = False
    sla.output_v_target = min(target_ceiling(), finite(sla.output_v_target)) if sla.is_active else 255.
    target = fresh.cruise_target(sla, selection)
    sign_raise = getattr(planner, "sign_raise", None)  # Build 6 opt-in raise; the shadow observer has none
    capped = target
    if sign_raise is not None:
      target = sign_raise.apply(planner, sm, fresh, sla, engaged, selection, target, now if now is not None else fresh.observed_at)
    ceiling = getattr(planner, "set_speed_ceiling", None)  # Build 11 setting; the shadow observer has none
    if ceiling is not None:
      # The ceiling setting decides whether anything may exceed the selection; the sign-confirmed raise setting only
      # decides whether exceeding it needs a sign confirmation (an agreement, held under that module's rules).
      target = ceiling.apply(planner, fresh, sla, engaged, selection, capped, target, sign_raise)
    # Camera priority: a reading lapses about 20 s after every sign. The target is retained like any lost limit and the
    # driver is told once per lapse, on screen only (events.py shows the holding message without the chime for this
    # event while a target is held). A camera fault and a lost map limit keep the data-loss event and its chime.
    quiet = (getattr(fresh, "lost_source", None) == custom.LongitudinalPlanSP.SpeedLimit.Source.car
             and getattr(planner.resolver, "quiet_loss", False))
    if (sla.is_active or fresh.faulted) and fresh.notify_loss():
      names = custom.OnroadEventSP.EventName
      planner.events_sp.add(names.speedLimitPending if quiet and not fresh.faulted else names.speedLimitDataLost)
    sla.reported_v_target = target
    if sla.is_active or (fresh.faulted and fresh.last_target is not None):
      sla.output_v_target = fresh.last_target if fresh.last_target is not None else 255.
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
    if not engaged or not getattr(planner.sla, "enabled", False):
      previous = planner.fresh_limit.last_target = None
      planner.fresh_limit.faulted = False
    for name in ("speed_limit", "speed_limit_last", "speed_limit_final", "speed_limit_final_last", "speed_limit_offset", "distance"):
      setattr(planner.resolver, name, 0.)
    fresh.loss_notified = notified_before
    fresh.loss_pending = previous is not None
    if fresh.notify_loss():
      planner.events_sp.add(custom.OnroadEventSP.EventName.speedLimitDataLost)
    target = min(selection, previous) if previous is not None else selection
    planner.sla.reported_v_target = target
    planner.sla.output_v_target = previous if previous is not None else 255.
    planner.sla.output_a_target = a_ego
    return target if selection > 0. else selection
