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
disengagement, a driver release of the stale SLA cap, Resume, any minus/decel button event (the event itself,
so a press clamped at the cruise minimum counts), a lowered selection, or the toggle going off. The distance is the measured speed
(carState.vEgo) times the monotonic time between updates, by magnitude; an unavailable or non-finite speed or
an unaccounted gap between updates (over MAX_UPDATE_GAP) drops the hold too, and neither acquires one: the
measured speed must come from a live, valid, fresh carState. A fault that came and went between two planner
frames is still seen, through the observer's fault generation (rivianCameraFaultCount) and producer session
(rivianCameraSession): a changed generation of the same session is a fault; while an agreement is held, a
changed session (a replacement observer, whose generation restarts) or missing producer identity drops it,
with the reading inhibited, and the identity's return re-establishes nothing. Nothing is acquired without
a producer identity continuous from the previous frame, and what the camera shows on a frame without
identity, or after an unaccounted gap, is inhibited like the reading at a driver action.

Re-arming after a driver action, a road change, the distance bound, a speed or gap drop, or a contained
failure (which keeps every inhibition and inhibits the reading present) needs distinguishable new camera
evidence, validated before it counts (a live, sound camera, the same producer session and generation, and
the elapsed time within the gap bound on every frame of a lapse and on the frame of a different reading):
a valid reading DIFFERENT from the one present at the cancel, or a lapse to "none" of at least
NONE_REARM_SECONDS on a live, valid message followed by a valid reading. Invalid, faulted or dead camera
intervals, a missing or changed producer identity and an excessive gap never re-arm and reset the lapse.
An empty or unknown road identity gives no hold: on an unnamed road the agreement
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
from openpilot.sunnypilot.exception_guard import log_exception
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import HOLD, message_is_live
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
# The hold distance is the measured vehicle speed (carState.vEgo) times the monotonic time between planner updates, by
# magnitude so reverse travel counts. A gap longer than this between updates is unaccounted travel: the hold is dropped.
MAX_UPDATE_GAP = 0.5  # s (the planner runs at 20 Hz)

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source
FAULT, NONE = "fault", "none"


def camera_state(sm, now: float):
  """The camera this frame: FAULT (service dead, not alive or valid, missing or stale message, observer fault,
  non-finite or out-of-range value), NONE (a sound message with no reading: the natural lapse), or the valid
  reading in m/s. A fault that came and went between two planner frames is in the producer's health
  (rivianCameraSession, rivianCameraFaultCount), which `SignConfirmedRaise.update` compares with the one it saw last."""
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


def camera_health(sm):
  """The observer's (producer session, fault generation), or None when the message carries no producer identity:
  no fields (a stand-in), unreadable values, or session 0 (a message written before the fields existed)."""
  try:
    state = sm["carStateSP"]
    session, generation = int(state.rivianCameraSession), int(state.rivianCameraFaultCount)
  except (KeyError, AttributeError, TypeError, ValueError):
    return None
  return (session, generation) if session > 0 else None


def measured_speed(sm, now: float) -> float:
  """The car's measured speed (carState.vEgo) in m/s from a carState that is alive, valid and fresh, or nan when the
  message is dead, invalid, stale or missing, or the value is not a finite number."""
  if not message_is_live(sm, "carState", now):
    return math.nan
  try:
    speed = float(sm["carState"].vEgo)
  except (KeyError, AttributeError, TypeError, ValueError):
    return math.nan
  return speed if math.isfinite(speed) else math.nan


def road_identity(sm) -> str:
  """The map road identity, or "" when unknown (no hold then)."""
  try:
    return str(sm["liveMapDataSP"].roadName or "").strip()
  except (KeyError, AttributeError, TypeError):
    return ""


def stored_setting(params) -> bool | None:
  """The stored setting: True, False, or None when it cannot be told. get_bool() is no use here: it compares the
  file's bytes with "1", so a file that cannot be opened, is empty or holds anything else reads as False, the same as
  an explicit off. get() without a default returns None for an empty, missing or unreadable value (it cannot tell
  those apart) and casts any other bytes but "1" to False, so an off is accepted only when the file's bytes are
  exactly "0". A missing key is therefore unknown too; the manager writes every key's default at start, so a running
  system has "0" or "1" stored."""
  value = params.get(PARAM)
  if value is True:
    return True
  if value is False:
    try:
      with open(params.get_param_path(PARAM), "rb") as stored:
        return False if stored.read() == b"0" else None
    except OSError:
      return None
  return None


class SignConfirmedRaise:
  """Per-planner state of the opt-in raise. As a class attribute of the planner it hands each planner its own
  instance on first use (like FreshLimit); the shadow observer has none and keeps the build-4 contract."""

  def __init__(self):
    self.frame = -1
    self.enabled = False
    self.setting_known = False  # the last read of the setting succeeded; until then nothing may exceed the selection
    self.confirmed: tuple | None = None  # (map limit m/s, road identity) of the held agreement
    self.distance = 0.  # m driven since the last agreement (measured speed times elapsed time, by magnitude)
    self.last_now: float | None = None  # monotonic time of the previous update, for the distance
    self.health: tuple | None = None  # the observer's (session, fault generation) at the previous update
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
      # A read that fails or tells nothing (stored_setting) leaves the setting unknown, which is neither on nor off:
      # no raise here, and the set-speed ceiling (set_speed_ceiling.py) keeps the target under the selection until a
      # read gives an explicit stored value.
      self.enabled = self.setting_known = False
      value = stored_setting(params)
      if value is not None:
        self.enabled, self.setting_known = value, True

  def _reset(self):
    self.confirmed = self.inhibit = self.none_since = self.road_prev = self.selection_prev = self.last_now = None
    self.health = None
    self.distance = 0.
    self.active = self.above_selection = False

  def _fail_closed(self, sm, now: float | None) -> None:
    """After an exception: drop the authorization, keep every inhibition (driver, road, distance) and inhibit the
    reading present now, if it can be read (else anything short of a real lapse stays inhibited)."""
    self.confirmed = None
    self.distance = 0.
    self.active = self.above_selection = False
    self.none_since = None
    self.last_now = None
    try:
      reading = camera_reading(sm, time.monotonic() if now is None else now)
    except Exception:
      log_exception(self, "Sign-confirmed raise camera inhibition read failed")
      reading = 0.
    self.inhibit = reading

  def _cancel(self, why: str, camera, inhibit: bool) -> None:
    if self.confirmed is not None:
      self.event = "cancel:" + why
    self.confirmed = None
    self.distance = 0.
    if inhibit:
      self.inhibit = camera if isinstance(camera, float) else 0.
      self.none_since = None

  def update(self, sm, fresh, sla, engaged: bool, selection: float, now: float | None = None) -> bool:
    """One planner frame after FreshLimit.update, driver_override and cruise_target: whether an agreement is held."""
    now = time.monotonic() if now is None else now
    self.event = ""
    if not self.enabled:
      self._reset()
      return False
    camera = camera_state(sm, now)
    health = camera_health(sm)
    if health is not None and self.health is not None and health != self.health:
      if health[0] == self.health[0] or self.confirmed is not None:
        # The same observer faulted since the previous update (it publishes faster than we read), or, while an
        # agreement is held, another observer took over: its generation says nothing about the one we were following.
        camera = FAULT
    continuous = health is not None and health == self.health  # the same producer, no fault since the previous frame
    self.health = health
    elapsed = 0. if self.last_now is None else now - self.last_now
    self.last_now = now
    speed = measured_speed(sm, now)
    speed_sound = math.isfinite(speed)
    elapsed_sound = 0. <= elapsed <= MAX_UPDATE_GAP
    # Evidence for re-arming is validated before it is counted: a lapse accumulates only over continuous frames with a
    # live, sound camera, the same producer session and generation, and the elapsed time within the gap bound every
    # frame; a different valid reading re-arms only on such a frame. A missing identity, a session or generation change,
    # a fault or an excessive gap resets the accumulated lapse and preserves the inhibition, held agreement or not.
    sound = camera != FAULT and continuous and elapsed_sound
    if not sound:
      self.none_since = None
      if self.inhibit is None and (health is None or not elapsed_sound):
        # What is present with no producer identity, or after travel the planner did not account for, cannot be told
        # from something stale: it is not evidence later either (a fault keeps its rule: a reading after it is fresh).
        self.inhibit = camera if isinstance(camera, float) else 0.
    elif camera == NONE:
      self.none_since = now if self.none_since is None else self.none_since
    if self.inhibit is not None and isinstance(camera, float) and sound:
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
    driver_action = (lowered or minus or getattr(fresh, "intent", "none") in DROPPING_INTENTS
                     or getattr(fresh, "hold_release_event", False))
    qualified = (engaged and bool(sla.is_active) and not fresh.faulted and selection > 0.
                 and fresh.applied is not None and fresh.deadline is None and fresh.applied[0] == SpeedLimitSource.map
                 and fresh.candidate == fresh.applied and fresh.candidate_since is not None
                 and fresh.observed_at is not None and fresh.observed_at - fresh.candidate_since >= HOLD
                 and fresh.last_target is not None and not getattr(fresh, "hold_released", False))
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
        self.distance += abs(speed) * max(0., elapsed) if speed_sound else 0.
        if camera == FAULT:
          self._cancel("fault", camera, inhibit=False)
        elif health is None:
          self._cancel("health", camera, inhibit=True)  # no producer identity: faults between frames would go unseen
        elif not speed_sound:
          self._cancel("speed", camera, inhibit=True)  # no live measured speed: the distance since the sign is unknown
        elif not elapsed_sound:
          self._cancel("gap", camera, inhibit=True)  # unaccounted travel between updates
        elif not road:
          self._cancel("road", camera, inhibit=False)  # an unnamed road holds nothing: agreement must be continuous
        elif isinstance(camera, float) and not agrees(camera, key[0]):
          self._cancel("reading", camera, inhibit=False)
        elif self.distance > MAX_HOLD_DISTANCE and not (isinstance(camera, float) and agrees(camera, key[0])):
          self._cancel("distance", camera, inhibit=True)
      if (isinstance(camera, float) and agrees(camera, key[0]) and self.inhibit is None
          and continuous and speed_sound and elapsed_sound):
        self.event = "confirm" if self.confirmed is None else "hold"
        self.confirmed, self.distance = key, 0.
      elif self.confirmed is not None:
        self.event = "lapse" if camera == NONE else "hold"
    self.active = self.confirmed is not None
    return self.active

  def apply(self, planner, sm, fresh, sla, engaged: bool, selection: float, target: float, now: float | None = None) -> float:
    """The frame's cruise target with a held agreement applied: min(limit + offset, ceiling) from the frame's
    authorized target, never below the build-4 target. Any failure drops the agreement, keeps every inhibition,
    inhibits the reading present and keeps the target."""
    self.above_selection = False
    try:
      self.read_params(sla.params)
      if self.update(sm, fresh, sla, engaged, selection, now) and fresh.last_target is not None:
        raised = max(target, float(fresh.last_target))
        self.above_selection = raised > selection + 1e-4
        return raised
    except Exception as error:
      self._fail_closed(sm, now)
      self.event = "cancel:error"
      log_exception(planner, "Sign-confirmed raise failed closed", error)
    return target
