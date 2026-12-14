"""Bound repeated optional-subsystem tracebacks without changing failure handling."""
import sys
import time

from openpilot.common.swaglog import cloudlog

FAULT_LOG_INTERVAL = 30.  # seconds, per owner, failure context and exception type


def log_exception(owner, context, error=None, *, include_traceback=True):
  """Use a constant context inside the handler. Default to the active exception for callers without an error binding."""
  try:
    now = time.monotonic()
    last = owner.__dict__.get("_rivpilot_fault_logs")
    if last is None:
      last = owner.__dict__["_rivpilot_fault_logs"] = {}
    error_type = type(sys.exception() if error is None else error)
    key = (context, error_type)
    previous = last.get(key)
    if previous is None or now - previous >= FAULT_LOG_INTERVAL or now < previous:
      last[key] = now  # Bound attempts even when the sink fails.
      if include_traceback:
        cloudlog.exception(context)
      else:
        cloudlog.event(context, reason=error_type.__name__, error=True)
  except Exception:
    pass  # Clock, owner or sink failures must never escape into the caller's fallback.
