#!/usr/bin/env python3
"""Promote a verified published build to RivPilot's OTA channels.

By default, official releases advance release and dev together. Dev builds and release candidates advance dev.
A branch only advances to a newer build, using non-force pushes. Missing branches require --allow-create.
Use --branch to seed a single channel or mirror an official release to the legacy prebuilt branch for migration.
"""

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from openpilot.common.rivpilot_channels import LEGACY_PREBUILT_BRANCH, RIVPILOT_PUBLIC_CHANNELS
from openpilot.system.ui.lib.rivpilot_brand import format_version, parse_stamp
from tools.rivpilot import trial_manifest
from tools.rivpilot.publish_github import REPO, GitHubError, api, gh, open_package, run, tag_commit, wrong_assets
from tools.rivpilot.repository import resolve_repo

BRANCH = 'release'
PROMOTION_BRANCHES = (*RIVPILOT_PUBLIC_CHANNELS, LEGACY_PREBUILT_BRANCH)
REMOTE = f'https://github.com/{REPO}.git'
TAG = re.compile(r'rivpilot-(1\.0-build-[1-9][0-9]{0,3}(?:-(?:rc|dev)[1-9][0-9]{0,2})?)')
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

  def head(self, branch=BRANCH) -> str | None:
    """The commit the branch is at on the remote, None if there is no such branch."""
    lines = self.git_remote('ls-remote', '--', self.remote, f'refs/heads/{branch}').splitlines()
    return lines[0].split('\t')[0] if lines else None


def version_order(stamp) -> tuple[list[int], int]:
  """Orders official releases: by openpilot version, then by the build number, which restarts with each of them."""
  build = parse_stamp(stamp)
  if build is None or build.number is None or build.kind != 'release':
    raise ValueError(f'{stamp!r} is not an official release')
  return [int(part) for part in build.comma.split('.')], build.number


def channel_branches_for_kind(kind: str) -> tuple[str, ...]:
  if kind == 'release':
    return RIVPILOT_PUBLIC_CHANNELS
  if kind in ('dev', 'rc'):
    return ('dev',)
  return ()


def dev_order(stamp) -> tuple[int, int, int]:
  build = parse_stamp(stamp)
  if build is None or build.comma != '1.0' or build.number is None:
    raise ValueError(f'{stamp!r} is not a numbered RivPilot 1.0 build')
  return build.number, {'dev': 0, 'rc': 1, 'release': 2}[build.kind], build.stage_number or 0


def branch_order(branch, stamp):
  if branch == 'dev':
    return dev_order(stamp)
  if branch in ('release', LEGACY_PREBUILT_BRANCH):
    return version_order(stamp)
  raise ValueError(f'unsupported promotion branch: {branch!r}')


def check_newer(repository, head, stamp, branch=BRANCH) -> None:
  """Devices follow their channel, so a promotion must advance it."""
  current = json.loads(repository.git('show', f'{head}:build.json'))['rivpilot']['stamp']
  if branch_order(branch, current) >= branch_order(branch, stamp):
    raise ValueError(f'{branch} holds {current}: {stamp} is not newer. The branch only goes forward.')


def check_commit(repository, commit, tree, receipt, scratch) -> None:
  """Export the commit as a clone would hold it and run the strict package check on it. Git keeps no empty directories, so
  the ones the manifest lists are made first; everything else must already be there, and nothing more."""
  scratch.mkdir()
  archive, export = scratch / 'export.tar.gz', scratch / 'export'
  repository.git('archive', '--format=tar.gz', '-1', '-o', str(archive), commit)
  trial_manifest.extract(archive, export)
  for name, entry in sorted(trial_manifest.load_manifest(tree)['files'].items()):
    if entry['type'] == 'dir' and not (export / name).is_dir():
      (export / name).mkdir()
      (export / name).chmod(trial_manifest.DIR_MODE)
  trial_manifest.verify(export, receipt)


def promote_tree(tree, receipt, tag, remote, work, *, repo, branches=(BRANCH,), allow_create=False) -> dict[str, str]:
  """Verify each channel commit before publishing any of them in one atomic, non-force push."""
  stamp, provenance = (tree / 'RIVPILOT_BUILD').read_text().strip(), json.loads(receipt.read_text())
  if not branches or len(branches) != len(set(branches)):
    raise ValueError('choose at least one distinct promotion branch')
  if unsafe := [name for name in trial_manifest.load_manifest(tree)['files'] if UNSAFE.fullmatch(name)]:
    raise ValueError(f'these files cannot be on the branch: {unsafe[:5]}')
  repository = Repository(work, remote)
  heads = {}
  for branch in branches:
    branch_order(branch, stamp)
    head = heads[branch] = repository.head(branch)
    if head is None:
      if not allow_create:
        raise ValueError(f'{branch} does not exist: seed it explicitly with --allow-create')
      if branch == LEGACY_PREBUILT_BRANCH:
        raise ValueError('only an existing legacy branch can be mirrored')
      continue
    repository.git_remote('fetch', '-q', '--depth=1', '--no-tags', '--', remote, f'refs/heads/{branch}')
    if repository.git('rev-parse', 'FETCH_HEAD') != head:
      raise ValueError(f'{branch} moved while it was read: run this again')
    check_newer(repository, head, stamp, branch)

  # Ignore package .gitignore files when staging, since they omit files the built tree must carry.
  repository.git(f'--work-tree={tree}', 'add', '--all', '--force', '--', '.', cwd=tree)
  content = repository.git('write-tree')
  message = (f'{format_version(stamp)}\n\nSource: {provenance["source_sha"]}\nRelease: https://github.com/{repo}/releases/tag/{tag}\n' +
             f'Manifest-SHA256: {provenance["manifest_sha256"]}\n')
  commits = {}
  for index, (branch, head) in enumerate(heads.items()):
    parent = ['-p', head] if head else []
    commit = commits[branch] = repository.git('commit-tree', content, *parent, '-F', '-', input=message)
    if repository.git('rev-list', '--parents', '-n1', commit).split() != [commit, *([head] if head else [])]:
      raise ValueError(f'the new commit does not follow {branch}')
    check_commit(repository, commit, tree, receipt, work / f'verify-{index}')

  for branch, head in heads.items():
    if repository.head(branch) != head:
      raise ValueError(f'{branch} moved in the meantime: run this again')
  failure = None
  try:
    repository.git_remote('push', '--atomic', '-q', '--', remote, *(f'{commit}:refs/heads/{branch}' for branch, commit in commits.items()))
  except GitHubError as e:
    failure = e
  # The answer to a push may get lost. Check the resulting remote refs.
  for branch, commit in commits.items():
    if repository.head(branch) != commit:
      raise failure or GitHubError(f'{branch} is not at {commit} after the push')
  return commits


def promote(tag, remote, directory=None, *, branch=None, allow_create=False) -> None:
  repo = resolve_repo()
  if remote is None:
    remote = f'https://github.com/{repo}.git'
  match = TAG.fullmatch(tag)
  build = parse_stamp(match[1]) if match else None
  if build is None:
    raise ValueError(f'{tag!r} is not a numbered RivPilot 1.0 release tag')
  stamp = tag.removeprefix('rivpilot-')
  if os.environ.get('RIVPILOT_RELEASE_KIND') not in (None, '', build.kind):
    raise ValueError(f'{tag} does not match the requested release kind')
  branches = channel_branches_for_kind(build.kind)
  if branch is not None:
    if branch not in branches and not (build.kind == 'release' and branch == LEGACY_PREBUILT_BRANCH):
      raise ValueError(f'{tag} cannot go on {branch}')
    branches = (branch,)
  release = api(repo, f'releases/tags/{tag}')
  prerelease = build.kind != 'release'
  if release['draft'] or release['prerelease'] != prerelease or (release['tag_name'], release['name']) != (tag, format_version(stamp)):
    raise ValueError(f'{tag} is not a matching published GitHub Release')
  with tempfile.TemporaryDirectory() as temporary:
    work = Path(temporary)
    if directory is None:
      directory = work / 'download'
      directory.mkdir()
      gh('release', 'download', tag, '--repo', repo, '--dir', str(directory), timeout=NETWORK_TIMEOUT)
    package = open_package(directory, work, tag=tag)
    if package.stamp != stamp:
      raise ValueError(f'the package is {package.stamp}, not {stamp}')
    if wrong := wrong_assets(repo, release, package.files):
      raise ValueError(f'these files differ from the published release: {wrong}')
    if tag_commit(repo, tag) != package.source_sha:
      raise ValueError(f'{tag} does not point at the commit this package was built from, {package.source_sha}')
    commits = promote_tree(package.tree, package.files['receipt.json'].path, tag, remote, work,
                           repo=repo, branches=branches, allow_create=allow_create)
  for target, commit in commits.items():
    print(f'{target} now holds {format_version(stamp)}: https://github.com/{repo}/commit/{commit}')


def main():
  parser = argparse.ArgumentParser(prog='promote-prebuilt-branch.sh', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('tag', metavar='TAG', help='the tag of the published release')
  parser.add_argument('--artifact-dir', type=Path, help='use these six files instead of downloading them; they must match the release')
  parser.add_argument('--remote-url', help=f'the git repository to push to (default: {REMOTE})')
  parser.add_argument('--branch', choices=PROMOTION_BRANCHES, help='promote to a single eligible branch')
  parser.add_argument('--allow-create', action='store_true', help='allow explicit initial seeding of missing public channels')
  args = parser.parse_args()
  promote(args.tag, args.remote_url, args.artifact_dir, branch=args.branch, allow_create=args.allow_create)


if __name__ == '__main__':
  run(main, 'Check the remote channel tips before retrying an interrupted promotion.')
