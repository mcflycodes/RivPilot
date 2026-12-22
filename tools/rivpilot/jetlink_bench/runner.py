"""The paced frame loop and the state checks, over any backend and any input source.

The loop sends one frame per 50 ms slot, as modeld does, and waits for its reply up to the hold time. It never sends
two frames at once, so a reply that outlasts its slot costs the slots it covers: those are recorded as skipped and
counted as missed deadlines, where a comma would have sent the next frame anyway. Run unpaced (rate 0) when the
question is what the model outputs for every frame, paced when it is whether the host keeps up.

Nothing a backend returns is taken on trust. Every reply, in a timed run and in the state checks alike, saved or not,
is held to the layout before it counts as an answer: the model's width, all finite whether or not the backend flagged
it, and naming the frame that was sent. Only such a reply moves anything on: the reset that was due, the output the
next one is compared with, the outputs kept.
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
from tools.rivpilot.jetlink_bench.backends import BEFORE_SEND, IN_RECEIVE, Backend, BackendError, Layout, Reply


class SyntheticSource:
  """Deterministic random frames for a layout: every run with the same seed sends the same bytes."""

  def __init__(self, layout: Layout, n: int, seed: int = 0, first_frame_id: int = 1000):
    self.layout, self.n, self.seed, self.first_frame_id = layout, n, seed, first_frame_id
    self.warped_shape = tuple(layout.warped_shape)

  def __len__(self) -> int:
    return self.n

  def identity(self) -> dict:
    """What these frames are. `kind` marks them as made-up frames, which no recording stands behind. The recipe is
    recorded but is not the identity: a different numpy that drew different numbers from the same seed would be a
    different input, and the hash over the frames themselves (input_identity) would say so."""
    recipe = {'warped_shape': list(self.layout.warped_shape), 'packed_nelem': self.layout.packed_nelem,
              'frames': self.n, 'seed': self.seed, 'first_frame_id': self.first_frame_id}
    return {'kind': 'synthetic', 'recorded': False, 'recipe': recipe, 'numpy': np.__version__}

  def get(self, index: int) -> tuple[int, np.ndarray, np.ndarray]:
    rng = np.random.default_rng([self.seed, index])
    warped = rng.integers(0, 256, self.layout.warped_shape, dtype=np.uint8)
    packed = np.zeros(self.layout.packed_nelem, np.float32)
    packed[8 if self.layout.packed_nelem >= 12 else 0] = 1.0   # left-hand-drive traffic convention, no desire
    packed[-2:] = (0.3, 0.6)                                   # plausible action times
    return self.first_frame_id + index, warped, packed


def frame_digests(source, n: int) -> list[bytes]:
  """One hash for each of the first `n` frames of a source: its id, its packed floats and its camera bytes."""
  if not 0 < n <= len(source):
    raise ValueError(f"{n} frames of a source that has {len(source)}")
  digests = []
  for index in range(n):
    frame_id, warped, packed = source.get(index)
    digest = hashlib.sha256(np.int64(frame_id).tobytes())
    digest.update(np.ascontiguousarray(packed, '<f4').tobytes())
    digest.update(np.ascontiguousarray(warped, np.uint8).tobytes())
    digests.append(digest.digest())
  return digests


def set_identity(kind: str, warped_shape, digests: list[bytes], indices) -> str | None:
  """The identity of some frames of a source, in order: one hash over each one's own. None for no frames."""
  indices = list(indices)
  if not indices:
    return None
  digest = hashlib.sha256(json.dumps({'kind': kind, 'warped_shape': list(warped_shape), 'frames': len(indices)}, sort_keys=True).encode())
  for index in indices:
    digest.update(digests[index])
  return digest.hexdigest()


def input_identity(source, n: int, digests: list[bytes] | None = None) -> dict:
  """What a run is asked to send: the source (a pack by its own identity, synthetic frames by the hash of all of
  them) and the identity of the first `n` frames of it. What was then sent and answered is another matter, and is
  added by coverage_identity once the run is over."""
  if not 0 < n <= len(source):
    raise ValueError(f"{n} frames of a source that has {len(source)}")
  whole = source.identity()
  kind = 'synthetic' if isinstance(source, SyntheticSource) else 'pack'
  digests = frame_digests(source, n) if digests is None else digests
  if kind == 'synthetic':
    every = digests if n == len(source) else frame_digests(source, len(source))
    source_sha256 = set_identity(kind, source.warped_shape, every, range(len(source)))
  else:
    source_sha256 = whole['sha256']
  return {**whole, 'kind': kind, 'recorded': kind == 'pack', 'source_sha256': source_sha256, 'source_frames': len(source),
          'frames_requested': n, 'sha256': set_identity(kind, source.warped_shape, digests, range(n))}


def coverage_identity(inputs: dict, warped_shape, digests: list[bytes], frames: list[timing.Frame]) -> dict:
  """Which of the frames asked for were sent, which were answered, and the identity of each set.

  They differ whenever a run is not whole. A paced run on a slow host skips the slots a late reply covers, a link
  that fails ends the run early, and a frame can be sent and get no valid answer. `sha256` stays the identity of
  what was asked for; a comparison is only made when all of them are the same frames.

  Trying to send a frame is not sending it. `attempted` is every frame the bench handed to the backend; `sent` only
  those the backend took whole. An attempt that failed before anything was written is counted as not sent, one that
  failed while writing as unknown: part of it may be on the wire. A frame that went out and whose answer could not
  be read is sent, and counted as a receive failure. The counts add up: attempted is sent, unknown and not sent
  together, and asked for is attempted, skipped and not reached together."""
  kind, n = inputs['kind'], inputs['frames_requested']
  attempted = [f.index for f in frames if f.submission is not None]
  sent = [f.index for f in frames if f.submission == timing.CONFIRMED]
  skipped = [f.index for f in frames if f.status == timing.SKIPPED]
  answered = [f.index for f in frames if f.status in timing.ANSWERED and f.submission == timing.CONFIRMED]
  return {'frames_attempted': len(attempted), 'attempted_sha256': set_identity(kind, warped_shape, digests, attempted),
          'frames_sent': len(sent), 'sent_sha256': set_identity(kind, warped_shape, digests, sent),
          'frames_send_unknown': sum(f.submission == timing.UNKNOWN for f in frames),
          'frames_not_sent': sum(f.submission == timing.NOT_SENT for f in frames),
          'frames_receive_failed': sum(f.submission == timing.CONFIRMED and f.status == timing.ERROR for f in frames),
          'frames_skipped': len(skipped), 'frames_not_reached': n - len(frames),
          'frames_answered': len(answered), 'answered_sha256': set_identity(kind, warped_shape, digests, answered)}


def examine(reply: Reply, frame_id: int, layout: Layout) -> tuple[str | None, str]:
  """What is wrong with a reply, as a status and a note; (None, '') when it is this model's finite output for the
  frame that was sent. The backend's own word is not enough: an output it did not flag is still looked at."""
  if reply.fault is not None:
    return timing.MALFORMED, reply.fault
  if reply.not_finite:
    return timing.NOT_FINITE, 'the backend reported an output that is not finite'
  if reply.output is None:
    return timing.MISSING, ''
  output = reply.output
  if not isinstance(output, np.ndarray) or output.dtype != np.float32 or output.shape != (layout.output_nelem,):
    shape = f"{output.dtype} {output.shape}" if isinstance(output, np.ndarray) else type(output).__name__
    return timing.MALFORMED, f"the reply is {shape}, the model's output is float32 ({layout.output_nelem},)"
  if not np.isfinite(output).all():
    return timing.NOT_FINITE, 'the reply carries a NaN or an inf the backend did not flag'
  if reply.frame_id is None:
    return timing.STALE, 'reply names no frame'
  if reply.frame_id != frame_id:
    return timing.STALE, f"reply is for frame {reply.frame_id}"
  return None, ''


def _digest(warped: np.ndarray, packed: np.ndarray) -> int:
  return zlib.crc32(np.ascontiguousarray(packed).tobytes(), zlib.crc32(np.ascontiguousarray(warped).tobytes()))


def run(backend: Backend, source, thresholds: timing.Thresholds, n: int | None = None, hold_s: float = 1.0,
        clock: Callable[[], float] = time.perf_counter, sleep: Callable[[float], None] = time.sleep,
        keep_outputs: bool = False, reset_first: bool = True) -> tuple[list[timing.Frame], np.ndarray | None]:
  """Send `n` frames of `source` and score each. Returns the per-frame records and, if kept, the outputs
  (NaN rows where a frame produced none). Stops at the first backend failure, which is recorded on its frame;
  the records then number fewer than the frames asked for, and verdict() rejects the run."""
  n = len(source) if n is None else n
  if n > len(source):
    raise ValueError(f"asked for {n} frames, the source has {len(source)}")
  problem = thresholds.problem(n)
  if problem:
    raise ValueError(problem)
  if not (math.isfinite(hold_s) and hold_s > 0):
    raise ValueError(f"a wait of {hold_s} s for a reply is not a wait")
  period = thresholds.period_s
  reset_due = reset_first   # stays due until a frame is validly answered: any other frame has reset nothing
  frames: list[timing.Frame] = []
  outputs = np.full((n, backend.layout.output_nelem), np.nan, np.float32) if keep_outputs else None
  previous: tuple[int, np.ndarray] | None = None   # the last validly answered input's digest and the output it got
  start = clock()

  def elapsed_us() -> int:
    # Every time is taken as whole microseconds since the run began, and every comparison is of those. A clock's
    # own origin is in the low bits of a difference of floats: a reply of exactly 46 ms, or one that ends exactly
    # on a slot, would otherwise fall either side of its threshold by where the clock happened to start.
    return round((clock() - start) * 1e6)
  for index in range(n):
    frame_id, warped, packed = source.get(index)
    slot_us, next_us = thresholds.slot_us(index), thresholds.slot_us(index + 1)
    slot = slot_us / 1e6
    # the frame is hashed before the clock is asked whether its slot still stands, not between that and the send:
    # the reading that decides is the time the frame is recorded as sent at, and nothing is done in between
    digest = _digest(warped, packed)
    now_us = elapsed_us()
    if period:
      waited = now_us < slot_us
      if waited:
        sleep((slot_us - now_us) / 1e6)
        # a sleep can overrun, by a little or by whole slots: where the clock stands now decides, not where it was asked to stop
        now_us = elapsed_us()
      if now_us >= next_us:
        note = 'the sleep to this slot ran past the whole of it' if waited else 'the loop was still waiting when the slot passed'
        frames.append(timing.Frame(index, frame_id, timing.SKIPPED, slot, note=note))
        continue
    sent_us = now_us
    try:
      reply = backend.infer(frame_id, warped, packed, reset=reset_due, hold_s=hold_s)
    except BackendError as e:
      status = timing.STALE if e.stale_frame_id is not None else timing.ERROR
      # a failure that cannot say where it happened is not assumed to have happened after the frame went out
      submission = {BEFORE_SEND: timing.NOT_SENT, IN_RECEIVE: timing.CONFIRMED}.get(e.stage or '', timing.UNKNOWN)
      # A reply for another frame did come back, and when it did is kept as any reply's is: a comma's client gives up on
      # a frame at the lost-link time whatever arrives after it, so a wrong answer that late is a lost link too.
      back_us = elapsed_us() if status == timing.STALE else None
      frames.append(timing.Frame(index, frame_id, status, slot, sent_us / 1e6, None if back_us is None else (back_us - sent_us) / 1e3,
                                 note=f"the run ended here: {e}", submission=submission,
                                 slot_latency_ms=(back_us - slot_us) / 1e3 if back_us is not None and period else None))
      break
    done_us = elapsed_us()
    came_back = reply.output is not None or reply.not_finite or reply.fault is not None
    latency_ms = (done_us - sent_us) / 1e3 if came_back else None
    # the deadline runs from the slot: a late send eats into it
    slot_latency_ms = (done_us - slot_us) / 1e3 if came_back and period else None
    waited_ms = None if came_back else (done_us - sent_us) / 1e3
    fault, note = examine(reply, frame_id, backend.layout)
    output = reply.output
    if fault is None and output is not None:
      repeated = previous is not None and previous[0] != digest and np.array_equal(previous[1], output)
      status, note = timing.classify(latency_ms, slot_latency_ms, reply.frame_id, frame_id, False, repeated, thresholds)
    else:
      status = fault or timing.MISSING
    if status == timing.MISSING:
      note = f"no reply in the {waited_ms:.0f} ms the bench waited"
    frames.append(timing.Frame(index, frame_id, status, slot, sent_us / 1e6, latency_ms, reply.server_ms, note, slot_latency_ms, waited_ms,
                               timing.CONFIRMED))
    if status in timing.ANSWERED and output is not None:
      reset_due = False
      previous = (digest, output)
      if outputs is not None:
        outputs[index] = output
  return frames, outputs


def verdict(frames: list[timing.Frame], requested: int, thresholds: timing.Thresholds, state: dict | None = None,
            require_hold: bool = False, warmup: int | None = None) -> dict:
  """Is this run evidence of anything? It fails closed. A run that is empty or cut short, or in which any frame went
  without a valid answer (a link failure, a stale reply, no reply, an output that is not finite or not the model's),
  is rejected whatever its other numbers say: with few or no frames "no handover" is true of nothing, and one frame
  with no answer is a hole in the outputs that JetLink's handover rules, which tolerate a few, were never meant to
  excuse in a test.

  Late replies and the slots a late reply covers are not rejected here: they are what a cadence run measures, and
  --require-hold judges them by the handover rules, which are a comma's and apply at a comma's rate only."""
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
  if counts[timing.MALFORMED]:
    problems.append(f"{counts[timing.MALFORMED]} frames got a reply that is not the model's output vector")
  if frames and not counts[timing.OK]:
    problems.append('no frame was answered in time')
  if warmup is not None and frames and not any(f.latency_ms is not None for f in frames[warmup:]):
    # the report's times are of the frames after the warmup: with none of them timed it would be a report of nothing
    problems.append(f"no reply was timed after the warmup of {warmup} frames: the run says nothing about timing")
  if state is not None and not state['passed']:
    problems.append('state check failed: ' + '; '.join(state.get('problems', [])))
  rate_problem = thresholds.problem(max(requested, 1))
  if rate_problem:
    problems.append(rate_problem)
  elif require_hold:
    if thresholds.rate_hz <= 0:
      problems.append('--require-hold needs a paced run: an unpaced run tests no deadline')
    elif not thresholds.comma_cadence:
      problems.append(f"--require-hold needs the comma's own cadence of {thresholds.comma_rate_hz:g} Hz: the handover rules say nothing "
                      + f"about a run paced at {thresholds.rate_hz:g} Hz")
    elif timing.handovers(frames, thresholds):
      problems.append('a comma would have handed back to the small model')
    elif timing.would_hold(frames, []) is None:
      problems.append('--require-hold: no frame got a valid reply and no handover was seen, so nothing shows that a comma would have held')
  kept = timing.cadence(frames, thresholds)
  # said beside the verdict and no part of it: whether every frame was answered within its own slot of the cadence asked
  # for. A cadence run that missed slots is a measurement, and is rejected only by the rules above
  return {'passed': not problems, 'problems': problems, 'frames_requested': requested, 'frames_recorded': len(frames),
          'cadence_kept': None if kept is None or rate_problem else kept['missed'] == 0}


class _Passes:
  """The state check's frames, each reply held to the same rules as a timed run's."""

  def __init__(self, backend: Backend, source):
    self.backend, self.source = backend, source
    self.previous: tuple[int, np.ndarray] | None = None

  def run(self, name: str, indices: list[int], reset: bool) -> np.ndarray:
    out = []
    for position, index in enumerate(indices):
      frame_id, warped, packed = self.source.get(index)
      reply = self.backend.infer(frame_id, warped, packed, reset=reset and position == 0, hold_s=30.0)
      status, note = examine(reply, frame_id, self.backend.layout)
      digest, output = _digest(warped, packed), reply.output
      if status is None and output is not None and self.previous is not None and self.previous[0] != digest and np.array_equal(self.previous[1], output):
        status, note = timing.STALE, 'output repeats the previous frame'
      if status is not None or output is None:
        raise BackendError(f"state check, pass {name}, frame {frame_id}: {status}" + (f" ({note})" if note else ''),
                           stale_frame_id=reply.frame_id if status == timing.STALE and reply.frame_id not in (None, frame_id) else None)
      self.previous = (digest, output)
      out.append(output)
    return np.array(out)


def state_check(backend: Backend, source, n: int = 24, tolerance: float = 0.0, margin: float = 3.0) -> dict:
  """Does the backend keep the model's history between frames, and does a reset clear it?

  Seven passes over the same `n` frames:
    A   reset, then the frames
    B   reset, then the frames again: must reproduce A within `tolerance` (0 for a CPU, looser for a GPU or NPU)
    C   the frames again with no reset: its first output must differ from A's, since history was kept
    D   reset, then only the last frame: must differ from A's last output, since A had history behind it, and from
        C's last output, the one before it, since a reset stands between them
    E   reset, then only the first frame: must reproduce A's first output, the one known answer to a frame straight
        after a reset. A reset that did not happen cannot give it
    D2  reset, then only the last frame again: must reproduce D
    E2  reset, then only the first frame again: must reproduce A's first output once more

  D alone is not enough: a backend that answers D's frame with whatever it sent last, having reset nothing, gives
  an output that differs from A's last and so looks like history at work. E has a reference of its own, made at
  the start of pass A, and D is held to the previous output and to its own repeat.

  "Differ" means by more than the backend's own run-to-run noise could explain: more than `margin` times the larger
  of `tolerance` and the difference actually seen between A and B. Without that, a backend that keeps no history
  but answers with a little noise would pass C and D on the noise alone.
  Every reply is held to the layout, to its frame and to being finite, as in a timed run.
  Unpaced, and run before or after a timed run, never during one.
  """
  n = min(n, len(source))
  if n < 2:
    raise ValueError('the state check needs at least two frames')
  if not (math.isfinite(tolerance) and math.isfinite(margin)) or tolerance < 0 or margin < 1:
    raise ValueError('tolerance must not be negative and margin must be at least 1')
  indices = list(range(n))
  passes = _Passes(backend, source)
  a = passes.run('A', indices, reset=True)
  b = passes.run('B', indices, reset=True)
  c = passes.run('C', indices, reset=False)
  d = passes.run('D', indices[-1:], reset=True)
  e = passes.run('E', indices[:1], reset=True)
  d2 = passes.run('D2', indices[-1:], reset=True)
  e2 = passes.run('E2', indices[:1], reset=True)

  def gap(x: np.ndarray, y: np.ndarray) -> float:
    return float(np.abs(x - y).max())

  noise = gap(a, b)
  floor = margin * max(tolerance, noise)
  carry, history, since_last = gap(a[0], c[0]), gap(a[-1], d[0]), gap(c[-1], d[0])
  fresh, lone = max(gap(a[0], e[0]), gap(a[0], e2[0])), gap(d[0], d2[0])
  result: dict = {
    'frames': n,
    'tolerance': tolerance,
    'margin': margin,
    'reset_max_abs_error': noise,
    'effect_must_exceed': floor,
    'reset_reproduces': noise <= tolerance,
    'state_kept_without_reset': carry > floor,
    'history_feeds_output': history > floor,
    'reset_changes_the_next_output': since_last > floor,
    'reset_gives_the_fresh_answer': fresh <= tolerance,
    'lone_frame_reproduces': lone <= tolerance,
    'carry_max_abs_difference': carry,
    'history_max_abs_difference': history,
    'since_previous_output_max_abs_difference': since_last,
    'fresh_answer_max_abs_error': fresh,
    'lone_frame_max_abs_error': lone,
  }
  problems = []
  if not result['reset_reproduces']:
    problems.append(f"two runs after a reset differ by {noise:.3g}, more than the tolerance {tolerance:.3g}")
  if not result['state_kept_without_reset']:
    problems.append(f"running on without a reset changed the output by {carry:.3g}, not more than {floor:.3g}: no sign that state is kept")
  if not result['history_feeds_output']:
    problems.append(f"history changed the last output by {history:.3g}, not more than {floor:.3g}: no sign that it feeds the output")
  if not result['reset_changes_the_next_output']:
    problems.append(f"a frame sent with a reset differs from the output before it by {since_last:.3g}, not more than {floor:.3g}: "
                    + 'the previous output again, or no reset')
  if not result['reset_gives_the_fresh_answer']:
    problems.append(f"the first frame after a later reset is {fresh:.3g} from its answer at the start, more than the tolerance {tolerance:.3g}: "
                    + 'that reset did not clear the state')
  if not result['lone_frame_reproduces']:
    problems.append(f"the same frame after a reset, twice, differs by {lone:.3g}, more than the tolerance {tolerance:.3g}")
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
    'comma_cadence': thresholds.comma_cadence,
    'verdict': verdict(frames, len(frames) if requested is None else requested, thresholds, state, require_hold, warmup),
    'summary': timing.summarize(frames, thresholds, warmup),
    'state_check': state,
    'frames': [asdict(f) for f in frames],
  }
