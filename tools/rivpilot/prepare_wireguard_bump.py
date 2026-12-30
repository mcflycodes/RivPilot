"""Prepare the scoped Git changes and pull request text for a WireGuard bump."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil

from tools.rivpilot.sync_wireguard_readme import BUNDLE, COMMIT_SHA, HEX_SHA256, UPSTREAM, Provenance, archive_url, read_provenance, sync_readme

LICENSES = ("licenses/LICENSE.wireguard-go-MIT.txt", "licenses/COPYING.wireguard-tools-GPLv2.txt")
BUILT_FILES = (*UPSTREAM, "SHA256SUMS", "BUILD-INFO.txt", *LICENSES)
PREFIXES = {"wireguard-go": "GO_WG", "wg": "TOOLS"}


def script_pins(provenance: dict[str, Provenance]) -> dict[str, str]:
  return {
    f"{PREFIXES[binary]}_{field}": value
    for binary, source in provenance.items()
    for field, value in (("TAG", source.tag), ("COMMIT", source.commit), ("SHA256", source.archive_sha))
  }


def default_pattern(variable: str) -> str:
  return rf'^{variable}="\$\{{{variable}:-([^"\n]+)\}}"$'


def bump_branch(provenance: dict[str, Provenance]) -> str:
  tags = [provenance[binary].tag for binary in UPSTREAM]
  for binary, tag in zip(UPSTREAM, tags, strict=True):
    archive_url(binary, tag)
  return f"chore/wireguard-bump-{'-'.join(tags)}"


def pull_request_body(previous: dict[str, Provenance], current: dict[str, Provenance]) -> str:
  lines = ["Update the static AArch64 WireGuard userspace bundle from the official source archives.", "",
           "| Binary | Provenance | Previous | Updated |", "| --- | --- | --- | --- |"]
  for binary in UPSTREAM:
    old, new = previous[binary], current[binary]
    for source in (old, new):
      archive_url(binary, source.tag)
      if not re.fullmatch(COMMIT_SHA, source.commit) or any(
        not re.fullmatch(HEX_SHA256, digest) for digest in (source.archive_sha, source.binary_sha)
      ):
        raise ValueError("Invalid WireGuard provenance in pull request body")
    for label, old_value, new_value in (("Tag", old.tag, new.tag), ("Commit", old.commit, new.commit),
                                       ("Source archive SHA-256", old.archive_sha, new.archive_sha),
                                       ("Binary SHA-256", old.binary_sha, new.binary_sha)):
      lines.append(f"| `{binary}` | {label} | `{old_value}` | `{new_value}` |")
  lines += ["", "Bundle checksums, ELF checks, and packaging tests passed in the maintainer workflow.",
            "Review the changes and run the required pull request checks before merging.", ""]
  return "\n".join(lines)


def prepare_bump(built: Path, bundle: Path, branch_file: Path, body_file: Path) -> None:
  entries = list(built.rglob("*"))
  if any(path.is_symlink() for path in entries) or {path.relative_to(built).as_posix() for path in entries if path.is_file()} != set(BUILT_FILES):
    raise ValueError("Unexpected files in the built WireGuard bundle")

  previous = read_provenance(bundle)
  current = read_provenance(built)
  for binary, source in current.items():
    with (built / binary).open("rb") as binary_file:
      if hashlib.file_digest(binary_file, "sha256").hexdigest() != source.binary_sha:
        raise ValueError(f"Built WireGuard checksum mismatch for {binary}")

  script = bundle / "build-wireguard.sh"
  contents = script.read_text()
  for name, value in script_pins(current).items():
    replacement = f'{name}="${{{name}:-{value}}}"'
    contents, replaced = re.subn(default_pattern(name), replacement, contents, flags=re.MULTILINE)
    if replaced != 1:
      raise ValueError(f"Expected one default for {name}")

  branch = bump_branch(current)
  body = pull_request_body(previous, current)
  for name in BUILT_FILES:
    destination = bundle / name
    shutil.copyfile(built / name, destination)
    destination.chmod(0o755 if name in UPSTREAM else 0o644)
  script.write_text(contents)
  sync_readme(bundle, bundle / "README.md")
  branch_file.write_text(f"{branch}\n")
  body_file.write_text(body)


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--built", type=Path, required=True)
  parser.add_argument("--branch-file", type=Path, required=True)
  parser.add_argument("--body-file", type=Path, required=True)
  args = parser.parse_args()
  prepare_bump(args.built, BUNDLE, args.branch_file, args.body_file)


if __name__ == "__main__":
  main()
