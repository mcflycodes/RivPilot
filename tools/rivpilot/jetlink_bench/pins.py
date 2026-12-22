"""The upstream JetLink release and the model files this tooling is pinned to, and the checks that hold a
checkout or a model file to them. Standard library only, so a bare Mac can run it."""
import hashlib
import json
import subprocess
from pathlib import Path

PINS_PATH = Path(__file__).with_name('pins.json')


class PinError(RuntimeError):
  """Something on disk is not what pins.json names."""


def load() -> dict:
  return json.loads(PINS_PATH.read_text())


def sha256_file(path: str | Path, bufsize: int = 1 << 20) -> tuple[str, int]:
  digest, nbytes = hashlib.sha256(), 0
  with open(path, 'rb') as f:
    while chunk := f.read(bufsize):
      digest.update(chunk)
      nbytes += len(chunk)
  return digest.hexdigest(), nbytes


def model(key: str, pins: dict | None = None) -> dict:
  models = (pins or load())['models']
  if key not in models:
    raise PinError(f"no pinned model {key!r}; known: {', '.join(sorted(models))}")
  return models[key]


IDENTITY_FACTS = ('checkpoint', 'output_nelem', 'layout', 'nbytes')   # what a pin says of a model beside its files' hashes


def pinned_facts(entry: dict) -> dict:
  """What a pin says of a model beside its hashes, by fact. The size is that of the one file a single-graph model
  is; a split model's two sizes are no one fact of a backend, and are held where its files are hashed."""
  facts = {fact: entry[fact] for fact in IDENTITY_FACTS if fact in entry}
  files = entry.get('files', {})
  if set(files) == {'onnx'} and 'nbytes' in files['onnx']:
    facts['nbytes'] = files['onnx']['nbytes']
  return facts


def identity_problems(key: str, seen: dict, pins: dict | None = None, complete: bool = False) -> list[str]:
  """Is what a backend or a record says of a model what the pin says of the model it is named as?

  A hash says which file was asked for. The checkpoint, the width of the output, the kind of graph and the size of
  the file say which model answered: a server can report a pinned hash and describe another model. Each fact the pin has is held to
  what was seen; a model that is not pinned has nothing to be held to. With `complete`, a fact the pin has and the
  record lacks is a problem too: a saved record is not read as agreeing where it is silent."""
  entry = (pins or load())['models'].get(key)
  if entry is None:
    return []
  problems = []
  for fact, pinned in pinned_facts(entry).items():
    if seen.get(fact) is None:
      if complete:
        problems.append(f"{key} is pinned with {fact} {pinned!r}, and the record of what ran gives none")
    elif seen[fact] != pinned or isinstance(seen[fact], bool):
      problems.append(f"{key} is pinned with {fact} {pinned!r}, and what ran has {fact} {seen[fact]!r}: it is not that model")
  return problems


def verify_file(path: str | Path, expected: dict) -> tuple[str, int]:
  """Hash `path` and hold it to an entry with sha256 and nbytes. Returns what was measured."""
  sha256, nbytes = sha256_file(path)
  if nbytes != expected['nbytes'] or sha256 != expected['sha256']:
    pinned = f"{expected['sha256'][:16]} ({expected['nbytes']} bytes)"
    raise PinError(f"{Path(path).name}: sha256 {sha256[:16]} ({nbytes} bytes) is not the pinned {pinned}")
  return sha256, nbytes


def verify_model(key: str, paths: dict[str, str | Path], pins: dict | None = None) -> dict[str, tuple[str, int]]:
  """Hold each of a model's files (`onnx`, or `vision` and `policy`) to its pin."""
  files = model(key, pins)['files']
  if set(paths) != set(files):
    raise PinError(f"{key} is made of {sorted(files)}, got {sorted(paths)}")
  return {part: verify_file(paths[part], files[part]) for part in files}


def verify_checkout(directory: str | Path, pins: dict | None = None) -> str:
  """Hold a JetLink checkout to the pinned commit, with nothing changed or added under its Python package. Returns the commit."""
  pin = (pins or load())['jetlink']
  directory = Path(directory)

  def git(*args: str) -> str:
    try:
      return subprocess.run(['git', '-C', str(directory), *args], check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as e:
      raise PinError(f"{directory} is not a readable JetLink checkout: {e}") from e

  top = git('rev-parse', '--show-toplevel')
  if Path(top).resolve() != directory.resolve():
    raise PinError(f"{directory} is not the top of a JetLink checkout (git says {top})")
  commit = git('rev-parse', 'HEAD')
  if commit != pin['commit']:
    raise PinError(f"JetLink checkout is at {commit[:12]}, the pin is {pin['commit'][:12]} ({pin['tag']})")
  # Every file under jetlink/ is held to the blob the pinned commit names, by its own bytes. `git status` is not
  # asked: it believes the index, and an index entry flagged assume-unchanged or skip-worktree hides an edit.
  tracked: dict[str, str] = {}
  for entry in git('ls-tree', '-r', '-z', commit, '--', 'jetlink').split('\0'):
    if entry.strip():
      described, _, name = entry.partition('\t')
      mode, _kind, blob = described.split()
      tracked[name] = '' if mode == '120000' else blob
  package = directory / 'jetlink'
  if not tracked or package.is_symlink() or not package.is_dir():
    raise PinError(f"{directory} has no jetlink/ package of the pinned commit")
  problems, present = [], set()
  for path in sorted(package.rglob('*')):
    relative = path.relative_to(directory)
    if '__pycache__' in relative.parts:
      continue   # bytecode caches are never read: import_jetlink points Python's cache somewhere empty
    name = relative.as_posix()
    if path.is_symlink():
      problems.append(f"{name}: a symlink")
    elif path.is_file():
      present.add(name)
      if name not in tracked:
        problems.append(f"{name}: not in the pinned commit")
      elif git_blob(path.read_bytes(), len(tracked[name])) != tracked[name]:
        problems.append(f"{name}: not the pinned content")
    elif not path.is_dir():
      problems.append(f"{name}: not a regular file")
  problems += [f"{name}: missing" for name in sorted(set(tracked) - present)]
  if problems:
    raise PinError("JetLink checkout has files under jetlink/ that are not the pinned ones:\n" + '\n'.join(problems))
  return commit


def git_blob(data: bytes, hex_length: int = 40) -> str:
  """The id git gives a file's content, computed here."""
  digest = hashlib.sha1(usedforsecurity=False) if hex_length == 40 else hashlib.sha256()
  digest.update(b'blob %d\0' % len(data) + data)
  return digest.hexdigest()


def fetch_checkout(directory: str | Path, pins: dict | None = None) -> str:
  """Clone JetLink at the pinned tag into `directory`, which must not exist, and verify the commit."""
  pin = (pins or load())['jetlink']
  directory = Path(directory)
  if directory.exists():
    raise PinError(f"{directory} exists; verify it with `pins --jetlink-dir` or choose another path")
  subprocess.run(['git', 'clone', '--quiet', '--depth', '1', '--branch', pin['tag'], pin['repo'], str(directory)], check=True)
  return verify_checkout(directory, pins)
