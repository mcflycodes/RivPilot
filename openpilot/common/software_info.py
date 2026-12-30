"""What the software screens say about the installed build.

updated.py writes these params too, but only where its git commands work: on a package without Git metadata it never gets
that far. manager.py writes them first on every boot, from the metadata of the running build and in updated.py's format.
"""
import datetime

from openpilot.common.markdown import parse_markdown


def commit_day(git_commit_date: str) -> str:
  """'Dec 30' from the git_commit_date of the build metadata, '1798270851 2026-12-26 00:40:51 -0700' in single quotes."""
  try:
    return datetime.datetime.fromtimestamp(int(git_commit_date.strip("'").split()[0])).strftime("%b %d")
  except (ValueError, IndexError, OverflowError, OSError):
    return "unknown date"


def installed_description(build_metadata) -> str:
  """'version / branch / commit / date', as updated.py describes a checkout."""
  build = build_metadata.openpilot
  return " / ".join((build.version or "unknown", build_metadata.channel or "unknown", build.git_commit[:7] or "unknown", commit_day(build.git_commit_date)))


def installed_release_notes(build_metadata) -> bytes:
  """The notes of the running build, rendered as updated.py renders the first block of CHANGELOG.md."""
  return parse_markdown(build_metadata.openpilot.release_notes).encode()


def put_installed_info(params, build_metadata) -> None:
  params.put("UpdaterCurrentDescription", installed_description(build_metadata), block=True)
  params.put("UpdaterCurrentReleaseNotes", installed_release_notes(build_metadata), block=True)


def current_description(description: str | None, version: str | None) -> str:
  """UpdaterCurrentDescription with the running build's own name, the Version param: updated.py puts sunnypilot's there."""
  parts = (description or "").split(" / ")
  if len(parts) != 4 or not version:
    return description or version or ""
  return " / ".join([version, *parts[1:]])
