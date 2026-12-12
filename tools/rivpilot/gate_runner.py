"""Child runner for tools/rivpilot/gates.py: pytest.main(), a completion marker, and late errors.

Two things end a run after every pytest hook has returned, where no plugin can see them:

- pytest's own cleanup (config.add_cleanup callbacks) runs after pytest_unconfigure. An exception or
  os._exit there could leave a process exit status equal to a normal run's. The marker named by
  RIVPILOT_GATE_DONE carries the status pytest.main() returned and is written from this module's own
  atexit handler, registered before pytest is even imported so that it runs after every atexit
  callback registered later (atexit runs them last-registered first). The gate requires it, and its
  status must match the process's. Nothing that ends the interpreter early, from any hook, cleanup
  or later atexit callback, can leave the marker behind.
- Interpreter shutdown: an atexit callback that raises, an exception in a __del__, or an unhandled
  exception in a thread, is only printed by Python ("Exception ignored in ...") and does not change
  the exit status. This module installs sys.unraisablehook and threading.excepthook (before pytest,
  and again after pytest.main() returned) that append each such error, as it happens, to the file
  named in RIVPILOT_GATE_LATE_ERRORS, and then call the previous hook so the log still shows it. The
  gate rejects a run whose file has an entry. gates.py disables pytest's own unraisableexception and
  threadexception plugins for these runs: they would replace these hooks for the whole run and turn
  such errors into warnings (collected at the next test phase, or at unconfigure for those raised in
  session hooks), which fail nothing. With them off, every such error at any point of the run,
  during a test, in a session hook, in cleanup or at shutdown, reaches these hooks.

The last of those errors come while the interpreter clears its modules: a destructor of an object a
module still holds (a conftest's module-level resource) runs after module and builtin names are
gone, so a hook that looked up `open` or `json` then would itself fail and record nothing. The
file is therefore opened once at startup and the hooks keep everything they call as bound values:
they write with os.write on that descriptor and need no name lookup at all. If describing the error
still fails, a fixed entry is written instead. Independently of this module, the gate rejects a run
whose log holds the interpreter's own "Exception ignored ..." report, which Python prints for every
such error whether or not the hook could run.
"""
import atexit
import gc
import json
import os
import sys
import threading

MARKER_ENV = "RIVPILOT_GATE_DONE"
LATE_ERRORS_ENV = "RIVPILOT_GATE_LATE_ERRORS"

state = {"returncode": None}  # set only when pytest.main() returned


def write_marker():
  marker = os.environ.get(MARKER_ENV)
  if marker and state["returncode"] is not None:
    with open(marker, "w") as f:
      json.dump({"returncode": state["returncode"]}, f)


def open_late_errors():
  """The descriptor of the late-errors file, opened once so that no hook needs `open` later."""
  path = os.environ.get(LATE_ERRORS_ENV)
  return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644) if path else None


def make_recorder(fd, write=os.write, dumps=json.dumps, attr=getattr, text=str):
  """record(kind, exc_type, exc_value, where): one JSON line on fd. Everything it calls is bound here,
  at startup, because interpreter teardown clears module and builtin names before the last
  destructors run; a failure to describe the error still writes an entry."""

  def record(kind, exc_type, exc_value, where):
    if fd is None:
      return
    try:
      line = dumps({"kind": kind, "type": attr(exc_type, "__name__", text(exc_type)), "message": text(exc_value), "where": where})
    except BaseException:  # the json module or the error's own __str__ is already torn down
      line = '{"kind": "' + kind + '", "type": "unknown", "message": "an error the runner could not describe ' \
        + '(the interpreter was shutting down)", "where": "interpreter teardown"}'
    write(fd, (line + "\n").encode())

  return record


def install_hooks(record):
  previous_unraisable = sys.unraisablehook
  previous_thread = threading.excepthook

  def unraisable_hook(unraisable, record=record, previous=previous_unraisable):  # bound: no name lookups at teardown
    record("unraisable", unraisable.exc_type, unraisable.exc_value,
           f"{unraisable.err_msg or 'Exception ignored in'}: {unraisable.object!r}")
    previous(unraisable)

  def thread_hook(args, record=record, previous=previous_thread, attr=getattr):
    record("thread", args.exc_type, args.exc_value, f"thread {attr(args.thread, 'name', '?')}")
    previous(args)

  if getattr(sys.unraisablehook, "rivpilot", False) is not True:
    unraisable_hook.rivpilot = True
    sys.unraisablehook = unraisable_hook
  if getattr(threading.excepthook, "rivpilot", False) is not True:
    thread_hook.rivpilot = True
    threading.excepthook = thread_hook


def main(argv):
  atexit.register(write_marker)  # first registered, so last run: after every callback pytest or a plugin adds
  record = make_recorder(open_late_errors())
  install_hooks(record)
  import pytest  # after the atexit registration, so nothing it imports registers a callback that runs after ours
  code = int(pytest.main(argv))
  state["returncode"] = code  # reached only when pytest.main returned: every hook and every config cleanup is done
  install_hooks(record)  # in case anything replaced the hooks during the run: ours must see the shutdown
  gc.collect()  # run finalizers of cyclic garbage now, under our hooks, instead of at interpreter teardown
  return code


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
