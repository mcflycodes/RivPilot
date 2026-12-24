#!/usr/bin/env python3
"""RivPilot build gate: replay two builds on the same recorded windows and compare what each would have asked for.

  tools/rivpilot/gate/run.py --manifest PACK/manifest.json --baseline TREE --candidate TREE --out DIR

Each TREE is a built checkout (its own .venv, scons run). The gate starts that tree's interpreter for the
replays, so the two builds never share code. The manifest and its recordings stay outside the repository.
Exit status: 0 all scenarios pass, 1 a scenario failed, 2 a scenario could not be replayed or could not be judged.

See docs/RIVPILOT_BUILD_GATE.md.
"""
import argparse
import contextlib
import datetime
import fcntl
import fnmatch
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
from collections.abc import Mapping
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools.rivpilot.gate import compare, isolation, manifest as manifest_lib, private, report as report_lib
from tools.rivpilot.gate.inbuild.worker import KEEP_OUT_LINE, READ_LINE, RECEIPT, SECRETS_LINE, redact, redact_unknown
from tools.rivpilot.gate.metrics import Signals
from tools.rivpilot.gate.wire import WIRE_PROFILES

WORKER = Path(__file__).resolve().parent / "inbuild" / "worker.py"
# how every worker is started: there is no other way
SANDBOX = isolation.Sandbox()
# Phase 1 takes these from the recording instead of running them. A change under them is not tested here.
NOT_REPLAYED = {
  "the driving model and its wrapper (model outputs come from the recording)": (
    "openpilot/selfdrive/modeld/", "openpilot/sunnypilot/modeld", "openpilot/sunnypilot/models/"),
  "selfdrived (engagement comes from the recording)": (
    "openpilot/selfdrive/selfdrived/", "openpilot/sunnypilot/selfdrive/selfdrived/", "openpilot/sunnypilot/mads/"),
  "locationd, calibrationd, lagd, torqued (outputs come from the recording)": ("openpilot/selfdrive/locationd/",),
  "panda safety (refusals are not modelled)": ("panda/", "opendbc_repo/opendbc/safety/"),
}


def git(tree: Path, *args: str) -> str | None:
  out = git_bytes(tree, *args)
  return None if out is None else out.decode(errors="replace").strip()


def git_bytes(tree: Path, *args: str) -> bytes | None:
  try:
    # Objects as they are stored: a replacement (git replace, refs/replace) or a graft would have every
    # command below answer for another object than the commit names, here and in every git it starts.
    done = subprocess.run(["git", "--no-replace-objects", "-C", str(tree), *args], capture_output=True, timeout=120,
                          env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull})
  except (OSError, subprocess.TimeoutExpired):
    return None
  return done.stdout if done.returncode == 0 else None


def file_sha256(path: Path) -> str | None:
  try:
    h = hashlib.sha256()
    with open(path, "rb") as f:
      for block in iter(lambda: f.read(1 << 20), b""):
        h.update(block)
    return h.hexdigest()
  except OSError:
    return None


NOT_LOOKED_AT = "git was told not to look at"


def repo_state(path: Path) -> tuple[str, str, bool] | str:
  """(commit, digest of everything git can see, dirty) of the repository whose top level is path, or the
  reason it has none. The digest covers the commit, every change to tracked files and the content of every
  file that is neither tracked nor ignored."""
  top = git(path, "rev-parse", "--show-toplevel")
  if top is None or Path(top).resolve() != path.resolve():
    return f"{path} is not the top of a git checkout"
  commit = git(path, "rev-parse", "HEAD")
  # A file git was told not to look at (assume-unchanged, skip-worktree, or held valid for a file monitor) is
  # left out of every diff: what it holds is then not known to be what was committed.
  for listing in ("-v", "-f"):
    flags = git_bytes(path, "ls-files", listing, "-z")
    if flags is None:
      return f"git could not list the files of {path}"
    unseen = sorted(os.fsdecode(entry[2:]) for entry in flags.split(b"\0") if entry[:1].islower() or entry[:1] == b"S")
    if unseen:
      return f"{NOT_LOOKED_AT} {len(unseen)} tracked files of {path.name} (the first: {unseen[0]}), so they cannot be held against the commit"
  diff = git_bytes(path, "diff", "HEAD", "--binary", "--no-ext-diff", "--ignore-submodules=all")
  untracked = git_bytes(path, "ls-files", "--others", "--exclude-standard", "-z")
  if not commit or diff is None or untracked is None:
    return f"git could not describe {path}"
  h = hashlib.sha256(commit.encode() + b"\0" + diff + b"\0")
  names = sorted(n for n in untracked.split(b"\0") if n)
  for name in names:
    content = file_sha256(path / os.fsdecode(name))
    if content is None:
      return f"could not read the untracked file {os.fsdecode(name)} in {path}"
    h.update(name + b"\0" + content.encode() + b"\0")
  return commit, h.hexdigest(), bool(diff) or bool(names)


def gitlinks(path: Path, *args: str) -> dict[str, str] | None:
  """The submodule commits a tree of the repository records, by path: of HEAD (ls-tree -r HEAD) or of the
  index (ls-files -s). None when git cannot say."""
  listing = git_bytes(path, *args, "-z")
  if listing is None:
    return None
  out = {}
  for entry in listing.split(b"\0"):
    head, tab, name = entry.partition(b"\t")
    fields = head.split()
    if tab and len(fields) >= 2 and fields[0] == b"160000":
      # ls-tree: mode, type, commit; ls-files -s: mode, commit, stage
      out[os.fsdecode(name)] = (fields[2] if fields[1] == b"commit" else fields[1]).decode()
  return out


def tree_state(tree: Path) -> dict:
  """Identity of a built tree: the tree and every submodule, recursively, each held against the commit above it.

  A tree is its commit and nothing else (dirty False) only when all of this was verified: nothing git can see
  differs from HEAD, every submodule HEAD records is checked out at exactly the commit HEAD records, the
  index records the same submodules at the same commits, and the same holds inside every submodule. A
  submodule that is not checked out, or anything git cannot read, leaves the tree without an identity: then
  nothing shows what was built, nothing replayed from it is reused, and it does not count as its commit."""
  top = repo_state(tree)
  if isinstance(top, str):
    return {"commit": git(tree, "rev-parse", "HEAD") if git(tree, "rev-parse", "--show-toplevel") == str(tree) else None,
            "dirty": True, "identity": None, "identity_missing": top}
  commit, digest, dirty = top
  h = hashlib.sha256(digest.encode())

  def missing(why: str) -> dict:
    return {"commit": commit, "dirty": True, "identity": None, "identity_missing": why}

  pending = [(tree, "")]
  while pending:
    repo, prefix = pending.pop(0)
    recorded, staged = gitlinks(repo, "ls-tree", "-r", "HEAD"), gitlinks(repo, "ls-files", "-s")
    if recorded is None or staged is None:
      return missing(f"git could not list the submodules of {repo}")
    # a submodule commit that is staged and not committed is a change to the tree like any other
    dirty = dirty or staged != recorded
    for name in sorted(set(recorded) | set(staged)):
      where = prefix + name
      sub = repo_state(repo / name)
      if isinstance(sub, str):
        return missing(f"submodule {where}: {sub}" if sub.startswith(NOT_LOOKED_AT) else f"submodule {where} is not checked out")
      h.update(f"\0{where}\0{sub[0]}\0{sub[1]}".encode())
      dirty = dirty or sub[2] or sub[0] != recorded.get(name)
      pending.append((repo / name, where + "/"))
  return {"commit": commit, "dirty": dirty, "identity": h.hexdigest()[:32], "identity_missing": None}


def describe_build(spec: str, role: str) -> dict:
  path, _, label = spec.partition("=")
  isolation.given_paths([path])  # as it was given: made real, the links it went through are gone from it
  tree = Path(path).resolve()
  python = tree / ".venv" / "bin" / "python"
  if not python.exists():
    raise SystemExit(f"{role}: {tree} has no .venv/bin/python. Build the tree first (uv sync, scons).")
  state = tree_state(tree)
  return {"role": role, "tree": str(tree), "python": str(python), "label": label or role, **state, "seen": state}


TREE_CHANGED = "its tree is not what it was when the gate started: what was replayed is not known to be this build"


def tree_changed(build: dict) -> str | None:
  """Why a result cannot be taken as this build's: the tree is read again, and is not what the gate named the
  build by when it started. Everything a result is kept and compared under comes from that first reading, so
  a result is taken, and kept for later runs, only while a second reading gives the same.

  What this cannot see is what git cannot: a file git ignores, and a change that was made and undone while
  the worker ran."""
  seen = build.get("seen")
  if seen is None:
    return None
  return None if tree_state(Path(build["tree"])) == seen else TREE_CHANGED


def not_replayed_warnings(base: dict, cand: dict) -> list[str]:
  if not base["commit"] or not cand["commit"]:
    return ["a build is not a git checkout, so the files changed between the two builds are unknown: parts this gate does not replay may have changed unseen"]
  if base["commit"] == cand["commit"]:
    return []
  changed = git(Path(cand["tree"]), "diff", "--name-only", base["commit"], cand["commit"])
  if changed is None:
    return ["could not list the files changed between the two builds, so parts this gate does not replay may have changed unseen"]
  files = changed.splitlines()
  submodules = git(Path(cand["tree"]), "diff", "--submodule=short", base["commit"], cand["commit"], "--", "panda") or ""
  out = []
  for what, prefixes in NOT_REPLAYED.items():
    hits = [f for f in files if f.startswith(prefixes) and "/tests/" not in f]
    if hits or (prefixes[0] == "panda/" and submodules):
      out.append(f"the candidate changes {what}: {', '.join(hits[:5]) or 'panda'}{' ...' if len(hits) > 5 else ''}. This gate does not cover that change.")
  return out


class Recordings:
  """What one run of the gate keeps while it runs, and nothing longer: the content digests of the recordings,
  for the reuse key, and the workers it has started.

  A recording that changed between two runs in the same interpreter is read again by the second. A URL has no
  digest here: what it serves cannot be checked without fetching it, so a scenario read from one is replayed
  every time."""

  def __init__(self):
    self.ids: dict[str, str | None] = {}
    self.lock = threading.Lock()
    self.running: set[subprocess.Popen] = set()
    self.stopped = False
    self.keep_out: set[str] = set()
    # recordings whose car a worker of this run read and told of, and those a worker ended without telling of
    self.asking = threading.Lock()
    self.identified: set[tuple] = set()
    self.not_identified: set[tuple] = set()
    # recordings a worker read the car of and found no number for: nothing more to ask, and nothing to look for
    self.without_number: set[tuple] = set()
    # recordings whose bytes were found changed while the run was going: whose car they are is not known any more
    self.changed: set[str] = set()

  @property
  def unidentified(self) -> int:
    with self.lock:
      return len(self.not_identified - self.identified)

  def told(self, key: tuple | None, did: bool = True) -> None:
    """A worker read the car of this recording and said what its number is (did), or ended without that."""
    if key is not None:
      with self.lock:
        (self.identified if did and not self.changed.intersection(key) else self.not_identified).add(key)

  def has_none(self, key: tuple | None, found: bool | None = None) -> bool:
    """A worker read the car of this recording and the recording gives no number for it. found: note that."""
    with self.lock:
      if key is not None and found:
        self.without_number.add(key)
      return key is not None and key in self.without_number and not self.changed.intersection(key)

  def knows(self, key: tuple | None) -> bool:
    """This run knows the number of the car of this recording, so it can be taken out wherever it stands."""
    with self.lock:
      return key is not None and key in self.identified and not self.changed.intersection(key)

  def still(self, key: tuple | None) -> bool:
    """Whether the recordings of this key hold the bytes this run first read. One that does not is another
    recording under the same name: what the run was told of its car is not true of it, so from here on the
    car of this key is not known, and no worker's word makes it known again."""
    if key is None:
      return False
    for ref in key:
      known = self.identity(ref)
      if known is not None and file_sha256(Path(ref)) != known:
        with self.lock:
          self.changed.add(ref)
          for told in [k for k in self.identified if ref in k]:
            self.identified.discard(told)
            self.not_identified.add(told)
    with self.lock:
      return not self.changed.intersection(key)

  def hide(self, text: str, key: tuple | None) -> str:
    """Text about a recording as it may be written: by value where the car's number is known, and without any
    run of letters and digits that could hold it where it is not."""
    return redact(text, self.secrets()) if self.knows(key) else redact_unknown(text, self.secrets())

  def learn(self, texts) -> None:
    """Texts a worker says must not be written anywhere: the identification number of the car it replayed.
    They are kept in memory for this run and never written."""
    with self.lock:
      self.keep_out.update(str(t) for t in texts if isinstance(t, str) and len(t) >= 6)

  def secrets(self) -> tuple[str, ...]:
    with self.lock:
      return tuple(self.keep_out)

  def identity(self, ref: str) -> str | None:
    with self.lock:
      if ref not in self.ids:
        self.ids[ref] = None if "://" in ref else file_sha256(Path(ref))
      return self.ids[ref]

  def start(self, *args, **kwargs) -> subprocess.Popen | None:
    """Start a worker, unless the run has been stopped: after stop() nothing more is started."""
    with self.lock:
      if self.stopped:
        return None
      proc = subprocess.Popen(*args, **kwargs)
      self.running.add(proc)
      return proc

  def done(self, proc: subprocess.Popen) -> None:
    with self.lock:
      self.running.discard(proc)

  def stop(self) -> None:
    """End every worker still running, and everything each one started."""
    with self.lock:
      self.stopped = True
      for proc in self.running:
        kill_group(proc)


def reuse_key(build: dict, job: dict, recordings: Recordings) -> str | None:
  """Names everything a replay output depends on, or None when part of it is unknown. Not covered: files git
  ignores (build outputs, the environment). Rebuild a tree and its outputs are stale: run without --reuse."""
  segments = [recordings.identity(s) for s in job["segments"]]
  if not build.get("identity") or any(s is None for s in segments):
    return None
  # and what it was replayed under: a result made in another sandbox, or in none, is not this replay's
  return manifest_lib.digest([job, build["identity"], segments, SANDBOX.mark(),
                              *(file_sha256(WORKER.parent / name) for name in ("worker.py", "warm_start.py"))])


def read_json(path: Path) -> dict | None:
  """What one of the gate's own files says (a kept result, what a worker left in its directory), or None. A
  link under its name is not followed (private.read_bytes): the file says nothing then."""
  try:
    data = manifest_lib.loads(private.read_bytes(path).decode())
  except (OSError, ValueError):
    return None
  return data if isinstance(data, dict) else None


def read_signals(path: Path, expected: str | None) -> bytes | None:
  """The signals file, read once. The bytes that are checked against the digest are the bytes that are
  compared later: the file is not opened a second time, so nothing can take its place in between. A link under
  its name is not followed (private.read_bytes): there are no signals then."""
  if not expected:
    return None
  try:
    data = private.read_bytes(path)
  except OSError:
    return None
  return data if hashlib.sha256(data).hexdigest() == expected else None


NUMBERS = "biuf"  # the kinds of array an output holds (numpy's dtype.kind): flags, whole numbers, unsigned ones, numbers with a fraction


def series_of_numbers(arrays: Mapping) -> bool:
  """Whether arrays are what a worker writes: series of numbers, each column as long as the times of its series.

  - There is at least one array, and one that holds a value: an archive with nothing in it is no output.
  - Every array is a row of real numbers or of flags: whole numbers, with a sign or without, numbers with a
    fraction, true and false, and no other kind (NUMBERS). Not one number by itself, not a table, not complex,
    and not a duration: numpy counts a difference of two dates among its whole numbers, and nothing here reckons
    with one.
  - A column of a series (`.../name/t` holds its times) has one value for each of those times.
  - An array that belongs to no series is a word about the output (which signals the car's profile has), and
    holds at least one value.

  What the numbers are is not asked here. A series with no message in it, a column that is missing, a value
  that is no number: those are findings about the replay, and the comparison makes them (INVALID). This is
  only what has to hold for the comparison to read the arrays at all."""
  if not arrays:
    return False
  for name, array in arrays.items():
    if not isinstance(array, np.ndarray) or array.ndim != 1:
      return False
    if array.dtype.kind not in NUMBERS:
      return False
    times = arrays.get(name.rpartition("/")[0] + "/t")
    if times is None:
      if len(array) == 0:
        return False
    elif not isinstance(times, np.ndarray) or times.ndim != 1 or len(array) != len(times):
      return False
  return any(len(array) for array in arrays.values())


def arrays_of(data: bytes | None) -> dict | None:
  """The arrays of signals, or None where the bytes are not an archive of series of numbers that opens, every
  array of it to its end. That the bytes have the digest their result names says they are the bytes the worker
  wrote, not that they can be read.

  This is the one place signals are opened, and whatever goes wrong here is the same finding: no signals. One
  array by itself is no archive, though it loads; an archive may hold what is not an array, or one of text or of
  dates; a member may be cut short, or packed in a way nothing here unpacks; and what opens may still not be
  series of numbers (series_of_numbers): nothing at all, a number where a row of them belongs, a table, a column
  shorter than its times. None of it is an error of the run.

  It is asked wherever an output is taken: when a worker is done, before its result is kept; when a kept result
  is found by a later run; when the two outputs are compared; and of what a worker kept of the recording by
  itself. So an output is refused the same way at each, and one that is refused is never worked on."""
  if not data:
    return None
  try:
    loaded = np.load(io.BytesIO(data), allow_pickle=False)
    if not hasattr(loaded, "files") or not hasattr(loaded, "close"):
      return None  # (one array: it has no names, and nothing reads it)
    try:
      arrays = {name: loaded[name] for name in loaded.files}
    finally:
      loaded.close()
  except Exception:  # (bytes nobody vouches for: any way they fail to open is that they do not open)
    return None
  return arrays if series_of_numbers(arrays) else None


def opens(data: bytes | None) -> bool:
  """Whether signals open (see arrays_of)."""
  return arrays_of(data) is not None


def write_whole(path: Path, data: bytes) -> None:
  """The file appears complete or not at all, whoever else is writing beside it. It is a new file each time,
  its owner's alone (private.py), also while it is being written beside the one it replaces."""
  tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
  try:
    private.write_bytes(tmp, data)
    os.replace(tmp, path)
  finally:
    tmp.unlink(missing_ok=True)


def write_json(path: Path, data: dict, secrets=(), unknown: bool = False) -> None:
  write_whole(path, json.dumps(report_lib.clean(data, secrets, unknown), indent=1, sort_keys=True).encode())


def directory_name(scenario_id: str) -> str:
  """The directory a scenario's replays are kept in. An id that holds an identification number does not name
  one: the number is taken out, and a digest keeps two such ids apart.

  A directory is named before any worker has read the car, and has the same name in every run, so a number
  run together with other letters or digits cannot be looked for by value here. Such a number sits in an
  unbroken run of 17 or more letters and digits. An id with a run like that names its directory by digest
  alone.

  Nor does an id name one where the name would not be a directory of this scenario's own: ".." is the directory
  above, which is every scenario's and both builds', "." is the build's, and a name that begins with a dot is
  among the names the gate keeps its own files under (.lock). A manifest may not name a scenario "." or ".."
  at all; whatever is asked here all the same is named by digest, and is kept below its build's directory."""
  name = hashlib.sha256(scenario_id.encode()).hexdigest()
  if scenario_id.startswith(".") or "/" in scenario_id or "\0" in scenario_id or not scenario_id:
    return f"scenario-{name[:16]}"
  if re.search(r"[A-Za-z0-9]{17,}", redact(scenario_id)):
    return f"scenario-{name[:16]}"
  if redact(scenario_id) == scenario_id:
    return scenario_id
  return re.sub(r"[^A-Za-z0-9._-]+", "_", redact(scenario_id)) + "-" + name[:8]


def kept_apart(ids) -> None:
  """Refuse scenarios of which two would be kept in one directory (ManifestError).

  An id names its directory itself, or by a digest where it may not (directory_name). So two different ids can
  come to one name: `.lock` is kept under `scenario-` and sixteen digits of its digest, and nothing stops
  another scenario from being called exactly that; the same goes for an id with an identification number in it
  and the name that one is kept under. Their replays would work in one directory under one lock, each clearing
  what the other kept: one log where there were two workers, and no result of the first for a later run to
  take. Two scenarios are two directories, or the manifest is not run."""
  where: dict[str, str] = {}
  for scenario_id in ids:
    name = directory_name(scenario_id)
    if name in where:
      raise manifest_lib.ManifestError(f"scenarios {redact(where[name])!r} and {redact(scenario_id)!r} would both be kept in the directory {name!r}: "
                                       + "give one of them another id")
    where[name] = scenario_id


KEPT = (".lock", "meta.json", "signals.npz", "worker.log")  # the files of one replay that stay between runs, by name


@contextlib.contextmanager
def published(out_dir: Path):
  """Sole access to what is kept for one replay between runs: the result and its signals are read, replaced and
  removed as a pair, also when another run of the gate uses the same work directory at the same time.

  The lock is the file of that name in the replay's directory. A link there is not followed (private.owner_only):
  the replay has no result then, as with any place it cannot write (run_worker)."""
  with open(out_dir / KEPT[0], "a", opener=private.owner_only) as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
      yield
    finally:
      fcntl.flock(lock, fcntl.LOCK_UN)


def reusable(out_dir: Path, key: str | None) -> dict | None:
  """An earlier result of exactly this replay: the runner's key on it, and the signals it was written with."""
  with published(out_dir):
    meta = read_json(out_dir / "meta.json")
    if key is None or meta is None or meta.get("key") != key or meta.get("status") != "ok":
      return None
    mark = SANDBOX.mark()
    if not mark.get("code") or meta.get("isolation") != mark:
      return None  # it does not say it was replayed in the sandbox this run would use
    if start_report(meta) is None:
      return None  # it does not say how its replay started: replayed again, never taken as started as recorded
    if recorded_extent(meta) is None:
      return None  # it does not say what its recording holds: replayed again, never taken as covering its window
    signals = read_signals(out_dir / "signals.npz", meta.get("signals_sha256"))
  # (signals that do not open are no result to take again: replayed, the worker reads the recording anew)
  return {**meta, SIGNALS: signals} if opens(signals) else None


NO_START_REPORT = "the replay's result does not say whether it started in the recorded state"


def start_report(meta: Mapping) -> list[str] | None:
  """What a replay's result says about not having started in the recorded state: a list, empty when it did.
  None when the result does not say. A result without it is not one of a replay that started as recorded."""
  said = meta.get("unsettled")
  return list(said) if isinstance(said, list) and all(isinstance(why, str) for why in said) else None


def unsettled(meta: Mapping) -> list[str]:
  said = start_report(meta)
  return [NO_START_REPORT] if said is None else said


NO_EXTENT = "the replay's result does not say what its recording holds, so the window is not known to be recorded"


def recorded_extent(meta: Mapping) -> list[int] | None:
  """[first, last] message of the recording a replay was given, in ns, as its result says it. None when it does not."""
  said = meta.get("recorded_ns")
  if isinstance(said, list) and len(said) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in said) and said[0] <= said[1]:
    return said
  return None


def recording_covers(meta: Mapping, scenario: Mapping) -> list[str]:
  """Why a replay's recording is not known to hold the scenario's whole window: nothing when it does.

  A worker says what the recording it was given holds, from its first message to its last (recorded_ns). The
  window has to lie inside that. A window that runs past the end of the recording by less than a series may
  end before a window's end would otherwise be judged on the last values there were, held: the truck standing
  where it last stood, a request in force that was never made. A result that does not say what its recording
  holds, a kept one of an earlier gate included, is not known to cover anything."""
  said = recorded_extent(meta)
  if said is None:
    return [NO_EXTENT]
  first, last = (int(round(float(x) * 1e9)) for x in scenario["window"])
  out = []
  if said[0] > first:
    out.append(f"the recording begins {(said[0] - first) / 1e9:.3f} s after the window does")
  if said[1] < last:
    out.append(f"the recording ends {(last - said[1]) / 1e9:.3f} s before the window does: nothing of the window after that was recorded")
  return out


def kill_group(proc: subprocess.Popen) -> None:
  """The worker's sandbox, and with it every process started in it: also one that left the worker's group."""
  try:
    os.killpg(proc.pid, signal.SIGKILL)
  except (ProcessLookupError, PermissionError):
    pass


# the signals of a result, kept in memory beside its meta and never written with it; and, for a worker that
# failed, what it had kept of the recording alone
SIGNALS = "signals"
RECORDED = "recorded_signals"
NOT_WHOLE = "the worker did not read the recording to its end: a replay of part of a recording is not taken"
NOT_SAID_WHOLE = "the worker did not say that it read the recording to its end: a result without that word is not taken"
UNREADABLE = "the replay output could not be read: it does not open as an archive of arrays"
NOT_KEPT = "the replay's result could not be written where results are kept, so the replay is not taken"
NOT_WRITTEN = "the gate could not write where this replay works, so there is no replay"
LOG_DRAIN_S = 10.0


def copy_redacted(source, log_path: Path, recordings: Recordings, key: tuple | None = None, said: dict | None = None) -> None:
  """What the worker and its processes print, line by line, with identification numbers taken out before a
  line reaches the disk. The raw output is never in a file, so a run that is interrupted leaves none behind.

  A number is recognised by its shape, which a number run together with other letters or digits does not
  have. The worker knows the car's own number and says so on a line of its own; that line is not written, and
  from then on the number is taken out wherever it stands in what this worker writes. That the run knows the car
  (and may reuse a kept result of its recording) is not settled here, by a line on a pipe: work_in settles it
  when the worker has ended well in a sandbox that was confirmed. said notes what this worker said. Until that line comes the number is not known and
  cannot be looked for: a line written before it, or by a worker that never read the car, is written without
  any run of letters and digits that could hold the number. The same goes for a car the recording gives no
  number for. key names the recording, so the run knows whose
  car it was told of."""
  known = False
  with open(log_path, "w", opener=private.owner_only) as log:
    try:
      for raw in iter(source.readline, b""):
        line = raw.decode(errors="replace")
        if line.startswith(READ_LINE):
          # of which bytes the worker says what it says of the car: noted, never written
          with contextlib.suppress(ValueError):
            read = json.loads(line[len(READ_LINE):])
            if said is not None and isinstance(read, dict):
              said["read"], said["whole"] = read.get("segments_sha256"), read.get("whole") is True
          continue
        if line.startswith(KEEP_OUT_LINE):
          # numbers to keep out, and nothing more: they do not say whose car the recording is
          with contextlib.suppress(ValueError):
            texts = json.loads(line[len(KEEP_OUT_LINE):])
            recordings.learn(texts if isinstance(texts, list) else [])
          continue
        if line.startswith(SECRETS_LINE):
          with contextlib.suppress(ValueError):
            texts = json.loads(line[len(SECRETS_LINE):])
            recordings.learn(texts if isinstance(texts, list) else [])
            # a car without a number on record is not a car whose number is known: nothing can be looked for
            # by value then, and what is written about it stays as careful as before the line came
            if isinstance(texts, list) and any(isinstance(text, str) and len(text) >= 6 for text in texts):
              known = True
              if said is not None:
                said["told"] = True  # this worker read the car and named its number: said, for this worker alone
            elif texts == [] and said is not None:
              said["none"] = True
          continue
        log.write(redact(line, recordings.secrets()) if known else redact_unknown(line, recordings.secrets()))
        log.flush()
      if said is not None:
        said["end"] = True  # every line the worker wrote was read: the pipe ended, and nothing stopped this before it did
    except (OSError, ValueError):
      pass  # the pipe went away with the worker, or a line could not be written: what was said is not all of it


def why(error: OSError) -> str:
  """What went wrong with a file, without its name: the name is a place of the run, and may hold what a report does not."""
  return os.strerror(error.errno) if error.errno else type(error).__name__


def run_worker(build: dict, scenario: dict, work: Path, reuse: bool, timeout_s: float, recordings: Recordings, own_recording: bool = False,
               made_recording: bool = False) -> dict:
  """One replay (replay_once), and never an error of the run for a file that could not be written: a disk that is
  full, or a directory that cannot be written to, leaves this replay without a result, and the scenario NOT RUN.
  What the other replays found, and what any worker read of the road, is still reported."""
  try:
    return replay_once(build, scenario, work, reuse, timeout_s, recordings, own_recording, made_recording)
  except OSError as e:
    return {"status": "error", "error": f"{NOT_WRITTEN}: {why(e)}", "seconds": None}


def replay_once(build: dict, scenario: dict, work: Path, reuse: bool, timeout_s: float, recordings: Recordings, own_recording: bool = False,
                made_recording: bool = False) -> dict:
  """One replay. The result counts only when this invocation's worker exited cleanly and wrote it: it names
  the nonce handed to that worker, and the signals file has the digest it reports.

  The worker runs in a directory of this invocation alone, under a name nothing else knows. Its job file, its
  result and its signals are read from there, so another run of the gate that uses the same work directory and
  replays the same scenario cannot hand this one its job or its output. What is kept for later runs is written
  once the result has been checked, result and signals as a pair."""
  out_dir = replay_dir(work, build, scenario)
  # (asked again where it is used: the place was looked at before the run wrote anything, and is the same question now)
  isolation.given_paths([out_dir])
  private.make_dirs(out_dir)  # (each one this makes is its owner's alone; one that is there is left as it is)
  job = {k: scenario[k] for k in ("id", "segments", "window") if k in scenario}
  job.update({k: scenario[k] for k in ("params", "pre_roll_s", "post_roll_s", "warm_start", "car_state_from", "fingerprint") if k in scenario})
  job.update(build=build["label"], wire_profiles=WIRE_PROFILES)
  job.update(own_recording=bool(own_recording), made_recording=bool(made_recording))
  key = reuse_key(build, job, recordings)
  car = tuple(job["segments"])
  meta_path, signals_path = out_dir / "meta.json", out_dir / "signals.npz"
  if reuse:
    earlier = reusable(out_dir, key)
    if earlier is not None and tree_changed(build) is None:
      # no worker replays, so none tells this run the car's number: ask for that alone
      identify(build, job, out_dir, timeout_s, recordings)
      # A kept result is taken only when a worker of this run, in this run's sandbox, read the recording now
      # and said whose car it is, and the recording still is the one that was read. Else it is replayed.
      # And the tree is read once more, last of all: the worker that was asked ran in it, and what is kept is
      # this build's only while the tree still is what the gate named the build by. Nothing is taken either
      # for a replay the sandbox would refuse to run: one with anything it is given in the host's
      # shared memory. The worker that was asked may have been the other build's. The places are the ones
      # a replay of this build is given, all of them: its interpreter and the installation that resolves to.
      told = (recordings.knows(car) or recordings.has_none(car)) and recordings.still(car)
      if told and tree_changed(build) is None and isolation.host_shared_memory(isolation.replay_places([out_dir], reads(build, job), build["tree"])) is None:
        return {**earlier, "reused": True}
  # whatever an earlier run left is gone before this one starts, and is never given this run's key
  with published(out_dir):
    for stale in (meta_path, signals_path):
      stale.unlink(missing_ok=True)

  nonce = secrets.token_hex(16)
  own = out_dir / f"run-{nonce}"
  private.make_dir(own)  # the worker's own: its job, its log, its result, and whatever else it writes there
  said: dict = {}
  try:
    meta, signals, failure, recorded = replay_in(own, build, job, nonce, timeout_s, recordings, said)
    # A worker that says it did not read its recording to the end has replayed part of it. The worker refuses
    # that itself; a result that comes with such a line all the same is not taken here either. Nor is one from
    # a worker that never said: that it read the recording to its end is what it has to say, and a result
    # without that word is not known to be of the whole recording.
    whole = said.get("whole") is True
    if failure is None and not whole:
      signals, failure = None, (NOT_WHOLE if "whole" in said else NOT_SAID_WHOLE)
    if not whole:
      # (and neither is what it kept of the recording by itself the recording, for what the truck did on the road)
      recorded = {}
    # An output that does not open is no result, though its digest is the one the result names. It is refused
    # here, where the worker's own read of the recording is at hand, and so it is never kept: a later run that
    # took it again would have nothing of what this build read of the road.
    if failure is None and not opens(signals):
      signals, failure = None, UNREADABLE
    # the worker ran in the tree as it is now: a result is this build's only if the tree still is
    changed = tree_changed(build)
    if changed is not None:
      signals, failure = None, changed + (f" ({failure})" if failure else "")
    if failure is not None or signals is None:
      # What a failed worker wrote is cleared by the number only when that very worker read the car and named
      # it, and the recording still is the one this run read. A number another worker named is some other
      # reading's: this worker may have read another car, and then nothing here knows what to look for.
      said["sure"] = bool(recordings.still(car) and said.get("told"))
      hide = redact if said["sure"] else redact_unknown
      out = {"status": "error", "error": hide(str(failure), recordings.secrets()), "seconds": meta.get("seconds")}
      # (a failure that cannot be written down is a failure all the same: nothing was kept of this replay, see above)
      with contextlib.suppress(OSError), published(out_dir):
        signals_path.unlink(missing_ok=True)
        write_json(meta_path, out, recordings.secrets(), unknown=not said["sure"])
      # what the worker had read of the recording before it failed, for this run only: it is never kept
      return {**out, **recorded}
    meta["key"], meta["isolation"] = key, SANDBOX.mark()
    try:
      with published(out_dir):
        write_whole(signals_path, signals)
        write_json(meta_path, meta, recordings.secrets(), unknown=not recordings.knows(car))
    except OSError as e:
      # A result and its signals are kept as a pair or not at all, and a replay whose result could not be kept is
      # not taken: half of a pair is nothing a later run may find. What its worker read of the road is this
      # run's all the same, and is reported.
      with contextlib.suppress(OSError), published(out_dir):
        for half in (meta_path, signals_path):
          half.unlink(missing_ok=True)
      return {"status": "error", "error": f"{NOT_KEPT}: {why(e)}", "seconds": meta.get("seconds"), **recorded}
    # (with the recording's side as the worker kept it by itself, for this run only: where the signals turn out
    # not to open, it is what this build read of the road. It is never kept.)
    return {**meta, SIGNALS: signals, **{k: v for k, v in recorded.items() if k == RECORDED}}
  finally:
    # The log, filtered as it was written, and what the worker kept of a failure stay beside the result. The
    # worker filters what it keeps; it is filtered here again, because nothing leaves the run's directory raw.
    # Each is the file under its name in the worker's directory, which the worker could write in: a link it left
    # under one of them is not followed and not kept. The gate would read through it outside the sandbox, and keep
    # under its own name whatever of the user's the link points at.
    with contextlib.suppress(OSError):
      if stat.S_ISREG(os.lstat(own / "worker.log").st_mode):
        os.replace(own / "worker.log", out_dir / "worker.log")
    sure = said.get("sure", bool(said.get("told")))
    for kept in own.glob("*.stderr.txt"):
      with contextlib.suppress(OSError):
        left = io.TextIOWrapper(io.BytesIO(private.read_bytes(kept)), errors="replace").read()
        write_whole(out_dir / kept.name, (redact if sure else redact_unknown)(left, recordings.secrets()).encode())
    shutil.rmtree(own, ignore_errors=True)


def replay_dir(work: Path, build: Mapping, scenario: Mapping) -> Path:
  """Where one replay works and its result is kept."""
  return work / build["role"] / directory_name(scenario["id"])


def identify(build: dict, job: dict, out_dir: Path, timeout_s: float, recordings: Recordings) -> None:
  """Have a worker read the car of a job's recording and tell this run its identification number, once per
  recording and run; if this build's worker cannot, the other build's is asked when its result is reused.
  Nothing of it is kept: the number stays in memory, the worker's directory is removed."""
  key = tuple(job["segments"])
  # one at a time: a recording one build has told of is not asked for again, one it could not tell of is
  with recordings.asking:
    if recordings.knows(key) or recordings.has_none(key):
      return
    own = out_dir / f"identify-{secrets.token_hex(16)}"
    private.make_dir(own)
    try:
      # the worker's line with the number is what counts: work_in notes whether it came
      work_in(own, build, {"identify": True, "id": job["id"], "segments": job["segments"], "out_dir": str(own), "tell_runner": True},
              timeout_s, recordings)
      recordings.still(key)  # told of the recording as it was read at the run's start, or of no recording at all
    finally:
      shutil.rmtree(own, ignore_errors=True)


def replay_in(own: Path, build: dict, job: dict, nonce: str, timeout_s: float, recordings: Recordings, said: dict | None = None
              ) -> tuple[dict, bytes | None, str | None, dict]:
  """Run the worker in this invocation's directory: its result, its signals, why there is none, and what it
  kept of the recording alone when there is none."""
  segments = [recordings.identity(s) for s in job["segments"]]
  job = {**job, "out_dir": str(own), "nonce": nonce, "tell_runner": True}
  failure = work_in(own, build, job, timeout_s, recordings, said)
  return checked_result(own, nonce, segments, failure)


def private_file(path: Path, text: str) -> None:
  """Write a file only its owner reads, as a new file of that name. Whatever had the name before is taken
  away first and never written to or through: a file left there keeps the mode it had, and a link would send
  the text to where it points. A name that is taken again before the file is made is an error (OSError)."""
  try:
    os.unlink(path)
  except FileNotFoundError:
    pass
  with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, private.FILE), "w") as f:
    f.write(text)


def work_in(own: Path, build: dict, job: dict, timeout_s: float, recordings: Recordings, said: dict | None = None) -> str | None:
  """Run the worker on a job in a directory of its own, to its end, in a sandbox of its own (isolation.py).
  Returns why it failed, or None."""
  job_path = own / "job.json"
  car = tuple(job["segments"])
  env = {**os.environ, "PYTHONPATH": build["tree"], "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
  env.pop("OPENPILOT_PREFIX", None)
  # temporary files go to the replay's own /tmp, which is bounded and gone with it, and nowhere on the host
  for name in ("TMPDIR", "TEMP", "TMP"):
    env.pop(name, None)
  failure = None
  heard: dict = {} if said is None else said
  drained = False
  try:
    private_file(job_path, json.dumps(job))  # it holds the device params
    # what the replay reads: the worker and what stands beside it, the interpreter, the recordings
    command, failure = SANDBOX.command([build["python"], str(WORKER), str(job_path)], own, build["tree"], reads(build, job))
    proc = None if command is None else recordings.start(command, cwd=build["tree"], env=env, stdout=subprocess.PIPE,
                                                         stderr=subprocess.STDOUT, start_new_session=True)
    if command is None:
      pass  # no sandbox, no worker
    elif proc is None:
      failure = "the run was stopped before this replay started"
    else:
      copier = threading.Thread(target=copy_redacted, args=(proc.stdout, own / "worker.log", recordings, car, heard), daemon=True)
      copier.start()
      try:
        # the worker's own status, and whether it ran isolated, are in the sandbox's receipt
        failure = SANDBOX.failure(own, proc.wait(timeout=timeout_s))
      except subprocess.TimeoutExpired:
        failure = f"worker timed out after {timeout_s:g} s"
      finally:
        kill_group(proc)
        proc.wait()
        recordings.done(proc)
        # every process that held the pipe is gone with the group; one that left the group cannot hold the run up
        copier.join(LOG_DRAIN_S)
        drained = not copier.is_alive()
        if proc.stdout is not None and drained:
          proc.stdout.close()
  except OSError as e:
    failure = f"worker could not be started: {e}"
  finally:
    job_path.unlink(missing_ok=True)
    # Whose car the recording is counts for the run only from a worker that ended well in a sandbox whose
    # receipt was verified, and whose every line has been read: not from a line that came before the worker
    # failed, was killed, or turned out to have run with no sandbox confirmed.
    heard = heard if failure is None and drained and heard.get("end") is True and read_as_known(heard, job["segments"], recordings) else {}
    if heard.get("told"):
      recordings.told(car)
    elif heard.get("none"):
      recordings.has_none(car, True)
    if not recordings.knows(car):
      recordings.told(car, False)
  return failure


def reads(build: dict, job: dict) -> list:
  """What a replay of this build reads of the host: the worker and what stands beside it, the build's
  interpreter and the installation it resolves to, the recordings that are files here."""
  return [WORKER.parent, build["python"], Path(os.path.realpath(build["python"])).parent.parent, *(s for s in job["segments"] if "://" not in s)]


def read_as_known(heard: dict, segments: list, recordings: Recordings) -> bool:
  """Whether what a worker said of a recording's car was said of the recording this run knows: it named the
  digest of every segment as it read them, each read to its end, and they are the digests this run first
  read. A worker that does not say what it read, read part of it, or read other bytes has told the run
  nothing of the car. (A recording that is fetched has no digest here; nothing kept of one is ever reused.)"""
  read = heard.get("read")
  if heard.get("whole") is not True or not isinstance(read, list) or len(read) != len(segments):
    return False
  if not all(isinstance(d, str) and len(d) == 64 for d in read):
    return False
  return all(known is None or known == got for known, got in zip((recordings.identity(s) for s in segments), read, strict=True))


def checked_result(own: Path, nonce: str, segments: list, failure: str | None) -> tuple[dict, bytes | None, str | None, dict]:
  """What a worker left in its directory, taken only if it is this run's and whole: its result, its signals,
  why there are none, and the recording's side by itself if the worker got that far.

  The recording's side is taken under the same conditions as a result: something the worker wrote names this
  run's nonce, the digest of the file and the recording bytes it read, and those are the bytes this run knows.
  That is its result, or, from a worker that died before it wrote one, the receipt it left when it had read
  the recording.

  It is taken whether or not the signals are. The worker wrote it before it replayed anything, under a digest of
  its own, and what the truck did on the road does not depend on what became of the replay: signals that are
  taken here and cannot be opened later, or that are not taken after all because the build's tree changed while
  the worker ran, leave the recording's side what it was."""
  def segments_of(source: dict) -> tuple[bool, bool]:
    read = source.get("segments_sha256")
    named = isinstance(read, list) and len(read) == len(segments) and all(isinstance(d, str) and len(d) == 64 for d in read)
    return named, named and any(known is not None and known != got for known, got in zip(segments, read, strict=True))

  found = read_json(own / "meta.json")
  meta: dict = found if found is not None and found.get("nonce") == nonce else {}
  signals = None
  named, changed = segments_of(meta)
  if failure is None and not meta:
    failure = "worker wrote no result for this run, see worker.log"
  elif meta and meta.get("status") != "ok":
    failure = f"{meta.get('error') or 'worker reported an error'}" + (f" ({failure})" if failure else "")
  elif failure is None:
    signals = read_signals(own / "signals.npz", meta.get("signals_sha256"))
    if signals is None:
      failure = "the signals file is not the one this run's worker wrote"
    elif not named:
      signals, failure = None, "the worker did not name the recording bytes it read"
    elif changed:
      # the digest this run took of the recording is the one its replays are kept and compared under
      signals, failure = None, "the recording is not the one this run first read: it changed while the gate ran"
  recorded: dict = {}
  # A result of this run speaks for the worker, whatever it says. The receipt speaks only for a worker that
  # left no result: it is never a second chance for what a result does not vouch for.
  source = meta
  if not meta:
    receipt = read_json(own / RECEIPT)
    source = receipt if receipt is not None and receipt.get("nonce") == nonce else {}
  named, changed = segments_of(source)
  data = read_signals(own / "recording.npz", source.get("recording_sha256")) if named and not changed else None
  if data is not None:
    recorded = {RECORDED: data, "segments_sha256": source["segments_sha256"]}
  return meta, signals, failure, recorded


def replay_mismatch(base: dict, cand: dict) -> str | None:
  """The two replays have to be of the same car, read the same way."""
  if base.get("segments_sha256") != cand.get("segments_sha256") or not base.get("segments_sha256"):
    return "the two builds did not read the same recording bytes"
  for field, what in (("brand", "brand"), ("fingerprint", "recorded car"), ("replayed_fingerprint", "car each build settled on"),
                      ("wire", "wire signals")):
    if base.get(field) != cand.get(field):
      return f"the two builds disagree on the {what}: baseline {base.get(field)}, candidate {cand.get(field)}"
  return None


def not_its_commit(build: Mapping) -> str:
  """Why a build's tree is not simply the commit it names, or "" when it is. A tree with changes that are not
  committed, or one git does not know, is not the build that commit made."""
  if not build.get("commit"):
    return "its tree is not a git checkout"
  if not build.get("identity"):
    return f"its tree could not be verified against its commit ({build.get('identity_missing') or 'it has no identity'})"
  if build.get("dirty", True):
    return "its tree has changes that are not committed, or a submodule that is not at the commit it records"
  return ""


def made_recording(scenario: Mapping, build: Mapping) -> bool:
  """This build is verifiably the build that made the scenario's recording: at the commit the manifest names,
  with nothing changed in its tree."""
  return compare.same_commit(scenario.get("recorded_commit"), build.get("commit")) and not not_its_commit(build)


def own_recording(scenario: Mapping, builds: Mapping[str, Mapping]) -> bool:
  """Every build of this comparison is the build that made the scenario's recording: at the commit the
  manifest names, with nothing changed in its tree. Only then is controller state the recording holds (the
  integral term) state of the builds replayed, and only then is it given.

  Given to another build it would stand in for that build's own state. Given to one build of two it would
  start the two from different places, and the difference would be the gate's. So two different builds are
  each replayed from what their own run-in before the window produces."""
  made_by = scenario.get("recorded_commit")
  return bool(made_by) and all(made_recording(scenario, build) for build in builds.values())


def recorded_misses(scenario: dict, manifest: dict, metas: Mapping[str, dict | None], commits: dict) -> list[dict]:
  """Limits the truck missed in the recording, from the replays of the scenario there are (role -> its result).
  They are a finding about the road, and one worker that read the recording is enough to make it, also one whose
  replay failed after that.

  Every output there is is read, and not the first alone: the build that made the recording is held to what it
  read of it itself, and where the two builds read the recording differently a miss that either read shows is
  kept and says so (compare.misses). The other build's output does not stand in for it and take the miss away."""
  reads = {}
  for role in compare.ROLES:
    meta = metas.get(role) or {}
    # A whole result, and what the worker kept of the recording by itself before it replayed anything. The
    # second is all there is from a worker that failed later, or whose tree changed under it. And it stands in
    # for the first where that cannot be opened or worked on: the build's own read of the road is not lost with
    # its replay, and the other build's read does not take its place.
    for data in ((meta.get(SIGNALS) if meta.get("status") == "ok" else None), meta.get(RECORDED)):
      arrays = arrays_of(data)
      if arrays is None:
        continue
      try:
        sig = Signals(arrays)
        compare.recorded_out_of_bounds(scenario, manifest, {role: sig}, commits)  # (an output that cannot be worked on is none)
      except Exception:  # (whatever it is that cannot be done with it: the next read of this build is asked, see above)
        continue
      reads[role] = sig
      break
  return compare.recorded_out_of_bounds(scenario, manifest, reads, commits) if reads else []


def load_declarations(args) -> list[Mapping]:
  """Declared changes, from the file and the command line. Each one names its scenarios and its metrics in so
  many words; one that leaves either out is refused, so nothing is declared by omission."""
  declared: list[Mapping] = []
  try:
    if args.declarations:
      try:
        listed = manifest_lib.loads(Path(args.declarations).read_text())
      except (OSError, ValueError) as e:
        raise compare.DeclarationError(f"{args.declarations} cannot be read as JSON: {e}") from e
      declared.extend(compare.check_declarations(listed))
    for item in args.declare:
      scope, colon, metric = item.partition(":")
      if not colon or not scope.strip() or not metric.strip():
        raise compare.DeclarationError(f"--declare {item!r}: give KIND:METRIC, both parts (a glob such as '*' has to be written out)")
      declared.append({"kind": scope, "metric": metric, "reason": "declared on the command line"})
    return compare.check_declarations(declared)
  except compare.DeclarationError as e:
    raise SystemExit(f"declarations: {e}") from e


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--check-report", metavar="DIR", help="only check that report.json and report.md in DIR are of one run, and exit")
  parser.add_argument("--manifest", help="scenario manifest (JSON), kept outside the repository")
  parser.add_argument("--baseline", help="built tree of the baseline build, optionally TREE=label")
  parser.add_argument("--candidate", help="built tree of the candidate build, optionally TREE=label")
  parser.add_argument("--out", help="directory for report.md and report.json")
  parser.add_argument("--work", help="directory for replay outputs (default: OUT/work)")
  parser.add_argument("--jobs", type=int, default=max((os.cpu_count() or 4) // 3, 1), help="replays to run at once; fewer where their memory limits need it")
  parser.add_argument("--only", action="append", default=[], help="only scenarios whose id or kind matches this glob (repeatable)")
  parser.add_argument("--declare", action="append", default=[], metavar="KIND:METRIC", help="a change this build means to make; globs allowed (repeatable)")
  parser.add_argument("--declarations", help="JSON list of {kind|scenario, metric, reason}")
  parser.add_argument("--reuse", action="store_true",
                      help="reuse replay outputs in the work directory when build, recordings, scenario and worker are unchanged")
  parser.add_argument("--strict", action="store_true", help="also fail on bounds the baseline misses as well")
  parser.add_argument("--release", action="store_true",
                      help="a verdict to release on: both trees have to be unmodified checkouts, and a scenario is judged only when a "
                      + "build of this run made its recording, so that its replay is held against the recording")
  parser.add_argument("--timeout", type=float, default=900, help="seconds allowed per replay")
  args = parser.parse_args(argv)
  if args.check_report:
    # (asked about like any place a run is given, and the files it reads there with it; a check writes nothing)
    isolation.given_paths([args.check_report, *(Path(args.check_report) / name for name in (report_lib.LOCK, "report.json", "report.md"))])
    problem = report_lib.pair_problem(Path(args.check_report))
    print(problem or "report.json and report.md are of one run")
    return 2 if problem else 0
  missing = [f"--{name}" for name in ("manifest", "baseline", "candidate", "out") if not getattr(args, name)]
  if missing:
    parser.error(f"the following arguments are required: {', '.join(missing)}")

  isolation.given_paths([args.manifest, args.out, args.work])  # (each tree: describe_build)
  manifest = manifest_lib.load(args.manifest)
  scenarios = manifest["scenarios"]
  if args.only:
    scenarios = [s for s in scenarios if any(fnmatch.fnmatch(s["id"], g) or fnmatch.fnmatch(s["kind"], g) for g in args.only)]
  if not scenarios:
    raise SystemExit("no scenarios selected")
  builds = {"baseline": describe_build(args.baseline, "baseline"), "candidate": describe_build(args.candidate, "candidate")}
  untrusted = {role: not_its_commit(build) for role, build in builds.items()}
  if args.release and any(untrusted.values()):
    raise SystemExit("--release: " + "; ".join(f"the {role} cannot be named by a commit: {why}" for role, why in untrusted.items() if why))
  out_dir = Path(args.out).resolve()
  work = Path(args.work).resolve() if args.work else out_dir / "work"
  # Every place this run writes is asked about before it writes anything, the ones it works out for itself
  # included: where the replays work when that was not given, and below it the directory of each build and of
  # each replay. Any of them may be there already, as a link to somewhere else. So may the files the run keeps
  # in them under names of its own, the locks first of all: the report and its lock, and each replay's lock,
  # result, signals and log. They are asked about as files, by those names.
  kept_apart(scenario["id"] for scenario in scenarios)  # (before anything is written anywhere)
  replays = [replay_dir(work, build, scenario) for scenario in scenarios for build in builds.values()]
  isolation.given_paths([out_dir, work, *(work / build["role"] for build in builds.values()), *replays,
                         *(out_dir / name for name in (report_lib.LOCK, "report.json", "report.md")),
                         *(replay / name for replay in replays for name in KEPT)])
  declared = load_declarations(args)
  for place in dict.fromkeys((out_dir, work)):
    # The gate makes what it writes for its owner alone and changes the mode of nothing it finds (private.py):
    # a directory that was there and is open to others stays open, with whatever earlier runs left in it.
    mode = private.open_to_others(place)
    if mode is not None:
      print(f"note: {place} was there before this run and is open to others (mode {mode}). The gate does not change it: "
            + "what it writes there now only its owner can read, what was there before is as open as it was", file=sys.stderr, flush=True)
  started = datetime.datetime.now(datetime.UTC)

  tasks = [(build, scenario) for scenario in scenarios for build in builds.values()]
  asked, args.jobs = args.jobs, isolation.most_at_once(max(args.jobs, 1))
  if args.jobs != asked:
    print(f"{args.jobs} replays at once and not {asked}: each may hold its own shared memory up to a limit", flush=True)
  print(f"{len(scenarios)} scenarios x 2 builds, {args.jobs} at once", flush=True)
  recordings = Recordings()  # of this run only
  # Whose car a recording is, a run knows only from a worker of its own that read it and said so (work_in), and
  # work_in is also where a recording is noted as one nobody told of. A replay that ends before it has a worker
  # never comes there: its directory cannot be made, its lock is a link, the disk is full. Where every replay
  # of a recording ends so, nothing had noted the recording at all, and the report was written as one of a run
  # that knows every car it wrote about. So each recording that was selected is one nobody has told of from
  # before the first replay is scheduled, and stays that until a worker tells of it (Recordings.unidentified).
  for scenario in scenarios:
    recordings.told(tuple(scenario["segments"]), False)
  pool = ThreadPoolExecutor(max_workers=args.jobs)
  try:
    futures = [pool.submit(run_worker, build, scenario, work, args.reuse, args.timeout, recordings, own_recording(scenario, builds),
                           made_recording(scenario, build))
               for build, scenario in tasks]
    # an interrupt, here or in any replay's thread, ends the run at once and not when the replays before it are done
    finished, _ = wait(futures, return_when=FIRST_EXCEPTION)
    for future in finished:
      future.result()  # raises what stopped it, before anything waits for a replay that is still going
    metas = [future.result() for future in futures]
  except BaseException:
    # no replay is left running behind the gate, and none is started after this
    recordings.stop()
    pool.shutdown(wait=False, cancel_futures=True)
    raise
  pool.shutdown()
  by_task = {(build["role"], scenario["id"]): meta for (build, scenario), meta in zip(tasks, metas, strict=True)}

  commits = {role: build["commit"] for role, build in builds.items()}
  results = []
  for scenario in scenarios:
    errors = [f"{role}: {by_task[(role, scenario['id'])].get('error', 'failed')}" for role in builds if by_task[(role, scenario["id"])].get("status") != "ok"]
    if not errors:
      mismatch = replay_mismatch(by_task[("baseline", scenario["id"])], by_task[("candidate", scenario["id"])])
      errors = [mismatch] if mismatch else []
    if errors:
      found = recorded_misses(scenario, manifest, {role: by_task[(role, scenario["id"])] for role in builds}, commits)
      results.append({"id": scenario["id"], "kind": scenario["kind"], "verdict": "NOT RUN", "error": "; ".join(errors), "recorded_out_of_bounds": found})
      continue
    try:
      # the bytes each replay's digest was checked on, not the files again
      opened = {role: arrays_of(by_task[(role, scenario["id"])][SIGNALS]) for role in builds}
      closed = [role for role, arrays in opened.items() if arrays is None]
      if closed:
        raise ValueError("; ".join(f"{role}: {UNREADABLE}" for role in closed))
      sides = {role: Signals(arrays) for role, arrays in opened.items() if arrays is not None}
      result = compare.evaluate(scenario, manifest, sides["baseline"], sides["candidate"], declared, commits, args.strict, untrusted, args.release,
                                {role: unsettled(by_task[(role, scenario["id"])]) for role in builds},
                                {role: recording_covers(by_task[(role, scenario["id"])], scenario) for role in builds})
    except Exception as e:
      # One output that cannot be opened does not take what the other shows of the road with it. Nor does one that
      # opens and cannot be worked on, whatever the comparison meets in it: the scenario is not judged, the run
      # goes on to its report, and what each worker read of the road is in it. (An error the comparison is not
      # known to make of an output is named by its kind, so that it is not taken for an ordinary one.)
      found = recorded_misses(scenario, manifest, {role: by_task[(role, scenario["id"])] for role in builds}, commits)
      known = isinstance(e, OSError | ValueError | EOFError)
      results.append({"id": scenario["id"], "kind": scenario["kind"], "verdict": "NOT RUN",
                      "error": "the replay output could not be read: " + (str(e) if known else f"the comparison failed on it ({type(e).__name__}: {e})"),
                      "recorded_out_of_bounds": found})
      continue
    result["replay_notes"] = {role: by_task[(role, scenario["id"])].get("notes", []) for role in builds}
    results.append(result)
  for scenario, result in zip(scenarios, results, strict=True):
    # the bytes of the recording that were replayed, as the workers read them: what the verdict is about
    read = [by_task[(role, scenario["id"])].get("segments_sha256") for role in builds]
    result["recording_sha256"] = next((r for r in read if isinstance(r, list) and all(isinstance(d, str) for d in r)), None)

  not_run = [r for r in results if r["verdict"] == "NOT RUN"]
  invalid = [r for r in results if r["verdict"] == "INVALID"]
  failed = [r for r in results if r["verdict"] == "FAIL"]
  warnings = not_replayed_warnings(builds["baseline"], builds["candidate"])
  for role, build in builds.items():
    if build["identity"] is None:
      warnings.append(f"the {role} tree has no identity ({build['identity_missing']}), so none of its replays can be reused")
  unverified = [r for r in results if r.get("fidelity_established") is False]
  if unverified and not args.release:
    warnings.append(f"for {len(unverified)} of {len(results)} scenarios no unmodified build of this run made the recording, or the replay of the "
                    + "one that did is not shown to reproduce it. Where none made it they are compared build against build only. This is not "
                    + "a verdict to release on: see --release.")
  unknown = recordings.unidentified
  if unknown:
    warnings.append(f"the recorded car could not be read for {unknown} recordings, so an identification number run together with other "
                    + "text cannot be looked for in what this run wrote: every run of 17 or more letters and digits is withheld from "
                    + "this report and from what is kept of those replays, except the commits and digests the gate writes itself")
  report = {
    "verdict": "NOT RUN" if not_run else "INVALID" if invalid else "FAIL" if failed else "PASS",
    "builds": {role: {k: build[k] for k in ("label", "commit", "dirty", "identity")} for role, build in builds.items()},
    "manifest": {"name": manifest.get("name", ""), "digest": manifest_lib.content_digest(manifest, scenarios)},
    "release": args.release,
    "declared": declared,
    "strict": args.strict,
    "warnings": warnings,
    "counts": {"scenarios": len(results), "pass": sum(r["verdict"] == "PASS" for r in results), "fail": len(failed), "invalid": len(invalid),
               "not_run": len(not_run), "known_out_of_bounds": sum(bool(r.get("existing")) for r in results),
               "recorded_out_of_bounds": sum(bool(r.get("recorded_out_of_bounds")) for r in results),
               "fidelity_not_established": len(unverified)},
    "results": results,
    # everything that may differ between two identical runs stays under "run"
    "run": {"started": started.isoformat(), "seconds": round((datetime.datetime.now(datetime.UTC) - started).total_seconds(), 1), "jobs": args.jobs,
            "replay_seconds": {f"{role}/{sid}": meta.get("seconds") for (role, sid), meta in by_task.items()},
            "reused": sum(bool(meta.get("reused")) for meta in metas)},
  }
  try:
    json_path, md_path = report_lib.write(report, out_dir, recordings.secrets(), unknown=bool(unknown))
  except OSError as e:
    # (a place the report cannot be written to, a link where its lock belongs: no report, and no verdict to read)
    print(f"NOT RUN: the report could not be written: {why(e)}")
    return 2
  counts = report["counts"]
  known = f"{counts['known_out_of_bounds']} with a known bound failure"
  print(f"{report['verdict']}: {counts['pass']} pass ({known}), {counts['fail']} fail, {counts['invalid']} could not be judged, "
        + f"{counts['not_run']} not run in {report['run']['seconds']} s")
  print(md_path)
  print(json_path)
  return 2 if not_run or invalid else 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
