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
  "tool-checks.yaml",
  "dependency-review.yaml",
}
OPENDBC_RUNS_HERE = {"tests.yml"}

# Match complete run blocks so a truncated argument list or a successful early exit cannot pass.
ACTIVATE = "source .venv/bin/activate\n"
RIVIAN_TESTS = ACTIVATE + r"""python tools/test_runner.py -v \
  opendbc_repo/opendbc/car/rivian/tests/test_rivian.py \
  opendbc_repo/opendbc/safety/tests/test_rivian.py \
  opendbc_repo/opendbc/sunnypilot/car/tests/test_has_bsm.py \
  openpilot/sunnypilot/mads/tests/test_mads_steering_mode.py \
  openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/tests/test_speed_limit_assist.py"""

# The producer replay verifies its public input before entering a private, offline namespace.
# Pin the full sequence, including setup and timeouts. An extra step could alter the replay environment.
PRODUCER_STEPS: list[dict] = [
  {"run": "./tools/op.sh setup", "timeout-minutes": 12},
  {"name": "Audit workflows and check the model gitlink",
   "run": r"""python tools/rivpilot/check_workflows.py
test "$(git -C openpilot/sunnypilot/neural_network_data rev-parse HEAD)" = 03cac2d30e111e0689c0429cb8c1fe6cb5a905af
"""},
  {"name": "Build replay dependencies", "timeout-minutes": 8,
   "run": r"""suffix=$(python -c 'import sysconfig; print(sysconfig.get_config_var("EXT_SUFFIX"))')
scons -j4 openpilot/common/libparams_c.so "msgq_repo/msgq/_ipc$suffix" "msgq_repo/msgq/visionipc/_visionipc$suffix"
"""},
  {"name": "Verify public input and run offline with private shared memory", "timeout-minutes": 12,
   "run": r"""root=$(mktemp -d "$RUNNER_TEMP/replay.XXXXXXXX")
export COMMA_CACHE="$root/cache"
timeout -k 10s 2m python -c 'from openpilot.selfdrive.test.process_replay.rivian_producers import fixture; fixture()'
# Use privilege only to create namespaces and mount shm. Drop it before running checkout code.
sudo unshare --mount --ipc --net --pid --fork --kill-child --mount-proc /bin/sh -ec '
  mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /dev/shm
  exec setpriv --reuid="$SUDO_UID" --regid="$SUDO_GID" --clear-groups --no-new-privs \
    env -i HOME="$1" COMMA_CACHE="$1/cache" CI=1 PYTHONPATH="$PWD" OPENBLAS_NUM_THREADS=1 \
    PATH="$PWD/.venv/bin:/usr/bin:/bin" timeout -k 10s 9m \
    python -u -m openpilot.selfdrive.test.process_replay.rivian_producers
' replay "$root"
"""},
]

# Each job ID maps to its status name followed by the required scripts in execution order.
REQUIRED_JOBS = {
  "tests.yaml": {
    "build_release": ("build release", "TARGET_DIR=$STRIPPED_DIR tools/release/build_stripped.sh",
                      "python3 openpilot/system/manager/build.py", "tools/release/check-dirty.sh"),
    "build_mac": ("build macOS", "tools/op.sh build"),
    "static_analysis": ("static analysis", "scripts/lint/lint.sh"),
    "unit_tests": ("unit tests", "tools/op.sh build", "tools/op.sh test"),
    "process_replay": ("process replay", "scons", "openpilot/selfdrive/test/process_replay/test_processes.py -j$(nproc)"),
    "rivian_producers": ("Rivian producer replay", *(step["run"].rstrip("\n") for step in PRODUCER_STEPS)),
    "create_ui_report": ("Create UI Report", "scons",
                         "python3 openpilot/selfdrive/ui/tests/diff/replay.py\npython3 openpilot/selfdrive/ui/tests/diff/replay.py --big"),
  },
  "docs.yaml": {
    "docs": ("build docs", "./tools/op.sh docs --build"),
  },
  "rivpilot.yaml": {
    "checks": ("workflows and lint", ACTIVATE + "python tools/rivpilot/check_workflows.py",
               ACTIVATE + "ruff check tools/rivpilot\nty check tools/rivpilot", ACTIVATE + "python tools/test_runner.py tools/rivpilot"),
    "opendbc": ("opendbc ./test.sh", "./test.sh"),
    "safety": ("opendbc safety", "./opendbc/safety/tests/test.sh"),
    "mutation": ("opendbc safety mutation", "source setup.sh\npython opendbc/safety/tests/mutation.py"),
    "rivian": ("rivian", "tools/op.sh build", RIVIAN_TESTS),
  },
}

RUN_ID = "${{ github.event_name == 'push' && github.run_id || github.event.pull_request.number || github.ref }}"
TEST_GROUP = "tests-ci-run-${{ inputs.run_number }}-" + RUN_ID + "-${{ github.workflow }}-${{ github.event_name }}"
GROUPS = {"tests.yaml": TEST_GROUP, "docs.yaml": "docs-" + TEST_GROUP, "rivpilot.yaml": "rivpilot-" + RUN_ID + "-${{ github.event_name }}"}

# These small workflows have no upstream variants. Match every execution field and the
# complete ordered steps, including action inputs. Extra steps can bypass a required check.
TOOL_SETUP = [
  {"uses": "actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683", "with": {"persist-credentials": False}},
  {"uses": "astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951", "with": {"version": "0.13.7", "enable-cache": False}},
]
AUDITS = r"""uv run --no-project --with pyyaml==6.0.4 python tools/rivpilot/check_workflows.py
uv run --no-project --with pyyaml==6.0.4 python tools/rivpilot/check_workflows.py --opendbc
"""
SUITES = r"""uv sync --frozen --no-build --no-install-local --extra tools --extra testing --no-install-package spidev --no-install-package libdatachannel-py
uv pip install --no-deps --only-binary :all: pyyaml==6.0.4
source .venv/bin/activate
printf '%s\n' "$PWD"/{msgq_repo,opendbc_repo,rednose_repo,teleoprtc_repo,tinygrad_repo} > .venv/lib/python3.12/site-packages/rivpilot.pth
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONHASHSEED=0
curl -fsSL https://deb.debian.org/debian/pool/main/b/bubblewrap/bubblewrap_0.8.0-2+deb12u1_amd64.deb -o "$RUNNER_TEMP/bubblewrap.deb"
echo "3cc9134a3286ad01a323dcd924ba123eb634cefaeec82d774257e06308aeaadb  $RUNNER_TEMP/bubblewrap.deb" | sha256sum --check
ar p "$RUNNER_TEMP/bubblewrap.deb" data.tar.xz | tar -xJf - -C "$RUNNER_TEMP" ./usr/bin/bwrap
export PATH="$RUNNER_TEMP/usr/bin:$PATH"
bwrap --unshare-user --unshare-pid --ro-bind / / --proc /proc -- true
if test -f tools/rivpilot/tests/test_build_gate.py; then
  scons --minimal --cache-disable cache_dir="$RUNNER_TEMP/scons" -j2 msgq_repo rednose_repo/rednose/helpers/ekf_sym_pyx.so \
    openpilot/selfdrive/locationd/models/generated/{libcar,libpose}.so openpilot/selfdrive/controls/lib/longitudinal_mpc_lib/acados_ocp_solver_pyx.so
fi
RIVPILOT_GATE_PUBLIC_SEGMENT=1 python -m tools.rivpilot.tool_suites
"""
ACTIONLINT = r"""curl -fsSL https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz -o "$RUNNER_TEMP/al.tar.gz"
echo "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8  $RUNNER_TEMP/al.tar.gz" | sha256sum --check
tar -xzf "$RUNNER_TEMP/al.tar.gz" -C "$RUNNER_TEMP" actionlint
"$RUNNER_TEMP/actionlint" -config-file .github/actionlint.yaml -shellcheck= -pyflakes= .github/workflows/*.yaml .github/workflows/*.yml
"""
SPELLING = r"""uv run --no-project --with codespell==2.4.3 codespell --check-hidden --builtin clear,rare,informal,code,names \
  --ignore-words=.codespellignore --ignore-words-list=assertin --ignore-regex '\bupto(?= *[\]=><:,)*-]| (?:in|else) )|(?<=else )\bupto\b' \
  README.md ATTRIBUTION.md SECURITY.md CHANGELOG.md docs/RIV*.md .github tools/rivpilot
"""

ACTIONLINT_CONFIG = {"paths": {
  f".github/workflows/{path}.yaml": {"ignore": [r'^constant expression "false" in condition\. remove the if: section$']}
  for path in ("tests", "ui_preview")
}}

TOOL_WORKFLOWS: dict[str, dict] = {
  "tool-checks.yaml": {
    "name": "RivPilot tools",
    "on": {"push": {"branches": ["sp-1.0", "main"]}, "pull_request": None},
    "permissions": {"contents": "read"},
    "concurrency": {
      "group": "rivpilot-tools-${{ github.event_name == 'push' && github.run_id || github.event.pull_request.number }}-${{ github.event_name }}",
      "cancel-in-progress": True,
    },
    "jobs": {
      "tools": {
        "name": "Tool suites", "runs-on": "ubuntu-22.04", "timeout-minutes": 60,
        "steps": [*TOOL_SETUP,
                  {"name": "Fetch the pinned submodules for the tool suites", "run": "git submodule update --init --depth 1"},
                  {"name": "Audit both workflow trees and the submodule pins", "run": AUDITS},
                  {"name": "Run all tool and branding suites with the pinned build dependencies", "run": SUITES}],
      },
      "lint": {
        "name": "Workflow and spelling lint", "runs-on": "ubuntu-24.04", "timeout-minutes": 15,
        "steps": [*TOOL_SETUP,
                  {"name": "Actionlint on every workflow", "run": ACTIONLINT},
                  {"name": "Codespell on maintained documentation, workflows and tools", "run": SPELLING}],
      },
    },
  },
  "dependency-review.yaml": {
    "name": "RivPilot dependencies",
    "on": {"pull_request": None},
    "permissions": {"contents": "read"},
    "concurrency": {"group": "rivpilot-dependencies-${{ github.event.pull_request.number }}", "cancel-in-progress": True},
    "jobs": {
      "dependency-review": {
        "name": "Dependency review", "runs-on": "ubuntu-24.04", "timeout-minutes": 10,
        "steps": [{"uses": "actions/dependency-review-action@bbc44d14a204704ccc493733616cd1e93a0321ec",
                   "with": {"fail-on-severity": "moderate", "comment-summary-in-pr": "never"}}],
      },
    },
  },
}


def check_tool_coverage(name: str, workflow: dict) -> list[str]:
  expected = TOOL_WORKFLOWS[name]
  actual = dict(workflow)
  if True in actual and "on" not in actual:
    actual["on"] = actual.pop(True)
  jobs = actual.pop("jobs", {})
  problems = []
  for key in (set(expected) | set(actual)) - {"jobs"}:
    if key not in expected or yaml.safe_dump(actual.get(key)) != yaml.safe_dump(expected[key]):
      problems.append(f"{name}: unexpected or missing workflow field {key!r}")
  if not isinstance(jobs, dict) or set(jobs) != set(expected["jobs"]):
    problems.append(f"{name}: unexpected or missing jobs")
  else:
    for job, spec in expected["jobs"].items():
      if yaml.safe_dump(jobs[job]) != yaml.safe_dump(spec):
        problems.append(f"{name}: {job} must preserve the required name, runner, settings, pinned actions and commands")
  return problems


# Only these two jobs have a second checkout. Keep each upstream destination and guard together.
UPSTREAM_CHECKOUTS = {
  "docs": {
    "uses": "actions/checkout@v7",
    "if": "github.ref == 'refs/heads/master' && github.repository == 'sunnypilot/sunnypilot'",
    "with": {"path": "openpilot-docs", "ssh-key": "${{ secrets.OPENPILOT_DOCS_KEY }}", "repository": "sunnypilot/sunnypilot-docs"},
  },
  "process_replay": {
    "name": "Checkout ci-artifacts",
    "uses": "actions/checkout@v7",
    "if": "github.repository == 'sunnypilot/sunnypilot' && github.ref == 'refs/heads/master'",
    "with": {"repository": "sunnypilot/ci-artifacts", "ssh-key": "${{ secrets.CI_ARTIFACTS_DEPLOY_KEY }}", "path": "${{ github.workspace }}/ci-artifacts"},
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
  # A literal suffix (even a trailing YAML newline) turns an expression into a truthy string.
  if isinstance(condition, str) and "${{" in condition:
    if not condition.startswith("${{") or not condition.endswith("}}") or condition.count("}}") != 1:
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


def check_steps(name: str, job: str, steps: list[dict], commands: list[str]) -> list[str]:
  problems = []
  prefix = f"{name}: {job}"
  checkout: dict = {"uses": "actions/checkout@v7"}
  if job in {"build_release", "opendbc", "safety", "mutation"}:
    checkout["with"] = {"submodules": True}
  elif job == "rivian_producers":
    checkout["with"] = {"persist-credentials": False, "submodules": True}
    if steps[1:] != PRODUCER_STEPS:
      problems.append(f"{prefix} must run only the required steps and propagate failures")
  # Keep booleans distinct from integers (False == 0 and True == 1 in Python).
  if not steps or yaml.safe_dump(steps[0]) != yaml.safe_dump(checkout):
    problems.append(f"{prefix} must check out the event revision")
  later = [step for step in steps[1:] if str(step.get("uses", "")).strip().lower().startswith("actions/checkout")]
  expected = [UPSTREAM_CHECKOUTS[job]] if job in UPSTREAM_CHECKOUTS else []
  if later != expected:
    problems.append(f"{prefix} has an unexpected or missing later checkout")

  for step in steps:
    if "shell" in step:
      problems.append(f"{prefix} must not override the shell")
    inputs = step.get("with", {})
    if not isinstance(inputs, dict):
      problems.append(f"{prefix} step inputs (with) must be a mapping")
      continue
    script = step.get("run") or inputs.get("command")
    if isinstance(script, str) and "git push" in script and not guarded(step.get("if")):
      problems.append(f"{prefix} must guard upstream pushes")

  previous = -1
  for command in commands:
    matches = [i for i, step in enumerate(steps) if isinstance(step.get("run"), str) and step["run"].rstrip("\n") == command]
    if len(matches) != 1 or matches[0] <= previous:
      problems.append(f"{prefix} must run {command!r} exactly once in order")
      continue
    previous = matches[0]
    step = steps[previous]
    # Only the replay itself may tolerate differences on upstream master.
    allowed = "${{ github.ref == 'refs/heads/master' }}" if job == "process_replay" and command != "scons" else False
    if "if" in step or step.get("continue-on-error", False) not in (False, allowed):
      problems.append(f"{prefix} must run {command!r} unconditionally and propagate failures")
    directory = None
    if job in {"opendbc", "safety", "mutation"}:
      directory = "opendbc_repo"
    elif job == "build_release" and command != commands[0]:
      directory = "${{ env.STRIPPED_DIR }}"
    if step.get("working-directory") != directory:
      problems.append(f"{prefix} must preserve the working-directory for {command!r}")
  return problems


def check_coverage(name: str, workflow: dict) -> list[str]:
  """Check the workflow definition. Actual check runs and their revisions need separate verification."""
  if name in TOOL_WORKFLOWS:
    return check_tool_coverage(name, workflow)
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
  if workflow.get("concurrency") != {"group": GROUPS[name], "cancel-in-progress": True}:
    problems.append(f"{name}: preserve concurrency by push run and PR number")
  if "defaults" in workflow:
    problems.append(f"{name}: must not set workflow defaults")

  jobs = workflow.get("jobs") or {}
  required = REQUIRED_JOBS[name]
  expected = set(required)
  if name == "tests.yaml":
    if workflow.get("env") != {
      "CI": 1, "PYTHONPATH": "${{ github.workspace }}", "GIT_CONFIG_COUNT": 1, "GIT_CONFIG_KEY_0": "lfs.fetchexclude",
      "GIT_CONFIG_VALUE_0": "openpilot/selfdrive/modeld/models/big_driving_tinygrad.pkl",
    }:
      problems.append(f"{name}: preserve the replay environment")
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
    if job == "rivian_producers":
      if spec.get("permissions") != {"contents": "read"}:
        problems.append(f"{name}: {job} must set exactly read-only contents permission")
      if spec.get("runs-on") != "ubuntu-24.04" or spec.get("timeout-minutes") != 35:
        problems.append(f"{name}: {job} must preserve the hosted runner and timeout")
      if set(spec) - {"name", "permissions", "runs-on", "timeout-minutes", "steps"}:
        problems.append(f"{name}: {job} must remain independent with no execution overrides")
    elif "permissions" in spec:
      problems.append(f"{name}: {job} must not set permissions")
    for key in ("if", "needs", "strategy", "continue-on-error", "uses", "defaults", "concurrency"):
      if key in spec:
        problems.append(f"{name}: {job} must not set {key}")
    problems += check_steps(name, job, spec.get("steps") or [], commands)
  return problems


def check(directory: Path = WORKFLOWS, runs_here: set[str] = RUNS_HERE, upstream: str = "sunnypilot/sunnypilot") -> list[str]:
  problems = []
  files = sorted(p for p in directory.iterdir() if p.suffix in (".yml", ".yaml"))
  for path in files:
    workflow = yaml.safe_load(path.read_text()) or {}
    problems += check_workflow(path.name, workflow, runs_here, upstream)
    if runs_here == RUNS_HERE and (path.name in REQUIRED_JOBS or path.name in TOOL_WORKFLOWS):
      problems += check_coverage(path.name, workflow)
  if runs_here == RUNS_HERE:
    config = directory.parent / "actionlint.yaml"
    if not config.is_file() or yaml.safe_load(config.read_text()) != ACTIONLINT_CONFIG:
      problems.append("actionlint.yaml: allow only the two intentionally disabled jobs")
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
