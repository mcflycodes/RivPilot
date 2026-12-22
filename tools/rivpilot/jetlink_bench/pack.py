"""An input pack: the frames one recorded stretch of driving fed the model, in the form the link carries them.

A pack is a directory holding `frames.u8` (each frame's warped camera pair, uint8, back to back), `pack.npz` (per-frame
ids, the packed floats, and what the car's own model logged for the same frames) and `pack.json` (shapes, counts and
the frames file's hash). It is the same bytes for every backend, so the local reference, a loopback server and a Mac
can be given identical inputs and their outputs compared frame for frame.

Packs are made from private recordings and are private themselves: keep them out of the repository.
"""
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

FORMAT = 1
FRAMES, ARRAYS, META = 'frames.u8', 'pack.npz', 'pack.json'
# packed floats, in the order JetLink's spec lays them out for every model pinned here
PACKED_FIELDS = {'desire': (0, 8), 'traffic_convention': (8, 10), 'action_t': (10, 12)}


class PackWriter:
  def __init__(self, directory: str | Path, warped_shape: tuple[int, ...], label: str = ''):
    self.directory = Path(directory)
    self.directory.mkdir(parents=True, exist_ok=False)
    self.warped_shape, self.label = tuple(warped_shape), label
    self.frames = open(self.directory / FRAMES, 'wb')
    self.digest = hashlib.sha256()
    self.frame_ids: list[int] = []
    self.packed: list[np.ndarray] = []
    self.logged: dict[str, list] = {}

  def add(self, frame_id: int, warped: np.ndarray, packed: np.ndarray, logged: dict | None = None) -> None:
    data = np.ascontiguousarray(warped, np.uint8)
    if data.shape != self.warped_shape:
      raise ValueError(f"frame is {data.shape}, the pack holds {self.warped_shape}")
    raw = data.tobytes()
    self.frames.write(raw)
    self.digest.update(raw)
    self.frame_ids.append(int(frame_id))
    self.packed.append(np.asarray(packed, np.float32).reshape(-1))
    for key, value in (logged or {}).items():
      self.logged.setdefault(key, []).append(value)

  def close(self, notes: dict | None = None) -> dict:
    self.frames.close()
    n = len(self.frame_ids)
    for key, values in self.logged.items():
      if len(values) != n:
        raise ValueError(f"logged field {key} has {len(values)} rows for {n} frames")
    arrays: dict[str, Any] = {'frame_id': np.array(self.frame_ids, np.int64), 'packed': np.array(self.packed, np.float32).reshape(n, -1)}
    arrays.update({f'logged_{key}': np.array(values) for key, values in self.logged.items()})
    np.savez_compressed(self.directory / ARRAYS, **arrays)
    meta = {'format': FORMAT, 'label': self.label, 'frames': n, 'warped_shape': list(self.warped_shape),
            'packed_fields': {k: list(v) for k, v in PACKED_FIELDS.items()}, 'frames_sha256': self.digest.hexdigest(),
            'logged_fields': sorted(self.logged), 'notes': notes or {}}
    (self.directory / META).write_text(json.dumps(meta, indent=2) + '\n')
    return meta


class Pack:
  """A pack opened for reading; also an input source for runner.run."""

  def __init__(self, directory: str | Path, verify: bool = False):
    self.directory = Path(directory)
    self.meta = json.loads((self.directory / META).read_text())
    if self.meta.get('format') != FORMAT:
      raise ValueError(f"{self.directory}: pack format {self.meta.get('format')}, this tool reads {FORMAT}")
    self.warped_shape = tuple(self.meta['warped_shape'])
    self.n = int(self.meta['frames'])
    self.frames = np.memmap(self.directory / FRAMES, np.uint8, 'r', shape=(self.n, *self.warped_shape))
    with np.load(self.directory / ARRAYS) as arrays:
      self.frame_id = arrays['frame_id']
      self.packed = arrays['packed']
      self.logged = {key[len('logged_'):]: arrays[key] for key in arrays.files if key.startswith('logged_')}
    if verify:
      self.verify()

  def verify(self) -> None:
    digest = hashlib.sha256()
    with open(self.directory / FRAMES, 'rb') as f:
      while chunk := f.read(1 << 20):
        digest.update(chunk)
    if digest.hexdigest() != self.meta['frames_sha256']:
      raise ValueError(f"{self.directory}: frames.u8 does not match the hash recorded in pack.json")

  def describe(self) -> dict:
    return {'source': 'pack', 'label': self.meta.get('label', ''), 'frames': self.n, 'frames_sha256': self.meta['frames_sha256'],
            'notes': self.meta.get('notes', {})}

  def __len__(self) -> int:
    return self.n

  def get(self, index: int) -> tuple[int, np.ndarray, np.ndarray]:
    return int(self.frame_id[index]), np.array(self.frames[index]), np.array(self.packed[index])
