import io
import json
import os
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path

from tools.rivpilot import trial_manifest


class TestTrialManifest(unittest.TestCase):
  def test_release_submodules(self):
    self.assertCountEqual(trial_manifest.SUBMODULES, (
      'msgq_repo', 'opendbc_repo', 'panda', 'rednose_repo', 'teleoprtc_repo', 'tinygrad_repo',
      'openpilot/sunnypilot/neural_network_data', 'jetlink_repo',
    ))

  def test_entries_record_modes_and_reject_lfs_pointers(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      (root / 'tool').write_bytes(b'#!/bin/sh\n')
      os.chmod(root / 'tool', 0o755)
      (root / 'data').write_bytes(b'data')
      os.chmod(root / 'data', 0o644)
      (root / 'link').symlink_to('data')
      (root / 'dir').mkdir(mode=0o755)
      os.chmod(root / 'dir', 0o755)
      (root / trial_manifest.MANIFEST).write_text('{}')
      files = trial_manifest.entries(root)
      self.assertEqual({name: (entry['type'], entry.get('mode')) for name, entry in files.items()},
                       {'data': ('file', '644'), 'dir': ('dir', '755'), 'link': ('symlink', None), 'tool': ('file', '755')})
      self.assertEqual(files['link']['target'], 'data')
      (root / 'model.pkl').write_bytes(b'version https://git-lfs.github.com/spec/v1\noid sha256:' + b'0' * 64 + b'\nsize 1\n')
      os.chmod(root / 'model.pkl', 0o644)
      with self.assertRaisesRegex(ValueError, 'LFS pointer'):
        trial_manifest.entries(root)

  def _tree(self, root):
    """A small stamped tree, its manifest and receipt: verify gets past the tree check and stops at build.json."""
    (root / 'tree').mkdir(mode=0o755)
    tree = root / 'tree'
    os.chmod(tree, 0o755)
    (tree / 'prebuilt').write_bytes(b'')
    (tree / 'bin').mkdir()
    (tree / 'bin' / 'tool').write_bytes(b'#!/bin/sh\n')
    os.chmod(tree / 'bin' / 'tool', 0o750)
    (tree / 'bin' / 'link').symlink_to('tool')
    trial_manifest.normalize_modes(tree)
    (tree / trial_manifest.MANIFEST).write_text(json.dumps({'format': trial_manifest.FORMAT, 'files': trial_manifest.entries(tree)}))
    (tree / trial_manifest.MANIFEST).chmod(0o644)
    receipt = root / 'receipt.json'
    receipt.write_text(json.dumps({'manifest_sha256': trial_manifest.digest(tree / trial_manifest.MANIFEST)}))
    return tree, receipt

  def _verify_tree_only(self, tree, receipt):
    """verify checks the tree before anything else: a clean tree fails only later, on the missing build.json."""
    try:
      trial_manifest.verify(tree, receipt)
    except (FileNotFoundError, KeyError):
      return

  def test_verify_rejects_an_altered_tree(self):
    with tempfile.TemporaryDirectory() as directory:
      tree, receipt = self._tree(Path(directory))
      self._verify_tree_only(tree, receipt)
      self.assertEqual(trial_manifest.entries(tree)['bin/tool']['mode'], '755')

      os.chmod(tree / 'prebuilt', 0o666)
      with self.assertRaisesRegex(ValueError, 'permissions 666'):
        trial_manifest.verify(tree, receipt)
      os.chmod(tree / 'prebuilt', 0o755)
      with self.assertRaisesRegex(ValueError, 'changed'):
        trial_manifest.verify(tree, receipt)
      os.chmod(tree / 'prebuilt', 0o644)

      (tree / 'empty').mkdir(mode=0o755)
      os.chmod(tree / 'empty', 0o755)
      with self.assertRaisesRegex(ValueError, 'added'):
        trial_manifest.verify(tree, receipt)
      (tree / 'empty').rmdir()

      (tree / 'bin' / 'link').unlink()
      (tree / 'bin' / 'link').symlink_to('../../outside')
      with self.assertRaisesRegex(ValueError, 'leaves the tree'):
        trial_manifest.verify(tree, receipt)
      (tree / 'bin' / 'link').unlink()
      (tree / 'bin' / 'link').symlink_to('tool')
      self._verify_tree_only(tree, receipt)

  def test_verify_requires_root_and_manifest_permissions(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      tree, receipt = self._tree(root)
      os.chmod(tree, 0o777)
      with self.assertRaisesRegex(ValueError, 'permissions 755'):
        trial_manifest.verify(tree, receipt)
      os.chmod(tree, 0o755)
      os.chmod(tree / trial_manifest.MANIFEST, 0o666)
      with self.assertRaisesRegex(ValueError, 'permissions 644'):
        trial_manifest.verify(tree, receipt)
      os.chmod(tree / trial_manifest.MANIFEST, 0o644)
      self._verify_tree_only(tree, receipt)

      # extract leaves the root at 0755 whatever the umask
      archive = root / 'prebuilt.tar.gz'
      with tarfile.open(archive, 'w:gz') as tar:
        tar.add(tree, arcname='.')
      previous = os.umask(0o077)
      try:
        trial_manifest.extract(archive, root / 'strict')
      finally:
        os.umask(previous)
      self.assertEqual(stat.S_IMODE((root / 'strict').stat().st_mode), 0o755)
      self._verify_tree_only(root / 'strict', receipt)

  def test_links_through_links_are_rejected_in_the_tree(self):
    with tempfile.TemporaryDirectory() as directory:
      tree = Path(directory)
      (tree / 'dir').mkdir()
      (tree / 'dir' / 'up').symlink_to('..')
      (tree / 'chain').symlink_to('dir/up')
      trial_manifest.normalize_modes(tree)
      self.assertEqual(trial_manifest.entries(tree)['chain']['target'], 'dir/up')
      (tree / 'escape').symlink_to('dir/up/../..')
      with self.assertRaisesRegex(ValueError, 'passes through another symlink'):
        trial_manifest.entries(tree)

  def test_verify_requires_the_manifest_as_a_regular_file_inside_the_tree(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      tree, receipt = self._tree(root)
      outside = root / 'outside.json'
      outside.write_bytes((tree / trial_manifest.MANIFEST).read_bytes())
      (tree / trial_manifest.MANIFEST).unlink()
      (tree / trial_manifest.MANIFEST).symlink_to(outside)
      with self.assertRaisesRegex(ValueError, 'regular file'):
        trial_manifest.verify(tree, receipt)

  def test_modes_survive_a_tar_round_trip_under_a_normal_umask(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      tree, receipt = self._tree(root)
      archive = root / 'prebuilt.tar.gz'
      with tarfile.open(archive, 'w:gz') as tar:
        tar.add(tree, arcname='.')
      previous = os.umask(0o022)
      try:
        trial_manifest.extract(archive, root / 'extracted')
        (root / 'plain').mkdir()
        with tarfile.open(archive) as tar:
          tar.extractall(root / 'plain', filter='tar')
      finally:
        os.umask(previous)
      for unpacked in (root / 'extracted', root / 'plain'):
        self.assertEqual(trial_manifest.entries(unpacked), trial_manifest.entries(tree))
        self._verify_tree_only(unpacked, receipt)

  def test_extract_rejects_unsafe_archives(self):
    def member(name, kind=tarfile.REGTYPE, mode=0o644, linkname=''):
      info = tarfile.TarInfo(name)
      info.type, info.mode, info.linkname = kind, mode, linkname
      return info

    cases = {
      'Unsafe archive path': [member('../escape')],
      'Unsafe archive path ': [member('/abs')],
      'Symlink leaves': [member('./link', tarfile.SYMTYPE, 0o777, '../../etc')],
      'below a symlink': [member('./link', tarfile.SYMTYPE, 0o777, 'dir'), member('./link/file')],
      # the same, with the entry before the symlink
      'below a symlink ': [member('./link/file'), member('./link', tarfile.SYMTYPE, 0o777, 'dir')],
      # dir/up is the root, so dir/up/../.. leaves it, although the path alone looks inside
      'passes through another symlink': [member('./dir', tarfile.DIRTYPE, 0o755), member('./dir/up', tarfile.SYMTYPE, 0o777, '..'),
                                         member('./escape', tarfile.SYMTYPE, 0o777, 'dir/up/../..')],
      'cycle': [member('./a', tarfile.SYMTYPE, 0o777, 'b'), member('./b', tarfile.SYMTYPE, 0o777, 'a')],
      'archive root': [member('.', tarfile.DIRTYPE, 0o777)],
      'Duplicate': [member('./a'), member('./a')],
      'permissions 666': [member('./a', mode=0o666)],
      'permissions 777': [member('./d', tarfile.DIRTYPE, 0o777)],
      'Unsupported': [member('./hard', tarfile.LNKTYPE, 0o644, 'a')],
    }
    for message, members in cases.items():
      with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / 'bad.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
          for info in members:
            tar.addfile(info, io.BytesIO(b'') if info.isreg() else None)
        with self.assertRaisesRegex(ValueError, message.strip()):
          trial_manifest.extract(archive, Path(directory) / 'out')
        self.assertFalse((Path(directory) / 'out').exists())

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

  def test_build_number_input(self):
    for value, expected in (('', None), (None, None), ('  ', None), ('1', 1), ('13', 13), (' 13 ', 13), ('9999', 9999)):
      self.assertEqual(trial_manifest.build_number(value), expected, value)
    for value in ('0', '013', '-1', '1.5', 'abc', '10000', '13; rm -rf /'):
      with self.assertRaises(ValueError, msg=value):
        trial_manifest.build_number(value)

  def _version_tree(self, directory, comma):
    root = Path(directory)
    (root / 'openpilot/common').mkdir(parents=True)
    (root / 'openpilot/common/version.h').write_text(f'#define COMMA_VERSION "{comma}"\n')
    return root

  def test_label_takes_the_trees_openpilot_version(self):
    with tempfile.TemporaryDirectory() as directory:
      root = self._version_tree(directory, '1.1')
      self.assertEqual(trial_manifest.rivpilot_info(root, '1.0-trial-7-2', 1),
                       {'stamp': '1.0-trial-7-2', 'openpilot_version': '1.1', 'build_number': 1, 'label': 'RivPilot 1.1 · Build 1'})
      self.assertEqual(trial_manifest.rivpilot_info(root, '1.0-trial-7-2', None)['label'], 'RivPilot 1.1 · trial build')

  def test_build_numbers_are_neither_unique_nor_ordered(self):
    # the same number on two runs, and a lower number after a higher one, both verify: the stamp identifies the build
    with tempfile.TemporaryDirectory() as directory:
      root = self._version_tree(directory, '1.0')
      for stamp, number in (('1.0-trial-20-1', 13), ('1.0-trial-21-1', 13), ('1.0-trial-22-1', 2), ('1.0-trial-23-1', None)):
        trial_manifest.check_rivpilot_info(root, {'rivpilot': trial_manifest.rivpilot_info(root, stamp, number)}, stamp)

  def test_label_must_match_the_build(self):
    with tempfile.TemporaryDirectory() as directory:
      root = self._version_tree(directory, '1.0')
      good = trial_manifest.rivpilot_info(root, '1.0-trial-20-1', 13)
      bad = [{}, {**good, 'stamp': '1.0-trial-21-1'}, {**good, 'openpilot_version': '1.1'}, {**good, 'label': 'RivPilot 1.0 · Build 14'},
             {**good, 'build_number': '13'}, {**good, 'build_number': True}, {**good, 'build_number': 0}, {**good, 'extra': 1}]
      for info in bad:
        with self.assertRaises(ValueError, msg=info):
          trial_manifest.check_rivpilot_info(root, {'rivpilot': info}, '1.0-trial-20-1')
      with self.assertRaises(ValueError):
        trial_manifest.check_rivpilot_info(root, {}, '1.0-trial-20-1')


if __name__ == '__main__':
  unittest.main()
