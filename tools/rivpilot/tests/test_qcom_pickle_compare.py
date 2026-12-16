import hashlib
import pickle
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.rivpilot import qcom_pickle_compare as compare


def out_of_band(obj, weights=b''):
  opcodes = pickle.dumps(obj, protocol=4)
  return struct.pack('<Q', len(opcodes)) + opcodes + weights


class TestPublishedModelComparison(unittest.TestCase):
  def test_blob_id_matches_git(self):
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / 'model.pkl'
      path.write_bytes(b'compiled model\n')
      expected = subprocess.check_output(['git', 'hash-object', str(path)], text=True).strip()
      self.assertEqual(compare.blob_id(path), expected)
      link = Path(directory) / 'link'
      link.symlink_to('model.pkl')
      self.assertEqual(compare.blob_id(link), hashlib.sha1(b'blob 9\0model.pkl').hexdigest())

  def test_first_difference_names_weights_or_opcodes(self):
    model = out_of_band({'kernel': b'compiled instructions'}, b'weights')
    self.assertEqual(compare.first_difference(model, model), 'identical')
    self.assertIn('out-of-band weights', compare.first_difference(model, model[:-1] + b'S'))
    changed = out_of_band({'kernel': b'compiled instructionz'}, b'weights')
    self.assertIn('SHORT_BINBYTES', compare.first_difference(model, changed))

  def test_trailing_bytes_inside_pickle_are_rejected(self):
    data = pickle.dumps([b'a', b'b'], protocol=4)
    with self.assertRaisesRegex(ValueError, 'trailing bytes'):
      compare.parse_pickle(data + b'extra')

  def test_published_bundle_needs_hash_and_tinygrad_pin(self):
    default = compare.HF_DEFAULTS['driving_tinygrad.pkl']
    bundle = {'onnx_sha256': default.onnx_sha256, 'models': []}
    index = {'tinygrad_ref': compare.TINYGRAD, 'bundles': [{**bundle, 'tinygrad_ref': 'other'}, bundle]}
    self.assertIs(compare.published_bundle(index, default), index['bundles'][1])
    with self.assertRaises(ValueError):
      compare.published_bundle({'tinygrad_ref': 'other', 'bundles': [bundle]}, default)

  def test_models_must_match_both_publications(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      for name in compare.STAGING_BLOBS:
        (root / name).write_bytes(name.encode())
      staging = {f'{compare.MODELS}/{name}': compare.blob_id(root / name) for name in compare.STAGING_BLOBS}
      with self.assertRaisesRegex(ValueError, 'pinned blob'):
        compare.compare_models(root, staging, {})
      staging = {f'{compare.MODELS}/{name}': blob for name, blob in compare.STAGING_BLOBS.items()}
      indexes = {name: {'tinygrad_ref': compare.TINYGRAD, 'bundles': [{
        'onnx_sha256': default.onnx_sha256, 'models': [{'artifact': {'download_uri': {'sha256': default.sha256}}}]}]}
        for name, default in compare.HF_DEFAULTS.items()}
      result = compare.compare_models(root, staging, indexes)
      self.assertFalse(result['identical'])
      self.assertFalse(result['files']['driving_tinygrad.pkl']['huggingface_identical'])

  def test_tree_comparison(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      (root / 'a').write_bytes(b'same')
      (root / 'b').write_bytes(b'ours')
      (root / 'c').write_bytes(b'new')
      (root / 'd').symlink_to('a')
      staging = {'a': compare.blob_id(root / 'a'), 'b': 'theirs', 'd': compare.blob_id(root / 'd'), 'e': 'gone'}
      result = compare.compare_tree(root, staging)
      self.assertEqual((result['identical'], result['different'], result['only_rivpilot'], result['only_staging']),
                       (2, ['b'], ['c'], ['e']))


if __name__ == '__main__':
  unittest.main()
