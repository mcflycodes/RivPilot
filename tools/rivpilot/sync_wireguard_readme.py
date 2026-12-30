"""Keep the WireGuard bundle README's provenance block in sync."""
import argparse
from dataclasses import dataclass
from pathlib import Path
import re

BUNDLE = Path("third_party/wireguard")
UPSTREAM = {"wireguard-go": "wireguard-go", "wg": "wireguard-tools"}
SECTIONS = {"wireguard-go": "wireguard-go", "wg (wireguard-tools)": "wg"}
RELEASE_TAGS = {"wireguard-go": r"0\.0\.[0-9]{8}", "wg": r"v1\.0\.[0-9]{8}"}
HEX_SHA256 = r"[0-9a-f]{64}"
COMMIT_SHA = r"[0-9a-f]{40}"
BEGIN = b"<!-- BEGIN WIREGUARD PROVENANCE -->"
END = b"<!-- END WIREGUARD PROVENANCE -->"


@dataclass(frozen=True)
class Provenance:
  tag: str
  commit: str
  archive_sha: str
  binary_sha: str


def archive_url(binary: str, tag: str) -> str:
  if not re.fullmatch(RELEASE_TAGS[binary], tag):
    raise ValueError(f"Invalid release tag for {binary}")
  return f"https://codeload.github.com/WireGuard/{UPSTREAM[binary]}/tar.gz/refs/tags/{tag}"


def read_checksums(bundle: Path) -> dict[str, str]:
  hashes = {}
  for line in (bundle / "SHA256SUMS").read_text().splitlines():
    match = re.fullmatch(rf"({HEX_SHA256})  (wireguard-go|wg)", line)
    if match is None or match[2] in hashes:
      raise ValueError("Invalid or duplicate SHA256SUMS entry")
    hashes[match[2]] = match[1]
  if hashes.keys() != UPSTREAM.keys():
    raise ValueError("SHA256SUMS must list both WireGuard binaries")
  return hashes


def read_provenance(bundle: Path) -> dict[str, Provenance]:
  hashes = read_checksums(bundle)
  sections: dict[str, dict[str, str]] = {}
  current = None
  for line in (bundle / "BUILD-INFO.txt").read_text().splitlines():
    if line in SECTIONS:
      current = SECTIONS[line]
      if current in sections:
        raise ValueError("Duplicate binary section in BUILD-INFO.txt")
      sections[current] = {}
    elif current and line.startswith("  "):
      label, separator, value = line.strip().partition(": ")
      if not separator or label in sections[current]:
        raise ValueError("Invalid or duplicate field in BUILD-INFO.txt")
      sections[current][label] = value
    else:
      current = None

  provenance = {}
  for binary in UPSTREAM:
    fields = sections.get(binary, {})
    tag = fields.get("Source tag", "")
    commit = fields.get("Source commit", "")
    archive_sha = fields.get("Source archive sha256", "")
    binary_sha = hashes[binary]
    if fields.get("Source archive URL") != archive_url(binary, tag):
      raise ValueError(f"Invalid source archive URL for {binary}")
    if not re.fullmatch(COMMIT_SHA, commit) or not re.fullmatch(HEX_SHA256, archive_sha):
      raise ValueError(f"Invalid source commit or archive checksum for {binary}")
    if fields.get("Binary sha256") != binary_sha:
      raise ValueError(f"BUILD-INFO.txt and SHA256SUMS disagree for {binary}")
    provenance[binary] = Provenance(tag, commit, archive_sha, binary_sha)
  return provenance


def render_provenance(provenance: dict[str, Provenance]) -> str:
  lines = [
    "| Binary | Upstream tag | Source commit | Binary SHA-256 | Source archive SHA-256 |",
    "| --- | --- | --- | --- | --- |",
  ]
  for binary in UPSTREAM:
    source = provenance[binary]
    linked_tag = f"[`{source.tag}`]({archive_url(binary, source.tag)})"
    lines.append(f"| `{binary}` | {linked_tag} | `{source.commit}` | `{source.binary_sha}` | `{source.archive_sha}` |")
  return "\n".join(lines)


def sync_readme(bundle: Path, readme: Path) -> bool:
  original = readme.read_bytes()
  start = re.search(rb"^" + re.escape(BEGIN) + rb"(\r?\n)", original, re.MULTILINE)
  end = re.search(rb"^" + re.escape(END) + rb"\r?$", original, re.MULTILINE)
  if start is None or end is None or start.end() > end.start() or original.count(BEGIN) != 1 or original.count(END) != 1:
    raise ValueError("Expected one ordered pair of WireGuard provenance markers")
  newline = start[1]
  block = render_provenance(read_provenance(bundle)).encode().replace(b"\n", newline)
  updated = original[:start.end()] + block + newline + original[end.start():]
  if original == updated:
    return False
  readme.write_bytes(updated)
  return True


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--bundle", type=Path, default=BUNDLE)
  parser.add_argument("--readme", type=Path, default=BUNDLE / "README.md")
  args = parser.parse_args()
  sync_readme(args.bundle, args.readme)


if __name__ == "__main__":
  main()
