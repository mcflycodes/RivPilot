"""The "Use Legacy (Chill) Speed Control" setting, through the real planner update.

The tests speak of the model on or off, the planner's view: setting off (the default) is the model on, and the
model's request competes in the planner exactly as before. Setting on is the model off: its request is left out, and
the cruise ramp gets back the acceleration and turn limits of the old Chill planner. It can be switched
while driving: the planner picks the change up within half a second, not at a crawl, and eases it in. Only the MPC
solver result and the unrelated sunnypilot controllers are seams; the planner update itself runs unchanged.

RivPilot's combined speed setting (off by default on the device, off in the upstream tests above) is covered at the end:
with it on the arbiter decides every frame; with it off the planner must behave exactly as upstream
(`test_setting_off_matches_pinned_preservation_reference`, with the deliberate braking change).
"""
import sys
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

try:
  import openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.acados_ocp_solver_pyx  # noqa: F401
except ImportError:
  # the host has no built acados solver; these tests replace the MPC result, so the class is never used
  sys.modules["openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.acados_ocp_solver_pyx"] = SimpleNamespace(
    AcadosOcpSolverCython=type("AcadosOcpSolverCython", (), {}))

from opendbc.car import structs
from openpilot.cereal import log, custom
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
from openpilot.selfdrive.controls.lib.longitudinal_planner import (LongitudinalPlanner, T_IDXS_MPC, get_max_accel, limit_accel_in_turns,
                                                                   A_CRUISE_MIN, A_CRUISE_MIN_SPEED_CAP, ACCEL_MIN, MODEL_SWITCH_JERK,
                                                                   MODEL_SWITCH_MIN_SPEED, MODEL_SWITCH_REFRESH_FRAMES)
from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP, LongitudinalPlanSource as TargetSource
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import arbiter as arb
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import ButtonType, CombinedSpeedControl
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import Evidence, MapCorroboration

Source = log.LongitudinalPlan.LongitudinalPlanSource


class DeterministicMPC:
  """Only the solver result boundary is controlled; interpolation is production code."""
  crash_cnt = 0
  solve_time = 0.001
  source = Source.lead0

  def __init__(self, accel):
    self.v_solution = 25 + accel * T_IDXS_MPC
    self.a_solution = np.full(len(T_IDXS_MPC), accel)
    self.j_solution = np.zeros(len(T_IDXS_MPC) - 1)

  def set_weights(self, prev_accel_constraint, personality):
    pass

  def set_cur_state(self, v, a):
    pass

  def update(self, model, radar, personality):
    pass


class Messages:
  """SubMaster's getitem interface, deliberately without dict membership, get, keys or iteration.

  Assignment only populates the test fixture; runtime code must use the production read interface.
  """
  def __init__(self, data):
    self.data = dict(data)
    self.logMonoTime = {'modelV2': 0}
    self.recv_frame = {}
    self.updated = dict.fromkeys(data, True)
    self.alive = dict.fromkeys(data, True)
    self.valid = dict.fromkeys(data, True)

  def __getitem__(self, service):
    return self.data[service]

  def __setitem__(self, service, value):
    self.data[service] = value

  def all_checks(self, service_list=None):
    return True


class Publisher:
  def __init__(self):
    self.messages = {}

  def send(self, service, message):
    # real binary serialization at the publisher boundary
    with log.Event.from_bytes(message.to_bytes()) as decoded:
      self.messages[service] = decoded.to_dict()[service]


class SettingParams:
  """Params as the planner reads it each half second: the "Use Legacy (Chill) Speed Control" key, stored
  reversed, and RivPilot's combined speed setting, off here so these tests see the upstream Autospeed behaviour.
  model_controls_speed is the planner's view (True = model on = legacy off, the default)."""
  def __init__(self, model_controls_speed=True, combined=False):
    self.model_controls_speed = model_controls_speed
    self.combined = combined

  def get(self, key, return_default=False):
    assert key == "RivPilotSpeedRecovery"
    return False  # Historical Autospeed assertions explicitly disable the new recovery.

  def get_bool(self, key):
    if key == "RivPilotPersonalitySpeedOffset":
      return getattr(self, "personality_speed_offset", False)
    if key == "RivPilotCombinedSpeed":
      return self.combined
    assert key == "LegacySpeedControl"
    return not self.model_controls_speed


def _planner(monkeypatch, raw, cruise, lead):
  # isolate unrelated controllers without replacing update's selection algorithms
  monkeypatch.setattr(LongitudinalPlannerSP, 'update', lambda self, sm: None)
  monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets',
                      lambda self, sm, v_ego, a_ego, v_cruise: (v_cruise, a_ego))
  planner = object.__new__(LongitudinalPlanner)
  planner.CP = structs.CarParams(openpilotLongitudinalControl=True, longitudinalActuatorDelay=0.35)
  planner.mpc = DeterministicMPC(lead)
  planner.accel_boost = AccelBoost()
  planner.combined_stock_boost = AccelBoost()
  planner.curve_speed = CurveSpeed(DT_MDL)
  planner.params = SettingParams()
  planner.legacy_off = True
  planner.combined_speed = CombinedSpeedControl(planner.params, MapCorroboration(None))
  planner.model_controls_speed = True
  planner.combined_active = False
  planner.combined_stop_braking = False
  planner.combined_stop_easing = False
  planner.hold_stop = False
  planner.model_valid = True
  planner.model_switch_frame = 0
  planner.model_switch_blending = False
  planner.model_switch_prev_a = 0.0
  planner.source = TargetSource.cruise  # update_targets is a seam
  planner.dt = DT_MDL
  planner.v_desired_filter = FirstOrderFilter(25, 2, DT_MDL)
  planner.output_a_target = 0
  planner.a_cruise = cruise
  model = log.ModelDataV2.new_message(action={'desiredAcceleration': raw, 'shouldStop': False})
  sm = Messages({
    'carState': structs.CarState(vEgo=25.0, vCruise=(25 + cruise) * 3.6),
    'selfdriveState': log.SelfdriveState.new_message(enabled=True),
    'modelV2': model,
    'controlsState': log.ControlsState.new_message(longControlState='pid'),
    'radarState': log.RadarState.new_message(leadOne={'present': True}),
  })
  return planner, sm


def _publication_fields(planner):
  # explicit neutral SP state; publish_longitudinal_plan_sp runs its real body
  default = custom.LongitudinalPlanSP.new_message()
  planner.source = TargetSource.cruise
  planner.output_v_target = 30
  planner.events_sp = SimpleNamespace(to_msg=list)
  vision = SimpleNamespace(state=default.smartCruiseControl.vision.state, output_v_target=30, output_a_target=0,
                           current_lat_acc=0, max_pred_lat_acc=0, is_enabled=False, is_active=False)
  map_source = SimpleNamespace(state=default.smartCruiseControl.map.state, output_v_target=30, output_a_target=0,
                               is_enabled=False, is_active=False)
  curve = SimpleNamespace(state=default.smartCruiseControl.curve.state, output_v_target=30, output_a_target=0,
                          lat_accel_target=0, is_enabled=False, is_active=False)
  planner.scc = SimpleNamespace(vision=vision, map=map_source, curve=curve,
                                governor=SimpleNamespace(load=0, ceiling=1, is_active=False, throttle_scale=lambda: 1.0))
  planner.resolver = SimpleNamespace(speed_limit=0, speed_limit_last=0, speed_limit_final=0, speed_limit_final_last=0,
                                     speed_limit_valid=False, speed_limit_last_valid=False, speed_limit_offset=0,
                                     distance=0, source=default.speedLimit.resolver.source.raw)
  planner.sla = SimpleNamespace(state=default.speedLimit.assist.state.raw, is_enabled=False, is_active=False,
                                output_v_target=30, output_a_target=0)
  planner.e2e_alerts_helper = SimpleNamespace(green_light_alert=False, lead_depart_alert=False)


V_EGO = 25.0  # m/s, what _planner drives at
STEER_RATIO = 15.0
WHEELBASE = 3.0


def _setup(monkeypatch, model_controls_speed, raw=-2.0, cruise=0.5, lead=1.0, angle=0.0, model_stop=False):
  planner, sm = _planner(monkeypatch, raw, cruise, lead)
  planner.model_controls_speed = model_controls_speed
  planner.params.model_controls_speed = model_controls_speed
  planner.CP.steerRatio = STEER_RATIO
  planner.CP.wheelbase = WHEELBASE
  sm['carState'].steeringAngleDeg = angle
  sm['vehicleParameters'] = log.VehicleParameters.new_message(angleOffsetDeg=0.0)
  sm['modelV2'].action.shouldStop = model_stop
  return planner, sm


def test_on_keeps_the_model_in_charge(monkeypatch):
  # unchanged behaviour: a model asking to slow wins over cruise and lead
  planner, sm = _setup(monkeypatch, True)
  planner.update(sm)
  assert planner.mpc.source == Source.e2e
  assert planner.output_a_target == pytest.approx(-2.0)


@pytest.mark.parametrize('raw', [-2.0, -0.3, 0.0, 0.2, 3.0])
def test_off_never_lets_the_model_win(monkeypatch, raw):
  planner, sm = _setup(monkeypatch, False, raw=raw)
  planner.update(sm)
  assert planner.mpc.source == Source.cruise
  assert planner.output_a_target == pytest.approx(0.5, abs=1e-6)


def test_off_still_follows_the_lead(monkeypatch):
  planner, sm = _setup(monkeypatch, False, lead=-1.0)
  planner.update(sm)
  assert planner.mpc.source == Source.lead0
  assert planner.output_a_target == pytest.approx(-1.0, abs=1e-6)


def test_off_ignores_a_model_stop(monkeypatch):
  planner, sm = _setup(monkeypatch, False, model_stop=True)
  planner.update(sm)
  assert not planner.output_should_stop
  planner, sm = _setup(monkeypatch, True, model_stop=True)
  planner.update(sm)
  assert planner.output_should_stop


def test_off_does_not_boost(monkeypatch):
  # the boost only works on the model's request, so with the model out it is never run
  planner, sm = _setup(monkeypatch, False, raw=0.1)
  planner.update(sm)
  assert not planner.accel_boost.plan_ahead_filter.initialized
  assert planner.accel_boost.bias_filter.x == 0.0


def test_off_caps_cruise_acceleration_at_the_old_limit(monkeypatch):
  # far below set speed: on, the cruise ramp may ask for more than the old 0.8 m/s^2 at 25 m/s; off, it may not
  planner, sm = _setup(monkeypatch, False, raw=3.0, cruise=0.8, lead=3.0)
  sm['carState'].vCruise = (V_EGO + 5.0) * 3.6
  planner.update(sm)
  assert get_max_accel(V_EGO) == pytest.approx(0.8)
  assert planner.output_a_target == pytest.approx(0.8, abs=1e-6)


def test_off_holds_acceleration_in_a_tight_turn(monkeypatch):
  # 10 degrees at 25 m/s is about 2.4 m/s^2 sideways, more than the 2.075 m/s^2 grip budget at this speed
  assert limit_accel_in_turns(V_EGO, 10.0, _setup(monkeypatch, False)[0].CP) == 0.0
  planner, sm = _setup(monkeypatch, False, raw=3.0, cruise=0.0, lead=3.0, angle=10.0)
  sm['carState'].vCruise = (V_EGO + 5.0) * 3.6
  planner.update(sm)
  assert planner.output_a_target == pytest.approx(0.0, abs=1e-6)


def test_old_limit_values():
  # the pre-#39097 tables, so a later edit cannot quietly change what "off" means
  assert [get_max_accel(v) for v in (0., 10., 25., 40.)] == pytest.approx([1.6, 1.2, 0.8, 0.6])
  cp = type('CP', (), {'steerRatio': STEER_RATIO, 'wheelbase': WHEELBASE})
  assert limit_accel_in_turns(20.0, 0.0, cp) == pytest.approx(1.7)
  assert limit_accel_in_turns(40.0, 0.0, cp) == pytest.approx(3.2)


STEP = MODEL_SWITCH_JERK * DT_MDL


def _run(planner, sm, frames):
  out = []
  for _ in range(frames):
    planner.update(sm)
    out.append((float(planner.output_a_target), planner.mpc.source))
  return out


def _switch(planner, sm, on):
  # settle on the current setting, then flip it as a tap would, at the start of a refresh period
  _run(planner, sm, MODEL_SWITCH_REFRESH_FRAMES - planner.model_switch_frame % MODEL_SWITCH_REFRESH_FRAMES)
  before = float(planner.output_a_target)
  planner.params.model_controls_speed = on
  return before


def test_switch_waits_for_the_next_refresh(monkeypatch):
  planner, sm = _setup(monkeypatch, True, raw=-1.0)
  planner.update(sm)
  planner.params.model_controls_speed = False
  _run(planner, sm, MODEL_SWITCH_REFRESH_FRAMES - 1)
  assert planner.model_controls_speed
  _run(planner, sm, 1)
  assert not planner.model_controls_speed


def test_switching_off_eases_out_of_the_model_braking(monkeypatch):
  planner, sm = _setup(monkeypatch, True, raw=-1.0, cruise=0.5, lead=1.0)
  assert _switch(planner, sm, False) == pytest.approx(-1.0)
  out = _run(planner, sm, 60)
  accels = [-1.0] + [a for a, _ in out]
  steps = [b - a for a, b in zip(accels, accels[1:], strict=False)]
  assert max(steps) == pytest.approx(STEP)  # no jump: rises at the easing rate
  assert all(s <= STEP + 1e-9 for s in steps)
  assert accels[-1] == pytest.approx(0.5, abs=1e-6)  # and does get to cruise
  assert sum(s > 1e-6 for s in steps) == pytest.approx(1.5 / STEP, abs=1)  # the smoothed cruise target settles below 1e-6
  assert not planner.model_switch_blending
  assert out[-1][1] == Source.cruise


@pytest.mark.parametrize('raw', [-1., -.003])
def test_switching_on_respects_brake_threshold(monkeypatch, raw):
  planner, sm = _setup(monkeypatch, False, raw=raw, cruise=0.5, lead=1.0)
  assert _switch(planner, sm, True) == pytest.approx(0.5, abs=1e-6)
  out = _run(planner, sm, 60)
  accels = [0.5] + [a for a, _ in out]
  steps = [b - a for a, b in zip(accels, accels[1:], strict=False)]
  assert min(steps) == pytest.approx(raw - .5 if raw < -.02 else -STEP)
  if raw >= -.02:
    assert all(s >= -STEP - 1e-9 for s in steps)
  assert accels[-1] == pytest.approx(raw)
  assert not planner.model_switch_blending
  assert out[-1][1] == Source.e2e


@pytest.mark.parametrize('on', [True, False])
def test_lead_braking_is_never_eased(monkeypatch, on):
  planner, sm = _setup(monkeypatch, not on, raw=-1.0, cruise=0.5, lead=1.0)
  _switch(planner, sm, on)
  _run(planner, sm, 3)
  assert planner.model_switch_blending == (not on)
  planner.mpc = type(planner.mpc)(-2.5)
  _run(planner, sm, 1)
  assert planner.output_a_target == pytest.approx(-2.5, abs=1e-6)
  assert planner.mpc.source == Source.lead0


@pytest.mark.parametrize('on', [True, False])
def test_switching_restarts_the_boost(monkeypatch, on):
  # the boost's build-up belongs to the model's request from before the switch: it starts again from zero
  planner, sm = _setup(monkeypatch, not on, raw=0.2)
  # a clear road ahead: the plan runs 5 m/s faster than the car, so a running boost keeps its full bias
  t = np.linspace(0.0, 10.0, 33)
  sm['modelV2'].position = {'t': t.tolist(), 'x': ((V_EGO + 5.0) * t).tolist()}
  _switch(planner, sm, on)
  stale = 0.3  # the full aggressive bias, left over from before the switch
  planner.accel_boost.bias_filter.x = stale
  planner.accel_boost.plan_ahead_filter.initialized = True
  _run(planner, sm, 1)
  assert planner.model_controls_speed is on
  if on:
    # running again from zero it comes back over about a second, not at once
    assert 0.0 < planner.accel_boost.bias_filter.x < 0.1 * stale
  else:
    assert planner.accel_boost.bias_filter.x == 0.0
    assert not planner.accel_boost.plan_ahead_filter.initialized


def test_no_switch_at_a_crawl_while_openpilot_controls_the_speed(monkeypatch):
  # switching off at a red light with no lead would set off towards the set speed
  planner, sm = _setup(monkeypatch, True, raw=-1.0)
  sm['carState'].vEgo = MODEL_SWITCH_MIN_SPEED - 0.5
  planner.params.model_controls_speed = False
  _run(planner, sm, 3 * MODEL_SWITCH_REFRESH_FRAMES)
  assert planner.model_controls_speed
  sm['carState'].vEgo = MODEL_SWITCH_MIN_SPEED + 0.5
  _run(planner, sm, MODEL_SWITCH_REFRESH_FRAMES)
  assert not planner.model_controls_speed


def test_switch_while_not_engaged_applies_at_any_speed_without_easing(monkeypatch):
  planner, sm = _setup(monkeypatch, True, raw=-1.0)
  sm['carState'].vEgo = 0.0
  sm['controlsState'].longControlState = 'off'
  planner.params.model_controls_speed = False
  _run(planner, sm, 1)
  assert not planner.model_controls_speed
  assert not planner.model_switch_blending


@pytest.mark.parametrize('on', [True, False])
def test_easing_ignores_the_curve_controllers_decel(monkeypatch, on):
  # Smart Cruise Control writes its own decel into output_a_target before the planner takes a_prev. The easing must
  # still start from what was actually sent, or switching mid-curve would jump to that decel.
  planner, sm = _setup(monkeypatch, not on, raw=-1.0, cruise=0.5, lead=1.0)
  before = _switch(planner, sm, on)
  monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets', lambda self, sm, v_ego, a_ego, v_cruise: (v_cruise, -2.0))
  _run(planner, sm, 1)
  direction = -1.0 if on else 1.0
  assert planner.output_a_target == pytest.approx(-1.0 if on else before + direction * STEP)


def _speed_cap(monkeypatch, planner, source, v_target):
  # what update_targets does when a speed-cap controller wins: it lowers v_cruise and names itself the source
  def update_targets(self, sm, v_ego, a_ego, v_cruise):
    self.source = source
    return v_target, a_ego
  monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets', update_targets)


@pytest.mark.parametrize('source', [TargetSource.curveSpeed, TargetSource.sccMap, TargetSource.sccVision,
                                    TargetSource.speedLimitAssist])
def test_off_lets_curve_and_speed_controllers_slow_as_planned(monkeypatch, source):
  planner, sm = _setup(monkeypatch, False, raw=3.0, cruise=0.0, lead=3.0)
  _speed_cap(monkeypatch, planner, source, V_EGO - 5.0)
  accels = [a for a, _ in _run(planner, sm, 60)]
  assert min(accels) == pytest.approx(A_CRUISE_MIN_SPEED_CAP)
  assert all(b - a >= -0.8 * DT_MDL - 1e-9 for a, b in zip(accels, accels[1:], strict=False))  # still jerk-limited


def test_off_keeps_a_lower_set_speed_gentle(monkeypatch):
  planner, sm = _setup(monkeypatch, False, raw=3.0, cruise=0.0, lead=3.0)
  _speed_cap(monkeypatch, planner, TargetSource.cruise, V_EGO - 5.0)
  accels = [a for a, _ in _run(planner, sm, 60)]
  assert min(accels) == pytest.approx(A_CRUISE_MIN)


def test_on_is_unchanged_for_curve_and_speed_controllers(monkeypatch):
  # with the model in, the cruise ramp keeps upstream's limit; the model does the harder slowing
  planner, sm = _setup(monkeypatch, True, raw=3.0, cruise=0.0, lead=3.0)
  _speed_cap(monkeypatch, planner, TargetSource.sccMap, V_EGO - 5.0)
  _run(planner, sm, 60)
  assert planner.a_cruise == pytest.approx(A_CRUISE_MIN)


def test_back_to_the_gentle_limit_is_eased(monkeypatch):
  # the curve controller lets go while the cruise ramp is braking at 1.2: the ramp eases back, it does not jump
  planner, sm = _setup(monkeypatch, False, raw=3.0, cruise=0.0, lead=3.0)
  _speed_cap(monkeypatch, planner, TargetSource.curveSpeed, V_EGO - 5.0)
  _run(planner, sm, 60)
  _speed_cap(monkeypatch, planner, TargetSource.cruise, V_EGO - 5.0)
  accels = [A_CRUISE_MIN_SPEED_CAP] + [a for a, _ in _run(planner, sm, 30)]
  assert max(b - a for a, b in zip(accels, accels[1:], strict=False)) <= 0.8 * DT_MDL + 1e-9
  assert accels[-1] == pytest.approx(A_CRUISE_MIN)


@pytest.mark.parametrize('model_on', [True, False])
def test_published_so_logs_and_opview_can_show_it(monkeypatch, model_on):
  # what the planner is doing goes out on longitudinalPlanSP: the setting itself is saved only once per drive
  planner, sm = _setup(monkeypatch, model_on)
  planner.update(sm)
  _publication_fields(planner)
  pm = Publisher()
  planner.publish(sm, pm)
  assert pm.messages['longitudinalPlanSP'].get('modelSpeedOff', False) is (not model_on)


def test_published_value_follows_the_planner_not_the_setting(monkeypatch):
  # switched off below the backstop speed: the planner keeps the model, so the log must still say on
  planner, sm = _setup(monkeypatch, True)
  sm['carState'].vEgo = MODEL_SWITCH_MIN_SPEED - 1.0
  planner.params.model_controls_speed = False
  planner.update(sm)
  _publication_fields(planner)
  pm = Publisher()
  planner.publish(sm, pm)
  assert planner.model_controls_speed
  assert not pm.messages['longitudinalPlanSP'].get('modelSpeedOff', False)


def test_not_published_without_openpilot_speed_control(monkeypatch):
  # the setting can be off on a car where openpilot does not control the speed; nothing to show there
  planner, sm = _setup(monkeypatch, False)
  planner.CP.openpilotLongitudinalControl = False
  planner.update(sm)
  _publication_fields(planner)
  pm = Publisher()
  planner.publish(sm, pm)
  assert not pm.messages['longitudinalPlanSP'].get('modelSpeedOff', False)


def test_setting_is_registered_off_by_default():
  # off by default, so a fresh install or a cleared setting leaves the model in charge of the speed
  from pathlib import Path
  with open(Path(__file__).resolve().parents[5] / "common" / "params_keys.h") as f:
    keys = f.read()
  assert '{"LegacySpeedControl", {PERSISTENT | BACKUP, BOOL, "0"}},' in keys
  assert '"ModelControlsSpeed"' not in keys


# --- RivPilot combined speed control, through the same planner update ---------------------------------------------------
# With the setting on the arbiter (combined_speed/arbiter.py) decides every frame; the planner-side rules under test
# here are the ones the arbiter cannot see: easing cancelled on a hard frame, the collision warning of this cycle, the
# held stop in the candidates, an invalid model never accelerating. With the setting off the planner is upstream.

def _far_lead(sm):
  sm['radarState'] = log.RadarState.new_message(leadOne={'present': True, 'dRel': 60.0, 'vLead': 25.0})


def _setup_combined(monkeypatch, raw=0.0, cruise=0.5, lead=1.0, v_ego=V_EGO, standstill=False):
  planner, sm = _setup(monkeypatch, True, raw=raw, cruise=cruise, lead=lead)
  planner.params.combined = True
  planner.combined_speed = CombinedSpeedControl(planner.params, MapCorroboration(None, start_thread=False))
  planner.model_controls_speed = False  # the setting's start: cruise has the speed until the model has a reason
  sm['carState'].vEgo = v_ego
  sm['carState'].standstill = standstill
  _far_lead(sm)
  _plan(sm, v_ego, max(1., (v_ego - .5) * 10.))
  return planner, sm


def _plan(sm, v_ego, x_end):
  t = np.linspace(0.0, 10.0, 33)
  sm['modelV2'].position = {'t': t.tolist(), 'x': (x_end * t / 10.0).tolist()}
  sm['modelV2'].velocity = {'t': t.tolist(), 'x': [v_ego] * 33}


def test_setting_on_cruise_holds_the_speed_until_the_model_has_a_reason(monkeypatch):
  planner, sm = _setup_combined(monkeypatch, raw=-0.3)  # a lift-off the cruise ramp also makes: no reason
  sm['modelV2'].velocity.x = [V_EGO - 1.] * 33  # a demonstrably settled non-stop slowdown
  out = _run(planner, sm, 40)
  assert not planner.model_controls_speed and planner.combined_active
  assert out[-1] == (pytest.approx(0.5, abs=1e-6), Source.cruise)
  sm['modelV2'].action.desiredAcceleration = -1.0  # a braking request: in after the confirmation, eased
  _run(planner, sm, arb.ENTER_CONFIRM_FRAMES)
  assert planner.model_controls_speed and planner.output_a_target <= 0.
  out = _run(planner, sm, 60)
  assert out[-1] == (pytest.approx(-1.0), Source.e2e)


def test_strong_model_brakes_take_effect_without_entry_easing(monkeypatch):
  # Both strong raw brakes must take effect without entry easing.
  planner, sm = _setup_combined(monkeypatch, raw=1.)
  _plan(sm, 25., 270.)
  sm['selfdriveState'].personality = 'standard'
  _run(planner, sm, 30)
  sm['modelV2'].action.desiredAcceleration = -1.8
  sm['modelV2'].action.shouldStop = True
  _run(planner, sm, 1)
  assert planner.model_controls_speed and not planner.model_switch_blending
  assert planner.output_a_target == pytest.approx(-1.8, abs=1e-6)
  sm['modelV2'].action.desiredAcceleration = -3.0
  _run(planner, sm, 1)
  assert planner.output_a_target == pytest.approx(-3.0, abs=1e-6)
  assert not planner.model_switch_blending
  # and the easing does not come back on the next frames either
  out = _run(planner, sm, 3)
  assert all(a == pytest.approx(-3.0, abs=1e-6) for a, _ in out)


def test_hard_braking_while_the_model_is_eased_out_cancels_that_easing_too(monkeypatch):
  # hand-back easing: the model's braking went away; a hard request while rising must not be delayed
  planner, sm = _setup_combined(monkeypatch, raw=-1.0)
  _run(planner, sm, 80)
  assert planner.model_controls_speed
  sm['radarState'].leadOne.present = False  # no remaining lead reason during the confirmed reset
  sm['modelV2'].action.desiredAcceleration = 0.1  # quiet: handed back after the quiet second
  _run(planner, sm, arb.EXIT_CLEAR_FRAMES + 2)
  assert not planner.model_controls_speed and planner.model_switch_blending
  sm['modelV2'].action.desiredAcceleration = -3.0
  _run(planner, sm, 1)
  assert planner.model_controls_speed and not planner.model_switch_blending
  assert planner.output_a_target == pytest.approx(-3.0, abs=1e-6)


class CrashingMPC(DeterministicMPC):
  """The solver reports a collision from a given update on."""
  def __init__(self, accel, crash_from_update):
    super().__init__(accel)
    self.updates = 0
    self.crash_from_update = crash_from_update

  def update(self, model, radar, personality):
    self.updates += 1
    self.crash_cnt = 1 if self.updates >= self.crash_from_update else 0


def test_the_collision_warning_of_this_cycle_brings_the_model_in_at_once(monkeypatch):
  planner, sm = _setup_combined(monkeypatch, raw=-0.3)
  sm['modelV2'].velocity.x = [V_EGO - 1.] * 33  # a demonstrably settled non-stop slowdown
  planner.mpc = CrashingMPC(1.0, crash_from_update=4)
  _run(planner, sm, 3)
  assert not planner.model_controls_speed
  _run(planner, sm, 1)  # the solve of this frame reports the crash; the arbiter sees it in the same frame
  assert planner.model_controls_speed and not planner.model_switch_blending
  assert planner.combined_speed.output.reason is arb.Reason.FCW


def _stop_at(planner, sm, kind, distance=8.0):
  sm['carState'].vEgo = 0.0
  sm['carState'].standstill = True
  sm['carState'].vCruise = 25 * 3.6
  sm['modelV2'].action.desiredAcceleration = 0.0
  sm['modelV2'].action.shouldStop = True
  _plan(sm, 0.0, 3.0)
  if kind:
    planner.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CONTROL_AHEAD, kind, distance, True, 0.0,
                                                                                 "control_ahead", 60.0, control_id=1)


def _model_go(sm):
  sm['modelV2'].action.desiredAcceleration = 0.5
  sm['modelV2'].action.shouldStop = False
  _plan(sm, 0.0, 60.0)


def test_at_a_mapped_stop_sign_the_models_go_does_not_set_off_until_the_driver_does(monkeypatch):
  # R6: a stop sign never proceeds on its own; the held stop stays in the candidates whoever has the speed
  planner, sm = _setup_combined(monkeypatch, raw=0.0, v_ego=0.0, standstill=True)
  _stop_at(planner, sm, "stop")
  _run(planner, sm, 20)
  assert planner.model_controls_speed and planner.hold_stop and planner.output_should_stop
  _model_go(sm)
  out = _run(planner, sm, 200)  # 10 s of the model asking to go
  assert planner.hold_stop and planner.output_should_stop
  assert all(a <= 0.0 + 1e-9 for a, _ in out)
  assert planner.combined_speed.output.hold is arb.Hold.SIGN
  # the driver's resume press releases it: the speed goes back to cruise, which sets off
  sm['carState'].buttonEvents = [structs.CarState.ButtonEvent(type=ButtonType.resumeCruise, pressed=True)]
  _run(planner, sm, 1)
  sm['carState'].buttonEvents = []
  _run(planner, sm, 5)
  assert not planner.hold_stop and not planner.model_controls_speed
  assert planner.output_a_target > 0.0 and not planner.output_should_stop


def test_at_a_mapped_light_the_models_go_hands_the_speed_back(monkeypatch):
  # R5: a light goes on the model's go signal
  planner, sm = _setup_combined(monkeypatch, raw=0.0, v_ego=0.0, standstill=True)
  _stop_at(planner, sm, "signal")
  _run(planner, sm, 20)
  assert planner.model_controls_speed and planner.hold_stop
  _model_go(sm)
  _run(planner, sm, arb.GO_CONFIRM_FRAMES + 5)
  assert not planner.model_controls_speed and not planner.hold_stop
  assert planner.output_a_target > 0.0 and not planner.output_should_stop


def test_no_departure_into_a_stopped_lead_whatever_the_stop(monkeypatch):
  planner, sm = _setup_combined(monkeypatch, raw=0.0, v_ego=0.0, standstill=True)
  _stop_at(planner, sm, "signal")
  sm['radarState'] = log.RadarState.new_message(leadOne={'present': True, 'dRel': 6.0, 'vLead': 0.0})
  _run(planner, sm, 20)
  _model_go(sm)
  out = _run(planner, sm, 60)
  assert planner.hold_stop and planner.output_should_stop and all(a <= 1e-9 for a, _ in out)
  _far_lead(sm)
  _run(planner, sm, arb.GO_CONFIRM_FRAMES + 5)
  assert not planner.hold_stop and planner.output_a_target > 0.0


def test_an_invalid_model_never_accelerates(monkeypatch):
  planner, sm = _setup_combined(monkeypatch, raw=0.0, v_ego=0.0, standstill=True)
  _stop_at(planner, sm, "")
  _run(planner, sm, 20)
  assert planner.model_controls_speed
  sm.valid = {'modelV2': False}
  _model_go(sm)
  out = _run(planner, sm, 8)
  assert all(a <= 1e-9 for a, _ in out) and not planner.model_valid
  sm.valid = {'modelV2': True}
  _run(planner, sm, arb.GO_CONFIRM_FRAMES)
  assert planner.output_a_target > 0.0


def test_setting_on_publishes_the_decision(monkeypatch):
  planner, sm = _setup_combined(monkeypatch, raw=-1.0)
  _run(planner, sm, 10)
  _publication_fields(planner)
  pm = Publisher()
  planner.publish(sm, pm)
  combined = pm.messages['longitudinalPlanSP']['combinedSpeed']
  assert combined['enabled'] and combined['modelControls'] and combined['reason'] == 'braking' and combined['modelValid']
  assert not pm.messages['longitudinalPlanSP'].get('modelSpeedOff', False)


# --- the setting off is the upstream planner, exactly -----------------------------------------------------------------------

class UpstreamSwitching:
  """The switching rule of the upstream planner (419f5c7), verbatim, as a reference the planner is compared with
  frame by frame: on the refresh frame only, above the backstop speed unless nothing is being controlled."""
  def __init__(self):
    self.model_controls_speed = True
    self.frame = 0
    self.blending = None  # what the switch set, when it switched this frame

  def step(self, wanted, v_ego, reset_state):
    self.blending = None
    if self.frame % MODEL_SWITCH_REFRESH_FRAMES == 0:
      if wanted != self.model_controls_speed and (reset_state or v_ego >= MODEL_SWITCH_MIN_SPEED):
        self.model_controls_speed = wanted
        self.blending = not reset_state
    self.frame += 1


def _scenario():
  """Setting flips at every kind of moment: at speed, at a crawl, while disengaged, mid-easing."""
  steps = []
  for frame in range(260):
    on = not (40 <= frame < 95 or 130 <= frame < 200 or frame >= 231)
    v_ego = 25.0 if frame < 120 else (MODEL_SWITCH_MIN_SPEED - 1.0 if frame < 190 else 25.0)
    engaged = not (150 <= frame < 170)
    raw = -1.0 if frame < 215 else -2.6
    steps.append((on, v_ego, engaged, raw))
  return steps


def test_setting_off_matches_pinned_preservation_reference(monkeypatch):
  # B7: with RivPilot's setting off the planner switches exactly as upstream does, whatever the arbiter would say
  planner, sm = _setup(monkeypatch, True, raw=-1.0)
  planner.params.combined = False
  reference = UpstreamSwitching()
  expected_rows = iter(json.loads(Path(__file__).with_name('model_controls_speed_off_reference.json').read_text())['rows'])
  for on, v_ego, engaged, raw in _scenario():
    planner.params.model_controls_speed = on
    sm['carState'].vEgo = v_ego
    sm['controlsState'].longControlState = 'pid' if engaged else 'off'
    sm['modelV2'].action.desiredAcceleration = raw
    planner.update(sm)
    reference.step(on, v_ego, reset_state=not engaged)
    assert planner.model_controls_speed is reference.model_controls_speed, (reference.frame, on, v_ego, engaged)
    authority, blending, accel, stop, source = next(expected_rows)
    assert planner.model_controls_speed == authority
    assert bool(planner.model_switch_blending) == blending
    assert planner.output_a_target == pytest.approx(accel, abs=1e-12)
    assert planner.output_should_stop == stop
    assert int(planner.mpc.source) == source
    assert not planner.combined_active and not planner.hold_stop
    assert not planner.combined_speed.output.asking


def test_setting_off_at_a_crawl_does_not_bring_the_model_in(monkeypatch):
  # the arbiter would admit the model at any speed; upstream does not switch below the backstop while engaged
  planner, sm = _setup(monkeypatch, False, raw=-1.0)
  planner.params.combined = False
  sm['carState'].vEgo = MODEL_SWITCH_MIN_SPEED - 1.0
  planner.params.model_controls_speed = True
  _run(planner, sm, 3 * MODEL_SWITCH_REFRESH_FRAMES)
  assert not planner.model_controls_speed
  assert planner.mpc.source != Source.e2e


def test_setting_off_switches_only_on_the_refresh_frame(monkeypatch):
  planner, sm = _setup(monkeypatch, True, raw=-1.0)
  planner.params.combined = False
  _run(planner, sm, 1)  # frame 0, a refresh frame
  planner.params.model_controls_speed = False
  _run(planner, sm, MODEL_SWITCH_REFRESH_FRAMES - 1)  # frames 1 to 9: no refresh, so no switch
  assert planner.model_controls_speed
  _run(planner, sm, 1)  # frame 10
  assert not planner.model_controls_speed


def test_setting_off_never_holds_a_stop_or_clamps_the_model(monkeypatch):
  planner, sm = _setup(monkeypatch, True, raw=0.8)
  planner.params.combined = False
  sm['carState'].vEgo = 0.0
  sm['carState'].standstill = True
  sm.valid = {'modelV2': False}
  _run(planner, sm, 10)
  # the model's request is in and is not clamped: upstream knows no model validity
  assert planner.model_controls_speed and planner.mpc.source == Source.e2e
  assert planner.output_a_target >= 0.8 - 1e-6 and not planner.hold_stop and not planner.output_should_stop
  assert planner.output_a_target > ACCEL_MIN
