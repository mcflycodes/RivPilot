#!/usr/bin/env python3
"""Reproduce guard control digests by executing pinned pre-fix source in a child process.

--write extracts the actual Git blobs, saves a deterministic compressed source bundle,
and regenerates the digests. --check repeats that extraction/execution and compares
both artifacts. Tests execute the bundled sources too, without needing Git history
(the gate's fault-injection copies intentionally have no .git directory).
"""
import argparse
import gzip
import hashlib
import importlib.abc
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
REVISION = '1b88ef6c33f036f9f35a57e7b2e42fc1313348da'
SOURCES = {
  'openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller':
    'openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/controller.py',
  'openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter':
    'openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/arbiter.py',
  'openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.speed_guard':
    'openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/speed_guard.py',
  'openpilot.selfdrive.controls.lib.longitudinal_planner':
    'openpilot/selfdrive/controls/lib/longitudinal_planner.py',
}
# Independent pins for the Git blobs: a revision label or regenerated JSON
# alone cannot authenticate a substituted candidate implementation.
SOURCE_SHA256 = {
  'openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/controller.py':
    'fcf546b3e137477c48c197432a54d42f07e20a4f26564ee888942bcc9fc3fe1f',
  'openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/arbiter.py':
    'a23e0edf14159d4f4f8ef245649d427d92bcea1b40a5150731ee15a63f9a2e98',
  'openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/speed_guard.py':
    '4fb669ca16b2a6ce3473cdd34179d864f0e6afd4ebf0b4982de124c3ad45677b',
  'openpilot/selfdrive/controls/lib/longitudinal_planner.py':
    '34b438f8263a4b99f5a7739d9932323f8780538af01a0d8e867c9d5e45395f69',
}
FIXTURES = ROOT / 'tools/rivpilot/tests/fixtures'
BUNDLE = FIXTURES / 'guard_silent_deficits_base.json.gz'
BASELINE = FIXTURES / 'guard_silent_deficits_baseline.json'
CASES = ['developing', 'flicker', 'strict', 'hard', 'lead', 'control', 'readmit', 'creep']


def execute_sources(sources):
  """Use fresh module state and real files, never replace the working-tree product."""
  if set(sources) != set(SOURCES) or any(hashlib.sha256(sources[module].encode()).hexdigest() != SOURCE_SHA256[rel]
                                        for module, rel in SOURCES.items()):
    raise ValueError('source bundle differs from pinned base blobs')
  with tempfile.TemporaryDirectory(prefix='guard-base-') as directory:
    work = Path(directory)
    for module, source in sources.items():
      (work / (module + '.py')).write_text(source)
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(work)],
                            cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
      raise RuntimeError(result.stderr)
    return json.loads(result.stdout)


def bundled_baseline():
  return execute_sources(json.loads(gzip.decompress(BUNDLE.read_bytes())))


def worker(work):
  sys.path.insert(0, str(ROOT))
  from tools.rivpilot.tests import host_env  # noqa: F401
  hashes = {rel: hashlib.sha256((work / (module + '.py')).read_bytes()).hexdigest()
            for module, rel in SOURCES.items()}
  class BaseSources(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
      if fullname in SOURCES:
        return importlib.util.spec_from_file_location(fullname, work / (fullname + '.py'))
      return None
  # The fixture installs its normal MPC solver seam before importing the planner.
  # Redirect these pinned imports; every other dependency uses the same harness
  # as the candidate, so the comparison isolates the actual pre-fix implementations.
  sys.meta_path.insert(0, BaseSources())
  from pytest import MonkeyPatch
  from tools.rivpilot.tests.test_guard_silent_deficits import planner_trace, control_digest, recovery_trace, sg
  from openpilot.selfdrive.controls.lib import longitudinal_planner
  # Fail closed if fixture imports accidentally selected current product code.
  assert Path(sg.__file__).parent == work
  assert Path(longitudinal_planner.__file__).parent == work
  digests = {}
  for case in CASES:
    with MonkeyPatch.context() as patch:
      digests[case] = control_digest(planner_trace(patch, case))
  print(json.dumps({'revision': REVISION, 'sources_sha256': hashes,
                    'sha256': digests, 'recovery_sha256': recovery_trace()}))


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument('--write', action='store_true')
  mode.add_argument('--check', action='store_true')
  mode.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
  args = parser.parse_args()
  if args.worker:
    worker(args.worker)
    return
  sources = {module: subprocess.check_output(['git', 'show', f'{REVISION}:{rel}'], cwd=ROOT).decode()
             for module, rel in SOURCES.items()}
  bundle = gzip.compress(json.dumps(sources, sort_keys=True).encode(), mtime=0)
  baseline = execute_sources(sources)
  if args.write:
    BUNDLE.write_bytes(bundle)
    BASELINE.write_text(json.dumps(baseline, indent=2) + '\n')
    print(f'Generated {BASELINE.relative_to(ROOT)} from actual {REVISION} sources')
  else:
    assert json.loads(gzip.decompress(BUNDLE.read_bytes())) == sources, 'bundled sources differ from Git base'
    assert json.loads(BASELINE.read_text()) == baseline, 'baseline differs from executed Git base'
    print('Bundled sources and all control digests match the executed Git base')


if __name__ == '__main__':
  main()
