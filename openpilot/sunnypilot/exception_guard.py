"""Bound repeated optional-subsystem tracebacks without changing failure handling."""
import time

from openpilot.common.swaglog import cloudlog

FAULT_LOG_INTERVAL = 30.  # seconds, per owner, failure context and exception type


def log_exception(owner, context, error):
  now = time.monotonic()
  last = owner.__dict__.setdefault("_rivpilot_fault_logs", {})
  key = (context, type(error))
  if key not in last or now - last[key] >= FAULT_LOG_INTERVAL or now < last[key]:
    last[key] = now
    cloudlog.exception(context)
