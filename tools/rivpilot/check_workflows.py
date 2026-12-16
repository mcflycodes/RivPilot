#!/usr/bin/env python3
"""Check that inherited GitHub workflows cannot run in mcflycodes/RivPilot.

RivPilot keeps sunnypilot's workflow files so upstream syncs merge cleanly, but only the workflows in
RUNS_HERE may run here. Every job of every other workflow must start its `if:` with an upstream
repository guard (or be `if: false`), so publishing, model uploads, Discourse posts, scheduled jobs,
pull_request_target jobs and jobs that need upstream secrets never start in this repository. The
workflows that do run here may only use GitHub's standard hosted runners and no upstream secrets.

Run after every upstream sync; CI runs it on every pull request. See docs/RIVPILOT_SYNC.md.
"""
import re
import sys
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"

# workflows allowed to run in RivPilot: tests on standard runners, nothing that publishes
RUNS_HERE = {
  "rivpilot.yaml",
  "tests.yaml",
  "docs.yaml",
  "cereal_validation.yaml",
  "test-big-warp.yaml",
  "test_models.yml",
}

# GitHub's standard hosted runners, free for public repositories; larger and self-hosted runners are not
STANDARD_RUNNERS = {
  "ubuntu-latest", "ubuntu-24.04", "ubuntu-22.04", "ubuntu-24.04-arm", "ubuntu-22.04-arm",
  "macos-latest", "macos-15", "macos-14",
}

# triggers that never belong to a workflow running here
FORBIDDEN_TRIGGERS = {"pull_request_target", "schedule", "issue_comment", "workflow_run"}

# secrets an unguarded step may read: GITHUB_TOKEN is the run's own token; test_models only uses
# HF_TOKEN as optional download authentication and falls back to anonymous downloads without it
ALLOWED_SECRETS = {"*": {"GITHUB_TOKEN"}, "test_models.yml": {"HF_TOKEN"}}

UPSTREAM_GUARDS = {"github.repository == 'sunnypilot/sunnypilot'", "github.repository == 'commaai/openpilot'"}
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
      # upstream picks larger runners only inside comma's own repository
      if "github.repository == 'commaai/openpilot'" in label:
        continue
      bad = [q for q in QUOTED.findall(label) if q not in STANDARD_RUNNERS]
      if bad:
        problems.append(f"runs-on may select non-standard runners {bad}")
    elif label not in STANDARD_RUNNERS:
      problems.append(f"runs-on {label!r} is not a standard GitHub-hosted runner")
  return problems


def check_workflow(name: str, workflow: dict) -> list[str]:
  jobs = workflow.get("jobs") or {}
  if name not in RUNS_HERE:
    return [f"{name}: job {job!r} can run in RivPilot; add github.repository == 'sunnypilot/sunnypilot' && to its `if:`"
            for job, spec in jobs.items() if not guarded(spec.get("if"))]

  problems = [f"{name}: trigger {t!r} is not allowed in a workflow that runs here" for t in sorted(triggers(workflow) & FORBIDDEN_TRIGGERS)]
  allowed = ALLOWED_SECRETS["*"] | ALLOWED_SECRETS.get(name, set())
  for job, spec in jobs.items():
    if guarded(spec.get("if")):
      continue
    problems += [f"{name}: job {job!r}: {p}" for p in runner_problems(spec.get("runs-on"))]
    uses = spec.get("uses")
    if uses and not (uses.startswith("./.github/workflows/") and Path(uses).name in RUNS_HERE):
      problems.append(f"{name}: job {job!r} calls {uses}, which is not a workflow that runs here")
    if spec.get("secrets") == "inherit":
      problems.append(f"{name}: job {job!r} passes all secrets to {uses}")
    for step in spec.get("steps") or []:
      if guarded(step.get("if")):
        continue
      for secret in sorted(set(SECRET.findall(yaml.safe_dump(step))) - allowed):
        problems.append(f"{name}: job {job!r} step {step.get('name') or step.get('uses') or step.get('run', '')[:40]!r} reads secrets.{secret}")
  return problems


def check(directory: Path = WORKFLOWS) -> list[str]:
  problems = []
  files = sorted(p for p in directory.iterdir() if p.suffix in (".yml", ".yaml"))
  for path in files:
    problems += check_workflow(path.name, yaml.safe_load(path.read_text()) or {})
  missing = RUNS_HERE - {p.name for p in files}
  problems += [f"{name}: listed in RUNS_HERE but missing" for name in sorted(missing)]
  return problems


def main() -> int:
  problems = check()
  for problem in problems:
    print(problem)
  if not problems:
    print(f"ok: only {', '.join(sorted(RUNS_HERE))} can run in RivPilot, on standard runners")
  return 1 if problems else 0


if __name__ == "__main__":
  sys.exit(main())
