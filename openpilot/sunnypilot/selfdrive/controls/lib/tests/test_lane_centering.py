"""
Tests for lane centering, ported from AdventurePilot (Geomglot) alongside the feature, which ported them from
StarPilot (firestar5683/StarPilot). Rewritten for this tree's unittest runner; the cases are AdventurePilot's,
without its recorded-drive replay.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import itertools
import math
import os
import shutil
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from openpilot.common.parameterized import parameterized
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import (CENTER_ERROR_DEADBAND, CURVE_MAX_LAT_ACCEL, DEFAULT_E2E_AUTHORITY,
                                                                          DEFAULT_GAIN, DEFAULT_OFFSET, FAR_EDGE_MIN_DISTANCE,
                                                                          LaneCenteringController, MAX_CENTER_ERROR_DEADBAND, MAX_GAIN,
                                                                          MAX_LANE_STD, MAX_RAW_CORRECTION, MIN_CENTER_TO_LINE, MIN_LANE_PROB,
                                                                          MIN_V_EGO, PARAM_KEYS, RELEASE_TAU, SINGLE_LINE_DEFAULT_DISTANCE,
                                                                          SINGLE_LINE_MAX_DISTANCE, SINGLE_LINE_MIN_DISTANCE, SINGLE_LINE_NEAR_X,
                                                                          SMOOTH_TAU, STEER_HOLD_OFF)
from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import HOLD_KEY, SELECTION_PATIENCE
from openpilot.sunnypilot.selfdrive.controls.lib.tests.settings_files import SwitchFiles, put_file, put_folder, store_busy as _store_busy


class approx:
  """Equal within a tolerance, as approx: relative 1e-6 unless given, or absolute."""
  def __init__(self, expected, rel=None, abs=None):  # noqa: A002
    self.expected, self.rel, self.abs = expected, rel, abs

  def __eq__(self, other):
    tolerance = self.abs if self.abs is not None and self.rel is None else max((self.rel or 1e-6) * abs(self.expected), self.abs or 1e-12)
    return bool(abs(other - self.expected) <= tolerance)

  def __repr__(self):
    return f"approx({self.expected})"


V_EGO = 20.0


# Lines and path reach 150 m at the spacing these cases were written with, so they cover the stretch the bend of
# the lane is measured over at every speed used here. The model's own grid reaches further still.
XS = np.linspace(0.0, 150.0, 154)


class FakeParams(SwitchFiles):
  """Stands in for Params. Only the two kinds of read the controller makes are supported, and they
  return the same types the real store does: a bool for a BOOL key, a float for a FLOAT key. Lane centering's
  switch, and the Blendful switch an earlier build may have left in the store (`left`), are read from their files
  as the controller reads them: setting either in `values` writes its file. `puts` is every write asked of it, as
  asked: the controller makes one, the hold when it finds its choice lost, and that lands here at once."""
  def __init__(self, enabled=True, offset=0.0, authority=1.0, gain=DEFAULT_GAIN, deadband=CENTER_ERROR_DEADBAND,
               single_line=False, edge_dist=SINGLE_LINE_DEFAULT_DISTANCE, lane_dist=SINGLE_LINE_DEFAULT_DISTANCE, left=False):
    self.puts: list[tuple] = []
    self.keep({"LaneCenteringEnabled": bool(enabled), "Blendful": left, "LaneCenteringOffset": float(offset),
               "LaneCenteringE2EAuthority": float(authority), "LaneCenteringGain": float(gain),
               "LaneCenteringDeadband": float(deadband), "LaneCenteringSingleLine": bool(single_line),
               "LaneCenteringSingleLineEdgeDist": float(edge_dist), "LaneCenteringSingleLineLaneDist": float(lane_dist)})

  def get_bool(self, key):
    return bool(self.values[key])

  def get(self, key, return_default=False):
    return self.values[key]

  def put_bool(self, key, value, block=False):
    self.puts.append((key, value, block))
    self.values[key] = value


class ReadsOtherwise(FakeParams):
  """A stand-in store whose own reads give `read`, whatever its files hold, and note what was asked: what a read
  of a setting made at another moment than the reading that selected lane centering could meet. The files are
  what that reading reads, with the switch."""
  def __init__(self, read, **stored):
    super().__init__(**stored)
    self.read, self.asked = read, []

  def get_bool(self, key):
    self.asked.append(key)
    return bool(self.read)

  def get(self, key, return_default=False):
    self.asked.append(key)
    return self.read


# every setting of lane centering's own at a value of its range that is not its default, as FakeParams takes them
CHOSEN = {"offset": 0.05, "authority": 0.9, "gain": 0.5, "deadband": 0.03, "single_line": True, "edge_dist": 1.6, "lane_dist": 1.4}


def _tuning(controller):
  """The seven settings the controller steers with, under the names FakeParams takes them by."""
  return {"offset": controller.offset, "authority": controller.e2e_authority, "gain": controller.gain, "deadband": controller.deadband,
          "single_line": controller.single_line_enabled, "edge_dist": controller.edge_line_distance, "lane_dist": controller.lane_line_distance}


def _path(y, y_std=0.1):
  return SimpleNamespace(x=XS.copy(), y=np.full_like(XS, float(y)), yStd=np.full_like(XS, float(y_std)))


def _model(left=-1.8, right=1.8, model_y=0.0, lane_prob=0.9, lane_std=0.1, path_std=0.1, lane_change=0):
  return SimpleNamespace(
    laneLines=[_path(0.0), _path(left), _path(right), _path(0.0)],
    laneLineProbs=[0.0, lane_prob, lane_prob, 0.0],
    laneLineStds=[0.0, lane_std, lane_std, 0.0],
    position=_path(model_y, path_std),
    meta=SimpleNamespace(laneChangeState=lane_change),
  )


def _controller(enabled=True, offset=0.0, authority=1.0, gain=DEFAULT_GAIN, deadband=CENTER_ERROR_DEADBAND):
  controller = LaneCenteringController(FakeParams(enabled, offset, authority, gain, deadband))
  controller.get_params()
  return controller


def _update(controller, model, *, blinker=False, active=True, valid=True, speed=V_EGO, steering=False):
  return controller.update(0.0, model, speed, blinker, active, valid, steering)


def _converge(model, *, offset=0.0, authority=1.0, gain=DEFAULT_GAIN, deadband=CENTER_ERROR_DEADBAND, frames=300, speed=V_EGO):
  controller = _controller(offset=offset, authority=authority, gain=gain, deadband=deadband)
  output = 0.0
  for _ in range(frames):
    output = _update(controller, model, speed=speed)
  return controller, output


def _bent(model, curvature):
  # bend the lane lines and the path together, as a curve ahead would: y += curvature / 2 * x^2
  for line in (*model.laneLines, model.position):
    line.y = line.y + curvature / 2 * line.x ** 2
  return model


# Single-line mode: every case runs both ways round, trusted line on the car's left (line 1) and on its right (line 2),
# because nothing in this mode may depend on which side of the road the curb is. `near` is the
# trusted line's distance from the model path, `far` the untrusted line's, both positive.


NO_EDGE = None


def _sloped(y_near, y_far):
  """A line at y_near 4 m ahead and y_far at the lookahead, as a line peeling away would be."""
  y = np.interp(XS, [SINGLE_LINE_NEAR_X, V_EGO], [y_near, y_far])
  return SimpleNamespace(x=XS.copy(), y=y, yStd=np.full_like(XS, 0.1))


def _one_line(side, near=1.0, far=2.4, far_prob=0.3, near_edge=NO_EDGE, far_edge=NO_EDGE, near_at_4m=None, model_y=0.0,
              lane_change=0):
  """side 1: the trusted line is on the car's left; side 2: on its right.

  near_edge / far_edge: how far beyond the trusted line / from the path the model puts a road edge it
  is sure of. NO_EDGE gives an edge it is unsure of, which the mode must not use.
  """
  s = -1.0 if side == 1 else 1.0   # direction from the path to the trusted line
  trusted = _path(model_y + s * near) if near_at_4m is None else _sloped(model_y + s * near_at_4m, model_y + s * near)
  other = _path(model_y - s * far)
  lines = [trusted, other] if side == 1 else [other, trusted]
  edges = [_path(model_y + s * (near + (near_edge or 0.0))), _path(model_y - s * (far_edge or 0.0))]
  edge_stds = [0.5 if near_edge is not NO_EDGE else 5.0, 0.5 if far_edge is not NO_EDGE else 5.0]
  if side == 2:
    edges, edge_stds = edges[::-1], edge_stds[::-1]
  probs = [0.9, far_prob] if side == 1 else [far_prob, 0.9]
  return SimpleNamespace(
    laneLines=[_path(0.0), *lines, _path(0.0)],
    laneLineProbs=[0.0, *probs, 0.0],
    laneLineStds=[0.0, 0.1, 0.1, 0.0],
    roadEdges=edges,
    roadEdgeStds=edge_stds,
    position=_path(model_y, 0.1),
    meta=SimpleNamespace(laneChangeState=lane_change),
  )


def _away(side):
  """Sign of a correction that steers away from the trusted line."""
  return 1.0 if side == 1 else -1.0


def _single(frames=300, speed=V_EGO, model=None, **params):
  controller = LaneCenteringController(FakeParams(single_line=True, **params))
  controller.get_params()
  output = 0.0
  for _ in range(frames):
    output = _update(controller, model, speed=speed)
  return controller, output


SIDES = parameterized.expand([1, 2])

HOLD = round(STEER_HOLD_OFF / DT_CTRL)
PATIENCE_FRAMES = round(SELECTION_PATIENCE / DT_CTRL)  # the frame limit on a pair standing in while the store is busy
SETTLED = 4000  # frames, a hundred times the smoothing time: what is left of the approach is below any tolerance here
NON_FINITE = (float("nan"), float("inf"), float("-inf"))
# The float settings: the attribute each is read into, and the default a value that is not a finite number falls to
FLOAT_SETTINGS = {
  "LaneCenteringOffset": ("offset", DEFAULT_OFFSET),
  "LaneCenteringE2EAuthority": ("e2e_authority", DEFAULT_E2E_AUTHORITY),
  "LaneCenteringGain": ("gain", DEFAULT_GAIN),
  "LaneCenteringDeadband": ("deadband", CENTER_ERROR_DEADBAND),
  "LaneCenteringSingleLineEdgeDist": ("edge_line_distance", SINGLE_LINE_DEFAULT_DISTANCE),
  "LaneCenteringSingleLineLaneDist": ("lane_line_distance", SINGLE_LINE_DEFAULT_DISTANCE),
}

# A path well off the middle of a straight lane, with a model unsure enough of it to keep none of the departure:
# the correction it builds is larger than the curve cap at V_EGO.
BIG = {"model_y": 0.6, "path_std": 0.9}
# The ordinary off-center lane most cases above use: its correction is inside the curve cap.
OFF_CENTER = {"left": -1.5, "right": 2.1}

# Everything besides the driver steering that holds centering off, as the arguments of one frame.
# "lane_change" swaps in the same lane with a lane change under way.
INHIBITS = [
  ("turn_signal", {"blinker": True}),
  ("lane_change", {"lane_change": True}),
  ("low_speed", {"speed": 3.0}),
  ("non_finite_speed", {"speed": float("nan")}),
  ("invalid_model", {"valid": False}),
  ("lateral_off", {"active": False}),
]
# Everything that makes centering fade out what it was adding
FADES = [
  ("turn_signal", {"blinker": True}),
  ("lane_change", {"lane_change": True}),
  ("driver_steering", {"steering": True}),
  ("untrusted_lines", {"lane_prob": 0.2}),
  ("implausible_width", {"left": -3.0, "right": 3.0}),
  ("disabled", {"disabled": True}),
]


# Why One-Line Mode adds nothing on a frame, with its line still the only one trusted
ONE_LINE_STANDS_ASIDE = ["turn_signal", "lane_change", "driver_steering", "waiting_after_the_driver", "low_speed", "disabled",
                         "line_peeling_away", "lane_too_narrow", "far_side_unknown", "path_on_the_line", "bad_path_uncertainty"]
# The far side open, by how close the trusted line is: the push each of the cases below starts from
ONE_LINE_OPEN = {0.5: {"near": 0.5, "far": 3.5}, 1.3: {"near": 1.3, "far": 3.5}}
# The far side closing in on a settled push: (name, the scene, how far the path may still move toward it in m)
ONE_LINE_FAR_SIDE = [
  ("road_edge_leaves_nothing", {"near": 0.5, "far": 3.5, "far_edge": 1.8}, 0.0),
  ("road_edge_inside_its_margin", {"near": 0.5, "far": 3.5, "far_edge": 1.2}, 0.0),
  ("road_edge_leaves_a_little", {"near": 0.5, "far": 3.5, "far_edge": 1.9}, 0.1),
  ("middle_of_the_lane_leaves_a_little", {"near": 1.3, "far": 1.5}, 0.1),
  ("middle_of_the_lane_leaves_nothing", {"near": 1.3, "far": 1.3}, 0.0),
]


def _stood_aside(controller, side, reason):
  """One frame with only the line on `side` trusted and One-Line Mode not acting, for one of ONE_LINE_STANDS_ASIDE."""
  kwargs, model = {}, _one_line(side, near=0.5, far=3.5, lane_change=1 if reason == "lane_change" else 0)
  if reason == "turn_signal":
    kwargs = {"blinker": True}
  elif reason == "driver_steering":
    kwargs = {"steering": True}
  elif reason == "waiting_after_the_driver":
    controller.steer_hold_frames = HOLD
  elif reason == "low_speed":
    kwargs = {"speed": 3.0}
  elif reason == "disabled":
    controller.enabled = False
  elif reason == "line_peeling_away":
    model = _one_line(side, near=0.5, far=3.5, near_at_4m=1.2)
  elif reason == "lane_too_narrow":
    model = _one_line(side, near=0.5, far=1.4)
  elif reason == "far_side_unknown":
    model.laneLines[3 - side].y = np.full_like(XS, np.nan)
  elif reason == "path_on_the_line":
    model = _one_line(side, near=0.0, far=3.5)
  elif reason == "bad_path_uncertainty":
    model.position.yStd[5] = np.nan
  return _update(controller, model, **kwargs)


# Every way the model's path uncertainty can be unusable. The single samples sit far from the lookahead point
BAD_PATH_STD = ["nan", "inf", "-inf", "negative", "one_nan", "one_inf", "one_negative", "missing", "none", "wrong_length", "empty"]


def _break_path_std(model, kind):
  std = model.position.yStd
  if kind in ("nan", "inf", "-inf"):
    std[:] = float(kind)
  elif kind == "negative":
    std[:] = -0.1
  elif kind == "one_nan":
    std[100] = np.nan
  elif kind == "one_inf":
    std[-1] = np.inf
  elif kind == "one_negative":
    std[100] = -1e-6
  elif kind == "missing":
    del model.position.yStd
  elif kind == "none":
    model.position.yStd = None
  elif kind == "wrong_length":
    model.position.yStd = std[:-1]
  else:
    model.position.yStd = np.array([])
  return model


# Two-line centering taking over from One-Line Mode: (what it wants compared with the push One-Line Mode had
# built, how far the line One-Line Mode trusted is from the path, how far the newly trusted far line is)
HANDOVERS = [
  ("wants_more_the_same_way", 0.8, 2.0),
  ("wants_less_the_same_way", 1.2, 1.3),
  ("wants_nothing", 1.2, 1.2),
  ("wants_the_other_way", 1.5, 1.0),
]


def _unsure(model):
  """The same frame with a model unsure of its path, so two-line centering gives it none of its departure."""
  model.position.yStd[:] = 0.9
  return model


def _one_line_before(side):
  """One line trusted 1.2 m from the path, the far line 2 m away and not trusted, the road edge beyond it well clear."""
  return _unsure(_one_line(side, near=1.2, far=2.0, far_edge=3.0))


def _two_lines_after(side, near, far):
  """Both lines trusted, with a road edge the model is sure of 1.8 m from the path on the far side."""
  return _unsure(_one_line(side, near=near, far=far, far_prob=0.9, far_edge=FAR_EDGE_MIN_DISTANCE))


def _hand_over(side, near, far):
  """A controller with One-Line Mode's push settled, that push, and what two-line centering settles on afterwards."""
  controller, settled = _single(model=_one_line_before(side), frames=SETTLED)
  assert controller.single_line and controller.one_line_push and settled * _away(side) > 0.0
  reference, demand = _single(model=_two_lines_after(side, near, far), frames=SETTLED)
  assert reference.active and not reference.single_line
  return controller, settled, demand


def _cap(speed=V_EGO):
  return CURVE_MAX_LAT_ACCEL / speed ** 2


def _frame(controller, geometry, case, **kwargs):
  """One frame of `geometry` (the arguments of _model) under one of the INHIBITS or FADES cases."""
  case = dict(case)
  if case.pop("disabled", False):
    controller.enabled = False
  lane_change = 1 if case.pop("lane_change", False) else 0
  model_args = {k: case.pop(k) for k in ("lane_prob", "left", "right") if k in case}
  return _update(controller, _model(**{**geometry, **model_args}, lane_change=lane_change), **{**case, **kwargs})


def _short(model, reach):
  """The same model with both lane lines ending `reach` m ahead."""
  keep = XS <= reach
  for i in (1, 2):
    line = model.laneLines[i]
    model.laneLines[i] = SimpleNamespace(x=line.x[keep], y=line.y[keep], yStd=line.yStd[keep])
  return model


class TestLaneCentering(unittest.TestCase):
  def test_a_setting_is_usable_only_as_exactly_its_own_type_within_its_own_range(self):
    # What says whether a stored or backed up configuration is whole: each of the seven as a value of that
    # setting's own type, and a number within the range it is held to when it is used
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import MAX_OFFSET, RANGE_SLACK, TUNING_KEYS, TUNING_RANGES, tuning_usable, tuning_value
    assert set(TUNING_RANGES) | {"LaneCenteringSingleLine"} == set(TUNING_KEYS) and len(TUNING_KEYS) == 7
    assert {key: held[1:] for key, held in TUNING_RANGES.items()} == {
      "LaneCenteringOffset": (-MAX_OFFSET, MAX_OFFSET), "LaneCenteringE2EAuthority": (0.0, 1.0), "LaneCenteringGain": (0.0, MAX_GAIN),
      "LaneCenteringDeadband": (0.0, MAX_CENTER_ERROR_DEADBAND),
      "LaneCenteringSingleLineEdgeDist": (SINGLE_LINE_MIN_DISTANCE, SINGLE_LINE_MAX_DISTANCE),
      "LaneCenteringSingleLineLaneDist": (SINGLE_LINE_MIN_DISTANCE, SINGLE_LINE_MAX_DISTANCE)}
    for key, (default, low, high) in TUNING_RANGES.items():
      for value in (default, low, high, (low + high) / 2, low - RANGE_SLACK / 2, high + RANGE_SLACK / 2):
        assert tuning_usable(key, value), (key, value)
        assert abs(tuning_value(key, value) - value) <= RANGE_SLACK, "usable as it is: what is stored is what is used"
      for value in (low - 0.01, high + 0.01, low - 2 * RANGE_SLACK, high + 2 * RANGE_SLACK, -1e9, 1e9, float("nan"), float("inf"), float("-inf")):
        assert not tuning_usable(key, value), (key, value)
      # of another type, however much it looks like a number in range: the store holds each of these as a float
      for value in (None, True, False, int(high), int(low), str(default), repr(default).encode(), [default], (default,), {default}, np.float32(default)):
        assert not tuning_usable(key, value), (key, value)
    # what a control that steps in hundredths stores for an end of the range is that end
    assert tuning_usable("LaneCenteringOffset", 0.1 + 0.2) and 0.1 + 0.2 > MAX_OFFSET
    assert tuning_usable("LaneCenteringSingleLine", True) and tuning_usable("LaneCenteringSingleLine", False)
    for value in (None, 0, 1, 0.0, 1.0, "1", "True", b"1", [], np.bool_(True)):
      assert not tuning_usable("LaneCenteringSingleLine", value), value
    # and nothing is usable as a setting that is not one of the seven: the main switch, the Blendful leftover, any other
    for key in ("LaneCenteringEnabled", "Blendful", "LaneCenteringParkedChoice", "LaneCenteringHeldOff", "IsMetric", "", None):
      assert not tuning_usable(key, True) and not tuning_usable(key, 0.5)  # ty: ignore[invalid-argument-type]

  def test_disabled_is_noop(self):
    assert _update(_controller(enabled=False), _model(left=-1.5, right=2.1)) == 0.0

  def test_lateral_inactive_is_noop(self):
    assert _update(_controller(), _model(left=-1.5, right=2.1), active=False) == 0.0

  def test_invalid_model_is_noop(self):
    assert _update(_controller(), _model(left=-1.5, right=2.1), valid=False) == 0.0

  def test_below_min_speed_is_noop(self):
    assert _update(_controller(), _model(left=-1.5, right=2.1), speed=3.0) == 0.0

  def test_non_finite_speed_is_noop(self):
    assert _update(_controller(), _model(left=-1.5, right=2.1), speed=float("nan")) == 0.0

  def test_lane_change_is_noop(self):
    assert _update(_controller(), _model(left=-1.5, right=2.1, lane_change=1)) == 0.0

  @parameterized.expand([
    ("lane_prob", 0.2),      # lines the model does not believe in
    ("lane_std", 0.9),       # lines it is not sure where to put
  ])
  def test_low_confidence_is_noop(self, field, value):
    assert _update(_controller(), _model(left=-1.5, right=2.1, **{field: value})) == 0.0

  @parameterized.expand([
    (-1.0, 1.0),             # 2.0 m, too narrow
    (-1.0, 1.2),             # 2.2 m, still too narrow
    (-3.0, 3.0),             # 6.0 m, too wide
  ])
  def test_implausible_lane_width_is_noop(self, left, right):
    assert _update(_controller(), _model(left=left, right=right)) == 0.0

  def test_narrow_lane_with_both_lines_sure_is_centered(self):
      # A 2.45 m country lane with the car 0.25 m toward one line
    controller, output = _converge(_model(left=-1.0, right=1.45, path_std=0.9))
    assert controller.active
    assert controller.center_error == approx(0.225, abs=1e-6)
    assert output > 0.0

  def test_missing_lane_data_is_noop(self):
    model = _model()
    model.laneLineProbs = [0.9]
    assert _update(_controller(), model) == 0.0

  def test_garbage_model_does_not_raise(self):
    assert _update(_controller(), SimpleNamespace(meta=SimpleNamespace(laneChangeState=0))) == 0.0

  def test_steers_toward_lane_center(self):
    # Lane center sits right of the model path, so the correction should steer right (positive)
    _, right_of_path = _converge(_model(left=-1.5, right=2.1))
    assert right_of_path > 0.0

    # And the mirror image steers left
    _, left_of_path = _converge(_model(left=-2.1, right=1.5))
    assert left_of_path < 0.0

  def test_already_centered_does_nothing(self):
    _, output = _converge(_model())
    assert output == 0.0

  def test_small_error_does_not_chatter(self):
    # inside the deadband, half of it either side of the model path
    controller = _controller()
    edge = controller.deadband * 0.5
    _, output = _converge(_model(left=-1.8 + edge, right=1.8 + edge))
    assert output == 0.0

  def test_offset_direction(self):
    # Positive offset is to the right in the openpilot frame
    _, right = _converge(_model(), offset=0.2)
    _, left = _converge(_model(), offset=-0.2)
    assert right > 0.0 > left
    assert right == approx(-left, abs=1e-9)

  def test_offset_cannot_aim_us_at_a_line(self):
    # A 2.7 m lane leaves only 0.25 m of room before the 1.1 m keep-off, so 0.3 m gets clamped
    clamped, _ = _converge(_model(left=-1.35, right=1.35), offset=0.30)
    allowed, _ = _converge(_model(left=-1.35, right=1.35), offset=0.25)
    assert clamped.correction > 0.0
    assert clamped.correction == approx(allowed.correction, abs=1e-9)

  def test_correction_is_smoothed_and_capped(self):
    model = _model(left=-1.5, right=2.1)
    controller = _controller()

    first = _update(controller, model)
    second = _update(controller, model)
    assert 0.0 < first < second, "correction should build up over several frames, not jump"

    _, settled = _converge(model)
    assert 0.0 < settled <= MAX_RAW_CORRECTION * DEFAULT_GAIN

  def test_correction_stays_within_cap_at_low_speed(self):
    # Low speed means a short lookahead, which is where the raw correction wants to run away.
    # An unsure model (high path std) keeps the e2e break-in from swallowing this large an error.
    _, output = _converge(_model(left=-1.2, right=2.4, path_std=0.9), frames=600, speed=6.0)
    assert output == approx(MAX_RAW_CORRECTION * DEFAULT_GAIN, rel=1e-3), "should be pinned at the cap"

  def test_confident_model_keeps_a_large_deliberate_departure(self):
    # Same geometry, but the model is sure of its path, so it keeps most of its departure
    unsure = _converge(_model(left=-1.7, right=2.1, path_std=0.9))[1]
    confident = _converge(_model(left=-1.7, right=2.1, path_std=0.1))[1]
    assert unsure > confident > 0.0

  def test_authority_sets_how_much_the_model_keeps(self):
    # Same confident model, three authority settings: less authority means more centering
    model = _model(left=-1.7, right=2.3, path_std=0.1)
    full = _converge(model, authority=1.0)[1]
    half = _converge(model, authority=0.5)[1]
    none = _converge(model, authority=0.0)[1]
    assert none > half > full >= 0.0

  def test_zero_authority_ignores_model_confidence(self):
    # With no authority given away, a confident and an unsure model are corrected identically
    confident = _converge(_model(left=-1.7, right=2.3, path_std=0.1), authority=0.0)[1]
    unsure = _converge(_model(left=-1.7, right=2.3, path_std=0.9), authority=0.0)[1]
    assert confident == approx(unsure, abs=1e-9)

  def test_curve_gives_the_model_no_authority(self):
    # A confident model 0.3 m off center keeps part of that on a straight, but in a curve it is cutting the corner
    def settled(curvature, authority):
      return _converge(_bent(_model(model_y=0.3, path_std=0.1), curvature), authority=authority)[1]
    assert settled(0.0, 1.0) > settled(0.0, 0.0)
    assert settled(1 / 300, 1.0) == approx(settled(1 / 300, 0.0), abs=1e-9)

  def test_gentle_bend_is_not_a_curve(self):
    # A 1500 m radius is nearly straight: a model easing over for oncoming traffic there keeps its authority
    bend = 1 / 1500
    assert _converge(_bent(_model(model_y=0.3), bend), authority=1.0)[1] > _converge(_bent(_model(model_y=0.3), bend), authority=0.0)[1]

  def test_curve_push_is_capped(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import CURVE_MAX_LAT_ACCEL
    controller, output = _converge(_bent(_model(model_y=0.6), 1 / 300))
    assert output == approx(-CURVE_MAX_LAT_ACCEL / V_EGO ** 2, rel=1e-3), "should be pinned at the curve cap"
    assert controller.clipped
    # the same cut on a straight is not limited by the curve cap
    assert abs(_converge(_model(model_y=0.6, path_std=0.9))[1]) > CURVE_MAX_LAT_ACCEL / V_EGO ** 2

  def test_curve_cap_leaves_small_corrections_alone(self):
    controller, output = _converge(_bent(_model(model_y=0.1), 1 / 300))
    straight = _converge(_model(model_y=0.1))[1]
    assert output == approx(straight, rel=1e-6)
    assert not controller.clipped

  def test_confidence_loss_fades_rather_than_snaps(self):
    model = _model(left=-1.5, right=2.1)
    controller, settled = _converge(model)
    assert settled > 0.0

    faded = _update(controller, _model(left=-1.5, right=2.1, lane_prob=0.2))
    assert 0.0 < faded < settled

    for _ in range(300):
      faded = _update(controller, _model(left=-1.5, right=2.1, lane_prob=0.2))
    assert abs(faded) < 1e-6

  def test_turn_signal_fades_rather_than_snaps(self):
    model = _model(left=-1.5, right=2.1)
    controller, settled = _converge(model)

    faded = _update(controller, model, blinker=True)
    assert 0.0 < faded < settled

    for _ in range(300):
      faded = _update(controller, model, blinker=True)
    assert abs(faded) < 1e-6

  def test_driver_steering_fades_centering_out(self):
    model = _model(left=-1.5, right=2.1)
    controller, settled = _converge(model)
    faded = _update(controller, model, steering=True)
    assert 0.0 < faded < settled
    for _ in range(300):
      faded = _update(controller, model, steering=True)
    assert abs(faded) < 1e-6
    assert not controller.active

  def test_centering_waits_after_the_driver_lets_go(self):
    model = _model(left=-1.5, right=2.1)
    controller, _ = _converge(model)
    for _ in range(300):
      _update(controller, model, steering=True)
    for _ in range(HOLD - 1):
      assert abs(_update(controller, model)) < 1e-6
      assert not controller.active
    # a flicker of the steering-pressed signal partway through restarts the wait, and the wait is every frame of
    # STEER_HOLD_OFF with the wheel released
    _update(controller, model, steering=True)
    for _ in range(HOLD):
      assert abs(_update(controller, model)) < 1e-6
      assert not controller.active
    assert abs(_update(controller, model)) > 0.0
    assert controller.active

  def test_disabling_mid_drive_fades_rather_than_snaps(self):
    model = _model(left=-1.5, right=2.1)
    controller, settled = _converge(model)

    controller.params.values["LaneCenteringEnabled"] = False
    controller.get_params()

    faded = _update(controller, model)
    assert 0.0 < faded < settled

    for _ in range(300):
      faded = _update(controller, model)
    assert abs(faded) < 1e-6

  def test_lateral_disengage_drops_the_correction_immediately(self):
    model = _model(left=-1.5, right=2.1)
    controller, settled = _converge(model)
    assert settled > 0.0

    assert _update(controller, model, active=False) == 0.0
    assert controller.correction == 0.0

  def test_gain_scales_the_correction(self):
    # Same geometry, three gains. The correction is proportional as long as nothing hits the cap.
    model = _model(left=-1.5, right=2.1, path_std=0.9)
    low = _converge(model, gain=0.30)[1]
    high = _converge(model, gain=0.60)[1]
    assert high == approx(2.0 * low, rel=1e-3)

  def test_zero_gain_is_a_noop(self):
    assert _converge(_model(left=-1.5, right=2.1), gain=0.0)[1] == 0.0

  def test_gain_is_clamped_to_the_ceiling(self):
    # An out of range value must not let the nudge exceed MAX_RAW_CORRECTION
    controller = _controller(gain=99.0)
    # stored like that, lane centering is not selected in the first place: nothing is added at all. And the value
    # does not reach the controller, as itself or as the ceiling in its place: it steers with nothing no reading chose
    assert not controller.enabled and controller.gain == DEFAULT_GAIN
    _, output = _converge(_model(left=-1.0, right=2.6, path_std=0.9), gain=99.0, frames=600, speed=6.0)
    assert output == 0.0
    # nor does it by any read of the controller's own: there is none. With every read through the store giving it,
    # beside a gain stored at the ceiling, the controller asks the store nothing and steers as the ceiling does
    outputs = []
    for params in (ReadsOtherwise(99.0, gain=MAX_GAIN), FakeParams(gain=MAX_GAIN), FakeParams(gain=MAX_GAIN + 5e-7)):
      controller = LaneCenteringController(params)
      controller.get_params()
      assert controller.enabled and controller.gain == MAX_GAIN, "a hair past the ceiling, as a control that steps to it stores it, is the ceiling"
      for _ in range(600):
        output = _update(controller, _model(left=-1.0, right=2.6, path_std=0.9), speed=6.0)
      outputs.append(output)
      assert getattr(params, "asked", []) == []
    assert outputs[0] == outputs[1] == outputs[2] != 0.0 and abs(outputs[0]) <= MAX_RAW_CORRECTION + 1e-12

  def test_deadband_sets_how_much_of_the_error_is_acted_on(self):
    # 20 cm off the middle. A 4 cm deadband leaves 16 cm to act on, a 10 cm one leaves 10 cm.
    # The break-in keys off the full error, which is the same either way, so the ratio is exact.
    model = _model(left=-2.0, right=1.6)
    narrow = _converge(model, deadband=0.04)[1]
    wide = _converge(model, deadband=0.10)[1]
    assert narrow == approx(1.6 * wide, rel=1e-3)

  def test_deadband_is_clamped_to_its_range(self):
    # out of its range it selects nothing, and is not steered with as the end of the range either
    for deadband in (-1.0, 99.0):
      controller = _controller(deadband=deadband)
      assert not controller.enabled and controller.deadband == CENTER_ERROR_DEADBAND
    # a hair past either end, as a control that steps to that end stores it, is that end
    for deadband, held_to in ((-5e-7, 0.0), (MAX_CENTER_ERROR_DEADBAND + 5e-7, MAX_CENTER_ERROR_DEADBAND)):
      controller = _controller(deadband=deadband)
      assert controller.enabled and controller.deadband == held_to

  def test_zero_deadband_leaves_no_holding_zone(self):
    # 2 mm off the middle, which any ordinary deadband would swallow
    controller, output = _converge(_model(left=-1.802, right=1.798), deadband=0.0)
    assert controller.active
    assert not controller.holding
    assert output != 0.0

  def test_telemetry_reports_the_error_before_the_deadband(self):
    # More room on the left, so the car sits 20 cm right of the lane middle and is aimed back to the left.
    # The reported error is the full 20 cm, not what is left after the deadband is taken out.
    controller = _controller()
    _update(controller, _model(left=-2.0, right=1.6))

    assert controller.active
    assert not controller.holding
    assert controller.center_error == approx(-0.2, abs=1e-6)
    assert not controller.clipped

  def test_telemetry_flags_holding_inside_the_deadband(self):
    controller = _controller()
    # 1 cm off, comfortably inside the default tolerance. Keep it well clear of the boundary: a case
    # sitting exactly on it is decided by floating point, not by the rule being tested.
    _update(controller, _model(left=-1.81, right=1.79))

    assert controller.active
    assert controller.holding
    assert abs(controller.center_error) <= controller.deadband
    assert controller.correction == 0.0

  def test_telemetry_is_cleared_when_the_lanes_are_not_trusted(self):
    controller = _controller()
    _update(controller, _model(left=-2.0, right=1.6))
    assert controller.active

    _update(controller, _model(left=-2.0, right=1.6, lane_prob=0.1))
    assert not controller.active
    assert not controller.holding
    assert controller.center_error == 0.0

  def test_telemetry_is_cleared_on_lateral_disengage(self):
    controller = _controller()
    _update(controller, _model(left=-2.0, right=1.6))
    assert controller.active

    _update(controller, _model(left=-2.0, right=1.6), active=False)
    assert not controller.active
    assert controller.center_error == 0.0
    assert not controller.clipped

  def test_telemetry_flags_the_cap_only_when_it_bites(self):
    # A large error at low speed gives a short lookahead, which is the only way to reach the cap.
    # path_std is high so the model keeps no authority and the whole error is acted on.
    model = _model(left=-2.2, right=1.4, path_std=0.9)

    controller = _controller()
    _update(controller, model, speed=6.0)
    assert controller.clipped

    # The same geometry at cruising speed is nowhere near it
    controller = _controller()
    _update(controller, model, speed=30.0)
    assert controller.active
    assert not controller.clipped

  def test_telemetry_direction_follows_the_error_sign(self):
    # Mirror of the case above: more room on the right, so the car sits left of the middle
    # and the error is positive, meaning it is aimed back to the right.
    controller = _controller()
    _update(controller, _model(left=-1.6, right=2.0))
    assert controller.center_error > 0.0

  @SIDES
  def test_single_line_off_by_default(self, side):
    assert _converge(_one_line(side))[1] == 0.0

  @SIDES
  def test_single_line_pushes_away_from_a_close_line(self, side):
    controller, output = _single(model=_one_line(side, near=1.0))
    assert output * _away(side) > 0.0
    assert controller.active and controller.single_line
    assert controller.center_error == approx(_away(side) * 0.5, abs=1e-6)

  @SIDES
  def test_single_line_reports_the_side_of_its_line_for_the_screen(self, side):
    # The indicator marks the line on the side it is on, which is opposite the push. It is reported
    # while holding too, when there is no push to read the side from.
    for near in (1.0, 1.6):
      controller, _ = _single(model=_one_line(side, near=near))
      assert controller.single_line
      assert controller.line_side == -_away(side)
    controller.reset()
    assert not controller.single_line and controller.line_side == 0
    # Two good lines is ordinary centering, with no side to mark
    controller, _ = _single(model=_model(left=-1.0, right=2.4))
    assert not controller.single_line and controller.line_side == 0

  @SIDES
  def test_single_line_leaves_a_car_already_far_enough(self, side):
    controller, output = _single(model=_one_line(side, near=1.6))
    assert output == 0.0
    assert controller.active and controller.holding

  @SIDES
  def test_single_line_does_not_follow_a_line_peeling_away(self, side):
    # 1.0 m from the path at the lookahead but 1.5 m at 4 m: the line is running off, as at an exit
    assert _single(model=_one_line(side, near=1.0, near_at_4m=1.5))[1] == 0.0
    # A line that wobbles by less than the tolerance is still followed
    assert _single(model=_one_line(side, near=1.0, near_at_4m=1.2))[1] * _away(side) > 0.0

  @SIDES
  def test_single_line_stops_at_the_middle_of_the_estimated_lane(self, side):
    # The untrusted far line makes a 2.8 m lane, so the push stops at 1.4 m, not the 1.5 m asked for
    controller, _ = _single(model=_one_line(side, near=1.0, far=1.8))
    assert controller.center_error == approx(_away(side) * 0.4, abs=1e-6)

  @SIDES
  def test_single_line_does_nothing_in_a_lane_too_narrow_to_trust(self, side):
    controller, output = _single(model=_one_line(side, near=1.0, far=1.4))
    assert output == 0.0
    assert not controller.active

  @SIDES
  def test_single_line_keeps_clear_of_the_far_road_edge(self, side):
    # A sure road edge 2.1 m from the car's center on the far side only leaves 0.3 m of the 0.5 m push
    controller, _ = _single(model=_one_line(side, near=1.0, far=3.0, far_edge=2.1))
    assert controller.center_error == approx(_away(side) * 0.3, abs=1e-6)
    # and one already within reach of the tire allows no push at all
    controller, output = _single(model=_one_line(side, near=1.0, far=3.0, far_edge=1.7))
    assert output == 0.0

  @SIDES
  def test_single_line_does_nothing_when_the_far_side_is_unknown(self, side):
    model = _one_line(side, near=1.0)
    model.laneLines[3 - side].y = np.full_like(XS, np.nan)
    controller, output = _single(model=model)
    assert output == 0.0
    assert not controller.active

  @SIDES
  def test_single_line_uses_the_edge_line_distance_at_the_road_edge(self, side):
    # Trusted line 1.4 m away. Edge lines want 1.7 m, lane lines 1.3 m.
    dists = {"edge_dist": 1.7, "lane_dist": 1.3}
    at_edge, _ = _single(model=_one_line(side, near=1.4, far=3.0, near_edge=1.0), **dists)
    assert at_edge.center_error == approx(_away(side) * 0.3, abs=1e-6)
    # A road edge a whole lane beyond it makes it a lane line, already far enough
    in_road, output = _single(model=_one_line(side, near=1.4, far=3.0, near_edge=3.5), **dists)
    assert output == 0.0 and in_road.holding
    # Unsure where the road edge is: the smaller of the two, so the smaller push
    unclear, output = _single(model=_one_line(side, near=1.4, far=3.0), **dists)
    assert output == 0.0 and unclear.holding

  def test_single_line_distances_are_clamped(self):
    # out of their range they select nothing, and are not steered with as the ends of the range either
    controller, output = _single(frames=1, model=_one_line(1), edge_dist=0.0, lane_dist=9.0)
    assert not controller.enabled and output == 0.0
    assert controller.edge_line_distance == controller.lane_line_distance == SINGLE_LINE_DEFAULT_DISTANCE
    # a hair past either end, as a control that steps to that end stores it, is that end
    controller, _ = _single(frames=1, model=_one_line(1), edge_dist=SINGLE_LINE_MIN_DISTANCE - 5e-7, lane_dist=SINGLE_LINE_MAX_DISTANCE + 5e-7)
    assert controller.enabled
    assert controller.edge_line_distance == SINGLE_LINE_MIN_DISTANCE
    assert controller.lane_line_distance == SINGLE_LINE_MAX_DISTANCE

  @SIDES
  def test_single_line_ignores_the_offset_and_model_authority(self, side):
    model = _one_line(side, near=1.0)
    plain = _single(model=model)[1]
    assert _single(model=model, offset=0.3)[1] == approx(plain, abs=1e-12)
    assert _single(model=model, offset=-0.3)[1] == approx(plain, abs=1e-12)
    assert _single(model=model, authority=0.0)[1] == approx(plain, abs=1e-12)

  @SIDES
  def test_single_line_steps_aside_like_the_two_line_mode(self, side):
    model = _one_line(side, near=1.0)
    controller = LaneCenteringController(FakeParams(single_line=True))
    controller.get_params()
    assert _update(controller, model, blinker=True) == 0.0
    assert _update(controller, model, speed=3.0) == 0.0
    assert _update(controller, _one_line(side, near=1.0, lane_change=1)) == 0.0
    assert _update(controller, model, active=False) == 0.0

  @SIDES
  def test_single_line_is_smoothed_and_capped(self, side):
    model = _one_line(side, near=0.5, far=3.5)
    controller = LaneCenteringController(FakeParams(single_line=True))
    controller.get_params()
    first = _update(controller, model, speed=6.0)
    second = _update(controller, model, speed=6.0)
    assert 0.0 < abs(first) < abs(second), "correction should build up over several frames, not jump"
    _, settled = _single(model=model, frames=600, speed=6.0)
    assert settled == approx(_away(side) * MAX_RAW_CORRECTION * DEFAULT_GAIN, rel=1e-3)

  def test_single_line_mode_leaves_two_line_centering_alone(self):
    # With both lines trusted, turning single-line mode on changes nothing
    for model in (_model(left=-1.5, right=2.1), _model(left=-2.1, right=1.5, path_std=0.9), _model()):
      off = _converge(model)[1]
      on = _single(model=model)[1]
      assert on == off

  def test_single_line_mode_needs_one_trusted_line(self):
    assert _single(model=_model(left=-1.0, right=2.4, lane_prob=0.2))[1] == 0.0

  # --- added with the port to this tree ---

  def test_correction_is_symmetric(self):
    # The same displacement to either side gives the same correction with the opposite sign, at every stage:
    # inside the deadband, small, in the model's break-in zone, and at the cap. No fixed trim.
    for shift in (0.01, 0.05, 0.15, 0.3, 0.6, 1.0):
      for path_std in (0.1, 0.9):
        with self.subTest(shift=shift, path_std=path_std):
          right = _converge(_model(model_y=-shift, path_std=path_std))[1]   # path left of center
          left = _converge(_model(model_y=shift, path_std=path_std))[1]     # path right of center
          assert right == approx(-left, abs=1e-12)
          assert right >= 0.0 >= left

  def test_centered_path_gets_no_correction_whatever_the_settings(self):
    for gain in (0.0, 0.6, 1.0):
      for authority in (0.0, 1.0):
        assert _converge(_model(), gain=gain, authority=authority, deadband=0.0)[1] == 0.0

  def test_correction_never_exceeds_the_cap(self):
    for speed in (5.0, 8.0, 20.0, 35.0, 45.0):
      for shift in (-1.2, -0.4, 0.4, 1.2):
        _, output = _converge(_model(left=-2.2, right=2.2, model_y=shift, path_std=0.9), gain=1.0, authority=0.0, frames=600, speed=speed)
        assert abs(output) <= MAX_RAW_CORRECTION + 1e-12

  def test_unavailable_is_never_enabled(self):
    # A car it is not offered on: the setting reads as off at construction and after every refresh
    controller = LaneCenteringController(FakeParams(enabled=True), available=False)
    assert not controller.enabled
    controller.get_params()
    assert not controller.enabled
    assert _update(controller, _model(left=-1.5, right=2.1)) == 0.0

  def test_param_keys_are_the_settings_read(self):
    # and what an earlier build left of its Blendful switch, read only to keep lane centering off beside it: lane_correction.py
    assert set(PARAM_KEYS) | {"Blendful"} == set(FakeParams().values)

  # --- review follow-ups: the hold-off under every other reason to stand aside, the curve cap on the correction
  # --- that is actually applied, and values that are not finite numbers

  @parameterized.expand(INHIBITS)
  def test_steering_under_another_reason_to_stand_aside_still_starts_the_wait(self, _name, inhibit):
    # The driver steers while something else already holds centering off, and both end on the same frame.
    # The wait after the driver lets go still runs in full: centering does not push back the moment the other ends.
    controller, _ = _converge(_model(**OFF_CENTER))
    for _ in range(50):
      _frame(controller, OFF_CENTER, inhibit, steering=True)
    prev = abs(controller.correction)
    for _ in range(HOLD):
      out = _update(controller, _model(**OFF_CENTER))
      assert not controller.active
      assert abs(out) <= prev, "only ever releases during the wait"
      prev = abs(out)
    _update(controller, _model(**OFF_CENTER))
    assert controller.active

  @parameterized.expand(INHIBITS)
  def test_one_pressed_frame_under_another_reason_starts_the_wait(self, _name, inhibit):
    # The shortest press there is, on the last frame of the other reason
    controller, _ = _converge(_model(**OFF_CENTER))
    for _ in range(50):
      _frame(controller, OFF_CENTER, inhibit)
    _frame(controller, OFF_CENTER, inhibit, steering=True)
    for _ in range(HOLD):
      _update(controller, _model(**OFF_CENTER))
      assert not controller.active
    _update(controller, _model(**OFF_CENTER))
    assert controller.active

  @parameterized.expand(INHIBITS)
  def test_wait_runs_down_under_another_reason_to_stand_aside(self, _name, inhibit):
    # The wait is a second from the moment the driver lets go, not a second of otherwise clear road: frames
    # spent standing aside for another reason count toward it.
    elapsed = 30
    controller, _ = _converge(_model(**OFF_CENTER))
    _update(controller, _model(**OFF_CENTER), steering=True)
    for _ in range(elapsed):
      _frame(controller, OFF_CENTER, inhibit)
    for _ in range(HOLD - elapsed):
      _update(controller, _model(**OFF_CENTER))
      assert not controller.active
    _update(controller, _model(**OFF_CENTER))
    assert controller.active

  @parameterized.expand(INHIBITS)
  def test_wait_is_over_when_the_other_reason_outlasts_it(self, _name, inhibit):
    controller, _ = _converge(_model(**OFF_CENTER))
    _update(controller, _model(**OFF_CENTER), steering=True)
    for _ in range(HOLD):
      _frame(controller, OFF_CENTER, inhibit)
    assert controller.steer_hold_frames == 0
    _update(controller, _model(**OFF_CENTER))
    assert controller.active

  def test_reset_clears_the_wait(self):
    controller = _controller()
    _update(controller, _model(**OFF_CENTER), steering=True)
    assert controller.steer_hold_frames == HOLD
    controller.reset()
    assert controller.steer_hold_frames == 0 and controller.correction == 0.0

  def test_curve_cap_holds_from_the_first_frame_of_a_curve(self):
    # A correction built up on a straight is larger than a curve allows. Entering the curve, it is inside the
    # cap on the first frame, not after the smoothing has brought it down.
    controller, built = _converge(_model(**BIG), frames=SETTLED)
    assert abs(built) > _cap() and not controller.curved and controller.straight
    out = built
    for _ in range(300):
      out = _update(controller, _bent(_model(**BIG), 1 / 300))
      assert controller.curved and not controller.straight
      assert abs(out) <= _cap()
    assert out == approx(-_cap(), rel=1e-9)
    assert controller.clipped
    # and back on the straight it builds up again at the usual pace
    first = _update(controller, _model(**BIG))
    assert _cap() < abs(first) < abs(built)
    assert first == approx(-_cap() + (built + _cap()) * (1.0 - math.exp(-DT_CTRL / SMOOTH_TAU)), rel=1e-6)

  def test_curve_cap_follows_the_speed(self):
    # The cap is a lateral acceleration, so it tightens as the car speeds up. The applied correction follows it down.
    controller = _controller()
    curve = {**BIG, "model_y": 0.9}
    for _ in range(SETTLED):
      slow = _update(controller, _bent(_model(**curve), 1 / 300), speed=15.0)
    assert slow == approx(-_cap(15.0), rel=1e-9)
    for speed in (16.0, 20.0, 25.0, 33.0):
      for _ in range(3):
        out = _update(controller, _bent(_model(**curve), 1 / 300), speed=speed)
        assert abs(out) <= _cap(speed)
      assert out == approx(-_cap(speed), rel=1e-9)

  @parameterized.expand(FADES)
  def test_fade_is_held_to_the_curve_cap(self, _name, fade):
    # The bend is not measured while fading out, so a correction built on a straight is inside the cap from the
    # first frame of the fade, and fades from there: it never grows, never changes sign, and ends at nothing.
    controller, built = _converge(_model(**BIG))
    assert built < -_cap()
    out = _frame(controller, BIG, fade)
    assert not controller.active
    assert out == approx(-_cap() * math.exp(-DT_CTRL / RELEASE_TAU), rel=1e-9)
    prev = out
    for _ in range(300):
      out = _frame(controller, BIG, fade)
      assert prev <= out <= 0.0
      prev = out
    assert abs(out) < 1e-6

  @parameterized.expand(FADES)
  def test_fade_inside_the_cap_is_the_plain_fade(self, _name, fade):
    # A correction that is already inside the cap fades exactly as it did before the cap was applied to fades
    controller, settled = _converge(_model(**OFF_CENTER))
    assert 0.0 < settled < _cap()
    expected = settled
    for _ in range(50):
      expected *= math.exp(-DT_CTRL / RELEASE_TAU)
      assert _frame(controller, OFF_CENTER, fade) == approx(expected, rel=1e-9)

  def test_fade_through_the_wait_is_held_to_the_curve_cap(self):
    controller, built = _converge(_model(**BIG))
    assert abs(built) > _cap()
    _update(controller, _model(**BIG), steering=True)
    for _ in range(HOLD):
      out = _update(controller, _model(**BIG))
      assert not controller.active and abs(out) <= _cap()

  def test_fade_does_not_divide_by_a_standstill(self):
    # Below the minimum speed the cap is taken at the minimum speed, where it is looser than the correction can be
    for speed in (0.0, -1.0, 1e-9, 4.9):
      controller, built = _converge(_model(**BIG))
      out = _update(controller, _model(**BIG), speed=speed)
      assert out == approx(built * math.exp(-DT_CTRL / RELEASE_TAU), rel=1e-9)

  def test_lines_too_short_to_measure_the_bend_are_held_to_the_curve_cap(self):
    # Both lines trusted and reaching the lookahead, but not across the stretch the bend is measured over:
    # the lane is not known to be straight, so the cap stays on
    controller = _controller()
    for _ in range(SETTLED):
      out = _update(controller, _short(_model(**BIG), 40.0))
      assert controller.active and not controller.straight
      assert abs(out) <= _cap()
    assert out == approx(-_cap(), rel=1e-9) and controller.clipped
    # the same lane with lines that reach is measured straight, and is not capped
    assert abs(_converge(_model(**BIG))[1]) > _cap()

  @SIDES
  def test_single_line_is_held_to_the_curve_cap(self, side):
    # One-Line Mode does not measure the bend of the lane, so its push never exceeds what a curve would allow
    model = _one_line(side, near=0.5, far=3.5)
    controller = LaneCenteringController(FakeParams(single_line=True))
    controller.get_params()
    for _ in range(SETTLED):
      out = _update(controller, model)
      assert controller.active and controller.single_line and not controller.straight
      assert abs(out) <= _cap()
    assert out == approx(_away(side) * _cap(), rel=1e-9)
    assert controller.clipped
    # a small push is left alone
    controller, small = _single(model=_one_line(side, near=1.4), frames=600)
    assert small == approx(_away(side) * 2.0 * (0.1 - CENTER_ERROR_DEADBAND) / V_EGO ** 2 * DEFAULT_GAIN, rel=1e-6)
    assert abs(small) < _cap() and not controller.clipped

  @SIDES
  def test_losing_a_line_on_a_straight_brings_the_correction_inside_the_cap(self, side):
    # Two-line centering on a straight, pushing harder than the curve cap, when one line stops being trusted and
    # One-Line Mode takes over: inside the cap on the first frame
    controller = LaneCenteringController(FakeParams(single_line=True))
    controller.get_params()
    for _ in range(300):
      built = _update(controller, _model(model_y=-_away(side) * 0.6, path_std=0.9))
    assert built * _away(side) > _cap() and not controller.single_line
    for _ in range(300):
      out = _update(controller, _one_line(side, near=0.5, far=3.5))
      assert controller.single_line
      assert abs(out) <= _cap()
    assert out == approx(_away(side) * _cap(), rel=1e-9)

  @SIDES
  def test_single_line_side_switch_never_pushes_toward_the_trusted_line(self, side):
    # The trusted line changes sides, so the push has to reverse. What was built against the old line points at
    # the new one, so none of it is carried: the correction is away from the trusted line or nothing on every
    # frame, starts again from nothing, and builds at the usual pace to the same push the other way.
    other = 3 - side
    controller, settled = _single(model=_one_line(side, near=0.5, far=3.5), frames=SETTLED)
    assert settled == approx(_away(side) * _cap(), rel=1e-9)
    alpha = 1.0 - math.exp(-DT_CTRL / SMOOTH_TAU)
    prev = 0.0
    for i in range(SETTLED):
      out = _update(controller, _one_line(other, near=0.5, far=3.5))
      assert controller.active and controller.line_side == -_away(other)
      assert out * _away(other) >= 0.0, "never toward the line it trusts"
      assert abs(out) <= _cap()
      if i == 0:
        assert out == approx(_away(other) * _cap() * alpha, rel=1e-9), "built from nothing, not from the old push"
      assert 0.0 <= (out - prev) * _away(other) <= _cap() * alpha + 1e-15
      prev = out
    assert out == approx(_away(other) * _cap(), rel=1e-9)

  @parameterized.expand(itertools.product([1, 2], [1, 2, 3, 7, 10, 28, 30, 100]))
  def test_single_line_repeated_side_switches_never_push_toward_the_trusted_line(self, first, period):
    # The trusted line flickering from side to side, at every pace from each frame to once a second
    controller = LaneCenteringController(FakeParams(single_line=True))
    controller.get_params()
    pushed = 0
    for i in range(3000):
      side = first if (i // period) % 2 == 0 else 3 - first
      out = _update(controller, _one_line(side, near=0.5, far=3.5))
      assert controller.single_line and controller.line_side == -_away(side)
      assert out * _away(side) >= 0.0
      assert abs(out) <= _cap()
      pushed += out != 0.0
    assert pushed > 0, "it still pushes away from the line between switches"

  @SIDES
  def test_two_line_correction_toward_a_line_is_dropped_when_that_line_is_the_only_one(self, side):
    # Two-line centering pushing toward one line when the other stops being trusted: One-Line Mode takes over
    # with the line being pushed toward as its trusted line. None of that push is carried.
    controller = LaneCenteringController(FakeParams(single_line=True))
    controller.get_params()
    for _ in range(SETTLED):
      built = _update(controller, _model(model_y=_away(side) * 0.6, path_std=0.9))
    assert built * _away(side) < -_cap() and not controller.single_line, "pushing toward the line on that side"
    alpha = 1.0 - math.exp(-DT_CTRL / SMOOTH_TAU)
    for i in range(300):
      out = _update(controller, _one_line(side, near=0.5, far=3.5))
      assert controller.single_line
      assert out * _away(side) >= 0.0 and abs(out) <= _cap()
      if i == 0:
        assert out == approx(_away(side) * _cap() * alpha, rel=1e-9)
    # and with the car already far enough from that line there is nothing to push with: it drops to nothing
    controller = LaneCenteringController(FakeParams(single_line=True))
    controller.get_params()
    for _ in range(SETTLED):
      _update(controller, _model(model_y=_away(side) * 0.6, path_std=0.9))
    for _ in range(50):
      assert _update(controller, _one_line(side, near=1.6)) == 0.0
      assert controller.holding

  @SIDES
  def test_two_line_correction_away_from_a_line_is_kept_when_that_line_is_the_only_one(self, side):
    # The other way round nothing is wrong with what is carried, so it is only brought inside the cap
    controller = LaneCenteringController(FakeParams(single_line=True))
    controller.get_params()
    for _ in range(SETTLED):
      built = _update(controller, _model(model_y=-_away(side) * 0.6, path_std=0.9))
    assert built * _away(side) > _cap()
    assert _update(controller, _one_line(side, near=0.5, far=3.5)) == approx(_away(side) * _cap(), rel=1e-9)

  @parameterized.expand(itertools.product([1, 2], ONE_LINE_STANDS_ASIDE, ["same_side", "other_side"]))
  def test_single_line_adds_nothing_on_a_frame_it_is_not_acting(self, side, reason, where):
    # One-Line Mode standing aside for another reason, or unable to work out a push of its own, with its line
    # still the only one trusted: on the side it was or on the other. What it permits on such a frame is nothing,
    # so what it was adding is not faded out, toward the line or toward the far side. It is dropped.
    now = side if where == "same_side" else 3 - side
    controller, settled = _single(model=_one_line(side, near=0.5, far=3.5), frames=SETTLED)
    assert settled == approx(_away(side) * _cap(), rel=1e-9)
    for _ in range(50):
      assert _stood_aside(controller, now, reason) == 0.0
      assert not controller.active

  @parameterized.expand(itertools.product([1, 2], ["no_line_trusted", "lines_unreadable", "both_trusted_turn_signal",
                                                  "both_trusted_lane_too_wide", "one_line_mode_frame_then_nothing"],
                                          [NO_EDGE, 1.8]))
  def test_single_line_push_is_dropped_when_its_line_is_lost(self, side, lost, far_edge):
    # One-Line Mode pushing away from its line when that line stops being the only trusted one and nothing takes
    # over: no line trusted, lines that cannot be read, or both trusted on a frame two-line centering stands
    # aside. With the line gone nothing is known of the room the push was allowed for, a road edge on the far side
    # or not, so it is not faded toward that side. It is dropped on the first frame.
    controller, settled = _single(model=_one_line(side, near=0.5, far=3.5), frames=SETTLED)
    assert settled == approx(_away(side) * _cap(), rel=1e-9) and controller.one_line_push
    for i in range(50):
      model, kwargs = _one_line(side, near=0.5, far=3.5, far_edge=far_edge), {}
      if lost == "no_line_trusted":
        model.laneLineProbs = [0.0, 0.3, 0.3, 0.0]
      elif lost == "lines_unreadable":
        model.laneLineProbs = [0.9]
      elif lost == "both_trusted_turn_signal":
        model.laneLineProbs, kwargs = [0.0, 0.9, 0.9, 0.0], {"blinker": True}
      elif lost == "both_trusted_lane_too_wide":
        model = _model(left=-3.0, right=3.0)
      elif i == 0:
        model = _one_line(side, near=0.5, far=3.5, near_at_4m=1.2, far_edge=far_edge)  # one frame the mode cannot act on, then no line
      else:
        model.laneLineProbs = [0.0, 0.3, 0.3, 0.0]
      assert _update(controller, model, **kwargs) == 0.0
      assert not controller.active and not controller.one_line_push

  @parameterized.expand([(side, *case) for side in (1, 2) for case in HANDOVERS])
  def test_two_line_centering_taking_over_keeps_no_more_than_it_asks_for(self, side, kind, near, far):
    # One-Line Mode pushing away from its line when the far line becomes trusted, with a road edge the model is
    # sure of 1.8 m from the path on that side, where One-Line Mode itself would allow nothing. Two-line centering
    # takes over. What One-Line Mode was adding was allowed by what it knew of one line; now two trusted lines say
    # what is wanted. On the first frame no more of the old push is kept than two-line centering asks for, and
    # none of it the other way: all of it when two-line centering wants more the same way, cut to the demand when
    # it wants less, nothing when it wants nothing or the opposite. From the next frame on it is ordinary two-line
    # centering, frame for frame what a controller without One-Line Mode does from the same correction.
    controller, settled, demand = _hand_over(side, near, far)
    assert settled == approx(_away(side) * 2.0 * (0.3 - CENTER_ERROR_DEADBAND) / V_EGO ** 2 * DEFAULT_GAIN, rel=1e-6)
    alpha = 1.0 - math.exp(-DT_CTRL / SMOOTH_TAU)
    out = _update(controller, _two_lines_after(side, near, far))
    assert controller.active and not controller.single_line and not controller.one_line_push
    if kind == "wants_more_the_same_way":
      assert demand * _away(side) > abs(settled)
      assert out == approx(settled + (demand - settled) * alpha, rel=1e-9)
    elif kind == "wants_less_the_same_way":
      assert 0.0 < demand * _away(side) < 0.5 * abs(settled)
      assert out == approx(demand, rel=1e-9)
    elif kind == "wants_nothing":
      assert demand == 0.0 and out == 0.0 and controller.holding
    else:
      assert demand * _away(side) < -0.5 * abs(settled)
      assert out == approx(demand * alpha, rel=1e-9), "built from nothing, toward the middle of the lane"
    plain = _controller()
    plain.correction = out
    for _ in range(400):
      following = _update(controller, _two_lines_after(side, near, far))
      assert following == _update(plain, _two_lines_after(side, near, far))
      assert min(0.0, demand) - 1e-15 <= following <= max(0.0, demand) + 1e-15
    assert following == approx(demand, rel=1e-3, abs=1e-12)

  @parameterized.expand([(side, *case, frames) for side in (1, 2) for case in HANDOVERS for frames in (1, 2, 5, 20)])
  def test_one_line_push_does_not_outlive_a_spell_of_two_line_centering(self, side, kind, near, far, frames):
    # The far line trusted for a frame or a few, then no line trusted at all. What is faded out after the loss is
    # what two-line centering was asking for and had applied, never more of One-Line Mode's push than that: with
    # two-line centering wanting nothing, or the other way, none of the old push is left to fade toward the far side.
    controller, _, demand = _hand_over(side, near, far)
    for _ in range(frames):
      kept = _update(controller, _two_lines_after(side, near, far))
      assert min(0.0, demand) - 1e-15 <= kept <= max(0.0, demand) + 1e-15
    prev = kept
    for _ in range(200):
      lost = _two_lines_after(side, near, far)
      lost.laneLineProbs = [0.0, 0.3, 0.3, 0.0]
      out = _update(controller, lost)
      assert not controller.active
      assert out == approx(float(np.clip(prev, -_cap(), _cap())) * math.exp(-DT_CTRL / RELEASE_TAU), rel=1e-9, abs=1e-18)
      assert out * _away(side) <= max(0.0, demand * _away(side)) + 1e-15, "nothing of the old push beyond the demand"
      prev = out
    if kind == "wants_nothing":
      assert kept == 0.0 and prev == 0.0

  @parameterized.expand([(side, *case, period) for side in (1, 2) for case in HANDOVERS for period in (1, 2, 3, 7, 30)])
  def test_alternating_between_one_line_and_two_keeps_each_frames_limit(self, side, kind, near, far, period):
    # The far line's trust flickering, at every pace from each frame to three times a second. On a frame with one
    # line trusted the correction is within what One-Line Mode asks for, and on a frame with two it is within what
    # two-line centering asks for: neither carries the other's push past its own demand, or against it.
    controller, settled, demand = _hand_over(side, near, far)
    added = 0
    for i in range(3000):
      if (i // period) % 2 == 0:
        out = _update(controller, _two_lines_after(side, near, far))
        assert controller.active and not controller.single_line
        assert min(0.0, demand) - 1e-15 <= out <= max(0.0, demand) + 1e-15
      else:
        out = _update(controller, _one_line_before(side))
        assert controller.active and controller.single_line
        assert 0.0 <= out * _away(side) <= abs(settled) * (1.0 + 1e-9)
      added += out != 0.0
    assert added > 0, "it still acts between the switches"

  @parameterized.expand([(side, *case) for side in (1, 2) for case in ONE_LINE_FAR_SIDE])
  def test_single_line_gives_way_to_the_far_side_at_once(self, side, _name, closed_in, shift):
    # One-Line Mode pushing away from its line as hard as the cap allows when the far side closes in: a road edge
    # the model is sure of, or the far line moving the middle of the lane. `shift` is how far the far side still
    # lets the path move, in m. The correction is what that permits on the very first frame, partial or nothing,
    # with none of the old push carried toward the far side, and stays there.
    controller, settled = _single(model=_one_line(side, **ONE_LINE_OPEN[closed_in["near"]]), frames=SETTLED)
    assert settled * _away(side) > 0.5 * _cap()
    permitted = _away(side) * 2.0 * max(0.0, shift - CENTER_ERROR_DEADBAND) / V_EGO ** 2 * DEFAULT_GAIN
    assert abs(permitted) < 0.5 * abs(settled), "the far side really takes most of the push away"
    for _ in range(300):
      out = _update(controller, _one_line(side, **closed_in))
      assert controller.active and controller.single_line
      assert out == approx(permitted, abs=1e-12)
      assert controller.holding == (permitted == 0.0)
    # and when the far side opens up again it builds back at the usual pace, from what it had
    alpha = 1.0 - math.exp(-DT_CTRL / SMOOTH_TAU)
    target = settled
    out = _update(controller, _one_line(side, **ONE_LINE_OPEN[closed_in["near"]]))
    assert out == approx(permitted + (target - permitted) * alpha, rel=1e-9, abs=1e-15)

  @SIDES
  def test_single_line_follows_the_far_side_closing_in_gradually(self, side):
    # A far road edge coming closer a little each frame: the correction is never above what that frame permits
    controller, settled = _single(model=_one_line(side, near=0.5, far=3.5, far_edge=3.0), frames=SETTLED)
    assert settled == approx(_away(side) * _cap(), rel=1e-9)
    for far_edge in np.linspace(3.0, 1.7, 400):
      out = _update(controller, _one_line(side, near=0.5, far=3.5, far_edge=float(far_edge)))
      shift = max(0.0, float(far_edge) - FAR_EDGE_MIN_DISTANCE - CENTER_ERROR_DEADBAND)
      permitted = min(_cap(), 2.0 * shift / V_EGO ** 2 * DEFAULT_GAIN)
      assert 0.0 <= out * _away(side) <= permitted + 1e-15
      # falling, it is exactly what is permitted: nothing is smoothed on the way down
      assert out * _away(side) == approx(permitted, abs=1e-12)
    assert out == 0.0

  @parameterized.expand(itertools.product([False, True], range(8)))
  def test_every_branch_in_any_order_keeps_its_limits(self, single_line, seed):
    # Every kind of frame in a random order that is the same on every run: two lines on a straight and in a curve,
    # one line on either side with the far side open, closing, closed or unknown, no line, lines that cannot be
    # read, a path uncertainty that cannot be read, a turn signal, a lane change, the driver steering, a slow
    # stretch, a bad model frame, lateral off, centering switched off and on, and the speed changing. Whatever
    # came before, on every frame:
    #  - the correction is a finite number inside the hard ceiling, and inside the curve cap unless two trusted
    #    lines measure the lane as straight on that frame
    #  - a frame centering does not act on never makes the correction larger
    #  - nothing is active on a pressed frame or in the hundred released frames after it
    #  - with One-Line Mode on and one line trusted, the correction is no more than a controller with no history
    #    would ask for on that frame, and nothing toward the line
    #  - a frame not acted on straight after a frame One-Line Mode acted on adds nothing
    #  - the first frame of two-line centering after One-Line Mode keeps no more than two-line centering asks for
    #  - with One-Line Mode off, one trusted line is never acted on
    rng = np.random.default_rng(seed)
    controller = LaneCenteringController(FakeParams(single_line=single_line, gain=1.0, authority=0.0, deadband=0.0))
    controller.get_params()
    oracle = LaneCenteringController(FakeParams(single_line=single_line, gain=1.0, authority=0.0, deadband=0.0))
    oracle.get_params()
    scene, flags, speed, released, prev, was_one_line = None, {}, V_EGO, HOLD, 0.0, False
    seen: set[tuple] = set()
    for i in range(6000):
      if i % int(rng.integers(1, 40)) == 0 or scene is None:
        kind = str(rng.choice(["two", "two", "curve", "one", "one", "one", "one", "none", "unreadable", "bad_std"]))
        side = int(rng.integers(1, 3))
        near, far = float(rng.uniform(0.2, 1.6)), float(rng.uniform(1.2, 3.6))
        far_edge = None if rng.random() < 0.4 else float(rng.uniform(1.5, 3.0))
        path = float(rng.uniform(-0.7, 0.7))
        scene = (kind, side, near, far, far_edge, path, bool(rng.random() < 0.2), bool(rng.random() < 0.15))
        flags = {"blinker": bool(rng.random() < 0.1), "steering": bool(rng.random() < 0.05), "active": bool(rng.random() > 0.03),
                 "valid": bool(rng.random() > 0.03)}
        speed = float(rng.choice([3.0, 6.0, 12.0, 20.0, 33.0]))
        controller.enabled = bool(rng.random() > 0.05)
      kind, side, near, far, far_edge, path, far_unknown, lane_change = scene
      if kind == "one" or kind == "bad_std":
        model = _one_line(side, near=near, far=far, far_edge=far_edge, lane_change=int(lane_change))
        if far_unknown:
          model.laneLines[3 - side].y = np.full_like(XS, np.nan)
        if kind == "bad_std":
          model.position.yStd[int(rng.integers(0, XS.size))] = float(rng.choice([np.nan, np.inf, -0.1]))
      else:
        model = _model(model_y=path, path_std=0.9, lane_prob=0.2 if kind == "none" else 0.9, lane_change=int(lane_change))
        if kind == "curve":
          model = _bent(model, 1 / 300)
        if kind == "unreadable":
          model.laneLineProbs = [0.9]
      out = _update(controller, model, speed=speed, **flags)
      c = controller.correction
      cap = _cap(max(speed, MIN_V_EGO))
      released = 0 if flags["steering"] else released + 1
      acting = controller.enabled and flags["active"] and flags["valid"] and speed >= MIN_V_EGO and not flags["blinker"] \
               and not lane_change and released > HOLD

      assert math.isfinite(out) and out == c, "nothing but the correction is added to a zero command"
      assert abs(c) <= MAX_RAW_CORRECTION * MAX_GAIN
      if not (controller.active and controller.straight):
        assert abs(c) <= cap * (1.0 + 1e-12)
      if not controller.active:
        assert abs(c) <= abs(prev) * (1.0 + 1e-12)
      if not acting:
        assert not controller.active
      if not (flags["active"] and flags["valid"]):
        assert c == 0.0
      if was_one_line and not controller.active:
        assert c == 0.0, "what One-Line Mode added is never faded"
      if was_one_line and controller.active and not controller.single_line:
        valid, raw = oracle._raw_correction(model, speed)
        wanted_now = float(np.clip(raw, -MAX_RAW_CORRECTION, MAX_RAW_CORRECTION))
        if not oracle.straight:
          wanted_now = float(np.clip(wanted_now, -cap, cap))
        assert valid and min(0.0, wanted_now) - 1e-15 <= c <= max(0.0, wanted_now) + 1e-15, "two-line centering keeps no more than it asks for"
        seen.add(("handed_over", wanted_now != 0.0))
      was_one_line = controller.single_line

      probs, stds = model.laneLineProbs, model.laneLineStds
      one = len(probs) == 4 and (probs[1] >= MIN_LANE_PROB) != (probs[2] >= MIN_LANE_PROB) and max(stds) <= MAX_LANE_STD
      if one and single_line and flags["active"] and flags["valid"]:
        trusted = 1 if probs[1] >= MIN_LANE_PROB else 2
        valid, raw = oracle._raw_correction(model, speed) if acting else (False, 0.0)
        permitted = float(np.clip(raw, -MAX_RAW_CORRECTION, MAX_RAW_CORRECTION)) if valid else 0.0
        permitted = float(np.clip(permitted, -cap, cap))
        assert permitted * _away(trusted) >= 0.0
        assert 0.0 <= c * _away(trusted) <= permitted * _away(trusted) + 1e-15
        seen.add(("one", permitted != 0.0, c != 0.0))
      if one and not single_line:
        assert not controller.active
        seen.add(("one", False, c != 0.0))
      seen.add((kind, controller.active))
      prev = c
    # the walk really went everywhere
    wanted: set[tuple] = {("two", True), ("curve", True), ("none", False), ("unreadable", False), ("bad_std", False)}
    if single_line:
      wanted |= {("one", True), ("one", True, True), ("one", False, False), ("handed_over", True)}
    else:
      wanted |= {("one", False, True), ("one", False, False)}
    assert wanted <= seen, wanted - seen

  @SIDES
  def test_losing_one_line_with_one_line_mode_off_fades_as_before(self, side):
    # One-Line Mode is off by default. Without it there is no trusted line to keep clear of, only two-line
    # centering with nothing to go on, and it fades what it was adding whichever way that points.
    lost = {"laneLineProbs": [0.0, 0.9, 0.3, 0.0] if side == 1 else [0.0, 0.3, 0.9, 0.0]}
    for toward in (1.0, -1.0):
      controller, settled = _converge(_model(model_y=toward * _away(side) * 0.2), frames=SETTLED)
      assert settled * toward * _away(side) < 0.0 and abs(settled) < _cap()
      expected = settled
      for _ in range(50):
        model = _model(model_y=toward * _away(side) * 0.2)
        model.laneLineProbs = lost["laneLineProbs"]
        expected *= math.exp(-DT_CTRL / RELEASE_TAU)
        assert _update(controller, model) == approx(expected, rel=1e-9)
        assert not controller.active

  def test_hold_off_is_every_released_frame_of_a_second(self):
    # 100 Hz and a one second hold-off: after the last pressed frame, exactly 100 frames with the wheel released
    # stay inhibited, and centering acts again on the 101st. However long or short the press was.
    assert DT_CTRL == 0.01 and STEER_HOLD_OFF == 1.0 and HOLD == 100
    for pressed in (1, 2, 50, 300):
      controller, _ = _converge(_model(**OFF_CENTER))
      for _ in range(pressed):
        _update(controller, _model(**OFF_CENTER), steering=True)
        assert not controller.active and controller.steer_hold_frames == HOLD, "a pressed frame spends none of it"
      released = 0
      while True:
        _update(controller, _model(**OFF_CENTER))
        if controller.active:
          break
        released += 1
      assert released == 100

  @parameterized.expand(INHIBITS)
  def test_hold_off_is_every_released_frame_of_a_second_under_another_reason(self, _name, inhibit):
    # The same count when the release happens under another reason to stand aside: that reason's frames are
    # released frames too, so together with the clear ones after it they make exactly 100
    for overlap in (0, 1, 37, 99, 100):
      controller, _ = _converge(_model(**OFF_CENTER))
      _frame(controller, OFF_CENTER, inhibit, steering=True)
      for _ in range(overlap):
        _frame(controller, OFF_CENTER, inhibit)
        assert not controller.active
      for _ in range(HOLD - overlap):
        _update(controller, _model(**OFF_CENTER))
        assert not controller.active
      _update(controller, _model(**OFF_CENTER))
      assert controller.active

  @parameterized.expand(itertools.product(FLOAT_SETTINGS, NON_FINITE))
  def test_non_finite_setting_reads_as_its_default(self, key, value):
    attribute, default = FLOAT_SETTINGS[key]
    # Stored like that, the setting is no value that can be used: lane centering is not selected beside it, and
    # adds nothing in either mode. It is not steered with on a default in that setting's place
    params = FakeParams(single_line=True)
    params.values[key] = value
    controller = LaneCenteringController(params)
    controller.get_params()
    assert getattr(controller, attribute) == default and not controller.enabled
    for model in (_model(**OFF_CENTER), _model(model_y=0.4), _one_line(1, near=1.0), _one_line(2, near=1.0)):
      for _ in range(50):
        assert _update(controller, model) == 0.0 and controller.correction == 0.0 and not controller.active
      controller.reset()
    # review finding: it reached the controller all the same where the controller's own read of the setting met
    # it, a moment after the reading that selected lane centering beside seven usable values, and was steered
    # with as its default. The controller has no read of its own now. With every read through the store giving
    # that value, it asks the store nothing and steers on the seven that were read with the switch
    params = ReadsOtherwise(value, **CHOSEN)
    controller = LaneCenteringController(params)
    controller.get_params()
    assert controller.enabled and _tuning(controller) == CHOSEN and getattr(controller, attribute) != default
    # exactly as a controller does whose store holds those seven and reads as it holds, in both modes
    for model in (_model(**OFF_CENTER), _model(model_y=0.4), _one_line(1, near=1.0), _one_line(2, near=1.0)):
      reference = LaneCenteringController(FakeParams(**CHOSEN))
      reference.get_params()
      steered = False
      for _ in range(50):
        out = _update(controller, model)
        assert math.isfinite(out) and out == _update(reference, model)
        steered = steered or out != 0.0
      assert steered, "what was chosen adds something here: what is compared is not nothing with nothing"
      controller.reset()
    controller.get_params()
    assert params.asked == [] and controller.enabled and _tuning(controller) == CHOSEN

  @parameterized.expand(itertools.product(FLOAT_SETTINGS, [None, "junk", b"", [1.0]]))
  def test_unreadable_setting_reads_as_its_default(self, key, value):
    attribute, default = FLOAT_SETTINGS[key]
    params = FakeParams()
    params.values[key] = value
    controller = LaneCenteringController(params)
    controller.get_params()
    assert getattr(controller, attribute) == default

  def test_float_settings_are_all_covered(self):
    assert set(FLOAT_SETTINGS) == {key for key, value in FakeParams().values.items() if isinstance(value, float)}

  @parameterized.expand(itertools.product([*(attribute for attribute, _ in FLOAT_SETTINGS.values()), "correction"], NON_FINITE))
  def test_non_finite_state_never_reaches_the_command(self, attribute, value):
    # Whatever gets into the controller's own numbers, by whatever route, what it adds to the command is finite
    for model in (_model(**OFF_CENTER), _bent(_model(**BIG), 1 / 300), _one_line(1, near=1.0), _one_line(2, near=1.0)):
      for kwargs in ({}, {"blinker": True}, {"steering": True}, {"speed": 3.0}):
        controller = LaneCenteringController(FakeParams(single_line=True))
        controller.get_params()
        for _ in range(20):
          _update(controller, model)
        setattr(controller, attribute, value)
        for _ in range(20):
          out = _update(controller, model, **kwargs)
          assert math.isfinite(out) and math.isfinite(controller.correction)
          assert abs(out) <= MAX_RAW_CORRECTION

  @parameterized.expand(NON_FINITE)
  def test_non_finite_command_is_passed_on_with_nothing_added(self, value):
    controller, settled = _converge(_model(**OFF_CENTER))
    assert settled > 0.0
    out = controller.update(value, _model(**OFF_CENTER), V_EGO, False, True, True, False)
    assert out == value or (math.isnan(out) and math.isnan(value))
    assert controller.correction == 0.0 and not controller.active
    # a finite command on the next frame is corrected again, from nothing
    out = controller.update(0.001, _model(**OFF_CENTER), V_EGO, False, True, True, False)
    assert math.isfinite(out) and 0.001 < out < 0.001 + settled

  @parameterized.expand(itertools.product(["left", "right", "path", "path_std", "prob", "std"], NON_FINITE))
  def test_non_finite_model_values_add_nothing(self, field, value):
    for build in (lambda: _model(**OFF_CENTER), lambda: _one_line(1, near=1.0), lambda: _one_line(2, near=1.0)):
      model = build()
      if field == "left":
        model.laneLines[1].y[10] = value
      elif field == "right":
        model.laneLines[2].y[10] = value
      elif field == "path":
        model.position.y[10] = value
      elif field == "path_std":
        model.position.yStd[:] = value
      elif field == "prob":
        model.laneLineProbs = [0.0, value, value, 0.0]
      else:
        model.laneLineStds = [0.0, value, value, 0.0]
      controller = LaneCenteringController(FakeParams(single_line=True))
      controller.get_params()
      for _ in range(20):
        out = _update(controller, model)
        assert math.isfinite(out)
        assert out == 0.0 and not controller.active

  @parameterized.expand(itertools.product(BAD_PATH_STD, [0.0, 1 / 300], [0.0, 0.5, 1.0]))
  def test_unusable_path_uncertainty_is_not_acted_on(self, kind, curvature, authority):
    # The path's uncertainty decides how much say the model keeps. One that cannot be read must not be taken for
    # "the model is unsure", which gives centering all of it: the frame is not acted on at all, on a straight and
    # in a curve, whatever the authority setting. Every sample counts, not only the ones around the lookahead.
    def model(std=0.1):
      return _bent(_model(model_y=0.4, path_std=std), curvature)

    def broken():
      return _break_path_std(model(), kind)

    fresh = _controller(authority=authority)
    for _ in range(50):
      assert _update(fresh, broken()) == 0.0
      assert not fresh.active
    # and a correction already being applied is released, never increased
    controller, settled = _converge(model(), authority=authority, frames=SETTLED)
    unsure = _converge(model(std=0.9), authority=authority, frames=SETTLED)[1]
    assert abs(unsure) >= abs(settled)
    prev = abs(settled)
    for _ in range(300):
      out = abs(_update(controller, broken()))
      assert not controller.active
      assert out <= prev
      prev = out
    assert prev < 1e-6 or settled == 0.0

  @parameterized.expand(itertools.product([1, 2], BAD_PATH_STD))
  def test_unusable_path_uncertainty_is_not_acted_on_in_one_line_mode(self, side, kind):
    # One-Line Mode does not use the path's uncertainty, but a frame whose uncertainty cannot be read is a frame
    # the model did not fill in properly, and it is checked before either mode reads anything from the path.
    # Nothing is started on such a frame, and a push already applied is dropped on the first of them.
    def broken():
      return _break_path_std(_one_line(side, near=0.5, far=3.5), kind)

    fresh = LaneCenteringController(FakeParams(single_line=True))
    fresh.get_params()
    for _ in range(50):
      assert _update(fresh, broken()) == 0.0
      assert not fresh.active and not fresh.single_line
    controller, settled = _single(model=_one_line(side, near=0.5, far=3.5), frames=SETTLED)
    assert settled == approx(_away(side) * _cap(), rel=1e-9)
    for _ in range(50):
      assert _update(controller, broken()) == 0.0
      assert not controller.active
    # a good frame afterwards starts again from nothing
    alpha = 1.0 - math.exp(-DT_CTRL / SMOOTH_TAU)
    assert _update(controller, _one_line(side, near=0.5, far=3.5)) == approx(_away(side) * _cap() * alpha, rel=1e-9)

  @parameterized.expand(itertools.product([1, 2], [0.0, 0.3, 0.9, MIN_CENTER_TO_LINE, 1.5], [6.0, 12.0, 20.0, 33.0]))
  def test_default_fade_toward_a_close_line_only_shrinks(self, side, distance, speed):
    # One-Line Mode off, the default. Two-line centering is pushing toward the line on `side` as hard as it can
    # when the other line stops being trusted, with the line that is left `distance` m from the path: on it,
    # well inside the 1.1 m centering never aims closer than, or clear of it. There is no rule about the line
    # that is left in this mode, so what was being added fades out toward it. What bounds that fade: it is inside
    # the curve cap on its first frame, never larger than the frame before, decays at the release rate whatever
    # the distance, and is under a tenth of the cap in half a second.
    controller = LaneCenteringController(FakeParams(gain=1.0, authority=0.0, deadband=0.0))
    controller.get_params()
    for _ in range(SETTLED):
      built = _update(controller, _model(left=-2.4, right=2.4, model_y=_away(side) * 1.0, path_std=0.9), speed=speed)
    cap = _cap(speed)
    assert built * _away(side) < -0.0018, "pushing toward the line on that side, as hard as a meter off center asks for"
    start = min(abs(built), cap)  # at town speeds the hard ceiling is under the curve cap, above them the cap is lower

    def lost():
      model = _model(left=-distance if side == 1 else -3.0, right=3.0 if side == 1 else distance, path_std=0.9)
      model.laneLineProbs = [0.0, 0.9, 0.3, 0.0] if side == 1 else [0.0, 0.3, 0.9, 0.0]
      return model

    fade = []
    for _ in range(200):
      fade.append(_update(controller, lost(), speed=speed))
      assert not controller.active and not controller.single_line
    decay = math.exp(-DT_CTRL / RELEASE_TAU)
    assert fade[0] == approx(-_away(side) * start * decay, rel=1e-9)
    for before, after in itertools.pairwise(fade):
      assert after == approx(before * decay, rel=1e-9, abs=1e-18)
    assert abs(fade[49]) < 0.1 * cap and abs(fade[99]) < 0.01 * cap

    # How far that moves the car: the fade and a drop to nothing in one frame, each through the curvature limits
    # with nothing else steering. Over the first second the fade ends less than 5 cm further toward the line.
    def shift(corrections):
      curvature, y, v_y = built, 0.0, 0.0
      for correction in corrections:
        curvature, _ = clip_curvature(speed, curvature, correction, 0.0)
        v_y += curvature * speed ** 2 * DT_CTRL
        y += v_y * DT_CTRL
      return y

    extra = (shift(fade[:100]) - shift([0.0] * 100)) * -_away(side)
    assert 0.0 <= extra < 0.05

  # --- review follow-ups: a controlsd that has just started, settings that select neither correction plainly, and
  # --- a car lane centering is not offered on

  def test_a_controller_told_it_has_just_started_waits_out_the_whole_hold_off(self):
    # controlsd can be replaced in the middle of a drive, a moment after the driver let go of the wheel. The new one
    # cannot know that, so it starts as if the driver had only just let go: the whole wait, in released frames
    controller = LaneCenteringController(FakeParams(), hold_at_start=True)
    controller.get_params()
    assert controller.steer_hold_frames == HOLD == 100
    for _ in range(HOLD):
      assert _update(controller, _model(**OFF_CENTER)) == 0.0
      assert not controller.active and controller.correction == 0.0
    assert _update(controller, _model(**OFF_CENTER)) != 0.0 and controller.active
    # a press inside that wait starts it again, and frames with steering off count like any other released frame
    controller = LaneCenteringController(FakeParams(), hold_at_start=True)
    controller.get_params()
    for _ in range(40):
      _update(controller, _model(**OFF_CENTER))
    _update(controller, _model(**OFF_CENTER), steering=True)
    assert controller.steer_hold_frames == HOLD
    for _ in range(60):
      assert _update(controller, _model(**OFF_CENTER), active=False) == 0.0
    for _ in range(40):
      assert _update(controller, _model(**OFF_CENTER)) == 0.0 and not controller.active
    _update(controller, _model(**OFF_CENTER))
    assert controller.active
    # one that is not told so acts from its first frame, as these cases have always run it
    assert LaneCenteringController(FakeParams()).steer_hold_frames == 0

  def test_settings_that_select_neither_plainly_take_the_correction_away_at_once(self):
    # 30 m/s and 0.30 m off the middle: an established correction of about a third of a m/s^2. When the settings
    # are then read as on beside a leftover Blendful switch that is on, or cannot be read, none of it is left on the next frame. Fading it,
    # as for a reason to stand aside, would still be adding most of it a tenth of a second later
    speed = 30.0
    model = _model(model_y=-0.3, path_std=0.9)

    def established():
      controller = LaneCenteringController(FakeParams())
      controller.get_params()
      for _ in range(SETTLED):
        correction = _update(controller, model, speed=speed)
      assert correction * speed ** 2 > 0.3 and controller.active
      return controller, correction

    cases = {
      "on beside a leftover Blendful that is on": {"Blendful": True},
      "leftover Blendful on, lane centering off": {"Blendful": True, "LaneCenteringEnabled": False},
      "leftover Blendful not a plain on or off": {"Blendful": None},
      "lane centering not a plain on or off": {"LaneCenteringEnabled": 11},
      "leftover Blendful not a plain on or off, lane centering off": {"Blendful": "0", "LaneCenteringEnabled": False},
      "leftover Blendful unreadable": ("Blendful",),
      "lane centering unreadable": ("LaneCenteringEnabled",),
      "neither readable": ("Blendful", "LaneCenteringEnabled"),
      "leftover Blendful empty": {"Blendful": b""},
      "leftover Blendful with a line end": {"Blendful": b"0\n"},
      "lane centering empty": {"LaneCenteringEnabled": b""},
      "lane centering said in words": {"LaneCenteringEnabled": b"true"},
    }
    for name, change in cases.items():
      with self.subTest(name):
        controller, _ = established()
        if isinstance(change, dict):
          for key, value in change.items():
            if isinstance(value, bytes):
              put_file(controller.params, key, value)  # exactly these bytes in the switch's file
            else:
              controller.params.values[key] = value
        else:
          for key in change:
            put_folder(controller.params, key)  # nothing a value can be read from
        assert controller.params.puts == []
        controller.get_params()
        assert not controller.enabled
        # the one thing it ever stores: asked once, of the store, to hold lane centering off, and not waited for
        assert controller.params.puts == [(HOLD_KEY, True, False)]
        for frame in range(HOLD):
          assert _update(controller, model, speed=speed) == 0.0, frame
          assert controller.correction == 0.0 and not controller.active
        # the wait after the driver steers is still armed and counted on such frames
        _update(controller, model, speed=speed, steering=True)
        assert controller.steer_hold_frames == HOLD
        _update(controller, model, speed=speed)
        assert controller.steer_hold_frames == HOLD - 1
        # review finding: with the settings put back as they were, the next refresh selected lane centering again,
        # and it built up from nothing. Nobody chose it again, parked. This controller adds nothing from the
        # reading that found the choice lost, also with nothing in the store holding it off
        controller.params.values.update({"Blendful": False, "LaneCenteringEnabled": True, HOLD_KEY: None})
        assert lane_correction.centering_selected(controller.params), "the store reads as the whole parked choice again"
        for _ in range(3):
          controller.get_params()
          assert not controller.enabled
          for _ in range(HOLD + 50):
            assert _update(controller, model, speed=speed) == 0.0 and not controller.active and controller.correction == 0.0
        assert controller.params.puts == [(HOLD_KEY, True, False)], "asked for once, and for nothing else"
        # a controller that starts on that store is another process, with a choice it reads as whole
        assert LaneCenteringController(controller.params).enabled

    # Lane centering turned off, with no leftover in the way, is the driver's plain choice, and is still eased out.
    # Nothing was lost: nothing is stored for it, and turned on again it is selected again
    controller, settled = established()
    controller.params.values["LaneCenteringEnabled"] = False
    controller.get_params()
    fade = [_update(controller, model, speed=speed) for _ in range(300)]
    decay = math.exp(-DT_CTRL / RELEASE_TAU)
    assert fade[0] == approx(settled * decay, rel=1e-9) and fade[0] * speed ** 2 > 0.3
    assert all(after == approx(before * decay, rel=1e-9, abs=1e-18) for before, after in itertools.pairwise(fade))
    assert abs(fade[-1]) < 1e-6 * settled
    controller.params.values["LaneCenteringEnabled"] = True
    controller.get_params()
    assert controller.enabled and controller.params.puts == []

  def test_a_car_it_is_not_offered_on_reads_no_settings(self):
    # On any other car nothing here is ever used, so the refresh that controlsd runs every few seconds reads nothing
    class Counting(FakeParams):
      def __init__(self):
        super().__init__()
        self.reads = []

      def get(self, key, return_default=False):
        self.reads.append(key)
        return super().get(key, return_default)

      def get_bool(self, key):
        self.reads.append(key)
        return super().get_bool(key)

    params = Counting()
    controller = LaneCenteringController(params, available=False, hold_at_start=True)
    for _ in range(3):
      controller.get_params()
    assert params.reads == [] and not controller.enabled and controller._selection is None
    assert _update(controller, _model(**OFF_CENTER)) == 0.0 and controller.correction == 0.0
    # where it is offered, a refresh reads none of its tuning values through the store either. They are read from
    # their own files with the switches that say which correction is selected, all at one moment, and what is
    # steered with is what that one reading held (lane_correction.steering)
    params = Counting()
    readings = []
    real = lane_correction.steering
    with mock.patch.object(lane_correction, "steering", lambda *args, **kwargs: readings.append(real(*args, **kwargs)) or readings[-1]):
      controller = LaneCenteringController(params)
      controller.get_params()
    assert params.reads == [] and controller.enabled and len(readings) == 2 and set(readings[-1].own) == set(PARAM_KEYS) - {"LaneCenteringEnabled"}
    params.values["Blendful"] = True
    controller.get_params()
    assert not controller.enabled and params.reads == []

  # --- review follow-up: what lane centering steers with is what the reading that selected it held

  def test_a_setting_stored_right_after_the_selection_was_read_is_not_steered_with(self):
    # review finding: a setting stored between the reading that selected lane centering and the controller's own
    # read of that setting, as no number or outside its range, was steered with as its default or as the end of
    # its range, with lane centering still on. It is steered with as that reading held it, until the next refresh
    # reads all of it again and selects nothing
    model = _model(**OFF_CENTER)
    for key, stored in (("LaneCenteringGain", 99.0), ("LaneCenteringGain", float("nan")), ("LaneCenteringDeadband", -1.0),
                        ("LaneCenteringOffset", float("inf")), ("LaneCenteringE2EAuthority", 7.0), ("LaneCenteringSingleLineEdgeDist", 0.0),
                        ("LaneCenteringSingleLineLaneDist", float("-inf")), ("LaneCenteringSingleLine", 0)):
      with self.subTest(key=key, stored=stored):
        params = FakeParams(**CHOSEN)
        controller = LaneCenteringController(params)
        reference = LaneCenteringController(FakeParams(**CHOSEN))
        reference.get_params()
        real, landed = lane_correction._read, []

        def read(store, keys, wait, one, real=real, landed=landed, params=params, key=key, stored=stored):
          held = real(store, keys, wait, one)
          if not landed:  # straight after the reading, before the controller makes anything of it
            landed.append(held)
            params.values[key] = stored
          return held

        with mock.patch.object(lane_correction, "_read", read):
          controller.get_params()
        assert len(landed) == 1 and isinstance(landed[0], tuple), "the store was read, once"
        assert params.get(key) is stored, "and the setting was stored after that"
        assert controller.enabled and _tuning(controller) == CHOSEN, "on, with the seven that were read with the switch"
        settled = 0.0
        for _ in range(300):
          settled = _update(controller, model)
          assert settled == _update(reference, model)
        assert settled != 0.0 and controller.active
        # the next refresh reads the seven with the switch again: no whole configuration, nothing selected, and what
        # was being added is gone on the next frame, not eased out. What was stored never reaches the controller
        controller.get_params()
        assert not controller.enabled and controller.no_fade and _tuning(controller) == CHOSEN
        assert _update(controller, model) == 0.0 and controller.correction == 0.0 and not controller.active

  def test_while_the_store_is_busy_it_steers_on_with_the_settings_it_was_selected_with(self):
    # A write is in progress at a refresh, and one of the settings' files has changed meanwhile. The pair read last
    # stands in, and so do the seven it was read with: the setting is not read on its own beside the old pair
    model = _model(**OFF_CENTER)
    controller = LaneCenteringController(FakeParams(**CHOSEN))
    controller.get_params()
    reference = LaneCenteringController(FakeParams(**CHOSEN))
    reference.get_params()
    for _ in range(300):
      assert _update(controller, model) == _update(reference, model)
    with _store_busy(controller.params):
      controller.params.values["LaneCenteringGain"] = 0.2
      controller.get_params()
      assert controller.enabled and _tuning(controller) == CHOSEN
      for frame in range(30):
        assert _update(controller, model) == _update(reference, model) != 0.0, frame
        assert _tuning(controller) == CHOSEN
    # read again once the store is free: the whole configuration as it is now, and steered with as that
    out = _update(controller, model)
    selection = controller._selection
    assert selection is not None and selection.owed == 0, "it was read"
    assert controller.enabled and _tuning(controller) == {**CHOSEN, "gain": 0.2}
    assert out != _update(reference, model)

  # --- review follow-up: the two switches are read as the store held them at one moment, under the store's own lock,
  # --- and the control loop never waits for that lock

  def test_a_store_that_is_busy_at_a_refresh_is_not_waited_for_and_drops_nothing_chosen(self):
    # A write of some value is in progress just when the settings are read again. Lane centering stays as it was
    # chosen, frame for frame like a controller that was not disturbed, and reads the pair on the first frame it can
    assert SELECTION_PATIENCE == 1.0 and round(SELECTION_PATIENCE / DT_CTRL) == HOLD == 100
    model = _model(**OFF_CENTER)
    undisturbed, _ = _converge(model)
    controller, _ = _converge(model)
    undisturbed.get_params()
    start = time.monotonic()
    with _store_busy(controller.params):
      controller.get_params()
      assert controller.enabled and controller._selection.owed == 1
      for _ in range(30):
        assert _update(controller, model) == _update(undisturbed, model) and controller.active
      assert controller._selection.owed == 31
    assert time.monotonic() - start < 1.0, "none of it waited for the store"
    for _ in range(120):
      assert _update(controller, model) == _update(undisturbed, model) and controller.active
    assert controller.enabled and controller._selection.owed == 0

  def test_a_store_that_stays_busy_selects_nothing_after_a_second(self):
    # A leftover Blendful switch turned up on beside it, and the store cannot be read at the refresh or for the second after it.
    # The pair read last stands for that second at most. Then nothing is selected, and what was being added is
    # taken away at once: no fade. The wait after the driver steers is armed and counted all the while
    model = _model(**OFF_CENTER)
    for changed in ({"Blendful": True}, {}):
      with self.subTest(changed=changed):
        undisturbed, _ = _converge(model)
        controller, _ = _converge(model)
        controller.params.values.update(changed)
        start = time.monotonic()
        with _store_busy(controller.params):
          controller.get_params()
          for frame in range(1, HOLD):
            assert _update(controller, model) == _update(undisturbed, model) and controller.active, frame
          assert _update(controller, model) == 0.0, "the hundredth frame"
          assert controller.correction == 0.0 and not controller.active and not controller.enabled
          for _ in range(50):
            assert _update(controller, model) == 0.0
          _update(controller, model, steering=True)
          assert controller.steer_hold_frames == HOLD
          _update(controller, model)
          assert controller.steer_hold_frames == HOLD - 1
        assert time.monotonic() - start < 1.0, "none of it waited for the store"
        # the first frame the store can be read on: on beside a leftover that is on, nothing runs. Lane centering alone waits out the driver
        output = _update(controller, model)
        assert controller._selection.owed == 0 and controller.enabled == (not changed)
        assert output == 0.0 and not controller.active
        if not changed:
          for _ in range(HOLD - 2):
            assert _update(controller, model) == 0.0 and not controller.active
          first = _update(controller, model)
          assert controller.active and 0.0 < first < 0.05 * _update(undisturbed, model), "and builds up again from nothing"

  def test_a_change_read_after_a_busy_refresh_is_acted_on_at_once(self):
    # The store was busy at the refresh and is readable three frames later, with a leftover now on beside it: what was
    # being added goes on that frame, all of it. Plainly off, it is eased out as always
    model = _model(**OFF_CENTER)
    for changed, plain in (({"Blendful": True}, False), ({"Blendful": None}, False), ({"LaneCenteringEnabled": False}, True)):
      with self.subTest(changed=changed):
        controller, settled = _converge(model)
        controller.params.values.update(changed)
        with _store_busy(controller.params):
          controller.get_params()
          for _ in range(3):
            assert _update(controller, model) > 0.99 * settled
        output = _update(controller, model)
        assert not controller.enabled and controller._selection.owed == 0
        if plain:
          assert output == approx(settled * math.exp(-DT_CTRL / RELEASE_TAU), rel=2e-3)
        else:
          assert output == 0.0 and controller.correction == 0.0

  def test_a_controller_that_starts_while_the_store_is_busy_adds_nothing_until_it_has_read_the_pair(self):
    params = FakeParams()
    model = _model(**OFF_CENTER)
    with _store_busy(params):
      controller = LaneCenteringController(params)
      assert controller._selection is not None
      assert not controller.enabled and controller._selection.owed == 1
      for _ in range(150):
        assert _update(controller, model) == 0.0 and not controller.active
    first = _update(controller, model)
    assert controller.enabled and controller.active and first > 0.0

  def test_a_store_with_no_lock_file_to_take_is_never_enabled(self):
    class NoFolder(FakeParams):
      gone = False

      def get_param_path(self, key=""):
        return "/no/such/folder/d" if self.gone else super().get_param_path(key)

    params = NoFolder()
    params.gone = True
    controller = LaneCenteringController(params)
    controller.get_params()
    assert not controller.enabled and controller.no_fade
    for _ in range(300):
      assert _update(controller, _model(**OFF_CENTER)) == 0.0

  # --- review follow-up: what stands in while the store is busy ends a second after the store was first found busy,
  # --- on the cycle's own clock, or after as many frames, whichever is first; a read that fails is not waited out

  def _busy_from(self, start):
    """A controller with an established correction, on a clock of its own, whose store is busy from a refresh at
    `start` on. Returns it, the model it steers by and what it adds."""
    model = _model(**OFF_CENTER)
    controller = _controller()
    controller.cycle_time = start - 50.0
    for _ in range(600):
      added = _update(controller, model)
    controller.cycle_time = start
    assert added > 0.0 and controller.active
    return controller, model, added

  def test_a_loop_that_stalls_for_longer_than_the_patience_drops_on_its_next_frame(self):
    # The store is busy at a refresh, and the next control frame comes 1.2 s later: the loop stalled. Counted in
    # frames that is one frame, and the old pair would stand for ninety-nine more. It is more than a second old
    for gap, stands in ((1.2, False), (1.0, False), (0.99, True), (0.01, True)):
      with self.subTest(gap=gap):
        controller, model, added = self._busy_from(1000.0)
        with _store_busy(controller.params):
          controller.get_params()
          assert controller.enabled and controller._selection.owed == 1
          controller.cycle_time = 1000.0 + gap
          out = _update(controller, model)
          if stands:
            assert out == approx(added, rel=2e-3) and controller.enabled and controller.active
          else:
            assert out == 0.0 and controller.correction == 0.0 and not controller.enabled and not controller.active
        # readable again: the pair is read on the next frame and lane centering is selected as stored
        controller.cycle_time += DT_CTRL
        _update(controller, model)
        assert controller.enabled and controller._selection.owed == 0

  def test_frames_that_come_irregularly_end_the_wait_a_second_after_the_first_miss(self):
    # Frames 5, 50 and 300 ms apart, in turn. The pair stands on every frame less than a second after the refresh
    # that found the store busy and on none from a second on, however many frames that was
    rng_steps = [0.005, 0.05, 0.3, 0.012, 0.2, 0.09, 0.3, 0.05, 0.005, 0.3]
    for offset in range(len(rng_steps)):
      steps = rng_steps[offset:] + rng_steps[:offset]
      controller, model, added = self._busy_from(77.0)
      with _store_busy(controller.params):
        controller.get_params()
        elapsed, dropped_at = 0.0, None
        for frame, step in enumerate(steps * 3):
          elapsed += step
          controller.cycle_time = 77.0 + elapsed
          out = _update(controller, model)
          if elapsed < SELECTION_PATIENCE - 1e-9:
            assert out == approx(added, rel=2e-3) and controller.active, (offset, frame, elapsed)
          else:
            assert out == 0.0 and not controller.enabled, (offset, frame, elapsed)
            dropped_at = dropped_at or frame
        assert dropped_at is not None and dropped_at < PATIENCE_FRAMES, "long before the frame limit"

  def test_the_frame_limit_still_ends_it_when_the_clock_hardly_moves(self):
    # A hundred frames in a tenth of a second of the cycle's clock, or with a clock that stands still: the frame
    # limit is the earlier one, and ends it on the hundredth frame as before
    for step in (0.001, 0.0):
      controller, model, added = self._busy_from(5.0)
      with _store_busy(controller.params):
        controller.get_params()
        for frame in range(1, PATIENCE_FRAMES):
          controller.cycle_time += step
          assert _update(controller, model) == approx(added, rel=2e-3), frame
        controller.cycle_time += step
        assert _update(controller, model) == 0.0 and not controller.enabled

  def test_another_refresh_or_another_miss_does_not_start_the_wait_over(self):
    controller, model, added = self._busy_from(10.0)
    with _store_busy(controller.params):
      controller.get_params()
      for now in (10.3, 10.6, 10.9):
        controller.cycle_time = now
        controller.get_params()  # asked again, and busy again
        assert _update(controller, model) == approx(added, rel=2e-3)
      controller.cycle_time = 11.0
      controller.get_params()
      assert not controller.enabled and controller.no_fade, "a second after the first miss, not after the last"
      assert _update(controller, model) == 0.0

  def test_a_clock_that_goes_backwards_ends_the_wait(self):
    controller, model, _ = self._busy_from(500.0)
    with _store_busy(controller.params):
      controller.get_params()
      controller.cycle_time = 499.0
      assert _update(controller, model) == 0.0 and not controller.enabled

  def test_a_replay_counts_the_recorded_time_however_fast_it_runs(self):
    # In a replay the cycle's clock is the recorded log time of the message the loop waits on. Played many times
    # faster than the drive, or slower, the pair stands for the same recorded second and the same frames
    from openpilot.sunnypilot.selfdrive.controls.lib import lane_correction
    with mock.patch.object(lane_correction, "REPLAY", True), \
         mock.patch.object(lane_correction.time, "monotonic", side_effect=AssertionError("the wall clock was read for the patience")):
      assert lane_correction.cycle_time(123_456_000_000) == approx(123.456)
    with mock.patch.object(lane_correction, "REPLAY", False):
      assert abs(lane_correction.cycle_time(123_456_000_000) - time.monotonic()) < 5.0, "on the road: the clock that only runs forward"
    for recorded_step, frames_stood in ((1 / 128, PATIENCE_FRAMES - 1), (1 / 64, 63), (0.25, 3)):  # steps a float holds exactly
      for wall_pause in (0.0, 0.002):  # the replay's own pace: as fast as it can, or held up
        controller, model, _ = self._busy_from(9000.0)
        with _store_busy(controller.params):
          controller.get_params()
          stood = 0
          for _ in range(PATIENCE_FRAMES + 5):
            controller.cycle_time += recorded_step
            if wall_pause:
              time.sleep(wall_pause / 20)
            if _update(controller, model) > 0.0:
              stood += 1
          assert stood == frames_stood, (recorded_step, wall_pause, stood)

  def test_a_read_that_fails_is_not_waited_out(self):
    # Not a write in progress: the switch's file, the folder of values or the store's lock file cannot be read.
    # Nothing stands in for that. The correction is gone on the next frame, and comes back, after the wait that
    # follows nothing, only when a pair is read again
    def lost_folder(params):
      os.rename(os.path.join(params.folder.name, "d"), os.path.join(params.folder.name, "gone"))

    def lost_lock(params):
      shutil.rmtree(params.folder.name)

    def not_a_value(params):
      put_folder(params, "Blendful")

    def emptied(params):
      put_file(params, "LaneCenteringEnabled", b"")

    for break_it in (lost_folder, lost_lock, not_a_value, emptied):
      with self.subTest(break_it.__name__):
        controller, model, _ = self._busy_from(40.0)
        break_it(controller.params)
        controller.get_params()
        assert not controller.enabled and controller.no_fade and controller._selection.owed == 0
        assert controller._selection.pair != (False, True)
        assert _update(controller, model) == 0.0 and controller.correction == 0.0 and not controller.active

  def test_a_switch_never_stored_is_off(self):
    # A file that is not there, in a folder of values that was opened: off, for the switch and for the leftover. So a store that
    # holds neither selects nothing, and lane centering runs only where its own file holds exactly 1 beside a
    # leftover Blendful switch that is off, stored so or not there
    for left, centering, selects in ((None, None, False), (b"0", None, False), (b"1", None, False), (b"", None, False),
                                         (None, b"0", False), (None, b"", False), (None, b"2", False), (None, b"1\n", False),
                                         (None, b"1", True), (b"0", b"1", True), (b"1", b"1", False), (b"", b"1", False)):
      params = FakeParams()
      put_file(params, "Blendful", left)
      put_file(params, "LaneCenteringEnabled", centering)
      controller = LaneCenteringController(params)
      assert controller.enabled is selects, (left, centering)
      controller.get_params()  # and the same at every refresh of the settings
      assert controller.enabled is selects, (left, centering)

    # whatever default is declared for it, and where none is: never stored is not on
    for declared in (True, False, None, b"1", 1):
      class Declares(FakeParams):
        def get_default_value(self, key, declared=declared):
          return declared

      params = Declares()
      put_file(params, "LaneCenteringEnabled", None)
      assert not LaneCenteringController(params).enabled, declared
      # the record of the parked choice beside a switch that is not there is a choice that is not whole: the store
      # is asked to hold it off, and the switch put back beside that record is on for no controller after that
      assert params.puts == [(HOLD_KEY, True, False)]
      put_file(params, "LaneCenteringEnabled", b"1")
      assert not LaneCenteringController(params).enabled, "put back is not chosen again"
      assert LaneCenteringController(Declares()).enabled, "stored on as a parked choice is on, whatever is declared"
