"""Run the RivPilot suites. An empty, reduced or skipped suite cannot certify the tools."""
import os
import sys
import time
import unittest
from collections import Counter
from importlib import import_module
from pathlib import Path

from tools import test_runner

TESTS = "tools/rivpilot/tests/"
GATE = TESTS + "test_build_gate.py"
CODEGEN = TESTS + "test_locationd_codegen.py"
PARITY = TESTS + "test_locationd_parity.py"
MINIMUMS = {
  TESTS + "test_check_models_offroad.py": 5,
  TESTS + "test_check_workflows.py": 11,
  TESTS + "test_qcom_pickle_compare.py": 6,
  TESTS + "test_transition_coverage.py": 13,
  TESTS + "test_trial_manifest.py": 13,
  TESTS + "test_tool_checks.py": 10,
  "openpilot/system/ui/lib/tests/test_rivpilot_brand.py": 34,
}


# These features can land separately during the transition. Require each suite
# from its implementation as well as its test file, so deleting the latter fails.
def inventory(root: Path) -> dict[str, int]:
  files = {str(path.relative_to(root)) for path in (root / "tools/rivpilot").rglob("test_*.py")}
  required = MINIMUMS.copy()
  if GATE in files or (root / "tools/rivpilot/gate").exists() or (root / "docs/RIVPILOT_BUILD_GATE.md").exists():
    required[GATE] = 801
  if PARITY in files or (root / "tools/rivpilot/locationd_parity.py").exists() or (root / ".github/workflows/locationd-parity.yaml").exists():
    required[PARITY] = 4
  if CODEGEN in files or PARITY in required or "PYTHONHASHSEED" in (root / "openpilot/selfdrive/locationd/SConscript").read_text():
    required[CODEGEN] = 3
  for path in files:
    required.setdefault(path, 1)
  missing = sorted(path for path in required if not (root / path).is_file())
  if missing:
    raise ValueError(f"Missing tool suites: {missing}")
  return required


def run_suite(suite: unittest.TestSuite, minimum: int) -> bool:
  collected = suite.countTestCases()
  if collected < minimum:
    print(f"Expected at least {minimum} cases, collected {collected}", file=sys.stderr)
    return False
  result = unittest.TextTestRunner(verbosity=2).run(suite)
  if result.skipped or result.expectedFailures or result.testsRun != collected:
    print("Every collected tool case must run and pass", file=sys.stderr)
    return False
  return result.wasSuccessful()


def passed_all(ids: list[str], records: list[dict]) -> bool:
  return len(set(ids)) == len(ids) and Counter(ids) == Counter(r["id"] for r in records) and all(r["status"] == "passed" for r in records)


def run_gate(suite: unittest.TestSuite, minimum: int) -> bool:
  tests = list(test_runner.flatten(suite))
  ids = [test.id() for test in tests]
  classes = Counter(type(test).__name__ for test in tests)
  if os.environ.get("RIVPILOT_GATE_PUBLIC_SEGMENT") != "1" or len(ids) < minimum:
    print(f"Require public replay enabled and at least {minimum} gate cases, collected {len(ids)}", file=sys.stderr)
    return False
  for name, count in (("TestPublicSegment", 3), ("TestEachReplayInItsOwnSandbox", 11)):
    if classes[name] < count:
      print(f"Expected at least {count} {name} cases, collected {classes[name]}", file=sys.stderr)
      return False
  # Keep class fixtures together, especially the public replay. The ordinary
  # test runner permits skips, so verify every result against the original IDs.
  started = time.monotonic()
  records = []
  for batch in test_runner.run_parallel(test_runner.make_batches(tests), 4, "default", True):
    records.extend(batch)
    for item in batch:
      print(item["status"], item["id"], flush=True)
  test_runner.report(records, [], 10, time.monotonic() - started)
  if not passed_all(ids, records):
    print("Every collected gate case must run exactly once and pass", file=sys.stderr)
    return False
  return True


def main() -> int:
  for path, minimum in sorted(inventory(Path.cwd()).items()):
    print(f"Running {path} (minimum {minimum})", file=sys.stderr)
    module = ".".join(Path(path).with_suffix("").parts)
    suite = unittest.defaultTestLoader.loadTestsFromModule(import_module(module))
    run = run_gate if path == GATE else run_suite
    if not run(suite, minimum):
      return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
