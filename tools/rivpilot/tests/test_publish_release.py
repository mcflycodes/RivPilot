"""publish-release.sh in a throwaway repository, with a fake gh. Nothing here reaches the network."""
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from tools.rivpilot.release_notes import ASSETS, ROOT

NOTES = """RivPilot 1.0 Build 17
=====================
* The stalk works like the stock one
* Lane centering is on by default
* Try it on a quiet road first

older notes
"""
# answers the script's four reads from files, records the release it creates
GH = """#!/usr/bin/env python3
import hashlib, json, os, sys
from pathlib import Path
state, args = Path(os.environ['FAKE_GH']), sys.argv[1:]
with (state / 'calls').open('a') as f:
  f.write(' '.join(args[:3]) + '\\n')
if args[0] == 'release':
  assert args[1] == 'create'
  if (state / 'refuse').exists():
    sys.exit('HTTP 403: Resource not accessible by integration')
  files = args[3:9]
  options = args[9:]
  value = lambda name: options[options.index(name) + 1]
  (state / 'flags').write_text(' '.join(o for o in options if o.startswith('--latest') or o == '--prerelease'))
  (state / 'release').write_text(json.dumps({'tag_name': args[2], 'name': value('--title'), 'prerelease': '--prerelease' in options, 'draft': False,
    'body': Path(value('--notes-file')).read_text(),
    'assets': [{'name': n, 'digest': 'sha256:' + hashlib.sha256(Path(n).read_bytes()).hexdigest()} for n in files]}))
  (state / 'target').write_text(value('--target'))
elif 'branches/sp-1.0' in args[1]:
  print((state / 'head').read_text())
elif 'matching-refs' in args[1] or 'releases?' in args[1]:
  if (state / 'down').exists():
    sys.exit('HTTP 502')
  print((state / ('refs' if 'matching-refs' in args[1] else 'tags')).read_text())
elif 'releases/tags/' in args[1]:
  print((state / 'release').read_text())
elif 'git/ref/tags/' in args[1]:
  print((state / 'target').read_text())
else:
  sys.exit(f'unexpected: {args}')
"""
# the archive checks have their own tests: unpack, and let a marker file fail the verification
MANIFEST_TOOL = """import sys, tarfile
if sys.argv[1] == 'extract':
  tarfile.open(sys.argv[2]).extractall(sys.argv[3], filter='data')
elif __import__('pathlib').Path(sys.argv[2], 'tampered').exists():
  sys.exit('Tree differs from the manifest')
"""


class TestPublishRelease(unittest.TestCase):
  def setUp(self):
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    self.base = Path(temporary.name).resolve()
    self.repo, self.gh, self.artifact = (self.base / name for name in ('repo', 'gh', 'artifact'))
    for path in (self.gh, self.artifact, self.base / 'bin'):
      path.mkdir()
    for name in ('tools/rivpilot/publish-release.sh', 'tools/rivpilot/release_notes.py', 'openpilot/system/ui/lib/rivpilot_brand.py',
                 'openpilot/common/basedir.py'):
      (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
      shutil.copy2(ROOT / name, self.repo / name)
    (self.repo / 'tools/rivpilot/trial_manifest.py').write_text(MANIFEST_TOOL)
    (self.repo / 'openpilot/common/version.h').write_text('#define COMMA_VERSION "1.0"\n')
    (self.repo / 'CHANGELOG.md').write_text(NOTES)
    for args in (['init', '-q'], ['add', '.'], ['commit', '-q', '-m', 'x']):
      subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *args], cwd=self.repo, check=True)
    self.sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=self.repo, text=True).strip()
    (self.base / 'bin/gh').write_text(GH)
    (self.base / 'bin/gh').chmod(0o755)
    for name, text in (('head', self.sha), ('refs', 'refs/tags/rivpilot-1.0-build-170'), ('tags', 'rivpilot-1.0-build-16')):
      (self.gh / name).write_text(text)
    self.package('1.0-build-17')

  def package(self, stamp, changelog=NOTES, **extra):
    tree = self.base / 'tree'
    shutil.rmtree(tree, ignore_errors=True)
    tree.mkdir()
    for name, text in {'RIVPILOT_BUILD': stamp + '\n', 'CHANGELOG.md': changelog, 'qcom-model-verification.json': '{}', **extra}.items():
      (tree / name).write_text(text)
    with tarfile.open(self.artifact / 'prebuilt.tar.gz', 'w:gz') as tar:
      tar.add(tree, arcname='.')
    digest = hashlib.sha256((self.artifact / 'prebuilt.tar.gz').read_bytes()).hexdigest()
    (self.artifact / 'prebuilt.tar.gz.sha256').write_text(f'{digest}  prebuilt.tar.gz\n')
    (self.artifact / 'receipt.json').write_text(json.dumps({'source_sha': self.sha, 'run_id': '5'}))
    for name in ASSETS[2:5]:
      (self.artifact / name).write_text('{}')

  def publish(self, kind='release', number='17', stage='', **env):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(('GITHUB_', 'GIT_'))}
    return subprocess.run([self.repo / 'tools/rivpilot/publish-release.sh', self.artifact], cwd=self.base, capture_output=True, text=True, env={
      **clean, 'PATH': f"{self.base / 'bin'}:{os.environ['PATH']}", 'FAKE_GH': str(self.gh), 'GITHUB_SHA': self.sha, 'GITHUB_RUN_ID': '5',
      'GITHUB_REF': 'refs/heads/sp-1.0', 'RIVPILOT_RELEASE_KIND': kind, 'RIVPILOT_BUILD_NUMBER': number, 'RIVPILOT_STAGE_NUMBER': stage, **env})

  def refused(self, message, **kwargs):
    result = self.publish(**kwargs)
    self.assertNotEqual(result.returncode, 0, result.stdout)
    self.assertIn(message, result.stderr + result.stdout)
    self.assertFalse((self.gh / 'release').exists())

  def test_publishes_each_kind(self):
    for kind, stage, suffix, title, flags in (('release', '', '', 'RivPilot 1.0 Build 17', '--latest'),
                                              ('rc', '1', '-rc1', 'RivPilot 1.0 Build 17 RC1', '--prerelease --latest=false'),
                                              ('dev', '2', '-dev2', 'RivPilot 1.0 Build 17 dev2', '--prerelease --latest=false')):
      with self.subTest(kind=kind):
        self.package(f'1.0-build-17{suffix}')
        result = self.publish(kind, stage=stage)
        self.assertEqual(result.returncode, 0, result.stderr)
        release = json.loads((self.gh / 'release').read_text())
        self.assertEqual((release['tag_name'], release['name']), (f'rivpilot-1.0-build-17{suffix}', title))
        self.assertEqual([asset['name'] for asset in release['assets']], list(ASSETS))
        self.assertIn(f'{title} · Source commit `{self.sha[:8]}`', release['body'])
        self.assertEqual((self.gh / 'flags').read_text(), flags)
        self.assertEqual((self.gh / 'target').read_text(), self.sha)

  def test_only_a_release_needs_the_branch_head(self):
    (self.gh / 'head').write_text('f' * 40)
    self.refused('sp-1.0 moved')
    self.package('1.0-build-17-rc1')
    self.assertEqual(self.publish('rc', stage='1').returncode, 0)

  def test_refuses_bad_inputs(self):
    self.refused('pick release_kind', kind='trial', number='')
    self.refused('only from refs/heads/sp-1.0', GITHUB_REF='refs/heads/main')
    self.refused('names Build 18', number='18')

  def test_refuses_an_existing_tag_or_release(self):
    (self.gh / 'refs').write_text('refs/tags/rivpilot-1.0-build-17')
    self.refused('already exists')
    (self.gh / 'refs').write_text('')
    (self.gh / 'tags').write_text('rivpilot-1.0-build-16\nrivpilot-1.0-build-17')
    self.refused('already exists')

  def test_an_api_error_is_not_a_free_name(self):
    (self.gh / 'down').touch()
    self.refused('HTTP 502')

  def test_refuses_another_artifact(self):
    self.refused('not from commit', GITHUB_RUN_ID='6')
    self.package('1.0-build-17-rc1')
    self.refused('the artifact is 1.0-build-17-rc1')
    self.package('1.0-build-17', changelog=NOTES.replace('older', 'newer'))
    self.refused('differ')
    self.package('1.0-build-17', tampered='')
    self.refused('Tree differs')
    self.package('1.0-build-17')
    (self.artifact / 'prebuilt.tar.gz.sha256').write_text('0' * 64 + '  prebuilt.tar.gz\n')
    self.refused('FAILED')
    self.package('1.0-build-17')
    (self.artifact / 'receipt.json').write_text(json.dumps({'source_sha': 'f' * 40, 'run_id': '5'}))
    self.refused('not from commit')

  def test_says_what_to_do_when_github_refuses_the_token(self):
    (self.gh / 'refuse').touch()
    self.refused('docs/RELEASING.md')


if __name__ == '__main__':
  unittest.main()
