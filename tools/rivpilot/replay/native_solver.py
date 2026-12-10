"""The production solver built on this host and kept outside the tree, with a record the oracle verifies.

tools/rivpilot/acados/build.py generates and compiles the longitudinal MPC into the tree. build() runs it, moves the
products the planner needs (the Cython binding, the solver library and the acados runtime libraries it links with
$ORIGIN rpaths) into a directory of the user's choice, removes the binding from the tree so the compiler-free gate
keeps testing the approximation path, and writes build-info.json there: source commit, gcc version, toolchain and
the sha256 of every file. install() verifies such a directory (every file with its recorded hash, the Python ABI and
numpy against this interpreter, the source commit against the checkout) and imports the binding from it under the
planner's module name (the rpaths resolve next to the binding, nothing is copied into the tree). A verified build
from the code under replay is eligible; one from another commit is native but diagnostic and says why; a failed
hash or import refuses the directory. The host is x86_64 and the device aarch64, so even a verified build qualifies
for acceptance only through the measured fidelity check in oracle_metrics.fidelity().
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import shutil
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
DIR_ARG = "--native-solver-dir"
DIR_ENV = "RIVPILOT_NATIVE_SOLVER_DIR"
BUILD_ARG = "--build-native"
BUILD_ENV = "RIVPILOT_BUILD_NATIVE"
RECORD: dict | None = None  # what this process verified and installed, for the run metadata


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


# the paths whose contents decide what the solver and the replayed planner are: the record binds to their working-tree
# contents (not only to HEAD), to the tracked-file cleanliness of the checkout and to the submodule commits
IDENTITY_PATHS = ("openpilot/selfdrive/controls", "openpilot/sunnypilot/selfdrive/controls", "openpilot/selfdrive/modeld/constants.py",
                  "openpilot/cereal", "openpilot/common", "opendbc_repo/opendbc/car/rivian", "tools/rivpilot/acados/build.py",
                  "tools/rivpilot/replay", "tools/rivpilot/sim", "uv.lock")


def source_identity(root: Path = ROOT, paths: tuple[str, ...] = IDENTITY_PATHS) -> dict:
  """What the source tree is: HEAD, whether tracked files are clean, the submodule commits, and a hash over the
  working-tree contents of the identity paths (so an edit without a commit changes it)."""
  commit = checkout_commit(root)
  try:
    status = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no", "--", *paths], text=True)
    files = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", "--", *paths], text=True).split("\0")
    submodules = subprocess.check_output(["git", "-C", str(root), "submodule", "status", "--recursive"], text=True)
  except (OSError, subprocess.CalledProcessError):
    return {"commit": commit, "clean": False, "tree_hash": None, "submodules": {}, "files": 0, "problem": "not a git checkout"}
  h = hashlib.sha256()
  count = 0
  for rel in sorted(f for f in files if f):
    path = root / rel
    if not path.is_file():
      continue  # a deleted tracked file is already a dirty status
    count += 1
    h.update(rel.encode() + b"\0")
    h.update(_sha256(path).encode() + b"\0")
  subs = {}
  for line in submodules.splitlines():
    parts = line.strip().lstrip("+-U").split()
    if len(parts) >= 2:
      subs[parts[1]] = ("absent " if line.startswith("-") else "") + parts[0]  # an uninitialised submodule is recorded, not dirt
  # dirty: a tracked identity file changed, or a submodule checked out at another commit ("+") or in conflict ("U")
  clean = status.strip() == "" and not any(line.startswith(("+", "U")) for line in submodules.splitlines())
  return {"commit": commit, "clean": clean, "tree_hash": h.hexdigest(), "submodules": subs, "files": count, "dirty": status.strip().splitlines()[:20]}


def identity_matches(a: dict | None, b: dict | None) -> tuple[bool, list[str]]:
  """Whether two source identities name the same code, with the reasons when they do not."""
  problems = []
  if not a or not b:
    return False, ["no source identity"]
  if a.get("commit") != b.get("commit"):
    problems.append(f"commit {str(a.get('commit'))[:9]} vs {str(b.get('commit'))[:9]}")
  if a.get("tree_hash") != b.get("tree_hash") or not a.get("tree_hash"):
    problems.append("source tree contents differ (or are unhashed)")
  if a.get("submodules") != b.get("submodules"):
    problems.append("submodule commits differ")
  if not a.get("clean") or not b.get("clean"):
    problems.append("working tree has uncommitted changes to the identity paths")
  return not problems, problems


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


def layout(base: Path) -> list[tuple[str, Path]]:
  return [(BINDING, base / BINDING)] + [(f"{GENERATED}/{lib}", base / GENERATED / lib) for lib in RUNTIME_LIBS]


def write_build_info(directory: Path, commit: str | None = None, identity: dict | None = None) -> dict:
  """The record of the build kept in `directory`: the source identity (commit, cleanliness, tree hash, submodules),
  gcc, toolchain and the hash of every file."""
  missing = [rel for rel, path in layout(directory) if not path.is_file()]
  if missing:
    raise NativeSolverError("native solver files missing: " + ", ".join(missing))
  identity = identity if identity is not None else source_identity()
  if commit is not None:
    identity = {**identity, "commit": commit}
  info = {"format": 2, "source_commit": identity.get("commit"), "source_identity": identity, "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
          "toolchain": toolchain(), "files": {rel: {"sha256": _sha256(path), "bytes": path.stat().st_size} for rel, path in layout(directory)}}
  (directory / BUILD_INFO).write_text(json.dumps(info, indent=1) + "\n")
  return info


def build(directory: Path, commit: str | None = None, mpc: Path = MPC) -> dict:
  """Build with tools/rivpilot/acados/build.py (gcc, cython, the acados python package) from a clean checkout, move the
  products into `directory`, clear the binding from the tree, record the build; returns the record."""
  if gcc_version() is None:
    raise NativeSolverError("no gcc on this host: the native solver cannot be built")
  identity = source_identity()
  if not identity.get("clean"):
    raise NativeSolverError("the checkout has uncommitted changes to the identity paths; commit or restore them before building: "
                            + "; ".join(identity.get("dirty") or [str(identity.get("problem"))]))
  subprocess.run([sys.executable, "-m", "tools.rivpilot.acados.build"], check=True, cwd=str(ROOT))
  directory = Path(directory)
  (directory / GENERATED).mkdir(parents=True, exist_ok=True)
  for (rel, dest), (_, src) in zip(layout(directory), layout(mpc), strict=True):
    if not src.is_file():
      raise NativeSolverError(f"build.py left no {rel}")
    shutil.copy2(src, dest)
  (mpc / BINDING).unlink()  # the tree stays compiler-free for the gate; c_generated_code is build.py's own cache
  return write_build_info(directory, commit, identity)


def verify(directory: Path, commit: str | None = None, identity: dict | None = None) -> dict:
  """The build record in `directory` against its files, this interpreter and the source tree. Raises on a missing or
  damaged build; a build from other code, or any uncommitted change in the identity paths now, verifies but is not
  eligible. `identity` defaults to the checkout's source_identity() (`commit` alone keeps old callers working)."""
  directory = Path(directory)
  info_path = directory / BUILD_INFO
  if not info_path.is_file():
    raise NativeSolverError(f"{directory}: no {BUILD_INFO} (build it with {BUILD_ARG})")
  info = json.loads(info_path.read_text())
  problems = []
  for rel, path in layout(directory):
    entry = (info.get("files") or {}).get(rel)
    if not path.is_file():
      problems.append(f"missing {rel}")
    elif entry is None or entry.get("sha256") != _sha256(path):
      problems.append(f"sha256 mismatch {rel}")
  tool = info.get("toolchain") or {}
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
  if identity is None:
    identity = source_identity() if commit is None else {"commit": commit, "clean": True, "tree_hash": None, "submodules": {}}
  built_identity = info.get("source_identity") or {"commit": info.get("source_commit"), "clean": False, "tree_hash": None, "submodules": {}}
  if commit is not None and identity.get("tree_hash") is None:  # a bare commit comparison, for callers that only know the commit
    matches = bool(commit) and built_identity.get("commit") == commit
    problems = ([] if matches else
                [f"built from {str(built_identity.get('commit'))[:9]}, the code under replay is {str(commit)[:9]} (rebuild with {BUILD_ARG})"])
  else:
    matches, problems = identity_matches(built_identity, identity)
    if not matches:
      problems = [f"the build does not match the code under replay: {'; '.join(problems)} (rebuild from a clean checkout with {BUILD_ARG})"]
  record = {"dir": str(directory), "source_commit": built_identity.get("commit"), "checkout_commit": identity.get("commit"),
            "source_identity": built_identity, "checkout_identity": identity, "commit_matches": built_identity.get("commit") == identity.get("commit"),
            "identity_matches": matches, "gcc": tool.get("gcc"), "built_at": info.get("built_at"), "toolchain": tool,
            "file_hashes": {rel: entry.get("sha256") for rel, entry in info["files"].items()}, "verified": True, "imported": False,
            "eligible": matches, "problems": problems}
  return record


def install(directory: Path, commit: str | None = None) -> dict:
  """verify() then import the binding from the directory under the planner's module name."""
  global RECORD
  record = verify(directory, commit)
  binding = Path(directory) / BINDING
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
  RECORD = record
  return record


def requested() -> tuple[Path | None, bool]:
  """(directory, build) asked for by the environment or the command line, read before the planner is imported."""
  directory = os.environ.get(DIR_ENV)
  argv = sys.argv
  for i, arg in enumerate(argv):
    if arg == DIR_ARG and i + 1 < len(argv):
      directory = argv[i + 1]
    elif arg.startswith(DIR_ARG + "="):
      directory = arg.split("=", 1)[1]
  build_asked = BUILD_ARG in argv or os.environ.get(BUILD_ENV) == "1"
  return (Path(directory) if directory else None), build_asked


def prepare() -> dict | None:
  """Build (or rebuild a stale or missing build) when asked, then verify and install the directory given; None when
  no directory was asked for."""
  directory, build_asked = requested()
  if directory is None:
    if build_asked:
      raise NativeSolverError(f"{BUILD_ARG} needs {DIR_ARG} (or {DIR_ENV}): where to keep the built solver")
    return None
  if build_asked:
    stale = True
    try:
      stale = not verify(directory)["eligible"]
    except NativeSolverError:
      pass
    if stale:
      build(directory)
  return install(directory)


def unverified_record(reason: str) -> dict:
  """The record of a native binding the oracle did not verify (an in-tree build without a provenance record): native,
  never acceptance evidence."""
  return {"verified": False, "imported": True, "eligible": False, "commit_matches": False, "identity_matches": False,
          "source_commit": None, "checkout_commit": checkout_commit(), "file_hashes": {}, "problems": [reason]}
