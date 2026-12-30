#!/usr/bin/env python3
"""Create or verify the manifest of a RivPilot 1.0 comma four build: an unnumbered trial or a numbered dev, rc or release build.

create: stamps the build (RIVPILOT_BUILD, build.json, git_src_commit), checks that every packaged source file is the
committed one (git blob or Git LFS object), that the native services are AArch64, that the Panda firmware is
debug-signed for the pinned panda commit and that the compiled models match sunnypilot's published builds, then
writes rivpilot-manifest.json (the type and permission bits of every file, directory and symlink, file sha256s,
symlink targets, submodule pins, model hashes, OS hashes, build stamp) and a receipt that binds the manifest digest
to the workflow run.
extract: checks every archive entry (paths, types, link targets, permission bits) before unpacking.
verify: re-checks a freshly unpacked tree against its receipt, before its first launch: the launcher and the
running software add files to the tree.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import tarfile
from pathlib import Path
import struct
import subprocess
import urllib.request
import zlib

from openpilot.system.ui.lib.rivpilot_brand import comma_version, format_label, format_version, parse_stamp
from tools.rivpilot.qcom_pickle_compare import HF_DEFAULTS, STAGING_BLOBS, blob_id, compare_models, compare_tree, staging_tree
from tools.rivpilot.release_notes import build_stamp, parse_inputs, read_changelog_top_block, validate_human_notes

MANIFEST = 'rivpilot-manifest.json'
FORMAT = 3
TRIAL_CHANNEL = 'rivpilot-1.0-trial'
CHANNEL = 'sp-1.0'  # a numbered build names the branch it is released from
FIRMWARE = 'panda/board/obj/panda_h7.bin.signed'
BOOTSTUB = 'panda/board/obj/bootstub.panda_h7.bin'
QCOM_REPORT = 'qcom-model-verification.json'
MODELS = 'openpilot/selfdrive/modeld/models'
SUBMODULES = ('msgq_repo', 'opendbc_repo', 'panda', 'rednose_repo', 'teleoprtc_repo', 'tinygrad_repo',
              'openpilot/sunnypilot/neural_network_data', 'jetlink_repo')
LFS_POINTER = re.compile(rb'version https://git-lfs.github.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize (\d+)\n')
MAX_FILE = 95 * 1024 * 1024
TRIAL_NOTES = ' '.join(('RivPilot 1.0 trial build, not a release: sunnypilot 1.0 (master 273a337e40, version 2026.003.000,',
                        'with openpilot 1.0) plus the Rivian layer. See ATTRIBUTION.md and docs/RIVPILOT_1_0_TRIAL.md.'))
NATIVE = ('openpilot/system/camerad/camerad', 'openpilot/selfdrive/pandad/pandad',
          'openpilot/system/loggerd/loggerd', 'openpilot/system/loggerd/encoderd',
          'openpilot/selfdrive/controls/lib/longitudinal_mpc_lib/acados_ocp_solver_pyx.so')


def digest(path):
  with path.open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def git(*args, cwd=None):
  return subprocess.check_output(['git', *args], text=True, cwd=cwd).strip()


FILE_MODES = (0o644, 0o755)
DIR_MODE = 0o755


def inside(name, target):
  """A symlink target is relative and stays inside the tree, judged on the path alone."""
  resolved = os.path.normpath(os.path.join(os.path.dirname(name), target))
  return not os.path.isabs(target) and resolved != '..' and not resolved.startswith('../')


def check_links(names, links):
  """With the complete entry list: no entry below a symlink, and every symlink stays inside the tree.

  A target may itself be a symlink (the chain is followed, cycles fail), but no directory on a target's path may
  be one, so the lexical check of each target is also where it resolves.
  """
  for name in names:
    parts = name.split('/')
    if any('/'.join(parts[:i]) in links for i in range(1, len(parts))):
      raise ValueError(f'Entry below a symlink: {name}')
  resolved = {}
  for name, target in links.items():
    if not inside(name, target):
      raise ValueError(f'Symlink leaves the tree: {name} -> {target}')
    # walk the target as written: every directory it enters on the way must be a real one
    parts = name.split('/')[:-1]
    steps = [step for step in target.split('/') if step not in ('', '.')]
    for step in steps[:-1]:
      if step == '..':
        if not parts:
          raise ValueError(f'Symlink leaves the tree: {name} -> {target}')
        parts.pop()
        continue
      parts.append(step)
      if '/'.join(parts) in links:
        raise ValueError(f'Symlink target passes through another symlink: {name} -> {target}')
    resolved[name] = os.path.normpath(os.path.join(os.path.dirname(name), target))
  for name in links:
    seen, path = {name}, resolved[name]
    while path in resolved:
      if path in seen:
        raise ValueError(f'Symlink cycle: {name}')
      seen.add(path)
      path = resolved[path]


def walk(root):
  """Every directory, file and symlink under root, without following symlinks."""
  found = []
  for directory, dirs, names in os.walk(root):
    base = Path(directory)
    found += [base / name for name in dirs + names]
  return sorted(found)


def normalize_modes(root):
  """Directories 0755, files 0755 if executable else 0644: bits that survive tar under a 022 umask."""
  root.chmod(DIR_MODE)
  for path in walk(root):
    if path.is_symlink():
      continue
    mode = path.lstat().st_mode
    path.chmod(DIR_MODE if path.is_dir() else 0o755 if mode & 0o111 else 0o644)


def entries(root):
  """The type, permission bits and content of every entry of the tree, the manifest excluded."""
  result = {}
  for path in walk(root):
    name = path.relative_to(root).as_posix()
    if name == MANIFEST:
      continue
    info = path.lstat()
    mode = stat.S_IMODE(info.st_mode)
    if stat.S_ISLNK(info.st_mode):
      result[name] = {'type': 'symlink', 'target': os.readlink(path)}
    elif stat.S_ISDIR(info.st_mode):
      if mode != DIR_MODE:
        raise ValueError(f'Unexpected directory permissions {mode:o}: {name}')
      result[name] = {'type': 'dir', 'mode': f'{mode:o}'}
    elif stat.S_ISREG(info.st_mode):
      if mode not in FILE_MODES:
        raise ValueError(f'Unexpected file permissions {mode:o}: {name}')
      if info.st_size > MAX_FILE:
        raise ValueError(f'{name} exceeds the size limit of {MAX_FILE} bytes')
      with path.open('rb') as stream:
        if stream.read(43).startswith(b'version https://git-lfs.github.com/spec/v1\n'):
          raise ValueError(f'Unresolved LFS pointer: {name}')
      result[name] = {'type': 'file', 'mode': f'{mode:o}', 'sha256': digest(path)}
    else:
      raise ValueError(f'Unsupported file type: {name}')
  check_links(result, {name: entry['target'] for name, entry in result.items() if entry['type'] == 'symlink'})
  return result


def load_manifest(root):
  """The manifest, only as a 0644 regular file directly inside a real 0755 root directory."""
  info = root.lstat()
  if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != DIR_MODE:
    raise ValueError(f'{root} must be a directory with permissions 755')
  info = (root / MANIFEST).lstat()
  if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
    raise ValueError(f'{MANIFEST} must be a regular file inside the tree')
  if stat.S_IMODE(info.st_mode) != 0o644:
    raise ValueError(f'{MANIFEST} must have permissions 644')
  return json.loads((root / MANIFEST).read_text())


def check_member(member, symlinks, seen):
  """Reject archive entries that could write outside the destination or alter what verify checks."""
  name = member.name[2:] if member.name.startswith('./') else member.name
  if name in ('.', ''):
    if not member.isdir() or member.mode != DIR_MODE:
      raise ValueError('The archive root must be a directory with permissions 755')
    return
  parts = name.split('/')
  if name.startswith('/') or '..' in parts or '' in parts or '.' in parts:
    raise ValueError(f'Unsafe archive path: {member.name}')
  if name in seen:
    raise ValueError(f'Duplicate archive entry: {name}')
  if member.issym():
    symlinks[name] = member.linkname
  elif member.isdir():
    if member.mode != DIR_MODE:
      raise ValueError(f'Unexpected directory permissions {member.mode:o}: {name}')
  elif member.isreg():
    if member.mode not in FILE_MODES:
      raise ValueError(f'Unexpected file permissions {member.mode:o}: {name}')
  else:
    raise ValueError(f'Unsupported archive entry type: {name}')
  seen.add(name)


def extract(archive, dest):
  """Unpack a build archive into a new directory after checking every entry."""
  with tarfile.open(archive, 'r:gz') as tar:
    members = tar.getmembers()
    symlinks, seen = {}, set()
    for member in members:
      check_member(member, symlinks, seen)
    check_links(seen, symlinks)
    dest.mkdir()
    # every entry is checked: extract with the exact recorded bits, umask aside
    tar.extractall(dest, members=[m for m in members if m.name not in ('.', './')], filter='fully_trusted')
  dest.chmod(DIR_MODE)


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
        if not pointer or files[prefix + name].get('sha256') != pointer[1].decode() or path.stat().st_size != int(pointer[2]):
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


def rivpilot_info(root, stamp):
  """build.json's rivpilot block. The number restarts with each openpilot release, so on its own it is neither unique nor
  ordered: the commit identifies a build."""
  comma, build = comma_version(str(root)), parse_stamp(stamp)
  if build is None or build.comma != comma:
    raise ValueError(f"{stamp!r} is not a build stamp of the tree's openpilot version {comma}")
  return {'kind': build.kind, 'stamp': stamp, 'openpilot_version': comma, 'build_number': build.number,
          'label': format_label(comma, build.number, build.stage)}


def openpilot_info(root, stamp):
  """The channel, version and release notes of build.json, all derived from the stamp and the tree's CHANGELOG.md."""
  build, version = parse_stamp(stamp), format_version(stamp)
  if build is None or build.number is None:  # format_version accepts only stamps, and only a trial has no number
    return TRIAL_CHANNEL, version, TRIAL_NOTES
  if 'trial' in version.lower():
    raise ValueError(f'A numbered build must not be called a trial: {version}')
  notes = read_changelog_top_block(root / 'CHANGELOG.md')
  validate_human_notes(notes, build.number)
  return CHANNEL, version, notes


def check_build_info(root, metadata, stamp):
  # compared as JSON text, where 1, 1.0 and true differ
  if json.dumps(metadata.get('rivpilot'), sort_keys=True) != json.dumps(rivpilot_info(root, stamp), sort_keys=True):
    raise ValueError("build.json does not match the build stamp: kind, number, label or the tree's openpilot version")
  if (metadata['channel'], metadata['openpilot']['version'], metadata['openpilot']['release_notes']) != openpilot_info(root, stamp):
    raise ValueError('build.json does not match the build stamp: channel, version or release notes')


def create(root, receipt, comparison):
  sha = git('rev-parse', 'HEAD')
  submodules = {path: git('-C', path, 'rev-parse', 'HEAD') for path in SUBMODULES}
  for path, commit in submodules.items():
    if git('rev-parse', f'HEAD:{path}') != commit:
      raise ValueError(f'{path} differs from the source gitlink')

  inputs = parse_inputs(os.environ.get('RIVPILOT_RELEASE_KIND') or 'trial', os.environ.get('RIVPILOT_BUILD_NUMBER'),
                        os.environ.get('RIVPILOT_STAGE_NUMBER'))
  build = build_stamp(root, inputs, os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT'])
  channel, version, notes = openpilot_info(root, build)
  (root / 'RIVPILOT_BUILD').write_text(build + '\n')
  (root / 'git_src_commit').write_text(sha)
  write_json(root / 'build.json', {
    'channel': channel,
    'openpilot': {
      'version': version,
      'release_notes': notes,
      'git_commit': sha,
      'git_commit_date': git('show', '-s', "--format='%ct %ci'", sha),
      'git_origin': 'https://github.com/mcflycodes/RivPilot.git',
      'build_style': 'prebuilt',
    },
    'rivpilot': rivpilot_info(root, build),
  })

  normalize_modes(root)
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
    'format': FORMAT,
    'source_sha': sha,
    'submodules': submodules,
    'build': build,
    'version': version,
    'channel': channel,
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
  (root / MANIFEST).chmod(0o644)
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
  manifest = load_manifest(root)
  if provenance['manifest_sha256'] != digest(root / MANIFEST):
    raise ValueError('Receipt manifest digest mismatch')
  if manifest.get('format') != FORMAT:
    raise ValueError(f"Manifest format {manifest.get('format')} is not {FORMAT}")
  # every entry's type, bits and content first, so the reads below cannot be redirected
  files = entries(root)
  if manifest['files'] != files:
    added, missing = sorted(files.keys() - manifest['files'].keys()), sorted(manifest['files'].keys() - files.keys())
    changed = sorted(name for name in files.keys() & manifest['files'].keys() if files[name] != manifest['files'][name])
    raise ValueError(f'Tree differs from the manifest: added {added[:5]}, missing {missing[:5]}, changed {changed[:5]}')
  sha = manifest['source_sha']
  metadata = json.loads((root / 'build.json').read_text())
  if any(commit != sha for commit in (provenance['source_sha'], provenance['workflow_sha'],
                                      metadata['openpilot']['git_commit'], (root / 'git_src_commit').read_text())):
    raise ValueError('Source SHA mismatch')
  stamp, run = manifest['build'], f"{provenance['run_id']}-{provenance['run_attempt']}"
  if not re.fullmatch(r'[1-9][0-9]*-[1-9][0-9]*', run) or ('-trial-' in stamp and not stamp.endswith(f'-trial-{run}')):
    raise ValueError('Receipt run and attempt do not match the build stamp')
  if (root / 'RIVPILOT_BUILD').read_text() != stamp + '\n':
    raise ValueError('RIVPILOT_BUILD does not match the build stamp')
  check_build_info(root, metadata, stamp)
  if (manifest['channel'], manifest['version']) != (metadata['channel'], metadata['openpilot']['version']):
    raise ValueError('Manifest channel or version does not match build.json')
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
  print(f"Verified {metadata['openpilot']['version']}: {len(files)} files, AArch64 binaries, models and Panda firmware for {sha}")


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  operations = parser.add_subparsers(dest='operation', required=True)
  create_parser = operations.add_parser('create', help='stamp the built tree and write its manifest and receipt')
  create_parser.add_argument('tree', type=Path)
  create_parser.add_argument('receipt', type=Path)
  create_parser.add_argument('--comparison', type=Path, required=True, help="where to write the published-build comparison")
  extract_parser = operations.add_parser('extract', help='check every archive entry, then unpack into a new directory')
  extract_parser.add_argument('archive', type=Path)
  extract_parser.add_argument('tree', type=Path)
  verify_parser = operations.add_parser('verify', help='check a freshly unpacked tree, before its first launch')
  verify_parser.add_argument('tree', type=Path)
  verify_parser.add_argument('receipt', type=Path)
  args = parser.parse_args()
  if args.operation == 'create':
    create(args.tree, args.receipt, args.comparison)
  elif args.operation == 'extract':
    extract(args.archive, args.tree)
  else:
    verify(args.tree, args.receipt)
