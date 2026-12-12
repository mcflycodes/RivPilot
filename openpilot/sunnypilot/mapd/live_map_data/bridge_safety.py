"""Keep optional map-data failures inside the bridge, preserving process-health monitoring."""
from functools import wraps
import math

from openpilot.cereal import messaging
from openpilot.sunnypilot.exception_guard import log_exception


def contained(function):
  @wraps(function)
  def guarded(bridge, *args, **kwargs):
    try:
      return function(bridge, *args, **kwargs)
    except Exception as error:
      log_exception(bridge, "Map bridge failed closed", error)
      # Forget the observation interval: a write during the outage is not fresh provenance.
      bridge.__dict__.pop("solution_watch", None)
      bridge.localizer_valid = False
      try:
        message = messaging.new_message("liveMapDataSP")
        message.valid = False
        bridge.pm.send("liveMapDataSP", message)
      except Exception as error:
        # A broken publisher must not kill the manager either. Consumer expiry remains bounded.
        log_exception(bridge, "Map bridge could not publish invalidation", error)
      return None
  return guarded

def numeric(value):
  value = float(value)
  if not math.isfinite(value) or value < 0.:
    raise ValueError("invalid map numeric input")
  return value
