#!/usr/bin/env python3
"""Verification gates for the watteva fork that run on a build host without a scons build.

  uv run --no-sync --with pytest --with pycryptodome python tools/watteva/gates.py [--base REF]

Gates, in order (all must pass):
  ruff      ruff check on Python files changed since REF (default: merge-base with upstream/dev-a-src)
  patches   the fork's own tests, tools/watteva/tests: every test passes
  upstream  upstream tests for the code the fork touches (driver monitoring, Speed Limit Assist,
            sunnypilot longitudinal planner and controls): the failing set equals
            tools/watteva/expected-upstream-failures.txt exactly

Test modules that need compiled code this host cannot build (acados MPC solver, VisionIPC) are
skipped by name in NEEDS_SCONS and reported. A scons build is not a gate here: see README.md.
Exit status 0 when every gate passes.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST_TESTS = ROOT / "tools/watteva/host_tests.py"
EXPECTED = ROOT / "tools/watteva/expected-upstream-failures.txt"

UPSTREAM_TARGETS = [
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
RESULT_RE = re.compile(r"^(\S+) (\S+) [0-9.]+s$")
FAILED_MARKS = {"F", "E", "X"}  # failed, error, unexpectedly passed (see tools/test_runner.py)


def run(cmd):
  print("$ " + " ".join(str(c) for c in cmd), flush=True)
  return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)


def run_tests(targets):
  """Run targets through the repo runner; returns ({test id: mark}, collection error count, output)."""
  out = run([sys.executable, HOST_TESTS, "-v", "--durations", "0", *targets])
  text = out.stdout + out.stderr
  results = {}
  for line in text.splitlines():
    m = RESULT_RE.match(line.strip())
    if m:
      results[m.group(2)] = m.group(1)
  summary = text.strip().splitlines()[-1] if text.strip() else "no output"
  errors = int(m.group(1)) if (m := re.search(r"(\d+) collection errors?", summary)) else 0
  return results, errors, text, summary


def gate_ruff(base):
  files = run(["git", "diff", "--name-only", "--diff-filter=d", base, "--", "*.py"]).stdout.split()
  if not files:
    print("ruff: no changed Python files")
    return True
  out = run([sys.executable, "-m", "ruff", "check", *files])
  print(out.stdout.strip() or out.stderr.strip())
  print(f"ruff: {len(files)} changed file(s)")
  return out.returncode == 0


def gate_patches():
  results, errors, text, summary = run_tests(["tools/watteva/tests"])
  bad = sorted(t for t, mark in results.items() if mark in FAILED_MARKS)
  ok = bool(results) and not bad and not errors
  if not ok:
    print(text)
  print(f"patches: {summary}")
  return ok


def gate_upstream():
  targets = []
  for target in UPSTREAM_TARGETS:
    for path in sorted((ROOT / target).glob("test_*.py")):
      rel = str(path.relative_to(ROOT))
      if rel in NEEDS_SCONS:
        print(f"skip {rel}: needs {NEEDS_SCONS[rel]}")
      else:
        targets.append(rel)
  expected = {line.split("#")[0].strip() for line in EXPECTED.read_text().splitlines()} - {""}
  results, errors, text, summary = run_tests(targets)
  failing = {t for t, mark in results.items() if mark in FAILED_MARKS}
  new = sorted(failing - expected)
  lost = sorted(expected - failing)
  for t in new:
    print(f"NEW FAILURE (regression, or a change that needs an expected-failures entry): {t}")
  for t in lost:
    state = "did not run" if t not in results else "now passes"
    print(f"EXPECTED FAILURE {state} (a patch may have been lost): {t}")
  if errors or new:
    print(text)
  print(f"upstream: {summary}; {len(failing & expected)}/{len(expected)} expected failures, {len(new)} new")
  return not new and not lost and not errors and bool(results)


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--base", help="ref to diff against for ruff (default: merge-base with upstream/dev-a-src)")
  args = parser.parse_args()
  base = args.base or run(["git", "merge-base", "HEAD", "upstream/dev-a-src"]).stdout.strip()
  if not base:
    sys.exit("no --base given and no merge-base with upstream/dev-a-src")

  results = {}
  for name, gate in (("ruff", lambda: gate_ruff(base)), ("patches", gate_patches), ("upstream", gate_upstream)):
    print(f"\n== gate: {name}", flush=True)
    results[name] = gate()
  print("\n" + "  ".join(f"{name} {'PASS' if ok else 'FAIL'}" for name, ok in results.items()))
  sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
  main()
