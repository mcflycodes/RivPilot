"""RivPilot's on-screen product name and version label.

RivPilot is sunnypilot plus a Rivian layer. Upstream UI text calls the product "sunnypilot". Instead of editing
every string, and conflicting with every sunnypilot merge, display_name() shows the word as "RivPilot" where text
enters the UI: tr()/trn() in multilang.py (every language) and the offroad alert texts. Literal strings that skip
tr() are edited where they are written; tests/test_rivpilot_brand.py fails on any new one.

Only the standalone word changes. A domain, URL, path or identifier (community.sunnypilot.ai, sunnypilot_ui) is
left alone, and the text this module sees is UI copy only: params, file paths, network requests and user-entered
text never pass through it. Text that is truthfully about sunnypilot itself, its sunnylink service, servers,
sponsor program and terms, stays as written (KEEP, REWORD).
"""
from functools import cache
import json
import os
import re

from openpilot.common.basedir import BASEDIR

PRODUCT = "RivPilot"
BUILD_METADATA = "build.json"
COMMA_VERSION_HEADER = os.path.join("openpilot", "common", "version.h")

_WORD = re.compile(r"(?<![A-Za-z0-9_./@:-])sunnypilot(?![A-Za-z0-9_]|[./][A-Za-z0-9])", re.IGNORECASE)

# Source strings shown exactly as written, in every language: they describe sunnypilot's own service and sponsor program.
KEEP = frozenset({
  "Become a sponsor of sunnypilot to get early access to sunnylink features when they become available.",
  "Early Access: Become a sunnypilot Sponsor",
  "become a sunnypilot sponsor",
  # sunnypilot made sunnylink core; RivPilot keeps it optional and off for new installs
  "sunnylink is designed to be enabled as part of sunnypilot's core functionality. " +
  "If sunnylink is disabled, features such as settings management, remote monitoring, real-time dashboards will be unavailable.",
})

# Source strings that name both: the product is RivPilot, the servers and terms are sunnypilot's. English shows the
# reworded text; a translation is shown as written, which stays truthful.
REWORD = {
  "Enable sunnylink uploader to allow sunnypilot to upload your driving data to sunnypilot servers. ":
    "Enable sunnylink uploader to allow RivPilot to upload your driving data to sunnypilot servers. ",
  "You must accept the Terms of Service to use sunnypilot. Read the latest terms at https://sunnypilot.ai/terms before continuing.":
    "You must accept sunnypilot's Terms of Service to use RivPilot. Read the latest terms at https://sunnypilot.ai/terms before continuing.",
  "You must accept the Terms of Service in order to use sunnypilot.":
    "You must accept sunnypilot's Terms of Service in order to use RivPilot.",
}


def _replace(match: re.Match) -> str:
  return PRODUCT.upper() if match.group().isupper() else PRODUCT


def display_name(text: str, source: str | None = None) -> str:
  """Show the product name sunnypilot as RivPilot in UI text. source is the untranslated string, if text is a translation."""
  key = text if source is None else source
  if key in KEEP:
    return text
  if key in REWORD:
    return REWORD[key] if text == key else text
  return _WORD.sub(_replace, text) if "unnypilot" in text or "UNNYPILOT" in text else text


@cache
def comma_version(path: str = BASEDIR) -> str:
  """The openpilot release this tree is built on (COMMA_VERSION), e.g. '1.0'."""
  with open(os.path.join(path, COMMA_VERSION_HEADER)) as f:
    return f.read().split('"')[1]


def format_label(comma: str, build_number: int | None) -> str:
  """'RivPilot 1.0 · Build 13'. Build numbers restart with each openpilot release: they identify nothing on their own."""
  return f"{PRODUCT} {comma} · " + (f"Build {build_number}" if build_number is not None else "trial build")


@cache
def build_info(path: str = BASEDIR) -> dict:
  """build.json's 'rivpilot' block (stamp, openpilot_version, build_number, label), or {} outside a built tree."""
  try:
    with open(os.path.join(path, BUILD_METADATA)) as f:
      info = json.load(f).get("rivpilot", {})
  except (OSError, ValueError, AttributeError):
    return {}
  return info if isinstance(info, dict) else {}


def version_label(version: str | None = None, path: str = BASEDIR) -> str:
  """Short version for the home screen, e.g. 'RivPilot 1.0 · Build 13'. version is the Version param, used outside a built tree."""
  label = build_info(path).get("label")
  if isinstance(label, str) and label:
    return label
  detail = (version or "").removeprefix(f"{PRODUCT} ").strip()
  try:
    comma = comma_version(path)
  except (OSError, IndexError):
    return f"{PRODUCT} {detail}" if detail else PRODUCT
  return f"{PRODUCT} {comma}" + (f" · {detail}" if detail and detail != comma else "")


def build_stamp(path: str = BASEDIR) -> str:
  """The unique build stamp (RIVPILOT_BUILD, e.g. '1.0-trial-<run>-<attempt>'), or '' outside a built tree."""
  stamp = build_info(path).get("stamp")
  return stamp if isinstance(stamp, str) else ""
