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


# The paths whose contents decide what the solver and the replayed planner are: the data the planner reads (schemas,
# the car port's DBC and values), the build recipe, the lock. Python code is covered by the import closure below.
IDENTITY_PATHS = ("openpilot/selfdrive/controls", "openpilot/sunnypilot/selfdrive/controls", "openpilot/selfdrive/modeld/constants.py",
                  "openpilot/cereal", "openpilot/common", "opendbc_repo/opendbc/car/rivian", "opendbc_repo/opendbc/dbc/rivian_primary_actuator.dbc",
                  "tools/rivpilot/acados/build.py", "tools/rivpilot/replay", "tools/rivpilot/sim", "uv.lock")
# the Python entry points of the replay and the build: every module they import inside the repository is identity too
CLOSURE_ROOTS = ("tools/rivpilot/replay/planner_oracle.py", "tools/rivpilot/acados/build.py", "tools/rivpilot/sim/launch.py",
                 "tools/rivpilot/sim/rivian_plant.py", "tools/rivpilot/tests/host_env.py")
PACKAGE_DIRS = {"openpilot": "openpilot", "tools": "tools", "opendbc": "opendbc_repo/opendbc"}  # top-level package -> repo directory
# the evaluator: the code that turns frames into metrics and a report. It is kept out of the replay identity so that
# re-evaluating stored frames with a newer evaluator can be recorded as such, never silently inherit eligibility
EVALUATOR_FILES = ("tools/rivpilot/replay/oracle_metrics.py", "tools/rivpilot/replay/oracle_report.py")


def _module_candidates(name: str) -> list[str]:
  parts = name.split(".")
  if parts[0] not in PACKAGE_DIRS:
    return []
  base = PACKAGE_DIRS[parts[0]]
  rel = "/".join([base, *parts[1:]]) if len(parts) > 1 else base
  out = [rel + ".py", rel + "/__init__.py"]
  for i in range(1, len(parts)):  # package __init__ files along the way
    out.append("/".join([base, *parts[1:i]]) + "/__init__.py" if i > 1 else base + "/__init__.py")
  return out


def _relative_candidates(rel: str, level: int, module: str | None, aliases: list[str]) -> list[str]:
  """Repo-relative files a `from .mod import name` (level dots) in file `rel` can resolve to: the package is the
  importing file's directory, each further dot goes one directory up; the module and each imported name may be a
  module or a package."""
  package = Path(rel).parent
  for _ in range(level - 1):
    package = package.parent
  base = package / module.replace(".", "/") if module else package
  out = [str(base) + ".py", str(base / "__init__.py")] if module else [str(base / "__init__.py")]
  for alias in aliases:
    out += [str(base / (alias + ".py")), str(base / alias / "__init__.py")]
  return out


def import_closure(root: Path = ROOT, roots: tuple[str, ...] = CLOSURE_ROOTS) -> list[str]:
  """Every repository Python file reachable from the entry points through static imports (a breadth-first walk of
  `import a.b`, `from a.b import c` and relative `from .b import c` statements, the latter resolved against the
  importing file's package), repo-relative, sorted. Modules outside the repository are not identity (they are
  pinned by uv.lock)."""
  import ast
  seen: set[str] = set()
  queue = [r for r in roots if (root / r).is_file()]
  while queue:
    rel = queue.pop()
    if rel in seen:
      continue
    seen.add(rel)
    try:
      tree = ast.parse((root / rel).read_text(), filename=rel)
    except (SyntaxError, UnicodeDecodeError, OSError):
      continue
    names: list[str] = []
    candidates: list[str] = []
    for node in ast.walk(tree):
      if isinstance(node, ast.Import):
        names += [alias.name for alias in node.names]
      elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
        names.append(node.module)
        names += [f"{node.module}.{alias.name}" for alias in node.names]
      elif isinstance(node, ast.ImportFrom) and node.level > 0:
        candidates += _relative_candidates(rel, node.level, node.module, [alias.name for alias in node.names])
    for name in names:
      candidates += _module_candidates(name)
    for cand in candidates:
      if (root / cand).is_file() and cand not in seen:
        queue.append(cand)
  return sorted(seen)


def identity_files(root: Path = ROOT, paths: tuple[str, ...] = IDENTITY_PATHS, roots: tuple[str, ...] = CLOSURE_ROOTS) -> list[str]:
  """The tracked files under the identity paths plus the import closure, sorted and unique. Without git (a copied
  tree) the files on disk under the paths stand in, so the identity is still a hash of the code, only unbound from a
  commit."""
  try:
    tracked = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", "--", *paths], text=True).split("\0")
  except (OSError, subprocess.CalledProcessError):
    tracked = []
    for rel in paths:
      p = root / rel
      if p.is_file():
        tracked.append(rel)
      elif p.is_dir():
        tracked += [str(f.relative_to(root)) for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc"]
  return sorted({f for f in tracked if f} | set(import_closure(root, roots)))


def source_identity(root: Path = ROOT, paths: tuple[str, ...] = IDENTITY_PATHS, roots: tuple[str, ...] = CLOSURE_ROOTS) -> dict:
  """What the source tree is: HEAD, whether the identity files are clean, the submodule commits, a hash over the
  working-tree contents of the replay identity files (the identity paths plus the import closure, minus the
  evaluator), and a separate hash of the evaluator files."""
  commit = checkout_commit(root)
  files = identity_files(root, paths, roots)
  try:
    status = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no", "--", *paths, *files], text=True)
    submodules = subprocess.check_output(["git", "-C", str(root), "submodule", "status", "--recursive"], text=True)
  except (OSError, subprocess.CalledProcessError):
    status, submodules = None, ""
  h, he = hashlib.sha256(), hashlib.sha256()
  count = 0
  for rel in files:
    path = root / rel
    if not path.is_file():
      continue  # a deleted tracked file is already a dirty status
    target = he if rel in EVALUATOR_FILES else h
    count += 1
    target.update(rel.encode() + b"\0")
    target.update(_sha256(path).encode() + b"\0")
  subs = {}
  for line in submodules.splitlines():
    parts = line.strip().lstrip("+-U").split()
    if len(parts) >= 2:
      subs[parts[1]] = ("absent " if line.startswith("-") else "") + parts[0]  # an uninitialised submodule is recorded, not dirt
  # dirty: a tracked identity file changed, or a submodule checked out at another commit ("+") or in conflict ("U");
  # without git the cleanliness is unknown, so the identity never qualifies a build as eligible
  clean = status is not None and status.strip() == "" and not any(line.startswith(("+", "U")) for line in submodules.splitlines())
  out = {"commit": commit, "clean": clean, "tree_hash": h.hexdigest(), "evaluator_hash": he.hexdigest(), "submodules": subs, "files": count,
         "dirty": (status or "").strip().splitlines()[:20]}
  if status is None:
    out["problem"] = "not a git checkout: the identity is a hash of the code on disk, unbound from a commit"
  return out


def identity_matches(a: dict | None, b: dict | None) -> tuple[bool, list[str]]:
  """Whether two source identities name the same replay code, with the reasons when they do not. A full identity
  (with a tree hash) is required on both sides: a commit alone never matches."""
  problems = []
  if not a or not b:
    return False, ["no source identity"]
  if not a.get("tree_hash") or not b.get("tree_hash"):
    return False, ["source identity without a tree hash (a commit alone is not an identity)"]
  if a.get("commit") != b.get("commit"):
    problems.append(f"commit {str(a.get('commit'))[:9]} vs {str(b.get('commit'))[:9]}")
  if a.get("tree_hash") != b.get("tree_hash"):
    problems.append("replay source contents differ")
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
  info = {"format": 3, "source_commit": identity.get("commit"), "source_identity": identity, "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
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


def verify(directory: Path, identity: dict | None = None) -> dict:
  """The build record in `directory` against its files, this interpreter and the source tree. Raises on a missing or
  damaged build; a build from other code, or any uncommitted change in the identity files now, verifies but is not
  eligible. `identity` is the current source identity (a full one, with a tree hash; default: the checkout's own)."""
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
    identity = source_identity()
  built_identity = info.get("source_identity") or {"commit": info.get("source_commit"), "clean": False, "tree_hash": None, "submodules": {}}
  matches, problems = identity_matches(built_identity, identity)
  if not matches:
    problems = [f"the build does not match the code under replay: {'; '.join(problems)} (rebuild from a clean checkout with {BUILD_ARG})"]
  record = {"dir": str(directory), "source_commit": built_identity.get("commit"), "checkout_commit": identity.get("commit"),
            "source_identity": built_identity, "checkout_identity": identity, "commit_matches": built_identity.get("commit") == identity.get("commit"),
            "identity_matches": matches, "gcc": tool.get("gcc"), "built_at": info.get("built_at"), "toolchain": tool,
            "file_hashes": {rel: entry.get("sha256") for rel, entry in info["files"].items()}, "verified": True, "imported": False,
            "eligible": matches, "problems": problems}
  return record


def install(directory: Path, identity: dict | None = None) -> dict:
  """verify() against the current source identity, then import the binding from the directory under the planner's
  module name."""
  global RECORD
  record = verify(directory, identity)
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
