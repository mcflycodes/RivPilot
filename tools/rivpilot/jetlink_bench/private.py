"""Where results go, and who made them.

Everything this tool writes is derived from private recordings or from a private host: reports, output vectors and
packs. So nothing is written inside the checkout, every file is created readable by its owner only, a directory
the tool makes is closed to everyone else, and an existing file is never replaced: evidence from an earlier run
stays as it was, and a new run needs a new path.

JSON is written strictly: a value that is not a finite number goes out as null, never as NaN.
"""
import hashlib
import io
import json
import math
import os
import subprocess
import unicodedata
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = Path(__file__).resolve().parent


class PrivateOutputError(ValueError):
  """A result was about to go somewhere it must not."""


def outside_checkout(path: str | Path, root: Path | None = None) -> Path:
  """The resolved path, refused if it lies inside the checkout.

  Inside is told by what the path's directories are, and not only by how they are spelled: on a volume that does not
  tell upper case from lower the checkout answers to its name in any case, and a path spelled otherwise is still in
  it. So each thing above the path that exists is asked what it is, and none of them may be the checkout."""
  root = ROOT if root is None else root
  resolved = Path(path).expanduser().resolve()
  inside = resolved == root or root in resolved.parents
  if not inside:
    try:
      checkout = os.stat(root)
    except OSError:
      checkout = None
    for above in (resolved, *resolved.parents):
      try:
        inside = checkout is not None and os.path.samestat(os.stat(above), checkout)
      except OSError:   # not there yet, or not to be asked: what holds it is asked next
        continue
      if inside:
        break
  if inside:
    raise PrivateOutputError(f"{resolved} is inside the checkout: results are private, write them somewhere outside it")
  return resolved


def fold(name: str) -> str:
  """A name as a volume that does not tell case, or the forms of an accented letter, apart would hold it."""
  return unicodedata.normalize('NFD', unicodedata.normalize('NFD', name).casefold())


def footing(resolved: Path) -> tuple[tuple[int, int] | None, tuple[str, ...]]:
  """Where a path that may not exist yet stands: the nearest thing above it that exists, by what it is (its device
  and number, whatever it was called to reach it), and the names still to be made beneath it, folded. Two paths with
  one footing are one file on a volume that does not tell case apart, and are held to be one everywhere: which kind
  of volume a directory is on cannot be asked, and a result is not risked on a guess."""
  names: list[str] = []
  for above in (resolved, *resolved.parents):
    try:
      found = os.stat(above)
    except OSError:
      names.append(fold(above.name))
      continue
    return (found.st_dev, found.st_ino), tuple(reversed(names))
  return None, tuple(reversed(names))


def make_dir(path: str | Path, exist_ok: bool = False) -> Path:
  """Make a directory outside the checkout, closed to group and others; parents it has to create are closed too.
  Each is made closed, one at a time: there is no moment at which a directory this makes is open to anyone else."""
  resolved = outside_checkout(path)
  if resolved.exists():
    if not exist_ok or not resolved.is_dir():
      raise FileExistsError(f"{resolved} exists: results are never overwritten, choose a new path")
    return resolved
  for directory in reversed([p for p in (resolved, *resolved.parents) if not p.exists()]):
    try:
      os.mkdir(directory, 0o700)   # the umask can only take bits away from this
    except FileExistsError:
      if directory == resolved and not exist_ok:
        raise
  return resolved


def create(path: str | Path):
  """Open a new owner-only binary file outside the checkout. Fails if the path exists."""
  resolved = outside_checkout(path)
  if not resolved.parent.exists():
    make_dir(resolved.parent)
  return os.fdopen(os.open(resolved, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb')


def partial_path(resolved: Path) -> Path:
  """Where a file is written before it takes its name: beside it, under a longer name."""
  return resolved.with_name(f".{resolved.name}.{os.getpid()}.partial")


def unwritable(path: str | Path) -> str | None:
  """What can be seen now to stop a new file being written at this path, or None. It is what is true at the time
  of asking: a directory can fill or close before the write, which says so itself when it fails."""
  try:
    resolved = outside_checkout(path)
    parent = next(p for p in resolved.parents if p.exists())
    if not parent.is_dir():
      return f"{parent} is not a directory"
    if not os.access(parent, os.W_OK | os.X_OK):
      return f"{parent} cannot be written to"
    # the file is written under a longer name first, and it is that name that has to fit
    longest, name = os.pathconf(parent, 'PC_NAME_MAX'), partial_path(resolved).name
    # and every directory still to be made above it is made where the nearest one that exists is, and has to fit there
    for missing in reversed([p for p in resolved.parents if parent in p.parents]):
      if len(os.fsencode(missing.name)) > longest:
        return f"a directory to be made for it has a name of {len(os.fsencode(missing.name))} bytes: a name there may be {longest}"
    if len(os.fsencode(name)) > longest:
      return (f"its name is {len(os.fsencode(resolved.name))} bytes, and it is written first as .NAME.PID.partial, {len(os.fsencode(name))} bytes: "
              + f"a name there may be {longest}")
    if len(os.fsencode(str(partial_path(resolved)))) >= os.pathconf(parent, 'PC_PATH_MAX'):
      return f"its path is longer than the {os.pathconf(parent, 'PC_PATH_MAX')} bytes a path there may be"
    if os.path.lexists(partial_path(resolved)):   # whatever it is, a link that leads nowhere included: it is not replaced
      return f"it is written first as {partial_path(resolved).name}, and that name is taken there"
  except PrivateOutputError:
    raise
  except (OSError, ValueError, StopIteration) as e:
    return f"the path cannot be used: {e}"
  return None


def write_bytes(path: str | Path, data: bytes) -> Path:
  """Write a new owner-only file in one step: it appears whole or not at all, and never replaces another."""
  resolved = outside_checkout(path)
  if resolved.exists():
    raise FileExistsError(f"{resolved} exists: results are never overwritten, choose a new path")
  partial = partial_path(resolved)
  with create(partial) as f:
    f.write(data)
    f.flush()
    os.fsync(f.fileno())
  try:
    os.link(partial, resolved)   # fails if something took the name meanwhile, where a rename would replace it
  finally:
    os.unlink(partial)
  return resolved


def clean(value: Any) -> Any:
  """`value` as strict JSON can carry it: numpy types unwrapped, non-finite numbers as None."""
  if isinstance(value, dict):
    return {str(key): clean(item) for key, item in value.items()}
  if isinstance(value, (list, tuple)):
    return [clean(item) for item in value]
  if isinstance(value, np.ndarray):
    return clean(value.tolist())
  if isinstance(value, np.generic):
    return clean(value.item())
  if isinstance(value, float):
    return value if math.isfinite(value) else None
  if isinstance(value, Path):
    return str(value)
  return value


def dumps(value: Any, indent: int | None = 1) -> str:
  return json.dumps(clean(value), indent=indent, allow_nan=False)


def write_json(path: str | Path, value: Any) -> Path:
  return write_bytes(path, (dumps(value) + '\n').encode())


def write_npz(path: str | Path, **arrays: Any) -> tuple[Path, str]:
  """A compressed .npz written whole. Returns the path and the file's sha256."""
  buffer = io.BytesIO()
  np.savez_compressed(buffer, **arrays)
  data = buffer.getvalue()
  return write_bytes(path, data), hashlib.sha256(data).hexdigest()


def runner_identity() -> dict:
  """Which code produced a result: the checkout's commit, whether it had local changes, and a hash of this package's
  own files, which also identifies a copy that is not a git checkout."""
  digest = hashlib.sha256()
  for path in sorted(PACKAGE.rglob('*')):
    if path.is_file() and '__pycache__' not in path.parts:
      digest.update(str(path.relative_to(PACKAGE)).encode() + b'\0' + path.read_bytes() + b'\0')

  def git(*args: str) -> str | None:
    try:
      return subprocess.run(['git', '-C', str(ROOT), *args], check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
      return None

  revision, status = git('rev-parse', 'HEAD'), git('status', '--porcelain')
  return {'revision': revision, 'dirty': None if status is None else bool(status), 'package_sha256': digest.hexdigest()}
