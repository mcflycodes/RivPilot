"""RivPilot's human build number ("Build 4") for the offroad UI.

The release build stamps the number it expects promotion to assign into the prebuilt as
RIVPILOT_BUILD (one decimal integer), and promotion refuses a candidate whose stamp is not the
number the release record assigns (docs/RELEASING.md). Display only: the Version string,
build.json and everything that parses or compares versions are unchanged.

The number is shown only on the promoted `rivpilot` channel. A staging candidate carries the
same stamp but has not been promoted, so it keeps the pre-existing display, as do source
checkouts and prebuilts published before stamping. Reading never blocks or raises: anything
other than a small regular file with exactly the expected bytes means "no build number".
"""
import os
import re
import stat

from openpilot.common.basedir import BASEDIR

BUILD_NUMBER_FILE = "RIVPILOT_BUILD"
# Byte-for-byte the check in tools/rivpilot/release/release.py, which writes and validates the file.
BUILD_NUMBER_PATTERN = re.compile(rb"[1-9][0-9]{0,5}\n?")
BUILD_NUMBER_MAX_BYTES = 16
RELEASE_CHANNEL = "rivpilot"


def parse_build_number(data) -> int | None:
  if not isinstance(data, bytes) or not BUILD_NUMBER_PATTERN.fullmatch(data):
    return None
  return int(data)


def get_build_number(path: str = BASEDIR) -> int | None:
  """The stamped build number, or None when absent or not a small regular file of the expected bytes.

  Opened without following a symlink and without blocking (a FIFO in its place returns at once),
  then required to be a regular file and read with a bounded size.
  """
  try:
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(os.path.join(path, BUILD_NUMBER_FILE), flags)
    try:
      if not stat.S_ISREG(os.fstat(fd).st_mode):
        return None
      data = os.read(fd, BUILD_NUMBER_MAX_BYTES + 1)
    finally:
      os.close(fd)
  except FileNotFoundError:
    return None  # Older releases and source trees normally have no stamp.
  except Exception:
    try:
      from openpilot.sunnypilot.exception_guard import log_exception
      log_exception(get_build_number, "RivPilot build stamp read failed")
    except Exception:
      pass  # Displaying an unstamped build must work without the logger.
    return None
  if len(data) > BUILD_NUMBER_MAX_BYTES:
    return None
  return parse_build_number(data)


def displayed_build_number(channel: str | None, path: str = BASEDIR) -> int | None:
  """The build number to show: only on the promoted release channel, never on a staging candidate."""
  if channel != RELEASE_CHANNEL:
    return None
  return get_build_number(path)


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


def software_fallback_text(version: str | None, branch: str | None, commit: str | None,
                           build_number: int | None) -> tuple[str, str]:
  """Settings > Software lines when the updater description is empty (e.g. DisableUpdates=1).

  Unchanged without a build number; a stamped release keeps its short commit next to the branch.
  """
  version_text, branch_text = version or "N/A", branch or "N/A"
  if build_number is not None and commit:
    branch_text = f"{branch_text} ({commit[:7]})"
  return version_text, branch_text


def with_build_prefix(description: str, build_number: int | None) -> str:
  """Prefix an updater description ("version / branch / commit / date") for display only."""
  if build_number is None or not description:
    return description
  return f"{build_label(build_number)} · {description}"
