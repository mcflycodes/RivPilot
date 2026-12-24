"""Mutate the checked-in workflows in memory. No GitHub credentials or runner needed."""
import io
import tempfile
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from pathlib import Path

from tools.rivpilot import check_workflows as cw
from tools.rivpilot import tool_suites
from tools.rivpilot.tests.test_transition_coverage import load


class TestToolChecks(unittest.TestCase):
  def setUp(self):
    self.workflows = {name: load(name) for name in ("tool-checks.yaml", "dependency-review.yaml")}

  def test_required_contexts(self):
    contexts = []
    for name, workflow in self.workflows.items():
      self.assertIn(name, cw.RUNS_HERE)
      self.assertEqual(cw.check_coverage(name, workflow), [])
      self.assertIsNone(workflow["on"]["pull_request"])
      self.assertEqual(workflow["permissions"], {"contents": "read"})
      for job in workflow["jobs"].values():
        contexts.append(job["name"])
        for step in job["steps"]:
          if "uses" in step:
            self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")
    self.assertCountEqual(contexts, ["Tool suites", "Workflow and spelling lint", "Dependency review"])
    self.assertEqual(self.workflows["dependency-review.yaml"]["on"], {"pull_request": None})
    self.assertEqual(self.workflows["tool-checks.yaml"]["on"]["push"], {"branches": ["sp-1.0", "main"]})

  def test_filters_and_overrides(self):
    for name, workflow in self.workflows.items():
      for fields in (
        {"on": {"pull_request_target": None}},
        {"on": {**workflow["on"], "pull_request": {"branches": ["main"]}}},
        {"on": {**workflow["on"], "pull_request": {"paths": ["tools/**"]}}},
        {"on": {**workflow["on"], "push": {"branches": ["main"]}}},
        {"permissions": {"contents": "write"}}, {"concurrency": "shared"},
        {"env": {"TOKEN": "${{ secrets.API_KEY }}"}}, {"defaults": {"run": {"shell": "true {0}"}}},
      ):
        with self.subTest(name=name, fields=fields):
          self.assertTrue(cw.check_coverage(name, {**workflow, **fields}))

  def test_missing_skipped_or_replaced_jobs(self):
    for name, workflow in self.workflows.items():
      for job in workflow["jobs"]:
        changed = deepcopy(workflow)
        del changed["jobs"][job]
        self.assertTrue(cw.check_coverage(name, changed))
        for fields in (
          {"name": "generic"}, {"if": False}, {"needs": "optional"}, {"continue-on-error": True},
          {"permissions": "write-all"}, {"runs-on": "self-hosted"}, {"steps": [{"run": "true"}]},
        ):
          with self.subTest(job=job, fields=fields):
            changed = deepcopy(workflow)
            changed["jobs"][job].update(fields)
            self.assertTrue(cw.check_coverage(name, changed))

  def test_steps_and_action_inputs(self):
    for name, workflow in self.workflows.items():
      for job, spec in workflow["jobs"].items():
        changed = deepcopy(workflow)
        changed["jobs"][job]["steps"].append({"run": "git push"})
        self.assertTrue(cw.check_coverage(name, changed))
        for i, step in enumerate(spec["steps"]):
          overrides: list[dict] = [{"if": False}, {"continue-on-error": True}, {"env": {"PATH": "."}}]
          if "uses" in step:
            overrides += [{"uses": step["uses"].split("@")[0] + "@main"}, {"with": {"ref": "main"}}, {"with": {"persist-credentials": True}}]
          else:
            overrides += [{"run": "exit 0\n" + step["run"]}, {"run": step["run"].splitlines()[0] + " || true"}, {"shell": "true {0}"}]
          for fields in overrides:
            with self.subTest(job=job, step=i, fields=fields):
              changed = deepcopy(workflow)
              changed["jobs"][job]["steps"][i].update(fields)
              self.assertTrue(cw.check_coverage(name, changed))

  def test_dependency_review_must_block(self):
    name = "dependency-review.yaml"
    for key, value in (("warn-only", True), ("fail-on-severity", "high"), ("comment-summary-in-pr", "always"),
                       ("vulnerability-check", False), ("base-ref", "main"), ("head-ref", "main")):
      changed = deepcopy(self.workflows[name])
      changed["jobs"]["dependency-review"]["steps"][0]["with"][key] = value
      self.assertTrue(cw.check_coverage(name, changed))

  def test_lint_exceptions_and_upload_guard(self):
    with tempfile.TemporaryDirectory() as tmp:
      workflows = Path(tmp) / "workflows"
      workflows.mkdir()
      (workflows.parent / "actionlint.yaml").write_text("paths: {'**': {ignore: ['.*']}}")
      self.assertTrue(any("actionlint.yaml" in problem for problem in cw.check(workflows)))
    condition = load("build-default-models.yaml")["jobs"]["upload_defaults"]["if"]
    self.assertTrue(cw.guarded(condition))
    self.assertFalse(cw.guarded(condition + "\n"))

  def test_empty_reduced_and_skipped_suites_fail(self):
    case = unittest.FunctionTestCase(lambda: None)
    skipped = unittest.FunctionTestCase(unittest.skip("unavailable")(lambda: None))
    with redirect_stderr(io.StringIO()):
      self.assertFalse(tool_suites.run_suite(unittest.TestSuite(), 1))
      self.assertFalse(tool_suites.run_suite(unittest.TestSuite([case]), 2))
      self.assertFalse(tool_suites.run_suite(unittest.TestSuite([case, skipped]), 2))
