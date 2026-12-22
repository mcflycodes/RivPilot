"""Deadline accounting for a paced run: what a comma would have made of each frame's reply time.

Pure functions over per-frame records, so a run is scored the same way whether it came from a Mac, the local
CPU reference or a scripted synthetic backend. The thresholds are JetLink's own at the pinned commit
(pins.json `timing`): a reply later than 46 ms into the frame is not waited for, five of those in a row or more
than twenty in ten seconds hand the drive back to the small model, and 0.2 s without an answer is a lost link.
"""
from collections import deque
from dataclasses import asdict, dataclass

import numpy as np

# per-frame status
OK = 'ok'                  # answered, finite, for this frame, within the late threshold
LATE = 'late'              # answered correctly, but after the late threshold: the comma would have republished
MISSING = 'missing'        # no reply within the hold time
STALE = 'stale'            # a reply for another frame, or the previous output again for a new input
NOT_FINITE = 'not_finite'  # the backend answered that its output had a NaN or an inf
ERROR = 'error'            # the link failed
SKIPPED = 'skipped'        # the slot passed before the frame could be sent: the loop was still waiting

STATUSES = (OK, LATE, MISSING, STALE, NOT_FINITE, ERROR, SKIPPED)
PERCENTILES = (50, 90, 95, 99, 99.9)


@dataclass(frozen=True)
class Thresholds:
  rate_hz: float = 20.0
  budget_ms: float = 50.0
  late_ms: float = 46.0
  late_in_a_row: int = 5
  late_allowed: int = 20
  late_window_s: float = 10.0
  lost_s: float = 0.2

  @classmethod
  def from_pins(cls, pins: dict) -> 'Thresholds':
    return cls(**{k: v for k, v in pins['timing'].items() if not k.startswith('_')})

  @property
  def period_s(self) -> float:
    return 1.0 / self.rate_hz if self.rate_hz > 0 else 0.0


@dataclass
class Frame:
  index: int                 # position in the run
  frame_id: int              # the id sent with the frame
  status: str
  slot_s: float              # when the frame was due, seconds from the start of the run
  sent_s: float | None = None        # when it actually went out
  latency_ms: float | None = None    # send to reply, None when there was none
  server_ms: float | None = None     # the server's own total for the frame, when it reports one
  note: str = ''


def classify(latency_ms: float | None, answered_frame_id: int | None, frame_id: int, not_finite: bool, repeated: bool,
             thresholds: Thresholds) -> tuple[str, str]:
  """One reply's status and a note. `repeated`: the output is the previous frame's, bit for bit, for a different input.

  An unpaced run has no deadline, so none of its replies is late.
  """
  if not_finite:
    return NOT_FINITE, ''
  if latency_ms is None:
    return MISSING, ''
  if answered_frame_id is not None and answered_frame_id != frame_id:
    return STALE, f'reply is for frame {answered_frame_id}'
  if repeated:
    return STALE, 'output repeats the previous frame'
  if thresholds.rate_hz > 0 and latency_ms > thresholds.late_ms:
    return LATE, ''
  return OK, ''


def handovers(frames: list[Frame], thresholds: Thresholds) -> list[dict]:
  """Where a comma would have handed the drive back to the small model, by JetLink's rules.

  Every frame that gave the comma nothing new to publish in time counts as held: late, missing, stale, not finite or
  skipped. `behind` is five held in a row or more than twenty in ten seconds; `lost` is a reply that never came or
  took longer than the lost-link time. After a handover the counters start again, as they do when the big model rejoins.
  """
  events: list[dict] = []
  in_a_row = 0
  window: deque[float] = deque()
  for frame in frames:
    lost = frame.status in (MISSING, ERROR) or (frame.latency_ms is not None and frame.latency_ms > thresholds.lost_s * 1e3)
    held = frame.status != OK
    if held:
      in_a_row += 1
      window.append(frame.slot_s)
    else:
      in_a_row = 0
    while window and frame.slot_s - window[0] > thresholds.late_window_s:
      window.popleft()
    reason = 'lost' if lost else 'behind' if in_a_row >= thresholds.late_in_a_row or len(window) > thresholds.late_allowed else None
    if reason:
      events.append({'index': frame.index, 'frame_id': frame.frame_id, 'reason': reason})
      in_a_row = 0
      window.clear()
  return events


def summarize(frames: list[Frame], thresholds: Thresholds, warmup: int = 10) -> dict:
  """The run's numbers. The first `warmup` frames are left out of the latency statistics, not out of the counts."""
  counts = {status: sum(f.status == status for f in frames) for status in STATUSES}
  timed = [f for f in frames[warmup:] if f.latency_ms is not None]
  latency = np.array([f.latency_ms for f in timed], dtype=np.float64)
  server = np.array([f.server_ms for f in timed if f.server_ms is not None], dtype=np.float64)
  slips = np.array([(f.sent_s - f.slot_s) * 1e3 for f in frames if f.sent_s is not None], dtype=np.float64)
  # unpaced, reply times say how fast the backend is, not whether a comma would have kept up
  paced = thresholds.rate_hz > 0
  events = handovers(frames, thresholds) if paced else []

  def stats(values: np.ndarray) -> dict | None:
    if not values.size:
      return None
    out = {'n': int(values.size), 'mean': float(values.mean()), 'min': float(values.min()), 'max': float(values.max()),
           'stdev': float(values.std())}
    out.update({f'p{q:g}': float(np.percentile(values, q)) for q in PERCENTILES})
    return out

  return {
    'thresholds': asdict(thresholds),
    'frames': len(frames),
    'warmup_frames_excluded_from_latency': min(warmup, len(frames)),
    'counts': counts,
    # a frame the comma could not have published on time, for any reason
    'missed_deadlines': len(frames) - counts[OK] if paced else None,
    'over_budget': int((latency > thresholds.budget_ms).sum()),
    'over_late_threshold': int((latency > thresholds.late_ms).sum()),
    'latency_ms': stats(latency),
    'server_ms': stats(server),
    'send_slip_ms': stats(slips),
    'handovers': events,
    'would_hold_big_model': not events if paced else None,
  }
