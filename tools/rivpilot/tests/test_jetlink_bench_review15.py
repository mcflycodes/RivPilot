"""Regression from the twenty-first review of the offline JetLink bench. An answer for another frame that a link's
client refuses is still an answer that came back at some time, and that time was not kept: a wrong-frame answer
arriving long after a comma's client would have given the link up left a run that reported it would hold the big
model. The time is kept from the loop to the saved file, and a stale frame is held to the lost-link time as a frame
with no reply is.

Everything here runs on a clock that moves only when something sleeps, against this tool's stand-in model behind a
backend object in the test's own process. No server of any kind is involved."""
import dataclasses
import json
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, BackendError, Reply, SyntheticBackend
from tools.rivpilot.tests.test_jetlink_bench import Case, FakeClock
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main
from tools.rivpilot.tests.test_jetlink_bench_review5 import rewritten

THRESHOLDS = timing.Thresholds.from_pins(pins.load())
AT, N = 29, 30   # the thirtieth frame of the model: past the proving frames, where one held frame hands nothing back
LATENCY, FROM_SLOT = timing.TIME_COLUMNS.index('latency_ms'), timing.TIME_COLUMNS.index('slot_latency_ms')
SENT, WAITED = timing.TIME_COLUMNS.index('sent_s'), timing.TIME_COLUMNS.index('waited_ms')
NAN = float('nan')
UNTIMED = 'got an answer that was not its own and does not have the time it was sent and the time that answer took'
# how long after the send the wrong frame's answer came back, in ms, and whether a comma's client had given the link up by then
DELAYS = (
  (1.0, False),
  (46.0, False),
  (199.0, False),
  (199.999, False),
  (200.0, True),
  (200.001, True),
  (201.0, True),
  (450.0, True),
)


def link(delay_ms: float, raised: bool, clock: FakeClock, at: int = AT) -> backends.Backend:
  """The stand-in model, every frame answered in 1 ms but the one at `at`, whose answer is for the frame before and
  comes back `delay_ms` after the send. `raised`: the client refuses it, as JetLink's does, and the run ends there;
  otherwise it is handed back as a reply and the loop finds it stale."""
  inner = SyntheticBackend(lambda i: delay_ms if i == at else 1.0, {} if raised else {at: 'stale'}, sleep=clock.sleep)

  class Link(backends.Backend):
    layout, info = SYNTHETIC_LAYOUT, inner.info

    def infer(self, frame_id: int, warped: Any, packed: Any, reset: bool, hold_s: float) -> Reply:
      if raised and inner.index == at:
        clock.sleep(delay_ms / 1e3)
        raise BackendError(f"inference response frame {frame_id - 1}, expected {frame_id}", stale_frame_id=frame_id - 1, stage=backends.IN_RECEIVE)
      return inner.infer(frame_id, warped, packed, reset, hold_s)
  return Link()


def delayed(delay_ms: float, raised: bool, at: int = AT, n: int = N) -> list[timing.Frame]:
  """The frames of such a run, paced at the comma's rate on a clock that moves only when something sleeps."""
  clock = FakeClock()
  frames, _outputs = runner.run(link(delay_ms, raised, clock, at), runner.SyntheticSource(SYNTHETIC_LAYOUT, n), THRESHOLDS, n, hold_s=1.0,
                                clock=clock, sleep=clock.sleep)
  return frames


def benched(delay_ms: float, path: Path) -> tuple[Any, str]:
  """The same run through the real command, its outputs file written by the real writer."""
  clock, real_run = FakeClock(), runner.run

  def run(*args: Any, **kwargs: Any) -> Any:
    return real_run(*args, clock=clock, sleep=clock.sleep, **kwargs)
  with mock.patch.object(cli, 'SyntheticBackend', lambda latency_ms: link(delay_ms, True, clock)), mock.patch.object(runner, 'run', run):
    return quiet_main('bench', '--backend', 'synthetic', '--rate', '20', '--n', str(N), '--warmup', '5', '--hold', '1', '--save-outputs', str(path))


def saved(frames: list[timing.Frame]) -> list[timing.Frame]:
  """The frames as a file keeps them and gives them back."""
  index, times = timing.to_arrays(frames)
  return timing.from_arrays(index, np.array([f.frame_id for f in frames]), np.array([f.status for f in frames]), times)


class TestAWrongFramesAnswerIsHeldToTheLostLinkTime(Case):
  def test_the_loop_keeps_when_it_came_back_and_the_deadline_decides(self):
    self.assertEqual(THRESHOLDS.lost_s, 0.2)
    for raised in (True, False):
      for delay, lost in DELAYS:
        frames = delayed(delay, raised)
        frame = frames[AT]
        self.assertEqual((len(frames), frame.status, frame.waited_ms), (N, timing.STALE, None), (raised, delay))
        self.assertEqual((round((frame.latency_ms or 0.0) * 1e3), round((frame.slot_latency_ms or 0.0) * 1e3)), (round(delay * 1e3),) * 2)   # sent at its slot
        self.assertIs(timing.link_lost(frame, THRESHOLDS), lost, (raised, delay))
        account, summary = timing.account(frames, THRESHOLDS), timing.summarize(frames, THRESHOLDS, 5)
        self.assertEqual([(e['index'], e['rule']) for e in account['handovers']], [(AT, 'lost')] if lost else [], (raised, delay))
        # one held frame past the proving frames hands nothing back; a link given up does
        self.assertIs(account['would_hold_big_model'], not lost, (raised, delay))
        self.assertIs(summary['would_hold_big_model'], not lost, (raised, delay))
        self.assertEqual(summary['lost_link_frames'], int(lost), (raised, delay))
        verdict = runner.verdict(frames, N, THRESHOLDS, require_hold=True)
        self.assertFalse(verdict['passed'])   # a stale reply rejects the run either way
        self.assertEqual('a comma would have handed back to the small model' in verdict['problems'], lost, (raised, delay))

  def test_the_saved_times_give_the_same_account(self):
    for raised in (True, False):
      for delay, lost in DELAYS:
        frames = delayed(delay, raised)
        account = json.loads(json.dumps(timing.account(frames, THRESHOLDS)))
        again = saved(frames)
        self.assertEqual(timing.account_problems(account, again), [], (raised, delay))
        self.assertIs(timing.link_lost(again[AT], THRESHOLDS), lost, (raised, delay))
        claim = compare.evidence({'timing': account, 'mode': 'cadence', 'format': compare.FORMAT, 'inputs': {}})['hold_claim']
        self.assertEqual(claim, {'available': True, 'would_hold_big_model': not lost}, (raised, delay))

  def test_inside_the_proving_frames_a_stale_frame_hands_back_as_before(self):
    for delay, lost in DELAYS:
      frames = delayed(delay, True, at=9, n=10)
      self.assertEqual([(e['index'], e['rule']) for e in timing.account(frames, THRESHOLDS)['handovers']], [(9, 'lost' if lost else 'proving')], delay)

  def test_a_frame_answered_as_itself_is_held_as_before(self):
    # a reply that is the frame's own, however late, is not this rule's: at the lost-link time itself it is only late
    for took, lost in ((199.0, False), (200.0, False), (200.001, True)):
      frame = timing.Frame(AT, 1, timing.LATE, AT * 0.05, AT * 0.05, took, slot_latency_ms=took)
      self.assertIs(timing.link_lost(frame, THRESHOLDS), lost, took)

  def test_a_stale_frame_with_no_time_measured_is_not_taken_to_have_been_in_time(self):
    frame = timing.Frame(AT, 1, timing.STALE, AT * 0.05, AT * 0.05)
    self.assertTrue(timing.link_lost(frame, THRESHOLDS))
    frames = delayed(10.0, True)
    frames[AT] = dataclasses.replace(frames[AT], latency_ms=None, slot_latency_ms=None)
    account = timing.account(frames, THRESHOLDS)
    self.assertEqual((account['would_hold_big_model'], [e['rule'] for e in account['handovers']]), (False, ['lost']))


class TestASavedStaleFrameHasItsTimes(Case):
  # what a stale frame is saved with, beside its slot, and whether that is what the loop writes
  ROWS = (
    ({}, True),
    ({'latency_ms': None, 'slot_latency_ms': None}, False),      # what the loop wrote of a refused answer before this
    ({'sent_s': None}, False),
    ({'sent_s': None, 'latency_ms': None, 'slot_latency_ms': None}, False),
    ({'waited_ms': 10.0}, False),
    ({'latency_ms': None, 'slot_latency_ms': None, 'waited_ms': 450.0}, False),
  )

  def test_each_form_of_row_is_the_loops_or_is_refused(self):
    for changes, written in self.ROWS:
      frames = delayed(10.0, True)
      frames[AT] = dataclasses.replace(frames[AT], **changes)
      account = json.loads(json.dumps(timing.account(frames, THRESHOLDS)))   # the account such frames give, as an edited file would carry it
      problems = timing.account_problems(account, saved(frames))
      if written:
        self.assertEqual(problems, [], changes)
      else:
        self.assertEqual(len(problems), 1, (changes, problems))
        self.assert_in(f"frame {AT} {UNTIMED}", problems[0])

  def test_a_saved_file_without_them_claims_nothing(self):
    """Through the real writer and reader: an outputs file of a run that ended on a refused wrong-frame answer."""
    for delay, lost in ((10.0, False), (199.0, False), (200.0, True), (450.0, True)):
      with tempfile.TemporaryDirectory() as directory:
        written = Path(directory) / 'run.npz'
        code, said = benched(delay, written)
        self.assertTrue(code != 0 and written.exists(), said)   # the run is rejected for its stale reply, and its outputs kept all the same
        self.assert_in('stale', said)
        run = compare.load_outputs(written)
        account = compare.timing_account(run)
        self.assertIs(account['available'], True, account.get('reason'))
        self.assertEqual(([e['rule'] for e in account['handovers']], account['would_hold_big_model']), (['lost'] if lost else [], not lost), delay)
        self.assertEqual(compare.evidence(run)['hold_claim'], {'available': True, 'would_hold_big_model': not lost})

        def untimed(arrays: dict, meta: dict) -> None:
          times = arrays['times'].copy()
          times[AT, LATENCY] = times[AT, FROM_SLOT] = NAN
          arrays['times'] = times
          made = timing.from_arrays(arrays['index'], arrays['frame_id'], arrays['status'].astype(str), times)
          meta['timing'] = json.loads(json.dumps(timing.account(made, THRESHOLDS)))
        edited = compare.load_outputs(rewritten(written, Path(directory) / 'edited.npz', untimed))
        account = compare.timing_account(edited)
        self.assertEqual((account['available'], account['handovers'], account['would_hold_big_model']), (False, None, None), delay)
        self.assert_in(UNTIMED, account['reason'])
        self.assertEqual(compare.evidence(edited)['hold_claim'], {'available': False, 'would_hold_big_model': None})
        result = compare.parity(edited, run)
        self.assertEqual((result['outcome'], result['timing']['a']['available'], result['timing']['a']['handovers']), ('refused', False, None))


if __name__ == '__main__':
  import unittest
  unittest.main()
