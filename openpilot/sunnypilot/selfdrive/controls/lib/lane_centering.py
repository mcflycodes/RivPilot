"""
Lane centering: nudge the model's desired curvature so the car tracks the middle of the
painted lane instead of wherever the model's own path happens to fall.

Ported from AdventurePilot (Geomglot), which ported it from StarPilot (firestar5683/StarPilot, commits
9f1066ce8, 3aa1436ff, eac56eea2). The control law is AdventurePilot's: see ATTRIBUTION.md. Five things are
stricter here than there. The hold-off after the driver steers is armed on every frame, whatever else is
holding centering off, and lasts the whole of STEER_HOLD_OFF after the driver lets go. The curve cap bounds the
correction that is applied, not only the target it is heading for, and is lifted only while two trusted lines
measure the lane as straight. With One-Line Mode on and one line trusted, the applied correction is never more
than the mode asks for on that frame: never toward the line, never past what the far side leaves room for, and
nothing on a frame it asks for nothing, whatever was built up before. What the mode adds is never faded out: it
is gone on the first frame the mode is not acting, its line still trusted or not. And two-line centering taking
over from it keeps no more of it than two-line centering itself asks for on that frame, and none of it the
other way. Its seven own settings are steered with only as the one reading of the store held them that selected
lane centering: a setting that is missing, no finite number or out of its range selects nothing, and none of
them is read a second time on the way to the controller. And a frame whose path uncertainty is
not usable is not acted on, in either mode, rather than read as a model with no confidence.

The correction is a signed curvature added to the selected lateral command before the curvature limits, so
the jerk, lateral acceleration and curvature limits in controlsd, the car port's own limits and the panda
safety checks bound the sum exactly as they bound the model's command alone. It is symmetric: the same
error to the left or to the right gives the same correction with the opposite sign, and there is no fixed
trim.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
import time

import numpy as np

from openpilot.cereal import log
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.drive_helpers import smooth_value
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import HOLD_KEY, SELECTION_PATIENCE, Selection, centering_choice

LaneChangeState = log.LaneChangeState

MIN_V_EGO = 5.0                # m/s, below this the lane lines are not worth trusting
MIN_LANE_PROB = 0.6            # both lines must be at least this likely to be real
MAX_LANE_STD = 0.3             # m, and no more uncertain than this
MIN_LANE_WIDTH = 2.3           # m, rejects merges, splits and junk detections. Narrow country and town lanes
                               # measure 2.4-2.6 m with both lines sure, and none in the logs come in under 2.2
MAX_LANE_WIDTH = 4.8           # m
MAX_OFFSET = 0.3               # m, largest deliberate offset from center the driver can ask for
MIN_CENTER_TO_LINE = 1.1       # m, never aim closer than this to either line
MAX_RAW_CORRECTION = 0.004     # 1/m, before the gain
DEFAULT_OFFSET = 0.0           # m, default for the offset param: aim at the middle
DEFAULT_GAIN = 0.60            # fraction of the geometric demand actually applied, settled by road testing
MAX_GAIN = 1.0                 # hard ceiling on that fraction, so the nudge can never exceed MAX_RAW_CORRECTION
MAX_CENTER_ERROR_DEADBAND = 0.15  # m, ceiling on the deadband below
SMOOTH_TAU = 0.4               # s, how fast the correction is allowed to build
RELEASE_TAU = 0.2              # s, how fast it fades when we stop centering
CENTER_ERROR_DEADBAND = 0.02   # m, default for the deadband param: errors smaller produce nothing at all
LOOKAHEAD_MIN = 8.0            # m
LOOKAHEAD_MAX = 35.0           # m
STEER_HOLD_OFF = 1.0           # s, how long centering stays out of it after the driver lets go of the wheel. Bridges
                               # the brief gaps in the steering-pressed signal, so it does not switch on and off mid-move.
                               # Counted from the first frame without a press: all of it is spent with the wheel released

# How much authority a confident model keeps over a large, deliberate departure from lane center.
# 1.0 defers to it fully, 0.0 always centers. Driver adjustable.
DEFAULT_E2E_AUTHORITY = 1.0
E2E_MAX_PATH_STD = 0.35        # m, above this the model is not confident enough to be deferred to
E2E_BREAK_IN_START = 0.15      # m of error where the model starts getting its way
E2E_BREAK_IN_FULL = 0.50       # m of error where it gets all of it

# In a curve the model cuts the corner: replayed over every stored drive, 16 of the 18 biggest confident
# departures in curves were the car drifting to the inside of the bend, towards the edge line or the
# center line. So in a curve the model gets no authority, and the push is capped instead, so that a
# deliberate move in a bend is only ever resisted gently. The bend is measured as in Gerrylum's Lane Guard.
CURVE_MIN_CURVATURE = 1 / 1000.  # 1/m, a lane bending tighter than a 1000 m radius is a curve
CURVE_MEASURE_TIME = 2.5         # s of travel over which the bend of the lane is measured
CURVE_MAX_LAT_ACCEL = 0.4        # m/s^2, the most the centering may push in a curve, and wherever the bend of
                                 # the lane is not measured: One-Line Mode, and a correction being faded out

# Single-line mode: when only one line is trusted (a ramp with a faded edge line, a town street with a
# center line and a bare curb), keep the car from sitting too close to that line. It only ever pushes
# away from the trusted line, and anything the model is unsure of on the far side can only shrink the
# push. Sides are never assumed: whether the line is at the road edge or within the road comes from
# the model's road edge just beyond it, so it works the same whichever side of the road traffic drives.
# Distances are in the model's own units, where the car normally sits about 1.5 m from each line.
SINGLE_LINE_DEFAULT_DISTANCE = 1.5  # m, line to car center, the car's normal position in a lane
SINGLE_LINE_MIN_DISTANCE = 1.2      # m, range of the driver settings
SINGLE_LINE_MAX_DISTANCE = 1.8      # m
SINGLE_LINE_NEAR_X = 4.0            # m, where the trusted line is checked against the path a second time
SINGLE_LINE_PARALLEL_TOL = 0.3      # m, a line peeling away from the path (an exit gore) is not followed
EDGE_LINE_MAX_GAP = 2.5             # m, less road than this beyond the line makes it an edge line, not a lane line
MAX_ROAD_EDGE_STD = 1.0             # m, a road edge more uncertain than this is not used at all
SINGLE_LINE_MIN_WIDTH = 2.6         # m, stricter than MIN_LANE_WIDTH because this width leans on the untrusted line
FAR_EDGE_MIN_DISTANCE = 1.8         # m, car center to the far road edge after the push, about 0.8 m from the tire

# Every setting of its own this controller reads. All of them can only change while parked: on the device's screens
# and, through sunnylink/parked_only.py, remotely. Beside its switch it reads the record that the switch was turned
# on while parked, without which a stored on is no choice, whether it is held off, and what an earlier build's
# Blendful switch left in the store, if anything: lane centering is not selected while that says on (lane_correction.py).
PARAM_KEYS = ("LaneCenteringEnabled", "LaneCenteringOffset", "LaneCenteringE2EAuthority", "LaneCenteringGain",
              "LaneCenteringDeadband", "LaneCenteringSingleLine", "LaneCenteringSingleLineEdgeDist",
              "LaneCenteringSingleLineLaneDist")
# Its own settings: every one of those but the main switch. A screen and a remote write store each of them through
# lane_correction.store_value: parked asked last of all, and nothing counted as saved that was not read back.
TUNING_KEYS = tuple(key for key in PARAM_KEYS if key != "LaneCenteringEnabled")
# Each number among them: its default and the range it is held to
TUNING_RANGES = {
  "LaneCenteringOffset": (DEFAULT_OFFSET, -MAX_OFFSET, MAX_OFFSET),
  "LaneCenteringE2EAuthority": (DEFAULT_E2E_AUTHORITY, 0.0, 1.0),
  "LaneCenteringGain": (DEFAULT_GAIN, 0.0, MAX_GAIN),
  "LaneCenteringDeadband": (CENTER_ERROR_DEADBAND, 0.0, MAX_CENTER_ERROR_DEADBAND),
  "LaneCenteringSingleLineEdgeDist": (SINGLE_LINE_DEFAULT_DISTANCE, SINGLE_LINE_MIN_DISTANCE, SINGLE_LINE_MAX_DISTANCE),
  "LaneCenteringSingleLineLaneDist": (SINGLE_LINE_DEFAULT_DISTANCE, SINGLE_LINE_MIN_DISTANCE, SINGLE_LINE_MAX_DISTANCE),
}


def tuning_value(key: str, stored) -> float:
  """What lane centering uses for a tuning value as it is read from the store: held to its range, and one that is
  missing or not a finite number read as the default. Clipping passes a NaN straight through, and turns an
  infinity into the far end of the range. The controller and the screen that shows the setting both go by this,
  so the screen never shows a value other than the one in use."""
  default, low, high = TUNING_RANGES[key]
  try:
    value = float(stored)
  except (TypeError, ValueError, OverflowError):
    return default
  if not math.isfinite(value):
    return default
  return float(np.clip(value, low, high))


RANGE_SLACK = 1e-6  # how far past an end of its range a number may be and still be that end: a control that
                    # steps to 0.3 in hundredths stores 0.30000000000000004, which is no other value


def tuning_usable(key: str, value) -> bool:
  """Whether `value` is one that setting can be stored as and used as it is: exactly of the setting's own type
  and within its own range. For a switch among lane centering's own settings, a plain True or False. For a
  number, a float, as the store holds every one of them: never a bool, an int or text, and one that is finite
  and within the range tuning_value() holds it to (RANGE_SLACK allowed for at either end), so what is stored is
  what is used. Anything else is not, any other key included. What decides whether a stored or backed up
  configuration is whole goes by this (lane_correction.settle_at_start, sunnylink/parked_only.py)."""
  if key not in TUNING_KEYS:
    return False
  if key not in TUNING_RANGES:
    return type(value) is bool
  if type(value) is not float or not math.isfinite(value):
    return False
  _, low, high = TUNING_RANGES[key]
  return bool(low - RANGE_SLACK <= value <= high + RANGE_SLACK)


class LaneCenteringController:
  def __init__(self, params, available: bool = True, hold_at_start: bool = False, cycle_time: float | None = None):
    # Takes the caller's Params rather than making its own, so this module stays importable
    # off-device and the controller can be unit tested without the compiled params extension
    self.params = params
    # Where it is not available (a car it has not been validated on) the setting is never read as on
    self.available = available
    # On only when the settings select it: stored on as a parked choice, with nothing an earlier build's Blendful
    # switch left saying on and nothing holding it off.
    # See lane_correction.py. no_fade: not selected, and not plainly turned off either. Read as stored off, with no
    # such leftover, is the driver's plain choice of no correction, and what was being added is eased out. Any other
    # way of not being selected (a leftover that says on, a setting that cannot be read, a switch that is not
    # there at all) takes it away at once
    # The pair itself is read as the store held it at one moment, without ever waiting for the store: Selection.
    # cycle_time: the time of the control cycle in seconds, which the caller sets on every cycle from the one clock
    # it runs on (lane_correction.cycle_time: recorded time in a replay). Left None, the monotonic clock is read
    self.cycle_time = cycle_time
    self.enabled, self.no_fade = False, False
    # Its seven own settings. They are only ever the ones the pair that selects lane centering was read with, at
    # one moment, each a value of its own type within its own range (Selection.own): never one read on its own,
    # at another moment. Until a pair selects it they are the declared defaults, and once it is no longer
    # selected they stay what it last steered with, which only the easing out of a plain off still goes by
    self.offset = DEFAULT_OFFSET
    self.e2e_authority = DEFAULT_E2E_AUTHORITY
    self.gain = DEFAULT_GAIN
    self.deadband = CENTER_ERROR_DEADBAND
    self.single_line_enabled = False
    self.edge_line_distance = SINGLE_LINE_DEFAULT_DISTANCE
    self.lane_line_distance = SINGLE_LINE_DEFAULT_DISTANCE
    # A reading that finds the choice no longer whole ends it for this process (Selection.lost): the switch gone
    # or unreadable, the record gone, a setting of its own missing or not usable. What was being added is taken
    # out on that frame, nothing read later selects it again, and the store is asked, once, to hold lane centering
    # off until a start settles it (asked_to_hold): what is put back alone is no parked choice, for any process
    self.asked_to_hold = False
    self._selection = Selection(params, round(SELECTION_PATIENCE / DT_CTRL), self._now()) if available else None
    self._follow_selection()
    self.correction = 0.0
    self.curved = False  # both lines trusted and the lane bends tighter than CURVE_MIN_CURVATURE
    self.straight = False  # both lines trusted and the lane measured as not a curve: the only time the curve cap lifts
    # Released frames left before centering may act again after the driver steered. `hold_at_start` is for a
    # process that may be starting in the middle of a drive, as controlsd can when it is replaced: it does not know
    # when the driver last steered, so it begins with the whole wait, as if the driver had only just let go
    self.steer_hold_frames = round(STEER_HOLD_OFF / DT_CTRL) if hold_at_start else 0
    self.one_line_push = False  # the correction carried into the next frame was set by One-Line Mode
    # State of the last update, for tests and offline replay. Nothing here feeds back into the control path.
    self.active = False
    self.holding = False
    self.center_error = 0.0
    self.clipped = False
    self.single_line = False
    self.line_side = 0  # side of the car the One-Line Mode line is on, signed like the correction

  def _now(self) -> float:
    return time.monotonic() if self.cycle_time is None else self.cycle_time

  @staticmethod
  def _steered_with(own) -> dict | None:
    """Lane centering's seven own settings as the reading that selected it held them (Selection.own), by name,
    each number held to its range as tuning_value() holds it. None where that is not all seven, each a value of
    its own type within its own range (tuning_usable): lane centering is then not steered with at all. Nothing
    is put in a setting's place here: no default, and no end of a range for a value outside it."""
    try:
      if not isinstance(own, dict) or not all(key in own and tuning_usable(key, own[key]) is True for key in TUNING_KEYS):
        return None
      return {key: tuning_value(key, own[key]) if key in TUNING_RANGES else own[key] for key in TUNING_KEYS}
    except Exception:
      return None

  def _follow_selection(self) -> None:
    """What the pair read last selects, and with it the seven settings that pair was read with. Lane centering
    is on only with both: the settings it steers with are the ones that selected it, from the same moment, and a
    pair that says on without them selects nothing, and is no plain off either."""
    if self._selection is None:
      return
    if self._selection.lost and not self.asked_to_hold:
      # Handed to the store and not waited for: this is the steering loop. Once, whatever becomes of it: this
      # process selects nothing again either way, and a start that finds what was lost still lost stores it off
      self.asked_to_hold = True
      try:
        self.params.put_bool(HOLD_KEY, True)
      except Exception:
        pass
    selected, plainly_off = centering_choice(self._selection.pair)
    own = self._steered_with(self._selection.own) if selected else None
    self.enabled = selected and own is not None
    self.no_fade = not self.enabled and not plainly_off
    if own is not None:
      self.offset = own["LaneCenteringOffset"]
      self.e2e_authority = own["LaneCenteringE2EAuthority"]
      # Driver adjustable, and kept that way, for the same reason as the deadband below.
      self.gain = own["LaneCenteringGain"]
      # Driver adjustable, and kept that way: the tolerance that suits a road turns out to depend on
      # the road, and comparing values needs them changeable between legs of a single drive.
      self.deadband = own["LaneCenteringDeadband"]
      self.single_line_enabled = own["LaneCenteringSingleLine"]
      self.edge_line_distance = own["LaneCenteringSingleLineEdgeDist"]
      self.lane_line_distance = own["LaneCenteringSingleLineLaneDist"]

  def get_params(self) -> None:
    # On a car it is not offered on nothing here is used, so nothing is read. Everywhere else the pair and the
    # seven settings come from the one reading (Selection): the store is asked for none of them here
    if self._selection is None:
      return
    self._selection.ask(self._now())
    self._follow_selection()

  def reset(self) -> None:
    self.steer_hold_frames = 0
    self._drop()

  def _drop(self) -> None:
    """Drop the correction in one frame. The driver-steering hold-off is left running."""
    self.correction = 0.0
    self.one_line_push = False
    self._clear_telemetry()

  def _clear_telemetry(self) -> None:
    self.active = False
    self.holding = False
    self.center_error = 0.0
    self.clipped = False
    self.single_line = False
    self.line_side = 0

  @staticmethod
  def _curve_cap(v_ego: float) -> float:
    """The largest correction CURVE_MAX_LAT_ACCEL allows at this speed, in 1/m. Below MIN_V_EGO, where the
    correction is only ever being faded out, it is taken at MIN_V_EGO, which is looser than MAX_RAW_CORRECTION."""
    return CURVE_MAX_LAT_ACCEL / max(v_ego, MIN_V_EGO) ** 2

  def _smooth(self, target: float, tau: float, cap: float | None, away: float = 0.0, handed_over: bool = False) -> float:
    """Move the applied correction toward target. With a cap, what is carried over from the last frame is brought
    inside it first, so the result is inside it too: the cap holds on the correction itself from the first frame
    of a curve or of a fade, however large a correction was built up before. With `away`, the direction away from
    the one line One-Line Mode trusts, the target is what the mode permits on this frame, and what is carried over
    is brought inside it first: nothing toward the line, and no more away from it than the target. Smoothing then
    only slows the correction building up. It never holds on to a push the far side no longer leaves room for, or
    one the mode has stopped asking for. `handed_over` is the first frame of two-line centering after One-Line
    Mode, and what is carried over is brought inside the target in the same way: One-Line Mode's push was allowed
    by what it knew of one line, and two trusted lines now say what is wanted, so no more of it is kept than that,
    and none of it against that. A step any of this makes goes into the command before the curvature limits, like
    the rest of the correction, so the jerk limit still shapes it."""
    carried = self.correction if math.isfinite(self.correction) else 0.0
    if away:
      target = away * max(0.0, away * target)
    if away or handed_over:
      carried = float(np.clip(carried, min(0.0, target), max(0.0, target)))
    if cap is not None:
      target = float(np.clip(target, -cap, cap))
      carried = float(np.clip(carried, -cap, cap))
    correction = float(smooth_value(target, carried, tau, dt=DT_CTRL))
    if cap is not None:
      correction = float(np.clip(correction, -cap, cap))  # the blend of two capped values can round a hair outside
    if away and correction * away < 0.0:
      correction = 0.0
    # Never hand a NaN or an infinity to the steering command, whatever got into the state
    self.correction = correction if math.isfinite(correction) else 0.0
    return self.correction

  def _release(self, v_ego: float, away: float = 0.0) -> float:
    """Fade whatever correction is applied back to zero instead of dropping it in one frame. The bend of the lane
    is not measured on the way out, so the fade is held to the curve cap. One-Line Mode is the exception, and has
    no fade. It permits nothing on a frame it is not acting, so with `away`, its line the only one trusted, what
    is applied is dropped whoever built it. And what the mode itself built is dropped when its line is lost as
    well: with that line gone, nothing is known of the room the push was allowed for."""
    if away or self.one_line_push:
      self.correction = 0.0
      self.one_line_push = False
      return 0.0
    return self._smooth(0.0, RELEASE_TAU, self._curve_cap(v_ego))

  def _one_line_away(self, model_v2) -> float:
    """With One-Line Mode on and exactly one of the two lane lines trusted: the direction away from that line,
    signed like the correction, +1 when the line is on the car's left. 0 in every other case."""
    if not self.single_line_enabled:
      return 0.0
    try:
      probs = np.asarray(model_v2.laneLineProbs, dtype=float)
      stds = np.asarray(model_v2.laneLineStds, dtype=float)
      if probs.size < 3 or stds.size < 3:
        return 0.0
      left, right = (self._trusted(probs[i], stds[i]) for i in (1, 2))
    except (AttributeError, IndexError, TypeError, ValueError):
      return 0.0
    if left == right:
      return 0.0
    return 1.0 if left else -1.0

  def update(self, desired_curvature: float, model_v2, v_ego: float, blinker_on: bool,
             lat_active: bool, model_valid: bool, steering_pressed: bool = False) -> float:
    # Stay out of the way of the driver steering: wherever they are putting the car is where it goes.
    # On a road test it pushed back at its full bend limit for 4 s while the driver held the car over.
    # The hold-off is armed and counted down here, on every frame and before anything below can return, so it
    # always runs for STEER_HOLD_OFF from the moment the driver lets go. A press that falls inside a turn signal,
    # a lane change, a slow stretch, a bad model frame or a lateral disengage is not forgotten when that ends.
    # A pressed frame arms it and spends none of it: every one of the STEER_HOLD_OFF / DT_CTRL frames is a frame
    # with the wheel released, and centering may act again on the frame after the last of them.
    # A pair of settings the store was too busy to give at the last refresh is asked for again, without waiting
    if self._selection is not None and self._selection.owed:
      self._selection.frame(self._now())
      self._follow_selection()

    steer_hold = True
    if steering_pressed:
      self.steer_hold_frames = round(STEER_HOLD_OFF / DT_CTRL)
    elif self.steer_hold_frames > 0:
      self.steer_hold_frames -= 1
    else:
      steer_hold = False

    # Nothing is being applied when lateral is off or the model is bad, so there is nothing to fade.
    # A command that is not a finite number is passed on as it came, with nothing of ours in it
    if not lat_active or not model_valid or not math.isfinite(v_ego) or not math.isfinite(desired_curvature):
      self._drop()
      return desired_curvature

    # Not selected, and not plainly turned off: an earlier build's leftover says on, or a setting cannot be read.
    # Nothing of ours stays in the command on such a frame. It is not eased out, as it is for the reasons below. The wait
    # after the driver steers was counted above and runs on
    if not self.enabled and self.no_fade:
      self._drop()
      return desired_curvature

    self._clear_telemetry()

    # One-Line Mode only ever pushes away from the line it trusts, and only as far as the far side leaves room.
    # That has to hold for what is applied, not only for what it asks for: a push built up against the other line,
    # by two-line centering, or before the far side closed in would otherwise be carried on while it smooths away.
    # It is checked on every frame the model is read, and a frame the mode is not acting on permits nothing
    away = self._one_line_away(model_v2)

    if not self.enabled or v_ego < MIN_V_EGO:
      return desired_curvature + self._release(v_ego, away)

    # Stay out of the way of a lane change, and of the driver signaling one
    if blinker_on or model_v2.meta.laneChangeState != LaneChangeState.off:
      return desired_curvature + self._release(v_ego, away)

    if steer_hold:
      return desired_curvature + self._release(v_ego, away)

    valid, raw_correction = self._raw_correction(model_v2, v_ego)
    target = float(np.clip(raw_correction, -MAX_RAW_CORRECTION, MAX_RAW_CORRECTION)) * self.gain
    if not valid or not math.isfinite(target):
      self._clear_telemetry()
      return desired_curvature + self._release(v_ego, away)

    self.active = True
    self.clipped = abs(raw_correction) >= MAX_RAW_CORRECTION
    # The curve cap is lifted only while two trusted lines measure the lane as straight. One-Line Mode has one
    # line to go on and does not measure the bend, so it is always held to the cap
    cap = None if self.straight else self._curve_cap(v_ego)
    if cap is not None:
      self.clipped = self.clipped or abs(target) > cap
    # Two-line centering taking over from One-Line Mode: what One-Line Mode was adding is held to what two-line
    # centering asks for on this frame. From the next frame on the correction is two-line centering's own
    handed_over = self.one_line_push and not self.single_line
    self.one_line_push = self.single_line
    return desired_curvature + self._smooth(target, SMOOTH_TAU, cap, away, handed_over)

  @staticmethod
  def _valid_path(x, y) -> bool:
    return bool(x.size >= 2 and x.size == y.size and np.isfinite(x).all() and np.isfinite(y).all() and np.all(np.diff(x) > 0))

  @staticmethod
  def _covers(x, distance: float) -> bool:
    return bool(x[0] <= distance <= x[-1])

  def _raw_correction(self, model_v2, v_ego: float) -> tuple[bool, float]:
    """The curvature that would close the gap to lane center over the lookahead distance."""
    self.curved = False
    self.straight = False
    try:
      lane_lines = model_v2.laneLines
      probs = np.asarray(model_v2.laneLineProbs, dtype=float)
      stds = np.asarray(model_v2.laneLineStds, dtype=float)
      if len(lane_lines) < 3 or probs.size < 3 or stds.size < 3:
        return False, 0.0
      trusted = [self._trusted(probs[i], stds[i]) for i in (1, 2)]
      if not any(trusted):
        return False, 0.0
      if not all(trusted) and not self.single_line_enabled:
        return False, 0.0

      # The model's path and how sure it is of it, checked whole before either mode reads a value from them. An
      # uncertainty that is missing, the wrong length, not a finite number or negative at any point says nothing
      # either way, so the frame is not acted on: reading it as a model with no confidence would hand two-line
      # centering its full authority on the strength of a broken value, and One-Line Mode never looked at it
      pos_x = np.asarray(model_v2.position.x, dtype=float)
      pos_y = np.asarray(model_v2.position.y, dtype=float)
      pos_y_std = np.asarray(model_v2.position.yStd, dtype=float)
      if not (self._valid_path(pos_x, pos_y) and self._valid_path(pos_x, pos_y_std) and np.all(pos_y_std >= 0.0)):
        return False, 0.0

      if not all(trusted):
        return self._single_line_correction(model_v2, v_ego, 1 if trusted[0] else 2)

      left_x = np.asarray(lane_lines[1].x, dtype=float)
      left_y = np.asarray(lane_lines[1].y, dtype=float)
      right_x = np.asarray(lane_lines[2].x, dtype=float)
      right_y = np.asarray(lane_lines[2].y, dtype=float)
      if not (self._valid_path(left_x, left_y) and self._valid_path(right_x, right_y)):
        return False, 0.0

      lookahead = float(np.clip(v_ego, LOOKAHEAD_MIN, LOOKAHEAD_MAX))
      if not all(self._covers(x, lookahead) for x in (left_x, right_x, pos_x)):
        return False, 0.0
      path_std = float(np.interp(lookahead, pos_x, pos_y_std))

      left = float(np.interp(lookahead, left_x, left_y))
      right = float(np.interp(lookahead, right_x, right_y))
      width = right - left
      if not MIN_LANE_WIDTH <= width <= MAX_LANE_WIDTH:
        return False, 0.0
      bend = self._lane_curvature(left_x, left_y, right_x, right_y, v_ego)
      self.curved = abs(bend) > CURVE_MIN_CURVATURE
      # Straight is a measurement, not the absence of one: both lines have to reach across the stretch the bend
      # is measured over, and the fit has to come out a number. Anything else is held to the curve cap
      stretch = self._curve_stretch(v_ego)
      self.straight = bool(not self.curved and math.isfinite(bend) and
                           all(self._covers(x, d) for x in (left_x, right_x) for d in stretch))

      # Never let the requested offset aim us closer to a line than MIN_CENTER_TO_LINE
      max_safe_offset = min(MAX_OFFSET, max(0.0, width * 0.5 - MIN_CENTER_TO_LINE))
      target_y = 0.5 * (left + right) + float(np.clip(self.offset, -max_safe_offset, max_safe_offset))
      error = target_y - float(np.interp(lookahead, pos_x, pos_y))

      error_abs = abs(error)
      # Recorded before the deadband is taken out: how far off the aim point the car actually is,
      # rather than how much of that is being acted on
      self.center_error = error

      if error_abs <= self.deadband:
        self.holding = True
        return True, 0.0
      error = math.copysign(error_abs - self.deadband, error)

      # A confident model that is deliberately well off center is probably avoiding something,
      # so give it its way in proportion to how far off center it has chosen to be. Not in a curve,
      # where being well off center is the model cutting the corner.
      if not self.curved and path_std <= E2E_MAX_PATH_STD:
        break_in = np.clip((error_abs - E2E_BREAK_IN_START) / (E2E_BREAK_IN_FULL - E2E_BREAK_IN_START), 0.0, 1.0)
        error *= 1.0 - self.e2e_authority * float(break_in)

      correction = 2.0 * error / lookahead ** 2
      if not math.isfinite(correction):
        return False, 0.0
      return True, float(correction)
    except (AttributeError, IndexError, TypeError, ValueError):
      return False, 0.0

  @staticmethod
  def _curve_stretch(v_ego: float) -> tuple[float, float]:
    """The stretch of road ahead, in m, over which the bend of the lane is measured."""
    return 5.0, max(30.0, CURVE_MEASURE_TIME * v_ego)

  @classmethod
  def _lane_curvature(cls, left_x, left_y, right_x, right_y, v_ego: float) -> float:
    """How tightly the middle of the lane bends over the next CURVE_MEASURE_TIME, in 1/m. nan when the fit fails."""
    xs = np.linspace(*cls._curve_stretch(v_ego), 10)
    middle = 0.5 * (np.interp(xs, left_x, left_y) + np.interp(xs, right_x, right_y))
    curvature = 2.0 * float(np.polyfit(xs, middle, 2)[0])
    return curvature if math.isfinite(curvature) else math.nan

  @staticmethod
  def _trusted(prob: float, std: float) -> bool:
    return bool(math.isfinite(prob) and math.isfinite(std) and MIN_LANE_PROB <= prob <= 1.0 and 0.0 <= std <= MAX_LANE_STD)

  def _line_at(self, line, distance: float) -> float:
    """Lateral position of a model line at a distance ahead, nan when the model has none there."""
    x = np.asarray(line.x, dtype=float)
    y = np.asarray(line.y, dtype=float)
    if not self._valid_path(x, y) or not self._covers(x, distance):
      return math.nan
    return float(np.interp(distance, x, y))

  def _road_edge_at(self, model_v2, index: int, distance: float) -> float:
    """Lateral position of a road edge, nan when the model is not sure enough of it to be used."""
    try:
      std = float(model_v2.roadEdgeStds[index])
      edge = model_v2.roadEdges[index]
    except (AttributeError, IndexError, TypeError, ValueError):
      return math.nan
    if not math.isfinite(std) or not 0.0 <= std <= MAX_ROAD_EDGE_STD:
      return math.nan
    return self._line_at(edge, distance)

  def _single_line_correction(self, model_v2, v_ego: float, line: int) -> tuple[bool, float]:
    """Push away from the one trusted line when the model's path sits closer to it than the set distance.

    Never pushes towards the trusted line, never past the middle of the lane as estimated from the
    untrusted far line, never closer than FAR_EDGE_MIN_DISTANCE to a far road edge the model is sure
    of, and not at all when nothing is known about the far side. The driver's offset and the model
    authority setting do not apply: both are defined against a lane middle this mode does not know.
    """
    # +1 when the trusted line is on the car's left (line 1), so a push away from it is to the right
    away = 1.0 if line == 1 else -1.0
    lane_lines = model_v2.laneLines
    pos = model_v2.position
    lookahead = float(np.clip(v_ego, LOOKAHEAD_MIN, LOOKAHEAD_MAX))

    path = self._line_at(pos, lookahead)
    path_near = self._line_at(pos, SINGLE_LINE_NEAR_X)
    dist = away * (path - self._line_at(lane_lines[line], lookahead))
    dist_near = away * (path_near - self._line_at(lane_lines[line], SINGLE_LINE_NEAR_X))
    if not (math.isfinite(dist) and math.isfinite(dist_near)) or dist <= 0.0:
      return False, 0.0
    # A line running away from the path, like the edge line at an exit, is not one to keep clear of
    if abs(dist - dist_near) > SINGLE_LINE_PARALLEL_TOL:
      return False, 0.0

    # Edge line or lane line, from how much road the model sees just beyond it
    same_edge = self._road_edge_at(model_v2, 0 if line == 1 else 1, lookahead)
    if math.isfinite(same_edge):
      gap = -away * (same_edge - (path - away * dist))
      min_dist = self.edge_line_distance if gap < EDGE_LINE_MAX_GAP else self.lane_line_distance
    else:
      min_dist = min(self.edge_line_distance, self.lane_line_distance)
    push = max(0.0, min_dist - dist)

    # What is known about the far side may only shrink the push
    far_line = away * (self._line_at(lane_lines[3 - line], lookahead) - path)
    far_edge = away * (self._road_edge_at(model_v2, 1 if line == 1 else 0, lookahead) - path)
    if not math.isfinite(far_line) and not math.isfinite(far_edge):
      return False, 0.0
    if math.isfinite(far_line):
      width = dist + far_line
      if width < SINGLE_LINE_MIN_WIDTH:
        return False, 0.0
      push = min(push, max(0.0, min(min_dist, 0.5 * width) - dist))
    if math.isfinite(far_edge):
      push = min(push, max(0.0, far_edge - FAR_EDGE_MIN_DISTANCE))

    self.single_line = True
    self.line_side = -int(away)
    self.center_error = away * push
    if push <= self.deadband:
      self.holding = True
      return True, 0.0
    correction = 2.0 * away * (push - self.deadband) / lookahead ** 2
    if not math.isfinite(correction):
      return False, 0.0
    return True, float(correction)
