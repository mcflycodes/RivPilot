"""pytest plugin used by tools/watteva/gates.py: writes structured results, apart from the console log.

Loaded with `-p tools.watteva.gate_plugin`; active only when WATTEVA_GATE_RESULTS names the JSON file
to write. Records every collected test, collection errors, and one entry per test report (setup, call,
teardown, and each unittest subTest) with its outcome, the exception type of a failure, and the source
line it failed on. The file is written from pytest_sessionfinish with pytest's own exit status, so a
run that died before finishing leaves no file, and an interrupted one records status 2.
"""
import json
import os
import re

import pytest

RESULTS_ENV = "WATTEVA_GATE_RESULTS"
EXC_TYPE_RE = re.compile(r"^([A-Za-z_][\w.]*)(?::|$)")


def failing_line(text):
  """The last traceback line pytest marks with '>' (the line that raised), without the marker."""
  lines = [line[1:].strip() for line in text.splitlines() if line.startswith(">")]
  return lines[-1] if lines else ""


class Recorder:
  def __init__(self, path):
    self.path = path
    self.collected = []
    self.collect_errors = []
    self.reports = []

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
      "failing_line": failing_line(text) if report.failed else "",
    })

  def pytest_sessionfinish(self, session, exitstatus):
    with open(self.path, "w") as f:
      json.dump({
        "exitstatus": int(exitstatus),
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
    config.pluginmanager.register(Recorder(path), "watteva-gate-recorder")
