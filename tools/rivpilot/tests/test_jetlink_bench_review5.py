"""Regressions from the eleventh review of the offline JetLink bench: nothing is asked of a server for a request
that could be refused here, a run's times are kept with its outputs and its cadence and handovers are worked out
again from them wherever the file is read, an older outputs file is read for parity and says what it cannot show, a
run made from a pack is bound to that pack's log and compared with no other, and a hold that would be ignored, a
run nobody could wait for and a slice of a width no known layout has are refused. Positive and negative cases go
through the command line and the files it writes. The helpers are test_jetlink_bench's."""
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, runner, timing
from tools.rivpilot.jetlink_bench import pack as pack_module
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, Layout, SyntheticBackend
from tools.rivpilot.jetlink_bench.pack import Pack, PackWriter
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, RUNNER, THRESHOLDS, Case, FakeClock, whole_run_inputs
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main
from tools.rivpilot.tests.test_jetlink_bench_review4 import bench

OK, LATE, SKIPPED = timing.OK, timing.LATE, timing.SKIPPED
PINNED = unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
UNIT = Layout(name='unit', warped_shape=SYNTHETIC_LAYOUT.warped_shape, packed_nelem=12, output_nelem=1000, hidden_range=(993, 1000),
              output_slices={'plan': (0, 990), 'lead_prob': (990, 993), 'hidden_state': (993, 1000)})


def rewritten(source: Path, target: Path, change) -> Path:
  """A copy of an outputs file with `change(arrays, meta)` applied: what an edit, or an older revision, would have left."""
  with np.load(source) as data:
    arrays = {key: data[key] for key in data.files if key != 'meta'}
    meta = json.loads(str(data['meta']))
  change(arrays, meta)
  np.savez_compressed(target, meta=json.dumps(meta), **arrays)
  return target


def as_format_5(arrays: dict, meta: dict) -> None:
  """What the last revision wrote: no times, no account of them, no log named."""
  meta['format'] = 5
  meta.pop('timing', None)
  meta['inputs'].pop('logged', None)
  arrays.pop('index', None)
  arrays.pop('times', None)


class TestNothingIsAskedOfAServerForARequestThatCannotRun(Case):
  """The backend was made before the pack was opened and before --n, --warmup and --state-check were held to each
  other: a link was dialed, an engine asked for and a model file offered, for a run that was then refused here."""

  # (the request, what refuses it)
  REFUSED: tuple[tuple[tuple[str, ...], str], ...] = (
    (('--n', '5', '--warmup', '10'), '--warmup 10 leaves none of the 5 frames to time'),
    (('--n', '5', '--warmup', '5'), '--warmup 5 leaves none of the 5 frames to time'),
    (('--pack', '@nothing'), 'cannot use the pack'),
    (('--pack', '@pack', '--n', '31'), '--n 31 is more than the 30 frames there are'),
    (('--pack', '@pack', '--warmup', '30'), '--warmup 30 leaves none of the 30 frames to time'),
    (('--pack', '@pack', '--warmup', '5', '--state-check', '31'), '--state-check 31: it needs at least 2 frames and the source has 30'),
    (('--pack', '@gapped', '--warmup', '5'), 'the pack is not one continuous stretch'),
    (('--pack', '@edited', '--warmup', '5'), 'cannot use the pack'),
    (('--n', '20', '--warmup', '5', '--state-check', '1'), '--state-check 1: it needs at least 2 frames'),
    (('--n', '20', '--warmup', '5', '--state-check', '21'), '--state-check 21: it needs at least 2 frames and the source has 20'),
    (('--n', '50', '--warmup', '5', '--rate', '1e-9'), 'more than the 86400 s the longest paced run may take'),
    (('--n', '20', '--warmup', '5', '--out', '@taken'), 'exists: results are never overwritten'),
  )
  WAYS = (('--backend', 'link', '--model', 'springbok'), ('--backend', 'link', '--allow-unpinned', '--onnx', '@file'),
          ('--backend', 'link', '--allow-unpinned', '--sha256', 'a' * 64, '--nbytes', '1000'), ('--backend', 'link', '--stand-in'),
          ('--backend', 'reference', '--allow-unpinned', '--onnx', '@file'), ('--backend', 'synthetic'))

  def places(self, directory: Path) -> dict[str, str]:
    helper = base.TestCompare()
    helper.setUp()
    outputs = np.random.default_rng(1).normal(size=(30, 1000)).astype(np.float32)
    pack = helper.logged_pack(directory / 'whole', outputs)
    gapped = PackWriter(directory / 'gapped', SYNTHETIC_LAYOUT.warped_shape)
    for i in (0, 1, 2, 11, 10, 9):   # frame ids that go backward: not one drive in order
      gapped.add(500 + i, np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), np.asarray(pack.packed[0]))
    gapped.close()
    edited = helper.logged_pack(directory / 'edited', outputs).directory
    (edited / 'frames.u8').write_bytes(bytes(len((edited / 'frames.u8').read_bytes())).replace(b'\0', b'\1', 1))
    (directory / 'file.onnx').write_bytes(b'not a model')
    return {'@nothing': str(directory / 'no-such-pack'), '@pack': str(pack.directory), '@gapped': str(directory / 'gapped'), '@edited': str(edited),
            '@file': str(directory / 'file.onnx'), '@taken': str(directory / 'file.onnx')}

  def attempt(self, places: dict[str, str], *argv: str) -> tuple[Any, str, list[str]]:
    built: list[str] = []

    def make(kind):
      def made(*args, **kwargs):
        built.append(kind)
        raise backends.BackendError('made, which is as far as this test goes')
      return made
    with mock.patch.object(cli, 'SplitReferenceBackend', make('split')), mock.patch.object(cli, 'ReferenceBackend', make('reference')), \
         mock.patch.object(cli, 'LinkBackend', make('link')), mock.patch.object(cli, 'SyntheticBackend', make('synthetic')), \
         mock.patch.object(cli.pins, 'verify_checkout', lambda *a, **k: 'c' * 40):
      code, said = quiet_main('bench', '--jetlink-dir', places['@file'], *(places.get(a, a) for a in argv))
    return code, said, built

  def test_every_way_of_running_refuses_before_a_backend_is_made(self):
    with tempfile.TemporaryDirectory() as directory:
      places = self.places(Path(directory))
      for request, said in self.REFUSED:
        for way in self.WAYS:
          rate = () if '--rate' in request else ('--rate', '0')
          code, heard, built = self.attempt(places, *way, *rate, *request)
          self.assertEqual(built, [], (way, request, code))
          self.assert_in(said, str(code) + heard, (way, request))

  def test_a_request_that_can_run_reaches_its_backend(self):
    with tempfile.TemporaryDirectory() as directory:
      places = self.places(Path(directory))
      for way in self.WAYS:
        for request in (('--n', '20', '--warmup', '5'), ('--pack', '@pack', '--warmup', '5'), ('--pack', '@pack', '--n', '30', '--warmup', '29'),
                        ('--n', '20', '--warmup', '5', '--state-check', '20')):
          code, heard, built = self.attempt(places, *way, '--rate', '0', *request)
          self.assertEqual((code, len(built)), (2, 1), (way, request, heard))
          self.assert_in('cannot start: made, which is as far as this test goes', heard)

  @PINNED
  def test_the_pinned_client_sends_nothing_at_all(self):
    """The same through JetLink's own client against a server: not a hello, not a request for an engine."""
    from tools.rivpilot.jetlink_bench import loopback
    assert JETLINK_DIR is not None
    client = backends.import_jetlink(JETLINK_DIR, 'jetlink.client').JetlinkClient
    real_hello, real_ensure = client.hello, client.ensure_engine
    with tempfile.TemporaryDirectory() as directory:
      places = self.places(Path(directory))
      for way in self.WAYS[:4]:
        for request, said in (*self.REFUSED, ((('--n', '20', '--warmup', '5')), None)):
          calls = {'hello': 0, 'ensure_engine': 0}

          def hello(self, *a, calls=calls, **k):
            calls['hello'] += 1
            return real_hello(self, *a, **k)

          def ensure(self, *a, calls=calls, **k):
            calls['ensure_engine'] += 1
            return real_ensure(self, *a, **k)
          # for the ways that ask for a real model the stand-in's hello names a real backend, so that the bench goes on
          named = loopback.STAND_IN_BACKEND if '--stand-in' in way else 'coreml'
          with mock.patch.object(loopback, 'STAND_IN_BACKEND', named), mock.patch.object(client, 'hello', hello), \
               mock.patch.object(client, 'ensure_engine', ensure), loopback.LoopbackServer(JETLINK_DIR) as server:
            rate = () if '--rate' in request else ('--rate', '0')
            argv = [places.get(a, a) for a in (*way, *rate, *request)]
            code, heard = quiet_main('bench', '--jetlink-dir', JETLINK_DIR, '--port', str(server.port), *argv)
          if said is None:
            # the request that can run does reach the server; one that offers a file that is no model is refused here first
            reached = 0 if '@file' in way else 1
            self.assertEqual(calls, {'hello': reached, 'ensure_engine': reached}, way)
          else:
            self.assertEqual(calls, {'hello': 0, 'ensure_engine': 0}, (way, request))
            self.assert_in(said, str(code) + heard, (way, request))


class TestARunsTimesAreKeptWithItsOutputs(Case):
  """An outputs file kept each frame's status and the verdict, and nothing of when: a run that missed every slot of
  the cadence it was asked for, or that a comma would have handed back from, was in the file a cadence run that
  passed. The times are now in the file, with the account they give, and the account is worked out again from them."""
  # (what, the latency by order sent, the bench's arguments, cadence kept, the handovers, would a comma have held the big model)
  RUNS: tuple[tuple[str, Any, tuple[str, ...], bool | None, list | None, bool | None], ...] = (
    ('every slot missed at 100 Hz', lambda i: 10.001, ('--rate', '100'), False, None, None),
    ('kept at 100 Hz', lambda i: 9.0, ('--rate', '100'), True, None, None),
    ('one late proving frame at 20 Hz', lambda i: 48.0 if i == 10 else 10.0, ('--rate', '20'), True, [(10, 'proving', 11)], False),
    ('kept at 20 Hz', lambda i: 10.0, ('--rate', '20'), True, [], True),
    ('a slow first reply and a late frame after it', lambda i: 190.0 if i == 0 else 47.0 if i == 30 else 10.0, ('--rate', '20'), False, [], True),
    ('unpaced', lambda i: 5.0, ('--rate', '0'), None, None, None),
  )

  def made(self, directory: Path, tag: str, latency, argv: tuple[str, ...]) -> tuple[dict, Path]:
    code, said, _ = bench(latency, {}, *argv, '--n', '60', '--warmup', '5', '--out', str(directory / f"{tag}.json"),
                          '--save-outputs', str(directory / f"{tag}.npz"))
    self.assertEqual(code, 0, said)
    return json.loads((directory / f"{tag}.json").read_text()), directory / f"{tag}.npz"

  def test_the_account_goes_from_the_run_to_the_file_to_the_comparison(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      for number, (what, latency, argv, kept, events, holds) in enumerate(self.RUNS):
        report, path = self.made(d, f"a{number}", latency, argv)
        _, other = self.made(d, f"b{number}", latency, argv)
        run = compare.load_outputs(path)
        account = run['timing']
        self.assertEqual((run['format'], account['available'], account['rate_hz']), (6, True, float(argv[1])), what)
        self.assertEqual(account, report['timing_account'], what)                       # the file says what the report says
        self.assertEqual(account['cadence'], report['summary']['cadence'], what)
        self.assertEqual((account['cadence_kept'], account['would_hold_big_model']), (kept, holds), what)
        self.assertEqual(account['cadence_kept'], report['verdict']['cadence_kept'], what)
        seen = None if account['handovers'] is None else [(e['index'], e['rule'], e['frame_of_model']) for e in account['handovers']]
        self.assertEqual(seen, events, what)
        if events is not None:
          self.assertEqual(account['handovers'], report['summary']['handovers'], what)
        # worked out again from the times in the file alone
        frames = timing.from_arrays(run['frame_index'], run['frame_id'], run['status'], run['frame_times'])
        again = timing.account(frames, timing.Thresholds(**account['thresholds']))
        self.assertEqual(json.loads(json.dumps(again)), account, what)
        self.assertEqual(compare.provenance(run), [], what)
        # and carried by the comparison, with what it can be evidence of
        code, said = quiet_main('compare', str(path), '--against', str(other), '--out', str(d / f"cmp{number}.json"))
        whole = SKIPPED not in set(run['status'])     # a run that skipped slots does not stand for its inputs, and is not compared: it still says its times
        self.assertEqual(code, 0 if whole else 1, said)
        compared = json.loads((d / f"cmp{number}.json").read_text())
        self.assertEqual(compared['timing'], account, what)
        paced = float(argv[1]) > 0
        self.assertEqual(compared['evidence']['timing'], {'available': True, 'reason': None}, what)
        self.assertEqual(compared['evidence']['cadence_claim'], {'available': paced, 'cadence_kept': kept}, what)
        self.assertEqual(compared['evidence']['hold_claim'], {'available': argv[1] == '20', 'would_hold_big_model': holds}, what)
        self.assertEqual(compared['parity']['evidence']['b'], compared['evidence'], what)
        self.assertEqual(compared['parity']['passed'], whole, what)

  # (what was done to the file, the change, what is said)
  EDITS: tuple[tuple[str, Any, str], ...] = (
    ('the account says the cadence was kept', lambda arrays, meta: meta['timing'].update(cadence_kept=True),
     'the timing account is not what its frames give: cadence_kept differ'),
    ('the misses are taken out of the account', lambda arrays, meta: meta['timing']['cadence'].update(missed=0, kept=60, replies_after_their_slot=0),
     'the timing account is not what its frames give: cadence differ'),
    ('the rate in the account is another', lambda arrays, meta: meta['timing'].update(rate_hz=20.0), 'does not agree with itself on its rate'),
    ('the thresholds give another rate', lambda arrays, meta: (meta['timing']['thresholds'].update(rate_hz=50.0), meta['timing'].update(rate_hz=50.0)),
     'was not due when its slot at 50 Hz is'),
    ('every reply is made to have come in time for its slot', lambda arrays, meta: arrays['times'].__setitem__((slice(None), 3), 9.0),
     'was answered at one time from its slot and at another from its send'),
    ('a reply is made late and still called ok', lambda arrays, meta: arrays['times'].__setitem__((7, 3), 47.0),
     'frame 7 is ok and was answered 47.0 ms from its slot'),
    ('a time is not a number', lambda arrays, meta: arrays['times'].__setitem__((7, 1), np.inf), 'frame 7 has a time that is not a time'),
    ('an answered frame has no time', lambda arrays, meta: arrays['times'].__setitem__((7, 2), np.nan), 'frame 7 was answered and has no time for it'),
    ('the frames are out of order', lambda arrays, meta: arrays['index'].__setitem__(slice(0, 2), (1, 0)), 'not in the order of the run'),
    ('the times are of another type', lambda arrays, meta: arrays.update(times=arrays['times'].astype(np.float32)), "not one row of this tool's columns"),
    ('the times are short a row', lambda arrays, meta: arrays.update(times=arrays['times'][:-1]), "not one row of this tool's columns"),
    ('the thresholds are missing', lambda arrays, meta: meta['timing'].pop('thresholds'), 'does not give the thresholds it was judged by'),
    ('the account is called unavailable, the times left in', lambda arrays, meta: meta.update(timing=timing.unavailable('lost')),
     'a timing account and the times of the frames go together'),
    ('the times are taken out', lambda arrays, meta: (arrays.pop('times'), arrays.pop('index')), 'a timing account and the times of the frames go together'),
    ('the account and the times are both taken out',
     lambda arrays, meta: (arrays.pop('times'), arrays.pop('index'), meta.update(timing=timing.unavailable('lost'))),
     'a cadence run without the account of its times'),
    ('the account is neither one nor none', lambda arrays, meta: (arrays.pop('times'), arrays.pop('index'), meta.update(timing={'cadence_kept': True})),
     'neither an account nor a statement that there is none'),
    ('a cadence run is called a throughput run', lambda arrays, meta: meta.update(mode='throughput'),
     'calls the run throughput and its timing account gives a rate of 100 Hz'),
  )

  def test_a_file_whose_account_is_not_what_its_times_give_is_not_compared(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      _, good = self.made(d, 'good', lambda i: 10.001, ('--rate', '100'))
      for number, (what, change, said) in enumerate(self.EDITS):
        edited = rewritten(good, d / f"edited{number}.npz", change)
        for argv in ((str(edited), '--against', str(good)), (str(good), '--against', str(edited))):
          code, heard = quiet_main('compare', *argv, '--out', str(d / f"cmp{number}{argv[0] == str(good)}.json"))
          self.assert_in(code, (1, 2), what)
          self.assert_in(said, heard, what)
          report = d / f"cmp{number}{argv[0] == str(good)}.json"
          if report.exists():
            parity = json.loads(report.read_text())['parity']
            self.assertEqual((parity['passed'], parity['frames_compared']), (False, 0), what)

  def test_a_cadence_run_is_not_written_without_its_times(self):
    clock = FakeClock()
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 20)
    frames, outputs = runner.run(SyntheticBackend(lambda i: 10.0, sleep=clock.sleep), source, THRESHOLDS, hold_s=THRESHOLDS.lost_s, clock=clock,
                                 sleep=clock.sleep, keep_outputs=True)
    assert outputs is not None
    args: tuple[Any, ...] = ([f.frame_id for f in frames], [f.status for f in frames], SYNTHETIC_LAYOUT, dict(base.STAND_IN_INFO), whole_run_inputs(source, 20),
                   {'synthetic': backends.SYNTHETIC_SHA256}, dict(RUNNER), 20)
    rest: tuple[Any, ...] = ({'passed': True, 'problems': []}, compare.STAND_IN)
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      with self.assertRaisesRegex(ValueError, 'a cadence run without the account of its times'):
        compare.save_outputs(d / 'bare.npz', outputs, *args, 'cadence', *rest)
      with self.assertRaisesRegex(ValueError, 'written with the thresholds they were judged by, or not at all'):
        compare.save_outputs(d / 'half.npz', outputs, *args, 'cadence', *rest, frames=frames)
      with self.assertRaisesRegex(ValueError, 'are not the frames whose outputs are'):
        compare.save_outputs(d / 'others.npz', outputs, *args, 'cadence', *rest, frames=frames[::-1], thresholds=THRESHOLDS)
      with self.assertRaisesRegex(ValueError, 'calls the run throughput and its timing account gives a rate of 20 Hz'):
        compare.save_outputs(d / 'miscalled.npz', outputs, *args, 'throughput', *rest, frames=frames, thresholds=THRESHOLDS)
      self.assertEqual(list(d.iterdir()), [])
      compare.save_outputs(d / 'whole.npz', outputs, *args, 'cadence', *rest, frames=frames, thresholds=THRESHOLDS)
      self.assertEqual(compare.provenance(compare.load_outputs(d / 'whole.npz')), [])
      # a throughput run written without times says that it has none, and claims nothing that needs them
      compare.save_outputs(d / 'untimed.npz', outputs, *args, 'throughput', *rest)
      untimed = compare.load_outputs(d / 'untimed.npz')
      self.assertEqual(compare.provenance(untimed), [])
      self.assertEqual(untimed['timing'], timing.unavailable('the record was written without the times of its frames'))
      self.assertEqual(compare.evidence(untimed)['cadence_claim'], {'available': False, 'cadence_kept': None})

  def test_any_run_gives_the_same_account_from_its_arrays_as_from_its_frames(self):
    rng = np.random.default_rng(8)
    for trial in range(60):
      rate = float(rng.choice([0.0, 10.0, 20.0, 20.0, 30.0, 100.0]))
      latencies = rng.choice([2.0, 9.0, 12.0, 30.0, 47.0, 60.0, 120.0, 190.0], size=120)
      faults = {int(i): str(rng.choice(['missing', 'nan', 'stale'])) for i in rng.choice(50, size=int(rng.integers(0, 4)), replace=False)}
      clock, thresholds = FakeClock(), dataclasses.replace(THRESHOLDS, rate_hz=rate)
      frames, _ = runner.run(SyntheticBackend(lambda i, latencies=latencies: float(latencies[i]), faults, sleep=clock.sleep),
                             runner.SyntheticSource(SYNTHETIC_LAYOUT, 50), thresholds, hold_s=thresholds.lost_s, clock=clock, sleep=clock.sleep)
      account = json.loads(json.dumps(timing.account(frames, thresholds)))
      index, times = timing.to_arrays(frames)
      back = timing.from_arrays(index, np.array([f.frame_id for f in frames]), np.array([f.status for f in frames]), times)
      self.assertEqual(timing.account_problems(account, back), [], (trial, rate))
      self.assertEqual(json.loads(json.dumps(timing.account(back, thresholds))), account, (trial, rate))
      if thresholds.comma_cadence:
        self.assertEqual(timing.handovers(back, thresholds), timing.handovers(frames, thresholds), trial)
      summary = timing.summarize(frames, thresholds, warmup=0)
      self.assertEqual((account['cadence'], account['would_hold_big_model']), (json.loads(json.dumps(summary['cadence'])), summary['would_hold_big_model']))


class TestAnOlderOutputsFileSaysWhatItCannotShow(Case):
  """Files of the last format are evidence of their outputs and are still read for that. They kept no times and named
  no log: every claim that needs either is there in the comparison's report, as unavailable, and none is made."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(9).normal(size=(30, 1000)).astype(np.float32)
    self.outputs[:, 993:] = 0

  def saved(self, directory: Path, name: str, pack: Pack, mode: str = 'throughput') -> Path:
    run = self.helper.run_data(self.outputs, inputs=whole_run_inputs(pack, 30))
    frames = [timing.Frame(i, int(run['frame_id'][i]), OK, i * 0.05, i * 0.05, 10.0, slot_latency_ms=10.0 if mode == 'cadence' else None) for i in range(30)]
    thresholds = dataclasses.replace(THRESHOLDS, rate_hz=20.0 if mode == 'cadence' else 0.0)
    return compare.save_outputs(directory / name, self.outputs, list(run['frame_id']), list(run['status']), UNIT, run['backend'], run['inputs'], run['model'],
                                RUNNER, 30, mode, run['verdict'], run['verification'], frames=frames, thresholds=thresholds)

  def test_parity_is_still_read_and_the_rest_is_null(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      pack = self.helper.logged_pack(d / 'pack', self.outputs)
      for mode in ('throughput', 'cadence'):
        new = self.saved(d, f"new-{mode}.npz", pack, mode)
        old = rewritten(new, d / f"old-{mode}.npz", as_format_5)
        loaded = compare.load_outputs(old)
        self.assertEqual((loaded['format'], loaded['mode']), (5, mode))
        self.assertEqual(loaded['timing'], timing.unavailable('outputs format 5 keeps no times of its frames'))
        self.assertEqual(compare.provenance(loaded), [])
        code, said = quiet_main('compare', str(old), '--against', str(new), '--out', str(d / f"cmp-{mode}.json"))
        self.assertEqual(code, 0, said)
        self.assert_in('note: timing unavailable: outputs format 5 keeps no times of its frames', said)
        self.assert_in('note: logged binding unavailable: the record does not name the log its pack held when the run was made', said)
        report = json.loads((d / f"cmp-{mode}.json").read_text())
        self.assertTrue(report['parity']['passed'])
        self.assertTrue(report['parity']['identical'])
        mine = report['evidence']
        self.assertEqual((mine['outputs_format'], mine['current_format']), (5, 6))
        self.assertEqual(mine['timing'], {'available': False, 'reason': 'outputs format 5 keeps no times of its frames'})
        self.assertEqual(mine['cadence_claim'], {'available': False, 'cadence_kept': None})
        self.assertEqual(mine['hold_claim'], {'available': False, 'would_hold_big_model': None})
        self.assertEqual((mine['logged_binding']['available'], mine['logged_binding']['logged_sha256']), (False, None))
        self.assertEqual({key: report['timing'][key] for key in ('available', 'rate_hz', 'cadence', 'cadence_kept', 'handovers', 'would_hold_big_model')},
                         {'available': False, 'rate_hz': None, 'cadence': None, 'cadence_kept': None, 'handovers': None, 'would_hold_big_model': None})
        theirs = report['parity']['evidence']['b']
        self.assertEqual((theirs['outputs_format'], theirs['timing']['available'], theirs['logged_binding']['available']), (6, True, True))
        self.assertEqual(theirs['cadence_claim'], {'available': mode == 'cadence', 'cadence_kept': True if mode == 'cadence' else None})

  def test_it_is_not_compared_with_a_log_as_evidence(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      pack = self.helper.logged_pack(d / 'pack', self.outputs)
      new = self.saved(d, 'new.npz', pack)
      old = rewritten(new, d / 'old.npz', as_format_5)
      code, said = quiet_main('compare', str(new), '--pack', str(pack.directory), '--warmup', '5', '--out', str(d / 'new.json'))
      self.assertEqual(code, 0, said)
      code, said = quiet_main('compare', str(old), '--pack', str(pack.directory), '--warmup', '5', '--out', str(d / 'old.json'))
      self.assertEqual(code, 1, said)
      self.assert_in('REJECTED: the run does not record which log its pack held when it was made (outputs written before format 6 do not)', said)
      report = json.loads((d / 'old.json').read_text())['versus_logged']
      self.assertEqual((report['valid'], report['frames_compared'], report['logged_binding']['bound']), (False, 0, False))
      self.assertEqual((report['logged_binding']['run_logged_sha256'], report['logged_binding']['pack_logged_sha256']), (None, pack.logged_sha256))
      self.assertNotIn('requested_acceleration', report)

  def test_other_formats_are_not_read(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      pack = self.helper.logged_pack(d / 'pack', self.outputs)
      new = self.saved(d, 'new.npz', pack)
      for number in (4, 7, None, '6', 6.5):
        other = rewritten(new, d / f"format{number}.npz",
                          lambda arrays, meta, number=number: meta.update(format=number) if number is not None else meta.pop('format'))
        with self.assertRaisesRegex(ValueError, 'this tool reads 5 and 6'):
          compare.load_outputs(other)
        code, said = quiet_main('compare', str(other), '--against', str(new))
        self.assertEqual(code, 2, said)


class TestALogIsBoundToTheRunMadeBesideIt(Case):
  """A pack's identity is what a backend is sent. Two packs with the same frames and inputs and different logs had the
  same identity, and a run made from one was compared with the other's log as if it were its own."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    self.outputs[:, 993:] = 0

  def with_another_log(self, pack: Pack, directory: Path, shift: float = 0.5) -> Pack:
    writer = PackWriter(directory, SYNTHETIC_LAYOUT.warped_shape)
    for i in range(pack.n):
      logged = {k: (v[i] + np.float32(shift) if k in ('acceleration', 'desired_acceleration') else v[i]) for k, v in pack.logged.items()}
      writer.add(int(pack.frame_id[i]), np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), np.asarray(pack.packed[i]), logged)
    writer.close()
    return Pack(directory, verify=True)

  def test_two_packs_that_differ_only_in_their_logs_are_not_interchangeable(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      a = self.helper.logged_pack(d / 'a', self.outputs)
      b = self.with_another_log(a, d / 'b')
      self.assertEqual((a.identity(), a.meta['frames_sha256']), (b.identity(), b.meta['frames_sha256']))      # what is sent is the same
      self.assertNotEqual(a.logged_sha256, b.logged_sha256)                                                    # what was logged is not
      self.assertEqual((a.meta['logged_sha256'], a.logged_recorded), (a.logged_sha256, True))
      runs = {}
      for name, pack in (('a', a), ('b', b)):
        run = self.helper.run_data(self.outputs, inputs=whole_run_inputs(pack, 30))
        self.assertEqual(run['inputs']['logged'], pack.logged_identity())
        runs[name] = compare.save_outputs(d / f"run-{name}.npz", self.outputs, list(run['frame_id']), list(run['status']), UNIT, run['backend'], run['inputs'],
                                          run['model'], RUNNER, 30, 'throughput', run['verdict'], run['verification'])
      for made_on in 'ab':
        for compared_with, pack in (('a', a), ('b', b)):
          out = d / f"{made_on}-vs-{compared_with}.json"
          code, said = quiet_main('compare', str(runs[made_on]), '--pack', str(pack.directory), '--warmup', '5', '--out', str(out))
          report = json.loads(out.read_text())['versus_logged']
          binding = report['logged_binding']
          made_beside = a if made_on == 'a' else b
          self.assertEqual((binding['run_logged_sha256'], binding['run_arrays_sha256']), (made_beside.logged_sha256, made_beside.meta['arrays_sha256']))
          self.assertEqual((binding['pack_logged_sha256'], binding['pack_arrays_sha256']), (pack.logged_sha256, pack.meta['arrays_sha256']))
          if made_on == compared_with:
            self.assertEqual((code, report['valid'], binding['bound'], report['problems']), (0, True, True, []), said)
            self.assert_in(f"the log compared with: {pack.logged_sha256[:16]} (arrays {pack.meta['arrays_sha256'][:16]}), the one the run", said)
            self.assertEqual(report['frames_compared'], 25)
          else:
            self.assertEqual((code, report['valid'], binding['bound'], report['frames_compared']), (1, False, False, 0), said)
            self.assert_in("the pack's log is not the one the run was made beside", report['problems'][0])
            self.assertNotIn('plan_acceleration_x', report)                    # no figure is given against a log that is not the run's
      # parity of the two runs is unaffected: they answer the same frames
      self.assertTrue(compare.parity(compare.load_outputs(runs['a']), compare.load_outputs(runs['b']))['passed'])

  def test_the_bench_binds_the_log_when_the_run_is_made(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      pack = self.helper.logged_pack(d / 'a', self.outputs)
      code, said, _ = bench(lambda i: 5.0, {}, '--rate', '0', '--pack', str(pack.directory), '--warmup', '5', '--out', str(d / 'run.json'),
                            '--save-outputs', str(d / 'run.npz'))
      self.assertEqual(code, 0, said)
      self.assert_in(f"pack: source {pack.identity_sha256[:16]} (30 frames); asked for ", said)
      self.assert_in(f"the log beside the source: {pack.logged_sha256[:16]} (arrays {pack.meta['arrays_sha256'][:16]})", said)
      report, run = json.loads((d / 'run.json').read_text()), compare.load_outputs(d / 'run.npz')
      for inputs in (report['inputs'], run['inputs']):
        self.assertEqual(inputs['logged'], {'sha256': pack.logged_sha256, 'arrays_sha256': pack.meta['arrays_sha256'], 'fields': sorted(pack.logged),
                                           'recorded_at_build': True})
        self.assertEqual(inputs['source_sha256'], pack.identity_sha256)
      self.assertEqual(compare.logged_binding(run, pack)['bound'], True)
      self.assertEqual(compare.logged_binding(run, self.with_another_log(pack, d / 'b'))['bound'], False)
      self.assertEqual(compare.evidence(run)['logged_binding'], {'available': True, 'reason': None, 'logged_sha256': pack.logged_sha256,
                                                                'arrays_sha256': pack.meta['arrays_sha256']})
      # a run on made-up frames has no log, and says why
      code, said, _ = bench(lambda i: 5.0, {}, '--rate', '0', '--n', '20', '--warmup', '5', '--save-outputs', str(d / 'synthetic.npz'))
      self.assertEqual(compare.evidence(compare.load_outputs(d / 'synthetic.npz'))['logged_binding']['reason'], 'the run was not made from a pack')

  def test_the_identity_of_a_log_is_every_field_by_name_type_shape_and_bytes(self):
    logged = {'velocity': np.arange(12, dtype=np.float32).reshape(3, 4), 'desired_acceleration': np.array([0.1, np.nan, 0.3], np.float32)}
    same = pack_module.logged_sha256(logged)
    self.assertEqual(pack_module.logged_sha256(dict(reversed(list(logged.items())))), same)            # the order the fields were added in is nothing
    self.assertEqual(pack_module.logged_sha256({k: v.copy() for k, v in logged.items()}), same)
    others = {
      'a value': {**logged, 'velocity': logged['velocity'] + np.float32(1e-6)},
      'the sign of a zero': {**logged, 'velocity': np.where(logged['velocity'] == 0, np.float32(-0.0), logged['velocity'])},
      'where a value is absent': {**logged, 'desired_acceleration': np.array([np.nan, 0.1, 0.3], np.float32)},
      'the type': {**logged, 'velocity': logged['velocity'].astype(np.float64)},
      'the shape': {**logged, 'velocity': logged['velocity'].reshape(4, 3)},
      'a name': {'speed': logged['velocity'], 'desired_acceleration': logged['desired_acceleration']},
      'a field more': {**logged, 'lead_prob': np.zeros(3, np.float32)},
      'a field fewer': {'velocity': logged['velocity']},
      'values moved between fields': {'velocity': logged['velocity'].reshape(-1)[:9].reshape(3, 3),
                                      'desired_acceleration': np.append(logged['velocity'].reshape(-1)[9:], logged['desired_acceleration'])},
    }
    for what, other in others.items():
      self.assertNotEqual(pack_module.logged_sha256(other), same, what)

  def test_a_pack_is_held_to_the_identity_it_records_for_its_log(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      pack = self.helper.logged_pack(d / 'a', self.outputs)
      meta_path = pack.directory / 'pack.json'
      meta = json.loads(meta_path.read_text())
      # a pack made before the log had an identity of its own: opened, its log identified from arrays its own hash covers, and said so
      meta_path.chmod(0o600)
      meta_path.write_text(json.dumps({k: v for k, v in meta.items() if k != 'logged_sha256'}))
      older = Pack(pack.directory, verify=True)
      self.assertEqual((older.logged_sha256, older.logged_recorded), (pack.logged_sha256, False))
      self.assertEqual(older.logged_identity()['recorded_at_build'], False)
      run = self.helper.run_data(self.outputs, inputs=whole_run_inputs(older, 30))
      result = compare.versus_logged(run, older, warmup=5)
      self.assertEqual((result['valid'], result['logged_binding']['bound'], result['logged_binding']['pack_recorded_at_build']), (True, True, False))
      # a recorded identity that is not the log's
      meta_path.write_text(json.dumps({**meta, 'logged_sha256': 'f' * 64}))
      with self.assertRaisesRegex(ValueError, 'the logged values do not match the identity recorded for them in pack.json'):
        Pack(pack.directory)
      code, said = quiet_main('bench', '--backend', 'synthetic', '--rate', '0', '--pack', str(pack.directory), '--warmup', '5')
      self.assert_in('cannot use the pack', str(code) + said)

  def test_a_binding_that_is_not_two_hashes_binds_nothing(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory), self.outputs)
      good = whole_run_inputs(pack, 30)
      for logged in (None, {}, 'the log', {'sha256': pack.logged_sha256}, {'arrays_sha256': pack.meta['arrays_sha256']},
                     {'sha256': pack.logged_sha256[:40], 'arrays_sha256': pack.meta['arrays_sha256']}, {'sha256': True, 'arrays_sha256': None}):
        result = compare.versus_logged(self.helper.run_data(self.outputs, inputs={**good, 'logged': logged}), pack, warmup=5)
        self.assertEqual((result['valid'], result['logged_binding']['bound'], result['frames_compared']), (False, False, 0), logged)
        self.assert_in('does not record which log its pack held', ' '.join(result['problems']), logged)
      for wrong in ({'sha256': 'f' * 64}, {'arrays_sha256': 'f' * 64}):
        result = compare.versus_logged(self.helper.run_data(self.outputs, inputs={**good, 'logged': {**good['logged'], **wrong}}), pack, warmup=5)
        self.assertEqual((result['valid'], result['logged_binding']['bound']), (False, False), wrong)
        self.assert_in("the pack's log is not the one the run was made beside", ' '.join(result['problems']), wrong)


class TestWhatWouldBeIgnoredOrNeverEndOrIsAmbiguousIsRefused(Case):
  def test_a_paced_run_is_one_that_ends(self):
    day = timing.MAX_RUN_S
    self.assertEqual(day, 86400.0)
    # (rate, frames, refused)
    for rate, frames, refused in ((20.0, 1200, False), (20.0, 1_728_000, False), (20.0, 1_728_001, True), (1.0, 86400, False), (1.0, 86401, True),
                                  (0.001, 86, False), (0.001, 87, True), (1e-9, 1, True), (1e-9, 50, True), (1e6, 1000, False), (0.0, 10 ** 12, False)):
      problem = dataclasses.replace(THRESHOLDS, rate_hz=rate).problem(frames)
      self.assertEqual(problem is not None, refused, (rate, frames, problem))
      if refused:
        self.assert_in('more than the 86400 s the longest paced run may take', str(problem))
    # the earlier refusals are what they were
    self.assert_in('no usable frame period', str(dataclasses.replace(THRESHOLDS, rate_hz=1e-309).problem(5)))
    self.assert_in('under a microsecond', str(dataclasses.replace(THRESHOLDS, rate_hz=1000000.5).problem(5)))
    for argv, said in ((('--rate', '1e-9', '--n', '50'), 'more than the 86400 s'), (('--rate', '0.001', '--n', '87'), 'more than the 86400 s'),
                       (('--rate', '1e-309', '--n', '50'), 'no usable frame period')):
      code, heard, frames = bench(lambda i: 1.0, {}, *argv, '--warmup', '5')
      self.assertEqual(frames, [], argv)
      self.assert_in(said, str(code) + heard, argv)
    code, heard, frames = bench(lambda i: 1.0, {}, '--rate', '0.001', '--n', '86', '--warmup', '5')    # the longest that is allowed runs, on the test's clock
    self.assertEqual((code, len(frames)), (0, 86), heard)

  def test_a_recorded_rate_that_is_no_pace_is_no_account(self):
    frames = [timing.Frame(i, 1000 + i, OK, i * 0.05, i * 0.05, 10.0, slot_latency_ms=10.0) for i in range(20)]
    account = json.loads(json.dumps(timing.account(frames, THRESHOLDS)))
    self.assertEqual(timing.account_problems(account, frames), [])
    for rate in (1e-9, 1e-309, 1e7, -20.0, float('nan'), True, '20'):
      edited = {**account, 'rate_hz': rate, 'thresholds': {**account['thresholds'], 'rate_hz': rate}}
      self.assertEqual(len(timing.account_problems(edited, frames)), 1, rate)

  def test_a_hold_is_refused_where_nothing_waits(self):
    with tempfile.TemporaryDirectory() as directory:
      file = Path(directory) / 'file.onnx'
      file.write_bytes(b'not a model')
      for way in (('--backend', 'reference', '--allow-unpinned', '--onnx', str(file)),
                  ('--backend', 'reference', '--allow-unpinned', '--vision', str(file), '--policy', str(file))):
        with mock.patch.object(cli, 'ReferenceBackend', side_effect=AssertionError('built')), mock.patch.object(cli, 'SplitReferenceBackend',
                                                                                                             side_effect=AssertionError('built')):
          code, said = quiet_main('bench', *way, '--jetlink-dir', directory, '--rate', '0', '--n', '20', '--warmup', '5', '--hold', '0.5')
        self.assert_in('--hold is for a backend that can be waited on (link, synthetic)', str(code))
        self.assert_in('here it would not be used', str(code))
    # where it is used it is used: a wait shorter than the reply is a timeout
    code, said, frames = bench(lambda i: 30.0, {}, '--rate', '0', '--n', '20', '--warmup', '5', '--hold', '0.01')
    self.assertEqual((code, {f.status for f in frames}), (1, {timing.MISSING}), said)
    code, said, frames = bench(lambda i: 30.0, {}, '--rate', '0', '--n', '20', '--warmup', '5', '--hold', '0.5')
    self.assertEqual((code, {f.status for f in frames}), (0, {OK}), said)

  # (slices, refused with)
  WIDTHS: tuple[tuple[dict[str, tuple[int, int]], str | None], ...] = (
    ({'plan': (0, 495)}, None), ({'plan': (0, 990)}, None), ({'plan': (3, 498)}, None),
    ({'plan': (0, 990), 'action': (990, 992)}, None), ({'plan': (0, 495), 'action': (495, 499)}, None),
    ({'plan': (0, 496)}, "the layout's plan slice holds 496 values: a plan is 495, or 990 with its deviations"),
    ({'plan': (0, 500)}, "the layout's plan slice holds 500 values: a plan is 495, or 990 with its deviations"),
    ({'plan': (0, 989)}, "the layout's plan slice holds 989 values"), ({'plan': (0, 991)}, "the layout's plan slice holds 991 values"),
    ({'plan': (0, 990), 'action': (990, 993)}, "the layout's action slice holds 3 values: an action is 2, or 4 with its deviations"),
    ({'plan': (0, 495), 'action': (495, 500)}, "the layout's action slice holds 5 values"),
    ({'plan': (0, 494)}, "the layout's plan slice holds 494 values, a plan is 495"),
  )

  def test_a_slice_that_is_read_has_a_width_a_known_layout_has(self):
    helper = base.TestCompare()
    helper.setUp()
    outputs = np.random.default_rng(3).normal(size=(30, 1000)).astype(np.float32)
    for slices, said in self.WIDTHS:
      run = helper.run_data(outputs, slices={**slices, 'hidden_state': (993, 1000)})
      problems = compare.provenance(run)
      self.assertEqual(bool(problems), said is not None, (slices, problems))
      parity = compare.parity(run, dict(run))
      self.assertEqual(parity['passed'], said is None, slices)
      if said:
        self.assert_in(said, ' '.join(problems), slices)
        with self.assertRaises(ValueError):
          compare.plan(outputs, slices) if 'plan slice' in said else compare.requested_acceleration(run, np.full(30, 0.5, np.float32))

  def test_the_pinned_models_layouts_are_what_they_were(self):
    # the widths and places the pinned models' own layouts give their slices: a plan and its deviations, an action and its
    for width, hidden, slices in ((2580, (2066, 2578), {'plan': (917, 1907), 'action': (2062, 2066), 'hidden_state': (2066, 2578)}),
                                  (2576, (1064, 1576), {'plan': (1576, 2566), 'hidden_state': (1064, 1576)})):
      self.assertEqual(compare._layout_problems({'output_nelem': width, 'hidden_range': hidden, 'slices': slices}), [], slices)
    self.assertEqual(compare.WIDTHS, {'plan': (495, 990), 'action': (2, 4)})


if __name__ == '__main__':
  unittest.main()
