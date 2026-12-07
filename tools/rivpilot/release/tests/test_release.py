import hashlib
import json
import subprocess

import pytest

from tools.rivpilot.release import release as r


@pytest.fixture
def repo(tmp_path, monkeypatch):
  def run(*args):
    return subprocess.check_output(['git', '-C', str(tmp_path), *args]).decode().strip()
  run('init', '-q')
  run('config', 'user.name', 'mcflycodes')
  run('config', 'user.email', '339847886+mcflycodes@users.noreply.github.com')
  monkeypatch.setenv('GATED_SHA', 'a' * 40)
  monkeypatch.setenv('CI_RUN_ID', '12')
  monkeypatch.setenv('CI_RUN_URL', f'https://github.com/{r.REPO}/actions/runs/12')
  monkeypatch.setenv('GITHUB_RUN_ID', '34')
  monkeypatch.setenv('GITHUB_SHA', 'b' * 40)
  (tmp_path / 'program').write_text('payload\n')
  (tmp_path / 'link').symlink_to('program')
  run('add', '.')
  r.create_manifest(tmp_path)
  run('add', '.')
  msg = f'source_sha: {"a" * 40}\nci_run_url: https://github.com/{r.REPO}/actions/runs/12\nbuild_run_url: https://github.com/{r.REPO}/actions/runs/34'
  run('commit', '-qm', msg)
  return tmp_path, run, msg


def test_manifest_round_trip(repo):
  path, run, _ = repo
  data, digest = r.verify_manifest(run('rev-parse', 'HEAD'), path)
  assert data['files']['link']['mode'] == '120000'
  assert digest == hashlib.sha256((path / r.MANIFEST).read_bytes()).hexdigest()


@pytest.mark.parametrize('change', ['content', 'extra', 'missing', 'mode', 'symlink', 'message', 'url'])
def test_manifest_rejects_tampering(repo, change):
  path, run, msg = repo
  if change == 'content':
    (path / 'program').write_text('changed')
  elif change == 'extra':
    (path / 'extra').write_text('extra')
  elif change == 'missing':
    (path / 'program').unlink()
  elif change == 'mode':
    (path / 'program').chmod(0o755)
  elif change == 'symlink':
    (path / 'link').unlink()
    (path / 'link').symlink_to('other')
  elif change == 'message':
    msg = 'missing provenance'
  else:
    data = json.loads((path / r.MANIFEST).read_text())
    data['build_run_url'] = 'https://example.invalid/untrusted'
    (path / r.MANIFEST).write_text(json.dumps(data))
  run('add', '-A')
  run('commit', '--allow-empty', '-qm', msg)
  with pytest.raises(ValueError):
    r.verify_manifest(run('rev-parse', 'HEAD'), path)


def good_run():
  return {'repository': {'full_name': r.REPO}, 'path': '.github/workflows/ci.yaml', 'event': 'push',
          'head_branch': 'main', 'status': 'completed', 'conclusion': 'success', 'head_sha': 'a' * 40,
          'run_number': 1, 'run_attempt': 1}


@pytest.mark.parametrize(('field', 'value'), [('event', 'pull_request'), ('head_branch', 'feature'),
                         ('conclusion', 'failure'), ('status', 'in_progress'), ('head_sha', 'b' * 40),
                         ('path', '.github/workflows/other.yaml'), ('repository', {'full_name': 'other/repo'})])
def test_reject_wrong_ci_run(field, value):
  run = good_run()
  run[field] = value
  with pytest.raises(ValueError):
    r.check_run(run, 'ci.yaml', 'push', 'a' * 40)


def test_ci_requires_latest_attempt(monkeypatch):
  old = good_run()
  new = {**old, 'run_attempt': 2, 'conclusion': 'failure'}
  monkeypatch.setattr(r, 'api', lambda _: {'workflow_runs': [old, new]})
  with pytest.raises(ValueError):
    r.ci_for_source('a' * 40)
  monkeypatch.setattr(r, 'api', lambda _: {'workflow_runs': []})
  with pytest.raises(ValueError):
    r.ci_for_source('a' * 40)


@pytest.mark.parametrize('value', ['main', 'a' * 39, 'A' * 40, '../bad', ''])
def test_reject_not_full_sha(value):
  with pytest.raises(ValueError):
    r.require_sha(value)


@pytest.mark.parametrize('tamper', ['commit', 'manifest_sha256', 'source_sha', 'extra', 'none'])
def test_authenticated_receipt_binding(monkeypatch, tamper):
  receipt = {'commit': 'c' * 40, 'manifest_sha256': 'd' * 64, 'source_sha': 'a' * 40}
  if tamper != 'none':
    receipt[tamper] = 'wrong'
  def download(command, **kwargs):
    from pathlib import Path
    (Path(command[-1]) / 'receipt.json').write_text(json.dumps(receipt))
  monkeypatch.setattr(r.subprocess, 'run', download)
  data = {'build_run_id': 34, 'source_sha': 'a' * 40}
  if tamper == 'none':
    r.verify_receipt('c' * 40, data, 'd' * 64)
  else:
    with pytest.raises(ValueError):
      r.verify_receipt('c' * 40, data, 'd' * 64)


@pytest.mark.parametrize('tamper', ['draft', 'prerelease', 'notes', 'tag', 'none'])
def test_rollback_requires_published_tag_and_hash(monkeypatch, tamper):
  release = {'draft': False, 'prerelease': False, 'body': f'prebuilt_sha: {"c" * 40}\nmanifest_sha256: {"d" * 64}\n'}
  if tamper in ('draft', 'prerelease'):
    release[tamper] = True
  if tamper == 'notes':
    release['body'] = 'not bound to a payload'
  monkeypatch.setattr(r, 'api', lambda _: release)
  monkeypatch.setattr(r, 'git', lambda *args: ('e' * 40 if tamper == 'tag' else 'c' * 40).encode())
  if tamper == 'none':
    r.verify_previous_release('rivpilot-release-34-1', 'c' * 40, 'd' * 64)
  else:
    with pytest.raises(ValueError):
      r.verify_previous_release('rivpilot-release-34-1', 'c' * 40, 'd' * 64)
