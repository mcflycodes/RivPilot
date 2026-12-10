"""Load a CI-built production solver on a host without a C compiler, after verifying it.

The directory holds what tools/rivpilot/acados/package.py wrote: the Cython binding, the runtime libraries under
c_generated_code/ and manifest.json. Before anything is imported, every file's sha256 must match the manifest, the
manifest's source commit must be the commit of the code under replay (the checkout's HEAD), and the Python ABI and
numpy version must match this interpreter; then the binding is imported from the directory under the planner's
module name (the rpaths resolve relative to the binding's own location, so nothing is copied into the tree). A run
is native and eligible only when every check passed; any failure refuses the directory, it never approximates.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE = "openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.acados_ocp_solver_pyx"
ENV = "RIVPILOT_NATIVE_SOLVER_DIR"
ARG = "--native-solver-dir"
ALLOW_MISMATCH_ARG = "--native-solver-allow-mismatch"
RECORD: dict | None = None  # what was verified and installed in this process, for the run metadata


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


def verify(directory: Path, commit: str | None = None, allow_mismatch: bool = False) -> dict:
  """Check the manifest, the hashes, the toolchain and the source commit; returns the verification record or raises.
  `commit` defaults to the checkout's HEAD. With allow_mismatch a commit mismatch is recorded, not refused."""
  directory = Path(directory)
  manifest_path = directory / "manifest.json"
  if not manifest_path.is_file():
    raise NativeSolverError(f"{directory}: no manifest.json")
  manifest = json.loads(manifest_path.read_text())
  problems = []
  for rel, entry in (manifest.get("files") or {}).items():
    path = directory / rel
    if not path.is_file():
      problems.append(f"missing {rel}")
    elif _sha256(path) != entry.get("sha256"):
      problems.append(f"sha256 mismatch {rel}")
  if not manifest.get("files"):
    problems.append("manifest lists no files")
  if manifest.get("binding") not in (manifest.get("files") or {}):
    problems.append("manifest names no binding")
  tool = manifest.get("toolchain") or {}
  ext = sysconfig.get_config_var("EXT_SUFFIX")
  if tool.get("ext_suffix") != ext:
    problems.append(f"python ABI {tool.get('ext_suffix')} is not this interpreter's {ext}")
  try:
    import numpy
    if tool.get("numpy") != numpy.__version__:
      problems.append(f"numpy {tool.get('numpy')} is not this environment's {numpy.__version__}")
  except ImportError:
    problems.append("numpy not importable")
  if problems:
    raise NativeSolverError(f"{directory}: " + "; ".join(problems))
  expected = commit or checkout_commit()
  commit_matches = bool(expected) and manifest.get("source_commit") == expected
  if not commit_matches and not allow_mismatch:
    raise NativeSolverError(f"{directory}: built from {manifest.get('source_commit')}, the code under replay is {expected} "
                            + f"(pass {ALLOW_MISMATCH_ARG} to run it as a diagnostic)")
  host_glibc = None
  try:
    host_glibc = os.confstr("CS_GNU_LIBC_VERSION")
  except (ValueError, OSError):
    pass
  return {"dir": str(directory), "source_commit": manifest.get("source_commit"), "merge_commit": manifest.get("merge_commit"),
          "checkout_commit": expected, "commit_matches": commit_matches, "built_on": tool, "host_glibc": host_glibc,
          "files": len(manifest["files"]), "verified": True, "imported": False, "eligible": commit_matches}


def install(directory: Path, commit: str | None = None, allow_mismatch: bool = False) -> dict:
  """verify() then import the binding under the planner's module name; the record says whether it imported."""
  global RECORD
  record = verify(directory, commit, allow_mismatch)
  manifest = json.loads((Path(directory) / "manifest.json").read_text())
  binding = Path(directory) / manifest["binding"]
  if MODULE in sys.modules and not str(getattr(sys.modules[MODULE], "__file__", "")).endswith(".so"):
    del sys.modules[MODULE]
  spec = importlib.util.spec_from_file_location(MODULE, binding)
  if spec is None or spec.loader is None:
    raise NativeSolverError(f"{binding}: not loadable as an extension module")
  try:
    module = importlib.util.module_from_spec(spec)  # the extension is loaded here: an ABI or glibc problem surfaces now
    spec.loader.exec_module(module)
  except Exception as error:  # refuse, never approximate
    raise NativeSolverError(f"{binding}: import failed on this host: {error}") from error
  if not hasattr(module, "AcadosOcpSolverCython"):
    raise NativeSolverError(f"{binding}: no AcadosOcpSolverCython in the binding")
  sys.modules[MODULE] = module
  record["imported"] = True
  record["eligible"] = record["commit_matches"]
  RECORD = record
  return record


def requested() -> tuple[Path | None, bool]:
  """The directory asked for by the environment or the command line (read before the planner is imported)."""
  directory = os.environ.get(ENV)
  argv = sys.argv
  for i, arg in enumerate(argv):
    if arg == ARG and i + 1 < len(argv):
      directory = argv[i + 1]
    elif arg.startswith(ARG + "="):
      directory = arg.split("=", 1)[1]
  return (Path(directory) if directory else None), ALLOW_MISMATCH_ARG in argv


def install_if_requested() -> dict | None:
  directory, allow = requested()
  if directory is None:
    return None
  return install(directory, allow_mismatch=allow)
