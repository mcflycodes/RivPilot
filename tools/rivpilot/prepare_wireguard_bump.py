"""Prepare a WireGuard bundle and describe its scoped bump branch."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess

from tools.rivpilot.repository import resolve_repo
from tools.rivpilot.sync_wireguard_readme import (
  BUNDLE, COMMIT_SHA, HEX_SHA256, UPSTREAM, Provenance, archive_url, read_provenance, render_provenance, sync_readme,
)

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
  return f"chore-wireguard-bump-{'-'.join(tags)}"


def staged_bump_branch(repo: Path) -> str:
  paths = subprocess.check_output(["git", "diff", "--cached", "--name-only", "--no-renames", "-z"], cwd=repo)
  staged = set(paths.split(b"\0")) - {b""}
  if not staged:
    return ""
  allowed = {(BUNDLE / name).as_posix().encode() for name in (*BUILT_FILES, "build-wireguard.sh", "README.md")}
  if not staged <= allowed:
    raise ValueError("Only the eight WireGuard bundle files may be staged for a bump")
  return bump_branch(read_provenance(repo / BUNDLE))


def bump_summary(current: dict[str, Provenance]) -> str:
  branch = bump_branch(current)
  for binary in UPSTREAM:
    source = current[binary]
    if not re.fullmatch(COMMIT_SHA, source.commit) or any(
      not re.fullmatch(HEX_SHA256, digest) for digest in (source.archive_sha, source.binary_sha)
    ):
      raise ValueError("Invalid WireGuard provenance in bump summary")
  compare = f"https://github.com/{resolve_repo()}/compare/main...{branch}?expand=1"
  return "\n".join((
    "### WireGuard bundle ready for review",
    "",
    f"Pushed branch `{branch}`.",
    "",
    f"[Open a pull request against main]({compare}) as a signed-in maintainer.",
    "",
    render_provenance(current),
  ))


def prepare_bump(built: Path, bundle: Path) -> None:
  entries = list(built.rglob("*"))
  if any(path.is_symlink() for path in entries) or {path.relative_to(built).as_posix() for path in entries if path.is_file()} != set(BUILT_FILES):
    raise ValueError("Unexpected files in the built WireGuard bundle")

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

  for name in BUILT_FILES:
    destination = bundle / name
    shutil.copyfile(built / name, destination)
    destination.chmod(0o755 if name in UPSTREAM else 0o644)
  script.write_text(contents)
  sync_readme(bundle, bundle / "README.md")


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  commands = parser.add_subparsers(dest="command", required=True)
  prepare = commands.add_parser("prepare", help="Copy verified bundle files into the checkout")
  prepare.add_argument("--built", type=Path, required=True)
  commands.add_parser("staged-branch", help="Print the branch for a scoped staged bump, if one exists")
  commands.add_parser("summary", help="Print the pushed branch, compare link, and provenance")
  args = parser.parse_args()
  if args.command == "prepare":
    prepare_bump(args.built, BUNDLE)
  elif args.command == "staged-branch":
    if branch := staged_bump_branch(Path.cwd()):
      print(branch)
  else:
    print(bump_summary(read_provenance(BUNDLE)))


if __name__ == "__main__":
  main()
