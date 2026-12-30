"""RivPilot's on-screen product name and version label.

RivPilot is sunnypilot plus a Rivian layer. Upstream UI text calls the product "sunnypilot". Instead of editing
every string, and conflicting with every sunnypilot merge, display_name() shows the word as "RivPilot" where text
enters the UI: tr()/trn() in multilang.py (every language) and the offroad alert texts. Literal strings that skip
tr() are edited where they are written; tests/test_rivpilot_brand.py fails on any new one.

Only the standalone word changes. A domain, URL, path or identifier (community.sunnypilot.ai, sunnypilot_ui) is
left alone, and the text this module sees is UI copy only: params, file paths, network requests and user-entered
text never pass through it. Text that is truthfully about sunnypilot itself, its sunnylink service, servers,
sponsor program and terms, stays as written (KEEP, REWORD).

Alerts (onroad selfdriveState texts and offroad alerts, both layouts) and the larger layout's training guide also call
the installed product "openpilot": alert_text() shows that as RivPilot too, at display time only. Event data, logs and
messages are unchanged.
"""
from functools import cache, lru_cache
import json
import os
import re
from typing import NamedTuple

from openpilot.common.basedir import BASEDIR

PRODUCT = "RivPilot"
BUILD_METADATA = "build.json"
COMMA_VERSION_HEADER = os.path.join("openpilot", "common", "version.h")

_WORD = re.compile(r"(?<![A-Za-z0-9_./@:-])sunnypilot(?![A-Za-z0-9_]|[./][A-Za-z0-9])", re.IGNORECASE)
_ALERT_WORD = re.compile(r"(?<![A-Za-z0-9_./@:-])(?:sunnypilot|openpilot)(?![A-Za-z0-9_]|[./][A-Za-z0-9])", re.IGNORECASE)
# a URL is never changed, query string included
_URL = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*://|www\.)\S+")
_LABEL = re.compile(PRODUCT + r" [0-9]+(?:\.[0-9]+)* · (?:Build [1-9][0-9]{0,3}(?: (?:RC|dev)[1-9][0-9]{0,2})?|trial build)")
_TRIAL_STAMP = re.compile(r"([0-9]+(?:\.[0-9]+)*)-trial-[1-9][0-9]*-[1-9][0-9]*")
_NUMBERED_STAMP = re.compile(r"([0-9]+(?:\.[0-9]+)*)-build-([1-9][0-9]{0,3})(?:-(rc|dev)([1-9][0-9]{0,2}))?")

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
# The same strings in the languages that translate them, keyed by the translation as written in the .po file. A
# translation missing here (a new one from a sunnypilot merge) shows the English text above until it is added.
REWORD_TRANSLATED = {
  "Vous devez accepter les conditions d'utilisation pour utiliser sunnypilot. Consultez les dernières conditions sur " +  # codespell:ignore sur
  "https://sunnypilot.ai/terms avant de continuer.":
    "Vous devez accepter les conditions d'utilisation de sunnypilot pour utiliser RivPilot. Consultez les dernières " +
    "conditions sur https://sunnypilot.ai/terms avant de continuer.",  # codespell:ignore sur
  "Vous devez accepter les conditions d'utilisation pour utiliser sunnypilot.":
    "Vous devez accepter les conditions d'utilisation de sunnypilot pour utiliser RivPilot.",
}

# Alert and training guide texts (as written in the source) where "openpilot" or "sunnypilot" truly means that project,
# not the installed product: shown as written, in every language.
ALERT_KEEP: frozenset[str] = frozenset({
  "To read more about openpilot, visit github.com/commaai/openpilot and join the community at discord.comma.ai.",
})


def _replace(match: re.Match) -> str:
  return PRODUCT.upper() if match.group().isupper() else PRODUCT


def _rename(word: re.Pattern, text: str) -> str:
  """Replace the product word everywhere but inside URLs."""
  out, last = [], 0
  for url in _URL.finditer(text):
    out += [word.sub(_replace, text[last:url.start()]), url.group()]
    last = url.end()
  out.append(word.sub(_replace, text[last:]))
  return "".join(out)


def display_name(text, source=None):
  """Show the product name sunnypilot as RivPilot in UI text. source is the untranslated string, if text is a translation.
  Anything that is not a string is returned unchanged."""
  if not isinstance(text, str):
    return text
  key = text if source is None or not isinstance(source, str) else source
  if key in KEEP:
    return text
  if key in REWORD:
    return REWORD[key] if text == key else REWORD_TRANSLATED.get(text, REWORD[key])
  return _rename(_WORD, text) if "unnypilot" in text or "UNNYPILOT" in text else text


@lru_cache(maxsize=512)
def _alert_text(text: str, source: str | None) -> str:
  if text in ALERT_KEEP or source in ALERT_KEEP:
    return text
  text = display_name(text)
  return _rename(_ALERT_WORD, text) if "pilot" in text.lower() else text


def alert_text(text, source=None):
  """An alert's or guide text's text as shown: the installed product is RivPilot, whether it says sunnypilot or openpilot.
  source is the untranslated string, if text is a translation. Memoized, so a screen pays for it once per distinct text,
  not per frame."""
  return _alert_text(text, source if isinstance(source, str) else None) if isinstance(text, str) else text


@cache
def comma_version(path: str = BASEDIR) -> str:
  """The openpilot release this tree is built on (COMMA_VERSION), e.g. '1.0'."""
  with open(os.path.join(path, COMMA_VERSION_HEADER)) as f:
    return f.read().split('"')[1]


class Stamp(NamedTuple):
  """What a build stamp says. kind is 'release', 'rc', 'dev' or 'trial'; a trial has no number, only rc and dev have a stage."""
  comma: str
  kind: str
  number: int | None
  stage_number: int | None

  @property
  def stage(self) -> str | None:
    """The stage as shown: 'RC1', 'dev1' or None."""
    return None if self.stage_number is None else f"{'RC' if self.kind == 'rc' else self.kind}{self.stage_number}"


def format_stamp(comma: str, kind: str, number: int, stage_number: int | None = None) -> str:
  """The stamp of a numbered build: '1.0-build-17', '1.0-build-17-rc1' or '1.0-build-17-dev1'."""
  return f"{comma}-build-{number}" + (f"-{kind}{stage_number}" if stage_number is not None else "")


def parse_stamp(stamp) -> Stamp | None:
  """Read a stamp, numbered or '<comma>-trial-<run>-<attempt>'. None if it is neither."""
  if not isinstance(stamp, str):
    return None
  if match := _TRIAL_STAMP.fullmatch(stamp):
    return Stamp(match[1], "trial", None, None)
  if match := _NUMBERED_STAMP.fullmatch(stamp):
    return Stamp(match[1], match[3] or "release", int(match[2]), int(match[4]) if match[4] else None)
  return None


def format_label(comma: str, build_number: int | None, stage: str | None = None) -> str:
  """'RivPilot 1.0 · Build 13', with the stage ('RC1', 'dev1') of a build that is not a release. Build numbers restart with
  each openpilot release: they identify nothing on their own."""
  if build_number is None:
    return f"{PRODUCT} {comma} · trial build"
  return f"{PRODUCT} {comma} · Build {build_number}" + (f" {stage}" if stage else "")


def format_version(stamp: str) -> str:
  """The full version of a stamped build (the Version param and the GitHub Release title): 'RivPilot 1.0 Build 17 RC1'.
  A trial shows its stamp."""
  build = parse_stamp(stamp)
  if build is None:
    raise ValueError(f"not a RivPilot build stamp: {stamp!r}")
  if build.kind == "trial":
    return f"{PRODUCT} {stamp}"
  return format_label(build.comma, build.number, build.stage).replace(" · ", " ")


@cache
def build_info(path: str = BASEDIR) -> dict:
  """build.json's 'rivpilot' block (kind, stamp, openpilot_version, build_number, label), or {} outside a built tree."""
  try:
    with open(os.path.join(path, BUILD_METADATA)) as f:
      info = json.load(f).get("rivpilot", {})
  except (OSError, ValueError, AttributeError, RecursionError):
    return {}
  return info if valid_info(info) else {}


def valid_info(info) -> bool:
  """The block trial_manifest.py writes: a label in one of the exact forms of format_label, matching its own version, number
  and stamp. Builds up to 16 have no 'kind' and pair a build number with a trial stamp; they stay valid."""
  if not isinstance(info, dict):
    return False
  comma, number, label = info.get("openpilot_version"), info.get("build_number"), info.get("label")
  if not isinstance(comma, str) or not isinstance(label, str) or not _LABEL.fullmatch(label):
    return False
  if number is not None and (type(number) is not int or not 1 <= number <= 9999):
    return False
  build = parse_stamp(info.get("stamp"))
  if "kind" not in info and (build is None or build.kind == "trial"):
    return label == format_label(comma, number)
  return build is not None and info.get("kind", build.kind) == build.kind and (comma, number) == (build.comma, build.number) and \
    label == format_label(comma, number, build.stage)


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
  """The build stamp (RIVPILOT_BUILD, e.g. '1.0-build-17' or '1.0-trial-<run>-<attempt>'), or '' outside a built tree."""
  stamp = build_info(path).get("stamp")
  return stamp if isinstance(stamp, str) else ""
