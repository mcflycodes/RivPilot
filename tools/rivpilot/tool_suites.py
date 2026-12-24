"""Run the offline RivPilot suites. An empty or skipped suite cannot certify the tools."""
import sys
from importlib import import_module
import unittest
from pathlib import Path

# Minimum collected cases per module. Include newly added tool suites automatically.
MINIMUMS = {
  "tools/rivpilot/tests/test_check_models_offroad.py": 5,
  "tools/rivpilot/tests/test_check_workflows.py": 11,
  "tools/rivpilot/tests/test_qcom_pickle_compare.py": 6,
  "tools/rivpilot/tests/test_transition_coverage.py": 13,
  "tools/rivpilot/tests/test_trial_manifest.py": 13,
  "tools/rivpilot/tests/test_tool_checks.py": 7,
  "openpilot/system/ui/lib/tests/test_rivpilot_brand.py": 34,
}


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


def main() -> int:
  files = set(MINIMUMS) | {str(path) for path in Path("tools/rivpilot").rglob("test_*.py")}
  for path in sorted(files):
    print(f"Running {path}", file=sys.stderr)
    module = ".".join(Path(path).with_suffix("").parts)
    suite = unittest.defaultTestLoader.loadTestsFromModule(import_module(module))
    if not run_suite(suite, MINIMUMS.get(path, 1)):
      return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
