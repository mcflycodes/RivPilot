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
      A reading does not become newer by being interrupted: a value keeps the time it was first read until the camera
      has shown nothing for an uninterrupted NONE_REARM_SECONDS, whatever interrupts it meanwhile (a fault, a producer
      change, an unaccounted gap, a short lapse, a rejected value or another reading). A value first read after a
      fault counts from the last sound message before the fault (invariant I2 below).
   Camera priority returns with the next distinct reading.
5. Large drop: a reading LARGE_DROP (15 mph) or more below the limit in force is held back (school-zone "when
   flashing", ramp advisory, truck and work-zone plates read as plain limits) until a
   second, separate reading of the same value arrives within CONFIRM_DISTANCE. The limit in force is the one Assist
   has qualified and applied or retained (FreshLimit, passed in by the planner); a reading that was only offered and
   never qualified is not a step, and a map limit that agreed with the reading but was never applied confirms
   nothing. The rule is evaluated on every frame of a reading, not once at its start (invariant I1 below). Separate means the first reading ended
   on a sound message at least HOLD seconds earlier and no fault came between the two. Held back means
   not applied: no deceleration is commanded on the first reading, and the confirmed one uses the ordinary
   limit-change deceleration.
6. Flicker: a reading that ended in under HOLD seconds marks the camera unsteady; the next reading must then stay
   sound and unchanged for REQUALIFY seconds before it is offered, so a flickering camera cannot keep interrupting a
   live map limit.
7. Otherwise the camera reading is the limit, higher or lower than the map.

Any exception in here is contained by the resolver, which resets the arbiter and uses the map.

State and invariants. Each planner frame the camera is exactly one of four things: FAULT (camera_state's fault, no
producer identity, a changed producer session or fault count, or an unaccounted gap between updates), NONE (a sound
message with no reading), REJECTED (a sound message whose value is implausible) or a READING (a sound, plausible
value). The arbiter keeps four small pieces of state, each changed only by the events listed:

  ages     the time each plausible value was first read since the last rearm. Rearm: an uninterrupted
           NONE_REARM_SECONDS of NONE, which empties it. A value already listed keeps its time however often it is
           interrupted or comes back.
  floor    the time of the last sound message before the first FAULT since the last rearm. While it is set, a value
           not yet listed is dated at the floor, not at the frame it appears. Cleared only by a rearm.
  pending  the last held-back large drop: its value and when it ended on a sound message. Dropped by any FAULT, by
           CONFIRM_DISTANCE, or when it confirms a second reading.
  fault_in_episode  a FAULT has been seen since the camera's answer last stood, without a fault, for HOLD.

  I1  A reading LARGE_DROP or more below the limit Assist has applied or retained is the answer only if an earlier
      reading of the same value ended on a sound message at least HOLD before this one began, with no FAULT between
      them. Agreement with a map limit confirms nothing: once that map limit is applied the reading is no drop.
  I2  A reading is never the answer over a lower map limit whose solution changed after the reading's time in `ages`.
      That time is renewed only by a rearm, never by an interruption, a rejected value or a fault.
  I3  A REJECTED value is never the answer and never changes `ages` or `floor`. It ends the reading it interrupts,
      as NONE does (which is when a held-back drop becomes `pending`), and it is not NONE for the rearm.
  I4  A loss of the camera's limit is the quiet kind (resolver.quiet_loss) only while fault_in_episode is false.
  I5  The arbiter only names a source. Every answer still passes FreshLimit's two-second qualification before it can
      move the target, and the target stays min(selection, limit + offset, vehicle ceiling).

tools/rivpilot/tests/test_sla_camera_priority_invariants.py checks I1 to I5 on every frame of seeded random schedules.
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

MAX_AGES = 16  # values `ages` lists before it is folded into the floor (plates give a handful)

MAP, CAMERA = "map", "camera"
REJECTED = "rejected"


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
    # The current reading: one plausible value on every frame since run_since.
    self.run_value = 0.
    self.run_since: float | None = None
    self.run_confirmed = False  # I1: a second, separate reading confirmed this one (kept for this reading only)
    self.unsteady = False  # a reading ended before HOLD: the next must last REQUALIFY
    # Sign evidence (I2, I3).
    self.ages: list[tuple[float, float]] = []
    self.floor: float | None = None
    self.last_sound: float | None = None  # monotonic time of the last sound camera message
    self.none_since: float | None = None  # start of the current uninterrupted NONE
    # Large drops (I1).
    self.pending: tuple | None = None  # (value, metres driven since it ended, when it ended)
    self.pending_live = False  # the reading showing now is being held back
    # Loss class (I4).
    self.fault_in_episode = False
    self.camera_offer: tuple | None = None  # (value, since) of the camera answer being given without a break
    self.camera_fault = False  # this frame was a FAULT
    # The map's own history, and the stand-in for the applied limit.
    self.map_identity: tuple | None = None  # (solution, current limit, road name) of the last map solution
    self.map_changed_at: float | None = None  # monotonic time that identity last changed
    self.reference = 0.  # the last applied limit, or without one (not engaged) the last answer that stood for HOLD
    self.reference_distance = 0.  # m driven since then
    self.offer: tuple | None = None  # (value, since) of the answer being given without a break
    self.reason = "none"  # why this frame's answer, for logs, replays and tests

  def distrust(self) -> None:
    """After a contained failure: whatever the camera shows next is of unknown age, and a loss is not the quiet kind."""
    self.floor = -math.inf
    self.fault_in_episode = self.camera_fault = True

  def age(self, value: float) -> float | None:
    return next((since for listed, since in self.ages if same(listed, value)), None)

  def _end_run(self, now: float) -> None:
    if self.run_since is not None:
      if now - self.run_since < HOLD:
        self.unsteady = True
      if self.pending_live:
        self.pending = (self.run_value, 0., now)  # a FAULT ending it drops this again at once
    self.run_since, self.run_value, self.run_confirmed, self.pending_live = None, 0., False, False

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
      # No producer identity, a fault or a replacement observer since the previous frame (whatever this frame shows),
      # or travel nobody accounted for.
      camera = FAULT
    self.health = health
    if isinstance(camera, float) and (camera > plausible_max(camera) + AGREEMENT_TOLERANCE or camera < MIN_PLAUSIBLE):
      camera = REJECTED
    self.camera_fault = camera == FAULT

    if self.pending is not None and not self.pending_live:
      self.pending = (self.pending[0], self.pending[1] + moved, self.pending[2])
      if not self.pending[1] <= CONFIRM_DISTANCE:
        self.pending = None
    self.reference_distance += moved
    if not self.reference_distance <= REFERENCE_DISTANCE:
      self.reference = 0.
    if math.isfinite(applied) and applied > 0.:
      self.reference, self.reference_distance = applied, 0.
    in_force = self.reference if self.reference > 0. else map_limit

    if camera == FAULT:
      self._end_run(now)
      if self.floor is None:
        self.floor = self.last_sound if self.last_sound is not None else -math.inf
      self.none_since = None
      self.pending = None  # I1: nothing confirms across a fault
      self.fault_in_episode = True  # I4
      self.reason = "fault"
      choice = MAP, map_limit
    elif camera == NONE:
      self._end_run(now)
      self.none_since = now if self.none_since is None else self.none_since
      if now - self.none_since >= NONE_REARM_SECONDS:
        self.ages, self.floor = [], None  # rearm: the camera let go, the next reading is a new sign
      self.reason = "none"
      choice = MAP, map_limit
    elif camera == REJECTED:
      self._end_run(now)  # I3: it ends the reading it interrupts and changes nothing else
      self.none_since = None
      self.reason = "implausible"
      choice = MAP, map_limit
    else:
      choice = self._reading(camera, map_limit, now, map_distance > 0., in_force)
    if camera != FAULT:
      self.last_sound = now

    # I4: the camera's answer standing for HOLD without a fault is what qualification needs; a fault before that is over.
    if choice[0] == CAMERA:
      if self.camera_offer is None or not same(choice[1], self.camera_offer[0]):
        self.camera_offer = (choice[1], now)
      if now - self.camera_offer[1] >= HOLD:
        self.fault_in_episode = False
    else:
      self.camera_offer = None
    # The stand-in for the applied limit while Assist has none: an answer counts once it has stood for HOLD, as
    # qualification would require.
    if choice[1] > 0.:
      if self.offer is None or not same(choice[1], self.offer[0]):
        self.offer = (choice[1], now)
      if now - self.offer[1] >= HOLD and not (math.isfinite(applied) and applied > 0.):
        self.reference, self.reference_distance = choice[1], 0.
    else:
      self.offer = None
    return choice

  def _reading(self, camera: float, map_limit: float, now: float, anticipating: bool, in_force: float) -> tuple[str, float]:
    self.none_since = None
    if self.run_since is not None and not same(camera, self.run_value):
      self._end_run(now)
    if self.run_since is None:
      self.run_value, self.run_since = camera, now
      if self.age(camera) is None:  # I2: listed once; an interruption or a return never renews it
        if len(self.ages) >= MAX_AGES:
          self.floor = min([since for _, since in self.ages] + ([self.floor] if self.floor is not None else []))
          self.ages = []
        self.ages.append((camera, self.floor if self.floor is not None else now))
    if self.unsteady and now - self.run_since >= REQUALIFY:
      self.unsteady = False

    if map_limit > 0. and same(camera, map_limit):
      self.reason = "agree"
      return MAP, map_limit
    if map_limit > 0. and map_limit < camera:
      if anticipating:
        self.reason = "map-ahead"
        return MAP, map_limit
      if self.map_changed_at is not None and self.map_changed_at > self.age(camera):
        self.reason = "map-newer"
        return MAP, map_limit
    # I1, on every frame against the limit in force now: only a confirmation is remembered, and only for this reading.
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
