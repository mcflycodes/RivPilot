"""Regression tests against the real workflows. Mutations stay in memory."""
import unittest
from copy import deepcopy

import yaml

from tools.rivpilot import check_workflows as cw


def load(name: str) -> dict:
  workflow = yaml.safe_load((cw.WORKFLOWS / name).read_text())
  if True in workflow:  # PyYAML reads a bare 'on' as True.
    workflow["on"] = workflow.pop(True)
  return workflow


class TestTransitionCoverage(unittest.TestCase):
  def setUp(self):
    self.workflows = {name: load(name) for name in ("tests.yaml", "docs.yaml", "rivpilot.yaml")}

  def assertRejected(self, name, workflow, reason):
    problems = cw.check_coverage(name, workflow)
    self.assertTrue(any(reason in p for p in problems), (name, reason, problems))

  def test_all_thirteen_checks(self):
    self.assertEqual(set(cw.REQUIRED_JOBS), set(self.workflows))
    contexts = []
    for name, workflow in self.workflows.items():
      self.assertEqual(cw.check_coverage(name, workflow), [])
      assert "github.event_name == 'push' && github.run_id || github.event.pull_request.number" in workflow["concurrency"]["group"]
      for job in cw.REQUIRED_JOBS[name]:
        contexts.append(workflow["jobs"][job]["name"])
    self.assertCountEqual(contexts, [
      "build release", "build macOS", "static analysis", "unit tests", "process replay", "Rivian producer replay", "Create UI Report", "build docs",
      "workflows and lint", "opendbc ./test.sh", "opendbc safety", "opendbc safety mutation", "rivian",
    ])

  def test_pr_and_push_filters(self):
    for name, workflow in self.workflows.items():
      for branch in ("sp-1.0", "main"):
        with self.subTest(name=name, branch=branch):
          changed = deepcopy(workflow)
          changed["on"]["push"]["branches"].remove(branch)
          self.assertRejected(name, changed, "unfiltered pushes")
      for event, filters in (
        ("pull_request", {"branches": ["sp-1.0", "main"]}),  # breaks stacked PRs
        ("pull_request", {"types": ["opened"]}),
        ("pull_request", {"paths-ignore": ["docs/**"]}),
        ("push", {"paths": ["openpilot/**"]}),
        ("push", {"tags": ["v*"]}),
      ):
        with self.subTest(name=name, event=event, filters=filters):
          changed = deepcopy(workflow)
          changed["on"][event] = {**(changed["on"][event] or {}), **filters}
          self.assertRejected(name, changed, "unfiltered")

  def test_missing_or_extra_events(self):
    for name, workflow in self.workflows.items():
      for event in ("push", "pull_request", "pull_request_target", "release", "schedule"):
        with self.subTest(name=name, event=event):
          changed = deepcopy(workflow)
          if event in ("push", "pull_request"):
            del changed["on"][event]
          else:
            changed["on"][event] = None
          self.assertRejected(name, changed, "expected events")

  def test_missing_renamed_or_skipped_checks(self):
    for name, workflow in self.workflows.items():
      for job in cw.REQUIRED_JOBS[name]:
        with self.subTest(name=name, job=job):
          changed = deepcopy(workflow)
          del changed["jobs"][job]
          self.assertRejected(name, changed, "missing jobs")
          for key, value, reason in (
            ("name", "other", "must report"),
            ("if", False, "must not set if"),
            ("needs", "some_other_job", "must not set needs"),
            ("strategy", {"matrix": {"os": ["ubuntu-latest"]}}, "must not set strategy"),
            ("uses", "./.github/workflows/docs.yaml", "must not set uses"),
            ("concurrency", "shared", "must not set concurrency"),
            ("continue-on-error", True, "must not set continue-on-error"),
            ("permissions", "write-all", "read-only contents" if job == "rivian_producers" else "must not set permissions"),
            ("steps", [{"run": "true"}], "must run"),
          ):
            changed = deepcopy(workflow)
            changed["jobs"][job][key] = value
            self.assertRejected(name, changed, reason)

  def test_producer_job_contract(self):
    workflow = self.workflows["tests.yaml"]
    for key, value, reason in (
      ("permissions", None, "read-only contents"),
      ("permissions", {"contents": "write"}, "read-only contents"),
      ("permissions", {"contents": "read", "actions": "read"}, "read-only contents"),
      ("runs-on", "ubuntu-latest", "hosted runner"),
      ("timeout-minutes", 0, "timeout"),
      ("env", {"BASH_ENV": "override"}, "independent"),
      ("container", "other", "independent"),
    ):
      with self.subTest(key=key, value=value):
        changed = deepcopy(workflow)
        job = changed["jobs"]["rivian_producers"]
        if value is None:
          del job[key]
        else:
          job[key] = value
        self.assertRejected("tests.yaml", changed, reason)
    workflow["env"]["BASH_ENV"] = "override"
    self.assertRejected("tests.yaml", workflow, "replay environment")

  def test_producer_checkout(self):
    for key, values in (("persist-credentials", (None, True, 0, "false")), ("submodules", (None, False, 1, "recursive")),
                        ("ref", ("main",)), ("token", ("alternate",))):
      for value in values:
        with self.subTest(key=key, value=value):
          changed = deepcopy(self.workflows["tests.yaml"])
          inputs = changed["jobs"]["rivian_producers"]["steps"][0]["with"]
          if value is None:
            del inputs[key]
          else:
            inputs[key] = value
          self.assertRejected("tests.yaml", changed, "check out the event revision")

  def test_producer_steps_are_mandatory_and_blocking(self):
    workflow = self.workflows["tests.yaml"]
    for i, step in enumerate(workflow["jobs"]["rivian_producers"]["steps"]):
      for fields in ({"if": False}, {"continue-on-error": True}, {"env": {"PATH": "."}}, {"working-directory": "other"}):
        with self.subTest(step=i, fields=fields):
          changed = deepcopy(workflow)
          changed["jobs"]["rivian_producers"]["steps"][i].update(fields)
          self.assertRejected("tests.yaml", changed, "check out the event revision" if i == 0 else "propagate failures")
      if "run" in step:
        changed = deepcopy(workflow)
        del changed["jobs"]["rivian_producers"]["steps"][i]
        self.assertRejected("tests.yaml", changed, "exactly once in order")
    workflow["jobs"]["rivian_producers"]["steps"].insert(1, {"run": "true"})
    self.assertRejected("tests.yaml", workflow, "only the required steps")

  def test_producer_offline_replay(self):
    for fragment in ("fixture()", "--net", "--ipc", "mount -t tmpfs", "exec setpriv", "--no-new-privs", "env -i",
                     "python -u -m openpilot.selfdrive.test.process_replay.rivian_producers"):
      with self.subTest(fragment=fragment):
        changed = deepcopy(self.workflows["tests.yaml"])
        step = changed["jobs"]["rivian_producers"]["steps"][-1]
        self.assertIn(fragment, step["run"])
        step["run"] = step["run"].replace(fragment, "")
        self.assertRejected("tests.yaml", changed, "exactly once in order")
    workflow = self.workflows["tests.yaml"]
    replay = workflow["jobs"]["rivian_producers"]["steps"][-1]
    replay["run"] = replay["run"].rstrip() + " || true\n"
    self.assertRejected("tests.yaml", workflow, "exactly once in order")

  def test_checkout_inputs_and_later_checkouts(self):
    for name, workflow in self.workflows.items():
      for job in cw.REQUIRED_JOBS[name]:
        for inputs in ({"ref": "main"}, {"repository": "other/repo"}, {"path": "other"}, {"REF": "main"}, None, [], "ref: main", 1):
          with self.subTest(name=name, job=job, inputs=inputs):
            changed = deepcopy(workflow)
            steps = changed["jobs"][job]["steps"]
            steps[0]["with"] = inputs
            self.assertRejected(name, changed, "check out the event revision")
            steps[0] = workflow["jobs"][job]["steps"][0]
            steps.insert(1, {"uses": "actions/checkout@v7", "with": inputs})
            self.assertRejected(name, changed, "later checkout")
        changed = deepcopy(workflow)
        changed["jobs"][job]["steps"].append({"uses": "Actions/Checkout@v4", "with": {"ref": "main"}})
        self.assertRejected(name, changed, "later checkout")

  def test_only_exact_upstream_checkouts(self):
    for name, job in (("docs.yaml", "docs"), ("tests.yaml", "process_replay")):
      workflow = self.workflows[name]
      for key, value in (("with", None), ("if", "always()"), ("if", "github.repository == 'sunnypilot/sunnypilot'"),
                         ("repository", "other/repo"), ("path", "."), ("ref", "main"), ("ssh-key", "")):
        with self.subTest(name=name, key=key, value=value):
          changed = deepcopy(workflow)
          steps = changed["jobs"][job]["steps"]
          checkout = next(step for step in steps[1:] if step.get("uses") == "actions/checkout@v7")
          target = checkout if key in ("if", "with") else checkout["with"]
          target[key] = value
          self.assertRejected(name, changed, "later checkout")
      changed = deepcopy(workflow)
      steps = changed["jobs"][job]["steps"]
      steps.append(next(step for step in steps[1:] if step.get("uses") == "actions/checkout@v7"))
      self.assertRejected(name, changed, "later checkout")

  def test_execution_overrides(self):
    for name, workflow in self.workflows.items():
      for job in (None, *cw.REQUIRED_JOBS[name]):
        changed = deepcopy(workflow)
        target = changed if job is None else changed["jobs"][job]
        target["defaults"] = {"run": {"shell": "true {0}"}}
        self.assertRejected(name, changed, "defaults")
    for key, value in (("shell", "true {0}"), ("working-directory", "elsewhere")):
      changed = deepcopy(self.workflows["rivpilot.yaml"])
      changed["jobs"]["rivian"]["steps"][-1][key] = value
      self.assertRejected("rivpilot.yaml", changed, key)

  def test_required_scripts(self):
    for job, command in (("unit_tests", "tools/op.sh build"), ("build_release", "tools/release/check-dirty.sh")):
      changed = deepcopy(self.workflows["tests.yaml"])
      steps = changed["jobs"][job]["steps"]
      step = next(step for step in steps if step.get("run") == command)
      steps.remove(step)
      self.assertRejected("tests.yaml", changed, f"must run {command!r}")
    workflow = self.workflows["rivpilot.yaml"]
    script = workflow["jobs"]["rivian"]["steps"][-1]["run"]
    paths = [line for line in script.splitlines() if line.strip().startswith(("opendbc_repo/", "openpilot/"))]
    self.assertEqual(len(paths), 5)
    for line in paths:
      with self.subTest(path=line):
        changed = deepcopy(workflow)
        changed["jobs"]["rivian"]["steps"][-1]["run"] = script.replace(line, "")
        self.assertRejected("rivpilot.yaml", changed, "rivian must run")
    workflow["jobs"]["rivian"]["steps"][-1]["run"] = "exit 0\n" + script
    self.assertRejected("rivpilot.yaml", workflow, "rivian must run")

  def test_concurrency_isolation(self):
    for name, workflow in self.workflows.items():
      for key, value in (("group", "shared"), ("group", workflow["concurrency"]["group"].replace("github.run_id", "github.ref")),
                         ("cancel-in-progress", False)):
        changed = deepcopy(workflow)
        changed["concurrency"][key] = value
        self.assertRejected(name, changed, "concurrency")

  def test_guarded_or_nonblocking_steps(self):
    workflow = self.workflows["tests.yaml"]
    replay = next(step for step in workflow["jobs"]["process_replay"]["steps"] if step.get("name") == "Run replay")
    replay["continue-on-error"] = "${{ github.ref == 'refs/heads/main' }}"
    self.assertRejected("tests.yaml", workflow, "propagate failures")

    workflow = self.workflows["rivpilot.yaml"]
    workflow["jobs"]["checks"]["steps"][-1]["if"] = "github.event_name == 'push'"
    self.assertRejected("rivpilot.yaml", workflow, "python tools/test_runner.py tools/rivpilot")

  def test_permissions_and_upstream_push_guards(self):
    for name, workflow in self.workflows.items():
      changed = deepcopy(workflow)
      changed["permissions"]["contents"] = "write"
      self.assertRejected(name, changed, "read-only")
    for name, job, label in (("docs.yaml", "docs", "Push"), ("tests.yaml", "process_replay", "Push refs")):
      workflow = self.workflows[name]
      step = next(step for step in workflow["jobs"][job]["steps"] if step.get("name") == label)
      del step["if"]
      self.assertRejected(name, workflow, "guard upstream pushes")

  def test_path_specific_jobs(self):
    cereal = load("cereal_validation.yaml")
    self.assertEqual(cereal["on"]["pull_request"], {"paths": ["openpilot/cereal/**"]})
    self.assertNotIn("if", cereal["jobs"]["validate_cereal_with_upstream"])
    warp = load("test-big-warp.yaml")
    self.assertEqual(warp["on"]["pull_request"], {"paths": [
      "openpilot/selfdrive/modeld/**", "tinygrad_repo", "openpilot/system/camerad/cameras/nv12_info.py",
      ".github/workflows/big-warp/**", ".github/workflows/test-big-warp.yaml",
    ]})
    self.assertNotIn("if", warp["jobs"]["big-warp"])

  def test_trial_remains_manual(self):
    self.assertEqual(cw.triggers(load("build-prebuilt-arm.yaml")), {"workflow_dispatch"})
