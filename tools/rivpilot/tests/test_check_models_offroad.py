import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest

import numpy as np

check = runpy.run_path(str(Path(__file__).parents[1] / 'check-models-offroad.py'))


class TestModelAcceptance(unittest.TestCase):
  def test_output_tolerances(self):
    floats = {'outputs': np.array([0.02, 0.125])}
    self.assertEqual(check['check_arrays'](floats, {'outputs': np.zeros(2)}, False), {'outputs': {'mismatched': 1, 'max_abs_error': 0.125}})
    pixels = {'warp': np.array([0, 2], dtype=np.uint8)}
    self.assertEqual(check['check_arrays'](pixels, {'warp': np.ones(2, dtype=np.uint8)}, True), {'warp': {'mismatched': 0, 'max_abs_error': 1.0}})
    self.assertEqual(check['check_arrays'](pixels, {'warp': np.ones(2, dtype=np.uint8)}, False), {'warp': {'mismatched': 2, 'max_abs_error': 1.0}})
    with self.assertRaises(ValueError):
      check['check_arrays']({'warp': np.array([np.nan])}, pixels, True)

  def test_random_nonfinite_outputs_are_reported(self):
    actual = {'outputs': np.array([np.nan, 0.25])}
    reference = {'outputs': np.zeros(2)}
    with self.assertRaisesRegex(ValueError, 'Nonfinite'):
      check['check_arrays'](actual, reference, False)
    self.assertEqual(check['check_arrays'](actual, reference, False, diagnostic=True),
                     {'outputs': {'mismatched': 2, 'max_abs_error': 0.25}})

  def test_combined_budget_uses_matching_camera_warps(self):
    times = dict.fromkeys(check['NETWORKS'] + check['WARPS'], 5)
    times['driving_tinygrad.pkl'] = 31
    times['dm_warp_1928x1208_tinygrad.pkl'] = 10
    self.assertEqual(check['frame_budgets'](times), {'1344x760': 46, '1928x1208': 51})

  def test_offroad_and_digest_are_fail_closed(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      with self.assertRaises(FileNotFoundError):
        check['check_offroad'](root)
      (root / 'IsOffroad').write_bytes(b'1')
      check['check_offroad'](root)
      (root / 'IsOffroad').write_bytes(b'0')
      with self.assertRaises(RuntimeError):
        check['check_offroad'](root)
      path = root / 'model.pkl'
      path.write_bytes(b'fixture')
      files = {'model.pkl': {'sha256': hashlib.sha256(b'fixture').hexdigest()}}
      self.assertEqual(check['verified_file'](root, files, 'model.pkl'), path)
      path.write_bytes(b'changed')
      with self.assertRaises(ValueError):
        check['verified_file'](root, files, 'model.pkl')

  def test_selected_model_must_be_the_tested_file(self):
    name = 'driving_ch_driving_november_05_2026_tinygrad.pkl'
    tested = hashlib.sha256(b'tested model').hexdigest()
    other = hashlib.sha256(b'catalog replacement').hexdigest()
    manifest = {'model_runtimes': {'model_manager': {'artifact': name, 'sha256': tested}}}

    def select(file_name, sha256):
      bundle = {'models': [{'type': 'chunked', 'artifact': {'fileName': file_name, 'downloadUri': {'uri': 'https://example.invalid', 'sha256': sha256}}}]}
      (params / check['ACTIVE_BUNDLE']).write_text(json.dumps(bundle))

    with tempfile.TemporaryDirectory() as directory:
      params, models = Path(directory) / 'params', Path(directory) / 'models'
      params.mkdir()
      models.mkdir()
      with self.assertRaisesRegex(ValueError, 'No model is selected'):
        check['selected_model'](params, models, manifest)

      select('another_model.pkl', tested)
      with self.assertRaisesRegex(ValueError, 'not the one this trial build tested'):
        check['selected_model'](params, models, manifest)

      # the online catalog changed the hash: the device would trust it, the check does not
      select(name, other)
      (models / name).write_bytes(b'catalog replacement')
      with self.assertRaisesRegex(ValueError, 'catalog has changed'):
        check['selected_model'](params, models, manifest)

      select(name, tested)
      with self.assertRaisesRegex(ValueError, 'not the tested'):
        check['selected_model'](params, models, manifest)

      (models / name).write_bytes(b'tested model')
      self.assertEqual(check['selected_model'](params, models, manifest), (models / name, tested))
