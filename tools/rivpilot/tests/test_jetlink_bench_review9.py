"""Regressions from the fifteenth review of the offline JetLink bench: the checkout and the results of a run are
known by what they are and not by the case they are spelled in, and a model file given to the link is read here
before any server is reached.

The volume that does not tell upper case from lower is SIMULATED here (insensitive_volume): the answers of os.stat,
os.lstat, os.access and os.pathconf are stood in for on a volume that does tell case apart. Nothing is mounted. It
shows what this code decides when a file system answers so; it is not a run on a Mac, and none has been made."""
import codecs
import contextlib
import importlib.util
import os
import pickle
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from tools.rivpilot.jetlink_bench import backends, cli, private
from tools.rivpilot.jetlink_bench.backends import SYNTHETIC_LAYOUT, BackendError
from tools.rivpilot.tests import test_jetlink_bench as base
from tools.rivpilot.tests import test_jetlink_bench_review5 as review5
from tools.rivpilot.tests.test_jetlink_bench import JETLINK_DIR, Case
from tools.rivpilot.tests.test_jetlink_bench_review3 import quiet_main
from tools.rivpilot.tests.test_jetlink_bench_review6 import contacts

PINNED = unittest.skipUnless(JETLINK_DIR, 'set JETLINK_DIR to the pinned JetLink checkout to run the loopback server')
WITH_ONNX = unittest.skipUnless(JETLINK_DIR and importlib.util.find_spec('onnx'),
    'needs the pinned JetLink checkout and the onnx package, to make a small model')
ASKS = review5.TestNothingIsAskedOfAServerForARequestThatCannotRun()   # for its way of counting the backends a request makes
NO_PLACES = {'@file': 'unused', '@taken': 'unused'}


@contextlib.contextmanager
def insensitive_volume():
  """SIMULATED: every question asked of the file system by path is answered for whatever on disk has that name in any
  case, as a volume that does not tell case apart answers. The file system itself is not changed."""
  real = {name: getattr(os, name) for name in ('stat', 'lstat', 'access', 'pathconf')}

  def on_disk(path):
    if not isinstance(path, (str, os.PathLike)) or isinstance(os.fspath(path), bytes) or not os.path.isabs(os.fspath(path)):
      return path
    parts, found = [part for part in os.fspath(path).split('/') if part], '/'
    for at, part in enumerate(parts):
      exact = os.path.join(found, part)
      try:
        real['lstat'](exact)
        found = exact
        continue
      except OSError:
        pass
      try:
        same = [name for name in os.listdir(found) if private.fold(name) == private.fold(part)]
      except OSError:
        same = []
      if not same:
        return os.path.join(found, *parts[at:])
      found = os.path.join(found, same[0])
    return found

  def answered(name):
    return lambda path, *args, **kwargs: real[name](on_disk(path), *args, **kwargs)
  with contextlib.ExitStack() as stack:
    for name in real:
      stack.enter_context(mock.patch.object(os, name, answered(name)))
    yield


def everything(directory: Path) -> list[str]:
  return sorted(str(path.relative_to(directory)) for path in directory.rglob('*'))


class TestTheCheckoutIsKnownByWhatItIsNotHowItIsSpelled(Case):
  """A result path was inside the checkout if the checkout's path, as spelled, was above it. On a volume that does not
  tell case apart the checkout answers to any case, and a path spelled otherwise was written into it."""

  def places(self, d: Path) -> tuple[Path, tuple[Path, ...]]:
    checkout = d / 'Checkout'   # a made-up checkout: the real one is not written near
    (checkout / 'tools').mkdir(parents=True)
    return checkout, (d / 'checkout' / 'r.json', d / 'CHECKOUT' / 'TOOLS' / 'r.json', d / 'checkout' / 'new' / 'deep' / 'r.json', d / 'cHECKOUT')

  def test_simulated_a_path_into_the_checkout_in_another_case_is_refused_before_anything_is_written(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      checkout, aliases = self.places(d)
      before = everything(d)
      with mock.patch.object(private, 'ROOT', checkout), insensitive_volume():
        for alias in aliases:
          for write in (private.outside_checkout, private.unwritable, private.create, private.make_dir, lambda p: private.write_bytes(p, b'x'),
                        lambda p: private.write_json(p, {}), lambda p: private.write_npz(p, a=np.zeros(1))):
            with self.assertRaisesRegex(private.PrivateOutputError, 'is inside the checkout', msg=alias):
              write(alias)
          for argv in (('--out', str(alias)), ('--save-outputs', str(alias)), ('--out', str(d / 'fine.json'), '--save-outputs', str(alias))):
            code, heard, built = ASKS.attempt(NO_PLACES, '--backend', 'synthetic', '--rate', '0', '--n', '20', '--warmup', '5', *argv)
            self.assertEqual(built, [], (alias, heard))
            self.assert_in('is inside the checkout', str(code) + heard, alias)
        # a path beside the checkout is outside it, in any case
        self.assertEqual(private.outside_checkout(d / 'results' / 'r.json'), d / 'results' / 'r.json')
      self.assertEqual(everything(d), before)

  def test_on_a_volume_that_tells_case_apart_the_other_spelling_is_another_place(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      checkout, aliases = self.places(d)
      if os.path.exists(d / 'checkout'):
        self.skipTest('this volume does not tell case apart: the simulated test is the real one here')
      with mock.patch.object(private, 'ROOT', checkout):
        for alias in aliases:
          self.assertEqual(private.outside_checkout(alias), alias)
        for inside in (checkout, checkout / 'r.json', checkout / 'tools' / 'new' / 'r.json'):
          with self.assertRaises(private.PrivateOutputError):
            private.outside_checkout(inside)
        # and through a link to the checkout, or a link to a directory of it, as before
        os.symlink(checkout, d / 'link')
        os.symlink(checkout / 'tools', d / 'into')
        for inside in (d / 'link' / 'r.json', d / 'into' / 'r.json', d / 'into' / 'new' / 'r.json'):
          with self.assertRaises(private.PrivateOutputError):
            private.outside_checkout(inside)

  def test_the_real_checkout_is_still_refused_and_a_place_outside_it_still_written(self):
    with self.assertRaises(private.PrivateOutputError):
      private.outside_checkout(private.ROOT / 'tools' / 'r.json')
    with tempfile.TemporaryDirectory() as directory:
      written = private.write_json(Path(directory) / 'new' / 'r.json', {'a': 1})
      self.assertEqual((written.read_text(), written.stat().st_mode & 0o777), ('{\n "a": 1\n}\n', 0o600))

  @PINNED
  def test_simulated_the_pinned_client_sends_nothing(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      checkout, aliases = self.places(d)
      before = everything(d)
      for alias in aliases:
        with mock.patch.object(private, 'ROOT', checkout), insensitive_volume():
          code, heard, calls = contacts('--n', '20', '--warmup', '5', '--out', str(alias))
        self.assertEqual(calls, {'hello': 0, 'ensure_engine': 0}, alias)
        self.assert_in('is inside the checkout', str(code) + heard)
      self.assertEqual(everything(d), before)


class TestResultsThatDifferOnlyInCaseAreRefusedBeforeAnythingIsAsked(Case):
  """Two results of a run were held to be two files if their resolved paths differed. On a volume that does not tell
  case apart `Run.json` and `run.json` are one: the run was made and the second write then failed."""

  # (the two results, whether a volume that tells case apart refuses them too: it does where both stand in one existing directory)
  def pairs(self, d: Path) -> tuple[tuple[Path, Path, bool], ...]:
    (d / 'Results').mkdir()
    return ((d / 'Results' / 'Run.json', d / 'Results' / 'run.json', True), (d / 'Results' / 'a.json', d / 'results' / 'A.json', False),
            (d / 'New' / 'a.json', d / 'new' / 'a.json', True), (d / 'New' / 'Deep' / 'a.json', d / 'new' / 'deep' / 'A.JSON', True),
            (d / 'Results' / 'Out', d / 'results' / 'out' / 'b.json', False), (d / 'Out', d / 'out' / 'b.json', True),
            (d / 'out' / 'In' / 'b.json', d / 'OUT', True), (d / 'Results' / 'é.json', d / 'Results' / 'É.json', True),
            (d / 'Results' / 'e\u0301.json', d / 'Results' / '\u00e9.json', True))

  def test_no_backend_is_made_simulated_and_not(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      pairs = self.pairs(d)
      before = everything(d)
      for simulated in (True, False):
        for first, second, everywhere in pairs:
          for out, save in ((first, second), (second, first)):
            with (insensitive_volume() if simulated else contextlib.nullcontext()):
              code, heard, built = ASKS.attempt(NO_PLACES, '--backend', 'synthetic', '--rate', '0', '--n', '20', '--warmup', '5', '--out', str(out),
                  '--save-outputs', str(save))
            if simulated or everywhere:
              self.assertEqual(built, [], (simulated, out, save, heard))
              self.assert_in('differ only in the case of their names', str(code) + heard, (simulated, out, save))
            else:   # two places that are two places here: the request goes on to its backend
              self.assertEqual(len(built), 1, (out, save, code, heard))
        self.assertEqual(everything(d), before)

  def test_simulated_a_name_taken_in_another_case_is_taken(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      (d / 'Taken.json').write_text('kept')
      with insensitive_volume():
        with self.assertRaisesRegex(SystemExit, 'exists: results are never overwritten'):
          cli._fresh(str(d / 'taken.json'))
        with self.assertRaisesRegex(FileExistsError, 'never overwritten'):
          private.write_bytes(d / 'TAKEN.JSON', b'new')
      self.assertEqual(((d / 'Taken.json').read_text(), everything(d)), ('kept', ['Taken.json']))

  def test_results_that_differ_by_more_than_case_are_written_as_before(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      for out, save in (('Results/run.json', 'Results/run.npz'), ('a/Run.json', 'b/run.json'), ('x.json', 'X1.json')):
        for simulated in (True, False):
          tag = 's' if simulated else 'n'
          with (insensitive_volume() if simulated else contextlib.nullcontext()):
            code, heard = quiet_main('bench', '--backend', 'synthetic', '--rate', '0', '--n', '20', '--warmup', '5', '--out', str(d / tag / out),
                                     '--save-outputs', str(d / tag / save))
          self.assertEqual(code, 0, heard)
          self.assertTrue((d / tag / out).is_file() and (d / tag / save).is_file())

  def test_where_a_path_stands(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      (d / 'Here').mkdir()
      here = (os.stat(d / 'Here').st_dev, os.stat(d / 'Here').st_ino)
      self.assertEqual(private.footing(d / 'Here'), (here, ()))
      self.assertEqual(private.footing(d / 'Here' / 'New' / 'R.JSON'), (here, ('new', 'r.json')))
      self.assertEqual(private.footing(d / 'Here' / 'new' / 'r.json'), private.footing(d / 'Here' / 'NEW' / 'R.Json'))
      self.assertNotEqual(private.footing(d / 'Here' / 'r.json'), private.footing(d / 'Here' / 'r1.json'))
      os.symlink(d / 'Here', d / 'There')   # by what it is: the same directory reached under another name
      self.assertEqual(private.footing((d / 'There' / 'r.json').resolve()), private.footing(d / 'Here' / 'R.json'))
      with insensitive_volume():
        self.assertEqual(private.footing(d / 'HERE' / 'r.json'), (here, ('r.json',)))
      self.assertEqual(private.fold('É.JSON'), private.fold('e\u0301.json'))

  @PINNED
  def test_simulated_the_pinned_client_sends_nothing(self):
    with tempfile.TemporaryDirectory() as directory:
      d = Path(directory).resolve()
      pairs = self.pairs(d)
      before = everything(d)
      for first, second, _everywhere in pairs:
        with insensitive_volume():
          code, heard, calls = contacts('--n', '20', '--warmup', '5', '--out', str(first), '--save-outputs', str(second))
        self.assertEqual(calls, {'hello': 0, 'ensure_engine': 0}, (first, second))
        self.assert_in('differ only in the case of their names', str(code) + heard)
      self.assertEqual(everything(d), before)


class Named:
  """What a hostile file's slices could name: something to call. It counts the times it was."""
  called = 0

  def __reduce__(self):
    return (called_by_a_file, ())


def called_by_a_file():
  Named.called += 1
  return slice(0, 1)


class TestAModelsSlicesAreReadWithNothingRun(Case):
  def raw(self, value) -> str:
    return codecs.encode(pickle.dumps(value), 'base64').decode()

  def test_slices_are_read_and_anything_else_named_is_refused_not_called(self):
    slices = {'plan': slice(0, 24), 'lead': slice(24, None), 'hidden_state': slice(-16, None, 1)}
    for protocol in (2, 4, 5):
      self.assertEqual(backends.read_slices(codecs.encode(pickle.dumps(slices, protocol=protocol), 'base64').decode()), slices)
    Named.called = 0
    for value in ({'plan': Named()}, Named(), {'plan': np.int64(3)}, {'plan': Path('x')}, [os.system]):
      with self.assertRaisesRegex(pickle.UnpicklingError, 'only a slice may be named there', msg=value):
        backends.read_slices(self.raw(value))
    self.assertEqual(Named.called, 0)
    self.assertEqual(pickle.loads(pickle.dumps(Named())), slice(0, 1))   # the same bytes read the usual way do call it
    self.assertEqual(Named.called, 1)
    for value, said in ((None, 'no output slices'), (7, 'no output slices'), (self.raw([slice(0, 1)]), 'not a map'), (self.raw('plan'), 'not a map')):
      with self.assertRaisesRegex(ValueError, said, msg=value):
        backends.read_slices(value)
    for raw in ('not base64 at all!', self.raw({'a': slice(0, 1)})[:10]):
      with self.assertRaises((ValueError, EOFError, pickle.UnpicklingError), msg=raw):
        backends.read_slices(raw)


def small_model(path: Path, frame: tuple[int, ...] = SYNTHETIC_LAYOUT.warped_shape, slices: object = None, desire: int = 8,
                props: dict[str, str] | None = None) -> Path:
  """A file with a stateful driving model's inputs, outputs and metadata, and no model in it to speak of."""
  onnx = importlib.import_module('onnx')
  helper, proto = onnx.helper, onnx.TensorProto
  shapes = {'new_img': frame, 'desire': (desire,), 'traffic_convention': (1, 2), 'action_t': (1, 2)}
  inputs = [helper.make_tensor_value_info(name, proto.UINT8 if name == 'new_img' else proto.FLOAT, shape) for name, shape in shapes.items()]
  graph = helper.make_graph([helper.make_node('ConstantOfShape', ['shape'], ['outputs'])], 'small', inputs,
                            [helper.make_tensor_value_info('outputs', proto.FLOAT, (1, 64))],
                            initializer=[onnx.numpy_helper.from_array(np.array([1, 64], np.int64), 'shape')])
  model = helper.make_model(graph)
  slices = {'plan': slice(0, 24), 'hidden_state': slice(48, 64)} if slices is None else slices
  given = {'output_slices': codecs.encode(pickle.dumps(slices), 'base64').decode(), 'model_checkpoint': 'small/1'} if props is None else props
  for key, value in given.items():
    model.metadata_props.add(key=key, value=value)
  onnx.save(model, str(path))
  return path


@WITH_ONNX
class TestAModelFileGivenToTheLinkIsReadHereBeforeAnyServerIsReached(Case):
  """A file given with --onnx was hashed and offered: a server was greeted, asked for an engine and could be sent a
  file that was no model, or one whose frames were not the pack's. The server here is a made-up object in this
  process that says it is a real one: no socket is opened and nothing is sent."""

  def setUp(self):
    helper = base.TestCompare()
    helper.setUp()
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.d = Path(self.directory.name).resolve()
    self.pack = helper.logged_pack(self.d / 'pack', np.zeros((30, 1000), np.float32))
    self.assertEqual((self.pack.warped_shape, self.pack.packed.shape[1]), (SYNTHETIC_LAYOUT.warped_shape, 12))

  def attempt(self, *argv: str) -> tuple[object, str, dict]:
    assert JETLINK_DIR is not None
    client = backends.import_jetlink(JETLINK_DIR, 'jetlink.client').JetlinkClient
    link_error = backends.import_jetlink(JETLINK_DIR, 'jetlink.transport.base').LinkError
    calls: dict = {'open': 0, 'hello': 0, 'ensure_engine': 0, 'offered': None}

    class Server:
      def hello(self):
        calls['hello'] += 1
        return {'backend': 'coreml', 'device': 'made up'}

      def ensure_engine(self, sha256, nbytes, onnx_path=None, **kwargs):
        calls['ensure_engine'] += 1
        calls['offered'] = None if onnx_path is None else Path(onnx_path).name
        raise link_error('made up, and as far as this test goes')

      def close(self):
        pass

    def open_tcp(*args, **kwargs):
      calls['open'] += 1
      return Server()
    with mock.patch.object(client, 'open_tcp', staticmethod(open_tcp)):
      code, heard = quiet_main('bench', '--backend', 'link', '--jetlink-dir', JETLINK_DIR, '--rate', '0', '--warmup', '5', *argv)
    return code, heard, calls

  def test_a_file_that_cannot_be_the_model_is_refused_with_no_contact(self):
    d, nothing = self.d, {'open': 0, 'hello': 0, 'ensure_engine': 0, 'offered': None}
    (d / 'text.onnx').write_bytes(b'not a model at all\n' * 40)
    (d / 'empty.onnx').write_bytes(b'')
    Named.called = 0
    # (the file, with the pack or without, what is said)
    cases = [(d / 'text.onnx', both, 'is not a model a server can be asked for') for both in (True, False)]
    cases += [(d / 'empty.onnx', True, 'a model is asked of a server by its sha256 (64 hex digits) and its size in bytes')]   # as before: no size
    cases += [(small_model(d / 'no-slices.onnx', props={'model_checkpoint': 'small/1'}), both, 'it carries no output slices') for both in (True, False)]
    cases += [(small_model(d / 'names-code.onnx', slices={'plan': Named(), 'hidden_state': slice(48, 64)}), both, 'only a slice may be named there')
              for both in (True, False)]
    cases += [(small_model(d / 'list.onnx', slices=[slice(0, 24)]), True, 'not a map of names to slices'),
              (small_model(d / 'past.onnx', slices={'plan': slice(0, 65)}), False, 'not a span inside the 64 values'),
              (small_model(d / 'other-frames.onnx', frame=(2, 6, 4, 4)), True,
                  'the frames to send are (2, 6, 8, 16) with 12 packed inputs, and other-frames.onnx takes (2, 6, 4, 4) with 12'),
              (small_model(d / 'other-inputs.onnx', desire=9), True, 'with 12 packed inputs, and other-inputs.onnx takes (2, 6, 8, 16) with 13')]
    for file, with_pack, said in cases:
      code, heard, calls = self.attempt('--allow-unpinned', '--onnx', str(file), *(('--pack', str(self.pack.directory)) if with_pack else ('--n', '20')))
      self.assertEqual((code, calls), (2, nothing), (file.name, heard))
      self.assert_in(said, heard, file.name)
    self.assertEqual(Named.called, 0)
    # a file that is no model under a pinned name is refused by its hash, as it was
    code, heard, calls = self.attempt('--model', 'cheddar', '--onnx', str(d / 'text.onnx'), '--pack', str(self.pack.directory))
    self.assertEqual(calls, nothing)
    self.assert_in('is not the pinned', heard)

  def test_a_file_that_fits_and_a_model_asked_for_by_hash_alone_reach_the_server_as_before(self):
    d = self.d
    fits = small_model(d / 'fits.onnx')
    for with_pack in (True, False):
      rest = ('--pack', str(self.pack.directory)) if with_pack else ('--n', '20')
      code, heard, calls = self.attempt('--allow-unpinned', '--onnx', str(fits), *rest)
      self.assertEqual((code, calls), (2, {'open': 1, 'hello': 1, 'ensure_engine': 1, 'offered': 'fits.onnx'}), heard)
      # no file: there is nothing to read here, and the server's spec is the first word on the model
      for way in (('--allow-unpinned', '--sha256', 'c' * 64, '--nbytes', '1000'), ('--model', 'cheddar')):
        code, heard, calls = self.attempt(*way, *rest)
        self.assertEqual(calls, {'open': 1, 'hello': 1, 'ensure_engine': 1, 'offered': None}, (way, heard))

  def test_what_is_read_here_is_what_the_pinned_reader_reads(self):
    assert JETLINK_DIR is not None
    fits = small_model(self.d / 'fits.onnx')
    theirs = backends.import_jetlink(JETLINK_DIR, 'jetlink.spec').spec_from_onnx(str(fits))
    ours = backends.local_spec(fits, JETLINK_DIR, theirs.sha256, theirs.nbytes)
    self.assertEqual(ours, theirs)
    self.assertEqual((tuple(ours.warped_shape), ours.packed_nelem, ours.output_nelem, ours.checkpoint), (SYNTHETIC_LAYOUT.warped_shape, 12, 64, 'small/1'))
    with self.assertRaisesRegex(BackendError, 'missing.onnx is not a model a server can be asked for'):
      backends.local_spec(self.d / 'missing.onnx', JETLINK_DIR, 'c' * 64, 1)

  def test_the_stand_in_names_no_file_and_runs_as_before(self):
    code, heard, calls = contacts('--n', '20', '--warmup', '5', '--pack', str(self.pack.directory))
    self.assertEqual((code, calls), (0, {'hello': 1, 'ensure_engine': 1}), heard)


if __name__ == '__main__':
  unittest.main()
