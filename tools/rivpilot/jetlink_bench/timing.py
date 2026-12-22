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
    seconds, and a comma hands back to the small model: `behind`. A model that has just joined is held to more:
    after its first three frames, any held frame among its first twenty hands back (handovers()).
  * a lost link is JetLink's client deadline: a frame out for 0.2 s with no answer. A bench told to stop waiting
    sooner than that has only timed out; that frame is held, not lost.

An unpaced run measures throughput: how long each frame takes when the next is sent as soon as the last is answered.
It has no slots, so no deadline, no late frame and no handover, and says nothing about keeping a 20 Hz cadence.

The handover rules are a comma's, and a comma runs its model at one rate (pins.json `timing.rate_hz`). A run paced at
any other rate still has slots and a deadline from each, but what a comma would have done is not asked of it.
"""
import math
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
MALFORMED = 'malformed'    # something came back that is not this model's output vector

STATUSES = (OK, LATE, MISSING, STALE, NOT_FINITE, ERROR, SKIPPED, MALFORMED)
ANSWERED = (OK, LATE)      # the frame got this model's finite output for the frame that was sent

# what became of an attempt to send a frame. A frame the bench tried to send is not thereby a frame the host got
CONFIRMED = 'confirmed'    # the backend took the whole frame
NOT_SENT = 'not_sent'      # the attempt failed before anything was written
UNKNOWN = 'unknown'        # the attempt failed while writing, or nobody can say where: some, all or none of it went
SUBMISSIONS = (CONFIRMED, NOT_SENT, UNKNOWN)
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
  settling_frames: int = 3    # a model's first frames after a join, which never hand back
  proving_frames: int = 20    # and the frames up to this one, among which any held frame does
  comma_rate_hz: float = 20.0   # the one rate the handover rules were written for; `rate_hz` is the rate of this run

  @classmethod
  def from_pins(cls, pins: dict) -> 'Thresholds':
    values = {k: v for k, v in pins['timing'].items() if not k.startswith('_')}
    return cls(**values, comma_rate_hz=values['rate_hz'])

  def problem(self, frames: int = 1) -> str | None:
    """Why this rate cannot pace a run of `frames` frames, if it cannot. The rate itself can be a finite positive
    number and still give a period, or a last slot, that is not: 1e-309 Hz is one frame every infinity seconds."""
    rate = self.rate_hz
    if isinstance(rate, bool) or not isinstance(rate, int | float) or not math.isfinite(rate) or rate < 0:
      return f"a rate of {rate} Hz is neither a pace nor none"
    if rate > 0:
      period = 1.0 / rate
      if not (math.isfinite(period) and period > 0 and math.isfinite(period * max(frames, 1))):
        return f"a rate of {rate} Hz gives no usable frame period ({period} s)"
      if rate > 1e6:
        # the loop counts in whole microseconds: slots closer than one would share an instant, and none could be kept
        return f"a rate of {rate} Hz gives a frame period under a microsecond, finer than the loop's clock"
    return None

  def slot_us(self, index: int) -> int:
    """When slot `index` of a paced run begins, in whole microseconds from the run's start. Each slot is placed on
    its own, so a period that is not a whole number of microseconds (30 Hz) does not drift: no slot is more than
    half a microsecond from where the rate puts it."""
    return round(index * 1e6 / self.rate_hz) if self.rate_hz > 0 else 0

  @property
  def period_s(self) -> float:
    problem = self.problem()
    if problem:
      raise ValueError(problem)
    return 1.0 / self.rate_hz if self.rate_hz > 0 else 0.0

  @property
  def comma_cadence(self) -> bool:
    """Is this run paced at the rate a comma runs its model? Only then do the handover rules say anything."""
    return self.rate_hz > 0 and self.rate_hz == self.comma_rate_hz


@dataclass
class Frame:
  index: int                 # position in the run
  frame_id: int              # the id sent with the frame
  status: str
  slot_s: float              # when the frame was due, seconds from the start of the run
  sent_s: float | None = None        # when the bench began to send it; None for a frame it never tried to send
  latency_ms: float | None = None    # send to reply, None when there was none
  server_ms: float | None = None     # the server's own total for the frame, when it reports one
  note: str = ''
  slot_latency_ms: float | None = None   # slot to reply: what the deadline is held to. None unpaced or with no reply
  waited_ms: float | None = None     # with no reply: how long the bench waited before giving up
  submission: str | None = None      # what became of the attempt to send (SUBMISSIONS); None when none was made


def classify(latency_ms: float | None, slot_latency_ms: float | None, answered_frame_id: int | None, frame_id: int, not_finite: bool,
             repeated: bool, thresholds: Thresholds) -> tuple[str, str]:
  """One reply's status and a note. `repeated`: the output is the previous frame's, bit for bit, for a different input.

  Lateness is judged from the slot (`slot_latency_ms`). An unpaced run has no slot, so none of its replies is late.
  """
  if not_finite:
    return NOT_FINITE, ''
  if latency_ms is None:
    return MISSING, ''
  if answered_frame_id is None:
    return STALE, 'reply names no frame'
  if answered_frame_id != frame_id:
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
  """Where a comma would have handed the drive back to the small model, by JetLink's rules at the pinned commit
  (jetlink/openpilot/model_state.py, JetlinkModelState.end and _note_hold; joining.py for what follows).

  A model's frames are numbered from 1 at each join, and the rules depend on the number:

    * a frame is held when its reply is not back by the late threshold and there is an output to publish again in
      its place. Until the first reply of the session there is none: a comma waits for that frame, however long up
      to the client's deadline. modeld's camera client keeps only the newest frame, so of the camera frames that
      arrive meanwhile the older are dropped and the newest is run when the wait ends. The paced loop does the
      same: a slot that has wholly passed is skipped, the slot under way when the reply comes is sent late. So here
      a late reply before any output is not a held frame, a slot skipped while such a frame was out is not a frame
      of the model at all, and the slot sent late after it is the model's next frame;
    * frames 1 to `settling_frames` (3) never hand back, held or not. Their holds are still counted toward the
      rules below, as upstream counts them;
    * any held frame from there to frame `proving_frames` (20) hands back at once: `behind`, rule `proving`;
    * after that, `late_in_a_row` (5) held frames running (`in_a_row`), or more than `late_allowed` (20) within
      `late_window_s` (`window`);
    * an output that is not finite hands back on any frame (`bad_output`), and so does a lost link (`lost`,
      link_lost): neither is a held frame upstream, both end the model's turn.

  After a handover everything starts again, as it does when the big model rejoins: a new session with no output to
  hold and frame 1 next. The bench goes straight on where a comma would first drive on the small model for a
  second or more, so handovers after the first say what a model rejoining at once would have met.

  Once there is an output, every slot is a frame: a comma sends one each slot or, with the host still busy, holds
  without sending. A slot the bench skipped is scored as such a held frame, and so is any reply the bench itself
  found unusable (stale, malformed, or no reply in a wait shorter than the client's deadline).

  The ten seconds are counted in slots, as whole numbers, from each frame's position in the run: 200 slots at 20 Hz.
  Slot times as floats would put the same pattern of held frames inside the window or outside it depending on where
  in the run it began (202 * 0.05 - 2 * 0.05 is a hair over 10). The end of the window is JetLink's: its
  _note_hold drops a held frame only once it is more than the window old, so one exactly ten seconds, 200 slots,
  back still counts.
  """
  slots = thresholds.late_window_s * thresholds.rate_hz
  window_slots = round(slots) if math.isfinite(slots) else 0
  if thresholds.rate_hz <= 0 or window_slots < 1 or abs(slots - window_slots) > 1e-9:
    raise ValueError(f"a window of {thresholds.late_window_s:g} s at {thresholds.rate_hz:g} Hz is not a whole number of slots: no handover rule applies")
  if not 0 <= thresholds.settling_frames <= thresholds.proving_frames:
    raise ValueError(f"{thresholds.settling_frames} settling frames among {thresholds.proving_frames} proving frames")
  events: list[dict] = []
  number, in_a_row, has_output = 0, 0, False
  waited_for = True   # was the last frame sent one a comma waits for, having nothing to publish in its place?
  window: deque[int] = deque()
  for frame in frames:
    if frame.status == SKIPPED and waited_for:
      continue   # the comma is still waiting for the session's first reply: a camera frame dropped, not a frame run
    if frame.status != SKIPPED:
      waited_for = not has_output
    number += 1
    held = frame.status != OK and (has_output or frame.status != LATE)
    if held:
      in_a_row += 1
      window.append(frame.index)
    else:
      in_a_row = 0
    while window and frame.index - window[0] > window_slots:
      window.popleft()
    rule = None
    if link_lost(frame, thresholds):
      rule = 'lost'
    elif frame.status == NOT_FINITE:
      rule = 'bad_output'
    elif held and number > thresholds.settling_frames:
      if number <= thresholds.proving_frames:
        rule = 'proving'
      elif in_a_row >= thresholds.late_in_a_row:
        rule = 'in_a_row'
      elif len(window) > thresholds.late_allowed:
        rule = 'window'
    if frame.status in ANSWERED:
      has_output = True
    if rule:
      events.append({'index': frame.index, 'frame_id': frame.frame_id, 'reason': rule if rule in ('lost', 'bad_output') else 'behind',
                     'rule': rule, 'frame_of_model': number})
      number, in_a_row, has_output, waited_for = 0, 0, False, True
      window.clear()
  return events


def summarize(frames: list[Frame], thresholds: Thresholds, warmup: int = 10) -> dict:
  """The run's numbers. `warmup` is a count of frames, by position: the first `warmup` frames of the run are left out
  of every distribution of times (send to reply, slot to reply, send slip, the server's own), whether or not they
  were answered. They are never left out of a count: statuses, missed deadlines, replies over the budget or the
  late threshold, and handovers are over every frame, so the counts agree with each other. How many times the
  warmup removed, and how many are left, is reported: frames with no reply have no time."""
  counts = {status: sum(f.status == status for f in frames) for status in STATUSES}
  timed = [f for f in frames[warmup:] if f.latency_ms is not None]
  times_in_warmup = sum(f.latency_ms is not None for f in frames[:warmup])
  latency = np.array([f.latency_ms for f in timed], dtype=np.float64)
  from_slot = np.array([f.slot_latency_ms for f in timed if f.slot_latency_ms is not None], dtype=np.float64)
  every_from_slot = np.array([f.slot_latency_ms for f in frames if f.slot_latency_ms is not None], dtype=np.float64)
  server = np.array([f.server_ms for f in timed if f.server_ms is not None], dtype=np.float64)
  paced = thresholds.rate_hz > 0
  slips = np.array([(f.sent_s - f.slot_s) * 1e3 for f in frames[warmup:] if f.sent_s is not None], dtype=np.float64) if paced else np.array([])
  slips_in_warmup = sum(f.sent_s is not None for f in frames[:warmup]) if paced else 0
  comma = thresholds.comma_cadence
  events = handovers(frames, thresholds) if comma else []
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
    'comma_cadence': comma,
    'handover_rules': ('applied' if comma else f"not applied: they are a comma's at {thresholds.comma_rate_hz:g} Hz, and this run is "
                       + (f"paced at {thresholds.rate_hz:g} Hz" if paced else 'not paced')),
    'warmup': {'frames_asked': warmup, 'frames_by_position': min(warmup, len(frames)), 'reply_times_left_out': times_in_warmup,
               'reply_times_kept': len(timed), 'send_slips_left_out': slips_in_warmup, 'send_slips_kept': int(slips.size),
               'applies_to': 'the distributions of times only (send to reply, slot to reply, send slip, server): every count, '
                             + 'deadline and handover uses every frame'},
    'counts': counts,
    # deadline numbers exist only for a paced run; a frame the comma could not have published on time, for any reason
    'missed_deadlines': len(frames) - counts[OK] if paced else None,
    'over_budget': int((every_from_slot > thresholds.budget_ms).sum()) if paced else None,
    'over_late_threshold': int((every_from_slot > thresholds.late_ms).sum()) if paced else None,
    'timeouts_short_of_lost_link': counts[MISSING] - sum(f.status == MISSING and link_lost(f, thresholds) for f in frames),
    'lost_link_frames': int(lost) if comma else None,
    'latency_ms': stats(latency),              # send to reply
    'slot_to_reply_ms': stats(from_slot),      # what the deadline is held to
    'send_slip_ms': stats(slips),              # how late the bench itself began to send
    'server_ms': stats(server),
    'handovers': events,
    # no frames is no evidence either way: None, as for a run not paced at a comma's rate
    'would_hold_big_model': not events if comma and frames else None,
  }
