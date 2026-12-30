import io
import json
import os
import stat
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from openpilot.system.ui.lib.rivpilot_brand import valid_info
from tools.rivpilot import trial_manifest

NOTES = """RivPilot 1.0 Build 17
=====================
* The stalk works like the stock one
* Lane centering is on by default
* Try it on a quiet road first"""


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

  def _version_tree(self, directory, comma):
    root = Path(directory)
    (root / 'openpilot/common').mkdir(parents=True)
    (root / 'openpilot/common/version.h').write_text(f'#define COMMA_VERSION "{comma}"\n')
    (root / 'CHANGELOG.md').write_text(NOTES + '\n\nsunnypilot Version 2026.002.000\n')
    return root

  def test_info_takes_the_trees_openpilot_version(self):
    with tempfile.TemporaryDirectory() as directory:
      root = self._version_tree(directory, '1.1')
      self.assertEqual(trial_manifest.rivpilot_info(root, '1.1-build-1'),
                       {'kind': 'release', 'stamp': '1.1-build-1', 'openpilot_version': '1.1', 'build_number': 1, 'label': 'RivPilot 1.1 · Build 1'})
      self.assertEqual(trial_manifest.rivpilot_info(root, '1.1-trial-7-2'),
                       {'kind': 'trial', 'stamp': '1.1-trial-7-2', 'openpilot_version': '1.1', 'build_number': None, 'label': 'RivPilot 1.1 · trial build'})
      for stamp in ('1.0-build-1', '1.0-trial-7-2', '1.1-build-0', '1.1', None):
        with self.assertRaises(ValueError, msg=stamp):
          trial_manifest.rivpilot_info(root, stamp)

  def test_build_json_must_match_the_stamp(self):
    with tempfile.TemporaryDirectory() as directory:
      root = self._version_tree(directory, '1.0')

      def metadata(stamp):
        channel, version, notes = trial_manifest.openpilot_info(root, stamp)
        return {'channel': channel, 'openpilot': {'version': version, 'release_notes': notes}, 'rivpilot': trial_manifest.rivpilot_info(root, stamp)}

      for stamp in ('1.0-build-17', '1.0-build-17-rc1', '1.0-build-17-dev1', '1.0-trial-20-1'):
        trial_manifest.check_build_info(root, metadata(stamp), stamp)

      stamp = '1.0-build-17-rc1'
      good = metadata(stamp)
      block = good['rivpilot']
      bad = [{**good, 'rivpilot': info} for info in (
        None, {}, {**block, 'kind': 'release'}, {**block, 'stamp': '1.0-build-17'}, {**block, 'openpilot_version': '1.1'},
        {**block, 'label': 'RivPilot 1.0 · Build 17'}, {**block, 'build_number': '17'}, {**block, 'build_number': 17.0},
        {**block, 'extra': 1}, {k: v for k, v in block.items() if k != 'kind'})]
      bad += [{**good, 'channel': 'rivpilot-1.0-trial'}]
      bad += [{**good, 'openpilot': {**good['openpilot'], key: value}} for key, value in (
        ('version', 'RivPilot 1.0-trial-20-1'), ('version', 'RivPilot 1.0 Build 17'), ('release_notes', trial_manifest.TRIAL_NOTES))]
      # the exact mix that shipped as Build 16: a trial stamp and version under a numbered label
      bad += [{**metadata('1.0-trial-20-1'), 'rivpilot': {**block, 'kind': 'trial', 'stamp': '1.0-trial-20-1', 'label': 'RivPilot 1.0 · Build 17'}}]
      for data in bad:
        with self.assertRaises(ValueError, msg=data):
          trial_manifest.check_build_info(root, data, stamp)

      # true is not 1
      stamp = '1.0-build-1'
      with patch.object(trial_manifest, 'openpilot_info', return_value=('sp-1.0', 'RivPilot 1.0 Build 1', '')):
        good = metadata(stamp)
        trial_manifest.check_build_info(root, good, stamp)
        good['rivpilot']['build_number'] = True
        with self.assertRaises(ValueError):
          trial_manifest.check_build_info(root, good, stamp)

  def test_numbered_build_needs_its_own_notes(self):
    with tempfile.TemporaryDirectory() as directory:
      root = self._version_tree(directory, '1.0')
      with self.assertRaisesRegex(ValueError, 'Build 18'):
        trial_manifest.openpilot_info(root, '1.0-build-18')
      self.assertEqual(trial_manifest.openpilot_info(root, '1.0-trial-1-1')[2], trial_manifest.TRIAL_NOTES)


class TestCreateAndVerify(unittest.TestCase):
  """create and verify on a small git repository. Only the native, firmware and model inspection is replaced."""

  def _git(self, cwd, *args):
    return subprocess.check_output(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *args],
                                   cwd=cwd, text=True, stderr=subprocess.DEVNULL).strip()

  def _source(self, directory):
    source = Path(directory) / 'source'
    files = {'openpilot/common/version.h': '#define COMMA_VERSION "1.0"\n', 'CHANGELOG.md': NOTES + '\n\nolder notes\n',
             'launch_env.sh': 'export AGNOS_VERSION="1"\n',
             'openpilot/common/hardware/comma/agnos.json': json.dumps([{'name': 'system', 'hash': 'a', 'hash_raw': 'b'}])}
    for name, text in files.items():
      (source / name).parent.mkdir(parents=True, exist_ok=True)
      (source / name).write_text(text)
    (source / 'panda').mkdir()
    for repo in (source / 'panda', source):
      self._git(repo, 'init', '-q')
      self._git(repo, 'add', '.')
      self._git(repo, 'commit', '-q', '--allow-empty', '-m', 'x')
    return source, files

  def _build(self, directory, **inputs):
    """Package the source as the build script does. Returns the tree and its receipt."""
    source, files = self._source(directory)
    tree, output = Path(directory) / 'tree', Path(directory) / 'output'
    output.mkdir()
    for name in files:
      (tree / name).parent.mkdir(parents=True, exist_ok=True)
      (tree / name).write_bytes((source / name).read_bytes())
    (tree / 'prebuilt').write_bytes(b'')
    sha = self._git(source, 'rev-parse', 'HEAD')
    env = {'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '2', 'GITHUB_REPOSITORY': 'mcflycodes/RivPilot', 'GITHUB_WORKFLOW_SHA': sha,
           'RIVPILOT_RELEASE_KIND': '', 'RIVPILOT_BUILD_NUMBER': '', 'RIVPILOT_STAGE_NUMBER': '', **inputs}
    with patch.dict(os.environ, env), chdir(source):
      trial_manifest.create(tree, output / 'receipt.json', output)
    return tree, output / 'receipt.json'

  def setUp(self):
    published = {'identical': True, 'files': {}, 'staging_commit': 's', 'sunnypilot_master': 'm', 'tinygrad': 't'}
    replaced = {'SUBMODULES': ('panda',), 'HF_DEFAULTS': {}, 'STAGING_BLOBS': {}}
    returns = {'inspect_native': None, 'inspect_firmware': {}, 'verify_compiled_models': (True, {}), 'staging_tree': {},
               'compare_models': published, 'compare_tree': {}}
    for name, value in replaced.items():
      self.enterContext(patch.object(trial_manifest, name, value))
    for name, value in returns.items():
      self.enterContext(patch.object(trial_manifest, name, return_value=value))

  def test_every_kind_round_trips(self):
    cases = {
      ('release', '17', ''): ('1.0-build-17', 'RivPilot 1.0 Build 17', 'RivPilot 1.0 · Build 17', 'sp-1.0', NOTES),
      ('rc', '17', '1'): ('1.0-build-17-rc1', 'RivPilot 1.0 Build 17 RC1', 'RivPilot 1.0 · Build 17 RC1', 'sp-1.0', NOTES),
      ('dev', '17', '1'): ('1.0-build-17-dev1', 'RivPilot 1.0 Build 17 dev1', 'RivPilot 1.0 · Build 17 dev1', 'sp-1.0', NOTES),
      ('', '', ''): ('1.0-trial-123-2', 'RivPilot 1.0-trial-123-2', 'RivPilot 1.0 · trial build', 'rivpilot-1.0-trial', trial_manifest.TRIAL_NOTES),
    }
    for (kind, number, stage), (stamp, version, label, channel, notes) in cases.items():
      with self.subTest(stamp=stamp), tempfile.TemporaryDirectory() as directory:
        tree, receipt = self._build(directory, RIVPILOT_RELEASE_KIND=kind, RIVPILOT_BUILD_NUMBER=number, RIVPILOT_STAGE_NUMBER=stage)
        build = json.loads((tree / 'build.json').read_text())
        self.assertEqual((tree / 'RIVPILOT_BUILD').read_text(), stamp + '\n')
        self.assertEqual((build['channel'], build['openpilot']['version'], build['openpilot']['release_notes']), (channel, version, notes))
        self.assertEqual((build['rivpilot']['kind'], build['rivpilot']['stamp'], build['rivpilot']['label']), (kind or 'trial', stamp, label))
        self.assertTrue(valid_info(build['rivpilot']))
        self.assertEqual((tree / 'prebuilt').stat().st_size, 0)
        self.assertEqual(json.loads(receipt.read_text())['run_id'], '123')
        # the publish job verifies from a plain checkout: no git, no submodules
        with patch.object(trial_manifest, 'git', side_effect=AssertionError), chdir(directory):
          trial_manifest.verify(tree, receipt)

  def test_create_refuses_bad_inputs_before_stamping(self):
    for kind, number, stage in (('trial', '16', ''), ('', '16', ''), ('trial', '', '1'), ('rc', '17', ''), ('dev', '17', ''), ('release', '17', '1'),
                                ('release', '', ''), ('release', '18', ''), ('beta', '17', '')):
      with self.subTest(kind=kind, number=number, stage=stage), tempfile.TemporaryDirectory() as directory:
        with self.assertRaises(ValueError):
          self._build(directory, RIVPILOT_RELEASE_KIND=kind, RIVPILOT_BUILD_NUMBER=number, RIVPILOT_STAGE_NUMBER=stage)
        self.assertFalse((Path(directory) / 'tree/build.json').exists())

  def test_verify_rejects_a_renamed_build(self):
    """Even with a manifest and receipt made to match the altered files, the names must agree with the stamp."""
    def reseal(tree, receipt, **changes):
      path = tree / trial_manifest.MANIFEST
      trial_manifest.write_json(path, {**json.loads(path.read_text()), 'files': trial_manifest.entries(tree), **changes})
      trial_manifest.write_json(receipt, {**json.loads(receipt.read_text()), 'manifest_sha256': trial_manifest.digest(path)})

    def edit(tree, **changes):
      build = json.loads((tree / 'build.json').read_text())
      build['openpilot'].update(changes)
      trial_manifest.write_json(tree / 'build.json', build)

    with tempfile.TemporaryDirectory() as directory:
      tree, receipt = self._build(directory, RIVPILOT_RELEASE_KIND='release', RIVPILOT_BUILD_NUMBER='17')
      edit(tree, version='RivPilot 1.0-trial-123-2')
      with self.assertRaisesRegex(ValueError, 'Tree differs'):
        trial_manifest.verify(tree, receipt)
      reseal(tree, receipt)
      with self.assertRaisesRegex(ValueError, 'channel, version or release notes'):
        trial_manifest.verify(tree, receipt)
      edit(tree, version='RivPilot 1.0 Build 17', release_notes='other')
      reseal(tree, receipt)
      with self.assertRaisesRegex(ValueError, 'channel, version or release notes'):
        trial_manifest.verify(tree, receipt)
      edit(tree, release_notes=NOTES)
      reseal(tree, receipt, version='RivPilot 1.0 Build 18')
      with self.assertRaisesRegex(ValueError, 'Manifest channel or version'):
        trial_manifest.verify(tree, receipt)
      reseal(tree, receipt, version='RivPilot 1.0 Build 17', build='1.0-build-18')
      with self.assertRaisesRegex(ValueError, 'RIVPILOT_BUILD'):
        trial_manifest.verify(tree, receipt)
      reseal(tree, receipt, build='1.0-build-17')
      trial_manifest.verify(tree, receipt)

    with tempfile.TemporaryDirectory() as directory:
      tree, receipt = self._build(directory)
      trial_manifest.write_json(receipt, {**json.loads(receipt.read_text()), 'run_attempt': '3'})
      with self.assertRaisesRegex(ValueError, 'run and attempt'):
        trial_manifest.verify(tree, receipt)


if __name__ == '__main__':
  unittest.main()
