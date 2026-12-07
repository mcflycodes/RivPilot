"""pytest plugin used by tools/watteva/gates.py: writes structured results, apart from the console log.

Loaded with `-p tools.watteva.gate_plugin`; active only when WATTEVA_GATE_RESULTS names the JSON file
to write. Records every collected test, collection errors, and one entry per test report (setup, call,
teardown, and each unittest subTest) with its outcome, the exception type of a failure, and the source
line and file:line it failed on. It also records how the run ended: whether the test loop finished,
and any interruption (KeyboardInterrupt, pytest.exit, a stop request), whatever exit status it chose.
The file is written from pytest_sessionfinish, so a run that died before finishing leaves no file.
"""
import json
import os
import re
from pathlib import Path

import pytest

RESULTS_ENV = "WATTEVA_GATE_RESULTS"
EXC_TYPE_RE = re.compile(r"^([A-Za-z_][\w.]*)(?::|$)")


def failing_line(text):
  """The last traceback line pytest marks with '>' (the line that raised), without the marker."""
  lines = [line[1:].strip() for line in text.splitlines() if line.startswith(">")]
  return lines[-1] if lines else ""


def failing_site(longrepr, rootpath):
  """(source line, 'path:lineno') of the innermost traceback entry pytest shows, path relative to the
  rootdir; empty strings when the report carries no traceback entry with a location."""
  tb = getattr(longrepr, "reprtraceback", None)
  entries = getattr(tb, "reprentries", None) or []
  if not entries:
    return "", ""
  entry = entries[-1]
  line = failing_line("\n".join(getattr(entry, "lines", []) or []))
  loc = getattr(entry, "reprfileloc", None)
  if loc is None:
    return line, ""
  path = Path(loc.path)
  if not path.is_absolute():
    path = Path.cwd() / path
  try:
    path = path.resolve().relative_to(Path(rootpath).resolve())
  except ValueError:
    pass
  return line, f"{path}:{loc.lineno}"


class Recorder:
  def __init__(self, path, rootpath):
    self.path = path
    self.rootpath = rootpath
    self.collected = []
    self.collect_errors = []
    self.reports = []
    self.loop_finished = False
    self.interruptions = []

  @pytest.hookimpl(wrapper=True)
  def pytest_runtestloop(self, session):
    # reached only if the loop returned instead of raising (KeyboardInterrupt, pytest.exit, ...)
    result = yield
    self.loop_finished = True
    if session.shouldstop:
      self.interruptions.append(f"stop requested: {session.shouldstop}")
    if session.shouldfail:
      self.interruptions.append(f"fail requested: {session.shouldfail}")
    return result

  def pytest_keyboard_interrupt(self, excinfo):
    msg = getattr(excinfo.value, "msg", None) or str(excinfo.value)
    self.interruptions.append(f"{excinfo.typename}: {msg}")

  def pytest_collectreport(self, report):
    if report.failed:
      self.collect_errors.append({"nodeid": report.nodeid, "longrepr": str(report.longrepr)})

  def pytest_collection_finish(self, session):
    self.collected = [item.nodeid for item in session.items]

  def pytest_runtest_logreport(self, report):
    text = str(report.longrepr) if report.longrepr else ""
    crash = getattr(report.longrepr, "reprcrash", None)
    message = crash.message if crash is not None else ""
    # the exception type comes from the raised exception (pytest_runtest_makereport below); pytest's
    # crash message drops it for rewritten asserts, so the message is only a fallback
    exc_type = getattr(report, "watteva_exc_type", "")
    if not exc_type and (m := EXC_TYPE_RE.match(message)) and m.group(1)[0].isupper():
      exc_type = m.group(1)
    context = getattr(report, "context", None)
    site_line, site_loc = failing_site(report.longrepr, self.rootpath) if report.failed else ("", "")
    self.reports.append({
      "nodeid": report.nodeid,
      "when": report.when,
      "outcome": report.outcome,
      "subtest": context is not None,
      "subtest_context": str(getattr(context, "kwargs", "")) if context is not None else "",
      "xfail": hasattr(report, "wasxfail"),
      "exc_type": exc_type,
      "is_assertion": bool(getattr(report, "watteva_is_assertion", False)),
      "message": message,
      "failing_line": (site_line or failing_line(text)) if report.failed else "",
      "failing_location": site_loc if report.failed else "",
    })

  def pytest_sessionfinish(self, session, exitstatus):
    with open(self.path, "w") as f:
      json.dump({
        "exitstatus": int(exitstatus),
        "loop_finished": self.loop_finished,
        "interruptions": self.interruptions,
        "collected": self.collected,
        "collect_errors": self.collect_errors,
        "reports": self.reports,
      }, f, indent=1)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
  outcome = yield
  report = outcome.get_result()
  if call.excinfo is not None:
    report.watteva_exc_type = f"{call.excinfo.type.__module__}.{call.excinfo.type.__qualname__}"
    report.watteva_is_assertion = isinstance(call.excinfo.value, AssertionError)


def pytest_configure(config):
  path = os.environ.get(RESULTS_ENV)
  if path:
    config.pluginmanager.register(Recorder(path, config.rootpath), "watteva-gate-recorder")
