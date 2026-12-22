"""RivPilot: lane centering inside controlsd, on synthetic model frames and a simulated truck (no drive data).

The controller's own cases are in sunnypilot/selfdrive/controls/lib/tests/test_lane_centering.py. These run the
real controlsd step with real messages and check where the correction enters and what still bounds it.
"""
import dataclasses
import itertools
from typing import cast
from collections import defaultdict

import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.car_helpers import interfaces
from opendbc.car.honda.values import CAR as HONDA
from opendbc.car.rivian.tests.harness_sim import Truck
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.helpers import convert_to_capnp
from openpilot.selfdrive.controls.controlsd import Controls
from openpilot.selfdrive.controls.lib.drive_helpers import MAX_LATERAL_ACCEL_NO_ROLL, MAX_LATERAL_JERK, clip_curvature
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import DEFAULT_GAIN, MAX_RAW_CORRECTION, PARAM_KEYS, STEER_HOLD_OFF

SERVICES = ('lateralDelay', 'vehicleParameters', 'lateralTorqueParameters', 'modelV2', 'selfdriveState', 'extrinsicsCalibration',
            'deviceMotion', 'longitudinalPlan', 'lateralManeuverPlan', 'carState', 'carOutput', 'driverMonitoringState',
            'driverAssistance', 'radarState', 'selfdriveStateSP')
X_IDXS = [192.0 * (i / 32) ** 2 for i in range(33)]
V_EGO = 30.0
SETTLE = 400  # frames, ten times the controller's smoothing time


class FakeSubMaster:
  """The parts of SubMaster controlsd reads, holding real messages."""
  def __init__(self):
    self.msgs = {s: messaging.new_message(s) for s in SERVICES}
    self.msgs['onroadEvents'] = messaging.new_message('onroadEvents', 0)
    self.valid = defaultdict(lambda: True, lateralManeuverPlan=False)
    self.updated = defaultdict(bool)
    self.logMonoTime = defaultdict(int)
    self.recv_frame = defaultdict(int)
    self.checks = True

  def __getitem__(self, service):
    return getattr(self.msgs[service], service)

  def all_checks(self, services=None):
    return self.checks

  def update(self, timeout=0):
    pass


def set_model(sm, path_y=0.0, left=-1.8, right=1.8, prob=0.95, command=0.0, lane_change=log.LaneChangeState.off):
  """A straight lane with its lines at `left` and `right` and the model's path at `path_y`. Openpilot frame: y is
  positive to the right, so a negative path_y is a path left of the lane's middle."""
  model = sm['modelV2']
  lines = model.init('laneLines', 4)
  for line, y in zip(lines, (left - 3.6, left, right, right + 3.6), strict=True):
    line.x = X_IDXS
    line.y = [y] * len(X_IDXS)
  model.laneLineProbs = [0.1, prob, prob, 0.1]
  model.laneLineStds = [0.5, 0.1, 0.1, 0.5]
  model.position.x = X_IDXS
  model.position.y = [path_y] * len(X_IDXS)
  model.position.yStd = [0.9] * len(X_IDXS)  # an unsure path, so the model keeps none of its departure
  model.meta.laneChangeState = lane_change
  model.action.desiredCurvature = command


def make_controls(rivian=True, **settings):
  params = Params()
  for key, value in settings.items():
    assert key in PARAM_KEYS
    params.put(key, value, block=True)
  if rivian:
    truck = Truck(angle=True, check_safety=False)
    CP, CP_SP = truck.CP, truck.CP_SP
  else:
    CI = interfaces[HONDA.HONDA_CIVIC]
    CP = CI.get_params(HONDA.HONDA_CIVIC, gen_empty_fingerprint(), [], False, False, False)
    CP_SP = structs.CarParamsSP()
  params.put("CarParams", CP.to_bytes(), block=True)
  params.put("CarParamsSP", convert_to_capnp(CP_SP).to_bytes(), block=True)
  controls = Controls()
  sm = FakeSubMaster()
  controls.sm = cast(messaging.SubMaster, sm)
  sm['selfdriveState'].active = True
  sm['selfdriveState'].enabled = True
  sm['vehicleParameters'].stiffnessFactor = 1.0
  sm['vehicleParameters'].steerRatio = CP.steerRatio
  sm['carState'].vEgo = V_EGO
  set_model(sm)
  controls.get_params_sp(controls.sm)
  return controls, sm


def run(controls, frames=SETTLE):
  """Step controlsd, checking on every frame that the correction went in before the limits: the steering target is
  exactly the curvature limits applied to the command plus the correction, and never steps faster than the jerk limit."""
  sm = controls.sm
  out = []
  for _ in range(frames):
    prev = controls.desired_curvature
    CC, _ = controls.state_control()
    v_ego = sm['carState'].vEgo
    if CC.latActive:
      command = sm['lateralManeuverPlan'].desiredCurvature if sm.valid['lateralManeuverPlan'] else sm['modelV2'].action.desiredCurvature
      expected, _ = clip_curvature(v_ego, prev, command + controls.lane_centering.correction, sm['vehicleParameters'].roll)
      assert controls.desired_curvature == expected
    assert abs(controls.desired_curvature - prev) <= MAX_LATERAL_JERK / max(v_ego, 1.0) ** 2 * DT_CTRL + 1e-12
    assert CC.actuators.curvature == np.float32(controls.desired_curvature)  # the field is 32 bit
    out.append(controls.desired_curvature)
  return out


def stock(sm, frames=SETTLE, start=0.0):
  """What controlsd steers to without lane centering: the curvature limits on the model's command alone."""
  out, prev = [], start
  for _ in range(frames):
    prev, _ = clip_curvature(sm['carState'].vEgo, prev, sm['modelV2'].action.desiredCurvature, sm['vehicleParameters'].roll)
    out.append(prev)
  return out


class TestControlsdLaneCentering(OpenpilotTestCase):
  def test_defaults(self):
    # On, with the values settled by road testing, and nothing else enabled
    params = Params()
    assert params.get_default_value("LaneCenteringEnabled") is True
    assert params.get_default_value("LaneCenteringGain") == DEFAULT_GAIN
    assert params.get_default_value("LaneCenteringDeadband") == 0.02
    assert params.get_default_value("LaneCenteringE2EAuthority") == 1.0
    assert params.get_default_value("LaneCenteringOffset") == 0.0
    assert params.get_default_value("LaneCenteringSingleLine") is False
    for key in PARAM_KEYS:
      assert params.get_default_value(key) is not None

  def test_steers_toward_the_middle_of_the_lane(self):
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3)  # the path sits left of the middle
    out = run(controls)
    assert controls.lane_centering.active
    assert out[0] > 0.0 and out[-1] > out[0], "builds up toward the right"
    assert out[-1] == controls.lane_centering.correction
    assert 0.0 < out[-1] <= MAX_RAW_CORRECTION * DEFAULT_GAIN

  def test_symmetric(self):
    ends = []
    for path_y in (-0.3, 0.3):
      controls, sm = make_controls(LaneCenteringEnabled=True)
      set_model(sm, path_y=path_y)
      ends.append(run(controls))
    np.testing.assert_allclose(ends[0], -np.asarray(ends[1]), rtol=0, atol=1e-15)
    assert ends[0][-1] > 0.0 > ends[1][-1]

  def test_adds_to_the_models_command(self):
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3, command=-0.0005)
    out = run(controls)
    assert out[-1] == sm['modelV2'].action.desiredCurvature + controls.lane_centering.correction
    assert sm['modelV2'].action.desiredCurvature < 0.0
    assert controls.lane_centering.correction > 0.0

  def test_centered_is_stock(self):
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=0.0, command=0.0004)
    assert run(controls) == stock(sm)

  def test_off_is_stock(self):
    controls, sm = make_controls(LaneCenteringEnabled=False)
    set_model(sm, path_y=-0.3, command=0.0004)
    assert run(controls) == stock(sm)
    assert controls.lane_centering.correction == 0.0

  def test_another_car_is_stock(self):
    controls, sm = make_controls(rivian=False, LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3, command=0.0004)
    assert not controls.lane_centering.enabled
    assert run(controls) == stock(sm)

  def test_steps_aside(self):
    # A lane change, a turn signal, the driver steering, lines the model does not believe in, an implausible lane
    # width and a model that fails its checks: no correction from the first frame
    def lane_change(sm):
      set_model(sm, path_y=-0.3, command=0.0004, lane_change=log.LaneChangeState.laneChangeStarting)

    def blinker(sm):
      sm['carState'].leftBlinker = True

    def driver(sm):
      sm['carState'].steeringPressed = True

    def unsure(sm):
      set_model(sm, path_y=-0.3, command=0.0004, prob=0.3)

    def wide(sm):
      set_model(sm, path_y=-0.3, command=0.0004, left=-2.6, right=2.6)

    def invalid(sm):
      sm.checks = False

    for case in (lane_change, blinker, driver, unsure, wide, invalid):
      with self.subTest(case=case.__name__):
        controls, sm = make_controls(LaneCenteringEnabled=True)
        set_model(sm, path_y=-0.3, command=0.0004)
        case(sm)
        assert run(controls) == stock(sm)
        assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active

  def test_fades_out_and_waits_for_the_driver(self):
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3)
    settled = run(controls)[-1]
    sm['carState'].steeringPressed = True
    fading = run(controls, 200)
    assert all(a >= b >= 0.0 for a, b in itertools.pairwise([settled, *fading])), "fades, never grows or reverses"
    assert fading[0] > 0.5 * settled, "not dropped in one frame"
    assert fading[-1] < 1e-3 * settled
    # after the driver lets go it stays out for the hold-off time, then comes back
    sm['carState'].steeringPressed = False
    hold = round(STEER_HOLD_OFF / DT_CTRL)
    waiting = run(controls, hold - 1)
    assert all(b <= a for a, b in itertools.pairwise(waiting))
    assert run(controls, SETTLE)[-1] > 0.9 * settled

  def test_lateral_maneuver_is_not_corrected(self):
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3, command=0.0)
    sm.valid['lateralManeuverPlan'] = True
    sm['lateralManeuverPlan'].desiredCurvature = 0.0002
    out = run(controls)
    assert out[-1] == sm['lateralManeuverPlan'].desiredCurvature > 0.0
    assert controls.lane_centering.correction == 0.0

  def test_not_engaged_follows_the_measured_curvature(self):
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3)
    run(controls)
    assert controls.lane_centering.correction > 0.0
    sm['selfdriveState'].active = False
    prev = controls.desired_curvature
    CC, _ = controls.state_control()
    assert not CC.latActive
    assert controls.lane_centering.correction == 0.0, "dropped at once: nothing is being applied"
    assert controls.desired_curvature == clip_curvature(V_EGO, prev, controls.curvature, 0.0)[0] < prev

  def test_lateral_acceleration_limit_still_binds(self):
    # A command already at the lateral acceleration limit, with the largest correction the settings allow pushing
    # the same way: the target stays at the limit
    for sign in (1.0, -1.0):
      controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringGain=1.0, LaneCenteringE2EAuthority=0.0)
      limit = MAX_LATERAL_ACCEL_NO_ROLL / V_EGO ** 2
      set_model(sm, path_y=-sign * 1.0, left=-2.2, right=2.2, command=sign * limit)
      out = run(controls, 1500)
      assert controls.lane_centering.correction * sign > 0.0
      assert max(abs(c) for c in out) <= limit + 1e-12
      assert out[-1] == sign * limit

  def test_no_new_message_fields(self):
    # The car port reads CarControlSP, and a field one side does not know has stopped card on a Rivian before.
    # Lane centering publishes nothing: the message has the fields the car port's own structure has, no more.
    fields = set(custom.CarControlSP.schema.fields)
    assert fields == {f.name for f in dataclasses.fields(structs.CarControlSP)}
    assert not any("centering" in name.lower() or "shaping" in name.lower() for name in fields)
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3)
    run(controls, 50)
    assert set(controls.state_control_ext(controls.sm).to_dict()) <= fields


class TestThroughThePanda(OpenpilotTestCase):
  """controlsd with lane centering at its strongest, into the Rivian car port and the panda safety model. Truck.step
  raises if the panda would refuse a frame."""

  def test_strongest_correction_reversing_is_accepted(self):
    for speed in (6.0, 15.0, 33.0):
      with self.subTest(speed=speed):
        controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringGain=1.0, LaneCenteringE2EAuthority=0.0,
                                     LaneCenteringDeadband=0.0)
        truck = Truck(angle=True)
        truck.speed = speed
        truck.run(5)
        truck.engage_acc()
        largest = 0.0
        for i in range(1200):
          # the path jumps a meter to the other side of the lane every three seconds
          set_model(sm, path_y=1.0 if (i // 300) % 2 else -1.0, left=-2.2, right=2.2)
          sm['carState'].vEgo = truck.car_state.vEgo
          sm['carState'].steeringAngleDeg = truck.car_state.steeringAngleDeg
          CC, _ = controls.state_control()
          assert CC.latActive
          largest = max(largest, abs(controls.lane_centering.correction))
          truck.step(lat_active=True, curvature=CC.actuators.curvature, mads_available=True)
          assert not truck.refused
          assert truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"] == 1
        assert largest > 0.9 * min(MAX_RAW_CORRECTION, 0.4 / speed ** 2), "the correction was really at its cap"
