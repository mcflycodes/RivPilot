"""Fork module (device-patch sla-fresh): the map solution the bridge publishes, read together with the
proof that native mapd computed it recently.

What the producer offers. The native mapd process (pfeiferj's mapd, the Go binary mapd_manager runs)
writes its results as memory params under /dev/shm/params/d: once a second, whenever it has a way
matched to the last position it was given, it rewrites MapSpeedLimit by writing a temporary file and
renaming it over the param, so every loop leaves a new file (new inode, new modification time)
whether or not the value changed. It writes no timestamp or sequence number, and nothing else it
publishes says when a value was computed; managerState only says the process exists, which a stalled
one does. The Python bridge (BaseMapData.publish, run at 1 Hz by mapd_manager) read the stored value
back and published it on every tick with no idea of its age, and its envelope's valid flag only
repeated gpsLocationSP.gpsOK, which the SubMaster retains from the last message received.

What this module does with that. SolutionWatch reads the param from one open file descriptor: the
bytes and the file's identity (st_dev, st_ino, st_mtime_ns, from fstat on that same descriptor) come
from the same file, so the identity certifies exactly the value that was read, not whatever file the
pathname holds a moment later. That identity is the solution's generation. Every time the watch sees
a generation it has not seen before, it records the monotonic clock; the solution is fresh while a
new generation was first seen within MAX_SOLUTION_AGE on that clock. The file's modification time is
only part of the identity, never an age: a wall-clock step (timed syncing to GPS time, NTP) cannot
make an old file look young, because nothing about the file changes. The first generation the watch
ever sees is a baseline, not a fresh write: a bridge that starts next to a dead mapd finds an old
file and must see it replaced before it trusts it (a live mapd replaces it within a second).

A solution is live when both hold:
- its generation is fresh, as above;
- the bridge's gpsLocationSP subscription is alive and valid, received within MAX_MESSAGE_AGE on
  the SubMaster's monotonic clock, and reports a fix (gpsOK and hasFix). mapd keeps computing from
  the last position it was given, so with GPS gone its output stays fresh-looking while describing
  where the car was.
Anything the check cannot read (a params object without get_param_path, a missing or unparsable
file, a stand-in message set without liveness) counts as not live: fail closed. The published value
is then the bridge's own getter's, as stock, so everything that reads the payload is unchanged.
"""
import os
import time

MAX_SOLUTION_AGE = 5.  # s on the monotonic clock: five loops of a producer that rewrites its output every second
MAX_MESSAGE_AGE = 3.  # s: gpsLocationSP arrives at 20 Hz; three seconds without one is a dead feed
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


class SolutionWatch:
  """Tracks the generations of the solution file for one bridge: fresh while a generation first seen
  within MAX_SOLUTION_AGE is the current one. As a class attribute of the bridge it hands each bridge
  its own instance on first use."""

  def __init__(self):
    self.generation: tuple | None = None
    self.changed_at: float | None = None  # monotonic time the current generation was first seen, None for the baseline

  def __set_name__(self, _owner, name):
    self.name = name

  def __get__(self, bridge, _owner=None):
    if bridge is None:
      return self
    return bridge.__dict__.setdefault(self.name, SolutionWatch())

  def observe(self, generation, now: float) -> bool:
    """Record this generation; True while the current generation is a fresh write."""
    if generation != self.generation:
      self.changed_at = None if self.generation is None else now
      self.generation = generation
    return self.changed_at is not None and 0. <= now - self.changed_at <= MAX_SOLUTION_AGE


def gps_is_live(sm, now: float) -> bool:
  """The bridge's GPS feed: alive, valid, recent, with a fix."""
  try:
    gps = sm[GPS_SERVICE]
    live = bool(sm.alive[GPS_SERVICE]) and bool(sm.valid[GPS_SERVICE]) and bool(gps.gpsOK) and bool(gps.hasFix)
    age = now - float(sm.recv_time[GPS_SERVICE])
  except (AttributeError, KeyError, TypeError, ValueError):
    return False
  return live and 0. <= age <= MAX_MESSAGE_AGE


def current_solution(bridge, now: float | None = None) -> tuple[float, bool]:
  """(speed limit to publish, live): the value read from the solution file with its generation, live
  only while that generation is fresh and the bridge's GPS is live; on any read failure the bridge's
  own getter's value and not live."""
  now = time.monotonic() if now is None else now
  try:
    value, generation = read_solution(bridge.mem_params)
    fresh = bridge.solution_watch.observe(generation, now)
  except (AttributeError, OSError, ValueError):
    return bridge.get_current_speed_limit(), False
  return value, fresh and gps_is_live(bridge.sm, now)
