"""Fork module (device-patch sla-fresh): the resolver's current speed limit, but only while the data
behind it is live now. Everything else is "no limit now", so a remembered or frozen limit can never
raise the cruise target or activate Speed Limit Assist.

Why: upstream's SpeedLimitResolver keeps the last limit it saw (speed_limit_last,
speed_limit_final_last) for as long as the process runs and never clears it, the planner counts that
remembered limit as "has a speed limit", and the resolver's own map-data age check subtracts a GPS
epoch timestamp from a monotonic clock, so on a real device it never expires anything. Stock
sunnypilot only ever lowers the cruise target with a limit, so a stale one costs little. This fork's
sla-follows raises the cruise target to the limit, so it needs a stricter notion of "current": the
message the limit came in on is alive and valid in the SubMaster and was received within
LIMIT_MAX_MAP_DATA_AGE of now. A fake or stand-in message set that cannot answer counts as not live.
"""
import time

from openpilot.cereal import custom
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import LIMIT_MAX_MAP_DATA_AGE

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source

# the message each source's limit arrives in
SOURCE_SERVICE = {SpeedLimitSource.car: "carStateSP", SpeedLimitSource.map: "liveMapDataSP"}


def current_speed_limit(sm, resolver, now: float | None = None) -> float:
  """resolver.speed_limit while the message of its source is alive, valid and recent; otherwise 0."""
  speed_limit = getattr(resolver, "speed_limit", 0.)
  service = SOURCE_SERVICE.get(getattr(resolver, "source", None))
  if not speed_limit > 0. or service is None:
    return 0.
  try:
    live = bool(sm.alive[service]) and bool(sm.valid[service])
    received = float(sm.recv_time[service])
  except (AttributeError, KeyError, TypeError, ValueError):
    return 0.
  age = (time.monotonic() if now is None else now) - received
  return speed_limit if live and 0. <= age <= LIMIT_MAX_MAP_DATA_AGE else 0.
