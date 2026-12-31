"""Resolve WireGuard release tags to source commits and verified archive hashes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
from urllib.request import Request, urlopen

from tools.rivpilot.sync_wireguard_readme import COMMIT_SHA, HEX_SHA256, RELEASE_TAGS, UPSTREAM, archive_url


def parse_version_key(tag: str) -> tuple[int, ...]:
  if not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", tag):
    raise ValueError("Invalid numeric release tag")
  return tuple(int(part) for part in tag.removeprefix("v").split("."))


def latest_tag(binary: str, tags: list[str]) -> str:
  return max((tag for tag in tags if re.fullmatch(RELEASE_TAGS[binary], tag)), key=parse_version_key)


def api(project: str, path: str):
  request = Request(f"https://api.github.com/repos/WireGuard/{project}/{path}", headers={"Accept": "application/vnd.github+json"})
  if token := os.environ.get("GITHUB_TOKEN"):
    request.add_unredirected_header("Authorization", f"Bearer {token}")
  with urlopen(request, timeout=30) as response:
    return json.load(response)


def resolve_commit(binary: str, tag: str) -> str:
  archive_url(binary, tag)
  project = UPSTREAM[binary]
  target = api(project, f"git/ref/tags/{tag}")["object"]
  seen = set()
  while True:
    kind, sha = target["type"], target["sha"]
    if not re.fullmatch(COMMIT_SHA, sha) or sha in seen:
      raise ValueError("Invalid or repeated Git object ID in tag reference")
    if kind == "commit":
      return sha
    if kind != "tag":
      raise ValueError("Expected a Git commit or annotated tag")
    seen.add(sha)
    target = api(project, f"git/tags/{sha}")["object"]


def archive_checksum(url: str, commit: str) -> str:
  with tempfile.TemporaryFile() as source, urlopen(url, timeout=30) as response:
    shutil.copyfileobj(response, source)
    source.seek(0)
    digest = hashlib.file_digest(source, "sha256").hexdigest()
    source.seek(0)
    with tarfile.open(fileobj=source, mode="r:gz") as archive:
      if archive.pax_headers.get("comment") != commit:
        raise ValueError("Source archive does not identify the resolved Git commit")
    return digest


def source_outputs(binary: str, tag: str, commit: str, archive_sha: str) -> str:
  archive_url(binary, tag)
  if not re.fullmatch(COMMIT_SHA, commit) or not re.fullmatch(HEX_SHA256, archive_sha):
    raise ValueError("Invalid commit or archive SHA-256 in workflow output")
  prefix = "go" if binary == "wireguard-go" else "tools"
  return f"{prefix}_tag={tag}\n{prefix}_commit={commit}\n{prefix}_tar_sha={archive_sha}\n"


def resolve(binary: str, tag: str) -> str:
  if not tag:
    tags = api(UPSTREAM[binary], "tags?per_page=30")
    tag = latest_tag(binary, [entry["name"] for entry in tags])
  url = archive_url(binary, tag)
  commit = resolve_commit(binary, tag)
  return source_outputs(binary, tag, commit, archive_checksum(url, commit))


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--go-tag", default="")
  parser.add_argument("--tools-tag", default="")
  args = parser.parse_args()
  outputs = resolve("wireguard-go", args.go_tag) + resolve("wg", args.tools_tag)
  with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
    output.write(outputs)


if __name__ == "__main__":
  main()
