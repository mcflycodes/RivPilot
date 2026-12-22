import ast
import contextlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, private, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, Backend, BackendError, ReferenceBackend, Reply, SyntheticBackend
from tools.rivpilot.jetlink_bench.backends import SyntheticModel, zero_hidden
from tools.rivpilot.jetlink_bench.pack import Pack, PackWriter, continuity
from tools.rivpilot.jetlink_bench.segment import accel_from_plan, lateral_timing, warp_frame, warp_plane

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / 'tools' / 'rivpilot' / 'jetlink_bench'
# the pinned JetLink checkout, for the tests that drive its real client over a socket; they skip without it
JETLINK_DIR = os.environ.get('JETLINK_DIR')
THRESHOLDS = timing.Thresholds()


class FakeClock:
  """A clock that only moves when something sleeps, so a paced run takes no time and gives the same numbers every time."""

  def __init__(self):
    self.now = 100.0

  def __call__(self) -> float:
    return self.now

  def sleep(self, seconds: float) -> None:
    self.now += max(seconds, 0.0)


def paced(latency_ms=lambda index: 30.0, faults=None, n=200, hold_s=THRESHOLDS.lost_s, **kwargs):
  """A paced run of the synthetic backend on the fake clock. Latencies and faults are keyed by the order frames are sent in."""
  clock = FakeClock()
  backend = SyntheticBackend(latency_ms, faults, sleep=clock.sleep)
  source = runner.SyntheticSource(SYNTHETIC_LAYOUT, n)
  frames, outputs = runner.run(backend, source, THRESHOLDS, hold_s=hold_s, clock=clock, sleep=clock.sleep, **kwargs)
  return frames, outputs


class Case(unittest.TestCase):
  def assert_in(self, member, container, msg=None) -> None:
    if member not in container:
      self.fail(msg or f"{member!r} not found in {container!r}")


def statuses(frames) -> list[str]:
  return [f.status for f in frames]


def strict_json(text: str):
  """Parse as strict JSON: NaN and Infinity, which Python writes and other parsers reject, fail here too."""
  def refuse(token):
    raise ValueError(f"{token} is not JSON")
  return json.loads(text, parse_constant=refuse)


def git(directory: Path, *args: str) -> str:
  return subprocess.run(['git', '-C', str(directory), '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false',
                         *args], check=True, capture_output=True, text=True).stdout.strip()


@contextlib.contextmanager
def no_jetlink_loaded():
  """Run with no `jetlink` module imported, and put back afterwards whatever was."""
  def loaded():
    return {name: module for name, module in sys.modules.items() if name == 'jetlink' or name.startswith('jetlink.')}
  saved = loaded()
  for name in saved:
    del sys.modules[name]
  try:
    yield
  finally:
    for name in loaded():
      del sys.modules[name]
    sys.modules.update(saved)


class TestPins(Case):
  def test_pins_are_whole_identities(self):
    pinned = pins.load()
    self.assertRegex(pinned['jetlink']['commit'], r'^[0-9a-f]{40}$')
    self.assertRegex(pinned['model_index']['commit'], r'^[0-9a-f]{40}$')
    self.assertEqual(pinned['jetlink']['protocol'], 3)
    for asset in pinned['jetlink']['release_assets'].values():
      self.assertRegex(asset['sha256'], r'^[0-9a-f]{64}$')
    for key in ('lebowski', 'fairy-tale-v1.1', 'springbok'):
      entry = pins.model(key, pinned)
      self.assertEqual(entry['role'], 'big')
      self.assertRegex(entry['ref'], r'^[0-9a-f]{40}$')
    for key in ('cheddar', 'gwm-v9'):
      self.assertEqual(pins.model(key, pinned)['role'], 'baseline')
    for entry in pinned['models'].values():
      for part in entry['files'].values():
        self.assertRegex(part['sha256'], r'^[0-9a-f]{64}$')
        self.assertGreater(part['nbytes'], 0)
    with self.assertRaisesRegex(pins.PinError, 'no pinned model'):
      pins.model('nope', pinned)

  def test_thresholds_come_from_the_pins(self):
    self.assertEqual(timing.Thresholds.from_pins(pins.load()), timing.Thresholds(20, 50.0, 46.0, 5, 20, 10.0, 0.2))

  def test_a_file_is_held_to_its_hash_and_size(self):
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / 'model.onnx'
      path.write_bytes(b'weights')
      sha256, nbytes = pins.sha256_file(path)
      fake = {'models': {'m': {'files': {'onnx': {'sha256': sha256, 'nbytes': nbytes}}}}}
      self.assertEqual(pins.verify_model('m', {'onnx': path}, fake), {'onnx': (sha256, nbytes)})
      path.write_bytes(b'weightz')
      with self.assertRaisesRegex(pins.PinError, 'not the pinned'):
        pins.verify_model('m', {'onnx': path}, fake)
      with self.assertRaisesRegex(pins.PinError, 'is made of'):
        pins.verify_model('m', {'vision': path}, fake)
      with self.assertRaisesRegex(pins.PinError, 'not a readable JetLink checkout'):
        pins.verify_checkout(Path(directory) / 'missing')


class TestUpstreamCheckout(Case):
  """JetLink is imported only from a verified checkout at the pinned commit, and the module's origin is checked."""

  def checkout(self, directory: Path, version: str = '9.9.9') -> tuple[Path, dict]:
    root = directory / 'upstream'
    (root / 'jetlink').mkdir(parents=True)
    (root / 'jetlink' / '__init__.py').write_text(f"__version__ = '{version}'\n")
    (root / 'jetlink' / 'protocol.py').write_text('VERSION = 3\n')
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-q', '-m', 'pin')
    return root, {'jetlink': {'commit': git(root, 'rev-parse', 'HEAD'), 'tag': 'v9.9.9', 'version': '9.9.9', 'protocol': 3}}

  def test_a_verified_checkout_is_imported_from_its_own_files(self):
    with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
      root, pinned = self.checkout(Path(directory))
      module = backends.import_jetlink(root, 'jetlink.protocol', pinned)
      self.assertEqual(module.VERSION, 3)
      self.assert_in(root.resolve() / 'jetlink', Path(module.__file__).resolve().parents)
      self.assertNotIn(str(root.resolve()), sys.path)

  def test_no_directory_is_refused_even_when_a_jetlink_is_importable(self):
    with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
      root, _pinned = self.checkout(Path(directory))
      sys.path.insert(0, str(root))
      try:
        with self.assertRaisesRegex(BackendError, 'never imported from anywhere else'):
          backends.import_jetlink(None)
        with self.assertRaisesRegex(BackendError, 'never imported from anywhere else'):
          from tools.rivpilot.jetlink_bench.loopback import LoopbackServer
          LoopbackServer(None)
      finally:
        sys.path.remove(str(root))
      self.assertNotIn('jetlink', sys.modules)

  def test_a_checkout_off_the_pin_changed_or_added_to_is_refused(self):
    with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
      root, pinned = self.checkout(Path(directory))
      other = {'jetlink': {**pinned['jetlink'], 'commit': '0' * 40}}
      with self.assertRaisesRegex(BackendError, 'is at .* the pin is 000000000000'):
        backends.import_jetlink(root, 'jetlink', other)
      (root / 'jetlink' / 'protocol.py').write_text('VERSION = 4\n')
      with self.assertRaisesRegex(BackendError, 'not the pinned ones'):
        backends.import_jetlink(root, 'jetlink.protocol', pinned)
      git(root, 'checkout', '-q', '--', '.')
      (root / 'jetlink' / 'extra.py').write_text('X = 1\n')
      with self.assertRaisesRegex(BackendError, 'not the pinned ones'):
        backends.import_jetlink(root, 'jetlink', pinned)
      (root / 'jetlink' / 'extra.py').unlink()
      # an ignored file is still a file Python would import
      (root / '.git' / 'info' / 'exclude').write_text('planted.py\n')
      (root / 'jetlink' / 'planted.py').write_text('X = 1\n')
      with self.assertRaisesRegex(BackendError, 'not the pinned ones'):
        backends.import_jetlink(root, 'jetlink', pinned)
      self.assertNotIn('jetlink', sys.modules)
      # a subdirectory of some other repository is not a checkout
      with self.assertRaisesRegex(BackendError, 'not the top of a JetLink checkout'):
        backends.import_jetlink(root / 'jetlink', 'jetlink', pinned)

  def test_a_jetlink_already_loaded_from_elsewhere_is_refused(self):
    with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
      root, pinned = self.checkout(Path(directory))
      elsewhere = Path(directory) / 'elsewhere' / 'jetlink'
      elsewhere.mkdir(parents=True)
      (elsewhere / '__init__.py').write_text("__version__ = '9.9.9'\n")
      sys.path.insert(0, str(elsewhere.parent))
      try:
        __import__('jetlink')
      finally:
        sys.path.remove(str(elsewhere.parent))
      with self.assertRaisesRegex(BackendError, 'not from the pinned checkout'):
        backends.import_jetlink(root, 'jetlink', pinned)

  def test_the_version_and_protocol_must_be_the_pinned_ones(self):
    with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
      root, pinned = self.checkout(Path(directory), version='1.0.0')
      with self.assertRaisesRegex(BackendError, 'version 1.0.0, the pin is 9.9.9'):
        backends.import_jetlink(root, 'jetlink', pinned)
    with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
      root, pinned = self.checkout(Path(directory))
      protocol = backends.import_jetlink(root, 'jetlink.protocol', pinned)
      with self.assertRaisesRegex(BackendError, 'protocol 3, the pin is 4'):
        backends._pinned_protocol(protocol, {'jetlink': {'protocol': 4}})

  def test_the_command_line_needs_the_checkout(self):
    with self.assertRaisesRegex(SystemExit, '--jetlink-dir is needed'):
      cli.main(['bench', '--backend', 'link', '--model', 'springbok'])
    with self.assertRaisesRegex(SystemExit, '--jetlink-dir is needed'):
      cli.main(['bench', '--backend', 'reference', '--model', 'cheddar', '--onnx', 'x.onnx'])


class TestTiming(Case):
  def test_classify(self):
    self.assertEqual(timing.classify(30.0, 30.0, 7, 7, False, False, THRESHOLDS)[0], timing.OK)
    self.assertEqual(timing.classify(46.0, 46.0, 7, 7, False, False, THRESHOLDS)[0], timing.OK)
    self.assertEqual(timing.classify(46.1, 46.1, 7, 7, False, False, THRESHOLDS)[0], timing.LATE)
    # the deadline runs from the slot: 30 ms of work on a frame sent 20 ms late has missed it
    self.assertEqual(timing.classify(30.0, 50.0, 7, 7, False, False, THRESHOLDS)[0], timing.LATE)
    self.assertEqual(timing.classify(400.0, None, 7, 7, False, False, timing.Thresholds(rate_hz=0.0))[0], timing.OK)   # unpaced: no deadline
    with self.assertRaises(ValueError):
      timing.classify(30.0, None, 7, 7, False, False, THRESHOLDS)
    self.assertEqual(timing.classify(None, None, None, 7, False, False, THRESHOLDS)[0], timing.MISSING)
    self.assertEqual(timing.classify(30.0, 30.0, 6, 7, False, False, THRESHOLDS), (timing.STALE, 'reply is for frame 6'))
    self.assertEqual(timing.classify(30.0, 30.0, 7, 7, False, True, THRESHOLDS)[0], timing.STALE)
    self.assertEqual(timing.classify(30.0, 30.0, 7, 7, True, False, THRESHOLDS)[0], timing.NOT_FINITE)

  def frames(self, held: set[int], n: int, status: str = timing.LATE) -> list[timing.Frame]:
    return [timing.Frame(i, i, status if i in held else timing.OK, i * 0.05, i * 0.05, 48.0 if i in held else 30.0,
                         slot_latency_ms=48.0 if i in held else 30.0) for i in range(n)]

  def test_handover_rules(self):
    self.assertEqual(timing.handovers(self.frames({10, 11, 12, 13}, 100), THRESHOLDS), [])
    self.assertEqual(timing.handovers(self.frames({10, 11, 12, 13, 14}, 100), THRESHOLDS), [{'index': 14, 'frame_id': 14, 'reason': 'behind'}])
    # twenty held frames inside ten seconds, never five in a row, are tolerated; the twenty-first is not
    spread = set(range(0, 160, 8))
    self.assertEqual(len(spread), 20)
    self.assertEqual(timing.handovers(self.frames(spread, 200), THRESHOLDS), [])
    self.assertEqual(timing.handovers(self.frames(spread | {164}, 200), THRESHOLDS), [{'index': 164, 'frame_id': 164, 'reason': 'behind'}])
    # the same twenty-one spread over more than ten seconds are tolerated
    self.assertEqual(timing.handovers(self.frames(set(range(0, 21 * 12, 12)), 300), THRESHOLDS), [])

  def missing(self, waited_ms: float | None) -> list[timing.Frame]:
    frames = self.frames({50}, 100, timing.MISSING)
    frames[50].latency_ms = frames[50].slot_latency_ms = None
    frames[50].waited_ms = waited_ms
    return frames

  def test_a_lost_link_is_the_client_deadline_not_any_timeout(self):
    lost = [{'index': 50, 'frame_id': 50, 'reason': 'lost'}]
    self.assertEqual(timing.handovers(self.missing(200.0), THRESHOLDS), lost)
    self.assertEqual(timing.handovers(self.missing(None), THRESHOLDS), lost)     # how long is unknown: not assumed short
    # a bench that stopped waiting after 100 ms has timed out; the frame is held, the link is not lost
    short = self.missing(100.0)
    self.assertEqual(timing.handovers(short, THRESHOLDS), [])
    summary = timing.summarize(short, THRESHOLDS)
    self.assertEqual((summary['timeouts_short_of_lost_link'], summary['lost_link_frames'], summary['missed_deadlines']), (1, 0, 1))
    self.assertEqual(timing.summarize(self.missing(200.0), THRESHOLDS)['lost_link_frames'], 1)
    # five short timeouts in a row are still a host that is behind
    behind = self.frames({10, 11, 12, 13, 14}, 40, timing.MISSING)
    for frame in behind[10:15]:
      frame.latency_ms, frame.slot_latency_ms, frame.waited_ms = None, None, 46.0
    self.assertEqual([e['reason'] for e in timing.handovers(behind, THRESHOLDS)], ['behind'])
    # a reply that did come, but after the lost-link time, is a lost link; a failed link always is
    slow = self.frames({50}, 100)
    slow[50].latency_ms = slow[50].slot_latency_ms = 250.0
    self.assertEqual(timing.handovers(slow, THRESHOLDS), lost)
    failed = self.frames({50}, 100, timing.ERROR)
    self.assertEqual(timing.handovers(failed, THRESHOLDS), lost)

  def test_summary(self):
    frames = self.frames({20, 40}, 110)
    summary = timing.summarize(frames, THRESHOLDS, warmup=10)
    self.assertEqual(summary['mode'], 'cadence')
    self.assertEqual(summary['counts'][timing.OK], 108)
    self.assertEqual(summary['missed_deadlines'], 2)
    self.assertEqual(summary['latency_ms']['n'], 100)
    self.assertEqual(summary['latency_ms']['max'], 48.0)
    self.assertEqual(summary['latency_ms']['p50'], 30.0)
    self.assertEqual(summary['over_budget'], 0)
    self.assertEqual(summary['over_late_threshold'], 2)
    self.assertTrue(summary['would_hold_big_model'])
    strict_json(private.dumps(summary))

  def test_an_unpaced_run_is_throughput_and_reports_no_deadline_numbers(self):
    frames = self.frames(set(), 50)
    for frame in frames:
      frame.latency_ms, frame.slot_latency_ms = 400.0, None
    summary = timing.summarize(frames, timing.Thresholds(rate_hz=0.0))
    self.assertEqual(summary['mode'], 'throughput')
    self.assert_in('no deadline is tested', summary['measures'])
    for key in ('missed_deadlines', 'over_budget', 'over_late_threshold', 'lost_link_frames', 'would_hold_big_model', 'slot_to_reply_ms', 'send_slip_ms'):
      self.assertIsNone(summary[key], key)
    self.assertEqual((summary['handovers'], summary['counts'][timing.LATE], summary['latency_ms']['p50']), ([], 0, 400.0))


class TestPacedRun(Case):
  def test_a_host_that_keeps_up(self):
    frames, _ = paced()
    self.assertEqual(statuses(frames), [timing.OK] * 200)
    self.assertTrue(all(abs(f.latency_ms - 30.0) < 1e-6 and abs(f.slot_latency_ms - 30.0) < 1e-6 for f in frames))
    self.assertTrue(all(abs(f.sent_s - f.slot_s) < 1e-9 for f in frames))
    self.assertAlmostEqual(frames[-1].slot_s, 199 * 0.05)
    summary = timing.summarize(frames, THRESHOLDS)
    self.assertEqual(summary['missed_deadlines'], 0)
    self.assertEqual(summary['handovers'], [])
    self.assertTrue(runner.verdict(frames, 200, THRESHOLDS, require_hold=True)['passed'])

  def test_runs_are_reproducible(self):
    first, second = paced(n=40, keep_outputs=True), paced(n=40, keep_outputs=True)
    np.testing.assert_array_equal(first[1], second[1])
    self.assertEqual(first[0], second[0])
    self.assertTrue(np.isfinite(first[1]).all())
    # the hidden state stays on the backend: the reply has zeros where it goes
    hidden = SYNTHETIC_LAYOUT.hidden_range
    assert hidden is not None
    self.assertFalse(first[1][:, hidden[0]:hidden[1]].any())

  def test_late_replies_and_the_handover_they_cause(self):
    frames, _ = paced(lambda index: 48.0 if 50 <= index < 55 else 30.0)
    self.assertEqual(statuses(frames)[48:57], [timing.OK] * 2 + [timing.LATE] * 5 + [timing.OK] * 2)
    summary = timing.summarize(frames, THRESHOLDS)
    self.assertEqual(summary['missed_deadlines'], 5)
    self.assertEqual(summary['over_budget'], 0)
    self.assertEqual([e['reason'] for e in summary['handovers']], ['behind'])
    self.assertFalse(summary['would_hold_big_model'])
    self.assertFalse(runner.verdict(frames, 200, THRESHOLDS, require_hold=True)['passed'])
    self.assertTrue(runner.verdict(frames, 200, THRESHOLDS)['passed'])

  def test_the_deadline_runs_from_the_slot_not_from_a_late_send(self):
    # frame 10 takes 116 ms: slot 11 passes unsent, and frame 12 goes out 16 ms into its own slot
    frames, _ = paced(lambda index: 116.0 if index == 10 else 32.0, n=20)
    self.assertEqual(statuses(frames)[9:14], [timing.OK, timing.LATE, timing.SKIPPED, timing.LATE, timing.OK])
    self.assertIsNone(frames[11].sent_s)
    late_send = frames[12]
    self.assertAlmostEqual((late_send.sent_s - late_send.slot_s) * 1e3, 16.0, places=6)
    # 32 ms of work is inside 46 ms, but it finished 48 ms after the slot: a comma would have published the old plan
    self.assertAlmostEqual(late_send.latency_ms, 32.0, places=6)
    self.assertAlmostEqual(late_send.slot_latency_ms, 48.0, places=6)
    summary = timing.summarize(frames, THRESHOLDS, warmup=0)
    self.assertEqual((summary['over_late_threshold'], summary['over_budget'], summary['missed_deadlines']), (2, 1, 3))
    # the three clocks are reported apart
    self.assertAlmostEqual(summary['send_slip_ms']['max'], 16.0, places=6)
    self.assertAlmostEqual(summary['slot_to_reply_ms']['max'], 116.0, places=6)
    self.assertAlmostEqual(sorted(f.latency_ms for f in frames if f.latency_ms)[-2], 32.0, places=6)

  def test_missing_stale_repeated_and_not_finite_replies_are_told_apart(self):
    # the missing reply holds the loop for 210 ms, which skips three slots: the faults after it land three frames later
    frames, outputs = paced(faults={20: 'missing', 37: 'stale', 57: 'repeat', 77: 'not_finite'}, n=100, hold_s=0.21, keep_outputs=True)
    self.assertEqual(frames[20].status, timing.MISSING)
    self.assertIsNone(frames[20].latency_ms)
    self.assertAlmostEqual(frames[20].waited_ms, 210.0, places=6)
    self.assertEqual((frames[40].status, frames[40].note), (timing.STALE, f'reply is for frame {frames[40].frame_id - 1}'))
    self.assertEqual((frames[60].status, frames[60].note), (timing.STALE, 'output repeats the previous frame'))
    self.assertEqual(frames[80].status, timing.NOT_FINITE)
    self.assertTrue(np.isnan(outputs[20]).all() and np.isnan(outputs[80]).all())
    # a reply that never comes holds the loop for the hold time: the slots it covered are skipped, then the run goes on
    self.assertEqual(statuses(frames)[21:25], [timing.SKIPPED] * 3 + [timing.OK])
    summary = timing.summarize(frames, THRESHOLDS)
    self.assertEqual(summary['counts'], {timing.OK: 93, timing.LATE: 0, timing.MISSING: 1, timing.STALE: 2, timing.NOT_FINITE: 1,
                                         timing.ERROR: 0, timing.SKIPPED: 3})
    self.assertEqual([e['reason'] for e in summary['handovers']], ['lost'])
    # a stale reply is wrong data delivered: the run is rejected whether or not a handover is being tested
    self.assert_in('2 stale replies', ' '.join(runner.verdict(frames, 100, THRESHOLDS)['problems']))

  def test_a_wait_cut_short_is_a_timeout_not_a_lost_link(self):
    frames, _ = paced(faults={20: 'missing'}, n=60, hold_s=0.1)
    self.assertEqual(frames[20].status, timing.MISSING)
    self.assertAlmostEqual(frames[20].waited_ms, 100.0, places=6)
    self.assert_in('100 ms the bench waited', frames[20].note)
    summary = timing.summarize(frames, THRESHOLDS)
    self.assertEqual((summary['timeouts_short_of_lost_link'], summary['lost_link_frames'], summary['handovers']), (1, 0, []))

  def test_unpaced_run_answers_every_frame(self):
    backend = SyntheticBackend(sleep=lambda seconds: None)
    unpaced = timing.Thresholds(rate_hz=0.0)
    frames, _ = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, 30), unpaced, hold_s=60.0)
    self.assertEqual(statuses(frames), [timing.OK] * 30)
    self.assertTrue(all(f.slot_latency_ms is None for f in frames))
    report = runner.report(backend, frames, unpaced)
    self.assertFalse(report['paced'])
    self.assertEqual(report['summary']['mode'], 'throughput')
    strict_json(private.dumps(report))


class StaleThenDead(SyntheticBackend):
  """The fourth frame is answered for the wrong frame, which ends a JetLink client's link."""

  def infer(self, frame_id, warped, packed, reset, hold_s):
    if self.index == 3:
      raise BackendError('inference response frame 1, expected 2', stale_frame_id=1)
    return super().infer(frame_id, warped, packed, reset, hold_s)


class TestRunVerdict(Case):
  """A run that is empty or cut short is evidence of nothing, whatever --require-hold would say of its frames."""

  def test_an_empty_run_is_rejected(self):
    frames, _ = runner.run(SyntheticBackend(sleep=lambda s: None), runner.SyntheticSource(SYNTHETIC_LAYOUT, 50), THRESHOLDS, n=0, hold_s=0.2,
                           clock=FakeClock(), sleep=lambda s: None)
    self.assertEqual(frames, [])
    self.assertTrue(timing.summarize(frames, THRESHOLDS)['would_hold_big_model'])   # vacuously, which is why the verdict exists
    for require_hold in (False, True):
      verdict = runner.verdict(frames, 0, THRESHOLDS, require_hold=require_hold)
      self.assertFalse(verdict['passed'])
      self.assert_in('empty run', verdict['problems'][0])
    self.assertFalse(runner.verdict([], 100, THRESHOLDS, require_hold=True)['passed'])

  def test_a_run_ended_early_by_a_stale_reply_is_rejected(self):
    clock = FakeClock()
    frames, _ = runner.run(StaleThenDead(sleep=clock.sleep), runner.SyntheticSource(SYNTHETIC_LAYOUT, 1200), THRESHOLDS, hold_s=0.2,
                           clock=clock, sleep=clock.sleep)
    self.assertEqual((len(frames), frames[-1].status), (4, timing.STALE))
    self.assert_in('the run ended here', frames[-1].note)
    self.assertEqual(timing.handovers(frames, THRESHOLDS), [])   # four frames, one held: no handover, and no evidence either
    for require_hold in (False, True):
      verdict = runner.verdict(frames, 1200, THRESHOLDS, require_hold=require_hold)
      self.assertFalse(verdict['passed'])
      self.assert_in('truncated run: ended after 4 of 1200 frames', verdict['problems'][0])
      self.assertEqual((verdict['frames_requested'], verdict['frames_recorded']), (1200, 4))

  def test_a_failed_link_ends_and_fails_the_run(self):
    frames, _ = paced(faults={5: 'error'}, n=50)
    self.assertEqual((len(frames), frames[-1].status), (6, timing.ERROR))
    problems = ' '.join(runner.verdict(frames, 50, THRESHOLDS)['problems'])
    self.assert_in('truncated run', problems)
    self.assert_in('link failure', problems)

  def test_a_run_with_no_frame_answered_in_time_is_rejected(self):
    frames, _ = paced(lambda index: 60.0, n=40)
    self.assertNotIn(timing.OK, statuses(frames))
    self.assert_in('no frame was answered in time', runner.verdict(frames, 40, THRESHOLDS)['problems'])

  def test_more_frames_than_the_source_has_is_an_error(self):
    with self.assertRaisesRegex(ValueError, 'asked for 60 frames, the source has 50'):
      runner.run(SyntheticBackend(sleep=lambda s: None), runner.SyntheticSource(SYNTHETIC_LAYOUT, 50), THRESHOLDS, n=60)

  def test_require_hold_needs_a_paced_run(self):
    unpaced = timing.Thresholds(rate_hz=0.0)
    frames, _ = runner.run(SyntheticBackend(sleep=lambda s: None), runner.SyntheticSource(SYNTHETIC_LAYOUT, 20), unpaced)
    self.assertTrue(runner.verdict(frames, 20, unpaced)['passed'])
    self.assert_in('needs a paced run', runner.verdict(frames, 20, unpaced, require_hold=True)['problems'][0])
    with self.assertRaisesRegex(SystemExit, 'needs a paced run'):
      cli.main(['bench', '--backend', 'synthetic', '--rate', '0', '--require-hold'])
    with self.assertRaisesRegex(SystemExit, 'must be positive'):
      cli.main(['bench', '--backend', 'synthetic', '--n', '0', '--require-hold'])


class ForgetfulBackend(SyntheticBackend):
  """Keeps no history: every frame is answered as if it were the first."""

  def infer(self, frame_id, warped, packed, reset, hold_s):
    return super().infer(frame_id, warped, packed, True, hold_s)


class NoResetBackend(SyntheticBackend):
  """Ignores a reset: history from before it leaks into what follows."""

  def infer(self, frame_id, warped, packed, reset, hold_s):
    return super().infer(frame_id, warped, packed, False, hold_s)


class Noisy(Backend):
  """A backend whose answers carry a little run-to-run noise, as a GPU's or an NPU's do; stateless or stateful."""
  layout, info = SYNTHETIC_LAYOUT, {}

  def __init__(self, keeps_state: bool, noise: float, seed: int = 3):
    self.keeps_state, self.noise, self.rng, self.model = keeps_state, noise, np.random.default_rng(seed), SyntheticModel()

  def infer(self, frame_id, warped, packed, reset, hold_s):
    if reset or not self.keeps_state:
      self.model.reset()
    output = zero_hidden(self.model.step(warped, packed), self.layout)
    return Reply(output + self.rng.uniform(-self.noise, self.noise, output.shape).astype(np.float32), frame_id)


class TestStateCheck(Case):
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 16)

  def check(self, backend_class) -> dict:
    return runner.state_check(backend_class(sleep=lambda seconds: None), self.SOURCE, n=12)

  def test_kept_state_and_working_reset_pass(self):
    result = self.check(SyntheticBackend)
    self.assertEqual((result['passed'], result['reset_max_abs_error'], result['problems']), (True, 0.0, []))

  def test_a_backend_that_forgets_fails(self):
    result = self.check(ForgetfulBackend)
    self.assertFalse(result['passed'])
    self.assertFalse(result['state_kept_without_reset'])
    self.assertFalse(result['history_feeds_output'])

  def test_a_backend_that_ignores_reset_fails(self):
    result = self.check(NoResetBackend)
    self.assertFalse(result['passed'])
    self.assertFalse(result['reset_reproduces'])

  def test_a_noisy_backend_with_no_state_is_not_mistaken_for_one_that_keeps_it(self):
    # its outputs differ from pass to pass, but only by its own noise: that is not history
    for seed in range(20):
      result = runner.state_check(Noisy(False, 1e-3, seed), self.SOURCE, n=12, tolerance=0.01)
      self.assertTrue(result['reset_reproduces'])
      self.assertFalse(result['state_kept_without_reset'], seed)
      self.assertFalse(result['history_feeds_output'], seed)
      self.assertFalse(result['passed'])
    # and with a tolerance set below the noise, the effects must still clear the noise actually measured
    for seed in range(20):
      result = runner.state_check(Noisy(False, 1e-3, seed), self.SOURCE, n=12, tolerance=0.0)
      self.assertFalse(result['reset_reproduces'] or result['state_kept_without_reset'] or result['history_feeds_output'], seed)
      self.assertGreaterEqual(result['effect_must_exceed'], 3 * result['reset_max_abs_error'])

  def test_a_noisy_backend_that_keeps_state_passes_within_its_tolerance(self):
    result = runner.state_check(Noisy(True, 1e-4), self.SOURCE, n=12, tolerance=1e-3)
    self.assertTrue(result['passed'], result['problems'])
    self.assertGreater(result['carry_max_abs_difference'], result['effect_must_exceed'])
    self.assertGreater(result['history_max_abs_difference'], result['effect_must_exceed'])
    # the same backend held to exact reproduction fails on the reset, and says so
    exact = runner.state_check(Noisy(True, 1e-4), self.SOURCE, n=12, tolerance=0.0)
    self.assertFalse(exact['passed'])
    self.assert_in('more than the tolerance', exact['problems'][0])

  def test_a_tolerance_wide_enough_to_hide_the_history_fails(self):
    result = runner.state_check(SyntheticBackend(sleep=lambda seconds: None), self.SOURCE, n=12, tolerance=10.0)
    self.assertFalse(result['passed'])
    self.assertFalse(result['state_kept_without_reset'] or result['history_feeds_output'])

  def test_a_missing_reply_fails_loudly(self):
    backend = SyntheticBackend(faults={3: 'missing'}, sleep=lambda seconds: None)
    with self.assertRaisesRegex(BackendError, 'no output'):
      runner.state_check(backend, self.SOURCE, n=12)


class FakeTensor:
  def __init__(self, name: str, kind: str, shape: tuple[int, ...]):
    self.name, self.type, self.shape = name, kind, list(shape)


class FakeSession:
  """An onnxruntime session's surface, with a scripted way to spoil one result or fail outright."""

  def __init__(self, inputs: list[FakeTensor], outputs: list[str], compute):
    self.inputs, self.outputs, self.compute = inputs, [FakeTensor(name, 'tensor(float)', ()) for name in outputs], compute
    self.spoil: str | None = None
    self.fail = False
    self.feeds: list[dict] = []

  def get_inputs(self):
    return self.inputs

  def get_outputs(self):
    return self.outputs

  def run(self, _names, feed):
    self.feeds.append({name: value.copy() for name, value in feed.items()})
    if self.fail:
      raise RuntimeError('the runtime failed')
    results = self.compute(feed)
    if self.spoil:
      results[self.spoil] = np.full_like(results[self.spoil], np.nan)
    return [results[tensor.name] for tensor in self.outputs]


class FakeQueues:
  """PolicyQueues' surface: step() pushes the frame into the history before the model runs, as upstream's does."""

  def __init__(self):
    self.img_q = np.zeros((3, 4), np.float32)
    self.prev_feat = np.zeros(16, np.float32)

  def reset(self) -> None:
    self.img_q[...] = 0
    self.prev_feat[...] = 0

  def step(self, warped: np.ndarray, packed: np.ndarray) -> dict:
    self.img_q[:-1] = self.img_q[1:]
    self.img_q[-1] = warped.reshape(-1)[:4]
    return {'history': self.img_q.copy(), 'feat': self.prev_feat.copy()}

  def after_run(self, results: dict) -> None:
    self.prev_feat[...] = results['outputs'].reshape(-1)[48:64]


class TestRecurrentState(Case):
  """State moves only on a frame that is wholly good, and then all of it at once."""
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 8)

  def stateful(self) -> tuple[ReferenceBackend, FakeSession]:
    spec = types.SimpleNamespace(state_pairs={'state_a': 'next_state_a', 'state_b': 'next_state_b'},
                                 input_shapes={'state_a': (4,), 'state_b': (2, 3)}, warped_shape=SYNTHETIC_LAYOUT.warped_shape,
                                 packed_layout={'desire': (slice(0, 8), (8,)), 'traffic_convention': (slice(8, 10), (2,)), 'action_t': (slice(10, 12), (2,))})

    def compute(feed):
      a, b = feed['state_a'] + 1, feed['state_b'] + feed['new_img'].reshape(-1)[:6].reshape(2, 3).astype(np.float32)
      return {'outputs': np.concatenate([a, b.ravel(), np.zeros(54, np.float32)])[None], 'next_state_a': a, 'next_state_b': b}

    session = FakeSession([FakeTensor('new_img', 'tensor(uint8)', SYNTHETIC_LAYOUT.warped_shape), FakeTensor('desire', 'tensor(float)', (8,)),
                           FakeTensor('traffic_convention', 'tensor(float)', (2,)), FakeTensor('action_t', 'tensor(float)', (2,)),
                           FakeTensor('state_a', 'tensor(float)', (4,)), FakeTensor('state_b', 'tensor(float)', (2, 3))],
                          ['outputs', 'next_state_a', 'next_state_b'], compute)
    return ReferenceBackend.from_parts(spec, session, None, SYNTHETIC_LAYOUT), session

  def test_every_fed_back_tensor_is_checked_not_only_the_output(self):
    backend, session = self.stateful()
    self.assertIsNotNone(backend.infer(*self.SOURCE.get(0), reset=True, hold_s=1).output)
    before = {name: value.copy() for name, value in backend.state.items()}
    # the output vector is finite; one of the tensors that would be fed back is not
    session.spoil = 'next_state_b'
    reply = backend.infer(*self.SOURCE.get(1), reset=False, hold_s=1)
    self.assertTrue(reply.not_finite and reply.output is None)
    for name, value in before.items():
      np.testing.assert_array_equal(backend.state[name], value)
    # nothing half-committed: the other tensor of the pair did not move either, and the next frame is fed the old state
    session.spoil = None
    backend.infer(*self.SOURCE.get(1), reset=False, hold_s=1)
    np.testing.assert_array_equal(session.feeds[-1]['state_a'], before['state_a'])
    np.testing.assert_array_equal(session.feeds[-1]['state_b'], before['state_b'])
    self.assertTrue(all(np.isfinite(value).all() for value in backend.state.values()))

  def test_a_rejected_stateful_frame_leaves_the_run_as_if_it_never_came(self):
    clean_backend, _ = self.stateful()
    spoiled, session = self.stateful()
    expected = [clean_backend.infer(*self.SOURCE.get(i), reset=i == 0, hold_s=1).output for i in (0, 1, 2)]
    got = [spoiled.infer(*self.SOURCE.get(0), reset=True, hold_s=1).output]
    session.spoil = 'outputs'
    self.assertTrue(spoiled.infer(*self.SOURCE.get(5), reset=False, hold_s=1).not_finite)
    session.spoil = None
    got += [spoiled.infer(*self.SOURCE.get(i), reset=False, hold_s=1).output for i in (1, 2)]
    for a, b in zip(expected, got, strict=True):
      np.testing.assert_array_equal(a, b)

  def queued(self) -> tuple[ReferenceBackend, FakeSession, FakeQueues]:
    def compute(feed):
      value = feed['history'].sum() + feed['feat'].sum()
      return {'outputs': np.full((1, 64), value, np.float32)}
    session = FakeSession([FakeTensor('history', 'tensor(float)', (3, 4)), FakeTensor('feat', 'tensor(float)', (16,))], ['outputs'], compute)
    queues = FakeQueues()
    spec = types.SimpleNamespace(warped_shape=SYNTHETIC_LAYOUT.warped_shape, state_pairs={})
    return ReferenceBackend.from_parts(spec, session, queues, SYNTHETIC_LAYOUT), session, queues

  def test_a_rejected_queued_frame_does_not_enter_the_queues(self):
    backend, session, queues = self.queued()
    backend.infer(*self.SOURCE.get(0), reset=True, hold_s=1)
    before = {'img_q': queues.img_q.copy(), 'prev_feat': queues.prev_feat.copy()}
    self.assertTrue(before['img_q'].any() and before['prev_feat'].any())
    session.spoil = 'outputs'
    reply = backend.infer(*self.SOURCE.get(1), reset=False, hold_s=1)
    self.assertTrue(reply.not_finite)
    np.testing.assert_array_equal(queues.img_q, before['img_q'])       # step() had pushed the frame in: it was taken out again
    np.testing.assert_array_equal(queues.prev_feat, before['prev_feat'])
    # a runtime failure leaves them as they were too, and is not swallowed
    session.spoil, session.fail = None, True
    with self.assertRaisesRegex(RuntimeError, 'the runtime failed'):
      backend.infer(*self.SOURCE.get(1), reset=False, hold_s=1)
    np.testing.assert_array_equal(queues.img_q, before['img_q'])
    np.testing.assert_array_equal(queues.prev_feat, before['prev_feat'])
    # a good frame does advance them
    session.fail = False
    self.assertIsNotNone(backend.infer(*self.SOURCE.get(1), reset=False, hold_s=1).output)
    self.assertFalse(np.array_equal(queues.img_q, before['img_q']))
    self.assertFalse(np.array_equal(queues.prev_feat, before['prev_feat']))

  def test_a_rejected_queued_frame_leaves_the_run_as_if_it_never_came(self):
    clean_backend, _, _ = self.queued()
    spoiled, session, _ = self.queued()
    expected = [clean_backend.infer(*self.SOURCE.get(i), reset=i == 0, hold_s=1).output for i in (0, 1, 2)]
    got = [spoiled.infer(*self.SOURCE.get(0), reset=True, hold_s=1).output]
    session.spoil = 'outputs'
    self.assertTrue(spoiled.infer(*self.SOURCE.get(5), reset=False, hold_s=1).not_finite)
    session.spoil = None
    got += [spoiled.infer(*self.SOURCE.get(i), reset=False, hold_s=1).output for i in (1, 2)]
    for a, b in zip(expected, got, strict=True):
      np.testing.assert_array_equal(a, b)

  def test_inputs_that_are_not_finite_or_not_the_models_never_reach_the_state(self):
    backend, session, queues = self.queued()
    frame_id, warped, packed = self.SOURCE.get(0)
    bad = packed.copy()
    bad[3] = np.nan
    with self.assertRaisesRegex(BackendError, 'NaN or an inf'):
      backend.infer(frame_id, warped, bad, reset=False, hold_s=1)
    with self.assertRaisesRegex(BackendError, "not this model's"):
      backend.infer(frame_id, warped[:1], packed, reset=False, hold_s=1)
    self.assertEqual(session.feeds, [])
    self.assertFalse(queues.img_q.any())


class TestPrivateOutputs(Case):
  def test_nothing_is_written_inside_the_checkout(self):
    for path in (ROOT / 'result.json', PACKAGE / 'out' / 'result.json', ROOT):
      with self.assertRaisesRegex(private.PrivateOutputError, 'inside the checkout'):
        private.write_json(path, {})
    with self.assertRaisesRegex(private.PrivateOutputError, 'inside the checkout'):
      PackWriter(ROOT / 'tools' / 'pack', SYNTHETIC_LAYOUT.warped_shape)
    self.assertFalse((ROOT / 'tools' / 'pack').exists())

  def test_files_and_directories_are_owner_only_and_never_replaced(self):
    old = os.umask(0)   # the most permissive umask: the modes must not depend on it
    try:
      with tempfile.TemporaryDirectory() as directory:
        path = private.write_json(Path(directory) / 'new' / 'deeper' / 'result.json', {'a': 1})
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.parent.parent.stat().st_mode), 0o700)
        with self.assertRaisesRegex(FileExistsError, 'never overwritten'):
          private.write_json(path, {'a': 2})
        self.assertEqual(strict_json(path.read_text()), {'a': 1})
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ['result.json'])   # no partial file left behind
        npz, sha256 = private.write_npz(Path(directory) / 'arrays.npz', x=np.arange(3))
        self.assertEqual(stat.S_IMODE(npz.stat().st_mode), 0o600)
        self.assertEqual(sha256, pins.sha256_file(npz)[0])
    finally:
      os.umask(old)

  def test_json_is_strict(self):
    value = {'nan': float('nan'), 'inf': np.float32('inf'), 'array': np.array([1.0, np.nan]), 'tuple': (1, 2), 'n': np.int64(3), 'path': Path('a')}
    self.assertEqual(strict_json(private.dumps(value)), {'nan': None, 'inf': None, 'array': [1.0, None], 'tuple': [1, 2], 'n': 3, 'path': 'a'})

  def test_the_runner_identity_names_the_code(self):
    identity = private.runner_identity()
    self.assertRegex(identity['package_sha256'], r'^[0-9a-f]{64}$')
    self.assertEqual(identity, private.runner_identity())
    self.assert_in('dirty', identity)
    self.assert_in('revision', identity)


class TestPack(Case):
  def write(self, directory: Path, n: int = 12) -> Path:
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, n)
    writer = PackWriter(directory / 'pack', SYNTHETIC_LAYOUT.warped_shape, 'unit')
    for index in range(n):
      frame_id, warped, packed = source.get(index)
      writer.add(frame_id, warped, packed, {'v_ego': np.float32(index), 'lead_x': np.float32(np.nan if index % 3 else index)})
    writer.close({'made_by': 'test'})
    return directory / 'pack'

  def test_round_trip_and_tamper_check(self):
    with tempfile.TemporaryDirectory() as directory:
      path = self.write(Path(directory))
      pack, source = Pack(path, verify=True), runner.SyntheticSource(SYNTHETIC_LAYOUT, 12)
      self.assertEqual((len(pack), pack.describe()['label']), (12, 'unit'))
      for index in (0, 5, 11):
        for got, expected in zip(pack.get(index), source.get(index), strict=True):
          np.testing.assert_array_equal(got, expected)
      np.testing.assert_array_equal(pack.logged['v_ego'], np.arange(12, dtype=np.float32))
      self.assertEqual(pack.meta['logged_values_absent'], {'lead_x': 8})
      strict_json((path / 'pack.json').read_text())
      for name in ('frames.u8', 'pack.npz', 'pack.json'):
        self.assertEqual(stat.S_IMODE((path / name).stat().st_mode), 0o600, name)
      self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
      with self.assertRaises(FileExistsError):
        PackWriter(path, SYNTHETIC_LAYOUT.warped_shape)
      with open(path / 'frames.u8', 'r+b') as f:
        f.write(b'\xff')
      with self.assertRaisesRegex(ValueError, 'frames.u8 does not match the hash'):
        Pack(path, verify=True)

  def test_the_identity_covers_everything_that_is_sent(self):
    with tempfile.TemporaryDirectory() as directory:
      first, second = Pack(self.write(Path(directory) / 'a')), Pack(self.write(Path(directory) / 'b'))
      self.assertEqual(first.identity_sha256, second.identity_sha256)
      self.assertEqual(first.identity()['sha256'], first.meta['identity_sha256'])
      shorter = Pack(self.write(Path(directory) / 'c', n=11))
      self.assertNotEqual(first.identity_sha256, shorter.identity_sha256)
      # the packed floats and frame ids are part of it: a pack.npz from another pack is caught even with the same frames
      path = Path(directory) / 'a' / 'pack'
      with np.load(path / 'pack.npz') as arrays:
        changed = {key: arrays[key].copy() for key in arrays.files}
      changed['packed'][4, 10] += 0.1
      (path / 'pack.npz').unlink()
      np.savez_compressed(path / 'pack.npz', **changed)
      with self.assertRaisesRegex(ValueError, 'do not match the identity'):
        Pack(path)

  def test_a_truncated_or_empty_pack_is_refused(self):
    with tempfile.TemporaryDirectory() as directory:
      path = self.write(Path(directory))
      size = (path / 'frames.u8').stat().st_size
      os.truncate(path / 'frames.u8', size - 100)
      with self.assertRaisesRegex(ValueError, 'truncated'):
        Pack(path)
      with self.assertRaisesRegex(ValueError, 'at least one frame'):
        PackWriter(Path(directory) / 'empty', SYNTHETIC_LAYOUT.warped_shape).close()
      writer = PackWriter(Path(directory) / 'nan', SYNTHETIC_LAYOUT.warped_shape)
      with self.assertRaisesRegex(ValueError, 'NaN or an inf'):
        writer.add(1, np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), np.full(12, np.nan, np.float32))
      writer.frames.close()

  def test_a_pack_feeds_every_backend_the_same_frames(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = Pack(self.write(Path(directory)))
      unpaced = timing.Thresholds(rate_hz=0.0)
      from_pack = runner.run(SyntheticBackend(sleep=lambda seconds: None), pack, unpaced, hold_s=1.0, keep_outputs=True)[1]
      direct = runner.run(SyntheticBackend(sleep=lambda seconds: None), runner.SyntheticSource(SYNTHETIC_LAYOUT, 12), unpaced, hold_s=1.0, keep_outputs=True)[1]
      np.testing.assert_array_equal(from_pack, direct)


class TestContinuity(Case):
  """One unbroken stretch of one drive: frame ids rise, the clock keeps step with them, and holes are counted."""

  def clock(self, ids, start: int = 5_000_000_000) -> np.ndarray:
    return start + (np.asarray(ids) - ids[0]) * 50_000_000

  def test_an_unbroken_stretch(self):
    ids = np.arange(1000, 1400)
    result = continuity(ids, self.clock(ids) + np.resize([0, 3_000_000, -2_000_000], 400))   # a few ms of publish jitter
    self.assertEqual((result['continuous'], result['frames_without_a_model_run'], result['gaps'], result['problems']), (True, 0, 0, []))

  def test_camera_frames_with_no_model_run_are_counted(self):
    ids = np.array([10, 11, 12, 14, 15, 19, 20])
    result = continuity(ids, self.clock(ids))
    self.assertEqual((result['continuous'], result['frames_without_a_model_run'], result['gaps'], result['largest_gap_frames']), (True, 4, 2, 3))

  def test_a_long_hole_is_not_one_stretch(self):
    ids = np.concatenate([np.arange(100, 150), np.arange(300, 350)])
    result = continuity(ids, self.clock(ids))
    self.assertFalse(result['continuous'])
    self.assert_in('a gap of 150 frames', result['problems'][0])

  def test_two_drives_spliced_together_are_caught(self):
    first, second = np.arange(2000, 2100), np.arange(2100, 2200)
    # the ids follow on, as two drives' might by chance; the clocks are an hour apart
    spliced = np.concatenate([self.clock(first), self.clock(second, start=3_600_000_000_000)])
    result = continuity(np.concatenate([first, second]), spliced)
    self.assertFalse(result['continuous'])
    self.assert_in('different stretches or drives', result['problems'][0])
    # a later drive placed first: neither the ids nor the clock go forward
    backwards = continuity(np.concatenate([second, first]), np.concatenate([self.clock(second), self.clock(first)]))
    self.assertFalse(backwards['continuous'] or backwards['in_order'] or backwards['clock_advances'])
    # with no clock recorded the check says so instead of passing silently
    self.assertFalse(continuity(np.concatenate([first, second]))['clock_checked'])

  def test_a_pack_reports_its_continuity(self):
    with tempfile.TemporaryDirectory() as directory:
      writer = PackWriter(Path(directory) / 'pack', SYNTHETIC_LAYOUT.warped_shape)
      for frame_id in (7, 8, 10, 11):
        writer.add(frame_id, np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), np.zeros(12, np.float32), {'mono_time': np.int64(frame_id * 50_000_000)})
      writer.close()
      described = Pack(Path(directory) / 'pack').describe()
    self.assertEqual((described['continuity']['frames_without_a_model_run'], described['continuity']['clock_checked']), (1, True))


class TestCompare(Case):
  SLICES = {'plan': (0, 990), 'lead_prob': (990, 993), 'hidden_state': (993, 1000)}
  MODEL = {'onnx': 'a' * 64}

  def run_data(self, outputs: np.ndarray, inputs: str = 'i' * 64, first: int = 500, **changes) -> dict:
    n = len(outputs)
    run = {'outputs': outputs, 'frame_id': np.arange(n) + first, 'status': np.array([timing.OK] * n, dtype='U16'), 'slices': dict(self.SLICES),
           'output_nelem': 1000, 'hidden_range': (993, 1000), 'name': 'unit', 'backend': {}, 'inputs': {'sha256': inputs, 'frames_sent': n},
           'model': dict(self.MODEL), 'runner': {}, 'frames_requested': n, 'mode': 'throughput'}
    run.update(changes)
    return run

  def setUp(self):
    self.rng = np.random.default_rng(1)
    self.outputs = self.rng.normal(size=(40, 1000)).astype(np.float32)

  def test_parity(self):
    outputs = self.outputs
    same = compare.parity(self.run_data(outputs), self.run_data(outputs.copy()))
    self.assertTrue(same['passed'] and same['identical'])
    self.assertEqual((sorted(same['slices']), same['frames_compared'], same['problems']), (['lead_prob', 'plan'], 40, []))
    close = compare.parity(self.run_data(outputs), self.run_data(outputs + np.float32(1e-4)))
    self.assertTrue(close['passed'] and not close['identical'])
    noisy = outputs + self.rng.normal(scale=0.5, size=outputs.shape).astype(np.float32)
    disagree = compare.parity(self.run_data(outputs), self.run_data(noisy))
    self.assertFalse(disagree['passed'])
    self.assert_in('slice plan disagrees', disagree['problems'])
    strict_json(private.dumps(same))

  def test_runs_of_different_inputs_are_not_compared(self):
    # two unrelated runs that happen to share one frame id, on which they even agree
    other = self.rng.normal(size=(40, 1000)).astype(np.float32)
    other[0] = self.outputs[39]
    result = compare.parity(self.run_data(self.outputs), self.run_data(other, inputs='j' * 64, first=539))
    self.assertFalse(result['passed'])
    self.assertEqual((result['frames_compared'], result['slices']), (0, {}))
    self.assert_in('the two runs answer different inputs', result['problems'])
    # the same claimed identity does not rescue runs that cover different frames
    shifted = compare.parity(self.run_data(self.outputs), self.run_data(other, first=539))
    self.assert_in('the two runs do not cover the same frames in the same order', shifted['problems'])
    self.assertEqual(shifted['frames_compared'], 0)

  def test_frames_without_a_valid_answer_fail_parity(self):
    for status in (timing.STALE, timing.MISSING, timing.SKIPPED, timing.NOT_FINITE, timing.ERROR, 'made-up'):
      marked = self.run_data(self.outputs.copy())
      marked['status'][5] = status
      result = compare.parity(self.run_data(self.outputs), marked)
      self.assertFalse(result['passed'], status)
      self.assert_in('frames without a valid answer', ' '.join(result['problems']))
    # a late reply is still the model's answer for that frame
    late = self.run_data(self.outputs.copy())
    late['status'][5] = timing.LATE
    self.assertTrue(compare.parity(self.run_data(self.outputs), late)['passed'])
    # a frame marked answered whose values are not finite is not skipped over
    holes = self.outputs.copy()
    holes[5] = np.nan
    self.assert_in('not finite', ' '.join(compare.parity(self.run_data(self.outputs), self.run_data(holes))['problems']))

  def test_incomplete_coverage_fails_parity(self):
    truncated = self.run_data(self.outputs[:25], frames_requested=40)
    result = compare.parity(self.run_data(self.outputs), truncated)
    self.assert_in('b: 25 frames recorded of 40 asked for', result['problems'])
    both_short = compare.parity(self.run_data(self.outputs[:4]), self.run_data(self.outputs[:4].copy()))
    self.assert_in('only 4 frames to compare, fewer than 10', both_short['problems'])
    self.assert_in('only 5 frames to compare', ' '.join(compare.parity(self.run_data(self.outputs), self.run_data(self.outputs.copy()), warmup=35)['problems']))
    self.assertFalse(compare.parity(self.run_data(self.outputs[:0]), self.run_data(self.outputs[:0]))['passed'])

  def test_different_layouts_or_models_are_not_compared(self):
    moved = self.run_data(self.outputs.copy(), slices={'plan': (0, 990), 'lead_prob': (991, 994), 'hidden_state': (994, 1000)})
    self.assert_in('the two runs lay their outputs out differently', compare.parity(self.run_data(self.outputs), moved)['problems'])
    other_model = self.run_data(self.outputs.copy(), model={'onnx': 'b' * 64})
    self.assert_in('not known to be the same model files', ' '.join(compare.parity(self.run_data(self.outputs), other_model)['problems']))
    unknown = compare.parity(self.run_data(self.outputs, model={}), self.run_data(self.outputs.copy(), model={}))
    self.assertFalse(unknown['passed'])
    wrong_width = self.run_data(self.outputs[:, :900].copy())
    self.assert_in('the layout says 1000 values a frame', ' '.join(compare.parity(self.run_data(self.outputs), wrong_width)['problems']))

  def logged_pack(self, directory: Path, outputs: np.ndarray, leads_present: int = 3) -> Pack:
    n = len(outputs)
    plans = compare.plan(outputs, self.SLICES)
    # what modeld would have logged for these plans: the plan's request, smoothed frame to frame from the first
    raw_request = compare.plan_acceleration(plans[:, :, 3], plans[:, :, 6], np.full(n, np.float32(0.675)))
    logged_request, alpha = [float(raw_request[0])], 1 - np.exp(-0.05 / 0.3)
    for value in raw_request[1:]:
      logged_request.append(alpha * float(value) + (1 - alpha) * logged_request[-1])
    writer = PackWriter(directory / 'pack', SYNTHETIC_LAYOUT.warped_shape)
    for index in range(n):
      packed = np.zeros(12, np.float32)
      packed[10:] = (0.4, 0.675)
      lead = (1 / (1 + np.exp(-outputs[index, 990:993].astype(np.float64)))).astype(np.float32)
      lead[leads_present:] = np.nan
      writer.add(500 + index, np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), packed,
                 {'position': plans[index, :, 0], 'velocity': plans[index, :, 3], 'acceleration': plans[index, :, 6],
                  'lead_prob': lead, 'desired_acceleration': np.float32(logged_request[index])})
    writer.close()
    return Pack(directory / 'pack')

  def test_versus_logged_is_zero_for_the_logged_plan(self):
    outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    with tempfile.TemporaryDirectory() as directory:
      pack = self.logged_pack(Path(directory), outputs)
      run = self.run_data(outputs, inputs=pack.identity_sha256)
      result = compare.versus_logged(run, pack, warmup=5)
      from_action_head = compare.versus_logged({**run, 'slices': {**self.SLICES, 'action': (993, 997)}}, pack, warmup=5)
    self.assertEqual((result['valid'], result['frames_compared'], result['problems']), (True, 25, []))
    for name in ('plan_position_x', 'plan_velocity_x', 'plan_acceleration_x', 'plan_requested_acceleration'):
      self.assertEqual(result[name]['max_abs_error'], 0.0)
      self.assertEqual(result[name]['values_missing'], 0)
    self.assertEqual(result['plan_velocity_x']['values_compared'], 25 * 33)
    # the car logs the smoothed request: the plan's for a model with no action head, the action head's for one with it
    self.assertLess(result['requested_acceleration']['max_abs_error'], 1e-5)
    self.assertGreater(from_action_head['requested_acceleration']['max_abs_error'], 0.1)
    self.assertLess(result['lead_probability']['max_abs_error'], 1e-6)

  def test_logged_values_that_are_absent_are_counted_not_averaged(self):
    outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    with tempfile.TemporaryDirectory() as directory:
      one_lead = self.logged_pack(Path(directory) / 'one', outputs, leads_present=1)
      no_lead = self.logged_pack(Path(directory) / 'none', outputs, leads_present=0)
      result = compare.versus_logged(self.run_data(outputs, inputs=one_lead.identity_sha256), one_lead, warmup=5)
      nothing = compare.versus_logged(self.run_data(outputs, inputs=no_lead.identity_sha256), no_lead, warmup=5)
    lead = result['lead_probability']
    self.assertEqual((lead['values_compared'], lead['values_missing']), (25, 50))
    self.assertLess(lead['max_abs_error'], 1e-6)
    empty = nothing['lead_probability']
    self.assertEqual((empty['values_compared'], empty['values_missing'], empty['mean_abs_error'], empty['correlation']), (0, 75, None, None))
    text = private.dumps(nothing)
    self.assertNotIn('NaN', text)
    strict_json(text)

  def test_versus_logged_is_refused_for_another_pack_or_an_incomplete_run(self):
    outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    with tempfile.TemporaryDirectory() as directory:
      pack = self.logged_pack(Path(directory), outputs)
      other = compare.versus_logged(self.run_data(outputs), pack, warmup=5)
      self.assertEqual((other['valid'], other['frames_compared']), (False, 0))
      self.assert_in('the run does not answer this pack', other['problems'])
      self.assertNotIn('requested_acceleration', other)
      gappy = self.run_data(outputs, inputs=pack.identity_sha256)
      gappy['status'][7] = timing.MISSING
      self.assert_in('frames without a valid answer', ' '.join(compare.versus_logged(gappy, pack, warmup=5)['problems']))
      short = compare.versus_logged(self.run_data(outputs[:20], inputs=pack.identity_sha256, frames_requested=30), pack, warmup=5)
      self.assertFalse(short['valid'])
      all_warmup = compare.versus_logged(self.run_data(outputs, inputs=pack.identity_sha256), pack, warmup=100)
      self.assert_in('all inside the warmup', all_warmup['problems'][0])

  def test_outputs_file_round_trip(self):
    outputs = np.arange(128, dtype=np.float32).reshape(2, 64)
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / 'out.npz'
      inputs = runner.input_identity(runner.SyntheticSource(SYNTHETIC_LAYOUT, 2), 2)
      args = ([7, 8], [timing.OK, timing.LATE], SYNTHETIC_LAYOUT, {'backend': 'synthetic'}, inputs, {'synthetic': 'synthetic'},
              {'revision': 'r', 'dirty': False}, 2, 'cadence')
      compare.save_outputs(path, outputs, *args)
      loaded = compare.load_outputs(path)
      self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
      with self.assertRaises(FileExistsError):
        compare.save_outputs(path, outputs, *args)
      with self.assertRaisesRegex(ValueError, 'identity of the inputs'):
        compare.save_outputs(Path(directory) / 'anonymous.npz', outputs, *args[:4], {}, *args[5:])
      # a file from before outputs said what they answer cannot be compared
      old = Path(directory) / 'old.npz'
      np.savez_compressed(old, outputs=outputs, frame_id=np.array([7, 8]), status=np.array(['ok', 'late']),
                          meta=json.dumps({'name': 'x', 'output_slices': {}, 'hidden_range': None, 'backend': {}}))
      with self.assertRaisesRegex(ValueError, 'do not say which inputs'):
        compare.load_outputs(old)
    np.testing.assert_array_equal(loaded['outputs'], outputs)
    self.assertEqual((list(loaded['frame_id']), loaded['slices']['hidden_state'], loaded['hidden_range']), ([7, 8], (48, 64), (48, 64)))
    self.assertEqual((loaded['inputs']['sha256'], loaded['runner']['revision'], loaded['mode'], list(loaded['status'])),
                     (inputs['sha256'], 'r', 'cadence', ['ok', 'late']))

  def test_the_identity_of_part_of_a_source_is_not_the_whole_sources(self):
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 30)
    whole, part = runner.input_identity(source, 30), runner.input_identity(source, 20)
    self.assertEqual(whole['sha256'], source.identity()['sha256'])
    self.assertNotEqual(whole['sha256'], part['sha256'])
    self.assertEqual((part['source_sha256'], part['frames_sent']), (whole['sha256'], 20))
    self.assertNotEqual(source.identity()['sha256'], runner.SyntheticSource(SYNTHETIC_LAYOUT, 30, seed=1).identity()['sha256'])


class TestCommandLine(Case):
  """The whole path on the synthetic backend: results are private, complete, strict JSON, and bound to what made them."""

  def main(self, *argv: str) -> tuple[int, str]:
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
      code = cli.main(list(argv))
    return code, stderr.getvalue()

  def bench(self, directory: Path, name: str, *extra: str) -> tuple[int, str]:
    return self.main('bench', '--backend', 'synthetic', '--synthetic-latency-ms', '0', '--rate', '0', '--n', '30', '--state-check', '8',
                     '--out', str(directory / f'{name}.json'), '--save-outputs', str(directory / f'{name}.npz'), *extra)

  def test_a_run_its_report_and_its_parity(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory) / 'results'
      code, said = self.bench(d, 'a')
      self.assertEqual(code, 0, said)
      self.assert_in('throughput', said)
      report = strict_json((d / 'a.json').read_text())
      self.assertEqual((report['summary']['mode'], report['verdict']['passed'], report['verdict']['frames_requested']), ('throughput', True, 30))
      self.assertRegex(report['runner']['package_sha256'], r'^[0-9a-f]{64}$')
      self.assertRegex(report['runner']['run_id'], r'^[0-9a-f]{32}$')
      self.assert_in('dirty', report['runner'])
      self.assertEqual((report['inputs']['frames_sent'], report['model']['files']), (30, {'synthetic': 'synthetic'}))
      self.assertRegex(report['inputs']['sha256'], r'^[0-9a-f]{64}$')
      for name in ('a.json', 'a.npz'):
        self.assertEqual(stat.S_IMODE((d / name).stat().st_mode), 0o600)
      self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)
      # a second run to the same paths is refused before it starts, and the first run's files are untouched
      before = (d / 'a.json').read_bytes()
      with self.assertRaisesRegex(SystemExit, 'never overwritten'):
        self.bench(d, 'a')
      self.assertEqual(before, (d / 'a.json').read_bytes())
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      self.assertEqual([self.bench(d, name)[0] for name in ('a', 'b')], [0, 0])
      self.assertEqual(self.bench(d, 'other-seed', '--seed', '1')[0], 0)
      self.assertNotEqual(strict_json((d / 'a.json').read_text())['runner']['run_id'], strict_json((d / 'b.json').read_text())['runner']['run_id'])
      code, _ = self.main('compare', str(d / 'a.npz'), '--against', str(d / 'b.npz'), '--out', str(d / 'parity.json'))
      parity = strict_json((d / 'parity.json').read_text())
      self.assertEqual((code, parity['parity']['passed'], parity['parity']['identical'], parity['parity']['frames_compared']), (0, True, True, 30))
      code, said = self.main('compare', str(d / 'a.npz'), '--against', str(d / 'other-seed.npz'), '--out', str(d / 'unrelated.json'))
      self.assertEqual(code, 1)
      self.assert_in('REJECTED: the two runs answer different inputs', said)
      with self.assertRaisesRegex(SystemExit, 'nothing to compare with'):
        self.main('compare', str(d / 'a.npz'))

  def test_results_cannot_be_written_into_the_checkout(self):
    code, said = self.main('bench', '--backend', 'synthetic', '--rate', '0', '--n', '5', '--out', str(PACKAGE / 'leak.json'))
    self.assertEqual(code, 2)
    self.assert_in('inside the checkout', said)
    self.assertFalse((PACKAGE / 'leak.json').exists())

  def test_a_paced_run_says_it_is_a_cadence_run(self):
    with tempfile.TemporaryDirectory() as directory:
      code, said = self.main('bench', '--backend', 'synthetic', '--synthetic-latency-ms', '1', '--rate', '200', '--n', '20', '--require-hold',
                             '--out', str(Path(directory) / 'paced.json'))
      report = strict_json((Path(directory) / 'paced.json').read_text())
    self.assert_in('cadence run', said)
    self.assertEqual(report['summary']['mode'], 'cadence')
    self.assertEqual(code, 0 if report['verdict']['passed'] else 1)
    self.assertIsNotNone(report['summary']['slot_to_reply_ms'])


class TestSegmentMaths(Case):
  def test_warp_samples_the_nearest_pixel_and_clips_at_the_edges(self):
    plane = np.arange(48, dtype=np.uint8).reshape(6, 8)
    np.testing.assert_array_equal(warp_plane(plane, np.eye(3), 8, 6).reshape(6, 8), plane)
    shifted = warp_plane(plane, np.array([[1, 0, 2], [0, 1, 0], [0, 0, 1.]]), 8, 6).reshape(6, 8)
    np.testing.assert_array_equal(shifted[:, :6], plane[:, 2:])
    np.testing.assert_array_equal(shifted[:, 6:], plane[:, 7:8].repeat(2, axis=1))
    doubled = warp_plane(plane, np.diag([2., 2., 1.]), 4, 3).reshape(3, 4)
    np.testing.assert_array_equal(doubled, plane[::2, ::2])

  def test_warp_frame_packs_six_channels(self):
    y = np.full((256, 512), 7, np.uint8)
    u, v = np.full((128, 256), 3, np.uint8), np.full((128, 256), 5, np.uint8)
    frame = warp_frame(y, u, v, np.eye(3))
    self.assertEqual((frame.shape, frame.dtype), ((6, 128, 256), np.uint8))
    self.assertEqual([int(channel[0, 0]) for channel in frame], [7, 7, 7, 7, 3, 5])

  def test_timing_inputs(self):
    self.assertAlmostEqual(lateral_timing('rivian', 0.0, 0.2), 0.6)
    self.assertAlmostEqual(lateral_timing('rivian', 5.0, 0.2), 0.4)
    self.assertAlmostEqual(lateral_timing('rivian', 30.0, 0.2), 0.2)
    self.assertAlmostEqual(lateral_timing('toyota', 0.0, 0.2), 0.2)
    velocity = 20.0 - 2.0 * compare.T_IDXS
    self.assertAlmostEqual(accel_from_plan(velocity, np.full(33, -2.0), 0.675), -2.0)


class TestIsolation(Case):
  OPTIONAL = {'jetlink', 'onnxruntime', 'onnx', 'av', 'capnp', 'zstandard', 'openpilot', 'opendbc', 'cereal', 'tinygrad'}

  def test_modules_import_only_numpy_and_the_standard_library_at_load(self):
    """A bare Mac with numpy can run the link bench: everything heavier is imported where it is used."""
    for path in sorted(PACKAGE.glob('*.py')):
      for node in ast.parse(path.read_text()).body:
        names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''] if isinstance(node, ast.ImportFrom) else []
        for name in names:
          self.assertNotIn(name.split('.')[0], self.OPTIONAL, f"{path.name} imports {name} at module load")

  def test_nothing_in_the_driving_software_refers_to_the_bench(self):
    pattern = re.compile(r'jetlink_bench|rivpilot\.jetlink')
    offenders = [str(path.relative_to(ROOT)) for top in ('openpilot', 'system', 'common', 'release', 'scripts')
                 for path in (ROOT / top).rglob('*') if path.suffix in ('.py', '.sh', '.json', '.toml') and path.is_file()
                 and 'third_party' not in path.parts and pattern.search(path.read_text(errors='ignore'))]
    self.assertEqual(offenders, [])

  def test_no_model_weights_recordings_or_results_anywhere_under_the_tools(self):
    """Recursively, at any depth: only source, pins and docs. A pack, a result or a weight file dropped in fails here."""
    allowed = {'.py', '.json', '.md'}
    stray = [str(p.relative_to(PACKAGE)) for p in PACKAGE.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in allowed]
    self.assertEqual(stray, [])
    # pins.json is the one JSON file: a report or a pack.json saved beside the code is a result, not source
    self.assertEqual(sorted(p.name for p in PACKAGE.rglob('*.json')), ['pins.json'])
    artifacts = {'.onnx', '.npz', '.npy', '.u8', '.hevc', '.zst', '.bz2', '.dmg', '.gz', '.pkl', '.mlmodelc', '.mlpackage', '.engine', '.log', '.csv'}
    found = [str(p.relative_to(ROOT)) for p in (ROOT / 'tools' / 'rivpilot').rglob('*')
             if '__pycache__' not in p.parts and (p.suffix in artifacts or p.name in ('frames.u8', 'pack.json', 'rlog'))]
    self.assertEqual(found, [])
    # and nothing of the kind is tracked by git anywhere in the tools tree
    tracked = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '--', 'tools/rivpilot'], capture_output=True, text=True)
    if tracked.returncode == 0:
      self.assertEqual([name for name in tracked.stdout.split() if Path(name).suffix in artifacts], [])

  def test_the_package_ships_inert(self):
    """The release build copies tracked files, so this package can land on a device. It must do nothing there:
    no process is told to run it and importing it starts nothing."""
    for path in sorted(PACKAGE.rglob('*.py')):
      tree = ast.parse(path.read_text())
      top_level_calls = [node for node in tree.body if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)]
      if path.name != '__main__.py':
        self.assertEqual(top_level_calls, [], f"{path.name} runs code at import")
    manifests = [ROOT / 'openpilot' / 'system' / 'manager' / 'process_config.py', ROOT / 'system' / 'manager' / 'process_config.py']
    for manifest in manifests:
      if manifest.exists():
        self.assertNotIn('jetlink', manifest.read_text().lower())


@unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to drive its real client over a socket')
class TestLoopback(Case):
  """JetLink's own client, unchanged, against the synthetic stand-in over a real TCP socket."""

  def link(self, server):
    return backends.LinkBackend('127.0.0.1', server.port, '0' * 64, 1, JETLINK_DIR)

  def serve(self, **kwargs):
    from tools.rivpilot.jetlink_bench.loopback import LoopbackServer
    return LoopbackServer(JETLINK_DIR, **kwargs)

  def test_the_checkout_is_the_pinned_one(self):
    assert JETLINK_DIR is not None
    pins.verify_checkout(JETLINK_DIR)
    self.assertEqual(backends.import_jetlink(JETLINK_DIR, 'jetlink.protocol').VERSION, pins.load()['jetlink']['protocol'])
    package = backends.import_jetlink(JETLINK_DIR)
    self.assertEqual(package.__version__, pins.load()['jetlink']['version'])
    self.assert_in(Path(JETLINK_DIR).resolve() / 'jetlink', Path(package.__file__).resolve().parents)

  def test_the_wire_gives_the_in_process_answers(self):
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 60)
    unpaced = timing.Thresholds(rate_hz=0.0)
    with self.serve() as server:
      link = self.link(server)
      try:
        self.assertEqual(link.layout.warped_shape, SYNTHETIC_LAYOUT.warped_shape)
        self.assertEqual(link.layout.hidden_range, SYNTHETIC_LAYOUT.hidden_range)
        self.assertEqual((link.info['backend'], link.info['protocol']), ('loopback', 3))
        state = runner.state_check(link, source, n=12)
        frames, over_the_wire = runner.run(link, source, unpaced, hold_s=5.0, keep_outputs=True)
      finally:
        link.close()
    self.assertTrue(state['passed'])
    self.assertEqual(statuses(frames), [timing.OK] * 60)
    in_process = runner.run(SyntheticBackend(sleep=lambda seconds: None), source, unpaced, hold_s=5.0, keep_outputs=True)[1]
    np.testing.assert_array_equal(over_the_wire, in_process)

  def test_paced_run_sees_late_missing_and_not_finite_replies(self):
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 60)
    with self.serve(latency_ms=lambda index: 70.0 if index == 10 else 1.0, faults={30: 'missing', 45: 'not_finite'}) as server:
      link = self.link(server)
      try:
        frames, _ = runner.run(link, source, THRESHOLDS, hold_s=THRESHOLDS.lost_s)
      finally:
        link.close()
    by_status = {status: [f.index for f in frames if f.status == status] for status in timing.STATUSES}
    # the server counts the frames it receives: slots skipped while the loop waited shift the later faults by that many frames
    def sent_before(index: int) -> int:
      return index - sum(i < index for i in by_status[timing.SKIPPED])

    self.assertEqual([sent_before(i) for i in by_status[timing.LATE]], [10])
    self.assertEqual([sent_before(i) for i in by_status[timing.MISSING]], [30])
    self.assertEqual([sent_before(i) for i in by_status[timing.NOT_FINITE]], [45])
    self.assertGreaterEqual(len(by_status[timing.SKIPPED]), 3)
    self.assertEqual(by_status[timing.ERROR] + by_status[timing.STALE], [])
    self.assertEqual(frames[-1].status, timing.OK)
    self.assertEqual([e['reason'] for e in timing.summarize(frames, THRESHOLDS)['handovers']], ['lost'])

  def test_a_reply_for_the_wrong_frame_is_stale_and_ends_the_link(self):
    with self.serve(faults={7: 'stale'}) as server:
      link = self.link(server)
      try:
        frames, _ = runner.run(link, runner.SyntheticSource(SYNTHETIC_LAYOUT, 20), timing.Thresholds(rate_hz=0.0), hold_s=5.0)
      finally:
        link.close()
    self.assertEqual((len(frames), frames[-1].status), (8, timing.STALE))
    verdict = runner.verdict(frames, 20, timing.Thresholds(rate_hz=0.0))
    self.assertFalse(verdict['passed'])
    self.assert_in('truncated run: ended after 8 of 20 frames', verdict['problems'][0])

  def test_a_wait_shorter_than_the_lost_link_time_is_a_timeout(self):
    with self.serve(latency_ms=lambda index: 1.0, faults={12: 'missing'}) as server:
      link = self.link(server)
      try:
        frames, _ = runner.run(link, runner.SyntheticSource(SYNTHETIC_LAYOUT, 40), THRESHOLDS, hold_s=0.1)
      finally:
        link.close()
    missing = [f for f in frames if f.status == timing.MISSING]
    self.assertEqual(len(missing), 1)
    waited = missing[0].waited_ms
    assert waited is not None
    self.assertLess(waited, THRESHOLDS.lost_s * 1e3)
    summary = timing.summarize(frames, THRESHOLDS)
    self.assertEqual((summary['timeouts_short_of_lost_link'], summary['lost_link_frames']), (1, 0))
    self.assertEqual(len(frames), 40)

  def test_the_loopback_refuses_a_checkout_that_is_not_the_pin(self):
    assert JETLINK_DIR is not None
    from tools.rivpilot.jetlink_bench.loopback import LoopbackServer
    off_pin = {'jetlink': {**pins.load()['jetlink'], 'commit': '0' * 40}}
    with self.assertRaisesRegex(BackendError, 'not the pinned JetLink checkout'):
      backends.import_jetlink(JETLINK_DIR, 'jetlink.protocol', off_pin)
    with self.assertRaisesRegex(BackendError, 'never imported from anywhere else'):
      LoopbackServer(None)
    with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(BackendError, 'not the pinned JetLink checkout'):
      LoopbackServer(directory)

  def test_a_repeated_output_and_a_dropped_connection(self):
    with self.serve(faults={5: 'repeat', 9: 'drop'}) as server:
      link = self.link(server)
      try:
        frames, _ = runner.run(link, runner.SyntheticSource(SYNTHETIC_LAYOUT, 20), timing.Thresholds(rate_hz=0.0), hold_s=1.0)
      finally:
        link.close()
    self.assertEqual((frames[5].status, frames[5].note), (timing.STALE, 'output repeats the previous frame'))
    self.assertEqual((len(frames), frames[-1].status), (10, timing.ERROR))

  def test_no_server_is_a_backend_error(self):
    with self.serve() as server:
      port = server.port
    with self.assertRaisesRegex(BackendError, 'no usable JetLink server'):
      backends.LinkBackend('127.0.0.1', port, '0' * 64, 1, JETLINK_DIR)
