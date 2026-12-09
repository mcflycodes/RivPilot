"""C8 counterfactual observer. Own state/settings/events; never read by control arbitration."""
from types import SimpleNamespace

from openpilot.cereal import custom
from openpilot.sunnypilot.exception_guard import log_exception
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import assist_safety
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import FreshLimit, HOLD, current_speed_limit
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import SpeedLimitAssist
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP


class AssistParams:
  """Read-through settings with only the mode overridden. No writes, including availability writes."""
  def __init__(self, params):
    self.params = params

  def get(self, key, *args, **kwargs):
    return int(Mode.assist) if key == "SpeedLimitMode" else self.params.get(key, *args, **kwargs)

  def get_bool(self, key, *args, **kwargs):
    return self.params.get_bool(key, *args, **kwargs)

  def put(self, *_args, **_kwargs):
    pass


class Shadow:
  def __init__(self, actual):
    self.sla = SpeedLimitAssist(actual.CP, actual.CP_SP, AssistParams(actual.params))
    self.sla.frame = actual.frame - 1  # The real instance has already processed this frame.
    self.sla.is_metric = actual.is_metric
    self.fresh_limit = FreshLimit()
    self.events_sp = EventsSP()
    self.intent = "none"
    self.sla_fault_context = "SLA shadow C8 failed closed"

  def update(self, planner, sm, v_ego, a_ego, selection, cluster, engaged, override):
    # Snapshot just the resolver outputs; its mutable caches and params never belong to the observer.
    names = ("speed_limit", "speed_limit_final_last", "distance", "source", "_gps_location_service",
             "speed_limit_valid", "speed_limit_last_valid")
    self.resolver = SimpleNamespace(**{name: getattr(planner.resolver, name) for name in names}, update=lambda *_args: None)
    fresh = self.fresh_limit
    was_engaged, locked_at, toggle = fresh.engaged_prev, fresh.manual_since, fresh.release_toggle
    self.events_sp.clear()
    now = planner.fresh_limit.observed_at
    target = assist_safety.update(self, sm, v_ego, a_ego, selection, cluster, engaged, override,
                                 now=now, intent_now=planner.fresh_limit.intent_observed_at)
    if fresh.pending_selection is not None:
      self.intent = "none"  # Awaiting button evidence is not yet a Resume or driver override.
    elif fresh.ignore_selection_change and engaged and fresh.manual_since is None:
      self.intent = "resumeIgnored" if was_engaged else "engagementIgnored"
    elif fresh.manual_since is not None and fresh.manual_since != locked_at:
      try:
        state = sm["selfdriveStateSP"]
      except KeyError:
        state = None
      buttons = (getattr(state, "buttonsPressed", 0) | (getattr(state, "buttonsReleaseToggle", toggle) ^ toggle)) & assist_safety.BUTTON_MASK
      direct = any(b.type in assist_safety.BUTTONS for b in getattr(sm["carState"], "buttonEvents", ()))
      self.intent = "buttonOverride" if buttons or direct else "selectionOverride"
    elif fresh.manual_since is None:
      self.intent = "none"
    candidate = fresh.candidate
    try:
      expiry = int(sm["liveMapDataSP"].solutionExpiryMonoTime)
    except (KeyError, AttributeError):
      expiry = 0
    fault = fresh.faulted or planner.fresh_limit.faulted
    return {
      "version": 1, "valid": not fault, "supported": True, "vTarget": float(target), "slaTarget": float(target),
      "fresh": bool(current_speed_limit(sm, self.resolver, now) > 0.),
      "solutionExpiryMonoTime": expiry,
      "graceDeadlineMonoTime": int(fresh.deadline * 1e9) if fresh.deadline is not None else 0,
      "mayRaise": bool(fresh.may_raise), "appliedLimit": float(fresh.applied[1]) if fresh.applied else 0.,
      "appliedSource": int(fresh.applied[0]) if fresh.applied else 0,
      "lossGrace": fresh.deadline is not None and fresh.applied is not None,
      # Wire names are retained for compatibility: lossCap/cappedValue describe a target hold.
      "lossCap": fresh.applied is None and fresh.last_target is not None,
      "cappedValue": float(fresh.last_target) if fresh.last_target is not None else 0.,
      "manualLock": fresh.manual_since is not None, "intent": self.intent,
      "candidateLimit": float(candidate[1]) if candidate else 0., "candidateSource": int(candidate[0]) if candidate else 0,
      "holdProgress": float(min(HOLD, max(0., now - fresh.candidate_since))) if candidate and fresh.candidate_since is not None else 0.,
      "fault": bool(fault), "state": int(self.sla.state),
    }


def observe(planner, sm, v_ego, a_ego, selection, cluster, engaged, override):
  try:
    if not getattr(planner.sla, "rivpilot_supported", False):
      planner.sla_shadow_sample = {"version": 1, "valid": True, "supported": False,
                                   "vTarget": float(selection), "slaTarget": float(selection)}
      return
    # A real fault resets C8 qualification, even when disabled-mode recovery clears faulted.
    # Histories cannot be inferred equal from matching targets. Disengagement clears terminal state,
    # but the real candidate hold survives: a rebuilt observer must qualify independently.
    if getattr(planner, "sla_update_faulted", False):
      planner.sla_shadow_desynced = True
      planner.sla_shadow_desync_reason = "realC8"
    if hasattr(planner, "sla_shadow"):
      planner.sla_shadow.sla.frame = planner.sla.frame - 1
    if getattr(planner, "sla_shadow_desynced", False):
      if engaged or getattr(planner, "sla_update_faulted", False):
        if hasattr(planner, "sla_shadow"):
          planner.sla_shadow.sla.frame = planner.sla.frame
        planner.sla_shadow_sample = {"version": 1, "valid": False, "fault": True,
                                     "faultReason": planner.sla_shadow_desync_reason}
        return  # A missed frame may contain a driver action; never claim reconstructed history is valid.
      planner.sla_shadow_desynced = False
      planner.sla_shadow_resyncing = True
      planner.__dict__.pop("sla_shadow", None)
    if not hasattr(planner, "sla_shadow"):
      planner.sla_shadow = Shadow(planner.sla)
    planner.sla_shadow_sample = planner.sla_shadow.update(planner, sm, v_ego, a_ego, selection, cluster, engaged, override)
    planner.sla_shadow.sla.frame = planner.sla.frame
    if planner.sla_shadow_sample["fault"]:
      planner.sla_shadow_desynced = True
      planner.sla_shadow_desync_reason = "shadowC8"
      planner.sla_shadow_sample["faultReason"] = "shadowC8"
    elif getattr(planner, "sla_shadow_resyncing", False):
      fresh = planner.sla_shadow.fresh_limit
      # A qualified active map overwrites the retained target. Car limits only tighten an
      # unknown earlier cap, so their hold alone cannot establish equivalent history.
      ready = (fresh.applied is not None and fresh.may_raise and fresh.deadline is None
               and planner.sla_shadow.sla.is_active and selection > 0. and fresh.manual_since is None)
      if fresh.manual_since is not None:
        # An action before convergence can refer to a pre-reset last_current value. Retry
        # only after disengagement clears that lock, rather than guessing its re-arm rule.
        planner.sla_shadow_desynced = True
        planner.sla_shadow_desync_reason = "resyncing"
      if ready:
        planner.sla_shadow_resyncing = False
      else:
        planner.sla_shadow_sample.update(valid=False, fault=True, faultReason="resyncing")
  except Exception as error:
    planner.sla_shadow_sample = {"version": 1, "valid": False, "fault": True, "faultReason": "computation"}
    planner.sla_shadow_desynced = True
    planner.sla_shadow_desync_reason = "computation"
    # Resynchronize at disengagement, when manual locks and retention are terminal.
    planner.__dict__.pop("sla_shadow", None)
    report_fault(planner, "SLA shadow computation failed", error)


def publish(planner, assist):
  try:
    sample = getattr(planner, "sla_shadow_sample", {"version": 1, "valid": False, "fault": True})
    assist.shadow = sample
  except Exception as error:
    # A bad sample/schema assignment must not suppress the real plan's publication.
    try:
      assist.shadow = {"version": 1, "valid": False, "fault": True}
    except Exception:
      pass
    report_fault(planner, "SLA shadow publication failed", error)


def report_fault(planner, context, error):
  try:
    log_exception(planner, context, error)
  except Exception:
    pass  # Telemetry logging cannot interfere with control or publication either.


def arbitrate(planner, targets):
  """Replay only the final speed minimum with the hypothetical C8 sources; never change targets."""
  try:
    sample = planner.sla_shadow_sample
    if not sample["valid"] or not sample["supported"]:
      return
    source = custom.LongitudinalPlanSP.LongitudinalPlanSource
    hypothetical = {key: speed for key, (speed, _accel) in targets.items()}
    hypothetical[source.cruise] = sample["slaTarget"]
    hypothetical[source.speedLimitAssist] = planner.sla_shadow.sla.output_v_target
    # Independent controllers can return NumPy scalars, which pycapnp cannot assign.
    sample["vTarget"] = float(min(hypothetical.values()))
  except Exception as error:
    planner.sla_shadow_sample = {"version": 1, "valid": False, "fault": True}
    report_fault(planner, "SLA shadow arbitration failed", error)
