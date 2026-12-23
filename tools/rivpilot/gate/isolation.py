"""Each replay in a sandbox of its own: shared memory that ends with it, and processes that end with it.

A replay shares memory through /dev/shm and names pipes in /tmp by process number. The builds replayed are
historical: what they leave there, and the processes they leave running when a replay ends badly, cannot be
fixed in them. So the worker is started by bubblewrap (bwrap) with

  - /dev/shm and /tmp as new, empty file systems in memory of that worker alone, each held to a number of
    bytes and of files, and gone with the worker;
  - process numbers of its own: when the worker ends, by itself, by a timeout or because the gate is gone,
    every process it started is killed with it, also one that left the worker's group or session.

The first process inside, inbuild/isolated.py, confirms all of this before the worker is started and writes a
receipt beside the job. A replay without a receipt that confirms is not run and not counted. There is no other
way to start a worker: a host where this cannot be done replays nothing.
"""
import hashlib
import json
import os
import secrets
import shutil
from collections.abc import Iterable
from pathlib import Path

from tools.rivpilot.gate import private

WRAPPER = Path(__file__).resolve().parent / "inbuild" / "isolated.py"
RECEIPT = "isolation.json"
NOT_CONFIRMED = 96  # isolated.py's exit status when it did not start the worker

# What one replay may hold, chosen: (bytes, files). Measured on the development host inside the sandbox, over
# several hundred replays: /dev/shm under 3 MB in about 600 files at the end, and at most about 60 MB in about
# 850 files when looked at four times a second; /tmp at most about 12 kB in under 40 files with recordings on
# disk, about 11 MB when one is downloaded. Every replay prints both figures to its log, beside these limits.
SHM_LIMIT = (512 << 20, 65536)
TMP_LIMIT = (1 << 30, 65536)
LIMITS = {"/dev/shm": SHM_LIMIT, "/tmp": TMP_LIMIT}
# A replay is not counted when it was seen with less than this share of a limit left, at its end or at any
# look while it ran: it may have been refused memory without saying so.
HEADROOM = 1 / 16
# All replays running at once may be allowed this share of the host's memory together.
SHARE_OF_MEMORY = 0.5

UNSUPPORTED = "this host cannot isolate a replay, so none is run here: "


def memory_bytes() -> int | None:
  try:
    for line in Path("/proc/meminfo").read_text().splitlines():
      if line.startswith("MemTotal:"):
        return int(line.split()[1]) * 1024
  except (OSError, ValueError, IndexError):
    pass
  return None


def most_at_once(asked: int, memory: int | None = None) -> int:
  """How many replays may run at once: as many as asked for, unless their limits together would pass the
  share of the host's memory. One always may; where the memory is not known, only one."""
  memory = memory_bytes() if memory is None else memory
  each = sum(size for size, _ in LIMITS.values())
  allowed = int(memory * SHARE_OF_MEMORY) // each if memory else 1
  return max(1, min(asked, allowed))


def under(path: str, where: str) -> bool:
  return path == where or path.startswith(where + "/")


def passes_through(path: str | os.PathLike, root: str) -> bool:
  """Whether the way to this path leads through root: the path itself, where it ends up, or any link on the
  way that is kept there or points there. A link kept in root says where the path goes, and root is anyone's
  to write. More links than a path can have is taken as leading through it.

  The path is walked as it is written. A ".." is taken where the walk has come to, after the links before it
  were followed, and never struck out against the name before it: that name may be a link into root."""
  written = os.fspath(path)
  rest = [part for part in (written if os.path.isabs(written) else os.path.join(os.getcwd(), written)).split("/") if part not in ("", ".")]
  at, links = "/", 0
  while rest:
    part = rest.pop(0)
    if part in ("", "."):
      continue
    if part == "..":
      at = os.path.dirname(at)
      continue
    step = os.path.join(at, part)
    if under(step, root):
      return True
    if os.path.islink(step):
      links += 1
      if links > 40:
        return True
      target = os.readlink(step)
      rest = [*target.split("/"), *rest]
      at = "/" if os.path.isabs(target) else at
    else:
      at = step
  return False


HOST_SHM = "/dev/shm"


def host_shared_memory(paths: Iterable[str | os.PathLike], root: str | None = None) -> str | None:
  """The first of these places that is in the host's shared memory, or that is reached through it, or None. A
  replay is given nothing of it (Sandbox.command), so nothing kept is taken for a replay that would need it either.

  A place is looked at as it was written. Once a path has been made real or tidied, the links it went through
  and the ".." that came after them are gone from it: so whoever is given a path asks this before doing that
  (given_paths), and hands the path on as it was."""
  for path in paths:
    if "://" not in str(path) and in_shared_memory(path, root):
      return str(path)
  return None


def in_shared_memory(path: str | os.PathLike, root: str | None = None) -> bool:
  """Whether one place, as it is written, lies in the host's shared memory or is reached through it."""
  root = HOST_SHM if root is None else root
  return under(os.path.realpath(path), root) or passes_through(path, root)


def given_paths(paths: Iterable[str | os.PathLike | None]) -> None:
  """Refuse a run that was given a place in the host's shared memory, or one reached through it, for anything it
  reads or writes itself (a tree, where it writes, its manifest). Asked of the paths as they were given, before
  anything makes them real."""
  there = next((str(p) for p in paths if p and "://" not in str(p) and in_shared_memory(p)), None)
  if there is not None:
    raise SystemExit(f"{there} lies in the host's shared memory or is reached through it: a run is given nothing of it")


def replay_places(written: Iterable[str | os.PathLike], needed: Iterable[str | os.PathLike], cwd: str | os.PathLike) -> list:
  """Every place of the host a replay is given: what it writes, what it reads, where it runs, and the wrapper
  that starts it. One list, for the replay that is started and for the kept result that is taken in its place."""
  return [*written, *needed, cwd, WRAPPER.parent]


def write_token(path: Path, token: str) -> None:
  """The token a replay's receipt is recognised by, in a file that is its owner's alone whatever the umask (as
  everything the gate writes: see private.py)."""
  with open(path, "w", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
    f.write(token)


class Sandbox:
  def __init__(self, bwrap: str | None = None, writable: Iterable[str | os.PathLike] = ()):
    """writable: more of the host's /tmp a worker may write besides its own directory. The gate gives none."""
    self._bwrap = bwrap
    self._writable = tuple(writable)

  def bwrap(self) -> str | None:
    return self._bwrap or shutil.which("bwrap")

  def mark(self) -> dict:
    """What a replay was made under, kept with its result: a result is reused only under the same."""
    try:
      wrapper = hashlib.sha256(WRAPPER.read_bytes() + Path(__file__).read_bytes()).hexdigest()
    except OSError:
      wrapper = None
    return {"sandbox": "bwrap", "code": wrapper, "limits": {where: list(limit) for where, limit in LIMITS.items()}}

  def command(self, argv: list[str], own: Path, cwd: str, needed: Iterable[str | os.PathLike] = ()) -> tuple[list[str] | None, str | None]:
    """The command that runs argv isolated, with its receipt to be written in `own`; or why there is none.

    `needed` are the host's files the replay reads. Of a place that is replaced, exactly these are put back,
    to read and not to write; the replay's own directory is the one thing there it may write. Nothing of the
    host's shared memory is ever put back: a replay that needs a file there is not run."""
    bwrap = self.bwrap()
    if bwrap is None:
      return None, UNSUPPORTED + "bwrap (bubblewrap) is not installed"
    try:
      for where in LIMITS:
        if os.path.realpath(where) != where or not os.path.isdir(where):
          return None, UNSUPPORTED + f"{where} is not a directory of its own"
      host = {"devices": {where: os.stat(where).st_dev for where in LIMITS},
              "pid_ns": os.readlink("/proc/self/ns/pid"), "mnt_ns": os.readlink("/proc/self/ns/mnt")}
      kept: dict[str, list[str]] = {where: [] for where in LIMITS}
      binds: list[tuple[str, str]] = []
      written = [os.path.realpath(p) for p in (own, *self._writable)]
      wanted = []
      there = host_shared_memory(replay_places(written, needed, cwd))
      if there is not None:
        return None, f"a replay is given nothing of the host's shared memory, and {there} is there: it is not run"
      for path in replay_places(written, needed, cwd):
        real = os.path.realpath(path)
        if under(real, "/tmp") and real != "/tmp":  # the whole of /tmp is never put back: what is needed of it is named
          wanted.append(real)
      # outer before inner: a directory the replay may write stays writable inside one it may only read
      for real in sorted(set(wanted), key=lambda path: (path.count("/"), path)):
        how = "--bind" if real in written else "--ro-bind"
        if any(under(real, outer) and (how == "--ro-bind" or outer_how == "--bind") for outer_how, outer in binds):
          continue  # inside something that is put back already, with no fewer rights than it needs
        binds.append((how, real))
        top = real[len("/tmp") + 1:].split("/")[0]
        if top not in kept["/tmp"]:
          kept["/tmp"].append(top)
    except OSError as e:
      return None, UNSUPPORTED + str(e)
    spec = {"receipt": str(Path(own) / RECEIPT), "token": secrets.token_hex(16), "host": host,
            "limits": {where: list(limit) for where, limit in LIMITS.items()}, "kept": kept}
    write_token(Path(own) / "isolation.token", spec["token"])
    cmd = [bwrap, "--unshare-user", "--cap-add", "CAP_SYS_ADMIN", "--unshare-pid", "--die-with-parent", "--dev-bind", "/", "/", "--proc", "/proc"]
    for where, (size, _) in LIMITS.items():
      cmd += ["--size", str(size), "--tmpfs", where]
    for how, path in binds:
      cmd += [how, path, path]
    return [*cmd, "--chdir", str(cwd), "--", argv[0], str(WRAPPER), json.dumps(spec), "--", *argv], None

  def failure(self, own: Path, code: int) -> str | None:
    """Why a replay that ended with this status does not count, or None: it was confirmed isolated, its worker
    ended with status 0, and it was not near a limit."""
    try:
      # (each under its own name in the replay's directory: a link there is not followed, and confirms nothing)
      receipt = json.loads(private.read_bytes(Path(own) / RECEIPT).decode())
      token = private.read_bytes(Path(own) / "isolation.token").decode()
    except (OSError, ValueError):
      receipt, token = None, None
    if not isinstance(receipt, dict) or not token or receipt.get("token") != token:
      return UNSUPPORTED + f"bwrap ended with status {code} before the sandbox was confirmed, see worker.log"
    if receipt.get("confirmed") is not True:
      return UNSUPPORTED + str(receipt.get("why", "the sandbox was not confirmed"))
    status, used, most = receipt.get("worker_status"), receipt.get("used"), receipt.get("most")
    if not isinstance(status, int) or isinstance(status, bool) or not isinstance(used, dict) or not isinstance(most, dict):
      return f"the isolated replay ended with status {code} before its worker's end was noted"
    for where, (size, inodes) in LIMITS.items():
      for held in (used.get(where), most.get(where)):
        if not isinstance(held, dict) or not all(isinstance(held.get(k), int) and not isinstance(held.get(k), bool) for k in ("bytes", "inodes")):
          return f"the isolated replay did not say what it held in {where}"
        if held["bytes"] > size * (1 - HEADROOM) or held["inodes"] > inodes * (1 - HEADROOM):
          return (f"the replay ran out of its own {where}, or nearly: {held['bytes']} bytes in {held['inodes']} files of "
                  + f"{size} and {inodes} allowed (worker status {status})")
    # the sandbox ends with its worker's status: one that ended otherwise did not end the way its receipt says
    if code != (status if 0 <= status < 256 else 128 - status):
      return f"the sandbox ended with status {code}, which is not how its receipt says the worker ended ({status})"
    return None if status == 0 else f"worker exited with status {status}"
