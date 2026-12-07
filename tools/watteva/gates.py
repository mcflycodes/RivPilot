#!/usr/bin/env python3
"""Verification gates for the watteva fork that run on a build host without a scons build.

  uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/watteva/gates.py [--base REF] [--no-selftest]

Gates, in order (all must pass):
  ruff      ruff check on Python files changed since REF (default: merge-base with upstream/dev-a-src),
            untracked new ones included
  patches   tools/watteva/tests: the collected tests are exactly gate-inventory.json "patch_tests",
            and every one of them passes (no failure, error, skip, xfail, or failing subtest)
  upstream  upstream tests for the code the fork touches: every module in "upstream_modules" is
            collected with exactly its listed test count, no unlisted test module exists in those
            folders, every test passes except the "expected_failures", and each of those fails only
            by an AssertionError on its listed line (an error or an unexpected pass fails the gate)
  selftest  gate_selftest.py: copies of the tree with injected faults (a renamed test file, all tests
            skipped, an error in place of an expected assertion failure, an interrupted run, a run
            killed before it finished, a lost patch) must each fail these gates

Tests run under pytest (unittest and pytest styles) with tools/watteva/gate_plugin.py writing
structured results; a run counts only if pytest finished normally (exit status 0 or 1, results
written, status matching the process's). Modules that need code this host cannot build are left out
by name in NEEDS_SCONS. `--print-inventory` prints what is collected now, for updating the inventory
after an upstream merge (an inventory change needs review like a code change).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = "tools/watteva/gate-inventory.json"
PATCH_TESTS = "tools/watteva/tests"
UPSTREAM_DIRS = [
  "openpilot/selfdrive/monitoring",
  "openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/tests",
  "openpilot/sunnypilot/selfdrive/controls/lib/tests",
  "openpilot/selfdrive/controls/tests",
]
NEEDS_SCONS = {
  "openpilot/sunnypilot/selfdrive/controls/lib/tests/test_model_controls_speed.py": "acados MPC solver (scons)",
  "openpilot/selfdrive/controls/tests/test_following_distance.py": "acados MPC solver (scons)",
  "openpilot/selfdrive/controls/tests/test_leads.py": "VisionIPC via process_replay (scons)",
}
PYTEST_MIN_MAJOR = 9  # unittest subTest results are reported per subtest from pytest 9 on
EXIT_NAMES = {0: "ok", 1: "tests failed", 2: "interrupted", 3: "internal error", 4: "usage error", 5: "no tests collected"}


class Run:
  """One pytest run: process status, structured results (None if never written) and the console log."""

  def __init__(self, returncode, results, log_path):
    self.returncode = returncode
    self.results = results
    self.log_path = log_path

  def problems(self):
    if self.results is None:
      return [f"pytest exited {self.returncode} without writing results: it crashed or was killed before finishing"]
    out = []
    if self.results["exitstatus"] != self.returncode:
      out.append(f"pytest reported status {self.results['exitstatus']} but the process exited {self.returncode}")
    if self.returncode not in (0, 1):
      out.append(f"pytest exit status {self.returncode} ({EXIT_NAMES.get(self.returncode, 'unknown')}): the run did not complete normally")
    for err in self.results["collect_errors"]:
      out.append(f"collection error in {err['nodeid'] or '<session>'}: {err['longrepr'].strip().splitlines()[-1]}")
    return out

  def status(self, nodeid):
    """'passed', 'assertion' (failed only by AssertionErrors in the test body), 'error', 'skipped' or 'not run'."""
    reports = [r for r in self.results["reports"] if r["nodeid"] == nodeid]
    if not any(r["when"] == "call" for r in reports):
      return "skipped" if any(r["outcome"] == "skipped" for r in reports) else "not run"
    if any(r["outcome"] == "skipped" or r["xfail"] for r in reports):
      return "skipped"
    failed = [r for r in reports if r["outcome"] == "failed"]
    if not failed:
      return "passed"
    if all(r["when"] == "call" and r["is_assertion"] for r in failed):
      return "assertion"
    return "error"

  def failing_lines(self, nodeid):
    return [r["failing_line"] for r in self.results["reports"] if r["nodeid"] == nodeid and r["outcome"] == "failed"]

  def describe(self, nodeid):
    for r in self.results["reports"]:
      if r["nodeid"] == nodeid and r["outcome"] != "passed":
        sub = f" subtest {r['subtest_context']}" if r["subtest"] else ""
        return f"{r['when']}{sub}: {r['outcome']} {r['exc_type']} at `{r['failing_line']}`"
    return ""


def run_pytest(root, targets, workdir):
  workdir = Path(workdir)
  workdir.mkdir(parents=True, exist_ok=True)
  results_path = workdir / "results.json"
  log_path = workdir / "pytest.log"
  results_path.unlink(missing_ok=True)
  cmd = [sys.executable, "-m", "pytest", f"--rootdir={root}", "-p", "no:cacheprovider",
         "-p", "tools.watteva.tests.host_env", "-p", "tools.watteva.gate_plugin",
         "-o", "xfail_strict=true", "-o", "addopts=", "-q", *targets]
  env = {**os.environ, "WATTEVA_GATE_RESULTS": str(results_path), "PYTHONDONTWRITEBYTECODE": "1"}
  with open(log_path, "w") as log:
    proc = subprocess.run(cmd, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
  results = json.loads(results_path.read_text()) if results_path.exists() else None
  return Run(proc.returncode, results, log_path)


def load_inventory(root):
  return json.loads((Path(root) / INVENTORY).read_text())


def check_patches(root, workdir):
  """Returns (problems, summary)."""
  required = load_inventory(root)["patch_tests"]
  run = run_pytest(root, [PATCH_TESTS], workdir)
  problems = run.problems()
  if run.results is None:
    return problems, "no results"
  collected = set(run.results["collected"])
  for nodeid in required:
    if nodeid not in collected:
      problems.append(f"required patch test missing (renamed, removed or not collected): {nodeid}")
    elif (st := run.status(nodeid)) != "passed":
      label = "failed" if st == "assertion" else st
      problems.append(f"required patch test {label}: {nodeid} ({run.describe(nodeid)})")
  for nodeid in sorted(collected - set(required)):
    problems.append(f"patch test not in the inventory (add it to {INVENTORY}): {nodeid}")
  if run.returncode != 0 and not problems:
    problems.append(f"pytest exit status {run.returncode} with no failing test identified")
  n_pass = sum(run.status(n) == "passed" for n in required if n in collected)
  return problems, f"{n_pass}/{len(required)} required patch tests passed, {len(collected)} collected"


def upstream_modules_on_disk(root):
  found = set()
  for d in UPSTREAM_DIRS:
    for path in (Path(root) / d).glob("test_*.py"):
      found.add(str(path.relative_to(root)))
  return found - set(NEEDS_SCONS)


def check_upstream(root, workdir):
  inventory = load_inventory(root)
  expected = inventory["expected_failures"]
  listed = set(inventory["upstream_modules"])
  on_disk = upstream_modules_on_disk(root)
  problems = [f"upstream test module not in the inventory (add it, or to NEEDS_SCONS with a reason): {m}"
              for m in sorted(on_disk - listed)]
  problems += [f"inventory module not found: {m}" for m in sorted(listed - on_disk)]
  run = run_pytest(root, sorted(listed & on_disk), workdir)
  problems += run.problems()
  if run.results is None:
    return problems, "no results"
  collected = run.results["collected"]
  counts = {}
  for nodeid in collected:
    module = nodeid.split("::")[0]
    counts[module] = counts.get(module, 0) + 1
  for module, want in sorted(inventory["upstream_modules"].items()):
    if counts.get(module, 0) != want:
      problems.append(f"{module}: collected {counts.get(module, 0)} tests, inventory says {want}")
  for module in sorted(set(counts) - listed):
    problems.append(f"collected tests from a module not in the inventory: {module}")
  failed_as_expected = 0
  for nodeid in collected:
    st = run.status(nodeid)
    if nodeid in expected:
      line = expected[nodeid]["failing_line"]
      if st == "passed":
        problems.append(f"EXPECTED FAILURE now passes, so patch {expected[nodeid]['patch']} may be lost: {nodeid}")
      elif st != "assertion":
        problems.append(f"expected failure is {st}, not an assertion failure: {nodeid} ({run.describe(nodeid)})")
      elif not all(line in got for got in run.failing_lines(nodeid)):
        problems.append(f"expected failure failed on another line: {nodeid}: got {run.failing_lines(nodeid)}, want `{line}`")
      else:
        failed_as_expected += 1
    elif st != "passed":
      label = "failure" if st == "assertion" else st
      problems.append(f"NEW {label.upper()}: {nodeid} ({run.describe(nodeid)})")
  for nodeid in sorted(set(expected) - set(collected)):
    problems.append(f"expected failure not collected: {nodeid}")
  passed = sum(run.status(n) == "passed" for n in collected)
  summary = f"{len(collected)} collected in {len(counts)} modules, {passed} passed, "
  summary += f"{failed_as_expected}/{len(expected)} expected assertion failures"
  return problems, summary


def check_ruff(root, base):
  diff = subprocess.run(["git", "diff", "--name-only", "--diff-filter=d", base, "--", "*.py"],
                        cwd=root, capture_output=True, text=True)
  if diff.returncode != 0:
    return [f"git diff against {base} failed: {diff.stderr.strip()}"], "not run"
  untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", "*.py"],
                             cwd=root, capture_output=True, text=True)
  if untracked.returncode != 0:
    return [f"git ls-files failed: {untracked.stderr.strip()}"], "not run"
  files = sorted(set(diff.stdout.split()) | set(untracked.stdout.split()))
  if not files:
    return [], "no changed Python files"
  out = subprocess.run([sys.executable, "-m", "ruff", "check", *files], cwd=root, capture_output=True, text=True)
  problems = [] if out.returncode == 0 else [(out.stdout or out.stderr).strip()]
  return problems, f"{len(files)} changed file(s)"


def print_inventory(root):
  with tempfile.TemporaryDirectory() as work:
    patch = run_pytest(root, [PATCH_TESTS], Path(work, "patches"))
    upstream = run_pytest(root, sorted(upstream_modules_on_disk(root)), Path(work, "upstream"))
  for run in (patch, upstream):
    for p in run.problems():
      print(f"WARNING {p}", file=sys.stderr)
  counts = {}
  for nodeid in upstream.results["collected"] if upstream.results else []:
    counts[nodeid.split("::")[0]] = counts.get(nodeid.split("::")[0], 0) + 1
  print(json.dumps({"patch_tests": patch.results["collected"] if patch.results else [],
                    "upstream_modules": dict(sorted(counts.items()))}, indent=2))


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--base", help="ref to diff against for ruff (default: merge-base with upstream/dev-a-src)")
  parser.add_argument("--no-selftest", action="store_true", help="skip the gate self-tests")
  parser.add_argument("--print-inventory", action="store_true", help="print what is collected now and exit")
  args = parser.parse_args()

  import pytest
  if int(pytest.__version__.split(".")[0]) < PYTEST_MIN_MAJOR:
    sys.exit(f"pytest {pytest.__version__} is too old; run with --with pytest==9.2.0")
  if args.print_inventory:
    print_inventory(ROOT)
    return

  base = args.base or subprocess.run(["git", "merge-base", "HEAD", "upstream/dev-a-src"], cwd=ROOT,
                                     capture_output=True, text=True).stdout.strip()
  if not base:
    sys.exit("no --base given and no merge-base with upstream/dev-a-src")

  work = tempfile.mkdtemp(prefix="watteva-gates-")
  gates = [("ruff", lambda: check_ruff(ROOT, base)),
           ("patches", lambda: check_patches(ROOT, Path(work, "patches"))),
           ("upstream", lambda: check_upstream(ROOT, Path(work, "upstream")))]
  if not args.no_selftest:
    from tools.watteva.gate_selftest import run_selftests
    gates.append(("selftest", lambda: run_selftests(ROOT, Path(work, "selftest"))))
  verdicts = {}
  for name, gate in gates:
    print(f"\n== gate: {name}", flush=True)
    problems, summary = gate()
    for p in problems:
      print(f"  FAIL {p}")
    print(f"{name}: {summary}", flush=True)
    verdicts[name] = not problems
  print("\n" + "  ".join(f"{name} {'PASS' if ok else 'FAIL'}" for name, ok in verdicts.items()))
  if all(verdicts.values()):
    shutil.rmtree(work)
  else:
    print(f"pytest logs and results kept in {work}")
  sys.exit(0 if all(verdicts.values()) else 1)


if __name__ == "__main__":
  sys.path.insert(0, str(ROOT))
  main()
