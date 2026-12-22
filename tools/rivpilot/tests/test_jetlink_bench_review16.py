"""Regressions from the twenty-second review of the offline JetLink bench. Every elapsed-time threshold is decided on
whole microseconds, the unit the loop takes its times in and the unit a saved file's times are validated in, so two
floats of one microsecond stand on one side of a threshold: a frame with no valid answer is lost from the lost-link
time itself, and a frame's own reply only after it. And a saved record whose verdict says its run passed is held to
what the run's verdict was held to when it was made: at least one frame answered in time.

Everything here is offline: frames and records built in memory, and this tool's stand-in on a clock that moves only
when something sleeps."""
import json
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import cli, compare, pins, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SyntheticBackend
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import Case, FakeClock
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main

THRESHOLDS = timing.Thresholds.from_pins(pins.load())
AT = 29   # past the proving frames: one held frame hands nothing back, a lost link does
# an elapsed time in ms as a file might hold it, the whole microseconds it is, and whether the link is lost on a frame
# with no reply, on a stale one, and on a frame's own reply, by then
ELAPSED = (
  (199.0, 199000, False, False, False),
  (199.999, 199999, False, False, False),         # the microsecond before
  (199.9994, 199999, False, False, False),
  (199.9999, 200000, True, True, False),          # a float short of 200 ms that is the 200 000th microsecond
  (199.9999995, 200000, True, True, False),
  (200.0, 200000, True, True, False),             # the lost-link time itself: inclusive with no valid answer, not for a reply
  (200.0000004, 200000, True, True, False),
  (200.0001, 200000, True, True, False),          # a float past 200 ms that is the same microsecond
  (200.0004, 200000, True, True, False),
  (200.001, 200001, True, True, True),            # the microsecond after
  (200.0006, 200001, True, True, True),
  (201.0, 201000, True, True, True),
)
# the same about the late threshold, for a frame's own reply: ms from its slot, its microseconds, and whether it is late
FROM_SLOT = (
  (45.999, 45999, False),
  (45.9999, 46000, False),
  (46.0, 46000, False),
  (46.0001, 46000, False),
  (46.001, 46001, True),
  (46.0006, 46001, True),
  (48.0, 48000, True),
)


def run_ending(status: str, ms: float) -> list[timing.Frame]:
  """Thirty frames at the comma's rate, each answered in 10 ms but the last, which has `status` and `ms` elapsed."""
  frames = [timing.Frame(i, 100 + i, timing.OK, i * 0.05, i * 0.05, 10.0, slot_latency_ms=10.0) for i in range(AT)]
  back = status != timing.MISSING
  frames.append(timing.Frame(AT, 100 + AT, status, AT * 0.05, AT * 0.05, ms if back else None, slot_latency_ms=ms if back else None,
                             waited_ms=None if back else ms))
  return frames


class TestThresholdsAreDecidedOnWholeMicroseconds(Case):
  def test_a_time_is_its_whole_microseconds(self):
    for ms, us, *_rest in ELAPSED:
      self.assertEqual(timing.whole_us(ms), us, ms)
    for ms, us, _late in FROM_SLOT:
      self.assertEqual(timing.whole_us(ms), us, ms)
    # and what the loop writes, whole microseconds kept as milliseconds, comes back as it went
    for us in (*range(45990, 46011), *range(49990, 50011), *range(199990, 200011), 1, 999, 123456789):
      self.assertEqual(timing.whole_us(us / 1e3), us)

  def test_the_lost_link_time_by_the_microsecond(self):
    self.assertEqual(round(THRESHOLDS.lost_s * 1e6), 200000)
    for ms, _us, missing, stale, own in ELAPSED:
      for status, lost in ((timing.MISSING, missing), (timing.STALE, stale), (timing.LATE, own)):
        frames = run_ending(status, ms)
        self.assertIs(timing.link_lost(frames[AT], THRESHOLDS), lost, (status, ms))
        account, summary = timing.account(frames, THRESHOLDS), timing.summarize(frames, THRESHOLDS, 5)
        self.assertEqual([(e['index'], e['rule']) for e in account['handovers']], [(AT, 'lost')] if lost else [], (status, ms))
        self.assertIs(account['would_hold_big_model'], not lost, (status, ms))
        self.assertEqual((summary['would_hold_big_model'], summary['lost_link_frames']), (not lost, int(lost)), (status, ms))

  def test_two_floats_of_one_microsecond_give_one_account_live_and_saved(self):
    by_us: dict[tuple[str, int], list[float]] = {}
    for ms, us, *_rest in ELAPSED:
      for status in (timing.MISSING, timing.STALE, timing.LATE):
        by_us.setdefault((status, us), []).append(ms)
    for (status, us), values in by_us.items():
      seen = set()
      for ms in values:
        frames = run_ending(status, ms)
        account = json.loads(json.dumps(timing.account(frames, THRESHOLDS)))
        index, times = timing.to_arrays(frames)
        again = timing.from_arrays(index, np.array([f.frame_id for f in frames]), np.array([f.status for f in frames]), times)
        # the validator, which holds a file's times by the microsecond, agrees with the account those times were given
        self.assertEqual(timing.account_problems(account, again), [], (status, ms))
        seen.add((json.dumps(account['handovers']), account['would_hold_big_model']))
      self.assertEqual(len(seen), 1, (status, us, values))

  def test_the_late_threshold_by_the_microsecond(self):
    for ms, _us, late in FROM_SLOT:
      status, _note = timing.classify(ms, ms, 7, 7, False, False, THRESHOLDS)
      self.assertEqual(status, timing.LATE if late else timing.OK, ms)
      frames = run_ending(status, ms)
      account = json.loads(json.dumps(timing.account(frames, THRESHOLDS)))
      self.assertEqual(timing.account_problems(account, frames), [], ms)
      wrong = run_ending(timing.OK if late else timing.LATE, ms)   # the other status with the same time is not what the loop gives
      self.assert_in('ms from its slot', ' '.join(timing.account_problems(json.loads(json.dumps(timing.account(wrong, THRESHOLDS))), wrong)))
      self.assertEqual(timing.summarize(frames, THRESHOLDS, 0)['over_late_threshold'], int(late), ms)

  def test_the_loop_on_a_made_up_clock_at_the_adjacent_microseconds(self):
    for us, lost_missing in ((199999, False), (200000, True), (200001, True)):
      clock = FakeClock()
      backend = SyntheticBackend(lambda i: 1.0, {AT: 'missing'}, sleep=clock.sleep)
      frames, _outputs = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, 30), THRESHOLDS, 30, hold_s=us / 1e6, clock=clock, sleep=clock.sleep)
      self.assertEqual((frames[AT].status, timing.whole_us(frames[AT].waited_ms or 0.0)), (timing.MISSING, us))
      self.assertIs(timing.link_lost(frames[AT], THRESHOLDS), lost_missing, us)
    for us, lost_own in ((199999, False), (200000, False), (200001, True)):
      clock = FakeClock()
      backend = SyntheticBackend(lambda i, us=us: us / 1e3 if i == AT else 1.0, sleep=clock.sleep)
      frames, _outputs = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, 30), THRESHOLDS, 30, hold_s=1.0, clock=clock, sleep=clock.sleep)
      self.assertEqual((frames[AT].status, timing.whole_us(frames[AT].latency_ms or 0.0)), (timing.LATE, us))
      self.assertIs(timing.link_lost(frames[AT], THRESHOLDS), lost_own, us)


class TestASavedPassingVerdictHasAFrameAnsweredInTime(Case):
  """A run in which no frame was answered in time is rejected when it is made. A saved record of such a run that said
  it passed was read, and its late frames compared, as an accepted run's."""
  N = 40
  PASSED = 'the verdict says the run passed and no frame of it was answered in time'
  # the statuses of a saved record whose verdict says its run passed, and whether a run so answered can have passed
  RECORDS = (
    ('every frame on time', [timing.OK] * N, True),
    ('one late', [timing.OK] * (N - 1) + [timing.LATE], True),
    ('half late', [timing.OK, timing.LATE] * (N // 2), True),
    ('late but for the first', [timing.OK] + [timing.LATE] * (N - 1), True),
    ('late but for the last', [timing.LATE] * (N - 1) + [timing.OK], True),
    ('every frame late', [timing.LATE] * N, False),
  )

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def record(self, statuses: list[str], passed: bool = True) -> dict:
    run = self.helper.run_data(self.helper.outputs.copy())
    self.assertEqual(len(run['status']), self.N)
    run['status'] = np.array(statuses, dtype='U16')
    run['verdict'] = {'passed': passed, 'problems': [] if passed else ['no frame was answered in time']}
    return run

  def test_by_what_was_answered_in_time(self):
    whole = self.record([timing.OK] * self.N)
    for what, statuses, can_pass in self.RECORDS:
      problems = compare.provenance(self.record(statuses))
      result = compare.parity(self.record(statuses), self.record(statuses))
      if can_pass:
        self.assertEqual(problems, [], what)
        # late replies are outputs all the same, and are compared: every frame of the run
        self.assertEqual((result['passed'], result['outcome'], result['frames_compared']), (True, 'identical', self.N), (what, result['problems']))
        self.assertTrue(compare.parity(whole, self.record(statuses))['passed'], what)
        continue
      self.assertEqual(len(problems), 1, what)
      self.assert_in(self.PASSED, problems[0])
      self.assertEqual((result['passed'], result['outcome'], result['frames_compared'], result['slices']), (False, 'refused', 0, {}), what)
      for a, b in ((whole, self.record(statuses)), (self.record(statuses), whole)):
        self.assertFalse(compare.parity(a, b)['passed'], what)

  def test_a_record_that_says_it_was_rejected_is_refused_as_before(self):
    result = compare.parity(self.record([timing.LATE] * self.N, passed=False), self.record([timing.LATE] * self.N, passed=False))
    self.assertFalse(result['passed'])
    self.assert_in('the run was rejected when it was made: no frame was answered in time', ' '.join(result['problems']))
    self.assertEqual(compare.provenance(self.record([timing.LATE] * self.N, passed=False)), [])   # its account of itself is whole

  def test_against_a_log_too(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory) / 'pack', self.helper.outputs)
      run = self.helper.run_data(self.helper.outputs.copy(), inputs=dict(self.helper.run_data(self.helper.outputs.copy())['inputs']))
      run['status'] = np.array([timing.LATE] * self.N, dtype='U16')
      result = compare.versus_logged(run, pack, 0)
    self.assertFalse(result['valid'])
    self.assert_in(self.PASSED, ' '.join(result['problems']))

  def test_statuses_that_are_not_this_tools_are_refused_on_their_own_account(self):
    run = self.record([timing.OK] * self.N)
    run['status'] = np.zeros(self.N, np.int64)
    self.assertNotIn(self.PASSED, ' '.join(compare.provenance(run)))
    self.assert_in('statuses are int64', ' '.join(compare.parity(run, self.record([timing.OK] * self.N))['problems']))


class TestTheWriterNeverLeavesSuchARecord(Case):
  """What the bench itself writes: a run of late replies alone is rejected and says so in its file; one with a frame
  on time passes, and its late frames are kept and compared."""

  def benched(self, latency: Any, path: Path) -> tuple[Any, str]:
    clock, real, real_run = FakeClock(), cli.SyntheticBackend, runner.run

    def run(*args: Any, **kwargs: Any) -> Any:
      return real_run(*args, clock=clock, sleep=clock.sleep, **kwargs)
    with mock.patch.object(cli, 'SyntheticBackend', lambda latency_ms: real(latency, sleep=clock.sleep)), mock.patch.object(runner, 'run', run):
      return quiet_main('bench', '--backend', 'synthetic', '--rate', '20', '--n', '30', '--warmup', '5', '--save-outputs', str(path))

  def test_all_late_mixed_and_on_time(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      for name, latency, passes, late in (('late', lambda i: 48.0, False, 30), ('mixed', lambda i: 10.0 if i == 0 else 48.0, True, 29),
                                          ('on-time', lambda i: 10.0, True, 0)):
        code, said = self.benched(latency, d / f"{name}.npz")
        run = compare.load_outputs(d / f"{name}.npz")
        self.assertEqual((code == 0, run['verdict']['passed'], int((run['status'] == timing.LATE).sum())), (passes, passes, late), (name, said))
        self.assertEqual(compare.provenance(run), [], name)   # the file says of itself what happened, and is whole
        result = compare.parity(run, compare.load_outputs(d / f"{name}.npz"))
        if passes:
          self.assertEqual((result['outcome'], result['frames_compared']), ('identical', 30), name)
        else:
          self.assertEqual(result['outcome'], 'refused', name)
          self.assert_in('the run was rejected when it was made: no frame was answered in time', ' '.join(result['problems']))


if __name__ == '__main__':
  import unittest
  unittest.main()
