"""What the software screens say about the installed build.

updated.py writes these params too, but only where its git commands work: on a package without Git metadata it never gets
that far. manager.py writes them first on every boot in updated.py's format, using the branch it reports in GitBranch.
"""
import datetime
import json
from pathlib import Path

from openpilot.common.markdown import parse_markdown
from openpilot.system.ui.lib.rivpilot_brand import PRODUCT


def commit_day(git_commit_date: str) -> str:
  """'Dec 30' from the git_commit_date of the build metadata, '1798270851 2026-12-26 00:40:51 -0700' in single quotes."""
  try:
    return datetime.datetime.fromtimestamp(int(git_commit_date.strip("'").split()[0])).strftime("%b %d")
  except (ValueError, IndexError, OverflowError, OSError):
    return "unknown date"


def installed_description(build_metadata, *, display_branch: str | None = None) -> str:
  """'version / branch / commit / date', as updated.py describes a checkout."""
  build = build_metadata.openpilot
  branch = display_branch if display_branch is not None else build_metadata.channel
  return " / ".join((build.version or "unknown", branch or "unknown", build.git_commit[:7] or "unknown", commit_day(build.git_commit_date)))


def installed_release_notes(build_metadata) -> bytes:
  """The notes of the running build, rendered as updated.py renders the first block of CHANGELOG.md."""
  return parse_markdown(build_metadata.openpilot.release_notes).encode()


def put_installed_info(params, build_metadata, *, display_branch: str | None = None) -> None:
  params.put("UpdaterCurrentDescription", installed_description(build_metadata, display_branch=display_branch), block=True)
  params.put("UpdaterCurrentReleaseNotes", installed_release_notes(build_metadata), block=True)


def package_version(basedir: str) -> str | None:
  """The name of the build in this directory, from its build.json. None if it is not a packaged build."""
  try:
    return json.loads((Path(basedir) / "build.json").read_text())["openpilot"]["version"] or None
  except (OSError, ValueError, KeyError, TypeError):
    return None


def with_product(text: str) -> str:
  """'RivPilot 1.0 Build 17' as it is, '2026.003.000' as 'RivPilot 2026.003.000'."""
  return text if text.startswith(PRODUCT) else f"{PRODUCT} {text}".strip()


def current_description(description: str | None, version: str | None) -> str:
  """UpdaterCurrentDescription with the running build's own name, the Version param: updated.py puts sunnypilot's there."""
  parts = (description or "").split(" / ")
  if len(parts) != 4 or not version:
    return description or version or ""
  return " / ".join([version, *parts[1:]])
