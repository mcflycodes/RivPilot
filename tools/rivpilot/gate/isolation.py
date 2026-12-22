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
import json
import os
import secrets
import shutil
from collections.abc import Iterable
from pathlib import Path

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


class Sandbox:
  def __init__(self, bwrap: str | None = None):
    self._bwrap = bwrap

  def bwrap(self) -> str | None:
    return self._bwrap or shutil.which("bwrap")

  def command(self, argv: list[str], own: Path, cwd: str, needed: Iterable[str | os.PathLike] = ()) -> tuple[list[str] | None, str | None]:
    """The command that runs argv isolated, with its receipt to be written in `own`; or why there is none.
    `needed` are the host's files the replay reads or writes: those under a place that is replaced are put back."""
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
      for path in [*needed, own, cwd, WRAPPER]:
        real = os.path.realpath(path)
        for where in LIMITS:
          if real.startswith(where + "/"):
            top = real[len(where) + 1:].split("/")[0]
            if top not in kept[where]:
              kept[where].append(top)
    except OSError as e:
      return None, UNSUPPORTED + str(e)
    spec = {"receipt": str(Path(own) / RECEIPT), "token": secrets.token_hex(16), "host": host,
            "limits": {where: list(limit) for where, limit in LIMITS.items()}, "kept": kept}
    (Path(own) / "isolation.token").write_text(spec["token"])
    cmd = [bwrap, "--unshare-user", "--cap-add", "CAP_SYS_ADMIN", "--unshare-pid", "--die-with-parent", "--dev-bind", "/", "/", "--proc", "/proc"]
    for where, (size, _) in LIMITS.items():
      cmd += ["--size", str(size), "--tmpfs", where]
    for where, tops in kept.items():
      for top in tops:
        cmd += ["--bind", f"{where}/{top}", f"{where}/{top}"]
    return [*cmd, "--chdir", str(cwd), "--", argv[0], str(WRAPPER), json.dumps(spec), "--", *argv], None

  def failure(self, own: Path, code: int) -> str | None:
    """Why a replay that ended with this status does not count, or None: it was confirmed isolated, its worker
    ended with status 0, and it was not near a limit."""
    try:
      receipt = json.loads((Path(own) / RECEIPT).read_text())
      token = (Path(own) / "isolation.token").read_text()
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
    return None if status == 0 else f"worker exited with status {status}"
