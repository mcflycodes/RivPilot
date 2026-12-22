"""
Tests for lane centering, ported from AdventurePilot (Geomglot) alongside the feature, which ported them from
StarPilot (firestar5683/StarPilot). Rewritten for this tree's unittest runner; the cases are AdventurePilot's,
without its recorded-drive replay.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import itertools
import math
import unittest
from types import SimpleNamespace

import numpy as np

from openpilot.common.parameterized import parameterized
from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import (CENTER_ERROR_DEADBAND, CURVE_MAX_LAT_ACCEL, DEFAULT_E2E_AUTHORITY,
                                                                          DEFAULT_GAIN, DEFAULT_OFFSET, LaneCenteringController,
                                                                          MAX_CENTER_ERROR_DEADBAND, MAX_GAIN, MAX_RAW_CORRECTION,
                                                                          PARAM_KEYS, RELEASE_TAU, SINGLE_LINE_DEFAULT_DISTANCE,
                                                                          SINGLE_LINE_MAX_DISTANCE, SINGLE_LINE_MIN_DISTANCE, SINGLE_LINE_NEAR_X,
                                                                          SMOOTH_TAU, STEER_HOLD_OFF)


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


class FakeParams:
  """Stands in for Params. Only the two kinds of read the controller makes are supported, and they
  return the same types the real store does: a bool for a BOOL key, a float for a FLOAT key."""
  def __init__(self, enabled=True, offset=0.0, authority=1.0, gain=DEFAULT_GAIN, deadband=CENTER_ERROR_DEADBAND,
               single_line=False, edge_dist=SINGLE_LINE_DEFAULT_DISTANCE, lane_dist=SINGLE_LINE_DEFAULT_DISTANCE):
    self.values = {"LaneCenteringEnabled": bool(enabled), "LaneCenteringOffset": float(offset),
                   "LaneCenteringE2EAuthority": float(authority), "LaneCenteringGain": float(gain),
                   "LaneCenteringDeadband": float(deadband), "LaneCenteringSingleLine": bool(single_line),
                   "LaneCenteringSingleLineEdgeDist": float(edge_dist), "LaneCenteringSingleLineLaneDist": float(lane_dist)}

  def get_bool(self, key):
    return bool(self.values[key])

  def get(self, key, return_default=False):
    return self.values[key]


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
    assert controller.gain == MAX_GAIN
    _, output = _converge(_model(left=-1.0, right=2.6, path_std=0.9), gain=99.0, frames=600, speed=6.0)
    assert abs(output) <= MAX_RAW_CORRECTION + 1e-12

  def test_deadband_sets_how_much_of_the_error_is_acted_on(self):
    # 20 cm off the middle. A 4 cm deadband leaves 16 cm to act on, a 10 cm one leaves 10 cm.
    # The break-in keys off the full error, which is the same either way, so the ratio is exact.
    model = _model(left=-2.0, right=1.6)
    narrow = _converge(model, deadband=0.04)[1]
    wide = _converge(model, deadband=0.10)[1]
    assert narrow == approx(1.6 * wide, rel=1e-3)

  def test_deadband_is_clamped_to_its_range(self):
    assert _controller(deadband=-1.0).deadband == 0.0
    assert _controller(deadband=99.0).deadband == MAX_CENTER_ERROR_DEADBAND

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
    controller, _ = _single(frames=1, model=_one_line(1), edge_dist=0.0, lane_dist=9.0)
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
    assert set(PARAM_KEYS) == set(FakeParams().values)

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

  @parameterized.expand(itertools.product([1, 2], ["turn_signal", "lane_change", "driver_steering", "low_speed", "line_peeling_away",
                                                  "lane_too_narrow", "far_side_unknown"]))
  def test_single_line_fade_never_points_toward_the_trusted_line(self, side, reason):
    # The trusted line changes sides while One-Line Mode is standing aside for another reason, or cannot work
    # out a push of its own. What it was adding is not faded out toward the new line: it is dropped.
    other = 3 - side
    controller, settled = _single(model=_one_line(side, near=0.5, far=3.5), frames=SETTLED)
    assert settled == approx(_away(side) * _cap(), rel=1e-9)
    kwargs, model = {}, _one_line(other, near=0.5, far=3.5)
    if reason == "turn_signal":
      kwargs = {"blinker": True}
    elif reason == "lane_change":
      model = _one_line(other, near=0.5, far=3.5, lane_change=1)
    elif reason == "driver_steering":
      kwargs = {"steering": True}
    elif reason == "low_speed":
      kwargs = {"speed": 3.0}
    elif reason == "line_peeling_away":
      model = _one_line(other, near=0.5, far=3.5, near_at_4m=1.2)
    elif reason == "lane_too_narrow":
      model = _one_line(other, near=0.5, far=1.4)
    else:
      model.laneLines[3 - other].y = np.full_like(XS, np.nan)
    for _ in range(50):
      assert _update(controller, model, **kwargs) == 0.0
      assert not controller.active
    # on the same side the same reasons fade it out as usual
    controller, settled = _single(model=_one_line(side, near=0.5, far=3.5), frames=SETTLED)
    same = _one_line(side, near=0.5, far=3.5, lane_change=1 if reason == "lane_change" else 0)
    if reason in ("turn_signal", "lane_change", "driver_steering", "low_speed"):
      out = _update(controller, same, **kwargs)
      assert out == approx(settled * math.exp(-DT_CTRL / RELEASE_TAU), rel=1e-9)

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
    params = FakeParams(single_line=True)
    params.values[key] = value
    controller = LaneCenteringController(params)
    controller.get_params()
    assert getattr(controller, attribute) == default
    # and it steers exactly as it does on the defaults, in both modes
    for model in (_model(**OFF_CENTER), _model(model_y=0.4), _one_line(1, near=1.0), _one_line(2, near=1.0)):
      reference = LaneCenteringController(FakeParams(single_line=True))
      reference.get_params()
      for _ in range(50):
        out = _update(controller, model)
        assert math.isfinite(out) and out == _update(reference, model)
      controller.reset()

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
        if field != "path_std" or not controller.single_line:  # One-Line Mode does not read the path's uncertainty
          assert out == 0.0 and not controller.active

  @parameterized.expand(itertools.product(["nan", "inf", "-inf", "negative", "one_nan", "missing", "wrong_length", "empty"],
                                          [0.0, 1 / 300], [0.0, 0.5, 1.0]))
  def test_unusable_path_uncertainty_is_not_acted_on(self, kind, curvature, authority):
    # The path's uncertainty decides how much say the model keeps. One that cannot be read must not be taken for
    # "the model is unsure", which gives centering all of it: the frame is not acted on at all, on a straight and
    # in a curve, whatever the authority setting.
    def model(std=0.1):
      return _bent(_model(model_y=0.4, path_std=std), curvature)

    def broken():
      m = model()
      if kind in ("nan", "inf", "-inf"):
        m.position.yStd[:] = float(kind)
      elif kind == "negative":
        m.position.yStd[:] = -0.1
      elif kind == "one_nan":
        m.position.yStd[20] = np.nan
      elif kind == "missing":
        del m.position.yStd
      elif kind == "wrong_length":
        m.position.yStd = m.position.yStd[:-1]
      else:
        m.position.yStd = np.array([])
      return m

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
