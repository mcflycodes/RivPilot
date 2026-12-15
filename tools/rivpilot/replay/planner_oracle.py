"""Acceptance oracle: replay recorded drives through the real longitudinal stack, frame by frame.

Unlike combined_speed.py (arbiter only), every frame here runs the production planner as plannerd does:
LongitudinalPlannerSP.update_targets (Smart Cruise Control, Speed Limit Assist with its resolver, freshness
qualification, loss hold and driver-intent ordering), the lead MPC, the combined-speed arbiter, acceleration
candidate selection, stop enforcement and the real longitudinalPlan / longitudinalPlanSP publication. A real
cereal SubMaster is fed the recorded messages in log order with the planner's poll pattern (conflated per model
frame, plannerd's service list and ignore lists), so alive/valid/receive-time/receive-frame tables, monotonic
freshness (the fork's map-limit expiry checks run on the log's clock) and button ordering are the tables the
planner saw on the device. Params default to the drive's recorded initData values and are overridden per run.

Modes
  open    recorded carState (vEgo, aEgo, gas, brake, set speed) drives every frame. With the drive's own
          configuration the published aTarget/shouldStop/vTarget must reproduce the log (the reproduction
          metric); with another configuration the output is the decision the stack takes on the recorded
          inputs. The model's outputs were produced under the recorded speed profile: where a run would have
          been faster, the later model frames are unknown. No vehicle motion is simulated.
  closed  the ego speed is the Rivian plant from tools/rivpilot/sim (PR #41): published plan -> production
          LongControl at 100 Hz -> Rivian CarController -> decoded 0x160 command -> plant. The plant re-syncs
          to the recorded speed whenever recorded longitudinal control is inactive. Radar/model lead ranges
          are shifted by the recorded-minus-simulated ego travel so the lead stays at its recorded absolute
          position; a lead the simulated vehicle has already passed is dropped for that frame (nothing was
          recorded about the road ahead of a vehicle that was never there) and the frame is counted. Everything
          else the model produced (plan, action, stop request) is the recorded frame, which is the counterfactual
          limitation: the model never saw the simulated speed. Reported, never hidden, in metrics.json
          ("counterfactual": max speed divergence, re-syncs, lead-overtaken frames).

MPC
  native     the compiled production acados solver (CI builds it; tools/rivpilot/acados/build.py).
  recorded   APPROXIMATION, a partial reconstruction: the log's own longitudinalPlan trajectory, source and FCW
             flag stand in for this frame's solve. Exact for the drive's own configuration in open loop (same
             inputs, same state), an approximation when the configuration or the ego speed differ. Not an
             acceptance path: that is the native solver (CI), open and closed loop.
  synthetic  APPROXIMATION: tools/rivpilot/sim's deterministic lead-following seam, used for closed loop
             without the native solver.
  auto       native when importable, else recorded (open) / synthetic (closed). The chosen solver and whether
             it is an approximation are written to every output; --require-native refuses to run without it.

Outputs per run (OUT/<run>/): frames.csv (one row per model frame: targets, every acceleration candidate with the
planner's final-limiter winner/limiter, the speed guard's state/alert/reasons, SLA/combined state, recorded
values), metrics.json and report.md (the acceptance figures: tracking
error against the build-4 contract target, every >3 mph deficit lasting >5 s with its evidence-backed reason or
none, stops at labelled controls, lead TTC/gap/brake onset against a baseline run). No coordinates are written.

  uv run --no-sync --with pytest==9.2.0 --with pycryptodome python -m tools.rivpilot.replay.planner_oracle \\
      --realdata DIR --out DIR [--mode open|closed] [--mpc auto|native|recorded|synthetic] \\
      [--set SpeedLimitMode=3 --set RivPilotCombinedSpeed=1 ...] [--personality relaxed] [--osm controls.sqlite3] \\
      [--controls labels.csv] [--baseline OUT/baseline/metrics.json] [--segments 10-25] \\
      [--native-solver-dir DIR [--build-native]] [--fidelity F.json] ROUTE...

Offline evidence, not road validation.
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import os
import sys
import time
import uuid
import warnings
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import numpy as np

from tools.rivpilot.tests import host_env  # noqa: F401  (host params/msgq stand-ins before any openpilot import)
from tools.rivpilot.replay import native_solver

MPC_SOLVER_MODULE = native_solver.MODULE


def _ensure_solver_importable() -> None:
  """The compiled solver: a build kept outside the tree and named with --native-solver-dir / RIVPILOT_NATIVE_SOLVER_DIR
  (built or rebuilt there with --build-native when gcc is available; its record is verified against the files and the
  checkout, and it is refused rather than approximated when damaged), the tree's own build in CI, or a placeholder
  class so the planner module imports and the run uses a labelled approximation (never the placeholder)."""
  import importlib
  import sys
  from types import SimpleNamespace
  native_solver.prepare()  # raises NativeSolverError with the reason when a requested build does not verify
  try:
    importlib.import_module(MPC_SOLVER_MODULE)
  except ImportError:
    sys.modules[MPC_SOLVER_MODULE] = SimpleNamespace(AcadosOcpSolverCython=type("AcadosOcpSolverCython", (), {}))


_ensure_solver_importable()

from openpilot.cereal import custom, log as capnp_log, messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.exception_guard import log_exception
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import speed_guard
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import MapEvidence
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import CombinedSpeedControl
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import LOOKUP_PERIOD_S, Evidence, MapCorroboration, open_lookup
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import limit_freshness
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import target_ceiling
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode as SlaMode, OffsetType
from tools.rivpilot.replay import oracle_metrics

MPH = CV.MS_TO_MPH
DT = 0.05
LEAD_MIN_M = 1.0  # closed loop: a shifted lead under this range cannot be handed to the planner
ESTABLISHED_FRAMES = 10  # closed loop: radar frames (0.5 s) a lead must have been ahead of the plant to count a crossing
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]
PlanSource = capnp_log.LongitudinalPlan.LongitudinalPlanSource
PLANNER_SERVICES = ["carControl", "carState", "controlsState", "radarState", "modelV2", "selfdriveState", "vehicleParameters",
                    "liveMapDataSP", "carStateSP", "selfdriveStateSP", "gpsLocation", "gpsLocationSP", "gpsLocationExternal"]
OPTIONAL_SERVICES = ["liveMapDataSP", "carStateSP", "selfdriveStateSP", "gpsLocation", "gpsLocationSP", "gpsLocationExternal"]
SETTING_KEYS = ("SpeedLimitMode", "SpeedLimitOffsetType", "SpeedLimitValueOffset", "SpeedLimitPolicy", "RivPilotCombinedSpeed",
                "LegacySpeedControl", "LongitudinalPersonality", "IsMetric", "UbloxAvailable", "SmartCruiseControlMap",
                "SmartCruiseControlVision", "CurveSpeedControl", "SPStopDistance", "SPStopDistancePersonality", "SPFollowingTimeOffset",
                "SpeedLimitSignConfirmedRaise", "RivPilotSpeedRecovery")
PERSONALITIES = {"relaxed": capnp_log.LongitudinalPersonality.relaxed, "standard": capnp_log.LongitudinalPersonality.standard,
                 "aggressive": capnp_log.LongitudinalPersonality.aggressive}


def native_solver_available() -> bool:
  import importlib
  try:
    module = importlib.import_module(MPC_SOLVER_MODULE)
  except ImportError:
    return False
  return str(getattr(module, "__file__", "")).endswith(".so")


@dataclass
class OracleConfig:
  mode: str = "open"  # open | closed
  mpc: str = "auto"  # auto | native | recorded | synthetic
  settings: dict[str, str] = field(default_factory=dict)  # param overrides over the drive's recorded initData
  camera_from_can: bool = False  # decode the Rivian camera sign (ACM_tsrCmd) from the recorded CAN and publish it in carStateSP
  personality: str | None = None  # overrides selfdriveState.personality in every frame
  evidence: str | None = None  # clear | unknown | excluded: assume this map evidence instead of a lookup
  osm: list[str] = field(default_factory=list)  # control databases for the combined-speed map corroboration
  require_native: bool = False
  segments: tuple[int, int] | None = None
  plant: str = "default"  # closed loop: default | ideal
  label: str = "run"
  fidelity: str | None = None  # metrics.json of the cross-architecture fidelity run that qualifies the host solver for this run
  disable_guard: bool = False  # negative control for the deficit metric: the speed guard never announces (run is diagnostic)

  def solver(self) -> str:
    if self.mpc == "auto":
      return "native" if native_solver_available() else ("recorded" if self.mode == "open" else "synthetic")
    return self.mpc


class RecordedMpc:
  """APPROXIMATION: this frame's recorded longitudinalPlan solution in place of a solve. Exact for the recorded
  configuration in open loop, an approximation otherwise. The planner's interpolation, candidate selection and stop
  arbitration run unchanged on it."""
  label = "recorded longitudinalPlan solution (partial reconstruction, approximation: the log's trajectory, source and FCW stand in for the solve)"
  approximation = True

  def __init__(self, dt=DT):
    self.dt = dt
    self.v_solution = np.zeros(len(T_IDXS_MPC))
    self.a_solution = np.zeros(len(T_IDXS_MPC))
    self.j_solution = np.zeros(len(T_IDXS_MPC) - 1)
    self.crash_cnt = 0
    self.solution_status = 0
    self.solve_valid = True
    self.solve_time = 0.
    self.source = PlanSource.cruise
    self.stop_distance = 6.
    self.personality_linked = False
    self.t_follow_offset_pct = 0
    self.v_cruise_for_stop_gate = 0.
    self.recorded = None

  def set_weights(self, prev_accel_constraint, personality):
    pass

  def set_cur_state(self, v, a):
    pass

  def feed(self, plan):
    self.recorded = plan

  def update(self, model, radar, personality):
    plan = self.recorded
    if plan is None or len(plan.speeds) != CONTROL_N:
      self.v_solution[:] = float(model.velocity.x[0]) if model is not None and len(model.velocity.x) else 0.
      self.a_solution[:] = 0.
      self.j_solution[:] = 0.
      self.crash_cnt = 0
      self.source = PlanSource.cruise
      return
    self.v_solution = np.interp(T_IDXS_MPC, CONTROL_N_T_IDX, np.asarray(plan.speeds, dtype=float))
    self.a_solution = np.interp(T_IDXS_MPC, CONTROL_N_T_IDX, np.asarray(plan.accels, dtype=float))
    self.j_solution = np.interp(T_IDXS_MPC[:-1], CONTROL_N_T_IDX, np.asarray(plan.jerks, dtype=float))
    self.crash_cnt = 3 if plan.fcw else 0
    # the solve's own binding constraint is only known when the recorded publication came from it
    source = plan.longitudinalPlanSource
    self.source = source if source in (PlanSource.lead0, PlanSource.lead1) else PlanSource.cruise


class SyntheticMpcSeam:
  """APPROXIMATION: tools/rivpilot/sim's deterministic lead-following seam (closed loop without the native solver)."""
  label = "sim deterministic lead seam (approximation: no solve)"
  approximation = True

  def __new__(cls, dt=DT):
    from tools.rivpilot.sim.launch import SyntheticMPC
    mpc = SyntheticMPC(dt)
    mpc.stop_distance, mpc.personality_linked, mpc.t_follow_offset_pct, mpc.v_cruise_for_stop_gate = 6., False, 0, 0.
    mpc.label, mpc.approximation = cls.label, cls.approximation
    return mpc


class ObservedGuard(speed_guard.SpeedGuard):
  """The production speed guard, unchanged, keeping the inputs the planner handed it this frame so the oracle can
  evaluate the agreed predicates on its own from the recorded inputs rather than trust the guard's reason list."""
  def __init__(self):
    super().__init__()
    self.last_inputs = None

  def update(self, inputs):
    self.last_inputs = inputs
    return super().update(inputs)


class DisabledGuard(ObservedGuard):
  """A negative control: the production guard's inputs are kept, its output is always idle (no alert, no uncertain
  stop, no recovery). A run with it is a diagnostic of the deficit metric, never acceptance evidence."""
  def update(self, inputs):
    self.last_inputs = inputs
    self.output = speed_guard.GuardOutput()
    return self.output


class Publisher:
  """Real binary serialization at the planner's publication boundary."""
  def __init__(self):
    self.messages: dict[str, Any] = {}

  def send(self, service, message):
    with capnp_log.Event.from_bytes(message.to_bytes()) as decoded:
      self.messages[service] = decoded.to_dict()[service]


@dataclass
class Frame:
  route: str
  segment: int
  t: float
  seg_s: float
  v_ego: float  # the speed the planner saw this frame (recorded in open loop, plant in closed loop)
  v_rec: float  # the recorded speed
  v_cruise: float  # driver selection (m/s), nan when unset
  v_cruise_cluster: float
  long_active: bool
  engaged: bool
  gas: bool
  brake: bool
  force_decel: bool
  standstill: bool
  personality: str
  # targets
  v_target: float  # the SP planner's selected speed target (output_v_target)
  target_source: str  # cruise | sccVision | sccMap | speedLimitAssist | curveSpeed
  contract_target: float  # the build-4 contract target computed independently from the messages and run settings
  contract_state: str
  t_cruise: float
  t_sla: float
  t_sla_reported: float
  t_curve: float
  t_scc_vision: float
  t_scc_map: float
  sla_state: str
  sla_active: bool
  sla_enabled: bool
  sla_held_target: float
  limit: float  # the resolver's limit this frame (m/s, 0 none)
  limit_fresh: float  # the limit SLA was given after freshness/hold (fresh_limit.speed_limit)
  limit_final: float  # fresh limit + offset
  limit_applied: bool
  limit_lost_hold: bool
  limit_source: str
  # acceleration candidates and the selection
  a_mpc: float
  a_cruise: float
  a_e2e: float
  a_lead_bound: float
  a_hold: float
  a_model_raw: float
  curve_offset: float
  a_target: float
  plan_source: str
  should_stop: bool
  mpc_valid: bool
  fcw: bool
  # combined speed
  combined_active: bool
  model_controls: bool
  reason: str
  evidence: str
  map_status: str
  asking: bool
  suppressed: bool
  go: bool
  hold: str
  hold_stop: bool
  lead_guard: bool
  lead_brake: bool
  accel_allowed: bool
  model_valid: bool
  radar_valid: bool
  # leads (radarState leadOne and leadTwo as the planner saw them; in closed loop shifted to their recorded position)
  lead: bool
  lead_d: float
  lead_v: float
  lead_d_rec: float
  lead2: bool
  lead2_d: float
  lead2_v: float
  lead_id: int  # radarState radarTrackId of each slot (-1: model-only lead, no object identity); the slots are re-selected every
  lead2_id: int  # radar cycle, so an encounter's leads are followed by this identity, not by slot
  # model
  model_accel: float
  model_stop: bool
  plan_v_end: float
  # recorded planner outputs
  rec_a_target: float
  rec_source: str
  rec_should_stop: bool
  rec_v_target: float
  rec_target_source: str
  rec_sla_state: str
  rec_fcw: bool
  rec_speeds_max_err: float  # max |published - recorded| over the plan trajectory this frame (nan without a recorded plan)
  rec_accels_max_err: float
  events: str
  driver_button: bool = False
  # closed loop
  can_accel: float = float("nan")
  x_sim: float = float("nan")
  x_rec: float = float("nan")
  resynced: bool = False
  lead_crossed: bool = False  # closed loop: the plant drove through an established recorded lead since the previous frame
  lead_scene_invalid: bool = False  # closed loop: a recorded lead was already behind the plant on a radar update since the previous frame
  lead_crossings: int = 0  # closed loop: crossing events since the previous frame (several radar updates per model frame)
  lead_scene_invalid_updates: int = 0  # closed loop: invalid-scene radar updates since the previous frame
  # the planner's own explanation of the final acceleration (final_limiter) and the no-silent-slowdown guard
  a_curve_cand: float = float("nan")
  winner: str = ""
  limiter: str = ""
  model_authority: str = ""
  guard_state: str = ""
  guard_alert: bool = False
  guard_uncertain_stop: bool = False  # the guard's raw current-frame classification
  guard_uncertain_active: bool = False  # the debounced uncertain-stop episode the driver is shown (PR #51); the announcement
  guard_recovery: bool = False
  guard_reasons: str = ""
  guard_deficit_s: float = 0.
  # the guard's inputs this frame (speed_guard.GuardInputs), so the agreed predicates can be re-evaluated independently
  a_ego: float = float("nan")
  guard_base_target: float = float("nan")
  guard_base_source: str = ""
  guard_backing: str = ""
  guard_model_in: bool = False
  guard_combined_active: bool = False
  guard_mpc_lead: bool = False
  guard_lead_guard: bool = False
  guard_lead_stopped_close: bool = False
  guard_curve_cap: bool = False
  guard_limit_cap: bool = False
  guard_turn_accel_limit: float = float("inf")
  guard_hold_stop: bool = False
  guard_go: bool = False
  guard_inputs_healthy: bool = True
  guard_override: bool = False
  guard_force_decel: bool = False
  guard_uncorroborated_stop: bool = False
  guard_recovering_ramp: bool = False
  guard_clearance: bool = False
  guard_allowance_remaining: float = 0.
  # build 6 sign-confirmed raise (the planner's own state this frame) and the camera sign the planner was given
  sign_confirmed: bool = False  # an exact map and camera agreement is held
  sign_raise: bool = False  # the applied target is above the driver's selection because of it
  sign_event: str = ""  # confirm | hold | lapse | rearm | cancel:<driver|road|map|fault|reading|distance|error>
  sign_hold_m: float = float("nan")  # distance driven since the last agreement
  camera: float = float("nan")  # the camera reading the planner saw (m/s; 0 none)
  camera_fault: bool = False


def _segments(realdata: Path, route: str, window: tuple[int, int] | None) -> dict[int, Path]:
  out = {}
  for d in realdata.glob(f"{route}*--*"):
    if not d.is_dir():
      continue
    try:
      seg = int(d.name.rsplit("--", 1)[1])
    except ValueError:
      continue
    if window is not None and not window[0] <= seg <= window[1]:
      continue
    for name in ("rlog.zst", "rlog.bz2", "rlog"):
      if (d / name).is_file():
        out[seg] = d / name
        break
  return out


def read_segment(path: Path) -> list:
  from openpilot.tools.lib.logreader import _LogFileReader
  with warnings.catch_warnings():
    warnings.simplefilter("ignore", RuntimeWarning)
    return list(_LogFileReader(str(path), only_union_types=True, sort_by_time=True))


def recorded_provenance(events) -> dict[str, str]:
  """What recorded the drive (initData): the software version and commit the reproduction metric is only meaningful for."""
  for e in events:
    if e.which() == "initData":
      init = e.initData
      return {"version": str(init.version), "git_commit": str(init.gitCommit), "git_branch": str(init.gitBranch),
              "git_remote": str(init.gitRemote), "dirty": bool(init.dirty), "dongle_id_present": bool(str(init.dongleId))}
  return {}


def recorded_params(events) -> dict[str, bytes]:
  for e in events:
    if e.which() == "initData":
      out = {}
      for entry in e.initData.params.entries:
        key = entry.key.decode() if isinstance(entry.key, bytes) else str(entry.key)
        out[key] = bytes(entry.value)
      return out
  return {}


def _install_params(recorded: dict[str, bytes], overrides: dict[str, str]) -> Params:
  """The drive's recorded params with the run's overrides, in the host params stand-in for this run's prefix."""
  params = Params()
  store = getattr(params, "store", None)
  if store is None:
    raise RuntimeError("planner_oracle needs the host params stand-in (tools.rivpilot.tests.host_env); a compiled params store is live")
  for key, value in recorded.items():
    try:
      params.check_key(key)
    except Exception:
      log_exception(_install_params, "Replay skipped an unrecognized recorded param")
      continue
    store[key.encode()] = value
  for key, value in overrides.items():
    params.check_key(key)
    store[key.encode()] = str(value).encode()
  return params


def _trajectory_error(published, recorded) -> float:
  """Largest absolute difference between the published and the recorded plan trajectory (same length), else nan."""
  if published is None or recorded is None or len(published) == 0 or len(published) != len(recorded):
    return float("nan")
  return max(abs(float(a) - float(b)) for a, b in zip(published, recorded, strict=True))


def _plan_source_name(value) -> str:
  try:
    return str(value)
  except Exception:
    log_exception(_plan_source_name, "Replay plan source conversion failed")
    return repr(value)


_SP_SOURCE_NAMES = {int(v): k for k, v in custom.LongitudinalPlanSP.LongitudinalPlanSource.schema.enumerants.items()}


def _sp_source_name(value) -> str:
  """The SP planner's target source enum (custom.capnp) by name, whatever form the planner holds it in."""
  try:
    return _SP_SOURCE_NAMES.get(int(value), str(value))
  except (TypeError, ValueError):
    return str(value)


def _evidence_override(kind: str):
  mapping = {"clear": MapEvidence.CLEAR, "unknown": MapEvidence.UNKNOWN, "excluded": MapEvidence.EXCLUDED}
  evidence = mapping[kind]
  return lambda now=None: Evidence(kind=evidence, control_kind="", distance_m=0., applies=False, mono_time=now or 0., status="assumed",
                                   horizon_m=400., highway="")


class ContractTracker:
  """Input-derived SLA contract: qualified limits cap selection; an unqualified held
  cap can be released by a deliberate speed-up, until fresh qualification returns.
  Forced slowdown remains zero. The map-only ceiling is conservative for car limits
  and anticipated lower signs, which can tighten the production target further.
  """
  def __init__(self, assist: bool, offset_type: int, offset_value: float, metric: bool, gps_service: str):
    self.assist = assist
    self.offset_type, self.offset_value, self.metric = offset_type, offset_value, metric
    self.gps_service = gps_service
    self.candidate = None
    self.since = None
    self.applied = None
    self.last_seen = None
    self.retained = None
    self.state = "no_limit"
    self.selection_prev = None
    self.engaged_prev = False
    self.accel_prev = False
    self.release_toggle = 0

  def offset(self, limit: float) -> float:
    if self.offset_type == OffsetType.fixed:
      return self.offset_value * (CV.KPH_TO_MS if self.metric else CV.MPH_TO_MS)
    if self.offset_type == OffsetType.percentage:
      return 0.01 * self.offset_value * limit
    return 0.

  def current_map_limit(self, sm, now: float) -> float:
    try:
      lmd = sm["liveMapDataSP"]
      gps = sm[self.gps_service]
    except KeyError:
      return 0.
    if not (limit_freshness.message_is_live(sm, "liveMapDataSP", now) and limit_freshness.solution_is_unexpired(sm, now)
            and limit_freshness.message_is_live(sm, self.gps_service, now, limit_freshness.MAX_GPS_AGE) and gps.hasFix):
      return 0.
    limit = float(lmd.speedLimit) if lmd.speedLimitValid else 0.
    return limit if 0. < limit < 255. / 3.6 and math.isfinite(limit) else 0.

  def update(self, sm, now: float, selection: float, engaged: bool, forced: bool, raise_held: bool = False) -> tuple[float, str]:
    """`raise_held`: the planner holds a sign-confirmed agreement (build 6, opt-in) this frame, which lifts the selection cap
    to the limit-derived target; the limit, hold and ceiling are still this tracker's own."""
    if forced:
      # a forced slowdown wins over everything, with Assist on or off (the retention state keeps running below)
      self.state = "forced"
      if self.assist:
        self._track(sm, now, engaged, selection)
      return 0., self.state
    if not self.assist:
      self.state = "assist_off"
      return selection, self.state
    if not self._track(sm, now, engaged, selection):
      self.state = "disengaged"
      return selection, self.state
    if self.applied is not None:
      self.state = "fresh"
      limit_target = min(self.applied + self.offset(self.applied), target_ceiling())
      if raise_held:
        self.state = "sign_confirmed"
        return limit_target, self.state
      return min(selection, limit_target), self.state
    if self.retained is not None:
      self.state = "lost_retained"
      return min(selection, self.retained), self.state
    self.state = "no_limit"
    return selection, self.state

  def _track(self, sm, now: float, engaged: bool, selection: float | None = None) -> bool:
    """Advance the hold/grace/retention state; False while disengaged (which releases everything)."""
    limit = self.current_map_limit(sm, now)
    if limit != self.candidate:
      self.candidate, self.since = limit, now
    qualified = limit > 0. and now - self.since >= limit_freshness.HOLD
    from opendbc.car.structs import car
    accel_type, decel_type = car.CarState.ButtonEvent.Type.accelCruise, car.CarState.ButtonEvent.Type.decelCruise
    buttons = {int(getattr(b.type, "raw", b.type)) for b in getattr(sm["carState"], "buttonEvents", ())} if sm is not None else set()
    try:
      state = sm["selfdriveStateSP"]
      mask = state.buttonsPressed | (state.buttonsReleaseToggle ^ self.release_toggle)
      self.release_toggle = state.buttonsReleaseToggle
      buttons.update(int(b) for b in (accel_type, decel_type) if mask & (1 << int(b)))
    except (KeyError, AttributeError, TypeError):
      pass
    accel = int(accel_type) in buttons
    raised = (selection is not None and self.selection_prev is not None and selection > self.selection_prev + 1e-4
              and int(decel_type) not in buttons)
    cap = min(self.applied + self.offset(self.applied), target_ceiling()) if self.applied is not None else self.retained
    release = (engaged and self.engaged_prev and not qualified and cap is not None and
               (self.applied is None or limit <= 0.) and selection is not None and selection > cap + 1e-4 and
               ((accel and not self.accel_prev) or raised))
    self.selection_prev, self.engaged_prev, self.accel_prev = selection, engaged, accel
    if release:
      self.applied = self.retained = self.last_seen = None
    if not engaged:
      self.applied = self.retained = self.last_seen = None
      return False
    if qualified:
      self.applied, self.last_seen = limit, now
    elif self.applied is not None and now - self.last_seen > limit_freshness.GRACE:
      self.retained = min(self.applied + self.offset(self.applied), target_ceiling())
      self.applied = None
    return True


class Replay:
  def __init__(self, config: OracleConfig, recorded: dict[str, bytes], CP=None, CP_SP=None):
    self.config = config
    self.solver = config.solver()
    if config.require_native and self.solver != "native":
      raise RuntimeError("the native acados solver is not importable and --require-native was given")
    if self.solver == "native" and not native_solver_available():
      raise RuntimeError("--mpc native: the compiled acados solver is not importable")
    self.prefix = f"oracle-{uuid.uuid4().hex}"
    self._previous_prefix = os.environ.get("OPENPILOT_PREFIX")
    os.environ["OPENPILOT_PREFIX"] = self.prefix
    self.params = _install_params(recorded, config.settings)
    self.settings = {k: (self.params.get(k, return_default=True)) for k in SETTING_KEYS}
    from opendbc.car import structs
    from opendbc.car.rivian.interface import CarInterface
    from opendbc.car.rivian.values import CAR
    import importlib
    self.planner_module = importlib.import_module("openpilot.selfdrive.controls.lib.longitudinal_planner")
    self.cp = CarInterface.get_non_essential_params(CAR.RIVIAN_R1)
    self.cp.openpilotLongitudinalControl = True
    if CP is not None:
      for name in ("longitudinalActuatorDelay", "steerRatio", "wheelbase", "pcmCruise"):
        setattr(self.cp, name, getattr(CP, name))
    self.cp_sp = structs.CarParamsSP(pcmCruiseSpeed=bool(CP_SP.pcmCruiseSpeed) if CP_SP is not None else True)
    self.now = 0.
    lookup = open_lookup(config.osm) if config.osm else None
    self.map = MapCorroboration(lookup, clock=lambda: self.now, start_thread=False)
    self._mpc_patch = None
    original_mpc = self.planner_module.LongitudinalMpc
    original_combined = self.planner_module.CombinedSpeedControl
    try:
      if self.solver == "recorded":
        self.planner_module.LongitudinalMpc = RecordedMpc
      elif self.solver == "synthetic":
        self.planner_module.LongitudinalMpc = SyntheticMpcSeam
      self.planner_module.CombinedSpeedControl = lambda p: CombinedSpeedControl(p, self.map)
      self.planner = self.planner_module.LongitudinalPlanner(self.cp, self.cp_sp)
    finally:
      self.planner_module.LongitudinalMpc = original_mpc
      self.planner_module.CombinedSpeedControl = original_combined
    self.planner.speed_guard = DisabledGuard() if config.disable_guard else ObservedGuard()  # the same guard, with its inputs kept for the rows
    if self.solver == "native":
      assert type(self.planner.mpc).__name__ == "LongitudinalMpc" and type(self.planner.mpc.solver).__module__.endswith("acados_ocp_solver_pyx")
      self.solver_label = "native acados (production solver)"
    else:
      self.solver_label = self.planner.mpc.label
    if config.evidence:
      self.map.evidence = _evidence_override(config.evidence)
    self.gps_service = "gpsLocationExternal" if self.params.get_bool("UbloxAvailable") else "gpsLocation"
    services = list(dict.fromkeys(PLANNER_SERVICES))
    ignore = list(OPTIONAL_SERVICES)
    original_poller, original_sub_sock = messaging.Poller, messaging.sub_sock
    messaging.Poller, messaging.sub_sock = Mock, (lambda *a, **k: Mock())  # no sockets: the messages are fed in
    try:
      self.sm = messaging.SubMaster(services, poll="modelV2", ignore_alive=ignore, ignore_avg_freq=ignore, ignore_valid=ignore)
    finally:
      messaging.Poller, messaging.sub_sock = original_poller, original_sub_sock
    self.pm = Publisher()
    self.contract = ContractTracker(int(self.settings["SpeedLimitMode"]) == SlaMode.assist, int(self.settings["SpeedLimitOffsetType"]),
                                    float(self.settings["SpeedLimitValueOffset"]), bool(self.settings["IsMetric"]), self.gps_service)
    self.curve_offset = 0.
    self.frames: list[Frame] = []
    self.vehicle = ClosedLoopVehicle(self.cp, self.cp_sp, config.plant) if config.mode == "closed" else None
    self.x_rec = 0.
    self.last_t = None
    self.pairing: dict[str, int] = {}
    self.next_lookup = 0.
    self.release_toggle = None
    self.camera = None
    if config.camera_from_can:
      from openpilot.sunnypilot.selfdrive.car.rivian_tsr import RivianTSR
      self.camera = RivianTSR()
    self.counterfactual = {"frames": 0, "resyncs": 0, "lead_overtaken_frames": 0, "lead_scene_invalid_frames": 0, "lead_scene_invalid_updates": 0,
                           "lead_crossings": 0, "lead_crossing_min_separation_m": math.inf, "max_speed_divergence_mph": 0.}
    self._instrument()

  def _instrument(self):
    """Observation hooks only: the planner's code is unchanged. The SP planner's shadow hand-off records every
    speed-target candidate; the acceleration candidates come from the planner's own final-limiter explanation."""
    import importlib
    self.targets: dict[str, float] = {}
    sp_module = importlib.import_module("openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner")
    original_arbitrate = sp_module.shadow.arbitrate
    self._restore_arbitrate = (sp_module.shadow, original_arbitrate)

    def observed_arbitrate(planner, targets):
      self.targets = {_sp_source_name(k): float(v[0]) for k, v in targets.items()}
      return original_arbitrate(planner, targets)
    sp_module.shadow.arbitrate = observed_arbitrate
    curve = self.planner.curve_speed

    def observed_curve(model, roll, _update=curve.update):
      self.curve_offset = _update(model, roll)
      return self.curve_offset
    curve.update = observed_curve
    original_reset = self.planner.__class__._update_curve_speed

    def keep_hook(planner_self):
      before = planner_self.curve_speed
      original_reset(planner_self)
      if planner_self.curve_speed is not before:
        inner = planner_self.curve_speed.update

        def hooked(model, roll, _update=inner):
          self.curve_offset = _update(model, roll)
          return self.curve_offset
        planner_self.curve_speed.update = hooked
    self.planner._update_curve_speed = lambda: keep_hook(self.planner)

  def close(self):
    shadow_module, original = self._restore_arbitrate
    shadow_module.arbitrate = original
    if self._previous_prefix is None:
      os.environ.pop("OPENPILOT_PREFIX", None)
    else:
      os.environ["OPENPILOT_PREFIX"] = self._previous_prefix

  # ---- per-frame
  def run_segment(self, route: str, segment: int, events) -> None:
    pending: dict[str, Any] = {}
    start = next((e.logMonoTime for e in events if e.which() == "sentinel"), events[0].logMonoTime if events else 0)
    original_monotonic = time.monotonic
    time.monotonic = lambda: self.now
    try:
      for evt in events:
        kind = evt.which()
        if self.camera is not None:
          if kind == "can":
            self.camera.update([(0, [(int(m.address), bytes(m.dat), int(m.src)) for m in evt.can])], evt.logMonoTime / 1e9)
          elif kind == "carStateSP":
            evt = self._camera_overlay(evt)
        if kind not in self.sm.services:
          continue
        if self.config.personality and kind == "selfdriveState":
          builder = evt.as_builder()
          builder.selfdriveState.personality = PERSONALITIES[self.config.personality]
          evt = builder.as_reader()
        if kind == "carState":
          self._integrate_recorded(evt)  # the recorded speed, before the plant's speed replaces it
          if self.vehicle is not None:
            evt = self.vehicle.carstate(evt)
            self.vehicle.tick(evt, self.pm.messages.get("longitudinalPlan"), evt.logMonoTime / 1e9)
        if self.vehicle is not None and kind == "controlsState":
          evt = self.vehicle.controlsstate(evt)
        if self.vehicle is not None and kind == "radarState":
          evt = self.vehicle.radarstate(evt, self.x_rec)
        pending[kind] = evt
        if kind != "modelV2":
          continue
        t = evt.logMonoTime / 1e9
        self.now = t
        self.sm.update_msgs(t, list(pending.values()))
        pending.clear()
        self.planner.sla.update_buttons(self.sm["selfdriveStateSP"].buttonsReleaseToggle)
        if self.map is not None and t >= self.next_lookup:
          self.map.step()
          self.next_lookup = t + LOOKUP_PERIOD_S
        self._frame(route, segment, t, (evt.logMonoTime - start) / 1e9)
    finally:
      time.monotonic = original_monotonic

  def _camera_overlay(self, evt):
    """The recorded carStateSP with the camera sign fields the observer derives from the recorded CAN at this moment, as
    card.py publishes them (the recordings predate the observer, so the recorded fields are empty)."""
    from openpilot.sunnypilot.selfdrive.car.rivian_tsr import publish_shadow
    builder = evt.as_builder()
    speed = self.camera.update([], evt.logMonoTime / 1e9)
    publish_shadow(builder.carStateSP, speed, 0., 0., 0, 0., False, fault=self.camera.fault, faults=self.camera.faults, session=self.camera.session)
    return builder.as_reader()

  def _integrate_recorded(self, cs_event) -> None:
    """The recorded vehicle's travel, from the recorded carState (closed loop shifts leads by x_rec - plant x)."""
    t = cs_event.logMonoTime / 1e9
    if self.last_t is not None and 0. < t - self.last_t < 1.:
      self.x_rec += float(cs_event.carState.vEgo) * (t - self.last_t)
    self.last_t = t

  def _frame(self, route: str, segment: int, t: float, seg_s: float) -> None:
    sm, p = self.sm, self.planner
    cs, ctrl, md, radar = sm["carState"], sm["controlsState"], sm["modelV2"], sm["radarState"]
    if self.solver == "recorded":
      p.mpc.feed(self._recorded_plan)
    p.update(sm)
    p.publish(sm, self.pm)
    plan = self.pm.messages["longitudinalPlan"]
    plan_sp = self.pm.messages["longitudinalPlanSP"]
    v_cruise_kph = float(cs.vCruise)
    selection = min(v_cruise_kph, V_CRUISE_MAX) * CV.KPH_TO_MS if v_cruise_kph != V_CRUISE_UNSET else float("nan")
    long_off = str(ctrl.longControlState) == "off"
    engaged = bool(sm["carControl"].enabled)
    long_active = not long_off and v_cruise_kph != V_CRUISE_UNSET
    forced = bool(ctrl.forceDecel)
    driver_choice = self._driver_speed_choice(sm)
    sign = getattr(p, "sign_raise", None)
    contract, contract_state = self.contract.update(sm, t, selection if math.isfinite(selection) else 0., engaged, forced,
                                                    raise_held=bool(getattr(sign, "active", False)))
    limiter = p.final_limiter  # device-patch speed-guard: every candidate the planner chose between, by kind
    cands = {c.kind: float(c.accel) for c in limiter.candidates}
    nan = float("nan")
    a_mpc, a_cruise, a_e2e, a_hold = cands.get("mpc", nan), cands.get("cruise", nan), cands.get("model", nan), cands.get("holdStop", nan)
    a_lead = cands.get("leadGuard", cands.get("leadBrake", nan))
    guard = p.guard
    targets = self.targets
    lead = radar.leadOne
    fresh = p.fresh_limit
    rec_plan = self._recorded_plan
    rec_sp = self._recorded_plan_sp
    personality = str(sm["selfdriveState"].personality)
    events = ",".join(str(e) for e in plan_sp.get("events", [])) if isinstance(plan_sp.get("events"), list) else ""
    frame = Frame(
      route=route, segment=segment, t=t, seg_s=seg_s,
      v_ego=float(cs.vEgo), v_rec=float(self._recorded_v if self.vehicle is not None else cs.vEgo),
      v_cruise=selection, v_cruise_cluster=float(cs.vCruiseCluster) * CV.KPH_TO_MS if float(cs.vCruiseCluster) != V_CRUISE_UNSET else float("nan"),
      long_active=long_active, engaged=engaged, gas=bool(cs.gasPressed), brake=bool(cs.brakePressed), force_decel=forced,
      standstill=bool(cs.standstill), personality=personality,
      v_target=float(p.output_v_target), target_source=_sp_source_name(p.source), contract_target=contract, contract_state=contract_state,
      t_cruise=targets.get("cruise", float("nan")), t_sla=targets.get("speedLimitAssist", float("nan")),
      t_sla_reported=float(getattr(p.sla, "reported_v_target", p.sla.output_v_target)),
      t_curve=targets.get("curveSpeed", float("nan")), t_scc_vision=targets.get("sccVision", float("nan")), t_scc_map=targets.get("sccMap", float("nan")),
      sla_state=str(plan_sp["speedLimit"]["assist"]["state"]), sla_active=bool(p.sla.is_active), sla_enabled=bool(p.sla.is_enabled),
      sla_held_target=float(plan_sp["speedLimit"]["assist"]["heldTarget"]),
      limit=float(p.resolver.speed_limit), limit_fresh=float(fresh.speed_limit), limit_final=float(fresh.speed_limit_final),
      limit_applied=fresh.applied is not None, limit_lost_hold=fresh.applied is None and fresh.last_target is not None,
      limit_source=str(plan_sp["speedLimit"]["resolver"]["source"]),
      a_mpc=a_mpc, a_cruise=a_cruise, a_e2e=a_e2e, a_lead_bound=a_lead, a_hold=a_hold,
      a_model_raw=float(md.action.desiredAcceleration), curve_offset=float(self.curve_offset),
      a_target=float(plan["aTarget"]), plan_source=str(plan["longitudinalPlanSource"]), should_stop=bool(plan["shouldStop"]),
      mpc_valid=bool(p.combined_mpc_valid), fcw=bool(plan["fcw"]),
      combined_active=bool(p.combined_active), model_controls=bool(plan_sp["combinedSpeed"]["modelControls"]),
      reason=str(plan_sp["combinedSpeed"]["reason"]), evidence=str(plan_sp["combinedSpeed"]["mapEvidence"]),
      map_status=str(plan_sp["combinedSpeed"]["mapStatus"]), asking=bool(plan_sp["combinedSpeed"]["asking"]),
      suppressed=bool(plan_sp["combinedSpeed"]["suppressed"]), go=bool(plan_sp["combinedSpeed"]["go"]), hold=str(plan_sp["combinedSpeed"]["hold"]),
      hold_stop=bool(plan_sp["combinedSpeed"]["holdStop"]), lead_guard=p.combined_lead_guard_remaining > 1e-6,
      lead_brake=p.combined_lead_brake_remaining > 1e-6, accel_allowed=bool(p.combined_speed.acceleration_allowed) if p.combined_active else True,
      model_valid=bool(p.model_valid), radar_valid=bool(sm.valid["radarState"] and sm.alive["radarState"]),
      lead=bool(lead.present), lead_d=float(lead.dRel), lead_v=float(lead.vLead),
      lead_d_rec=float(self._recorded_lead_d if self.vehicle is not None else lead.dRel),
      lead2=bool(radar.leadTwo.present), lead2_d=float(radar.leadTwo.dRel), lead2_v=float(radar.leadTwo.vLead),
      lead_id=int(lead.radarTrackId) if lead.present else -1, lead2_id=int(radar.leadTwo.radarTrackId) if radar.leadTwo.present else -1,
      model_accel=float(md.action.desiredAcceleration), model_stop=bool(md.action.shouldStop),
      plan_v_end=float(md.velocity.x[-1]) if len(md.velocity.x) else float("nan"),
      rec_a_target=float(rec_plan.aTarget) if rec_plan is not None else float("nan"),
      rec_source=str(rec_plan.longitudinalPlanSource) if rec_plan is not None else "",
      rec_should_stop=bool(rec_plan.shouldStop) if rec_plan is not None else False,
      rec_v_target=float(rec_sp.vTarget) if rec_sp is not None else float("nan"),
      rec_target_source=_sp_source_name(rec_sp.longitudinalPlanSource) if rec_sp is not None else "",
      rec_sla_state=str(rec_sp.speedLimit.assist.state) if rec_sp is not None else "",
      rec_fcw=bool(rec_plan.fcw) if rec_plan is not None else False,
      rec_speeds_max_err=_trajectory_error(plan.get("speeds"), rec_plan.speeds if rec_plan is not None else None),
      rec_accels_max_err=_trajectory_error(plan.get("accels"), rec_plan.accels if rec_plan is not None else None),
      events=events, driver_button=driver_choice,
      a_curve_cand=cands.get("curve", nan), winner=str(limiter.winner), limiter=str(limiter.limiter), model_authority=str(limiter.model_authority),
      guard_state=str(getattr(guard.state, "value", guard.state)), guard_alert=bool(guard.alert), guard_uncertain_stop=bool(guard.uncertain_stop),
      guard_uncertain_active=bool(getattr(guard, "uncertain_active", guard.uncertain_stop)),
      guard_recovery=bool(guard.recovery), guard_reasons=",".join(str(getattr(r, "value", r)) for r in guard.reasons),
      guard_deficit_s=float(guard.deficit_s),
    )
    if sign is not None:
      frame.sign_confirmed, frame.sign_raise = bool(sign.active), bool(sign.above_selection)
      frame.sign_event, frame.sign_hold_m = str(sign.event), float(sign.distance) if sign.active else float("nan")
    try:
      cssp = sm["carStateSP"]
      frame.camera = float(cssp.rivianCameraLimit) if cssp.rivianCameraLimitValid else 0.
      frame.camera_fault = bool(cssp.rivianCameraFault)
    except (KeyError, AttributeError):
      pass
    gi = getattr(p.speed_guard, "last_inputs", None)
    if gi is not None:
      frame.a_ego, frame.guard_base_target, frame.guard_base_source = float(gi.a_ego), float(gi.base_target), str(gi.base_source)
      frame.guard_backing = str(getattr(gi.backing, "name", gi.backing))
      frame.guard_model_in, frame.guard_combined_active, frame.guard_mpc_lead = bool(gi.model_in), bool(gi.combined_active), bool(gi.mpc_lead)
      frame.guard_lead_guard, frame.guard_lead_stopped_close = bool(gi.lead_guard), bool(gi.lead_stopped_close)
      frame.guard_curve_cap, frame.guard_limit_cap = bool(gi.base_is_curve_cap), bool(gi.base_is_limit_cap)
      frame.guard_turn_accel_limit, frame.guard_hold_stop, frame.guard_go = float(gi.turn_accel_limit), bool(gi.hold_stop), bool(gi.go)
      frame.guard_inputs_healthy, frame.guard_override, frame.guard_force_decel = bool(gi.inputs_healthy), bool(gi.override), bool(gi.force_decel)
      frame.guard_uncorroborated_stop, frame.guard_recovering_ramp = bool(gi.uncorroborated_stop), bool(gi.recovering_ramp)
      frame.guard_clearance, frame.guard_allowance_remaining = bool(gi.clearance), float(guard.allowance_remaining)
    if self.vehicle is not None:
      frame.can_accel = self.vehicle.last_can
      frame.x_sim = self.vehicle.plant.x
      frame.x_rec = self.x_rec
      frame.resynced = self.vehicle.resynced_this_frame
      if frame.resynced and not (self.frames and self.frames[-1].resynced):
        self.counterfactual["resyncs"] += 1
      self.vehicle.resynced_this_frame = False
      self.counterfactual["frames"] += 1
      self.counterfactual["max_speed_divergence_mph"] = max(self.counterfactual["max_speed_divergence_mph"],
                                                            abs(frame.v_ego - frame.v_rec) * MPH)
      # cumulative records, consumed per model frame: nothing between two frames is lost
      crossings, invalid = self.vehicle.consume_events()
      frame.lead_crossings, frame.lead_scene_invalid_updates = crossings, invalid
      frame.lead_crossed, frame.lead_scene_invalid = crossings > 0, invalid > 0
      self.counterfactual["lead_overtaken_frames"] += int(invalid > 0)
      self.counterfactual["lead_scene_invalid_frames"] += int(invalid > 0)
      self.counterfactual["lead_scene_invalid_updates"] += invalid
      self.counterfactual["lead_crossings"] += crossings
      if crossings:
        self.counterfactual["lead_crossing_min_separation_m"] = min(self.counterfactual["lead_crossing_min_separation_m"],
                                                                    self.vehicle.min_crossing_separation)
    self.frames.append(frame)

  def _driver_speed_choice(self, sm) -> bool:
    """A cruise-button edge this frame (carState edges or selfdrived's accumulated indications)."""
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import BUTTONS, BUTTON_MASK
    cs = sm["carState"]
    if any(b.type in BUTTONS for b in cs.buttonEvents):
      return True
    try:
      state = sm["selfdriveStateSP"]
    except KeyError:
      return False
    toggle = int(state.buttonsReleaseToggle)
    released = 0 if self.release_toggle is None else toggle ^ self.release_toggle
    self.release_toggle = toggle
    return bool((int(state.buttonsPressed) | released) & BUTTON_MASK)

  # recorded planner outputs, kept alongside (the planner never sees them)
  _recorded_plan = None
  _recorded_plan_sp = None
  _recorded_v = 0.
  _recorded_lead_d = 0.

  def run(self, route: str, segments: dict[int, Path]) -> list[Frame]:
    for segment, path in sorted(segments.items()):
      events = read_segment(path)
      self.run_events(route, segment, events)
    return self.frames

  def run_events(self, route: str, segment: int, events) -> None:
    # recorded outputs are read ahead of the planner's own messages so the row compares like with like
    sidecar = _Sidecar(self, events)
    for key, value in sidecar.stats.items():
      self.pairing[key] = self.pairing.get(key, 0) + value
    sidecar.install()
    try:
      self.run_segment(route, segment, events)
    finally:
      sidecar.remove()


class _Sidecar:
  """Keeps the recorded longitudinalPlan/longitudinalPlanSP (and the recorded speed/lead in closed loop) that belong to
  each model frame, without exposing them to the planner. A recorded plan belongs to the model frame whose
  logMonoTime its modelMonoTime names (plannerd stamps it so), whatever the log order; longitudinalPlanSP carries no
  such stamp and is published in the same call right after its plan, so it is the first one logged after that plan.
  A model frame with no plan (skipped by plannerd) keeps none; a second plan for the same frame is a duplicate and
  ignored; a plan naming no model frame is unpaired. The counts are the run's "pairing" record."""
  def __init__(self, replay: Replay, events):
    self.replay = replay
    self.by_time: dict[int, list] = {}
    self.stats = {"model_frames": 0, "paired": 0, "missing": 0, "duplicates": 0, "unpaired_plans": 0, "unstamped_plans": 0}
    v = lead_d = 0.
    for e in events:
      k = e.which()
      if k == "modelV2":
        self.by_time[e.logMonoTime] = [None, None, v, lead_d]
      elif k == "carState":
        v = float(e.carState.vEgo)
      elif k == "radarState":
        lead_d = float(e.radarState.leadOne.dRel)
    last_plan_key = None
    for e in events:
      k = e.which()
      if k == "longitudinalPlan":
        key = int(e.longitudinalPlan.modelMonoTime)
        if key == 0:
          self.stats["unstamped_plans"] += 1
          last_plan_key = None
        elif key not in self.by_time:
          self.stats["unpaired_plans"] += 1
          last_plan_key = None
        elif self.by_time[key][0] is not None:
          self.stats["duplicates"] += 1
          last_plan_key = None
        else:
          self.by_time[key][0] = e.longitudinalPlan
          last_plan_key = key
      elif k == "longitudinalPlanSP" and last_plan_key is not None and self.by_time[last_plan_key][1] is None:
        self.by_time[last_plan_key][1] = e.longitudinalPlanSP
    self.stats["model_frames"] = len(self.by_time)
    self.stats["paired"] = sum(1 for entry in self.by_time.values() if entry[0] is not None)
    self.stats["missing"] = self.stats["model_frames"] - self.stats["paired"]
    self._orig = replay._frame

  def install(self):
    replay = self.replay
    by_time = self.by_time
    orig = self._orig

    def frame(route, segment, t, seg_s):
      plan, plan_sp, v, lead_d = by_time.get(int(round(t * 1e9)), (None, None, 0., 0.))
      replay._recorded_plan, replay._recorded_plan_sp, replay._recorded_v, replay._recorded_lead_d = plan, plan_sp, v, lead_d
      orig(route, segment, t, seg_s)
    replay._frame = frame

  def remove(self):
    self.replay._frame = self._orig


class ClosedLoopVehicle:
  """Published plan -> LongControl (100 Hz) -> Rivian CarController -> decoded 0x160 -> RivianPlant, as tools/rivpilot/sim.
  Re-syncs to the recorded speed while recorded longitudinal control is inactive."""
  def __init__(self, cp, cp_sp, plant: str):
    from types import SimpleNamespace
    from opendbc.car import structs
    from opendbc.car.rivian.carcontroller import CarController
    from opendbc.car.rivian.values import CarControllerParams
    from openpilot.selfdrive.controls.lib.longcontrol import LongControl
    from tools.rivpilot.sim.rivian_plant import PlantConfig, RivianPlant
    from tools.rivpilot.sim.launch import decode_longitudinal
    self.structs, self.decode, self.limits = structs, decode_longitudinal, (CarControllerParams.ACCEL_MIN, CarControllerParams.ACCEL_MAX)
    self.plant = RivianPlant(PlantConfig.ideal() if plant == "ideal" else PlantConfig())
    self.long = LongControl(cp, cp_sp)
    self.controller = CarController({"pt": "rivian_primary_actuator"}, cp, cp_sp)
    self.cs = SimpleNamespace(out=structs.CarState(), vdm_adas_status=[], hands_on_level=1, eac_status=1, eac_error_code=0,
                              acm_lka_hba_cmd=dict.fromkeys(("ACM_hbaSysState", "ACM_hbaLamp", "ACM_hbaOnOffState", "ACM_slifOnOffState"), 0),
                              sccm_wheel_touch=dict.fromkeys(("SCCM_WheelTouch_Counter", "SCCM_WheelTouch_HandsOn", "SCCM_WheelTouch_CapacitiveValue",
                                                              "SCCM_WheelTouch_Calibration", "SCCM_WheelTouch_ResistiveValue"), 0))
    self.last_can = 0.
    self.active = False
    self.resynced_this_frame = False
    self.lead_crossed = False  # the latest radar update
    self.lead_scene_invalid = False
    self.last_crossing_separation = math.inf
    self.min_crossing_separation = math.inf
    self.crossings_total = 0  # cumulative records (every radar update), consumed by the replay per model frame
    self.scene_invalid_total = 0
    self._consumed = (0, 0)
    self.first = True
    # per radar lead: consecutive radar frames seen ahead of the plant (shifted) and the smallest separation seen
    self.encounters = {"leadOne": [0, math.inf], "leadTwo": [0, math.inf]}

  def tick(self, cs_event, plan: dict | None, t: float) -> None:
    """One 100 Hz control step on a recorded carState (already rewritten with the plant's speed)."""
    cs = cs_event.carState
    self.active = bool(cs.cruiseState.enabled) and bool(self._rec_long_active) and plan is not None
    a_target, should_stop = (float(plan["aTarget"]), bool(plan["shouldStop"])) if plan is not None else (0., False)
    a = float(self.long.update(self.active, cs, a_target, should_stop, self.limits))
    cc = self.structs.CarControl(enabled=self.active, longActive=self.active)
    cc.actuators.accel, cc.actuators.longControlState = a, self.long.long_control_state
    cc.cruiseControl.cancel = not self.active
    self.cs.out = self.structs.CarState(vEgo=float(cs.vEgo), aEgo=float(cs.aEgo), standstill=bool(cs.standstill), gasPressed=bool(cs.gasPressed),
                                        brakePressed=bool(cs.brakePressed))
    self.cs.out.cruiseState.enabled = self.active
    _, messages = self.controller.update(cc.as_reader(), self.structs.CarControlSP(), self.cs, int(t * 1e9))
    wire = self.decode(messages)
    self.last_can = wire.accel
    if not self.active:
      # recorded driver in control: follow the recorded speed exactly (re-sync), nothing is commanded
      self.resynced_this_frame = True
      self.plant.v = self.plant.measured_v = float(self._rec_v)
      self.plant.a = self.plant.measured_a = float(self._rec_a)
      self.plant.x += self.plant.v * 0.01
      return
    self.plant.step(wire.accel, driver_brake=bool(cs.brakePressed), interface_enable=wire.interface_enable, hold_request=wire.hold_request)

  _rec_v = 0.
  _rec_a = 0.
  _rec_long_active = False

  def consume_events(self) -> tuple[int, int]:
    """(crossings, invalid-scene updates) recorded since the previous call; the totals stay."""
    crossings = self.crossings_total - self._consumed[0]
    invalid = self.scene_invalid_total - self._consumed[1]
    self._consumed = (self.crossings_total, self.scene_invalid_total)
    return crossings, invalid

  def carstate(self, evt):
    cs = evt.carState
    self._rec_v, self._rec_a = float(cs.vEgo), float(cs.aEgo)
    if self.first:
      self.plant.v = self.plant.measured_v = self._rec_v
      self.first = False
    builder = evt.as_builder()
    b = builder.carState
    b.vEgo = b.vEgoRaw = float(self.plant.measured_v)
    b.aEgo = float(self.plant.measured_a)
    b.standstill = self.plant.measured_v < 0.01
    return builder.as_reader()

  def controlsstate(self, evt):
    self._rec_long_active = str(evt.controlsState.longControlState) != "off"
    builder = evt.as_builder()
    builder.controlsState.longControlState = self.long.long_control_state
    return builder.as_reader()

  def radarstate(self, evt, x_rec: float):
    """Each radar lead shifted to its recorded absolute position. A lead whose shifted range falls under LEAD_MIN_M
    cannot be handed to the planner (the solver clips negative ranges into an immediate crash). Two cases, kept apart:
    the plant drove up to and through a lead it had been seeing (an established encounter, ESTABLISHED_FRAMES
    consecutive radar frames ahead): a crossing, counted with the smallest separation seen, which invalidates the
    run's lead-safety acceptance; or the lead was already behind the plant when it first appeared (the counterfactual
    offset put the plant past it): an invalid scene frame, counted. In both cases the planner sees no lead there,
    which is never evidence of a clear road: the metrics treat those frames as inconclusive.

    Production's MPC takes the lead range, speed and matched model probability from radarState (radard's matching is
    in the log) and only the model lead's acceleration from modelV2.leadsV3; its own x is not consumed
    (long_mpc.process_lead). modelV2 is therefore left exactly as recorded."""
    shift = x_rec - self.plant.x  # positive: the simulated vehicle is behind the recorded one
    builder = evt.as_builder()
    self.lead_crossed = self.lead_scene_invalid = False
    for name in ("leadOne", "leadTwo"):
      lead = getattr(builder.radarState, name)
      history = self.encounters[name]
      if not lead.present:
        history[0], history[1] = 0, math.inf
        continue
      d = float(lead.dRel) + shift
      if d < LEAD_MIN_M:
        if history[0] >= ESTABLISHED_FRAMES:
          self.lead_crossed = True
          self.crossings_total += 1
          self.last_crossing_separation = min(history[1], max(d, 0.))
          self.min_crossing_separation = min(self.min_crossing_separation, self.last_crossing_separation)
        else:
          self.lead_scene_invalid = True
          self.scene_invalid_total += 1
        history[0], history[1] = 0, math.inf
        lead.present = lead.radar = False
        lead.dRel = lead.vRel = lead.vLead = lead.modelProb = 0.
        continue
      history[0] += 1
      history[1] = min(history[1], d)
      lead.dRel = d
      lead.vRel = float(lead.vLead) - float(self.plant.measured_v)
    return builder.as_reader()


# ---- outputs

def read_frames(path: Path) -> list[dict]:
  """A frames.csv back as the text rows the metrics work on."""
  with path.open(newline="") as f:
    return list(csv.DictReader(f))


def write_frames(frames: list[Frame], path: Path) -> None:
  with path.open("w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=[fl.name for fl in fields(Frame)])
    writer.writeheader()
    for frame in frames:
      writer.writerow(asdict(frame))


def run_route(config: OracleConfig, realdata: Path, route: str, out: Path, controls=None, baseline=None) -> dict:
  """Replay one archived route (its rlog segments under `realdata`) and write frames.csv, metrics.json and report.md."""
  segments = _segments(realdata, route, config.segments)
  if not segments:
    raise SystemExit(f"no segments for {route} under {realdata}")
  def events_by_segment():
    for segment, path in sorted(segments.items()):
      yield segment, read_segment(path)

  return run_segments(config, route, events_by_segment(), out, controls=controls, baseline=baseline)


def run_segments(config: OracleConfig, route: str, segments, out: Path, controls=None, baseline=None, first_events=None) -> dict:
  """Replay `segments`, an iterable of (segment, events) in log order, through one planner and write the outputs.
  `first_events` (default: the first segment's) supplies the recorded params and car params."""
  segments = iter(segments)
  if first_events is None:
    first_segment, first_events = next(segments)
    segments = itertools.chain([(first_segment, first_events)], segments)
  recorded = recorded_params(first_events)
  provenance = recorded_provenance(first_events)
  cp = next((e.carParams for e in first_events if e.which() == "carParams"), None)
  cp_sp = next((e.carParamsSP for e in first_events if e.which() == "carParamsSP"), None)
  replay = Replay(config, recorded, cp, cp_sp)
  seen = []
  try:
    for segment, events in segments:
      replay.run_events(route, segment, events)
      seen.append(segment)
    frames = replay.frames
    out.mkdir(parents=True, exist_ok=True)
    write_frames(frames, out / "frames.csv")
    rows = [asdict(fr) for fr in frames]
    run = {"label": config.label, "route": route, "mode": config.mode, "solver": replay.solver, "solver_label": replay.solver_label,
           "solver_is_approximation": replay.solver != "native", "settings": {k: str(v) for k, v in replay.settings.items()},
           "overrides": dict(config.settings), "personality": config.personality or "recorded", "evidence": config.evidence or "lookup",
           "osm": [str(p) for p in config.osm], "segments": seen, "frames": len(frames), "recorded_by": provenance, "out": str(out),
           "pairing": dict(replay.pairing), "counterfactual": replay.counterfactual if config.mode == "closed" else None,
           "native_solver": (dict(native_solver.RECORD) if native_solver.RECORD else
                             native_solver.unverified_record("in-tree native binding without a provenance record (not built through "
                                                             + f"{native_solver.DIR_ARG} {native_solver.BUILD_ARG}): diagnostic only")
                             if replay.solver == "native" else None),
           "guard_disabled": bool(config.disable_guard)}
    if run["native_solver"] is not None:
      # the host is x86_64, the device aarch64: a locally built solver qualifies for acceptance only through a measured
      # fidelity check against what the device logged (this run, when it is the build-3 open-loop one, or the --fidelity run given)
      if config.fidelity:
        run["native_solver"]["fidelity"] = oracle_metrics.load_fidelity(Path(config.fidelity), run["native_solver"])
      else:
        run["native_solver"]["fidelity"] = oracle_metrics.fidelity(oracle_metrics.reproduction(rows), run)
    metrics = oracle_metrics.compute(rows, controls=controls, baseline=baseline, run=run)
    (out / "metrics.json").write_text(json.dumps(metrics, indent=1, default=_json_default) + "\n")
    (out / "report.md").write_text(oracle_metrics.report(metrics))
    return metrics
  finally:
    replay.close()


def _json_default(value):
  if isinstance(value, (np.floating, np.integer)):
    return value.item()
  if isinstance(value, float) and not math.isfinite(value):
    return None
  raise TypeError(repr(value))


def parse_setting(text: str) -> tuple[str, str]:
  key, _, value = text.partition("=")
  if not key or not value:
    raise argparse.ArgumentTypeError(f"--set expects KEY=VALUE, got {text!r}")
  return key, value


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--realdata", type=Path, required=True)
  parser.add_argument("--out", type=Path, required=True)
  parser.add_argument("--mode", choices=["open", "closed"], default="open")
  parser.add_argument("--mpc", choices=["auto", "native", "recorded", "synthetic"], default="auto")
  parser.add_argument("--require-native", action="store_true")
  parser.add_argument(native_solver.DIR_ARG, metavar="DIR", help="the production solver built on this host, kept outside the tree and "
                      + f"verified before use; also {native_solver.DIR_ENV}")
  parser.add_argument(native_solver.BUILD_ARG, action="store_true", help="build (or rebuild a stale) production solver into that directory "
                      + f"with gcc before the replay; also {native_solver.BUILD_ENV}=1")
  parser.add_argument("--set", action="append", default=[], type=parse_setting, metavar="KEY=VALUE", help="param override, repeatable")
  parser.add_argument("--personality", choices=sorted(PERSONALITIES))
  parser.add_argument("--evidence", choices=["clear", "unknown", "excluded"], help="assume this map evidence instead of a lookup")
  parser.add_argument("--osm", action="append", default=[], help="control database(s) for the combined-speed map corroboration")
  parser.add_argument("--controls", type=Path, help="labelled controls CSV (route,segment,seg_s,kind,expected)")
  parser.add_argument("--baseline", type=Path, help="metrics.json of the baseline run for lead comparisons")
  parser.add_argument("--fidelity", type=Path, help="metrics.json of the build-3 open-loop run on the same host solver that measured its "
                      + "cross-architecture fidelity (needed for any other native run to count as evidence)")
  parser.add_argument("--segments", help="first-last segment window, e.g. 10-25")
  parser.add_argument("--plant", choices=["default", "ideal"], default="default")
  parser.add_argument("--label", default="run")
  parser.add_argument("--disable-guard", action="store_true", help="negative control: the speed guard never announces; the run is diagnostic")
  parser.add_argument("--camera-from-can", action="store_true", help="decode the Rivian camera sign from the recorded CAN (ACM_tsrCmd) and "
                      + "publish it in carStateSP as card.py does, for drives recorded before the observer existed")
  parser.add_argument("routes", nargs="+")
  args = parser.parse_args(argv)
  window = None
  if args.segments:
    a, _, b = args.segments.partition("-")
    window = (int(a), int(b or a))
  config = OracleConfig(mode=args.mode, mpc=args.mpc, settings=dict(args.set), personality=args.personality, evidence=args.evidence,
                        osm=args.osm, require_native=args.require_native, segments=window, plant=args.plant, label=args.label,
                        fidelity=str(args.fidelity) if args.fidelity else None, disable_guard=args.disable_guard,
                        camera_from_can=args.camera_from_can)
  controls = oracle_metrics.load_controls(args.controls) if args.controls else None
  baseline = json.loads(args.baseline.read_text()) if args.baseline else None
  for route in args.routes:
    try:
      metrics = run_route(config, args.realdata, route, args.out / route, controls, baseline)
    except RuntimeError as error:  # the solver the run insists on is not available: refuse, never approximate silently
      print(f"{route}: {error}", file=sys.stderr)
      return 2
    print(f"{route}: {metrics['run']['solver_label']}; {metrics['run']['frames']} frames -> {args.out / route}")
    print(oracle_metrics.one_line(metrics))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
