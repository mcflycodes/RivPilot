"""Measure and compare two cold ARM64 builds without transferring their binaries."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

MODELS = Path("openpilot/selfdrive/locationd/models")
FILES = ("car.cpp", "car.h", "libcar.so", "pose.cpp", "pose.h", "libpose.so")


def digest(path: Path) -> str:
  if path.is_symlink() or not path.is_file() or not path.stat().st_size:
    raise ValueError(f"expected a nonempty regular file: {path}")
  with path.open("rb") as stream:
    if path.suffix == ".so":
      header = stream.read(20)
      # ELF64, little endian, ET_DYN, EM_AARCH64.
      if header[:6] != b"\x7fELF\x02\x01" or header[16:20] != b"\x03\x00\xb7\x00":
        raise ValueError(f"expected an AArch64 shared object: {path}")
      stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest()


def measure(directory: Path) -> dict[str, str]:
  # SCons also leaves intermediate .os objects alongside the six deliverables.
  if directory.is_symlink() or {p.name for p in directory.iterdir() if p.suffix != ".os"} != set(FILES):
    raise ValueError(f"unexpected generated file inventory in {directory}")
  return {name: digest(directory / name) for name in FILES}


def report(sha: str, attempt: str, seed: str, files: dict[str, str]) -> str:
  return json.dumps({"sha": sha, "attempt": attempt, "seed": seed, "files": files}, sort_keys=True)


def validate(raw: str, sha: str, attempt: str, seed: str) -> dict[str, str]:
  data = json.loads(raw)
  files = data.get("files") if isinstance(data, dict) else None
  if not isinstance(files, dict) or set(files) != set(FILES):
    raise ValueError(f"seed {seed}: expected exactly {FILES}")
  for name, value in files.items():
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
      raise ValueError(f"seed {seed}: invalid SHA-256 for {name}")
  # Require the canonical wire format too, so duplicate JSON keys cannot hide a mismatch.
  if not re.fullmatch("[0-9a-f]{40}", sha) or raw != report(sha, attempt, seed, files):
    raise ValueError(f"expected canonical report for {sha} attempt {attempt} seed {seed}")
  return files


def differences(first: dict[str, str], second: dict[str, str]) -> list[str]:
  return [name for name in FILES if first[name] != second[name]]


def negative_control(files: dict[str, str]) -> None:
  # Bypass the SConscript seed override once to reproduce the original SymPy naming drift.
  with tempfile.TemporaryDirectory() as tmp:
    env = dict(os.environ, PYTHONHASHSEED="17", PYTHONPATH=".:opendbc_repo:rednose_repo")
    subprocess.run([sys.executable, MODELS / "car_kf.py", "car", tmp], env=env, check=True)
    changed = {**files, "car.h": digest(Path(tmp) / "car.h")}
    if differences(files, changed) != ["car.h"]:
      raise ValueError("negative control did not detect a different car.h")
    print("Negative control detected car.h drift with generator seed 17")


def compare(first: str, second: str, sha: str, attempt: str) -> None:
  a = validate(first, sha, attempt, "1")
  b = validate(second, sha, attempt, "999")
  if changed := differences(a, b):
    raise ValueError(f"{sha} digest mismatch: {', '.join(changed)}")
  print(f"Matched all six files at {sha} on attempt {attempt}")
  for name in FILES:
    print(f"{a[name]}  {name}")


if __name__ == "__main__":
  expected = os.environ["HEAD_SHA"]
  run = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
  if sys.argv[1:] == ["measure"]:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    parent_seed = os.environ["PYTHONHASHSEED"]
    hashes = measure(MODELS / "generated")
    if parent_seed == "1":
      negative_control(hashes)
    result = report(head, run, parent_seed, hashes)
    validate(result, expected, run, parent_seed)
    print(result)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
      print(f"report={result}", file=output)
  elif sys.argv[1:] == ["compare"]:
    compare(os.environ["FIRST"], os.environ["SECOND"], expected, run)
  else:
    sys.exit("expected measure or compare")
