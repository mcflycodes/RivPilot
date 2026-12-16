import pickle
import struct
import unittest

from tools.rivpilot.qcom_pickle_compare import AllowedDifferences, compare, parse_pickle


class TestPublishedModelComparison(unittest.TestCase):
  def test_tampered_weight_is_rejected(self):
    opcodes = pickle.dumps({'kernel': b'compiled instructions'}, protocol=4)
    model = struct.pack('<Q', len(opcodes)) + opcodes
    allow = AllowedDifferences(-1, None, (), ())
    self.assertEqual(compare(model + b'weights', model + b'weights', allow), {})
    with self.assertRaisesRegex(ValueError, 'weight or buffer bytes differ'):
      compare(model + b'weights', model + b'Weights', allow)

  def test_warp_output_exemption_does_not_cover_kernel_bytes(self):
    output = b'x' * 300
    kernel = b'y' * 300
    model = pickle.dumps((output, kernel), protocol=4)
    operations, _, _ = parse_pickle(model, out_of_band=False)
    output_index = next(i for i, (_, value, _) in enumerate(operations) if value == output)
    allow = AllowedDifferences(-1, (output_index, len(output)), (), ())
    self.assertEqual(compare(model, pickle.dumps((b'z' * 300, kernel), protocol=4), allow), {'warp_output_buffer': 1})
    with self.assertRaisesRegex(ValueError, 'Unexpected pickle byte difference'):
      compare(model, pickle.dumps((output, b'z' * 300), protocol=4), allow)

  def test_bytes_after_stop_are_rejected(self):
    data = pickle.dumps([b'a', b'b'], protocol=4)
    allow = AllowedDifferences(-1, (0, 0), (), ())
    with self.assertRaisesRegex(ValueError, 'trailing bytes'):
      compare(data, data + b'extra', allow)
