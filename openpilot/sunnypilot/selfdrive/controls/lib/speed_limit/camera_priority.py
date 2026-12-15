"""Camera priority: on the supported Rivian in Assist mode a live camera sign reading outranks the map limit.

The resolver asks this arbiter, once per planner frame, whether the truck's camera reading (carStateSP.rivianCameraLimit,
published by the read-only Rivian sign observer) or the map solution is the limit. It only
chooses a source: the choice then goes through FreshLimit's two-second qualification, grace and retention like any other
limit, and the target stays min(selection, limit + offset, vehicle ceiling). Lead, curve and stop constraints and the
driver's accelerator are untouched.

Rules, in order. Whenever the camera is not offered the answer is the map solution (or none), exactly as before:

1. No sound reading (the natural lapse to "none" about 20 s after a sign, a fault, a stale or missing message, a fault
   between frames, no producer identity, or an unaccounted gap between updates): map. Nothing is held here after a
   reading ends; with no map either, FreshLimit's retention keeps the last applied target, as it does after map loss.
2. Implausible reading (above the maximum for its own unit system, or below MIN_PLAUSIBLE): rejected, never clamped.
   Map.
3. The reading equals the map limit: the map stays the source, so everything built on a qualified map limit
   (sign-confirmed raise included) behaves as before.
4. Lower map limit that the reading cannot contradict: map.
   a. Ahead: the map solution is the resolver's anticipation of a lower limit ahead. A sign read now is about the zone
      the car is still in, not the one it is about to enter, so braking for a mapped drop starts as it always has.
   b. Fresher: the map changed (another solution value, another current limit as the car enters a zone, or another
      road name) after this reading began and is now below it. The camera repeats a reading for about 20 s and can
      carry it past a sign it missed; a reading that predates the map's change is not evidence against it.
      A reading does not become newer by being interrupted: the same value coming back after a camera fault, a
      producer change, an unaccounted gap or a lapse shorter than NONE_REARM_SECONDS keeps the time it first appeared,
      and a reading first seen after a fault counts from the last sound message before the fault.
   Camera priority returns with the next distinct reading.
5. Large drop: a reading LARGE_DROP (15 mph) or more below the limit in force is held back (school-zone "when
   flashing", ramp advisory, truck and work-zone plates read as plain limits) until a
   second, separate reading of the same value arrives within CONFIRM_DISTANCE. The limit in force is the one Assist
   has qualified and applied or retained (FreshLimit, passed in by the planner); a reading that was only offered and
   never qualified is not a step. The rule is evaluated on every frame of a reading, not once at its start. Separate means the first reading ended
   on a sound message (a lapse to "none" or another value, not a fault) at least HOLD seconds earlier. Held back means
   not applied: no deceleration is commanded on the first reading, and the confirmed one uses the ordinary
   limit-change deceleration.
6. Flicker: a reading that ended in under HOLD seconds marks the camera unsteady; the next reading must then stay
   sound and unchanged for REQUALIFY seconds before it is offered, so a flickering camera cannot keep interrupting a
   live map limit.
7. Otherwise the camera reading is the limit, higher or lower than the map.

Any exception in here is contained by the resolver, which resets the arbiter and uses the map.
"""
import math

from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import HOLD
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import (AGREEMENT_TOLERANCE, FAULT, NONE, MAX_HOLD_DISTANCE,
                                                                                            MAX_UPDATE_GAP, NONE_REARM_SECONDS, camera_health,
                                                                                            camera_state)

# Maximum: the highest limit worth believing. A reading above it is a misread (a 35 read as 85) and is rejected.
# The reading arrives in m/s, converted by the observer from the instrument cluster's own unit, and the comparison is
# made in m/s against the maximum for that unit system: 75 mph for a mph plate, 130 km/h for a km/h plate. The unit is
# taken from the value itself (a whole multiple of 5 km/h is a km/h plate; anything else gets the lower mph maximum),
# never from the display-unit preference. No message says which region the car is in
# (the offline-map download selection says where the maps are, not where the car is), so regions that post more than
# these maxima get no exception: there a higher sign is not used and the map limit stays.
DEFAULT_MAX_MPH = 75.
DEFAULT_MAX_KPH = 130.
UNIT_TOLERANCE = 0.02  # m/s a reading may be from a whole multiple of 5 in a unit to count as a plate in that unit
MIN_PLAUSIBLE = 5.5  # m/s (about 12 mph, 20 km/h): below every posted road limit the camera has reported

LARGE_DROP = 15. * CV.MPH_TO_MS  # a drop of this much or more below the limit in force needs a second reading
CONFIRM_DISTANCE = 3000.  # m after a held-back reading ends within which a separate reading of the same value confirms it
REFERENCE_DISTANCE = MAX_HOLD_DISTANCE  # m the last limit in force stays the large-drop reference once nothing is live
REQUALIFY = 2. * HOLD  # s an unsteady camera's next reading must stay sound and unchanged before it is offered

MAP, CAMERA = "map", "camera"


def plausible_max(reading: float) -> float:
  """The maximum in m/s for this reading's own unit system (see DEFAULT_MAX_MPH above)."""
  def off_plate(unit: float) -> float:
    value = reading / unit
    return abs(value - 5. * round(value / 5.)) * unit
  if off_plate(CV.KPH_TO_MS) <= UNIT_TOLERANCE:  # no multiple of 5 km/h up to 180 is within the tolerance of one of 5 mph
    return DEFAULT_MAX_KPH * CV.KPH_TO_MS
  return DEFAULT_MAX_MPH * CV.MPH_TO_MS


def same(a: float, b: float) -> bool:
  return abs(a - b) <= AGREEMENT_TOLERANCE


class CameraPriority:
  def __init__(self):
    self.reset()

  def reset(self) -> None:
    self.last_now: float | None = None
    self.health: tuple | None = None
    self.run_value = 0.  # the current reading's value: sound, unchanged and continuous since run_since
    self.run_since: float | None = None
    self.evidence_since = -math.inf  # when this reading's evidence began: run_since, or earlier for an interrupted reading
    self.carried: tuple | None = None  # (value, evidence_since) of the reading that ended last, until the camera lets go of it
    self.unknown_age = False  # a fault since the last sound message: the next reading may be older than it looks
    self.last_sound: float | None = None  # monotonic time of the last sound camera message (a reading or "none")
    self.none_since: float | None = None  # start of the current unbroken sound "none"
    self.ended_sound = True  # the last reading ended on a sound message (a lapse or another value), not a fault
    self.run_confirmed = False  # this reading was confirmed (a second separate reading, or the map agreed with it)
    self.unsteady = False  # a reading ended before HOLD: the next must last REQUALIFY
    self.pending: tuple | None = None  # (value, metres driven since it ended, when it ended) of the last held-back large drop
    self.pending_live = False  # the held-back reading is still showing
    self.map_identity: tuple | None = None  # (solution, current limit, road name) of the last map solution
    self.map_changed_at: float | None = None  # monotonic time that identity last changed
    self.reference = 0.  # without an applied limit (not engaged): the last answer that stood for HOLD, as a stand-in
    self.reference_distance = 0.  # m driven since that answer was last given
    self.offer: tuple | None = None  # (value, since) of the answer being given without a break
    self.camera_fault = False  # the camera's state this frame was a fault (a lapse to "none" is not)
    self.reason = "none"  # why this frame's answer, for logs, replays and tests

  def _end_run(self, now: float, sound: bool) -> None:
    if self.run_since is not None:
      if now - self.run_since < HOLD:
        self.unsteady = True
      if self.pending_live:
        # Only a reading that ended on a sound message can be confirmed later: after a fault the same latched
        # reading may simply come back.
        self.pending = (self.run_value, 0., now) if sound else None
      self.carried = (self.run_value, self.evidence_since)
      self.ended_sound = sound
    self.run_since, self.run_value, self.run_confirmed, self.pending_live = None, 0., False, False

  def _start_run(self, camera: float, now: float) -> None:
    if self.carried is not None and same(camera, self.carried[0]):
      self.evidence_since = self.carried[1]  # the same reading back after an interruption: no newer than it was
    elif self.unknown_age:
      self.evidence_since = self.last_sound if self.last_sound is not None else -math.inf
    else:
      self.evidence_since = now
    self.carried, self.unknown_age = None, False
    self.run_value, self.run_since = camera, now

  def _large_drop(self, camera: float, reference: float) -> bool:
    return reference > 0. and reference - camera >= LARGE_DROP - AGREEMENT_TOLERANCE

  def update(self, sm, map_limit: float, road: str, v_ego: float, now: float, map_current: float = 0., map_distance: float = 0.,
             applied: float = 0.) -> tuple[str, float]:
    """(MAP, map_limit) or (CAMERA, reading) for this frame. map_limit is the resolver's map solution, map_current the
    map's limit where the car is, map_distance the distance to an anticipated lower limit (0 when not anticipating),
    applied the limit Assist has qualified and applied or retained (0 when none, as when not engaged)."""
    elapsed = 0. if self.last_now is None else now - self.last_now
    self.last_now = now
    gap = not 0. <= elapsed <= MAX_UPDATE_GAP
    moved = abs(v_ego) * elapsed if math.isfinite(v_ego) and not gap else math.inf

    # The map's own history: when its solution last became a different limit or road.
    if map_limit > 0.:
      identity = (map_limit, map_current, road)
      if (self.map_identity is None or not same(identity[0], self.map_identity[0]) or not same(identity[1], self.map_identity[1])
          or identity[2] != self.map_identity[2]):
        self.map_changed_at = now
      self.map_identity = identity

    camera = camera_state(sm, now)
    health = camera_health(sm)
    if health is None or (self.health is not None and health != self.health) or gap:
      # No producer identity, a fault or a replacement observer since the previous frame, or travel nobody accounted for.
      camera = FAULT if camera != NONE or gap else NONE
    self.health = health
    self.camera_fault = camera == FAULT

    if self.pending is not None and not self.pending_live:
      self.pending = (self.pending[0], self.pending[1] + moved, self.pending[2])
      if not self.pending[1] <= CONFIRM_DISTANCE:
        self.pending = None
    self.reference_distance += moved
    if not self.reference_distance <= REFERENCE_DISTANCE:
      self.reference = 0.

    in_force = applied if math.isfinite(applied) and applied > 0. else self.reference if self.reference > 0. else map_limit
    choice = self._choose(camera, map_limit, now, map_distance > 0., in_force)
    if camera != FAULT:
      self.last_sound = now
    # The stand-in for the applied limit while Assist has none: an answer counts once it has stood for HOLD, as
    # qualification would require.
    if choice[1] > 0.:
      if self.offer is None or not same(choice[1], self.offer[0]):
        self.offer = (choice[1], now)
      if now - self.offer[1] >= HOLD:
        self.reference, self.reference_distance = choice[1], 0.
    else:
      self.offer = None
    return choice

  def _choose(self, camera, map_limit: float, now: float, anticipating: bool = False, in_force: float = 0.) -> tuple[str, float]:
    if not isinstance(camera, float):
      self._end_run(now, camera == NONE)
      if camera == NONE:
        self.none_since = now if self.none_since is None else self.none_since
        if now - self.none_since >= NONE_REARM_SECONDS:
          self.carried, self.unknown_age = None, False  # the camera let go: the next reading is a new sign
      else:
        self.none_since, self.unknown_age = None, True
      self.reason = "fault" if camera == FAULT else "none"
      return MAP, map_limit
    self.none_since = None
    if self.run_since is not None and not same(camera, self.run_value):
      self._end_run(now, True)
      self.carried = None  # another value on a sound message is a new sign
    if self.run_since is None:
      self._start_run(camera, now)
    steady_for = now - self.run_since
    if self.unsteady and steady_for >= REQUALIFY:
      self.unsteady = False

    if camera > plausible_max(camera) + AGREEMENT_TOLERANCE or camera < MIN_PLAUSIBLE:
      self.reason = "implausible"
      return MAP, map_limit
    if map_limit > 0. and same(camera, map_limit):
      self.run_confirmed = True  # corroborated: a later map loss does not make this same reading a large drop
      self.reason = "agree"
      return MAP, map_limit
    if map_limit > 0. and map_limit < camera:
      if anticipating:
        self.reason = "map-ahead"
        return MAP, map_limit
      if self.map_changed_at is not None and self.map_changed_at > self.evidence_since:
        self.reason = "map-newer"
        return MAP, map_limit
    # Evaluated on every frame against the limit in force now: only a confirmation is remembered for the reading.
    if not self.run_confirmed and self._large_drop(camera, in_force):
      if (self.pending is not None and not self.pending_live and same(camera, self.pending[0])
          and self.run_since - self.pending[2] >= HOLD):
        self.pending = None  # the second, separate reading of the same value
        self.run_confirmed = True
      else:
        self.pending_live = True
        self.reason = "large-drop"
        return MAP, map_limit
    if self.unsteady:
      self.reason = "unsteady"
      return MAP, map_limit
    self.reason = "camera"
    return CAMERA, camera
