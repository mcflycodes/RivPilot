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
import dataclasses
import json
import math
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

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


MAX_RUN_S = 86400.0   # the longest a paced run may be asked to take: a bound on a mistake, not a figure any result is held to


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
      if period * max(frames, 1) > MAX_RUN_S:
        # a pace that is a valid number and a run nobody would wait for: one frame every thirty years is asked for by a slip of the hand
        return (f"at {rate} Hz the {max(frames, 1)} frames would take {period * max(frames, 1):.6g} s, more than the {MAX_RUN_S:g} s "
                + 'the longest paced run may take')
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


def whole_us(ms: float) -> int:
  """A time in milliseconds as the whole microseconds it is. The loop takes every time as whole microseconds and keeps
  it as float milliseconds; every threshold is decided on the microseconds, live and from a saved file alike, so two
  floats of one microsecond are one time, on one side of a threshold."""
  return round(ms * 1e3)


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
    if whole_us(slot_latency_ms) > whole_us(thresholds.late_ms):
      return LATE, ''
  return OK, ''


def link_lost(frame: Frame, thresholds: Thresholds) -> bool:
  """Would JetLink's client have abandoned the link on this frame? The link failed, or the frame was out for the
  lost-link time with no answer. A wait the bench cut shorter than that is a timeout, not a lost link."""
  lost_us = round(thresholds.lost_s * 1e6)
  if frame.status == ERROR:
    return True
  # Decided on whole microseconds (whole_us). A frame with no valid answer is lost from the lost-link time itself; a
  # frame's own reply back at that very microsecond was still in hand, and is lost only after it.
  if frame.status == MISSING:
    return frame.waited_ms is None or whole_us(frame.waited_ms) >= lost_us
  if frame.status == STALE:
    # an answer for another frame is no answer for this one: the frame was out, unanswered, until that came back, and
    # is held to the lost-link time as a frame with no reply is. One with no time measured is not taken to have been in time.
    return frame.latency_ms is None or whole_us(frame.latency_ms) >= lost_us
  return frame.latency_ms is not None and whole_us(frame.latency_ms) > lost_us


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
  found unusable (stale, malformed, or no reply in a wait shorter than the client's deadline). That is so whatever
  made the bench skip it: a slot lost to the bench's own scheduler is a slot the model was not shown to keep, and
  upstream, which counts frames modeld runs, has nothing to say of one modeld did not run.

  Which skipped slots came before there was an output is a matter of time, not of order. The first output exists
  from the moment its reply came back (sent plus latency). A skipped slot that had wholly passed by then was a
  camera frame dropped during the wait; one that ended after it is a frame, held. A first reply in 10 ms followed
  by a scheduler gap of four slots is four held frames; a first reply that takes 190 ms covers the two slots that
  pass inside it and no more. Records with no times (built by hand) cannot say when the reply came: there a first
  reply in time (`ok`) covers no later slot, since it was back before its own slot ended, and a late one is taken
  to cover the skipped slots that follow it.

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
  output_us: int | None = None   # when the session's first output came back, where the record says
  covers = False                 # with no time recorded: is that reply taken to cover the skipped slots after it?
  window: deque[int] = deque()
  for frame in frames:
    if frame.status == SKIPPED:
      # a camera frame dropped while the comma waited for the session's first reply is not a frame run; a slot that
      # ended after that reply was back is one, whatever kept the bench from sending it
      if not has_output or covers or (output_us is not None and output_us >= thresholds.slot_us(frame.index + 1)):
        continue
    else:
      covers = False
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
    if frame.status in ANSWERED and not has_output:
      has_output = True
      if frame.sent_s is not None and frame.latency_ms is not None:
        output_us = round(frame.sent_s * 1e6 + frame.latency_ms * 1e3)
      else:
        covers = frame.status != OK
    if rule:
      events.append({'index': frame.index, 'frame_id': frame.frame_id, 'reason': rule if rule in ('lost', 'bad_output') else 'behind',
                     'rule': rule, 'frame_of_model': number})
      number, in_a_row, has_output, output_us, covers = 0, 0, False, None, False
      window.clear()
  return events


UNANSWERED = (MISSING, STALE, NOT_FINITE, ERROR, MALFORMED)   # sent, or tried, and no valid output came of it


def cadence(frames: list[Frame], thresholds: Thresholds) -> dict | None:
  """How a paced run stood against the cadence it was asked to keep, which is its own: a frame is kept when its
  valid reply is back by the time its slot ends, so that the next frame can go out in the next slot. That is a
  different question from the pinned policy's (`late_ms`, `budget_ms`: a comma's at 20 Hz), and is answered apart
  from it: at 100 Hz a reply 15 ms from its slot is far inside the policy's 46 ms and has missed its 10 ms slot.
  A reply back at the very instant the next slot begins is in time, as the loop sends that slot on time."""
  if thresholds.rate_hz <= 0:
    return None
  after = sum(f.status in ANSWERED and f.slot_latency_ms is not None
              and round(f.slot_latency_ms * 1e3) > thresholds.slot_us(f.index + 1) - thresholds.slot_us(f.index) for f in frames)
  skipped, unanswered = sum(f.status == SKIPPED for f in frames), sum(f.status in UNANSWERED for f in frames)
  missed = after + skipped + unanswered
  return {'rate_hz': thresholds.rate_hz, 'slot_ms': 1e3 / thresholds.rate_hz, 'frames': len(frames), 'kept': len(frames) - missed, 'missed': missed,
          'replies_after_their_slot': after, 'slots_not_sent': skipped, 'frames_without_a_valid_reply': unanswered,
          'is_the_pinned_policy': False,
          'note': "the requested cadence's own slots; `late`, missed_deadlines, over_budget and over_late_threshold are the pinned policy's "
                  + f"({thresholds.late_ms:g} ms late, {thresholds.budget_ms:g} ms budget, a comma's at {thresholds.comma_rate_hz:g} Hz) whatever the rate"}


# --- a run's times, kept with its outputs -----------------------------------------------------------------------
#
# The statuses alone do not say whether a cadence was kept or a comma would have handed back: both are worked out
# from when each frame was due, sent and answered. Those times are written beside a run's outputs, relative to the
# run's start and as the floats they were, so that the account written with them can be worked out again from them.

TIME_COLUMNS = ('slot_s', 'sent_s', 'latency_ms', 'slot_latency_ms', 'waited_ms')


def to_arrays(frames: list[Frame]) -> tuple[np.ndarray, np.ndarray]:
  """Each frame's place in the run, and its times as a row of TIME_COLUMNS with NaN where there is none."""
  index = np.array([f.index for f in frames], np.int64)
  times = np.array([[np.nan if getattr(f, column) is None else float(getattr(f, column)) for column in TIME_COLUMNS] for f in frames], np.float64)
  return index, times.reshape(len(frames), len(TIME_COLUMNS))


def from_arrays(index: np.ndarray, frame_id: np.ndarray, status: np.ndarray, times: np.ndarray) -> list[Frame]:
  frames = []
  for i, row in enumerate(np.asarray(times, np.float64)):
    slot_s, sent_s, latency_ms, slot_latency_ms, waited_ms = (None if np.isnan(value) else float(value) for value in np.atleast_1d(row).tolist())
    frames.append(Frame(int(index[i]), int(frame_id[i]), str(status[i]), 0.0 if slot_s is None else slot_s, sent_s, latency_ms,
                        slot_latency_ms=slot_latency_ms, waited_ms=waited_ms))
  return frames


def unavailable(reason: str) -> dict:
  """The timing account of a record that has none: every claim it could have carried is there, and is null."""
  return {'available': False, 'reason': reason, 'rate_hz': None, 'thresholds': None, 'frames': None, 'counts': None, 'cadence': None,
          'cadence_kept': None, 'comma_cadence': None, 'handovers': None, 'would_hold_big_model': None}


def would_hold(frames: list[Frame], events: list[dict] | None) -> bool | None:
  """Would a comma have stayed on the big model through these frames? No, if a handover was seen. Yes, if none was and
  at least one frame got a valid reply. Otherwise nothing shows either: a run whose every slot was skipped, or whose
  few frames all went unanswered inside the settling frames, made no handover and ran no model, and "no handover" of
  it is true of nothing. None is that, and is also the answer where the handover rules were not applied."""
  if events is None:
    return None
  if events:
    return False
  return True if any(f.status in ANSWERED for f in frames) else None


def account(frames: list[Frame], thresholds: Thresholds) -> dict:
  """What a run's times say of it: how it stood against the cadence asked for, and what a comma would have done.
  Everything here follows from the frames and the thresholds, and account_problems() holds a record to that."""
  paced, comma = thresholds.rate_hz > 0, thresholds.comma_cadence
  kept = cadence(frames, thresholds)
  events = handovers(frames, thresholds) if comma else None
  counts = {status: sum(f.status == status for f in frames) for status in STATUSES}
  return {'available': True, 'rate_hz': float(thresholds.rate_hz), 'thresholds': asdict(thresholds), 'frames': len(frames),
          'columns': list(TIME_COLUMNS), 'counts': {status: n for status, n in counts.items() if n},
          'cadence': kept, 'cadence_kept': kept['missed'] == 0 if paced and kept is not None else None, 'comma_cadence': comma,
          'handovers': events, 'would_hold_big_model': would_hold(frames, events)}


def account_problems(recorded: Any, frames: list[Frame] | None = None) -> list[str]:
  """Is this a timing account, and, with the frames it was written with, is it the account those frames give?"""
  if not isinstance(recorded, dict) or recorded.get('available') is not True:
    return ['no timing account']
  fields = {f.name for f in dataclasses.fields(Thresholds)}
  given = recorded.get('thresholds')
  if not isinstance(given, dict) or set(given) != fields or any(isinstance(v, bool) or not isinstance(v, int | float) for v in given.values()):
    return ['the timing account does not give the thresholds it was judged by']
  try:
    thresholds = Thresholds(**given)
    wrong = thresholds.problem(recorded['frames'] if isinstance(recorded.get('frames'), int) else 1)
  except (TypeError, ValueError, OverflowError) as e:
    wrong = str(e)
  if wrong:
    return [f"the timing account's rate is no pace: {wrong}"]
  if recorded.get('rate_hz') != thresholds.rate_hz or recorded.get('columns') != list(TIME_COLUMNS):
    return ['the timing account does not agree with itself on its rate, or does not name the times kept with it']
  # held with or without the frames: a hold is said only of a run that saw a valid reply and no handover
  counts, events = recorded.get('counts'), recorded.get('handovers')
  answered = isinstance(counts, dict) and any(counts.get(status) for status in ANSWERED)
  if recorded.get('would_hold_big_model') is True and (events != [] or not answered):
    return ['the timing account says a comma would have held, and counts no valid reply or lists a handover']
  if frames is None:
    return []
  if any(f.status not in STATUSES for f in frames):
    return ['a frame has a status this tool does not give']
  if [f.index for f in frames] != list(range(len(frames))):
    # every slot the loop reached has a row, a skipped one too: a run's rows are its slots from the first, none left out
    return ['the frames kept with the timing account are not in the order of the run, each slot from the first and none left out']
  problems = []
  clear_us = 0   # when the loop was last free to send: nothing is sent before what was sent before it is done with
  for f in frames:
    # a time is a finite number that is not negative, and an answered frame has the times it was judged by
    values = [v for v in (f.slot_s, f.sent_s, f.latency_ms, f.slot_latency_ms, f.waited_ms) if v is not None]
    # and one the loop could have taken: a whole number of microseconds. A float too large to be that many is finite and is no time
    if not all(math.isfinite(v) and v >= 0 and math.isfinite(v * 1e6) for v in values):
      problems.append(f"frame {f.index} has a time that is not a time")
    elif f.status in ANSWERED and (f.sent_s is None or f.latency_ms is None or (thresholds.rate_hz > 0 and f.slot_latency_ms is None)):
      problems.append(f"frame {f.index} was answered and has no time for it")
    elif f.status == MISSING and (f.sent_s is None or f.waited_ms is None or f.latency_ms is not None or f.slot_latency_ms is not None):
      # A frame with no reply is a lost link or a shorter timeout by how long it was out, and holds up what follows by
      # when it went: the loop writes both for every such frame. Without them nothing shows which it was, and a wait
      # that is not recorded is not taken for the lost-link time.
      problems.append(f"frame {f.index} got no reply and does not have the time it was sent and how long was waited, and those alone")
    elif f.status == STALE and (f.sent_s is None or f.latency_ms is None or f.waited_ms is not None):
      # as for a frame with no reply: the loop writes when it was sent and when the wrong answer came back, and without
      # them nothing shows whether the link was lost on it
      problems.append(f"frame {f.index} got an answer that was not its own and does not have the time it was sent and the time that answer took")
    elif f.status == SKIPPED and (f.sent_s is not None or f.latency_ms is not None):
      problems.append(f"frame {f.index} was skipped and has a time of being sent or answered")
    elif thresholds.rate_hz > 0 and f.status in ANSWERED and (f.status == LATE) != (whole_us(f.slot_latency_ms or 0.0) > whole_us(thresholds.late_ms)):
      problems.append(f"frame {f.index} is {f.status} and was answered {f.slot_latency_ms} ms from its slot")
    elif thresholds.rate_hz > 0 and round(f.slot_s * 1e6) != thresholds.slot_us(f.index):
      problems.append(f"frame {f.index} was not due when its slot at {thresholds.rate_hz:g} Hz is")
    else:
      wrong, clear_us = _times_problem(f, thresholds, clear_us)
      if wrong:
        problems.append(f"frame {f.index} {wrong}")
    if len(problems) == 3:
      break
  if problems:
    return problems
  again = json.loads(json.dumps(account(frames, thresholds)))
  differing = sorted(key for key in again if again[key] != recorded.get(key))
  if differing:
    return [f"the timing account is not what its frames give: {', '.join(differing)} differ"]
  return []


def _times_problem(f: Frame, thresholds: Thresholds, clear_us: int) -> tuple[str | None, int]:
  """Do one frame's times agree with each other, with its slot and with the frames before it? The loop takes every
  time as a whole number of microseconds from the run's start and keeps the differences, so they add up exactly;
  kept as float seconds and milliseconds, each is held to the microsecond it rounds to, and to no finer than that.
  Returns what is wrong, and when the loop was next free to send."""
  if f.sent_s is None:
    return None, clear_us
  sent_us, slot_us = round(f.sent_s * 1e6), thresholds.slot_us(f.index)
  took_us = None if f.latency_ms is None else round(f.latency_ms * 1e3)
  waited_us = None if f.waited_ms is None else round(f.waited_ms * 1e3)
  if took_us is not None and waited_us is not None:
    return 'has a time to its reply and a time waited for none', clear_us
  if sent_us < clear_us:
    return 'was sent before the frame before it was done with', clear_us
  if thresholds.rate_hz > 0:
    # the loop sends once its clock reads the slot and not before; the one microsecond is the rounding of that reading
    if not slot_us - 1 <= sent_us < thresholds.slot_us(f.index + 1):
      return f"was sent {sent_us - slot_us} us from the start of its slot, outside it", clear_us
    if (took_us is None) != (f.slot_latency_ms is None):
      return 'has one of its two times to a reply and not the other', clear_us
    if took_us is not None and f.slot_latency_ms is not None and round(f.slot_latency_ms * 1e3) != sent_us - slot_us + took_us:
      return 'was answered at one time from its slot and at another from its send', clear_us
  elif f.slot_latency_ms is not None:
    return 'has a time from a slot in a run that had none', clear_us
  return None, sent_us + (took_us or 0) + (waited_us or 0)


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
    'measures': (f"whether replies come back within the slots of the {thresholds.rate_hz:g} Hz cadence asked for (`cadence`), and how they "
                 + f"stand against the pinned policy's thresholds, a comma's at {thresholds.comma_rate_hz:g} Hz (the statuses and deadline counts)"
                 if paced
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
    'cadence': cadence(frames, thresholds),
    # deadline numbers exist only for a paced run; a frame the comma could not have published on time, for any reason:
    # by the pinned policy's thresholds, at any rate. The requested cadence's own misses are in `cadence`
    'missed_deadlines': len(frames) - counts[OK] if paced else None,
    'over_budget': sum(whole_us(v) > whole_us(thresholds.budget_ms) for v in every_from_slot.tolist()) if paced else None,
    'over_late_threshold': sum(whole_us(v) > whole_us(thresholds.late_ms) for v in every_from_slot.tolist()) if paced else None,
    'timeouts_short_of_lost_link': counts[MISSING] - sum(f.status == MISSING and link_lost(f, thresholds) for f in frames),
    'lost_link_frames': int(lost) if comma else None,
    'latency_ms': stats(latency),              # send to reply
    'slot_to_reply_ms': stats(from_slot),      # what the deadline is held to
    'send_slip_ms': stats(slips),              # how late the bench itself began to send
    'server_ms': stats(server),
    'handovers': events,
    # no frames, or none with a valid reply and no handover seen, is no evidence either way: None, as for a run not paced at a comma's rate
    'would_hold_big_model': would_hold(frames, events if comma else None),
  }
