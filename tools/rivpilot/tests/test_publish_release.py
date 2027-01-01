"""publish-release.sh with a GitHub that lives in memory. Nothing here reaches the network."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools.rivpilot import publish_github
from tools.rivpilot.publish_github import GitHubError
from tools.rivpilot.release_assets import archive_names, asset_names
from tools.rivpilot.release_notes import ROOT
from tools.rivpilot.tests.fake_github import FakeGitHub
from tools.rivpilot.tests.package import NOTES, PackageTestCase, git

TAG = 'rivpilot-1.0-build-17'
ASSETS = asset_names(TAG)
TITLE = 'RivPilot 1.0 Build 17'


class TestPublishRelease(PackageTestCase):
  def setUp(self):
    super().setUp()
    self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
    self.package()
    self.enterContext(patch.object(publish_github.time, 'sleep'))

  def package(self, kind='release', number='17', stage='', *, repository='mcflycodes/RivPilot', **kwargs):
    """Build a package and check out its commit, with an empty GitHub. Returns that GitHub."""
    directory = Path(tempfile.mkdtemp(dir=self.base))
    self.directory = self.artifact(directory, kind, number, stage, repository=repository, **kwargs)
    self.checkout, self.inputs = directory / 'source', (kind, number, stage)
    self.sha = git(self.checkout, 'rev-parse', 'HEAD')
    self.github = FakeGitHub(self.sha, repository)
    return self.github

  def publish(self, **env):
    kind, number, stage = self.inputs
    clean = {name: value for name, value in os.environ.items() if not name.startswith(('GITHUB_', 'GIT_', 'RIVPILOT_'))}
    env = {**clean, 'RIVPILOT_RELEASE_KIND': kind, 'RIVPILOT_BUILD_NUMBER': number, 'RIVPILOT_STAGE_NUMBER': stage, **env}
    output = io.StringIO()
    with (patch.dict(os.environ, env, clear=True), patch.object(publish_github, 'gh', self.github), patch.object(publish_github, 'ROOT', self.checkout),
          patch('sys.argv', ['publish-release.sh', str(self.directory)]), redirect_stdout(output)):
      publish_github.main()
    return output.getvalue()

  def refused(self, message, error=ValueError, **env):
    with self.assertRaisesRegex(error, message):
      self.publish(**env)

  def untouched(self, message, **env):
    """Refused before anything is written."""
    before = json.dumps(self.github.releases)
    self.refused(message, **env)
    self.assertEqual(self.github.writes(), [])
    self.assertEqual(json.dumps(self.github.releases), before)

  def body(self):
    return publish_github.render_github_notes(NOTES, self.sha)

  def assert_published(self, tag=TAG, title=TITLE, prerelease=False):
    release, = self.github.releases
    self.assertEqual((release['tag_name'], release['name'], release['draft'], release['prerelease']), (tag, title, False, prerelease))
    self.assertEqual(release['latest'], 'false' if prerelease else 'true')
    self.assertEqual(self.github.tags, {tag: self.sha})
    self.assertEqual(sorted(asset['name'] for asset in release['assets']), sorted(asset_names(tag)))
    for asset in release['assets']:
      content = (self.directory / asset['name']).read_bytes()
      self.assertEqual((asset['state'], asset['size'], asset['digest']), ('uploaded', len(content), f'sha256:{hashlib.sha256(content).hexdigest()}'))
    archive, checksum = archive_names(tag)
    self.assertIn(f'Download `{archive}` and `{checksum}`', release['body'])
    self.assertIn(f'{title} · Source commit `{self.sha[:8]}`', release['body'])

  def test_publishes_each_kind_through_a_draft(self):
    for kind, stage, suffix, name in (('release', '', '', ''), ('rc', '1', '-rc1', ' RC1'), ('dev', '2', '-dev2', ' dev2')):
      with self.subTest(kind=kind):
        github = self.package(kind, '17', stage)
        self.assertIn(f'Published and verified: https://github.com/mcflycodes/RivPilot/releases/tag/{TAG}{suffix}', self.publish())
        self.assert_published(TAG + suffix, TITLE + name, kind != 'release')
        # an empty draft, six uploads that replace nothing, and publishing last
        self.assertEqual(github.steps(), ['release create', *(f'upload {name}' for name in asset_names(TAG + suffix)), 'publish'])

  def test_transferred_repository_publishes_through_its_own_draft(self):
    repo = 'RivPilot/RivPilot'
    github = self.package(repository=repo)
    self.assertIn(f'Published and verified: https://github.com/{repo}/releases/tag/{TAG}', self.publish(GITHUB_REPOSITORY=repo))
    self.assert_published()
    self.assertEqual(github.steps(), ['release create', *(f'upload {name}' for name in ASSETS), 'publish'])

  def test_transferred_repository_rejects_old_repository_upload_url(self):
    repo = 'RivPilot/RivPilot'
    self.package(repository=repo)
    release = self.github.add_release(TAG, TITLE, self.sha, self.body(), draft=True)
    release['upload_url'] = release['upload_url'].replace(f'/{repo}/', '/mcflycodes/RivPilot/')
    self.untouched('unexpected upload address', GITHUB_REPOSITORY=repo)

  def test_unsupported_repository_is_refused_before_github_calls(self):
    self.untouched('unsupported GITHUB_REPOSITORY for RivPilot release: someone-else/RivPilot', GITHUB_REPOSITORY='someone-else/RivPilot')
    self.assertEqual(self.github.calls, [])

  def test_new_official_release_requires_versioned_assets(self):
    self.package('release', '19')
    tag = 'rivpilot-1.0-build-19'
    archive, checksum = archive_names(tag)
    self.assertEqual((archive, checksum), (f'{tag}.tar.gz', f'{tag}.tar.gz.sha256'))
    path = self.directory / archive
    old_path = path.rename(self.directory / 'prebuilt.tar.gz')
    self.untouched(f'{archive} is missing')
    old_path.rename(path)
    record = (self.directory / checksum).read_text()
    (self.directory / checksum).write_text(record.replace(archive, 'prebuilt.tar.gz'))
    self.untouched('must be exactly one line')
    (self.directory / checksum).write_text(record)
    self.publish()
    self.assert_published(tag, 'RivPilot 1.0 Build 19')

  def test_refuses_a_checksum_file_that_vouches_for_something_else(self):
    checksum = self.directory / 'prebuilt.tar.gz.sha256'
    good = checksum.read_text()
    receipt = hashlib.sha256((self.directory / 'receipt.json').read_bytes()).hexdigest()
    for text in (f'{receipt}  receipt.json\n', f'{good}{receipt}  receipt.json\n', f'\n{good}', f'{good}\n', good * 2,
                 good.replace('prebuilt', '/tmp/prebuilt'), good.replace('prebuilt', './prebuilt'), good.upper(),
                 good[1:], good.replace('  ', '   '), good.replace('\n', '\r\n'), '\n'):
      with self.subTest(text=text):
        checksum.write_text(text)
        self.untouched('exactly one line')
        self.assertEqual(self.github.calls, [])
    checksum.write_text(f'{receipt}  prebuilt.tar.gz\n')
    self.untouched('does not match')
    self.assertEqual(self.github.calls, [])
    for text in (good.replace('  ', ' *'), good.replace('  ', ' '), good.strip()):
      checksum.write_text(text)
      publish_github.check_files(self.directory)

  def test_refuses_a_missing_empty_or_linked_file(self):
    for name in ASSETS:
      with self.subTest(name=name):
        self.package()
        path = self.directory / name
        path.rename(self.base / 'elsewhere')
        self.untouched(f'{name} is missing')
        path.symlink_to(self.base / 'elsewhere')
        self.untouched(f'{name} must be a regular')
        path.unlink()
        path.touch()
        self.untouched(f'{name} must be a regular')
        self.assertEqual(self.github.calls, [])

  def test_refuses_another_package(self):
    self.untouched('not from this run', GITHUB_RUN_ID='6')
    self.untouched('GITHUB_SHA', GITHUB_SHA='f' * 40)
    self.untouched('only from refs/heads/main', GITHUB_REF='refs/heads/sp-1.0')
    self.untouched('set RIVPILOT_RELEASE_KIND', RIVPILOT_RELEASE_KIND='')
    self.untouched('never published', RIVPILOT_RELEASE_KIND='trial', RIVPILOT_BUILD_NUMBER='')
    self.untouched('the package is 1.0-build-17, not 1.0-build-18', RIVPILOT_BUILD_NUMBER='18')
    rc_archive, rc_checksum = archive_names(f'{TAG}-rc1')
    archive, checksum = archive_names(TAG)
    (self.directory / rc_archive).write_bytes((self.directory / archive).read_bytes())
    (self.directory / rc_checksum).write_text((self.directory / checksum).read_text().replace(archive, rc_archive))
    self.untouched('the package is 1.0-build-17, not 1.0-build-17-rc1', RIVPILOT_RELEASE_KIND='rc', RIVPILOT_STAGE_NUMBER='1')
    git(self.checkout, 'commit', '-q', '--allow-empty', '-m', 'later')
    self.untouched('the package is from commit')
    (self.checkout / '.git').rename(self.base / 'git')
    self.untouched('is not a git checkout')
    self.package()
    (self.checkout / 'CHANGELOG.md').write_text('edited')
    self.untouched('CHANGELOG.md differs')
    self.package()
    (self.directory / 'qcom-model-verification.json').write_text('{"other": 1}')
    self.untouched('differs from the one in the package')
    receipt = json.loads((self.directory / 'receipt.json').read_text())
    (self.directory / 'receipt.json').write_text(json.dumps({**receipt, 'manifest_sha256': '0' * 64}))
    self.untouched('manifest digest')
    self.assertEqual(self.github.calls, [])

  def test_only_a_release_needs_the_branch_head(self):
    self.github.head = 'f' * 40
    self.untouched('main moved')
    assert 'repos/mcflycodes/RivPilot/branches/main' in self.github.calls[-1]
    self.package('rc', '17', '1').head = 'f' * 40
    self.publish()

  def test_the_branch_is_checked_again_before_publishing(self):
    self.before_publishing(lambda: setattr(self.github, 'head', 'f' * 40))
    self.refused('main moved')
    self.assertTrue(self.github.releases[0]['draft'])
    self.assertEqual(self.github.tags, {})

  def before_publishing(self, change):
    """Do this during the second check of the branch, the last thing before the draft is made public."""
    self.github.branch_checks = [lambda: None, change]

  def test_a_draft_that_changes_at_the_last_moment_is_not_published(self):
    def drop(github):
      del github.releases[0]['assets'][-1]

    for change, message in ((lambda github: github.releases[0].update(body='edited'), 'notes differ'),
                            (lambda github: github.releases[0].update(target_commitish='f' * 40), 'it is for commit'),
                            (lambda github: github.releases[0].update(tag_name='x'), 'tag_name is'),
                            (lambda github: github.tags.update({TAG: 'f' * 40}), 'already points at'),
                            (lambda github: github.releases[0]['assets'][0].update(digest='sha256:' + '0' * 64), "files changed: \\['prebuilt.tar.gz'\\]"),
                            (drop, "files changed: \\['receipt.json'\\]")):
      with self.subTest(message=message):
        github, after = self.package(), []
        self.before_publishing(lambda github=github, change=change, after=after: (change(github), after.append(json.dumps(github.releases))))
        self.refused(message)
        self.assertNotIn('publish', github.steps())
        self.assertEqual(github.steps()[-1], 'upload receipt.json')
        self.assertEqual([json.dumps(github.releases)], after)  # left as it was found
        self.assertTrue(github.releases[0]['draft'])

  def on_download(self, action):
    """Without a digest, the files are compared by downloading them. Do this during each download."""
    self.github.digests = False
    answer = self.github._answer

    def with_action(args, stdout):
      if 'Accept: application/octet-stream' in args:
        action()
      return answer(args, stdout)

    self.github._answer = with_action

  def test_notes_edited_during_a_download_are_not_published(self):
    for number in range(1, len(ASSETS) + 1):
      with self.subTest(download=number):
        github, downloads = self.package(), []

        def edit(github=github, downloads=downloads, number=number):
          downloads.append(1)
          if len(downloads) == number:
            github.releases[0]['body'] = 'edited'

        self.on_download(edit)
        self.refused('notes differ')
        release, = github.releases
        self.assertEqual((release['draft'], release['body'], len(downloads)), (True, 'edited', len(ASSETS)))
        self.assertEqual(github.steps(), ['release create', *(f'upload {name}' for name in ASSETS)])
        self.assertEqual(github.tags, {})

  def test_nothing_is_downloaded_after_the_last_check_of_the_branch(self):
    downloads = {'before': 0, 'after': 0, 'public': 0}
    phase = ['before']

    def count():
      if self.github.releases[0]['draft']:
        downloads[phase[0]] += 1
        if phase[0] == 'after':
          self.github.releases[0]['body'] = 'edited'  # what a slow download there would let through
      else:
        downloads['public'] += 1  # reading back what was published

    self.on_download(count)
    self.before_publishing(lambda: phase.__setitem__(0, 'after'))
    self.assertIn('Published and verified', self.publish())
    self.assertEqual(downloads, {'before': len(ASSETS), 'after': 0, 'public': len(ASSETS)})
    self.assertEqual(phase, ['after'])
    self.assertEqual(self.github.releases[0]['body'].replace('\r\n', '\n'), self.body())

  def test_files_without_a_digest_must_be_the_verified_ones(self):
    def assets():
      return self.github.releases[0]['assets']

    for change in (lambda: assets()[-1].update(id=999), lambda: assets()[-1].update(size=1), lambda: assets()[-1].update(state='starter'),
                   lambda: assets()[-1].update(digest='sha256:' + '0' * 64)):
      with self.subTest():
        self.package().digests = False
        self.before_publishing(change)
        self.refused("files changed: \\['receipt.json'\\]")
        self.assertNotIn('publish', self.github.steps())
        self.assertTrue(self.github.releases[0]['draft'])
    for digests in (True, False):
      self.package().digests = digests
      self.before_publishing(lambda: self.github.add_asset(self.github.releases[0], 'notes.txt', b'x'))
      self.refused("files changed: \\['notes.txt'\\]")
    # a digest that GitHub fills in late is no change
    self.package().digests = False
    self.before_publishing(lambda: [asset.update(digest='sha256:' + hashlib.sha256((self.directory / asset['name']).read_bytes()).hexdigest())
                                    for asset in assets()])
    self.assertIn('Published and verified', self.publish())

  def test_a_release_that_goes_public_meanwhile_is_only_checked(self):
    def go_public(**change):
      self.github.releases[0].update(draft=False, **change)
      self.github.tags[TAG] = self.sha

    for change, message in (({}, ''), ({'body': 'edited'}, 'notes differ.*never overwritten'), ({'assets': []}, 'files that differ.*never overwritten')):
      with self.subTest(change=change):
        self.package()
        self.before_publishing(lambda change=change: go_public(**change))
        if message:
          self.refused(message)
        else:
          self.assertIn('Release already published and verified', self.publish())
        self.assertEqual(self.github.steps(), ['release create', *(f'upload {name}' for name in ASSETS)])

    # in the middle of the uploads, also right before a wrong file would be replaced: nothing is written from then on
    for writes in range(1, 9):
      with self.subTest(writes=writes):
        github = self.package()
        release = github.add_release(TAG, TITLE, self.sha, 'edited', draft=True)
        github.add_asset(release, 'prebuilt.tar.gz', b'wrong')
        fake_write = github._write

        def write(args, github=github, fake_write=fake_write, writes=writes):
          result = fake_write(args)
          if len(github.writes()) == writes:
            go_public()
          return result

        github._write = write
        if writes < 8:
          self.refused('files that differ.*never overwritten')
        else:
          self.assertIn('Release already published and verified', self.publish())
        self.assertEqual(github.steps(), ['notes', 'delete', *(f'upload {name}' for name in ASSETS)][:writes])

  def test_changed_notes_are_put_back_only_on_a_draft(self):
    files = [self.directory / name for name in ASSETS]
    self.github.add_release(TAG, TITLE, self.sha, 'edited', draft=True, files=files)
    self.publish()
    self.assertEqual(self.github.steps(), ['notes', 'publish'])
    self.assert_published()
    self.assertEqual(self.github.releases[0]['body'], self.body())
    # public by the time the draft is read again
    github = self.package()
    release = github.add_release(TAG, TITLE, self.sha, 'edited', draft=True, files=[self.directory / name for name in ASSETS])
    github.branch_checks = [lambda: (release.update(draft=False), github.tags.update({TAG: self.sha}))]
    self.refused('notes differ.*never overwritten')
    self.assertEqual(github.writes(), [])

  def test_files_only_go_to_this_draft(self):
    for url in ('https://uploads.github.com/repos/mcflycodes/RivPilot/releases/1/assets{?name,label}',
                'https://uploads.github.com.example.com/repos/mcflycodes/RivPilot/releases/2/assets{?name,label}',
                'http://uploads.github.com/repos/mcflycodes/RivPilot/releases/2/assets', 'https://uploads.github.com/repos/x/RivPilot/releases/2/assets'):
      with self.subTest(url=url):
        release = self.package().add_release(TAG, TITLE, self.sha, self.body(), draft=True)
        self.assertEqual(release['id'], 2)
        release['upload_url'] = url
        self.untouched('unexpected upload address')

  def test_a_file_that_something_else_replaced_is_not_deleted(self):
    release = self.github.add_release(TAG, TITLE, self.sha, self.body(), draft=True)
    self.github.add_asset(release, 'prebuilt.tar.gz', b'wrong')

    def replace():  # the files are listed once more after the notes are checked, and then once per write
      reads = [call for call in self.github.calls if call[-1].endswith(f"releases/{release['id']}")]
      if len(reads) == 2:
        release['assets'][0]['id'] += 100

    answer = self.github._answer
    self.github._answer = lambda args, stdout: (replace(), answer(args, stdout))[1]
    self.refused('changed by something else', GitHubError)
    self.assertEqual(self.github.writes(), [])

  def test_an_interrupted_upload_is_resumed(self):
    for digests in (True, False):
      with self.subTest(digests=digests):
        github = self.package()
        github.digests = digests
        github.broken.add('upload published-models.json')
        self.refused('Draft left unpublished', GitHubError)
        release, = github.releases
        self.assertTrue(release['draft'])
        self.assertEqual(github.tags, {})
        self.assertEqual(len(release['assets']), 2)
        # GitHub also left a file it never finished, and one that is damaged
        github.add_asset(release, 'published-models.json', b'', state='starter')
        damaged = next(asset for asset in release['assets'] if asset['name'] == 'prebuilt.tar.gz.sha256')
        damaged['digest'] = damaged['digest'] and 'sha256:' + '0' * 64
        github.data[damaged['id']] = b'x' * damaged['size']

        github.broken.clear()
        github.calls.clear()
        github.digests = True
        self.assertIn('Resuming the draft', self.publish())
        # only the two bad files are deleted, each right before its replacement
        self.assertEqual(github.steps(), ['delete', 'upload prebuilt.tar.gz.sha256', 'delete', *(f'upload {name}' for name in ASSETS[2:]), 'publish'])
        self.assertEqual(len(github.releases), 1)
        self.assertFalse(release['draft'])

  def test_a_file_github_stored_wrong_is_never_published(self):
    for change in ({'state': 'starter'}, {'size': 0}, {'digest': 'sha256:' + '0' * 64}):
      with self.subTest(change=change):
        github = self.package()
        add_asset = github.add_asset

        def store(release, name, content, add_asset=add_asset, change=change):
          add_asset(release, name, content)
          if name == 'receipt.json':
            release['assets'][-1] |= change

        github.add_asset = store
        self.refused("does not hold these files yet: \\['receipt.json'\\]", GitHubError)
        self.assertTrue(github.releases[0]['draft'])
        self.assertEqual(github.tags, {})

  def test_a_draft_of_something_else_is_left_alone(self):
    for change, message in (({'target_commitish': 'f' * 40}, 'it is for commit'), ({'name': 'x'}, 'name is'), ({'prerelease': True}, 'prerelease'),
                            ({'target_commitish': 'f' * 40, 'body': 'edited'}, 'it is for commit')):
      with self.subTest(change=change):
        github = self.package()
        github.add_release(TAG, TITLE, self.sha, self.body(), draft=True).update(change)
        self.untouched(message)
    github = self.package()
    release = github.add_release(TAG, TITLE, self.sha, self.body(), draft=True)
    github.add_asset(release, 'notes.txt', b'x')
    self.untouched('not part of this build')
    github.add_release(TAG, TITLE, self.sha, self.body(), draft=True)
    self.untouched('2 releases or drafts')

  def test_a_taken_name_is_refused(self):
    self.github.tags[TAG] = self.sha
    self.untouched('exists without a release')
    self.github.add_release(TAG, TITLE, self.sha, self.body(), draft=True)
    self.github.tags[TAG] = 'f' * 40
    self.untouched('already points at')
    github = self.package()
    github.tags[f'{TAG}0'] = github.tags[f'{TAG}-rc1'] = self.sha  # longer names are free
    github.add_release(f'{TAG}-rc1', TITLE, self.sha, self.body(), draft=False)
    self.untouched('another release is already called')

  def test_a_published_release_is_only_ever_checked(self):
    files = [self.directory / name for name in ASSETS]
    release = self.github.add_release(TAG, TITLE, self.sha, self.body(), draft=False, files=files)
    self.github.head = 'f' * 40  # the branch has moved on since
    self.assertIn('Release already published and verified', self.publish())
    for asset in release['assets']:
      asset['digest'] = None
    self.assertIn('Release already published and verified', self.publish())

    self.github.data[release['assets'][-1]['id']] = b'x' * release['assets'][-1]['size']
    self.untouched("differ from this build: \\['receipt.json'\\].*never overwritten")
    del release['assets'][-1]
    self.untouched('never overwritten')
    self.github.add_asset(release, 'receipt.json', (self.directory / 'receipt.json').read_bytes())
    for change in ({'body': 'edited'}, {'name': 'x'}, {'prerelease': True}):
      with self.subTest(change=change):
        before = dict(release)
        release.update(change)
        self.untouched('never overwritten')
        release.update(before)
    self.github.tags[TAG] = 'f' * 40
    self.untouched('the tag points at')

  def test_lost_answers(self):
    for step in ('release create', 'upload receipt.json', 'publish'):
      with self.subTest(step=step):
        github = self.package()
        github.lost.add(step)
        self.assertIn('Published and verified', self.publish())
        self.assert_published()
        github.lost.clear()
        github.calls.clear()
        self.assertIn('Release already published and verified', self.publish())
        self.assertEqual(github.writes(), [])

  def test_refused_writes_and_unreadable_state(self):
    self.github.broken.add('release create')
    self.refused('HTTP 403', GitHubError)
    self.assertEqual(self.github.releases, [])
    self.github.broken = {'publish'}
    self.refused('Draft left unpublished.*HTTP 403', GitHubError)
    self.assertTrue(self.github.releases[0]['draft'])
    self.github.broken = {'read'}
    self.github.calls.clear()
    self.refused('HTTP 403', GitHubError)
    self.assertEqual(self.github.writes(), [])
    self.github.broken = set()
    self.publish()
    self.assert_published()


class TestCommandLine(PackageTestCase):
  """The real script, with a gh that only reports it was called."""

  def run_script(self, *args, **env):
    clean = {name: value for name, value in os.environ.items() if not name.startswith(('GITHUB_', 'GIT_', 'RIVPILOT_', 'PYTHONPATH'))}
    with tempfile.TemporaryDirectory() as directory:
      (Path(directory) / 'gh').write_text('#!/bin/sh\necho GH WAS CALLED >&2\nexit 1\n')
      (Path(directory) / 'gh').chmod(0o755)
      return subprocess.run([ROOT / 'tools/rivpilot/publish-release.sh', *args], cwd=directory, capture_output=True, text=True, check=False,
                            env={**clean, 'PATH': f"{directory}:{os.environ['PATH']}", **env})

  def test_help(self):
    for option in ('-h', '--help'):
      result = self.run_script(option)
      self.assertEqual(result.returncode, 0, result.stderr)
      for text in ('publish-release.sh', 'RIVPILOT_RELEASE_KIND', 'RIVPILOT_STAGE_NUMBER', 'Outside GitHub Actions'):
        self.assertIn(text, result.stdout)

  def test_failures_are_messages(self):
    with tempfile.TemporaryDirectory() as directory:
      release = {'RIVPILOT_RELEASE_KIND': 'release', 'RIVPILOT_BUILD_NUMBER': '17'}
      artifact = Path(shutil.copytree(self.artifact(directory), Path(directory) / 'copy'))
      (artifact / 'prebuilt.tar.gz.sha256').write_text(f"{hashlib.sha256((artifact / 'receipt.json').read_bytes()).hexdigest()}  receipt.json\n")
      for args, env, message in (((), {}, 'DIRECTORY'), ((directory,), {}, 'error: set RIVPILOT_RELEASE_KIND'),
                                 ((directory,), {'RIVPILOT_RELEASE_KIND': 'release'}, 'error: build_number'),
                                 ((directory,), release, 'error: prebuilt.tar.gz is missing'),
                                 ((artifact,), release, 'error: prebuilt.tar.gz.sha256 must be exactly one line')):
        result = self.run_script(*args, **env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        for text in ('Traceback', 'GH WAS CALLED'):
          self.assertNotIn(text, result.stderr)


if __name__ == '__main__':
  unittest.main()
