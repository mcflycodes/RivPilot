#!/usr/bin/env python3
"""The first process inside a replay's sandbox: confirm the sandbox, then run the worker in it.

  isolated.py SPEC -- COMMAND...

Started by bubblewrap with a new process namespace and new, empty file systems in memory on the places a
replay shares memory through. It sets their limits, gives up the one privilege it was started with, and checks
that what the worker is about to use is what was asked for. Only then is the worker started. What it finds is
written to SPEC's receipt, on disk beside the job: without a receipt that confirms, the runner counts nothing.

Standard library only: it runs under the interpreter of whichever build is replayed, in a tree without the gate.
"""
import ctypes
import json
import os
import subprocess
import sys

MS_NOSUID, MS_NODEV, MS_REMOUNT = 2, 4, 32
PR_SET_NO_NEW_PRIVS, PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL = 38, 47, 4
NOT_CONFIRMED = 96  # exit status when the sandbox is not what was asked for: the worker was not started
LOOK_EVERY_S = 0.25  # how often what the replay holds is read while it runs


class NotIsolated(Exception):
  pass


def set_limits(libc, where, size, inodes):
  """The file system in memory at `where`, held to this many bytes and this many files."""
  options = f"size={size},nr_inodes={inodes}"
  if libc.mount(b"tmpfs", where.encode(), b"tmpfs", MS_REMOUNT | MS_NOSUID | MS_NODEV, options.encode()) != 0:
    raise NotIsolated(f"{where} could not be given its limits: {os.strerror(ctypes.get_errno())}")
  os.chmod(where, 0o1777)


def drop_privileges(libc):
  """Nothing started from here can mount, in this sandbox or anywhere."""
  class Header(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]

  class Data(ctypes.Structure):
    _fields_ = [("effective", ctypes.c_uint32), ("permitted", ctypes.c_uint32), ("inheritable", ctypes.c_uint32)]

  libc.prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0)
  header, data = Header(0x20080522, 0), (Data * 2)()
  if libc.capset(ctypes.byref(header), ctypes.byref(data)) != 0:
    raise NotIsolated(f"the privilege to mount could not be given up: {os.strerror(ctypes.get_errno())}")
  if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
    raise NotIsolated(f"new privileges could not be ruled out: {os.strerror(ctypes.get_errno())}")
  with open("/proc/self/status") as f:
    held = {line.split(":")[0]: line.split(":")[1].strip() for line in f if line.startswith("Cap")}
  for name in ("CapInh", "CapPrm", "CapEff", "CapAmb"):
    if int(held.get(name, "1"), 16) != 0:
      raise NotIsolated(f"a privilege is still held ({name} {held.get(name)})")


def mounted_at(where):
  """The mount a path at `where` resolves to: the last one mounted there."""
  found = None
  with open("/proc/self/mountinfo") as f:
    for line in f:
      left, _, right = line.partition(" - ")
      fields, kind = left.split(), right.split()
      if len(fields) > 4 and fields[4] == where and len(kind) > 2:
        found = {"type": kind[0], "options": kind[2].split(",")}
  return found


def usage(where):
  s = os.statvfs(where)
  return {"bytes": (s.f_blocks - s.f_bfree) * s.f_frsize, "inodes": s.f_files - s.f_ffree}


def apart(spec):
  """Raise unless this is a sandbox: processes and mounts apart from the host's, and every place a file system
  in memory that is not the host's. Checked before anything is changed: nothing of the host's is ever touched."""
  host = spec["host"]
  if os.readlink("/proc/self/ns/pid") == host["pid_ns"]:
    raise NotIsolated("processes are numbered with the host's")
  if os.readlink("/proc/self/ns/mnt") == host["mnt_ns"]:
    raise NotIsolated("mounts are the host's")
  for where in sorted(spec["limits"]):
    if os.path.realpath(where) != where:
      raise NotIsolated(f"{where} is not where it seems to be")
    mount = mounted_at(where)
    if mount is None or mount["type"] != "tmpfs":
      raise NotIsolated(f"{where} is not a file system in memory of its own")
    if os.stat(where).st_dev == host["devices"][where]:
      raise NotIsolated(f"{where} is the host's")


def confirm(spec):
  """Raise unless every place is a new, empty file system in memory of this sandbox alone, with its limits."""
  apart(spec)
  for where, (size, inodes) in sorted(spec["limits"].items()):
    mount = mounted_at(where) or {"options": []}
    s = os.statvfs(where)
    if s.f_blocks * s.f_frsize != size or s.f_files != inodes:
      raise NotIsolated(f"{where} does not have the limits asked for ({size} bytes, {inodes} files: {s.f_blocks * s.f_frsize}, {s.f_files})")
    if f"size={size // 1024}k" not in mount["options"] or f"nr_inodes={inodes}" not in mount["options"]:
      raise NotIsolated(f"{where} is not mounted with the limits asked for")
    # nothing in it but the places of the host that were put back for the replay to read: they hold no file here
    if s.f_blocks != s.f_bfree or sorted(os.listdir(where)) != sorted(spec["kept"].get(where, [])):
      raise NotIsolated(f"{where} is not empty")


def write_receipt(spec, **found):
  path = spec["receipt"]
  # (its owner's alone, whatever the umask: it stands beside the job and the result in the replay's directory)
  with open(path + ".part", "w", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
    json.dump(dict(found, token=spec["token"]), f)
    f.flush()
    os.fsync(f.fileno())
  os.replace(path + ".part", path)


def main(argv):
  if len(argv) < 4 or argv[2] != "--":
    sys.stderr.write("usage: isolated.py SPEC -- COMMAND...\n")
    return 2
  spec = json.loads(argv[1])
  try:
    apart(spec)
    libc = ctypes.CDLL(None, use_errno=True)
    for where, (size, inodes) in sorted(spec["limits"].items()):
      set_limits(libc, where, size, inodes)
    drop_privileges(libc)
    confirm(spec)
  except (NotIsolated, OSError, KeyError, ValueError, AttributeError) as e:
    why = str(e) if isinstance(e, NotIsolated) else f"{type(e).__name__}: {e}"
    write_receipt(spec, confirmed=False, why=why)
    print("isolation: not confirmed, the worker was not started: " + why, flush=True)
    return NOT_CONFIRMED
  write_receipt(spec, confirmed=True)
  # every process started from here on is of this sandbox, and ends with it
  worker = subprocess.Popen(argv[3:])
  most = {where: {"bytes": 0, "inodes": 0} for where in spec["limits"]}
  while True:
    # what it holds now, and the most seen of it: a replay frees most of what it held before it ends
    used = {where: usage(where) for where in sorted(spec["limits"])}
    for where, held in used.items():
      most[where] = {k: max(most[where][k], held[k]) for k in held}
    status = worker.poll()
    if status is not None:
      break
    try:
      worker.wait(LOOK_EVERY_S)
    except subprocess.TimeoutExpired:
      pass
  print("isolation: " + "; ".join(f"{where} held {used[where]['bytes']} bytes in {used[where]['inodes']} files at the end and at most "
                                  + f"{most[where]['bytes']} in {most[where]['inodes']} when looked at, of {limit[0]} and {limit[1]} allowed"
                                  for where, limit in sorted(spec["limits"].items())), flush=True)
  write_receipt(spec, confirmed=True, worker_status=status, used=used, most=most)
  return status if 0 <= status < 256 else 128 - status


if __name__ == "__main__":
  sys.exit(main(sys.argv))
