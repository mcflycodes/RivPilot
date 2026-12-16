#!/usr/bin/env python3
"""Create or verify the artifact-only RivPilot 1.0 comma four trial manifest.

create: stamps the build (RIVPILOT_BUILD, build.json, git_src_commit), checks that every packaged source file is the
committed one (git blob or Git LFS object), that the native services are AArch64, that the Panda firmware is
debug-signed for the pinned panda commit and that the compiled models match sunnypilot's published builds, then
writes rivpilot-manifest.json (every file's sha256 and mode, submodule pins, model hashes, OS hashes, build stamp)
and a receipt that binds the manifest digest to the workflow run.
verify: re-checks an unpacked tree against its receipt.
"""

import argparse
import base64
import hashlib
import json
import os
import re
from pathlib import Path
import struct
import subprocess
import urllib.request
import zlib

from tools.rivpilot.qcom_pickle_compare import HF_DEFAULTS, STAGING_BLOBS, blob_id, compare_models, compare_tree, staging_tree, tree_files

MANIFEST = 'rivpilot-manifest.json'
CHANNEL = 'rivpilot-1.0-trial'
FIRMWARE = 'panda/board/obj/panda_h7.bin.signed'
BOOTSTUB = 'panda/board/obj/bootstub.panda_h7.bin'
QCOM_REPORT = 'qcom-model-verification.json'
MODELS = 'openpilot/selfdrive/modeld/models'
SUBMODULES = ('msgq_repo', 'opendbc_repo', 'panda', 'rednose_repo', 'teleoprtc_repo', 'tinygrad_repo',
              'openpilot/sunnypilot/neural_network_data')
LFS_POINTER = re.compile(rb'version https://git-lfs.github.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize (\d+)\n')
STAMP = re.compile(r'1\.0-trial-[1-9][0-9]*-[1-9][0-9]*')
MAX_FILE = 95 * 1024 * 1024
RELEASE_NOTES = ' '.join(('RivPilot 1.0 trial build, not a release: sunnypilot 1.0 (master 273a337e40, version 2026.003.000,',
                          'with openpilot 1.0) plus the Rivian layer. See ATTRIBUTION.md and docs/RIVPILOT_1_0_TRIAL.md.'))
NATIVE = ('openpilot/system/camerad/camerad', 'openpilot/selfdrive/pandad/pandad',
          'openpilot/system/loggerd/loggerd', 'openpilot/system/loggerd/encoderd',
          'openpilot/selfdrive/controls/lib/longitudinal_mpc_lib/acados_ocp_solver_pyx.so')


def digest(path):
  with path.open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def git(*args, cwd=None):
  return subprocess.check_output(['git', *args], text=True, cwd=cwd).strip()


def entries(root):
  result = {}
  for path in tree_files(root):
    name = path.relative_to(root).as_posix()
    if name == MANIFEST:
      continue
    if path.is_symlink():
      result[name] = {'mode': '120000', 'sha256': hashlib.sha256(os.fsencode(path.readlink())).hexdigest()}
      continue
    if path.stat().st_size > MAX_FILE:
      raise ValueError(f'{name} exceeds the trial size limit of {MAX_FILE} bytes')
    with path.open('rb') as stream:
      if stream.read(43).startswith(b'version https://git-lfs.github.com/spec/v1\n'):
        raise ValueError(f'Unresolved LFS pointer: {name}')
    result[name] = {'mode': '100755' if path.stat().st_mode & 0o100 else '100644', 'sha256': digest(path)}
  return result


def verify_sources(root, files):
  """Every packaged file that git tracks is the committed content; everything else was built."""
  sources = 0
  for repo in ('', *SUBMODULES):
    prefix = f'{repo}/' if repo else ''
    for line in git('ls-files', '-s', '-z', cwd=repo or None).split('\0'):
      if not line:
        continue
      meta, name = line.split('\t', 1)
      mode, blob = meta.split()[:2]
      path = root / (prefix + name)
      if mode == '160000' or prefix + name not in files:
        continue
      if blob_id(path) != blob:
        content = subprocess.check_output(['git', 'cat-file', 'blob', blob], cwd=repo or None)
        pointer = LFS_POINTER.fullmatch(content)
        if not pointer or files[prefix + name]['sha256'] != pointer[1].decode() or path.stat().st_size != int(pointer[2]):
          raise ValueError(f'Packaged file differs from the source commit: {prefix + name}')
      sources += 1
  return sources


def onnx_hashes():
  """sha256 of the ONNX sources (stripped from the tree) from their Git LFS pointers."""
  hashes = {}
  for default in HF_DEFAULTS.values():
    pointer = LFS_POINTER.fullmatch(subprocess.check_output(['git', 'show', f'HEAD:{MODELS}/{default.onnx}']))
    if not pointer:
      raise ValueError(f'{default.onnx} is not a Git LFS pointer')
    hashes[default.onnx] = pointer[1].decode()
  return hashes


def inspect_firmware(root, panda_sha):
  firmware = (root / FIRMWARE).read_bytes()
  payload, signature = firmware[:-128], firmware[-128:]
  length, = struct.unpack('<I', payload[:4])
  crc, marker, layout_version = struct.unpack('<I4sI', payload[-12:])
  if length != len(payload) or marker != b'VERS' or crc != zlib.crc32(payload[:-12]):
    raise ValueError('Panda firmware length, layout marker or CRC mismatch')

  key = base64.b64decode((root / 'panda/board/crypto/certs/debug.pub').read_text().split()[1])
  fields = []
  for _ in range(3):
    size, = struct.unpack('>I', key[:4])
    fields.append(key[4:4 + size])
    key = key[4 + size:]
  _, exponent, modulus = fields
  decoded = pow(int.from_bytes(signature, 'big'), int.from_bytes(exponent, 'big'), int.from_bytes(modulus, 'big')).to_bytes(128, 'big')
  expected = b'\x00\x01' + b'\xff' * 105 + b'\x00' + hashlib.sha1(payload[4:]).digest()
  version = (root / 'panda/board/obj/version').read_text()
  revision = re.fullmatch(r'DEV-([0-9a-f]{8,40})-DEBUG', version)
  embedded = version.encode() + b'\0'
  if not revision or not panda_sha.startswith(revision[1]) or embedded not in payload or embedded not in (root / BOOTSTUB).read_bytes():
    raise ValueError('Panda firmware version does not match the gitlink in both the app and bootstub')
  if decoded != expected:
    raise ValueError('Panda firmware debug signature mismatch')
  return {'version': version, 'layout_version': layout_version, 'signature': signature.hex()}


def inspect_native(root):
  for name in NATIVE:
    with (root / name).open('rb') as stream:
      header = stream.read(20)
    if header[:6] != b'\x7fELF\x02\x01' or header[18:20] != b'\xb7\x00':
      raise ValueError(f'{name} is not a little-endian AArch64 ELF')


def verify_compiled_models(root, files, onnx):
  report = json.loads((root / QCOM_REPORT).read_text())
  if report['device'].split(',')[0] != 'a630' or report['files'].keys() != STAGING_BLOBS.keys():
    raise ValueError('Unexpected QCOM model target or file set')
  cpu_parity = all(error['mismatched'] == 0 for record in report['files'].values() for error in record['tinygrad_cpu'].values())
  if report['cpu_parity'] != cpu_parity:
    raise ValueError('QCOM comparison status differs from the verification report')
  for name, record in report['files'].items():
    if any(f'qcom-reference/{name}.{fixture}.npz' not in files for fixture in ('scene', 'random')):
      raise ValueError(f'Missing parked acceptance fixture: {name}')
    if files[f'{MODELS}/{name}']['sha256'] != record['sha256']:
      raise ValueError(f'Compiled model differs from verification report: {name}')
    if name in HF_DEFAULTS and record['onnx_sha256'] != onnx[HF_DEFAULTS[name].onnx]:
      raise ValueError(f'Model input differs from verification report: {name}')
  runtimes = {'stock': report['stock_runtime'], 'model_manager': report['model_manager_runtime']}
  if len(runtimes['stock']) != 2 or len(runtimes['model_manager']['modeld_v2']) != 2 or not runtimes['model_manager']['check_frame_parity']:
    raise ValueError('Both model runtimes must start for both cameras')
  return cpu_parity, runtimes


def model_hashes(files, onnx):
  return {'onnx': onnx, 'compiled': {name: files[f'{MODELS}/{name}']['sha256'] for name in STAGING_BLOBS}}


def write_json(path, data):
  path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


def agnos_identity(root):
  env = (root / 'launch_env.sh').read_text()
  version = re.search(r'AGNOS_VERSION="([^"]+)"', env)
  manifest = root / 'openpilot/common/hardware/comma/agnos.json'
  system = next(image for image in json.loads(manifest.read_text()) if image['name'] == 'system')
  if not version:
    raise ValueError('launch_env.sh does not pin AGNOS_VERSION')
  return {'version': version[1], 'manifest_sha256': digest(manifest), 'system_sha256': system['hash'], 'system_raw_sha256': system['hash_raw']}


def create(root, receipt, comparison):
  sha = git('rev-parse', 'HEAD')
  submodules = {path: git('-C', path, 'rev-parse', 'HEAD') for path in SUBMODULES}
  for path, commit in submodules.items():
    if git('rev-parse', f'HEAD:{path}') != commit:
      raise ValueError(f'{path} differs from the source gitlink')

  build = f"1.0-trial-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
  (root / 'RIVPILOT_BUILD').write_text(build + '\n')
  (root / 'git_src_commit').write_text(sha)
  write_json(root / 'build.json', {
    'channel': CHANNEL,
    'openpilot': {
      'version': f'RivPilot {build}',
      'release_notes': RELEASE_NOTES,
      'git_commit': sha,
      'git_commit_date': git('show', '-s', "--format='%ct %ci'", sha),
      'git_origin': 'https://github.com/mcflycodes/RivPilot.git',
      'build_style': 'prebuilt',
    },
  })

  inspect_native(root)
  files = entries(root)
  sources = verify_sources(root, files)
  onnx = onnx_hashes()
  cpu_parity, runtimes = verify_compiled_models(root, files, onnx)

  staging = staging_tree(comparison / 'staging-git')
  indexes = {name: json.loads(urllib.request.urlopen(default.index, timeout=60).read()) for name, default in HF_DEFAULTS.items()}
  published = compare_models(root / MODELS, staging, indexes, comparison / 'staging-git')
  write_json(comparison / 'published-models.json', published)
  write_json(comparison / 'published-tree.json', compare_tree(root, staging))
  if not published['identical']:
    raise ValueError("The compiled models differ from sunnypilot's published builds: see published-models.json")

  write_json(root / MANIFEST, {
    'format': 2,
    'source_sha': sha,
    'submodules': submodules,
    'build': build,
    'version': f'RivPilot {build}',
    'channel': CHANNEL,
    'agnos': agnos_identity(root),
    'panda_firmware': inspect_firmware(root, submodules['panda']),
    'models': model_hashes(files, onnx),
    'qcom_cpu_parity': cpu_parity,
    'model_runtimes': runtimes,
    'published_models': {name: {k: v for k, v in record.items() if k != 'blob'} for name, record in published['files'].items()},
    'published_reference': {k: published[k] for k in ('staging_commit', 'sunnypilot_master', 'tinygrad')},
    'source_files_verified': sources,
    'files': files,
  })
  write_json(receipt, {
    'source_sha': sha,
    'manifest_sha256': digest(root / MANIFEST),
    'repository': os.environ['GITHUB_REPOSITORY'],
    'run_id': os.environ['GITHUB_RUN_ID'],
    'run_attempt': os.environ['GITHUB_RUN_ATTEMPT'],
    'workflow_sha': os.environ['GITHUB_WORKFLOW_SHA'],
  })


def verify(root, receipt):
  provenance = json.loads(receipt.read_text())
  manifest = json.loads((root / MANIFEST).read_text())
  if provenance['manifest_sha256'] != digest(root / MANIFEST):
    raise ValueError('Receipt manifest digest mismatch')
  sha = manifest['source_sha']
  metadata = json.loads((root / 'build.json').read_text())
  if any(commit != sha for commit in (provenance['source_sha'], provenance['workflow_sha'],
                                      metadata['openpilot']['git_commit'], (root / 'git_src_commit').read_text())):
    raise ValueError('Source SHA mismatch')
  if manifest['channel'] != CHANNEL or metadata['channel'] != CHANNEL:
    raise ValueError('Trial channel mismatch')
  run_stamp = f"1.0-trial-{provenance['run_id']}-{provenance['run_attempt']}"
  if not STAMP.fullmatch(run_stamp) or any(
    stamp != run_stamp for stamp in (manifest['build'], (root / 'RIVPILOT_BUILD').read_text().strip())
  ) or metadata['openpilot']['version'] != f'RivPilot {run_stamp}':
    raise ValueError('Receipt run and attempt do not match the build stamp')
  files = entries(root)
  if manifest['files'] != files:
    raise ValueError('Packaged file digest or mode mismatch')
  inspect_native(root)
  if manifest['agnos'] != agnos_identity(root):
    raise ValueError('AGNOS pin does not match manifest')
  onnx = manifest['models']['onnx']
  cpu_parity, runtimes = verify_compiled_models(root, files, onnx)
  if manifest['models'] != model_hashes(files, onnx) or manifest['qcom_cpu_parity'] != cpu_parity or manifest['model_runtimes'] != runtimes:
    raise ValueError('Model hashes or checks do not match manifest')
  if any(record['sha256'] != manifest['models']['compiled'][name] or not record['staging_identical']
         for name, record in manifest['published_models'].items()):
    raise ValueError("Manifest does not bind the models to sunnypilot's published builds")
  if manifest['panda_firmware'] != inspect_firmware(root, manifest['submodules']['panda']):
    raise ValueError('Panda firmware does not match manifest')
  print(f"Verified {len(files)} files, AArch64 binaries, models and Panda firmware for {sha}")


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('operation', choices=('create', 'verify'))
  parser.add_argument('tree', type=Path)
  parser.add_argument('receipt', type=Path)
  parser.add_argument('--comparison', type=Path, help='create: where to write the published-build comparison')
  args = parser.parse_args()
  if args.operation == 'create':
    if args.comparison is None:
      parser.error('create needs --comparison')
    create(args.tree, args.receipt, args.comparison)
  else:
    verify(args.tree, args.receipt)
