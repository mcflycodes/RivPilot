import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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
    self.assertEqual(job["env"]["SAFETY_COVERAGE"], "0")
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


class TestSafetyAudit(unittest.TestCase):
  def setUp(self):
    self.enterContext(patch.dict(os.environ, SAFETY_COVERAGE="0", SAFETY_UBSAN_TRAP="1", CCC_OVERRIDE_OPTIONS=""))
    self.flags = ["-fsanitize=undefined", "-fno-sanitize-recover=undefined", "-fsanitize-trap=undefined"]
    self.library = "/private/test.so"
    obj = str(regression.LIBSAFETY / "test.os")
    self.compile = [
      "cc", "-fPIC", "-Wall", "-Wextra", "-Werror", "-nostdlib", "-fno-builtin", "-std=gnu11", "-Wfatal-errors",
      "-Wno-pointer-to-int-cast", "-g", "-O0", "-fno-omit-frame-pointer", *self.flags, "-DALLOW_DEBUG",
      "-I", str(regression.OPENDBC), "-c", str(regression.LIBSAFETY / "safety.c"), "-o", obj,
    ]
    self.link = ["cc", "-shared", obj, "-o", self.library, *self.flags]

    def build():
      self.module.subprocess.check_call(self.compile)
      self.module.subprocess.check_call(self.link)
      return self.library

    self.module = SimpleNamespace(subprocess=subprocess, _build_libsafety=build)
    self.enterContext(patch.object(regression, "import_module", return_value=self.module))
    self.compiler = self.enterContext(patch.object(subprocess, "check_call"))
    self.summary = self.enterContext(patch.object(regression, "summary"))

  def test_audits_successful_commands_without_logging_paths_or_argv(self):
    with regression.audit_safety():
      self.assertEqual(self.module._build_libsafety(), self.library)
    self.assertEqual([call.args[0] for call in self.compiler.call_args_list], [self.compile, self.link])
    self.summary.assert_called_once_with(f"libsafety verified processes=1 compile and link: {' '.join(self.flags)}")

  def test_rejects_missing_and_overridden_flags_on_either_command(self):
    for stage in (0, 1):
      for flag in self.flags:
        commands = [self.compile.copy(), self.link.copy()]
        commands[stage].remove(flag)
        with self.subTest(stage=stage, missing=flag), self.assertRaises(ValueError):
          regression.verify_safety_build(commands, self.library)
      for override in ("-fno-sanitize=undefined", "-fsanitize-recover=all", "-fno-sanitize-trap=undefined",
                       "-fno-sanitize-trap=shift", "--coverage", "@/private/args"):
        commands = [self.compile.copy(), self.link.copy()]
        commands[stage].insert(commands[stage].index(self.flags[-1]) + 1, override)
        with self.subTest(stage=stage, override=override), self.assertRaises(ValueError):
          regression.verify_safety_build(commands, self.library)

  def test_rejects_incomplete_or_unrelated_evidence(self):
    for commands in ([], [self.compile], [self.link], [self.link, self.compile], [self.compile, self.link, self.link]):
      with self.assertRaises(ValueError):
        regression.verify_safety_build(commands, self.library)
    self.link[2] = "/private/other.os"
    with self.assertRaisesRegex(ValueError, "^Unexpected libsafety link command or UBSan flags$"), regression.audit_safety():
      self.module._build_libsafety()
    with self.assertRaisesRegex(SystemExit, "No verified"), regression.audit_safety():
      pass
    self.summary.assert_not_called()

  def test_captured_failure_invalidates_other_successes(self):
    with self.assertRaisesRegex(SystemExit, "^libsafety compile/link failed or unexpected UBSan trap flags$"), regression.audit_safety():
      self.module._build_libsafety()
      self.link.remove("-fsanitize-trap=undefined")
      with self.assertRaises(ValueError):
        self.module._build_libsafety()
      with self.assertRaisesRegex(RuntimeError, "Previous"):
        self.module._build_libsafety()
    self.summary.assert_not_called()

  def test_compiler_failure_is_redacted(self):
    self.compiler.side_effect = subprocess.CalledProcessError(1, self.compile)
    with self.assertRaisesRegex(RuntimeError, "^libsafety compiler invocation failed$"), regression.audit_safety():
      self.module._build_libsafety()
    self.compiler.assert_called_once_with(self.compile, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    self.summary.assert_not_called()

  def test_rejects_wrong_mode_before_build(self):
    for key, value in (("SAFETY_COVERAGE", "1"), ("SAFETY_UBSAN_TRAP", "0"), ("CCC_OVERRIDE_OPTIONS", "+-fno-sanitize=all")):
      with patch.dict(os.environ, {key: value}), self.assertRaisesRegex(SystemExit, "Expected libsafety"), regression.audit_safety():
        self.fail("Invalid mode accepted")
