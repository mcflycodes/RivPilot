"""RivPilot's human build number: derivation at release time and the display fallback on the device.

The release build stamps RIVPILOT_BUILD with the next number after the released commits; promotion
publishes a candidate only if its stamp is still exactly that number (docs/RELEASING.md). The UI shows
"Build N" when the file is present and otherwise exactly the pre-existing version display.
"""
import subprocess

import pytest

from openpilot.common import rivpilot_build as ui
from tools.rivpilot.release import release as r

A, B, C, D = ('a' * 40, 'b' * 40, 'c' * 40, 'd' * 40)


def ls_remote(*refs):
  """`git ls-remote` output for (commit, ref) pairs."""
  return ''.join(f'{sha}\t{ref}\n' for sha, ref in refs)


# The repository's real history when this was written: three promotions of three distinct commits.
PUBLISHED = ls_remote(('9b7af508f6b62cb40d7b7dc8aef54509f89698fe', 'refs/tags/rivpilot-release-47996708648-1'),
                      ('4ae47631027ce36b54705d03b9374017c90ec4d5', 'refs/tags/rivpilot-release-48220235348-1'),
                      ('1977df6a33525ce26162d69a167da805fca641ec', 'refs/tags/rivpilot-release-48409041105-1'))


# --- derivation (release.py) ---

def test_published_history_numbers_builds_one_to_three_and_next_is_four():
  numbers = r.build_numbers(r.release_tags(PUBLISHED))
  assert numbers == {'9b7af508f6b62cb40d7b7dc8aef54509f89698fe': 1,
                     '4ae47631027ce36b54705d03b9374017c90ec4d5': 2,
                     '1977df6a33525ce26162d69a167da805fca641ec': 3}
  assert r.release_build_number(D, r.release_tags(PUBLISHED), 4, rollback=False) == 4


def test_fork_without_releases_starts_at_one(tmp_path):
  assert r.release_tags('') == []
  assert r.stamp_build_number(tmp_path, []) == 1
  assert (tmp_path / r.BUILD_NUMBER_FILE).read_text() == '1\n'
  assert r.release_build_number(A, [], 1, rollback=False) == 1


def test_numbers_follow_release_order_not_listing_order():
  tags = r.release_tags(ls_remote((B, 'refs/tags/rivpilot-release-20-1'), (A, 'refs/tags/rivpilot-release-10-1')))
  assert r.build_numbers(tags) == {A: 1, B: 2}


def test_rollback_and_rerun_do_not_use_up_a_number(tmp_path):
  # A, B released; rollback re-tags A (run 30); a rerun re-tags B (run 20 attempt 2).
  tags = r.release_tags(ls_remote((A, 'refs/tags/rivpilot-release-10-1'), (B, 'refs/tags/rivpilot-release-20-1'),
                                  (B, 'refs/tags/rivpilot-release-20-2'), (A, 'refs/tags/rivpilot-release-30-1')))
  assert r.build_numbers(tags) == {A: 1, B: 2}
  assert r.stamp_build_number(tmp_path, tags) == 3
  assert r.release_build_number(C, tags, 3, rollback=False) == 3


def test_tag_listing_ignores_other_refs_and_peels_annotated_tags():
  listing = ls_remote((A, 'refs/tags/rivpilot-release-10-1'),
                      (B, 'refs/tags/rivpilot-release-20-1'), (C, 'refs/tags/rivpilot-release-20-1^{}'),
                      (D, 'refs/tags/v1.0'), (D, 'refs/heads/rivpilot-release-99-1'), (D, 'refs/tags/rivpilot-release-x-1'),
                      (D, 'refs/tags/rivpilot-release-40-1-extra')) + '\n'
  assert r.release_tags(listing) == [(10, 1, A), (20, 1, C)]


def test_tag_listing_rejects_a_malformed_commit():
  with pytest.raises(ValueError):
    r.release_tags('not-a-sha\trefs/tags/rivpilot-release-10-1\n')


@pytest.mark.parametrize('stamped', [3, 5, 1])
def test_candidate_stamped_with_another_number_is_refused(stamped):
  # e.g. a candidate built for 4 after which another commit was promoted as 4 (stamp 4 != expected 5)
  with pytest.raises(ValueError):
    r.release_build_number(D, r.release_tags(PUBLISHED), stamped, rollback=False)


def test_stale_candidate_built_before_another_promotion_is_refused():
  tags = r.release_tags(PUBLISHED)
  promoted_four = tags + [(48500000000, 1, C)]
  assert r.release_build_number(C, promoted_four, 4, rollback=False) == 4  # e.g. a rerun of the same commit
  with pytest.raises(ValueError):
    r.release_build_number(D, promoted_four, 4, rollback=False)


def test_unstamped_candidate_is_refused_but_unstamped_rollback_keeps_its_number():
  tags = r.release_tags(PUBLISHED)
  with pytest.raises(ValueError):
    r.release_build_number(D, tags, None, rollback=False)
  assert r.release_build_number('4ae47631027ce36b54705d03b9374017c90ec4d5', tags, None, rollback=True) == 2
  with pytest.raises(ValueError):
    r.release_build_number('4ae47631027ce36b54705d03b9374017c90ec4d5', tags, None, rollback=False)
  with pytest.raises(ValueError):
    r.release_build_number(D, tags, None, rollback=True)


def test_rollback_keeps_the_stamped_number_and_refuses_a_mismatch():
  tags = r.release_tags(PUBLISHED) + [(48500000000, 1, C)]
  assert r.release_build_number(C, tags, 4, rollback=True) == 4
  with pytest.raises(ValueError):
    r.release_build_number(C, tags, 5, rollback=True)


@pytest.fixture
def git_repo(tmp_path):
  def run(*args):
    return subprocess.check_output(['git', '-C', str(tmp_path), *args]).decode().strip()
  run('init', '-q')
  run('config', 'user.name', 'mcflycodes')
  run('config', 'user.email', '339847886+mcflycodes@users.noreply.github.com')
  (tmp_path / 'program').write_text('payload\n')

  def commit():
    run('add', '-A')
    run('commit', '-qm', 'prebuilt', '--allow-empty')
    return run('rev-parse', 'HEAD')
  return tmp_path, commit


def test_stamped_number_is_read_from_the_commit(git_repo):
  path, commit = git_repo
  assert r.stamped_build_number(commit(), path) is None
  r.stamp_build_number(path, r.release_tags(PUBLISHED))
  assert r.stamped_build_number(commit(), path) == 4


@pytest.mark.parametrize('content', ['0\n', '04\n', 'four\n', '4 \n', '', '1234567\n'])
def test_malformed_stamp_is_refused(git_repo, content):
  path, commit = git_repo
  (path / r.BUILD_NUMBER_FILE).write_text(content)
  with pytest.raises(ValueError):
    r.stamped_build_number(commit(), path)


def test_executable_or_directory_stamp_is_refused(git_repo):
  path, commit = git_repo
  (path / r.BUILD_NUMBER_FILE).write_text('4\n')
  (path / r.BUILD_NUMBER_FILE).chmod(0o755)
  with pytest.raises(ValueError):
    r.stamped_build_number(commit(), path)
  (path / r.BUILD_NUMBER_FILE).unlink()
  (path / r.BUILD_NUMBER_FILE).mkdir()
  (path / r.BUILD_NUMBER_FILE / 'x').write_text('4\n')
  with pytest.raises(ValueError):
    r.stamped_build_number(commit(), path)


# --- device side (openpilot/common/rivpilot_build.py) ---

PARSE_CASES = ['1', '4\n', '123456', '0', '04', '-1', '4 ', ' 4', '1234567', 'four', '4\n\n', '4\r\n', '']


def test_device_and_release_agree_on_file_and_format():
  assert ui.BUILD_NUMBER_FILE == r.BUILD_NUMBER_FILE
  assert ui.BUILD_NUMBER_PATTERN.pattern == r.BUILD_NUMBER_PATTERN.pattern
  for text in PARSE_CASES:
    try:
      expected = r.parse_build_number(text)
    except ValueError:
      expected = None
    assert ui.parse_build_number(text) == expected, text
  assert ui.parse_build_number(None) is None


def test_device_reads_the_stamp(tmp_path):
  (tmp_path / ui.BUILD_NUMBER_FILE).write_text('4\n')
  assert ui.get_build_number(str(tmp_path)) == 4


@pytest.mark.parametrize('content', [None, b'', b'garbage\n', b'0\n', b'\xff\xfe4\n', 'dir'])
def test_device_falls_back_when_stamp_is_missing_or_invalid(tmp_path, content):
  target = tmp_path / ui.BUILD_NUMBER_FILE
  if content == 'dir':
    target.mkdir()
  elif content is not None:
    target.write_bytes(content)
  assert ui.get_build_number(str(tmp_path)) is None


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
