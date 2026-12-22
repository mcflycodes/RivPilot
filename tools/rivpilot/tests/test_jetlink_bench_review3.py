"""Regressions from the ninth review of the offline JetLink bench: a sleep that overruns its slot, slots counted in
microseconds at any rate, a pack's action times held to the plan wherever a pack is written or opened, a server's
name and a pinned file's size in the one identity check, the widths of the slices this tool reads in the shared
provenance, empty paths, and settings given where they would not be used. Each is one rule with a table of cases
taken to every place the rule is asked. The helpers are test_jetlink_bench's."""
import contextlib
import dataclasses
import io
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, runner, segment, timing
from tools.rivpilot.jetlink_bench import pack as pack_module
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, BackendError, Layout, SyntheticBackend
from tools.rivpilot.jetlink_bench.pack import Pack, PackWriter
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, PACKED, RUNNER, SERVER_INFO, THRESHOLDS, Case, FakeClock, whole_run_inputs

OK, LATE, SKIPPED = timing.OK, timing.LATE, timing.SKIPPED


def quiet_main(*argv: str) -> tuple[Any, str]:
  """A command's exit code, or what it refused with, and everything it said."""
  said = io.StringIO()
  with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
    try:
      code: Any = cli.main(list(argv))
    except SystemExit as e:
      code = e.code
  return code, said.getvalue()


class TestASleepThatOverrunsItsSlot(Case):
  """The loop slept until a slot and then sent its frame, wherever the clock stood on waking: a sleep that ran past
  the whole slot sent a frame a comma would never have run, the newest camera frame being the next one's."""
  ORIGINS = (100.0, 0.0, 12345.678, 3.7e7)

  def run_with(self, origin: float, overrun: dict[int, float], latency=lambda index: 10.0, n: int = 8) -> list[tuple[int, str, float | None]]:
    clock, sleeps = FakeClock(), [0]
    clock.now = origin

    def sleep(seconds: float) -> None:
      sleeps[0] += 1
      clock.now += max(seconds, 0.0) + overrun.get(sleeps[0], 0.0)
    backend = SyntheticBackend(latency, sleep=clock.sleep)
    frames, _ = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, n), THRESHOLDS, hold_s=THRESHOLDS.lost_s, clock=clock, sleep=sleep)
    return [(f.index, f.status, None if f.sent_s is None else round(f.sent_s * 1e6)) for f in frames]

  # (which sleep overruns and by how many seconds, the first frames as (slot, status, sent at microsecond))
  CASES: tuple[tuple[dict[int, float], list[tuple[int, str, int | None]]], ...] = (
    ({}, [(0, OK, 0), (1, OK, 50_000), (2, OK, 100_000)]),
    ({1: 0.000_001}, [(0, OK, 0), (1, OK, 50_001), (2, OK, 100_000)]),
    ({1: 0.030}, [(0, OK, 0), (1, OK, 80_000), (2, OK, 100_000)]),                # 30 ms late and 10 ms of work: inside the budget
    ({1: 0.040}, [(0, OK, 0), (1, LATE, 90_000), (2, OK, 100_000)]),               # woken inside the slot: sent, and late from the slot
    ({1: 0.049_999}, [(0, OK, 0), (1, LATE, 99_999), (2, OK, 109_999)]),
    ({1: 0.050}, [(0, OK, 0), (1, SKIPPED, None), (2, OK, 100_000)]),              # woken as the next slot begins: that one is sent
    ({1: 0.060}, [(0, OK, 0), (1, SKIPPED, None), (2, OK, 110_000), (3, OK, 150_000)]),   # the case as it was put
    ({1: 0.200}, [(0, OK, 0), (1, SKIPPED, None), (2, SKIPPED, None), (3, SKIPPED, None), (4, SKIPPED, None), (5, OK, 250_000), (6, OK, 300_000)]),
    ({3: 0.060}, [(0, OK, 0), (1, OK, 50_000), (2, OK, 100_000), (3, SKIPPED, None), (4, OK, 210_000), (5, OK, 250_000)]),
    ({1: 0.060, 2: 0.060}, [(0, OK, 0), (1, SKIPPED, None), (2, OK, 110_000), (3, SKIPPED, None), (4, OK, 210_000)]),
  )

  def test_the_clock_is_read_again_after_the_sleep(self):
    for overrun, expected in self.CASES:
      for origin in self.ORIGINS:
        self.assertEqual(self.run_with(origin, overrun)[:len(expected)], expected, (overrun, origin))

  def test_a_skipped_slot_says_which_way_it_was_lost(self):
    clock, sleeps = FakeClock(), [0]

    def sleep(seconds: float) -> None:
      sleeps[0] += 1
      clock.now += seconds + (0.060 if sleeps[0] == 1 else 0.0)
    backend = SyntheticBackend(lambda index: 120.0 if index == 2 else 10.0, sleep=clock.sleep)   # the third frame sent runs over two slots
    frames, _ = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, 8), THRESHOLDS, hold_s=THRESHOLDS.lost_s, clock=clock, sleep=sleep)
    notes = {f.index: f.note for f in frames if f.status == SKIPPED}
    self.assertEqual(notes[1], 'the sleep to this slot ran past the whole of it')
    self.assertEqual(sorted(set(notes.values())), ['the loop was still waiting when the slot passed', 'the sleep to this slot ran past the whole of it'])

  def test_a_slow_first_reply_is_handled_as_before(self):
    # the newest-frame rule at startup: slots wholly passed are skipped, the slot under way is sent late
    for origin in self.ORIGINS:
      frames = self.run_with(origin, {}, latency=lambda index: 190.0 if index == 0 else 10.0)
      self.assertEqual(frames[:5], [(0, LATE, 0), (1, SKIPPED, None), (2, SKIPPED, None), (3, LATE, 190_000), (4, OK, 200_000)], origin)

  def test_nothing_is_done_between_the_reading_that_decides_and_the_send(self):
    # hashing the frame took time after the slot was found to stand: a frame could go out once its whole slot had passed
    for took_ms, expected in ((0.0, [(0, OK, 0), (1, OK, 50_000), (2, OK, 100_000)]),
                              (30.0, [(0, OK, 0), (1, OK, 50_000), (2, OK, 100_000)]),        # done inside the wait for the slot
                              (60.0, [(0, OK, 0), (1, OK, 70_000), (2, OK, 100_000)]),        # 20 ms late and 10 ms of work
                              (95.0, [(0, OK, 0), (1, SKIPPED, None), (2, OK, 105_000), (3, OK, 150_000)])):
      clock, hashed = FakeClock(), [0]
      real = runner._digest

      def digest(warped, packed, took_ms=took_ms, clock=clock, hashed=hashed, real=real):
        hashed[0] += 1
        clock.now += took_ms / 1e3 if hashed[0] == 2 else 0.0
        return real(warped, packed)
      backend = SyntheticBackend(lambda index: 10.0, sleep=clock.sleep)
      with mock.patch.object(runner, '_digest', digest):
        frames, _ = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, 6), THRESHOLDS, hold_s=THRESHOLDS.lost_s, clock=clock, sleep=clock.sleep)
      got = [(f.index, f.status, None if f.sent_s is None else round(f.sent_s * 1e6)) for f in frames]
      self.assertEqual(got[:len(expected)], expected, took_ms)
      period = THRESHOLDS.slot_us(1)
      self.assertTrue(all(sent is None or sent - index * period < period for index, _status, sent in got), took_ms)   # none after its slot

  def test_a_slot_lost_to_a_sleep_is_counted_as_skipped(self):
    clock, sleeps = FakeClock(), [0]

    def sleep(seconds: float) -> None:
      sleeps[0] += 1
      clock.now += seconds + (0.060 if sleeps[0] == 1 else 0.0)
    backend = SyntheticBackend(lambda index: 10.0, sleep=clock.sleep)
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 30)
    frames, _ = runner.run(backend, source, THRESHOLDS, hold_s=THRESHOLDS.lost_s, clock=clock, sleep=sleep)
    summary = timing.summarize(frames, THRESHOLDS, warmup=0)
    self.assertEqual((summary['counts'].get(SKIPPED), summary['counts'].get(OK)), (1, 29))
    self.assertEqual(runner.input_identity(source, 30, runner.frame_digests(source, 30))['frames_requested'], 30)


class TestSlotsAreWholeMicrosecondsAtAnyRate(Case):
  """Slots were a rounded period times the index: at 30 Hz the third slot was a microsecond early and the error
  grew, and above a million hertz every slot was the same instant and every frame was skipped."""
  # (rate, the first slots in microseconds, or None where the rate cannot pace)
  RATES: tuple[tuple[float, list[int] | None], ...] = (
    (20.0, [0, 50_000, 100_000, 150_000]), (30.0, [0, 33_333, 66_667, 100_000]), (3.0, [0, 333_333, 666_667, 1_000_000]),
    (100.0, [0, 10_000, 20_000, 30_000]), (7.0, [0, 142_857, 285_714, 428_571]), (999_999.0, [0, 1, 2, 3]), (1e6, [0, 1, 2, 3]),
    (1_000_001.0, None), (1.5e6, None), (3e6, None), (1e9, None),
  )

  def test_each_slot_is_placed_on_its_own(self):
    for rate, slots in self.RATES:
      thresholds = dataclasses.replace(THRESHOLDS, rate_hz=rate)
      if slots is None:
        self.assert_in('a frame period under a microsecond', thresholds.problem() or '', rate)
        continue
      self.assertIsNone(thresholds.problem(), rate)
      self.assertEqual([thresholds.slot_us(index) for index in range(4)], slots, rate)
      self.assertEqual(thresholds.slot_us(3_000_000), round(3_000_000 * 1e6 / rate), rate)   # no drift an hour and more in
    self.assertEqual(dataclasses.replace(THRESHOLDS, rate_hz=0.0).slot_us(5), 0)

  def test_the_loop_keeps_those_slots_or_refuses_the_rate(self):
    for rate, slots in self.RATES:
      thresholds, clock = dataclasses.replace(THRESHOLDS, rate_hz=rate), FakeClock()
      backend = SyntheticBackend(lambda index: 0.0, sleep=clock.sleep)
      source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 4)
      if slots is None:
        with self.assertRaisesRegex(ValueError, 'a frame period under a microsecond'):
          runner.run(backend, source, thresholds, hold_s=thresholds.lost_s, clock=clock, sleep=clock.sleep)
        continue
      frames, _ = runner.run(backend, source, thresholds, hold_s=thresholds.lost_s, clock=clock, sleep=clock.sleep)
      self.assertEqual([(f.status, round(f.slot_s * 1e6), round((f.sent_s or 0) * 1e6)) for f in frames], [(OK, slot, slot) for slot in slots], rate)

  def test_the_command_line_refuses_such_a_rate_before_anything_runs(self):
    for rate in ('1000001', '3e6', '1e9'):
      with mock.patch.object(cli, 'SyntheticBackend', side_effect=AssertionError('no backend is made')):
        code, _said = quiet_main('bench', '--backend', 'synthetic', '--n', '12', '--warmup', '2', '--rate', rate)
      self.assert_in('--rate: a rate of', str(code))
      self.assert_in('a frame period under a microsecond', str(code))


class TestAPacksActionTimesAreTimesOnThePlan(Case):
  """A pack with action times of 0, -1 or 11 s, correctly hashed, was opened and its frames sent: only the comparison
  with the log looked. The two columns are held to the plan by one rule where a pack is written, opened and compared."""
  # (lateral, longitudinal, which is wrong or None)
  TIMES: tuple[tuple[float, float, str | None], ...] = (
    (0.4, 0.675, None), (10.0, 10.0, None), (1e-6, 9.999, None),
    (0.0, 0.675, 'lateral'), (-1.0, 0.675, 'lateral'), (11.0, 0.675, 'lateral'), (10.001, 0.675, 'lateral'), (1e-50, 0.675, 'lateral'),
    (0.4, 0.0, 'longitudinal'), (0.4, -1.0, 'longitudinal'), (0.4, 11.0, 'longitudinal'), (0.4, 1e-50, 'longitudinal'), (11.0, 11.0, 'lateral'),
  )

  def packed(self, lateral: float, longitudinal: float, n: int = 30) -> np.ndarray:
    rows = np.tile(PACKED, (n, 1))
    with np.errstate(under='ignore'):
      rows[:, 10], rows[:, 11] = np.float32(lateral), np.float32(longitudinal)
    return rows

  def write(self, directory: Path, rows: np.ndarray, checked: bool = True) -> Path:
    with contextlib.ExitStack() as stack:
      if not checked:
        stack.enter_context(mock.patch.object(pack_module, 'action_time_problems', lambda packed: []))
      writer = PackWriter(directory / 'pack', SYNTHETIC_LAYOUT.warped_shape)
      for index, row in enumerate(rows):
        writer.add(500 + index, np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), row)
      writer.close()
    return directory / 'pack'

  def test_the_rule(self):
    for lateral, longitudinal, wrong in self.TIMES:
      rows = self.packed(lateral, longitudinal)
      problems = pack_module.action_time_problems(rows)
      self.assertEqual(bool(problems), wrong is not None, (lateral, longitudinal, problems))
      if wrong:
        self.assert_in(f"the pack's {wrong} action times are not all on the plan (above 0, at most 10 s): 30 of 30", problems[0])
      self.assertEqual(pack_module.packed_problems(np.arange(30, dtype=np.int64), rows, 30), problems)
      self.assertEqual((pack_module.off_the_plan(lateral), pack_module.off_the_plan(longitudinal)),
                       (wrong == 'lateral' or (lateral, longitudinal) == (11.0, 11.0), wrong == 'longitudinal' or (lateral, longitudinal) == (11.0, 11.0)))
    one = self.packed(0.4, 0.675)
    one[7, 11] = 11.0
    self.assert_in('1 of 30, the first 11 s at row 7', pack_module.action_time_problems(one)[0])
    self.assertIs(segment.off_the_plan, pack_module.off_the_plan)   # the pack maker's rule is this one
    self.assertEqual(segment.PLAN_HORIZON_S, float(compare.T_IDXS[-1]))

  def test_a_pack_is_not_written_with_them(self):
    for lateral, longitudinal, wrong in self.TIMES:
      with tempfile.TemporaryDirectory() as directory:
        if wrong is None:
          Pack(self.write(Path(directory), self.packed(lateral, longitudinal)), verify=True)
        else:
          with self.assertRaisesRegex(ValueError, f"frame 500: the pack's {wrong} action times are not all on the plan"):
            self.write(Path(directory), self.packed(lateral, longitudinal))

  def test_a_pack_that_holds_them_is_refused_wherever_it_is_opened(self):
    for lateral, longitudinal, wrong in self.TIMES:
      if wrong is None:
        continue
      said = f"the pack's {wrong} action times are not all on the plan"
      with tempfile.TemporaryDirectory() as directory:
        path = self.write(Path(directory), self.packed(lateral, longitudinal), checked=False)   # every byte is as its hash says
        for opened in (lambda path=path: Pack(path), lambda path=path: Pack(path, verify=True), lambda path=path: compare.load_pack(path)):
          with self.assertRaisesRegex(ValueError, said):
            opened()
        out = Path(directory) / 'report.json'
        with mock.patch.object(cli, 'SyntheticBackend', wraps=cli.SyntheticBackend) as made:
          code, _said = quiet_main('bench', '--backend', 'synthetic', '--pack', str(path), '--rate', '0', '--warmup', '2', '--out', str(out))
        self.assert_in('cannot use the pack', str(code))
        self.assert_in(said, str(code))
        self.assertFalse(out.exists())
        self.assertTrue(all(call.args == () for call in made.mock_calls) and len(made.mock_calls) <= 1)   # made, and never asked to infer

  def test_the_comparison_with_the_log_says_it_once_by_the_same_rule(self):
    helper = base.TestCompare()
    helper.setUp()
    outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    with tempfile.TemporaryDirectory() as directory:
      pack = helper.logged_pack(Path(directory), outputs)
      run = helper.run_data(outputs, inputs=whole_run_inputs(pack, 30))
      self.assertTrue(compare.versus_logged(run, pack, warmup=5)['valid'])
      pack.packed = pack.packed.copy()
      pack.packed[4, 10] = 11.0
      problems = compare.versus_logged(run, pack, warmup=5)['problems']
      self.assertEqual([p for p in problems if 'action times' in p],
                       ["the pack's lateral action times are not all on the plan (above 0, at most 10 s): 1 of 30, the first 11 s at row 4"])


class TestAServerIsNamedAndAPinnedFileHasItsSize(Case):
  """A saved record of a server said to have run Springbok passed with no backend name, and with a size of one byte:
  the size was only held to itself. The pinned hello names its backend; the pin has the file's size."""
  MODELS = pins.load()['models']

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def record(self, key: str = 'springbok', **changes: Any) -> dict:
    entry = self.MODELS[key]
    onnx = entry['files']['onnx']
    backend = {**SERVER_INFO, 'sha256': onnx['sha256'], 'requested_sha256': onnx['sha256'], 'nbytes': onnx['nbytes'],
               'checkpoint': entry['checkpoint'], 'layout': entry['layout']}
    backend.update(changes)
    backend = {k: v for k, v in backend.items() if v is not ...}
    return self.helper.pinned_run(key, n=3, backend=backend, verification=compare.REPORTED_BY_SERVER)

  # (what the record's backend says, what is said of it or None)
  SAVED: tuple[tuple[dict, str | None], ...] = (
    ({}, None), ({'backend': 'ort'}, None), ({'backend': 'coreml', 'device': 'anything'}, None),
    ({'backend': ...}, 'the hello names its backend as None: a server says what it runs on'),
    ({'backend': None}, 'the hello names its backend as None'), ({'backend': ''}, "the hello names its backend as ''"),
    ({'backend': '  '}, "the hello names its backend as '  '"), ({'backend': 7}, 'the hello names its backend as 7'),
    ({'nbytes': 1}, 'is pinned with nbytes'), ({'nbytes': 2 ** 40}, 'is pinned with nbytes'),
    ({'nbytes': ...}, 'the record of the server is incomplete'), ({'nbytes': 0}, 'the record of the server is incomplete'),
    ({'nbytes': True}, 'the record of the server is incomplete'),
  )

  def test_a_saved_record_of_a_server_is_held_to_both(self):
    for key in ('springbok', 'fairy-tale-v1.1', 'lebowski', 'cheddar'):
      size = self.MODELS[key]['files']['onnx']['nbytes']
      for changes, said in (*self.SAVED, ({'nbytes': size + 1}, f"{key} is pinned with nbytes {size}, and what ran has nbytes {size + 1}"),
                            ({'nbytes': float(size)}, 'the record of the server is incomplete')):
        run = self.record(key, **changes)
        for problems in (compare.provenance(run), compare.model_account_problems({**run, 'output_slices': run['slices']}),
                         compare.parity(run, self.record(key, **changes), 0, 1)['problems']):
          if said is None:
            self.assertEqual(problems, [], (key, changes))
          else:
            self.assert_in(said, ' '.join(problems), (key, changes))

  def test_the_local_reference_is_held_to_the_size_as_well(self):
    for key in ('cheddar', 'springbok'):
      size = self.MODELS[key]['files']['onnx']['nbytes']
      self.assertEqual(compare.provenance(self.helper.pinned_run(key, n=3)), [])
      for nbytes, said in ((1, f"{key} is pinned with nbytes {size}, and what ran has nbytes 1"),
                           (None, f"{key} is pinned with nbytes {size}, and the record")):
        run = self.helper.pinned_run(key, n=3)
        run['backend'] = {**run['backend'], 'nbytes': nbytes}
        self.assert_in(said, ' '.join(compare.provenance(run)), key)
      entry = self.MODELS[key]
      backends._held_to_pin(key, entry['checkpoint'], entry['output_nelem'], entry['layout'], size)
      with self.assertRaisesRegex(BackendError, f"{key} is pinned with nbytes {size}, and what ran has nbytes 1"):
        backends._held_to_pin(key, entry['checkpoint'], entry['output_nelem'], entry['layout'], 1)

  def test_nothing_is_held_to_a_pin_there_is_not(self):
    # a model that is not pinned has no size to be held to, and a split model's two sizes are no one fact of a backend
    backend = {**SERVER_INFO, 'nbytes': 1}
    self.assertEqual(compare.provenance(self.helper.run_data(self.helper.outputs, backend=backend, verification=compare.REPORTED_BY_SERVER)), [])
    self.assertNotIn('nbytes', pins.pinned_facts(self.MODELS['gwm-v9']))
    self.assertEqual(pins.pinned_facts(self.MODELS['springbok'])['nbytes'], self.MODELS['springbok']['files']['onnx']['nbytes'])
    backends._held_to_pin('unpinned', 'anything', 7, 'queued', 1)

  @unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
  def test_a_live_server_is_held_to_both(self):
    from tools.rivpilot.jetlink_bench import loopback
    entry = self.MODELS['springbok']
    onnx = entry['files']['onnx']
    real = {'STAND_IN_BACKEND': 'coreml', 'STAND_IN_CHECKPOINT': entry['checkpoint'], 'SYNTHETIC_SHA256': onnx['sha256'], 'SYNTHETIC_NBYTES': onnx['nbytes']}
    for change, said in (({'STAND_IN_BACKEND': None}, 'cannot start: the hello names its backend as None: a server says what it runs on'),
                         ({'STAND_IN_BACKEND': ' '}, "cannot start: the hello names its backend as ' '"),
                         ({'SYNTHETIC_NBYTES': 1}, f"cannot start: asked for a model of {onnx['nbytes']} bytes, the server's spec says 1"),
                         ({}, 'cannot start: springbok is pinned with output_nelem 18452')):   # the stand-in's width: named, and still not Springbok
      for save in (False, True):
        with contextlib.ExitStack() as stack, tempfile.TemporaryDirectory() as directory:
          for name, value in {**real, **change}.items():
            stack.enter_context(mock.patch.object(loopback, name, value))
          server = stack.enter_context(loopback.LoopbackServer(JETLINK_DIR))
          code, text = quiet_main('bench', '--backend', 'link', '--jetlink-dir', str(JETLINK_DIR), '--port', str(server.port), '--model', 'springbok',
                                  '--n', '12', '--warmup', '2', '--out', str(Path(directory) / 'r.json'),
                                  *(['--save-outputs', str(Path(directory) / 'o.npz')] if save else []))
          self.assertEqual((code, sorted(p.name for p in Path(directory).iterdir())), (2, []), text)
        self.assert_in(said, text)


class TestTheSlicesThisToolReadsAreWideEnoughInAnyRecord(Case):
  """Two runs that agreed on a plan slice of 494 values and an action slice of one passed parity: the widths were
  held only where the comparison with the log read them. They are part of what a record says of its layout."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(3).normal(size=(30, 1000)).astype(np.float32)

  # (slices, what is said of them: nothing where they can be read)
  CASES: tuple[tuple[dict[str, tuple[int, int]], list[str]], ...] = (
    ({'plan': (0, 990), 'lead_prob': (990, 993), 'hidden_state': (993, 1000)}, []),
    ({'plan': (0, 495)}, []), ({'plan': (498, 993), 'action': (0, 2)}, []), ({'plan': (0, 990), 'action': (991, 993)}, []),
    ({'anything': (0, 1), 'lead_prob': (1, 2)}, []),                 # names this tool reads nothing from
    ({'plan': (0, 494), 'action': (495, 496)}, ["the layout's plan slice holds 494 values, a plan is 495",
                                                "the layout's action slice holds 1 values, an action is 2"]),   # the case as it was put
    ({'plan': (0, 494)}, ["the layout's plan slice holds 494 values, a plan is 495"]),
    ({'plan': (593, 993)}, ["the layout's plan slice holds 400 values, a plan is 495"]),
    ({'plan': (0, 990), 'action': (990, 991)}, ["the layout's action slice holds 1 values, an action is 2"]),
    ({'plan': (0, 990), 'action': (992, 993)}, ["the layout's action slice holds 1 values, an action is 2"]),
    ({'action': (5, 6)}, ["the layout's action slice holds 1 values, an action is 2"]),
  )

  def test_the_table_covers_everything_this_tool_reads(self):
    self.assertEqual(set(compare.READS), {'plan', 'action'})
    self.assertEqual({name: needs for name, (needs, _what) in compare.READS.items()}, {'plan': compare.PLAN_STEPS * compare.PLAN_WIDTH, 'action': 2})

  def test_every_check_of_a_record_says_the_same(self):
    for slices, said in self.CASES:
      run = self.helper.run_data(self.outputs, slices=slices)
      self.assertEqual(compare.provenance(run), [f"the run: {problem}" for problem in said], slices)
      self.assertEqual(compare.coverage(run), [f"the run: {problem}" for problem in said], slices)
      self.assertEqual(compare.model_account_problems({**run, 'output_slices': slices}), said, slices)
      parity = compare.parity(run, self.helper.run_data(self.outputs, slices=dict(slices)))
      self.assertEqual(parity['passed'], not said, slices)
      self.assertEqual(parity['problems'], [f"{side}: {problem}" for side in 'ab' for problem in said], slices)
      if said:
        self.assertEqual((parity['frames_compared'], parity['claim']), (0, 'none: the runs were not compared'))

  def test_a_span_that_is_no_span_is_said_once(self):
    for slices in ({'plan': (600, 1100)}, {'plan': (0, 990), 'action': (992, 990)}, {'plan': (0, 990), 'action': (999, 1001)}):
      problems = compare.provenance(self.helper.run_data(self.outputs, slices=slices))
      self.assertEqual(len(problems), 1, problems)
      self.assert_in('not a span inside the 1000 values of an output', problems[0])

  def test_outputs_are_not_written_with_such_a_layout_and_a_run_is_not_reported(self):
    run = self.helper.run_data(self.outputs)
    for slices, said in self.CASES:
      layout = Layout(name='unit', warped_shape=SYNTHETIC_LAYOUT.warped_shape, packed_nelem=12, output_nelem=1000, hidden_range=(993, 1000),
                      output_slices=slices)
      account = compare.record(layout, run['backend'], run['inputs'], run['model'], RUNNER, 30, 'throughput', run['verdict'], run['verification'])
      self.assertEqual(compare.model_account_problems(account), said, slices)   # what the bench asks before it reports anything
      with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'outputs.npz'
        arguments = (path, self.outputs, list(run['frame_id']), list(run['status']), layout, run['backend'], run['inputs'], run['model'], RUNNER, 30,
                     'throughput', run['verdict'], run['verification'])
        if said:
          with self.assertRaisesRegex(ValueError, 'outputs are not written without their full provenance'):
            compare.save_outputs(*arguments)
          self.assertFalse(path.exists())
        else:
          compare.save_outputs(*arguments)
          self.assertEqual(compare.provenance(compare.load_outputs(path)), [])

  def test_the_comparison_with_the_log_says_it_once(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory), self.outputs)
      for slices, said in self.CASES:
        if 'plan' not in slices:
          continue
        result = compare.versus_logged(self.helper.run_data(self.outputs, inputs=whole_run_inputs(pack, 30), slices=slices), pack, warmup=5)
        self.assertEqual(result['problems'], [f"the run: {problem}" for problem in said], slices)
        self.assertEqual(result['valid'], not said)


class TestAnEmptyPathIsNoPath(Case):
  """`--pack ''` ran on made-up frames, and `--pack ''` beside `--against` left the log out of a comparison, each
  without a word: an empty string was read as an option not given. Every path and name is held to one type."""
  # every option or position that takes a path or a name, by command, with what else the command needs
  PLACES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (('bench', '--backend', 'synthetic'), ('--pack', '--out', '--save-outputs', '--onnx', '--vision', '--policy', '--jetlink-dir', '--model', '--host')),
    (('bench', '--backend', 'reference', '--allow-unpinned'), ('--onnx', '--vision', '--policy', '--jetlink-dir', '--pack')),
    (('bench', '--backend', 'link', '--stand-in'), ('--jetlink-dir', '--host', '--pack')),
    (('compare', 'run.npz', '--against', 'other.npz'), ('--pack', '--out')),
    (('compare', 'run.npz', '--pack', 'pack'), ('--against', '--out')),
    (('make-pack', 'segment', '--out', 'pack'), ('--schema-dir', '--car-schema-dir')),
    (('make-pack', 'segment'), ('--out',)),
    (('loopback',), ('--jetlink-dir',)),
    (('loopback', '--jetlink-dir', 'checkout'), ('--host',)),
    (('pins',), ('--jetlink-dir',)),
  )
  POSITIONS: tuple[tuple[str, ...], ...] = (('compare', '', '--against', 'other.npz'), ('make-pack', '', '--out', 'pack'), ('fetch-upstream', ''),
                                            ('make-pack', 'segment', '', '--out', 'pack'))

  def refused(self, *argv: str) -> None:
    ran: list[str] = []
    with contextlib.ExitStack() as stack:
      for command in ('cmd_bench', 'cmd_compare', 'cmd_make_pack', 'cmd_loopback', 'cmd_pins', 'cmd_fetch'):
        stack.enter_context(mock.patch.object(cli, command, lambda args, command=command: ran.append(command) or 0))
      code, said = quiet_main(*argv)
    self.assertEqual((code, ran), (2, []), argv)   # argparse's own refusal: no command began
    self.assert_in('an empty value names nothing', said, argv)

  def test_every_path_and_name_on_every_command(self):
    for base_argv, options in self.PLACES:
      for option in options:
        for empty in ('', ' ', '\t'):
          self.refused(*base_argv, option, empty)
    for argv in self.POSITIONS:
      self.refused(*argv)

  def test_the_table_names_every_such_option(self):
    # an option added later with a path in it and no type would be read empty as absent again: the parser is asked
    import argparse
    seen: dict[str, set[str]] = {}
    real = argparse.ArgumentParser.add_argument

    def spy(parser, *names, **kwargs):
      if kwargs.get('action') not in ('store_true', 'append') and kwargs.get('type') is None and 'choices' not in kwargs and names[0] not in ('-h', '--help'):
        seen.setdefault(parser.prog.split()[-1], set()).add(names[0])
      return real(parser, *names, **kwargs)
    with mock.patch.object(argparse.ArgumentParser, 'add_argument', spy), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
      cli.main([])
    self.assertEqual(seen, {'make-pack': {'--label'}})   # a label may be empty, and is the default

  def test_the_cases_as_they_were_put(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory)
      for name in 'ab':
        code, said = quiet_main('bench', '--backend', 'synthetic', '--n', '12', '--warmup', '2', '--rate', '0', '--save-outputs', str(d / f"{name}.npz"))
        self.assertEqual(code, 0, said)
      code, said = quiet_main('bench', '--backend', 'synthetic', '--pack', '', '--n', '12', '--warmup', '2', '--rate', '0', '--out', str(d / 'r.json'))
      self.assertEqual((code, (d / 'r.json').exists()), (2, False))
      code, said = quiet_main('compare', str(d / 'a.npz'), '--against', str(d / 'b.npz'), '--pack', '', '--out', str(d / 'c.json'))
      self.assertEqual((code, (d / 'c.json').exists()), (2, False))
      self.assert_in('argument --pack: an empty value names nothing', said)
      code, said = quiet_main('compare', str(d / 'a.npz'), '--against', str(d / 'b.npz'), '--out', str(d / 'c.json'))
      self.assertEqual((code, (d / 'c.json').exists()), (0, True), said)


class TestASettingGivenWhereItWouldNotBeUsedIsRefused(Case):
  """The options with a default could not be told from options not given, so `--seed` beside a pack, or `--threads`
  on the synthetic backend, was read back from the command as part of what ran. They now have no default in the
  parser: one table gives each its default and says when it is used."""
  PACK = '@pack'
  # (setting, its value, a command that uses it, commands that do not)
  BENCH: tuple[tuple[str, str, tuple[str, ...], tuple[tuple[str, ...], ...]], ...] = (
    ('seed', '7', ('--backend', 'synthetic'), (('--backend', 'synthetic', '--pack', PACK),)),
    ('threads', '4', ('--backend', 'reference', '--allow-unpinned', '--onnx', '@file'), (('--backend', 'synthetic'), ('--backend', 'link', '--stand-in'))),
    ('host', 'localhost', ('--backend', 'link', '--stand-in'), (('--backend', 'synthetic'), ('--backend', 'reference', '--allow-unpinned', '--onnx', '@file'))),
    ('port', '5600', ('--backend', 'link', '--stand-in'), (('--backend', 'synthetic'), ('--backend', 'reference', '--allow-unpinned', '--onnx', '@file'))),
    ('state_tolerance', '0.5', ('--backend', 'synthetic', '--state-check', '6'), (('--backend', 'synthetic'),
                                                                                 ('--backend', 'synthetic', '--state-check', '0'))),
    ('synthetic_latency_ms', '5', ('--backend', 'synthetic'), (('--backend', 'link', '--stand-in'),
                                                               ('--backend', 'reference', '--allow-unpinned', '--onnx', '@file'))),
    ('hold', '0.5', ('--backend', 'synthetic'), (('--backend', 'reference', '--allow-unpinned', '--onnx', '@file'),)),
  )

  def attempt(self, *argv: str) -> tuple[Any, list[str]]:
    built: list[str] = []

    def make(kind):
      def made(*args, **kwargs):
        built.append(kind)
        raise BackendError('made, which is as far as this test goes')
      return made
    with tempfile.TemporaryDirectory() as directory, mock.patch.object(cli, 'SplitReferenceBackend', make('split')), \
         mock.patch.object(cli, 'ReferenceBackend', make('one')), mock.patch.object(cli, 'LinkBackend', make('link')), \
         mock.patch.object(cli, 'SyntheticBackend', make('synthetic')), mock.patch.object(cli.pins, 'verify_checkout', lambda *a, **k: 'c' * 40), \
         mock.patch.object(cli.pins, 'sha256_file', lambda path: ('1' * 64, 1)):
      file = Path(directory) / 'file.onnx'
      file.write_bytes(b'not a model')
      places = {'@file': str(file), '@pack': str(Path(directory) / 'no-such-pack')}
      code, _said = quiet_main('bench', '--jetlink-dir', directory, '--n', '6', '--warmup', '1', '--rate', '0', *(places.get(a, a) for a in argv))
    return code, built

  def test_the_table_is_every_setting_and_the_parser_gives_none_a_default(self):
    self.assertEqual({row[0] for row in self.BENCH}, set(cli.BENCH_SETTINGS))
    self.assertEqual(set(cli.COMPARE_SETTINGS), {'warmup', 'parity_warmup', 'min_frames'})
    seen: dict[str, Any] = {}
    with mock.patch.object(cli, 'cmd_bench', lambda args: seen.update(vars(args)) or 0), mock.patch.object(cli, 'cmd_compare',
                                                                                                         lambda args: seen.update(vars(args)) or 0):
      cli.main(['bench', '--backend', 'synthetic'])
      self.assertEqual({name: seen[name] for name in cli.BENCH_SETTINGS}, dict.fromkeys(cli.BENCH_SETTINGS))
      cli.main(['compare', 'run.npz', '--against', 'other.npz'])
      self.assertEqual({name: seen[name] for name in cli.COMPARE_SETTINGS}, dict.fromkeys(cli.COMPARE_SETTINGS))

  def test_left_out_each_takes_its_default(self):
    import argparse
    args = argparse.Namespace(backend='synthetic', pack=None, state_check=0, **dict.fromkeys(cli.BENCH_SETTINGS))
    cli._settle(args, cli.BENCH_SETTINGS)
    self.assertEqual({name: getattr(args, name) for name in cli.BENCH_SETTINGS},
                     {'seed': 0, 'threads': 8, 'host': '127.0.0.1', 'port': 5599, 'state_tolerance': 0.0, 'synthetic_latency_ms': 30.0, 'hold': None})
    args = argparse.Namespace(pack=None, against='other.npz', **dict.fromkeys(cli.COMPARE_SETTINGS))
    cli._settle(args, cli.COMPARE_SETTINGS)
    self.assertEqual({name: getattr(args, name) for name in cli.COMPARE_SETTINGS}, {'warmup': 100, 'parity_warmup': 0, 'min_frames': 10})

  def test_each_bench_setting_is_used_or_refused(self):
    for setting, value, used, unused in self.BENCH:
      option = '--' + setting.replace('_', '-')
      code, built = self.attempt(*used, option, value)
      self.assertEqual((code, len(built)), (2, 1), (setting, used))   # it reached its backend, which is as far as the test lets it go
      for argv in unused:
        code, built = self.attempt(*argv, option, value)
        self.assertEqual(built, [], (setting, argv))
        self.assert_in(f"{option} is for ", str(code), (setting, argv))
        self.assert_in('here it would not be used', str(code), (setting, argv))
        # and the same value as the default is as much a setting given (where the default is a value that can be given)
        if cli.BENCH_SETTINGS[setting][0] is not None:
          code, built = self.attempt(*argv, option, str(cli.BENCH_SETTINGS[setting][0]))
          self.assert_in('here it would not be used', str(code), (setting, argv))

  def test_each_compare_setting_is_used_or_refused(self):
    loaded: list[str] = []

    def load(path):
      loaded.append(str(path))
      raise ValueError('loaded, which is as far as this test goes')
    cases = (('--warmup', ('--pack', 'pack'), ('--against', 'other.npz')), ('--parity-warmup', ('--against', 'other.npz'), ('--pack', 'pack')),
             ('--min-frames', ('--against', 'other.npz'), ('--pack', 'pack')))
    with mock.patch.object(compare, 'load_outputs', load):
      for option, used, unused in cases:
        loaded.clear()
        code, _said = quiet_main('compare', 'run.npz', *used, option, '5')
        self.assertEqual((code, loaded), (2, ['run.npz']), option)
        loaded.clear()
        code, _said = quiet_main('compare', 'run.npz', *unused, option, '5')
        self.assertEqual(loaded, [], option)
        self.assert_in(f"{option} is for {used[0]}: here it would not be used", str(code))
        code, _said = quiet_main('compare', 'run.npz', '--against', 'other.npz', '--pack', 'pack', option, '5')
        self.assertEqual(code, 2, option)   # both given: used
