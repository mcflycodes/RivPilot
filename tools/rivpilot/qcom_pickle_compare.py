"""Compare the trial's compiled models and tree with sunnypilot's published builds of the same base.

sunnypilot publishes two builds of the six default model files for sunnypilot master 273a337e40:
- its staging prebuilt branch (STAGING_COMMIT, built from that master commit), which holds all six as git blobs;
- its Hugging Face defaults index, which holds the driving and monitoring networks by sha256, keyed by the ONNX
  hash and the tinygrad pin.
The trial compiles its own models and must match both byte for byte. When bytes differ, first_difference() names
the first pickle opcode that differs, to tell a renamed kernel key from changed weights.
"""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import pickletools
import struct
import subprocess

SUNNYPILOT = 'https://github.com/sunnypilot/sunnypilot.git'
SUNNYPILOT_MASTER = '273a337e4017665a383d8dbbc1f2fd9735d769a9'
STAGING_COMMIT = 'ab4901c027b735e74d40727e09fe79b00a844f8e'
TINYGRAD = '8ece463716190a5ccc93d6a0f3894b97f726eae2'
MODELS = 'openpilot/selfdrive/modeld/models'

# git blob ids of the six compiled models on sunnypilot's staging prebuilt branch
STAGING_BLOBS = {
  'driving_tinygrad.pkl': '42416091d378fb8fdfbad670e0d1777f1c26ad5e',
  'dmonitoring_model_tinygrad.pkl': '508fe924d1539d8771856530d89ed65ce2fccf44',
  'driving_warp_1344x760_tinygrad.pkl': '0394dab23fde2f255592ff68efac498bb01b497d',
  'driving_warp_1928x1208_tinygrad.pkl': '9983e5834810d85305db75e2e93285f8322168f4',
  'dm_warp_1344x760_tinygrad.pkl': '6c3e6514e295da0b151342de96b123b0238da5b8',
  'dm_warp_1928x1208_tinygrad.pkl': 'acfb446050c8e507d49e16d1aeec35a8d5dacd13',
}


@dataclass(frozen=True)
class HuggingFaceDefault:
  index: str
  onnx: str
  onnx_sha256: str
  sha256: str


HF_INDEX = 'https://huggingface.co/datasets/sunnypilot/sunnypilot_models_v1/resolve/main/models/defaults'
HF_DEFAULTS = {
  'driving_tinygrad.pkl': HuggingFaceDefault(f'{HF_INDEX}/small/default_models.json', 'driving_supercombo.onnx',
                                             '586696c9557db8523c1bf47d21e6dcb6bfd7a6076eab39e550dbaa21cf80840c',
                                             '6345693ac91e1234e938b0527ba8c65e64a24dd47bf98528b962de95437020ab'),
  'dmonitoring_model_tinygrad.pkl': HuggingFaceDefault(f'{HF_INDEX}/dm/default_models.json', 'dmonitoring_model.onnx',
                                                       '107163fb8f7846310db4e4b1a2354dd9cd19ef707647463225c8049c3b5c2af0',
                                                       '4fee69e4069c77a8e1cc41e1b39105c0de1e313cc9dfe02b8605c0137dee5329'),
}


def sha256(path: Path) -> str:
  with path.open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def blob_id(path: Path) -> str:
  data = str(path.readlink()).encode() if path.is_symlink() else path.read_bytes()
  return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def published_bundle(index: dict, default: HuggingFaceDefault) -> dict:
  """The Hugging Face bundle sunnypilot's prebuilt downloads for this ONNX hash and tinygrad pin."""
  root = index.get('tinygrad_ref')
  for bundle in index['bundles']:
    if bundle['onnx_sha256'] == default.onnx_sha256 and bundle.get('tinygrad_ref', root) == TINYGRAD:
      return bundle
  raise ValueError(f'no published bundle for {default.onnx} at tinygrad {TINYGRAD}')


def parse_pickle(data: bytes) -> list[tuple[str, int]]:
  """Opcodes of an out-of-band (length-prefixed) or plain pickle, with their offsets."""
  out_of_band = len(data) > 8 and 0 < struct.unpack_from('<Q', data)[0] < len(data) - 8
  start = 8 if out_of_band else 0
  end = start + struct.unpack_from('<Q', data)[0] if out_of_band else len(data)
  operations = []
  for op, _, offset in pickletools.genops(data[start:end]):
    if offset is None:
      raise ValueError('missing position in pickle opcode stream')
    operations.append((op.name, offset))
  if operations[-1][0] != 'STOP' or operations[-1][1] != end - start - 1:
    raise ValueError('unexpected trailing bytes inside pickle')
  return [(name, start + offset) for name, offset in operations]


def first_difference(expected: bytes, actual: bytes) -> str:
  if expected == actual:
    return 'identical'
  at = next((i for i, (a, b) in enumerate(zip(expected, actual, strict=False)) if a != b), min(len(expected), len(actual)))
  try:
    operations = parse_pickle(expected)
  except Exception as exc:
    return f'differs at byte {at} (not a parsable pickle: {exc})'
  if at >= operations[-1][1]:
    return f'differs at byte {at}, in the out-of-band weights after the pickle'
  index = max(i for i, (_, offset) in enumerate(operations) if offset <= at)
  return f'differs at byte {at}, in pickle opcode {index} ({operations[index][0]})'


def staging_tree(workdir: Path) -> dict[str, str]:
  """path -> blob id for every file of sunnypilot's staging prebuilt, fetched without blobs."""
  workdir.mkdir(parents=True, exist_ok=True)
  run = lambda *args: subprocess.run(['git', '-C', str(workdir), *args], check=True, capture_output=True, text=True).stdout  # noqa: E731
  run('init', '-q')
  run('fetch', '-q', '--depth=1', '--filter=blob:none', SUNNYPILOT, STAGING_COMMIT)
  if run('rev-parse', 'FETCH_HEAD').strip() != STAGING_COMMIT:
    raise ValueError('fetched the wrong staging commit')
  message = run('log', '-1', '--format=%B', 'FETCH_HEAD')
  if f'master commit: {SUNNYPILOT_MASTER}' not in message:
    raise ValueError('the staging prebuilt was not built from the pinned sunnypilot master')
  tree = {}
  for line in run('ls-tree', '-r', '-z', 'FETCH_HEAD').split('\0'):
    if line:
      meta, path = line.split('\t', 1)
      tree[path] = meta.split()[2]
  return tree


def staging_blob(workdir: Path, blob: str) -> bytes:
  """One blob of the blob-less staging fetch; git fetches it from sunnypilot on demand."""
  return subprocess.run(['git', '-C', str(workdir), 'cat-file', 'blob', blob], check=True, capture_output=True).stdout


def compare_models(model_dir: Path, staging: dict[str, str], indexes: dict[str, dict], workdir: Path | None = None) -> dict:
  files = {}
  for name, expected in STAGING_BLOBS.items():
    if staging.get(f'{MODELS}/{name}') != expected:
      raise ValueError(f'{name}: the staging tree does not hold the pinned blob')
    record = {'sha256': sha256(model_dir / name), 'blob': blob_id(model_dir / name), 'staging_blob': expected}
    record['staging_identical'] = record['blob'] == expected
    if not record['staging_identical'] and workdir is not None:
      record['staging_difference'] = first_difference(staging_blob(workdir, expected), (model_dir / name).read_bytes())
    if name in HF_DEFAULTS:
      default = HF_DEFAULTS[name]
      artifact = published_bundle(indexes[name], default)['models'][0]['artifact']['download_uri']
      if artifact['sha256'] != default.sha256:
        raise ValueError(f'{name}: the Hugging Face index no longer lists the pinned sha256')
      record['huggingface_sha256'] = default.sha256
      record['huggingface_identical'] = record['sha256'] == default.sha256
    files[name] = record
  identical = all(r['staging_identical'] and r.get('huggingface_identical', True) for r in files.values())
  return {'staging_commit': STAGING_COMMIT, 'sunnypilot_master': SUNNYPILOT_MASTER, 'tinygrad': TINYGRAD,
          'identical': identical, 'files': files}


def tree_files(root: Path) -> list[Path]:
  """Every file and symlink under root, sorted, without following symlinked directories."""
  found = []
  for directory, dirs, names in os.walk(root):
    base = Path(directory)
    found += [base / d for d in dirs if (base / d).is_symlink()]
    found += [base / n for n in names]
  return sorted(found)


def compare_tree(root: Path, staging: dict[str, str]) -> dict:
  ours = {path.relative_to(root).as_posix(): path for path in tree_files(root)}
  same = sorted(p for p in ours if staging.get(p) == blob_id(ours[p]))
  differ = sorted(p for p in ours if p in staging and p not in same)
  return {'staging_commit': STAGING_COMMIT, 'identical': len(same), 'different': differ,
          'only_rivpilot': sorted(set(ours) - set(staging)), 'only_staging': sorted(set(staging) - set(ours))}
