"""The paced frame loop and the state checks, over any backend and any input source.

The loop sends one frame per 50 ms slot, as modeld does, and waits for its reply up to the hold time. It never sends
two frames at once, so a reply that outlasts its slot costs the slots it covers: those are recorded as skipped and
counted as missed deadlines, where a comma would have sent the next frame anyway. Run unpaced (rate 0) when the
question is what the model outputs for every frame, paced when it is whether the host keeps up.
"""
import time
import zlib
from collections.abc import Callable
from dataclasses import asdict

import numpy as np

from tools.rivpilot.jetlink_bench import timing
from tools.rivpilot.jetlink_bench.backends import Backend, BackendError, Layout


class SyntheticSource:
  """Deterministic random frames for a layout: every run with the same seed sends the same bytes."""

  def __init__(self, layout: Layout, n: int, seed: int = 0, first_frame_id: int = 1000):
    self.layout, self.n, self.seed, self.first_frame_id = layout, n, seed, first_frame_id

  def __len__(self) -> int:
    return self.n

  def get(self, index: int) -> tuple[int, np.ndarray, np.ndarray]:
    rng = np.random.default_rng([self.seed, index])
    warped = rng.integers(0, 256, self.layout.warped_shape, dtype=np.uint8)
    packed = np.zeros(self.layout.packed_nelem, np.float32)
    packed[8 if self.layout.packed_nelem >= 12 else 0] = 1.0   # left-hand-drive traffic convention, no desire
    packed[-2:] = (0.3, 0.6)                                   # plausible action times
    return self.first_frame_id + index, warped, packed


def run(backend: Backend, source, thresholds: timing.Thresholds, n: int | None = None, hold_s: float = 1.0,
        clock: Callable[[], float] = time.perf_counter, sleep: Callable[[float], None] = time.sleep,
        keep_outputs: bool = False, reset_first: bool = True) -> tuple[list[timing.Frame], np.ndarray | None]:
  """Send `n` frames of `source` and score each. Returns the per-frame records and, if kept, the outputs
  (NaN rows where a frame produced none). Stops at the first backend failure, which is recorded as an error."""
  n = len(source) if n is None else min(n, len(source))
  period = thresholds.period_s
  frames: list[timing.Frame] = []
  outputs = np.full((n, backend.layout.output_nelem), np.nan, np.float32) if keep_outputs else None
  previous: tuple[int, np.ndarray] | None = None   # the last input's digest and the output it got
  start = clock()
  for index in range(n):
    frame_id, warped, packed = source.get(index)
    slot = index * period
    if period:
      now = clock() - start
      if now < slot:
        sleep(slot - now)
      elif now >= slot + period:
        frames.append(timing.Frame(index, frame_id, timing.SKIPPED, slot, note='the loop was still waiting when the slot passed'))
        continue
    digest = zlib.crc32(np.ascontiguousarray(packed).tobytes(), zlib.crc32(np.ascontiguousarray(warped).tobytes()))
    sent = clock()
    try:
      reply = backend.infer(frame_id, warped, packed, reset=reset_first and index == 0, hold_s=hold_s)
    except BackendError as e:
      status = timing.STALE if e.stale_frame_id is not None else timing.ERROR
      frames.append(timing.Frame(index, frame_id, status, slot, sent - start, note=str(e)))
      break
    latency_ms = None if reply.output is None and not reply.not_finite else (clock() - sent) * 1e3
    repeated = (reply.output is not None and previous is not None and previous[0] != digest
                and np.array_equal(previous[1], reply.output))
    status, note = timing.classify(latency_ms, reply.frame_id, frame_id, reply.not_finite, repeated, thresholds)
    frames.append(timing.Frame(index, frame_id, status, slot, sent - start, latency_ms, reply.server_ms, note))
    if reply.output is not None:
      previous = (digest, reply.output)
      if outputs is not None:
        outputs[index] = reply.output
  return frames, outputs


def _pass(backend: Backend, source, indices: list[int], reset: bool) -> np.ndarray:
  out = []
  for position, index in enumerate(indices):
    frame_id, warped, packed = source.get(index)
    reply = backend.infer(frame_id, warped, packed, reset=reset and position == 0, hold_s=30.0)
    if reply.output is None:
      raise BackendError(f"no output for frame {frame_id} during the state check ({'not finite' if reply.not_finite else 'no reply'})")
    if reply.frame_id != frame_id:
      raise BackendError(f"reply for frame {reply.frame_id} to frame {frame_id} during the state check", stale_frame_id=reply.frame_id)
    out.append(reply.output)
  return np.array(out)


def state_check(backend: Backend, source, n: int = 24, tolerance: float = 0.0) -> dict:
  """Does the backend keep the model's history between frames, and does a reset clear it?

  Four passes over the same `n` frames:
    A  reset, then the frames
    B  reset, then the frames again: must reproduce A (within `tolerance`; 0 for a CPU, looser for a GPU or NPU)
    C  the frames again with no reset: its first output must differ from A's, since history was kept
    D  reset, then only the last frame: must differ from A's last output, since A had history behind it
  Unpaced, and run before or after a timed run, never during one.
  """
  n = min(n, len(source))
  if n < 2:
    raise ValueError('the state check needs at least two frames')
  indices = list(range(n))
  a = _pass(backend, source, indices, reset=True)
  b = _pass(backend, source, indices, reset=True)
  c = _pass(backend, source, indices, reset=False)
  d = _pass(backend, source, indices[-1:], reset=True)
  reset_error = float(np.abs(a - b).max())
  result = {
    'frames': n,
    'tolerance': tolerance,
    'reset_max_abs_error': reset_error,
    'reset_reproduces': reset_error <= tolerance,
    'state_kept_without_reset': not np.array_equal(a[0], c[0]),
    'history_feeds_output': not np.array_equal(a[-1], d[0]),
    'carry_max_abs_difference': float(np.abs(a[0] - c[0]).max()),
    'history_max_abs_difference': float(np.abs(a[-1] - d[0]).max()),
  }
  result['passed'] = bool(result['reset_reproduces'] and result['state_kept_without_reset'] and result['history_feeds_output'])
  return result


def report(backend: Backend, frames: list[timing.Frame], thresholds: timing.Thresholds, warmup: int = 10, state: dict | None = None,
           inputs: dict | None = None) -> dict:
  """Everything a run is judged on, as one JSON-ready object."""
  return {
    'tool': 'rivpilot-jetlink-bench',
    'backend': backend.info,
    'model': {'name': backend.layout.name, 'warped_shape': list(backend.layout.warped_shape), 'output_nelem': backend.layout.output_nelem},
    'inputs': inputs or {},
    'paced': thresholds.rate_hz > 0,
    'summary': timing.summarize(frames, thresholds, warmup),
    'state_check': state,
    'frames': [asdict(f) for f in frames],
  }
