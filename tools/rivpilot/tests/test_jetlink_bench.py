import ast
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

import numpy as np

from tools.rivpilot.jetlink_bench import backends, compare, pins, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, BackendError, SyntheticBackend
from tools.rivpilot.jetlink_bench.pack import Pack, PackWriter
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


def statuses(frames) -> list[str]:
  return [f.status for f in frames]


class TestPins(unittest.TestCase):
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


class TestTiming(unittest.TestCase):
  def test_classify(self):
    self.assertEqual(timing.classify(30.0, 7, 7, False, False, THRESHOLDS)[0], timing.OK)
    self.assertEqual(timing.classify(46.0, 7, 7, False, False, THRESHOLDS)[0], timing.OK)
    self.assertEqual(timing.classify(46.1, 7, 7, False, False, THRESHOLDS)[0], timing.LATE)
    self.assertEqual(timing.classify(400.0, 7, 7, False, False, timing.Thresholds(rate_hz=0.0))[0], timing.OK)   # unpaced: no deadline
    self.assertEqual(timing.classify(None, None, 7, False, False, THRESHOLDS)[0], timing.MISSING)
    self.assertEqual(timing.classify(30.0, 6, 7, False, False, THRESHOLDS), (timing.STALE, 'reply is for frame 6'))
    self.assertEqual(timing.classify(30.0, 7, 7, False, True, THRESHOLDS)[0], timing.STALE)
    self.assertEqual(timing.classify(30.0, 7, 7, True, False, THRESHOLDS)[0], timing.NOT_FINITE)

  def frames(self, held: set[int], n: int, status: str = timing.LATE) -> list[timing.Frame]:
    return [timing.Frame(i, i, status if i in held else timing.OK, i * 0.05, i * 0.05, 48.0 if i in held else 30.0) for i in range(n)]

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
    lost = self.frames({50}, 100, timing.MISSING)
    lost[50].latency_ms = None
    self.assertEqual(timing.handovers(lost, THRESHOLDS), [{'index': 50, 'frame_id': 50, 'reason': 'lost'}])

  def test_summary(self):
    frames = self.frames({20, 40}, 110)
    summary = timing.summarize(frames, THRESHOLDS, warmup=10)
    self.assertEqual(summary['counts'][timing.OK], 108)
    self.assertEqual(summary['missed_deadlines'], 2)
    self.assertEqual(summary['latency_ms']['n'], 100)
    self.assertEqual(summary['latency_ms']['max'], 48.0)
    self.assertEqual(summary['latency_ms']['p50'], 30.0)
    self.assertEqual(summary['over_budget'], 0)
    self.assertEqual(summary['over_late_threshold'], 2)
    self.assertTrue(summary['would_hold_big_model'])
    unpaced = timing.summarize(frames, timing.Thresholds(rate_hz=0.0))
    self.assertIsNone(unpaced['missed_deadlines'])
    self.assertIsNone(unpaced['would_hold_big_model'])
    json.dumps(summary)


class TestPacedRun(unittest.TestCase):
  def test_a_host_that_keeps_up(self):
    frames, _ = paced()
    self.assertEqual(statuses(frames), [timing.OK] * 200)
    self.assertTrue(all(abs(f.latency_ms - 30.0) < 1e-6 for f in frames))
    self.assertTrue(all(abs(f.sent_s - f.slot_s) < 1e-9 for f in frames))
    self.assertAlmostEqual(frames[-1].slot_s, 199 * 0.05)
    summary = timing.summarize(frames, THRESHOLDS)
    self.assertEqual(summary['missed_deadlines'], 0)
    self.assertEqual(summary['handovers'], [])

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

  def test_a_reply_that_outlasts_its_slot_costs_the_next_one(self):
    frames, _ = paced(lambda index: 120.0 if index == 10 else 30.0, n=20)
    self.assertEqual(statuses(frames)[9:14], [timing.OK, timing.LATE, timing.SKIPPED, timing.OK, timing.OK])
    self.assertIsNone(frames[11].sent_s)
    # the frame after the skipped slot goes out 20 ms into its own slot, as soon as the loop is free
    self.assertAlmostEqual((frames[12].sent_s - frames[12].slot_s) * 1e3, 20.0, places=6)
    summary = timing.summarize(frames, THRESHOLDS, warmup=0)
    self.assertEqual(summary['over_budget'], 1)
    self.assertEqual(summary['missed_deadlines'], 2)

  def test_missing_stale_repeated_and_not_finite_replies_are_told_apart(self):
    # the missing reply holds the loop for 210 ms, which skips three slots: the faults after it land three frames later
    frames, outputs = paced(faults={20: 'missing', 37: 'stale', 57: 'repeat', 77: 'not_finite'}, n=100, hold_s=0.21, keep_outputs=True)
    self.assertEqual(frames[20].status, timing.MISSING)
    self.assertIsNone(frames[20].latency_ms)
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

  def test_a_failed_link_ends_the_run(self):
    frames, _ = paced(faults={5: 'error'}, n=50)
    self.assertEqual(len(frames), 6)
    self.assertEqual(frames[-1].status, timing.ERROR)

  def test_unpaced_run_answers_every_frame(self):
    backend = SyntheticBackend(sleep=lambda seconds: None)
    frames, _ = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, 30), timing.Thresholds(rate_hz=0.0), hold_s=60.0)
    self.assertEqual(statuses(frames), [timing.OK] * 30)
    report = runner.report(backend, frames, timing.Thresholds(rate_hz=0.0))
    self.assertFalse(report['paced'])
    json.dumps(report)


class ForgetfulBackend(SyntheticBackend):
  """Keeps no history: every frame is answered as if it were the first."""

  def infer(self, frame_id, warped, packed, reset, hold_s):
    return super().infer(frame_id, warped, packed, True, hold_s)


class NoResetBackend(SyntheticBackend):
  """Ignores a reset: history from before it leaks into what follows."""

  def infer(self, frame_id, warped, packed, reset, hold_s):
    return super().infer(frame_id, warped, packed, False, hold_s)


class TestStateCheck(unittest.TestCase):
  def check(self, backend_class) -> dict:
    return runner.state_check(backend_class(sleep=lambda seconds: None), runner.SyntheticSource(SYNTHETIC_LAYOUT, 16), n=12)

  def test_kept_state_and_working_reset_pass(self):
    result = self.check(SyntheticBackend)
    self.assertEqual((result['passed'], result['reset_max_abs_error']), (True, 0.0))

  def test_a_backend_that_forgets_fails(self):
    result = self.check(ForgetfulBackend)
    self.assertFalse(result['passed'])
    self.assertFalse(result['state_kept_without_reset'])
    self.assertFalse(result['history_feeds_output'])

  def test_a_backend_that_ignores_reset_fails(self):
    result = self.check(NoResetBackend)
    self.assertFalse(result['passed'])
    self.assertFalse(result['reset_reproduces'])

  def test_a_missing_reply_fails_loudly(self):
    backend = SyntheticBackend(faults={3: 'missing'}, sleep=lambda seconds: None)
    with self.assertRaisesRegex(BackendError, 'no output'):
      runner.state_check(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, 16), n=12)


class TestPack(unittest.TestCase):
  def write(self, directory: Path, n: int = 12) -> Path:
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, n)
    writer = PackWriter(directory / 'pack', SYNTHETIC_LAYOUT.warped_shape, 'unit')
    for index in range(n):
      frame_id, warped, packed = source.get(index)
      writer.add(frame_id, warped, packed, {'v_ego': np.float32(index)})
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
      with self.assertRaises(FileExistsError):
        PackWriter(path, SYNTHETIC_LAYOUT.warped_shape)
      with open(path / 'frames.u8', 'r+b') as f:
        f.write(b'\xff')
      with self.assertRaisesRegex(ValueError, 'does not match the hash'):
        Pack(path, verify=True)

  def test_a_pack_feeds_every_backend_the_same_frames(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = Pack(self.write(Path(directory)))
      unpaced = timing.Thresholds(rate_hz=0.0)
      from_pack = runner.run(SyntheticBackend(sleep=lambda seconds: None), pack, unpaced, hold_s=1.0, keep_outputs=True)[1]
      direct = runner.run(SyntheticBackend(sleep=lambda seconds: None), runner.SyntheticSource(SYNTHETIC_LAYOUT, 12), unpaced, hold_s=1.0, keep_outputs=True)[1]
      np.testing.assert_array_equal(from_pack, direct)


class TestCompare(unittest.TestCase):
  SLICES = {'plan': (0, 990), 'lead_prob': (990, 993), 'hidden_state': (993, 1000)}

  def run_data(self, outputs: np.ndarray) -> dict:
    return {'outputs': outputs, 'frame_id': np.arange(len(outputs)) + 500, 'slices': self.SLICES, 'name': 'unit', 'backend': {}}

  def test_parity(self):
    rng = np.random.default_rng(1)
    outputs = rng.normal(size=(40, 1000)).astype(np.float32)
    same = compare.parity(self.run_data(outputs), self.run_data(outputs.copy()))
    self.assertTrue(same['passed'] and same['identical'])
    self.assertEqual(sorted(same['slices']), ['lead_prob', 'plan'])
    close = compare.parity(self.run_data(outputs), self.run_data(outputs + np.float32(1e-4)))
    self.assertTrue(close['passed'] and not close['identical'])
    noisy = outputs + rng.normal(scale=0.5, size=outputs.shape).astype(np.float32)
    self.assertFalse(compare.parity(self.run_data(outputs), self.run_data(noisy))['passed'])
    # frames one run never answered are left out, not compared as zeros
    holes = outputs.copy()
    holes[5] = np.nan
    self.assertEqual(compare.parity(self.run_data(outputs), self.run_data(holes))['frames_compared'], 39)

  def test_versus_logged_is_zero_for_the_logged_plan(self):
    rng = np.random.default_rng(2)
    n = 30
    outputs = rng.normal(size=(n, 1000)).astype(np.float32)
    plans = compare.plan(outputs, self.SLICES)
    # what modeld would have logged for these plans: the plan's request, smoothed frame to frame from the first
    raw_request = compare.plan_acceleration(plans[:, :, 3], plans[:, :, 6], np.full(n, np.float32(0.675)))
    logged_request, alpha = [float(raw_request[0])], 1 - np.exp(-0.05 / 0.3)
    for value in raw_request[1:]:
      logged_request.append(alpha * float(value) + (1 - alpha) * logged_request[-1])
    with tempfile.TemporaryDirectory() as directory:
      writer = PackWriter(Path(directory) / 'pack', SYNTHETIC_LAYOUT.warped_shape)
      for index in range(n):
        packed = np.zeros(12, np.float32)
        packed[10:] = (0.4, 0.675)
        writer.add(500 + index, np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), packed,
                   {'position': plans[index, :, 0], 'velocity': plans[index, :, 3], 'acceleration': plans[index, :, 6],
                    'lead_prob': 1 / (1 + np.exp(-outputs[index, 990:993].astype(np.float64))), 'desired_acceleration': np.float32(logged_request[index])})
      writer.close()
      pack = Pack(Path(directory) / 'pack')
      result = compare.versus_logged(self.run_data(outputs), pack, warmup=5)
      with_action_head = {**self.run_data(outputs), 'slices': {**self.SLICES, 'action': (993, 997)}}
      from_action_head = compare.versus_logged(with_action_head, pack, warmup=5)
    self.assertEqual(result['frames_compared'], 25)
    for name in ('plan_position_x', 'plan_velocity_x', 'plan_acceleration_x', 'plan_requested_acceleration'):
      self.assertEqual(result[name]['max_abs_error'], 0.0)
    # the car logs the smoothed request: the plan's for a model with no action head, the action head's for one with it
    self.assertLess(result['requested_acceleration']['max_abs_error'], 1e-5)
    self.assertGreater(from_action_head['requested_acceleration']['max_abs_error'], 0.1)
    self.assertLess(result['lead_probability']['max_abs_error'], 1e-6)

  def test_outputs_file_round_trip(self):
    outputs = np.arange(128, dtype=np.float32).reshape(2, 64)
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / 'out.npz'
      compare.save_outputs(path, outputs, [7, 8], [timing.OK, timing.LATE], SYNTHETIC_LAYOUT, {'backend': 'synthetic'})
      loaded = compare.load_outputs(path)
    np.testing.assert_array_equal(loaded['outputs'], outputs)
    self.assertEqual((list(loaded['frame_id']), loaded['slices']['hidden_state']), ([7, 8], (48, 64)))


class TestSegmentMaths(unittest.TestCase):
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


class TestIsolation(unittest.TestCase):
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

  def test_no_model_weights_or_recordings_are_tracked_beside_the_tool(self):
    allowed = {'.py', '.json', '.md'}
    self.assertEqual([p.name for p in PACKAGE.iterdir() if p.is_file() and p.suffix not in allowed], [])


@unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to drive its real client over a socket')
class TestLoopback(unittest.TestCase):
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
    self.assertEqual(backends.import_jetlink(JETLINK_DIR).__version__, pins.load()['jetlink']['version'])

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
