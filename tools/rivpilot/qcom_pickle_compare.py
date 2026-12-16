"""Check the six trial pickles against pinned comma four 1.0 artifacts without loading them."""

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import pickletools
import struct
import subprocess
import sys

OFFICIAL_COMMIT = '4cbaf87aa42dba546c8b9cc019bf1a6a6733d2e7'
OFFICIAL_HASHES = {
  'driving_tinygrad.pkl': '66ac18c7695d13296254c0c5ae95cd0ed6b1e89519a24c6a95f9d01b1c3607c5',
  'dmonitoring_model_tinygrad.pkl': '4a8748d311c92b0babd2138aed65adbe360f4cfb93909067a5cc4117fa334659',
  'driving_warp_1344x760_tinygrad.pkl': 'fa76e675c09b9792b80e3f240e825bbe95484f9fc2f9aac09f6e9b0d82ae5799',
  'driving_warp_1928x1208_tinygrad.pkl': '804d13bae87a698a53e5b612f8e65929ed97dfe5a7bc3e956daf61a9b740db50',
  'dm_warp_1344x760_tinygrad.pkl': 'b279f696cd2c034a00fb8c6879034d1bdd8dfc1568c4f405a8d990084d3a40e4',
  'dm_warp_1928x1208_tinygrad.pkl': '162720aaa931a941b0eb5dc98801de68f9cfbf79586bbba20a1b25ac951b797b',
}
TRIAL_HOST = 'arm64,cortex-a75,fp-armv8,sha2,lse,neon,crc,aes'


@dataclass(frozen=True)
class AllowedDifferences:
  host_target: int
  output_buffer: tuple[int, int] | None
  kernel_keys: tuple[int, ...]
  shadow_ids: tuple[int, ...]


# Zero-based opcodes, excluding FRAME. Bound to the six official hashes above.
# A warp's in-band output allocation is overwritten on every call. The other
# buffers, the operation structure, and the out-of-band weights stay exact.
ALLOWLIST = {
  'driving': AllowedDifferences(host_target=782, output_buffer=None, kernel_keys=(
    6538, 6575, 6609, 6669, 6707, 6745, 6780, 6813, 6929, 6964, 7026, 7141, 7176, 7211, 7246, 7281, 7427, 7462,
    7497, 7532, 7567, 7602, 7748, 7783, 7818, 7853, 7888, 7923, 8501, 8536, 8571, 8606, 8641, 8676, 8822, 8857,
    8890, 8925, 8960, 8994, 9029, 9062, 9097, 9131, 9164, 9202, 9236, 9270, 9335, 9370, 9458, 9844, 9904, 9972,
    10060, 10233, 10268, 10330, 10363, 10396, 10510, 10544, 10632, 10670, 10762, 10824, 10884, 10945, 11007,
    11068, 11294, 11356, 13148, 13509, 13652, 13689, 13749, 13923, 13995, 14028,
  ), shadow_ids=(
    26602, 26752, 26868, 27076, 27233, 28644, 28794, 28944, 29094, 29244, 29654, 31368, 31518, 31661, 31811,
    31961, 32371, 32521, 32671, 32821, 32971, 33121, 33271, 33514, 33764, 33914, 34129, 34279, 34824, 34974,
    35553, 36040, 36474, 36609, 36817, 37006, 37318, 37611, 37761, 38041, 38287, 38434, 38574, 38740, 38948,
    39501, 39716, 42995, 43892, 44294, 44613, 44999, 45115, 55473, 55575, 55680, 55790, 55883, 55984, 56101,
    56194, 56280, 56373, 56459, 56584, 56708, 56794, 56887, 56973, 57066, 57319, 57467, 57612, 57768, 57862,
    57990, 58088, 58737, 58853, 58980,
  )),
  'monitoring': AllowedDifferences(host_target=719, output_buffer=None, kernel_keys=(
    4143, 4176, 4211, 4246, 4281, 4316, 4351, 4386, 4421, 4456, 4491, 4526, 4561, 4841, 4876, 4911, 4975, 5010,
    5045, 5080, 5115, 5150, 5185, 5276, 5313, 5348, 5383, 5447, 5590, 5625, 5660, 5695, 5728, 5765, 5800, 5997,
    6032, 6067, 6156, 6191, 6388, 6423, 6458, 6574, 6771, 6806, 6922, 6957, 7046,
  ), shadow_ids=(
    12342, 12553, 12703, 12846, 12989, 13132, 13282, 13432, 13575, 13718, 13868, 14018, 14760, 14903, 15046,
    15254, 15404, 15554, 15704, 15854, 15997, 16147, 16420, 16570, 16720, 16870, 17078, 17488, 17638, 17788,
    17938, 18095, 20644, 25268, 25552, 25638, 25771, 25864, 25950, 26059, 26145, 26286, 26379, 26465, 26575,
    26709, 26787, 26897, 26994,
  )),
  'driving_warp': AllowedDifferences(host_target=863, output_buffer=(184, 393216), kernel_keys=(
    4483, 4517, 4552, 4587, 4621, 4656, 4691,
  ), shadow_ids=(
    5721, 5838, 5942, 6045, 6163, 6274, 6384,
  )),
  'dm_warp': AllowedDifferences(host_target=1107, output_buffer=(184, 1382400), kernel_keys=(
    4140,
  ), shadow_ids=(
    4912,
  )),
}


def model_allowlist(name: str) -> AllowedDifferences:
  if '_warp_' in name:
    return ALLOWLIST[name.split('_warp_', 1)[0] + '_warp']
  return ALLOWLIST['driving' if name == 'driving_tinygrad.pkl' else 'monitoring']


def parse_pickle(data: bytes, out_of_band: bool):
  end = len(data)
  if out_of_band:
    size, = struct.unpack_from('<Q', data)
    if not 0 < size < len(data) - 8:
      raise ValueError('Invalid out-of-band pickle length')
    end = 8 + size
  payload = data[8 if out_of_band else 0:end]
  parsed = []
  for op, arg, offset in pickletools.genops(payload):
    if offset is None:
      raise ValueError('Missing position in pickle opcode stream')
    parsed.append((op.name, arg, offset))
  if parsed[-1] != ('STOP', None, len(payload) - 1):
    raise ValueError('Unexpected trailing bytes inside pickle')

  operations = []
  boundaries = {len(payload): len(parsed)}
  for index, (_, _, offset) in enumerate(parsed):
    boundaries[offset] = index
  frames = []
  frame_end = 0
  for index, (opcode, arg, offset) in enumerate(parsed):
    if opcode == 'FRAME':
      if offset < frame_end or not arg:
        raise ValueError('Invalid pickle frame overlap or length')
      frame_end = offset + 9 + arg
      if frame_end not in boundaries:
        raise ValueError('Pickle frame ends inside an opcode')
      frames.append((len(operations), boundaries[frame_end]))
    else:
      next_offset = parsed[index + 1][2] if index + 1 < len(parsed) else len(payload)
      operations.append((opcode, arg, payload[offset:next_offset]))
  return operations, frames, memoryview(data)[end:]


def compare(official: bytes, trial: bytes, allow: AllowedDifferences) -> dict[str, int]:
  out_of_band = allow.output_buffer is None
  expected, official_frames, official_weights = parse_pickle(official, out_of_band)
  actual, trial_frames, trial_weights = parse_pickle(trial, out_of_band)
  if official_weights != trial_weights:
    raise ValueError('Out-of-band weight or buffer bytes differ')
  if official_frames != trial_frames or len(expected) != len(actual):
    raise ValueError('Pickle framing or opcode count differs')

  # _validate in tinygrad/codegen/compile.py uses the first eight bytes of
  # each call key as the base ID for CPU shadow buffers.
  replacement_ids = {}
  for index in allow.kernel_keys:
    opcode, old, _ = expected[index]
    other_opcode, new, _ = actual[index]
    if opcode != 'SHORT_BINBYTES' or other_opcode != opcode or len(old) != 32 or len(new) != 32:
      raise ValueError(f'Invalid kernel key at opcode {index}')
    replacement_ids[int.from_bytes(old[:8], 'little')] = int.from_bytes(new[:8], 'little')
  if len(replacement_ids) != len(allow.kernel_keys) or len(set(replacement_ids.values())) != len(allow.kernel_keys):
    raise ValueError('Duplicate derived kernel keys')

  key_positions, shadow_positions = set(allow.kernel_keys), set(allow.shadow_ids)
  changes: Counter[str] = Counter()
  for index, ((opcode, old, old_raw), (other_opcode, new, new_raw)) in enumerate(zip(expected, actual, strict=True)):
    if opcode != other_opcode:
      raise ValueError(f'Unexpected opcode {other_opcode} at {index}, expected {opcode}')
    if index == allow.host_target and opcode == 'SHORT_BINUNICODE' and old == 'arm64,native' and new in (old, TRIAL_HOST):
      kind = 'host_target'
    elif index in key_positions:
      kind = 'kernel_key'
    elif index in shadow_positions and opcode == 'LONG1' and old in replacement_ids and new == replacement_ids[old]:
      kind = 'shadow_id'
    elif allow.output_buffer and index == allow.output_buffer[0] and opcode == 'BINBYTES' and len(old) == len(new) == allow.output_buffer[1]:
      kind = 'warp_output_buffer'
    elif old_raw == new_raw and index not in shadow_positions:
      continue
    else:
      raise ValueError(f'Unexpected pickle byte difference at opcode {index} ({opcode})')
    if old_raw != new_raw:
      changes[kind] += 1
  return dict(changes)


def verify_models(official_dir: Path, model_dir: Path):
  files = {}
  for name, expected_hash in OFFICIAL_HASHES.items():
    official = (official_dir / name).read_bytes()
    if hashlib.sha256(official).hexdigest() != expected_hash:
      raise ValueError(f'{name}: published model hash mismatch')
    trial = (model_dir / name).read_bytes()
    try:
      changes = compare(official, trial, model_allowlist(name))
    except ValueError as exc:
      raise ValueError(f'{name}: {exc}') from exc
    files[name] = {'official_sha256': expected_hash, 'trial_sha256': hashlib.sha256(trial).hexdigest(), 'allowed_changes': changes}
  return {'commit': OFFICIAL_COMMIT, 'files': files}


if __name__ == '__main__':
  official_dir, model_dir, report = map(Path, sys.argv[1:])
  official_dir.mkdir()
  for model in OFFICIAL_HASHES:
    url = f'https://raw.githubusercontent.com/commaai/openpilot/{OFFICIAL_COMMIT}/openpilot/selfdrive/modeld/models/{model}'
    subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--retry', '5',
                    '--remove-on-error', '-o', str(official_dir / model), url], check=True)
  report.write_text(json.dumps(verify_models(official_dir, model_dir), sort_keys=True) + '\n')
