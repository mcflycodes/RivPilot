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
  """Hold a JetLink checkout to the pinned commit, with no local changes to its Python. Returns the commit."""
  pin = (pins or load())['jetlink']
  directory = Path(directory)

  def git(*args: str) -> str:
    try:
      return subprocess.run(['git', '-C', str(directory), *args], check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as e:
      raise PinError(f"{directory} is not a readable JetLink checkout: {e}") from e

  commit = git('rev-parse', 'HEAD')
  if commit != pin['commit']:
    raise PinError(f"JetLink checkout is at {commit[:12]}, the pin is {pin['commit'][:12]} ({pin['tag']})")
  dirty = git('status', '--porcelain', '--', 'jetlink')
  if dirty:
    raise PinError(f"JetLink checkout has local changes under jetlink/:\n{dirty}")
  return commit


def fetch_checkout(directory: str | Path, pins: dict | None = None) -> str:
  """Clone JetLink at the pinned tag into `directory`, which must not exist, and verify the commit."""
  pin = (pins or load())['jetlink']
  directory = Path(directory)
  if directory.exists():
    raise PinError(f"{directory} exists; verify it with `pins --jetlink-dir` or choose another path")
  subprocess.run(['git', 'clone', '--quiet', '--depth', '1', '--branch', pin['tag'], pin['repo'], str(directory)], check=True)
  return verify_checkout(directory, pins)
