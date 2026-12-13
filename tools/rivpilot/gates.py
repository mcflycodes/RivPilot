#!/usr/bin/env python3
"""Verification gates for the rivpilot fork that run on a build host without a scons build.

  uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py
    [[--base REF] [--no-selftest] | --selftest-shard INDEX COUNT [--selftest-result PATH]]

Gates, in order (all must pass):
  ruff      ruff check on Python files changed since REF (default: merge-base with upstream/dev-a-src),
            untracked new ones included
  harness   tripwire: everything that shapes the gated pytest runs hashes as
            tools/rivpilot/gate_harness_manifest.txt says: the gate package (every .py in tools/rivpilot,
            the inventory, the tests package's __init__ and host_env, every package __init__ on the
            import path of a -p plugin or the runner), every conftest.py in or above a gated folder,
            every configuration file name pytest itself looks for (pytest's own list) in those folders,
            with pyproject.toml reduced to its [tool.pytest] table, entry-point metadata at the tree
            root, and the plugin closure: the modules named by pytest_plugins, followed transitively,
            and every tree module those files import, followed transitively whatever package it is in
            (the product under test included: a hook or helper the harness reaches is harness wherever
            it sits), each hashed with the package __init__ files on its import path; a pytest11
            plugin the interpreter sees is hashed as its distribution name, version and RECORD plus
            every .py of its top-level package. A pytest_plugins that is not a single top-level
            literal list of names, any other use of that name in a scanned file, a name that cannot
            be resolved without importing it, or a star import, fails the gate. A harness change has
            to be committed in the manifest and shows up in review (`--write-harness-manifest`
            regenerates it); the standalone guard baseline generator is also hashed to pin its base-source hashes
  patches   tools/rivpilot/tests: the collected tests are exactly gate-inventory.json "patch_tests",
            and every one of them passes (no failure, error, skip, xfail, or failing subtest)
  upstream  upstream tests for the code the fork touches: every module in "upstream_modules" is
            collected with exactly its listed test count, no unlisted test module exists in those
            folders, every test passes except the "expected_failures", and each of those fails only
            by an AssertionError whose source line and file:line both equal the listed ones (an error,
            another line or an unexpected pass fails the gate)
  selftest  gate_selftest.py: copies of the tree with injected faults (a renamed test file, all tests
            skipped, an error in place of an expected assertion failure, an interrupted run, pytest.exit
            in the last test's teardown, a run killed before it finished, pytest.exit or an exception
            from a later pytest_sessionfinish or pytest_unconfigure hook or wrapper however late it was
            registered, a config cleanup that raises or exits, an expected assertion extended or
            moved, a lost patch, a harness file added or changed) must each fail these gates

Tests run under pytest (unittest and pytest styles) through tools/rivpilot/gate_runner.py, with
tools/rivpilot/gate_plugin.py writing structured results and the runner a completion marker at
interpreter exit after pytest.main() returned, plus a file of errors that reached the interpreter
(atexit callbacks raising, unraisable and thread exceptions, at any point of the run: pytest's own
unraisableexception and threadexception plugins are disabled for these runs, since they would turn
such errors into warnings that fail nothing); a run counts only if pytest finished normally (exit
status 0 or 1, results and marker written, both agreeing with the process status, no late error, the
test loop finished with no interruption, every session-finish and unconfigure hook returned with no
later hook-call monitor added, and every collected test has a complete setup/call/teardown report).
PYTEST_ADDOPTS and PYTEST_PLUGINS are dropped from the runs' environment, so what runs is what the
tree and the manifest say. Modules that need code this
host cannot build are left out by name in NEEDS_SCONS. `--print-inventory` prints what is collected
now, for updating the inventory after an upstream merge (an inventory change needs review like a
code change).

Threat model: the gates defend against accidental false-green runs from reviewed code. They do not
claim to defend against deliberately adversarial code inside the test process, which can forge
anything that process writes; code review covers that, and the harness tripwire makes every change
to the harness visible there.
"""
import argparse
import ast
import configparser
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = "tools/rivpilot/gate-inventory.json"
HARNESS_MANIFEST = "tools/rivpilot/gate_harness_manifest.txt"
GATE_PACKAGE = "tools/rivpilot"
GATE_PLUGINS = ["tools.rivpilot.tests.host_env", "tools.rivpilot.gate_plugin"]  # the -p plugins of every run
GATE_RUNNER = "tools.rivpilot.gate_runner"
# pytest plugins disabled in every run: the cache, and the two that catch unraisable and thread
# exceptions only to report them as warnings; the runner's own hooks see them instead and fail the run
DISABLED_PLUGINS = ["cacheprovider", "unraisableexception", "threadexception"]
# Python's report of an error nothing could handle (a __del__, an atexit callback, sys.unraisablehook itself),
# printed at the start of a line on stderr, which the runs' log captures; "in: <obj>", "in sys.unraisablehook: ...",
# "on calling ctypes callback", "while calling deallocator" (3.13)
IGNORED_REPORT = re.compile(r"^Exception ignored ")
# Standalone subprocess source, pinned as bytes (not a pytest plugin import closure).
BASELINE_GENERATOR = "tools/rivpilot/replay/generate_guard_baseline.py"
HARNESS_FILES = [INVENTORY, "tools/rivpilot/tests/__init__.py", "tools/rivpilot/tests/host_env.py"]
RUN_ENV_DROPPED = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")
PATCH_TESTS = "tools/rivpilot/tests"
UPSTREAM_DIRS = [
  "openpilot/selfdrive/monitoring",
  "openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/tests",
  "openpilot/sunnypilot/selfdrive/controls/lib/tests",
  "openpilot/selfdrive/controls/tests",
]
# Only exercise the Rivian interface in each fault injection. Pin the node so renames fail collection.
CAR_INTERFACES = "openpilot/selfdrive/car/tests/test_car_interfaces.py"
UPSTREAM_FILES = [
  CAR_INTERFACES,
  # Lightweight modeld_v2 modules (no model, no GPU runtime).
  "openpilot/sunnypilot/modeld_v2/tests/test_action_curvature_floor.py",
  "openpilot/sunnypilot/modeld_v2/tests/test_lead_parse_layout.py",
  "openpilot/sunnypilot/modeld_v2/tests/test_parse_model_outputs.py",
  "openpilot/sunnypilot/modeld_v2/tests/test_recurrent_state_buffers.py",
]
NEEDS_SCONS = {
  "openpilot/selfdrive/controls/tests/test_following_distance.py": "acados MPC solver (scons)",
  "openpilot/selfdrive/controls/tests/test_leads.py": "VisionIPC via process_replay (scons)",
}
PYTEST_MIN_MAJOR = 9  # unittest subTest results are reported per subtest from pytest 9 on
EXIT_NAMES = {0: "ok", 1: "tests failed", 2: "interrupted", 3: "internal error", 4: "usage error", 5: "no tests collected"}


class Run:
  """One pytest run: process status, structured results (None if never written), the runner's
  completion marker (None if never written) and the console log."""

  def __init__(self, returncode, results, done, late_errors, log_path, ignored=()):
    self.returncode = returncode
    self.results = results
    self.done = done
    self.late_errors = late_errors
    self.log_path = log_path
    self.ignored = list(ignored)  # the interpreter's own "Exception ignored ..." reports found in the log

  def problems(self):
    if self.results is None:
      return [f"pytest exited {self.returncode} without writing results: it crashed or was killed before finishing"]
    out = []
    if self.done is None:
      out.append(f"pytest exited {self.returncode} without the runner's completion marker: an exception or exit escaped "
                 + "its session cleanup, or the process was killed before pytest.main returned")
    elif self.done.get("returncode") != self.returncode:
      out.append(f"pytest.main returned {self.done.get('returncode')} but the process exited {self.returncode}")
    for err in self.late_errors:
      out.append(f"an error escaped to the interpreter after the tests ({err['kind']}: {err['type']}: {err['message']}; "
                 + f"{err['where']}): the run did not complete normally")
    for line in self.ignored:
      out.append(f"the interpreter reported an error it ignored ({line.strip()[:160]}): the run did not complete normally")
    if self.results["exitstatus"] != self.returncode:
      out.append(f"pytest reported status {self.results['exitstatus']} but the process exited {self.returncode}")
    if self.returncode not in (0, 1):
      out.append(f"pytest exit status {self.returncode} ({EXIT_NAMES.get(self.returncode, 'unknown')}): the run did not complete normally")
    for err in self.results["collect_errors"]:
      out.append(f"collection error in {err['nodeid'] or '<session>'}: {err['longrepr'].strip().splitlines()[-1]}")
    for why in self.results["interruptions"]:
      out.append(f"pytest was interrupted ({why}): the run did not complete normally")
    if not self.results["loop_finished"]:
      out.append("pytest's test loop did not finish: the run did not complete normally")
    if not self.results.get("finalized"):
      out.append("pytest's session-finish and unconfigure hooks did not all return: the run did not complete normally")
    incomplete = self.incomplete()
    if incomplete:
      shown = ", ".join(f"{n} ({p})" for n, p in incomplete[:3])
      more = f" and {len(incomplete) - 3} more" if len(incomplete) > 3 else ""
      out.append(f"{len(incomplete)} collected test(s) lack a complete setup/call/teardown report: {shown}{more}")
    return out

  def incomplete(self):
    """Collected tests whose reports are not exactly one setup, one call (unless setup did not pass)
    and one teardown, with (nodeid, phases seen). Subtest reports are not phases."""
    phases = {n: [] for n in self.results["collected"]}
    setup_passed = {}
    for r in self.results["reports"]:
      if r["nodeid"] in phases and not r["subtest"]:
        phases[r["nodeid"]].append(r["when"])
        if r["when"] == "setup":
          setup_passed[r["nodeid"]] = r["outcome"] == "passed"
    out = []
    for nodeid, seen in phases.items():
      want = ["setup", "call", "teardown"] if setup_passed.get(nodeid, True) else ["setup", "teardown"]
      if seen != want:
        out.append((nodeid, "/".join(seen) or "no reports"))
    return out

  def status(self, nodeid):
    """'passed', 'assertion' (failed only by AssertionErrors in the test body), 'error', 'skipped',
    'incomplete' (setup/call/teardown reports missing or repeated) or 'not run'."""
    if not hasattr(self, "_incomplete"):
      self._incomplete = {n for n, _ in self.incomplete()}
    reports = [r for r in self.results["reports"] if r["nodeid"] == nodeid]
    if not reports:
      return "not run"
    if nodeid in self._incomplete:
      return "incomplete"
    if not any(r["when"] == "call" for r in reports):  # setup did not pass
      if any(r["outcome"] == "failed" for r in reports):
        return "error"
      return "skipped" if any(r["outcome"] == "skipped" for r in reports) else "not run"
    if any(r["outcome"] == "skipped" or r["xfail"] for r in reports):
      return "skipped"
    failed = [r for r in reports if r["outcome"] == "failed"]
    if not failed:
      return "passed"
    if all(r["when"] == "call" and r["is_assertion"] for r in failed):
      return "assertion"
    return "error"

  def failing_sites(self, nodeid):
    """(normalized source line, 'path:lineno') of every failed report of a test."""
    return [(normalize(r["failing_line"]), r["failing_location"])
            for r in self.results["reports"] if r["nodeid"] == nodeid and r["outcome"] == "failed"]

  def describe(self, nodeid):
    for r in self.results["reports"]:
      if r["nodeid"] == nodeid and r["outcome"] != "passed":
        sub = f" subtest {r['subtest_context']}" if r["subtest"] else ""
        return f"{r['when']}{sub}: {r['outcome']} {r['exc_type']} at `{r['failing_line']}`"
    seen = [r["when"] for r in self.results["reports"] if r["nodeid"] == nodeid and not r["subtest"]]
    return "reports: " + ("/".join(seen) or "none")


def normalize(source_line):
  return " ".join(source_line.split())


def run_pytest(root, targets, workdir):
  workdir = Path(workdir)
  workdir.mkdir(parents=True, exist_ok=True)
  results_path = workdir / "results.json"
  done_path = workdir / "done.json"
  late_path = workdir / "late-errors.jsonl"
  log_path = workdir / "pytest.log"
  for path in (results_path, done_path, late_path):
    path.unlink(missing_ok=True)
  cmd = [sys.executable, "-m", GATE_RUNNER, f"--rootdir={root}"]
  for plugin in DISABLED_PLUGINS:
    cmd += ["-p", f"no:{plugin}"]
  for plugin in GATE_PLUGINS:
    cmd += ["-p", plugin]
  cmd += ["-o", "xfail_strict=true", "-o", "addopts=", "-q", *targets]
  env = {k: v for k, v in os.environ.items() if k not in RUN_ENV_DROPPED}
  env.update({"RIVPILOT_GATE_RESULTS": str(results_path), "RIVPILOT_GATE_DONE": str(done_path),
              "RIVPILOT_GATE_LATE_ERRORS": str(late_path), "PYTHONDONTWRITEBYTECODE": "1"})
  with open(log_path, "w") as log:
    proc = subprocess.run(cmd, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
  results = json.loads(results_path.read_text()) if results_path.exists() else None
  done = json.loads(done_path.read_text()) if done_path.exists() else None
  late_errors = [late_error(line) for line in late_path.read_text().splitlines() if line.strip()] if late_path.exists() else []
  # backstop for an error the runner's hooks could not record (or that something replaced them before):
  # Python prints every one of them as "Exception ignored in ...", whatever else happens
  ignored = [line for line in log_path.read_text(errors="replace").splitlines() if IGNORED_REPORT.match(line)]
  return Run(proc.returncode, results, done, late_errors, log_path, ignored)


def late_error(line):
  """One late-errors entry; a line that is not JSON is an error too, not nothing."""
  try:
    entry = json.loads(line)
    if isinstance(entry, dict) and {"kind", "type", "message", "where"} <= entry.keys():
      return entry
  except json.JSONDecodeError:
    pass
  return {"kind": "unreadable", "type": "unknown", "message": f"unreadable late-error entry {line[:120]!r}", "where": "late-errors file"}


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
  root = Path(root)
  found = {m for m in UPSTREAM_FILES if (root / m).is_file()}
  for d in UPSTREAM_DIRS:
    for path in (root / d).glob("test_*.py"):
      found.add(str(path.relative_to(root)))
  return found - set(NEEDS_SCONS)


def upstream_targets(modules):
  return [m + "::TestCarInterfaces::test_car_interfaces_208_RIVIAN_R1" if m == CAR_INTERFACES else m for m in sorted(modules)]


def check_upstream(root, workdir):
  inventory = load_inventory(root)
  expected = inventory["expected_failures"]
  listed = set(inventory["upstream_modules"])
  on_disk = upstream_modules_on_disk(root)
  problems = [f"upstream test module not in the inventory (add it, or to NEEDS_SCONS with a reason): {m}"
              for m in sorted(on_disk - listed)]
  problems += [f"inventory module not found: {m}" for m in sorted(listed - on_disk)]
  run = run_pytest(root, upstream_targets(listed & on_disk), workdir)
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
      want = (normalize(expected[nodeid]["failing_line"]), expected[nodeid]["failing_location"])
      got = run.failing_sites(nodeid)
      if st == "passed":
        problems.append(f"EXPECTED FAILURE now passes, so patch {expected[nodeid]['patch']} may be lost: {nodeid}")
      elif st != "assertion":
        problems.append(f"expected failure is {st}, not an assertion failure: {nodeid} ({run.describe(nodeid)})")
      elif not got or any(site != want for site in got):
        shown = "; ".join(f"`{line}` at {loc or '?'}" for line, loc in got)
        problems.append(f"expected failure failed on another line: {nodeid}: got {shown}, want `{want[0]}` at {want[1]}")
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


def sha256(data):
  return hashlib.sha256(data).hexdigest()


def file_digest(path):
  return sha256(path.read_bytes()) if path.is_file() else "missing"


def module_files(dotted):
  """Relative paths a dotted module name executes when imported from the tree root: the module file
  (or its package __init__) and the __init__ of every package above it, present or not."""
  parts = dotted.split(".")
  out = [Path(*parts[:i], "__init__.py") for i in range(1, len(parts))]
  out.append(Path(*parts).with_suffix(".py"))
  out.append(Path(*parts, "__init__.py"))
  return out


def tree_entry_points(path, group):
  """(name, module) of the entry points of `group` in an entry_points.txt."""
  parser = configparser.ConfigParser(interpolation=None)
  try:
    parser.read_string(path.read_text())
  except configparser.Error:
    return [("<unparseable>", "<unparseable>")]
  return [(name, value.split(":")[0].strip()) for name, value in parser.items(group)] if parser.has_section(group) else []


def is_dotted_name(name):
  return bool(name) and all(part.isidentifier() for part in name.split("."))


PLUGINS_NAME = "pytest_plugins"
UNSUPPORTED_PLUGINS = ("is followed only as a single top-level `pytest_plugins = [...]` literal assignment; "
                       + "any other use of the name (conditional, repeated or augmented assignment, import, "
                       + "attribute, `__all__` entry, star import) cannot be resolved statically")


def pytest_plugins_of(path):
  """(module names, problem) from a file's `pytest_plugins` declaration. pytest reads the attribute at
  run time, so this follows exactly one form, a single top-level unconditional assignment of a literal
  string or list/tuple of strings, and treats every other occurrence of the name anywhere in the file
  (inside if/try/def, `+=`, a second assignment, `import ... as`, `from x import pytest_plugins`,
  `mod.pytest_plugins`, `global`, a `__all__` entry) and every star import (which could re-export it)
  as a problem, never as absence. A file that does not parse is a problem too."""
  try:
    tree = ast.parse(path.read_text())
  except (SyntaxError, UnicodeDecodeError) as e:
    return [], f"cannot parse {path}: {e}"
  declarations = [node for node in tree.body if isinstance(node, ast.Assign) and len(node.targets) == 1
                  and isinstance(node.targets[0], ast.Name) and node.targets[0].id == PLUGINS_NAME]
  allowed = {id(declarations[0].targets[0])} if len(declarations) == 1 else set()
  for node in ast.walk(tree):
    if isinstance(node, ast.Name):
      other = node.id == PLUGINS_NAME and id(node) not in allowed
    elif isinstance(node, ast.Attribute):
      other = node.attr == PLUGINS_NAME
    elif isinstance(node, ast.alias):
      other = PLUGINS_NAME in (node.name, node.asname) or node.name == "*"
    elif isinstance(node, (ast.arg, ast.keyword)):
      other = node.arg == PLUGINS_NAME
    elif isinstance(node, (ast.Global, ast.Nonlocal)):
      other = PLUGINS_NAME in node.names
    elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
      other = any(isinstance(c, ast.Constant) and c.value == PLUGINS_NAME for c in ast.walk(node.value))
    else:
      other = False
    if other:
      return [], f"pytest_plugins in {path} {UNSUPPORTED_PLUGINS}"
  if not declarations:
    return [], None
  try:
    value = ast.literal_eval(declarations[0].value)
  except ValueError:
    return [], f"pytest_plugins in {path} is not a literal list of module names, so it cannot be resolved statically"
  value = [value] if isinstance(value, str) else list(value) if isinstance(value, (list, tuple)) else None
  if value is None or not all(isinstance(v, str) for v in value):
    return [], f"pytest_plugins in {path} is not a literal list of module names, so it cannot be resolved statically"
  return value, None


def tree_imports(root, rel):
  """(module names, problems) of a tree file's imports, read statically (import a.b, from a.b import c,
  from .x import y). Every import that resolves to a file in the tree is followed, whatever top-level
  package it is in: a hook or helper the harness reaches is harness wherever it sits, the product under
  test included, so it is fingerprinted (no package is exempt by location). Not followed: installed
  libraries, pinned by the lockfile. A problem: a star import, which can bring a tree module in under
  any name, so nothing behind it can be fingerprinted."""
  try:
    tree = ast.parse((root / rel).read_text())
  except (SyntaxError, UnicodeDecodeError):
    return [], []
  parts = list(rel.with_suffix("").parts)
  package = parts[:-1]
  candidates, problems = [], []
  for node in ast.walk(tree):
    if isinstance(node, ast.Import):
      candidates += [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom):
      if any(alias.name == "*" for alias in node.names):
        problems.append(f"{rel} has a star import (from {'.' * node.level}{node.module or ''} import *): harness code cannot be fingerprinted through it")
      if node.level:
        base = package[:len(package) - (node.level - 1)] if node.level > 1 else package
        if node.level > 1 and len(package) < node.level - 1:
          continue
        base = ".".join([*base, *([node.module] if node.module else [])])
      else:
        base = node.module or ""
      if base:
        candidates.append(base)
        candidates += [f"{base}.{alias.name}" for alias in node.names]
  # a tree module (the file or its package __init__ exists); anything else is an installed library
  out = [name for name in candidates if is_dotted_name(name) and any((root / f).is_file() for f in module_files(name)[-2:])]
  return sorted(set(out)), sorted(set(problems))


def find_specs(dotted):
  """The import specs of a dotted module and of every package above it, found without importing
  anything (sys.path for the first part, each package's search locations below it); None if any part
  is not found."""
  from importlib.machinery import PathFinder
  parts = dotted.split(".")
  specs = []
  locations = None
  for i in range(len(parts)):
    name = ".".join(parts[:i + 1])
    if i == 0:
      spec = sys.modules[name].__spec__ if name in sys.modules else PathFinder.find_spec(name)
      if spec is None and name in sys.builtin_module_names:
        spec = importlib.util.find_spec(name)
    else:
      spec = PathFinder.find_spec(name, locations) if locations is not None else None
    if spec is None:
      return None
    specs.append(spec)
    locations = spec.submodule_search_locations
  return specs


def interpreter_files(specs):
  """Source files to hash for a module the interpreter resolves: the module and every package __init__
  above it, plus every .py of its top-level package (its helpers are harness too)."""
  files = []
  for spec in specs:
    if spec.origin and spec.origin not in ("built-in", "frozen") and Path(spec.origin).is_file():
      files.append(Path(spec.origin))
  for location in specs[0].submodule_search_locations or []:
    files += [p for p in Path(location).rglob("*.py") if "__pycache__" not in p.parts]
  return sorted(set(files))


def files_digest(root, files):
  """One digest over (label, content digest) of every file; tree files are labelled by relative path."""
  lines = []
  for path in files:
    label = str(path.relative_to(root)) if path.is_relative_to(root) else str(path)
    lines.append(f"{label} {file_digest(path)}")
  return sha256("\n".join(lines).encode())


def harness_closure(root, tree_seeds, module_seeds):
  """Hashes of the executable harness closure. tree_seeds: [(via, rel path)] of files in the tree;
  module_seeds: [(via, dotted name)] of plugins named by pytest (-p, pytest11, pytest_plugins). Every
  tree file is hashed on its own and scanned for pytest_plugins and tree imports, followed to a
  fixpoint; a name that is not in the tree is resolved in the interpreter without importing it and
  hashed with its package. Returns (items, problems): a problem is a declaration that cannot be
  resolved statically, which fails the gate whatever the manifest says."""
  from _pytest.config import builtin_plugins
  items, problems = {}, []
  seen_files, seen_modules = set(), set()
  file_queue, module_queue = list(tree_seeds), list(module_seeds)
  while file_queue or module_queue:
    while file_queue:
      via, rel = file_queue.pop(0)
      rel = Path(rel)
      if rel in seen_files:
        continue
      seen_files.add(rel)
      path = root / rel
      items[str(rel)] = file_digest(path)
      if not path.is_file() or path.suffix != ".py":
        continue
      names, problem = pytest_plugins_of(path)
      if problem:
        problems.append(problem.replace(str(path), str(rel)))
      module_queue += [(f"{rel} pytest_plugins", name) for name in names]
      imported, import_problems = tree_imports(root, rel)
      problems += import_problems
      module_queue += [(f"{rel} import", name) for name in imported]
    while module_queue:
      via, dotted = module_queue.pop(0)
      if dotted in seen_modules:
        continue
      seen_modules.add(dotted)
      if not is_dotted_name(dotted):
        problems.append(f"{via} names a plugin that is not a plain module name: {dotted!r}")
        continue
      in_tree = [rel for rel in module_files(dotted) if (root / rel).is_file()]
      if any(rel in in_tree for rel in module_files(dotted)[-2:]):  # the module itself is in the tree
        file_queue += [(via, rel) for rel in in_tree]
        continue
      specs = find_specs("_pytest." + dotted if dotted in builtin_plugins else dotted)
      if specs is None:
        problems.append(f"{via} names a plugin that cannot be resolved without importing it: {dotted}")
        items[f"plugin:{dotted}"] = "unresolved"
        continue
      files = interpreter_files(specs)
      items[f"plugin:{dotted}"] = files_digest(root, files)
      leaf = Path(specs[-1].origin) if specs[-1].origin and Path(specs[-1].origin).is_file() else None
      if leaf is not None:
        names, problem = pytest_plugins_of(leaf)
        if problem:
          problems.append(problem)
        module_queue += [(f"{dotted} pytest_plugins", name) for name in names]
  return items, problems


def harness_items(root):
  """({label: sha256}, problems) of everything that shapes a gated pytest run. See the module
  docstring's `harness` gate. A listed file that is missing hashes as 'missing', so adding it later is a
  change too; problems are declarations the tripwire cannot follow, which fail the gate."""
  root = Path(root)
  from _pytest.config.findpaths import CONFIG_LOADERS_BY_NAME  # pytest's own list of configuration file names
  targets = [Path(PATCH_TESTS), *(Path(d) for d in UPSTREAM_DIRS)]
  folders = sorted({anc for t in targets for anc in (t, *t.parents)}
                   | {parent for m in UPSTREAM_FILES for parent in Path(m).parents})
  items = {BASELINE_GENERATOR: file_digest(root / BASELINE_GENERATOR)}
  tree_seeds = [("gate package", p.relative_to(root)) for p in sorted((root / GATE_PACKAGE).glob("*.py"))]
  tree_seeds += [("harness file", Path(rel)) for rel in HARNESS_FILES]
  for dotted in [*GATE_PLUGINS, GATE_RUNNER]:
    for rel in module_files(dotted):
      items[str(rel)] = file_digest(root / rel)  # present or 'missing': a package added on the path is a change
  module_seeds = [(f"-p {dotted}", dotted) for dotted in GATE_PLUGINS] + [("runner", GATE_RUNNER)]
  conftests = set()
  for folder in folders:
    for name in CONFIG_LOADERS_BY_NAME:
      path = root / folder / name
      if not path.is_file():
        continue
      if name == "pyproject.toml":
        table = tomllib.loads(path.read_text()).get("tool", {}).get("pytest")
        items[f"{folder / name}#tool.pytest"] = sha256(json.dumps(table, sort_keys=True).encode())
      else:
        items[str(folder / name)] = file_digest(path)
    if (root / folder / "conftest.py").is_file():
      conftests.add(folder / "conftest.py")
  for target in targets:
    conftests.update(p.relative_to(root) for p in (root / target).rglob("conftest.py"))
  tree_seeds += [("conftest", rel) for rel in sorted(conftests)]
  for pattern in ("*.dist-info/*", "*.egg-info/*"):
    for path in sorted(root.glob(pattern)):
      if path.is_file():
        items[str(path.relative_to(root))] = file_digest(path)
      if path.name == "entry_points.txt":  # a plugin shipped in the tree: its module source counts too
        module_seeds += [(f"{path.parent.relative_to(root)} pytest11", dotted) for _name, dotted in tree_entry_points(path, "pytest11")]
  for ep in sorted(importlib.metadata.entry_points(group="pytest11"), key=lambda e: (e.name, e.value)):
    dist = ep.dist
    identity = [ep.value, f"{dist.name} {dist.version}" if dist else "no distribution", (dist.read_text("RECORD") if dist else None) or ""]
    items[f"pytest11:{ep.name}"] = sha256("\n".join(identity).encode())
    module_seeds.append((f"pytest11 {ep.name}", ep.value.split(":")[0].strip()))
  closure, problems = harness_closure(root, tree_seeds, module_seeds)
  items.update(closure)
  return items, problems


def read_manifest(root):
  lines = (Path(root) / HARNESS_MANIFEST).read_text().splitlines()
  entries = (line.split("  ", 1) for line in lines if line and not line.startswith("#"))
  return {label: digest for digest, label in entries}


def write_manifest(root):
  items, problems = harness_items(root)
  for problem in problems:
    print(f"WARNING {problem}: the harness gate will fail until this is fixed", file=sys.stderr)
  text = "\n".join([
    f"# Harness manifest for {Path(__file__).name}: sha256 of everything that shapes the gated pytest runs.",
    "# Regenerate after a harness change (reviewed like code) with:",
    "#   uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py --write-harness-manifest",
    *(f"{digest}  {label}" for label, digest in sorted(items.items())),
  ]) + "\n"
  (Path(root) / HARNESS_MANIFEST).write_text(text)
  return items


def check_harness(root):
  """Returns (problems, summary): the current harness items against the checked-in manifest."""
  if not (Path(root) / HARNESS_MANIFEST).is_file():
    return [f"harness manifest missing: {HARNESS_MANIFEST}"], "no manifest"
  want = read_manifest(root)
  got, problems = harness_items(root)
  problems = [f"harness cannot be fingerprinted: {p}" for p in problems]
  hint = f"(review the change, then regenerate {HARNESS_MANIFEST} with --write-harness-manifest)"
  problems += [f"not in the harness manifest {hint}: {label}" for label in sorted(set(got) - set(want))]
  problems += [f"in the harness manifest but gone {hint}: {label}" for label in sorted(set(want) - set(got))]
  problems += [f"differs from the harness manifest {hint}: {label}" for label in sorted(set(got) & set(want)) if got[label] != want[label]]
  return problems, f"{len(got)} harness items, {len(want)} in the manifest"


def print_inventory(root):
  with tempfile.TemporaryDirectory() as work:
    patch = run_pytest(root, [PATCH_TESTS], Path(work, "patches"))
    upstream = run_pytest(root, upstream_targets(upstream_modules_on_disk(root)), Path(work, "upstream"))
  for run in (patch, upstream):
    for p in run.problems():
      print(f"WARNING {p}", file=sys.stderr)
  counts = {}
  for nodeid in upstream.results["collected"] if upstream.results else []:
    counts[nodeid.split("::")[0]] = counts.get(nodeid.split("::")[0], 0) + 1
  failing = {}
  for nodeid in upstream.results["collected"] if upstream.results else []:
    if upstream.status(nodeid) != "passed":
      failing[nodeid] = {"status": upstream.status(nodeid),
                         "sites": [{"failing_line": line, "failing_location": loc} for line, loc in upstream.failing_sites(nodeid)]}
  print(json.dumps({"patch_tests": patch.results["collected"] if patch.results else [],
                    "upstream_modules": dict(sorted(counts.items())),
                    "upstream_not_passing": failing}, indent=2))


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--base", help="ref to diff against for ruff (default: merge-base with upstream/dev-a-src)")
  parser.add_argument("--no-selftest", action="store_true", help="skip the gate self-tests")
  parser.add_argument("--selftest-result", type=Path, help="write the shard's JSON result to this path")
  mode = parser.add_mutually_exclusive_group()
  mode.add_argument("--selftest-shard", nargs=2, type=int, metavar=("INDEX", "COUNT"),
                    help="run only the given 1-based self-test shard (shard 1 also runs the unmodified-copy control)")
  mode.add_argument("--print-inventory", action="store_true", help="print what is collected now and exit")
  mode.add_argument("--write-harness-manifest", action="store_true",
                    help=f"rewrite {HARNESS_MANIFEST} from the current tree and exit (commit it with the harness change)")
  args = parser.parse_args()
  if args.selftest_shard and (args.base is not None or args.no_selftest):
    parser.error("--selftest-shard cannot be combined with --base or --no-selftest")
  if args.selftest_result and not args.selftest_shard:
    parser.error("--selftest-result requires --selftest-shard")

  import pytest
  if int(pytest.__version__.split(".")[0]) < PYTEST_MIN_MAJOR:
    sys.exit(f"pytest {pytest.__version__} is too old; run with --with pytest==9.2.0")
  if args.print_inventory:
    print_inventory(ROOT)
    return
  if args.write_harness_manifest:
    items = write_manifest(ROOT)
    print(f"{HARNESS_MANIFEST}: {len(items)} items")
    return

  shard, shard_count = args.selftest_shard or (1, 1)
  if not args.no_selftest:
    from tools.rivpilot.gate_selftest import CASES, run_selftests
    if args.selftest_shard and not 1 <= shard <= shard_count <= len(CASES):
      parser.error(f"--selftest-shard requires 1 <= INDEX <= COUNT <= {len(CASES)}")

  gates = []
  if not args.selftest_shard:
    base = args.base or subprocess.run(["git", "merge-base", "HEAD", "upstream/dev-a-src"], cwd=ROOT,
                                       capture_output=True, text=True).stdout.strip()
    if not base:
      sys.exit("no --base given and no merge-base with upstream/dev-a-src")
    gates.extend([("ruff", lambda: check_ruff(ROOT, base)),
                  ("harness", lambda: check_harness(ROOT)),
                  ("patches", lambda: check_patches(ROOT, Path(work, "patches"))),
                  ("upstream", lambda: check_upstream(ROOT, Path(work, "upstream")))])
  work = tempfile.mkdtemp(prefix="rivpilot-gates-")
  if not args.no_selftest:
    gates.append(("selftest", lambda: run_selftests(ROOT, Path(work, "selftest"), shard, shard_count,
                                                   result_path=args.selftest_result)))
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
