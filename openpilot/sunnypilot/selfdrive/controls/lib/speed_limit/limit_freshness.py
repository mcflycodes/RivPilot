"""Fork module (device-patch sla-fresh): the resolver's current speed limit, but only while the data
behind it is live now. Everything else is "no limit now", so a remembered or frozen limit can never
raise the cruise target or activate Speed Limit Assist.

Why: upstream's SpeedLimitResolver keeps the last limit it saw (speed_limit_last,
speed_limit_final_last) for as long as the process runs and never clears it, the planner counts that
remembered limit as "has a speed limit", and the resolver's own map-data age check subtracts a GPS
epoch timestamp from a monotonic clock, so on a real device it never expires anything. Stock
sunnypilot only ever lowers the cruise target with a limit, so a stale one costs little. This fork's
sla-follows raises the cruise target to the limit, so it needs a stricter notion of "current".

A map limit is current only while all of these hold in the planner's SubMaster:
- liveMapDataSP is alive and valid and was received within MAX_MESSAGE_AGE. The bridge sets valid
  only while native mapd rewrote its solution recently and the bridge's own GPS feed is live
  (solution_freshness in the mapd package), so this flag carries the producer's provenance here;
- the planner's own GPS message (the service the resolver reads, gpsLocation or gpsLocationExternal)
  is alive and valid, was received within MAX_MESSAGE_AGE, and reports a fix. A limit is for a place,
  and without a fix nobody knows the place.
A car limit (carStateSP) is current while its message is alive, valid and recent. A stand-in that
cannot answer (no liveness, no GPS service, no fix field) counts as not live: fail closed.

FreshLimit decides, on top of that, which limit SLA is given (the applied limit) and whether it may
raise the cruise target above the driver's selection (sla-follows). Map data glitches both ways, so
both directions are debounced the same (owner, 2026-12-07): a limit is applied only once the same
(source, value) has been current without a break for HOLD, and until then SLA keeps the limit applied
before, whether the new one is higher or lower. A value or source change starts the hold over for the
new value; a limit lost and back is a new candidate too.

When the applied limit stops being current (message stale or invalid, GPS dead, the bridge's solution
expired, a different value arriving) SLA keeps it for at most GRACE, never raising it, so a one-frame
glitch does not turn a 75 into a slowdown to the selection; after that SLA has no limit and the target
is the driver's selection, until a candidate has passed a full hold again. The grace is on the monotonic
clock, so a process stall or a parked car uses it up, and it never survives a disengagement: while
longitudinal control is off nothing is held, so re-engaging sees only a limit whose data is current
then. A limit that is not current is never a candidate, so a stale value never raises anything.

Only a map limit may raise the target. A car-sourced limit (carStateSP) can only lower: the car message
is fresh whenever the car's CAN is, while the sign reading inside it may be seconds old (parsers keep
the last sign frame for their timeout), so its freshness proves nothing about the limit; a cap below the
selection costs little if stale, a raise above it does not. The car limit takes the same hold and grace.

Two seconds is two consecutive 1 Hz bridge messages agreeing on the limit, the same window
gpsLocationSP.gpsOK uses for "a fix arrived recently". The planner's own forced slowdown (v_cruise 0),
the driver's set-speed changes and disengagement act on the frame they happen, outside this module.
"""
import time

from openpilot.cereal import custom

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source

# the message each source's limit arrives in
SOURCE_SERVICE = {SpeedLimitSource.car: "carStateSP", SpeedLimitSource.map: "liveMapDataSP"}
MAX_MESSAGE_AGE = 3.  # s: liveMapDataSP is published at 1 Hz, the GPS services at 1 Hz or more
HOLD = 2.  # s the same (source, value) must be current without a break before SLA is given it
GRACE = 2.  # s SLA keeps the applied limit after its data stops being current


def message_is_live(sm, service, now: float) -> bool:
  """The service's last message is alive and valid in the SubMaster and arrived within MAX_MESSAGE_AGE."""
  try:
    live = bool(sm.alive[service]) and bool(sm.valid[service])
    age = now - float(sm.recv_time[service])
  except (AttributeError, KeyError, TypeError, ValueError):
    return False
  return live and 0. <= age <= MAX_MESSAGE_AGE


def current_speed_limit(sm, resolver, now: float | None = None) -> float:
  """resolver.speed_limit while the messages behind it are live now; otherwise 0."""
  speed_limit = getattr(resolver, "speed_limit", 0.)
  source = getattr(resolver, "source", None)
  service = SOURCE_SERVICE.get(source)
  if not speed_limit > 0. or service is None:
    return 0.
  now = time.monotonic() if now is None else now
  if not message_is_live(sm, service, now):
    return 0.
  if source == SpeedLimitSource.map:
    gps_service = getattr(resolver, "_gps_location_service", None)
    try:
      has_fix = bool(sm[gps_service].hasFix)
    except (AttributeError, KeyError, TypeError):
      return 0.
    if not (has_fix and message_is_live(sm, gps_service, now)):
      return 0.
  return speed_limit


class FreshLimit:
  """The limit SLA sees: speed_limit (0 for none), with the offset target (speed_limit_final) and distance
  the resolver had for it, and may_raise: whether it may raise the cruise target above the selection.
  As a class attribute of the planner it hands each planner its own instance on first use, so a planner
  built without __init__ (upstream's planner tests do that) has one too."""

  def __init__(self):
    self.candidate: tuple | None = None  # (source, speed limit) current now
    self.candidate_since: float | None = None  # monotonic time it became current without a break
    self.applied: tuple | None = None  # (source, speed limit) SLA is given: a candidate that passed the hold
    self.applied_seen: float | None = None  # monotonic time the applied limit was last current
    self.speed_limit = 0.
    self.speed_limit_final = 0.
    self.distance = 0.
    self.may_raise = False

  def __set_name__(self, _owner, name):
    self.name = name

  def __get__(self, planner, _owner=None):
    if planner is None:
      return self
    return planner.__dict__.setdefault(self.name, FreshLimit())

  def update(self, sm, resolver, engaged: bool, now: float | None = None) -> float:
    now = time.monotonic() if now is None else now
    current_limit = current_speed_limit(sm, resolver, now)
    current = (getattr(resolver, "source", None), current_limit) if current_limit > 0. else None
    if current != self.candidate:
      self.candidate, self.candidate_since = current, now
    if not engaged:
      self.applied = None  # nothing is held across a disengagement
    if current is not None and now - self.candidate_since >= HOLD:
      self.applied = current
    if current is not None and current == self.applied:
      self.applied_seen = now
      self.speed_limit_final = float(getattr(resolver, "speed_limit_final_last", 0.))
      self.distance = float(getattr(resolver, "distance", 0.))
    elif self.applied is not None and not (0. <= now - self.applied_seen <= GRACE):
      self.applied = None
    if self.applied is None:
      self.speed_limit_final = self.distance = 0.
    self.speed_limit = self.applied[1] if self.applied is not None else 0.
    self.may_raise = self.applied is not None and self.applied[0] == SpeedLimitSource.map
    return self.speed_limit
