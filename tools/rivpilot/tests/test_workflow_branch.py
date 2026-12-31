"""RivPilot 1.0 is developed on main and released from it. The scripts, the workflows and the ruleset have to agree on that."""
import os
import subprocess
import sys
import unittest

import yaml

from tools.rivpilot import release_notes as rn
from tools.rivpilot import trial_manifest

WORKFLOWS = rn.ROOT / '.github' / 'workflows'
# the checks the `Protect main` ruleset requires, by name
REQUIRED = {'C8 gates', 'Tool suites', 'Workflow and spelling lint', 'Dependency review'}


def load(name):
  workflow = yaml.safe_load((WORKFLOWS / name).read_text())
  return workflow, workflow.get('on', workflow.get(True))  # YAML 1.1 reads a bare `on` key as True


class TestReleaseBranch(unittest.TestCase):
  def validate(self, ref):
    """The workflow's own first step, for a release that is to be published from this ref."""
    clean = {name: value for name, value in os.environ.items() if not name.startswith(('GITHUB_', 'RIVPILOT_'))}
    number = rn.read_changelog_top_block(rn.ROOT / 'CHANGELOG.md').splitlines()[0].rsplit(' ', 1)[1]
    env = {**clean, 'PYTHONPATH': str(rn.ROOT), 'RIVPILOT_RELEASE_KIND': 'release', 'RIVPILOT_BUILD_NUMBER': number, 'RIVPILOT_STAGE_NUMBER': '',
           'GITHUB_REF': ref, 'GITHUB_REF_NAME': ref.rsplit('/', 1)[-1]}
    command = [sys.executable, str(rn.ROOT / 'tools/rivpilot/release_notes.py'), 'validate-inputs', '--publish', 'true']
    return number, subprocess.run(command, cwd=rn.ROOT, env=env, capture_output=True, text=True)

  def test_a_release_comes_from_main(self):
    self.assertEqual(rn.RELEASE_REF, 'refs/heads/main')
    self.assertEqual(rn.RELEASE_REF, f'refs/heads/{trial_manifest.CHANNEL}')
    number, result = self.validate('refs/heads/main')
    self.assertEqual(result.returncode, 0, result.stderr)
    assert f'build_number={number}\n' in result.stdout
    assert f'tag=rivpilot-1.0-build-{number}\n' in result.stdout

  def test_no_other_ref_can_publish_a_release(self):
    for ref in ('refs/heads/sp-1.0', 'refs/tags/main', ''):
      with self.subTest(ref=ref):
        _, result = self.validate(ref)
        self.assertNotEqual(result.returncode, 0)
        assert 'only from refs/heads/main' in result.stderr
        self.assertEqual(result.stdout, '')

  def test_the_release_workflow_checks_first_and_publishes_in_order(self):
    workflow, on = load('build-prebuilt-arm.yaml')
    self.assertEqual(set(on), {'workflow_dispatch'})
    jobs = workflow['jobs']
    assert 'validate-inputs --publish "$PUBLISH"' in next(step['run'] for step in jobs['build']['steps'] if 'run' in step)
    self.assertEqual((jobs['publish']['needs'], jobs['promote-branch']['needs']), ('build', 'publish'))
    assert "inputs.release_kind == 'release'" in jobs['promote-branch']['if']

  def test_main_gets_its_checks(self):
    for name in ('rivpilot.yaml', 'tests.yaml', 'docs.yaml'):
      with self.subTest(name=name):
        _, on = load(name)
        assert 'main' in on['push']['branches']
        assert 'main' in (on['pull_request'] or {}).get('branches', ['main'])  # no filter means every branch
    workflow, _ = load('rivpilot.yaml')
    self.assertLessEqual(REQUIRED, {job['name'] for job in workflow['jobs'].values()})


if __name__ == '__main__':
  unittest.main()
