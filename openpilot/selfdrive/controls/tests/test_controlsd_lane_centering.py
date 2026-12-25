"""RivPilot: lane centering inside controlsd, on synthetic model frames and a simulated truck (no drive data).

The controller's own cases are in sunnypilot/selfdrive/controls/lib/tests/test_lane_centering.py. These run the
real controlsd step with real messages and check where the correction enters and what still bounds it.
"""
import contextlib
import dataclasses
import fcntl
import itertools
import math
import os
import struct
import subprocess
import sys
import threading
import time
from typing import cast
from collections import defaultdict
from unittest import mock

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
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import (CENTER_ERROR_DEADBAND, CURVE_MAX_LAT_ACCEL, DEFAULT_GAIN,
                                                                          LOOKAHEAD_MAX, MAX_RAW_CORRECTION, PARAM_KEYS, RELEASE_TAU,
                                                                          SMOOTH_TAU, STEER_HOLD_OFF)
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CHOICE_KEY, HOLD_KEY, RETIRED_KEY, CommandHistory, LaneCorrection, \
                                                                         publish_command, stamp_command
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import hold, hold as hold_off, is_held, leave, publish_as_a_build_with_blendful, \
                                                                             put_file, put_folder, \
                                                                             record_choice, store_centering, store_switch, store_tuning

SERVICES = ('lateralDelay', 'vehicleParameters', 'lateralTorqueParameters', 'modelV2', 'selfdriveState', 'extrinsicsCalibration',
            'deviceMotion', 'longitudinalPlan', 'lateralManeuverPlan', 'carState', 'carOutput', 'driverMonitoringState',
            'driverAssistance', 'radarState', 'selfdriveStateSP', 'modelDataV2SP')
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
    self.model_frames = 0
    self.log_time = 1_000_000_000  # of the newest modelV2 made here: each a message of its own, later than the last
    self.live: messaging.SubMaster | None = None  # a real one for modelV2, when a real process is publishing it

  def __getitem__(self, service):
    if service == 'modelV2' and self.live is not None and self.live.recv_frame['modelV2'] > 0:
      return self.live['modelV2']
    return getattr(self.msgs[service], service)

  def all_checks(self, services=None):
    return self.checks

  def update(self, timeout=0):
    if self.live is not None:
      self.live.update(0)
      if self.live.recv_frame['modelV2'] > 0:
        self.logMonoTime['modelV2'] = self.live.logMonoTime['modelV2']
        self.valid['modelV2'] = self.live.valid['modelV2']


def set_model(sm, path_y=0.0, left=-1.8, right=1.8, prob=0.95, command=0.0, lane_change=log.LaneChangeState.off, curvature=0.0,
              left_prob=None, right_prob=None, path_std=0.9, blendful_history=False, stamped=True):
  """A lane with its lines at `left` and `right` and the model's path at `path_y`, straight unless given a
  `curvature` to bend with. Openpilot frame: y is positive to the right, so a negative path_y is a path left of
  the lane's middle. `left_prob` and `right_prob` set how far each line is believed when they are to differ.
  A new model frame each time, in a new message with a log time of its own, said to hold nothing but the model's
  own steering, as every model process of this build says: `blendful_history` for what the model process of a
  build that had Blendful said of a command that held some of it, as a log of such a build still does,
  `stamped=False` for a command nothing is said about."""
  bend = [curvature / 2 * x ** 2 for x in X_IDXS]
  model = sm['modelV2']
  lines = model.init('laneLines', 4)
  for line, y in zip(lines, (left - 3.6, left, right, right + 3.6), strict=True):
    line.x = X_IDXS
    line.y = [y + b for b in bend]
  model.laneLineProbs = [0.1, prob if left_prob is None else left_prob, prob if right_prob is None else right_prob, 0.1]
  model.laneLineStds = [0.5, 0.1, 0.1, 0.5]
  model.position.x = X_IDXS
  model.position.y = [path_y + b for b in bend]
  model.position.yStd = [path_std] * len(X_IDXS)  # an unsure path by default, so the model keeps none of its departure
  model.meta.laneChangeState = lane_change
  model.action.desiredCurvature = command
  sm.model_frames += 1
  model.frameId = sm.model_frames
  model.timestampEof = sm.model_frames * 50_000_000
  sm.log_time += 50_000_000
  sm.msgs['modelV2'].logMonoTime = sm.logMonoTime['modelV2'] = sm.log_time
  if stamped:
    said = sm.msgs['modelDataV2SP']
    said.valid = True
    said.logMonoTime = sm.log_time - 1  # logged before its command
    stamp_command(said.modelDataV2SP, model, sm.log_time)
    if blendful_history:
      said.modelDataV2SP.command.laneCorrection = LaneCorrection.blendful


def read(sm, model_v2_msg):
  """The SubMaster holding that modelV2 message: its contents, and the log time it was published with."""
  sm.msgs['modelV2'] = model_v2_msg
  sm.logMonoTime['modelV2'] = model_v2_msg.logMonoTime


def one_line(sm, side, near=0.5, far=3.5, far_edge=None, far_prob=0.3, **kwargs):
  """Only one line believed: on the car's left for side 1, on its right for side 2, `near` m from the path. The
  other line is `far` m away and not believed. Closer than One-Line Mode keeps, so it pushes away from the line.
  `far_edge` puts a road edge the model is sure of that many m from the path on the side away from the line.
  A `far_prob` of 0.95 makes the other line believed too: the same scene with two lines."""
  if side == 1:
    set_model(sm, left=-near, right=far, left_prob=0.95, right_prob=far_prob, **kwargs)
  else:
    set_model(sm, left=-far, right=near, left_prob=far_prob, right_prob=0.95, **kwargs)
  model = sm['modelV2']
  edges = model.init('roadEdges', 2)
  for edge, y in zip(edges, (-6.0, 6.0), strict=True):
    edge.x = X_IDXS
    edge.y = [y] * len(X_IDXS)
  model.roadEdgeStds = [5.0, 5.0]  # not sure of either: One-Line Mode does not use them
  if far_edge is not None:
    edges[2 - side].y = [away(side) * far_edge] * len(X_IDXS)
    stds = [5.0, 5.0]
    stds[2 - side] = 0.3
    model.roadEdgeStds = stds


def away(side):
  """Sign of a correction that steers away from the line on that side."""
  return 1.0 if side == 1 else -1.0


_PUT_BOOL = Params.put_bool


class Noted:
  """The store as controlsd's lane centering has it. The one write it ever asks for, the hold when it finds its
  choice lost, is noted in `writes` as it was asked (not waited for) and landed before the test goes on, so that
  none of them lands in the middle of a later step."""
  def __init__(self, params, writes: list):
    self.params, self.writes = params, writes

  def put_bool(self, key, value, block=False):
    self.writes.append((key, value, block))
    _PUT_BOOL(self.params, key, value, True)

  def __getattr__(self, name):
    return getattr(self.params, name)


def make_controls(rivian=True, angle=True, statements=True, started=True, **settings):
  """A controlsd with those settings stored. `Blendful` among them is what an earlier build left of that switch:
  this build's store has no such setting, and the file is put there as that build's store wrote it. Lane centering
  stored on is stored as turning it on while parked leaves it, with the record of that choice, and with nothing
  holding it off from an earlier controlsd of the same test, as the start before that choice left it.
  `started=False` is one on its very first frame; otherwise it is one that has been running a while, past the
  wait a new controlsd begins with (the tests of that wait ask for it)."""
  params = Params()
  for key, value in settings.items():
    assert key in PARAM_KEYS or key == RETIRED_KEY
    if key == RETIRED_KEY:
      leave(params, value)
    elif key == "LaneCenteringEnabled":
      hold(params, None)
      store_centering(params, value)
    else:
      params.put(key, value, block=True)
  store_tuning(params)  # as every start leaves them: lane centering is selected only beside all seven of its own settings
  if rivian:
    truck = Truck(angle=angle, check_safety=False)
    CP, CP_SP = truck.CP, truck.CP_SP
  else:
    CI = interfaces[HONDA.HONDA_CIVIC]
    CP = CI.get_params(HONDA.HONDA_CIVIC, gen_empty_fingerprint(), [], False, False, False)
    CP_SP = structs.CarParamsSP()
  params.put("CarParams", CP.to_bytes(), block=True)
  params.put("CarParamsSP", convert_to_capnp(CP_SP).to_bytes(), block=True)
  writes: list[tuple] = []
  with mock.patch.object(Params, "put_bool", lambda store, key, value, block=False: Noted(store, writes).put_bool(key, value, block)):
    controls = Controls()  # what it finds lost as it starts is asked for there
  controls.lane_centering.params = Noted(controls.lane_centering.params, writes)
  if started:
    controls.lane_centering.steer_hold_frames = 0
  sm = FakeSubMaster()
  controls.sm = cast(messaging.SubMaster, sm)
  step = controls.state_control

  def state_control():
    controls.command_proofs.add(sm.msgs['modelDataV2SP'])  # what Controls.update receives, once per control frame
    return step()
  if statements:  # without: the test sends them itself, through the socket Controls.update reads
    controls.state_control = state_control  # type: ignore[method-assign]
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


@contextlib.contextmanager
def settings_read(unreadable=(), written=(), patience=0.1):
  """What the store holds while this is open. A setting named in `unreadable` is something no value can be read
  from: a folder where its file was, until this is left. `written` holds, for each read of the leftover's or lane
  centering's file in turn, the settings another thread stores right after that read, one at a time and in
  order: old settings being put back, or a switch, while controlsd is reading the pair. The reader waits for that
  thread until it has stored them, or for `patience` when something keeps it from storing. Yields the list of
  pairs (the leftover Blendful switch, lane centering) the store has held, in order. On leaving, every write is
  stored."""
  real = lane_correction._switch
  pending = [list(writes) for writes in written]
  now = dict(zip((RETIRED_KEY, "LaneCenteringEnabled"), lane_correction.stored(Params()), strict=True))
  held = [(now[RETIRED_KEY], now["LaneCenteringEnabled"])]
  writers: list[threading.Thread] = []

  def write(batch, before, done):
    if before is not None:
      before.join()
    store = Params()
    for setting, to in batch:
      store_switch(store, setting, to)
      now[setting] = to
      held.append((now[RETIRED_KEY], now["LaneCenteringEnabled"]))
    done.set()

  def switch(values, key):
    value = real(values, key)
    if key in (RETIRED_KEY, "LaneCenteringEnabled") and pending and threading.current_thread() is threading.main_thread():
      done = threading.Event()
      writer = threading.Thread(target=write, args=(pending.pop(0), writers[-1] if writers else None, done))
      writers.append(writer)
      writer.start()
      done.wait(patience)
    return value

  for key in unreadable:
    put_folder(Params(), key)
  try:
    with mock.patch.object(lane_correction, "_switch", switch):
      yield held
  finally:
    for writer in writers:
      writer.join(10)
    for key in unreadable:
      put_file(Params(), key, b"1" if now[key] else b"0")


@contextlib.contextmanager
def store_busy():
  """As while the store is in the middle of changing a value: its own lock, held as a writer holds it."""
  path = os.path.join(lane_correction._store_root(Params()), lane_correction.STORE_LOCK_NAME)
  fd = os.open(path, os.O_RDONLY | os.O_CREAT, 0o775)
  try:
    fcntl.flock(fd, fcntl.LOCK_EX)
    yield
  finally:
    os.close(fd)


def refresh(controls):
  """controlsd reading its settings again, as it does every few seconds."""
  controls._param_update_time = 0.0
  controls.get_params_sp(controls.sm)


REUSED_FRAME = 500


def model_process(blendful: bool, first_command_alone: bool) -> None:
  """A model process of its own, for a test that runs one for real: it publishes the same frame id, frame timestamp
  and curvature twenty times a second, each time in a new message, through the real publishing code, until its
  parent is gone. `blendful` is one of a build that had Blendful, running it. With `first_command_alone` its first command goes out
  with no statement, as when the statement is lost on the way: a subscriber that finds a new publisher after the
  statement was sent and before the command was gets exactly that."""
  parent = os.getppid()
  pm = messaging.PubMaster(['modelDataV2SP', 'modelV2'])
  time.sleep(0.5)  # a subscriber finds a publisher that has just started on its next read
  history = CommandHistory()
  frames = FakeSubMaster()
  alone = first_command_alone
  while os.getppid() == parent:
    frames.model_frames = REUSED_FRAME - 1
    set_model(frames, path_y=-0.3, command=0.0004, stamped=False)
    command = frames.msgs['modelV2'].as_reader().as_builder()
    command.logMonoTime = int(time.monotonic() * 1e9)
    command.valid = True
    said = messaging.new_message('modelDataV2SP')
    said.valid = command.valid
    if alone:
      pm.send('modelV2', command)
      time.sleep(1.0)
    else:
      if blendful:
        publish_as_a_build_with_blendful(pm, command, said)
      else:
        publish_command(pm, command, said, history)
      time.sleep(0.05)
    alone = False


def stock(sm, frames=SETTLE, start=0.0):
  """What controlsd steers to without lane centering: the curvature limits on the model's command alone."""
  out, prev = [], start
  for _ in range(frames):
    prev, _ = clip_curvature(sm['carState'].vEgo, prev, sm['modelV2'].action.desiredCurvature, sm['vehicleParameters'].roll)
    out.append(prev)
  return out


class TestControlsdLaneCentering(OpenpilotTestCase):
  def test_defaults(self):
    # Off until it is turned on, parked. Its tuning is the values settled by road testing, and nothing else enabled
    params = Params()
    assert params.get_default_value("LaneCenteringEnabled") is False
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

  def test_never_stored_or_not_a_plain_on_is_stock(self):
    # A truck whose lane centering switch is not stored, as a start finds it after a build without the setting has
    # deleted it, or holds something that is not a plain on. Steered as the model sent it, from the first frame
    # and at every refresh of the settings, with a Blendful switch an earlier build left stored off or not there
    # at all, and nothing in controlsd stores the switch
    params = Params()
    for blendful in (False, None):
      for held in (None, b"", b"2", b"1\n", b"11", b"true", b"0"):
        with self.subTest(blendful=blendful, held=held):
          put_file(params, RETIRED_KEY, None if blendful is None else b"0")
          put_file(params, "LaneCenteringEnabled", held)
          controls, sm = make_controls()
          set_model(sm, path_y=-0.3, command=0.0004)
          assert not controls.lane_centering.enabled
          assert run(controls) == stock(sm)
          for _ in range(3):
            controls._param_update_time = 0.0
            controls.get_params_sp(controls.sm)
            start = controls.desired_curvature
            assert run(controls, 50) == stock(sm, 50, start)
            assert not controls.lane_centering.enabled and not controls.lane_centering.active
            assert controls.lane_centering.correction == 0.0
          path = params.get_param_path("LaneCenteringEnabled")
          if held is None:
            assert not os.path.lexists(path), "nothing in controlsd stored it"
          else:
            with open(path, "rb") as f:
              assert f.read() == held
    # The switch stored as a plain on, and nothing that says it was turned on while parked: what a build that
    # declared it on by default left, or a write that is not the parked choice. Stock as well, and so is one whose
    # record is there while a start that could not store it off holds it off
    put_file(params, RETIRED_KEY, b"0")
    put_file(params, "LaneCenteringEnabled", b"1")
    for record, held in ((None, None), (b"0", None), (b"", None), (b"2", None), (b"1", True), (b"1", b"")):
      with self.subTest(record=record, held=held):
        put_file(params, lane_correction.CHOICE_KEY, record)
        hold(params, held)
        controls, sm = make_controls()
        set_model(sm, path_y=-0.3, command=0.0004)
        assert not controls.lane_centering.enabled and run(controls) == stock(sm)
        controls._param_update_time = 0.0
        controls.get_params_sp(controls.sm)
        assert not controls.lane_centering.enabled and controls.lane_centering.correction == 0.0
        with open(params.get_param_path("LaneCenteringEnabled"), "rb") as f:
          assert f.read() == b"1", "nothing in controlsd stored it"
    hold(params, None)
    # the same truck with the switch stored on beside the record of a parked choice is centered: only that differs
    record_choice(params, True)
    controls, sm = make_controls()
    set_model(sm, path_y=-0.3, command=0.0004)
    assert controls.lane_centering.enabled and run(controls) != stock(sm) and controls.lane_centering.correction > 0.0
    # and held off for the processes of a start by its environment, with everything stored as a parked choice
    with mock.patch.dict(os.environ, {lane_correction.HOLD_ENV: "1"}):
      controls, sm = make_controls()
      set_model(sm, path_y=-0.3, command=0.0004)
      assert not controls.lane_centering.enabled and run(controls) == stock(sm)

  def test_off_stays_off(self):
    # A stored "off" is read as off at start and at every refresh of the settings, and nothing in controlsd
    # writes it back.
    params = Params()
    assert params.get_default_value("LaneCenteringEnabled") is False
    controls, sm = make_controls(LaneCenteringEnabled=False)
    set_model(sm, path_y=-0.3)
    for _ in range(3):
      controls._param_update_time = 0.0
      controls.get_params_sp(controls.sm)
      run(controls, 50)
      assert not controls.lane_centering.enabled and not controls.lane_centering.active
      assert params.get("LaneCenteringEnabled") is False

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
    assert hold == 100
    waiting = []
    for _ in range(hold):
      waiting += run(controls, 1)
      assert not controls.lane_centering.active, "every released frame of the second"
    assert all(b <= a for a, b in itertools.pairwise(waiting))
    run(controls, 1)
    assert controls.lane_centering.active
    assert run(controls, SETTLE)[-1] > 0.9 * settled

  def test_driver_steering_under_another_reason_to_stand_aside_still_waits(self):
    # The driver steers while a turn signal, a lane change, a slow stretch, a failed model check or a lateral
    # disengage already holds centering off, and both end together. The hold-off still runs in full from there.
    def blinker(sm, on):
      sm['carState'].rightBlinker = on

    def lane_change(sm, on):
      set_model(sm, path_y=-0.3, lane_change=log.LaneChangeState.laneChangeStarting if on else log.LaneChangeState.off)

    def slow(sm, on):
      sm['carState'].vEgo = 3.0 if on else V_EGO

    def invalid(sm, on):
      sm.checks = not on

    def disengaged(sm, on):
      sm['selfdriveState'].active = not on

    def nothing_said(sm, on):
      set_model(sm, path_y=-0.3, stamped=not on)  # a command the model process has said nothing about

    hold = round(STEER_HOLD_OFF / DT_CTRL)
    for case in (blinker, lane_change, slow, invalid, disengaged, nothing_said):
      with self.subTest(case=case.__name__):
        controls, sm = make_controls(LaneCenteringEnabled=True)
        set_model(sm, path_y=-0.3)
        settled = run(controls)[-1]
        assert controls.lane_centering.active
        case(sm, True)
        sm['carState'].steeringPressed = True
        run(controls, 50)
        assert not controls.lane_centering.active
        case(sm, False)
        sm['carState'].steeringPressed = False
        largest = abs(controls.lane_centering.correction)
        for _ in range(hold):
          run(controls, 1)
          assert not controls.lane_centering.active
          assert abs(controls.lane_centering.correction) <= largest, "only ever releases during the hold-off"
          largest = abs(controls.lane_centering.correction)
        run(controls, 1)
        assert controls.lane_centering.active
        assert run(controls, SETTLE)[-1] > 0.9 * settled

  def test_hold_off_runs_down_while_not_engaged(self):
    # A press just before a disengage that lasts longer than the hold-off: nothing is left of it on re-engaging
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3)
    run(controls)
    sm['carState'].steeringPressed = True
    run(controls, 1)
    sm['carState'].steeringPressed = False
    sm['selfdriveState'].active = False
    run(controls, round(STEER_HOLD_OFF / DT_CTRL))
    sm['selfdriveState'].active = True
    run(controls, 1)
    assert controls.lane_centering.active

  def test_one_line_mode_never_steers_toward_its_line(self):
    # The line One-Line Mode trusts changes sides, in both directions, then flickers from side to side. On every
    # frame what is added to the command is away from the trusted line or nothing. Dropping what was built against
    # the other line is a step in the correction: run() checks on every frame that it went in before the
    # curvature limits and that the steering target never moves faster than the jerk limit.
    cap = CURVE_MAX_LAT_ACCEL / V_EGO ** 2
    jerk_step = MAX_LATERAL_JERK / V_EGO ** 2 * DT_CTRL
    alpha = 1.0 - math.exp(-DT_CTRL / SMOOTH_TAU)
    for first in (1, 2):
      with self.subTest(first=first):
        other = 3 - first
        controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringSingleLine=True)
        lc = controls.lane_centering
        one_line(sm, first)
        settled = run(controls)[-1]
        assert lc.single_line and math.isclose(settled, away(first) * cap, rel_tol=1e-3)
        one_line(sm, other)
        prev = controls.desired_curvature
        out = run(controls, 1)[0]
        assert math.isclose(lc.correction, away(other) * cap * alpha, rel_tol=1e-9), "built from nothing, not from the old push"
        assert math.isclose(abs(out - prev), jerk_step, rel_tol=1e-9), "the steering target follows at the jerk limit"
        for _ in range(SETTLE):
          run(controls, 1)
          assert lc.single_line and lc.correction * away(other) >= 0.0 and abs(lc.correction) <= cap
        assert math.isclose(controls.desired_curvature, away(other) * cap, rel_tol=1e-3)
        for period in (1, 7, 30):
          for i in range(600):
            side = first if (i // period) % 2 == 0 else other
            one_line(sm, side)
            run(controls, 1)
            assert lc.single_line and lc.correction * away(side) >= 0.0 and abs(lc.correction) <= cap

  def test_two_line_push_toward_a_line_is_dropped_when_that_line_is_the_only_one(self):
    cap = CURVE_MAX_LAT_ACCEL / V_EGO ** 2
    for side in (1, 2):
      with self.subTest(side=side):
        controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringSingleLine=True)
        lc = controls.lane_centering
        # two good lines, the path a meter to the far side of the middle: centering pushes toward the line on `side`
        set_model(sm, path_y=away(side) * 1.0, left=-2.2, right=2.2)
        built = run(controls)[-1]
        assert built * away(side) < -2.0 * cap and not lc.single_line
        one_line(sm, side)
        for _ in range(SETTLE):
          run(controls, 1)
          assert lc.single_line and lc.correction * away(side) >= 0.0 and abs(lc.correction) <= cap
        # with One-Line Mode off there is no trusted line: the same loss of a line is an ordinary fade
        controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringSingleLine=False)
        set_model(sm, path_y=away(side) * 1.0, left=-2.2, right=2.2)
        run(controls)
        one_line(sm, side)
        fading = []
        for _ in range(200):
          run(controls, 1)
          assert not controls.lane_centering.active
          fading.append(controls.lane_centering.correction * away(side))
        assert -cap < fading[0] < -0.9 * cap, "still pointing the way it was, and inside the cap"
        assert all(a <= b <= 0.0 for a, b in itertools.pairwise(fading))

  def test_one_line_mode_gives_way_to_the_far_side_at_once(self):
    # One-Line Mode pushing away from its line at the cap when a road edge the model is sure of turns up on the
    # far side, leaving no room or a little. What is added to the command is what that frame permits from the
    # first frame, with none of the old push carried toward the edge. That is a step in the correction: run()
    # checks on every frame that it went in before the curvature limits, and the steering target comes back at
    # the jerk limit, not faster.
    cap = CURVE_MAX_LAT_ACCEL / V_EGO ** 2
    jerk_step = MAX_LATERAL_JERK / V_EGO ** 2 * DT_CTRL
    for side in (1, 2):
      for far_edge, room in ((1.8, 0.0), (1.2, 0.0), (1.9, 0.1)):
        with self.subTest(side=side, far_edge=far_edge):
          controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringSingleLine=True)
          lc = controls.lane_centering
          one_line(sm, side)
          settled = run(controls)[-1]
          assert lc.single_line and math.isclose(settled, away(side) * cap, rel_tol=1e-3)
          permitted = away(side) * 2.0 * max(0.0, room - CENTER_ERROR_DEADBAND) / min(V_EGO, LOOKAHEAD_MAX) ** 2 * DEFAULT_GAIN
          assert abs(permitted) < 0.3 * cap
          one_line(sm, side, far_edge=far_edge)
          prev = controls.desired_curvature
          out = run(controls, 1)[0]
          assert lc.active and lc.single_line
          assert math.isclose(lc.correction, permitted, rel_tol=1e-4, abs_tol=1e-12), "what the far side permits, on the first frame"
          assert math.isclose(abs(out - prev), jerk_step, rel_tol=1e-9), "the steering target follows at the jerk limit"
          for _ in range(SETTLE):
            run(controls, 1)
            assert math.isclose(lc.correction, permitted, rel_tol=1e-4, abs_tol=1e-12)
          assert math.isclose(controls.desired_curvature, permitted, rel_tol=1e-4, abs_tol=1e-12)

  def test_one_line_mode_adds_nothing_on_a_frame_it_is_not_acting(self):
    # A turn signal, a lane change, the driver steering, the far side unknown, or a path uncertainty that cannot
    # be read, with One-Line Mode's line still the only one trusted: nothing is added from the first such frame.
    # The steering target comes back to the model's own command at the jerk limit.
    cap = CURVE_MAX_LAT_ACCEL / V_EGO ** 2
    jerk_step = MAX_LATERAL_JERK / V_EGO ** 2 * DT_CTRL

    def blinker(sm, side):
      sm['carState'].leftBlinker = True

    def lane_change(sm, side):
      one_line(sm, side, lane_change=log.LaneChangeState.laneChangeStarting)

    def driver(sm, side):
      sm['carState'].steeringPressed = True

    def far_side_unknown(sm, side):
      one_line(sm, side)
      sm['modelV2'].laneLines[3 - side].y = [math.nan] * len(X_IDXS)

    def bad_path_uncertainty(sm, side):
      one_line(sm, side, path_std=math.nan)

    for side in (1, 2):
      for case in (blinker, lane_change, driver, far_side_unknown, bad_path_uncertainty):
        with self.subTest(side=side, case=case.__name__):
          controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringSingleLine=True)
          lc = controls.lane_centering
          one_line(sm, side)
          settled = run(controls)[-1]
          assert lc.single_line and math.isclose(settled, away(side) * cap, rel_tol=1e-3)
          case(sm, side)
          out = run(controls, 20)
          assert lc.correction == 0.0 and not lc.active
          steps = [abs(b - a) for a, b in itertools.pairwise([settled, *out])]
          assert math.isclose(steps[0], jerk_step, rel_tol=1e-9) and max(steps) <= jerk_step * (1.0 + 1e-9)
          assert out[-1] == 0.0

  def test_two_line_centering_taking_over_from_one_line_mode_keeps_no_more_than_it_asks_for(self):
    # One-Line Mode pushing away from its line, 1.2 m from the path, when the far line becomes believed with a
    # sure road edge 1.8 m from the path on that side. Two-line centering takes over and keeps no more of the old
    # push than it asks for itself on that frame: nothing with the path on the middle of the lane, the demand when
    # it wants less the same way, all of it when it wants more, and nothing of it when it wants the other way.
    # Taking it away is a step in the correction: run() checks on every frame that it went in before the
    # curvature limits, and the steering target comes back at the jerk limit.
    jerk_step = MAX_LATERAL_JERK / V_EGO ** 2 * DT_CTRL
    alpha = 1.0 - math.exp(-DT_CTRL / SMOOTH_TAU)
    for side in (1, 2):
      for kind, near, far in (("nothing", 1.2, 1.2), ("less", 1.2, 1.3), ("more", 0.8, 2.0), ("other_way", 1.5, 1.0)):
        with self.subTest(side=side, kind=kind):
          controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringSingleLine=True)
          lc = controls.lane_centering
          one_line(sm, side, near=1.2, far=2.0)
          settled = run(controls)[-1]
          assert lc.single_line and settled * away(side) > 2e-4
          reference, ref_sm = make_controls(LaneCenteringEnabled=True, LaneCenteringSingleLine=True)
          one_line(ref_sm, side, near=near, far=far, far_prob=0.95, far_edge=1.8)
          demand = run(reference, 10 * SETTLE)[-1]
          assert reference.lane_centering.active and not reference.lane_centering.single_line
          one_line(sm, side, near=near, far=far, far_prob=0.95, far_edge=1.8)
          prev = controls.desired_curvature
          out = run(controls, 1)[0]
          assert lc.active and not lc.single_line
          if kind == "nothing":
            assert demand == 0.0 and lc.correction == 0.0
          elif kind == "less":
            assert 0.0 < demand * away(side) < 0.5 * abs(settled)
            assert math.isclose(lc.correction, demand, rel_tol=1e-3)
          elif kind == "more":
            assert demand * away(side) > abs(settled)
            assert abs(lc.correction) > abs(settled) * (1.0 - 1e-3), "all of it is kept, and it builds on from there"
          else:
            assert demand * away(side) < 0.0
            assert math.isclose(lc.correction, demand * alpha, rel_tol=1e-3), "built from nothing, the other way"
          if kind != "more":
            assert math.isclose(abs(out - prev), jerk_step, rel_tol=1e-9), "the steering target follows at the jerk limit"
          for _ in range(SETTLE):
            run(controls, 1)
            assert min(0.0, demand) * (1.0 + 1e-3) <= lc.correction <= max(0.0, demand) * (1.0 + 1e-3)

  def test_hold_off_is_every_released_frame_of_a_second(self):
    # After the last frame with the wheel pressed, exactly 100 released frames at 100 Hz stay inhibited
    for pressed in (1, 50):
      with self.subTest(pressed=pressed):
        controls, sm = make_controls(LaneCenteringEnabled=True)
        set_model(sm, path_y=-0.3)
        run(controls)
        sm['carState'].steeringPressed = True
        run(controls, pressed)
        sm['carState'].steeringPressed = False
        released = 0
        while released < 500:
          run(controls, 1)
          if controls.lane_centering.active:
            break
          released += 1
        assert released == round(STEER_HOLD_OFF / DT_CTRL) == 100

  def test_a_controlsd_that_replaces_another_waits_out_the_whole_hold_off(self):
    # The driver steers, lets go, and a tenth of a second later controlsd is replaced. The new process reads a
    # command the model process has said is clean, with lane centering selected. It does not know when the driver
    # last steered, so it stays out for the whole wait, not for none of it: every one of a second's released frames
    hold = round(STEER_HOLD_OFF / DT_CTRL)
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3)
    run(controls)
    sm['carState'].steeringPressed = True
    run(controls, 20)
    sm['carState'].steeringPressed = False
    run(controls, 10)
    left = controls.lane_centering.steer_hold_frames
    assert left == hold - 10 == 90 and not controls.lane_centering.active

    replacement, sm = make_controls(LaneCenteringEnabled=True, started=False)
    assert replacement.lane_centering.enabled
    waited = 0
    while waited < 500:
      set_model(sm, path_y=-0.3)  # a new clean command each frame
      prev = replacement.desired_curvature
      steered = run(replacement, 1)
      if replacement.lane_centering.active:
        break
      assert replacement.lane_centering.correction == 0.0 and steered == stock(sm, 1, prev)
      waited += 1
    assert waited >= left, "the rest of the driver's wait is not cut short"
    assert waited == hold == 100
    assert run(replacement)[-1] > 0.0

    # a press during that first second starts the wait again, like any other
    replacement, sm = make_controls(LaneCenteringEnabled=True, started=False)
    set_model(sm, path_y=-0.3)
    run(replacement, 60)
    sm['carState'].steeringPressed = True
    run(replacement, 1)
    sm['carState'].steeringPressed = False
    for _ in range(hold):
      run(replacement, 1)
      assert not replacement.lane_centering.active and replacement.lane_centering.correction == 0.0
    run(replacement, 1)
    assert replacement.lane_centering.active

    # and on another car there is nothing to wait for or to add
    other, sm = make_controls(rivian=False, started=False, LaneCenteringEnabled=True)
    set_model(sm, path_y=-0.3, command=0.0004)
    assert run(other) == stock(sm) and other.lane_centering.correction == 0.0

  def test_unusable_path_uncertainty_is_not_acted_on(self):
    # A path uncertainty that is not a finite, non-negative number is not read as an unsure model, which would
    # give centering its full strength: the frame is not corrected at all
    for value in (math.nan, math.inf, -math.inf, -0.1):
      with self.subTest(value=value):
        controls, sm = make_controls(LaneCenteringEnabled=True)
        set_model(sm, path_y=-0.4, command=0.0002, path_std=value)
        assert run(controls) == stock(sm)
        assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
        # One-Line Mode does not use the uncertainty, and still does not act on a frame where it cannot be read
        for side in (1, 2):
          controls, sm = make_controls(LaneCenteringEnabled=True, LaneCenteringSingleLine=True)
          one_line(sm, side, command=0.0002, path_std=value)
          assert run(controls) == stock(sm)
          assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
    # one that can be read: a sure model keeps part of a large departure, an unsure one none of it
    ends = []
    for path_std in (0.1, 0.9):
      controls, sm = make_controls(LaneCenteringEnabled=True)
      set_model(sm, path_y=-0.4, path_std=path_std)
      ends.append(run(controls)[-1])
    assert 0.0 < ends[0] < ends[1]

  def test_curve_cap_bounds_the_applied_correction(self):
    # A correction built up on a straight, then a curve, then a turn signal. From the first frame of the curve the
    # correction that is applied is inside the curve cap, through the fade as well. The step that makes goes in
    # before the curvature limits: run() checks on every frame that the target is the limits applied to the sum
    # and never moves faster than the jerk limit.
    cap = CURVE_MAX_LAT_ACCEL / V_EGO ** 2
    for sign in (1.0, -1.0):
      with self.subTest(sign=sign):
        controls, sm = make_controls(LaneCenteringEnabled=True)
        lane = {'path_y': -sign * 1.0, 'left': -2.2, 'right': 2.2}
        set_model(sm, **lane)
        built = run(controls)[-1]
        assert built * sign > 2.0 * cap and built == controls.lane_centering.correction
        set_model(sm, **lane, curvature=sign / 300)
        for i in range(SETTLE):
          prev = controls.desired_curvature
          out = run(controls, 1)[0]
          assert controls.lane_centering.active and controls.lane_centering.curved
          assert abs(controls.lane_centering.correction) <= cap
          if i == 0:
            # the correction stepped down to the cap in one frame; the steering target follows at the jerk limit
            assert controls.lane_centering.correction == sign * cap
            assert math.isclose(abs(out - prev), MAX_LATERAL_JERK / V_EGO ** 2 * DT_CTRL, rel_tol=1e-9)
        assert out == sign * cap
        sm['carState'].leftBlinker = True
        fading = [abs(c) for c in run(controls, 200)]
        assert not controls.lane_centering.active
        assert all(cap >= a >= b for a, b in itertools.pairwise([cap, *fading]))
        assert fading[-1] < 1e-3 * cap

  def test_fade_on_a_straight_is_held_to_the_curve_cap(self):
    # The bend is not measured while fading out, so the fade starts from inside the cap wherever it happens
    cap = CURVE_MAX_LAT_ACCEL / V_EGO ** 2
    controls, sm = make_controls(LaneCenteringEnabled=True)
    set_model(sm, path_y=-1.0, left=-2.2, right=2.2)
    assert run(controls)[-1] > 2.0 * cap
    sm['carState'].steeringPressed = True
    for _ in range(200):
      run(controls, 1)
      assert 0.0 <= controls.lane_centering.correction <= cap

  def test_settings_that_are_not_finite_numbers_read_as_the_defaults(self):
    # The store keeps a NaN or an infinity as written. Stored like that, a setting is no value that can be used,
    # and lane centering is not selected beside it: it steers exactly as it does with lane centering off, and not
    # on a default in that setting's place. The controller takes none of it: it is left on its declared defaults.
    floats = [key for key in PARAM_KEYS if isinstance(Params().get_default_value(key), float)]
    assert len(floats) == 6
    defaults = tuple(Params().get_default_value(key) for key in ("LaneCenteringOffset", "LaneCenteringE2EAuthority", "LaneCenteringGain",
                                                                 "LaneCenteringDeadband", "LaneCenteringSingleLineEdgeDist",
                                                                 "LaneCenteringSingleLineLaneDist"))
    declared = {key: Params().get_default_value(key) for key in floats}
    reference, sm = make_controls(LaneCenteringEnabled=True, **declared)
    set_model(sm, path_y=-0.3, command=0.0002)
    expected = run(reference)
    assert expected[-1] > 0.0002
    without, sm = make_controls(LaneCenteringEnabled=False)
    set_model(sm, path_y=-0.3, command=0.0002)
    uncorrected = run(without)
    assert uncorrected != expected and without.lane_centering.correction == 0.0
    for value in (math.nan, math.inf, -math.inf):
      for spoiled in (floats, *([key] for key in floats)):
        with self.subTest(value=value, spoiled=spoiled):
          # all of them, or one of them beside the others at their defaults
          controls, sm = make_controls(LaneCenteringEnabled=True, **{**declared, **dict.fromkeys(spoiled, value)})
          for key in floats:
            stored = Params().get(key)
            if key in spoiled:
              assert stored == value or (math.isnan(stored) and math.isnan(value)), "the store really holds it"
            else:
              assert stored == declared[key]
          lc = controls.lane_centering
          assert (lc.offset, lc.e2e_authority, lc.gain, lc.deadband, lc.edge_line_distance, lc.lane_line_distance) == defaults
          assert not lc.enabled
          set_model(sm, path_y=-0.3, command=0.0002)
          out = run(controls)
          assert all(math.isfinite(c) for c in out)
          assert out == uncorrected and lc.correction == 0.0

  def test_a_setting_stored_after_the_selection_was_read_is_not_steered_with(self):
    # review finding: all seven settings were judged in the reading that selected lane centering, and the
    # controller then read each of them again, on its own. One stored in between, as no number or outside its
    # range, was steered with all the same, as its default or as the end of its range, with lane centering on:
    # values no reading had judged together. What it steers with is now what that one reading held
    floats = [key for key in PARAM_KEYS if isinstance(Params().get_default_value(key), float)]
    chosen = {"LaneCenteringOffset": 0.05, "LaneCenteringE2EAuthority": 0.9, "LaneCenteringGain": 0.5, "LaneCenteringDeadband": 0.03,
              "LaneCenteringSingleLineEdgeDist": 1.6, "LaneCenteringSingleLineLaneDist": 1.4}
    assert sorted(chosen) == sorted(floats) and not [key for key in floats if chosen[key] == Params().get_default_value(key)]

    def tuning(lc):
      return {"LaneCenteringOffset": lc.offset, "LaneCenteringE2EAuthority": lc.e2e_authority, "LaneCenteringGain": lc.gain,
              "LaneCenteringDeadband": lc.deadband, "LaneCenteringSingleLineEdgeDist": lc.edge_line_distance,
              "LaneCenteringSingleLineLaneDist": lc.lane_line_distance}

    reference, sm = make_controls(LaneCenteringEnabled=True, **chosen)
    assert reference.lane_centering.enabled and tuning(reference.lane_centering) == chosen
    set_model(sm, path_y=-0.3, command=0.0002)
    expected = run(reference)
    on_defaults, sm = make_controls(LaneCenteringEnabled=True, **{key: Params().get_default_value(key) for key in floats})
    set_model(sm, path_y=-0.3, command=0.0002)
    assert tuning(on_defaults.lane_centering) != chosen
    assert expected[-1] > 0.0002 and expected != run(on_defaults), "what was chosen steers otherwise than the defaults do"

    class Asked:
      """The store, with every value asked of it through this handle noted by name."""
      def __init__(self, params):
        self.params, self.asked = params, []

      def get(self, key, *args, **kwargs):
        self.asked.append(key)
        return self.params.get(key, *args, **kwargs)

      def get_bool(self, key, *args, **kwargs):
        self.asked.append(key)
        return self.params.get_bool(key, *args, **kwargs)

      def __getattr__(self, name):
        return getattr(self.params, name)

    # all of them stored as each thing that is no usable value, and each one alone as no number and as one out of its range
    cases = [(value, floats) for value in (math.nan, math.inf, -math.inf, 99.0, -99.0)] + \
            [(value, [key]) for value in (math.nan, 99.0) for key in floats]
    for value, spoiled in cases:
      with self.subTest(stored_after=value, spoiled=spoiled):
        controls, sm = make_controls(LaneCenteringEnabled=True, **chosen)
        lc = controls.lane_centering
        lc.params = store = Asked(lc.params)
        real, landed = lane_correction._read, []

        def read(params, keys, wait, one, real=real, landed=landed, spoiled=spoiled, value=value):
          held = real(params, keys, wait, one)
          if not landed:  # straight after the reading that selects lane centering, before anything is made of it
            landed.append(held)
            for key in spoiled:
              Params().put(key, value, block=True)
          return held

        with mock.patch.object(lane_correction, "_read", read):
          lc.get_params()  # the settings refresh
        assert len(landed) == 1 and isinstance(landed[0], tuple), "the store was read, once"
        for key in spoiled:
          stored = Params().get(key)
          assert stored == value or (math.isnan(stored) and math.isnan(value)), "the store really holds it"
        # on, and with exactly the seven that reading held: none of them is asked of the store again
        assert lc.enabled and tuning(lc) == chosen and lc.single_line_enabled is False
        assert [key for key in store.asked if key in PARAM_KEYS] == []
        set_model(sm, path_y=-0.3, command=0.0002)
        out = run(controls)
        assert all(math.isfinite(c) for c in out) and out == expected
        # the next refresh reads them with the switch: not the whole configuration, so nothing is selected, and what
        # lane centering was adding is taken out at once. The spoiled values never reach the controller
        lc.get_params()
        assert not lc.enabled and lc.no_fade and tuning(lc) == chosen
        run(controls, 1)
        assert lc.correction == 0.0 and [key for key in store.asked if key in PARAM_KEYS] == []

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


class TestCommandExclusion(OpenpilotTestCase):
  """Lane centering is added only to a command the model process has said holds nothing but the model's own
  steering: the exact command controlsd is about to steer to, named frame by frame. Everything else is steered as
  the model sent it: a command nothing is said about, and one said to hold Blendful, as the model process of a
  build that had Blendful said and as its logs still do. No process of this build says that. And lane centering is
  never selected beside a Blendful switch such a build left stored on."""

  def setup_method(self):
    # Every test here is about a truck with lane centering turned on: stored on, as turning it on while parked
    # leaves it. It is not on anywhere it was not stored on (test_never_stored_or_not_a_plain_on_is_stock)
    store_centering(Params(), True)

  def offset(self, sm, **kwargs):
    set_model(sm, path_y=-0.3, command=0.0004, **kwargs)

  def test_a_command_said_to_be_clean_is_corrected(self):
    # what both model runtimes of this build say about every command
    controls, sm = make_controls()
    out = []
    for _ in range(SETTLE):
      self.offset(sm)  # a new model frame, with its own statement, on every control frame
      out += run(controls, 1)
    assert controls.lane_centering.active and controls.lane_centering.correction > 0.0
    assert out[-1] == sm['modelV2'].action.desiredCurvature + controls.lane_centering.correction
    assert out != stock(sm)

  def test_a_command_nothing_is_said_about_is_stock(self):
    # an older model process, a message that was lost, or a model process that publishes no statement at all
    controls, sm = make_controls()
    out = []
    for _ in range(SETTLE):
      self.offset(sm, stamped=False)  # the statement controlsd holds is about an earlier command
      out += run(controls, 1)
      assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
    assert out == stock(sm)

  def test_nothing_ever_received_is_stock(self):
    # controlsd restarted mid-drive, or started before the model process: it holds no statement at all
    controls, sm = make_controls(statements=False)
    self.offset(sm)
    assert len(controls.command_proofs._proofs) == 0
    assert run(controls) == stock(sm)
    assert controls.lane_centering.enabled and controls.lane_centering.correction == 0.0

  def test_a_command_with_blendful_history_is_stock(self):
    controls, sm = make_controls()
    out = []
    for _ in range(SETTLE):
      self.offset(sm, blendful_history=True)
      out += run(controls, 1)
      assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
    assert out == stock(sm)
    # lane centering is still the one the settings select: it is the command that rules it out, on every frame
    assert controls.lane_centering.enabled

  def test_dropped_at_once_when_a_command_is_said_to_hold_blendful(self):
    # Lane centering established, and the next command is one said to hold Blendful, as in a replay of a log of a
    # build that had it. No frame carries both.
    controls, sm = make_controls()
    self.offset(sm)
    settled = run(controls)[-1]
    assert controls.lane_centering.correction > 0.0
    self.offset(sm, blendful_history=True)
    before = controls.desired_curvature
    after = run(controls, 1)[0]
    assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active, "dropped, not faded"
    assert after < before == settled  # heads back to the model's command, as fast as the jerk limit lets it
    assert run(controls)[-1] == stock(sm)[-1]

  def test_dropped_at_once_in_the_middle_of_a_fade(self):
    controls, sm = make_controls()
    self.offset(sm)
    run(controls)
    sm['carState'].steeringPressed = True
    run(controls, 3)
    fading = controls.lane_centering.correction
    assert 0.0 < fading, "still fading out"
    self.offset(sm, blendful_history=True)
    run(controls, 1)
    assert controls.lane_centering.correction == 0.0
    sm['carState'].steeringPressed = False
    for _ in range(SETTLE):  # and it does not come back while the model process says Blendful
      self.offset(sm, blendful_history=True)
      run(controls, 1)
      assert controls.lane_centering.correction == 0.0

  def test_one_frame_without_a_statement_drops_it_and_the_next_clean_one_starts_from_nothing(self):
    controls, sm = make_controls()
    self.offset(sm)
    run(controls)
    settled = controls.lane_centering.correction
    assert settled > 0.0
    self.offset(sm, stamped=False)
    run(controls, 1)
    assert controls.lane_centering.correction == 0.0
    self.offset(sm)
    run(controls, 1)
    assert 0.0 < controls.lane_centering.correction < 0.2 * settled, "builds up again from zero, through its own smoothing"

  def test_standstill_and_low_speed_follow_the_same_rule(self):
    # The model process holds its command at a standstill and smooths it at low speed, so a held or smoothed
    # command still carries what went into it. Its statement is what says so, at any speed.
    for v_ego in (0.0, 0.2, 1.0, 3.0, 6.0, 12.0):
      for history in (True, False):
        with self.subTest(v_ego=v_ego, history=history):
          controls, sm = make_controls()
          sm['carState'].vEgo = v_ego
          sm['carState'].standstill = v_ego < 0.1
          for _ in range(100):
            self.offset(sm, blendful_history=history)
            run(controls, 1)
            if history:
              assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active

  def test_statement_about_the_frame_before_does_not_cover_the_next_command(self):
    controls, sm = make_controls(statements=False)
    self.offset(sm)
    controls.command_proofs.add(sm.msgs['modelDataV2SP'])
    run(controls, 5)
    assert controls.lane_centering.correction > 0.0
    self.offset(sm, stamped=False)  # the next command is read before anything about it has arrived
    run(controls, 1)
    assert controls.lane_centering.correction == 0.0

  def test_command_read_just_before_the_next_statement_arrived_is_still_covered(self):
    # The two messages arrive separately. controlsd may hold command N and already have the statement about N+1:
    # the one about N is still there, and still only about N.
    controls, sm = make_controls(statements=False)
    self.offset(sm)
    controls.command_proofs.add(sm.msgs['modelDataV2SP'])
    run(controls, 5)
    command_n = sm.msgs['modelV2'].as_reader().as_builder()
    self.offset(sm)
    controls.command_proofs.add(sm.msgs['modelDataV2SP'])  # N+1's statement is in
    read(sm, command_n)  # the SubMaster has not read N+1 itself yet
    run(controls, 1)
    assert controls.lane_centering.correction > 0.0
    # and a statement about N+1 that says Blendful does not reach back to N, nor does N's reach forward to N+1
    controls, sm = make_controls(statements=False)
    self.offset(sm)
    controls.command_proofs.add(sm.msgs['modelDataV2SP'])
    run(controls, 5)
    command_n = sm.msgs['modelV2'].as_reader().as_builder()
    self.offset(sm, blendful_history=True)
    controls.command_proofs.add(sm.msgs['modelDataV2SP'])
    command_n1 = sm.msgs['modelV2']
    read(sm, command_n)
    run(controls, 1)
    assert controls.lane_centering.correction > 0.0
    read(sm, command_n1)
    run(controls, 1)
    assert controls.lane_centering.correction == 0.0

  def test_a_command_that_differs_from_the_one_named_is_stock(self):
    controls, sm = make_controls(statements=False)
    self.offset(sm)
    controls.command_proofs.add(sm.msgs['modelDataV2SP'])
    run(controls, 5)
    assert controls.lane_centering.correction > 0.0
    # same frame, another curvature: not the command the statement is about
    sm['modelV2'].action.desiredCurvature = 0.0005
    run(controls, 1)
    assert controls.lane_centering.correction == 0.0

  def test_restarted_model_process_is_taken_at_its_own_word(self):
    controls, sm = make_controls()
    for _ in range(50):
      self.offset(sm, blendful_history=True)
      run(controls, 1)
    assert controls.lane_centering.correction == 0.0
    # a new model process: new frame ids, and it says its commands hold nothing
    sm.model_frames += 1_000_000
    for _ in range(SETTLE):
      self.offset(sm)
      run(controls, 1)
    assert controls.lane_centering.active and controls.lane_centering.correction > 0.0

  def test_on_beside_a_leftover_blendful_switch_that_is_on_nothing_runs(self):
    # As an update from a build that had both stored on leaves the store until the first start has settled it
    # (settle_at_start): nothing runs for the leftover in this build, and lane centering is not selected beside it
    controls, sm = make_controls(LaneCenteringEnabled=True, Blendful=True)
    assert not controls.lane_centering.enabled
    for _ in range(100):
      self.offset(sm)  # even on commands said to be clean
      prev = controls.desired_curvature
      assert run(controls, 1) == stock(sm, 1, prev)
      assert controls.lane_centering.correction == 0.0
    params = Params()
    assert params.get("LaneCenteringEnabled") is True and lane_correction.stored(params)[0] is True, "controlsd rewrites neither"

  def test_settings_that_select_neither_plainly_take_the_correction_away_on_the_first_frame(self):
    # 30 m/s, 0.30 m off the middle, lane centering established: about a third of a m/s^2. controlsd then reads its
    # settings as on beside a leftover Blendful switch that is on, or cannot read them. Nothing is added from the very next frame. A fade
    # would still be adding nearly all of it then. The step this makes goes through the curvature limits like any
    # other, and the wait after the driver steers runs on as before
    params = Params()
    hold = round(STEER_HOLD_OFF / DT_CTRL)
    # what is stored (the leftover Blendful switch, lane centering) when controlsd reads again, and what cannot be read then
    cases: dict[str, tuple[tuple[bool, bool], tuple[str, ...]]] = {
      "on beside a leftover that is on": ((True, True), ()),
      "leftover on, lane centering off": ((True, False), ()),
      "leftover unreadable": ((False, True), (RETIRED_KEY,)),
      "lane centering unreadable": ((False, True), ("LaneCenteringEnabled",)),
      "neither readable": ((False, True), (RETIRED_KEY, "LaneCenteringEnabled")),
    }
    for name, (store, unreadable) in cases.items():
      with self.subTest(name):
        controls, sm = make_controls(LaneCenteringEnabled=True, Blendful=False)
        assert sm['carState'].vEgo == 30.0
        self.offset(sm)
        run(controls)
        established = controls.lane_centering.correction
        assert established * V_EGO ** 2 > 0.3 and controls.lane_centering.active
        leave(params, store[0])
        store_centering(params, store[1])
        assert controls.lane_centering.params.writes == []
        with settings_read(unreadable=unreadable):
          refresh(controls)
        assert not controls.lane_centering.enabled
        # the one thing controlsd ever stores for it: the store asked, once and without waiting, to hold it off
        assert controls.lane_centering.params.writes == [(HOLD_KEY, True, False)] and is_held(params)
        prev = controls.desired_curvature
        first = run(controls, 1)
        assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active, "gone on the first frame"
        assert first == stock(sm, 1, prev), "and the wheel is brought back inside the same limits"
        for _ in range(hold):
          self.offset(sm)  # on commands said to be clean
          prev = controls.desired_curvature
          assert run(controls, 1) == stock(sm, 1, prev)
          assert controls.lane_centering.correction == 0.0
        # review finding: with the settings put back, the next refresh selected lane centering again and it built
        # up from nothing. Nobody chose it again, parked: this controlsd adds nothing from here on, also with
        # nothing in the store holding it off
        leave(params, False)
        store_centering(params, True)
        hold_off(params, None)
        assert lane_correction.centering_selected(params), "the store reads as the whole parked choice again"
        for _ in range(2):
          refresh(controls)
          assert not controls.lane_centering.enabled
          for _ in range(hold + 20):
            self.offset(sm)
            prev = controls.desired_curvature
            assert run(controls, 1) == stock(sm, 1, prev)
            assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
        assert controls.lane_centering.params.writes == [(HOLD_KEY, True, False)], "asked for once, and nothing else stored"

    # Lane centering turned off, with no leftover in the way, is a plain choice and is eased out as before. Nothing
    # is stored for it, and turned on again while parked it is selected again
    controls, sm = make_controls(LaneCenteringEnabled=True, Blendful=False)
    self.offset(sm)
    run(controls)
    established = controls.lane_centering.correction
    store_centering(params, False)
    refresh(controls)
    fade = []
    for _ in range(300):
      run(controls, 1)
      fade.append(controls.lane_centering.correction)
    assert math.isclose(fade[0], established * math.exp(-DT_CTRL / RELEASE_TAU), rel_tol=1e-9) and fade[0] * V_EGO ** 2 > 0.3
    assert all(0.0 <= after <= before for before, after in itertools.pairwise(fade)) and fade[-1] < 1e-5 * established
    store_centering(params, True)
    refresh(controls)
    assert controls.lane_centering.enabled and controls.lane_centering.params.writes == []

  def test_a_switch_that_goes_missing_is_found_at_the_next_refresh_and_dropped_inside_the_limits(self):
    # review follow-up, from a synthetic run at the reviewed head: with a third of a m/s^2 established, the switch's file deleted, with its record
    # or without, was eased out over 300 frames exactly as an off somebody stored, and the switch put back beside
    # its record was steered with again. Through whole control cycles on recorded time, with nothing here asking
    # for a refresh, two stretches measured apart. Detection: from the loss to the reading that finds it, which
    # is the refresh controlsd makes every PARAMS_UPDATE_PERIOD and, while a write is in progress just then, the
    # frames after it. Nothing changes for controlsd before that reading. Fade: from that reading on there is
    # none. Nothing is added on the very next step, which goes through the same curvature limits as any other
    # (run() checks them on every step), and the switch put back does not bring it back
    params = Params()
    period = round(PARAMS_UPDATE_PERIOD / DT_CTRL)
    for record_kept, busy in ((True, 0), (False, 0), (True, 30), (False, 30)):
      with self.subTest(record_kept=record_kept, busy_frames=busy), mock.patch.object(lane_correction, "REPLAY", True):
        controls, sm = make_controls(LaneCenteringEnabled=True, Blendful=False)
        lc = controls.lane_centering
        self.offset(sm)
        run(controls)
        established = lc.correction
        assert established * V_EGO ** 2 > 0.3

        def cycle(recorded_s, controls=controls, sm=sm):
          """One control cycle woken by a message recorded then: steered, then the settings read if due."""
          sm.logMonoTime['selfdriveState'] = int(recorded_s * 1e9)
          controls.update()
          self.offset(sm)
          prev = controls.desired_curvature
          out = run(controls, 1)
          controls.get_params_sp(sm)
          return out == stock(sm, 1, prev) and controls.lane_centering.correction == 0.0

        cycle(500.0)  # the first cycle reads the settings: lost straight after, it is as long as it can be until the next
        put_file(params, "LaneCenteringEnabled", None)
        if not record_kept:
          put_file(params, CHOICE_KEY, None)
        added = 0
        for i in range(1, period):
          added += not cycle(500.0 + i * DT_CTRL) and lc.correction > 0.99 * established
        with store_busy() if busy else contextlib.nullcontext():
          for i in range(busy + 1):  # the refresh falls due on the first of these, after its own step
            added += not cycle(503.005 + i * DT_CTRL) and lc.correction > 0.99 * established
          assert lc._selection.owed == (busy + 1 if busy else 0) and lc._selection.lost == (not busy) and lc.enabled == bool(busy)
        assert added == period + busy, "detection: every step until the reading that finds it adds what it added before"
        assert lc.params.writes == ([] if busy else [(HOLD_KEY, True, False)]), "a busy store is no loss: nothing is asked of it"
        after = [cycle(503.005 + (busy + 1 + i) * DT_CTRL) for i in range(period + 20)]  # and through one more refresh
        assert all(after), "fade: none. Stock inside the limits from the first step after that reading"
        assert not lc.enabled and lc.no_fade and lc._selection.lost and lc.params.writes == [(HOLD_KEY, True, False)]
        assert is_held(params), "and the store holds it off for every other process, until a start"
        # the switch put back, with its record, and nothing holding it off: read at the next refresh, and not steered with
        store_centering(params, True)
        hold_off(params, None)
        assert lane_correction.centering_selected(params)
        last = 503.005 + (busy + period + 21) * DT_CTRL
        assert all(cycle(last + i * DT_CTRL) for i in range(period + 20)) and not lc.enabled
        assert lc.params.writes == [(HOLD_KEY, True, False)]

  def test_settings_read_while_old_settings_are_put_back_select_nothing(self):
    # Both stored off. Settings of an earlier build that hold both on are put back by something that still stores
    # Blendful, an installer say, Blendful first, just as controlsd reads the pair: handed to the store right after
    # the leftover was read as off. Off and on would be lane centering selected, which was never stored. The pair
    # is read as the store held it at one moment, so the writes land after it
    params = Params()
    controls, sm = make_controls(LaneCenteringEnabled=False, Blendful=False)
    self.offset(sm)
    run(controls, 50)
    assert lane_correction.stored(params)[0] is False and params.get("LaneCenteringEnabled") is False
    with settings_read(written=[[(RETIRED_KEY, True), ("LaneCenteringEnabled", True)]]) as held:
      refresh(controls)
    assert held == [(False, False), (True, False), (True, True)] and (False, True) not in held
    assert lane_correction.stored(params)[0] is True and params.get("LaneCenteringEnabled") is True
    assert not controls.lane_centering.enabled
    for _ in range(SETTLE):
      self.offset(sm)
      prev = controls.desired_curvature
      assert run(controls, 1) == stock(sm, 1, prev)
      assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
    refresh(controls)  # and the next read, of both on, selects nothing as well
    assert not controls.lane_centering.enabled

    # While lane centering is established: the leftover is stored on just after it was read as off. The pair read is
    # the one stored at that moment, the leftover off and lane centering on, and it stands until the next refresh. That
    # one reads both on, and what was being added is taken away at once, never faded
    controls, sm = make_controls(LaneCenteringEnabled=True, Blendful=False)
    self.offset(sm)
    run(controls)
    assert controls.lane_centering.correction * V_EGO ** 2 > 0.3
    with settings_read(written=[[(RETIRED_KEY, True)]]) as held:
      refresh(controls)
    assert held == [(False, True), (True, True)] and controls.lane_centering.enabled
    refresh(controls)
    assert not controls.lane_centering.enabled
    prev = controls.desired_curvature
    assert run(controls, 1) == stock(sm, 1, prev) and controls.lane_centering.correction == 0.0

    # A controlsd that starts while those writes are landing reads the pair the same way: both off, then both on
    leave(params, False)
    store_centering(params, False)
    with settings_read(written=[[(RETIRED_KEY, True), ("LaneCenteringEnabled", True)]]) as held:
      new = Controls()
    assert (False, True) not in held and not new.lane_centering.enabled
    assert lane_correction.stored(params)[0] is True and params.get("LaneCenteringEnabled") is True

  def test_a_store_write_in_progress_neither_holds_controlsd_up_nor_drops_lane_centering(self):
    # Some value is being stored just when controlsd reads its settings again: it does not wait, lane centering goes
    # on as chosen, and the pair is read on the first frame the store allows. If the store stays busy for a
    # second, nothing is selected: the correction goes at once, through the same limits, until the pair is read
    hold = round(STEER_HOLD_OFF / DT_CTRL)
    controls, sm = make_controls(LaneCenteringEnabled=True, Blendful=False)
    self.offset(sm)
    run(controls)
    established = controls.lane_centering.correction
    assert established * V_EGO ** 2 > 0.3
    start = time.monotonic()
    with store_busy():
      refresh(controls)
      for _ in range(30):
        self.offset(sm)
        run(controls, 1)
        assert controls.lane_centering.active and controls.lane_centering.correction > 0.99 * established
    assert time.monotonic() - start < 2.0, "controlsd did not wait for the store"
    self.offset(sm)
    run(controls, 1)
    assert controls.lane_centering.enabled and controls.lane_centering._selection.owed == 0
    assert controls.lane_centering.correction > 0.99 * established

    with store_busy():
      refresh(controls)
      for frame in range(1, hold):
        self.offset(sm)
        run(controls, 1)
        assert controls.lane_centering.correction > 0.99 * established, frame
      self.offset(sm)
      prev = controls.desired_curvature
      assert run(controls, 1) == stock(sm, 1, prev), "the hundredth frame: nothing added, inside the limits"
      assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.enabled
    self.offset(sm)
    run(controls, 1)
    assert controls.lane_centering.enabled and controls.lane_centering.active
    assert 0.0 < controls.lane_centering.correction < 0.05 * established, "read again, it builds up from nothing"

  def test_the_settings_are_read_again_and_a_busy_store_waited_out_on_the_cycles_own_clock(self):
    # Through whole control cycles as Controls.run makes them: update, which hands lane centering the time of the
    # cycle, the steering, and then the settings read again when controlsd itself finds them due. Nothing here
    # asks for a refresh. On the road that time is the clock that only runs forward. In a replay it is the
    # recorded log time of the message the loop is woken by, for when the settings are read again as much as
    # for how long a pair stands in for a busy store: the same recorded seconds however fast the replay runs
    controls, sm = make_controls(LaneCenteringEnabled=True, Blendful=False)
    self.offset(sm)
    run(controls)
    established = controls.lane_centering.correction
    assert established * V_EGO ** 2 > 0.3
    reads = []
    read = controls.lane_centering.get_params
    controls.lane_centering.get_params = lambda: (reads.append(controls.lane_centering.cycle_time), read())[1]  # type: ignore[method-assign]

    with mock.patch.object(lane_correction, "REPLAY", False):
      before = time.monotonic()
      controls.update()
      assert before <= controls.lane_centering.cycle_time <= time.monotonic()
      controls._param_update_time = 0.0
      controls.get_params_sp(sm)
      assert len(reads) == 1, "on the road they are read with the others, as before"

    def cycle(recorded_s):
      """One control cycle woken by a message recorded at that time. What it steered to, and from what."""
      sm.logMonoTime['selfdriveState'] = int(recorded_s * 1e9)
      controls.update()
      self.offset(sm)
      prev = controls.desired_curvature
      out = run(controls, 1)
      controls.get_params_sp(sm)
      return out, prev

    def close(a, b):
      return abs(a - b) < 1e-6  # a recorded nanosecond count times 1e-9 is not exactly the seconds it stands for

    with mock.patch.object(lane_correction, "REPLAY", True):
      del reads[:]
      cycle(500.0)
      assert close(controls.lane_centering.cycle_time, 500.0), "the recorded time, not this run's"
      assert len(reads) == 1 and close(reads[0], 500.0), "the first cycle of a replay reads them"
      # three recorded seconds of cycles, made as fast as they can be: read again once those have gone by, and not
      # because the replay's own clock says so
      for i in range(1, 300):
        cycle(500.0 + i * DT_CTRL)
      controls._param_update_time = 0.0  # the replay's own clock finds the other settings due
      cycle(502.995)
      assert len(reads) == 1, "not by the replay's own clock"
      cycle(503.005)
      assert len(reads) == 2 and close(reads[1], 503.005), "by recorded time"
      cycle(520.0)  # a replay that skips ahead, or runs far faster than the drive
      assert len(reads) == 3
      cycle(510.0)  # recorded time that goes back
      assert len(reads) == 4
      assert controls.lane_centering.enabled and controls.lane_centering.correction > 0.99 * established

      for start, gap, stands in ((600.0, 1.2, False), (700.0, 0.5, True)):
        with self.subTest(gap=gap):
          del reads[:]
          cycle(start)
          assert len(reads) == 1 and controls.lane_centering._selection.owed == 0
          cycle(start + 2.99)
          assert len(reads) == 1 and controls.lane_centering.correction > 0.99 * established
          with store_busy():
            cycle(start + 3.01)  # due, and the store is busy just then
            assert len(reads) == 2 and controls.lane_centering._selection.owed == 1
            assert controls.lane_centering.enabled and controls.lane_centering.correction > 0.99 * established
            out, prev = cycle(start + 3.01 + gap)  # the next cycle was recorded this much later
            if stands:
              assert controls.lane_centering.enabled and controls.lane_centering.correction > 0.99 * established
            else:
              assert out == stock(sm, 1, prev), "nothing added, inside the limits"
              assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.enabled
            assert len(reads) == 2, "asked again on each frame without another refresh"
          cycle(start + 3.02 + gap)
          assert controls.lane_centering.enabled and controls.lane_centering._selection.owed == 0
          for i in range(SETTLE):
            cycle(start + 3.02 + gap + (i + 1) * DT_CTRL)
          assert controls.lane_centering.correction > 0.99 * established

  def test_four_writes_inside_one_read_add_nothing_to_the_steering_request(self):
    # Both off, and controlsd reads its settings. The leftover is read as off. Both are turned on. Lane centering is read
    # as on. Both are turned off again, and the leftover still reads off. Off and on, lane centering selected, was never
    # stored, and the store ends with both off: nothing may be added to the command, on frames said to be clean
    params = Params()
    for first, second in ((RETIRED_KEY, "LaneCenteringEnabled"), ("LaneCenteringEnabled", RETIRED_KEY)):
      with self.subTest(first=first):
        controls, sm = make_controls(LaneCenteringEnabled=False, Blendful=False)
        self.offset(sm)
        run(controls, 50)
        with settings_read(written=[[(first, True), (second, True)], [(second, False), (first, False)]]) as held:
          refresh(controls)
        assert held == [(False, False), (first == RETIRED_KEY, first != RETIRED_KEY), (True, True),
                        (first == RETIRED_KEY, first != RETIRED_KEY), (False, False)]
        assert (False, True) not in held or first != RETIRED_KEY
        assert lane_correction.stored(params)[0] is False and params.get("LaneCenteringEnabled") is False
        assert not controls.lane_centering.enabled, "lane centering was selected from a pair that was never stored"
        for frame in range(SETTLE):
          self.offset(sm)
          prev = controls.desired_curvature
          assert run(controls, 1) == stock(sm, 1, prev), f"frame {frame}: something was added to the steering request"
          assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
        assert not controls.lane_centering.enabled

  def test_settings_are_followed_at_each_refresh_until_the_choice_is_lost_and_only_a_hold_is_ever_written(self):
    # Turned off and on, as parked choices, it is followed at each refresh and controlsd stores nothing. Once a
    # refresh finds it on beside a leftover that is on, the choice is lost to this controlsd: it asks the store to
    # hold lane centering off, once, and follows nothing that would select it after that
    params = Params()
    controls, sm = make_controls(LaneCenteringEnabled=True, Blendful=False)

    def refresh():
      controls._param_update_time = 0.0
      controls.get_params_sp(controls.sm)

    lost = False
    for blendful, centering in ((False, True), (False, False), (False, True), (True, True), (False, True), (True, False), (False, False), (False, True)):
      with self.subTest(blendful=blendful, centering=centering):
        leave(params, blendful)
        store_centering(params, centering)
        if lost:
          hold_off(params, None)  # even with nothing in the store holding it off
        refresh()
        lost = lost or blendful
        assert controls.lane_centering.enabled == (centering and not blendful and not lost)
        assert controls.lane_centering.params.writes == ([(HOLD_KEY, True, False)] if lost else [])
        for _ in range(SETTLE):
          self.offset(sm)
          run(controls, 1)
        # a setting turned off while parked is eased out by the controller, as before: gone well within the time
        if centering and not blendful and not lost:
          assert controls.lane_centering.active and controls.lane_centering.correction > 1e-5
        else:
          assert not controls.lane_centering.active and abs(controls.lane_centering.correction) < 1e-9
        assert lane_correction.stored(params)[0] is blendful and params.get("LaneCenteringEnabled") is centering

  def test_another_car_is_the_same_whatever_is_said(self):
    for kwargs in ({}, {"stamped": False}, {"blendful_history": True}):
      for blendful in (False, True):
        with self.subTest(kwargs=kwargs, blendful=blendful):
          controls, sm = make_controls(rivian=False, LaneCenteringEnabled=True, Blendful=blendful)
          set_model(sm, path_y=-0.3, command=0.0004, **kwargs)
          assert not controls.lane_centering.enabled
          assert run(controls) == stock(sm)

  def test_statements_arrive_through_controls_update(self):
    # The real path: the model process publishes the statement, then the command. Controls.update reads the
    # command through its SubMaster and then the statement from a socket of its own.
    controls, sm = make_controls(statements=False)
    pm = messaging.PubMaster(['modelDataV2SP', 'modelV2'])
    controls.update()  # a subscriber finds a publisher that has just started on its next read
    history = CommandHistory()

    def model_frame(frame, **kwargs):
      sp_send = messaging.new_message('modelDataV2SP')
      sp_send.valid = True
      sm.model_frames = frame - 1
      self.offset(sm, stamped=False, **kwargs)
      publish_command(pm, sm.msgs['modelV2'].as_reader().as_builder(), sp_send, history)  # a copy: sent once

    def control_frame():
      controls.update()
      return run(controls, 1)[0]

    def wait_for(frame):
      for _ in range(200):
        controls.update()
        if any(kept[1] == frame for kept in controls.command_proofs._proofs):
          return
        time.sleep(0.01)
      raise AssertionError("statement not received")

    model_frame(1)
    wait_for(1)
    for frame in range(2, 40):
      for _ in range(5):  # five control frames to a model frame: the same statement is read once, then nothing new
        control_frame()
        assert controls.lane_centering.correction > 0.0
      model_frame(frame)
      wait_for(frame)
    # from here on, commands as a build running Blendful published them: said to hold it
    def earlier_frame(frame):
      sp_send = messaging.new_message('modelDataV2SP')
      sp_send.valid = True
      sm.model_frames = frame - 1
      self.offset(sm, stamped=False)
      publish_as_a_build_with_blendful(pm, sm.msgs['modelV2'].as_reader().as_builder(), sp_send)

    for frame in (40, 41):
      earlier_frame(frame)
      wait_for(frame)
      for _ in range(5):
        control_frame()
        assert controls.lane_centering.correction == 0.0

  def test_commands_from_each_runtime_end_to_end(self):
    # The command code of each model runtime, its statement, and controlsd acting on the pair. Lane centering acts
    # on the commands of both runtimes of this build, the Default model's and the one that runs every other model,
    # and on none of a build that ran Blendful and said so, with controlsd's own setting on.
    from openpilot.sunnypilot.modeld_v2.tests.test_command_statement import EARLIER_WITH_BLENDFUL, NAMED, STOCK, TINYGRAD, ModelProcess
    for runtime, says, corrected in ((STOCK, NAMED, True), (TINYGRAD, NAMED, True), (STOCK, EARLIER_WITH_BLENDFUL, False),
                                     (TINYGRAD, EARLIER_WITH_BLENDFUL, False)):
      with self.subTest(runtime=runtime, says=says):
        process = ModelProcess(runtime, says=says, added=0.0002)
        controls, sm = make_controls(statements=False)
        assert controls.lane_centering.enabled
        for _ in range(80):
          set_model(sm, path_y=-0.3, stamped=False)
          statement, published = process.frame(v_ego=V_EGO, command=0.0004, model_v2_send=sm.msgs['modelV2'].as_reader().as_builder())
          controls.command_proofs.add(statement)  # sent first, so already received
          read(sm, published.as_builder())
          for _ in range(5):
            prev = controls.desired_curvature
            out = run(controls, 1)
            if corrected:
              assert controls.lane_centering.correction > 0.0
            else:
              assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
              assert out == stock(sm, 1, prev), "steered as the command came: nothing on top of what it holds"
        assert controls.lane_centering.active == corrected

  def test_statement_socket_is_read_once_per_update_and_only_there(self):
    # A replay steps controlsd by its sockets: one read of this one per update, on every car
    class Sock:
      def __init__(self):
        self.reads = []

      def receive(self, non_blocking=False):
        self.reads.append(non_blocking)

    for rivian in (True, False):
      controls, _ = make_controls(rivian=rivian, statements=False)
      sock = Sock()
      controls._command_proof_sock = cast(messaging.SubSocket, sock)
      for n in range(1, 4):
        controls.update()
        assert sock.reads == [True] * n
      run(controls, 3)
      assert len(sock.reads) == 3


  def test_a_process_running_blendful_that_reuses_the_frame_is_stock_before_it_has_said_so(self):
    # A model process of this build, lane centering built up on its commands. It is followed by one of a build
    # running Blendful that publishes the same frame id, frame timestamp and curvature again, in a message of its own,
    # and that command is read before the new process's statement arrives. What was said about the first message
    # does not cover the second: nothing is added on that very frame, nor on any after.
    controls, sm = make_controls(statements=False)
    for _ in range(SETTLE):
      self.offset(sm)
      controls.command_proofs.add(sm.msgs['modelDataV2SP'])
      run(controls, 1)
    assert controls.lane_centering.active and controls.lane_centering.correction > 0.0
    model = sm['modelV2']
    before = (model.frameId, model.timestampEof, struct.pack('<f', model.action.desiredCurvature), sm.logMonoTime['modelV2'])
    sm.model_frames -= 1
    self.offset(sm, stamped=False)  # the new process's command, nothing of its own said yet
    model = sm['modelV2']
    after = (model.frameId, model.timestampEof, struct.pack('<f', model.action.desiredCurvature), sm.logMonoTime['modelV2'])
    assert after[:3] == before[:3] and after[3] > before[3], "the same contents, published again later"
    held = list(controls.command_proofs._proofs)
    assert any(kept[1:4] == after[:3] and kept[4] == int(LaneCorrection.none) for kept in held), "and a clean statement names them"
    prev = controls.desired_curvature
    for _ in range(5):
      assert run(controls, 1)[0] == stock(sm, 1, prev)[0]
      assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
      prev = controls.desired_curvature
    # its own statement, late: the command holds Blendful
    said = sm.msgs['modelDataV2SP']
    said.logMonoTime = sm.log_time - 1
    stamp_command(said.modelDataV2SP, sm['modelV2'], sm.log_time)
    said.modelDataV2SP.command.laneCorrection = LaneCorrection.blendful
    controls.command_proofs.add(said)
    run(controls, 5)
    assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active

  def test_a_command_read_without_its_log_time_is_stock(self):
    controls, sm = make_controls()
    for _ in range(50):
      self.offset(sm)
      run(controls, 1)
    assert controls.lane_centering.correction > 0.0
    target, _ = controls.lateral_target(0.0004, sm['modelV2'], sm['carState'], True, True, controls.desired_curvature, 0.0)
    assert controls.lane_centering.correction == 0.0, "a caller that does not say which message it read gets nothing"
    assert target == clip_curvature(V_EGO, controls.desired_curvature, 0.0004, 0.0)[0]
    # and one whose SubMaster has no log time for the command
    controls, sm = make_controls()
    for _ in range(50):
      self.offset(sm)
      sm.logMonoTime['modelV2'] = 0
      run(controls, 1)
    assert controls.lane_centering.correction == 0.0

  def test_a_statement_event_that_does_not_hold_up_is_stock(self):
    for name in ("not valid", "no log time", "logged after its command"):
      with self.subTest(name):
        controls, sm = make_controls(statements=False)
        for frame in range(100):
          self.offset(sm)
          said = sm.msgs['modelDataV2SP']
          if frame >= 50:
            if name == "not valid":
              said.valid = False
            else:
              said.logMonoTime = 0 if name == "no log time" else sm.log_time + 1
          controls.command_proofs.add(said)
          run(controls, 1)
          assert (controls.lane_centering.correction > 0.0) == (frame < 50)

  def test_driver_steering_while_nothing_is_said_still_holds_centering_off_afterwards(self):
    # The driver takes the wheel during a stretch of commands the model process has said nothing about, and lets
    # go inside it. The hold-off after the driver steers is armed and counted on those frames like on any other:
    # when the statements are back, centering stays out for what is left of it, counted from the release.
    hold = round(STEER_HOLD_OFF / DT_CTRL)
    for unsaid_after_release in (0, 30, hold + 20):
      with self.subTest(unsaid_after_release=unsaid_after_release):
        controls, sm = make_controls()
        for _ in range(SETTLE):
          self.offset(sm)
          run(controls, 1)
        assert controls.lane_centering.active
        sm['carState'].steeringPressed = True
        for _ in range(20):
          self.offset(sm, stamped=False)
          run(controls, 1)
          assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
        sm['carState'].steeringPressed = False
        for _ in range(unsaid_after_release):
          self.offset(sm, stamped=False)
          run(controls, 1)
          assert controls.lane_centering.correction == 0.0
        for _ in range(max(hold - unsaid_after_release, 0)):
          self.offset(sm)
          run(controls, 1)
          assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active, "still held off"
        self.offset(sm)
        run(controls, 1)
        assert controls.lane_centering.active, "the frame after the last of the hold-off"
        # and without the press, the same stretch holds nothing off once it is over
        controls, sm = make_controls()
        for _ in range(SETTLE):
          self.offset(sm)
          run(controls, 1)
        for _ in range(20 + unsaid_after_release):
          self.offset(sm, stamped=False)
          run(controls, 1)
        self.offset(sm)
        run(controls, 1)
        assert controls.lane_centering.active

  def test_what_an_older_build_says_is_stock_from_either_runtime(self):
    # A model process of the build before this one, which named the frame but not the message, and one from before
    # it said anything: controlsd adds nothing to their commands, with lane centering on.
    from openpilot.sunnypilot.modeld_v2.tests.test_command_statement import NAMED, NOTHING, STOCK, TINYGRAD, UNNAMED, ModelProcess
    for runtime, says in itertools.product((STOCK, TINYGRAD), (UNNAMED, NOTHING, NAMED)):
      with self.subTest(runtime=runtime, says=says):
        process = ModelProcess(runtime, says=says)
        controls, sm = make_controls(statements=False)
        assert controls.lane_centering.enabled
        for _ in range(60):
          set_model(sm, path_y=-0.3, stamped=False)
          statement, published = process.frame(v_ego=V_EGO, command=0.0004, model_v2_send=sm.msgs['modelV2'].as_reader().as_builder())
          controls.command_proofs.add(statement)
          read(sm, published.as_builder())
          for _ in range(5):
            prev = controls.desired_curvature
            out = run(controls, 1)
            if says == NAMED:
              assert controls.lane_centering.correction > 0.0
            else:
              assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active
              assert out == stock(sm, 1, prev)

  def test_a_real_model_process_then_one_of_a_build_running_blendful(self):
    # Nothing arranged between the two sides: a model process of its own publishes twenty times a second through the
    # real sockets, and controlsd reads the command through a real SubMaster and the statement from its own socket,
    # a hundred times a second. Lane centering comes on for a process of this build. That process is then
    # replaced by one of a build running Blendful, publishing the same frame id, frame timestamp and curvature, whose first command
    # arrives with no statement of its own: nothing is added to any command of the second process.
    assert os.environ.get("OPENPILOT_PREFIX"), "the sockets of this test are its own"
    controls, sm = make_controls(statements=False)
    sm.live = messaging.SubMaster(['modelV2'])
    processes = []

    def start(blendful, first_command_alone):
      code = ("from openpilot.selfdrive.controls.tests.test_controlsd_lane_centering import model_process; " +
              f"model_process({blendful!r}, {first_command_alone!r})")
      processes.append(subprocess.Popen([sys.executable, "-c", code], env=dict(os.environ)))
      return processes[-1]

    def stop(process):
      process.terminate()
      process.wait(10)

    def control_frame():
      controls.update()
      run(controls, 1)
      time.sleep(DT_CTRL)
      return sm.logMonoTime['modelV2'], controls.lane_centering.correction

    try:
      clean = start(False, False)
      deadline = time.monotonic() + 60
      while not (controls.lane_centering.active and controls.lane_centering.correction > 1e-5):
        assert time.monotonic() < deadline, "lane centering never came on for a real, clean model process"
        assert clean.poll() is None
        control_frame()
      assert sm['modelV2'].frameId == REUSED_FRAME and sm.live.recv_frame['modelV2'] > 0
      # and it stays on, message after message, with not one control frame left out
      sustained = []
      deadline = time.monotonic() + 60
      while len({log_time for log_time, _ in sustained}) < 40:
        assert time.monotonic() < deadline and clean.poll() is None
        sustained.append(control_frame())
      assert all(correction > 0.0 for _, correction in sustained), "lane centering dropped out on a clean process's command"
      assert len(sustained) > 100 and controls.lane_centering.active
      stop(clean)
      for _ in range(20):  # whatever it still had on the way
        control_frame()
      restarted = time.monotonic_ns()
      start(True, True)
      held, first, second_process = None, None, []
      deadline = time.monotonic() + 60
      while len({log_time for log_time, _ in second_process}) < 10:
        assert time.monotonic() < deadline, "nothing arrived from the second model process"
        before = list(controls.command_proofs._proofs)
        log_time, correction = control_frame()
        if log_time > restarted:
          if first is None:
            held, first = before, log_time
          second_process.append((log_time, correction))
          assert sm['modelV2'].frameId == REUSED_FRAME
    finally:
      for process in processes:
        if process.poll() is None:
          process.kill()
          process.wait(10)
    assert all(correction == 0.0 for _, correction in second_process), "lane centering on a command of a process running Blendful"
    assert not controls.lane_centering.active
    # the first of them was read while a clean statement naming the same frame, timestamp and curvature was held,
    # and nothing about that message itself
    model = sm['modelV2']
    contents = (model.frameId, model.timestampEof, struct.pack('<f', model.action.desiredCurvature))
    assert held is not None and any(kept[1:4] == contents and kept[4] == int(LaneCorrection.none) for kept in held)
    assert not any(kept[0] == first for kept in held)
    assert any(kept[4] == int(LaneCorrection.blendful) for kept in controls.command_proofs._proofs), "its statements did arrive after"

  def test_a_long_replayed_run_from_each_runtime(self):
    # What a chained replay feeds controlsd: each model frame's statement and command as the replay harness hands
    # them on, both given the step's one log time (process_replay.StepTimes). Lane centering comes on and stays on,
    # control frame after control frame, for both runtimes of this build, and adds nothing for one of a build running Blendful.
    # A statement that was logged after its command is still not taken, on that frame only.
    from openpilot.selfdrive.test.process_replay.process_replay import StepTimes
    from openpilot.sunnypilot.modeld_v2.tests.test_command_statement import EARLIER_WITH_BLENDFUL, NAMED, STOCK, TINYGRAD, ModelProcess
    late_frame = 200
    for runtime, says, corrected in ((STOCK, NAMED, True), (TINYGRAD, NAMED, True), (TINYGRAD, EARLIER_WITH_BLENDFUL, False)):
      with self.subTest(runtime=runtime, says=says):
        process = ModelProcess(runtime, says=says, added=0.0002)
        controls, sm = make_controls(statements=False)
        step_times = StepTimes()
        on = 0
        for frame in range(300):
          set_model(sm, path_y=-0.3, stamped=False)
          statement, published = process.frame(v_ego=V_EGO, command=0.0004, model_v2_send=sm.msgs['modelV2'].as_reader().as_builder())
          if frame == late_frame:
            statement = statement.as_builder()
            statement.logMonoTime = published.logMonoTime + 1
            statement = statement.as_reader()
          statement, published = step_times.retime([statement, published], 9_000_000_000 + frame * 50_000_000)
          assert statement.logMonoTime == published.logMonoTime == 9_000_000_000 + frame * 50_000_000
          controls.command_proofs.add(statement)
          read(sm, published.as_builder())
          for _ in range(5):
            run(controls, 1)
            if corrected and frame != late_frame:
              assert controls.lane_centering.correction > 0.0, frame
              on += 1
            else:
              assert controls.lane_centering.correction == 0.0 and not controls.lane_centering.active, frame
        assert controls.lane_centering.active == corrected
        assert on == (299 * 5 if corrected else 0)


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

  def test_one_line_side_swaps_are_accepted(self):
    # One-Line Mode at its strongest with its line changing sides, slowly and then every few frames, so the
    # correction is dropped and rebuilt over and over. Through both of the truck's steering paths and the panda:
    # the angle harness, which steers to the curvature under the car port's angle limits, and the stock torque
    # path, which takes controlsd's torque under the driver-torque limits. No frame is refused, and the correction
    # never points at the trusted line.
    for angle in (True, False):
      for speed in (6.0, 15.0, 33.0):
        with self.subTest(angle=angle, speed=speed):
          controls, sm = make_controls(angle=angle, LaneCenteringEnabled=True, LaneCenteringSingleLine=True, LaneCenteringGain=1.0,
                                       LaneCenteringDeadband=0.0)
          truck = Truck(angle=angle)
          assert bool(truck.CC) == angle, "the angle harness controller, or the stock torque path"
          truck.speed = speed
          truck.run(5)
          truck.engage_acc()
          lc = controls.lane_centering
          largest = dropped = torque = 0.0
          for i in range(1800):
            period = 300 if i < 1200 else 7
            side = 1 if (i // period) % 2 == 0 else 2
            one_line(sm, side)
            sm['carState'].vEgo = truck.car_state.vEgo
            sm['carState'].steeringAngleDeg = truck.car_state.steeringAngleDeg
            before = lc.correction
            prev = controls.desired_curvature
            CC, _ = controls.state_control()
            assert CC.latActive and lc.single_line
            assert lc.correction * away(side) >= 0.0
            assert abs(controls.desired_curvature - prev) <= MAX_LATERAL_JERK / max(truck.car_state.vEgo, 1.0) ** 2 * DT_CTRL + 1e-12
            largest = max(largest, abs(lc.correction))
            dropped = max(dropped, abs(before) if before * away(side) < 0.0 else 0.0)
            truck.step(lat_active=True, curvature=CC.actuators.curvature, torque=CC.actuators.torque, mads_available=True)
            assert not truck.refused
            if angle:
              assert truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"] == 1
            else:
              assert truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"] == 1
              torque = max(torque, abs(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"]))
          assert angle or torque > 0.0, "the torque path really steered"
          cap = min(MAX_RAW_CORRECTION, CURVE_MAX_LAT_ACCEL / speed ** 2)
          assert largest > 0.9 * cap, "the correction was really at its cap"
          assert dropped > 0.9 * cap, "and a correction that large was dropped in one frame"

  def test_one_line_far_side_closing_in_is_accepted(self):
    # One-Line Mode at its strongest with a sure road edge on the far side coming and going, slowly and then
    # every few frames, so a push at the cap is taken away in one frame and rebuilt over and over. Through both
    # steering paths and the panda, as above: no frame is refused, the steering target never moves faster than
    # the jerk limit, and with the edge there nothing is added at all.
    for angle in (True, False):
      for speed in (6.0, 15.0, 33.0):
        with self.subTest(angle=angle, speed=speed):
          controls, sm = make_controls(angle=angle, LaneCenteringEnabled=True, LaneCenteringSingleLine=True, LaneCenteringGain=1.0,
                                       LaneCenteringDeadband=0.0)
          truck = Truck(angle=angle)
          assert bool(truck.CC) == angle, "the angle harness controller, or the stock torque path"
          truck.speed = speed
          truck.run(5)
          truck.engage_acc()
          lc = controls.lane_centering
          largest = dropped = torque = 0.0
          for i in range(1800):
            period = 300 if i < 1200 else 7
            closed = (i // period) % 2 == 1
            side = 1 if i < 600 or i >= 1500 else 2
            one_line(sm, side, far_edge=1.8 if closed else None)
            sm['carState'].vEgo = truck.car_state.vEgo
            sm['carState'].steeringAngleDeg = truck.car_state.steeringAngleDeg
            before = lc.correction
            prev = controls.desired_curvature
            CC, _ = controls.state_control()
            assert CC.latActive and lc.single_line
            assert lc.correction * away(side) >= 0.0
            if closed:
              assert lc.correction == 0.0 and lc.holding
              dropped = max(dropped, abs(before))
            assert abs(controls.desired_curvature - prev) <= MAX_LATERAL_JERK / max(truck.car_state.vEgo, 1.0) ** 2 * DT_CTRL + 1e-12
            largest = max(largest, abs(lc.correction))
            truck.step(lat_active=True, curvature=CC.actuators.curvature, torque=CC.actuators.torque, mads_available=True)
            assert not truck.refused
            if angle:
              assert truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"] == 1
            else:
              assert truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"] == 1
              torque = max(torque, abs(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"]))
          assert angle or torque > 0.0, "the torque path really steered"
          cap = min(MAX_RAW_CORRECTION, CURVE_MAX_LAT_ACCEL / speed ** 2)
          assert largest > 0.9 * cap, "the correction was really at its cap"
          assert dropped > 0.9 * cap, "and a correction that large was taken away in one frame"

  def test_one_line_and_two_line_alternating_is_accepted(self):
    # One-Line Mode at its strongest with the far line's trust coming and going, slowly and then every few
    # frames. With two lines the path is on the middle of the lane, so two-line centering asks for nothing, or
    # the lane's middle is on the other side, so it asks for the opposite. The push One-Line Mode built is taken
    # away in one frame at every handover and rebuilt after it. Through both steering paths and the panda: no frame
    # is refused, the steering target never moves faster than the jerk limit, and on a two-line frame nothing of
    # One-Line Mode's push is left.
    for angle in (True, False):
      for speed in (6.0, 15.0, 33.0):
        with self.subTest(angle=angle, speed=speed):
          controls, sm = make_controls(angle=angle, LaneCenteringEnabled=True, LaneCenteringSingleLine=True, LaneCenteringGain=1.0,
                                       LaneCenteringDeadband=0.0)
          truck = Truck(angle=angle)
          assert bool(truck.CC) == angle, "the angle harness controller, or the stock torque path"
          truck.speed = speed
          truck.run(5)
          truck.engage_acc()
          lc = controls.lane_centering
          largest = dropped = torque = 0.0
          for i in range(2400):
            period = 300 if i < 1200 else 7
            two_lines = (i // period) % 2 == 1
            opposite = (i // period) % 4 == 3
            side = 1 if i < 600 or i >= 1800 else 2
            if not two_lines:
              one_line(sm, side)
            elif opposite:
              one_line(sm, side, near=1.5, far=1.0, far_prob=0.95, far_edge=1.8)
            else:
              one_line(sm, side, near=1.2, far=1.2, far_prob=0.95, far_edge=1.8)
            sm['carState'].vEgo = truck.car_state.vEgo
            sm['carState'].steeringAngleDeg = truck.car_state.steeringAngleDeg
            before = lc.correction
            prev = controls.desired_curvature
            CC, _ = controls.state_control()
            assert CC.latActive and lc.active and lc.single_line != two_lines
            if two_lines:
              assert lc.correction * away(side) <= 0.0, "nothing of One-Line Mode's push"
              assert opposite or lc.correction == 0.0
              dropped = max(dropped, before * away(side))
            else:
              assert lc.correction * away(side) >= 0.0
            assert abs(controls.desired_curvature - prev) <= MAX_LATERAL_JERK / max(truck.car_state.vEgo, 1.0) ** 2 * DT_CTRL + 1e-12
            largest = max(largest, abs(lc.correction))
            truck.step(lat_active=True, curvature=CC.actuators.curvature, torque=CC.actuators.torque, mads_available=True)
            assert not truck.refused
            if angle:
              assert truck.sent_values("ACM_SteeringControl")["ACM_EacEnabled"] == 1
            else:
              assert truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaActToi"] == 1
              torque = max(torque, abs(truck.sent_values("ACM_lkaHbaCmd")["ACM_lkaStrToqReq"]))
          assert angle or torque > 0.0, "the torque path really steered"
          cap = min(MAX_RAW_CORRECTION, CURVE_MAX_LAT_ACCEL / speed ** 2)
          assert largest > 0.9 * cap, "the correction was really at its cap"
          assert dropped > 0.9 * cap, "and a push that large was taken away in one frame at a handover"
