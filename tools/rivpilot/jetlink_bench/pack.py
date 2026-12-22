"""An input pack: the frames one recorded stretch of driving fed the model, in the form the link carries them.

A pack is a directory holding `frames.u8` (each frame's warped camera pair, uint8, back to back), `pack.npz` (per-frame
ids, the packed floats, and what the car's own model logged for the same frames) and `pack.json` (shapes, counts and
the frames file's hash). It is the same bytes for every backend, so the local reference, a loopback server and a Mac
can be given identical inputs and their outputs compared frame for frame.

Packs are made from private recordings and are private themselves: the writer refuses a path inside the checkout
and makes the directory and its files readable by their owner only.

A pack's identity is one hash over everything a backend is sent: the frame ids, the packed floats and the camera
bytes. Outputs record the identity of the pack they answered, so they cannot later be compared with another's.
"""
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from tools.rivpilot.jetlink_bench import private

FORMAT = 1
FRAMES, ARRAYS, META = 'frames.u8', 'pack.npz', 'pack.json'
# packed floats, in the order JetLink's spec lays them out for every model pinned here
PACKED_FIELDS = {'desire': (0, 8), 'traffic_convention': (8, 10), 'action_t': (10, 12)}


PLAN_HORIZON_S = 10.0   # the last instant of a plan: an action time is a time on the plan, above 0 and no later than this


def off_the_plan(value: float | None) -> bool:
  """Is this not a time a plan can be read at, as the float32 a pack stores? 1e-50 is above zero as given and zero
  once stored; a time past the plan's end would be read as its last instant."""
  if value is None:
    return False
  with np.errstate(over='ignore'):
    stored = np.float32(value)
  return not bool(np.isfinite(stored) and 0 < stored <= np.float32(PLAN_HORIZON_S))


def action_time_problems(packed) -> list[str]:
  """Which of the two action times (lateral, longitudinal) in rows of packed inputs are not times on the plan. The one
  rule for a pack being written, a pack being opened and a pack being compared with."""
  start, stop = PACKED_FIELDS['action_t']
  values = np.atleast_2d(np.asarray(packed))
  problems = []
  for name, column in zip(('lateral', 'longitudinal'), range(start, stop), strict=True):
    times = values[:, column]
    with np.errstate(invalid='ignore'):
      bad = ~(np.isfinite(times) & (times > 0) & (times <= np.float32(PLAN_HORIZON_S)))
    if bad.any():
      first = int(np.flatnonzero(bad)[0])
      problems.append(f"the pack's {name} action times are not all on the plan (above 0, at most {PLAN_HORIZON_S:g} s): {int(bad.sum())} of "
                      + f"{len(times)}, the first {float(times[first]):g} s at row {first}")
  return problems


MAX_GAP_FRAMES = 20   # a second at 20 Hz: a longer hole in a pack is not one stretch of driving
MAX_CLOCK_MISMATCH_S = 0.5   # ten frames: far more than a late model run, far less than a splice between drives


def continuity(frame_id: np.ndarray, mono_time_ns: np.ndarray | None = None, period_s: float = 0.05) -> dict:
  """Is this one unbroken stretch of one drive, and how many camera frames did the car's model not run on?

  Frame ids count camera frames, so consecutive model runs differ by one; a step of k means k - 1 frames with no
  model run. A step that is not positive, or a clock that does not advance with the ids, is not one drive in order.
  """
  ids = np.asarray(frame_id, np.int64)
  steps = np.diff(ids)
  result: dict = {
    'frames': len(ids),
    'in_order': bool((steps > 0).all()),
    'frames_without_a_model_run': int(np.clip(steps - 1, 0, None).sum()),
    'gaps': int((steps > 1).sum()),
    'largest_gap_frames': int(max(int(steps.max()) - 1, 0)) if len(steps) else 0,
    'clock_checked': mono_time_ns is not None,
  }
  problems = []
  if not result['in_order']:
    problems.append('frame ids do not increase: not one drive in order')
  if mono_time_ns is not None:
    t, dt = (np.asarray(mono_time_ns, np.int64) - int(mono_time_ns[0])) / 1e9, np.diff(np.asarray(mono_time_ns, np.int64))
    result['clock_advances'] = bool((dt > 0).all())
    # the camera counts frames at a fixed rate, so elapsed time and elapsed frame count must tell the same story
    # over the whole pack; a model run published a little late or early is far inside the allowance
    mismatch = float(np.abs(t - (ids - ids[0]) * period_s).max()) if len(ids) else 0.0
    result['largest_clock_mismatch_s'] = mismatch
    if not result['clock_advances']:
      problems.append('the log clock does not advance: not one drive in order')
    elif mismatch > MAX_CLOCK_MISMATCH_S:
      problems.append(f"frame ids and the log clock disagree by {mismatch:.2f} s: frames from different stretches or drives")
  if result['largest_gap_frames'] > MAX_GAP_FRAMES:
    problems.append(f"a gap of {result['largest_gap_frames']} frames: more than {MAX_GAP_FRAMES}, not one continuous stretch")
  result['problems'] = problems
  result['continuous'] = not problems
  return result


def identity_sha256(frame_id: np.ndarray, packed: np.ndarray, warped_shape: tuple[int, ...], frames_sha256: str) -> str:
  digest = hashlib.sha256()
  digest.update(json.dumps({'warped_shape': list(warped_shape), 'frames': len(frame_id), 'packed_shape': list(np.shape(packed)),
                            'frames_sha256': frames_sha256}, sort_keys=True).encode())
  digest.update(np.ascontiguousarray(frame_id, '<i8').tobytes())
  digest.update(np.ascontiguousarray(packed, '<f4').tobytes())
  return digest.hexdigest()


def packed_problems(frame_id, packed, n: int) -> list[str]:
  """What stops a pack's ids and packed floats from being used as a model's inputs: anything but one int64 id and one
  row of finite float32, as wide as the packed fields, for each frame. Checked before anything reads them: a NaN
  would enter a model's history, and floats of another width would be read as other fields."""
  problems = []
  ids, values, width = np.asarray(frame_id), np.asarray(packed), max(stop for _start, stop in PACKED_FIELDS.values())
  if ids.dtype != np.int64 or ids.shape != (n,):
    problems.append(f"the pack's frame ids are {ids.dtype} {ids.shape}, not int64 ({n},)")
  if values.dtype != np.float32 or values.shape != (n, width):
    problems.append(f"the pack's packed inputs are {values.dtype} {values.shape}, not float32 ({n}, {width})")
  elif not np.isfinite(values).all():
    problems.append("the pack's packed inputs carry a NaN or an inf")
  else:
    # a model takes the action times as inputs, and a comparison reads the plan at them: held to the plan before either
    problems += action_time_problems(values)
  return problems


def logged_sha256(logged: dict[str, Any]) -> str:
  """The identity of what the car's own model logged for a pack's frames: every logged field by name, type, shape
  and bytes. It is apart from the pack's identity, which is what a backend is sent: two packs can hold the same
  frames and inputs and different logs, and a comparison with a log has to say which log it was."""
  digest = hashlib.sha256()
  for key in sorted(logged):
    values = np.ascontiguousarray(np.asarray(logged[key]))
    digest.update(json.dumps({'field': key, 'dtype': values.dtype.str, 'shape': list(values.shape)}, sort_keys=True).encode())
    digest.update(values.tobytes())
  return digest.hexdigest()


class PackWriter:
  def __init__(self, directory: str | Path, warped_shape: tuple[int, ...], label: str = ''):
    self.directory = private.make_dir(directory)
    self.warped_shape, self.label = tuple(warped_shape), label
    self.frames = private.create(self.directory / FRAMES)
    self.digest = hashlib.sha256()
    self.frame_ids: list[int] = []
    self.packed: list[np.ndarray] = []
    self.logged: dict[str, list] = {}

  def add(self, frame_id: int, warped: np.ndarray, packed: np.ndarray, logged: dict | None = None) -> None:
    data = np.ascontiguousarray(warped, np.uint8)
    if data.shape != self.warped_shape:
      raise ValueError(f"frame is {data.shape}, the pack holds {self.warped_shape}")
    values = np.asarray(packed, np.float32).reshape(-1)
    if not np.isfinite(values).all():
      raise ValueError(f"frame {frame_id}: the packed inputs carry a NaN or an inf")
    if values.shape == (max(stop for _start, stop in PACKED_FIELDS.values()),) and action_time_problems(values):
      raise ValueError(f"frame {frame_id}: {action_time_problems(values)[0]}")
    raw = data.tobytes()
    self.frames.write(raw)
    self.digest.update(raw)
    self.frame_ids.append(int(frame_id))
    self.packed.append(values)
    for key, value in (logged or {}).items():
      self.logged.setdefault(key, []).append(value)

  def close(self, notes: dict | None = None) -> dict:
    self.frames.close()
    n = len(self.frame_ids)
    if not n:
      raise ValueError('a pack needs at least one frame')
    for key, values in self.logged.items():
      if len(values) != n:
        raise ValueError(f"logged field {key} has {len(values)} rows for {n} frames")
    frame_id, packed = np.array(self.frame_ids, np.int64), np.array(self.packed, np.float32).reshape(n, -1)
    arrays: dict[str, Any] = {'frame_id': frame_id, 'packed': packed}
    arrays.update({f'logged_{key}': np.array(values) for key, values in self.logged.items()})
    _path, arrays_sha256 = private.write_npz(self.directory / ARRAYS, **arrays)
    # how many logged values are absent (NaN), field by field: a comparison can only use the rest
    absent = {key: int(np.isnan(np.asarray(values, np.float64)).sum()) for key, values in self.logged.items()
              if np.asarray(values).dtype.kind == 'f'}
    meta = {'format': FORMAT, 'label': self.label, 'frames': n, 'warped_shape': list(self.warped_shape),
            'packed_fields': {k: list(v) for k, v in PACKED_FIELDS.items()}, 'frames_sha256': self.digest.hexdigest(),
            'arrays_sha256': arrays_sha256, 'identity_sha256': identity_sha256(frame_id, packed, self.warped_shape, self.digest.hexdigest()),
            'logged_sha256': logged_sha256({key: arrays[f'logged_{key}'] for key in self.logged}),
            'logged_fields': sorted(self.logged), 'logged_values_absent': {k: v for k, v in sorted(absent.items()) if v},
            'notes': notes or {}}
    private.write_json(self.directory / META, meta)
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
    if self.n <= 0:
      raise ValueError(f"{self.directory}: the pack holds no frames")
    expected = self.n * int(np.prod(self.warped_shape))
    actual = (self.directory / FRAMES).stat().st_size
    if actual != expected:
      raise ValueError(f"{self.directory}: frames.u8 is {actual} bytes, {self.n} frames need {expected}: truncated or not this pack's")
    self.frames = np.memmap(self.directory / FRAMES, np.uint8, 'r', shape=(self.n, *self.warped_shape))
    with np.load(self.directory / ARRAYS) as arrays:
      self.frame_id = arrays['frame_id']
      self.packed = arrays['packed']
      self.logged = {key[len('logged_'):]: arrays[key] for key in arrays.files if key.startswith('logged_')}
    # each array is rows, and the ids one whole number a row, before anything is counted or read by row
    shapes = {'frame_id': self.frame_id, 'packed': self.packed, **{f"logged_{key}": value for key, value in self.logged.items()}}
    flat = [name for name, array in shapes.items() if np.ndim(array) < 1]
    if flat or self.frame_id.ndim != 1 or self.frame_id.dtype.kind not in 'iu':
      raise ValueError(f"{self.directory}: pack.npz does not hold rows: " + (f"{', '.join(flat)} have no rows at all" if flat else
                       f"frame ids are {self.frame_id.dtype} with {self.frame_id.ndim} dimensions, not one whole number for each frame"))
    rows = {'frame_id': len(self.frame_id), 'packed': len(self.packed), **{key: len(value) for key, value in self.logged.items()}}
    if set(rows.values()) != {self.n}:
      raise ValueError(f"{self.directory}: pack.npz rows {rows} do not all number {self.n}")
    if len(set(self.frame_id.tolist())) != self.n:
      raise ValueError(f"{self.directory}: frame ids repeat")
    unusable = packed_problems(self.frame_id, self.packed, self.n)
    if unusable:
      raise ValueError(f"{self.directory}: {'; '.join(unusable)}")
    self.identity_sha256 = identity_sha256(self.frame_id, self.packed, self.warped_shape, self.meta['frames_sha256'])
    if 'identity_sha256' not in self.meta or 'arrays_sha256' not in self.meta:
      raise ValueError(f"{self.directory}: the pack does not record its identity; it was made by an earlier revision and must be made again")
    if self.meta['identity_sha256'] != self.identity_sha256:
      raise ValueError(f"{self.directory}: frame ids or packed inputs do not match the identity recorded in pack.json")
    # what was logged has an identity of its own. A pack made before that was recorded has it worked out here, from
    # arrays that pack.json's arrays hash still covers, and says that it was not recorded when the pack was built
    self.logged_sha256 = logged_sha256(self.logged)
    self.logged_recorded = 'logged_sha256' in self.meta
    if self.logged_recorded and self.meta['logged_sha256'] != self.logged_sha256:
      raise ValueError(f"{self.directory}: the logged values do not match the identity recorded for them in pack.json")
    if verify:
      self.verify()

  def verify(self) -> None:
    """Hash the files and hold them to pack.json. The identity then covers every byte a backend is sent."""
    for name, key in ((FRAMES, 'frames_sha256'), (ARRAYS, 'arrays_sha256')):
      digest = hashlib.sha256()
      with open(self.directory / name, 'rb') as f:
        while chunk := f.read(1 << 20):
          digest.update(chunk)
      if digest.hexdigest() != self.meta[key]:
        raise ValueError(f"{self.directory}: {name} does not match the hash recorded in pack.json")

  def continuity(self) -> dict:
    return continuity(self.frame_id, self.logged.get('mono_time'))

  def identity(self) -> dict:
    return {'kind': 'pack', 'sha256': self.identity_sha256, 'frames': self.n, 'frames_sha256': self.meta['frames_sha256']}

  def logged_identity(self) -> dict:
    """Which log this pack holds: bound into a run's record when the run is made, and held to the pack again when
    the run is compared with the log."""
    return {'sha256': self.logged_sha256, 'arrays_sha256': self.meta['arrays_sha256'], 'fields': sorted(self.logged),
            'recorded_at_build': self.logged_recorded}

  def describe(self) -> dict:
    return {'source': 'pack', 'label': self.meta.get('label', ''), **self.identity(), 'logged': self.logged_identity(),
            'continuity': self.continuity(),
            'logged_values_absent': self.meta.get('logged_values_absent'), 'notes': self.meta.get('notes', {})}

  def __len__(self) -> int:
    return self.n

  def get(self, index: int) -> tuple[int, np.ndarray, np.ndarray]:
    return int(self.frame_id[index]), np.array(self.frames[index]), np.array(self.packed[index])
