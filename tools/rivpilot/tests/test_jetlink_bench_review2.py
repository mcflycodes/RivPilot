"""Regressions from the fifth review of the offline JetLink bench: counts that use every frame, what was really sent,
a handover window counted in slots, a model's name held to its files, and a few bounded checks beside them (the
width of a reference output before its state is kept, identity as bytes, the optional lead's shape, an action time
as the float32 that is stored). The helpers are test_jetlink_bench's."""
import argparse
import contextlib
import io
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
  return [timing.Frame(i, 1000 + i, timing.LATE if i in indices else timing.OK, i * thresholds.period_s, i * thresholds.period_s,
                       48.0 if i in indices else 20.0, slot_latency_ms=48.0 if i in indices else 20.0) for i in range(n)]


def upstream_rule(held_slots: list[int], rate: int = 20) -> list[int]:
  """JetLink's _note_hold on exact slot times: the frames after which it would say `behind`, with the counters
  starting again after each, as they do when the big model rejoins. Past the proving frames, which a bench has none of."""
  behind, in_a_row, holds, last = [], 0, [], None
  for slot in held_slots:
    in_a_row = in_a_row + 1 if last is not None and slot == last + 1 else 1
    last = slot
    now = Fraction(slot, rate)
    holds.append(now)
    while now - holds[0] > 10:
      holds.pop(0)
    if in_a_row >= 5 or len(holds) > 20:
      behind.append(slot)
      in_a_row, holds, last = 0, [], None
  return behind


class TestHandoverWindowInSlots(Case):
  def test_twenty_one_held_frames_in_ten_seconds_hand_back_wherever_the_run_they_begin(self):
    for first in range(40):
      late = set(range(first, first + 201, 10))   # 21 of them, the first and the last exactly ten seconds apart
      events = timing.handovers(held(late, 280), THRESHOLDS)
      self.assertEqual([(e['index'], e['reason']) for e in events], [(first + 200, 'behind')], first)

  def test_the_window_ends_where_the_pinned_rule_ends_it(self):
    for first in range(40):
      # the 21st held frame one slot later: the first is now more than ten seconds old and no longer counts
      late = set(range(first, first + 191, 10)) | {first + 201}
      self.assertEqual(timing.handovers(held(late, 280), THRESHOLDS), [], first)
      # and one slot sooner: well inside
      sooner = set(range(first, first + 191, 10)) | {first + 199}
      self.assertEqual([e['index'] for e in timing.handovers(held(sooner, 280), THRESHOLDS)], [first + 199], first)

  def test_any_pattern_gives_the_same_handovers_shifted_and_they_are_the_pinned_rules(self):
    rng = np.random.default_rng(5)
    for _ in range(40):
      pattern = sorted(int(i) for i in np.flatnonzero(rng.random(900) < rng.choice([0.05, 0.09, 0.12, 0.3])))
      expected = upstream_rule(pattern)
      for shift in (0, 1, 2, 7, 13):
        events = timing.handovers(held({i + shift for i in pattern}, 900 + shift), THRESHOLDS)
        self.assertEqual([e['index'] - shift for e in events], expected, shift)
        self.assertEqual({e['reason'] for e in events} - {'behind'}, set())

  def test_a_window_that_is_not_a_whole_number_of_slots_has_no_rule(self):
    for thresholds in (timing.Thresholds(late_window_s=10.02), timing.Thresholds(rate_hz=0.0), timing.Thresholds(late_window_s=0.01)):
      with self.assertRaisesRegex(ValueError, 'is not a whole number of slots'):
        timing.handovers(held({1}, 10), thresholds)

  def test_the_pinned_window_is_two_hundred_slots(self):
    pinned = timing.Thresholds.from_pins(pins.load())
    self.assertEqual((pinned.late_window_s * pinned.rate_hz, pinned.late_allowed, pinned.late_in_a_row), (200, 20, 5))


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
