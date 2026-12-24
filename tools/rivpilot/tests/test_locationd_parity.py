import hashlib
from pathlib import Path
import tempfile
import unittest

from tools.rivpilot import locationd_parity as parity

SHA = "a" * 40
ATTEMPT = "123-1"
FILES = ("car.cpp", "car.h", "libcar.so", "pose.cpp", "pose.h", "libpose.so")
HASHES = {name: hashlib.sha256(name.encode()).hexdigest() for name in FILES}
FIRST = parity.report(SHA, ATTEMPT, "1", HASHES)
SECOND = parity.report(SHA, ATTEMPT, "999", HASHES)


class TestLocationdParity(unittest.TestCase):
  def test_match_and_single_file_drift(self):
    parity.compare(FIRST, SECOND, SHA, ATTEMPT)
    for name in FILES:
      with self.subTest(name=name), self.assertRaisesRegex(ValueError, f"digest mismatch: {name}"):
        parity.compare(FIRST, SECOND.replace(HASHES[name], "0" * 64), SHA, ATTEMPT)

  def test_provenance(self):
    for bad_sha in ("b" * 40, SHA[:8], SHA.upper(), ""):
      with self.subTest(sha=bad_sha), self.assertRaises(ValueError):
        parity.compare(FIRST.replace(SHA, bad_sha), SECOND.replace(SHA, bad_sha), SHA, ATTEMPT)
    with self.assertRaises(ValueError):
      parity.compare(FIRST, SECOND, SHA, "123-2")
    with self.assertRaises(ValueError):
      parity.compare(FIRST, FIRST, SHA, ATTEMPT)
    with self.assertRaises(ValueError):
      parity.compare(FIRST.replace(SHA, "abc"), SECOND.replace(SHA, "abc"), "abc", ATTEMPT)

  def test_reject_incomplete_or_ambiguous_reports(self):
    bad_reports = [
      "", "{}", "[]", "null", "malformed",
      parity.report(SHA, ATTEMPT, "999", {name: HASHES[name] for name in FILES[:-1]}),
      parity.report(SHA, ATTEMPT, "999", {**HASHES, "extra.h": "0" * 64}),
      SECOND.replace('"car.h":', '"car.h": "duplicate", "car.h":'),
      *(SECOND.replace(HASHES["car.h"], bad) for bad in ("", "0" * 63, "1" * 65, "g" * 64, "A" * 64)),
    ]
    for raw in bad_reports:
      with self.subTest(raw=raw), self.assertRaises(ValueError):
        parity.compare(FIRST, raw, SHA, ATTEMPT)

  def test_inventory_and_architecture(self):
    with tempfile.TemporaryDirectory() as tmp:
      directory = Path(tmp)
      arm = b"\x7fELF\x02\x01" + bytes(10) + b"\x03\x00\xb7\x00"
      for name in FILES:
        (directory / name).write_bytes(arm if name.endswith(".so") else name.encode())
      (directory / "car.os").touch()
      measured = parity.measure(directory)
      self.assertEqual(set(measured), set(FILES))
      self.assertEqual(measured["libpose.so"], hashlib.sha256(arm).hexdigest())
      self.assertEqual(measured["car.h"], HASHES["car.h"])
      extra = directory / "extra.cpp"
      extra.touch()
      with self.assertRaises(ValueError):
        parity.measure(directory)
      extra.unlink()
      lib = directory / "libpose.so"
      for data in (b"", b"not ELF", arm[:-2] + b"\x3e\x00", arm[:16] + b"\x02" + arm[17:]):
        lib.write_bytes(data)
        with self.assertRaises(ValueError):
          parity.measure(directory)
      lib.unlink()
      with self.assertRaises(ValueError):
        parity.measure(directory)
      lib.symlink_to("libcar.so")
      with self.assertRaises(ValueError):
        parity.measure(directory)
