"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from typing import TYPE_CHECKING

from openpilot.cereal import messaging, custom
from opendbc.car import structs
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
from openpilot.sunnypilot.selfdrive.controls.lib.e2e_alerts_helper import E2EAlertsHelper
from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.smart_cruise_control import SmartCruiseControl
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import SpeedLimitAssist
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import assist_safety, shadow  # device-patch sla-safety
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import FreshLimit  # device-patch sla-fresh
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import SignConfirmedRaise
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.set_speed_ceiling import SetSpeedCeiling
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
from openpilot.sunnypilot.models.helpers import get_active_bundle

if TYPE_CHECKING:
  from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc

LongitudinalPlanSource = custom.LongitudinalPlanSP.LongitudinalPlanSource


class NoCurveSpeed:
  def reset(self):
    pass

  def update(self, model, roll) -> float:
    return 0.0


class LongitudinalPlannerSP:
  dt: float
  mpc: "LongitudinalMpc"
  fresh_limit = FreshLimit()  # device-patch sla-fresh: the limit SLA sees, debounced both ways (one per planner)
  set_speed_ceiling = SetSpeedCeiling()  # Build 11: whether the set speed caps Speed Limit Assist (default: always)
  sign_raise = SignConfirmedRaise()  # Build 6: opt-in raise above the selection on exact camera and map agreement

  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP, mpc):
    self.events_sp = EventsSP()
    self.scc = SmartCruiseControl()
    # The supported Rivian ignores the stored source policy: map only, plus camera priority in Assist mode.
    self.resolver = SpeedLimitResolver(rivian_map_only=assist_safety.supported(CP, CP_SP))
    self.sla = SpeedLimitAssist(CP, CP_SP)
    self.generation = int(model_bundle.generation) if (model_bundle := get_active_bundle()) else None
    self.source = LongitudinalPlanSource.cruise
    self.e2e_alerts_helper = E2EAlertsHelper()
    self.openpilot_longitudinal = CP.openpilotLongitudinalControl

    self.output_v_target = 0.
    self.output_a_target = 0.

    if CP.openpilotLongitudinalControl:
      _params = Params()
      raw_stop = _params.get("SPStopDistance", return_default=True)
      mpc.stop_distance = max(30, min(60, raw_stop)) / 10.0
      mpc.personality_linked = _params.get_bool("SPStopDistancePersonality")
      raw_offset = _params.get("SPFollowingTimeOffset", return_default=True)
      mpc.t_follow_offset_pct = max(-20, min(20, raw_offset))

  def update_targets(self, sm: messaging.SubMaster, v_ego: float, a_ego: float, v_cruise: float) -> tuple[float, float]:
    v_cruise = max(0., assist_safety.finite(v_cruise))  # device-patch sla-safety
    CS = sm['carState']
    v_cruise_cluster_kph = min(max(0., assist_safety.finite(CS.vCruiseCluster)), V_CRUISE_MAX)
    v_cruise_cluster = v_cruise_cluster_kph * CV.KPH_TO_MS

    long_enabled = sm['carControl'].enabled
    long_override = sm['carControl'].cruiseControl.override

    # Smart Cruise Control
    self.scc.update(sm, long_enabled, long_override, v_ego, a_ego, v_cruise)

    # device-patch sla-safety: isolate resolver/SLA failures; driver intent precedes automatic changes.
    cruise_target = assist_safety.update(self, sm, v_ego, a_ego, v_cruise, v_cruise_cluster, long_enabled, long_override)

    shadow.observe(self, sm, v_ego, a_ego, v_cruise, v_cruise_cluster, long_enabled, long_override)  # device-patch sla-shadow

    # Curve-aware longitudinal: feedforward profile, with the reactive lateral-load governor folded in as a
    # tighter speed cap (whichever wants the lower speed). Both return UNSET when not constraining.
    curve_v, curve_a = self.scc.curve.output_v_target, self.scc.curve.output_a_target
    if self.scc.governor.output_v_target < curve_v:
      curve_v, curve_a = self.scc.governor.output_v_target, min(curve_a, 0.0)

    targets = {
      # device-patch sla-follows / sla-loss: qualified map targets may raise; after grace hold the applied target.
      # The fork module honors SLA's manual/disabled state and forced zero before other sources arbitrate.
      LongitudinalPlanSource.cruise: (cruise_target, a_ego),
      LongitudinalPlanSource.sccVision: (self.scc.vision.output_v_target, self.scc.vision.output_a_target),
      LongitudinalPlanSource.sccMap: (self.scc.map.output_v_target, self.scc.map.output_a_target),
      LongitudinalPlanSource.speedLimitAssist: (self.sla.output_v_target, self.sla.output_a_target),
      LongitudinalPlanSource.curveSpeed: (curve_v, curve_a),
    }

    self.source = min(targets, key=lambda k: targets[k][0])
    # Preserve the cap-controller path when SLA supplied the identical cruise target.
    if (self.source == LongitudinalPlanSource.cruise and cruise_target > 0.
        and (self.sla.is_active or self.fresh_limit.faulted)
        and self.sla.output_v_target == cruise_target):
      self.source = LongitudinalPlanSource.speedLimitAssist
    self.output_v_target, self.output_a_target = targets[self.source]
    shadow.arbitrate(self, targets)  # device-patch sla-shadow: replay the minimum without changing controls

    # A source wins on the lowest SPEED target, but the a_target we hand back is assigned straight into the
    # planner's `a_desired` - its acceleration continuity state, which seeds the MPC's initial state and is
    # integrated into v_desired_filter. So a source that wins the speed contest while wanting to ACCELERATE
    # (curve control holding a cap we're already below, because a lead is braking us under it) would inject an
    # acceleration the car is not producing: v_desired_filter drifts above the true speed and the MPC then plans
    # braking for a car going several m/s faster than it really is. Observed: +4.3 m/s of drift, over-braking to a
    # standstill ~20 m short of the lead.
    #
    # These are speed-CAP controllers: they may only ever ask for less acceleration, never more. Clamping to the
    # incoming state keeps every capping source able to slow us (curve control's own decel still passes through)
    # while leaving the accelerate-out to the MPC, which is the only thing tracking the real vehicle.
    self.output_a_target = min(self.output_a_target, a_ego)

    # Throttle-fade interlock: don't add throttle while the steering is near/at its lateral limit.
    if self.output_a_target > 0.0:
      self.output_a_target *= self.scc.governor.throttle_scale()

    # Hand the winning cruise target to the MPC, which gates the reduced stop distance on it. The MPC
    # used to read this straight off its own v_cruise argument; upstream removed that argument along
    # with the cruise obstacle, so it is forwarded from here instead. This is the same number that
    # used to be passed down, so a speed-limit or curve cap still brings the shorter gap in as before.
    # The threshold itself stays in the MPC, beside the stop distance constants it belongs with.
    self.mpc.v_cruise_for_stop_gate = self.output_v_target

    return self.output_v_target, self.output_a_target

  def _update_curve_speed(self) -> None:
    # with Smart Cruise Control vision on, curve slowdown is its job, not upstream's e2e curve offset
    scc_curves = self.scc.vision.enabled and self.openpilot_longitudinal
    if scc_curves != isinstance(self.curve_speed, NoCurveSpeed):
      self.curve_speed = NoCurveSpeed() if scc_curves else CurveSpeed(self.dt)

  def update(self, sm: messaging.SubMaster) -> None:
    self._update_curve_speed()

    self.events_sp.clear()
    self.e2e_alerts_helper.update(sm, self.events_sp)

  def publish_longitudinal_plan_sp(self, sm: messaging.SubMaster, pm: messaging.PubMaster, model_speed_off: bool = False) -> None:
    plan_sp_send = messaging.new_message('longitudinalPlanSP')

    plan_sp_send.valid = sm.all_checks(service_list=['carState', 'controlsState'])

    longitudinalPlanSP = plan_sp_send.longitudinalPlanSP
    longitudinalPlanSP.modelSpeedOff = bool(model_speed_off)
    combined = getattr(self, "combined_speed", None)  # device-patch combined-speed: set by the fork's planner
    if combined is not None:
      combined.publish(longitudinalPlanSP.combinedSpeed)
    limiter = getattr(self, "final_limiter", None)  # device-patch speed-guard: the fork's planner explains every frame
    if limiter is not None:
      limiter.publish(longitudinalPlanSP.finalLimiter)
    guard = getattr(self, "guard", None)
    if guard is not None:
      guard.publish(longitudinalPlanSP.speedGuard)
    longitudinalPlanSP.longitudinalPlanSource = self.source
    longitudinalPlanSP.vTarget = float(self.output_v_target)
    longitudinalPlanSP.aTarget = float(self.output_a_target)
    longitudinalPlanSP.events = self.events_sp.to_msg()

    # Smart Cruise Control
    smartCruiseControl = longitudinalPlanSP.smartCruiseControl
    # Vision Control
    sccVision = smartCruiseControl.vision
    sccVision.state = self.scc.vision.state
    sccVision.vTarget = float(self.scc.vision.output_v_target)
    sccVision.aTarget = float(self.scc.vision.output_a_target)
    sccVision.currentLateralAccel = float(self.scc.vision.current_lat_acc)
    sccVision.maxPredictedLateralAccel = float(self.scc.vision.max_pred_lat_acc)
    sccVision.enabled = self.scc.vision.is_enabled
    sccVision.active = self.scc.vision.is_active
    # Map Control
    sccMap = smartCruiseControl.map
    sccMap.state = self.scc.map.state
    sccMap.vTarget = float(self.scc.map.output_v_target)
    sccMap.aTarget = float(self.scc.map.output_a_target)
    sccMap.enabled = self.scc.map.is_enabled
    sccMap.active = self.scc.map.is_active
    # Curve Speed Control (feedforward profile + reactive lateral-load governor)
    curve = smartCruiseControl.curve
    curve.state = self.scc.curve.state
    curve.vTarget = float(self.scc.curve.output_v_target)
    curve.aTarget = float(self.scc.curve.output_a_target)
    curve.latAccelTarget = float(self.scc.curve.lat_accel_target)
    curve.latAccelMeasured = float(self.scc.governor.load * self.scc.governor.ceiling)
    curve.governorActive = self.scc.governor.is_active
    curve.enabled = self.scc.curve.is_enabled
    curve.active = self.scc.curve.is_active

    # Speed Limit
    speedLimit = longitudinalPlanSP.speedLimit
    resolver = speedLimit.resolver
    resolver.speedLimit = float(self.resolver.speed_limit)
    resolver.speedLimitLast = float(self.resolver.speed_limit_last)
    resolver.speedLimitFinal = float(self.resolver.speed_limit_final)
    resolver.speedLimitFinalLast = float(self.resolver.speed_limit_final_last)
    resolver.speedLimitValid = bool(self.resolver.speed_limit_valid)
    resolver.speedLimitLastValid = bool(self.resolver.speed_limit_last_valid)
    resolver.speedLimitOffset = float(self.resolver.speed_limit_offset)
    resolver.distToSpeedLimit = float(self.resolver.distance)
    resolver.source = int(self.resolver.source)
    assist = speedLimit.assist
    assist.state = int(self.sla.state)
    assist.enabled = bool(self.sla.is_enabled)
    assist.active = bool(self.sla.is_active)
    assist.vTarget = float(getattr(self.sla, "reported_v_target", self.sla.output_v_target))  # device-patch sla-safety
    assist.aTarget = float(self.sla.output_a_target)
    held_target = min(self.fresh_limit.last_target or 0., assist.vTarget) if assist.vTarget > 0. else self.fresh_limit.last_target or 0.
    assist.heldTarget = (float(held_target)
                         if (self.sla.is_active or self.fresh_limit.faulted) and self.fresh_limit.applied is None else 0.)
    assist.effectiveTargetValid = bool(getattr(self.sla, "rivpilot_supported", False) and self.sla.enabled and self.sla.long_enabled)
    assist.appliedLimit = float(self.fresh_limit.retained_limit) if assist.effectiveTargetValid else 0.
    assist.stale = bool(assist.effectiveTargetValid and (self.fresh_limit.faulted or self.fresh_limit.deadline is not None
                       or (self.fresh_limit.last_target is not None and self.fresh_limit.applied is None)))
    assist.signConfirmed = bool(assist.effectiveTargetValid and self.sla.is_active and self.sign_raise.active)
    assist.signConfirmedRaise = bool(assist.signConfirmed and self.sign_raise.above_selection)
    shadow.publish(self, assist)  # device-patch sla-shadow: publication faults cannot escape

    # E2E Alerts
    e2eAlerts = longitudinalPlanSP.e2eAlerts
    e2eAlerts.greenLightAlert = self.e2e_alerts_helper.green_light_alert
    e2eAlerts.leadDepartAlert = self.e2e_alerts_helper.lead_depart_alert

    pm.send('longitudinalPlanSP', plan_sp_send)
