"""Regressions from the eighteenth review of the offline JetLink bench. What identifies a model is held at the first
point it is known: a model file that carries the checkpoint reserved for this tool's stand-in is refused when it is
read, before any server is reached; and a server asked for a pinned model by hash alone states every fact the pin
has, or no frame is sent, the state check's included.

The "server" in these tests is an object in this process: nothing is listened on, connected to or sent. The model
files are a few bytes of plain description with no model in them."""
import dataclasses
import tempfile
from pathlib import Path
from typing import Any

from tools.rivpilot.jetlink_bench import backends, pins
from tools.rivpilot.jetlink_bench.backends import STAND_IN_CHECKPOINT, BackendError
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, Case
from tools.rivpilot.tests.test_jetlink_bench_review9 import WITH_ONNX, small_model, written
from tools.rivpilot.tests.test_jetlink_bench_review11 import PINNED, asked, pinned_spec, spoken

SLICES = {'state': slice(0, 24), 'hidden_state': slice(48, 64)}
NONE, SOME = {'engines': 0, 'frames': 0}, {'engines': 1, 'frames': 0}
RAN = {'engines': 1, 'frames': 4}   # the object answers no frame: a run that got this far is rejected for that alone


class Silent:
  """A server's spec that does not say whether its graph keeps its own history."""

  def __init__(self, spec: Any):
    self._spec = spec

  def __getattr__(self, name: str) -> Any:
    if name == 'stateful':
      raise AttributeError(name)
    return getattr(self._spec, name)


@WITH_ONNX
class TestAModelFilesCheckpointIsHeldWhenItIsRead(Case):
  """A file whose checkpoint was the stand-in's reserved name was read as a model, a server was reached and asked
  for an engine (which sends the file to a server that lacks it), and only the server's answer refused it."""
  # what the file says its checkpoint is, and whether it is a model that can be run or asked for
  FILES = (
    ('small/1', True),
    (None, True),                    # a file with no checkpoint is read, and run on the CPU; over a link it could not be reported
    ('Synthetic', True),             # another name
    (STAND_IN_CHECKPOINT, False),
  )

  def model(self, directory: str, checkpoint: str | None) -> Path:
    props = {'output_slices': written(SLICES)} | ({} if checkpoint is None else {'model_checkpoint': checkpoint})
    return small_model(Path(directory) / 'model.onnx', props=props)

  def test_the_file_is_read_or_refused_by_its_checkpoint(self):
    for checkpoint, good in self.FILES:
      with tempfile.TemporaryDirectory() as directory:
        path = self.model(directory, checkpoint)
        if good:
          self.assertEqual(backends.local_spec(path, JETLINK_DIR, *pins.sha256_file(path)).checkpoint, checkpoint)
          continue
        with self.assertRaises(BackendError) as refused:
          backends.local_spec(path, JETLINK_DIR, *pins.sha256_file(path))
        self.assert_in("model.onnx is not a model that can be run or asked for: its checkpoint is 'synthetic', the name reserved", str(refused.exception))

  def test_on_the_link_no_server_is_reached_for_the_reserved_name(self):
    for checkpoint, good in self.FILES:
      for extra in ((), ('--state-check', '4')):
        with tempfile.TemporaryDirectory() as directory:
          path = self.model(directory, checkpoint)
          # the object agrees with whatever the file says, so nothing but the file's own word can refuse it
          code, said, seen = asked(spoken(checkpoint=checkpoint, sha256=pins.sha256_file(path)[0], nbytes=pins.sha256_file(path)[1]),
                                   '--allow-unpinned', '--onnx', str(path), *extra)
        if checkpoint is None:
          self.assertEqual((code, seen), (2, NONE), (checkpoint, extra, said))
          self.assert_in('cannot start: model.onnx states no checkpoint', said)
        elif good:
          self.assertEqual(seen['engines'], 1, (checkpoint, said))
          self.assertNotIn('cannot start', said)
        else:
          self.assertEqual((code, seen), (2, NONE), (checkpoint, extra, said))
          self.assert_in("cannot start: model.onnx is not a model that can be run or asked for: its checkpoint is 'synthetic'", said)

  def test_the_cpu_reference_refuses_it_before_it_is_loaded(self):
    with tempfile.TemporaryDirectory() as directory:
      path = self.model(directory, STAND_IN_CHECKPOINT)
      with self.assertRaises(BackendError) as refused:
        backends.ReferenceBackend(path, JETLINK_DIR, name='mine')
      self.assert_in('the name reserved', str(refused.exception))


@PINNED
class TestAServerStatesEveryFactOfAPinnedModel(Case):
  """A server asked for a pinned model by hash alone that stated no checkpoint, or did not say what kind of graph it
  ran, was held to nothing on that fact: frames were sent and the state check run, and the record refused afterwards."""

  def cases(self, key: str) -> tuple[tuple[str, Any, dict, str | None], ...]:
    """What a server says of the pinned model `key`, how far the run gets, and what it is refused with."""
    good, entry = pinned_spec(key), pins.model(key)
    other = next(e['checkpoint'] for k, e in pins.load()['models'].items() if k != key and e.get('checkpoint') not in (None, entry['checkpoint']))
    width = entry['output_nelem']
    return (
      ('every pinned fact', good, RAN, None),
      ('no checkpoint', dataclasses.replace(good, checkpoint=None), SOME,
          "the server's spec states no checkpoint for the model"),
      ('an empty checkpoint', dataclasses.replace(good, checkpoint=''), SOME, "what ran has checkpoint '': it is not that model"),
      ("another pinned model's checkpoint", dataclasses.replace(good, checkpoint=other), SOME, f"what ran has checkpoint {other!r}: it is not that model"),
      ('the reserved checkpoint', dataclasses.replace(good, checkpoint=STAND_IN_CHECKPOINT), SOME, 'the server contradicts itself'),
      ('no word on its kind of graph', Silent(good), SOME, f"{key} is pinned with layout {entry['layout']!r}, and the record of what ran gives none"),
      ('an output of another width', dataclasses.replace(good, output_shapes={'outputs': (1, width + 2)}), SOME, f"{key} is pinned with output_nelem {width}"),
      ('another size', dataclasses.replace(good, nbytes=good.nbytes + 1), SOME, f"asked for a model of {good.nbytes} bytes"),
      ('another hash', dataclasses.replace(good, sha256='d' * 64), SOME, 'asked for model'),
    )

  def test_each_statement_is_held_before_any_frame(self):
    for key in ('cheddar', 'springbok'):
      for what, spec, seen_wanted, refusal in self.cases(key):
        for extra in ((), ('--state-check', '4')):
          code, said, seen = asked(spec, '--model', key, *extra)
          if refusal is None:
            self.assertEqual(seen['engines'], 1, (key, what, said))
            self.assertGreater(seen['frames'], 0, (key, what, said))
            self.assertNotIn('cannot start', said)
          else:
            self.assertEqual((code, seen), (2, seen_wanted), (key, what, extra, said))
            self.assert_in('cannot start', said)
            self.assert_in(refusal, said, (key, what))

  def test_the_check_itself_by_fact(self):
    entry = pins.model('cheddar')
    facts: dict[str, Any] = {'checkpoint': entry['checkpoint'], 'output_nelem': entry['output_nelem'], 'kind': entry['layout'],
        'nbytes': entry['files']['onnx']['nbytes']}
    held: Any = backends._held_to_pin   # called with facts by name, of whatever type a server might give
    held('cheddar', **facts)
    for fact, pinned_as in (('checkpoint', 'checkpoint'), ('output_nelem', 'output_nelem'), ('kind', 'layout'), ('nbytes', 'nbytes')):
      for value, said in ((None, 'gives none'), (True, 'it is not that model'), ('other' if fact in ('checkpoint', 'kind') else 7, 'it is not that model')):
        with self.assertRaises(BackendError) as refused:
          held('cheddar', **{**facts, fact: value})
        self.assert_in(f"cheddar is pinned with {pinned_as} ", str(refused.exception))
        self.assert_in(said, str(refused.exception), (fact, value))
    # a split pair's pin states its kind alone, and a name with no pin is held to nothing
    backends._held_to_pin('gwm-v9', None, None, 'split')
    with self.assertRaises(BackendError):
      backends._held_to_pin('gwm-v9', None, None, None)
    backends._held_to_pin('a model with no pin', None, None, None)
    backends._held_to_pin(None, None, None, None)

  def test_a_model_with_no_pin_asked_for_by_hash_is_held_to_no_pin(self):
    code, said, seen = asked(spoken(checkpoint='small/1'), '--allow-unpinned', '--sha256', 'c' * 64, '--nbytes', '1000')
    self.assertEqual(seen, RAN, said)
    code, said, seen = asked(spoken(checkpoint=STAND_IN_CHECKPOINT), '--allow-unpinned', '--sha256', 'c' * 64, '--nbytes', '1000')
    self.assertEqual((code, seen), (2, SOME), said)
    self.assert_in('the server contradicts itself', said)


if __name__ == '__main__':
  import unittest
  unittest.main()
