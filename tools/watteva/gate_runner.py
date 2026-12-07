"""Child runner for tools/watteva/gates.py: pytest.main(), then a completion marker.

pytest's own cleanup (config.add_cleanup callbacks) runs after pytest_unconfigure, outside every hook,
so an exception or os._exit there escapes every in-process hook and could leave a process exit status
equal to a normal run's. The marker named by WATTEVA_GATE_DONE is written only after pytest.main()
returned, which is after that cleanup, with the status it returned; the gate requires it besides the
plugin's results, and both must agree with the process exit status. Nothing that ends the interpreter
early, from any hook or cleanup, can leave the marker behind.
"""
import json
import os
import sys

import pytest

MARKER_ENV = "WATTEVA_GATE_DONE"


def main(argv):
  marker = os.environ.get(MARKER_ENV)
  code = int(pytest.main(argv))
  if marker:  # reached only when pytest.main returned: every hook and every config cleanup is done
    with open(marker, "w") as f:
      json.dump({"returncode": code}, f)
  return code


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
