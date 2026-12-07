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

FreshLimit decides, on top of that, whether the limit may raise the cruise target above the driver's
selection (sla-follows). Lowering never waits: a current limit below the selection caps the target on
the frame it arrives, through SLA as stock. Raising needs the same limit, from the map source, current
without a break for REACQUIRE_HOLD; any change of value or source, or any frame without a current
limit, starts the hold over. Losing the limit drops the target to the selection at once; the hold keeps
a validity blip from swinging it back up at the model rate (seen as 86 -> 30 -> 86 mph on successive
50 ms frames), and a new higher value arriving on the frame the hold would have released is not taken
on trust either. Two seconds is two consecutive 1 Hz bridge messages agreeing on the limit, the same
window gpsLocationSP.gpsOK uses for "a fix arrived recently".

A car-sourced limit (carStateSP) can only lower. The car message is fresh whenever the car's CAN is,
while the sign reading inside it may be seconds old (parsers keep the last sign frame for their
timeout), so its freshness proves nothing about the limit; a cap below the selection costs little if
stale, a raise above it does not.
"""
import time

from openpilot.cereal import custom

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source

# the message each source's limit arrives in
SOURCE_SERVICE = {SpeedLimitSource.car: "carStateSP", SpeedLimitSource.map: "liveMapDataSP"}
MAX_MESSAGE_AGE = 3.  # s: liveMapDataSP is published at 1 Hz, the GPS services at 1 Hz or more
REACQUIRE_HOLD = 2.  # s the same map limit must have been current without a break before it may raise the target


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
  """The limit SLA sees (current_speed_limit, reported at once) and may_raise: whether that limit may
  raise the cruise target above the selection (map source, the same value current for REACQUIRE_HOLD).
  As a class attribute of the planner it hands each planner its own instance on first use, so a planner
  built without __init__ (upstream's planner tests do that) has one too."""

  def __init__(self):
    self.limit: tuple | None = None  # (source, speed limit) current now
    self.current_since: float | None = None  # monotonic time that limit became current without a break
    self.may_raise = False

  def __set_name__(self, _owner, name):
    self.name = name

  def __get__(self, planner, _owner=None):
    if planner is None:
      return self
    return planner.__dict__.setdefault(self.name, FreshLimit())

  def update(self, sm, resolver, now: float | None = None) -> float:
    now = time.monotonic() if now is None else now
    speed_limit = current_speed_limit(sm, resolver, now)
    source = getattr(resolver, "source", None)
    limit = (source, speed_limit) if speed_limit > 0. else None
    if limit != self.limit:
      self.limit, self.current_since = limit, now
    self.may_raise = limit is not None and source == SpeedLimitSource.map and now - self.current_since >= REACQUIRE_HOLD
    return speed_limit
