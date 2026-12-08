"""Keep optional map-data failures inside the bridge, preserving process-health monitoring."""
from functools import wraps
import math

from openpilot.cereal import messaging
from openpilot.common.swaglog import cloudlog


def contained(function):
  @wraps(function)
  def guarded(bridge, *args, **kwargs):
    try:
      return function(bridge, *args, **kwargs)
    except Exception:
      cloudlog.exception("Map bridge failed closed")
      # Forget the observation interval: a write during the outage is not fresh provenance.
      bridge.__dict__.pop("solution_watch", None)
      bridge.localizer_valid = False
      try:
        message = messaging.new_message("liveMapDataSP")
        message.valid = False
        bridge.pm.send("liveMapDataSP", message)
      except Exception:
        # A broken publisher must not kill the manager either. Consumer expiry remains bounded.
        cloudlog.exception("Map bridge could not publish invalidation")
      return None
  return guarded

def numeric(value):
  value = float(value)
  if not math.isfinite(value) or value < 0.:
    raise ValueError("invalid map numeric input")
  return value
