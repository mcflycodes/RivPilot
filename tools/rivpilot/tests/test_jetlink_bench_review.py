"""Regressions from the fourth review of the offline JetLink bench: what a reply must be, the reset that did not
happen, what compare will not take on trust, the stand-in's declaration, which frames a run sent, which cadence the
handover rules belong to, and the log a replay is compared with. The helpers are test_jetlink_bench's."""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, private, runner, timing
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, SYNTHETIC_NBYTES, SYNTHETIC_SHA256, Backend, BackendError, Reply, SyntheticBackend
from tools.rivpilot.jetlink_bench.backends import SyntheticModel, zero_hidden
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, PACKAGE, REFERENCE, ROOT, RUNNER, SERVER_INFO, STAND_IN_INFO, THRESHOLDS
from tools.rivpilot.tests.test_jetlink_bench import Case, FakeClock, inputs_for, paced, refused_by_parser, statuses, strict_json, whole_run_inputs


class Scripted(Backend):
  """The synthetic model, with each frame's Reply passed through `edit(index, reply)` and every reset recorded."""
  layout = SYNTHETIC_LAYOUT

  def __init__(self, edit=lambda index, reply: reply):
    self.info, self.model, self.edit, self.index = dict(STAND_IN_INFO), SyntheticModel(), edit, 0
    self.resets: list[bool] = []

  def infer(self, frame_id: int, warped: np.ndarray, packed: np.ndarray, reset: bool, hold_s: float) -> Reply:
    self.resets.append(reset)
    if reset:
      self.model.reset()
    reply = Reply(zero_hidden(self.model.step(warped, packed), self.layout), frame_id, server_ms=1.0)
    self.index += 1
    return self.edit(self.index - 1, reply)


def spoil(at: int, how: str):
  """An edit for Scripted: frame `at` comes back wrong in the way named."""
  def edit(index: int, reply: Reply) -> Reply:
    if index != at:
      return reply
    assert reply.output is not None
    if how == 'nan':
      reply.output[3] = np.nan
    elif how == 'inf':
      reply.output[3] = np.inf
    elif how == 'narrow':
      reply.output = reply.output[:-1]
    elif how == 'wide':
      reply.output = np.concatenate([reply.output, np.zeros(1, np.float32)])
    elif how == 'square':
      reply.output = reply.output.reshape(8, 8)
    elif how == 'float64':
      reply.output = reply.output.astype(np.float64)
    elif how == 'nameless':
      reply.frame_id = None
    elif how == 'other frame':
      reply.frame_id = (reply.frame_id or 0) + 7
    return reply
  return edit


SPOILED = {'nan': timing.NOT_FINITE, 'inf': timing.NOT_FINITE, 'narrow': timing.MALFORMED, 'wide': timing.MALFORMED, 'square': timing.MALFORMED,
           'float64': timing.MALFORMED, 'nameless': timing.STALE, 'other frame': timing.STALE}


class TestReplyIsChecked(Case):
  """No reply counts as an answer on the backend's word: width, type, finiteness and frame are checked by the bench,
  in a timed run whether or not outputs are kept, and in the state check."""
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 30)
  UNPACED = timing.Thresholds(rate_hz=0.0)

  def test_a_reply_that_is_not_the_models_finite_output_for_its_frame_is_not_an_answer(self):
    for how, status in SPOILED.items():
      for keep in (False, True):
        frames, outputs = runner.run(Scripted(spoil(5, how)), self.SOURCE, self.UNPACED, keep_outputs=keep)
        self.assertEqual((len(frames), frames[5].status, [f.status for f in frames].count(timing.OK)), (30, status, 29), (how, keep))
        self.assertFalse(runner.verdict(frames, 30, self.UNPACED)['passed'], (how, keep))
        if outputs is not None:
          self.assertTrue(np.isnan(outputs[5]).all() and np.isfinite(outputs[4]).all() and np.isfinite(outputs[6]).all(), how)
    self.assert_in('did not flag', runner.run(Scripted(spoil(5, 'nan')), self.SOURCE, self.UNPACED)[0][5].note)
    self.assert_in('float32 (64,)', runner.run(Scripted(spoil(5, 'narrow')), self.SOURCE, self.UNPACED)[0][5].note)
    self.assertEqual(runner.run(Scripted(spoil(5, 'nameless')), self.SOURCE, self.UNPACED)[0][5].note, 'reply names no frame')

  def test_the_verdict_names_a_malformed_reply(self):
    frames, _ = runner.run(Scripted(spoil(5, 'narrow')), self.SOURCE, self.UNPACED)
    self.assert_in("1 frames got a reply that is not the model's output vector", runner.verdict(frames, 30, self.UNPACED)['problems'])

  def test_a_paced_run_holds_replies_to_the_same_rules(self):
    for how, status in SPOILED.items():
      clock = FakeClock()
      backend = Scripted(spoil(5, how))
      frames, _ = runner.run(backend, self.SOURCE, THRESHOLDS, hold_s=THRESHOLDS.lost_s, clock=clock, sleep=clock.sleep)
      self.assertEqual(frames[5].status, status, how)
      self.assertFalse(runner.verdict(frames, 30, THRESHOLDS, require_hold=True)['passed'], how)

  def test_the_state_check_holds_every_reply_to_the_same_rules(self):
    # frame 3 of pass A, frame 15 in pass B, frame 36 alone in pass D: each stops the check, naming the pass
    for at, name in ((3, 'A'), (15, 'B'), (30, 'C'), (36, 'D'), (37, 'E'), (38, 'D2'), (39, 'E2')):
      for how, status in SPOILED.items():
        with self.assertRaisesRegex(BackendError, f"state check, pass {name}, frame \\d+: {status}", msg=(at, how)):
          runner.state_check(Scripted(spoil(at, how)), self.SOURCE, n=12)
    self.assertTrue(runner.state_check(Scripted(), self.SOURCE, n=12)['passed'])

  def test_the_command_line_rejects_a_run_with_an_unflagged_nan_saved_or_not(self):
    real = cli.SyntheticBackend
    faulty = lambda latency_ms: real(latency_ms, faults={7: 'nan'}, sleep=lambda seconds: None)   # noqa: E731
    with mock.patch.object(cli, 'SyntheticBackend', faulty), tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()) as said:
      unsaved = cli.main(['bench', '--backend', 'synthetic', '--rate', '0', '--n', '20'])
      saved = cli.main(['bench', '--backend', 'synthetic', '--rate', '0', '--n', '20', '--save-outputs', str(Path(directory) / 'o.npz')])
      loaded = compare.load_outputs(Path(directory) / 'o.npz')
    self.assertEqual((unsaved, saved), (1, 1))
    self.assert_in('REJECTED: 1 frames got an output that is not finite', said.getvalue())
    self.assertEqual((loaded['status'][7], loaded['verdict']['passed'], loaded['inputs']['frames_answered']), ('not_finite', False, 19))


class ResetsOnlyAtFirst(SyntheticBackend):
  """Clears its state for the first two resets it is asked for and for none after: passes A and B look right."""

  def __init__(self):
    super().__init__(sleep=lambda seconds: None)
    self.resets = 0

  def infer(self, frame_id, warped, packed, reset, hold_s):
    self.resets += reset
    return super().infer(frame_id, warped, packed, reset and self.resets <= 2, hold_s)


class TestTheResetThatDidNotHappen(Case):
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 30)

  def test_the_previous_output_in_answer_to_a_reset_frame_fails_the_state_check(self):
    """n 12, the 37th frame (pass D, the reset and one frame) answered with the output before it: once this passed."""
    backend = SyntheticBackend(latency_ms=lambda index: 0.0, faults={36: 'repeat'}, sleep=lambda seconds: None)
    result = runner.state_check(backend, self.SOURCE, n=12)
    self.assertFalse(result['passed'])
    self.assertTrue(result['history_feeds_output'])   # the one thing D was held to before: it differs from A's last output
    self.assertEqual((result['reset_changes_the_next_output'], result['since_previous_output_max_abs_difference'], result['lone_frame_reproduces']),
                     (False, 0.0, False))
    self.assert_in('the previous output again, or no reset', ' '.join(result['problems']))

  def test_each_lone_frame_pass_is_guarded(self):
    for at, flag in ((36, 'reset_changes_the_next_output'), (38, 'lone_frame_reproduces')):
      backend = SyntheticBackend(latency_ms=lambda index: 0.0, faults={at: 'repeat'}, sleep=lambda seconds: None)
      try:
        result = runner.state_check(backend, self.SOURCE, n=12)
      except BackendError as e:   # a repeat for a different input is caught as stale before any comparison
        self.assert_in('output repeats the previous frame', str(e))
        continue
      self.assertFalse(result['passed'] or result[flag], at)

  def test_a_reset_is_held_to_the_answer_a_fresh_start_gave(self):
    result = runner.state_check(ResetsOnlyAtFirst(), self.SOURCE, n=12)
    self.assertFalse(result['passed'])
    self.assertFalse(result['reset_gives_the_fresh_answer'])
    self.assert_in('that reset did not clear the state', ' '.join(result['problems']))
    honest = runner.state_check(SyntheticBackend(sleep=lambda seconds: None), self.SOURCE, n=12)
    self.assertEqual((honest['passed'], honest['fresh_answer_max_abs_error'], honest['lone_frame_max_abs_error']), (True, 0.0, 0.0))
    for flag in ('reset_reproduces', 'state_kept_without_reset', 'history_feeds_output', 'reset_changes_the_next_output', 'reset_gives_the_fresh_answer',
                 'lone_frame_reproduces'):
      self.assertTrue(honest[flag], flag)

  def test_only_a_valid_answer_takes_the_reset_as_done(self):
    for how in SPOILED:
      backend = Scripted(spoil(0, how))
      frames, _ = runner.run(backend, self.SOURCE, timing.Thresholds(rate_hz=0.0), n=4)
      self.assertEqual((frames[0].status, backend.resets), (SPOILED[how], [True, True, False, False]), how)
    for fault in ('missing', 'not_finite', 'stale', 'nan'):
      clock = FakeClock()
      backend = SyntheticBackend(faults={0: fault, 1: fault}, sleep=clock.sleep)
      asked: list[bool] = []
      real = backend.infer
      def spy(frame_id, warped, packed, reset, hold_s, real=real, asked=asked):
        asked.append(reset)
        return real(frame_id, warped, packed, reset, hold_s)
      backend.infer = spy   # type: ignore[method-assign]
      frames, _ = runner.run(backend, runner.SyntheticSource(SYNTHETIC_LAYOUT, 40), THRESHOLDS, hold_s=THRESHOLDS.lost_s, clock=clock, sleep=clock.sleep)
      self.assertEqual(asked[:4], [True, True, True, False], fault)

  def test_a_repeated_output_does_not_become_the_output_to_compare_with(self):
    """Two repeats in a row: the second is still the old output for a new input, and is still stale."""
    frames, _ = paced(faults={5: 'repeat', 6: 'repeat'}, n=12)
    self.assertEqual(statuses(frames)[4:8], [timing.OK, timing.STALE, timing.STALE, timing.OK])

  def test_a_faulty_frame_leaves_the_synthetic_model_where_it_was_reset_included(self):
    for fault in ('missing', 'not_finite', 'stale', 'nan', 'repeat'):
      backend = SyntheticBackend(latency_ms=lambda index: 0.0, faults={3: fault}, sleep=lambda seconds: None)
      for index in range(3):
        backend.infer(*self.SOURCE.get(index), reset=index == 0, hold_s=1.0)
      before = backend.model.state.copy()
      self.assertTrue(before.any())
      backend.infer(*self.SOURCE.get(3), reset=True, hold_s=1.0)
      np.testing.assert_array_equal(backend.model.state, before, fault)
      # and the frame after is answered as if the faulty one had never been sent
      clean = SyntheticBackend(latency_ms=lambda index: 0.0, sleep=lambda seconds: None)
      for index in (0, 1, 2, 4):
        expected = clean.infer(*self.SOURCE.get(index), reset=index == 0, hold_s=1.0).output
      np.testing.assert_array_equal(backend.infer(*self.SOURCE.get(4), reset=False, hold_s=1.0).output, expected, fault)


class TestWhatCompareWillNotTakeOnTrust(Case):
  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()

  def run_data(self, **changes: Any) -> dict:
    return self.helper.run_data(self.helper.outputs.copy(), **changes)

  def refused(self, said: str, **changes: Any) -> None:
    for both in (True, False):
      result = compare.parity(self.run_data(**changes) if both else self.run_data(), self.run_data(**changes))
      self.assertFalse(result['passed'], (said, both))
      self.assertEqual((result['frames_compared'], result['slices'], result['claim']), (0, {}, 'none: the runs were not compared'))
      self.assert_in(said, ' '.join(result['problems']), changes)

  def test_a_model_is_named_by_all_of_its_files_and_no_others(self):
    split = {**REFERENCE, 'layout': 'split'}
    del split['sha256']
    self.refused('a model is an onnx, or a vision and a policy', model={'vision': 'a' * 64}, backend=split)
    self.refused('a model is an onnx, or a vision and a policy', model={'policy': 'a' * 64}, backend=split)
    self.refused('a model is an onnx, or a vision and a policy', model={'weights': 'a' * 64})
    self.refused('a model is an onnx, or a vision and a policy', model={'onnx': 'a' * 64, 'policy': 'b' * 64})
    self.refused("the backend's layout is 'stateful' and the model files are ['policy', 'vision']", model={'vision': 'a' * 64, 'policy': 'b' * 64})
    self.refused("the backend's layout is 'split' and the model files are ['onnx']", backend={**split, 'sha256': 'a' * 64})
    both = {'vision': 'a' * 64, 'policy': 'b' * 64}
    self.assertTrue(compare.parity(self.run_data(model=both, backend=split), self.run_data(model=dict(both), backend=dict(split)))['passed'])

  def test_a_run_under_a_pinned_name_carries_exactly_the_pinned_hashes(self):
    pinned = pins.load()['models']
    gwm = {part: f['sha256'] for part, f in pinned['gwm-v9']['files'].items()}
    self.assertEqual(set(gwm), {'vision', 'policy'})
    split = {'backend': 'onnxruntime-cpu', 'layout': 'split'}
    declared = backends.pinned_layout('gwm-v9')   # a record of a pinned model is laid out as its pin declares
    assert declared is not None
    outputs = np.random.default_rng(3).normal(size=(30, declared[2])).astype(np.float32)
    outputs[:, slice(*declared[1])] = 0
    good: dict[str, Any] = {'name': 'gwm-v9', 'model': gwm, 'backend': split, 'slices': dict(declared[0]), 'hidden_range': declared[1],
                            'output_nelem': declared[2]}
    result = compare.parity(self.helper.run_data(outputs.copy(), **good), self.helper.run_data(outputs.copy(), **good))
    self.assertTrue(result['passed'], result['problems'])
    self.refused('the run is of gwm-v9', name='gwm-v9', model={**gwm, 'policy': 'b' * 64}, backend=split)
    self.refused('the run is of gwm-v9', name='gwm-v9', model={**gwm, 'vision': 'b' * 64}, backend=split)
    self.refused('a model is an onnx, or a vision and a policy', name='gwm-v9', model={'vision': gwm['vision']}, backend=split)
    cheddar = pinned['cheddar']['files']['onnx']['sha256']
    self.refused('the run is of cheddar', name='cheddar')
    self.assertEqual(self.helper.pinned_run('cheddar')['model'], {'onnx': cheddar})
    self.assertTrue(compare.parity(self.helper.pinned_run('cheddar'), self.helper.pinned_run('cheddar'))['passed'])

  def test_how_the_files_are_known_must_be_what_the_backend_shows(self):
    self.refused('on a backend that is not the local reference', backend=dict(SERVER_INFO))
    self.refused('on a backend that is not the local reference', backend={})
    self.refused('on a backend that is not the local reference', backend={'backend': 'coreml', 'sha256': 'a' * 64})
    self.refused('the backend loaded a file with another hash', backend={**REFERENCE, 'sha256': 'b' * 64})
    server: dict[str, Any] = {'verification': compare.REPORTED_BY_SERVER, 'backend': dict(SERVER_INFO)}
    self.assertTrue(compare.parity(self.run_data(**server), self.run_data(**server))['passed'])
    self.refused('on a backend that is not a server marked as unverified', verification=compare.REPORTED_BY_SERVER)
    self.refused('on a backend that is not a server marked as unverified', verification=compare.REPORTED_BY_SERVER,
                 backend={**SERVER_INFO, 'server_verified': True})
    self.refused('are not one hash', verification=compare.REPORTED_BY_SERVER, backend={**SERVER_INFO, 'requested_sha256': 'b' * 64})
    self.refused('are not one hash', verification=compare.REPORTED_BY_SERVER, backend={**SERVER_INFO, 'sha256': 'b' * 64})

  def test_the_stand_in_is_claimed_whole_or_not_at_all(self):
    whole: dict[str, Any] = {'verification': compare.STAND_IN, 'model': {'synthetic': SYNTHETIC_SHA256}, 'backend': dict(STAND_IN_INFO), 'name': 'synthetic'}
    self.assertTrue(compare.parity(self.run_data(**whole), self.run_data(**whole))['passed'])
    for change in ({'verification': compare.VERIFIED_LOCALLY}, {'verification': compare.REPORTED_BY_SERVER}, {'model': {'onnx': SYNTHETIC_SHA256}},
                   {'model': {'synthetic': 'a' * 64}}, {'backend': dict(REFERENCE)}, {'backend': {**STAND_IN_INFO, 'stand_in': False}}):
      self.refused('the synthetic stand-in is claimed in part', **{**whole, **change})
    self.refused('the synthetic stand-in is claimed in part', verification=compare.STAND_IN)
    self.refused('the synthetic stand-in is claimed in part', name='synthetic')
    self.refused('the synthetic stand-in is claimed in part', backend={**REFERENCE, 'stand_in': True})
    self.refused('the synthetic stand-in is claimed in part', model={'onnx': SYNTHETIC_SHA256}, backend={**REFERENCE, 'sha256': SYNTHETIC_SHA256})

  def test_the_code_that_made_it_is_named_by_revision_and_start(self):
    for change, said in (({'revision': None}, 'no revision of the code'), ({'revision': 'r'}, 'no revision of the code'),
                         ({'revision': 'A' * 40}, 'no revision'),
                         ({'dirty': None}, 'whether the code had local changes'), ({'dirty': 'no'}, 'whether the code had local changes'),
                         ({'started_utc': None}, 'no time the run started'), ({'started_utc': 'yesterday'}, 'no time the run started'),
                         ({'started_utc': '2000-01-01T00:00:00'}, 'no time the run started'), ({'run_id': ''}, 'identity of the code'),
                         ({'run_id': 7}, 'identity of the code')):
      self.refused(said, runner={**RUNNER, **change})
    dirty = {**RUNNER, 'dirty': True}   # local changes are recorded, not refused: the result shows them
    result = compare.parity(self.run_data(runner=dirty), self.run_data(runner=dict(dirty)))
    self.assertTrue(result['passed'] and result['runners']['a']['dirty'])

  def test_the_inputs_account_of_themselves_must_add_up(self):
    base = inputs_for(40)
    self.refused('only a pack is a recording', inputs={**base, 'kind': 'synthetic', 'recorded': True})
    self.refused('only a pack is a recording', inputs={**base, 'recorded': False})
    self.refused('the frame counts do not add up', inputs={**base, 'source_frames': 3})
    self.refused('the frame counts do not add up', inputs={**base, 'frames_answered': 41})
    self.refused('the frame counts do not add up', inputs={**base, 'frames_skipped': 1})
    fewer = {'frames_attempted': 39, 'frames_sent': 39, 'frames_answered': 39}
    self.refused('the inputs say 39 frames were asked for, the run says 40', inputs={**base, 'frames_requested': 39, **fewer})
    self.refused('no count inputs.frames_not_reached', inputs={**base, 'frames_not_reached': -1})
    self.refused('inputs.sent_sha256', inputs={**base, 'sent_sha256': None})
    self.refused('inputs.answered_sha256', inputs={**base, 'frames_answered': 0})
    self.refused('do not stand for what was asked', inputs={**base, 'frames_answered': 39, 'answered_sha256': 'd' * 64})
    others = {'attempted_sha256': 'd' * 64, 'sent_sha256': 'd' * 64, 'answered_sha256': 'd' * 64}
    self.refused('do not stand for what was asked', inputs={**base, **fewer, **others, 'frames_skipped': 1})
    # fewer frames cannot have the identity of more, nor the same frames two identities
    self.refused('inputs.frames_sent and inputs.frames_answered are 40 and 39 frames, and their identities are the same',
                 inputs={**base, 'frames_answered': 39})
    self.refused('inputs.frames_sent and inputs.frames_answered are 40 and 40 frames, and their identities are not',
                 inputs={**base, 'answered_sha256': 'd' * 64})
    self.refused('all of the source was asked for', inputs=inputs_for(40, kind='synthetic', source_sha256='d' * 64))
    # the same hash under two kinds is not the same input
    result = compare.parity(self.run_data(), self.run_data(inputs=inputs_for(40, kind='synthetic')))
    self.assert_in('the two runs are of different kinds of input', result['problems'])
    other_source = compare.parity(self.run_data(inputs=inputs_for(40, source_frames=50, source_sha256='d' * 64)),
                                  self.run_data(inputs=inputs_for(40, source_frames=50, source_sha256='f' * 64)))
    self.assert_in('the two runs draw on different sources', other_source['problems'])

  def test_a_verdict_that_contradicts_itself_is_no_verdict(self):
    self.refused('the verdict says the run passed and lists a rejection: a comma would have handed back',
                 verdict={'passed': True, 'problems': ['a comma would have handed back to the small model']})
    self.refused('the verdict says the run was rejected and gives no reason', verdict={'passed': False, 'problems': []})
    self.refused('no verdict', verdict={'passed': True, 'problems': [3]})
    self.refused('no verdict', verdict={'passed': 'yes', 'problems': []})
    self.refused('no verdict', verdict={'passed': True, 'problems': 'none'})

  def test_save_outputs_applies_the_same_rules(self):
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 2)
    good: dict[str, Any] = {'inputs': whole_run_inputs(source, 2), 'model': {'synthetic': SYNTHETIC_SHA256}, 'runner': dict(RUNNER), 'requested': 2,
                            'mode': 'cadence', 'verdict': {'passed': True, 'problems': []}, 'verification': compare.STAND_IN}
    bad: list[tuple[dict, dict]] = [({}, {'verification': compare.VERIFIED_LOCALLY}), ({}, {'model': {'onnx': SYNTHETIC_SHA256}}),
                                    ({}, {'runner': {**RUNNER, 'revision': None}}), ({}, {'verdict': {'passed': True, 'problems': ['x']}}),
                                    ({'stand_in': False}, {})]
    with tempfile.TemporaryDirectory() as directory:
      for number, (info, change) in enumerate(bad):
        path = Path(directory) / f'{number}.npz'
        with self.assertRaisesRegex(ValueError, 'not written without their full provenance'):
          compare.save_outputs(path, np.zeros((2, 64), np.float32), [1, 2], ['ok', 'ok'], SYNTHETIC_LAYOUT, {**STAND_IN_INFO, **info}, **{**good, **change})
        self.assertFalse(path.exists())

  def test_an_outputs_file_from_before_these_rules_is_refused(self):
    with tempfile.TemporaryDirectory() as directory:
      old = Path(directory) / 'old.npz'
      np.savez_compressed(old, outputs=np.zeros((2, 64), np.float32), frame_id=np.array([1, 2]), status=np.array(['ok', 'ok']),
                          meta=json.dumps({'format': 3, 'name': 'x', 'output_slices': {}, 'hidden_range': None, 'backend': {}}))
      with self.assertRaisesRegex(ValueError, 'outputs format 3, this tool reads 5'):
        compare.load_outputs(old)


class TestScaleIsNotParity(Case):
  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = self.helper.outputs

  def test_ten_times_the_output_correlates_perfectly_and_is_not_parity(self):
    for factor in (10.0, 0.1, 2.0, -1.0):
      scaled = (self.outputs * np.float32(factor)).astype(np.float32)
      result = compare.parity(self.helper.run_data(self.outputs), self.helper.run_data(scaled))
      plan = result['slices']['plan']
      self.assertFalse(result['passed'] or plan['passed'], factor)
      self.assertAlmostEqual(plan['gain_of_b_on_a'], factor, places=5)
      if factor > 0:
        self.assertGreater(plan['correlation'], 0.9999)   # the measure that alone once passed it
      self.assert_in('slice plan disagrees', result['problems'])
      # it was compared, and found apart: that is a measurement, and is not said to be no comparison
      self.assertEqual((result['outcome'], result['compared'], result['refusals']), ('disagreed', True, []))
      self.assert_in('disagreement measured', result['claim'])

  def test_a_pass_short_of_identical_claims_only_what_the_gate_can_show(self):
    same = compare.parity(self.helper.run_data(self.outputs), self.helper.run_data(self.outputs.copy()))
    self.assertEqual((same['passed'], same['identical'], same['claim']), (True, True, 'identical: every compared value is the same, bit for bit'))
    close = compare.parity(self.helper.run_data(self.outputs), self.helper.run_data(self.outputs + np.float32(1e-4)))
    self.assertTrue(close['passed'] and not close['identical'])
    self.assert_in('not a claim that the outputs are the same', close['claim'])
    self.assertAlmostEqual(close['slices']['plan']['gain_of_b_on_a'], 1.0, places=3)

  def test_a_slice_too_flat_to_correlate_is_held_to_its_error(self):
    flat = np.full((40, 1000), 2.0, np.float32)
    off = flat.copy()
    off[:, :990] = 2.1
    self.assertTrue(compare.parity(self.helper.run_data(flat), self.helper.run_data(off))['passed'])
    off[:, :990] = 2.5
    result = compare.parity(self.helper.run_data(flat), self.helper.run_data(off))
    self.assertEqual((result['passed'], result['slices']['plan']['correlation']), (False, None))


class TestWhichFramesAndWhichCadence(Case):
  SOURCE = runner.SyntheticSource(SYNTHETIC_LAYOUT, 30)
  COUNTS = ('frames_requested', 'frames_sent', 'frames_skipped', 'frames_not_reached', 'frames_answered')

  def identities(self, frames) -> dict:
    digests = runner.frame_digests(self.SOURCE, 30)
    inputs = runner.input_identity(self.SOURCE, 30, digests)
    return {**inputs, **runner.coverage_identity(inputs, self.SOURCE.warped_shape, digests, frames)}

  def test_a_whole_run_sent_and_answered_what_it_was_asked(self):
    frames, _ = paced(n=30)
    inputs = self.identities(frames)
    self.assertEqual([inputs[key] for key in self.COUNTS], [30, 30, 0, 0, 30])
    self.assertTrue(inputs['sha256'] == inputs['sent_sha256'] == inputs['answered_sha256'] == inputs['source_sha256'])

  def test_replies_of_116_ms_leave_frames_unsent_and_the_record_says_which(self):
    frames, _ = paced(latency_ms=lambda index: 116.0, n=30)
    inputs = self.identities(frames)
    sent = [f.index for f in frames if f.sent_s is not None]
    self.assertEqual((len(sent), statuses(frames).count(timing.SKIPPED)), (13, 17))
    self.assertEqual([inputs[key] for key in self.COUNTS], [30, 13, 17, 0, 13])
    self.assertEqual(len({inputs['sha256'], inputs['sent_sha256']}), 2)
    self.assertEqual(inputs['sent_sha256'], inputs['answered_sha256'])   # every frame sent was answered, late
    # the identity is of those frames: sending exactly them from the start would be the same input
    digests = runner.frame_digests(self.SOURCE, 30)
    self.assertEqual(inputs['sent_sha256'], runner.set_identity('synthetic', self.SOURCE.warped_shape, digests, sent))
    self.assertNotEqual(inputs['sent_sha256'], runner.set_identity('synthetic', self.SOURCE.warped_shape, digests, range(13)))

  def test_a_truncated_run_records_what_it_never_reached(self):
    frames, _ = paced(faults={5: 'error'}, n=30)
    inputs = self.identities(frames)
    self.assertEqual([inputs[key] for key in self.COUNTS], [30, 6, 0, 24, 5])
    self.assertEqual(len({inputs['sha256'], inputs['sent_sha256'], inputs['answered_sha256']}), 3)

  def test_sent_and_answered_part_when_a_frame_gets_no_valid_answer(self):
    frames, _ = runner.run(SyntheticBackend(faults={4: 'nan'}, sleep=lambda seconds: None), self.SOURCE, timing.Thresholds(rate_hz=0.0))
    inputs = self.identities(frames)
    self.assertEqual((inputs['frames_sent'], inputs['frames_answered'], inputs['sent_sha256'] == inputs['sha256']), (30, 29, True))
    self.assertNotEqual(inputs['answered_sha256'], inputs['sha256'])
    nothing, _ = runner.run(SyntheticBackend(faults={0: 'error'}, sleep=lambda seconds: None), self.SOURCE, timing.Thresholds(rate_hz=0.0))
    empty = self.identities(nothing)
    self.assertEqual((empty['frames_sent'], empty['frames_answered'], empty['answered_sha256']), (1, 0, None))

  def test_the_report_and_the_outputs_file_carry_the_three_identities(self):
    with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()) as said:
      out, saved = Path(directory) / 'r.json', Path(directory) / 'o.npz'
      code = cli.main(['bench', '--backend', 'synthetic', '--synthetic-latency-ms', '116', '--rate', '20', '--n', '30', '--warmup', '2',
                       '--out', str(out), '--save-outputs', str(saved)])
      report, loaded = strict_json(out.read_text()), compare.load_outputs(saved)
      against_itself = compare.parity(loaded, compare.load_outputs(saved))
    inputs = report['inputs']
    self.assertEqual(code, 1)   # no frame in time
    self.assertEqual(inputs['frames_requested'], 30)
    self.assertEqual(inputs['frames_sent'] + inputs['frames_skipped'], 30)
    self.assertLess(inputs['frames_sent'], 30)
    self.assertNotEqual(inputs['sha256'], inputs['sent_sha256'])
    self.assertEqual(loaded['inputs']['sent_sha256'], inputs['sent_sha256'])
    self.assert_in(f"frames: 30 asked for, {inputs['frames_sent']} sent, {inputs['frames_skipped']} skipped, 0 not reached", said.getvalue())
    self.assertFalse(against_itself['passed'])

  def test_a_rate_that_gives_no_period_is_refused(self):
    for rate in (1e-309, 5e-324, 1e-320):
      thresholds = timing.Thresholds(rate_hz=rate)
      self.assert_in('gives no usable frame period (inf s)', thresholds.problem() or '')
      with self.assertRaisesRegex(ValueError, 'no usable frame period'):
        _ = thresholds.period_s
      with self.assertRaisesRegex(ValueError, 'no usable frame period'):
        runner.run(SyntheticBackend(sleep=lambda seconds: None), self.SOURCE, thresholds)
      self.assert_in('no usable frame period', ' '.join(runner.verdict([], 30, thresholds)['problems']))
      with self.assertRaisesRegex(SystemExit, '--rate: a rate of .* Hz gives no usable frame period'), contextlib.redirect_stderr(io.StringIO()):
        cli.main(['bench', '--backend', 'synthetic', '--n', '30', '--rate', repr(rate)])
    # a period whose last slot is not a finite time is no better
    self.assert_in('no usable frame period', timing.Thresholds(rate_hz=1e-300).problem(10 ** 9) or '')
    not_rates: list[Any] = [float('nan'), float('inf'), -1.0, True, '20']
    for rate in not_rates:
      self.assert_in('neither a pace nor none', timing.Thresholds(rate_hz=rate).problem() or '', rate)
    for rate in (0.0, 20.0, 100.0, 0.5):
      self.assertIsNone(timing.Thresholds(rate_hz=rate).problem(1200), rate)
    self.assertEqual((timing.Thresholds(rate_hz=0.0).period_s, timing.Thresholds(rate_hz=20.0).period_s), (0.0, 0.05))

  def test_the_handover_rules_are_asked_only_at_the_commas_cadence(self):
    self.assertTrue(THRESHOLDS.comma_cadence and timing.Thresholds.from_pins(pins.load()).comma_cadence)
    self.assertEqual(timing.Thresholds.from_pins(pins.load()).comma_rate_hz, pins.load()['timing']['rate_hz'])
    fast = timing.Thresholds(rate_hz=100.0)
    self.assertFalse(fast.comma_cadence or timing.Thresholds(rate_hz=0.0).comma_cadence)
    clock = FakeClock()
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 300)
    frames, _ = runner.run(SyntheticBackend(lambda index: 15.0, sleep=clock.sleep), source, fast, hold_s=fast.lost_s, clock=clock, sleep=clock.sleep)
    summary = timing.summarize(frames, fast)
    # 15 ms replies at 100 Hz: once scored by a comma's rules as if a comma ran at 100 Hz
    self.assertEqual((summary['mode'], summary['comma_cadence'], summary['would_hold_big_model'], summary['handovers'], summary['lost_link_frames']),
                     ('cadence', False, None, [], None))
    self.assert_in("not applied: they are a comma's at 20 Hz, and this run is paced at 100 Hz", summary['handover_rules'])
    self.assertIsNotNone(summary['missed_deadlines'])   # slots and deadlines it still has
    for latency in (15.0, 1.0):
      clock = FakeClock()
      backend = SyntheticBackend(lambda index, ms=latency: ms, sleep=clock.sleep)
      frames, _ = runner.run(backend, source, fast, hold_s=fast.lost_s, clock=clock, sleep=clock.sleep)
      verdict = runner.verdict(frames, 300, fast, require_hold=True)
      self.assertFalse(verdict['passed'], latency)
      self.assert_in("--require-hold needs the comma's own cadence of 20 Hz", ' '.join(verdict['problems']))
    self.assertTrue(runner.verdict(frames, 300, fast)['passed'])   # without the question, a whole run at 100 Hz is a whole run
    at_cadence = timing.summarize(paced(n=40)[0], THRESHOLDS)
    self.assertEqual((at_cadence['comma_cadence'], at_cadence['would_hold_big_model'], at_cadence['handover_rules']), (True, True, 'applied'))

  def test_the_command_line_refuses_require_hold_off_the_commas_cadence(self):
    for rate in ('100', '19.9', '40', '1'):
      with self.assertRaisesRegex(SystemExit, f"a comma runs its model at 20 Hz: the handover rules say nothing about a run paced at {rate} Hz"):
        cli.main(['bench', '--backend', 'synthetic', '--n', '100', '--rate', rate, '--require-hold', '--synthetic-latency-ms', '1'])
    with contextlib.redirect_stderr(io.StringIO()) as said:
      self.assertEqual(cli.main(['bench', '--backend', 'synthetic', '--n', '40', '--rate', '100', '--synthetic-latency-ms', '1']), 0)
    self.assert_in("handover rules not applied: they are a comma's at 20 Hz", said.getvalue())

  def test_warmup_counts_are_reported_for_what_they_are(self):
    frames, _ = paced(faults={2: 'missing', 4: 'missing'}, n=60)
    summary = timing.summarize(frames, THRESHOLDS, warmup=10)
    in_warmup = sum(f.latency_ms is not None for f in frames[:10])
    self.assertLess(in_warmup, 10)   # unanswered and skipped frames have no time to leave out
    self.assertEqual(summary['warmup'], {'frames_asked': 10, 'frames_by_position': 10, 'reply_times_left_out': in_warmup,
                                         'reply_times_kept': summary['latency_ms']['n'],
                                         'send_slips_left_out': sum(f.sent_s is not None for f in frames[:10]),
                                         'send_slips_kept': summary['send_slip_ms']['n'],
                                         'applies_to': 'the distributions of times only (send to reply, slot to reply, send slip, server): '
                                                       + 'every count, deadline and handover uses every frame'})
    self.assertEqual(sum(summary['counts'].values()), 60)
    self.assertEqual(timing.summarize(frames[:4], THRESHOLDS, warmup=10)['warmup']['frames_by_position'], 4)


class TestTheLogComparedWith(Case):
  def setUp(self):
    self.helper = base.TestCompare()
    self.helper.setUp()
    self.outputs = np.random.default_rng(2).normal(size=(30, 1000)).astype(np.float32)
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.pack = self.helper.logged_pack(Path(self.directory.name), self.outputs)

  def against(self, pack=None, **changes) -> dict:
    pack = pack or self.pack
    run = self.helper.run_data(self.outputs)
    run['inputs'] = whole_run_inputs(pack, 30)
    run.update(changes)
    with np.errstate(all='raise'):   # a comparison that divides by zero or averages nothing is a bug, not a result
      return compare.versus_logged(run, pack, warmup=5)

  def test_the_untouched_pack_compares(self):
    result = self.against()
    self.assertTrue(result['valid'], result['problems'])
    self.assertEqual(result['frames_compared'], 25)

  def test_a_required_metric_with_nothing_to_compare_is_not_agreement(self):
    self.pack.logged['desired_acceleration'][1:] = np.nan
    result = self.against()
    self.assertEqual((result['valid'], result['requested_acceleration']['values_compared']), (False, 0))
    self.assert_in('nothing to compare for requested_acceleration: every logged value it needs is absent', result['problems'])
    self.pack.logged['desired_acceleration'][:] = np.nan
    self.assert_in('no desired acceleration on the first frame', ' '.join(self.against()['problems']))

  def test_a_plan_logged_as_all_nan_is_not_agreement(self):
    for name, metric in (('position', 'plan_position_x'), ('velocity', 'plan_velocity_x'), ('acceleration', 'plan_acceleration_x')):
      pack = self.helper.logged_pack(Path(self.directory.name) / name, self.outputs)
      pack.logged[name][:] = np.nan
      result = self.against(pack)
      self.assertFalse(result['valid'], name)
      self.assert_in(f"nothing to compare for {metric}: every logged value it needs is absent", result['problems'])
    # some values absent is counted, as before, and is not a refusal
    self.pack.logged['velocity'][::2] = np.nan
    partly = self.against()
    self.assertTrue(partly['valid'])
    self.assertEqual((partly['plan_velocity_x']['values_compared'], partly['plan_velocity_x']['values_missing']), (13 * 33, 12 * 33))

  def test_logged_fields_of_the_wrong_shape_are_refused_not_crashed_on(self):
    n = 30
    for name, value, said in (('velocity', np.zeros((n, 32), np.float32), "logged velocity is float32 (30, 32), not floats of shape (30, 33)"),
                              ('position', np.zeros(n * 33, np.float32), "logged position is float32 (990,), not floats of shape (30, 33)"),
                              ('acceleration', np.zeros((n, 33, 1), np.float32), 'logged acceleration is float32 (30, 33, 1)'),
                              ('desired_acceleration', np.zeros((n, 2), np.float32), "logged desired_acceleration is float32 (30, 2), not floats of shape"),
                              ('desired_acceleration', np.zeros(n, np.int64), 'logged desired_acceleration is int64 (30,)'),
                              ('velocity', np.zeros((n - 1, 33), np.float32), 'logged velocity is float32 (29, 33)')):
      kept = self.pack.logged[name]
      self.pack.logged[name] = value
      result = self.against()
      self.pack.logged[name] = kept
      self.assertFalse(result['valid'], name)
      self.assert_in(said, ' '.join(result['problems']))
    del self.pack.logged['velocity']
    missing = self.against()
    self.assertEqual((missing['valid'], missing['logged_fields_absent']), (False, ['velocity']))

  def test_action_times_that_are_not_times_on_the_plan_are_refused(self):
    for column in (10, 11):
      for value in (0.0, -0.5, np.nan, np.inf, 30.0, 10.0001):
        kept = self.pack.packed.copy()
        self.pack.packed[3, column] = value
        result = self.against()
        self.pack.packed = kept
        self.assertFalse(result['valid'], (column, value))
        # a value that is no number at all is refused as a packed input, before it is read as a time
        said = 'action times are not all on the plan (above 0, at most 10 s)' if np.isfinite(value) else 'packed inputs carry a NaN or an inf'
        self.assert_in(said, ' '.join(result['problems']))
    self.pack.packed[:, 11] = 10.0   # the plan's last instant is still on the plan
    self.assertNotIn('action times', ' '.join(self.against()['problems']))
    kept = self.pack.packed
    self.pack.packed = kept[:, :11]
    self.assert_in('packed inputs are float32 (30, 11), not float32 (30, 12)', ' '.join(self.against()['problems']))

  def test_a_plan_slice_too_short_to_hold_a_plan_is_refused(self):
    result = self.against(slices={'plan': (0, 400), 'hidden_state': (993, 1000)})
    self.assertEqual(result['problems'], ["the run: the layout's plan slice holds 400 values, a plan is 495"])   # said once

  def test_make_pack_refuses_an_action_time_off_the_plan_before_reading_anything(self):
    from tools.rivpilot.jetlink_bench import segment
    for name, lateral, longitudinal in (('lateral', 0.0, None), ('longitudinal', None, 30.0), ('longitudinal', None, float('nan')), ('lateral', -1.0, 0.5)):
      with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, f"a {name} action time of .* is not a time on the plan"):
        segment.make_pack(Path(directory) / 'nothing-here', Path(directory) / 'pack', lat_action_t=lateral, long_action_t=longitudinal)


class TestPrivateFromTheOutset(Case):
  def test_a_directory_is_never_open_to_others_even_for_a_moment(self):
    seen: list[tuple[str, int]] = []
    real = os.mkdir
    def spying(path, mode=0o777, **kwargs):
      real(path, mode, **kwargs)
      seen.append((Path(path).name, stat.S_IMODE(os.stat(path).st_mode)))
    with tempfile.TemporaryDirectory() as directory, mock.patch.object(os, 'mkdir', spying):
      old = os.umask(0)   # nothing but the mode asked for closes the directory
      try:
        made = private.make_dir(Path(directory) / 'a' / 'b' / 'c')
        self.assertEqual(seen, [('a', 0o700), ('b', 0o700), ('c', 0o700)])
        with private.create(Path(directory) / 'x' / 'y' / 'file.bin') as f:
          f.write(b'1')
        self.assertEqual([mode for _name, mode in seen], [0o700] * 5)
        self.assertEqual(stat.S_IMODE((Path(directory) / 'x' / 'y' / 'file.bin').stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
          private.make_dir(made)
        self.assertEqual(private.make_dir(made, exist_ok=True), made)
        with self.assertRaises(FileExistsError):
          private.make_dir(Path(directory) / 'x' / 'y' / 'file.bin', exist_ok=True)
      finally:
        os.umask(old)

  def test_no_directory_is_closed_after_the_fact(self):
    source = (PACKAGE / 'private.py').read_text()
    self.assertNotIn('chmod', source)

  def test_importing_the_entry_module_runs_nothing(self):
    done = subprocess.run([sys.executable, '-c', 'import tools.rivpilot.jetlink_bench.__main__ as m; print(callable(m.main))'],
                          capture_output=True, text=True, cwd=ROOT)
    self.assertEqual((done.returncode, done.stdout.strip(), done.stderr), (0, 'True', ''))
    ran = subprocess.run([sys.executable, '-m', 'tools.rivpilot.jetlink_bench', 'bench', '--backend', 'synthetic', '--rate', '0', '--n', '3', '--warmup', '0'],
                         capture_output=True, text=True, cwd=ROOT)
    self.assertEqual(ran.returncode, 0, ran.stderr)
    self.assert_in('throughput run, 3 of 3 frames', ran.stderr)


class TestServerDeclaration(Case):
  """What a server says of itself is read statement by statement. No server is needed to hold them to each other."""
  PINNED = {'version': '0.11.2', 'protocol': 3}
  REAL = 'a' * 64

  def problem(self, hello: Any, sha256: str, checkpoint: str, asked: str, stand_in: bool, nbytes: int = 5, asked_nbytes: int = 5) -> str | None:
    spec = types.SimpleNamespace(sha256=sha256, nbytes=nbytes, checkpoint=checkpoint)
    return backends.LinkBackend.declaration_problem(hello, spec, asked, asked_nbytes, stand_in, self.PINNED)

  def test_a_consistent_server_is_accepted_for_what_it_says_it_is(self):
    self.assertIsNone(self.problem({'backend': 'coreml', 'version': '0.11.2', 'protocol': 3}, self.REAL, 'ckpt', self.REAL, False))
    self.assertIsNone(self.problem({'backend': 'ort'}, self.REAL, 'ckpt', self.REAL, False))   # the pinned hello states no release; nothing to hold
    for hello in ({}, {'backend': None}, {'backend': ''}, {'backend': '  '}, {'backend': 7}, {'version': '0.11.2', 'protocol': 3}):
      self.assert_in('the hello names its backend as', self.problem(hello, self.REAL, 'ckpt', self.REAL, False) or '', hello)
    self.assertIsNone(self.problem({'backend': 'loopback', 'version': '0.11.2'}, SYNTHETIC_SHA256, 'synthetic', SYNTHETIC_SHA256, True,
                                   SYNTHETIC_NBYTES, SYNTHETIC_NBYTES))

  def test_each_statement_that_marks_the_stand_in_must_be_matched_by_the_others(self):
    cases = [({'backend': 'coreml'}, SYNTHETIC_SHA256, 'synthetic', SYNTHETIC_SHA256, True),
             ({'backend': 'loopback'}, SYNTHETIC_SHA256, 'ckpt', SYNTHETIC_SHA256, True),
             ({'backend': 'loopback'}, self.REAL, 'ckpt', self.REAL, False),
             ({'backend': 'coreml'}, self.REAL, 'synthetic', self.REAL, False),
             ({'backend': 'loopback'}, self.REAL, 'synthetic', self.REAL, False),
             ({'backend': 'ort'}, SYNTHETIC_SHA256, 'synthetic', SYNTHETIC_SHA256, True)]
    for case in cases:
      self.assert_in('the server contradicts itself', self.problem(*case) or '', case)
    self.assert_in('the spec model hash say it is not', self.problem(*cases[4]) or '')

  def test_the_caller_and_the_server_must_mean_the_same_thing(self):
    stand_in = ({'backend': 'loopback'}, SYNTHETIC_SHA256, 'synthetic', SYNTHETIC_SHA256)
    self.assert_in('was asked as if it were a real one', self.problem(*stand_in, False) or '')
    self.assert_in('does not say it is the stand-in', self.problem({'backend': 'coreml'}, self.REAL, 'ckpt', self.REAL, True) or '')

  def test_a_stated_release_or_protocol_is_held_to_the_pin(self):
    self.assert_in("says it is JetLink '9.9.9', the pin is 0.11.2",
                   self.problem({'backend': 'ort', 'version': '9.9.9'}, self.REAL, 'c', self.REAL, False) or '')
    self.assert_in("says it is JetLink None", self.problem({'backend': 'ort', 'version': None}, self.REAL, 'c', self.REAL, False) or '')
    self.assert_in("says it speaks link protocol 2, the pin is 3", self.problem({'backend': 'ort', 'protocol': 2}, self.REAL, 'c', self.REAL, False) or '')
    self.assert_in("says it speaks link protocol '3'", self.problem({'backend': 'ort', 'protocol': '3'}, self.REAL, 'c', self.REAL, False) or '')

  def test_the_spec_must_be_of_the_model_asked_for(self):
    self.assert_in("the server's spec names bbbb", self.problem({'backend': 'ort'}, 'b' * 64, 'c', self.REAL, False) or '')
    self.assert_in("asked for a model of 5 bytes, the server's spec says 6", self.problem({'backend': 'ort'}, self.REAL, 'c', self.REAL, False, nbytes=6) or '')
    for hello in (None, [], 'hello'):
      self.assertEqual(self.problem(hello, self.REAL, 'c', self.REAL, False), 'the hello reply is not an object')
    for backend in ('', '  ', 7, ['coreml']):
      self.assert_in('the hello names its backend as', self.problem({'backend': backend}, self.REAL, 'c', self.REAL, False) or '')

  def test_the_synthetic_hash_is_reserved_before_any_server_is_reached(self):
    with self.assertRaisesRegex(BackendError, "the synthetic model's hash is reserved for this tool's stand-in"):
      backends.LinkBackend('127.0.0.1', 1, SYNTHETIC_SHA256, 1, None)
    with self.assertRaisesRegex(BackendError, 'the stand-in serves only the synthetic model'):
      backends.LinkBackend('127.0.0.1', 1, self.REAL, 5, None, stand_in=True)
    not_identities: list[tuple[Any, Any]] = [('synthetic', 1), ('A' * 64, 1), (self.REAL, 0), (self.REAL, True), (None, 1)]
    for sha256, nbytes in not_identities:
      with self.assertRaisesRegex(BackendError, 'asked of a server by its sha256'):
        backends.LinkBackend('127.0.0.1', 1, sha256, nbytes, None)

  def test_the_command_line_reserves_the_synthetic_model(self):
    base = ['bench', '--backend', 'link', '--jetlink-dir', '/nonexistent', '--n', '30', '--rate', '0']
    with self.assertRaisesRegex(SystemExit, "reserved for this tool's stand-in: ask for it with --stand-in"):
      cli.main([*base, '--allow-unpinned', '--sha256', SYNTHETIC_SHA256, '--nbytes', '1'])
    with self.assertRaisesRegex(SystemExit, "reserved for this tool's stand-in"):
      cli.main([*base, '--model', 'synthetic'])
    with self.assertRaisesRegex(SystemExit, '--stand-in is for --backend link'):
      cli.main([*base, '--stand-in', '--nbytes', '1'])
    self.assert_in("'synthetic' is not a sha256", refused_by_parser('bench', '--backend', 'link', '--allow-unpinned', '--sha256', 'synthetic', '--nbytes', '1'))
    self.assert_in('is not a sha256', refused_by_parser('bench', '--backend', 'link', '--sha256', 'A' * 64))
    self.assertNotIn('synthetic', pins.load()['models'])


@unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to drive its real client over a socket')
class TestLoopbackReview(Case):
  """JetLink's own client, unchanged, against the synthetic stand-in over a real TCP socket."""

  def link(self, server):
    assert JETLINK_DIR is not None
    return backends.LinkBackend('127.0.0.1', server.port, SYNTHETIC_SHA256, SYNTHETIC_NBYTES, JETLINK_DIR, stand_in=True)

  def serve(self, **kwargs):
    from tools.rivpilot.jetlink_bench.loopback import LoopbackServer
    return LoopbackServer(JETLINK_DIR, **kwargs)

  def test_a_nan_sent_as_a_good_reply_is_caught_by_the_bench_not_the_client(self):
    """The pinned client checks a reply's frame and size, not its values: a server that answers OK with a NaN in it."""
    with self.serve(faults={12: 'nan'}) as server:
      link = self.link(server)
      try:
        frames, outputs = runner.run(link, runner.SyntheticSource(SYNTHETIC_LAYOUT, 30), timing.Thresholds(rate_hz=0.0), hold_s=5.0, keep_outputs=True)
      finally:
        link.close()
    assert outputs is not None
    self.assertEqual((len(frames), frames[12].status, frames[12].note), (30, timing.NOT_FINITE, 'the reply carries a NaN or an inf the backend did not flag'))
    self.assertTrue(np.isnan(outputs[12]).all() and np.isfinite(outputs[13]).all())
    self.assertFalse(runner.verdict(frames, 30, timing.Thresholds(rate_hz=0.0))['passed'])
    with self.serve(faults={15: 'nan'}) as server:
      link = self.link(server)
      try:
        with self.assertRaisesRegex(BackendError, 'state check, pass B, frame 1003: not_finite'):
          runner.state_check(link, runner.SyntheticSource(SYNTHETIC_LAYOUT, 30), n=12)
      finally:
        link.close()

  def test_the_previous_output_in_answer_to_a_reset_frame_fails_the_state_check_over_the_wire(self):
    with self.serve(faults={36: 'repeat'}) as server:
      link = self.link(server)
      try:
        result = runner.state_check(link, runner.SyntheticSource(SYNTHETIC_LAYOUT, 30), n=12)
      finally:
        link.close()
    self.assertEqual((result['passed'], result['reset_changes_the_next_output'], result['history_feeds_output']), (False, False, True))

  def test_a_faulty_frame_leaves_the_stand_in_where_it_was_reset_included(self):
    source = runner.SyntheticSource(SYNTHETIC_LAYOUT, 8)
    for fault in ('missing', 'not_finite', 'nan', 'repeat', 'stale', 'drop'):
      with self.serve(faults={3: fault}) as server:
        link = self.link(server)
        try:
          for index in range(3):
            link.infer(*source.get(index), reset=index == 0, hold_s=1.0)
          before = server.model.state.copy()
          self.assertTrue(before.any())
          try:
            link.infer(*source.get(3), reset=True, hold_s=0.2)
          except BackendError:
            self.assert_in(fault, ('stale', 'drop'))
          self.assertEqual(server.frames, 4, fault)
          np.testing.assert_array_equal(server.model.state, before, fault)
        finally:
          with contextlib.suppress(Exception):
            link.close()

  def test_the_server_is_asked_as_what_the_caller_says_it_is(self):
    with self.serve() as server:
      link = self.link(server)
      try:
        self.assertEqual((link.info['server_version'], link.info['server_protocol'], link.info['stand_in']), (pins.load()['jetlink']['version'], 3, True))
        self.assertEqual(link.info['handshake']['version_stated'], True)
      finally:
        link.close()

  def test_a_stand_in_of_another_release_or_protocol_is_refused(self):
    from tools.rivpilot.jetlink_bench.loopback import LoopbackServer

    class OtherRelease(LoopbackServer):
      def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.version = '9.9.9'

    assert JETLINK_DIR is not None
    with OtherRelease(JETLINK_DIR) as server, self.assertRaisesRegex(BackendError, "the server says it is JetLink '9.9.9', the pin is"):
      self.link(server)

  def test_a_server_whose_hello_and_spec_disagree_is_refused(self):
    from tools.rivpilot.jetlink_bench import loopback
    # the hello now claims a real backend; the spec is still the synthetic model's
    refusal = 'the stand-in was asked for, and the server does not say it is the stand-in'   # from the hello, before the spec is asked for
    with mock.patch.object(loopback, 'STAND_IN_BACKEND', 'coreml'), self.serve() as server, self.assertRaisesRegex(BackendError, refusal):
      self.link(server)

  def test_the_old_way_of_asking_the_stand_in_is_refused_and_the_new_one_marks_the_result(self):
    def main(*argv: str) -> int:
      with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return cli.main(list(argv))
    assert JETLINK_DIR is not None
    with tempfile.TemporaryDirectory() as directory, self.serve() as server:
      base = ('bench', '--backend', 'link', '--jetlink-dir', JETLINK_DIR, '--port', str(server.port), '--n', '30', '--rate', '0')
      with self.assertRaisesRegex(SystemExit, "reserved for this tool's stand-in"):
        main(*base, '--allow-unpinned', '--sha256', SYNTHETIC_SHA256, '--nbytes', '1', '--out', str(Path(directory) / 'old.json'))
      self.assertFalse((Path(directory) / 'old.json').exists())
      results = ('--out', str(Path(directory) / 'r.json'), '--save-outputs', str(Path(directory) / 'o.npz'))
      self.assertEqual(main(*base, '--stand-in', '--state-check', '12', *results), 0)
      report = strict_json((Path(directory) / 'r.json').read_text())
      loaded = compare.load_outputs(Path(directory) / 'o.npz')
    self.assertEqual((report['model']['name'], report['model']['files'], report['model']['verification'], report['backend']['stand_in']),
                     ('synthetic', {'synthetic': SYNTHETIC_SHA256}, compare.STAND_IN, True))
    self.assertEqual(compare.provenance(loaded), [])
    self.assertTrue(report['state_check']['reset_gives_the_fresh_answer'])
