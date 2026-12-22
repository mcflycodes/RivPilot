"""The paced frame loop and the state checks, over any backend and any input source.

The loop sends one frame per 50 ms slot, as modeld does, and waits for its reply up to the hold time. It never sends
two frames at once, so a reply that outlasts its slot costs the slots it covers: those are recorded as skipped and
counted as missed deadlines, where a comma would have sent the next frame anyway. Run unpaced (rate 0) when the
question is what the model outputs for every frame, paced when it is whether the host keeps up.
"""
import hashlib
import json
import math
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

  def identity(self, n: int | None = None) -> dict:
    """The identity of the first `n` frames (all of them by default): one hash over every frame id, packed float and
    camera byte, as a pack's is. The recipe is recorded beside it but is not the identity: a different numpy that
    drew different numbers from the same seed would be a different input, and the hash would say so.
    `kind` marks these as made-up frames, which no recording stands behind."""
    n = self.n if n is None else n
    recipe = {'warped_shape': list(self.layout.warped_shape), 'packed_nelem': self.layout.packed_nelem,
              'frames': self.n, 'seed': self.seed, 'first_frame_id': self.first_frame_id}
    digest = hashlib.sha256(json.dumps({'kind': 'synthetic', 'warped_shape': recipe['warped_shape'], 'packed_nelem': recipe['packed_nelem'],
                                        'frames': n}, sort_keys=True).encode())
    for index in range(n):
      frame_id, warped, packed = self.get(index)
      digest.update(np.int64(frame_id).tobytes() + np.ascontiguousarray(packed, np.float32).tobytes() + np.ascontiguousarray(warped, np.uint8).tobytes())
    return {'kind': 'synthetic', 'recorded': False, 'recipe': recipe, 'numpy': np.__version__, 'sha256': digest.hexdigest()}

  def get(self, index: int) -> tuple[int, np.ndarray, np.ndarray]:
    rng = np.random.default_rng([self.seed, index])
    warped = rng.integers(0, 256, self.layout.warped_shape, dtype=np.uint8)
    packed = np.zeros(self.layout.packed_nelem, np.float32)
    packed[8 if self.layout.packed_nelem >= 12 else 0] = 1.0   # left-hand-drive traffic convention, no desire
    packed[-2:] = (0.3, 0.6)                                   # plausible action times
    return self.first_frame_id + index, warped, packed


def input_identity(source, n: int) -> dict:
  """The identity of exactly the frames a run sends. For a pack: its own when all of it is sent, else one derived
  from it and the count. For synthetic frames: the hash of the `n` frames themselves."""
  if not 0 < n <= len(source):
    raise ValueError(f"{n} frames of a source that has {len(source)}")
  if isinstance(source, SyntheticSource):
    whole, sent = source.identity(), source.identity(n)
    return {**sent, 'source_sha256': whole['sha256'], 'source_frames': len(source), 'frames_sent': n}
  whole = source.identity()
  sha256 = whole['sha256'] if n == len(source) else hashlib.sha256(f"{whole['sha256']}:first {n}".encode()).hexdigest()
  return {**whole, 'kind': 'pack', 'recorded': True, 'source_sha256': whole['sha256'], 'source_frames': len(source), 'frames_sent': n,
          'sha256': sha256}


def run(backend: Backend, source, thresholds: timing.Thresholds, n: int | None = None, hold_s: float = 1.0,
        clock: Callable[[], float] = time.perf_counter, sleep: Callable[[float], None] = time.sleep,
        keep_outputs: bool = False, reset_first: bool = True) -> tuple[list[timing.Frame], np.ndarray | None]:
  """Send `n` frames of `source` and score each. Returns the per-frame records and, if kept, the outputs
  (NaN rows where a frame produced none). Stops at the first backend failure, which is recorded on its frame;
  the records then number fewer than the frames asked for, and verdict() rejects the run."""
  n = len(source) if n is None else n
  if n > len(source):
    raise ValueError(f"asked for {n} frames, the source has {len(source)}")
  if not (math.isfinite(thresholds.rate_hz) and thresholds.rate_hz >= 0):
    raise ValueError(f"a rate of {thresholds.rate_hz} Hz is neither a pace nor none")
  if not (math.isfinite(hold_s) and hold_s > 0):
    raise ValueError(f"a wait of {hold_s} s for a reply is not a wait")
  period = thresholds.period_s
  reset_due = reset_first   # stays due until a frame is answered: a rejected frame has not reset anything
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
      reply = backend.infer(frame_id, warped, packed, reset=reset_due, hold_s=hold_s)
    except BackendError as e:
      status = timing.STALE if e.stale_frame_id is not None else timing.ERROR
      frames.append(timing.Frame(index, frame_id, status, slot, sent - start, note=f"the run ended here: {e}"))
      break
    done = clock()
    answered = reply.output is not None or reply.not_finite
    latency_ms = (done - sent) * 1e3 if answered else None
    # the deadline runs from the slot: a late send eats into it
    slot_latency_ms = (done - start - slot) * 1e3 if answered and period else None
    waited_ms = None if answered else (done - sent) * 1e3
    repeated = (reply.output is not None and previous is not None and previous[0] != digest
                and np.array_equal(previous[1], reply.output))
    status, note = timing.classify(latency_ms, slot_latency_ms, reply.frame_id, frame_id, reply.not_finite, repeated, thresholds)
    if status == timing.MISSING:
      note = f"no reply in the {waited_ms:.0f} ms the bench waited"
    frames.append(timing.Frame(index, frame_id, status, slot, sent - start, latency_ms, reply.server_ms, note, slot_latency_ms, waited_ms))
    if reply.output is not None:
      reset_due = False
      previous = (digest, reply.output)
      if outputs is not None:
        outputs[index] = reply.output
  return frames, outputs


def verdict(frames: list[timing.Frame], requested: int, thresholds: timing.Thresholds, state: dict | None = None,
            require_hold: bool = False) -> dict:
  """Is this run evidence of anything? It fails closed. A run that is empty or cut short, or in which any frame went
  without a valid answer (a link failure, a stale reply, no reply, an output that is not finite), is rejected whatever
  its other numbers say: with few or no frames "no handover" is true of nothing, and one frame with no answer is a
  hole in the outputs that JetLink's handover rules, which tolerate a few, were never meant to excuse in a test.

  Late replies and the slots a late reply covers are not rejected here: they are what a cadence run measures, and
  --require-hold judges them by the handover rules."""
  problems: list[str] = []
  counts = {status: sum(f.status == status for f in frames) for status in timing.STATUSES}
  if requested <= 0 or not frames:
    problems.append('empty run: no frame was sent')
  elif len(frames) < requested:
    problems.append(f"truncated run: ended after {len(frames)} of {requested} frames ({frames[-1].status}: {frames[-1].note})")
  if counts[timing.ERROR]:
    problems.append(f"{counts[timing.ERROR]} link failure")
  if counts[timing.STALE]:
    problems.append(f"{counts[timing.STALE]} stale replies: an answer for another frame, or an old output for a new input")
  if counts[timing.MISSING]:
    problems.append(f"{counts[timing.MISSING]} frames got no reply in the time the bench waited")
  if counts[timing.NOT_FINITE]:
    problems.append(f"{counts[timing.NOT_FINITE]} frames got an output that is not finite")
  if frames and not counts[timing.OK]:
    problems.append('no frame was answered in time')
  if state is not None and not state['passed']:
    problems.append('state check failed: ' + '; '.join(state.get('problems', [])))
  if not (math.isfinite(thresholds.rate_hz) and thresholds.rate_hz >= 0):
    problems.append(f"a rate of {thresholds.rate_hz} Hz is neither a pace nor none")
  elif require_hold:
    if thresholds.rate_hz <= 0:
      problems.append('--require-hold needs a paced run: an unpaced run tests no deadline')
    elif timing.handovers(frames, thresholds):
      problems.append('a comma would have handed back to the small model')
  return {'passed': not problems, 'problems': problems, 'frames_requested': requested, 'frames_recorded': len(frames)}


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


def state_check(backend: Backend, source, n: int = 24, tolerance: float = 0.0, margin: float = 3.0) -> dict:
  """Does the backend keep the model's history between frames, and does a reset clear it?

  Four passes over the same `n` frames:
    A  reset, then the frames
    B  reset, then the frames again: must reproduce A within `tolerance` (0 for a CPU, looser for a GPU or NPU)
    C  the frames again with no reset: its first output must differ from A's, since history was kept
    D  reset, then only the last frame: must differ from A's last output, since A had history behind it

  "Differ" means by more than the backend's own run-to-run noise could explain: more than `margin` times the larger
  of `tolerance` and the difference actually seen between A and B. Without that, a backend that keeps no history
  but answers with a little noise would pass C and D on the noise alone.
  Unpaced, and run before or after a timed run, never during one.
  """
  n = min(n, len(source))
  if n < 2:
    raise ValueError('the state check needs at least two frames')
  if tolerance < 0 or margin < 1:
    raise ValueError('tolerance must not be negative and margin must be at least 1')
  indices = list(range(n))
  a = _pass(backend, source, indices, reset=True)
  b = _pass(backend, source, indices, reset=True)
  c = _pass(backend, source, indices, reset=False)
  d = _pass(backend, source, indices[-1:], reset=True)
  noise = float(np.abs(a - b).max())
  floor = margin * max(tolerance, noise)
  carry, history = float(np.abs(a[0] - c[0]).max()), float(np.abs(a[-1] - d[0]).max())
  result: dict = {
    'frames': n,
    'tolerance': tolerance,
    'margin': margin,
    'reset_max_abs_error': noise,
    'effect_must_exceed': floor,
    'reset_reproduces': noise <= tolerance,
    'state_kept_without_reset': carry > floor,
    'history_feeds_output': history > floor,
    'carry_max_abs_difference': carry,
    'history_max_abs_difference': history,
  }
  problems = []
  if not result['reset_reproduces']:
    problems.append(f"two runs after a reset differ by {noise:.3g}, more than the tolerance {tolerance:.3g}")
  if not result['state_kept_without_reset']:
    problems.append(f"running on without a reset changed the output by {carry:.3g}, not more than {floor:.3g}: no sign that state is kept")
  if not result['history_feeds_output']:
    problems.append(f"history changed the last output by {history:.3g}, not more than {floor:.3g}: no sign that it feeds the output")
  result['problems'] = problems
  result['passed'] = not problems
  return result


def report(backend: Backend, frames: list[timing.Frame], thresholds: timing.Thresholds, warmup: int = 10, state: dict | None = None,
           inputs: dict | None = None, requested: int | None = None, require_hold: bool = False, model: dict | None = None,
           runner: dict | None = None, verification: str | None = None) -> dict:
  """Everything a run is judged on, as one JSON-ready object."""
  layout = backend.layout
  return {
    'tool': 'rivpilot-jetlink-bench',
    'runner': runner or {},
    'backend': backend.info,
    'model': {'name': layout.name, 'files': (model or {}), 'verification': verification, 'warped_shape': list(layout.warped_shape),
              'output_nelem': layout.output_nelem},
    'inputs': inputs or {},
    'paced': thresholds.rate_hz > 0,
    'verdict': verdict(frames, len(frames) if requested is None else requested, thresholds, state, require_hold),
    'summary': timing.summarize(frames, thresholds, warmup),
    'state_check': state,
    'frames': [asdict(f) for f in frames],
  }
