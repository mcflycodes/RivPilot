import unittest

import yaml

from tools.rivpilot import check_workflows as cw

GUARD = "github.repository == 'sunnypilot/sunnypilot'"


def workflow(text: str) -> dict:
  return yaml.safe_load(text)


class TestRepositoryWorkflows(unittest.TestCase):
  def test_repository_passes(self):
    self.assertEqual(cw.check(), [])

  def test_coordinated_replay_is_additive(self):
    wf = workflow((cw.WORKFLOWS / "tests.yaml").read_text())
    self.assertIn("pull_request", cw.triggers(wf))
    jobs = wf["jobs"]
    self.assertIn("process_replay", jobs)
    proof = jobs["rivian_producers"]
    self.assertEqual(proof["permissions"], {"contents": "read"})
    self.assertEqual(proof["runs-on"], "ubuntu-24.04")
    self.assertNotIn("needs", proof)
    self.assertGreater(proof["timeout-minutes"], 0)
    for spec in (proof, *proof["steps"]):
      self.assertNotIn("if", spec)
      self.assertNotIn("continue-on-error", spec)
    checkout = proof["steps"][0]["with"]
    self.assertIs(checkout["persist-credentials"], False)
    self.assertIs(checkout["submodules"], True)
    commands = "\n".join(step.get("run", "") for step in proof["steps"])
    self.assertIn("python tools/rivpilot/check_workflows.py", commands)
    self.assertIn("python -u -m openpilot.selfdrive.test.process_replay.rivian_producers", commands)

  def test_opendbc_idioms(self):
    self.assertTrue(cw.guarded("github.repository == 'sunnypilot/opendbc' && always()"))
    self.assertEqual(cw.runner_problems("${{ github.repository == 'commaai/opendbc' && 'namespace-profile-amd64-8x16' || 'ubuntu-latest' }}"), [])
    wf = workflow("on: workflow_dispatch\njobs:\n  pypi-publish:\n    runs-on: ubuntu-latest\n")
    problems = cw.check_workflow("release.yml", wf, cw.OPENDBC_RUNS_HERE, "sunnypilot/opendbc")
    assert len(problems) == 1 and "sunnypilot/opendbc" in problems[0]


class TestGuard(unittest.TestCase):
  def test_guard_forms(self):
    self.assertTrue(cw.guarded(GUARD))
    self.assertTrue(cw.guarded("github.repository == 'commaai/openpilot' && github.event_name == 'pull_request'"))
    self.assertTrue(cw.guarded("github.ref == 'refs/heads/master' && " + GUARD))
    self.assertTrue(cw.guarded("${{ " + GUARD + " &&\n  (always() && !cancelled())\n  && needs.publish.result == 'success' }}"))
    self.assertTrue(cw.guarded(False))
    self.assertTrue(cw.guarded("false"))

  def test_not_guards(self):
    self.assertFalse(cw.guarded(None))
    self.assertFalse(cw.guarded("always()"))
    self.assertFalse(cw.guarded(GUARD + " || github.event_name == 'push'"))
    self.assertFalse(cw.guarded("(" + GUARD + " || always())"))
    self.assertFalse(cw.guarded("github.repository != 'mcflycodes/RivPilot' && always()"))


class TestUpstreamOnlyWorkflows(unittest.TestCase):
  def test_unguarded_job_fails(self):
    wf = workflow("on: push\njobs:\n  a:\n    if: " + GUARD + "\n    runs-on: ubuntu-latest\n  b:\n    runs-on: ubuntu-latest\n")
    problems = cw.check_workflow("publish.yaml", wf)
    self.assertEqual(len(problems), 1)
    assert "'b'" in problems[0]

  def test_fully_guarded_passes(self):
    wf = workflow("on:\n  schedule:\n    - cron: '0 0 * * *'\njobs:\n  a:\n" +
                  "    if: ${{ " + GUARD + " && (always()) }}\n    uses: ./x.yaml\n    secrets: inherit\n")
    self.assertEqual(cw.check_workflow("publish.yaml", wf), [])


class TestWorkflowsThatRunHere(unittest.TestCase):
  def test_forbidden_trigger(self):
    wf = workflow("on:\n  pull_request_target:\njobs:\n  a:\n    runs-on: ubuntu-24.04\n")
    self.assertTrue(any("pull_request_target" in p for p in cw.check_workflow("tests.yaml", wf)))

  def test_larger_runner(self):
    wf = workflow("on: pull_request\njobs:\n  a:\n    runs-on: namespace-profile-amd64-8x16\n  b:\n    runs-on: [self-hosted]\n")
    self.assertEqual(len(cw.check_workflow("tests.yaml", wf)), 2)

  def test_runner_expressions(self):
    upstream_only = "${{ (github.repository == 'commaai/openpilot') && fromJSON('[\"namespace-profile-amd64-8x16\"]') || fromJSON('[\"ubuntu-24.04\"]') }}"
    self.assertEqual(cw.runner_problems(upstream_only), [])
    self.assertEqual(cw.runner_problems("${{ inputs.arm && 'ubuntu-24.04-arm' || 'ubuntu-24.04' }}"), [])
    self.assertEqual(len(cw.runner_problems("${{ inputs.big && 'big-runner' || 'ubuntu-24.04' }}")), 1)

  def test_secrets(self):
    wf = workflow("\n".join([
      "on: pull_request",
      "jobs:",
      "  a:",
      "    runs-on: ubuntu-24.04",
      "    steps:",
      "    - run: echo ${{ secrets.DEPLOY_KEY }}",
      "    - run: echo ${{ secrets.GITHUB_TOKEN }}",
      "    - run: echo ${{ secrets.HF_TOKEN }}",
      "    - if: " + GUARD,
      "      run: echo ${{ secrets.OTHER }}",
    ]))
    problems = cw.check_workflow("tests.yaml", wf)
    self.assertEqual(len(problems), 2)
    assert "DEPLOY_KEY" in problems[0]
    assert "HF_TOKEN" in problems[1]

  def test_reusable_workflow_call(self):
    wf = workflow("on: pull_request\njobs:\n  a:\n    uses: ./.github/workflows/sunnypilot-build-model.yaml\n    secrets: inherit\n")
    self.assertEqual(len(cw.check_workflow("tests.yaml", wf)), 2)


if __name__ == "__main__":
  unittest.main()
