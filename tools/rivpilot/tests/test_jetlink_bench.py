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
from typing import Any

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, private, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, Backend, BackendError, ReferenceBackend, Reply, SyntheticBackend
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_NBYTES, SYNTHETIC_SHA256, SyntheticModel, zero_hidden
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


RUNNER = {'revision': 'a' * 40, 'dirty': False, 'package_sha256': 'c' * 64, 'run_id': 'unit', 'started_utc': '2000-01-01T00:00:00+00:00'}


def inputs_for(n: int, sha256: str = 'e' * 64, kind: str = 'pack', source_frames: int | None = None, source_sha256: str | None = None) -> dict:
  """The inputs record of a whole run: every frame asked for was sent and answered."""
  return {'sha256': sha256, 'source_sha256': source_sha256 or sha256, 'source_frames': n if source_frames is None else source_frames,
          'frames_requested': n, 'frames_attempted': n, 'attempted_sha256': sha256, 'frames_sent': n, 'sent_sha256': sha256,
          'frames_send_unknown': 0, 'frames_not_sent': 0, 'frames_receive_failed': 0, 'frames_skipped': 0, 'frames_not_reached': 0,
          'frames_answered': n, 'answered_sha256': sha256, 'kind': kind, 'recorded': kind == 'pack'}


REFERENCE = {'backend': 'onnxruntime-cpu', 'layout': 'stateful', 'sha256': 'a' * 64, 'checkpoint': 'unit', 'nbytes': 1000}
# a server's record as LinkBackend writes it, for a hello that states neither its release nor its protocol
PINNED_JETLINK = pins.load()['jetlink']
PACKED = np.array([0] * 10 + [0.4, 0.675], np.float32)   # packed inputs with nothing in them but two action times on the plan
HANDSHAKE: dict[str, Any] = {'version_stated': False, 'protocol_stated': False, 'pinned_version': PINNED_JETLINK['version'],
                             'pinned_protocol': PINNED_JETLINK['protocol']}
SERVER_INFO: dict[str, Any] = {'backend': 'coreml', 'transport': 'tcp', 'stand_in': False, 'server_verified': False, 'sha256': 'a' * 64,
                               'requested_sha256': 'a' * 64, 'nbytes': 1000, 'checkpoint': 'unit', 'server_version': None, 'server_protocol': None,
                               'client_version': PINNED_JETLINK['version'], 'protocol': PINNED_JETLINK['protocol'], 'handshake': dict(HANDSHAKE)}
STAND_IN_INFO = {'backend': 'synthetic', 'stand_in': True, 'sha256': SYNTHETIC_SHA256}


def whole_run_inputs(source, n: int) -> dict:
  """The inputs record of a run that sent the first `n` frames of `source` and had every one answered."""
  digests = runner.frame_digests(source, n)
  inputs = runner.input_identity(source, n, digests)
  frames = [timing.Frame(index, source.get(index)[0], timing.OK, 0.0, 0.0, 1.0, submission=timing.CONFIRMED) for index in range(n)]
  # as the bench does: a pack's own account first, the log beside its frames included
  described = {'logged': source.logged_identity()} if hasattr(source, 'logged_identity') else {}
  return {**described, **inputs, **runner.coverage_identity(inputs, source.warped_shape, digests, frames)}


def refused_by_parser(*argv: str) -> str:
  """The reason argparse gave for refusing these arguments (it exits with status 2 and says why on stderr)."""
  stderr = io.StringIO()
  with contextlib.redirect_stderr(stderr):
    try:
      cli.main(list(argv))
    except SystemExit as e:
      if e.code == 2:
        return stderr.getvalue().strip().splitlines()[-1].split('error: ', 1)[-1]
      raise
  raise AssertionError(f"{argv} was accepted")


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
    # these are the rules for a model under way: all of it past the model's first twenty frames, which have their own
    self.assertEqual(timing.handovers(self.frames({30, 31, 32, 33}, 100), THRESHOLDS), [])
    self.assertEqual(timing.handovers(self.frames({30, 31, 32, 33, 34}, 100), THRESHOLDS),
                     [{'index': 34, 'frame_id': 34, 'reason': 'behind', 'rule': 'in_a_row', 'frame_of_model': 35}])
    # twenty held frames inside ten seconds, never five in a row, are tolerated; the twenty-first is not
    spread = set(range(24, 184, 8))
    self.assertEqual(len(spread), 20)
    self.assertEqual(timing.handovers(self.frames(spread, 220), THRESHOLDS), [])
    self.assertEqual(timing.handovers(self.frames(spread | {188}, 220), THRESHOLDS),
                     [{'index': 188, 'frame_id': 188, 'reason': 'behind', 'rule': 'window', 'frame_of_model': 189}])
    # the same twenty-one spread over more than ten seconds are tolerated
    self.assertEqual(timing.handovers(self.frames(set(range(24, 24 + 21 * 12, 12)), 300), THRESHOLDS), [])

  def missing(self, waited_ms: float | None) -> list[timing.Frame]:
    frames = self.frames({50}, 100, timing.MISSING)
    frames[50].latency_ms = frames[50].slot_latency_ms = None
    frames[50].waited_ms = waited_ms
    return frames

  def test_a_lost_link_is_the_client_deadline_not_any_timeout(self):
    lost = [{'index': 50, 'frame_id': 50, 'reason': 'lost', 'rule': 'lost', 'frame_of_model': 51}]
    self.assertEqual(timing.handovers(self.missing(200.0), THRESHOLDS), lost)
    self.assertEqual(timing.handovers(self.missing(None), THRESHOLDS), lost)     # how long is unknown: not assumed short
    # a bench that stopped waiting after 100 ms has timed out; the frame is held, the link is not lost
    short = self.missing(100.0)
    self.assertEqual(timing.handovers(short, THRESHOLDS), [])
    summary = timing.summarize(short, THRESHOLDS)
    self.assertEqual((summary['timeouts_short_of_lost_link'], summary['lost_link_frames'], summary['missed_deadlines']), (1, 0, 1))
    self.assertEqual(timing.summarize(self.missing(200.0), THRESHOLDS)['lost_link_frames'], 1)
    # five short timeouts in a row are still a host that is behind
    behind = self.frames({30, 31, 32, 33, 34}, 60, timing.MISSING)
    for frame in behind[30:35]:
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
                                         timing.ERROR: 0, timing.SKIPPED: 3, timing.MALFORMED: 0})
    # the link is lost at the missing reply. The model that rejoins is in its first twenty frames at each stale reply,
    # where one held frame hands back, and an output that is not finite hands back wherever it comes
    self.assertEqual([(e['index'], e['rule']) for e in summary['handovers']], [(20, 'lost'), (40, 'proving'), (60, 'proving'), (80, 'bad_output')])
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
    self.assertIsNone(timing.summarize(frames, THRESHOLDS)['would_hold_big_model'])   # no frames say nothing either way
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
    # the fourth frame of a model is the first that hands back if held; the run is rejected for being cut short either way
    self.assertEqual([(e['index'], e['rule']) for e in timing.handovers(frames, THRESHOLDS)], [(3, 'proving')])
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
    refusal = refused_by_parser('bench', '--backend', 'synthetic', '--n', '0', '--require-hold')
    self.assertEqual(refusal, "argument --n: '0' is out of range: it must be at least 1")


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
    with self.assertRaisesRegex(BackendError, 'state check, pass A, frame 1003: missing'):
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
        writer.add(frame_id, np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), PACKED, {'mono_time': np.int64(frame_id * 50_000_000)})
      writer.close()
      described = Pack(Path(directory) / 'pack').describe()
    self.assertEqual((described['continuity']['frames_without_a_model_run'], described['continuity']['clock_checked']), (1, True))


class TestCompare(Case):
  SLICES = {'plan': (0, 990), 'lead_prob': (990, 993), 'hidden_state': (993, 1000)}
  MODEL = {'onnx': 'a' * 64}

  def run_data(self, outputs: np.ndarray, inputs: str | dict = 'e' * 64, first: int = 500, **changes) -> dict:
    n = len(outputs)
    run = {'outputs': outputs, 'frame_id': np.arange(n) + first, 'status': np.array([timing.OK] * n, dtype='U16'), 'slices': dict(self.SLICES),
           'output_nelem': 1000, 'hidden_range': (993, 1000), 'name': 'unit', 'backend': dict(REFERENCE),
           'inputs': inputs if isinstance(inputs, dict) else inputs_for(n, inputs),
           'model': dict(self.MODEL), 'verification': compare.VERIFIED_LOCALLY, 'runner': dict(RUNNER), 'frames_requested': n,
           'mode': 'throughput', 'verdict': {'passed': True, 'problems': []}}
    if changes.get('name') == 'synthetic' and not {'slices', 'output_nelem', 'hidden_range'} & set(changes):
      # a record under the stand-in's name is laid out as the stand-in's outputs are
      run.update(outputs=np.ascontiguousarray(outputs[:, :SYNTHETIC_LAYOUT.output_nelem]), output_nelem=SYNTHETIC_LAYOUT.output_nelem,
                 hidden_range=SYNTHETIC_LAYOUT.hidden_range, slices=dict(SYNTHETIC_LAYOUT.output_slices))
    run.update(changes)
    return run

  def pinned_run(self, key: str = 'cheddar', n: int = 40, **changes) -> dict:
    """A run of a pinned single-graph model as the local reference records it: its hash, checkpoint, kind and width."""
    entry = pins.model(key)
    width, sha256 = entry['output_nelem'], entry['files']['onnx']['sha256']
    outputs = np.random.default_rng(4).normal(size=(n, width)).astype(np.float32)
    declared = backends.pinned_layout(key)   # the layout the pin declares: a record of a pinned model carries no other
    assert declared is not None
    outputs[:, slice(*declared[1])] = 0
    run = self.run_data(outputs, name=key, model={'onnx': sha256}, output_nelem=width, hidden_range=declared[1], slices=dict(declared[0]),
                        backend={**REFERENCE, 'sha256': sha256, 'checkpoint': entry['checkpoint'], 'layout': entry['layout'],
                                 'nbytes': entry['files']['onnx']['nbytes']})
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
    result = compare.parity(self.run_data(self.outputs), self.run_data(other, inputs='f' * 64, first=539))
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
    cut = {**inputs_for(40), 'frames_attempted': 25, 'frames_sent': 25, 'frames_not_reached': 15, 'frames_answered': 25,
           'attempted_sha256': 'd' * 64, 'sent_sha256': 'd' * 64, 'answered_sha256': 'd' * 64}
    truncated = self.run_data(self.outputs[:25], frames_requested=40)
    truncated['inputs'] = cut
    result = compare.parity(self.run_data(self.outputs), truncated)
    self.assert_in('b: of 40 frames asked for, 25 were sent (0 may have been, 0 were not, 0 skipped, 15 not reached) and 25 answered: '
                   + 'the outputs do not stand for what was asked',
                   result['problems'])
    self.assert_in('b: 25 frames recorded of 40 asked for', result['problems'])
    both_short = compare.parity(self.run_data(self.outputs[:4]), self.run_data(self.outputs[:4].copy()))
    self.assert_in('only 4 frames to compare, fewer than 10', both_short['problems'])
    self.assert_in('only 5 frames to compare', ' '.join(compare.parity(self.run_data(self.outputs), self.run_data(self.outputs.copy()), warmup=35)['problems']))
    self.assertFalse(compare.parity(self.run_data(self.outputs[:0]), self.run_data(self.outputs[:0]))['passed'])

  def test_different_layouts_or_models_are_not_compared(self):
    moved = self.run_data(self.outputs.copy(), slices={'plan': (0, 990), 'lead_prob': (990, 992), 'hidden_state': (993, 1000)})
    self.assert_in('the two runs lay their outputs out differently', compare.parity(self.run_data(self.outputs), moved)['problems'])
    other_model = self.run_data(self.outputs.copy(), model={'onnx': 'b' * 64}, backend={**REFERENCE, 'sha256': 'b' * 64})
    self.assert_in('are not the same model files', ' '.join(compare.parity(self.run_data(self.outputs), other_model)['problems']))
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
      run = self.run_data(outputs, inputs=whole_run_inputs(pack, 30))
      result = compare.versus_logged(run, pack, warmup=5)
      # an action head beside the plan (and no lead, whose place it takes here): outside the hidden range, which is zero
      with_action = {'plan': (0, 990), 'action': (990, 992), 'hidden_state': (993, 1000)}
      from_action_head = compare.versus_logged({**run, 'slices': with_action}, pack, warmup=5)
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
      result = compare.versus_logged(self.run_data(outputs, inputs=whole_run_inputs(one_lead, 30)), one_lead, warmup=5)
      nothing = compare.versus_logged(self.run_data(outputs, inputs=whole_run_inputs(no_lead, 30)), no_lead, warmup=5)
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
      gappy = self.run_data(outputs, inputs=whole_run_inputs(pack, 30))
      gappy['status'][7] = timing.MISSING
      self.assert_in('frames without a valid answer', ' '.join(compare.versus_logged(gappy, pack, warmup=5)['problems']))
      short = compare.versus_logged(self.run_data(outputs[:20], inputs=whole_run_inputs(pack, 30), frames_requested=30), pack, warmup=5)
      self.assertFalse(short['valid'])
      all_warmup = compare.versus_logged(self.run_data(outputs, inputs=whole_run_inputs(pack, 30)), pack, warmup=100)
      self.assert_in('all inside the warmup', all_warmup['problems'][0])

  def test_outputs_file_round_trip(self):
    outputs = np.arange(128, dtype=np.float32).reshape(2, 64)
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / 'out.npz'
      inputs = whole_run_inputs(runner.SyntheticSource(SYNTHETIC_LAYOUT, 2), 2)
      args = ([7, 8], [timing.OK, timing.LATE], SYNTHETIC_LAYOUT, dict(STAND_IN_INFO), inputs, {'synthetic': SYNTHETIC_SHA256},
              dict(RUNNER, revision='b' * 40), 2, 'throughput', {'passed': True, 'problems': []}, compare.STAND_IN)
      compare.save_outputs(path, outputs, *args)
      loaded = compare.load_outputs(path)
      self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
      with self.assertRaises(FileExistsError):
        compare.save_outputs(path, outputs, *args)
      with self.assertRaisesRegex(ValueError, 'no identity of the inputs'):
        compare.save_outputs(Path(directory) / 'anonymous.npz', outputs, *args[:4], {}, *args[5:])
      self.assertFalse((Path(directory) / 'anonymous.npz').exists())
      # a file from before outputs said what they answer cannot be compared
      old = Path(directory) / 'old.npz'
      np.savez_compressed(old, outputs=outputs, frame_id=np.array([7, 8]), status=np.array(['ok', 'late']),
                          meta=json.dumps({'name': 'x', 'output_slices': {}, 'hidden_range': None, 'backend': {}}))
      with self.assertRaisesRegex(ValueError, 'lack the verdict of their run'):
        compare.load_outputs(old)
    np.testing.assert_array_equal(loaded['outputs'], outputs)
    self.assertEqual((list(loaded['frame_id']), loaded['slices']['hidden_state'], loaded['hidden_range']), ([7, 8], (48, 64), (48, 64)))
    self.assertEqual((loaded['inputs']['sha256'], loaded['runner']['revision'], loaded['mode'], list(loaded['status'])),
                     (inputs['sha256'], 'b' * 40, 'throughput', ['ok', 'late']))

  def test_the_identity_of_part_of_a_source_is_not_the_whole_sources(self):
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 30)
    whole, part = runner.input_identity(source, 30), runner.input_identity(source, 20)
    self.assertEqual(whole['sha256'], whole['source_sha256'])
    self.assertNotEqual(whole['sha256'], part['sha256'])
    self.assertEqual((part['source_sha256'], part['frames_requested'], part['source_frames']), (whole['sha256'], 20, 30))
    self.assertNotIn('frames_sent', part)   # what was sent is not known until the run is over
    # the identity is of the frames themselves: the first 20 of 30 are the same input as a source of exactly those 20
    self.assertEqual(part['sha256'], runner.input_identity(runner.SyntheticSource(SYNTHETIC_LAYOUT, 20), 20)['sha256'])
    self.assertEqual((whole['kind'], whole['recorded']), ('synthetic', False))
    with self.assertRaises(ValueError):
      runner.input_identity(source, 31)
    self.assertNotEqual(whole['sha256'], runner.input_identity(runner.SyntheticSource(SYNTHETIC_LAYOUT, 30, seed=1), 30)['sha256'])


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
      self.assertEqual((report['inputs']['frames_sent'], report['model']['files']), (30, {'synthetic': SYNTHETIC_SHA256}))
      self.assertEqual((report['model']['verification'], report['inputs']['kind'], report['inputs']['recorded']), (compare.STAND_IN, 'synthetic', False))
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
      code, said = self.main('bench', '--backend', 'synthetic', '--synthetic-latency-ms', '1', '--rate', '20', '--n', '20', '--require-hold',
                             '--out', str(Path(directory) / 'paced.json'))
      report = strict_json((Path(directory) / 'paced.json').read_text())
    self.assert_in('cadence run', said)
    self.assertEqual(report['summary']['mode'], 'cadence')
    self.assertEqual(code, 0 if report['verdict']['passed'] else 1)
    self.assertIsNotNone(report['summary']['slot_to_reply_ms'])


class TestFailClosed(Case):
  """One frame with no valid answer is a hole in the evidence: the run is rejected, with or without --require-hold."""

  def test_one_missing_or_not_finite_reply_among_thirty_rejects_the_run(self):
    for fault, hold, said in (('missing', 0.1, '1 frames got no reply'), ('missing', 0.2, '1 frames got no reply'),
                              ('not_finite', 0.2, '1 frames got an output that is not finite')):
      frames, _ = paced(faults={10: fault}, n=30, hold_s=hold)
      self.assertEqual(sum(f.status in (timing.MISSING, timing.NOT_FINITE) for f in frames), 1)
      for require_hold in (False, True):
        verdict = runner.verdict(frames, 30, THRESHOLDS, require_hold=require_hold)
        self.assertFalse(verdict['passed'], (fault, hold, require_hold))
        self.assert_in(said, ' '.join(verdict['problems']))

  def test_late_replies_alone_are_left_to_the_handover_rules(self):
    frames, _ = paced(lambda index: 48.0 if index in (21, 27) else 30.0, n=30)
    self.assertEqual(statuses(frames).count(timing.LATE), 2)
    self.assertTrue(runner.verdict(frames, 30, THRESHOLDS, require_hold=True)['passed'])
    # and those rules are stricter with a model's first twenty frames: one late reply among them hands back
    early, _ = paced(lambda index: 48.0 if index == 5 else 30.0, n=30)
    self.assertTrue(runner.verdict(early, 30, THRESHOLDS)['passed'])
    self.assert_in('a comma would have handed back', ' '.join(runner.verdict(early, 30, THRESHOLDS, require_hold=True)['problems']))

  def test_a_rate_that_is_not_a_number_is_never_a_passing_run(self):
    frames, _ = paced(n=30)
    for rate in (float('nan'), float('inf'), -1.0):
      thresholds = timing.Thresholds(rate_hz=rate)
      for require_hold in (False, True):
        self.assertFalse(runner.verdict(frames, 30, thresholds, require_hold=require_hold)['passed'], rate)
      with self.assertRaisesRegex(ValueError, 'neither a pace nor none'):
        runner.run(SyntheticBackend(sleep=lambda s: None), runner.SyntheticSource(SYNTHETIC_LAYOUT, 5), thresholds)
    with self.assertRaisesRegex(ValueError, 'is not a wait'):
      runner.run(SyntheticBackend(sleep=lambda s: None), runner.SyntheticSource(SYNTHETIC_LAYOUT, 5), THRESHOLDS, hold_s=float('nan'))

  def test_numbers_on_the_command_line_are_finite_and_in_range(self):
    bench = ('bench', '--backend', 'synthetic', '--n', '30')
    for flag, value, why in (('--rate', 'nan', 'not a finite number'), ('--rate', 'inf', 'not a finite number'), ('--rate', '-1', 'at least 0'),
                             ('--hold', 'nan', 'not a finite number'), ('--hold', '0', 'it must be at least 1'), ('--state-tolerance', 'nan', 'not a finite'),
                             ('--state-tolerance', '-1', 'at least 0'), ('--synthetic-latency-ms', 'nan', 'not a finite'),
                             ('--synthetic-latency-ms', 'inf', 'not a finite'), ('--warmup', '-5', 'at least 0'), ('--state-check', '-3', 'at least 0'),
                             ('--n', '0', 'at least 1'), ('--n', '1.5', 'not a whole number'), ('--threads', '0', 'at least 1'),
                             ('--port', '70000', 'at most 65535'), ('--seed', '-1', 'at least 0'), ('--nbytes', '0', 'at least 1')):
      for extra in ((), ('--require-hold',)):
        self.assert_in(why, refused_by_parser(*bench, flag, value, *extra), (flag, value))
    for flag, value in (('--warmup', '-1'), ('--parity-warmup', '-1'), ('--min-frames', '0')):
      self.assert_in('out of range', refused_by_parser('compare', 'x.npz', '--against', 'y.npz', flag, value))
    for flag, value in (('--skip-frames', '-1'), ('--max-frames', '0'), ('--lat-action-t', 'nan'), ('--long-action-t', '0')):
      self.assertTrue(refused_by_parser('make-pack', 'seg', '--out', 'x', flag, value))
    self.assert_in('not a finite', refused_by_parser('loopback', '--jetlink-dir', 'x', '--latency-ms', 'nan'))
    # counts that only make sense against the run's length
    with self.assertRaisesRegex(SystemExit, 'leaves none of the 30 frames to time'):
      cli.main([*bench, '--rate', '0', '--warmup', '30'])
    with self.assertRaisesRegex(SystemExit, '--state-check 31'):
      cli.main([*bench, '--rate', '0', '--state-check', '31'])
    with self.assertRaisesRegex(SystemExit, '--state-check 1'):
      cli.main([*bench, '--rate', '0', '--state-check', '1'])
    # the same refusals for a caller that builds its arguments by hand and never meets the parser
    for name, value in (('rate', float('nan')), ('hold', float('nan')), ('state_tolerance', float('inf'))):
      args = types.SimpleNamespace(rate=20.0, n=30, hold=None, state_tolerance=0.0, synthetic_latency_ms=0.0, require_hold=True)
      setattr(args, name, value)
      with self.assertRaisesRegex(SystemExit, 'every number must be finite'):
        cli.cmd_bench(args)


class TestAtomicReset(Case):
  """A reset is part of its frame. If the frame is rejected, the reset did not happen."""
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 8)

  def rejected_reset_leaves_no_trace(self, make, spoil, state_of):
    clean = make()
    spoiled = make()
    expected = [clean[0].infer(*self.SOURCE.get(i), reset=i == 0, hold_s=1).output for i in range(4)]
    got = [spoiled[0].infer(*self.SOURCE.get(i), reset=i == 0, hold_s=1).output for i in range(2)]
    before = state_of(spoiled)
    self.assertTrue(any(value.any() for value in before.values()))
    spoil(spoiled, True)
    self.assertTrue(spoiled[0].infer(*self.SOURCE.get(6), reset=True, hold_s=1).not_finite)
    after = state_of(spoiled)
    for name, value in before.items():
      np.testing.assert_array_equal(after[name], value, err_msg=name)
    spoil(spoiled, False)
    got += [spoiled[0].infer(*self.SOURCE.get(i), reset=False, hold_s=1).output for i in (2, 3)]
    for a, b in zip(expected, got, strict=True):
      np.testing.assert_array_equal(a, b)
    # and a reset on a frame that is accepted does reset
    fresh = make()
    np.testing.assert_array_equal(spoiled[0].infer(*self.SOURCE.get(0), reset=True, hold_s=1).output,
                                  fresh[0].infer(*self.SOURCE.get(0), reset=True, hold_s=1).output)

  def test_stateful(self):
    helper = TestRecurrentState()
    self.rejected_reset_leaves_no_trace(helper.stateful, lambda made, on: setattr(made[1], 'spoil', 'next_state_b' if on else None),
                                        lambda made: {name: value.copy() for name, value in made[0].state.items()})

  def test_queued(self):
    helper = TestRecurrentState()
    self.rejected_reset_leaves_no_trace(helper.queued, lambda made, on: setattr(made[1], 'spoil', 'outputs' if on else None),
                                        lambda made: {'img_q': made[2].img_q.copy(), 'prev_feat': made[2].prev_feat.copy()})

  def split(self):
    layout = backends.Layout(name='split', warped_shape=SYNTHETIC_LAYOUT.warped_shape, packed_nelem=12, output_nelem=16, hidden_range=(2, 6),
                             output_slices={'hidden_state': (2, 6), 'plan': (10, 16)})
    height, width = layout.warped_shape[-2:]

    def see(feed):
      mean = feed['img'].astype(np.float32).mean() / 255 + feed['big_img'].astype(np.float32).mean() / 255
      return {'outputs': np.full((1, 10), mean, np.float32) + np.arange(10, dtype=np.float32)}

    def decide(feed):
      return {'outputs': np.full((1, 6), feed['features_buffer'].sum() + feed['desire_pulse'].sum(), np.float32)}

    images = [FakeTensor(name, 'tensor(uint8)', (1, 12, height, width)) for name in ('img', 'big_img')]
    vision = FakeSession(images, ['outputs'], see)
    policy = FakeSession([FakeTensor('desire_pulse', 'tensor(float)', (1, 3, 8)), FakeTensor('traffic_convention', 'tensor(float)', (1, 2)),
                          FakeTensor('features_buffer', 'tensor(float)', (1, 3, 4))], ['outputs'], decide)
    backend = backends.SplitReferenceBackend.__new__(backends.SplitReferenceBackend)
    backend.vision, backend.policy, backend.layout, backend.info = vision, policy, layout, {}
    backend.hidden, backend.steps, backend.feat_dim, backend.desire_len, backend.takes_action_t = (2, 6), 3, 4, 8, False
    backend.n_vision, backend.n_policy = 10, 6
    backend.img_q, backend.feat_q, backend.desire_q = backend._empty()
    return backend, policy

  def test_split(self):
    self.rejected_reset_leaves_no_trace(self.split, lambda made, on: setattr(made[1], 'spoil', 'outputs' if on else None),
                                        lambda made: {'img_q': made[0].img_q.copy(), 'feat_q': made[0].feat_q.copy(), 'desire_q': made[0].desire_q.copy()})

  def test_synthetic(self):
    for fault in ('not_finite', 'missing'):
      backend = SyntheticBackend(faults={2: fault}, sleep=lambda s: None)
      for i in range(2):
        backend.infer(*self.SOURCE.get(i), reset=i == 0, hold_s=1)
      before = backend.model.state.copy()
      self.assertIsNone(backend.infer(*self.SOURCE.get(6), reset=True, hold_s=1).output)
      np.testing.assert_array_equal(backend.model.state, before)

  def test_the_run_keeps_asking_for_its_reset_until_a_frame_is_accepted(self):
    seen: list[bool] = []

    class Watching(SyntheticBackend):
      def infer(self, frame_id, warped, packed, reset, hold_s):
        seen.append(reset)
        return super().infer(frame_id, warped, packed, reset, hold_s)

    stale = Watching(faults={0: 'not_finite', 1: 'not_finite'}, sleep=lambda s: None)
    for i in range(3):
      SyntheticBackend.infer(stale, *self.SOURCE.get(i + 3), reset=False, hold_s=1)   # history from before the run
    stale.index = 0
    frames, outputs = runner.run(stale, self.SOURCE, timing.Thresholds(rate_hz=0.0), keep_outputs=True)
    self.assertEqual(seen[:4], [True, True, True, False])
    clean = runner.run(SyntheticBackend(sleep=lambda s: None), self.SOURCE, timing.Thresholds(rate_hz=0.0), keep_outputs=True)[1]
    assert outputs is not None and clean is not None
    # frame 2 was the first accepted: it was answered from a reset state, not from the history before the run
    fresh = SyntheticBackend(sleep=lambda s: None).infer(*self.SOURCE.get(2), reset=True, hold_s=1).output
    np.testing.assert_array_equal(outputs[2], fresh)
    self.assertFalse(runner.verdict(frames, 8, timing.Thresholds(rate_hz=0.0))['passed'])


class TestProvenance(Case):
  """Outputs are compared only when each side says in full what it is; a field that is absent never agrees with one that is absent."""

  def setUp(self):
    self.helper = TestCompare()
    self.helper.setUp()
    self.outputs = self.helper.outputs

  def run_data(self, outputs: np.ndarray | None = None, **changes: Any) -> dict:
    run = self.helper.run_data(self.outputs.copy() if outputs is None else outputs)
    run.update(changes)
    return run

  def test_a_complete_pair_is_compared(self):
    result = compare.parity(self.run_data(), self.run_data())
    self.assertTrue(result['passed'], result['problems'])
    self.assertEqual((result['inputs'], result['weights_verified_on_both_sides']), ({'kind': 'pack', 'recorded': True}, True))
    self.assertEqual(result['runners']['a']['package_sha256'], RUNNER['package_sha256'])

  def test_each_missing_piece_is_refused_even_when_missing_on_both_sides(self):
    full = self.run_data()
    cases = [('inputs', 'sha256', 'no identity of the inputs'), ('inputs', 'source_sha256', 'no identity of the source'),
             ('inputs', 'frames_sent', 'no count inputs.frames_sent'), ('inputs', 'source_frames', 'no count inputs.source_frames'),
             ('inputs', 'kind', 'recorded pack or synthetic'), ('inputs', 'recorded', 'recorded pack or synthetic'),
             ('runner', 'package_sha256', 'identity of the code'), ('runner', 'run_id', 'identity of the code'),
             ('runner', 'revision', 'no revision of the code'), ('runner', 'dirty', 'whether the code had local changes'),
             ('runner', 'started_utc', 'no time the run started'), ('inputs', 'frames_requested', 'no count inputs.frames_requested'),
             ('inputs', 'frames_skipped', 'no count inputs.frames_skipped'), ('inputs', 'frames_not_reached', 'no count inputs.frames_not_reached'),
             ('inputs', 'frames_answered', 'no count inputs.frames_answered'), ('inputs', 'sent_sha256', 'inputs.sent_sha256'),
             ('inputs', 'frames_attempted', 'no count inputs.frames_attempted'), ('inputs', 'attempted_sha256', 'inputs.attempted_sha256'),
             ('inputs', 'frames_send_unknown', 'no count inputs.frames_send_unknown'), ('inputs', 'frames_not_sent', 'no count inputs.frames_not_sent'),
             ('inputs', 'frames_receive_failed', 'no count inputs.frames_receive_failed'),
             ('inputs', 'answered_sha256', 'inputs.answered_sha256'), ('verdict', 'passed', 'no verdict'),
             ('verdict', 'problems', 'no verdict')]
    for section, key, said in cases:
      broken = {**full[section]}
      del broken[key]
      for both in (False, True):
        changed: dict[str, Any] = {section: dict(broken)}
        result = compare.parity(self.run_data(**changed) if both else self.run_data(), self.run_data(**changed))
        self.assertFalse(result['passed'], (section, key, both))
        self.assertEqual((result['frames_compared'], result['slices']), (0, {}))
        self.assert_in(said, ' '.join(result['problems']), (section, key))
    for key, value, said in (('model', {}, 'no sha256 for every model file'), ('model', {'onnx': 'synthetic'}, 'no sha256 for every model file'),
                             ('verification', None, 'how the model files were verified'), ('verification', 'trust me', 'how the model files were verified'),
                             ('mode', None, 'cadence or throughput'), ('frames_requested', None, 'frames asked for'),
                             ('inputs', None, 'no identity of the inputs'),
                             ('runner', None, 'identity of the code'), ('verdict', None, 'no verdict')):
      replaced: dict[str, Any] = {key: value}
      result = compare.parity(self.run_data(**replaced), self.run_data(**replaced))
      self.assertFalse(result['passed'], key)
      self.assert_in(said, ' '.join(result['problems']), key)
    for bad in ('', 'x', 'E' * 64, 'e' * 63, 0, None, True):
      inputs = {**full['inputs'], 'sha256': bad}
      self.assertFalse(compare.parity(self.run_data(inputs=inputs), self.run_data(inputs=dict(inputs)))['passed'], bad)
      counts = {**full['inputs'], 'frames_sent': bad}
      self.assertFalse(compare.parity(self.run_data(inputs=counts), self.run_data(inputs=dict(counts)))['passed'], bad)

  def test_the_outputs_of_a_rejected_run_are_not_compared(self):
    rejected = self.run_data(verdict={'passed': False, 'problems': ['state check failed: no sign that state is kept']})
    for a, b in ((self.run_data(), rejected), (rejected, self.run_data())):
      result = compare.parity(a, b)
      self.assertFalse(result['passed'])
      self.assert_in('the run was rejected when it was made: state check failed', ' '.join(result['problems']))
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory), self.outputs[:30])
      inputs = whole_run_inputs(pack, 30)
      against_log = compare.versus_logged(self.run_data(self.outputs[:30], inputs=inputs, verdict=rejected['verdict']), pack, warmup=5)
    self.assertFalse(against_log['valid'])
    self.assert_in('the run was rejected when it was made', ' '.join(against_log['problems']))

  def test_what_the_parity_rests_on_is_reported(self):
    server_said = self.run_data(verification=compare.REPORTED_BY_SERVER, backend=dict(SERVER_INFO))
    result = compare.parity(self.run_data(), server_said)
    self.assertTrue(result['passed'])   # the comparison a Mac run is for: but it says whose word the weights are
    self.assertFalse(result['weights_verified_on_both_sides'])
    self.assertEqual(result['model_verification'], {'a': compare.VERIFIED_LOCALLY, 'b': compare.REPORTED_BY_SERVER})
    made_up = {**self.run_data()['inputs'], 'kind': 'synthetic', 'recorded': False}
    self.assertEqual(compare.parity(self.run_data(inputs=made_up), self.run_data(inputs=dict(made_up)))['inputs'], {'kind': 'synthetic', 'recorded': False})

  def test_synthetic_frames_are_never_compared_with_a_log(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory), self.outputs[:30])
      true = whole_run_inputs(pack, 30)
      inputs = {**true, 'kind': 'synthetic', 'recorded': False}
      result = compare.versus_logged(self.run_data(self.outputs[:30], inputs=inputs), pack, warmup=5)
      recorded = compare.versus_logged(self.run_data(self.outputs[:30], inputs=true), pack, warmup=5)
    # refused whichever check meets it first: a synthetic run's identity is not a pack's, and its kind is not 'pack'
    self.assertEqual((result['valid'], result['frames_compared'], len(result['problems'])), (False, 0, 1))
    self.assertTrue(recorded['valid'], recorded['problems'])

  def test_nothing_is_saved_without_its_provenance(self):
    inputs = whole_run_inputs(runner.SyntheticSource(SYNTHETIC_LAYOUT, 2), 2)
    good: dict[str, Any] = {'inputs': inputs, 'model': {'synthetic': SYNTHETIC_SHA256}, 'runner': dict(RUNNER), 'requested': 2, 'mode': 'throughput',
            'verdict': {'passed': True, 'problems': []}, 'verification': compare.STAND_IN}
    without: dict[str, Any] = {'inputs': {k: v for k, v in inputs.items() if k != 'frames_sent'}, 'model': {}, 'runner': {}, 'requested': 0,
                               'mode': 'fast', 'verdict': {}, 'verification': 'unsaid'}
    with tempfile.TemporaryDirectory() as directory:
      for key, value in without.items():
        path = Path(directory) / f'{key}.npz'
        with self.assertRaisesRegex(ValueError, 'not written without their full provenance'):
          compare.save_outputs(path, np.zeros((2, 64), np.float32), [1, 2], ['ok', 'ok'], SYNTHETIC_LAYOUT, dict(STAND_IN_INFO), **{**good, key: value})
        self.assertFalse(path.exists())
      compare.save_outputs(Path(directory) / 'good.npz', np.zeros((2, 64), np.float32), [1, 2], ['ok', 'ok'], SYNTHETIC_LAYOUT, dict(STAND_IN_INFO), **good)
      loaded = compare.load_outputs(Path(directory) / 'good.npz')
      self.assertEqual(compare.provenance(loaded), [])
      # a file whose metadata lost a field after it was written is refused when read for comparison, not trusted
      with np.load(Path(directory) / 'good.npz') as data:
        arrays = {key: data[key] for key in data.files}
      meta = json.loads(str(arrays['meta']))
      del meta['inputs']['sha256'], meta['verdict']
      arrays['meta'] = np.array(json.dumps(meta))
      np.savez_compressed(Path(directory) / 'edited.npz', **arrays)
      edited = compare.load_outputs(Path(directory) / 'edited.npz')
      result = compare.parity(edited, compare.load_outputs(Path(directory) / 'edited.npz'), min_frames=1)
    self.assertFalse(result['passed'])
    self.assert_in('no identity of the inputs', ' '.join(result['problems']))

  def test_a_pack_must_record_its_identity(self):
    with tempfile.TemporaryDirectory() as directory:
      path = TestPack().write(Path(directory))
      meta = json.loads((path / 'pack.json').read_text())
      del meta['identity_sha256']
      (path / 'pack.json').unlink()
      (path / 'pack.json').write_text(json.dumps(meta))
      with self.assertRaisesRegex(ValueError, 'does not record its identity'):
        Pack(path)
      with self.assertRaisesRegex(SystemExit, 'cannot use the pack: .* does not record its identity'):
        cli.main(['bench', '--backend', 'synthetic', '--rate', '0', '--pack', str(path)])

  def test_a_failed_state_check_marks_the_outputs_it_came_with(self):
    """The reviewer's case: 30 synthetic frames, a state check over 24 with a tolerance of 100 that hides all history."""
    def main(*argv: str) -> tuple[int, str]:
      stderr = io.StringIO()
      with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
        return cli.main(list(argv)), stderr.getvalue()
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      base = ('bench', '--backend', 'synthetic', '--synthetic-latency-ms', '0', '--rate', '0', '--n', '30')
      code, said = main(*base, '--state-check', '24', '--state-tolerance', '100', '--out', str(d / 'bad.json'), '--save-outputs', str(d / 'bad.npz'))
      self.assertEqual(code, 1)
      self.assert_in('from a rejected run and say so', said)
      self.assertEqual(main(*base, '--out', str(d / 'good.json'), '--save-outputs', str(d / 'good.npz'))[0], 0)
      stored = compare.load_outputs(d / 'bad.npz')['verdict']
      self.assertFalse(stored['passed'])
      self.assert_in('state check failed', stored['problems'][0])
      self.assertEqual(strict_json((d / 'bad.json').read_text())['verdict']['passed'], False)
      for first, second in (('good', 'bad'), ('bad', 'good')):
        code, said = main('compare', str(d / f'{first}.npz'), '--against', str(d / f'{second}.npz'), '--out', str(d / f'{first}-{second}.json'))
        self.assertEqual(code, 1)
        self.assert_in('the run was rejected when it was made: state check failed', said)
        self.assertEqual(strict_json((d / f'{first}-{second}.json').read_text())['parity']['frames_compared'], 0)


class TestCheckoutContent(Case):
  """The checkout is held by the bytes of its files, and nothing but its verified sources is executed."""

  def checkout(self, directory: Path) -> tuple[Path, dict]:
    return TestUpstreamCheckout().checkout(directory)

  def test_an_edit_hidden_from_git_status_is_caught(self):
    for flag in ('--assume-unchanged', '--skip-worktree'):
      with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
        root, pinned = self.checkout(Path(directory))
        git(root, 'update-index', flag, 'jetlink/protocol.py')
        (root / 'jetlink' / 'protocol.py').write_text('VERSION = 4\n')
        self.assertEqual(git(root, 'status', '--porcelain', '--', 'jetlink'), '')   # git itself reports a clean tree
        with self.assertRaisesRegex(pins.PinError, 'jetlink/protocol.py: not the pinned content'):
          pins.verify_checkout(root, pinned)
        with self.assertRaisesRegex(BackendError, 'not the pinned content'):
          backends.import_jetlink(root, 'jetlink.protocol', pinned)

  def test_links_and_missing_files_are_caught(self):
    with tempfile.TemporaryDirectory() as directory:
      root, pinned = self.checkout(Path(directory))
      self.assertEqual(pins.verify_checkout(root, pinned), pinned['jetlink']['commit'])
      elsewhere = Path(directory) / 'protocol.py'
      elsewhere.write_text('VERSION = 3\n')
      (root / 'jetlink' / 'protocol.py').unlink()
      with self.assertRaisesRegex(pins.PinError, 'jetlink/protocol.py: missing'):
        pins.verify_checkout(root, pinned)
      (root / 'jetlink' / 'protocol.py').symlink_to(elsewhere)   # the same bytes, reached through a link
      with self.assertRaisesRegex(pins.PinError, 'jetlink/protocol.py: a symlink'):
        pins.verify_checkout(root, pinned)
    self.assertEqual(pins.git_blob(b''), 'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391')   # git's id of an empty file

  def test_planted_bytecode_is_not_run_and_none_is_written(self):
    import importlib.util
    import py_compile
    with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
      root, pinned = self.checkout(Path(directory))
      source = root / 'jetlink' / 'protocol.py'
      # bytecode that says VERSION is 9, stamped with the real source's time and size so that Python would trust it
      forged = Path(directory) / 'protocol.py'
      forged.write_text('VERSION = 9\n')
      self.assertEqual(forged.stat().st_size, source.stat().st_size)
      stamp = source.stat()
      os.utime(forged, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
      cached = Path(importlib.util.cache_from_source(str(source)))
      py_compile.compile(str(forged), cfile=str(cached), dfile=str(source), doraise=True)
      prefix, writes = sys.pycache_prefix, sys.dont_write_bytecode
      module = backends.import_jetlink(root, 'jetlink.protocol', pinned)
      self.assertEqual(module.VERSION, 3)
      self.assertEqual((sys.pycache_prefix, sys.dont_write_bytecode), (prefix, writes))
      self.assertEqual(sorted(p.name for p in (root / 'jetlink' / '__pycache__').iterdir()), [cached.name])   # nothing was added beside it
      self.assertEqual(list(Path(backends._empty_cache()).rglob('*')), [])
    # the forgery is real: imported the ordinary way, Python does run it
    with tempfile.TemporaryDirectory() as directory, no_jetlink_loaded():
      root, _pinned = self.checkout(Path(directory))
      source = root / 'jetlink' / 'protocol.py'
      forged = Path(directory) / 'protocol.py'
      forged.write_text('VERSION = 9\n')
      stamp = source.stat()
      os.utime(forged, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
      py_compile.compile(str(forged), cfile=importlib.util.cache_from_source(str(source)), dfile=str(source), doraise=True)
      sys.path.insert(0, str(root))
      try:
        self.assertEqual(importlib.import_module('jetlink.protocol').VERSION, 9)
      finally:
        sys.path.remove(str(root))


class TestDriveIdentity(Case):
  def test_directory_names_must_agree_with_each_other_and_the_logs(self):
    from tools.rivpilot.jetlink_bench.segment import named_as_one_route
    self.assertTrue(named_as_one_route([Path('/x/route-a--4'), Path('/x/route-a--5')], [4, 5]))
    self.assertFalse(named_as_one_route([Path('/x/first'), Path('/x/second')], [4, 5]))   # no convention: the names say nothing
    with self.assertRaisesRegex(ValueError, 'name different drives'):
      named_as_one_route([Path('/x/route-a--4'), Path('/x/route-b--5')], [4, 5])
    with self.assertRaisesRegex(ValueError, r'named as segments \[4, 5\], their logs hold segments \[7, 8\]'):
      named_as_one_route([Path('/x/route-a--4'), Path('/x/route-a--5')], [7, 8])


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
    return backends.LinkBackend('127.0.0.1', server.port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, JETLINK_DIR, stand_in=True)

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
    # the late reply is the model's eleventh frame, the missing one a lost link, the last an output that is not finite
    self.assertEqual([e['rule'] for e in timing.summarize(frames, THRESHOLDS)['handovers']], ['proving', 'lost', 'bad_output'])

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
      backends.LinkBackend('127.0.0.1', port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, JETLINK_DIR, stand_in=True)

  def test_the_stand_in_serves_only_the_synthetic_model_and_never_echoes_a_hash(self):
    springbok = pins.model('springbok')['files']['onnx']
    with self.serve() as server:
      with self.assertRaisesRegex(BackendError, "the server is this tool's synthetic stand-in and was asked as if it were a real one"):
        backends.LinkBackend('127.0.0.1', server.port, springbok['sha256'], springbok['nbytes'], JETLINK_DIR)
      link = self.link(server)
      try:
        self.assertEqual((link.info['sha256'], link.info['requested_sha256'], link.info['stand_in'], link.info['server_verified']),
                         (SYNTHETIC_SHA256, SYNTHETIC_SHA256, True, False))
        self.assertNotEqual(link.info['sha256'], springbok['sha256'])
      finally:
        link.close()

  def test_a_stand_in_that_claims_a_real_model_is_refused_by_the_bench(self):
    """A stand-in that did echo the hash it was asked for (as this one once did) is not believed."""
    from tools.rivpilot.jetlink_bench import loopback
    springbok = pins.model('springbok')['files']['onnx']
    honest = loopback.SYNTHETIC_SHA256, loopback.SYNTHETIC_NBYTES
    loopback.SYNTHETIC_SHA256, loopback.SYNTHETIC_NBYTES = springbok['sha256'], springbok['nbytes']
    try:
      # its hello says what it is, and that is enough: it is refused before the model is asked for
      refusal = "the server is this tool's synthetic stand-in and was asked as if it were a real one"
      with self.serve() as server, self.assertRaisesRegex(BackendError, refusal):
        backends.LinkBackend('127.0.0.1', server.port, springbok['sha256'], springbok['nbytes'], JETLINK_DIR)
    finally:
      loopback.SYNTHETIC_SHA256, loopback.SYNTHETIC_NBYTES = honest

  def test_a_run_against_the_stand_in_cannot_be_reported_as_a_real_model(self):
    def main(*argv: str) -> tuple[int, str]:
      stderr = io.StringIO()
      with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
        return cli.main(list(argv)), stderr.getvalue()
    assert JETLINK_DIR is not None
    with tempfile.TemporaryDirectory() as directory, self.serve() as server:
      d = Path(directory)
      link = ('bench', '--backend', 'link', '--jetlink-dir', JETLINK_DIR, '--port', str(server.port), '--rate', '0', '--n', '30')
      code, said = main(*link, '--model', 'springbok', '--out', str(d / 'claimed.json'), '--save-outputs', str(d / 'claimed.npz'))
      self.assertEqual(code, 2)
      self.assert_in("the server is this tool's synthetic stand-in and was asked as if it were a real one", said)
      self.assertEqual(sorted(p.name for p in d.iterdir()), [])
      code, said = main(*link, '--stand-in', '--state-check', '12', '--out', str(d / 'run.json'), '--save-outputs', str(d / 'run.npz'))
      self.assertEqual(code, 0, said)
      report = strict_json((d / 'run.json').read_text())
      self.assertEqual((report['model']['files'], report['model']['verification'], report['backend']['stand_in'], report['backend']['server_verified']),
                       ({'synthetic': SYNTHETIC_SHA256}, compare.STAND_IN, True, False))
      self.assertNotIn(pins.model('springbok')['files']['onnx']['sha256'], (d / 'run.json').read_text())
      self.assertEqual(main('bench', '--backend', 'synthetic', '--synthetic-latency-ms', '0', '--rate', '0', '--n', '30',
                            '--save-outputs', str(d / 'in-process.npz'))[0], 0)
      code, said = main('compare', str(d / 'run.npz'), '--against', str(d / 'in-process.npz'), '--out', str(d / 'parity.json'))
      parity = strict_json((d / 'parity.json').read_text())['parity']
      self.assertEqual((code, parity['identical'], parity['weights_verified_on_both_sides'], parity['inputs']['recorded']), (0, True, False, False))
    with self.assertRaisesRegex(SystemExit, '--stand-in is for --backend link'):
      main('bench', '--backend', 'link', '--jetlink-dir', JETLINK_DIR, '--stand-in', '--model', 'springbok')

  def test_one_missing_or_not_finite_reply_over_the_wire_rejects_the_run(self):
    for fault in ('missing', 'not_finite'):
      with self.serve(latency_ms=lambda index: 1.0, faults={12: fault}) as server:
        link = self.link(server)
        try:
          frames, _ = runner.run(link, runner.SyntheticSource(SYNTHETIC_LAYOUT, 30), THRESHOLDS, hold_s=0.1)
        finally:
          link.close()
      self.assertEqual(len(frames), 30)
      for require_hold in (False, True):
        self.assertFalse(runner.verdict(frames, 30, THRESHOLDS, require_hold=require_hold)['passed'], fault)
