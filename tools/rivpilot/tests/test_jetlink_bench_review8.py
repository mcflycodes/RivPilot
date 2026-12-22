"""Regressions from the fourteenth review of the offline JetLink bench: a count of frames that no sequence can have
is refused before a backend is made; a pack's arrays are rows, and a record's times ones the loop could have taken,
before either is used; and two runs of a real model with no pin are compared only when both say all of what the
model is. The helpers are the earlier files'."""
import dataclasses
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from tools.rivpilot.jetlink_bench import compare, timing
from tools.rivpilot.jetlink_bench.pack import ARRAYS, Pack
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests import test_jetlink_bench_review5 as review5
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, Case
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main
from tools.rivpilot.tests.test_jetlink_bench_review4 import bench
from tools.rivpilot.tests.test_jetlink_bench_review5 import rewritten
from tools.rivpilot.tests.test_jetlink_bench_review6 import contacts

PINNED = unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
ASKS = review5.TestNothingIsAskedOfAServerForARequestThatCannotRun()   # for its way of counting the backends a request makes


class TestACountNoSequenceCanHaveIsRefusedBeforeAnythingIsAsked(Case):
  """An unpaced run has no length of time to be held to, and its count of frames was held to nothing: one past what a
  sequence can number reached a server, and failed in making the frames."""
  TOO_MANY = (sys.maxsize + 1, 2 ** 64, 10 ** 40)

  def test_no_backend_is_made(self):
    with tempfile.TemporaryDirectory() as directory:
      places = ASKS.places(Path(directory))
      for count in self.TOO_MANY:
        for way in ASKS.WAYS:
          for rate in ('0', '20'):
            for flag, rest in (('--n', ('--warmup', '5')), ('--warmup', ('--n', '20')), ('--state-check', ('--n', '20', '--warmup', '5'))):
              code, heard, built = ASKS.attempt(places, *way, '--rate', rate, flag, str(count), *rest)
              self.assertEqual(built, [], (count, way, flag, heard))
              self.assertTrue(str(code).startswith(f"{flag} {count} is more frames than can be counted here") or (rate == '20' and flag == '--n'), (code, flag))
      # the most that can be counted is not refused for its count: a paced run of it is refused for its length, as before
      code, heard, built = ASKS.attempt(places, '--backend', 'synthetic', '--rate', '20', '--n', str(sys.maxsize), '--warmup', '5')
      self.assert_in('more than the 86400 s the longest paced run may take', str(code))

  @PINNED
  def test_the_pinned_client_sends_nothing(self):
    for count in self.TOO_MANY:
      code, heard, calls = contacts('--n', str(count), '--warmup', '5')
      self.assertEqual(calls, {'hello': 0, 'ensure_engine': 0}, count)
      self.assert_in('is more frames than can be counted here', str(code), count)
    code, heard, calls = contacts('--n', '20', '--warmup', '5')
    self.assertEqual((code, calls), (0, {'hello': 1, 'ensure_engine': 1}), heard)


class TestAPacksArraysAreRowsBeforeTheyAreCounted(Case):
  """A pack's arrays were counted before they were held to have rows: one saved as a single value, or ids in two
  dimensions, ended the command in a traceback."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def altered(self, good: Pack, target: Path, **changes) -> Path:
    shutil.copytree(good.directory, target)
    with np.load(target / ARRAYS) as data:
      arrays = {key: data[key] for key in data.files}
    arrays.update({key: change(arrays[key]) for key, change in changes.items()})
    os.chmod(target / ARRAYS, 0o600)
    np.savez(target / ARRAYS, **arrays)
    return target

  def test_an_array_that_is_not_rows_is_a_refusal(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      good = self.helper.logged_pack(d / 'good', np.zeros((30, 1000), np.float32))
      cases = (('frame_id', lambda a: np.int64(5), 'frame_id have no rows at all'), ('packed', lambda a: np.float32(1), 'packed have no rows at all'),
               ('logged_velocity', lambda a: np.float32(1), 'logged_velocity have no rows at all'),
               ('frame_id', lambda a: a.reshape(-1, 1), 'with 2 dimensions, not one whole number for each frame'),
               ('frame_id', lambda a: a.astype(np.float64), 'frame ids are float64'), ('frame_id', lambda a: a.astype(str),
                   'not one whole number for each frame'),
               ('frame_id', lambda a: a[:-1], 'do not all number 30'), ('packed', lambda a: a.reshape(-1)[:30], 'packed inputs'),
               ('logged_velocity', lambda a: a[:5], 'do not all number 30'))
      for number, (name, change, said) in enumerate(cases):
        target = self.altered(good, d / f"p{number}", **{name: change})
        with self.assertRaisesRegex(ValueError, said, msg=(name, said)):
          Pack(target)
        code, heard = quiet_main('bench', '--backend', 'synthetic', '--rate', '0', '--pack', str(target), '--warmup', '5')
        self.assert_in('cannot use the pack', str(code) + heard, (name, said))
        with self.assertRaises(ValueError, msg=(name, said)):
          compare.load_pack(target)
      # the pack as it was written is opened and run
      self.assertEqual(len(Pack(good.directory, verify=True)), 30)


class TestARecordsTimesAreOnesTheLoopCouldHaveTaken(Case):
  """A time had to be finite and not negative. One too large to be a count of microseconds is both, and ended the
  command in a traceback; a row with no time for its slot was read as due at the start of the run."""

  def test_a_time_too_large_or_a_slot_missing_is_a_refusal(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      for mode, rate in (('paced', '20'), ('unpaced', '0')):
        code, said, _ = bench(lambda i: 10.0, {}, '--rate', rate, '--n', '60', '--warmup', '5', '--save-outputs', str(d / f"{mode}.npz"))
        self.assertEqual(code, 0, said)
        good = d / f"{mode}.npz"
        # (the row, the column of TIME_COLUMNS, the value, what is said)
        cases = [(row, column, value, f"frame {row} has a time that is not a time") for row in (0, 7, 59) for column in range(5)
                 for value in (1e308, 1.7e308, 1e303, np.inf, -1.0) if not (mode == 'unpaced' and column == 3 and value < 0)]
        cases += [(row, 0, np.nan, f"frame {row} has no time for its slot") for row in (0, 7, 59)]
        for number, (row, column, value, heard) in enumerate(cases):
          other = rewritten(good, d / f"{mode}{number}.npz", lambda arrays, meta, at=(row, column), value=value: arrays['times'].__setitem__(at, value))
          loaded = compare.load_outputs(other)
          problems = compare.provenance(loaded)     # any exception here is the failure this test is for
          self.assertEqual(len(problems), 1, (mode, row, column, value, problems))
          self.assert_in(heard, problems[0], (mode, row, column, value))
          self.assertEqual(compare.timing_account(loaded)['available'], False)
          if number % 9 == 0:   # and through the command, as either file
            for argv in ((str(other), '--against', str(good)), (str(good), '--against', str(other))):
              out = d / f"cmp-{mode}{number}{argv[0] == str(good)}.json"
              code, said = quiet_main('compare', *argv, '--out', str(out))
              self.assertEqual((code, json.loads(out.read_text())['parity']['outcome']), (1, 'refused'), (mode, row, column, value))
              self.assert_in(heard, said)
        # the largest time that is one the loop could have taken is read as a time, and found out by what it disagrees with
        huge = rewritten(good, d / f"{mode}-huge.npz", lambda arrays, meta: arrays['times'].__setitem__((7, 1), 1e300))
        found = compare.provenance(compare.load_outputs(huge))
        self.assertTrue(found and 'a time that is not a time' not in ' '.join(found), found)
        self.assertEqual(compare.provenance(compare.load_outputs(good)), [])

  def test_the_frames_themselves(self):
    frames = [timing.Frame(i, 100 + i, timing.OK, i * 0.05, i * 0.05, 10.0, slot_latency_ms=10.0) for i in range(20)]
    account = json.loads(json.dumps(timing.account(frames, timing.Thresholds())))
    self.assertEqual(timing.account_problems(account, frames), [])
    for name in ('slot_s', 'sent_s', 'latency_ms', 'slot_latency_ms', 'waited_ms'):
      for value in (1e308, sys.float_info.max, 1e303):
        moved = list(frames)
        moved[7] = dataclasses.replace(moved[7], **{name: value})
        self.assertEqual(timing.account_problems(account, moved), ['frame 7 has a time that is not a time'], (name, value))


class TestTwoRunsOfAModelWithNoPinBothSayWhatItIs(Case):
  """Two runs that stated different checkpoints or sizes were refused; a run that stated neither agreed with any other.
  A real model with no pin, in one file, is compared only when both runs state its checkpoint and its size."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(1).normal(size=(30, 1000)).astype(np.float32)
    self.outputs[:, 993:] = 0

  def saying(self, **said):
    run = self.helper.run_data(self.outputs.copy())
    run['backend'] = {key: value for key, value in {**run['backend'], **said}.items() if value != 'absent'}
    return run

  def test_a_side_that_does_not_say_is_refused_whatever_the_other_says(self):
    whole = self.saying()
    self.assertEqual((whole['name'] in compare.pins.load()['models'], sorted(whole['model']), whole['backend']['checkpoint'], whole['backend']['nbytes']),
                     (False, ['onnx'], 'unit', 1000))
    self.assertEqual(compare.parity(whole, self.saying())['outcome'], 'identical')
    # (what one side says, what it does not state)
    for said, missing in (({'checkpoint': 'absent'}, 'checkpoint'), ({'checkpoint': None}, 'checkpoint'), ({'checkpoint': ''}, 'checkpoint'),
                          ({'checkpoint': '  '}, 'checkpoint'), ({'checkpoint': 7}, 'checkpoint'), ({'checkpoint': ['a', 'b']}, 'checkpoint'),
                          ({'nbytes': 'absent'}, 'size'), ({'nbytes': None}, 'size'), ({'nbytes': 0}, 'size'), ({'nbytes': -1}, 'size'), ({'nbytes': 1000.0},
                              'size'),
                          ({'nbytes': True}, 'size'), ({'nbytes': '1000'}, 'size'), ({'checkpoint': 'absent', 'nbytes': 'absent'}, 'checkpoint or size')):
      for others in ({}, said, {'checkpoint': 'another', 'nbytes': 5}):
        for side, (a, b) in (('a', (self.saying(**said), self.saying(**others))), ('b', (self.saying(**others), self.saying(**said)))):
          result = compare.parity(a, b)
          self.assertEqual((result['outcome'], result['identical'], result['frames_compared'], result['slices']), ('refused', None, 0, {}), (said, others))
          self.assert_in(f"{side}: the run is of a model with no pin and its backend does not state the model's {missing}", ' '.join(result['refusals']),
              (said, others))
    # both say all of it and say different things: refused as it was
    for said, what in (({'checkpoint': 'another'}, 'checkpoint'), ({'nbytes': 1001}, 'size')):
      self.assert_in(f"the two runs give the model's {what} differently", ' '.join(compare.parity(whole, self.saying(**said))['refusals']))

  def test_the_stand_in_and_a_pinned_model_are_as_they_were(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      for tag in 'xy':
        code, said, _ = bench(lambda i: 5.0, {}, '--rate', '0', '--n', '40', '--warmup', '5', '--save-outputs', str(d / f"{tag}.npz"))
        self.assertEqual(code, 0, said)
      backend = compare.load_outputs(d / 'x.npz')['backend']
      self.assertEqual((backend.get('checkpoint'), backend.get('nbytes'), backend['stand_in']), (None, None, True))   # the stand-in states neither
      code, said = quiet_main('compare', str(d / 'x.npz'), '--against', str(d / 'y.npz'), '--out', str(d / 'xy.json'))
      self.assertEqual((code, json.loads((d / 'xy.json').read_text())['parity']['outcome']), (0, 'identical'), said)
    # a pinned model's record, as the reference writes it, is held to its pin and compared as before
    a, b = self.helper.pinned_run(), self.helper.pinned_run()
    self.assertEqual(compare.parity(a, b)['outcome'], 'identical')
    # and one that does not carry the pin's checkpoint is refused by the pin, as before, not by this rule
    b['backend'] = {key: value for key, value in b['backend'].items() if key != 'checkpoint'}
    refusals = ' '.join(compare.parity(a, b)['refusals'])
    self.assertNotIn('a model with no pin', refusals)
    self.assertTrue(refusals)

  @PINNED
  def test_the_stand_in_over_the_link_is_compared_with_the_one_in_this_process(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      code, said, calls = contacts('--n', '40', '--warmup', '5', '--save-outputs', str(d / 'link.npz'))
      self.assertEqual((code, calls['hello']), (0, 1), said)
      code, said, _ = bench(lambda i: 5.0, {}, '--rate', '0', '--n', '40', '--warmup', '5', '--save-outputs', str(d / 'here.npz'))
      for argv in ((str(d / 'link.npz'), '--against', str(d / 'here.npz')), (str(d / 'here.npz'), '--against', str(d / 'link.npz'))):
        out = d / f"cmp{argv[0] == str(d / 'link.npz')}.json"
        code, said = quiet_main('compare', *argv, '--out', str(out))
        self.assertEqual((code, json.loads(out.read_text())['parity']['outcome']), (0, 'identical'), said)


if __name__ == '__main__':
  unittest.main()
