"""Synthetic drive for the planner oracle's tests: a scripted message stream at the device's rates.

Nothing here comes from a log. The road is straight and flat, the "recorded" model is a script (a quiet
slowdown with no reason, a closing lead, a recovery), the map limit is a synthetic liveMapDataSP stream with a
bridge expiry, and the GPS fix is the null island placeholder a resolver freshness check needs. No coordinates,
route identifiers or trajectories of a real drive are involved.

  uv run --no-sync python -m tools.rivpilot.replay.oracle_fixture OUT_DIR   # writes a replayable rlog
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from tools.rivpilot.tests import host_env  # noqa: F401
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.selfdrive.car.cruise import V_CRUISE_UNSET
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N
from openpilot.selfdrive.modeld.constants import ModelConstants

MPH = CV.MPH_TO_MS
BRIDGE_WINDOW_S = 1.5  # the synthetic bridge's solution expiry after each 1 Hz publish
PHASES = {"quiet_slowdown": (2., 22.), "lead": (22., 38.), "recovery": (38., 60.)}


@dataclass
class Script:
  duration_s: float = 60.  # the gate replays this drive a dozen times per selftest copy: keep it short
  engage_s: float = 2.
  set_mph: float = 65.
  limit_mph: float = 55.
  limit_from_s: float = 10.
  limit_until_s: float | None = None  # the limit stream stops (lost) at this time
  v0: float = 20.  # m/s
  quiet_decel: float = -0.2  # the model's unexplained request during the quiet phase (0: no slowdown)
  quiet_decel_s: float = 10.
  lead: bool = True  # a slower lead appears in the lead phase
  lead_gap0_m: float = 60.
  lead_v: float = 12.
  lead_decel: float = -0.8  # the model's request while the lead closes
  recovery_accel: float = 0.5  # the model's request in the recovery phase up to recovery_v (0: none)
  recovery_v: float = 24.
  mpc_accel_max: float = 0.6  # the "recorded solve" towards the set speed when no lead binds
  params: dict[str, str] | None = None
  disengage_s: tuple[float, float] | None = None  # a driver-controlled interval (gas) inside the drive
  radar_invalid_s: tuple[float, float] | None = None

  def model_accel(self, t: float, v: float) -> float:
    if t < self.engage_s:
      return 0.
    if t < PHASES["quiet_slowdown"][1]:
      return self.quiet_decel if t < self.engage_s + self.quiet_decel_s else 0.
    if t < PHASES["lead"][1]:
      return self.lead_decel if self.lead and v > self.lead_v + 0.5 else 0.
    return self.recovery_accel if v < self.recovery_v else 0.

  def lead_present(self, t: float) -> bool:
    return self.lead and PHASES["lead"][0] <= t < PHASES["lead"][1]

  def mpc_accel(self, t: float, v: float) -> tuple[float, str]:
    """What the recorded MPC solution asked for: lead braking while a slower lead closes, otherwise a bounded
    approach to the set speed (its source: lead0 or cruise)."""
    if self.lead_present(t) and v > self.lead_v + 0.5:
      return self.lead_decel, "lead0"
    return float(np.clip((self.set_mph * MPH - v) * 0.1, -0.5, self.mpc_accel_max)), "cruise"


DEFAULT_PARAMS = {"SpeedLimitMode": "2", "SpeedLimitOffsetType": "0", "SpeedLimitValueOffset": "0", "SpeedLimitPolicy": "3",
                  "RivPilotCombinedSpeed": "0", "RivPilotSpeedRecovery": "0", "LegacySpeedControl": "0", "LongitudinalPersonality": "1", "IsMetric": "0",
                  "SmartCruiseControlMap": "0", "SmartCruiseControlVision": "0", "CurveSpeedControl": "0"}


def _event(service: str, t: float, valid: bool = True):
  msg = messaging.new_message(service)
  msg.logMonoTime = int(round(t * 1e9))
  msg.valid = valid
  return msg


def synthetic_drive(script: Script | None = None, recorded_plans: dict[int, tuple[float, str, bool, float]] | None = None, t0: float = 1000.) -> list:
  """Events in log order. `recorded_plans` optionally supplies the longitudinalPlan/SP each model frame carries
  (keyed by the model frame index: aTarget, source, shouldStop, vTarget), as a second pass of the oracle would."""
  script = script or Script()
  params = {**DEFAULT_PARAMS, **(script.params or {})}
  events = []
  init = _event("initData", t0)
  entries = init.initData.params.init("entries", len(params))
  for i, (k, v) in enumerate(params.items()):
    entries[i].key = k.encode()
    entries[i].value = v.encode()
  events.append(init)
  sentinel = _event("sentinel", t0)
  sentinel.sentinel.type = "startOfSegment"
  events.append(sentinel)
  v = script.v0
  x = 0.
  lead_x = None
  times = np.asarray(ModelConstants.T_IDXS)
  frame = 0
  n_car = int(round(script.duration_s * 100))
  accel = model_accel = mpc_accel = 0.
  mpc_source = "cruise"
  for i in range(n_car):
    t = i / 100.
    stamp = t0 + t
    engaged = t >= script.engage_s and not (script.disengage_s and script.disengage_s[0] <= t < script.disengage_s[1])
    gas = bool(script.disengage_s and script.disengage_s[0] <= t < script.disengage_s[1])
    if i % 5 == 0:
      model_accel = script.model_accel(t, v)
      mpc_accel, mpc_source = script.mpc_accel(t, v)
      # the "recorded" vehicle followed the planner's selection: the lower of the solve and the model's request
      accel = min(mpc_accel, model_accel) if engaged else 0.
      if script.lead_present(t):
        if lead_x is None:
          lead_x = x + script.lead_gap0_m
        lead_x += script.lead_v * 0.05
      else:
        lead_x = None
    # the "recorded" vehicle follows the scripted request exactly
    v = max(0., v + accel * 0.01)
    x += v * 0.01
    cs = _event("carState", stamp)
    cs.carState.vEgo = cs.carState.vEgoRaw = cs.carState.vEgoCluster = v
    cs.carState.aEgo = accel
    cs.carState.standstill = v < 0.01
    cs.carState.vCruise = cs.carState.vCruiseCluster = script.set_mph * MPH * CV.MS_TO_KPH if t >= script.engage_s else V_CRUISE_UNSET
    cs.carState.cruiseState.enabled = t >= script.engage_s
    cs.carState.gasPressed = gas
    events.append(cs)
    events.append(_event("carStateSP", stamp))
    cc = _event("carControl", stamp)
    cc.carControl.enabled = cc.carControl.longActive = engaged
    events.append(cc)
    ctrl = _event("controlsState", stamp)
    ctrl.controlsState.longControlState = "pid" if engaged else "off"
    events.append(ctrl)
    ss = _event("selfdriveState", stamp)
    ss.selfdriveState.enabled = engaged
    ss.selfdriveState.personality = "standard"
    events.append(ss)
    events.append(_event("selfdriveStateSP", stamp))
    if i % 100 == 0:
      gps = _event("gpsLocation", stamp)
      gps.gpsLocation.hasFix = True
      gps.gpsLocation.latitude = gps.gpsLocation.longitude = 0.
      events.append(gps)
      if t >= script.limit_from_s and (script.limit_until_s is None or t < script.limit_until_s):
        lmd = _event("liveMapDataSP", stamp)
        lmd.liveMapDataSP.speedLimitValid = True
        lmd.liveMapDataSP.speedLimit = script.limit_mph * MPH
        lmd.liveMapDataSP.solutionExpiryMonoTime = int(round((stamp + BRIDGE_WINDOW_S) * 1e9))
        events.append(lmd)
    if i % 5 == 0:
      vp = _event("vehicleParameters", stamp)
      events.append(vp)
      radar_valid = not (script.radar_invalid_s and script.radar_invalid_s[0] <= t < script.radar_invalid_s[1])
      rs = _event("radarState", stamp, valid=radar_valid)
      if lead_x is not None:
        lead = rs.radarState.leadOne
        lead.present = lead.radar = True
        lead.dRel = max(0., lead_x - x)
        lead.vLead = script.lead_v
        lead.vRel = script.lead_v - v
        lead.aLeadK, lead.aLeadTau, lead.modelProb = 0., 1.5, 1.
      events.append(rs)
      md = _event("modelV2", stamp)
      # the model's plan agrees with its request: the speed it intends over the next 10 s
      plan_v = np.maximum(0., v + model_accel * times)
      md.modelV2.position.t = times.tolist()
      md.modelV2.position.x = (np.concatenate([[0.], np.cumsum((plan_v[1:] + plan_v[:-1]) / 2. * np.diff(times))])).tolist()
      md.modelV2.velocity.x = plan_v.tolist()
      md.modelV2.orientationRate.z = [1e-6] * len(times)  # straight; not exactly zero so upstream's curvature maths has no 1/0
      md.modelV2.init("leadsV3", 2)
      for lead_model in md.modelV2.leadsV3:
        lead_model.prob = 0.
        lead_model.x = [0.] * 6
        lead_model.v = [0.] * 6
        lead_model.a = [0.] * 6
      md.modelV2.action.desiredAcceleration = model_accel
      md.modelV2.action.shouldStop = False
      events.append(md)
      sp = _event("gpsLocationSP", stamp)
      sp.gpsLocationSP.hasFix = sp.gpsLocationSP.gpsOK = True
      sp.gpsLocationSP.horizontalAccuracy = 1.
      events.append(sp)
      # the planner's publication, a few ms after the model frame
      recorded = (recorded_plans or {}).get(frame)
      plan = _event("longitudinalPlan", stamp + 0.004)
      plan.longitudinalPlan.modelMonoTime = md.logMonoTime  # as plannerd stamps it: the pairing key
      # the "recorded" solve carried forward consistently (speed, acceleration, zero jerk); the publication is the
      # selection between it and the model's request, the solve winning a tie as the planner's first candidate
      plan.longitudinalPlan.speeds = [float(max(0., v + mpc_accel * tt)) for tt in times[:CONTROL_N]]
      plan.longitudinalPlan.accels = [float(mpc_accel)] * CONTROL_N
      plan.longitudinalPlan.jerks = [0.] * CONTROL_N
      plan.longitudinalPlan.aTarget = recorded[0] if recorded else (accel if engaged else 0.)
      plan.longitudinalPlan.longitudinalPlanSource = recorded[1] if recorded else (mpc_source if mpc_accel <= model_accel else "e2e")
      plan.longitudinalPlan.shouldStop = recorded[2] if recorded else False
      plan.longitudinalPlan.hasLead = lead_x is not None
      events.append(plan)
      plan_sp = _event("longitudinalPlanSP", stamp + 0.004)
      plan_sp.longitudinalPlanSP.vTarget = recorded[3] if recorded else script.set_mph * MPH
      plan_sp.longitudinalPlanSP.longitudinalPlanSource = "cruise"
      events.append(plan_sp)
      frame += 1
  return [e.as_reader() for e in events]


def write_rlog(events, path: Path) -> Path:
  """An uncompressed rlog the oracle's loader reads (tools/lib/logreader accepts the bare name)."""
  path.parent.mkdir(parents=True, exist_ok=True)
  with path.open("wb") as f:
    for e in events:
      f.write(e.as_builder().to_bytes())
  return path


def phase_frames(rows: list[dict], phase: str, t0: float = 1000.) -> list[dict]:
  start, end = PHASES[phase]
  return [r for r in rows if t0 + start <= float(r["t"]) < t0 + end]


def main(argv=None) -> int:
  out = Path((argv or sys.argv[1:])[0])
  segment = out / "synthetic--0000000000--0"
  write_rlog(synthetic_drive(), segment / "rlog")
  print(segment / "rlog")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
