"""Check the integrity and passive packaging of the vendored WireGuard tools."""
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import sys
import unittest

REPO = Path(__file__).resolve().parents[3]
assert (REPO / "tools" / "rivpilot").is_dir()

BUNDLE_PATH = Path("third_party/wireguard")
BUNDLE = REPO / BUNDLE_PATH
BINARIES = {
  "wireguard-go": (3145852, "83c61aeccd82e6fc87c7efa004ecd615d9c5342600ea02e18b8973e8c649af1f"),
  "wg": (375200, "80031dfdf7caa8e2bb188246ee4e4670c00362824c61c287c76e76eb60533c42"),
}
MIT_LICENSE = "licenses/LICENSE.wireguard-go-MIT.txt"
GPL_LICENSE = "licenses/COPYING.wireguard-tools-GPLv2.txt"
EXPECTED_FILES = sorted([*BINARIES, MIT_LICENSE, GPL_LICENSE, "SHA256SUMS", "BUILD-INFO.txt", "build-wireguard.sh", "README.md"])
IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

ELF_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
PROGRAM_HEADER = struct.Struct("<IIQQQQQQ")
EM_AARCH64 = 183
PT_INTERP = 3


class TestWireGuardBinaries(unittest.TestCase):
  def test_bundle_file_set(self):
    self.assertFalse(any(path.is_symlink() for path in BUNDLE.rglob("*")))
    self.assertEqual(sorted(path.relative_to(BUNDLE).as_posix() for path in BUNDLE.rglob("*") if path.is_file()), EXPECTED_FILES)

  def test_binaries_are_static_aarch64_elf(self):
    for name, (size, _) in BINARIES.items():
      with self.subTest(binary=name):
        path = BUNDLE / name
        data = path.read_bytes()
        self.assertEqual(len(data), size)
        self.assertTrue(data.startswith(b"\x7fELF"))
        self.assertNotIn(b"git-lfs", data[:128])
        self.assertTrue(path.stat().st_mode & 0o111)

        ident, e_type, e_machine, _, _, e_phoff, _, _, _, e_phentsize, e_phnum, _, _, _ = ELF_HEADER.unpack_from(data)
        self.assertEqual(ident[4], 2)  # EI_CLASS: ELF64
        self.assertEqual(ident[5], 1)  # EI_DATA: little-endian
        self.assertIn(e_type, (2, 3))  # executable or position-independent executable
        self.assertEqual(e_machine, EM_AARCH64)
        self.assertEqual(e_phentsize, PROGRAM_HEADER.size)
        self.assertGreater(e_phnum, 0)
        for index in range(e_phnum):
          p_type, *_ = PROGRAM_HEADER.unpack_from(data, e_phoff + index * e_phentsize)
          self.assertNotEqual(p_type, PT_INTERP)

  def test_binary_checksums(self):
    sums = (BUNDLE / "SHA256SUMS").read_text()
    build_info = (BUNDLE / "BUILD-INFO.txt").read_text()
    self.assertEqual(sums, "".join(f"{digest}  {name}\n" for name, (_, digest) in BINARIES.items()))
    for name, (_, digest) in BINARIES.items():
      with self.subTest(binary=name):
        self.assertEqual(hashlib.sha256((BUNDLE / name).read_bytes()).hexdigest(), digest)
        self.assertIn(digest, build_info)
    subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=BUNDLE, check=True, capture_output=True)

  def test_licenses(self):
    mit_text = (BUNDLE / MIT_LICENSE).read_text()
    self.assertTrue("MIT License" in mit_text or "Permission is hereby granted" in mit_text)
    gpl_text = (BUNDLE / GPL_LICENSE).read_text()
    self.assertIn("GNU GENERAL PUBLIC LICENSE", gpl_text)
    self.assertIn("Version 2", gpl_text)

  def test_maintainer_script_pins_and_syntax(self):
    script = BUNDLE / "build-wireguard.sh"
    contents = script.read_text()
    build_info = (BUNDLE / "BUILD-INFO.txt").read_text()
    pins = {
      "GO_WG_TAG": "0.0.20250522",
      "GO_WG_SHA256": "70d0448d289a691978920f615c687864c3d7b0379d6f974e4f3590487dff35f7",
      "TOOLS_TAG": "v1.0.20260223",
      "TOOLS_SHA256": "859f8af03702db5e5c43f8ece77f5ebef40a2f4627c3e03997a031d4940ea9bc",
    }
    for variable, value in pins.items():
      with self.subTest(pin=variable):
        self.assertIn(f'{variable}="{value}"', contents.splitlines())
        self.assertIn(value, build_info)
    self.assertNotIn("/usr/", contents)
    self.assertNotIn("/etc/", contents)
    body = "\n".join(line for line in contents.splitlines() if not line.lstrip().startswith("#"))
    self.assertNotIn("wg-quick", body)
    subprocess.run(["bash", "-n", str(script)], check=True)

  def test_no_build_or_runtime_wiring(self):
    paths = [
      REPO / "openpilot/system/manager/process_config.py",
      REPO / "openpilot/system/manager/manager.py",
      REPO / "launch_chffrplus.sh",
      REPO / "launch_openpilot.sh",
      REPO / "SConstruct",
      REPO / "tools/rivpilot/build-trial-arm.sh",
      REPO / "tools/release/build_release.sh",
    ]
    workflows = sorted(path for path in (REPO / ".github/workflows").iterdir() if path.is_file())
    self.assertTrue(workflows)
    for path in paths + workflows:
      with self.subTest(path=path.relative_to(REPO)):
        self.assertTrue(path.is_file())
        contents = path.read_text()
        for term in (BUNDLE_PATH.as_posix(), "build-wireguard.sh", "wireguard-go"):
          self.assertFalse(term in contents, f"Unexpected reference to {term}")

  @unittest.skipUnless((REPO / ".git").exists(), "requires a Git checkout")
  def test_index_contains_full_executable_blobs(self):
    for name, (size, _) in BINARIES.items():
      with self.subTest(binary=name):
        path = (BUNDLE_PATH / name).as_posix()
        entry = subprocess.check_output(["git", "ls-files", "-s", "--", path], cwd=REPO, text=True)
        mode, blob, stage, indexed_path = entry.split()
        self.assertEqual((mode, stage, indexed_path), ("100755", "0", path))
        blob_size = subprocess.check_output(["git", "cat-file", "-s", blob], cwd=REPO, text=True)
        self.assertEqual(int(blob_size), size)

  @unittest.skipUnless((REPO / ".git").exists(), "requires a Git checkout")
  def test_release_file_list_includes_bundle(self):
    release_files = subprocess.check_output([sys.executable, "tools/release/release_files.py"], cwd=REPO)
    paths = set(release_files.split(b"\0"))
    for name in EXPECTED_FILES:
      with self.subTest(file=name):
        self.assertIn((BUNDLE_PATH / name).as_posix().encode(), paths)

  def test_text_contains_no_private_material(self):
    for name in EXPECTED_FILES:
      if name in BINARIES:
        continue
      with self.subTest(file=name):
        contents = (BUNDLE / name).read_text()
        self.assertFalse(bool(IPV4.search(contents)), "Unexpected IPv4 literal")
        self.assertFalse("/home/" in contents, "Unexpected local path")
        self.assertFalse("PRIVATE KEY" in contents, "Unexpected key material")


if __name__ == "__main__":
  unittest.main()
