"""The production solver built on this host, with a record the oracle verifies before counting a run as native.

tools/rivpilot/acados/build.py generates and compiles the longitudinal MPC into the tree (the Cython binding next to
long_mpc.py, the solver and acados runtime libraries under c_generated_code/). build() runs it and writes
c_generated_code/build-info.json: the source commit, the gcc version, the toolchain and the sha256 of every built
file. verify() reads that record back: every file present with its recorded hash and the commit equal to the
checkout's HEAD, or the run is native but not evidence (a stale or unrecorded build is diagnostic and says why; a
missing build is a RuntimeError when native was required). The host is x86_64 and the device aarch64, so a verified
build still qualifies for acceptance only through the measured fidelity check in oracle_metrics.fidelity().
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MPC = ROOT / "openpilot/selfdrive/controls/lib/longitudinal_mpc_lib"
MODULE = "openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.acados_ocp_solver_pyx"
BINDING = "acados_ocp_solver_pyx.so"
GENERATED = "c_generated_code"
RUNTIME_LIBS = ("libacados_ocp_solver_long.so", "libacados.so", "libblasfeo.so", "libhpipm.so", "libqpOASES_e.so.3.1")
BUILD_INFO = "build-info.json"
BUILD_ARG = "--build-native"
BUILD_ENV = "RIVPILOT_BUILD_NATIVE"
RECORD: dict | None = None  # what this process verified, for the run metadata


class NativeSolverError(RuntimeError):
  pass


def _sha256(path: Path) -> str:
  h = hashlib.sha256()
  with path.open("rb") as f:
    for chunk in iter(lambda: f.read(1 << 20), b""):
      h.update(chunk)
  return h.hexdigest()


def checkout_commit(root: Path = ROOT) -> str | None:
  try:
    return subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
  except (OSError, subprocess.CalledProcessError):
    return None


def gcc_version() -> str | None:
  try:
    return subprocess.check_output(["gcc", "--version"], text=True).splitlines()[0]
  except (OSError, subprocess.CalledProcessError, IndexError):
    return None


def toolchain() -> dict:
  try:
    import numpy
    numpy_version = numpy.__version__
  except ImportError:  # pragma: no cover
    numpy_version = None
  try:
    glibc = os.confstr("CS_GNU_LIBC_VERSION")
  except (ValueError, OSError):
    glibc = None
  return {"platform": platform.platform(), "machine": platform.machine(), "glibc": glibc, "python": sys.version.split()[0],
          "ext_suffix": sysconfig.get_config_var("EXT_SUFFIX"), "numpy": numpy_version, "gcc": gcc_version()}


def built_files(mpc: Path = MPC) -> list[tuple[str, Path]]:
  return [(BINDING, mpc / BINDING)] + [(f"{GENERATED}/{lib}", mpc / GENERATED / lib) for lib in RUNTIME_LIBS]


def write_build_info(mpc: Path = MPC, commit: str | None = None) -> dict:
  """The record of the build now in `mpc`: commit, gcc, toolchain and the hash of every built file."""
  missing = [rel for rel, path in built_files(mpc) if not path.is_file()]
  if missing:
    raise NativeSolverError("native solver files not built: " + ", ".join(missing))
  info = {"format": 1, "source_commit": commit or checkout_commit(), "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "toolchain": toolchain(),
          "files": {rel: {"sha256": _sha256(path), "bytes": path.stat().st_size} for rel, path in built_files(mpc)}}
  (mpc / GENERATED).mkdir(exist_ok=True)
  (mpc / GENERATED / BUILD_INFO).write_text(json.dumps(info, indent=1) + "\n")
  return info


def build(mpc: Path = MPC, commit: str | None = None) -> dict:
  """Generate and compile the production solver with tools/rivpilot/acados/build.py (gcc, cython, the acados python
  package) and record it; returns the build record."""
  if gcc_version() is None:
    raise NativeSolverError("no gcc on this host: the native solver cannot be built")
  subprocess.run([sys.executable, "-m", "tools.rivpilot.acados.build"], check=True, cwd=str(ROOT))
  return write_build_info(mpc, commit)


def verify(mpc: Path = MPC, commit: str | None = None) -> dict:
  """The record of the solver in `mpc` against the files and the checkout: eligible only when every built file is
  present with its recorded hash and the build's commit is the code under replay."""
  info_path = mpc / GENERATED / BUILD_INFO
  present = all(path.is_file() for _, path in built_files(mpc))
  expected = commit or checkout_commit()
  record = {"present": present, "recorded": info_path.is_file(), "checkout_commit": expected, "source_commit": None, "gcc": None,
            "built_at": None, "files_ok": False, "commit_matches": False, "eligible": False, "problems": []}
  if not present:
    record["problems"].append(f"no native solver built in {mpc} (pass {BUILD_ARG})")
    return record
  if not info_path.is_file():
    record["problems"].append(f"the built solver carries no {BUILD_INFO} record (build it with {BUILD_ARG})")
    return record
  info = json.loads(info_path.read_text())
  record.update(source_commit=info.get("source_commit"), gcc=(info.get("toolchain") or {}).get("gcc"), built_at=info.get("built_at"),
                toolchain=info.get("toolchain"), file_hashes={rel: entry.get("sha256") for rel, entry in (info.get("files") or {}).items()})
  bad = [rel for rel, path in built_files(mpc) if (info.get("files") or {}).get(rel, {}).get("sha256") != _sha256(path)]
  record["files_ok"] = not bad
  if bad:
    record["problems"].append("built files differ from the build record: " + ", ".join(bad))
  record["commit_matches"] = bool(expected) and info.get("source_commit") == expected
  if not record["commit_matches"]:
    record["problems"].append(f"built from {str(info.get('source_commit'))[:9]}, the code under replay is {str(expected)[:9]} (rebuild with {BUILD_ARG})")
  record["eligible"] = record["files_ok"] and record["commit_matches"]
  return record


def requested_build() -> bool:
  return BUILD_ARG in sys.argv or os.environ.get(BUILD_ENV) == "1"


def prepare(mpc: Path = MPC) -> dict | None:
  """Before the planner is imported: build (or rebuild a stale build) when asked, then verify whatever is in the tree.
  Returns the record, or None when there is no built solver and none was asked for."""
  global RECORD
  record = verify(mpc)
  if requested_build() and not record["eligible"]:
    build(mpc)
    record = verify(mpc)
    if not record["eligible"]:
      raise NativeSolverError("the native solver was built but does not verify: " + "; ".join(record["problems"]))
  if not record["present"]:
    return None
  RECORD = record
  return record
