#!/usr/bin/env python3
"""Create or verify the artifact-only RivPilot ARM trial manifest."""

import argparse
import base64
import hashlib
import json
import os
import re
from pathlib import Path
import struct
import subprocess
import zlib

from qcom_pickle_compare import OFFICIAL_COMMIT, OFFICIAL_HASHES

MANIFEST = 'rivpilot-manifest.json'
CHANNEL = 'rivpilot-1.0-trial'
FIRMWARE = 'panda/board/obj/panda_h7.bin.signed'
BOOTSTUB = 'panda/board/obj/bootstub.panda_h7.bin'
QCOM_REPORT = 'qcom-model-verification.json'
QCOM_MODELS = {'driving_tinygrad.pkl': 'driving_supercombo.onnx', 'dmonitoring_model_tinygrad.pkl': 'dmonitoring_model.onnx'}
QCOM_WARPS = {f'{mode}_warp_{size}_tinygrad.pkl' for mode in ('driving', 'dm') for size in ('1344x760', '1928x1208')}
MODELS = 'openpilot/selfdrive/modeld/models'
BIG_MODEL = f'{MODELS}/big_driving_tinygrad.pkl'
LFS_POINTER = re.compile(rb'version https://git-lfs.github.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize (\d+)\n')
NATIVE = ('openpilot/system/camerad/camerad', 'openpilot/selfdrive/pandad/pandad',
          'openpilot/system/loggerd/loggerd', 'openpilot/system/loggerd/encoderd',
          'openpilot/selfdrive/controls/lib/longitudinal_mpc_lib/acados_ocp_solver_pyx.so')


def digest(path):
  with path.open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def entries(root):
  result = {}
  for path in sorted(root.rglob('*')):
    name = path.relative_to(root).as_posix()
    if name == MANIFEST:
      continue
    if path.is_symlink():
      result[name] = {'mode': '120000', 'sha256': hashlib.sha256(os.fsencode(path.readlink())).hexdigest()}
    elif path.is_file():
      size = path.stat().st_size
      max_size = (800 if name == BIG_MODEL else 95) * 1024 * 1024
      if size > max_size:
        raise ValueError(f'{name} exceeds the trial size limit of {max_size} bytes')
      with path.open('rb') as stream:
        if stream.read(43).startswith(b'version https://git-lfs.github.com/spec/v1\n'):
          raise ValueError(f'Unresolved LFS pointer: {name}')
      mode = '100755' if path.stat().st_mode & 0o100 else '100644'
      result[name] = {'mode': mode, 'sha256': digest(path)}
  return result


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


def git(*args):
  return subprocess.check_output(['git', *args], text=True).strip()


def verify_model_inputs(root, files):
  for name in git('ls-files', '--', MODELS).splitlines():
    blob = subprocess.check_output(['git', 'show', f'HEAD:{name}'])
    pointer = LFS_POINTER.fullmatch(blob)
    if pointer:
      expected = pointer[1].decode()
      if (root / name).stat().st_size != int(pointer[2]):
        raise ValueError(f'Model size differs from Git LFS pointer: {name}')
    else:
      expected = hashlib.sha256(blob).hexdigest()
    if files[name]['sha256'] != expected:
      raise ValueError(f'Model content differs from source: {name}')


def verify_compiled_models(root, files):
  report = json.loads((root / QCOM_REPORT).read_text())
  if report['device'].split(',')[0] != 'a630' or report['files'].keys() != QCOM_MODELS.keys() | QCOM_WARPS:
    raise ValueError('Unexpected QCOM model target or file set')
  cpu_parity = all(error['mismatched'] == 0 for record in report['files'].values() for error in record['tinygrad_cpu'].values())
  if report['cpu_parity'] != cpu_parity:
    raise ValueError('QCOM comparison status differs from the verification report')
  official = report['official_bytes']
  if official['commit'] != OFFICIAL_COMMIT or official['files'].keys() != OFFICIAL_HASHES.keys():
    raise ValueError('Unexpected official QCOM reference commit or file set')
  driving_mock = report['files']['driving_tinygrad.pkl']['official_mock_exact']
  if driving_mock != {'random': True, 'scene': True}:
    raise ValueError('Exact official driving comparison is required for both fixtures')
  for name, record in report['files'].items():
    if any(f'qcom-reference/{name}.{fixture}.npz' not in files for fixture in ('scene', 'random')):
      raise ValueError(f'Missing parked acceptance fixture: {name}')
    if files[f'{MODELS}/{name}']['sha256'] != record['sha256']:
      raise ValueError(f'Compiled model differs from verification report: {name}')
    reference = official['files'][name]
    if reference['official_sha256'] != OFFICIAL_HASHES[name] or reference['trial_sha256'] != record['sha256']:
      raise ValueError(f'Official model comparison is not bound to the expected bytes: {name}')
    if name in QCOM_MODELS and files[f'{MODELS}/{QCOM_MODELS[name]}']['sha256'] != record['onnx_sha256']:
      raise ValueError(f'Model input differs from verification report: {name}')
  return cpu_parity, {'bytes': official, 'driving_mock_exact': driving_mock}


def write_json(path, data):
  path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


def create(root, receipt):
  sha = git('rev-parse', 'HEAD')
  submodules = {path: git('-C', path, 'rev-parse', 'HEAD')
                for path in ('panda', 'opendbc_repo', 'tinygrad_repo', 'msgq_repo', 'rednose_repo', 'teleoprtc_repo')}
  for path, commit in submodules.items():
    if git('rev-parse', f'HEAD:{path}') != commit:
      raise ValueError(f'{path} differs from the source gitlink')

  agnos = next(image for image in json.loads((root / 'openpilot/common/hardware/comma/agnos.json').read_text()) if image['name'] == 'system')
  version = (root / 'openpilot/common/version.h').read_text().split('"')[1]
  build = f"1.0-trial-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
  (root / 'RIVPILOT_BUILD').write_text(build + '\n')
  (root / 'git_src_commit').write_text(sha)
  write_json(root / 'build.json', {
    'channel': CHANNEL,
    'openpilot': {
      'version': version,
      'release_notes': (root / 'RELEASES.md').read_text().split('\n\n', 1)[0],
      'git_commit': sha,
      'git_commit_date': git('show', '-s', '--format=%ci', sha),
      'git_origin': 'https://github.com/mcflycodes/RivPilot.git',
      'build_style': 'prebuilt',
    },
  })

  inspect_native(root)
  files = entries(root)
  verify_model_inputs(root, files)
  cpu_parity, official_comparison = verify_compiled_models(root, files)
  write_json(root / MANIFEST, {
    'format': 1,
    'source_sha': sha,
    'submodules': submodules,
    'build': build,
    'agnos_system_sha256': agnos['hash_raw'],
    'channel': CHANNEL,
    'panda_firmware': inspect_firmware(root, submodules['panda']),
    'qcom_cpu_parity': cpu_parity,
    'qcom_official_comparison': official_comparison,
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
  if not re.fullmatch(r'1\.0-trial-[1-9][0-9]*-[1-9][0-9]*', run_stamp) or any(
    stamp != run_stamp for stamp in (manifest['build'], (root / 'RIVPILOT_BUILD').read_text().strip())
  ):
    raise ValueError('Receipt run and attempt do not match the build stamp')
  if manifest['files'] != entries(root):
    raise ValueError('Packaged file digest or mode mismatch')
  inspect_native(root)
  cpu_parity, official_comparison = verify_compiled_models(root, manifest['files'])
  if manifest['qcom_cpu_parity'] != cpu_parity or manifest['qcom_official_comparison'] != official_comparison:
    raise ValueError('QCOM comparison status does not match manifest')
  if not manifest['qcom_cpu_parity']:
    print('QCOM CPU parity failed. Check the published control and run parked GPU acceptance before onroad use.')
  if manifest['panda_firmware'] != inspect_firmware(root, manifest['submodules']['panda']):
    raise ValueError('Panda firmware does not match manifest')
  print(f"Verified {len(manifest['files'])} files, AArch64 binaries and Panda firmware for {sha}")


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('operation', choices=('create', 'verify'))
  parser.add_argument('tree', type=Path)
  parser.add_argument('receipt', type=Path)
  args = parser.parse_args()
  (create if args.operation == 'create' else verify)(args.tree, args.receipt)
