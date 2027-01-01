"""Check the integrity and passive packaging of the vendored WireGuard tools."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.rivpilot import prepare_wireguard_bump as bump
from tools.rivpilot import resolve_wireguard_upstream as upstream
from tools.rivpilot import sync_wireguard_readme as provenance
from tools.rivpilot.tests.package import git

REPO = Path(__file__).resolve().parents[3]
assert (REPO / "tools" / "rivpilot").is_dir()

BUNDLE_PATH = Path("third_party/wireguard")
BUNDLE = REPO / BUNDLE_PATH
BINARIES = ("wireguard-go", "wg")
MIT_LICENSE = "licenses/LICENSE.wireguard-go-MIT.txt"
GPL_LICENSE = "licenses/COPYING.wireguard-tools-GPLv2.txt"
EXPECTED_FILES = sorted([*BINARIES, MIT_LICENSE, GPL_LICENSE, "SHA256SUMS", "BUILD-INFO.txt", "build-wireguard.sh", "README.md"])
OWNER_GUIDE = REPO / "docs/WIREGUARD.md"
BUMP_WORKFLOW = REPO / ".github/workflows/wireguard-bump.yml"
IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
KEY_VALUE = re.compile(r"^\s*(?:PrivateKey|PublicKey)\s*=\s*[A-Za-z0-9+/]{43}=$", re.MULTILINE)

ELF_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
PROGRAM_HEADER = struct.Struct("<IIQQQQQQ")
EM_AARCH64 = 183
PT_INTERP = 3


def write_fixture(bundle: Path) -> dict[str, provenance.Provenance]:
  (bundle / "licenses").mkdir(parents=True)
  for name in (MIT_LICENSE, GPL_LICENSE):
    (bundle / name).write_bytes((BUNDLE / name).read_bytes())
  facts = {}
  sections = []
  checksums = []
  for heading, binary in provenance.SECTIONS.items():
    data = binary.encode()
    (bundle / binary).write_bytes(data)
    tag = {"wireguard-go": "0.0.20300101", "wg": "v1.0.20300102"}[binary]
    digest = hashlib.sha256(data).hexdigest()
    source = provenance.Provenance(tag, "a" * 40, "b" * 64, digest)
    facts[binary] = source
    sections.append("\n".join((
      heading,
      f"  Source tag: {source.tag}",
      f"  Source commit: {source.commit}",
      f"  Source archive URL: {provenance.archive_url(binary, source.tag)}",
      f"  Source archive sha256: {source.archive_sha}",
      f"  Binary sha256: {source.binary_sha}",
      "",
    )))
    checksums.append(f"{digest}  {binary}\n")
  (bundle / "BUILD-INFO.txt").write_text("\n".join(sections))
  (bundle / "SHA256SUMS").write_text("".join(checksums))
  return facts


class TestWireGuardBinaries(unittest.TestCase):
  def test_bundle_file_set(self):
    self.assertFalse(any(path.is_symlink() for path in BUNDLE.rglob("*")))
    self.assertEqual(sorted(path.relative_to(BUNDLE).as_posix() for path in BUNDLE.rglob("*") if path.is_file()), EXPECTED_FILES)

  def test_binaries_are_static_aarch64_elf(self):
    for name in BINARIES:
      with self.subTest(binary=name):
        path = BUNDLE / name
        data = path.read_bytes()
        self.assertGreater(len(data), 100_000)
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
    checksums = provenance.read_checksums(BUNDLE)
    build_info = provenance.read_provenance(BUNDLE)
    self.assertEqual(set(checksums), set(BINARIES))
    for name in BINARIES:
      with self.subTest(binary=name):
        self.assertEqual(hashlib.sha256((BUNDLE / name).read_bytes()).hexdigest(), checksums[name])
        self.assertEqual(build_info[name].binary_sha, checksums[name])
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
    pins = bump.script_pins(provenance.read_provenance(BUNDLE))
    for variable, value in pins.items():
      with self.subTest(pin=variable):
        self.assertEqual(re.findall(bump.default_pattern(variable), contents, re.MULTILINE), [value])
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
    workflows = sorted(path for path in BUMP_WORKFLOW.parent.iterdir() if path.is_file() and path != BUMP_WORKFLOW)
    self.assertTrue(workflows)
    for path in paths + workflows:
      with self.subTest(path=path.relative_to(REPO)):
        self.assertTrue(path.is_file())
        contents = path.read_text()
        for term in (BUNDLE_PATH.as_posix(), "build-wireguard.sh", "wireguard-go"):
          self.assertFalse(term in contents, f"Unexpected reference to {term}")

  def test_only_manual_bump_workflow_may_build_wireguard(self):
    workflow = BUMP_WORKFLOW.read_text()
    trigger_block = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    self.assertEqual(re.findall(r"^  ([\w_]+):", trigger_block, re.MULTILINE), ["workflow_dispatch"])
    guard = "(github.repository == 'mcflycodes/RivPilot' || github.repository == 'RivPilot/RivPilot')"
    self.assertIn(f"    if: {guard}\n", workflow)
    self.assertIn(f"    if: {guard} && github.ref == 'refs/heads/main' && needs.build.outputs.changed == 'true'\n", workflow)
    self.assertIn("bash third_party/wireguard/build-wireguard.sh", workflow)
    self.assertNotIn("pr create", workflow)
    self.assertNotIn("pull-requests: write", workflow)
    self.assertEqual(re.findall(r"^.*\$\{\{\s*inputs\..*$", workflow, re.MULTILINE), [
      "          WG_GO_INPUT_TAG: ${{ inputs.wireguard_go_tag }}",
      "          WG_TOOLS_INPUT_TAG: ${{ inputs.wireguard_tools_tag }}",
    ])

  @unittest.skipUnless((REPO / ".git").exists(), "requires a Git checkout")
  def test_index_contains_full_executable_blobs(self):
    for name in BINARIES:
      with self.subTest(binary=name):
        path = (BUNDLE_PATH / name).as_posix()
        entry = subprocess.check_output(["git", "ls-files", "-s", "--", path], cwd=REPO, text=True)
        mode, blob, stage, indexed_path = entry.split()
        self.assertEqual((mode, stage, indexed_path), ("100755", "0", path))
        blob_size = subprocess.check_output(["git", "cat-file", "-s", blob], cwd=REPO, text=True)
        self.assertEqual(int(blob_size), (BUNDLE / name).stat().st_size)

  @unittest.skipUnless((REPO / ".git").exists(), "requires a Git checkout")
  def test_release_file_list_includes_bundle(self):
    release_files = subprocess.check_output([sys.executable, "tools/release/release_files.py"], cwd=REPO)
    paths = set(release_files.split(b"\0"))
    for name in EXPECTED_FILES:
      with self.subTest(file=name):
        self.assertIn((BUNDLE_PATH / name).as_posix().encode(), paths)

  def test_text_contains_no_private_material(self):
    text_paths = [BUNDLE / name for name in EXPECTED_FILES if name not in BINARIES]
    for path in [*text_paths, OWNER_GUIDE, REPO / "docs/RELEASING.md", BUMP_WORKFLOW]:
      with self.subTest(file=path.relative_to(REPO)):
        contents = path.read_text()
        self.assertFalse(bool(IPV4.search(contents)), "Unexpected IPv4 literal")
        self.assertFalse("/" + "home/" in contents, "Unexpected local path")
        self.assertFalse(any("m-" + name in contents for name in ("comma", "nas01", "ai")), "Unexpected private hostname")
        self.assertFalse("PRIVATE KEY" in contents or bool(KEY_VALUE.search(contents)), "Unexpected key material")


class TestWireGuardProvenance(unittest.TestCase):
  def test_sync_preserves_surrounding_bytes_and_is_idempotent(self):
    with tempfile.TemporaryDirectory() as directory:
      bundle = Path(directory)
      values = write_fixture(bundle)
      readme = bundle / "README.md"
      start = b"# Unchanged heading\r\n\r\n" + provenance.BEGIN + b"\r\n"
      end = provenance.END + b"\r\n\r\nOriginal prose stays.\r\n"
      readme.write_bytes(start + b"Old block\r\n" + end)
      self.assertTrue(provenance.sync_readme(bundle, readme))
      updated = readme.read_bytes()
      self.assertTrue(updated.startswith(start))
      self.assertTrue(updated.endswith(end))
      self.assertNotIn(b"Old block", updated)
      for source in values.values():
        for field in (source.tag, source.commit, source.archive_sha, source.binary_sha):
          self.assertIn(field.encode(), updated[len(start):-len(end)])
      self.assertFalse(provenance.sync_readme(bundle, readme))
      self.assertEqual(readme.read_bytes(), updated)

  def test_vendored_readme_block_matches_bundle(self):
    with tempfile.TemporaryDirectory() as directory:
      readme = Path(directory) / "README.md"
      readme.write_bytes((BUNDLE / "README.md").read_bytes())
      self.assertFalse(provenance.sync_readme(BUNDLE, readme))

  def test_rejects_duplicate_checksums_and_inconsistent_provenance(self):
    with tempfile.TemporaryDirectory() as directory:
      bundle = Path(directory)
      write_fixture(bundle)
      sums = bundle / "SHA256SUMS"
      original = sums.read_text()
      sums.write_text(original + original.splitlines()[0] + "\n")
      with self.assertRaises(ValueError):
        provenance.read_checksums(bundle)
      sums.write_text("0" * 64 + original[64:])
      with self.assertRaises(ValueError):
        provenance.read_provenance(bundle)

  def test_prepare_a_bump_without_editing_tests_or_other_files(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      bundle = root / "target"
      shutil.copytree(BUNDLE, bundle)
      built = root / "built"
      sources = write_fixture(built)
      bump.prepare_bump(built, bundle)
      self.assertEqual(provenance.read_provenance(bundle), sources)
      for variable, value in bump.script_pins(sources).items():
        self.assertEqual(re.findall(bump.default_pattern(variable), (bundle / "build-wireguard.sh").read_text(), re.MULTILINE), [value])
      self.assertFalse(provenance.sync_readme(bundle, bundle / "README.md"))
      self.assertEqual(sorted(path.relative_to(bundle).as_posix() for path in bundle.rglob("*") if path.is_file()), EXPECTED_FILES)

  def test_staged_branch_is_empty_when_the_bundle_is_current(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      repo = root / "repo"
      bundle = repo / BUNDLE_PATH
      shutil.copytree(BUNDLE, bundle)
      built = root / "built"
      sources = write_fixture(built)
      git(repo, "init", "-q")
      git(repo, "add", "--", BUNDLE_PATH.as_posix())
      git(repo, "commit", "-qm", "Initial bundle")

      bump.prepare_bump(built, bundle)
      git(repo, "add", "--", BUNDLE_PATH.as_posix())
      self.assertEqual(bump.staged_bump_branch(repo), bump.bump_branch(sources))
      git(repo, "commit", "-qm", "Update bundle")

      bump.prepare_bump(built, bundle)
      git(repo, "add", "--", BUNDLE_PATH.as_posix())
      self.assertEqual(bump.staged_bump_branch(repo), "")

  def test_staged_branch_rejects_unrelated_and_npz_paths(self):
    for name in ("unrelated.txt", "third_party/wireguard/unrelated.npz"):
      with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
        repo = Path(directory)
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Unexpected change")
        git(repo, "init", "-q")
        git(repo, "add", "--", name)
        with self.assertRaisesRegex(ValueError, "Only the eight WireGuard bundle files"):
          bump.staged_bump_branch(repo)

  def test_bump_summary_contains_compare_link_and_provenance(self):
    with tempfile.TemporaryDirectory() as directory:
      sources = write_fixture(Path(directory))
    branch = "chore-wireguard-bump-0.0.20300101-v1.0.20300102"
    self.assertEqual(bump.bump_branch(sources), branch)
    for repo in (None, "mcflycodes/RivPilot", "RivPilot/RivPilot"):
      with self.subTest(repo=repo), patch.dict(os.environ):
        if repo is None:
          os.environ.pop("GITHUB_REPOSITORY", None)
        else:
          os.environ["GITHUB_REPOSITORY"] = repo
        summary = bump.bump_summary(sources)
        self.assertIn(f"Pushed branch `{branch}`.", summary)
        self.assertIn(f"https://github.com/{repo or 'mcflycodes/RivPilot'}/compare/main...{branch}?expand=1", summary)
        for source in sources.values():
          for field in (source.tag, source.commit, source.archive_sha, source.binary_sha):
            self.assertIn(field, summary)

  def test_branch_and_summary_reject_injected_metadata(self):
    original = provenance.read_provenance(BUNDLE)
    source = original["wireguard-go"]
    for tag in ("0.0.20300101\nother=value", "0.0.20300101/side-branch", "`injection`"):
      with self.subTest(tag=tag):
        injected = {**original, "wireguard-go": provenance.Provenance(tag, source.commit, source.archive_sha, source.binary_sha)}
        with self.assertRaises(ValueError):
          bump.bump_branch(injected)
        with self.assertRaises(ValueError):
          bump.bump_summary(injected)
    injected = {**original, "wireguard-go": provenance.Provenance(source.tag, source.commit, "| another row |", source.binary_sha)}
    with self.assertRaises(ValueError):
      bump.bump_summary(injected)


class TestWireGuardUpstream(unittest.TestCase):
  def test_latest_tag_uses_numeric_version_order_and_release_filter(self):
    self.assertGreater(upstream.parse_version_key("v1.10.2"), upstream.parse_version_key("v1.2.10"))
    self.assertEqual(upstream.latest_tag("wireguard-go", ["0.0.20250522", "main", "0.0.20251201", "0.0.20261231-rc1"]), "0.0.20251201")
    self.assertEqual(upstream.latest_tag("wg", ["v1.0.20250301", "v1.0.20260223", "v1.1.20261201"]), "v1.0.20260223")

  def test_tag_peeling_records_the_commit(self):
    tag, middle, commit = "a" * 40, "b" * 40, "c" * 40
    with patch.object(upstream, "api", side_effect=[{"object": {"type": "tag", "sha": tag}},
                                                   {"object": {"type": "tag", "sha": middle}},
                                                   {"object": {"type": "commit", "sha": commit}}]) as api:
      self.assertEqual(upstream.resolve_commit("wg", "v1.0.20300102"), commit)
      self.assertEqual([args.args[1] for args in api.call_args_list], ["git/ref/tags/v1.0.20300102", f"git/tags/{tag}", f"git/tags/{middle}"])
    with patch.object(upstream, "api", return_value={"object": {"type": "commit", "sha": commit}}):
      self.assertEqual(upstream.resolve_commit("wireguard-go", "0.0.20300101"), commit)

  def test_output_validation_rejects_newlines_and_bad_hashes(self):
    tag, commit, digest = "0.0.20300101", "a" * 40, "b" * 64
    self.assertEqual(upstream.source_outputs("wireguard-go", tag, commit, digest).splitlines(),
                     [f"go_tag={tag}", f"go_commit={commit}", f"go_tar_sha={digest}"])
    for values in ((f"{tag}\nextra=oops", commit, digest), (tag, commit + "\n", digest), (tag, commit, "x" * 64), (tag, "a" * 39, digest)):
      with self.subTest(values=values), self.assertRaises(ValueError):
        upstream.source_outputs("wireguard-go", *values)


if __name__ == "__main__":
  unittest.main()
