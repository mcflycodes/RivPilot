"""Legacy C8 fault 28, shard 1 of 4. The aggregate remains incomplete."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpilot.sunnypilot.modeld_v2.tests import test_action_curvature_floor as floor


class TestCurvatureFloorFault(unittest.TestCase):
  def check_fault_28(self, native: Path):
    suite = unittest.TestLoader().loadTestsFromTestCase(floor.TestActionCurvatureFloor)
    result = unittest.TestResult()
    with patch.dict(floor.MODELS, modeld_v2=native):
      suite.run(result)

    self.assertEqual(result.testsRun, 30)
    self.assertFalse(result.errors or result.skipped or result.expectedFailures or result.unexpectedSuccesses)
    self.assertTrue(result.failures, "fault 28 did not trigger the curvature regression")
    # Only nonzero actions below 2.5 m/s in modeld_v2 should change.
    self.assertCountEqual(
      [trace.splitlines()[-1] for _, trace in result.failures],
      [f"AssertionError: modeld_v2 speed={speed} action={action} curvature={action / divisor} expected={action / 6.25}"
       for speed, divisor in [(0.0, 1.0), (1.0, 1.0), (2.0, 4.0)] for action in (-0.1, 0.1)],
    )

  def test_fault_28_shard_1(self):
    source = floor.MODELS["modeld_v2"].read_text()
    original = "max(2.5, v_ego)"
    self.assertEqual(source.count(original), 1)
    with tempfile.TemporaryDirectory() as directory:
      native = Path(directory) / "modeld.py"
      native.write_text(source.replace(original, "max(1.0, v_ego)"))
      self.check_fault_28(native)

  def test_unapplied_fault_rejected(self):
    with self.assertRaisesRegex(AssertionError, "fault 28 did not trigger"):
      self.check_fault_28(floor.MODELS["modeld_v2"])
