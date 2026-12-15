#!/usr/bin/env python3
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
import json
import os
import pathlib
import subprocess
import time

from openpilot.common.basedir import BASEDIR
from openpilot.common.swaglog import cloudlog
from openpilot.common.git import get_commit, get_origin, get_branch, get_short_branch, get_commit_date

RELEASE_SP_BRANCHES = ['release-c3', 'release', 'release-tizi', 'release-tici', 'release-tizi-staging', 'release-tici-staging']
TESTED_SP_BRANCHES = ['staging-c3', 'staging-c3-new', 'staging']
MASTER_SP_BRANCHES = ['master']
RELEASE_BRANCHES = ['release-tizi-staging', 'release-mici-staging', 'release-tizi', 'release-mici', 'nightly']
TESTED_BRANCHES = RELEASE_BRANCHES + ['devel-staging', 'nightly-dev'] + RELEASE_SP_BRANCHES + TESTED_SP_BRANCHES

RIVPILOT_PREBUILT_CHANNELS = ("rivpilot", "rivpilot-staging")


_rivpilot_channel_retry_at = 0.0
RIVPILOT_CHANNEL_RETRY_SECONDS = 5.0


@cache
def _rivpilot_prebuilt_status() -> bool:
  """Cache only a successful channel lookup; failed lookups raise and are not cached."""
  channel = get_build_metadata().channel
  if not channel:
    # get_short_branch caches even a transient git failure. Bypass that cache only
    # for this guard, without invalidating upstream callers' cached metadata.
    channel = get_short_branch.__wrapped__(BASEDIR)
  if not channel:
    raise ValueError("Unable to determine installed channel")
  return channel in RIVPILOT_PREBUILT_CHANNELS


def is_rivpilot_prebuilt() -> bool:
  """Keep artifact guards enabled while detection fails; retry without per-frame I/O."""
  global _rivpilot_channel_retry_at
  if time.monotonic() < _rivpilot_channel_retry_at:
    return True
  try:
    return _rivpilot_prebuilt_status()
  except Exception:
    # Missing/unreadable metadata must never enable prebuilt deletion or source
    # branch choices. A healthy channel remains cached until process restart.
    _rivpilot_channel_retry_at = time.monotonic() + RIVPILOT_CHANNEL_RETRY_SECONDS
    try:
      from openpilot.sunnypilot.exception_guard import log_exception
      log_exception(is_rivpilot_prebuilt, "RivPilot channel lookup failed")
    except Exception:
      pass  # A broken logger must leave prebuilt protections enabled.
    return True


def available_update_branches(branches: Iterable[str]) -> list[str]:
  if is_rivpilot_prebuilt():
    return [b for b in branches if b in RIVPILOT_PREBUILT_CHANNELS]
  return list(branches)


CHESTNUT_BRANCHES = {
  "staging": "staging-chestnut",
  "dev": "dev-chestnut",
  "release-mici": "release-chestnut",
  "release-tizi": "release-chestnut",
  "release-mici-staging": "release-chestnut-staging",
  "release-tizi-staging": "release-chestnut-staging",
}

SP_BRANCH_MIGRATIONS = {
  ("tici", "staging-c3-new"): "staging-tici",
  ("tici", "dev-c3-new"): "staging-tici",
  ("tici", "master"): "master-tici",
  ("tici", "master-dev-c3-new"): "master-tici",
  ("tizi", "staging-c3-new"): "staging",
  ("tizi", "dev-c3-new"): "dev",
  ("tizi", "master-dev-c3-new"): "master-dev",
  ("tizi", "release3"): "release-tizi",
  ("tizi", "release3-staging"): "release-tizi-staging",
  ("mici", "release3"): "release-mici",
  ("mici", "release3-staging"): "release-mici-staging",
}

BUILD_METADATA_FILENAME = "build.json"

training_version: str = "0.2.0"
terms_version: str = "2"
terms_version_sp: str = "1.0"
sunnylink_consent_version: str = "1.0"
sunnylink_consent_declined: str = "-1"


def get_version(path: str = BASEDIR) -> str:
  with open(os.path.join(path, "openpilot", "sunnypilot", "common", "version.h")) as _versionf:
    version = _versionf.read().split('"')[1]
  return version


def get_release_notes(path: str = BASEDIR) -> str:
  with open(os.path.join(path, "CHANGELOG.md")) as f:
    return f.read().split('\n\n', 1)[0]


@cache
def is_prebuilt(path: str = BASEDIR) -> bool:
  return os.path.exists(os.path.join(path, 'prebuilt'))


@cache
def is_dirty(cwd: str = BASEDIR) -> bool:
  if not get_origin() or not get_short_branch():
    return True

  dirty = False
  try:
    # Actually check dirty files
    if not is_prebuilt(cwd):
      # This is needed otherwise touched files might show up as modified
      try:
        subprocess.check_call(["git", "update-index", "--refresh"], cwd=cwd)
      except subprocess.CalledProcessError:
        pass

      branch = get_branch()
      if not branch:
        return True
      dirty = (subprocess.call(["git", "diff-index", "--quiet", branch, "--"], cwd=cwd)) != 0
  except subprocess.CalledProcessError:
    cloudlog.exception("git subprocess failed while checking dirty")
    dirty = True

  return dirty


@dataclass
class OpenpilotMetadata:
  version: str
  release_notes: str
  git_commit: str
  git_origin: str
  git_commit_date: str
  build_style: str
  is_dirty: bool  # whether there are local changes

  @property
  def short_version(self) -> str:
    return self.version.split('-')[0]

  @property
  def comma_remote(self) -> bool:
    # note to fork maintainers, this is used for release metrics. please do not
    # touch this to get rid of the orange startup alert. there's better ways to do that
    return self.git_normalized_origin == "github.com/commaai/openpilot"

  @property
  def sunnypilot_remote(self) -> bool:
    return self.git_normalized_origin in ("github.com/sunnypilot/sunnypilot",
                                          "github.com/sunnypilot/openpilot",
                                          "github.com/sunnyhaibin/sunnypilot",
                                          "github.com/sunnyhaibin/openpilot")

  @property
  def git_normalized_origin(self) -> str:
    return self.git_origin \
      .replace("git@", "", 1) \
      .replace(".git", "", 1) \
      .replace("https://", "", 1) \
      .replace(":", "/", 1)


@dataclass
class BuildMetadata:
  channel: str
  openpilot: OpenpilotMetadata

  @property
  def tested_channel(self) -> bool:
    return self.channel in TESTED_BRANCHES

  @property
  def release_channel(self) -> bool:
    return self.channel in RELEASE_BRANCHES

  @property
  def release_sp_channel(self) -> bool:
    return self.channel in RELEASE_SP_BRANCHES

  @property
  def canonical(self) -> str:
    return f"{self.openpilot.version}-{self.openpilot.git_commit}-{self.openpilot.build_style}"

  @property
  def ui_description(self) -> str:
    return f"{self.openpilot.version} / {self.openpilot.git_commit[:6]} / {self.channel}"

  @property
  def master_channel(self) -> bool:
    return self.channel in MASTER_SP_BRANCHES

  @property
  def development_channel(self) -> bool:
    return self.channel == "dev" or self.channel.startswith("dev-") or self.channel.endswith("-prebuilt")

  @property
  def channel_type(self) -> str:
    if self.channel.endswith("-tici"):
      return "tici"
    elif self.development_channel:
      return "development"
    elif self.tested_channel:
      return "staging"
    elif self.master_channel:
      return "master"
    elif self.release_channel or self.release_sp_channel:
      return "release"
    else:
      return "feature"


def build_metadata_from_dict(build_metadata: dict) -> BuildMetadata:
  channel = build_metadata.get("channel", "unknown")
  openpilot_metadata = build_metadata.get("openpilot", {})
  version = openpilot_metadata.get("version", "unknown")
  release_notes = openpilot_metadata.get("release_notes", "unknown")
  git_commit = openpilot_metadata.get("git_commit", "unknown")
  git_origin = openpilot_metadata.get("git_origin", "unknown")
  git_commit_date = openpilot_metadata.get("git_commit_date", "unknown")
  build_style = openpilot_metadata.get("build_style", "unknown")
  return BuildMetadata(channel,
            OpenpilotMetadata(
              version=version,
              release_notes=release_notes,
              git_commit=git_commit,
              git_origin=git_origin,
              git_commit_date=git_commit_date,
              build_style=build_style,
              is_dirty=False))


def get_build_metadata(path: str = BASEDIR) -> BuildMetadata:
  build_metadata_path = pathlib.Path(path) / BUILD_METADATA_FILENAME

  if build_metadata_path.exists():
    build_metadata = json.loads(build_metadata_path.read_text())
    return build_metadata_from_dict(build_metadata)

  git_folder = pathlib.Path(path) / ".git"

  if git_folder.exists():
    return BuildMetadata(get_short_branch(path),
                    OpenpilotMetadata(
                      version=get_version(path),
                      release_notes=get_release_notes(path),
                      git_commit=get_commit(path),
                      git_origin=get_origin(path),
                      git_commit_date=get_commit_date(path),
                      build_style="unknown",
                      is_dirty=is_dirty(path)))

  cloudlog.exception("unable to get build metadata")
  raise Exception("invalid build metadata")


if __name__ == "__main__":
  print(get_build_metadata())
