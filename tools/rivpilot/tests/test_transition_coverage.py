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


def rivian_tests(workflow):
  return next(s for s in workflow["jobs"]["rivian"]["steps"] if s.get("run", "").rstrip() == cw.RIVIAN_TESTS)


class TestTransitionCoverage(unittest.TestCase):
  def setUp(self):
    self.workflows = {name: load(name) for name in ("tests.yaml", "docs.yaml", "rivpilot.yaml")}

  def assertRejected(self, name, workflow, reason):
    problems = cw.check_coverage(name, workflow)
    self.assertTrue(any(reason in p for p in problems), (name, reason, problems))

  def test_all_twelve_checks(self):
    self.assertEqual(set(cw.REQUIRED_JOBS), set(self.workflows))
    contexts = []
    for name, workflow in self.workflows.items():
      self.assertEqual(cw.check_coverage(name, workflow), [])
      assert "github.event_name == 'push' && github.run_id || github.event.pull_request.number" in workflow["concurrency"]["group"]
      for job in cw.REQUIRED_JOBS[name]:
        contexts.append(workflow["jobs"][job]["name"])
    self.assertCountEqual(contexts, [
      "build release", "build macOS", "static analysis", "unit tests", "process replay", "Create UI Report", "build docs",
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
            ("permissions", "write-all", "must not set permissions"),
            ("steps", [{"run": "true"}], "must run"),
          ):
            changed = deepcopy(workflow)
            changed["jobs"][job][key] = value
            self.assertRejected(name, changed, reason)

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
      rivian_tests(changed)[key] = value
      self.assertRejected("rivpilot.yaml", changed, key)

  def test_required_scripts(self):
    for job, command in (("unit_tests", "tools/op.sh build"), ("build_release", "tools/release/check-dirty.sh")):
      changed = deepcopy(self.workflows["tests.yaml"])
      steps = changed["jobs"][job]["steps"]
      step = next(step for step in steps if step.get("run") == command)
      steps.remove(step)
      self.assertRejected("tests.yaml", changed, f"must run {command!r}")
    workflow = self.workflows["rivpilot.yaml"]
    script = rivian_tests(workflow)["run"]
    paths = [line for line in script.splitlines() if line.strip().startswith(("opendbc_repo/", "openpilot/"))]
    self.assertEqual(len(paths), 5)
    for line in paths:
      with self.subTest(path=line):
        changed = deepcopy(workflow)
        rivian_tests(changed)["run"] = script.replace(line, "")
        self.assertRejected("rivpilot.yaml", changed, "rivian must run")
    rivian_tests(workflow)["run"] = "exit 0\n" + script
    self.assertRejected("rivpilot.yaml", workflow, "rivian must run")

  def test_radar_evidence(self):
    workflow = self.workflows["rivpilot.yaml"]
    for index, key, value, reason in (
      (-2, "if", False, "propagate failures"),
      (-2, "continue-on-error", True, "propagate failures"),
      (-2, "env", {}, "synthetic radar evidence"),
      (-1, "if", "always()", "synthetic radar evidence"),
      (-1, "continue-on-error", True, "synthetic radar evidence"),
      (-1, "uses", "actions/upload-artifact@main", "synthetic radar evidence"),
    ):
      with self.subTest(index=index, key=key):
        changed = deepcopy(workflow)
        changed["jobs"]["rivian"]["steps"][index][key] = value
        self.assertRejected("rivpilot.yaml", changed, reason)
    for key, value in (("path", "**/*.json"), ("retention-days", 90), ("if-no-files-found", "warn")):
      changed = deepcopy(workflow)
      changed["jobs"]["rivian"]["steps"][-1]["with"][key] = value
      self.assertRejected("rivpilot.yaml", changed, "synthetic radar evidence")
    changed = deepcopy(workflow)
    changed["jobs"]["rivian"]["runs-on"] = "ubuntu-24.04-arm"
    self.assertRejected("rivpilot.yaml", changed, "standard Linux x64")
    changed = deepcopy(workflow)
    changed["jobs"]["rivian"]["steps"].insert(1, {"uses": "actions/upload-artifact@v7", "with": {"path": "."}})
    self.assertRejected("rivpilot.yaml", changed, "synthetic radar evidence")
    del workflow["jobs"]["rivian"]["steps"][-2:]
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
