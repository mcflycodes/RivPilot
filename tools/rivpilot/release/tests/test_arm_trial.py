"""Trial permission boundary and actual artifact-packaging shell contract."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[4]
CALLER = ROOT / '.github/workflows/build-prebuilt-arm.yaml'
JOB = ROOT / '.github/workflows/build-prebuilt-arm-job.yaml'


def step_script(name):
  section = JOB.read_text().split(f'      - name: {name}\n', 1)[1].split('\n      - name:', 1)[0]
  return '\n'.join(line[10:] for line in section.split('        run: |\n', 1)[1].splitlines()) + '\n'


def test_trial_caller_cannot_write_and_real_caller_keeps_main_lock():
  caller = CALLER.read_text()
  normal = caller.split('  build:\n', 1)[1].split('\n  trial:', 1)[0]
  trial = caller.split('  trial:\n', 1)[1]
  assert "!inputs.trial && github.ref == 'refs/heads/main'" in normal
  assert 'contents: write\n      actions: read' in normal
  assert 'group: rivpilot-staging-writer' in normal
  assert 'trial: false' in normal
  assert "&& inputs.trial" in trial
  assert 'contents: read\n      actions: read' in trial
  assert 'group: rivpilot-trial-${{ github.run_id }}' in trial
  assert 'trial: true' in trial
  assert not re.search(r'^\s*permissions:', JOB.read_text(), re.MULTILINE)  # inherit, never elevate the trial token
  for job in (normal, trial):
    assert 'uses: ./.github/workflows/build-prebuilt-arm-job.yaml' in job
    assert 'cancel-in-progress: false' in job
  assert 'runs-on: ubuntu-24.04-arm' in JOB.read_text()
  package = step_script('Package trial without publishing any Git ref')
  assert 'gh auth setup-git' not in package
  assert not re.search(r'\bgit\s+push\b', package)
  assert 'name: staging-provenance' in JOB.read_text()


def fixture(tmp_path):
  output = tmp_path / 'output'
  output.mkdir()
  (output / 'payload').write_bytes(b'prebuilt fixture\n')
  (output / '.gitattributes').write_text('*.bin filter=lfs\n')
  (tmp_path / 'prebuilt.tar.gz').write_bytes(b'old tar')
  bin_dir = tmp_path / 'bin'
  bin_dir.mkdir()
  # No credential setup or network Git operation is permitted by this test.
  git = shutil.which('git')
  (bin_dir / 'git').write_text(f'''#!/bin/sh
case "$1" in push|fetch|ls-remote) echo "forbidden network Git operation" >&2; exit 99;; esac
exec "{git}" "$@"
''')
  (bin_dir / 'gh').write_text('#!/bin/sh\nexit 99\n')
  (bin_dir / 'sudo').write_text('#!/bin/sh\nexec "$@"\n')
  for file in bin_dir.iterdir():
    file.chmod(0o755)
  # Stub only remote CI/record reads; manifest and receipt use real release.py.
  (tmp_path / 'release.py').write_text(f'''import os, sys
from pathlib import Path
if sys.argv[1] == 'check-ci':
  print('CI_RUN_ID=123\\nCI_RUN_URL=https://github.com/mcflycodes/RivPilot/actions/runs/123')
elif sys.argv[1] == 'stamp-build-number':
  Path(sys.argv[2], 'RIVPILOT_BUILD').write_text('4\\n')
  print(4)
else:
  os.execv(sys.executable, [sys.executable, {str(ROOT / 'tools/rivpilot/release/release.py')!r}, *sys.argv[1:]])
''')
  shutil.copy(ROOT / 'tools/rivpilot/publish-guard.sh', tmp_path / 'publish-guard.sh')
  env = {**os.environ, 'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'],
         'RUNNER_TEMP': str(tmp_path), 'OUTPUT_DIR': str(output), 'GITHUB_WORKSPACE': str(tmp_path),
         'GITHUB_REPOSITORY': 'mcflycodes/RivPilot', 'GITHUB_RUN_ID': '456', 'GITHUB_SHA': 'b' * 40,
         'GATED_SHA': 'a' * 40, 'SOURCE_SHA': 'a' * 40, 'GATES_SHA': 'a' * 40,
         'GITHUB_STEP_SUMMARY': str(tmp_path / 'summary'), 'GIT_CONFIG_NOSYSTEM': '1',
         'GIT_CONFIG_GLOBAL': os.devnull}
  return output, env


def test_trial_runs_real_manifest_receipt_and_portable_packaging(tmp_path):
  output, env = fixture(tmp_path)
  subprocess.run(['bash', '-c', step_script('Package trial without publishing any Git ref')], env=env, check=True, capture_output=True)
  trial = tmp_path / 'trial'
  assert not (tmp_path / 'prebuilt.tar.gz').exists()
  assert not (output / '.gitattributes').exists()
  assert not (trial / 'receipt.json').exists()
  assert not (tmp_path / 'staging-provenance').exists()
  receipt = json.loads((tmp_path / 'trial-receipt.json').read_text())
  assert receipt['manifest_sha256'] == hashlib.sha256((trial / 'rivpilot-manifest.json').read_bytes()).hexdigest()
  assert receipt['source_sha'] == 'a' * 40
  assert receipt['commit'] == subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=output, text=True).strip()
  assert (trial / 'SHA256SUMS').read_text().split()[1] == 'prebuilt-trial.tar.gz'
  subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=trial, check=True, capture_output=True)
  with tarfile.open(trial / 'prebuilt-trial.tar.gz') as archive:
    stamp = archive.extractfile('./RIVPILOT_BUILD')
    assert stamp is not None and stamp.read() == b'4\n'
    assert not any(name.startswith('./.git/') for name in archive.getnames())


@pytest.mark.parametrize('failure', ['sha', 'lfs'])
def test_trial_fails_before_packaging_on_publication_guard_failure(tmp_path, failure):
  output, env = fixture(tmp_path)
  if failure == 'sha':
    env['GATES_SHA'] = 'c' * 40
  else:
    (output / 'pointer').write_text('version https://git-lfs.github.com/spec/v1\noid sha256:deadbeef\nsize 1\n')
  result = subprocess.run(['bash', '-c', step_script('Package trial without publishing any Git ref')], env=env, capture_output=True)
  assert result.returncode != 0
  assert not (tmp_path / 'trial').exists()
  assert not (tmp_path / 'trial-receipt.json').exists()
