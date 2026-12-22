"""Regressions from the fifth review of the offline JetLink bench: counts that use every frame, what was really sent,
a handover window counted in slots, the stricter rules for a model's first frames, a model's name held to its files, and a few bounded checks beside them (the
width of a reference output before its state is kept, identity as bytes, the optional lead's shape, an action time
as the float32 that is stored). The helpers are test_jetlink_bench's."""
import argparse
import contextlib
import functools
import io
import json
import re
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from typing import Any, cast
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, runner, segment, timing
from tools.rivpilot.jetlink_bench import pack as pack_module
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SYNTHETIC_NBYTES, SYNTHETIC_SHA256, Backend, BackendError, SyntheticBackend
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import HANDSHAKE, JETLINK_DIR, PACKED, REFERENCE, SERVER_INFO, STAND_IN_INFO, THRESHOLDS
from tools.rivpilot.tests.test_jetlink_bench import Case, FakeClock, inputs_for, paced, strict_json, whole_run_inputs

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
  """Frames at their slots with these statuses, and the times a paced loop would have recorded with them: 20 ms for
  a reply in time, 48 ms for a late one, and for a late one followed by skipped slots long enough to cover them and
  end in the slot after (two skipped: 190 ms; and no more than two, the client's deadline being 200 ms). A reply in
  time followed by skipped slots was back before them: those slots were lost to the loop itself."""
  frames = []
  for i, status in enumerate(statuses):
    covered = next((k for k, later in enumerate(statuses[i + 1:]) if later != timing.SKIPPED), len(statuses) - i - 1)
    # a wait of 200 ms or more is a lost link: a reply that is only late covers two whole slots at most
    # an answer for another frame comes back as any reply does, here in 20 ms: the loop records when
    took = {timing.OK: 20.0, timing.STALE: 20.0, timing.LATE: 48.0 if not covered else 50.0 * (min(covered, 2) + 1) + 40.0}.get(status)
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
  state, last_output, waiting, events = PinnedHolds(), False, 10 ** 9, []   # waiting: camera frames end() can still drop
  for slot, status in enumerate(statuses):
    if status == timing.SKIPPED and waiting:
      waiting -= 1
      continue   # modeld is inside end(), waiting: this camera frame is dropped
    if status != timing.SKIPPED:
      # a first reply that was late is still being waited for while the slots after it pass, two of them at most short
      # of the client's deadline; one in time was back before any. With no output and nothing sent, nothing is held
      waiting = 0 if last_output or status == timing.OK else 2 if status == timing.LATE else 10 ** 9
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
      state, last_output, waiting = PinnedHolds(), False, 10 ** 9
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
    # 190 ms, as the paced loop records it (TestASlowFirstReplyThroughTheLoop has the loop itself): slots 1 and 2
    # pass and are dropped, slot 3 is under way when the reply comes and is sent late, as the model's frame 2
    waited = [self.LATE, self.SKIPPED, self.SKIPPED]
    self.assertEqual(rules(scored(waited + [self.LATE, self.LATE] + [self.OK] * 40)), [])                 # frames 2 and 3 held: settling
    self.assertEqual(rules(scored(waited + [self.LATE, self.OK, self.LATE] + [self.OK] * 40)), [(5, 'proving')])   # frame 4
    events = timing.handovers(scored(waited + [self.LATE] + [self.OK] * 16 + [self.LATE] + [self.OK] * 20), THRESHOLDS)
    self.assertEqual([(e['index'], e['frame_of_model']) for e in events], [(20, 19)])   # slot 20 is the model's 19th frame
    self.assertEqual(rules(scored(waited + [self.LATE] + [self.OK] * 18 + [self.LATE] + [self.OK] * 20)), [])   # slot 22 is its 21st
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
    self.assertEqual(compare.provenance(self.helper.pinned_run('cheddar')), [])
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
    run['inputs'] = whole_run_inputs(self.pack, 30)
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

class TestSavedOutputsAreFloat32(Case):
  """The comparison of bytes is of float32. Outputs of another type were cast first, and two that differ only past
  float32's precision came out identical with unequal values."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def test_float64_outputs_a_hair_apart_are_not_called_identical(self):
    a = self.helper.outputs.astype(np.float64)
    b = a.copy()
    b[3, 5] = np.nextafter(b[3, 5], np.inf)
    self.assertTrue(a[3, 5] != b[3, 5] and np.float32(a[3, 5]) == np.float32(b[3, 5]))
    for one, other in ((a, b), (a, a), (self.helper.outputs, a)):
      result = compare.parity(self.helper.run_data(one), self.helper.run_data(other))
      self.assertEqual((result['passed'], result['frames_compared'], result['claim']), (False, 0, 'none: the runs were not compared'))
      self.assert_in('outputs are float64 with 2 dimensions, not float32', ' '.join(result['problems']))

  def test_arrays_of_any_other_type_or_shape_are_refused_before_anything_is_measured(self):
    good = self.helper.run_data(self.helper.outputs)
    for key, value, said in (('outputs', self.helper.outputs.astype(np.int32), 'outputs are int32'),
                             ('outputs', self.helper.outputs.astype(np.float16), 'outputs are float16'),
                             ('outputs', self.helper.outputs[:, :, None], 'outputs are float32 with 3 dimensions'),
                             ('outputs', self.helper.outputs.astype(object), 'outputs are object'),
                             ('frame_id', good['frame_id'].astype(np.float64), 'frame ids are float64'),
                             ('frame_id', good['frame_id'].astype(np.int32), 'frame ids are int32'),
                             ('status', np.zeros(40, np.int64), 'statuses are int64')):
      result = compare.parity(good, {**good, key: value})
      self.assertEqual((result['passed'], result['frames_compared'], result['slices']), (False, 0, {}), said)
      self.assert_in(said, ' '.join(result['problems']))

  def test_a_file_whose_outputs_are_not_float32_is_refused_on_load(self):
    run = self.helper.run_data(self.helper.outputs)
    layout = backends.Layout('unit', (2, 6, 8, 16), 12, 1000, (993, 1000), dict(self.helper.SLICES))
    with tempfile.TemporaryDirectory() as directory:
      path = compare.save_outputs(Path(directory) / 'o.npz', run['outputs'], list(run['frame_id']), list(run['status']), layout, run['backend'],
                                  run['inputs'], run['model'], run['runner'], 40, 'throughput', run['verdict'], run['verification'])
      self.assertEqual(compare.load_outputs(path)['outputs'].dtype, np.float32)
      with np.load(path) as saved:
        parts = {key: saved[key] for key in saved.files}
      for value, said in ((parts['outputs'].astype(np.float64), 'outputs are float64'), (parts['outputs'].astype(np.int32), 'outputs are int32')):
        np.savez(Path(directory) / 'edited.npz', **{**parts, 'outputs': value})
        with self.assertRaisesRegex(ValueError, f"not an outputs file this tool wrote: {said}"):
          compare.load_outputs(Path(directory) / 'edited.npz')


class TestASavedServerRecordIsHeldToTheHandshake(Case):
  """What a server said of itself is checked when the link is made. A saved record of it was taken at its word."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def run_with(self, backend: dict, **changes: Any) -> dict:
    settings: dict[str, Any] = {'backend': backend, 'verification': compare.REPORTED_BY_SERVER, **changes}
    return self.helper.run_data(self.helper.outputs, **settings)

  def refused(self, said: str, backend: dict, **changes: Any) -> None:
    run = self.run_with(backend, **changes)
    result = compare.parity(run, dict(run))
    self.assertEqual((result['passed'], result['frames_compared']), (False, 0), said)
    self.assert_in(said, ' '.join(result['problems']))

  def test_a_whole_record_of_a_real_server_compares(self):
    result = compare.parity(self.run_with(dict(SERVER_INFO)), self.run_with(dict(SERVER_INFO)))
    self.assertTrue(result['passed'], result['problems'])
    pinned = pins.load()['jetlink']
    stated = {**SERVER_INFO, 'server_version': pinned['version'], 'server_protocol': pinned['protocol'],
              'handshake': {**HANDSHAKE, 'version_stated': True, 'protocol_stated': True}}
    self.assertTrue(compare.parity(self.run_with(stated), self.run_with(dict(stated)))['passed'])

  def test_the_stand_ins_names_with_a_real_hash_are_refused(self):
    partly = 'the synthetic stand-in is claimed in part'
    self.refused(partly, {**SERVER_INFO, 'backend': 'loopback', 'checkpoint': 'synthetic'}, name='loopback')
    self.refused(partly, {**SERVER_INFO, 'backend': 'loopback', 'checkpoint': 'synthetic'})
    self.refused(partly, {**SERVER_INFO, 'backend': 'loopback'})
    self.refused(partly, {**SERVER_INFO, 'checkpoint': 'synthetic'})
    self.refused(partly, {**SERVER_INFO, 'backend': 'synthetic'})
    self.refused(partly, {**SERVER_INFO, 'requested_sha256': SYNTHETIC_SHA256})

  def test_the_whole_stand_in_over_a_link_is_held_to_it_too(self):
    served = {**SERVER_INFO, 'backend': 'loopback', 'checkpoint': 'synthetic', 'stand_in': True, 'sha256': SYNTHETIC_SHA256,
              'requested_sha256': SYNTHETIC_SHA256, 'nbytes': SYNTHETIC_NBYTES}
    whole: dict[str, Any] = {'name': 'synthetic', 'model': {'synthetic': SYNTHETIC_SHA256}, 'verification': compare.STAND_IN}
    self.assertEqual(compare.provenance(self.run_with(served, **whole)), [])
    # the size is the stand-in's own too: the 1000 bytes this fixture once carried, from a real server's, is not it
    self.refused("the stand-in's synthetic model is 1 in size, and the server's spec says 1000", {**served, 'nbytes': 1000}, **whole)
    self.refused('the spec checkpoint say it is not', {**served, 'checkpoint': 'unit'}, **whole)
    self.refused('the hello backend say it is not', {**served, 'backend': 'coreml'}, **whole)
    self.refused('the record of the server is incomplete', {k: v for k, v in served.items() if k != 'nbytes'}, **whole)
    # in this process there is no server, and the backend says which it is
    self.assertEqual(compare.provenance(self.run_with(dict(STAND_IN_INFO), **whole)), [])
    self.refused("the backend calls itself 'coreml'", {**STAND_IN_INFO, 'backend': 'coreml'}, **whole)

  def test_a_record_with_a_piece_missing_is_refused(self):
    for key in ('nbytes', 'checkpoint', 'handshake', 'stand_in'):
      self.refused('the record of the server is incomplete', {k: v for k, v in SERVER_INFO.items() if k != key})
    self.refused('the record of the server is incomplete',
                 {**SERVER_INFO, 'handshake': {**HANDSHAKE, 'version_stated': 'no', 'protocol_stated': False}})
    self.refused('the record of the server is incomplete', {**SERVER_INFO, 'nbytes': 0})

  def test_a_release_or_protocol_other_than_the_pinned_is_refused(self):
    self.refused("the server says it is JetLink '9.9.9'", {**SERVER_INFO, 'server_version': '9.9.9',
                                                           'handshake': {**HANDSHAKE, 'version_stated': True, 'protocol_stated': False}})
    self.refused('the server says it speaks link protocol 99', {**SERVER_INFO, 'server_protocol': 99,
                                                                'handshake': {**HANDSHAKE, 'version_stated': False, 'protocol_stated': True}})
    self.refused('did not state its version, and gives one', {**SERVER_INFO, 'server_version': '9.9.9'})
    self.refused("the hello names its backend as ' '", {**SERVER_INFO, 'backend': ' '})

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_what_a_live_link_records_passes_the_same_check(self):
    from tools.rivpilot.jetlink_bench.loopback import LoopbackServer
    with LoopbackServer(JETLINK_DIR) as server:
      backend = backends.LinkBackend('127.0.0.1', server.port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, JETLINK_DIR, stand_in=True)
      try:
        self.assertEqual(compare._server_problems(backend.info, pins.load()['jetlink']), [])
      finally:
        backend.close()


class TestABadIntermediateIsSaidOutright(Case):
  """A split pair's vision output as wide as the whole pair's was handed back as it came, and passed for an answer."""

  def setUp(self):
    self.maker = base.TestAtomicReset()
    self.source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 8)

  def state(self, backend) -> tuple:
    return tuple(np.array(x) for x in (backend.img_q, backend.feat_q, backend.desire_q))

  def test_no_width_of_a_bad_part_passes_for_an_answer_or_moves_the_state(self):
    for which in ('vision', 'policy'):
      for width in (1, 6, 9, 10, 11, 12, 16, 17, 64):
        backend, policy = self.maker.split()
        session = backend.vision if which == 'vision' else policy
        if width == (backend.n_vision if which == 'vision' else backend.n_policy):
          continue
        self.assertEqual((backend.n_vision, backend.n_policy, backend.layout.output_nelem), (10, 6, 16))
        backend.infer(*self.source.get(0), reset=True, hold_s=1)
        before, real = self.state(backend), session.compute
        session.compute = lambda feed, real=real, width=width: {'outputs': np.resize(np.asarray(real(feed)['outputs'], np.float32).reshape(-1),
                                                                                    width)[None]}
        for reset in (True, False):
          reply = backend.infer(*self.source.get(1), reset=reset, hold_s=1)
          self.assertIsNone(reply.output, (which, width))
          self.assert_in(f"the {which} graph answered {width} values", reply.fault or '')
          self.assertEqual(runner.examine(reply, self.source.get(1)[0], backend.layout)[0], timing.MALFORMED, (which, width))
          for was, now in zip(before, self.state(backend), strict=True):
            np.testing.assert_array_equal(was, now)

  def test_the_frame_after_one_is_what_a_clean_run_gives(self):
    clean, _ = self.maker.split()
    expected = [clean.infer(*self.source.get(i), reset=i == 0, hold_s=1).output for i in range(2)]
    backend, _policy = self.maker.split()
    real, calls = backend.vision.compute, [0]

    def once(feed):
      calls[0] += 1
      out = np.asarray(real(feed)['outputs'], np.float32).reshape(-1)
      return {'outputs': np.resize(out, 16)[None]} if calls[0] == 1 else {'outputs': out[None]}
    backend.vision.compute = once
    bad = backend.infer(*self.source.get(0), reset=True, hold_s=1)
    self.assertIsNotNone(bad.fault)
    # the reset it carried is still owed: asked again with it, the model gives what a clean run gives
    again = [backend.infer(*self.source.get(i), reset=i == 0, hold_s=1).output for i in range(2)]
    for want, got in zip(expected, again, strict=True):
      np.testing.assert_array_equal(want, got)

  def test_the_runner_scores_it_malformed_and_rejects_the_run(self):
    backend, _policy = self.maker.split()
    real, calls = backend.vision.compute, [0]

    def third(feed):
      calls[0] += 1
      out = np.asarray(real(feed)['outputs'], np.float32).reshape(-1)
      return {'outputs': np.resize(out, 16)[None]} if calls[0] == 3 else {'outputs': out[None]}
    backend.vision.compute = third
    frames, _outputs = runner.run(backend, self.source, UNPACED, 8)
    self.assertEqual([f.status for f in frames].count(timing.MALFORMED), 1)
    self.assertFalse(runner.verdict(frames, 8, UNPACED)['passed'])
    self.assert_in('the vision graph answered 16 values', ' '.join(f.note or '' for f in frames))


class TestTheRunIsHeldToThePackItself(Case):
  """The run's four identities were held to each other and to the pack's name. Four equal hashes of nothing passed."""
  FOUR = ('sha256', 'attempted_sha256', 'sent_sha256', 'answered_sha256')

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.pack = self.helper.logged_pack(Path(self.directory.name), self.outputs)

  def against(self, inputs: dict, outputs: np.ndarray | None = None) -> dict:
    return compare.versus_logged(self.helper.run_data(self.outputs if outputs is None else outputs, inputs=inputs), self.pack, warmup=5)

  def test_the_true_record_compares(self):
    result = self.against(whole_run_inputs(self.pack, 30))
    self.assertEqual((result['valid'], result['frames_compared'], result['problems']), (True, 25, []))

  def test_four_equal_hashes_that_are_not_the_packs_are_refused(self):
    true = whole_run_inputs(self.pack, 30)
    for other in ('e' * 64, self.pack.identity_sha256, self.pack.meta['frames_sha256']):
      result = self.against({**true, **dict.fromkeys(self.FOUR, other)})
      self.assertEqual((result['valid'], result['frames_compared']), (False, 0), other[:8])
      self.assert_in("the identity it gives for the 30 frames it was asked for is not that of the pack's first 30", ' '.join(result['problems']))

  def test_a_valid_prefix_is_known_for_what_it_is_and_an_invented_one_is_not(self):
    prefix = self.against(whole_run_inputs(self.pack, 20), self.outputs[:20])
    self.assertEqual((prefix['valid'], prefix['problems']),
                     (False, ["the run answers the first 20 of the pack's 30 frames: comparison with the log needs all of them"]))
    invented = {**whole_run_inputs(self.pack, 20), **dict.fromkeys(self.FOUR, 'e' * 64)}
    self.assert_in("is not that of the pack's first 20", ' '.join(self.against(invented, self.outputs[:20])['problems']))

  def test_a_pack_that_is_no_longer_what_the_run_was_sent_is_refused(self):
    sent = whole_run_inputs(self.pack, 30)
    frames = np.array(self.pack.frames)
    frames[7] += 1   # one camera frame of the pack is not the frame the run was sent
    self.pack.frames = cast(Any, frames)
    self.assert_in("is not that of the pack's first 30", ' '.join(self.against(sent)['problems']))

  def test_more_frames_than_the_pack_holds_is_refused_not_crashed_on(self):
    result = self.against({**whole_run_inputs(self.pack, 30), 'frames_requested': 31})
    self.assertEqual((result['valid'], result['frames_compared']), (False, 0))


class TestLayoutsAndPackedInputsAreCheckedBeforeUse(Case):
  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def test_a_slice_that_is_not_a_span_of_the_output_is_refused(self):
    for slices, said in (({'plan': (500, 1490), 'hidden_state': (993, 1000)}, "output slice 'plan' is (500, 1490)"),
                         ({'plan': (0, 990), 'x': (800, 700), 'hidden_state': (993, 1000)}, "output slice 'x' is (800, 700)"),
                         ({'plan': (0, 990), 'x': (-5, 3), 'hidden_state': (993, 1000)}, "output slice 'x' is (-5, 3)"),
                         ({'plan': (0, 990), 'x': (5, 5), 'hidden_state': (993, 1000)}, "output slice 'x' is (5, 5)"),
                         ({'plan': (0.0, 990.5), 'hidden_state': (993, 1000)}, "output slice 'plan' is (0.0, 990.5)"),
                         ({'plan': (0, 990, 2), 'hidden_state': (993, 1000)}, "output slice 'plan' is (0, 990, 2)"),
                         ({'plan': (True, 990), 'hidden_state': (993, 1000)}, "output slice 'plan' is (True, 990)"),
                         ({'plan': '0:990', 'hidden_state': (993, 1000)}, "output slice 'plan' is '0:990'")):
      run = self.helper.run_data(self.helper.outputs, slices=slices)
      result = compare.parity(run, dict(run))
      self.assertEqual((result['passed'], result['frames_compared']), (False, 0), said)
      self.assert_in(f"{said}: not a span inside the 1000 values of an output", ' '.join(result['problems']))
    changed: tuple[tuple[dict[str, Any], str], ...] = (
      ({'slices': {}}, 'no output slices'), ({'output_nelem': 0}, 'no width of the output vector'),
      ({'output_nelem': 1000.0}, 'no width of the output vector'), ({'hidden_range': (993, 1001)}, 'the hidden range is (993, 1001)'))
    for changes, said in changed:
      run = self.helper.run_data(self.helper.outputs)
      run.update(changes)
      self.assert_in(said, ' '.join(compare.parity(run, dict(run))['problems']))

  def test_packed_inputs_are_one_finite_float32_row_of_twelve_a_frame(self):
    good = np.tile(PACKED, (5, 1))
    ids = np.arange(5, dtype=np.int64)
    self.assertEqual(pack_module.packed_problems(ids, good, 5), [])
    for packed, said in ((good.astype(np.float64), 'float64 (5, 12), not float32 (5, 12)'), (good.astype(np.int32), 'int32 (5, 12)'),
                         (good[:, :11], 'float32 (5, 11)'), (np.tile(np.append(PACKED, np.float32(0)), (5, 1)), 'float32 (5, 13)'),
                         (good[:4], 'float32 (4, 12)'),
                         (good.reshape(-1), 'float32 (60,)')):
      self.assert_in(f"the pack's packed inputs are {said}", ' '.join(pack_module.packed_problems(ids, packed, 5)))
    for bad in (np.nan, np.inf, -np.inf):
      packed = good.copy()
      packed[2, 3] = bad
      self.assertEqual(pack_module.packed_problems(ids, packed, 5), ["the pack's packed inputs carry a NaN or an inf"])
    self.assert_in('frame ids are int32 (5,), not int64 (5,)', ' '.join(pack_module.packed_problems(ids.astype(np.int32), good, 5)))

  def test_a_pack_whose_packed_inputs_are_not_that_cannot_be_opened(self):
    outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    for change, said in ((lambda p: p.astype(np.float64), 'float64'), (lambda p: np.concatenate([p, p[:, :1]], axis=1), r'\(30, 13\)'),
                         (lambda p: np.where(np.arange(p.size).reshape(p.shape) == 3, np.float32(np.nan), p), 'carry a NaN')):
      with tempfile.TemporaryDirectory() as directory:
        made = self.helper.logged_pack(Path(directory), outputs)
        with np.load(made.directory / pack_module.ARRAYS) as arrays:
          parts = {key: arrays[key] for key in arrays.files}
        parts['packed'] = change(parts['packed'])
        np.savez(made.directory / pack_module.ARRAYS, **parts)
        # the identity recorded for the pack is made to fit, as someone rewriting a pack by hand would make it
        meta = json.loads((made.directory / pack_module.META).read_text())
        meta['identity_sha256'] = pack_module.identity_sha256(parts['frame_id'], parts['packed'], made.warped_shape, meta['frames_sha256'])
        (made.directory / pack_module.META).write_text(json.dumps(meta))
        with self.assertRaisesRegex(ValueError, said):
          pack_module.Pack(made.directory)


class TestNoTimingIsClaimedFromNoTimes(Case):
  def test_a_run_with_nothing_timed_after_the_warmup_is_rejected(self):
    # one slow reply on the last frame of the warmup, and every slot after it passes while it is awaited
    frames, _ = paced(lambda index: 400.0 if index == 24 else 20.0, n=30, hold_s=1.0)
    self.assertEqual({f.status for f in frames[25:]}, {timing.SKIPPED})
    summary = timing.summarize(frames, THRESHOLDS, warmup=25)
    self.assertEqual((summary['latency_ms'], summary['slot_to_reply_ms'], summary['warmup']['reply_times_kept']), (None, None, 0))
    verdict = runner.verdict(frames, 30, THRESHOLDS, warmup=25)
    self.assertFalse(verdict['passed'])
    self.assert_in('no reply was timed after the warmup of 25 frames: the run says nothing about timing', verdict['problems'])
    # with times left the same run is judged as before
    self.assertTrue(runner.verdict(frames, 30, THRESHOLDS, warmup=10)['passed'])
    self.assertTrue(runner.verdict(frames, 30, THRESHOLDS)['passed'])

def paced_by_slot(first_ms: float, by_slot: dict[int, float], n: int = 60, rest_ms: float = 10.0) -> list[timing.Frame]:
  """The paced loop itself, on the clock that only moves when something sleeps: the model's first reply takes
  `first_ms`, a frame sent in a slot named in `by_slot` takes that long, every other `rest_ms`. The backend is asked
  for a latency by the order frames are sent in, so the slot each send falls in is read off a first pass."""
  order = list(range(n))
  for _ in range(8):
    frames, _ = paced(lambda index, order=order: first_ms if index == 0 else by_slot.get(order[index], rest_ms) if index < len(order) else rest_ms, n=n)
    sent = [f.index for f in frames if f.status != timing.SKIPPED]
    if sent == order:
      return frames
    order = sent   # a slow reply moved the sends after it to other slots: ask again with the slots they now fall in
  raise AssertionError('the sends did not settle into slots')


def bench_on_the_fake_clock(latency, *argv: str) -> tuple[int, str]:
  """The real command line with the synthetic backend's latencies scripted and its loop on the fake clock."""
  clock, real_backend, real_run = FakeClock(), cli.SyntheticBackend, runner.run
  said = io.StringIO()
  with mock.patch.object(cli, 'SyntheticBackend', lambda latency_ms: real_backend(latency, sleep=clock.sleep)), \
       mock.patch.object(runner, 'run', functools.partial(real_run, clock=clock, sleep=clock.sleep)), contextlib.redirect_stderr(said), \
       contextlib.redirect_stdout(io.StringIO()):
    code = cli.main(['bench', '--backend', 'synthetic', '--rate', '20', *argv])
  return code, said.getvalue()


class TestASlowFirstReplyThroughTheLoop(Case):
  """What the loop does with a model's slow first reply, and what the handover rules make of it: nothing here is a
  status built by hand. modeld's camera client keeps only the newest frame, so when the wait for a first reply ends
  the newest camera frame is run; the loop skips the slots that have wholly passed and sends the one under way."""

  def test_the_slots_wholly_passed_are_dropped_and_the_one_under_way_is_the_models_second_frame(self):
    frames = paced_by_slot(190.0, {})
    self.assertEqual([f.status for f in frames[:6]], [timing.LATE, timing.SKIPPED, timing.SKIPPED, timing.LATE, timing.OK, timing.OK])
    third = frames[3]
    assert third.sent_s is not None and third.slot_latency_ms is not None
    # sent 40 ms into its slot and answered in 10: late by the bench's clock, which runs from the slot
    self.assertEqual((round((third.sent_s - third.slot_s) * 1e3), round(third.slot_latency_ms), round(third.latency_ms or 0)), (40, 50, 10))
    self.assertEqual(timing.handovers(frames, THRESHOLDS), [])   # a held frame, and the model's second: a settling frame

  def test_the_proving_frames_are_slots_5_to_21_after_a_first_reply_of_190_ms(self):
    for slot in range(4, 26):
      events = timing.handovers(paced_by_slot(190.0, {slot: 47.0}), THRESHOLDS)
      found = [(e['index'], e['rule'], e['frame_of_model']) for e in events]
      # slot 3 is frame 2, so slot s is frame s - 1: frames 4 to 20 are slots 5 to 21
      self.assertEqual(found, [(slot, 'proving', slot - 1)] if 5 <= slot <= 21 else [], slot)

  def test_the_case_as_it_was_put_47_ms_at_slot_22_is_the_models_21st_frame(self):
    frames = paced_by_slot(190.0, {22: 47.0})
    self.assertEqual((frames[22].status, timing.handovers(frames, THRESHOLDS)), (timing.LATE, []))
    self.assertEqual(rules(frames), pinned([f.status for f in frames]))
    # one slot sooner it is the 20th, and one held frame there hands back
    self.assertEqual(rules(paced_by_slot(190.0, {21: 47.0})), [(21, 'proving')])

  def test_how_many_slots_are_dropped_follows_the_first_reply(self):
    for first_ms, dropped, second_frame_slot in ((30.0, 0, 1), (60.0, 0, 1), (90.0, 0, 1), (110.0, 1, 2), (140.0, 1, 2), (160.0, 2, 3), (199.0, 2, 3)):
      frames = paced_by_slot(first_ms, {})
      sent = [f.index for f in frames if f.status != timing.SKIPPED]
      self.assertEqual((sum(f.status == timing.SKIPPED for f in frames[:6]), sent[1]), (dropped, second_frame_slot), first_ms)
      # the model's fourth frame is two slots after its second: held there it hands back, one slot sooner it does not
      self.assertEqual(rules(paced_by_slot(first_ms, {second_frame_slot + 2: 47.0})), [(second_frame_slot + 2, 'proving')], first_ms)
      self.assertEqual(rules(paced_by_slot(first_ms, {second_frame_slot + 1: 47.0})), [], first_ms)
      self.assertEqual(rules(paced_by_slot(first_ms, {second_frame_slot + 18: 47.0})), [(second_frame_slot + 18, 'proving')], first_ms)
      self.assertEqual(rules(paced_by_slot(first_ms, {second_frame_slot + 19: 47.0})), [], first_ms)

  def test_a_first_reply_past_the_clients_deadline_is_a_lost_link_not_a_wait(self):
    frames = paced_by_slot(250.0, {})
    first = timing.handovers(frames, THRESHOLDS)[0]
    self.assertEqual((first['index'], first['rule'], first['frame_of_model']), (0, 'lost', 1))

  def test_the_model_that_rejoins_is_waited_for_in_the_same_way(self):
    """Five held in a row hand back at slot 34. The bench's next frame is the first of the model that rejoins."""
    held = dict.fromkeys(range(30, 35), 47.0)
    self.assertEqual(rules(paced_by_slot(10.0, held)), [(34, 'in_a_row')])
    # its first reply takes 190 ms: slots 36 and 37 are dropped, slot 38 is its second frame, slot 40 its fourth
    slow = {**held, 35: 190.0}
    frames = paced_by_slot(10.0, slow)
    self.assertEqual([f.status for f in frames[35:40]], [timing.LATE, timing.SKIPPED, timing.SKIPPED, timing.LATE, timing.OK])
    self.assertEqual(rules(frames), [(34, 'in_a_row')])
    for slot, expected in ((39, []), (40, [(40, 'proving', 4)]), (56, [(56, 'proving', 20)]), (57, [])):
      events = timing.handovers(paced_by_slot(10.0, {**slow, slot: 47.0}), THRESHOLDS)
      self.assertEqual([(e['index'], e['rule'], e['frame_of_model']) for e in events][1:], expected, slot)
    # and after a hand-back among the proving frames, the same again
    again = paced_by_slot(10.0, {8: 47.0, 9: 190.0, 14: 47.0})
    self.assertEqual([(e['index'], e['rule'], e['frame_of_model']) for e in timing.handovers(again, THRESHOLDS)],
                     [(8, 'proving', 9), (14, 'proving', 4)])

  def test_the_loop_and_the_reference_agree_on_any_such_start(self):
    rng = np.random.default_rng(3)
    for trial in range(60):
      first_ms = float(rng.choice([20.0, 70.0, 120.0, 170.0, 190.0]))
      slots = {int(s): float(rng.choice([47.0, 60.0, 120.0])) for s in rng.choice(np.arange(4, 55), size=int(rng.integers(0, 5)), replace=False)}
      frames, _ = paced(lambda index, first_ms=first_ms, slots=slots: first_ms if index == 0 else slots.get(index, 10.0), n=60)
      self.assertEqual(rules(frames), pinned([f.status for f in frames]), trial)

  def test_the_command_line_says_the_same(self):
    for slot, code in ((22, 0), (21, 1), (5, 1), (4, 0)):
      order = [f.index for f in paced_by_slot(190.0, {}, n=40) if f.status != timing.SKIPPED]
      latency = lambda index, slot=slot, order=order: 190.0 if index == 0 else 47.0 if order[index] == slot else 10.0   # noqa: E731
      with tempfile.TemporaryDirectory() as directory:
        out = Path(directory) / 'report.json'
        got, said = bench_on_the_fake_clock(latency, '--n', '40', '--require-hold', '--out', str(out))
        report = json.loads(out.read_text())
      self.assertEqual(got, code, (slot, said))
      self.assertEqual([f['status'] for f in report['frames'][:4]], [timing.LATE, timing.SKIPPED, timing.SKIPPED, timing.LATE])
      self.assertEqual([(e['index'], e['frame_of_model']) for e in report['summary']['handovers']], [(slot, slot - 1)] if code else [])
      self.assertEqual(report['summary']['would_hold_big_model'], not code)


class TestNoFramesSayNothingOfHolding(Case):
  def test_an_empty_summary_does_not_say_the_model_would_be_held(self):
    empty = timing.summarize([], THRESHOLDS, 0)
    self.assertEqual((empty['would_hold_big_model'], empty['handovers'], empty['frames']), (None, [], 0))
    one, _ = paced(n=1)
    self.assertIs(timing.summarize(one, THRESHOLDS, 0)['would_hold_big_model'], True)
    self.assertIsNone(timing.summarize(one, timing.Thresholds(rate_hz=0.0), 0)['would_hold_big_model'])


class TestModelFilesNamedAreTheFilesRun(Case):
  """Every model file named is hashed into the result. `--onnx A --vision B --policy C` hashed all three and ran the pair."""

  def refused(self, said: str, *argv: str) -> None:
    built = []
    with tempfile.TemporaryDirectory() as directory, mock.patch.object(cli, 'SplitReferenceBackend', lambda *a, **k: built.append('split')), \
         mock.patch.object(cli, 'ReferenceBackend', lambda *a, **k: built.append('one')), \
         mock.patch.object(cli, 'LinkBackend', lambda *a, **k: built.append('link')):
      paths = {}
      for part in ('onnx', 'vision', 'policy'):
        paths[part] = Path(directory) / f"{part}.onnx"
        paths[part].write_bytes(f"not a model: {part}".encode())
      out = Path(directory) / 'report.json'
      named = [str(paths[a[1:]]) if a.startswith('@') else a for a in argv]
      with self.assertRaises(SystemExit) as refusal, contextlib.redirect_stderr(io.StringIO()):
        cli.main(['bench', '--jetlink-dir', directory, '--n', '6', '--warmup', '1', '--out', str(out), *named])
      self.assert_in(said, str(refusal.exception))
      self.assertEqual((built, out.exists()), ([], False), argv)   # before any backend is made or anything is written

  def test_a_single_graph_named_beside_a_pair_is_refused(self):
    for unpinned in (['--allow-unpinned'], ['--model', 'gwm-v9'], ['--model', 'cheddar']):
      self.refused('--onnx with --vision and --policy names files that would not all run', '--backend', 'reference', *unpinned,
                   '--onnx', '@onnx', '--vision', '@vision', '--policy', '@policy')
      self.refused('a server is asked for one model by the hash of one --onnx: --vision, --policy would not be used', '--backend', 'link', *unpinned,
                   '--onnx', '@onnx', '--vision', '@vision', '--policy', '@policy')
    self.refused('--onnx with --policy names files that would not all run', '--backend', 'reference', '--allow-unpinned', '--onnx', '@onnx',
                 '--policy', '@policy')
    self.refused('--onnx with --vision names files that would not all run', '--backend', 'reference', '--allow-unpinned', '--onnx', '@onnx',
                 '--vision', '@vision')

  def test_half_a_pair_is_refused(self):
    self.refused('a split model is a --vision and a --policy: only --vision was given', '--backend', 'reference', '--allow-unpinned', '--vision', '@vision')
    self.refused('a split model is a --vision and a --policy: only --policy was given', '--backend', 'reference', '--allow-unpinned', '--policy', '@policy')

  def test_files_or_a_hash_that_the_backend_would_not_use_are_refused(self):
    self.refused('a server is asked for one model by the hash of one --onnx', '--backend', 'link', '--allow-unpinned', '--vision', '@vision',
                 '--policy', '@policy')
    self.refused('the synthetic model has no files and no other name: --onnx would not be used', '--backend', 'synthetic', '--onnx', '@onnx')
    self.refused('the reference runs files named here: --sha256, --nbytes would not be used', '--backend', 'reference', '--allow-unpinned',
                 '--onnx', '@onnx', '--sha256', '5' * 64, '--nbytes', '10')
    self.refused('--sha256 and --nbytes name a model a server already has', '--backend', 'link', '--allow-unpinned', '--onnx', '@onnx',
                 '--sha256', '5' * 64, '--nbytes', '10')
    self.refused('--sha256 and --nbytes go together', '--backend', 'link', '--allow-unpinned', '--sha256', '5' * 64)

  def test_the_combinations_that_are_one_model_are_not_refused_here(self):
    nothing = {'stand_in': False, 'allow_unpinned': False, 'model': None, 'onnx': None, 'vision': None, 'policy': None, 'sha256': None, 'nbytes': None}
    for named in ({'backend': 'reference', 'onnx': 'a'}, {'backend': 'reference', 'vision': 'b', 'policy': 'c'}, {'backend': 'link', 'onnx': 'a'},
                  {'backend': 'link', 'sha256': '5' * 64, 'nbytes': 10}, {'backend': 'link', 'model': 'cheddar'}, {'backend': 'synthetic'},
                  {'backend': 'link', 'stand_in': True}, {'backend': 'reference', 'model': 'gwm-v9', 'vision': 'b', 'policy': 'c'}):
      self.assertIsNone(cli._file_arguments_problem(argparse.Namespace(**{**nothing, **named})), named)


class TestWhatRanIsCheckedBeforeAnythingIsReported(Case):
  """A hello that named its backend 'synthetic' beside a real hash, size and checkpoint was accepted on the wire and
  reported; the same record in saved outputs was refused. The two are one check now, made before any report."""
  REAL, NBYTES = '5' * 64, 12345

  def test_the_handshake_reserves_the_name_of_the_stand_in_in_this_process(self):
    pinned_jetlink = pins.load()['jetlink']
    spec = argparse.Namespace(sha256=self.REAL, nbytes=self.NBYTES, checkpoint='unit')
    said = backends.LinkBackend.declaration_problem({'backend': 'synthetic'}, spec, self.REAL, self.NBYTES, False, pinned_jetlink)
    self.assert_in("the hello names its backend 'synthetic'", said or '')
    self.assertIsNone(backends.LinkBackend.declaration_problem({'backend': 'coreml'}, spec, self.REAL, self.NBYTES, False, pinned_jetlink))
    # and what the handshake refuses, a saved record of it is refused for
    record = {**SERVER_INFO, 'backend': 'synthetic', 'sha256': self.REAL, 'requested_sha256': self.REAL, 'nbytes': self.NBYTES}
    helper = base.TestCompare()
    helper.setUp()
    run = helper.run_data(helper.outputs, backend=record, verification=compare.REPORTED_BY_SERVER, model={'onnx': self.REAL})
    self.assertNotEqual(compare.model_account_problems({**run, 'output_slices': run['slices']}), [])

  def served(self, stack: contextlib.ExitStack, backend_name: str):
    from tools.rivpilot.jetlink_bench import loopback
    for name, value in (('STAND_IN_BACKEND', backend_name), ('STAND_IN_CHECKPOINT', 'unit'), ('SYNTHETIC_SHA256', self.REAL),
                        ('SYNTHETIC_NBYTES', self.NBYTES)):
      stack.enter_context(mock.patch.object(loopback, name, value))
    return stack.enter_context(loopback.LoopbackServer(JETLINK_DIR))

  def bench(self, server, directory: Path, save: bool) -> tuple[int, str, list[str]]:
    argv = ['bench', '--backend', 'link', '--jetlink-dir', str(JETLINK_DIR), '--port', str(server.port), '--allow-unpinned', '--sha256', self.REAL,
            '--nbytes', str(self.NBYTES), '--n', '20', '--warmup', '2', '--out', str(directory / 'report.json')]
    said = io.StringIO()
    with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
      code = cli.main(argv + (['--save-outputs', str(directory / 'outputs.npz')] if save else []))
    return code, said.getvalue(), sorted(p.name for p in directory.iterdir())

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_a_server_that_calls_itself_synthetic_is_refused_with_or_without_saved_outputs(self):
    for save in (False, True):
      with contextlib.ExitStack() as stack, tempfile.TemporaryDirectory() as directory:
        code, said, files = self.bench(self.served(stack, 'synthetic'), Path(directory), save)
      self.assertEqual((code, files), (2, []), said)
      self.assert_in("cannot start: the hello names its backend 'synthetic'", said)

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_a_record_the_handshake_let_through_is_still_not_reported(self):
    """The second line: were the handshake to miss it, as it did, the report is held to what `compare` will hold it to."""
    for save in (False, True):
      with contextlib.ExitStack() as stack, tempfile.TemporaryDirectory() as directory:
        stack.enter_context(mock.patch.object(backends.LinkBackend, 'declaration_problem', staticmethod(lambda *args: None)))
        stack.enter_context(mock.patch.object(backends.LinkBackend, 'hello_problem', staticmethod(lambda *args: None)))
        code, said, files = self.bench(self.served(stack, 'synthetic'), Path(directory), save)
      self.assertEqual((code, files), (2, []), said)
      self.assert_in('nothing is reported: the run does not say consistently what ran', said)
      self.assert_in('the synthetic stand-in is claimed in part', said)
      self.assertNotIn('Traceback', said)

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_a_server_with_a_name_of_its_own_is_reported_both_ways_and_its_outputs_compare(self):
    for save in (False, True):
      with contextlib.ExitStack() as stack, tempfile.TemporaryDirectory() as directory:
        code, said, files = self.bench(self.served(stack, 'coreml'), Path(directory), save)
        self.assertEqual((code, files), (0, ['outputs.npz', 'report.json'] if save else ['report.json']), said)
        if save:
          self.assertEqual(compare.provenance(compare.load_outputs(Path(directory) / 'outputs.npz')), [])

class TestAPinnedNameIsHeldToThePinnedModel(Case):
  """A server reported Springbok's pinned hash and size, with Fairy Tale's checkpoint or an output 64 wide, and the
  run was accepted as Springbok live, in the JSON report and in saved outputs. One function says what a pin holds
  a model to (pins.identity_problems), and the link, the reference and `compare` all ask it."""
  MODELS = pins.load()['models']
  # (what is seen, the fact it is wrong in or None): the same table for the function, a saved record and a live link
  CASES = (({}, None), ({'checkpoint': 'fairy-tale-v1.1'}, 'checkpoint'), ({'checkpoint': 'not-a-checkpoint'}, 'checkpoint'),
           ({'output_nelem': 64}, 'output_nelem'), ({'output_nelem': 2580}, 'output_nelem'), ({'output_nelem': 18453}, 'output_nelem'),
           ({'layout': 'queued'}, 'layout'), ({'layout': 'split'}, 'layout'), ({'checkpoint': 'fairy-tale-v1.1', 'output_nelem': 64}, 'checkpoint'),
           ({'nbytes': 1}, 'nbytes'), ({'nbytes': 766137037}, 'nbytes'), ({'nbytes': 82558205.0, 'layout': 'split'}, 'layout'))

  def seen(self, key: str, change: dict) -> dict:
    entry = self.MODELS[key]
    seen = pins.pinned_facts(entry)
    seen.update({fact: self.MODELS[value]['checkpoint'] if value in self.MODELS else value for fact, value in change.items()})
    return seen

  def test_each_fact_a_pin_has_is_held_to_what_ran(self):
    for key in ('springbok', 'fairy-tale-v1.1', 'lebowski', 'cheddar'):
      for change, wrong in self.CASES:
        seen = self.seen(key, change)
        # for some models a value in the table is the model's own: what is wrong is worked out, not read from the table
        differs = [fact for fact in pins.IDENTITY_FACTS if seen[fact] != pins.pinned_facts(self.MODELS[key])[fact]]
        problems = pins.identity_problems(key, seen)
        self.assertEqual(len(problems), len(differs), (key, change, problems))
        for fact, problem in zip(differs, problems, strict=True):
          self.assert_in(f"{key} is pinned with {fact} ", problem)
          self.assert_in('it is not that model', problem)
        own = pins.pinned_facts(self.MODELS[key])
        self.assertTrue(wrong is None or key == 'fairy-tale-v1.1' or wrong in differs or seen[wrong] == own[wrong], (key, change))

  def test_what_a_pin_does_not_say_and_a_name_that_is_not_pinned_hold_nothing(self):
    self.assertEqual(pins.identity_problems('unpinned', {'checkpoint': 'x', 'output_nelem': 64, 'layout': 'queued'}), [])
    self.assertEqual(pins.identity_problems('gwm-v9', {'checkpoint': ['a', 'b'], 'output_nelem': 1234, 'layout': 'split'}), [])
    self.assert_in('gwm-v9 is pinned with layout', ' '.join(pins.identity_problems('gwm-v9', {'layout': 'stateful'})))
    # a fact not seen is no disagreement where the caller has no more to go on, and is one in a record meant to be whole
    self.assertEqual(pins.identity_problems('springbok', {'checkpoint': self.MODELS['springbok']['checkpoint']}), [])
    silent = pins.identity_problems('springbok', {'checkpoint': self.MODELS['springbok']['checkpoint']}, complete=True)
    self.assertEqual(len(silent), 3)   # the width, the kind of graph and the size
    self.assert_in('the record of what ran gives none', silent[0])
    self.assert_in('springbok is pinned with output_nelem', ' '.join(pins.identity_problems('springbok', {'output_nelem': True})))

  def test_a_saved_record_of_the_reference_is_held_to_it(self):
    helper = base.TestCompare()
    helper.setUp()
    for key in ('cheddar', 'springbok', 'lebowski'):
      good = helper.pinned_run(key, n=3)
      self.assertEqual(compare.provenance(good), [], key)
      self.assertEqual(compare.model_account_problems({**good, 'output_slices': good['slices']}), [], key)
      for change, wrong in self.CASES:
        seen = self.seen(key, change)
        differs = [fact for fact in pins.IDENTITY_FACTS if seen[fact] != pins.pinned_facts(self.MODELS[key])[fact]]
        run = helper.pinned_run(key, n=3)
        run['backend'] = {**run['backend'], 'checkpoint': seen['checkpoint'], 'layout': seen['layout'], 'nbytes': seen['nbytes']}
        run['output_nelem'] = seen['output_nelem']
        for check in (compare.provenance(run), compare.model_account_problems({**run, 'output_slices': run['slices']})):
          for fact in differs:
            self.assert_in(f"{key} is pinned with {fact} ", ' '.join(check), (key, change))
          self.assertEqual('is pinned with' in ' '.join(check), bool(differs), (key, change, wrong))
      silent = helper.pinned_run(key, n=3)
      silent['backend'] = {k: v for k, v in silent['backend'].items() if k != 'checkpoint'}
      self.assert_in(f"{key} is pinned with checkpoint", ' '.join(compare.provenance(silent)))

  def test_a_saved_record_of_a_server_is_held_to_it(self):
    helper = base.TestCompare()
    helper.setUp()
    entry = self.MODELS['springbok']
    onnx = entry['files']['onnx']

    def record(**changes) -> dict:
      backend = {**SERVER_INFO, 'sha256': onnx['sha256'], 'requested_sha256': onnx['sha256'], 'nbytes': onnx['nbytes'],
                 'checkpoint': entry['checkpoint'], 'layout': 'stateful'}
      backend.update({k: v for k, v in changes.items() if k != 'output_nelem'})
      return helper.pinned_run('springbok', n=3, backend=backend, verification=compare.REPORTED_BY_SERVER,
                               output_nelem=changes.get('output_nelem', entry['output_nelem']))
    self.assertEqual(compare.provenance(record()), [])
    self.assert_in('springbok is pinned with checkpoint', ' '.join(compare.provenance(record(checkpoint=self.MODELS['fairy-tale-v1.1']['checkpoint']))))
    self.assert_in('springbok is pinned with output_nelem 18452, and what ran has output_nelem 64', ' '.join(compare.provenance(record(output_nelem=64))))
    self.assert_in('springbok is pinned with layout', ' '.join(compare.provenance(record(layout='queued'))))
    # a record that is silent on a fact the pin has is not read as agreeing
    silent = record()
    del silent['backend']['layout']
    self.assert_in("springbok is pinned with layout 'stateful', and the record of what ran gives none", ' '.join(compare.provenance(silent)))

  def serve(self, stack: contextlib.ExitStack, checkpoint: str, sha256: str, nbytes: int):
    from tools.rivpilot.jetlink_bench import loopback
    for name, value in (('STAND_IN_BACKEND', 'coreml'), ('STAND_IN_CHECKPOINT', checkpoint), ('SYNTHETIC_SHA256', sha256), ('SYNTHETIC_NBYTES', nbytes)):
      stack.enter_context(mock.patch.object(loopback, name, value))
    return stack.enter_context(loopback.LoopbackServer(JETLINK_DIR))

  def bench(self, server, directory: Path, save: bool, *model: str) -> tuple[int, str, list[str]]:
    argv = ['bench', '--backend', 'link', '--jetlink-dir', str(JETLINK_DIR), '--port', str(server.port), *model, '--n', '20', '--warmup', '2',
            '--out', str(directory / 'report.json')]
    said = io.StringIO()
    with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
      code = cli.main(argv + (['--save-outputs', str(directory / 'outputs.npz')] if save else []))
    return code, said.getvalue(), sorted(p.name for p in directory.iterdir())

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_a_live_server_with_a_pinned_hash_and_another_models_account_is_refused_json_only_and_saved(self):
    entry = self.MODELS['springbok']
    onnx = entry['files']['onnx']
    for checkpoint, said in ((self.MODELS['fairy-tale-v1.1']['checkpoint'], 'springbok is pinned with checkpoint'),
                             (entry['checkpoint'], 'springbok is pinned with output_nelem 18452, and what ran has output_nelem 64')):
      for save in (False, True):
        with contextlib.ExitStack() as stack, tempfile.TemporaryDirectory() as directory:
          code, text, files = self.bench(self.serve(stack, checkpoint, onnx['sha256'], onnx['nbytes']), Path(directory), save, '--model', 'springbok')
        self.assertEqual((code, files), (2, []), text)
        self.assert_in(f"cannot start: {said}", text)

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_were_the_link_to_let_it_through_the_report_is_still_refused(self):
    entry = self.MODELS['springbok']
    onnx = entry['files']['onnx']
    for save in (False, True):
      with contextlib.ExitStack() as stack, tempfile.TemporaryDirectory() as directory:
        stack.enter_context(mock.patch.object(backends, '_held_to_pin', lambda *args: None))
        stack.enter_context(mock.patch.object(backends, 'pinned_spans', lambda *args: None))   # and the pin's declared slices
        code, text, files = self.bench(self.serve(stack, entry['checkpoint'], onnx['sha256'], onnx['nbytes']), Path(directory), save, '--model', 'springbok')
      self.assertEqual((code, files), (2, []), text)
      self.assert_in('nothing is reported: the run does not say consistently what ran', text)
      self.assert_in('springbok is pinned with output_nelem 18452', text)

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_the_same_server_under_no_pinned_name_is_held_to_no_pin(self):
    with contextlib.ExitStack() as stack, tempfile.TemporaryDirectory() as directory:
      code, text, files = self.bench(self.serve(stack, 'unit', '5' * 64, 12345), Path(directory), True, '--allow-unpinned', '--sha256', '5' * 64,
                                     '--nbytes', '12345')
      self.assertEqual((code, files), (0, ['outputs.npz', 'report.json']), text)
      self.assertEqual(compare.provenance(compare.load_outputs(Path(directory) / 'outputs.npz')), [])

  def test_the_reference_is_held_to_it_as_the_link_is(self):
    entry = self.MODELS['cheddar']
    backends._held_to_pin('cheddar', entry['checkpoint'], entry['output_nelem'], entry['layout'], entry['files']['onnx']['nbytes'])
    backends._held_to_pin('unpinned', 'anything', 7, 'queued')
    backends._held_to_pin(None, 'anything', 7, 'queued')
    for checkpoint, width, kind, said in ((self.MODELS['lebowski']['checkpoint'], entry['output_nelem'], entry['layout'], 'pinned with checkpoint'),
                                          (entry['checkpoint'], 64, entry['layout'], 'pinned with output_nelem 2580'),
                                          (entry['checkpoint'], entry['output_nelem'], 'queued', 'pinned with layout')):
      with self.assertRaisesRegex(BackendError, said):
        backends._held_to_pin('cheddar', checkpoint, width, kind)


class TestOptionsThatWouldNotBeUsedAreRefused(Case):
  """One table of which model options each way of running uses; everything given beside them is refused before a
  backend is made. `--stand-in` ignored `--vision` and `--policy`, and the synthetic backend ignored `--model`."""
  VALUES = {'model': ['--model', 'cheddar'], 'allow_unpinned': ['--allow-unpinned'], 'onnx': ['--onnx', '@'], 'vision': ['--vision', '@'],
            'policy': ['--policy', '@'], 'sha256': ['--sha256', '5' * 64], 'nbytes': ['--nbytes', '10']}
  WAYS = {'synthetic': ['--backend', 'synthetic'], 'stand-in': ['--backend', 'link', '--stand-in'], 'reference': ['--backend', 'reference'],
          'link': ['--backend', 'link']}

  def attempt(self, *argv: str) -> tuple[str | None, list[str]]:
    """The refusal, if any, and which backends were made."""
    built: list[str] = []

    def make(kind):
      def made(*args, **kwargs):
        built.append(kind)
        raise BackendError('made, which is as far as this test goes')
      return made
    with tempfile.TemporaryDirectory() as directory, mock.patch.object(cli, 'SplitReferenceBackend', make('split')), \
         mock.patch.object(cli, 'ReferenceBackend', make('one')), mock.patch.object(cli, 'LinkBackend', make('link')), \
         mock.patch.object(cli, 'SyntheticBackend', make('synthetic')), mock.patch.object(cli.pins, 'verify_checkout', lambda *a, **k: 'c' * 40), \
         mock.patch.object(cli.pins, 'verify_model', lambda key, files, pinned: dict.fromkeys(files, ('0' * 64, 1))), \
         mock.patch.object(cli.pins, 'sha256_file', lambda path: ('1' * 64, 1)), contextlib.redirect_stderr(io.StringIO()):
      file = Path(directory) / 'file.onnx'
      file.write_bytes(b'not a model')
      try:
        cli.main(['bench', '--jetlink-dir', directory, '--n', '6', '--warmup', '1', '--rate', '0', *(str(file) if a == '@' else a for a in argv)])
      except SystemExit as e:
        return str(e), built
    return None, built

  def test_every_option_a_way_of_running_does_not_use_is_refused_alone(self):
    for way, base_argv in self.WAYS.items():
      for option, argv in self.VALUES.items():
        refusal, built = self.attempt(*base_argv, *argv)
        if option in cli.USES[way]:
          continue   # used: whether the rest of the command is complete is another test's
        self.assertEqual(built, [], (way, option))
        self.assertIsNotNone(refusal, (way, option))
        assert refusal is not None
        self.assert_in(f"--{option.replace('_', '-')}", refusal, (way, option))
        self.assertTrue('would not be used' in refusal or 'go together' in refusal, refusal)

  def test_the_cases_as_they_were_put(self):
    for argv, said in ((['--backend', 'link', '--stand-in', '--vision', '@'], 'names the model itself: --vision would not be used'),
                       (['--backend', 'link', '--stand-in', '--policy', '@'], 'names the model itself: --policy would not be used'),
                       (['--backend', 'link', '--stand-in', '--vision', '@', '--policy', '@'], 'names the model itself: --vision, --policy would not be used'),
                       (['--backend', 'link', '--stand-in', '--onnx', '@'], 'names the model itself: --onnx would not be used'),
                       (['--backend', 'synthetic', '--model', 'cheddar'], 'the synthetic model has no files and no other name: --model would not be used'),
                       (['--backend', 'synthetic', '--model', 'synthetic'], '--model would not be used'),
                       (['--backend', 'synthetic', '--allow-unpinned'], '--allow-unpinned would not be used'),
                       (['--backend', 'synthetic', '--stand-in'], '--stand-in is for --backend link'),
                       (['--backend', 'reference', '--stand-in', '--onnx', '@'], '--stand-in is for --backend link'),
                       (['--backend', 'reference', '--model', 'cheddar', '--allow-unpinned', '--onnx', '@'],
                        '--allow-unpinned is for a model this tool has no pin'),
                       (['--backend', 'link', '--model', 'springbok', '--sha256', '5' * 64, '--nbytes', '10'], 'here they would not be used'),
                       (['--backend', 'link', '--allow-unpinned', '--nbytes', '10'], '--sha256 and --nbytes go together')):
      refusal, built = self.attempt(*argv)
      self.assertEqual(built, [], argv)
      self.assert_in(said, refusal or '', argv)

  def test_what_each_way_uses_reaches_its_backend(self):
    for argv, kind in ((['--backend', 'synthetic'], 'synthetic'), (['--backend', 'link', '--stand-in'], 'link'),
                       (['--backend', 'reference', '--model', 'cheddar', '--onnx', '@'], 'one'),
                       (['--backend', 'reference', '--allow-unpinned', '--onnx', '@'], 'one'),
                       (['--backend', 'reference', '--model', 'gwm-v9', '--vision', '@', '--policy', '@'], 'split'),
                       (['--backend', 'reference', '--allow-unpinned', '--vision', '@', '--policy', '@'], 'split'),
                       (['--backend', 'link', '--model', 'springbok'], 'link'), (['--backend', 'link', '--model', 'springbok', '--onnx', '@'], 'link'),
                       (['--backend', 'link', '--allow-unpinned', '--onnx', '@'], 'link'),
                       (['--backend', 'link', '--allow-unpinned', '--sha256', '5' * 64, '--nbytes', '10'], 'link')):
      refusal, built = self.attempt(*argv)
      self.assertEqual((refusal, built), (None, [kind]), argv)


class TestWhatIsReadFromASliceIsInsideIt(Case):
  """The request was read from the second value of the action slice whatever the slice held: (990, 991) read output
  991, outside it, and (999, 1000) read past the output. One table says what is read from which slice."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.pack = self.helper.logged_pack(Path(self.directory.name), self.outputs)

  # (slices, what is said or None for readable)
  CASES: tuple[tuple[dict, str | None], ...] = (
    ({'plan': (0, 990), 'hidden_state': (993, 1000)}, None),
    ({'plan': (0, 495)}, None),
    ({'plan': (498, 993)}, None),
    ({'plan': (0, 990), 'action': (990, 992)}, None),
    ({'plan': (0, 990), 'action': (991, 993)}, None),
    ({'plan': (0, 990), 'action': (990, 992)}, None),
    ({'plan': (0, 990), 'action': (990, 991)}, "the layout's action slice holds 1 values, an action is 2"),
    ({'plan': (0, 990), 'action': (992, 993)}, "the layout's action slice holds 1 values, an action is 2"),
    ({'plan': (0, 494)}, "the layout's plan slice holds 494 values, a plan is 495"),
    ({'plan': (0, 400), 'hidden_state': (993, 1000)}, "the layout's plan slice holds 400 values, a plan is 495"),
    ({'plan': (600, 1000)}, "the layout's plan slice holds 400 values, a plan is 495"),
    ({'plan': (510, 1005)}, 'past the 1000 values of an output'),
    ({'plan': (0, 990), 'action': (999, 1001)}, 'past the 1000 values of an output'),
    ({'plan': (0, 990), 'action': (992, 990)}, "the layout's action slice is (992, 990): not a span of the output"),
    ({'plan': (0, 990), 'action': 'last two'}, "the layout's action slice is 'last two': not a span of the output"),
  )

  def test_the_table_for_the_check_itself(self):
    for slices, said in self.CASES:
      problems = compare.reading_problems(slices, 1000)
      self.assertEqual(bool(problems), said is not None, (slices, problems))
      if said:
        self.assert_in(said, ' '.join(problems))
    self.assertEqual(compare.reading_problems(None), ['no output slices'])
    self.assertEqual(compare.reading_problems({'anything': (0, 1), 'lead_prob': (0, 1)}, 1000), [])   # read for nothing here

  def test_the_comparison_with_the_log_reads_nothing_it_has_not_checked(self):
    for slices, said in self.CASES:
      run = self.helper.run_data(self.outputs, inputs=whole_run_inputs(self.pack, 30), slices=slices)
      with np.errstate(all='raise'):
        result = compare.versus_logged(run, self.pack, warmup=5)
      self.assertEqual(result['valid'], said is None, (slices, result['problems']))
      if said:
        self.assertEqual(result['frames_compared'], 0)
        self.assertNotIn('requested_acceleration', result)

  def test_the_readers_refuse_by_themselves(self):
    for slices, _said in self.CASES:
      plan_bad = bool(compare.reading_problems({'plan': slices['plan']}, 1000))
      action_bad = bool(compare.reading_problems({'action': slices['action']}, 1000)) if 'action' in slices else plan_bad
      for bad, reader in ((plan_bad, lambda s: compare.plan(self.outputs, s)),
                          (action_bad, lambda s: compare.requested_acceleration({'outputs': self.outputs, 'slices': s}, np.full(30, 0.675)))):
        if bad:
          with self.assertRaises(ValueError):
            reader(slices)
        else:
          reader(slices)
    with self.assertRaisesRegex(ValueError, 'the layout names no plan slice'):
      compare.plan(self.outputs, {'action': (990, 992)})

  def test_the_action_read_is_the_slices_second_value(self):
    for start in (0, 500, 990, 998):
      run = {'outputs': self.outputs, 'slices': {'plan': (0, 495), 'action': (start, start + 2)}}
      np.testing.assert_array_equal(compare.requested_acceleration(run, np.full(30, 0.675)), self.outputs[:, start + 1].astype(np.float64))


class TestTimesDoNotDependOnWhereTheClockStarts(Case):
  """A reply of exactly 46 ms was late or on time, and one ending exactly on a slot sent the next frame or skipped it,
  by the low bits of where the clock began. Times are whole microseconds since the run began."""
  ORIGINS = (0.0, 100.0, 12345.678, 1e6, 3.7e7)

  def run_at(self, origin: float, latency, n: int = 60) -> list[timing.Frame]:
    clock = FakeClock()
    clock.now = origin
    backend = SyntheticBackend(latency, sleep=clock.sleep)
    frames, _ = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, n), THRESHOLDS, hold_s=THRESHOLDS.lost_s, clock=clock, sleep=clock.sleep)
    return frames

  # (every reply's ms, the statuses of the first slots)
  EXACT: tuple[tuple[float, list[str]], ...] = (
    (45.999, [timing.OK] * 6), (46.0, [timing.OK] * 6), (46.001, [timing.LATE] * 6), (50.0, [timing.LATE] * 6),
    (100.0, [timing.LATE, timing.SKIPPED, timing.LATE, timing.SKIPPED, timing.LATE, timing.SKIPPED]),
    (99.999, [timing.LATE, timing.LATE, timing.SKIPPED, timing.LATE, timing.SKIPPED, timing.LATE]),
    (150.0, [timing.LATE, timing.SKIPPED, timing.SKIPPED, timing.LATE, timing.SKIPPED, timing.SKIPPED]),
  )

  def test_a_reply_exactly_on_a_threshold_is_scored_the_same_from_any_origin(self):
    for ms, first in self.EXACT:
      runs = [self.run_at(origin, lambda index, ms=ms: ms) for origin in self.ORIGINS]
      for origin, frames in zip(self.ORIGINS, runs, strict=True):
        self.assertEqual([f.status for f in frames[:6]], first, (ms, origin))
        self.assertEqual([(f.status, f.latency_ms, f.slot_latency_ms, f.sent_s) for f in frames],
                         [(f.status, f.latency_ms, f.slot_latency_ms, f.sent_s) for f in runs[0]], (ms, origin))
        self.assertEqual(timing.handovers(frames, THRESHOLDS), timing.handovers(runs[0], THRESHOLDS), (ms, origin))

  def test_the_times_recorded_are_the_times_asked_for(self):
    for origin in self.ORIGINS:
      frames = self.run_at(origin, lambda index: 46.0, n=10)
      self.assertEqual({(f.latency_ms, f.slot_latency_ms) for f in frames}, {(46.0, 46.0)}, origin)
      self.assertEqual([round(f.slot_s * 1e6) for f in frames], [index * 50_000 for index in range(10)])

  def test_exactly_the_clients_deadline_is_a_lost_link_from_any_origin(self):
    for origin in self.ORIGINS:
      frames = self.run_at(origin, lambda index: 10.0 if index else 200.0, n=10)
      first = timing.handovers(frames, THRESHOLDS)
      # a reply that takes exactly 0.2 s is not over the deadline; one microsecond more is
      self.assertEqual([(e['index'], e['rule']) for e in first][:1], [], origin)
      over = timing.handovers(self.run_at(origin, lambda index: 10.0 if index else 200.001, n=10), THRESHOLDS)
      self.assertEqual([(e['index'], e['rule']) for e in over][:1], [(0, 'lost')], origin)

  def test_the_190_ms_first_reply_is_the_same_from_any_origin(self):
    for origin in self.ORIGINS:
      frames = self.run_at(origin, lambda index: 190.0 if index == 0 else 10.0, n=30)
      self.assertEqual([f.status for f in frames[:5]], [timing.LATE, timing.SKIPPED, timing.SKIPPED, timing.LATE, timing.OK], origin)


class TestActionTimesOffThePlanAreRefusedWhereverTheyAreRead(Case):
  def test_the_plan_is_not_read_past_its_end_or_before_its_start(self):
    velocity, acceleration = np.tile(np.linspace(10, 20, 33), (2, 1)), np.ones((2, 33))
    for t in (0.075, 0.675, 10.0):
      self.assertTrue(np.isfinite(compare.plan_acceleration(velocity, acceleration, np.array([t, t]))).all())
      self.assertTrue(np.isfinite(segment.accel_from_plan(velocity[0], acceleration[0], t)))
    for t in (0.0, -1.0, 10.001, 12.0, float('nan'), float('inf'), 1e-50):
      if t != 1e-50:   # above zero as a float64: it is the float32 a pack stores that is zero
        with self.assertRaisesRegex(ValueError, "action times are not all finite, positive and within the plan's 10 s"):
          compare.plan_acceleration(velocity, acceleration, np.array([0.675, t]))
      with self.assertRaisesRegex(ValueError, 'is not a time on the plan'):
        segment.accel_from_plan(velocity[0], acceleration[0], t)
      self.assertTrue(segment.off_the_plan(t), t)
    self.assertFalse(segment.off_the_plan(None) or segment.off_the_plan(10.0) or segment.off_the_plan(0.075))


class TestASavedServerRecordNamesThePinnedClient(Case):
  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def problems(self, **changes: Any) -> str:
    backend = {k: v for k, v in {**SERVER_INFO, **changes}.items() if v is not None}
    return ' '.join(compare.provenance(self.helper.run_data(self.helper.outputs, backend=backend, verification=compare.REPORTED_BY_SERVER)))

  def test_the_table(self):
    handshake = HANDSHAKE
    for changes, said in (({}, None), ({'client_version': '9.9.9'}, "the record's client is JetLink '9.9.9'"),
                          ({'protocol': 99}, 'speaking protocol 99'), ({'client_version': None}, "the record's client is JetLink None"),
                          ({'protocol': None}, 'speaking protocol None'),
                          ({'handshake': {**handshake, 'pinned_version': '9.9.9'}}, "the record's handshake was held to JetLink '9.9.9'"),
                          ({'handshake': {**handshake, 'pinned_protocol': 2}}, 'protocol 2: not the pin'),
                          ({'handshake': {k: v for k, v in handshake.items() if not k.startswith('pinned')}}, 'held to JetLink None')):
      found = self.problems(**changes)
      if said is None:
        self.assertEqual(found, '')
      else:
        self.assert_in(said, found)

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_what_a_live_link_records_still_passes(self):
    from tools.rivpilot.jetlink_bench.loopback import LoopbackServer
    with LoopbackServer(JETLINK_DIR) as server:
      backend = backends.LinkBackend('127.0.0.1', server.port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, JETLINK_DIR, stand_in=True)
      try:
        self.assertEqual(compare._server_problems(backend.info, pins.load()['jetlink']), [])
        self.assertEqual(backend.info['layout'], 'stateful')
      finally:
        backend.close()
