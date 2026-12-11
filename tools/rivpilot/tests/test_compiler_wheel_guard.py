"""Execute the release workflow's exact soname exception and NEEDED-libs guard."""
import os
from pathlib import Path
import subprocess
import textwrap

import pytest

WORKFLOW = Path(__file__).resolve().parents[3] / '.github/workflows/build-prebuilt-arm-job.yaml'


def guard_source():
  text = WORKFLOW.read_text()
  return textwrap.dedent(text.split('          fail=0\n', 1)[1].split('          # --- guard: Vision IPC', 1)[0])


@pytest.mark.parametrize('relative,need,allowed', [
  ('openpilot/third_party/control_map_deps/osmium/_osmium.so', 'libz.so.1', True),
  ('openpilot/third_party/control_map_deps/osmium.libs/libwheel.so', 'libexpat.so.1', True),
  ('openpilot/third_party/control_map_deps/osmium/_osmium.so', 'libz.so.2', False),
  ('openpilot/third_party/control_map_deps/osmium/_osmium.so', 'libexpat.so.2', False),
  ('openpilot/third_party/control_map_deps/osmium/_osmium.so', 'libunexpected.so.1', False),
  ('openpilot/third_party/control_map_deps_other/lib.so', 'libz.so.1', False),
  ('openpilot/system/loggerd/lib.so', 'libexpat.so.1', False),
])
def test_agnos_compiler_exception_is_exact(tmp_path, relative, need, allowed):
  source = guard_source()
  exception = 'case "$bin:$need" in' + source.split('case "$bin:$need" in', 1)[1].split('esac', 1)[0] + 'esac'
  script = 'for need in "$NEED"; do\n' + exception + '\nexit 1\ndone\n'
  env = dict(os.environ, OUTPUT_DIR=str(tmp_path), bin=str(tmp_path / relative), NEED=need)
  result = subprocess.run(['bash', '-eu', '-c', script], env=env, capture_output=True, text=True)
  assert result.returncode == (0 if allowed else 1), result.stderr


def run_guard(tmp_path, soname, missing=''):
  binary = tmp_path / 'openpilot/third_party/control_map_deps/osmium/wheel.so'
  binary.parent.mkdir(parents=True)
  binary.write_bytes(b'\x7fELF')
  binary.chmod(0o755)
  commands = tmp_path / 'commands'
  commands.mkdir()
  readelf = commands / 'readelf'
  readelf.write_text(f'#!/bin/sh\necho "Shared library: [{soname}]"\n')
  readelf.chmod(0o755)
  env = dict(os.environ, OUTPUT_DIR=str(tmp_path), PATH=str(commands) + os.pathsep + os.environ['PATH'], MISSING_AGNOS_LIB=missing)
  # Model only the two AGNOS rootfs entries; all other shell tests stay real.
  rootfs = r'''test() {
    case "$*" in
      '-e /usr/lib/aarch64-linux-gnu/libz.so.1'|'-e /usr/lib/aarch64-linux-gnu/libexpat.so.1')
        [[ "$2" != "$MISSING_AGNOS_LIB" ]] ;;
      *) builtin test "$@" ;;
    esac
  }
'''
  return subprocess.run(['bash', '-eu', '-o', 'pipefail', '-c', rootfs + 'fail=0\n' + guard_source()],
                        env=env, capture_output=True, text=True)


@pytest.mark.parametrize('soname,allowed', [('libz.so.1', True), ('libexpat.so.1', True),
                                           ('librivpilot_nonexistent_test.so.1', False)])
def test_shared_library_guard_with_compiler_wheel(tmp_path, soname, allowed):
  result = run_guard(tmp_path, soname)
  assert (result.returncode == 0) == allowed, result.stderr
  assert ('OK: every NEEDED' in result.stdout) == allowed
  if not allowed:
    assert f'needs {soname}' in result.stdout


@pytest.mark.parametrize('missing', ['libz.so.1', 'libexpat.so.1'])
def test_compiler_guard_requires_agnos_rootfs_libraries(tmp_path, missing):
  result = run_guard(tmp_path, 'libz.so.1', '/usr/lib/aarch64-linux-gnu/' + missing)
  assert result.returncode != 0
  assert f'::error::AGNOS rootfs lacks {missing}' in result.stdout
  assert 'OK: every NEEDED' not in result.stdout
  assert guard_source().index(f'test -e /usr/lib/aarch64-linux-gnu/{missing}') < guard_source().index('while read -r bin')
