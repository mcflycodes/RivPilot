import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.rivpilot import trial_manifest


class TestTrialManifest(unittest.TestCase):
  def test_entries_record_modes_and_reject_lfs_pointers(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      (root / 'tool').write_bytes(b'#!/bin/sh\n')
      os.chmod(root / 'tool', 0o755)
      (root / 'data').write_bytes(b'data')
      (root / 'link').symlink_to('data')
      (root / trial_manifest.MANIFEST).write_text('{}')
      files = trial_manifest.entries(root)
      self.assertEqual({name: entry['mode'] for name, entry in files.items()}, {'data': '100644', 'link': '120000', 'tool': '100755'})
      (root / 'model.pkl').write_bytes(b'version https://git-lfs.github.com/spec/v1\noid sha256:' + b'0' * 64 + b'\nsize 1\n')
      with self.assertRaisesRegex(ValueError, 'LFS pointer'):
        trial_manifest.entries(root)

  def test_agnos_identity_reads_the_pins(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      (root / 'launch_env.sh').write_text('if [ -z "$AGNOS_VERSION" ]; then\n  export AGNOS_VERSION="20.8-sunnypilot.1"\nfi\n')
      manifest = root / 'openpilot/common/hardware/comma/agnos.json'
      manifest.parent.mkdir(parents=True)
      manifest.write_text(json.dumps([{'name': 'boot'}, {'name': 'system', 'hash': 'a' * 64, 'hash_raw': 'b' * 64}]))
      identity = trial_manifest.agnos_identity(root)
      self.assertEqual((identity['version'], identity['system_sha256'], identity['system_raw_sha256']),
                       ('20.8-sunnypilot.1', 'a' * 64, 'b' * 64))

  def test_build_stamp_shape(self):
    self.assertTrue(trial_manifest.STAMP.fullmatch('1.0-trial-12345-1'))
    self.assertFalse(trial_manifest.STAMP.fullmatch('1.0-trial-0-1'))
    self.assertFalse(trial_manifest.STAMP.fullmatch('1.0-trial-12-1-extra'))


if __name__ == '__main__':
  unittest.main()
