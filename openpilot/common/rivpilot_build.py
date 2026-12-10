"""RivPilot's human build number ("Build 4") for the offroad UI.

The release build stamps the number it expects promotion to assign into the prebuilt as
RIVPILOT_BUILD (one decimal integer), and promotion refuses a candidate whose stamp is not
the next build number (docs/RELEASING.md). Display only: the Version string, build.json and
everything that parses or compares versions are unchanged. Source checkouts and prebuilts
published before stamping have no file, and the UI then shows exactly what it showed before.
"""
import os
import re

from openpilot.common.basedir import BASEDIR

BUILD_NUMBER_FILE = "RIVPILOT_BUILD"
# Keep in step with tools/rivpilot/release/release.py, which writes and validates the file.
BUILD_NUMBER_PATTERN = re.compile(r"[1-9][0-9]{0,5}\n?")


def parse_build_number(text) -> int | None:
  if not isinstance(text, str) or not BUILD_NUMBER_PATTERN.fullmatch(text):
    return None
  return int(text)


def get_build_number(path: str = BASEDIR) -> int | None:
  """The stamped build number, or None when absent or unreadable (never raises)."""
  try:
    with open(os.path.join(path, BUILD_NUMBER_FILE), encoding="ascii") as f:
      return parse_build_number(f.read(16))
  except (OSError, ValueError):
    return None


def build_label(build_number: int) -> str:
  return f"Build {build_number}"


def home_version_text(version: str, commit: str, date: str, build_number: int | None) -> tuple[str, str, str]:
  """(headline, date text, detail line) for the comma four home header.

  Without a build number this is the existing layout: version, date, then the short commit.
  With one, the build leads and the version string and commit move to the smaller detail line.
  """
  if build_number is None:
    return version, date, commit
  return build_label(build_number), f"· {date}" if date else "", f"{version} · {commit}"


def software_title(default: str, build_number: int | None) -> str:
  """Title for the comma four Settings > Software summary."""
  return default if build_number is None else build_label(build_number)


def with_build_prefix(description: str, build_number: int | None) -> str:
  """Prefix an updater description ("version / branch / commit / date") for display only."""
  if build_number is None or not description:
    return description
  return f"{build_label(build_number)} · {description}"
