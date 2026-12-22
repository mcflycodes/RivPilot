"""Deadline accounting for a paced run: what a comma would have made of each frame's reply.

Pure functions over per-frame records, so a run is scored the same way whether it came from a Mac, the local
CPU reference or a scripted synthetic backend. The thresholds are JetLink's own at the pinned commit
(pins.json `timing`).

Three different clocks are kept apart:

  * the deadline runs from the frame's slot, not from when the bench got round to sending it. A comma holds a frame
    46 ms from the frame's start (JetlinkModelState._hold_left), so a frame sent 20 ms into its slot that takes 30 ms
    of work has missed, and is scored late. `slot_latency_ms` is slot to reply; `latency_ms` is send to reply, the
    host's own time; the send's lateness is reported separately as the send slip.
  * a held frame is one with nothing new to publish at the deadline. Five in a row, or more than twenty in ten
    seconds, and a comma hands back to the small model: `behind`.
  * a lost link is JetLink's client deadline: a frame out for 0.2 s with no answer. A bench told to stop waiting
    sooner than that has only timed out; that frame is held, not lost.

An unpaced run measures throughput: how long each frame takes when the next is sent as soon as the last is answered.
It has no slots, so no deadline, no late frame and no handover, and says nothing about keeping a 20 Hz cadence.
"""
from collections import deque
from dataclasses import asdict, dataclass

import numpy as np

# per-frame status
OK = 'ok'                  # answered, finite, for this frame, within the late threshold
LATE = 'late'              # answered correctly, but after the late threshold: the comma would have republished
MISSING = 'missing'        # no reply in the time the bench waited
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
  slot_latency_ms: float | None = None   # slot to reply: what the deadline is held to. None unpaced or with no reply
  waited_ms: float | None = None     # with no reply: how long the bench waited before giving up


def classify(latency_ms: float | None, slot_latency_ms: float | None, answered_frame_id: int | None, frame_id: int, not_finite: bool,
             repeated: bool, thresholds: Thresholds) -> tuple[str, str]:
  """One reply's status and a note. `repeated`: the output is the previous frame's, bit for bit, for a different input.

  Lateness is judged from the slot (`slot_latency_ms`). An unpaced run has no slot, so none of its replies is late.
  """
  if not_finite:
    return NOT_FINITE, ''
  if latency_ms is None:
    return MISSING, ''
  if answered_frame_id is not None and answered_frame_id != frame_id:
    return STALE, f'reply is for frame {answered_frame_id}'
  if repeated:
    return STALE, 'output repeats the previous frame'
  if thresholds.rate_hz > 0:
    if slot_latency_ms is None:
      raise ValueError('a paced reply needs its time from the slot')
    if slot_latency_ms > thresholds.late_ms:
      return LATE, ''
  return OK, ''


def link_lost(frame: Frame, thresholds: Thresholds) -> bool:
  """Would JetLink's client have abandoned the link on this frame? The link failed, or the frame was out for the
  lost-link time with no answer. A wait the bench cut shorter than that is a timeout, not a lost link."""
  lost_ms = thresholds.lost_s * 1e3
  if frame.status == ERROR:
    return True
  if frame.status == MISSING:
    return frame.waited_ms is None or frame.waited_ms >= lost_ms - 1e-6
  return frame.latency_ms is not None and frame.latency_ms > lost_ms


def handovers(frames: list[Frame], thresholds: Thresholds) -> list[dict]:
  """Where a comma would have handed the drive back to the small model, by JetLink's rules.

  Every frame that gave the comma nothing new to publish in time counts as held: late, missing, stale, not finite or
  skipped. `behind` is five held in a row or more than twenty in ten seconds; `lost` is link_lost. After a handover
  the counters start again, as they do when the big model rejoins.
  """
  events: list[dict] = []
  in_a_row = 0
  window: deque[float] = deque()
  for frame in frames:
    lost = link_lost(frame, thresholds)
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
  """The run's numbers. The first `warmup` frames are left out of the time statistics, not out of the counts."""
  counts = {status: sum(f.status == status for f in frames) for status in STATUSES}
  timed = [f for f in frames[warmup:] if f.latency_ms is not None]
  latency = np.array([f.latency_ms for f in timed], dtype=np.float64)
  from_slot = np.array([f.slot_latency_ms for f in timed if f.slot_latency_ms is not None], dtype=np.float64)
  server = np.array([f.server_ms for f in timed if f.server_ms is not None], dtype=np.float64)
  paced = thresholds.rate_hz > 0
  slips = np.array([(f.sent_s - f.slot_s) * 1e3 for f in frames if f.sent_s is not None], dtype=np.float64) if paced else np.array([])
  events = handovers(frames, thresholds) if paced else []
  lost = sum(link_lost(f, thresholds) for f in frames)

  def stats(values: np.ndarray) -> dict | None:
    if not values.size:
      return None
    out = {'n': int(values.size), 'mean': float(values.mean()), 'min': float(values.min()), 'max': float(values.max()),
           'stdev': float(values.std())}
    out.update({f'p{q:g}': float(np.percentile(values, q)) for q in PERCENTILES})
    return out

  return {
    'mode': 'cadence' if paced else 'throughput',
    'measures': (f"whether replies meet the {thresholds.rate_hz:g} Hz frame deadline" if paced
                 else 'time per frame with no pause between frames; no deadline is tested and nothing here shows a cadence can be kept'),
    'thresholds': asdict(thresholds),
    'frames': len(frames),
    'warmup_frames_excluded_from_times': min(warmup, len(frames)),
    'counts': counts,
    # deadline numbers exist only for a paced run; a frame the comma could not have published on time, for any reason
    'missed_deadlines': len(frames) - counts[OK] if paced else None,
    'over_budget': int((from_slot > thresholds.budget_ms).sum()) if paced else None,
    'over_late_threshold': int((from_slot > thresholds.late_ms).sum()) if paced else None,
    'timeouts_short_of_lost_link': counts[MISSING] - sum(f.status == MISSING and link_lost(f, thresholds) for f in frames),
    'lost_link_frames': int(lost) if paced else None,
    'latency_ms': stats(latency),              # send to reply
    'slot_to_reply_ms': stats(from_slot),      # what the deadline is held to
    'send_slip_ms': stats(slips),              # how late the bench itself sent
    'server_ms': stats(server),
    'handovers': events,
    'would_hold_big_model': not events if paced else None,
  }
