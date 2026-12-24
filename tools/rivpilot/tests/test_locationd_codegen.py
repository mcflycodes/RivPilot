"""Exercise the real rednose builder in a private, fixed-path Linux build directory."""
import ctypes
import filecmp
import json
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
import json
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
  actual = environ["PYTHONHASHSEED"]
  assert environ == dict(child, PYTHONHASHSEED=actual), (cmd, environ)
  with open("spawns.jsonl", "a") as trace:
    print(json.dumps([cmd, args, actual]), file=trace)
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


def generator_name(cmd: str, args: list[str], work: Path) -> str | None:
  # SCons passes the executable as both cmd and argv[0]. Rednose currently
  # executes the scripts directly, but Python can also be the executable.
  if re.fullmatch(r"python(?:3(?:\.\d+)?)?", Path(cmd.strip('"')).name):
    args = args[1:]
  if len(args) != 3:
    return None
  script, model, output = (arg.strip('"') for arg in args)
  models = work / "locationd/models"
  if model in ("car", "pose") and work / script == models / f"{model}_kf.py" and work / output == models / "generated":
    return model
  return None


@unittest.skipUnless(sys.platform.startswith("linux"), "compares Linux shared objects")
class TestLocationdCodegen(unittest.TestCase):
  def test_generator_commands(self):
    for model in ("car", "pose"):
      args = [f"locationd/models/{model}_kf.py", model, "locationd/models/generated"]
      for prefix in ([], ["python3"], ["/usr/bin/python3.12"]):
        argv = prefix + args
        self.assertEqual(generator_name(argv[0], argv, ROOT), model)
      absolute = [sys.executable, f'"{ROOT / args[0]}"', model, str(ROOT / args[2])]
      self.assertEqual(generator_name(sys.executable, absolute, ROOT), model)
      self.assertIsNone(generator_name("g++", ["g++", *args], ROOT))
      self.assertIsNone(generator_name("python", ["python", f"other/{model}_kf.py", *args[1:]], ROOT))

  def prepare(self, work: Path):
    models = work / "locationd/models"
    models.mkdir(parents=True)
    for name in ("car_kf.py", "pose_kf.py", "constants.py"):
      shutil.copy2(LOCATIOND / "models" / name, models)
    (work / "SConstruct").write_text(SCONSTRUCT)
    return work / "locationd/SConscript", models / "generated"

  def build(self, work: Path, seed: str, expected: str | None, files=LIBRARIES):
    targets = [f"locationd/models/generated/{name}" for name in files]
    trace = work / "spawns.jsonl"
    trace.write_text("")
    output = subprocess.check_output(
      [sys.executable, "-m", "SCons", "-j2", "--cache-debug=-", "unrelated", *targets],
      cwd=work, env=dict(os.environ, ROOT=str(ROOT), TMPDIR=str(work), PYTHONHASHSEED=seed), timeout=180, text=True,
    )
    spawns = trace.read_text()
    print(output, spawns)
    seen = []
    for line in spawns.splitlines():
      cmd, args, actual = json.loads(line)
      self.assertEqual(cmd, args[0])
      model = generator_name(cmd, args, work)
      if model:
        seen.append(model)
      self.assertEqual(actual, expected if model else seed, args)
    self.assertCountEqual(seen, ["car", "pose"] if expected else [])
    if expected is None:
      self.assertEqual(spawns, "", "unexpected command on cache hit or no-op")
    return output

  def test_cache_without_signatures(self):
    with tempfile.TemporaryDirectory() as tmp:
      work = Path(tmp)
      script, generated = self.prepare(work)
      fixed = (LOCATIOND / "SConscript").read_text()
      changed = fixed.replace('hash_seed = "42"', 'hash_seed = "43"')
      snapshots: dict[str, dict[str, bytes]] = {}
      for rules, expected in ((LEGACY, "17"), (fixed, "42"), (changed, "43"), (fixed, None)):
        # Retain only the cache between builds, including stale entries from every prior seed.
        if snapshots:
          (work / ".sconsign.dblite").unlink()
          (work / "unrelated").unlink()
          shutil.rmtree(generated)
        script.write_text(rules)
        output = self.build(work, "17", expected, SOURCES)
        if snapshots:
          self.assertIn("Retrieved `unrelated' from cache", output)
        self.assertEqual((work / "unrelated").read_text().strip(), "17")
        snapshot = {name: (generated / name).read_bytes() for name in SOURCES}
        for name, data in snapshot.items():
          target = f"locationd/models/generated/{name}"
          hit = f"Retrieved `{target}' from cache"
          if expected is None:
            self.assertIn(hit, output)
            self.assertEqual(data, snapshots["42"][name], name)
          else:
            self.assertNotIn(hit, output)
            self.assertIn(f"CachePush({target}):  pushing to", output)
            self.assertTrue(all(data != previous[name] for previous in snapshots.values()), name)
        if expected is not None:
          snapshots[expected] = snapshot

  def test_reproducible_filters(self):
    with tempfile.TemporaryDirectory() as tmp:
      work = Path(tmp)
      script, generated = self.prepare(work)
      fixed = (LOCATIOND / "SConscript").read_text()

      script.write_text(LEGACY)
      self.build(work, "17", "17")
      legacy = shutil.copytree(generated, work / "legacy", ignore=shutil.ignore_patterns("*.os"))
      unrelated = (work / "unrelated").stat().st_mtime_ns

      # Keep both the old cache and the old signatures and outputs in place.
      script.write_text(fixed)
      self.build(work, "17", "42")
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
        self.build(work, seed, "42")
        for name in SOURCES + LIBRARIES:
          self.assertTrue(filecmp.cmp(warm / name, generated / name, shallow=False), name)
        self.assertEqual((work / "unrelated").read_text().strip(), seed)
        if seed == "1":
          generated.rename(work / "cold")

      timestamps = {p: p.stat().st_mtime_ns for p in [*generated.iterdir(), work / "unrelated"]}
      self.build(work, "7", None)
      for path, timestamp in timestamps.items():
        self.assertEqual(path.stat().st_mtime_ns, timestamp, path.name)

      # Changing only the seed must miss the warm cache. Reverting must hit it.
      script.write_text(fixed.replace('hash_seed = "42"', 'hash_seed = "43"'))
      self.build(work, "999", "43", SOURCES)
      for name in SOURCES:
        self.assertFalse(filecmp.cmp(warm / name, generated / name, shallow=False), name)
      script.write_text(fixed)
      output = self.build(work, "999", None, SOURCES)
      for name in SOURCES:
        self.assertIn(f"Retrieved `locationd/models/generated/{name}' from cache", output)
        self.assertTrue(filecmp.cmp(warm / name, generated / name, shallow=False), name)
