"""Exercise the real rednose builder in a private, fixed-path Linux build directory."""
import ctypes
import filecmp
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
LOCATIOND = ROOT / "openpilot/selfdrive/locationd"
SOURCES = ("car.cpp", "car.h", "pose.cpp", "pose.h")
LIBRARIES = ("libcar.so", "libpose.so")

# Use the pinned tool and scripts without building the rest of openpilot. Pass a
# conflicting construction seed and check what SCons actually passes to each child.
SCONSTRUCT = """
import os

root = os.environ["ROOT"]
seed = os.environ["PYTHONHASHSEED"]
child = dict(PATH=os.environ["PATH"], PYTHONPATH=root + ":" + root + "/rednose_repo",
             TMPDIR=os.environ["TMPDIR"], PYTHONHASHSEED=seed, SENTINEL="preserved")
env = Environment(ENV=child.copy(), CXXFLAGS=["-std=c++17", "-g"], CPPPATH=[root + "/rednose_repo"],
                  REDNOSE_ROOT=root + "/rednose_repo", tools=["default", "rednose_filter"],
                  toolpath=[root + "/rednose_repo/site_scons/site_tools"])
spawn = env["SPAWN"]
def check_env(sh, escape, cmd, args, environ):
  expected = ARGUMENTS["expected"] if cmd.endswith("_kf.py") else seed
  assert environ == dict(child, PYTHONHASHSEED=expected), (cmd, environ)
  return spawn(sh, escape, cmd, args, environ)

env["SPAWN"] = check_env
CacheDir("cache")
rednose = None
Export("env", "rednose")
SConscript("locationd/SConscript")
assert env["ENV"] == child and os.environ["PYTHONHASHSEED"] == seed
env.Command("unrelated", [], "printenv PYTHONHASHSEED > $TARGET")
"""

# Pre-fix cache keys have no seed dependency.
LEGACY = """
Import("env")
for name in ("car", "pose"):
  env.RednoseCompileFilter(target=name, filter_gen_script=f"models/{name}_kf.py",
                           output_dir="models/generated", gen_script_deps=["models/constants.py"])
"""


def predict(directory: Path, model: str) -> np.ndarray:
  lib = ctypes.CDLL(str(directory / f"lib{model}.so"))
  if model == "car":
    params = {"rotational_inertia": 2.1, "center_to_front": 1.2, "center_to_rear": 1.5, "stiffness_front": 50, "stiffness_rear": 55}
    for key, value in params.items():
      setter = getattr(lib, f"car_set_{key}")
      setter.restype = None
      setter(ctypes.c_double(value))
    state = np.array([1., 15., .01, .02, 12., .5, .1, .15, .03])
  else:
    state = np.linspace(.01, .18, 18)
  covariance = np.eye(state.size)
  noise = covariance * .001
  step = getattr(lib, f"{model}_predict")
  step.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_double]
  step.restype = None
  step(state.ctypes.data, covariance.ctypes.data, noise.ctypes.data, .05)
  result = np.concatenate((state, covariance.ravel()))
  assert np.isfinite(result).all()
  return result


@unittest.skipUnless(sys.platform.startswith("linux"), "compares Linux shared objects")
class TestLocationdCodegen(unittest.TestCase):
  def test_reproducible_filters(self):
    with tempfile.TemporaryDirectory() as tmp:
      work = Path(tmp)
      models = work / "locationd/models"
      models.mkdir(parents=True)
      for name in ("car_kf.py", "pose_kf.py", "constants.py"):
        shutil.copy2(LOCATIOND / "models" / name, models)
      (work / "SConstruct").write_text(SCONSTRUCT)
      script = work / "locationd/SConscript"
      fixed = (LOCATIOND / "SConscript").read_text()
      generated = models / "generated"

      def build(seed: str, expected: str, files=LIBRARIES):
        targets = [f"locationd/models/generated/{name}" for name in files]
        return subprocess.check_output(
          [sys.executable, "-m", "SCons", "-j2", f"expected={expected}", "unrelated", *targets],
          cwd=work, env=dict(os.environ, ROOT=str(ROOT), TMPDIR=tmp, PYTHONHASHSEED=seed), timeout=180, text=True,
        )

      script.write_text(LEGACY)
      build("17", "17")
      legacy = shutil.copytree(generated, work / "legacy", ignore=shutil.ignore_patterns("*.os"))
      unrelated = (work / "unrelated").stat().st_mtime_ns

      # Keep both the old cache and the old signatures and outputs in place.
      script.write_text(fixed)
      build("17", "42")
      self.assertEqual((work / "unrelated").stat().st_mtime_ns, unrelated)
      for name in SOURCES:
        old, new = (legacy / name).read_bytes(), (generated / name).read_bytes()
        self.assertTrue(old != new, name)
        self.assertEqual(re.sub(rb"out_\d+", b"out", old), re.sub(rb"out_\d+", b"out", new), name)
      for model in ("car", "pose"):
        np.testing.assert_array_equal(predict(legacy, model), predict(generated, model))

      # Two independent cold builds, at the same path because debug info embeds it.
      warm = generated.rename(work / "warm")
      for seed in ("1", "999"):
        (work / ".sconsign.dblite").unlink()
        shutil.rmtree(work / "cache")
        build(seed, "42")
        for name in SOURCES + LIBRARIES:
          self.assertTrue(filecmp.cmp(warm / name, generated / name, shallow=False), name)
        self.assertEqual((work / "unrelated").read_text().strip(), seed)
        if seed == "1":
          generated.rename(work / "cold")

      timestamps = {p: p.stat().st_mtime_ns for p in generated.iterdir()}
      build("7", "42")
      for path, timestamp in timestamps.items():
        self.assertEqual(path.stat().st_mtime_ns, timestamp, path.name)

      # Changing only the seed must miss the warm cache. Reverting must hit it.
      script.write_text(fixed.replace('hash_seed = "42"', 'hash_seed = "43"'))
      build("999", "43", SOURCES)
      for name in SOURCES:
        self.assertFalse(filecmp.cmp(warm / name, generated / name, shallow=False), name)
      script.write_text(fixed)
      output = build("999", "42", SOURCES)
      for name in SOURCES:
        self.assertIn(f"Retrieved `locationd/models/generated/{name}' from cache", output)
        self.assertTrue(filecmp.cmp(warm / name, generated / name, shallow=False), name)
