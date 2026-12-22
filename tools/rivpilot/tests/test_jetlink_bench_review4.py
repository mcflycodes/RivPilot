"""Regressions from the tenth review of the offline JetLink bench: a slot the bench's own scheduler lost after the
model's first reply is a held frame, a slice this tool reads lies over neither the zeroed hidden range nor another
slice, the cadence a run was asked to keep is reported apart from the pinned 20 Hz policy, a hello is read before a
model is asked for, the stand-in's record is laid out as the stand-in, and a lead slice that is no span is one
problem. Each is one rule with a table of cases, and an invariant held against a second way to the same answer.
The helpers are test_jetlink_bench's."""
import contextlib
import dataclasses
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SYNTHETIC_NBYTES, SYNTHETIC_SHA256, BackendError, SyntheticBackend
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, PINNED_JETLINK, SERVER_INFO, STAND_IN_INFO, THRESHOLDS, Case, FakeClock, whole_run_inputs

OK, LATE, SKIPPED, MISSING = timing.OK, timing.LATE, timing.SKIPPED, timing.MISSING
PINNED = unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')


def bench(latency, overrun: dict[int, float], *argv: str) -> tuple[Any, str, list[timing.Frame]]:
  """The real command line, the synthetic backend's latencies scripted (by the order frames are sent in), its loop on
  a clock that only moves when something sleeps, and whose `overrun[k]` seconds are added to the loop's k-th sleep."""
  clock, sleeps, real_backend, real_run = FakeClock(), [0], cli.SyntheticBackend, runner.run
  said, kept = io.StringIO(), {}

  def sleep(seconds: float) -> None:
    sleeps[0] += 1
    clock.now += max(seconds, 0.0) + overrun.get(sleeps[0], 0.0)

  def run(*args, **kwargs):
    kept['frames'], outputs = real_run(*args, clock=clock, sleep=sleep, **kwargs)
    return kept['frames'], outputs
  with mock.patch.object(cli, 'SyntheticBackend', lambda latency_ms: real_backend(latency, sleep=clock.sleep)), mock.patch.object(runner, 'run', run), \
       contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
    try:
      code: Any = cli.main(['bench', '--backend', 'synthetic', *argv])
    except SystemExit as e:
      code = e.code
  return code, said.getvalue(), kept.get('frames', [])


def first_handover(frames: list[timing.Frame], thresholds: timing.Thresholds = THRESHOLDS) -> tuple[int, str, int] | None:
  events = timing.handovers(frames, thresholds)
  return (events[0]['index'], events[0]['rule'], events[0]['frame_of_model']) if events else None


class TestASlotLostAfterTheFirstReplyIsAHeldFrame(Case):
  """A first reply in 10 ms and then a scheduler gap of four slots was scored as a wait for the first reply: the
  skipped slots were dropped, no frame was held, and --require-hold passed. The reply was back long before those
  slots; a comma had an output to publish again in each of them, and its fourth frame, held, hands back."""
  HOLD = ('--rate', '20', '--n', '60', '--warmup', '5', '--require-hold')

  @staticmethod
  def first(ms: float):
    return lambda index: ms if index == 0 else 10.0

  # (the first reply's ms, which sleeps overrun and by how many seconds, the first handover as (slot, rule, frame of the model))
  CASES: tuple[tuple[float, dict[int, float], tuple[int, str, int] | None], ...] = (
    (10.0, {}, None),
    (10.0, {1: 0.200}, (3, 'proving', 4)),          # the case as it was put: slots 1 to 4 lost, frames 2 to 5 held
    (10.0, {1: 0.150}, (3, 'proving', 4)),          # woken as slot 4 begins: slots 1 to 3 lost, the third of them frame 4
    (10.0, {1: 0.137}, (3, 'proving', 4)),          # woken inside slot 3, which is sent and answered 47 ms into it: late, frame 4
    (10.0, {1: 0.136}, None),                       # 46 ms into it: in time. Slots 1 and 2 were frames 2 and 3, settling
    (10.0, {1: 0.110}, None),
    (10.0, {1: 0.100}, None),
    (10.0, {2: 0.200}, (3, 'proving', 4)),          # the same gap after the second frame, which was never in doubt
    (47.0, {1: 0.200}, (3, 'proving', 4)),          # a first reply that was late and back inside its own slot covers no later one
    (190.0, {}, None),                              # the wait itself: slots 1 and 2 pass inside it, slot 3 is frame 2, late and settling
    (190.0, {1: 0.100}, (5, 'proving', 4)),         # and a gap after that wait: slot 3 frame 2, slots 4 and 5 lost, frames 3 and 4
    (120.0, {}, None),                              # slot 1 passes in the wait, slot 2 is frame 2
    (120.0, {1: 0.200}, (4, 'proving', 4)),         # then slots 3 to 6 lost: frames 3 and 4
    (10.0, {25: 0.200}, None),                      # past the proving frames four in a row are tolerated
    (10.0, {25: 0.250}, (29, 'in_a_row', 30)),      # and five are not
  )

  def test_through_the_loop_and_the_command_line(self):
    for first_ms, overrun, expected in self.CASES:
      code, said, frames = bench(self.first(first_ms), overrun, *self.HOLD)
      self.assertEqual(first_handover(frames), expected, (first_ms, overrun, [f.status for f in frames[:8]]))
      self.assertEqual(code, 1 if expected else 0, (first_ms, overrun, said))
      if expected:
        self.assert_in(f"the first at frame {expected[2]} of the model (slot {expected[0]}), by the rule '{expected[1]}'", said)

  def test_the_case_as_it_was_put_is_what_the_loop_records(self):
    _, _, frames = bench(self.first(10.0), {1: 0.200}, *self.HOLD)
    self.assertEqual([f.status for f in frames[:7]], [OK, SKIPPED, SKIPPED, SKIPPED, SKIPPED, OK, OK])
    self.assertEqual(frames[1].note, 'the sleep to this slot ran past the whole of it')
    _, _, waited = bench(self.first(190.0), {}, *self.HOLD)
    self.assertEqual([f.status for f in waited[:5]], [LATE, SKIPPED, SKIPPED, LATE, OK])

  def test_a_gap_of_any_length_anywhere_is_scored_as_that_many_held_frames(self):
    """`sent` frames answered in time, then `lost` whole slots: the lost slots are frames sent + 1 onward, all held."""
    for sent in (1, 2, 3, 4, 10, 19, 20, 21, 30):
      for lost in range(1, 8):
        _, _, frames = bench(lambda index: 10.0, {sent: lost * 0.050}, '--rate', '20', '--n', '60', '--warmup', '5')
        self.assertEqual([f.index for f in frames if f.status == SKIPPED], list(range(sent, sent + lost)), (sent, lost))
        held = range(sent + 1, sent + lost + 1)                     # the frames of the model the lost slots are
        proving = [n for n in held if 4 <= n <= 20]
        if proving:
          expected: tuple[int, str, int] | None = (proving[0] - 1, 'proving', proving[0])
        elif len([n for n in held if n >= 21]) >= 5 and len(held) >= 5:
          expected = (sent + 4, 'in_a_row', sent + 5)
        else:
          expected = None
        if sent == 19 and lost >= 2 and not proving:
          self.fail('frame 20 is a proving frame')
        self.assertEqual(first_handover(frames), expected, (sent, lost))

  def test_the_scoring_does_not_depend_on_where_the_clock_starts(self):
    for first_ms, overrun, expected in self.CASES:
      for origin in (0.0, 100.0, 12345.678, 3.7e7):
        clock, sleeps = FakeClock(), [0]
        clock.now = origin

        def sleep(seconds: float, clock=clock, sleeps=sleeps, overrun=overrun) -> None:
          sleeps[0] += 1
          clock.now += max(seconds, 0.0) + overrun.get(sleeps[0], 0.0)
        frames, _ = runner.run(SyntheticBackend(self.first(first_ms), sleep=clock.sleep), runner.SyntheticSource(SYNTHETIC_LAYOUT, 60), THRESHOLDS,
                               hold_s=THRESHOLDS.lost_s, clock=clock, sleep=sleep)
        self.assertEqual(first_handover(frames), expected, (first_ms, overrun, origin))

  def test_the_end_of_the_wait_is_the_instant_the_reply_is_back(self):
    """A slot is dropped when the first reply came back at or after its end, and is a frame when it came a microsecond before."""
    def frames(reply_ms: float) -> list[timing.Frame]:
      first = timing.Frame(0, 1000, LATE, 0.0, 0.0, reply_ms, slot_latency_ms=reply_ms)
      skipped = [timing.Frame(i, 1000 + i, SKIPPED, i * 0.05) for i in (1, 2, 3)]
      return [first, *skipped] + [timing.Frame(i, 1000 + i, OK, i * 0.05, i * 0.05, 10.0, slot_latency_ms=10.0) for i in range(4, 30)]
    self.assertIsNone(first_handover(frames(200.0)))
    # (when the first reply was back, how many of slots 1 to 3 ended after that and are frames)
    for reply_ms, counted in ((200.0, 0), (199.999, 1), (150.0, 1), (149.999, 2), (100.0, 2), (99.999, 3), (47.0, 3)):
      run = frames(reply_ms)
      run[4] = dataclasses.replace(run[4], status=timing.NOT_FINITE)   # slot 4 hands back, and says which frame of the model it was
      first = timing.handovers(run, THRESHOLDS)[0]
      # three held frames after the first are frames 2 to 4, and the fourth hands back by itself, at slot 3
      self.assertEqual((first['index'], first['rule'], first['frame_of_model']), (4, 'bad_output', 2 + counted) if counted < 3 else (3, 'proving', 4), reply_ms)

  def test_records_with_no_times_are_scored_by_what_their_statuses_say(self):
    def built(statuses: list[str]) -> list[timing.Frame]:
      return [timing.Frame(i, 1000 + i, status, i * 0.05) for i, status in enumerate(statuses)]
    rest = [OK] * 30
    self.assertEqual(first_handover(built([OK] + [SKIPPED] * 4 + rest)), (3, 'proving', 4))   # in time: back before its own slot ended
    self.assertEqual(first_handover(built([OK] + [SKIPPED] * 3 + rest)), (3, 'proving', 4))
    self.assertIsNone(first_handover(built([OK] + [SKIPPED] * 2 + rest)))
    self.assertIsNone(first_handover(built([LATE] + [SKIPPED] * 2 + rest)))                    # late: taken to cover the slots after it
    self.assertIsNone(first_handover(built([SKIPPED] * 6 + rest)))                             # nothing sent yet, nothing to publish
    self.assertEqual(first_handover(built([LATE, SKIPPED, SKIPPED, OK] + [SKIPPED] * 3 + rest)), (5, 'proving', 4))


class TestNoSliceIsReadWhereNothingIs(Case):
  """Every backend returns the hidden range as zeros. An action slice laid inside it was read as a request of zero and
  compared as a field in agreement; so was a plan or a lead laid over it, and an action laid inside the plan was the
  plan's own numbers read twice."""
  HIDDEN = (993, 1000)
  PLAN, STATE = {'plan': (0, 990)}, {'hidden_state': (993, 1000)}

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(4).normal(size=(30, 1000)).astype(np.float32)
    self.outputs[:, 993:] = 0

  @staticmethod
  def over_hidden(name: str, span: tuple[int, int]) -> str:
    return f"output slice {name!r} {span} lies over the hidden range (993, 1000), which is zero in every output: nothing can be read there"

  @staticmethod
  def over_each_other(a: str, a_span: tuple[int, int], b: str, b_span: tuple[int, int]) -> str:
    return f"output slices {a!r} {a_span} and {b!r} {b_span} overlap: the same values would be read as two things"

  def cases(self) -> list[tuple[dict[str, tuple[int, int]], list[str]]]:
    plan, state, hidden, both = self.PLAN, self.STATE, self.over_hidden, self.over_each_other
    return [
      ({**plan, 'lead_prob': (990, 993), **state}, []),
      ({**plan, 'action': (990, 992), **state}, []),
      ({**plan, 'action': (991, 993), **state}, []),                                             # up to the hidden range and not into it
      ({**plan, 'action': (990, 992), 'other': (992, 993), **state}, []),
      ({**plan, 'hidden_state': (992, 1000)}, []),                                               # the state is never read: where it lies is its own affair
      ({**plan, 'pad': (990, 1000)}, []),
      ({**plan, 'other': (990, 993), 'more': (991, 993)}, []),                                   # names this tool reads nothing from, outside the hidden range
      ({**plan, 'action': (993, 997), **state}, [hidden('action', (993, 997))]),                 # the case as it was put
      ({**plan, 'action': (992, 994), **state}, [hidden('action', (992, 994))]),
      ({**plan, 'action': (998, 1000)}, [hidden('action', (998, 1000))]),                        # with no slice naming the state at all
      ({'plan': (505, 1000), **state}, [hidden('plan', (505, 1000))]),
      ({**plan, 'lead_prob': (992, 995), **state}, [hidden('lead_prob', (992, 995))]),
      ({**plan, 'other': (992, 994), **state}, [hidden('other', (992, 994))]),                   # any slice that would be compared there
      ({**plan, 'action': (3, 5), **state}, [both('plan', (0, 990), 'action', (3, 5))]),
      ({**plan, 'action': (989, 991), **state}, [both('plan', (0, 990), 'action', (989, 991))]),
      ({**plan, 'lead_prob': (988, 991), **state}, [both('plan', (0, 990), 'lead_prob', (988, 991))]),
      ({'plan': (0, 495), 'action': (987, 989), 'lead_prob': (988, 991), **state}, [both('action', (987, 989), 'lead_prob', (988, 991))]),
      ({**plan, 'action': (990, 992), 'other': (991, 993), **state}, [both('action', (990, 992), 'other', (991, 993))]),
      ({**plan, 'action': (990, 992), 'pad': (991, 993), **state}, [both('action', (990, 992), 'pad', (991, 993))]),
      ({'plan': (3, 993), 'action': (991, 995), **state}, [hidden('action', (991, 995)), both('plan', (3, 993), 'action', (991, 995))]),
    ]

  def test_every_check_of_a_record_says_the_same(self):
    for slices, said in self.cases():
      run = self.helper.run_data(self.outputs, slices=slices)
      self.assertEqual(compare.provenance(run), [f"the run: {problem}" for problem in said], slices)
      self.assertEqual(compare.coverage(run), [f"the run: {problem}" for problem in said], slices)
      self.assertEqual(compare.model_account_problems({**run, 'output_slices': slices}), said, slices)
      parity = compare.parity(run, self.helper.run_data(self.outputs, slices=dict(slices)))
      self.assertEqual((parity['passed'], parity['problems']), (not said, [f"{side}: {problem}" for side in 'ab' for problem in said]), slices)
      if said:
        self.assertEqual((parity['frames_compared'], parity['claim']), (0, 'none: the runs were not compared'))

  def test_the_comparison_with_the_log_and_the_writing_of_outputs(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory) / 'pack', self.outputs)
      run = self.helper.run_data(self.outputs, inputs=whole_run_inputs(pack, 30))
      for number, (slices, said) in enumerate(self.cases()):
        result = compare.versus_logged({**run, 'slices': slices}, pack, warmup=5)
        self.assertEqual((result['valid'], result['problems']), (not said, [f"the run: {problem}" for problem in said]), slices)
        self.assertEqual('requested_acceleration' in result, not said, slices)   # nothing is read from a layout that is refused
        layout = backends.Layout(name='unit', warped_shape=SYNTHETIC_LAYOUT.warped_shape, packed_nelem=12, output_nelem=1000, hidden_range=self.HIDDEN,
                                 output_slices=slices)
        path = Path(directory) / f"outputs{number}.npz"
        arguments = (path, self.outputs, list(run['frame_id']), list(run['status']), layout, run['backend'], run['inputs'], run['model'], base.RUNNER, 30,
                     'throughput', run['verdict'], run['verification'])
        if said:
          with self.assertRaisesRegex(ValueError, 'outputs are not written without their full provenance'):
            compare.save_outputs(*arguments)
          self.assertFalse(path.exists())
        else:
          compare.save_outputs(*arguments)
          self.assertEqual(compare.provenance(compare.load_outputs(path)), [])

  def test_a_layout_is_accepted_exactly_when_no_value_is_read_twice_or_from_zeros(self):
    """Any layout, against a count of who reads each output value."""
    rng = np.random.default_rng(12)
    names = ('plan', 'action', 'lead_prob', 'hidden_state', 'pad', 'other')
    accepted = 0
    for trial in range(400):
      hidden = (int(rng.integers(40, 60)), 64)
      slices = {}
      for name in names:
        if rng.random() < 0.7:
          start = int(rng.integers(0, 62))
          slices[name] = (start, int(rng.integers(start + 2, 65)))   # two wide at least: an action is read whole
      slices.pop('plan', None)   # a plan is 495 wide, more than this output: the rule is the same without one
      readers = np.zeros(64, int)             # how many slices that are read or compared cover each value
      consumed = np.zeros(64, int)            # how many of those are read by name
      everything = np.zeros(64, int)
      for name, (start, stop) in slices.items():
        everything[start:stop] += 1
        if name not in ('hidden_state', 'pad'):
          readers[start:stop] += 1
        if name in ('plan', 'action', 'lead_prob'):
          consumed[start:stop] += 1
      fine = not readers[hidden[0]:hidden[1]].any() and not ((consumed > 0) & (everything > 1)).any()
      run = {'output_nelem': 64, 'hidden_range': hidden, 'slices': slices}
      problems = [p for p in compare._layout_problems(run) if 'lies over' in p or 'overlap' in p]
      self.assertEqual(not problems, fine, (trial, hidden, slices, problems))
      accepted += fine
    self.assertTrue(10 < accepted < 390, accepted)   # the trial has both kinds in it

  def test_the_layouts_this_tool_makes_are_accepted(self):
    synthetic = {'output_nelem': SYNTHETIC_LAYOUT.output_nelem, 'hidden_range': SYNTHETIC_LAYOUT.hidden_range, 'slices': dict(SYNTHETIC_LAYOUT.output_slices)}
    self.assertEqual(compare._layout_problems(synthetic), [])
    self.assertEqual(compare._layout_problems({'output_nelem': 1000, 'hidden_range': self.HIDDEN, 'slices': dict(self.helper.SLICES)}), [])


class TestTheCadenceAskedForIsReportedApartFromThePinnedPolicy(Case):
  """At 100 Hz a reply 15 ms from its slot is `ok` by the pinned policy's 46 ms and has missed its own 10 ms slot: the
  run said nothing of that. The policy's numbers stay what they were; the cadence asked for has an account of its own."""

  def run_at(self, rate: float, latency, n: int = 60, faults=None) -> tuple[list[timing.Frame], timing.Thresholds]:
    clock, thresholds = FakeClock(), dataclasses.replace(THRESHOLDS, rate_hz=rate)
    frames, _ = runner.run(SyntheticBackend(latency, faults, sleep=clock.sleep), runner.SyntheticSource(SYNTHETIC_LAYOUT, n), thresholds,
                           hold_s=thresholds.lost_s, clock=clock, sleep=clock.sleep)
    return frames, thresholds

  # (rate, every reply's ms, replies after their own slot, slots not sent, the policy's missed deadlines)
  CASES: tuple[tuple[float, float, int, int, int], ...] = (
    (100.0, 9.0, 0, 0, 0),
    (100.0, 10.0, 0, 0, 0),          # back as the next slot begins: that slot is sent on time
    (100.0, 10.001, 60, 0, 0),       # a microsecond after: every reply ok by the policy, every slot missed
    (100.0, 15.0, 40, 20, 20),       # the case as it was put: two frames in every three slots, each back after its slot
    (100.0, 46.0, 14, 46, 57),       # ok by the policy only where the frame went out as its slot began
    (20.0, 46.0, 0, 0, 0),
    (20.0, 46.001, 0, 0, 60),        # late by the policy, and inside its own slot
    (20.0, 50.0, 0, 0, 60),
    (20.0, 50.001, 60, 0, 60),
    (50.0, 20.0, 0, 0, 0),
    (50.0, 20.001, 60, 0, 0),
    (5.0, 150.0, 0, 0, 60),          # a slow cadence kept, by replies the policy calls late
  )

  def test_the_boundary_of_a_slot_at_any_rate(self):
    for rate, ms, after, skipped, policy in self.CASES:
      frames, thresholds = self.run_at(rate, lambda index, ms=ms: ms)
      summary = timing.summarize(frames, thresholds, warmup=0)
      kept = summary['cadence']
      self.assertEqual((kept['replies_after_their_slot'], kept['slots_not_sent'], kept['frames_without_a_valid_reply']), (after, skipped, 0), (rate, ms))
      self.assertEqual((kept['frames'], kept['missed'], kept['kept']), (60, after + skipped, 60 - after - skipped), (rate, ms))
      self.assertEqual((kept['rate_hz'], kept['slot_ms'], kept['is_the_pinned_policy']), (rate, 1e3 / rate, False))
      self.assertEqual(summary['missed_deadlines'], policy, (rate, ms))                  # the policy's count is what it was
      self.assertEqual(summary['comma_cadence'], rate == 20.0)
      self.assertEqual(runner.verdict(frames, 60, thresholds)['cadence_kept'], after + skipped == 0, (rate, ms))

  def test_the_account_adds_up_and_is_a_second_count_of_the_same_frames(self):
    rng = np.random.default_rng(5)
    for _trial in range(40):
      rate = float(rng.choice([10.0, 20.0, 40.0, 100.0]))
      latencies = rng.choice([2.0, 9.0, 12.0, 30.0, 60.0, 120.0], size=80)
      faults = {int(i): str(rng.choice(['missing', 'nan', 'stale'])) for i in rng.choice(40, size=3, replace=False)}
      frames, thresholds = self.run_at(rate, lambda index, latencies=latencies: float(latencies[index]), n=40, faults=faults)
      kept = timing.cadence(frames, thresholds)
      assert kept is not None
      self.assertEqual(kept['kept'] + kept['missed'], len(frames))
      self.assertEqual(kept['missed'], kept['replies_after_their_slot'] + kept['slots_not_sent'] + kept['frames_without_a_valid_reply'])
      period_us = round(1e6 / rate)
      in_slot = [f for f in frames if f.status in (OK, LATE) and round((f.sent_s or 0.0) * 1e6 + (f.latency_ms or 0.0) * 1e3) <= (f.index + 1) * period_us]
      self.assertEqual(kept['kept'], len(in_slot), (rate, faults))
      self.assertEqual(kept['slots_not_sent'], sum(f.status == SKIPPED for f in frames))

  def test_an_unpaced_run_keeps_no_cadence(self):
    frames, thresholds = self.run_at(0.0, lambda index: 5.0, n=20)
    self.assertIsNone(timing.summarize(frames, thresholds, warmup=0)['cadence'])
    self.assertIsNone(runner.verdict(frames, 20, thresholds)['cadence_kept'])

  def test_missing_a_cadence_is_reported_and_is_not_what_rejects_a_run(self):
    with tempfile.TemporaryDirectory() as directory:
      out = Path(directory) / 'report.json'
      code, said, _ = bench(lambda index: 15.0, {}, '--rate', '100', '--n', '60', '--warmup', '5', '--out', str(out))
      report = json.loads(out.read_text())
    self.assertEqual(code, 0, said)
    self.assert_in('the 100 Hz cadence asked for (10 ms slots): 60 of 60 frames missed', said)
    self.assert_in('(40 answered after their slot, 20 slots not sent, 0 without a valid reply)', said)
    self.assert_in("the pinned policy (a comma's at 20 Hz): 20 of 60 frames not answered within 46 ms of the slot", said)
    self.assertEqual((report['summary']['cadence']['missed'], report['summary']['missed_deadlines']), (60, 20))
    self.assertEqual((report['verdict']['passed'], report['verdict']['cadence_kept']), (True, False))
    self.assert_in('pinned policy', report['summary']['measures'])
    # at the comma's cadence the two are still told apart, and --require-hold is the pinned rules' alone
    code, said, _ = bench(lambda index: 48.0 if index == 30 else 10.0, {}, '--rate', '20', '--n', '60', '--warmup', '5', '--require-hold')
    self.assertEqual(code, 0, said)
    self.assert_in('the 20 Hz cadence asked for (50 ms slots): 0 of 60 frames missed', said)
    self.assert_in("the pinned policy (a comma's at 20 Hz): 1 of 60 frames not answered within 46 ms of the slot", said)


class TestAHelloIsReadBeforeAModelIsAskedFor(Case):
  """The model was asked for, which uploads the file to a server that does not have it, before the hello was read: a
  server that did not say what it was, or said it was another kind than the one asked for, was refused only afterward."""

  # (hello, stand-in asked for, what is said: None where the hello is enough to go on)
  CASES: tuple[tuple[Any, bool, str | None], ...] = (
    ({'backend': 'coreml'}, False, None),
    ({'backend': 'coreml', 'version': PINNED_JETLINK['version'], 'protocol': PINNED_JETLINK['protocol']}, False, None),
    ({'backend': backends.STAND_IN_BACKEND}, True, None),
    ('coreml', False, 'the hello reply is not an object'),
    ({}, False, 'the hello names its backend as None: a server says what it runs on'),
    ({'backend': ''}, False, "the hello names its backend as '': a server says what it runs on"),
    ({'backend': 'synthetic'}, False, "the hello names its backend 'synthetic', the name of this tool's stand-in"),
    ({'backend': 'synthetic'}, True, "the hello names its backend 'synthetic', the name of this tool's stand-in"),
    ({'backend': backends.STAND_IN_BACKEND}, False, "the server is this tool's synthetic stand-in and was asked as if it were a real one"),
    ({'backend': 'coreml'}, True, 'the stand-in was asked for, and the server does not say it is the stand-in'),
    ({'backend': 'coreml', 'version': '9.9.9'}, False, "the server says it is JetLink '9.9.9', the pin is"),
    ({'backend': 'coreml', 'protocol': 99}, False, 'the server says it speaks link protocol 99, the pin is'),
  )

  def test_what_the_hello_alone_shows(self):
    for hello, stand_in, said in self.CASES:
      problem = backends.LinkBackend.hello_problem(hello, stand_in, PINNED_JETLINK)
      if said is None:
        self.assertIsNone(problem, hello)
      else:
        self.assert_in(said, str(problem), hello)

  def test_the_whole_declaration_still_holds_the_hello_to_the_same(self):
    spec = mock.Mock(sha256='a' * 64, nbytes=1000, checkpoint='unit')
    for hello, stand_in, said in self.CASES:
      if said is not None and not stand_in and 'asked as if' not in said:
        self.assert_in(said, str(backends.LinkBackend.declaration_problem(hello, spec, 'a' * 64, 1000, stand_in, PINNED_JETLINK)), hello)

  @PINNED
  def test_nothing_is_asked_of_a_server_whose_hello_is_refused(self):
    from tools.rivpilot.jetlink_bench import loopback
    client = backends.import_jetlink(JETLINK_DIR, 'jetlink.client').JetlinkClient
    real = client.ensure_engine
    # (what the stand-in's hello is made to name as its backend, stand-in asked for, the refusal: None where it goes on)
    for named, stand_in, said in ((None, False, 'the hello names its backend as None'), ('synthetic', False, "the hello names its backend 'synthetic'"),
                                  ('coreml', True, 'the stand-in was asked for, and the server does not say it is the stand-in'),
                                  (loopback.STAND_IN_BACKEND, False, "the server is this tool's synthetic stand-in and was asked as if it were a real one"),
                                  (loopback.STAND_IN_BACKEND, True, None)):
      asked: list[tuple] = []

      def ensure(self, *args, asked=asked, **kwargs):
        asked.append(args[:2])
        return real(self, *args, **kwargs)
      with mock.patch.object(loopback, 'STAND_IN_BACKEND', named), mock.patch.object(client, 'ensure_engine', ensure), \
           loopback.LoopbackServer(JETLINK_DIR) as server:
        sha256, nbytes = (SYNTHETIC_SHA256, SYNTHETIC_NBYTES) if stand_in else ('a' * 64, 1000)
        if said is None:
          backends.LinkBackend('127.0.0.1', server.port, sha256, nbytes, JETLINK_DIR, stand_in=stand_in).close()
          self.assertEqual(asked, [(sha256, nbytes)])
        else:
          with self.assertRaisesRegex(BackendError, said):
            backends.LinkBackend('127.0.0.1', server.port, sha256, nbytes, JETLINK_DIR, stand_in=stand_in)
          self.assertEqual(asked, [], named)

  @PINNED
  def test_the_command_line_refuses_it_before_anything_is_written(self):
    from tools.rivpilot.jetlink_bench import loopback
    assert JETLINK_DIR is not None
    with tempfile.TemporaryDirectory() as directory, loopback.LoopbackServer(JETLINK_DIR) as server:
      said = io.StringIO()
      with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
        code = cli.main(['bench', '--backend', 'link', '--jetlink-dir', JETLINK_DIR, '--port', str(server.port), '--rate', '0', '--n', '20', '--allow-unpinned',
                         '--sha256', 'a' * 64, '--nbytes', '1000', '--out', str(Path(directory) / 'report.json')])
      self.assertEqual((code, list(Path(directory).iterdir())), (2, []), said.getvalue())
    self.assert_in("cannot start: the server is this tool's synthetic stand-in and was asked as if it were a real one", said.getvalue())


class TestTheStandInIsLaidOutAsTheStandIn(Case):
  """A record under the stand-in's name, hash and flags passed with any width, slices and hidden range, and with a
  server's account marked verified; a server calling itself the stand-in could lay its outputs out as it liked."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(6).normal(size=(30, 64)).astype(np.float32)
    self.wide = np.random.default_rng(6).normal(size=(30, 1000)).astype(np.float32)

  def stand_in(self, backend: dict | None = None, **changes: Any) -> dict:
    run = self.helper.run_data(self.outputs, name='synthetic', model={'synthetic': SYNTHETIC_SHA256}, verification=compare.STAND_IN,
                               backend=dict(STAND_IN_INFO) if backend is None else backend, output_nelem=64, hidden_range=SYNTHETIC_LAYOUT.hidden_range,
                               slices=dict(SYNTHETIC_LAYOUT.output_slices))
    run.update(changes)
    return run

  def served(self, **changes: Any) -> dict:
    backend = {**SERVER_INFO, 'backend': 'loopback', 'checkpoint': 'synthetic', 'stand_in': True, 'sha256': SYNTHETIC_SHA256,
               'requested_sha256': SYNTHETIC_SHA256, 'nbytes': SYNTHETIC_NBYTES, **changes}
    return {name: value for name, value in backend.items() if value is not ...}

  OTHERWISE = "the stand-in's outputs are 64 wide, with slices"

  def test_a_saved_record_of_the_stand_in_has_the_stand_ins_layout(self):
    for backend in (None, self.served()):
      self.assertEqual(compare.provenance(self.stand_in(backend)), [])
      self.assertTrue(compare.parity(self.stand_in(backend), self.stand_in(backend))['passed'])
      for changes in ({'outputs': self.wide, 'output_nelem': 1000, 'hidden_range': (993, 1000), 'slices': dict(self.helper.SLICES)},
                      {'outputs': self.wide, 'output_nelem': 1000},
                      {'slices': {'state': (0, 48), 'hidden_state': (48, 64)}},
                      {'slices': {**SYNTHETIC_LAYOUT.output_slices, 'more': (0, 4)}},
                      {'slices': {name: span for name, span in SYNTHETIC_LAYOUT.output_slices.items() if name != 'input'}},
                      {'hidden_range': (40, 64)}, {'hidden_range': None}, {'slices': None}):
        run = self.stand_in(backend, **changes)
        self.assert_in(self.OTHERWISE, ' '.join(compare.provenance(run)), changes)
        result = compare.parity(run, dict(run))
        self.assertEqual((result['passed'], result['frames_compared']), (False, 0), changes)

  def test_a_real_models_record_is_not_held_to_the_stand_ins_layout(self):
    self.assertEqual(compare.provenance(self.helper.run_data(self.wide)), [])

  def test_no_servers_account_of_itself_is_recorded_as_verified(self):
    unverified = "the record does not say that the server's account of itself is unverified (server_verified false)"
    for flag, said in ((False, None), (True, unverified), (..., unverified), (None, unverified), (0, unverified), ('false', unverified)):
      as_stand_in = compare.provenance(self.stand_in(self.served(server_verified=flag)))
      real = {name: value for name, value in {**SERVER_INFO, 'server_verified': flag}.items() if value is not ...}
      as_real = compare.provenance(self.helper.run_data(self.wide, backend=real, verification=compare.REPORTED_BY_SERVER))
      # a real server's record was held to this already, in its own words; the stand-in's over a link was not
      for problems, words in ((as_stand_in, said), (as_real, said and 'a hash reported by a server, on a backend that is not a server marked as unverified')):
        if words is None:
          self.assertEqual(problems, [], flag)
        else:
          self.assert_in(words, ' '.join(problems), flag)

  @PINNED
  def test_a_server_that_calls_itself_the_stand_in_and_lays_its_outputs_out_otherwise_is_refused(self):
    from tools.rivpilot.jetlink_bench import loopback
    assert JETLINK_DIR is not None
    # what a spec carries of a layout: the width of an output and its slices
    for change in ({'output_nelem': 80}, {'output_slices': {'state': (0, 48), 'hidden_state': (48, 64)}},
                   {'output_slices': {**SYNTHETIC_LAYOUT.output_slices, 'more': (0, 4)}}):
      with mock.patch.object(loopback, 'SYNTHETIC_LAYOUT', dataclasses.replace(SYNTHETIC_LAYOUT, **change)), loopback.LoopbackServer(JETLINK_DIR) as server, \
           self.assertRaisesRegex(BackendError, "the stand-in's frames and outputs are laid out as"):
        backends.LinkBackend('127.0.0.1', server.port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, JETLINK_DIR, None, 'synthetic', stand_in=True)
    with loopback.LoopbackServer(JETLINK_DIR) as server:
      link = backends.LinkBackend('127.0.0.1', server.port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, JETLINK_DIR, None, 'synthetic', stand_in=True)
      try:
        self.assertEqual(link.layout, SYNTHETIC_LAYOUT)
      finally:
        link.close()


class TestALeadSliceThatIsNoSpanIsOneProblem(Case):
  """The comparison with the log took the width of the lead slice before asking whether it was a span: a slice that
  was a word, or one number, raised; one reversed or past the output added a second message about a shape of nothing."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(7).normal(size=(30, 1000)).astype(np.float32)

  def test_every_malformed_span_is_refused_once_and_nothing_raises(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory), self.outputs)
      run = self.helper.run_data(self.outputs, inputs=whole_run_inputs(pack, 30))
      fine = compare.versus_logged({**run, 'slices': {'plan': (0, 990), 'lead_prob': (990, 993), 'hidden_state': (993, 1000)}}, pack, warmup=5)
      self.assertEqual((fine['valid'], fine['problems']), (True, []))
      self.assert_in('lead_probability', fine)
      for span in ('three', (990,), (990, 991, 992), (993, 990), (990, 990), (990, 993.0), (990.5, 993), (True, 3), None, (990, 2000), (-3, 0), [990, '993'], 7,
                   {'start': 990}):
        result = compare.versus_logged({**run, 'slices': {'plan': (0, 990), 'lead_prob': span, 'hidden_state': (993, 1000)}}, pack, warmup=5)
        self.assertEqual((result['valid'], result['frames_compared'], len(result['problems'])), (False, 0, 1), (span, result['problems']))
        self.assert_in("the run: output slice 'lead_prob' is", result['problems'][0])
        self.assert_in('not a span inside the 1000 values of an output', result['problems'][0])
        self.assertNotIn('lead_probability', result)

  def test_a_lead_of_another_width_than_the_logs_is_still_said(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory), self.outputs)
      narrow = {'plan': (0, 990), 'lead_prob': (990, 992), 'hidden_state': (993, 1000)}
      run = self.helper.run_data(self.outputs, inputs=whole_run_inputs(pack, 30), slices=narrow)
      result = compare.versus_logged(run, pack, warmup=5)
    self.assertEqual(result['problems'], ["the pack's logged lead_prob is float32 (30, 3), not floats of shape (30, 2)"])


if __name__ == '__main__':
  unittest.main()
