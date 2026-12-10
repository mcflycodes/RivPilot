"""Release metadata and GitHub provenance checks. Never execute files from a prebuilt."""
import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

MANIFEST = 'rivpilot-manifest.json'
REPO = 'mcflycodes/RivPilot'
# The human build number shown on the device ("Build 4"). Keep the name and byte format in step with
# openpilot/common/rivpilot_build.py, which reads it; the file is an ordinary manifest entry.
BUILD_NUMBER_FILE = 'RIVPILOT_BUILD'
BUILD_NUMBER_PATTERN = re.compile(rb'[1-9][0-9]{0,5}\n?')
RELEASE_TAG = re.compile(r'rivpilot-release-([0-9]+)-([0-9]+)')
# The release record: an append-only log, one line per publication ("N<TAB>commit<TAB>tag"), on a generated
# branch that only promote-release.yaml writes, in the same atomic push as rivpilot and the release tag.
RECORD_BRANCH = 'rivpilot-builds'
RECORD_FILE = 'builds.tsv'
RECORD_LINE = re.compile(r'([1-9][0-9]{0,5})\t([0-9a-f]{40})\t(rivpilot-release-[0-9]+-[0-9]+)')
RECORD_IDENTITY = {'GIT_AUTHOR_NAME': 'github-actions[bot]', 'GIT_COMMITTER_NAME': 'github-actions[bot]',
                   'GIT_AUTHOR_EMAIL': '41898282+github-actions[bot]@users.noreply.github.com',
                   'GIT_COMMITTER_EMAIL': '41898282+github-actions[bot]@users.noreply.github.com'}
# Publications made before the record existed. The record always begins with exactly these lines.
LEGACY_RECORD = {
  'mcflycodes/RivPilot': ''.join((
    '1\t9b7af508f6b62cb40d7b7dc8aef54509f89698fe\trivpilot-release-47996708648-1\n',
    '2\t4ae47631027ce36b54705d03b9374017c90ec4d5\trivpilot-release-48220235348-1\n',
    '3\t1977df6a33525ce26162d69a167da805fca641ec\trivpilot-release-48409041105-1\n',
  )),
}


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


def parse_build_number(data):
  if not isinstance(data, bytes) or not BUILD_NUMBER_PATTERN.fullmatch(data):
    raise ValueError('Invalid build number')
  return int(data)


def release_tags(ls_remote):
  """Tag name -> commit for every rivpilot-release-RUN-ATTEMPT tag in `git ls-remote` output.
  An annotated tag maps to the commit it peels to; other refs are ignored."""
  found = {}
  for line in ls_remote.splitlines():
    if not line.strip():
      continue
    sha, ref = line.split('\t', 1)
    peeled = ref.endswith('^{}')
    name = ref.removesuffix('^{}').removeprefix('refs/tags/')
    if not ref.startswith('refs/tags/') or not RELEASE_TAG.fullmatch(name):
      continue
    if peeled or name not in found:
      found[name] = require_sha(sha)
  return found


def parse_record(text, tags, legacy=None):
  """Validate the record and return its entries [(number, commit, tag)].

  It must begin with the legacy publications; a commit's first line gives it the next number and later
  lines for that commit (rollbacks, reruns) repeat it; each tag appears once and must exist at that commit.
  Tags that are not in the record are ignored, so a stray matching tag cannot change any number."""
  legacy = LEGACY_RECORD.get(REPO, '') if legacy is None else legacy
  if not text.startswith(legacy) or (text and not text.endswith('\n')):
    raise ValueError('Release record does not begin with the legacy publications')
  entries, numbers, seen = [], {}, set()
  for line in text.split('\n')[:-1]:  # strictly LF-terminated lines; nothing follows the final newline
    match = RECORD_LINE.fullmatch(line)
    if not match:
      raise ValueError(f'Malformed release record line: {line!r}')
    number, sha, tag = int(match[1]), match[2], match[3]
    if number != numbers.get(sha, len(numbers) + 1) or tag in seen:
      raise ValueError(f'Release record numbering is inconsistent at {line!r}')
    if tags.get(tag) != sha:
      raise ValueError(f'Release record entry has no matching release tag: {line!r}')
    numbers.setdefault(sha, number)
    seen.add(tag)
    entries.append((number, sha, tag))
  return entries


def build_numbers(entries):
  """Commit -> build number."""
  return {sha: number for number, sha, _tag in entries}


def next_build_number(entries):
  return max((number for number, _sha, _tag in entries), default=0) + 1


def record_history(head, cwd=None):
  """The record text at head, after checking that every commit only appended lines to its parent."""
  text, previous = '', None
  for commit in git('rev-list', '--reverse', '--topo-order', head, cwd=cwd).decode().split():
    parents = git('rev-list', '--parents', '-n', '1', commit, cwd=cwd).decode().split()[1:]
    if parents != ([previous] if previous else []):
      raise ValueError('Release record history is not a single append-only line')
    files = git('ls-tree', '--name-only', commit, cwd=cwd).decode().split()
    if files != [RECORD_FILE]:
      raise ValueError('Release record commit must hold only the record file')
    current = git('cat-file', 'blob', f'{commit}:{RECORD_FILE}', cwd=cwd).decode('ascii')
    if not current.startswith(text):
      raise ValueError('Release record history removed or changed a line')
    text, previous = current, commit
  return text


def stamp_from_tree(entries, read_blob):
  """The stamp named by a commit's root tree entries [{'path', 'mode', 'type', 'sha'}], or None if absent."""
  entry = [e for e in entries if e['path'] == BUILD_NUMBER_FILE]
  if not entry:
    return None
  if entry[0]['type'] != 'blob' or entry[0]['mode'] != '100644':
    raise ValueError('Build number is not a regular file')
  return parse_build_number(read_blob(entry[0]['sha']))


def published_stamp(sha):
  """The stamp in a published commit, read through GitHub's API: a tagged prebuilt is ~1 GB to fetch.
  Any error raises, so an unreadable checkpoint fails closed."""
  tree = api(f'git/trees/{api(f"git/commits/{require_sha(sha)}")["tree"]["sha"]}')
  if tree.get('truncated'):
    raise ValueError('Prebuilt root tree listing is truncated')

  def read_blob(oid):
    blob = api(f'git/blobs/{oid}')
    if blob.get('encoding') != 'base64':
      raise ValueError('Unexpected blob encoding')
    return base64.b64decode(blob['content'])
  return stamp_from_tree(tree['tree'], read_blob)


def check_tag_checkpoints(entries, tags, stamp_of, legacy=None):
  """Independent of the record branch: every release tag whose commit carries a stamp must be recorded
  with that number. Release tags cannot be moved or deleted, so a deleted, recreated or rewound record
  (one that lost a stamped publication) fails here instead of letting a number be reused. Tags at the
  legacy commits (published before stamping) are known to carry none; unstamped stray tags are ignored."""
  legacy = LEGACY_RECORD.get(REPO, '') if legacy is None else legacy
  legacy_commits = {m[2] for m in map(RECORD_LINE.fullmatch, legacy.split('\n')[:-1]) if m}
  recorded = {tag: number for number, _sha, tag in entries}
  stamps = {}
  for tag, sha in sorted(tags.items()):
    if sha in legacy_commits:
      continue
    if sha not in stamps:
      stamps[sha] = stamp_of(sha)
    if stamps[sha] is not None and recorded.get(tag) != stamps[sha]:
      found = f'records build {recorded[tag]}' if tag in recorded else 'lacks it'
      raise ValueError(f'Release tag {tag} carries build {stamps[sha]} but the release record {found} (deleted or rewound?)')


def load_record(cwd=None, stamp_of=published_stamp):
  """(record head or '' before the first recorded promotion, record text, validated entries)."""
  head = ''
  if git('ls-remote', '--heads', 'origin', f'refs/heads/{RECORD_BRANCH}', cwd=cwd).strip():
    git('fetch', '-q', '--no-tags', 'origin', f'+refs/heads/{RECORD_BRANCH}:refs/rivpilot-record/head', cwd=cwd)
    head = git('rev-parse', 'refs/rivpilot-record/head', cwd=cwd).decode().strip()
    text = record_history(head, cwd)
  else:
    text = LEGACY_RECORD.get(REPO, '')
  tags = release_tags(git('ls-remote', '--tags', 'origin', 'refs/tags/rivpilot-release-*', cwd=cwd).decode())
  entries = parse_record(text, tags)
  check_tag_checkpoints(entries, tags, stamp_of)
  return head, text, entries


def stamp_build_number(cwd, entries):
  """Write the number this candidate will be if it is the next one promoted (1 when nothing has been released)."""
  number = next_build_number(entries)
  (Path(cwd) / BUILD_NUMBER_FILE).write_bytes(f'{number}\n'.encode())
  return number


def stamped_build_number(sha, cwd=None):
  """The build number committed in a prebuilt, or None for a prebuilt published before stamping."""
  entry = git('ls-tree', '-z', sha, '--', BUILD_NUMBER_FILE, cwd=cwd)
  if not entry:
    return None
  mode, kind, oid = entry.split(b'\t', 1)[0].decode().split()
  if kind != 'blob' or mode != '100644':
    raise ValueError('Build number is not a regular file')
  return parse_build_number(git('cat-file', 'blob', oid, cwd=cwd))


def release_build_number(sha, entries, stamped, rollback):
  """The build number a promotion or rollback of sha publishes. A new candidate must carry exactly the next
  number, so numbers never skip or repeat; a stale candidate fails and must be rebuilt. An already released
  commit keeps its recorded number. Only a rollback may restore a release published before stamping."""
  numbers = build_numbers(entries)
  expected = numbers.get(sha, next_build_number(entries))
  if stamped is None:
    if rollback and sha in numbers:
      return expected
    raise ValueError('Prebuilt carries no build number; build a new candidate')
  if stamped != expected:
    raise ValueError(f'Prebuilt is stamped build {stamped} but would publish build {expected}; build a new candidate')
  return expected


def append_record(text, entries, number, sha, tag):
  """The record with this publication appended, validated as a whole before anything is pushed."""
  new_text = text + f'{number}\t{sha}\t{tag}\n'
  tags = {t: s for _n, s, t in entries}
  if tag in tags:
    raise ValueError('Release tag is already recorded')
  parse_record(new_text, {**tags, tag: sha})
  return new_text


def record_commit(cwd, head, text):
  """Commit the record as a child of head (a root commit for the first recorded promotion)."""
  env = {**os.environ, **RECORD_IDENTITY}
  blob = subprocess.run(['git', 'hash-object', '-w', '--stdin'], cwd=cwd, input=text.encode('ascii'),
                        capture_output=True, check=True, env=env).stdout.decode().strip()
  tree = subprocess.run(['git', 'mktree'], cwd=cwd, input=f'100644 blob {blob}\t{RECORD_FILE}\n'.encode(),
                        capture_output=True, check=True, env=env).stdout.decode().strip()
  parents = ['-p', head] if head else []
  return subprocess.run(['git', 'commit-tree', tree, *parents, '-m', 'Record RivPilot publication'], cwd=cwd,
                        capture_output=True, check=True, env=env).stdout.decode().strip()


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
  parser.add_argument('operation', choices=('check-ci', 'manifest', 'verify', 'receipt', 'stamp-build-number', 'record'))
  parser.add_argument('value')
  parser.add_argument('--previous-release')
  parser.add_argument('--tag', help='record: the release tag this publication creates')
  args = parser.parse_args()
  if args.operation == 'check-ci':
    run = ci_for_source(args.value)
    print(f'CI_RUN_ID={run["id"]}\nCI_RUN_URL={run["html_url"]}')
  elif args.operation == 'manifest':
    create_manifest(args.value)
  elif args.operation == 'stamp-build-number':
    print(stamp_build_number(args.value, load_record(args.value)[2]))
  elif args.operation == 'record':
    # Re-derive the number from the live record and append this publication. Prints
    # "OLD_HEAD NEW_COMMIT NUMBER" ("-" for no record branch yet) for the atomic push.
    if not args.tag or not RELEASE_TAG.fullmatch(args.tag):
      raise ValueError('record needs --tag rivpilot-release-RUN-ATTEMPT')
    head, text, entries = load_record()
    number = release_build_number(args.value, entries, stamped_build_number(args.value), bool(args.previous_release))
    print(head or '-', record_commit(None, head, append_record(text, entries, number, args.value, args.tag)), number)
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
    number = release_build_number(args.value, load_record()[2], stamped_build_number(args.value),
                                  bool(args.previous_release))
    print(f'build_number: {number}')
    print(f'prebuilt_sha: {args.value}\nmanifest_sha256: {digest}')
    for key in ('source_sha', 'ci_run_url', 'build_run_url'):
      print(f'{key}: {data[key]}')


if __name__ == '__main__':
  main()
