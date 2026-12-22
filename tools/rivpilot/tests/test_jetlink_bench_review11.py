"""Regressions from the seventeenth review of the offline JetLink bench. A server's own account of a model is held to
what its names mean, and to the frames about to be sent, before any frame goes, for a model asked for by hash alone
as for one given as a file, pinned or not; a record under a pinned name is laid out as its pin declares, in every
comparison; a run in which nothing got a valid reply and no handover was seen says nothing of whether a comma would
have held; and a file of the format that kept no times is not read once it carries some.

The "server" in these tests is an object in this process: nothing is listened on, connected to or sent."""
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, Case
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main
from tools.rivpilot.tests.test_jetlink_bench_review5 import as_format_5, rewritten

PINNED = unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
THRESHOLDS = timing.Thresholds.from_pins(pins.load())
UNPINNED = ('--allow-unpinned', '--sha256', 'c' * 64, '--nbytes', '1000')


def frames(statuses: list[str]) -> list[timing.Frame]:
  """Frames of a run at the comma's rate, each sent at its slot; a reply, its own or another frame's, is back 10 ms later."""
  back = (*timing.ANSWERED, timing.STALE)
  return [timing.Frame(i, 100 + i, status, i * 0.05, None if status == timing.SKIPPED else i * 0.05,
                       10.0 if status in back else None, slot_latency_ms=10.0 if status in back else None)
          for i, status in enumerate(statuses)]


def spoken(change: Any = None, **given: Any) -> Any:
  """What a server says of a model: a small stateful model's spec, as JetLink's own type, with `change` applied."""
  spec = backends.import_jetlink(JETLINK_DIR, 'jetlink.spec').ModelSpec(
    sha256='c' * 64, nbytes=1000, frame_skip=4, checkpoint='small/1', extra_inputs=(), output_shapes={'outputs': (1, SYNTHETIC_LAYOUT.output_nelem)},
    input_shapes={'new_img': SYNTHETIC_LAYOUT.warped_shape, 'desire': (8,), 'traffic_convention': (1, 2), 'action_t': (1, 2)},
    output_slices={'state': slice(0, 24), 'hidden_state': slice(48, 64)})
  spec = dataclasses.replace(spec, **given)
  return change(spec) if change else spec


def asked(spec: Any, *argv: str) -> tuple[Any, str, dict[str, int]]:
  """A link run against an object that says `spec` of whatever model it is asked for and answers no frame: the exit
  code, what was said, and how many engines were asked for and frames handed over."""
  seen = {'engines': 0, 'frames': 0}

  class Server:
    dead = False
    last_timings = (0, 0, 0)

    def hello(self) -> dict:
      return {'backend': 'coreml'}

    def ensure_engine(self, *args: Any, **kwargs: Any) -> Any:
      seen['engines'] += 1
      return spec

    def infer_begin(self, *args: Any, **kwargs: Any) -> int:
      seen['frames'] += 1
      return 1

    def infer_end(self, *args: Any, **kwargs: Any) -> None:
      return None

    def leave(self, *args: Any, **kwargs: Any) -> None:
      pass

    def close(self) -> None:
      pass
  client = backends.import_jetlink(JETLINK_DIR, 'jetlink.client').JetlinkClient
  with mock.patch.object(client, 'open_tcp', staticmethod(lambda *args, **kwargs: Server())):
    code, said = quiet_main('bench', '--backend', 'link', '--jetlink-dir', str(JETLINK_DIR), '--rate', '0', '--warmup', '2', '--n', '4', '--hold', '0.01',
        *argv)
  return code, said, seen


def pinned_spec(key: str) -> Any:
  """What a server would say of a pinned single-graph model that is that model: the pin's hash, size, checkpoint, width
  and declared slices."""
  entry = pins.model(key)
  declared = backends.pinned_spans(key)
  assert declared is not None
  return spoken(sha256=entry['files']['onnx']['sha256'], nbytes=entry['files']['onnx']['nbytes'], checkpoint=entry['checkpoint'],
                output_shapes={'outputs': (1, entry['output_nelem'])}, output_slices={name: slice(*span) for name, span in declared.items()})


@PINNED
class TestAServersLayoutIsHeldBeforeAnyFrame(Case):
  """A model asked for by hash alone has no file here to hold the server to, and the server's layout went unread
  until the report: frames were sent, and a state check run, under slices that could not be what they were named."""
  UNREADABLE = (
    ("the layout's action slice holds 3 values", {'action': slice(0, 3), 'hidden_state': slice(48, 64)}),
    ("output slices 'action' (0, 4) and 'lead_prob' (2, 5) overlap", {'action': slice(0, 4), 'lead_prob': slice(2, 5), 'hidden_state': slice(48, 64)}),
    ("output slice 'action' (46, 50) lies over the hidden range", {'action': slice(46, 50), 'hidden_state': slice(48, 64)}),
  )

  def setUp(self):
    helper = base.TestCompare()
    helper.setUp()
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.pack = str(helper.logged_pack(Path(self.directory.name) / 'pack', np.zeros((30, 1000), np.float32)).directory)

  def test_a_layout_that_can_be_read_is_run(self):
    for extra in ((), ('--pack', self.pack)):
      code, said, seen = asked(spoken(), *UNPINNED, *extra)
      # the object answers no frame, so the run is rejected for that and for nothing said of the model
      self.assertEqual((code, seen), (1, {'engines': 1, 'frames': 4}), said)
      self.assertNotIn('cannot start', said)

  def test_a_layout_that_cannot_be_read_as_what_it_names_sends_nothing(self):
    for why, slices in self.UNREADABLE:
      for extra in ((), ('--state-check', '4'), ('--pack', self.pack), ('--pack', self.pack, '--state-check', '4')):
        code, said, seen = asked(spoken(output_slices=slices), *UNPINNED, *extra)
        self.assertEqual((code, seen), (2, {'engines': 1, 'frames': 0}), (why, extra, said))
        self.assert_in("cannot start: the server's layout of the model cannot be read as what it names", said)
        self.assert_in(why, said)

  def test_packed_inputs_of_another_width_than_the_packs_send_nothing(self):
    def wider(spec: Any) -> Any:
      return dataclasses.replace(spec, input_shapes={**spec.input_shapes, 'desire': (9,)})
    for extra in ((), ('--state-check', '4')):
      code, said, seen = asked(spoken(wider), *UNPINNED, '--pack', self.pack, *extra)
      self.assertEqual((code, seen), (2, {'engines': 1, 'frames': 0}), said)
      self.assert_in('cannot start: the frames to send are (2, 6, 8, 16) with 12 packed inputs', said)
      self.assert_in('with 13', said)
    # with no pack the frames are made to the server's own shapes, and there is nothing of another width to send
    code, said, seen = asked(spoken(wider), *UNPINNED)
    self.assertEqual((code, seen), (1, {'engines': 1, 'frames': 4}), said)

  def test_frames_of_another_shape_than_the_packs_send_nothing(self):
    code, said, seen = asked(spoken(input_shapes={'new_img': (2, 6, 4, 4), 'desire': (8,), 'traffic_convention': (1, 2), 'action_t': (1, 2)}),
                             *UNPINNED, '--pack', self.pack, '--state-check', '4')
    self.assertEqual((code, seen), (2, {'engines': 1, 'frames': 0}), said)
    self.assert_in('cannot start: the frames to send are (2, 6, 8, 16) with 12 packed inputs', said)

  def test_a_pinned_model_asked_for_by_hash_alone_is_run_as_the_pin_declares_it(self):
    code, said, seen = asked(pinned_spec('cheddar'), '--model', 'cheddar')
    self.assertEqual((code, seen), (1, {'engines': 1, 'frames': 4}), said)
    self.assertNotIn('cannot start', said)

  def test_a_pinned_model_asked_for_by_hash_alone_and_laid_out_otherwise_sends_nothing(self):
    good = pinned_spec('cheddar')
    declared = backends.pinned_spans('cheddar')
    assert declared is not None
    start, stop = declared['plan']
    moved = {**good.output_slices, 'plan': slice(start + 1, stop + 1)}
    for extra in ((), ('--state-check', '4')):
      code, said, seen = asked(dataclasses.replace(good, output_slices=moved), '--model', 'cheddar', *extra)
      self.assertEqual((code, seen), (2, {'engines': 1, 'frames': 0}), said)
      self.assert_in('cannot start', said)
      self.assert_in('pinned with its output slices declared', said)

  def test_the_backend_itself_refuses_whoever_makes_it(self):
    client = backends.import_jetlink(JETLINK_DIR, 'jetlink.client').JetlinkClient
    closed = []
    server = mock.Mock(hello=lambda: {'backend': 'coreml'}, ensure_engine=lambda *args, **kwargs: spoken(output_slices={'action': slice(0, 3),
        'hidden_state': slice(48, 64)}),
                       close=lambda: closed.append(True))
    with mock.patch.object(client, 'open_tcp', staticmethod(lambda *args, **kwargs: server)):
      with self.assertRaises(backends.BackendError) as refused:
        backends.LinkBackend('127.0.0.1', 5599, 'c' * 64, 1000, JETLINK_DIR)
    self.assert_in('cannot be read as what it names', str(refused.exception))
    self.assertEqual(closed, [True])   # and the link it opened is closed again


class TestARecordOfAPinnedModelIsLaidOutAsItsPinDeclares(Case):
  """Two records under a pinned name that agreed on a layout that is not the model's were compared under it: their
  plan read from values that are not the plan, and found identical."""

  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def moved(self, key: str = 'cheddar', **changes: Any) -> dict:
    run = self.helper.pinned_run(key)
    declared = backends.pinned_layout(key)
    assert declared is not None
    start, stop = declared[0]['plan']
    # one value along, and the slice after it moved out of the way: a layout that is consistent and is not the pin's
    run['slices'] = {name: span for name, span in declared[0].items() if name in ('action', 'hidden_state', 'pad')} | {'plan': (start - 1, stop - 1)}
    run.update(changes)
    return run

  def test_every_pinned_single_graph_model_declares_the_layout_its_records_carry(self):
    for key, entry in pins.load()['models'].items():
      declared = backends.pinned_layout(key)
      assert declared is not None, key
      if 'output_nelem' in entry:   # a split pair's pin states no width of its own: it is its two files', one after the other
        self.assertEqual(declared[2], entry['output_nelem'], key)
      self.assertEqual(declared[1], declared[0]['hidden_state'], key)
      self.assertEqual(compare._layout_problems({'output_nelem': declared[2], 'slices': declared[0], 'hidden_range': declared[1]}), [], key)
    self.assertIsNone(backends.pinned_layout('a model with no pin'))
    self.assertIsNone(backends.pinned_layout(None))

  def test_a_split_pairs_layout_is_visions_and_then_the_policys(self):
    declared = backends.pinned_layout('gwm-v9')
    assert declared is not None
    vision, policy = backends.pinned_spans('gwm-v9', 'vision'), backends.pinned_spans('gwm-v9', 'policy')
    assert vision is not None and policy is not None
    width = vision['pad'][1]
    self.assertEqual(declared[0]['plan'], (policy['plan'][0] + width, policy['plan'][1] + width))
    self.assertEqual(declared[0]['hidden_state'], vision['hidden_state'])
    self.assertNotIn('pad', declared[0])

  def test_records_that_carry_the_pins_layout_are_compared(self):
    for key in ('cheddar', 'lebowski', 'springbok', 'fairy-tale-v1.1'):
      result = compare.parity(self.helper.pinned_run(key), self.helper.pinned_run(key))
      self.assertEqual((result['passed'], result['outcome']), (True, 'identical'), (key, result['problems']))
      self.assertEqual(compare.pinned_layout_problems(self.helper.pinned_run(key)), [])

  def test_a_record_laid_out_otherwise_is_refused_on_either_side_and_on_both(self):
    self.assertEqual(compare._layout_problems(self.moved()), [])   # consistent in itself: only the pin shows it is not the model's
    for a, b in ((self.moved(), self.moved()), (self.helper.pinned_run(), self.moved()), (self.moved(), self.helper.pinned_run())):
      result = compare.parity(a, b)
      self.assertEqual((result['passed'], result['outcome'], result['frames_compared'], result['slices']), (False, 'refused', 0, {}))
      self.assert_in("cheddar is pinned with its layout declared, and the record's output slices are not the pin's", ' '.join(result['problems']))

  def test_each_part_of_the_layout_is_held(self):
    declared = backends.pinned_layout('cheddar')
    assert declared is not None
    hidden = (declared[1][0] + 1, declared[1][1])
    for what, changes in (('output slices', {'slices': {**declared[0], 'lead_prob': (0, 3)}}),
                          ('output slices', {'slices': {name: span for name, span in declared[0].items() if name != 'action'}}),
                          ('hidden range', {'hidden_range': hidden}),
                          ('hidden range', {'hidden_range': None}),
                          ('output slices', {'slices': None})):
      run = self.helper.pinned_run()
      run.update(changes)
      problems = compare.pinned_layout_problems(run)
      self.assertEqual(len(problems), 1, changes)
      self.assert_in(f"the record's {what} are not the pin's", problems[0])

  def test_a_format_5_record_is_held_as_a_current_one_is(self):
    for fmt in (5, compare.FORMAT):
      good, bad = self.helper.pinned_run(format=fmt), self.moved(format=fmt)
      if fmt < compare.FORMAT:
        for run in (good, bad):
          run['timing'] = timing.unavailable('outputs format 5 keeps no times of its frames')
      self.assertTrue(compare.parity(good, self.helper.pinned_run())['passed'], fmt)
      self.assert_in("not the pin's", ' '.join(compare.parity(bad, self.helper.pinned_run())['problems']))

  def test_a_record_is_not_compared_with_a_log_under_another_layout(self):
    with tempfile.TemporaryDirectory() as directory:
      pack = self.helper.logged_pack(Path(directory) / 'pack', np.zeros((30, 1000), np.float32))
      result = compare.versus_logged(self.moved(), pack, 0)
    self.assertFalse(result['valid'])
    self.assert_in("not the pin's", ' '.join(result['problems']))

  def test_a_name_with_no_pin_is_held_to_no_layout(self):
    run = self.helper.run_data(self.helper.outputs.copy())
    self.assertEqual(compare.pinned_layout_problems(run), [])
    self.assertTrue(compare.parity(run, self.helper.run_data(self.helper.outputs.copy()))['passed'])


class TestAHoldIsSaidOnlyWhereSomethingShowedIt(Case):
  """With no handover seen, a run was said to hold the big model whenever it had frames: a run of skipped slots, or
  of two replies that were no output, saw none and ran no model."""
  NOTHING_SHOWN = (
    ('every slot skipped', [timing.SKIPPED] * 40),
    ('one reply that is not the output', [timing.MALFORMED]),
    ('two replies that are not the output', [timing.MALFORMED] * 2),
    ('a stale reply and then skipped slots', [timing.STALE] + [timing.SKIPPED] * 20),
    ('three frames with no valid reply, inside the settling frames', [timing.STALE, timing.MALFORMED, timing.STALE]),
  )

  def test_nothing_shown_is_no_claim_anywhere(self):
    for what, statuses in self.NOTHING_SHOWN:
      run = frames(statuses)
      self.assertEqual(timing.handovers(run, THRESHOLDS), [], what)
      account = timing.account(run, THRESHOLDS)
      self.assertIsNone(account['would_hold_big_model'], what)
      self.assertIsNone(timing.summarize(run, THRESHOLDS, 0)['would_hold_big_model'], what)
      self.assertEqual(timing.account_problems(json.loads(json.dumps(account)), run), [], what)
      claim = compare.evidence({'timing': json.loads(json.dumps(account)), 'mode': 'cadence', 'format': compare.FORMAT, 'inputs': {}})['hold_claim']
      self.assertEqual(claim, {'available': False, 'would_hold_big_model': None}, what)
      verdict = runner.verdict(run, len(run), THRESHOLDS, require_hold=True)
      self.assert_in('--require-hold: no frame got a valid reply and no handover was seen', ' '.join(verdict['problems']))
      self.assertFalse(verdict['passed'])

  def test_a_valid_reply_and_no_handover_is_a_hold(self):
    for statuses in ([timing.OK] * 40, [timing.OK], [timing.LATE] + [timing.OK] * 30, [timing.SKIPPED] * 3 + [timing.OK] * 30):
      run = frames(statuses)
      account = timing.account(run, THRESHOLDS)
      self.assertEqual((account['handovers'], account['would_hold_big_model']), ([], True), statuses[:4])
      self.assertIs(timing.summarize(run, THRESHOLDS, 0)['would_hold_big_model'], True)
      claim = compare.evidence({'timing': json.loads(json.dumps(account)), 'mode': 'cadence', 'format': compare.FORMAT, 'inputs': {}})['hold_claim']
      self.assertEqual(claim, {'available': True, 'would_hold_big_model': True})

  def test_a_handover_seen_is_no_hold_with_or_without_a_valid_reply(self):
    for statuses in ([timing.OK] * 30 + [timing.LATE] * 6, [timing.ERROR] * 6, [timing.NOT_FINITE]):
      run = frames(statuses)
      account = timing.account(run, THRESHOLDS)
      self.assertTrue(account['handovers'], statuses[:2])
      self.assertIs(account['would_hold_big_model'], False)
      self.assertIs(timing.summarize(run, THRESHOLDS, 0)['would_hold_big_model'], False)
      claim = compare.evidence({'timing': json.loads(json.dumps(account)), 'mode': 'cadence', 'format': compare.FORMAT, 'inputs': {}})['hold_claim']
      self.assertEqual(claim, {'available': True, 'would_hold_big_model': False})

  def test_where_the_rules_are_not_applied_there_is_no_claim(self):
    for rate in (0.0, 100.0):
      thresholds = dataclasses.replace(THRESHOLDS, rate_hz=rate)
      run = [dataclasses.replace(f, slot_s=f.index / rate if rate else 0.0, sent_s=f.index / rate if rate else f.sent_s) for f in frames([timing.OK] * 30)]
      self.assertIsNone(timing.account(run, thresholds)['would_hold_big_model'])
      self.assertIsNone(timing.summarize(run, thresholds, 0)['would_hold_big_model'])
    self.assertIsNone(timing.account([], THRESHOLDS)['would_hold_big_model'])
    self.assertIsNone(timing.would_hold(frames([timing.OK]), None))

  def test_a_saved_account_that_claims_a_hold_nothing_showed_is_refused(self):
    run = frames([timing.MALFORMED] * 2)
    account = json.loads(json.dumps(timing.account(run, THRESHOLDS)))
    account['would_hold_big_model'] = True   # what the last revision wrote of such a run
    said = 'the timing account says a comma would have held, and counts no valid reply or lists a handover'
    self.assertEqual(timing.account_problems(account, run), [said])
    self.assertEqual(timing.account_problems(account), [said])   # and with no frames to work it out from again
    taken = compare.timing_account({'timing': account, 'mode': 'cadence', 'format': compare.FORMAT, 'frame_times': None})
    self.assertEqual((taken['available'], taken['would_hold_big_model']), (False, None))
    self.assert_in(said, taken['reason'])
    listed = json.loads(json.dumps(timing.account(frames([timing.OK] * 30 + [timing.LATE] * 6), THRESHOLDS)))
    listed['would_hold_big_model'] = True
    self.assertEqual(timing.account_problems(listed), [said])

  def test_the_bench_says_it_and_writes_it(self):
    real = cli.SyntheticBackend
    for faults, held in (({0: 'stale', 1: 'stale'}, None), ({}, True)):
      with tempfile.TemporaryDirectory() as directory, mock.patch.object(cli, 'SyntheticBackend', lambda latency_ms, faults=faults: real(lambda i: 1.0,
          faults)):
        out, outputs = Path(directory) / 'r.json', Path(directory) / 'o.npz'
        code, said = quiet_main('bench', '--backend', 'synthetic', '--rate', '20', '--n', '2', '--warmup', '1', '--require-hold',
                                '--out', str(out), '--save-outputs', str(outputs))
        result = json.loads(out.read_text())
        self.assertIs(result['summary']['would_hold_big_model'], held, said)
        self.assertEqual(result['summary']['handovers'], [])
        unavailable = 'whether a comma would have held: unavailable (no frame got a valid reply and no handover was seen)'
        if held is None:
          self.assertEqual(code, 1, said)
          self.assert_in(unavailable, said)
          self.assert_in('REJECTED: --require-hold: no frame got a valid reply and no handover was seen', said)
        else:
          self.assertEqual(code, 0, said)
          self.assertNotIn(unavailable, said)
        if outputs.exists():
          saved = compare.load_outputs(outputs)
          self.assertIs(saved['timing']['would_hold_big_model'], held)
          self.assertEqual(compare.evidence(saved)['hold_claim'], {'available': held is True, 'would_hold_big_model': held})


class TestAFormat5FileIsWhatFormat5Wrote(Case):
  """The format kept no times. A file of it that carries some, or an account of them, was read with them left out, as
  if it were what was written: the README said it is not read."""

  def setUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.new = Path(self.directory.name) / 'new.npz'
    code, said = quiet_main('bench', '--backend', 'synthetic', '--rate', '20', '--n', '30', '--warmup', '5', '--synthetic-latency-ms', '1',
                            '--save-outputs', str(self.new))
    self.assertEqual(code, 0, said)

  def given(self, name: str, *keep: str) -> Path:
    def change(arrays: dict, meta: dict) -> None:
      kept = {key: arrays[key] for key in ('times', 'index') if key in keep}
      account = meta.get('timing')
      as_format_5(arrays, meta)
      arrays.update(kept)
      if 'timing' in keep:
        meta['timing'] = account
    return rewritten(self.new, Path(self.directory.name) / name, change)

  def test_as_written_it_is_read_and_claims_nothing_of_its_times(self):
    old = compare.load_outputs(self.given('old.npz'))
    self.assertEqual(old['timing'], timing.unavailable('outputs format 5 keeps no times of its frames'))
    mine = compare.evidence(old)
    self.assertEqual((mine['hold_claim'], mine['cadence_claim']),
                     ({'available': False, 'would_hold_big_model': None}, {'available': False, 'cadence_kept': None}))
    self.assertTrue(compare.parity(old, compare.load_outputs(self.new))['passed'])

  def test_given_times_or_an_account_of_them_it_is_not_read(self):
    for keep in (('timing',), ('times', 'index'), ('times',), ('index',), ('timing', 'times', 'index')):
      path = self.given('-'.join(keep) + '.npz', *keep)
      with self.assertRaises(ValueError) as refused:
        compare.load_outputs(path)
      self.assert_in('outputs format 5 keeps no times of its frames, and this file carries times or an account of them', str(refused.exception))
      code, said = quiet_main('compare', str(path), '--against', str(self.new))
      self.assertEqual(code, 2, said)
      self.assert_in('cannot compare', said)


if __name__ == '__main__':
  unittest.main()
