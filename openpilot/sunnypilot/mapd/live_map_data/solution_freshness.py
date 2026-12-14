"""Fork module (device-patch sla-fresh): the map solution the bridge publishes, read together with the
proof that native mapd computed it recently.

What the producer offers. The native mapd process (pfeiferj's mapd, the Go binary mapd_manager runs)
writes its results as memory params under /dev/shm/params/d: once a second, whenever it has a way
matched to the last position it was given, it rewrites MapSpeedLimit by writing a temporary file and
renaming it over the param, so every loop leaves a new file (new inode, new modification time)
whether or not the value changed. It writes no timestamp or sequence number, and nothing else it
publishes says when a value was computed; managerState only says the process exists, which a stalled
one does. The Python bridge (BaseMapData.publish, run at 1 Hz by mapd_manager's Ratekeeper) read the
stored value back and published it on every tick with no idea of its age, and its envelope's valid
flag only repeated gpsLocationSP.gpsOK, which the SubMaster retains from the last message received.

What this module does with that. read_solution reads the param from one open file descriptor: the
bytes and the file's identity (st_dev, st_ino, st_mtime_ns, from fstat on that same descriptor) come
from the same file, so the identity certifies exactly the value that was read, not whatever file the
pathname holds a moment later. That identity is the solution's generation. SolutionWatch dates every
generation it has not seen before from the observation BEFORE the one that first saw it: the
replacement happened somewhere in that interval, so that is the oldest the solution can be, and on a
1 Hz bridge it is about one second. (Dating it from the observation that saw it, as an earlier version
did, let a bridge resuming after a pause call a 600 s old file one second old.) The solution is fresh
while that dated age is within MAX_SOLUTION_AGE on the monotonic clock, and, independently, while the
file's modification time is within MAX_SOLUTION_AGE of the wall clock, neither in the future nor older:
either test failing is not fresh. The monotonic rule carries the proof (a wall-clock step, timed
syncing to GPS time or NTP, changes nothing about the file or the observations, so it cannot revive an
old generation); the wall-clock rule can only make things stricter. The first generation the watch ever
sees is a baseline, not a fresh write: a bridge that starts next to a dead mapd finds an old file and
must see it replaced before it trusts it (a live mapd replaces it within a second), and a generation
first seen after an observation gap is as old as the gap.

A solution is live when both hold:
- its generation is fresh, as above;
- the bridge's gpsLocationSP subscription is alive and valid, received within MAX_GPS_AGE on the
  SubMaster's monotonic clock, and reports a fix (gpsOK and hasFix). mapd keeps computing from the
  last position it was given, so with GPS gone its output stays fresh-looking while describing
  where the car was.
Anything the check cannot read (a params object without get_param_path, a missing or unparsable
file, a stand-in message set without liveness) counts as not live: fail closed. The published value
is then the bridge's own getter's, as stock, so everything that reads the payload is unchanged.

The deadline travels with the value. A live solution's expiry, the dated time plus MAX_SOLUTION_AGE
on CLOCK_MONOTONIC (the clock every process on the device shares; messages are stamped on it too),
is published in the message as liveMapDataSP.solutionExpiryMonoTime (the fork's own field in
custom.capnp, nanoseconds, 0 when the solution is not live). It is fixed when the file is read, so
nothing the bridge does afterwards, and no delay between publishing and the planner receiving the
message, moves it: the planner (limit_freshness) counts the limit only while its own monotonic clock
is at or before that expiry, as well as while the message is recent. Forwarding cannot renew it.

End-to-end age budget (one budget, END_TO_END_BUDGET, for the age of the originating solution behind
any target raised above the driver's selection or held after its data stopped, whatever the delivery
delay):
  bridge   MAX_SOLUTION_AGE  3.5 s  the expiry: one native loop of 1 s, one bridge interval for
                                   prior-observation dating, one bridge interval until delivery
                                   of the next publish, and 0.5 s work/scheduling jitter; enforced at the
                                   planner on the same clock
  planner  GRACE             2.0 s  the applied limit kept after the last frame it counted, a frame
                                   at or before the expiry (limit_freshness)
                             5.5 s  = END_TO_END_BUDGET, every bound inclusive on one clock
The planner's receipt window (limit_freshness.MAX_MESSAGE_AGE, 1.5 s: the bridge publishes every
1.0 s) is an availability condition ANDed with the expiry, not a term of the budget: a message
delivered late counts for less, never for longer. The owner's requirement was at most 6 s; 5.5 s
holds it with 0.5 s to spare. A bridge that keeps running invalidates earlier than that (its next
publish re-dates the generation); the budget is the stopped-bridge, stopped-writer worst case. The
SubMaster's own alive flag (ten periods, 10 s for this 1 Hz service) is not relied on.
"""
import os
import time

NATIVE_PERIOD = 1.0  # s: native mapd sleeps after doing its work
BRIDGE_PERIOD = 1.0  # s: mapd_manager Ratekeeper
PUBLISH_JITTER = 0.5  # s: bounded allowance for native work and scheduling
# Prior-observation dating + a duplicate tick + delivery until the next bridge tick.
# Re-observing a generation never moves its deadline.
MAX_SOLUTION_AGE = NATIVE_PERIOD + 2 * BRIDGE_PERIOD + PUBLISH_JITTER
MAX_GPS_AGE = 3.  # s: gpsLocationSP arrives at 20 Hz; three seconds without one is a dead feed
END_TO_END_BUDGET = 5.5  # s: MAX_SOLUTION_AGE + limit_freshness.GRACE, whatever the delivery delay (the owner's ceiling: 6 s)
SOLUTION_KEY = "MapSpeedLimit"
GPS_SERVICE = "gpsLocationSP"


def read_solution(mem_params) -> tuple[float, tuple]:
  """(value, generation) of the solution param, both from one open descriptor (OSError, ValueError if not)."""
  fd = os.open(mem_params.get_param_path(SOLUTION_KEY), os.O_RDONLY)
  try:
    st = os.fstat(fd)
    data = b""
    while chunk := os.read(fd, 4096):
      data += chunk
  finally:
    os.close(fd)
  return float(data), (st.st_dev, st.st_ino, st.st_mtime_ns)


def written_recently(generation, wall_now: float | None = None) -> bool:
  """The file's modification time is within MAX_SOLUTION_AGE of the wall clock, not in the future."""
  wall_now = time.time() if wall_now is None else wall_now  # noqa: TID251 a file's mtime is on the wall clock
  age = wall_now - generation[2] / 1e9
  return 0. <= age <= MAX_SOLUTION_AGE


class SolutionWatch:
  """Tracks the generations of the solution file for one bridge: fresh while the current generation's
  dated age (from the observation before it was first seen) is within MAX_SOLUTION_AGE. As a class
  attribute of the bridge it hands each bridge its own instance on first use."""

  def __init__(self):
    self.generation: tuple | None = None
    self.observed_at: float | None = None  # monotonic time of the last observation
    self.written_after: float | None = None  # monotonic time of the observation before the current generation was first seen

  def __set_name__(self, _owner, name):
    self.name = name

  def __get__(self, bridge, _owner=None):
    if bridge is None:
      return self
    return bridge.__dict__.setdefault(self.name, SolutionWatch())

  def observe(self, generation, now: float) -> float:
    """Record this observation; the monotonic time the current generation is fresh until (its dated
    time plus MAX_SOLUTION_AGE), or 0. if it is not fresh now."""
    if generation != self.generation:
      self.written_after = self.observed_at  # None for the baseline: a write nobody watched for
      self.generation = generation
    self.observed_at = now
    if self.written_after is None or not 0. <= now - self.written_after <= MAX_SOLUTION_AGE:
      return 0.
    return self.written_after + MAX_SOLUTION_AGE


def gps_is_live(sm, now: float) -> bool:
  """The bridge's GPS feed: alive, valid, recent, with a fix."""
  try:
    gps = sm[GPS_SERVICE]
    live = bool(sm.alive[GPS_SERVICE]) and bool(sm.valid[GPS_SERVICE]) and bool(gps.gpsOK) and bool(gps.hasFix)
    age = now - float(sm.recv_time[GPS_SERVICE])
  except (AttributeError, KeyError, TypeError, ValueError):
    return False
  return live and 0. <= age <= MAX_GPS_AGE


def current_solution(bridge, now: float | None = None) -> tuple[float, bool, float]:
  """(speed limit to publish, live, expiry): the value read from the solution file with its
  generation, live only while that generation is fresh on both clocks and the bridge's GPS is live,
  and the monotonic time it stays fresh until (0. when not live); on any read failure the bridge's
  own getter's value, not live, 0."""
  now = time.monotonic() if now is None else now
  try:
    value, generation = read_solution(bridge.mem_params)
    expiry = bridge.solution_watch.observe(generation, now)
    fresh = expiry > 0. and written_recently(generation)
  except (AttributeError, OSError, ValueError):
    return bridge.get_current_speed_limit(), False, 0.
  live = fresh and gps_is_live(bridge.sm, now)
  return value, live, expiry if live else 0.
