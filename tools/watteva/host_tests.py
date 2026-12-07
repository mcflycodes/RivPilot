#!/usr/bin/env python3
"""Run repo tests on a build host that has not run scons (no compiled msgq or libparams_c).

Loads tools/watteva/tests/host_env.py (stand-ins only where the compiled pieces are missing), then
hands the arguments to the repo's own runner, tools/test_runner.py, whose workers fork from here
and inherit the stand-ins. Example:

  .venv/bin/python tools/watteva/host_tests.py tools/watteva/tests
"""
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import tools.watteva.tests.host_env  # noqa: F401

sys.argv = [str(ROOT / "tools/test_runner.py"), *sys.argv[1:]]
runpy.run_path(sys.argv[0], run_name="__main__")
