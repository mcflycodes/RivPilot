"""Child runner for tools/watteva/gates.py: pytest.main(), a completion marker, and late errors.

Two things end a run after every pytest hook has returned, where no plugin can see them:

- pytest's own cleanup (config.add_cleanup callbacks) runs after pytest_unconfigure. An exception or
  os._exit there could leave a process exit status equal to a normal run's. The marker named by
  WATTEVA_GATE_DONE carries the status pytest.main() returned and is written from this module's own
  atexit handler, registered before pytest is even imported so that it runs after every atexit
  callback registered later (atexit runs them last-registered first). The gate requires it, and its
  status must match the process's. Nothing that ends the interpreter early, from any hook, cleanup
  or later atexit callback, can leave the marker behind.
- Interpreter shutdown: an atexit callback that raises, an exception in a __del__, or an unhandled
  exception in a thread, is only printed by Python ("Exception ignored in ...") and does not change
  the exit status. This module installs sys.unraisablehook and threading.excepthook (before pytest,
  and again after pytest.main() returned) that append each such error, as it happens, to the file
  named in WATTEVA_GATE_LATE_ERRORS, and then call the previous hook so the log still shows it. The
  gate rejects a run whose file has an entry. gates.py disables pytest's own unraisableexception and
  threadexception plugins for these runs: they would replace these hooks for the whole run and turn
  such errors into warnings (collected at the next test phase, or at unconfigure for those raised in
  session hooks), which fail nothing. With them off, every such error at any point of the run,
  during a test, in a session hook, in cleanup or at shutdown, reaches these hooks.
"""
import atexit
import gc
import json
import os
import sys
import threading

MARKER_ENV = "WATTEVA_GATE_DONE"
LATE_ERRORS_ENV = "WATTEVA_GATE_LATE_ERRORS"

state = {"returncode": None}  # set only when pytest.main() returned


def write_marker():
  marker = os.environ.get(MARKER_ENV)
  if marker and state["returncode"] is not None:
    with open(marker, "w") as f:
      json.dump({"returncode": state["returncode"]}, f)


def record_late_error(kind, exc_type, exc_value, where):
  path = os.environ.get(LATE_ERRORS_ENV)
  if path:
    with open(path, "a") as f:
      f.write(json.dumps({"kind": kind, "type": getattr(exc_type, "__name__", str(exc_type)),
                          "message": str(exc_value), "where": where}) + "\n")


def install_hooks():
  previous_unraisable = sys.unraisablehook
  previous_thread = threading.excepthook

  def unraisable_hook(unraisable):
    record_late_error("unraisable", unraisable.exc_type, unraisable.exc_value,
                      f"{unraisable.err_msg or 'Exception ignored in'}: {unraisable.object!r}")
    previous_unraisable(unraisable)

  def thread_hook(args):
    record_late_error("thread", args.exc_type, args.exc_value, f"thread {getattr(args.thread, 'name', '?')}")
    previous_thread(args)

  if getattr(sys.unraisablehook, "watteva", False) is not True:
    unraisable_hook.watteva = True
    sys.unraisablehook = unraisable_hook
  if getattr(threading.excepthook, "watteva", False) is not True:
    thread_hook.watteva = True
    threading.excepthook = thread_hook


def main(argv):
  atexit.register(write_marker)  # first registered, so last run: after every callback pytest or a plugin adds
  install_hooks()
  import pytest  # after the atexit registration, so nothing it imports registers a callback that runs after ours
  code = int(pytest.main(argv))
  state["returncode"] = code  # reached only when pytest.main returned: every hook and every config cleanup is done
  install_hooks()  # in case anything replaced the hooks during the run: ours must see the shutdown
  gc.collect()  # run finalizers of cyclic garbage now, under our hooks, instead of at interpreter teardown
  return code


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
