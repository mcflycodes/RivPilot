#!/usr/bin/env python3
"""Publish a numbered build as a GitHub Release. Usually run through publish-release.sh.

DIRECTORY holds the six files of the build's workflow artifact. They are all verified before GitHub is contacted. The
release is prepared as a draft, its files are checked again as GitHub stored them, and only then is it made public.

Running it again on the same files is always safe. A draft it left behind is resumed, with the approved notes put back if
they were changed; a release that is already out is only checked. It never edits a published release, never moves or deletes a tag, and never deletes a draft.

Outside GitHub Actions, from a clean checkout of the build's commit, with a gh login that has the workflow scope:

  RIVPILOT_RELEASE_KIND=release RIVPILOT_BUILD_NUMBER=17 tools/rivpilot/publish-release.sh candidate

environment:
  RIVPILOT_RELEASE_KIND   release, rc or dev
  RIVPILOT_BUILD_NUMBER   the build number, 1 to 9999
  RIVPILOT_STAGE_NUMBER   the rc or dev number; leave it unset for a release
  GITHUB_SHA, GITHUB_REF, GITHUB_RUN_ID   set by GitHub Actions, and then checked too
"""

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

from openpilot.system.ui.lib.rivpilot_brand import format_version
from tools.rivpilot import trial_manifest
from tools.rivpilot.release_assets import archive_names, asset_names
from tools.rivpilot.release_notes import RELEASE_REF, ROOT, build_stamp, parse_inputs, read_human_notes, release_tag, render_github_notes
from tools.rivpilot.repository import REPO as REPO, resolve_repo

RECEIPT = 'receipt.json'
UPLOAD_TIMEOUT = 900
RERUN = ("It is safe to re-run publish-release.sh on the same files: it resumes its own draft, and only checks a release that is already " +
         "out. If GitHub refused the workflow's token, publish as a maintainer: see docs/RELEASING.md.")


class GitHubError(RuntimeError):
  """gh failed, timed out or is missing. After a write, the outcome is unknown until the state is read again."""


class File(NamedTuple):
  path: Path
  size: int
  sha256: str


class Package(NamedTuple):
  tree: Path
  stamp: str
  source_sha: str
  files: dict[str, File]


class Plan(NamedTuple):
  tag: str
  title: str
  sha: str
  body: str
  prerelease: bool
  files: dict[str, File]


def check_files(directory, tag=None) -> dict[str, File]:
  """The six files of a build, each a real, non-empty file, with the archive matching its checksum file."""
  files = {}
  archive, checksum = archive_names(tag)
  for name in asset_names(tag):
    path = Path(directory) / name
    try:
      info = path.lstat()
    except OSError as e:
      raise ValueError(f'{name} is missing from {directory}') from e
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
      raise ValueError(f'{name} must be a regular, non-empty file')
    files[name] = File(path, info.st_size, trial_manifest.digest(path))
  # The checksum must name this archive and no other file or path.
  line = re.fullmatch(rf'([0-9a-f]{{64}}) [ *]?{re.escape(archive)}\n?', files[checksum].path.read_bytes().decode('utf-8', 'replace'))
  if not line:
    raise ValueError(f'{checksum} must be exactly one line, for {archive}')
  if line[1] != files[archive].sha256:
    raise ValueError(f'{archive} does not match {checksum}')
  return files


def open_package(directory, work, run_id='', *, tag=None) -> Package:
  """Verify the files and unpack the archive below work: archive, manifest and receipt must all agree."""
  files = check_files(directory, tag)
  archive, _ = archive_names(tag)
  receipt = json.loads(files[RECEIPT].path.read_text())
  if run_id and receipt['run_id'] != run_id:
    raise ValueError(f'{RECEIPT} is not from this run')
  tree = Path(work) / 'tree'
  trial_manifest.extract(files[archive].path, tree)
  trial_manifest.verify(tree, files[RECEIPT].path)
  if trial_manifest.digest(tree / trial_manifest.QCOM_REPORT) != files[trial_manifest.QCOM_REPORT].sha256:
    raise ValueError(f'{trial_manifest.QCOM_REPORT} differs from the one in the package')
  return Package(tree, (tree / 'RIVPILOT_BUILD').read_text().strip(), receipt['source_sha'], files)


def gh(*args, timeout=60, stdout=subprocess.PIPE):
  try:
    result = subprocess.run(['gh', *args], stdout=stdout, stderr=subprocess.PIPE, timeout=timeout, check=False)
  except subprocess.TimeoutExpired as e:
    raise GitHubError(f"gh {' '.join(args[:2])}: no answer in {timeout} s") from e
  except OSError as e:
    raise GitHubError(f'gh cannot run: {e}') from e
  if result.returncode:
    raise GitHubError(f"gh {' '.join(args[:2])}: {result.stderr.decode('utf-8', 'replace').strip()}")
  return result.stdout


def api(repo, path):
  return json.loads(gh('api', f'repos/{repo}/{path}'))


def listing(repo, path) -> list:
  return [item for page in json.loads(gh('api', f'repos/{repo}/{path}', '--paginate', '--slurp')) for item in page]


def tag_commit(repo, tag) -> str | None:
  """The commit a tag points at, an annotated tag peeled. None if there is no such tag."""
  if not any(ref['ref'] == f'refs/tags/{tag}' for ref in listing(repo, f'git/matching-refs/tags/{tag}?per_page=100')):
    return None
  return api(repo, f'commits/refs/tags/{tag}')['sha']


def asset_matches(repo, asset, file) -> bool:
  """Whether GitHub finished storing this exact file. Without a recorded digest the stored file is downloaded."""
  if asset is None or asset['state'] != 'uploaded' or asset['size'] != file.size:
    return False
  if asset.get('digest'):
    return asset['digest'] == f'sha256:{file.sha256}'
  with tempfile.TemporaryFile() as stream:
    gh('api', '-H', 'Accept: application/octet-stream', f"repos/{repo}/releases/assets/{asset['id']}", timeout=UPLOAD_TIMEOUT, stdout=stream)
    stream.seek(0)
    return hashlib.file_digest(stream, 'sha256').hexdigest() == file.sha256


def wrong_assets(repo, release, files) -> list[str]:
  """The files a release lacks or stores wrong. A file that does not belong there is an error."""
  assets = {asset['name']: asset for asset in release['assets']}
  if extra := sorted(assets.keys() - files.keys()):
    raise ValueError(f"{release['tag_name']} has files that are not part of this build: {extra}")
  return [name for name, file in files.items() if not asset_matches(repo, assets.get(name), file)]


def changed_assets(release, verified, files) -> list[str]:
  """The files that are not the ones already verified, by their metadata alone: nothing is downloaded."""
  def stored(assets):
    return {(asset['id'], asset['name'], asset['size'], asset['state']) for asset in assets}

  changed = {name for _, name, *_ in stored(release['assets']) ^ stored(verified['assets'])}
  digests = {name: f'sha256:{file.sha256}' for name, file in files.items()}
  changed |= {asset['name'] for asset in release['assets'] if asset.get('digest') and asset['digest'] != digests.get(asset['name'])}
  return sorted(changed)


def find_release(repo, plan) -> dict | None:
  """The release or draft with this tag. Drafts have no tag yet, so only the full list shows them."""
  found = [release for release in listing(repo, 'releases?per_page=100') if plan.tag == release['tag_name'] or plan.title == release['name']]
  if any(release['tag_name'] != plan.tag for release in found):
    raise ValueError(f'another release is already called {plan.title}: look at it on GitHub, nothing was changed')
  if len(found) > 1:
    raise ValueError(f'{len(found)} releases or drafts use {plan.tag}: remove the wrong drafts on GitHub, nothing was changed')
  return found[0] if found else None


def notes_differ(release, plan) -> bool:
  return (release['body'] or '').replace('\r\n', '\n').strip() != plan.body.strip()


def differences(release, plan) -> list[str]:
  expected = {'tag_name': plan.tag, 'name': plan.title, 'prerelease': plan.prerelease}
  problems = [f'{key} is {release[key]!r}, not {value!r}' for key, value in expected.items() if release[key] != value]
  if notes_differ(release, plan):
    problems.append('the notes differ from the rendered notes')
  return problems


def check_draft(release, plan) -> None:
  problems = [] if release['draft'] else ['it is already published']
  problems += differences(release, plan)
  if release['target_commitish'] != plan.sha:
    problems.append(f"it is for commit {release['target_commitish']}, not {plan.sha}")
  if problems:
    raise ValueError(f"the draft of {plan.tag} is not this build's, and was left alone: {'; '.join(problems)}. See docs/RELEASING.md to remove it.")


def check_published(repo, release, plan) -> None:
  problems = differences(release, plan)
  commit = tag_commit(repo, plan.tag)
  for _ in range(4):  # the tag of a release that was published a moment ago
    if commit is not None:
      break
    time.sleep(3)
    commit = tag_commit(repo, plan.tag)
  if commit != plan.sha:
    problems.append(f'the tag points at {commit}, not {plan.sha}')
  if wrong := wrong_assets(repo, release, plan.files):
    problems.append(f'files that differ from this build: {wrong}')
  if problems:
    raise ValueError(f"{plan.tag} is already published and differs from this build: {'; '.join(problems)}. A published release is never " +
                     'overwritten: look at it on GitHub, and ship a fix under the next number.')


def check_branch(repo, plan) -> None:
  if plan.prerelease:
    return
  head = api(repo, 'branches/main')['commit']['sha']
  if head != plan.sha:
    raise ValueError(f'main moved to {head}: release that commit instead of {plan.sha}')


def check_tag(commit, plan) -> None:
  if commit not in (None, plan.sha):
    raise ValueError(f'the tag {plan.tag} already points at {commit}, not {plan.sha}')


def create_draft(repo, plan, notes) -> dict:
  """Create the draft, without files. The answer may get lost, so what GitHub holds afterwards decides."""
  failure = None
  try:
    gh('release', 'create', plan.tag, '--repo', repo, '--draft', '--target', plan.sha, '--title', plan.title, '--notes-file', str(notes),
       *(['--prerelease'] if plan.prerelease else []))
  except GitHubError as e:
    failure = e
  for attempt in range(5):
    if attempt:
      time.sleep(3)
    if release := find_release(repo, plan):
      return release
  raise failure or GitHubError(f'the draft of {plan.tag} does not show up')


def read_release(repo, release_id) -> dict:
  """The release as it is now. Everything is written by this ID: a tag name could resolve to another release a moment later."""
  release = api(repo, f'releases/{release_id}')
  if release['id'] != release_id:
    raise ValueError(f"asked GitHub for release {release_id}, got {release['id']}")
  return release


def upload_url(repo, release, name) -> str:
  url = f"https://uploads.github.com/repos/{repo}/releases/{release['id']}/assets"
  if release['upload_url'].partition('{')[0] != url:
    raise ValueError(f"unexpected upload address for release {release['id']}: {release['upload_url']}")
  return f'{url}?name={quote(name, safe="")}'


def restore_notes(repo, release, plan, notes) -> dict:
  """Put the approved notes back on a draft that is this build's in every other way."""
  release = read_release(repo, release['id'])
  if not release['draft'] or not notes_differ(release, plan):
    return release
  check_draft({**release, 'body': plan.body}, plan)
  print(f'Putting the approved notes back on the draft of {plan.tag}')
  gh('api', '-X', 'PATCH', f"repos/{repo}/releases/{release['id']}", '-F', f'body=@{notes}')
  return read_release(repo, release['id'])


def store(repo, release_id, name, plan, wrong_id) -> None:
  """Put one file on the draft, in place of the wrong one with this ID, if any. The draft is read again right before each write."""
  while True:
    release = read_release(repo, release_id)
    if not release['draft']:
      return
    check_draft(release, plan)
    stored = next((asset['id'] for asset in release['assets'] if asset['name'] == name), None)
    if stored is None:
      break
    if stored != wrong_id:
      raise GitHubError(f'{name} on the draft was changed by something else')
    gh('api', '-X', 'DELETE', f'repos/{repo}/releases/assets/{wrong_id}')
    wrong_id = None
  print(f'Uploading {name}', flush=True)
  gh('api', '-X', 'POST', '-H', 'Content-Type: application/octet-stream', '--input', str(plan.files[name].path), upload_url(repo, release, name),
     timeout=UPLOAD_TIMEOUT)


def upload(repo, release, plan) -> dict:
  """Fill the draft with the files it lacks, then check all six as GitHub stored them. Stops writing once it is public.

  If the release returned is still a draft, the content of every file in it has been verified."""
  failure = ''
  stored = {asset['name']: asset['id'] for asset in release['assets']}
  for name in wrong_assets(repo, release, plan.files):
    try:
      store(repo, release['id'], name, plan, stored.get(name))
    except GitHubError as e:
      failure = f'; {e}'
      break
  release = read_release(repo, release['id'])
  if release['draft'] and (wrong := wrong_assets(repo, release, plan.files)):
    raise GitHubError(f'Draft left unpublished, GitHub does not hold these files yet: {wrong}{failure}')
  return release


def published(repo, release, plan) -> str:
  check_published(repo, release, plan)
  return 'Release already published and verified'


def publish(repo, plan, notes) -> str:
  release, commit = find_release(repo, plan), tag_commit(repo, plan.tag)
  if release and not release['draft']:
    return published(repo, release, plan)
  if commit and not release:
    raise ValueError(f'the tag {plan.tag} exists without a release. Tags are permanent: use the next number, or find out where it came from.')
  check_tag(commit, plan)
  check_branch(repo, plan)
  if release:
    release = restore_notes(repo, release, plan, notes)
    if release['draft']:
      check_draft(release, plan)
      print(f'Resuming the draft of {plan.tag}')
  else:
    release = create_draft(repo, plan, notes)
  release = upload(repo, release, plan)

  # The draft is read last, after every other check, and must be right in full. Its files were compared by content above,
  # which can take minutes, so now they only have to be the same ones. GitHub has no conditional update, so this leaves only
  # the moment between this read and the PATCH; the check after it would report a change made just then.
  verified = release
  if release['draft']:
    check_branch(repo, plan)
    check_tag(tag_commit(repo, plan.tag), plan)
    release = read_release(repo, release['id'])
  if not release['draft']:
    return published(repo, release, plan)
  check_draft(release, plan)
  if changed := changed_assets(release, verified, plan.files):
    raise ValueError(f'Draft left unpublished, its files changed: {changed}')
  failure = None
  try:
    gh('api', '-X', 'PATCH', f"repos/{repo}/releases/{release['id']}", '-F', 'draft=false', '-f', f'make_latest={json.dumps(not plan.prerelease)}')
  except GitHubError as e:
    failure = e
  release = read_release(repo, release['id'])
  if release['draft']:
    raise GitHubError(f"Draft left unpublished: {failure or 'GitHub kept it a draft'}")
  check_published(repo, release, plan)
  return 'Published and verified'


def checkout_commit() -> str:
  result = subprocess.run(['git', 'rev-parse', '-q', '--verify', 'HEAD'], cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
  if result.returncode:
    raise ValueError(f"{ROOT} is not a git checkout: run this from a clean checkout of the build's commit")
  return result.stdout.strip()


def main():
  env = os.environ.get
  parser = argparse.ArgumentParser(prog='publish-release.sh', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('directory', type=Path, metavar='DIRECTORY', help="the downloaded artifact of the build's workflow run")
  args = parser.parse_args()
  repo = resolve_repo()

  if not env('RIVPILOT_RELEASE_KIND'):
    raise ValueError('set RIVPILOT_RELEASE_KIND and RIVPILOT_BUILD_NUMBER to name the build, see --help')
  inputs = parse_inputs(env('RIVPILOT_RELEASE_KIND'), env('RIVPILOT_BUILD_NUMBER'), env('RIVPILOT_STAGE_NUMBER'), publish=True,
                        ref=env('GITHUB_REF') or RELEASE_REF)
  stamp = build_stamp(ROOT, inputs, '1', '1')
  title, tag = format_version(stamp), release_tag(stamp)

  with tempfile.TemporaryDirectory() as work:
    package = open_package(args.directory, work, env('GITHUB_RUN_ID', ''), tag=tag)
    sha = checkout_commit()
    if sha != (env('GITHUB_SHA') or sha):
      raise ValueError(f'this checkout is at {sha}, not at GITHUB_SHA')
    if package.source_sha != sha:
      raise ValueError(f'the package is from commit {package.source_sha}, not from this checkout, {sha}')
    if package.stamp != stamp:
      raise ValueError(f'the package is {package.stamp}, not {stamp}')
    if (ROOT / 'CHANGELOG.md').read_bytes() != (package.tree / 'CHANGELOG.md').read_bytes():
      raise ValueError("the package's CHANGELOG.md differs from this checkout's")
    body = render_github_notes(read_human_notes(package.tree / 'CHANGELOG.md', inputs.number), sha, archive_name=archive_names(tag)[0], version=title)
    notes = Path(work) / 'notes.md'
    notes.write_text(body)
    plan = Plan(tag, title, sha, body, inputs.kind != 'release', package.files)
    print(f'{publish(repo, plan, notes)}: https://github.com/{repo}/releases/tag/{plan.tag}')


def run(entry, hint=''):
  """Run a command line tool: every expected failure is a message, not a traceback."""
  try:
    entry()
  except GitHubError as e:
    sys.exit(f'error: {e}\n{hint}'.rstrip())
  except (ValueError, OSError, KeyError, tarfile.TarError, EOFError, subprocess.SubprocessError) as e:
    sys.exit(f"error: {e if not isinstance(e, KeyError) else f'missing {e}'}")


if __name__ == '__main__':
  run(main, RERUN)
