"""Fork module (device-patch sla-fresh): is the map solution the bridge republishes live now?

What the producer side offers. The native mapd process (pfeiferj's mapd, the Go binary mapd_manager
runs) writes its results as memory params under /dev/shm/params/d: once a second, while it has a way
matched to the last position it was given, it rewrites MapSpeedLimit by writing a temporary file and
renaming it over the param, so the file gets a new modification time on every loop whether or not the
value changed. It writes no timestamp or sequence number, and nothing else it publishes says when a
value was computed; managerState only says the process exists, which a stalled one does. The Python
bridge (BaseMapData.publish, run at 1 Hz by mapd_manager) reads the stored value back and publishes
it in liveMapDataSP on every tick with no idea of its age: with the native process stalled or dead,
the bridge republishes the last stored limit for as long as it runs, and its envelope's valid flag
only repeated gpsLocationSP.gpsOK, which the SubMaster retains from the last message received. So
the strongest provenance available is the modification time of the MapSpeedLimit param file, read
through Params.get_param_path, together with the bridge's own view of its GPS subscription. This
module turns both into the envelope's valid flag, which the planner side (limit_freshness) requires.

A solution is live when both hold:
- native mapd rewrote MapSpeedLimit within MAX_SOLUTION_AGE: the file's modification time against
  the wall clock, the clock the filesystem stamps with. A wall-clock step (timed syncing to GPS time)
  makes the age wrong until the next write, at most a second later, and the check fails closed in
  the meantime;
- the bridge's gpsLocationSP subscription is alive and valid, received within MAX_MESSAGE_AGE on
  the SubMaster's monotonic clock, and reports a fix (gpsOK and hasFix). mapd keeps computing from
  the last position it was given, so with GPS gone its output stays fresh-looking while describing
  where the car was.
Anything the check cannot read (a params object without get_param_path, a missing param file, a
stand-in message set without liveness) counts as not live: fail closed.
"""
import os
import time

MAX_SOLUTION_AGE = 5.  # s: five loops of a producer that rewrites its output every second
MAX_MESSAGE_AGE = 3.  # s: gpsLocationSP arrives at 20 Hz; three seconds without one is a dead feed
SOLUTION_KEY = "MapSpeedLimit"
GPS_SERVICE = "gpsLocationSP"


def solution_written_at(mem_params) -> float:
  """Wall-clock time native mapd last wrote its speed-limit solution (OSError if it never did)."""
  return os.stat(mem_params.get_param_path(SOLUTION_KEY)).st_mtime


def solution_is_live(bridge, wall_now: float | None = None, mono_now: float | None = None) -> bool:
  """True only while the solution the bridge republishes was written recently and its GPS feed is live."""
  try:
    written = solution_written_at(bridge.mem_params)
    sm = bridge.sm
    gps = sm[GPS_SERVICE]
    gps_live = bool(sm.alive[GPS_SERVICE]) and bool(sm.valid[GPS_SERVICE]) and bool(gps.gpsOK) and bool(gps.hasFix)
    received = float(sm.recv_time[GPS_SERVICE])
  except (AttributeError, KeyError, TypeError, ValueError, OSError):
    return False
  solution_age = (time.time() if wall_now is None else wall_now) - written  # noqa: TID251 a file's mtime is on the wall clock
  gps_age = (time.monotonic() if mono_now is None else mono_now) - received
  return gps_live and 0. <= solution_age <= MAX_SOLUTION_AGE and 0. <= gps_age <= MAX_MESSAGE_AGE
