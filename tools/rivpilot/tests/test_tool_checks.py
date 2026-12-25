"""Mutate the checked-in workflows in memory. No GitHub credentials or runner needed."""
import io
import tempfile
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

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

  def test_transition_inventory(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      for name in (*tool_suites.MINIMUMS, "openpilot/selfdrive/locationd/SConscript"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
      self.assertEqual(tool_suites.inventory(root), tool_suites.MINIMUMS)
      expected = tool_suites.MINIMUMS.copy()
      for feature, suite, count in (
        ("tools/rivpilot/gate/run.py", tool_suites.GATE, 801),
        ("openpilot/selfdrive/locationd/SConscript", tool_suites.CODEGEN, 3),
        ("tools/rivpilot/locationd_parity.py", tool_suites.PARITY, 4),
      ):
        path = root / feature
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("PYTHONHASHSEED")
        with self.assertRaisesRegex(ValueError, suite):
          tool_suites.inventory(root)
        (root / suite).touch()
        expected[suite] = count
        self.assertEqual(tool_suites.inventory(root), expected)
      extra = "tools/rivpilot/tests/test_extra.py"
      (root / extra).touch()
      self.assertEqual(tool_suites.inventory(root)[extra], 1)

  def test_every_parallel_result_is_required_once(self):
    ids = ["one", "two"]
    first, second = ({"id": name, "status": "passed"} for name in ids)
    self.assertTrue(tool_suites.passed_all(ids, [second, first]))
    for records in ([first], [first, first], [first, second, second], [first, {**second, "id": "other"}]):
      self.assertFalse(tool_suites.passed_all(ids, records))
    self.assertFalse(tool_suites.passed_all(["one", "one"], [first, first]))
    for status in ("skipped", "xfailed", "xpassed", "failed", "error"):
      self.assertFalse(tool_suites.passed_all(ids, [first, {**second, "status": status}]))

  def test_replay_and_sandbox_must_be_present(self):
    for public, isolated, enabled in ((2, 11, "1"), (3, 10, "1"), (3, 11, "0")):
      cases = []
      for name, count in (("TestPublicSegment", public), ("TestEachReplayInItsOwnSandbox", isolated)):
        cls = type(name, (unittest.TestCase,), {f"test_{i}": lambda self: None for i in range(count)})
        cases.extend(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
      with patch.dict("os.environ", RIVPILOT_GATE_PUBLIC_SEGMENT=enabled), patch.object(tool_suites.test_runner, "run_parallel") as runner, \
           redirect_stderr(io.StringIO()):
        self.assertFalse(tool_suites.run_gate(unittest.TestSuite(cases), 1))
        runner.assert_not_called()
