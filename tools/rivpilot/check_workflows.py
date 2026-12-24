#!/usr/bin/env python3
"""Check that inherited GitHub workflows cannot run in mcflycodes/RivPilot.

RivPilot keeps sunnypilot's workflow files so upstream syncs merge cleanly, but only the workflows in
RUNS_HERE may run here. Every job of every other workflow must start its `if:` with an upstream
repository guard (or be `if: false`), so publishing, model uploads, Discourse posts, scheduled jobs,
pull_request_target jobs and jobs that need upstream secrets never start in this repository. The
workflows that do run here may only use GitHub's standard hosted runners and no upstream secrets.

Check the PR and push coverage of the 1.0 jobs across the branch transition.
Run after every upstream sync; CI runs it on every pull request. `--opendbc` audits the workflows of
the opendbc submodule instead, which run in this repository on its sp-1.0-opendbc branch. See
docs/RIVPILOT_SYNC.md.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
OPENDBC_WORKFLOWS = ROOT / "opendbc_repo" / ".github" / "workflows"

# workflows allowed to run in RivPilot: tests on standard runners and the artifact-only trial build, nothing that publishes
RUNS_HERE = {
  "rivpilot.yaml",
  "tests.yaml",
  "docs.yaml",
  "cereal_validation.yaml",
  "test-big-warp.yaml",
  "build-prebuilt-arm.yaml",
}
OPENDBC_RUNS_HERE = {"tests.yml"}

# The twelve unconditional checks. Keep the job IDs, status names and a real command from each
# together so a renamed, skipped or empty replacement cannot silently take over a check.
REQUIRED_JOBS = {
  "tests.yaml": {
    "build_release": ("build release", "python3 openpilot/system/manager/build.py"),
    "build_mac": ("build macOS", "tools/op.sh build"),
    "static_analysis": ("static analysis", "scripts/lint/lint.sh"),
    "unit_tests": ("unit tests", "tools/op.sh test"),
    "process_replay": ("process replay", "openpilot/selfdrive/test/process_replay/test_processes.py -j$(nproc)"),
    "create_ui_report": ("Create UI Report", "python3 openpilot/selfdrive/ui/tests/diff/replay.py",
                         "python3 openpilot/selfdrive/ui/tests/diff/replay.py --big"),
  },
  "docs.yaml": {
    "docs": ("build docs", "./tools/op.sh docs --build"),
  },
  "rivpilot.yaml": {
    "checks": ("workflows and lint", "python tools/rivpilot/check_workflows.py", "ruff check tools/rivpilot",
               "ty check tools/rivpilot", "python tools/test_runner.py tools/rivpilot"),
    "opendbc": ("opendbc ./test.sh", "./test.sh"),
    "safety": ("opendbc safety", "./opendbc/safety/tests/test.sh"),
    "mutation": ("opendbc safety mutation", "python opendbc/safety/tests/mutation.py"),
    "rivian": ("rivian", "python tools/test_runner.py -v \\", "  opendbc_repo/opendbc/car/rivian/tests/test_rivian.py \\"),
  },
}

# GitHub's standard hosted runners, free for public repositories; larger and self-hosted runners are not
STANDARD_RUNNERS = {
  "ubuntu-latest", "ubuntu-24.04", "ubuntu-22.04", "ubuntu-24.04-arm", "ubuntu-22.04-arm",
  "macos-latest", "macos-15", "macos-14",
}

# triggers that never belong to a workflow running here
FORBIDDEN_TRIGGERS = {"pull_request_target", "schedule", "issue_comment", "workflow_run"}

# the only secret an unguarded step may read: the run's own token
ALLOWED_SECRETS = {"GITHUB_TOKEN"}

UPSTREAM_GUARDS = {f"github.repository == '{repo}'" for repo in
                   ("sunnypilot/sunnypilot", "commaai/openpilot", "sunnypilot/opendbc", "commaai/opendbc")}
SECRET = re.compile(r"secrets\.([A-Za-z0-9_]+)")
QUOTED = re.compile(r"'([^']+)'")


def normalize(condition) -> str:
  text = " ".join(str(condition).split())
  if text.startswith("${{") and text.endswith("}}"):
    text = text[3:-2].strip()
  return text


def top_level_terms(text: str, operator: str) -> list[str]:
  terms, depth, quoted, start, i = [], 0, False, 0, 0
  while i < len(text):
    c = text[i]
    if c == "'":
      quoted = not quoted
    elif not quoted and c == "(":
      depth += 1
    elif not quoted and c == ")":
      depth -= 1
    elif not quoted and depth == 0 and text.startswith(operator, i):
      terms.append(text[start:i].strip())
      start = i = i + len(operator)
      continue
    i += 1
  return terms + [text[start:].strip()]


def guarded(condition) -> bool:
  """True when the condition can only hold in an upstream repository: one of its top-level && terms is an upstream guard."""
  if condition is None:
    return False
  text = normalize(condition)
  if condition is False or text == "false":
    return True
  if len(top_level_terms(text, "||")) > 1:
    return False
  return any(term in UPSTREAM_GUARDS for term in top_level_terms(text, "&&"))


def triggers(workflow: dict) -> set[str]:
  on = workflow.get("on", workflow.get(True))  # YAML 1.1 reads a bare `on` key as True
  if isinstance(on, str):
    return {on}
  if isinstance(on, list):
    return set(on)
  return set(on or {})


def runner_problems(runs_on) -> list[str]:
  if runs_on is None:
    return []
  labels = runs_on if isinstance(runs_on, list) else [runs_on]
  problems = []
  for label in labels:
    label = str(label)
    if "${{" in label:
      # upstream picks larger runners only inside comma's own repositories
      if "github.repository == 'commaai/openpilot'" in label or "github.repository == 'commaai/opendbc'" in label:
        continue
      bad = [q for q in QUOTED.findall(label) if q not in STANDARD_RUNNERS]
      if bad:
        problems.append(f"runs-on may select non-standard runners {bad}")
    elif label not in STANDARD_RUNNERS:
      problems.append(f"runs-on {label!r} is not a standard GitHub-hosted runner")
  return problems


def check_workflow(name: str, workflow: dict, runs_here: set[str] = RUNS_HERE, upstream: str = "sunnypilot/sunnypilot") -> list[str]:
  jobs = workflow.get("jobs") or {}
  if name not in runs_here:
    return [f"{name}: job {job!r} can run in RivPilot; add github.repository == '{upstream}' && to its `if:`"
            for job, spec in jobs.items() if not guarded(spec.get("if"))]

  problems = [f"{name}: trigger {t!r} is not allowed in a workflow that runs here" for t in sorted(triggers(workflow) & FORBIDDEN_TRIGGERS)]
  for job, spec in jobs.items():
    if guarded(spec.get("if")):
      continue
    problems += [f"{name}: job {job!r}: {p}" for p in runner_problems(spec.get("runs-on"))]
    uses = spec.get("uses")
    if uses and not (uses.startswith("./.github/workflows/") and Path(uses).name in runs_here):
      problems.append(f"{name}: job {job!r} calls {uses}, which is not a workflow that runs here")
    if spec.get("secrets") == "inherit":
      problems.append(f"{name}: job {job!r} passes all secrets to {uses}")
    for step in spec.get("steps") or []:
      if guarded(step.get("if")):
        continue
      for secret in sorted(set(SECRET.findall(yaml.safe_dump(step))) - ALLOWED_SECRETS):
        problems.append(f"{name}: job {job!r} step {step.get('name') or step.get('uses') or step.get('run', '')[:40]!r} reads secrets.{secret}")
  return problems


def check_coverage(name: str, workflow: dict) -> list[str]:
  """Check the workflow definition. Actual check runs and their revisions need separate verification."""
  problems = []
  on = workflow.get("on", workflow.get(True))
  events = {"push", "pull_request"}
  if name != "rivpilot.yaml":
    events.add("workflow_call")
  if name != "docs.yaml":
    events.add("workflow_dispatch")
  if not isinstance(on, dict) or set(on) != events:
    return [f"{name}: expected events {sorted(events)}"]

  # PR branch filters match the base. Even a list of both transition branches would miss stacked PRs.
  if on["pull_request"] is not None:
    problems.append(f"{name}: pull_request must be unfiltered, including stacked PRs")
  branches = ["sp-1.0", "main"]
  if name != "rivpilot.yaml":
    branches.insert(0, "master")
  if on["push"] != {"branches": branches}:
    problems.append(f"{name}: expected unfiltered pushes to {branches}")
  if workflow.get("permissions") != {"contents": "read"}:
    problems.append(f"{name}: require read-only contents permission")

  jobs = workflow.get("jobs") or {}
  required = REQUIRED_JOBS[name]
  expected = set(required)
  if name == "tests.yaml":
    expected.add("simulator_driving")
    if jobs.get("simulator_driving", {}).get("if") is not False:
      problems.append(f"{name}: simulator driving must stay disabled")
  if set(jobs) != expected:
    problems.append(f"{name}: unexpected or missing jobs {sorted(set(jobs) ^ expected)}")
  for job, (context, *commands) in required.items():
    if job not in jobs:
      continue
    spec = jobs[job]
    if spec.get("name") != context:
      problems.append(f"{name}: {job} must report {context!r}")
    for key in ("if", "needs", "strategy", "continue-on-error", "permissions", "uses"):
      if key in spec:
        problems.append(f"{name}: {job} must not set {key}")
    steps = spec.get("steps") or []
    checkout = steps[0] if steps else {}
    if (not checkout.get("uses", "").startswith("actions/checkout@") or "if" in checkout
        or {"ref", "repository"} & checkout.get("with", {}).keys()):
      problems.append(f"{name}: {job} must check out the event revision")
    # Upstream tolerates replay differences only on master.
    allowed = "${{ github.ref == 'refs/heads/master' }}" if job == "process_replay" else False
    for command in commands:
      matches = [step for step in steps if command in step.get("run", "").splitlines()]
      if len(matches) != 1 or "if" in matches[0] or matches[0].get("continue-on-error", False) not in (False, allowed):
        problems.append(f"{name}: {job} must run {command!r} unconditionally and propagate failures")
    for step in steps:
      script = step.get("run", "") or step.get("with", {}).get("command", "")
      if "git push" in script and not guarded(step.get("if")):
        problems.append(f"{name}: {job} must guard upstream pushes")
  return problems


def check(directory: Path = WORKFLOWS, runs_here: set[str] = RUNS_HERE, upstream: str = "sunnypilot/sunnypilot") -> list[str]:
  problems = []
  files = sorted(p for p in directory.iterdir() if p.suffix in (".yml", ".yaml"))
  for path in files:
    workflow = yaml.safe_load(path.read_text()) or {}
    problems += check_workflow(path.name, workflow, runs_here, upstream)
    if runs_here == RUNS_HERE and path.name in REQUIRED_JOBS:
      problems += check_coverage(path.name, workflow)
  missing = runs_here - {p.name for p in files}
  problems += [f"{name}: listed as running here but missing" for name in sorted(missing)]
  return problems


def check_gitlinks() -> list[str]:
  table = (ROOT / "ATTRIBUTION.md").read_text()
  pins = dict(re.findall(r"^\| `([^`]+)` \| [^|]+ \| `([a-f0-9]{40})` \|", table, re.MULTILINE))
  index = subprocess.check_output(["git", "ls-files", "--stage"], cwd=ROOT, text=True)
  links = {path: sha for sha, path in re.findall(r"^160000 (\w+) 0\t(.+)$", index, re.MULTILINE)}
  return [f"ATTRIBUTION.md: {path} does not match the gitlink" for path in sorted(links.keys() | pins.keys())
          if pins.get(path) != links.get(path)]


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--opendbc", action="store_true", help="audit opendbc_repo's workflows (the sp-1.0-opendbc branch)")
  args = parser.parse_args()
  if args.opendbc:
    directory, runs_here, upstream = OPENDBC_WORKFLOWS, OPENDBC_RUNS_HERE, "sunnypilot/opendbc"
  else:
    directory, runs_here, upstream = WORKFLOWS, RUNS_HERE, "sunnypilot/sunnypilot"
  problems = check(directory, runs_here, upstream)
  if not args.opendbc:
    problems += check_gitlinks()
  for problem in problems:
    print(problem)
  if not problems:
    print(f"ok: only {', '.join(sorted(runs_here))} can run in RivPilot, on standard runners")
  return 1 if problems else 0


if __name__ == "__main__":
  sys.exit(main())
