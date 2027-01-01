"""Small packages for the tests, made and verified by the real trial_manifest.py. Only the native, firmware and model
inspection is replaced."""
import json
import os
import shutil
import subprocess
import tarfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from tools.rivpilot import trial_manifest
from tools.rivpilot.release_assets import archive_names, asset_names

NOTES = """RivPilot 1.0 Build 17
=====================
* The stalk works like the stock one
* Lane centering is on by default
* Try it on a quiet road first"""


def git(cwd, *args):
  env = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
  return subprocess.check_output(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *args],
                                 cwd=cwd, text=True, stderr=subprocess.DEVNULL, env=env, timeout=30).strip()


class PackageTestCase(unittest.TestCase):
  def setUp(self):
    published = {'identical': True, 'files': {}, 'staging_commit': 's', 'sunnypilot_master': 'm', 'tinygrad': 't'}
    replaced = {'SUBMODULES': ('panda',), 'HF_DEFAULTS': {}, 'STAGING_BLOBS': {}}
    returns = {'inspect_native': None, 'inspect_firmware': {}, 'verify_compiled_models': (True, {}), 'staging_tree': {},
               'compare_models': published, 'compare_tree': {}}
    for name, value in replaced.items():
      self.enterContext(patch.object(trial_manifest, name, value))
    for name, value in returns.items():
      self.enterContext(patch.object(trial_manifest, name, return_value=value))

  def source(self, directory, notes=NOTES):
    """A git repository with the few files that name a build."""
    source = Path(directory) / 'source'
    files = {'openpilot/common/version.h': '#define COMMA_VERSION "1.0"\n', 'CHANGELOG.md': notes + '\n\nolder notes\n',
             'launch_env.sh': 'export AGNOS_VERSION="1"\n',
             'openpilot/common/hardware/comma/agnos.json': json.dumps([{'name': 'system', 'hash': 'a', 'hash_raw': 'b'}])}
    for name, text in files.items():
      (source / name).parent.mkdir(parents=True, exist_ok=True)
      (source / name).write_text(text)
    (source / 'panda').mkdir()
    for repo in (source / 'panda', source):
      git(repo, 'init', '-q')
      git(repo, 'add', '.')
      git(repo, 'commit', '-q', '--allow-empty', '-m', 'x')
    return source, files

  def build(self, directory, notes=NOTES, add=lambda tree: None, *, repository: str | None = 'mcflycodes/RivPilot', **inputs):
    """Package the source as the build script does. add puts built files in the tree. Returns the tree and its receipt."""
    source, files = self.source(directory, notes)
    tree, output = Path(directory) / 'tree', Path(directory) / 'output'
    output.mkdir()
    for name in files:
      (tree / name).parent.mkdir(parents=True, exist_ok=True)
      (tree / name).write_bytes((source / name).read_bytes())
    (tree / 'prebuilt').write_bytes(b'')
    add(tree)
    sha = git(source, 'rev-parse', 'HEAD')
    env = {'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '2', 'GITHUB_WORKFLOW_SHA': sha,
           'RIVPILOT_RELEASE_KIND': '', 'RIVPILOT_BUILD_NUMBER': '', 'RIVPILOT_STAGE_NUMBER': '', **inputs}
    with patch.dict(os.environ, env), chdir(source):
      if repository is None:
        os.environ.pop('GITHUB_REPOSITORY', None)
      else:
        os.environ['GITHUB_REPOSITORY'] = repository
      trial_manifest.create(tree, output / 'receipt.json', output)
    return tree, output / 'receipt.json'

  def artifact(self, directory, kind='release', number='17', stage='', *, repository='mcflycodes/RivPilot', **kwargs) -> Path:
    """The six files of a build's workflow artifact."""
    def add(tree):
      (tree / trial_manifest.QCOM_REPORT).write_text('{}\n')
      kwargs.get('add', lambda tree: None)(tree)

    notes = kwargs.get('notes', NOTES.replace('Build 17', f'Build {number}'))
    tree, receipt = self.build(directory, notes, add, repository=repository,
                               RIVPILOT_RELEASE_KIND=kind, RIVPILOT_BUILD_NUMBER=number, RIVPILOT_STAGE_NUMBER=stage)
    output = receipt.parent
    shutil.copy(tree / trial_manifest.QCOM_REPORT, output)
    stamp = (tree / 'RIVPILOT_BUILD').read_text().strip()
    tag = f'rivpilot-{stamp}' if kind != 'trial' else None
    archive, checksum = archive_names(tag)
    with tarfile.open(output / archive, 'w:gz') as tar:
      tar.add(tree, arcname='.')
    (output / checksum).write_text(f"{trial_manifest.digest(output / archive)}  {archive}\n")
    assert sorted(path.name for path in output.iterdir()) == sorted(asset_names(tag))
    return output
