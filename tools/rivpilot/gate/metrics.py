"""Build gate metrics: physical quantities worked out from the neutral signal arrays the worker writes.

Nothing here imports openpilot. Signals are (time, value) series per build; everything is resampled onto one
100 Hz grid over the scenario window with the last value held, so two builds are compared frame for frame.

Four groups:
  validity          whether a replay output can be judged at all (complete, live, finite, readable)
  build_metrics     what one build asked for on the logged inputs (wire steering, accel request, lead, learner)
  paired_metrics    candidate minus baseline, frame by frame
  recorded_metrics  what the truck did in the recording itself; only meaningful for the build that recorded it

What a build asked the car for is what it put on the bus. A request counts as in force only while the enable
field of its frame holds the value the wire profile defines as on. A build that stops sending, sends the
opposite sign or leaves the enable low is measured as doing exactly that: it never inherits the recording.
"""
from collections.abc import Mapping
from typing import NamedTuple

import collections
import itertools
import math

import numpy as np

GRID_HZ = 100.0
DT = 1.0 / GRID_HZ
NAN = float("nan")

ONSET_ACCEL = -0.5        # m/s^2, a braking request counts from here
ONSET_HOLD_S = 0.25       # s it has to stay there
STANDING = 1e-9           # m/s, a projected truck no faster than this stands (sums of requests do not come to exactly zero)
HORIZON_S = 4.0           # s, how long a difference in the acceleration request is carried in a recorded stop
TTC_CAP = 30.0            # s, time to collision is reported up to here
REQUEST_FLOOR = 0.1       # m/s^2, request differences below this are replay noise
CREEP_SPEED = 3.0         # m/s, required deceleration is not judged below this
BRAKE_GAP_S = 1.0         # s, braking that lets go for less than this is still one braking
RESUME_S = 0.5            # s a request has to stay in force after a brake press for the system to have resumed
BLIP_MAX_S = 1.0          # s, a brake press longer than this is the driver braking, whatever follows it
TORQUE_SIGN_FLOOR = 5.0   # wire units, torque requests smaller than this have no sign worth comparing
EDGE_SLACK_S = 0.25       # s, a series has to start and end this close to the window's edges
MAX_GAP_S = 0.5           # s without a sample inside the window: the series is frozen or cut
MIN_OK_SHARE = 0.99       # share of messages that have to be valid, and of frames that have to be well formed
REST_SPEED = 0.3          # m/s, the recorded truck is at rest below this
LEAD_LOST_S = 1.0         # s, a vehicle ahead the radar shows this close to the moment of rest was there at rest
RATE_WINDOW_S = 0.2       # s, steering rates are averaged over this
RATE_DEADBAND = 15.0      # deg/s, command rate reversals inside this are not counted
RATE_FRAME_MAX_AGE_S = 0.05  # s, a step of a rate has to rest on a frame no older than this, not on one held longer
LANE_MIN_PROB = 0.7
LANE_MIN_SPEED = 10.0
LANE_MAX_WHEEL = 6.0
LANE_MIN_S = 5.0          # s the truck has to have sat in its lane without a break before where it sat is judged


def exact(t):
  """A time, or an array of them, as the number that stands for its whole nanosecond. A recording's times are
  whole nanoseconds, and a window's edge and a step of the comparison are too. In seconds the same moment has
  more than one spelling (10004000000 ns times 1e-9 is not the number 10.004), and a sample at the edge of a
  window was inside it or not by which one it came in. Every time the comparison reads goes through here, so
  that two times are equal, or the one before the other, exactly when their nanoseconds are."""
  return np.rint(np.asarray(t, dtype=float) * 1e9) / 1e9


def ns(t):
  """A time, or an array of them, as whole nanoseconds. Everything that is counted in time (a step, an age, a
  gap) is counted in these, so that a limit of 50 ms is 50 000 000 ns and one more is over it."""
  return np.rint(np.asarray(t, dtype=float) * 1e9).astype(np.int64)


def ns_of(seconds: float) -> int:
  return int(round(float(seconds) * 1e9))


STEP_NS = 10_000_000  # one step of the comparison (DT)


def window_of(scenario: Mapping) -> tuple[float, float]:
  """The window's two edges (exact)."""
  t0, t1 = (float(exact(float(x))) for x in scenario["window"])
  return t0, t1


class Signals:
  """Read access to one worker output (signals.npz or any mapping of name -> array)."""

  def __init__(self, arrays: Mapping[str, np.ndarray]):
    self.arrays = arrays
    self.times: dict[str, np.ndarray] = {}

  def flag(self, name: str) -> bool:
    values = np.asarray(self.arrays.get(name, ()), dtype=float)
    return bool(len(values)) and bool(values[0] > 0.5)

  def wire_names(self) -> list[str]:
    """The signals of the brand's wire profile."""
    return sorted(k.split("/", 2)[2] for k in self.arrays if k.startswith("meta/wire/"))

  def has(self, prefix: str, name: str) -> bool:
    return f"{prefix}/{name}/t" in self.arrays

  def raw(self, prefix: str, name: str, column: str) -> tuple[np.ndarray, np.ndarray]:
    t_key, v_key = f"{prefix}/{name}/t", f"{prefix}/{name}/{column}"
    if t_key not in self.arrays or v_key not in self.arrays:
      return np.zeros(0), np.zeros(0)
    if t_key not in self.times:
      self.times[t_key] = exact(self.arrays[t_key])
    return self.times[t_key], np.asarray(self.arrays[v_key], dtype=float)

  def on(self, grid: np.ndarray, prefix: str, name: str, column: str) -> np.ndarray:
    """The series on the grid, last value held. NaN before the first sample or when the series is missing."""
    t, v = self.raw(prefix, name, column)
    out = np.full(len(grid), NAN)
    if len(t) == 0:
      return out
    index = np.searchsorted(t, grid, side="right") - 1
    ok = index >= 0
    out[ok] = v[index[ok]]
    return out


def vouched(sig: Signals, prefix: str, name: str) -> np.ndarray:
  """Which samples of a series are measurements: the message valid and, for the car's recorded state, its CAN
  valid. One rule for every series and for everything that reads one: what a step holds, what an event rests
  on, what an extreme is taken over and what two builds are held to have read alike."""
  t, _ = sig.raw(prefix, name, "t")
  sound = np.ones(len(t), dtype=bool)
  for column in ("msgValid", "canValid") if (prefix, name) == ("log", "carState") else ("msgValid",):
    _, flag = sig.raw(prefix, name, column)
    if len(flag) == len(t):
      sound &= np.isfinite(flag) & (flag > 0.5)  # (a flag that is not a number says nothing: not that it is valid)
  return sound


def last_said(sig: Signals, prefix: str, name: str, column: str, t1: float) -> float:
  """What the last valid message of a series said up to a moment: also one after the last step of a window,
  which is of the window. NaN where there is none."""
  t, values = sig.raw(prefix, name, column)
  if len(t) == 0 or len(values) != len(t):
    return NAN
  kept = np.flatnonzero(vouched(sig, prefix, name) & (ns(t) <= ns_of(t1)))
  return float(values[kept[-1]]) if len(kept) else NAN


def held(sig: Signals, grid: np.ndarray, prefix: str, name: str, column: str) -> np.ndarray:
  """A column of a series at every step: its last sample that is a measurement (see vouched), held. NaN before
  the first of them or where the column is missing. A message that is not valid says nothing at a step: it
  neither switches a thing on or off there nor moves a value."""
  t, values = sig.raw(prefix, name, column)
  out = np.full(len(grid), NAN)
  if len(t) == 0 or len(values) != len(t):
    return out
  sound = vouched(sig, prefix, name)
  t, values = t[sound], values[sound]
  index = np.searchsorted(t, grid, side="right") - 1
  out[index >= 0] = values[index[index >= 0]]
  return out


def consumed(sig: Signals, prefix: str, name: str, t0: float, t1: float, *, lead_in: bool = False, also_at=()) -> np.ndarray:
  """The samples of a series a window reads: those in force in it (see in_force) and, where the one in force
  when it begins is not a measurement, the last before it that is, which is what its first steps then hold.

  also_at: moments (ns) at which the series is asked what it said last, wherever they lie: the measurement in
  force at each is read as well (how fast the truck was when the radar sent a message the window begins on).

  lead_in: also what a start at the window's first step is told by, which lies before the window: the frames
  that show what a request was one step before it, and the wheel as it was measured when a starting frame was
  sent (step_before, start_frames, wheel_at), each read up to RATE_FRAME_MAX_AGE_S back."""
  t, _ = sig.raw(prefix, name, "t")
  if len(t) == 0:
    return np.zeros(0, dtype=bool)
  mask = in_force(t, t0, t1)
  if lead_in:
    mask |= (ns(t) >= ns_of(t0) - STEP_NS - ns_of(RATE_FRAME_MAX_AGE_S)) & (ns(t) <= ns_of(t1))
  sound = vouched(sig, prefix, name)
  before = np.flatnonzero((t <= t0) & sound)
  if len(before):
    mask[before[-1]] = True
  measured = np.flatnonzero(sound)
  if len(measured) and len(also_at):
    at = np.searchsorted(ns(t[measured]), np.asarray(also_at, dtype=np.int64), side="right") - 1
    mask[measured[at[at >= 0]]] = True
  return mask


def lead_seen(sig: Signals, grid: np.ndarray, prefix: str) -> np.ndarray:
  """The steps at which the radar says a vehicle is ahead, in a message that is valid. What a message that is
  not valid says of a vehicle, or of how far it is, is not a measurement: a gap, a clearance or a contact is
  never taken from it, and it is not a step without a vehicle either (see Scene, the gap at rest). A vehicle
  a valid message shows with a range that is not a number is no measurement either, whichever build's radar
  shows it and whether or not the other does: such an output is not judged (see validity)."""
  return truthy(sig.on(grid, prefix, "radarState", "lead0.status")) & truthy(sig.on(grid, prefix, "radarState", "msgValid"))


def car_vouched(sig: Signals) -> np.ndarray:
  """Which of the car's recorded samples the car vouches for: the message valid, and its CAN valid."""
  return vouched(sig, "log", "carState")


def car_held(sig: Signals, grid: np.ndarray, column: str) -> np.ndarray:
  """A column of the car's recorded state at every step: the last sample the car vouches for, held."""
  return held(sig, grid, "log", "carState", column)


def observed(sig: Signals, grid: np.ndarray, prefix: str, t0: float, t1: float, until: int | None = None
             ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
  """Every valid message of the window in which the radar gives the range to a vehicle ahead: (the step it
  counts for, the range, the closing speed it gives, NaN where it gives none, when it was sent in ns). Each is
  an observation of its own: the nearest, the shortest time to reach the vehicle and the strongest braking
  needed are each taken over all of them, and need not come from the same one. The messages are those a window
  reads (see consumed), the same that two builds are held to have read alike: one before the window counts for
  its first step, one after the last step for that step, which is all that is left. until (ns): none sent after
  that moment, which is where what is judged ends.

  The step is where an observation is counted, not when it was made. What else is asked of that moment (how
  fast the truck was) is asked of the moment it was sent, and not of the step, which lies up to a step later."""
  t, room = sig.raw(prefix, "radarState", "lead0.dRel")
  _, status = sig.raw(prefix, "radarState", "lead0.status")
  _, closing = sig.raw(prefix, "radarState", "lead0.vRel")
  none = np.zeros(0)
  if len(t) == 0 or len(grid) == 0 or not len(t) == len(room) == len(status):
    return np.zeros(0, dtype=int), none, none, np.zeros(0, dtype=np.int64)
  closing = -closing if len(closing) == len(t) else np.full(len(t), NAN)
  hit = np.flatnonzero(truthy(status) & vouched(sig, prefix, "radarState") & np.isfinite(room) & consumed(sig, prefix, "radarState", t0, t1)
                       & (ns(t) <= (until if until is not None else np.iinfo(np.int64).max)))
  sent = ns(t[hit])
  step = np.clip(np.searchsorted(ns(grid), sent, side="left"), 0, len(grid) - 1)
  return step, room[hit], closing[hit], sent


def nearest(sig: Signals, grid: np.ndarray, prefix: str, t0: float, t1: float) -> tuple[np.ndarray, np.ndarray]:
  """(the shortest range to the vehicle ahead among the observations of each step, the closing speed that
  observation gave); NaN where there is none (see observed)."""
  out, speed = np.full(len(grid), NAN), np.full(len(grid), NAN)
  step, room, closing, _ = observed(sig, grid, prefix, t0, t1)
  for i in np.argsort(-room, kind="stable"):  # (the nearest last, so it is the one that stays)
    out[step[i]], speed[step[i]] = room[i], closing[i]
  return out, speed


def native_runs(t: np.ndarray, mask: np.ndarray) -> list[tuple[int, int | None]]:
  """The stretches over which a source's own samples say a thing: (the time of the first sample that says it, the
  time of the first sample after it that does not), in ns; None for a stretch the source never ends. A stretch
  is as long as the source says, from the sample that begins it to the sample that ends it, wherever the steps
  of the comparison fall."""
  sent = ns(t)
  return [(int(sent[a]), int(sent[b]) if b < len(sent) else None) for a, b in runs(np.asarray(mask, dtype=bool))]


def summed(values) -> float:
  """The sum of some numbers, rounded once: not one number after another, each sum rounded as it goes. (Where the
  numbers have run out of the range of numbers, what adding them one after another comes to.)"""
  values = [float(x) for x in values]
  try:
    return math.fsum(values)
  except (OverflowError, ValueError):
    with np.errstate(all="ignore"):
      return float(np.sum(np.asarray(values, dtype=float)))


def running(values) -> np.ndarray:
  """The sums of the first one, two, three ... of some numbers, each rounded once (see summed): what is kept from
  one to the next is the sum so far without any rounding, in as many parts as it takes."""
  values = [float(x) for x in values]
  out = np.zeros(len(values))
  parts: list[float] = []
  try:
    for n, x in enumerate(values):
      kept = 0
      for y in parts:
        if abs(x) < abs(y):
          x, y = y, x
        high = x + y
        low = y - (high - x)
        if low:
          parts[kept] = low
          kept += 1
        x = high
      parts[kept:] = [x]
      out[n] = math.fsum(parts)
  except (OverflowError, ValueError):
    with np.errstate(all="ignore"):
      return np.cumsum(np.asarray(values, dtype=float))
  return out


def step_of(grid: np.ndarray, at: int) -> int:
  """The first step at or after a moment (ns), which is the first that knows of it; the last step for a moment
  after it and inside the window, which is all of the window that is left."""
  return int(min(max(np.searchsorted(ns(grid), at, side="left"), 0), len(grid) - 1))


def make_grid(t0: float, t1: float) -> np.ndarray:
  """The steps of the comparison: from the window's start, every DT, none after its end. A window that is
  not a whole number of steps long ends up to one step after the last of them; nothing is read from after it."""
  first, last = ns_of(t0), ns_of(t1)
  steps = max((last - first) // STEP_NS, 0)  # whole steps that fit: a window that ends a nanosecond before a step does not have it
  return (first + np.arange(steps + 1, dtype=np.int64) * STEP_NS) / 1e9


class Timeline:
  """The moments of a window at which what its sources say can change: the window's first moment, every step of
  the comparison, and every sample of the sources read together, each at its own time, in whole nanoseconds.

  A step holds the last sample before it, so what lies between two steps is on no step. A stretch that begins a
  millisecond after one step and ends two after another is three longer than the steps it covers; what the car
  travels at a speed it said between two steps is travel; and a message that is not valid, followed by a valid
  one before the next step, was not valid all the same. So whatever is counted in time is counted here and not
  in steps. Between two marks nothing changes: what holds at a mark holds to the next one (from the last, to the
  window's end), and a stretch lasts from the mark that begins it to the first mark that ends it, wherever the
  steps fall.

  A stretch still going at the window's last mark has no mark that ends it. What is known of it ends with the
  window, and that is how long it is where time has to be shown (the truck sat in its lane for so long). Where a
  stretch is held to a longest time it may last (`through`), it is also not shorter than the steps make it: it is
  in force at every step from the first that holds it to the window's last, nothing says that it ended, and it
  counts for each of those steps in full, the last one included. An outage is not shorter for running out of
  the window.

  held() and Signals.on() give a series at the marks as they give it at the steps: pass `t` for their grid.
  `steps` are the places of the steps among the marks, so what is worked out at the marks is known at each step."""

  def __init__(self, t0: float, t1: float, grid: np.ndarray, *times: np.ndarray):
    first, last = ns_of(t0), ns_of(t1)
    steps = ns(grid) if len(grid) else np.zeros(0, dtype=np.int64)
    own = [ns(t[np.isfinite(t)]) for t in times if len(t)]
    self.ns = np.unique(np.concatenate(([first], steps, *(sent[(sent > first) & (sent <= last)] for sent in own))).astype(np.int64))
    self.t = self.ns / 1e9
    self.end = max(last, int(self.ns[-1]))
    self.steps = np.searchsorted(self.ns, steps)
    self._step_ns = steps

  def stretches(self, mask: np.ndarray, cuts: np.ndarray | None = None) -> list[tuple[int, int | None]]:
    """(when it begins, when it ends) of every stretch over which the mask holds, in ns: from the first mark
    that has it to the first after it that does not. None for one still going at the window's last mark.

    cuts: marks at which a stretch ends and another begins, though the mask holds on both sides. A mark holds
    the last sample of its time. Where a source has two samples of one time and the first says a thing ended,
    it ended, and what the second says began again at that same moment: two stretches, neither longer for the
    other (see marks_of)."""
    found = []
    for a, b in runs(np.asarray(mask, dtype=bool)):
      inside = [] if cuts is None else [int(c) for c in a + 1 + np.flatnonzero(cuts[a + 1:b])]
      edges = [a, *inside, b]
      found.extend((int(self.ns[x]), int(self.ns[y]) if y < len(self.ns) else None) for x, y in itertools.pairwise(edges))
    return found

  def marks_of(self, sent: np.ndarray) -> np.ndarray:
    """The marks at which samples were sent (their times in ns): True at each mark that is the time of one of them.
    A sample of before the window, or after it, is at no mark."""
    out = np.zeros(len(self.ns), dtype=bool)
    sent = np.asarray(sent, dtype=np.int64)
    place = np.clip(np.searchsorted(self.ns, sent), 0, len(self.ns) - 1)
    out[place[self.ns[place] == sent]] = True
    return out

  def longest(self, mask: np.ndarray, through: bool = False, cuts: np.ndarray | None = None) -> float:
    """The longest stretch over which the mask holds, in seconds: 0.0 where it never does. through: one still
    going at the window's last mark is not shorter than its steps (see above). cuts: see stretches."""
    longest = 0
    for begins, ends in self.stretches(mask, cuts):
      lasted = (self.end if ends is None else ends) - begins
      if ends is None and through:
        held_by = self._step_ns[self._step_ns >= begins]  # the steps that hold it, each for a whole step
        lasted = max(lasted, len(held_by) * STEP_NS)
      longest = max(longest, lasted)
    return longest / 1e9


def timeline(sig: Signals, t0: float, t1: float, grid: np.ndarray, *sources: tuple[str, str]) -> Timeline:
  """The timeline of a window over these series (prefix, name): see Timeline."""
  return Timeline(t0, t1, grid, *(sig.raw(prefix, name, "t")[0] for prefix, name in sources))


def truthy(values: np.ndarray) -> np.ndarray:
  return np.nan_to_num(values, nan=0.0) > 0.5


def difference(c, b) -> np.ndarray:
  """c - b where both are numbers, and NaN where either is not. Nothing is subtracted from a value that is not a
  number: what is no measurement has no difference to anything, and that is what the frames lost count."""
  c, b = np.asarray(c, dtype=float), np.asarray(b, dtype=float)
  out = np.full(np.broadcast_shapes(c.shape, b.shape), NAN)
  np.subtract(c, b, out=out, where=np.isfinite(c) & np.isfinite(b))
  return out


# No speed is this large. A value beyond it is what a measurement that was no number has come to on the way here
# (an infinite sample, taken as the largest number there is), and nothing is worked out from it.
NO_SPEED = 1e150


def braking_for(closings: np.ndarray, rooms: np.ndarray) -> np.ndarray:
  """The braking that stops within the room there is, v^2 / 2d, with the room no smaller than 0.1 m. For a closing
  speed that is no speed the answer is said outright: more braking than any number, which is infinite. Squared,
  such a value is beyond what a number holds; it is not squared."""
  beyond = np.abs(closings) > NO_SPEED
  return np.where(beyond, np.inf, np.where(beyond, 0.0, closings) ** 2 / 2.0 / np.maximum(rooms, 0.1))


def read_differently(b: np.ndarray, c: np.ndarray, tolerance: float) -> bool:
  """Whether two reads of one thing differ: a number in one where the other has none, values that are not numbers
  of different kinds (NaN, infinity one way or the other), or numbers further apart than the tolerance. The
  numbers are compared with each other, and what is not a number with what is not a number, as it stands."""
  b, c = np.asarray(b, dtype=float), np.asarray(c, dtype=float)
  is_b, is_c = np.isfinite(b), np.isfinite(c)
  if not np.array_equal(is_b, is_c) or not np.array_equal(b[~is_b], c[~is_c], equal_nan=True):
    return True
  return bool(np.abs(b[is_b] - c[is_c]).max(initial=0.0) > tolerance)


def moving(speed: np.ndarray) -> np.ndarray:
  """Where the truck moves, by the speed the car said: everywhere but where it said it stands (at or under
  0.1 m/s). A speed that is not a number does not say that it stands. Steering that is away while the truck
  moves is not excused, and an outage not cut in two, by a message that gives no speed."""
  return ~(np.isfinite(speed) & (speed <= 0.1))


def longest_run(mask: np.ndarray) -> float:
  """Longest run of True, in seconds."""
  if not mask.any():
    return 0.0
  padded = np.concatenate(([False], mask, [False])).astype(int)
  edges = np.flatnonzero(np.diff(padded))
  return float((edges[1::2] - edges[::2]).max() * DT)


def share(mask: np.ndarray, of: np.ndarray) -> float:
  total = int(of.sum())
  return float((mask & of).sum() / total) if total else NAN


def first_sustained(mask: np.ndarray, hold_s: float) -> int | None:
  need = max(int(round(hold_s * GRID_HZ)), 1)
  run = 0
  for i, value in enumerate(mask):
    run = run + 1 if value else 0
    if run >= need:
      return i - need + 1
  return None


def stats(diff: np.ndarray, mask: np.ndarray) -> dict[str, float]:
  """Of the frames in the mask. A few frames are measured like many: a short burst is still a request."""
  values = diff[mask & np.isfinite(diff)]
  if len(values) == 0:
    return {"median": NAN, "mean": NAN, "p95abs": NAN}
  return {"median": float(np.median(values)), "mean": float(np.mean(values)), "p95abs": float(np.percentile(np.abs(values), 95))}


def wire_on(sig: Signals, grid: np.ndarray, prefix: str, name: str) -> np.ndarray:
  """The request of a wire signal is in force: its enable field holds the value defined as on. Off, a value
  the profile does not define, and no frame at all are all not on."""
  return sig.on(grid, prefix, f"wire/{name}", "enable") == 1.0


def delivered(sig: Signals, grid: np.ndarray, prefix: str) -> tuple[np.ndarray, np.ndarray]:
  """The acceleration the car was asked for on the wire, and whether that request was in force. It is what is
  left of the controller's request after the car port has shaped it, and zero while nothing is in force."""
  on = wire_on(sig, grid, prefix, "accel")
  return np.where(on, np.nan_to_num(sig.on(grid, prefix, "wire/accel", "cmd")), 0.0), on


def runs(mask: np.ndarray) -> list[tuple[int, int]]:
  """(first index, index past the last) of every run of True."""
  padded = np.concatenate(([False], mask, [False])).astype(int)
  edges = np.flatnonzero(np.diff(padded))
  return list(zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True))


def episodes(mask: np.ndarray, hold_s: float, gap_s: float) -> list[tuple[int, int]]:
  """Runs of True that last hold_s, with runs closer together than gap_s joined into one."""
  need = max(int(round(hold_s * GRID_HZ)), 1)
  gap = int(round(gap_s * GRID_HZ))
  out: list[tuple[int, int]] = []
  for start, stop in runs(mask):
    if stop - start < need:
      continue
    if out and start - out[-1][1] < gap:
      out[-1] = (out[-1][0], stop)
    else:
      out.append((start, stop))
  return out


def brakings(sig: Signals, prefix: str, grid: np.ndarray, end: int, until: int) -> list[tuple[int, int]]:
  """The brakings a build asked for up to the moment `until` (ns), as (first step, step past the last) of the
  steps up to `end`: a request in force at or below ONSET_ACCEL that holds for ONSET_HOLD_S, with brakings
  closer together than BRAKE_GAP_S taken as one.

  How long a request held, and how long it was let go, is measured between the frames themselves, from the first
  that says so to the first that does not, before anything is put on the steps: 249 ms of braking fill 25 steps
  as 250 ms do, and they are not a quarter of a second. And it held no longer than to `until`, the moment the
  judged part ends at (the window's end, the moment of rest, the takeover): a request in force at the last
  step is not credited with the step after it, which is not part of what is judged, whatever was sent there."""
  t, enable = sig.raw(prefix, "wire/accel", "enable")
  _, cmd = sig.raw(prefix, "wire/accel", "cmd")
  if len(t) == 0 or len(grid) == 0 or not len(t) == len(enable) == len(cmd):
    return []
  steps = ns(grid)
  first, last = int(steps[0]), int(until)
  out: list[tuple[int, int, bool]] = []
  for a, b in native_runs(t, (enable == 1.0) & (np.nan_to_num(cmd) <= ONSET_ACCEL)):
    # (still held at the moment the part ends: let go by no frame up to it. One let go by a frame of exactly
    # that moment is let go there, and the last step is one it is not braking at.)
    held = b is None or b > last
    a, b = max(a, first), last if held else b
    if b - a < ns_of(ONSET_HOLD_S):
      continue
    if out and a - out[-1][1] < ns_of(BRAKE_GAP_S):
      out[-1] = (out[-1][0], b, held)
    else:
      out.append((a, b, held))
  # (a braking still held at the moment the part ends is held at its last step, which is the one that knows of it)
  # (and one let go at any moment up to there is not: the last step stands for what is left of the part, the
  # moment after it that the window ends at included, and it is a step the build is not braking through)
  to_step = lambda at: int(min(np.searchsorted(steps, at, side="left"), end))  # noqa: E731
  return [(to_step(a), end + 1 if held else to_step(b)) for a, b, held in out]


class Scene:
  """The logged side of a scenario on the grid: what the truck, the driver and the recording build did."""

  def __init__(self, sig: Signals, scenario: Mapping):
    t0, t1 = window_of(scenario)
    self.scenario = scenario
    self.grid = grid = make_grid(t0, t1)
    # What a step holds of the car is the last of its samples the car vouches for: one that is not valid is no
    # measurement of its speed, its wheel or its pedals, at a step as little as at an event (see below).
    self.v = np.nan_to_num(car_held(sig, grid, "vEgo"))
    self.a = np.nan_to_num(car_held(sig, grid, "aEgo"))
    self.wheel = np.nan_to_num(car_held(sig, grid, "steeringAngleDeg"))
    self.brake = truthy(car_held(sig, grid, "brakePressed"))
    self.pressed = truthy(car_held(sig, grid, "steeringPressed"))
    self.moving = moving(car_held(sig, grid, "vEgo"))
    # what the recording build had on the wire, and the engagement it ran with
    self.logged_request, self.logged_on = delivered(sig, grid, "log")
    self.logged_lat = truthy(held(sig, grid, "log", "carControl", "latActive"))

    # Where the recorded truck came to rest. The manifest may name the moment, and it is taken only where the
    # recording agrees with it: a moment outside the window, or one at which the truck is still driving, would
    # put the end of the approach where there is none and leave out everything the driver did after it. Such a
    # moment is a problem of the scenario (see validity), and the recording is read as if it were not given.
    self.problems: list[str] = []
    # What happened when is said by the car's own samples at their own times, and only then put on the steps:
    # those of the window, and the one in force when it begins. A step holds the last sample before it, so the
    # steps alone miss what lies between two of them and what follows the last one inside the window.
    # (the samples a window reads: see consumed. Where the one in force when the window begins is not valid, the
    # last valid one before it is read as well. It is what the first step holds, of the brake as of the speed, and
    # an event is told by it like by any other: a press it says is on is on when the window begins, though the
    # sample at the window's start is not valid and the next valid one says the brake is let go. What the sample
    # that is not valid says in between is kept beside it, as everywhere: see _between.)
    car_t, car_v = sig.raw("log", "carState", "vEgo")
    kept = consumed(sig, "log", "carState", t0, t1) if len(car_t) else np.zeros(0, dtype=bool)
    car_ns, car_v = ns(car_t[kept]), np.nan_to_num(car_v[kept])
    _, car_pressed = sig.raw("log", "carState", "brakePressed")
    car_pressed = truthy(car_pressed[kept]) if len(car_pressed) == len(kept) else np.zeros(len(car_ns), dtype=bool)
    # An event is read from the samples the car vouches for, and from those alone: one that is not valid neither
    # says that something happened nor that it went on. What it says is not passed over either. Where one that
    # lies between the two vouched samples an event falls between says the event had happened already (the
    # truck at rest, the brake pressed, the brake let go), when it happened is not known (see _between).
    sound = np.ones(len(car_ns), dtype=bool)
    for column in ("msgValid", "canValid"):
      _, flag = sig.raw("log", "carState", column)
      if len(flag) == len(kept):
        sound &= truthy(flag[kept])
    vouched_at = np.flatnonzero(sound)
    every_v, every_pressed = car_v, car_pressed
    car_ns, car_v, car_pressed = car_ns[vouched_at], car_v[vouched_at], car_pressed[vouched_at]
    self._car = (car_ns, vouched_at, len(sound))
    self._window_end = ns_of(t1)
    # How fast the car said the truck was, by every sample it vouches for up to the window's end, those from before
    # the window included: a moment before the window is asked of them like any other (speed_at).
    all_t, all_v = sig.raw("log", "carState", "vEgo")
    said_by = car_vouched(sig) & (ns(all_t) <= ns_of(t1)) if len(all_v) == len(all_t) and len(all_t) else np.zeros(len(all_t), dtype=bool)
    self._spoken = (ns(all_t[said_by]), all_v[said_by]) if said_by.any() else (np.zeros(0, dtype=np.int64), np.zeros(0))
    # The presses of the brake while the truck moves, as the car's own samples of the window say them: (the first
    # sample with it pressed, the first after it without), as places among those samples. A place and not a
    # time: two samples may carry one time, and it is the sample itself an event rests on.
    self.presses = runs(car_pressed & (car_v >= REST_SPEED))
    self.presses_ns = [(int(car_ns[a]), int(car_ns[b]) if b < len(car_ns) else None) for a, b in self.presses]
    first_ns = int(ns(grid[0]))
    # A moment the manifest names is that moment, and what the car said last at it: not the nearest step, which
    # may lie after it and hold what the car said later.
    in_force_at = lambda moment: int(np.searchsorted(car_ns, moment, side="right")) - 1  # noqa: E731
    named_rest = None
    self.rest = self._index(scenario.get("rest_t"))
    self.rest_ns: int | None = None
    resting = None  # (the car's sample the truck came to rest at)
    if scenario.get("rest_t") is not None:
      at = in_force_at(ns_of(float(scenario["rest_t"]))) if self.rest is not None else -1
      if self.rest is None:
        self.problems.append("rest_t is outside the window")
      elif at < 0 or car_v[at] >= REST_SPEED:
        self.problems.append(f"rest_t names a moment at which the recorded truck is not at rest ({car_v[at] if at >= 0 else NAN:.1f} m/s)")
        self.rest = None
      else:
        # The truck came to rest when it did, not when the manifest looks at it standing: a moment later in
        # the same stop is that stop, and it is its first moment that the approach ends at and the radar is
        # asked for the vehicle ahead at. Named later, everything between the two would count as approach, and
        # the radar would be read at a moment of the manifest's choosing. (Where the truck finally stands is
        # still the named moment's: a gap the manifest gives is the gap there, see below.)
        named_rest = self.rest
        while at > 0 and car_v[at - 1] < REST_SPEED:
          at -= 1
        resting = at
    if self.rest is None and len(car_ns):
      was_moving = np.maximum.accumulate(car_v) > 2.0
      found = np.flatnonzero((car_v < REST_SPEED) & was_moving)
      resting = int(found[0]) if len(found) else None
    # The moment the car itself says it came to rest, and the first step that knows of it. Between that moment
    # and the step other sources go on speaking: what was in force when the truck came to rest is what was in
    # force at this moment, not what a step two milliseconds later holds. A rest after the last step and inside
    # the window is a rest of the window.
    if resting is not None:
      self.rest_ns = max(int(car_ns[resting]), first_ns)
      self.rest = step_of(grid, self.rest_ns)
      if self._between(resting, every_v < REST_SPEED):
        self.problems.append("the car's message the recorded truck came to rest by is not valid: when it came to rest is not known")
    # when the recorded truck moved off again after it
    self.depart = None
    depart_ns = None
    if resting is not None:
      # (by a message the car vouches for: one that is not valid does not say the truck moved off, and what a
      # build does while the recorded truck stands is not cut short by it)
      moving_again = np.flatnonzero(car_v[resting:] > REST_SPEED)
      # (the first step at or after the moment it moved off, which may be none of the window's: every step
      # before that moment is one the recorded truck stands at, the last of the window included)
      if len(moving_again):
        depart_ns = int(car_ns[resting + int(moving_again[0])])
        self.depart = max(int(np.searchsorted(ns(grid), depart_ns, side="left")), int(self.rest or 0) + 1)
      else:
        self.depart = len(grid)
    # Where the driver took over braking. A short press the system resumed after is a blip, and the approach
    # that follows it is still judged. Anything else is the takeover: a press longer than BLIP_MAX_S is the
    # driver braking even when the system comes back afterwards, and a request that is in force again for
    # less than RESUME_S is not the system resuming.
    # A takeover the manifest names has to be a moment of the window, before the truck is at rest. One that
    # is not stands for nothing, and the driver's braking is then taken from the recording, never dropped.
    self.takeover = self._index(scenario.get("takeover_t"))
    self.takeover_ns: int | None = None
    if scenario.get("takeover_t") is not None:
      named = ns_of(float(scenario["takeover_t"])) if self.takeover is not None else 0
      now = in_force_at(named)
      if self.takeover is None:
        self.problems.append("takeover_t is outside the window")
      elif self.rest_ns is not None and named > self.rest_ns:  # (by the moments themselves: one step may hold both)
        self.problems.append("takeover_t is after the recorded truck came to rest")
        self.takeover = None
      elif now < 0 or car_v[now] < REST_SPEED:
        # A press while the truck stands is the driver holding it, not stopping it. Named as the takeover it
        # would end what is judged at that step, and the gap to the vehicle ahead would not be followed for
        # as long as the recorded truck stands.
        self.problems.append("takeover_t names a moment at which the recorded truck is at rest: a press of the brake while it stands is no takeover")
        self.takeover = None
      elif not car_pressed[now]:
        # a takeover is the driver braking; a moment at which nobody brakes would end the approach early and
        # leave the rest of it, clearance included, unjudged
        self.problems.append("takeover_t names a moment at which the driver is not braking in the recording")
        self.takeover = None
      else:
        # And it is held to what a takeover read from the recording is held to: the press it names is longer
        # than BLIP_MAX_S, or the system does not resume after it. A short press the system resumed after is
        # a blip, and naming it would end the approach there and leave what the system did afterwards,
        # clearance included, unjudged.
        # (the press the car's own samples say is on at that moment, from its first sample to the first without:
        # two presses a step cannot tell apart are two)
        first, past = next((a, b) for a, b in runs(car_pressed) if a <= now < b)
        long, resumed, lasted = self._press(sig, first, past, every_pressed)
        if not long and resumed:
          self.problems.append(f"takeover_t names a press of the brake of {lasted:.2f} s after which the system resumed: "
                               + "that is not the driver taking over")
          self.takeover = None
      if self.takeover is not None:
        self.takeover_ns = named
    if self.takeover is None:
      # (down to the speed the truck is at rest below: a press in its last metre is the driver stopping it, and
      # a press while it stands is not)
      # (by every sample of the car and not only the one a step holds)
      # (and to the window's end: a press after its last step is in the window)
      # (and press by press as the car says them: each is as long as it was, and one let go for less than a
      # step is let go)
      for first, past in self.presses:
        if resting is not None and first > resting:
          break
        long, resumed, _ = self._press(sig, first, past, every_pressed & (every_v >= REST_SPEED))
        if long or not resumed:
          self.takeover_ns = max(int(car_ns[first]), first_ns)
          self.takeover = step_of(grid, self.takeover_ns)
          break

    # What the recorded truck has travelled since the window began, by the car's own vouched samples: each
    # stretch at the speed the car said last, from the sample that says it to the next, never backwards. The
    # steps are read off that. A speed held from step to step loses what the car said between two of them: a
    # truck that starts to creep 5 ms after a step has crept for those 5 ms as well.
    line = timeline(sig, t0, t1, grid, ("log", "carState"))
    said = np.maximum(np.nan_to_num(car_held(sig, line.t, "vEgo")), 0.0)
    self._along = (line.ns, np.concatenate(([0.0], np.cumsum(said[:-1] * (np.diff(line.ns) / 1e9)))), said)
    self._steps = line.steps
    travelled = self._along[1][line.steps]
    # The lowest speed the car said from each step to the next (from the last, to the window's end). A truck that
    # stood at some moment between two steps stood there, whatever speed the steps on either side hold.
    self.slowest = np.minimum.reduceat(said, line.steps) if len(grid) else np.zeros(0)
    # travel left to the recorded rest point, from every grid point
    total = None
    # (and, where the manifest names how far the truck still was from a point at the takeover: what the recorded
    # truck travels from each step to the moment of the takeover, and that distance)
    self.to_takeover: np.ndarray | None = None
    self.beyond_takeover: float | None = None
    # (and, where the room is reckoned back from a rest: the moment of it that is reckoned from)
    self.anchor_ns: int | None = None
    if self.rest is not None and self.rest_ns is not None:
      # To where the truck stood at the moment the manifest names, when it also gives the gap there; else to
      # where it was at the moment it came to rest, which is the moment the radar's gap is read at. A moment
      # and not the step that follows it: what the truck still travels from the one to the other is travel
      # towards what it stopped behind, and is taken off the room like any other.
      named = named_rest is not None and scenario.get("stop_gap_m") is not None
      self.anchor_ns = int(max(ns_of(float(scenario["rest_t"])), first_ns) if named else self.rest_ns)
      total = self.travelled_at(self.anchor_ns)
    elif self.takeover is not None and scenario.get("distance_at_takeover_m") is not None:
      # The distance is named for the moment of the takeover, and it is reckoned from that moment: not from the
      # step that stands for it, which lies after the moment where the takeover is between two steps and
      # before it where the takeover is after the window's last step. Where the truck was at that step is not
      # where it was when the driver took over, and what it travels from the one to the other is neither
      # left out of the distance nor counted twice.
      moment = int(self.takeover_ns) if self.takeover_ns is not None else int(ns(grid)[self.takeover])
      total = self.travelled_at(moment) + float(scenario["distance_at_takeover_m"])
      self.to_takeover = self.travel_to(moment)
      self.beyond_takeover = float(scenario["distance_at_takeover_m"])
    self.travelled = travelled
    self.total = total
    ends = [i for i in (self.takeover, self.rest) if i is not None]
    self.eval_end = min(ends) if ends else len(grid) - 1
    # (and the moment that step stands for: what is judged of the approach ends there and not a step later)
    moments = [m for m in (self.takeover_ns, self.rest_ns) if m is not None]
    self.eval_ns = min(moments) if moments else ns_of(t1)
    # Whether the approach was the system's: the recording build had a request in force at some moment of it,
    # by its own frames, before the moment it ends at (and at that moment, where the window ends there). A
    # request that only comes into force once the truck stands, in the step that holds both, is not one.
    t_wire, enable = sig.raw("log", "wire/accel", "enable")
    open_end = not moments
    # Where what is judged ends at the driver's takeover, nothing of the stop is judged after that moment, and the
    # approach is the window from its first moment up to it. A request counts where it was in force over some
    # part of that. With the takeover at the window's first moment there is no such part: a request in force
    # across that moment was in force before the window and after the takeover, and at no moment of an
    # approach that has none. The stop is then not one the system made in this window, whatever the build
    # asks for later in it. (Where what is judged ends at a rest it is not this: the truck standing behind what
    # it stopped at is judged for as long as it stands, see hold_end.)
    no_approach = self.takeover_ns is not None and self.eval_ns == self.takeover_ns and self.eval_ns <= first_ns
    self.system_approach = not no_approach and len(t_wire) > 0 and len(t_wire) == len(enable) and any(
      (a < self.eval_ns or (open_end and a == self.eval_ns)) and (b is None or b > first_ns) for a, b in native_runs(t_wire, enable == 1.0))
    # The gap to what the truck stopped behind is followed for as long as the recorded truck stands: a build
    # that lets go of the brake is still rolling when the recorded truck is at rest.
    self.hold_end = self.eval_end if self.takeover is not None or self.depart is None else max(self.depart - 1, self.eval_end)
    # (and the moment that ends at: when the recorded truck moved off, else the window's end. What a build has
    # travelled is measured to that moment and not to the step before or after it.)
    self.hold_ns = None if self.takeover is not None else depart_ns if depart_ns is not None else ns_of(t1)
    # (and the moment the recorded truck moved off after a rest the system came to, where it did in the window:
    # what is recorded after that is of no stop, see clearance_readings. A stop the driver took over ends at
    # the takeover, which every window has that has the stop.)
    self.moved_off_ns: int | None = depart_ns if self.takeover is None else None

    gap = scenario.get("stop_gap_m")
    # A stop behind a vehicle that the driver took over before the truck came to rest is judged to the takeover,
    # and by the radar as it showed the vehicle up to then. The radar's message at the later rest is of what
    # came after: the vehicle may have moved on, and a gap it left once the driver had stopped the truck is not
    # room the build had. It is not read, so it neither stands in for what the radar showed before nor makes
    # the stop one that cannot be judged. (A gap the manifest names is the manifest's word and is taken.)
    self.by_radar = bool(scenario.get("kind") == "stopped_lead" and gap is None and self.rest_ns is not None
                         and self.takeover_ns is not None and self.takeover_ns < self.rest_ns)
    if gap is None and self.rest is not None and not self.by_radar:
      # The radar's message in force at the moment the car came to rest (rest_ns), not the one a step holds: a
      # later message that reaches the step first says where the vehicle was after the truck had stopped, and
      # where the one in force at the stop is not valid it is that one the gap is not known from.
      t_radar, range_radar = sig.raw("log", "radarState", "lead0.dRel")
      _, status_radar = sig.raw("log", "radarState", "lead0.status")
      _, valid_radar = sig.raw("log", "radarState", "msgValid")
      at = int(np.searchsorted(ns(t_radar), self.rest_ns, side="right")) - 1 if len(t_radar) and self.rest_ns is not None else -1
      whole = at >= 0 and len(status_radar) == len(valid_radar) == len(t_radar)
      shown = bool(whole and truthy(status_radar[at:at + 1])[0] and np.isfinite(range_radar[at]))
      measured = bool(shown and truthy(valid_radar[at:at + 1])[0])
      gap = float(range_radar[at]) if measured else None
      # The radar showing nothing at the one step the truck came to rest at does not say that nothing was
      # ahead: a vehicle it shows shortly before or after that step was there in between. What the gap was at
      # rest is then not known. None is made up for it, and the stop is not judged as one with open road
      # ahead either, which would leave contact and clearance unmeasured: it is a problem of the scenario.
      # (by the radar's own messages: one between two steps shows a vehicle as much as one a step holds)
      radar_ns = ns(t_radar) if whole else np.zeros(0, dtype=np.int64)
      around = (np.abs(radar_ns - int(self.rest_ns or 0)) <= ns_of(LEAD_LOST_S)) & in_force(t_radar, t0, t1) if whole else np.zeros(0, dtype=bool)
      near_seen = bool(whole and np.any(around & truthy(status_radar) & truthy(valid_radar) & np.isfinite(range_radar)))
      if gap is None and shown:
        # (and a vehicle it shows at that step in a message that is not valid is not a gap that was measured)
        self.problems.append("the recording's radar message at the step the truck came to rest is not valid: the gap it stopped at is not "
                             + "known (stop_gap_m names it)")
      elif whole and not truthy(valid_radar[at:at + 1])[0]:
        # (and neither is a message that is not valid one that shows the road open: it shows nothing)
        self.problems.append("the recording's radar message at the moment the truck came to rest is not valid: whether a vehicle was ahead "
                             + "is not known from it (stop_gap_m names the gap)")
      elif gap is None and near_seen:
        self.problems.append(f"the recording's radar shows no vehicle ahead at the step the truck came to rest and one within {LEAD_LOST_S:.0f} s "
                             + "of it: the gap it stopped at is not known (stop_gap_m names it)")
      elif gap is None and scenario.get("kind") == "stopped_lead":
        # A stop behind a vehicle is judged by the gap it ended with, however long before the stop the radar last
        # showed the vehicle. Where it shows none at the moment of rest that gap is not known, and nothing stands
        # in for it: not where the truck itself stood, which would have every such stop end at a gap of nothing,
        # whatever the gap was. What the radar did show on the way is still an observation of the vehicle and
        # is still measured (see stop_metrics).
        self.problems.append("the recording's radar shows no vehicle ahead at the moment the truck came to rest: the gap a stop behind a "
                             + "vehicle ended with is not known (stop_gap_m names it)")
    self.gap = gap
    at_rest = self.rest is not None and self.rest_ns is not None and not self.by_radar
    # A gap the manifest names (stop_gap_m) is a gap at a place: where the truck stood at a rest of the window, or
    # beyond the point it was still short of at the takeover (distance_at_takeover_m). The room is reckoned from
    # one of the two (total, above). Where the window has neither, the gap it names is a gap nowhere: no room is
    # reckoned from it, it is used for nothing, and it does not stand in for the radar. The stop is then held to
    # the radar's range where what is judged ends, as one with no gap named is.
    named_nowhere = scenario.get("stop_gap_m") is not None and self.total is None
    if scenario.get("kind") == "stopped_lead" and ((scenario.get("stop_gap_m") is None and not at_rest) or named_nowhere):
      # The same where what is judged does not end at a rest of the window: at the moment the driver took over, or
      # at the window's end (see stop_metrics). The gap it ends with is the radar's range in force at that moment,
      # in a message that is valid. Without one, how near the build would have come to the vehicle by then is not
      # measured. That is so whether or not the manifest says how far the truck still was from where it stood
      # (distance_at_takeover_m): that is a distance to a point on the road, by which the braking is judged. It
      # is not a gap to the vehicle, and a stop behind one is judged by that gap.
      ends_at = self.takeover_ns if self.takeover_ns is not None else ns_of(t1)
      t_radar, range_radar = sig.raw("log", "radarState", "lead0.dRel")
      _, status_radar = sig.raw("log", "radarState", "lead0.status")
      at = int(np.searchsorted(ns(t_radar), ends_at, side="right")) - 1 if len(t_radar) else -1
      measured = bool(at >= 0 and len(status_radar) == len(range_radar) == len(t_radar) and truthy(status_radar[at:at + 1])[0]
                      and vouched(sig, "log", "radarState")[at] and np.isfinite(range_radar[at]))
      if not measured:
        self.problems.append("the recording's radar gives no valid range to a vehicle ahead at the moment "
                             + ("the driver took over" if self.takeover_ns is not None else "the window ends")
                             + ": the gap what is judged of a stop behind a vehicle ends with is not known"
                             + (" (stop_gap_m names a gap where the truck came to rest, or with distance_at_takeover_m at the takeover: "
                                + "the window has neither, and the gap it names is not used)" if named_nowhere else ""))

  def travelled_at(self, moment: int) -> float:
    """What the recorded truck had travelled since the window began at a moment of it (ns), by the car's own
    vouched samples: each stretch at the speed it said last, never backwards."""
    marks, along, said = self._along
    moment = min(max(int(moment), int(marks[0])), self._window_end)
    at = int(np.searchsorted(marks, moment, side="right")) - 1
    return float(along[at] + said[at] * (moment - int(marks[at])) / 1e9)

  def travel_to(self, moment: int, once: bool = False) -> np.ndarray:
    """What the recorded truck travels from each step to a moment of the window (ns), by the car's own vouched
    samples: each stretch at the speed the car said last. Below zero at a step after the moment.

    Summed outwards from the moment, stretch by stretch, and not taken as the difference of two sums since the
    window began: at a step that is the moment it is exactly nothing, and near the moment it is as exact as
    the few stretches it is made of. The difference of two long sums is neither. A distance the manifest
    names from that moment is then the distance it names there, and not that distance put on ninety metres
    of travel and taken off again, which comes back a few parts in 10^15 more or less.

    The stretches are added one after another, each sum rounded as it goes: that is how the room at a takeover
    the manifest names a distance for is reckoned, and the braking judged by it is left as it was. With `once`
    each of these sums is rounded once instead (running), as from_to rounds the same stretches: a truck that
    creeps at 0.0625 m/s for a second has travelled 0.0625 m, and not that with what a hundred roundings left
    of it. That is how a gap is reckoned from a rest (stop_metrics), and with it this and from_to are the same
    number to the last digit."""
    marks, _, said = self._along
    moment = min(max(int(moment), int(marks[0])), self._window_end)
    at = int(np.searchsorted(marks, moment, side="right")) - 1
    stretch = said[:-1] * (np.diff(marks) / 1e9)  # (from each mark to the next: the speed said last, for as long as it was)
    out = np.zeros(len(marks))
    if once:
      # (to the moment from the mark before it, and from every mark before that)
      out[:at + 1] = running([float(said[at]) * ((moment - int(marks[at])) / 1e9), *stretch[:at][::-1].tolist()])[::-1]
      if at + 1 < len(marks):
        # (and back to the moment from the mark after it, and from every mark after that)
        out[at + 1:] = -running([float(said[at]) * ((int(marks[at + 1]) - moment) / 1e9), *stretch[at + 1:].tolist()])
      return out[self._steps]
    out[:at + 1] = np.cumsum(np.concatenate(([said[at] * (moment - int(marks[at])) / 1e9], stretch[:at][::-1])))[::-1]
    if at + 1 < len(marks):
      out[at + 1:] = -np.cumsum(np.concatenate(([said[at] * (int(marks[at + 1]) - moment) / 1e9], stretch[at + 1:])))
    return out[self._steps]

  def room_from(self, moment: int, to: int) -> float:
    """What the recorded truck still travels from a moment of the window to another (ns): below zero where the
    first is the later one. The stretches between the two, summed by themselves (from_to)."""
    return self.from_to(moment, to) - self.from_to(to, moment)

  def from_to(self, since: int, upto: int) -> float:
    """What the recorded truck travels from one moment of the window to a later one (ns), by the car's own vouched
    samples: each stretch at the speed the car said last. Nothing where the second is not after the first.

    The stretches between the two moments, summed by themselves (and exactly rounded), not the difference of two
    sums since the window began (covered): see travel_to."""
    marks, _, said = self._along
    since, upto = (min(max(int(m), int(marks[0])), self._window_end) for m in (since, upto))
    if upto <= since:
      return 0.0
    first, last = (int(np.searchsorted(marks, m, side="right")) - 1 for m in (since, upto))
    # (each stretch is the speed said last, for as long as it was in seconds: the same number wherever it is used)
    if first == last:
      return float(said[first]) * ((upto - since) / 1e9)
    whole = said[first + 1:last] * (np.diff(marks[first + 1:last + 1]) / 1e9)  # (from each mark between them to the next)
    return summed([float(said[first]) * ((int(marks[first + 1]) - since) / 1e9), *whole.tolist(), float(said[last]) * ((upto - int(marks[last])) / 1e9)])

  def speed_at(self, moments) -> np.ndarray:
    """How fast the recorded truck was at each of these moments (ns): what the car said last at that moment, by its
    own vouched samples, and not what a step at or after the moment holds, which may be a later sample. A moment
    is asked as it is, one before the window too: it is not moved to the window's first step, where the truck
    may be slower. (As everywhere a speed is travelled at: never below zero.)

    NaN where it is not known: the car had said nothing yet, what it said is no number, or it said it more than
    MAX_GAP_S before the moment. A speed that is not known is not a speed of zero: nothing is judged as if the
    truck had stood there, and nothing is left out as if it had (see validity)."""
    sent, said = self._spoken
    moments = np.asarray(moments, dtype=np.int64)
    if len(sent) == 0:
      return np.full(moments.shape, NAN)
    at = np.searchsorted(sent, moments, side="right") - 1
    k = np.clip(at, 0, len(sent) - 1)
    known = (at >= 0) & (moments - sent[k] <= ns_of(MAX_GAP_S)) & np.isfinite(said[k])
    return np.where(known, np.maximum(np.where(known, said[k], 0.0), 0.0), NAN)

  def slowest_in(self, since: int, upto: int) -> float:
    """The lowest speed the car said from one moment of the window up to another (ns): what was in force at the
    first, and every vouched sample after it and before the second. From a step to the next it is what
    `slowest` has for that step. A sample at the second moment, or after it, is of what came then."""
    marks, _, said = self._along
    first = max(int(np.searchsorted(marks, int(since), side="right")) - 1, 0)
    past = max(int(np.searchsorted(marks, int(upto), side="left")), first + 1)
    return float(said[first:past].min())

  def covered(self, since: int, upto: int) -> float:
    """What the recorded truck travelled between two moments (ns), by the car's own vouched samples: each
    stretch at the speed it said last, never backwards. Nothing where the second is not after the first."""
    return max(self.travelled_at(upto) - self.travelled_at(since), 0.0) if upto > since else 0.0

  def forward(self, since: int, upto: int, faster_by: float) -> float:
    """What a build that is `faster_by` m/s faster than the recorded truck travels between two moments (ns), by
    the car's own vouched samples: stretch by stretch at the speed the car said last, each from its own length,
    and never backwards.

    It is no difference of two totals. What the truck has travelled since the window began is tens of metres,
    and the difference of two such sums over a few nanoseconds is what was rounded off them: a build that stands
    while the truck does 0.5 m/s would have moved by that, forward or back. Here it has not moved: each stretch
    is one product of its own length, none is below zero, and their sum is not."""
    marks, _, said = self._along
    since, upto = int(since), int(upto)
    if upto <= since or not len(marks):
      return 0.0
    total = 0.0
    place = max(int(np.searchsorted(marks, since, side="right")) - 1, 0)
    while place < len(marks) and int(marks[place]) < upto:
      begins = max(int(marks[place]), since)
      ends = min(int(marks[place + 1]), upto) if place + 1 < len(marks) else upto
      if ends > begins:
        total += max(float(said[place]) + faster_by, 0.0) * ((ends - begins) / 1e9)
      place += 1
    return total

  def _between(self, place: int, says: np.ndarray) -> bool:
    """Whether a sample of the car that is not vouched for, lying between the vouched sample at `place` and the
    one before it, says what `says` marks (over every sample of the window, vouched or not)."""
    _, vouched, every = self._car
    lo = int(vouched[place - 1]) + 1 if place > 0 else 0
    hi = int(vouched[place]) if place < len(vouched) else every
    return bool(np.any(says[lo:hi]))

  def _press(self, sig: Signals, first: int, past: int, pressed: np.ndarray) -> tuple[bool, bool, float]:
    """(whether a press lasted longer than BLIP_MAX_S, whether the recorded system resumed after it for
    RESUME_S before the truck came to rest, how long it lasted in s).

    Both by the sources' own samples. A press lasts from the car's first sample with the brake pressed (first)
    to its first without (past; the window's end where it has none), and the request is in force again from
    the first frame that says so to the first that does not, or to the moment the car came to rest (the
    window's end where it does not). The steps round both: a press from 6.001 s to 7.005 s covers a hundred
    steps and is longer than a second. first and past are places among the samples the car vouches for;
    pressed: what every sample of the window says, vouched or not, by which a sample that is not vouched for
    and says the press had begun or ended already leaves how long it was not known."""
    car_ns = self._car[0]
    w1 = self._window_end
    began, ended = int(car_ns[first]), int(car_ns[past]) if past < len(car_ns) else None
    problem = "a message of the car that a press of the brake begins or ends by is not valid: how long the driver braked is not known"
    if (self._between(first, pressed) or (past < len(car_ns) and self._between(past, ~pressed))) and problem not in self.problems:
      self.problems.append(problem)
    limit = self.rest_ns if self.rest_ns is not None else w1  # the step it rests at is not the system resuming
    lasted = (ended if ended is not None else w1) - began
    t_wire, enable = sig.raw("log", "wire/accel", "enable")
    resumed = False
    if ended is not None and len(t_wire):
      for a, b in native_runs(t_wire, enable == 1.0):
        on, off = max(a, ended), min(limit if b is None else b, limit)
        if off - on >= ns_of(RESUME_S):
          resumed = True
          break
    return lasted > ns_of(BLIP_MAX_S), resumed, lasted / 1e9

  def _index(self, t) -> int | None:
    """The first step that knows of a moment of the window; None for no moment or one outside the window."""
    if t is None:
      return None
    w0, w1 = window_of(self.scenario)
    return step_of(self.grid, ns_of(t)) if ns_of(w0) <= ns_of(t) <= ns_of(w1) else None


# series and columns every replay output has to hold through the whole window, finite
REQUIRED = {
  ("log", "carState"): ("vEgo", "aEgo", "steeringAngleDeg", "brakePressed", "canValid", "msgValid"),
  ("log", "carControl"): ("latActive", "longActive", "msgValid"),
  ("out", "carControl"): ("latActive", "longActive", "accel", "curvature", "msgValid"),
  ("out", "longitudinalPlan"): ("aTarget", "msgValid"),
  ("out", "radarState"): ("lead0.status", "msgValid"),
  ("out", "vehicleParameters"): ("angleOffsetDeg", "msgValid"),
}
WIRE_COLUMNS = ("enable", "cmd", "ok", "msgValid")
STEERING = ("angle", "torque")


def in_force(t: np.ndarray, t0: float, t1: float) -> np.ndarray:
  """The samples whose value holds at some moment of the window: those inside it, and the last one before it
  when the window does not start on a sample of its own."""
  t, t0, t1 = exact(t), float(exact(t0)), float(exact(t1))
  inside = (t >= t0) & (t <= t1)
  before = np.flatnonzero(t < t0)
  if len(before) and not (t == t0).any():
    inside[before[-1]] = True
  return inside


def series_problems(sig: Signals, prefix: str, name: str, columns: tuple[str, ...], t0: float, t1: float, *, held: bool = True) -> list[str]:
  """Why one series cannot be judged over the window: missing, cut short, frozen, not finite, not valid.

  held: what is read of the series is what its steps hold, the last valid message at each (see held()). That is
  so for everything but where the truck sat in its lane, which is read message by message and counts no moment
  whose message is not valid (recorded_metrics): nothing is held there, and a flag that says nothing is a moment
  not counted."""
  t0, t1 = float(exact(t0)), float(exact(t1))
  what = f"{prefix}/{name}"
  t, _ = sig.raw(prefix, name, "t")
  if len(t) == 0:
    return [f"{what} is missing"]
  if not np.isfinite(t).all() or np.any(np.diff(t) < 0):
    return [f"{what} has times that are not finite or not in order"]
  inside = (t >= t0) & (t <= t1)
  times = t[inside]
  if len(times) == 0:
    return [f"{what} has no sample in the window"]
  out = []
  if ns(times[0]) - ns_of(t0) > ns_of(EDGE_SLACK_S) or ns_of(t1) - ns(times[-1]) > ns_of(EDGE_SLACK_S):
    out.append(f"{what} does not cover the window (it runs from {times[0] - t0:.2f} s after the start to {t1 - times[-1]:.2f} s before the end)")
  if len(times) > 1 and np.diff(ns(times)).max() > ns_of(MAX_GAP_S):
    out.append(f"{what} stops for {np.diff(times).max():.2f} s inside the window")
  # the first frames of the window hold the last sample from before it, which has to be a recent one
  before = t[t < t0]
  if len(before) and times[0] > t0 and ns(times[0]) - ns(before[-1]) > ns_of(MAX_GAP_S):
    out.append(f"{what} starts the window on a sample that is {t0 - before[-1]:.2f} s old")
  # and it is held into the window like any sample of it: what it holds has to be a value too
  inside = in_force(t, t0, t1)
  # Every sample the window reads, and not only those in force in it. Where the one in force when the window
  # begins is not a measurement, the first steps hold the last before it that is (see held, consumed): that one
  # is read like any other, so what it says has to be a value, and it has to be a recent one.
  read = consumed(sig, prefix, name, t0, t1)
  sound = vouched(sig, prefix, name)
  first = np.flatnonzero(t <= t0)[-1:]  # (the one in force when the window begins: the last of its time)
  if len(first) and not sound[first[0]]:
    earlier = np.flatnonzero((t <= t0) & sound)
    if len(earlier) and ns_of(t0) - ns(t[earlier[-1]]) > ns_of(MAX_GAP_S):
      out.append(f"{what} starts the window on a measurement that is {t0 - t[earlier[-1]]:.2f} s old: the messages since are not valid")
  # A step holds the last measurement, and for no longer than a series may stop for. Messages that are sent and
  # are not valid leave it held exactly as messages that are not sent do: from one measurement to the next, and
  # from the last to the window's end, is held to the same MAX_GAP_S, whatever share of the window that is.
  # So is the time from the window's start to its first measurement, where no message before the window is one
  # either (the series begins with messages that are not valid, as a recording may at its start): nothing is
  # held there at all, and that is no better than a measurement that is old.
  if held and not out:
    measured = ns(t[read & sound])
    if len(measured):
      waits = np.diff(np.concatenate(([min(ns_of(t0), int(measured[0]))], measured, [max(ns_of(t1), int(measured[-1]))])))
      if waits.max() > ns_of(MAX_GAP_S):
        out.append(f"{what} has no valid message for {waits.max() / 1e9:.2f} s of the window: what its steps hold there is no measurement of then")
  for column in columns:
    _, values = sig.raw(prefix, name, column)
    if len(values) != len(t):
      out.append(f"{what} has no {column}")
    elif not np.isfinite(values[read]).all():
      out.append(f"{what}/{column} is not finite")
  for column, meaning in (("msgValid", "messages not valid"), ("canValid", "CAN not valid"), ("ok", "frames with a wrong length or checksum")):
    _, values = sig.raw(prefix, name, column)
    if len(values) != len(t):
      continue
    # A flag that is no number says nothing, and so not that its message is valid: it is counted with those that
    # are not, and is a value the window reads that is no value, whether or not the column is asked for by name.
    if not held and not np.isfinite(values[inside]).all():
      continue
    if not np.isfinite(values[read]).all() and f"{what}/{column} is not finite" not in out:
      out.append(f"{what}/{column} is not finite")
    good = np.isfinite(values[inside]) & (values[inside] > 0.5)
    if float(good.mean()) < MIN_OK_SHARE:
      out.append(f"{what} has {meaning} ({float((~good).mean()):.1%} of the window)")
  return out


RADAR_COLUMNS = ("lead0.status", "lead0.dRel", "lead0.vRel", "msgValid")
LANE_COLUMNS = ("laneLeftY", "laneRightY", "laneLeftProb", "laneRightProb", "msgValid")
LANE_DRIVER_COLUMNS = ("leftBlinker", "rightBlinker", "steeringPressed")


def recorded_inputs(scenario: Mapping) -> dict[tuple[str, str], tuple[str, ...]]:
  """What a scenario's limits read from the recording beyond the vehicle's own state, whichever build made it.

  The vehicle ahead: a stop behind one is measured on the recorded radar, and so is a stop at a light or a
  sign unless the manifest gives the gap. The lane lines: where the truck sat in its lane."""
  kind = scenario.get("kind")
  out: dict[tuple[str, str], tuple[str, ...]] = {}
  if kind == "stopped_lead" or (kind in ("red_light", "stop_sign") and scenario.get("stop_gap_m") is None):
    out[("log", "radarState")] = RADAR_COLUMNS
  if kind == "lane_keep":
    out[("log", "modelV2")] = LANE_COLUMNS
    # where the truck is held to its lane depends on what the driver did: a blinker or a hand on the wheel
    # that the recording does not have is not one that was off
    out[("log", "carState")] = LANE_DRIVER_COLUMNS
  return out


def validity(sig: Signals, scenario: Mapping, hidden: Mapping[str, float] | None = None) -> list[str]:
  """Reasons this replay output cannot be judged. Empty when it can.

  hidden: per wire signal, how far a command no step sees may lie outside the commands around it; the
  comparison gives what its own tolerances for this scenario come to (HIDDEN_COMMAND when nothing is given).

  Every metric below holds the last value of a series, so a series that stopped, started late or holds
  something that is not a number would be compared as if it were steady. None of that is a measurement, and
  a scenario with any of it is not judged."""
  t0, t1 = window_of(scenario)
  hidden = HIDDEN_COMMAND if hidden is None else hidden
  out = []
  needed = {key: tuple(columns) for key, columns in REQUIRED.items()}
  for key, columns in recorded_inputs(scenario).items():
    needed[key] = (*needed.get(key, ()), *(c for c in columns if c not in needed.get(key, ())))
  for (prefix, name), columns in needed.items():
    out += series_problems(sig, prefix, name, columns, t0, t1)
  scene = Scene(sig, scenario)
  out += scene.problems
  out += speed_problems(sig, scene)
  if not sig.flag("meta/wire_profile"):
    return [*out, "the car's brand has no wire profile, so what the build sends cannot be read"]

  def frames(prefix, name):
    t, _ = sig.raw(prefix, f"wire/{name}", "t")
    return bool(((t >= t0) & (t <= t1)).any())

  names = sig.wire_names()
  if not any(frames("log", name) for name in STEERING if name in names):
    out.append("the recording has no steering frames on the wire")
  for name in names:
    recorded, replayed = frames("log", name), frames("out", name)
    if recorded and not replayed:
      out.append(f"the recording has {name} frames on the wire and the replay sent none")
    for prefix, present in (("log", recorded), ("out", replayed)):
      t, enable = sig.raw(prefix, f"wire/{name}", "enable")
      if not present:
        # No frame in the window. The metrics hold the last frame from before it for as long as the window
        # runs: one that is not plainly off would count as a request in force throughout, measured nowhere.
        before = enable[t < t0] if len(enable) == len(t) else np.array([1.0] * int((t < t0).any()))
        if len(before) and before[-1] != 0.0:
          out.append(f"{prefix}/wire/{name} has no frame in the window and its last frame before it is not off: "
                     + "a request held from before the window is not a measurement")
        continue
      out += series_problems(sig, prefix, f"wire/{name}", WIRE_COLUMNS, t0, t1)
      if len(enable) == len(t) and np.any(~np.isin(enable[in_force(t, t0, t1)], (0.0, 1.0))):
        out.append(f"{prefix}/wire/{name} has an enable value the wire profile does not define")
      # A message its sender marked not valid is no evidence of a request: a frame in force in one is not
      # counted as steering or braking that was asked for, and not passed over either.
      _, sent_valid = sig.raw(prefix, f"wire/{name}", "msgValid")
      if len(enable) == len(t) == len(sent_valid):
        held = in_force(t, t0, t1)
        if np.any((enable[held] == 1.0) & ~(sent_valid[held] > 0.5)):
          out.append(f"{prefix}/wire/{name} has a request in force in a message its sender marked not valid")
      # (and a frame with a wrong length or checksum is not one the car would have taken: a request in force in
      # one is neither a request that was made nor one that was not)
      _, formed = sig.raw(prefix, f"wire/{name}", "ok")
      if len(enable) == len(t) == len(formed):
        held = in_force(t, t0, t1)
        if np.any((enable[held] == 1.0) & ~(formed[held] > 0.5)):
          out.append(f"{prefix}/wire/{name} has a request in force in a frame with a wrong length or checksum")
      # And the frame a request ends by is one the car would have taken, in a message that is valid: one that
      # is not says nothing of when the request ended, and how long it held is then not known.
      if len(enable) == len(t) == len(formed) == len(sent_valid):
        # (every frame of the window that follows a frame in force, the one before the window's first included:
        # a request held from before the window ends by the window's first frame like any other)
        ends = [i for i in np.flatnonzero((t >= t0) & (t <= t1)) if i > 0 and enable[i - 1] == 1.0 and enable[i] != 1.0]
        if any(not (formed[i] > 0.5 and sent_valid[i] > 0.5) for i in ends):
          out.append(f"{prefix}/wire/{name} has a request that ends by a frame that is not valid or has a wrong length or checksum")
      _, cmd = sig.raw(prefix, f"wire/{name}", "cmd")
      if len(enable) == len(t) == len(cmd):
        switches, excursions = hidden_changes(t, enable, cmd, scene.grid, hidden_tolerance(hidden, name, t, scene), t1)
        if switches:
          out.append(f"{prefix}/wire/{name} is switched {switches} times between two steps of the comparison, where no step sees it")
        if excursions:
          out.append(f"{prefix}/wire/{name} has {excursions} commands between two steps of the comparison that no step sees "
                     + "and that lie outside the commands around them")
      # A request in force at the first step either goes on from before the window or starts there, and the
      # step before the window is what says which. Where that step shows nothing to go by, neither is known:
      # a start that may be there is held against nothing, whatever is declared and whoever is compared.
      if name == "angle":
        _, unknown = angle_starts(sig, scene.grid, prefix)
        nothing = "(no frame, an old one, one not valid or not sound, or an enable value that is not defined)"
        if 0 in unknown:
          out.append(f"{prefix}/wire/{name} is in force at the first step of the window, and the step before shows nothing to tell a start "
                     + f"from a request that goes on {nothing}")
        # The same inside the window: frames that stop, or say nothing, and then show the request in force.
        later = int(np.count_nonzero(unknown > 0))
        if later:
          out.append(f"{prefix}/wire/{name} is in force at {later} steps inside the window where the step before shows nothing to tell a start "
                     + f"from a request that goes on {nothing}")
  # Every start of the replay's angle request is held against the wheel as the recording measured it when the
  # starting frame was sent. A start the recording has no fresh, valid measurement for at that moment (its
  # first carState comes later, even within the same step, the last one is old, or it is marked not valid)
  # would be held against a wheel of zero, or against where the wheel went afterwards.
  if "angle" in names and frames("out", "angle"):
    starts, _ = angle_starts(sig, scene.grid, "out")  # (the starts that are known to be starts)
    unmeasured = int(np.count_nonzero(~wheel_measured(sig, start_frames(sig, scene.grid, "out", starts)[0]))) if len(starts) else 0
    if unmeasured:
      out.append(f"out/wire/angle starts {unmeasured} times at a step the recording has no fresh, valid wheel angle for: "
                 + "a start is not held against a wheel that was not measured")
  # A vehicle ahead is one the radar gives a range to. A valid message that shows one with a range that is not
  # a number measured nothing, and what the build made of it (that a vehicle was selected, when, how far) is
  # not judged: also where this build alone shows it, so that there is no frame both have to compare.
  for prefix in ("log", "out"):
    t, room = sig.raw(prefix, "radarState", "lead0.dRel")
    _, status = sig.raw(prefix, "radarState", "lead0.status")
    if len(t) and len(room) == len(status) == len(t):
      # (of the messages the window reads: the last valid one before it too, where its first one is not valid)
      odd = int(np.count_nonzero(truthy(status) & vouched(sig, prefix, "radarState") & ~np.isfinite(room) & consumed(sig, prefix, "radarState", t0, t1)))
      if odd:
        out.append(f"{prefix}/radarState shows a vehicle ahead in {odd} valid messages with a range that is not a number")
  return out


def speed_problems(sig: Signals, scene: "Scene") -> list[str]:
  """Why how fast the truck was is not known where a stop is judged by it.

  A stop is judged from walking pace up (CREEP_SPEED), at every step and at every message of the radar, each
  with the speed the car said last at its own moment. Where the car has said none by then, none that is a
  number, or none within MAX_GAP_S, the truck is not known to have been below walking pace: left out as if it
  had been, an approach to a vehicle a few metres ahead would not be judged at all. So that is a scenario that
  cannot be judged: for the window's first step, and for every message of the radar the window reads, the one
  it begins on (sent before it) included."""
  t0, t1 = window_of(scene.scenario)
  grid = scene.grid
  out = []
  stop = scene.scenario.get("kind") == "stopped_lead" or scene.rest is not None or scene.takeover is not None
  if not stop or len(grid) == 0:
    return out
  if not np.isfinite(scene.speed_at(ns(grid[:1]))[0]):
    out.append("log/carState has no valid speed of the truck for the window's first step: how fast it was there is not known")
  if scene.scenario.get("kind") == "stopped_lead":
    sent = observed(sig, grid, "log", t0, t1, scene.eval_ns)[3]
    unknown = int(np.count_nonzero(~np.isfinite(scene.speed_at(sent))))
    if unknown:
      out.append(f"log/radarState gives the range to a vehicle ahead in {unknown} messages at moments the car gives no valid speed of the "
                 + "truck for: whether the approach is judged there is not known")
  return out


def hidden_tolerance(hidden: Mapping[str, float], name: str, t: np.ndarray, scene: "Scene") -> float | np.ndarray:
  """How far a command no step sees may lie outside the commands around it: one number for a signal, and for
  acceleration one per frame. Acceleration is compared in two parts, the approach up to the recorded rest or
  takeover and the departure after it, each with a tolerance of its own. A frame is of the part of the step
  that holds it or, unseen, of the steps on either side of it: between the last step of the approach and the
  first of the departure it is held to the smaller of the two, and so is what follows the last step of the
  window when the approach ends on it.

  The approach ends at the moment of the rest or takeover, which lies at or before its last step. A frame sent
  after that moment and up to that step is sent after the stop: stop_metrics holds it to the limits of both
  parts, and it is held to the smaller of the two tolerances here as well, not to the approach's alone."""
  whole = float(hidden.get(name, 0.0))
  after = hidden.get(f"{name}_departure")
  # with no recorded rest and no takeover the whole window is approach, its last part of a step included
  if after is None or len(scene.grid) == 0 or (scene.rest is None and scene.takeover is None):
    return whole
  last_of_approach = float(scene.grid[scene.eval_end])
  # A window that is not a whole number of steps long goes on after its last step. When the approach ends on
  # that step, what comes after it is after the rest or takeover and before no step of the departure: it is
  # held to the smaller of the two, as between any last step of the one and first step of the other.
  first_of_departure = float(scene.grid[scene.eval_end + 1]) if scene.eval_end + 1 < len(scene.grid) else math.inf
  before = (t <= last_of_approach) & (ns(t) <= int(scene.eval_ns))
  return np.where(before, whole, np.where(t < first_of_departure, min(whole, float(after)), float(after)))


def step_before(sig: Signals, grid: np.ndarray, prefix: str, name: str) -> np.ndarray:
  """What a wire signal's request was one step before each step of the grid: 1.0 in force, 0.0 off, NaN when
  nothing shows it. For the first step that is one step before the window, for every other the step before it.

  What shows it is the last frame at or before that moment, and it counts only as a frame that says something
  of that moment: no older than RATE_FRAME_MAX_AGE_S, sound (length and checksum), in a message its sender
  marked valid, and with an enable value the profile defines. A frame held from long before, a broken one, or
  one in a message not valid says nothing of whether a request was in force then. One rule for every step: a
  start at the window's edge and one inside it are told from a request that goes on by the same evidence."""
  out = np.full(len(grid), NAN)
  t, enable = sig.raw(prefix, f"wire/{name}", "enable")
  sound, valid = sig.raw(prefix, f"wire/{name}", "ok")[1], sig.raw(prefix, f"wire/{name}", "msgValid")[1]
  if len(grid) == 0 or len(t) == 0 or not len(t) == len(enable) == len(sound) == len(valid):
    return out
  at = np.concatenate(([float(exact(float(grid[0]) - DT))], grid[:-1]))
  held = np.searchsorted(t, at, side="right") - 1
  k = np.clip(held, 0, len(t) - 1)
  says = (held >= 0) & (ns(at) - ns(t[k]) <= ns_of(RATE_FRAME_MAX_AGE_S)) & (sound[k] == 1.0) & (valid[k] > 0.5) & np.isin(enable[k], (0.0, 1.0))
  out[says] = enable[k][says]
  # Frames sent after the step before say more than it does. Where the request in force at a step is of a run
  # of frames that began after the step before, the frame before that run is what the request was before it:
  # a request switched off and on again between two steps starts again, also where both steps show it in
  # force, and also where the step before is the one before the window. That frame is not in force. Sound,
  # valid and defined it says off, and the step holds a start; otherwise nothing shows what was before.
  # (a frame that is not sound, or in a message not valid, is no part of a run in force: it says nothing, and
  # a run does not begin with it)
  on = (enable == 1.0) & (sound == 1.0) & (valid > 0.5)
  places = np.arange(len(t))
  run_from = np.maximum.accumulate(np.where(on & ~np.concatenate(([False], on[:-1])), places, -1))  # where each frame's run in force began
  now = np.searchsorted(t, grid, side="right") - 1
  n = np.clip(now, 0, len(t) - 1)
  restarted = (now >= 0) & on[n] & (run_from[n] > np.searchsorted(t, at, side="right"))
  prior = np.clip(run_from[n] - 1, 0, len(t) - 1)
  off = (sound[prior] == 1.0) & (valid[prior] > 0.5) & (enable[prior] == 0.0)
  out[restarted] = np.where(off[restarted], 0.0, NAN)
  return out


def first_step_start(sig: Signals, grid: np.ndarray, prefix: str, name: str) -> bool | None:
  """Whether a wire signal's request starts on the first step of the window: it is in force there and was not
  one step before (step_before). False when it is not in force there, or was in force the step before as
  well. None when it is in force there and the step before shows nothing to go by: that is neither a request
  that goes on nor one that starts."""
  if len(grid) == 0 or not wire_on(sig, grid[:1], prefix, name)[0]:
    return False
  before = step_before(sig, grid[:1], prefix, name)[0]
  return None if np.isnan(before) else bool(before == 0.0)


# How far a command no step sees may lie outside the commands the steps do see on either side of it before it
# counts as hidden: what two builds may differ by at their worst frames (the p95 tolerances of the comparison).
# These are the built-in ones. The comparison passes its own for each scenario, which follow the manifest's
# and the scenario's tolerances and the scale of a control scenario (compare.hidden_tolerances).
# Acceleration has two: up to the recorded rest or takeover, and after it (hidden_tolerance).
HIDDEN_COMMAND = {"angle": 1.5, "torque": 30.0, "accel": 0.3, "accel_departure": 0.3}


def hidden_changes(t: np.ndarray, enable: np.ndarray, cmd: np.ndarray, grid: np.ndarray, tolerance: float | np.ndarray,
                   end: float | None = None) -> tuple[int, int]:
  """What a wire signal does between two steps of the comparison without any step showing it: (how often it
  is switched, how many commands in force leave the range of their neighbours).

  The grid holds the last frame at each of its steps, so a frame is seen when a step falls between it and the
  next frame. Frames no step sees are on the bus all the same. Between the two seen frames around them the
  grid shows at most one switch, from the one's state to the other's: every switch beyond that is hidden,
  whichever way it goes (on and off again, or off and on again). A command in force in an unseen frame that
  lies outside the commands of the seen frames around it, by more than the tolerance, is a request the
  comparison never measures.

  Only a frame in force brackets it. The field of a frame that is not in force is no request: whatever it
  holds, nothing was asked for there, and no step of the comparison measures it as a command. So where a
  request is switched on, an unseen frame in force is held against the seen frame in force after it alone,
  and where it is switched off, against the one before. With no frame in force on either side that a step
  sees, nothing measures it.

  end: where the window ends, when that is after the last step. The frames between the last step and the end
  are of the window and no step sees them; no step follows them either, so the frame before them is all there
  is to hold them against, and any switch among them is hidden. Nothing after the end is looked at.

  tolerance: one number, or one per frame, where the frames of a signal are held to different ones.

  Every frame a run is held against is one a step sees. A frame before the window that the first step does
  not hold (another frame follows it before or at that step) is no reference, whatever it carries.

  A signal's first frame ever has nothing before it: until then nothing was on the bus, which is no request.
  So a signal that appears in force in frames no step sees is a switch nobody saw, also when it is one frame."""
  if len(t) == 0 or len(grid) == 0:
    return 0, 0
  t, grid = exact(t), exact(grid)
  end = float(grid[-1]) if end is None else max(float(exact(end)), float(grid[-1]))
  following = np.concatenate((t[1:], [np.inf]))
  seen = np.searchsorted(grid, t, side="left") < np.searchsorted(grid, following, side="left")
  unseen = ~seen & (t >= grid[0]) & (t <= end)
  allowed = np.broadcast_to(np.asarray(tolerance, dtype=float), t.shape)
  switches = excursions = 0
  for start, stop in runs(unseen):
    # What the run starts from: the frame before it, or nothing on the bus at all, which is no request. What
    # it ends on brackets it only when a step sees that frame: one from after the window does not. Neither
    # does one from before the window that no step holds: with two frames before the first step, the first
    # step shows the later one, and the earlier is as unseen as the run itself. A run that starts from such
    # a frame starts from nothing the comparison has.
    before = [start - 1] if start > 0 and seen[start - 1] else []
    after = [stop] if stop < len(t) and t[stop] <= end and seen[stop] else []
    first = enable[start - 1] if before else 0.0
    states = [first, *enable[start:stop], *(enable[i] for i in after)]
    shown = int(bool(after) and first != enable[after[0]])
    if int(np.count_nonzero(np.diff(states))) > shown:
      switches += 1
    in_force_here = enable[start:stop] == 1.0
    inside, slack = cmd[start:stop][in_force_here], allowed[start:stop][in_force_here]
    around = [cmd[i] for i in (*before, *after) if enable[i] == 1.0 and np.isfinite(cmd[i])]
    if around:
      excursions += int(np.count_nonzero((inside < min(around) - slack) | (inside > max(around) + slack) | ~np.isfinite(inside)))
    else:
      # a request in force with no frame a step sees on either side: nothing measures it
      excursions += len(inside)
  return switches, excursions


def same_recording(base: Signals, cand: Signals, scenario: Mapping) -> list[str]:
  """Both builds have to have read the same recording the same way: the same vehicle state, and the same
  values from the frames the recording build sent (each build decodes those with its own DBC)."""
  grid = make_grid(*window_of(scenario))
  out = []
  # everything a limit or a scene reads from the recording: the truck, the driver, the engagement, the vehicle
  # ahead, the lane lines
  pairs = [("carState", column, 1e-6) for column in ("vEgo", "aEgo", "steeringAngleDeg", "steeringRateDeg", "brakePressed", *LANE_DRIVER_COLUMNS)]
  pairs += [("carState", "canValid", 0.0)]
  pairs += [("carControl", "latActive", 0.0), ("carControl", "longActive", 0.0), ("carControl", "accel", 1e-6), ("longitudinalPlan", "aTarget", 1e-6)]
  pairs += [("carControl", "curvature", 1e-9)]
  pairs += [("radarState", column, 1e-6) for column in RADAR_COLUMNS if column != "msgValid"]
  pairs += [("modelV2", column, 1e-6) for column in LANE_COLUMNS if column != "msgValid"]
  pairs += [(f"wire/{name}", column, 1e-6) for name in sorted(set(base.wire_names()) | set(cand.wire_names())) for column in ("enable", "cmd")]
  pairs += [(f"wire/{name}", "ok", 0.0) for name in sorted(set(base.wire_names()) | set(cand.wire_names()))]
  for name, column, tolerance in pairs:
    b, c = base.on(grid, "log", name, column), cand.on(grid, "log", name, column)
    if read_differently(b, c, tolerance):
      out.append(f"the two builds read log/{name}/{column} of the recording differently")
  # And sample for sample, not only what a step holds: the same messages at the same times, each valid or not
  # in both. A press of the brake between two steps, a message that is not valid, a sample a nanosecond
  # elsewhere are part of what a limit or a scene reads (the moment of rest, the driver's braking, the gap),
  # and two builds that do not have them alike did not read one recording.
  w0, w1 = window_of(scenario)
  for name in dict.fromkeys(name for name, _, _ in pairs):
    columns = [(column, tolerance) for other, column, tolerance in pairs if other == name] + [("msgValid", 0.0)]
    (tb, _), (tc, _) = base.raw("log", name, "t"), cand.raw("log", name, "t")
    # (the samples a window reads: where the one in force when it begins is not valid, the last valid one
    # before it is what its first steps hold, and it is read as much as any)
    # (and, of the frames on the wire and the car's state, what a start at the first step is told by)
    early = name == "carState" or name.startswith("wire/")
    # (and, of the car's state, what it said last when the radar sent a message that is an observation of the
    # vehicle ahead: the speed that observation is judged with, see Scene.speed_at. Of those the one the window
    # begins on was sent before it. A message of the radar that shows no vehicle, or is not valid, is judged with
    # no speed: what the car said at its moment, before the window, is nothing the window reads, and two builds
    # are not held to have read it alike.)
    asked = [observed(side, grid, "log", w0, w1)[3] for side in (base, cand)] if name == "carState" else [(), ()]
    kb = consumed(base, "log", name, w0, w1, lead_in=early, also_at=asked[0])
    kc = consumed(cand, "log", name, w0, w1, lead_in=early, also_at=asked[1])
    if not np.array_equal(ns(tb[kb]) if len(tb) else np.zeros(0), ns(tc[kc]) if len(tc) else np.zeros(0)):
      out.append(f"the two builds have the messages of log/{name} of the recording at different times, or not the same ones")
      continue
    for column, tolerance in columns:
      (_, b), (_, c) = base.raw("log", name, column), cand.raw("log", name, column)
      if len(b) != len(tb) or len(c) != len(tc):
        if len(b) != len(c):
          out.append(f"the two builds read log/{name}/{column} of the recording differently")
        continue
      b, c = b[kb], c[kc]
      differs = read_differently(b, c, tolerance)
      if differs and f"the two builds read log/{name}/{column} of the recording differently" not in out:
        out.append(f"the two builds read log/{name}/{column} of the recording differently")
  return out


def steering_metrics(sig: Signals, scene: Scene, limit_deg: float) -> dict[str, float]:
  grid = scene.grid
  out: dict[str, float] = {}
  # How long steering was away is counted by the sources' own samples and not in steps (see Timeline): from the
  # first message or frame that says it is away to the first that says it is back, whichever source says which.
  # An outage from 1.001 s to 1.102 s is 101 ms, and is over a limit of 100 ms, though ten steps hold it.
  line = timeline(sig, *window_of(scene.scenario), grid, ("out", "carControl"), ("log", "carControl"), ("log", "carState"),
                  ("out", "wire/angle"), ("out", "wire/torque"))
  lat_at = truthy(held(sig, line.t, "out", "carControl", "latActive"))
  logged_at = truthy(held(sig, line.t, "log", "carControl", "latActive"))
  moving_at = moving(car_held(sig, line.t, "vEgo"))
  lat = lat_at[line.steps]
  # steering the recording had and this build, on the same inputs, does not
  out["lat_active_lost_longest_s"] = line.longest(logged_at & ~lat_at & moving_at, through=True)
  if not sig.has("out", "wire/angle") and not sig.has("out", "wire/torque"):
    return out
  # Steering is wanted where the build wants it and where the recording had it: a build that drops out of
  # steering is steering nothing there, not excused from it.
  wanted = (lat | scene.logged_lat) & scene.moving
  angle_on = wire_on(sig, grid, "out", "angle")
  torque_on = wire_on(sig, grid, "out", "torque")
  both_off = wanted & ~angle_on & ~torque_on
  below = np.abs(scene.wheel) < limit_deg
  off_at = (lat_at | logged_at) & moving_at & ~wire_on(sig, line.t, "out", "angle") & ~wire_on(sig, line.t, "out", "torque")
  out["assist_off_longest_s"] = line.longest(off_at, through=True)
  out["assist_off_below_limit_longest_s"] = line.longest(off_at & (np.abs(np.nan_to_num(car_held(sig, line.t, "steeringAngleDeg"))) < limit_deg), through=True)
  out["assist_off_share"] = share(both_off, wanted)
  out["assist_off_past_limit_share"] = share(both_off, wanted & ~below)
  out["angle_channel_share"] = share(angle_on, wanted)
  out["torque_channel_share"] = share(torque_on, wanted)
  # A channel the build never uses has no request to measure: no value, which is not the same as zero.
  torque = np.abs(sig.on(grid, "out", "wire/torque", "cmd"))
  out["torque_cmd_peak"] = float(np.nanmax(np.where(torque_on, torque, 0.0))) if torque_on.any() else NAN

  # command rate while the angle channel steers, averaged over RATE_WINDOW_S so one coarse step is not a rate
  cmd = sig.on(grid, "out", "wire/angle", "cmd")
  n = max(int(round(RATE_WINDOW_S * GRID_HZ)), 1)
  if not angle_on.any():
    out["angle_cmd_rate_peak"] = out["angle_cmd_reversals"] = out["angle_start_step_max"] = NAN
    return out
  out["angle_start_step_max"] = 0.0
  # A rate is taken wherever the channel steers through one whole interval of RATE_WINDOW_S, however short
  # the window is otherwise. Where it never does, there is a request and no rate to hold to a limit: that is
  # no value, and not a rate of zero. A reversal is a rate one way and then the other: it takes two rates in a
  # row, so one interval and a step more. With exactly one interval the peak is known and the reversals are not.
  #
  # A step holds the last frame sent, and a rate between held values is the rate of nothing: one frame held
  # through a window is a command that never moves. So a rate rests on the frames themselves, by their own
  # times. Every step of its interval has to have a frame no older than RATE_FRAME_MAX_AGE_S behind it. And a
  # request that is in force at some step only because an older frame is still held there was not seen being
  # made: no rate can be taken through it, and none is claimed around it, so there is no value at all.
  out["angle_cmd_rate_peak"] = out["angle_cmd_reversals"] = NAN
  fresh = frames_fresh(sig.raw("out", "wire/angle", "t")[0], grid)
  if len(grid) > n and not (angle_on & ~fresh).any():
    steady = np.convolve(angle_on.astype(float), np.ones(n + 1), mode="valid") > n + 0.5  # channel on through the interval
    rate = (cmd[n:] - cmd[:-n]) / RATE_WINDOW_S
    if steady.any() and bool(np.isfinite(rate[steady]).all()):
      rate = np.where(steady, rate, 0.0)
      out["angle_cmd_rate_peak"] = float(np.abs(rate).max())
      if max(stop - start for start, stop in runs(steady)) > 1:
        out["angle_cmd_reversals"] = float(reversals(rate, RATE_DEADBAND))
  # A stint starts where the channel is on at a step and was not the step before. For the first step of the
  # window the step before lies outside it, and is looked at all the same: a stint that starts exactly there
  # is measured like any other, one that was going on is no start, and one of which nothing earlier is known
  # has no value, which is not a start step of zero.
  starts, unknown = angle_starts(sig, grid, "out")
  # Each start is held against the wheel as measured when its frame was sent, and against nothing else: not
  # against the wheel at the step that follows, which may be a later sample, and a start with no measurement
  # of the wheel is not one that began at a wheel of zero (and the scenario is not judged: validity).
  sent, commands = start_frames(sig, grid, "out", starts)
  steps = np.abs(commands - wheel_at(sig, sent))
  if np.isfinite(steps).any():
    # the later starts of a window are measured whatever is known of its first step
    out["angle_start_step_max"] = float(np.nanmax(steps))
  elif len(starts) or len(unknown):
    out["angle_start_step_max"] = NAN
  return out


def angle_starts(sig: Signals, grid: np.ndarray, prefix: str) -> tuple[np.ndarray, np.ndarray]:
  """(the steps at which a stint of the angle request starts, the steps at which it may).

  It starts where the channel is on at a step and a frame shows it off one step before (step_before). Where
  it is on and nothing shows what it was one step before, it either starts there or goes on, and which is
  not known: at the first step of the window, and at any later step that holds a frame newer than the step
  before it did. (A step that holds the same frame as the step before it holds nothing new: no request
  starts at a step at which nothing was sent.)"""
  if len(grid) == 0:
    return np.zeros(0, dtype=int), np.zeros(0, dtype=int)
  angle_on = wire_on(sig, grid, prefix, "angle")
  before = step_before(sig, grid, prefix, "angle")
  t, _ = sig.raw(prefix, "wire/angle", "enable")
  held = np.searchsorted(t, grid, side="right") - 1
  newer = np.concatenate(([True], held[1:] > held[:-1]))
  return np.flatnonzero(angle_on & (before == 0.0)), np.flatnonzero(angle_on & np.isnan(before) & newer)


def start_frames(sig: Signals, grid: np.ndarray, prefix: str, starts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
  """(when the frame that starts each of these stints was sent, the command it holds): the first frame of the
  run of frames in force that the step holds, after the step before the start. A step is where a start is
  found; the frame was sent before it, and it is the frame's own moment the car was at."""
  t, enable = sig.raw(prefix, "wire/angle", "enable")
  _, cmd = sig.raw(prefix, "wire/angle", "cmd")
  sound, valid = sig.raw(prefix, "wire/angle", "ok")[1], sig.raw(prefix, "wire/angle", "msgValid")[1]
  times, commands = np.full(len(starts), NAN), np.full(len(starts), NAN)
  if len(t) == 0 or not len(t) == len(enable) == len(cmd) == len(sound) == len(valid):
    return times, commands
  sent_ns = ns(t)
  for k, step in enumerate(np.asarray(starts, dtype=int).tolist()):
    first = None
    # (every frame after the step before, from its first nanosecond on, up to the step)
    for i in np.flatnonzero((sent_ns > int(ns(grid[step])) - STEP_NS) & (sent_ns <= int(ns(grid[step]))))[::-1].tolist():
      if not (enable[i] == 1.0 and sound[i] == 1.0 and valid[i] > 0.5):
        break
      first = i
    if first is not None:
      times[k], commands[k] = t[first], cmd[first]
  return times, commands


def wheel_at(sig: Signals, times: np.ndarray) -> np.ndarray:
  """The wheel angle the recording measured for each of these moments, NaN where it has none: its last
  carState sample at or before the moment (never a later one: what the wheel did afterwards is no measurement
  of where it was), no older than RATE_FRAME_MAX_AGE_S, a number, in a message marked valid with CAN valid."""
  t, wheel = sig.raw("log", "carState", "steeringAngleDeg")
  columns = [sig.raw("log", "carState", column)[1] for column in ("canValid", "msgValid")]
  out = np.full(len(times), NAN)
  if len(t) == 0 or any(len(column) != len(t) for column in (wheel, *columns)):
    return out
  known = np.isfinite(times)
  moments = np.where(known, times, 0.0)
  held = np.searchsorted(t, moments, side="right") - 1
  at = np.clip(held, 0, len(t) - 1)
  ok = known & (held >= 0) & (ns(moments) - ns(t[at]) <= ns_of(RATE_FRAME_MAX_AGE_S)) & np.isfinite(wheel[at]) & (columns[0][at] > 0.5) & (columns[1][at] > 0.5)
  out[ok] = wheel[at][ok]
  return out


def wheel_measured(sig: Signals, times: np.ndarray) -> np.ndarray:
  """Whether the recording has a measurement of the wheel angle for each of these moments (wheel_at)."""
  return np.isfinite(wheel_at(sig, times))


def recorded_request_held(sig: Signals, scenario: Mapping) -> bool:
  """Whether the recording's angle request is in force, at some step of the window, only because a frame older
  than RATE_FRAME_MAX_AGE_S is still held there. A build's own request is held to its frames this way before
  a rate is taken from it (steering_metrics); this is the same of the request both builds are replayed against."""
  grid = make_grid(*window_of(scenario))
  fresh = frames_fresh(sig.raw("log", "wire/angle", "t")[0], grid)
  return bool((wire_on(sig, grid, "log", "angle") & ~fresh).any())


def frames_fresh(t: np.ndarray, grid: np.ndarray) -> np.ndarray:
  """Whether each step of the comparison rests on frames that come often enough for a rate: the frame it holds
  is no older than RATE_FRAME_MAX_AGE_S, and the next frame, where the steps reach it, comes no later than
  that after it. The second is the first without the accident of where the steps fall: between two frames
  further apart than that, some moment has a frame older than that behind it, whether a step lands on it or
  not. Counted in nanoseconds: 50 ms is fresh, and a nanosecond more is not. A frame after the last step is
  not looked at: what comes after the window does not change what is said of it."""
  t, grid = exact(t), exact(grid)
  fresh = np.zeros(len(grid), dtype=bool)
  if len(t) == 0 or len(grid) == 0 or not np.isfinite(t).all() or np.any(np.diff(t) < 0):
    return fresh
  limit, sent, steps = ns_of(RATE_FRAME_MAX_AGE_S), ns(t), ns(grid)
  index = np.searchsorted(sent, steps, side="right") - 1
  ok = index >= 0
  fresh[ok] = steps[ok] - sent[index[ok]] <= limit
  following = np.concatenate((sent[1:], [np.iinfo(np.int64).max]))
  reached = following <= steps[-1]
  late = reached & (following - sent > limit)
  fresh[ok] &= ~late[index[ok]]
  return fresh


def frame_age(t: np.ndarray, grid: np.ndarray) -> np.ndarray:
  """How old the frame is that each step of the comparison holds (s), by the frames' own times. Infinite where
  no frame has come yet, or where the times cannot be read."""
  age = np.full(len(grid), np.inf)
  if len(t) == 0 or not np.isfinite(t).all() or np.any(np.diff(t) < 0):
    return age
  index = np.searchsorted(t, grid, side="right") - 1
  ok = index >= 0
  age[ok] = grid[ok] - t[index[ok]]
  return age


def reversals(rate: np.ndarray, deadband: float) -> int:
  """Times the rate swings from beyond the deadband one way to beyond it the other way."""
  strong = np.sign(rate[np.abs(rate) > deadband])
  return int(np.count_nonzero(np.diff(strong) != 0))


def carried(values: np.ndarray, horizon_s: float) -> np.ndarray:
  """Integral of the values over the last horizon_s seconds, at every grid point."""
  total = np.concatenate(([0.0], np.cumsum(values * DT)))
  n = int(round(horizon_s * GRID_HZ))
  index = np.arange(len(values))
  return total[index + 1] - total[np.maximum(index + 1 - n, 0)]


def departure(scene: Scene, request: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
  """How much faster and further along this build would be than the recorded truck, at every grid point (see
  projected, which also says what of it was let go)."""
  extra_speed, extra_travel, _, _ = projected(scene, request)
  return extra_speed, extra_travel


class Ending(NamedTuple):
  """The step a hold ends in, as far as the hold goes: the recorded truck moves off, or the window ends, at a moment
  of that step and not at the end of it. What a build has by that moment is what the step gives it up to the
  moment, by what the recorded truck did up to the moment, and nothing of either from after it."""
  step: int       # the step the moment lies in (or the one it is the last moment of)
  lasts: float    # s from that step to the moment
  slowest: float  # m/s, the lowest speed the car said from the step up to the moment (Scene.slowest_in)
  covered: float  # m the recorded truck travelled from the step to the moment
  at_rest: bool   # whether the recorded truck has come to rest by the moment
  # ns from which the recorded truck is taken as standing, in a reading of its own: every step and every part
  # of a step from then on is followed as at rest, and the step that moment lies in is under way up to it
  # (stop_metrics, the stop at both ends of what the car's samples leave open)
  standing_from: int | None = None


def projected(scene: Scene, request: np.ndarray, ending: Ending | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
  """How much faster and further along this build would be than the recorded truck, at every grid point, and
  what of its way forward was let go to say so: the speed it was made faster by that is no longer carried, at
  every step, and the ground that goes with what was let go, in all by the end of every step (see let_go).

  With `ending`, the same up to the moment a hold ends at, and nothing after it: the step it names is followed
  for as long as it lasts to that moment, and its figures are what the build has at the moment. Every step
  before it is as without. No step after it is reckoned (they are left at nothing): what the recorded truck
  does once the hold has ended, and what the four seconds let go of after it, is no part of where a build is
  when it ends. A step holds what is asked for at it from the step on, as everywhere: the build is as fast in
  the part of the step as in the whole of it. What it travels in it, what the four seconds take off it again,
  the speed it cannot go below and the ground the recorded truck covers are those of the part (see followed).

  Both sides are the acceleration on the wire, zero while no request is in force. The recorded stop is the
  starting point: a build that puts on the wire what the recording build did gets the recorded stop back
  exactly, grade and brake response included. A request that differs moves the speed, but only for HORIZON_S
  seconds. Past that the build would have been reacting to a different situation than the recorded one, and
  what it asked for on the recorded inputs says nothing more.

  How far along it is follows from the speed: what it is faster or slower by, step by step, carried for the
  same HORIZON_S seconds (ahead). One thing is not undone when those seconds are over, and that is ground the
  build has covered: a truck is never further back than it was, and one that has stood still stands where it
  came to stand.

  The difference is carried wherever the recording build had a request in force, whatever this build does
  there: a build that is not controlling, or sends nothing, asks for zero and is measured against the
  recorded request like any other. Where the recording build had none (the driver was driving), the recorded
  motion is the driver's and there is nothing of the build's to compare."""
  extra_accel = asked_beyond(scene, request)
  # A truck does not drive backwards by braking. A request below the recorded one takes speed off only down to
  # a standstill, and what it took off beyond that is gone: it is not carried on as speed or travel backwards
  # that a later request above the recorded one would have to make up before the truck creeps forward. That
  # holds wherever the truck comes to stand, also when the braking that stopped it early came before the
  # recorded truck's own stop. So the speed is followed step by step and never falls below zero: where it
  # would, as much of the braking still carried is struck off as the standstill took.
  #
  # The speed that cannot be gone below is the lowest the car said from the step to the next, and not the one
  # the step holds. What a build is ahead or behind by is added to the recorded truck's travel, and that is
  # counted by the car's own samples (Scene.travelled): a truck the car says stood halfway between two steps
  # travelled nothing in that half, and a build that brakes harder cannot have travelled less than nothing
  # there. Taken off the speed the step holds, for the whole step, the build would be projected backwards over
  # the half the truck stood in, and that distance would then be room for a creep that came later.
  #
  # What is carried is what the build is faster or slower by, and that is one number. A request above the recorded
  # one, followed by one below it by as much, leaves the build as fast as the recorded truck, in either order:
  # there is nothing left of the two to carry. So a difference first undoes what is still carried the other way,
  # and only what is left of it is carried, for HORIZON_S from when it was asked for. Carried as two differences,
  # each dropped by itself when its own time is up, the first to go would leave the second standing alone: a
  # build that braked a little harder and then eased off by as much, half a second before the recorded stop,
  # would be set rolling four seconds later, while it stands, by nothing it asked for; in the other order it
  # would be slowed by nothing. So what is carried is of one sign at any time, and dropping it only ever brings
  # the build back to the recorded speed: it is never made faster or slower except by a request that differs at
  # that very step.
  #
  # A difference undoes the oldest of what is still carried the other way. So each part of a difference is undone
  # by what is asked for the other way within HORIZON_S of it, and by nothing later: two that cancel do so
  # whenever the second begins within HORIZON_S of the first, however long either lasts. Past that the first is
  # no longer carried, by the rule above, and the second is a difference of its own. Of a difference undone in
  # part, what stays is its newest part, which is carried the longest.
  #
  # One thing is kept of what is dropped, and it only ever counts against the build. What it was made faster by
  # and has not taken back is remembered when its four seconds are over (forgiven). The build is taken to be as
  # fast as the recorded truck again from there, which is the model's limit and is lenient enough. A request
  # below the recorded one that comes later first takes that back, the oldest of all, and only what is left of it
  # undoes anything or makes the build slower. So a build is never slower than the recorded truck by giving back
  # speed it gained: not when the giving back begins within HORIZON_S of the gain and runs past it (half of it
  # would undo parts that are dropped a step later anyway, and the other half would stand alone as a slowdown
  # the build never had), and not when it begins later. Nothing of the kind is kept the other way: a build that
  # was slower, and then asks for more, is faster by all it asks for once the first is dropped. That is the
  # reading that leaves less room, and the one that is kept.
  n = int(round(HORIZON_S * GRID_HZ))
  applied = extra_accel * DT
  extra_speed = np.zeros(len(applied))
  recorded = scene.slowest
  if ending is not None:
    # (the lowest the car said in the step the hold ends in, up to the moment it ends at: a sample it sent after
    # that is of a truck that has moved off, or of after the window)
    recorded = recorded.copy()
    recorded[ending.step] = ending.slowest
  carried: collections.deque = collections.deque()  # [the step it was asked for at, what is left of it], oldest first, all of one sign
  speed = 0.0
  forgiven = 0.0  # what the build was made faster by, dropped at the horizon, and has not taken back since
  faster_by = np.zeros(len(applied))  # (that, at every step: speed the build may still have and is not given)
  for k in range(len(applied) if ending is None else ending.step + 1):
    while carried and carried[0][0] <= k - n:  # past the horizon
      gone = carried.popleft()[1]
      speed -= gone
      forgiven += max(gone, 0.0)
    more = float(applied[k])
    if more < 0.0 and forgiven > 0.0:
      taken_back = min(forgiven, -more)
      forgiven -= taken_back
      more += taken_back
    faster_by[k] = forgiven
    while more != 0.0 and carried and (carried[0][1] > 0.0) != (more > 0.0):
      undone = math.copysign(min(abs(carried[0][1]), abs(more)), more)
      carried[0][1] += undone
      speed += undone
      more -= undone
      if carried[0][1] == 0.0:
        carried.popleft()
    if more != 0.0:
      carried.append([k, more])
      speed += more
    # (and never below a standstill: as much of the braking still carried is struck off as the standstill took,
    # the newest first)
    below = -(recorded[k] + speed)
    while below > 0.0 and carried and carried[-1][1] < 0.0:
      struck = min(-carried[-1][1], below)
      carried[-1][1] += struck
      speed += struck
      below -= struck
      if carried[-1][1] >= 0.0:
        carried.pop()
    if not carried:
      speed = 0.0  # (nothing is carried: exactly, whatever the sums on the way came to)
    extra_speed[k] = max(speed, -recorded[k])
  extra_travel, dropped = followed(scene, extra_speed, ending)
  return extra_speed, extra_travel, faster_by, let_go(dropped, faster_by, ending)


def asked_beyond(scene: Scene, request: np.ndarray) -> np.ndarray:
  """What a build asks for beyond the recorded request at every step, m/s2, less the REQUEST_FLOOR that is no
  difference: what its way forward is followed from (projected)."""
  extra_accel = np.where(scene.logged_on, request - scene.logged_request, 0.0)
  # a replay reproduces its own recording to within REQUEST_FLOOR; less than that is not a difference
  return np.sign(extra_accel) * np.maximum(np.abs(extra_accel) - REQUEST_FLOOR, 0.0)


def projected_alike(one: Signals, other: Signals, scenario: Mapping) -> bool:
  """Whether two builds are followed from the same things through a stop to where its hold ends: what each asks
  for beyond the recorded request at every step up to the one the hold ends in, and the recorded truck it is
  followed beside up to that moment. Then one has at every moment what the other has, whenever the truck came to
  rest. Not so where there is no hold.

  Only what a build is followed from to that moment is held against the other's. A step after the one the hold
  ends in is no part of it, though a window that goes on has it: what a build asks for after the truck has
  moved off does not make two builds another pair than they are in a window that ends there. Nor is a sample
  of the car after that moment. And the numbers are compared as numbers: a request that is less than the
  recorded one by under REQUEST_FLOOR leaves a zero with a minus sign where one that is more leaves a zero
  without, and both are no difference. What is not a number is not the same as anything."""
  def followed_from(sig: Signals) -> tuple[tuple, tuple] | None:
    scene = Scene(sig, scenario)
    if scene.hold_ns is None or not len(scene.grid):
      return None
    hold = int(scene.hold_ns)
    final = int(scene.hold_end) if hold >= int(ns(scene.grid)[scene.hold_end]) else int(scene.hold_end) - 1  # (as stop_metrics has it)
    if final < 0:
      return None
    request, _ = delivered(sig, scene.grid, "out")
    marks, travelled, said = scene._along
    heard = int(np.searchsorted(marks, hold, side="right"))  # (the car's samples up to the moment the hold ends at)
    vouched_for = np.sort(ns(sig.raw("log", "carState", "t")[0][vouched(sig, "log", "carState")]))
    return ((asked_beyond(scene, request)[:final + 1], scene.grid[:final + 1], marks[:heard], travelled[:heard], said[:heard],
             vouched_for[vouched_for <= hold]),
            (scene.rest_ns, scene.hold_ns, scene.anchor_ns, scene.eval_ns, scene.takeover_ns, scene.gap))

  mine, theirs = followed_from(one), followed_from(other)
  if mine is None or theirs is None:
    return False
  return mine[1] == theirs[1] and all(np.array_equal(a, b) for a, b in zip(mine[0], theirs[0], strict=True))


def let_go(dropped: np.ndarray, faster_by: np.ndarray, ending: Ending | None = None) -> np.ndarray:
  """The way forward that HORIZON_S took out of where a build is said to be, in all by the end of every step.

  Two things are let go when their four seconds are over, and both are ground the build may be further along
  by than it is said to be. One is ground it had gained on the recorded truck: what it was ahead by four seconds
  ago is dropped from where it is (dropped: what was taken off in each step, see followed). The other is speed:
  what it was made faster by is no longer carried, and the build is taken to be as fast as the recorded truck
  again. A build that really is that much faster goes on gaining ground at that rate, step after step, until a
  request below the recorded one takes the speed back (faster_by: what is left of it at each step, see
  projected).

  Only what is let go of the way forward is counted. What a build stayed behind by is let go as well, and that
  puts it forward again: it is the reading that leaves less room, it is in where the build is said to be
  already, and nothing is taken off here for it. So this never falls, and a build with this added to where it is
  said to be is never further back than without.

  Where a build is said to be is not changed by any of this, and nothing that is measured is: the four seconds
  stand. This is what they leave unsaid, for a verdict that has to rest on what is known (see
  with_what_was_let_go).

  (Summed one step at a time, as the ground itself is: a sum that runs out of numbers is not a number here, and
  is not one silently.)

  With `ending` (see projected): up to the moment a hold ends at. The speed no longer carried gains ground in the
  step the hold ends in for as long as that step lasts to the moment, and nothing is reckoned after it."""
  out = np.zeros(len(dropped))
  so_far = 0.0
  for k in range(len(dropped) if ending is None else ending.step + 1):
    so_far += max(float(dropped[k]), 0.0) + max(float(faster_by[k]), 0.0) * (ending.lasts if ending is not None and k == ending.step else DT)
    out[k] = so_far
  return out


def ahead(scene: Scene, extra_speed: np.ndarray) -> np.ndarray:
  """How much further along than the recorded truck a build is at the end of every step (see followed)."""
  return followed(scene, extra_speed)[0]


def followed(scene: Scene, extra_speed: np.ndarray, ending: Ending | None = None) -> tuple[np.ndarray, np.ndarray]:
  """How much further along than the recorded truck a build is at the end of every step, from how much faster it
  is at each: what it gained in the last HORIZON_S seconds (carried), except that it never goes backwards.

  What a build gained HORIZON_S seconds ago is dropped, as what it asked for then is. Dropped as it stands, that
  takes the build back over ground it has covered: a build that crept forward behind a standing vehicle and has
  stood since would be back where the recorded truck stands four seconds later, and a second creep would start
  from there, with the room of the first to use again. So two things hold whatever is dropped.

  - The build is never further back than it was. What is dropped in a step is dropped only as far as the build
    still moves forward in that step: it goes forward by less, down to not at all. While the truck is under way
    that is all of it and nothing changes. A build that keeps rolling behind a standstill, for as long as its
    request differs, is ahead by what it rolled in the last HORIZON_S seconds, as before.
  - Once the recorded truck has come to rest, ground a build covered before it last stood still is not dropped
    at all. It stood there. What it rolls afterwards begins where it stood, however soon or late.

  What a build stayed behind by is dropped as before: that puts it forward again, which is the safe reading.
  With the recorded truck's own travel this is where the build is: see position.

  The second array is what was dropped in each step, as it was dropped: the ground taken off again where the
  build was ahead (above zero), and put back where it was behind.

  With `ending` (see projected), the step a hold ends in is followed for as long as it lasts to the moment the
  hold ends at, and no step after it. In that part of the step the build gains what it is faster by for as long
  as the part lasts. Ground that is taken off again is what the build gained in the same part of the step
  HORIZON_S before: that much is four seconds old at the moment, and the remainder of that step is not yet.
  And it is taken off only as far as the build still moves forward in the part, by what the recorded truck
  covers in it. Taken for the whole step, a hold that ends 8 ms into a step would have had 10 ms of what the
  build gained four seconds before taken off, and how much of it by ground the recorded truck covered after
  the hold had ended, or did not cover where the window ends there: one stop, read with two gaps by where its
  window ends. The recorded truck has come to rest by the moment a hold ends at, so ground the build covered
  before it last stood still is not taken off there.

  What a build stayed behind by is put forward again for the whole of that step, as at every step: by the step
  HORIZON_S before alone, which no window's end and nothing after the hold changes, and that is the reading
  that leaves less room (up to one step of what the build was slower by then)."""
  n = int(round(HORIZON_S * GRID_HZ))
  step = recorded_steps(scene)
  resting_from = len(extra_speed) if scene.rest is None else int(scene.rest)
  out = np.zeros(len(extra_speed))
  taken = np.zeros(len(extra_speed))
  so_far, stood = 0.0, -1
  stamps = ns(scene.grid) if ending is not None and ending.standing_from is not None else None
  for k in range(len(extra_speed) if ending is None else ending.step + 1):
    lasts, moved, resting = DT, step[k], k >= resting_from
    under_way = None  # (s of the step before the truck is taken as standing, where that begins inside the step)
    if ending is not None and k == ending.step:
      # Whether the truck is at rest in the part of the step is said by the moment (ending.at_rest), and by the
      # step only where the step itself begins at the rest or after it. The step that stands for the rest
      # (Scene.rest) is the first one at or after it, and where the window ends before that step it is the
      # last step there is, which begins before the rest: a moment in it and before the rest would be read as
      # at rest in such a window and as under way in one that goes on, the same moment of the same stop.
      begun = scene.rest_ns is None or int(ns(scene.grid)[k]) >= int(scene.rest_ns)
      lasts, moved, resting = ending.lasts, ending.covered, (resting and begun) or ending.at_rest
    if ending is not None and ending.standing_from is not None and stamps is not None and not resting:
      begins = int(stamps[k])
      if ending.standing_from <= begins:
        resting = True
      elif ending.standing_from < begins + int(round(lasts * 1e9)):
        under_way = (ending.standing_from - begins) / 1e9
    gained = extra_speed[k] * lasts
    dropped = extra_speed[k - n] * DT if k >= n else 0.0
    if dropped > 0.0:
      dropped = extra_speed[k - n] * lasts
      if resting and stood > k - n:
        dropped = 0.0
      elif under_way is not None and ending is not None and ending.standing_from is not None and stamps is not None and stood > k - n:
        # (taken off for the part of the step before the truck is taken as standing, as far as the build moves
        #  forward in that part, and not after it. How far it moves forward there is reckoned from the part
        #  itself, stretch by stretch and never below zero: see Scene.forward)
        dropped = min(extra_speed[k - n] * under_way, scene.forward(int(stamps[k]), ending.standing_from, float(extra_speed[k])))
      else:
        dropped = min(dropped, max(moved + gained, 0.0))
    so_far += gained - dropped
    out[k] = so_far
    taken[k] = dropped
    if scene.slowest[k] + extra_speed[k] <= STANDING:
      stood = k
  return out, taken


def recorded_steps(scene: Scene) -> np.ndarray:
  """What the recorded truck travels from each step to the next (from the last, in the step after it), by the
  car's own samples (Scene.travelled)."""
  if len(scene.grid) == 0:
    return np.zeros(0)
  last = int(ns(scene.grid)[-1])
  return np.diff(np.concatenate((scene.travelled, [scene.travelled[-1] + scene.covered(last, last + STEP_NS)])))


def position(scene: Scene, extra_travel: np.ndarray) -> np.ndarray:
  """Where a build is at the end of every step, in metres from where the recorded truck was at the window's first
  step: the recorded travel and what the build is ahead of it by. It never decreases."""
  return scene.travelled + recorded_steps(scene) + extra_travel


def stop_metrics(sig: Signals, scene: Scene, min_gap_m: float, beside: dict[str, float] | None = None) -> dict[str, float]:
  """Braking for something that is standing still or slower: a line, or the vehicle ahead. Judged on the
  acceleration the build put on the wire.

  beside: where given, it is handed what is worked out next to the metrics and is none of them (see
  with_what_was_let_go)."""
  grid = scene.grid
  out: dict[str, float] = {}
  active = truthy(held(sig, grid, "out", "carControl", "longActive"))
  controller = held(sig, grid, "out", "carControl", "accel")
  plan = held(sig, grid, "out", "longitudinalPlan", "aTarget")
  request, on = delivered(sig, grid, "out")
  end = scene.eval_end
  span = slice(0, end + 1)
  # The strongest braking asked for is the lowest request in force, of every one the build made and not only
  # of those a step holds: a request between two steps is as much a request, and a limit on braking that the
  # steps alone are held to is not met by them. So the lowest is taken over the steps and over the build's
  # own samples and frames between the first step and the last of the part, each by its own flag.
  w0, w1 = window_of(scene.scenario)
  # With no recorded rest and no takeover the whole window is approach, what follows its last step included.
  parted = scene.rest is not None or scene.takeover is not None
  boundary = float(grid[end]) if len(grid) and parted else w1

  def lowest(steps, native):
    values = np.concatenate([steps[np.isfinite(steps)], native[np.isfinite(native)]])
    return float(values.min()) if len(values) else NAN

  def own(prefix_name, flag, column, after, until, first=False):
    """The build's own requests in force that were sent after one moment and up to another (ns); first: also one
    sent at the first moment itself."""
    t, value = sig.raw("out", prefix_name, column)
    _, in_force = sig.raw("out", prefix_name, flag)
    if len(t) == 0 or len(in_force) != len(t) or len(value) != len(t):
      return np.zeros(0)
    sent = ns(t)
    return value[((sent > after) | (first & (sent == after))) & (sent <= until) & (in_force == 1.0) & vouched(sig, "out", prefix_name)]

  first_ns, last_ns, boundary_ns = ns_of(w0), ns_of(w1), ns_of(boundary)
  # The approach ends at the moment of the rest or takeover, and its last step is the first that knows of that
  # moment. Where the moment lies after the window's last step there is no such step, and the last step lies
  # before it: what is sent between that step and the moment is sent before the stop, and is the approach's. It
  # is not left between the two parts, on no step of the one and not after the moment of the other.
  if parted and scene.eval_ns is not None:
    boundary_ns = max(boundary_ns, int(scene.eval_ns))
  # (the approach has the window's first moment, and every sample of it: a step holds only the last of them)
  out["accel_request_min"] = lowest(controller[span][active[span]], own("carControl", "longActive", "accel", first_ns, boundary_ns, first=True))
  out["wire_accel_min"] = lowest(request[span][on[span]], own("wire/accel", "enable", "cmd", first_ns, boundary_ns, first=True))
  out["plan_accel_min"] = float(np.nanmin(plan[span])) if np.isfinite(plan[span]).any() else NAN
  # The same after the recorded rest or takeover, over every step there at which the request is in force:
  # the strongest braking of the rest of the window. A limit on braking that holds for the whole window
  # (nothing to brake for) is not met by the approach alone, and a short hard request there is in no p95.
  later = slice(end + 1, len(grid))
  # What the build asks for after the truck came to rest, or after the driver took over, is what it sends after
  # that moment, by its own samples and frames at their own times: not after the step that first knows of the
  # moment, which lies up to a step later. A request made 4 ms after the truck came to rest and let go 10 ms
  # after that is on no step after that one, and it is a request of what follows the stop all the same. (One
  # sent at the moment itself is the approach's last. What is sent between the moment and the step that first
  # knows of it stays the approach's as well: it is held to the limits and tolerances of both parts.)
  after_ns = int(scene.eval_ns) if parted and scene.eval_ns is not None else boundary_ns
  # (and to the window's end: what follows its last step is part of it)
  out["accel_request_departure_min"] = lowest(controller[later][active[later]], own("carControl", "longActive", "accel", after_ns, last_ns))
  out["wire_accel_departure_min"] = lowest(request[later][on[later]], own("wire/accel", "enable", "cmd", after_ns, last_ns))

  # room left and closing speed in the recording: to the vehicle ahead where the radar has one, else to the
  # point where the recorded truck came to rest
  room = np.full(len(grid), np.nan)      # to the obstacle
  margin = np.zeros(len(grid))           # part of the room that has to stay free at the end
  closing = np.full(len(grid), np.nan)
  seen = (np.zeros(0, dtype=int), np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int64))
  own_speed = scene.v.copy()             # the recorded truck's, at each step
  to_vehicle = False
  steps_to_vehicle = False               # whether the room at a step is room to a vehicle (and not to a point)
  # (the gap at the moment of a takeover that is no step's, where the manifest names the room there: as held_to is.
  # And whether the step that stands for that moment lies after it, and is no gap of what is judged.)
  at_moment = (np.zeros(0, dtype=int), np.zeros(0), np.zeros(0, dtype=bool))
  step_is_no_gap = False
  # (the gap to the vehicle at each step where the room is reckoned back from a rest: see below)
  from_rest: np.ndarray | None = None
  behind_vehicle = scene.scenario.get("kind") == "stopped_lead"
  # (what the radar had in force at the moment the driver took over, where it is counted beside the steps: the
  # range, the closing speed, the truck's own speed)
  ended_with = (np.zeros(0), np.zeros(0), np.zeros(0))
  # (and the ranges of the radar that are gaps to the vehicle and no more, the braking not being judged by them:
  # the step, the range, and whether it is of a moment before the step it is counted at)
  held_to = (np.zeros(0, dtype=int), np.zeros(0), np.zeros(0, dtype=bool))
  # What is judged of a stop behind a vehicle ends at the driver's takeover where he took over before the truck
  # came to rest, or there is no rest in the window. How near the build came to the vehicle is then measured by
  # the same evidence of the radar, whatever the manifest names besides (stop_gap_m, distance_at_takeover_m)
  # and whatever the braking is judged by:
  #   every valid message at its own moment (observed),
  #   the range each step before the moment of the takeover holds, in a valid message in force at the step,
  #   and the range in force at the moment of the takeover itself,
  # each with what the build has travelled beyond the recording by then. A step before the takeover and the
  # takeover are two moments: where the takeover lies after the window's last step, that step keeps the range
  # it holds, and the range in force at the takeover counts beside it, not in its place.
  ends_at_takeover = bool(behind_vehicle and len(grid) and scene.takeover_ns is not None
                          and (scene.rest_ns is None or scene.takeover_ns < scene.rest_ns))

  def held_before(moment):
    """(the steps before a moment (ns) at which the radar's message in force is valid and shows a vehicle with a
    range that is a number, those ranges)"""
    ranges = sig.on(grid, "log", "radarState", "lead0.dRel")
    shows = lead_seen(sig, grid, "log") & np.isfinite(ranges) & (ns(grid) < moment)
    return np.flatnonzero(shows), ranges[shows]

  def in_force_at(moment):
    """(the range, the closing speed) of the radar's message in force at a moment (ns), where it is valid and shows
    a vehicle with a range that is a number; NaN where it is not. A range is a range without a closing speed."""
    t_radar, range_radar = sig.raw("log", "radarState", "lead0.dRel")
    _, status_radar = sig.raw("log", "radarState", "lead0.status")
    _, rel_radar = sig.raw("log", "radarState", "lead0.vRel")
    now = int(np.searchsorted(ns(t_radar), moment, side="right")) - 1 if len(t_radar) else -1
    if now >= 0 and len(range_radar) == len(status_radar) == len(t_radar):
      if truthy(status_radar[now:now + 1])[0] and vouched(sig, "log", "radarState")[now] and np.isfinite(range_radar[now]):
        return float(range_radar[now]), float(-rel_radar[now]) if len(rel_radar) == len(t_radar) else NAN
    return NAN, NAN

  if scene.total is not None and not scene.by_radar:
    room = scene.total - scene.travelled + (max(scene.gap, 0.0) if scene.gap is not None else 0.0)
    margin = np.full(len(grid), min_gap_m if scene.gap is not None else 0.0)
    closing = scene.v.copy()
    to_vehicle = steps_to_vehicle = scene.gap is not None
    if scene.to_takeover is not None and scene.beyond_takeover is not None and len(grid):
      # The room is reckoned from the moment the driver took over: there the manifest names how far the truck
      # still was from a point (distance_at_takeover_m), and the gap beyond that point where it names one
      # (stop_gap_m). At that moment the room is those two and nothing else, as the manifest has them: 0.1 m
      # and 2.9 m are three metres, and a distance the last digit short of that is short of them. At a step
      # it is that and what the recorded truck travels from the step to the moment (see Scene.travel_to):
      # more at a step before the moment, and less at the step after it that stands for the takeover, by
      # which the braking is judged as it was.
      named = scene.beyond_takeover + (max(scene.gap, 0.0) if scene.gap is not None else 0.0)
      room = named + scene.to_takeover
      take = int(scene.takeover_ns) if scene.takeover_ns is not None else int(ns(grid)[end])
      if scene.gap is not None and take != int(ns(grid)[end]):
        # The gap to the vehicle that what is judged ends with is the gap at the moment of the takeover, where
        # the room is what the manifest names: as the radar's range is the one in force at that moment. The
        # moment is no step where the takeover lies between two, or after the window's last. It is a gap of
        # its own then, counted at the step what is judged ends at.
        #   The step after the moment is not that gap: the recorded truck is nearer there by what it
        #   travelled under the driver's foot since he took over, which is no travel of the build's approach
        #   and comes to more or less with where in the step he pressed.
        #   Nor is the window's last step, where the moment lies after it: the truck was still short of where
        #   the driver took over, and the gap there is larger than the one the approach ended with.
        # So the gap is the same wherever in a step the driver took over, and whether or not the window goes on
        # to the step after.
        at_moment = (np.array([end]), np.array([named]), np.array([take < int(ns(grid)[end])]))
        step_is_no_gap = take < int(ns(grid)[end])
    elif (scene.gap is not None and scene.anchor_ns is not None and scene.takeover_ns is not None and scene.rest_ns is not None
          and int(scene.takeover_ns) < int(scene.rest_ns) and len(grid)):
      # The same where the driver took over before a rest of the window and the room is reckoned back from that
      # rest: the gap there (stop_gap_m, or the radar's at the rest where the stop is not one behind a vehicle),
      # and what the recorded truck travelled up to it. The rest is where the room is reckoned from, as it was,
      # and what is judged ends at the takeover. The gap it ends with is the gap at that moment: the gap at the
      # rest and what the truck travelled from the moment of the takeover to the rest, those stretches summed by
      # themselves (Scene.from_to). It is not the room at the step that stands for the takeover, which lies up
      # to a step after the moment: the truck is nearer there by what it travelled under the driver's foot,
      # more or less with where in the step he pressed, and a gap of three metres at the takeover reads as one
      # short of them. The braking is judged by the room at the steps, as it was.
      take = int(scene.takeover_ns)
      at_moment = (np.array([end]), np.array([scene.from_to(take, scene.anchor_ns) + max(scene.gap, 0.0)]), np.array([take < int(ns(grid)[end])]))
      # (the step at or after the moment is not that gap; the window's last step before a later takeover is one of
      # its own, as every step before the takeover is)
      step_is_no_gap = take <= int(ns(grid)[end])
    if scene.gap is not None and scene.anchor_ns is not None and len(grid):
      # Where the room is reckoned back from a rest and there is a gap there (the manifest's, or the radar's at the
      # rest), the gap to the vehicle at a step is that gap and what the recorded truck travels from the step to
      # the rest: more before the rest, and less after it by what the truck has crept on. That is reckoned from
      # the rest outwards, each sum of stretches rounded once (Scene.travel_to, once), and not as the room above, the
      # travel to the rest since the window began less the travel to the step, which is two sums of some ninety
      # metres: their difference comes back a few parts in 10^14 more or less, enough to keep three metres that
      # were missed by less, or to miss three that were kept. The braking is judged by the room above, as it was.
      from_rest = max(scene.gap, 0.0) + scene.travel_to(scene.anchor_ns, once=True)
    if behind_vehicle:
      # Room reckoned back from where the truck came to rest is the room there was if the vehicle stood where
      # it was found at the end. What the radar showed of it on the way is a measurement all the same, and a
      # nearer one is not taken back by where the vehicle was later: every valid message up to the moment the
      # approach ends is an observation of its own here too (see observed), with the gap that has to stay free.
      seen = observed(sig, grid, "log", w0, w1, scene.eval_ns)
      to_vehicle = to_vehicle or bool(len(seen[0]))
      if ends_at_takeover:
        # The room here is reckoned by what the manifest names: to a point on the road (distance_at_takeover_m),
        # where no step of it is a gap to the vehicle, or to the vehicle by the gap it names (stop_gap_m), which
        # is the manifest's word for where the vehicle stood. Neither is what the radar showed on the way to the
        # takeover, and what is judged ends there. The gap it ends with is the radar's range in force at that
        # moment, as it is where the manifest names nothing: the last message before the moment, with all the
        # build has travelled beyond the recording by the moment and not only what it had when that message
        # was sent. The message is an observation at its own time already. Its range held to the takeover is
        # one more, at the step what is judged ends at, with the gap that has to stay free.
        take = int(scene.takeover_ns or 0)
        held_room, held_closing = in_force_at(take)
        # And so is the range in force at every step before it: each step holds the radar's range in a valid
        # message with what the build has travelled by that step. A range the radar gave 90 ms before a step is
        # still the nearest the vehicle is known to be at that step, and a build that is faster than the
        # recording has come nearer to it in those 90 ms: left to the messages' own moments, the gap is what it
        # was when each was sent, and a nearer one between two of them is not seen. The braking is judged as
        # it was, by the room the manifest reckons and by the radar's messages at their own moments: these
        # ranges are gaps to the vehicle and nothing else is taken from them.
        steps, ranges = held_before(take)
        late = np.zeros(len(steps), dtype=bool)
        if math.isfinite(held_room) and scene.gap is None:
          # (to a point on the road, the range in force at the takeover counts as an observation does)
          ended_with = (np.array([held_room]), np.array([held_closing]), np.atleast_1d(scene.speed_at(take)))
        elif math.isfinite(held_room):
          # (where the manifest names the gap, the braking is judged by the room it reckons, as it was: the range
          # in force at the takeover is a gap to the vehicle like those the steps hold)
          steps, ranges = np.append(steps, end), np.append(ranges, held_room)
          late = np.append(late, take < int(ns(grid)[end]))
        held_to = (steps, ranges, late)
        to_vehicle = to_vehicle or bool(len(steps)) or math.isfinite(held_room)
    # (and the gap at the moment of a takeover the manifest names the room at, with them)
    held_to = (np.concatenate((held_to[0], at_moment[0])).astype(int), np.concatenate((held_to[1], at_moment[1])),
               np.concatenate((held_to[2], at_moment[2])).astype(bool))
  elif behind_vehicle:
    lead = lead_seen(sig, grid, "log")
    lead_room = sig.on(grid, "log", "radarState", "lead0.dRel")
    lead_closing = -sig.on(grid, "log", "radarState", "lead0.vRel")
    use = lead & np.isfinite(lead_room)
    room = np.where(use, lead_room, np.nan)
    margin = np.full(len(grid), min_gap_m)
    closing = np.where(use, lead_closing, np.nan)
    # What is judged ends at the moment the driver took over, which the last step of it lies at or after. A
    # message the radar sent between that moment and the step is of what came after: the step is given what
    # was in force at the moment, and no observation after the moment counts.
    cut = scene.takeover_ns if scene.takeover is not None else None
    if cut is not None and len(grid):
      if int(ns(grid)[end]) < int(cut) and use[end]:
        # The moment of the takeover lies after the window's last step, which is then a step before it like the
        # others: the range it holds is a gap to the vehicle at that step, and is kept beside the range in
        # force at the takeover, which takes the step's place for what else is judged there, as it did.
        held_to = (np.array([end]), np.array([float(lead_room[end])]), np.zeros(1, dtype=bool))
      # (a range is a range without a closing speed: it counts for the gap, as an observation does)
      room[end], closing[end] = in_force_at(int(cut))
      # (and so is the truck's own speed there: what the car said last at that moment. A sample it sent between
      # the moment and the step is the driver's braking, and does not say how fast the truck was when he began.)
      own_speed[end] = scene.speed_at(cut)
    # And every valid message of the radar is an observation of its own, one between two steps and one after
    # the last step included: whatever the step goes on to hold, a later message that shows no vehicle or is
    # not valid does not take back what an earlier valid one showed. Each counts with its own range and its
    # own closing speed (see observed).
    seen = observed(sig, grid, "log", w0, w1, cut)
    to_vehicle = steps_to_vehicle = True
  # (the range at each step and of each observation, one list: the step it counts for, the room, the closing speed)
  # (and, where there is one, what the radar had in force at the takeover, at the step what is judged ends at)
  # (and, last, the ranges that count for the gap to the vehicle alone)
  n_ended, n_held = len(ended_with[0]), len(held_to[0])
  at = np.concatenate((np.arange(len(grid)), seen[0], np.full(n_ended, end, dtype=int), held_to[0])).astype(int)
  rooms = np.concatenate((room, seen[1], ended_with[0], held_to[1]))
  closings = np.concatenate((closing, seen[2], ended_with[1], np.full(n_held, NAN)))
  margins = np.concatenate((margin, np.full(len(seen[0]) + n_ended + n_held, min_gap_m)))  # (an observation is of a vehicle)
  gap_only = np.arange(len(at)) >= len(at) - n_held
  # How fast the truck itself was at each: at a step what the step holds, and at an observation what the car said
  # last when the radar sent it. The step an observation counts for lies up to a step after it, and may hold a
  # sample the car sent later: one that says the truck is slower by then does not take the observation out of
  # what is judged, any more than a later message of the radar takes back the range.
  own_speeds = np.concatenate((own_speed, scene.speed_at(seen[3]), ended_with[2], scene.v[held_to[0]]))
  # No stop and no vehicle ahead in the window: there is nothing to brake for. And where the recording build
  # never had a request in force, the approach was not the system's and says nothing about a build.
  if not np.isfinite(rooms[(at <= end) & ~gap_only]).any() or not scene.system_approach:
    return out

  extra_speed, extra_travel, _, gone = projected(scene, request)
  # What a build has travelled beyond the recording, to the moment the hold ends at: the travel of the last
  # step it stands at counts as far as that moment (the recorded truck moving off, or the window's end), which
  # may lie anywhere in the step that follows it.
  travel = extra_travel.copy()
  # Where the build is at that moment, and what was let go by then, is reckoned to the moment and by nothing after
  # it (projected, with the step the hold ends in as far as the hold goes): what the build gains in that part of
  # the step, what the four seconds drop in it, the lowest speed the car said in it and the ground the recorded
  # truck covers in it. The braking is judged by the steps as they are, above: this is of the gap alone.
  ended: tuple[float, float] | None = None
  hold_ending: Ending | None = None  # (the step the hold ends in, as far as it goes: see the readings below)
  if scene.hold_ns is not None and len(grid):
    final = scene.hold_end if int(scene.hold_ns) >= int(ns(grid)[scene.hold_end]) else scene.hold_end - 1
    if final >= 0:
      begins = int(ns(grid)[final])
      upto = min(max(int(scene.hold_ns), begins), begins + STEP_NS)
      ending = Ending(final, (upto - begins) / 1e9, scene.slowest_in(begins, upto), scene.covered(begins, upto), scene.rest_ns is not None)
      _, travel_to_it, _, gone_to_it = projected(scene, request, ending)
      ended = (float(travel_to_it[final]), float(gone_to_it[final]))
      hold_ending = ending
  # Two things are of the hold's last step alone, and of no observation the radar made that is counted there.
  # One is what the recorded truck itself creeps from that step to the moment the hold ends at (crept): the room
  # at the step is room at the step's own time, and less by that creep at the moment. A message of the radar
  # is a range at the moment it was sent, with the creep up to then in it already, and what the truck crept
  # before or after it is not taken off it: where the gap went after the rest is reckoned from the rest, at
  # the steps. The other is where a build is at a hold that ends before that step (at_end, below).
  crept = 0.0
  at_end: tuple[float, float] | None = None
  hold_last: int | None = None
  hold_room: float | None = None  # (the room at the moment the hold ends at, reckoned from the rest: see the readings below)
  if scene.hold_ns is not None and len(grid):
    last = hold_last = scene.hold_end
    left = min(max((scene.hold_ns - int(ns(grid)[last])) / 1e9, 0.0), DT)
    if ended is not None and int(scene.hold_ns) >= int(ns(grid)[last]):
      travel[last] = ended[0]
    if from_rest is not None and scene.anchor_ns is not None and scene.gap is not None:
      # The hold ends at a moment: the recorded truck moves off, or the window ends. The gap there is the gap at
      # the rest less what the truck has crept from the rest to that moment (a truck that creeps below the speed
      # it is at rest under is not standing), by the same reckoning from the rest as at the steps.
      at_hold = hold_room = max(scene.gap, 0.0) + scene.room_from(int(scene.hold_ns), scene.anchor_ns)
      if int(scene.hold_ns) < int(ns(grid)[last]):
        # The truck came to rest and moved off again between two steps. The step after is the first that knows of
        # the rest and the last the hold is counted at, and it lies after the hold has ended: where the truck is
        # by then is where it went once it was moving again, which is no gap of the stop. The gap the hold ends
        # with is counted at that step in its place (and, the moment lying before the step, with the worst of
        # what the build had by the steps around it, as the rest itself is).
        from_rest = from_rest.copy()
        from_rest[last] = at_hold
        if last >= 1 and ended is not None:
          # And where the build is at that moment is where it is at that moment: what it has travelled beyond the
          # recording in the step before, as far as the moment (ended, above). The same of what was let go. Not
          # what it has by this step, or by the end of the one before, which are both of 13.18 s where the hold
          # ended at 13.178 s: a build that is 0.10 m/s faster than it is said to be would be 0.2 mm further
          # along than it was, and the same stop in a window that ends before this step (where the moment lies
          # after the hold's last step, and is reckoned to as above) would have another gap. That is what the
          # gap the hold ends with is taken with, and what the step before and this one have at the most:
          # nothing the build does after the hold has ended is counted at either (see below).
          at_end = ended
      else:
        # (what the truck creeps from the last step of the hold to the moment it ends at counts at that step, as
        # it did: the two gaps are reckoned the same way, and their difference is that creep)
        crept = float(from_rest[last]) - at_hold
    elif scene.total is not None and not scene.by_radar:
      # (and what the recorded truck itself still travels from that step to the moment, where the room is
      # reckoned from its travel: a truck that creeps below the speed it is at rest under is not standing)
      # (by the car's own valid samples, as its speed changes between them: see Scene.covered)
      crept = scene.covered(int(ns(grid)[last]), int(ns(grid)[last]) + int(round(left * 1e9)))
    # (and of what was let go, the same: the speed no longer carried counts in that step as far as the moment)
    gone = gone.copy()
    if ended is not None and int(scene.hold_ns) >= int(ns(grid)[last]):
      gone[last] = ended[1]
    if at_end is not None:
      # (the hold ended in the step before its last: what a build has by the end of that step, and by this one,
      # is what it has when the hold ends)
      travel[last - 1] = travel[last] = at_end[0]
      gone[last - 1] = gone[last] = at_end[1]
  # What a build asks for changes how fast and how far along it is from then on, and nothing before. extra_speed
  # and extra_travel at a step are what the build has by the end of it, the step's own request included. The step
  # itself is judged at its own time, when that request has only just come into force: the build has what its
  # requests up to the step before gave it. A message of the radar is judged at the moment it was sent, up to
  # a step before the step it counts for: the request of the step before that one had been in force for a part
  # of a step by then, and what that part comes to is not reckoned, so the build has what its requests up to two
  # steps before gave it. The same goes for the last step of what is judged, where that ends at a moment before
  # the step (the driver took over: the step is given what was in force at that moment). Of these, and of what
  # the steps since would make of it, the worst counts: the fastest, and the furthest along. So nothing a build
  # asks for after a moment makes the approach to that moment better, and nothing is judged more leniently than
  # with the step's own figure.
  between = np.arange(len(at)) >= len(grid)  # (the radar's own messages follow the steps: see observed)
  if len(grid) and int(scene.eval_ns) < int(ns(grid)[end]):
    between[end] = True
  elif n_ended:
    # (what the radar had in force at a takeover that is a step's own moment is judged as that step is)
    between[len(at) - n_held - n_ended:len(at) - n_held] = False
  # (a range held at a step is judged as that step is, at its own time; one of the moment of a takeover before the
  # step it is counted at, as that moment is)
  between[gap_only] = held_to[2]

  def by_then(values, two_back=None):
    """two_back: which of them are judged at a moment before the step they are counted at (between, unless given)."""
    def worst(steps_back):
      return np.max([np.concatenate((np.zeros(back), values))[:len(values)] for back in range(steps_back + 1)], axis=0)
    return np.where(between if two_back is None else two_back, worst(2)[at], worst(1)[at])

  # (the gap to the vehicle is taken from the room at each step, or, reckoned back from a rest, from the gap there)
  rooms_then = rooms  # (as recorded, before anything of the build's is taken off)
  if from_rest is not None:
    rooms_then = rooms.copy()
    rooms_then[:len(grid)] = from_rest
  def by_the_hold(values, value_at_end, two_back=None):
    """by_then, with what is of the hold's last step alone: at the steps the recorded truck's creep to the moment
    the hold ends at counts with what the build has travelled, and at a hold that ends before its last step
    that step has what the build has at that moment. An observation of the radar has neither."""
    out = by_then(values, two_back)
    if hold_last is not None:
      own = values.copy()
      own[hold_last] += crept
      out[:len(grid)] = by_then(own, two_back)[:len(grid)]
      if value_at_end is not None:
        out[hold_last] = value_at_end
    return out

  gaps = rooms_then - by_the_hold(travel, at_end[0] if at_end is not None else None)
  rooms = rooms - by_then(extra_travel)
  closings = closings + by_then(extra_speed)
  speeds = own_speeds + by_then(extra_speed)

  # Braking is a request in force at or below ONSET_ACCEL that holds. Letting go for less than BRAKE_GAP_S
  # does not end it; letting go for longer does, and what follows is a new braking.
  # (by the frames' own times: see brakings)
  braking = brakings(sig, "out", grid, end, scene.eval_ns)
  recorded = brakings(sig, "log", grid, end, scene.eval_ns)
  out["brake_onset_s"] = float(braking[-1][0] * DT) if braking else NAN
  out["no_brake_onset"] = float(not braking)
  # the recording build braked on this approach and this build never does
  out["brake_missing"] = float(bool(recorded) and not braking)

  if to_vehicle:
    # The gap left to the vehicle ahead, at any speed, down to where the build stands and for as long as the
    # recorded truck does: the last metre at walking pace and the gap it ends with count like any other.
    # (of the ranges that are ranges to a vehicle: every observation, and the steps where the room is reckoned to
    # one. Where the gap the stop ended with is not known, the room at a step is room to where the truck itself
    # came to stand, which is no vehicle: it is braked for, and it is not a gap or a contact.)
    of_vehicle = np.concatenate((np.full(len(grid), steps_to_vehicle), np.ones(len(seen[0]) + n_ended + n_held, dtype=bool)))
    if step_is_no_gap:
      of_vehicle[end] = False
    known = np.isfinite(gaps) & (at <= scene.hold_end) & of_vehicle
    if known.any():
      out["lead_gap_min_m"] = float(gaps[known].min())
      out["lead_clearance_min_m"] = float((gaps - margins)[known].min())
      out["lead_contact"] = float(out["lead_gap_min_m"] <= 0.0)
      if beside is not None:
        # The same gap with the way forward that HORIZON_S let go of put back (let_go): at each step and each
        # observation the worst of what the build had by then, as for the gap itself. Where the gap is known and
        # this is not a number, it is no number: nothing is said by leaving those out. (Reckoned value by value:
        # what was let go is a sum over the whole window, and where it has run out of numbers that is the answer
        # and not an error of the arithmetic.)
        with_gone = np.array([float(a) + float(b) for a, b in zip(travel, gone, strict=True)])
        put_back = by_the_hold(with_gone, at_end[0] + at_end[1] if at_end is not None else None)
        gaps_with_it = [float(rooms_then[i]) - float(put_back[i]) for i in np.flatnonzero(known)]
        with_it = [gap - float(margins[i]) for gap, i in zip(gaps_with_it, np.flatnonzero(known), strict=True)]
        reckoned = all(math.isfinite(x) for x in gaps_with_it + with_it)
        # (the gap itself, in metres to the vehicle, and what is over of it beyond the gap that has to stay free)
        beside["lead_gap_min_m"] = min(gaps_with_it) if reckoned else NAN
        beside["lead_clearance_min_m"] = min(with_it) if reckoned else NAN
        # The same two gaps read by the times themselves (clearance_readings), where that is another reading: the
        # gap by the figure and the gap with what was let go put back, each taken at two places with what the
        # build has at the times around the moment, and not at the times around the step the moment is
        # counted at.
        #
        # - A message of the radar sent after the window's last step is counted at that step, which lies before
        #   it, with the worst of what the build had by the two steps before the step: one step further back
        #   than the same message has where the window goes on and the step after it is a step. By its own time
        #   it lies between the last step and the moment the hold ends at, and has what the build has at
        #   those two.
        # - A rest between two steps is counted at the step after it, with the room at that step (less than at the
        #   rest by what the recorded truck has crept since) and the worst of what the build had by the two
        #   steps before. By their own times those are two moments. The rest has the gap at the rest and what
        #   the build has at that moment, followed to it as the hold's end is (projected, with an Ending). The
        #   step has the room at the step and what the build has at it, as every other step of the hold.
        #   (Where the hold ends before that step there is no such step, and nothing is read otherwise: the gap
        #   the hold ends with is counted in its place already.)
        #
        # Neither is ever less than the figure: both leave out only what the build had at a step before the
        # moment. They are no metrics, as the two above are none.
        by_time = between.copy()
        at_rest: tuple[float, float, float] | None = None  # (the gap at the rest, how much further along the build is there, what was let go)
        if scene.hold_ns is not None and len(grid):
          by_time[len(grid) + np.flatnonzero(seen[3] > int(ns(grid)[-1]))] = False
          step = scene.eval_end
          if (from_rest is not None and scene.gap is not None and scene.anchor_ns is not None and scene.rest_ns is not None and step >= 1
              and scene.eval_ns == scene.rest_ns and int(scene.rest_ns) < int(ns(grid)[step]) <= int(scene.hold_ns)):
            by_time[step] = False
            begins, rest_at = int(ns(grid)[step - 1]), int(scene.rest_ns)
            moment = Ending(step - 1, (rest_at - begins) / 1e9, scene.slowest_in(begins, rest_at), scene.covered(begins, rest_at), False)
            _, travel_to_rest, _, gone_to_rest = projected(scene, request, moment)
            at_rest = (max(scene.gap, 0.0) + scene.room_from(rest_at, scene.anchor_ns), float(travel_to_rest[step - 1]), float(gone_to_rest[step - 1]))
        if at_rest is not None or not np.array_equal(by_time, between):
          timely = by_the_hold(travel, at_end[0] if at_end is not None else None, by_time)
          timely_with = by_the_hold(with_gone, at_end[0] + at_end[1] if at_end is not None else None, by_time)
          read = [(float(rooms_then[i]) - float(timely[i]), float(rooms_then[i]) - float(timely_with[i]), float(margins[i])) for i in np.flatnonzero(known)]
          if at_rest is not None:
            read.append((at_rest[0] - at_rest[1], at_rest[0] - (at_rest[1] + at_rest[2]), min_gap_m))
          said = all(math.isfinite(x) for entry in read for x in entry)
          beside["by_time.lead_gap_min_m"] = min(a for a, _, _ in read) if said else NAN
          beside["by_time.lead_clearance_min_m"] = min(a - m for a, _, m in read) if said else NAN
          beside["by_time.with.lead_gap_min_m"] = min(b for _, b, _ in read) if said else NAN
          beside["by_time.with.lead_clearance_min_m"] = min(b - m for _, b, m in read) if said else NAN
        # And the same two gaps at the moments themselves (clearance_readings): every step, every message of the
        # radar, the rest and the moment the hold ends at, each with what the build has at that very moment and
        # nothing of a step before or after it.
        #
        # The figures, and the reading above, take the worst of what the build had around a moment. That is the
        # careful side of the moment and no measurement of it: a build that is falling behind has a smaller
        # gap by it than it had, and a smaller gap is not always the one a release is refused on (a miss
        # the baseline has as well is known and passes; three metres that are less with what was let go
        # put back are not cleared). So what the build has at the moment is worked out too.
        #
        # - At a step, it is what the build has by the end of the step before.
        # - At a message of the radar between two steps, at the rest and at the moment the hold ends at, it is
        #   what the build has when the step the moment lies in is followed as far as the moment (projected,
        #   with an Ending). That is one projection a moment, and it is done for every such message: what a
        #   build has inside a step does not lie between what it has at the step's two ends (ground of four
        #   seconds before is taken off or given back as the step goes), so no message is left out for what
        #   the build has around it.
        # - The rest is a moment of its own wherever the truck moves off afterwards, in the same step or later:
        #   the gap there is the gap at the rest, with what the build has at that moment.
        # - The gap the hold ends with is the room at that moment less what the build has there, in that order
        #   wherever the window ends. (The figure takes the truck's creep off the step's room and off the
        #   build's travel in one window and not in another, which comes to the same but for the last digit.)
        if scene.hold_ns is not None and len(grid) and hold_last is not None:
          stamps = ns(grid)
          at_step = np.concatenate(([0.0], travel[:-1])), np.concatenate(([0.0], with_gone[:-1]))  # (at each step's own time)

          def at_the_moment(sent: int) -> tuple[float, float]:
            """(how much further along the build is, the same with what was let go put back) at a moment after a step"""
            k = int(np.searchsorted(stamps, sent, side="right")) - 1
            begins = int(stamps[k])
            # (the truck has come to rest by a moment after its rest, and by none up to it: said by the moment's own
            #  time, and not by the step that stands for the rest, which is another step where the window ends early)
            rested = scene.rest_ns is not None and sent > int(scene.rest_ns)
            moment = Ending(k, (sent - begins) / 1e9, scene.slowest_in(begins, sent), scene.covered(begins, sent), rested)
            _, travel_to, _, gone_to = projected(scene, request, moment)
            return float(travel_to[k]), float(travel_to[k]) + float(gone_to[k])

          # Whether the truck has come to rest by a moment is said by the moment's own time (see followed). The car
          # says so in samples: from its last sample before the rest (L) to the rest (R) it may stand already, and
          # nothing says when in between it came to rest. Once it stands, ground a build covered before it last
          # stood still is not taken off it again, so when it came to rest decides what a build has from then on:
          # at every moment after, through the hold to where it ends. The stop is therefore read at both ends of
          # what the samples leave open, each as one history of the whole stop.
          #
          # - `standing`, the earliest: the truck stands from L on. Every step and part of a step from L on is
          #   followed as at rest, and the step L lies in is under way up to L. Nothing is taken off the build
          #   that any time of rest would have left it: the most travel, the least room.
          # - `to_rest`, the latest: the truck is under way until R itself and at rest from R on. The step R lies
          #   in is split there, also where the hold ends in that same step (which the stop at its moments
          #   follows as at rest from its first moment). The least travel, the most room.
          #
          # What is taken off in a part of a step is never more with the truck at rest in it than under way, so
          # for every time of rest from L to R a build has, at every moment, no more than `standing` and no less
          # than `to_rest` have, and its smallest gap lies between theirs. A release is asked with the candidate
          # at one end and the baseline at the other (compare.clearance_read_otherwise). Each is a reading of
          # its own where it is another than the stop at its moments. For a stop the system finished: one the
          # driver took over is read one way.
          # (the car's own samples that are vouched for, at the times it sent them: a step of the grid is no sample)
          marks = np.sort(ns(sig.raw("log", "carState", "t")[0][vouched(sig, "log", "carState")]))
          before_rest = None if scene.rest_ns is None else int(np.searchsorted(marks, int(scene.rest_ns), side="left")) - 1
          said_last = None if before_rest is None or before_rest < 0 else int(marks[before_rest])

          exact: list[tuple[float, float, float]] = []  # (the gap, with what was let go put back, the gap to stay free)
          rooms_of: list[float] = []                    # (the room each is reckoned from)
          # (what each is of: a step at its own time, a moment between two steps, the end of the hold, the
          #  figure where the hold's end has no room of its own; or nothing that is read again)
          wheres: list[tuple[str, int]] = []

          def entry_of(what: str, where: int, room: float, entry: tuple[float, float, float]) -> None:
            exact.append(entry)
            rooms_of.append(room)
            wheres.append((what, where))

          said = True
          for i in (int(x) for x in np.flatnonzero(known)):
            room, free = float(rooms_then[i]), float(margins[i])
            if i < len(grid) and i == hold_last:
              ends_in_it = int(scene.hold_ns) >= int(stamps[i])
              if ends_in_it:  # (the step at its own time, and the moment the hold ends at after it)
                entry_of("step", i, room, (room - float(at_step[0][i]), room - float(at_step[1][i]), free))
              final = ended if ends_in_it else at_end
              if hold_room is not None and final is not None:
                entry_of("end", 0, hold_room, (hold_room - final[0], hold_room - (final[0] + final[1]), free))
              else:  # (no rest to reckon the room from: as the figure has it)
                entry_of("figure", 0, room, (float(gaps[i]), float(rooms_then[i]) - float(put_back[i]), free))
            elif i < len(grid):
              entry_of("step", i, room, (room - float(at_step[0][i]), room - float(at_step[1][i]), free))
            elif i < len(grid) + len(seen[3]):
              sent = int(seen[3][i - len(grid)])
              k = int(np.searchsorted(stamps, sent, side="right")) - 1
              if k < 0:
                entry_of("", 0, room, (room, room, free))
              elif sent == int(stamps[k]):
                entry_of("step", k, room, (room - float(at_step[0][k]), room - float(at_step[1][k]), free))
              else:
                plain, with_it_there = at_the_moment(sent)
                entry_of("moment", sent, room, (room - plain, room - with_it_there, free))
            else:
              said = False  # (no stop the system finished has another kind of observation)
          if (from_rest is not None and scene.gap is not None and scene.anchor_ns is not None and scene.rest_ns is not None
              and scene.eval_ns == scene.rest_ns and int(stamps[0]) <= int(scene.rest_ns) <= int(scene.hold_ns)):
            rest_at = int(scene.rest_ns)
            k = int(np.searchsorted(stamps, rest_at, side="right")) - 1
            room = max(scene.gap, 0.0) + scene.room_from(rest_at, scene.anchor_ns)
            if rest_at == int(stamps[k]):
              entry_of("step", k, room, (room - float(at_step[0][k]), room - float(at_step[1][k]), min_gap_m))
            else:
              there = at_the_moment(rest_at)
              entry_of("moment", rest_at, room, (room - there[0], room - there[1], min_gap_m))
          said = said and bool(exact) and all(math.isfinite(x) for entry in exact for x in entry)
          beside["at_moments.lead_gap_min_m"] = min(a for a, _, _ in exact) if said else NAN
          beside["at_moments.lead_clearance_min_m"] = min(a - m for a, _, m in exact) if said else NAN
          beside["at_moments.with.lead_gap_min_m"] = min(b for _, b, _ in exact) if said else NAN
          beside["at_moments.with.lead_clearance_min_m"] = min(b - m for _, b, m in exact) if said else NAN

          def read_from(standing_from: int, to_its_end: Ending, at_its_end: float) -> list[tuple[float, float, float]]:
            """Every one of them with the recorded truck taken as standing from a moment on, to where the hold ends.

            The gap with what was let go put back is not reckoned again. What is taken off a build and what is
            let go of its way are one thing (let_go), so where it is with that put back is the same whenever the
            truck came to rest, and it is the stop at its moments that has it: taken from there, to the bit. A
            sum that puts back what it took off does not come to the same last digit, and three metres would be
            less than three by that."""
            last_of = to_its_end.step
            _, travel_to, _, _ = projected(scene, request, to_its_end._replace(at_rest=False, standing_from=standing_from))
            again = []
            for (what, where), room, entry in zip(wheres, rooms_of, exact, strict=True):
              if what == "step" and 1 <= where <= last_of + 1 and int(stamps[where]) > standing_from:
                again.append((room - float(travel_to[where - 1]), entry[1], entry[2]))  # (what the build has by the end of the step before)
              elif what == "moment" and where > standing_from and int(np.searchsorted(stamps, where, side="right")) - 1 <= last_of:
                k = int(np.searchsorted(stamps, where, side="right")) - 1
                begins = int(stamps[k])
                taken = Ending(k, (where - begins) / 1e9, scene.slowest_in(begins, where), scene.covered(begins, where), False, standing_from)
                again.append((room - float(projected(scene, request, taken)[1][k]), entry[1], entry[2]))
              elif what == "end":
                again.append((room - float(travel_to[last_of]), entry[1], entry[2]))
              elif what == "figure":  # (the figure's own gap there, by what the build has more or less at that moment)
                again.append((entry[0] - (float(travel_to[last_of]) - at_its_end), entry[1], entry[2]))
              else:  # (a moment by which the truck is under way either way: as the stop at its moments has it)
                again.append(entry)
            return again

          if (said and scene.takeover is None and said_last is not None and scene.rest_ns is not None and hold_ending is not None
              and ended is not None and said_last < int(scene.rest_ns) <= int(scene.hold_ns)):
            for prefix, standing_from in (("standing.", said_last), ("to_rest.", int(scene.rest_ns))):
              again = read_from(standing_from, hold_ending, ended[0])
              if again == exact:
                continue
              told = all(math.isfinite(x) for entry in again for x in entry)  # (what cannot be worked out is no number)
              beside[f"{prefix}lead_gap_min_m"] = min(a for a, _, _ in again) if told else NAN
              beside[f"{prefix}lead_clearance_min_m"] = min(a - m for a, _, m in again) if told else NAN
              beside[f"{prefix}with.lead_gap_min_m"] = min(b for _, b, _ in again) if told else NAN
              beside[f"{prefix}with.lead_clearance_min_m"] = min(b - m for _, b, m in again) if told else NAN

  # below walking pace the last metre decides nothing and the division runs away
  judging = np.isfinite(rooms) & (closings >= CREEP_SPEED) & (speeds >= CREEP_SPEED) & (at <= end) & ~gap_only
  if not judging.any():
    return out
  # The braking needed and the time left to reach the vehicle are worked out for every observation and the
  # extreme of each is taken by itself: the strongest braking, the shortest time. The nearest observation of
  # a step is not the one with the shortest time when another closes faster.
  required_of = braking_for(closings, rooms - margins)
  ttc_of = np.maximum(rooms, 0.0) / np.maximum(closings, 0.1)
  judged = np.zeros(end + 1, dtype=bool)
  judged[at[judging]] = True
  required, ttc = np.full(end + 1, -np.inf), np.full(end + 1, np.inf)
  np.maximum.at(required, at[judging], required_of[judging])
  np.minimum.at(ttc, at[judging], ttc_of[judging])
  # Every moment the build is not braking counts as "before it brakes": the approach up to the braking that
  # carries the stop, and equally the time after an earlier braking it let go of. The first frame of a
  # braking counts too. If it is braking at every judged moment, the first of them stands in.
  braked = np.zeros(end + 1, dtype=bool)
  for start, stop in braking:
    braked[start + 1:stop] = True
  before = judged & ~braked
  if not before.any():
    before = np.zeros(end + 1, dtype=bool)
    before[np.flatnonzero(judged)[0]] = True
  out["required_decel_at_onset"] = float(required[before].max())
  out["onset_ttc_s"] = float(min(ttc[before].min(), TTC_CAP))
  out["required_decel_peak"] = float(required[judged].max())
  return out


def with_what_was_let_go(sig: Signals, scenario: Mapping, bounds: Mapping) -> dict[str, float]:
  """The gap this build leaves behind a vehicle with the way forward put back that HORIZON_S let go of (let_go):
  lead_gap_min_m, the gap itself in metres to the vehicle, and lead_clearance_min_m, what is over of that gap
  beyond the gap that has to stay free (the setting min_stop_gap_m, as given here).

  The two metrics of those names are what the build's requests of the last HORIZON_S seconds make of the
  recorded stop. That is as far as a request on recorded inputs is followed, and it is what a build is compared
  and held to a limit on. It is no statement that the room was there: a build that gained ground on the recorded
  truck more than HORIZON_S before it stood has that ground taken off again, and one that was made faster and
  never took it back is taken to be as fast as the recorded truck from then on. With either put back the build
  stands further forward, never further back, so neither figure here is ever more than the metric: they are
  the least room the build can be said to have kept if nothing of its way forward is let go, and nothing more
  is credited for where it stayed behind than HORIZON_S credits.

  These are not metrics: they are not compared between builds, no tolerance or declaration applies to them and
  no manifest names them. A release asks them whether a gap that holds would still hold (compare.evaluate).
  Empty where the build has no gap to a vehicle; not numbers where what was let go cannot be reckoned."""
  beside: dict[str, float] = {}
  stop_metrics(sig, Scene(sig, scenario), float(bounds.get("min_stop_gap_m", 0.0)), beside)
  return {name: value for name, value in beside.items() if not name.startswith(("by_time.", "at_moments.", "standing.", "to_rest."))}


def clearance_readings(sig: Signals, scenario: Mapping, bounds: Mapping) -> dict[str, dict]:
  """The gap this build leaves behind a vehicle, read every way the same stop can be read by where its moments
  lie among the steps and where its window ends. Per reading: lead_gap_min_m and lead_clearance_min_m, and under
  "with" the same two with what was let go put back (with_what_was_let_go).

  - "as measured": the two metrics as this window has them, and with_what_was_let_go.
  - "by the times": the same with a message of the radar sent after the window's last step, and a rest between
    two steps with the step after it, each taken with what the build has at its own time (see stop_metrics).
    Only where that is another reading.
  - "to the moving off": as measured in the window that ends at the moment the recorded truck moves off after
    its rest, where this window goes on after that. What is recorded after that moment is of no stop, and the
    stop is the same one in both windows: what the shorter one measures of it is a measurement of it.
  - "at the moments": every step, every message of the radar, the rest and the moment the hold ends at, each
    with what the build has at that very moment (see stop_metrics). The other readings are on the careful
    side of a moment; this one is the moment. For a stop the system finished.

  - "at the moments, standing" and "at the moments, to the rest": the stop at its moments at the two ends of
    what the car's samples leave open. From the car's last sample before the rest to the rest, nothing says
    when the truck came to rest; the first has it standing from that last sample on, the second under way until
    the rest itself, each through the whole hold to where it ends (see stop_metrics). A build has the least
    room in the first and the most in the second, whenever the truck came to rest. Each only where it is
    another reading than the stop at its moments, and for a stop the system finished.

  Each also has lead_contact, which is what its gap says: at the vehicle, or past it, or not.

  A step is 10 ms and a moment lies where it lies. The metrics count a moment at a step with the worst of what a
  build had by the steps around it, which is a figure to compare two builds by and to hold to a limit: it is on
  the careful side of the moment, by up to a step of the build's travel, and by which step depends on where the
  window's last step lies. A build that is falling behind has a smaller gap by it than it had. That is no
  leniency by itself. But whether a gap is three metres is asked of that figure, and what follows from the answer
  does not always follow the figure down: a gap under three metres that the baseline has as well is known and
  passes, and one of three metres that is less than that with what was let go put back is not cleared for a
  release (compare.clearance_unsaid). So the same stop can be refused a release in one window and given it in
  another. These readings are what a release is asked again by (compare.evaluate): each is the same for every
  window that holds the stop to the moment the truck moves off.

  They are not metrics: they are not compared between builds as such, no manifest names them, and nothing but a
  release asks them. Empty where the build has no gap to a vehicle."""
  def read(of: Mapping) -> tuple[dict[str, float], dict[str, float]]:
    beside: dict[str, float] = {}
    return stop_metrics(sig, Scene(sig, of), float(bounds.get("min_stop_gap_m", 0.0)), beside), beside

  names = ("lead_gap_min_m", "lead_clearance_min_m")

  def reading(plain: Mapping, with_it: Mapping) -> dict:
    gap = plain.get("lead_gap_min_m", NAN)
    return {**{name: plain.get(name, NAN) for name in names}, "lead_contact": float(gap <= 0.0) if math.isfinite(gap) else NAN,
            "with": {name: with_it.get(name, NAN) for name in names}}

  measured, beside = read(scenario)
  if not all(name in measured for name in names):
    return {}
  out = {"as measured": reading(measured, beside)}
  told = (("by_time.", "by the times"), ("at_moments.", "at the moments"), ("standing.", "at the moments, standing"),
          ("to_rest.", "at the moments, to the rest"))
  for prefix, name in told:
    if any(key.startswith(prefix) for key in beside):
      out[name] = reading({key: beside[f"{prefix}{key}"] for key in names}, {key: beside[f"{prefix}with.{key}"] for key in names})
  moved_off = Scene(sig, scenario).moved_off_ns
  w0, w1 = window_of(scenario)
  if moved_off is not None and ns_of(w0) < moved_off < ns_of(w1):
    out["to the moving off"] = reading(*read({**scenario, "window": [w0, moved_off / 1e9]}))
  return out


def clearance_with_what_was_let_go(sig: Signals, scenario: Mapping, bounds: Mapping) -> float | None:
  """lead_clearance_min_m with what was let go put back (with_what_was_let_go); None where there is none."""
  return with_what_was_let_go(sig, scenario, bounds).get("lead_clearance_min_m")


def long_metrics(sig: Signals, scene: Scene) -> dict[str, float]:
  """Longitudinal control over the whole window, the stop and what comes after it included."""
  # a request the recording build had in force and this build, on the same inputs, does not: for as long as
  # their own frames say so, from the first that shows it to the first that does not (see Timeline)
  line = timeline(sig, *window_of(scene.scenario), scene.grid, ("log", "wire/accel"), ("out", "wire/accel"))
  return {"long_active_lost_longest_s": line.longest(wire_on(sig, line.t, "log", "accel") & ~wire_on(sig, line.t, "out", "accel"), through=True)}


def lead_metrics(sig: Signals, scene: Scene) -> dict[str, float]:
  grid = scene.grid
  if not sig.has("out", "radarState"):
    return {}
  span = slice(0, scene.eval_end + 1)
  present = lead_seen(sig, grid, "out")[span]
  d_rel = sig.on(grid, "out", "radarState", "lead0.dRel")[span]
  out = {"lead_present_share": float(present.mean()) if len(present) else NAN}
  first = np.flatnonzero(present)
  if len(first):
    out["lead_select_s"] = float(first[0] * DT)
    out["lead_select_range_m"] = float(d_rel[first[0]])
    out["lead_missing_after_select_s"] = float((~present[first[0]:]).sum() * DT)
  else:
    out["lead_select_s"] = out["lead_select_range_m"] = out["lead_missing_after_select_s"] = NAN
  return out


def learner_metrics(sig: Signals, scene: Scene) -> dict[str, float]:
  out = {}
  for name, column in (("angle_offset_deg", "angleOffsetDeg"), ("angle_offset_average_deg", "angleOffsetAverageDeg"),
                       ("steer_ratio", "steerRatio"), ("stiffness_factor", "stiffnessFactor")):
    # (what its last valid message of the window said, one after the last step included: see last_said)
    out[f"{name}_end"] = last_said(sig, "out", "vehicleParameters", column, window_of(scene.scenario)[1]) if len(scene.grid) else NAN
  return out


def build_metrics(sig: Signals, scenario: Mapping, bounds: Mapping) -> dict[str, float]:
  scene = Scene(sig, scenario)
  out = steering_metrics(sig, scene, float(bounds.get("steer_limit_deg", 90.0)))
  out.update(long_metrics(sig, scene))
  out.update(stop_metrics(sig, scene, float(bounds.get("min_stop_gap_m", 0.0))))
  out.update(lead_metrics(sig, scene))
  out.update(learner_metrics(sig, scene))
  curvature = held(sig, scene.grid, "out", "carControl", "curvature")
  out["curvature_abs_peak"] = float(np.nanmax(np.abs(curvature))) if np.isfinite(curvature).any() else NAN
  return out


def paired_metrics(base: Signals, cand: Signals, scenario: Mapping, prefixes: tuple[str, str] = ("out", "out")) -> dict[str, float]:
  """Candidate minus baseline, frame by frame. With prefixes ("log", "out") the same code measures how closely
  one build's replay reproduces its own recording."""
  return paired(base, cand, scenario, prefixes)[0]


def paired(base: Signals, cand: Signals, scenario: Mapping, prefixes: tuple[str, str] = ("out", "out"),
           lost: dict[str, int] | None = None) -> tuple[dict[str, float], dict[str, int]]:
  """The paired metrics, and for each one the number of frames it rests on. A metric without frames has no
  value; the count says that this is why.

  lost, when given, is filled with the frames a difference should cover and cannot: both sides have the thing
  compared there (a lead, a request in force) and a value of it is not a number. Left out of the difference
  without a word, such frames would pass as agreement.

  Longitudinal metrics come twice. The plain ones cover the approach, up to the recorded rest or the driver's
  takeover, where the stop metrics are worked out. The "departure" ones cover the rest of the window:
  standing, and moving off again."""
  scene = Scene(cand, scenario)
  grid = scene.grid
  pb, pc = prefixes
  out: dict[str, float] = {}
  frames: dict[str, int] = {}

  def both(name, column):
    # What a step holds of a series of messages is its last one that is valid (see held), on either side: a
    # controller's message that is not valid switches nothing and asks for nothing, and a planner's or a radar's
    # says nothing either. It does not end a difference that the last valid message before it shows: that holds
    # until a valid message says otherwise. (The frames on the wire are read as they were sent: see wire_on.)
    if not name.startswith("wire/"):
      return held(base, grid, pb, name, column), held(cand, grid, pc, name, column)
    return base.on(grid, pb, name, column), cand.on(grid, pc, name, column)

  def on(name):
    return wire_on(base, grid, pb, name), wire_on(cand, grid, pc, name)

  def spread(name, diff, mask, keys=("median", "p95abs"), present=True):
    values = stats(diff, mask)
    for key in keys:
      out[f"{name}_{key}"] = values[key]
      frames[f"{name}_{key}"] = int((mask & np.isfinite(diff)).sum())
    # present: the mask says both sides have the thing compared, so every frame of it has to have a value
    if present and lost is not None and (mask & ~np.isfinite(diff)).any():
      lost[name] = int((mask & ~np.isfinite(diff)).sum())

  def part(name, mask, of):
    out[name] = share(mask, of)
    frames[name] = int(of.sum())

  def seconds(name, mask, of):
    out[name] = float((mask & of).sum() * DT)
    frames[name] = int(of.sum())

  b_on, c_on = on("angle")
  b_cmd, c_cmd = both("wire/angle", "cmd")
  spread("wire_angle_diff", difference(c_cmd, b_cmd), b_on & c_on, ("median", "mean", "p95abs"))
  spread("wire_angle_diff_highway", difference(c_cmd, b_cmd), b_on & c_on & (scene.v >= 25.0) & (np.abs(scene.wheel) < LANE_MAX_WHEEL), ("median",))
  b_tq, c_tq = on("torque")
  b_lat, c_lat = (truthy(x) for x in both("carControl", "latActive"))
  # where either build wants steering, or the recording had it
  wanted = (b_lat | c_lat | scene.logged_lat) & scene.moving
  part("lat_active_mismatch_share", b_lat != c_lat, wanted)
  part("angle_channel_mismatch_share", b_on != c_on, wanted)
  part("torque_channel_mismatch_share", b_tq != c_tq, wanted)
  # A channel in force where nobody steers (no build has steering active there and the recording had none, or
  # the truck stands) is on the wire all the same. The shares above do not see it; this counts it.
  seconds("angle_channel_unwanted_mismatch_s", b_on != c_on, ~wanted)
  seconds("torque_channel_unwanted_mismatch_s", b_tq != c_tq, ~wanted)
  # the torque request itself, sign included: a request of the same size the other way is a different request
  b_torque, c_torque = both("wire/torque", "cmd")
  spread("wire_torque_diff", difference(c_torque, b_torque), b_tq & c_tq, ("median", "mean", "p95abs"))
  # a sign is compared wherever both requests are large enough to have one, however few frames that is
  signed = b_tq & c_tq & (np.abs(b_torque) >= TORQUE_SIGN_FLOOR) & (np.abs(c_torque) >= TORQUE_SIGN_FLOOR)
  part("wire_torque_sign_mismatch_share", np.sign(b_torque) != np.sign(c_torque), signed)
  b_curv, c_curv = both("carControl", "curvature")
  spread("curvature_diff", difference(c_curv, b_curv), b_lat & c_lat)

  approach = np.arange(len(grid)) <= scene.eval_end
  b_long, c_long = (truthy(x) for x in both("carControl", "longActive"))
  b_acc, c_acc = both("carControl", "accel")
  # the acceleration on the wire and whether it is in force
  b_wire, c_wire = on("accel")
  b_req, c_req = both("wire/accel", "cmd")
  b_plan, c_plan = both("longitudinalPlan", "aTarget")
  for label, span in (("", approach), ("_departure", ~approach)):
    spread(f"accel_request{label}_diff", difference(c_acc, b_acc), b_long & c_long & span)
    spread(f"wire_accel{label}_diff", difference(c_req, b_req), b_wire & c_wire & span)
    part(f"accel_channel{label}_mismatch_share", b_wire != c_wire, (b_wire | c_wire | scene.logged_on) & span)
    part(f"long_active{label}_mismatch_share", b_long != c_long, (b_long | c_long | scene.logged_on) & span)
    spread(f"plan_accel{label}_diff", difference(c_plan, b_plan), span, present=False)

  # Whether the two agree on a vehicle ahead is asked of the message in force at each step. Where both are valid,
  # they agree where they say the same (lead_seen). A build whose message there is not valid is not agreed
  # with by one whose message is, whatever either says and whatever its last valid one said: a message that is
  # not valid does not say that no vehicle is ahead, and a vehicle it shows is not the open road a valid
  # message of the other build shows. Where neither is valid, neither says anything there, and they agree
  # where their last valid messages do.
  b_lead, c_lead = lead_seen(base, grid, pb), lead_seen(cand, grid, pc)
  b_ok, c_ok = truthy(base.on(grid, pb, "radarState", "msgValid")), truthy(cand.on(grid, pc, "radarState", "msgValid"))
  b_last, c_last = (truthy(x) for x in both("radarState", "lead0.status"))
  apart = np.where(b_ok & c_ok, b_lead != c_lead, np.where(b_ok | c_ok, True, b_last != c_last))
  part("lead_mismatch_share", apart, np.ones(len(grid), dtype=bool))
  # How far the vehicle is, is compared wherever both hold one by their last valid message, with the range that
  # message gave: a message that is not valid does not take the steps it is in force at out of the comparison,
  # which would end a difference there that the valid message before it shows. (This is the comparison of two
  # outputs step by step. What a stop is judged by is not read this way: the gap at the moment of rest or
  # takeover is the radar's message in force at that moment, which has to be valid: see Scene.)
  b_held, c_held = b_last, c_last
  b_range, c_range = both("radarState", "lead0.dRel")
  spread("lead_range_diff", difference(c_range, b_range), b_held & c_held, ("p95abs",))
  w1 = window_of(scenario)[1]
  b_off, c_off = last_said(base, pb, "vehicleParameters", "angleOffsetDeg", w1), last_said(cand, pc, "vehicleParameters", "angleOffsetDeg", w1)
  out["angle_offset_diff_end"] = float(c_off - b_off) if len(grid) else NAN
  frames["angle_offset_diff_end"] = int(len(grid) > 0 and np.isfinite(c_off - b_off))
  return out, frames


# What a replay is compared with when it is held against its own recording, beyond what every output has.
RECORDED_FOR_FIDELITY = {
  ("log", "carControl"): ("accel", "curvature"),
  ("log", "longitudinalPlan"): ("aTarget",),
  ("log", "radarState"): ("lead0.status", "lead0.dRel"),
}


def fidelity_problems(sig: Signals, scenario: Mapping) -> list[str]:
  """Why a replay cannot be held against its own recording: the recording lacks what it would be compared with.
  A series that is missing would otherwise be compared as if it held nothing."""
  t0, t1 = window_of(scenario)
  out = []
  for (prefix, name), columns in RECORDED_FOR_FIDELITY.items():
    out += series_problems(sig, prefix, name, columns, t0, t1)
  return out


def channels_used(sig: Signals, scenario: Mapping) -> dict[str, bool]:
  """Which requests were in force at any time in the window, in the recording or in this build's replay."""
  grid = make_grid(*window_of(scenario))
  return {name: bool(wire_on(sig, grid, "log", name).any() or wire_on(sig, grid, "out", name).any()) for name in ("angle", "torque", "accel")}


def recorded_metrics(sig: Signals, scenario: Mapping) -> dict[str, float]:
  """What happened in the recording. These describe the build that made it, in closed loop, driver included."""
  scene = Scene(sig, scenario)
  grid = scene.grid
  out: dict[str, float] = {}
  left = sig.on(grid, "log", "modelV2", "laneLeftY")
  right = sig.on(grid, "log", "modelV2", "laneRightY")
  driver = [car_held(sig, grid, column) for column in LANE_DRIVER_COLUMNS]
  assisted = truthy(held(sig, grid, "log", "carControl", "latActive"))

  # What it takes to sit in the lane, said once for each source, of values at any moments: those a step or a mark
  # holds, and those of the source's own samples one by one.
  def car_in_lane(speed, wheel, left_blinker, right_blinker, hand):
    return ((np.nan_to_num(speed) >= LANE_MIN_SPEED) & (np.abs(np.nan_to_num(wheel)) < LANE_MAX_WHEEL)
            & ~(truthy(left_blinker) | truthy(right_blinker)) & ~truthy(hand))

  def lines_of_a_lane(lane):
    apart = lane["laneRightY"] - lane["laneLeftY"]
    sure = np.minimum(np.nan_to_num(lane["laneLeftProb"]), np.nan_to_num(lane["laneRightProb"]))
    return (sure >= LANE_MIN_PROB) & (apart > 2.8) & (apart < 4.4)

  def valid(flag):
    return np.isfinite(flag) & (flag > 0.5)  # (a flag that is no number does not say the message is valid)

  car_columns = ("vEgo", "steeringAngleDeg", *LANE_DRIVER_COLUMNS)

  def sat(at):
    """Whether the truck sat in its lane at each of these moments, by measurement: assisted, at speed, the wheel
    near straight, confident lane lines a lane apart, no blinker and no hand on the wheel, and the lane lines,
    the car's state and the controller's each in a message that is valid then. A moment that holds one that is
    not valid is not one it sat in its lane at, whatever the last valid message before it said."""
    out = (truthy(held(sig, at, "log", "carControl", "latActive")) & car_in_lane(*(car_held(sig, at, column) for column in car_columns))
           & lines_of_a_lane({column: sig.on(at, "log", "modelV2", column) for column in LANE_COLUMNS}))
    for name in ("modelV2", "carState", "carControl"):
      for column in ("msgValid", "canValid") if name == "carState" else ("msgValid",):
        out &= valid(sig.on(at, "log", name, column))
    return out

  def said_no(line):
    """The marks at which a sample of one of the sources says by itself that the truck did not sit in its lane:
    a blinker on, a hand on the wheel, the lane lines gone, no assistance, or a message that is not valid. Every
    sample is asked and not only the one a mark holds, which is the last of its time: a blinker switched on and
    off in two samples of one time was on, and the stretch before it ends there."""
    out = np.zeros(len(line.ns), dtype=bool)
    lines = lambda *values: lines_of_a_lane(dict(zip(LANE_COLUMNS, values, strict=True)))  # noqa: E731
    for name, columns, says in (("carState", car_columns, car_in_lane), ("modelV2", LANE_COLUMNS, lines), ("carControl", ("latActive",), truthy)):
      t, _ = sig.raw("log", name, "t")
      # (a column that is missing, or not as long as the series, gives no value: no sample of it says the truck sat there)
      values = [v if len(v) == len(t) else np.full(len(t), NAN) for v in (sig.raw("log", name, column)[1] for column in columns)]
      flags = [sig.raw("log", name, column)[1] for column in (("msgValid", "canValid") if name == "carState" else ("msgValid",))]
      sound = np.ones(len(t), dtype=bool)
      for flag in flags:
        sound &= valid(flag) if len(flag) == len(t) else False
      if len(t):
        out |= line.marks_of(ns(t[~(sound & says(*values))]))
    return out

  # Where the truck sat is judged only where it sat there for LANE_MIN_S without a break, and a break is whatever
  # the sources' own messages say between them, not only what a step holds: a blinker, a hand on the wheel, or a
  # message that is not valid ends the stretch at its own moment, also where a valid one follows before the next
  # step, and also where one follows at the very same time. Seconds of sitting in the lane that only add up to
  # it, with breaks between them, are not that time.
  line = timeline(sig, *window_of(scenario), grid, ("log", "modelV2"), ("log", "carState"), ("log", "carControl"))
  sat_at = sat(line.t)
  eligible = sat_at[line.steps]
  # Lane lines that stop, start late or are not valid are not where the truck sat: a last value held is no
  # measurement, and nothing is worked out from it. The same goes for the blinkers and the driver's hands: a
  # frame without their value is not a frame in which they were off.
  window = [float(x) for x in scenario["window"]]
  lanes_known = (not series_problems(sig, "log", "modelV2", LANE_COLUMNS, *window, held=False)
                 and not series_problems(sig, "log", "carState", LANE_DRIVER_COLUMNS, *window, held=False)
                 and all(bool(np.isfinite(values).all()) for values in driver))
  out["lane_eligible_s"] = line.longest(sat_at, cuts=said_no(line)) if lanes_known else NAN
  if lanes_known and out["lane_eligible_s"] >= LANE_MIN_S and eligible.any():
    # positive: the truck sits left of the middle of its lane
    offset = (left + right)[eligible] / 2.0
    out["lane_offset_median_m"] = float(np.median(offset))
    out["lane_offset_abs_median_m"] = float(abs(np.median(offset)))
    out["lane_offset_abs_p95_m"] = float(np.percentile(np.abs(offset), 95))
  else:
    out["lane_offset_median_m"] = out["lane_offset_abs_median_m"] = out["lane_offset_abs_p95_m"] = NAN
  moving_assisted = assisted & scene.moving
  wheel_rate = car_held(sig, grid, "steeringRateDeg")
  # without the recorded rate everywhere it is needed there is nothing to judge: a missing rate is not a still wheel
  known = moving_assisted.any() and bool(np.isfinite(wheel_rate[moving_assisted]).all())
  rate = np.where(moving_assisted, np.nan_to_num(wheel_rate), 0.0)
  n = max(int(round(RATE_WINDOW_S * GRID_HZ)), 1)
  rate = np.convolve(rate, np.ones(n) / n, mode="same") if len(rate) > n else rate
  out["wheel_rate_peak"] = float(np.abs(rate).max()) if known else NAN
  out["wheel_reversals"] = float(reversals(rate, RATE_DEADBAND)) if known else NAN
  out["driver_braked"] = float(scene.takeover is not None)
  # (the strongest the car measured under the system, by every sample it vouches for and not only those a
  # step holds: a peak between two steps is as much one)
  t0, t1 = window_of(scenario)
  car_t, car_a = sig.raw("log", "carState", "aEgo")
  control_t, active = sig.raw("log", "carControl", "longActive")
  decel = -scene.a[truthy(held(sig, grid, "log", "carControl", "longActive"))]
  if len(car_t) and len(car_a) == len(car_t) and len(control_t) and len(active) == len(control_t):
    kept = in_force(car_t, t0, t1) & car_vouched(sig) & np.isfinite(car_a)
    sound = vouched(sig, "log", "carControl")  # (under the system by the controller's last valid message)
    control_t, active = control_t[sound], active[sound]
    at = np.searchsorted(control_t, car_t[kept], side="right") - 1
    under = (at >= 0) & truthy(active[np.maximum(at, 0)]) if len(control_t) else np.zeros(int(kept.sum()), dtype=bool)
    decel = np.concatenate((decel, -car_a[kept][under]))
  out["measured_decel_peak"] = float(decel.max()) if len(decel) else NAN
  return out
