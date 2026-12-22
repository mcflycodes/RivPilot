"""Regressions from the sixteenth review of the offline JetLink bench. A model file's output slices are read as data
by one bounded reader and never unpickled, on the link and on both CPU paths; a pinned model's layout is the one its
pin declares; a layout is held to what its names mean before it is used; a server's account of a model is held to
the file read here before a frame is sent; a split pair's driving output is asked for by name; and a result whose
partial name is taken is refused before anything is asked.

Every fixture here is plain data: maps of names to slices, and a few other harmless values that the reader has to
refuse. None names anything to call, and nothing in these tests is read back by pickle."""
import dataclasses
import importlib
import os
import pickle
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, compare, pins, private
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, BackendError, Layout
from tools.rivpilot.tests import test_jetlink_bench_review5 as review5
from tools.rivpilot.tests import test_jetlink_bench_review9 as review9
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, Case
from tools.rivpilot.tests.test_jetlink_bench_review6 import contacts
from tools.rivpilot.tests.test_jetlink_bench_review9 import small_model, written

PINNED = unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
WITH_ONNX = review9.WITH_ONNX
ASKS = review5.TestNothingIsAskedOfAServerForARequestThatCannotRun()
NO_PLACES = review9.NO_PLACES
PACKAGE = Path(backends.__file__).resolve().parent
# what a comma's model writes, in the forms the pinned ones use: closed spans, an open end, a bound from the end
PLAIN = {'lane_lines': slice(0, 528), 'plan': slice(917, 1907), 'lead_prob': slice(2051, 2054), 'action': slice(2062, 2066),
         'hidden_state': slice(2066, 2578), 'pad': slice(-2, None), 'whole': slice(0, None), 'far': slice(70000, 70001), 'back': slice(-70000, -3)}


class TestSlicesAreReadAsDataAndNeverUnpickled(Case):
  """The slices were read by pickle, or by an unpickler told which names it might look up. Now the bytes are walked
  here: text, whole numbers, None and slices made of them, and nothing else."""

  def test_what_a_model_writes_is_read_in_every_protocol_it_could_be_written_in(self):
    for protocol in (2, 3, 4, 5):
      for slices in (PLAIN, {'only': slice(0, 1)}, {}, {f"n{i}": slice(i, i + 1) for i in range(backends.MAX_SLICES)}, {'é' * 32: slice(None, None)}):
        self.assertEqual(backends.read_slices(written(slices, protocol)), slices, protocol)
    read = backends.read_slices(written(PLAIN))
    self.assertTrue(all(type(key) is str and type(value) is slice for key, value in read.items()))

  def test_any_other_form_is_refused(self):
    # harmless values every one, and none of them a map of names to slices of whole numbers
    others = ([slice(0, 1)], (slice(0, 1),), slice(0, 1), 'plan', 7, None, {'plan': (0, 1)}, {'plan': [0, 1]}, {'plan': 3}, {'plan': None}, {'plan': 'x'},
              {'plan': slice(0.0, 1)}, {'plan': slice(0, 1.5)}, {'plan': slice(True, 2)}, {'plan': slice(0, 1, 1.0)}, {'plan': slice('a', 'b')},
              {'plan': slice(0, 2 ** 40)}, {'plan': slice(-2 ** 40, 1)}, {'plan': {'inner': slice(0, 1)}}, {7: slice(0, 1)}, {b'plan': slice(0, 1)},
              {('a', 'b'): slice(0, 1)}, {'plan': range(3)}, {'plan': frozenset()}, {'plan': b'bytes'}, {'plan': slice(slice(0, 1), 2)},
              {'': slice(0, 1)}, {'n' * (backends.MAX_SLICE_NAME + 1): slice(0, 1)}, {f"n{i}": slice(i, i + 1) for i in range(backends.MAX_SLICES + 1)})
    for other in others:
      for protocol in (2, 3, 4, 5):
        with self.assertRaisesRegex(ValueError, 'not written as a plain map of names to slices', msg=(str(other)[:60], protocol)):
          backends.read_slices(written(other, protocol))
    for protocol in (0, 1):   # the older protocols are text, and are not read
      with self.assertRaisesRegex(ValueError, 'not written as a plain map'):
        backends.read_slices(written(PLAIN, protocol))
    for nothing in (None, 7, b'bytes', ['a']):
      with self.assertRaisesRegex(ValueError, 'it carries no output slices'):
        backends.read_slices(nothing)

  def test_what_is_cut_short_altered_or_too_long_is_refused_or_is_still_only_slices(self):
    whole = pickle.dumps(PLAIN, protocol=5)
    encode = lambda data: backends.base64.b64encode(data).decode()   # noqa: E731
    self.assertEqual(backends.read_slices(encode(whole)), PLAIN)
    for cut in range(len(whole)):
      with self.assertRaises(ValueError, msg=cut):
        backends.read_slices(encode(whole[:cut]))
    for extra in (b'.', b'\x00', b'N.', whole):
      with self.assertRaises(ValueError, msg=extra[:4]):
        backends.read_slices(encode(whole + extra))
    # one byte changed, anywhere, to anything: a refusal, or a map of text names to slices of whole numbers. Never anything else
    rng, refused = np.random.default_rng(7), 0
    for protocol in (2, 5):
      source = pickle.dumps(PLAIN, protocol=protocol)
      for at in range(len(source)):
        for value in {0, 255, source[at] ^ 1, int(rng.integers(0, 256)), int(rng.integers(0, 256))} - {source[at]}:
          changed = source[:at] + bytes([value]) + source[at + 1:]
          try:
            read = backends.read_slices(encode(changed))
          except ValueError:
            refused += 1
            continue
          self.assertIs(type(read), dict)
          for key, given in read.items():
            self.assertTrue(type(key) is str and type(given) is slice, (at, value))
            self.assertTrue(all(bound is None or type(bound) is int for bound in (given.start, given.stop, given.step)), (at, value))
    self.assertGreater(refused, 1000)
    for raw in ('not base64 at all!', 'AAAA' * backends.MAX_SLICES_BYTES, encode(b'\x80\x05' + b'N' * backends.MAX_SLICES_BYTES + b'.')):
      with self.assertRaisesRegex(ValueError, 'not written as a plain map'):
        backends.read_slices(raw)

  def test_no_file_of_the_package_unpickles_or_asks_upstream_to(self):
    self.assertNotIn('pickle', vars(backends))
    for path in sorted(PACKAGE.glob('*.py')):
      text = path.read_text()
      for unsafe in ('import pickle', 'pickle.load', 'Unpickler', 'spec_from_onnx(', '_meta.output_slices', 'allow_pickle=True'):
        self.assertNotIn(unsafe, text, path.name)


def unread(*args, **kwargs):
  raise AssertionError('a model file\'s metadata was handed to a general unpickler')


def small_pair(d: Path, feat: int = 8, hidden: tuple[int, int] = (4, 12), driving: str = 'outputs', policy_slices: dict | None = None) -> tuple[Path, Path]:
  """A vision and a policy file with a split pair's inputs, outputs and metadata. Each has two outputs, and the driving
  one is not the first: `other` is all zeros and three or two wide, `outputs` all ones."""
  onnx = importlib.import_module('onnx')
  helper, proto = onnx.helper, onnx.TensorProto

  def graph(path: Path, inputs: dict, width: int, other: int, slices: dict) -> Path:
    made = {'other': (other, 0.0), driving: (width, 1.0)}
    nodes = [helper.make_node('ConstantOfShape', [f"shape_{name}"], [name], value=helper.make_tensor('v', proto.FLOAT, [1], [value]))
             for name, (_n, value) in made.items()]
    model = helper.make_model(helper.make_graph(
      nodes, 'small',
      [helper.make_tensor_value_info(name, proto.UINT8 if name.endswith('img') else proto.FLOAT, shape) for name, shape in inputs.items()],
      [helper.make_tensor_value_info(name, proto.FLOAT, (1, n)) for name, (n, _v) in made.items()],
      initializer=[onnx.numpy_helper.from_array(np.array([1, n], np.int64), f"shape_{name}") for name, (n, _v) in made.items()]),
      opset_imports=[helper.make_opsetid('', 17)])
    model.ir_version = 8
    for key, value in {'output_slices': written(slices), 'model_checkpoint': f"small/{path.stem}"}.items():
      model.metadata_props.add(key=key, value=value)
    onnx.save(model, str(path))
    return path
  vision = graph(d / 'vision.onnx', {'img': (1, 12, 8, 16), 'big_img': (1, 12, 8, 16)}, 20, 3,
                 {'meta': slice(0, 4), 'hidden_state': slice(*hidden), 'pad': slice(0, None)})
  policy = graph(d / 'policy.onnx', {'desire_pulse': (1, 3, 8), 'traffic_convention': (1, 2), 'features_buffer': (1, 3, feat)}, 10, 2,
                 {'desire_state': slice(0, 8), 'pad': slice(8, None)} if policy_slices is None else policy_slices)
  return vision, policy


@WITH_ONNX
class TestBothCpuPathsReadAFilesSlicesWithTheOneReader(Case):
  """The single-graph reference read a file through upstream's spec_from_onnx, and the split pair through its
  metadata's output_slices: both unpickle. Neither is reached now, nor is pickle."""

  def setUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.d = Path(self.directory.name).resolve()
    assert JETLINK_DIR is not None
    spec, meta = backends.import_jetlink(JETLINK_DIR, 'jetlink.spec'), backends.import_jetlink(JETLINK_DIR, 'jetlink.onnx_meta')
    for target, name in ((spec, 'spec_from_onnx'), (pickle, 'loads'), (pickle, 'load'), (pickle, 'Unpickler')):
      patch = mock.patch.object(target, name, unread)
      patch.start()
      self.addCleanup(patch.stop)
    patch = mock.patch.object(meta.OnnxMeta, 'output_slices', property(unread))
    patch.start()
    self.addCleanup(patch.stop)
    self.frame = (np.zeros(SYNTHETIC_LAYOUT.warped_shape, np.uint8), np.zeros(12, np.float32))

  def test_the_single_graph_reference(self):
    backend = backends.ReferenceBackend(small_model(self.d / 'one.onnx'), JETLINK_DIR, threads=1)
    self.assertEqual((backend.layout.output_slices, backend.layout.hidden_range, backend.layout.output_nelem),
                     ({'state': (0, 24), 'hidden_state': (48, 64)}, (48, 64), 64))
    reply = backend.infer(500, *self.frame, reset=True, hold_s=1.0)
    self.assertEqual((reply.fault, np.asarray(reply.output).shape), (None, (64,)))

  def test_the_split_pair_and_its_driving_outputs_by_name(self):
    vision, policy = small_pair(self.d)
    backend = backends.SplitReferenceBackend(vision, policy, JETLINK_DIR, threads=1)
    self.assertEqual([o.name for o in backend.vision.get_outputs()], ['other', 'outputs'])   # the driving output is not the first
    self.assertEqual((backend.layout.output_nelem, backend.layout.hidden_range, backend.layout.output_slices),
                     (30, (4, 12), {'meta': (0, 4), 'hidden_state': (4, 12), 'desire_state': (20, 28)}))
    reply = backend.infer(500, *self.frame, reset=True, hold_s=1.0)
    self.assertEqual(reply.fault, None)
    expected = np.ones(30, np.float32)
    expected[4:12] = 0   # the hidden state is returned as zeros, as every backend returns it
    np.testing.assert_array_equal(reply.output, expected)   # every value is the driving outputs' (ones), none the other outputs' (zeros)

  def test_a_pair_that_cannot_be_laid_out_is_refused_before_it_is_loaded(self):
    made = (('hidden-width', lambda d: small_pair(d, feat=9), "vision's hidden state is 8 values and the policy takes 9 a step"),
            ('hidden-past-the-output', lambda d: small_pair(d, hidden=(14, 22)), 'not a span inside the 20 values'),
            ('a-plan-too-narrow', lambda d: small_pair(d, policy_slices={'plan': slice(0, 8)}), 'a plan is 495'),
            ('no-output-of-that-name', lambda d: small_pair(d, driving='driving'), 'are not a split model that can be run: KeyError'))
    for what, make, said in made:
      d = self.d / what
      d.mkdir()
      vision, policy = make(d)
      with mock.patch.object(backends, '_session', side_effect=AssertionError('loaded')):
        with self.assertRaisesRegex(BackendError, said, msg=what):
          backends.SplitReferenceBackend(vision, policy, JETLINK_DIR, threads=1)

  def test_a_single_graph_whose_layout_cannot_be_read_as_what_it_names_is_refused_before_it_is_loaded(self):
    # (the slices, what is said): widths that are no plan or action, a slice this tool reads laid over another or over the hidden range
    cases = (({'plan': slice(0, 24), 'hidden_state': slice(48, 64)}, 'the layout\'s plan slice holds 24 values, a plan is 495'),
             ({'action': slice(0, 3), 'hidden_state': slice(48, 64)}, 'the layout\'s action slice holds 3 values'),
             ({'action': slice(0, 4), 'lead_prob': slice(2, 5), 'hidden_state': slice(48, 64)}, 'overlap: the same values would be read as two things'),
             ({'action': slice(46, 50), 'hidden_state': slice(48, 64)}, 'lies over the hidden range (48, 64)'),
             ({'state': slice(0, 24), 'hidden_state': slice(48, 65)}, 'not a span inside the 64 values'),
             ({'state': slice(0, 24, 2), 'hidden_state': slice(48, 64)}, 'not a span inside the 64 values'),
             ({'state': slice(-8, None), 'hidden_state': slice(0, 16)}, 'not a span inside the 64 values'),
             ({}, 'names no output slices'))
    for number, (slices, said) in enumerate(cases):
      file = small_model(self.d / f"m{number}.onnx", slices=slices)
      with mock.patch.object(backends, '_session', side_effect=AssertionError('loaded')):
        with self.assertRaisesRegex(BackendError, 'is not a model that can be run or asked for', msg=said) as raised:
          backends.ReferenceBackend(file, JETLINK_DIR, threads=1)
      self.assert_in(said, str(raised.exception))
      with self.assertRaises(BackendError):
        backends.local_spec(file, JETLINK_DIR, 'c' * 64, 1000)
    # the layouts this tool does read: an action of two or four, slices that touch and do not overlap
    for number, slices in enumerate(({'action': slice(0, 4), 'lead_prob': slice(4, 7), 'hidden_state': slice(48, 64)}, {'action': slice(46, 48),
        'hidden_state': slice(48, 64)})):
      backends.local_spec(small_model(self.d / f"ok{number}.onnx", slices=slices), JETLINK_DIR, 'c' * 64, 1000)


class TestAPinnedModelsLayoutIsTheOneItsPinDeclares(Case):
  """A pinned model's slices were whatever its file's metadata unpickled to. Each pin now declares them, and what a
  file or a server gives under that name must come to exactly the declaration."""

  def test_every_pin_declares_slices_that_can_be_read_as_what_they_name(self):
    for key, entry in pins.load()['models'].items():
      declared = entry['output_slices']
      if entry['layout'] == 'split':
        self.assertEqual(sorted(declared), ['policy', 'vision'])
        self.assertEqual((backends.pinned_spans(key, 'vision'), backends.pinned_spans(key, 'policy')),
                         ({k: tuple(v) for k, v in declared['vision'].items()}, {k: tuple(v) for k, v in declared['policy'].items()}))
        continue
      spans = backends.pinned_spans(key)
      assert spans is not None
      self.assertEqual(spans, {k: tuple(v) for k, v in declared.items()})
      backends.layout_held(Layout(name=key, warped_shape=(2, 6, 128, 256), packed_nelem=12, output_nelem=entry['output_nelem'],
                                  hidden_range=spans['hidden_state'], output_slices=spans))
      self.assertEqual((spans['plan'][1] - spans['plan'][0], spans['action'][1] - spans['action'][0], max(stop for _start, stop in spans.values())),
                       (990, 4, entry['output_nelem']))
    self.assertIsNone(backends.pinned_spans('unpinned'))
    self.assertIsNone(backends.pinned_spans(None))

  def test_what_is_given_under_a_pinned_name_must_come_to_the_declaration(self):
    entry = pins.load()['models']['lebowski']
    nelem, declared = entry['output_nelem'], backends.pinned_spans('lebowski')
    assert declared is not None
    exact = {key: slice(*span) for key, span in declared.items()}
    as_written = {**exact, 'pad': slice(-2, None)}   # a bound from the end, as that model's file writes it: the declaration says where it is
    for given in (exact, as_written, {**exact, 'pad': slice(nelem - 2, None)}):
      self.assertEqual(backends.held_spans(given, nelem, 'lebowski'), declared)
      self.assertEqual(backends.file_spans(written(given), nelem, 'lebowski'), declared)
    others = ({**exact, 'plan': slice(917, 1906)}, {**exact, 'pad': slice(-3, None)}, {k: v for k, v in exact.items() if k != 'pad'}, {**exact,
        'more': slice(0, 1)},
              {**exact, 'plan': slice(917, 1907, 2)}, {**exact, 'plan': (917, 1907)}, {**exact, 'plan': slice(917.0, 1907)}, {}, None, list(exact))
    for given in others:
      with self.assertRaisesRegex(BackendError, 'lebowski is pinned with its output slices declared, and the ones given are not those', msg=str(given)[:80]):
        backends.held_spans(given, nelem, 'lebowski')
    # with no declaration there is only what is given, and a bound from the end is not taken on trust, as before
    with self.assertRaisesRegex(BackendError, "'pad' is slice\\(-2, None, None\\): not a span inside"):
      backends.held_spans(as_written, nelem, 'unpinned')
    self.assertEqual(backends.held_spans(exact, nelem, 'unpinned'), declared)

  def test_a_record_of_a_pinned_model_made_before_this_is_read_as_before(self):
    self.assertEqual(pins.IDENTITY_FACTS, ('checkpoint', 'output_nelem', 'layout', 'nbytes'))   # the declaration is not a fact a saved record must carry
    self.assertNotIn('output_slices', pins.pinned_facts(pins.load()['models']['cheddar']))


@WITH_ONNX
class TestAServersAccountIsHeldToTheFileReadHereBeforeAFrameIsSent(Case):
  """The file given to the link was read here and then put aside: the layout used was the server's alone. The server
  here is a made-up object in this process: no socket is opened and nothing is sent."""

  def link(self, file: Path, change) -> tuple[object, dict]:
    assert JETLINK_DIR is not None
    client = backends.import_jetlink(JETLINK_DIR, 'jetlink.client').JetlinkClient
    sha256, nbytes = pins.sha256_file(file)
    local = backends.local_spec(file, JETLINK_DIR, sha256, nbytes)
    seen = {'frames': 0, 'closed': 0}

    class Server:
      def hello(self):
        return {'backend': 'coreml'}

      def ensure_engine(self, *args, **kwargs):
        return change(local)

      def infer(self, *args, **kwargs):
        seen['frames'] += 1
        raise AssertionError('a frame was sent')

      def close(self):
        seen['closed'] += 1
    with mock.patch.object(client, 'open_tcp', staticmethod(lambda *a, **k: Server())):
      try:
        return backends.LinkBackend('127.0.0.1', 1, sha256, nbytes, JETLINK_DIR, file, 'unpinned', frames=(SYNTHETIC_LAYOUT.warped_shape, 12)), seen
      except BackendError as e:
        return e, seen

  def test_agreement_goes_on_and_any_difference_ends_it(self):
    with tempfile.TemporaryDirectory() as directory:
      file = small_model(Path(directory) / 'fits.onnx')
      made, seen = self.link(file, lambda spec: spec)
      self.assertIsInstance(made, backends.LinkBackend, made)
      assert isinstance(made, backends.LinkBackend)
      self.assertEqual(made.layout.output_slices, {'state': (0, 24), 'hidden_state': (48, 64)})
      replace = dataclasses.replace
      changes = (('output slices', lambda s: replace(s, output_slices={**s.output_slices, 'state': slice(0, 20)})),
                 ('output slices', lambda s: replace(s, output_slices={**s.output_slices, 'more': slice(24, 30)})),
                 ('hidden range, output slices', lambda s: replace(s, output_slices={**s.output_slices, 'hidden_state': slice(40, 64)})),
                 ('checkpoint', lambda s: replace(s, checkpoint='another/1')),
                 ('frames', lambda s: replace(s, input_shapes={**s.input_shapes, 'new_img': (2, 6, 4, 4)})),
                 ('packed inputs', lambda s: replace(s, input_shapes={**s.input_shapes, 'desire': (9,)})),
                 ('output width', lambda s: replace(s, output_shapes={**s.output_shapes, 'outputs': (1, 65)})))
      for differs, change in changes:
        made, seen = self.link(file, change)
        self.assertIsInstance(made, BackendError, differs)
        self.assert_in(f"the server's account of the model differs from the file read here in its {differs}", str(made))
        self.assertEqual(seen, {'frames': 0, 'closed': 1}, differs)

  def test_with_no_file_there_is_nothing_here_to_hold_the_server_to(self):
    layout = Layout('unpinned', (2, 6, 8, 16), 12, 64, (48, 64), {'state': (0, 24)})
    self.assertIsNone(backends.LinkBackend.agreement_problem(None, object(), layout, 'unpinned', 'stateful'))


class TestAResultWhosePartialNameIsTakenIsRefusedBeforeAnythingIsAsked(Case):
  """A result is written first under a longer name beside it. Something already at that name stopped the write, after
  the run had been made."""

  def taken(self, d: Path) -> dict[str, Path]:
    places = {what: d / f"{what}.json" for what in ('file', 'directory', 'link')}
    private.partial_path(places['file']).write_bytes(b'left by another')
    private.partial_path(places['directory']).mkdir()
    os.symlink(d / 'nowhere', private.partial_path(places['link']))   # a link that leads nowhere is still a name that is taken
    return places

  def test_no_backend_is_made(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      places = self.taken(d)
      before = sorted(os.listdir(d))
      for what, place in places.items():
        self.assert_in('and that name is taken there', str(private.unwritable(place)), what)
        for argv in (('--out', str(place)), ('--save-outputs', str(place)), ('--out', str(d / 'free.json'), '--save-outputs', str(place))):
          code, heard, built = ASKS.attempt(NO_PLACES, '--backend', 'synthetic', '--rate', '0', '--n', '20', '--warmup', '5', *argv)
          self.assertEqual(built, [], (what, heard))
          self.assert_in('cannot be written: it is written first as', str(code) + heard, what)
        with self.assertRaisesRegex(SystemExit, 'that name is taken there'):
          cli._fresh(str(place))
      self.assertEqual(sorted(os.listdir(d)), before)
      self.assertIsNone(private.unwritable(d / 'free.json'))
      self.assertEqual(private.write_json(d / 'free.json', {}).read_text(), '{}\n')

  @PINNED
  def test_the_pinned_client_sends_nothing(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      for what, place in self.taken(d).items():
        code, heard, calls = contacts('--n', '20', '--warmup', '5', '--out', str(place))
        self.assertEqual(calls, {'hello': 0, 'ensure_engine': 0}, what)
        self.assert_in('that name is taken there', str(code) + heard)
      code, heard, calls = contacts('--n', '20', '--warmup', '5', '--out', str(d / 'free.json'))
      self.assertEqual((code, calls, (d / 'free.json').is_file()), (0, {'hello': 1, 'ensure_engine': 1}, True), heard)


class TestTheLayoutCheckIsTheRecords(Case):
  def test_a_layout_is_held_as_a_saved_record_is(self):
    good = Layout('unpinned', (2, 6, 8, 16), 12, 64, (48, 64), {'action': (0, 4), 'hidden_state': (48, 64)})
    backends.layout_held(good)
    backends.layout_held(SYNTHETIC_LAYOUT)
    for changed, said in ((dataclasses.replace(good, output_slices={'action': (0, 3)}), 'action slice holds 3 values'),
                          (dataclasses.replace(good, hidden_range=(48, 65)), 'the hidden range is (48, 65)'),
                          (dataclasses.replace(good, output_slices={}), 'no output slices')):
      with self.assertRaisesRegex(BackendError, said.replace('(', '\\(').replace(')', '\\)')):
        backends.layout_held(changed)
      self.assert_in(said, ' '.join(compare._layout_problems({'output_nelem': changed.output_nelem, 'slices': changed.output_slices,
          'hidden_range': changed.hidden_range})))


if __name__ == '__main__':
  unittest.main()
