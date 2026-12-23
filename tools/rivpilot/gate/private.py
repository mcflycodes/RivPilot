"""What the gate writes is its user's alone.

A report, a kept replay, a worker's log and the job a worker reads hold what a recorded drive holds: how the truck
was driven, the device's parameters, the names the user gave their scenarios. A shell's usual umask (022) makes
every new file readable, and every new directory listable, by everyone on the host. So the gate does not leave it
to the umask: every directory it makes can be entered, listed and written by its owner only, and every file it
makes can be read and written by its owner only. That goes for what is kept between runs and for what is only
there while a run lasts (a file written beside the one it replaces, a worker's own directory) alike.

Only what the gate makes. A directory that is there already is the user's, or an earlier run's: it keeps the mode
it has, and so does a file that is opened and not made. The gate changes the mode of nothing it finds; a file it
replaces (a report, a kept result) is a new file, made as above. open_to_others() says when a directory the gate
was given is open to others, so a run can say so and leave the decision with the user.

And only under the names the gate gives its files. A link that stands where one of them belongs is not followed:
the gate writes and locks nothing through it (owner_only), and reads nothing through it (read_bytes).
"""
import errno
import os
import stat
from pathlib import Path

DIRECTORY, FILE = 0o700, 0o600


def owner_only(path, flags):
  """An opener for open(): a file this call makes is made for its owner alone, whatever the umask. One that is
  there already is opened as it is and keeps its mode.

  The name is the file, and never a way to another one: where a link stands under that name, nothing is
  opened and nothing is made where it points (OSError), whether what it points to is there or not. Every file
  the gate opens to write, a lock included, is one of its own names in a directory it was given."""
  return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), FILE)


def make_dir(path) -> None:
  """A new directory for its owner alone. One that is there already is an error (FileExistsError), as with mkdir."""
  os.mkdir(path, DIRECTORY)


def make_dirs(path) -> None:
  """The directory, and every directory above it that is not there yet, each made for its owner alone. A
  directory that is there already, this one or one above it, is left as it is."""
  path = Path(path)
  if path.is_dir():
    return
  if path.parent != path:
    make_dirs(path.parent)
  try:
    os.mkdir(path, DIRECTORY)
  except FileExistsError:
    if not path.is_dir():  # (made by another run in the meantime: theirs, and as private as ours would be)
      raise


def read_bytes(path) -> bytes:
  """What one of the gate's own files holds, read under its name and under nothing else.

  The name is the file. Where a link stands under it, nothing is read where it points (OSError), whether the file
  there is one the gate wrote or any other the user can read; nor is anything read that is no file at all (a
  directory, a pipe, a device, which would be waited on). A report pair, a kept result and its signals, and what
  a worker left in its own directory are all read this way: what the gate says of a run is what stands in the
  directories of that run."""
  try:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
  except OSError as e:
    if e.errno == errno.ELOOP:
      raise OSError(errno.ELOOP, "a link stands under this name, and is not followed", str(path)) from None
    raise
  with os.fdopen(fd, "rb") as f:
    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
      raise OSError(errno.EINVAL, "no file stands under this name", str(path))
    return f.read()


def write_bytes(path, data: bytes) -> None:
  with open(path, "wb", opener=owner_only) as f:
    f.write(data)


def open_to_others(path) -> str | None:
  """The mode of a directory or file that its group or everyone can reach, as text, or None: it is its owner's
  alone, or it is not there."""
  try:
    mode = stat.S_IMODE(os.stat(path).st_mode)
  except OSError:
    return None
  return f"{mode:03o}" if mode & 0o077 else None
