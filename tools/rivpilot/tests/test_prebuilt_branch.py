"""promote-prebuilt-branch.sh against bare repositories on this disk. Nothing here reaches the network."""
import io
import json
import os
import re
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from openpilot.common.rivpilot_channels import LEGACY_PREBUILT_BRANCH

from tools.rivpilot import prebuilt_branch, publish_github, trial_manifest
from tools.rivpilot.prebuilt_branch import BRANCH, Repository, promote
from tools.rivpilot.publish_github import GitHubError
from tools.rivpilot.release_assets import archive_names, asset_names
from tools.rivpilot.release_notes import ROOT, build_stamp, parse_inputs, release_tag
from tools.rivpilot.tests.fake_github import FakeGitHub
from tools.rivpilot.tests.package import NOTES, PackageTestCase, git

REF = f'refs/heads/{BRANCH}'


def built_files(tree):
  """What git would change or drop on its own: ignored files, line endings, modes, links and empty directories."""
  (tree / '.gitignore').write_text('*.so\n/prebuilt\n*.json\n')
  (tree / 'lib.so').write_bytes(b'\x7fELF\r\n\x00\xff')
  (tree / 'crlf.txt').write_bytes(b'one\r\ntwo\n')
  (tree / 'keyword.txt').write_bytes(b'$Id$ $Format:%H$\n')
  (tree / 'run.sh').write_text('#!/bin/sh\n')
  (tree / 'run.sh').chmod(0o755)
  (tree / 'link').symlink_to('openpilot/common')
  (tree / 'a file, "quoted" é').write_text('x')
  (tree / 'empty/inner').mkdir(parents=True)


class TestPromote(PackageTestCase):
  def setUp(self):
    super().setUp()
    self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
    self.remote = self.base / 'remote.git'
    git(self.base, 'init', '-q', '--bare', str(self.remote))
    self.github = FakeGitHub('')
    for module in (prebuilt_branch, publish_github):
      self.enterContext(patch.object(module, 'gh', self.github))
    self.enterContext(patch.dict(os.environ, {'GH_TOKEN': 'not-a-real-token', 'GITHUB_REPOSITORY': 'mcflycodes/RivPilot'}))

  def release(self, number='17', kind='release', stage='', add=built_files):
    """Publish a build on the fake GitHub. Returns its tag; self.package is where it was built."""
    self.package = Path(tempfile.mkdtemp(dir=self.base))
    artifact = self.artifact(self.package, kind, number, stage, add=add)
    stamp = (self.package / 'tree/RIVPILOT_BUILD').read_text().strip()
    self.sha = json.loads((artifact / 'receipt.json').read_text())['source_sha']
    tag = f'rivpilot-{stamp}'
    self.github.add_release(tag, trial_manifest.format_version(stamp), self.sha, '', draft=False, prerelease=kind != 'release',
                            files=[artifact / name for name in asset_names(tag)])
    return tag

  def promote(self, tag, directory=None, remote=None, *, branch=BRANCH, allow_create=True):
    output = io.StringIO()
    with redirect_stdout(output):
      promote(tag, remote or str(self.remote), directory, branch=branch, allow_create=allow_create)
    return output.getvalue()

  def test_transferred_repository_promotes_to_its_canonical_remote(self):
    repo = 'RivPilot/RivPilot'
    self.github = FakeGitHub('', repo)
    tag = self.release()
    output = io.StringIO()
    # Exercise release verification and capture the destination without making a network push.
    with (patch.dict(os.environ, {'GITHUB_REPOSITORY': repo}),
          patch.object(prebuilt_branch, 'gh', self.github), patch.object(publish_github, 'gh', self.github),
          patch.object(prebuilt_branch, 'promote_tree', return_value={'release': self.sha, 'dev': self.sha}) as push,
          redirect_stdout(output)):
      promote(tag, None, allow_create=True)
    self.assertEqual(push.call_args.args[3], f'https://github.com/{repo}.git')
    self.assertEqual(push.call_args.kwargs['repo'], repo)
    self.assertEqual(push.call_args.kwargs['branches'], ('release', 'dev'))
    self.assertIn(('release', 'download', tag, '--repo', repo), [call[:5] for call in self.github.calls])
    self.assertIn(f'https://github.com/{repo}/commit/{self.sha}', output.getvalue())

  def head(self, branch=BRANCH):
    return subprocess.run(['git', 'rev-parse', '-q', '--verify', f'refs/heads/{branch}'], cwd=self.remote, capture_output=True, text=True,
                          check=False, timeout=30).stdout.strip()

  def refused(self, message, tag, error=ValueError, **kwargs):
    before = [self.head(branch) for branch in prebuilt_branch.PROMOTION_BRANCHES]
    with self.assertRaisesRegex(error, message):
      self.promote(tag, **kwargs)
    self.assertEqual([self.head(branch) for branch in prebuilt_branch.PROMOTION_BRANCHES], before)

  def test_a_clone_is_the_package(self):
    for url in (str(self.remote), f'file://{self.remote}'):
      git(self.remote, 'update-ref', '-d', REF)
      tag = self.release()
      self.assertIn(f'{BRANCH} now holds RivPilot 1.0 Build 17', self.promote(tag, remote=url))
      clone = Path(tempfile.mkdtemp(dir=self.base)) / 'clone'
      git(self.base, 'clone', '-q', '--depth', '1', '--branch', BRANCH, f'file://{self.remote}', str(clone))
      self.assertEqual(git(clone, 'status', '--porcelain', '--ignored'), '')
      self.assertEqual(git(clone, 'rev-parse', '--abbrev-ref', 'HEAD'), BRANCH)  # what the updater follows

      tree = self.package / 'tree'
      expected = trial_manifest.entries(tree)
      git_dir = clone / '.git'
      git_dir.rename(self.base / f'moved-{clone.parent.name}')
      trial_manifest.normalize_modes(clone)  # git records only the executable bit, the umask decides the rest
      self.assertEqual((clone / 'build.json').read_bytes(), (tree / 'build.json').read_bytes())
      self.assertEqual((clone / 'prebuilt').read_bytes(), b'')
      self.assertEqual(os.readlink(clone / 'link'), 'openpilot/common')
      self.assertEqual([stat.S_IMODE((clone / name).stat().st_mode) for name in ('run.sh', 'lib.so')], [0o755, 0o644])
      self.assertEqual({name: entry for name, entry in expected.items() if name not in ('empty', 'empty/inner')}, trial_manifest.entries(clone))
      # with git's missing empty directories made, the strict check passes on the clone too
      (clone / 'empty/inner').mkdir(parents=True)
      trial_manifest.normalize_modes(clone)
      trial_manifest.verify(clone, self.package / 'output/receipt.json')

  def test_history_and_provenance(self):
    self.assertEqual(self.head(), '')
    commits = []
    for number in ('17', '18', '20'):
      # each package replaces the last one entirely
      tag = self.release(number, add=lambda tree, number=number: (tree / f'only-{number}').write_text('x'))
      self.promote(tag)
      commits.insert(0, self.head())
      self.assertEqual(git(self.remote, 'log', '--format=%an <%ae>|%cn|%B', '-1', REF),
                       'github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com>|github-actions[bot]|' +
                       f'RivPilot 1.0 Build {number}\n\nSource: {self.sha}\nRelease: https://github.com/mcflycodes/RivPilot/releases/tag/{tag}\n' +
                       f"Manifest-SHA256: {trial_manifest.digest(self.package / 'tree' / trial_manifest.MANIFEST)}")
      self.assertEqual(git(self.remote, 'ls-tree', '--name-only', REF).count('only-'), 1)
    self.assertEqual(git(self.remote, 'rev-list', '--parents', REF).splitlines(), [f'{commits[0]} {commits[1]}', f'{commits[1]} {commits[2]}', commits[2]])
    self.assertEqual(git(self.remote, 'for-each-ref', '--format=%(refname)'), REF)

  def test_a_second_run_pushes_nothing(self):
    tag = self.release()
    self.promote(tag)
    self.refused('is not newer', tag)
    self.refused('is not newer', tag, directory=self.package / 'output')

  def test_the_branch_never_goes_back(self):
    old, new = self.release('17'), self.release('18')
    self.promote(new)
    self.refused('is not newer', old)
    # the same number with other content is not that release
    self.github.releases, self.github.tags = [], {}
    self.refused('is not newer', self.release('18', add=lambda tree: None))

  def test_version_order(self):
    self.assertEqual(sorted(['1.10-build-1', '1.0-build-100', '1.0-build-9', '2.0-build-1', '1.1-build-1', '1.0-build-17'], key=prebuilt_branch.version_order),
                     ['1.0-build-9', '1.0-build-17', '1.0-build-100', '1.1-build-1', '1.10-build-1', '2.0-build-1'])
    for stamp in ('1.0-build-17-rc1', '1.0-trial-1-1', None):
      with self.assertRaisesRegex(ValueError, 'not an official release'):
        prebuilt_branch.version_order(stamp)

  def test_only_official_releases(self):
    self.refused('cannot go on release', self.release(kind='rc', stage='1'))
    self.refused('cannot go on release', self.release(kind='dev', stage='1'))
    for tag in ('rivpilot-1.0-trial-123-2', 'rivpilot-1.0-build-0', 'rivpilot-1.0-build-17\n', 'rivpilot-1x0-build-17', '--help', ''):
      self.refused('not a numbered RivPilot', tag)
    tag = self.release()
    for kind in ('rc', 'dev', 'trial'):
      with patch.dict(os.environ, {'RIVPILOT_RELEASE_KIND': kind}):
        self.refused('does not match the requested release kind', tag)
    # the package decides too, not just the tag
    for change in ({'prerelease': True}, {'name': 'RivPilot 1.0 Build 17 RC1'}):
      with patch.dict(self.github.by_tag(tag), change):
        self.refused('not a matching published GitHub Release', tag)
    with patch.dict(self.github.by_tag(tag), draft=True):
      self.refused('404', tag, GitHubError)
    candidate = self.release('17', 'rc', '2')
    directory = self.package / 'output'
    candidate_archive, candidate_checksum = archive_names(candidate)
    archive, checksum = archive_names(tag)
    (directory / candidate_archive).rename(directory / archive)
    (directory / checksum).write_text((directory / candidate_checksum).read_text().replace(candidate_archive, archive))
    self.refused('the package is 1.0-build-17-rc2', tag, directory=directory)

  def test_files_must_be_the_published_ones(self):
    tag = self.release()
    published = self.package / 'output'
    self.github.releases[0]['assets'][-1]['digest'] = 'sha256:' + '0' * 64
    self.refused("differ from the published release: \\['receipt.json'\\]", tag, directory=published)
    del self.github.releases[0]['assets'][-1]
    self.refused('receipt.json is missing', tag)
    self.refused('differ from the published release', tag, directory=published)

    tag = self.release('18')
    self.github.tags[tag] = 'f' * 40
    self.refused('does not point at the commit', tag)
    self.github.tags[tag] = self.sha
    (self.package / 'output/prebuilt.tar.gz.sha256').write_text('0' * 64 + '  prebuilt.tar.gz\n')
    self.refused('does not match', tag, directory=self.package / 'output')

  def test_a_changed_tree_is_not_pushed(self):
    tag = self.release()
    add = Repository.git

    def tamper(repository, *args, **kwargs):
      if 'add' in args:
        (Path(kwargs['cwd']) / 'lib.so').write_bytes(b'other')
      return add(repository, *args, **kwargs)

    with patch.object(Repository, 'git', tamper):
      self.refused('Tree differs from the manifest', tag)

  def test_files_that_would_change_a_checkout_are_refused(self):
    for name in ('.gitattributes', 'lib/.gitattributes', '.github/workflows/x.yaml', '.gitmodules'):
      def add(tree, name=name):
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text('* text\n')

      self.github.releases, self.github.tags = [], {}
      self.refused('cannot be on the branch', self.release(add=add))
    self.assertIsNone(prebuilt_branch.UNSAFE.fullmatch('panda/.gitignore'))
    self.assertIsNone(prebuilt_branch.UNSAFE.fullmatch('tinygrad_repo/.github/actions/x.yml'))

  def race(self, at):
    """Let someone else push just before the at-th question where the branch is. Returns their commit."""
    head, calls = Repository.head, []
    other = Path(tempfile.mkdtemp(dir=self.base))
    exists = self.head()
    git(other, *(['clone', '-q', '--branch', BRANCH, str(self.remote), '.'] if exists else ['init', '-q']))
    git(other, 'commit', '-q', '--allow-empty', '-m', 'someone else')

    def read(repository, branch=BRANCH):
      calls.append(1)
      if len(calls) == at:
        git(other, 'push', '-q', str(self.remote), f'HEAD:{REF}')
      return head(repository, branch)

    self.enterContext(patch.object(Repository, 'head', read))
    return git(other, 'rev-parse', 'HEAD')

  def test_someone_else_pushes_first(self):
    for existing in (False, True):
      with self.subTest(existing=existing):
        tag = self.release('18' if existing else '17')
        if existing:
          git(self.remote, 'update-ref', '-d', REF)
          self.promote(self.release('17'))
        with patch.object(Repository, 'head', Repository.head):
          theirs = self.race(2)
          with self.assertRaisesRegex(ValueError, 'moved in the meantime'):
            self.promote(tag)
          self.assertEqual(self.head(), theirs)

  def test_a_push_is_never_forced(self):
    for existing in (False, True):
      with self.subTest(existing=existing):
        if existing:
          git(self.remote, 'update-ref', '-d', REF)
          self.promote(self.release('17'))
        tag = self.release('18')
        other = self.base / f'other-{existing}'
        git(self.base, *(['clone', '-q', '--branch', BRANCH, str(self.remote), str(other)] if existing else ['init', '-q', str(other)]))
        git(other, 'commit', '-q', '--allow-empty', '-m', 'someone else')
        network = Repository.git_remote

        def push(repository, *args, network=network, other=other):
          if args[0] == 'push':  # after the last look at the branch
            assert not any('force' in arg or arg.startswith('+') for arg in args)
            git(other, 'push', '-q', str(self.remote), f'HEAD:{REF}')
          return network(repository, *args)

        with patch.object(Repository, 'git_remote', push), self.assertRaisesRegex(GitHubError, 'rejected'):
          self.promote(tag)
        self.assertEqual(self.head(), git(other, 'rev-parse', 'HEAD'))

  def test_a_lost_push_answer(self):
    network = Repository.git_remote

    def push(repository, *args):
      result = network(repository, *args)
      if args[0] == 'push':
        raise GitHubError('no answer')
      return result

    with patch.object(Repository, 'git_remote', push):
      self.assertIn('now holds', self.promote(self.release()))
    self.assertTrue(self.head())

  def test_explicit_channel_seed_and_default_official_promotion(self):
    tag = self.release('18')
    self.refused('release does not exist', tag, branch=None, allow_create=False)
    self.promote(tag, branch='release', allow_create=True)
    self.assertFalse(self.head('dev'))
    stable = self.head()
    tag = self.release('19')
    self.refused('dev does not exist', tag, branch=None, allow_create=False)
    self.promote(self.release('18', kind='rc', stage='1'), branch='dev', allow_create=True)
    older_dev = self.head('dev')
    output = self.promote(tag, branch=None, allow_create=False)
    self.assertLess(output.index('release now holds'), output.index('dev now holds'))
    self.assertEqual(git(self.remote, 'rev-parse', 'release^'), stable)
    self.assertEqual(git(self.remote, 'rev-parse', 'dev^'), older_dev)
    self.assertEqual(git(self.remote, 'rev-parse', 'release^{tree}'), git(self.remote, 'rev-parse', 'dev^{tree}'))
    version = json.loads(git(self.remote, 'show', 'dev:build.json'))
    self.assertEqual((version['channel'], version['openpilot']['version']), ('main', 'RivPilot 1.0 Build 19'))

  def test_dev_channel_order_and_prerelease_flags(self):
    tags = {}
    for number, kind, stage in (('18', 'release', ''), ('19', 'dev', '1'), ('19', 'dev', '2'), ('19', 'rc', '1'),
                                ('19', 'rc', '2'), ('19', 'release', ''), ('20', 'dev', '1')):
      tag = self.release(number, kind, stage)
      if kind != 'release':
        self.refused('cannot go on release', tag)
        with patch.dict(self.github.by_tag(tag), prerelease=False):
          self.refused('not a matching published GitHub Release', tag, branch=None)
      previous_stable = self.head()
      self.promote(tag, branch=None)
      if kind != 'release':
        self.assertEqual(self.head(), previous_stable)
      self.assertEqual(json.loads(git(self.remote, 'show', 'dev:build.json'))['rivpilot']['stamp'], tag.removeprefix('rivpilot-'))
      for earlier in tags.values():
        self.refused('is not newer', earlier, branch='dev')
      self.refused('is not newer', tag, branch='dev')
      tags[number, kind, stage] = tag

  def test_ahead_dev_prevents_partial_stable_update(self):
    self.promote(self.release('18'), branch=None)
    self.promote(self.release('20', 'dev', '1'), branch=None)
    self.refused('dev holds 1.0-build-20-dev1', self.release('19'), branch=None)

  def test_a_racing_dev_push_cannot_partially_advance_release(self):
    self.promote(self.release('18'), branch=None)
    stable = self.head()
    other = self.base / 'other'
    git(self.base, 'clone', '-q', '--branch', 'dev', str(self.remote), str(other))
    git(other, 'commit', '-q', '--allow-empty', '-m', 'someone else')
    network = Repository.git_remote

    def push(repository, *args):
      if args[0] == 'push':
        self.assertIn('--atomic', args)
        self.assertFalse(any('force' in arg or arg.startswith('+') for arg in args))
        git(other, 'push', '-q', str(self.remote), 'HEAD:refs/heads/dev')
      return network(repository, *args)

    with patch.object(Repository, 'git_remote', push), self.assertRaisesRegex(GitHubError, 'rejected'):
      self.promote(self.release('19'), branch=None)
    self.assertEqual(self.head(), stable)
    self.assertEqual(self.head('dev'), git(other, 'rev-parse', 'HEAD'))

  def test_legacy_mirror_is_explicit_official_and_append_only(self):
    tag = self.release('18')
    self.promote(tag, branch=None)
    self.assertFalse(self.head(LEGACY_PREBUILT_BRANCH))
    self.refused('existing legacy branch', tag, branch=LEGACY_PREBUILT_BRANCH)
    git(self.remote, 'update-ref', f'refs/heads/{LEGACY_PREBUILT_BRANCH}', self.head())
    legacy, stable, dev = self.head(LEGACY_PREBUILT_BRANCH), self.head(), self.head('dev')
    self.refused('cannot go on', self.release('19', 'rc', '1'), branch=LEGACY_PREBUILT_BRANCH)
    self.refused('cannot go on', tag, branch='rivpilot')
    self.promote(self.release('19'), branch=LEGACY_PREBUILT_BRANCH)
    self.assertEqual(git(self.remote, 'rev-parse', f'{LEGACY_PREBUILT_BRANCH}^'), legacy)
    self.assertEqual((self.head(), self.head('dev')), (stable, dev))
    self.refused('is not newer', tag, branch=LEGACY_PREBUILT_BRANCH)

  def test_the_token_stays_out_of_files_and_arguments(self):
    seen, run = [], subprocess.run

    def record(args, **kwargs):
      seen.append((args, kwargs))
      return run(args, **kwargs)

    with tempfile.TemporaryDirectory() as directory, patch.object(prebuilt_branch.subprocess, 'run', record):
      repository = Repository(directory, str(self.remote))
      repository.head()
      askpass = Path(repository.network['GIT_ASKPASS'])
      self.assertEqual(stat.S_IMODE(askpass.stat().st_mode), 0o700)
      for prompt, answer in (("Username for 'https://github.com': ", 'x-access-token'), ("Password for 'https://x@github.com': ", 'not-a-real-token')):
        self.assertEqual(run([askpass, prompt], env=repository.network, capture_output=True, text=True, check=True, timeout=30).stdout, answer)
      for path in Path(directory).rglob('*'):
        if path.is_file():
          self.assertNotIn(b'not-a-real-token', path.read_bytes())
      self.assertFalse(any('not-a-real-token' in str(arg) for args, _ in seen for arg in args))
      self.assertTrue(all(kwargs['timeout'] for _, kwargs in seen))
    with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ):
      del os.environ['GH_TOKEN']
      self.assertNotIn('GIT_ASKPASS', Repository(directory, str(self.remote)).network)
    with self.assertRaisesRegex(ValueError, 'not a git remote'):
      Repository(self.base, '--upload-pack=x')

  def test_command_line(self):
    script = ROOT / 'tools/rivpilot/promote-prebuilt-branch.sh'
    result = subprocess.run([script, '--help'], cwd=self.base, capture_output=True, text=True, check=False, timeout=30)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('--artifact-dir', result.stdout)
    self.assertIn('--allow-create', result.stdout)
    self.assertIn('--branch {release,dev,rivpilot-1.0-prebuilt}', result.stdout)
    result = subprocess.run([script, 'rivpilot-1.0-trial-17-1'], cwd=self.base, capture_output=True, text=True, check=False, timeout=30)
    self.assertNotEqual(result.returncode, 0)
    self.assertIn('is not a numbered RivPilot', result.stderr)
    self.assertNotIn('Traceback', result.stderr)


class TestWorkflow(unittest.TestCase):
  def test_who_may_publish(self):
    workflow = yaml.safe_load((ROOT / '.github/workflows/build-prebuilt-arm.yaml').read_text())
    jobs = workflow['jobs']
    self.assertEqual(workflow['permissions'], {'contents': 'read'})
    self.assertEqual({name: job['permissions'] for name, job in jobs.items()},
                     {'build': {'contents': 'read'}, 'publish': {'contents': 'write'}, 'promote-branch': {'contents': 'write'}})
    guard = "(github.repository == 'mcflycodes/RivPilot' || github.repository == 'RivPilot/RivPilot')"
    self.assertEqual(jobs['build']['if'], guard)
    common = guard + " && inputs.publish_release == true && "
    self.assertEqual(jobs['publish']['if'], '${{ ' + common + "inputs.release_kind != 'trial' && needs.build.result == 'success' }}")
    # Promotion is serialized and runs only once a numbered build is published.
    promote = jobs['promote-branch']
    self.assertEqual(promote['if'], '${{ ' + common + "inputs.release_kind != 'trial' && needs.publish.result == 'success' }}")
    self.assertEqual(promote['needs'], 'publish')
    self.assertEqual(promote['concurrency'], {'group': 'rivpilot-channel-promote', 'cancel-in-progress': False})
    self.assertEqual(promote['steps'][-1]['run'], 'tools/rivpilot/promote-prebuilt-branch.sh "$TAG"')
    self.assertEqual(promote['steps'][-1]['env']['TAG'], '${{ needs.publish.outputs.tag }}')
    for job in jobs.values():
      for step in job['steps']:
        if 'uses' in step:
          self.assertRegex(step['uses'], r'@[0-9a-f]{40}$')
        if step.get('uses', '').startswith('actions/checkout'):
          self.assertIs(step['with']['persist-credentials'], False)

  def test_numbers_as_typed_are_only_read_by_the_check(self):
    """' 17 ' is accepted, so every step after the check must use its outputs, or the names would not agree."""
    path = ROOT / '.github/workflows/build-prebuilt-arm.yaml'
    jobs = yaml.safe_load(path.read_text())['jobs']
    for name in ('build_number', 'stage_number'):
      self.assertEqual(path.read_text().count(f'inputs.{name}'), 1)
    steps = jobs['build']['steps']
    index = next(i for i, step in enumerate(steps) if step.get('id') == 'names')
    self.assertIn('build-trial-arm.sh', steps[index + 1]['run'])

    def resolve(text, **known):
      return re.sub(r'\$\{\{ (\S+) \}\}', lambda match: known.get(match[1], match[0]), text)

    for kind, number, stage, tag in (('release', ' 17 ', '', 'rivpilot-1.0-build-17'), ('rc', '17 ', ' 2', 'rivpilot-1.0-build-17-rc2'), ('trial', '', '', '')):
      with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / 'output'
        (Path(directory) / 'CHANGELOG.md').write_text(NOTES + '\n\nolder\n')
        typed = {f'inputs.{name}': value for name, value in (('build_number', number), ('stage_number', stage), ('publish_release', 'false'))}
        env = {name: resolve(value, **typed) for name, value in steps[index]['env'].items()}
        script = steps[index]['run'].replace('validate-inputs', f"validate-inputs --changelog '{directory}/CHANGELOG.md'")
        subprocess.run(['bash', '-ec', script], cwd=ROOT, check=True, capture_output=True, timeout=30,
                       env={**os.environ, **env, 'RIVPILOT_RELEASE_KIND': kind, 'PYTHONPATH': str(ROOT), 'GITHUB_OUTPUT': str(output)})
        outputs = dict(line.split('=', 1) for line in output.read_text().splitlines())
        self.assertEqual((outputs['build_number'], outputs['stage_number'], outputs['tag']), (number.strip(), stage.strip(), tag))

        # through the jobs, as GitHub hands the values on
        known = {f'steps.names.outputs.{name}': value for name, value in outputs.items()}
        for job, needs in (('build', 'build'), ('publish', 'publish')):
          known |= {f'needs.{needs}.outputs.{name}': resolve(value, **known) for name, value in jobs[job]['outputs'].items()}
        for step in (steps[index + 1], jobs['publish']['steps'][-1]):
          env = {name: resolve(value, **known) for name, value in step['env'].items()}
          inputs = parse_inputs(kind, env['RIVPILOT_BUILD_NUMBER'], env['RIVPILOT_STAGE_NUMBER'])
          self.assertEqual([env['RIVPILOT_BUILD_NUMBER'], env['RIVPILOT_STAGE_NUMBER']], [str(value or '') for value in inputs[1:]])
          if tag:
            self.assertEqual(release_tag(build_stamp(ROOT, inputs, '1', '1')), tag)
        self.assertEqual(resolve(jobs['promote-branch']['steps'][-1]['env']['TAG'], **known), tag)


if __name__ == '__main__':
  unittest.main()
