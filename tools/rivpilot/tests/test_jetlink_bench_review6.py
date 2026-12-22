"""Regressions from the twelfth review of the offline JetLink bench: results that would be written over each other
are refused before a server is asked for anything, as is a pack whose frames the stand-in is known not to take; a
parity that was measured and found apart is told from one that was never made; a frame's times are held to each
other; a file of an older format names no log whatever it has been given to say; a comparison carries both sides'
timing; the hashes the bench prints are called what they are; and a model's slices are spans of its output as they
were given. The helpers are the earlier files'."""
import dataclasses
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, compare, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, BackendError, SyntheticBackend
from tools.rivpilot.jetlink_bench.pack import Pack, PackWriter
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, RUNNER, THRESHOLDS, Case, FakeClock, whole_run_inputs
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main
from tools.rivpilot.tests.test_jetlink_bench_review4 import bench
from tools.rivpilot.tests import test_jetlink_bench_review5 as review5
from tools.rivpilot.tests.test_jetlink_bench_review5 import UNIT, as_format_5, rewritten

PINNED = unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
OTHER_SHAPE = (2, 6, 4, 4)
ASKS = review5.TestNothingIsAskedOfAServerForARequestThatCannotRun()   # for its way of counting the backends a request makes


def other_shape_pack(directory: Path, like: Pack) -> Path:
  writer = PackWriter(directory, OTHER_SHAPE)
  for i in range(30):
    writer.add(100 + i, np.zeros(OTHER_SHAPE, np.uint8), np.asarray(like.packed[0]))
  writer.close()
  return directory


def contacts(*argv: str) -> tuple[object, str, dict[str, int]]:
  """A bench through JetLink's own client against this tool's stand-in server, and what the client asked of it."""
  from tools.rivpilot.jetlink_bench import loopback
  assert JETLINK_DIR is not None
  client = backends.import_jetlink(JETLINK_DIR, 'jetlink.client').JetlinkClient
  real_hello, real_ensure, calls = client.hello, client.ensure_engine, {'hello': 0, 'ensure_engine': 0}

  def hello(self, *a, **k):
    calls['hello'] += 1
    return real_hello(self, *a, **k)

  def ensure(self, *a, **k):
    calls['ensure_engine'] += 1
    return real_ensure(self, *a, **k)
  with mock.patch.object(client, 'hello', hello), mock.patch.object(client, 'ensure_engine', ensure), loopback.LoopbackServer(JETLINK_DIR) as server:
    code, said = quiet_main('bench', '--backend', 'link', '--stand-in', '--jetlink-dir', JETLINK_DIR, '--port', str(server.port), '--rate', '0', *argv)
  return code, said, calls


class TestResultsThatWouldCollideAreRefusedBeforeAnythingIsAsked(Case):
  """--out and --save-outputs were each checked to be free, and not against each other: named as one file, the run was
  made, a server asked for an engine, the report written and the outputs then refused."""

  def collisions(self, d: Path) -> tuple[tuple[str, Path, Path, str | None], ...]:
    (d / 'real').mkdir()
    os.symlink(d / 'real', d / 'alias')
    (d / 'file').write_bytes(b'taken')
    return (('the same path', d / 'a.x', d / 'a.x', 'are the same file'),
            ('through a linked directory', d / 'real' / 'b.x', d / 'alias' / 'b.x', 'are the same file'),
            ('spelled with dot segments', d / 'c.x', d / 'real' / '..' / 'c.x', 'are the same file'),
            ('the outputs under the report', d / 'e', d / 'e' / 'o.npz', 'one result cannot be a file and the directory that holds another'),
            ('the report under the outputs', d / 'f' / 'r.json', d / 'f', 'one result cannot be a file and the directory that holds another'),
            ('far under', d / 'g', d / 'g' / 'h' / 'i' / 'o.npz', 'one result cannot be a file and the directory that holds another'),
            ('under a file that is there', d / 'ok.json', d / 'file' / 'o.npz', 'is not a directory'),
            ('apart', d / 'p.json', d / 'p.npz', None),
            ('apart, one name the start of the other', d / 'q', d / 'q.npz', None),
            ('apart, in one new directory', d / 'new' / 'r.json', d / 'new' / 'r.npz', None))

  def test_no_backend_is_made(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      places = ASKS.places(d / 'places') if (d / 'places').mkdir() is None else {}
      for what, out, save, said in self.collisions(d):
        for way in ASKS.WAYS:
          for first, second in ((out, save), (save, out)):
            code, heard, built = ASKS.attempt(places, *way, '--rate', '0', '--n', '20', '--warmup', '5', '--out', str(first), '--save-outputs', str(second))
            if said is None:
              self.assertEqual(len(built), 1, (what, way, code, heard))
            else:
              self.assertEqual(built, [], (what, way))
              self.assert_in(said, str(code), (what, way))
            self.assertFalse(out.exists() or (save.exists() and save != d / 'f'), what)

  @PINNED
  def test_the_pinned_client_sends_nothing(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      for what, out, save, said in self.collisions(d):
        code, heard, calls = contacts('--n', '20', '--warmup', '5', '--out', str(out), '--save-outputs', str(save))
        if said is None:
          self.assertEqual((code, calls, out.exists(), save.exists()), (0, {'hello': 1, 'ensure_engine': 1}, True, True), (what, heard))
          self.assertEqual(compare.provenance(compare.load_outputs(save)), [])
        else:
          self.assertEqual(calls, {'hello': 0, 'ensure_engine': 0}, what)
          self.assert_in(said, str(code), what)
          self.assertFalse(out.exists(), what)

  def test_one_path_is_checked_as_before(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      (d / 'file').write_bytes(b'taken')
      for argv, said in ((('--out', str(d / 'file')), 'exists: results are never overwritten'), (('--save-outputs', str(d / 'file')),
          'exists: results are never overwritten'),
                         (('--out', str(d / 'file' / 'r.json')), 'is not a directory')):
        code, heard, frames = bench(lambda i: 1.0, {}, '--rate', '0', '--n', '20', '--warmup', '5', *argv)
        self.assertEqual(frames, [], (argv, heard))
        self.assert_in(said, str(code), argv)


class TestAShapeTheStandInIsKnownNotToTakeIsRefusedHere(Case):
  """Whether a pack's frames are the shape a model takes was left to the backend, which alone can say for a real
  model. The stand-in's shape is this tool's own: a pack of another shape reached a server before it was refused."""

  def test_no_backend_is_made_for_the_stand_in(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      places = ASKS.places(d)
      wrong = str(other_shape_pack(d / 'other', Pack(places['@pack'])))
      message = f"the pack holds {OTHER_SHAPE} frames, the model takes {tuple(SYNTHETIC_LAYOUT.warped_shape)}"
      for way in ASKS.WAYS:
        known = way in (('--backend', 'link', '--stand-in'), ('--backend', 'synthetic'))
        code, heard, built = ASKS.attempt(places, *way, '--rate', '0', '--pack', wrong, '--warmup', '5')
        # a real model's shape is the backend's to say: the request goes on to it, as it did
        self.assertEqual(len(built), 0 if known else 1, (way, code, heard))
        if known:
          self.assertEqual(code, message, way)
        # a pack of the stand-in's shape reaches the backend whatever the way
        code, heard, built = ASKS.attempt(places, *way, '--rate', '0', '--pack', places['@pack'], '--warmup', '5')
        self.assertEqual(len(built), 1, (way, code))

  @PINNED
  def test_the_pinned_client_sends_nothing(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      places = ASKS.places(d)
      code, heard, calls = contacts('--pack', str(other_shape_pack(d / 'other', Pack(places['@pack']))), '--warmup', '5')
      self.assertEqual(calls, {'hello': 0, 'ensure_engine': 0})
      self.assert_in(f"the pack holds {OTHER_SHAPE} frames", str(code))
      code, heard, calls = contacts('--pack', places['@pack'], '--warmup', '5')
      self.assertEqual((code, calls), (0, {'hello': 1, 'ensure_engine': 1}), heard)


class TestAMeasuredDisagreementIsNotARefusal(Case):
  """Two ways of not passing were reported as one. A comparison that found a slice outside the gate, with its figures
  measured, said in its claim that the runs were not compared, as a comparison that was refused says."""

  # (what is done to the second file, outcome, exit, compared)
  CASES: tuple[tuple[str, object, str, int, bool], ...] = (
    ('nothing', lambda arrays, meta: None, 'identical', 0, True),
    ('one value moved a little', lambda arrays, meta: arrays['outputs'].__setitem__((3, 1), arrays['outputs'][3, 1] + np.float32(1e-4)), 'agreed', 0, True),
    ('a slice three times too large', lambda arrays, meta: arrays['outputs'].__setitem__((slice(None), slice(0, 24)), arrays['outputs'][:, :24] * 3),
        'disagreed', 1, True),
    ('a slice of other values', lambda arrays, meta: arrays['outputs'].__setitem__((slice(None), slice(0, 24)), arrays['outputs'][::-1, :24].copy()),
        'disagreed', 1, True),
    ('another model named', lambda arrays, meta: meta.update(model={'synthetic': 'e' * 64}), 'refused', 1, False),
    ('a frame without an answer', lambda arrays, meta: arrays['status'].__setitem__(4, 'ok') if arrays['frame_id'].__setitem__(4,
        arrays['frame_id'][5]) is None else None,
     'refused', 1, False),
    ('an older format, and a log it never named', lambda arrays, meta: (as_format_5(arrays, meta), meta['inputs'].update(logged={})), 'refused', 1, False),
  )

  def test_the_report_and_the_command_tell_them_apart(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      code, said, _ = bench(lambda i: 5.0, {}, '--rate', '20', '--n', '40', '--warmup', '5', '--save-outputs', str(d / 'a.npz'))
      self.assertEqual(code, 0, said)
      for number, (what, change, outcome, exit_code, compared) in enumerate(self.CASES):
        other = rewritten(d / 'a.npz', d / f"b{number}.npz", change)
        code, said = quiet_main('compare', str(d / 'a.npz'), '--against', str(other), '--out', str(d / f"cmp{number}.json"))
        parity = json.loads((d / f"cmp{number}.json").read_text())['parity']
        self.assertEqual((parity['outcome'], code, parity['compared']), (outcome, exit_code, compared), (what, said))
        # the invariants of the three: what was not compared has no figures, what was has all of them
        self.assertEqual(parity['problems'], parity['refusals'] + parity['disagreements'], what)
        self.assertEqual(parity['passed'], outcome in ('identical', 'agreed'), what)
        self.assertEqual(bool(parity['refusals']), outcome == 'refused', what)
        self.assertEqual(bool(parity['disagreements']), outcome == 'disagreed', what)
        self.assertEqual((parity['frames_compared'], bool(parity['slices'])), (40, True) if compared else (0, False), what)
        self.assertEqual(parity['identical'], None if outcome == 'refused' else outcome == 'identical', what)
        self.assertEqual('REJECTED:' in said, outcome == 'refused', what)
        self.assertEqual('DISAGREED: slice state disagrees' in said, outcome == 'disagreed', what)
        self.assertEqual(parity['claim'] == 'none: the runs were not compared', outcome == 'refused', what)
        if outcome == 'disagreed':
          plan = parity['slices']['state']
          self.assertFalse(plan['passed'])
          self.assertGreater(plan['max_abs_error'], 0.1 * plan['largest_value'])
          self.assert_in('disagreement measured', parity['claim'])
          self.assert_in(f"parity measured over 40 frames: state max abs error {plan['max_abs_error']:.3g} of {plan['largest_value']:.3g}", said)
          self.assertTrue(all(s['passed'] for name, s in parity['slices'].items() if name != 'state'), what)   # the rest was measured too, and agrees

  def test_too_few_frames_is_a_refusal_with_no_count_of_frames_compared(self):
    helper = base.TestCompare()
    helper.setUp()
    outputs = np.random.default_rng(4).normal(size=(30, 1000)).astype(np.float32)
    for warmup, min_frames, compared in ((0, 30, True), (0, 31, False), (25, 5, True), (26, 5, False), (30, 1, False)):
      result = compare.parity(helper.run_data(outputs), helper.run_data(outputs.copy()), warmup=warmup, min_frames=min_frames)
      self.assertEqual((result['compared'], result['outcome'], result['frames_compared'], bool(result['slices'])),
                       (True, 'identical', 30 - warmup, True) if compared else (False, 'refused', 0, False), (warmup, min_frames))


class TestAFramesTimesAgreeWithEachOther(Case):
  """Each time kept with a frame was held to be a time, and the slot to its place. They were not held to each other: a
  send could be moved, or one of a reply's two times, and the file still be read."""

  def run_of(self, rate: float, latency, faults=None, n: int = 60, origin: float = 100.0):
    clock, thresholds = FakeClock(), dataclasses.replace(THRESHOLDS, rate_hz=rate)
    clock.now = origin
    frames, _ = runner.run(SyntheticBackend(latency, faults or {}, sleep=clock.sleep), runner.SyntheticSource(SYNTHETIC_LAYOUT, n), thresholds,
                           hold_s=thresholds.lost_s, clock=clock, sleep=clock.sleep)
    return frames, thresholds

  def problems(self, frames, thresholds) -> list[str]:
    index, times = timing.to_arrays(frames)
    back = timing.from_arrays(index, np.array([f.frame_id for f in frames]), np.array([f.status for f in frames]), times)
    return timing.account_problems(json.loads(json.dumps(timing.account(frames, thresholds))), back)

  def test_what_the_loop_records_agrees_at_any_rate_and_any_origin_of_the_clock(self):
    """The times are whole microseconds kept as float seconds and milliseconds: they are compared as the microseconds
    they round to, so a period that is no whole number of them, or a clock far from zero, is no disagreement."""
    rng = np.random.default_rng(12)
    for trial in range(80):
      rate = float(rng.choice([0.0, 7.0, 10.0, 20.0, 29.97, 30.0, 59.94, 100.0, 144.0, 1000.0 / 3, 999999.0]))
      origin = float(rng.choice([0.0, 0.1 + 0.2, 100.0, 1e6 / 3, 1e7 + 1 / 3]))   # a clock that still tells microseconds apart
      latencies = rng.choice([0.001, 1 / 3, 2.0, 9.999, 10.0, 10.001, 30.0, 45.9995, 46.0, 46.0005, 60.0, 190.0], size=200)
      faults = {int(i): str(rng.choice(['missing', 'nan', 'stale'])) for i in rng.choice(50, size=int(rng.integers(0, 4)), replace=False)}
      frames, thresholds = self.run_of(rate, lambda i, latencies=latencies: float(latencies[i]), faults, origin=origin)
      self.assertEqual(self.problems(frames, thresholds), [], (trial, rate, origin))

  # (what is done to frame 7's times, what is said; None where the microseconds are the same and nothing is wrong)
  MOVES: tuple[tuple[str, dict[str, float], str | None], ...] = (
    ('the send 4 ms later', {'sent_s': 0.004}, 'frame 7 was answered at one time from its slot and at another from its send'),
    ('the send one microsecond later', {'sent_s': 1e-6}, 'frame 7 was answered at one time from its slot and at another from its send'),
    ('the send a hundredth of a microsecond later', {'sent_s': 1e-8}, None),
    ('send to reply 1 ms longer', {'latency_ms': 1.0}, 'frame 7 was answered at one time from its slot and at another from its send'),
    ('send to reply one microsecond longer', {'latency_ms': 0.001}, 'frame 7 was answered at one time from its slot and at another from its send'),
    ('send to reply a hundredth of a microsecond longer', {'latency_ms': 1e-5}, None),
    ('slot to reply one microsecond longer', {'slot_latency_ms': 0.001}, 'frame 7 was answered at one time from its slot and at another from its send'),
    ('both times to the reply 60 ms longer', {'latency_ms': 60.0, 'slot_latency_ms': 60.0}, 'frame 7 is ok and was answered'),
    ('the send one microsecond before its slot, the reply times with it', {'sent_s': -1e-6, 'slot_latency_ms': -0.001}, None),
    ('the send two microseconds before its slot, the reply times with it', {'sent_s': -2e-6, 'slot_latency_ms': -0.002},
     'frame 7 was sent -2 us from the start of its slot, outside it'),
    ('the send before its slot, the reply times with it', {'sent_s': -0.004, 'slot_latency_ms': -4.0},
        'frame 7 was sent -4000 us from the start of its slot, outside it'),
    ('the send in the next slot, the reply times with it', {'sent_s': 0.05, 'slot_latency_ms': 50.0}, 'frame 7 is ok and was answered'),
    ('a wait for no reply beside the reply', {'waited_ms': 5.0}, 'frame 7 has a time to its reply and a time waited for none'),
  )

  def test_a_time_moved_by_a_microsecond_is_seen_and_by_less_is_not(self):
    frames, thresholds = self.run_of(20.0, lambda i: 10.0)
    self.assertEqual(self.problems(frames, thresholds), [])
    for what, moves, said in self.MOVES:
      moved = list(frames)
      moved[7] = dataclasses.replace(frames[7], **{name: (getattr(frames[7], name) or 0.0) + by for name, by in moves.items()})
      # the account is the one the moved frames give: what is wrong is in the times, not in a sum that no longer matches
      problems = timing.account_problems(json.loads(json.dumps(timing.account(moved, thresholds))), moved)
      if said is None:
        self.assertEqual(problems, [], what)
      else:
        self.assertEqual(len(problems), 1, (what, problems))
        self.assert_in(said, problems[0], what)

  def test_times_that_belong_to_another_kind_of_run_or_frame(self):
    frames, thresholds = self.run_of(0.0, lambda i: 10.0)
    for what, at, change, said in (
      ('a time from a slot in an unpaced run', 7, {'slot_latency_ms': 10.0}, 'frame 7 has a time from a slot in a run that had none'),
      ('a send before the last reply', 7, {'sent_s': frames[6].sent_s}, 'frame 7 was sent before the frame before it was done with'),
    ):
      moved = list(frames)
      moved[at] = dataclasses.replace(frames[at], **change)
      problems = timing.account_problems(json.loads(json.dumps(timing.account(moved, thresholds))), moved)
      self.assert_in(said, ' '.join(problems), what)
    paced, at_20 = self.run_of(20.0, lambda i: 10.0)
    moved = list(paced)
    moved[7] = dataclasses.replace(paced[7], slot_latency_ms=None)
    self.assert_in('frame 7 was answered and has no time for it', ' '.join(timing.account_problems(json.loads(json.dumps(timing.account(paced, at_20))),
        moved)))

  def test_a_saved_file_with_such_times_is_not_compared(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      code, said, _ = bench(lambda i: 5.0, {}, '--rate', '20', '--n', '40', '--warmup', '5', '--save-outputs', str(d / 'a.npz'))
      self.assertEqual(code, 0, said)
      for number, (what, change, heard) in enumerate((
        ('a send moved', lambda arrays, meta: arrays['times'].__setitem__((7, 1), arrays['times'][7, 1] + 0.004),
            'at one time from its slot and at another from its send'),
        ('a reply lengthened', lambda arrays, meta: arrays['times'].__setitem__((7, 2), arrays['times'][7, 2] + 1.0),
            'at one time from its slot and at another from its send'),
        ('a send before its slot', lambda arrays, meta: arrays['times'].__setitem__((7, slice(1, 4, 2)), arrays['times'][7, 1:4:2] - (0.004, 4.0)),
            'outside it'),
        ('a frame sent when a later one was', lambda arrays, meta: arrays['times'].__setitem__((7, 1), arrays['times'][20, 1]), 'outside it'),
      )):
        edited = rewritten(d / 'a.npz', d / f"e{number}.npz", change)
        for argv in ((str(edited), '--against', str(d / 'a.npz')), (str(d / 'a.npz'), '--against', str(edited))):
          out = d / f"cmp{number}{argv[0] == str(edited)}.json"
          code, said = quiet_main('compare', *argv, '--out', str(out))
          parity = json.loads(out.read_text())['parity']
          self.assertEqual((code, parity['outcome'], parity['frames_compared']), (1, 'refused', 0), what)
          self.assert_in(heard, said, what)


class TestAnOlderFormatNamesNoLogWhateverItHasBeenGivenToSay(Case):
  """A format 5 file was refused a comparison with a log because it named none. The test was of the field, not of the
  format: the field added to such a file, it was bound, compared, and reported as evidence."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(9).normal(size=(30, 1000)).astype(np.float32)
    self.outputs[:, 993:] = 0

  def test_a_log_added_to_a_format_5_file_binds_nothing(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      pack = self.helper.logged_pack(d / 'pack', self.outputs)
      run = self.helper.run_data(self.outputs, inputs=whole_run_inputs(pack, 30))
      new = compare.save_outputs(d / 'new.npz', self.outputs, list(run['frame_id']), list(run['status']), UNIT, run['backend'], run['inputs'], run['model'],
                                 RUNNER, 30, 'throughput', run['verdict'], run['verification'])
      real = dict(run['inputs']['logged'])
      for number, logged in enumerate((real, {**real, 'recorded_at_build': False}, {'sha256': real['sha256'], 'arrays_sha256': real['arrays_sha256']}, {},
          None)):
        old = rewritten(new, d / f"old{number}.npz", lambda arrays, meta, logged=logged: (as_format_5(arrays, meta), meta['inputs'].update(logged=logged)))
        loaded = compare.load_outputs(old)
        self.assertEqual(compare.provenance(loaded), ['the run: a log named in a format that names none'], logged)
        claim = compare.evidence(loaded)['logged_binding']
        self.assertEqual((claim['available'], claim['logged_sha256'], claim['arrays_sha256']), (False, None, None), logged)
        binding = compare.logged_binding(loaded, pack)
        self.assertEqual((binding['bound'], binding['run_logged_sha256']), (False, None), logged)
        self.assert_in('outputs written before format 6 do not', binding['problem'])
        out = d / f"old{number}.json"
        code, said = quiet_main('compare', str(old), '--pack', str(pack.directory), '--against', str(new), '--warmup', '5', '--out', str(out))
        report = json.loads(out.read_text())
        self.assertEqual((code, report['versus_logged']['valid'], report['versus_logged']['frames_compared'], report['parity']['outcome']), (1, False, 0,
            'refused'), said)
        self.assertEqual(report['evidence']['logged_binding']['available'], False)
        self.assertNotIn('requested_acceleration', report['versus_logged'])
        self.assert_in('a log named in a format that names none', said)
      # the same file as it was written then, with no such field, is what it was: read for parity, bound to no log
      plain = rewritten(new, d / 'plain.npz', as_format_5)
      code, said = quiet_main('compare', str(plain), '--against', str(new), '--out', str(d / 'plain.json'))
      self.assertEqual((code, json.loads((d / 'plain.json').read_text())['parity']['outcome']), (0, 'identical'), said)
      # and the field binds in the format that has it
      self.assertEqual(compare.logged_binding(compare.load_outputs(new), pack)['bound'], True)


class TestAComparisonCarriesBothSidesTiming(Case):
  """The comparison's report carried the first file's timing account and nothing of the second's: the cadence one side
  kept could be read as the comparison's."""

  def test_each_sides_account_is_its_own(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      for tag, latency in (('kept', lambda i: 5.0), ('late', lambda i: 48.0 if i == 10 else 5.0)):
        code, said, _ = bench(latency, {}, '--rate', '20', '--n', '40', '--warmup', '5', '--save-outputs', str(d / f"{tag}.npz"))
        self.assertEqual(code, 0, said)
      rewritten(d / "kept.npz", d / "old.npz", as_format_5)
      accounts = {name: compare.load_outputs(d / f"{name}.npz")['timing'] for name in ('kept', 'late', 'old')}
      self.assertEqual([accounts[name]['would_hold_big_model'] for name in ('kept', 'late', 'old')], [True, False, None])
      for first, second in (('kept', 'late'), ('late', 'kept'), ('kept', 'old'), ('old', 'kept'), ('old', 'old'), ('late', 'late')):
        out = d / f"{first}-{second}.json"
        code, said = quiet_main('compare', str(d / f"{first}.npz"), '--against', str(d / f"{second}.npz"), '--out', str(out))
        report = json.loads(out.read_text())
        parity = report['parity']
        self.assertEqual((code, parity['outcome']), (0, 'identical'), said)
        self.assertEqual((report['timing'], parity['timing']['a'], parity['timing']['b']), (accounts[first], accounts[first], accounts[second]))
        self.assertEqual(parity['timing_available_on_both_sides'], 'old' not in (first, second))
        for side, name in (('a', first), ('b', second)):
          self.assertEqual(parity['evidence'][side]['hold_claim'], {'available': name != 'old', 'would_hold_big_model': accounts[name]['would_hold_big_model']})
          self.assertEqual(parity['evidence'][side]['timing']['available'], name != 'old')
        self.assertEqual('note: timing unavailable: outputs format 5 keeps no times of its frames' in said, first == 'old')
        self.assertEqual('note: timing of the outputs compared against unavailable: outputs format 5 keeps no times of its frames' in said, second == 'old')

  def test_a_side_whose_timing_is_incomplete_is_no_side(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      code, said, _ = bench(lambda i: 5.0, {}, '--rate', '20', '--n', '40', '--warmup', '5', '--save-outputs', str(d / 'a.npz'))
      for number, change in enumerate((lambda arrays, meta: meta['timing'].pop('handovers'), lambda arrays, meta: meta['timing'].pop('cadence'),
                                       lambda arrays, meta: meta['timing'].update(available=None), lambda arrays, meta: meta.pop('timing'))):
        other = rewritten(d / 'a.npz', d / f"b{number}.npz", change)
        for argv in ((str(d / 'a.npz'), '--against', str(other)), (str(other), '--against', str(d / 'a.npz'))):
          code, said = quiet_main('compare', *argv)
          self.assert_in(code, (1, 2), (number, said))


class TestTheHashesTheBenchPrintsAreCalledWhatTheyAre(Case):
  """The bench printed the identity of the whole pack as 'frames and inputs sent'. What was sent has an identity of its
  own, and is the pack's only when all of the pack was asked for and sent."""

  def test_source_asked_for_and_sent(self):
    helper = base.TestCompare()
    helper.setUp()
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      pack = helper.logged_pack(d / 'pack', np.zeros((30, 1000), np.float32))
      # (the request, the latency, are the source and what was asked for the same, are what was asked for and what was sent)
      for number, (argv, latency, whole, sent_all) in enumerate(((('--rate', '0'), lambda i: 5.0, True, True), (('--rate', '0', '--n', '12'), lambda i: 5.0,
          False, True),
                                                                 (('--rate', '20'), lambda i: 120.0 if i == 8 else 5.0, True, False))):
        code, said, frames = bench(latency, {}, *argv, '--pack', str(pack.directory), '--warmup', '5', '--out', str(d / f"r{number}.json"))
        inputs = json.loads((d / f"r{number}.json").read_text())['inputs']
        self.assert_in(code, (0, 1), argv)
        asked = len(frames) if '--n' in argv else 30
        line = next(line for line in said.splitlines() if line.startswith('pack: '))
        self.assertEqual(line, f"pack: source {inputs['source_sha256'][:16]} (30 frames); asked for {inputs['sha256'][:16]} ({asked} frames); "
                               + f"sent {inputs['sent_sha256'][:16]} ({inputs['frames_sent']} frames)", argv)
        self.assertEqual((inputs['source_sha256'], inputs['source_frames']), (pack.identity_sha256, 30), argv)
        # the pack's own identity and the identity of its frames as a set are made differently, and are never the same hash
        self.assertNotEqual(inputs['source_sha256'], inputs['sha256'], argv)
        self.assertEqual(inputs['sha256'] == runner.set_identity('pack', pack.warped_shape, runner.frame_digests(pack, 30), range(30)), whole, argv)
        self.assertEqual((inputs['sent_sha256'] == inputs['sha256'], inputs['frames_sent'] == asked), (sent_all, sent_all), argv)
        self.assertNotIn('frames and inputs sent', said)
        self.assert_in(f"the log beside the source: {pack.logged_sha256[:16]} (arrays {pack.meta['arrays_sha256'][:16]})", said)


class TestAModelsSlicesAreSpansOfItsOutputAsGiven(Case):
  """A spec's slices went through slice.indices(), which makes a span inside the output of whatever it is given: an end
  past the output brought back to it, a negative bound counted from the end, a step dropped. The check that a slice
  is a span of the output was made of the result, which always is."""

  def spec(self, **slices):
    return types.SimpleNamespace(warped_shape=SYNTHETIC_LAYOUT.warped_shape, packed_nelem=12, output_nelem=64, hidden_range=(48, 64), output_slices=slices)

  def test_bounds_are_held_as_they_were_given(self):
    # (the slice, the span it is, or None where it is none)
    for given, span in ((slice(0, 32), (0, 32)), (slice(16, 64), (16, 64)), (slice(None, 32), (0, 32)), (slice(16, None), (16, 64)), (slice(None, None), (0,
        64)),
                        (slice(0, 32, 1), (0, 32)), (slice(63, 64), (63, 64)), (slice(np.int64(0), 32), None),
                        (slice(0, 65), None), (slice(0, 2000), None), (slice(-10, None), None), (slice(-64, 32), None), (slice(0, -1), None), (slice(0, 32,
                            2), None),
                        (slice(32, 0, -1), None), (slice(40, 32), None), (slice(5, 5), None), (slice(64, None), None), (slice(0.0, 32), None), (slice(False,
                            True), None),
                        (slice('0', '32'), None), ((0, 32), None), ([0, 32], None), (None, None)):
      if span is None:
        with self.assertRaisesRegex(BackendError, 'not a span inside the 64 values of its output', msg=repr(given)):
          backends.layout_from_spec(self.spec(plan=given, hidden_state=slice(48, 64)), 'x')
      else:
        self.assertEqual(backends.layout_from_spec(self.spec(plan=given), 'x').output_slices, {'plan': span}, given)
    for slices in ({}, None, [('plan', slice(0, 32))]):
      with self.assertRaisesRegex(BackendError, 'names no output slices'):
        backends._resolve_slices(slices, 64)
    with self.assertRaisesRegex(BackendError, 'not a span inside'):
      backends._resolve_slices({7: slice(0, 32)}, 64)

  def test_the_pinned_models_slices_are_spans_as_they_are(self):
    # the widths and places the pinned models' own layouts give their slices
    self.assertEqual(backends._resolve_slices({'plan': slice(917, 1907), 'action': slice(2062, 2066), 'hidden_state': slice(2066, 2578), 'pad': slice(2578,
        2580)}, 2580),
                     {'plan': (917, 1907), 'action': (2062, 2066), 'hidden_state': (2066, 2578), 'pad': (2578, 2580)})
    self.assertEqual(backends._resolve_slices({'hidden_state': slice(1064, 1576), 'plan': slice(1576, 2566)}, 2576), {'hidden_state': (1064, 1576),
        'plan': (1576, 2566)})

  @PINNED
  def test_a_server_whose_slices_are_no_spans_is_refused(self):
    """Through the link: the stand-in server's own spec, with one bound moved past the output, is no layout."""
    from tools.rivpilot.jetlink_bench import loopback
    assert JETLINK_DIR is not None
    for given in (slice(0, 2000), slice(-16, None), slice(0, 32, 2)):
      with mock.patch.object(backends, 'layout_from_spec', lambda spec, name, given=given, real=backends.layout_from_spec:
                             real(dataclasses.replace(spec, output_slices={**spec.output_slices, 'plan': given}),
                                 name)), loopback.LoopbackServer(JETLINK_DIR) as server:
        code, said = quiet_main('bench', '--backend', 'link', '--stand-in', '--jetlink-dir', JETLINK_DIR, '--port', str(server.port), '--rate', '0', '--n',
            '20',
                                '--warmup', '5')
      self.assertEqual(code, 2, given)
      self.assert_in('not a span inside the 64 values of its output', said, given)


if __name__ == '__main__':
  unittest.main()
