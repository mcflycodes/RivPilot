#!/usr/bin/env python3
"""Put a published release on the rivpilot-1.0-prebuilt branch, which devices clone and update from.
Usually run through promote-prebuilt-branch.sh.

TAG is an official release, like rivpilot-1.0-build-17. Its files are downloaded from the GitHub Release and verified, then
committed on top of the branch exactly as packaged. The commit is exported and verified again before it is pushed. A
release candidate, a dev build, a trial, a draft or an older build than the branch holds is refused.

Running it again is safe: when the branch already holds this release, nothing is pushed. A push is never forced.

The push uses GH_TOKEN if it is set, otherwise the credentials git is set up with (gh auth setup-git).

  tools/rivpilot/promote-prebuilt-branch.sh rivpilot-1.0-build-17
"""

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from openpilot.system.ui.lib.rivpilot_brand import format_version, parse_stamp
from tools.rivpilot import trial_manifest
from tools.rivpilot.publish_github import REPO, GitHubError, api, gh, open_package, run, tag_commit, wrong_assets

BRANCH = 'rivpilot-1.0-prebuilt'
REMOTE = f'https://github.com/{REPO}.git'
OFFICIAL_TAG = re.compile(r'rivpilot-(1\.0-build-[1-9][0-9]{0,3})')
# files that would change what a checkout holds, or run in the repository
UNSAFE = re.compile(r'(?:.*/)?\.git(?:attributes|modules)?(?:/.*)?|\.github/workflows/.*')
BOT = {'NAME': 'github-actions[bot]', 'EMAIL': '41898282+github-actions[bot]@users.noreply.github.com'}
NETWORK_TIMEOUT = 1800
# the token stays in the environment: never in a file or on a command line
ASKPASS = """#!/bin/sh
case "$1" in
  Username*) printf '%s' x-access-token ;;
  *) printf '%s' "$GH_TOKEN" ;;
esac
"""


class Repository:
  """A scratch repository without a checkout. Local commands ignore the user's and the system's git settings."""

  def __init__(self, work, remote):
    if remote.startswith('-'):
      raise ValueError(f'not a git remote: {remote}')
    self.work, self.remote = Path(work), remote
    self.git_dir = self.work / 'git'
    environment = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
    environment |= {'GIT_DIR': str(self.git_dir), 'GIT_TERMINAL_PROMPT': '0'}
    self.local = {**environment, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_ATTR_NOSYSTEM': '1'}
    for role in ('AUTHOR', 'COMMITTER'):
      self.local |= {f'GIT_{role}_{key}': os.environ.get(f'GIT_{role}_{key}') or value for key, value in BOT.items()}
    # the user's own settings may hold the credentials
    self.network, self.network_options = environment, ['-c', 'core.hooksPath=/dev/null']
    if environment.get('GH_TOKEN'):
      askpass = self.work / 'askpass'
      askpass.write_text(ASKPASS)
      askpass.chmod(0o700)
      self.network = {**environment, 'GIT_ASKPASS': str(askpass)}
      self.network_options += ['-c', 'credential.helper=']
    self.git('init', '-q')
    # store and export every file as it is
    (self.git_dir / 'info').mkdir(exist_ok=True)
    (self.git_dir / 'info/attributes').write_text('* -text -filter -ident -working-tree-encoding -export-ignore -export-subst\n')

  def _run(self, args, env, timeout, **kwargs):
    try:
      return subprocess.run(['git', *args], env=env, timeout=timeout, check=True, capture_output=True, text=True, **kwargs).stdout.strip()
    except subprocess.TimeoutExpired as e:
      raise GitHubError(f'git {args[0]}: no answer in {timeout} s') from e
    except subprocess.CalledProcessError as e:
      raise GitHubError(f'git failed: {e.stderr.strip()}') from e

  def git(self, *args, **kwargs):
    options = ['-c', 'core.autocrlf=false', '-c', 'core.fileMode=true', '-c', 'core.symlinks=true', '-c', 'gc.auto=0', '-c', 'tar.umask=0022']
    return self._run([*options, *args], self.local, 600, **kwargs)

  def git_remote(self, *args):
    return self._run([*self.network_options, *args], self.network, NETWORK_TIMEOUT)

  def head(self) -> str | None:
    """The commit the branch is at on the remote, None if there is no such branch."""
    lines = self.git_remote('ls-remote', '--', self.remote, f'refs/heads/{BRANCH}').splitlines()
    return lines[0].split('\t')[0] if lines else None


def version_order(stamp) -> tuple[list[int], int]:
  """Orders official releases: by openpilot version, then by the build number, which restarts with each of them."""
  build = parse_stamp(stamp)
  if build is None or build.number is None or build.kind != 'release':
    raise ValueError(f'{stamp!r} is not an official release')
  return [int(part) for part in build.comma.split('.')], build.number


def check_newer(repository, head, stamp) -> None:
  """A device follows the branch wherever it goes, so it only ever goes forward."""
  current = json.loads(repository.git('show', f'{head}:build.json'))['rivpilot']['stamp']
  if version_order(current) >= version_order(stamp):
    raise ValueError(f'{BRANCH} holds {current}: {stamp} is not newer. The branch only goes forward: ship a fix under the next number.')


def check_commit(repository, commit, tree, receipt) -> None:
  """Export the commit as a clone would hold it and run the strict package check on it. Git keeps no empty directories, so
  the ones the manifest lists are made first; everything else must already be there, and nothing more."""
  archive, export = repository.work / 'export.tar.gz', repository.work / 'export'
  repository.git('archive', '--format=tar.gz', '-1', '-o', str(archive), commit)
  trial_manifest.extract(archive, export)
  for name, entry in sorted(trial_manifest.load_manifest(tree)['files'].items()):
    if entry['type'] == 'dir' and not (export / name).is_dir():
      (export / name).mkdir()
      (export / name).chmod(trial_manifest.DIR_MODE)
  trial_manifest.verify(export, receipt)


def promote_tree(tree, receipt, tag, remote, work) -> tuple[str, bool]:
  """Commit a verified package on top of the branch and push it. Returns the branch's commit and whether it is new."""
  stamp, provenance = (tree / 'RIVPILOT_BUILD').read_text().strip(), json.loads(receipt.read_text())
  if unsafe := [name for name in trial_manifest.load_manifest(tree)['files'] if UNSAFE.fullmatch(name)]:
    raise ValueError(f'these files cannot be on the branch: {unsafe[:5]}')
  repository = Repository(work, remote)
  head = repository.head()
  if head:
    repository.git_remote('fetch', '-q', '--depth=1', '--no-tags', '--', remote, f'refs/heads/{BRANCH}')
    if repository.git('rev-parse', 'FETCH_HEAD') != head:
      raise ValueError(f'{BRANCH} moved while it was read: run this again')

  # The verified package itself is the work tree. Forced: the package ships .gitignore files that name its built files.
  repository.git(f'--work-tree={tree}', 'add', '--all', '--force', '--', '.', cwd=tree)
  content = repository.git('write-tree')
  if head and repository.git('rev-parse', f'{head}^{{tree}}') == content:
    check_commit(repository, head, tree, receipt)
    return head, False
  if head:
    check_newer(repository, head, stamp)

  message = (f'{format_version(stamp)}\n\nSource: {provenance["source_sha"]}\nRelease: https://github.com/{REPO}/releases/tag/{tag}\n' +
             f'Manifest-SHA256: {provenance["manifest_sha256"]}\n')
  commit = repository.git('commit-tree', content, *(['-p', head] if head else []), '-F', '-', input=message)
  if repository.git('rev-list', '--parents', '-n1', commit).split() != [commit, *([head] if head else [])]:
    raise ValueError('the new commit does not follow the branch')
  check_commit(repository, commit, tree, receipt)

  if repository.head() != head:
    raise ValueError(f'{BRANCH} moved in the meantime: run this again')
  failure = None
  try:
    repository.git_remote('push', '-q', '--', remote, f'{commit}:refs/heads/{BRANCH}')
  except GitHubError as e:
    failure = e
  # the answer to a push may get lost: where the branch is decides
  if repository.head() != commit:
    raise failure or GitHubError(f'{BRANCH} is not at {commit} after the push')
  return commit, True


def promote(tag, remote, directory=None) -> None:
  official = OFFICIAL_TAG.fullmatch(tag)
  if not official or os.environ.get('RIVPILOT_RELEASE_KIND', 'release') not in ('', 'release'):
    raise ValueError(f'only an official release, like rivpilot-1.0-build-17, goes on {BRANCH}')
  stamp = official[1]
  release = api(f'releases/tags/{tag}')
  if release['draft'] or release['prerelease'] or (release['tag_name'], release['name']) != (tag, format_version(stamp)):
    raise ValueError(f'{tag} is not a published official release')
  with tempfile.TemporaryDirectory() as temporary:
    work = Path(temporary)
    if directory is None:
      directory = work / 'download'
      directory.mkdir()
      gh('release', 'download', tag, '--repo', REPO, '--dir', str(directory), timeout=NETWORK_TIMEOUT)
    package = open_package(directory, work)
    if package.stamp != stamp:
      raise ValueError(f'the package is {package.stamp}, not {stamp}')
    if wrong := wrong_assets(release, package.files):
      raise ValueError(f'these files differ from the published release: {wrong}')
    if tag_commit(tag) != package.source_sha:
      raise ValueError(f'{tag} does not point at the commit this package was built from, {package.source_sha}')
    commit, new = promote_tree(package.tree, package.files['receipt.json'].path, tag, remote, work)
  print(f"{f'{BRANCH} now holds {format_version(stamp)}' if new else 'Branch already matches this release'}: " +
        f'https://github.com/{REPO}/commit/{commit}')


def main():
  parser = argparse.ArgumentParser(prog='promote-prebuilt-branch.sh', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('tag', metavar='TAG', help='the tag of the published release')
  parser.add_argument('--artifact-dir', type=Path, help='use these six files instead of downloading them; they must match the release')
  parser.add_argument('--remote-url', default=REMOTE, help='the git repository to push to (default: %(default)s)')
  args = parser.parse_args()
  promote(args.tag, args.remote_url, args.artifact_dir)


if __name__ == '__main__':
  run(main, f'{BRANCH} was not changed, or its state is unknown. It is safe to run this again.')
