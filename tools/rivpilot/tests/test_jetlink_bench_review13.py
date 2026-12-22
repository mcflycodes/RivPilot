"""Regressions from the nineteenth review of the offline JetLink bench. The checkpoint reserved for this tool's
stand-in is refused in either file of a split pair before a graph is loaded, and in a saved record that gives its
checkpoints as a list; and a server states its model's checkpoint, as its saved record must, before any frame is
sent, the state check's included, for a model with no pin as for a pinned one.

The "server" in these tests is an object in this process: nothing is listened on, connected to or sent. The model
files are a few bytes of plain description with no model in them."""
import importlib
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

from tools.rivpilot.jetlink_bench import backends, compare, pins
from tools.rivpilot.jetlink_bench.backends import STAND_IN_CHECKPOINT, BackendError, LinkBackend
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, Case
from tools.rivpilot.tests.test_jetlink_bench_review9 import WITH_ONNX
from tools.rivpilot.tests.test_jetlink_bench_review10 import small_pair
from tools.rivpilot.tests.test_jetlink_bench_review11 import PINNED, asked, spoken

HASH_ONLY = ('--allow-unpinned', '--sha256', 'c' * 64, '--nbytes', '1000')
SOME, RAN = {'engines': 1, 'frames': 0}, {'engines': 1, 'frames': 4}
SPLIT = {'backend': 'onnxruntime-cpu', 'layout': 'split'}


def renamed(path: Path, checkpoint: str | None) -> Path:
  """The file with its checkpoint set to `checkpoint`, or taken out."""
  onnx = importlib.import_module('onnx')
  model = onnx.load(str(path))
  kept = [(prop.key, prop.value) for prop in model.metadata_props if prop.key != 'model_checkpoint']
  del model.metadata_props[:]
  for key, value in kept + ([] if checkpoint is None else [('model_checkpoint', checkpoint)]):
    model.metadata_props.add(key=key, value=value)
  onnx.save(model, str(path))
  return path


class TestTheReservedCheckpointIsOneRule(Case):
  # a checkpoint as a file, a server or a record gives it, and whether it is the stand-in's reserved name
  CHECKPOINTS = (
    (STAND_IN_CHECKPOINT, True),
    ([STAND_IN_CHECKPOINT, 'small/policy'], True),
    (['small/vision', STAND_IN_CHECKPOINT], True),
    ([STAND_IN_CHECKPOINT, STAND_IN_CHECKPOINT], True),
    ((STAND_IN_CHECKPOINT, None), True),
    ([None, STAND_IN_CHECKPOINT], True),
    ('small/1', False),
    ('Synthetic', False),
    ('synthetic/1', False),
    (['small/vision', 'small/policy'], False),
    ([None, None], False),
    ([], False),
    (None, False),
    (7, False),
    ({'checkpoint': STAND_IN_CHECKPOINT}, False),   # no form a checkpoint is written in: refused elsewhere, where a form is required
  )

  def test_by_form(self):
    for checkpoint, reserved in self.CHECKPOINTS:
      self.assertIs(backends.reserved_checkpoint(checkpoint), reserved, checkpoint)

  def test_a_saved_split_record_is_held_to_it_in_its_list(self):
    helper = base.TestCompare()
    helper.setUp()
    for checkpoint, reserved in self.CHECKPOINTS:
      if not isinstance(checkpoint, list | tuple):
        continue

      def run(checkpoint: Any = checkpoint) -> dict:
        return helper.run_data(helper.outputs.copy(), model={'vision': 'a' * 64, 'policy': 'b' * 64}, backend={**SPLIT, 'checkpoint': list(checkpoint)})
      problems, result = compare.provenance(run()), compare.parity(run(), run())
      if reserved:
        self.assert_in('the synthetic stand-in is claimed in part', ' '.join(problems), checkpoint)
        self.assertEqual((result['passed'], result['outcome'], result['frames_compared']), (False, 'refused', 0), checkpoint)
        # and on one side alone
        self.assertFalse(compare.parity(run(['small/vision', 'small/policy']), run())['passed'], checkpoint)
      else:
        self.assertEqual(problems, [], checkpoint)
        self.assertTrue(result['passed'], (checkpoint, result['problems']))

  def test_a_saved_record_of_the_pinned_split_pair_is_read_as_before(self):
    helper = base.TestCompare()
    helper.setUp()
    declared = backends.pinned_layout('gwm-v9')
    assert declared is not None
    files = {part: f['sha256'] for part, f in pins.load()['models']['gwm-v9']['files'].items()}
    outputs = helper.outputs[:, :1].repeat(declared[2], axis=1).copy()
    outputs[:, slice(*declared[1])] = 0

    def run(checkpoint: Any) -> dict:
      return helper.run_data(outputs.copy(), name='gwm-v9', model=dict(files), backend={**SPLIT, 'checkpoint': checkpoint}, slices=dict(declared[0]),
                             hidden_range=declared[1], output_nelem=declared[2])
    for checkpoint in (['a/vision', 'a/policy'], [None, None]):
      result = compare.parity(run(checkpoint), run(checkpoint))
      self.assertTrue(result['passed'], (checkpoint, result['problems']))
    for checkpoint in ([STAND_IN_CHECKPOINT, 'a/policy'], ['a/vision', STAND_IN_CHECKPOINT]):
      self.assertFalse(compare.parity(run(checkpoint), run(checkpoint))['passed'], checkpoint)


@WITH_ONNX
class TestASplitPairsFilesAreHeldBeforeAGraphIsLoaded(Case):
  """A split pair's checkpoints went into its record as a list, and the reserved name was looked for as a text: a
  pair with the stand-in's name in either file was loaded, run and recorded."""
  # the checkpoint in the vision file and in the policy file, and the file the pair is refused for
  PAIRS = (
    ('small/vision', 'small/policy', None),
    (None, None, None),                              # a pair's files need state none, as the pinned pair's record shows
    ('Synthetic', 'synthetic/1', None),
    (STAND_IN_CHECKPOINT, 'small/policy', 'vision'),
    ('small/vision', STAND_IN_CHECKPOINT, 'policy'),
    (STAND_IN_CHECKPOINT, STAND_IN_CHECKPOINT, 'vision'),
    (STAND_IN_CHECKPOINT, None, 'vision'),
    (None, STAND_IN_CHECKPOINT, 'policy'),
  )

  def test_each_pair_is_loaded_or_refused_unloaded(self):
    real = backends._session
    for in_vision, in_policy, refused_for in self.PAIRS:
      with tempfile.TemporaryDirectory() as directory:
        vision, policy = small_pair(Path(directory))
        renamed(vision, in_vision)
        renamed(policy, in_policy)
        loaded: list[str] = []

        def session(path: Any, threads: int, loaded: list[str] = loaded) -> Any:
          loaded.append(Path(path).name)
          return real(path, threads)
        with mock.patch.object(backends, '_session', session):
          if refused_for is None:
            backend = backends.SplitReferenceBackend(vision, policy, JETLINK_DIR, name='mine')
            self.assertEqual((loaded, backend.info['checkpoint']), (['vision.onnx', 'policy.onnx'], [in_vision, in_policy]))
            self.assertFalse(backends.reserved_checkpoint(backend.info['checkpoint']))
            continue
          with self.assertRaises(BackendError) as refused:
            backends.SplitReferenceBackend(vision, policy, JETLINK_DIR, name='mine')
        self.assertEqual(loaded, [], (in_vision, in_policy))
        self.assert_in(f"vision.onnx and policy.onnx are not a split model that can be run: the {refused_for} file's checkpoint is 'synthetic'",
                       str(refused.exception))


@PINNED
class TestAServerStatesItsModelsCheckpointBeforeAnyFrame(Case):
  """A saved record of a server gives the model's checkpoint as a text or is refused as incomplete. A server that
  stated none for a model with no pin was sent every frame, the state check's too, to make a record that was then
  refused."""
  # what the server's spec gives as its checkpoint, and whether its record could be read
  STATED = (
    ('small/1', True),
    ('', True),                # a text, as the saved record requires; parity then refuses to compare it unpinned
    (None, False),
    (7, False),
    (['a', 'b'], False),
    (True, False),
  )

  def record(self, checkpoint: Any) -> dict:
    """The record a link run makes of a server that stated `checkpoint`, as the live handshake leaves it."""
    pinned = pins.load()['jetlink']
    return {'backend': 'coreml', 'sha256': 'c' * 64, 'requested_sha256': 'c' * 64, 'nbytes': 1000, 'checkpoint': checkpoint, 'stand_in': False,
            'server_verified': False, 'client_version': pinned['version'], 'protocol': pinned['protocol'], 'transport': 'tcp',
            'handshake': {'pinned_version': pinned['version'], 'pinned_protocol': pinned['protocol'], 'version_stated': False, 'protocol_stated': False}}

  def test_live_and_saved_agree_on_each(self):
    for checkpoint, readable in self.STATED:
      saved = compare._server_problems(self.record(checkpoint), pins.load()['jetlink'])
      self.assertEqual(saved == [], readable, (checkpoint, saved))
      for extra in ((), ('--state-check', '4')):
        code, said, seen = asked(spoken(checkpoint=checkpoint), *HASH_ONLY, *extra)
        if readable:
          self.assertEqual(seen['engines'], 1, (checkpoint, said))
          self.assertGreater(seen['frames'], 0, (checkpoint, said))
          self.assertNotIn('cannot start', said)
        else:
          self.assertEqual((code, seen), (2, SOME), (checkpoint, extra, said))
          self.assert_in("cannot start: the server's spec states no checkpoint for the model", said)

  def test_the_handshake_check_itself(self):
    pinned = pins.load()['jetlink']
    for checkpoint, readable in self.STATED:
      spec = spoken(checkpoint=checkpoint)
      # a hello that states neither its release nor its protocol is still read: those stay optional
      problem = LinkBackend.declaration_problem({'backend': 'coreml'}, spec, 'c' * 64, 1000, False, pinned)
      self.assertEqual(problem is None, readable, (checkpoint, problem))
      stated = LinkBackend.declaration_problem({'backend': 'coreml', 'version': pinned['version'], 'protocol': pinned['protocol']}, spec, 'c' * 64, 1000,
          False, pinned)
      self.assertEqual(stated is None, readable, (checkpoint, stated))

  def test_the_stand_in_states_its_own(self):
    spec = spoken(checkpoint=STAND_IN_CHECKPOINT, sha256=backends.SYNTHETIC_SHA256, nbytes=backends.SYNTHETIC_NBYTES)
    self.assertIsNone(LinkBackend.declaration_problem({'backend': backends.STAND_IN_BACKEND}, spec, backends.SYNTHETIC_SHA256, backends.SYNTHETIC_NBYTES, True,
                                                      pins.load()['jetlink']))
    code, said, seen = asked(spoken(checkpoint=STAND_IN_CHECKPOINT), *HASH_ONLY)
    self.assertEqual((code, seen), (2, SOME), said)
    self.assert_in('the server contradicts itself', said)


if __name__ == '__main__':
  import unittest
  unittest.main()
