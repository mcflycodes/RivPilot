"""Release metadata and GitHub provenance checks. Never execute files from a prebuilt."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

MANIFEST = 'rivpilot-manifest.json'
REPO = 'mcflycodes/RivPilot'
# The human build number shown on the device ("Build 4"). Keep the name and format in step with
# openpilot/common/rivpilot_build.py, which reads it; the file is an ordinary manifest entry.
BUILD_NUMBER_FILE = 'RIVPILOT_BUILD'
BUILD_NUMBER_PATTERN = re.compile(r'[1-9][0-9]{0,5}\n?')
RELEASE_TAG = re.compile(r'rivpilot-release-([0-9]+)-([0-9]+)')


def git(*args, cwd=None):
  return subprocess.check_output(['git', *args], cwd=cwd)


def api(endpoint):
  return json.loads(subprocess.check_output(['gh', 'api', f'repos/{REPO}/{endpoint}']))


def require_sha(value):
  if not re.fullmatch('[0-9a-f]{40}', value):
    raise ValueError('Expected a full lowercase commit SHA')
  return value


def check_run(run, workflow, event, sha=None):
  if (run['repository']['full_name'] != REPO or run['path'] != f'.github/workflows/{workflow}' or
      run['event'] != event or run['head_branch'] != 'main' or run['status'] != 'completed' or
      run['conclusion'] != 'success' or (sha is not None and run['head_sha'] != sha)):
    raise ValueError('Run is not a successful trusted main workflow run')


def ci_for_source(sha):
  require_sha(sha)
  runs = api(f'actions/workflows/ci.yaml/runs?branch=main&event=push&head_sha={sha}&per_page=100')['workflow_runs']
  if not runs:
    raise ValueError('No push CI run on main for this exact source SHA')
  run = max(runs, key=lambda r: (r['run_number'], r['run_attempt']))
  check_run(run, 'ci.yaml', 'push', sha)
  return run


def digest_blob(oid, cwd):
  h = hashlib.sha256()
  with subprocess.Popen(['git', 'cat-file', 'blob', oid], cwd=cwd, stdout=subprocess.PIPE) as p:
    assert p.stdout is not None
    while chunk := p.stdout.read(1024 * 1024):
      h.update(chunk)
    if p.wait() != 0:
      raise ValueError('Cannot read blob')
  return h.hexdigest()


def tree_hashes(tree, cwd=None):
  entries = {}
  for line in git('ls-tree', '-rz', tree, cwd=cwd).split(b'\0'):
    if not line:
      continue
    meta, raw_path = line.split(b'\t', 1)
    mode, kind, oid = meta.decode().split()
    name = raw_path.decode()
    if name == MANIFEST:
      continue
    if kind != 'blob' or mode not in ('100644', '100755', '120000'):
      raise ValueError(f'Unsupported release entry: {name}')
    entries[name] = {'mode': mode, 'sha256': digest_blob(oid, cwd)}
  if not entries:
    raise ValueError('Empty prebuilt')
  return entries


def create_manifest(cwd):
  source = require_sha(os.environ['GATED_SHA'])
  data = {'version': 1, 'repository': REPO, 'source_sha': source,
          'ci_run_id': int(os.environ['CI_RUN_ID']), 'build_run_id': int(os.environ['GITHUB_RUN_ID']),
          'build_workflow_sha': require_sha(os.environ['GITHUB_SHA']),
          'ci_run_url': os.environ['CI_RUN_URL'],
          'build_run_url': f'https://github.com/{REPO}/actions/runs/{os.environ["GITHUB_RUN_ID"]}',
          'files': tree_hashes(git('write-tree', cwd=cwd).decode().strip(), cwd)}
  (Path(cwd) / MANIFEST).write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


def verify_manifest(sha, cwd=None):
  require_sha(sha)
  raw = git('show', f'{sha}:{MANIFEST}', cwd=cwd)
  data = json.loads(raw)
  if data['version'] != 1 or data['repository'] != REPO:
    raise ValueError('Unknown manifest schema or repository')
  require_sha(data['source_sha'])
  require_sha(data['build_workflow_sha'])
  for key in ('ci', 'build'):
    if not isinstance(data[f'{key}_run_id'], int) or data[f'{key}_run_id'] <= 0:
      raise ValueError('Invalid run ID')
    if data[f'{key}_run_url'] != f'https://github.com/{REPO}/actions/runs/{data[f"{key}_run_id"]}':
      raise ValueError('Invalid provenance URL')
  if data['files'] != tree_hashes(sha, cwd):
    raise ValueError('Prebuilt content, file set or modes differ from manifest')
  message = git('show', '-s', '--format=%B', sha, cwd=cwd).decode()
  for field in ('source_sha', 'ci_run_url', 'build_run_url'):
    if f'{field}: {data[field]}' not in message.splitlines():
      raise ValueError('Commit message provenance differs from manifest')
  return data, hashlib.sha256(raw).hexdigest()


def verify_provenance(data):
  check_run(api(f'actions/runs/{data["ci_run_id"]}'), 'ci.yaml', 'push', data['source_sha'])
  check_run(api(f'actions/runs/{data["build_run_id"]}'), 'build-prebuilt-arm.yaml', 'workflow_dispatch', data['build_workflow_sha'])


def verify_receipt(sha, data, digest):
  # Artifact v4 is immutable, authenticated by GitHub, and belongs to the verified build run.
  # It binds this exact commit/manifest to that run, beyond self-reported commit metadata.
  with tempfile.TemporaryDirectory() as directory:
    subprocess.run(['gh', 'run', 'download', str(data['build_run_id']), '--repo', REPO,
                    '--name', 'staging-provenance', '--dir', directory], check=True)
    receipt = json.loads((Path(directory) / 'receipt.json').read_text())
  if receipt != {'commit': sha, 'manifest_sha256': digest, 'source_sha': data['source_sha']}:
    raise ValueError('Build receipt does not match the prebuilt')


def parse_build_number(text):
  if not isinstance(text, str) or not BUILD_NUMBER_PATTERN.fullmatch(text):
    raise ValueError('Invalid build number')
  return int(text)


def release_tags(ls_remote):
  """(run id, run attempt, commit) of every rivpilot-release-RUN-ATTEMPT tag in `git ls-remote` output.
  An annotated tag counts by the commit it peels to; other refs are ignored."""
  found = {}
  for line in ls_remote.splitlines():
    if not line.strip():
      continue
    sha, ref = line.split('\t', 1)
    peeled = ref.endswith('^{}')
    name = ref.removesuffix('^{}').removeprefix('refs/tags/')
    match = RELEASE_TAG.fullmatch(name)
    if not ref.startswith('refs/tags/') or not match:
      continue
    if peeled or name not in found:
      found[name] = (int(match[1]), int(match[2]), require_sha(sha))
  return sorted(found.values())


def build_numbers(tags):
  """Commit -> build number. Each distinct released commit is numbered once, in release order (run id,
  then attempt), so rollbacks and reruns that republish an earlier commit never use up a number."""
  numbers = {}
  for _run, _attempt, sha in sorted(tags):
    numbers.setdefault(sha, len(numbers) + 1)
  return numbers


def remote_release_tags(cwd=None):
  return release_tags(git('ls-remote', '--tags', 'origin', 'refs/tags/rivpilot-release-*', cwd=cwd).decode())


def stamp_build_number(cwd, tags):
  """Write the number this candidate will be if it is the next one promoted (1 when nothing has been released)."""
  number = len(build_numbers(tags)) + 1
  (Path(cwd) / BUILD_NUMBER_FILE).write_text(f'{number}\n')
  return number


def stamped_build_number(sha, cwd=None):
  """The build number committed in a prebuilt, or None for a prebuilt published before stamping."""
  entry = git('ls-tree', '-z', sha, '--', BUILD_NUMBER_FILE, cwd=cwd)
  if not entry:
    return None
  mode, kind, oid = entry.split(b'\t', 1)[0].decode().split()
  if kind != 'blob' or mode != '100644':
    raise ValueError('Build number is not a regular file')
  return parse_build_number(git('cat-file', 'blob', oid, cwd=cwd).decode('ascii'))


def release_build_number(sha, tags, stamped, rollback):
  """The build number a promotion or rollback of sha publishes. A new candidate must carry exactly the next
  number, so numbers never skip or repeat; a stale candidate fails and must be rebuilt. An already released
  commit keeps its first number. Only a rollback may restore a release published before stamping."""
  numbers = build_numbers(tags)
  expected = numbers.get(sha, len(numbers) + 1)
  if stamped is None:
    if rollback and sha in numbers:
      return expected
    raise ValueError('Prebuilt carries no build number; build a new candidate')
  if stamped != expected:
    raise ValueError(f'Prebuilt is stamped build {stamped} but would publish build {expected}; build a new candidate')
  return expected


def verify_previous_release(tag, sha, digest):
  if not re.fullmatch(r'rivpilot-release-[0-9]+-[0-9]+', tag):
    raise ValueError('Not a release tag')
  release = api(f'releases/tags/{tag}')
  if release['draft'] or release['prerelease']:
    raise ValueError('Rollback requires a published release')
  for line in (f'prebuilt_sha: {sha}', f'manifest_sha256: {digest}'):
    if line not in release['body'].splitlines():
      raise ValueError('Release notes do not bind the requested commit and manifest')
  if git('rev-parse', f'refs/tags/{tag}^{{commit}}').decode().strip() != sha:
    raise ValueError('Release tag does not point to requested commit')


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('operation', choices=('check-ci', 'manifest', 'verify', 'receipt', 'stamp-build-number'))
  parser.add_argument('value')
  parser.add_argument('--previous-release')
  args = parser.parse_args()
  if args.operation == 'check-ci':
    run = ci_for_source(args.value)
    print(f'CI_RUN_ID={run["id"]}\nCI_RUN_URL={run["html_url"]}')
  elif args.operation == 'manifest':
    create_manifest(args.value)
  elif args.operation == 'stamp-build-number':
    print(stamp_build_number(args.value, remote_release_tags(args.value)))
  elif args.operation == 'receipt':
    data, digest = verify_manifest(args.value)
    print(json.dumps({'commit': args.value, 'manifest_sha256': digest, 'source_sha': data['source_sha']}))
  else:
    data, digest = verify_manifest(args.value)
    verify_provenance(data)
    if args.previous_release:
      verify_previous_release(args.previous_release, args.value, digest)
    else:
      verify_receipt(args.value, data, digest)
    number = release_build_number(args.value, remote_release_tags(), stamped_build_number(args.value),
                                  bool(args.previous_release))
    print(f'build_number: {number}')
    print(f'prebuilt_sha: {args.value}\nmanifest_sha256: {digest}')
    for key in ('source_sha', 'ci_run_url', 'build_run_url'):
      print(f'{key}: {data[key]}')


if __name__ == '__main__':
  main()
