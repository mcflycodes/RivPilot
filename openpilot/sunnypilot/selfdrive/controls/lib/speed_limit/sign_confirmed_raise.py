"""Sign-confirmed raise: an opt-in extension of the build-4 selection ceiling (Build 6).

With `SpeedLimitSignConfirmedRaise` on, an exact agreement between the qualified map limit and a valid
Rivian camera reading (the same value in the same units) makes min(limit + offset, vehicle ceiling) the
effective set speed, above or below the driver's selection. Below the selection that is the build-4 cap
already; above it is the raise this module adds. The camera is one input, never the only one: without a
qualified map limit from the map source nothing here changes the target, up or down.

Hold semantics (the coordinator's design, replacing both "hold forever" and "fresh camera every frame"):
the ACM camera repeats a reading for about 20 s after a sign and then lapses to "none" (value 0 on a
sound message) with no zone-end signal, so an agreement adopted at a sign HOLDS while all of these stay
true: the same qualified limit value from the map source, the same reliable map road identity, no camera
fault, no DIFFERENT valid camera reading, no driver action, and at most MAX_HOLD_DISTANCE driven since the
last agreement. A natural lapse to "none" does not cancel. The hold is cancelled at once, back to the
build-4 target, on: a camera fault (service dead, not alive, not valid, missing or stale message, the
observer's fault flag, a non-finite or out-of-range value), a different valid reading (higher or lower),
a map limit change, a map source change, a stale or invalid map (the data-loss hold keeps the limit-derived
target capped by the selection, never the raised cap), a road-identity change, the distance bound,
disengagement, Resume, any minus/decel button event (the event itself, so a press clamped at the cruise
minimum counts), a lowered selection, or the toggle going off.

Re-arming after a driver action, a road change or the distance bound needs distinguishable new camera
evidence: a valid reading DIFFERENT from the one present at the cancel, or a lapse to "none" of at least
NONE_REARM_SECONDS on a live, valid message followed by a valid reading. Invalid, faulted or dead camera
intervals never re-arm. An empty or unknown road identity gives no hold: on an unnamed road the agreement
must be continuous, a valid agreeing reading on every frame.

Road identity: this mapd exposes only the road name (liveMapDataSP.roadName, from the RoadName memory
param); no way id or ref is published, so the name is the identity.

The camera observer in openpilot/sunnypilot/selfdrive/car publishes carStateSP.rivianCameraLimit in m/s
converted from the cluster's unit; mapd publishes the map limit in m/s converted from the tagged unit.
Both are whole numbers converted exactly and carried as float32, which moves a road speed by under
1e-5 m/s. AGREEMENT_TOLERANCE is well under the closest whole-mph to whole-km/h pair (64 mph and
103 km/h, 5.5e-4 m/s apart), so a value read in one unit never agrees with a different number in the
other, and the same number in the same unit always agrees.

The setting off is exactly today's behaviour: this module then does nothing but read its own toggle.
"""
import math
import time

from openpilot.cereal import custom
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import message_is_live
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import ButtonType

PARAM = "SpeedLimitSignConfirmedRaise"
AGREEMENT_TOLERANCE = 1e-4  # m/s: exact agreement after both sides' whole-number-to-m/s conversion and float32 transport
DROPPING_INTENTS = ("engagementCeiling", "resumeCeiling")  # FreshLimit.driver_override classifications that end a hold
MINUS_BUTTON = int(ButtonType.decelCruise)  # any minus/decel event cancels, whether or not the selection could go lower
# Distance a sign-confirmed agreement may be held without a new agreement. Posted-limit signs on US roads repeat
# roughly every 1 to 5 mi (MUTCD 2B.13 asks for a sign after every interchange or major intersection and at
# intervals on long stretches; rural highways commonly space repeaters a few miles apart), and the ACM reports
# every sign it recognises. 8 km (about 5 mi) covers a missed repeater or two but not a limit change the camera
# never saw, which the map alone then caps as today. Driven distance, not time, so a stop does not spend it.
MAX_HOLD_DISTANCE = 8000.  # m
NONE_REARM_SECONDS = 2.0  # a lapse to "none" at least this long on a sound message counts as new evidence afterwards

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source
FAULT, NONE = "fault", "none"


def camera_state(sm, now: float):
  """The camera this frame: FAULT (service dead, not alive or valid, missing or stale message, observer fault,
  non-finite or out-of-range value), NONE (a sound message with no reading: the natural lapse), or the valid
  reading in m/s."""
  try:
    state = sm["carStateSP"]
    valid = bool(state.rivianCameraLimitValid)
    speed = float(state.rivianCameraLimit)
    fault = bool(getattr(state, "rivianCameraFault", False))
  except (KeyError, AttributeError, TypeError, ValueError):
    return FAULT
  if fault or not message_is_live(sm, "carStateSP", now) or not math.isfinite(speed) or speed < 0. or speed >= 255. / 3.6:
    return FAULT
  if not valid:
    return NONE if speed == 0. else FAULT
  return speed if speed > 0. else FAULT


def camera_reading(sm, now: float) -> float:
  """The valid camera reading in m/s, 0 for none or a fault."""
  state = camera_state(sm, now)
  return state if isinstance(state, float) else 0.


def agrees(camera: float, limit: float) -> bool:
  """Exact agreement: both present and the same value in the same units (see the module docstring)."""
  return (math.isfinite(camera) and math.isfinite(limit) and camera > 0. and limit > 0.
          and abs(camera - limit) <= AGREEMENT_TOLERANCE)


def road_identity(sm) -> str:
  """The map road identity, or "" when unknown (no hold then)."""
  try:
    return str(sm["liveMapDataSP"].roadName or "").strip()
  except (KeyError, AttributeError, TypeError):
    return ""


class SignConfirmedRaise:
  """Per-planner state of the opt-in raise. As a class attribute of the planner it hands each planner its own
  instance on first use (like FreshLimit); the shadow observer has none and keeps the build-4 contract."""

  def __init__(self):
    self.frame = -1
    self.enabled = False
    self.confirmed: tuple | None = None  # (map limit m/s, road identity) of the held agreement
    self.distance = 0.  # m driven since the last agreement
    self.inhibit: float | None = None  # after a driver action, road change or the distance bound: the reading then (0 for none)
    self.none_since: float | None = None  # start of the current lapse to "none" on a sound message
    self.road_prev: str | None = None
    self.selection_prev: float | None = None
    self.active = False  # an agreement is held this frame
    self.above_selection = False  # the target applied this frame exceeds the driver's selection
    self.event = ""  # what happened this frame, for logs and replays: confirm, hold, lapse, cancel:<why>, rearm

  def __set_name__(self, _owner, name):
    self.name = name

  def __get__(self, planner, _owner=None):
    if planner is None:
      return self
    return planner.__dict__.setdefault(self.name, SignConfirmedRaise())

  def read_params(self, params) -> None:
    self.frame += 1
    if self.frame % int(PARAMS_UPDATE_PERIOD / DT_MDL) == 0:
      self.enabled = bool(params.get_bool(PARAM))

  def _reset(self):
    self.confirmed = self.inhibit = self.none_since = self.road_prev = self.selection_prev = None
    self.distance = 0.
    self.active = self.above_selection = False

  def _cancel(self, why: str, camera, inhibit: bool) -> None:
    if self.confirmed is not None:
      self.event = "cancel:" + why
    self.confirmed = None
    self.distance = 0.
    if inhibit:
      self.inhibit = camera if isinstance(camera, float) else 0.
      self.none_since = None

  def update(self, sm, fresh, sla, engaged: bool, selection: float, now: float | None = None, v_ego: float = 0.) -> bool:
    """One planner frame after FreshLimit.update, driver_override and cruise_target: whether an agreement is held."""
    now = time.monotonic() if now is None else now
    self.event = ""
    if not self.enabled:
      self._reset()
      return False
    camera = camera_state(sm, now)
    if camera == NONE:
      self.none_since = now if self.none_since is None else self.none_since
    elif camera == FAULT:
      self.none_since = None  # a faulted or dead interval never counts toward re-arming
    if self.inhibit is not None and isinstance(camera, float):
      lapsed = self.none_since is not None and now - self.none_since >= NONE_REARM_SECONDS
      if (self.inhibit > 0. and not agrees(camera, self.inhibit)) or lapsed:
        self.inhibit = None  # distinguishable new evidence: a different reading, or a reading after a real lapse
        self.event = "rearm"
    if isinstance(camera, float):
      self.none_since = None
    road = road_identity(sm)
    road_changed = self.road_prev is not None and road != self.road_prev
    self.road_prev = road
    lowered = self.selection_prev is not None and selection < self.selection_prev - 1e-4
    self.selection_prev = selection
    minus = MINUS_BUTTON in getattr(fresh, "buttons", ())
    driver_action = lowered or minus or getattr(fresh, "intent", "none") in DROPPING_INTENTS
    qualified = (engaged and bool(sla.is_active) and not fresh.faulted and selection > 0.
                 and fresh.applied is not None and fresh.deadline is None and fresh.applied[0] == SpeedLimitSource.map
                 and fresh.last_target is not None)
    if driver_action:
      self._cancel("driver", camera, inhibit=True)
    if road_changed:
      self._cancel("road", camera, inhibit=True)
    if not qualified:
      self._cancel("map", camera, inhibit=False)
    else:
      key = (float(fresh.applied[1]), road)
      if self.confirmed is not None and self.confirmed != key:
        self._cancel("map", camera, inhibit=False)  # another limit value or road: the agreement does not carry over
      if self.confirmed is not None:
        self.distance += max(0., float(v_ego)) * DT_MDL
        if camera == FAULT:
          self._cancel("fault", camera, inhibit=False)
        elif not road:
          self._cancel("road", camera, inhibit=False)  # an unnamed road holds nothing: agreement must be continuous
        elif isinstance(camera, float) and not agrees(camera, key[0]):
          self._cancel("reading", camera, inhibit=False)
        elif self.distance > MAX_HOLD_DISTANCE and not (isinstance(camera, float) and agrees(camera, key[0])):
          self._cancel("distance", camera, inhibit=True)
      if isinstance(camera, float) and agrees(camera, key[0]) and self.inhibit is None:
        self.event = "confirm" if self.confirmed is None else "hold"
        self.confirmed, self.distance = key, 0.
      elif self.confirmed is not None:
        self.event = "lapse" if camera == NONE else "hold"
    self.active = self.confirmed is not None
    return self.active

  def apply(self, planner, sm, fresh, sla, engaged: bool, selection: float, target: float, now: float | None = None,
            v_ego: float = 0.) -> float:
    """The frame's cruise target with a held agreement applied: min(limit + offset, ceiling) from the frame's
    authorized target, never below the build-4 target. Any failure drops the agreement and keeps the target."""
    self.above_selection = False
    try:
      self.read_params(sla.params)
      if self.update(sm, fresh, sla, engaged, selection, now, v_ego) and fresh.last_target is not None:
        raised = max(target, float(fresh.last_target))
        self.above_selection = raised > selection + 1e-4
        return raised
    except Exception as error:
      from openpilot.sunnypilot.exception_guard import log_exception
      self._reset()
      self.event = "cancel:error"
      log_exception(planner, "Sign-confirmed raise failed closed", error)
    return target
