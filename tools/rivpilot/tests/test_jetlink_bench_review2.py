"""Regressions from the fifth review of the offline JetLink bench: counts that use every frame, what was really sent,
a handover window counted in slots, the stricter rules for a model's first frames, a model's name held to its files, and a few bounded checks beside them (the
width of a reference output before its state is kept, identity as bytes, the optional lead's shape, an action time
as the float32 that is stored). The helpers are test_jetlink_bench's."""
import argparse
import contextlib
import io
import re
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, runner, segment, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SYNTHETIC_NBYTES, SYNTHETIC_SHA256, Backend, BackendError, SyntheticBackend
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, REFERENCE, STAND_IN_INFO, THRESHOLDS, Case, inputs_for, paced, strict_json

UNPACED = timing.Thresholds(rate_hz=0.0)


class TestCountsUseEveryFrame(Case):
  def test_a_late_reply_inside_the_warmup_is_counted_everywhere_a_reply_is_counted(self):
    frames, _ = paced(lambda index: 60.0 if index == 0 else 20.0, n=20)
    summary = timing.summarize(frames, THRESHOLDS, warmup=10)
    self.assertEqual((summary['counts'][timing.LATE], summary['missed_deadlines']), (1, 1))
    # the counts of replies over each threshold are of the same frames as the statuses: the late one is in both
    self.assertEqual((summary['over_late_threshold'], summary['over_budget']), (1, 1))
    self.assertEqual(summary['over_late_threshold'], summary['counts'][timing.LATE])

  def test_the_warmup_leaves_the_same_frames_out_of_every_distribution(self):
    frames, _ = paced(lambda index: 60.0 if index == 0 else 20.0, n=20)
    summary = timing.summarize(frames, THRESHOLDS, warmup=10)
    for name in ('latency_ms', 'slot_to_reply_ms', 'send_slip_ms', 'server_ms'):
      self.assertEqual(summary[name]['n'], 10, name)
    # the 60 ms reply is in none of them, and neither is its send
    self.assertAlmostEqual(summary['latency_ms']['max'], 20.0, places=6)
    self.assertAlmostEqual(summary['slot_to_reply_ms']['max'], 20.0, places=6)
    self.assertEqual((summary['warmup']['send_slips_left_out'], summary['warmup']['send_slips_kept']), (10, 10))

  def test_a_slow_send_inside_the_warmup_is_not_in_the_send_slip(self):
    # frame 0 takes 66 ms: frame 1's slot has begun, and it goes out 16 ms into it
    frames, _ = paced(lambda index: 66.0 if index == 0 else 10.0, n=30)
    self.assertAlmostEqual(timing.summarize(frames, THRESHOLDS, warmup=0)['send_slip_ms']['max'], 16.0, places=6)
    self.assertAlmostEqual(timing.summarize(frames, THRESHOLDS, warmup=5)['send_slip_ms']['max'], 0.0, places=6)

  def test_with_no_warmup_nothing_changes(self):
    frames, _ = paced(lambda index: 48.0 if index in (3, 4) else 20.0, n=30)
    summary = timing.summarize(frames, THRESHOLDS, warmup=0)
    self.assertEqual((summary['over_late_threshold'], summary['counts'][timing.LATE], summary['send_slip_ms']['n']), (2, 2, 30))


class NoWord(SyntheticBackend):
  """A backend whose failure does not say where in the exchange it happened."""

  def infer(self, frame_id, warped, packed, reset, hold_s):
    if self.index == 5:
      raise BackendError('something failed')
    return super().infer(frame_id, warped, packed, reset, hold_s)


class TestWhatWasSent(Case):
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 12)
  COUNTS = ('frames_requested', 'frames_attempted', 'frames_sent', 'frames_send_unknown', 'frames_not_sent', 'frames_receive_failed',
            'frames_not_reached', 'frames_answered')

  def identities(self, backend: Backend) -> tuple[list[timing.Frame], dict]:
    digests = runner.frame_digests(self.SOURCE, 12)
    inputs = runner.input_identity(self.SOURCE, 12, digests)
    frames, _ = runner.run(backend, self.SOURCE, UNPACED)
    return frames, {**inputs, **runner.coverage_identity(inputs, self.SOURCE.warped_shape, digests, frames)}

  def first(self, n: int) -> str | None:
    return runner.set_identity('synthetic', self.SOURCE.warped_shape, runner.frame_digests(self.SOURCE, 12), range(n))

  def test_a_send_that_failed_before_writing_is_not_a_frame_sent(self):
    frames, inputs = self.identities(SyntheticBackend(faults={5: 'unsent'}, sleep=lambda seconds: None))
    self.assertEqual((frames[-1].status, frames[-1].submission), (timing.ERROR, timing.NOT_SENT))
    self.assertEqual([inputs[key] for key in self.COUNTS], [12, 6, 5, 0, 1, 0, 6, 5])
    # five frames went out, and the identity of what was sent is of those five
    self.assertEqual((inputs['sent_sha256'], inputs['attempted_sha256']), (self.first(5), self.first(6)))
    self.assertEqual(inputs['answered_sha256'], inputs['sent_sha256'])

  def test_a_send_that_failed_while_writing_is_unknown_not_sent_and_not_unsent(self):
    frames, inputs = self.identities(SyntheticBackend(faults={5: 'torn'}, sleep=lambda seconds: None))
    self.assertEqual(frames[-1].submission, timing.UNKNOWN)
    self.assertEqual([inputs[key] for key in self.COUNTS], [12, 6, 5, 1, 0, 0, 6, 5])
    self.assertEqual(inputs['sent_sha256'], self.first(5))

  def test_a_failure_reading_the_answer_is_a_frame_that_went_out(self):
    frames, inputs = self.identities(SyntheticBackend(faults={5: 'error'}, sleep=lambda seconds: None))
    self.assertEqual(frames[-1].submission, timing.CONFIRMED)
    self.assertEqual([inputs[key] for key in self.COUNTS], [12, 6, 6, 0, 0, 1, 6, 5])
    self.assertEqual((inputs['sent_sha256'], inputs['answered_sha256']), (self.first(6), self.first(5)))

  def test_a_failure_that_cannot_say_where_is_not_assumed_to_be_after_the_send(self):
    frames, inputs = self.identities(NoWord(sleep=lambda seconds: None))
    self.assertEqual((frames[-1].submission, inputs['frames_sent'], inputs['frames_send_unknown']), (timing.UNKNOWN, 5, 1))

  def test_every_ordinary_frame_is_confirmed_and_a_skipped_one_was_never_attempted(self):
    frames, _ = paced(latency_ms=lambda index: 116.0, n=30)
    self.assertEqual({f.submission for f in frames if f.status == timing.SKIPPED}, {None})
    self.assertEqual({f.submission for f in frames if f.status != timing.SKIPPED}, {timing.CONFIRMED})
    timed_out, _ = paced(faults={3: 'missing'}, n=10)
    self.assertEqual((timed_out[3].status, timed_out[3].submission), (timing.MISSING, timing.CONFIRMED))

  def test_a_frame_the_reference_refuses_never_reached_the_model(self):
    backend, _session = base.TestRecurrentState().stateful()
    frame_id, warped, packed = self.SOURCE.get(0)
    spoiled = packed.copy()
    spoiled[0] = np.nan
    with self.assertRaises(BackendError) as refused:
      backend.infer(frame_id, warped, spoiled, reset=True, hold_s=1.0)
    self.assertEqual(refused.exception.stage, backends.BEFORE_SEND)

  def test_the_counts_must_reconcile_before_anything_is_compared(self):
    helper = base.TestCompare()
    helper.setUp()

    def refusal(**changes: Any) -> str:
      run = helper.run_data(helper.outputs)
      run['inputs'] = {**inputs_for(40), **changes}
      result = compare.parity(helper.run_data(helper.outputs), run)
      self.assertFalse(result['passed'], changes)
      self.assertEqual(result['frames_compared'], 0)
      return ' '.join(result['problems'])

    other = 'd' * 64
    self.assert_in('the frame counts do not add up', refusal(frames_attempted=39))
    self.assert_in('the frame counts do not add up', refusal(frames_send_unknown=1))
    self.assert_in('the frame counts do not add up', refusal(frames_receive_failed=1))
    self.assert_in('inputs.frames_attempted and inputs.frames_sent are 40 and 40 frames, and their identities are not', refusal(attempted_sha256=other))
    # a record that adds up, of a run in which one frame may or may not have gone: not a run to compare
    unknown = {'frames_sent': 39, 'frames_send_unknown': 1, 'frames_answered': 39, 'sent_sha256': other, 'answered_sha256': other}
    self.assert_in('39 were sent (1 may have been, 0 were not, 0 skipped, 0 not reached) and 39 answered: the outputs do not stand for what was asked',
                   refusal(**unknown))

  def test_the_command_line_says_what_it_could_not_confirm(self):
    real = cli.SyntheticBackend
    torn = lambda latency_ms: real(latency_ms, faults={7: 'torn'}, sleep=lambda seconds: None)   # noqa: E731
    with mock.patch.object(cli, 'SyntheticBackend', torn), tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()) as said:
      code = cli.main(['bench', '--backend', 'synthetic', '--rate', '0', '--n', '20', '--out', str(Path(directory) / 'r.json')])
      report = strict_json((Path(directory) / 'r.json').read_text())
    self.assertEqual(code, 1)
    self.assert_in('frames: 20 asked for, 7 sent, 0 skipped, 12 not reached, 7 answered', said.getvalue())
    self.assert_in('of 8 frames the bench tried to send, 0 failed before anything was written and 1 failed in the send', said.getvalue())
    self.assertEqual((report['inputs']['frames_attempted'], report['inputs']['frames_send_unknown'], report['frames'][-1]['submission']), (8, 1, 'unknown'))


def held(indices, n: int, thresholds: timing.Thresholds = THRESHOLDS) -> list[timing.Frame]:
  """A run of `n` frames at their slots, late at `indices` and on time everywhere else."""
  return scored([timing.LATE if i in indices else timing.OK for i in range(n)], thresholds)


def scored(statuses: list[str], thresholds: timing.Thresholds = THRESHOLDS) -> list[timing.Frame]:
  """Frames at their slots with these statuses: 20 ms for a reply in time, 48 ms for a late one, none for the rest."""
  frames = []
  for i, status in enumerate(statuses):
    took = {timing.OK: 20.0, timing.LATE: 48.0}.get(status)
    sent = None if status == timing.SKIPPED else i * thresholds.period_s
    frames.append(timing.Frame(i, 1000 + i, status, i * thresholds.period_s, sent, took, slot_latency_ms=took,
                               waited_ms=46.0 if status == timing.MISSING else None))
  return frames


class PinnedHolds:
  """JetlinkModelState's bookkeeping of held frames at the pinned commit, statement for statement (_note_hold), on
  exact times: a second way to the same answer, to hold timing.handovers to."""
  HOLDS_IN_A_ROW, HOLDS_ALLOWED, HOLD_WINDOW, PROVING_FRAMES, SETTLING_FRAMES = 5, 20, 10, 20, 3

  def __init__(self):
    self._frame_id = 0
    self._holds: list[Fraction] = []
    self._holds_in_a_row = 0

  def note_hold(self, held: bool, now: Fraction) -> str | None:
    if not held:
      self._holds_in_a_row = 0
      return None
    self._holds.append(now)
    while now - self._holds[0] > self.HOLD_WINDOW:
      self._holds.pop(0)
    self._holds_in_a_row += 1
    if self._frame_id <= self.SETTLING_FRAMES:
      return None
    if self._frame_id <= self.PROVING_FRAMES:
      return 'proving'
    if self._holds_in_a_row >= self.HOLDS_IN_A_ROW:
      return 'in_a_row'
    if len(self._holds) > self.HOLDS_ALLOWED:
      return 'window'
    return None


def pinned(statuses: list[str], rate: int = 20) -> list[tuple[int, str]]:
  """What a comma running the pinned JetLink would make of one status a slot: (slot, rule) for each hand-back.

  send() numbers a frame and sends it; end() waits for it, without limit short of the client's deadline while there
  is no output to publish again (_can_hold), else to the hold time, and then notes whether it was held. An output
  that is not finite, or a failed link, raises out of end() before any of that, into a demotion. After a hand-back
  the next join starts a new state and a new session, whose last output is none."""
  state, last_output, waiting, events = PinnedHolds(), False, True, []
  for slot, status in enumerate(statuses):
    if status == timing.SKIPPED and waiting:
      continue   # modeld is inside end(), waiting: this camera frame is dropped
    if status != timing.SKIPPED:
      waiting = not last_output
    state._frame_id += 1
    if status == timing.ERROR:
      rule: str | None = 'lost'
    elif status == timing.NOT_FINITE:
      rule = 'bad_output'
    else:
      waited_out = status == timing.LATE and not last_output   # published late, having been waited for: not held
      rule = state.note_hold(status != timing.OK and not waited_out, Fraction(slot, rate))
    if status in (timing.OK, timing.LATE):
      last_output = True
    if rule:
      events.append((slot, rule))
      state, last_output, waiting = PinnedHolds(), False, True
  return events


def rules(frames: list[timing.Frame], thresholds: timing.Thresholds = THRESHOLDS) -> list[tuple[int, str]]:
  return [(e['index'], e['rule']) for e in timing.handovers(frames, thresholds)]


class TestHandoverWindowInSlots(Case):
  """The rules for a model under way, past its first twenty frames."""

  def test_twenty_one_held_frames_in_ten_seconds_hand_back_wherever_the_run_they_begin(self):
    for first in range(20, 60):
      late = set(range(first, first + 201, 10))   # 21 of them, the first and the last exactly ten seconds apart
      self.assertEqual(rules(held(late, 300)), [(first + 200, 'window')], first)

  def test_the_window_ends_where_the_pinned_rule_ends_it(self):
    for first in range(20, 60):
      # the 21st held frame one slot later: the first is now more than ten seconds old and no longer counts
      late = set(range(first, first + 191, 10)) | {first + 201}
      self.assertEqual(timing.handovers(held(late, 300), THRESHOLDS), [], first)
      # and one slot sooner: well inside
      sooner = set(range(first, first + 191, 10)) | {first + 199}
      self.assertEqual(rules(held(sooner, 300)), [(first + 199, 'window')], first)

  def test_any_pattern_gives_the_same_handovers_shifted_and_they_are_the_pinned_rules(self):
    rng = np.random.default_rng(5)
    for _ in range(40):
      pattern = sorted(int(i) + 20 for i in np.flatnonzero(rng.random(900) < rng.choice([0.01, 0.05, 0.09, 0.12])))
      expected = pinned([timing.LATE if i in set(pattern) else timing.OK for i in range(920)])
      for shift in (0, 1, 2, 7, 13):
        events = rules(held({i + shift for i in pattern}, 920 + shift))
        # shifted with on-time frames in front, the first model's proving frames are over just the same
        if all(rule != 'proving' for _slot, rule in expected[:1]):
          self.assertEqual([(index - shift, rule) for index, rule in events[:1]], expected[:1], shift)

  def test_a_window_that_is_not_a_whole_number_of_slots_has_no_rule(self):
    for thresholds in (timing.Thresholds(late_window_s=10.02), timing.Thresholds(rate_hz=0.0), timing.Thresholds(late_window_s=0.01)):
      with self.assertRaisesRegex(ValueError, 'is not a whole number of slots'):
        timing.handovers(held({1}, 10), thresholds)

  def test_the_pinned_window_is_two_hundred_slots(self):
    pinned_thresholds = timing.Thresholds.from_pins(pins.load())
    self.assertEqual((pinned_thresholds.late_window_s * pinned_thresholds.rate_hz, pinned_thresholds.late_allowed, pinned_thresholds.late_in_a_row),
                     (200, 20, 5))


class TestTheFirstFramesAfterAJoin(Case):
  """JetLink is stricter with a model that has just joined: frames 1 to 3 never hand back, any held frame among
  frames 4 to 20 does. The bench used to apply the rules of a model under way to every frame."""
  OK, LATE, SKIPPED, MISSING, NOT_FINITE, STALE, ERROR = (timing.OK, timing.LATE, timing.SKIPPED, timing.MISSING, timing.NOT_FINITE, timing.STALE,
                                                         timing.ERROR)

  def one(self, frame: int, status: str, n: int = 60) -> list[dict]:
    """A run on time but for the model's frame number `frame` (the first is 1)."""
    return timing.handovers(scored([status if i == frame - 1 else self.OK for i in range(n)]), THRESHOLDS)

  def test_one_held_frame_hands_back_from_the_fourth_frame_to_the_twentieth_and_nowhere_else(self):
    for frame in range(1, 41):
      events = self.one(frame, self.LATE)
      if 4 <= frame <= 20:
        self.assertEqual(events, [{'index': frame - 1, 'frame_id': 1000 + frame - 1, 'reason': 'behind', 'rule': 'proving', 'frame_of_model': frame}])
      else:
        self.assertEqual(events, [], frame)

  def test_every_kind_of_held_frame_is_held_to_it(self):
    for status in (self.LATE, self.MISSING, self.STALE, self.SKIPPED, timing.MALFORMED):
      self.assertEqual([[e['rule'] for e in self.one(frame, status)] for frame in (3, 4, 20, 21)], [[], ['proving'], ['proving'], []], status)

  def test_the_first_three_frames_never_hand_back_however_many_are_held(self):
    self.assertEqual(rules(scored([self.OK, self.LATE, self.LATE] + [self.OK] * 40)), [])
    # but the fourth does, and it is the proving rule that says so, not a count in a row
    self.assertEqual(rules(scored([self.OK, self.LATE, self.LATE, self.LATE] + [self.OK] * 40)), [(3, 'proving')])

  def test_holds_among_the_first_three_frames_still_count_toward_the_window(self):
    # nineteen held frames from the model's 21st on, ten slots apart: tolerated by themselves
    later = set(range(21, 21 + 19 * 10, 10))
    self.assertEqual(rules(held(later, 260)), [])
    # with the second and third frames held as well that is twenty-one inside ten seconds of the first of them
    self.assertEqual(later | {1, 2}, {i for i in later | {1, 2} if i - 1 <= 200})
    self.assertEqual(rules(held(later | {1, 2}, 260)), [(max(later), 'window')])
    # one slot later the second frame's hold has left the window, and twenty remain
    shifted = {i + 1 for i in later}
    self.assertEqual(max(shifted) - 1, 201)
    self.assertEqual(rules(held(shifted | {1, 2}, 260)), [])

  def test_holds_in_a_row_run_across_the_end_of_the_proving_frames_only_from_frame_21(self):
    self.assertEqual(rules(held({20, 21, 22, 23}, 60)), [])
    self.assertEqual(rules(held({20, 21, 22, 23, 24}, 60)), [(24, 'in_a_row')])
    # one slot sooner the first of the five is the twentieth frame, and hands back there. The model that rejoins is
    # waited for on its first frame, forgiven its second and third, and held to its fourth
    self.assertEqual(rules(held({19, 20, 21, 22, 23}, 60)), [(19, 'proving'), (23, 'proving')])
    self.assertEqual(rules(held({19, 20, 21, 22}, 60)), [(19, 'proving')])

  def test_a_first_frame_that_is_slow_is_waited_for_not_held(self):
    """Until the session's first reply there is nothing to publish in a frame's place: a comma waits for it."""
    self.assertEqual(rules(scored([self.LATE] + [self.OK] * 40)), [])
    # 190 ms: three camera frames pass while it waits. They are dropped, not run, so the next slot is the model's frame 2
    waited = [self.LATE] + [self.SKIPPED] * 3
    self.assertEqual(rules(scored(waited + [self.LATE, self.LATE] + [self.OK] * 40)), [])                 # frames 2 and 3 held: settling
    self.assertEqual(rules(scored(waited + [self.OK, self.OK, self.LATE] + [self.OK] * 40)), [(6, 'proving')])   # frame 4
    events = timing.handovers(scored(waited + [self.OK] * 16 + [self.LATE] + [self.OK] * 20), THRESHOLDS)
    self.assertEqual([(e['index'], e['frame_of_model']) for e in events], [(20, 18)])   # slot 20 is the model's 18th frame
    self.assertEqual(rules(scored(waited + [self.OK] * 19 + [self.LATE] + [self.OK] * 20)), [])   # slot 23 is its 21st
    # past the client's deadline the link is lost, first frame or not
    gone = scored([self.LATE] + [self.OK] * 10)
    gone[0].latency_ms = 250.0
    self.assertEqual(rules(gone), [(0, 'lost')])

  def test_once_there_is_an_output_a_skipped_slot_is_a_held_frame(self):
    """With an output to publish again a comma stops waiting at the hold time and runs a frame every slot."""
    # a 116 ms reply at the model's 31st frame: late, and the two slots it covers
    slow = [self.OK] * 30 + [self.LATE, self.SKIPPED, self.SKIPPED] + [self.OK] * 30
    self.assertEqual(rules(scored(slow)), [])
    twice = [self.OK] * 30 + [self.LATE, self.SKIPPED, self.SKIPPED] * 2 + [self.OK] * 30
    self.assertEqual(rules(scored(twice)), [(34, 'in_a_row')])
    # among the proving frames the late reply itself hands back; the slots it covers belong to the wait of a model that has gone
    early = [self.OK] * 9 + [self.LATE, self.SKIPPED, self.SKIPPED] + [self.OK] * 30
    self.assertEqual(rules(scored(early)), [(9, 'proving')])

  def test_an_output_that_is_not_finite_hands_back_on_any_frame(self):
    for frame in (1, 2, 3, 4, 20, 21, 50):
      events = self.one(frame, self.NOT_FINITE)
      self.assertEqual([(e['reason'], e['rule'], e['frame_of_model']) for e in events], [('bad_output', 'bad_output', frame)], frame)

  def test_a_lost_link_hands_back_on_any_frame(self):
    for frame in (1, 3, 4, 21):
      self.assertEqual([(e['reason'], e['frame_of_model']) for e in self.one(frame, self.ERROR)], [('lost', frame)], frame)

  def test_a_short_timeout_is_a_held_frame_and_a_full_one_a_lost_link(self):
    short = scored([self.OK] * 9 + [self.MISSING] + [self.OK] * 20)
    self.assertEqual(rules(short), [(9, 'proving')])
    short[9].waited_ms = 200.0
    self.assertEqual(rules(short), [(9, 'lost')])
    settling = scored([self.OK, self.MISSING] + [self.OK] * 20)
    self.assertEqual(rules(settling), [])

  def test_after_a_handover_the_model_that_rejoins_proves_itself_again(self):
    # five in a row at frames 31 to 35; the model that rejoins is held at its sixth frame, slot 40
    late = {30, 31, 32, 33, 34, 40}
    events = timing.handovers(held(late, 100), THRESHOLDS)
    self.assertEqual([(e['index'], e['rule'], e['frame_of_model']) for e in events], [(34, 'in_a_row', 35), (40, 'proving', 6)])
    # its first three frames are settling frames again, and its first is waited for
    self.assertEqual(rules(held({30, 31, 32, 33, 34, 35, 36, 37}, 100)), [(34, 'in_a_row')])
    self.assertEqual(rules(held({30, 31, 32, 33, 34, 35, 36, 37, 38}, 100)), [(34, 'in_a_row'), (38, 'proving')])

  def test_a_handover_empties_the_window(self):
    # sixteen held frames, then five in a row hand back
    run = set(range(24, 152, 8)) | {190, 191, 192, 193, 194}
    self.assertEqual(rules(held(run, 420)), [(194, 'in_a_row')])
    # nineteen more, from the next model's 26th frame, all within ten seconds of the five: with those five they would
    # be more than twenty, and they are not counted with them
    more = set(range(220, 220 + 19 * 8, 8))
    self.assertTrue(max(more) - 190 <= 200)
    self.assertEqual(rules(held(run | more, 420)), [(194, 'in_a_row')])
    self.assertEqual(rules(held(run | more | {max(more) + 8, max(more) + 16}, 420)), [(194, 'in_a_row'), (max(more) + 16, 'window')])

  def test_any_run_of_statuses_is_scored_as_the_pinned_rules_score_it(self):
    rng = np.random.default_rng(11)
    kinds = [self.OK, self.LATE, self.SKIPPED, self.NOT_FINITE, self.ERROR]
    for trial in range(300):
      rate = rng.choice([0.01, 0.03, 0.08, 0.2, 0.5])
      weights = np.array([1 - rate, rate * 0.6, rate * 0.3, rate * 0.05, rate * 0.05])
      statuses = [str(s) for s in rng.choice(kinds, size=int(rng.integers(5, 700)), p=weights / weights.sum())]
      self.assertEqual(rules(scored(statuses)), pinned(statuses), trial)

  def test_the_warmup_hides_nothing_from_the_handover_rules(self):
    frames, _ = paced(lambda index: 48.0 if index == 5 else 20.0, n=100)
    for warmup in (0, 10, 25, 99):
      summary = timing.summarize(frames, THRESHOLDS, warmup)
      self.assertEqual(([(e['index'], e['rule']) for e in summary['handovers']], summary['would_hold_big_model']), ([(5, 'proving')], False), warmup)

  def test_a_run_with_one_held_frame_in_its_first_second_no_longer_passes_require_hold(self):
    real = cli.SyntheticBackend
    for sixth_ms, code in ((48.0, 1), (20.0, 0)):
      backend = lambda latency_ms, ms=sixth_ms: real(lambda index: ms if index == 5 else 20.0)   # noqa: E731
      with mock.patch.object(cli, 'SyntheticBackend', backend), contextlib.redirect_stderr(io.StringIO()) as said:
        self.assertEqual(cli.main(['bench', '--backend', 'synthetic', '--rate', '20', '--n', '40', '--warmup', '25', '--require-hold']), code, said.getvalue())
      self.assert_in(f"handovers a comma would have made: {code}", said.getvalue())
      self.assertEqual('REJECTED: a comma would have handed back to the small model' in said.getvalue(), bool(code))

  def test_the_frame_counts_are_the_pinned_ones(self):
    thresholds = timing.Thresholds.from_pins(pins.load())
    self.assertEqual((thresholds.settling_frames, thresholds.proving_frames), (3, 20))
    self.assertEqual((timing.Thresholds().settling_frames, timing.Thresholds().proving_frames), (3, 20))
    with self.assertRaisesRegex(ValueError, '21 settling frames among 20 proving frames'):
      timing.handovers(held({1}, 10), timing.Thresholds(settling_frames=21))

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to read its constants')
  def test_the_pins_and_the_reference_here_are_the_checkouts_own_numbers(self):
    assert JETLINK_DIR is not None
    source = (Path(JETLINK_DIR) / 'jetlink' / 'openpilot' / 'model_state.py').read_text()
    numbers = {name: float(value) for name, value in re.findall(r'^([A-Z_]+) = ([0-9.]+)$', source, re.MULTILINE)}
    thresholds = timing.Thresholds.from_pins(pins.load())
    self.assertEqual((numbers['SETTLING_FRAMES'], numbers['PROVING_FRAMES'], numbers['HOLDS_IN_A_ROW'], numbers['HOLDS_ALLOWED'], numbers['HOLD_WINDOW'],
                      numbers['HOLD_FRAME'] * 1e3),
                     (thresholds.settling_frames, thresholds.proving_frames, thresholds.late_in_a_row, thresholds.late_allowed,
                      thresholds.late_window_s, thresholds.late_ms))
    self.assertEqual((PinnedHolds.SETTLING_FRAMES, PinnedHolds.PROVING_FRAMES, PinnedHolds.HOLDS_IN_A_ROW, PinnedHolds.HOLDS_ALLOWED,
                      PinnedHolds.HOLD_WINDOW), tuple(numbers[name] for name in ('SETTLING_FRAMES', 'PROVING_FRAMES', 'HOLDS_IN_A_ROW', 'HOLDS_ALLOWED',
                                                                                 'HOLD_WINDOW')))
    # and the rule itself is still the text this was written from
    for line in ('if self._frame_id <= SETTLING_FRAMES:', 'if self._frame_id <= PROVING_FRAMES:', 'while now - self._holds[0] > HOLD_WINDOW:',
                 'return bool(HOLD_FRAME) and self.client.last_output is not None'):
      self.assert_in(line, source)


class TestANameIsHeldToItsFiles(Case):
  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.cheddar = pins.load()['models']['cheddar']['files']['onnx']['sha256']

  def stand_in(self, name: str) -> dict:
    return self.helper.run_data(self.helper.outputs, name=name, model={'synthetic': SYNTHETIC_SHA256}, verification=compare.STAND_IN,
                                backend=dict(STAND_IN_INFO))

  def test_the_stand_in_under_its_own_name_compares(self):
    self.assertTrue(compare.parity(self.stand_in('synthetic'), self.stand_in('synthetic'))['passed'])

  def test_the_stand_in_renamed_as_a_real_model_is_refused(self):
    for a, b in (('cheddar', 'cheddar'), ('cheddar', 'synthetic'), ('synthetic', 'springbok'), ('unit', 'unit')):
      result = compare.parity(self.stand_in(a), self.stand_in(b))
      self.assertFalse(result['passed'], (a, b))
      self.assert_in('the synthetic stand-in is claimed in part: its name,', ' '.join(result['problems']))
      self.assertEqual((result['frames_compared'], result['claim']), (0, 'none: the runs were not compared'))

  def test_two_runs_that_name_their_model_differently_are_not_compared(self):
    result = compare.parity(self.helper.run_data(self.helper.outputs, name='one'), self.helper.run_data(self.helper.outputs, name='another'))
    self.assertEqual(result['problems'], ['the two runs name their model differently: one and another'])

  def test_a_run_must_name_its_model(self):
    for name in (None, '', '  ', 7):
      self.assert_in('no name of the model that ran', ' '.join(compare.provenance(self.helper.run_data(self.helper.outputs, name=name))))

  def test_pinned_files_are_that_model_whatever_the_run_calls_itself(self):
    files: dict[str, Any] = {'model': {'onnx': self.cheddar}, 'backend': {**REFERENCE, 'sha256': self.cheddar}}
    self.assertEqual(compare.provenance(self.helper.run_data(self.helper.outputs, name='cheddar', **files)), [])
    for name in ('unpinned', 'springbok-like', 'unit'):
      self.assert_in(f"the run calls itself {name} and carries the pinned files of cheddar",
                     ' '.join(compare.provenance(self.helper.run_data(self.helper.outputs, name=name, **files))))

  def test_the_command_line_will_not_run_pinned_files_as_an_unpinned_model(self):
    asked = argparse.Namespace(backend='link', model=None, allow_unpinned=True, onnx=None, vision=None, policy=None, sha256=self.cheddar, nbytes=1)
    with self.assertRaisesRegex(SystemExit, 'these are the pinned files of cheddar: run them as --model cheddar'):
      cli._identity(asked, pins.load())
    asked.sha256 = 'b' * 64
    self.assertEqual(cli._identity(asked, pins.load()), ('b' * 64, 1, {'onnx': 'b' * 64}))


def narrowed(session, by: int = 7) -> None:
  """Make a fake session's output vector `by` values short of the layout's."""
  real = session.compute

  def narrow(feed):
    results = real(feed)
    results['outputs'] = np.asarray(results['outputs']).reshape(-1)[:-by]
    return results
  session.compute = narrow


class TestNothingIsKeptOfAnOutputOfAnotherWidth(Case):
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 8)

  def test_a_stateful_graph(self):
    backend, session = base.TestRecurrentState().stateful()
    backend.infer(*self.SOURCE.get(0), reset=True, hold_s=1)
    before = {name: value.copy() for name, value in backend.state.items()}
    narrowed(session)
    reply = backend.infer(*self.SOURCE.get(1), reset=True, hold_s=1)
    for name, value in before.items():
      np.testing.assert_array_equal(backend.state[name], value)
    # handed back as it came, and the runner calls it what it is
    self.assertEqual(runner.examine(reply, self.SOURCE.get(1)[0], backend.layout)[0], timing.MALFORMED)

  def test_a_stateful_graph_that_feeds_back_another_shape(self):
    backend, session = base.TestRecurrentState().stateful()
    backend.infer(*self.SOURCE.get(0), reset=True, hold_s=1)
    before = {name: value.copy() for name, value in backend.state.items()}
    real = session.compute
    session.compute = lambda feed: {**real(feed), 'next_state_b': np.zeros((3, 2), np.float32)}
    with self.assertRaisesRegex(BackendError, r'fed back state of another shape than it takes: state_b \(3, 2\) for \(2, 3\)'):
      backend.infer(*self.SOURCE.get(1), reset=False, hold_s=1)
    for name, value in before.items():
      np.testing.assert_array_equal(backend.state[name], value)

  def test_a_queued_graph(self):
    backend, session, queues = base.TestRecurrentState().queued()
    backend.infer(*self.SOURCE.get(0), reset=True, hold_s=1)
    before = (queues.img_q.copy(), queues.prev_feat.copy())
    narrowed(session)
    reply = backend.infer(*self.SOURCE.get(1), reset=True, hold_s=1)   # used to fail inside the staging code
    np.testing.assert_array_equal(queues.img_q, before[0])
    np.testing.assert_array_equal(queues.prev_feat, before[1])
    self.assertEqual(runner.examine(reply, self.SOURCE.get(1)[0], backend.layout)[0], timing.MALFORMED)

  def test_a_split_pair(self):
    for which in (0, 1):
      backend, policy = base.TestAtomicReset().split()
      backend.infer(*self.SOURCE.get(0), reset=True, hold_s=1)
      before = (backend.img_q.copy(), backend.feat_q.copy(), backend.desire_q.copy())
      narrowed((backend.vision, policy)[which], by=2)
      reply = backend.infer(*self.SOURCE.get(1), reset=True, hold_s=1)
      for kept, was in zip((backend.img_q, backend.feat_q, backend.desire_q), before, strict=True):
        np.testing.assert_array_equal(kept, was)
      self.assertEqual(runner.examine(reply, self.SOURCE.get(1)[0], backend.layout)[0], timing.MALFORMED, which)

  def test_a_run_with_such_a_frame_is_rejected_and_goes_on_from_the_old_state(self):
    backend, session = base.TestRecurrentState().stateful()
    clean, _ = base.TestRecurrentState().stateful()
    real = session.compute
    calls = {'n': 0}

    def once(feed):
      calls['n'] += 1
      results = real(feed)
      if calls['n'] == 3:
        results['outputs'] = np.asarray(results['outputs']).reshape(-1)[:-7]
      return results
    session.compute = once
    frames, _ = runner.run(backend, self.SOURCE, UNPACED)
    self.assertEqual([f.status for f in frames].count(timing.MALFORMED), 1)
    self.assertFalse(runner.verdict(frames, 8, UNPACED)['passed'])
    # the state is what seven good frames leave, the third frame having left nothing
    for index in (0, 1, 3, 4, 5, 6, 7):
      clean.infer(*self.SOURCE.get(index), reset=index == 0, hold_s=1)
    for name, value in clean.state.items():
      if name == 'state_a':   # counts the frames that moved the state
        np.testing.assert_array_equal(backend.state[name], value)


class TestIdenticalMeansTheBytes(Case):
  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def test_a_zero_of_the_other_sign_is_equal_and_not_identical(self):
    a = self.helper.outputs.copy()
    b = a.copy()
    a[:, 5], b[:, 5] = 0.0, -0.0
    result = compare.parity(self.helper.run_data(a), self.helper.run_data(b))
    self.assertTrue(result['passed'], result['problems'])
    self.assertEqual((result['values_equal'], result['identical']), (True, False))
    self.assert_in('not a claim that the outputs are the same', result['claim'])

  def test_the_same_bytes_are_identical(self):
    a = self.helper.outputs.copy()
    a[:, 5] = -0.0
    result = compare.parity(self.helper.run_data(a), self.helper.run_data(a.copy()))
    self.assertEqual((result['values_equal'], result['identical']), (True, True))
    self.assertEqual(result['claim'], 'identical: every compared value is the same, bit for bit')

  def test_identity_is_of_the_frames_compared(self):
    a = self.helper.outputs.copy()
    b = a.copy()
    b[0, 5] = -a[0, 5] if a[0, 5] else 1.0
    self.assertFalse(compare.parity(self.helper.run_data(a), self.helper.run_data(b))['identical'])
    self.assertTrue(compare.parity(self.helper.run_data(a), self.helper.run_data(b), warmup=1)['identical'])


class TestTheOptionalLead(Case):
  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.pack = self.helper.logged_pack(Path(self.directory.name), self.outputs)

  def against(self, **changes: Any) -> dict:
    run = self.helper.run_data(self.outputs)
    run['inputs'] = inputs_for(30, source_sha256=self.pack.identity_sha256)
    run.update(changes)
    with np.errstate(all='raise'):
      return compare.versus_logged(run, self.pack, warmup=5)

  def test_a_lead_of_the_models_shape_is_compared(self):
    result = self.against()
    self.assertTrue(result['valid'], result['problems'])
    self.assertEqual(result['lead_probability']['values_compared'] + result['lead_probability']['values_missing'], 25 * 3)

  def test_a_lead_of_another_shape_is_refused_not_crashed_on_or_stretched_to_fit(self):
    for value, said in ((np.full(30, 0.5, np.float32), 'float32 (30,), not floats of shape (30, 3)'),
                        (np.full((30, 1), 0.5, np.float32), 'float32 (30, 1)'), (np.full((30, 2), 0.5, np.float32), 'float32 (30, 2)'),
                        (np.full((29, 3), 0.5, np.float32), 'float32 (29, 3)'), (np.full((30, 3, 1), 0.5, np.float32), 'float32 (30, 3, 1)'),
                        (np.ones((30, 3), np.int64), 'int64 (30, 3)')):
      self.pack.logged['lead_prob'] = value
      result = self.against()
      self.assertFalse(result['valid'], said)
      self.assert_in(f"the pack's logged lead_prob is {said}", ' '.join(result['problems']))
      self.assertEqual(result['frames_compared'], 0)

  def test_it_stays_optional_on_either_side(self):
    del self.pack.logged['lead_prob']
    without = self.against()
    self.assertTrue(without['valid'] and 'lead_probability' not in without, without['problems'])
    self.pack.logged['lead_prob'] = np.full(30, 0.5, np.float32)   # a shape nothing here will read
    no_slice = self.against(slices={'plan': (0, 990), 'hidden_state': (993, 1000)})
    self.assertTrue(no_slice['valid'] and 'lead_probability' not in no_slice, no_slice['problems'])


class TestAnActionTimeAsItIsStored(Case):
  def test_a_time_that_is_zero_once_stored_is_refused(self):
    for name, lateral, longitudinal in (('longitudinal', None, 1e-50), ('lateral', 1e-46, None), ('longitudinal', 0.3, 1e300)):
      with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, f"a {name} action time of .* is not a time on the plan"):
        segment.make_pack(Path(directory) / 'nothing-here', Path(directory) / 'pack', lat_action_t=lateral, long_action_t=longitudinal)

  def test_the_refusal_says_what_would_have_been_stored(self):
    with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, r'1e-50 s \(stored as 0\)'):
      segment.make_pack(Path(directory) / 'nothing-here', Path(directory) / 'pack', long_action_t=1e-50)

  def test_a_time_on_the_plan_passes_this_check(self):
    for value in (0.3, 10.0, float(np.float32(1e-45))):
      with tempfile.TemporaryDirectory() as directory, self.assertRaises(Exception) as raised:
        segment.make_pack(Path(directory) / 'nothing-here', Path(directory) / 'pack', long_action_t=value)
      # it got past the action time, to the recording that is not there
      self.assertNotIn('action time', str(raised.exception), value)


@unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to drive its real client over a socket')
class TestLoopbackSends(Case):
  """JetLink's own client, unchanged: where its send fails, and what the bench then says was sent."""
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 12)

  def run_with(self, spoil) -> tuple[list[timing.Frame], dict]:
    from tools.rivpilot.jetlink_bench.loopback import LoopbackServer
    assert JETLINK_DIR is not None
    digests = runner.frame_digests(self.SOURCE, 12)
    inputs = runner.input_identity(self.SOURCE, 12, digests)
    with LoopbackServer(JETLINK_DIR) as server:
      link = backends.LinkBackend('127.0.0.1', server.port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, JETLINK_DIR, stand_in=True)
      try:
        real = link.infer

        def infer(frame_id, warped, packed, reset, hold_s):
          if frame_id == self.SOURCE.get(3)[0]:
            spoil(link)
          return real(frame_id, warped, packed, reset, hold_s)
        link.infer = infer   # type: ignore[method-assign]
        frames, _ = runner.run(link, self.SOURCE, UNPACED, hold_s=5.0)
      finally:
        link.client.close()
    return frames, {**inputs, **runner.coverage_identity(inputs, self.SOURCE.warped_shape, digests, frames)}

  def test_a_link_the_client_already_gave_up_on_sends_nothing(self):
    frames, inputs = self.run_with(lambda link: setattr(link.client, 'dead', True))
    self.assertEqual((len(frames), frames[-1].status, frames[-1].submission), (4, timing.ERROR, timing.NOT_SENT))
    self.assertEqual((inputs['frames_attempted'], inputs['frames_sent'], inputs['frames_not_sent'], inputs['frames_answered']), (4, 3, 1, 3))
    self.assert_in('nothing of this frame was sent', frames[-1].note)

  def test_a_send_the_transport_fails_is_unknown(self):
    def fail_the_send(link):
      def send(*args, **kwargs):
        raise link.link_error('the transport failed part way')
      link.client.t.send = send
    frames, inputs = self.run_with(fail_the_send)
    self.assertEqual((len(frames), frames[-1].status, frames[-1].submission), (4, timing.ERROR, timing.UNKNOWN))
    self.assertEqual((inputs['frames_attempted'], inputs['frames_sent'], inputs['frames_send_unknown'], inputs['frames_answered']), (4, 3, 1, 3))
    self.assert_in('the send failed: the transport failed part way', frames[-1].note)

  def test_a_whole_run_over_the_wire_confirms_every_frame(self):
    frames, inputs = self.run_with(lambda link: None)
    self.assertEqual({f.submission for f in frames}, {timing.CONFIRMED})
    self.assertTrue(inputs['sha256'] == inputs['attempted_sha256'] == inputs['sent_sha256'] == inputs['answered_sha256'])
