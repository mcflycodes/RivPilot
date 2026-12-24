import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.rivpilot import radar_evidence as radar
from tools.rivpilot.check_workflows import RADAR_FILES


def encode(data) -> bytes:
  return (json.dumps(data) + "\n").encode()


def fixture(scenario):
  launch = scenario == "optimistic_launch"
  gap = 6. if launch else 80. if scenario == "stopped_40mph" else 26.8224
  decel = 5. if scenario == "short_gap_hard_braking" else 3.5 if scenario == "short_gap_braking" else 0.
  report = {}
  for side, delta in (("BEFORE", 0.), ("AFTER", .125)):
    rows = []
    for i in range(400):
      closing = .25 if launch else 1.
      lead = 1. - decel * .05 if i else 1.
      distance = gap if not i else gap - 1. + delta
      rows.append({"t": 100. + (i + 1) * .05, "x": float(i > 59) * 2., "v": lead + closing, "a": 0., "lead_v": lead,
                   "lead_tau": 1., "gap": distance, "closing": closing, "ttc": distance / closing, "fcw": False})
    report[side] = {"rows": rows, "summary": {"min_gap": distance, "min_ttc": distance / closing, "fcw": False}}
  return report


class TestRadarEvidence(unittest.TestCase):
  def setUp(self):
    temp = tempfile.TemporaryDirectory()
    self.addCleanup(temp.cleanup)
    root = Path(temp.name)
    self.output = root / "radar-evidence"
    self.enterContext(patch.dict(os.environ, RUNNER_TEMP=temp.name, GITHUB_STEP_SUMMARY=str(root / "step"),
                                 RUNNER_OS="Linux", RUNNER_ARCH="X64", GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1",
                                 GITHUB_SHA="a" * 40, SOURCE_SHA="b" * 40))
    self.enterContext(patch.object(subprocess, "check_output", return_value="a" * 40))
    self.reports = {name: encode(fixture(scenario)) for name, scenario in radar.REPORTS.items()}

  def test_two_fresh_runs(self):
    directories = []

    def write_reports(command, env, check):
      self.assertEqual(command[1:], ["tools/test_runner.py", "-j", "1", "-v", radar.TEST])
      self.assertTrue(check)
      root = Path(env["ACADOS_REPORT_DIR"])
      self.assertFalse(list(root.iterdir()))
      directories.append(root)
      for name, raw in self.reports.items():
        (root / name).write_bytes(raw)

    with patch.object(subprocess, "run", side_effect=write_reports):
      radar.main()
    self.assertEqual(len(set(directories)), 2)
    self.assertCountEqual([p.name for p in self.output.iterdir()], RADAR_FILES)
    manifest = json.loads((self.output / "manifest.json").read_bytes())
    self.assertEqual((manifest["checkout_sha"], manifest["source_sha"]), ("a" * 40, "b" * 40))
    for name, raw in self.reports.items():
      self.assertEqual((self.output / name).read_bytes(), raw)
      result = manifest["reports"][name]
      self.assertEqual(result["sha256"], hashlib.sha256(raw).hexdigest())
      self.assertEqual(result["min_gap_delta_m"], .125)
      if "launch" in name:
        self.assertEqual(result["min_ttc_delta_s"], .5)
        self.assertEqual(result["paired_closing_frames"], 0)
        self.assertIsNone(result["worst_paired_ttc_delta_s"])
      else:
        self.assertEqual(result["min_ttc_delta_s"], .125)
        self.assertEqual(result["worst_paired_ttc_delta_s"], 0.)

  def test_exact_set_and_size(self):
    def write_invalid(command, env, check):
      root = Path(env["ACADOS_REPORT_DIR"])
      for name in self.reports:
        (root / name).write_bytes(b"x")
      target = root / next(iter(self.reports))
      target.unlink()
      if case == "extra":
        target.write_bytes(b"x")
        (root / ".extra").touch()
      if case == "link":
        target.symlink_to(root / list(self.reports)[1])
      if case == "large":
        target.write_bytes(b"x" * (radar.MAX_BYTES + 1))

    for case in ("missing", "extra", "link", "large"):
      with self.subTest(case=case), patch.object(subprocess, "run", side_effect=write_invalid), self.assertRaises(ValueError):
        radar.run_once()

  def test_failures_leave_no_output(self):
    changed = self.reports.copy()
    changed[next(iter(changed))] += b" "
    with patch.object(radar, "run_once", side_effect=[self.reports, changed]), self.assertRaisesRegex(ValueError, "non-deterministic"):
      radar.main()
    with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, "test")), self.assertRaises(subprocess.CalledProcessError):
      radar.main()
    with patch.dict(os.environ, GITHUB_SHA="c" * 40), self.assertRaisesRegex(ValueError, "checkout"):
      radar.main()
    self.assertFalse(self.output.exists())

  def test_reject_malformed(self):
    scenario = "stopped_40mph"
    report = fixture(scenario)
    raw = encode(report)
    for invalid in (b"{", raw.replace(b'{"BEFORE":', b'{"BEFORE":null,"BEFORE":'), encode(fixture("short_gap_braking"))):
      with self.assertRaises(ValueError):
        radar.metrics(scenario, invalid)
    for key, value in (("t", 0.), ("gap", float("nan")), ("v", True), ("fcw", 0), ("closing", 0.), ("ttc", None), ("extra", 1.)):
      changed = fixture(scenario)
      changed["AFTER"]["rows"][35][key] = value
      with self.subTest(key=key), self.assertRaises(ValueError):
        radar.metrics(scenario, encode(changed))
    report["BEFORE"]["summary"]["min_gap"] = 0.
    with self.assertRaisesRegex(ValueError, "summary"):
      radar.metrics(scenario, encode(report))
    report["BEFORE"]["rows"].pop()
    with self.assertRaisesRegex(ValueError, "400"):
      radar.metrics(scenario, encode(report))
