import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from tools.rivpilot import check_workflows, ordinary_regression as regression


class TestOrdinaryRegression(unittest.TestCase):
  def test_advisory_workflow(self):
    name = "ordinary-regression.yaml"
    workflow = yaml.safe_load((check_workflows.WORKFLOWS / name).read_text())
    self.assertEqual(check_workflows.check_workflow(name, workflow), [])
    self.assertEqual(check_workflows.triggers(workflow), {"pull_request"})
    self.assertEqual(workflow["permissions"], {"contents": "read"})
    job, = workflow["jobs"].values()
    self.assertEqual(job["runs-on"], "ubuntu-24.04")
    self.assertIs(job["continue-on-error"], True)
    self.assertEqual(job["timeout-minutes"], 20)
    self.assertEqual(job["env"]["SAFETY_UBSAN_TRAP"], "1")
    checkout, = [step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@")]
    self.assertIs(checkout["with"]["persist-credentials"], False)
    self.assertEqual(checkout["with"]["ref"], "${{ github.event.pull_request.head.sha }}")

  def test_setup_skip_expands_only_its_class(self):
    ids = ["Base.one", "Base.two", "Other.one", "Other.two"]
    records = [{"id": "setUpClass (Base)", "status": "skipped"}, {"id": "Other.two", "status": "skipped"}, {"id": "Other.one", "status": "passed"}]
    self.assertEqual(regression.reconcile(ids, records, {"Base": 2}),
                     {"Base.one": "class-skipped", "Base.two": "class-skipped", "Other.one": "passed", "Other.two": "skipped"})
    for bad in [records[1:], records + [records[1]], records + [{"id": "Base.one", "status": "passed"}]]:
      with self.assertRaises(ValueError):
        regression.reconcile(ids, bad, {"Base": 2})
    with self.assertRaises(ValueError):
      regression.reconcile(ids, records, {"Base": 1})

  def test_missing_substituted_and_unexpected_results(self):
    for records in [[], [{"id": "wrong", "status": "passed"}], [{"id": "one", "status": "xfailed"}]]:
      with self.assertRaises(ValueError):
        regression.reconcile(["one"], records, {})

  def test_only_header_is_counted_twice_in_runner(self):
    with tempfile.TemporaryDirectory() as temp, patch.object(regression, "summary") as summary:
      directory = Path(temp)
      for group in regression.GROUPS:
        (directory / group).write_text(f"{group} passed\n")
      with self.assertRaises(ValueError):
        regression.totals(directory)
      (directory / "header").write_text("schema passed\n")
      regression.totals(directory)
      summary.assert_any_call("Unique Python cases=4 passed=4 skipped=0 class-skipped=0")
      (directory / "safety").write_text("steering skipped\n")
      with self.assertRaises(ValueError):
        regression.totals(directory)

  def test_digest_covers_exact_ids_independent_of_order(self):
    self.assertEqual(regression.digest(["a", "b"]), regression.digest(["b", "a"]))
    self.assertNotEqual(regression.digest(["a", "b"]), regression.digest(["a", "c"]))
    self.assertEqual(regression.digest(["openpilot.cereal.messaging.tests.test_services.TestServices.test_generated_header"]),
                     regression.GROUPS["header"][1])
