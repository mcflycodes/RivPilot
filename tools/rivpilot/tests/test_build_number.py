"""RivPilot's human build number: the release record, promotion checks and the device display.

Numbers come from an append-only release record (branch rivpilot-builds, one line per publication,
pushed atomically with the release branch and tag) that begins with the three publications made
before it existed. The release build stamps RIVPILOT_BUILD with the record's next number; promotion
publishes a candidate only if its stamp is the number the record assigns (docs/RELEASING.md). The UI
shows "Build N" only on the promoted rivpilot channel and otherwise the pre-existing display.
"""
import base64
import os
import subprocess
import threading
from pathlib import Path

import pytest

from openpilot.common import rivpilot_build as ui
from tools.rivpilot.release import release as r

A, B, C, D = ('a' * 40, 'b' * 40, 'c' * 40, 'd' * 40)
LEGACY_SHAS = ('9b7af508f6b62cb40d7b7dc8aef54509f89698fe', '4ae47631027ce36b54705d03b9374017c90ec4d5',
               '1977df6a33525ce26162d69a167da805fca641ec')
LEGACY_TAGS = ('rivpilot-release-47996708648-1', 'rivpilot-release-48220235348-1', 'rivpilot-release-48409041105-1')


def ls_remote(*refs):
  """`git ls-remote` output for (commit, ref) pairs."""
  return ''.join(f'{sha}\t{ref}\n' for sha, ref in refs)


def line(number, sha, tag):
  return f'{number}\t{sha}\t{tag}\n'


# The repository's real tags when this was written: three promotions of three distinct commits.
PUBLISHED = r.release_tags(ls_remote(*((sha, f'refs/tags/{tag}') for sha, tag in zip(LEGACY_SHAS, LEGACY_TAGS, strict=True))))
LEGACY = r.LEGACY_RECORD['mcflycodes/RivPilot']


# --- release record (release.py) ---

def test_legacy_record_keeps_builds_one_to_three_and_next_is_four():
  entries = r.parse_record(LEGACY, PUBLISHED)
  assert r.build_numbers(entries) == dict(zip(LEGACY_SHAS, (1, 2, 3), strict=True))
  assert r.next_build_number(entries) == 4
  assert r.release_build_number(D, entries, 4, rollback=False) == 4


@pytest.mark.parametrize('stray', ['rivpilot-release-1-1', 'rivpilot-release-47996708648-2', 'rivpilot-release-99999999999-1'])
def test_stray_matching_tags_do_not_change_any_number(stray):
  # Tags can be created by anyone with write access, including ones that sort before shipped builds.
  tags = {**PUBLISHED, stray: D, f'{stray}-x': C}
  entries = r.parse_record(LEGACY, tags)
  assert r.build_numbers(entries) == dict(zip(LEGACY_SHAS, (1, 2, 3), strict=True))
  assert r.release_build_number(C, entries, 4, rollback=False) == 4
  assert r.release_build_number(LEGACY_SHAS[2], entries, 3, rollback=True) == 3


def test_fork_without_legacy_publications_starts_at_one(tmp_path):
  entries = r.parse_record('', {}, legacy='')
  assert r.stamp_build_number(tmp_path, entries) == 1
  assert (tmp_path / r.BUILD_NUMBER_FILE).read_bytes() == b'1\n'
  assert r.release_build_number(A, entries, 1, rollback=False) == 1


def test_rollbacks_and_reruns_keep_their_number_and_use_none_up():
  # A, B published; rollback to A; rerun of B's promotion (attempt 2); then C is the next build.
  text = line(1, A, 'rivpilot-release-10-1') + line(2, B, 'rivpilot-release-20-1') + \
    line(1, A, 'rivpilot-release-30-1') + line(2, B, 'rivpilot-release-20-2')
  tags = {'rivpilot-release-10-1': A, 'rivpilot-release-20-1': B, 'rivpilot-release-30-1': A, 'rivpilot-release-20-2': B}
  entries = r.parse_record(text, tags, legacy='')
  assert r.build_numbers(entries) == {A: 1, B: 2}
  assert r.next_build_number(entries) == 3
  assert r.release_build_number(A, entries, None, rollback=True) == 1
  assert r.release_build_number(C, entries, 3, rollback=False) == 3


def test_candidate_built_before_another_promotion_is_refused():
  tags = {**PUBLISHED, 'rivpilot-release-48500000000-1': C}
  entries = r.parse_record(LEGACY + line(4, C, 'rivpilot-release-48500000000-1'), tags)
  assert r.release_build_number(C, entries, 4, rollback=False) == 4  # the promoted commit itself, e.g. a rerun
  with pytest.raises(ValueError):
    r.release_build_number(D, entries, 4, rollback=False)  # stamped 4 before C took it
  assert r.release_build_number(D, entries, 5, rollback=False) == 5


@pytest.mark.parametrize('stamped', [3, 5, 1])
def test_candidate_stamped_with_another_number_is_refused(stamped):
  with pytest.raises(ValueError):
    r.release_build_number(D, r.parse_record(LEGACY, PUBLISHED), stamped, rollback=False)


def test_unstamped_candidate_is_refused_but_unstamped_rollback_keeps_its_number():
  entries = r.parse_record(LEGACY, PUBLISHED)
  with pytest.raises(ValueError):
    r.release_build_number(D, entries, None, rollback=False)
  assert r.release_build_number(LEGACY_SHAS[1], entries, None, rollback=True) == 2
  with pytest.raises(ValueError):
    r.release_build_number(LEGACY_SHAS[1], entries, None, rollback=False)
  with pytest.raises(ValueError):
    r.release_build_number(D, entries, None, rollback=True)


def test_stamped_rollback_keeps_its_number_and_refuses_a_mismatch():
  tags = {**PUBLISHED, 'rivpilot-release-48500000000-1': C}
  entries = r.parse_record(LEGACY + line(4, C, 'rivpilot-release-48500000000-1'), tags)
  assert r.release_build_number(C, entries, 4, rollback=True) == 4
  with pytest.raises(ValueError):
    r.release_build_number(C, entries, 5, rollback=True)


BAD_RECORDS = {
  'legacy renumbered': LEGACY.replace('1\t9b7a', '2\t9b7a', 1),
  'legacy missing': LEGACY.split('\n', 1)[1],
  'number skipped': LEGACY + line(5, C, 'rivpilot-release-48500000000-1'),
  'number repeated for another commit': LEGACY + line(3, C, 'rivpilot-release-48500000000-1'),
  'rollback renumbers a commit': LEGACY + line(4, LEGACY_SHAS[0], 'rivpilot-release-48500000000-1'),
  'tag recorded twice': LEGACY + line(3, LEGACY_SHAS[2], LEGACY_TAGS[2]),
  'no such tag': LEGACY + line(4, C, 'rivpilot-release-48600000000-1'),
  'tag at another commit': LEGACY + line(4, D, 'rivpilot-release-48500000000-1'),
  'malformed line': LEGACY + '4 cccc rivpilot-release-48500000000-1\n',
  'CRLF line': LEGACY + line(4, C, 'rivpilot-release-48500000000-1').replace('\n', '\r\n'),
  'no final newline': LEGACY + line(4, C, 'rivpilot-release-48500000000-1').rstrip('\n'),
}


@pytest.mark.parametrize('case', BAD_RECORDS)
def test_inconsistent_record_is_refused(case):
  tags = {**PUBLISHED, 'rivpilot-release-48500000000-1': C}
  with pytest.raises(ValueError):
    r.parse_record(BAD_RECORDS[case], tags)


def test_append_is_validated_before_pushing():
  entries = r.parse_record(LEGACY, PUBLISHED)
  assert r.append_record(LEGACY, entries, 4, C, 'rivpilot-release-48500000000-1') == \
    LEGACY + line(4, C, 'rivpilot-release-48500000000-1')
  assert r.append_record(LEGACY, entries, 3, LEGACY_SHAS[2], 'rivpilot-release-48500000000-1').endswith(
    line(3, LEGACY_SHAS[2], 'rivpilot-release-48500000000-1'))  # rollback line
  for number, sha, tag in [(5, C, 'rivpilot-release-48500000000-1'), (4, C, LEGACY_TAGS[0]), (4, LEGACY_SHAS[0], 'rivpilot-release-1-1')]:
    with pytest.raises(ValueError):
      r.append_record(LEGACY, entries, number, sha, tag)


# --- tag checkpoints: stamped release tags must be in the record ---

def test_checkpoint_requires_every_stamped_tag_in_the_record():
  tags = {**PUBLISHED, 'rivpilot-release-48500000000-1': C}
  entries = r.parse_record(LEGACY + line(4, C, 'rivpilot-release-48500000000-1'), tags)
  calls = []

  def stamp_of(sha):
    calls.append(sha)
    return {C: 4}.get(sha)
  r.check_tag_checkpoints(entries, tags, stamp_of, legacy=LEGACY)
  assert calls == [C]  # legacy commits are known to be unstamped and are not read
  with pytest.raises(ValueError):  # the record lost the stamped publication (deleted or rewound)
    r.check_tag_checkpoints(r.parse_record(LEGACY, PUBLISHED), tags, stamp_of, legacy=LEGACY)
  with pytest.raises(ValueError):  # recorded with another number than the commit carries
    r.check_tag_checkpoints(entries, tags, lambda sha: 5, legacy=LEGACY)
  # unstamped stray tags (anywhere but a stamped prebuilt) are ignored
  r.check_tag_checkpoints(entries, {**tags, 'rivpilot-release-1-1': D}, lambda sha: {C: 4}.get(sha), legacy=LEGACY)


def test_checkpoint_read_errors_fail_closed():
  tags = {**PUBLISHED, 'rivpilot-release-48500000000-1': C}
  entries = r.parse_record(LEGACY + line(4, C, 'rivpilot-release-48500000000-1'), tags)

  def unreadable(sha):
    raise subprocess.CalledProcessError(1, 'gh api')
  with pytest.raises(subprocess.CalledProcessError):
    r.check_tag_checkpoints(entries, tags, unreadable, legacy=LEGACY)


@pytest.mark.parametrize(('entry', 'expected'), [
  (None, None),
  ({'mode': '100644', 'type': 'blob', 'content': b'4\n'}, 4),
  ({'mode': '120000', 'type': 'blob', 'content': b'4\n'}, ValueError),
  ({'mode': '100755', 'type': 'blob', 'content': b'4\n'}, ValueError),
  ({'mode': '040000', 'type': 'tree', 'content': b''}, ValueError),
  ({'mode': '100644', 'type': 'blob', 'content': b'4\r\n'}, ValueError),
  ('truncated', ValueError),
])
def test_published_stamp_through_the_api(monkeypatch, entry, expected):
  tree = [{'path': 'program', 'mode': '100644', 'type': 'blob', 'sha': 'e' * 40}]
  if isinstance(entry, dict):
    tree.append({'path': r.BUILD_NUMBER_FILE, 'mode': entry['mode'], 'type': entry['type'], 'sha': 'f' * 40})
  responses = {f'git/commits/{C}': {'tree': {'sha': '1' * 40}},
               f'git/trees/{"1" * 40}': {'tree': tree, 'truncated': entry == 'truncated'},
               f'git/blobs/{"f" * 40}': {'encoding': 'base64',
                                          'content': base64.b64encode(entry['content'] if isinstance(entry, dict) else b'').decode()}}
  monkeypatch.setattr(r, 'api', lambda endpoint: responses[endpoint])
  if expected is ValueError:
    with pytest.raises(ValueError):
      r.published_stamp(C)
  else:
    assert r.published_stamp(C) == expected


# --- the record as a git branch, published the way promote-release.yaml publishes ---

WORKFLOW = Path(__file__).resolve().parents[3] / '.github/workflows/promote-release.yaml'


def publication_block():
  """The workflow's atomic publication lines, verbatim (between its >>> / <<< markers)."""
  lines = WORKFLOW.read_text().splitlines()
  start = next(i for i, text in enumerate(lines) if '# >>> atomic publication' in text)
  end = next(i for i, text in enumerate(lines) if '# <<< atomic publication' in text)
  block = lines[start + 1:end]
  indent = min(len(text) - len(text.lstrip()) for text in block if text.strip())
  return '\n'.join(text[indent:] for text in block) + '\n'


def run_git(path, *args, stdin=None):
  return subprocess.run(['git', '-C', str(path), *args], input=stdin, capture_output=True, check=True,
                        text=True).stdout.strip()


def remote_ref(work, ref):
  return run_git(work, 'ls-remote', 'origin', ref).split('\t')[0]


@pytest.fixture
def remote(tmp_path, monkeypatch):
  """A bare origin with two published unstamped prebuilts (standing in for the legacy publications, tagged)
  and two stamped candidates (builds 3 and 4, not yet published), and a clone of it."""
  origin, work = tmp_path / 'origin.git', tmp_path / 'work'
  subprocess.run(['git', 'init', '-q', '--bare', str(origin)], check=True)
  subprocess.run(['git', 'init', '-q', str(work)], check=True)
  for key, value in (('user.name', 'mcflycodes'), ('user.email', '339847886+mcflycodes@users.noreply.github.com'),
                     ('commit.gpgsign', 'false'), ('tag.gpgsign', 'false')):
    run_git(work, 'config', key, value)
  run_git(work, 'remote', 'add', 'origin', str(origin))
  shas = []
  for i, stamp in enumerate((None, None, b'3\n', b'4\n')):
    (work / 'program').write_text(f'payload {i}\n')
    if stamp:
      (work / r.BUILD_NUMBER_FILE).write_bytes(stamp)
    run_git(work, 'add', '-A')
    run_git(work, 'commit', '-qm', f'prebuilt {i}')
    shas.append(run_git(work, 'rev-parse', 'HEAD'))
  for sha, tag in zip(shas[:2], ('rivpilot-release-10-1', 'rivpilot-release-20-1'), strict=True):
    run_git(work, 'push', '-q', 'origin', f'{sha}:refs/tags/{tag}')
  run_git(work, 'push', '-q', 'origin', f'{shas[1]}:refs/heads/rivpilot')
  legacy = line(1, shas[0], 'rivpilot-release-10-1') + line(2, shas[1], 'rivpilot-release-20-1')
  monkeypatch.setitem(r.LEGACY_RECORD, r.REPO, legacy)
  return work, shas, legacy


def load(work):
  return r.load_record(work, stamp_of=lambda sha: r.stamped_build_number(sha, work))


def prepare(work, sha, tag, rollback=False):
  """What `release.py record` does: read and validate, check the stamp, append, commit (not pushed)."""
  head, text, entries = load(work)
  number = r.release_build_number(sha, entries, r.stamped_build_number(sha, work), rollback)
  return head or '-', r.record_commit(work, head, r.append_record(text, entries, number, sha, tag))


def publish(work, sha, tag, record):
  """The workflow's tag + atomic publication block, run as-is."""
  run_git(work, 'tag', '-f', tag, sha)
  env = {**os.environ, 'old': remote_ref(work, 'refs/heads/rivpilot'), 'PREBUILT_SHA': sha, 'tag': tag,
         'record_old': record[0], 'record_new': record[1]}
  subprocess.run(['bash', '-euo', 'pipefail', '-c', publication_block()], cwd=work, env=env, check=True,
                 capture_output=True, text=True)


def test_publication_updates_branch_tag_and_record_together(remote):
  work, shas, legacy = remote
  assert load(work) == ('', legacy, r.parse_record(legacy, {'rivpilot-release-10-1': shas[0], 'rivpilot-release-20-1': shas[1]}, legacy))
  record = prepare(work, shas[2], 'rivpilot-release-30-1')
  publish(work, shas[2], 'rivpilot-release-30-1', record)
  assert remote_ref(work, 'refs/heads/rivpilot') == shas[2]
  assert remote_ref(work, 'refs/tags/rivpilot-release-30-1') == shas[2]
  head, _text, entries = load(work)
  assert head == record[1] and r.build_numbers(entries)[shas[2]] == 3 and r.next_build_number(entries) == 4
  # rollback to build 1, then build 4: numbers are kept and continue
  publish(work, shas[0], 'rivpilot-release-40-1', prepare(work, shas[0], 'rivpilot-release-40-1', rollback=True))
  publish(work, shas[3], 'rivpilot-release-50-1', prepare(work, shas[3], 'rivpilot-release-50-1'))
  _head, _text, entries = load(work)
  assert r.build_numbers(entries) == {shas[0]: 1, shas[1]: 2, shas[2]: 3, shas[3]: 4}


@pytest.mark.parametrize('change', ['record moved', 'record deleted', 'record recreated'])
def test_rejected_record_update_leaves_release_branch_and_tag_untouched(remote, change):
  work, shas, _legacy = remote
  candidate, tag = (shas[2], 'rivpilot-release-30-1') if change == 'record recreated' else (shas[3], 'rivpilot-release-50-1')
  if change != 'record recreated':
    publish(work, shas[2], 'rivpilot-release-30-1', prepare(work, shas[2], 'rivpilot-release-30-1'))
  record = prepare(work, candidate, tag)  # read and validated; now the record changes
  if change == 'record moved':
    run_git(work, 'push', '-q', 'origin', f'{r.record_commit(work, record[0], load(work)[1])}:refs/heads/{r.RECORD_BRANCH}')
  elif change == 'record deleted':
    run_git(work, 'push', '-q', 'origin', f':refs/heads/{r.RECORD_BRANCH}')
  else:
    assert record[0] == '-'
    run_git(work, 'push', '-q', 'origin', f'{r.record_commit(work, "", load(work)[1])}:refs/heads/{r.RECORD_BRANCH}')
  before = remote_ref(work, 'refs/heads/rivpilot')
  with pytest.raises(subprocess.CalledProcessError):
    publish(work, candidate, tag, record)
  assert remote_ref(work, 'refs/heads/rivpilot') == before != candidate
  assert remote_ref(work, f'refs/tags/{tag}') == ''


def test_deleted_record_after_a_stamped_release_fails_closed(remote):
  work, shas, _legacy = remote
  publish(work, shas[2], 'rivpilot-release-30-1', prepare(work, shas[2], 'rivpilot-release-30-1'))
  run_git(work, 'push', '-q', 'origin', f':refs/heads/{r.RECORD_BRANCH}')
  with pytest.raises(ValueError):  # without the checkpoint, the next candidate would be stamped 3 again
    load(work)


def test_rewound_record_after_a_stamped_release_fails_closed(remote):
  work, shas, _legacy = remote
  first = prepare(work, shas[2], 'rivpilot-release-30-1')
  publish(work, shas[2], 'rivpilot-release-30-1', first)
  publish(work, shas[3], 'rivpilot-release-50-1', prepare(work, shas[3], 'rivpilot-release-50-1'))
  run_git(work, 'push', '-q', '-f', 'origin', f'{first[1]}:refs/heads/{r.RECORD_BRANCH}')  # history still append-only
  with pytest.raises(ValueError):  # but build 4's tag is missing from it, so 4 cannot be handed out again
    load(work)


def test_stray_tag_at_a_stamped_commit_fails_closed(remote):
  work, shas, _legacy = remote
  run_git(work, 'push', '-q', 'origin', f'{shas[3]}:refs/tags/rivpilot-release-99-1')
  with pytest.raises(ValueError):
    load(work)


@pytest.mark.parametrize('rewrite', ['removed line', 'extra file', 'merge'])
def test_rewritten_record_history_is_refused(remote, rewrite):
  work, shas, legacy = remote
  first = prepare(work, shas[2], 'rivpilot-release-30-1')
  publish(work, shas[2], 'rivpilot-release-30-1', first)
  text = load(work)[1]
  if rewrite == 'removed line':
    bad = r.record_commit(work, first[1], legacy)
  else:
    blob = run_git(work, 'hash-object', '-w', '--stdin', stdin=text)
    extra = run_git(work, 'hash-object', '-w', '--stdin', stdin='x\n')
    entries_text = f'100644 blob {blob}\t{r.RECORD_FILE}\n'
    if rewrite == 'extra file':
      entries_text += f'100644 blob {extra}\tother\n'
    tree = run_git(work, 'mktree', stdin=entries_text)
    parents = ['-p', first[1]] + (['-p', r.record_commit(work, '', legacy)] if rewrite == 'merge' else [])
    bad = run_git(work, 'commit-tree', tree, *parents, '-m', 'rewrite')
  run_git(work, 'push', '-q', '-f', 'origin', f'{bad}:refs/heads/{r.RECORD_BRANCH}')
  with pytest.raises(ValueError):
    load(work)


# --- the stamp in a prebuilt commit ---

@pytest.fixture
def git_repo(tmp_path):
  run_git(tmp_path, 'init', '-q')
  run_git(tmp_path, 'config', 'user.name', 'mcflycodes')
  run_git(tmp_path, 'config', 'user.email', '339847886+mcflycodes@users.noreply.github.com')
  (tmp_path / 'program').write_text('payload\n')

  def commit():
    run_git(tmp_path, 'add', '-A')
    run_git(tmp_path, 'commit', '-qm', 'prebuilt', '--allow-empty')
    return run_git(tmp_path, 'rev-parse', 'HEAD')
  return tmp_path, commit


def test_stamped_number_is_read_from_the_commit(git_repo):
  path, commit = git_repo
  assert r.stamped_build_number(commit(), path) is None
  r.stamp_build_number(path, r.parse_record(LEGACY, PUBLISHED))
  assert r.stamped_build_number(commit(), path) == 4


@pytest.mark.parametrize('content', [b'0\n', b'04\n', b'four\n', b'4 \n', b'', b'1234567\n', b'4\r\n', b'4\n\n'])
def test_malformed_stamp_is_refused(git_repo, content):
  path, commit = git_repo
  (path / r.BUILD_NUMBER_FILE).write_bytes(content)
  with pytest.raises(ValueError):
    r.stamped_build_number(commit(), path)


@pytest.mark.parametrize('kind', ['executable', 'directory', 'symlink'])
def test_stamp_that_is_not_a_regular_file_is_refused(git_repo, kind):
  path, commit = git_repo
  target = path / r.BUILD_NUMBER_FILE
  if kind == 'executable':
    target.write_bytes(b'4\n')
    target.chmod(0o755)
  elif kind == 'directory':
    target.mkdir()
    (target / 'x').write_bytes(b'4\n')
  else:
    (path / 'elsewhere').write_bytes(b'4\n')
    target.symlink_to('elsewhere')
  with pytest.raises(ValueError):
    r.stamped_build_number(commit(), path)


# --- device side (openpilot/common/rivpilot_build.py) ---

PARSE_CASES = [b'1', b'4\n', b'123456', b'0', b'04', b'-1', b'4 ', b' 4', b'1234567', b'four', b'4\n\n',
               b'4\r\n', b'4\r', b'', b'\xff4\n']


def test_device_and_release_accept_identical_bytes():
  assert ui.BUILD_NUMBER_FILE == r.BUILD_NUMBER_FILE
  assert ui.BUILD_NUMBER_PATTERN.pattern == r.BUILD_NUMBER_PATTERN.pattern
  for data in PARSE_CASES:
    try:
      expected = r.parse_build_number(data)
    except ValueError:
      expected = None
    assert ui.parse_build_number(data) == expected, data
  assert ui.parse_build_number(None) is None
  assert ui.parse_build_number('4') is None


def test_device_reads_the_stamp(tmp_path):
  (tmp_path / ui.BUILD_NUMBER_FILE).write_bytes(b'4\n')
  assert ui.get_build_number(str(tmp_path)) == 4


def make_target(tmp_path, kind):
  target = tmp_path / ui.BUILD_NUMBER_FILE
  if kind == 'missing':
    pass
  elif kind == 'directory':
    target.mkdir()
  elif kind in ('fifo', 'symlink to fifo'):
    fifo = target if kind == 'fifo' else tmp_path / 'fifo'
    os.mkfifo(fifo)
    if kind == 'symlink to fifo':
      target.symlink_to(fifo)
  elif kind == 'symlink to file':
    (tmp_path / 'real').write_bytes(b'4\n')
    target.symlink_to(tmp_path / 'real')
  elif kind == 'dangling symlink':
    target.symlink_to(tmp_path / 'nowhere')
  elif kind == 'oversized':
    target.write_bytes(b'4\n' + b' ' * 64)
  else:
    target.write_bytes({'empty': b'', 'garbage': b'garbage\n', 'zero': b'0\n', 'crlf': b'4\r\n',
                        'binary': b'\xff\xfe4\n'}[kind])


@pytest.mark.parametrize('kind', ['missing', 'directory', 'fifo', 'symlink to fifo', 'symlink to file', 'dangling symlink',
                                  'oversized', 'empty', 'garbage', 'zero', 'crlf', 'binary'])
def test_device_falls_back_without_blocking_or_raising(tmp_path, kind):
  make_target(tmp_path, kind)
  result = []
  reader = threading.Thread(target=lambda: result.append(ui.get_build_number(str(tmp_path))), daemon=True)
  reader.start()
  reader.join(5)
  assert not reader.is_alive(), 'reading the build number blocked'
  assert result == [None]


def test_build_number_is_shown_on_the_release_channel_only(tmp_path):
  (tmp_path / ui.BUILD_NUMBER_FILE).write_bytes(b'4\n')
  assert ui.displayed_build_number('rivpilot', str(tmp_path)) == 4
  # a stamped staging candidate has not been promoted: no bare "Build N"
  for channel in ('rivpilot-staging', 'main', '', None):
    assert ui.displayed_build_number(channel, str(tmp_path)) is None
  assert ui.displayed_build_number('rivpilot', str(tmp_path / 'unstamped')) is None


def test_stamped_staging_checkout_shows_the_existing_display(tmp_path):
  (tmp_path / ui.BUILD_NUMBER_FILE).write_bytes(b'4\n')
  number = ui.displayed_build_number('rivpilot-staging', str(tmp_path))
  assert ui.home_version_text('2026.12.10-6', 'abcdef1', 'Dec 10', number) == ('2026.12.10-6', 'Dec 10', 'abcdef1')
  assert ui.software_title('RivPilot', number) == 'RivPilot'
  assert ui.software_fallback_text('2026.12.10-6', 'rivpilot-staging', 'abcdef1234', number) == ('2026.12.10-6', 'rivpilot-staging')


def test_home_header_without_build_number_is_unchanged():
  assert ui.home_version_text('2026.12.09-5', '1977df6', 'Dec 09', None) == ('2026.12.09-5', 'Dec 09', '1977df6')


def test_home_header_with_build_number():
  assert ui.home_version_text('2026.12.10-6', 'abcdef1', 'Dec 10', 4) == ('Build 4', '· Dec 10', '2026.12.10-6 · abcdef1')
  assert ui.home_version_text('2026.12.10-6', 'abcdef1', '', 4) == ('Build 4', '', '2026.12.10-6 · abcdef1')


def test_software_panel_text():
  assert ui.software_title('RivPilot', None) == 'RivPilot'
  assert ui.software_title('RivPilot', 4) == 'Build 4'
  desc = '2026.12.10-6 / rivpilot / abcdef1 / Dec 10'
  assert ui.with_build_prefix(desc, None) == desc
  assert ui.with_build_prefix('', 4) == ''
  assert ui.with_build_prefix(desc, 4) == f'Build 4 · {desc}'


def test_software_fallback_with_updates_disabled():
  # DisableUpdates=1 clears UpdaterCurrentDescription: the panel falls back to Version/GitBranch params
  assert ui.software_fallback_text('2026.12.09-5', 'rivpilot', '1977df6a33525ce2', None) == ('2026.12.09-5', 'rivpilot')
  assert ui.software_fallback_text(None, None, None, None) == ('N/A', 'N/A')
  assert ui.software_fallback_text('2026.12.10-6', 'rivpilot', 'abcdef1234567', 4) == ('2026.12.10-6', 'rivpilot (abcdef1)')
  assert ui.software_fallback_text('2026.12.10-6', 'rivpilot', None, 4) == ('2026.12.10-6', 'rivpilot')
