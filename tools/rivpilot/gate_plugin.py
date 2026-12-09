"""pytest plugin used by tools/rivpilot/gates.py: writes structured results, apart from the console log.

Loaded with `-p tools.rivpilot.gate_plugin`; active only when RIVPILOT_GATE_RESULTS names the JSON file
to write. Records every collected test, collection errors, and one entry per test report (setup, call,
teardown, and each unittest subTest) with its outcome, the exception type of a failure, and the source
line and file:line it failed on. It also records how the run ended: whether the test loop finished,
and any interruption (KeyboardInterrupt, pytest.exit, a stop request), whatever exit status it chose.

How the end of the run is observed: the recorder installs pluggy hook-call monitoring, which wraps
the hook executor itself, so its `after` callback runs once the whole call of pytest_sessionfinish and
of pytest_unconfigure has returned or raised, outside every implementation and wrapper whatever their
registration order or style (a wrapper registered during the test loop or during sessionfinish is
included). A pytest.exit or exception from any of them is recorded as an interruption (pytest itself
swallows a sessionfinish exit and keeps the exit status, so the process status cannot show it). A
monitor added after the recorder's would run outside it, so every callback also checks that pluggy's
hook executor is still the one our monitoring left, and records any change as an interruption. The
results are written provisionally after sessionfinish and finally after unconfigure, with "finalized"
true only when both completed. gate_runner.py adds a completion marker written at interpreter exit,
after pytest.main() returned, past pytest's own cleanup callbacks, which no hook can observe, and a
file of errors that reached the interpreter (atexit callbacks raising, unraisable and thread
exceptions). A run that died before the end leaves no results or no marker, and the gate rejects it.

Threat model (same as tools/rivpilot/README.md): this guards against accidental false-green runs from
reviewed code: tests skipped, not collected or erroring, crashes, aborts, interruptions, cleanup
failures and partial runs. It does not claim to defend against deliberately adversarial code running
inside the test process, which can forge anything the process writes; that is covered by code review,
with the harness manifest tripwire in gates.py making every change to this harness visible.
"""
import json
import os
import re
from pathlib import Path

import pytest

RESULTS_ENV = "RIVPILOT_GATE_RESULTS"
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
    self.exitstatus = None  # pytest's own, as handed to pytest_sessionfinish
    self.finalized = False  # every sessionfinish and unconfigure hook returned normally
    self.aborted = False
    self.pluginmanager = None
    self.executor = None  # pluggy's hook executor as left by our monitoring: a later monitor replaces it

  def install(self, pluginmanager):
    pluginmanager.add_hookcall_monitoring(self.before_hook, self.after_hook)
    self.pluginmanager = pluginmanager
    self.executor = pluginmanager._inner_hookexec

  def before_hook(self, hook_name, hook_impls, kwargs):
    pass

  def after_hook(self, outcome, hook_name, hook_impls, kwargs):
    """After the whole call of a hook: every implementation and wrapper, in any registration order."""
    if self.pluginmanager._inner_hookexec is not self.executor and not self.aborted:
      # a monitor added after ours runs outside it: an abort from its callbacks (pluggy lets them
      # raise) would reach pytest without passing here. Sticky: it is checked on every hook call,
      # so the first call after the change records it, whether or not the monitor is removed later.
      self.aborted = True
      self.interruptions.append("a hook-call monitor was added after the recorder's (the hook executor changed), so a later "
                                + "abort could run outside the recorder: unsupported")
    name = getattr(hook_name, "name", hook_name)
    if name not in ("pytest_sessionfinish", "pytest_unconfigure"):
      return
    if name == "pytest_sessionfinish":
      self.exitstatus = int(kwargs["exitstatus"])
    exc = outcome.exception
    if exc is not None:
      self.aborted = True
      self.interruptions.append(f"{name} aborted by {describe_abort(exc)}")
    if name == "pytest_unconfigure":
      self.finalized = not self.aborted
    self.write()  # provisional after sessionfinish (finalized false), final after unconfigure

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
    exc_type = getattr(report, "rivpilot_exc_type", "")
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
      "is_assertion": bool(getattr(report, "rivpilot_is_assertion", False)),
      "message": message,
      "failing_line": (site_line or failing_line(text)) if report.failed else "",
      "failing_location": site_loc if report.failed else "",
    })

  def write(self):
    with open(self.path, "w") as f:
      json.dump({
        "exitstatus": self.exitstatus,
        "finalized": self.finalized,
        "loop_finished": self.loop_finished,
        "interruptions": self.interruptions,
        "collected": self.collected,
        "collect_errors": self.collect_errors,
        "reports": self.reports,
      }, f, indent=1)


def describe_abort(exc):
  msg = getattr(exc, "msg", None) or str(exc)
  code = getattr(exc, "returncode", None)
  code_text = f" (returncode={code})" if code is not None else ""
  return f"{type(exc).__name__}: {msg}{code_text}"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
  outcome = yield
  report = outcome.get_result()
  if call.excinfo is not None:
    report.rivpilot_exc_type = f"{call.excinfo.type.__module__}.{call.excinfo.type.__qualname__}"
    report.rivpilot_is_assertion = isinstance(call.excinfo.value, AssertionError)


def pytest_configure(config):
  path = os.environ.get(RESULTS_ENV)
  if path:
    recorder = Recorder(path, config.rootpath)
    config.pluginmanager.register(recorder, "rivpilot-gate-recorder")
    recorder.install(config.pluginmanager)
