"""Package the compiled production longitudinal solver for a host without a C compiler.

After tools/rivpilot/acados/build.py has run (CI only), copies the files the planner needs to import the native
solver (the Cython binding, the generated solver library and the acados runtime libraries it links with the
$ORIGIN rpaths build.py sets) into a directory with a manifest: the source commit, the runner's OS, glibc, Python
ABI and numpy, and the sha256 of every file. The replay oracle verifies the manifest before it uses the files
(tools/rivpilot/replay/native_solver.py). Only repository code and its build products are packaged.

  uv run --no-sync python -m tools.rivpilot.acados.package OUT_DIR [--commit SHA] [--merge-commit SHA]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MPC = ROOT / "openpilot/selfdrive/controls/lib/longitudinal_mpc_lib"
BINDING = "acados_ocp_solver_pyx.so"
GENERATED = "c_generated_code"
RUNTIME_LIBS = ("libacados_ocp_solver_long.so", "libacados.so", "libblasfeo.so", "libhpipm.so", "libqpOASES_e.so.3.1")
MANIFEST = "manifest.json"
FORMAT = 1


def sha256(path: Path) -> str:
  h = hashlib.sha256()
  with path.open("rb") as f:
    for chunk in iter(lambda: f.read(1 << 20), b""):
      h.update(chunk)
  return h.hexdigest()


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
          "ext_suffix": sysconfig.get_config_var("EXT_SUFFIX"), "numpy": numpy_version}


def git_commit(root: Path = ROOT) -> str | None:
  try:
    return subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
  except (OSError, subprocess.CalledProcessError):
    return None


def package(out: Path, commit: str | None = None, merge_commit: str | None = None, mpc: Path = MPC) -> dict:
  """Copy the native files into `out` (binding at the top, runtime libraries under c_generated_code/) and write the
  manifest; returns it. Missing files are an error: nothing partial is packaged."""
  files = [(mpc / BINDING, Path(BINDING))] + [(mpc / GENERATED / lib, Path(GENERATED) / lib) for lib in RUNTIME_LIBS]
  missing = [str(src) for src, _ in files if not src.is_file()]
  if missing:
    raise FileNotFoundError("native solver files not built: " + ", ".join(missing))
  out.mkdir(parents=True, exist_ok=True)
  (out / GENERATED).mkdir(exist_ok=True)
  entries = {}
  for src, rel in files:
    shutil.copy2(src, out / rel)
    entries[rel.as_posix()] = {"sha256": sha256(out / rel), "bytes": (out / rel).stat().st_size}
  manifest = {"format": FORMAT, "source_commit": commit or git_commit(), "merge_commit": merge_commit, "toolchain": toolchain(),
              "files": entries, "binding": BINDING, "layout": "binding at the top, runtime libraries under c_generated_code (rpath $ORIGIN)"}
  (out / MANIFEST).write_text(json.dumps(manifest, indent=1) + "\n")
  return manifest


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("out", type=Path)
  parser.add_argument("--commit", help="the source commit the solver was built from (default: git HEAD)")
  parser.add_argument("--merge-commit", help="the merge commit CI checked out, when it differs from the PR head")
  args = parser.parse_args(argv)
  manifest = package(args.out, args.commit, args.merge_commit)
  tool = manifest["toolchain"]
  print(f"{args.out}: {len(manifest['files'])} files from {manifest['source_commit']} ({tool['ext_suffix']}, glibc {tool['glibc']})")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
