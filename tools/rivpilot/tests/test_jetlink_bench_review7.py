"""Regressions from the thirteenth review of the offline JetLink bench. A result path that cannot be written is
refused before a server is asked for anything, and a write that fails after the run says what was not kept. A
record's arrays are held to one length before any is read by position; its timing account is read only under the
pinned policy and with a row for every slot; a claim its own contents do not bear out is not passed on by a
comparison, on either side; two runs that say different things of a model are not compared; and a comparison that
was not made says nothing of sameness. The helpers are the earlier files'."""
import dataclasses
import errno
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import compare, pins, private, timing
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests import test_jetlink_bench_review5 as review5
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, Case
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main
from tools.rivpilot.tests.test_jetlink_bench_review4 import bench
from tools.rivpilot.tests.test_jetlink_bench_review5 import rewritten
from tools.rivpilot.tests.test_jetlink_bench_review6 import contacts

PINNED = unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
ASKS = review5.TestNothingIsAskedOfAServerForARequestThatCannotRun()   # for its way of counting the backends a request makes
UNAVAILABLE = {'cadence_claim': {'available': False, 'cadence_kept': None}, 'hold_claim': {'available': False, 'would_hold_big_model': None}}


def again(arrays: dict, meta: dict, **thresholds) -> None:
  """The file's timing account made again from its own arrays, under its own thresholds with these changed: what a
  hand that altered the file with care would leave, an account that agrees with the times beside it."""
  given = {**meta['timing']['thresholds'], **thresholds}
  frames = timing.from_arrays(arrays['index'], arrays['frame_id'], arrays['status'].astype(str), arrays['times'])
  meta['timing'] = json.loads(json.dumps(timing.account(frames, timing.Thresholds(**given))))


def made(directory: Path, name: str, latency=lambda i: 10.0, *argv: str) -> Path:
  code, said, _ = bench(latency, {}, '--rate', '20', '--n', '60', '--warmup', '5', *argv, '--save-outputs', str(directory / name))
  assert code in (0, 1), said
  return directory / name


def compared(directory: Path, first: Path, second: Path) -> tuple[object, str, dict]:
  out = directory / f"cmp-{len(list(directory.iterdir()))}.json"
  code, said = quiet_main('compare', str(first), '--against', str(second), '--out', str(out))
  return code, said, json.loads(out.read_text()) if out.exists() else {}


class TestAResultPathThatCannotBeWrittenIsRefusedBeforeAnythingIsAsked(Case):
  """A result path was checked to be free, and not to be writable: under a directory closed to writing, or with a
  name the writer's own longer partial name could not fit beside, the run was made, a server asked for an engine,
  and the write then failed with a traceback."""

  def paths(self, d: Path) -> tuple[tuple[str, Path, str | None], ...]:
    (d / 'closed').mkdir()
    os.chmod(d / 'closed', 0o555)
    self.addCleanup(lambda: (d / 'closed').exists() and os.chmod(d / 'closed', 0o755))
    closed = not os.access(d / 'closed', os.W_OK)   # a user who may write anywhere is refused nothing by a mode
    return ((('a parent closed to writing', d / 'closed' / 'r', 'cannot be written to'),
             ('a parent to be made under one closed to writing', d / 'closed' / 'new' / 'deeper' / 'r', 'cannot be written to')) if closed else ()) + (
            ('a name of 255 bytes, the longest a name may be', d / ('n' * 255), 'it is written first as .NAME.PID.partial'),
            ('a name of 256 bytes', d / ('n' * 256), 'cannot be written'),
            ('a name whose partial name is one byte too long', d / ('n' * (256 - len(private.partial_path(d / 'n').name) + 1)),
                'it is written first as .NAME.PID.partial'),
            ('a path of 5000 bytes', d / '/'.join(['p' * 200] * 25) / 'r', 'cannot be written'),
            ('a name whose partial name just fits', d / ('n' * (255 - len(private.partial_path(d / 'n').name) + 1)), None),
            ('a name of 200 bytes', d / ('n' * 200), None),
            ('a parent to be made', d / 'new' / 'deeper' / 'r', None))

  def test_no_backend_is_made(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      (d / 'places').mkdir()
      places = ASKS.places(d / 'places')
      for what, path, said in self.paths(d):
        for way in ASKS.WAYS:
          for flag in ('--out', '--save-outputs'):
            code, heard, built = ASKS.attempt(places, *way, '--rate', '0', '--n', '20', '--warmup', '5', flag, str(path))
            self.assertEqual(len(built), 1 if said is None else 0, (what, way, flag, code, heard))
            if said is not None:
              self.assert_in(said, str(code), (what, flag))

  @PINNED
  def test_the_pinned_client_sends_nothing_and_a_path_that_fits_is_written(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      for what, path, said in self.paths(d):
        for flag in ('--out', '--save-outputs'):
          target = path.with_name(path.name[:-1] + flag[2])   # a path of its own for each of the two results
          code, heard, calls = contacts('--n', '20', '--warmup', '5', flag, str(target))
          if said is None:
            self.assertEqual((code, calls, target.is_file()), (0, {'hello': 1, 'ensure_engine': 1}, True), (what, flag, heard))
          else:
            self.assertEqual(calls, {'hello': 0, 'ensure_engine': 0}, (what, flag))
            self.assert_in(said, str(code), (what, flag))

  def test_the_other_commands_refuse_the_same_paths(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      good = made(d, 'a.npz')
      for what, path, said in self.paths(d):
        if said is not None:
          with self.assertRaises(SystemExit, msg=what) as refused:
            compare_main(good, path)
          self.assert_in(said, str(refused.exception), what)

  def test_a_write_that_fails_after_the_run_says_what_was_not_kept(self):
    """The path was free and writable when the run began; what happens to it during the run cannot be known before."""
    real = private.write_bytes
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      # (which writes fail, what is said, what is on disk afterwards)
      for number, (failing, said, kept) in enumerate(((('.json',), ['NOT WRITTEN: the report was not written to'], ['.npz']),
                                                      (('.npz',), ['NOT WRITTEN: the outputs were not written to'], ['.json']),
                                                      (('.json', '.npz'), ['NOT WRITTEN: the report', 'NOT WRITTEN: the outputs'], []), ((), [], ['.json',
                                                          '.npz']))):
        def write(path, data, failing=failing):
          if Path(path).suffix in failing:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))
          return real(path, data)
        with mock.patch.object(private, 'write_bytes', write):
          code, heard, frames = bench(lambda i: 5.0, {}, '--rate', '0', '--n', '20', '--warmup', '5', '--out', str(d / f"r{number}.json"),
                                      '--save-outputs', str(d / f"r{number}.npz"))
        self.assertEqual((code, len(frames)), (2 if failing else 0, 20), heard)   # the run was made either way
        self.assert_in('throughput run, 20 of 20 frames', heard)                  # and its results were printed
        for line in said:
          self.assert_in(line, heard)
        self.assertEqual('what was to be kept of it was not all kept' in heard, bool(failing))
        if failing:
          self.assert_in('No space left on device', heard)
        self.assertEqual(sorted(p.suffix for p in d.glob(f"r{number}.*")), kept)
        self.assertEqual(list(d.glob('.*')), [])                                  # and no partial file is left
      good = d / 'r3.npz'
      with mock.patch.object(private, 'write_bytes', side_effect=OSError(errno.EACCES, os.strerror(errno.EACCES))):
        code, heard = quiet_main('compare', str(good), '--against', str(good), '--out', str(d / 'cmp.json'))
      self.assertEqual(code, 2)
      self.assert_in('NOT WRITTEN: the comparison was made and its report was not written', heard)

  def test_what_is_seen_of_a_path(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      (d / 'file').write_bytes(b'x')
      self.assertIsNone(private.unwritable(d / 'r.json'))
      self.assertIsNone(private.unwritable(d / 'a' / 'b' / 'r.json'))
      self.assert_in('is not a directory', str(private.unwritable(d / 'file' / 'r.json')))
      # bytes, not characters, and the partial name's, whose length is the name's and the process id's
      fits = (255 - (len(private.partial_path(d / 'n').name) - 1)) // 2
      self.assert_in('a name there may be 255', str(private.unwritable(d / ('é' * (fits + 1)))))
      self.assertIsNone(private.unwritable(d / ('é' * fits)))
      for digits in (1, 5, 7, 10):   # whatever the process id, the name that fits is the one whose partial name does
        with mock.patch.object(os, 'getpid', lambda digits=digits: 10 ** digits - 1):
          longest = 255 - len(f"..{10 ** digits - 1}.partial")
          self.assertIsNone(private.unwritable(d / ('n' * longest)), digits)
          self.assert_in('a name there may be 255', str(private.unwritable(d / ('n' * (longest + 1)))), digits)
      with self.assertRaises(private.PrivateOutputError):
        private.unwritable(private.ROOT / 'r.json')


def compare_main(good: Path, out: Path):
  from tools.rivpilot.jetlink_bench import cli
  return cli.main(['compare', str(good), '--against', str(good), '--out', str(out)])


class TestATimingAccountIsReadOnlyUnderThePinnedPolicy(Case):
  """A file's account of its times was worked out again from the thresholds the file itself gave. Given others, with
  the account made to match, a handover a comma would have made was no handover, and was passed on as evidence."""

  def test_every_threshold_but_the_rate_is_the_pins(self):
    policy = dataclasses.asdict(timing.Thresholds.from_pins(pins.load()))
    self.assertEqual(dataclasses.asdict(timing.Thresholds()), policy)   # what the bench and these tests judge by
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      late, kept = made(d, 'late.npz', lambda i: 48.0 if i == 10 else 10.0), made(d, 'kept.npz')
      honest = compare.load_outputs(late)
      self.assertEqual(([e['rule'] for e in honest['timing']['handovers']], honest['timing']['would_hold_big_model']), (['proving'], False))
      self.assertEqual((compare.provenance(honest), compare.evidence(honest)['hold_claim']), ([], {'available': True, 'would_hold_big_model': False}))
      # (the threshold moved, to what, does the altered account then say the big model would have been held)
      for field, value, flatters in (('settling_frames', 11, True), ('proving_frames', 5, True), ('late_ms', 49.0, True), ('late_in_a_row', 6, False),
                                     ('late_allowed', 21, False), ('late_window_s', 9.0, False), ('lost_s', 0.3, False), ('budget_ms', 51.0, False),
                                     ('comma_rate_hz', 100, False)):
        def change(arrays, meta, field=field, value=value):
          if field == 'late_ms':
            arrays['status'][:] = 'ok'   # under the altered threshold the 48 ms reply is in time, and the file says so throughout
          again(arrays, meta, **{field: value})
        other = rewritten(late, d / f"{field}.npz", change)
        loaded = compare.load_outputs(other)
        if flatters:
          self.assertEqual((loaded['timing']['handovers'], loaded['timing']['would_hold_big_model']), ([], True), field)   # what the file says of itself
        said = f"{field} {value!r}, the pin is {policy[field]!r}"
        self.assert_in(said, ' '.join(compare.provenance(loaded)), field)
        self.assert_in('its cadence and handover claims are not read under another policy, and its times are not judged again',
            ' '.join(compare.provenance(loaded)))
        for first, second, side in ((other, kept, 'a'), (kept, other, 'b')):
          code, heard, report = compared(d, first, second)
          parity = report['parity']
          self.assertEqual((code, parity['outcome'], parity['identical']), (1, 'refused', None), field)
          self.assert_in(said, heard, field)
          self.assertEqual({k: parity['evidence'][side][k] for k in UNAVAILABLE}, UNAVAILABLE, field)
          self.assertEqual((parity['timing'][side]['available'], parity['timing'][side]['handovers'], parity['timing'][side]['would_hold_big_model']),
                           (False, None, None), field)
      # the rate is the run's own, and a run at another rate is read
      at_30 = made(d, 'at30.npz')
      code, said, _ = bench(lambda i: 10.0, {}, '--rate', '30', '--n', '60', '--warmup', '5', '--save-outputs', str(d / 'thirty.npz'))
      self.assertEqual(compare.provenance(compare.load_outputs(d / 'thirty.npz')), [], (said, at_30))

  def test_a_record_is_not_written_under_another_policy(self):
    from tools.rivpilot.jetlink_bench import runner
    from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SyntheticBackend
    clock, thresholds = base.FakeClock(), dataclasses.replace(timing.Thresholds(), settling_frames=11)
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 20)
    frames, outputs = runner.run(SyntheticBackend(lambda i: 10.0, sleep=clock.sleep), source, thresholds, hold_s=thresholds.lost_s, clock=clock,
                                 sleep=clock.sleep, keep_outputs=True)
    assert outputs is not None
    with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, 'settling_frames 11, the pin is 3'):
      compare.save_outputs(Path(directory) / 'x.npz', outputs, [f.frame_id for f in frames], [f.status for f in frames], SYNTHETIC_LAYOUT,
                           dict(base.STAND_IN_INFO), base.whole_run_inputs(source, 20), {'synthetic': compare.SYNTHETIC_SHA256}, dict(base.RUNNER), 20,
                               'cadence',
                           {'passed': True, 'problems': []}, compare.STAND_IN, frames=frames, thresholds=thresholds)


class TestARunsRowsAreItsSlotsFromTheFirst(Case):
  """The rows kept with a run had to be in order. A slot left out, the later frames' times moved on to match, was
  read as a run in which no slot was missed."""

  def test_a_slot_left_out_is_not_a_run(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      kept = made(d, 'kept.npz')

      def gap(arrays, meta):
        arrays['index'][11:] += 1
        arrays['times'][11:, :2] += 0.05
        again(arrays, meta)

      def from_one(arrays, meta):
        arrays['index'][:] += 1
        arrays['times'][:, :2] += 0.05
        again(arrays, meta)

      def twice(arrays, meta):
        arrays['index'][11] = 10
      for what, change in (('a slot left out', gap), ('the first slot left out', from_one), ('a slot twice', twice)):
        other = rewritten(kept, d / f"{change.__name__}.npz", change)
        problems = compare.provenance(compare.load_outputs(other))
        self.assertEqual(problems,
            ['the run: the frames kept with the timing account are not in the order of the run, each slot from the first and none left out'], what)
        for first, second, side in ((other, kept, 'a'), (kept, other, 'b')):
          code, heard, report = compared(d, first, second)
          self.assertEqual((code, report['parity']['outcome']), (1, 'refused'), (what, heard))
          self.assertEqual({k: report['parity']['evidence'][side][k] for k in UNAVAILABLE}, UNAVAILABLE, what)

  def test_a_slot_the_loop_skipped_has_its_row_and_is_counted(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      skipped = compare.load_outputs(made(d, 'skipped.npz', lambda i: 120.0 if i == 10 else 10.0))
      self.assertEqual(skipped['frame_index'].tolist(), list(range(60)))
      self.assert_in(timing.SKIPPED, skipped['status'].tolist())
      self.assertEqual(compare._timing_problems(skipped), [])
      account = compare.timing_account(skipped)
      self.assertEqual((account['available'], account['cadence_kept'], account['cadence']['slots_not_sent'] > 0), (True, False, True))
      # a run that ended early has the rows it reached, from the first
      frames = timing.from_arrays(skipped['frame_index'][:25], skipped['frame_id'][:25], skipped['status'][:25], skipped['frame_times'][:25])
      thresholds = timing.Thresholds(**skipped['timing']['thresholds'])
      self.assertEqual(timing.account_problems(json.loads(json.dumps(timing.account(frames, thresholds))), frames), [])


class TestAClaimARecordDoesNotBearOutIsNotPassedOn(Case):
  """A comparison refused a file for its times and, in the same report, gave that file's own word for its cadence
  and its handovers as available evidence."""

  # what is done to the file: its times, its policy, its rows, its account
  ALTERED = (lambda arrays, meta: arrays['times'].__setitem__((7, 1), arrays['times'][7, 1] + 0.004),
             lambda arrays, meta: arrays['times'].__setitem__((7, 2), arrays['times'][7, 2] + 1.0),
             lambda arrays, meta: again(arrays, meta, settling_frames=11),
             lambda arrays, meta: (arrays['index'].__setitem__(slice(11, None), arrays['index'][11:] + 1), again(arrays, meta)),
             lambda arrays, meta: meta['timing'].update(would_hold_big_model=True, handovers=[]),
             lambda arrays, meta: meta['timing'].update(cadence_kept=False),
             lambda arrays, meta: arrays.update(frame_id=arrays['frame_id'][:-1]),
             lambda arrays, meta: arrays.update(times=arrays['times'].astype(np.float32)),
             lambda arrays, meta: meta['timing'].pop('thresholds'),
             lambda arrays, meta: meta['timing'].update(thresholds='the usual'))

  def test_neither_side_of_a_refused_comparison_advertises_it(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      good = made(d, 'good.npz', lambda i: 48.0 if i == 10 else 10.0)
      account = compare.load_outputs(good)['timing']
      for number, change in enumerate(self.ALTERED):
        other = rewritten(good, d / f"altered{number}.npz", change)
        for first, second, side in ((other, good, 'a'), (good, other, 'b')):
          code, heard, report = compared(d, first, second)
          parity, sound = report['parity'], 'b' if side == 'a' else 'a'
          self.assertEqual((code, parity['outcome'], parity['identical'], parity['values_equal'], parity['timing_available_on_both_sides']),
                           (1, 'refused', None, None, False), number)
          mine = parity['evidence'][side]
          self.assertEqual({k: mine[k] for k in UNAVAILABLE}, UNAVAILABLE, number)
          self.assertEqual(mine['timing']['available'], False, number)
          self.assert_in('the timing account is refused: ', mine['timing']['reason'], number)
          self.assertEqual({k: v for k, v in parity['timing'][side].items() if k != 'reason'}, {k: v for k,
              v in timing.unavailable('').items() if k != 'reason'}, number)
          # the other file's account is its own, and stands
          self.assertEqual((parity['timing'][sound], parity['evidence'][sound]['hold_claim']), (account, {'available': True, 'would_hold_big_model': False}),
              number)
          if side == 'a':
            self.assertEqual((report['timing']['available'], report['evidence']['hold_claim'], report['evidence']['cadence_claim']),
                             (False, UNAVAILABLE['hold_claim'], UNAVAILABLE['cadence_claim']), number)
          else:
            self.assertEqual((report['timing'], report['evidence']['hold_claim']), (account, {'available': True, 'would_hold_big_model': False}), number)
      code, heard, report = compared(d, good, good)
      self.assertEqual((code, report['parity']['outcome'], report['parity']['timing_available_on_both_sides'], report['timing']), (0, 'identical', True,
          account), heard)


class TestTwoRunsThatSayDifferentThingsOfAModelAreNotCompared(Case):
  """A pinned name is held to its pin when a run is made. A model with no pin was held to its hash alone: two runs
  whose backends gave it different checkpoints, sizes or kinds of graph were compared as one model."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(1).normal(size=(30, 1000)).astype(np.float32)
    self.outputs[:, 993:] = 0

  def run_saying(self, **said):
    run = self.helper.run_data(self.outputs.copy())
    run['backend'] = {**run['backend'], 'checkpoint': 'one/1', 'nbytes': 1000, **said}
    return run

  def test_a_stated_difference_is_a_refusal(self):
    for key, other, what in (('checkpoint', 'another/2', 'checkpoint'), ('nbytes', 1001, 'size'), ('layout', 'queued', 'kind of graph')):
      for a, b in ((self.run_saying(), self.run_saying(**{key: other})), (self.run_saying(**{key: other}), self.run_saying())):
        result = compare.parity(a, b)
        self.assertEqual((result['outcome'], result['compared'], result['frames_compared'], result['slices'], result['identical'], result['values_equal']),
                         ('refused', False, 0, {}, None, None), key)
        self.assert_in(f"the two runs give the model's {what} differently", ' '.join(result['refusals']), key)
        self.assert_in(repr(other), ' '.join(result['refusals']), key)

  def test_agreement_and_silence_are_not(self):
    same = compare.parity(self.run_saying(), self.run_saying())
    self.assertEqual((same['outcome'], same['identical']), ('identical', True))
    # a backend that does not state one of them contradicts nothing: the stand-in in this process states none
    for key in ('checkpoint', 'nbytes'):
      for silent in (None, 'absent'):
        quiet = self.run_saying()
        quiet['backend'] = {k: v for k, v in quiet['backend'].items() if k != key} if silent == 'absent' else {**quiet['backend'], key: None}
        self.assertEqual(compare.parity(self.run_saying(), quiet)['outcome'], 'identical', (key, silent))
        self.assertEqual(compare.parity(quiet, self.run_saying())['outcome'], 'identical', (key, silent))


class TestAComparisonThatWasNotMadeSaysNothingOfSameness(Case):
  """A parity that was refused carried `identical` and `values_equal`: false where nothing had been compared, and
  true where the only slices were ones that are never compared."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(1).normal(size=(30, 1000)).astype(np.float32)
    self.outputs[:, 993:] = 0

  def test_every_refusal_has_null_equality_and_no_figures(self):
    def pair(**changes):
      return self.helper.run_data(self.outputs), self.helper.run_data(self.outputs.copy(), **changes)
    hidden_only = {'hidden_state': (993, 1000)}
    refusals = {
      'nothing but the hidden state to compare': (self.helper.run_data(self.outputs, slices=hidden_only), self.helper.run_data(self.outputs.copy(),
          slices=hidden_only)),
      'nothing but the hidden state and padding': (self.helper.run_data(self.outputs, slices={**hidden_only, 'pad': (0, 2)}),
                                                   self.helper.run_data(self.outputs.copy(), slices={**hidden_only, 'pad': (0, 2)})),
      'another model': pair(model={'onnx': 'e' * 64}),
      'another layout': pair(slices={'plan': (0, 990), 'hidden_state': (993, 1000)}),
      'a run that was rejected': pair(verdict={'passed': False, 'problems': ['state check failed']}),
    }
    for what, (a, b) in refusals.items():
      for first, second in ((a, b), (b, a)):
        result = compare.parity(first, second)
        self.assertEqual((result['outcome'], result['compared'], result['passed'], result['frames_compared'], result['slices']), ('refused', False, False, 0,
            {}), what)
        self.assertIsNone(result['identical'], what)
        self.assertIsNone(result['values_equal'], what)
        self.assertEqual((result['claim'], result['disagreements'], bool(result['refusals'])), ('none: the runs were not compared', [], True), what)
    too_few = compare.parity(*pair(), warmup=25)
    self.assertEqual((too_few['outcome'], too_few['identical'], too_few['values_equal'], too_few['frames_compared']), ('refused', None, None, 0))
    # and a comparison that was made says one or the other
    same, apart = compare.parity(*pair()), compare.parity(self.helper.run_data(self.outputs), self.helper.run_data(self.outputs * 3))
    self.assertEqual((same['outcome'], same['identical'], same['values_equal']), ('identical', True, True))
    self.assertEqual((apart['outcome'], apart['identical'], apart['values_equal']), ('disagreed', False, False))


class TestARecordsArraysAreOneLengthBeforeAnyIsReadByPosition(Case):
  """The times of the frames were held to the statuses' length, the frame ids to nothing: one id short, the file was
  read past the end of its ids and the command ended in a traceback."""

  def test_an_array_that_is_short_is_a_refusal_as_either_file(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      good = made(d, 'good.npz')
      for name in ('frame_id', 'status', 'outputs', 'index', 'times'):
        for what, cut in (('one short', slice(None, -1)), ('empty', slice(0, 0)), ('one long', None)):
          def change(arrays, meta, name=name, cut=cut):
            arrays[name] = np.concatenate([arrays[name], arrays[name][-1:]]) if cut is None else arrays[name][cut]
          other = rewritten(good, d / f"{name}-{what.replace(' ', '-')}.npz", change)
          for first, second in ((other, good), (good, other)):
            code, heard, report = compared(d, first, second)   # any exception here is the failure this test is for
            self.assert_in(code, (1, 2), (name, what, heard))
            if report:
              self.assertEqual((report['parity']['outcome'], report['parity']['identical']), ('refused', None), (name, what))
              # the outputs are not what a timing account is made from: short of outputs, the file's times still hold
              self.assertEqual(report['parity']['timing_available_on_both_sides'], name == 'outputs', (name, what))
          loaded = None
          try:
            loaded = compare.load_outputs(other)
          except ValueError:
            pass
          if loaded is not None:
            self.assertTrue(compare.provenance(loaded) or compare.coverage(loaded), (name, what))
            self.assertEqual(compare.timing_account(loaded)['available'], name == 'outputs', (name, what))


if __name__ == '__main__':
  unittest.main()
