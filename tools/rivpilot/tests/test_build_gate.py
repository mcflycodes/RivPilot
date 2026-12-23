import contextlib
import fcntl
import hashlib
import io
import json
import math
import os
import re
import shutil
import stat
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import warnings
from pathlib import Path
from unittest import mock

import numpy as np

from tools.rivpilot.gate import compare, isolation, manifest, metrics, report, run
from tools.rivpilot.gate.inbuild import isolated, warm_start, worker
from tools.rivpilot.gate.metrics import Signals

HZ = 100
# A stand-in for the in-build worker. It follows the same contract: the result names the job's nonce and the
# digest of the signals it wrote. GATE_FAKE=MODE:TREE makes it misbehave in the tree of that name, and it
# appends every start to the file GATE_FAKE_RUNS names.
FAKE_WORKER = '''
import hashlib, json, os, signal, subprocess, sys, time
from pathlib import Path
import numpy as np
tree = Path.cwd()
sync = os.environ.get("GATE_SYNC")
def said_read(segments):  # of which bytes the car is told, as the real worker says before it names the car
  def digest(segment):
    try:
      return hashlib.sha256(Path(segment).read_bytes()).hexdigest()
    except OSError:
      return hashlib.sha256(segment.encode()).hexdigest()
  how = os.environ.get("GATE_FAKE_READ", "")
  if how == "unsaid":
    return
  read = [("0" * 64 if how == "other" else digest(s)) for s in segments][: None if how != "fewer" else -1]
  print("\x1egate-read:" + json.dumps({"segments_sha256": read, "whole": how != "cut"}), flush=True)
def wait_for(name):
  for _ in range(3000):
    if (Path(sync) / name).exists():
      return
    time.sleep(0.01)
  sys.exit(9)
mode, _, target = os.environ.get("GATE_FAKE", ":").partition(":")
mode = mode if target in (tree.name, "*") else ""
if json.loads(Path(sys.argv[1]).read_text()).get("identify"):
  # asked only whose car the recording is: no replay, no result, and not counted as a start
  with open(os.environ["GATE_FAKE_RUNS"] + ".identify", "a") as f:
    f.write(f"{tree.name}\\n")
  if mode == "no-identity" or os.environ.get("GATE_FAKE_NO_IDENTITY"):
    sys.exit(1)
  if os.environ.get("GATE_FAKE_TWO_CARS"):  # its segments are of two cars: both numbers are kept out, and no car is told
    two = os.environ["GATE_FAKE_TWO_CARS"].split(",")
    print("\x1egate-keep-out-only:" + json.dumps(two), flush=True)
    print(f"card saw x{two[0]}y and {two[1]}", flush=True)
    sys.exit(1)
  # the car is read: its number, or that it has none on record
  said_read(json.loads(Path(sys.argv[1]).read_text())["segments"])
  print("\x1egate-keep-out:" + json.dumps([] if mode == "no-number" else [os.environ.get("GATE_FAKE_CAR") or "ODDCAR0002"]), flush=True)
  # (or it says so and then fails all the same)
  sys.exit(int(os.environ.get("GATE_FAKE_IDENTITY_ENDS", "0")))
if sync:  # two workers in step: neither reads its job before both are running
  (Path(sync) / f"{tree.name}.started").touch()
  wait_for("go")
job = json.loads(Path(sys.argv[1]).read_text())
out = Path(job["out_dir"])
with open(os.environ["GATE_FAKE_RUNS"], "a") as f:
  f.write(f"{tree.name}/{job['id']}\\n")
if job["id"] == "broken":
  sys.exit(3)
if os.environ.get("GATE_FAKE_TWO_CARS"):
  two = os.environ["GATE_FAKE_TWO_CARS"].split(",")
  print("\x1egate-keep-out-only:" + json.dumps(two), flush=True)
  print(f"card saw x{two[0]}y and {two[1]}", flush=True)
  (out / "card.stderr.txt").write_text(f"card: x{two[1]}y")
  (out / "meta.json").write_text(json.dumps({"status": "error", "nonce": job["nonce"], "error": f"not one car: {two[0]} and x{two[1]}y"}))
  sys.exit(1)
# GATE_ISO=what,...: what a worker does to the places a sandbox gives it. It refuses on the host's own: nothing
# here may write to the host's shared memory.
iso = [a for a in os.environ.get("GATE_ISO", "").split(",") if a]
if iso:
  host = json.loads(os.environ["GATE_ISO_HOST"])
  on_host = os.readlink("/proc/self/ns/pid") == host["pid_ns"], os.stat("/dev/shm").st_dev == host["shm_dev"], os.stat("/tmp").st_dev == host["tmp_dev"]
  if any(on_host):
    print("gate-test: not in a sandbox, nothing is written", flush=True)
    sys.exit(77)
  seen = {"pid": os.getpid(), "pid_ns": os.readlink("/proc/self/ns/pid"), "shm": os.listdir("/dev/shm"), "tmp": sorted(os.listdir("/tmp")),
          "processes": len([p for p in os.listdir("/proc") if p.isdigit()]),
          "shm_limit": [os.statvfs("/dev/shm").f_blocks * os.statvfs("/dev/shm").f_frsize, os.statvfs("/dev/shm").f_files],
          "tmpdir": os.environ.get("TMPDIR"),
          "name": "rivpilot-gate-test-" + job["nonce"]}
  with open(os.environ["GATE_FAKE_RUNS"] + ".iso", "a") as f:
    f.write(json.dumps(seen) + chr(10))
  if "mark" in iso:
    for where in ("/dev/shm", "/tmp"):
      Path(where, seen["name"]).write_bytes(b"x" * 4096)
  if "beat" in iso:  # a process that leaves the worker's session and group, and writes to disk for as long as it lives
    beat = "import sys, time" + chr(10) + "while True:" + chr(10) + "  open(sys.argv[1], 'a').write('.')" + chr(10) + "  time.sleep(0.02)"
    subprocess.Popen([sys.executable, "-c", beat, os.environ["GATE_FAKE_RUNS"] + ".beat." + tree.name + "." + job["id"]], start_new_session=True)
    time.sleep(0.3)
  try:
    if "fill-bytes" in iso:
      with open("/dev/shm/big", "wb") as f:
        for _ in range(4096):
          f.write(b"x" * 65536)
    if "peak" in iso:  # nearly all of it held for a while, and nothing of it at the end
      Path("/dev/shm/held").write_bytes(b"x" * (1000 << 10))
      time.sleep(1.0)
      os.unlink("/dev/shm/held")
    if "fill-files" in iso:
      for i in range(100000):
        open(f"/dev/shm/f{i}", "w").close()
  except OSError as e:
    print(f"gate-test: refused: {e}", flush=True)  # and it goes on as if nothing had happened
  if "crash" in iso:
    os.kill(os.getpid(), signal.SIGSEGV)
  if "hang" in iso:
    time.sleep(120)
if mode == "kill":
  os.kill(os.getpid(), signal.SIGKILL)
if mode in ("hang", "vin-hang"):
  if mode == "vin-hang":
    print("fingerprinted XXXXXXXXXXX000001 on bus 0", flush=True)
  child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
  Path(os.environ["GATE_FAKE_RUNS"] + ".child").write_text(str(child.pid))
  time.sleep(120)
if mode == "says":
  says = os.environ["GATE_FAKE_SAYS"]
  print(f"card saw {says} on bus 0", flush=True)
  (out / "card.stderr.txt").write_text(f"card: {says}")
  failed = {"status": "error", "nonce": job["nonce"], "error": f"no DBC for {says}", "build": job["build"], "scenario": job["id"]}
  (out / "meta.json").write_text(json.dumps(failed))
  sys.exit(1)
if mode == "tells":  # the car's number run together with other text, as no shape gives it away
  says = os.environ["GATE_FAKE_SAYS"]
  said_read(job["segments"])
  print("\x1egate-keep-out:" + json.dumps(["XXXXXXXXXXX000001"]), flush=True)
  print(f"card saw {says} on bus 0", flush=True)
  (out / "card.stderr.txt").write_text(f"card: {says}")
  failed = {"status": "error", "nonce": job["nonce"], "error": f"no DBC for {says}", "build": job["build"], "scenario": job["id"]}
  (out / "meta.json").write_text(json.dumps(failed))
  sys.exit(1)
if mode == "vin":
  print("fingerprinted XXXXXXXXXXX000001 on bus 0", flush=True)
  (out / "meta.json").write_text(json.dumps({"status": "error", "nonce": job["nonce"], "error": "no DBC for XXXXXXXXXXX000001"}))
  sys.exit(1)
t = np.arange(job["window"][0], job["window"][1] + 0.005, 0.01)
t = np.concatenate(([t[0] - 0.01], t))  # one sample of pre-roll: what was in force a step before the window is known
shift = 0.5 if "shifted" in tree.name else 0.0
arrays = {"meta/wire_profile": np.array([1.0])}
def series(prefix, name, **columns):
  arrays[f"{prefix}/{name}/t"] = t
  for column, value in columns.items():
    arrays[f"{prefix}/{name}/{column}"] = np.full(len(t), float(value))
for name in ("angle", "torque", "accel"):
  arrays[f"meta/wire/{name}"] = np.array([1.0])
series("log", "carState", vEgo=20, aEgo=0, steeringAngleDeg=0, brakePressed=0, canValid=1, msgValid=1, leftBlinker=0, rightBlinker=0, steeringPressed=0)
series("log", "modelV2", laneLeftY=-1.8, laneRightY=1.8, laneLeftProb=0.9, laneRightProb=0.9, msgValid=1)
if tree.name in os.environ.get("GATE_FAKE_BLINKER", "").split(","):  # this build reads the recording's blinker as on
  arrays["log/carState/leftBlinker"][:] = 1.0
for prefix in ("log", "out"):
  series(prefix, "carControl", latActive=1, longActive=1, accel=0, curvature=0, msgValid=1)
  series(prefix, "wire/angle", enable=1, cmd=1.0 + (shift if prefix == "out" else 0.0), ok=1, msgValid=1)
  series(prefix, "wire/torque", enable=0, cmd=0, ok=1, msgValid=1)
  series(prefix, "wire/accel", enable=1, cmd=0, ok=1, msgValid=1)
for prefix in ("log", "out"):
  series(prefix, "longitudinalPlan", aTarget=0, msgValid=1)
  series(prefix, "radarState", **{"lead0.status": 0, "lead0.dRel": 0, "msgValid": 1})
series("out", "vehicleParameters", angleOffsetDeg=0.5, msgValid=1)
np.savez_compressed(out / "signals.npz", **arrays)
# the recording's side by itself, as the real worker keeps it before it replays anything
np.savez_compressed(out / "recording.npz", **{k: v for k, v in arrays.items() if not k.startswith("out/")})
meta = {"status": "ok", "recording_sha256": hashlib.sha256((out / "recording.npz").read_bytes()).hexdigest(), "unsettled": [],
        "notes": [], "seconds": 0.1, "nonce": job["nonce"], "brand": "rivian", "wire": ["accel", "angle", "torque"],
        "build": job["build"], "scenario": job["id"],
        "fingerprint": "OTHER_CAR" if mode == "othercar" else "CAR", "replayed_fingerprint": "CAR",
        "signals_sha256": hashlib.sha256((out / "signals.npz").read_bytes()).hexdigest()}
def read(segment):  # the bytes this worker "replayed", named by their digest as the real one does
  try:
    return Path(segment).read_bytes()
  except OSError:
    return segment.encode()
meta["segments_sha256"] = [hashlib.sha256(read(s)).hexdigest() for s in job["segments"]]
if mode == "unsettled":
  meta["unsettled"] = ["the port took it back before the car's messages were complete"]
# what the recording holds: all of the window and more, or (by mode) less at one end, or it is not said
EXTENTS = {"short": [0, 4_800_000_000], "one-ns-short": [0, 4_999_999_999], "late": [1, 10**10], "to-the-end": [0, 5 * 10**9]}
meta["recorded_ns"] = EXTENTS.get(mode, [-10**9, 10**10])
if mode == "no-extent":
  del meta["recorded_ns"]
said_read(job["segments"])  # a worker that replays says which bytes it read, and that it read them to their end
if mode != "car-not-read":  # and tells the runner the car's number, or that it has none on record
  print("\x1egate-keep-out:" + json.dumps([] if mode == "no-number" else [os.environ.get("GATE_FAKE_CAR") or "ODDCAR0002"]), flush=True)
if mode == "no-start-report":  # a result from before results said how the replay started
  del meta["unsettled"]
receipt = {"nonce": job["nonce"], "recording_sha256": meta["recording_sha256"], "segments_sha256": meta["segments_sha256"]}
if mode != "no-receipt":
  (out / "recording.json").write_text(json.dumps(receipt))
if mode in ("die-after", "die-after-other", "die-after-old", "no-receipt"):
  # killed while it replays: no result, only what it kept of the recording and vouched for when it had read it
  if mode == "die-after-other":
    np.savez_compressed(out / "recording.npz", **{**arrays, "extra": np.zeros(1)})
  if mode == "die-after-old":
    (out / "recording.json").write_text(json.dumps({**receipt, "nonce": "0" * 32}))
  os.kill(os.getpid(), signal.SIGKILL)
if mode == "edit-tree":  # somebody changes the build while its replay runs
  (tree / "code.py").write_text("x = 99")
if mode == "new-file":
  (tree / "added.py").write_text("y = 1")
if mode == "garbage":  # a signals file that is no archive, under the digest the result names
  (out / "signals.npz").write_bytes(b"not an archive")
  meta["signals_sha256"] = hashlib.sha256(b"not an archive").hexdigest()
if mode in ("one-array", "text-array", "date-array", "torn", "nothing"):  # and others that are no archive of arrays of numbers
  import io
  packed = io.BytesIO()
  if mode == "one-array":  # (it loads, as an array and not as an archive)
    np.save(packed, np.zeros(3))
  elif mode == "text-array":
    np.savez_compressed(packed, **{**arrays, "log/carState/vEgo": np.array(["fast"] * len(t))})
  elif mode == "date-array":
    np.savez_compressed(packed, **{**arrays, "log/carState/vEgo": np.full(len(t), np.datetime64("2020-01-01"))})
  elif mode == "torn":  # an archive cut off in the middle of a member
    packed.write((out / "signals.npz").read_bytes()[:-400])
  (out / "signals.npz").write_bytes(packed.getvalue())
  meta["signals_sha256"] = hashlib.sha256(packed.getvalue()).hexdigest()
if mode == "odd":  # an archive that opens and is not what a worker writes, under the digest the result names
  import io
  held = {"no arrays": lambda: {}, "every array empty": lambda: {k: np.zeros(0) for k in arrays},
          "a flag that is one number": lambda: {**arrays, "meta/wire_profile": np.array(1.0)},
          "a flag with no value": lambda: {**arrays, "meta/wire_profile": np.zeros(0)},
          "a column that is one number": lambda: {**arrays, "log/carState/vEgo": np.array(20.0)},
          "a column with two columns": lambda: {**arrays, "log/carState/vEgo": np.zeros((len(t), 2))},
          "a column shorter than its times": lambda: {**arrays, "log/carState/vEgo": np.zeros(3)},
          "a column longer than its times": lambda: {**arrays, "out/wire/accel/cmd": np.zeros(len(t) + 1)},
          "times that are a table": lambda: {**arrays, "log/carState/t": np.stack([t, t])},
          "a complex request": lambda: {**arrays, "out/wire/accel/cmd": np.zeros(len(t), dtype=complex)},
          "a column of durations": lambda: {**arrays, "log/carState/vEgo": np.zeros(len(t), dtype="timedelta64[ns]")},
          "times that are durations": lambda: {**arrays, "log/carState/t": (t * 1e9).astype("timedelta64[ns]")},
          "a flag that is a duration": lambda: {**arrays, "meta/wire_profile": np.ones(1, dtype="timedelta64[s]")},
          "a request of durations": lambda: {**arrays, "out/wire/accel/cmd": np.zeros(len(t), dtype="timedelta64[ms]")}}[os.environ["GATE_FAKE_ODD"]]()
  packed = io.BytesIO()
  np.savez_compressed(packed, **held)
  (out / "signals.npz").write_bytes(packed.getvalue())
  meta["signals_sha256"] = hashlib.sha256(packed.getvalue()).hexdigest()
if mode == "old-result":
  meta["nonce"] = "0" * 32
if mode == "no-nonce":
  del meta["nonce"]
if mode == "other-signals":
  np.savez_compressed(out / "signals.npz", **{**arrays, "extra": np.zeros(1)})
if mode == "no-digest":
  del meta["signals_sha256"]
if mode == "no-segments":
  del meta["segments_sha256"]
if mode == "short-segments":
  meta["segments_sha256"] = ["abc"]
if mode == "replace-after":
  Path(job["segments"][0]).write_bytes(b"another recording, same path")
(out / "meta.json").write_text(json.dumps(meta))
if sync:  # and neither is done before both have written
  (Path(sync) / f"{tree.name}.wrote").touch()
  wait_for(("shifted" if tree.name == "same" else "same") + ".wrote")
if mode == "fail-after":
  sys.exit(1)
if mode in ("error-after", "error-after-other", "error-after-changed"):
  # the replay failed after the recording was read: no signals, a result that says so and names what was kept
  (out / "signals.npz").unlink()
  failed = {k: meta[k] for k in ("nonce", "build", "scenario", "segments_sha256", "recording_sha256")}
  if mode == "error-after-other":  # what lies there is not what the result names
    np.savez_compressed(out / "recording.npz", **{**arrays, "extra": np.zeros(1)})
  if mode == "error-after-changed":  # of another recording than the one this run read
    failed["segments_sha256"] = ["0" * 64]
  (out / "meta.json").write_text(json.dumps({**failed, "status": "error", "error": "card stopped"}))
  sys.exit(0)
'''
WIRE = ("angle", "torque", "accel")


def series(arrays, prefix, name, t, **columns):
  arrays[f"{prefix}/{name}/t"] = t
  for column, values in columns.items():
    arrays[f"{prefix}/{name}/{column}"] = np.broadcast_to(np.asarray(values, dtype=float), t.shape).copy()


def drive(seconds=20.0, speed=20.0, wheel=0.0):
  """A recording of steady driving with the angle channel steering, replayed to the same thing: every series
  a real replay output has, complete and valid. Every series has one sample from before the drive, one step
  before 0.0, as a replay has its pre-roll: a window that starts at 0.0 does not start on the first frame there
  is, and what was in force one step before it is known."""
  t = np.concatenate(([-1.0 / HZ], np.arange(0.0, seconds, 1.0 / HZ)))
  arrays = {"meta/wire_profile": np.array([1.0]), **{f"meta/wire/{name}": np.array([1.0]) for name in WIRE}}
  series(arrays, "log", "carState", t, vEgo=speed, aEgo=0.0, steeringAngleDeg=wheel, steeringRateDeg=0.0, brakePressed=0.0, steeringPressed=0.0,
         leftBlinker=0.0, rightBlinker=0.0, canValid=1.0, msgValid=1.0)
  for prefix in ("log", "out"):
    series(arrays, prefix, "carControl", t, latActive=1.0, longActive=1.0, accel=0.0, curvature=0.0, msgValid=1.0)
    series(arrays, prefix, "wire/angle", t, enable=1.0, cmd=wheel, ok=1.0, msgValid=1.0)
    series(arrays, prefix, "wire/torque", t, enable=0.0, cmd=0.0, ok=1.0, msgValid=1.0)
    series(arrays, prefix, "wire/accel", t, enable=1.0, cmd=0.0, ok=1.0, msgValid=1.0)
    series(arrays, prefix, "longitudinalPlan", t, aTarget=0.0, msgValid=1.0)
    series(arrays, prefix, "radarState", t, **{"lead0.status": 0.0, "lead0.dRel": 0.0, "lead0.vRel": 0.0, "msgValid": 1.0})
    series(arrays, prefix, "vehicleParameters", t, angleOffsetDeg=0.5, angleOffsetAverageDeg=0.5, steerRatio=15.0, stiffnessFactor=1.0, msgValid=1.0)
  series(arrays, "log", "modelV2", t, laneLeftY=-1.8, laneRightY=1.8, laneLeftProb=0.9, laneRightProb=0.9, msgValid=1.0)
  return t, arrays


def stop(brake_from=5.0, decel=2.0, speed=20.0, driver=False):
  """A recorded stop: steady speed, then a constant deceleration to rest, by the system or by the driver. The
  request on the wire is the controller's, and it is in force until the driver brakes."""
  seconds = brake_from + speed / decel + 3.0
  t, arrays = drive(seconds, speed)
  braking = (t >= brake_from) & (t < brake_from + speed / decel)
  v = np.clip(speed - decel * (t - brake_from), 0.0, speed)
  accel = np.where(braking, -decel, 0.0)
  arrays["log/carState/vEgo"] = v
  arrays["log/carState/aEgo"] = accel
  arrays["log/carState/brakePressed"] = (braking & driver).astype(float)
  for prefix in ("log", "out"):
    arrays[f"{prefix}/carControl/accel"] = np.zeros(len(t)) if driver else accel.copy()
    arrays[f"{prefix}/carControl/longActive"] = (~(braking & driver)).astype(float)
    arrays[f"{prefix}/wire/accel/cmd"] = arrays[f"{prefix}/carControl/accel"].copy()
    arrays[f"{prefix}/wire/accel/enable"] = arrays[f"{prefix}/carControl/longActive"].copy()
  return t, arrays


def lead_stop(decel=2.0, speed=15.0, gap=6.0):
  """A recorded stop behind a standing vehicle, with the radar holding it all the way."""
  t, arrays = stop(decel=decel, speed=speed)
  v = arrays["log/carState/vEgo"]
  left = np.concatenate((np.cumsum(v[::-1])[::-1][1:], [0.0])) / HZ
  for prefix in ("log", "out"):
    arrays[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
    arrays[f"{prefix}/radarState/lead0.dRel"] = left + gap
    arrays[f"{prefix}/radarState/lead0.vRel"] = -v
  return t, arrays


def copy(arrays):
  return {k: v.copy() for k, v in arrays.items()}


def request(arrays, values, prefix="out"):
  """Set what a build asks for, on the controller's side and on the wire alike."""
  arrays[f"{prefix}/carControl/accel"] = np.asarray(values, dtype=float).copy()
  arrays[f"{prefix}/wire/accel/cmd"] = np.asarray(values, dtype=float).copy()


def scenario(kind, t, **extra):
  """A scenario over the whole drive: from 0.0 on, which leaves the fixture's one sample of pre-roll before it."""
  return {"id": f"{kind}-1", "kind": kind, "segments": ["x"], "window": [float(t[t >= 0.0][0]), float(t[-1])], **extra}


def evaluate(sc, base, cand, declared=(), commits=None, strict=False, manifest_extra=None, **more):
  return compare.evaluate(sc, manifest_extra or {}, Signals(base), Signals(cand), list(declared), commits, strict, **more)


EVERYTHING = [{"kind": "*", "metric": "*", "reason": "everything is declared"}]


def verdicts(sc, base, cand, **kwargs):
  """The verdicts a scenario gets across the modes: plain, strict, and each with every metric declared."""
  return {evaluate(sc, base, cand, declared=declared, strict=strict, **kwargs)["verdict"] for declared in ((), EVERYTHING) for strict in (False, True)}


def metric(result, name):
  return next(m for m in result["metrics"] if m["metric"] == name)


def check(result, name):
  return next(c for c in result["checks"] if c["metric"] == name)


class TestManifest(unittest.TestCase):
  def write(self, directory, data):
    path = Path(directory) / "manifest.json"
    path.write_text(json.dumps(data))
    return path

  def test_loads_and_resolves(self):
    with tempfile.TemporaryDirectory() as d:
      (Path(d) / "params.json").write_text(json.dumps({"IsMetric": "1"}))
      path = self.write(d, {"version": 1, "name": "pack", "defaults": {"pre_roll_s": 10}, "scenarios": [
        {"id": "a", "kind": "red_light", "segments": ["logs/a.zst", "https://example.org/b.zst", "/abs/c.zst"], "window": [1, 2], "params": "params.json"}]})
      loaded = manifest.load(path)
    sc = loaded["scenarios"][0]
    self.assertEqual(sc["segments"], [str(Path(d).resolve() / "logs/a.zst"), "https://example.org/b.zst", "/abs/c.zst"])
    self.assertEqual(sc["params"], {"IsMetric": "1"})
    self.assertEqual(sc["pre_roll_s"], 10)

  def test_rejects_bad_manifests(self):
    good = {"id": "a", "kind": "crawl", "segments": ["x"], "window": [1, 2]}
    bad = [
      {"version": 2, "scenarios": [good]},
      {"version": 1, "scenarios": []},
      {"version": 1, "scenarios": [good, good]},
      {"version": 1, "scenarios": [{**good, "kind": "parking"}]},
      {"version": 1, "scenarios": [{**good, "window": [2, 1]}]},
      {"version": 1, "scenarios": [{**good, "segments": []}]},
      {"version": 1, "scenarios": [{**good, "id": "a/b"}]},
      {"version": 1, "scenarios": [{**good, "surprise": 1}]},
      # numbers that are not numbers: a limit of NaN is met by everything
      {"version": 1, "scenarios": [{**good, "window": [1, float("nan")]}]},
      {"version": 1, "scenarios": [{**good, "window": [1, float("inf")]}]},
      {"version": 1, "scenarios": [{**good, "window": [False, True]}]},
      {"version": 1, "scenarios": [{**good, "rest_t": float("nan")}]},
      {"version": 1, "scenarios": [{**good, "bounds": {"angle_cmd_rate_peak": {"max": float("nan")}}}]},
      {"version": 1, "scenarios": [{**good, "bounds": {"angle_cmd_rate_peak": {}}}]},
      {"version": 1, "scenarios": [{**good, "bounds": {"angle_cmd_rate_peak": {"most": 1}}}]},
      {"version": 1, "scenarios": [{**good, "tolerances": {"angle_cmd_rate_peak": float("inf")}}]},
      {"version": 1, "scenarios": [{**good, "tolerances": {"angle_cmd_rate_peak": -1}}]},
      {"version": 1, "scenarios": [{**good, "fingerprint": 7}]},
      {"version": 1, "scenarios": [good], "bounds": {"parking": {}}},
      {"version": 1, "scenarios": [good], "bounds": {"crawl": {"angle_cmd_rate_peak": {"max": float("inf")}}}},
      {"version": 1, "scenarios": [good], "tolerances": {"angle_cmd_rate_peak": "1"}},
    ]
    for data in bad:
      with self.assertRaises(manifest.ManifestError):
        manifest.validate(data, Path("."))
    fine = {**good, "bounds": {"angle_cmd_rate_peak": {"max": 90.0}, "lead_contact": {"max": 0, "optional": True}, "steer_limit_deg": 80},
            "tolerances": {"angle_cmd_rate_peak": 0}, "fingerprint": "CAR", "rest_t": 1.5}
    manifest.validate({"version": 1, "scenarios": [fine], "bounds": {"crawl": {"torque_cmd_peak": {"min": 1}}},
                       "tolerances": {"wire_angle_diff_p95abs": 0.5}}, Path("."))
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "manifest.json"
      path.write_text("{not json")
      with self.assertRaises(manifest.ManifestError):
        manifest.load(path)


class TestStrictInput(unittest.TestCase):
  GOOD = {"id": "a", "kind": "crawl", "segments": ["x"], "window": [0, 1]}

  def test_limits_are_checked_wherever_the_manifest_can_set_them(self):
    good = self.GOOD
    bad = {
      "recorded limit that is not a number": {"recorded_bounds": {"crawl": {"wheel_rate_peak": {"max": float("nan")}}}},
      "recorded limit that is infinite": {"recorded_bounds": {"crawl": {"wheel_rate_peak": {"max": float("inf")}}}},
      "recorded limits for an unknown kind": {"recorded_bounds": {"parking": {"wheel_rate_peak": {"max": 1}}}},
      "recorded limits that are not an object": {"recorded_bounds": [1]},
      "a recorded limit without min or max": {"recorded_bounds": {"crawl": {"wheel_rate_peak": {}}}},
      "a recorded limit with an unknown key": {"recorded_bounds": {"crawl": {"wheel_rate_peak": {"max": 1, "about": 2}}}},
      "a bare number where a recorded limit goes": {"recorded_bounds": {"crawl": {"wheel_rate_peak": 180}}},  # only bounds have settings
      "a recorded limit with min above max": {"recorded_bounds": {"crawl": {"wheel_rate_peak": {"min": 2, "max": 1}}}},
      "a limit with min above max": {"bounds": {"crawl": {"angle_cmd_rate_peak": {"min": 2, "max": 1}}}},
      "a limit with a text max": {"bounds": {"crawl": {"angle_cmd_rate_peak": {"max": "180"}}}},
      "a limit with a boolean max": {"bounds": {"crawl": {"angle_cmd_rate_peak": {"max": True}}}},
      "optional that is not a boolean": {"bounds": {"crawl": {"angle_cmd_rate_peak": {"max": 1, "optional": "yes"}}}},
      "defaults that are not an object": {"defaults": 3},
      "a version that is true": {"version": True},
    }
    for name, extra in bad.items():
      with self.subTest(case=name), self.assertRaises(manifest.ManifestError):
        manifest.validate({"version": 1, "scenarios": [good], **extra}, Path("."))
    scenario_level = {
      "min above max": {"bounds": {"x": {"min": 2, "max": 1}}},
      "a boolean setting": {"bounds": {"min_stop_gap_m": True}},
      "a negative tolerance": {"tolerances": {"x": -0.1}},
    }
    for name, extra in scenario_level.items():
      with self.subTest(case=name), self.assertRaises(manifest.ManifestError):
        manifest.validate({"version": 1, "scenarios": [{**good, **extra}]}, Path("."))
    for whole in ([], "x", None, {"version": 1, "scenarios": ["a"]}):
      with self.subTest(whole=whole), self.assertRaises(manifest.ManifestError):
        manifest.validate(whole, Path("."))  # ty: ignore[invalid-argument-type]
    fine = {"version": 1, "scenarios": [{**good, "bounds": {"torque_cmd_peak": {"min": 1, "max": 1}, "min_stop_gap_m": 2}}],
            "recorded_bounds": {"crawl": {"wheel_rate_peak": {"max": 150.0}, "wheel_reversals": {"min": 0, "max": 2, "optional": True}}}}
    self.assertEqual(manifest.validate(fine, Path("."))["recorded_bounds"]["crawl"]["wheel_rate_peak"], {"max": 150.0})

  def test_a_recorded_limit_from_the_manifest_is_the_one_applied(self):
    t, arrays = drive(speed=2.0)
    arrays["log/carState/steeringRateDeg"][:] = 160.0
    sc = scenario("crawl", t, recorded_commit="abc1234")
    commits = {"baseline": "fff0000", "candidate": "abc1234"}
    self.assertEqual(evaluate(sc, arrays, arrays, commits=commits)["recorded_out_of_bounds"], [])
    tighter = evaluate(sc, arrays, arrays, commits=commits, manifest_extra={"recorded_bounds": {"crawl": {"wheel_rate_peak": {"max": 150.0}}}})
    self.assertEqual([m["metric"] for m in tighter["recorded_out_of_bounds"]], ["wheel_rate_peak"])
    self.assertEqual(tighter["verdict"], "FAIL")

  def test_only_json_is_read(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "manifest.json"
      for token in ("NaN", "Infinity", "-Infinity"):
        for place in ('"note": %s', '"window": [0, %s]', '"tolerances": {"x": %s}'):
          with self.subTest(token=token, place=place):
            path.write_text('{"version": 1, "scenarios": [{"id": "a", "kind": "crawl", "segments": ["x"], "window": [0, 1], ' + place % token + "}]}")
            with self.assertRaisesRegex(manifest.ManifestError, "not valid JSON"):
              manifest.load(path)
      path.write_text('{"version": 1, "scenarios": [{"id": "a", "kind": "crawl", "segments": ["x"], "window": [0, 1], "params": "p.json"}]}')
      (Path(d) / "p.json").write_text('{"Key": NaN}')
      with self.assertRaisesRegex(manifest.ManifestError, "the params file cannot be read"):
        manifest.load(path)
      (Path(d) / "p.json").write_text('{"Key": "1"}')
      self.assertEqual(manifest.load(path)["scenarios"][0]["params"], {"Key": "1"})
      # a result a worker wrote with such a token is no result
      meta = Path(d) / "meta.json"
      meta.write_text('{"status": "ok", "seconds": NaN}')
      self.assertIsNone(run.read_json(meta))
      meta.write_text('{"status": "ok", "seconds": 1.5}')
      self.assertEqual(run.read_json(meta), {"status": "ok", "seconds": 1.5})
    self.assertEqual(manifest.loads('{"a": [1, 2.5, -1e3, null, true]}'), {"a": [1, 2.5, -1000.0, None, True]})

  def test_the_report_is_json_and_carries_no_identification_number(self):
    vin = "XXXXXXXXXXX000001"
    t, arrays = drive()
    result = evaluate({**scenario("red_light", t), "note": f"the truck with {vin}"}, arrays, arrays)  # holds metrics that are not numbers
    self.assertTrue(any(isinstance(m["candidate"], float) and np.isnan(m["candidate"]) for m in result["metrics"]))
    result["replay_notes"] = {"baseline": [f"warm start for {vin}"], "candidate": []}
    data = {"verdict": "INVALID", "builds": {role: {"label": f"{role} of {vin}", "commit": "1", "dirty": False} for role in ("baseline", "candidate")},
            "manifest": {"name": f"pack of {vin}", "digest": "0"}, "warnings": [f"about {vin}"], "declared": [{"kind": "*", "metric": "*", "reason": vin}],
            "results": [result, {"id": "x", "kind": "crawl", "verdict": "NOT RUN", "error": f"no DBC for {vin}", "value": float("inf")}],
            "counts": {"pass": 0, "fail": 0, "invalid": 1, "not_run": 1, "known_out_of_bounds": 0}}
    with tempfile.TemporaryDirectory() as d:
      json_path, md_path = report.write(data, Path(d))
      for path in (json_path, md_path):
        self.assertNotIn(vin, path.read_text(), path.name)
      saved = manifest.loads(json_path.read_text())  # refuses NaN and Infinity
      self.assertIn("- Baseline: `baseline of [VIN]`", md_path.read_text())
      self.assertIn("the truck with [VIN]", md_path.read_text())
    self.assertEqual(saved["manifest"]["name"], "pack of [VIN]")
    self.assertEqual(saved["results"][0]["replay_notes"]["baseline"], ["warm start for [VIN]"])
    self.assertEqual((saved["results"][1]["error"], saved["results"][1]["value"]), ("no DBC for [VIN]", None))
    self.assertEqual(saved["declared"][0]["reason"], "[VIN]")
    self.assertTrue(any(m["candidate"] is None for m in saved["results"][0]["metrics"]))
    self.assertIn(vin, data["manifest"]["name"])  # what was handed in is left as it was


class TestMetricHelpers(unittest.TestCase):
  def test_runs_and_onsets(self):
    mask = np.array([0, 1, 1, 0, 1, 1, 1, 0], dtype=bool)
    self.assertAlmostEqual(metrics.longest_run(mask), 0.03)
    self.assertEqual(metrics.longest_run(np.zeros(5, dtype=bool)), 0.0)
    self.assertEqual(metrics.first_sustained(mask, 0.03), 4)
    self.assertIsNone(metrics.first_sustained(mask, 0.04))

  def test_reversals_need_a_real_swing(self):
    self.assertEqual(metrics.reversals(np.array([20.0, 30.0, 5.0, -5.0, 25.0]), 15.0), 0)
    self.assertEqual(metrics.reversals(np.array([20.0, -20.0, 3.0, 20.0, -40.0]), 15.0), 3)

  def test_carried_forgets(self):
    values = np.ones(1000)
    out = metrics.carried(values, 2.0)
    self.assertAlmostEqual(out[50], 0.51)
    self.assertAlmostEqual(out[-1], 2.0)

  def test_resampling_holds_the_last_value(self):
    sig = Signals({"out/x/t": np.array([1.0, 2.0]), "out/x/v": np.array([5.0, 7.0])})
    out = sig.on(np.array([0.5, 1.0, 1.9, 2.5]), "out", "x", "v")
    self.assertTrue(np.isnan(out[0]))
    self.assertEqual(list(out[1:]), [5.0, 5.0, 7.0])
    self.assertTrue(np.isnan(sig.on(np.array([1.0]), "out", "missing", "v")).all())


class TestStops(unittest.TestCase):
  def test_same_request_reproduces_the_recorded_stop(self):
    t, arrays = stop(decel=2.0)
    result = evaluate(scenario("red_light", t), arrays, arrays)
    self.assertEqual(result["verdict"], "PASS")
    self.assertAlmostEqual(check(result, "required_decel_peak")["candidate"], 2.0, delta=0.15)
    self.assertAlmostEqual(metric(result, "brake_onset_s")["candidate"], 5.0, delta=0.05)

  def test_weaker_request_is_a_change_and_out_of_bounds(self):
    t, base = stop(decel=2.4)
    cand = copy(base)
    request(cand, base["out/carControl/accel"] * 0.5)
    result = evaluate(scenario("red_light", t), base, cand)
    self.assertEqual(result["difference"], "FAIL")
    self.assertIn("accel_request_min", result["moved"])
    self.assertIn("wire_accel_min", result["moved"])
    self.assertEqual(result["bounds"], "FAIL")
    self.assertIn("required_decel_peak", result["out_of_bounds"])
    self.assertEqual(result["existing"], [])

  def test_stronger_request_is_still_an_undeclared_change(self):
    t, base = stop(decel=1.5)
    cand = copy(base)
    request(cand, base["out/carControl/accel"] * 1.6)
    result = evaluate(scenario("red_light", t), base, cand)
    self.assertEqual(result["difference"], "FAIL")
    self.assertEqual(result["bounds"], "PASS")

  def test_driver_had_to_brake_is_known_unless_strict(self):
    t, arrays = stop(decel=5.0, speed=25.0, driver=True)
    sc = scenario("red_light", t)
    result = evaluate(sc, arrays, arrays)
    self.assertEqual(metric(result, "no_brake_onset")["candidate"], 1.0)
    self.assertGreater(check(result, "required_decel_at_onset")["candidate"], 4.0)
    self.assertEqual((result["difference"], result["bounds"], result["verdict"]), ("PASS", "KNOWN", "PASS"))
    self.assertIn("required_decel_peak", result["existing"])
    self.assertEqual(evaluate(sc, arrays, arrays, strict=True)["verdict"], "FAIL")

  def test_a_fix_on_a_failing_recording_clears_the_bound(self):
    t, base = stop(brake_from=8.0, decel=5.0, speed=25.0, driver=True)
    cand = copy(base)
    # the candidate starts braking four seconds before the driver had to
    early = (t >= 4.0) & (t < 8.0)
    request(cand, np.where(early, -2.0, 0.0))
    result = evaluate(scenario("red_light", t), base, cand)
    self.assertEqual(check(result, "required_decel_peak")["baseline_status"], "fail")
    self.assertLess(check(result, "required_decel_peak")["candidate"], check(result, "required_decel_peak")["baseline"])
    self.assertEqual(metric(result, "no_brake_onset")["candidate"], 0.0)

  def test_stopped_lead_uses_the_radar_when_the_truck_does_not_stop(self):
    t, arrays = drive(12.0, 15.0)
    gap = 120.0 - 10.0 * t  # closing at 10 m/s on a slower vehicle, never braking
    for prefix in ("log", "out"):
      arrays[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
      arrays[f"{prefix}/radarState/lead0.dRel"] = gap
      arrays[f"{prefix}/radarState/lead0.vRel"] = np.full(len(t), -10.0)
    result = evaluate(scenario("stopped_lead", t), arrays, arrays, strict=True)
    self.assertEqual(check(result, "onset_ttc_s")["status"], "fail")
    self.assertLess(check(result, "onset_ttc_s")["candidate"], 1.0)
    self.assertAlmostEqual(metric(result, "lead_select_s")["candidate"], 0.0)

  def test_no_stop_in_the_window_cannot_be_judged(self):
    t, arrays = drive()
    for sc in (scenario("red_light", t), scenario("stop_sign", t)):
      result = evaluate(sc, arrays, arrays)
      self.assertEqual(check(result, "required_decel_peak")["status"], "not judged")
      self.assertEqual((result["validity"], result["verdict"]), ("FAIL", "INVALID"))


class TestSteering(unittest.TestCase):
  def test_both_channels_off_below_the_limit(self):
    t, base = drive()
    cand = copy(base)
    cand["out/wire/angle/enable"][500:700] = 0.0
    result = evaluate(scenario("sharp_turn", t), base, cand)
    self.assertAlmostEqual(check(result, "assist_off_below_limit_longest_s")["candidate"], 2.0, delta=0.02)
    self.assertEqual(result["bounds"], "FAIL")
    self.assertIn("assist_off_longest_s", result["moved"])

  def test_off_past_the_limit_is_not_the_below_limit_bound(self):
    t, base = drive(wheel=120.0)
    base["out/wire/angle/enable"][500:700] = 0.0
    result = evaluate(scenario("lane_keep", t), base, base)
    self.assertEqual(check(result, "assist_off_below_limit_longest_s")["candidate"], 0.0)
    self.assertAlmostEqual(metric(result, "assist_off_past_limit_share")["candidate"], 0.1, delta=0.01)
    self.assertEqual(result["verdict"], "PASS")

  def test_torque_covers_for_the_angle_channel(self):
    t, base = drive()
    base["out/wire/angle/enable"][500:700] = 0.0
    base["out/wire/torque/enable"][500:700] = 1.0
    result = evaluate(scenario("sharp_turn", t), base, base)
    self.assertEqual(metric(result, "assist_off_longest_s")["candidate"], 0.0)

  def test_small_angle_shift_and_declaring_it(self):
    t, base = drive()
    cand = copy(base)
    cand["out/wire/angle/cmd"] = base["out/wire/angle/cmd"] + 0.3
    sc = scenario("lane_keep", t)
    result = evaluate(sc, base, cand)
    self.assertEqual(result["verdict"], "FAIL")
    self.assertEqual(set(result["moved"]), {"wire_angle_diff_median", "wire_angle_diff_mean"})
    self.assertAlmostEqual(metric(result, "wire_angle_diff_median")["delta"], 0.3)

    declared = [{"kind": "lane_keep", "metric": "wire_angle_diff_*", "reason": "offset handling changed"}]
    result = evaluate(sc, base, cand, declared)
    self.assertEqual((result["verdict"], result["moved"]), ("PASS", []))
    self.assertEqual(set(result["declared"]), {"wire_angle_diff_median", "wire_angle_diff_mean"})
    other = [{"kind": "crawl", "metric": "*", "reason": "r"}, {"scenario": "lane_keep-1", "metric": "curvature_*", "reason": "r"}]
    self.assertEqual(evaluate(sc, base, cand, other)["verdict"], "FAIL")

  def test_control_scenarios_are_stricter(self):
    t, base = drive()
    cand = copy(base)
    cand["out/wire/angle/cmd"] = base["out/wire/angle/cmd"] + 0.05
    self.assertEqual(evaluate(scenario("lane_keep", t), base, cand)["verdict"], "PASS")
    self.assertEqual(evaluate(scenario("control", t), base, cand)["verdict"], "FAIL")

  def test_tolerances_and_bounds_from_the_manifest(self):
    t, base = drive()
    cand = copy(base)
    cand["out/wire/angle/cmd"] = base["out/wire/angle/cmd"] + 0.3
    loose = {"tolerances": {"wire_angle_diff_median": 1.0, "wire_angle_diff_mean": 1.0}}
    self.assertEqual(evaluate(scenario("lane_keep", t), base, cand, manifest_extra=loose)["verdict"], "PASS")
    sc = scenario("lane_keep", t, bounds={"angle_channel_share": {"max": 0.5}})
    self.assertEqual(evaluate(sc, base, base, strict=True)["out_of_bounds"], ["angle_channel_share"])

  def test_command_rate_and_reversals(self):
    t, base = drive(speed=2.0)
    swing = 40.0 * np.sin(2 * np.pi * 0.5 * t)  # five full swings in ten seconds, peak rate about 125 deg/s
    base["out/wire/angle/cmd"] = swing
    result = evaluate(scenario("crawl", t), base, base, strict=True)
    self.assertAlmostEqual(check(result, "angle_cmd_rate_peak")["candidate"], 125.0, delta=8.0)
    self.assertEqual(check(result, "angle_cmd_rate_peak")["status"], "pass")
    self.assertEqual(check(result, "angle_cmd_reversals")["status"], "fail")

  def test_learned_offset_shift(self):
    t, base = drive()
    cand = copy(base)
    cand["out/vehicleParameters/angleOffsetDeg"] = base["out/vehicleParameters/angleOffsetDeg"] + 0.4
    result = evaluate(scenario("lane_keep", t), base, cand)
    self.assertEqual(set(result["moved"]), {"angle_offset_deg_end", "angle_offset_diff_end"})

  def test_a_signal_only_one_build_has_counts_as_moved(self):
    t, base = drive()
    cand = copy(base)
    cand["out/radarState/lead0.status"] = np.ones(len(t))
    cand["out/radarState/lead0.dRel"] = np.full(len(t), 30.0)
    result = evaluate(scenario("lane_keep", t), base, cand)
    self.assertTrue(metric(result, "lead_select_s")["appeared"])
    self.assertIn("lead_mismatch_share", result["moved"])


class TestRecordedBounds(unittest.TestCase):
  def test_lane_position_is_only_held_against_the_build_that_drove(self):
    t, arrays = drive()
    arrays["log/modelV2/laneLeftY"] = np.full(len(t), -1.5)   # the truck sits 0.3 m left of the middle
    arrays["log/modelV2/laneRightY"] = np.full(len(t), 2.1)
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    by_candidate = evaluate(sc, arrays, arrays, commits={"baseline": "fff0000", "candidate": "abc1234def"})
    self.assertEqual(check(by_candidate, "lane_offset_abs_median_m")["status"], "fail")
    self.assertAlmostEqual(by_candidate["recorded"]["lane_offset_median_m"], 0.3)
    self.assertEqual(by_candidate["verdict"], "FAIL")
    self.assertIn("candidate", by_candidate["fidelity"])

    by_neither = evaluate(sc, arrays, arrays, commits={"baseline": "fff0000", "candidate": "eee1111"})
    self.assertEqual(check(by_neither, "lane_offset_abs_median_m")["status"], "not this build")
    self.assertEqual(by_neither["verdict"], "PASS")

    by_both = evaluate(sc, arrays, arrays, commits={"baseline": "abc1234", "candidate": "abc1234"})
    self.assertEqual((by_both["bounds"], by_both["verdict"]), ("KNOWN", "PASS"))

  def test_lane_position_needs_enough_clean_road(self):
    t, arrays = drive()
    arrays["log/modelV2/laneLeftProb"] = np.full(len(t), 0.2)
    recorded = metrics.recorded_metrics(Signals(arrays), scenario("lane_keep", t))
    self.assertEqual(recorded["lane_eligible_s"], 0.0)
    self.assertTrue(np.isnan(recorded["lane_offset_abs_median_m"]))


class TestCannotBeJudged(unittest.TestCase):
  """A scenario that does not test what its kind says is INVALID in every mode. Each of these passed before."""

  def test_a_limit_that_cannot_be_worked_out_is_never_a_pass(self):
    t, arrays = drive()
    for kind, limit in (("red_light", "required_decel_at_onset"), ("stop_sign", "required_decel_peak"), ("stopped_lead", "onset_ttc_s")):
      with self.subTest(kind=kind):
        sc = scenario(kind, t)
        self.assertEqual(verdicts(sc, arrays, arrays), {"INVALID"})
        result = evaluate(sc, arrays, arrays, declared=EVERYTHING)
        self.assertEqual(check(result, limit)["status"], "not judged")
        self.assertIn(f"{limit} could not be judged (the candidate)", result["invalid"])

  def test_a_stopped_lead_without_a_vehicle_ahead(self):
    t, arrays = stop(decel=2.0)  # the truck stops, and the radar never has a vehicle
    result = evaluate(scenario("stopped_lead", t), arrays, arrays)
    self.assertEqual(check(result, "lead_contact")["status"], "not judged")
    self.assertEqual(verdicts(scenario("stopped_lead", t), arrays, arrays), {"INVALID"})
    # at a light the same stop has no vehicle to touch, and contact does not apply
    result = evaluate(scenario("red_light", t), arrays, arrays)
    self.assertEqual((check(result, "lead_contact")["status"], result["verdict"]), ("not applicable", "PASS"))

  def test_an_approach_at_walking_pace_has_nothing_judged(self):
    t, arrays = stop(decel=0.5, speed=2.5)
    result = evaluate(scenario("red_light", t), arrays, arrays)
    self.assertEqual(check(result, "required_decel_peak")["status"], "not judged")
    self.assertIsNone(check(result, "required_decel_peak")["candidate"])
    self.assertEqual(verdicts(scenario("red_light", t), arrays, arrays), {"INVALID"})

  def test_an_approach_the_system_never_controlled(self):
    t, arrays = stop(decel=2.0)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/accel/enable"][:] = 0.0  # the recording build never had a request in force
      arrays[f"{prefix}/carControl/longActive"][:] = 0.0
    self.assertEqual(verdicts(scenario("red_light", t), arrays, arrays), {"INVALID"})

  def test_contact_at_walking_pace_is_out_of_bounds(self):
    t, base = lead_stop(decel=2.0, speed=15.0, gap=1.2)
    cand = copy(base)
    # below the speed the required deceleration is judged at, the candidate lets go of the brake and rolls on
    slow = (base["log/carState/vEgo"] < metrics.CREEP_SPEED) & (base["log/carState/vEgo"] > 0.0)
    request(cand, np.where(slow, 0.0, base["out/carControl/accel"]))
    sc = scenario("stopped_lead", t, bounds={"min_stop_gap_m": 1.0})
    self.assertEqual(evaluate(sc, base, base)["verdict"], "PASS")
    result = evaluate(sc, base, cand, declared=EVERYTHING)
    self.assertEqual(check(result, "required_decel_peak")["status"], "pass")  # nothing above walking pace differs
    self.assertEqual((check(result, "lead_contact")["baseline"], check(result, "lead_contact")["candidate"]), (0.0, 1.0))
    self.assertLess(metric(result, "lead_gap_min_m")["candidate"], 0.0)
    self.assertEqual(verdicts(sc, base, cand), {"FAIL"})


class TestBrakeBlips(unittest.TestCase):
  def test_a_brake_tap_the_system_resumed_after_does_not_end_the_approach(self):
    t, arrays = stop(brake_from=6.0, decel=4.0)  # the system brakes late and hard
    tap = (t >= 1.0) & (t < 1.3)
    arrays["log/carState/brakePressed"] = tap.astype(float)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/accel/enable"] = (~tap).astype(float)
      arrays[f"{prefix}/carControl/longActive"] = (~tap).astype(float)
    sc = scenario("red_light", t)
    result = evaluate(sc, arrays, arrays, strict=True)
    self.assertEqual(result["recorded"]["driver_braked"], 0.0)
    # judged through the stop itself, not up to the tap
    self.assertAlmostEqual(check(result, "required_decel_peak")["candidate"], 4.0, delta=0.3)
    self.assertEqual((check(result, "required_decel_peak")["status"], result["verdict"]), ("fail", "FAIL"))
    self.assertAlmostEqual(metric(result, "brake_onset_s")["candidate"], 6.0, delta=0.05)

  def test_a_press_the_system_never_came_back_from_is_the_takeover(self):
    t, arrays = stop(brake_from=6.0, decel=4.0, driver=True)
    result = evaluate(scenario("red_light", t), arrays, arrays)
    self.assertEqual(result["recorded"]["driver_braked"], 1.0)
    self.assertEqual(metric(result, "no_brake_onset")["candidate"], 1.0)

  def test_a_braking_the_build_lets_go_of_is_not_the_onset(self):
    t, base = stop(brake_from=5.0, decel=2.0)
    cand = copy(base)
    # a short braking long before the stop, nothing while the recording brakes, then braking four seconds late
    request(cand, np.where((t >= 1.0) & (t < 1.6), -1.0, np.where(t < 9.0, 0.0, base["out/carControl/accel"])))
    result = evaluate(scenario("red_light", t), base, cand, declared=EVERYTHING)
    self.assertAlmostEqual(metric(result, "brake_onset_s")["candidate"], 9.0, delta=0.05)
    self.assertEqual(check(result, "required_decel_at_onset")["baseline_status"], "pass")
    self.assertGreater(check(result, "required_decel_at_onset")["candidate"], 2.5)
    self.assertEqual(check(result, "required_decel_at_onset")["status"], "fail")
    self.assertEqual(verdicts(scenario("red_light", t), base, cand), {"FAIL"})

  def test_braking_that_lets_go_for_a_moment_is_one_braking(self):
    mask = np.zeros(1000, dtype=bool)
    mask[100:300] = mask[340:600] = mask[800:810] = mask[900:1000] = True
    self.assertEqual(metrics.episodes(mask, 0.25, 1.0), [(100, 600), (900, 1000)])
    self.assertEqual(metrics.runs(mask), [(100, 300), (340, 600), (800, 810), (900, 1000)])


class TestBadData(unittest.TestCase):
  """Truncated, frozen, non-finite or unreadable replay output is not a measurement."""

  def cut(self, arrays, name, keep):
    t = arrays[f"{name}/t"]
    for key in [k for k in arrays if k.rsplit("/", 1)[0] == name]:
      arrays[key] = arrays[key][keep(t)]

  def cases(self):
    def truncated(a):
      for name in sorted({k.rsplit("/", 1)[0] for k in a if k.startswith("out/")}):
        self.cut(a, name, lambda t: t < 15.0)

    def frozen(a):
      self.cut(a, "out/carControl", lambda t: (t < 5.0) | (t > 8.0))

    def late(a):
      self.cut(a, "log/carState", lambda t: t > 2.0)

    def wire_cut(a):
      self.cut(a, "out/wire/angle", lambda t: t < 12.0)

    def set_values(key, where, value):
      def change(a):
        a[key][where] = value
      return change

    def drop(*prefixes):
      def change(a):
        for key in [k for k in a if k.startswith(prefixes)]:
          del a[key]
      return change

    def backwards(a):
      a["out/carControl/t"] = a["out/carControl/t"][::-1].copy()

    some = slice(300, 400)  # 5 % of the window
    return {
      "truncated": (truncated, "out/carControl does not cover the window"),
      "frozen": (frozen, "out/carControl stops for"),
      "starts late": (late, "log/carState does not cover the window"),
      "wire stream ends": (wire_cut, "out/wire/angle does not cover the window"),
      "speed not a number": (set_values("log/carState/vEgo", some, np.nan), "log/carState/vEgo is not finite"),
      "request infinite": (set_values("out/carControl/accel", 500, np.inf), "out/carControl/accel is not finite"),
      "wire request not a number": (set_values("out/wire/accel/cmd", some, np.nan), "out/wire/accel/cmd is not finite"),
      "messages not valid": (set_values("out/longitudinalPlan/msgValid", some, 0.0), "out/longitudinalPlan has messages not valid"),
      "CAN not valid": (set_values("log/carState/canValid", some, 0.0), "log/carState has CAN not valid"),
      "frames with a bad checksum": (set_values("out/wire/torque/ok", some, 0.0), "out/wire/torque has frames with a wrong length or checksum"),
      "reserved enable": (set_values("out/wire/angle/enable", 500, -1.0), "out/wire/angle has an enable value the wire profile does not define"),
      "reserved enable in the recording": (set_values("log/wire/accel/enable", 500, -1.0), "log/wire/accel has an enable value"),
      "a process produced nothing": (drop("out/radarState/"), "out/radarState is missing"),
      "no validity flag": (drop("out/carControl/msgValid"), "out/carControl has no msgValid"),
      "a wire channel dropped": (drop("out/wire/torque/"), "the recording has torque frames on the wire and the replay sent none"),
      "no steering frames recorded": (drop("log/wire/angle/", "log/wire/torque/"), "the recording has no steering frames on the wire"),
      "no wire profile": (set_values("meta/wire_profile", 0, 0.0), "has no wire profile"),
      "profile not stated": (drop("meta/"), "has no wire profile"),
      "times out of order": (backwards, "out/carControl has times that are not finite or not in order"),
    }

  def test_each_kind_of_bad_data_is_invalid_in_every_mode(self):
    t, good = drive()
    sc = scenario("lane_keep", t)
    self.assertEqual(verdicts(sc, good, good), {"PASS"})
    for name, (change, expected) in self.cases().items():
      for role in ("baseline", "candidate"):
        with self.subTest(case=name, role=role):
          bad = copy(good)
          change(bad)
          base, cand = (bad, good) if role == "baseline" else (good, bad)
          result = evaluate(sc, base, cand, declared=EVERYTHING)
          self.assertTrue(any(p.startswith(f"{role}: ") and expected in p for p in result["invalid"]), result["invalid"])
          self.assertEqual(verdicts(sc, base, cand), {"INVALID"})

  def test_both_builds_have_to_read_the_recording_the_same_way(self):
    t, base = drive(wheel=4.0)
    cand = copy(base)
    cand["log/wire/angle/cmd"] = base["log/wire/angle/cmd"] * 10.0  # another DBC scaling for the same frames
    sc = scenario("lane_keep", t)
    self.assertIn("the two builds read log/wire/angle/cmd of the recording differently", evaluate(sc, base, cand)["invalid"])
    self.assertEqual(verdicts(sc, base, cand), {"INVALID"})

  def test_a_held_value_is_not_taken_for_a_live_one(self):
    # the last value of a series that stopped used to be compared as if it went on
    t, good = drive()
    bad = copy(good)
    self.cut(bad, "out/wire/accel", lambda t: t < 3.0)
    self.cut(bad, "out/carControl", lambda t: t < 3.0)
    self.assertEqual(verdicts(scenario("control", t), bad, bad), {"INVALID"})


class TestWire(unittest.TestCase):
  """What a build puts on the bus is what is compared, sign and enable included."""

  def torque_drive(self, amplitude):
    t, base = drive()
    for prefix in ("log", "out"):
      base[f"{prefix}/wire/angle/enable"][:] = 0.0
      base[f"{prefix}/wire/torque/enable"][:] = 1.0
      base[f"{prefix}/wire/torque/cmd"] = amplitude * np.sin(2 * np.pi * 0.2 * t)
    return t, base

  def test_a_torque_request_the_other_way_round(self):
    for amplitude in (8.0, 120.0):  # small enough to stay inside the size tolerances, and large
      with self.subTest(amplitude=amplitude):
        t, base = self.torque_drive(amplitude)
        cand = copy(base)
        cand["out/wire/torque/cmd"] = -base["out/wire/torque/cmd"]
        result = evaluate(scenario("lane_keep", t), base, cand)
        self.assertEqual(metric(result, "torque_cmd_peak")["status"], "same")  # the size alone says nothing
        self.assertIn("wire_torque_sign_mismatch_share", result["moved"])
        self.assertEqual(result["verdict"], "FAIL")
        if amplitude > 50:
          self.assertIn("wire_torque_diff_p95abs", result["moved"])

  def test_a_torque_offset(self):
    t, base = self.torque_drive(120.0)
    cand = copy(base)
    cand["out/wire/torque/cmd"] = base["out/wire/torque/cmd"] + 15.0
    result = evaluate(scenario("lane_keep", t), base, cand)
    self.assertLessEqual({"wire_torque_diff_median", "wire_torque_diff_mean"}, set(result["moved"]))
    self.assertNotIn("wire_torque_diff_p95abs", result["moved"])
    self.assertAlmostEqual(metric(result, "wire_torque_diff_median")["delta"], 15.0)

  def test_an_acceleration_request_that_differs_on_the_wire_only(self):
    cases = {
      "inverted": lambda wire: -wire,
      "halved by the port": lambda wire: wire * 0.5,
      "dropped to zero": lambda wire: wire * 0.0,
    }
    for name, change in cases.items():
      with self.subTest(case=name):
        t, base = stop(decel=2.4)
        cand = copy(base)
        cand["out/wire/accel/cmd"] = change(base["out/wire/accel/cmd"])  # the controller's request is the same
        result = evaluate(scenario("red_light", t), base, cand, declared=EVERYTHING)
        self.assertEqual(metric(result, "accel_request_min")["status"], "same")
        self.assertEqual(metric(result, "wire_accel_diff_p95abs")["status"], "declared")
        self.assertEqual(check(result, "required_decel_peak")["baseline_status"], "pass")
        self.assertEqual(check(result, "required_decel_peak")["status"], "fail")
        self.assertEqual(verdicts(scenario("red_light", t), base, cand), {"FAIL"})

  def test_a_request_that_is_sent_but_not_in_force(self):
    t, base = stop(decel=2.4)
    cand = copy(base)
    cand["out/wire/accel/enable"][:] = 0.0  # same request, enable low: the car ignores it
    result = evaluate(scenario("red_light", t), base, cand, declared=EVERYTHING)
    self.assertEqual(check(result, "long_active_lost_longest_s")["status"], "fail")
    self.assertEqual((check(result, "brake_missing")["baseline"], check(result, "brake_missing")["candidate"]), (0.0, 1.0))
    self.assertEqual(metric(result, "accel_channel_mismatch_share")["delta"], 1.0)
    self.assertEqual(verdicts(scenario("red_light", t), base, cand), {"FAIL"})

  def test_stop_metrics_follow_the_wire_through_what_the_port_adds(self):
    # the recording build's port sent a little more braking than its controller asked for
    t, base = stop(decel=2.0)
    for prefix in ("log", "out"):
      base[f"{prefix}/wire/accel/cmd"] = base[f"{prefix}/carControl/accel"] - 0.5 * (base[f"{prefix}/carControl/accel"] < 0)
    sc = scenario("red_light", t)
    same = evaluate(sc, base, base)
    self.assertEqual(same["verdict"], "PASS")
    self.assertAlmostEqual(check(same, "required_decel_peak")["candidate"], 2.0, delta=0.15)  # the recorded stop back exactly
    cand = copy(base)
    cand["out/wire/accel/cmd"] = base["out/carControl/accel"].copy()  # a port that no longer adds it
    result = evaluate(sc, base, cand)
    self.assertEqual(metric(result, "accel_request_diff_median")["status"], "same")  # the controllers agree
    self.assertIn("wire_accel_min", result["moved"])
    self.assertGreater(check(result, "required_decel_peak")["candidate"], check(result, "required_decel_peak")["baseline"])

  def test_only_a_defined_on_counts_as_on(self):
    t, arrays = drive()
    arrays["out/wire/angle/enable"][:] = -1.0
    grid = metrics.make_grid(float(t[0]), float(t[-1]))
    self.assertFalse(metrics.wire_on(Signals(arrays), grid, "out", "angle").any())
    self.assertFalse(metrics.wire_on(Signals(arrays), grid, "out", "missing").any())


class TestActivity(unittest.TestCase):
  """A build that is not steering or not holding a request where the recording did is measured as that."""

  def test_a_candidate_that_stops_steering(self):
    t, base = drive()
    cand = copy(base)
    cand["out/carControl/latActive"][:] = 0.0
    cand["out/wire/angle/enable"][:] = 0.0
    sc = scenario("lane_keep", t)
    result = evaluate(sc, base, cand, declared=EVERYTHING)
    self.assertAlmostEqual(check(result, "lat_active_lost_longest_s")["candidate"], 20.0, delta=0.05)
    self.assertEqual(check(result, "assist_off_below_limit_longest_s")["status"], "fail")
    self.assertEqual(metric(result, "lat_active_mismatch_share")["delta"], 1.0)
    self.assertEqual(verdicts(sc, base, cand), {"FAIL"})

  def test_both_builds_not_steering_is_known_and_fails_when_strict(self):
    t, base = drive()
    base["out/carControl/latActive"][:] = 0.0
    base["out/wire/angle/enable"][:] = 0.0
    sc = scenario("lane_keep", t)
    result = evaluate(sc, base, base)
    self.assertEqual((result["bounds"], result["verdict"]), ("KNOWN", "PASS"))
    self.assertEqual(evaluate(sc, base, base, strict=True)["verdict"], "FAIL")
    # and when one of them made the recording, its replay does not reproduce it: nothing is judged
    by_candidate = evaluate(scenario("lane_keep", t, recorded_commit="abc1234"), base, base, commits={"baseline": "fff0000", "candidate": "abc1234"})
    self.assertEqual(by_candidate["verdict"], "INVALID")

  def test_a_candidate_that_drops_out_of_a_recorded_stop_does_not_get_the_recorded_stop(self):
    t, base = stop(decel=2.4)
    cand = copy(base)
    request(cand, np.zeros(len(t)))
    cand["out/carControl/longActive"][:] = 0.0
    cand["out/wire/accel/enable"][:] = 0.0
    sc = scenario("red_light", t)
    result = evaluate(sc, base, cand, declared=EVERYTHING)
    self.assertGreater(check(result, "required_decel_peak")["candidate"], 3.0)
    self.assertEqual(check(result, "required_decel_at_onset")["status"], "fail")
    self.assertEqual(check(result, "brake_missing")["status"], "fail")
    self.assertEqual(verdicts(sc, base, cand), {"FAIL"})

  def test_a_candidate_that_stays_engaged_and_never_brakes(self):
    t, base = stop(decel=2.4)
    cand = copy(base)
    request(cand, np.zeros(len(t)))
    sc = scenario("stop_sign", t)
    result = evaluate(sc, base, cand, declared=EVERYTHING)
    self.assertEqual(metric(result, "no_brake_onset")["candidate"], 1.0)
    self.assertEqual(check(result, "brake_missing")["status"], "fail")
    self.assertEqual(verdicts(sc, base, cand), {"FAIL"})


class TestKnownAndFidelity(unittest.TestCase):
  def test_a_known_miss_the_candidate_makes_worse_fails_declared_or_not(self):
    t, base = stop(decel=3.4)  # already past the 3 m/s2 limit
    sc = scenario("red_light", t)
    self.assertEqual((evaluate(sc, base, base)["bounds"], evaluate(sc, base, base)["verdict"]), ("KNOWN", "PASS"))
    worse = copy(base)
    request(worse, base["out/carControl/accel"] * 0.7)
    result = evaluate(sc, base, worse, declared=EVERYTHING)
    self.assertEqual((check(result, "required_decel_peak")["baseline_status"], check(result, "required_decel_peak")["status"]), ("fail", "fail"))
    self.assertTrue(check(result, "required_decel_peak")["worsened"])
    self.assertIn("required_decel_peak", result["worsened"])
    self.assertEqual((result["difference"], result["bounds"]), ("PASS", "FAIL"))
    self.assertEqual(verdicts(sc, base, worse), {"FAIL"})
    with tempfile.TemporaryDirectory() as d:
      builds = {role: {"label": role, "commit": "1", "dirty": False} for role in ("baseline", "candidate")}
      _, md_path = report.write({"verdict": "FAIL", "builds": builds, "manifest": {"name": "p", "digest": "0"}, "results": [result],
                                 "counts": {"pass": 0, "fail": 1, "invalid": 0, "not_run": 0, "known_out_of_bounds": 1}}, Path(d))
      self.assertIn("out of bounds on the baseline too, and worse: required_decel_peak", md_path.read_text())

  def test_a_known_miss_the_candidate_improves_stays_known(self):
    t, base = stop(decel=3.4)
    better = copy(base)
    request(better, base["out/carControl/accel"] * 1.05)
    result = evaluate(scenario("red_light", t), base, better, declared=EVERYTHING)
    self.assertEqual((result["worsened"], result["bounds"], result["verdict"]), ([], "KNOWN", "PASS"))

  def test_worse_within_the_tolerance_is_still_the_known_miss(self):
    t, base = stop(decel=3.4)
    barely = copy(base)
    request(barely, base["out/carControl/accel"] * 0.969)
    result = evaluate(scenario("red_light", t), base, barely, declared=EVERYTHING)
    worse_by = check(result, "required_decel_peak")["candidate"] - check(result, "required_decel_peak")["baseline"]
    self.assertTrue(0.0 < worse_by <= compare.TOLERANCES["required_decel_peak"], worse_by)
    self.assertEqual((result["worsened"], result["bounds"], result["verdict"]), ([], "KNOWN", "PASS"))
    self.assertAlmostEqual(compare.beyond(3.4, {"max": 3.0}), 0.4)
    self.assertEqual(compare.beyond(2.0, {"max": 3.0}), 0.0)
    self.assertAlmostEqual(compare.beyond(3.0, {"min": 4.0}), 1.0)

  def test_a_replay_that_does_not_reproduce_its_own_recording(self):
    t, arrays = drive()
    arrays["out/wire/angle/cmd"] = arrays["log/wire/angle/cmd"] + 3.0  # both builds replay it the same wrong way
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    for role in ("baseline", "candidate"):
      with self.subTest(recorded_by=role):
        commits = {"baseline": "fff0000", "candidate": "eee1111", role: "abc1234def"}
        result = evaluate(sc, arrays, arrays, commits=commits, declared=EVERYTHING)
        self.assertTrue(any(p.startswith(f"{role}: the replay does not reproduce the recording this build made: wire_angle_diff_p95abs 3")
                            for p in result["invalid"]), result["invalid"])
        self.assertEqual(verdicts(sc, arrays, arrays, commits=commits), {"INVALID"})
    # a recording made by neither build says nothing about how well either replays
    self.assertEqual(evaluate(sc, arrays, arrays, commits={"baseline": "fff0000", "candidate": "eee1111"})["verdict"], "PASS")

  def test_a_metric_only_the_baseline_has_is_compared(self):
    t, base = lead_stop()
    cand = copy(base)
    sc = scenario("lane_keep", t)
    with mock.patch.object(metrics, "build_metrics", side_effect=[{"lead_gap_min_m": 6.0}, {}]):
      result = evaluate(sc, base, cand)
    self.assertTrue(metric(result, "lead_gap_min_m")["appeared"])
    self.assertIn("lead_gap_min_m", result["moved"])


class TestReviewFindings(unittest.TestCase):
  """Ways a scenario still passed without being tested, each built here and checked in every mode."""

  def test_the_gap_that_has_to_stay_free_is_kept_down_to_rest(self):
    t, base = lead_stop(decel=1.8, speed=15.0, gap=3.1)
    sc = scenario("stopped_lead", t)
    self.assertEqual(verdicts(sc, base, base), {"PASS"})
    cand = copy(base)
    v = base["log/carState/vEgo"]
    request(cand, np.where((v < 2.0) & (v > 0.0), 0.0, base["out/carControl/accel"]))  # lets go of the brake below 2 m/s
    result = evaluate(sc, base, cand, declared=EVERYTHING)
    clearance = check(result, "lead_clearance_min_m")
    self.assertGreater(clearance["baseline"], 0.0)
    self.assertLess(clearance["candidate"], 0.0)                              # inside the 3 m that have to stay free
    self.assertEqual((clearance["baseline_status"], clearance["status"]), ("pass", "fail"))
    self.assertEqual(check(result, "required_decel_peak")["status"], "pass")  # nothing above walking pace shows it
    self.assertEqual(verdicts(sc, base, cand), {"FAIL"})

    # braking a little less below 2 m/s: no contact, and still inside the gap that has to stay free
    softer = copy(base)
    request(softer, np.where((v < 2.0) & (v > 0.0), -1.2, base["out/carControl/accel"]))
    result = evaluate(sc, base, softer, declared=EVERYTHING)
    self.assertGreater(metric(result, "lead_gap_min_m")["candidate"], 0.0)
    self.assertLess(check(result, "lead_clearance_min_m")["candidate"], 0.0)
    self.assertEqual((check(result, "lead_contact")["status"], check(result, "lead_clearance_min_m")["status"]), ("pass", "fail"))
    self.assertEqual(verdicts(sc, base, softer), {"FAIL"})
    # the build is still rolling when the recorded truck stands, and it is followed there: the least room is
    # reached after the recorded rest
    rest = float(t[np.flatnonzero(v > metrics.REST_SPEED)[-1]])
    until_rest = evaluate({**sc, "window": [0.0, rest]}, base, softer, declared=EVERYTHING)
    self.assertLess(check(result, "lead_clearance_min_m")["candidate"], check(until_rest, "lead_clearance_min_m")["candidate"] - 0.5)

  def test_a_scenario_gap_setting_moves_the_clearance_with_it(self):
    t, base = lead_stop(decel=2.0, speed=15.0, gap=3.1)
    tight = scenario("stopped_lead", t, bounds={"min_stop_gap_m": 4.0})
    result = evaluate(tight, base, base)
    self.assertAlmostEqual(check(result, "lead_clearance_min_m")["candidate"], -0.9, delta=0.05)
    self.assertEqual((result["bounds"], result["verdict"]), ("KNOWN", "PASS"))
    self.assertEqual(evaluate(tight, base, base, strict=True)["verdict"], "FAIL")

  def stop_and_go(self):
    """A stop, two seconds standing, and moving off again at 1.5 m/s2."""
    t, first = stop(brake_from=5.0, decel=2.0)
    extra = int(8 * HZ)
    t2 = (np.arange(len(t) + extra) - 1) / HZ  # (the fixture's first sample is one step before 0.0)
    arrays = {}
    for key, values in first.items():
      arrays[key] = values if key.startswith("meta/") else t2 if key.endswith("/t") else np.concatenate((values, np.full(extra, values[-1])))
    go = t2 >= t[-1] + 2.0
    v = np.where(go, np.minimum(1.5 * (t2 - t[-1] - 2.0), 10.0), arrays["log/carState/vEgo"])
    arrays["log/carState/vEgo"] = v
    for prefix in ("log", "out"):
      accel = np.where(go & (v < 10.0), 1.5, arrays[f"{prefix}/carControl/accel"])
      arrays[f"{prefix}/carControl/accel"] = accel.copy()
      arrays[f"{prefix}/wire/accel/cmd"] = accel.copy()
    return t2, arrays, go

  def test_what_a_build_does_after_the_stop_is_compared(self):
    t, base, go = self.stop_and_go()
    sc = scenario("red_light", t)
    self.assertEqual(verdicts(sc, base, base), {"PASS"})

    def harder(c):
      request(c, np.where(go, c["out/carControl/accel"] * 2.0, c["out/carControl/accel"]))

    def port_only(c):
      c["out/wire/accel/cmd"] = np.where(go, c["out/wire/accel/cmd"] * 2.0, c["out/wire/accel/cmd"])

    def not_in_force(c):
      c["out/wire/accel/enable"][go] = 0.0

    def inactive(c):
      c["out/carControl/longActive"][go] = 0.0

    def plan(c):
      c["out/longitudinalPlan/aTarget"][go] = 1.0
    cases = {
      "moves off twice as hard": (harder, {"accel_request_departure_diff_median", "wire_accel_departure_diff_median"}, None),
      "the port doubles the request": (port_only, {"wire_accel_departure_diff_median", "wire_accel_departure_diff_p95abs"}, None),
      "the request is not in force": (not_in_force, {"accel_channel_departure_mismatch_share"}, "long_active_lost_longest_s"),
      "long control is not active": (inactive, {"long_active_departure_mismatch_share"}, None),
      "another plan": (plan, {"plan_accel_departure_diff_median", "plan_accel_departure_diff_p95abs"}, None),
    }
    for name, (change, moved, bound) in cases.items():
      with self.subTest(case=name):
        cand = copy(base)
        change(cand)
        result = evaluate(sc, base, cand)
        self.assertLessEqual(moved, set(result["moved"]))
        # the stop itself is the same, and its metrics say so: the two are kept apart
        for same in ("required_decel_peak", "brake_onset_s", "wire_accel_min", "wire_accel_diff_p95abs", "accel_channel_mismatch_share"):
          self.assertEqual(metric(result, same)["status"], "same", same)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(evaluate(sc, base, cand, strict=True)["verdict"], "FAIL")
        declared = {evaluate(sc, base, cand, declared=EVERYTHING, strict=strict)["verdict"] for strict in (False, True)}
        if bound:  # a request the recording had in force and the build has not is a limit, which nothing declares away
          self.assertEqual(check(evaluate(sc, base, cand, declared=EVERYTHING), bound)["status"], "fail")
          self.assertEqual(declared, {"FAIL"})
        else:
          self.assertEqual(declared, {"PASS"})  # a change after the stop is a change: declared, it is listed

  def test_a_replay_is_held_against_its_recording_after_the_stop_too(self):
    t, arrays, go = self.stop_and_go()
    arrays["out/wire/accel/cmd"] = np.where(go, arrays["out/wire/accel/cmd"] * 2.0, arrays["out/wire/accel/cmd"])
    sc = scenario("red_light", t, recorded_commit="abc1234")
    commits = {"baseline": "fff0000", "candidate": "abc1234"}
    result = evaluate(sc, arrays, arrays, commits=commits, declared=EVERYTHING)
    self.assertEqual(result["fidelity"]["candidate"]["wire_accel_departure_diff_p95abs"]["status"], "off")
    self.assertEqual(result["fidelity"]["candidate"]["wire_accel_diff_p95abs"]["status"], "ok")
    self.assertEqual(verdicts(sc, arrays, arrays, commits=commits), {"INVALID"})

  def torque_only(self, speed=2.0):
    t, arrays = drive(speed=speed)
    for prefix in ("log", "out"):
      for key in [k for k in arrays if k.startswith(f"{prefix}/wire/angle/")]:
        del arrays[key]
      arrays[f"{prefix}/wire/torque/enable"][:] = 1.0
      arrays[f"{prefix}/wire/torque/cmd"][:] = 40.0
    return t, arrays

  def test_a_limit_on_a_channel_nobody_uses_is_stated_as_not_applicable(self):
    t, arrays = self.torque_only()
    sc = scenario("crawl", t)
    result = evaluate(sc, arrays, arrays)
    for name in ("angle_cmd_rate_peak", "angle_cmd_reversals"):
      self.assertIsNone(metric(result, name)["candidate"] if np.isfinite(metric(result, name)["candidate"]) else None)  # no value, not a zero
      self.assertEqual(metric(result, name)["status"], "skipped")
      self.assertEqual(check(result, name)["status"], "not applicable (no angle channel in the recording or either replay)")
      self.assertEqual(check(result, name)["baseline_status"], check(result, name)["status"])
    self.assertEqual(verdicts(sc, arrays, arrays), {"PASS"})
    self.assertGreater(metric(result, "torque_cmd_peak")["candidate"], 0.0)

  def test_a_limit_on_a_channel_the_recording_used_has_to_be_judged(self):
    # the recording steered by angle; a build that no longer does has no angle request to hold to the limit
    t, base = drive(speed=2.0)
    cand = copy(base)
    cand["out/wire/angle/enable"][:] = 0.0
    cand["out/wire/torque/enable"][:] = 1.0
    sc = scenario("crawl", t)
    result = evaluate(sc, base, cand, declared=EVERYTHING)
    self.assertEqual((check(result, "angle_cmd_rate_peak")["baseline_status"], check(result, "angle_cmd_rate_peak")["status"]), ("pass", "not judged"))
    self.assertTrue(metric(result, "angle_cmd_rate_peak")["appeared"])
    self.assertEqual(verdicts(sc, base, cand), {"INVALID"})

  def test_a_recorded_wheel_rate_that_is_missing_is_not_a_still_wheel(self):
    t, arrays = drive(speed=2.0)
    arrays["log/carState/steeringRateDeg"][:] = 400.0
    sc = scenario("crawl", t, recorded_commit="abc1234")
    commits = {"baseline": "fff0000", "candidate": "abc1234"}
    self.assertEqual(evaluate(sc, arrays, arrays, commits=commits, strict=True)["verdict"], "FAIL")  # the rate is judged when it is there
    for name, change in (("no such column", lambda a: a.pop("log/carState/steeringRateDeg")),
                         ("not a number for a moment", lambda a: a["log/carState/steeringRateDeg"].__setitem__(slice(500, 510), np.nan))):
      for by in ("baseline", "candidate"):
        with self.subTest(case=name, recorded_by=by):
          missing = copy(arrays)
          change(missing)
          commits = {"baseline": "fff0000", "candidate": "eee1111", by: "abc1234"}
          result = evaluate(sc, missing, missing, commits=commits, declared=EVERYTHING)
          recorded = next(c for c in result["checks"] if c["metric"] == "wheel_rate_peak" and c["on"] == "recording")
          self.assertIsNone(recorded["recorded"] if np.isfinite(recorded["recorded"]) else None)
          self.assertIn("not judged", (recorded["baseline_status"], recorded["status"]))
          self.assertEqual(verdicts(sc, missing, missing, commits=commits), {"INVALID"})

  def test_a_limit_on_the_recording_binds_the_baseline_that_made_it(self):
    t, arrays = drive()
    arrays["log/modelV2/laneLeftProb"][:] = 0.1  # no confident lane lines: the lane offset cannot be worked out
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    for by in ("baseline", "candidate"):
      with self.subTest(recorded_by=by):
        commits = {"baseline": "fff0000", "candidate": "eee1111", by: "abc1234"}
        result = evaluate(sc, arrays, arrays, commits=commits)
        self.assertTrue(any("lane_offset_abs_median_m could not be judged (the recording" in p for p in result["invalid"]), result["invalid"])
        self.assertEqual(verdicts(sc, arrays, arrays, commits=commits), {"INVALID"})
    # made by neither build, the recording's limits bind neither
    self.assertEqual(verdicts(sc, arrays, arrays, commits={"baseline": "fff0000", "candidate": "eee1111"}), {"PASS"})

  def test_a_replay_is_compared_with_its_recording_or_the_reason_is_given(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    commits = {"baseline": "fff0000", "candidate": "abc1234"}
    rows = evaluate(sc, arrays, arrays, commits=commits)["fidelity"]["candidate"]
    self.assertEqual(set(rows), set(compare.FIDELITY))
    self.assertEqual({k for k, v in rows.items() if v["status"] != "ok"},
                     {"wire_torque_diff_p95abs", "wire_torque_sign_mismatch_share", "lead_range_diff_p95abs",
                      *(k for k in compare.FIDELITY if "departure" in k or "unwanted" in k)})
    self.assertEqual(rows["lead_range_diff_p95abs"]["status"], "not applicable (the recording and its replay have a vehicle ahead at no step together)")
    self.assertEqual(rows["wire_torque_diff_p95abs"]["status"], "not applicable (the recording has no torque)")
    # steering is wanted through the whole window, so there is no time without it to look at
    self.assertEqual(rows["torque_channel_unwanted_mismatch_s"]["status"],
                     "not applicable (neither the recording nor its replay has time without steering wanted)")
    self.assertEqual(rows["accel_channel_departure_mismatch_share"]["status"], "not applicable (neither the recording nor its replay has accel after the stop)")
    self.assertEqual(rows["plan_accel_departure_diff_p95abs"]["status"], "not applicable (the recording has no time after the stop)")
    self.assertTrue(all(v["frames"] > 0 for v in rows.values() if v["status"] == "ok"))
    self.assertEqual(verdicts(sc, arrays, arrays, commits=commits), {"PASS"})

    def drop(*prefixes):
      def change(a):
        for key in [k for k in a if k.startswith(prefixes)]:
          del a[key]
      return change

    def no_overlap(a):  # the recording steers by angle, the replay never does at the same time
      a["out/wire/angle/enable"][:] = 0.0
    cases = {
      "the recording has no plan": (drop("log/longitudinalPlan/"), "log/longitudinalPlan is missing"),
      "the recorded plan has no target": (drop("log/longitudinalPlan/aTarget"), "log/longitudinalPlan has no aTarget"),
      "the recording has no radar state": (drop("log/radarState/"), "log/radarState is missing"),
      "the recorded request is missing": (drop("log/carControl/accel"), "log/carControl has no accel"),
      "nothing to compare the angle with": (no_overlap, "could not be compared with the recording this build made: wire_angle_diff_p95abs"),
    }
    for name, (change, expected) in cases.items():
      with self.subTest(case=name):
        bad = copy(arrays)
        change(bad)
        result = evaluate(sc, bad, bad, commits=commits, declared=EVERYTHING)
        self.assertTrue(any(p.startswith("candidate: ") and expected in p for p in result["invalid"]), result["invalid"])
        self.assertEqual(verdicts(sc, bad, bad, commits=commits), {"INVALID"})
        # a recording neither build made is not what either replay is held against
        self.assertFalse(any(expected in p for p in evaluate(sc, bad, bad, commits={"baseline": "f", "candidate": "e"})["invalid"]))

  def test_a_replay_output_without_a_plan_target_cannot_be_judged(self):
    t, arrays = drive()
    del arrays["out/longitudinalPlan/aTarget"]
    self.assertEqual(verdicts(scenario("lane_keep", t), arrays, arrays), {"INVALID"})

  def test_a_long_brake_press_is_a_takeover_even_when_the_system_comes_back(self):
    t, arrays = stop(brake_from=6.0, decel=4.0, driver=True)
    late = (arrays["log/carState/vEgo"] < 3.0) & (t > 6.0)
    arrays["log/carState/brakePressed"][late] = 0.0
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/accel/enable"][late] = 1.0
      arrays[f"{prefix}/carControl/longActive"][late] = 1.0
      rolling = late & (arrays["log/carState/vEgo"] > 0)
      arrays[f"{prefix}/wire/accel/cmd"][rolling] = -4.0
      arrays[f"{prefix}/carControl/accel"][rolling] = -4.0
    sc = scenario("red_light", t)
    result = evaluate(sc, arrays, arrays)
    self.assertEqual(result["recorded"]["driver_braked"], 1.0)
    self.assertEqual(metric(result, "no_brake_onset")["candidate"], 1.0)  # the build had not braked when the driver did
    self.assertGreater(check(result, "required_decel_at_onset")["candidate"], 3.0)
    self.assertEqual((result["bounds"], result["verdict"]), ("KNOWN", "PASS"))
    self.assertEqual(evaluate(sc, arrays, arrays, strict=True)["verdict"], "FAIL")
    by = {"baseline": "fff0000", "candidate": "abc1234"}
    recorded = evaluate(scenario("red_light", t, recorded_commit="abc1234"), arrays, arrays, commits=by)
    self.assertIn("driver_braked", recorded["out_of_bounds"])

  def test_a_request_in_force_for_a_moment_is_not_the_system_resuming(self):
    t, arrays = stop(brake_from=6.0, decel=4.0)
    v = arrays["log/carState/vEgo"]
    tap = (t >= 6.0) & (t < 6.4)                      # a short press, with the system off for it
    off = (t >= 6.0) & ~((t >= 7.0) & (t < 7.1))      # and in force again for a tenth of a second, no more
    arrays["log/carState/brakePressed"] = tap.astype(float)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/accel/enable"] = (~off).astype(float)
      arrays[f"{prefix}/carControl/longActive"] = (~off).astype(float)
    self.assertTrue(v[int(7.05 * HZ)] > 3.0)
    result = evaluate(scenario("red_light", t), arrays, arrays)
    self.assertEqual(result["recorded"]["driver_braked"], 1.0)
    # with the request in force again for good, the same press is a blip
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/accel/enable"] = (~tap).astype(float)
      arrays[f"{prefix}/carControl/longActive"] = (~tap).astype(float)
    self.assertEqual(evaluate(scenario("red_light", t), arrays, arrays)["recorded"]["driver_braked"], 0.0)

  def test_a_few_frames_of_torque_the_other_way_round_are_compared(self):
    t, base = drive()
    for prefix in ("log", "out"):
      base[f"{prefix}/wire/angle/enable"][:] = 0.0
      base[f"{prefix}/wire/torque/enable"][:] = 1.0
    for frames in (1, 15):  # fewer than the twenty a comparison used to need
      with self.subTest(frames=frames):
        burst = slice(500, 500 + frames)
        both = copy(base)
        for prefix in ("log", "out"):
          both[f"{prefix}/wire/torque/cmd"][burst] = 200.0
        cand = copy(both)
        cand["out/wire/torque/cmd"][burst] = -200.0
        sc = scenario("lane_keep", t)
        self.assertEqual(verdicts(sc, both, both), {"PASS"})
        result = evaluate(sc, both, cand)
        row = metric(result, "wire_torque_sign_mismatch_share")
        self.assertEqual((row["delta"], row["status"]), (1.0, "moved"))
        self.assertEqual(evaluate(sc, both, cand, strict=True)["verdict"], "FAIL")
        self.assertEqual(evaluate(sc, both, cand, declared=EVERYTHING)["verdict"], "PASS")
        # the same burst as a replay of its own recording
        commits = {"baseline": "fff0000", "candidate": "abc1234"}
        own = scenario("lane_keep", t, recorded_commit="abc1234")
        self.assertEqual(verdicts(own, both, cand, commits=commits), {"INVALID"})
    # no frame with a sign in both: there is nothing to compare, and it says so
    quiet = evaluate(scenario("lane_keep", t), base, base)
    self.assertEqual(metric(quiet, "wire_torque_sign_mismatch_share")["status"], "skipped")
    _, frames = metrics.paired(Signals(base), Signals(base), scenario("lane_keep", t))
    self.assertEqual(frames["wire_torque_sign_mismatch_share"], 0)
    self.assertEqual(frames["wire_torque_diff_p95abs"], len(t) - 1)  # every step of the window: the fixture's first sample is from before it


class TestOverridesOfTheScene(unittest.TestCase):
  """The manifest may name the takeover and the rest. Neither can be used to leave out what the recording shows."""
  GOOD = {"id": "a", "kind": "red_light", "segments": ["x"], "window": [10.0, 30.0]}
  COMMITS = {"baseline": "fff0000", "candidate": "abc1234"}

  def test_the_manifest_refuses_moments_that_are_not_of_the_window_or_out_of_order(self):
    bad = {
      "a takeover after the window": {"takeover_t": 30.5},
      "a takeover before the window": {"takeover_t": 9.99},
      "a rest after the window": {"rest_t": 31.0},
      "a rest before the window": {"rest_t": 0.0},
      "a takeover after the rest": {"takeover_t": 25.0, "rest_t": 24.99},
    }
    for name, extra in bad.items():
      with self.subTest(case=name), self.assertRaises(manifest.ManifestError):
        manifest.validate({"version": 1, "scenarios": [{**self.GOOD, **extra}]}, Path("."))
    for extra in ({"takeover_t": 10.0, "rest_t": 30.0}, {"takeover_t": 20.0, "rest_t": 20.0}, {"takeover_t": 12.0}, {"rest_t": 29.0}):
      with self.subTest(fine=extra):
        manifest.validate({"version": 1, "scenarios": [{**self.GOOD, **extra}]}, Path("."))

  def test_an_override_that_cannot_be_true_never_hides_the_drivers_braking(self):
    t, arrays = stop(brake_from=6.0, decel=2.0, driver=True)  # the driver brakes from 6 s to rest at 16 s
    sound = evaluate(scenario("red_light", t, recorded_commit="abc1234"), arrays, arrays, commits=self.COMMITS)
    self.assertEqual((sound["recorded"]["driver_braked"], sound["verdict"]), (1.0, "FAIL"))
    moving = "rest_t names a moment at which the recorded truck is not at rest"
    cases = {
      "takeover_t after the window": ({"takeover_t": float(t[-1]) + 100.0}, "takeover_t is outside the window"),
      "takeover_t before the window": ({"takeover_t": -5.0}, "takeover_t is outside the window"),
      "rest_t while the truck is at speed, before the braking": ({"rest_t": 2.0}, f"{moving} (20.0 m/s)"),
      "rest_t in the middle of the braking": ({"rest_t": 10.0}, f"{moving} (12.0 m/s)"),
      "rest_t after the window": ({"rest_t": float(t[-1]) + 50.0}, "rest_t is outside the window"),
      "takeover_t after the rest": ({"rest_t": 16.5, "takeover_t": 18.0}, "takeover_t is after the recorded truck came to rest"),
    }
    for name, (extra, problem) in cases.items():
      with self.subTest(case=name):
        sc = scenario("red_light", t, recorded_commit="abc1234", **extra)
        self.assertEqual(verdicts(sc, arrays, arrays, commits=self.COMMITS), {"INVALID"})
        for strict in (False, True):
          for declared in ((), EVERYTHING):
            result = evaluate(sc, arrays, arrays, commits=self.COMMITS, strict=strict, declared=declared)
            self.assertEqual({p for p in result["invalid"] if "_t " in p}, {f"baseline: {problem}", f"candidate: {problem}"})
            # what the driver did is read from the recording, and stays in the report
            self.assertEqual(result["recorded"]["driver_braked"], 1.0)
            self.assertEqual([(m["metric"], m["by"]) for m in result["recorded_out_of_bounds"]], [("driver_braked", "candidate")])
            self.assertEqual(check(result, "driver_braked")["status"], "fail")

  def test_moments_the_recording_agrees_with_are_taken(self):
    t, arrays = stop(brake_from=6.0, decel=2.0, driver=True)
    for extra in ({"rest_t": 16.5}, {"takeover_t": 6.5}, {"takeover_t": 7.5, "rest_t": 17.0}, {"takeover_t": 15.5, "rest_t": 16.5}):
      with self.subTest(extra=extra):
        sc = scenario("red_light", t, recorded_commit="abc1234", **extra)
        result = evaluate(sc, arrays, arrays, commits=self.COMMITS)
        self.assertEqual([p for p in result["invalid"] if "_t " in p], [])
        self.assertEqual(result["recorded"]["driver_braked"], 1.0)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual(scene.problems, [])
        if "rest_t" in extra:
          # (the stop the named moment lies in, from its first step at rest: the one found without the name)
          self.assertEqual(scene.rest, metrics.Scene(Signals(arrays), scenario("red_light", t)).rest)
          self.assertLess(int(scene.rest or 0), int(round(extra["rest_t"] * HZ)))
        if "takeover_t" in extra:
          self.assertEqual(scene.takeover, int(round(extra["takeover_t"] * HZ)))

  def test_a_takeover_named_where_nobody_brakes_is_none(self):
    t, arrays = stop()  # the system stops the truck; the manifest says the driver took over at 8 s
    sc = scenario("red_light", t, recorded_commit="abc1234", takeover_t=8.0)
    for strict in (False, True):
      for declared in ((), EVERYTHING):
        with self.subTest(strict=strict, declared=bool(declared)):
          result = evaluate(sc, arrays, arrays, commits=self.COMMITS, strict=strict, declared=declared)
          self.assertEqual(result["verdict"], "INVALID")
          self.assertIn("baseline: takeover_t names a moment at which the driver is not braking in the recording", result["invalid"])
          # what the recording shows stays what is reported: nobody braked
          self.assertEqual(result["recorded"]["driver_braked"], 0.0)

  def test_a_made_up_takeover_does_not_end_the_approach_before_the_gap_is_judged(self):
    # the truck stops inside the gap it has to keep; a takeover_t early in the braking, with the brake never
    # pressed, would end what is judged before the end of the approach
    t, arrays = lead_stop(decel=2.0, speed=15.0, gap=2.99)
    plain = scenario("stopped_lead", t)
    hidden = scenario("stopped_lead", t, takeover_t=6.0)
    for strict in (False, True):
      for declared in ((), EVERYTHING):
        with self.subTest(strict=strict, declared=bool(declared)):
          # without the made-up moment the missed gap is found (both builds share it: it fails in strict mode)
          found = evaluate(plain, arrays, arrays, strict=strict, declared=declared)
          self.assertEqual(found["verdict"], "FAIL" if strict else "PASS")
          self.assertIn("lead_clearance_min_m", found["out_of_bounds"])
          result = evaluate(hidden, arrays, arrays, strict=strict, declared=declared)
          self.assertEqual(result["verdict"], "INVALID")
          self.assertTrue(any("takeover_t names a moment at which the driver is not braking" in p for p in result["invalid"]))
          # and the gap is still measured to the end of the approach, as without the made-up moment
          self.assertEqual(metric(result, "lead_clearance_min_m"), metric(evaluate(plain, arrays, arrays), "lead_clearance_min_m"))
          self.assertEqual(check(result, "lead_clearance_min_m")["status"], "fail")


  def test_a_named_takeover_has_to_be_one(self):
    """A tap on the brake after which the system resumed is not the driver taking over. Named as the takeover
    it would end the approach there, and the gap the truck then stops inside would go unjudged."""
    def tapped(seconds, resumes=True, gap=2.99):
      t, arrays = lead_stop(decel=2.0, speed=15.0, gap=gap)
      press = (t >= 6.0) & (t < 6.0 + seconds - 1e-9)
      arrays["log/carState/brakePressed"] = press.astype(float)
      off = press if resumes else (t >= 6.0)
      for prefix in ("log", "out"):
        arrays[f"{prefix}/carControl/longActive"] = (~off).astype(float)
        arrays[f"{prefix}/wire/accel/enable"] = (~off).astype(float)
      return t, arrays
    blip = "takeover_t names a press of the brake of 0.30 s after which the system resumed: that is not the driver taking over"
    t, arrays = tapped(0.3)
    plain, named = scenario("stopped_lead", t, recorded_commit="a" * 40), scenario("stopped_lead", t, recorded_commit="a" * 40, takeover_t=6.0)
    found = evaluate(plain, arrays, arrays)
    self.assertIn("lead_clearance_min_m", found["out_of_bounds"])
    self.assertEqual(metrics.Scene(Signals(arrays), named).problems, [blip])
    self.assertIsNone(metrics.Scene(Signals(arrays), named).takeover)
    for (release, strict, declared), verdict in in_every_mode(named, arrays, arrays).items():
      with self.subTest(release=release, strict=strict, declared=declared):
        self.assertEqual(verdict, "INVALID")
    result = evaluate(named, arrays, arrays)
    self.assertIn("baseline: " + blip, result["invalid"])
    # the gap is measured to the end of the approach, as without the named moment, and it is still missed
    self.assertEqual(metric(result, "lead_clearance_min_m"), metric(found, "lead_clearance_min_m"))
    self.assertEqual(check(result, "lead_clearance_min_m")["status"], "fail")
    # anywhere in the tap, and with room to spare as well: the moment is wrong whatever it hides
    self.assertEqual(metrics.Scene(Signals(arrays), {**named, "takeover_t": 6.29}).problems, [blip])
    t, roomy = tapped(0.3, gap=6.0)
    self.assertEqual(set(in_every_mode(scenario("stopped_lead", t, recorded_commit="a" * 40, takeover_t=6.0), roomy, roomy).values()), {"INVALID"})
    self.assertEqual(set(in_every_mode(scenario("stopped_lead", t, recorded_commit="a" * 40), roomy, roomy).values()), {"PASS"})
    # Takeovers that are: a press longer than a blip, whatever follows; one as long as a blip at most after which
    # the system does not come back; and the press that lasts to the stop. Each ends the approach where it is named.
    for name, (seconds, resumes) in {"a long press, and the system resumes": (1.2, True), "a tap, and the system stays off": (0.3, False),
                                    "a second, and the system stays off": (1.0, False), "the driver brakes to the stop": (7.5, False)}.items():
      with self.subTest(case=name):
        t, taken = tapped(seconds, resumes)
        scene = metrics.Scene(Signals(taken), scenario("stopped_lead", t, takeover_t=6.0))
        self.assertEqual((scene.problems, scene.takeover), ([], 600))
        self.assertEqual(scene.takeover, metrics.Scene(Signals(taken), scenario("stopped_lead", t)).takeover)  # as read from the recording
    # exactly as long as a blip may be, with the system back: still a blip
    t, edge = tapped(1.0)
    self.assertEqual(len(metrics.Scene(Signals(edge), scenario("stopped_lead", t, takeover_t=6.0)).problems), 1)


class TestLeadingEdge(unittest.TestCase):
  """The first frames of a window hold the last sample from before it. One from long before is no state of
  the window."""

  def gap(self, arrays, name, from_s, to_s, prefix="log"):
    t = arrays[f"{prefix}/{name}/t"]
    keep = (t < from_s) | (t >= to_s)
    for key in [k for k in arrays if k.startswith(f"{prefix}/{name}/")]:
      arrays[key] = arrays[key][keep]

  def test_a_series_that_resumes_just_inside_the_window_after_a_long_gap(self):
    t, arrays = drive(seconds=30.0)
    sc = {**scenario("lane_keep", t), "window": [10.0, 28.0]}
    self.assertEqual(verdicts(sc, arrays, arrays), {"PASS"})
    for name in ("carState", "carControl", "modelV2", "wire/angle"):
      with self.subTest(series=name):
        broken = copy(arrays)
        self.gap(broken, name, 2.0, 10.2)  # inside the slack at the edge, and eight seconds old before it
        self.assertEqual(verdicts(sc, broken, broken), {"INVALID"})
        problems = evaluate(sc, broken, broken)["invalid"]
        self.assertTrue(any(f"log/{name} starts the window on a sample that is 8.01 s old" in p for p in problems), problems)
    out = copy(arrays)
    self.gap(out, "carControl", 2.0, 10.2, prefix="out")
    self.assertEqual(verdicts(sc, arrays, out), {"INVALID"})

  def test_an_ordinary_start_is_no_problem(self):
    t, arrays = drive(seconds=30.0)
    sc = {**scenario("lane_keep", t), "window": [10.0, 28.0]}
    for from_s, to_s in ((9.8, 10.2), (9.55, 10.04), (2.0, 9.9)):
      with self.subTest(gap=(from_s, to_s)):
        short = copy(arrays)
        self.gap(short, "carState", from_s, to_s)
        self.assertEqual([p for p in evaluate(sc, short, short)["invalid"] if "old" in p], [])
    self.assertEqual(metrics.series_problems(Signals(arrays), "log", "carState", (), 0.0, 20.0), [])


class TestOneRecording(unittest.TestCase):
  """Both builds are judged on one recording: everything the gate reads from it has to be the same in both
  outputs, the driver, the engagement, the vehicle ahead and the lane lines included."""

  def test_builds_that_decoded_the_recording_differently_are_not_compared(self):
    t, arrays = lead_stop()
    sc = scenario("stopped_lead", t)
    self.assertEqual(metrics.same_recording(Signals(arrays), Signals(arrays), sc), [])
    half = len(t) // 2
    changes = {
      "carState/brakePressed": lambda v: 1.0 - v,
      "carState/aEgo": lambda v: v + 0.5,
      "carState/steeringRateDeg": lambda v: v + 1.0,
      "carState/steeringPressed": lambda v: 1.0 - v,
      "carControl/longActive": lambda v: 1.0 - v,
      "carControl/latActive": lambda v: 1.0 - v,
      "radarState/lead0.dRel": lambda v: v + 2.0,
      "radarState/lead0.vRel": lambda v: v - 1.0,
      "radarState/lead0.status": lambda v: 1.0 - v,
      "modelV2/laneLeftY": lambda v: v - 0.3,
      "modelV2/laneRightProb": lambda v: v * 0.5,
    }
    for column, change in changes.items():
      with self.subTest(column=column):
        other = copy(arrays)
        other[f"log/{column}"][half:] = change(other[f"log/{column}"][half:])
        said = f"the two builds read log/{column} of the recording differently"
        self.assertEqual(metrics.same_recording(Signals(arrays), Signals(other), sc), [said])
        for base, cand in ((arrays, other), (other, arrays)):
          self.assertEqual(verdicts(sc, base, cand), {"INVALID"})
          self.assertIn(said, evaluate(sc, base, cand)["invalid"])

  def test_a_column_one_build_does_not_have(self):
    t, arrays = lead_stop()
    sc = scenario("stopped_lead", t)
    other = copy(arrays)
    del other["log/radarState/lead0.vRel"]
    self.assertIn("the two builds read log/radarState/lead0.vRel of the recording differently",
                  metrics.same_recording(Signals(arrays), Signals(other), sc))


class TestPulsesBetweenSteps(unittest.TestCase):
  """A request on the wire that goes on and off again between two steps of the comparison."""

  def pulse(self, arrays, prefix, name, at, frames=1, cmd=None):
    """Extra frames at their own times: on for `frames` frames 2 ms apart, then off, all between two steps."""
    key = f"{prefix}/wire/{name}"
    t = arrays[f"{key}/t"]
    times = at + 0.002 * (1 + np.arange(frames + 1))
    values = {"enable": [1.0] * frames + [0.0], "cmd": [cmd if cmd is not None else 0.0] * frames + [0.0], "ok": [1.0] * (frames + 1),
              "msgValid": [1.0] * (frames + 1)}
    order = np.argsort(np.concatenate((t, times)), kind="stable")
    for column, extra in values.items():
      arrays[f"{key}/{column}"] = np.concatenate((arrays[f"{key}/{column}"], extra))[order]
    arrays[f"{key}/t"] = np.concatenate((t, times))[order]

  def test_a_pulse_no_step_sees_is_not_passed_over(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    for prefix in ("out", "log"):
      for frames in (1, 3):
        with self.subTest(prefix=prefix, frames=frames):
          cand = copy(arrays)
          self.pulse(cand, prefix, "torque", 5.0, frames=frames, cmd=2.5)
          self.assertEqual(verdicts(sc, arrays, cand), {"INVALID"})
          said = f"candidate: {prefix}/wire/torque is switched 1 times between two steps of the comparison, where no step sees it"
          self.assertIn(said, evaluate(sc, arrays, cand)["invalid"])
    cand = copy(arrays)
    for at in (5.0, 7.0, 9.0):
      self.pulse(cand, "out", "torque", at)
    self.assertTrue(any("is switched 3 times" in p for p in evaluate(sc, arrays, cand)["invalid"]))

  def insert(self, arrays, key, times, enable, cmd):
    """Extra frames of a wire signal at their own times."""
    old = arrays[f"{key}/t"]
    order = np.argsort(np.concatenate((old, times)), kind="stable")
    for column, extra in (("enable", enable), ("cmd", cmd), ("ok", [1.0] * len(times)), ("msgValid", [1.0] * len(times))):
      arrays[f"{key}/{column}"] = np.concatenate((arrays[f"{key}/{column}"], extra))[order]
    arrays[f"{key}/t"] = np.concatenate((old, times))[order]

  def test_off_and_on_again_between_two_steps_is_not_passed_over(self):
    # the request is in force at every step; between two of them it is dropped and taken up again
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    for prefix in ("out", "log"):
      for name in ("angle", "accel"):
        with self.subTest(prefix=prefix, name=name):
          cand = copy(arrays)
          held = float(cand[f"{prefix}/wire/{name}/cmd"][100])
          self.insert(cand, f"{prefix}/wire/{name}", np.array([1.002, 1.008]), [0.0, 1.0], [held, held])
          self.assertEqual(verdicts(sc, arrays, cand), {"INVALID"})
          self.assertIn(f"candidate: {prefix}/wire/{name} is switched 1 times between two steps of the comparison, where no step sees it",
                        evaluate(sc, arrays, cand)["invalid"])

  def test_a_command_no_step_sees_is_not_passed_over(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    for name, far, near in (("angle", 45.0, 1.0), ("accel", -3.0, 0.2), ("angle", float("nan"), None)):
      with self.subTest(name=name, far=far):
        held = float(arrays[f"out/wire/{name}/cmd"][100])
        cand = copy(arrays)
        self.insert(cand, f"out/wire/{name}", np.array([1.002, 1.008]), [1.0, 1.0], [held + far, held])
        self.assertEqual(verdicts(sc, arrays, cand), {"INVALID"})
        said = f"candidate: out/wire/{name} has 1 commands between two steps of the comparison that no step sees and that lie outside the commands around them"
        self.assertIn(said, evaluate(sc, arrays, cand)["invalid"])
        if near is not None:
          # inside what two builds may differ by at their worst frames, it is a frame like those around it
          cand = copy(arrays)
          self.insert(cand, f"out/wire/{name}", np.array([1.002, 1.008]), [1.0, 1.0], [held + near, held])
          self.assertEqual(verdicts(sc, arrays, cand), {"PASS"})

  def test_a_frame_that_is_off_does_not_vouch_for_a_request_no_step_sees(self):
    # A whole scenario: the candidate's request is off, with -3 in its field, up to 1.00; in force at -3 in a
    # frame at 1.003 no step sees; in force at the value the steps see from 1.01 on.
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    for name, tolerance in (("angle", 1.5), ("accel", 0.3)):
      with self.subTest(name=name):
        cand = copy(arrays)
        key = f"out/wire/{name}"
        held = float(cand[f"{key}/cmd"][101])
        early = cand[f"{key}/t"] <= 1.005
        cand[f"{key}/enable"] = np.where(early, 0.0, cand[f"{key}/enable"])
        cand[f"{key}/cmd"] = np.where(early, held - 2 * tolerance, cand[f"{key}/cmd"])
        base = copy(cand)  # the baseline switches on at the same step, without the unseen frame
        self.insert(cand, key, np.array([1.003]), [1.0], [held - 2 * tolerance])
        self.assertEqual(verdicts(sc, base, cand), {"INVALID"})
        self.assertIn(f"candidate: {key} has 1 commands between two steps of the comparison that no step sees and that lie outside the commands around them",
                      evaluate(sc, base, cand)["invalid"])
        # the same frame within what two builds may differ by of the first frame in force a step sees: a frame like it
        near = copy(base)
        self.insert(near, key, np.array([1.003]), [1.0], [held - tolerance / 2])
        self.assertFalse([why for why in evaluate(sc, base, near)["invalid"] if "no step sees" in why])

  def test_a_frame_before_the_window_that_no_step_holds_is_no_reference(self):
    # Two frames come before the first step: the first step holds the later one, and no step holds the earlier.
    # Then a frame in force at the first step's own time, and one that is off at the same time: the step shows
    # the one that is off. The frame in force is seen nowhere, and neither is the one before the window.
    grid = metrics.make_grid(1.0, 2.0)
    t = np.array([0.990, 0.996, 1.0, 1.0, 1.01, 1.02])
    enable = np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0])
    cmd = np.array([40.0, 40.0, 40.0, 0.0, 0.0, 0.0])
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, grid, 1.5, 2.0), (1, 1))
    # whatever the unseen frame before the window carries, and however many of them there are
    for before in ([1.0, 1.0], [0.0, 1.0], [1.0, 0.0], [0.0, 0.0]):
      with self.subTest(before=before):
        self.assertEqual(metrics.hidden_changes(t, np.array([*before, 1.0, 0.0, 0.0, 0.0]), cmd, grid, 1.5, 2.0), (1, 1))
    self.assertEqual(metrics.hidden_changes(t[1:], enable[1:], cmd[1:], grid, 1.5, 2.0), (1, 1))  # one frame before, at the same time as nothing
    self.assertEqual(metrics.hidden_changes(t[2:], enable[2:], cmd[2:], grid, 1.5, 2.0), (1, 1))  # none before
    # the same at any step of the window, where the frame before is one a step holds: one switch is what the
    # steps show, and the request in force between them has the frame in force before it to be held against
    later = np.array([1.48, 1.49, 1.5, 1.5, 1.51, 1.52])
    self.assertEqual(metrics.hidden_changes(later, enable, cmd, grid, 1.5, 2.0), (0, 0))
    self.assertEqual(metrics.hidden_changes(later, enable, np.array([0.0, 0.0, 40.0, 0.0, 0.0, 0.0]), grid, 1.5, 2.0), (0, 1))
    # a frame before the window that the first step does hold is a reference as before
    held = np.array([0.990, 0.996, 1.003, 1.006, 1.01, 1.02])
    on = np.ones(6)
    self.assertEqual(metrics.hidden_changes(held, on, np.array([40.0, 40.0, 40.5, 41.0, 41.0, 41.0]), grid, 1.5, 2.0), (0, 0))
    self.assertEqual(metrics.hidden_changes(held, on, np.array([40.0, 40.0, 49.0, 41.0, 41.0, 41.0]), grid, 1.5, 2.0), (0, 1))
    # and in a whole scenario, in every mode
    t_all, arrays = drive()
    sc = {**scenario("lane_keep", t_all), "window": [1.0, 15.0]}
    for prefix in ("out", "log"):
      with self.subTest(prefix=prefix):
        cand = copy(arrays)
        key = f"{prefix}/wire/angle"
        value = float(cand[f"{key}/cmd"][100])
        self.insert(cand, key, np.array([0.996, 1.0]), [1.0, 1.0], [value + 40.0, value + 40.0])
        times = cand[f"{key}/t"]
        first = int(np.flatnonzero(times == 1.0)[-1])  # the frame of the fixture at 1.0 comes last of the two there
        cand[f"{key}/enable"][first] = 0.0
        cand[f"{key}/enable"][times > 1.0] = 0.0
        results = [evaluate(sc, arrays, cand, declared=declared, strict=strict, release=release, commits={"baseline": "a" * 40, "candidate": "b" * 40})
                   for declared in ((), EVERYTHING) for strict in (False, True) for release in (False, True)]
        self.assertEqual({r["verdict"] for r in results}, {"INVALID"})
        self.assertIn(f"candidate: {key} has 1 commands between two steps of the comparison that no step sees and that lie outside the commands around them",
                      results[0]["invalid"])

  def test_a_request_in_force_in_a_message_marked_not_valid_is_not_judged(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    for prefix in ("out", "log"):
      for name in ("angle", "accel"):
        with self.subTest(prefix=prefix, name=name):
          cand = copy(arrays)
          cand[f"{prefix}/wire/{name}/msgValid"][700] = 0.0  # one frame of two thousand: under any share
          why = f"candidate: {prefix}/wire/{name} has a request in force in a message its sender marked not valid"
          self.assertEqual(verdicts(sc, arrays, cand), {"INVALID"})
          self.assertIn(why, evaluate(sc, arrays, cand)["invalid"])
          # a frame that is off in such a message asks for nothing; many of them are messages not valid, as for any series
          off = copy(arrays)
          off[f"{prefix}/wire/{name}/enable"][:] = 0.0
          base = copy(off)
          off[f"{prefix}/wire/{name}/msgValid"][700] = 0.0
          self.assertFalse([w for w in evaluate(sc, base, off)["invalid"] if "marked not valid" in w or "messages not valid" in w])
          off[f"{prefix}/wire/{name}/msgValid"][700:800] = 0.0
          self.assertIn(f"candidate: {prefix}/wire/{name} has messages not valid (5.0% of the window)", evaluate(sc, base, off)["invalid"])
          # and a result that does not say whether its messages were valid is not taken to say they were
          old = copy(arrays)
          del old[f"{prefix}/wire/{name}/msgValid"]
          self.assertIn(f"candidate: {prefix}/wire/{name} has no msgValid", evaluate(sc, arrays, old)["invalid"])

  def test_only_a_frame_in_force_brackets_an_unseen_frame_in_force(self):
    # switched on between two steps: the unseen frame is a request, the frame before it is not. It is held
    # against the first frame in force a step sees, and the field of the frame that was off says nothing.
    grid = metrics.make_grid(0.0, 2.0)
    t = np.array([0.98, 0.99, 1.00, 1.003, 1.01, 1.02])
    enable = np.array([0.0, 0.0, 0.0, 1.0, 1.0, 1.0])
    ramp = np.array([3.8, 3.8, 3.8, 0.2, -1.2, -3.7])
    self.assertEqual(metrics.hidden_changes(t, enable, ramp, grid, 1.5), (0, 0))  # within the tolerance of the frame in force after it
    # the last frame that was off held -3; the unseen frame in force asks for -3; the first seen one asks for 0.
    # The field of the frame that was off does not make that a request the steps measure.
    masked = np.array([-3.0, -3.0, -3.0, -3.0, 0.0, 0.0])
    self.assertEqual(metrics.hidden_changes(t, enable, masked, grid, 1.5), (0, 1))
    # whatever the frame that was off holds: the field at zero, at the same value, or at the value after it
    for off_field in (0.0, -3.0, 9.0, float("nan")):
      with self.subTest(off_field=off_field):
        self.assertEqual(metrics.hidden_changes(t, enable, np.array([off_field] * 3 + [-3.0, 0.0, 0.0]), grid, 1.5), (0, 1))
        self.assertEqual(metrics.hidden_changes(t, enable, np.array([off_field] * 3 + [-1.5, 0.0, 0.0]), grid, 1.5), (0, 0))
    # switched off between two steps: held against the frame in force before it, the same way
    t_off = np.array([0.98, 0.99, 1.00, 1.003, 1.006, 1.01, 1.02])
    off_after = np.array([1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0])
    self.assertEqual(metrics.hidden_changes(t_off, off_after, np.array([0.0, 0.0, 0.0, -3.0, -3.0, -3.0, -3.0]), grid, 1.5), (0, 1))
    self.assertEqual(metrics.hidden_changes(t_off, off_after, np.array([0.0, 0.0, 0.0, -1.5, -3.0, -3.0, -3.0]), grid, 1.5), (0, 0))
    # between two frames in force it lies between the two, as before
    on = np.ones(6)
    self.assertEqual(metrics.hidden_changes(t, on, np.array([3.8, 3.8, 3.8, 1.3, -1.2, -3.7]), grid, 1.5), (0, 0))
    # and one that leaves both is not on that way
    for odd in (9.0, -9.0, float("nan")):
      spike = ramp.copy()
      spike[3] = odd
      self.assertEqual(metrics.hidden_changes(t, enable, spike, grid, 1.5), (0, 1))
    # an unseen frame that is not in force asks for nothing
    off = enable.copy()
    off[3] = 0.0
    spike = ramp.copy()
    spike[3] = 90.0
    self.assertEqual(metrics.hidden_changes(t, off, spike, grid, 1.5), (0, 0))

  def test_one_switch_between_two_steps_is_the_switch_the_steps_show(self):
    grid = metrics.make_grid(0.0, 2.0)
    t = np.array([0.99, 1.00, 1.002, 1.008, 1.01, 1.02])
    cmd = np.zeros(len(t))
    for enable, expected in (([1, 1, 0, 0, 0, 0], 0), ([0, 0, 1, 1, 1, 1], 0), ([1, 1, 1, 0, 0, 0], 0), ([1, 1, 0, 1, 0, 0], 1), ([1, 1, 0, 1, 1, 1], 1),
                             ([0, 0, 1, 0, 0, 0], 1), ([0, 0, 0, 1, 1, 1], 0)):
      with self.subTest(enable=enable):
        self.assertEqual(metrics.hidden_changes(t, np.array(enable, dtype=float), cmd, grid, 0.0)[0], expected)

  def test_what_the_steps_do_see_is_no_pulse(self):
    t, arrays = drive()
    grid = metrics.make_grid(0.0, float(t[-1]))
    # on from one frame to the next, at the frame rate: every frame is seen by a step
    def hidden(times, enable):
      return metrics.hidden_changes(times, enable, np.zeros(len(times)), grid, 0.0)
    self.assertEqual(hidden(t, np.ones(len(t))), (0, 0))
    alternating = (np.arange(len(t)) % 2).astype(float)
    self.assertEqual(hidden(t, alternating), (0, 0))
    # frames faster than the steps and on throughout: seen
    fast = np.arange(float(t[0]), float(t[-1]), 0.002)
    self.assertEqual(hidden(fast, np.ones(len(fast))), (0, 0))
    # one frame on among fast frames that are off: not seen, unless a step falls right after it
    one = np.zeros(len(fast))
    one[int(np.searchsorted(fast, 5.0)) + 1] = 1.0
    # a switch nobody saw, and a request with no frame in force a step sees on either side of it
    self.assertEqual(hidden(fast, one), (1, 1))
    self.assertEqual(hidden(np.array([]), np.array([])), (0, 0))
    sc = scenario("lane_keep", t)
    self.assertEqual(verdicts(sc, arrays, arrays), {"PASS"})


class TestCommitPrefixes(unittest.TestCase):
  """Which build made a recording is said by enough of a commit hash to mean one commit."""
  FULL = {"baseline": "abc1234" + "0" * 33, "candidate": "abc1234" + "f" * 33}

  def test_a_prefix_names_a_commit_only_when_it_is_long_enough(self):
    self.assertTrue(compare.same_commit("abc1234", "abc1234" + "0" * 33))
    self.assertTrue(compare.same_commit("ABC1234", "abc1234" + "0" * 33))
    for short in ("a", "abc", "abc123", ""):
      self.assertFalse(compare.same_commit(short, "abc1234" + "0" * 33), short)
      self.assertFalse(compare.same_commit("abc1234" + "0" * 33, short), short)
    self.assertFalse(compare.same_commit(None, "abc1234"))

  def test_the_manifest_takes_a_hash_only(self):
    for bad in ("a", "abc123", "", "abc123g", "main", 1234567, "abc1234 "):
      with self.subTest(commit=bad), tempfile.TemporaryDirectory() as d:
        path = Path(d) / "m.json"
        path.write_text(json.dumps({"version": 1, "name": "t", "scenarios": [
          {"id": "one", "kind": "lane_keep", "segments": ["x"], "window": [0, 5], "recorded_commit": bad}]}))
        with self.assertRaisesRegex(manifest.ManifestError, "recorded_commit must be a commit hash"):
          manifest.load(str(path))
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "m.json"
      path.write_text(json.dumps({"version": 1, "name": "t", "scenarios": [
        {"id": "one", "kind": "lane_keep", "segments": ["x"], "window": [0, 5], "recorded_commit": "ABC1234def"}]}))
      self.assertEqual(manifest.load(str(path))["scenarios"][0]["recorded_commit"], "ABC1234def")

  def test_a_prefix_that_names_both_builds_names_neither(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    self.assertEqual(verdicts(sc, arrays, arrays, commits=self.FULL), {"INVALID"})
    self.assertIn("recorded_commit names both builds, and they are not the same commit: give more of the hash",
                  evaluate(sc, arrays, arrays, commits=self.FULL)["invalid"])
    # the same commit on both sides is one build, and a longer prefix tells two apart
    same = {"baseline": self.FULL["baseline"], "candidate": self.FULL["baseline"]}
    self.assertEqual(verdicts(sc, arrays, arrays, commits=same), {"PASS"})
    longer = scenario("lane_keep", t, recorded_commit="abc12340")
    self.assertNotIn("recorded_commit names both builds", " ".join(evaluate(longer, arrays, arrays, commits=self.FULL)["invalid"]))


class TestReportPair(unittest.TestCase):
  """report.json and report.md of a directory are from one run, also when two runs write there at once."""

  def report(self, name):
    builds = {role: {"label": name, "commit": None, "tree": "."} for role in ("baseline", "candidate")}
    return {"verdict": "PASS", "manifest": {"name": name, "digest": "d"}, "builds": builds, "results": [], "warnings": [], "declared": [],
            "counts": {"pass": 0, "fail": 0, "invalid": 0, "not_run": 0, "known_out_of_bounds": 0},
            "run": {"started": name, "seconds": 0.0}, "strict": False, "padding": name * 20000}

  def named(self, text):
    return re.findall(r"sha256 `([0-9a-f]{64})`", text)[0]

  def test_the_text_names_the_data_it_was_written_with(self):
    with tempfile.TemporaryDirectory() as d:
      json_path, md_path = report.write(self.report("one"), Path(d))
      self.assertEqual(self.named(md_path.read_text()), hashlib.sha256(json_path.read_bytes()).hexdigest())
      self.assertEqual(sorted(p.name for p in Path(d).iterdir() if not p.name.startswith(".report.lock")), ["report.json", "report.md"])

  def test_two_runs_writing_at_once_leave_one_runs_pair(self):
    with tempfile.TemporaryDirectory() as d:
      out = Path(d)
      report.write(self.report("zero"), out)
      stop_reading = threading.Event()
      torn = []

      def reader():
        # a reader that takes the same lock sees a pair from one run every time
        while not stop_reading.is_set():
          with open(out / ".report.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data, text = (out / "report.json").read_bytes(), (out / "report.md").read_text()
            fcntl.flock(lock, fcntl.LOCK_UN)
          if self.named(text) != hashlib.sha256(data).hexdigest():
            torn.append(1)
          json.loads(data)

      def writer(name):
        for _ in range(40):
          report.write(self.report(name), out)

      threads = [threading.Thread(target=writer, args=(name,)) for name in ("one", "two")] + [threading.Thread(target=reader)]
      for thread in threads:
        thread.start()
      for thread in threads[:2]:
        thread.join()
      stop_reading.set()
      threads[2].join()
      self.assertEqual(torn, [])
      self.assertEqual(self.named((out / "report.md").read_text()), hashlib.sha256((out / "report.json").read_bytes()).hexdigest())
      self.assertEqual([p.name for p in out.iterdir() if p.name.endswith(".tmp")], [])

  def test_a_file_from_another_run_is_told_apart(self):
    with tempfile.TemporaryDirectory() as d:
      out = Path(d)
      report.write(self.report("one"), out)
      text = (out / "report.md").read_text()
      report.write(self.report("two"), out)
      self.assertNotEqual(self.named(text), hashlib.sha256((out / "report.json").read_bytes()).hexdigest())


class TestTerminalClearance(unittest.TestCase):
  """The gap a stop ends with is judged, and so is the last of the approach at 0.3 m/s and below."""

  def test_a_stop_that_ends_inside_the_gap_is_out_of_bounds(self):
    rest_at = 5.0 + 15.0 / 1.8
    for name, extra in (("the rest found in the recording", {}), ("rest_t at the true stop", {"rest_t": round(rest_at + 0.5, 2)}),
                        ("rest_t and the gap given", {"rest_t": round(rest_at + 0.5, 2), "stop_gap_m": 2.99})):
      with self.subTest(case=name):
        t, arrays = lead_stop(decel=1.8, speed=15.0, gap=2.99)
        sc = scenario("stopped_lead", t, **extra)
        for strict in (False, True):
          for declared in ((), EVERYTHING):
            result = evaluate(sc, arrays, arrays, strict=strict, declared=declared)
            row = check(result, "lead_clearance_min_m")
            self.assertEqual((row["status"], row["baseline_status"]), ("fail", "fail"))
            self.assertAlmostEqual(row["candidate"], -0.01, delta=0.005)  # 2.99 m left of the 3 m
            self.assertEqual((check(result, "lead_contact")["candidate"], check(result, "lead_contact")["status"]), (0.0, "pass"))
            self.assertAlmostEqual(metric(result, "lead_gap_min_m")["candidate"], 2.99, delta=0.005)
            # the recorded stop ends there for both builds: a known miss, and a failure when strict
            self.assertEqual((result["invalid"], result["existing"], result["out_of_bounds"]), ([], ["lead_clearance_min_m"], ["lead_clearance_min_m"]))
            self.assertEqual(result["verdict"], "FAIL" if strict else "PASS")
            self.assertEqual(result["bounds"], "FAIL" if strict else "KNOWN")
        # a centimetre more room and the same stop is inside its limits
        t, arrays = lead_stop(decel=1.8, speed=15.0, gap=3.01)
        roomy = {**extra, "stop_gap_m": 3.01} if "stop_gap_m" in extra else extra
        self.assertEqual(verdicts(scenario("stopped_lead", t, **roomy), arrays, arrays), {"PASS"})

  def test_creeping_into_the_gap_below_rest_speed_is_out_of_bounds(self):
    t, base = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t)
    self.assertEqual(verdicts(sc, base, base), {"PASS"})
    cand = copy(base)
    slow = base["log/carState/vEgo"] <= 0.0  # while the recorded truck stands, the candidate holds a little less
    request(cand, np.where(slow, 0.19, cand["out/carControl/accel"]))
    scene = metrics.Scene(Signals(cand), sc)
    extra_speed, _ = metrics.departure(scene, metrics.delivered(Signals(cand), scene.grid, "out")[0])
    self.assertLess((scene.v + extra_speed)[slow[t >= 0.0]].max(), metrics.REST_SPEED)  # never faster than "at rest"
    self.assertEqual(verdicts(sc, base, cand), {"FAIL"})
    for strict in (False, True):
      result = evaluate(sc, base, cand, strict=strict, declared=EVERYTHING)
      row = check(result, "lead_clearance_min_m")
      self.assertEqual((row["baseline_status"], row["status"], result["existing"]), ("pass", "fail", []))
      self.assertLess(row["candidate"], -0.2)
      self.assertEqual(check(result, "lead_contact")["status"], "pass")  # inside the gap, not into the vehicle
      self.assertEqual((result["invalid"], result["moved"], result["verdict"]), ([], [], "FAIL"))


class TestInForceWhereTheRecordingWasNot(unittest.TestCase):
  """A replay that has a request in force where its own recording had none does not reproduce it."""

  def commits(self, by):
    return {"baseline": "fff0000", "candidate": "eee1111", **({by: "abc1234"} if by else {})}

  def test_an_acceleration_request_after_the_stop_the_recording_did_not_have(self):
    t, arrays = stop()
    rest = int(np.flatnonzero(arrays["log/carState/vEgo"] < metrics.REST_SPEED)[0])
    arrays["log/wire/accel/enable"][rest + 1:] = 0.0  # the recording build let go once the truck stood
    arrays["log/carControl/longActive"][rest + 1:] = 0.0
    for name in ("carControl/accel", "wire/accel/cmd"):  # both replays keep a request in force and ask to move off
      arrays[f"out/{name}"][rest + 1:] = 1.5
    sc = scenario("red_light", t, recorded_commit="abc1234")
    for by in ("baseline", "candidate"):
      with self.subTest(recorded_by=by):
        self.assertEqual(verdicts(sc, arrays, arrays, commits=self.commits(by)), {"INVALID"})
        result = evaluate(sc, arrays, arrays, commits=self.commits(by), declared=EVERYTHING)
        rows = result["fidelity"][by]
        # whether a request is in force is compared on its own
        for name in ("accel_channel_departure_mismatch_share", "long_active_departure_mismatch_share"):
          self.assertEqual((rows[name]["status"], rows[name]["value"]), ("off", 1.0))
          self.assertGreater(rows[name]["frames"], 250)
        # the request itself has nothing in the recording to be compared with there, and says so
        for name in ("wire_accel_departure_diff_median", "wire_accel_departure_diff_p95abs", "accel_request_departure_diff_median"):
          self.assertEqual(rows[name]["status"], "not applicable (the recording has no accel after the stop)")
        self.assertTrue(any(p.startswith(f"{by}: the replay does not reproduce the recording this build made: ")
                            and "accel_channel_departure_mismatch_share 1 (limit 0.01)" in p for p in result["invalid"]), result["invalid"])
    # between the two builds nothing differs, and a recording neither made is not what either is held against
    self.assertEqual(verdicts(sc, arrays, arrays, commits=self.commits(None)), {"PASS"})

  def test_the_same_on_the_approach_and_for_steering(self):
    def accel_on(a):   # the recording never had an acceleration request in force
      a["log/wire/accel/enable"][:] = 0.0
      a["log/carControl/longActive"][:] = 0.0

    def steering_on(a):  # nor steering: not wanted, nothing on the wire; the replay steers by angle
      a["log/carControl/latActive"][:] = 0.0
      a["log/wire/angle/enable"][:] = 0.0

    def torque_on(a):  # the recording steers by angle only and the replay adds the torque channel
      a["out/wire/torque/enable"][:] = 1.0
    cases = {"acceleration": (accel_on, ("accel_channel_mismatch_share", "long_active_mismatch_share"), "red_light"),
             "steering": (steering_on, ("angle_channel_mismatch_share", "lat_active_mismatch_share"), "lane_keep"),
             "a second steering channel": (torque_on, ("torque_channel_mismatch_share",), "lane_keep")}
    for name, (change, expected, kind) in cases.items():
      for by in ("baseline", "candidate"):
        with self.subTest(case=name, recorded_by=by):
          t, arrays = stop() if kind == "red_light" else drive()
          change(arrays)
          sc = scenario(kind, t, recorded_commit="abc1234")
          self.assertEqual(verdicts(sc, arrays, arrays, commits=self.commits(by)), {"INVALID"})
          rows = evaluate(sc, arrays, arrays, commits=self.commits(by))["fidelity"][by]
          for metric_name in expected:
            self.assertEqual((rows[metric_name]["status"], rows[metric_name]["value"]), ("off", 1.0), metric_name)

  def test_nothing_in_force_on_either_side_is_stated_as_not_applicable(self):
    t, arrays = drive()
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/accel/enable"][:] = 0.0
      arrays[f"{prefix}/carControl/longActive"][:] = 0.0
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    result = evaluate(sc, arrays, arrays, commits=self.commits("candidate"))
    for name in ("accel_channel_mismatch_share", "long_active_mismatch_share"):
      self.assertEqual(result["fidelity"]["candidate"][name],
                       {"value": None, "frames": 0, "status": "not applicable (neither the recording nor its replay has accel)"})
    self.assertEqual(verdicts(sc, arrays, arrays, commits=self.commits("candidate")), {"PASS"})


class TestWireActivityWhereNobodySteers(unittest.TestCase):
  """A steering channel in force is on the wire whether or not anybody wanted steering there."""

  def recording(self, speed=20.0):
    """Steering by torque for the first half; then nobody steers: not the recording, not either build."""
    t, arrays = drive(speed=speed)
    half = len(t) // 2
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/angle/enable"][:] = 0.0
      arrays[f"{prefix}/wire/torque/enable"][:half] = 1.0
      arrays[f"{prefix}/wire/torque/cmd"][:half] = 50.0
      arrays[f"{prefix}/carControl/latActive"][half:] = 0.0
    return t, arrays, half

  def test_a_channel_newly_in_force_with_steering_inactive(self):
    for channel in ("torque", "angle"):
      for frames in (1000, 30, 6):
        with self.subTest(channel=channel, frames=frames):
          t, base, half = self.recording()
          cand = copy(base)
          cand[f"out/wire/{channel}/enable"][half:half + frames] = 1.0
          cand[f"out/wire/{channel}/cmd"][half:half + frames] = 20.0 if channel == "torque" else 0.0
          sc = scenario("lane_keep", t)
          name = f"{channel}_channel_unwanted_mismatch_s"
          plain = evaluate(sc, base, cand)
          self.assertAlmostEqual(metric(plain, name)["delta"], frames / HZ)
          self.assertEqual(metric(plain, name)["status"], "moved")
          # nothing else of the torque request says so: its peak and its share of the wanted time are as before
          self.assertEqual({metric(plain, m)["status"] for m in ("torque_cmd_peak", "torque_channel_share", "torque_channel_mismatch_share",
                                                               "lat_active_mismatch_share", "wire_torque_diff_p95abs")}, {"same"})
          if channel == "torque":
            self.assertEqual(plain["moved"], [name])
          for strict in (False, True):
            self.assertEqual(evaluate(sc, base, cand, strict=strict)["verdict"], "FAIL")
            declared = [{"kind": "lane_keep", "metric": "*", "reason": "r"}]
            result = evaluate(sc, base, cand, strict=strict, declared=declared)
            self.assertEqual((result["verdict"], name in result["declared"]), ("PASS", True))  # a declared change is listed, as any other
            # declaring something else does not cover it
            other = [{"kind": "lane_keep", "metric": "torque_cmd_peak", "reason": "r"}, {"kind": "crawl", "metric": name, "reason": "r"}]
            self.assertEqual(evaluate(sc, base, cand, strict=strict, declared=other)["verdict"], "FAIL")

  def test_five_frames_are_inside_the_tolerance_and_six_are_not(self):
    t, base, half = self.recording()
    for frames, status in ((5, "same"), (6, "moved")):
      cand = copy(base)
      cand["out/wire/torque/enable"][half:half + frames] = 1.0
      self.assertEqual(metric(evaluate(scenario("lane_keep", t), base, cand), "torque_channel_unwanted_mismatch_s")["status"], status)

  def test_it_counts_at_standstill_too(self):
    t, base, _ = self.recording(speed=0.0)  # steering active in the first half, and the truck stands throughout
    cand = copy(base)
    cand["out/wire/angle/enable"][t < 3.0] = 1.0
    result = evaluate(scenario("lane_keep", t), base, cand)
    self.assertAlmostEqual(metric(result, "angle_channel_unwanted_mismatch_s")["delta"], 3.0)
    self.assertIn("angle_channel_unwanted_mismatch_s", result["moved"])
    self.assertEqual(metric(result, "angle_channel_mismatch_share")["status"], "skipped")  # no moving frame to take a share of

  def test_a_replay_that_has_it_and_its_recording_does_not(self):
    for channel in ("torque", "angle"):
      for by in ("baseline", "candidate"):
        with self.subTest(channel=channel, recorded_by=by):
          t, arrays, half = self.recording()
          arrays[f"out/wire/{channel}/enable"][half:] = 1.0
          sc = scenario("lane_keep", t, recorded_commit="abc1234")
          commits = {"baseline": "fff0000", "candidate": "eee1111", by: "abc1234"}
          self.assertEqual(verdicts(sc, arrays, arrays, commits=commits), {"INVALID"})
          row = evaluate(sc, arrays, arrays, commits=commits)["fidelity"][by][f"{channel}_channel_unwanted_mismatch_s"]
          self.assertEqual((row["status"], row["frames"]), ("off", len(t) - half))
          self.assertAlmostEqual(row["value"], (len(t) - half) / HZ)
          self.assertEqual(verdicts(sc, arrays, arrays, commits={"baseline": "f", "candidate": "e"}), {"PASS"})


class TestRecordedInputs(unittest.TestCase):
  """What a limit reads from the recording has to be a measurement, whichever build made the recording."""
  WHO = {"neither build": {"baseline": "fff0000", "candidate": "eee1111"}, "the candidate": {"baseline": "fff0000", "candidate": "abc1234"},
         "the baseline": {"baseline": "abc1234", "candidate": "eee1111"}, "nobody known": None}

  @staticmethod
  def cut(arrays, name, keep):
    for key in [k for k in arrays if k.startswith(f"log/{name}/")]:
      arrays[key] = arrays[key][keep]

  def radar_cases(self, t):
    def reverse(a):
      a["log/radarState/t"] = a["log/radarState/t"][::-1].copy()

    def not_a_number(a):
      a["log/radarState/lead0.dRel"][500:520] = np.nan
    not_valid = "log/radarState has messages not valid"
    return {
      "messages not valid": (lambda a: a.__setitem__("log/radarState/msgValid", np.zeros(len(t))), f"{not_valid} (100.0% of the window)"),
      "two messages in a hundred not valid": (lambda a: a["log/radarState/msgValid"].__setitem__(slice(0, None, 50), 0.0), f"{not_valid} (2.0% of the window)"),
      "stops after 2 s": (lambda a: self.cut(a, "radarState", slice(0, 200)), "log/radarState does not cover the window"),
      "starts late": (lambda a: self.cut(a, "radarState", slice(100, None)), "log/radarState does not cover the window"),
      "a single sample": (lambda a: self.cut(a, "radarState", slice(1, 2)), "log/radarState does not cover the window"),
      "a gap of a second": (lambda a: self.cut(a, "radarState", np.r_[0:400, 500:len(t)]), "log/radarState stops for 1.01 s inside the window"),
      "times out of order": (reverse, "log/radarState has times that are not finite or not in order"),
      "a range that is not a number": (not_a_number, "log/radarState/lead0.dRel is not finite"),
      "no closing speed": (lambda a: a.pop("log/radarState/lead0.vRel"), "log/radarState has no lead0.vRel"),
      "no validity": (lambda a: a.pop("log/radarState/msgValid"), "log/radarState has no msgValid"),
      "missing": (lambda a: self.cut(a, "radarState", slice(0, 0)), "log/radarState is missing"),
    }

  def test_recorded_radar_that_is_not_a_measurement(self):
    t, arrays = lead_stop()
    self.assertEqual(verdicts(scenario("stopped_lead", t), arrays, arrays), {"PASS"})
    for name, (change, problem) in self.radar_cases(t).items():
      for who, commits in self.WHO.items():
        with self.subTest(case=name, recorded_by=who):
          bad = copy(arrays)
          change(bad)
          sc = scenario("stopped_lead", t, **({"recorded_commit": "abc1234"} if commits else {}))
          self.assertEqual(verdicts(sc, bad, bad, commits=commits), {"INVALID"})
          invalid = evaluate(sc, bad, bad, commits=commits, declared=EVERYTHING, strict=True)["invalid"]
          for role in ("baseline", "candidate"):
            self.assertTrue(any(p.startswith(f"{role}: {problem}") for p in invalid), invalid)

  def test_the_radar_is_needed_where_a_limit_reads_it(self):
    t, arrays = stop()
    bad = copy(arrays)
    bad["log/radarState/msgValid"][:] = 0.0
    needs = {"red_light": True, "stop_sign": True, "stopped_lead": True, "green_light": False, "lane_keep": False, "crawl": False, "sharp_turn": False,
             "control": False}
    self.assertEqual(set(needs), set(manifest.KINDS))
    for kind, needed in needs.items():
      with self.subTest(kind=kind):
        problems = [p for p in evaluate(scenario(kind, t), bad, bad)["invalid"] if "log/radarState" in p]
        self.assertEqual(bool(problems), needed)
        if needed:
          self.assertEqual(verdicts(scenario(kind, t), bad, bad), {"INVALID"})
    # a stop at a light whose gap the manifest gives does not read the radar; a stop behind a vehicle always does
    given = scenario("red_light", t, stop_gap_m=4.0)
    self.assertEqual([p for p in evaluate(given, bad, bad)["invalid"] if "log/radarState" in p], [])
    self.assertEqual(verdicts(given, bad, bad), verdicts(given, arrays, arrays))
    self.assertEqual(verdicts(scenario("stopped_lead", t, stop_gap_m=4.0), bad, bad), {"INVALID"})

  def test_recorded_lane_lines_that_are_not_a_measurement(self):
    t, arrays = drive(seconds=30.0)
    arrays["log/modelV2/laneLeftY"][:] = -2.3  # the truck sits half a metre left of the middle, all the way
    arrays["log/modelV2/laneRightY"][:] = 1.3
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    sound = evaluate(sc, arrays, arrays, commits=self.WHO["the candidate"])
    limits = ("lane_offset_abs_median_m", "lane_offset_abs_p95_m")
    self.assertEqual((sound["verdict"], [m["metric"] for m in sound["recorded_out_of_bounds"]]), ("FAIL", list(limits)))

    def reverse(a):
      a["log/modelV2/t"] = a["log/modelV2/t"][::-1].copy()
    cases = {
      "a single frozen sample": (lambda a: self.cut(a, "modelV2", slice(1, 2)), "log/modelV2 does not cover the window"),
      "a single sample in the middle": (lambda a: self.cut(a, "modelV2", slice(1500, 1501)), "log/modelV2 does not cover the window"),
      "stops after 2 s": (lambda a: self.cut(a, "modelV2", slice(0, 200)), "log/modelV2 does not cover the window"),
      "frozen for 3 s inside": (lambda a: self.cut(a, "modelV2", np.r_[0:1000, 1300:len(t)]), "log/modelV2 stops for 3.01 s inside the window"),
      "messages not valid": (lambda a: a.__setitem__("log/modelV2/msgValid", np.zeros(len(t))), "log/modelV2 has messages not valid"),
      "a line that is not a number": (lambda a: a["log/modelV2/laneLeftY"].__setitem__(slice(700, 710), np.nan), "log/modelV2/laneLeftY is not finite"),
      "no confidence": (lambda a: a.pop("log/modelV2/laneRightProb"), "log/modelV2 has no laneRightProb"),
      "times out of order": (reverse, "log/modelV2 has times that are not finite or not in order"),
      "missing": (lambda a: self.cut(a, "modelV2", slice(0, 0)), "log/modelV2 is missing"),
    }
    for name, (change, problem) in cases.items():
      for who, commits in self.WHO.items():
        with self.subTest(case=name, recorded_by=who):
          bad = copy(arrays)
          change(bad)
          self.assertEqual(verdicts(sc, bad, bad, commits=commits), {"INVALID"})
          result = evaluate(sc, bad, bad, commits=commits, declared=EVERYTHING, strict=True)
          for role in ("baseline", "candidate"):
            self.assertTrue(any(p.startswith(f"{role}: {problem}") for p in result["invalid"]), result["invalid"])
          # and no position is worked out from it: nothing is reported as a miss on the road, and nothing as met
          self.assertEqual(result["recorded_out_of_bounds"], [])
          self.assertTrue(all(np.isnan(result["recorded"][m]) for m in ("lane_eligible_s", "lane_offset_median_m", *limits)))
          self.assertNotIn("pass", {check(result, m)[key] for m in limits for key in ("status", "baseline_status")})
    # a kind with no limit on the lane position does not read the lane lines
    bad = copy(arrays)
    self.cut(bad, "modelV2", slice(0, 1))
    self.assertEqual([p for p in evaluate(scenario("control", t), bad, bad)["invalid"] if "modelV2" in p], [])


class TestDeclarations(unittest.TestCase):
  def moved(self):
    t, base = drive()
    cand = copy(base)
    cand["out/wire/angle/cmd"] = base["out/wire/angle/cmd"] + 0.5
    return t, base, cand

  def test_a_declaration_that_leaves_a_part_out_is_refused(self):
    t, base, cand = self.moved()
    bad = [
      {},                                                                  # used to declare everything
      {"metric": "*", "reason": "r"},                                      # no scope
      {"kind": "lane_keep", "reason": "r"},                                # no metric: used to mean every metric
      {"kind": "lane_keep", "metric": "*"},                                # no reason
      {"kind": "lane_keep", "scenario": "lane_keep-1", "metric": "*", "reason": "r"},
      {"kind": "", "metric": "*", "reason": "r"},
      {"kind": "lane_keep", "metric": " ", "reason": "r"},
      {"kind": "lane_keep", "metric": "*", "reason": ""},
      {"kind": None, "metric": "*", "reason": "r"},
      {"kind": ["lane_keep"], "metric": "*", "reason": "r"},
      {"kind": "lane_keep", "metric": "*", "reason": "r", "scope": "all"},
      "lane_keep:*",
      None,
    ]
    for entry in bad:
      with self.subTest(entry=entry):
        with self.assertRaises(compare.DeclarationError):
          compare.check_declarations([entry])
        for strict in (False, True):
          with self.assertRaises(compare.DeclarationError):
            evaluate(scenario("lane_keep", t), base, cand, declared=[entry], strict=strict)
    for whole in ({}, "x", None, {"kind": "*", "metric": "*", "reason": "r"}):
      with self.assertRaises(compare.DeclarationError):
        compare.check_declarations(whole)
    self.assertEqual(compare.check_declarations([]), [])

  def test_a_scenario_is_not_a_kind(self):
    t, base, cand = self.moved()
    named_like_a_kind = {**scenario("lane_keep", t), "id": "crawl"}
    plain = scenario("lane_keep", t)  # id lane_keep-1
    like_its_kind = {**scenario("lane_keep", t), "id": "lane_keep"}

    def verdict(sc, **entry):
      declared = [{**entry, "metric": "wire_angle_diff_*", "reason": "r"}]
      return {evaluate(sc, base, cand, declared=declared, strict=strict)["verdict"] for strict in (False, True)}
    self.assertEqual(verdict(named_like_a_kind, kind="crawl"), {"FAIL"})        # a kind pattern never matches an id
    self.assertEqual(verdict(plain, scenario="lane_keep"), {"FAIL"})            # a scenario pattern never matches a kind
    self.assertEqual(verdict(plain, kind="lane_keep-1"), {"FAIL"})
    self.assertEqual(verdict(plain, scenario="LANE_KEEP-1"), {"FAIL"})          # and neither ignores case
    self.assertEqual(verdict(named_like_a_kind, scenario="crawl"), {"PASS"})
    self.assertEqual(verdict(plain, kind="lane_keep"), {"PASS"})
    self.assertEqual(verdict(plain, scenario="lane_keep-*"), {"PASS"})
    self.assertEqual(verdict(like_its_kind, scenario="lane_keep"), {"PASS"})
    self.assertEqual(verdict(plain, kind="*"), {"PASS"})                        # everything, when it is written out
    self.assertEqual(evaluate(plain, base, cand)["verdict"], "FAIL")

  def test_the_command_line_declares_nothing_by_omission(self):
    def load(*declare, file=None):
      return run.load_declarations(types.SimpleNamespace(declare=list(declare), declarations=file))
    self.assertEqual(load("lane_keep:wire_*", "*:*"), [{"kind": "lane_keep", "metric": "wire_*", "reason": "declared on the command line"},
                                                      {"kind": "*", "metric": "*", "reason": "declared on the command line"}])
    for item in ("", ":", "lane_keep", "lane_keep:", ":wire_*", " : "):
      with self.subTest(item=item), self.assertRaisesRegex(SystemExit, "declarations: --declare"):
        load(item)
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "declared.json"
      for text in ("[{}]", "{}", '[{"kind": "*", "metric": "*", "reason": NaN}]', "[", '[{"kind": "crawl"}]'):
        with self.subTest(text=text):
          path.write_text(text)
          with self.assertRaisesRegex(SystemExit, "declarations: "):
            load(file=str(path))
      with self.assertRaisesRegex(SystemExit, "cannot be read"):
        load(file=str(Path(d) / "missing.json"))
      path.write_text('[{"scenario": "one", "metric": "wire_*", "reason": "meant"}]')
      self.assertEqual(load("crawl:x", file=str(path))[0], {"scenario": "one", "metric": "wire_*", "reason": "meant"})


class TestRecordedMissesAreKept(unittest.TestCase):
  """A limit the truck missed on the road is reported whatever becomes of the replay of that recording."""

  def results(self, by, strict=False, declared=()):
    t, arrays = stop(brake_from=6.0, decel=4.0, driver=True)  # the driver had to brake, hard
    sound = copy(arrays)
    for name in sorted({k.rsplit("/", 1)[0] for k in arrays if k.startswith("out/")}):  # and the replay is cut short
      keep = arrays[f"{name}/t"] < 8.0
      for key in [k for k in arrays if k.rsplit("/", 1)[0] == name]:
        arrays[key] = arrays[key][keep]
    sc = scenario("red_light", t, recorded_commit="abc1234")
    commits = {"baseline": "fff0000", "candidate": "eee1111", by: "abc1234"}
    return (evaluate(sc, arrays, arrays, commits=commits, strict=strict, declared=declared),
            evaluate(sc, sound, sound, commits=commits, strict=strict, declared=declared))

  def test_a_recorded_miss_survives_a_replay_that_cannot_be_judged(self):
    for by in ("baseline", "candidate"):
      for strict in (False, True):
        for declared in ((), EVERYTHING):
          with self.subTest(recorded_by=by, strict=strict, declared=bool(declared)):
            invalid, sound = self.results(by, strict, declared)
            self.assertEqual(invalid["verdict"], "INVALID")
            for result in (invalid, sound):
              missed = {m["metric"]: m for m in result["recorded_out_of_bounds"]}
              self.assertEqual(set(missed), {"driver_braked"})
              self.assertEqual({m["by"] for m in missed.values()}, {by})
              self.assertEqual(missed["driver_braked"]["value"], 1.0)
              recorded = {c["metric"]: c for c in result["checks"] if c["on"] == "recording"}
              self.assertEqual(recorded["driver_braked"]["baseline_status" if by == "baseline" else "status"], "fail")
            # the same finding with and without a sound replay
            self.assertEqual(invalid["recorded_out_of_bounds"], sound["recorded_out_of_bounds"])

  def test_a_recording_neither_build_made_binds_neither(self):
    t, arrays = stop(brake_from=6.0, decel=4.0, driver=True)
    result = evaluate(scenario("red_light", t, recorded_commit="abc1234"), arrays, arrays, commits={"baseline": "fff0000", "candidate": "eee1111"})
    self.assertEqual(result["recorded_out_of_bounds"], [])

  def test_the_report_shows_it_beside_the_reason_the_replay_was_not_judged(self):
    for by in ("baseline", "candidate"):
      with self.subTest(recorded_by=by), tempfile.TemporaryDirectory() as d:
        invalid, sound = self.results(by)
        results = [{**invalid, "id": "cut-short"}, {**sound, "id": "sound"}]
        builds = {role: {"label": role, "commit": "1", "dirty": False} for role in ("baseline", "candidate")}
        counts = {"pass": sum(r["verdict"] == "PASS" for r in results), "fail": sum(r["verdict"] == "FAIL" for r in results), "invalid": 1, "not_run": 0,
                  "known_out_of_bounds": 0, "recorded_out_of_bounds": sum(bool(r["recorded_out_of_bounds"]) for r in results)}
        json_path, md_path = report.write({"verdict": "INVALID", "builds": builds, "manifest": {"name": "p", "digest": "0"}, "results": results,
                                           "counts": counts}, Path(d))
        text = md_path.read_text()
        line = next(row for row in text.splitlines() if row.startswith("| cut-short |"))
        self.assertIn("| INVALID |", line)
        self.assertIn("cannot be judged: ", line)
        self.assertIn(f"out of bounds in the recording: driver_braked 1 (made by the {by})", line)
        self.assertIn("- Recordings out of bounds for the build that made them: 2 ", text)
        detail = text[text.index("### cut-short"):text.index("### sound")]
        self.assertIn("| driver_braked | recording | max 0 |", detail)
        self.assertIn("Cannot be judged:", detail)
        self.assertIn("### sound (red_light)", text)  # in detail even where the verdict is a pass
        saved = {r["id"]: r for r in json.loads(json_path.read_text())["results"]}
        self.assertEqual([(m["metric"], m["by"]) for m in saved["cut-short"]["recorded_out_of_bounds"]], [("driver_braked", by)])


class TestReport(unittest.TestCase):
  def test_markdown_and_json(self):
    t, base = stop(decel=2.4)
    cand = copy(base)
    request(cand, base["out/carControl/accel"] * 0.5)
    t2, idle = drive()
    results = [evaluate(scenario("red_light", t), base, cand), {"id": "x", "kind": "crawl", "verdict": "NOT RUN", "error": "baseline: boom"},
               {**evaluate(scenario("stop_sign", t2), idle, idle), "id": "y"}]
    builds = {"baseline": {"label": "a", "commit": "1", "dirty": False}, "candidate": {"label": "b", "commit": "2", "dirty": True}}
    data = {"verdict": "NOT RUN", "builds": builds,
            "manifest": {"name": "pack", "digest": "0"}, "warnings": ["the candidate changes the model"], "results": results,
            "counts": {"pass": 0, "fail": 1, "invalid": 1, "not_run": 1, "known_out_of_bounds": 0}}
    with tempfile.TemporaryDirectory() as d:
      json_path, md_path = report.write(data, Path(d))
      text = md_path.read_text()
      self.assertEqual(json.loads(json_path.read_text())["results"][0]["id"], "red_light-1")
    for expected in ("**NOT RUN**", "(modified tree)", "Warning: the candidate changes the model", "| red_light-1 | red_light | FAIL |",
                     "| x | crawl | NOT RUN |", "required_decel_peak", "baseline: boom", "| y | stop_sign | INVALID |", "1 could not be judged",
                     "- required_decel_peak could not be judged (the candidate)"):
      self.assertIn(expected, text)


def git(tree, *args):
  done = subprocess.run(["git", "-C", str(tree), "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false",
                         "-c", "protocol.file.allow=always", "-c", "init.defaultBranch=main", *args], capture_output=True, text=True, check=True)
  return done.stdout.strip()


def make_checkout(tree, **files):
  tree.mkdir(parents=True, exist_ok=True)
  git(tree, "init", "-q")
  for name, text in {"code.py": "x = 1\n", **files}.items():
    (tree / name).parent.mkdir(parents=True, exist_ok=True)
    (tree / name).write_text(text)
  git(tree, "add", "-A")
  git(tree, "commit", "-q", "-m", "build")
  return tree


class Direct:
  """In place of the sandbox, for the tests of everything else: the worker is started as it is and touches
  only the disk. The sandbox has its own tests."""
  def command(self, argv, own, cwd, needed=()):
    return list(argv), None

  def failure(self, own, code):
    return None if code == 0 else f"worker exited with status {code}"

  def mark(self):
    return {"sandbox": "none: a test of something else", "code": "test"}


class RunnerCase(unittest.TestCase):
  TREES = ("same", "same2", "shifted")

  def setUp(self):
    self.dir = tempfile.TemporaryDirectory()
    self.addCleanup(self.dir.cleanup)
    root = Path(self.dir.name).resolve()
    for name in self.TREES:
      self.make_tree(root / name)
    (root / "fake").mkdir()
    (root / "fake" / "worker.py").write_text(FAKE_WORKER)
    (root / "fake" / "warm_start.py").write_text("")
    (root / "segment.bin").write_bytes(b"recording")
    self.root = root
    self.runs = root / "runs.txt"
    for patcher in (mock.patch.object(run, "WORKER", root / "fake" / "worker.py"), mock.patch.object(run, "SANDBOX", self.sandbox()),
                    mock.patch.dict(os.environ, {"GATE_FAKE_RUNS": str(self.runs), "GATE_FAKE": ":"})):
      patcher.start()
      self.addCleanup(patcher.stop)

  def sandbox(self):
    return Direct()

  def make_tree(self, tree):
    (tree / ".venv" / "bin").mkdir(parents=True)
    python = tree / ".venv" / "bin" / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)

  def manifest(self, *ids):
    path = self.root / "manifest.json"
    path.write_text(json.dumps({"version": 1, "name": "t", "scenarios": [
      {"id": i, "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5]} for i in ids]}))
    return str(path)

  def gate(self, candidate, *extra, ids=("one", "two"), fake=":"):
    out = self.root / "out"
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"GATE_FAKE": fake}):
      code = run.main(["--manifest", self.manifest(*ids), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / candidate}=new",
                       "--out", str(out), "--jobs", "2", *extra])
    return code, json.loads((out / "report.json").read_text())

  def started(self):
    return sorted(self.runs.read_text().split()) if self.runs.exists() else []

  def work(self, role, scenario="one"):
    return self.root / "out" / "work" / role / scenario


class TestRunner(RunnerCase):
  def test_identical_builds_pass(self):
    code, data = self.gate("same2")
    self.assertEqual((code, data["verdict"], data["counts"]["pass"]), (0, "PASS", 2))
    self.assertEqual(data["builds"]["candidate"]["label"], "new")
    self.assertTrue((self.root / "out" / "report.md").exists())
    self.assertFalse(self.work("baseline").joinpath("job.json").exists())

  def test_a_shift_fails_and_a_declaration_clears_it(self):
    code, data = self.gate("shifted")
    self.assertEqual((code, data["verdict"]), (1, "FAIL"))
    self.assertIn("wire_angle_diff_median", data["results"][0]["moved"])
    code, data = self.gate("shifted", "--declare", "lane_keep:wire_angle_diff_*")
    self.assertEqual((code, data["verdict"]), (0, "PASS"))
    declarations = self.root / "declared.json"
    declarations.write_text(json.dumps([{"scenario": "one", "metric": "wire_angle_diff_*", "reason": "r"}]))
    code, data = self.gate("shifted", "--declarations", str(declarations))
    self.assertEqual([r["verdict"] for r in data["results"]], ["PASS", "FAIL"])

  def test_a_replay_that_fails_is_not_a_pass(self):
    code, data = self.gate("same2", ids=("one", "broken"))
    self.assertEqual((code, data["verdict"], data["counts"]["not_run"]), (2, "NOT RUN", 1))
    self.assertIn("baseline: worker exited with status 3", data["results"][1]["error"])

  def test_only(self):
    _, data = self.gate("same2", "--only", "tw*")
    self.assertEqual([r["id"] for r in data["results"]], ["two"])
    with self.assertRaises(SystemExit):
      self.gate("same2", "--only", "nothing")

  def test_two_runs_give_the_same_report(self):
    _, first = self.gate("shifted")
    _, second = self.gate("shifted")
    first.pop("run")
    second.pop("run")
    self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

  def test_a_tree_that_is_not_built_is_refused(self):
    (self.root / "bare").mkdir()
    with self.assertRaises(SystemExit):
      run.describe_build(str(self.root / "bare"), "baseline")

  def test_warns_about_what_it_does_not_replay(self):
    base = {"commit": "a", "tree": "."}
    cand = {"commit": "b", "tree": "."}
    with mock.patch.object(run, "git", side_effect=["openpilot/selfdrive/modeld/modeld.py\nopenpilot/selfdrive/controls/radard.py\n", ""]):
      warnings = run.not_replayed_warnings(base, cand)
    self.assertEqual(len(warnings), 1)
    self.assertIn("driving model", warnings[0])
    self.assertEqual(run.not_replayed_warnings(base, base), [])
    with mock.patch.object(run, "git", return_value=None):
      self.assertEqual(len(run.not_replayed_warnings(base, cand)), 1)
    # two trees git knows nothing about may differ anywhere
    self.assertIn("unknown", run.not_replayed_warnings({"commit": None, "tree": "."}, cand)[0])

  def test_a_scenario_that_cannot_be_judged_is_not_a_pass(self):
    def evaluated(scenario, *args, **kwargs):
      return {"id": scenario["id"], "kind": scenario["kind"], "verdict": "INVALID", "invalid": ["candidate: out/carControl is missing"], "existing": []}
    with mock.patch.object(run.compare, "evaluate", side_effect=evaluated), mock.patch.object(run.report_lib, "write", return_value=("j", "m")) as write:
      with contextlib.redirect_stdout(io.StringIO()):
        code = run.main(["--manifest", self.manifest("one"), "--baseline", str(self.root / "same"), "--candidate", str(self.root / "same2"),
                         "--out", str(self.root / "out")])
    data = write.call_args.args[0]
    self.assertEqual((code, data["verdict"], data["counts"]["invalid"], data["counts"]["pass"]), (2, "INVALID", 1, 0))

  def test_two_builds_that_disagree_on_the_car_are_not_compared(self):
    code, data = self.gate("same2", fake="othercar:same2")
    self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))
    self.assertIn("the two builds disagree on the recorded car: baseline CAR, candidate OTHER_CAR", data["results"][0]["error"])


class TestFreshResults(RunnerCase):
  """A result counts only when this invocation's worker finished and wrote it."""

  def stale(self, role="candidate", scenario="one"):
    """Put the output of a good earlier run back, as a crash would have left it."""
    return {name: (self.work(role, scenario) / name).read_bytes() for name in ("meta.json", "signals.npz")}

  def restore(self, files, role="candidate", scenario="one"):
    for name, data in files.items():
      (self.work(role, scenario) / name).write_bytes(data)

  def test_a_killed_worker_cannot_pass_on_what_an_earlier_run_left(self):
    code, data = self.gate("same2")
    self.assertEqual((code, data["verdict"]), (0, "PASS"))
    earlier = self.stale()
    for extra in ((), ("--reuse",)):
      with self.subTest(reuse=bool(extra)):
        self.restore(earlier)
        code, data = self.gate("same2", *extra, fake="kill:same2")
        self.assertEqual((code, data["verdict"], data["counts"]["not_run"], data["counts"]["pass"]), (2, "NOT RUN", 2, 0))
        self.assertIn(f"candidate: worker exited with status {-signal.SIGKILL}", data["results"][0]["error"])
        # nothing of the earlier run is left to compare or to reuse, and nothing was given this run's key
        self.assertFalse(self.work("candidate").joinpath("signals.npz").exists())
        meta = json.loads(self.work("candidate").joinpath("meta.json").read_text())
        self.assertEqual((meta["status"], "key" in meta, "nonce" in meta), ("error", False, False))
        self.assertFalse(self.work("candidate").joinpath("job.json").exists())

  def test_a_result_this_run_did_not_write_is_refused(self):
    cases = {
      "old-result": "worker wrote no result for this run",
      "no-nonce": "worker wrote no result for this run",
      "other-signals": "the signals file is not the one this run's worker wrote",
      "no-digest": "the signals file is not the one this run's worker wrote",
      "fail-after": "worker exited with status 1",
    }
    for mode, expected in cases.items():
      with self.subTest(mode=mode):
        code, data = self.gate("same2", ids=("one",), fake=f"{mode}:same2")
        self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))
        self.assertIn(f"candidate: {expected}", data["results"][0]["error"])
        self.assertFalse(self.work("candidate").joinpath("signals.npz").exists())
        self.assertEqual(json.loads(self.work("candidate").joinpath("meta.json").read_text())["status"], "error")

  def fake_process(self, wait, output=b""):
    """A worker process as the runner sees it, with what its waits do scripted: no clock is involved."""
    proc = mock.Mock(pid=4242, stdout=io.BytesIO(output))
    proc.wait.side_effect = wait
    return proc

  def run_one(self, proc, timeout=7.5):
    build = {"role": "candidate", "label": "new", "tree": str(self.root / "same2"), "python": sys.executable, "identity": None}
    sc = {"id": "one", "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5]}
    self.state = run.Recordings()
    with mock.patch.object(run.subprocess, "Popen", return_value=proc) as popen, mock.patch.object(run.os, "killpg") as killpg:
      meta = run.run_worker(build, sc, self.root / "out" / "work", False, timeout, self.state)
    return meta, popen, killpg

  def test_a_timeout_ends_the_whole_process_group(self):
    expired = subprocess.TimeoutExpired("worker", 7.5)
    proc = self.fake_process([expired, -signal.SIGKILL], output=b"started for XXXXXXXXXXX000001\n")
    meta, popen, killpg = self.run_one(proc)
    self.assertEqual(meta, {"status": "error", "error": "worker timed out after 7.5 s", "seconds": None})
    self.assertEqual(proc.wait.call_args_list, [mock.call(timeout=7.5), mock.call()])
    killpg.assert_called_once_with(4242, signal.SIGKILL)          # the group, not the one process
    self.assertTrue(popen.call_args.kwargs["start_new_session"])  # which is the worker's own
    self.assertEqual(self.state.running, set())
    work = self.work("candidate")
    self.assertEqual(json.loads((work / "meta.json").read_text())["status"], "error")
    self.assertEqual((work / "worker.log").read_text(), "started for [VIN]\n")
    self.assertFalse((work / "job.json").exists())
    self.assertFalse((work / "signals.npz").exists())

  def test_the_group_is_ended_after_a_clean_exit_too(self):
    # whatever a finished worker left running is not left running
    for code, error in ((0, "worker wrote no result for this run, see worker.log"), (3, "worker exited with status 3")):
      with self.subTest(code=code):
        meta, _, killpg = self.run_one(self.fake_process([code, code]))
        killpg.assert_called_once_with(4242, signal.SIGKILL)
        self.assertEqual((meta["status"], meta["error"]), ("error", error))

  def test_an_interrupted_run_leaves_no_replay_running_and_no_raw_output(self):
    real = run.run_worker
    seen = {}

    def interrupted(build, sc, work, reuse, timeout_s, state, *more):
      if build["role"] == "baseline":  # this replay prints an identification number and then hangs
        return real(build, sc, work, reuse, timeout_s, state, *more)
      for _ in range(600):             # the run is interrupted while that replay is going
        with state.lock:
          seen["procs"] = list(state.running)
        if seen["procs"] and any(log.read_text() for log in (work / "baseline" / "one").glob("run-*/worker.log")):
          break
        time.sleep(0.05)
      seen["state"] = state
      raise KeyboardInterrupt
    with (mock.patch.object(run, "run_worker", side_effect=interrupted), mock.patch.dict(os.environ, {"GATE_FAKE": "vin-hang:same"}),
          contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt)):
      run.main(["--manifest", self.manifest("one"), "--baseline", str(self.root / "same"), "--candidate", str(self.root / "same2"),
                "--out", str(self.root / "out"), "--jobs", "2", "--timeout", "600"])
    self.assertEqual(len(seen["procs"]), 1)
    self.assertEqual(seen["procs"][0].wait(30), -signal.SIGKILL)  # the hanging replay was ended, not left behind
    for path in (self.root / "out").rglob("*"):
      if path.is_file():
        self.assertNotIn(b"XXXXXXXXXXX000001", path.read_bytes(), path)
    for _ in range(400):  # the replay's own thread puts the log beside the result as it ends
      if (self.work("baseline") / "worker.log").exists():
        break
      time.sleep(0.05)
    self.assertEqual((self.work("baseline") / "worker.log").read_text().strip(), "fingerprinted [VIN] on bus 0")
    self.assertEqual(list(self.work("baseline").glob("run-*")), [])  # and nothing of the run's own directory stays
    # and nothing is started once the run has been stopped
    state = seen["state"]
    self.assertTrue(state.stopped)
    with mock.patch.object(run.subprocess, "Popen") as popen:
      build = {"role": "candidate", "label": "new", "tree": str(self.root / "same2"), "python": sys.executable, "identity": None}
      sc = {"id": "two", "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5]}
      meta = run.run_worker(build, sc, self.root / "out" / "work", False, 600, state)
    popen.assert_not_called()
    self.assertEqual((meta["status"], meta["error"]), ("error", "the run was stopped before this replay started"))

  def test_output_is_redacted_before_it_reaches_the_disk(self):
    # the log is read while the "worker" is still writing: at no time does it hold a raw line
    read_end, write_end = os.pipe()
    log = self.root / "worker.log"
    with os.fdopen(read_end, "rb") as source:
      sink = os.fdopen(write_end, "wb", buffering=0)
      copier = threading.Thread(target=run.copy_redacted, args=(source, log, run.Recordings()))
      copier.start()
      for number in ("XXXXXXXXXXX000001", "XXXXXXXXXXX000002"):
        sink.write(f"card: VIN {number} seen\n".encode())
        for _ in range(400):
          if log.exists() and log.read_text().count("\n") >= int(number[-1]):
            break
          time.sleep(0.01)
        self.assertNotIn("XXXXXXXXXXX", log.read_text())
        self.assertTrue(log.read_text().endswith("card: VIN [VIN] seen\n"))
      sink.write(b"cut off mid-line XXXXXXXXXXX000003")  # the worker dies here
      sink.close()
      copier.join(10)
      self.assertFalse(copier.is_alive())
    self.assertEqual(log.read_text().splitlines()[-1], "cut off mid-line [VIN]")

  def test_a_timeout_ends_a_real_worker_and_everything_it_started(self):
    code, data = self.gate("same2", "--timeout", "4", ids=("one",), fake="hang:same2")
    self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))
    self.assertIn("candidate: worker timed out after 4 s", data["results"][0]["error"])
    child = int(Path(str(self.runs) + ".child").read_text())
    for _ in range(200):
      try:
        os.kill(child, 0)
      except ProcessLookupError:
        break
      time.sleep(0.05)
    else:
      self.fail("a process the worker started outlived the timeout")

  def test_signals_are_compared_from_the_bytes_that_were_checked(self):
    # between a replay's digest check and the comparison, another file takes the place of its signals
    real = run.run_worker

    def substitute(build, sc, work, *args):
      meta = real(build, sc, work, *args)
      path = work / build["role"] / sc["id"] / "signals.npz"
      with np.load(path) as arrays:
        other = {k: v + (5.0 if k == "out/wire/angle/cmd" and build["role"] == "candidate" else 0.0) for k, v in arrays.items()}
      np.savez_compressed(path, **other)
      return meta
    with mock.patch.object(run, "run_worker", side_effect=substitute):
      code, data = self.gate("same2", ids=("one",))
    self.assertEqual((code, data["verdict"], data["results"][0]["moved"]), (0, "PASS", []))
    meta = json.loads((self.work("candidate") / "meta.json").read_text())
    self.assertIsNone(run.read_signals(self.work("candidate") / "signals.npz", meta["signals_sha256"]))
    # and a later run does not reuse what is on the disk now
    self.assertIsNone(run.reusable(self.work("candidate"), meta.get("key") or "k"))

  def test_a_signals_file_that_does_not_load_is_not_run(self):
    real = run.read_signals
    with mock.patch.object(run, "read_signals", side_effect=lambda path, expected: real(path, expected) and b"not an archive"):
      code, data = self.gate("same2", ids=("one",))
    self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))
    self.assertIn("the replay output could not be read", data["results"][0]["error"])

  def test_identification_numbers_do_not_reach_the_log_or_the_report(self):
    code, data = self.gate("same2", ids=("one",), fake="vin:same2")
    self.assertEqual(code, 2)
    self.assertIn("candidate: no DBC for [VIN]", data["results"][0]["error"])
    self.assertEqual(self.work("candidate").joinpath("worker.log").read_text().strip(), "fingerprinted [VIN] on bus 0")
    for path in (self.root / "out").rglob("*"):
      if path.is_file():
        self.assertNotIn(b"XXXXXXXXXXX000001", path.read_bytes(), path)


class TestConcurrentRuns(RunnerCase):
  """Two runs of the gate that share a work directory and replay the same scenario each keep to their own."""

  def setUp(self):
    super().setUp()
    self.sync = self.root / "sync"
    self.sync.mkdir()
    self.scenario = {"id": "one", "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5]}
    # the same role and the same scenario, so the same directory; two different builds
    self.builds = {name: {"role": "candidate", "tree": str(self.root / name), "python": sys.executable, "label": f"label of {name}", "identity": name}
                   for name in ("shifted", "same")}
    self.out = self.root / "work" / "candidate" / "one"

  def wait_for(self, path):
    for _ in range(3000):
      if path.exists():
        return
      time.sleep(0.01)
    self.fail(f"{path.name} never appeared")

  @staticmethod
  def tree_of(signals: bytes) -> str:
    with np.load(io.BytesIO(signals), allow_pickle=False) as arrays:
      return "shifted" if float(arrays["out/wire/angle/cmd"][0]) > 1.2 else "same"

  def both(self, reuse=False):
    got = {}

    def go(name):
      got[name] = run.run_worker(self.builds[name], self.scenario, self.root / "work", reuse, 60, run.Recordings())
    with mock.patch.dict(os.environ, {"GATE_SYNC": str(self.sync)}):
      threads = []
      for name in ("shifted", "same"):
        threads.append(threading.Thread(target=go, args=(name,)))
        threads[-1].start()
        self.wait_for(self.sync / f"{name}.started")
      # Both workers are running and neither has read its job. Each then writes its result before either is
      # done. With one job file and one result between them, both would now read the second run's job.
      (self.sync / "go").touch()
      for thread in threads:
        thread.join(90)
        self.assertFalse(thread.is_alive())
    return got

  def test_each_run_gets_the_job_and_the_signals_of_its_own_build(self):
    got = self.both()
    self.assertEqual(sorted(self.started()), ["same/one", "shifted/one"])
    for name in ("shifted", "same"):
      with self.subTest(run=name):
        meta = got[name]
        self.assertEqual((meta["status"], meta["build"]), ("ok", f"label of {name}"))  # the worker read this run's job
        self.assertEqual(self.tree_of(meta[run.SIGNALS]), name)                        # and these are that build's signals
        self.assertEqual(hashlib.sha256(meta[run.SIGNALS]).hexdigest(), meta["signals_sha256"])
    self.assertNotEqual(got["same"]["key"], got["shifted"]["key"])
    self.assertNotEqual(got["same"]["nonce"], got["shifted"]["nonce"])
    # What is kept for later is one run's result with that run's signals, never one's with the other's.
    kept = json.loads((self.out / "meta.json").read_text())
    owner = next(name for name in got if got[name]["key"] == kept["key"])
    self.assertEqual((kept["status"], kept["build"], kept["nonce"]), ("ok", f"label of {owner}", got[owner]["nonce"]))
    self.assertEqual(hashlib.sha256((self.out / "signals.npz").read_bytes()).hexdigest(), kept["signals_sha256"])
    self.assertEqual(self.tree_of((self.out / "signals.npz").read_bytes()), owner)
    for name in got:
      earlier = run.reusable(self.out, got[name]["key"])
      self.assertEqual(None if earlier is None else self.tree_of(earlier[run.SIGNALS]), name if name == owner else None)
    # nothing of either run's own directory is left, and no job file
    self.assertEqual(sorted(path.name for path in self.out.iterdir()), [".lock", "meta.json", "signals.npz", "worker.log"])

  def test_a_run_that_reuses_takes_only_what_was_kept_for_its_own_build(self):
    first = self.both()
    for marker in self.sync.iterdir():
      marker.unlink()
    self.runs.unlink()
    kept = json.loads((self.out / "meta.json").read_text())
    owner = next(name for name in first if first[name]["key"] == kept["key"])
    other = next(name for name in first if name != owner)
    with mock.patch.dict(os.environ, {"GATE_SYNC": ""}):
      again = {name: run.run_worker(self.builds[name], self.scenario, self.root / "work", True, 60, run.Recordings()) for name in (owner, other)}
    self.assertEqual((again[owner].get("reused"), self.tree_of(again[owner][run.SIGNALS])), (True, owner))
    # the other build finds nothing of its own and is replayed, whatever is in the directory
    self.assertEqual((again[other].get("reused"), self.tree_of(again[other][run.SIGNALS])), (None, other))
    self.assertEqual(self.started(), [f"{other}/one"])

  def test_one_run_failing_does_not_take_the_other_with_it(self):
    with mock.patch.dict(os.environ, {"GATE_FAKE": "kill:shifted"}):
      got = self.both_one_dies()
    self.assertEqual((got["shifted"]["status"], got["shifted"]["error"]), ("error", f"worker exited with status {-signal.SIGKILL}"))
    self.assertEqual((got["same"]["status"], self.tree_of(got["same"][run.SIGNALS])), ("ok", "same"))
    # whatever is kept afterwards is either the failure or the whole good result, never the good result's name on nothing
    kept = json.loads((self.out / "meta.json").read_text())
    if kept["status"] == "ok":
      earlier = run.reusable(self.out, kept["key"])
      self.assertEqual(None if earlier is None else self.tree_of(earlier[run.SIGNALS]), "same")
    else:
      self.assertIsNone(run.reusable(self.out, got["same"]["key"]))

  def both_one_dies(self):
    got = {}

    def go(name):
      got[name] = run.run_worker(self.builds[name], self.scenario, self.root / "work", False, 60, run.Recordings())
    with mock.patch.dict(os.environ, {"GATE_SYNC": str(self.sync)}):
      threads = [threading.Thread(target=go, args=(name,)) for name in ("shifted", "same")]
      for thread, name in zip(threads, ("shifted", "same"), strict=True):
        thread.start()
        self.wait_for(self.sync / f"{name}.started")
      (self.sync / "shifted.wrote").touch()  # the one that dies writes nothing; the other is not kept waiting for it
      (self.sync / "go").touch()
      for thread in threads:
        thread.join(90)
        self.assertFalse(thread.is_alive())
    return got

  def test_what_is_kept_is_read_and_replaced_with_the_directory_locked(self):
    self.out.mkdir(parents=True)

    def locked_by_someone() -> bool:
      with open(self.out / ".lock", "a") as other:
        try:
          fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
          return True
        fcntl.flock(other, fcntl.LOCK_UN)
        return False
    seen = []
    real_write, real_read = run.write_whole, run.read_signals

    def write(path, data):
      seen.append(("write", path.name, path.parent == self.out, locked_by_someone()))
      return real_write(path, data)

    def read(path, expected):
      seen.append(("read", path.name, path.parent == self.out, locked_by_someone()))
      return real_read(path, expected)
    self.assertFalse(locked_by_someone())
    with mock.patch.object(run, "write_whole", side_effect=write), mock.patch.object(run, "read_signals", side_effect=read):
      for reuse in (False, True):
        meta = run.run_worker(self.builds["same"], self.scenario, self.root / "work", reuse, 60, run.Recordings())
        self.assertEqual(meta["status"], "ok")
    self.assertEqual(meta.get("reused"), True)
    # the run's own signals, and what its worker kept of the recording by itself, are read from its own directory;
    # everything kept between runs is touched under the lock
    self.assertEqual(seen, [("read", "signals.npz", False, False), ("read", "recording.npz", False, False), ("write", "signals.npz", True, True),
                            ("write", "meta.json", True, True), ("read", "signals.npz", True, True)])
    self.assertFalse(locked_by_someone())
    with run.published(self.out):
      self.assertTrue(locked_by_someone())


class TestBytesRead(RunnerCase):
  """A replay is of the bytes its worker read, and is named by them."""

  def test_a_recording_replaced_during_the_run_is_not_judged(self):
    # the runner takes the recording's digest once per run; a worker that then reads other bytes did not
    # replay the recording this run is about
    segment = self.root / "segment.bin"
    taken = run.Recordings.identity

    def identity_then_replace(recordings, path):
      digest = taken(recordings, path)
      segment.write_bytes(b"another recording")
      return digest

    with mock.patch.object(run.Recordings, "identity", identity_then_replace):
      code, data = self.gate("same2", ids=("one",))
    self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))
    self.assertIn("the recording is not the one this run first read: it changed while the gate ran", data["results"][0]["error"])
    self.assertFalse((self.work("candidate") / "signals.npz").exists())

  def test_a_recording_replaced_between_the_two_builds_is_not_judged(self):
    # the baseline's worker replays the recording; it is replaced before the candidate's worker reads it
    code, data = self.gate("same2", "--jobs", "1", ids=("one",), fake="replace-after:same")
    self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))
    self.assertIn("candidate: the recording is not the one this run first read: it changed while the gate ran", data["results"][0]["error"])

  def test_a_result_that_does_not_name_its_bytes_is_no_result(self):
    for mode, why in (("no-segments", "the worker did not name the recording bytes it read"),
                      ("short-segments", "the worker did not name the recording bytes it read")):
      with self.subTest(mode=mode):
        code, data = self.gate("same2", ids=("one",), fake=f"{mode}:same2")
        self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))
        self.assertIn(why, data["results"][0]["error"])

  def test_builds_that_read_different_bytes_are_not_compared(self):
    base = {"status": "ok", "brand": "b", "fingerprint": "CAR", "replayed_fingerprint": "CAR", "wire": ["angle"], "segments_sha256": ["a" * 64]}
    self.assertIsNone(run.replay_mismatch(base, dict(base)))
    self.assertEqual(run.replay_mismatch(base, {**base, "segments_sha256": ["b" * 64]}), "the two builds did not read the same recording bytes")
    self.assertEqual(run.replay_mismatch({**base, "segments_sha256": []}, {**base, "segments_sha256": []}),
                     "the two builds did not read the same recording bytes")

  def test_the_worker_names_the_bytes_it_parsed(self):
    with tempfile.TemporaryDirectory() as d:
      segment = Path(d) / "rlog"
      segment.write_bytes(b"the recording")
      parsed = []

      class Reader:
        @staticmethod
        def from_bytes(data):
          parsed.append(data)
          segment.write_bytes(b"replaced right after the read")
          return []

      fake_module(self, "openpilot.tools.lib.logreader", LogReader=Reader)
      msgs, digests = worker.load_messages([str(segment)], None, None)
      # one read: what was parsed is what was named, whatever the file holds a moment later
      self.assertEqual((msgs, parsed, digests), ([], [b"the recording"], [hashlib.sha256(b"the recording").hexdigest()]))
      fake_module(self, "openpilot.tools.lib.logreader", LogReader=type("Old", (), {}))
      with self.assertRaisesRegex(RuntimeError, "cannot read a recording from bytes"):
        worker.load_messages([str(segment)], None, None)


class TestNotRunKeepsTheRoad(RunnerCase):
  """A scenario one build could not replay still says what the truck did on the road."""

  def run_with(self, fake, *extra):
    path = self.root / "manifest.json"
    path.write_text(json.dumps({"version": 1, "name": "t", "recorded_bounds": {"lane_keep": {"lane_eligible_s": {"max": 1.0}}}, "scenarios": [
      {"id": "one", "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5], "recorded_commit": "abc1234"}]}))
    out = self.root / "out"
    shutil.rmtree(out, ignore_errors=True)
    commits = {"baseline": "abc1234" + "0" * 33, "candidate": "def5678" + "0" * 33}
    described = run.describe_build

    def describe(spec, role):
      return {**described(spec, role), "commit": commits[role], "dirty": False, "identity": f"tree of the {role}"}

    with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"GATE_FAKE": fake}), mock.patch.object(run, "describe_build", describe):
      code = run.main(["--manifest", str(path), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                       "--out", str(out), "--jobs", "2", *extra])
    return code, json.loads((out / "report.json").read_text()), (out / "report.md").read_text()

  def test_the_recorded_miss_is_kept_whichever_worker_failed(self):
    code, data, _ = self.run_with(":")
    self.assertEqual([(m["metric"], m["by"]) for m in data["results"][0]["recorded_out_of_bounds"]], [("lane_eligible_s", "baseline")])
    for failing in ("same", "same2"):
      for extra in ((), ("--strict",)):
        with self.subTest(failing=failing, strict=bool(extra)):
          code, data, text = self.run_with(f"fail-after:{failing}", *extra)
          result = data["results"][0]
          self.assertEqual((code, data["verdict"], result["verdict"]), (2, "NOT RUN", "NOT RUN"))
          self.assertEqual([(m["metric"], m["by"]) for m in result["recorded_out_of_bounds"]], [("lane_eligible_s", "baseline")])
          self.assertEqual(data["counts"]["recorded_out_of_bounds"], 1)
          self.assertIn("out of bounds in the recording: lane_eligible_s", text)

  def test_the_recorded_miss_is_kept_when_one_output_cannot_be_opened(self):
    # the other build's output is whole, and so is what it holds of the recording
    for failing in ("same", "same2"):
      for extra in ((), ("--strict",)):
        with self.subTest(failing=failing, strict=bool(extra)):
          code, data, text = self.run_with(f"garbage:{failing}", *extra)
          result = data["results"][0]
          self.assertEqual((code, data["verdict"], result["verdict"]), (2, "NOT RUN", "NOT RUN"))
          self.assertIn("the replay output could not be read", result["error"])
          self.assertEqual([(m["metric"], m["by"]) for m in result["recorded_out_of_bounds"]], [("lane_eligible_s", "baseline")])
          self.assertEqual(data["counts"]["recorded_out_of_bounds"], 1)
          self.assertIn("out of bounds in the recording: lane_eligible_s", text)

  def test_with_no_replay_at_all_there_is_nothing_to_say(self):
    sc = {"id": "one", "kind": "lane_keep", "window": [0, 5]}
    for meta in (None, {"status": "error"}, {"status": "ok"}, {"status": "ok", run.SIGNALS: b"not an archive"}):
      for metas in ({}, {"candidate": meta}, {"baseline": meta}, {"baseline": meta, "candidate": meta}):
        self.assertEqual(run.recorded_misses(sc, {}, metas, {}), [])


class TestIdentificationNumbers(RunnerCase):
  """No identification number is written, in any of the shapes one turns up in, by any part that writes."""
  TREES = ()

  def setUp(self):
    super().setUp()
    for name in ("same", "same2"):  # checkouts, so that their replays can be reused
      make_checkout(self.root / name, **{".gitignore": "__pycache__/\n"})
      self.make_tree(self.root / name)
      git(self.root / name, "add", "-A")
      git(self.root / name, "commit", "-q", "-m", "environment")
  VIN = "XXXXXXXXXXX000001"
  FORMS = {
    "upper case": VIN,
    "lower case": VIN.lower(),
    "mixed case": VIN[:6].lower() + VIN[6:],
    "between underscores": f"route_{VIN}_seg",
    "lower case between underscores": f"route_{VIN.lower()}_seg",
    "after an underscore": f"vin_{VIN.lower()}",
    "between hyphens": f"a-{VIN.lower()}-b",
    "in a file name": f"logs.{VIN.lower()}--rlog.zst",
    "in a path": f"/data/{VIN}/{VIN.lower()}_3/rlog",
    "twice": f"{VIN} and {VIN.lower()}",
  }
  # 17 characters that are no identification number, and longer runs that hold one's letters
  NOT_ONE = ("12345678901234567", "a" + VIN.lower(), VIN + "7", "longitudinalPlanSP", "2fdc3a4a167282fd76dd8bbd360fdff69632b9bc", "3c144ef78d0799ea",
             "IIIIIIIIIIIIIIII1", "oooooooooooo00001", "lead_clearance_min_m", "accel_channel_departure_mismatch_share")

  def clean(self, text, where):
    self.assertNotIn(self.VIN.lower(), text.lower(), where)

  def test_text(self):
    for name, form in self.FORMS.items():
      with self.subTest(form=name):
        out = worker.redact(f"seen: {form}.")
        self.clean(out, name)
        expected = form
        for shape in (self.VIN, self.VIN.lower(), self.VIN[:6].lower() + self.VIN[6:]):
          expected = expected.replace(shape, "[VIN]")
        self.assertEqual(out, f"seen: {expected}.")
    for text in self.NOT_ONE:
      with self.subTest(left_alone=text):
        self.assertEqual(worker.redact(f"x {text} y"), f"x {text} y")
    # the number the recording itself gives is taken out in any case, whatever its shape
    self.assertEqual(worker.redact("card: oddvin123, ODDVIN123, OddVin123", secrets=["ODDVIN123"]), "card: [redacted], [redacted], [redacted]")
    self.assertEqual(worker.redact_all({"k ODDVIN123": [f"a {self.VIN.lower()}", {"n": 1.5, "t": ("oddvin123",)}], "ok": None}, ["ODDVIN123"]),
                     {"k [redacted]": ["a [VIN]", {"n": 1.5, "t": ["[redacted]"]}], "ok": None})

  def test_the_log_as_it_is_written(self):
    for name, form in self.FORMS.items():
      with self.subTest(form=name):
        log = self.root / "worker.log"
        run.copy_redacted(io.BytesIO(f"card: {form} seen\nTraceback: KeyError: '{form}'\ncut off {form}".encode()), log, run.Recordings())
        self.clean(log.read_text(), name)
        self.assertEqual(log.read_text().count("[VIN]"), 3 * (2 if name in ("in a path", "twice") else 1))

  def test_the_report(self):
    for name, form in self.FORMS.items():
      with self.subTest(form=name), tempfile.TemporaryDirectory() as d:
        t, arrays = drive()
        result = evaluate({**scenario("lane_keep", t), "id": f"id {form}", "note": f"note {form}"}, arrays, arrays)
        result["replay_notes"] = {"baseline": [f"warm start {form}"], "candidate": []}
        data = {"verdict": "NOT RUN", "builds": {role: {"label": f"{role} {form}", "commit": "1", "dirty": False} for role in ("baseline", "candidate")},
                "manifest": {"name": f"pack {form}", "digest": "0"}, "warnings": [f"warning {form}"],
                "declared": [{"scenario": f"id {form}", "metric": "*", "reason": form}],
                "results": [result, {"id": f"x {form}", "kind": "crawl", "verdict": "NOT RUN", "error": f"no DBC for {form}"}],
                "counts": {"pass": 1, "fail": 0, "invalid": 0, "not_run": 1, "known_out_of_bounds": 0},
                "run": {"replay_seconds": {f"baseline/id {form}": 1.0}}}
        for path in report.write(data, Path(d)):
          self.clean(path.read_text(), f"{name}: {path.name}")
          self.assertIn("[VIN]", path.read_text())

  def test_the_result_the_worker_writes(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    for name, form in self.FORMS.items():
      with self.subTest(form=name), tempfile.TemporaryDirectory() as d:
        job = {"id": f"id {form}", "build": f"label {form}", "nonce": "n1", "out_dir": d, "segments": ["x"], "window": [0, 1], "wire_profiles": {}}
        with (mock.patch.object(worker, "load_messages", return_value=([can], ["0" * 64])),
              mock.patch.object(worker, "car_identity", side_effect=RuntimeError(f"card said {form} and oddvin123"))):
          self.assertFalse(worker.run(job))
        text = (Path(d) / "meta.json").read_text()
        self.clean(text, name)
        meta = json.loads(text)
        self.assertEqual((meta["nonce"], meta["status"]), ("n1", "error"))
        self.assertIn("[VIN]", meta["build"])
        self.assertIn("[VIN]", meta["scenario"])
        self.assertIn("[VIN]", meta["error"])
        self.assertIn("[VIN]", meta["traceback"])

  # the number with letters or digits right against it: 17 characters of no shape of their own
  RUN_TOGETHER = {
    "after a word": f"truck{VIN}",
    "after a digit": f"2{VIN} failed",
    "before a letter": f"{VIN}b",
    "lower case inside a word": f"route{VIN.lower()}seg",
  }

  def test_a_number_run_together_with_other_text_needs_the_worker_to_name_it(self):
    for name, form in self.RUN_TOGETHER.items():
      with self.subTest(form=name):
        self.assertIn(self.VIN.lower(), worker.redact(form).lower())  # its shape alone does not give it away
        self.assertNotIn(self.VIN.lower(), worker.redact(form, [self.VIN]).lower())
        log = self.root / "worker.log"
        recordings = run.Recordings()
        told = worker.SECRETS_LINE + json.dumps([self.VIN])
        run.copy_redacted(io.BytesIO(f"{told}\ncard: {form} seen\ncut off {form}".encode()), log, recordings)
        text = log.read_text()
        self.assertNotIn(self.VIN.lower(), text.lower())
        self.assertEqual((text.count("[redacted]"), text.count("\n")), (2, 1))
        # the line that names it is not written, and neither is a broken one
        self.assertNotIn("gate-keep-out", text)
        self.assertEqual(recordings.secrets(), (self.VIN,))
        run.copy_redacted(io.BytesIO((worker.SECRETS_LINE + "not json\nnext\n").encode()), log, recordings)
        self.assertEqual(log.read_text(), "next\n")
        self.assertNotIn(self.VIN.lower(), json.dumps(report.clean({f"id {form}": [f"note {form}"]}, recordings.secrets())).lower())

  def test_a_whole_run_keeps_a_number_run_together_with_other_text_out(self):
    for name, form in self.RUN_TOGETHER.items():
      with self.subTest(form=name):
        code, out, printed = self.gate_with("plain", "tells:same", fresh=True, says=form)
        self.assertEqual(code, 2)
        self.assertNotIn(self.VIN.lower(), printed.lower())
        for path in [p for p in out.rglob("*") if p.is_file()]:
          text = path.read_bytes().decode(errors="replace")
          self.assertNotIn(self.VIN.lower(), text.lower(), path.name)
          self.assertNotIn("gate-keep-out", text, path.name)
        error = json.loads((out / "report.json").read_text())["results"][0]["error"]
        self.assertIn("no DBC for", error)
        self.assertIn("[redacted]", error)
        self.assertIn("[redacted]", (out / "work" / "baseline" / "plain" / "worker.log").read_text())

  def test_the_worker_tells_only_the_runner(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    for asked in (True, False):
      with self.subTest(asked=asked), tempfile.TemporaryDirectory() as d:
        job = {"id": "s", "build": "b", "nonce": "n1", "out_dir": d, "segments": ["x"], "window": [0, 1], "wire_profiles": {}, "tell_runner": asked}
        printed = io.StringIO()
        with (mock.patch.object(worker, "load_messages", return_value=([can], ["0" * 64])), contextlib.redirect_stdout(printed),
              mock.patch.object(worker, "car_identity", return_value=("brand", "CAR", "CAR", None, self.VIN))):
          self.assertFalse(worker.run(job))
        lines = [line for line in printed.getvalue().split("\n") if line.startswith(worker.SECRETS_LINE)]
        self.assertEqual(lines, [worker.SECRETS_LINE + json.dumps([self.VIN])] if asked else [])
        for path in Path(d).rglob("*"):
          if path.is_file():
            self.assertNotIn(self.VIN, path.read_text(errors="replace"))

  def gate_with(self, form, fake, fresh, says=None):
    out = self.root / "out"
    if fresh:
      shutil.rmtree(out, ignore_errors=True)
    identifier = form.replace("/", ".")  # a scenario id is a plain name
    path = self.root / "manifest.json"
    path.write_text(json.dumps({"version": 1, "name": f"pack {form}", "scenarios": [
      {"id": identifier, "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5], "note": f"note {form}"}]}))
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed), mock.patch.dict(os.environ, {"GATE_FAKE": fake, "GATE_FAKE_SAYS": says or form}):
      code = run.main(["--manifest", str(path), "--baseline", f"{self.root / 'same'}=old {form}", "--candidate", f"{self.root / 'same2'}=new {form}",
                       "--out", str(out), "--jobs", "2", "--reuse", "--declare", f"lane_keep:{identifier.replace('[', '?')}"])
    return code, out, printed.getvalue()

  def test_a_whole_run_leaves_none_in_any_file_or_file_name(self):
    for name, form in self.FORMS.items():
      # a run whose worker fails and says the number, a good run, and one that reuses the good one
      for fake, fresh, expected, reused in (("says:same2", True, 2, 0), (":", True, 0, 0), (":", False, 0, 2)):
        with self.subTest(form=name, worker=fake, fresh=fresh):
          code, out, printed = self.gate_with(form, fake, fresh)
          self.assertEqual(code, expected)
          paths = sorted(out.rglob("*"))
          self.assertTrue({"report.json", "report.md", "meta.json", "worker.log"} <= {p.name for p in paths})
          for path in paths:
            self.clean(str(path.relative_to(out)), f"{name}: the name of {path}")
            if path.is_file():
              self.clean(path.read_bytes().decode(errors="replace"), f"{name}: {path}")
          self.clean(printed.replace(str(self.root), ""), f"{name}: printed")
          data = json.loads((out / "report.json").read_text())
          self.assertEqual(data["run"]["reused"], reused)
          self.assertIn("[VIN]", data["results"][0]["id"])
          self.assertIn("[VIN]", data["builds"]["candidate"]["label"])
          if fake != ":":
            self.assertIn("no DBC for ", data["results"][0]["error"])
            self.assertIn("[VIN]", data["results"][0]["error"])
            log = next(p for p in paths if p.name == "worker.log" and "candidate" in p.parts)
            self.assertIn("[VIN]", log.read_text())
            self.assertIn("[VIN]", next(p for p in paths if p.name == "card.stderr.txt").read_text())

  def test_two_scenarios_that_differ_only_in_the_number_keep_apart(self):
    one, two = "stop_XXXXXXXXXXX000001", "stop_XXXXXXXXXXX000002"
    names = [run.directory_name(x) for x in (one, two, one.lower())]
    self.assertEqual(len(set(names)), 3)
    for name in names:
      self.assertRegex(name, r"^stop__VIN_-[0-9a-f]{8}$")
    self.assertEqual(run.directory_name("red-light.7"), "red-light.7")  # an id without one names its directory as before


class TestReuse(RunnerCase):
  """Outputs are reused only when everything they depend on is known and unchanged."""
  TREES = ()

  def setUp(self):
    super().setUp()
    for name in ("same", "same2"):
      make_checkout(self.root / name, **{".gitignore": "__pycache__/\n"})
      self.make_tree(self.root / name)
      git(self.root / name, "add", "-A")
      git(self.root / name, "commit", "-q", "-m", "environment")

  def reused(self, *extra, **kwargs):
    before = len(self.started())
    code, data = self.gate("same2", "--reuse", *extra, **kwargs)
    return code, data["run"]["reused"], len(self.started()) - before

  def test_unchanged_builds_are_reused_and_changed_ones_are_not(self):
    self.assertEqual(self.reused(), (0, 0, 4))           # nothing to reuse yet
    self.assertEqual(self.reused(), (0, 4, 0))           # everything unchanged
    (self.root / "same2" / "code.py").write_text("x = 2\n")
    self.assertEqual(self.reused(), (0, 2, 2))           # a tracked file of the candidate changed
    self.assertEqual(self.reused(), (0, 4, 0))
    (self.root / "same2" / "patch.py").write_text("y = 1\n")
    self.assertEqual(self.reused(), (0, 2, 2))           # a file git does not track appeared
    (self.root / "same2" / "patch.py").write_text("y = 2\n")
    self.assertEqual(self.reused(), (0, 2, 2))           # and changed
    git(self.root / "same2", "add", "-A")
    git(self.root / "same2", "commit", "-q", "-m", "patch")
    self.assertEqual(self.reused(), (0, 2, 2))           # a new commit
    self.assertEqual(self.reused(), (0, 4, 0))

  def test_a_changed_recording_is_replayed_again(self):
    self.assertEqual(self.reused(), (0, 0, 4))
    (self.root / "segment.bin").write_bytes(b"another recording, same path")
    self.assertEqual(self.reused(), (0, 0, 4))
    self.assertEqual(self.reused(), (0, 4, 0))
    recordings = run.Recordings()
    self.assertIsNone(recordings.identity("https://example.org/rlog.zst"))  # what a URL serves is not known here
    self.assertIsNone(recordings.identity(str(self.root / "missing.bin")))
    self.assertIsNone(run.reuse_key({"identity": "abc"}, {"segments": ["https://example.org/rlog.zst"]}, recordings))
    self.assertIsNotNone(run.reuse_key({"identity": "abc"}, {"segments": [str(self.root / "segment.bin")]}, recordings))
    self.assertIsNone(run.reuse_key({"identity": None}, {"segments": [str(self.root / "segment.bin")]}, recordings))

  def test_a_recording_is_read_again_by_every_run_in_one_interpreter(self):
    # nothing clears anything between these runs: the gate is called twice, as a program that imports it would
    segment = self.root / "segment.bin"
    first, second = run.Recordings(), run.Recordings()
    before = first.identity(str(segment))
    segment.write_bytes(b"another recording, same path and same length"[:9])
    self.assertEqual(len(segment.read_bytes()), 9)
    self.assertEqual(first.identity(str(segment)), before)       # one run sees one recording throughout
    self.assertNotEqual(second.identity(str(segment)), before)   # the next run reads it again
    segment.write_bytes(b"recording")
    self.assertEqual(self.reused(), (0, 0, 4))
    self.assertEqual(self.reused(), (0, 4, 0))
    segment.write_bytes(b"gnidrocer")
    self.assertEqual(self.reused(), (0, 0, 4))
    self.assertFalse(hasattr(run, "_segment_ids"))

  def test_signals_that_are_not_the_ones_written_are_not_reused(self):
    self.assertEqual(self.reused(), (0, 0, 4))
    signals = self.work("candidate") / "signals.npz"
    signals.write_bytes(signals.read_bytes() + b"\0")
    self.assertEqual(self.reused(), (0, 3, 1))
    self.work("candidate").joinpath("signals.npz").unlink()
    self.assertEqual(self.reused(), (0, 3, 1))
    meta = self.work("baseline") / "meta.json"
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "status": "error"}))
    self.assertEqual(self.reused(), (0, 3, 1))
    meta.write_text("{not json")
    self.assertEqual(self.reused(), (0, 3, 1))

  def test_a_killed_worker_is_not_reused_later(self):
    self.assertEqual(self.reused(), (0, 0, 4))
    code, data = self.gate("same2", "--only", "one", fake="kill:same2")
    self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))  # the candidate's replay of "one" died
    before = len(self.started())
    code, data = self.gate("same2", "--reuse")
    self.assertEqual((code, data["run"]["reused"], len(self.started()) - before), (0, 3, 1))

  def test_a_tree_git_does_not_know_is_never_reused(self):
    plain = self.root / "plain"
    self.make_tree(plain)  # not a checkout, inside whatever checkout the temporary directory happens to be in
    state = run.tree_state(plain)
    self.assertEqual((state["identity"], state["commit"]), (None, None))
    self.assertIn("not the top of a git checkout", state["identity_missing"])
    for _ in range(2):
      before = len(self.started())
      with contextlib.redirect_stdout(io.StringIO()):
        code = run.main(["--manifest", self.manifest("one"), "--baseline", str(self.root / "same"), "--candidate", str(plain),
                         "--out", str(self.root / "out"), "--reuse"])
      data = json.loads((self.root / "out" / "report.json").read_text())
      self.assertEqual(code, 0)
    self.assertEqual((data["run"]["reused"], len(self.started()) - before), (1, 1))
    self.assertIsNone(json.loads(self.work("candidate").joinpath("meta.json").read_text())["key"])
    self.assertTrue(any("candidate tree has no identity" in w for w in data["warnings"]))
    self.assertTrue(any("not a git checkout" in w for w in data["warnings"]))

  def test_the_identity_of_a_tree_covers_its_submodules(self):
    library = make_checkout(self.root / "library", **{"lib.py": "a = 1\n"})
    tree = self.root / "same"
    git(tree, "submodule", "add", "-q", str(library), "lib")
    git(tree, "commit", "-q", "-m", "submodule")
    clean = run.tree_state(tree)
    self.assertEqual((clean["dirty"], clean["identity_missing"]), (False, None))
    self.assertEqual(run.tree_state(tree)["identity"], clean["identity"])

    seen = {clean["identity"]}
    def changed(what):
      state = run.tree_state(tree)
      self.assertIsNotNone(state["identity"], what)
      self.assertNotIn(state["identity"], seen, what)
      self.assertTrue(state["dirty"], what)
      seen.add(state["identity"])

    (tree / "lib" / "lib.py").write_text("a = 2\n")
    changed("a tracked file inside the submodule")
    (tree / "lib" / "new.py").write_text("b = 1\n")
    changed("an untracked file inside the submodule")
    git(tree / "lib", "add", "-A")
    git(tree / "lib", "commit", "-q", "-m", "local")
    changed("another commit checked out in the submodule")
    (tree / "notes.txt").write_text("n\n")
    changed("an untracked file in the tree")

    # a clone whose submodule was never checked out is not a build git can describe
    clone = self.root / "clone"
    git(self.root, "clone", "-q", str(self.root / "same2"), str(clone))
    git(self.root / "same2", "submodule", "add", "-q", str(library), "lib")
    git(self.root / "same2", "commit", "-q", "-m", "submodule")
    git(clone, "pull", "-q")
    state = run.tree_state(clone)
    self.assertEqual((state["identity"], state["identity_missing"]), (None, "submodule lib is not checked out"))


class FakeGrant:
  def __init__(self):
    self.granted, self.blocked = False, False


class FakeCarState:
  """The port's car state as far as the permission goes. Each update is given what the port concludes in
  that cycle: "lost" takes the permission back and blocks it, "cancel" takes it back, "grant" gives it as the
  port does by itself, anything else leaves it."""
  angle = True

  def __init__(self):
    self.grant = FakeGrant()

  def update(self, vdm_adas_status, ret, can_parsers):
    if ret == "lost":
      self.grant.granted, self.grant.blocked = False, True
    elif ret == "cancel":
      self.grant.granted = False
    elif ret == "grant" and not self.grant.blocked:
      self.grant.granted = True
    return []


class FakePid:
  """The build's PID as far as the integral term goes: it integrates the error with its own gain and keeps
  the term inside its limits."""

  def __init__(self, k_i):
    self.k_i, self.i, self.f = k_i, 0.0, 0.0
    self.neg_limit, self.pos_limit = -100.0, 100.0

  def reset(self):
    self.i, self.f = 0.0, 0.0

  def update(self, error, feedforward):
    self.f = feedforward
    self.i = min(max(self.i + self.k_i * error, self.neg_limit), self.pos_limit)
    return self.i + self.f


class FakeLongControl:
  """The build's controller: off and stopping reset the PID, regulating runs it inside the limits of the cycle."""
  K_I = 1.0

  def __init__(self):
    self.pid = FakePid(self.K_I)
    self.long_control_state = "off"

  def update(self, active=True, should_stop=False, error=1.0, limits=(-100.0, 100.0)):
    self.pid.neg_limit, self.pid.pos_limit = limits
    self.long_control_state = "off" if not active else "stopping" if should_stop else "pid"
    if self.long_control_state != "pid":
      self.pid.reset()
      return 0.0
    return self.pid.update(error, 0.0)


class FakeControls:
  def __init__(self):
    self.sm = types.SimpleNamespace(logMonoTime={"selfdriveState": 0})


def fake_module(test, name, **attrs):
  module = types.ModuleType(name)
  for key, value in attrs.items():
    setattr(module, key, value)
  patcher = mock.patch.dict(sys.modules, {name: module})
  patcher.start()
  test.addCleanup(patcher.stop)


class WarmStartCase(unittest.TestCase):
  def setUp(self):
    self.decisions = []
    patcher = mock.patch.object(warm_start, "DECISIONS", self.decisions)
    patcher.start()
    self.addCleanup(patcher.stop)

  def said(self, hook):
    return [(d["applied"], d["why"]) for d in self.decisions if d["hook"] == hook]


class TestPermissionAtTheStart(WarmStartCase):
  """The permission is state from before the replay. It is given once, before the port's step on its first
  complete bus. What the port decides is never put back, whenever it decides it."""
  FRAMES = 25
  TOOK_BACK = warm_start.UNSETTLED_START + ": the port took it back before the car's messages were complete"

  START = 1_000_000_000  # the first replayed frame (ns); the port runs a cycle every 10 ms from there

  def samples(self, first=0, step=10, count=FRAMES + 1):
    """Log times of recorded samples that show the permission on: from first ms after the start, every step ms."""
    return [self.START + (first + step * i) * MS for i in range(count)]

  def port(self, base=FakeCarState, hook=True, same_build=False, shown=None, until=None):
    car_state = type("HarnessCarState", (base,), {})
    fake_module(self, "opendbc.car.rivian.harness_carstate", HarnessCarState=car_state)
    fake_module(self, "opendbc.car", Bus=types.SimpleNamespace(pt="pt"))
    if hook:
      # the worker looked at the recording for the port's first FRAMES cycles, and no further
      warm_start.lateral_permission({"frames": self.FRAMES, "same_build": same_build, "max_age": 50 * MS,
                                     "until": self.START + self.FRAMES * 10 * MS if until is None else until,
                                     "shown": self.samples() if shown is None else shown})
    return car_state()

  def reader(self, cycle, complete):
    """The port's reader in a cycle: whether it has filled, and the time of the newest message it took in."""
    return {"pt": types.SimpleNamespace(can_valid=complete, ts_nanos={"speed": {"v": self.START + cycle * 10 * MS}, "unseen": {"x": 0}, 1: {}})}

  def run_cycles(self, port, cycles):
    """cycles: (what the port concludes, whether its readers have filled). Returns granted after each. The
    first cycle reads the first replayed frame, the next one the frame 10 ms later, and so on."""
    return [port.update([], verdict, self.reader(i, complete)) or port.grant.granted for i, (verdict, complete) in enumerate(cycles)]

  def test_the_permission_is_given_only_on_what_the_recording_has_said_by_then(self):
    not_yet = warm_start.UNSETTLED_START + ": the recording had not said that steering assistance was on when the car's messages were complete"
    stale = warm_start.UNSETTLED_START + ": the recording's last word on steering assistance was not recent when the car's messages were complete"
    no_time = warm_start.UNSETTLED_START + ": the port of this build does not say what time its messages are from"
    late = self.samples(first=45, count=21)  # the recording's first sample is 45 ms in, and it is on from there to 250 ms
    cycles = [("keep", False)] * 2 + [("keep", True)] * 40  # the bus is complete 20 ms in
    for same_build in (False, True):
      with self.subTest(case="complete before the recording's first sample", same_build=same_build):
        self.decisions.clear()
        port = self.port(shown=late, same_build=same_build)
        # not at 20 ms on a sample from 45 ms, and not afterwards either, when the sample has come
        self.assertEqual(self.run_cycles(port, cycles), [False] * len(cycles))
        self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, not_yet)], [True]))
    # the same recording, and a bus that is complete after the sample: given, on that sample
    self.decisions.clear()
    port = self.port(shown=late)
    self.assertEqual(self.run_cycles(port, [("keep", False)] * 5 + [("keep", True)] * 3), [False] * 5 + [True] * 3)
    self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(True, "")], [False]))
    # exactly at the sample's time counts, one cycle before it does not
    for complete_at, given in ((1, True), (0, False)):
      with self.subTest(complete_at=complete_at):
        self.decisions.clear()
        port = self.port(shown=self.samples(first=10, count=self.FRAMES))
        seen = self.run_cycles(port, [("keep", i >= complete_at) for i in range(6)])
        self.assertEqual(seen, [False] * complete_at + [given] * (6 - complete_at))
        self.assertEqual(self.unsettled(), [not given])
    # a last word that is old by then is none: the samples stop 20 ms in and the bus is complete at 80 ms
    self.decisions.clear()
    port = self.port(shown=self.samples(first=0, count=3))
    self.assertEqual(self.run_cycles(port, [("keep", False)] * 8 + [("keep", True)] * 3), [False] * 11)
    self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, stale)], [True]))
    # a port whose reader does not say what time it is at cannot be held against the recording's times
    for times in (None, {}, {"speed": {"v": 0}}, {"speed": {"v": "now"}}, {"speed": {}}):
      parser = types.SimpleNamespace(can_valid=True, **({} if times is None else {"ts_nanos": times}))
      with self.subTest(parser=parser):
        self.decisions.clear()
        port = self.port()
        port.update([], "keep", {"pt": parser})
        self.assertFalse(port.grant.granted)
        self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, no_time)], [True]))

  def test_the_recording_is_read_to_a_time_and_cycles_that_come_late_do_not_stretch_it(self):
    # The recording shows the permission on through 250 ms, which is as far as the worker read it, and off at
    # 260 ms. The port's cycles come late or are dropped: by its count of cycles it is still early, by the time
    # of the messages it has read it is past what the recording was read for.
    late = warm_start.UNSETTLED_START + ": the car's messages were not complete while the recording still showed it"

    def cycles_at(times_ms, complete_from, verdicts=None):
      out = []
      for i, ms in enumerate(times_ms):
        reader = {"pt": types.SimpleNamespace(can_valid=i >= complete_from, ts_nanos={"speed": {"v": self.START + ms * MS}})}
        out.append(port.update([], (verdicts or {}).get(i, "keep"), reader) or port.grant.granted)
      return out

    delayed = [min(i * 10, 230) for i in range(23)] + [270, 280, 290]  # the 24th update carries messages from 270 ms
    for same_build in (False, True):
      with self.subTest(case="complete in update 24, at 270 ms", same_build=same_build):
        self.decisions.clear()
        port = self.port(same_build=same_build)
        self.assertEqual(cycles_at(delayed, 23, {1: "lost"} if same_build else None), [False] * len(delayed))
        self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, late)], [True]))
      with self.subTest(case="cycles dropped: complete in the fourth update, which is from 260 ms", same_build=same_build):
        self.decisions.clear()
        port = self.port(same_build=same_build)
        self.assertEqual(cycles_at([0, 10, 20, 260, 270], 3), [False] * 5)
        self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, late)], [True]))
      with self.subTest(case="never complete, and the messages run past the span after a few cycles", same_build=same_build):
        self.decisions.clear()
        port = self.port(same_build=same_build)
        self.assertEqual(cycles_at([0, 10, 251, 400], 99), [False] * 4)
        self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, late)], [True]))
    # the last moment the recording was read for counts, the nanosecond after it does not
    for at, given in ((250 * MS, True), (250 * MS + 1, False)):
      with self.subTest(at=at):
        self.decisions.clear()
        port = self.port()
        reader = {"pt": types.SimpleNamespace(can_valid=True, ts_nanos={"speed": {"v": self.START + at}})}
        port.update([], "keep", reader)
        self.assertEqual((port.grant.granted, self.unsettled()), (given, [not given]))
    # late by its messages and holding the permission by itself: its own doing, and left alone
    self.decisions.clear()
    port = self.port()
    self.assertEqual(cycles_at([0, 10, 270], 99, {0: "grant", 1: "grant", 2: "grant"}), [True] * 3)
    self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, "the port had the permission by itself")], [False]))
    # a hook that was not told how far the recording was read, or was told of samples from after that, gives nothing
    for value in ({"until": None}, {"until": "soon"}, {"until": self.START + 100 * MS}):
      with self.subTest(value=value):
        self.decisions.clear()
        fake_module(self, "opendbc.car.rivian.harness_carstate", HarnessCarState=type("HarnessCarState", (FakeCarState,), {}))
        fake_module(self, "opendbc.car", Bus=types.SimpleNamespace(pt="pt"))
        warm_start.lateral_permission({"frames": self.FRAMES, "same_build": True, "max_age": 50 * MS, "shown": self.samples(), **value})
        self.assertEqual(self.unsettled(), [True])
    self.decisions.clear()
    fake_module(self, "opendbc.car.rivian.harness_carstate", HarnessCarState=type("HarnessCarState", (FakeCarState,), {}))
    warm_start.lateral_permission({"frames": self.FRAMES, "same_build": True, "max_age": 50 * MS, "shown": self.samples()})
    self.assertEqual(self.unsettled(), [True])

  def test_nothing_is_restored_after_a_loss_without_the_recording_showing_it_then(self):
    # the build that made the recording took the permission back while filling. It gets it again only on a
    # sample of that moment; without one the replay is not started as recorded, whoever made the recording.
    took_back = [("keep", False), ("lost", False), ("keep", True), ("keep", True), ("keep", True)]
    port = self.port(same_build=True, shown=self.samples(first=45))
    self.assertEqual(self.run_cycles(port, took_back + [("keep", True)] * 30), [False] * 35)
    self.assertEqual(self.unsettled(), [True])
    self.assertTrue(port.grant.blocked)  # what the port did is left as it did it
    self.decisions.clear()
    port = self.port(same_build=True, shown=self.samples(first=0, count=1))  # one sample at the start, none near the decision
    self.assertEqual(self.run_cycles(port, [("lost", False)] + [("keep", False)] * 7 + [("keep", True)] * 3), [False] * 11)
    self.assertEqual(self.unsettled(), [True])

  def test_a_hook_that_was_not_told_what_the_recording_shows_gives_nothing(self):
    untold = warm_start.UNSETTLED_START + ": the gate did not say what the recording shows, and when"
    for value in (True, {"frames": self.FRAMES}, {"frames": self.FRAMES, "shown": [], "max_age": 50 * MS}, {"frames": self.FRAMES, "shown": self.samples()},
                  {"frames": self.FRAMES, "shown": self.samples(), "max_age": 0}, {"frames": 0, "shown": self.samples(), "max_age": 50 * MS},
                  {"frames": self.FRAMES, "shown": ["soon"], "max_age": 50 * MS}):
      with self.subTest(value=value):
        self.decisions.clear()
        car_state = type("HarnessCarState", (FakeCarState,), {})
        fake_module(self, "opendbc.car.rivian.harness_carstate", HarnessCarState=car_state)
        fake_module(self, "opendbc.car", Bus=types.SimpleNamespace(pt="pt"))
        warm_start.lateral_permission(value)
        port = car_state()
        self.assertEqual(self.run_cycles(port, [("keep", True)] * 3), [False] * 3)
        self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, untold)], [True]))

  def unsettled(self):
    return [bool(d.get("unsettled")) for d in self.decisions if d["hook"] == "lateral_permission"]

  def test_nothing_is_given_before_the_bus_is_complete(self):
    port = self.port()
    self.assertEqual((port.grant.granted, port.grant.blocked), (False, False))
    self.assertEqual(self.run_cycles(port, [("keep", False)] * 3 + [("keep", True)] * 3), [False] * 3 + [True] * 3)
    self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(True, "")], [False]))

  def test_what_the_port_took_back_while_filling_is_not_given_again(self):
    cases = {
      "taken back in the second frame, complete in the third": ([("keep", False), ("lost", False), ("keep", True), ("keep", True)], [False] * 4),
      "taken back in the first frame": ([("lost", False), ("keep", True), ("keep", True)], [False] * 3),
      "had by itself, then taken back": ([("grant", False), ("lost", False), ("keep", True), ("keep", True)], [True, False, False, False]),
      "had by itself, then cancelled": ([("grant", False), ("cancel", False), ("keep", False), ("keep", True)], [True, False, False, False]),
      "taken back, and complete only much later": ([("lost", False)] + [("keep", False)] * 10 + [("keep", True)] * 3, [False] * 14),
    }
    for name, (cycles, expected) in cases.items():
      with self.subTest(case=name):
        self.decisions.clear()
        port = self.port()
        self.assertEqual(self.run_cycles(port, cycles + [("keep", True)] * 150), expected + [False] * 150)
        # one decision, and it says that the replay did not start as recorded
        self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, self.TOOK_BACK)], [True]))

  def test_the_build_that_made_the_recording_took_it_back_on_half_a_bus_only(self):
    # the same code kept the permission on these frames with a complete bus: the recording shows it
    port = self.port(same_build=True)
    self.assertEqual(self.run_cycles(port, [("keep", False), ("lost", False), ("keep", True), ("keep", True)]), [False, False, True, True])
    self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(True, "")], [False]))
    # and what it then decides on the complete bus is its own: given before its step, taken back by its step
    self.decisions.clear()
    port = self.port(same_build=True)
    self.assertEqual(self.run_cycles(port, [("lost", False), ("lost", True), ("keep", True), ("keep", True)]), [False] * 4)
    self.assertTrue(port.grant.blocked)

  def test_a_revocation_on_a_complete_bus_stands(self):
    # the negative control: the port takes the permission back for a real reason, early in the replay
    for same_build in (False, True):
      for first_complete, revoked_at in ((0, 0), (2, 2), (2, 4), (0, 50)):
        with self.subTest(first_complete=first_complete, revoked_at=revoked_at, same_build=same_build):
          self.decisions.clear()
          port = self.port(same_build=same_build)
          cycles = [("lost" if i == revoked_at else "keep", i >= first_complete) for i in range(150)]
          seen = self.run_cycles(port, cycles)
          self.assertEqual(seen[:revoked_at], [False] * first_complete + [True] * (revoked_at - first_complete))
          self.assertEqual(seen[revoked_at:], [False] * (len(cycles) - revoked_at))
          self.assertTrue(port.grant.blocked)
          self.assertEqual(self.said("lateral_permission"), [(True, "")])

  def test_nothing_is_put_back_once_the_bus_was_complete(self):
    port = self.port()
    # complete, then messages drop out again and the port takes the permission back: its decision
    seen = self.run_cycles(port, [("keep", True), ("keep", False), ("lost", False), ("keep", False), ("keep", True), ("keep", True)])
    self.assertEqual(seen, [True, True, False, False, False, False])
    self.assertEqual(len(self.decisions), 1)

  def test_a_port_that_took_it_back_and_has_it_again_is_left_alone(self):
    # all of it was the port's own doing: there is nothing to give and nothing unsettled
    port = self.port()
    self.assertEqual(self.run_cycles(port, [("grant", False), ("cancel", False), ("grant", False), ("keep", True), ("keep", True)]),
                     [True, False, True, True, True])
    self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, "the port had the permission by itself")], [False]))

  def test_a_port_that_has_it_is_left_alone(self):
    port = self.port()
    self.assertEqual(self.run_cycles(port, [("grant", False), ("keep", True), ("cancel", True), ("keep", True)]), [True, True, False, False])
    self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, "the port had the permission by itself")], [False]))

  def test_without_it_the_port_never_has_the_permission(self):
    port = self.port(hook=False)
    self.assertEqual(self.run_cycles(port, [("lost", False), ("keep", True)]), [False, False])

  def test_a_bus_that_completes_too_late_or_never(self):
    late = warm_start.UNSETTLED_START + ": the car's messages were not complete while the recording still showed it"
    cases = (("never", [("keep", False)] * 200), ("after the frames the recording covers", [("keep", False)] * self.FRAMES + [("keep", True)] * 50))
    for name, cycles in cases:
      with self.subTest(case=name):
        self.decisions.clear()
        port = self.port(same_build=True)
        self.assertEqual(self.run_cycles(port, cycles), [False] * len(cycles))
        self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, late)], [True]))
    # complete in the last frame the recording covers: given
    self.decisions.clear()
    port = self.port()
    self.assertEqual(self.run_cycles(port, [("keep", False)] * (self.FRAMES - 1) + [("keep", True)]), [False] * (self.FRAMES - 1) + [True])
    # a port that has it by itself when the frames run out is not held to a bus it never got
    self.decisions.clear()
    port = self.port()
    self.run_cycles(port, [("grant", False)] * (self.FRAMES + 5))
    self.assertEqual((self.said("lateral_permission"), self.unsettled()), ([(False, "the port had the permission by itself")], [False]))

  def test_builds_it_does_not_fit_are_left_alone(self):
    port = self.port(base=type("Stock", (FakeCarState,), {"angle": False}))
    self.assertEqual(self.run_cycles(port, [("keep", True)]), [False])
    self.assertEqual(self.said("lateral_permission"), [(False, "this car has no angle harness")])
    self.decisions.clear()

    class Other:
      def __init__(self):
        self.grant = types.SimpleNamespace(allowed=False)

      def update(self, vdm_adas_status, ret, can_parsers):
        return []

    port = self.port(base=Other)
    port.update([], "keep", {"pt": types.SimpleNamespace(can_valid=False)})
    port.update([], "keep", {"pt": types.SimpleNamespace(can_valid=True)})
    self.assertEqual((vars(port.grant), self.said("lateral_permission")), ({"allowed": False}, [(False, "this build keeps the permission differently")]))
    self.decisions.clear()
    with mock.patch.object(warm_start.importlib, "import_module", side_effect=ImportError):
      warm_start.lateral_permission({"frames": self.FRAMES})
      warm_start.long_integrator({"i": 0.0, "at": 0, "until": 1, "trigger": "selfdriveState"})
      warm_start.steer_channel({"channel": "angle", "at": 0, "until": 1})
      self.assertFalse(warm_start.after_init("missing.module", "Missing", lambda _: None))
    self.assertEqual([d["applied"] for d in self.decisions], [False, False, False])


class TestWarmStart(WarmStartCase):
  def test_decisions_are_written_as_they_are_made(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "said.jsonl"
      with mock.patch.object(warm_start, "REPORT", [str(path)]):
        warm_start.tell("long_integrator", True)
        warm_start.tell("steer_channel", False, "hands are on the wheel")
      lines = [json.loads(line) for line in path.read_text().splitlines()]
      self.assertEqual(lines, [{"hook": "long_integrator", "applied": True, "why": ""},
                               {"hook": "steer_channel", "applied": False, "why": "hands are on the wheel"}])
      card: dict = {"steer_channel": {"channel": "angle"}}
      hooks = {"card": card, "controlsd": {"long_integrator": {}}}
      self.assertEqual(worker.hook_notes(hooks, path), (["warm start: long_integrator was applied once",
                                                         "warm start: steer_channel was not applied: hands are on the wheel"], []))
      # a start that is not the recorded one is said apart from the notes: it decides whether the scenario is judged
      card["lateral_permission"] = {"frames": 25}
      with mock.patch.object(warm_start, "REPORT", [str(path)]):
        warm_start.tell("lateral_permission", False, "taken back", unsettled=True)
      self.assertEqual(worker.hook_notes(hooks, path)[1], ["taken back"])

  def test_every_hook_has_to_have_said_how_it_ended(self):
    hooks = {"card": {"lateral_permission": {"frames": 25}, "steer_channel": {"channel": "angle"}}, "controlsd": {"long_integrator": {}}}
    said = {name: json.dumps({"hook": name, "applied": True, "why": ""}) + "\n" for name in ("lateral_permission", "steer_channel", "long_integrator")}
    whole = "".join(said.values())
    unknown = worker.NO_DECISION
    cases = {
      "every hook decided": (whole, []),
      "no report": (None, [unknown + "the start hooks left no report"]),
      "an empty report": ("", [unknown + f"{name} never reported whether it gave its state" for name in sorted(said)]),
      "the permission never decided": (said["steer_channel"] + said["long_integrator"],
                                       [unknown + "lateral_permission never reported whether it gave its state"]),
      "the integral term never decided": (said["lateral_permission"] + said["steer_channel"],
                                          [unknown + "long_integrator never reported whether it gave its state"]),
      "cut off in the middle of a line": (said["steer_channel"] + said["long_integrator"] + said["lateral_permission"][:25],
                                          [unknown + "a line of the start hooks' report cannot be read",
                                           unknown + "lateral_permission never reported whether it gave its state"]),
      "a line that is no decision": (whole + '{"hook": "lateral_permission"}\n', [unknown + "a line of the start hooks' report cannot be read"]),
      "a line of another hook": (whole + '{"hook": "other", "applied": true}\n', [unknown + "a line of the start hooks' report cannot be read"]),
      "applied that is not yes or no": (said["steer_channel"] + said["long_integrator"] + '{"hook": "lateral_permission", "applied": 1}\n',
                                        [unknown + "a line of the start hooks' report cannot be read",
                                         unknown + "lateral_permission never reported whether it gave its state"]),
      "two decisions of one hook": (whole + said["lateral_permission"], [unknown + "lateral_permission reported more than one decision"]),
    }
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "said.jsonl"
      for name, (text, expected) in cases.items():
        with self.subTest(case=name):
          path.unlink(missing_ok=True)
          if text is not None:
            path.write_text(text)
          self.assertEqual(worker.hook_notes(hooks, path)[1], expected)
    # and the scenario of such a replay is not judged
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    self.assertEqual(verdicts(sc, arrays, arrays, unsettled={"baseline": [unknown + "the start hooks left no report"], "candidate": []}), {"INVALID"})


MS = 1_000_000


class TestIntegralSeed(WarmStartCase):
  """The integral term is state from before the replay: it is given once, before the build's own step of one
  control cycle. What that step and every later one makes of it is the build's."""
  SEED = {"i": 5.0, "at": 30 * MS, "until": 36 * MS, "trigger": "selfdriveState"}

  def controller(self, k_i=1.0, seed=None, controls=True):
    control = type("LongControl", (FakeLongControl,), {"K_I": k_i})
    fake_module(self, "openpilot.selfdrive.controls.lib.longcontrol", LongControl=control,
                LongCtrlState=types.SimpleNamespace(off="off", pid="pid", stopping="stopping"))
    fake_module(self, "openpilot.selfdrive.controls.controlsd", **({"Controls": type("Controls", (FakeControls,), {})} if controls else {}))
    warm_start.long_integrator(seed or self.SEED)
    clock = sys.modules["openpilot.selfdrive.controls.controlsd"].Controls() if controls else None
    return control(), clock

  def drive(self, c, clock, cycles):
    """cycles: (trigger time in ms, keyword arguments of the step). Returns the term after each."""
    seen = []
    for t, kwargs in cycles:
      clock.sm.logMonoTime["selfdriveState"] = t * MS
      c.update(**kwargs)
      seen.append(c.pid.i)
    return seen

  def test_one_seed_before_the_step_of_the_recorded_cycle(self):
    c, clock = self.controller()
    seen = self.drive(c, clock, [(t, {}) for t in (10, 20, 30, 40, 50)])
    # its own term before; then the recorded one with this cycle's own step on top; its own steps from there
    self.assertEqual(seen, [1.0, 2.0, 6.0, 7.0, 8.0])
    self.assertEqual(self.said("long_integrator"), [(True, "")])

  def test_a_changed_gain_changes_what_follows_the_seed(self):
    outputs = {}
    for k_i in (1.0, 3.0):
      c, clock = self.controller(k_i=k_i)
      self.drive(c, clock, [(t, {}) for t in (10, 20)])
      clock.sm.logMonoTime["selfdriveState"] = 30 * MS
      outputs[k_i] = [c.update(error=0.5) for _ in range(3)]
    # the same seed, then each build's own gain from the very cycle it was given in
    self.assertEqual(outputs[1.0], [5.5, 6.0, 6.5])
    self.assertEqual(outputs[3.0], [6.5, 8.0, 9.5])

  def test_a_reset_the_build_makes_in_that_cycle_stands(self):
    # negative controls: in the cycle the seed is given, the build switches off, or stops
    for kwargs in ({"active": False}, {"should_stop": True}):
      with self.subTest(**kwargs):
        self.decisions.clear()
        c, clock = self.controller()
        seen = self.drive(c, clock, [(10, {}), (20, {}), (30, kwargs), (40, {}), (50, {})])
        # the term is zero after its reset, and what follows starts from zero, not from the recording
        self.assertEqual(seen, [1.0, 2.0, 0.0, 1.0, 2.0])

  def test_a_limit_the_build_applies_in_that_cycle_stands(self):
    c, clock = self.controller()
    seen = self.drive(c, clock, [(10, {}), (20, {}), (30, {"limits": (-100.0, 3.0)}), (40, {"limits": (-100.0, 3.0)})])
    # the build lowers its limit in the cycle of the seed: its step holds the term to it
    self.assertEqual(seen, [1.0, 2.0, 3.0, 3.0])
    self.assertEqual(self.said("long_integrator"), [(True, "")])

  def test_a_term_the_builds_limits_do_not_allow_is_refused(self):
    for limits in ((-100.0, 4.9), (5.1, 100.0)):
      with self.subTest(limits=limits):
        self.decisions.clear()
        c, clock = self.controller()
        seen = self.drive(c, clock, [(10, {"error": 0.0}), (20, {"error": 0.0, "limits": limits}), (30, {"error": 0.0, "limits": limits})])
        self.assertEqual(seen[-1], min(max(0.0, limits[0]), limits[1]))
        self.assertEqual(self.said("long_integrator"), [(False, "the recorded term is outside what this build's controller allows")])

  def test_a_controller_that_was_not_regulating_gets_no_seed_then_or_later(self):
    for kwargs in ({"active": False}, {"should_stop": True}):
      with self.subTest(**kwargs):
        self.decisions.clear()
        c, clock = self.controller()
        seen = self.drive(c, clock, [(10, {}), (20, kwargs), (30, {}), (32, {}), (34, {}), (40, {})])
        self.assertEqual(seen, [1.0, 0.0, 1.0, 2.0, 3.0, 4.0])
        self.assertEqual(self.said("long_integrator"), [(False, "the replayed controller was not regulating before the recorded moment")])
    # a controller in its very first cycle has no state to add to
    self.decisions.clear()
    c, clock = self.controller()
    self.assertEqual(self.drive(c, clock, [(30, {}), (35, {})]), [1.0, 2.0])
    self.assertEqual(self.said("long_integrator"), [(False, "the replayed controller was not regulating before the recorded moment")])

  def test_it_is_never_given_again(self):
    c, clock = self.controller()
    seen = self.drive(c, clock, [(10, {}), (30, {}), (40, {"active": False}), (50, {}), (30, {}), (35, {})])
    # regulating again after a reset starts from zero, also when the clock shows the seed's own moment again
    self.assertEqual(seen, [1.0, 6.0, 0.0, 1.0, 2.0, 3.0])
    self.assertEqual(self.said("long_integrator"), [(True, "")])

  def test_no_cycle_at_the_recorded_moment_means_no_seed(self):
    # triggers at uneven times: none falls in the span
    c, clock = self.controller()
    seen = self.drive(c, clock, [(10, {}), (29, {}), (37, {}), (38, {}), (50, {})])
    self.assertEqual(seen, [1.0, 2.0, 3.0, 4.0, 5.0])
    self.assertEqual(self.said("long_integrator"), [(False, "no control cycle was replayed at the recorded moment")])

  def test_the_first_cycle_in_the_span_takes_it_also_when_two_start_there(self):
    c, clock = self.controller()
    self.assertEqual(self.drive(c, clock, [(10, {}), (30, {}), (30, {}), (36, {})]), [1.0, 6.0, 7.0, 8.0])
    c, clock = self.controller()
    self.assertEqual(self.drive(c, clock, [(10, {}), (36, {}), (36, {})]), [1.0, 6.0, 7.0])

  def test_a_build_whose_cycle_time_cannot_be_read_gets_no_seed(self):
    c, _ = self.controller(controls=False)
    self.assertEqual([c.update() and c.pid.i for _ in range(3)], [1.0, 2.0, 3.0])
    self.assertEqual(self.said("long_integrator"), [(False, "this build does not say when a control cycle started")])
    # the time is there but not for this trigger: nothing is decided, nothing is set
    self.decisions.clear()
    c, clock = self.controller(seed={**self.SEED, "trigger": "another"})
    self.assertEqual(self.drive(c, clock, [(30, {}), (40, {})]), [1.0, 2.0])
    self.assertEqual(self.said("long_integrator"), [])

  def real(self, seed, k_i, cycles):
    """This tree's own controller with one seed. cycles: (trigger ms, active, limits). Returns (output, term)."""
    try:
      from openpilot.selfdrive.controls.lib import longcontrol
    except ImportError:
      self.skipTest("this tree's controller cannot be imported here")
    car = types.SimpleNamespace(brakePressed=False, cruiseState=types.SimpleNamespace(standstill=False), aEgo=0.0, vEgo=10.0)
    fake_module(self, "openpilot.selfdrive.controls.controlsd", Controls=type("Controls", (FakeControls,), {}))
    with mock.patch.object(longcontrol.LongControl, "update", longcontrol.LongControl.update):  # one process, one seed
      warm_start.long_integrator({**self.SEED, "i": seed})
      clock = sys.modules["openpilot.selfdrive.controls.controlsd"].Controls()
      tuning = types.SimpleNamespace(kiBP=[0.0], kiV=[k_i])
      c = longcontrol.LongControl(types.SimpleNamespace(longitudinalTuning=tuning, stopAccel=-0.5), types.SimpleNamespace(enableGasInterceptor=False))
      out = []
      for t, active, limits in cycles:
        clock.sm.logMonoTime["selfdriveState"] = t * MS
        out.append((round(float(c.update(active, car, 0.2, False, limits)), 5), round(float(c.pid.i), 5)))
    return out

  def test_on_the_controller_of_this_tree(self):
    wide = (-3.0, 2.0)
    outputs = {}
    for k_i in (0.5, 2.0):
      step = round(k_i * 0.01 * 0.2, 5)
      out = self.real(0.25, k_i, [(10, True, wide), (30, True, wide), (40, True, wide), (50, False, wide), (60, True, wide)])
      outputs[k_i] = out
      # the recorded term with this build's own step of that cycle on it, then one more of its steps
      self.assertEqual([i for _, i in out[1:3]], [round(0.25 + step, 5), round(0.25 + 2 * step, 5)])
      # switched off, it is zero, and regulating again it starts from zero
      self.assertEqual((out[3], out[4][1]), ((0.0, 0.0), step))
    self.assertNotEqual(outputs[0.5][2][0], outputs[2.0][2][0])
    self.assertEqual(self.said("long_integrator"), [(True, ""), (True, "")])

  def test_this_trees_controller_keeps_its_own_limit_and_reset(self):
    # negative controls on the real controller. The build may ask for at most 0.5: a recorded term above
    # that is refused, and the output stays the build's own
    out = self.real(0.9, 1.0, [(10, True, (-3.0, 0.5)), (30, True, (-3.0, 0.5)), (40, True, (-3.0, 0.5))])
    self.assertEqual([i for _, i in out], [0.002, 0.004, 0.006])
    self.assertEqual(self.said("long_integrator"), [(False, "the recorded term is outside what this build's controller allows")])
    # a term inside the limit is given, and the build's limit on the request holds in that very cycle
    self.decisions.clear()
    out = self.real(0.4, 1.0, [(10, True, (-3.0, 0.5)), (30, True, (-3.0, 0.5)), (40, True, (-3.0, 0.5))])
    self.assertEqual(self.said("long_integrator"), [(True, "")])
    self.assertEqual([o for o, _ in out[1:]], [0.5, 0.5])
    self.assertLessEqual(out[2][1], 0.5)
    # the build switches off in the cycle of the seed: its reset stands
    self.decisions.clear()
    out = self.real(0.4, 1.0, [(10, True, (-3.0, 2.0)), (30, False, (-3.0, 2.0)), (40, True, (-3.0, 2.0))])
    self.assertEqual((out[1], out[2][1]), ((0.0, 0.0), 0.002))


def message(which, t_ms, valid=True, **body):
  return types.SimpleNamespace(logMonoTime=int(t_ms * MS), valid=valid, which=lambda: which, **{which: types.SimpleNamespace(**body)})


class TestSeedEvidence(unittest.TestCase):
  """What the worker takes from the recording for the seed, and what it refuses."""
  BOUNDARY = 1000 * MS

  def recording(self, states, triggers=(970, 980, 990, 1000, 1010)):
    msgs = [message("selfdriveState", t) for t in triggers]
    msgs += [message("controlsState", t, **{"valid": True, "uiAccelCmd": 0.1, "longControlState": "pid", **body}) for t, body in states]
    return sorted(msgs, key=lambda m: m.logMonoTime)

  def seed(self, msgs, boundary=BOUNDARY, trigger="selfdriveState"):
    return worker.integral_seed(msgs, boundary, trigger)

  def test_the_state_before_the_last_cycle_that_starts_before_the_boundary(self):
    terms = {973: 0.3, 983: 0.4, 994: 0.5, 1000: 0.6, 1004: 0.7}
    msgs = self.recording([(t, {"uiAccelCmd": term}) for t, term in terms.items()])
    seed, why = self.seed(msgs)
    # the cycle started at 990 began from the state recorded at 983; the one after it is not before the boundary
    self.assertEqual((seed, why), ({"i": 0.4, "at": 990 * MS, "until": 1000 * MS - 1, "trigger": "selfdriveState"}, None))
    self.assertEqual(self.seed(msgs, boundary=1000 * MS + 1)[0]["i"], 0.5)

  def test_evidence_that_is_missing_stale_or_unfit_is_refused(self):
    cases = {
      "the recording has no controller state before the window": self.recording([(1004, {})]),
      "the last recorded controller state before the window is stale": self.recording([(935, {})], triggers=(930, 940)),
      "the last recorded controller state before the window belongs to no control cycle": self.recording([(965, {})], triggers=(960, 990)),
      "the recording marks its last controller state before the window as not valid": self.recording([(983, {"valid": False})]),
      "the recorded controller state does not carry the integral term": self.recording([(983, {"uiAccelCmd": "none"})]),
      "the recorded controller was not regulating before the window, so its integral term was at rest":
        self.recording([(983, {"longControlState": "stopping"})]),
      "the recorded integral term is not a number": self.recording([(983, {"uiAccelCmd": float("nan")})]),
    }
    for why, msgs in cases.items():
      with self.subTest(why=why):
        self.assertEqual(self.seed(msgs), (None, why))
    msgs = self.recording([(983, {})])
    self.assertEqual(self.seed(msgs, boundary=None), (None, "the replay has no run-in before what is judged"))
    self.assertEqual(self.seed(msgs, trigger=None), (None, "this build's replay engine does not say what starts a control cycle"))
    # a state with no cycle after it before the boundary
    self.assertEqual(self.seed(self.recording([(994, {})]))[1], "the last recorded controller state before the window belongs to no control cycle")
    # an earlier usable state does not stand in for a later one that is not
    self.assertIsNone(self.seed(self.recording([(973, {}), (983, {"longControlState": "off"})]))[0])
    self.assertIsNone(self.seed(self.recording([(973, {}), (983, {"valid": False})]))[0])


class TestWhoseSeed(RunnerCase):
  """The integral term in a recording is state of the build that made it. It is given only when every build
  compared is that build: never to another build, and never to one of two."""
  MADE_BY = "abc1234" + "0" * 33

  def test_only_the_build_that_made_the_recording_is_seeded(self):
    msgs = TestSeedEvidence().recording([(983, {"uiAccelCmd": 0.4})])
    job = {"window": [1.0, 5.0]}
    seed, why = worker.seed_for({**job, "own_recording": True}, msgs, "selfdriveState")
    self.assertEqual((seed["i"], why), (0.4, None))
    for other in ({**job, "own_recording": False}, job):
      self.assertEqual(worker.seed_for(other, msgs, "selfdriveState"),
                       (None, "the builds compared are not both the build that made the recording, so each keeps its own integral term"))

  def jobs(self, recorded_commit, commits, modified=(), unverified=()):
    """The jobs the runner writes for one scenario, per role."""
    path = self.root / "manifest.json"
    sc = {"id": "one", "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5]}
    path.write_text(json.dumps({"version": 1, "name": "t", "scenarios": [{**sc, **({"recorded_commit": recorded_commit} if recorded_commit else {})}]}))
    described, replayed, seen = run.describe_build, run.replay_in, {}

    def describe(spec, role):
      name = Path(spec.partition("=")[0]).name
      return {**described(spec, role), "commit": commits[name], "dirty": name in modified or commits[name] is None,
              "identity": None if name in unverified else f"tree {name}"}

    def spy(own, build, job, *args, **kwargs):
      seen[build["role"]] = (job["own_recording"], job["made_recording"])
      return replayed(own, build, job, *args, **kwargs)

    with (contextlib.redirect_stdout(io.StringIO()), mock.patch.object(run, "describe_build", describe), mock.patch.object(run, "replay_in", spy)):
      run.main(["--manifest", str(path), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                "--out", str(self.root / "out"), "--jobs", "2"])
    return seen

  def test_the_runner_says_whose_recording_it_is(self):
    other = "def5678" + "0" * 33
    no, both = (False, False), (True, True)
    cases = {
      "made by the baseline": (self.MADE_BY[:10], {"same": self.MADE_BY, "same2": other}, {"baseline": (False, True), "candidate": no}),
      "made by the candidate": (self.MADE_BY, {"same": other, "same2": self.MADE_BY}, {"baseline": no, "candidate": (False, True)}),
      "made by neither": ("1234567", {"same": self.MADE_BY, "same2": other}, {"baseline": no, "candidate": no}),
      "not said": (None, {"same": self.MADE_BY, "same2": other}, {"baseline": no, "candidate": no}),
      "one build against itself": (self.MADE_BY, {"same": self.MADE_BY, "same2": self.MADE_BY}, {"baseline": both, "candidate": both}),
      "one build against itself, by a prefix": (self.MADE_BY[:7], {"same": self.MADE_BY, "same2": self.MADE_BY}, {"baseline": both, "candidate": both}),
      "a prefix that fits two different builds": ("abc1234", {"same": self.MADE_BY, "same2": "abc1234" + "f" * 33},
                                                  {"baseline": both, "candidate": both}),
      "trees git does not know": (self.MADE_BY, {"same": None, "same2": None}, {"baseline": no, "candidate": no}),
    }
    for name, (recorded, commits, expected) in cases.items():
      with self.subTest(case=name):
        shutil.rmtree(self.root / "out", ignore_errors=True)
        self.assertEqual(self.jobs(recorded, commits), expected)

  def test_a_modified_tree_is_not_the_build_its_commit_names(self):
    # the recording's commit with changes on top: its state is not this tree's, whatever HEAD says
    same = {"same": self.MADE_BY, "same2": self.MADE_BY}
    for modified, expected in ((("same",), {"baseline": (False, False), "candidate": (False, True)}),
                               (("same2",), {"baseline": (False, True), "candidate": (False, False)}),
                               (("same", "same2"), {"baseline": (False, False), "candidate": (False, False)})):
      with self.subTest(modified=modified):
        shutil.rmtree(self.root / "out", ignore_errors=True)
        self.assertEqual(self.jobs(self.MADE_BY, same, modified), expected)
    modified = "its tree has changes that are not committed, or a submodule that is not at the commit it records"
    unverified = "its tree could not be verified against its commit (submodule dep is not checked out)"
    for build, expected in (({"commit": self.MADE_BY, "dirty": False, "identity": "abc"}, ""),
                            ({"commit": self.MADE_BY, "dirty": True, "identity": "abc"}, modified),
                            ({"commit": self.MADE_BY, "identity": "abc"}, modified), ({"commit": None, "dirty": False}, "its tree is not a git checkout"),
                            # a tree nobody could hold against its commit is not that commit, whatever else is said of it
                            ({"commit": self.MADE_BY, "dirty": False, "identity": None, "identity_missing": "submodule dep is not checked out"}, unverified),
                            ({"commit": self.MADE_BY, "dirty": False}, "its tree could not be verified against its commit (it has no identity)")):
      self.assertEqual(run.not_its_commit(build), expected)


class FakeWire:
  """Decodes every sendcan message of a test into one angle frame with the fields the message carries."""

  def columns(self):
    return {"angle": ["enable", "cmd", "ok", "msgValid"]}

  def decode(self, series, t, frames, valid=False):
    if frames is not None:
      series.add("angle", t, [frames["enable"], 3.0, frames["ok"], float(valid is True)])


class TestStartEvidence(unittest.TestCase):
  """What the recording is taken to show of the car port's state at the start: its first control cycles, valid
  messages and well-formed frames only."""

  def evidence(self, *msgs):
    return worker.start_evidence(sorted(msgs, key=lambda m: m.logMonoTime), 1000 * MS, FakeWire())

  def sent(self, t, enable=1.0, ok=1.0, valid=True):
    return types.SimpleNamespace(logMonoTime=int(t * MS), valid=valid, which=lambda: "sendcan", sendcan={"enable": enable, "ok": ok})

  def test_a_frame_in_a_message_marked_not_valid_starts_nothing(self):
    control = message("carControl", 1004, latActive=True)
    self.assertIsNotNone(self.evidence(control, self.sent(1012))[1])
    for valid in (False, None, 1, "yes"):
      with self.subTest(valid=valid):
        self.assertIsNone(self.evidence(control, self.sent(1012, valid=valid))[1])
    # the first sendcan message is the one that counts: a valid one after a not valid one does not make up for it
    self.assertIsNone(self.evidence(control, self.sent(1008, valid=False), self.sent(1012))[1])
    # and a message that does not say whether it is valid is not
    unsaid = self.sent(1012)
    del unsaid.valid
    self.assertIsNone(self.evidence(control, unsaid)[1])

  def test_steering_on_the_angle_channel_in_the_first_cycles(self):
    permission, steering, why = self.evidence(message("carControl", 1004, latActive=True), self.sent(1012))
    # with the end of the replay's first second, counted from its first frame in the recording's time
    self.assertEqual((permission, steering), (None, {"channel": "angle", "at": 1012 * MS, "until": 2000 * MS}))
    self.assertEqual(steering["until"] - 1000 * MS, warm_start.START_UP_NS)
    self.assertIn("does not say", why)

  def test_what_is_not_evidence_of_the_start(self):
    on = message("carControl", 1004, latActive=True)
    cases = {
      "a frame from later in the drive": (on, self.sent(1900)),
      "a frame just past the first cycles": (on, self.sent(1051)),
      "steering asked for only later": (message("carControl", 1060, latActive=True), self.sent(1012)),
      "a frame with a wrong checksum": (on, self.sent(1012, ok=0.0)),
      "a frame with the channel off": (on, self.sent(1012, enable=0.0)),
      "a reserved value in the enable field": (on, self.sent(1012, enable=-1.0)),
      "steering not asked for": (message("carControl", 1004, latActive=False), self.sent(1012)),
      "a request the recording marks not valid": (message("carControl", 1004, valid=False, latActive=True), self.sent(1012)),
      "a frame from before the first replayed one": (on, self.sent(990)),
      "no frame": (on,),
      "no request": (self.sent(1012),),
    }
    for name, msgs in cases.items():
      with self.subTest(case=name):
        self.assertEqual(self.evidence(*msgs)[:2], (None, None))
    # the first frame decides: a later one that is on does not replace a first one that is not
    self.assertIsNone(self.evidence(on, self.sent(1012, ok=0.0), self.sent(1022))[1])

  def test_the_request_and_the_frame_are_of_one_cycle(self):
    def control(t, on=True, valid=True):
      return message("carControl", t, valid=valid, latActive=on)
    seed = {"channel": "angle", "at": 1044 * MS, "until": 2000 * MS}
    refused = {
      "asked for, withdrawn, and a frame cycles later": (control(1004), control(1014, on=False), self.sent(1044)),
      "withdrawn in the cycle before the frame": (control(1004), control(1014), control(1024), control(1034, on=False), self.sent(1044)),
      "withdrawn and asked for again before the frame": (control(1004), control(1014, on=False), control(1024), control(1034), self.sent(1044)),
      "a request not valid in between": (control(1004), control(1014, valid=False), control(1024), control(1034), self.sent(1044)),
      "a frame cycles after the only request": (control(1004), self.sent(1044)),
      "a frame just more than two cycles after the last request": (control(1004), control(1014), control(1023), self.sent(1044)),
      "not asked for at first, then asked for": (control(1004, on=False), control(1034), self.sent(1044)),
      "the request only after the frame": (control(1045), self.sent(1044)),
    }
    for name, msgs in refused.items():
      with self.subTest(case=name):
        self.assertIsNone(self.evidence(*msgs)[1])
    taken = {
      "asked for in every cycle up to the frame": (control(1004), control(1014), control(1024), control(1034), self.sent(1044)),
      "the last request two cycles before the frame": (control(1004), control(1014), control(1024), self.sent(1044)),
      "the request in the frame's own instant": (control(1044), self.sent(1044)),
      # what comes after the frame is the drive, not the start: the port decides that for itself
      "withdrawn after the frame": (control(1034), self.sent(1044), control(1046, on=False)),
    }
    for name, msgs in taken.items():
      with self.subTest(case=name):
        self.assertEqual(self.evidence(*msgs)[1], seed)
    # Two control cycles: requests and frames both come every 10 ms, a frame a few ms after its request. To the
    # nanosecond: a frame exactly 20 ms after the last request is of it, one nanosecond more is not.
    self.assertEqual(worker.STEER_SEED_CYCLE_S, 0.02)
    for late, taken_then in ((0, True), (1, False), (-1, True)):
      frame = self.sent(1044)
      frame.logMonoTime += late
      got = self.evidence(control(1004), control(1014), control(1024), frame)[1]
      self.assertEqual(got, {**seed, "at": 1044 * MS + late} if taken_then else None)
    # and the frame is never before its request, by however little
    early = self.sent(1044)
    early.logMonoTime -= 1
    self.assertIsNone(self.evidence(control(1044), early)[1])

  def test_the_permission_is_taken_only_from_what_holds_through_the_whole_start(self):
    def mads(t, enabled, valid=True):
      return message("selfdriveStateSP", t, valid=valid, mads=types.SimpleNamespace(enabled=enabled))

    def through(values, start=1010, step=10):
      return [mads(start + step * i, on) for i, on in enumerate(values)]

    on = through([True] * 24)  # +10 ms to +240 ms
    # the samples that show it, each with its time: the port is given the permission only on those it has reached
    self.assertEqual(self.evidence(*on)[::2], ([(1010 + 10 * i) * MS for i in range(24)], None))
    # what comes after the span is the drive, not the start
    self.assertTrue(self.evidence(*on, mads(1300, False))[0])
    cases = {
      "off at +10 ms and on at +200 ms": ([mads(1010, False), mads(1200, True)], "does not say throughout"),
      "off at first, then on for the rest": (through([False] + [True] * 23), "switched on or off"),
      "on at +10 ms and off at +50 ms": (through([True] * 4 + [False] * 20), "switched on or off"),
      "one frame off in the middle": (through([True] * 12 + [False] + [True] * 11), "switched on or off"),
      "off in the last frame of the span": (through([True] * 23 + [False]), "switched on or off"),
      "off throughout": (through([False] * 24), "off at the start"),
      "one frame the recording marks not valid": ([*on[:5], mads(1060, True, valid=False), *on[6:]], "not valid"),
      "on at +10 ms and at +200 ms, nothing between": ([mads(1010, True), mads(1200, True)], "does not say throughout"),
      "on, but only from +100 ms": (through([True] * 15, start=1100), "does not say throughout"),
      "on, but only up to +100 ms": (through([True] * 10), "does not say throughout"),
      "switched on later in the drive": ([mads(1300, True)], "does not say throughout"),
      "on before the first replayed frame only": ([mads(900, True), mads(990, True)], "does not say throughout"),
      "nothing": ([], "does not say throughout"),
    }
    for name, (msgs, why) in cases.items():
      with self.subTest(case=name):
        permission, _, said = self.evidence(*msgs)
        self.assertIsNone(permission)
        self.assertIn(why, said)
    # a sample that cannot be read is no evidence either
    broken = types.SimpleNamespace(logMonoTime=1060 * MS, valid=True, which=lambda: "selfdriveStateSP", selfdriveStateSP=types.SimpleNamespace())
    self.assertIn("not valid", self.evidence(*on[:5], broken, *on[6:])[2])


def rack(eac=2, error=0, hands=0, pressed=False, valid=True, toi_fault=False):
  out = types.SimpleNamespace(steeringPressed=pressed, canValid=valid)
  return types.SimpleNamespace(eac_status=eac, eac_error_code=error, hands_on_level=hands, toi_fault=toi_fault, out=out)


class FakeController:
  """The port's own rule for the channel, as far as starting goes: a fresh engagement takes the angle channel
  only when the rack reports it free (1). A rack already steering on it (2) is not free."""
  angle_supported = True

  def __init__(self):
    self.lat_active_last, self.torque_active, self.hands_on = False, False, False

  def update(self, CS, lat_active, actuators=None, now_nanos=0, angle_paused=False):
    ready = CS.eac_status == 1 and CS.eac_error_code == 0
    if not lat_active:
      self.torque_active = False
    elif angle_paused or (self.hands_on and CS.out.steeringPressed):
      self.torque_active = True
    elif not self.lat_active_last and not ready:
      self.torque_active = True
    self.lat_active_last = lat_active
    return "torque" if self.torque_active else "angle" if lat_active else "off"


class TestSteerChannelStart(WarmStartCase):
  """A port started in the middle of a drive that was steering on the angle channel."""
  AT = 5_000_000_000

  UNTIL = AT + 990_000_000  # the replay began 10 ms before the recorded frame, and its first second ends here

  def port(self, hook=True, base=FakeController, seed=None):
    controller = type("ExternalController", (base,), {})
    fake_module(self, "opendbc.car.rivian.ext_controller", ExternalController=controller)
    if hook:
      warm_start.steer_channel({"channel": "angle", "at": self.AT, "until": self.UNTIL} if seed is None else seed)
    return controller()

  def run_frames(self, c, frames, now=AT):
    """frames: (steering wanted, car state[, paused]). Returns the channel after each."""
    return [c.update(frame[1], frame[0], None, now, *frame[2:]) for frame in frames]

  def test_without_it_the_port_takes_torque_and_stays_there(self):
    c = self.port(hook=False)
    self.assertEqual(self.run_frames(c, [(False, rack())] + [(True, rack())] * 3), ["off", "torque", "torque", "torque"])

  def test_once_the_rack_is_seen_steering_on_angle_the_port_goes_on_with_it(self):
    c = self.port()
    self.assertEqual(self.run_frames(c, [(False, rack(eac=0))] * 2 + [(True, rack())] * 3), ["off", "off", "angle", "angle", "angle"])
    self.assertEqual(self.said("steer_channel"), [(True, "")])

  def test_it_waits_while_the_cars_messages_are_not_read_yet(self):
    c = self.port()
    frames = [(False, rack(eac=0))] + [(True, rack(eac=0))] * 2 + [(True, rack(valid=False))] + [(True, rack())] * 2
    # the port's own choice until the rack's state is there, then the channel the rack is on
    self.assertEqual(self.run_frames(c, frames), ["off", "torque", "torque", "torque", "angle", "angle"])
    self.assertEqual(self.said("steer_channel"), [(True, "")])

  def test_not_before_the_recording_shows_it(self):
    c = self.port()
    early = self.run_frames(c, [(True, rack())] * 2, now=self.AT - 1)
    self.assertEqual((early, self.said("steer_channel")), (["torque", "torque"], []))
    self.assertEqual(self.run_frames(c, [(True, rack())] * 2), ["angle", "angle"])
    self.assertEqual(self.said("steer_channel"), [(True, "")])
    # a port that does not run on the recording's time cannot be told when that is
    for now in (None, 12.5, self.AT + 3600 * 10**9):
      with self.subTest(now=now):
        self.decisions.clear()
        c = self.port()
        self.assertEqual(self.run_frames(c, [(True, rack())] * 2, now=now), ["torque", "torque"])
        self.assertEqual(self.said("steer_channel"), [(False, "the port of this build does not run on the recording's time")])

  def test_faults_hands_override_and_pause_end_it_for_good(self):
    cases = {
      "the rack reported a fault": [(True, rack(error=12))],
      "the rack reported a fault ": [(True, rack(toi_fault=True))],
      "hands are on the wheel": [(True, rack(hands=2))],
      "hands are on the wheel ": [(True, rack(pressed=True))],
      "the angle channel was paused": [(True, rack(), True)],
    }
    for why, first in cases.items():
      with self.subTest(why=why):
        self.decisions.clear()
        c = self.port()
        # a clean state right after changes nothing: the port keeps what its own rule chose
        self.assertEqual(self.run_frames(c, [(False, rack())] + first + [(True, rack())] * 3)[-3:], ["torque"] * 3)
        self.assertEqual(self.said("steer_channel"), [(False, why.strip())])
    self.decisions.clear()
    c = self.port()
    c.hands_on = True
    self.assertEqual(self.run_frames(c, [(True, rack())] * 2), ["torque", "torque"])
    self.assertEqual(self.said("steer_channel"), [(False, "hands are on the wheel")])

  def test_a_fault_or_a_pause_while_steering_is_not_asked_for_ends_it_too(self):
    # negative controls: the rack faults, or the port pauses the channel, in an idle cycle before steering comes on
    cases = {
      "the rack reported a fault": (False, rack(error=12)),
      "the rack reported a fault ": (False, rack(toi_fault=True)),
      "the angle channel was paused": (False, rack(), True),
    }
    for why, idle in cases.items():
      with self.subTest(why=why):
        self.decisions.clear()
        c = self.port()
        self.assertEqual(self.run_frames(c, [(False, rack()), idle, (False, rack())] + [(True, rack())] * 3)[-3:], ["torque"] * 3)
        self.assertEqual(self.said("steer_channel"), [(False, why.strip())])

  def test_steering_switched_off_while_waiting_ends_it(self):
    c = self.port()
    frames = [(True, rack(eac=0)), (False, rack(eac=0)), (True, rack()), (True, rack())]
    self.assertEqual(self.run_frames(c, frames), ["torque", "off", "torque", "torque"])
    self.assertEqual(self.said("steer_channel"), [(False, "steering was switched off")])

  def test_it_is_never_applied_a_second_time(self):
    c = self.port()
    frames = [(True, rack()), (True, rack()), (False, rack()), (True, rack()), (True, rack())]
    # after it, switching off and on again is the port's own fresh engagement
    self.assertEqual(self.run_frames(c, frames), ["angle", "angle", "off", "torque", "torque"])
    self.assertEqual(self.said("steer_channel"), [(True, "")])

  def test_only_in_the_first_second(self):
    c = self.port()
    frames = [(False, rack())] * warm_start.START_UP_FRAMES + [(True, rack())] * 2
    self.assertEqual(self.run_frames(c, frames)[-2:], ["torque", "torque"])
    self.assertEqual(self.said("steer_channel"), [(False, "the rack was not seen steering on the angle channel in the first second")])
    # the last frame of that second still counts
    self.decisions.clear()
    c = self.port()
    frames = [(False, rack())] * (warm_start.START_UP_FRAMES - 1) + [(True, rack())] * 2
    self.assertEqual(self.run_frames(c, frames)[-2:], ["angle", "angle"])

  def test_the_first_second_is_the_recordings_and_not_a_number_of_cycles(self):
    # A port whose cycles come slowly, or that skips some, has run few of them when the second is over. The
    # recorded moment is long past then: what the rack shows now is not what the recording showed at the start.
    late = "the rack was not seen steering on the angle channel in the first second"
    for step_ms, cycles in ((30, 80), (100, 20), (500, 4), (2400, 2)):
      with self.subTest(step_ms=step_ms):
        c = self.port()
        times = [self.AT + i * step_ms * 1_000_000 for i in range(cycles)]
        self.assertLess(cycles, warm_start.START_UP_FRAMES)
        # steering is not wanted while the second runs out, and wanted in the last cycle, after it
        channels = [c.update(rack(), i == cycles - 1, None, now) for i, now in enumerate(times)]
        self.assertGreater(times[-1], self.UNTIL)
        self.assertEqual((channels[-1], self.said("steer_channel")), ("torque", [(False, late)]))
        self.decisions.clear()
    # to the nanosecond: at the end of the second it is given, one past it is not
    for now, expected in ((self.UNTIL, ("angle", [(True, "")])), (self.UNTIL + 1, ("torque", [(False, late)]))):
      with self.subTest(now=now - self.UNTIL):
        c = self.port()
        self.assertEqual((c.update(rack(), True, None, now), self.said("steer_channel")), expected)
        self.decisions.clear()
    # slow cycles inside the second are cycles like any other
    c = self.port()
    self.assertEqual([c.update(rack(), i == 3, None, self.AT + i * 300_000_000) for i in range(4)][-1], "angle")
    self.assertEqual(self.said("steer_channel"), [(True, "")])
    self.decisions.clear()
    # and the number of cycles still ends it where the time has not: 101 cycles at one moment
    c = self.port()
    frames = [(False, rack())] * warm_start.START_UP_FRAMES + [(True, rack())]
    self.assertEqual((self.run_frames(c, frames)[-1], self.said("steer_channel")), ("torque", [(False, late)]))

  def test_a_seed_that_does_not_say_by_when_is_not_used(self):
    said = [(False, "the worker did not say by when the rack has to be seen steering")]
    for name, seed in {"no end": {"channel": "angle", "at": self.AT}, "an end before the recorded frame": {"at": self.AT, "until": self.AT - 1},
                       "an end more than a second after it": {"at": self.AT, "until": self.AT + warm_start.START_UP_NS + 1},
                       "an end that is no time": {"at": self.AT, "until": "soon"},
                       "an end that is no whole number": {"at": self.AT, "until": float(self.UNTIL)},
                       "a moment that is no whole number": {"at": float(self.AT), "until": self.UNTIL}, "yes for an end": {"at": 0, "until": True},
                       "nothing for an end": {"at": self.AT, "until": None}}.items():
      with self.subTest(case=name):
        c = self.port(seed=seed)
        # the port is left to itself: it takes the torque channel, as it would without the hook
        self.assertEqual(self.run_frames(c, [(True, rack())] * 2), ["torque", "torque"])
        self.assertEqual(self.said("steer_channel"), said)
        self.decisions.clear()
    # the longest it may be, and the shortest
    for seed in ({"at": self.AT, "until": self.AT + warm_start.START_UP_NS}, {"at": self.AT, "until": self.AT}):
      c = self.port(seed=seed)
      self.assertEqual((self.run_frames(c, [(True, rack())]), self.said("steer_channel")), (["angle"], [(True, "")]))
      self.decisions.clear()

  def test_a_port_that_would_not_start_an_angle_request_there_is_left_alone(self):
    c = self.port(base=type("Outside", (FakeController,), {"_angle_can_start": lambda self, CS: False}))
    self.assertEqual(self.run_frames(c, [(True, rack())] * 2), ["torque", "torque"])
    self.assertEqual(self.said("steer_channel"), [(False, "the wheel is where an angle request cannot start")])

  def test_a_build_that_keeps_this_state_differently_is_left_alone(self):
    class Other:
      def update(self, CS, lat_active, *args):
        return "its own"

    c = self.port(base=Other)
    self.assertEqual(self.run_frames(c, [(True, rack())] * 2), ["its own", "its own"])
    self.assertEqual(self.said("steer_channel"), [(False, "the steering controller of this build keeps its state differently")])
    self.decisions.clear()
    c = self.port(base=type("Blind", (FakeController,), {"update": Other.update}))
    self.assertEqual(self.run_frames(c, [(True, types.SimpleNamespace())] * 2), ["its own", "its own"])
    self.assertEqual(self.said("steer_channel"), [(False, "the car state of this build does not say what the rack is doing")])


  def test_hands_or_an_override_in_any_cycle_before_it_end_it(self):
    # while steering is not asked for, and before the recorded moment, as much as in the deciding cycle
    cases = {
      "hands while steering is not asked for": [(False, rack()), (False, rack(hands=2)), (False, rack())] + [(True, rack())] * 2,
      "an override while steering is not asked for": [(False, rack()), (False, rack(pressed=True)), (False, rack())] + [(True, rack())] * 2,
      "hands in the very first cycle": [(False, rack(hands=3))] + [(True, rack())] * 2,
    }
    for name, frames in cases.items():
      with self.subTest(case=name):
        self.decisions.clear()
        c = self.port()
        self.assertNotIn("angle", self.run_frames(c, frames))
        self.assertEqual(self.said("steer_channel"), [(False, "hands are on the wheel")])
    for name, early in (("hands", rack(hands=2)), ("an override", rack(pressed=True))):
      with self.subTest(case=f"{name} before the recorded moment"):
        self.decisions.clear()
        c = self.port()
        seen = self.run_frames(c, [(True, early)], now=self.AT - 1) + self.run_frames(c, [(True, rack())] * 3)
        self.assertNotIn("angle", seen)
        self.assertEqual(self.said("steer_channel"), [(False, "hands are on the wheel")])
    # the port's own memory of hands counts the same way
    self.decisions.clear()
    c = self.port()
    c.hands_on = True
    self.run_frames(c, [(False, rack())])
    c.hands_on = False
    self.assertNotIn("angle", self.run_frames(c, [(True, rack())] * 2))
    # a light touch the rack does not count as hands is none
    self.decisions.clear()
    c = self.port()
    self.assertEqual(self.run_frames(c, [(False, rack(hands=1))] + [(True, rack())] * 2), ["off", "angle", "angle"])

class MiniContainer:
  """Steps the way the replay engine's does: what a cycle published is handed out when the same process is
  next started, stamped with the time of the inputs of the cycle that made it."""
  work: dict = {}

  def __init__(self, name, pubs, trigger, processing_ms):
    self.name, self.pubs, self.trigger, self.processing = name, pubs, trigger, int(processing_ms * MS)
    self.msg_queue, self.published = [], []
    self.last_input_log_mono_time, self.cnt = -1, 0

  def get_output_msgs(self, start_time):
    out = [types.SimpleNamespace(logMonoTime=start_time + self.processing, which=lambda w=which: w, body=body) for which, body in self.published]
    self.published = []
    return out

  def run_step(self, msg, frs):
    self.msg_queue.append(msg)
    if msg.which() != self.trigger:
      return []
    out = self.get_output_msgs(self.last_input_log_mono_time)
    self.last_input_log_mono_time = max([self.last_input_log_mono_time] + [m.logMonoTime for m in self.msg_queue])
    self.published.extend(self.work[self.name](self.msg_queue))
    self.msg_queue = []
    self.cnt += 1
    return out


def mini_replay(containers, external):
  """The engine's loop: recorded messages and the processes' own, each handed on in time order."""
  import heapq
  external = sorted(external, key=lambda m: m.logMonoTime)
  internal, heap, log = [], [], []
  pubs = {pub for c in containers for pub in c.pubs}
  while external or (heap and not all(len(c.msg_queue) == 0 for c in containers)):
    if not heap or (external and external[0].logMonoTime < heap[0][0]):
      msg = external.pop(0)
    else:
      msg = internal[heapq.heappop(heap)[1]]
    for c in containers:
      if msg.which() in c.pubs:
        out = c.run_step(msg, None)
        for m in out:
          if m.which() in pubs:
            internal.append(m)
            heapq.heappush(heap, (m.logMonoTime, len(internal) - 1))
        log.extend(out)
  for c in containers:
    log.extend(c.get_output_msgs(c.last_input_log_mono_time))
  return log


class TestOutputsWithTheirCycle(unittest.TestCase):
  """A producer that runs once per camera frame and a consumer that runs more often and uses its results."""

  def replay(self, frames, ticks, collected=True, processing_ms=1):
    used = []

    def plan(queue):
      return [("plan", {"of": queue[-1].logMonoTime})]

    def control(queue):
      plans = [m for m in queue if m.which() == "plan"]
      if plans:
        self.latest = plans[-1]
      used.append((queue[-1].logMonoTime, getattr(self, "latest", None)))
      return [("control", {"at": queue[-1].logMonoTime})]

    self.latest = None
    container = type("ProcessContainer", (MiniContainer,), {"work": {"planner": plan, "controls": control}})
    engine = types.SimpleNamespace(ProcessContainer=container)
    containers = [container("planner", ["frame"], "frame", processing_ms), container("controls", ["tick", "plan"], "tick", 1)]
    external = [types.SimpleNamespace(logMonoTime=int(t * MS), which=lambda w=w: w) for w, times in (("frame", frames), ("tick", ticks)) for t in times]
    if not collected:
      return mini_replay(containers, external), used, None
    with worker.outputs_with_their_cycle(engine) as counts:
      log = mini_replay(containers, external)
    self.assertIs(container.run_step, MiniContainer.run_step)
    return log, used, counts

  def check(self, frames, ticks, processing_ms=1):
    log, used, counts = self.replay(frames, ticks, processing_ms=processing_ms)
    stamps = sorted(int(f * MS) + int(processing_ms * MS) for f in frames)
    for at, plan in used:
      eligible = [s for s in stamps if s <= at]
      with self.subTest(at=at):
        # the newest result made by then, never one from after the message that started the cycle
        self.assertEqual(plan.logMonoTime if plan else None, eligible[-1] if eligible else None)
    # every result once: none lost, the last cycle's included, none twice
    plans = [m.body["of"] for m in log if m.which() == "plan"]
    self.assertEqual(sorted(plans), sorted(int(f * MS) for f in frames))
    controls = [m.body["at"] for m in log if m.which() == "control"]
    self.assertEqual(sorted(controls), sorted(int(t * MS) for t in ticks))
    self.assertEqual((counts["cycles"], counts["late"]), (len(frames) + len(ticks), 0))
    return log, used

  def test_the_engines_own_way_hands_results_on_a_cycle_late(self):
    _, used, _ = self.replay([0, 50, 100, 150], [10, 20, 60, 70, 110, 160], collected=False)
    self.assertEqual([plan.body["of"] // MS if plan else None for _, plan in used], [None, None, 0, 0, 50, 100])

  def test_each_cycle_gets_the_newest_result_made_by_then(self):
    _, used = self.check([0, 50, 100, 150], [10, 20, 60, 70, 110, 160])
    self.assertEqual([plan.body["of"] // MS for _, plan in used], [0, 0, 50, 50, 100, 150])

  def test_uneven_and_equal_times(self):
    # a result stamped exactly when a cycle starts is there for it; one stamped after is not
    self.check([0, 50, 100], [1, 51, 51, 100, 100.5, 101], processing_ms=1)
    self.check([0, 7, 8, 90, 91, 300], [0, 3, 8, 9, 9, 88, 92, 250, 301, 302], processing_ms=1)
    self.check([0, 50], [0, 20, 49, 50, 69, 70, 71], processing_ms=20)
    # two frames at the same time, and a consumer that never runs after the last result
    self.check([0, 50, 50, 100], [10, 60, 90])
    self.check([10, 20], [])

  def test_what_only_turns_up_at_the_next_start_is_counted(self):
    class Slow(MiniContainer):
      """Publishes after its cycle has ended, as a process with a thread of its own could."""

      def get_output_msgs(self, start_time):
        if self.cnt and not getattr(self, "asked", False):
          self.asked = True
          return []
        self.asked = False
        return super().get_output_msgs(start_time)

    container = type("ProcessContainer", (Slow,), {"work": {"planner": lambda queue: [("plan", {})]}})
    with worker.outputs_with_their_cycle(types.SimpleNamespace(ProcessContainer=container)) as counts:
      mini_replay([container("planner", ["frame"], "frame", 1)], [types.SimpleNamespace(logMonoTime=t * MS, which=lambda: "frame") for t in (0, 50, 100)])
    self.assertEqual((counts["cycles"], counts["late"]), (3, 2))

  def test_an_engine_that_steps_differently_is_not_replayed(self):
    for engine in (types.SimpleNamespace(), types.SimpleNamespace(ProcessContainer=type("ProcessContainer", (), {"run_step": lambda self, msg, frs: []}))):
      with self.assertRaisesRegex(RuntimeError, "does not step its processes"):
        with worker.outputs_with_their_cycle(engine):
          pass


class TestHeldRequest(unittest.TestCase):
  """A wire signal whose last frame is from before the window. The metrics hold a signal's last frame, so a
  request that was on there would count as in force for the whole window without one frame measured in it."""

  def without_frames_in_the_window(self, arrays, prefixes, name="accel", before=9.0):
    out = copy(arrays)
    for prefix in prefixes:
      keep = out[f"{prefix}/wire/{name}/t"] < before
      for key in [k for k in out if k.startswith(f"{prefix}/wire/{name}/")]:
        out[key] = out[key][keep]
    return out

  def test_a_request_held_from_before_the_window_is_not_a_measurement(self):
    t, arrays = drive(seconds=30.0)
    for kind in ("green_light", "lane_keep"):
      sc = {**scenario(kind, t), "window": [10.0, 28.0]}
      self.assertEqual(verdicts(sc, arrays, arrays), {"PASS"})
      for prefixes in (("log", "out"), ("out",), ("log",)):
        with self.subTest(kind=kind, prefixes=prefixes):
          held = self.without_frames_in_the_window(arrays, prefixes)
          # the recording and both replays alike: nothing differs, and nothing is measured
          self.assertEqual(verdicts(sc, held, held), {"INVALID"})
          for prefix in prefixes:
            said = f"{prefix}/wire/accel has no frame in the window and its last frame before it is not off: "
            self.assertIn(f"candidate: {said}a request held from before the window is not a measurement", evaluate(sc, held, held)["invalid"])
          # one build only
          self.assertEqual(verdicts(sc, arrays, held), {"INVALID"})
          self.assertEqual(verdicts(sc, held, arrays), {"INVALID"})

  def test_the_other_wire_signals_and_values_that_are_not_plainly_off(self):
    t, arrays = drive(seconds=30.0)
    sc = {**scenario("lane_keep", t), "window": [10.0, 28.0]}
    held = self.without_frames_in_the_window(arrays, ("out",), name="angle")
    self.assertTrue(any("out/wire/angle has no frame in the window" in p for p in evaluate(sc, arrays, held)["invalid"]))
    for last in (2.0, float("nan")):  # a reserved value, a value that is no number
      odd = self.without_frames_in_the_window(arrays, ("out",))
      odd["out/wire/accel/enable"][:] = 0.0
      odd["out/wire/accel/enable"][-1] = last
      self.assertTrue(any("out/wire/accel has no frame in the window" in p for p in evaluate(sc, arrays, odd)["invalid"]))

  def test_a_signal_that_was_off_before_the_window_holds_nothing(self):
    t, arrays = drive(seconds=30.0)
    sc = {**scenario("lane_keep", t), "window": [10.0, 28.0]}
    off = self.without_frames_in_the_window(arrays, ("log", "out"), name="torque")  # the torque channel is off throughout
    self.assertFalse(any("no frame in the window" in p for p in evaluate(sc, off, off)["invalid"]))


class TestFramesWithoutAValue(unittest.TestCase):
  """Both builds have the thing compared and one's value of it is not a number. Left out of the difference
  without a word, those frames would pass as agreement."""

  def test_a_lead_both_builds_hold_whose_range_is_not_a_number(self):
    t, arrays = lead_stop()
    sc = scenario("stopped_lead", t)
    self.assertEqual(verdicts(sc, arrays, arrays), {"PASS"})
    n = len(t)
    for role in ("candidate", "baseline"):
      for value in (float("nan"), float("inf")):
        with self.subTest(role=role, value=value):
          odd = copy(arrays)
          odd["out/radarState/lead0.dRel"][n // 4: n // 2] = value
          pair = (arrays, odd) if role == "candidate" else (odd, arrays)
          self.assertEqual(verdicts(sc, *pair), {"INVALID"})
          said = [p for p in evaluate(sc, *pair)["invalid"] if p.startswith("lead_range_diff could not be compared")]
          self.assertEqual(len(said), 1)
          self.assertIn("where the two builds both have it: a value is not a number", said[0])

  def test_the_count_is_of_frames_both_have_only(self):
    t, arrays = lead_stop()
    sc = scenario("stopped_lead", t)
    n = len(t)
    odd = copy(arrays)
    odd["out/radarState/lead0.dRel"][n // 4: n // 2] = float("nan")
    lost = {}
    metrics.paired(Signals(arrays), Signals(odd), sc, lost=lost)
    self.assertEqual(set(lost), {"lead_range_diff"})
    self.assertGreater(lost["lead_range_diff"], 0)
    lost = {}
    metrics.paired(Signals(arrays), Signals(arrays), sc, lost=lost)
    self.assertEqual(lost, {})

  def test_a_recording_and_its_own_replay(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    commits = {"baseline": "abc1234" + "0" * 33, "candidate": "abc1234" + "0" * 33}
    self.assertEqual(verdicts(sc, arrays, arrays, commits=commits), {"PASS"})
    odd = copy(arrays)
    odd["out/wire/angle/cmd"][300:400] = float("nan")
    result = evaluate(sc, odd, odd, commits=commits)
    self.assertEqual(result["verdict"], "INVALID")
    self.assertTrue(any("wire_angle_diff could not be compared" in p and "the recording and its replay" in p for p in result["invalid"]))


class TestWhoMadeTheRecording(unittest.TestCase):
  """Whether a run can show that the replay reproduces the recording, and what a release verdict needs."""
  MADE_BY = "abc1234" + "0" * 33
  OTHER = "def5678" + "0" * 33

  def test_what_establishes_it(self):
    clean = {"baseline": "", "candidate": ""}
    both = {"baseline": self.OTHER, "candidate": self.MADE_BY}
    modified = "its tree has changes that are not committed, or a submodule that is not at the commit it records"
    cases = {
      "the candidate made it": ({"recorded_commit": "abc1234"}, both, clean, (True, "")),
      "the baseline made it": ({"recorded_commit": "abc1234"}, {"baseline": self.MADE_BY, "candidate": self.OTHER}, clean, (True, "")),
      "not said": ({}, both, clean, (False, "the manifest does not say which build made the recording")),
      "said empty": ({"recorded_commit": ""}, both, clean, (False, "the manifest does not say which build made the recording")),
      "made by neither": ({"recorded_commit": "1234567"}, both, clean, (False, "neither build of this run made the recording")),
      "no commits": ({"recorded_commit": "abc1234"}, {}, clean, (False, "neither build of this run made the recording")),
      "its tree is modified": ({"recorded_commit": "abc1234"}, both, {"baseline": "", "candidate": modified},
                               (False, f"the candidate is at the recording's commit but {modified}")),
      "one of two at the commit is modified": ({"recorded_commit": "abc1234"}, {"baseline": self.MADE_BY, "candidate": self.MADE_BY},
                                               {"baseline": modified, "candidate": ""}, (True, "")),
      "part of a hash that fits two different builds": ({"recorded_commit": "abc1234"}, {"baseline": self.MADE_BY, "candidate": "abc1234" + "f" * 33}, clean,
                                                        (False, "recorded_commit names both builds, and they are not the same commit")),
    }
    for name, (sc, commits, untrusted, expected) in cases.items():
      with self.subTest(case=name):
        self.assertEqual(compare.recording_provenance(sc, commits, untrusted), expected)

  def test_a_release_verdict_is_given_only_where_the_replay_is_held_against_the_recording(self):
    t, arrays = drive()
    far = copy(arrays)
    for key in ("out/wire/accel/cmd", "out/carControl/accel"):
      far[key] = far[key] - 1.0  # both replays far from the recording, and alike
    commits = {"baseline": self.OTHER, "candidate": self.MADE_BY}
    for name, extra in (("not said", {}), ("made by neither", {"recorded_commit": "1234567"})):
      with self.subTest(case=name):
        sc = scenario("lane_keep", t, **extra)
        # compared build against build, the two agree; the result says that nothing more was shown
        result = evaluate(sc, far, far, commits=commits)
        self.assertEqual((result["verdict"], result["fidelity_established"]), ("PASS", False))
        self.assertTrue(result["fidelity_not_established"])
        self.assertEqual(verdicts(sc, far, far, commits=commits, release=True), {"INVALID"})
        self.assertTrue(any(p.startswith("for a release the replay has to be shown to reproduce the recording") for p in
                            evaluate(sc, far, far, commits=commits, release=True)["invalid"]))
    sc = scenario("lane_keep", t, recorded_commit="abc1234")
    # a modified tree at the recording's commit: still held against the recording, and not a release verdict
    untrusted = {"candidate": "its tree has changes that are not committed"}
    self.assertEqual(verdicts(sc, arrays, arrays, commits=commits, untrusted=untrusted), {"PASS"})
    self.assertEqual(verdicts(sc, far, far, commits=commits, untrusted=untrusted), {"INVALID"})
    self.assertEqual(verdicts(sc, arrays, arrays, commits=commits, untrusted=untrusted, release=True), {"INVALID"})
    # the build that made it, unmodified: judged, and a replay far from its recording is what it was before
    full = scenario("lane_keep", t, recorded_commit=self.MADE_BY)
    self.assertEqual(verdicts(full, arrays, arrays, commits=commits, release=True), {"PASS"})
    self.assertEqual(verdicts(full, far, far, commits=commits, release=True), {"INVALID"})
    self.assertTrue(evaluate(full, arrays, arrays, commits=commits, release=True)["fidelity_established"])
    # named by part of its hash: held against the recording in an ordinary run, not what a release rests on
    self.assertTrue(evaluate(sc, arrays, arrays, commits=commits)["fidelity_established"])
    part = evaluate(sc, arrays, arrays, commits=commits, release=True)
    self.assertEqual((part["verdict"], part["fidelity_established"]), ("INVALID", False))
    self.assertIn("part of its commit hash", part["fidelity_not_established"])

  def test_a_replay_that_did_not_start_as_recorded_is_not_judged(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    for role in ("baseline", "candidate"):
      with self.subTest(role=role):
        unsettled = {role: ["the port took it back before the car's messages were complete"], "other": []}
        self.assertEqual(verdicts(sc, arrays, arrays, unsettled=unsettled), {"INVALID"})
        self.assertIn(f"{role}: the replay did not start in the recorded state: the port took it back before the car's messages were complete",
                      evaluate(sc, arrays, arrays, unsettled=unsettled)["invalid"])
    self.assertEqual(verdicts(sc, arrays, arrays, unsettled={"baseline": [], "candidate": []}), {"PASS"})


class TestReleaseRuns(RunnerCase):
  TREES = ("same", "same2")
  MADE_BY = "abc1234" + "0" * 33
  OTHER = "def5678" + "0" * 33

  def run_with(self, recorded_commit, *extra, modified=(), commits=None, fake=":", unverified=()):
    path = self.root / "manifest.json"
    sc = {"id": "one", "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5]}
    path.write_text(json.dumps({"version": 1, "name": "t", "scenarios": [{**sc, **({"recorded_commit": recorded_commit} if recorded_commit else {})}]}))
    out = self.root / "out"
    shutil.rmtree(out, ignore_errors=True)
    commits = commits or {"baseline": self.OTHER, "candidate": self.MADE_BY}
    described = run.describe_build

    def describe(spec, role):
      return {**described(spec, role), "commit": commits[role], "dirty": role in modified,
              "identity": None if role in unverified else f"tree of the {role}", "identity_missing": "submodule dep is not checked out"}

    with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"GATE_FAKE": fake}), mock.patch.object(run, "describe_build", describe):
      code = run.main(["--manifest", str(path), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                       "--out", str(out), "--jobs", "2", *extra])
    return code, json.loads((out / "report.json").read_text()), (out / "report.md").read_text()

  def test_a_result_that_does_not_say_how_its_replay_started_is_not_released_on(self):
    for extra in (("--release",), ("--release", "--strict")):
      for fake in ("no-start-report:*", "no-start-report:same", "no-start-report:same2"):
        with self.subTest(extra=extra, fake=fake):
          code, data, _ = self.run_with(self.MADE_BY, *extra, fake=fake)
          result = data["results"][0]
          self.assertEqual((code, result["verdict"]), (2, "INVALID"))
          self.assertTrue(any(run.NO_START_REPORT in why for why in result["invalid"]), result["invalid"])
      code, data, _ = self.run_with(self.MADE_BY, *extra)
      self.assertEqual((code, data["results"][0]["verdict"]), (0, "PASS"))

  def test_an_ordinary_run_says_what_it_did_not_show(self):
    for recorded, modified, missing in ((None, (), 1), ("1234567", (), 1), ("abc1234", ("candidate",), 1), ("abc1234", (), 0)):
      with self.subTest(recorded=recorded, modified=modified):
        code, data, text = self.run_with(recorded, modified=modified)
        self.assertEqual((code, data["verdict"], data["release"], data["counts"]["fidelity_not_established"]), (0, "PASS", False, missing))
        self.assertEqual(any("This is not a verdict to release on" in w for w in data["warnings"]), bool(missing))
        self.assertIn(f"Replay not shown to reproduce the recording: {missing} scenarios", text)

  def test_a_release_run_judges_only_what_it_can_show(self):
    code, data, text = self.run_with(self.MADE_BY, "--release")
    self.assertEqual((code, data["verdict"], data["release"], data["counts"]["fidelity_not_established"]), (0, "PASS", True, 0))
    # part of a hash names whatever commit starts with it: an ordinary run takes it, a release does not
    for recorded in (None, "1234567", "abc1234", self.MADE_BY[:39]):
      for extra in ((), ("--strict",), ("--declare", "*:*")):
        with self.subTest(recorded=recorded, extra=extra):
          code, data, text = self.run_with(recorded, "--release", *extra)
          self.assertEqual((code, data["verdict"], data["results"][0]["verdict"]), (2, "INVALID", "INVALID"))
          self.assertIn("not judged: this is a release run", text)

  def test_a_release_run_takes_no_tree_that_is_not_its_commit(self):
    cases = ((("baseline",), None, ()), (("candidate",), None, ()), ((), {"baseline": None, "candidate": self.MADE_BY}, ()),
             # not modified as far as anyone could tell, and not verified either: a submodule is not checked out
             ((), None, ("baseline",)), ((), None, ("candidate",)))
    for modified, commits, unverified in cases:
      with self.subTest(modified=modified, commits=commits, unverified=unverified):
        with self.assertRaises(SystemExit) as stopped:
          self.run_with(self.MADE_BY, "--release", modified=modified, commits=commits, unverified=unverified)
        self.assertIn("--release", str(stopped.exception))
        self.assertEqual(self.started(), [])  # refused before anything is replayed

  def test_an_unverified_tree_is_not_the_build_that_made_the_recording(self):
    # an ordinary run goes on, and says that nothing shows its replay reproduces the recording
    code, data, _ = self.run_with(self.MADE_BY, unverified=("candidate",))
    self.assertEqual((code, data["counts"]["fidelity_not_established"]), (0, 1))
    self.assertIn("could not be verified against its commit", data["results"][0]["fidelity_not_established"])

  def test_a_replay_that_says_it_did_not_start_as_recorded(self):
    for failing in ("same", "same2"):
      for extra in ((), ("--strict",), ("--declare", "*:*")):
        with self.subTest(failing=failing, extra=extra):
          code, data, _ = self.run_with("abc1234", *extra, fake=f"unsettled:{failing}")
          result = data["results"][0]
          self.assertEqual((code, data["verdict"], result["verdict"]), (2, "INVALID", "INVALID"))
          self.assertTrue(any("the replay did not start in the recorded state" in p for p in result["invalid"]))


class TestReusedResultsKeepTheNumberOut(TestIdentificationNumbers):
  """A run that reuses every result starts no replay, so no replay tells it the car's number. It asks."""
  INSIDE = f"truck{TestIdentificationNumbers.VIN}"  # run together with other letters: no shape gives it away
  # the parent's own tests are the parent's
  test_text = None
  test_the_log_as_it_is_written = None
  test_the_report = None
  test_the_result_the_worker_writes = None
  test_a_number_run_together_with_other_text_needs_the_worker_to_name_it = None
  test_a_whole_run_keeps_a_number_run_together_with_other_text_out = None
  test_the_worker_tells_only_the_runner = None
  test_a_whole_run_leaves_none_in_any_file_or_file_name = None
  test_two_scenarios_that_differ_only_in_the_number_keep_apart = None

  def reusing(self, fake=":"):
    """A fresh run and one that reuses it, with the number inside a word in a note and a label."""
    seen = []
    for fresh in (True, False):
      before = len(self.started())
      with mock.patch.dict(os.environ, {"GATE_FAKE_CAR": self.VIN}):
        code, out, printed = self.gate_with(self.INSIDE, fake if not fresh else ":", fresh)
      texts = [printed] + [p.read_text(errors="replace") for p in sorted(out.rglob("*")) if p.is_file() and p.suffix != ".npz"]
      seen.append((code, len(self.started()) - before, texts, sorted(str(p.relative_to(out)) for p in out.rglob("*")), out))
    return seen

  def asked(self):
    path = Path(str(self.runs) + ".identify")
    return path.read_text().split() if path.exists() else []

  def test_a_run_that_reuses_everything_still_learns_the_number(self):
    (_, fresh_started, fresh_texts, fresh_names, _), (code, started, texts, names, out) = self.reusing()
    self.assertEqual((fresh_started, started, code), (2, 0, 0))
    self.assertEqual(json.loads((out / "report.json").read_text())["run"]["reused"], 2)
    for text in fresh_texts + texts + fresh_names + names:
      self.clean(text, "a run that reuses")
    # asked once for the recording, not once per build, and nothing of the question is left behind
    self.assertEqual(len(self.asked()), 1)
    self.assertFalse([n for n in names if "identify" in n])

  def test_a_run_that_cannot_ask_reuses_nothing(self):
    # A kept result is taken only when a worker of this run read the recording and said whose car it is. Where
    # none can, the scenario is replayed, and the replay's own worker says it.
    with mock.patch.dict(os.environ, {"GATE_FAKE_NO_IDENTITY": "1"}):
      _, (code, started, texts, names, out) = self.reusing()
    data = json.loads((out / "report.json").read_text())
    # the first build asked could not be told and was replayed; the other was replayed too, unless the first
    # one's replay had named the car by then
    self.assertEqual((code, started + data["run"]["reused"]), (0, 2))
    self.assertGreaterEqual(started, 1)
    self.assertFalse(any("could not be read" in w for w in data["warnings"]))
    self.assertGreaterEqual(len(self.asked()), 1)
    for text in texts + names:
      self.clean(text, "a run that could not ask")

  def test_one_build_that_cannot_say_is_made_up_for_by_the_other(self):
    for failing in ("same", "same2"):
      with self.subTest(failing=failing):
        _, (code, started, texts, names, out) = self.reusing(fake=f"no-identity:{failing}")
        data = json.loads((out / "report.json").read_text())
        # the build that can say is reused; the other is too when the answer was there before it had to ask,
        # and is replayed when it was asked first and could not say
        self.assertEqual((code, started + data["run"]["reused"]), (0, 2))
        self.assertGreaterEqual(data["run"]["reused"], 1)
        self.assertFalse(any("could not be read" in w for w in data["warnings"]))
        for text in texts + names:
          self.clean(text, "a run that reuses")

  def test_a_directory_is_never_named_by_a_number_run_together_with_other_text(self):
    # named before any worker has read the car, so by shape alone: no run of 17 or more letters and digits
    for scenario_id in (f"id{self.VIN}x", self.INSIDE, f"{self.VIN.lower()}7", f"a_{self.VIN}b_c", "2fdc3a4a167282fd76dd8bbd360fdff69632b9bc"):
      with self.subTest(scenario_id=scenario_id):
        name = run.directory_name(scenario_id)
        self.clean(name, "directory name")
        self.assertRegex(name, r"^scenario-[0-9a-f]{16}$")
        self.assertEqual(name, run.directory_name(scenario_id))  # the same in every run, so that it can be reused
    self.assertNotEqual(run.directory_name(f"id{self.VIN}x"), run.directory_name(f"id{self.VIN}y"))
    for plain in ("one", "lane-keep-7-of-12", "stopped_lead.3"):
      self.assertEqual(run.directory_name(plain), plain)
    self.assertNotIn(self.VIN, run.directory_name(f"route_{self.VIN}_seg"))
    # in a run: fresh, and reused
    for _, _, _, names, _ in self.reusing():
      for name in names:
        self.clean(name, "a file name")
        self.assertNotIn("truck", name)


class TestReportPairCheck(unittest.TestCase):
  """A run cut off between its two report files leaves a pair of two runs. That cannot be prevented; it can be seen."""

  def report(self, name):
    return TestReportPair("report").report(name)

  def problem(self, out):
    return report.pair_problem(out) or ""

  def test_a_whole_pair(self):
    with tempfile.TemporaryDirectory() as d:
      report.write(self.report("one"), Path(d))
      self.assertIsNone(report.pair_problem(Path(d)))
      with contextlib.redirect_stdout(io.StringIO()) as said:
        self.assertEqual(run.main(["--check-report", d]), 0)
      self.assertIn("of one run", said.getvalue())

  def test_a_run_cut_off_between_the_two_files(self):
    for dies_at in (1, 2):
      with self.subTest(dies_at=dies_at), tempfile.TemporaryDirectory() as d:
        out = Path(d)
        report.write(self.report("one"), out)
        real, calls = os.replace, []

        def dying(src, dst, real=real, calls=calls, dies_at=dies_at):
          calls.append(dst)
          if len(calls) == dies_at:
            raise KeyboardInterrupt
          return real(src, dst)

        with mock.patch.object(report.os, "replace", dying), self.assertRaises(KeyboardInterrupt):
          report.write(self.report("two"), out)
        mixed = hashlib.sha256((out / "report.json").read_bytes()).hexdigest() != re.findall(r"sha256 `([0-9a-f]{64})`", (out / "report.md").read_text())[0]
        # cut off before the first replacement the old pair is whole; between the two it is one file of each
        self.assertEqual(mixed, dies_at == 2)
        problem = self.problem(out)
        self.assertEqual(bool(problem), mixed)
        with contextlib.redirect_stdout(io.StringIO()) as said:
          self.assertEqual(run.main(["--check-report", d]), 2 if mixed else 0)
        if mixed:
          self.assertIn("a run was cut off between them", problem)
          self.assertIn("a run was cut off between them", said.getvalue())
          # the next whole run repairs it
          report.write(self.report("three"), out)
          self.assertIsNone(report.pair_problem(out))

  def test_what_is_no_pair_at_all(self):
    with tempfile.TemporaryDirectory() as d:
      out = Path(d)
      self.assertIn("cannot be read", self.problem(out))
      report.write(self.report("one"), out)
      text = (out / "report.md").read_text()
      (out / "report.md").write_text(re.sub(r"sha256 `[0-9a-f]{64}`", "", text))
      self.assertEqual(report.pair_problem(out), "report.md does not name the report.json it was written with")
      (out / "report.md").write_text(text)
      (out / "report.json").write_text((out / "report.json").read_text() + " ")
      self.assertIn("another report.json", self.problem(out))
      (out / "report.md").unlink()
      self.assertIn("cannot be read", self.problem(out))

  def test_a_run_needs_its_arguments_when_it_is_not_a_check(self):
    with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
      run.main(["--manifest", "m.json"])
    self.assertIn("--baseline, --candidate, --out", said.getvalue())


class TestManifestDigest(RunnerCase):
  """The digest in a report names everything the run was judged on."""
  TREES = ("same", "same2")

  def digest(self, top=None, in_scenario=None, ids=("one",)):
    path = self.root / "m.json"
    scenarios = [{"id": i, "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5], **(in_scenario or {})} for i in ids]
    path.write_text(json.dumps({"version": 1, "name": "t", "scenarios": scenarios, **(top or {})}))
    loaded = manifest.load(path)
    return manifest.content_digest(loaded, loaded["scenarios"]), path

  def test_every_rule_and_every_parameter_is_in_it(self):
    base, _ = self.digest()
    self.assertEqual(base, self.digest()[0])
    changes = {
      "a limit for all scenarios": ({"bounds": {"lane_keep": {"angle_start_step_max": {"max": 99.0}}}}, None),
      "a recorded limit for all scenarios": ({"recorded_bounds": {"lane_keep": {"lane_eligible_s": {"max": 9.0}}}}, None),
      "a tolerance for all scenarios": ({"tolerances": {"wire_angle_diff_median": 9.0}}, None),
      "a default": ({"defaults": {"pre_roll_s": 3.0}}, None),
      "a scenario's parameters": (None, {"params": {"SomeParam": "MQ=="}}),
      "a scenario's own limit": (None, {"bounds": {"angle_start_step_max": {"max": 99.0}}}),
      "a scenario's own tolerance": (None, {"tolerances": {"wire_angle_diff_median": 9.0}}),
      "a scenario's window": (None, {"window": [0, 4]}),
      "who made the recording": (None, {"recorded_commit": "abc1234"}),
    }
    seen = {base}
    for name, (top, in_scenario) in changes.items():
      with self.subTest(change=name):
        changed, _ = self.digest(top, in_scenario)
        self.assertNotIn(changed, seen)
        seen.add(changed)
    # two values of one rule, and of one parameter, are two digests
    self.assertNotEqual(self.digest({"tolerances": {"wire_angle_diff_median": 9.0}})[0], self.digest({"tolerances": {"wire_angle_diff_median": 8.0}})[0])
    self.assertNotEqual(self.digest(None, {"params": {"SomeParam": "MQ=="}})[0], self.digest(None, {"params": {"SomeParam": "Mg=="}})[0])
    self.assertNotEqual(base, self.digest(ids=("one", "two"))[0])

  def test_the_report_carries_it(self):
    digests = []
    for top in (None, {"tolerances": {"wire_angle_diff_median": 9.0}}):
      expected, path = self.digest(top)
      out = self.root / "out"
      with contextlib.redirect_stdout(io.StringIO()):
        run.main(["--manifest", str(path), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                  "--out", str(out), "--jobs", "2"])
      data = json.loads((out / "report.json").read_text())
      self.assertEqual(data["manifest"]["digest"], expected)
      digests.append(expected)
    self.assertNotEqual(*digests)
    # the parameters are in the digest by value and nowhere else in the report
    _, path = self.digest(None, {"params": {"SomeParam": "c2VjcmV0LXZhbHVl"}})
    with contextlib.redirect_stdout(io.StringIO()):
      run.main(["--manifest", str(path), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                "--out", str(self.root / "out"), "--jobs", "2"])
    self.assertNotIn("c2VjcmV0LXZhbHVl", (self.root / "out" / "report.json").read_text())


class TestVerifiedTree(unittest.TestCase):
  """A tree is the build its commit names only when it was held against that commit all the way down."""

  def setUp(self):
    self.dir = tempfile.TemporaryDirectory()
    self.addCleanup(self.dir.cleanup)
    self.root = Path(self.dir.name).resolve()
    self.library = make_checkout(self.root / "library", **{"lib.py": "a = 1\n"})
    (self.library / "lib.py").write_text("a = 2\n")
    git(self.library, "commit", "-q", "-am", "second")
    self.tree = make_checkout(self.root / "tree")
    git(self.tree, "submodule", "add", "-q", str(self.library), "lib")
    git(self.tree, "commit", "-q", "-m", "submodule")

  def made_it(self, tree):
    state = run.tree_state(tree)
    return state, run.made_recording({"recorded_commit": state["commit"]}, state)

  def test_a_checked_out_tree_at_its_commits_is_the_build(self):
    state, made = self.made_it(self.tree)
    self.assertEqual((state["dirty"], state["identity_missing"], run.not_its_commit(state), made), (False, None, "", True))

  def test_an_object_git_was_told_to_take_for_another(self):
    # git replace has every command answer for another object than the commit names: the committed file
    # replaced by the changed one, a change looks like no change at all. Objects are read as they are stored.
    clean = run.tree_state(self.tree)
    for where, name in ((self.tree, "code.py"), (self.tree / "lib", "lib.py")):
      with self.subTest(where=where.name):
        original = (where / name).read_text()
        committed = git(where, "rev-parse", f"HEAD:{name}")
        (where / name).write_text("x = 'changed'\n")
        changed = git(where, "hash-object", "-w", name)
        expected = run.tree_state(self.tree)
        self.assertEqual((expected["dirty"], expected["identity"] == clean["identity"]), (True, False))
        git(where, "replace", committed, changed)
        self.assertEqual(git(where, "diff", "HEAD", "--ignore-submodules=all"), "")  # as git itself now compares it
        state, made = self.made_it(self.tree)
        self.assertEqual((state, made), (expected, False))  # as if nothing had been replaced
        self.assertIsNotNone(run.tree_changed({"tree": str(self.tree), "seen": clean}))
        (where / name).write_text(original)
        self.assertEqual(run.tree_state(self.tree), clean)  # the replacement by itself changes nothing either
        git(where, "replace", "-d", committed)
    # a replaced commit: HEAD is the commit the branch names, and its tree is that commit's
    head = git(self.tree, "rev-parse", "HEAD")
    (self.tree / "code.py").write_text("x = 'changed'\n")
    git(self.tree, "commit", "-q", "-am", "another")
    other = git(self.tree, "rev-parse", "HEAD")
    git(self.tree, "reset", "-q", "--hard", head)
    git(self.tree, "replace", head, other)
    (self.tree / "code.py").write_text("x = 'changed'\n")
    state = run.tree_state(self.tree)
    self.assertEqual((state["commit"], state["dirty"], state["identity"] == clean["identity"]), (head, True, False))
    # every git the gate starts reads that way, also one started by git itself
    with mock.patch.object(run.subprocess, "run", wraps=subprocess.run) as ran:
      run.tree_state(self.tree)
    self.assertGreater(ran.call_count, 5)
    for call in ran.call_args_list:
      self.assertEqual(call.args[0][:2], ["git", "--no-replace-objects"])
      self.assertEqual((call.kwargs["env"]["GIT_NO_REPLACE_OBJECTS"], call.kwargs["env"]["GIT_GRAFT_FILE"]), ("1", os.devnull))

  def test_a_file_git_was_told_not_to_look_at(self):
    # git leaves such a file out of every diff, so a change to it would look like no change at all
    clean = run.tree_state(self.tree)
    for where, name in ((self.tree, "code.py"), (self.tree / "lib", "lib.py")):
      for flag, undo in (("--assume-unchanged", "--no-assume-unchanged"), ("--skip-worktree", "--no-skip-worktree")):
        with self.subTest(where=where.name, flag=flag):
          git(where, "update-index", flag, name)
          for content in (None, "x = 99\n"):  # flagged and untouched, then flagged and changed: git shows neither
            original = (where / name).read_text()
            if content is not None:
              (where / name).write_text(content)
            state, made = self.made_it(self.tree)
            self.assertEqual((state["identity"], state["dirty"], made), (None, True, False))
            self.assertIn("git was told not to look at 1 tracked files", state["identity_missing"])
            self.assertIn(name, state["identity_missing"])
            self.assertIsNotNone(run.tree_changed({"tree": str(self.tree), "seen": clean}))
            (where / name).write_text(original)
          git(where, "update-index", undo, name)
          self.assertEqual(run.tree_state(self.tree), clean)

  def test_a_submodule_that_is_not_checked_out(self):
    clone = self.root / "clone"
    git(self.root, "clone", "-q", str(self.tree), str(clone))
    state, made = self.made_it(clone)
    # nothing in it differs from its commit as far as git can tell, and nothing shows what was built
    self.assertEqual((state["identity"], state["dirty"], made), (None, True, False))
    self.assertEqual(run.not_its_commit(state), "its tree could not be verified against its commit (submodule lib is not checked out)")
    self.assertFalse(run.own_recording({"recorded_commit": state["commit"]}, {"baseline": state, "candidate": state}))

  def test_a_staged_submodule_commit_that_is_not_the_one_committed(self):
    # the submodule is moved to another commit and that is staged: its checkout and the index agree, HEAD does not
    git(self.tree / "lib", "checkout", "-q", "HEAD~1")
    for staged in (False, True):
      with self.subTest(staged=staged):
        if staged:
          git(self.tree, "add", "lib")
        state, made = self.made_it(self.tree)
        self.assertIsNotNone(state["identity"])
        self.assertEqual((state["dirty"], made), (True, False))
        self.assertIn("not at the commit it records", run.not_its_commit(state))

  def test_a_staged_submodule_commit_with_the_recorded_one_checked_out(self):
    # staged for the next commit, then the checkout put back: the files are the commit's, the index is not
    recorded = git(self.tree / "lib", "rev-parse", "HEAD")
    git(self.tree / "lib", "checkout", "-q", "HEAD~1")
    git(self.tree, "add", "lib")
    git(self.tree / "lib", "checkout", "-q", recorded)
    state, made = self.made_it(self.tree)
    self.assertEqual((state["dirty"], made), (True, False))

  def test_a_submodule_inside_a_submodule(self):
    outer = make_checkout(self.root / "outer")
    git(outer, "submodule", "add", "-q", str(self.tree), "inner")
    git(outer, "commit", "-q", "-m", "nested")
    # the inner tree's own submodule was never checked out
    state, made = self.made_it(outer)
    self.assertEqual((state["identity"], made, state["identity_missing"]), (None, False, "submodule inner/lib is not checked out"))
    git(outer, "submodule", "update", "-q", "--init", "--recursive")
    state, made = self.made_it(outer)
    self.assertEqual((state["dirty"], made), (False, True))
    clean = state["identity"]
    git(outer / "inner" / "lib", "checkout", "-q", "HEAD~1")
    state, made = self.made_it(outer)
    self.assertEqual((state["dirty"], made), (True, False))
    self.assertNotEqual(state["identity"], clean)


class TestTheRateInAShortWindow(unittest.TestCase):
  """The command rate is taken over RATE_WINDOW_S. A window not much longer than that still has a rate, and a
  window shorter than that has none: neither is a rate of zero."""
  MADE = "abc1234" + "0" * 33
  COMMITS = {"baseline": MADE, "candidate": "def5678" + "0" * 33}

  def build(self, per_s=100.0, swing=False):
    """A crawl whose replay ramps the angle command from 1.0 s on at per_s deg/s, to 70 deg at most. swing:
    the command flips by 20 deg every step from 1.2 s on instead."""
    t, arrays = drive(seconds=2.0, speed=2.0)
    recorded = np.clip((t - 1.0) * 100.0, 0.0, 70.0)
    arrays["log/carState/steeringAngleDeg"] = recorded
    arrays["log/wire/angle/cmd"] = recorded.copy()
    arrays["out/wire/angle/cmd"] = np.clip((t - 1.0) * per_s, 0.0, 70.0)
    if swing:
      step = np.arange(len(t)) - 120
      arrays["out/wire/angle/cmd"] = np.where(step >= 0, 10.0 * (-1.0) ** step, 0.0) + 20.0
    return t, arrays

  def across_modes(self, length, cand):
    t, base = self.build()
    sc = {**scenario("crawl", t), "window": [1.0, round(1.0 + length, 3)], "recorded_commit": self.MADE}
    results = [evaluate(sc, base, cand, commits=self.COMMITS, release=release, strict=strict, declared=declared)
               for release in (False, True) for strict in (False, True) for declared in ((), EVERYTHING)]
    return {r["verdict"] for r in results}, results[0]

  def test_a_ramp_past_the_limit_is_past_it_in_a_window_of_a_third_of_a_second(self):
    fast = self.build(per_s=70.0 / 0.30)[1]  # 70 deg in 0.30 s: 233 deg/s, and the limit of a crawl is 180
    for length in (0.21, 0.30, 0.35, 0.39, 0.40, 0.41, 0.60):
      with self.subTest(length=length):
        seen, result = self.across_modes(length, fast)
        self.assertEqual(seen, {"FAIL"})  # in a release, strictly, and with everything declared: a limit is a limit
        self.assertAlmostEqual(metric(result, "angle_cmd_rate_peak")["candidate"], 70.0 / 0.30, places=6)
        self.assertEqual(check(result, "angle_cmd_rate_peak")["status"], "fail")
        # and the same window with a ramp inside the limit passes: it is the ramp that fails, not the length
        self.assertEqual(self.across_modes(length, self.build()[1])[0], {"PASS"})

  def test_reversals_are_counted_in_a_short_window_too(self):
    seen, result = self.across_modes(0.35, self.build(swing=True)[1])
    self.assertEqual(seen, {"FAIL"})
    self.assertGreater(metric(result, "angle_cmd_reversals")["candidate"], 3.0)
    self.assertEqual(check(result, "angle_cmd_reversals")["status"], "fail")

  def test_a_window_with_one_interval_has_a_peak_and_no_reversals_to_count(self):
    # exactly one interval: the rate over it is known and held to its limit, and there is no second rate for
    # the first to reverse against. What cannot be counted is not zero, so the scenario cannot be judged.
    for cand in (self.build()[1], self.build(per_s=70.0 / 0.30)[1]):
      seen, result = self.across_modes(0.20, cand)
      self.assertEqual(seen, {"INVALID"})
      self.assertTrue(math.isfinite(metric(result, "angle_cmd_rate_peak")["candidate"]))
      self.assertTrue(math.isnan(metric(result, "angle_cmd_reversals")["candidate"]))
      self.assertEqual([why for why in result["invalid"] if "angle_cmd" in why], ["angle_cmd_reversals could not be judged (the candidate)"])

  def test_a_window_shorter_than_one_interval_has_no_rate_at_all(self):
    for length in (0.19, 0.10, 0.01):
      with self.subTest(length=length):
        seen, result = self.across_modes(length, self.build(per_s=70.0 / 0.30)[1])
        self.assertEqual(seen, {"INVALID"})
        self.assertTrue(math.isnan(metric(result, "angle_cmd_rate_peak")["candidate"]))
        self.assertIn("angle_cmd_rate_peak could not be judged (the candidate)", result["invalid"])

  def frames_kept(self, keep, per_s=0.0, wheel=5.0, speed=2.0):
    """A crawl that steers by angle in every frame of the recording and of the baseline, at one value. The
    candidate's replay sends the same, and only the frames keep(t) picks."""
    t, base = drive(seconds=3.0, speed=speed, wheel=wheel)
    cand = copy(base)
    cand["out/wire/angle/cmd"] = wheel + np.clip((t - 1.0) * per_s, 0.0, 70.0)
    for key in [k for k in cand if k.startswith("out/wire/angle/")]:
      cand[key] = cand[key][keep(t)]
    return t, base, cand

  def held(self, length, keep, kind="crawl", **more):
    t, base, cand = self.frames_kept(keep, **more)
    sc = {**scenario(kind, t), "window": [1.0, round(1.0 + length, 3)], "recorded_commit": self.MADE}
    results = {(release, strict, bool(declared)): evaluate(sc, base, cand, commits=self.COMMITS, release=release, strict=strict, declared=declared)
               for release in (False, True) for strict in (False, True) for declared in ((), EVERYTHING)}
    return {r["verdict"] for r in results.values()}, results[(True, True, False)]

  def test_one_frame_held_through_the_window_is_not_a_command_that_never_moved(self):
    # 0.22 s. The candidate sends one angle frame, at the start, the same as the recording's. Every step holds
    # it: on the steps the builds agree, the command is constant, and its rate would be zero. The series is
    # within what a window allows at its end, so nothing else stops it. There is no rate to hold to the limit.
    cases = {
      "one frame, at the start of the window": lambda t: np.isclose(t, 1.0),
      "frames up to the start and none in the window after it": lambda t: t < 1.005,
      "frames for the first 0.1 s": lambda t: t < 1.105,
      "frames for all but the last 0.07 s": lambda t: t < 1.155,
      "a frame at the start and one at the end": lambda t: np.isclose(t, 1.0) | np.isclose(t, 1.22),
    }
    for name, keep in cases.items():
      with self.subTest(case=name):
        seen, result = self.held(0.22, keep)
        self.assertEqual(seen, {"INVALID"})  # not a PASS in a release, strictly, or with everything declared
        self.assertTrue(math.isnan(metric(result, "angle_cmd_rate_peak")["candidate"]))
        self.assertTrue(math.isnan(metric(result, "angle_cmd_reversals")["candidate"]))
        self.assertEqual(metric(result, "angle_cmd_rate_peak")["baseline"], 0.0)  # the baseline sent its frames, and has its rate
        self.assertIn("angle_cmd_rate_peak could not be judged (the candidate)", result["invalid"])
        self.assertIn("angle_cmd_reversals could not be judged (the candidate)", result["invalid"])

  def across(self, base, cand, length=0.22, kind="crawl", t=None):
    sc = {**scenario(kind, t), "window": [1.0, round(1.0 + length, 3)], "recorded_commit": self.MADE}
    return {(release, strict, bool(declared)): evaluate(sc, base, cand, commits=self.COMMITS, release=release, strict=strict, declared=declared)
            for release in (False, True) for strict in (False, True) for declared in ((), EVERYTHING)}

  def test_the_baseline_is_held_to_its_frames_as_the_candidate_is(self):
    # The other way round: the baseline's replay sends one angle frame, or a few, and the candidate sends them
    # all. The baseline has no rate, so the candidate's has nothing to differ from and the limit nothing to
    # have been held by before. A declaration made that a PASS, in a release too.
    # (the frame one step before the window is there in each: without it the scenario is not judged at all)
    before = lambda t: np.isclose(t, 0.99)  # noqa: E731
    for name, keep in {"one frame, at the start": lambda t: before(t) | np.isclose(t, 1.0), "frames up to the start": lambda t: t < 1.005,
                       "a frame at the start and one at the end": lambda t: before(t) | np.isclose(t, 1.0) | np.isclose(t, 1.22)}.items():
      for per_s in (0.0, 70.0 / 0.30):
        with self.subTest(case=name, per_s=per_s):
          t, complete, sparse = self.frames_kept(keep)
          cand = copy(complete)
          cand["out/wire/angle/cmd"] = 5.0 + np.clip((t - 1.0) * per_s, 0.0, 70.0)
          results = self.across(sparse, cand, t=t)
          for (release, strict, declared), result in results.items():
            self.assertTrue(math.isnan(metric(result, "angle_cmd_rate_peak")["baseline"]))
            if "one at the end" in name:
              # frames that come back with the request in force after 0.2 s without any: whether it went on
              # is not known either, and the scenario is not judged in any mode
              self.assertEqual(result["verdict"], "INVALID")
              self.assertTrue([w for w in result["invalid"] if w.startswith("baseline: out/wire/angle is in force at 1 steps inside the window")])
              continue
            self.assertNotEqual(result["verdict"], "PASS" if release or not declared or per_s else None, (release, strict, declared))
            if release:
              self.assertEqual(result["verdict"], "INVALID")
              self.assertIn("angle_cmd_rate_peak could not be judged (the baseline): for a release no declaration stands in for it", result["invalid"])
              self.assertIn("angle_cmd_reversals could not be judged (the baseline): for a release no declaration stands in for it", result["invalid"])
            elif per_s:
              self.assertEqual(result["verdict"], "FAIL")  # the candidate's own rate is past the limit, declared or not
            else:
              # without a release it is a difference like any other: it fails, or it is declared
              self.assertEqual(result["verdict"], "PASS" if declared else "FAIL")
    # a baseline with its frames is no part of this
    t, complete, _ = self.frames_kept(lambda t: t < 99)
    self.assertEqual({r["verdict"] for r in self.across(complete, copy(complete), t=t).values()}, {"PASS"})

  def test_the_recordings_request_is_held_to_its_frames_too(self):
    # Both replays send every frame. The recording has one angle frame, or frames with a gap: at the steps
    # after it the builds are compared with, and were replayed against, a request nobody saw being made.
    def recorded(keep, kind="crawl", length=0.22):
      t, base = drive(seconds=3.0, speed=2.0, wheel=5.0)
      for key in [k for k in base if k.startswith("log/wire/angle/")]:
        base[key] = base[key][keep(t)]
      results = self.across(base, copy(base), length=length, kind=kind, t=t)
      return {r["verdict"] for r in results.values()}, results[(True, True, True)]

    def every(n):
      return lambda t: (np.round(t * 100).astype(int) % n) == 0
    why = "the recording's angle request is in force on a frame held longer than 0.05 s"
    for name, keep in {"one frame, at the start of the window": lambda t: np.isclose(t, 1.0), "frames up to the start": lambda t: t < 1.005,
                       "a frame at the start and one at the end": lambda t: np.isclose(t, 1.0) | np.isclose(t, 1.22),
                       "five frames in a row missing": lambda t: ~((t > 1.095) & (t < 1.145)), "every seventh frame (70 ms apart)": every(7)}.items():
      with self.subTest(case=name):
        seen, result = recorded(keep)
        self.assertEqual(seen, {"INVALID"})
        self.assertTrue(any(why in reason for reason in result["invalid"]), result["invalid"])
    # the same bound as for a build's own frames, and no tighter: these are held to it and pass
    for name, keep in {"every frame": lambda t: t < 99, "every second frame (50 Hz)": every(2), "every fifth frame (20 Hz)": every(5),
                       "four frames in a row missing": lambda t: ~np.isin(np.round(t * 100).astype(int), [110, 111, 112, 113])}.items():
      with self.subTest(case=name):
        seen, result = recorded(keep, length=0.6)
        self.assertFalse(any(why in reason for reason in result["invalid"]), result["invalid"])
        self.assertEqual(seen, {"PASS"})
    # only where a rate is held to a limit: a kind without that limit says nothing of it
    _, result = recorded(lambda t: np.isclose(t, 1.0), kind="control", length=1.5)
    self.assertFalse(any(why in reason for reason in result["invalid"]), result["invalid"])
    # a gap outside the window is not of the window
    self.assertEqual(recorded(lambda t: ~((t > 1.5) & (t < 2.5)))[0], {"PASS"})

  def test_every_frame_sent_is_a_rate_and_it_is_held_to_the_limit(self):
    for length in (0.22, 0.6):
      with self.subTest(length=length):
        seen, result = self.held(length, lambda t: t < 99)
        self.assertEqual(seen, {"PASS"})
        self.assertEqual(metric(result, "angle_cmd_rate_peak")["candidate"], 0.0)
        # and with every frame there the limit is what decides: a ramp past it fails
        seen, result = self.held(length, lambda t: t < 99, per_s=70.0 / 0.30)
        self.assertEqual(seen, {"FAIL"})

  def test_frames_that_come_less_often_or_with_a_frame_missing_still_carry_a_rate(self):
    def every(n):
      return lambda t: (np.round(t * 100).astype(int) % n) == 0

    def without(*missing):
      return lambda t: ~np.isin(np.round(t * 100).astype(int), [int(round(m * 100)) for m in missing])

    held_to = {
      "every second frame (50 Hz)": every(2),
      "every fifth frame (20 Hz): each is 50 ms old at most when the next comes": every(5),
      "one frame missing": without(1.10),
      "four frames in a row missing": without(1.10, 1.11, 1.12, 1.13),
      "a frame missing here and there": without(1.03, 1.09, 1.10, 1.17, 1.31, 1.32, 1.33),
    }
    for name, keep in held_to.items():
      with self.subTest(case=name):
        seen, result = self.held(0.6, keep)
        self.assertEqual(seen, {"PASS"})
        self.assertEqual(metric(result, "angle_cmd_rate_peak")["candidate"], 0.0)
        # sparse is not blind: the ramp past the limit is still found on these frames
        self.assertEqual(self.held(0.6, keep, per_s=70.0 / 0.30)[0], {"FAIL"})

  def test_a_gap_in_the_frames_of_a_request_in_force_leaves_no_rate(self):
    def every(n):
      return lambda t: (np.round(t * 100).astype(int) % n) == 0

    cases = {
      "five frames in a row missing": lambda t: ~((t > 1.095) & (t < 1.145)),
      "a gap of 0.2 s in the middle": lambda t: ~((t > 1.2) & (t < 1.4)),
      "every sixth frame (60 ms apart)": every(6),
      "every tenth frame (10 Hz)": every(10),
      "nothing for the last 0.2 s of the window": lambda t: t < 1.405,
    }
    for name, keep in cases.items():
      with self.subTest(case=name):
        for per_s in (0.0, 70.0 / 0.30):  # whatever the command did meanwhile: it was not seen
          seen, result = self.held(0.6, keep, per_s=per_s)
          self.assertEqual(seen, {"INVALID"})
          self.assertTrue(math.isnan(metric(result, "angle_cmd_rate_peak")["candidate"]))
          self.assertIn("angle_cmd_rate_peak could not be judged (the candidate)", result["invalid"])

  def test_a_gap_while_the_request_is_not_in_force_is_no_gap_in_a_rate(self):
    # the channel is off, then no frame for 0.2 s, then frames again and on: what was held meanwhile is "off"
    t, base = drive(seconds=3.0, speed=2.0, wheel=5.0)
    for arrays_prefix in ("log", "out"):
      base[f"{arrays_prefix}/wire/angle/enable"] = (t >= 1.5).astype(float)
      base[f"{arrays_prefix}/wire/torque/enable"] = (t < 1.5).astype(float)
    cand = copy(base)
    gone = (t > 1.2) & (t < 1.4)
    for key in [k for k in cand if k.startswith("out/wire/angle/")]:
      cand[key] = cand[key][~gone]
    sc = {**scenario("crawl", t), "window": [1.0, 2.5], "recorded_commit": self.MADE}
    result = evaluate(sc, base, cand, commits=self.COMMITS, release=True, strict=True)
    self.assertEqual(metric(result, "angle_cmd_rate_peak")["candidate"], 0.0)
    self.assertNotIn("angle_cmd_rate_peak could not be judged (the candidate)", result["invalid"])

  def test_how_old_the_frame_behind_a_step_is(self):
    grid = metrics.make_grid(1.0, 1.1)
    age = metrics.frame_age(np.array([0.99, 1.0, 1.04]), grid)
    np.testing.assert_allclose(age, [0.0, 0.01, 0.02, 0.03, 0.0, 0.01, 0.02, 0.03, 0.04, 0.05, 0.06], atol=1e-9)
    self.assertTrue(np.isinf(metrics.frame_age(np.array([]), grid)).all())
    self.assertTrue(np.isinf(metrics.frame_age(np.array([1.05]), grid)[:5]).all())  # no frame has come yet
    for unreadable in (np.array([1.0, np.nan]), np.array([1.05, 1.0])):
      self.assertTrue(np.isinf(metrics.frame_age(unreadable, grid)).all())

  def test_the_channel_has_to_steer_through_the_whole_interval(self):
    # the angle channel steers for 0.15 s of a long window: a request, and never one whole interval of it
    t, base = self.build()
    cand = self.build(per_s=70.0 / 0.30)[1]
    for arrays in (base, cand):
      arrays["out/wire/angle/enable"] = ((t >= 1.0) & (t < 1.15)).astype(float)
    result = evaluate({**scenario("crawl", t), "window": [0.5, 1.9]}, base, cand)
    self.assertTrue(math.isnan(metric(result, "angle_cmd_rate_peak")["candidate"]))
    self.assertNotEqual(result["verdict"], "PASS")


class TestTheWindowEndsWhereItEnds(unittest.TestCase):
  """A window that is not a whole number of steps long: what is in it is judged, what is after it is not read."""

  def test_no_step_of_the_comparison_lies_after_the_window(self):
    for t0, t1 in ((0.0, 1.004), (0.0, 1.006), (0.0, 1.0), (0.0, 19.99), (758.7, 772.3), (100.05, 131.336), (3.3, 3.3049)):
      with self.subTest(window=(t0, t1)):
        grid = metrics.make_grid(t0, t1)
        self.assertEqual(grid[0], t0)
        self.assertLessEqual(grid[-1], t1 + 1e-6)
        self.assertGreater(grid[-1] + metrics.DT, t1 - 1e-6)  # and none is left out
    # a window of whole steps is what it was: its last step is its end
    self.assertEqual(len(metrics.make_grid(0.0, 19.99)), 2000)
    self.assertEqual(len(metrics.make_grid(0.0, 1.006)), 101)

  def frames(self, extra_t, extra_enable, extra_cmd=None):
    t = np.concatenate((np.arange(0.0, 0.995, 0.01), extra_t))
    enable = np.concatenate((np.zeros(100), extra_enable))
    cmd = np.concatenate((np.zeros(100), np.zeros(len(extra_t)) if extra_cmd is None else extra_cmd))
    return t, enable, cmd

  def test_a_signal_that_first_appears_in_force_where_no_step_sees_it(self):
    # One frame, on, and nothing of the signal before or after it: there is no frame to hold it against, and
    # until it came nothing was on the bus. That is a switch nobody saw and a command nothing measures.
    one = (np.array([0.203]), np.array([1.0]), np.array([2.5]))
    for end, at, hidden in ((0.205, 0.203, (1, 1)), (0.205, 0.205, (1, 1)), (0.205, 0.2051, (0, 0)), (0.20, 0.203, (0, 0)),
                            (0.209, 0.201, (1, 1)), (0.2099, 0.2099, (1, 1)), (0.21, 0.203, (0, 0)), (0.205, 0.195, (0, 0))):
      with self.subTest(end=end, at=at):
        t, enable, cmd = np.array([at]), one[1], one[2]
        self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, end), 0.5, end), hidden)
    # the same frame, not in force, is nothing
    self.assertEqual(metrics.hidden_changes(one[0], np.array([0.0]), one[2], metrics.make_grid(0.0, 0.205), 0.5, 0.205), (0, 0))
    # two frames between two steps in the middle of a window, the signal's first: the step after them sees it
    # on, so the comparison has it. Off again before that step, it has nothing of it.
    grid = metrics.make_grid(0.0, 0.5)
    self.assertEqual(metrics.hidden_changes(np.array([0.101, 0.104]), np.ones(2), np.full(2, 2.5), grid, 0.5, 0.5), (0, 0))
    self.assertEqual(metrics.hidden_changes(np.array([0.101, 0.104]), np.array([1.0, 0.0]), np.full(2, 2.5), grid, 0.5, 0.5), (1, 1))
    # a frame from after the window is not what brackets a run inside it
    t, enable, cmd = np.array([0.19, 0.201, 0.203, 0.207]), np.array([0.0, 0.0, 1.0, 1.0]), np.zeros(4)
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, 0.205), 0.5, 0.205), (1, 1))
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, 0.21), 0.5, 0.21), (0, 0))  # there a step sees it

  def test_a_build_that_alone_sends_torque_in_the_last_stretch_is_not_judged_as_if_it_had_not(self):
    made = "abc1234" + "0" * 33
    commits = {"baseline": made, "candidate": "def5678" + "0" * 33}
    t, arrays = drive(seconds=1.0)
    for key in [k for k in arrays if k.startswith(("out/wire/torque/", "log/wire/torque/"))]:
      arrays[key] = arrays[key][:0]  # neither the recording nor the baseline has a torque frame

    def with_torque(at):
      out = copy(arrays)
      for column, value in (("t", at), ("enable", 1.0), ("cmd", 2.5), ("ok", 1.0), ("msgValid", 1.0)):
        out[f"out/wire/torque/{column}"] = np.array([value])
      return out

    def across_modes(end, cand, declarations=((), EVERYTHING)):
      sc = {**scenario("control", t), "window": [0.0, end], "recorded_commit": made}
      return {evaluate(sc, arrays, cand, commits=commits, release=release, strict=strict, declared=declared)["verdict"]
              for release in (False, True) for strict in (False, True) for declared in declarations}

    # inside the window and after its last step: not a PASS, in any mode and whatever is declared
    for end, at in ((0.205, 0.203), (0.205, 0.205), (0.209, 0.201), (0.2099, 0.2099), (0.204, 0.2001)):
      with self.subTest(end=end, at=at):
        self.assertEqual(across_modes(end, with_torque(at)), {"INVALID"})
        sc = {**scenario("control", t), "window": [0.0, end]}
        self.assertTrue(any("out/wire/torque" in why and why.startswith("candidate") for why in evaluate(sc, arrays, with_torque(at))["invalid"]))
    # after the window: not read, the scenario is what it is without the frame
    for end, at in ((0.205, 0.2051), (0.20, 0.203), (0.209, 0.2091)):
      with self.subTest(end=end, at=at):
        self.assertEqual(across_modes(end, with_torque(at)), across_modes(end, copy(arrays)))
        self.assertEqual(across_modes(end, with_torque(at)), {"PASS"})
    # where a step sees the frame the builds differ in plain sight: a change, and one that has to be declared
    self.assertEqual(across_modes(0.21, with_torque(0.203), declarations=((),)), {"FAIL"})

  def test_a_switch_between_the_last_step_and_the_end_is_seen(self):
    # on at 1.002 and off at 1.003, in a window that ends at 1.004: after the last step, inside the window
    # (a switch no step shows, and requests no frame in force that a step sees stands beside)
    t, enable, cmd = self.frames([1.002, 1.003], [1.0, 0.0])
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, 1.004), 0.0, 1.004), (1, 1))
    # switched on there and left on: no step shows that either
    t, enable, cmd = self.frames([1.002, 1.003], [1.0, 1.0])
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, 1.004), 0.0, 1.004), (1, 2))
    # a command in force there that leaves what the last step saw
    t, enable, cmd = self.frames([1.002], [0.0], [9.0])
    enable[:] = 1.0
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, 1.004), 0.5, 1.004), (0, 1))
    # frames that go on as before are nothing
    t, enable, cmd = self.frames([1.002, 1.003], [0.0, 0.0])
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, 1.004), 0.0, 1.004), (0, 0))

  def test_nothing_after_the_end_is_looked_at(self):
    # the same pulse just after a window that ends at 1.006: it is not of this window
    t, enable, cmd = self.frames([1.007, 1.008], [1.0, 0.0])
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, 1.006), 0.0, 1.006), (0, 0))
    # and a frame from after the end does not vouch for a switch before it
    t, enable, cmd = self.frames([1.002, 1.007], [1.0, 1.0])
    self.assertEqual(metrics.hidden_changes(t, enable, cmd, metrics.make_grid(0.0, 1.004), 0.0, 1.004), (1, 1))

  def pulse(self, arrays, times, key="out/wire/torque"):
    out = copy(arrays)
    old = out[f"{key}/t"]
    order = np.argsort(np.concatenate((old, times)), kind="stable")
    for column, extra in (("enable", [1.0, 0.0]), ("cmd", [2.5, 0.0]), ("ok", [1.0, 1.0]), ("msgValid", [1.0, 1.0])):
      out[f"{key}/{column}"] = np.concatenate((out[f"{key}/{column}"], extra))[order]
    out[f"{key}/t"] = np.concatenate((old, times))[order]
    return out

  def test_a_scenario_whose_window_ends_between_two_steps(self):
    t, arrays = drive()
    inside = {**scenario("lane_keep", t), "window": [0.0, 10.004]}
    self.assertEqual(verdicts(inside, arrays, arrays), {"PASS"})
    for role, (base, cand) in (("candidate", (arrays, self.pulse(arrays, [10.002, 10.003]))), ("baseline", (self.pulse(arrays, [10.002, 10.003]), arrays))):
      with self.subTest(role=role):
        self.assertEqual(verdicts(inside, base, cand), {"INVALID"})
        self.assertIn(f"{role}: out/wire/torque is switched 1 times between two steps of the comparison, where no step sees it",
                      evaluate(inside, base, cand)["invalid"])
    # the recording's own frames are held to the same
    self.assertEqual(verdicts(inside, self.pulse(arrays, [10.002, 10.003], "log/wire/torque"), self.pulse(arrays, [10.002, 10.003], "log/wire/torque")),
                     {"INVALID"})
    # a pulse after the window is not this scenario's, also where rounding used to reach it
    after = {**scenario("lane_keep", t), "window": [0.0, 10.006]}
    self.assertEqual(verdicts(after, arrays, self.pulse(arrays, [10.007, 10.008])), {"PASS"})


class TestWhatTheDriverDidInTheLane(unittest.TestCase):
  """Where the truck is held to its lane depends on blinkers and hands. A recording without them does not say
  that they were off."""
  COLUMNS = ("leftBlinker", "rightBlinker", "steeringPressed")

  def test_they_are_inputs_of_a_lane_scenario_only(self):
    self.assertEqual(metrics.recorded_inputs({"kind": "lane_keep"})[("log", "carState")], self.COLUMNS)
    self.assertNotIn(("log", "carState"), metrics.recorded_inputs({"kind": "sharp_turn"}))

  def test_a_recording_without_them_is_not_judged(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    self.assertEqual(verdicts(sc, arrays, arrays), {"PASS"})
    # (the window ends at its last step: what is known of the lane ends there, and is not counted a step further)
    self.assertEqual(metrics.recorded_metrics(Signals(arrays), sc)["lane_eligible_s"], 19.99)
    for column in self.COLUMNS:
      key = f"log/carState/{column}"
      gone = {k: v for k, v in arrays.items() if k != key}
      nan, partly = copy(arrays), copy(arrays)
      nan[key][:] = np.nan
      partly[key][500] = np.nan
      for name, broken in (("missing", gone), ("not a number", nan), ("not a number in one frame", partly)):
        with self.subTest(column=column, case=name):
          self.assertEqual(verdicts(sc, broken, broken), {"INVALID"})
          result = evaluate(sc, broken, broken)
          self.assertTrue(any(column in p for p in result["invalid"]), result["invalid"])
          # and no time in the lane is worked out from it
          self.assertTrue(math.isnan(metrics.recorded_metrics(Signals(broken), sc)["lane_eligible_s"]))
    # another kind of scenario does not read them
    t, stopping = stop()
    sc = scenario("red_light", t, stop_gap_m=5.0)
    before = evaluate(sc, stopping, stopping)["verdict"]
    without = {k: v for k, v in stopping.items() if not k.endswith(("Blinker", "steeringPressed"))}
    self.assertEqual(evaluate(sc, without, without)["verdict"], before)

  def test_the_two_builds_have_to_have_read_them_alike(self):
    t, arrays = drive()
    sc = scenario("lane_keep", t)
    for column in self.COLUMNS:
      with self.subTest(column=column):
        other = copy(arrays)
        other[f"log/carState/{column}"][:] = 1.0
        for base, cand in ((arrays, other), (other, arrays)):
          self.assertEqual(verdicts(sc, base, cand), {"INVALID"})
          self.assertIn(f"the two builds read log/carState/{column} of the recording differently", evaluate(sc, base, cand)["invalid"])


class TestTheValueTheWindowStartsOn(unittest.TestCase):
  """The first steps of a window hold the last sample from before it. What that sample holds has to be a value."""

  def scene(self):
    t, arrays = drive(seconds=30.0)
    return {**scenario("lane_keep", t), "window": [10.005, 28.0]}, arrays  # the window starts between two samples

  def test_a_held_value_that_is_none(self):
    sc, arrays = self.scene()
    self.assertEqual(verdicts(sc, arrays, arrays), {"PASS"})
    held = int(np.searchsorted(arrays["out/wire/angle/t"], 10.005)) - 1
    cases = {
      "an enable value the profile does not define": ("out/wire/angle/enable", 2.0, "an enable value the wire profile does not define"),
      "an enable value that is not a number": ("out/wire/angle/enable", np.nan, "out/wire/angle/enable is not finite"),
      "a command that is not a number": ("out/wire/angle/cmd", np.nan, "out/wire/angle/cmd is not finite"),
      "a recorded speed that is not a number": ("log/carState/vEgo", np.nan, "log/carState/vEgo is not finite"),
      "a request that is not a number": ("out/carControl/accel", np.nan, "out/carControl/accel is not finite"),
    }
    for name, (key, value, problem) in cases.items():
      with self.subTest(case=name):
        odd = copy(arrays)
        odd[key][held] = value
        self.assertEqual(verdicts(sc, odd, odd), {"INVALID"})
        self.assertTrue(any(problem in p for p in evaluate(sc, odd, odd)["invalid"]), evaluate(sc, odd, odd)["invalid"])
        # two samples earlier it is in force at no moment the gate looks at
        earlier = copy(arrays)
        earlier[key][held - 2] = value
        self.assertEqual(verdicts(sc, earlier, earlier), {"PASS"})
        # one sample earlier it is in force at no moment of the window. But an enable value there is what says
        # whether the request in force at the first step starts there, and one that says nothing leaves that open
        before = copy(arrays)
        before[key][held - 1] = value
        first_step = [p for p in evaluate(sc, before, before)["invalid"] if "first step of the window" in p]
        self.assertEqual((verdicts(sc, before, before), len(first_step)), ({"INVALID"}, 2) if key.endswith("/enable") else ({"PASS"}, 0))

  def test_a_window_that_starts_on_a_sample_of_its_own(self):
    t, arrays = drive(seconds=30.0)
    sc = {**scenario("lane_keep", t), "window": [10.0, 28.0]}
    odd = copy(arrays)
    odd["out/wire/angle/enable"][int(np.searchsorted(arrays["out/wire/angle/t"], 10.0)) - 2] = 2.0
    self.assertEqual(verdicts(sc, odd, odd), {"PASS"})
    # the sample one step before the window is held by no step of it, and it is what says whether the request in
    # force at the first step starts there: an enable value that is not defined says nothing of that
    odd = copy(arrays)
    odd["out/wire/angle/enable"][int(np.searchsorted(arrays["out/wire/angle/t"], 10.0)) - 1] = 2.0
    self.assertEqual(verdicts(sc, odd, odd), {"INVALID"})
    self.assertEqual(len([p for p in evaluate(sc, odd, odd)["invalid"] if "first step of the window" in p]), 2)


class TestSettingsThatAreNotSettings(unittest.TestCase):
  def load(self, top=None, **extra):
    sc = {"id": "one", "kind": "lane_keep", "segments": ["/r/x"], "window": [0, 5], **extra}
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "m.json"
      path.write_text(json.dumps({"version": 1, "name": "t", "scenarios": [sc], **(top or {})}))
      return manifest.load(path)

  def test_the_manifest_refuses_them(self):
    self.load(pre_roll_s=15, post_roll_s=0, stop_gap_m=0.0, distance_at_takeover_m=12.5, warm_start=False, car_state_from="card", params={})
    cases = {
      "a run-in below zero": {"pre_roll_s": -5}, "a run-out below zero": {"post_roll_s": -0.5}, "a gap below zero": {"stop_gap_m": -3},
      "a distance below zero": {"distance_at_takeover_m": -1}, "a run-in that is a text": {"pre_roll_s": "15"},
      "a run-in that is yes": {"pre_roll_s": True}, "a window from before the recording": {"window": [-5, 5]},
      "a switch that is a number": {"warm_start": 0}, "a switch that is a text": {"warm_start": "false"}, "a switch that is nothing": {"warm_start": None},
      "a source nobody knows": {"car_state_from": "replay"}, "a source that is a switch": {"car_state_from": False},
      "params that are a list": {"params": ["a"]}, "params that are a number": {"params": 3},
    }
    for name, extra in cases.items():
      with self.subTest(case=name), self.assertRaises(manifest.ManifestError):
        self.load(**extra)
    with self.assertRaises(manifest.ManifestError):
      self.load({"defaults": {"pre_roll_s": -5}})

  def test_a_limit_is_a_limit_and_a_name_is_a_name_the_gate_has(self):
    limit, known = {"max": 180.0}, "angle_cmd_rate_peak"
    # what is fine: limits and tolerances on metrics the gate has, settings as numbers among bounds
    self.load({"bounds": {"crawl": {known: limit, "steer_limit_deg": 90}}, "recorded_bounds": {"crawl": {"wheel_rate_peak": limit}},
               "tolerances": {"wire_angle_diff_p95abs": 0.5}, "note": "x"},
              bounds={known: limit, "min_stop_gap_m": 2.0, "lead_contact": {"max": 0, "optional": True}}, tolerances={known: 5})
    cases = {
      "a number where a limit belongs": {"bounds": {known: 180}},
      "a number where a limit belongs, at zero": {"bounds": {known: 0}},
      "a setting nobody knows": {"bounds": {"steer_limit_degs": 90}},
      "a setting given as a limit": {"bounds": {"steer_limit_deg": {"max": 90}}},
      "a setting that is a text": {"bounds": {"steer_limit_deg": "90"}},
      "a limit on a metric nobody knows": {"bounds": {"angle_cmd_rate_peek": limit}},
      "a tolerance on a metric nobody knows": {"tolerances": {"wire_angle_dif_p95abs": 0.5}},
      "a tolerance on a setting": {"tolerances": {"steer_limit_deg": 90}},
      "a scenario key nobody knows": {"tolerance": {known: 5}},
      "a tolerance on a metric of the recording": {"tolerances": {"wheel_rate_peak": 5}},
      "a limit for a build on a metric of the recording": {"bounds": {"wheel_rate_peak": limit}},
    }
    for name, extra in cases.items():
      with self.subTest(case=name, where="the scenario"), self.assertRaises(manifest.ManifestError):
        self.load(**extra)
    tops = {
      "a number where a limit belongs": {"bounds": {"crawl": {known: 180}}},
      "a setting nobody knows": {"bounds": {"crawl": {"steer_limit_degs": 90}}},
      "a limit on a metric nobody knows": {"bounds": {"crawl": {"angle_cmd_rate_peek": limit}}},
      "a recorded limit that is a number": {"recorded_bounds": {"crawl": {"wheel_rate_peak": 180}}},
      "a recorded limit on a metric nobody knows": {"recorded_bounds": {"crawl": {"wheel_rate_peek": limit}}},
      "a setting among recorded limits": {"recorded_bounds": {"crawl": {"steer_limit_deg": 90}}},
      "a tolerance on a metric nobody knows": {"tolerances": {"wire_angle_dif_p95abs": 0.5}},
      "a tolerance on a metric of the recording": {"tolerances": {"wheel_rate_peak": 5}},
      "a tolerance on another metric of the recording": {"tolerances": {"lane_eligible_s": 1}},
      "a limit for a build on a metric of the recording": {"bounds": {"crawl": {"wheel_reversals": limit}}},
      "a limit for the recording on a metric of a build": {"recorded_bounds": {"crawl": {known: limit}}},
      "a limit for a build on a metric of the two builds together": {"bounds": {"crawl": {"wire_angle_diff_p95abs": limit}}},
      "the same, and optional": {"bounds": {"crawl": {"lat_active_mismatch_share": {"max": 0.1, "optional": True}}}},
      "tolerances misspelt": {"tolerancs": {known: 5}},
      "bounds misspelt": {"bound": {"crawl": {known: limit}}},
      "a default nobody knows": {"defaults": {"pre_rol_s": 5}},
    }
    for name, top in tops.items():
      with self.subTest(case=name, where="the manifest"), self.assertRaises(manifest.ManifestError):
        self.load(top)

  def test_every_metric_the_gate_works_out_can_be_named(self):
    names = set()
    for kind, maker, extra in (("lane_keep", drive, {}), ("red_light", stop, {"stop_gap_m": 5.0}), ("stopped_lead", lead_stop, {}),
                               ("crawl", drive, {}), ("green_light", stop, {}), ("control", drive, {}), ("sharp_turn", drive, {}),
                               ("stop_sign", stop, {"stop_gap_m": 5.0})):
      t, arrays = maker()
      result = evaluate(scenario(kind, t, **extra), arrays, arrays)
      names |= {m["metric"] for m in result["metrics"]} | {c["metric"] for c in result["checks"]} | set(result["recorded"])
    self.assertGreater(len(names), 60)
    self.assertEqual(sorted(names - compare.KNOWN_METRICS - set(compare.SETTINGS)), [])

  def test_what_is_of_the_recording_and_what_is_of_a_build(self):
    # a tolerance or a limit is accepted only where the comparison would use it: the two lists are what the
    # comparison works out, per build and from the recording, and no name is in both
    per_build, recorded = set(), set()
    for kind, maker, extra in (("lane_keep", drive, {}), ("red_light", stop, {"stop_gap_m": 5.0}), ("stopped_lead", lead_stop, {}),
                               ("crawl", drive, {}), ("green_light", stop, {}), ("control", drive, {}), ("sharp_turn", drive, {}),
                               ("stop_sign", stop, {"stop_gap_m": 5.0})):
      t, arrays = maker()
      result = evaluate(scenario(kind, t, **extra), arrays, arrays)
      per_build |= {m["metric"] for m in result["metrics"]}
      recorded |= set(result["recorded"])
    self.assertEqual(recorded, set(compare.RECORDED_METRICS))
    self.assertEqual(per_build - compare.BUILD_METRICS, set())
    # a metric of the two builds together has one value for the pair: it is in neither build's own, a limit
    # of one build's replay would be held against nothing, and how far apart the builds may be is its tolerance
    self.assertGreater(len(compare.PAIRED), 20)
    self.assertLessEqual(compare.PAIRED, set(compare.TOLERANCES))
    self.assertFalse(compare.PAIRED & compare.RECORDED_METRICS)
    for name in sorted(compare.PAIRED):
      with self.subTest(metric=name), self.assertRaises(manifest.ManifestError):
        manifest.check_limits("a scenario", {name: {"max": 1.0}})
      manifest.check_tolerances("a scenario", {name: 1.0})
    self.assertEqual(per_build & recorded, set())
    self.assertEqual(set(compare.TOLERANCES) - compare.BUILD_METRICS, set())
    built_in = {name for limits in compare.BOUNDS.values() for name in limits} - set(compare.SETTINGS)
    self.assertEqual(built_in - compare.BUILD_METRICS, set())
    self.assertEqual({name for limits in compare.RECORDED_BOUNDS.values() for name in limits} - compare.RECORDED_METRICS, set())
    # a tolerance on a metric of a build that has no built-in one is taken, and then it is compared
    t, arrays = drive()
    moved = copy(arrays)
    moved["out/vehicleParameters/steerRatio"] = arrays["out/vehicleParameters/steerRatio"] + 1.0
    sc = scenario("lane_keep", t)
    self.assertEqual(metric(evaluate(sc, arrays, moved), "steer_ratio_end")["status"], "info")
    self.assertEqual(metric(evaluate({**sc, "tolerances": {"steer_ratio_end": 0.5}}, arrays, moved), "steer_ratio_end")["status"], "moved")
    # and every built-in tolerance and limit is on a name a manifest could use as well
    built_in = set(compare.TOLERANCES) | {name for table in (compare.BOUNDS, compare.RECORDED_BOUNDS) for limits in table.values() for name in limits}
    self.assertEqual(sorted(built_in - compare.KNOWN_METRICS - set(compare.SETTINGS)), [])


class TestFailedReplaysKeepTheRoad(TestNotRunKeepsTheRoad):
  """Both replays of a scenario failed, after their workers had read the recording. What the truck did on the
  road is still reported, from what a worker kept of the recording before it failed, and only if that is whole."""
  test_the_recorded_miss_is_kept_whichever_worker_failed = None
  test_the_recorded_miss_is_kept_when_one_output_cannot_be_opened = None

  def test_both_workers_failed_after_they_read_the_recording(self):
    for fake in ("fail-after:*", "error-after:*"):
      for extra in ((), ("--strict",)):
        with self.subTest(fake=fake, strict=bool(extra)):
          code, data, text = self.run_with(fake, *extra)
          result = data["results"][0]
          self.assertEqual((code, data["verdict"], result["verdict"]), (2, "NOT RUN", "NOT RUN"))
          self.assertEqual([(m["metric"], m["by"]) for m in result["recorded_out_of_bounds"]], [("lane_eligible_s", "baseline")])
          self.assertEqual(data["counts"]["recorded_out_of_bounds"], 1)
          self.assertIn("out of bounds in the recording: lane_eligible_s", text)
          # nothing of a failed replay is kept for a later run to reuse
          kept = sorted(p.name for p in (self.root / "out" / "work").rglob("*.npz"))
          self.assertEqual(kept, [])

  def test_a_worker_that_died_while_it_replayed_left_a_receipt_for_what_it_had_read(self):
    # killed outright: no result at all. What it kept of the recording is vouched for by the receipt it wrote
    # when it had read it, of this run and naming these bytes.
    for extra in ((), ("--strict",), ("--release",), ("--release", "--strict")):
      with self.subTest(extra=extra):
        code, data, text = self.run_with("die-after:*", *extra)
        result = data["results"][0]
        self.assertEqual((code, result["verdict"]), (2, "NOT RUN"))
        self.assertIn("status -9", result["error"])
        self.assertEqual([(m["metric"], m["by"]) for m in result["recorded_out_of_bounds"]], [("lane_eligible_s", "baseline")])
        self.assertIn("out of bounds in the recording: lane_eligible_s", text)
        self.assertEqual(sorted(p.name for p in (self.root / "out" / "work").rglob("*.npz")), [])
    # one of the two died, the other failed and said so: either's word on the recording does
    code, data, _ = self.run_with("die-after:same")
    self.assertEqual([m["metric"] for m in data["results"][0]["recorded_out_of_bounds"]], ["lane_eligible_s"])

  def test_a_receipt_vouches_only_for_the_bytes_it_names_in_the_run_it_is_of(self):
    for fake in ("die-after-other:*", "die-after-old:*", "no-receipt:*"):
      with self.subTest(fake=fake):
        code, data, _ = self.run_with(fake)
        result = data["results"][0]
        self.assertEqual((code, result["verdict"], result["recorded_out_of_bounds"]), (2, "NOT RUN", []))

  def test_what_a_failed_worker_kept_is_taken_only_if_it_is_whole_and_of_this_recording(self):
    for fake in ("error-after-other:*", "error-after-changed:*", "kill:*"):
      with self.subTest(fake=fake):
        code, data, _ = self.run_with(fake)
        result = data["results"][0]
        self.assertEqual((code, result["verdict"], result["recorded_out_of_bounds"]), (2, "NOT RUN", []))

  def test_the_report_names_the_recording_bytes_that_were_replayed(self):
    digest_ = hashlib.sha256((self.root / "segment.bin").read_bytes()).hexdigest()
    _, data, _ = self.run_with(":")
    self.assertEqual(data["results"][0]["recording_sha256"], [digest_])
    _, data, _ = self.run_with("fail-after:same")
    self.assertEqual(data["results"][0]["recording_sha256"], [digest_])
    _, data, _ = self.run_with("kill:*")  # no worker read it: nothing is named
    self.assertIsNone(data["results"][0]["recording_sha256"])


class TestTheTreeIsStillTheBuild(RunnerCase):
  """A build is named by what its tree was when the gate started. A result is taken as that build's, and kept
  for later runs, only if the tree is read again after the replay and is still that."""
  TREES = ()

  def setUp(self):
    super().setUp()
    for name in ("same", "same2"):
      make_checkout(self.root / name, **{".gitignore": "__pycache__/\n"})
      self.make_tree(self.root / name)
      git(self.root / name, "add", "-A")
      git(self.root / name, "commit", "-q", "-m", "environment")

  def kept(self):
    return sorted(p.parent.parent.name for p in (self.root / "out" / "work").rglob("signals.npz"))

  def test_a_tree_that_changes_while_its_replay_runs(self):
    for fake in ("edit-tree:same2", "new-file:same2"):
      for extra in ((), ("--strict",), ("--release",), ("--release", "--strict")):
        with self.subTest(fake=fake, extra=extra):
          shutil.rmtree(self.root / "out", ignore_errors=True)
          git(self.root / "same2", "checkout", "-q", "--", ".")
          git(self.root / "same2", "clean", "-qfd")
          code, data = self.gate("same2", "--reuse", *extra, ids=("one",), fake=fake)
          result = data["results"][0]
          self.assertEqual((code, result["verdict"]), (2, "NOT RUN"))
          self.assertIn("candidate: " + run.TREE_CHANGED, result["error"])
          # the baseline's replay is its own and is kept; nothing of the candidate's is
          self.assertEqual(self.kept(), ["baseline"])
          self.assertFalse(data["builds"]["candidate"]["dirty"])  # the report names the build the gate was started on

  def test_a_tree_that_did_not_change_is_taken_and_kept(self):
    code, data = self.gate("same2", "--reuse", ids=("one",))
    self.assertEqual((code, data["results"][0]["verdict"], self.kept()), (0, "PASS", ["baseline", "candidate"]))

  def test_a_kept_result_is_not_taken_for_a_tree_that_changed_after_the_gate_started(self):
    code, data = self.gate("same2", "--reuse", ids=("one",))
    self.assertEqual((code, data["run"]["reused"]), (0, 0))
    described = run.describe_build

    def describe(spec, role):
      build = described(spec, role)
      if role == "candidate":  # changed right after the gate read the tree, before any result is looked up
        (self.root / "same2" / "code.py").write_text("x = 99\n")
      return build

    with mock.patch.object(run, "describe_build", describe):
      code, data = self.gate("same2", "--reuse", ids=("one",))
    result = data["results"][0]
    self.assertEqual((code, result["verdict"], data["run"]["reused"]), (2, "NOT RUN", 1))
    self.assertIn(run.TREE_CHANGED, result["error"])

  def test_reading_the_tree_again(self):
    tree = self.root / "same"
    build = run.describe_build(f"{tree}=old", "baseline")
    self.assertIsNone(run.tree_changed(build))
    (tree / "__pycache__").mkdir()
    (tree / "__pycache__" / "x.pyc").write_bytes(b"what git ignores is not seen")
    self.assertIsNone(run.tree_changed(build))
    changes = {
      "a tracked file edited": lambda: (tree / "code.py").write_text("x = 3\n"),
      "a file added": lambda: (tree / "new.py").write_text("z = 1\n"),
      "a commit made": lambda: git(tree, "commit", "-q", "--allow-empty", "-m", "another"),
    }
    for name, change in changes.items():
      with self.subTest(case=name):
        change()
        self.assertEqual(run.tree_changed(build), run.TREE_CHANGED)
        git(tree, "reset", "-q", "--hard", build["commit"])
        git(tree, "clean", "-qfd")
        self.assertIsNone(run.tree_changed(build))
    # a build described by something else than this gate has nothing to be held against
    self.assertIsNone(run.tree_changed({"role": "baseline", "tree": str(tree)}))


class TestAResultThatDoesNotSayHowItStarted(RunnerCase):
  """A replay's result says whether it started in the recorded state. One that does not say is not one that did."""
  TREES = ()

  def setUp(self):
    super().setUp()
    for name in ("same", "same2"):  # builds whose results can be kept: checkouts, with nothing uncommitted
      make_checkout(self.root / name, **{".gitignore": "__pycache__/\n"})
      self.make_tree(self.root / name)
      git(self.root / name, "add", "-A")
      git(self.root / name, "commit", "-q", "-m", "environment")

  def test_a_fresh_result_without_it_is_not_judged(self):
    for extra in ((), ("--strict",)):
      with self.subTest(extra=extra):
        shutil.rmtree(self.root / "out", ignore_errors=True)
        code, data = self.gate("same2", *extra, ids=("one",), fake="no-start-report:*")
        result = data["results"][0]
        self.assertEqual((code, result["verdict"]), (2, "INVALID"))
        self.assertTrue(any(run.NO_START_REPORT in why for why in result["invalid"]), result["invalid"])
    # one build's result says it and the other's does not: still not judged
    shutil.rmtree(self.root / "out", ignore_errors=True)
    code, data = self.gate("same2", ids=("one",), fake="no-start-report:same2")
    self.assertEqual((code, data["results"][0]["verdict"]), (2, "INVALID"))

  def test_a_kept_result_without_it_is_replayed_again_and_never_clears_the_rejection(self):
    code, data = self.gate("same2", "--reuse", ids=("one",), fake="unsettled:*")
    self.assertEqual((code, data["results"][0]["verdict"]), (2, "INVALID"))
    started = len(self.started())
    kept = sorted((self.root / "out" / "work").rglob("meta.json"))
    self.assertEqual(len(kept), 2)
    for path in kept:  # the entry is gone from what was kept: by an older gate, or by hand
      meta = json.loads(path.read_text())
      del meta["unsettled"]
      path.write_text(json.dumps(meta))
    # the workers still start their replays unsettled: the kept results are not taken, and the verdict stands
    code, data = self.gate("same2", "--reuse", ids=("one",), fake="unsettled:*")
    self.assertEqual((code, data["results"][0]["verdict"], data["run"]["reused"]), (2, "INVALID", 0))
    self.assertEqual(len(self.started()), started + 2)
    # and a kept result that says it in another shape is no better
    for path in sorted((self.root / "out" / "work").rglob("meta.json")):
      meta = json.loads(path.read_text())
      path.write_text(json.dumps({**meta, "unsettled": "no"}))
    code, data = self.gate("same2", "--reuse", ids=("one",), fake="unsettled:*")
    self.assertEqual((data["results"][0]["verdict"], data["run"]["reused"]), ("INVALID", 0))
    # what says it is taken as before
    code, data = self.gate("same2", "--reuse", ids=("one",), fake="unsettled:*")
    self.assertEqual((data["results"][0]["verdict"], data["run"]["reused"]), ("INVALID", 2))

  def test_what_a_result_says_about_its_start(self):
    self.assertEqual(run.unsettled({"unsettled": []}), [])
    self.assertEqual(run.unsettled({"unsettled": ["why"]}), ["why"])
    for said in ({}, {"unsettled": None}, {"unsettled": "no"}, {"unsettled": False}, {"unsettled": [1]}, {"unsettled": {}}):
      with self.subTest(said=said):
        self.assertEqual(run.unsettled(said), [run.NO_START_REPORT])


class TestANumberNobodyToldOf(RunnerCase):
  """The car's number run together with other letters has no shape to know it by. It is taken out by value,
  and where the value is not known, every run of letters and digits long enough to hold it is withheld."""
  VIN = "XXXXXXXXXXX000001"
  INSIDE = f"truck{VIN}x"

  def test_text_about_a_car_whose_number_is_not_known(self):
    commit, digest_ = "abc1234" + "0" * 33, hashlib.sha256(b"x").hexdigest()
    text = worker.redact_unknown(f"cwd /data/{self.INSIDE}/run at {commit} ({digest_}) for {self.VIN} and Route0123456789abcdefXYZ")
    self.assertNotIn(self.VIN, text)
    self.assertEqual(text, f"cwd /data/[withheld]/run at {commit} ({digest_}) for [VIN] and [withheld]")
    # short names and words stay, however long a word is: a number has digits
    plain = "card saw lane-keep-7-of-12 on bus 0: ModuleNotFoundError in SomeVeryLongClassNameOfTheBuild"
    self.assertEqual(worker.redact_unknown(plain), plain)
    self.assertEqual(report.clean({self.INSIDE: [self.INSIDE, 1.5]}, (), unknown=True), {"[withheld]": ["[withheld]", 1.5]})
    self.assertEqual(report.clean({"note": self.INSIDE}, ()), {"note": self.INSIDE})  # by shape alone it is not found: hence the above

  def log(self, *lines, key=("segment",)):
    recordings = run.Recordings()
    path = self.root / "worker.log"
    run.copy_redacted(io.BytesIO("".join(lines).encode()), path, recordings, key)
    return path.read_text(), recordings

  def test_what_a_worker_prints_before_it_names_the_number(self):
    tells = run.SECRETS_LINE + json.dumps([self.VIN]) + "\n"
    text, recordings = self.log(f"cwd /data/{self.INSIDE}/run\n", tells, f"card saw {self.INSIDE}\n")
    self.assertNotIn(self.VIN, text)
    self.assertEqual(text, "cwd /data/[withheld]/run\ncard saw truck[redacted]x\n")
    # the line clears what this worker writes; that the run knows the car is settled when the worker has ended
    self.assertEqual((recordings.knows(("segment",)), recordings.unidentified), (False, 0))

  def test_a_worker_that_never_names_it(self):
    text, recordings = self.log(f"cwd /data/{self.INSIDE}/run\n", f"could not read {self.INSIDE}\n")
    self.assertNotIn(self.VIN, text)
    self.assertFalse(recordings.knows(("segment",)))
    # a line that only looks like the worker's is not one
    text, recordings = self.log(run.SECRETS_LINE + "not json\n", f"card saw {self.INSIDE}\n")
    self.assertNotIn(self.VIN, text)
    self.assertFalse(recordings.knows(("segment",)))

  def test_a_car_without_a_number_is_not_a_car_whose_number_is_known(self):
    # The recording gives no number for the car. That is not a number to look for: what is written stays as
    # careful as before the worker said so, and the car does not count as one whose number the run knows.
    for said in ("[]", '[""]', '["abc"]', "[null]", '"XXXXXXXXXXX000001"', "{}"):
      with self.subTest(said=said):
        text, recordings = self.log(run.SECRETS_LINE + said + "\n", f"card saw {self.INSIDE}\n", "an ordinary line stays\n")
        self.assertEqual((text, recordings.knows(("segment",))), ("card saw [withheld]\nan ordinary line stays\n", False))
    # a number, and from then on it is looked for by value: other long names are written as they are
    text, recordings = self.log(run.SECRETS_LINE + json.dumps([self.VIN]) + "\n", f"card saw {self.INSIDE} on Route0123456789abcdefXYZ\n")
    self.assertEqual((self.VIN in text, "Route0123456789abcdefXYZ" in text, recordings.knows(("segment",))), (False, True, False))

  def run_labelled(self, fake):
    out = self.root / "out"
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"GATE_FAKE": fake, "GATE_FAKE_SAYS": self.INSIDE}):
      code = run.main(["--manifest", self.manifest("one"), "--baseline", f"{self.root / 'same'}=old-{self.INSIDE}",
                       "--candidate", f"{self.root / 'same2'}=new", "--out", str(out), "--jobs", "2"])
    written = [p.read_text(errors="replace") for p in out.rglob("*") if p.is_file()] + [str(p) for p in out.rglob("*")]
    return code, json.loads((out / "report.json").read_text()), written

  def test_a_run_no_worker_told_the_number(self):
    # both workers fail before they read the car, with its number in what they print, keep and report
    code, data, written = self.run_labelled("says:*")
    self.assertEqual(code, 2)
    for text in written:
      self.assertNotIn(self.VIN, text)
    self.assertTrue(any("the recorded car could not be read for 1 recordings" in w for w in data["warnings"]))
    self.assertEqual(data["builds"]["baseline"]["label"], "old-[withheld]")
    self.assertIsNone(report.pair_problem(self.root / "out"))

  def test_a_run_whose_workers_never_say_whether_they_read_the_car(self):
    code, data, written = self.run_labelled("car-not-read:*")
    self.assertEqual((code, data["verdict"]), (0, "PASS"))
    for text in written:
      self.assertNotIn(self.VIN, text)
    self.assertTrue(any("the recorded car could not be read for 1 recordings" in w for w in data["warnings"]))

  def test_a_run_that_was_told_keeps_what_it_can(self):
    with mock.patch.dict(os.environ, {"GATE_FAKE_CAR": self.VIN}):
      code, data, written = self.run_labelled(":")
    self.assertEqual(code, 0)
    self.assertFalse([w for w in data["warnings"] if "could not be read" in w])
    for text in written:
      self.assertNotIn(self.VIN, text)
    self.assertEqual(data["builds"]["baseline"]["label"], "old-truck[redacted]x")


class TestTheTextSaysWhatTheReportHolds(unittest.TestCase):
  def report(self, name):
    return TestReportPair("report").report(name)

  def test_a_text_that_was_changed_after_the_run(self):
    with tempfile.TemporaryDirectory() as d:
      out = Path(d)
      report.write(self.report("one"), out)
      self.assertIsNone(report.pair_problem(out))
      whole = (out / "report.md").read_text()
      changed = {"a verdict": whole.replace("PASS", "FAIL", 1) if "PASS" in whole else whole.replace("FAIL", "PASS", 1),
                 "a line added": whole.replace("\n", "\nall good\n", 1), "a line dropped": "\n".join(whole.split("\n")[1:])}
      for name, text in changed.items():
        with self.subTest(case=name):
          self.assertNotEqual(text, whole)
          (out / "report.md").write_text(text)
          self.assertIn("is not the text this report.json is written out as", report.pair_problem(out) or "")
          with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.main(["--check-report", d]), 2)
      (out / "report.md").write_text(whole)
      self.assertIsNone(report.pair_problem(out))
      # a report.json changed to fit a text would have another digest than the text names
      data = json.loads((out / "report.json").read_text())
      data["verdict"] = "PASS" if data["verdict"] != "PASS" else "FAIL"
      (out / "report.json").write_text(json.dumps(data, indent=1, sort_keys=True))
      self.assertIn("another report.json", report.pair_problem(out) or "")
      # and one that is no report at all is said to be none
      (out / "report.json").write_text("[]")
      (out / "report.md").write_text(whole.split("`report.json` of this run")[0] + f"`report.json` of this run: sha256 `{hashlib.sha256(b'[]').hexdigest()}`\n")
      self.assertIn("cannot be read as a report", report.pair_problem(out) or "")


@unittest.skipUnless(os.environ.get("RIVPILOT_GATE_PUBLIC_SEGMENT"), "set RIVPILOT_GATE_PUBLIC_SEGMENT=1 to replay a public segment (built tree and network)")
class TestPublicSegment(unittest.TestCase):
  """A real replay of a public recording of this car: a stock truck steered through the torque overlay, with
  the car's own cruise control. The recording carries a platform name from before the platform was renamed."""
  SEGMENT = "https://commadataci.blob.core.windows.net/openpilotci/regen5FCAC896BBE/2025-04-08--23-13-35/0/rlog.zst"
  # The first segment of a public drive of this car, as its device recorded it: it holds the mark of the drive's
  # start. The replay of it begins before that mark (the pre-roll reaches back past the first message).
  FROM_START = "https://commadataci.blob.core.windows.net/openpilotci/bc095dc92e101734/000000db--ee9fe46e57/0/rlog.zst"

  @classmethod
  def setUpClass(cls):
    cls.dir = tempfile.TemporaryDirectory()
    cls.addClassCleanup(cls.dir.cleanup)
    d = Path(cls.dir.name)
    scenario = {"kind": "control", "segments": [cls.SEGMENT], "window": [16895, 16935]}
    (d / "manifest.json").write_text(json.dumps({"version": 1, "name": "public", "defaults": {"pre_roll_s": 10, "post_roll_s": 1}, "scenarios": [
      {**scenario, "id": "public-rivian", "fingerprint": "RIVIAN_R1"}, {**scenario, "id": "public-rivian-wrong-car", "fingerprint": "NOT_THIS_CAR"},
      {"kind": "control", "id": "public-rivian-from-start", "fingerprint": "RIVIAN_R1", "segments": [cls.FROM_START], "window": [16850, 16878],
       "pre_roll_s": 32.5}]}))
    with contextlib.redirect_stdout(io.StringIO()):
      cls.code = run.main(["--manifest", str(d / "manifest.json"), "--baseline", str(run.ROOT), "--candidate", str(run.ROOT),
                           "--out", str(d / "out"), "--jobs", "2"])
    cls.data = json.loads((d / "out" / "report.json").read_text())
    cls.results = {r["id"]: r for r in cls.data["results"]}
    cls.work = d / "out" / "work"

  def test_a_build_against_itself_passes_and_compares_what_went_on_the_wire(self):
    result = self.results["public-rivian"]
    # The segment begins mid-drive, and this build's planner makes a camera reader: what that reader held when
    # the replay begins is not known, so the scenario is not judged. Nothing else is held against it, and
    # everything is still compared.
    self.assertEqual((result["verdict"], result["moved"]), ("INVALID", []))
    history = worker.NO_HISTORY + "the replay does not begin where the drive began, so what the camera reader held when it begins is not known"
    self.assertEqual(result["invalid"], [f"{role}: the replay did not start in the recorded state: {history}" for role in ("baseline", "candidate")])
    # the replay produced the planner, the radar and the learner
    compared = {m["metric"] for m in result["metrics"] if m["status"] == "same"}
    self.assertLessEqual({"plan_accel_min", "lead_present_share", "angle_offset_deg_end", "curvature_abs_peak"}, compared)
    # and frames were sent, read with the DBC, and compared: channel, size and sign of the steering torque
    self.assertLessEqual({"torque_channel_share", "torque_cmd_peak", "wire_torque_diff_median", "wire_torque_diff_p95abs",
                          "wire_torque_sign_mismatch_share", "torque_channel_mismatch_share", "lat_active_mismatch_share"}, compared)
    values = {m["metric"]: m for m in result["metrics"]}
    self.assertGreater(values["torque_channel_share"]["candidate"], 0.5)
    self.assertGreater(values["torque_cmd_peak"]["candidate"], 0.0)
    for role in ("baseline", "candidate"):
      with self.subTest(role=role):
        meta = json.loads((self.work / role / "public-rivian" / "meta.json").read_text())
        self.assertEqual((meta["brand"], meta["recorded_fingerprint"], meta["fingerprint"], meta["replayed_fingerprint"]),
                         ("rivian", "RIVIAN_R1_GEN1", "RIVIAN_R1", "RIVIAN_R1"))
        self.assertEqual((meta["wire"], bool(meta["dbc"])), (["accel", "angle", "torque"], True))
        # every process started with the CarParams the replayed card published
        self.assertEqual(set(meta["car_params_given"]), {"radard", "plannerd", "controlsd", "paramsd"})
        self.assertTrue(all(given == meta["car_params"] for given in meta["car_params_given"].values()))
        self.assertEqual(set(meta["car_params"]), {"CarParams", "CarParamsSP"})
        # the processes' results were collected as their cycles ended, and none turned up late
        self.assertGreater(meta["cycles"], 10000)
        # the engine's own step ran for each of them, and its CarParams was kept out of their params
        self.assertEqual(set(meta["car_params_withheld"]), set(meta["car_params_given"]))
        self.assertTrue(all(keys == ["CarParams", "CarParamsSP"] for keys in meta["car_params_withheld"].values()))
        with np.load(self.work / role / "public-rivian" / "signals.npz", allow_pickle=False) as signals:
          for prefix in ("log", "out"):
            frames = signals[f"{prefix}/wire/torque/ok"]
            self.assertGreater(len(frames), 1000)
            self.assertTrue(np.all(frames == 1.0))                                      # length and checksum of every frame
            self.assertTrue(set(np.unique(signals[f"{prefix}/wire/torque/enable"])) <= {0.0, 1.0})
          sent, logged = signals["out/wire/torque/cmd"], signals["log/wire/torque/cmd"]
          self.assertGreater(float(np.max(np.abs(sent))), 0.0)
          self.assertGreater(float(np.max(np.abs(logged))), 0.0)

  def test_a_recording_of_another_car_than_the_manifest_names_is_not_run(self):
    result = self.results["public-rivian-wrong-car"]
    self.assertEqual(result["verdict"], "NOT RUN")
    for role in ("baseline", "candidate"):
      self.assertIn(f"{role}: RuntimeError: this build identifies the car as RIVIAN_R1, the manifest expects NOT_THIS_CAR", result["error"])
      self.assertFalse((self.work / role / "public-rivian-wrong-car" / "signals.npz").exists())
    self.assertEqual((self.code, self.data["verdict"], self.data["counts"]["pass"], self.data["counts"]["invalid"], self.data["counts"]["not_run"]),
                     (2, "NOT RUN", 1, 1, 1))

  def test_a_drive_replayed_from_its_start_is_judged(self):
    """The same build against itself on a recording that begins where its drive began: the planner makes its
    camera reader, the reader is fed the recorded CAN on the replay's clock, the history is whole, and the
    scenario passes. In both builds, by what each replay wrote down itself."""
    result = self.results["public-rivian-from-start"]
    self.assertEqual((result["verdict"], result["validity"], result["moved"], result["invalid"]), ("PASS", "PASS", [], []))
    for role in ("baseline", "candidate"):
      with self.subTest(role=role):
        meta = json.loads((self.work / role / "public-rivian-from-start" / "meta.json").read_text())
        self.assertEqual((meta["status"], meta["unsettled"]), ("ok", []))
        feed = [n for n in meta["notes"] if n.startswith("camera feed: the planner's reader drained the recorded CAN in ")]
        self.assertEqual(len(feed), 1)
        self.assertGreater(int(feed[0].split(" in ")[1].split(" cycles")[0]), 1000)
        self.assertIn("camera history: the replay begins where the drive began and holds it whole up to its end, the car's messages included", meta["notes"])


class FakeSignal:
  """One byte of a frame, as the DBC library describes a signal."""
  is_signed = False
  size = 8
  factor = 1.0
  offset = 0.0

  def __init__(self, byte, checksum=False):
    self.byte = byte
    if checksum:
      self.calc_checksum = lambda address, sig, dat: (sum(dat[1:]) + address) & 0xFF

  def get_raw_value(self, dat):
    return dat[self.byte]


class FakeDBC:
  def __init__(self, *names):
    sigs = {"CHECKSUM": FakeSignal(0, checksum=True), "ENABLE": FakeSignal(1), "CMD": FakeSignal(2)}
    self.name_to_msg = {name: types.SimpleNamespace(address=0x100 + i, size=4, sigs=sigs) for i, name in enumerate(names)}


PROFILE = {"signals": {"steer": {"message": "STEER", "bus": 0, "fields": {"enable": "ENABLE", "cmd": "CMD"}, "enable_on": [1], "enable_off": [0]}}}


def frame(enable, cmd, address=0x100, src=0, length=4, checksum=None):
  body = [enable, cmd] + [0] * (length - 3)
  first = (sum(body) + address) & 0xFF if checksum is None else checksum
  return types.SimpleNamespace(address=address, src=src, dat=bytes([first, *body]))


class FakeParams:
  def __init__(self, directory, keys=("CarParams", "CarParamsSP")):
    self.directory, self.keys = Path(directory), keys

  def all_keys(self):
    return [k.encode() for k in self.keys]

  def get_param_path(self, key):
    return str(self.directory / key)


class TestWorkerHelpers(unittest.TestCase):
  def test_read_paths(self):
    msg = types.SimpleNamespace(lead=types.SimpleNamespace(present=True), lines=[types.SimpleNamespace(y=[0.5, 1.5])], probs=[0.25, 0.75])
    self.assertEqual(worker.read(msg, "lead.present|status"), 1.0)
    self.assertEqual(worker.read(msg, "lead.status|present"), 1.0)
    self.assertEqual(worker.read(msg, "lines[0].y[1]"), 1.5)
    self.assertEqual(worker.read(msg, "probs[1]"), 0.75)
    with self.assertRaises(AttributeError):
      worker.read(msg, "lead.status")

  def test_identification_numbers_are_taken_out_of_text(self):
    self.assertEqual(worker.redact("card: VIN XXXXXXXXXXX000001 seen, again XXXXXXXXXXX000001."), "card: VIN [VIN] seen, again [VIN].")
    self.assertEqual(worker.redact("an odd one: ABC123XYZ", secrets=["ABC123XYZ", "", None, "ab"]), "an odd one: [redacted]")
    # a commit, a digest and an ordinary word are left alone
    plain = "commit 2fdc3a4a167282fd76dd8bbd360fdff69632b9bc, key 3c144ef78d0799ea, 12345678901234567, longitudinalPlanSP"
    self.assertEqual(worker.redact(plain), plain)

  def test_a_file_is_written_whole_or_not_at_all(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "meta.json"
      path.write_bytes(b"old")
      with mock.patch.object(worker.os, "replace", side_effect=OSError("disk")), self.assertRaises(OSError):
        worker.write_atomic(path, b"new")
      self.assertEqual(path.read_bytes(), b"old")
      worker.write_atomic(path, b"new")
      self.assertEqual(path.read_bytes(), b"new")

  def test_a_series_comes_from_one_stage(self):
    arrays = {"out/carControl/t": 1}
    worker.merge_stage(arrays, {"out/vehicleParameters/t": 2}, ["paramsd"])
    self.assertEqual(set(arrays), {"out/carControl/t", "out/vehicleParameters/t"})
    with self.assertRaisesRegex(RuntimeError, "already produced: out/carControl/t"):
      worker.merge_stage(arrays, {"out/carControl/t": 3}, ["controlsd"])


class TestWireDecoder(unittest.TestCase):
  def decode(self, *frames, valid=True, whole=False):
    series = worker.Series("out")
    wire = worker.WireDecoder(PROFILE, "fake", dbc=FakeDBC("STEER"))
    wire.decode(series, 1.0, frames, valid)
    # the last column says whether the message that carried the frame was marked valid
    return [list(row[1:] if whole else row[1:-1]) for row in series.rows.get("steer", [])], wire

  def test_a_frame_keeps_whether_its_message_was_marked_valid(self):
    for valid, expected in ((True, 1.0), (False, 0.0), (None, 0.0), (1, 0.0), ("yes", 0.0)):
      with self.subTest(valid=valid):
        rows, _ = self.decode(frame(1, 40), frame(0, 41), valid=valid, whole=True)
        self.assertEqual(rows, [[1.0, 40.0, 1.0, expected], [0.0, 41.0, 1.0, expected]])
    # a caller that does not say is not taken to have said yes
    series, wire = worker.Series("out"), worker.WireDecoder(PROFILE, "fake", dbc=FakeDBC("STEER"))
    wire.decode(series, 1.0, [frame(1, 40)])
    self.assertEqual(series.rows["steer"][0][-1], 0.0)

  def test_extraction_keeps_it_for_every_sendcan_message(self):
    wire = worker.WireDecoder(PROFILE, "fake", dbc=FakeDBC("STEER"))
    msgs = [types.SimpleNamespace(logMonoTime=(1000 + 10 * i) * MS, valid=valid, which=lambda: "sendcan", sendcan=[frame(1, 40 + i)])
            for i, valid in enumerate((True, False, True, None))]
    msgs.append(types.SimpleNamespace(logMonoTime=1040 * MS, which=lambda: "sendcan", sendcan=[frame(1, 44)]))  # says nothing of it
    out = worker.extract(msgs, "out", wire)
    self.assertEqual(out["out/wire/steer/msgValid"].tolist(), [1.0, 0.0, 1.0, 0.0, 0.0])
    self.assertEqual(out["out/wire/steer/enable"].tolist(), [1.0] * 5)  # the frame is kept as it is, with what its message said

  def test_frames_are_read_with_their_enable_and_whether_they_are_sound(self):
    rows, wire = self.decode(frame(1, 40), frame(0, 41), frame(2, 42), frame(3, 43), frame(1, 44, checksum=0), frame(1, 45, length=5),
                             frame(1, 46, address=0x999), frame(1, 47, src=2))
    self.assertEqual(wire.columns(), {"steer": ["enable", "cmd", "ok", "msgValid"]})
    self.assertEqual(wire.names, ["steer"])
    self.assertEqual(rows, [
      [1.0, 40.0, 1.0],   # on
      [0.0, 41.0, 1.0],   # off
      [-1.0, 42.0, 1.0],  # values the profile does not define are neither
      [-1.0, 43.0, 1.0],
      [1.0, 44.0, 0.0],   # wrong checksum
      [1.0, 45.0, 0.0],   # wrong length
    ])                    # and frames of another address or bus are not this signal

  def test_a_profile_the_dbc_cannot_read_is_an_error(self):
    with self.assertRaisesRegex(RuntimeError, "lacks the wire signals of: steer"):
      worker.WireDecoder(PROFILE, "fake", dbc=FakeDBC("OTHER"))
    other_field = {"signals": {"steer": {**PROFILE["signals"]["steer"], "fields": {"enable": "ENABLE", "cmd": "GONE"}}}}
    with self.assertRaisesRegex(RuntimeError, "lacks the wire signals of: steer"):
      worker.WireDecoder(other_field, "fake", dbc=FakeDBC("STEER"))
    with self.assertRaisesRegex(RuntimeError, "names no DBC"):
      worker.WireDecoder(PROFILE, None)

  def test_a_brand_without_a_profile_has_no_wire_signals(self):
    wire = worker.WireDecoder(None, None)
    self.assertEqual((wire.names, wire.columns()), ([], {}))


class EngineParams:
  """The Params the replay engine's own code makes: it writes into the params of the process being started."""
  directory: Path

  def put(self, key, value, block=False):
    (self.directory / key).write_bytes(value)

  def put_bool(self, key, value, block=False):
    self.put(key, b"1" if value else b"0")

  def get(self, key):
    path = self.directory / key
    return path.read_bytes() if path.exists() else None


def new_replay(directory, car_params=None):
  replay = object.__new__(worker.Replay)
  engine = type("Params", (EngineParams,), {"directory": Path(directory)})
  replay.pr = types.SimpleNamespace(Params=engine)  # ty: ignore[invalid-assignment]
  replay.Params = lambda: FakeParams(directory)  # ty: ignore[invalid-assignment]
  replay.car_params = dict(car_params or {})
  replay.given = {}
  replay.withheld = {}
  replay.replayed_fingerprint = None
  return replay


def start_process(replay, root, name, callback, running=None):
  """Start one process the way the engine does: its own params, the process itself, then its init step."""
  directory = Path(root) / name
  directory.mkdir()
  if hasattr(replay.pr, "Params"):
    replay.pr.Params.directory = directory
  replay.Params = lambda: FakeParams(directory)
  process = running(directory) if running else None
  replay.car_params_init(name, callback)(None, None, None, None)
  return process


class WaitingReader(threading.Thread):
  """A process that is already running and takes the first CarParams it finds, as the real ones do."""

  def __init__(self, directory):
    super().__init__(daemon=True)
    self.directory, self.got, self.stop = Path(directory), None, threading.Event()
    self.start()

  def run(self):
    while self.got is None and not self.stop.is_set():
      try:
        self.got = (self.directory / "CarParams").read_bytes() or None
      except OSError:
        pass

  def result(self):
    self.join(5)
    self.stop.set()
    return self.got


class TestCarParams(unittest.TestCase):
  """Every replayed process starts with the CarParams the replayed card published, and with nothing else."""

  def setUp(self):
    d = tempfile.TemporaryDirectory()
    self.addCleanup(d.cleanup)
    self.dir = Path(d.name)

  def test_card_is_waited_for_until_both_are_written(self):
    # the engine returns when CarParams is there; card writes CarParamsSP a moment later
    (self.dir / "CarParams").write_bytes(b"cp")
    late = threading.Timer(0.2, lambda: worker.write_atomic(self.dir / "CarParamsSP", b"sp"))
    late.start()
    self.addCleanup(late.join)
    replay = new_replay(self.dir)
    engine = mock.Mock()
    replay.card_init(engine)("rc", "pm", "msgs", "fingerprint")
    engine.assert_called_once_with("rc", "pm", "msgs", "fingerprint")
    self.assertEqual(replay.car_params, {"CarParams": b"cp", "CarParamsSP": b"sp"})

  def test_a_param_card_never_writes_is_an_error(self):
    (self.dir / "CarParams").write_bytes(b"cp")
    (self.dir / "CarParamsSP").write_bytes(b"")  # created and still empty
    with self.assertRaisesRegex(RuntimeError, "card did not write CarParamsSP within 0 s"):
      worker.read_params(FakeParams(self.dir), ["CarParams", "CarParamsSP"], 0.1)
    # a build that has no such param is not waited for
    replay = new_replay(self.dir)
    replay.Params = lambda: FakeParams(self.dir, keys=("CarParams",))
    replay.card_init(mock.Mock())(None, None, None, None)
    self.assertEqual(replay.car_params, {"CarParams": b"cp"})

  def engine_step(self, replay, log):
    """The engine's own step for a process, written the way the engine writes it: Params of its module."""
    def get_car_params_callback(rc, pm, msgs, fingerprint):
      params = replay.pr.Params()
      params.put("CarParams", b"cp of the engine", block=True)
      params.put("CarParamsSP", b"sp of the engine", block=True)
      params.put_bool("Unrelated", True)
      log.append("ran")
    return get_car_params_callback

  def test_a_waiting_process_never_sees_the_engines_copy_whatever_the_step_is_called(self):
    card = {"CarParams": b"cp of card", "CarParamsSP": b"sp of card"}
    expected = {"CarParams": worker.digest(b"cp of card"), "CarParamsSP": worker.digest(b"sp of card")}
    replay = new_replay(self.dir, card)
    log = []
    plain = self.engine_step(replay, log)

    def renamed_wrapper(*args):  # the same step under another name, as a build that wraps it would have it
      return plain(*args)
    partial = __import__("functools").partial(plain)  # and one that has no name at all
    for name, callback in (("controlsd", plain), ("plannerd", renamed_wrapper), ("radard", partial)):
      with self.subTest(process=name):
        directory = self.dir / name
        reader = start_process(replay, self.dir, name, callback, running=WaitingReader)  # running before its init step
        self.assertEqual(reader.result(), b"cp of card")
        self.assertEqual((directory / "CarParamsSP").read_bytes(), b"sp of card")
        self.assertEqual((directory / "Unrelated").read_bytes(), b"1")  # the rest of the step is left alone
        self.assertEqual(replay.given[name], expected)
        self.assertEqual(replay.withheld[name], ["CarParams", "CarParamsSP"])
    self.assertEqual(log, ["ran"] * 3)
    self.assertTrue(isinstance(replay.pr.Params(), EngineParams))  # the engine has its own Params back

  def test_card_params_go_in_whole_and_carparams_last(self):
    replay = new_replay(self.dir, {"CarParams": b"cp of card", "CarParamsSP": b"sp of card"})
    written = []
    real = worker.write_atomic
    with mock.patch.object(worker, "write_atomic", side_effect=lambda path, data: (written.append(Path(path).name), real(path, data))):
      start_process(replay, self.dir, "radard", None)
    self.assertEqual(written, ["CarParamsSP", "CarParams"])  # the processes wait for CarParams first

  def test_a_copy_that_got_past_is_an_error_not_a_race(self):
    card = {"CarParams": b"cp of card", "CarParamsSP": b"sp of card"}

    def around_the_engine(rc, pm, msgs, fingerprint):  # a step that writes the file itself, past any Params
      (self.dir / "plannerd" / "CarParams").write_bytes(b"cp of the engine")
    replay = new_replay(self.dir, card)
    with self.assertRaisesRegex(RuntimeError, "plannerd had a CarParams before the replayed card's was given to it"):
      start_process(replay, self.dir, "plannerd", around_the_engine)
    self.assertNotIn("plannerd", replay.given)

    # an engine whose module has no Params to withhold from cannot be replayed safely
    replay = new_replay(self.dir, card)
    del replay.pr.Params
    with self.assertRaisesRegex(RuntimeError, "no Params of its own to withhold CarParams from"):
      start_process(replay, self.dir, "controlsd", mock.Mock())
    self.assertFalse((self.dir / "controlsd" / "CarParams").exists())

    # and what is in the params afterwards has to be card's, read back
    replay = new_replay(self.dir, card)
    with mock.patch.object(worker, "write_atomic"), self.assertRaisesRegex(RuntimeError, "radard did not get the CarParams of the replayed card"):
      start_process(replay, self.dir, "radard", None)
    self.assertNotIn("radard", replay.given)

  def test_the_engine_reaches_params_through_its_module(self):
    try:
      from openpilot.selfdrive.test.process_replay import process_replay
    except Exception as e:
      self.skipTest(f"the replay engine does not import here: {e}")
    with worker.withheld(process_replay, worker.CAR_PARAMS_KEYS) as refused:
      self.assertEqual(process_replay.Params.__name__, "Withholding")
    self.assertEqual((refused, process_replay.Params.__name__), ([], "Params"))

  def test_no_process_starts_without_cards_copy(self):
    replay = new_replay(self.dir)
    engine = mock.Mock()
    with self.assertRaisesRegex(RuntimeError, "controlsd would start without the CarParams of the replayed card"):
      replay.car_params_init("controlsd", engine)(None, None, None, None)
    engine.assert_not_called()
    self.assertFalse((self.dir / "CarParams").exists())
    with self.assertRaisesRegex(RuntimeError, "card has to be the first process of its stage"):
      replay.run(["radard", "card"], {}, None)
    with self.assertRaisesRegex(RuntimeError, "needs the CarParams of the replayed card"):
      replay.run(["paramsd"], {}, None)

  def test_the_replayed_car_has_to_be_the_recorded_and_the_expected_one(self):
    replay = new_replay(self.dir, {"CarParams": b"cp"})
    with mock.patch.object(worker, "car_params_fingerprint", return_value="CAR_B"):
      with self.assertRaisesRegex(RuntimeError, "identifies the car as CAR_B, the recording as CAR_A"):
        replay.check_identity("CAR_A", None)
      with self.assertRaisesRegex(RuntimeError, "identifies the car as CAR_B, the manifest expects CAR_C"):
        replay.check_identity("CAR_B", "CAR_C")
      replay.check_identity("CAR_B", "CAR_B")
      replay.check_identity("CAR_B", None)
    self.assertEqual(replay.replayed_fingerprint, "CAR_B")

  def test_the_recorded_car_is_named_as_this_build_names_it(self):
    fake_module(self, "opendbc.car.fingerprints", MIGRATION={"OLD_NAME": "NEW_NAME"})
    fake_module(self, "opendbc.car", Bus=types.SimpleNamespace(pt="pt"))
    platform = types.SimpleNamespace(config=types.SimpleNamespace(dbc_dict={"pt": "the_dbc"}))
    fake_module(self, "opendbc.car.values", PLATFORMS={"NEW_NAME": platform})

    def recording(fingerprint):
      cp = types.SimpleNamespace(carFingerprint=fingerprint, brand="brand", carVin="XXXXXXXXXXX000001")
      return [types.SimpleNamespace(which=lambda: "can"), types.SimpleNamespace(which=lambda: "carParams", carParams=cp)]
    self.assertEqual(worker.car_identity(recording("OLD_NAME")), ("brand", "NEW_NAME", "OLD_NAME", "the_dbc", "XXXXXXXXXXX000001"))
    self.assertEqual(worker.car_identity(recording("NEW_NAME")), ("brand", "NEW_NAME", "NEW_NAME", "the_dbc", "XXXXXXXXXXX000001"))
    self.assertEqual(worker.car_identity(recording("UNKNOWN"))[1:4], ("UNKNOWN", "UNKNOWN", None))
    with self.assertRaisesRegex(RuntimeError, "no carParams"):
      worker.car_identity(recording("X")[:1])


class TestWorkerRun(unittest.TestCase):
  def run_job(self, **patches):
    d = tempfile.TemporaryDirectory()
    self.addCleanup(d.cleanup)
    out = Path(d.name)
    (out / "signals.npz").write_bytes(b"signals of an earlier run")
    (out / "meta.json").write_text(json.dumps({"status": "ok", "nonce": "earlier"}))
    job = {"id": "s", "build": "candidate", "nonce": "n1", "out_dir": str(out), "segments": ["x"], "window": [0, 1], "wire_profiles": {"brand": PROFILE}}
    job.update(patches.pop("job", {}))
    with contextlib.ExitStack() as stack:
      for name, value in patches.items():
        stack.enter_context(mock.patch.object(worker, name, **value))
      ok = worker.run(job)
    return ok, out, json.loads((out / "meta.json").read_text())

  def test_a_failed_replay_leaves_an_error_and_nothing_older(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    cases = {
      "the recording cannot be read": ({"load_messages": {"side_effect": OSError("no log for XXXXXXXXXXX000001")}}, "OSError: no log for [VIN]"),
      "no CAN": ({"load_messages": {"return_value": ([], ["0" * 64])}}, "RuntimeError: no CAN in the replay range"),
      "no DBC": ({"load_messages": {"return_value": ([can], ["0" * 64])}, "car_identity": {"return_value": ("brand", "CAR", "CAR", None, "ODDVIN123")}},
                 "RuntimeError: this build names no DBC for the recorded car (CAR), so the frames it sends cannot be read"),
      "interrupted": ({"load_messages": {"side_effect": KeyboardInterrupt()}}, "KeyboardInterrupt: "),
    }
    for name, (patches, error) in cases.items():
      with self.subTest(case=name):
        ok, out, meta = self.run_job(**patches)
        self.assertFalse(ok)
        self.assertEqual((meta["status"], meta["nonce"], meta["error"]), ("error", "n1", error))
        self.assertFalse((out / "signals.npz").exists())
        self.assertNotIn("XXXXXXXXXXX000001", json.dumps(meta))
        self.assertNotIn("signals_sha256", meta)

  def test_a_run_in_that_is_no_length_is_refused_before_anything_is_read(self):
    read = mock.Mock(side_effect=AssertionError("the recording was read"))
    for extra in ({"pre_roll_s": -5}, {"post_roll_s": -0.5}, {"pre_roll_s": float("nan")}, {"post_roll_s": float("inf")}):
      with self.subTest(job=extra):
        ok, _, meta = self.run_job(job=extra, load_messages={"new": read})
        self.assertEqual((ok, meta["status"]), (False, "error"))
        self.assertIn("pre_roll_s and post_roll_s have to be finite and not negative", meta["error"])
    read.assert_not_called()

  def test_before_the_car_is_read_its_number_cannot_be_looked_for(self):
    inside = "truckXXXXXXXXXXX000001x"  # run together with other letters, in a path the reader names
    ok, _, meta = self.run_job(load_messages={"side_effect": OSError(f"no log in /data/{inside}/rlog")})
    self.assertEqual((ok, meta["error"]), (False, "OSError: no log in /data/[withheld]/rlog"))
    self.assertNotIn("XXXXXXXXXXX000001", json.dumps(meta))

  def test_the_recordings_side_is_kept_before_anything_is_replayed(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    wire = types.SimpleNamespace(names=["angle"])
    arrays = {"log/carState/t": np.arange(3.0), "log/carState/vEgo": np.ones(3)}
    ok, out, meta = self.run_job(load_messages={"return_value": ([can], ["0" * 64])},
                                 car_identity={"return_value": ("brand", "CAR", "CAR", "dbc", "ODDVIN123")},
                                 WireDecoder={"return_value": wire}, extract={"return_value": dict(arrays)},
                                 Replay={"side_effect": RuntimeError("card stopped")})
    self.assertEqual((ok, meta["status"], meta["error"]), (False, "error", "RuntimeError: card stopped"))
    # no result of a replay, and the recording as it was read, under the digest the result names
    self.assertFalse((out / "signals.npz").exists())
    self.assertNotIn("signals_sha256", meta)
    kept = (out / "recording.npz").read_bytes()
    self.assertEqual(meta["recording_sha256"], hashlib.sha256(kept).hexdigest())
    self.assertEqual(meta["segments_sha256"], ["0" * 64])
    with np.load(io.BytesIO(kept)) as held:
      self.assertEqual(sorted(held), ["log/carState/t", "log/carState/vEgo", "meta/wire/angle", "meta/wire_profile"])
    # one of an earlier run is never left to be taken for this one's
    ok, out, meta = self.run_job(load_messages={"side_effect": OSError("no log")})
    (out / "recording.npz").write_bytes(b"of an earlier run")
    (out / worker.RECEIPT).write_text("{}")
    worker.run({"id": "s", "build": "candidate", "nonce": "n2", "out_dir": str(out), "segments": ["x"], "window": [0, 1], "pre_roll_s": -1})
    self.assertFalse((out / "recording.npz").exists())
    self.assertFalse((out / worker.RECEIPT).exists())

  def test_the_receipt_for_the_recording_is_there_before_the_replay_starts(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    arrays = {"log/carState/t": np.arange(3.0), "log/carState/vEgo": np.ones(3)}
    seen = {}

    d = tempfile.TemporaryDirectory()
    self.addCleanup(d.cleanup)
    own = Path(d.name)

    def replay(*args, **kwargs):
      # what a worker killed right here would leave behind: no result, the recording and its receipt, both whole
      seen["files"] = sorted(p.name for p in own.iterdir())
      seen["receipt"] = json.loads((own / worker.RECEIPT).read_text())
      seen["kept"] = (own / "recording.npz").read_bytes()
      raise RuntimeError("card stopped")

    ok, _, _ = self.run_job(job={"out_dir": str(own)}, load_messages={"return_value": ([can], ["0" * 64])},
                            car_identity={"return_value": ("brand", "CAR", "CAR", "dbc", "ODDVIN123")},
                            WireDecoder={"return_value": types.SimpleNamespace(names=["angle"])}, extract={"return_value": dict(arrays)},
                            Replay={"side_effect": replay})
    self.assertFalse(ok)
    self.assertEqual(seen["files"], ["recording.json", "recording.npz"])
    self.assertEqual(seen["receipt"], {"nonce": "n1", "recording_sha256": hashlib.sha256(seen["kept"]).hexdigest(), "segments_sha256": ["0" * 64]})
    self.assertEqual(json.loads((own / "meta.json").read_text())["recording_sha256"], seen["receipt"]["recording_sha256"])

  def test_a_car_the_recording_gives_no_number_for_is_written_about_with_care(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    inside = "truckXXXXXXXXXXX000001x"
    for number, written in (("", "[withheld]"), ("ODDVIN123", inside)):
      with self.subTest(number=number):
        ok, _, meta = self.run_job(load_messages={"return_value": ([can], ["0" * 64])},
                                   car_identity={"return_value": ("brand", "CAR", "CAR", "dbc", number)},
                                   WireDecoder={"side_effect": RuntimeError(f"no profile in /data/{inside}/dbc")})
        self.assertEqual((ok, meta["error"]), (False, f"RuntimeError: no profile in /data/{written}/dbc"))

  def test_the_identification_number_of_the_recording_is_kept_out_of_what_is_written(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    ok, out, meta = self.run_job(load_messages={"return_value": ([can], ["0" * 64])},
                                 car_identity={"return_value": ("brand", "CAR", "CAR", "dbc", "ODDVIN123")},
                                 WireDecoder={"side_effect": RuntimeError("card said ODDVIN123 is not known")})
    self.assertEqual((ok, meta["error"]), (False, "RuntimeError: card said [redacted] is not known"))
    self.assertNotIn("ODDVIN123", (out / "meta.json").read_text())


if __name__ == "__main__":
  unittest.main()


def host_places():
  return {"pid_ns": os.readlink("/proc/self/ns/pid"), "shm_dev": os.stat("/dev/shm").st_dev, "tmp_dev": os.stat("/tmp").st_dev}


def sandbox_works():
  """Whether this host can make the sandbox at all: where it cannot, the gate replays nothing, and the tests
  that need a real one are skipped."""
  with tempfile.TemporaryDirectory() as own:
    command, _ = isolation.Sandbox().command([sys.executable, "-c", "pass"], Path(own), own)
    if command is None:
      return False
    try:
      done = subprocess.run(command, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
      return False
    return isolation.Sandbox().failure(Path(own), done.returncode) is None


@unittest.skipUnless(sys.platform == "linux", "the sandbox is made of Linux namespaces")
class TestKeptResultsAndTheSandbox(RunnerCase):
  """A kept result is of this replay only when it was made in the sandbox this run would use, and a worker of
  this run read the recording now."""
  TREES = ()

  def setUp(self):
    super().setUp()
    for name in ("same", "same2"):
      make_checkout(self.root / name, **{".gitignore": "__pycache__/\n"})
      self.make_tree(self.root / name)
      git(self.root / name, "add", "-A")
      git(self.root / name, "commit", "-q", "-m", "environment")

  def reused(self, sandbox=None, *extra):
    before = len(self.started())
    with mock.patch.object(run, "SANDBOX", sandbox) if sandbox is not None else contextlib.nullcontext():
      code, data = self.gate("same2", "--reuse", *extra, ids=("one",))
    return code, data["run"]["reused"], len(self.started()) - before, data

  def test_a_result_made_in_another_sandbox_or_in_none_is_replayed(self):
    self.assertEqual(self.reused()[:3], (0, 0, 2))
    self.assertEqual(self.reused()[:3], (0, 2, 0))  # the same sandbox: reused
    other = Direct()
    other.mark = lambda: {"sandbox": "another", "code": "test"}
    self.assertEqual(self.reused(other)[:3], (0, 0, 2))
    self.assertEqual(self.reused(other)[:3], (0, 2, 0))
    # a result that does not say what it was made under, as every result from before the sandbox, whatever its key
    for role in ("baseline", "candidate"):
      meta = json.loads((self.work(role) / "meta.json").read_text())
      self.assertEqual(meta.pop("isolation"), other.mark())
      (self.work(role) / "meta.json").write_text(json.dumps(meta))
    self.assertEqual(self.reused(other)[:3], (0, 0, 2))
    # and a sandbox that cannot say what it is vouches for nothing
    nameless = Direct()
    nameless.mark = lambda: {"sandbox": "bwrap", "code": None}
    self.assertEqual(self.reused(nameless)[:3], (0, 0, 2))
    self.assertEqual(self.reused(nameless)[:3], (0, 0, 2))

  def test_the_real_sandbox_takes_nothing_made_without_it(self):
    self.assertEqual(self.reused()[:3], (0, 0, 2))
    for extra in ((), ("--release",), ("--strict",)):
      with self.subTest(extra=extra), mock.patch.object(isolation.shutil, "which", return_value=None):
        code, reused, started, data = self.reused(isolation.Sandbox(), *extra)
        # nothing kept is taken, no worker can be started, and nothing passes
        self.assertEqual((code, reused, started, data["counts"]["not_run"], data["counts"]["pass"]), (2, 0, 0, 1, 0))
        self.assertIn("this host cannot isolate a replay", data["results"][0]["error"])

  def recordings_of(self, *args, **env):
    """A run of the gate, and the Recordings it made."""
    made = []
    real = run.Recordings

    def keeping(*a, **k):
      made.append(real(*a, **k))
      return made[-1]
    with mock.patch.object(run, "Recordings", keeping), mock.patch.dict(os.environ, env):
      code, data = self.gate("same2", *args, ids=("one",), fake=env.get("GATE_FAKE", ":"))
    return code, data, made[-1]

  def test_the_car_is_known_to_the_run_only_from_a_worker_that_ended_well_in_a_confirmed_sandbox(self):
    key = (str(self.root / "segment.bin"),)
    code, _, recordings = self.recordings_of()
    self.assertEqual((code, recordings.knows(key), recordings.unidentified), (0, True, 0))
    # both workers name the car and then fail: the line came first, and counts for nothing
    code, _, recordings = self.recordings_of(GATE_FAKE="tells:*")
    self.assertEqual((code, recordings.knows(key), recordings.unidentified), (2, False, 1))
    # both end well, in a sandbox that was not confirmed
    for why in (isolation.UNSUPPORTED + "bwrap ended with status 1 before the sandbox was confirmed, see worker.log",
                "the sandbox ended with status 137, which is not how its receipt says the worker ended (0)"):
      with self.subTest(why=why):
        unconfirmed = Direct()
        unconfirmed.failure = lambda own, code, why=why: why
        with mock.patch.object(run, "SANDBOX", unconfirmed):
          code, _, recordings = self.recordings_of()
        self.assertEqual((code, recordings.knows(key), recordings.unidentified), (2, False, 1))
    # a worker whose output could not be read to its end has not been heard out
    with mock.patch.object(run, "LOG_DRAIN_S", 0.0), mock.patch.object(run.threading.Thread, "is_alive", return_value=True):
      _, _, recordings = self.recordings_of()
    self.assertFalse(recordings.knows(key))
    # and a car with no number on record is settled the same way
    for fake, expected in (("no-number:*", True),):
      _, _, recordings = self.recordings_of(GATE_FAKE=fake)
      self.assertEqual((recordings.has_none(key), recordings.knows(key)), (expected, False))

  def test_a_worker_that_names_the_car_and_fails_makes_nothing_reusable(self):
    self.assertEqual(self.reused()[:3], (0, 0, 2))
    self.assertEqual(self.reused()[:3], (0, 2, 0))
    # asked whose car it is, the worker says so and then ends badly: for both builds. Nothing kept is taken.
    # The build asked first is replayed; its replay ends well and settles whose car it is, so the other
    # build's kept result may be taken after that, and is replayed too when it was asked before.
    def nothing_on_the_question_alone():
      code, reused, started, _ = self.reused()
      self.assertEqual((code, reused + started), (0, 2))
      self.assertGreaterEqual(started, 1)
    with mock.patch.dict(os.environ, {"GATE_FAKE_IDENTITY_ENDS": "3"}):
      nothing_on_the_question_alone()
    # the same when it ends well in a sandbox that was not confirmed, for the question alone
    class Asking(Direct):
      def failure(self, own, code):
        return "the sandbox was not confirmed" if Path(own).name.startswith("identify-") else Direct.failure(self, own, code)
    with mock.patch.object(run, "SANDBOX", Asking()):
      nothing_on_the_question_alone()
    self.assertEqual(self.reused()[:3], (0, 2, 0))

  def test_the_key_names_the_sandbox(self):
    build, job, recordings = {"identity": "i" * 32}, {"id": "one", "segments": [str(self.root / "segment.bin")]}, run.Recordings()
    here = run.reuse_key(build, job, recordings)
    other = Direct()
    other.mark = lambda: {"sandbox": "another", "code": "test"}
    with mock.patch.object(run, "SANDBOX", other):
      self.assertNotEqual(run.reuse_key(build, job, recordings), here)
    self.assertEqual(run.reuse_key(build, job, recordings), here)
    mark = isolation.Sandbox().mark()
    self.assertEqual((mark["sandbox"], mark["limits"], len(mark["code"])), ("bwrap", {w: list(v) for w, v in isolation.LIMITS.items()}, 64))
    with mock.patch.dict(isolation.LIMITS, {"/dev/shm": (1 << 20, 64)}):
      self.assertNotEqual(isolation.Sandbox().mark(), mark)

  def test_a_recording_that_changed_is_nobodys_car_any_more(self):
    recordings, segment = run.Recordings(), self.root / "segment.bin"
    key = (str(segment),)
    recordings.identity(str(segment))
    recordings.learn(["ODDCAR0002"])
    recordings.told(key)
    self.assertTrue(recordings.still(key) and recordings.knows(key))
    text = "card saw truckODDCAR0003x and ODDCAR0002"
    self.assertEqual(recordings.hide(text, key), "card saw truckODDCAR0003x and [redacted]")
    segment.write_bytes(b"another car's recording")
    self.assertFalse(recordings.still(key))
    self.assertFalse(recordings.knows(key))
    self.assertEqual(recordings.unidentified, 1)
    # nothing that could hold the other car's number is written, and the number the run does know still goes
    self.assertNotIn("0003", recordings.hide("card saw truckODDCAR0000000000003x and ODDCAR0002", key))
    self.assertNotIn("ODDCAR0002", recordings.hide(text, key))
    recordings.told(key)  # no worker's word makes it known again, and none makes it a car without a number
    recordings.has_none(key, True)
    segment.write_bytes(b"recording")
    self.assertFalse(recordings.knows(key) or recordings.has_none(key) or recordings.still(key))
    self.assertFalse(recordings.still(None))

  def test_a_recording_that_changed_is_replayed_and_not_reused(self):
    self.assertEqual(self.reused()[:3], (0, 0, 2))
    real = run.identify

    def changing(build, job, out_dir, timeout_s, recordings):
      recordings.identity(job["segments"][0])  # read at the run's start
      (self.root / "segment.bin").write_bytes(b"another recording under the same name")
      real(build, job, out_dir, timeout_s, recordings)
    with mock.patch.object(run, "identify", changing):
      code, reused, started, data = self.reused()
    self.assertEqual((reused, started), (0, 2))  # nothing kept is taken for it
    self.assertEqual((code, data["counts"]["pass"]), (2, 0))  # and what was replayed is not the recording this run first read
    self.assertIn("changed while the gate ran", data["results"][0]["error"])

  def test_what_a_failed_worker_wrote_is_cleared_without_another_workers_word(self):
    # One worker reads the recording and names the car's number. Another, on the same recording, names none,
    # prints a number inside a word and fails. It may have read another car: the number the run knows is not
    # known to be this worker's, so nothing that could hold one is written.
    other = "truckPLACEHOLDERNUMBER0003x"
    for failing, first in (("same2", "the worker that named the car ran first"), ("same", "the failing worker ran first")):
      for mode in ("says", "vin"):
        with self.subTest(order=first, mode=mode):
          out = self.root / f"out-{failing}-{mode}"
          with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"GATE_FAKE": f"{mode}:{failing}", "GATE_FAKE_SAYS": other}):
            code = run.main(["--manifest", self.manifest("one"), "--baseline", str(self.root / "same"), "--candidate", str(self.root / "same2"),
                             "--out", str(out), "--jobs", "1"])
          self.assertEqual(code, 2)
          written = {str(p.relative_to(out)): p.read_text(errors="replace") for p in out.rglob("*") if p.is_file() and p.suffix != ".npz"}
          self.assertGreater(len(written), 4)
          for name, text in written.items():
            self.assertNotIn("PLACEHOLDERNUMBER0003", name + text)
            self.assertNotIn("XXXXXXXXXXX000001", name + text)
          self.assertIn("[withheld]" if mode == "says" else "[VIN]", written["report.json"])

  def test_a_failed_worker_that_named_the_car_is_cleared_by_the_number(self):
    # the worker that fails named its car first: the number goes by value, and the rest of its text is kept
    with mock.patch.dict(os.environ, {"GATE_FAKE_SAYS": "truckXXXXXXXXXXX000001x and a note"}):
      code, data = self.gate("same2", ids=("one",), fake="tells:same2")
    self.assertEqual(code, 2)
    self.assertIn("no DBC for truck[redacted]x and a note", data["results"][0]["error"])


class TestTheSandboxOnDisk(RunnerCase):
  """What needs no sandbox to test: how one is asked for, what counts as one, and that a worker is never
  started without one."""

  def fake_bwrap(self, body):
    path = self.root / "bwrap"
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return isolation.Sandbox(str(path))

  def test_no_more_replays_at_once_than_their_limits_allow(self):
    each = sum(size for size, _ in isolation.LIMITS.values())
    self.assertEqual(isolation.most_at_once(9, 64 * each), 9)
    self.assertEqual(isolation.most_at_once(9, 8 * each), 4)  # half the memory, at most
    self.assertEqual(isolation.most_at_once(9, each), 1)  # one always may
    with mock.patch.object(isolation, "memory_bytes", return_value=None):
      self.assertEqual(isolation.most_at_once(9), 1)  # the memory is not known

  def test_the_gate_runs_fewer_at_once_and_says_so(self):
    out = io.StringIO()
    with mock.patch.object(isolation, "memory_bytes", return_value=1 << 30), contextlib.redirect_stdout(out):
      code = run.main(["--manifest", self.manifest("one"), "--baseline", str(self.root / "same"), "--candidate", str(self.root / "same2"),
                       "--out", str(self.root / "out"), "--jobs", "6"])
    self.assertEqual(code, 0)
    self.assertIn("1 replays at once and not 6", out.getvalue())
    self.assertEqual(json.loads((self.root / "out" / "report.json").read_text())["run"]["jobs"], 1)

  def test_the_command_asks_for_everything(self):
    own = self.root / "own"
    own.mkdir()
    needed = ["/tmp/pack/a/seg", "/tmp/pack/b/seg", "/tmp/pack/a", "/tmp"]
    command, why = isolation.Sandbox("/x/bwrap").command(["/tree/python", "worker.py", "job.json"], own, "/tmp/trees/one", needed)
    self.assertIsNone(why)
    assert command is not None
    for flag in ("--unshare-pid", "--unshare-user", "--die-with-parent"):
      self.assertIn(flag, command)
    said = " ".join(command)
    for where, (size, _) in isolation.LIMITS.items():
      self.assertIn(f"--size {size} --tmpfs {where}", said)
    # What the replay reads of the host's /tmp is put back by its own path and to read only: not the directory
    # above it, not /tmp itself, and nothing twice. Its own directory is all it may write.
    binds = [(a, command[i + 1]) for i, a in enumerate(command) if a in ("--bind", "--ro-bind")]
    self.assertEqual(sorted(b for b in binds if b[0] == "--ro-bind" and b[1].startswith("/tmp/")),
                     [("--ro-bind", "/tmp/pack/a"), ("--ro-bind", "/tmp/pack/b/seg"), ("--ro-bind", "/tmp/trees/one")])
    self.assertEqual([b[1] for b in binds if b[0] == "--bind"], [str(own)] if str(own).startswith("/tmp/") else [])
    self.assertEqual(sorted(json.loads(command[command.index("--") + 3])["kept"]["/tmp"]), sorted({b[1].split("/")[2] for b in binds}))
    end = command[command.index("--") + 1:]
    self.assertEqual((end[0], end[1], end[3:]), ("/tree/python", str(isolation.WRAPPER), ["--", "/tree/python", "worker.py", "job.json"]))
    spec = json.loads(end[2])
    self.assertEqual(spec["limits"], {where: list(limit) for where, limit in isolation.LIMITS.items()})
    self.assertEqual(spec["host"]["pid_ns"], os.readlink("/proc/self/ns/pid"))
    self.assertEqual(spec["token"], (own / "isolation.token").read_text())

  def test_nothing_of_the_hosts_shared_memory_is_put_back(self):
    own = self.root / "own"
    own.mkdir()
    sandbox = isolation.Sandbox("/x/bwrap")
    for name, args in (("a recording", (own, "/tree", ["/dev/shm/pack/seg"])), ("the tree", (own, "/dev/shm/tree", [])),
                       ("the work directory", (Path("/dev/shm/out/run-1"), "/tree", [])), ("the place itself", (own, "/tree", ["/dev/shm"]))):
      with self.subTest(case=name), mock.patch.object(isolation, "write_token") as written:
        command, why = sandbox.command(["python", "worker.py"], *args)
        self.assertIsNone(command)
        self.assertIn("a replay is given nothing of the host's shared memory", str(why))
        written.assert_not_called()
    # and a writable place the caller asks for is refused the same way
    command, why = isolation.Sandbox("/x/bwrap", writable=["/dev/shm/x"]).command(["python"], own, "/tree")
    self.assertIsNone(command)

  def test_the_replays_own_directory_stays_writable_inside_a_tree_it_may_only_read(self):
    own = Path("/tmp/trees/one/out/work/run-1")
    with mock.patch.object(isolation, "write_token") as written:
      command, _ = isolation.Sandbox("/x/bwrap").command(["python"], own, "/tmp/trees/one", [own / "job"])
    written.assert_called_once()  # (the token of a replay that is put together: what the first test's refusals never write)
    assert command is not None
    binds = [(a, command[i + 1]) for i, a in enumerate(command) if a in ("--bind", "--ro-bind")]
    # outer first, and to read; then the inner one, to write; what lies inside that needs no bind of its own
    self.assertEqual([b for b in binds if b[1].startswith("/tmp/")], [("--ro-bind", "/tmp/trees/one"), ("--bind", "/tmp/trees/one/out/work/run-1")])

  def test_the_worker_is_given_no_temporary_directory_of_the_hosts(self):
    seen, noted = {}, str(self.root / "env.json")

    class Noting(Direct):
      def command(self, argv, own, cwd, needed=()):
        seen["needed"] = [str(n) for n in needed]
        return [sys.executable, "-c", "import json, os, sys; json.dump({k: os.environ.get(k) for k in ('TMPDIR', 'TEMP', 'TMP')}, open(sys.argv[1], 'w'))",
                noted], None
    noting = Noting()
    with mock.patch.object(run, "SANDBOX", noting), mock.patch.dict(os.environ, {"TMPDIR": str(self.root), "TEMP": "/tmp/t", "TMP": "/dev/shm/t"}):
      self.gate("same2", ids=("one",))
    self.assertEqual(json.loads((self.root / "env.json").read_text()), {"TMPDIR": None, "TEMP": None, "TMP": None})
    # what it is given to read: the worker's directory, the interpreter, the recording; no temporary directory
    self.assertIn(str(self.root / "segment.bin"), seen["needed"])
    self.assertIn(str(self.root / "fake"), seen["needed"])
    self.assertFalse([n for n in seen["needed"] if n in (str(self.root), "/tmp/t", "/dev/shm/t")])

  def test_without_bwrap_there_is_no_command(self):
    with mock.patch.object(isolation.shutil, "which", return_value=None):
      command, why = isolation.Sandbox().command(["python"], self.root, str(self.root))
    self.assertIsNone(command)
    self.assertIn("cannot isolate a replay", str(why))
    self.assertIn("not installed", str(why))

  def test_what_counts_as_an_isolated_replay(self):
    own = self.root / "own"
    own.mkdir()
    sandbox = isolation.Sandbox()
    used = {where: {"bytes": 4096, "inodes": 3} for where in isolation.LIMITS}
    full = {**used, "/dev/shm": {"bytes": isolation.SHM_LIMIT[0], "inodes": 3}}
    many = {**used, "/tmp": {"bytes": 0, "inodes": isolation.TMP_LIMIT[1]}}
    self.assertIn("before the sandbox was confirmed", str(sandbox.failure(own, 1)))  # no receipt at all
    (own / "isolation.token").write_text("t")
    ok = {"token": "t", "confirmed": True, "worker_status": 0, "used": used, "most": used}
    for receipt, expected in (
      (ok, None),
      ({**ok, "worker_status": 3}, "worker exited with status 3"),
      ({**ok, "worker_status": -9}, "worker exited with status -9"),
      # the sandbox itself ended another way than its receipt says the worker did: 1, 137, or not confirmed
      ({**ok, "outer": 1}, "the sandbox ended with status 1, which is not how its receipt says the worker ended (0)"),
      ({**ok, "outer": 137}, "which is not how its receipt says the worker ended (0)"),
      ({**ok, "outer": isolation.NOT_CONFIRMED}, "which is not how its receipt says the worker ended (0)"),
      ({**ok, "worker_status": 3, "outer": 0}, "the sandbox ended with status 0, which is not how its receipt says the worker ended (3)"),
      ({**ok, "worker_status": -9, "outer": 9}, "which is not how its receipt says the worker ended (-9)"),
      ({**ok, "token": "other"}, "before the sandbox was confirmed"),
      ({"token": "t", "confirmed": False, "why": "/dev/shm is the host's"}, "cannot isolate a replay, so none is run here: /dev/shm is the host's"),
      ({**ok, "confirmed": "yes"}, "cannot isolate a replay"),
      ({"token": "t", "confirmed": True}, "before its worker's end was noted"),
      ({**ok, "worker_status": True}, "before its worker's end was noted"),
      ({k: v for k, v in ok.items() if k != "most"}, "before its worker's end was noted"),
      ({**ok, "used": {"/dev/shm": used["/dev/shm"]}}, "did not say what it held in /tmp"),
      ({**ok, "most": {"/dev/shm": used["/dev/shm"]}}, "did not say what it held in /tmp"),
      ({**ok, "used": full, "most": full}, "ran out of its own /dev/shm"),
      ({**ok, "most": full}, "ran out of its own /dev/shm"),  # held while it ran, freed by its end
      ({**ok, "most": many}, "ran out of its own /tmp"),
      ([], "before the sandbox was confirmed"),
    ):
      with self.subTest(receipt=receipt):
        status = receipt.get("worker_status", 0) if isinstance(receipt, dict) else 0
        ends = status if isinstance(status, int) and 0 <= status < 256 else 128 - status if isinstance(status, int) else 0
        outer = receipt.pop("outer", ends) if isinstance(receipt, dict) else 0
        (own / isolation.RECEIPT).write_text(json.dumps(receipt))
        assert isinstance(outer, int)
        got = sandbox.failure(own, outer)
        self.assertEqual(got, expected) if expected is None or expected.startswith("worker") else self.assertIn(expected, str(got))
    (own / isolation.RECEIPT).write_text("{")
    self.assertIn("before the sandbox was confirmed", str(sandbox.failure(own, 0)))

  def test_the_last_mount_at_a_place_is_the_one_in_use(self):
    lines = "\n".join(("25 1 0:25 / /dev/shm rw,nosuid shared:3 - tmpfs tmpfs rw,inode64",
                       "99 1 0:61 / /dev/shm rw,nosuid - tmpfs tmpfs rw,size=1024k,nr_inodes=64",
                       "98 1 8:1 / /dev/shmx rw - ext4 /dev/sda rw", ""))
    with mock.patch("builtins.open", mock.mock_open(read_data=lines)):
      self.assertEqual(isolated.mounted_at("/dev/shm"), {"type": "tmpfs", "options": ["rw", "size=1024k", "nr_inodes=64"]})
      self.assertIsNone(isolated.mounted_at("/dev"))

  def not_run(self, sandbox, *expected):
    with mock.patch.object(run, "SANDBOX", sandbox):
      code, data = self.gate("same2", ids=("one",))
    self.assertEqual((code, data["counts"]["not_run"], self.started()), (2, 1, []))  # and no worker was started
    for text in expected:
      self.assertIn(text, data["results"][0]["error"])
    self.assertFalse(list(self.root.glob("out/work/*/*/meta.json")) and
                     any(json.loads(p.read_text()).get("status") == "ok" for p in self.root.glob("out/work/*/*/meta.json")))
    return data

  def test_a_host_without_bwrap_replays_nothing(self):
    with mock.patch.object(isolation.shutil, "which", return_value=None):
      self.not_run(isolation.Sandbox(), "this host cannot isolate a replay, so none is run here: bwrap (bubblewrap) is not installed")

  def test_a_host_where_bwrap_fails_replays_nothing(self):
    self.not_run(self.fake_bwrap("echo 'bwrap: setting up uid map: Permission denied' >&2; exit 1"),
                 "this host cannot isolate a replay", "bwrap ended with status 1 before the sandbox was confirmed")
    self.assertIn("setting up uid map", (self.work("baseline") / "worker.log").read_text())

  def test_a_bwrap_that_isolates_nothing_starts_no_worker(self):
    # it runs what it is given, on the host as it is: the first process inside sees that and stops before anything is changed
    self.not_run(self.fake_bwrap('while [ "$1" != "--" ]; do shift; done; shift; exec "$@"'),
                 "this host cannot isolate a replay, so none is run here: processes are numbered with the host's")

  def test_a_bwrap_that_cannot_be_started_replays_nothing(self):
    self.not_run(isolation.Sandbox(str(self.root / "missing" / "bwrap")), "worker could not be started")


@unittest.skipUnless(sandbox_works(), "this host cannot make the sandbox (bubblewrap with user namespaces)")
class TestEachReplayInItsOwnSandbox(RunnerCase):
  """With the real sandbox and a stand-in worker. Nothing here writes to the host's shared memory: the worker
  writes only where the sandbox gave it a place of its own, and refuses anywhere else."""

  def sandbox(self):
    # the stand-in worker notes its starts beside the trees, which a real worker has no business writing
    return isolation.Sandbox(writable=[self.dir.name])

  def setUp(self):
    super().setUp()
    self.host = host_places()
    patcher = mock.patch.dict(os.environ, {"GATE_ISO_HOST": json.dumps(self.host)})
    patcher.start()
    self.addCleanup(patcher.stop)

  def isolated_gate(self, what, *extra, candidate="same2", ids=("one", "two")):
    with mock.patch.dict(os.environ, {"GATE_ISO": what}):
      return self.gate(candidate, *extra, ids=ids)

  def seen(self):
    path = Path(str(self.runs) + ".iso")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

  def beats(self):
    return sorted(self.root.glob("runs.txt.beat.*"))

  def assert_nothing_left_running(self, expected):
    """Every process that left its worker's session was started, and is gone."""
    beats = self.beats()
    self.assertEqual(len(beats), expected)
    for _ in range(100):
      sizes = [b.stat().st_size for b in beats]
      time.sleep(0.2)
      if sizes == [b.stat().st_size for b in beats]:
        break
    else:
      self.fail("a process started in a replay is still running")
    self.assertTrue(all(sizes))

  def assert_nothing_on_the_host(self):
    for record in self.seen():
      for where in ("/dev/shm", "/tmp"):
        self.assertFalse(Path(where, record["name"]).exists())

  def test_a_replay_has_places_and_processes_of_its_own_and_leaves_nothing(self):
    code, data = self.isolated_gate("mark,beat")
    self.assertEqual((code, data["counts"]["pass"]), (0, 2))
    seen = self.seen()
    self.assertEqual(len(seen), 4)
    for record in seen:
      self.assertNotEqual(record["pid_ns"], self.host["pid_ns"])
      self.assertEqual(record["shm"], [])  # empty for every worker, also with others writing the same name at once
      self.assertLess(record["processes"], 8)  # its own and no other
      self.assertEqual(record["shm_limit"], list(isolation.SHM_LIMIT))
      self.assertIsNone(record["tmpdir"])  # temporary files go to its own /tmp
      self.assertNotIn(record["name"], record["tmp"])
    self.assert_nothing_on_the_host()
    self.assert_nothing_left_running(4)
    log = (self.work("baseline") / "worker.log").read_text()
    size, files = isolation.SHM_LIMIT
    self.assertRegex(log, rf"isolation: /dev/shm held \d+ bytes in \d+ files at the end and at most \d+ in \d+ when looked at, of {size} and {files} allowed")

  def test_of_the_hosts_tmp_a_replay_reads_what_it_is_given_and_writes_only_its_own_directory(self):
    inside = (
      "import json, os, sys, tempfile" + chr(10) + "top, own, out = sys.argv[1], sys.argv[2], {}" + chr(10)
      + "def writes(path):" + chr(10) + "  try:" + chr(10) + "    open(path, 'a').write('x')" + chr(10) + "    return True" + chr(10)
      + "  except OSError:" + chr(10) + "    return False" + chr(10)
      + "out['read'] = open(top + '/pack/seg').read()" + chr(10) + "out['writes the recording'] = writes(top + '/pack/seg')" + chr(10)
      + "out['pack'] = sorted(os.listdir(top + '/pack'))" + chr(10) + "out['top'] = sorted(os.listdir(top))" + chr(10)
      + "out['writes beside the recording'] = writes(top + '/pack/new')" + chr(10) + "out['temporary files'] = tempfile.gettempdir()" + chr(10)
      + "out['shm'] = os.listdir('/dev/shm')" + chr(10) + "json.dump(out, open(own + '/seen.json', 'w'))" + chr(10))
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="gate-test-") as made:
      top = Path(made)
      (top / "pack").mkdir()
      (top / "pack" / "seg").write_text("recording")
      (top / "pack" / "other").write_text("another recording")
      (top / "beside").write_text("not given")
      own = top / "work" / "run-1"
      own.mkdir(parents=True)
      sandbox = isolation.Sandbox()
      command, why = sandbox.command([sys.executable, "-c", inside, str(top), str(own)], own, str(self.root), [top / "pack" / "seg"])
      self.assertIsNone(why)
      assert command is not None
      done = subprocess.run(command, capture_output=True, timeout=60, env={k: v for k, v in os.environ.items() if k not in ("TMPDIR", "TEMP", "TMP")})
      self.assertIsNone(sandbox.failure(own, done.returncode), done.stderr)
      seen = json.loads((own / "seen.json").read_text())  # its own directory is the host's, and written
      # it reads the recording it was given and cannot change it; it sees nothing else that lies beside it
      self.assertEqual((seen["read"], seen["writes the recording"], seen["pack"], seen["top"]), ("recording", False, ["seg"], ["pack", "work"]))
      self.assertEqual((seen["temporary files"], seen["shm"]), ("/tmp", []))
      # what it wrote beside the recording went to its own /tmp and is gone: the host has none of it
      self.assertTrue(seen["writes beside the recording"])
      self.assertEqual(sorted(p.name for p in (top / "pack").iterdir()), ["other", "seg"])
      self.assertEqual(((top / "pack" / "seg").read_text(), (top / "beside").read_text()), ("recording", "not given"))
      # and with the recording in the host's shared memory there is no sandbox to start at all
      command, why = sandbox.command([sys.executable, "-c", "pass"], own, str(self.root), ["/dev/shm/pack/seg"])
      self.assertEqual((command, str(why)[:58]), (None, "a replay is given nothing of the host's shared memory, and"))

  def test_a_worker_that_crashes(self):
    code, data = self.isolated_gate("mark,beat,crash", ids=("one",))
    self.assertEqual((code, data["counts"]["not_run"]), (2, 1))
    self.assertIn(f"worker exited with status {-signal.SIGSEGV}", data["results"][0]["error"])
    self.assert_nothing_on_the_host()
    self.assert_nothing_left_running(2)

  def test_a_worker_that_fails_keeps_its_status(self):
    code, data = self.gate("same2", ids=("broken",))
    self.assertEqual(code, 2)
    self.assertIn("worker exited with status 3", data["results"][0]["error"])

  def test_a_worker_that_times_out(self):
    code, data = self.isolated_gate("mark,beat,hang", "--timeout", "3", ids=("one",))
    self.assertEqual((code, data["counts"]["not_run"]), (2, 1))
    self.assertIn("worker timed out after 3 s", data["results"][0]["error"])
    self.assert_nothing_on_the_host()
    self.assert_nothing_left_running(2)

  def small(self):
    return mock.patch.dict(isolation.LIMITS, {"/dev/shm": (1 << 20, 64), "/tmp": (1 << 20, 64)})

  def test_a_replay_that_runs_out_of_bytes_is_not_run(self):
    with self.small():
      code, data = self.isolated_gate("fill-bytes", ids=("one",))
    self.assertEqual((code, data["counts"]["not_run"]), (2, 1))
    self.assertIn("ran out of its own /dev/shm, or nearly", data["results"][0]["error"])
    self.assertIn("refused", (self.work("baseline") / "worker.log").read_text())
    self.assertEqual(self.seen()[0]["shm_limit"], [1 << 20, 64])

  def test_a_replay_that_held_nearly_all_of_it_for_a_while_is_not_run(self):
    with self.small():
      code, data = self.isolated_gate("peak", ids=("one",))
    self.assertEqual((code, data["counts"]["not_run"]), (2, 1))
    self.assertIn("ran out of its own /dev/shm, or nearly", data["results"][0]["error"])
    # it had freed it all again by its end
    self.assertRegex((self.work("baseline") / "worker.log").read_text(), r"/dev/shm held 0 bytes in \d+ files at the end and at most 10\d+ in")

  def test_a_replay_that_runs_out_of_files_is_not_run(self):
    with self.small():
      code, data = self.isolated_gate("fill-files", ids=("one",))
    self.assertEqual((code, data["counts"]["not_run"]), (2, 1))
    self.assertIn("ran out of its own /dev/shm, or nearly", data["results"][0]["error"])

  def interrupted(self, how):
    """The gate itself, as a process of its own, ended while its replays run."""
    # as in sandbox(): the stand-in worker notes its starts beside the trees, which may lie in the host's /tmp
    driver = ("import sys; from pathlib import Path; from tools.rivpilot.gate import isolation, run; run.WORKER = Path(sys.argv[1]); "
              + "run.SANDBOX = isolation.Sandbox(writable=[sys.argv[2]]); sys.exit(run.main(sys.argv[3:]))")
    env = {**os.environ, "GATE_ISO": "mark,beat,hang", "GATE_FAKE": ":"}
    gate = subprocess.Popen([sys.executable, "-c", driver, str(self.root / "fake" / "worker.py"), self.dir.name, "--manifest", self.manifest("one", "two"),
                             "--baseline", str(self.root / "same"), "--candidate", str(self.root / "same2"), "--out", str(self.root / "out"),
                             "--jobs", "4"], cwd=run.ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
      for _ in range(300):
        if len(self.beats()) == 4 and all(b.stat().st_size for b in self.beats()):
          break
        time.sleep(0.05)
      else:
        self.fail("the replays did not start")
      os.kill(gate.pid, how)  # the gate alone, not its group
      gate.wait(30)
    finally:
      with contextlib.suppress(ProcessLookupError):
        os.killpg(gate.pid, signal.SIGKILL)
    self.assert_nothing_left_running(4)
    self.assert_nothing_on_the_host()

  def test_the_gate_killed_outright_leaves_nothing_running(self):
    self.interrupted(signal.SIGKILL)

  def test_the_gate_interrupted_leaves_nothing_running(self):
    self.interrupted(signal.SIGINT)

  def test_the_gate_terminated_leaves_nothing_running(self):
    self.interrupted(signal.SIGTERM)


EVERY_MODE = [(declared, strict, release) for declared in ((), EVERYTHING) for strict in (False, True) for release in (False, True)]


def in_every_mode(sc, base, cand, **more):
  """The verdict in each mode: plain or strict, for a release or not, with nothing declared or everything."""
  return {(bool(declared), strict, release): evaluate(sc, base, cand, declared=declared, strict=strict, release=release,
                                                      commits={"baseline": "a" * 40, "candidate": "b" * 40}, **more)["verdict"]
          for declared, strict, release in EVERY_MODE}


class TestOneSetOfTolerances(unittest.TestCase):
  """What a scenario's tolerances come to (the manifest's, its own, a quarter in a control scenario) is what
  everything held to a tolerance is held to: the two builds, a replay against its recording, a command no
  step sees."""

  def setUp(self):
    self.t, self.arrays = drive()

  def scenario(self, kind, **extra):
    return {**scenario(kind, self.t), "recorded_commit": "a" * 40, **extra}

  def replayed_off(self, by):
    """Both replays alike, off the recording by this much: nothing between the builds, all of it against the recording."""
    out = copy(self.arrays)
    out["out/wire/angle/cmd"] = out["out/wire/angle/cmd"] + by
    return out

  def unseen(self, by, name="angle"):
    """A candidate with one frame between two steps that no step sees, this far outside the commands around it."""
    out = copy(self.arrays)
    key = f"out/wire/{name}"
    t = out[f"{key}/t"]
    times = np.array([7.002, 7.004])
    order = np.argsort(np.concatenate((t, times)), kind="stable")
    around = float(out[f"{key}/cmd"][700])
    for column, extra in (("enable", [1.0, 1.0]), ("cmd", [around + by, around]), ("ok", [1.0, 1.0]), ("msgValid", [1.0, 1.0])):
      out[f"{key}/{column}"] = np.concatenate((out[f"{key}/{column}"], extra))[order]
    out[f"{key}/t"] = np.concatenate((t, times))[order]
    return out

  def test_the_built_in_tolerances_of_unseen_commands_are_those_between_builds(self):
    self.assertEqual(compare.hidden_tolerances(compare.TOLERANCES), metrics.HIDDEN_COMMAND)
    self.assertEqual(compare.hidden_tolerances(compare.effective_tolerances({}, self.scenario("lane_keep"))), metrics.HIDDEN_COMMAND)
    quarter = compare.effective_tolerances({}, self.scenario("control"))
    self.assertEqual({name: value / compare.CONTROL_SCALE for name, value in quarter.items()}, compare.TOLERANCES)
    self.assertEqual(compare.hidden_tolerances(quarter), {"angle": 0.375, "torque": 7.5, "accel": 0.075, "accel_departure": 0.075})
    # the scenario's own replaces the manifest's, which replaces the built-in one, and the scale applies to what is left
    name = "wire_angle_diff_p95abs"
    for kind, scale in (("lane_keep", 1.0), ("control", 0.25)):
      self.assertEqual(compare.effective_tolerances({"tolerances": {name: 0.8}}, self.scenario(kind))[name], 0.8 * scale)
      self.assertEqual(compare.effective_tolerances({"tolerances": {name: 0.8}}, self.scenario(kind, tolerances={name: 0.4}))[name], 0.4 * scale)

  def test_a_replay_is_held_to_its_recording_by_the_scenarios_tolerances(self):
    for kind, by, expected in (("lane_keep", 1.4, "PASS"), ("lane_keep", 1.6, "INVALID"), ("control", 0.3, "PASS"), ("control", 0.5, "INVALID"),
                               ("control", 1.4, "INVALID")):
      with self.subTest(kind=kind, by=by):
        both = self.replayed_off(by)
        sc = self.scenario(kind)
        self.assertEqual(set(in_every_mode(sc, both, both).values()), {expected})
        row = evaluate(sc, both, both, commits={"baseline": "a" * 40, "candidate": "b" * 40})["fidelity"]["baseline"]["wire_angle_diff_p95abs"]
        self.assertEqual(row["status"], "ok" if expected == "PASS" else "off")
    # the limit a control replay is held to is named as it is applied
    both = self.replayed_off(0.5)
    result = evaluate(self.scenario("control"), both, both, commits={"baseline": "a" * 40, "candidate": "b" * 40})
    self.assertIn("baseline: the replay does not reproduce the recording this build made: wire_angle_diff_p95abs 0.5 (limit 0.375)", result["invalid"])
    # and it follows an override as before, in the manifest or the scenario, scaled in a control scenario
    name = "wire_angle_diff_p95abs"
    both = self.replayed_off(1.0)
    for kind, limit, expected in (("lane_keep", 0.5, "INVALID"), ("lane_keep", 1.2, "PASS"), ("control", 3.0, "INVALID"), ("control", 4.4, "PASS")):
      with self.subTest(kind=kind, limit=limit):
        self.assertEqual(set(in_every_mode(self.scenario(kind), both, both, manifest_extra={"tolerances": {name: limit}}).values()), {expected})
        self.assertEqual(set(in_every_mode(self.scenario(kind, tolerances={name: limit}), both, both).values()), {expected})

  def test_a_command_no_step_sees_is_held_to_the_scenarios_tolerances(self):
    why = "candidate: out/wire/angle has 1 commands between two steps of the comparison that no step sees and that lie outside the commands around them"
    for kind, by, hidden in (("lane_keep", 1.4, False), ("lane_keep", 1.6, True), ("control", 0.3, False), ("control", 0.5, True), ("control", 1.4, True)):
      with self.subTest(kind=kind, by=by):
        sc = self.scenario(kind)
        cand = self.unseen(by)
        self.assertEqual(set(in_every_mode(sc, self.arrays, cand).values()), {"INVALID" if hidden else "PASS"})
        self.assertEqual(why in evaluate(sc, self.arrays, cand)["invalid"], hidden)
    # the manifest's tolerance and the scenario's own are what it is held to, whichever way they go
    name = "wire_angle_diff_p95abs"
    cases = (("lane_keep", 0.5, 1.0, True), ("lane_keep", 0.5, 0.4, False), ("lane_keep", 2.0, 1.8, False), ("lane_keep", 2.0, 2.2, True),
             ("control", 2.0, 0.4, False), ("control", 2.0, 0.6, True))
    for kind, limit, by, hidden in cases:
      with self.subTest(kind=kind, limit=limit, by=by):
        cand = self.unseen(by)
        expected = {"INVALID" if hidden else "PASS"}
        self.assertEqual(set(in_every_mode(self.scenario(kind), self.arrays, cand, manifest_extra={"tolerances": {name: limit}}).values()), expected)
        self.assertEqual(set(in_every_mode(self.scenario(kind, tolerances={name: limit}), self.arrays, cand).values()), expected)
        # a scenario's own is taken before the manifest's
        self.assertEqual(set(in_every_mode(self.scenario(kind, tolerances={name: limit}), self.arrays, cand,
                                           manifest_extra={"tolerances": {name: 50.0}}).values()), expected)

  def test_torque_and_acceleration_no_step_sees_follow_theirs(self):
    for wire, inside, outside in (("accel", 0.25, 0.35), ("torque", 25.0, 35.0)):
      for kind, scale in (("lane_keep", 1.0), ("control", 0.25)):
        with self.subTest(wire=wire, kind=kind):
          arrays = self.unseen(inside * scale, wire), self.unseen(outside * scale, wire)
          if wire == "torque":  # the fixture's torque channel is off: in force for this
            for one in arrays:
              one[f"out/wire/{wire}/enable"][:] = 1.0
          sig = [Signals(one) for one in arrays]
          hidden = compare.hidden_tolerances(compare.effective_tolerances({}, self.scenario(kind)))
          told = [[w for w in metrics.validity(one, self.scenario(kind), hidden) if "no step sees" in w] for one in sig]
          self.assertEqual((told[0], len(told[1])), ([], 1))
    # a caller that gives none is held to the built-in ones
    self.assertFalse([w for w in metrics.validity(Signals(self.unseen(1.4)), self.scenario("control")) if "no step sees" in w])


class TestAStintThatStartsOnTheFirstStep(unittest.TestCase):
  """The first request of a stint is held against the wheel wherever the stint starts, also on the first step
  of the window: what the channel did one step before says whether it starts there. Where that step shows
  nothing to go by, the scenario is not judged."""
  WHY = ("{}/wire/angle is in force at the first step of the window, and the step before shows nothing to tell a start "
         + "from a request that goes on (no frame, an old one, one not valid or not sound, or an enable value that is not defined)")

  def setUp(self):
    self.t, self.arrays = drive()

  def build(self, on_from, step=10.0, frames_from=None, base=None, prefix="out"):
    """The angle channel on from a time on, asking for 10 degrees off the wheel from 5.0 s on."""
    out = copy(self.arrays if base is None else base)
    key = f"{prefix}/wire/angle"
    t = out[f"{key}/t"]
    out[f"{key}/cmd"] = np.where(t >= 5.0, out[f"{key}/cmd"] + step, out[f"{key}/cmd"])
    out[f"{key}/enable"] = np.where(t >= on_from, 1.0, 0.0)
    if frames_from is not None:
      self.drop(out, t < frames_from, prefix)
    return out

  def drop(self, arrays, which, prefix="out"):
    key = f"{prefix}/wire/angle"
    for column in ("t", "enable", "cmd", "ok", "msgValid"):
      arrays[f"{key}/{column}"] = arrays[f"{key}/{column}"][~which]
    return arrays

  def before(self, arrays, prefix="out", **columns):
    """Change the frame one step before 5.0 s."""
    held = int(np.flatnonzero(arrays[f"{prefix}/wire/angle/t"] < 5.0)[-1])
    for column, value in columns.items():
      arrays[f"{prefix}/wire/angle/{column}"][held] = value
    return arrays

  def gap(self, arrays, seconds, prefix="out"):
    """No frame for this long before 5.0 s."""
    t = arrays[f"{prefix}/wire/angle/t"]
    return self.drop(arrays, (t > 5.0 - seconds - 0.005) & (t < 4.995), prefix)

  def scenario(self, w0=5.0, **extra):
    return {**scenario("lane_keep", self.t), "window": [w0, 15.0], **extra}

  def start_step(self, arrays, w0=5.0):
    return metrics.build_metrics(Signals(arrays), self.scenario(w0), {})["angle_start_step_max"]

  def known(self, arrays, w0=5.0, prefix="out"):
    return metrics.first_step_start(Signals(arrays), metrics.make_grid(w0, 15.0), prefix, "angle")

  def test_the_step_before_the_window_says_what_the_first_step_is(self):
    self.assertEqual((self.known(self.build(5.0)), self.start_step(self.build(5.0))), (True, 10.0))  # off the step before: a start, measured
    self.assertEqual(self.start_step(self.build(5.0), w0=4.99), 10.0)                                # as it is one step into a window
    self.assertEqual((self.known(self.build(0.0)), self.start_step(self.build(0.0))), (False, 0.0))  # on the step before: no start
    self.assertEqual((self.known(self.build(4.99)), self.start_step(self.build(4.99))), (False, 0.0))  # started a step before: not of this window
    self.assertEqual(self.known(self.build(6.0)), False)                                             # not in force at the first step
    # nothing before, or nothing a step before: not known, which is not a start step of zero
    for arrays in (self.build(5.0, frames_from=5.0), self.build(0.0, frames_from=5.0), self.build(0.0, frames_from=4.995)):
      self.assertIsNone(self.known(arrays))
      self.assertTrue(math.isnan(self.start_step(arrays)))
    self.assertEqual((self.known(self.build(0.0, frames_from=4.99)), self.start_step(self.build(0.0, frames_from=4.99))), (False, 0.0))

  def test_the_frame_a_step_before_has_to_say_something_of_that_moment(self):
    for on_from, what in ((5.0, True), (0.0, False)):
      # a frame that is no older than 50 ms, sound, in a valid message, with a defined enable: it says what it says
      self.assertEqual(self.known(self.gap(self.build(on_from), 0.04)), what)
      cases = {"old": self.gap(self.build(on_from), 0.08), "long gone": self.gap(self.build(on_from), 2.0),
               "wrong checksum or length": self.before(self.build(on_from), ok=0.0), "message not valid": self.before(self.build(on_from), msgValid=0.0),
               "enable not defined": self.before(self.build(on_from), enable=-1.0), "enable not a number": self.before(self.build(on_from), enable=np.nan),
               "enable something else": self.before(self.build(on_from), enable=2.0)}
      for name, arrays in cases.items():
        with self.subTest(on_from=on_from, case=name):
          self.assertIsNone(self.known(arrays))
          self.assertTrue(math.isnan(self.start_step(arrays)))
          self.assertIn("candidate: " + self.WHY.format("out"), evaluate(self.scenario(), self.build(0.0), arrays)["invalid"])
    # one column shorter than the others says nothing either
    short = self.build(5.0)
    short["out/wire/angle/ok"] = short["out/wire/angle/ok"][:-1]
    self.assertIsNone(self.known(short))

  def test_the_later_starts_of_a_window_are_measured_all_the_same(self):
    twice = self.build(5.0)
    t = twice["out/wire/angle/t"]
    twice["out/wire/angle/enable"][(t >= 8.0) & (t < 9.0)] = 0.0
    twice["out/wire/angle/cmd"][t >= 9.0] += 5.0
    self.assertEqual(self.start_step(twice), 15.0)                       # the larger of the two
    going = copy(twice)
    going["out/wire/angle/enable"][t < 5.0] = 1.0
    self.assertEqual((self.known(going), self.start_step(going)), (False, 15.0))  # and of the one, when the first step is no start
    unknown = self.drop(copy(twice), t < 5.0)
    self.assertIsNone(self.known(unknown))
    self.assertEqual(self.start_step(unknown), 15.0)                     # the start at 9.0 s is measured whatever the first step is
    self.assertIn("candidate: " + self.WHY.format("out"), evaluate(self.scenario(), twice, unknown)["invalid"])  # and the scenario is not judged

  def test_a_start_on_the_first_step_is_compared_in_every_mode(self):
    # the recording and the baseline steer all along, 10 degrees off the wheel from 5.0 s on; the candidate starts there
    recorded = self.build(0.0, prefix="log")
    base, cand = self.build(0.0, base=recorded), self.build(5.0, base=recorded)
    sc = self.scenario(recorded_commit="a" * 40)
    by_declaration = {(declared, strict, release): "PASS" if declared else "FAIL" for declared in (False, True) for strict in (False, True)
                      for release in (False, True)}
    result = evaluate(sc, base, cand, commits={"baseline": "a" * 40, "candidate": "b" * 40})
    row = metric(result, "angle_start_step_max")
    self.assertEqual((row["baseline"], row["candidate"], row["status"]), (0.0, 10.0, "moved"))
    self.assertEqual([m["metric"] for m in result["metrics"] if m["status"] == "moved"], ["angle_start_step_max"])
    self.assertEqual(in_every_mode(sc, base, cand), by_declaration)
    # two builds that both start there by the same step are the same, and so are two that both go on
    self.assertEqual(set(in_every_mode(sc, cand, cand).values()), {"PASS"})
    self.assertEqual(set(in_every_mode(sc, base, base).values()), {"PASS"})
    # a frame a step before that is fresh and says off, 40 ms old: still a start, compared the same way
    self.assertEqual(in_every_mode(sc, base, self.gap(copy(cand), 0.04)), by_declaration)

  INSIDE = ("{}/wire/angle is in force at {} steps inside the window where the step before shows nothing to tell a start "
            + "from a request that goes on (no frame, an old one, one not valid or not sound, or an enable value that is not defined)")

  def without(self, arrays, first, last, prefix="out"):
    """No angle frame from first to last, both included."""
    t = arrays[f"{prefix}/wire/angle/t"]
    return self.drop(arrays, (t > first - 0.005) & (t < last + 0.005), prefix)

  def at(self, arrays, when, prefix="out", **columns):
    held = int(np.searchsorted(arrays[f"{prefix}/wire/angle/t"], when + 0.001)) - 1
    for column, value in columns.items():
      arrays[f"{prefix}/wire/angle/{column}"][held] = value
    return arrays

  def test_one_rule_for_the_step_before_at_the_edge_and_inside(self):
    recorded = self.build(0.0, prefix="log")
    going, starting = self.build(0.0, base=recorded), self.build(9.0, base=recorded)   # on all along; on from 9.0 s, 10 degrees off the wheel
    sc = self.scenario(recorded_commit="a" * 40)
    grid = metrics.make_grid(5.0, 15.0)

    def told(arrays, prefix="out"):
      starts, unknown = metrics.angle_starts(Signals(arrays), grid, prefix)
      return [round(float(grid[i]), 2) for i in starts], [round(float(grid[i]), 2) for i in unknown]
    self.assertEqual((told(going), told(starting)), (([], []), ([9.0], [])))
    # the step before a start is 8.99 s. What it has to be is what the step before the window has to be.
    known = {
      "frames stop for 50 ms before it": lambda a: self.without(a, 8.95, 8.99),         # the frame from 8.94 s is 50 ms old at 8.99 s
      "frames 4 ms off the steps": lambda a: a["out/wire/angle/t"].__iadd__(0.004),
      "a command set to what it was": lambda a: self.at(a, 9.02, cmd=float(a["out/wire/angle/cmd"][-1])),  # (nothing changed: a control)
    }
    unknown = {
      "frames stop for 60 ms before it": lambda a: self.without(a, 8.94, 8.99),          # the frame from 8.93 s is 60 ms old at 8.99 s
      "frames stop for a second before it": lambda a: self.without(a, 8.0, 8.99),
      "the frame before it is not sound": lambda a: self.at(a, 8.99, ok=0.0),
      "the frame before it is in a message not valid": lambda a: self.at(a, 8.99, msgValid=0.0),
      "the frame before it has an enable value that is not defined": lambda a: self.at(a, 8.99, enable=-1.0),
    }
    for name, change in known.items():
      for arrays, what in ((starting, ([9.0], [])), (going, ([], []))):
        with self.subTest(case=name, on_from=what):
          changed = copy(arrays)
          change(changed)
          expected = ([9.01], []) if name.startswith("frames 4 ms") and what[0] else what  # (seen by the step after it is sent)
          self.assertEqual(told(changed), expected)
          self.assertFalse([w for w in evaluate(sc, going, changed)["invalid"] if "steps inside the window" in w])
          if what[0]:
            self.assertEqual(self.start_step(changed), 10.0)
    for name, change in unknown.items():
      for arrays in (starting, going):  # whether it was a start or not: that is what is not known
        with self.subTest(case=name, starting=arrays is starting):
          changed = copy(arrays)
          change(changed)
          self.assertEqual(told(changed), ([], [9.0]))
          self.assertTrue(math.isnan(self.start_step(changed)))
          for b, c, said in ((going, changed, ["candidate: " + self.INSIDE.format("out", 1)]), (changed, going, ["baseline: " + self.INSIDE.format("out", 1)])):
            self.assertEqual([w for w in evaluate(sc, b, c)["invalid"] if "steps inside the window" in w], said)
            self.assertEqual(set(in_every_mode(sc, b, c).values()), {"INVALID"})
    # A frame that is not sound says nothing of the step it is held at, whatever follows: a request that goes
    # on over it is not known to. One that is off there and starts a step later than that is a start.
    self.assertEqual((told(self.at(copy(going), 8.98, ok=0.0)), told(self.at(copy(starting), 8.98, ok=0.0))), (([], [8.99]), ([9.0], [])))
    # Frames that stop while the request is in force and come back with it in force: no step in between
    # starts anything, and the step that holds the first frame again is not known to go on.
    self.assertEqual((told(self.without(copy(going), 9.01, 9.2)), told(self.without(copy(starting), 9.01, 9.2))), (([], [9.21]), ([9.0], [9.21])))
    self.assertEqual(told(self.without(copy(going), 9.01, 9.05)), ([], []))  # 50 ms without them is not that
    # the recording's own request is held to the same, for both builds replayed against it
    cut = self.without(copy(going), 8.94, 8.99, prefix="log")
    self.assertEqual(told(cut, "log"), ([], [9.0]))
    self.assertEqual([w for w in evaluate(sc, cut, cut)["invalid"] if "steps inside the window" in w],
                     ["baseline: " + self.INSIDE.format("log", 1), "candidate: " + self.INSIDE.format("log", 1)])
    self.assertEqual(set(in_every_mode(sc, cut, cut).values()), {"INVALID"})
    # a request that is off when its frames come back started nothing, and neither did one that stays off
    off_after = self.without(copy(going), 8.94, 8.99)
    off_after["out/wire/angle/enable"][off_after["out/wire/angle/t"] > 8.5] = 0.0
    self.assertEqual(told(off_after), ([], []))
    # the starts that can be measured still are: one at 7.0 s that is known, one at 9.0 s that is not
    twice = copy(starting)
    t = twice["out/wire/angle/t"]
    twice["out/wire/angle/enable"][:] = np.where(((t >= 7.0) & (t < 8.0)) | (t >= 9.0), 1.0, 0.0)
    self.without(twice, 8.94, 8.99)
    self.assertEqual(told(twice), ([7.0], [9.0]))
    self.assertEqual(self.start_step(twice), 10.0)
    self.assertEqual([w for w in evaluate(sc, going, twice)["invalid"] if "steps inside the window" in w], ["candidate: " + self.INSIDE.format("out", 1)])

  def test_both_sides_of_the_windows_first_step(self):
    recorded = self.build(0.0, prefix="log")
    going = self.build(0.0, base=recorded)
    sc = self.scenario(recorded_commit="a" * 40)
    first, inside = self.WHY.format("out"), self.INSIDE.format("out", 1)

    def said(arrays):
      invalid = evaluate(sc, going, arrays)["invalid"]
      return [w.removeprefix("candidate: ") for w in invalid if "first step of the window" in w or "steps inside the window" in w]
    # The same stretch without frames, ending one step before a start: before the window, across its edge, and
    # inside it. The frames are sent 2 ms before the steps, so each is seen by the step it is of: with five
    # missing the last one is 52 ms old one step before the start, with four it is 42 ms old.
    for on_from, gap, expected in ((5.0, (4.95, 4.99), [first]), (5.01, (4.96, 5.0), [inside]), (5.02, (4.97, 5.01), [inside]),
                                   (5.0, (4.96, 4.99), []), (5.01, (4.97, 5.0), []), (5.02, (4.98, 5.01), [])):
      with self.subTest(on_from=on_from, gap=gap):
        cand = self.without(self.build(on_from, base=recorded), *gap)
        cand["out/wire/angle/t"] = cand["out/wire/angle/t"] - 0.002
        self.assertEqual(said(cand), expected)
        self.assertEqual(set(in_every_mode(sc, going, cand).values()), {"INVALID"} if expected else {"FAIL", "PASS"})
        if not expected:
          self.assertEqual(self.start_step(cand), 10.0)
    # a request that goes on across the edge with its frames: nothing to say on either side of it
    self.assertEqual(said(going), [])

  NO_WHEEL = ("candidate: out/wire/angle starts {} times at a step the recording has no fresh, valid wheel angle for: "
              + "a start is not held against a wheel that was not measured")

  def wheel_cases(self, at):
    """Changes to the recorded car state around a moment: (change, whether the wheel is still measured there)."""
    def drop(keep):
      def change(arrays):
        t = arrays["log/carState/t"]
        for key in [k for k in arrays if k.startswith("log/carState/")]:
          arrays[key] = arrays[key][keep(t)]
      return change

    def mark(column, value):
      def change(arrays):
        arrays[f"log/carState/{column}"][int(np.searchsorted(arrays["log/carState/t"], at + 0.001)) - 1] = value
      return change

    def shift(by):
      def change(arrays):
        arrays["log/carState/t"] = arrays["log/carState/t"] + by
      return change
    return {
      "the first car state comes 10 ms later": (drop(lambda t: t > at + 0.005), False),
      "the last car state is 100 ms old": (drop(lambda t: (t < at - 0.095) | (t > at + 0.005)), False),
      "the last car state is 60 ms old": (drop(lambda t: (t < at - 0.055) | (t > at + 0.005)), False),
      "CAN not valid in that sample": (mark("canValid", 0.0), False),
      "the message not valid": (mark("msgValid", 0.0), False),
      "car state 4 ms later throughout": (shift(0.004), True),   # the one from 6 ms before is held
      "car state 4 ms earlier throughout": (shift(-0.004), True),
      "the last car state is 40 ms old": (drop(lambda t: (t < at - 0.035) | (t > at + 0.005)), True),
      "a sample missing where nothing starts": (drop(lambda t: (t < at + 1.0) | (t > at + 1.105)), True),
      "CAN not valid a step later": (lambda arrays: arrays["log/carState/canValid"].__setitem__(
        int(np.searchsorted(arrays["log/carState/t"], at + 0.011)) - 1, 0.0), True),
    }

  def test_every_start_is_held_against_a_wheel_that_was_measured(self):
    _, arrays = drive(wheel=5.0)  # (inside what lane keeping is judged at: the fixture is one the lane is measured in)
    sc = self.scenario(recorded_commit="a" * 40)
    whole = self.build(0.0, base=self.build(0.0, base=arrays, prefix="log"))
    self.assertEqual(set(in_every_mode(sc, whole, whole).values()), {"PASS"})
    self.assertGreater(metrics.recorded_metrics(Signals(whole), sc)["lane_eligible_s"], 9.0)
    for at, starts_at in ((5.0, "the first step"), (9.0, "a later step")):
      recorded = self.build(0.0, base=arrays, prefix="log")
      for name, (change, measured) in self.wheel_cases(at).items():
        with self.subTest(start=starts_at, case=name):
          log = copy(recorded)
          change(log)
          base = self.build(0.0, base=log)
          cand = self.build(at, base=log)
          if at != 5.0:
            cand["out/wire/angle/enable"][:] = np.where((cand["out/wire/angle/t"] >= 8.0) & (cand["out/wire/angle/t"] < at), 0.0, 1.0)
          self.assertEqual(self.known(cand), at == 5.0)
          starts, _ = metrics.angle_starts(Signals(cand), metrics.make_grid(5.0, 15.0), "out")
          self.assertEqual(len(starts), 1)
          self.assertEqual(bool(metrics.wheel_measured(Signals(cand), metrics.make_grid(5.0, 15.0)[starts])[0]), measured)
          why = [w for w in evaluate(sc, base, cand)["invalid"] if "wheel angle" in w]
          if measured:
            # held against the wheel as it was, 5 degrees: the request starts 10 degrees off it
            self.assertEqual((self.start_step(cand), why), (10.0, []))
            self.assertEqual(metric(evaluate(sc, base, cand, commits={"baseline": "a" * 40, "candidate": "b" * 40}), "angle_start_step_max")["status"], "moved")
          else:
            # not against a wheel of zero, which made it 15 degrees
            self.assertTrue(math.isnan(self.start_step(cand)))
            self.assertEqual(why, [self.NO_WHEEL.format(1)])
            self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"INVALID"})
            # a build that goes on steering there starts nothing, and is held to no wheel
            self.assertEqual([w for w in evaluate(sc, base, base)["invalid"] if "wheel angle" in w], [])
    # The wheel is the one measured when the starting frame was sent, not at the step that sees the frame:
    # a frame sent at 9.004 s is seen by the step at 9.010 s, and a car state from 9.010 s came after it.
    recorded = self.build(0.0, base=arrays, prefix="log")
    state = lambda log, at: int(np.searchsorted(log["log/carState/t"], at + 0.001)) - 1  # noqa: E731
    for name, invalid_at, measured in (("the one before it is not valid, the one after it is", 9.0, False),
                                       ("the one before it is valid, the one after it is not", 9.01, True), ("both are valid", None, True)):
      with self.subTest(case=name):
        log = copy(recorded)
        log["log/carState/steeringAngleDeg"][state(log, 9.01)] = 12.0  # where the wheel went afterwards
        if invalid_at is not None:
          log["log/carState/canValid"][state(log, invalid_at)] = 0.0
        base, cand = self.build(0.0, base=log), self.build(9.0, base=log)
        cand["out/wire/angle/enable"][:] = np.where((cand["out/wire/angle/t"] >= 8.0) & (cand["out/wire/angle/t"] < 9.0), 0.0, 1.0)
        cand["out/wire/angle/t"] = cand["out/wire/angle/t"] + 0.004
        grid = metrics.make_grid(5.0, 15.0)
        starts, unknown = metrics.angle_starts(Signals(cand), grid, "out")
        self.assertEqual((np.round(grid[starts], 3).tolist(), len(unknown)), ([9.01], 0))
        sent, commands = metrics.start_frames(Signals(cand), grid, "out", starts)
        self.assertEqual((np.round(sent, 3).tolist(), commands.tolist()), ([9.004], [15.0]))
        why = [w for w in evaluate(sc, base, cand)["invalid"] if "wheel angle" in w]
        if measured:
          self.assertEqual((self.start_step(cand), why), (10.0, []))  # against 5 degrees, not the 12 of the later sample
        else:
          self.assertTrue(math.isnan(self.start_step(cand)))
          self.assertEqual(why, [self.NO_WHEEL.format(1)])
          self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"INVALID"})
    # two starts, one of them measured: that one counts, and the scenario is not judged for the other
    recorded = self.build(0.0, base=arrays, prefix="log")
    self.wheel_cases(9.0)["CAN not valid in that sample"][0](recorded)
    twice = self.build(5.0, base=recorded)
    twice["out/wire/angle/enable"][(twice["out/wire/angle/t"] >= 8.0) & (twice["out/wire/angle/t"] < 9.0)] = 0.0
    self.assertEqual(self.start_step(twice), 10.0)
    self.assertEqual([w for w in evaluate(sc, self.build(0.0, base=recorded), twice)["invalid"] if "wheel angle" in w], [self.NO_WHEEL.format(1)])

  def test_a_first_step_nothing_is_known_of_is_not_judged_in_any_mode(self):
    recorded = self.build(0.0, prefix="log")
    base = self.build(0.0, base=recorded)
    sc = self.scenario(recorded_commit="a" * 40)
    self.assertEqual(set(in_every_mode(sc, base, base).values()), {"PASS"})
    for on_from in (5.0, 0.0):  # whether it would have been a start or not
      cases = {"no frame before": self.build(on_from, frames_from=5.0, base=recorded), "old": self.gap(self.build(on_from, base=recorded), 0.08),
               "not sound": self.before(self.build(on_from, base=recorded), ok=0.0), "not valid": self.before(self.build(on_from, base=recorded), msgValid=0.0),
               "not defined": self.before(self.build(on_from, base=recorded), enable=-1.0)}
      for name, unknown in cases.items():
        with self.subTest(on_from=on_from, case=name):
          why = self.WHY.format("out")
          # as the candidate, as the baseline, and as both: whatever is declared, strict or not, for a release or not
          for b, c, said in ((base, unknown, ["candidate: " + why]), (unknown, base, ["baseline: " + why]),
                             (unknown, unknown, ["baseline: " + why, "candidate: " + why])):
            self.assertEqual(set(in_every_mode(sc, b, c).values()), {"INVALID"})
            invalid = evaluate(sc, b, c, declared=EVERYTHING, commits={"baseline": "a" * 40, "candidate": "b" * 40})["invalid"]
            self.assertEqual([w for w in invalid if "first step of the window" in w], said)
    # the recording's own request is held to the same: both builds are replayed against it
    cut = self.drop(copy(base), base["log/wire/angle/t"] < 5.0, "log")
    self.assertEqual(set(in_every_mode(sc, cut, cut).values()), {"INVALID"})
    self.assertIn("candidate: " + self.WHY.format("log"), evaluate(sc, cut, cut)["invalid"])
    # a window whose first step has the channel off needs nothing from before it: its start is inside the window
    late = self.build(6.0, frames_from=5.0, base=recorded)
    self.assertFalse([w for w in evaluate(sc, base, late)["invalid"] if "first step of the window" in w])
    self.assertEqual(self.start_step(late), 10.0)
    # torque and acceleration in force at the first step are not what this is about
    others = copy(base)
    for name in ("torque", "accel"):
      t = others[f"out/wire/{name}/t"]
      for column in ("t", "enable", "cmd", "ok", "msgValid"):
        others[f"out/wire/{name}/{column}"] = others[f"out/wire/{name}/{column}"][t >= 5.0]
    self.assertFalse([w for w in evaluate(sc, base, others)["invalid"] if "first step of the window" in w])


class TestTheCarIsToldOfTheBytesRead(TestKeptResultsAndTheSandbox):
  """What a worker says of a recording's car counts for the run, and so for reuse, only when it says of which
  bytes it says so, read to their end, and they are the recording this run read."""
  MODES = ((), ("--strict",), ("--release",), ("--release", "--strict"), ("--declare", "*:*"), ("--release", "--strict", "--declare", "*:*"))

  def recordings_after(self, *extra, **env):
    made = []
    real = run.Recordings

    def keeping(*a, **k):
      made.append(real(*a, **k))
      return made[-1]
    with mock.patch.object(run, "Recordings", keeping), mock.patch.dict(os.environ, env):
      _, reused, started, _ = self.reused(None, *extra)
    return reused, started, made[-1]

  def test_a_worker_that_read_other_bytes_or_part_of_them_or_does_not_say(self):
    key = (str(self.root / "segment.bin"),)
    for extra in self.MODES:
      self.reused(None, *extra)  # kept, whatever was there
      self.assertEqual(self.reused(None, *extra)[1:3], (2, 0))
      for how in ("unsaid", "other", "fewer", "cut"):
        with self.subTest(extra=extra, how=how):
          reused, started, recordings = self.recordings_after(*extra, GATE_FAKE_READ=how)
          self.assertEqual((reused, started, recordings.knows(key), recordings.has_none(key), recordings.unidentified), (0, 2, False, False, 1))
      # the same for a car the recording names no number for
      reused, started, recordings = self.recordings_after(*extra, GATE_FAKE_READ="other", GATE_FAKE="no-number:*")
      self.assertEqual((reused, started, recordings.has_none(key)), (0, 2, False))
      reused, started, recordings = self.recordings_after(*extra)
      self.assertEqual((reused, started, recordings.knows(key)), (2, 0, True))

  def test_a_recording_that_held_other_bytes_while_the_car_was_read(self):
    segment = self.root / "segment.bin"
    for extra in self.MODES:
      with self.subTest(extra=extra):
        self.reused(None, *extra)  # kept, whatever was there
        self.assertEqual(self.reused(None, *extra)[1:3], (2, 0))
        real = run.work_in

        def swapped(own, build, job, timeout_s, recordings, said=None, real=real):
          if not job.get("identify"):
            return real(own, build, job, timeout_s, recordings, said)
          segment.write_bytes(b"another recording, of another car")  # what the worker reads
          try:
            return real(own, build, job, timeout_s, recordings, said)
          finally:
            segment.write_bytes(b"recording")                        # and what is there again when the runner looks
        # One build at a time, so that nothing replays while the recording holds the other bytes. The build
        # asked first is told nothing by that worker and replays; its replay reads the recording as it is and
        # says so, and on that the other build's kept result is taken.
        with mock.patch.object(run, "work_in", swapped):
          self.assertEqual(self.reused(None, "--jobs", "1", *extra)[1:3], (1, 1))
        self.assertEqual(self.reused(None, *extra)[1:3], (2, 0))
        # and with the worker's word alone, nothing is known of the car
        recordings = run.Recordings()
        build = run.describe_build(f"{self.root / 'same'}=old", "baseline")
        job = {"id": "one", "segments": [str(segment)]}
        recordings.identity(str(segment))
        with mock.patch.object(run, "work_in", swapped):
          run.identify(build, job, self.root, 60, recordings)
        self.assertEqual((recordings.knows((str(segment),)), recordings.unidentified), (False, 1))
        run.identify(build, job, self.root, 60, recordings)
        self.assertEqual((recordings.knows((str(segment),)), recordings.unidentified), (True, 0))

  def test_what_the_runner_takes_a_worker_to_have_read(self):
    recordings = run.Recordings()
    segment = self.root / "segment.bin"
    known = hashlib.sha256(segment.read_bytes()).hexdigest()
    segments = [str(segment)]
    self.assertTrue(run.read_as_known({"read": [known], "whole": True}, segments, recordings))
    for heard in ({}, {"read": [known]}, {"read": [known], "whole": False}, {"read": [known], "whole": 1}, {"read": [known], "whole": "yes"},
                  {"read": ["0" * 64], "whole": True}, {"read": [], "whole": True}, {"read": [known, known], "whole": True},
                  {"read": known, "whole": True}, {"read": [known[:10]], "whole": True}, {"read": [None], "whole": True}, {"read": None, "whole": True}):
      with self.subTest(heard=heard):
        self.assertFalse(run.read_as_known(heard, segments, recordings))
    # two segments: each in its place
    other = self.root / "second.bin"
    other.write_bytes(b"second")
    second = hashlib.sha256(b"second").hexdigest()
    self.assertTrue(run.read_as_known({"read": [known, second], "whole": True}, [*segments, str(other)], recordings))
    self.assertFalse(run.read_as_known({"read": [second, known], "whole": True}, [*segments, str(other)], recordings))
    # the lines of the worker: noted for this worker, and never written
    log = self.root / "worker.log"
    said: dict = {}
    lines = [worker.READ_LINE + json.dumps({"segments_sha256": [known], "whole": True}), worker.SECRETS_LINE + json.dumps(["XXXXXXXXXXX000001"]), "a line"]
    run.copy_redacted(io.BytesIO(("\n".join(lines) + "\n").encode()), log, recordings, tuple(segments), said)
    self.assertEqual((said, log.read_text()), ({"read": [known], "whole": True, "told": True, "end": True}, "a line\n"))
    # A copier that stops before the worker's output ends has not heard all of it: what it noted until then is
    # not said to be all, and the runner takes nothing of the car from it (work_in asks for the end).
    class Breaks(io.BytesIO):
      def readline(self, *args):
        line = super().readline(*args)
        if line.startswith(b"a line"):
          raise OSError("the pipe broke")
        return line
    said = {}
    run.copy_redacted(Breaks(("\n".join(lines) + "\nmore\n").encode()), log, recordings, tuple(segments), said)
    self.assertEqual(said, {"read": [known], "whole": True, "told": True})
    for line in ("not json", "[]", '"text"', json.dumps({"whole": True}), json.dumps({"segments_sha256": [known]})):
      said = {}
      run.copy_redacted(io.BytesIO((worker.READ_LINE + line + "\n").encode()), log, recordings, tuple(segments), said)
      self.assertFalse(run.read_as_known(said, segments, recordings), line)
      self.assertEqual(log.read_text(), "")


class TestTheWorkerSaysWhatItRead(unittest.TestCase):
  def car(self, vin):
    class Car:
      carFingerprint, brand = "CAR", "brand"

      @property
      def carVin(self):
        if isinstance(vin, Exception):
          raise vin
        return vin
    return [types.SimpleNamespace(which=lambda: "carParams", carParams=Car(), logMonoTime=0)]

  def identify(self, vin, cut=()):
    def load(segments, t0, t1, into, extent=None):
      into.extend(cut)
      return self.car(vin), ["d" * 64 for _ in segments]
    printed = io.StringIO()
    with mock.patch.object(worker, "load_messages", load), contextlib.redirect_stdout(printed):
      ok = worker.identify({"segments": ["x", "y"]})
    return ok, [line for line in printed.getvalue().split("\n") if line]

  def test_asked_whose_car_it_is(self):
    read = worker.READ_LINE + json.dumps({"segments_sha256": ["d" * 64, "d" * 64], "whole": True})
    kept_out = worker.KEEP_OUT_LINE + json.dumps(["XXXXXXXXXXX000001"])  # said first, whatever follows
    self.assertEqual(self.identify("XXXXXXXXXXX000001"), (True, [kept_out, read, worker.SECRETS_LINE + json.dumps(["XXXXXXXXXXX000001"])]))
    self.assertEqual(self.identify(""), (True, [read, worker.SECRETS_LINE + "[]"]))  # a car the recording names no number for
    # a number that cannot be read is not a car without one, and part of a recording is not the recording
    for vin, cut in ((RuntimeError("no such field"), ()), (None, ()), ("XXXXXXXXXXX000001", (1,)), ("", (0,))):
      with self.subTest(vin=vin, cut=cut):
        ok, lines = self.identify(vin, cut)
        self.assertFalse(ok)
        self.assertFalse([line for line in lines if line.startswith((worker.SECRETS_LINE, worker.READ_LINE))])
    with mock.patch.object(worker, "load_messages", side_effect=OSError("no log")), contextlib.redirect_stdout(io.StringIO()) as printed:
      self.assertFalse(worker.identify({"segments": ["x"]}))
    self.assertEqual(printed.getvalue(), "the recorded car could not be read: OSError\n")

  def test_a_number_that_cannot_be_read_is_not_an_empty_one(self):
    self.assertEqual(worker.car_identity(self.car("XXXXXXXXXXX000001"))[4], "XXXXXXXXXXX000001")
    self.assertEqual(worker.car_identity(self.car(""))[4], "")
    self.assertIsNone(worker.car_identity(self.car(RuntimeError("no such field")))[4])
    self.assertIsNone(worker.car_identity(self.car(None))[4])

  def replay(self, msgs, cut=(), car="CAR"):
    """The worker's replay as far as it gets on these messages: (whether it ended well, its lines, its result, everything it wrote)."""
    with tempfile.TemporaryDirectory() as d:
      def load(segments, t0, t1, into, extent=None):
        into.extend(cut)
        return msgs, ["0" * 64 for _ in segments]
      job = {"id": "s", "build": "b", "nonce": "n1", "out_dir": d, "segments": ["x", "y"], "window": [0, 1], "wire_profiles": {}, "tell_runner": True}
      printed = io.StringIO()
      with mock.patch.object(worker, "load_messages", load), contextlib.redirect_stdout(printed):
        ok = worker.run(job)
      written = "\n".join(path.read_text(errors="replace") for path in Path(d).rglob("*") if path.is_file())
      meta = json.loads((Path(d) / "meta.json").read_text())
      return ok, [line for line in printed.getvalue().split("\n") if line], meta, written + "\n".join(str(path) for path in Path(d).rglob("*"))

  def lines(self, lines, marker):
    return [json.loads(line[len(marker):]) for line in lines if line.startswith(marker)]

  def test_a_replay_says_what_it_read_and_nothing_of_a_car_it_could_not_read(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    number = "XXXXXXXXXXX000001"
    for vin, numbers in ((number, [[number]]), ("", [[]]), (RuntimeError("no such field"), [])):
      with self.subTest(vin=vin):
        _, lines, _, _ = self.replay([can, *self.car(vin)])
        self.assertEqual(self.lines(lines, worker.READ_LINE), [{"segments_sha256": ["0" * 64, "0" * 64], "whole": True}])
        self.assertEqual(self.lines(lines, worker.SECRETS_LINE), numbers)

  def test_a_recording_that_was_not_read_to_its_end_is_not_replayed(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    number = "XXXXXXXXXXX000001"
    for cut, named in (((0,), "segment 1"), ((1,), "segment 2"), ((0, 1), "segment 1, 2")):
      with self.subTest(cut=cut):
        ok, lines, meta, written = self.replay([can, *self.car(number)], cut)
        self.assertFalse(ok)
        self.assertEqual((meta["status"], "signals_sha256" in meta), ("error", False))
        self.assertIn(f"RuntimeError: {worker.CUT_SHORT} ({named} of it): nothing is replayed from part of a recording", meta["error"])
        # nothing is said of the car or of what was read, and the number it holds is kept out all the same
        self.assertEqual((self.lines(lines, worker.READ_LINE), self.lines(lines, worker.SECRETS_LINE)), ([], []))
        self.assertEqual(self.lines(lines, worker.KEEP_OUT_LINE), [[number]])
        self.assertNotIn(number, written)
        self.assertNotIn("signals.npz", written)
    # read to its end, the same recording replays as far as this test lets it: it is not refused for that
    _, lines, meta, _ = self.replay([can, *self.car(number)])
    self.assertNotIn(worker.CUT_SHORT, meta.get("error", ""))
    self.assertEqual(len(self.lines(lines, worker.READ_LINE)), 1)

  def test_a_recording_of_more_than_one_car_is_not_replayed_and_tells_of_none(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    one, other = "XXXXXXXXXXX000001", "XXXXXXXXXXX000002"

    def of(vin, fingerprint="CAR", brand="brand"):
      msg = self.car(vin)[0]
      msg.carParams.carFingerprint, msg.carParams.brand = fingerprint, brand
      return msg
    refused = {"two numbers": ([of(one), of(other)], [one, other]), "a number and none": ([of(one), of("")], [one]),
               "none and a number": ([of(""), of(one)], [one]),
               "three, two alike": ([of(one), of(one), of(other)], [one, other]), "another platform": ([of(one), of(one, fingerprint="OTHER")], [one]),
               "another brand": ([of(one), of(one, brand="other")], [one]), "no number, another platform": ([of(""), of("", fingerprint="OTHER")], [])}
    for name, (cars, numbers) in refused.items():
      with self.subTest(case=name):
        self.assertRaisesRegex(RuntimeError, worker.NOT_ONE_CAR, worker.one_car, cars)
        ok, lines, meta, written = self.replay([can, *cars])
        self.assertFalse(ok)
        self.assertIn(f"RuntimeError: {worker.NOT_ONE_CAR}", meta["error"])
        self.assertEqual((self.lines(lines, worker.SECRETS_LINE), self.lines(lines, worker.READ_LINE)), ([], []))
        self.assertEqual(self.lines(lines, worker.KEEP_OUT_LINE), [numbers] if numbers else [])
        for number in numbers:
          self.assertNotIn(number, written)
        # asked whose car it is: no answer, and the numbers are kept out
        printed = io.StringIO()
        load = lambda segments, t0, t1, into, extent=None, cars=cars: (cars, ["d" * 64])  # noqa: E731
        with mock.patch.object(worker, "load_messages", load), contextlib.redirect_stdout(printed):
          self.assertFalse(worker.identify({"segments": ["x"]}))
        said = [line for line in printed.getvalue().split("\n") if line]
        self.assertEqual((self.lines(said, worker.SECRETS_LINE), self.lines(said, worker.READ_LINE)), ([], []))
        self.assertEqual(self.lines(said, worker.KEEP_OUT_LINE), [numbers] if numbers else [])
    # one car, named every time alike, however often: replayed and told
    for name, cars, told in (("twice", [of(one), of(one)], one), ("once", [of(one)], one), ("no number twice", [of(""), of("")], "")):
      with self.subTest(case=name):
        self.assertEqual(worker.one_car(cars)[0], told)
        _, lines, meta, _ = self.replay([can, *cars])
        self.assertNotIn(worker.NOT_ONE_CAR, meta.get("error", ""))
        self.assertEqual(self.lines(lines, worker.SECRETS_LINE), [[told] if told else []])
    # one of the times the number cannot be read: one car as far as anything says, and its number is not known
    cars = [of(one), of(RuntimeError("no such field"))]
    self.assertEqual(worker.one_car(cars), (None, [one]))
    _, lines, _, written = self.replay([can, *cars])
    self.assertEqual((self.lines(lines, worker.SECRETS_LINE), self.lines(lines, worker.KEEP_OUT_LINE)), ([], [[one]]))
    self.assertNotIn(one, written)
    # and what a failed replay writes of a number run together with other text is cleared of every one of them
    with mock.patch.object(worker, "car_identity", side_effect=RuntimeError(f"card said x{one}y and z{other}")):
      ok, lines, meta, written = self.replay([can, of(one), of(other)])
    self.assertEqual((ok, one in written or other in written), (False, False))
    self.assertIn("card said x[redacted]y and z[redacted]", meta["error"])

  def test_a_recording_the_reader_gives_up_on_is_not_read_to_its_end(self):
    import warnings as warnings_

    class Reader:
      @staticmethod
      def from_bytes(data):
        if data.startswith(b"cut"):
          warnings_.warn("Corrupted events detected", RuntimeWarning, stacklevel=1)
        return []
    fake_module(self, "openpilot.tools.lib.logreader", LogReader=Reader)
    with tempfile.TemporaryDirectory() as d:
      paths = []
      for name, data in (("a", b"whole"), ("b", b"cut short"), ("c", b"whole too"), ("d", b"cut as well")):
        (Path(d) / name).write_bytes(data)
        paths.append(str(Path(d) / name))
      cut: list = []
      with warnings_.catch_warnings():
        warnings_.simplefilter("error")  # the reader's warning is taken in, whatever the process does with warnings
        _, digests = worker.load_messages(paths, None, None, cut)
        self.assertEqual((cut, len(digests)), ([1, 3], 4))
        self.assertEqual(len(worker.load_messages(paths, None, None)[1]), 4)  # a caller that does not ask is told as before
        cut = []
        worker.load_messages(paths[::2], None, None, cut)
        self.assertEqual(cut, [])


class TestTheTreeIsReadLastOfAll(TestKeptResultsAndTheSandbox):
  """A kept result is taken for a build only when its tree is still the build after the worker that was asked
  whose car it is has run in it."""

  def test_a_tree_that_changes_while_the_car_is_read(self):
    for extra in ((), ("--strict",), ("--release",), ("--release", "--strict"), ("--declare", "*:*"), ("--release", "--strict", "--declare", "*:*")):
      with self.subTest(extra=extra):
        for name in ("same", "same2"):
          (self.root / name / ".gitignore").write_text("__pycache__/\n")
        self.reused(None, *extra)  # kept, whatever was there
        self.assertEqual(self.reused(None, *extra)[1:3], (2, 0))
        real = run.identify

        def changing(build, job, out_dir, timeout_s, recordings, real=real):
          real(build, job, out_dir, timeout_s, recordings)
          if Path(build["tree"]).name == "same2":
            (Path(build["tree"]) / ".gitignore").write_text("__pycache__/\nchanged while the car was read\n")
        with mock.patch.object(run, "identify", changing):
          code, reused, _, data = self.reused(None, *extra)
        # nothing kept is given to the tree that changed, and what is replayed in it now is not this build's either
        result = data["results"][0]
        self.assertEqual((code, result["verdict"], reused), (2, "NOT RUN", 1))
        self.assertIn("tree is not what it was when the gate started", json.dumps(result))


class TestARecordingOfTwoCarsInARun(TestKeptResultsAndTheSandbox):
  """The runner keeps every number such a recording holds out of what it writes, and takes nothing kept for it."""
  ONE, OTHER = "XXXXXXXXXXX000001", "XXXXXXXXXXX000002"

  def test_nothing_is_reused_and_no_number_is_written(self):
    for extra in ((), ("--strict",), ("--release",), ("--release", "--strict", "--declare", "*:*")):
      with self.subTest(extra=extra):
        self.reused(None, *extra)
        self.assertEqual(self.reused(None, *extra)[1:3], (2, 0))
        with mock.patch.dict(os.environ, {"GATE_FAKE_TWO_CARS": f"{self.ONE},{self.OTHER}"}):
          code, reused, started, data = self.reused(None, *extra)
        self.assertEqual((code, reused, started, data["verdict"]), (2, 0, 2, "NOT RUN"))
        out = self.root / "out"
        for path in out.rglob("*"):
          text = (path.read_bytes().decode(errors="replace") if path.is_file() else "") + str(path)
          self.assertNotIn(self.ONE, text, path.name)
          self.assertNotIn(self.OTHER, text, path.name)
        self.assertIn("[redacted]", (self.work("baseline") / "worker.log").read_text())

  def test_the_line_keeps_numbers_out_and_tells_of_no_car(self):
    recordings = run.Recordings()
    log = self.root / "worker.log"
    said: dict = {}
    lines = [worker.KEEP_OUT_LINE + json.dumps([self.ONE, self.OTHER]), f"card saw x{self.ONE}y and {self.OTHER} and Route0123456789abcdefXYZ"]
    run.copy_redacted(io.BytesIO(("\n".join(lines) + "\n").encode()), log, recordings, ("segment",), said)
    self.assertEqual((said, recordings.knows(("segment",))), ({"end": True}, False))
    self.assertEqual(log.read_text(), "card saw x[redacted]y and [redacted] and [withheld]\n")
    self.assertEqual(sorted(recordings.secrets()), [self.ONE, self.OTHER])
    for line in ("not json", "{}", '"text"'):
      run.copy_redacted(io.BytesIO((worker.KEEP_OUT_LINE + line + "\n").encode()), log, run.Recordings(), ("segment",), {})
      self.assertEqual(log.read_text(), "")


class TestNothingKeptIsTakenFromSharedMemory(TestKeptResultsAndTheSandbox):
  """A replay whose tree, recording or output is in the host's shared memory is not run, and nothing kept is
  taken for one either."""

  def test_the_places_are_looked_at(self):
    self.assertIsNone(isolation.host_shared_memory([str(self.root), "https://example.invalid/dev/shm/rlog.zst", "/tmp/dev/shm/x", "/dev/shmx/y"]))
    self.assertEqual(isolation.host_shared_memory([str(self.root), "/dev/shm/tree"]), "/dev/shm/tree")
    self.assertEqual(isolation.host_shared_memory(["/dev/shm"]), "/dev/shm")
    # A way that leads through it and ends outside it: a link kept there says where the path goes. With a
    # directory of this test standing in for the host's shared memory (nothing is written to the real one).
    shm, outside = self.root / "stand-in-shm", self.root / "outside"
    (shm / "kept").mkdir(parents=True)
    (outside / "tree").mkdir(parents=True)
    (shm / "kept" / "back").symlink_to(outside)           # a link in shared memory that points out of it
    (self.root / "via").symlink_to(shm / "kept" / "back")  # and a path that goes through that link
    through = self.root / "via" / "tree"
    self.assertEqual(os.path.realpath(through), os.path.realpath(outside / "tree"))  # where it ends up is outside
    self.assertEqual(isolation.host_shared_memory([str(outside / "tree"), str(through)], root=str(shm)), str(through))
    self.assertIsNone(isolation.host_shared_memory([str(outside / "tree")], root=str(shm)))
    # A name that leads in and a ".." that leads out again: the way went through it all the same. The ".." is
    # taken after the link is followed, not struck out against the link's name before anything is looked at.
    (shm / "deep").mkdir()
    (outside / "in").symlink_to(shm / "deep")
    for way in (outside / "in" / ".." / ".." / "outside" / "tree", outside / "in" / "." / ".." / ".." / "outside" / "tree"):
      self.assertEqual(os.path.realpath(way), os.path.realpath(outside / "tree"))  # it ends up outside
      self.assertEqual(isolation.host_shared_memory([str(way)], root=str(shm)), str(way))
    self.assertIsNone(isolation.host_shared_memory([str(outside / "tree" / ".." / "tree")], root=str(shm)))  # a ".." that never was inside
    (self.root / "plain").symlink_to(outside)              # links that never touch it are no part of this
    (outside / "up").symlink_to("../outside/tree")
    self.assertIsNone(isolation.host_shared_memory([str(self.root / "plain" / "up")], root=str(shm)))
    (outside / "round").symlink_to("round")                # a link to itself goes nowhere: taken as leading through
    self.assertEqual(isolation.host_shared_memory([str(outside / "round" / "x")], root=str(shm)), str(outside / "round" / "x"))
    link = self.root / "link"
    link.symlink_to("/dev/shm")  # a name that leads there, wherever it stands: nothing is written through it
    self.assertEqual(isolation.host_shared_memory([str(link / "tree")]), str(link / "tree"))

  PLACES = ("output", "worker", "interpreter", "installation", "recording", "tree", "wrapper")

  def test_a_kept_result_is_not_taken_for_such_a_replay(self):
    self.reused()
    self.assertEqual(self.reused()[1:3], (2, 0))
    seen = set()
    for which in ("same", "same2"):  # the baseline's, and the candidate's: whichever build is asked first
      for where in self.PLACES:
        for extra in ((), ("--strict",), ("--release",), ("--declare", "*:*")):
          with self.subTest(build=which, where=where, extra=extra):
            def there(paths, where=where, which=which):
              places = dict(zip(self.PLACES, (str(path) for path in paths), strict=True))  # every place a replay is given, and no other
              seen.add((Path(places["tree"]).name, Path(places["output"]).parent.name, places["recording"], Path(places["interpreter"]).name))
              self.assertEqual(Path(places["installation"]), Path(os.path.realpath(places["interpreter"])).parent.parent)
              return places[where] if Path(places["tree"]).name == which else None
            with mock.patch.object(isolation, "host_shared_memory", there):
              self.assertEqual(self.reused(None, *extra)[1:3], (1, 1))  # the other build's is taken, this one's is replayed
    self.assertEqual(seen, {("same", "baseline", str(self.root / "segment.bin"), "python"), ("same2", "candidate", str(self.root / "segment.bin"), "python")})
    self.assertEqual(self.reused()[1:3], (2, 0))

  def test_the_places_of_a_replay_are_one_list_for_starting_it_and_for_what_is_kept(self):
    inside = self.root / "installation" / "bin"
    inside.mkdir(parents=True)
    (inside / "python").write_text("")
    tree = self.root / "tree"
    (tree / ".venv" / "bin").mkdir(parents=True)
    (tree / ".venv" / "bin" / "python").symlink_to(inside / "python")
    build = {"tree": str(tree), "python": str(tree / ".venv" / "bin" / "python")}
    job = {"segments": [str(self.root / "segment.bin"), "https://example.invalid/rlog.zst"]}
    reads = run.reads(build, job)
    self.assertEqual(reads, [run.WORKER.parent, build["python"], self.root / "installation", str(self.root / "segment.bin")])
    places = isolation.replay_places([self.root / "out"], reads, build["tree"])
    self.assertEqual(places, [self.root / "out", *reads, build["tree"], isolation.WRAPPER.parent])
    self.assertIsNone(isolation.host_shared_memory(places))
    # an interpreter that is a name for one in shared memory, and so an installation there: a stand-in for where names lead
    real = os.path.realpath

    def leads(path, *a, **k):
      resolved = real(path, *a, **k)
      return resolved.replace(str(self.root / "installation"), "/dev/shm/installation") if str(self.root / "installation") in resolved else resolved
    with mock.patch.object(os.path, "realpath", leads):
      reads = run.reads(build, job)
      self.assertEqual(str(reads[2]), "/dev/shm/installation")
      self.assertEqual(isolation.host_shared_memory(isolation.replay_places([self.root / "out"], reads, build["tree"])), build["python"])
      # and the sandbox refuses to start that replay for the same place
      own = self.root / "own"
      own.mkdir()
      command, why = isolation.Sandbox().command([build["python"], "worker.py"], own, build["tree"], reads)
      if why is None or not why.startswith(isolation.UNSUPPORTED):  # (a host with no bwrap says that first)
        self.assertEqual((command, why), (None, f"a replay is given nothing of the host's shared memory, and {build['python']} is there: it is not run"))

  def test_nothing_of_the_car_is_taken_from_a_copier_that_stopped_early(self):
    real = run.copy_redacted

    def early(source, log_path, recordings, key=None, said=None):
      real(source, log_path, recordings, key, said)
      if said is not None:
        said.pop("end", None)  # it stopped before the worker's output ended
    self.assertEqual(self.reused()[1:3], (0, 2))
    with mock.patch.object(run, "copy_redacted", early):
      # the worker that was asked whose car it is was not heard to its end: nothing kept is taken on its word
      self.assertEqual(self.reused()[1], 0)
    self.assertEqual(self.reused()[1], 2)

  def test_a_fresh_result_from_a_worker_that_read_part_of_its_recording_is_not_taken(self):
    for extra in ((), ("--strict",), ("--release",), ("--declare", "*:*")):
      with self.subTest(extra=extra):
        with mock.patch.dict(os.environ, {"GATE_FAKE_READ": "cut"}):
          code, reused, started, data = self.reused(None, *extra)
        self.assertEqual((code, reused, started, data["verdict"]), (2, 0, 2, "NOT RUN"))
        self.assertIn("the worker did not read the recording to its end", json.dumps(data))
        # and nothing of it is kept: the next run replays
        self.assertEqual(self.reused(None, *extra)[1:3], (0, 2))
        self.assertEqual(self.reused(None, *extra)[1:3], (2, 0))


class TestAPortThatRefusesThePermission(WarmStartCase):
  """No build is given the permission over a port that holds a cancel when its bus is complete, or that was
  refusing it before it read anything."""
  FRAMES, START = TestPermissionAtTheStart.FRAMES, TestPermissionAtTheStart.START
  samples, port, reader, run_cycles, unsettled = (getattr(TestPermissionAtTheStart, name) for name in ("samples", "port", "reader", "run_cycles", "unsettled"))
  TOOK_BACK = TestPermissionAtTheStart.TOOK_BACK
  HOLDS = warm_start.UNSETTLED_START + ": the port holds a cancel from before the car's messages were complete"
  REFUSING = warm_start.UNSETTLED_START + ": the port was refusing it before it had read anything of the car"
  CANCELLED = warm_start.UNSETTLED_START + ": the port cancelled before the car's messages were complete, and has not given the permission itself since"

  class Port(FakeCarState):
    """A port that keeps its cancels as the real one does: "cancel-held" cancels and holds it, "wait-down" and
    "wait-neutral" hold what a cancel leaves behind, "release" lets go of all three."""
    HOLDS = {"cancel-held": "cancel", "wait-down": "require_down", "wait-neutral": "wait_neutral"}

    def update(self, vdm_adas_status, ret, can_parsers):
      if ret in self.HOLDS:
        setattr(self.grant, self.HOLDS[ret], True)
        if ret == "cancel-held":
          self.grant.granted = False
      elif ret == "release":
        for name in self.HOLDS.values():
          setattr(self.grant, name, False)
      else:
        return super().update(vdm_adas_status, ret, can_parsers)
      return []

  def outcome(self, cycles, same_build, blocked=False):
    self.decisions.clear()
    port = self.port(base=self.Port, same_build=same_build)
    port.grant.blocked = blocked
    return self.run_cycles(port, cycles), self.said("lateral_permission"), self.unsettled()

  def test_a_cancel_from_before_the_first_grant_that_is_still_held(self):
    for same_build in (False, True):
      for held in ("cancel-held", "wait-down", "wait-neutral"):
        for cycles in ([(held, False), ("keep", False), ("keep", True), ("keep", True)],   # on half a bus, kept until it is complete
                       [(held, False), ("keep", True), ("grant", True)],
                       [("keep", False), (held, False), ("keep", True)]):
          with self.subTest(same_build=same_build, held=held, cycles=cycles):
            granted, said, unsettled = self.outcome(cycles, same_build)
            self.assertEqual((said, unsettled), ([(False, self.HOLDS)], [True]))
            # nothing is given; what the port decides by itself later is its own
            self.assertFalse(any(given for given, (concluded, _) in zip(granted, cycles, strict=True) if concluded != "grant"))

  def test_a_cancel_it_let_go_of_before_the_bus_was_complete(self):
    # The port read a request and acted on it. That it let go again before its bus was complete does not show
    # that only the half bus made it cancel: no build is given the permission, the one that made the recording
    # included, and the start is not settled.
    for same_build in (False, True):
      for held in ("cancel-held", "wait-down", "wait-neutral"):
        for cycles in ([(held, False), ("release", False), ("keep", True), ("keep", True)],
                       [("keep", False), (held, False), ("release", False), ("keep", False), ("keep", True)],
                       [(held, False), ("release", False), (held, False), ("release", False), ("keep", True)]):
          with self.subTest(same_build=same_build, held=held, cycles=cycles):
            self.assertEqual(self.outcome(cycles, same_build), ([False] * len(cycles), [(False, self.CANCELLED)], [True]))
        # what stands is the port giving the permission itself afterwards: that is its own, and nothing is given
        for cycles, granted in (([(held, False), ("release", False), ("grant", False), ("keep", True)], [False, False, True, True]),
                                ([(held, False), ("release", False), ("grant", True), ("keep", True)], [False, False, False, False])):
          with self.subTest(same_build=same_build, held=held, by_itself=cycles):
            got, said, unsettled = self.outcome(cycles, same_build)
            if granted[-1]:
              # it had the permission before its bus was complete
              self.assertEqual((got, said, unsettled), (granted, [(False, "the port had the permission by itself")], [False]))
            else:
              # on the complete bus it is decided before the port's step: the port had not given it by then
              self.assertEqual((said, unsettled), ([(False, self.CANCELLED)], [True]))
      # a cancel the port came with and let go of in its very first step: seen before that step, and the same
      for name in ("cancel", "require_down", "wait_neutral"):
        with self.subTest(same_build=same_build, came_with=name):
          self.decisions.clear()
          port = self.port(base=self.Port, same_build=same_build)
          setattr(port.grant, name, True)
          cycles = [("release", False), ("keep", False), ("keep", True), ("keep", True)]
          self.assertEqual((self.run_cycles(port, cycles), self.said("lateral_permission"), self.unsettled()), ([False] * 4, [(False, self.CANCELLED)], [True]))
    # negative controls: the permission lost to messages that were missing is still the half bus's doing for the
    # build that made the recording, and a port that only fills is given it
    lost = [("lost", False), ("keep", False), ("keep", True)]
    self.assertEqual(self.outcome(lost, True), ([False, False, True], [(True, "")], [False]))
    self.assertEqual(self.outcome(lost, False), ([False] * 3, [(False, self.TOOK_BACK)], [True]))
    self.assertEqual(self.outcome([("keep", False), ("keep", True)], True), ([False, True], [(True, "")], [False]))

  def test_a_port_that_was_blocked_before_it_read_anything(self):
    for same_build in (False, True):
      for cycles in ([("keep", True)] * 3, [("keep", False)] * 2 + [("keep", True)] * 2, [("grant", False), ("keep", True)]):
        with self.subTest(same_build=same_build, cycles=cycles):
          granted, said, unsettled = self.outcome(cycles, same_build, blocked=True)
          self.assertEqual((granted, said, unsettled), ([False] * len(cycles), [(False, self.REFUSING)], [True]))

  def test_what_is_given_as_before(self):
    # a port that only fills: given, to any build
    for same_build in (False, True):
      self.assertEqual(self.outcome([("keep", False)] * 2 + [("keep", True)] * 2, same_build), ([False, False, True, True], [(True, "")], [False]))
      self.assertEqual(self.outcome([("keep", True)] * 2, same_build), ([True, True], [(True, "")], [False]))
    # one that loses it and is blocked while filling: to the build that made the recording, and to no other
    lost = [("lost", False), ("keep", False), ("keep", True), ("keep", True)]
    self.assertEqual(self.outcome(lost, True), ([False, False, True, True], [(True, "")], [False]))
    self.assertEqual(self.outcome(lost, False), ([False] * 4, [(False, self.TOOK_BACK)], [True]))
    # and a cancel on the complete bus, after it was given, is the port's own: nothing is put back
    for same_build in (False, True):
      granted, said, unsettled = self.outcome([("keep", True), ("cancel-held", True), ("keep", True)], same_build)
      self.assertEqual((granted, said, unsettled), ([True, False, False], [(True, "")], [False]))


class TestUnseenAccelerationIsHeldToItsPart(unittest.TestCase):
  """Acceleration is compared in two parts, each with its tolerance: a command no step sees is held to the one
  of the part it is in, and to the smaller of the two between them."""
  WHY = "out/wire/accel has 1 commands between two steps of the comparison that no step sees and that lie outside the commands around them"

  def setUp(self):
    self.t, self.arrays = stop()
    self.sc = scenario("red_light", self.t, recorded_commit="a" * 40)
    # judged in every mode as it stands: what a test below finds INVALID is so for what the test changes, and for nothing else
    self.assertEqual(set(in_every_mode(self.sc, self.arrays, self.arrays).values()), {"PASS"})
    scene = metrics.Scene(Signals(self.arrays), self.sc)
    self.assertTrue(100 < scene.eval_end < len(scene.grid) - 100)  # a stop with time before it and time after it
    self.grid, self.end = scene.grid, scene.eval_end
    self.approach, self.departure = 7.0, float(scene.grid[scene.eval_end + 50])

  def pulse(self, at, by):
    """One frame between two steps that no step sees, this far outside the commands around it."""
    out = copy(self.arrays)
    key = "out/wire/accel"
    t = out[f"{key}/t"]
    around = float(out[f"{key}/cmd"][int(np.searchsorted(t, at + 0.001, side="right")) - 1])
    times = np.array([at + 0.002, at + 0.004])
    order = np.argsort(np.concatenate((t, times)), kind="stable")
    for column, extra in (("enable", [1.0, 1.0]), ("cmd", [around + by, around]), ("ok", [1.0, 1.0]), ("msgValid", [1.0, 1.0])):
      out[f"{key}/{column}"] = np.concatenate((out[f"{key}/{column}"], extra))[order]
    out[f"{key}/t"] = np.concatenate((t, times))[order]
    return out

  def hidden(self, arrays, tolerances, sc=None):
    return [w for w in metrics.validity(Signals(arrays), sc or self.sc, tolerances) if "no step sees" in w]

  def test_each_part_has_its_own(self):
    for before, after in ((0.3, 0.3), (0.1, 0.3), (0.3, 0.1), (0.6, 0.3), (0.3, 0.6), (0.6, 0.1), (0.1, 0.6)):
      tolerances = {"angle": 1.5, "torque": 30.0, "accel": before, "accel_departure": after}
      for by in (0.2, 0.5, -0.2, -0.5):
        with self.subTest(before=before, after=after, by=by):
          self.assertEqual(self.hidden(self.pulse(self.approach, by), tolerances), [self.WHY] if abs(by) > before else [])
          self.assertEqual(self.hidden(self.pulse(self.departure, by), tolerances), [self.WHY] if abs(by) > after else [])
    # one that gives no tolerance for the departure is held to the one it gives, throughout
    self.assertEqual(self.hidden(self.pulse(self.departure, 0.2), {"accel": 0.1}), [self.WHY])
    self.assertEqual(self.hidden(self.pulse(self.departure, 0.2), {"accel": 0.3}), [])

  def test_where_one_part_ends_and_the_other_starts(self):
    scene = metrics.Scene(Signals(self.arrays), self.sc)
    last, first = float(self.grid[self.end]), float(self.grid[self.end + 1])
    times = np.array([float(self.grid[self.end - 1]), last, last + 0.002, (last + first) / 2, first - 0.002, first, float(self.grid[self.end + 5])])
    for before, after in ((0.3, 0.1), (0.1, 0.3), (0.2, 0.2)):
      small = min(before, after)
      got = metrics.hidden_tolerance({"accel": before, "accel_departure": after}, "accel", times, scene)
      self.assertEqual(np.asarray(got).tolist(), [before, before, small, small, small, after, after])
    # the other signals have one, whatever the scenario
    self.assertEqual(metrics.hidden_tolerance({"angle": 1.5, "accel": 0.3, "accel_departure": 0.1}, "angle", times, scene), 1.5)
    # a driver's takeover ends the approach as the rest does
    t, arrays = stop(driver=True)
    taken = metrics.Scene(Signals(arrays), scenario("red_light", t, takeover_t=8.0))
    self.assertAlmostEqual(float(taken.grid[taken.eval_end]), 8.0, places=6)
    at = np.array([7.5, float(taken.grid[taken.eval_end]), float(taken.grid[taken.eval_end]) + 0.005, float(taken.grid[taken.eval_end + 1]), 9.0])
    self.assertEqual(np.asarray(metrics.hidden_tolerance({"accel": 0.3, "accel_departure": 0.1}, "accel", at, taken)).tolist(), [0.3, 0.3, 0.1, 0.1, 0.1])
    # and a window with no stop in it has no second part
    t, arrays = drive()
    whole = metrics.Scene(Signals(arrays), scenario("lane_keep", t))
    self.assertEqual(metrics.hidden_tolerance({"accel": 0.3, "accel_departure": 0.1}, "accel", np.array([1.0, 19.0]), whole), 0.3)

  def test_what_follows_the_last_step_when_the_approach_ends_on_it(self):
    # the window ends 6 ms after its last step, and the recorded rest is on that step
    last = float(self.grid[self.end])
    sc = {**self.sc, "window": [0.0, round(last + 0.006, 6)]}
    scene = metrics.Scene(Signals(self.arrays), sc)
    self.assertEqual((len(scene.grid) - 1, scene.eval_end, scene.rest), (self.end, self.end, self.end))
    times = np.array([last - 0.01, last, last + 0.002, last + 0.006])
    for before, after in ((0.3, 0.1), (0.1, 0.3), (0.3, 0.3), (0.075, 0.025)):
      got = metrics.hidden_tolerance({"accel": before, "accel_departure": after}, "accel", times, scene)
      self.assertEqual(np.asarray(got).tolist(), [before, before, min(before, after), min(before, after)])
    cases = (({"accel": 0.3, "accel_departure": 0.1}, 0.2, True), ({"accel": 0.3, "accel_departure": 0.1}, 0.05, False),
             ({"accel": 0.1, "accel_departure": 0.3}, 0.2, True), ({"accel": 0.3, "accel_departure": 0.3}, 0.2, False),
             ({"accel": 0.3, "accel_departure": 0.3}, 0.4, True), ({"accel": 0.3}, 0.2, False))
    for tolerances, by, found in cases:
      for sign in (1.0, -1.0):
        with self.subTest(tolerances=tolerances, by=sign * by):
          self.assertEqual(self.hidden(self.pulse(last, sign * by), tolerances, sc), [self.WHY] if found else [])
    # through the comparison, with the scenario's own tolerances, and a quarter of them in a control
    why = "candidate: " + self.WHY
    tight = {"wire_accel_departure_diff_p95abs": 0.1}
    self.assertIn(why, evaluate({**sc, "tolerances": tight}, self.arrays, self.pulse(last, 0.2))["invalid"])
    self.assertIn(why, evaluate(sc, self.arrays, self.pulse(last, 0.2), manifest_extra={"tolerances": tight})["invalid"])
    self.assertNotIn(why, evaluate(sc, self.arrays, self.pulse(last, 0.2))["invalid"])
    self.assertEqual(set(in_every_mode({**sc, "tolerances": tight}, self.arrays, self.pulse(last, 0.2)).values()), {"INVALID"})
    control = {**sc, "kind": "control"}
    self.assertIn(why, evaluate(control, self.arrays, self.pulse(last, 0.1))["invalid"])                       # past a quarter of 0.3
    self.assertNotIn(why, evaluate(control, self.arrays, self.pulse(last, 0.05))["invalid"])
    self.assertIn(why, evaluate({**control, "tolerances": tight}, self.arrays, self.pulse(last, 0.05))["invalid"])  # past a quarter of 0.1
    self.assertNotIn(why, evaluate({**control, "tolerances": tight}, self.arrays, self.pulse(last, 0.02))["invalid"])
    # a driver's takeover on the last step ends the approach the same way
    t, arrays = stop(driver=True)
    taken = {**scenario("red_light", t, takeover_t=8.0), "window": [0.0, 8.006]}
    scene = metrics.Scene(Signals(arrays), taken)
    self.assertEqual((scene.eval_end, scene.takeover), (len(scene.grid) - 1, len(scene.grid) - 1))
    got = metrics.hidden_tolerance({"accel": 0.3, "accel_departure": 0.1}, "accel", np.array([8.0, 8.002]), scene)
    self.assertEqual(np.asarray(got).tolist(), [0.3, 0.1])
    # and a window with no rest and no takeover is approach to its end, the part of a step after its last one included
    t, arrays = drive()
    whole = metrics.Scene(Signals(arrays), {**scenario("lane_keep", t), "window": [0.0, 10.006]})
    self.assertEqual(metrics.hidden_tolerance({"accel": 0.3, "accel_departure": 0.1}, "accel", np.array([10.0, 10.002]), whole), 0.3)

  def test_the_tolerances_of_the_scenario_are_what_each_part_is_held_to(self):
    before, after = "wire_accel_diff_p95abs", "wire_accel_departure_diff_p95abs"
    why = "candidate: " + self.WHY
    cases = (({}, 0.2, False, False), ({}, 0.4, True, True),
             ({after: 0.1}, 0.2, False, True), ({before: 0.1}, 0.2, True, False),      # one tighter: the other is not held to it
             ({after: 0.6}, 0.5, True, False), ({before: 0.6}, 0.5, False, True),      # one looser: the other is not let off by it
             ({before: 0.1, after: 0.6}, 0.2, True, False), ({before: 0.6, after: 0.1}, 0.2, False, True))
    for tolerances, by, in_approach, in_departure in cases:
      for where, expected in ((self.approach, in_approach), (self.departure, in_departure)):
        with self.subTest(tolerances=tolerances, by=by, where=where):
          cand = self.pulse(where, by)
          for sc, more in ((self.sc, {"manifest_extra": {"tolerances": tolerances}}), ({**self.sc, "tolerances": tolerances}, {})):
            self.assertEqual(why in evaluate(sc, self.arrays, cand, **more)["invalid"], expected)
            if expected:
              self.assertEqual(set(in_every_mode(sc, self.arrays, cand, **more).values()), {"INVALID"})
    # in a control scenario both are a quarter, of the built-in ones and of what replaces them
    quarter = compare.hidden_tolerances(compare.effective_tolerances({}, {"kind": "control"}))
    self.assertEqual((quarter["accel"], quarter["accel_departure"]), (0.075, 0.075))
    replaced = compare.hidden_tolerances(compare.effective_tolerances({"tolerances": {after: 0.8}}, {"kind": "control", "tolerances": {before: 0.4}}))
    self.assertEqual((replaced["accel"], replaced["accel_departure"]), (0.1, 0.2))
    for tolerances, by, in_approach, in_departure in ((quarter, 0.05, False, False), (quarter, 0.1, True, True), (replaced, 0.15, True, False)):
      self.assertEqual(bool(self.hidden(self.pulse(self.approach, by), tolerances)), in_approach)
      self.assertEqual(bool(self.hidden(self.pulse(self.departure, by), tolerances)), in_departure)



class TestBrakingAfterTheStopWhereNothingIsToBrakeFor(unittest.TestCase):
  """A limit on braking that holds for the whole window is held after the recorded rest or takeover too, at
  every step that has a request in force: a short hard request there is in no p95."""
  LIMITS = ("accel_request_departure_min", "wire_accel_departure_min")

  def setUp(self):
    """A gentle stop at a light, two seconds standing, and twelve seconds of moving off."""
    t, arrays = drive(seconds=26.0, speed=8.0)
    v = np.where(t < 2.0, 8.0, np.where(t < 12.0, np.clip(8.0 - 0.8 * (t - 2.0), 0.0, 8.0), np.clip(t - 14.0, 0.0, 10.0)))
    accel = np.where((t >= 2.0) & (t < 12.0), -0.8, np.where((t >= 14.0) & (t < 24.0), 1.0, 0.0))
    arrays["log/carState/vEgo"], arrays["log/carState/aEgo"] = v, accel
    for prefix in ("log", "out"):
      request(arrays, accel, prefix)
    self.t, self.arrays = t, arrays
    self.sc = scenario("green_light", t, recorded_commit="a" * 40)
    scene = metrics.Scene(Signals(arrays), self.sc)
    self.assertTrue(11.0 < float(scene.grid[scene.eval_end]) <= 12.0)  # the recorded rest: ten seconds of the window come after it

  def pulse(self, at, value, seconds=0.3, controller=True, wire=True, active=True):
    cand = copy(self.arrays)
    span = (self.t >= at) & (self.t < at + seconds - 1e-9)
    if controller:
      cand["out/carControl/accel"][span] = value
      cand["out/carControl/longActive"][span] = float(active)
    if wire:
      cand["out/wire/accel/cmd"][span] = value
      cand["out/wire/accel/enable"][span] = float(active)
    return cand

  def test_the_contract_is_the_whole_window(self):
    self.assertEqual(compare.BOUNDS["green_light"], {
      "accel_request_min": {"min": -1.0}, "wire_accel_min": {"min": -1.0},
      "accel_request_departure_min": {"min": -1.0, "optional": True}, "wire_accel_departure_min": {"min": -1.0, "optional": True}})
    self.assertTrue(set(self.LIMITS) <= compare.KNOWN_METRICS and set(self.LIMITS) <= compare.BUILD_METRICS)
    self.assertFalse(set(self.LIMITS) & set(compare.TOLERANCES))  # limits, not differences: what differs after the stop is compared as before
    self.assertEqual(set(in_every_mode(self.sc, self.arrays, self.arrays).values()), {"PASS"})
    result = evaluate(self.sc, self.arrays, self.arrays)
    # (the last of the stop is after the recorded rest)
    self.assertEqual([(check(result, name)["candidate"], check(result, name)["status"]) for name in self.LIMITS], [(-0.8, "pass"), (-0.8, "pass")])

  def test_a_short_hard_request_after_the_stop(self):
    for what, parts in (("asked for and sent", {}), ("the controller alone", {"wire": False}), ("the wire alone", {"controller": False})):
      for at in (12.5, 18.0, 25.0):  # standing, moving off, and the last steps of the window
        with self.subTest(what=what, at=at):
          cand = self.pulse(at, -2.5, **parts)
          result = evaluate(self.sc, self.arrays, cand)
          failed = [name for name in self.LIMITS if check(result, name)["status"] == "fail"]
          self.assertEqual(failed, [name for name, part in zip(self.LIMITS, ("controller", "wire"), strict=True) if parts.get(part, True)])
          for name in failed:
            self.assertEqual((check(result, name)["candidate"], check(result, name)["baseline_status"]), (-2.5, "pass"))
          # 300 ms of ten seconds is in no p95, and the limits up to the stop see nothing of it
          self.assertEqual([check(result, name)["status"] for name in ("accel_request_min", "wire_accel_min")], ["pass", "pass"])
          for name in ("accel_request_departure_diff_p95abs", "wire_accel_departure_diff_p95abs"):
            self.assertNotEqual(metric(result, name)["status"], "moved")
          self.assertEqual(set(in_every_mode(self.sc, self.arrays, cand).values()), {"FAIL"})
    # one step of it is enough
    self.assertEqual(set(in_every_mode(self.sc, self.arrays, self.pulse(18.0, -2.5, seconds=0.01)).values()), {"FAIL"})

  def between(self, at, controller=None, wire=None, in_force=1.0):
    """One sample more of what the build asks for, between two steps: the controller's, the frame's, or both."""
    cand = copy(self.arrays)
    for name, column, flag, value in (("carControl", "accel", "longActive", controller), ("wire/accel", "cmd", "enable", wire)):
      if value is None:
        continue
      i = int(np.searchsorted(cand[f"out/{name}/t"], at))
      for key in [k for k in cand if k.startswith(f"out/{name}/")]:
        new = {"t": at, column: value, flag: in_force}.get(key.rsplit("/", 1)[1], cand[key][i - 1])
        cand[key] = np.insert(cand[key], i, new)
    return cand

  def test_a_request_between_two_steps_is_held_to_the_limits(self):
    """A limit on braking holds every request in force, also one no step of the comparison holds: before the
    recorded rest, after it, and after the window's last step."""
    last = float(self.t[-1])
    tail = {**self.sc, "window": [0.0, round(last + 0.006, 6)]}
    before, after = ("accel_request_min", "wire_accel_min"), self.LIMITS
    unseen = "has 1 commands between two steps of the comparison that no step sees"
    places = (("before the stop", 7.001, self.sc, before), ("after it", 11.801, self.sc, after), ("after the last step", last + 0.004, tail, after))
    for where, at, sc, names in places:
      scene = metrics.Scene(Signals(self.arrays), sc)
      self.assertEqual(at > float(scene.grid[scene.eval_end]), names is after)
      self.assertEqual(set(in_every_mode(sc, self.arrays, self.arrays).values()), {"PASS"})
      for what, sample, failed in (("the controller", {"controller": -2.5}, names[:1]), ("the wire", {"wire": -1.05}, names[1:]),
                                   ("both", {"controller": -2.5, "wire": -1.05}, names)):
        with self.subTest(where=where, what=what):
          cand = self.between(at, **sample)
          # no step holds it: the request and the frame at the steps around it are what they were
          grid = scene.grid
          for series_name, column in (("carControl", "accel"), ("wire/accel", "cmd")):
            held = [Signals(arrays).on(grid, "out", series_name, column).tolist() for arrays in (cand, self.arrays)]
            self.assertEqual(held[0], held[1])
          result = evaluate(sc, self.arrays, cand)
          self.assertEqual([name for name in (*before, *after) if check(result, name)["status"] == "fail"], list(failed))
          for name in failed:
            asked = sample["controller" if "request" in name else "wire"]
            self.assertEqual((check(result, name)["candidate"], check(result, name)["baseline_status"]), (asked, "pass"))
          if where != "after the last step":
            # 0.25 off its neighbours at -0.8: inside the 0.3 a command no step sees may differ by, so nothing else finds it
            self.assertFalse([w for w in result["invalid"] if unseen in w])
            self.assertEqual(set(in_every_mode(sc, self.arrays, cand).values()), {"FAIL"})
          else:
            self.assertNotIn("PASS", set(in_every_mode(sc, self.arrays, cand).values()))
      # inside the limit, and a value in a request that is not in force: neither is held against it
      for sample in ({"controller": -0.95, "wire": -0.95}, {"controller": -2.5, "wire": -2.5, "in_force": 0.0}):
        with self.subTest(where=where, control=sample):
          result = evaluate(sc, self.arrays, self.between(at, **sample))
          self.assertEqual([check(result, name)["status"] for name in (*before, *after)], ["pass"] * 4)

  def test_what_the_limit_does_not_hold(self):
    # braking inside the limit
    inside = self.pulse(18.0, -0.9)
    result = evaluate(self.sc, self.arrays, inside)
    self.assertEqual([(check(result, name)["candidate"], check(result, name)["status"]) for name in self.LIMITS], [(-0.9, "pass"), (-0.9, "pass")])
    # a value in a request that is not in force is no request: it is not held to the limit (and is compared as a channel that differs)
    off = evaluate(self.sc, self.arrays, self.pulse(18.0, -2.5, active=False))
    self.assertEqual([check(off, name)["status"] for name in self.LIMITS], ["pass", "pass"])
    # a window that ends at the stop has nothing after it: not applicable, and the scenario is judged
    until = {**self.sc, "window": [0.0, 11.0]}
    short = evaluate(until, self.arrays, self.arrays)
    self.assertEqual([check(short, name)["status"] for name in self.LIMITS], ["not applicable", "not applicable"])
    self.assertEqual(short["verdict"], "PASS")
    # the same request before the stop is held by the limits there, as it always was
    early = evaluate(self.sc, self.arrays, self.pulse(6.0, -2.5))
    self.assertEqual([check(early, name)["status"] for name in ("accel_request_min", "wire_accel_min", *self.LIMITS)], ["fail", "fail", "pass", "pass"])
    # and other kinds have no such limit: what a build does after a stop it was to make is compared, not bounded
    for kind in ("red_light", "stop_sign", "stopped_lead", "lane_keep", "control"):
      self.assertFalse(set(self.LIMITS) & set(compare.BOUNDS[kind]))
    # a manifest can tighten it or take it up for another kind, as any limit
    tight = evaluate(self.sc, self.arrays, inside, manifest_extra={"bounds": {"green_light": {"wire_accel_departure_min": {"min": -0.5}}}})
    self.assertEqual([check(tight, name)["status"] for name in self.LIMITS], ["pass", "fail"])


class TestWhatTheStepsDoNotShow(unittest.TestCase):
  """Three things a step of the comparison does not show by itself: a vehicle the radar loses at the step the
  truck comes to rest, a request at the window's very first and last moments, and a request switched off and
  on again between two steps."""
  LOST = ("the recording's radar shows no vehicle ahead at the step the truck came to rest and one within 1 s of it: "
          + "the gap it stopped at is not known (stop_gap_m names it)")

  def stopped(self, gap, lost=None, column="lead0.status", value=0.0):
    """A stop behind a standing vehicle, with a tap on the brake the system resumed after; the radar without
    the vehicle from lost[0] to lost[1]."""
    t, arrays = lead_stop(decel=1.8, speed=15.0, gap=gap)
    press = (t >= 6.0) & (t < 6.3 - 1e-9)
    arrays["log/carState/brakePressed"] = press.astype(float)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/carControl/longActive"] = (~press).astype(float)
      arrays[f"{prefix}/wire/accel/enable"] = (~press).astype(float)
      if lost is not None:
        arrays[f"{prefix}/radarState/{column}"] = np.where((t >= lost[0] - 1e-9) & (t <= lost[1] + 1e-9), value, arrays[f"{prefix}/radarState/{column}"])
    return t, arrays

  @staticmethod
  def releasing(arrays):
    cand = copy(arrays)
    t = cand["out/carControl/t"]
    request(cand, np.where((t >= 12.7 - 1e-9) & (t <= 13.0 + 1e-9), 0.0, cand["out/carControl/accel"]))
    return cand

  def test_a_vehicle_the_radar_loses_at_rest_is_not_open_road(self):
    for kind in ("red_light", "stopped_lead"):
      t, whole = self.stopped(1.2)
      sc = scenario(kind, t, recorded_commit="a" * 40)
      rest = float(metrics.Scene(Signals(whole), sc).grid[metrics.Scene(Signals(whole), sc).rest])
      self.assertTrue(13.10 < rest < 13.25)
      # with the radar holding the vehicle, a build that lets go of the brake before the stop is found by the gap
      found = evaluate(sc, whole, self.releasing(whole))
      self.assertEqual(round(float(metrics.Scene(Signals(whole), sc).gap or 0.0), 1), 1.2)  # (the last of its speed is still to go)
      self.assertLess(metric(found, "lead_gap_min_m")["candidate"], metric(found, "lead_gap_min_m")["baseline"])
      self.assertIn("lead_contact", found["out_of_bounds"])
      # the radar without it for 150 ms around the rest: the same truck, the same vehicle, the same build
      _, lost = self.stopped(1.2, lost=(13.10, 13.25))
      scene = metrics.Scene(Signals(lost), sc)
      self.assertEqual((scene.problems, scene.gap), ([self.LOST], None))  # (and no gap is made up for it)
      for base, cand in ((lost, self.releasing(lost)), (lost, lost)):
        result = evaluate(sc, base, cand)
        self.assertIn("baseline: " + self.LOST, result["invalid"])
        self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"INVALID"})
    # a passing stop is one in every mode, and is not judged once the radar loses the vehicle at rest
    t, roomy = self.stopped(6.0)
    sc = scenario("red_light", t, recorded_commit="a" * 40)
    self.assertEqual(set(in_every_mode(sc, roomy, roomy).values()), {"PASS"})
    rest = float(metrics.Scene(Signals(roomy), sc).grid[metrics.Scene(Signals(roomy), sc).rest])
    end = float(t[-1])
    cases = {
      "lost for 150 ms around the rest": ((13.10, 13.25), "lead0.status", 0.0, True),
      "a distance that is no number at rest": ((13.10, 13.25), "lead0.dRel", float("nan"), True),
      "lost at the very step": ((rest, rest), "lead0.status", 0.0, True),
      "seen last one second before": ((round(rest - 0.99, 2), end), "lead0.status", 0.0, True),
      "seen first one second after": ((0.0, round(rest + 0.99, 2)), "lead0.status", 0.0, True),
      # no vehicle anywhere near the stop: nothing says one was there, and none is made up
      "seen last more than a second before": ((round(rest - 1.0, 2), end), "lead0.status", 0.0, False),
      "never seen": ((0.0, end), "lead0.status", 0.0, False),
      # lost before and after, and held at rest: the gap is the radar's
      "lost a step later": ((round(rest + 0.01, 2), round(rest + 0.3, 2)), "lead0.status", 0.0, None),
      "lost until a step before": ((round(rest - 0.3, 2), round(rest - 0.01, 2)), "lead0.status", 0.0, None),
    }
    for name, (lost_from_to, column, value, uncertain) in cases.items():
      with self.subTest(case=name):
        _, arrays = self.stopped(6.0, lost=lost_from_to, column=column, value=value)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual(scene.problems, [self.LOST] if uncertain else [])
        self.assertEqual(None if scene.gap is None else round(scene.gap, 1), 6.0 if uncertain is None else None)
        self.assertEqual("INVALID" in set(in_every_mode(sc, arrays, arrays).values()), bool(uncertain))
    # the manifest naming the gap settles it: nothing is read from the radar at rest
    _, lost = self.stopped(6.0, lost=(13.10, 13.25))
    named = metrics.Scene(Signals(lost), {**sc, "stop_gap_m": 6.0})
    self.assertEqual((named.problems, named.gap), ([], 6.0))

  def window(self, w1, cmd=-0.9):
    t, arrays = drive(seconds=10.02)
    for prefix in ("log", "out"):
      request(arrays, np.full(len(t), cmd), prefix)
    return arrays, {**scenario("green_light", t, recorded_commit="a" * 40), "window": [0.0, w1]}

  def sample(self, arrays, at, value, in_force=1.0, after=True):
    """One sample more of what the build asks for, from the controller and on the wire; with the time of a
    sample there is, before or after it."""
    cand = copy(arrays)
    for name, column, flag in (("carControl", "accel", "longActive"), ("wire/accel", "cmd", "enable")):
      i = int(np.searchsorted(cand[f"out/{name}/t"], at, side="right" if after else "left"))
      for key in [k for k in cand if k.startswith(f"out/{name}/")]:
        cand[key] = np.insert(cand[key], i, {"t": at, column: value, flag: in_force}.get(key.rsplit("/", 1)[1], cand[key][max(i - 1, 0)]))
    return cand

  def test_a_window_without_a_stop_is_approach_from_its_first_moment_to_its_last(self):
    names, later = ("accel_request_min", "wire_accel_min"), ("accel_request_departure_min", "wire_accel_departure_min")
    arrays, sc = self.window(10.006)
    scene = metrics.Scene(Signals(arrays), sc)
    self.assertEqual((scene.rest, scene.takeover, round(float(scene.grid[-1]), 3)), (None, None, 10.0))
    self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
    lowest = lambda cand, which=names: [metrics.build_metrics(Signals(cand), sc, {})[name] for name in which]  # noqa: E731
    self.assertEqual(lowest(arrays), [-0.9, -0.9])
    table = {
      "after the last step, before the window's end": (10.004, True, -0.95),
      "at the window's end": (10.006, True, -0.95),
      "after the window's end": (10.008, True, -0.9),
      "between two steps": (5.004, True, -0.95),
      "at the first moment, after the sample there": (0.0, True, -0.95),
      "at the first moment, before the sample there": (0.0, False, -0.95),   # a second sample of one time: no step holds it
      "before the first moment": (-0.004, True, -0.9),
    }
    for name, (at, after, expected) in table.items():
      with self.subTest(case=name):
        cand = self.sample(arrays, at, -0.95, after=after)
        self.assertEqual(lowest(cand), [expected, expected])
        # with no rest and no takeover nothing is after the approach
        self.assertTrue(all(math.isnan(x) for x in lowest(cand, later)))
        self.assertEqual(lowest(self.sample(arrays, at, -0.95, in_force=0.0, after=after)), [-0.9, -0.9])  # not in force: no request
    # the duplicate at the first moment is held by no step
    cand = self.sample(arrays, 0.0, -0.95, after=False)
    self.assertEqual(float(Signals(cand).on(scene.grid, "out", "carControl", "accel")[0]), -0.9)
    # where the truck did come to rest, what follows the last step of the approach is after it, as before
    t, stopped = stop(decel=2.0, speed=20.0)
    with_rest = scenario("red_light", t, recorded_commit="a" * 40)
    rest = metrics.Scene(Signals(stopped), with_rest)
    self.assertIsNotNone(rest.rest)
    cand = copy(stopped)
    at = float(rest.grid[rest.eval_end]) + 0.004
    for name, column in (("carControl", "accel"), ("wire/accel", "cmd")):
      i = int(np.searchsorted(cand[f"out/{name}/t"], at))
      for key in [k for k in cand if k.startswith(f"out/{name}/")]:
        cand[key] = np.insert(cand[key], i, {"t": at, column: -3.5}.get(key.rsplit("/", 1)[1], cand[key][i - 1]))
    got = metrics.build_metrics(Signals(cand), with_rest, {})
    self.assertEqual([got[name] for name in (*names, *later)], [-2.0, -2.0, -3.5, -3.5])

  def restart(self, off_at, on_at=5.0, early=0.0, **off):
    """(recording, a build that goes on steering, one that is switched off in one frame more at off_at and
    asks for 10 degrees off the wheel from on_at on). Frames are sent `early` before the steps."""
    t, arrays = drive()
    maker = TestAStintThatStartsOnTheFirstStep()
    maker.t, maker.arrays = t, arrays
    recorded = maker.build(0.0, step=0.0, prefix="log")
    going, cand = maker.build(0.0, step=0.0, base=recorded), maker.build(0.0, step=0.0, base=recorded)
    key = "out/wire/angle"
    cand[f"{key}/t"] = cand[f"{key}/t"] - early
    cand[f"{key}/cmd"] = np.where(cand[f"{key}/t"] >= on_at - early - 1e-9, cand[f"{key}/cmd"] + 10.0, cand[f"{key}/cmd"])
    if off_at is not None:
      i = int(np.searchsorted(cand[f"{key}/t"], off_at))
      for column in ("t", "enable", "cmd", "ok", "msgValid"):
        new = {"t": off_at, "enable": 0.0, **off}.get(column, cand[f"{key}/{column}"][i - 1])
        cand[f"{key}/{column}"] = np.insert(cand[f"{key}/{column}"], i, new)
    return maker, going, cand

  def test_a_request_switched_off_and_on_again_between_two_steps_starts_again(self):
    """On at 4.98 s, off in a frame at 4.9901 s, on again at 5.000 s and 10 degrees off the wheel: the steps
    at 4.99 s and 5.00 s both show the request in force. The frame before the one that starts it says so."""
    switched = "is switched 1 times between two steps of the comparison, where no step sees it"
    # (when the frame that switches it off is sent, how early frames are sent, where the window starts)
    table = [(off_at, early, w0) for off_at, early in ((4.9901, 0.0), (4.995, 0.0), (4.9999, 0.0), (4.9921, 0.002), (4.9979, 0.002))
             for w0 in (5.0, 4.99, 4.5)]
    for off_at, early, w0 in table:
      with self.subTest(off_at=off_at, early=early, w0=w0):
        maker, going, cand = self.restart(off_at, early=early)
        sc = maker.scenario(w0, recorded_commit="a" * 40)
        grid = metrics.make_grid(w0, 15.0)
        self.assertEqual(set(in_every_mode(sc, going, going).values()), {"PASS"})
        # the steps around it show the request in force all along
        self.assertTrue(metrics.wire_on(Signals(cand), grid, "out", "angle").all())
        starts, unknown = metrics.angle_starts(Signals(cand), grid, "out")
        self.assertEqual((np.round(grid[starts], 2).tolist(), len(unknown)), ([5.0], 0))
        sent, commands = metrics.start_frames(Signals(cand), grid, "out", starts)
        self.assertEqual((np.round(sent, 3).tolist(), commands.tolist()), ([round(5.0 - early, 3)], [10.0]))
        self.assertEqual(maker.start_step(cand, w0), 10.0)
        hidden = [w for w in evaluate(sc, going, cand)["invalid"] if switched in w]
        if off_at >= w0:
          self.assertTrue(hidden)  # inside the window the switch itself is one no step sees: not judged
          self.assertEqual(set(in_every_mode(sc, going, cand).values()), {"INVALID"})
        else:
          # At the window's edge nothing else finds it: the frame is before the first step. It is a start,
          # and it is held against the wheel.
          self.assertEqual((hidden, maker.known(cand, w0)), ([], w0 == 5.0))
          result = evaluate(sc, going, cand, commits={"baseline": "a" * 40, "candidate": "b" * 40})
          self.assertEqual((metric(result, "angle_start_step_max")["candidate"], metric(result, "angle_start_step_max")["status"]), (10.0, "moved"))
          self.assertEqual(set(in_every_mode(sc, going, cand).values()), {"FAIL", "PASS"})
    # what the frame before the start has to be, at the edge and inside
    for w0 in (5.0, 4.5):
      first = w0 == 5.0
      why = (TestAStintThatStartsOnTheFirstStep.WHY.format("out") if first else TestAStintThatStartsOnTheFirstStep.INSIDE.format("out", 1))
      for name, off in (("not sound", {"ok": 0.0}), ("in a message not valid", {"msgValid": 0.0}), ("an enable value that is not defined", {"enable": -1.0})):
        with self.subTest(w0=w0, frame=name):
          maker, going, cand = self.restart(4.9901, **off)
          sc = maker.scenario(w0, recorded_commit="a" * 40)
          starts, unknown = metrics.angle_starts(Signals(cand), metrics.make_grid(w0, 15.0), "out")
          self.assertEqual((len(starts), np.round(metrics.make_grid(w0, 15.0)[unknown], 2).tolist()), (0, [5.0]))
          self.assertTrue(math.isnan(maker.start_step(cand, w0)))
          self.assertIn("candidate: " + why, evaluate(sc, going, cand)["invalid"])
          self.assertEqual(set(in_every_mode(sc, going, cand).values()), {"INVALID"})
      with self.subTest(w0=w0, control="no frame switches it off"):
        maker, going, cand = self.restart(None)
        starts, unknown = metrics.angle_starts(Signals(cand), metrics.make_grid(w0, 15.0), "out")
        self.assertEqual((len(starts), len(unknown), maker.start_step(cand, w0)), (0, 0, 0.0))
      with self.subTest(w0=w0, control="a frame more with the request in force"):
        maker, going, cand = self.restart(4.9901, enable=1.0)
        starts, unknown = metrics.angle_starts(Signals(cand), metrics.make_grid(w0, 15.0), "out")
        self.assertEqual((len(starts), len(unknown), maker.start_step(cand, w0)), (0, 0, 0.0))
      with self.subTest(w0=w0, control="switched off at the step before, as a step shows it"):
        maker, going, cand = self.restart(None)
        maker.at(cand, 4.99, enable=0.0)
        self.assertEqual(maker.start_step(cand, w0) if w0 != 4.5 else 10.0, 10.0)
        self.assertEqual(np.round(metrics.make_grid(w0, 15.0)[metrics.angle_starts(Signals(cand), metrics.make_grid(w0, 15.0), "out")[0]], 2).tolist(), [5.0])


class TestTheJobFile(unittest.TestCase):
  def test_the_job_is_written_as_a_new_file_only_its_owner_reads(self):
    """The job holds the device's params. Whatever has its name already is not written to: a file would keep
    the mode it has, and a link would send the params to where it points."""
    with tempfile.TemporaryDirectory() as d:
      job, elsewhere = Path(d) / "job.json", Path(d) / "elsewhere"
      mode = lambda path: stat.S_IMODE(os.lstat(path).st_mode)  # noqa: E731
      run.private_file(job, "first")
      self.assertEqual((job.read_text(), mode(job)), ("first", 0o600))
      job.chmod(0o644)  # a file left there that anyone reads
      run.private_file(job, "second")
      self.assertEqual((job.read_text(), mode(job)), ("second", 0o600))
      job.unlink()
      for target in (elsewhere, Path(d) / "nowhere"):  # a link to a file there is, and one to a file there is not
        elsewhere.write_text("not the job")
        elsewhere.chmod(0o644)
        job.symlink_to(target)
        run.private_file(job, "third")
        self.assertFalse(job.is_symlink())
        self.assertEqual((job.read_text(), mode(job), elsewhere.read_text(), (Path(d) / "nowhere").exists()), ("third", 0o600, "not the job", False))
        job.unlink()
      # a directory of that name is not replaced: the job is not written, and the worker is not started
      job.mkdir()
      with self.assertRaises(OSError):
        run.private_file(job, "fourth")


class TestMomentsAndEdges(unittest.TestCase):
  """A moment the manifest names, the driver's last press, a vehicle ahead the replay sees elsewhere, and a
  sample exactly on an edge: each is what the recording says it is."""
  maker = TestWhatTheStepsDoNotShow()

  def test_a_rest_named_later_in_the_stop_is_that_stop(self):
    """The truck stands from 13.17 s on. rest_t names 15 s, when it still stands and the radar has long lost
    the vehicle ahead: the stop is the one that began at 13.17 s, and the gap is asked for there."""
    for kind in ("red_light", "stopped_lead"):
      t, lost = self.maker.stopped(1.2, lost=(13.10, 16.33))
      found = scenario(kind, t, recorded_commit="a" * 40)
      named = {**found, "rest_t": 15.0}
      onset = metrics.Scene(Signals(lost), found).rest
      scene = metrics.Scene(Signals(lost), named)
      self.assertEqual((scene.rest, scene.problems, scene.gap), (onset, [self.maker.LOST], None))
      self.assertLess(float(scene.grid[scene.rest]), 13.25)
      for base, cand in ((lost, self.maker.releasing(lost)), (lost, lost)):
        self.assertIn("baseline: " + self.maker.LOST, evaluate(named, base, cand)["invalid"])
        self.assertEqual(set(in_every_mode(named, base, cand).values()), {"INVALID"})
      # the gap given by the manifest settles it, and the build that lets go of the brake is found by it
      given = {**named, "stop_gap_m": 1.2}
      scene = metrics.Scene(Signals(lost), given)
      self.assertEqual((scene.rest, scene.problems, scene.gap), (onset, [], 1.2))
      result = evaluate(given, lost, self.maker.releasing(lost))
      self.assertIn("lead_contact", result["out_of_bounds"])
      self.assertNotIn("PASS", set(in_every_mode(given, lost, self.maker.releasing(lost)).values()))
      # with the radar holding the vehicle the named moment reads the gap of the stop's first step, as without the name
      _, whole = self.maker.stopped(1.2)
      self.assertEqual(metrics.Scene(Signals(whole), named).gap, metrics.Scene(Signals(whole), found).gap)
      self.assertIn("lead_contact", evaluate(named, whole, self.maker.releasing(whole))["out_of_bounds"])
    # a stop with room, named anywhere in it or not at all, with the gap given or read: judged, and it passes in every mode
    t, roomy = self.maker.stopped(6.0)
    for extra in ({}, {"rest_t": 15.0}, {"rest_t": 13.5}, {"rest_t": 15.0, "stop_gap_m": 6.0}, {"stop_gap_m": 6.0}):
      with self.subTest(extra=extra):
        sc = scenario("red_light", t, recorded_commit="a" * 40, **extra)
        self.assertEqual(metrics.Scene(Signals(roomy), sc).problems, [])
        self.assertEqual(set(in_every_mode(sc, roomy, roomy).values()), {"PASS"})
    # moments that are not of a stop are still refused
    moving = metrics.Scene(Signals(roomy), scenario("red_light", t, rest_t=10.0))
    self.assertEqual(len(moving.problems), 1)
    self.assertIn("rest_t names a moment at which the recorded truck is not at rest", moving.problems[0])

  def pressed(self, at, off=True):
    """A stop the system makes down to `at`, where the driver presses the brake and keeps it pressed."""
    t, arrays = stop()
    press = t >= at - 1e-9
    arrays["log/carState/brakePressed"] = press.astype(float)
    if off:
      for prefix in ("log", "out"):
        arrays[f"{prefix}/carControl/longActive"] = (~press).astype(float)
        arrays[f"{prefix}/wire/accel/enable"] = (~press).astype(float)
    return t, arrays

  def test_a_press_in_the_last_metre_is_the_driver_stopping_the_truck(self):
    commits = {"baseline": "a" * 40, "candidate": "a" * 40}
    t, clean = stop()
    sc = scenario("red_light", t, recorded_commit="a" * 40)
    self.assertEqual(set(in_every_mode(sc, clean, clean).values()), {"PASS"})
    self.assertEqual(evaluate(sc, clean, clean, commits=commits, strict=True)["verdict"], "PASS")
    # speed at the press, m/s: 0.4 at 14.8 s, and on down to where the truck is at rest (below 0.3)
    for at, speed, takes_over in ((14.0, 2.0, True), (14.7, 0.6, True), (14.8, 0.4, True), (14.84, 0.32, True), (14.86, 0.28, False), (15.5, 0.0, False)):
      for off in (True, False):
        with self.subTest(at=at, system_off=off):
          t, arrays = self.pressed(at, off)
          scene = metrics.Scene(Signals(arrays), sc)
          self.assertAlmostEqual(float(scene.v[int(round(at * HZ))]), speed, places=6)
          self.assertEqual(scene.takeover, int(round(at * HZ)) if takes_over else None)
          result = evaluate(sc, arrays, arrays, commits=commits, strict=True)
          self.assertEqual(result["recorded"]["driver_braked"], float(takes_over))
          # the build that made the recording is held to what the truck did in it
          self.assertEqual("driver_braked" in [m["metric"] for m in result["recorded_out_of_bounds"]], takes_over)
          self.assertEqual(result["verdict"] == "PASS", not takes_over)
          for release in (False, True):
            self.assertEqual(evaluate(sc, arrays, arrays, commits=commits, strict=True, release=release)["verdict"] == "PASS", not takes_over)

  def test_a_vehicle_ahead_the_replay_sees_elsewhere_is_not_the_recordings(self):
    """Both replays see the vehicle ahead 20 m further than the recording has it. The two agree with each
    other, and neither stands for the recording."""
    t, arrays = lead_stop(decel=2.0, speed=15.0, gap=6.0)
    sc = scenario("stopped_lead", t, recorded_commit="a" * 40)

    def further(by, prefixes=("out",)):
      out = copy(arrays)
      for prefix in prefixes:
        out[f"{prefix}/radarState/lead0.dRel"] = out[f"{prefix}/radarState/lead0.dRel"] + by
      return out
    self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
    control = evaluate(sc, arrays, arrays, commits={"baseline": "a" * 40, "candidate": "b" * 40})
    self.assertEqual((control["fidelity"]["baseline"]["lead_range_diff_p95abs"]["status"], control["fidelity_established"]), ("ok", True))
    for by, off in ((20.0, True), (-20.0, True), (2.5, True), (1.5, False), (0.0, False)):
      with self.subTest(by=by):
        shifted = further(by)
        self.assertEqual(set(in_every_mode(sc, shifted, shifted).values()), {"INVALID"} if off else {"PASS"})
        result = evaluate(sc, shifted, shifted, commits={"baseline": "a" * 40, "candidate": "b" * 40})
        row = result["fidelity"]["baseline"]["lead_range_diff_p95abs"]
        self.assertEqual((row["status"], round(row["value"], 6)), ("off" if off else "ok", abs(by)))
        self.assertEqual("baseline: the replay does not reproduce the recording this build made: "
                         + f"lead_range_diff_p95abs {abs(by):.3g} (limit 2)" in result["invalid"], off)
        # a replay that was held against its recording and is off it is not one shown to reproduce it
        self.assertEqual(result["fidelity_established"], not off)
        self.assertEqual(result["fidelity_not_established"],
                         "the replay of the build that made the recording (baseline) is not shown to reproduce it" if off else "")
    # the candidate alone 20 m off is a difference between the builds, as before; and with it off, the baseline's replay still stands
    one = evaluate(sc, arrays, further(20.0), commits={"baseline": "a" * 40, "candidate": "b" * 40})
    self.assertEqual((one["verdict"], "lead_range_diff_p95abs" in one["moved"], one["fidelity_established"]), ("FAIL", True, True))
    # where the recording and the replay never have a vehicle ahead together there is no range to compare
    none = copy(arrays)
    none["out/radarState/lead0.status"] = np.zeros(len(t))
    row = evaluate(sc, none, none, commits={"baseline": "a" * 40, "candidate": "b" * 40})["fidelity"]["baseline"]
    self.assertEqual(row["lead_range_diff_p95abs"]["status"], "not applicable (the recording and its replay have a vehicle ahead at no step together)")
    self.assertEqual(row["lead_mismatch_share"]["status"], "off")  # (which is found as what it is)

  def test_a_time_is_its_nanoseconds(self):
    """10004000000 ns times 1e-9 is not the number 10.004. A sample at the edge of a window is inside it, and
    one a nanosecond after it is not, however the time was written."""
    spelled = 10004000000 * 1e-9
    self.assertNotEqual(spelled, 10.004)
    self.assertEqual((float(metrics.exact(spelled)), 10004000000 / 1e9), (10.004, 10.004))
    self.assertIn("t = m.logMonoTime / 1e9", Path(worker.__file__).read_text())
    arrays, sc = self.maker.window(10.004)
    names = ("accel_request_min", "wire_accel_min")
    lowest = lambda cand, scn=sc: [metrics.build_metrics(Signals(cand), scn, {})[name] for name in names]  # noqa: E731
    self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
    for name, at, inside in (("the edge, as a worker that multiplies writes it", spelled, True), ("the edge", 10.004, True),
                             ("a nanosecond before it", 10003999999 * 1e-9, True), ("a nanosecond after it", 10004000001 * 1e-9, False),
                             ("a nanosecond after it, divided", 10004000001 / 1e9, False)):
      with self.subTest(case=name):
        cand = self.maker.sample(arrays, at, -1.05)
        self.assertEqual(lowest(cand), [-1.05, -1.05] if inside else [-0.9, -0.9])
        result = evaluate(sc, arrays, cand)
        self.assertEqual([check(result, n)["status"] for n in names], ["fail", "fail"] if inside else ["pass", "pass"])
        if inside:
          self.assertNotIn("PASS", set(in_every_mode(sc, arrays, cand).values()))
    # each channel by itself
    for series_name, column, flag, which in (("carControl", "accel", "longActive", 0), ("wire/accel", "cmd", "enable", 1)):
      cand = copy(arrays)
      for key in [k for k in cand if k.startswith(f"out/{series_name}/")]:
        cand[key] = np.append(cand[key], {"t": spelled, column: -1.05, flag: 1.0}.get(key.rsplit("/", 1)[1], cand[key][-1]))
      order = np.argsort(cand[f"out/{series_name}/t"], kind="stable")
      for key in [k for k in cand if k.startswith(f"out/{series_name}/")]:
        cand[key] = cand[key][order]
      got = lowest(cand)
      self.assertEqual((got[which], got[1 - which]), (-1.05, -0.9))
    # the same at the edge between the approach and what follows a stop
    t, stopped = stop(decel=2.0, speed=20.0)
    with_rest = scenario("red_light", t, recorded_commit="a" * 40)
    scene = metrics.Scene(Signals(stopped), with_rest)
    edge = int(round(float(scene.grid[scene.eval_end]) * 1e9))
    for ns, part in ((edge, "accel_request_min"), (edge + 1, "accel_request_departure_min"), (edge - 1, "accel_request_min")):
      cand = copy(stopped)
      i = int(np.searchsorted(cand["out/carControl/t"], ns * 1e-9, side="right"))
      for key in [k for k in cand if k.startswith("out/carControl/")]:
        cand[key] = np.insert(cand[key], i, {"t": ns * 1e-9, "accel": -3.5, "longActive": 1.0}.get(key.rsplit("/", 1)[1], cand[key][i - 1]))
      got = metrics.build_metrics(Signals(cand), with_rest, {})
      self.assertEqual((got[part], got["accel_request_departure_min" if part == "accel_request_min" else "accel_request_min"] > -3.5), (-3.5, True))
    # Every step holds the frame of its own time, however the frame's time was written: at a time of day of a
    # real recording, for every step of a window
    base = 16_895_000_000_000
    stamps = base + np.arange(2001) * 10_000_000
    values = np.arange(2001, dtype=float)
    for name, times in (("multiplied", stamps * 1e-9), ("divided", stamps / 1e9)):
      with self.subTest(times=name):
        sig = Signals({"out/x/t": times, "out/x/v": values})
        grid = metrics.make_grid(base / 1e9, (base + 20_000_000_000) / 1e9)
        self.assertEqual(len(grid), 2001)
        self.assertEqual(sig.on(grid, "out", "x", "v").tolist(), values.tolist())
        self.assertEqual(metrics.in_force(times, base / 1e9, (base + 20_000_000_000) / 1e9).sum(), 2001)
        self.assertEqual(metrics.hidden_changes(times, np.ones(2001), values, grid, 0.0), (0, 0))
        self.assertTrue(metrics.frames_fresh(times, grid).all())

  def test_a_run_in_force_does_not_begin_with_a_frame_that_says_nothing(self):
    """Before the window: off, then a frame in force in a message not valid that holds the wheel's angle, then
    the frame that asks for 10 degrees. The step shows the last. The start is not the frame that says nothing."""
    steps = TestWhatTheStepsDoNotShow()
    for w0 in (5.0, 4.5):
      why = (TestAStintThatStartsOnTheFirstStep.WHY.format("out") if w0 == 5.0 else TestAStintThatStartsOnTheFirstStep.INSIDE.format("out", 1))
      for name, column in (("in a message not valid", "msgValid"), ("not sound", "ok")):
        with self.subTest(w0=w0, frame=name):
          maker, going, cand = steps.restart(4.9901)
          key = "out/wire/angle"
          i = int(np.searchsorted(cand[f"{key}/t"], 4.994))
          for col in ("t", "enable", "cmd", "ok", "msgValid"):
            cand[f"{key}/{col}"] = np.insert(cand[f"{key}/{col}"], i, {"t": 4.994, "enable": 1.0, "cmd": 0.0, column: 0.0}.get(col, 1.0))
          sc = maker.scenario(w0, recorded_commit="a" * 40)
          grid = metrics.make_grid(w0, 15.0)
          starts, unknown = metrics.angle_starts(Signals(cand), grid, "out")
          self.assertEqual((len(starts), np.round(grid[unknown], 2).tolist()), (0, [5.0]))
          self.assertTrue(math.isnan(maker.start_step(cand, w0)))  # (not a start of zero degrees, by the frame that says nothing)
          self.assertIn("candidate: " + why, evaluate(sc, going, cand)["invalid"])
          self.assertEqual(set(in_every_mode(sc, going, cand).values()), {"INVALID"})
      # the same frame sound and valid is the start, and it is held against the wheel by its own command
      maker, going, cand = steps.restart(4.9901)
      i = int(np.searchsorted(cand["out/wire/angle/t"], 4.994))
      for col in ("t", "enable", "cmd", "ok", "msgValid"):
        cand[f"out/wire/angle/{col}"] = np.insert(cand[f"out/wire/angle/{col}"], i, {"t": 4.994, "cmd": 4.0}.get(col, 1.0))
      self.assertEqual(maker.start_step(cand, w0), 4.0)


class TestWholeNanoseconds(unittest.TestCase):
  """Steps, edges, ages and gaps are counted in whole nanoseconds, a nanosecond either side of each limit; and
  nothing after the window changes what is said of it."""
  steps = TestWhatTheStepsDoNotShow()

  def test_a_takeover_named_at_rest_is_none(self):
    """The driver holds the brake once the truck stands. Named as the takeover, that moment ended what is
    judged, and a build that had let go of the brake and rolled on into the vehicle ahead was not found."""
    hold = "takeover_t names a moment at which the recorded truck is at rest: a press of the brake while it stands is no takeover"
    for kind in ("red_light", "stopped_lead"):
      t, arrays = self.steps.stopped(1.2)
      plain = scenario(kind, t, recorded_commit="a" * 40)
      rest = int(metrics.Scene(Signals(arrays), plain).rest or 0)
      self.assertGreater(rest, 0)
      arrays["log/carState/brakePressed"] = np.where(np.arange(len(t)) - 1 >= rest, 1.0, arrays["log/carState/brakePressed"])  # (one sample of pre-roll)
      # the fixture's vehicle stands 1.2 m ahead of where the truck comes to rest, not of where its speed ends
      over = float(arrays["log/radarState/lead0.dRel"][rest + 1]) - 1.2
      for prefix in ("log", "out"):
        arrays[f"{prefix}/radarState/lead0.dRel"] = arrays[f"{prefix}/radarState/lead0.dRel"] - over
      self.assertEqual(round(float(metrics.Scene(Signals(arrays), plain).gap or 0.0), 9), 1.2)
      at_rest = float(metrics.Scene(Signals(arrays), plain).grid[rest])
      cand = self.steps.releasing(arrays)
      found = evaluate(plain, arrays, cand)
      self.assertIn("lead_contact", found["out_of_bounds"])
      for when in (at_rest, at_rest + 0.5):
        named = {**plain, "takeover_t": round(when, 2)}
        scene = metrics.Scene(Signals(arrays), named)
        self.assertEqual((scene.takeover, scene.rest), (None, rest))
        self.assertEqual(len(scene.problems), 1)
        self.assertIn(scene.problems[0], (hold, "takeover_t is after the recorded truck came to rest"))
        result = evaluate(named, arrays, cand)
        self.assertEqual(set(in_every_mode(named, arrays, cand).values()), {"INVALID"})
        # what the build did to the gap is measured as without the name, to where the recorded truck stands
        for name in ("lead_gap_min_m", "lead_clearance_min_m", "lead_contact"):
          self.assertEqual(metric(result, name), metric(found, name))
        self.assertIn("lead_contact", result["out_of_bounds"])
      self.assertEqual(metrics.Scene(Signals(arrays), {**plain, "takeover_t": round(at_rest, 2)}).problems, [hold])
    # a takeover while the truck still moves is one, down to its last step before rest
    t, arrays = TestMomentsAndEdges().pressed(14.8)
    sc = scenario("red_light", t, recorded_commit="a" * 40, takeover_t=14.8)
    scene = metrics.Scene(Signals(arrays), sc)
    self.assertEqual((scene.problems, scene.takeover), ([], 1480))

  def test_the_system_resumes_before_the_truck_is_at_rest_or_not_at_all(self):
    """A tap is a blip when the request is in force again for half a second before the truck is at rest. The
    step it comes to rest at is not part of that."""
    t, arrays = lead_stop(decel=1.8, speed=15.0, gap=6.0)
    sc = scenario("stopped_lead", t, recorded_commit="a" * 40)
    rest = int(metrics.Scene(Signals(arrays), sc).rest or 0)
    self.assertGreater(rest, 100)
    index = np.arange(len(t)) - 1  # (one sample of pre-roll)
    for resumed_steps, blip in ((51, True), (50, True), (49, False), (1, False)):
      with self.subTest(ms=resumed_steps * 10):
        tapped = copy(arrays)
        press = (index >= rest - resumed_steps - 30) & (index < rest - resumed_steps)
        tapped["log/carState/brakePressed"] = press.astype(float)
        for prefix in ("log", "out"):
          tapped[f"{prefix}/carControl/longActive"] = (~press).astype(float)
          tapped[f"{prefix}/wire/accel/enable"] = (~press).astype(float)
        scene = metrics.Scene(Signals(tapped), sc)
        self.assertEqual(scene.rest, rest)
        self.assertEqual(int(scene.logged_on[rest - resumed_steps:rest].sum()), resumed_steps)
        self.assertEqual(scene.takeover, None if blip else rest - resumed_steps - 30)
        # and named: the same rule
        named = metrics.Scene(Signals(tapped), {**sc, "takeover_t": round(float(scene.grid[rest - resumed_steps - 30]), 2)})
        self.assertEqual((bool(named.problems), named.takeover), (blip, None if blip else rest - resumed_steps - 30))

  def test_the_first_frame_of_a_start_is_the_one_sent_first(self):
    """Off at a step, in force and 10 degrees off the wheel a nanosecond later, at the wheel again at the next
    step: the start is the frame a nanosecond after the step, and it is that command the wheel is held against."""
    maker = TestAStintThatStartsOnTheFirstStep()
    maker.t, maker.arrays = drive()
    recorded = maker.build(0.0, step=0.0, prefix="log")
    going = maker.build(0.0, step=0.0, base=recorded)
    for after_ns in (1, 2, 5_000_000, 9_999_999):
      with self.subTest(after_ns=after_ns):
        cand = copy(going)
        key = "out/wire/angle"
        cand[f"{key}/enable"] = np.where(cand[f"{key}/t"] >= 6.005, 1.0, 0.0)
        at = (6_000_000_000 + after_ns) / 1e9
        i = int(np.searchsorted(cand[f"{key}/t"], at))
        for column in ("t", "enable", "cmd", "ok", "msgValid"):
          cand[f"{key}/{column}"] = np.insert(cand[f"{key}/{column}"], i, {"t": at, "cmd": 10.0}.get(column, 1.0))
        grid = metrics.make_grid(5.0, 15.0)
        starts, unknown = metrics.angle_starts(Signals(cand), grid, "out")
        self.assertEqual((np.round(grid[starts], 2).tolist(), len(unknown)), ([6.01], 0))
        sent, commands = metrics.start_frames(Signals(cand), grid, "out", starts)
        self.assertEqual((int(metrics.ns(sent)[0]), commands.tolist()), (6_000_000_000 + after_ns, [10.0]))
        self.assertEqual(maker.start_step(cand), 10.0)
    # a frame at the step before itself is of that step, and no part of what starts after it
    cand = copy(going)
    cand["out/wire/angle/enable"] = np.where(cand["out/wire/angle/t"] >= 6.005, 1.0, 0.0)
    self.assertEqual(maker.start_step(cand), 0.0)

  def test_a_step_is_ten_million_nanoseconds(self):
    for end, steps in ((0.209999999, 21), (0.21, 22), (0.210000001, 22), (0.2, 21), (0.199999999, 20), (0.0, 1)):
      for start in (0.0, 16895.0, 23454.944867793):
        with self.subTest(end=end, start=start):
          first = int(round(start * 1e9))
          last = first + int(round(end * 1e9))
          grid = metrics.make_grid(first / 1e9, last / 1e9)
          self.assertEqual(len(grid), steps)
          self.assertEqual(metrics.ns(grid).tolist(), [first + k * 10_000_000 for k in range(steps)])
          self.assertLessEqual(int(metrics.ns(grid)[-1]), last)
    # a moment the manifest names is known of by the first step at or after it, and by none when it is outside the window
    t, arrays = stop()
    scene = metrics.Scene(Signals(arrays), scenario("red_light", t))
    self.assertEqual([scene._index(x) for x in (0.0, 0.000000001, 0.01, 1.001, 14.999999999, -0.000000001, float(t[-1]) + 1e-9)],
                     [0, 1, 1, 101, 1500, None, None])

  def test_the_worker_reads_a_window_to_its_nanosecond(self):
    self.assertNotEqual(1.001 * 1e9, 1001000000)
    self.assertEqual((worker.ns_of(1.001), worker.ns_of(0.209999999), worker.ns_of(16895)), (1001000000, 209999999, 16895 * 10**9))
    msgs = [types.SimpleNamespace(logMonoTime=ns, which=lambda: "can") for ns in (999_999_999, 1_000_000_000, 1_000_999_999, 1_001_000_000, 1_001_000_001)]
    from openpilot.tools.lib.logreader import LogReader
    with mock.patch.object(worker, "read_segment", lambda segment: (b"", "digest")), \
         mock.patch.object(LogReader, "from_bytes", staticmethod(lambda data: list(msgs)), create=True):
      for (t0, t1), kept in (((1.0, 1.001), [1_000_000_000, 1_000_999_999, 1_001_000_000]), ((1.000000001, 1.000999999), [1_000_999_999]),
                             ((0.999999999, 1.001000001), [m.logMonoTime for m in msgs])):
        got, _ = worker.load_messages(["x"], t0, t1)
        self.assertEqual([m.logMonoTime for m in got], kept)

  def test_fifty_milliseconds_is_fresh_and_a_nanosecond_more_is_not(self):
    limit = 50_000_000
    # the frame a step holds
    for over, fresh in ((-1, True), (0, True), (1, False)):
      with self.subTest(what="the age of the frame a step holds", over=over):
        frames = np.array([5_000_000_000 - limit - over, 5_000_000_000 + 5_000_000]) / 1e9
        self.assertEqual(bool(metrics.frames_fresh(frames, metrics.make_grid(5.0, 5.0))[0]), fresh)
      with self.subTest(what="the frame after it", over=over):
        frames = np.array([5_000_000_000, 5_000_000_000 + limit + over]) / 1e9
        self.assertEqual(metrics.frames_fresh(frames, metrics.make_grid(5.0, 5.1))[:5].tolist(), [fresh] * 5)
      with self.subTest(what="the wheel when a start was sent", over=over):
        _, arrays = drive()
        state = arrays["log/carState/t"]
        keep = (state <= 8.0) | (state > 9.5)
        log = {k: (v[keep] if k.startswith("log/carState/") else v) for k, v in arrays.items()}
        moment = np.array([(8_000_000_000 + limit + over) / 1e9])
        self.assertEqual(bool(metrics.wheel_measured(Signals(log), moment)[0]), fresh)
      with self.subTest(what="the frame one step before a start", over=over):
        t = np.array([4_990_000_000 - limit - over, 5_000_000_000]) / 1e9
        sig = Signals({"out/wire/angle/t": t, "out/wire/angle/enable": np.array([0.0, 1.0]), "out/wire/angle/cmd": np.zeros(2),
                       "out/wire/angle/ok": np.ones(2), "out/wire/angle/msgValid": np.ones(2)})
        before = metrics.step_before(sig, metrics.make_grid(5.0, 5.0), "out", "angle")[0]
        self.assertEqual(before == 0.0 if fresh else math.isnan(before), True)

  def test_what_comes_after_the_window_changes_nothing(self):
    # frames every 10 ms up to the last step, and after it: none, one 60 ms later, or one a second later
    for following in ((), (5.06,), (6.0,), (5.000000001,)):
      frames = np.array([*np.arange(4.9, 5.0001, 0.01), *following])
      self.assertTrue(metrics.frames_fresh(frames, metrics.make_grid(4.95, 5.0)).all())
    # and a whole scenario: the same recording and builds, with the frames after the window as they are or thinned out
    maker = TestAStintThatStartsOnTheFirstStep()
    maker.t, maker.arrays = drive()
    recorded = maker.build(0.0, step=0.0, prefix="log")
    going = maker.build(0.0, step=0.0, base=recorded)
    sc = {**maker.scenario(recorded_commit="a" * 40), "window": [5.0, 10.0]}
    as_it_is = in_every_mode(sc, going, going)
    self.assertEqual(set(as_it_is.values()), {"PASS"})
    for prefixes in (("out",), ("log",), ("log", "out")):
      thinned = copy(going)
      for prefix in prefixes:
        maker.without(thinned, 10.01, 10.06, prefix=prefix)
      self.assertEqual(in_every_mode(sc, thinned, thinned), as_it_is)
      self.assertEqual(in_every_mode(sc, going, thinned), as_it_is)
    # the same hole inside the window is found
    holed = maker.without(copy(going), 9.01, 9.06)
    self.assertEqual(set(in_every_mode(sc, going, holed).values()), {"INVALID"})


class TestPathsAsTheyWereGiven(unittest.TestCase):
  """A place of the run is looked at as it was given, before anything makes it real: made real, the links it
  went through are gone from it. With a directory of the test standing in for the host's shared memory."""

  def setUp(self):
    self.dir = tempfile.TemporaryDirectory()
    self.addCleanup(self.dir.cleanup)
    self.root = Path(os.path.realpath(self.dir.name))
    self.shm, self.outside = self.root / "stand-in-shm", self.root / "outside"
    (self.shm / "deep").mkdir(parents=True)
    for name in ("tree", "out", "work", "recordings"):
      (self.outside / name).mkdir(parents=True)
    (self.outside / "in").symlink_to(self.shm / "deep")   # a way in ...
    self.through = self.outside / "in" / ".." / ".." / "outside"  # ... and out again: it ends up where `outside` is
    patch = mock.patch.object(isolation, "HOST_SHM", str(self.shm))
    patch.start()
    self.addCleanup(patch.stop)

  def test_the_stand_in_is_what_is_asked(self):
    self.assertEqual(os.path.realpath(self.through / "tree"), str(self.outside / "tree"))
    self.assertEqual(isolation.host_shared_memory([str(self.through / "tree")]), str(self.through / "tree"))
    self.assertIsNone(isolation.host_shared_memory([str(self.outside / "tree")]))
    self.assertIsNone(isolation.host_shared_memory(["/dev/shm/x"]))  # (the real one is not what this test asks about)
    isolation.given_paths([str(self.outside / "tree"), None, ""])

  def test_a_tree_given_through_it_is_refused_before_it_is_made_real(self):
    (self.outside / "tree" / ".venv" / "bin").mkdir(parents=True)
    (self.outside / "tree" / ".venv" / "bin" / "python").write_text("")
    for spec in (str(self.through / "tree"), str(self.through / "tree") + "=label", str(self.shm / "deep")):
      with self.assertRaises(SystemExit) as refused:
        run.describe_build(spec, "baseline")
      self.assertIn("lies in the host's shared memory or is reached through it", str(refused.exception))
    # the same tree by its own path gets as far as being looked at (it is no repository: that is another refusal, or none)
    with mock.patch.object(run, "tree_state", lambda tree: {"commit": None, "dirty": True, "identity": None, "identity_missing": "no repository"}):
      self.assertEqual(run.describe_build(str(self.outside / "tree"), "baseline")["tree"], str(self.outside / "tree"))

  def test_a_run_given_such_a_place_does_not_start(self):
    manifest = self.outside / "manifest.json"
    manifest.write_text(json.dumps({"version": 1, "name": "x", "scenarios": []}))
    tree, out = str(self.outside / "tree"), str(self.outside / "out")
    cases = {
      "the manifest": ["--manifest", str(self.through / "manifest.json"), "--baseline", tree, "--candidate", tree, "--out", out],
      "where the report goes": ["--manifest", str(manifest), "--baseline", tree, "--candidate", tree, "--out", str(self.through / "out")],
      "where the replays work": ["--manifest", str(manifest), "--baseline", tree, "--candidate", tree, "--out", out, "--work", str(self.through / "work")],
      "a place that lies in it": ["--manifest", str(manifest), "--baseline", tree, "--candidate", tree, "--out", str(self.shm / "out")],
    }
    for name, argv in cases.items():
      with self.subTest(given=name), self.assertRaises(SystemExit) as refused:
        run.main(argv)
      self.assertIn("lies in the host's shared memory or is reached through it", str(refused.exception))
      self.assertEqual(sorted(p.name for p in self.shm.rglob("*")), ["deep"])  # nothing was written there
      self.assertEqual(list((self.outside / "out").iterdir()), [])

  def test_a_recording_the_manifest_reaches_through_it_is_handed_on_as_written(self):
    base = self.outside
    plain = manifest.resolve(base, "recordings/rlog.zst")
    self.assertEqual(plain, str(self.outside / "recordings" / "rlog.zst"))
    written = manifest.resolve(base, "in/../../outside/recordings/rlog.zst")
    # not made real: the replay that is refused such a place is given the path that says where it went
    self.assertEqual(written, str(base) + "/in/../../outside/recordings/rlog.zst")
    self.assertEqual(os.path.realpath(written), plain)
    self.assertEqual(isolation.host_shared_memory(isolation.replay_places([str(self.outside / "out")], [written], str(self.outside / "tree"))), written)
    self.assertIsNone(isolation.host_shared_memory(isolation.replay_places([str(self.outside / "out")], [plain], str(self.outside / "tree"))))
    self.assertEqual(manifest.resolve(base, "https://example.invalid/rlog.zst"), "https://example.invalid/rlog.zst")
    # and a file of settings the manifest names through it is not read
    (self.outside / "params.json").write_text("{}")
    listed = {"version": 1, "name": "x", "scenarios": [{"id": "one", "kind": "lane_keep", "segments": ["recordings/rlog.zst"], "window": [0, 5],
                                                         "params": "params.json"}]}
    (self.outside / "manifest.json").write_text(json.dumps(listed))
    self.assertEqual(manifest.load(str(self.outside / "manifest.json"))["scenarios"][0]["params"], {})
    listed["scenarios"][0]["params"] = "in/../../outside/params.json"
    (self.outside / "manifest.json").write_text(json.dumps(listed))
    with self.assertRaisesRegex(manifest.ManifestError, "host's shared memory"):
      manifest.load(str(self.outside / "manifest.json"))


class TestTheCarsMessagesToThePlanner(unittest.TestCase):
  """The Rivian planner reads the car's CAN by itself. A replay gives it the recorded messages as recorded,
  and the log's time for its clock. Nothing it decides is given, and what cannot be shown is not judged."""
  MODELS = (1000, 1050, 1100, 1150)  # ms: a model message starts each planner cycle
  PLANNED = tuple(t * MS for t in MODELS)
  FED = ["camera feed: the planner's reader drained the recorded CAN in 4 cycles, the first unread, on the replay's clock"]

  def can(self, t_ms, valid=True, body=b"frame"):
    data = b"%d|%d|%s" % (t_ms, valid, body)
    m = message("can", t_ms, valid=valid)
    m.as_builder = lambda: types.SimpleNamespace(to_bytes=lambda: data)
    return m

  @staticmethod
  def parsed(m):
    return types.SimpleNamespace(as_builder=lambda: types.SimpleNamespace(to_bytes=lambda: b"read:" + m.as_builder().to_bytes()))

  def log(self, can=None):
    can = [self.can(t) for t in range(990, 1150, 10)] if can is None else can
    return sorted([*can, *(message("modelV2", t) for t in self.MODELS)], key=lambda m: m.logMonoTime)

  def expected(self, msgs):
    return worker.expected_drains(msgs, read=lambda data: b"read:" + data)

  def planner(self, msgs, report, drains=1, clock="monotonic", reader=True, stale=()):
    """A planner with a reader as the build has it, hooked, run over the log the way the engine feeds it.
    stale: model messages (ms) the planner's subscriber does not show as new."""
    queue = []
    real = types.SimpleNamespace(
      SubMaster=type("SubMaster", (), {"update": lambda self: None}), sub_sock=lambda name: name,
      drain_sock_raw=lambda sock: [m.as_builder().to_bytes() for m in queue], drain_sock=lambda sock: [self.parsed(m) for m in queue])
    cpu = types.SimpleNamespace(monotonic=lambda: 123.0, time=lambda: 5.0)
    seen = []

    class RivianSpeed:
      @staticmethod
      def create(cp, params):
        return RivianSpeed() if reader else None

      def __init__(self):
        self.first = True

      def update(self):
        module = sys.modules[warm_start.CAMERA_READER]
        if self.first:
          module.messaging.drain_sock_raw("can")
          self.first = False
          return
        module.messaging.drain_sock("can")
        seen.append(getattr(module.time, clock)())

    fake_module(self, warm_start.CAMERA_READER, RivianSpeed=RivianSpeed, time=cpu, messaging=real)
    warm_start.camera_can({"report": str(report)})
    sm = real.SubMaster()
    sm.updated, sm.logMonoTime = {"modelV2": False}, {"modelV2": 0}
    made = sys.modules[warm_start.CAMERA_READER].RivianSpeed.create("cp", "params")
    for m in msgs:
      if m.which() == "can":
        queue.append(m)
        continue
      sm.updated["modelV2"] = m.logMonoTime // MS not in stale
      if sm.updated["modelV2"]:
        sm.logMonoTime["modelV2"] = m.logMonoTime
      sm.update()
      for _ in range(drains if made is not None else 0):
        made.update()
      queue.clear()
    return seen

  def notes(self, report, msgs=None, planned=PLANNED):
    return worker.camera_feed_notes(report, self.expected(self.log() if msgs is None else msgs), planned)

  def test_the_reader_gets_each_cycle_as_recorded_on_the_logs_clock(self):
    msgs = self.log()
    with tempfile.TemporaryDirectory() as d:
      report = Path(d) / "camera_can.jsonl"
      seen = self.planner(msgs, report)
      # the clock is the model message's log time, in seconds: 50 ms a cycle, whatever the replay takes
      self.assertEqual(seen, [t * MS * 1e-9 for t in self.MODELS[1:]])
      expected = self.expected(msgs)
      self.assertEqual([(e[0] // MS, e[1], e[2]) for e in expected], [(1000, "raw", 2), (1050, "events", 5), (1100, "events", 5), (1150, "events", 4)])
      lines = [json.loads(line) for line in report.read_text().splitlines()]
      # the hook says it is in place, the planner's decision is said, and every time given is written as it was given
      self.assertEqual(lines[:2], [{"hook": True}, {"reader": True}])
      self.assertEqual([line["clock"] for line in lines if isinstance(line, dict) and "clock" in line], [t * MS for t in self.MODELS[1:]])
      self.assertEqual(self.notes(report), (self.FED, [], True))

  def test_a_last_drain_is_missing_only_for_a_cycle_that_was_abandoned(self):
    drained = lambda n, plans: [worker.NO_FEED + f"the reader drained {n} times in a replay of 4 planner cycles that published {plans} plans"]  # noqa: E731
    not_given = [worker.NO_FEED + "in planner cycle 3 the reader was not given the time of its model message, once it had drained and not before"]
    order = [worker.NO_FEED + "the plans published are not one for each planner cycle in the cycles' order (one twice, an old one, or one for no cycle)"]
    with tempfile.TemporaryDirectory() as d:
      report = Path(d) / "camera_can.jsonl"
      self.planner(self.log(), report)
      lines = report.read_text().splitlines()
      without = lambda n: report.write_text("\n".join(lines[:len(lines) - n]) + "\n")  # noqa: E731
      # The last cycle published a plan: its drain and the time it was given are both there, or it is not settled
      without(1)
      self.assertEqual(self.notes(report), ([], not_given, False))
      without(2)
      self.assertEqual(self.notes(report), ([], drained(3, 4), False))
      # It published none: the process was stopped in a cycle nothing came of, before the time or before the drain
      for n in (1, 2):
        without(n)
        self.assertEqual(self.notes(report, planned=self.PLANNED[:-1])[1:], ([], True))
      # two cycles without a plan, or without a drain, is not that
      self.assertEqual(self.notes(report, planned=self.PLANNED[:-2])[1], [worker.NO_FEED + "2 planner cycles published no plan"])
      without(4)
      self.assertEqual(self.notes(report, planned=self.PLANNED[:-1])[1], drained(2, 3))
      # Plans that do not stand for the cycles one by one hide a cycle that was not drained for:
      without(2)  # (three drains)
      for name, planned in (("one twice", (*self.PLANNED[:3], self.PLANNED[2])), ("an old one again", (*self.PLANNED[:3], self.PLANNED[0])),
                            ("one out of order", (self.PLANNED[1], self.PLANNED[0], self.PLANNED[2])), ("one for no cycle", (*self.PLANNED[:3], 1125 * MS)),
                            ("one left out in the middle", (self.PLANNED[0], self.PLANNED[2], self.PLANNED[3])),
                            ("one more than there are cycles", (*self.PLANNED, 1200 * MS))):
        with self.subTest(plans=name):
          self.assertEqual(self.notes(report, planned=planned), ([], order, False))
      # a drain more than there are cycles
      report.write_text("\n".join([*lines, json.dumps([1200 * MS, "events", 0, worker.batch_digest([])]), json.dumps({"clock": 1200 * MS})]) + "\n")
      self.assertEqual(self.notes(report)[1], drained(5, 4))
      # two model messages of one time: a plan could be of either
      twice = [*self.expected(self.log())[:3], self.expected(self.log())[2]]
      self.assertEqual(worker.camera_feed_notes(report, twice, self.PLANNED[:3])[1],
                       [worker.NO_FEED + "two planner cycles of the recording have one time, so a plan cannot be told to be of the one or the other"])

  def test_one_digest_for_both_sides(self):
    events = [b"a", b"bc", b""]
    self.assertEqual(worker.batch_digest(events), warm_start.batch_digest(events))
    self.assertNotEqual(worker.batch_digest(events), worker.batch_digest(events[::-1]))
    self.assertNotEqual(worker.batch_digest([b"a", b"bc"]), worker.batch_digest([b"ab", b"c"]))

  def test_what_was_drained_is_held_to_the_recording(self):
    msgs = self.log()
    with tempfile.TemporaryDirectory() as d:
      report = Path(d) / "camera_can.jsonl"
      self.planner(msgs, report)
      differs = lambda cycle, what: [worker.NO_FEED + f"planner cycle {cycle} differs in {what}"]  # noqa: E731
      times = range(990, 1150, 10)
      cases = {
        "the same messages, listed in another order": (self.log([self.can(t) for t in times][::-1]), None),
        "a message that was not valid": (self.log([self.can(t, valid=t != 1070) for t in times]), differs(2, "the messages")),
        "a message with other bytes": (self.log([self.can(t, body=b"other" if t == 1020 else b"frame") for t in times]), differs(1, "the messages")),
        "a message 1 ms later, in the same cycle": (self.log([self.can(t + (t == 1020)) for t in times]), differs(1, "the messages")),
        "a message that crossed into the next cycle": (self.log([self.can(1051 if t == 1050 else t) for t in times]), differs(1, "the number of messages")),
        "a message less": (self.log([self.can(t) for t in times if t != 1120]), differs(3, "the number of messages")),
        "a message less before the first drain": (self.log([self.can(t) for t in range(1000, 1150, 10)]), differs(0, "the number of messages")),
      }
      for name, (recording, unsettled) in cases.items():
        with self.subTest(case=name):
          got = self.notes(report, recording)
          if unsettled is None:  # sorting by time puts the same messages in the same cycles: the recording is the same
            self.assertEqual(got[1:], ([], True))
          else:
            self.assertEqual(got, ([], unsettled, False))
      # the model message's time is part of it, and so is which drain is thrown away
      expected = self.expected(msgs)
      shifted = [[e[0] + (i == 2), *e[1:]] for i, e in enumerate(expected)]
      self.assertEqual(worker.camera_feed_notes(report, shifted, [e[0] for e in shifted])[1], differs(2, "the time of its model message"))
      self.assertEqual(worker.camera_feed_notes(report, [[e[0], "events", *e[2:]] for e in expected], self.PLANNED)[1], differs(0, "the kind of drain"))

  def test_messages_with_one_time_keep_the_logs_order(self):
    """The log's order decides, also between messages with the same time: a CAN message listed before the
    model message of its time is of that cycle, one listed after it is of the next, and two CAN messages of
    one time are drained in the order they are listed."""
    model = lambda t: message("modelV2", t)  # noqa: E731
    first, second = self.can(1050, body=b"first"), self.can(1050, body=b"second")
    before = [self.can(990), model(1000), self.can(1010), first, second, model(1050), self.can(1060), model(1100), model(1150)]
    after = [self.can(990), model(1000), self.can(1010), model(1050), first, second, self.can(1060), model(1100), model(1150)]
    swapped = [self.can(990), model(1000), self.can(1010), second, first, model(1050), self.can(1060), model(1100), model(1150)]
    for msgs in (before, after, swapped):
      self.assertEqual(msgs, sorted(msgs, key=lambda m: m.logMonoTime))  # each is a log in time order: sorting keeps it as listed
    self.assertEqual([e[2] for e in self.expected(before)], [1, 3, 1, 0])
    self.assertEqual([e[2] for e in self.expected(after)], [1, 1, 3, 0])
    with tempfile.TemporaryDirectory() as d:
      report = Path(d) / "camera_can.jsonl"
      self.planner(before, report)
      self.assertEqual(self.notes(report, before)[1:], ([], True))
      self.assertEqual(self.notes(report, after)[1], [worker.NO_FEED + "planner cycle 1 differs in the number of messages"])
      self.assertEqual(self.notes(report, swapped)[1], [worker.NO_FEED + "planner cycle 1 differs in the messages"])

  def test_the_time_the_reader_was_given_is_its_cycles(self):
    msgs = self.log()
    stale = worker.NO_FEED + "the camera reader drained without a new model message: its clock would be an old one"
    with tempfile.TemporaryDirectory() as d:
      report = Path(d) / "camera_can.jsonl"
      # two drains in a cycle: the second has no model message of its own
      self.planner(msgs, report, drains=2)
      self.assertEqual(self.notes(report), ([], [stale] * 4, False))
      # a model message the planner's subscriber does not show as new: the drain would be timed by the one before
      report.unlink()
      self.planner(msgs, report, stale=(1100,))
      self.assertEqual(self.notes(report), ([], [stale], False))
      # What the reader was given is held to the recording as it was given, not as it should have been:
      report.unlink()
      self.planner(msgs, report)
      lines = report.read_text().splitlines()
      at = lines.index(json.dumps({"clock": 1100 * MS}))
      not_given = lambda cycle: [worker.NO_FEED + f"in planner cycle {cycle} the reader was not given the time of its model message, "  # noqa: E731
                                 + "once it had drained and not before"]
      for name, changed, why in (("the time of the cycle before", [*lines[:at], json.dumps({"clock": 1050 * MS}), *lines[at + 1:]], not_given(2)),
                                 ("a nanosecond off", [*lines[:at], json.dumps({"clock": 1100 * MS + 1}), *lines[at + 1:]], not_given(2)),
                                 ("no time at all in a cycle that drained", [*lines[:at], *lines[at + 1:]], not_given(2)),
                                 ("a second, other time in one cycle", [*lines[:at + 1], json.dumps({"clock": 1150 * MS}), *lines[at + 1:]], not_given(2)),
                                 ("a time before the first drain", [*lines[:2], json.dumps({"clock": 1000 * MS}), *lines[2:]],
                                  [worker.NO_FEED + "the reader was given a time before its first drain"]),
                                 ("a time after the drain that is thrown away", [*lines[:3], json.dumps({"clock": 1000 * MS}), *lines[3:]], not_given(0)),
                                 ("no time in the last cycle, which published a plan", lines[:-1], not_given(3)),
                                 ("a time that is not a number of nanoseconds", [*lines[:at], json.dumps({"clock": 1.1}), *lines[at + 1:]],
                                  [worker.NO_FEED + "a line of the hook's report cannot be read"])):
        with self.subTest(case=name):
          report.write_text("\n".join(changed) + "\n")
          self.assertEqual(self.notes(report), ([], why, False))
      # the same time twice in its own cycle is the reader asking twice (it does after an exception): nothing differs
      report.write_text("\n".join([*lines[:at + 1], lines[at], *lines[at + 1:]]) + "\n")
      self.assertEqual(self.notes(report), (self.FED, [], True))
      # a clock the replay cannot say: reported by the hook, and it stops the reader
      report.unlink()
      with self.assertRaises(AttributeError):
        self.planner(msgs, report, clock="time")
      self.assertEqual(self.notes(report), ([], [worker.NO_FEED + "the camera reader asks its clock for time, which the replay cannot say"], False))
      # the time, asked before any model message started a cycle
      report.unlink()
      self.planner([], report)
      with self.assertRaises(RuntimeError):
        sys.modules[warm_start.CAMERA_READER].time.monotonic()
      self.assertEqual(self.notes(report)[1], [worker.NO_FEED + "the camera reader asked for the time before a model message had started a planner cycle"])

  def test_a_report_with_nothing_in_it_says_nothing(self):
    """No reader is a decision of the build, and it is said. A report that is missing, empty, or without the
    hook's own line is a hook that was not there: never a planner without a reader."""
    none = ["camera feed: this replay's planner decided on no camera reader, and nothing took the recorded CAN"]
    with tempfile.TemporaryDirectory() as d:
      report = Path(d) / "camera_can.jsonl"
      # a planner that decides on no reader (another brand, or the limit switched off): said, and nothing is held against it
      self.planner(self.log(), report, reader=False)
      self.assertEqual(report.read_text().splitlines(), ['{"hook": true}', '{"reader": false}'])
      self.assertEqual(self.notes(report), (none, [], False))
      unreadable = ([], [worker.NO_FEED + "the hook in the planner left no report that can be read"], False)
      report.unlink()
      self.assertEqual(self.notes(report), unreadable)  # no report at all
      report.write_text('{"hook": true}\n{"reader": true}\n[1000000000, "raw", 2')
      self.assertEqual(self.notes(report), unreadable)
      no_hook = "the report does not say that the hook was in place before the planner started"
      for text, why in (("", no_hook), ('{"reader": false}\n', no_hook), ('{"reader": false}\n{"hook": true}\n', no_hook),
                        ('{"hook": true}\n{"hook": true}\n{"reader": false}\n', no_hook),
                        ('{"hook": true}\n', "the planner never said whether it made a camera reader"),
                        ('{"hook": true}\n[1000000000, "raw", 0, "x"]\n', "the planner never said whether it made a camera reader"),
                        ('{"hook": true}\n{"reader": true}\n{"reader": true}\n', "the planner decided on a reader more than once"),
                        ('{"hook": true}\n{"reader": false}\n[1000000000, "raw", 0, "x"]\n',
                         "something drained them or asked for the time in a planner that made no reader"),
                        ('{"hook": true}\n{"reader": true}\n', "the reader drained 0 times in a replay of 4 planner cycles that published 4 plans"),
                        ('{"hook": true}\n[1000000000, "raw", 0, "x"]\n{"reader": true}\n',
                         "something drained them or asked for the time before the planner decided on a reader"),
                        ('{"hook": true}\n{"reader": true}\n[1000000000, "raw", 0]\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": true}\n[1000000000, "raw", 0, "x", 1]\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": true}\n[1000000000.0, "raw", 0, "x"]\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": true}\n[1000000000, "other", 0, "x"]\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": true}\n"what"\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": 1}\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": null}\n', "a line of the hook's report cannot be read"),
                        # the marker is true and nothing like it, alone in its line
                        ('{"hook": 1}\n{"reader": false}\n', "a line of the hook's report cannot be read"),
                        ('{"hook": 1.0}\n{"reader": false}\n', "a line of the hook's report cannot be read"),
                        ('{"hook": "true"}\n{"reader": false}\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true, "reader": false}\n{"reader": false}\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": 0}\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": false, "problem": "x"}\n', "a line of the hook's report cannot be read"),
                        ('{"hook": true}\n{"reader": false}\n{"problem": 3}\n', "a line of the hook's report cannot be read"),
                        # a key twice in one line: the last would be taken, and the first gone
                        ('{"hook": false, "hook": true}\n{"reader": false}\n', "the hook in the planner left no report that can be read"),
                        ('{"hook": true}\n{"reader": true, "reader": false}\n', "the hook in the planner left no report that can be read"),
                        ('{"hook": true}\n{"reader": true}\n{"clock": 1, "clock": 2}\n', "the hook in the planner left no report that can be read"),
                        ('{"hook": true}\n{"reader": false}\n{"problem": "a", "problem": "b"}\n', "the hook in the planner left no report that can be read"),
                        ('{"hook": true}\n{"reader": false}\n{"clock": NaN}\n', "the hook in the planner left no report that can be read")):
        with self.subTest(report=text):
          report.write_text(text)
          self.assertEqual(self.notes(report), ([], [worker.NO_FEED + why], False))

  def test_a_build_without_such_a_reader_is_left_alone(self):
    with tempfile.TemporaryDirectory() as d:
      report = Path(d) / "camera_can.jsonl"
      with mock.patch.dict(sys.modules, {warm_start.CAMERA_READER: None}):
        self.assertFalse(worker.planner_reads_can(["can", "modelV2"]))
        warm_start.camera_can({"report": str(report)})
      self.assertEqual(self.notes(report)[1], [worker.NO_FEED + "this build's camera reader is not one the replay can feed: ModuleNotFoundError"])
      # a reader the hook cannot stand in front of (no create to hear its decision from): said, and not fed in silence
      report.unlink()
      fake_module(self, warm_start.CAMERA_READER, RivianSpeed=object, time=time, messaging=types.SimpleNamespace(SubMaster=object))
      warm_start.camera_can({"report": str(report)})
      self.assertEqual(self.notes(report)[1], [worker.NO_FEED + "this build's camera reader is not one the replay can feed: AttributeError"])
    self.assertTrue(worker.planner_reads_can(["can", "modelV2"]))
    self.assertFalse(worker.planner_reads_can(["modelV2"]))  # a build whose services have no CAN

  def test_a_reader_that_could_not_be_looked_at_is_not_a_build_without_one(self):
    name = warm_start.CAMERA_READER
    # (a stand-in for the module with its reader: whether this tree's own loads where the tests run, which needs
    # what a build has and a checkout may not, is not what is asked here)
    fake_module(self, name, RivianSpeed=object)
    self.assertEqual(worker.camera_reader(["can"]), (True, ""))
    self.assertEqual(worker.camera_reader(["modelV2"]), (False, ""))

    def probe(error):
      with mock.patch.object(worker.importlib, "import_module", side_effect=error):
        return worker.camera_reader(["can"])
    # the build has no such module: it is the module that is not found, or a package it lies in
    for missing in (name, name.rsplit(".", 1)[0], "openpilot"):
      self.assertEqual(probe(ModuleNotFoundError(f"No module named {missing!r}", name=missing)), (False, ""))
    # The module is there and something it needs is not, or it breaks while loading: not known
    there = "the module of the reader is there and could not be loaded "
    for missing in ("cereal", name + "_helper", name + ".part", "openpilot.selfdrive.controls.lib.other", None):
      needs = f"(a module it needs, {missing}, is not found)" if missing else "(a module it needs is not found)"
      self.assertEqual(probe(ModuleNotFoundError("No module named that", name=missing)), (None, there + needs))
    for error in (ImportError("cannot import name"), SyntaxError("bad"), RuntimeError("at import"), AttributeError("x")):
      self.assertEqual(probe(error), (None, there + f"({type(error).__name__} while it loaded)"))
    # and the replay says that, in words of its own: nothing is fed, and the scenario is not judged. It does not
    # say that a reader was fed something else than the recording, which nobody looked at
    with mock.patch.object(worker.importlib, "import_module", side_effect=ModuleNotFoundError("No module named that", name="cereal")):
      feed, unsettled = worker.camera_reader_state(["can"])
    self.assertEqual((feed, unsettled), (False, [worker.NO_READER + there + "(a module it needs, cereal, is not found). Nothing was fed to it, "
                                                 + "and the scenario is not judged"]))
    self.assertIn("inconclusive", worker.NO_READER)
    self.assertNotIn(worker.NO_FEED, unsettled[0])
    self.assertEqual(worker.camera_reader_state(["can"]), (True, []))
    self.assertEqual(worker.camera_reader_state(["modelV2"]), (False, []))
    with mock.patch.object(worker.importlib, "import_module", side_effect=ModuleNotFoundError("No module named that", name=name)):
      self.assertEqual(worker.camera_reader_state(["can"]), (False, []))  # no such reader: nothing is unsettled by that
    fake_module(self, name)  # the module without the reader
    without = "the module of the reader loads without the reader the replay knows (RivianSpeed)"
    self.assertEqual(worker.camera_reader(["can"]), (None, without))
    self.assertFalse(worker.planner_reads_can(["can"]))
    self.assertEqual(worker.camera_reader_state(["can"]), (False, [worker.NO_READER + without + ". Nothing was fed to it, and the scenario is not judged"]))
    self.assertIn("self.camera_feed, unknown = camera_reader_state(self.services)", Path(worker.__file__).read_text())

  def drive(self, start="startOfRoute", start_ms=100, models=range(1000, 3000, 50), can=range(50, 3000, 10), more=()):
    msgs = [message("modelV2", t) for t in models] + [c if hasattr(c, "which") else self.bus(c) for c in can] + list(more)
    if start is not None:
      msgs.extend(message("sentinel", t, type=start) for t in ([start_ms] if isinstance(start_ms, int) else start_ms))
    return sorted(msgs, key=lambda m: m.logMonoTime)

  @staticmethod
  def bus(t_ms, valid=True, frames=1):
    """A message of the car's bus as the log has it: a list of frames."""
    return types.SimpleNamespace(logMonoTime=int(t_ms * MS), valid=valid, which=lambda: "can", can=[object()] * frames)

  def test_history_is_the_whole_drive_or_it_is_not_known(self):
    """What the reader held when the replay begins is known only when the replay begins where the drive did
    and has all of it. Nothing a planner published stands in for that, for any build."""
    whole = (["camera history: the replay begins where the drive began and holds it whole up to its end, the car's messages included"], [])
    no = lambda why: ([], [worker.NO_HISTORY + why])  # noqa: E731
    not_from_start = no("the replay does not begin where the drive began, so what the camera reader held when it begins is not known")
    no_can = no("the car's messages do not begin where the drive began")
    can_holes = lambda n: no(f"the car's valid messages that carry frames have {n} holes of more than 0.1 s up to the last model message")  # noqa: E731
    self.assertIn("inconclusive", worker.NO_HISTORY)
    self.assertEqual((worker.CAMERA_START_NS, worker.CAMERA_GAP_NS, worker.CAMERA_CAN_GAP_NS), (20_000 * MS, 1000 * MS, 100 * MS))
    plan = lambda t, v: message("longitudinalPlanSP", t, vTarget=v)  # noqa: E731
    late = lambda first: self.drive(models=range(first, first + 2000, 50), can=range(50, first + 2000, 10))  # noqa: E731
    cases = {
      "from the drive's start, whole": (self.drive(), whole),
      "a replay that begins mid-drive": (self.drive(start=None), not_from_start),
      "the start of a segment is not the start of the drive": (self.drive(start="startOfSegment"), not_from_start),
      "the drive's start after the first model message replayed": (self.drive(start_ms=1001), not_from_start),
      "the drive's start at the first model message": (self.drive(start_ms=1000), whole),
      "two drives in one": (self.drive(start_ms=(100, 2000)), no("the recording marks the start of a drive 2 times, so it is not one drive")),
      # the mark is there and the drive's first minutes are not
      "the first model message two minutes after the start": (late(120_100), no(
        "the first model message replayed comes 120 s after the drive began, so the drive's first part is missing")),
      "the first model message 20 s after the start": (late(20_100), whole),
      "and a millisecond more": (late(20_101), no("the first model message replayed comes 20 s after the drive began, so the drive's first part is missing")),
      "a hole of more than a second": (self.drive(models=[*range(1000, 2000, 50), *range(2951, 4000, 50)], can=range(50, 4000, 10)), no(
        "the model messages replayed have 1 holes of more than a second, so the reader did not read the whole drive")),
      "exactly a second without a model message": (self.drive(models=[*range(1000, 2000, 50), *range(2950, 4000, 50)], can=range(50, 4000, 10)), whole),
      "no model message": (self.drive(models=[]), no("no model message is replayed")),
      # The car's messages, asked of the recording by itself: what is not in it was drained by nobody
      "no message of the car": (self.drive(can=()), no_can),
      "the car's messages begin 100 ms after the start": (self.drive(can=range(200, 3000, 10)), whole),
      "the car's messages begin 101 ms after the start": (self.drive(can=range(201, 3000, 10)), no_can),
      "100 ms without one": (self.drive(can=[*range(50, 1500, 10), *range(1590, 3000, 10)]), whole),
      "101 ms without one": (self.drive(can=[*range(50, 1500, 10), *range(1591, 3000, 10)]), can_holes(1)),
      "two such stretches": (self.drive(can=[*range(50, 1500, 10), *range(1591, 2000, 10), *range(2200, 3000, 10)]), can_holes(2)),
      "101 ms of messages that are not valid": (self.drive(can=[self.bus(t, valid=not 1490 < t < 1591) for t in range(50, 3000, 10)]), can_holes(1)),
      "one that is not valid among valid ones": (self.drive(can=[self.bus(t, valid=t != 1500) for t in range(50, 3000, 10)]), whole),
      # a message that carries no frame covers nothing, valid or not
      "101 ms of messages without a frame": (self.drive(can=[self.bus(t, frames=0 if 1490 < t < 1591 else 2) for t in range(50, 3000, 10)]), can_holes(1)),
      "one without a frame among others": (self.drive(can=[self.bus(t, frames=int(t != 1500)) for t in range(50, 3000, 10)]), whole),
      "none of them carries a frame": (self.drive(can=[self.bus(t, frames=0) for t in range(50, 3000, 10)]), no_can),
      "the first frames come 101 ms after the start": (self.drive(can=[self.bus(t, frames=int(t >= 201)) for t in range(50, 3000, 10)]), no_can),
      "messages whose frames cannot be counted": (self.drive(can=[message("can", t) for t in range(50, 3000, 10)]), no_can),
      "they stop 101 ms before the last model message": (self.drive(can=range(50, 2850, 10)), can_holes(1)),
      "they stop 100 ms before it": (self.drive(can=range(50, 2851, 10)), whole),
      "only messages after the last model message": (self.drive(can=range(2960, 3200, 10)), no_can),
      # Planners that agree are no evidence. The recorded one holds 20 and then, 930 ms on, a ceiling of 24.5;
      # a replay that shares the 20 and then holds 29 has no such ceiling. And one that shares every value may
      # hold a limit that is not binding yet.
      "one speed in common before the planners part ways": (self.drive(start=None, more=[plan(1020, 20.0), plan(1950, 24.5)]), not_from_start),
      "every speed in common": (self.drive(start=None, more=[plan(t, 29.0) for t in range(1000, 3000, 50)]), not_from_start),
      "and they add nothing to a whole drive": (self.drive(more=[plan(1020, 20.0), plan(1950, 24.5)]), whole),
    }
    for name, (msgs, expected) in cases.items():
      with self.subTest(case=name):
        self.assertEqual(worker.camera_history(msgs), expected)
    # one rule, the same for a build that made the recording and for one that did not: it is given the recording alone
    self.assertEqual(worker.camera_history.__code__.co_varnames[:worker.camera_history.__code__.co_argcount], ("msgs",))

  def test_only_the_planner_is_given_the_cars_messages(self):
    made = lambda name: types.SimpleNamespace(pubs=["modelV2"], subs=[], config_callback=None, init_callback=None, timeout=1)  # noqa: E731
    for feed, services, expected in ((True, ["can"], ["modelV2", "can"]), (False, ["can"], ["modelV2"])):
      replay = worker.Replay.__new__(worker.Replay)
      for name, value in {"pr": types.SimpleNamespace(get_process_config=made), "services": services, "job": {}, "camera_feed": feed}.items():
        setattr(replay, name, value)
      self.assertEqual(replay.config("plannerd").pubs, expected)
      self.assertEqual(replay.config("controlsd").pubs, ["modelV2"])


class TestWhatWasMeasuredAndWhen(unittest.TestCase):
  """A safety metric rests on what was measured, by a message that is valid, when it was: not on a message that
  is not valid, not on the one sample a step happens to hold, and not on values held past the end of what was
  recorded."""

  @staticmethod
  def rolling(arrays):
    """A build that asks for +0.29 m/s2 for half a second once the recorded truck stands."""
    cand = copy(arrays)
    t = cand["out/carControl/t"]
    request(cand, np.where((t >= 13.5 - 1e-9) & (t <= 14.0 + 1e-9), 0.29, cand["out/carControl/accel"]))
    return cand

  def test_a_radar_message_that_is_not_valid_measures_no_gap(self):
    """The radar's message at the step the truck comes to rest is not valid and says 4.05 m where the vehicle is
    3.05 m ahead. Taken for the gap, it left a metre that is not there, and a build that rolls on was passed."""
    not_valid = "the recording's radar message at the step the truck came to rest is not valid: the gap it stopped at is not known (stop_gap_m names it)"
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    for kind in ("red_light", "stopped_lead"):
      with self.subTest(kind=kind):
        sc = scenario(kind, t, recorded_commit="a" * 40)
        rest = int(metrics.Scene(Signals(clean), sc).rest or 0)
        self.assertTrue(13.1 < rest / HZ < 13.25)

        def marked(at, said=None, valid=0.0, base=clean):
          out = copy(base)
          for prefix in ("log", "out"):
            if said is not None:
              out[f"{prefix}/radarState/lead0.dRel"][at + 1] = said  # (one sample of pre-roll)
            out[f"{prefix}/radarState/msgValid"][at + 1] = valid
          return out
        # controls: the recording as it is passes against itself, and its gap is the radar's at rest
        self.assertEqual(set(in_every_mode(sc, clean, clean).values()), {"PASS"})
        gap = float(metrics.Scene(Signals(clean), sc).gap or 0.0)
        self.assertEqual(round(gap, 1), 3.1)  # (the last of its speed is still to go)
        found = in_every_mode(sc, clean, self.rolling(clean))
        # the message at rest not valid: no gap is taken from it, in any mode, whatever the builds do
        bad = marked(rest, said=4.05)
        scene = metrics.Scene(Signals(bad), sc)
        self.assertEqual((scene.gap, scene.problems), (None, [not_valid]))
        for cand in (bad, self.rolling(bad)):
          self.assertEqual(set(in_every_mode(sc, bad, cand).values()), {"INVALID"})
        # and not valid with the right range in it is as little a measurement
        self.assertEqual(metrics.Scene(Signals(marked(rest)), sc).problems, [not_valid])
        # the gap the manifest names stands in for it, and the build is judged as with the radar's own
        named = {**sc, "stop_gap_m": gap}
        self.assertEqual(metrics.Scene(Signals(bad), named).problems, [])
        self.assertEqual(in_every_mode(named, bad, self.rolling(bad)), found)
        # a message that is not valid away from the rest takes nothing from the gap at rest
        elsewhere = marked(rest - 40, said=9.0)
        self.assertEqual(round(float(metrics.Scene(Signals(elsewhere), sc).gap or 0.0), 6), round(gap, 6))
        self.assertEqual(in_every_mode(sc, elsewhere, self.rolling(elsewhere)), found)
        # and a valid message that says 4.05 is the radar's measurement, as before
        self.assertEqual(round(float(metrics.Scene(Signals(marked(rest, said=4.05, valid=1.0)), sc).gap or 0.0), 2), 4.05)
    # behind a vehicle the breach is found with the radar valid and was hidden without it
    sc = scenario("stopped_lead", t, recorded_commit="a" * 40)
    self.assertEqual(set(in_every_mode(sc, clean, self.rolling(clean)).values()), {"FAIL"})

  def test_a_vehicle_is_ahead_where_a_valid_message_says_so(self):
    t, arrays = lead_stop()
    grid = metrics.make_grid(float(t[1]), float(t[-1]))
    self.assertTrue(metrics.lead_seen(Signals(arrays), grid, "log").all())
    for prefix in ("log", "out"):
      off = copy(arrays)
      off[f"{prefix}/radarState/msgValid"][500:520] = 0.0
      seen = metrics.lead_seen(Signals(off), grid, prefix)
      self.assertEqual((int((~seen).sum()), bool(seen[:490].all()), bool(seen[530:].all())), (20, True, True))
    # the range of a vehicle is compared where both builds have one in a valid message, and a build whose
    # message is not valid there is not agreed with
    off = copy(arrays)
    off["out/radarState/msgValid"][500:520] = 0.0
    sc = scenario("stopped_lead", t, recorded_commit="a" * 40)
    self.assertGreater(metric(evaluate(sc, arrays, off), "lead_mismatch_share")["delta"], 0.0)
    self.assertEqual(metric(evaluate(sc, arrays, arrays), "lead_mismatch_share")["delta"], 0.0)

  def pressed_between_steps(self, speed=0.31, pressed=1.0, before_ns=9_000_000, hold=True):
    """A stop in which the car reports the brake at `speed` between two steps, before the step it is at rest at."""
    t, arrays = stop()
    sc = scenario("red_light", t, recorded_commit="a" * 40)
    scene = metrics.Scene(Signals(arrays), sc)
    rest = int(scene.rest or 0)
    out, i = copy(arrays), rest + 1  # (one sample of pre-roll)
    for key in [k for k in out if k.startswith("log/carState/")]:
      out[key] = np.insert(out[key], i, out[key][i - 1])
    out["log/carState/t"][i] = (int(metrics.ns(scene.grid[rest])) - before_ns) / 1e9
    out["log/carState/vEgo"][i] = speed
    out["log/carState/brakePressed"][i] = pressed
    out["log/carState/vEgo"][i + 1] = 0.29
    if hold:
      out["log/carState/brakePressed"][i + 1:] = 1.0
    return sc, out, rest

  def test_a_press_between_two_steps_while_the_truck_moves_is_the_driver(self):
    """The car says the brake is pressed at 0.31 m/s nine milliseconds before a step, and 0.29 m/s at the step. No
    step holds a pressed brake on a moving truck, and the driver stopping it went unseen."""
    sc, arrays, rest = self.pressed_between_steps()
    self.assertEqual((rest, round(float(arrays["log/carState/t"][rest + 1]), 3)), (1486, 14.851))
    scene = metrics.Scene(Signals(arrays), sc)
    self.assertEqual((scene.rest, scene.takeover, scene.problems), (rest, rest, []))
    result = evaluate(sc, arrays, arrays)
    self.assertEqual(result["recorded"]["driver_braked"], 1.0)
    without = evaluate(sc, *[stop()[1]] * 2)
    self.assertEqual(without["recorded"]["driver_braked"], 0.0)
    cases = {
      "a nanosecond after the step before": ({"before_ns": 9_999_999}, True),
      "a nanosecond before the step": ({"before_ns": 1}, True),
      "at the speed the truck is at rest below": ({"speed": 0.3}, True),
      "just below it": ({"speed": 0.2999}, False),
      "the brake not pressed in that sample": ({"pressed": 0.0, "hold": False}, False),
      "pressed only in that sample": ({"hold": False}, True),
    }
    for name, (how, takes_over) in cases.items():
      with self.subTest(case=name):
        sc, arrays, rest = self.pressed_between_steps(**how)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((scene.rest, scene.takeover), (rest, rest if takes_over else None))
        self.assertEqual(evaluate(sc, arrays, arrays)["recorded"]["driver_braked"], float(takes_over))
    # the same in every mode: what the recording shows of the driver does not depend on how a build is judged
    sc, arrays, rest = self.pressed_between_steps()
    self.assertEqual(len(set(in_every_mode(sc, arrays, arrays).values())), 1)

  def test_samples_outside_the_window_are_no_press_in_it(self):
    t, arrays = stop()
    sc = {**scenario("red_light", t), "window": [5.0, 10.0]}
    presses = lambda out: metrics.Scene(Signals(out), sc).presses_ns  # noqa: E731
    self.assertEqual(presses(arrays), [])
    for at, press in ((4.999, []), (5.000000001, [(5_000_000_001, 5_010_000_000)]), (7.123, [(7_123_000_000, 7_130_000_000)]),
                      (9.999999999, [(9_999_999_999, 10_000_000_000)]), (10.000000001, [])):
      self.assertEqual(presses(with_sample(arrays, "log/carState", at, brakePressed=1.0)), press)
    self.assertEqual(metrics.Scene(Signals({}), sc).presses_ns, [])

  def test_a_window_lies_inside_what_was_recorded(self):
    """A recording that ends 200 ms before a window of a green light does: every series is within its slack of
    the end, the last values are held, and the window was judged."""
    sc = {"id": "one", "kind": "green_light", "window": [0, 5]}
    covers = lambda first, last: run.recording_covers({"recorded_ns": [first, last]}, sc)  # noqa: E731
    self.assertEqual(covers(0, 5_000_000_000), [])
    self.assertEqual(covers(-1, 5_000_000_001), [])
    self.assertEqual(covers(0, 4_800_000_000), ["the recording ends 0.200 s before the window does: nothing of the window after that was recorded"])
    self.assertEqual(len(covers(0, 4_999_999_999)), 1)
    self.assertEqual(covers(1, 5_000_000_000), ["the recording begins 0.000 s after the window does"])
    self.assertEqual(len(covers(200_000_000, 4_800_000_000)), 2)
    for said in ({}, {"recorded_ns": None}, {"recorded_ns": [0]}, {"recorded_ns": [0.0, 5e9]}, {"recorded_ns": [True, 6_000_000_000]},
                 {"recorded_ns": [6_000_000_000, 0]}, {"recorded_ns": "0-5"}, {"recorded_ns": [0, 1, 2]}):
      with self.subTest(said=said):
        self.assertEqual(run.recording_covers(said, sc), [run.NO_EXTENT])
        self.assertIsNone(run.recorded_extent(said))
    # a window given in seconds is its nanoseconds
    self.assertEqual(run.recording_covers({"recorded_ns": [1_001_000_000, 2_001_000_000]}, {"window": [1.001, 2.001]}), [])
    # and it is not judged, in any mode, with builds that are the same
    t, arrays = drive()
    green = scenario("green_light", t, recorded_commit="a" * 40)
    self.assertEqual(set(in_every_mode(green, arrays, arrays).values()), {"PASS"})
    for role in ("baseline", "candidate"):
      short = {role: run.recording_covers({"recorded_ns": [0, int(round((float(green["window"][1]) - 0.2) * 1e9))]}, green)}
      self.assertEqual(set(in_every_mode(green, arrays, arrays, uncovered=short).values()), {"INVALID"})
      said = evaluate(green, arrays, arrays, uncovered=short)["invalid"]
      self.assertEqual(said, [f"{role}: the window is not all recorded: the recording ends 0.200 s before the window does: nothing of the window "
                              + "after that was recorded"])
    whole = {"baseline": run.recording_covers({"recorded_ns": [0, 10**12]}, green), "candidate": []}
    self.assertEqual(set(in_every_mode(green, arrays, arrays, uncovered=whole).values()), {"PASS"})


class TestARunHoldsTheWindowAgainstTheRecording(RunnerCase):
  """Through the runner, with a worker that says what its recording holds: a result that does not cover its
  window is not judged, fresh or kept."""
  TREES = ()

  def setUp(self):
    super().setUp()
    for name in ("same", "same2"):  # builds whose results can be kept: checkouts, with nothing uncommitted
      make_checkout(self.root / name, **{".gitignore": "__pycache__/\n"})
      self.make_tree(self.root / name)
      git(self.root / name, "add", "-A")
      git(self.root / name, "commit", "-q", "-m", "environment")

  def test_a_recording_that_ends_before_the_window_is_not_judged(self):
    for extra in ((), ("--strict",)):
      shutil.rmtree(self.root / "out", ignore_errors=True)
      code, data = self.gate("same2", *extra, ids=("one",))
      self.assertEqual((code, data["results"][0]["verdict"]), (0, "PASS"))
      shutil.rmtree(self.root / "out", ignore_errors=True)
      code, data = self.gate("same2", *extra, ids=("one",), fake="to-the-end:*")
      self.assertEqual((code, data["results"][0]["verdict"]), (0, "PASS"))
      for mode, why in (("short", "the recording ends 0.200 s before the window does"), ("one-ns-short", "the recording ends 0.000 s before the window does"),
                        ("late", "the recording begins 0.000 s after the window does"), ("no-extent", run.NO_EXTENT)):
        for tree in ("*", "same2"):  # both builds' replays, or one of them
          with self.subTest(extra=extra, mode=mode, tree=tree):
            shutil.rmtree(self.root / "out", ignore_errors=True)
            code, data = self.gate("same2", *extra, ids=("one",), fake=f"{mode}:{tree}")
            result = data["results"][0]
            self.assertEqual((code, result["verdict"]), (2, "INVALID"))
            self.assertTrue(any(why in said for said in result["invalid"]), result["invalid"])

  def test_a_kept_result_is_held_to_it_too(self):
    # kept as short: taken again, and still not judged
    code, data = self.gate("same2", "--reuse", ids=("one",), fake="short:*")
    self.assertEqual((code, data["results"][0]["verdict"], data["run"]["reused"]), (2, "INVALID", 0))
    code, data = self.gate("same2", "--reuse", ids=("one",), fake="short:*")
    self.assertEqual((code, data["results"][0]["verdict"], data["run"]["reused"]), (2, "INVALID", 2))
    # a kept result that does not say what its recording holds (an earlier gate's, or one changed by hand) is
    # replayed again and never taken as covering its window
    shutil.rmtree(self.root / "out", ignore_errors=True)
    code, data = self.gate("same2", "--reuse", ids=("one",))
    self.assertEqual((code, data["results"][0]["verdict"], data["run"]["reused"]), (0, "PASS", 0))
    started = len(self.started())
    for shape in (None, "all of it", [0, 1.5], [10**10, 0]):
      for path in sorted((self.root / "out" / "work").rglob("meta.json")):
        meta = json.loads(path.read_text())
        meta.pop("recorded_ns", None)
        path.write_text(json.dumps(meta if shape is None else {**meta, "recorded_ns": shape}))
      code, data = self.gate("same2", "--reuse", ids=("one",))
      self.assertEqual((code, data["results"][0]["verdict"], data["run"]["reused"]), (0, "PASS", 0))
      started += 2
      self.assertEqual(len(self.started()), started)
    code, data = self.gate("same2", "--reuse", ids=("one",))
    self.assertEqual((data["results"][0]["verdict"], data["run"]["reused"], len(self.started())), ("PASS", 2, started))


class TestASourceInItsOwnOrder(unittest.TestCase):
  """A recording holds its sources interleaved and is merged by time. One source's own messages are in the order
  it sent them: where they are not, sorting them would make a series nobody published."""

  @staticmethod
  def loaded(*segments, window=(None, None)):
    from openpilot.tools.lib.logreader import LogReader
    held = {f"segment-{n}": list(msgs) for n, msgs in enumerate(segments)}
    extent: list = []
    with mock.patch.object(worker, "read_segment", lambda segment: (segment.encode(), "digest")), \
         mock.patch.object(LogReader, "from_bytes", staticmethod(lambda data: held[data.decode()]), create=True):
      msgs, _ = worker.load_messages(list(held), *window, None, extent)
    return [(m.which(), m.logMonoTime) for m in msgs], extent

  @staticmethod
  def m(which, t):
    return types.SimpleNamespace(logMonoTime=t, which=lambda: which)

  def test_sources_interleave_and_each_keeps_its_order(self):
    m = self.m
    # as recordings are: a message of one source after a later one of another, across segments too
    msgs, extent = self.loaded([m("carState", 30), m("can", 10), m("carState", 40), m("can", 20)], [m("can", 35), m("carState", 50), m("modelV2", 5)])
    self.assertEqual(msgs, [("modelV2", 5), ("can", 10), ("can", 20), ("carState", 30), ("can", 35), ("carState", 40), ("carState", 50)])
    self.assertEqual(extent, [5, 50])
    # two messages of one source at one time are in the order they were read
    self.assertEqual(self.loaded([m("can", 10), m("can", 10), m("can", 11)])[0], [("can", 10), ("can", 10), ("can", 11)])
    # what the recording holds is said of all of it, whatever part the replay takes
    msgs, extent = self.loaded([m("can", t) for t in range(0, 3_000_000_001, 500_000_000)], window=(1.0, 2.0))
    self.assertEqual(([t for _, t in msgs], extent), ([1_000_000_000, 1_500_000_000, 2_000_000_000], [0, 3_000_000_000]))

  def test_a_source_that_goes_back_in_time_is_refused(self):
    m = self.m
    cases = {
      "within a segment": ([m("carState", 30), m("carState", 20), m("can", 25)],),
      "by a nanosecond": ([m("can", 10), m("carState", 30), m("carState", 29)],),
      "across segments": ([m("carState", 30), m("can", 10)], [m("carState", 29)]),
      "after it caught up again": ([m("carState", 30), m("carState", 40), m("carState", 35), m("carState", 50)],),
      "segments given in the wrong order": ([m("carState", 100), m("carState", 110)], [m("carState", 10), m("carState", 20)]),
    }
    for name, segments in cases.items():
      with self.subTest(case=name), self.assertRaises(RuntimeError) as refused:
        self.loaded(*segments)
      self.assertEqual(str(refused.exception), worker.OUT_OF_ORDER.format(whose="the recording's", which="carState", count=2 if "wrong order" in name else 1))
    with self.assertRaises(RuntimeError) as refused:  # also outside the range replayed: the recording is not what the car said
      self.loaded([m("can", 0), m("carState", 30), m("carState", 20), m("can", 3_000_000_000)], window=(1.0, 2.0))
    self.assertIn("carState", str(refused.exception))

  def test_what_is_extracted_is_in_the_order_it_was_published(self):
    """Through the worker's own extraction, of a recording and of a replay's outputs."""
    wire = worker.WireDecoder(None, None)

    def state(t_ms, speed):
      return message("carState", t_ms, vEgo=speed)
    for prefix in ("log", "out"):
      arrays = worker.extract([state(10, 1.0), state(20, 2.0), state(20, 3.0), state(30, 4.0)], prefix, wire)
      self.assertEqual(arrays[f"{prefix}/carState/t"].tolist(), [0.01, 0.02, 0.02, 0.03])
      self.assertEqual(arrays[f"{prefix}/carState/vEgo"].tolist(), [1.0, 2.0, 3.0, 4.0])
      # two sources interleaved are two series, each in its order
      both = worker.extract([state(30, 1.0), message("carControl", 10), state(40, 2.0), message("carControl", 20)], prefix, wire)
      self.assertEqual((both[f"{prefix}/carState/t"].tolist(), both[f"{prefix}/carControl/t"].tolist()), ([0.03, 0.04], [0.01, 0.02]))
      whose = "the recording's" if prefix == "log" else "the replay's"
      with self.assertRaises(RuntimeError) as refused:
        worker.extract([state(10, 1.0), state(30, 3.0), state(20, 2.0)], prefix, wire)
      self.assertEqual(str(refused.exception), worker.OUT_OF_ORDER.format(whose=whose, which="carState", count=1))
      # the frames a build sends are one source, looked at before they are taken apart into signals: a message
      # of them that goes back in time is refused as that, whatever its signals would look like one by one
      sent = lambda t_ms: types.SimpleNamespace(logMonoTime=t_ms * MS, valid=True, which=lambda: "sendcan", sendcan=[])  # noqa: E731
      self.assertEqual(worker.extract([sent(10), state(5, 1.0), sent(20), sent(20)], prefix, wire)[f"{prefix}/carState/t"].tolist(), [0.005])
      with self.assertRaises(RuntimeError) as refused:
        worker.extract([sent(10), sent(30), state(40, 1.0), sent(20)], prefix, wire)
      self.assertEqual(str(refused.exception), worker.OUT_OF_ORDER.format(whose=whose, which="sendcan", count=1))
    series = worker.Series("out/wire")
    for t, value in ((2.0, 1.0), (1.0, 2.0)):
      series.add("accel", t, [value])
    with self.assertRaisesRegex(RuntimeError, "out/wire/accel goes back in time"):
      series.arrays({"accel": ["cmd"]})


def with_sample(arrays, source, at, **values):
  """The arrays with one more sample of a source at a time of its own, as the sample before it but for `values`."""
  out = copy(arrays)
  i = int(np.searchsorted(out[f"{source}/t"], at))
  for key in [k for k in out if k.startswith(source + "/")]:
    out[key] = np.insert(out[key], i, out[key][max(i - 1, 0)])
  out[f"{source}/t"][i] = at
  for name, value in values.items():
    out[f"{source}/{name}"][i] = value
  return out


class TestTheSourcesOwnTimes(unittest.TestCase):
  """A step of the comparison holds the last sample before it. What happened when, and for how long, is said by
  the sources' own samples at their own times: the moment of rest, the message in force then, how long a press
  lasted and the request was back, a press after the last step, and whether two builds read one recording."""
  NOT_VALID = "the recording's radar message at the step the truck came to rest is not valid: the gap it stopped at is not known (stop_gap_m names it)"

  def test_the_gap_is_the_radars_when_the_car_came_to_rest(self):
    """The car is first at rest 3 ms before a step. The radar message in force then is not valid; a valid one
    2 ms later says 4.05 m and is what the step holds."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit="a" * 40)
    scene = metrics.Scene(Signals(clean), sc)
    rest, at = int(scene.rest or 0), int(metrics.ns(scene.grid[int(scene.rest or 0)]))
    self.assertEqual((round(at / 1e9, 2), scene.rest_ns), (13.17, at))
    true_gap = float(scene.gap or 0.0)

    def recording(came_to_rest, radar):
      """came_to_rest: ns before the step at which the car first says it is at rest. radar: (ns before the step, range, valid) of each message."""
      out = with_sample(clean, "log/carState", (at - came_to_rest) / 1e9, vEgo=0.29) if came_to_rest else copy(clean)
      for prefix in ("log", "out"):
        key = f"{prefix}/radarState"
        out[f"{key}/t"][np.isclose(out[f"{key}/t"], at / 1e9)] = (at + 4_000_000) / 1e9  # the radar does not speak at the step itself
        for before, said, valid in radar:
          out = with_sample(out, key, (at - before) / 1e9, **{"lead0.dRel": said, "msgValid": valid})
      return out
    ms = 1_000_000
    cases = {
      "in force at rest not valid, a valid one before the step": (3 * ms, [(3 * ms, 3.05, 0.0), (1 * ms, 4.05, 1.0)], None),
      "the same a nanosecond apart": (3 * ms, [(3 * ms, 3.05, 0.0), (3 * ms - 1, 4.05, 1.0)], None),
      "the valid one is in force at rest": (3 * ms, [(3 * ms, 4.05, 1.0)], 4.05),
      "valid at rest, another range after it": (3 * ms, [(3 * ms, 3.05, 1.0), (1 * ms, 4.05, 1.0)], 3.05),
      "valid at rest, not valid after it": (3 * ms, [(3 * ms, 3.05, 1.0), (1 * ms, 4.05, 0.0)], 3.05),
      "not valid a nanosecond before rest, valid at it": (3 * ms, [(3 * ms + 1, 9.0, 0.0), (3 * ms, 3.05, 1.0)], 3.05),
      "valid a nanosecond before rest, not valid at it": (3 * ms, [(3 * ms + 1, 3.05, 1.0), (3 * ms, 9.0, 0.0)], None),
      "rest at the step, not valid just before it": (0, [(1, 4.05, 0.0)], None),
      "rest at the step, valid just before it": (0, [(1, 4.05, 1.0)], 4.05),
    }
    for name, (came_to_rest, radar, gap) in cases.items():
      with self.subTest(case=name):
        arrays = recording(came_to_rest, radar)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((scene.rest, scene.rest_ns), (rest, at - came_to_rest))
        self.assertEqual((scene.gap, scene.problems), (gap, [] if gap is not None else [self.NOT_VALID]))
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"} if gap is not None else {"INVALID"})
    # the build that rolls on is found with the gap that was measured, and not judged on the one that was not
    rolling = TestWhatWasMeasuredAndWhen.rolling
    hidden = recording(*cases["in force at rest not valid, a valid one before the step"][:2])
    self.assertEqual(set(in_every_mode(sc, hidden, rolling(hidden)).values()), {"INVALID"})
    self.assertEqual(set(in_every_mode({**sc, "stop_gap_m": true_gap}, hidden, rolling(hidden)).values()), {"FAIL"})
    self.assertEqual(set(in_every_mode(sc, clean, rolling(clean)).values()), {"FAIL"})

  def pressed(self, first=None, last=None):
    """A stop with the brake pressed in the car's samples from 6.01 s on and not at 7.01 s: a hundred steps. first: an
    earlier sample with it pressed. last: an earlier one with it let go."""
    t, arrays = lead_stop(decel=1.0, speed=15.0, gap=6.0)
    at = arrays["log/carState/t"]
    arrays["log/carState/brakePressed"] = ((at >= 6.005) & (at < 7.005)).astype(float)
    for prefix in ("log", "out"):
      for source, column in (("carControl", "longActive"), ("wire/accel", "enable")):
        off = (arrays[f"{prefix}/{source}/t"] >= 6.005) & (arrays[f"{prefix}/{source}/t"] < 7.005)
        arrays[f"{prefix}/{source}/{column}"] = (~off).astype(float)
    if first is not None:
      arrays = with_sample(arrays, "log/carState", first, brakePressed=1.0)
    if last is not None:
      arrays = with_sample(arrays, "log/carState", last, brakePressed=0.0)
    return scenario("stopped_lead", t, recorded_commit="a" * 40), arrays

  def test_a_press_lasts_as_long_as_the_car_says(self):
    cases = {
      "6.01 to 7.01, as the steps have it": (None, None, False),
      "6.001 to 7.005": (6.001, 7.005, True),
      "6.009 to 7.001": (6.009, 7.001, False),
      "a nanosecond more than a second": (6.009999999, None, True),
      "6.005 to 7.005": (6.005, 7.005, False),
      "6.005 to a nanosecond after 7.005": (6.005, 7.005000001, True),
      "let go a nanosecond early": (None, 7.009999999, False),
    }
    for name, (first, last, long) in cases.items():
      with self.subTest(case=name):
        sc, arrays = self.pressed(first, last)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual(int(scene.brake.sum()), 100)  # the steps say a second every time
        self.assertEqual((scene.takeover, scene.problems), (601 if long else None, []))
        # and named: the same rule by the same times
        named = metrics.Scene(Signals(arrays), {**sc, "takeover_t": 6.5})
        self.assertEqual((named.takeover, len(named.problems)), (650, 0) if long else (None, 1))
        if not long:
          self.assertIn("after which the system resumed", named.problems[0])
        self.assertEqual(set(in_every_mode({**sc, "takeover_t": 6.5}, arrays, arrays).values()), {"PASS"} if long else {"INVALID"})

  def test_the_request_is_back_for_as_long_as_the_frames_say(self):
    t, base = lead_stop(decel=1.8, speed=15.0, gap=6.0)
    sc = scenario("stopped_lead", t, recorded_commit="a" * 40)
    scene = metrics.Scene(Signals(base), sc)
    rest, at = int(scene.rest or 0), int(metrics.ns(scene.grid[int(scene.rest or 0)]))
    index = np.arange(len(t)) - 1  # (one sample of pre-roll)
    press = (index >= rest - 80) & (index < rest - 50)
    base["log/carState/brakePressed"] = press.astype(float)
    for prefix in ("log", "out"):
      base[f"{prefix}/carControl/longActive"] = (~press).astype(float)
      base[f"{prefix}/wire/accel/enable"] = (~press).astype(float)
    back = at - 500_000_000  # the first frame in force again, on a step
    cases = {
      "half a second to the step it rests at": ({}, True),
      "the car is at rest a nanosecond before the step": ({"rest": 1}, False),
      "the car is at rest 5 ms before the step": ({"rest": 5_000_000}, False),
      # (a frame in force while the brake is still pressed is not the system back after the press)
      "and a frame said in force 5 ms before the press ended": ({"rest": 5_000_000, "on": 5_000_000}, False),
      "back 5 ms before its step": ({"on": 5_000_000}, True),
    }
    for name, (how, blip) in cases.items():
      with self.subTest(case=name):
        arrays = copy(base)
        if "rest" in how:
          arrays = with_sample(arrays, "log/carState", (at - how["rest"]) / 1e9, vEgo=0.29)
        if "on" in how:
          arrays = with_sample(arrays, "log/wire/accel", (back - how["on"]) / 1e9, enable=1.0)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((scene.rest, int(scene.logged_on[rest - 50:rest].sum())), (rest, 50))  # the steps say half a second every time
        self.assertEqual(scene.takeover, None if blip else rest - 80)

  def test_a_press_after_the_last_step_is_in_the_window(self):
    t, arrays = drive()
    for end, at, counted in ((9.995, 9.993, True), (9.995, 9.995, True), (9.995, 9.995000001, False), (9.992, 9.993, False), (9.99, 9.989999999, True),
                             (9.99, 9.990000001, False), (9.999999999, 9.999999999, True)):
      with self.subTest(end=end, at=at):
        sc = {**scenario("green_light", t, recorded_commit="a" * 40), "window": [float(t[1]), end]}
        pressed = with_sample(arrays, "log/carState", at, brakePressed=1.0)
        scene = metrics.Scene(Signals(pressed), sc)
        self.assertEqual(round(float(scene.grid[-1]), 2), 9.99)
        self.assertEqual(scene.takeover, len(scene.grid) - 1 if counted else None)
        self.assertEqual(evaluate(sc, pressed, pressed)["recorded"]["driver_braked"], float(counted))
        self.assertIsNone(metrics.Scene(Signals(arrays), sc).takeover)

  def test_two_builds_read_one_recording_sample_for_sample(self):
    t, arrays = lead_stop()
    sc = scenario("stopped_lead", t, recorded_commit="a" * 40)
    self.assertEqual(metrics.same_recording(Signals(arrays), Signals(copy(arrays)), sc), [])
    self.assertEqual(set(in_every_mode(sc, arrays, copy(arrays)).values()), {"PASS"})
    times = lambda name: [f"the two builds have the messages of log/{name} of the recording at different times, or not the same ones"]  # noqa: E731
    reads = lambda name, column: [f"the two builds read log/{name}/{column} of the recording differently"]  # noqa: E731

    def without_valid(name, at=700):
      out = copy(arrays)
      out[f"log/{name}/msgValid"][at] = 0.0
      return out

    def moved(name, by_ns, at=700):
      out = copy(arrays)
      out[f"log/{name}/t"][at] = (int(metrics.ns(out[f"log/{name}/t"][at])) + by_ns) / 1e9
      return out
    press = with_sample(arrays, "log/carState", 9.993, brakePressed=1.0)
    cases = {
      "a press between two steps that one build's recording lacks": (press, arrays, times("carState")),
      "the same the other way round": (arrays, press, times("carState")),
      "a radar message not valid in one": (arrays, without_valid("radarState"), reads("radarState", "msgValid")),
      "a car state message not valid in one": (without_valid("carState"), arrays, reads("carState", "msgValid")),
      "a model message not valid in one": (arrays, without_valid("modelV2"), reads("modelV2", "msgValid")),
      "a frame of the request not valid in one": (arrays, without_valid("wire/accel"), reads("wire/accel", "msgValid")),
      "a message a nanosecond later in one": (arrays, moved("radarState", 1), times("radarState")),
      "a message a nanosecond earlier in one": (moved("carState", -1), arrays, times("carState")),
      "a speed between two steps that differs": (with_sample(arrays, "log/carState", 9.993, vEgo=0.0), with_sample(arrays, "log/carState", 9.993),
                                                 reads("carState", "vEgo")),
    }
    for name, (base, cand, said) in cases.items():
      with self.subTest(case=name):
        self.assertIn(said[0], metrics.same_recording(Signals(base), Signals(cand), sc))
        self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"INVALID"})
    # what lies outside the window is no part of what was read for it
    w0, w1 = (float(x) for x in sc["window"])
    for at in (w0 - 5.0, w1 + 0.001):
      outside = with_sample(arrays, "log/carState", at, brakePressed=1.0, vEgo=99.0)
      if at < w0:  # (and not the last before the window, which a step holds)
        outside = with_sample(outside, "log/carState", at + 0.001)
      self.assertEqual(metrics.same_recording(Signals(arrays), Signals(outside), {**sc, "window": [w0 + 1.0, w1]}), [])


class TestEventsBeforeSteps(unittest.TestCase):
  """When the truck came to rest, each press of the brake, each braking a build asked for and how long they lasted
  are established on the sources' own samples and only then put on the steps of the comparison. Each case here
  is one the steps alone get wrong, with the cases around it that they get right."""
  NO_GAP = "the recording's radar message at the step the truck came to rest is not valid: the gap it stopped at is not known (stop_gap_m names it)"
  NOT_KNOWN = ("the recording's radar message at the moment the truck came to rest is not valid: whether a vehicle was ahead is not known from it "
               + "(stop_gap_m names the gap)")
  NO_END_GAP = ("the recording's radar gives no valid range to a vehicle ahead at the moment the window ends: the gap what is judged of a stop "
                + "behind a vehicle ends with is not known")
  A = "a" * 40

  def test_a_rest_after_the_last_step_is_a_rest_of_the_window(self):
    """The car is first at rest at 13.167 s and the radar message in force then is not valid. A window that ends at
    13.169 s has its last step at 13.16 s: no step is at rest, and the stop went unseen with its gap.

    (A window that ends a nanosecond before the rest has no rest in it and is judged by the radar to its end. The
    message in force there is the one that is not valid, so the gap what is judged ends with is not known either:
    that used to pass, on the ranges before it.)"""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    recorded = with_sample(clean, "log/carState", 13.167, vEgo=0.29)
    blind = recorded
    for prefix in ("log", "out"):
      blind = with_sample(blind, f"{prefix}/radarState", 13.166, msgValid=0.0)
    for end, steps, rests in ((13.166999999, 1317, False), (13.167, 1317, True), (13.169, 1317, True), (13.169999999, 1317, True), (13.17, 1318, True),
                              (13.18, 1319, True)):
      with self.subTest(end=end):
        sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, end]}
        scene = metrics.Scene(Signals(blind), sc)
        self.assertEqual((len(scene.grid), scene.rest_ns), (steps, 13_167_000_000 if rests else None))
        self.assertEqual(scene.rest, min(1317, steps - 1) if rests else None)
        self.assertEqual(scene.problems, [self.NO_GAP] if rests else [self.NO_END_GAP])
        self.assertEqual(set(in_every_mode(sc, blind, blind).values()), {"INVALID"})
        # with the radar valid at that moment the stop is one of the window all the same, and its gap is read
        scene = metrics.Scene(Signals(recorded), sc)
        self.assertEqual((scene.rest_ns, scene.problems), (13_167_000_000 if rests else None, []))
        self.assertEqual(scene.gap is not None, rests)
        self.assertEqual(set(in_every_mode(sc, recorded, recorded).values()), {"PASS"})

  def test_a_radar_message_that_is_not_valid_does_not_show_the_road_open(self):
    """A stop at a light with no vehicle shown throughout. The radar's message at rest is not valid: that it shows
    none is not a measurement of an open road."""
    t, clean = stop()
    sc = scenario("red_light", t, recorded_commit=self.A)
    scene = metrics.Scene(Signals(clean), sc)
    rest, at = int(scene.rest or 0), int(scene.rest_ns or 0)
    self.assertEqual((scene.gap, scene.problems, set(in_every_mode(sc, clean, clean).values())), (None, [], {"PASS"}))

    def recording(came_to_rest=0, radar=()):
      out = with_sample(clean, "log/carState", (at - came_to_rest) / 1e9, vEgo=0.29) if came_to_rest else copy(clean)
      for prefix in ("log", "out"):
        for before, valid in radar:
          if before % 10_000_000 == 0 and (before < 0 or not came_to_rest):  # (one of the radar's own 10 ms messages)
            out[f"{prefix}/radarState/msgValid"][np.isclose(out[f"{prefix}/radarState/t"], (at - before) / 1e9)] = valid
          else:
            out = with_sample(out, f"{prefix}/radarState", (at - before) / 1e9, msgValid=valid)
      return out
    ms = 1_000_000
    cases = {
      "not valid at rest": ((0, [(0, 0.0)]), False),
      "not valid a step before, valid at rest": ((0, [(10 * ms, 0.0)]), True),
      "not valid a step after rest": ((0, [(-10 * ms, 0.0)]), True),
      "rest between two steps, the message in force then not valid": ((3 * ms, [(3 * ms, 0.0), (1 * ms, 1.0)]), False),
      "rest between two steps, a message not valid after it": ((3 * ms, [(3 * ms, 1.0), (1 * ms, 0.0)]), True),
      "rest between two steps, not valid a nanosecond before": ((3 * ms, [(3 * ms + 1, 0.0), (3 * ms, 1.0)]), True),
    }
    cases["not valid a nanosecond before rest, valid at it"] = ((0, [(1, 0.0)]), True)
    for name, ((came_to_rest, radar), known) in cases.items():
      with self.subTest(case=name):
        arrays = recording(came_to_rest, radar)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((scene.rest, scene.rest_ns, scene.gap), (rest, at - came_to_rest, None))
        self.assertEqual(scene.problems, [] if known else [self.NOT_KNOWN])
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"} if known else {"INVALID"})
        # a gap the manifest gives does not rest on the radar
        self.assertEqual(metrics.Scene(Signals(arrays), {**sc, "stop_gap_m": 4.0}).problems, [])

  def taps(self, clean, *spans, between=(), enabled=True):
    """The brake pressed over each span of the car's 10 ms samples. between: (time, pressed) of samples of the car
    between them. enabled: the recorded request stays in force while it is pressed."""
    out = copy(clean)
    for first, last in spans:
      off = [(p, source, column, 0.0) for p in ("log", "out") for source, column in (("wire/accel", "enable"), ("carControl", "longActive")) if not enabled]
      for prefix, source, column, value in (("log", "carState", "brakePressed", 1.0), *off):
        at = out[f"{prefix}/{source}/t"]
        out[f"{prefix}/{source}/{column}"][(at >= first - 1e-9) & (at < last - 1e-9)] = value
    for at, pressed in between:
      out = with_sample(out, "log/carState", at, brakePressed=pressed)
    return out

  def test_two_presses_a_step_cannot_tell_apart_are_two(self):
    """The brake is tapped from 6.000 to 6.605 s and again from 6.609 to 7.200 s, the system in force throughout
    and to rest. Every step from 6.00 to 7.19 s holds a pressed brake: one press of 1.2 s, a takeover that ends
    what is judged, and a build that rolls into the vehicle ahead once the truck stands was passed."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    rolling = TestWhatWasMeasuredAndWhen.rolling
    cases = {
      "no press": (clean, 0, None),
      "one press of 1.2 s": (self.taps(clean, (6.0, 7.2)), 120, 600),
      "let go for 4 ms between two steps": (self.taps(clean, (6.0, 7.2), between=[(6.605, 0.0), (6.609, 1.0)]), 120, None),
      "let go a nanosecond after a step, pressed a nanosecond before the next": (
        self.taps(clean, (6.0, 7.2), between=[(6.600000001, 0.0), (6.609999999, 1.0)]), 120, None),
      "let go for one step": (self.taps(clean, (6.0, 6.6), (6.61, 7.2)), 119, None),
      "let go for 4 ms, the second press a nanosecond more than a second": (
        self.taps(clean, (6.0, 7.61), between=[(6.605, 0.0), (6.609999999, 1.0)]), 161, 661),
    }
    for name, (arrays, steps, takeover) in cases.items():
      with self.subTest(case=name):
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((int(scene.brake.sum()), scene.takeover, scene.problems), (steps, takeover, []))
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
        # judged to where the truck stands unless the driver took over: the build that rolls on is found
        self.assertEqual(set(in_every_mode(sc, arrays, rolling(arrays)).values()), {"FAIL"} if takeover is None else {"PASS"})
    # named, each press is the one the car says is on at that moment
    two = cases["let go for 4 ms between two steps"][0]
    for named in (6.3, 6.9):
      scene = metrics.Scene(Signals(two), {**sc, "takeover_t": named})
      self.assertEqual((scene.takeover, len(scene.problems)), (None, 1))
      self.assertIn("after which the system resumed", scene.problems[0])
    self.assertEqual(metrics.Scene(Signals(cases["one press of 1.2 s"][0]), {**sc, "takeover_t": 6.9}).takeover, 690)

  def approach(self):
    """A standing vehicle 110 m ahead that the truck closes on at 10 m/s, with nothing asked for."""
    t, arrays = drive(6.0, 10.0)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
      arrays[f"{prefix}/radarState/lead0.dRel"] = 110.0 - 10.0 * t
      arrays[f"{prefix}/radarState/lead0.vRel"] = np.full(len(t), -10.0)
    return scenario("stopped_lead", t, recorded_commit=self.A), arrays

  def asks(self, arrays, *spans, between=()):
    """A build that asks for -0.5 m/s2 over each span of its 10 ms frames. between: (time, request) of frames between them."""
    out = copy(arrays)
    at = out["out/carControl/t"]
    values = np.zeros(len(at))
    for first, last in spans:
      values[(at >= first - 1e-9) & (at < last - 1e-9)] = -0.5
    request(out, values)
    for when, value in between:
      out = with_sample(with_sample(out, "out/wire/accel", when, cmd=value), "out/carControl", when, accel=value)
    return out

  def test_a_braking_holds_as_long_as_the_frames_say(self):
    """A build asks for -0.5 m/s2 from 1.000 s and lets go at 1.249 s. The steps from 1.00 to 1.24 s hold it, 25 of
    them, and it counted as a braking that held a quarter of a second."""
    sc, arrays = self.approach()
    braked = self.asks(arrays, (1.0, 1.25))
    self.assertEqual(metrics.brakings(Signals(braked), "out", metrics.make_grid(*sc["window"]), 500, metrics.ns_of(sc["window"][1])), [(100, 125)])
    cases = {
      "1.000 to 1.250": (braked, 1.0),
      "1.000 to 1.249": (self.asks(arrays, (1.0, 1.25), between=[(1.249, 0.0)]), None),
      "1.000 to a nanosecond before 1.250": (self.asks(arrays, (1.0, 1.25), between=[(1.249999999, 0.0)]), None),
      "a nanosecond after 1.000 to 1.250": (self.asks(arrays, (1.01, 1.25), between=[(1.000000001, -0.5)]), None),
      "0.999 to 1.249": (self.asks(arrays, (1.0, 1.25), between=[(0.999, -0.5), (1.249, 0.0)]), 1.0),
      "0.991 to 1.241": (self.asks(arrays, (1.0, 1.25), between=[(0.991, -0.5), (1.241, 0.0)]), 1.0),
      "1.000 to 1.251": (self.asks(arrays, (1.0, 1.26), between=[(1.251, 0.0)]), 1.0),
    }
    # (the last braking is the one that carries the stop: two a second apart are two, a nanosecond less and they are one)
    again = {"let go for a nanosecond less than a second": (self.asks(arrays, (1.0, 1.5), (2.5, 3.0), between=[(2.499999999, -0.5)]), 1.0),
             "let go for a second": (self.asks(arrays, (1.0, 1.5), (2.5, 3.0)), 2.5)}
    for name, (cand, onset) in again.items():
      with self.subTest(case=name):
        self.assertEqual(metric(evaluate(sc, braked, cand), "brake_onset_s")["candidate"], onset)
    for name, (cand, onset) in cases.items():
      with self.subTest(case=name):
        self.assertEqual(int((cand["out/wire/accel/cmd"] <= -0.5).sum()) >= 25, True)
        result = evaluate(sc, braked, cand)
        row = metric(result, "no_brake_onset")
        self.assertEqual(row["candidate"], float(onset is None))
        if onset is not None:
          self.assertEqual(metric(result, "brake_onset_s")["candidate"], onset)
        verdicts = in_every_mode(sc, braked, cand)
        self.assertEqual({v for (declared, _, _), v in verdicts.items() if not declared}, {"PASS"} if onset is not None else {"FAIL"})
        self.assertEqual({v for (declared, _, _), v in verdicts.items() if declared}, {"PASS"})

  def test_an_event_rests_on_a_message_the_car_vouches_for(self):
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    rest = int(metrics.Scene(Signals(clean), sc).rest or 0)
    no_rest = "the car's message the recorded truck came to rest by is not valid: when it came to rest is not known"
    no_press = "a message of the car that a press of the brake begins or ends by is not valid: how long the driver braked is not known"

    def marked(arrays, index, column):
      out = copy(arrays)
      out[f"log/carState/{column}"][index + 1] = 0.0  # (one sample of pre-roll)
      return out
    tapped = self.taps(clean, (6.0, 6.5))
    for column in ("msgValid", "canValid"):
      cases = (("the message at rest", marked(clean, rest, column), no_rest), ("the one before it", marked(clean, rest - 1, column), None),
               ("the one after it", marked(clean, rest + 1, column), None), ("the first of a press", marked(tapped, 600, column), no_press),
               ("the first after a press", marked(tapped, 650, column), no_press), ("one in the middle of a press", marked(tapped, 625, column), None),
               ("a press, all valid", tapped, None))
      for name, arrays, problem in cases:
        with self.subTest(column=column, case=name):
          self.assertEqual(metrics.Scene(Signals(arrays), sc).problems, [problem] if problem else [])
          self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"INVALID"} if problem else {"PASS"})

  def test_a_request_in_a_frame_that_is_not_well_formed_is_no_request(self):
    sc, arrays = self.approach()
    for prefix in ("log", "out"):
      for name, enable in (("accel", 1.0), ("angle", 1.0), ("torque", 0.0)):
        with self.subTest(prefix=prefix, name=name):
          out = copy(arrays)
          out[f"{prefix}/wire/{name}/ok"][300] = 0.0
          problem = f"{prefix}/wire/{name} has a request in force in a frame with a wrong length or checksum"
          self.assertEqual(problem in metrics.validity(Signals(out), sc), bool(enable))
          self.assertEqual(set(in_every_mode(sc, out, out).values()), {"INVALID"} if enable else {"PASS"})

  def test_a_named_moment_is_that_moment(self):
    """A moment the manifest names between two steps is held against what the car said last at that moment, not
    against the nearest step, which may lie after it."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    rest = int(metrics.Scene(Signals(clean), sc).rest or 0)
    at = rest / HZ
    for named, taken in ((at, True), (at + 0.004, True), (at + 1.0, True), (at - 0.000000001, False), (at - 0.004, False), (at - 0.006, False)):
      with self.subTest(rest_t=named):
        scene = metrics.Scene(Signals(clean), {**sc, "rest_t": named})
        self.assertEqual(scene.rest, rest)  # (named or found, it came to rest when it did)
        self.assertEqual(len(scene.problems), 0 if taken else 1)
        if not taken:
          self.assertIn("rest_t names a moment at which the recorded truck is not at rest", scene.problems[0])
    pressed = self.taps(clean, (6.0, 8.0), enabled=False)
    for named, taken in ((6.0, 600), (6.004, 601), (7.5, 750), (5.999999999, None), (5.996, None), (8.0, None)):
      with self.subTest(takeover_t=named):
        scene = metrics.Scene(Signals(pressed), {**sc, "takeover_t": named})
        self.assertEqual(scene.takeover, taken if taken is not None else 600)  # (not named, the driver's braking is taken from the recording)
        self.assertEqual(len(scene.problems), 0 if taken is not None else 1)
        if taken is None:
          self.assertIn("takeover_t names a moment at which the driver is not braking", scene.problems[0])


def with_second_sample(arrays, source, at, **values):
  """The arrays with one more sample of a source after its last one at or before `at`: a second sample of one time
  when it has one there, as that one but for `values`."""
  out = copy(arrays)
  i = int(np.searchsorted(out[f"{source}/t"], at, side="right"))
  for key in [k for k in out if k.startswith(source + "/")]:
    out[key] = np.insert(out[key], i, out[key][i - 1])
  out[f"{source}/t"][i] = at
  for name, value in values.items():
    out[f"{source}/{name}"][i] = value
  return out


def by_declaration(verdicts):
  """(the verdicts with nothing declared, the verdicts with everything declared), each over plain, strict and release."""
  return {v for (declared, _, _), v in verdicts.items() if not declared}, {v for (declared, _, _), v in verdicts.items() if declared}


class TestIntervalsAndTheSampleAnEventRestsOn(unittest.TestCase):
  """An interval ends where what is judged ends, and an event rests on the very sample that says it: not on a
  step past the window, not on a message that is not valid, not on another sample of the same time."""
  A = "a" * 40
  NEAR = ("the recording's radar shows no vehicle ahead at the step the truck came to rest and one within 1 s of it: "
          + "the gap it stopped at is not known (stop_gap_m names it)")
  NO_PRESS = "a message of the car that a press of the brake begins or ends by is not valid: how long the driver braked is not known"
  NO_REST = "the car's message the recorded truck came to rest by is not valid: when it came to rest is not known"

  def approach(self, seconds=6.0):
    t, arrays = drive(seconds, 10.0)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
      arrays[f"{prefix}/radarState/lead0.dRel"] = 110.0 - 10.0 * t
      arrays[f"{prefix}/radarState/lead0.vRel"] = np.full(len(t), -10.0)
    return scenario("stopped_lead", t, recorded_commit=self.A), arrays

  @staticmethod
  def brakes(arrays, start, until=None, first=None):
    """A build that asks for -0.5 m/s2 in its 10 ms frames from `start` (to `until`). first: an earlier frame of its own that begins it."""
    out = copy(arrays)
    at = out["out/carControl/t"]
    request(out, np.where((at >= start - 1e-9) & ((at < until - 1e-9) if until is not None else True), -0.5, 0.0))
    if first is not None:
      out = with_sample(with_sample(out, "out/wire/accel", first, cmd=-0.5), "out/carControl", first, accel=-0.5)
    return out

  def test_a_braking_is_not_credited_with_a_step_after_the_window(self):
    """The window ends at 5.99 s. A build that brakes from 5.75 s on has braked for 240 ms when it ends; counted
    through the step after the last, it had a quarter of a second like the one that began at 5.74 s."""
    for seconds in (6.0, 7.0):  # (with nothing after the window, and with a second of the same braking after it)
      sc, arrays = self.approach(seconds)
      windows = (
        (5.99, {"from 5.74": ((5.74, None), True), "from 5.75": ((5.75, None), False), "from a nanosecond after 5.74": ((5.75, 5.740000001), False),
                "from 5.739": ((5.74, 5.739), True), "from 5.74 to 5.98": ((5.74, None, 5.98), False)}),
        (5.995, {"from 5.745": ((5.75, 5.745), True), "from a nanosecond after 5.745": ((5.75, 5.745000001), False), "from 5.74": ((5.74, None), True)}),
        (5.989999999, {"from 5.74": ((5.74, None), False), "from 5.739999999": ((5.74, 5.739999999), True)}),
      )
      for end, cases in windows:
        sc = {**sc, "window": [0.0, end]}
        baseline = self.brakes(arrays, 5.73)  # (a braking that holds in each of the windows)
        for name, ((start, first, *until), held) in cases.items():
          with self.subTest(recording=seconds, end=end, case=name):
            cand = self.brakes(arrays, start, until[0] if until else None, first)
            self.assertEqual(metric(evaluate(sc, baseline, cand), "no_brake_onset")["candidate"], float(not held))
            self.assertEqual(by_declaration(in_every_mode(sc, baseline, cand)), ({"PASS"} if held else {"FAIL"}, {"PASS"}))
            # what a build sends after the window changes nothing of it
            later = copy(cand)
            for key in ("out/carControl/accel", "out/wire/accel/cmd"):
              later[key][later[key.rsplit("/", 1)[0] + "/t"] > end + 1e-9] = 0.0
            self.assertEqual(metric(evaluate(sc, baseline, later), "no_brake_onset")["candidate"], float(not held))

  def test_a_braking_ends_with_the_approach(self):
    """At the moment of rest or of the takeover, as at the window's end: nothing after it is counted in."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    pressed = TestEventsBeforeSteps().taps(clean, (9.0, 30.0))
    for name, recording, end, moment in (("rest", clean, 1317, 13_170_000_000), ("takeover", pressed, 900, 9_000_000_000),
                                         ("rest between two steps", with_sample(clean, "log/carState", 13.167, vEgo=0.29), 1317, 13_167_000_000),
                                         ("takeover between two steps", with_sample(pressed, "log/carState", 8.997, brakePressed=1.0), 900, 8_997_000_000)):
      scene = metrics.Scene(Signals(recording), sc)
      self.assertEqual((scene.eval_end, scene.eval_ns), (end, moment))
      for before, held in ((250_000_000, True), (249_999_999, False), (240_000_000, False), (260_000_000, True)):
        with self.subTest(part=name, before=before):
          begins = (moment - before) / 1e9
          build = with_sample(recording, "out/wire/accel", begins, cmd=-0.5)
          at = build["out/wire/accel/t"]
          build["out/wire/accel/cmd"] = np.where(at >= begins, -0.5, 0.0)
          found = metrics.brakings(Signals(build), "out", scene.grid, scene.eval_end, scene.eval_ns)
          self.assertEqual(found, [(metrics.step_of(scene.grid, moment - before), end + 1)] if held else [])

  def test_a_message_that_is_not_valid_does_not_say_the_truck_moved_off(self):
    """The truck stands from 13.17 s. A message of the car that is not valid says 0.31 m/s at 13.18 s: taken as the
    truck moving off, it ended what is followed while it stands, and a build that rolls on at 13.5 s passed."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    rolling = TestWhatWasMeasuredAndWhen.rolling
    still = int(metrics.Scene(Signals(clean), sc).depart or 0)

    def says(at, speed=0.31, between=False, **flags):
      if between:
        return with_sample(clean, "log/carState", at, vEgo=speed, **flags)
      out = copy(clean)
      i = int(np.flatnonzero(np.isclose(out["log/carState/t"], at))[0])
      for column, value in {"vEgo": speed, **flags}.items():
        out[f"log/carState/{column}"][i] = value
      return out
    cases = {
      "no such message": (clean, still),
      "0.31 m/s at 13.18 in a message that is not valid": (says(13.18, msgValid=0.0), still),
      "the same with the CAN not valid": (says(13.18, canValid=0.0), still),
      "the same between two steps": (says(13.175, between=True, msgValid=0.0), still),
      "in a valid message: it moved off": (says(13.18), 1318),
      "at the speed it is at rest below, valid": (says(13.18, speed=0.3), still),
      "not valid at 13.18 and valid at 13.40": (says(13.4, msgValid=1.0) | {"log/carState/msgValid": says(13.18, msgValid=0.0)["log/carState/msgValid"]}, 1340),
    }
    for name, (arrays, depart) in cases.items():
      with self.subTest(case=name):
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((scene.rest, scene.depart, scene.problems), (1317, depart, []))
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
        # the build that rolls on at 13.5 s is found for as long as the recorded truck is known to stand
        self.assertEqual(set(in_every_mode(sc, arrays, rolling(arrays)).values()), {"FAIL"} if depart > 1350 else {"PASS"})

  def test_a_vehicle_the_radar_shows_between_two_steps_was_there(self):
    """A stop at a light. The radar shows a vehicle 1.2 m ahead 5 ms before the truck is at rest and none at rest:
    no step holds that message, and the stop was judged as one with open road ahead."""
    t, clean = stop()
    sc = scenario("red_light", t, recorded_commit=self.A)
    rest_ns = int(metrics.Scene(Signals(clean), sc).rest_ns or 0)
    self.assertEqual(rest_ns, 14_860_000_000)

    def shown(offset, **more):
      out = clean
      for prefix in ("log", "out"):
        out = with_sample(out, f"{prefix}/radarState", (rest_ns + offset) / 1e9, **{"lead0.status": 1.0, "lead0.dRel": 1.2, **more})
      return out
    s = 1_000_000_000
    cases = {
      "5 ms before rest": (shown(-5_000_000), sc, True),
      "5 ms after rest": (shown(5_000_000), sc, True),
      "a second before, to the nanosecond": (shown(-s + 1), sc, True),
      "a nanosecond more than a second before": (shown(-s - 1), sc, False),
      "a nanosecond less than a second after": (shown(s - 1), sc, True),
      "a nanosecond more than a second after": (shown(s + 1), sc, False),
      "in a message that is not valid": (shown(-5_000_000, msgValid=0.0), sc, False),
      "with no range": (shown(-5_000_000, **{"lead0.dRel": float("nan")}), sc, None),
      "the gap is given": (shown(-5_000_000), {**sc, "stop_gap_m": 1.2}, False),
      "before a window that begins 990 ms before rest, on a message of its own": (shown(-999_000_000), {**sc, "window": [13.87, float(t[-1])]}, False),
      "inside that window": (shown(-985_000_000), {**sc, "window": [13.87, float(t[-1])]}, True),
      "the last message before a window that begins between two": (shown(-999_000_000), {**sc, "window": [13.865, float(t[-1])]}, True),
      "none shown": (clean, sc, False),
    }
    for name, (arrays, scn, unknown) in cases.items():
      with self.subTest(case=name):
        if unknown is None:  # (a range that is not a number is refused as that)
          self.assertEqual(set(in_every_mode(scn, arrays, arrays).values()), {"INVALID"})
          continue
        scene = metrics.Scene(Signals(arrays), scn)
        self.assertEqual((scene.rest_ns, scene.problems), (rest_ns, [self.NEAR] if unknown else []))
        # (judged as the same recording without that message is, in a window cut short too)
        self.assertEqual(set(in_every_mode(scn, arrays, arrays).values()), {"INVALID"} if unknown else set(in_every_mode(scn, clean, clean).values()))
    self.assertEqual(set(in_every_mode(sc, clean, clean).values()), {"PASS"})

  def test_an_event_rests_on_the_sample_that_says_it(self):
    """Two samples of the car at 6.000 s: the first valid with the brake not pressed, the second not valid with it
    pressed. The press begins by the second; looked up by its time, the first vouched for it."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    pressed = TestEventsBeforeSteps().taps(clean, (6.01, 6.5))
    second, before = with_second_sample, with_sample
    cases = {
      "a press, every message valid": (pressed, None),
      "begins by a second sample of 6.000 that is not valid": (second(pressed, "log/carState", 6.0, brakePressed=1.0, msgValid=0.0), self.NO_PRESS),
      "the same with the CAN not valid": (second(pressed, "log/carState", 6.0, brakePressed=1.0, canValid=0.0), self.NO_PRESS),
      "begins by a second sample of 6.000 that is valid": (second(pressed, "log/carState", 6.0, brakePressed=1.0), None),
      "a first sample of 6.010 that is not valid and not pressed": (before(pressed, "log/carState", 6.01, brakePressed=0.0, msgValid=0.0), None),
      "a first sample of 6.010 that is not valid and pressed": (before(pressed, "log/carState", 6.01, brakePressed=1.0, msgValid=0.0), self.NO_PRESS),
      "ends by a first sample of 6.500 that is not valid": (before(pressed, "log/carState", 6.5, brakePressed=0.0, msgValid=0.0), self.NO_PRESS),
      "a second sample of 6.500 that is not valid, after the one it ends by": (second(pressed, "log/carState", 6.5, brakePressed=0.0, msgValid=0.0), None),
      "a second sample of 6.490 that is not valid and still pressed": (second(pressed, "log/carState", 6.49, brakePressed=1.0, msgValid=0.0), None),
      "at rest by a second sample of 13.160 that is not valid": (second(clean, "log/carState", 13.16, vEgo=0.29, msgValid=0.0), self.NO_REST),
      "at rest by a second sample of 13.160 that is valid": (second(clean, "log/carState", 13.16, vEgo=0.29), None),
      "a first sample of 13.170 that is not valid and still moving": (before(clean, "log/carState", 13.17, vEgo=0.31, msgValid=0.0), None),
      "a second sample of 13.170 that is not valid, the truck at rest by the first": (second(clean, "log/carState", 13.17, msgValid=0.0), None),
    }
    for name, (arrays, problem) in cases.items():
      with self.subTest(case=name):
        self.assertEqual(metrics.Scene(Signals(arrays), sc).problems, [problem] if problem else [])
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"INVALID"} if problem else {"PASS"})

  def test_a_named_takeover_is_before_the_rest_by_the_moments_themselves(self):
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    held = with_sample(TestEventsBeforeSteps().taps(clean, (12.0, 30.0)), "log/carState", 13.167, vEgo=0.29)  # (at rest 3 ms before a step)
    self.assertEqual(metrics.Scene(Signals(held), sc).rest_ns, 13_167_000_000)
    at_rest = "takeover_t names a moment at which the recorded truck is at rest: a press of the brake while it stands is no takeover"
    after = "takeover_t is after the recorded truck came to rest"
    for named, taken, problem in ((13.0, 1300, None), (13.166999999, 1317, None), (13.167, None, at_rest), (13.167000001, None, after), (13.17, None, after)):
      with self.subTest(takeover_t=named):
        scene = metrics.Scene(Signals(held), {**sc, "takeover_t": named})
        self.assertEqual(scene.problems, [problem] if problem else [])
        self.assertEqual((scene.takeover, scene.takeover_ns), (taken, metrics.ns_of(named)) if taken is not None else (1200, 12_000_000_000))

  def test_a_request_ends_by_a_frame_that_is_sound(self):
    sc, arrays = self.approach()

    def off(prefix, name, flag, first=300, last=400, marked=None):
      out = copy(arrays)
      out[f"{prefix}/wire/{name}/enable"][first:last] = 0.0
      if marked is not None:
        out[f"{prefix}/wire/{name}/{flag}"][marked] = 0.0
      return out
    for prefix in ("log", "out"):
      for name in ("accel", "angle"):
        problem = f"{prefix}/wire/{name} has a request that ends by a frame that is not valid or has a wrong length or checksum"
        for flag in ("ok", "msgValid"):
          for case, marked, found in (("the frame it ends by", 300, True), ("the frame after that", 301, False), ("no frame", None, False),
                                      ("the last frame of the pause", 399, False)):
            with self.subTest(prefix=prefix, name=name, flag=flag, case=case):
              self.assertEqual(problem in metrics.validity(Signals(off(prefix, name, flag, marked=marked)), sc), found)
    out = off("out", "accel", "ok", marked=300)
    self.assertEqual(set(in_every_mode(sc, out, out).values()), {"INVALID"})

  def test_a_message_with_no_checksum_to_verify_is_not_vouched_for(self):
    def dbc(checksum):
      made = FakeDBC("STEER")
      made.name_to_msg["STEER"].sigs = {**made.name_to_msg["STEER"].sigs, "CHECKSUM": FakeSignal(0, checksum=checksum)}
      return made
    self.assertEqual(worker.WireDecoder(PROFILE, "fake", dbc=dbc(True)).names, ["steer"])
    with self.assertRaisesRegex(RuntimeError, "gives no checksum to verify for the wire signals of: steer"):
      worker.WireDecoder(PROFILE, "fake", dbc=dbc(False))
    # a profile that says its message carries none is read, and ok is then the length alone
    plain = {"signals": {"steer": {**PROFILE["signals"]["steer"], "checksum": False}}}
    series, wire = worker.Series("out"), worker.WireDecoder(plain, "fake", dbc=dbc(False))
    wire.decode(series, 0.0, [frame(1, 42, checksum=0), frame(1, 43, length=3)], valid=True)
    self.assertEqual(series.arrays(wire.columns())["out/steer/ok"].tolist(), [1.0, 0.0])
    # (and the profiles of this gate do not say so of any signal)
    from tools.rivpilot.gate.wire import WIRE_PROFILES
    self.assertFalse([name for profile in WIRE_PROFILES.values() for name, spec in profile["signals"].items() if not spec.get("checksum", True)])


class TestSharedInvariants(unittest.TestCase):
  """What every event and every motion is held to: a braking let go is let go, an event is read from the samples
  the car vouches for, an approach is the system's by its own frames, a truck does not reverse by braking, and
  two builds read all of what is read alike."""
  A = "a" * 40
  AT_REST = "takeover_t names a moment at which the recorded truck is at rest: a press of the brake while it stands is no takeover"

  def approach(self, start=99.85):
    t, arrays = drive(6.0, 10.0)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
      arrays[f"{prefix}/radarState/lead0.dRel"] = start - 10.0 * t
      arrays[f"{prefix}/radarState/lead0.vRel"] = np.full(len(t), -10.0)
    return scenario("stopped_lead", t, recorded_commit=self.A), arrays

  def test_a_braking_let_go_at_the_end_is_let_go_there(self):
    """A build brakes from 5.60 s and lets go by a frame at 5.99 s, the window's end. Taken as still held, its
    last step was one it brakes at, and how near it was when it let go was left out."""
    sc, arrays = self.approach()

    def brakes(until, between=None):
      out = copy(arrays)
      at = out["out/carControl/t"]
      request(out, np.where((at >= 5.6 - 1e-9) & (at < until - 1e-9), -0.5, 0.0))
      if between is not None:
        out = with_sample(with_sample(out, "out/wire/accel", between, cmd=0.0), "out/carControl", between, accel=0.0)
      return out
    grid, end, until = metrics.make_grid(*sc["window"]), 599, metrics.ns_of(5.99)
    cases = {"held through the end": (brakes(9.0), 600), "let go by a frame at the end": (brakes(5.99), 599), "let go a step before": (brakes(5.98), 598),
             "let go a nanosecond before the end": (brakes(9.0, between=5.989999999), 599)}
    for name, (build, stop_step) in cases.items():
      with self.subTest(case=name):
        self.assertEqual(metrics.brakings(Signals(build), "out", grid, end, until), [(560, stop_step)])
    held = metrics.build_metrics(Signals(cases["held through the end"][0]), sc, {})["onset_ttc_s"]
    let_go = metrics.build_metrics(Signals(cases["let go by a frame at the end"][0]), sc, {})["onset_ttc_s"]
    self.assertLess(let_go, held - 0.3)  # (the last step, 0.39 s nearer, is one it is not braking at)
    # (the same in every mode: how a braking is counted does not depend on how a build is judged)
    for name, (build, _) in cases.items():
      self.assertEqual(len(set(in_every_mode(sc, cases["held through the end"][0], build).values())), 1, name)

  def test_a_message_that_is_not_valid_neither_makes_nor_breaks_a_stop(self):
    """rest_t names a moment the truck stands at, and a message of the car that is not valid says 0.31 m/s a step
    after it came to rest. Taken as the truck moving, the stop began after it, and the gap was read there."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    found = metrics.Scene(Signals(clean), sc)

    def says(at, speed, **flags):
      out = copy(clean)
      i = int(np.flatnonzero(np.isclose(out["log/carState/t"], at))[0])
      for column, value in {"vEgo": speed, **flags}.items():
        out[f"log/carState/{column}"][i] = value
      return out
    cases = {
      "no such message": (clean, 1317),
      "0.31 m/s at 13.18, not valid": (says(13.18, 0.31, msgValid=0.0), 1317),
      "the same with the CAN not valid": (says(13.18, 0.31, canValid=0.0), 1317),
      "0.31 m/s at 14.00, not valid": (says(14.0, 0.31, msgValid=0.0), 1317),
      "0.31 m/s at 13.18, valid: the stop it names begins after that": (says(13.18, 0.31), 1319),
    }
    for name, (arrays, rest) in cases.items():
      for named in (None, 13.5, 15.0):
        with self.subTest(case=name, rest_t=named):
          scn = sc if named is None else {**sc, "rest_t": named}
          scene = metrics.Scene(Signals(arrays), scn)
          self.assertEqual((scene.rest, scene.problems), (rest if named is not None else 1317, []))
          if rest == 1317:
            self.assertEqual((scene.rest_ns, scene.gap), (found.rest_ns, found.gap))
            self.assertEqual(set(in_every_mode(scn, arrays, arrays).values()), {"PASS"})

  def test_a_named_takeover_is_held_against_a_sample_the_car_vouches_for(self):
    """takeover_t names 13.17 s. The car has two samples there: a valid one with the truck standing and the brake
    pressed, then one that is not valid with it moving. The last of them is not what the car said."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A, takeover_t=13.17)
    held = TestEventsBeforeSteps().taps(clean, (12.0, 30.0))
    cases = {
      "one sample: standing": (held, self.AT_REST),
      "a second, not valid, that says it moves": (with_second_sample(held, "log/carState", 13.17, vEgo=0.31, msgValid=0.0), self.AT_REST),
      "a second with the CAN not valid": (with_second_sample(held, "log/carState", 13.17, vEgo=0.31, canValid=0.0), self.AT_REST),
      "a first, not valid, that says it moves": (with_sample(held, "log/carState", 13.17, vEgo=0.31, msgValid=0.0), self.AT_REST),
    }
    for name, (arrays, problem) in cases.items():
      with self.subTest(case=name):
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((scene.takeover, scene.problems), (1200, [problem]))
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"INVALID"})
    # (a moment at which a vouched sample has the truck moving and the brake pressed is taken)
    scene = metrics.Scene(Signals(held), {**sc, "takeover_t": 13.16})
    self.assertEqual((scene.takeover, scene.takeover_ns, scene.problems), (1316, 13_160_000_000, []))

  def test_an_approach_is_the_systems_by_its_own_frames(self):
    """The car is at rest at 14.857 s and the recorded request comes into force at 14.860 s. The step at 14.86 s
    holds both, and the approach counted as one the system drove."""
    t, clean = stop()
    sc = scenario("red_light", t, recorded_commit=self.A)

    def recording(on_from, rest_before=3_000_000):
      out = with_sample(clean, "log/carState", (14_860_000_000 - rest_before) / 1e9, vEgo=0.29) if rest_before else copy(clean)
      for prefix in ("log", "out"):
        for source, column in (("wire/accel", "enable"), ("carControl", "longActive")):
          at = out[f"{prefix}/{source}/t"]
          out[f"{prefix}/{source}/{column}"] = (at >= min(on_from, 14.86) - 1e-9).astype(float)
          if on_from > 14.85 and on_from < 14.86:
            out = with_sample(out, f"{prefix}/{source}", on_from, **{column: 1.0})
      return out
    for name, arrays, systems in (("in force from 14.860, at rest from 14.857", recording(14.86), False),
                                  ("in force from a nanosecond after it is at rest", recording(14.857000001), False),
                                  ("in force from the moment it is at rest", recording(14.857), False),
                                  ("in force from a nanosecond before", recording(14.856999999), True),
                                  ("in force from 14.850", recording(14.85), True),
                                  ("at rest at the step, in force from it", recording(14.86, rest_before=0), False),
                                  ("in force throughout", clean, True)):
      with self.subTest(case=name):
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((scene.rest, scene.system_approach), (1486, systems))
        self.assertEqual("no_brake_onset" in metrics.build_metrics(Signals(arrays), sc, {}), systems)
    # with no rest and no takeover the window's last moment is part of the approach
    _, arrays = self.approach()
    scn = scenario("stopped_lead", arrays["log/carState/t"], recorded_commit=self.A)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/accel/enable"] = (arrays[f"{prefix}/wire/accel/t"] >= 5.99 - 1e-9).astype(float)
    self.assertTrue(metrics.Scene(Signals(arrays), scn).system_approach)

  def test_a_truck_does_not_reverse_by_braking(self):
    """Stopped 3.05 m behind a vehicle. A build asks for -0.29 m/s2 while it stands and then for +0.29 m/s2:
    carried as travel backwards, the braking made room for the creep that follows it."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)

    def asks(*spans):
      out = copy(clean)
      at, values = out["out/carControl/t"], out["out/carControl/accel"].copy()
      for first, last, value in spans:
        values[(at >= first - 1e-9) & (at <= last + 1e-9)] = value
      request(out, values)
      return out
    gap = lambda arrays: metrics.build_metrics(Signals(arrays), sc, {})["lead_gap_min_m"]  # noqa: E731
    still, creep = gap(clean), gap(asks((14.0, 14.6, 0.29)))
    self.assertLess(creep, still - 0.2)
    cases = {
      "nothing": (clean, still, "PASS"),
      "+0.29 alone": (asks((14.0, 14.6, 0.29)), creep, "FAIL"),
      "-0.29 and then +0.29": (asks((13.4, 14.0, -0.29), (14.0, 14.6, 0.29)), creep, "FAIL"),
      "-3.0 and then +0.29": (asks((13.4, 14.0, -3.0), (14.0, 14.6, 0.29)), creep, "FAIL"),
      "-0.29 alone": (asks((13.4, 14.0, -0.29)), still, "PASS"),
      "-0.29 after the creep": (asks((14.0, 14.6, 0.29), (14.61, 16.0, -0.29)), None, "FAIL"),
    }
    for name, (arrays, expected, verdict) in cases.items():
      with self.subTest(case=name):
        if expected is not None:
          self.assertAlmostEqual(gap(arrays), expected, places=9)
        else:  # (braking after it takes off the speed it had gained, and no more than that)
          self.assertTrue(creep < gap(arrays) < still)
        self.assertEqual(set(in_every_mode(sc, clean, arrays).values()), {verdict})
    # while it moves a build that brakes harder than the recording is slower, down to a standstill and not below
    harder = copy(clean)
    request(harder, np.minimum(clean["out/carControl/accel"] - 1.0, 0.0) * (clean["log/carState/vEgo"] > 0.0))
    scene = metrics.Scene(Signals(harder), sc)
    extra_speed, _ = metrics.departure(scene, metrics.delivered(Signals(harder), scene.grid, "out")[0])
    self.assertTrue(np.all(scene.v + extra_speed >= -1e-9))
    self.assertLess(float((scene.v + extra_speed)[1000]), float(scene.v[1000]) - 1.0)

  def test_two_builds_read_everything_that_is_read_alike(self):
    t, arrays = lead_stop()
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    self.assertEqual(metrics.same_recording(Signals(arrays), Signals(copy(arrays)), sc), [])
    for name, column, value in (("longitudinalPlan", "aTarget", -9.0), ("carControl", "accel", -9.0), ("carState", "canValid", 0.0),
                                ("wire/accel", "ok", 0.0), ("wire/angle", "ok", 0.0), ("wire/torque", "ok", 0.0)):
      for how in ("a sample of its own", "a sample between two steps"):
        with self.subTest(series=name, column=column, how=how):
          if how == "a sample of its own":
            other = copy(arrays)
            other[f"log/{name}/{column}"][700] = value
          else:  # (both have the message; they read it differently)
            base = with_sample(arrays, f"log/{name}", 6.993)
            other = with_sample(arrays, f"log/{name}", 6.993, **{column: value})
          base = arrays if how == "a sample of its own" else base
          self.assertIn(f"the two builds read log/{name}/{column} of the recording differently", metrics.same_recording(Signals(base), Signals(other), sc))
          self.assertEqual(set(in_every_mode(sc, base, other).values()), {"INVALID"})

  def test_the_radar_between_two_steps_is_as_near_as_it_says(self):
    sc, arrays = self.approach(110.0)
    near = arrays
    for prefix in ("log", "out"):
      near = with_sample(near, f"{prefix}/radarState", 3.005, **{"lead0.dRel": 1.0})
    not_valid = arrays
    for prefix in ("log", "out"):
      not_valid = with_sample(not_valid, f"{prefix}/radarState", 3.005, **{"lead0.dRel": 1.0, "msgValid": 0.0})
    gap = lambda x: metrics.build_metrics(Signals(x), sc, {})["lead_gap_min_m"]  # noqa: E731
    self.assertAlmostEqual(gap(arrays), 50.1, places=6)
    self.assertAlmostEqual(gap(near), 1.0, places=6)
    self.assertAlmostEqual(gap(not_valid), 50.1, places=6)
    grid = metrics.make_grid(*sc["window"])
    self.assertEqual(np.flatnonzero(metrics.nearest(Signals(near), grid, "log", *sc["window"])[0] < 2.0).tolist(), [301])


class TestPhysicalAndTemporalInvariants(unittest.TestCase):
  """A build's speed is followed step by step and never below zero; a moment after the last step counts for it; a
  valid measurement is not taken back by what follows it; and what a step holds of the car is a vouched sample."""
  A = "a" * 40

  @staticmethod
  def approach(start=110.0):
    t, arrays = drive(6.0, 10.0)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
      arrays[f"{prefix}/radarState/lead0.dRel"] = start - 10.0 * t
      arrays[f"{prefix}/radarState/lead0.vRel"] = np.full(len(t), -10.0)
    return t, arrays

  @staticmethod
  def reference(scene, request):
    """The build's speed, step by step with nothing but: it changes by what the build asks for beyond the recorded
    request, as the recorded speed does besides, and it is never below zero. Independent of the gate's own."""
    extra = np.where(scene.logged_on, request - scene.logged_request, 0.0)
    extra = np.sign(extra) * np.maximum(np.abs(extra) - metrics.REQUEST_FLOOR, 0.0)
    speed, out = float(scene.v[0]), []
    for k in range(len(extra)):
      speed = max(speed + (float(scene.v[k] - scene.v[k - 1]) if k else 0.0) + float(extra[k]) * metrics.DT, 0.0)
      out.append(speed)
    return np.array(out)

  def test_speed_lost_beyond_a_standstill_is_gone(self):
    """Stopped 3.05 m behind a vehicle. A build brakes 0.29 m/s2 harder than recorded from 12.50 to 13.09 s, before
    the recorded truck is at rest, and asks for 0.29 m/s2 more from 14.00 to 14.59 s. It stood earlier; carried on
    as speed below zero, the braking paid for the creep that followed."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)

    def asks(*spans):
      out = copy(clean)
      at, values = out["out/carControl/t"], out["out/carControl/accel"].copy()
      for first, last, extra in spans:
        values[(at >= first - 1e-9) & (at <= last + 1e-9)] += extra
      request(out, values)
      return out
    gap = lambda arrays: metrics.build_metrics(Signals(arrays), sc, {})["lead_gap_min_m"]  # noqa: E731
    still, creep = gap(clean), gap(asks((14.0, 14.59, 0.29)))
    cases = {"nothing": ((), "PASS")}
    for shift in (0.0, 0.003, -0.5, 0.25):  # (the harder braking earlier, later, and across the moment of rest)
      for harder in (-0.29, -1.0):
        early = (12.5 + shift, 13.09 + shift, harder)
        cases[f"{harder} from {early[0]:.3f} alone"] = ((early,), "PASS")
        cases[f"{harder} from {early[0]:.3f}, then +0.29"] = ((early, (14.0, 14.59, 0.29)), "FAIL")
    cases["+0.29 alone"] = (((14.0, 14.59, 0.29),), "FAIL")
    cases["+0.29, then -0.29 while it rolls"] = (((14.0, 14.59, 0.29), (14.6, 16.0, -0.29)), "FAIL")
    for name, (spans, verdict) in cases.items():
      with self.subTest(case=name):
        arrays = asks(*spans)
        scene = metrics.Scene(Signals(arrays), sc)
        asked = metrics.delivered(Signals(arrays), scene.grid, "out")[0]
        extra_speed, _ = metrics.departure(scene, asked)
        # (everything asked for lies within one horizon, over which the gate carries what the reference does)
        last = 1250 + int(metrics.HORIZON_S * metrics.GRID_HZ) - 60
        np.testing.assert_allclose((scene.v + extra_speed)[:last], self.reference(scene, asked)[:last], atol=1e-9)
        self.assertGreaterEqual(float((scene.v + extra_speed).min()), 0.0)
        if not name.startswith("-1.0"):  # (braking that much harder is judged on its own account besides)
          self.assertEqual(set(in_every_mode(sc, clean, arrays).values()), {verdict})
        if name.endswith("alone") and name.startswith("-"):
          # a build that stops earlier stands further back, and that is kept ...
          self.assertGreater(gap(arrays), still + 0.02)
          # ... and the creep that follows is counted in full from where it stood: braking made no room for it.
          # Where it stood is what it is behind by when the hold ends. (Its smallest gap may lie on the way there
          # and not where it stands: a step is judged with what the build had travelled up to the step before,
          # and a build that brakes harder is closer by that step than by the step's own figure.)
          behind = -float(metrics.departure(scene, asked)[1][scene.hold_end])
          self.assertGreater(behind, 0.02)
          self.assertLessEqual(gap(arrays), still + behind + 1e-9)
          self.assertGreater(gap(arrays), still + behind - 0.01)
          then = asks(*spans, (14.0, 14.59, 0.29))
          self.assertAlmostEqual(gap(then), still + behind - (still - creep), places=6)

  def test_a_braking_let_go_inside_the_last_step_is_not_held_at_it(self):
    """A build brakes from 5.60 s; a frame at 5.995 s, where the window ends, raises the request from -0.5 to
    -0.4 m/s2. The last step, 5.99 s, stands for what is left of the window, and it is not braking through it."""
    t, arrays = self.approach(99.85)

    def brakes(release=None, to=-0.4):
      out = copy(arrays)
      request(out, np.where(out["out/carControl/t"] >= 5.6 - 1e-9, -0.5, 0.0))
      if release is not None:
        out = with_sample(with_sample(out, "out/wire/accel", release, cmd=to), "out/carControl", release, accel=to)
      return out
    for end, cases in ((5.995, {"held": (None, True), "let go at the end": (5.995, False), "let go a nanosecond before": (5.994999999, False),
                                "let go at 5.991": (5.991, False), "a frame at the end that still brakes": ((5.995, -0.5), True),
                                "let go a nanosecond after the end": (5.995000001, True)}),
                       (5.999999999, {"held": (None, True), "let go at the end": (5.999999999, False), "let go at 5.990000001": (5.990000001, False)}),
                       (5.99, {"held": (None, True), "let go at 5.995, after the end": (5.995, True)})):
      sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, end]}
      grid = metrics.make_grid(*sc["window"])
      self.assertEqual(len(grid), 600)
      for name, (release, held) in cases.items():
        with self.subTest(end=end, case=name):
          build = brakes(*release) if isinstance(release, tuple) else brakes(release)
          self.assertEqual(metrics.brakings(Signals(build), "out", grid, 599, metrics.ns_of(end)), [(560, 600 if held else 599)])
          ttc = metrics.build_metrics(Signals(build), sc, {})["onset_ttc_s"]
          self.assertEqual(ttc < 4.1, not held)  # (how near it was at the last step is counted when it is not braking there)

  def test_a_valid_measurement_of_the_vehicle_ahead_is_not_taken_back(self):
    """The radar shows the vehicle 1 m ahead in a valid message at 3.005 s. The message at 3.010 s, which the step
    holds, shows none, or is not valid: the step had nothing to go by, and the metre went with it."""
    t, clean = self.approach()
    sc = scenario("stopped_lead", t, recorded_commit=self.A)

    def dip(at, then=None, **more):
      out = clean
      for prefix in ("log", "out"):
        out = with_sample(out, f"{prefix}/radarState", at, **{"lead0.dRel": 1.0, **more})
        if then is not None:
          following = int(np.searchsorted(out[f"{prefix}/radarState/t"], at, side="right"))  # (the message after it)
          out[f"{prefix}/radarState/{then}"][following] = 0.0
      return out
    gap = lambda arrays, scn=sc: metrics.build_metrics(Signals(arrays), scn, {})["lead_gap_min_m"]  # noqa: E731
    far = gap(clean)
    self.assertAlmostEqual(far, 50.1, places=6)
    for at in (3.005, 3.000000001, 3.009999999, 1.005, 5.985):
      for name, arrays, near in (("then the vehicle again", dip(at), True), ("then no vehicle", dip(at, "lead0.status"), True),
                                 ("then a message not valid", dip(at, "msgValid"), True),
                                 ("itself not valid", dip(at, msgValid=0.0), False), ("itself with no vehicle", dip(at, **{"lead0.status": 0.0}), False)):
        with self.subTest(at=at, case=name):
          self.assertAlmostEqual(gap(arrays), 1.0 if near else far, places=6)
          self.assertEqual(metric(evaluate(sc, arrays, arrays), "lead_contact")["candidate"], 0.0)
    # after the last step of a window, and outside it
    for end, near in ((3.008, True), (3.005, True), (3.004999999, False), (3.0, False)):
      with self.subTest(end=end):
        scn = {**sc, "window": [0.0, end]}
        self.assertAlmostEqual(gap(dip(3.005), scn), 1.0 if near else gap(clean, scn), places=6)
    # the last message before a window is in force at its start, and counts; one before that does not
    for start, near in ((3.007, True), (3.005, True), (3.01, False), (3.02, False)):
      with self.subTest(start=start):
        scn = {**sc, "window": [start, 5.99]}
        self.assertAlmostEqual(gap(dip(3.005), scn), 1.0 if near else gap(clean, scn), places=6)
    # what is selected is what two builds are held to have read alike
    for column, value in (("lead0.dRel", 2.0), ("lead0.vRel", -3.0), ("lead0.status", 0.0), ("msgValid", 0.0)):
      with self.subTest(differs=column):
        other = dip(3.005)
        i = int(np.flatnonzero(other["log/radarState/lead0.dRel"] == 1.0)[0])
        other["log/radarState/" + column] = other["log/radarState/" + column].copy()
        other["log/radarState/" + column][i] = value
        problem = f"the two builds read log/radarState/{column} of the recording differently"
        self.assertIn(problem, metrics.same_recording(Signals(dip(3.005)), Signals(other), sc))
    # and a contact it shows is one
    touching = dip(3.005, "lead0.status", **{"lead0.dRel": 0.0})
    self.assertEqual(metrics.build_metrics(Signals(touching), sc, {})["lead_contact"], 1.0)

  def test_a_step_holds_what_the_car_vouches_for(self):
    """A build is without steering for 11 steps. In the middle one a message of the car that is not valid says the
    truck stands: taken for its speed, the outage was two of five steps."""
    t, clean = drive()
    sc = scenario("sharp_turn", t, recorded_commit=self.A)

    def outage(first=500, steps=11, **marked):
      out = copy(clean)
      out["out/carControl/latActive"][first:first + steps] = 0.0
      for place, (column, flag) in marked.items():
        i = first + int(place.lstrip("s"))
        out[f"log/carState/{column}"][i] = 0.0
        if flag:
          out[f"log/carState/{flag}"][i] = 0.0
      return out
    lost = lambda arrays: round(metrics.build_metrics(Signals(arrays), sc, {})["lat_active_lost_longest_s"], 2)  # noqa: E731
    cases = {
      "11 steps": (outage(), 0.11),
      "the middle one: a speed of zero in a message not valid": (outage(s5=("vEgo", "msgValid")), 0.11),
      "the same with the CAN not valid": (outage(s5=("vEgo", "canValid")), 0.11),
      "the first and the last so": (outage(s0=("vEgo", "msgValid"), s10=("vEgo", "msgValid")), 0.11),
      "a speed of zero in a valid message: it stood there": (outage(s5=("vEgo", None)), 0.05),
      "10 steps": (outage(steps=10), 0.10),
    }
    for name, (arrays, seconds) in cases.items():
      with self.subTest(case=name):
        self.assertEqual(lost(arrays), seconds)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual(bool(scene.moving[505 - 1]), "valid message" not in name)
    # a step before the first sample the car vouches for holds nothing of it
    late = copy(clean)
    late["log/carState/msgValid"][:3] = 0.0
    self.assertEqual(np.isnan(metrics.car_held(Signals(late), metrics.make_grid(0.0, 0.05), "vEgo")).tolist(), [True, True, False, False, False, False])

  def test_a_request_held_from_before_the_window_ends_by_a_sound_frame_too(self):
    t, clean = self.approach()
    problem = "out/wire/accel has a request that ends by a frame that is not valid or has a wrong length or checksum"

    def off(first, flag=None, marked=None):
      out = copy(clean)
      out["out/wire/accel/enable"][first:first + 100] = 0.0
      if flag:
        out[f"out/wire/accel/{flag}"][first if marked is None else marked] = 0.0
      return out
    for start in (3.0, 3.005, 2.99):
      sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [start, 5.99]}
      for flag in ("ok", "msgValid"):
        for name, arrays, found in (("off by the frame at 3.00", off(301, flag), start <= 3.0), ("off by the frame at 3.01", off(302, flag), True),
                                    ("off by the frame at 2.99", off(300, flag), start <= 2.99), ("off by a sound frame", off(301), False),
                                    ("a frame after the one it ends by", off(301, flag, 302), False), ("never off", clean, False)):
          with self.subTest(start=start, flag=flag, case=name):
            self.assertEqual(problem in metrics.validity(Signals(arrays), sc), found)

  def test_the_peak_of_the_deceleration_is_the_cars_own(self):
    t, clean = stop()
    sc = scenario("red_light", t, recorded_commit=self.A)
    peak = lambda arrays, scn=sc: metrics.recorded_metrics(Signals(arrays), scn)["measured_decel_peak"]  # noqa: E731
    self.assertEqual(peak(clean), 2.0)
    off = copy(clean)
    off["log/carControl/longActive"][795:806] = 0.0
    for name, arrays, scn, found in (("a sample between two steps", with_sample(clean, "log/carState", 8.005, aEgo=-4.0), sc, 4.0),
                                     ("a nanosecond after a step", with_sample(clean, "log/carState", 8.000000001, aEgo=-4.0), sc, 4.0),
                                     ("in a message not valid", with_sample(clean, "log/carState", 8.005, aEgo=-4.0, msgValid=0.0), sc, 2.0),
                                     ("with the CAN not valid", with_sample(clean, "log/carState", 8.005, aEgo=-4.0, canValid=0.0), sc, 2.0),
                                     ("while the system is not in force", with_sample(off, "log/carState", 8.005, aEgo=-4.0), sc, 2.0),
                                     ("after the window", with_sample(clean, "log/carState", 8.005, aEgo=-4.0), {**sc, "window": [0.0, 8.0]}, 2.0),
                                     ("after the last step, in the window", with_sample(clean, "log/carState", 8.005, aEgo=-4.0),
                                      {**sc, "window": [0.0, 8.007]}, 4.0)):
      with self.subTest(case=name):
        self.assertEqual(peak(arrays, scn), found)


class TestOneSelectionRule(unittest.TestCase):
  """One rule for what is read of a series: its valid samples. Each extreme is taken over all of them by itself,
  a hold is measured to the moment it ends at, and two builds are held to have read alike all a window reads."""
  A = "a" * 40

  def approaching(self, end=5.995):
    """An approach both the recording and the build brake on from 5.60 s and let go of at the window's end."""
    t, arrays = TestPhysicalAndTemporalInvariants.approach(99.0)
    for prefix in ("log", "out"):
      arrays[f"{prefix}/wire/accel/cmd"] = np.where(arrays[f"{prefix}/wire/accel/t"] >= 5.6 - 1e-9, -0.5, 0.0)
      arrays[f"{prefix}/carControl/accel"] = np.where(arrays[f"{prefix}/carControl/t"] >= 5.6 - 1e-9, -0.5, 0.0)
      arrays = with_sample(with_sample(arrays, f"{prefix}/wire/accel", end, cmd=-0.4), f"{prefix}/carControl", end, accel=-0.4)
    return {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, end]}, arrays

  @staticmethod
  def radar(arrays, at_step, *between, **flags):
    """The radar's message at 5.99 s says `at_step` (range, closing speed), and messages after it say `between`."""
    out = copy(arrays)
    for prefix in ("log", "out"):
      i = int(np.flatnonzero(np.abs(out[f"{prefix}/radarState/t"] - 5.99) < 1e-9)[0])
      out[f"{prefix}/radarState/lead0.dRel"][i], out[f"{prefix}/radarState/lead0.vRel"][i] = at_step[0], -at_step[1]
      for k, (room, closing) in enumerate(between):
        out = with_sample(out, f"{prefix}/radarState", 5.992 + 0.001 * k, **{"lead0.dRel": room, "lead0.vRel": -closing, **flags})
    return out

  def test_each_extreme_is_taken_over_every_observation(self):
    """In the last step the radar gives 39.10 m closing at 9.5 m/s and then 39.11 m closing at 10 m/s. The nearest
    of the two is not the one that leaves the least time: 3.911 s, and the strongest braking needed with it."""
    sc, arrays = self.approaching()
    slow, fast = (39.10, 9.5), (39.11, 10.0)
    alone = {obs: metrics.build_metrics(Signals(self.radar(arrays, obs)), sc, {}) for obs in (slow, fast)}
    self.assertAlmostEqual(alone[slow]["onset_ttc_s"], 39.10 / 9.5, places=6)
    self.assertAlmostEqual(alone[fast]["onset_ttc_s"], 3.911, places=6)
    self.assertGreater(alone[fast]["required_decel_at_onset"], alone[slow]["required_decel_at_onset"] + 0.05)
    for order in ((slow, fast), (fast, slow), (slow, slow, fast), (fast, fast, slow)):
      with self.subTest(order=order):
        build = self.radar(arrays, *order)
        found = metrics.build_metrics(Signals(build), sc, {})
        self.assertAlmostEqual(found["onset_ttc_s"], 3.911, places=6)  # (the least time: of the one that closes faster)
        self.assertAlmostEqual(found["lead_gap_min_m"], 39.10, places=6)  # (the nearest: of the other)
        self.assertAlmostEqual(found["required_decel_at_onset"], alone[fast]["required_decel_at_onset"], places=9)
        self.assertAlmostEqual(found["required_decel_peak"], alone[fast]["required_decel_peak"], places=9)
        # (the same however a build is judged: what is selected does not depend on the mode)
        self.assertEqual(in_every_mode(sc, build, build), in_every_mode(sc, self.radar(arrays, fast), self.radar(arrays, fast)))
    # an observation that is not valid, or shows no vehicle, is none; one with no closing speed counts for the gap alone
    for flags, ttc, gap in (({"msgValid": 0.0}, 39.10 / 9.5, 39.10), ({"lead0.status": 0.0}, 39.10 / 9.5, 39.10)):
      with self.subTest(flags=flags):
        found = metrics.build_metrics(Signals(self.radar(arrays, slow, (30.0, 12.0), **flags)), sc, {})
        self.assertAlmostEqual(found["onset_ttc_s"], ttc, places=6)
        self.assertAlmostEqual(found["lead_gap_min_m"], gap, places=6)
    found = metrics.build_metrics(Signals(self.radar(arrays, slow, (30.0, float("nan")))), sc, {})
    self.assertAlmostEqual(found["onset_ttc_s"], 39.10 / 9.5, places=6)
    self.assertAlmostEqual(found["lead_gap_min_m"], 30.0, places=6)

  def test_a_hold_is_measured_to_the_moment_it_ends_at(self):
    """Stopped 3.05 m behind a vehicle, a build asks for 0.29 m/s2 more from 14.0 s. The recorded truck moves off
    at 14.725 s in a window that ends at 14.728 s: the step at 14.72 s is one it stands at, and what the build
    has travelled is measured to 14.725 s, wherever the steps and the window's end fall."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)

    def moves_off(at, end, creep=0.29):
      on_a_step = abs(at * 100 - round(at * 100)) < 1e-6
      out = copy(clean) if on_a_step else with_sample(clean, "log/carState", at, vEgo=0.31)
      out["log/carState/vEgo"][out["log/carState/t"] >= at - 1e-9] = 0.31
      values = out["out/carControl/accel"].copy()
      values[out["out/carControl/t"] >= 14.0 - 1e-9] += creep
      request(out, values)
      sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, end]}
      return sc, out

    def gap(at, end, **more):
      sc, arrays = moves_off(at, end, **more)
      return metrics.build_metrics(Signals(arrays), sc, {})["lead_gap_min_m"]
    sc, arrays = moves_off(14.725, 14.728)
    scene = metrics.Scene(Signals(arrays), sc)
    self.assertEqual((len(scene.grid) - 1, scene.hold_end, scene.hold_ns), (1472, 1472, 14_725_000_000))
    # where the window ends does not change what is measured to the moment the truck moves off
    for at in (14.72, 14.721, 14.725, 14.729, 14.73, 14.735):
      with self.subTest(moves_off=at):
        ends = [gap(at, end) for end in (round(at + 0.003, 3), 14.75, 14.9)]
        self.assertAlmostEqual(ends[0], ends[1], places=9)
        self.assertAlmostEqual(ends[1], ends[2], places=9)
    # the later it moves off, the further the build has crept, with no jump from one step to the next
    gaps = [gap(at, 14.9) for at in (14.72, 14.721, 14.725, 14.729, 14.73, 14.731, 14.735, 14.74)]
    steps = np.diff(np.array(gaps))
    self.assertTrue(bool(np.all((steps < 0.0) & (steps > -0.002))))
    self.assertAlmostEqual((gaps[0] - gaps[4]) / 2.0, gaps[0] - gaps[2], places=6)  # (half a step is half its travel)
    # a truck that stands to the end of the window: to the window's end, between two steps as on one
    stands = [gap(99.0, end) for end in (14.72, 14.725, 14.73)]
    self.assertTrue(stands[0] > stands[1] > stands[2])
    self.assertAlmostEqual(stands[0] - stands[1], stands[1] - stands[2], places=6)
    # a build that asks for what the recording did stands where it stood, wherever the hold ends
    self.assertAlmostEqual(gap(14.725, 14.728, creep=0.0), gap(14.72, 14.9, creep=0.0), places=9)
    sc, arrays = moves_off(14.725, 14.728, creep=0.0)
    self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})

  def test_a_controllers_message_that_is_not_valid_switches_nothing(self):
    """A build is without steering for 11 steps. In the middle one a message that is not valid says the recorded
    controller was not steering, or that the build is: read, either splits the outage in two."""
    t, clean = drive()
    sc = scenario("sharp_turn", t, recorded_commit=self.A)

    def outage(*marked, steps=11):
      out = copy(clean)
      out["out/carControl/latActive"][500:500 + steps] = 0.0
      for prefix, place, value, valid in marked:
        out[f"{prefix}/carControl/latActive"][500 + place] = value
        out[f"{prefix}/carControl/msgValid"][500 + place] = valid
      return out
    lost = lambda arrays: round(metrics.build_metrics(Signals(arrays), sc, {})["lat_active_lost_longest_s"], 2)  # noqa: E731
    cases = {
      "11 steps": (outage(), 0.11),
      "the recording: off, not valid, in the middle": (outage(("log", 5, 0.0, 0.0)), 0.11),
      "the recording: off, not valid, at 3 and at 8": (outage(("log", 3, 0.0, 0.0), ("log", 8, 0.0, 0.0)), 0.11),
      "the build: on, not valid, in the middle": (outage(("out", 5, 1.0, 0.0)), 0.11),
      "the build: on, not valid, at 3 and at 8": (outage(("out", 3, 1.0, 0.0), ("out", 8, 1.0, 0.0)), 0.11),
      "the build: on, not valid, at the first: it holds what was valid before, which is on": (outage(("out", 0, 1.0, 0.0)), 0.10),
      "the recording: off, valid, in the middle: it was not steering there": (outage(("log", 5, 0.0, 1.0)), 0.05),
      "the build: on, valid, in the middle: it steers there": (outage(("out", 5, 1.0, 1.0)), 0.05),
      "10 steps": (outage(steps=10), 0.10),
    }
    for name, (arrays, seconds) in cases.items():
      with self.subTest(case=name):
        self.assertEqual(lost(arrays), seconds)
    # the same for the longitudinal request the build's controller makes, and for the curvature it asks for
    odd = copy(clean)
    odd["out/carControl/accel"][505], odd["out/carControl/curvature"][505], odd["out/carControl/msgValid"][505] = -9.0, 0.5, 0.0
    peak = lambda arrays: metrics.build_metrics(Signals(arrays), sc, {}).get("curvature_abs_peak")  # noqa: E731
    self.assertEqual(peak(odd), peak(clean))
    grid = metrics.make_grid(*sc["window"])
    for column in ("accel", "curvature", "latActive", "longActive"):
      was, now = (metrics.held(Signals(x), grid, "out", "carControl", column) for x in (clean, odd))
      np.testing.assert_array_equal(now, was)

  def test_two_builds_read_alike_all_that_a_window_reads(self):
    """The car's first sample of the window is not valid, so the first steps hold the one before the window. Two
    builds that differ in that one did not read one recording. Nor did two that differ in the recorded curvature."""
    t, arrays = lead_stop()
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    self.assertEqual(arrays["log/carState/t"][:2].tolist(), [-0.01, 0.0])
    for name, column, flags in (("carState", "vEgo", ("msgValid", "canValid")), ("carControl", "latActive", ("msgValid",)),
                                ("radarState", "lead0.dRel", ("msgValid",))):
      for flag in flags:
        first = copy(arrays)
        first[f"log/{name}/{flag}"][1] = 0.0
        other = copy(first)
        other[f"log/{name}/{column}"][0] += 1.0
        problem = f"the two builds read log/{name}/{column} of the recording differently"
        with self.subTest(series=name, flag=flag):
          self.assertEqual(metrics.consumed(Signals(first), "log", name, *sc["window"])[:3].tolist(), [True, True, True])
          self.assertIn(problem, metrics.same_recording(Signals(first), Signals(other), sc))
          self.assertEqual(set(in_every_mode(sc, first, other).values()), {"INVALID"})
          self.assertEqual(metrics.same_recording(Signals(first), Signals(copy(first)), sc), [])
      # with a valid first sample the one before the window is not read, and a difference in it is none
      other = copy(arrays)
      other[f"log/{name}/{column}"][0] += 1.0
      with self.subTest(series=name, control="valid first sample"):
        self.assertEqual(metrics.consumed(Signals(arrays), "log", name, *sc["window"])[:3].tolist(), [False, True, True])
        # (but for the car's state, which a start at the first step is also told by: see TestSharedEvidence)
        told = [f"the two builds read log/{name}/{column} of the recording differently"] if name == "carState" else []
        self.assertEqual(metrics.same_recording(Signals(arrays), Signals(other), sc), told)
    # a window that begins between two samples reads the one before it; where that is not valid, the one before that
    late = {**sc, "window": [3.005, sc["window"][1]]}
    odd = copy(arrays)
    odd["log/carState/msgValid"][301] = 0.0
    self.assertEqual(metrics.consumed(Signals(arrays), "log", "carState", *late["window"])[299:303].tolist(), [False, False, True, True])
    self.assertEqual(metrics.consumed(Signals(odd), "log", "carState", *late["window"])[299:303].tolist(), [False, True, True, True])
    # curvature
    flat = copy(arrays)
    flat["log/carControl/curvature"] = np.zeros(len(flat["log/carControl/t"]))
    bent = copy(flat)
    bent["log/carControl/curvature"][700] = 1e-4
    self.assertEqual(metrics.same_recording(Signals(flat), Signals(copy(flat)), sc), [])
    self.assertEqual(metrics.same_recording(Signals(flat), Signals(bent), sc), ["the two builds read log/carControl/curvature of the recording differently"])

  def test_a_vehicle_ahead_has_a_range(self):
    """The candidate's radar alone shows a vehicle at 5 s, with a range that is not a number. There is no frame
    both builds have to compare, and the vehicle counted as selected, at no range."""
    t, clean = drive()
    sc = scenario("lane_keep", t, recorded_commit=self.A)

    def shows(prefix, room, valid=1.0, status=1.0, at=501):
      out = copy(clean)
      out[f"{prefix}/radarState/lead0.status"][at], out[f"{prefix}/radarState/lead0.dRel"][at], out[f"{prefix}/radarState/msgValid"][at] = status, room, valid
      return out
    said = "out/radarState shows a vehicle ahead in 1 valid messages with a range that is not a number"
    for room in (float("nan"), float("inf"), -float("inf")):
      for role in ("candidate", "baseline"):
        with self.subTest(room=room, role=role):
          odd = shows("out", room)
          pair = (clean, odd) if role == "candidate" else (odd, clean)
          self.assertEqual(set(in_every_mode(sc, *pair).values()), {"INVALID"})
          self.assertIn(f"{role}: {said}", evaluate(sc, *pair)["invalid"])
    self.assertIn(said, metrics.validity(Signals(shows("out", float("nan"))), sc))
    # controls: a range, no vehicle, a message that is not valid, a moment outside the window
    for name, arrays, scn in (("40 m", shows("out", 40.0), sc), ("no vehicle", shows("out", float("nan"), status=0.0), sc),
                              ("not valid", shows("out", float("nan"), valid=0.0), sc),
                              ("outside the window", shows("out", float("nan")), {**sc, "window": [6.0, sc["window"][1]]})):
      with self.subTest(control=name):
        self.assertFalse([p for p in metrics.validity(Signals(arrays), scn) if "range that is not a number" in p])
    # and in the recording, which both builds read
    odd = shows("log", float("nan"))
    self.assertIn("log/radarState shows a vehicle ahead in 1 valid messages with a range that is not a number", metrics.validity(Signals(odd), sc))

  def test_the_wheel_and_the_blinkers_are_what_the_car_vouches_for(self):
    t, clean = drive()
    sc = scenario("lane_keep", t, recorded_commit=self.A)
    grid = metrics.make_grid(*sc["window"])
    for column, value in (("leftBlinker", 1.0), ("rightBlinker", 1.0), ("steeringPressed", 1.0), ("steeringRateDeg", 500.0), ("steeringAngleDeg", 90.0)):
      for flag in ("msgValid", "canValid"):
        with self.subTest(column=column, flag=flag):
          odd = copy(clean)
          odd[f"log/carState/{column}"][500], odd[f"log/carState/{flag}"][500] = value, 0.0
          np.testing.assert_array_equal(metrics.car_held(Signals(odd), grid, column), metrics.car_held(Signals(clean), grid, column))
          valid = copy(clean)
          valid[f"log/carState/{column}"][500] = value
          self.assertEqual(float(metrics.car_held(Signals(valid), grid, column)[499]), value)


class TestSharedEvidence(unittest.TestCase):
  """What is judged ends at a moment, and nothing sent after it is evidence of it; a hold is the recorded truck's
  movement too; a step counts by its own valid messages; and two builds read alike what a start is told by."""
  A = "a" * 40

  def test_nothing_the_radar_sent_after_the_takeover_is_of_the_approach(self):
    """The driver takes over at 3.001 s. The radar first shows a vehicle, 5 m ahead and closing at 10 m/s, in its
    message at 3.010 s: the step the takeover falls to holds it, and it was no part of what the driver took over from."""
    t, clean = drive(6.0, 10.0)
    sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "takeover_t": 3.001}

    def first_seen(at, valid=1.0):
      out = copy(clean)
      for prefix in ("log", "out"):
        on = out[f"{prefix}/radarState/t"] >= at - 1e-9
        out[f"{prefix}/radarState/lead0.status"] = on.astype(float)
        out[f"{prefix}/radarState/lead0.dRel"] = np.where(on, 5.0, np.nan)
        out[f"{prefix}/radarState/lead0.vRel"] = np.where(on, -10.0, np.nan)
        out[f"{prefix}/radarState/msgValid"] = np.where(np.abs(out[f"{prefix}/radarState/t"] - at) < 1e-9, valid, 1.0)
      out = with_sample(out, "log/carState", 3.001, brakePressed=1.0)
      out["log/carState/brakePressed"][out["log/carState/t"] >= 3.001 - 1e-9] = 1.0
      return out
    for name, arrays, seen in (("first at 3.010", first_seen(3.01), False), ("first at 3.000", first_seen(3.0), True),
                               ("first at 2.990", first_seen(2.99), True),
                               ("first at 3.000, in a message not valid", first_seen(3.0, valid=0.0), False)):
      with self.subTest(case=name):
        scene = metrics.Scene(Signals(arrays), sc)
        # (where no valid message shows the vehicle at the takeover, the gap what is judged ends with is not known)
        no_gap = ("the recording's radar gives no valid range to a vehicle ahead at the moment the driver took over: the gap what is judged of a "
                  + "stop behind a vehicle ends with is not known")
        self.assertEqual((scene.takeover, scene.takeover_ns, scene.problems), (301, 3_001_000_000, [] if seen else [no_gap]))
        found = metrics.build_metrics(Signals(arrays), sc, {})
        self.assertEqual(found.get("lead_gap_min_m"), 5.0 if seen else None)
        self.assertEqual("required_decel_peak" in found, seen)
        # (as a whole the scenario is refused in every mode: the fixture's radar has no range before the vehicle is
        # first seen, which a replay's output has to hold through the window. Where the vehicle is not of the
        # approach there is besides nothing the limits of a stop behind one can be judged by, and only there.)
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"INVALID"})
        reasons = evaluate(sc, arrays, arrays)["invalid"]
        holes = [r for r in reasons if "radarState/lead0." in r and r.endswith("is not finite")]
        unjudged = [r for r in reasons if "could not be judged (the candidate)" in r]
        self.assertEqual(len(holes), 4, reasons)
        unknown = [] if seen else [f"{role}: {no_gap}" for role in ("baseline", "candidate")]
        self.assertEqual(sorted(reasons), sorted(holes + unjudged + unknown), reasons)
        self.assertEqual(bool(unjudged), not seen, reasons)
        self.assertEqual(any(r.startswith("required_decel_peak ") for r in unjudged), not seen)
    # a message between the moment and the step, and one a nanosecond before the moment
    for at, seen in ((3.005, False), (3.001000001, False), (3.001, True), (3.000999999, True)):
      with self.subTest(between=at):
        arrays = first_seen(9.0)
        for prefix in ("log", "out"):
          arrays = with_sample(arrays, f"{prefix}/radarState", at, **{"lead0.status": 1.0, "lead0.dRel": 5.0, "lead0.vRel": -10.0})
        self.assertEqual(metrics.build_metrics(Signals(arrays), sc, {}).get("lead_gap_min_m"), 5.0 if seen else None)
    # the extremes are still each taken over every observation up to the moment
    arrays = first_seen(2.0)
    for prefix in ("log", "out"):
      arrays = with_sample(arrays, f"{prefix}/radarState", 2.995, **{"lead0.status": 1.0, "lead0.dRel": 4.0, "lead0.vRel": -1.0})
      arrays = with_sample(arrays, f"{prefix}/radarState", 3.005, **{"lead0.status": 1.0, "lead0.dRel": 1.0, "lead0.vRel": -20.0})
    found = metrics.build_metrics(Signals(arrays), sc, {})
    self.assertEqual(found["lead_gap_min_m"], 4.0)
    self.assertAlmostEqual(found["onset_ttc_s"], 0.5, places=6)  # (5 m closing at 10: not of the nearest, and not of what came after)

  def test_a_hold_counts_what_the_recorded_truck_still_travels(self):
    """The recorded truck rolls on at 0.20 m/s, under the speed it is at rest below, until it moves off at
    14.73 s, 3.362 m behind a vehicle when it came to rest. A build asks for 0.29 m/s2 more from 14.0 s. The gap
    is what both leave at the moment it moves off: the recorded truck's last step of travel is part of it."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)

    def creeping(end, creep=0.29, off=14.73):
      out = copy(clean) if abs(off * 100 - round(off * 100)) < 1e-6 else with_sample(clean, "log/carState", off, vEgo=0.31)
      at = out["log/carState/t"]
      out["log/carState/vEgo"][(at >= 13.17 - 1e-9) & (at < off - 1e-9)] = 0.20
      out["log/carState/vEgo"][at >= off - 1e-9] = 0.31
      values = out["out/carControl/accel"].copy()
      values[out["out/carControl/t"] >= 14.0 - 1e-9] += creep
      request(out, values)
      return {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, end], "rest_t": 13.17, "stop_gap_m": 3.362}, out

    def gap(*args, **more):
      sc, arrays = creeping(*args, **more)
      return metrics.build_metrics(Signals(arrays), sc, {})["lead_gap_min_m"]
    self.assertAlmostEqual(gap(14.9, creep=0.0), 3.362 - 0.20 * 1.56, places=6)  # (the recorded truck's own: 3.05 m)
    self.assertAlmostEqual(gap(14.9), 2.998681, places=6)
    # to the window's end where that comes first, and the same rate of travel between two steps as on them
    ends = [gap(end, creep=0.0) for end in (14.72, 14.725, 14.73, 14.9)]
    np.testing.assert_allclose(ends, [3.052, 3.051, 3.05, 3.05], atol=1e-6)
    # the moment it moves off, between two steps: no jump
    offs = [gap(14.9, off=off) for off in (14.72, 14.725, 14.73, 14.735, 14.74)]
    steps = np.diff(np.array(offs))
    self.assertTrue(bool(np.all((steps < -0.001) & (steps > -0.003))))
    sc, arrays = creeping(14.9, creep=0.0)
    self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
    sc, moved = creeping(14.9)
    # the build that creeps on ends nearer than the least gap a stop may leave: a FAIL in every mode, declared or
    # not, and for that limit alone
    self.assertEqual(set(in_every_mode(sc, arrays, moved).values()), {"FAIL"})
    result = evaluate(sc, arrays, moved)
    self.assertEqual((result["invalid"], result["out_of_bounds"]), ([], ["lead_clearance_min_m"]))

  def test_a_step_counts_towards_the_lane_by_its_own_valid_messages(self):
    """Five seconds in its lane without a break are needed. 499 steps of them and one whose lane lines, car state
    or controller's message is not valid are not five seconds, and neither are 500 steps around such a one: they
    are two shorter stretches, which do not add up."""
    t, clean = drive()
    sc = scenario("lane_keep", t, recorded_commit=self.A)

    def eligible(steps, *marked):
      out = copy(clean)
      out["log/carControl/latActive"][:] = 0.0
      out["log/carControl/latActive"][101:101 + steps] = 1.0
      for series, flag, place in marked:
        out[f"log/{series}/{flag}"][101 + place] = 0.0
      return out
    cases = {"500 steps": (eligible(500), 5.0), "499 steps": (eligible(499), 4.99), "501 steps": (eligible(501), 5.01)}
    for series, flag in (("modelV2", "msgValid"), ("carState", "msgValid"), ("carState", "canValid"), ("carControl", "msgValid")):
      for place in (0, 499):
        cases[f"500, {series} {flag} off at {place}"] = (eligible(500, (series, flag, place)), 4.99)
      # (2.5 s up to the message that is not valid and less after it: the longer of the two, and not their sum)
      cases[f"500, {series} {flag} off at 250"] = (eligible(500, (series, flag, 250)), 2.5)
      cases[f"501, {series} {flag} off at 250"] = (eligible(501, (series, flag, 250)), 2.5)
      cases[f"1001, {series} {flag} off at 500"] = (eligible(1001, (series, flag, 500)), 5.0)
      cases[f"1000, {series} {flag} off at 500"] = (eligible(1000, (series, flag, 500)), 5.0)
      cases[f"1000, {series} {flag} off at 499 and at 501"] = (eligible(1000, (series, flag, 499), (series, flag, 501)), 4.99)
      cases[f"500, {series} {flag} off outside them"] = (eligible(500, (series, flag, 600)), 5.0)
    for name, (arrays, seconds) in cases.items():
      with self.subTest(case=name):
        found = metrics.recorded_metrics(Signals(arrays), sc)
        self.assertEqual(found["lane_eligible_s"] if np.isnan(found["lane_eligible_s"]) else round(found["lane_eligible_s"], 2), seconds)
        self.assertEqual(bool(np.isfinite(found["lane_offset_abs_p95_m"])), seconds >= 5.0)

  def test_the_learner_ends_where_its_last_valid_message_says(self):
    t, clean = drive()
    sc = scenario("lane_keep", t, recorded_commit=self.A)
    base = copy(clean)
    base["out/vehicleParameters/angleOffsetDeg"][:] = 0.5

    def ends(*last, flags=()):
      out = copy(base)
      out["out/vehicleParameters/angleOffsetDeg"][-200:] = 2.5
      for k, value in enumerate(last):
        out["out/vehicleParameters/angleOffsetDeg"][-len(last) + k] = value
        out["out/vehicleParameters/msgValid"][-len(last) + k] = flags[k]
      return out
    for name, arrays, diff in (("ends at 2.5", ends(), 2.0), ("then 0.5, not valid", ends(0.5, flags=(0.0,)), 2.0),
                               ("then 0.5 twice, not valid", ends(0.5, 0.5, flags=(0.0, 0.0)), 2.0), ("then 0.5, valid", ends(0.5, flags=(1.0,)), 0.0),
                               ("then 0.5 not valid, then 1.5 valid", ends(0.5, 1.5, flags=(0.0, 1.0)), 1.0)):
      for role in ("candidate", "baseline"):
        with self.subTest(case=name, role=role):
          pair = (base, arrays) if role == "candidate" else (arrays, base)
          out, _ = metrics.paired(Signals(pair[0]), Signals(pair[1]), sc)
          self.assertAlmostEqual(out["angle_offset_diff_end"], diff if role == "candidate" else -diff, places=9)
          # (the same however a build is judged, and as with the valid messages alone)
          alone = (base, ends(1.5 if diff == 1.0 else 0.5 if diff == 0.0 else 2.5, flags=(1.0,)))
          alone = alone if role == "candidate" else alone[::-1]
          found = in_every_mode(sc, *pair)
          self.assertEqual(found, in_every_mode(sc, *alone))
          self.assertNotEqual(set(found.values()), {"INVALID"})  # (judged, so the two are compared and not merely both refused)

  def test_a_range_that_is_not_a_number_counts_where_it_is_read(self):
    """The window begins at 1.00 s on a radar message that is not valid, so the valid one before it is read: it
    shows a vehicle with a range that is not a number."""
    t, clean = drive()
    sc = {**scenario("lane_keep", t, recorded_commit=self.A), "window": [1.0, 9.0]}
    said = "out/radarState shows a vehicle ahead in 1 valid messages with a range that is not a number"

    def before(at, first_valid, room=float("nan")):
      out = copy(clean)
      i = int(np.flatnonzero(np.abs(out["out/radarState/t"] - at) < 1e-9)[0])
      out["out/radarState/lead0.status"][i], out["out/radarState/lead0.dRel"][i] = 1.0, room
      out["out/radarState/msgValid"][int(np.flatnonzero(np.abs(out["out/radarState/t"] - 1.0) < 1e-9)[0])] = first_valid
      return out
    for name, arrays, found in (("0.99, the window's first not valid", before(0.99, 0.0), True),
                                ("0.99, the window's first valid: not read", before(0.99, 1.0), False),
                                ("0.98, with a valid one after it: not read", before(0.98, 0.0), False),
                                ("0.99 with a range", before(0.99, 0.0, room=40.0), False),
                                ("1.00 itself, valid", before(1.0, 1.0), True)):
      with self.subTest(case=name):
        self.assertEqual(said in metrics.validity(Signals(arrays), sc), found)
        if found:
          self.assertEqual(set(in_every_mode(sc, clean, arrays).values()), {"INVALID"})

  def test_two_builds_read_alike_what_a_start_is_told_by(self):
    """The window is 5 to 15 s. Whether the angle request starts at its first step is told by the recorded frame
    one step before it, and the start is held against the wheel as it was measured then: both lie before the window."""
    t, arrays = drive(20.0)
    sc = {**scenario("lane_keep", t, recorded_commit=self.A), "window": [5.0, 15.0]}

    def differs(series, column, at, value):
      out = copy(arrays)
      out[f"log/{series}/{column}"][int(np.flatnonzero(np.abs(out[f"log/{series}/t"] - at) < 1e-9)[0])] = value
      return out
    self.assertEqual(metrics.same_recording(Signals(arrays), Signals(copy(arrays)), sc), [])
    for series, column, value in (("wire/angle", "enable", 0.0), ("wire/angle", "ok", 0.0), ("wire/angle", "msgValid", 0.0),
                                  ("wire/angle", "cmd", 9.0), ("wire/accel", "enable", 0.0), ("carState", "steeringAngleDeg", 45.0),
                                  ("carState", "canValid", 0.0), ("carState", "msgValid", 0.0)):
      for at, read in ((4.99, True), (4.94, True), (4.93, False), (4.5, False), (15.01, False)):
        with self.subTest(series=series, column=column, at=at):
          other = differs(series, column, at, value)
          found = metrics.same_recording(Signals(arrays), Signals(other), sc)
          self.assertEqual(f"the two builds read log/{series}/{column} of the recording differently" in found, read)
          self.assertEqual(found == [], not read)
          if read:
            self.assertEqual(set(in_every_mode(sc, arrays, other).values()), {"INVALID"})
    # a series nothing reads before the window is compared from the sample in force when it begins
    other = differs("carControl", "latActive", 4.99, 0.0)
    self.assertEqual(metrics.same_recording(Signals(arrays), Signals(other), sc), [])


class TestABaselineThatWasNotMeasured(unittest.TestCase):
  """For a release a limit that applies to the candidate was held by the baseline too, or the scenario shows
  nothing: also a limit marked optional, which applies wherever its metric has a value."""
  A = "a" * 40
  COMMITS = {"baseline": "a" * 40, "candidate": "b" * 40}

  def departure(self, on, value=-0.2):
    """A stop at a green light after which the recording build asked for nothing; a build that does (`on`) or not."""
    t, arrays = stop()
    scene = metrics.Scene(Signals(arrays), scenario("green_light", t))
    rest = float(scene.grid[int(scene.rest or 0)])  # (the step the approach ends at; every step after it is departure)
    for prefix in ("log", "out"):
      own = on and prefix == "out"
      for series, flag, column in (("wire/accel", "enable", "cmd"), ("carControl", "longActive", "accel")):
        later = arrays[f"{prefix}/{series}/t"] > rest + 1e-9
        arrays[f"{prefix}/{series}/{flag}"][later] = float(own)
        arrays[f"{prefix}/{series}/{column}"][later] = value if own else 0.0
    return scenario("green_light", t, recorded_commit=self.A), arrays

  def test_a_limit_marked_optional_needs_its_baseline_for_a_release(self):
    sc, none = self.departure(False)
    _, has = self.departure(True)
    _, past = self.departure(True, value=-3.0)
    reasons = [f"{name} could not be judged (the baseline): for a release no declaration stands in for it"
               for name in ("accel_request_departure_min", "wire_accel_departure_min")]

    def judged(base, cand, release, declared):
      return evaluate(sc, base, cand, declared=declared, release=release, commits=self.COMMITS)
    for declared in ((), EVERYTHING):
      with self.subTest(declared=bool(declared)):
        # with no value for either build the limit does not apply, release or not
        for release in (False, True):
          result = judged(none, none, release, declared)
          self.assertEqual((result["verdict"], result["invalid"]), ("PASS", []))
          rows = {c["metric"]: (c["baseline_status"], c["status"]) for c in result["checks"] if c["metric"].endswith("departure_min")}
          self.assertEqual(set(rows.values()), {("not applicable", "not applicable")})
        # a value for the candidate alone: for a release that is the one reason, declared or not
        result = judged(none, has, True, declared)
        self.assertEqual((result["verdict"], result["invalid"]), ("INVALID", reasons))
        result = judged(none, past, True, declared)
        self.assertEqual((result["verdict"], result["invalid"]), ("INVALID", reasons))
        # without a release it is a change like any other, and the candidate's own limit holds whatever is declared
        self.assertEqual(judged(none, has, False, declared)["verdict"], "PASS" if declared else "FAIL")
        self.assertEqual(judged(none, has, False, declared)["invalid"], [])
        self.assertEqual(judged(none, past, False, declared)["verdict"], "FAIL")
    # a value for the baseline alone is not a limit on the candidate that was never held
    self.assertEqual([p for p in judged(has, none, True, ())["invalid"] if p in reasons], [])

  def test_a_named_distance_is_of_the_moment_of_the_takeover(self):
    """distance_at_takeover_m is the distance at takeover_t. The step that stands for the takeover lies at or after
    it, and what the recorded truck travelled in between is no longer ahead of it there."""
    def taken_over(at, speed=lambda t: np.full(len(t), 10.0)):
      t, arrays = drive(6.0, 10.0)
      arrays["log/carState/vEgo"] = speed(arrays["log/carState/t"])
      on_a_step = abs(at * 100 - round(at * 100)) < 1e-6
      arrays = arrays if on_a_step else with_sample(arrays, "log/carState", at, brakePressed=1.0)
      arrays["log/carState/brakePressed"][arrays["log/carState/t"] >= at - 1e-9] = 1.0
      sc = {**scenario("red_light", t, recorded_commit=self.A), "takeover_t": at, "distance_at_takeover_m": 30.0}
      scene = metrics.Scene(Signals(arrays), sc)
      self.assertEqual(scene.problems, [])
      return sc, arrays, scene
    # a steady 10 m/s: on a step nothing is taken off, between two what was travelled to the next
    for at, step, ahead in ((3.0, 300, 30.0), (3.001, 301, 29.91), (3.005, 301, 29.95), (3.009, 301, 29.99), (3.00999, 301, 29.9999), (3.01, 301, 30.0)):
      with self.subTest(takeover_t=at):
        _, _, scene = taken_over(at)
        self.assertEqual(scene.takeover, step)
        self.assertAlmostEqual(scene.total - scene.travelled[step], ahead, places=6)
        # and a step earlier it is further ahead by what a step travels, once
        self.assertAlmostEqual(scene.total - scene.travelled[step - 1], ahead + 0.1, places=6)
    # a speed that changes between the moment and the step: each stretch at what the car said last
    slowing = lambda t: np.where(t < 3.0 - 1e-9, 10.0, np.where(t < 3.005 - 1e-9, 8.0, 4.0))  # noqa: E731
    for at, ahead in ((3.001, 30.0 - 8.0 * 0.009), (3.009, 30.0 - 8.0 * 0.001)):
      with self.subTest(slowing=at):
        _, _, scene = taken_over(at, slowing)
        self.assertAlmostEqual(scene.total - scene.travelled[301], ahead, places=6)
    arrays_of = lambda at, new: with_sample(taken_over(at)[1], "log/carState", 3.006, vEgo=new, brakePressed=1.0)  # noqa: E731
    sc, _, _ = taken_over(3.002)
    scene = metrics.Scene(Signals(arrays_of(3.002, 2.0)), sc)
    self.assertAlmostEqual(scene.total - scene.travelled[301], 30.0 - 10.0 * 0.004 - 2.0 * 0.004, places=6)
    # a sample that is not valid says nothing of the speed in between
    odd = with_sample(taken_over(3.002)[1], "log/carState", 3.006, vEgo=2.0, brakePressed=1.0, msgValid=0.0)
    scene = metrics.Scene(Signals(odd), sc)
    self.assertAlmostEqual(scene.total - scene.travelled[301], 30.0 - 10.0 * 0.008, places=6)
    # what a build is judged by moves with it: nearer the line needs more braking, and the same in every mode
    need = lambda at: metrics.build_metrics(Signals(taken_over(at)[1]), taken_over(at)[0], {})["required_decel_peak"]  # noqa: E731
    self.assertAlmostEqual(need(3.0), need(3.01), places=9)
    self.assertTrue(need(3.001) > need(3.005) > need(3.009) > need(3.01))
    sc, arrays, _ = taken_over(3.005)
    self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
    self.assertEqual(evaluate(sc, arrays, arrays)["invalid"], [])


class TestFlagsAndEndpoints(unittest.TestCase):
  """A flag that is not a number says nothing; a range is one without a closing speed; the recorded truck's travel
  to an endpoint follows its own samples; and a learner ends at its last valid message of the window."""
  A = "a" * 40

  def test_a_flag_that_is_not_a_number_does_not_say_valid(self):
    t, clean = drive()
    sc = scenario("lane_keep", t, recorded_commit=self.A)

    def eligible(steps, series=None, flag=None, value=None):
      out = copy(clean)
      out["log/carControl/latActive"][:] = 0.0
      out["log/carControl/latActive"][101:101 + steps] = 1.0
      if series:
        out[f"log/{series}/{flag}"][351] = value
      return out
    self.assertEqual(round(metrics.recorded_metrics(Signals(eligible(500)), sc)["lane_eligible_s"], 2), 5.0)
    for series, flag in (("carState", "msgValid"), ("carState", "canValid"), ("carControl", "msgValid"), ("modelV2", "msgValid")):
      for value in (float("nan"), float("inf"), -float("inf"), 0.0):
        with self.subTest(series=series, flag=flag, value=value):
          found = metrics.recorded_metrics(Signals(eligible(500, series, flag, value)), sc)
          # (not five seconds: the step is not counted, or nothing is known of the lane at all)
          self.assertFalse(found["lane_eligible_s"] >= 5.0)
          self.assertTrue(np.isnan(found["lane_offset_abs_p95_m"]))
          self.assertFalse(bool(metrics.vouched(Signals(eligible(500, series, flag, value)), "log", series)[351]))
      with self.subTest(series=series, flag=flag, control="1.0, and 501 steps with one flag off"):
        self.assertEqual(round(metrics.recorded_metrics(Signals(eligible(500, series, flag, 1.0)), sc)["lane_eligible_s"], 2), 5.0)
        odd = float("nan") if series != "modelV2" else 0.0
        # (501 steps around one whose flag is off are two stretches of half that, not five seconds: see
        # TestSharedEvidence and TestTheSourcesOwnDurations)
        self.assertEqual(round(metrics.recorded_metrics(Signals(eligible(501, series, flag, odd)), sc)["lane_eligible_s"], 2), 2.5)

  def test_a_range_at_the_takeover_counts_without_a_closing_speed(self):
    t, clean = drive(6.0, 10.0)
    sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "takeover_t": 3.001}

    def seen(closing, sent=3.0005):
      """A vehicle 9 m ahead throughout, and 5 m ahead in one message (`sent`; none for None): by default the one in
      force at the takeover, between the step before and the moment, with a closing speed or without one."""
      out = copy(clean)
      for prefix in ("log", "out"):
        out[f"{prefix}/radarState/lead0.status"] = np.ones(len(out[f"{prefix}/radarState/t"]))
        out[f"{prefix}/radarState/lead0.dRel"] = np.full(len(out[f"{prefix}/radarState/t"]), 9.0)
        out[f"{prefix}/radarState/lead0.vRel"] = np.full(len(out[f"{prefix}/radarState/t"]), -10.0)
      if sent is None:
        pass
      elif abs(sent * 100 - round(sent * 100)) < 1e-6:  # (a step's own message)
        out["log/radarState/lead0.dRel"][np.isclose(out["log/radarState/t"], sent)] = 5.0
      else:
        out = with_sample(out, "log/radarState", sent, **{"lead0.dRel": 5.0, "lead0.vRel": -10.0 if closing is None else -closing})
      if closing is None:
        out.pop("log/radarState/lead0.vRel")
      out = with_sample(out, "log/carState", 3.001, brakePressed=1.0)
      out["log/carState/brakePressed"][out["log/carState/t"] >= 3.001 - 1e-9] = 1.0
      return out
    for closing in (10.0, float("nan"), None):
      with self.subTest(closing=closing):
        scene = metrics.Scene(Signals(seen(closing)), sc)
        self.assertEqual((scene.takeover, scene.takeover_ns, scene.problems), (301, 3_001_000_000, []))
        found = metrics.build_metrics(Signals(seen(closing)), sc, {})
        self.assertEqual(found.get("lead_gap_min_m"), 5.0)  # (the nearer range, known with a closing speed or without)
        self.assertNotEqual(metrics.build_metrics(Signals(seen(closing, None)), sc, {}).get("lead_gap_min_m"), 5.0)
        # what is needed to stop rests on a closing speed: on this message's own (10 m/s over 5 m), on the others'
        # where it has none that is a number (10 m/s over 9 m), and on nothing without the column
        need = {10.0: 10.0, None: None}.get(closing, 10.0 * 10.0 / (2 * 9.0))
        self.assertEqual("required_decel_peak" in found, need is not None)
        if need is not None:
          self.assertAlmostEqual(found["required_decel_peak"], need, places=9)
    # The range held at the last step is what a build's own travel is taken from there. A build that pulls ahead
    # of the recording has travelled further by the step after the takeover than by the step before it, and the
    # message in force is the earlier step's own: only the range held on gives the nearer gap of the two. Without
    # a closing speed it is the same gap as with one.
    def ahead(closing, sent):
      quick = seen(closing, sent)
      request(quick, np.full(len(quick["out/carControl/t"]), 2.0))
      self.assertEqual(metrics.Scene(Signals(quick), sc).problems, [])
      return metrics.build_metrics(Signals(quick), sc, {})["lead_gap_min_m"]
    with_one = ahead(10.0, 3.0)
    for closing in (float("nan"), None):
      with self.subTest(held_on=closing):
        self.assertAlmostEqual(ahead(closing, 3.0), with_one, places=9)
    self.assertLess(with_one, ahead(10.0, 2.99) - 0.01)  # (sent a step earlier it is not in force at the takeover)

  def test_the_recorded_trucks_travel_to_an_endpoint_follows_its_samples(self):
    """The recorded truck rolls at 0.20 m/s, and at 0.10 m/s from a sample between the last step it stands at and
    the moment it moves off."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=3.05)

    def gap(slower_from=None):
      out = with_sample(clean, "log/carState", 14.728, vEgo=0.31)
      at = out["log/carState/t"]
      out["log/carState/vEgo"][(at >= 13.17 - 1e-9) & (at < 14.728 - 1e-9)] = 0.20
      out["log/carState/vEgo"][at >= 14.728 - 1e-9] = 0.31
      if slower_from is not None:
        out = with_sample(out, "log/carState", slower_from, vEgo=0.10)
      sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, 14.9], "rest_t": 13.17, "stop_gap_m": 3.362}
      scene = metrics.Scene(Signals(out), sc)
      self.assertEqual((scene.hold_end, scene.hold_ns, scene.problems), (1472, 14_728_000_000, []))
      return metrics.build_metrics(Signals(out), sc, {})["lead_gap_min_m"]
    steady = gap()
    self.assertAlmostEqual(steady, 3.362 - 0.20 * (14.728 - 13.17), places=6)
    self.assertAlmostEqual(gap(14.724), steady + 0.10 * 0.004, places=6)  # (4 ms of the 8 at half the speed)
    self.assertAlmostEqual(gap(14.727), steady + 0.10 * 0.001, places=6)
    scene_like = metrics.Scene(Signals(clean), scenario("stopped_lead", t, recorded_commit=self.A))
    self.assertEqual(scene_like.covered(5_000_000_000, 5_000_000_000), 0.0)
    self.assertEqual(scene_like.covered(5_000_000_000, 4_000_000_000), 0.0)

  def test_a_learner_ends_at_its_last_valid_message_of_the_window(self):
    t, clean = drive()
    base = copy(clean)
    base["out/vehicleParameters/angleOffsetDeg"][:] = 0.5
    sc = {**scenario("lane_keep", t, recorded_commit=self.A), "window": [0.0, float(t[-1]) + 0.005]}
    self.assertAlmostEqual(float(metrics.make_grid(*sc["window"])[-1]), float(t[-1]), places=9)
    for name, at, flags, diff in (("after the last step, in the window", 0.004, {}, 2.0), ("at the window's end", 0.005, {}, 2.0),
                                  ("after the window", 0.006, {}, 0.0), ("in the window, not valid", 0.004, {"msgValid": 0.0}, 0.0)):
      with self.subTest(case=name):
        late = with_sample(base, "out/vehicleParameters", float(t[-1]) + at, angleOffsetDeg=2.5, **flags)
        out, frames = metrics.paired(Signals(base), Signals(late), sc)
        self.assertAlmostEqual(out["angle_offset_diff_end"], diff, places=9)
        self.assertEqual(frames["angle_offset_diff_end"], 1)
        self.assertAlmostEqual(metrics.build_metrics(Signals(late), sc, {})["angle_offset_deg_end"], 0.5 + diff, places=9)


def said_from(arrays, source, column, lo, hi, value=0.0):
  """The arrays in which a source says `value` in a column from lo to hi (s), by samples of its own at those two
  moments where they are not on its raster: what it said before lo it says again from hi."""
  out = arrays
  for at in (lo, hi):
    if abs(at * HZ - round(at * HZ)) > 1e-6:
      out = with_sample(out, source, at)
  out = copy(out)
  at = out[f"{source}/t"]
  out[f"{source}/{column}"][(at >= lo - 1e-9) & (at < hi - 1e-9)] = value
  return out


class TestTimeline(unittest.TestCase):
  """What is counted in time is counted between the sources' own samples, and in one place (metrics.Timeline)."""

  def test_its_marks_are_the_start_every_step_and_every_sample_of_the_window(self):
    grid = metrics.make_grid(1.0, 1.05)
    line = metrics.Timeline(1.0, 1.05, grid, np.array([0.5, 1.0, 1.004, 1.02, 1.05, 1.050000001]), np.array([1.004, 1.031, np.nan]), np.zeros(0))
    self.assertEqual(line.ns.tolist(), [1_000_000_000, 1_004_000_000, 1_010_000_000, 1_020_000_000, 1_030_000_000, 1_031_000_000,
                                        1_040_000_000, 1_050_000_000])
    self.assertEqual(line.steps.tolist(), [0, 2, 3, 4, 6, 7])
    self.assertEqual(line.t.tolist(), [1.0, 1.004, 1.01, 1.02, 1.03, 1.031, 1.04, 1.05])
    # (with no samples at all the marks are the steps)
    self.assertEqual(metrics.Timeline(1.0, 1.05, grid).ns.tolist(), metrics.ns(grid).tolist())

  def test_a_stretch_lasts_from_the_mark_that_begins_it_to_the_mark_that_ends_it(self):
    grid = metrics.make_grid(0.0, 0.05)
    line = metrics.Timeline(0.0, 0.05, grid, np.array([0.001, 0.0195, 0.032]))
    self.assertEqual(line.ns.tolist(), [0, 1_000_000, 10_000_000, 19_500_000, 20_000_000, 30_000_000, 32_000_000, 40_000_000, 50_000_000])
    mask = np.array([False, True, True, False, False, True, False, False, False])
    self.assertEqual(line.stretches(mask), [(1_000_000, 19_500_000), (30_000_000, 32_000_000)])
    self.assertEqual((line.longest(mask), line.longest(mask, through=True)), (0.0185, 0.0185))
    self.assertEqual((line.longest(np.zeros(9, dtype=bool)), line.longest(np.ones(9, dtype=bool))), (0.0, 0.05))

  def test_a_stretch_still_going_at_the_end_is_known_to_the_windows_end(self):
    """And where it is held to a longest time, it is not shorter than the steps that hold it, each in full."""
    grid = metrics.make_grid(0.0, 0.025)  # steps at 0, 10 and 20 ms; the window ends 5 ms after the last
    line = metrics.Timeline(0.0, 0.025, grid, np.array([0.004, 0.012, 0.023]))
    self.assertEqual(line.ns.tolist(), [0, 4_000_000, 10_000_000, 12_000_000, 20_000_000, 23_000_000])
    for name, mask, known, through in (("from a step", [0, 0, 1, 1, 1, 1], 0.015, 0.02), ("from a sample between two steps", [0, 0, 0, 1, 1, 1], 0.013, 0.013),
                                       ("from the last step", [0, 0, 0, 0, 1, 1], 0.005, 0.01),
                                       ("from a sample after the last step", [0, 0, 0, 0, 0, 1], 0.002, 0.002),
                                       ("the whole window", [1, 1, 1, 1, 1, 1], 0.025, 0.03)):
      with self.subTest(case=name):
        mask = np.array(mask, dtype=bool)
        self.assertEqual(line.stretches(mask)[-1][1], None)
        self.assertAlmostEqual(line.longest(mask), known, places=12)
        self.assertAlmostEqual(line.longest(mask, through=True), through, places=12)


class TestAnOutageLastsAsLongAsItsSourcesSay(unittest.TestCase):
  """How long steering or a request was away is counted between the samples that say so, not in steps: an outage
  from 1.001 s to 1.102 s lasts 101 ms and is over a limit of 100 ms, though ten steps hold it."""
  A = "a" * 40
  OUTAGES = (("out/wire/angle", "enable", "assist_off_below_limit_longest_s"), ("out/carControl", "latActive", "lat_active_lost_longest_s"),
             ("out/wire/accel", "enable", "long_active_lost_longest_s"))

  def setUp(self):
    self.t, self.clean = drive()
    self.sc = scenario("lane_keep", self.t, recorded_commit=self.A)

  def test_101_ms_are_over_the_limit_whatever_is_declared_and_whatever_the_baseline_had(self):
    for source, column, name in self.OUTAGES:
      with self.subTest(metric=name):
        cand = said_from(self.clean, source, column, 1.001, 1.102)
        ten_steps = metrics.truthy(metrics.held(Signals(cand), metrics.make_grid(*self.sc["window"]), *source.split("/", 1), column)) == 0
        self.assertEqual(int(ten_steps.sum()), 10)  # (the steps at 1.01 ... 1.10: a tenth of a second of them)
        result = evaluate(self.sc, self.clean, cand)
        self.assertAlmostEqual(metric(result, name)["candidate"], 0.101, places=9)
        self.assertIn(name, result["out_of_bounds"])
        self.assertEqual(check(result, name)["status"], "fail")
        # against a baseline that never lost it: no mode passes it, and declaring everything changes nothing
        self.assertNotIn("PASS", set(in_every_mode(self.sc, self.clean, cand).values()))
        plain, declared = by_declaration(in_every_mode(self.sc, self.clean, cand))
        self.assertEqual((plain, declared), ({"FAIL"}, {"FAIL"}))
        # against a baseline that lost it for 60 ms, inside the limit: the difference is within its tolerance, the limit is not met
        base = said_from(self.clean, source, column, 1.001, 1.061)
        against = evaluate(self.sc, base, cand)
        self.assertAlmostEqual(metric(against, name)["baseline"], 0.06, places=9)
        self.assertEqual((check(against, name)["baseline_status"], check(against, name)["status"], name in against["moved"]), ("pass", "fail", False))
        self.assertEqual(by_declaration(in_every_mode(self.sc, base, cand)), ({"FAIL"}, {"FAIL"}))

  def test_wherever_it_falls_between_the_steps(self):
    for source, column, name in self.OUTAGES:
      for start in (1.0, 1.001, 1.0049, 1.005, 1.0099):
        for lasts, over in ((0.101, True), (0.1, False), (0.1001, True), (0.091, False), (0.0999, False)):
          with self.subTest(metric=name, start=start, lasts=lasts):
            cand = said_from(self.clean, source, column, start, start + lasts)
            result = evaluate(self.sc, self.clean, cand, declared=EVERYTHING)
            self.assertAlmostEqual(metric(result, name)["candidate"], lasts, places=9)
            self.assertEqual((name in result["out_of_bounds"], result["verdict"]), (over, "FAIL" if over else "PASS"))

  def test_two_sources_end_one_outage_each_at_its_own_time(self):
    """Both channels off from 1.001 s; the torque channel is back at 1.0985 s, between two steps, and the angle
    channel stays off: assistance was away for 97.5 ms, and for 101.5 ms when the torque channel takes 4 ms more."""
    for back, lasts, over in ((1.0985, 0.0975, False), (1.1025, 0.1015, True)):
      with self.subTest(back=back):
        cand = said_from(self.clean, "out/wire/angle", "enable", 1.001, 3.0)
        cand = said_from(cand, "out/wire/torque", "enable", back, 3.0, 1.0)
        result = evaluate(self.sc, self.clean, cand, declared=EVERYTHING)
        self.assertAlmostEqual(metric(result, "assist_off_below_limit_longest_s")["candidate"], lasts, places=9)
        self.assertEqual("assist_off_below_limit_longest_s" in result["out_of_bounds"], over)

  def test_a_speed_that_is_not_a_number_does_not_cut_an_outage_in_two(self):
    """Steering is away from 0.95 s to 1.06 s, 110 ms. In between the car has a valid sample that gives no speed
    and one that is not valid: neither says the truck stood, and the outage is one."""
    for source, column, name in self.OUTAGES[:2]:
      # (the last column: the longer part of the outage where that sample says the truck stands, which it then does to the car's next valid sample)
      for no_speed, not_valid, if_it_stood in ((0.99, 1.0, 0.05), (0.9925, 0.9975, 0.06), (1.0, 1.01, 0.05), (0.97, 1.04, 0.08)):
        with self.subTest(metric=name, no_speed=no_speed, not_valid=not_valid):
          base = self.clean
          for at in (no_speed, not_valid):
            if abs(at * HZ - round(at * HZ)) > 1e-6:
              base = with_sample(base, "log/carState", at)
          base = copy(base)
          times = base["log/carState/t"]
          base["log/carState/vEgo"][np.abs(times - no_speed) < 1e-9] = np.nan
          base["log/carState/msgValid"][np.abs(times - not_valid) < 1e-9] = 0.0
          cand = said_from(base, source, column, 0.95, 1.06)
          result = evaluate(self.sc, base, cand)
          self.assertAlmostEqual(metric(result, name)["candidate"], 0.11, places=9)
          self.assertIn(name, result["out_of_bounds"])
          self.assertEqual(check(result, name)["status"], "fail")
          # (a recording with a speed that is no number is not judged, and the outage is reported all the same)
          self.assertIn("candidate: log/carState/vEgo is not finite", result["invalid"])
          self.assertEqual(set(in_every_mode(self.sc, base, cand).values()), {"INVALID"})
          # a speed the car vouches for, of a truck that stands, is one: steering away from a standing truck is no outage
          stood = copy(base)
          stood["log/carState/vEgo"][np.abs(times - no_speed) < 1e-9] = 0.0
          found = evaluate(self.sc, stood, said_from(stood, source, column, 0.95, 1.06))
          self.assertAlmostEqual(metric(found, name)["candidate"], if_it_stood, places=9)
          self.assertNotIn(name, found["out_of_bounds"])

  def test_one_that_runs_out_of_the_window_is_not_shorter_for_it(self):
    end = float(self.t[-1])
    for source, column, name in self.OUTAGES:
      for name_of, start, lasts in (("the last ten steps", end - 0.09, 0.1), ("the last eleven steps", end - 0.1, 0.11),
                                    ("from 1 ms after a step, ten steps hold it", end - 0.099, 0.1), ("from 1 ms before a step", end - 0.101, 0.11)):
        with self.subTest(metric=name, case=name_of):
          cand = said_from(self.clean, source, column, start, end + 1.0)
          result = evaluate(self.sc, self.clean, cand, declared=EVERYTHING)
          self.assertAlmostEqual(metric(result, name)["candidate"], lasts, places=9)
          self.assertEqual(name in result["out_of_bounds"], lasts > 0.1 + 1e-9)


class TestFiveSecondsInTheLaneWithoutABreak(unittest.TestCase):
  """Where the truck sat in its lane is judged only where it sat there for five seconds in one stretch, by the
  sources' own messages: seconds that only add up to five are not that, and a message between two steps that is
  not valid, or says the driver signalled or steered, ends the stretch though no step holds it."""
  A = "a" * 40
  COMMITS = {"baseline": "a" * 40, "candidate": "b" * 40}
  NOT_JUDGED = [f"{name} could not be judged (the recording, made by the baseline)" for name in ("lane_offset_abs_median_m", "lane_offset_abs_p95_m")]

  def setUp(self):
    self.t, self.clean = drive(12.0)
    self.sc = scenario("lane_keep", self.t, recorded_commit=self.A)

  def assisted(self, lo, hi):
    """Assisted from lo to hi and at no other time, in the recording and in the replay of it alike."""
    out = self.clean
    for prefix in ("log", "out"):
      for source in ("carControl", "wire/angle"):
        for at in (lo, hi):
          if abs(at * HZ - round(at * HZ)) > 1e-6:
            out = with_sample(out, f"{prefix}/{source}", at)
    out = copy(out)
    for prefix in ("log", "out"):
      for source, column in (("carControl", "latActive"), ("wire/angle", "enable")):
        at = out[f"{prefix}/{source}/t"]
        out[f"{prefix}/{source}/{column}"] = ((at >= lo - 1e-9) & (at < hi - 1e-9)).astype(float)
    return out

  def judged(self, arrays):
    result = evaluate(self.sc, arrays, arrays, commits=self.COMMITS)
    return result["recorded"]["lane_eligible_s"], bool(np.isfinite(result["recorded"]["lane_offset_abs_p95_m"])), result["verdict"], result["invalid"]

  def test_five_seconds_in_one_stretch_are_judged_and_two_stretches_of_three_are_not(self):
    seconds, known, verdict, invalid = self.judged(self.assisted(1.0, 7.0))
    self.assertEqual((round(seconds, 9), known, verdict, invalid), (6.0, True, "PASS", []))
    for column in ("leftBlinker", "rightBlinker", "steeringPressed"):
      with self.subTest(column=column):
        # six seconds of it with one second of the driver in the middle: three and two, and not five
        broken = said_from(self.assisted(1.0, 7.0), "log/carState", column, 4.0, 5.0, 1.0)
        self.assertEqual(int(metrics.Scene(Signals(broken), self.sc).grid.size), 1200)
        seconds, known, verdict, invalid = self.judged(broken)
        self.assertEqual((round(seconds, 9), known, verdict, invalid), (3.0, False, "INVALID", self.NOT_JUDGED))
        self.assertEqual(set(in_every_mode(self.sc, broken, broken).values()), {"INVALID"})

  def test_a_message_between_two_steps_ends_the_stretch(self):
    """Six seconds, and 3.002 s into them one message that is not valid, followed 4 ms later by a valid one: every
    step holds a valid message, and there are 600 of them."""
    whole = self.assisted(1.0, 7.0)
    for source, column, value in (("log/modelV2", "msgValid", 0.0), ("log/carState", "msgValid", 0.0), ("log/carState", "canValid", 0.0),
                                  ("log/carControl", "msgValid", 0.0), ("log/carState", "leftBlinker", 1.0), ("log/carState", "rightBlinker", 1.0),
                                  ("log/carState", "steeringPressed", 1.0), ("log/carControl", "latActive", 0.0), ("log/modelV2", "laneLeftProb", 0.2),
                                  ("log/carState", "msgValid", float("nan"))):
      for at in (4.002, 4.0005, 4.0055):
        with self.subTest(source=source, column=column, value=value, at=at):
          broken = said_from(whole, source, column, at, at + 0.004, value)
          steps = metrics.Scene(Signals(broken), self.sc).grid
          on_steps = Signals(broken).on(steps, *source.split("/", 1), column)
          self.assertTrue(np.array_equal(on_steps, Signals(whole).on(steps, *source.split("/", 1), column)))  # (no step holds it)
          seconds, known, verdict, invalid = self.judged(broken)
          self.assertEqual((round(seconds, 9), known, verdict), (round(at - 1.0, 9), False, "INVALID"))
          self.assertEqual([r for r in invalid if "lane_offset" in r], self.NOT_JUDGED)
      with self.subTest(source=source, column=column, control="the same two samples, saying what the others say"):
        same = said_from(whole, source, column, 4.002, 4.006, float(whole[f"{source}/{column}"][int(np.searchsorted(whole[f"{source}/t"], 4.0))]))
        self.assertEqual(self.judged(same)[1:], (True, "PASS", []))

  def test_two_samples_of_one_time_the_first_of_which_says_no(self):
    """Six seconds, and three seconds into them two samples of one source at one time: the blinker on in the
    first and off in the second. A step, and a moment between two, holds the second. The blinker was on."""
    whole = self.assisted(1.0, 7.0)
    for source, column, no, yes in (("log/carState", "leftBlinker", 1.0, 0.0), ("log/carState", "rightBlinker", 1.0, 0.0),
                                    ("log/carState", "steeringPressed", 1.0, 0.0), ("log/carState", "msgValid", 0.0, 1.0),
                                    ("log/carState", "canValid", 0.0, 1.0), ("log/carState", "vEgo", 5.0, 20.0),
                                    ("log/modelV2", "msgValid", 0.0, 1.0), ("log/modelV2", "laneLeftProb", 0.2, 0.9),
                                    ("log/carControl", "msgValid", 0.0, 1.0), ("log/carControl", "latActive", 0.0, 1.0)):
      for at in (4.0, 4.004, 4.0095, 3.5):
        with self.subTest(source=source, column=column, at=at):
          twice = whole if abs(at * HZ - round(at * HZ)) < 1e-6 else with_sample(whole, source, at)
          twice = with_second_sample(twice, source, at, **{column: yes})
          first = int(np.searchsorted(twice[f"{source}/t"], at, side="left"))
          self.assertEqual(twice[f"{source}/t"][first:first + 2].tolist(), [at, at])
          twice[f"{source}/{column}"][first] = no
          # (nothing that holds the last sample of a time sees it: not a step, and not a moment between two steps)
          t0, t1 = metrics.window_of(self.sc)
          prefix, name = source.split("/", 1)
          line = metrics.timeline(Signals(twice), t0, t1, metrics.make_grid(t0, t1), (prefix, name))
          self.assertTrue(np.array_equal(Signals(twice).on(line.t, prefix, name, column), Signals(whole).on(line.t, prefix, name, column)))
          seconds, known, verdict, invalid = self.judged(twice)
          self.assertEqual((round(seconds, 9), known, verdict, invalid), (round(max(at - 1.0, 7.0 - at), 9), False, "INVALID", self.NOT_JUDGED))
          self.assertEqual(set(in_every_mode(self.sc, twice, twice).values()), {"INVALID"})
          # the other way round, the second says no and the next sample yes again: no longer either
          other = copy(twice)
          other[f"{source}/{column}"][first], other[f"{source}/{column}"][first + 1] = yes, no
          self.assertEqual(self.judged(other)[1:3], (False, "INVALID"))
          # and two samples of one time that both say yes are no break
          both = copy(twice)
          both[f"{source}/{column}"][first] = yes
          self.assertEqual((round(self.judged(both)[0], 9), *self.judged(both)[1:]), (6.0, True, "PASS", []))

  def test_one_on_a_step_ends_it_as_well_and_one_outside_it_does_not(self):
    whole = self.assisted(1.0, 7.0)
    for at, seconds in ((4.0, 3.0), (3.99, 3.0), (2.5, 4.49), (7.5, 6.0), (0.5, 6.0)):
      with self.subTest(at=at):
        broken = said_from(whole, "log/modelV2", "msgValid", at, at + 0.01, 0.0)
        found, known, _, _ = self.judged(broken)
        self.assertEqual((round(found, 9), known), (seconds, seconds >= 5.0))

  def test_five_seconds_are_five_seconds_between_the_samples(self):
    for lo, hi, seconds in ((1.003, 6.003, 5.0), (1.003, 6.002, 4.999), (1.0, 6.0, 5.0), (1.009, 6.001, 4.992), (1.001, 6.0005, 4.9995),
                            (1.005, 6.0051, 5.0001)):
      with self.subTest(lo=lo, hi=hi):
        found, known, verdict, _ = self.judged(self.assisted(lo, hi))
        self.assertEqual((round(found, 9), known, verdict), (seconds, seconds >= 5.0, "PASS" if seconds >= 5.0 else "INVALID"))

  def test_the_offsets_are_of_every_step_it_sat_in_its_lane_at(self):
    """Two stretches, one of six seconds and one of two: the truck sat 0.5 m off in the short one, and that counts."""
    two = self.assisted(1.0, 11.0)
    two = said_from(two, "log/carState", "leftBlinker", 7.0, 9.0, 1.0)
    at = two["log/modelV2/t"]
    for column in ("laneLeftY", "laneRightY"):
      two["log/modelV2/" + column][at >= 9.0 - 1e-9] += 0.5
    found = metrics.recorded_metrics(Signals(two), self.sc)
    self.assertEqual(round(found["lane_eligible_s"], 9), 6.0)
    self.assertAlmostEqual(found["lane_offset_abs_p95_m"], 0.5, places=9)
    self.assertAlmostEqual(found["lane_offset_abs_median_m"], 0.0, places=9)


class TestWhatTheTruckTravelsBetweenTwoSteps(unittest.TestCase):
  """What the recorded truck travels is the speed the car said, for as long as it said it, by its own samples."""
  A = "a" * 40

  def creeping(self, start, gap=3.1985, creep=0.2, end=15.0):
    """A stop behind a vehicle `gap` ahead, at rest from 13.17 s; from `start` the recorded truck creeps on at a
    speed below the one it counts as moving at, to the window's end."""
    t, out = lead_stop(decel=1.8, speed=15.0, gap=gap)
    if abs(start * HZ - round(start * HZ)) > 1e-6:
      out = with_sample(out, "log/carState", start)
    out = copy(out)
    at = out["log/carState/t"]
    out["log/carState/vEgo"][at >= 13.17 - 1e-9] = 0.0
    out["log/carState/vEgo"][(at >= start - 1e-9) & (at <= end + 1e-9)] = creep
    for prefix in ("log", "out"):
      radar = out[f"{prefix}/radarState/t"] >= 13.17 - 1e-9
      out[f"{prefix}/radarState/lead0.dRel"][radar] = gap
      out[f"{prefix}/radarState/lead0.vRel"][radar] = 0.0
    return {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, end]}, out

  def test_a_creep_that_starts_between_two_steps_is_counted_from_where_it_starts(self):
    """3.1985 m at rest and 0.2 m/s from 14.005 s to 15 s: 0.199 m, which leaves less than the 3 m there have to be.
    The steps from 14.01 s on make 0.198 m of it."""
    self.assertLess(0.2, metrics.REST_SPEED)
    for start, crept in ((14.005, 0.199), (14.0, 0.2), (14.001, 0.1998), (14.0025, 0.1995), (14.0074, 0.19852), (14.0076, 0.19848), (14.009, 0.1982),
                         (14.01, 0.198)):
      with self.subTest(start=start):
        sc, arrays = self.creeping(start)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertEqual((scene.rest_ns, scene.gap, scene.hold_ns, scene.problems), (13_170_000_000, 3.1985, 15_000_000_000, []))
        strict = evaluate(sc, arrays, arrays, strict=True)
        self.assertAlmostEqual(metric(strict, "lead_gap_min_m")["candidate"], 3.1985 - crept, places=6)
        self.assertAlmostEqual(metric(strict, "lead_clearance_min_m")["candidate"], 0.1985 - crept, places=6)
        short = crept > 0.1985
        self.assertEqual(("lead_clearance_min_m" in strict["out_of_bounds"], strict["verdict"], strict["invalid"]), (short, "FAIL" if short else "PASS", []))
        # (the same build on both sides: known without --strict, and never a contact)
        self.assertEqual((evaluate(sc, arrays, arrays)["verdict"], metric(strict, "lead_contact")["candidate"]), ("PASS", 0.0))
        modes = in_every_mode(sc, arrays, arrays)
        self.assertEqual({v for (_, is_strict, release), v in modes.items() if is_strict and not release}, {"FAIL" if short else "PASS"})

  def test_every_stretch_counts_at_the_speed_the_car_said_for_it(self):
    t, clean = drive(10.0, 20.0)
    sc = scenario("lane_keep", t)
    slow = with_sample(clean, "log/carState", 5.004, vEgo=10.0)   # 10 m/s from 5.004 s to the next sample at 5.01 s
    slow = with_sample(slow, "log/carState", 7.0025, vEgo=0.0)    # and at rest from 7.0025 s to 7.01 s
    slow = with_sample(slow, "log/carState", 8.001, vEgo=-3.0)    # (never backwards)
    slow = with_sample(slow, "log/carState", 9.003, vEgo=50.0, msgValid=0.0)  # (and not by a message that is not valid)
    scene = metrics.Scene(Signals(slow), sc)
    grid = scene.grid
    at = lambda s: int(np.searchsorted(grid, s - 1e-9))  # noqa: E731
    self.assertAlmostEqual(scene.travelled[at(5.0)], 100.0, places=9)
    self.assertAlmostEqual(scene.travelled[at(5.01)], 100.0 + 20.0 * 0.004 + 10.0 * 0.006, places=9)
    self.assertAlmostEqual(scene.travelled[at(7.01)] - scene.travelled[at(7.0)], 20.0 * 0.0025, places=9)
    self.assertAlmostEqual(scene.travelled[at(8.01)] - scene.travelled[at(8.0)], 20.0 * 0.001, places=9)
    self.assertAlmostEqual(scene.travelled[at(9.01)] - scene.travelled[at(9.0)], 20.0 * 0.01, places=9)
    # between any two moments, as at the steps
    self.assertAlmostEqual(scene.covered(5_002_000_000, 5_007_000_000), 20.0 * 0.002 + 10.0 * 0.003, places=9)
    self.assertAlmostEqual(scene.travelled_at(5_007_000_000) - scene.travelled_at(5_000_000_000), 20.0 * 0.004 + 10.0 * 0.003, places=9)
    self.assertEqual((scene.covered(6_000_000_000, 6_000_000_000), scene.covered(6_000_000_000, 5_000_000_000)), (0.0, 0.0))
    # (a clean recording on the raster travels what its steps say)
    even = metrics.Scene(Signals(clean), sc)
    self.assertTrue(np.allclose(even.travelled, 20.0 * even.grid, atol=1e-9))


class TestALaterRadarDoesNotTakeBackAnEarlierOne(unittest.TestCase):
  """A stop behind a vehicle is judged by what the radar showed of it up to where the judging ends. Where the
  vehicle was later, once the driver had taken over and stopped the truck, is not room the build had."""
  A = "a" * 40

  def taken_over(self, later=6.0, rest_valid=1.0):
    """6 m/s; the system brakes at 1 m/s2 from 0.5 s; the driver takes over at 3.0 s with the vehicle 2 m ahead and
    stops the truck by 5.0 s. By then the vehicle has moved on and is `later` metres ahead."""
    t, out = drive(8.0, 6.0)
    v = np.where(t < 0.5, 6.0, np.where(t < 3.0 - 1e-9, 6.0 - (t - 0.5), 3.5 - 1.5 * (t - 3.0)))
    v[t >= 5.0 - 1e-9] = 0.0
    driver = t >= 3.0 - 1e-9
    out["log/carState/vEgo"] = v
    out["log/carState/aEgo"] = np.where((t >= 0.5) & ~driver, -1.0, np.where(driver & (t < 5.0), -1.5, 0.0))
    out["log/carState/brakePressed"] = driver.astype(float)
    left = np.concatenate((np.cumsum(v[::-1])[::-1][1:], [0.0])) / HZ
    at_takeover = left[int(np.searchsorted(t, 3.0 - 1e-9))]
    for prefix in ("log", "out"):
      asked = np.where((t >= 0.5) & ~driver, -1.0, 0.0)
      out[f"{prefix}/carControl/accel"], out[f"{prefix}/wire/accel/cmd"], out[f"{prefix}/longitudinalPlan/aTarget"] = asked.copy(), asked.copy(), asked.copy()
      out[f"{prefix}/carControl/longActive"], out[f"{prefix}/wire/accel/enable"] = (~driver).astype(float), (~driver).astype(float)
      out[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
      moved_on = np.clip(2.0 + (later - 2.0) * (t - 3.0) / 2.0, min(2.0, later), max(2.0, later))
      out[f"{prefix}/radarState/lead0.dRel"] = np.where(~driver, 2.0 + (left - at_takeover), moved_on)
      out[f"{prefix}/radarState/lead0.vRel"] = np.where(~driver, -v, 0.0)
      out[f"{prefix}/radarState/msgValid"] = np.where(np.abs(t - 5.0) < 1e-9, rest_valid, 1.0)
    return t, out

  def judged(self, arrays, t, end, **more):
    sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, end], **more}
    found = metrics.build_metrics(Signals(arrays), sc, {"min_stop_gap_m": compare.BOUNDS["stopped_lead"]["min_stop_gap_m"]})
    names = ("lead_gap_min_m", "lead_clearance_min_m", "lead_contact", "required_decel_peak", "onset_ttc_s", "brake_missing")
    return sc, {name: found.get(name) for name in names}

  def test_the_window_that_ends_before_the_rest_and_the_one_that_holds_it_say_the_same(self):
    t, arrays = self.taken_over()
    sc_short, short = self.judged(arrays, t, 4.9)
    sc_long, long = self.judged(arrays, t, 6.0)
    scenes = [metrics.Scene(Signals(arrays), sc) for sc in (sc_short, sc_long)]
    self.assertEqual([(s.takeover_ns, s.rest_ns, s.gap, s.problems) for s in scenes],
                     [(3_000_000_000, None, None, []), (3_000_000_000, 5_000_000_000, None, [])])
    self.assertEqual(short, long)
    self.assertEqual((long["lead_gap_min_m"], long["lead_clearance_min_m"], long["lead_contact"]), (2.0, -1.0, 0.0))
    self.assertGreater(long["required_decel_peak"], 3.0)  # (3.5 m/s with 2 m left, a metre short of the gap to keep)
    modes = [in_every_mode(sc, arrays, arrays) for sc in (sc_short, sc_long)]
    self.assertEqual(modes[0], modes[1])
    for sc in (sc_short, sc_long):
      strict = evaluate(sc, arrays, arrays, strict=True)
      self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))
      self.assertLessEqual({"lead_clearance_min_m", "required_decel_peak"}, set(strict["out_of_bounds"]))
      # (the same build on both sides: known, and no reason to fail without --strict)
      self.assertEqual(evaluate(sc, arrays, arrays)["verdict"], "PASS")
      # a build that brakes later than the recording build is worse, and fails without --strict too
      later = copy(arrays)
      for name in ("carControl/accel", "wire/accel/cmd"):
        later[f"out/{name}"][later[f"out/{name.rsplit('/', 1)[0]}/t"] < 1.5] = 0.0
      self.assertEqual(evaluate(sc, arrays, later, declared=EVERYTHING)["verdict"], "FAIL")

  def test_where_the_vehicle_was_later_changes_nothing(self):
    t, arrays = self.taken_over()
    _, reference = self.judged(arrays, t, 6.0)
    for name, other in (("further off", self.taken_over(later=30.0)[1]), ("where it was", self.taken_over(later=2.0)[1]),
                        ("nearer", self.taken_over(later=0.5)[1]),
                        ("in a message that is not valid at the rest", self.taken_over(rest_valid=0.0)[1])):
      for end in (4.9, 6.0, 7.5):
        with self.subTest(case=name, end=end):
          sc, found = self.judged(other, t, end)
          self.assertEqual(found, reference)
          self.assertEqual(metrics.Scene(Signals(other), sc).problems, [])
          self.assertEqual(evaluate(sc, other, other, strict=True)["invalid"], [])
    # gone from the radar once the driver has taken over: the same again
    gone = copy(arrays)
    for prefix in ("log", "out"):
      gone[f"{prefix}/radarState/lead0.status"][gone[f"{prefix}/radarState/t"] > 3.0 + 1e-9] = 0.0
    self.assertEqual(self.judged(gone, t, 6.0)[1], reference)

  def test_a_gap_the_manifest_names_does_not_take_it_back_either(self):
    """With stop_gap_m the room is reckoned back from the rest. The 2 m the radar showed at the takeover are an
    observation all the same."""
    t, arrays = self.taken_over()
    sc, found = self.judged(arrays, t, 6.0, stop_gap_m=6.0)
    self.assertEqual((found["lead_gap_min_m"], found["lead_clearance_min_m"]), (2.0, -1.0))
    self.assertIn("lead_clearance_min_m", evaluate(sc, arrays, arrays, strict=True)["out_of_bounds"])

  def test_a_nearer_range_on_the_way_to_a_stop_of_the_systems_own_is_kept(self):
    """No takeover: the system stops 6 m behind the vehicle. One valid message on the way showed it 2 m ahead."""
    t, clean = lead_stop(decel=1.8, speed=15.0, gap=6.0)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    reference = evaluate(sc, clean, clean, strict=True)
    far = metric(reference, "lead_gap_min_m")["candidate"]  # (a little under 6 m: the truck is at rest below REST_SPEED and rolls out)
    self.assertEqual((reference["verdict"], round(far, 2)), ("PASS", 6.0))
    for name, at, flags, kept in (("on a step", 11.0, {}, True), ("between two steps", 11.004, {}, True),
                                  ("in a message that is not valid", 11.004, {"msgValid": 0.0}, False),
                                  ("after the truck came to rest", 14.004, {}, False)):
      with self.subTest(case=name):
        near = clean
        for prefix in ("log", "out"):
          near = with_second_sample(near, f"{prefix}/radarState", at, **{"lead0.dRel": 2.0, "lead0.vRel": 0.0, **flags})
          # (and the message after it says again what the one before it said)
          i = int(np.searchsorted(near[f"{prefix}/radarState/t"], at, side="right"))
          near = with_second_sample(near, f"{prefix}/radarState", at + 0.001, **{k.rsplit("/", 1)[1]: near[k][i - 2] for k in near
                                                                               if k.startswith(f"{prefix}/radarState/") and not k.endswith("/t")})
        result = evaluate(sc, near, near, strict=True)
        self.assertEqual(metric(result, "lead_gap_min_m")["candidate"], 2.0 if kept else far)
        self.assertEqual(("lead_clearance_min_m" in result["out_of_bounds"], result["verdict"]), (kept, "FAIL" if kept else "PASS"))


class TestWhatIsAskedForAfterTheStop(unittest.TestCase):
  """What a build asks for after the truck came to rest is what it sends after that moment, by its own samples:
  a request made 4 ms after the rest and let go 10 ms later is on no step after the one that first knows of the
  rest, and it is held to the limits of what follows a stop all the same."""
  A = "a" * 40
  COMMITS = {"baseline": "a" * 40, "candidate": "b" * 40}
  NAMES = ("accel_request_departure_min", "wire_accel_departure_min")
  CHANNELS = {"accel_request_departure_min": ("out/carControl", "longActive", "accel"), "wire_accel_departure_min": ("out/wire/accel", "enable", "cmd")}

  def green(self, rest=3.001):
    """A truck that rolls up to a green light and is at rest from `rest`; the recording build, and the baseline
    with it, let go of the request at 3.0 s and ask for nothing after it."""
    t, out = drive(6.0, 5.0)
    out["log/carState/vEgo"] = np.clip(5.0 - 2.0 * np.clip(t - 0.7, 0.0, None), 0.5, None)
    if abs(rest * HZ - round(rest * HZ)) > 1e-6:
      out = with_sample(out, "log/carState", rest)
    out["log/carState/vEgo"][out["log/carState/t"] >= rest - 1e-9] = 0.0
    for prefix in ("log", "out"):
      out[f"{prefix}/wire/accel/enable"][out[f"{prefix}/wire/accel/t"] >= 3.0 - 1e-9] = 0.0
      out[f"{prefix}/carControl/longActive"][out[f"{prefix}/carControl/t"] >= 3.0 - 1e-9] = 0.0
    return scenario("green_light", t, recorded_commit=self.A), out

  def asks(self, arrays, lo, hi, value=-0.2, names=NAMES):
    out = arrays
    for name in names:
      source, flag, column = self.CHANNELS[name]
      out = said_from(out, source, flag, lo, hi, 1.0)
      out[f"{source}/{column}"][(out[f"{source}/t"] >= lo - 1e-9) & (out[f"{source}/t"] < hi - 1e-9)] = value
    return out

  def reasons(self, names=NAMES):
    return [f"{name} could not be judged (the baseline): for a release no declaration stands in for it" for name in names]

  def judged(self, sc, base, cand, **more):
    result = evaluate(sc, base, cand, commits=self.COMMITS, **more)
    return {name: (check(result, name)["baseline_status"], check(result, name)["status"]) for name in self.NAMES}, result

  def test_a_request_made_after_the_rest_and_gone_before_the_second_step_is_held_to_its_limit(self):
    """At rest from 3.001 s. The candidate alone asks for -0.2 m/s2 from 3.005 s to 3.015 s: the step at 3.01 s
    holds it, and that step is the one that first knows of the rest."""
    sc, base = self.green()
    cand = self.asks(base, 3.005, 3.015)
    scene = metrics.Scene(Signals(cand), sc)
    self.assertEqual((scene.rest_ns, float(scene.grid[scene.eval_end])), (3_001_000_000, 3.01))
    rows, _ = self.judged(sc, base, base, release=True)
    self.assertEqual(set(rows.values()), {("not applicable", "not applicable")})
    for declared in ((), EVERYTHING):
      with self.subTest(declared=bool(declared)):
        rows, result = self.judged(sc, base, cand, release=True, declared=declared)
        self.assertEqual(set(rows.values()), {("not applicable", "pass")})
        self.assertEqual([check(result, name)["candidate"] for name in self.NAMES], [-0.2, -0.2])
        self.assertEqual((result["verdict"], result["invalid"]), ("INVALID", self.reasons()))
        # (without a release the limit applies to the candidate, which meets it)
        rows, plain = self.judged(sc, base, cand, declared=declared)
        self.assertEqual((set(rows.values()), plain["verdict"], plain["invalid"]), ({("not applicable", "pass")}, "PASS", []))
    # past the limit it fails wherever a limit can fail
    hard = self.asks(base, 3.005, 3.015, value=-3.0)
    rows, result = self.judged(sc, base, hard, declared=EVERYTHING)
    self.assertEqual((set(rows.values()), result["verdict"]), ({("not applicable", "fail")}, "FAIL"))
    self.assertLessEqual(set(self.NAMES), set(result["out_of_bounds"]))
    # and with the baseline asking for the same there is a baseline to hold it against: a release is judged
    rows, result = self.judged(sc, cand, cand, release=True)
    self.assertEqual((set(rows.values()), result["verdict"], result["invalid"]), ({("pass", "pass")}, "PASS", []))

  def test_wherever_the_rest_and_the_request_fall_between_the_steps(self):
    for rest, lo, hi, after in ((3.001, 3.005, 3.015, True), (3.001, 3.002, 3.012, True), (3.001, 3.0011, 3.0111, True), (3.004, 3.005, 3.015, True),
                                (3.009, 3.0095, 3.0195, True), (3.0, 3.001, 3.009, True), (3.0, 3.005, 3.015, True), (3.001, 3.012, 3.022, True),
                                (3.008, 3.005, 3.015, True),      # made before the rest, and sent again after it (the frame at 3.01 s)
                                (3.001, 3.0, 3.0005, False),      # gone before the rest
                                (3.001, 2.995, 3.001, False),     # let go at the very moment
                                (3.008, 3.005, 3.0095, False)):   # made before the rest and not sent again after it: the approach's
      with self.subTest(rest=rest, lo=lo, hi=hi):
        sc, base = self.green(rest)
        cand = self.asks(base, lo, hi)
        self.assertEqual(metrics.Scene(Signals(cand), sc).rest_ns, int(round(rest * 1e9)))
        rows, result = self.judged(sc, base, cand, release=True, declared=EVERYTHING)
        self.assertEqual(set(rows.values()), {("not applicable", "pass" if after else "not applicable")})
        self.assertEqual([r for r in result["invalid"] if "departure_min could not be judged" in r], self.reasons() if after else [])
        # (a request that comes and goes between two steps, on none of them, is refused for that by itself: nothing
        # is judged on a command no step sees. One that a step holds is refused for the baseline it lacks alone.)
        unseen = [r for r in result["invalid"] if "between two steps of the comparison" in r]
        on_a_step = -(-int(round(lo * 1e9)) // 10_000_000) * 10_000_000 < int(round(hi * 1e9))  # (a step at or after it begins, before it ends)
        self.assertEqual((bool(unseen), result["invalid"]), (not on_a_step, unseen + (self.reasons() if after else [])))
        self.assertEqual(result["verdict"], "INVALID" if after or unseen else "PASS")
        # whichever part it is of, it is asked for in the window and held to the limit of the whole of it
        hard = self.asks(base, lo, hi, value=-3.0)
        found = metrics.build_metrics(Signals(hard), sc, {})
        self.assertEqual(min(v for k, v in found.items() if k in ("wire_accel_min", "wire_accel_departure_min") and np.isfinite(v)), -3.0)
        self.assertEqual(evaluate(sc, base, hard, commits=self.COMMITS, declared=EVERYTHING)["verdict"], "INVALID" if unseen else "FAIL")

  def test_each_channel_by_itself(self):
    sc, base = self.green()
    for name in self.NAMES:
      with self.subTest(channel=name):
        cand = self.asks(base, 3.005, 3.015, names=(name,))
        rows, result = self.judged(sc, base, cand, release=True, declared=EVERYTHING)
        self.assertEqual(rows, {n: ("not applicable", "pass" if n == name else "not applicable") for n in self.NAMES})
        self.assertEqual((result["verdict"], result["invalid"]), ("INVALID", self.reasons((name,))))

  def test_a_message_that_is_not_valid_asks_for_nothing(self):
    sc, base = self.green()
    cand = self.asks(base, 3.005, 3.015)
    for source in ("out/carControl", "out/wire/accel"):
      at = cand[f"{source}/t"]
      cand[f"{source}/msgValid"][(at >= 3.005 - 1e-9) & (at < 3.015 - 1e-9)] = 0.0
    found = metrics.build_metrics(Signals(cand), sc, {})
    self.assertTrue(all(np.isnan(found[name]) for name in self.NAMES))


class TestNothingIsSentBetweenTheApproachAndWhatFollowsIt(unittest.TestCase):
  """The approach ends at the moment of the rest or takeover, and what follows it begins there. Where that moment
  lies after the window's last step, no step knows of it: what a build sends between that step and the moment is
  the approach's, and is held to its limits like everything else it sends in the window."""
  COMMITS = {"baseline": "a" * 40, "candidate": "b" * 40}
  LIMITED = ("accel_request_min", "wire_accel_min", "accel_request_departure_min", "wire_accel_departure_min")

  def green(self, end, moment, how):
    """A green light. Both builds ask for -0.9 m/s2 from 9.9 s on. At `moment`, after the last step of a window
    that ends at `end`, the driver takes over (named by the manifest, or found in the recording) or the car says
    it stands."""
    t, out = drive(10.03, 5.0)
    for prefix in ("log", "out"):
      for source, column in (("carControl", "accel"), ("wire/accel", "cmd")):
        out[f"{prefix}/{source}/{column}"][out[f"{prefix}/{source}/t"] >= 9.9 - 1e-9] = -0.9
    says = {"vEgo": 0.0} if how == "rest" else {"brakePressed": 1.0}
    if abs(moment * HZ - round(moment * HZ)) > 1e-6:
      out = with_sample(out, "log/carState", moment, **says)
    else:  # (on the raster: the sample that is there says it)
      for column, value in says.items():
        out[f"log/carState/{column}"][np.abs(out["log/carState/t"] - moment) < 1e-9] = value
    sc = {**scenario("green_light", t), "window": [0.0, end], **({"takeover_t": moment} if how == "named takeover" else {})}
    return sc, out

  def test_a_request_between_the_last_step_and_a_takeover_after_it_is_held_to_the_limit(self):
    """The window ends at 10.009 s and the driver takes over at 10.006 s. The candidate alone asks for -1.1 m/s2 in
    one frame at 10.004 s, with -0.9 on either side of it: more braking than a green light allows."""
    sc, base = self.green(10.009, 10.006, "named takeover")
    scene = metrics.Scene(Signals(base), sc)
    self.assertEqual((scene.takeover_ns, scene.eval_ns, float(scene.grid[scene.eval_end]), float(scene.grid[-1]), scene.problems),
                     (10_006_000_000, 10_006_000_000, 10.0, 10.0, []))
    cand = base
    for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
      cand = with_sample(cand, source, 10.004, **{column: -1.1})
    result = evaluate(sc, base, cand, commits=self.COMMITS)
    self.assertEqual([metric(result, name)["candidate"] for name in ("accel_request_min", "wire_accel_min")], [-1.1, -1.1])
    self.assertEqual([metric(result, name)["baseline"] for name in ("accel_request_min", "wire_accel_min")], [-0.9, -0.9])
    self.assertEqual((result["out_of_bounds"], result["verdict"], result["invalid"]), (["accel_request_min", "wire_accel_min"], "FAIL", []))
    # whatever is declared, and with or without --strict; a release has no baseline that made the recording here
    modes = in_every_mode(sc, base, cand)
    self.assertEqual({v for (_, _, release), v in modes.items() if not release}, {"FAIL"})
    self.assertNotIn("PASS", set(modes.values()))

  def test_wherever_the_window_ends_and_the_moment_and_the_request_fall(self):
    for how in ("named takeover", "takeover", "rest"):
      for end, moment in ((10.009, 10.006), (10.009, 10.001), (10.0095, 10.009), (10.005, 10.004), (10.002, 10.002), (10.009, 10.0)):
        for at in (9.994, 10.0, 10.0005, moment - 0.001, moment, moment + 0.001, end):
          at = round(at, 9)
          if not 9.99 < at <= end:
            continue
          with self.subTest(how=how, end=end, moment=moment, at=at):
            sc, base = self.green(end, moment, how)
            scene = metrics.Scene(Signals(base), sc)
            self.assertEqual((scene.eval_ns, scene.problems), (int(round(moment * 1e9)), []))
            cand = base
            for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
              on_raster = abs(at * HZ - round(at * HZ)) < 1e-6
              cand = with_sample(cand, source, at, **{column: -1.1}) if not on_raster else cand
              if on_raster:
                cand = copy(cand)
                cand[f"{source}/{column}"][np.abs(cand[f"{source}/t"] - at) < 1e-9] = -1.1
                cand = with_sample(cand, source, at + 0.0002, **{column: -0.9}) if at + 0.0002 <= end else cand
            found = metrics.build_metrics(Signals(cand), sc, {})
            # it is in the window, and so in one part of it or the other: before the moment or at it the approach's, after it what follows
            approach = min(found["accel_request_min"], found["wire_accel_min"])
            after = np.nanmin([found["accel_request_departure_min"], found["wire_accel_departure_min"], np.inf])
            self.assertEqual(min(approach, after), -1.1)
            self.assertEqual((found["accel_request_min"], found["wire_accel_min"]), (-1.1, -1.1) if at <= max(moment, 10.0) else (-0.9, -0.9))
            result = evaluate(sc, base, cand, commits=self.COMMITS, declared=EVERYTHING)
            self.assertTrue(set(result["out_of_bounds"]) & set(self.LIMITED))
            self.assertIn(result["verdict"], ("FAIL", "INVALID"))  # (INVALID: a command no step sees, outside its tolerance, is refused for that)
            self.assertEqual(result["verdict"] == "INVALID", any("no step sees" in reason for reason in result["invalid"]))


class TestTheTruckWasAsFastAsTheCarSaidWhenTheRadarSawTheVehicle(unittest.TestCase):
  """The braking a vehicle ahead calls for is not judged below walking pace. How fast the truck was when the radar
  saw the vehicle is what the car said last at that moment: a sample it sent afterwards, once the driver had taken
  over, does not take the observation out of what is judged."""
  A = "a" * 40

  def seen_once(self, radar_at=3.001, takeover_at=3.002, slower_at=3.01, before=3.01, slower=2.99):
    """The truck at `before` m/s. One message of the radar shows a vehicle 4 m ahead, closing at 3.01 m/s. The
    driver takes over, and from `slower_at` the car says `slower` m/s."""
    t, out = drive(8.0, before)
    for at in (takeover_at, slower_at):
      if abs(at * HZ - round(at * HZ)) > 1e-6:
        out = with_sample(out, "log/carState", at)
    out = copy(out)
    times = out["log/carState/t"]
    out["log/carState/vEgo"][times >= slower_at - 1e-9] = slower
    out["log/carState/brakePressed"][times >= takeover_at - 1e-9] = 1.0
    for prefix in ("log", "out"):
      out = with_second_sample(out, f"{prefix}/radarState", radar_at, **{"lead0.status": 1.0, "lead0.dRel": 4.0, "lead0.vRel": -3.01})
      i = int(np.searchsorted(out[f"{prefix}/radarState/t"], radar_at, side="right"))
      if out[f"{prefix}/radarState/t"][i - 2] == radar_at:  # (on the raster: the sample that was there is the one that shows it)
        for key in [k for k in out if k.startswith(f"{prefix}/radarState/")]:
          out[key] = np.delete(out[key], i - 2)
      for source, flag in (("carControl", "longActive"), ("wire/accel", "enable")):
        out[f"{prefix}/{source}/{flag}"][out[f"{prefix}/{source}/t"] >= takeover_at + 0.008 - 1e-9] = 0.0
    return {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, 6.0]}, out

  def test_a_slower_sample_after_the_takeover_does_not_take_the_observation_back(self):
    """Radar at 3.001 s, takeover at 3.002 s, and the car's sample at 3.010 s says 2.99 m/s: the step at 3.01 s is
    the one the observation counts for, and it holds that sample. The truck was doing 3.01 m/s."""
    sc, arrays = self.seen_once()
    scene = metrics.Scene(Signals(arrays), sc)
    self.assertEqual((scene.takeover_ns, scene.rest_ns, float(scene.grid[scene.eval_end]), float(scene.v[scene.eval_end]), scene.problems),
                     (3_002_000_000, None, 3.01, 2.99, []))
    self.assertEqual(scene.speed_at(np.array([3_001_000_000, 3_002_000_000, 3_009_999_999, 3_010_000_000])).tolist(), [3.01, 3.01, 3.01, 2.99])
    strict = evaluate(sc, arrays, arrays, strict=True)
    self.assertAlmostEqual(metric(strict, "onset_ttc_s")["candidate"], 4.0 / 3.01, places=9)
    self.assertAlmostEqual(metric(strict, "required_decel_peak")["candidate"], 3.01 ** 2 / (2.0 * (4.0 - 3.0)), places=9)
    self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))
    self.assertLessEqual({"onset_ttc_s", "required_decel_peak"}, set(strict["out_of_bounds"]))
    self.assertEqual({v for (_, is_strict, release), v in in_every_mode(sc, arrays, arrays).items() if is_strict and not release}, {"FAIL"})
    # and it is what a truck that stays at 3.01 m/s is judged as, number for number
    _, steady = self.seen_once(slower=3.01)
    reference = evaluate(sc, steady, steady, strict=True)
    for name in ("onset_ttc_s", "required_decel_at_onset", "required_decel_peak", "lead_gap_min_m", "lead_clearance_min_m"):
      self.assertEqual(metric(strict, name)["candidate"], metric(reference, name)["candidate"])

  def test_wherever_the_three_fall_between_the_steps(self):
    for radar_at, takeover_at, slower_at in ((3.001, 3.002, 3.01), (3.0005, 3.0015, 3.0025), (3.0, 3.002, 3.004), (3.004, 3.005, 3.006),
                                             (3.009, 3.0095, 3.01), (3.011, 3.012, 3.02), (3.001, 3.001, 3.0011), (3.001, 3.0085, 3.009)):
      with self.subTest(radar_at=radar_at, takeover_at=takeover_at, slower_at=slower_at):
        sc, arrays = self.seen_once(radar_at, takeover_at, slower_at)
        self.assertEqual(metrics.Scene(Signals(arrays), sc).takeover_ns, int(round(takeover_at * 1e9)))
        strict = evaluate(sc, arrays, arrays, strict=True)
        self.assertAlmostEqual(metric(strict, "onset_ttc_s")["candidate"], 4.0 / 3.01, places=9)
        self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))
        self.assertLessEqual({"onset_ttc_s", "required_decel_peak"}, set(strict["out_of_bounds"]))

  def test_a_truck_the_car_said_was_slower_when_the_radar_saw_it_is_not_judged(self):
    """The speed below which nothing is judged is what it was. A sample that says 2.99 m/s before the radar's
    message, or at its very moment, is how fast the truck was then."""
    for radar_at, takeover_at, slower_at in ((3.001, 3.002, 3.0005), (3.001, 3.002, 3.001), (3.004, 3.005, 3.0), (3.011, 3.012, 3.01)):
      with self.subTest(radar_at=radar_at, slower_at=slower_at):
        sc, arrays = self.seen_once(radar_at, takeover_at, slower_at)
        strict = evaluate(sc, arrays, arrays, strict=True)
        self.assertEqual((check(strict, "onset_ttc_s")["status"], check(strict, "required_decel_peak")["status"]), ("not judged", "not judged"))
        self.assertEqual((strict["verdict"], strict["out_of_bounds"]), ("INVALID", []))
        self.assertIn("onset_ttc_s could not be judged (the candidate)", strict["invalid"])


class TestABuildThatBrakesHarderDoesNotTravelBackwards(unittest.TestCase):
  """What a build travels is the recorded truck's travel, and what its own request puts it ahead or behind by. The
  recorded travel is counted by the car's own samples. A build that brakes harder than the recording stands where
  the recorded truck stood, also between two steps, and is not taken back over ground the truck never covered."""
  A = "a" * 40
  STANDS, FIRST, SECOND, END = 15.4, (15.5, 16.5), (16.6, 17.0), 17.5

  def crept(self, standing_after=0.005, harder=0.29, second=0.02, spare=0.006):
    """A stop behind a standing vehicle, `spare` m short of the gap that has to stay free once the truck stands.
    Then it creeps twice. For a second the car says 0.01 m/s at every step, and 0 m/s from `standing_after` s into
    the step to the next (None: 0.01 m/s throughout); both builds brake `harder` m/s2 harder than the recording
    through that second. Then for 0.4 s at `second` m/s, with both builds asking what the recording had."""
    t, out = lead_stop(decel=1.0, speed=10.0, gap=3.0)
    sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, self.END]}
    scene = metrics.Scene(Signals(out), sc)
    rest, gap = int(scene.rest_ns or 0), float(scene.gap or 0.0)
    rolled = scene.covered(rest, int(self.STANDS * 1e9))  # from the moment it is at rest to where it stands
    for prefix in ("log", "out"):
      out[f"{prefix}/radarState/lead0.dRel"] = out[f"{prefix}/radarState/lead0.dRel"] + (3.0 + spare) - (gap - rolled)
    if standing_after is not None:
      for k in range(100):
        out = with_sample(out, "log/carState", round(self.FIRST[0] + k / HZ + standing_after, 4), vEgo=0.0)
    out = copy(out)
    at = out["log/carState/t"]
    on_raster = np.abs(at * HZ - np.round(at * HZ)) < 1e-6
    out["log/carState/vEgo"][(at >= self.FIRST[0] - 1e-9) & (at < self.FIRST[1] - 1e-9) & on_raster] = 0.01
    out["log/carState/vEgo"][(at >= self.SECOND[0] - 1e-9) & (at < self.SECOND[1] - 1e-9)] = second
    for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
      sent = out[f"{source}/t"]
      out[f"{source}/{column}"][(sent >= self.FIRST[0] - 1e-9) & (sent < self.FIRST[1] - 1e-9)] -= harder
    return sc, out

  def test_the_fixture(self):
    sc, arrays = self.crept()
    scene = metrics.Scene(Signals(arrays), sc)
    moments = [int(round(s * 1e9)) for s in (self.STANDS, self.FIRST[1], self.END)]
    self.assertAlmostEqual(float(scene.gap or 0.0) - scene.covered(int(scene.rest_ns or 0), moments[0]), 3.006, places=9)
    self.assertAlmostEqual(scene.covered(moments[0], moments[1]), 0.005, places=9)   # 0.01 m/s for half of each of a hundred steps
    self.assertAlmostEqual(scene.covered(moments[1], moments[2]), 0.008, places=9)
    self.assertEqual((scene.depart, scene.hold_ns, scene.problems), (len(scene.grid), moments[2], []))
    # (the approach itself is within every limit: what decides is the gap)
    sc, arrays = self.crept(harder=0.0, second=0.0, standing_after=None, spare=0.02)
    clean = evaluate(sc, arrays, arrays, strict=True)
    self.assertEqual((clean["verdict"], clean["out_of_bounds"], clean["invalid"]), ("PASS", [], []))

  def test_the_second_creep_takes_it_into_the_gap_however_hard_it_braked_in_the_first(self):
    """6 mm to spare. The recorded truck creeps 5 mm and then 8 mm. A build that brakes 0.29 m/s2 harder through the
    first creep travels less of it, at best none: the 8 mm that follow take it 2 mm into the gap."""
    for harder in (0.0, 0.15, 0.29, 1.0, 3.0):
      with self.subTest(harder=harder):
        sc, arrays = self.crept(harder=harder)
        strict = evaluate(sc, arrays, arrays, strict=True)
        clearance = metric(strict, "lead_clearance_min_m")["candidate"]
        self.assertLessEqual(clearance, 0.006 - 0.008 + 1e-9)
        self.assertGreaterEqual(clearance, 0.006 - 0.013 - 1e-9)  # (and no further than the recorded truck, which braked less)
        self.assertEqual((strict["out_of_bounds"], strict["verdict"], strict["invalid"]), (["lead_clearance_min_m"], "FAIL", []))
        if harder < 0.3:  # (a build that made the recording and asks for something else in its replay is not judged: fidelity)
          self.assertEqual({v for (_, is_strict, release), v in in_every_mode(sc, arrays, arrays).items() if is_strict and not release}, {"FAIL"})

  def test_wherever_the_truck_stands_within_the_step(self):
    for standing_after in (0.005, 0.001, 0.009, 0.0025):
      with self.subTest(standing_after=standing_after):
        sc, arrays = self.crept(standing_after=standing_after)
        scene = metrics.Scene(Signals(arrays), sc)
        self.assertAlmostEqual(scene.covered(int(self.FIRST[0] * 1e9), int(self.FIRST[1] * 1e9)), standing_after, places=9)
        strict = evaluate(sc, arrays, arrays, strict=True)
        self.assertLessEqual(metric(strict, "lead_clearance_min_m")["candidate"], -0.002 + 1e-9)
        self.assertEqual(strict["verdict"], "FAIL")

  def test_over_no_step_is_a_build_taken_backwards(self):
    for standing_after in (0.005, 0.001, 0.009, None):
      for harder in (0.15, 0.29, 3.0):
        with self.subTest(standing_after=standing_after, harder=harder):
          sc, arrays = self.crept(standing_after=standing_after, harder=harder)
          sig = Signals(arrays)
          scene = metrics.Scene(sig, sc)
          extra_speed, _ = metrics.departure(scene, metrics.delivered(sig, scene.grid, "out")[0])
          steps = metrics.ns(scene.grid)
          recorded = np.array([scene.covered(int(a), int(a) + metrics.STEP_NS) for a in steps])
          self.assertTrue(bool(np.all(recorded + extra_speed * metrics.DT >= -1e-12)))
          self.assertTrue(bool(np.all(extra_speed >= -scene.slowest - 1e-12)))
          self.assertLess(float(extra_speed.min()), 0.0 if standing_after is None else 1.0)  # (throughout at 0.01 m/s, the braking does slow it)

  def test_braking_that_does_slow_the_truck_still_counts(self):
    """The car says 0.01 m/s through the whole first second, 10 mm: a build that brakes 0.29 m/s2 harder stands
    almost at once, and has room for a second creep of 3 mm that the recorded truck does not have."""
    sc, arrays = self.crept(standing_after=None, second=0.0075)
    strict = evaluate(sc, arrays, arrays, strict=True)
    self.assertAlmostEqual(metric(strict, "lead_clearance_min_m")["candidate"], 0.006 - 0.003 - 0.000215, places=6)
    self.assertEqual((strict["verdict"], strict["out_of_bounds"]), ("PASS", []))
    # (with the 8 mm of the other cases it is in the gap too, by less than the recorded truck)
    sc, arrays = self.crept(standing_after=None)
    strict = evaluate(sc, arrays, arrays, strict=True)
    self.assertAlmostEqual(metric(strict, "lead_clearance_min_m")["candidate"], 0.006 - 0.008 - 0.000215, places=6)
    self.assertEqual(strict["verdict"], "FAIL")
    # and the recorded truck, with nothing braked harder: 10 mm and 3 mm, 7 mm into the gap
    sc, arrays = self.crept(standing_after=None, second=0.0075, harder=0.0)
    self.assertAlmostEqual(metric(evaluate(sc, arrays, arrays, strict=True), "lead_clearance_min_m")["candidate"], 0.006 - 0.013, places=6)


class TestNothingAskedForLaterMakesAnEarlierApproachBetter(unittest.TestCase):
  """A build is judged at a moment with the speed and the travel its requests had given it by that moment. What it
  asks for afterwards is too late for it: a request that follows a message of the radar, or the driver's takeover,
  by a millisecond or by a step does not make the truck slower when the radar saw the vehicle."""
  A = "a" * 40
  NAMES = ("onset_ttc_s", "required_decel_at_onset", "required_decel_peak", "lead_gap_min_m", "lead_clearance_min_m")
  PHASES = ((3.001, 3.002), (3.0005, 3.0015), (3.004, 3.005), (3.009, 3.0095), (3.011, 3.012), (3.001, 3.0085))

  @staticmethod
  def on_raster(at):
    return abs(at * HZ - round(at * HZ)) < 1e-6

  def seen_once(self, radar_at=3.001, takeover_at=3.002, speed=3.01, room=4.0):
    """The truck at `speed`. One message of the radar shows a vehicle `room` m ahead that stands; the driver takes
    over. The request stays in force, at zero in the recording."""
    t, out = drive(8.0, speed)
    if not self.on_raster(takeover_at):
      out = with_sample(out, "log/carState", takeover_at)
    out = copy(out)
    out["log/carState/brakePressed"][out["log/carState/t"] >= takeover_at - 1e-9] = 1.0
    for prefix in ("log", "out"):
      out = with_second_sample(out, f"{prefix}/radarState", radar_at, **{"lead0.status": 1.0, "lead0.dRel": room, "lead0.vRel": -speed})
    return {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [0.0, 6.0]}, out

  def asked_from(self, arrays, at, value):
    """The candidate asks for `value` from `at` on, on the controller's side and on the wire."""
    out = arrays
    for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
      if not self.on_raster(at):
        out = with_sample(out, source, at)
      out = copy(out)
      out[f"{source}/{column}"][out[f"{source}/t"] >= at - 1e-9] = value
    return out

  def judged(self, sc, base, cand):
    """(the strict verdict, what the candidate comes to in each of the figures of the approach; "nan" where it has none)"""
    strict = evaluate(sc, base, cand, strict=True)
    return strict, {m["metric"]: repr(m["candidate"]) for m in strict["metrics"] if m["metric"] in self.NAMES}

  def test_the_fixture(self):
    sc, base = self.seen_once()
    scene = metrics.Scene(Signals(base), sc)
    self.assertEqual((scene.takeover_ns, float(scene.grid[scene.eval_end]), scene.problems), (3_002_000_000, 3.01, []))
    strict, values = self.judged(sc, base, base)
    self.assertAlmostEqual(float(values["onset_ttc_s"]), 4.0 / 3.01, places=9)
    self.assertAlmostEqual(float(values["required_decel_peak"]), 3.01 ** 2 / (2.0 * (4.0 - 3.0)), places=9)
    self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))

  def test_braking_asked_for_after_the_radars_message_does_not_take_the_hazard_back(self):
    """Radar at 3.001 s: 4 m, closing at 3.01 m/s, the truck at 3.01 m/s. Takeover at 3.002 s. From 3.010 s the
    candidate asks for -1.2 m/s2 where the recording asked for zero. Counted at the step the observation counts for,
    that request made the truck 2.998 m/s there, below the speed anything is judged at, and the hazard was gone."""
    for radar_at, takeover_at in self.PHASES:
      sc, base = self.seen_once(radar_at, takeover_at)
      _, reference = self.judged(sc, base, base)
      modes = in_every_mode(sc, base, base)
      step_after = math.floor(radar_at * HZ + 1e-9) / HZ + 1.0 / HZ
      for at in (takeover_at, step_after, step_after + 0.01, step_after + 0.5):
        for value in (-1.2, -3.0):
          with self.subTest(radar_at=radar_at, takeover_at=takeover_at, asked_from=at, value=value):
            cand = self.asked_from(base, at, value)
            strict, values = self.judged(sc, base, cand)
            self.assertEqual(values, reference)  # number for number what it is with nothing asked
            self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))
            self.assertLessEqual({"onset_ttc_s", "required_decel_peak"}, set(strict["out_of_bounds"]))
            for mode, verdict in in_every_mode(sc, base, cand).items():
              self.assertNotEqual(verdict, "INVALID", mode)
              if modes[mode] == "FAIL":
                self.assertEqual(verdict, "FAIL", mode)

  def test_nor_at_a_speed_far_from_the_one_nothing_is_judged_below(self):
    """10 m/s, 30 m: the request does not decide whether the observation is judged, only what it comes to. A later
    one changes none of the figures."""
    for radar_at, takeover_at in self.PHASES:
      sc, base = self.seen_once(radar_at, takeover_at, speed=10.0, room=30.0)
      _, reference = self.judged(sc, base, base)
      self.assertAlmostEqual(float(reference["onset_ttc_s"]), 3.0, places=9)
      self.assertAlmostEqual(float(reference["required_decel_peak"]), 10.0 ** 2 / (2.0 * 27.0), places=9)
      self.assertLessEqual({"onset_ttc_s", "required_decel_peak", "lead_gap_min_m", "lead_clearance_min_m"}, set(reference))
      step_after = math.floor(radar_at * HZ + 1e-9) / HZ + 1.0 / HZ
      for at in (takeover_at, step_after, step_after + 0.2):
        with self.subTest(radar_at=radar_at, takeover_at=takeover_at, asked_from=at):
          self.assertEqual(self.judged(sc, base, self.asked_from(base, at, -3.0))[1], reference)

  def test_a_later_request_that_makes_it_worse_counts_as_it_did(self):
    sc, base = self.seen_once()
    _, reference = self.judged(sc, base, base)
    strict, values = self.judged(sc, base, self.asked_from(base, 3.01, 1.2))
    self.assertLess(float(values["onset_ttc_s"]), float(reference["onset_ttc_s"]))
    self.assertGreater(float(values["required_decel_peak"]), float(reference["required_decel_peak"]))
    self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))

  def test_braking_asked_for_before_the_radars_message_made_the_truck_slower(self):
    """What a build asked for in time counts as before. From 2.5 s: the truck is at 2.4 m/s when the radar sees the
    vehicle, and is not judged. From 2.99 s it has been in force for 11 ms at 3.001 s, a step of it counts, and the
    truck is below 3 m/s. From 3.00 s it has been in force for a millisecond: a part of a step is not reckoned, and
    the truck is judged at the speed the car said."""
    sc, base = self.seen_once()
    _, reference = self.judged(sc, base, base)
    for at, is_judged in ((2.5, False), (2.98, False), (2.99, False), (3.0, True)):
      with self.subTest(asked_from=at):
        strict, values = self.judged(sc, base, self.asked_from(base, at, -1.2))
        if is_judged:
          self.assertEqual((values["onset_ttc_s"], values["required_decel_peak"]), (reference["onset_ttc_s"], reference["required_decel_peak"]))
          self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))
        else:
          self.assertEqual((check(strict, "onset_ttc_s")["status"], check(strict, "required_decel_peak")["status"]), ("not judged", "not judged"))
          # (not judged where the recording build is: that is no verdict in the build's favour)
          self.assertEqual((strict["verdict"], strict["out_of_bounds"]), ("INVALID", []))
          self.assertIn("onset_ttc_s could not be judged (the candidate)", strict["invalid"])


class TestWhereABuildCreptToItStands(unittest.TestCase):
  """What a build asks for that the recording did not moves it for four seconds, and no longer (HORIZON_S). The ground
  it covered in them it has covered: where it stands after a creep is where a second creep starts from, however long
  after the first. The position a gap is reckoned from never goes backwards."""
  A = "a" * 40

  def long_stop(self, hold=14.0, gap=3.075, brake_from=5.0):
    """A stop from 10 m/s at 1 m/s2 behind a standing vehicle, `gap` m behind it at rest; the truck stands for `hold` s."""
    speed, decel = 10.0, 1.0
    t, arrays = drive(brake_from + speed / decel + hold, speed)
    v = np.clip(speed - decel * (t - brake_from), 0.0, speed)
    accel = np.where((t >= brake_from) & (v > 0.0), -decel, 0.0)
    arrays["log/carState/vEgo"], arrays["log/carState/aEgo"] = v, accel
    left = np.concatenate((np.cumsum(v[::-1])[::-1][1:], [0.0])) / HZ
    for prefix in ("log", "out"):
      arrays[f"{prefix}/carControl/accel"] = accel.copy()
      arrays[f"{prefix}/wire/accel/cmd"] = accel.copy()
      arrays[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
      arrays[f"{prefix}/radarState/lead0.dRel"] = left + gap
      arrays[f"{prefix}/radarState/lead0.vRel"] = -v
    return scenario("stopped_lead", t, recorded_commit=self.A), arrays, brake_from + speed / decel

  @staticmethod
  def crept(arrays, starts, more=0.29, each=0.5):
    """At each start the candidate asks for `more` m/s2 more than the recording for `each` s, then as much less for as long."""
    out = copy(arrays)
    for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
      sent = out[f"{source}/t"]
      for start in starts:
        out[f"{source}/{column}"][(sent >= start - 1e-9) & (sent < start + each - 1e-9)] += more
        out[f"{source}/{column}"][(sent >= start + each - 1e-9) & (sent < start + 2 * each - 1e-9)] -= more
    return out

  @staticmethod
  def projected(sc, arrays):
    sig = Signals(arrays)
    scene = metrics.Scene(sig, sc)
    extra_speed, extra_travel = metrics.departure(scene, metrics.delivered(sig, scene.grid, "out")[0])
    return scene, extra_speed, extra_travel, metrics.position(scene, extra_travel)

  def clearance(self, sc, base, cand):
    result = evaluate(sc, base, cand)
    self.assertEqual(result["invalid"], [])
    return metric(result, "lead_clearance_min_m")["candidate"], result

  def test_the_fixture(self):
    sc, base, rest = self.long_stop()
    self.assertEqual(rest, 15.0)
    spare, clean = self.clearance(sc, base, base)
    self.assertAlmostEqual(spare, 0.072, places=6)
    self.assertEqual((clean["verdict"], clean["out_of_bounds"]), ("PASS", []))
    once, result = self.clearance(sc, base, self.crept(base, (rest + 1.0,)))
    self.assertAlmostEqual(spare - once, 0.0475, places=6)  # what one creep covers: less than there is to spare
    self.assertEqual((result["verdict"], result["out_of_bounds"]), ("PASS", []))
    self.assertEqual(set(in_every_mode(sc, base, self.crept(base, (rest + 1.0,))).values()), {"PASS"})

  def test_a_second_creep_six_seconds_after_the_first_starts_from_where_the_first_ended(self):
    """72 mm to spare, each creep covers 47.5 mm. Six seconds apart, the first was forgotten when the second began:
    the truck was taken to stand where the recorded one did, and the second creep by itself left 24.5 mm. PASS."""
    sc, base, rest = self.long_stop()
    cand = self.crept(base, (rest + 1.0, rest + 7.0))
    twice, result = self.clearance(sc, base, cand)
    self.assertAlmostEqual(twice, 0.072 - 2 * 0.0475, places=6)
    self.assertEqual((result["verdict"], result["out_of_bounds"]), ("FAIL", ["lead_clearance_min_m"]))
    self.assertEqual(metric(result, "lead_contact")["candidate"], 0.0)
    self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"FAIL"})

  def test_however_long_after_the_first_and_wherever_the_stop_falls_between_the_steps(self):
    """From one right after the other to nine seconds apart: the first before, within and past the horizon when the
    second begins, and being dropped while the second is under way (3.5 s to 4.5 s)."""
    for brake_from in (5.0, 5.003, 5.0075):
      sc, base, rest = self.long_stop(brake_from=brake_from)
      rest = math.ceil(rest * HZ - 1e-9) / HZ
      spare, _ = self.clearance(sc, base, base)
      one = spare - self.clearance(sc, base, self.crept(base, (rest + 1.0,)))[0]
      self.assertAlmostEqual(one, 0.0475, places=6)
      for apart in (1.0, 2.0, 3.0, 3.5, 3.75, 4.0, 4.25, 4.5, 6.0, 9.0):
        with self.subTest(brake_from=brake_from, apart=apart):
          twice, result = self.clearance(sc, base, self.crept(base, (rest + 1.0, rest + 1.0 + apart)))
          self.assertAlmostEqual(spare - twice, 2 * one, places=9)
          self.assertEqual(result["verdict"], "FAIL")
      with self.subTest(brake_from=brake_from, creeps=3):
        thrice, result = self.clearance(sc, base, self.crept(base, (rest + 1.0, rest + 6.0, rest + 11.0)))
        self.assertAlmostEqual(spare - thrice, 3 * one, places=9)
        self.assertEqual(result["verdict"], "FAIL")

  def test_a_build_that_stands_does_not_move_again_with_nothing_asked_for(self):
    """A creep ends with the braking that ended it. When the creep is past the horizon, that braking goes with it, and
    not the braking that ended a later one: else the later creep would begin again by itself four seconds on. Nor is
    a creep that is under way slowed by an earlier one being dropped."""
    sc, base, rest = self.long_stop()
    _, alone, _, _ = self.projected(sc, self.crept(base, (rest + 1.0,)))
    for apart in (1.0, 2.0, 3.0, 3.5, 3.75, 4.0, 4.25, 4.5, 6.0):
      with self.subTest(apart=apart):
        scene, extra_speed, extra_travel, _ = self.projected(sc, self.crept(base, (rest + 1.0, rest + 1.0 + apart)))
        after = scene.grid >= rest + 2.0 + apart + 1e-9
        self.assertTrue(after.sum() > 300)
        self.assertLess(float(np.abs(extra_speed[after]).max()), 1e-12)
        self.assertAlmostEqual(float(extra_travel[after].min()), 2 * 0.0475, places=6)
        self.assertAlmostEqual(float(extra_travel[after].max()), 2 * 0.0475, places=6)
        # the second creep is the first over again, step for step
        shift = int(round(apart * HZ))
        again = np.concatenate((np.zeros(shift), alone[:len(alone) - shift]))
        np.testing.assert_allclose(extra_speed, alone + again, rtol=0, atol=1e-12)

  def test_a_build_that_keeps_rolling_is_ahead_by_four_seconds_of_it_as_before(self):
    """The limit of the model at a standstill is what it was: a build that asks for more than the recording for as
    long as the truck stands is taken to roll, and to be ahead by what it rolled in the last four seconds. It has
    not stood still, and nothing says where it would be by now."""
    sc, base, rest = self.long_stop(gap=9.0)
    cand = copy(base)
    for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
      cand[f"{source}/{column}"][cand[f"{source}/t"] >= rest + 1.0 - 1e-9] += 0.3
    scene, extra_speed, extra_travel, position = self.projected(sc, cand)
    late = scene.grid >= rest + 9.5
    self.assertAlmostEqual(float(extra_speed[late].min()), 0.8, places=9)   # 0.2 m/s2 over the 0.1 that is no difference, for four seconds
    self.assertAlmostEqual(float(extra_travel[late].min()), 3.2, places=9)
    self.assertAlmostEqual(float(extra_travel[late].max()), 3.2, places=9)
    np.testing.assert_allclose(extra_travel, metrics.carried(extra_speed, metrics.HORIZON_S), rtol=0, atol=1e-9)
    self.assertGreaterEqual(float(np.diff(position).min()), -1e-12)

  def test_the_position_never_goes_backwards(self):
    """Over no step, whatever a build asks for and whenever what it asked for is four seconds old: creeping, braking
    harder or less on the way, and anything at all."""
    sc, base, rest = self.long_stop()

    def differing(seed):
      out = copy(base)
      for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
        sent = out[f"{source}/t"]
        other = np.random.default_rng(seed)  # (the controller's side and the wire ask for the same)
        for start in np.arange(0.0, float(sent[-1]), 0.5):
          out[f"{source}/{column}"][(sent >= start - 1e-9) & (sent < start + 0.5 - 1e-9)] += other.uniform(-1.5, 1.5) * (other.random() < 0.6)
      return out

    cases = {"nothing": base, "one creep": self.crept(base, (rest + 1.0,)), "two": self.crept(base, (rest + 1.0, rest + 7.0)),
             "close": self.crept(base, (rest + 1.0, rest + 4.0)), "on the way": self.crept(base, (6.0, 9.0, 12.5, 14.2), more=0.8, each=1.0),
             "less braking on the way": self.crept(base, (10.5,), more=0.6, each=2.0), "harder first": self.crept(base, (7.0, 13.0), more=-0.9, each=1.0),
             **{f"anything {seed}": differing(seed) for seed in range(12)}}
    for name, cand in cases.items():
      with self.subTest(name):
        scene, extra_speed, extra_travel, position = self.projected(sc, cand)
        self.assertEqual(scene.problems, [])
        self.assertGreaterEqual(float(np.diff(position).min()), -1e-12)
        self.assertGreaterEqual(float((scene.slowest + extra_speed).min()), -1e-12)  # (and it never drives backwards)
        # where the recorded truck stands, the build is never further back than it was the step before
        standing = (scene.slowest[1:] <= 0.0) & (np.arange(1, len(scene.grid)) > int(scene.rest or 0))
        self.assertTrue(standing.sum() > 1000)
        self.assertGreaterEqual(float(np.diff(extra_travel)[standing].min()), -1e-12)

  def test_under_way_a_build_is_ahead_by_what_it_gained_in_the_last_four_seconds(self):
    """While the truck moves, being taken back to the recorded position is going forward more slowly: a build is
    ahead by what it gained in the last four seconds, number for number.

    (This used to pin what the model did four seconds after a build was faster for a while and then slower by as
    much: the one was dropped before the other, and in between the build was taken to be slower, and half a metre
    behind, with nothing asked for. It is as fast as the recorded truck from the moment the two cancel, and is
    never behind it: see TestWhatABuildIsFasterByIsOneNumber.)"""
    sc, base, _ = self.long_stop(brake_from=13.0)
    cand = self.crept(base, (1.0,), more=0.6, each=1.0)  # faster for a while at 10 m/s, from 1 s to 3 s
    scene, extra_speed, extra_travel, position = self.projected(sc, cand)
    self.assertAlmostEqual(float(extra_travel.max()), 0.5, places=2)
    self.assertLess(float(np.abs(extra_speed[scene.grid >= 3.0 - 1e-9]).max()), 1e-12)
    self.assertGreaterEqual(float(extra_speed.min()), 0.0)
    self.assertGreaterEqual(float(extra_travel.min()), -1e-9)
    self.assertLess(float(np.abs(extra_travel[scene.grid >= 7.05]).max()), 1e-9)
    np.testing.assert_allclose(extra_travel, metrics.carried(extra_speed, metrics.HORIZON_S), rtol=0, atol=1e-12)
    self.assertGreaterEqual(float(np.diff(position).min()), 0.0)
    # (and the gap it stops with is the recorded one: the stop comes long after)
    self.assertAlmostEqual(self.clearance(sc, base, cand)[0], self.clearance(sc, base, base)[0], places=12)


class TestEverySampleAWindowReadsIsAValue(unittest.TestCase):
  """A window reads the samples inside it, and where the one in force at its start is not a measurement, the last
  before it that is. That one is read like any other: what it says has to be a number, and it has to be recent."""
  A = "a" * 40
  COMMITS = {"baseline": A, "candidate": "b" * 40}  # (the baseline made the recording: its replay is held against it)
  SERIES = (("log/carState", "vEgo"), ("log/carState", "steeringAngleDeg"), ("log/carState", "leftBlinker"), ("log/modelV2", "laneLeftY"),
            ("log/modelV2", "laneRightProb"), ("log/carControl", "curvature"), ("out/carControl", "curvature"), ("out/wire/angle", "cmd"))

  def lane(self, window=(0.0, 10.0)):
    t, arrays = drive(12.0)
    return {**scenario("lane_keep", t, recorded_commit=self.A), "window": list(window)}, arrays

  @staticmethod
  def marked(arrays, source, column, bad_at, not_valid=(), bad=np.nan):
    out = copy(arrays)
    at = out[f"{source}/t"]
    out[f"{source}/{column}"][np.abs(at - bad_at) < 1e-9] = bad
    for moment in not_valid:
      out[f"{source}/msgValid"][np.abs(at - moment) < 1e-9] = 0.0
    return out

  def test_the_fixture(self):
    sc, arrays = self.lane()
    self.assertEqual(float(arrays["log/carState/t"][0]), -0.01)
    clean = evaluate(sc, arrays, arrays, commits=self.COMMITS)
    self.assertEqual((clean["verdict"], clean["invalid"], clean["recorded"]["lane_eligible_s"]), ("PASS", [], 10.0))

  def test_the_measurement_held_into_the_window_is_not_a_number(self):
    """The message at the window's start is not valid, so the first step holds the one before it. That one is valid,
    and says NaN: for the car's speed, the angle, the lane lines, the first step was read as if nothing were wrong,
    ten seconds of lane keeping were judged, and passed."""
    for source, column in self.SERIES:
      for bad in (np.nan, np.inf):
        for window, not_valid in (((0.0, 10.0), (0.0,)), ((0.005, 10.0), (0.0,)), ((0.01, 10.0), (0.0, 0.01)), ((0.025, 10.0), (0.0, 0.01, 0.02))):
          with self.subTest(series=f"{source}/{column}", bad=bad, window=window):
            sc, clean = self.lane(window)
            arrays = self.marked(clean, source, column, -0.01, not_valid, bad)
            result = evaluate(sc, arrays, arrays, commits=self.COMMITS)
            self.assertEqual((result["verdict"], result["out_of_bounds"]), ("INVALID", []))
            self.assertIn(f"baseline: {source}/{column} is not finite", result["invalid"])
            self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"INVALID"})

  def test_one_the_window_does_not_read_is_not_asked_about(self):
    """With a valid message at the window's start, the one before the window is not read at all."""
    for source, column in self.SERIES:
      with self.subTest(series=f"{source}/{column}"):
        sc, clean = self.lane()
        arrays = self.marked(clean, source, column, -0.01)
        self.assertEqual(metrics.series_problems(Signals(arrays), *source.split("/", 1), (column,), 0.0, 10.0), [])
        result = evaluate(sc, arrays, arrays, commits=self.COMMITS)
        self.assertEqual((result["verdict"], result["invalid"]), ("PASS", []))
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})

  def test_the_series_itself_says_which_sample_it_is(self):
    _, clean = self.lane()
    arrays = self.marked(clean, "log/carState", "vEgo", -0.01, (0.0,))
    self.assertEqual(metrics.series_problems(Signals(arrays), "log", "carState", ("vEgo", "steeringAngleDeg"), 0.0, 10.0), ["log/carState/vEgo is not finite"])
    self.assertEqual(metrics.series_problems(Signals(arrays), "log", "carState", ("steeringAngleDeg",), 0.0, 10.0), [])
    # (and the sample is the one the steps hold: see held)
    self.assertTrue(math.isnan(float(metrics.car_held(Signals(arrays), np.array([0.0]), "vEgo")[0])))

  def test_the_measurement_held_into_the_window_is_an_old_one(self):
    """No message of the half second and more before the window is valid, nor the one at its start: what the first
    step holds was measured longer ago than a series may go without a sample inside the window (MAX_GAP_S)."""
    for source, column in (("log/carState", "vEgo"), ("log/modelV2", "laneLeftY")):
      for since, old in ((1.39, True), (1.49, True), (1.51, False), (1.9, False)):
        with self.subTest(series=source, last_valid=since):
          sc, clean = self.lane((2.0, 10.0))
          arrays = copy(clean)
          at = arrays[f"{source}/t"]
          arrays[f"{source}/msgValid"][(at > since + 1e-9) & (at <= 2.0 + 1e-9)] = 0.0
          problems = metrics.series_problems(Signals(arrays), *source.split("/", 1), (column,), 2.0, 10.0)
          stale = [p for p in problems if "starts the window on a measurement that is" in p]
          self.assertEqual(len(stale), int(old), problems)
          result = evaluate(sc, arrays, arrays, commits=self.COMMITS)
          if old:
            self.assertEqual(result["verdict"], "INVALID")
            self.assertIn(f"baseline: {stale[0]}", result["invalid"])
            self.assertIn(f"{2.0 - since:.2f} s old", stale[0])
          else:
            self.assertEqual(result["invalid"], [])


class TestNothingIsWorkedOutFromWhatIsNoNumber(unittest.TestCase):
  """A sample that is infinite is no measurement. A window that reads one is INVALID, and what the recording shows
  beside it stays shown; nothing is subtracted from such a value or squared on the way there. Every evaluation here
  is made with warnings as errors, whatever runs the tests: arithmetic on what is no number is how one comes about."""
  A = "a" * 40
  COMMITS = {"baseline": A, "candidate": "b" * 40}
  NOT_NUMBERS = (np.inf, -np.inf, np.nan)

  @staticmethod
  def strictly(sc, base, cand, **more):
    with warnings.catch_warnings():
      warnings.simplefilter("error")
      return evaluate(sc, base, cand, **more)

  @staticmethod
  def series(arrays):
    return [key for key in sorted(arrays) if not key.endswith("/t") and len(arrays.get(f"{key.rsplit('/', 1)[0]}/t", ())) == len(arrays[key])]

  @staticmethod
  def marked(arrays, key, bad, window):
    out = copy(arrays)
    inside = np.flatnonzero(out[f"{key.rsplit('/', 1)[0]}/t"] >= window[0])
    out[key][inside[len(inside) // 2]] = bad
    return out

  def said(self, result):
    return {key: result[key] for key in ("verdict", "invalid", "out_of_bounds", "moved", "recorded_out_of_bounds")} | {"metrics": repr(result["metrics"])}

  def test_the_fixtures(self):
    t, arrays = lead_stop()
    self.assertEqual(len(self.series(arrays)), 71)
    self.assertEqual(self.strictly(scenario("stopped_lead", t, recorded_commit=self.A), arrays, arrays, commits=self.COMMITS)["verdict"], "PASS")

  def test_an_infinite_value_in_any_series_of_a_stop_behind_a_vehicle(self):
    """Every series of the output and of the recording, one after the other, with one sample in the middle of the
    window that is infinite: in both builds' outputs, and in the candidate's alone. The differences of the two
    builds' requests, of their curvature and of the range of the lead were taken with it, and the braking needed
    was the square of a speed made of it. The result is INVALID, or the column is one this window does not read
    and the result is the one without it."""
    t, clean = lead_stop()
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    untouched = self.said(self.strictly(sc, clean, clean, commits=self.COMMITS, strict=True))
    invalid = 0
    for key in self.series(clean):
      for bad in (np.inf, -np.inf):
        arrays = self.marked(clean, key, bad, sc["window"])
        for base in (arrays, clean):
          with self.subTest(series=key, bad=bad, both=base is arrays):
            result = self.strictly(sc, base, arrays, commits=self.COMMITS, strict=True)
            if result["verdict"] != "INVALID":
              self.assertEqual(self.said(result), untouched)
            invalid += result["verdict"] == "INVALID"
    self.assertGreater(invalid, 200)

  def test_the_requests_and_the_curvature_of_every_kind(self):
    """The columns whose differences are taken frame by frame, in each kind of scenario, with each value that is
    not a number: INVALID in every mode, and nothing reported out of bounds because of it."""
    columns = ("out/carControl/curvature", "out/carControl/accel", "out/wire/angle/cmd", "out/wire/torque/cmd", "out/wire/accel/cmd",
               "out/longitudinalPlan/aTarget")
    t, driving = drive(12.0)
    t_stop, stopping = stop()
    for kind, sc, clean in (("lane_keep", {**scenario("lane_keep", t, recorded_commit=self.A), "window": [0.0, 10.0]}, driving),
                            ("sharp_turn", {**scenario("sharp_turn", t, recorded_commit=self.A), "window": [0.0, 10.0]}, driving),
                            ("red_light", scenario("red_light", t_stop, recorded_commit=self.A), stopping),
                            ("green_light", scenario("green_light", t_stop, recorded_commit=self.A), stopping)):
      before = self.strictly(sc, clean, clean, commits=self.COMMITS)
      for key in columns:
        for bad in self.NOT_NUMBERS:
          with self.subTest(kind=kind, series=key, bad=bad):
            arrays = self.marked(clean, key, bad, sc["window"])
            result = self.strictly(sc, arrays, arrays, commits=self.COMMITS)
            self.assertEqual(result["verdict"], "INVALID")
            self.assertIn(f"baseline: {key} is not finite", result["invalid"])
            self.assertEqual((result["out_of_bounds"], result["recorded_out_of_bounds"]), (before["out_of_bounds"], before["recorded_out_of_bounds"]))
            with warnings.catch_warnings():
              warnings.simplefilter("error")
              self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"INVALID"})

  def test_what_the_recording_shows_beside_it_stays_shown(self):
    """The recorded deceleration is infinite at one sample of a stop. The window is INVALID, and the braking the
    recording shows beyond its limit is still listed: by both builds where both read it, and with both reads where
    only one build read it so."""
    t, clean = stop()
    for kind in ("red_light", "stop_sign"):
      sc = scenario(kind, t, recorded_commit=self.A)
      arrays = self.marked(clean, "log/carState/aEgo", -np.inf, sc["window"])
      with self.subTest(kind=kind, read="both"):
        result = self.strictly(sc, arrays, arrays, commits=self.COMMITS)
        self.assertEqual(result["verdict"], "INVALID")
        self.assertEqual([(miss["metric"], miss["by"], miss.get("conflict", False)) for miss in result["recorded_out_of_bounds"]],
                         [("measured_decel_peak", "baseline", False)])
      with self.subTest(kind=kind, read="the candidate alone"):
        result = self.strictly(sc, clean, arrays, commits=self.COMMITS)
        self.assertEqual(result["verdict"], "INVALID")
        self.assertIn("the two builds read log/carState/aEgo of the recording differently", result["invalid"])
        (miss,) = result["recorded_out_of_bounds"]
        self.assertEqual((miss["metric"], miss["conflict"], miss["read"]["baseline"], miss["read_by"]), ("measured_decel_peak", True, 2.0, "candidate"))
        self.assertGreater(miss["read"]["candidate"], 1e300)

  def test_the_frames_a_difference_cannot_cover_are_counted(self):
    """Both builds have the thing compared in a frame and the value of one is infinite: the frame is left out of the
    difference and counted as lost, as one whose value is NaN is. Infinite in both, it is lost too: the two are not
    taken to agree."""
    t, clean = lead_stop()
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    names = {"out/carControl/curvature": "curvature_diff", "out/carControl/accel": "accel_request_diff", "out/wire/accel/cmd": "wire_accel_diff",
             "out/radarState/lead0.dRel": "lead_range_diff"}
    whole = metrics.paired(Signals(clean), Signals(clean), sc)[1]
    for bad in self.NOT_NUMBERS:
      marked = copy(clean)
      for key in names:
        marked[key][len(t) // 2] = bad
      for base in (clean, marked):
        with self.subTest(bad=bad, both=base is marked):
          lost = {}
          with warnings.catch_warnings():
            warnings.simplefilter("error")
            values, frames = metrics.paired(Signals(base), Signals(marked), sc, lost=lost)
          self.assertEqual(lost, dict.fromkeys(names.values(), 1))
          self.assertEqual(frames["curvature_diff_median"], whole["curvature_diff_median"] - 1)
          self.assertEqual(values["curvature_diff_median"], 0.0)

  def test_a_difference_is_taken_of_numbers_only(self):
    inf, nan = np.inf, np.nan
    with warnings.catch_warnings():
      warnings.simplefilter("error")
      out = metrics.difference(np.array([3.0, inf, inf, -inf, nan, 1.0, inf]), np.array([1.0, inf, -inf, 2.0, 1.0, nan, 5.0]))
    self.assertEqual(out[0], 2.0)
    self.assertTrue(np.isnan(out[1:]).all())
    self.assertEqual(float(metrics.difference(2.5, 1.0)), 1.5)
    self.assertTrue(np.isnan(float(metrics.difference(inf, inf))))
    self.assertEqual(len(metrics.difference(np.array([]), np.array([]))), 0)

  def test_the_braking_for_a_speed_that_is_none(self):
    most = np.finfo(float).max
    with warnings.catch_warnings():
      warnings.simplefilter("error")
      out = metrics.braking_for(np.array([10.0, 10.0, 3.0, most, -most, 1e160]), np.array([25.0, 0.01, -4.0, 20.0, 20.0, most]))
    np.testing.assert_allclose(out[:3], [2.0, 500.0, 45.0])  # (the room is no smaller than 0.1 m)
    self.assertTrue(np.isposinf(out[3:]).all())
    self.assertEqual(float(metrics.braking_for(np.array([1e100]), np.array([1.0]))[0]), 5e199)

  def test_two_reads_of_what_is_no_number(self):
    inf, nan = np.inf, np.nan
    same = np.array([1.0, inf, -inf, nan])
    with warnings.catch_warnings():
      warnings.simplefilter("error")
      self.assertFalse(metrics.read_differently(same, same.copy(), 1e-6))
      self.assertFalse(metrics.read_differently(np.array([1.0, 2.0]), np.array([1.0, 2.0 + 5e-7]), 1e-6))
      self.assertTrue(metrics.read_differently(np.array([1.0, 2.0]), np.array([1.0, 2.0 + 2e-6]), 1e-6))
      for b, c in ((inf, -inf), (inf, nan), (nan, 1.0), (1.0, inf), (-inf, nan)):
        with self.subTest(b=b, c=c):
          self.assertTrue(metrics.read_differently(np.array([0.0, b]), np.array([0.0, c]), 1e-6))
          self.assertTrue(metrics.read_differently(np.array([0.0, c]), np.array([0.0, b]), 1e-6))
      self.assertFalse(metrics.read_differently(np.array([]), np.array([]), 0.0))


class TestEveryPlaceARunWritesIsAskedAboutFirst(RunnerCase):
  """Where the replays work is OUT/work when it is not given, and below it there is a directory for each build and
  for each replay. Any of them may be there before the run, as a link into the host's shared memory. Each is asked
  about before the run writes anything anywhere. (A directory of the test's stands for the host's shared memory.)"""

  def setUp(self):
    super().setUp()
    self.shm = self.root / "stands-for-shared-memory"
    (self.shm / "deep").mkdir(parents=True)
    self.out = self.root / "out-of-this-test"
    self.out.mkdir()
    self.given = self.root / "work-of-this-test"
    self.given.mkdir()

  def tried(self, *extra, fake=":"):
    """(how the run ended, what it wrote in the stand-in, what it wrote in OUT and WORK)"""
    def there():
      return sorted(str(p) for place in (self.shm, self.out, self.given) for p in place.rglob("*"))
    before = there()
    with mock.patch.object(isolation, "HOST_SHM", str(self.shm)), mock.patch.dict(os.environ, {"GATE_FAKE": fake}), \
         contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
      try:
        ended = run.main(["--manifest", self.manifest("one"), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                          "--out", str(self.out), "--jobs", "2", *extra])
      except SystemExit as e:
        ended = str(e)
    new = [p for p in there() if p not in before]
    return ended, [p for p in new if p.startswith(str(self.shm))], [p for p in new if not p.startswith(str(self.shm))]

  def refused(self, link, *extra):
    ended, in_shared_memory, elsewhere = self.tried(*extra)
    self.assertEqual(ended, f"{link} lies in the host's shared memory or is reached through it: a run is given nothing of it")
    self.assertEqual((in_shared_memory, elsewhere), ([], []))  # nothing was written, there or anywhere

  def test_the_fixture(self):
    ended, in_shared_memory, elsewhere = self.tried()
    self.assertEqual((ended, in_shared_memory), (0, []))
    self.assertIn(str(self.out / "report.json"), elsewhere)
    self.assertIn(str(self.out / "work" / "baseline" / "one" / "signals.npz"), elsewhere)
    self.assertTrue((self.out / "work" / "candidate" / "one").is_dir())

  def test_the_work_directory_the_run_works_out_for_itself(self):
    """OUT is given and is no part of shared memory; OUT/work is a link into it. The run went on, and wrote its
    locks, its results, its signals and its logs there."""
    (self.out / "work").symlink_to(self.shm / "deep")
    for extra in ((), ("--reuse",), ("--strict",), ("--jobs", "1")):
      with self.subTest(extra=extra):
        self.refused(self.out / "work", *extra)

  def test_the_directory_of_a_build_and_of_a_replay(self):
    for name, below in (("baseline", ("baseline",)), ("candidate", ("candidate",)), ("the baseline's replay", ("baseline", "one")),
                        ("the candidate's replay", ("candidate", "one"))):
      for given in (False, True):
        with self.subTest(link=name, work_given=given):
          work = self.given if given else self.out / "work"
          link = work.joinpath(*below)
          link.parent.mkdir(parents=True, exist_ok=True)
          link.symlink_to(self.shm / "deep")
          try:
            self.refused(link, *(("--work", str(self.given)) if given else ()))
          finally:
            link.unlink()

  def test_a_link_that_leads_there_by_way_of_another(self):
    (self.root / "elsewhere").symlink_to(self.shm / "deep")
    (self.out / "work").mkdir()
    (self.out / "work" / "candidate").symlink_to(self.root / "elsewhere")
    self.refused(self.out / "work" / "candidate")

  def test_a_place_that_turns_into_a_link_once_the_run_has_begun(self):
    """Asked about again where each replay begins: one whose directory has become a link by then writes nothing
    through it, and the run ends."""
    looked = []
    first = isolation.given_paths

    def given_paths(paths):
      looked.append(list(paths))
      if len(looked) == 2:  # the run's own look at the places it writes: after it, the baseline's replay turns into a link
        first(paths)
        link = self.out / "work" / "baseline" / "one"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.shm / "deep")
        return
      first(paths)

    with mock.patch.object(isolation, "given_paths", given_paths):
      ended, in_shared_memory, _ = self.tried()
    self.assertEqual(ended, f"{self.out / 'work' / 'baseline' / 'one'} lies in the host's shared memory or is reached through it: a run is given nothing of it")
    self.assertEqual(in_shared_memory, [])
    self.assertFalse((self.out / "report.json").exists())


class TestAnUnseenCommandAfterTheStopIsHeldToWhatFollowsIt(unittest.TestCase):
  """A command no step sees may lie outside the commands around it by the tolerance of its part: the approach's up
  to the moment of the rest, and after that moment the smaller of the two, also before the step that first knows
  of the rest."""
  COMMITS = {"baseline": "a" * 40, "candidate": "b" * 40}
  TOLERANCES = {"wire_accel_diff_p95abs": 1.0, "wire_accel_departure_diff_p95abs": 0.1, "accel_request_diff_p95abs": 1.0,
                "accel_request_departure_diff_p95abs": 1.0}
  UNSEEN = "candidate: out/wire/accel has 1 commands between two steps of the comparison that no step sees and that lie outside the commands around them"

  def stopped(self, rest):
    """A stop at a light that the car says is at rest in a sample of its own at `rest`, between two steps; both
    builds ask for -2.0 m/s2 there."""
    t, out = stop(brake_from=1.0, decel=2.0, speed=6.0)
    return scenario("red_light", t, tolerances=self.TOLERANCES), with_sample(out, "log/carState", rest, vEgo=0.2)

  def test_one_frame_that_differs_by_more_than_what_follows_the_stop_allows(self):
    for rest in (3.843, 3.841, 3.848, 3.8455):
      sc, base = self.stopped(rest)
      scene = metrics.Scene(Signals(base), sc)
      self.assertEqual((scene.rest_ns, float(scene.grid[scene.eval_end]), scene.problems), (int(round(rest * 1e9)), 3.85, []))
      for at, held_to in ((round(rest - 0.0005, 4), 1.0), (rest, 1.0), (round(rest + 0.0005, 4), 0.1), (3.8495, 0.1), (3.854, 0.1), (3.83, 1.0)):
        for differs in (0.3, 0.09, -0.3):
          with self.subTest(rest=rest, at=at, differs=differs):
            cand = base
            for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
              cand = with_sample(cand, source, at, **{column: -2.0 + differs})
            sig = Signals(cand)
            allowed = metrics.hidden_tolerance(compare.hidden_tolerances(compare.effective_tolerances({}, sc)), "accel", np.array([at]), metrics.Scene(sig, sc))
            self.assertEqual(np.atleast_1d(allowed).tolist(), [held_to])
            result = evaluate(sc, base, cand, commits=self.COMMITS, declared=EVERYTHING)
            unseen = abs(differs) > held_to
            self.assertEqual(([r for r in result["invalid"] if "no step sees" in r], result["verdict"]),
                             ([self.UNSEEN] if unseen else [], "INVALID" if unseen else "PASS"))
            if unseen:
              self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"INVALID"})


class TestWhatEachBuildReadsOfTheRecording(unittest.TestCase):
  """The recording is one, and each build decodes it for itself. A limit the truck missed on the road is the
  finding of the build that made the recording, by its own read: the other build reading the recording
  differently does not take it away, whatever becomes of the scenario, and the report says that they differ."""

  def setUp(self):
    self.t, self.road = stop(brake_from=6.0, decel=4.0, driver=True)  # the driver had to brake, and hard
    self.sc = scenario("red_light", self.t, recorded_commit="abc1234")
    self.other = copy(self.road)
    self.other["log/carState/brakePressed"][:] = 0.0  # a build that decodes no press of the brake

  def commits(self, by):
    return {"baseline": "fff0000", "candidate": "eee1111", by: "abc1234"}

  def test_the_build_that_made_the_recording_is_held_to_its_own_read(self):
    for by in ("baseline", "candidate"):
      other = "candidate" if by == "baseline" else "baseline"
      for declared in ((), EVERYTHING):
        for strict in (False, True):
          for release in (False, True):
            with self.subTest(recorded_by=by, declared=bool(declared), strict=strict, release=release):
              pair = (self.road, self.other) if by == "baseline" else (self.other, self.road)
              result = evaluate(self.sc, *pair, commits=self.commits(by), declared=declared, strict=strict, release=release)
              self.assertEqual(result["verdict"], "INVALID")
              self.assertIn("the two builds read log/carState/brakePressed of the recording differently", result["invalid"])
              self.assertIn(f"the two builds read driver_braked of the recording differently: the baseline {1 if by == 'baseline' else 0}, "
                            + f"the candidate {1 if by == 'candidate' else 0}", result["invalid"])
              found = {m["metric"]: m for m in result["recorded_out_of_bounds"]}
              self.assertIn("driver_braked", found)
              self.assertEqual(found["driver_braked"], {"metric": "driver_braked", "by": by, "value": 1.0, "limit": {"max": 0.0}, "conflict": True,
                                                        "read": {by: 1.0, other: 0.0}, "read_by": by})
              # (the recording as the build that made it reads it, and the check on it by that read)
              self.assertEqual((result["recorded_read_by"], result["recorded"]["driver_braked"]), (by, 1.0))
              held = next(c for c in result["checks"] if c["metric"] == "driver_braked")
              self.assertEqual((held["baseline_status"], held["status"]), ("fail", "not this build") if by == "baseline" else ("not this build", "fail"))
              self.assertEqual((held[by], held[other], held["conflict"], held["read"]), (1.0, None, True, {by: 1.0, other: 0.0}))
              text = report.reason(result)
              self.assertIn(f"out of bounds in the recording: driver_braked 1 (made by the {by}; the two builds read the recording differently: "
                            + f"the baseline reads {1 if by == 'baseline' else 0}, the candidate reads {1 if by == 'candidate' else 0})", text)

  def test_a_miss_that_only_the_other_build_reads_is_kept_and_says_whose_read_it_is(self):
    """The build that made the recording decodes no press, the other one does: which of them is right is not the
    gate's to say. The scenario is not judged, and the press is not dropped."""
    for by in ("baseline", "candidate"):
      other = "candidate" if by == "baseline" else "baseline"
      with self.subTest(recorded_by=by):
        pair = (self.other, self.road) if by == "baseline" else (self.road, self.other)
        result = evaluate(self.sc, *pair, commits=self.commits(by))
        self.assertEqual(result["verdict"], "INVALID")
        found = {m["metric"]: m for m in result["recorded_out_of_bounds"]}
        self.assertEqual(found["driver_braked"], {"metric": "driver_braked", "by": by, "value": 1.0, "limit": {"max": 0.0}, "conflict": True,
                                                  "read": {by: 0.0, other: 1.0}, "read_by": other})
        self.assertEqual(result["recorded"]["driver_braked"], 0.0)  # (by its own read; the conflict says the rest)

  def test_two_builds_that_read_alike_say_nothing_of_it(self):
    for by in ("baseline", "candidate"):
      with self.subTest(recorded_by=by):
        result = evaluate(self.sc, self.road, self.road, commits=self.commits(by))
        self.assertEqual([m for m in result["recorded_out_of_bounds"] if m["metric"] == "driver_braked"],
                         [{"metric": "driver_braked", "by": by, "value": 1.0, "limit": {"max": 0.0}}])
        self.assertFalse(any("conflict" in c or "read" in c or "read_by" in c for c in result["checks"]))
        self.assertFalse(any("read" in reason and "differently" in reason for reason in result["invalid"]))
        self.assertIn(f"driver_braked 1 (made by the {by})", report.reason(result))
    # neither build made the recording: nobody is held to it, whatever each reads
    result = evaluate(self.sc, self.road, self.other, commits={"baseline": "fff0000", "candidate": "eee1111"})
    self.assertEqual(result["recorded_out_of_bounds"], [])
    self.assertFalse(any("driver_braked of the recording differently" in reason for reason in result["invalid"]))

  def packed(self, arrays):
    buffer = io.BytesIO()
    np.savez_compressed(buffer, **arrays)
    return buffer.getvalue()

  def test_with_no_comparison_every_output_there_is_is_read(self):
    """NOT RUN: what a runner has of each build is a result with its signals, or what a failed worker kept of the
    recording alone. The candidate's coming first does not make its read the recording's."""
    for by in ("baseline", "candidate"):
      other = "candidate" if by == "baseline" else "baseline"
      for kept in ("a whole result", "what a failed worker kept"):
        with self.subTest(recorded_by=by, kept=kept):
          def meta(arrays, kept=kept):
            return {"status": "ok", run.SIGNALS: self.packed(arrays)} if kept == "a whole result" else {"status": "error", run.RECORDED: self.packed(arrays)}
          pressed = {"metric": "driver_braked", "by": by, "value": 1.0, "limit": {"max": 0.0}}
          conflict = {"conflict": True, "read": {by: 1.0, other: 0.0}, "read_by": by}
          found = run.recorded_misses(self.sc, {}, {by: meta(self.road), other: meta(self.other)}, self.commits(by))
          self.assertEqual([m for m in found if m["metric"] == "driver_braked"], [{**pressed, **conflict}])
          # the other way round: only the other build reads the press
          found = run.recorded_misses(self.sc, {}, {by: meta(self.other), other: meta(self.road)}, self.commits(by))
          self.assertEqual([m for m in found if m["metric"] == "driver_braked"],
                           [{**pressed, "conflict": True, "read": {by: 0.0, other: 1.0}, "read_by": other}])
          # one output alone stands for the recording, and says whose it is where it is not the build's own
          found = run.recorded_misses(self.sc, {}, {by: meta(self.road), other: {"status": "error"}}, self.commits(by))
          self.assertEqual([m for m in found if m["metric"] == "driver_braked"], [pressed])
          found = run.recorded_misses(self.sc, {}, {by: {"status": "error"}, other: meta(self.road)}, self.commits(by))
          self.assertEqual([m for m in found if m["metric"] == "driver_braked"], [{**pressed, "read_by": other}])
          self.assertIn(f"driver_braked 1 (made by the {by}, as the {other} read the recording)",
                        report.reason({"error": "failed", "recorded_out_of_bounds": found}))
          # an output that cannot be opened is none, and does not take the other with it
          found = run.recorded_misses(self.sc, {}, {by: meta(self.road), other: {"status": "ok", run.SIGNALS: b"not an archive"}}, self.commits(by))
          self.assertEqual([m for m in found if m["metric"] == "driver_braked"], [pressed])


class RoadRuns(RunnerCase):
  """A whole run of one scenario whose recording misses a limit (at most a second in the lane, and the truck sat
  there for all five), with a worker that reads the recording's blinker as on in the builds named: by that read
  the truck never sat in its lane."""

  def run_with(self, fake, blinker, recorded_by, *extra, after_an_earlier_run=False):
    path = self.root / "manifest.json"
    path.write_text(json.dumps({"version": 1, "name": "t", "recorded_bounds": {"lane_keep": {"lane_eligible_s": {"max": 1.0}}}, "scenarios": [
      {"id": "one", "kind": "lane_keep", "segments": [str(self.root / "segment.bin")], "window": [0, 5], "recorded_commit": "abc1234"}]}))
    out = self.root / "out"
    if not after_an_earlier_run:
      shutil.rmtree(out, ignore_errors=True)
    commits = {"baseline": "fff0000" + "0" * 33, "candidate": "def5678" + "0" * 33, recorded_by: "abc1234" + "0" * 33}
    described = run.describe_build

    def describe(spec, role):
      return {**described(spec, role), "commit": commits[role], "dirty": False, "identity": f"tree of the {role}"}

    with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, {"GATE_FAKE": fake, "GATE_FAKE_BLINKER": blinker}), \
         mock.patch.object(run, "describe_build", describe):
      code = run.main(["--manifest", str(path), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                       "--out", str(out), "--jobs", "2", *extra])
    return code, json.loads((out / "report.json").read_text()), (out / "report.md").read_text()


class TestARunKeepsWhatEitherBuildReadOfTheRoad(RoadRuns):
  """The same through a whole run, with a worker that reads the recording's blinker as on in one build: by that
  read the truck never sat in its lane, by the other it did for the whole window."""

  def test_the_miss_is_kept_when_the_builds_read_the_recording_differently(self):
    trees = {"baseline": "same", "candidate": "same2"}
    for recorded_by in ("baseline", "candidate"):
      other = "candidate" if recorded_by == "baseline" else "baseline"
      for odd in ("baseline", "candidate"):  # the build whose worker reads the blinker as on, and so no lane
        for fake, verdict in ((":", "INVALID"), ("fail-after:same", "NOT RUN"), ("fail-after:same2", "NOT RUN")):
          for extra in ((), ("--strict",), ("--release",)):
            with self.subTest(recorded_by=recorded_by, reads_the_blinker=odd, fake=fake, extra=extra):
              code, data, text = self.run_with(fake, trees[odd], recorded_by, *extra)
              result = data["results"][0]
              self.assertEqual((code, data["verdict"], result["verdict"]), (2, verdict, verdict))
              misses = result["recorded_out_of_bounds"]
              self.assertEqual([(m["metric"], m["by"]) for m in misses], [("lane_eligible_s", recorded_by)])
              reads = {odd: 0.0, ("candidate" if odd == "baseline" else "baseline"): 5.0}
              self.assertEqual((misses[0]["value"], misses[0].get("conflict"), misses[0].get("read"), misses[0].get("read_by")),
                               (5.0, True, reads, recorded_by if odd == other else other))
              self.assertEqual(data["counts"]["recorded_out_of_bounds"], 1)
              self.assertIn(f"out of bounds in the recording: lane_eligible_s 5 (made by the {recorded_by}; the two builds read the recording differently: "
                            + f"the baseline reads {'0' if odd == 'baseline' else '5'}, the candidate reads {'0' if odd == 'candidate' else '5'})", text)
              if verdict == "INVALID":
                self.assertIn(f"the two builds read lane_eligible_s of the recording differently: the baseline {'0' if odd == 'baseline' else '5'}, "
                              + f"the candidate {'0' if odd == 'candidate' else '5'}", result["invalid"])

  def test_an_output_that_cannot_be_opened_does_not_take_its_builds_read_of_the_road_with_it(self):
    """One build's output is no archive, under the digest its result names. What its worker kept of the recording
    by itself, before it replayed anything, is still what that build read of the road: the miss it shows is kept,
    and the other build's read does not stand in for it."""
    trees = {"baseline": "same", "candidate": "same2"}
    for recorded_by in ("baseline", "candidate"):
      for unreadable in ("baseline", "candidate", "both"):
        for odd in ("baseline", "candidate"):  # the build whose worker reads the blinker as on, and so no lane
          for extra in ((), ("--strict",), ("--release", "--strict")):
            with self.subTest(recorded_by=recorded_by, unreadable=unreadable, reads_the_blinker=odd, extra=extra):
              code, data, text = self.run_with(f"garbage:{trees.get(unreadable, '*')}", trees[odd], recorded_by, *extra)
              result = data["results"][0]
              self.assertEqual((code, result["verdict"]), (2, "NOT RUN"))
              self.assertIn("the replay output could not be read", result["error"])
              reads = {odd: 0.0, ("candidate" if odd == "baseline" else "baseline"): 5.0}
              self.assertEqual(result["recorded_out_of_bounds"], [
                {"metric": "lane_eligible_s", "by": recorded_by, "value": 5.0, "limit": {"max": 1.0}, "conflict": True, "read": reads,
                 "read_by": "candidate" if odd == "baseline" else "baseline"}])
              self.assertEqual(data["counts"]["recorded_out_of_bounds"], 1)
              self.assertIn(f"out of bounds in the recording: lane_eligible_s 5 (made by the {recorded_by}; the two builds read the recording differently: "
                            + f"the baseline reads {'0' if odd == 'baseline' else '5'}, the candidate reads {'0' if odd == 'candidate' else '5'})", text)
              # nothing of the recording's side is kept for a later run, and nothing of an output that does not open
              kept = sorted(p.parent.parent.name + "/" + p.name for p in (self.root / "out" / "work").rglob("*.npz"))
              self.assertEqual(kept, [f"{role}/signals.npz" for role in trees if unreadable not in (role, "both")])
    # and where the two read alike, the miss is the one it is with both outputs whole
    for unreadable in ("same", "same2", "*"):
      with self.subTest(unreadable=unreadable, reads="alike"):
        code, data, _ = self.run_with(f"garbage:{unreadable}", "", "baseline")
        self.assertEqual((code, data["results"][0]["verdict"]), (2, "NOT RUN"))
        self.assertEqual(data["results"][0]["recorded_out_of_bounds"], [{"metric": "lane_eligible_s", "by": "baseline", "value": 5.0, "limit": {"max": 1.0}}])

  def test_an_output_that_cannot_be_opened_is_not_taken_again_by_a_later_run(self):
    """With --reuse a kept result is taken again and no worker reads the road for it. An output that does not open
    is never kept, and one that is found kept is not taken: its build is replayed, and reads the recording anew."""
    both_reads = [{"metric": "lane_eligible_s", "by": "baseline", "value": 5.0, "limit": {"max": 1.0}, "conflict": True,
                   "read": {"baseline": 0.0, "candidate": 5.0}, "read_by": "candidate"}]
    for unreadable in ("same", "same2", "*"):
      with self.subTest(unreadable=unreadable):
        code, data, _ = self.run_with(f"garbage:{unreadable}", "same", "baseline")
        self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["recorded_out_of_bounds"]), (2, "NOT RUN", both_reads))
        code, data, _ = self.run_with(f"garbage:{unreadable}", "same", "baseline", "--reuse", after_an_earlier_run=True)
        self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["recorded_out_of_bounds"]), (2, "NOT RUN", both_reads))
        # and once its output opens, the run is judged: the two builds read the recording differently
        code, data, _ = self.run_with(":", "same", "baseline", "--reuse", after_an_earlier_run=True)
        self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["recorded_out_of_bounds"]), (2, "INVALID", both_reads))
    # one that an earlier run kept, under the digest its result names: every check of a kept result holds for it
    for planted in ("baseline", "candidate", "both"):
      with self.subTest(planted=planted):
        code, data, _ = self.run_with(":", "same", "baseline")
        self.assertEqual((code, data["results"][0]["verdict"]), (2, "INVALID"))
        for role in ("baseline", "candidate") if planted == "both" else (planted,):
          [kept] = (self.root / "out" / "work" / role).rglob("signals.npz")
          meta = json.loads((kept.parent / "meta.json").read_text())
          self.assertEqual(hashlib.sha256(kept.read_bytes()).hexdigest(), meta["signals_sha256"])
          kept.write_bytes(b"not an archive")
          (kept.parent / "meta.json").write_text(json.dumps({**meta, "signals_sha256": hashlib.sha256(b"not an archive").hexdigest()}))
          self.assertIsNone(run.reusable(kept.parent, meta["key"]))
        # (the worker of the build it was planted for still writes what does not open: it is replayed, and not taken)
        fake = "garbage:" + {"baseline": "same", "candidate": "same2", "both": "*"}[planted]
        code, data, _ = self.run_with(fake, "same", "baseline", "--reuse", after_an_earlier_run=True)
        self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["recorded_out_of_bounds"]), (2, "NOT RUN", both_reads))
        self.assertIn(run.UNREADABLE, data["results"][0]["error"])

  BOTH_READS = [{"metric": "lane_eligible_s", "by": "baseline", "value": 5.0, "limit": {"max": 1.0}, "conflict": True,
                 "read": {"baseline": 0.0, "candidate": 5.0}, "read_by": "candidate"}]

  def test_signals_that_are_bytes_of_any_other_kind_are_no_result_and_no_error_of_the_run(self):
    """One array by itself loads, and is no archive: read as one, it used to end the run with an error, and the
    report with it. Whatever the bytes are that the digest is right for, the scenario is NOT RUN, the run ends
    with 2, and what each build read of the road is in the report."""
    for kind in ("one-array", "text-array", "date-array", "torn", "nothing", "garbage"):
      for which, roles in (("same", ("baseline",)), ("same2", ("candidate",)), ("*", ("baseline", "candidate"))):
        for extra in ((), ("--reuse",), ("--release", "--strict")):
          with self.subTest(kind=kind, unreadable=which, extra=extra):
            code, data, text = self.run_with(f"{kind}:{which}", "same", "baseline", *extra)
            result = data["results"][0]
            self.assertEqual((code, data["verdict"], result["verdict"], result["recorded_out_of_bounds"]), (2, "NOT RUN", "NOT RUN", self.BOTH_READS))
            for role in roles:
              self.assertIn(f"{role}: {run.UNREADABLE}", result["error"])
            self.assertIn("out of bounds in the recording: lane_eligible_s 5 (made by the baseline; the two builds read the recording differently", text)
            kept = sorted(p.parent.parent.name + "/" + p.name for p in (self.root / "out" / "work").rglob("*.npz"))
            self.assertEqual(kept, [f"{role}/signals.npz" for role in ("baseline", "candidate") if role not in roles])

  def test_what_opens_as_signals(self):
    packed = io.BytesIO()
    np.savez_compressed(packed, a=np.zeros(3), b=np.ones(2, dtype=bool), c=np.arange(4))
    whole = packed.getvalue()
    self.assertEqual(sorted(run.arrays_of(whole) or {}), ["a", "b", "c"])
    self.assertTrue(run.opens(whole))
    one = io.BytesIO()
    np.save(one, np.zeros(3))
    for name, values in (("text", np.array(["x"])), ("dates", np.array(["2020-01-01"], dtype="datetime64[D]")), ("records", np.zeros(2, dtype=[("x", "f8")]))):
      other = io.BytesIO()
      np.savez(other, np.zeros(3), values)
      with self.subTest(holds=name):
        self.assertIsNone(run.arrays_of(other.getvalue()))
    for name, data in (("nothing", b""), ("none", None), ("one array", one.getvalue()), ("text", b"not an archive"), ("cut short", whole[:-20]),
                       ("cut in a member", whole[:60])):
      with self.subTest(bytes=name):
        self.assertIsNone(run.arrays_of(data))
        self.assertFalse(run.opens(data))
    # (An archive with nothing in it is no output either. This used to say that it opens, with no signals to be
    # found where they are looked for: so it was kept, taken again by a later run, and compared, and what its
    # build had read of the road by itself was not asked. See TestAnOutputIsSeriesOfNumbers.)
    empty = io.BytesIO()
    np.savez(empty)
    self.assertIsNone(run.arrays_of(empty.getvalue()))
    self.assertFalse(run.opens(empty.getvalue()))

  def test_a_result_that_cannot_be_written_where_results_are_kept(self):
    """The disk is full when the result of one replay is to be kept. That is no error of the run: the replay is
    not taken, the scenario is NOT RUN, nothing half-kept stays, and what its worker read of the road is reported."""
    real = {"write_whole": run.write_whole, "write_json": run.write_json}

    def full(name, part, role):
      def write(path, *a, **k):
        if Path(path).name == part and f"/work/{role}/" in str(path) and "/run-" not in str(path):
          raise OSError(28, "No space left on device", str(path))
        return real[name](path, *a, **k)
      return mock.patch.object(run, name, write)

    for role in ("baseline", "candidate"):
      for name, part in (("write_whole", "signals.npz"), ("write_json", "meta.json")):
        for extra in ((), ("--release", "--strict")):
          with self.subTest(role=role, cannot_write=part, extra=extra), full(name, part, role):
            code, data, _ = self.run_with(":", "same", "baseline", *extra)
            result = data["results"][0]
            self.assertEqual((code, data["verdict"], result["verdict"], result["recorded_out_of_bounds"]), (2, "NOT RUN", "NOT RUN", self.BOTH_READS))
            self.assertEqual(result["error"], f"{role}: {run.NOT_KEPT}: No space left on device")
            self.assertNotIn(str(self.root), json.dumps(data["results"]))  # (the name of the file is a place of the run: it is not in the report)
            # nothing of the pair is kept for the build whose result could not be written, and the other's is
            kept = sorted(p.parent.parent.name + "/" + p.name for p in (self.root / "out" / "work").rglob("*") if p.name in ("signals.npz", "meta.json"))
            self.assertEqual(kept, [f"{other}/{part}" for other in ("baseline", "candidate") if other != role for part in ("meta.json", "signals.npz")])
    with self.subTest("neither"), mock.patch.object(run, "write_whole", mock.Mock(side_effect=OSError(28, "No space left on device"))):
      code, data, _ = self.run_with(":", "same", "baseline")
      self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["recorded_out_of_bounds"]), (2, "NOT RUN", self.BOTH_READS))
    # a failure that cannot be written down is the failure it was
    with self.subTest("a failed worker"), full("write_json", "meta.json", "baseline"):
      code, data, _ = self.run_with("fail-after:same", "same", "baseline")
      self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["error"], data["results"][0]["recorded_out_of_bounds"]),
                       (2, "NOT RUN", "baseline: worker exited with status 1", self.BOTH_READS))

  def test_a_replay_that_has_nowhere_to_work(self):
    """Its directory cannot be made. No worker of that build reads the recording, so its read of the road is not
    known: the scenario is NOT RUN on what the other build read, and says whose read that is."""
    real = run.private.make_dir

    def no_room(role):
      def make(path, *a, **k):
        if f"/work/{role}/" in str(path):
          raise OSError(28, "No space left on device", str(path))
        return real(path, *a, **k)
      return mock.patch.object(run.private, "make_dir", make)

    by_the_other = {"metric": "lane_eligible_s", "by": "baseline", "value": 5.0, "limit": {"max": 1.0}, "read_by": "candidate"}
    for role, read in (("baseline", by_the_other), ("candidate", None)):
      with self.subTest(role=role), no_room(role):
        code, data, _ = self.run_with(":", "same" if role == "candidate" else "", "baseline")
        result = data["results"][0]
        self.assertEqual((code, result["verdict"], result["error"]), (2, "NOT RUN", f"{role}: {run.NOT_WRITTEN}: No space left on device"))
        # (with the candidate's worker gone, the baseline's own read stands: by it, here, the blinker was on, and no limit was missed)
        self.assertEqual(result["recorded_out_of_bounds"], [read] if read else [])

  def test_a_worker_that_does_not_say_it_read_the_recording_to_its_end(self):
    """A result is of the whole recording by the worker's word that it read it to its end. One that says it read
    part of it, and one that never says, has neither a result that is taken nor a recording's side that is: what
    the truck did on the road is not reported from part of a recording."""
    for read, why in (("unsaid", run.NOT_SAID_WHOLE), ("cut", run.NOT_WHOLE)):
      for fake, failed in ((":", ()), ("fail-after:same", ("baseline",)), ("die-after:same2", ("candidate",)), ("garbage:same", ())):
        for extra in ((), ("--strict",), ("--release",), ("--declare", "*:*")):
          with self.subTest(read=read, fake=fake, extra=extra), mock.patch.dict(os.environ, {"GATE_FAKE_READ": read}):
            code, data, text = self.run_with(fake, "", "baseline", *extra)
            result = data["results"][0]
            self.assertEqual((code, data["verdict"], result["verdict"], result["recorded_out_of_bounds"]), (2, "NOT RUN", "NOT RUN", []))
            for role in ("baseline", "candidate"):
              if role not in failed:
                self.assertIn(f"{role}: {why}", result["error"])
            self.assertNotIn("out of bounds in the recording", text)
            # and nothing of it is kept for a later run to take
            self.assertEqual(sorted(p.name for p in (self.root / "out" / "work").rglob("*.npz")), [])
    # (said, and whole: the run is judged, and the miss on the road is reported)
    code, data, _ = self.run_with(":", "", "baseline")
    result = data["results"][0]
    self.assertEqual((code, result["verdict"], [m["metric"] for m in result["recorded_out_of_bounds"]]), (0, "PASS", ["lane_eligible_s"]))

  def test_two_builds_that_read_alike_are_as_before(self):
    for blinker in ("", "same,same2"):
      with self.subTest(blinker=blinker):
        _, data, text = self.run_with(":", blinker, "baseline")
        misses = data["results"][0]["recorded_out_of_bounds"]
        self.assertEqual(misses, [] if blinker else [{"metric": "lane_eligible_s", "by": "baseline", "value": 5.0, "limit": {"max": 1.0}}])
        self.assertNotIn("read the recording differently", text)


class TestATreeThatChangesDoesNotTakeTheRoadWithIt(RoadRuns):
  """A build whose tree changes while its replay runs has no replay that is taken as its own. What its worker read
  of the recording, before it replayed anything, is still what was read of the road: a limit the truck missed
  there is reported, by that build's read where it is the build that made the recording."""
  TREES = ()

  def setUp(self):
    super().setUp()
    for name in ("same", "same2"):
      make_checkout(self.root / name, **{".gitignore": "__pycache__/\n"})
      self.make_tree(self.root / name)
      git(self.root / name, "add", "-A")
      git(self.root / name, "commit", "-q", "-m", "environment")

  def restored(self):
    for name in ("same", "same2"):
      git(self.root / name, "checkout", "-q", "--", ".")
      git(self.root / name, "clean", "-qfd")

  def test_the_miss_is_kept_by_the_read_of_the_build_whose_tree_changed(self):
    trees = {"baseline": "same", "candidate": "same2"}
    for how in ("edit-tree", "new-file"):
      for changed in ("baseline", "candidate", "both"):
        for recorded_by in ("baseline", "candidate"):
          for odd in ("baseline", "candidate", None):  # the build whose worker reads the blinker as on, and so no lane
            for extra in ((), ("--release", "--strict")):
              with self.subTest(how=how, changed=changed, recorded_by=recorded_by, reads_the_blinker=odd, extra=extra):
                self.restored()
                code, data, text = self.run_with(f"{how}:{trees.get(changed, '*')}", trees.get(odd, ""), recorded_by, *extra)
                result = data["results"][0]
                self.assertEqual((code, data["verdict"], result["verdict"]), (2, "NOT RUN", "NOT RUN"))
                for role in trees if changed == "both" else (changed,):
                  self.assertIn(f"{role}: {run.TREE_CHANGED}", result["error"])
                expected = {"metric": "lane_eligible_s", "by": recorded_by, "value": 5.0, "limit": {"max": 1.0}}
                if odd is not None:
                  reads = {odd: 0.0, ("candidate" if odd == "baseline" else "baseline"): 5.0}
                  expected.update(conflict=True, read=reads, read_by="candidate" if odd == "baseline" else "baseline")
                  self.assertIn("the two builds read the recording differently", text)
                self.assertEqual(result["recorded_out_of_bounds"], [expected])
                self.assertIn(f"out of bounds in the recording: lane_eligible_s 5 (made by the {recorded_by}", text)
                # nothing of a build whose tree changed is kept, and the recording's side of neither
                kept = sorted(p.parent.parent.name + "/" + p.name for p in (self.root / "out" / "work").rglob("*.npz"))
                self.assertEqual(kept, [f"{role}/signals.npz" for role in trees if changed not in (role, "both")])

  def test_trees_that_did_not_change_are_judged_as_before(self):
    code, data, _ = self.run_with(":", "", "baseline")
    self.assertEqual((code, data["results"][0]["verdict"]), (0, "PASS"))
    self.assertEqual(data["results"][0]["recorded_out_of_bounds"], [{"metric": "lane_eligible_s", "by": "baseline", "value": 5.0, "limit": {"max": 1.0}}])


class TestWhatTheGateWritesIsItsOwnersAlone(RunnerCase):
  """Under the usual umask (022) a new file is everyone's to read and a new directory everyone's to list. What the
  gate makes holds a recorded drive, so it is made for its owner alone, whatever the umask; and what was there
  before the run keeps the mode it had."""

  def setUp(self):
    super().setUp()
    old = os.umask(0o022)
    self.addCleanup(os.umask, old)

  @staticmethod
  def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)

  def modes(self, top):
    return {str(path.relative_to(top)): self.mode(path) for path in sorted(top.rglob("*"))}

  def gate_noting(self, candidate, *extra, **more):
    said = io.StringIO()
    with contextlib.redirect_stderr(said):
      code, data = self.gate(candidate, *extra, **more)
    return code, data, said.getvalue()

  def test_a_run_makes_nothing_that_others_can_read(self):
    out = self.root / "out"
    for name, candidate, fake in (("two builds alike", "same", ":"), ("two that differ", "shifted", ":"), ("a worker that fails", "same", "fail-after:same"),
                                  ("one that fails and keeps what it wrote", "same", "says:same")):
      with self.subTest(case=name):
        shutil.rmtree(out, ignore_errors=True)
        with mock.patch.dict(os.environ, {"GATE_FAKE_SAYS": "nothing of note"}):
          said = self.gate_noting(candidate, fake=fake)[2]
        found = self.modes(out)
        self.assertEqual(self.mode(out), 0o700)
        self.assertLessEqual({"report.json", "report.md", ".report.lock", "work", "work/baseline", "work/candidate", "work/baseline/one", "work/candidate/two",
                              "work/baseline/one/.lock", "work/baseline/one/meta.json", "work/baseline/one/worker.log",
                              "work/candidate/two/meta.json"}, set(found))
        self.assertEqual({name: oct(mode) for name, mode in found.items() if mode != (0o700 if (out / name).is_dir() else 0o600)}, {})
        self.assertEqual((said, [name for name in found if ".tmp" in name or "run-" in name or "identify-" in name]), ("", []))
    self.assertIn("work/baseline/one/card.stderr.txt", found)  # (what a failed worker kept, written again by the runner)

  def test_while_a_worker_runs_its_own_directory_and_what_is_in_it_are_too(self):
    seen = {}
    work_in = run.work_in

    def looking(own, *args, **kwargs):
      try:
        return work_in(own, *args, **kwargs)
      finally:
        inside = {p.name: self.mode(p) for p in own.iterdir() if p.name in ("worker.log", "isolation.token")}
        seen[own.name[:4]] = (self.mode(own), self.mode(own.parent), inside)
    with mock.patch.object(run, "work_in", looking):
      self.gate("same")
    self.assertEqual(seen["run-"], (0o700, 0o700, {"worker.log": 0o600}))
    job_mode = []
    private_file = run.private_file

    def noting(path, text):
      private_file(path, text)
      job_mode.append((path.name, self.mode(path)))
    shutil.rmtree(self.root / "out")
    with mock.patch.object(run, "private_file", noting):
      self.gate("same")
    self.assertEqual(set(job_mode), {("job.json", 0o600)})

  def test_what_was_there_before_keeps_its_mode_and_the_run_says_so(self):
    out = self.root / "out"
    out.mkdir()                       # the user's own, made under their umask
    (out / "notes.txt").write_text("mine")
    (out / "report.md").write_text("an older report")
    kept = out / "work" / "baseline" / "one"
    kept.mkdir(parents=True)
    (kept / ".lock").write_text("")
    (kept / "meta.json").write_text("{}")
    (kept / "mine.txt").write_text("a note beside it")
    before = self.modes(out)
    self.assertEqual({before[name] for name in ("notes.txt", "report.md", "work/baseline/one/.lock", "work/baseline/one/meta.json")}, {0o644})
    self.assertEqual((self.mode(out), before["work"], before["work/baseline"], before["work/baseline/one"]), (0o755, 0o755, 0o755, 0o755))
    code, data, said = self.gate_noting("same")
    self.assertEqual((code, data["verdict"]), (0, "PASS"))
    after = self.modes(out)
    # nothing that was there has another mode, except what the run replaced with a file of its own
    self.assertEqual(self.mode(out), 0o755)
    untouched = ("notes.txt", "work", "work/baseline", "work/baseline/one", "work/baseline/one/.lock", "work/baseline/one/mine.txt")
    self.assertEqual({name: oct(after[name]) for name in untouched}, {name: oct(before[name]) for name in untouched})
    self.assertEqual(((out / "notes.txt").read_text(), (kept / "mine.txt").read_text()), ("mine", "a note beside it"))
    self.assertEqual((after["report.md"], after["report.json"], after["work/baseline/one/meta.json"], after["work/baseline/one/signals.npz"]), (0o600,) * 4)
    # what the run made beside it is its owner's alone
    self.assertEqual((after["work/candidate"], after["work/candidate/one"], after["work/baseline/two"], after["work/candidate/one/meta.json"]),
                     (0o700, 0o700, 0o700, 0o600))
    # and it says which of the directories it was given are open, once each
    self.assertEqual(said.count("is open to others (mode 755)"), 2)
    self.assertIn(f"note: {out} was there before this run and is open to others (mode 755). The gate does not change it", said)
    self.assertIn(f"note: {out / 'work'} was there before this run", said)
    # a second run finds its own directories and files, and changes none of them
    again = self.gate_noting("same")[2]
    self.assertEqual((self.modes(out), again.count("is open to others")), (after, 2))

  def test_a_directory_of_the_users_that_is_private_already_is_not_spoken_of(self):
    out = self.root / "out"
    out.mkdir(mode=0o700)
    work = self.root / "elsewhere" / "work"
    code, _, said = self.gate_noting("same", "--work", str(work))
    self.assertEqual((code, said), (0, ""))
    self.assertEqual((self.mode(work.parent), self.mode(work), self.mode(work / "baseline" / "one" / "meta.json")), (0o700, 0o700, 0o600))
    self.assertFalse((out / "work").exists())

  def test_the_helpers(self):
    from tools.rivpilot.gate import private
    top = self.root / "p"
    top.mkdir()                                  # 0755: the user's
    private.make_dirs(top / "a" / "b" / "c")
    self.assertEqual([self.mode(p) for p in (top, top / "a", top / "a" / "b", top / "a" / "b" / "c")], [0o755, 0o700, 0o700, 0o700])
    private.make_dirs(top / "a" / "b" / "c")     # again: nothing to do, nothing changed
    os.chmod(top / "a", 0o750)
    private.make_dirs(top / "a" / "d")
    self.assertEqual((self.mode(top / "a"), self.mode(top / "a" / "d")), (0o750, 0o700))
    private.make_dir(top / "e")
    self.assertEqual(self.mode(top / "e"), 0o700)
    with self.assertRaises(FileExistsError):
      private.make_dir(top / "e")
    (top / "file").write_text("x")
    with self.assertRaises(FileExistsError):
      private.make_dirs(top / "file")
    private.write_bytes(top / "new", b"x")
    with open(top / "appended", "a", opener=private.owner_only) as f:
      f.write("x")
    self.assertEqual((self.mode(top / "new"), self.mode(top / "appended"), self.mode(top / "file")), (0o600, 0o600, 0o644))
    # a file that is there is opened as it is: written to, and its mode left alone
    private.write_bytes(top / "file", b"yy")
    with open(top / "file", "a", opener=private.owner_only) as f:
      f.write("z")
    self.assertEqual(((top / "file").read_text(), self.mode(top / "file")), ("yyz", 0o644))
    self.assertEqual((private.open_to_others(top), private.open_to_others(top / "a"), private.open_to_others(top / "e"), private.open_to_others(top / "none")),
                     ("755", "750", None, None))

  def test_what_a_worker_and_the_sandbox_write_themselves(self):
    top = self.root / "w"
    top.mkdir(mode=0o700)
    worker.write_atomic(top / "meta.json", b"{}")
    digest = worker.save_arrays(top, "signals.npz", {"a": np.arange(3.0)})
    self.assertEqual(digest, hashlib.sha256((top / "signals.npz").read_bytes()).hexdigest())
    with np.load(top / "signals.npz") as saved:
      self.assertEqual(saved["a"].tolist(), [0.0, 1.0, 2.0])
    with mock.patch.object(warm_start, "REPORT", [str(top / "decisions.jsonl")]), mock.patch.object(warm_start, "DECISIONS", []):
      warm_start.tell("a hook", True)
      warm_start.tell("a hook", False, "why")
    self.assertEqual(len((top / "decisions.jsonl").read_text().splitlines()), 2)
    isolated.write_receipt({"receipt": str(top / "receipt.json"), "token": "t"}, confirmed=True)
    self.assertEqual(json.loads((top / "receipt.json").read_text()), {"confirmed": True, "token": "t"})
    self.assertEqual({p.name: oct(self.mode(p)) for p in top.iterdir()},
                     dict.fromkeys(("meta.json", "signals.npz", "decisions.jsonl", "receipt.json"), "0o600"))
    # the token a sandboxed replay is recognised by, written when its command is put together (nothing is run)
    command, why = isolation.Sandbox("/x/bwrap").command([sys.executable, "-c", "pass"], top, str(top))
    self.assertEqual((command is not None, why, self.mode(top / "isolation.token"), len((top / "isolation.token").read_text())), (True, None, 0o600, 32))


class TestAStepHoldsAMeasurementNoLongerThanASeriesMayStop(unittest.TestCase):
  """A step holds the last message of a series that is valid. Messages that are sent and are not valid leave it
  held exactly as messages that are not sent do, and it is held to the same longest time (MAX_GAP_S) either way,
  whatever share of a long window the stretch is."""
  A = "a" * 40
  SOURCES = ("log/carState", "log/modelV2", "log/carControl", "out/carControl", "log/radarState", "out/radarState", "out/longitudinalPlan",
             "out/vehicleParameters")
  COMMITS = {"baseline": "a" * 40, "candidate": "b" * 40}

  def a_minute(self, kind="lane_keep"):
    t, arrays = drive(60.5)
    return {**scenario(kind, t, recorded_commit=self.A), "window": [0.0, 60.0]}, arrays

  @staticmethod
  def not_valid(arrays, source, first_at, count):
    out = copy(arrays)
    first = int(np.flatnonzero(np.abs(out[f"{source}/t"] - first_at) < 1e-9)[0])
    out[f"{source}/msgValid"][first:first + count] = 0.0
    return out

  @staticmethod
  def missing(arrays, source, first_at, count):
    out = copy(arrays)
    first = int(np.flatnonzero(np.abs(out[f"{source}/t"] - first_at) < 1e-9)[0])
    for key in [k for k in out if k.startswith(source + "/")]:
      out[key] = np.delete(out[key], np.arange(first, first + count))
    return out

  def test_the_fixture_and_the_limits(self):
    sc, arrays = self.a_minute()
    self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
    self.assertEqual((metrics.MAX_GAP_S, metrics.MIN_OK_SHARE, metrics.EDGE_SLACK_S), (0.5, 0.99, 0.25))

  def test_messages_that_are_not_valid_are_held_to_what_missing_messages_are(self):
    """49 messages in a row leave 0.50 s between two measurements, which is the longest a series may stop for; 50
    leave 0.51 s. Fifty of the six thousand messages of a minute are under one in a hundred of them."""
    sc, arrays = self.a_minute()
    for source in self.SOURCES:
      for count, verdict in ((49, "PASS"), (50, "INVALID"), (51, "INVALID"), (60, "INVALID")):
        with self.subTest(source=source, count=count):
          flagged, gone = self.not_valid(arrays, source, 30.0, count), self.missing(arrays, source, 30.0, count)
          self.assertLess(count / 6001, 1 - metrics.MIN_OK_SHARE)
          self.assertEqual(set(in_every_mode(sc, flagged, flagged).values()), {verdict})
          self.assertEqual(set(in_every_mode(sc, gone, gone).values()), {verdict})
          if verdict == "INVALID":
            said = evaluate(sc, flagged, flagged, commits=self.COMMITS)["invalid"]
            self.assertTrue(any(f"{source} has no valid message for {(count + 1) / HZ:.2f} s of the window" in why for why in said), said)
    # (frames on the wire in messages that are not valid are held to more than this: a request in force in one is
    # no request. Half a second of them is not judged either way.)
    for source in ("out/wire/angle", "out/wire/accel", "out/wire/torque"):
      with self.subTest(source=source):
        flagged = self.not_valid(arrays, source, 30.0, 50)
        self.assertEqual(set(in_every_mode(sc, flagged, flagged).values()), {"INVALID"})
        t0, t1 = metrics.window_of(sc)
        prefix, name = source.split("/", 1)
        self.assertIn(f"{source} has no valid message for 0.51 s of the window: what its steps hold there is no measurement of then",
                      metrics.series_problems(Signals(flagged), prefix, name, metrics.WIRE_COLUMNS, t0, t1))

  def test_whichever_build_has_them(self):
    sc, arrays = self.a_minute()
    flagged = self.not_valid(arrays, "out/carControl", 30.0, 51)
    for base, cand in ((arrays, flagged), (flagged, arrays)):
      self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"INVALID"})

  def test_what_the_stretch_would_have_hidden(self):
    """The lane lines say the truck is 1.6 m off the middle of its lane in 51 messages that are not valid. The steps
    there hold the line before them: half a second in which where the truck sat is not measured."""
    sc, arrays = self.a_minute()
    hidden = self.not_valid(arrays, "log/modelV2", 30.0, 51)
    inside = (hidden["log/modelV2/t"] >= 30.0 - 1e-9) & (hidden["log/modelV2/t"] < 30.51 - 1e-9)
    hidden["log/modelV2/laneLeftY"][inside], hidden["log/modelV2/laneRightY"][inside] = -0.2, 3.4
    self.assertEqual(set(in_every_mode(sc, hidden, hidden).values()), {"INVALID"})

  def test_to_the_windows_end_and_from_before_its_start(self):
    sc, arrays = self.a_minute()
    for source in ("log/carState", "out/carControl", "log/modelV2"):
      # (the last measurement 0.50 s and 0.51 s before the window ends)
      for first_at, count, verdict in ((59.51, 99, "PASS"), (59.50, 100, "INVALID")):
        with self.subTest(source=source, first_at=first_at):
          flagged = self.not_valid(arrays, source, first_at, count)
          self.assertEqual(set(in_every_mode(sc, flagged, flagged).values()), {verdict})
      # (the window begins 0.31 s after the last measurement before it, and the first one in it comes 0.26 s later:
      # 0.57 s from the one to the other, of which neither side of the window's start has more than half a second)
      late = {**sc, "window": [0.3, 60.0]}
      flagged = self.not_valid(arrays, source, 0.0, 56)
      with self.subTest(source=source, held="from before the window"):
        self.assertEqual(set(in_every_mode(late, arrays, arrays).values()), {"PASS"})
        self.assertEqual(set(in_every_mode(late, flagged, flagged).values()), {"INVALID"})
        self.assertTrue(any(f"{source} has no valid message for 0.57 s" in why for why in evaluate(late, flagged, flagged, commits=self.COMMITS)["invalid"]))
        self.assertEqual(set(in_every_mode(late, self.not_valid(arrays, source, 0.0, 30), self.not_valid(arrays, source, 0.0, 30)).values()), {"PASS"})

  def test_a_flag_that_is_no_number_does_not_say_a_message_is_valid(self):
    """Counted with the messages that are not valid, and a value the window reads that is none: also for a flag of
    a series no limit asks for by name."""
    sc, arrays = self.a_minute()
    for source in ("log/radarState", "out/radarState", "log/carState", "out/wire/angle"):
      for bad in (float("nan"), float("inf"), float("-inf")):
        with self.subTest(source=source, bad=bad):
          odd = copy(arrays)
          odd[f"{source}/msgValid"][3000] = bad
          t0, t1 = metrics.window_of(sc)
          prefix, name = source.split("/", 1)
          columns = ("lead0.status",) if "radar" in name else ()
          self.assertIn(f"{source}/msgValid is not finite", metrics.series_problems(Signals(odd), prefix, name, columns, t0, t1))
          self.assertEqual(set(in_every_mode(sc, odd, odd).values()), {"INVALID"})
          # and it does not switch off the count of the messages around it that are not valid
          odd[f"{source}/msgValid"][100:6001:3] = 0.0
          odd[f"{source}/msgValid"][3000] = bad
          said = metrics.series_problems(Signals(odd), prefix, name, (), t0, t1)
          self.assertTrue(any("messages not valid (" in why for why in said), said)


class TestTheTruckWasAsFastAsTheCarSaidAtAMomentBeforeTheWindowToo(unittest.TestCase):
  """The radar's message a window begins on was sent before it. How fast the truck was then is what the car said
  last at that moment, and not what it says at the window's first step; and where the car had said nothing by
  then, the speed is not known, which is not a speed of zero."""
  A = "a" * 40

  def held(self, speed_before=3.01, speed_from_start=2.99, start=3.005, takeover_at=3.006, car_from=None, later=False):
    """The radar's one message with a vehicle (4 m ahead, closing at 3.01 m/s) is sent at 3.000 s and the window
    starts at `start`. The car said `speed_before` when it was sent and says `speed_from_start` from the window's
    start. The driver takes over. later: the truck is at 3.01 m/s again from 3.010 s, and from 3.100 s on the
    radar shows the vehicle 30 m ahead."""
    t, out = drive(9.0, speed_before)
    for moment in (start, takeover_at):
      if abs(moment * HZ - round(moment * HZ)) > 1e-6:
        out = with_sample(out, "log/carState", moment)
    out = copy(out)
    sent = out["log/carState/t"]
    out["log/carState/vEgo"][sent >= start - 1e-9] = speed_from_start
    if later:
      out["log/carState/vEgo"][sent >= 3.010 - 1e-9] = 3.01
    out["log/carState/brakePressed"][sent >= takeover_at - 1e-9] = 1.0
    if car_from is not None:  # (the car's series begins here: nothing of it before)
      for key in [k for k in out if k.startswith("log/carState/")]:
        out[key] = out[key][sent >= car_from - 1e-9]
    for prefix in ("log", "out"):
      sent = out[f"{prefix}/radarState/t"]
      for shown, room in ((np.abs(sent - 3.0) < 1e-9, 4.0), *(((sent >= 3.1 - 1e-9, 30.0),) if later else ())):
        for column, value in (("lead0.status", 1.0), ("lead0.dRel", room), ("lead0.vRel", -3.01)):
          out[f"{prefix}/radarState/{column}"][shown] = value
    return {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [start, 8.0]}, out

  def test_the_speed_of_a_moment_before_the_window(self):
    sc, arrays = self.held()
    scene = metrics.Scene(Signals(arrays), sc)
    asked = np.array([2_990_000_000, 3_000_000_000, 3_004_999_999, 3_005_000_000, 3_005_500_000])
    self.assertEqual(scene.speed_at(asked).tolist(), [3.01, 3.01, 3.01, 2.99, 2.99])
    # (and no speed where the car has said none, where what it said is no number, or where it said it too long ago)
    sc, arrays = self.held(speed_from_start=3.01, car_from=3.010, takeover_at=3.012)
    scene = metrics.Scene(Signals(arrays), sc)
    self.assertTrue(np.isnan(scene.speed_at(np.array([3_000_000_000, 3_005_000_000, 3_009_999_999]))).all())
    self.assertEqual(scene.speed_at(np.array([3_010_000_000])).tolist(), [3.01])
    sc, arrays = self.held()
    arrays["log/carState/vEgo"][np.abs(arrays["log/carState/t"] - 3.0) < 1e-9] = np.nan
    self.assertTrue(np.isnan(metrics.Scene(Signals(arrays), sc).speed_at(np.array([3_000_000_000]))).all())
    t, sparse = drive(9.0, 3.01)
    for key in [k for k in sparse if k.startswith("log/carState/")]:
      sparse[key] = sparse[key][(t < 2.0) | (t > 2.6)]
    scene = metrics.Scene(Signals(sparse), {**scenario("stopped_lead", t), "window": [1.0, 8.0]})
    known = scene.speed_at(np.array([2_490_000_000, 2_491_000_000, 2_600_000_000, 2_610_000_000]))
    self.assertEqual((known[0], bool(np.isnan(known[1])), bool(np.isnan(known[2])), known[3]), (3.01, True, True, 3.01))

  def test_a_truck_slower_at_the_windows_first_step_was_as_fast_as_it_was_when_the_radar_sent(self):
    """Judged number for number as a truck that stays at 3.01 m/s is: the message is not left out because the
    window's first step, five milliseconds after it, holds 2.99 m/s."""
    sc, steady = self.held(speed_from_start=3.01)
    reference = evaluate(sc, steady, steady, strict=True)
    self.assertAlmostEqual(metric(reference, "onset_ttc_s")["candidate"], 4.0 / 3.01, places=9)
    self.assertEqual((reference["verdict"], reference["invalid"]), ("FAIL", []))
    for start, takeover_at in ((3.005, 3.006), (3.0015, 3.003), (3.009, 3.0095)):
      with self.subTest(start=start):
        sc, arrays = self.held(start=start, takeover_at=takeover_at)
        strict = evaluate(sc, arrays, arrays, strict=True)
        self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))
        self.assertLessEqual({"onset_ttc_s", "required_decel_peak"}, set(strict["out_of_bounds"]))
        for name in ("onset_ttc_s", "required_decel_at_onset", "required_decel_peak"):
          self.assertEqual(metric(strict, name)["candidate"], metric(reference, name)["candidate"])
        self.assertEqual({v for (_, is_strict, release), v in in_every_mode(sc, arrays, arrays).items() if is_strict and not release}, {"FAIL"})

  def test_a_later_message_that_is_harmless_does_not_make_up_for_it(self):
    """With a second message at a speed that is judged, the first one used to drop out without a word: the stop
    then passed in every mode on the harmless one alone."""
    sc, arrays = self.held(takeover_at=3.2, later=True)
    strict = evaluate(sc, arrays, arrays, strict=True)
    self.assertAlmostEqual(metric(strict, "onset_ttc_s")["candidate"], 4.0 / 3.01, places=9)
    self.assertAlmostEqual(metric(strict, "required_decel_peak")["candidate"], 3.01 ** 2 / (2.0 * (4.0 - 3.0)), places=9)
    self.assertEqual((strict["verdict"], strict["invalid"]), ("FAIL", []))
    self.assertEqual({v for (_, is_strict, release), v in in_every_mode(sc, arrays, arrays).items() if is_strict and not release}, {"FAIL"})

  def test_a_truck_that_was_slower_when_the_radar_sent_is_still_not_judged(self):
    """The speed below which nothing is judged is what it was: 2.99 m/s when the message was sent, and at the one
    step that holds it, is below it."""
    sc, arrays = self.held(speed_before=2.99, speed_from_start=2.99, takeover_at=3.2, later=True)
    strict = evaluate(sc, arrays, arrays, strict=True)
    self.assertEqual(metrics.CREEP_SPEED, 3.0)
    self.assertAlmostEqual(metric(strict, "onset_ttc_s")["candidate"], 30.0 / 3.01, places=9)
    self.assertEqual((strict["verdict"], strict["invalid"]), ("PASS", []))

  def test_a_speed_the_car_has_not_said_is_not_a_speed_of_zero(self):
    """The car's series begins five milliseconds into the window. How fast the truck was when the radar sent its
    message is not known: the stop cannot be judged, with or without a later message that can."""
    for later in (False, True):
      with self.subTest(later=later):
        sc, arrays = self.held(speed_from_start=3.01, car_from=3.010, takeover_at=3.2, later=later)
        self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"INVALID"})
        said = evaluate(sc, arrays, arrays)["invalid"]
        no_speed = "log/radarState gives the range to a vehicle ahead in 1 messages at moments the car gives no valid speed"
        self.assertTrue(any(no_speed in why for why in said), said)
        self.assertTrue(any("log/carState has no valid speed of the truck for the window's first step" in why for why in said), said)

  def test_a_stop_at_a_line_whose_first_steps_have_no_speed(self):
    t, arrays = stop()
    sc = {**scenario("red_light", t, stop_gap_m=4.0, recorded_commit=self.A), "window": [1.0, float(t[-1])]}
    self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"PASS"})
    late = copy(arrays)
    for key in [k for k in late if k.startswith("log/carState/")]:
      late[key] = late[key][arrays["log/carState/t"] >= 1.2 - 1e-9]
    self.assertEqual(set(in_every_mode(sc, late, late).values()), {"INVALID"})
    self.assertTrue(any("no valid speed of the truck for the window's first step" in why for why in evaluate(sc, late, late)["invalid"]))

  def test_two_builds_that_read_that_speed_differently_did_not_read_one_recording(self):
    """The car's sample in force when the radar sent the message the window begins on is read, so it is one of
    those the two builds have to have read alike: here it lies 0.2 s before the window, the radar's message 0.1 s."""
    t, arrays = drive(9.0, 3.01)
    sc = {**scenario("stopped_lead", t, recorded_commit=self.A), "window": [3.105, 8.0]}
    arrays = copy(arrays)
    for key in [k for k in arrays if k.startswith("log/carState/")]:  # (the car says nothing between 2.90 s and 3.10 s)
      arrays[key] = arrays[key][(t <= 2.9 + 1e-9) | (t >= 3.1 - 1e-9)]
    for prefix in ("log", "out"):  # (and the radar sends nothing between 3.00 s and 3.20 s)
      keep = (t <= 3.0 + 1e-9) | (t >= 3.2 - 1e-9)
      for key in [k for k in arrays if k.startswith(f"{prefix}/radarState/")]:
        arrays[key] = arrays[key][keep]
      at = np.abs(arrays[f"{prefix}/radarState/t"] - 3.0) < 1e-9
      for column, value in (("lead0.status", 1.0), ("lead0.dRel", 40.0), ("lead0.vRel", -3.01)):
        arrays[f"{prefix}/radarState/{column}"][at] = value
    self.assertEqual(metrics.same_recording(Signals(arrays), Signals(arrays), sc), [])
    other = copy(arrays)
    other["log/carState/vEgo"][np.abs(other["log/carState/t"] - 2.9) < 1e-9] = 2.99
    self.assertIn("the two builds read log/carState/vEgo of the recording differently", metrics.same_recording(Signals(arrays), Signals(other), sc))
    self.assertEqual(set(in_every_mode(sc, arrays, other).values()), {"INVALID"})
    # (a sample before that one is not read, and may differ)
    other = copy(arrays)
    other["log/carState/vEgo"][np.abs(other["log/carState/t"] - 2.89) < 1e-9] = 2.99
    self.assertEqual(metrics.same_recording(Signals(arrays), Signals(other), sc), [])


class TestAStopBehindAVehicleEndsWithAGapThatWasMeasured(unittest.TestCase):
  """A stop behind a vehicle is judged by the gap it ended with. Where the radar does not show the vehicle at the
  moment what is judged ends, that gap is not known, however long before the radar last showed it, and nothing
  stands in for it: least of all where the truck itself came to stand, which is a gap of nothing for every stop.
  What the radar did show on the way is still measured."""
  A = "a" * 40
  REST = 12.36  # (the fixture's truck is under the speed it is at rest below from here: 0.28 m/s, and 0.0182 m from where it stands)
  NO_GAP = ("the recording's radar shows no vehicle ahead at the moment the truck came to rest: the gap a stop behind a vehicle ended with is not "
            + "known (stop_gap_m names it)")
  WITHIN_A_SECOND = ("the recording's radar shows no vehicle ahead at the step the truck came to rest and one within 1 s of it: the gap it stopped at "
                     + "is not known (stop_gap_m names it)")

  @staticmethod
  def lost(arrays, from_s, until_s=1e9, sides=("log", "out")):
    out = copy(arrays)
    for prefix in sides:
      gone = (out[f"{prefix}/radarState/t"] >= from_s - 1e-9) & (out[f"{prefix}/radarState/t"] < until_s)
      for column in ("lead0.status", "lead0.dRel", "lead0.vRel"):
        out[f"{prefix}/radarState/{column}"][gone] = 0.0
    return out

  @staticmethod
  def rolling_on(arrays, rest):
    """A candidate that asks for 2 m/s^2 more for a second and a half after the stop, and then for as much less:
    over four metres further on."""
    out = copy(arrays)
    for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
      sent = out[f"{source}/t"]
      out[f"{source}/{column}"][(sent >= rest + 0.2 - 1e-9) & (sent < rest + 1.7 - 1e-9)] += 2.0
      out[f"{source}/{column}"][(sent >= rest + 1.7 - 1e-9) & (sent < rest + 3.2 - 1e-9)] -= 2.0
    return out

  def test_the_fixture(self):
    for gap, strict in ((6.0, "PASS"), (2.0, "FAIL")):
      t, arrays = lead_stop(gap=gap)
      sc = scenario("stopped_lead", t, recorded_commit=self.A)
      scene = metrics.Scene(Signals(arrays), sc)
      self.assertEqual((scene.rest_ns, round(float(scene.gap or 0.0), 9), scene.problems), (int(round(self.REST * 1e9)), round(gap + 0.0182, 9), []))
      verdicts = in_every_mode(sc, arrays, arrays)
      self.assertEqual({v for (_, is_strict, _), v in verdicts.items() if not is_strict}, {"PASS"})
      self.assertEqual({v for (_, is_strict, release), v in verdicts.items() if is_strict and not release}, {strict})
      self.assertEqual(set(in_every_mode(sc, arrays, self.rolling_on(arrays, self.REST)).values()), {"FAIL"})

  def test_a_vehicle_the_radar_stops_showing_before_the_rest(self):
    """Whether it stops showing it half a second or three seconds before the truck stands: the gap is not known and
    the stop is not judged, in any mode, for the same build and for one that rolls on after it."""
    for gap in (6.0, 2.0):
      t, clean = lead_stop(gap=gap)
      sc = scenario("stopped_lead", t, recorded_commit=self.A)
      for before, why in ((0.5, self.WITHIN_A_SECOND), (0.99, self.WITHIN_A_SECOND), (1.01, self.NO_GAP), (1.5, self.NO_GAP), (3.0, self.NO_GAP),
                          (6.0, self.NO_GAP)):
        with self.subTest(gap=gap, before=before):
          recorded = self.lost(clean, self.REST - before)
          scene = metrics.Scene(Signals(recorded), sc)
          self.assertEqual((scene.gap, scene.problems), (None, [why]))
          for cand in (recorded, self.rolling_on(recorded, self.REST)):
            self.assertEqual(set(in_every_mode(sc, recorded, cand).values()), {"INVALID"})
            self.assertIn(f"candidate: {why}", evaluate(sc, recorded, cand)["invalid"])

  def test_where_the_truck_came_to_stand_is_not_where_a_vehicle_stood(self):
    """The room to the truck's own resting point is braked for and is no gap: it used to be one of nothing at the
    stop, for every such stop alike, and the recording itself was then reported as touching the vehicle."""
    found = {}
    for gap in (6.0, 2.0):
      t, clean = lead_stop(gap=gap)
      sc = scenario("stopped_lead", t, recorded_commit=self.A)
      recorded = self.lost(clean, self.REST - 1.5)
      strict = evaluate(sc, recorded, recorded, strict=True)
      found[gap] = metric(strict, "lead_gap_min_m")["candidate"]
      # (the nearest the radar showed the vehicle: its last range before it stopped showing it)
      shown = recorded["log/radarState/lead0.dRel"][recorded["log/radarState/lead0.status"] > 0.5]
      self.assertAlmostEqual(found[gap], float(shown.min()), places=9)
      self.assertGreater(found[gap], gap)
      self.assertEqual(metric(strict, "lead_contact")["candidate"], 0.0)
      self.assertNotIn("lead_contact", strict["out_of_bounds"])
      self.assertEqual(strict["verdict"], "INVALID")
    self.assertAlmostEqual(found[6.0] - found[2.0], 4.0, places=9)

  def test_what_the_radar_showed_on_the_way_is_still_measured(self):
    """One message, two seconds before the rest, shows the vehicle 2.5 m ahead: inside the gap that has to stay
    free. The radar shows nothing from 1.5 s before the rest on. The stop is not judged, and the miss is listed."""
    t, clean = lead_stop(gap=6.0)
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    recorded = self.lost(clean, self.REST - 1.5)
    for prefix in ("log", "out"):
      at = np.abs(recorded[f"{prefix}/radarState/t"] - (self.REST - 2.0)) < 1e-9
      recorded[f"{prefix}/radarState/lead0.dRel"][at] = 2.5
    for strict in (False, True):
      result = evaluate(sc, recorded, recorded, strict=strict)
      self.assertEqual(result["verdict"], "INVALID")
      self.assertIn("lead_clearance_min_m", result["out_of_bounds"])
      self.assertAlmostEqual(metric(result, "lead_gap_min_m")["candidate"], 2.5, places=9)
      self.assertAlmostEqual(metric(result, "lead_clearance_min_m")["candidate"], -0.5, places=9)
      # (and the braking that range called for at the speed the truck had, over 4 m/s, with the gap that has to stay free)
      self.assertGreaterEqual(metric(result, "required_decel_peak")["candidate"], 4.0 ** 2 / (2.0 * 0.1))
      self.assertIn("required_decel_peak", result["out_of_bounds"])

  def test_a_gap_the_manifest_names_is_taken(self):
    t, clean = lead_stop(gap=6.0)
    recorded = self.lost(clean, self.REST - 1.5)
    sc = scenario("stopped_lead", t, recorded_commit=self.A, stop_gap_m=6.0)
    scene = metrics.Scene(Signals(recorded), sc)
    self.assertEqual((scene.gap, scene.problems), (6.0, []))
    self.assertEqual(set(in_every_mode(sc, recorded, recorded).values()), {"PASS"})
    self.assertEqual(set(in_every_mode(sc, recorded, self.rolling_on(recorded, self.REST)).values()), {"FAIL"})

  def test_a_stop_at_a_light_does_not_rest_on_a_vehicle(self):
    """A vehicle the radar showed until three seconds before a stop at a light, and none in its last second: the
    stop is one at a line, and is judged as one, as before."""
    t, clean = lead_stop(gap=6.0)
    for kind in ("red_light", "stop_sign"):
      sc = scenario(kind, t, recorded_commit=self.A)
      for before, judged in ((3.0, True), (1.01, True), (0.99, False)):
        with self.subTest(kind=kind, before=before):
          recorded = self.lost(clean, self.REST - before)
          scene = metrics.Scene(Signals(recorded), sc)
          self.assertEqual((scene.gap, scene.problems), (None, [] if judged else [self.WITHIN_A_SECOND]))
          self.assertEqual(set(in_every_mode(sc, recorded, recorded).values()), {"PASS"} if judged else {"INVALID"})

  def test_a_stop_judged_by_the_radar_alone_ends_with_a_range(self):
    """The driver takes over before the truck stands, or the window ends before it does: what is judged ends there,
    and the gap it ends with is the radar's range in force at that moment, in a message that is valid."""
    t, clean = lead_stop(gap=6.0)
    took_over = with_sample(clean, "log/carState", 10.001, brakePressed=1.0)
    took_over["log/carState/brakePressed"][took_over["log/carState/t"] >= 10.001 - 1e-9] = 1.0
    for prefix in ("log", "out"):
      for source, flag in (("carControl", "longActive"), ("wire/accel", "enable")):
        took_over[f"{prefix}/{source}/{flag}"][took_over[f"{prefix}/{source}/t"] >= 10.01 - 1e-9] = 0.0
    sc = scenario("stopped_lead", t, recorded_commit=self.A)
    why = ("the recording's radar gives no valid range to a vehicle ahead at the moment {}: the gap what is judged of a stop behind a vehicle "
           + "ends with is not known")
    scene = metrics.Scene(Signals(took_over), sc)
    self.assertEqual((scene.takeover_ns, scene.by_radar, scene.problems), (10_001_000_000, True, []))
    self.assertNotIn("INVALID", set(in_every_mode(sc, took_over, took_over).values()))
    for name, recorded in (("no vehicle shown from half a second before the takeover", self.lost(took_over, 9.5)),
                           ("no vehicle shown in the message in force at the takeover", self.lost(took_over, 10.0, 10.005)),
                           ("that message not valid", {**took_over, **{f"{p}/radarState/msgValid": np.where(
                             np.abs(took_over[f"{p}/radarState/t"] - 10.0) < 1e-9, 0.0, 1.0) for p in ("log", "out")}})):
      with self.subTest(case=name):
        self.assertEqual(metrics.Scene(Signals(recorded), sc).problems, [why.format("the driver took over")])
        self.assertEqual(set(in_every_mode(sc, recorded, recorded).values()), {"INVALID"})
    # (the radar back at the takeover, after a second without the vehicle: the gap is known)
    self.assertEqual(metrics.Scene(Signals(self.lost(took_over, 8.5, 9.5)), sc).problems, [])
    # a window that ends before the truck stands
    short = {**sc, "window": [0.0, 10.0]}
    self.assertEqual(metrics.Scene(Signals(clean), short).problems, [])
    self.assertNotIn("INVALID", set(in_every_mode(short, clean, clean).values()))
    recorded = self.lost(clean, 9.5)
    self.assertEqual(metrics.Scene(Signals(recorded), short).problems, [why.format("the window ends")])
    self.assertEqual(set(in_every_mode(short, recorded, recorded).values()), {"INVALID"})


class TestWhatABuildIsFasterByIsOneNumber(unittest.TestCase):
  """What a build asks for that the recording did not makes it faster or slower, for four seconds (HORIZON_S). Two
  differences that cancel leave it as fast as the recorded truck, in either order and from then on: neither is
  there to be dropped by itself four seconds later. So a build is faster only by a request above the recorded
  one in those four seconds, slower only by one below it, and when its time is up a difference only ever takes
  the build back towards the recorded speed. Ground it covered meanwhile it has covered."""
  STOPS = TestWhereABuildCreptToItStands()  # (its stop behind a standing vehicle, and what it reads of one)
  long_stop, projected, clearance = STOPS.long_stop, staticmethod(STOPS.projected), STOPS.clearance

  @staticmethod
  def asked(arrays, *spans):
    """The candidate asks for more (or less) than the recording did over these spans (start, end, difference)."""
    out = copy(arrays)
    for source, column in (("out/carControl", "accel"), ("out/wire/accel", "cmd")):
      sent = out[f"{source}/t"]
      for start, end, more in spans:
        out[f"{source}/{column}"][(sent >= start - 1e-9) & (sent < end - 1e-9)] += more
    return out

  def pair(self, arrays, start, first, apart=0.5, each=0.5):
    """`first` m/s2 more than the recording for `each` s from `start`, and as much less for as long from `apart` s later."""
    return self.asked(arrays, (start, start + each, first), (start + apart, start + apart + each, -first))

  @staticmethod
  def differences(scene, arrays):
    """What the build asks for that the recording did not, per step (m/s): as the comparison takes it."""
    request = metrics.delivered(Signals(arrays), scene.grid, "out")[0]
    more = np.where(scene.logged_on, request - scene.logged_request, 0.0)
    return np.sign(more) * np.maximum(np.abs(more) - metrics.REQUEST_FLOOR, 0.0) / HZ

  def test_two_differences_that_cancel_leave_the_recorded_speed_in_either_order(self):
    """Under way at 10 m/s, long before the stop. From half a second to just under four seconds from the one to the
    other, wherever the steps fall: the build is faster (or slower) from the first to the second, by what the
    first gave it, and is as fast as the recorded truck from then on. Four seconds later nothing happens."""
    for brake_from in (13.0, 13.003, 13.0075):
      sc, base, _ = self.long_stop(brake_from=brake_from)
      for first in (0.29, -0.29, 1.0, -1.0):
        for apart in (0.5, 1.0, 2.0, 3.0, 3.5, 3.99):
          with self.subTest(brake_from=brake_from, first=first, apart=apart):
            scene, extra_speed, extra_travel, position = self.projected(sc, self.pair(base, 1.0, first, apart))
            by = math.copysign(abs(first) - 0.1, first) * 0.5
            between = (scene.grid >= 1.5 - 1e-9) & (scene.grid < 1.0 + apart - 1e-9)
            if between.any():
              np.testing.assert_allclose(extra_speed[between], by, rtol=0, atol=1e-12)
            self.assertLess(float(np.abs(extra_speed[scene.grid >= 1.5 + apart - 1e-9]).max()), 1e-12)
            self.assertGreaterEqual(float((extra_speed * np.sign(first)).min()), 0.0)  # never the other way
            # what it is ahead (or behind) by is what that speed covered, and is never of the other sign
            # (covered in four seconds: the pair that begins 3.99 s apart takes longer than that from end to end)
            if apart <= 3.5:
              self.assertAlmostEqual(float((extra_travel * np.sign(first)).max()), abs(by) * apart, places=2)
            self.assertLessEqual(float((extra_travel * np.sign(first)).max()), abs(by) * apart + 1e-9)
            self.assertGreaterEqual(float((extra_travel * np.sign(first)).min()), -1e-9)
            self.assertGreaterEqual(float(np.diff(position).min()), 0.0)

  def test_harder_and_then_as_much_less_before_the_stop_sets_nothing_rolling_while_the_truck_stands(self):
    """17 mm to spare behind the vehicle. The build brakes 0.29 m/s2 harder for half a second and eases off by as
    much for the next half, ending half a second before the recorded stop. It stands where the recorded truck
    does. (Four seconds after the harder braking that one was dropped, the easing-off stood alone, and the build
    was set rolling at 0.095 m/s for a second while it stood, with nothing asked for: 95 mm, and a FAIL.)"""
    for brake_from in (5.0, 5.003, 5.0075):
      sc, base, rest = self.long_stop(gap=3.02, brake_from=brake_from)
      spare, _ = self.clearance(sc, base, base)
      self.assertAlmostEqual(spare, 0.017, places=3)
      self.assertEqual(set(in_every_mode(sc, base, base).values()), {"PASS"})
      for first, ends_before in ((-0.29, 0.5), (-0.29, 2.5), (-0.29, 5.0), (-1.0, 0.5), (-1.0, 2.5), (-0.29, 0.25), (-0.29, 3.2)):
        with self.subTest(brake_from=brake_from, first=first, ends_before=ends_before):
          cand = self.pair(base, rest - ends_before - 1.0, first)
          scene, extra_speed, extra_travel, _ = self.projected(sc, cand)
          self.assertLessEqual(float(extra_speed.max()), 0.0)
          self.assertEqual(float(np.abs(extra_speed[scene.grid >= rest - ends_before - 1e-9]).max()), 0.0)
          self.assertLessEqual(float(extra_travel.max()), 1e-9)  # (it was never ahead of the recorded truck)
          found, result = self.clearance(sc, base, cand)
          self.assertAlmostEqual(found, spare, places=9)
          self.assertEqual(result["out_of_bounds"], [])
          if first == -0.29:  # (a build that brakes 1 m/s2 harder is held to that braking by other limits)
            self.assertEqual(result["verdict"], "PASS")
            self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"PASS"})

  def test_ground_a_build_gained_before_it_stood_it_has_gained(self):
    """The other order: less braking for half a second and then as much more. The build is as slow as the recorded
    truck again, 47.5 mm further on, and stops there: inside the gap that has to stay free. That is a miss, and
    stays one however long the truck stands."""
    for brake_from in (5.0, 5.003, 5.0075):
      sc, base, rest = self.long_stop(gap=3.02, brake_from=brake_from)
      spare, _ = self.clearance(sc, base, base)
      for ends_before in (0.25, 0.5, 2.5, 2.9):
        with self.subTest(brake_from=brake_from, ends_before=ends_before):
          cand = self.pair(base, rest - ends_before - 1.0, 0.29)
          scene, extra_speed, extra_travel, _ = self.projected(sc, cand)
          self.assertAlmostEqual(float(extra_travel[-1]), 0.0475, places=6)
          self.assertLess(float(np.abs(extra_speed[scene.grid >= rest - ends_before - 1e-9]).max()), 1e-12)
          found, result = self.clearance(sc, base, cand)
          self.assertAlmostEqual(spare - found, 0.0475, places=6)
          self.assertEqual((result["verdict"], result["out_of_bounds"]), ("FAIL", ["lead_clearance_min_m"]))
          self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"FAIL"})

  def test_braking_does_not_pay_for_a_roll_that_comes_later(self):
    """Braking harder is undone by easing off only while the build is still slower for it. A build that stands
    is not: what it braked harder by is gone where it stood, and asking for more afterwards sets it rolling."""
    sc, base, rest = self.long_stop()
    spare, _ = self.clearance(sc, base, base)
    for name, spans in (("harder while it stands, then less", ((rest + 1.0, rest + 1.5, -0.29), (rest + 1.5, rest + 2.0, 0.29))),
                        ("harder before the stop, less after it", ((rest - 1.5, rest - 1.0, -0.29), (rest + 1.0, rest + 1.5, 0.29))),
                        ("harder five seconds before, less after the four are over", ((2.0, 2.5, -0.29), (rest + 1.0, rest + 1.5, 0.29))),
                        ("less while it stands, and nothing after", ((rest + 1.0, rest + 1.5, 0.29),))):
      with self.subTest(case=name):
        cand = self.asked(base, *spans)
        scene, extra_speed, _, _ = self.projected(sc, cand)
        rolling = (scene.grid >= rest + 1.5 + (0.5 if "then less" in name else 0.0) + 0.01) & (scene.grid < rest + 4.9)
        np.testing.assert_allclose(extra_speed[rolling], 0.095, rtol=0, atol=1e-12)
        found, _ = self.clearance(sc, base, cand)
        self.assertLess(found, spare - 0.2)
        self.assertEqual(set(in_every_mode(sc, base, cand).values()), {"FAIL"})

  def test_a_build_that_only_asks_for_more_or_only_for_less_is_judged_number_for_number_as_before(self):
    """With nothing to cancel, what a build is faster by is what it asked for in the last four seconds, summed."""
    sc, base, _ = self.long_stop(brake_from=13.0)
    for seed in range(8):
      for sign in (1.0, -1.0):
        with self.subTest(seed=seed, sign=sign):
          rng = np.random.default_rng(seed)
          spans = [(start, start + 0.5, sign * rng.uniform(0.0, 0.4)) for start in np.arange(0.5, 12.0, 0.5) if rng.random() < 0.5]
          cand = self.asked(base, *spans)
          scene, extra_speed, extra_travel, _ = self.projected(sc, cand)
          under_way = scene.grid < 12.5
          more = self.differences(scene, cand)
          self.assertGreater(float(np.abs(more).max()), 0.0)
          np.testing.assert_allclose(extra_speed[under_way], metrics.carried(more * HZ, metrics.HORIZON_S)[under_way], rtol=0, atol=1e-12)
          np.testing.assert_allclose(extra_travel[under_way], metrics.carried(extra_speed, metrics.HORIZON_S)[under_way], rtol=0, atol=1e-9)

  def test_whatever_a_build_asks_for(self):
    """Any mix of more and less, on the way and while the truck stands. At every step:

    - the build is faster only if it asked for more in the last four seconds, and slower only if it asked for less;
    - it gets faster only in a step it asks for more in, and slower only in one it asks for less in: anything
      else that changes its speed takes it towards the recorded speed, and not past it;
    - what it did up to a step is not changed by what it asks for after it;
    - it never drives backwards, and its position never goes back."""
    sc, base, _ = self.long_stop()
    n = int(round(metrics.HORIZON_S * HZ))

    def anything(seed, until=1e9):
      rng = np.random.default_rng(seed)
      spans = []
      for start in np.arange(0.0, 28.5, 0.25):
        more, drawn = rng.uniform(-1.5, 1.5), rng.random()
        if drawn < 0.6 and start < until:
          spans.append((start, start + 0.25, more))
      return self.asked(base, *spans)

    for seed in range(16):
      with self.subTest(seed=seed):
        cand = anything(seed)
        scene, extra_speed, extra_travel, position = self.projected(sc, cand)
        self.assertEqual(scene.problems, [])
        more = self.differences(scene, cand)
        asked_more = np.concatenate(([0], np.cumsum(more > 0.0)))
        asked_less = np.concatenate(([0], np.cumsum(more < 0.0)))
        index = np.arange(len(more))
        since = np.maximum(index + 1 - n, 0)
        self.assertFalse(bool(((extra_speed > 1e-12) & (asked_more[index + 1] == asked_more[since])).any()))
        self.assertFalse(bool(((extra_speed < -1e-12) & (asked_less[index + 1] == asked_less[since])).any()))
        before, change = extra_speed[:-1], np.diff(extra_speed)
        towards_recorded = np.abs(extra_speed[1:]) <= np.abs(before) + 1e-12
        same_side = extra_speed[1:] * before >= -1e-24
        self.assertFalse(bool(((change > 1e-12) & ~(more[1:] > 0.0) & ~(towards_recorded & same_side)).any()))
        self.assertFalse(bool(((change < -1e-12) & ~(more[1:] < 0.0) & ~(towards_recorded & same_side)).any()))
        self.assertGreaterEqual(float((scene.slowest + extra_speed).min()), -1e-12)
        self.assertGreaterEqual(float(np.diff(position).min()), -1e-12)
        # (and nothing asked for from 12 s on changes a step before it)
        _, earlier, travel_earlier, _ = self.projected(sc, anything(seed, until=12.0))
        upto = scene.grid < 12.0 - 1e-9
        np.testing.assert_array_equal(extra_speed[upto], earlier[upto])
        np.testing.assert_array_equal(extra_travel[upto], travel_earlier[upto])

  def test_the_limits_of_the_model_are_what_they_were(self):
    """Four seconds is as far as a difference is followed, in speed and in ground gained while the truck moves:
    a build that was faster and then slower by as much five seconds before the stop is taken to stop where the
    recorded truck did. And what a build stayed behind by is dropped after four seconds too, which puts it level
    with the recorded truck and never ahead of it. (docs/RIVPILOT_BUILD_GATE.md, the limits of the replay.)

    The figures are that, and a comparison of two builds passes on them. A release does not rest on the first:
    the 47.5 mm the build gained are more than the 17 mm the stop has to spare, and with them put back the gap
    does not hold (TestAReleaseIsNotClearedOnGroundThatWasLetGo). The build that stayed behind is cleared."""
    sc, base, rest = self.long_stop(gap=3.02)
    spare, _ = self.clearance(sc, base, base)
    for first in (0.29, -0.29):
      with self.subTest(first=first):
        cand = self.pair(base, rest - 6.0, first)
        scene, extra_speed, extra_travel, _ = self.projected(sc, cand)
        self.assertAlmostEqual(float((extra_travel * np.sign(first)).max()), 0.0475, places=6)
        self.assertLess(float(np.abs(extra_travel[scene.grid >= rest - 1.0]).max()), 1e-9)
        self.assertAlmostEqual(self.clearance(sc, base, cand)[0], spare, places=9)
        verdicts = in_every_mode(sc, base, cand)
        self.assertEqual({verdict for (_, _, release), verdict in verdicts.items() if not release}, {"PASS"})
        self.assertEqual({verdict for (_, _, release), verdict in verdicts.items() if release}, {"INVALID" if first > 0.0 else "PASS"})
        with_it = metrics.clearance_with_what_was_let_go(Signals(cand), sc, {"min_stop_gap_m": 3.0})
        self.assertAlmostEqual(with_it, spare - (0.0475 if first > 0.0 else 0.0), places=6)
    # A difference is undone by one the other way that begins within four seconds of it. A request above the
    # recorded one that begins later finds the harder braking before it no longer carried, in part or in whole,
    # and counts for what is left of it by itself: after six seconds for all of it, for four seconds, as any
    # difference does. That is the reading that leaves less room. The other way round nothing is left to count:
    # a request below the recorded one takes back what the build was made faster by before, dropped or not, and
    # makes it slower only by what is over (TestABuildIsNotSlowerByTakingBackWhatItGained).
    sc, base, _ = self.long_stop(brake_from=13.0)
    for first in (0.29, -0.29):
      for apart, left in ((3.99, 0.0), (4.0, 0.0019), (4.2, 0.0019 * 21), (4.5, 0.095), (6.0, 0.095)):
        with self.subTest(first=first, apart=apart):
          scene, extra_speed, _, _ = self.projected(sc, self.pair(base, 1.0, first, apart))
          after = (scene.grid >= 1.5 + apart + 0.01) & (scene.grid < 5.0 + apart - 0.01)
          np.testing.assert_allclose(extra_speed[after], left if first < 0.0 else 0.0, rtol=0, atol=1e-12)
          self.assertLess(float(np.abs(extra_speed[scene.grid >= 5.5 + apart]).max()), 1e-12)


class TestABuildIsNotSlowerByTakingBackWhatItGained(unittest.TestCase):
  """A build that was faster than the recorded truck and then asks for less gives back speed it gained. It is as
  fast as the recorded truck when it has given back all of it, and not before; it is never slower than the recorded
  truck for it, and never behind it. That holds whatever the two requests look like (short and strong, long and
  weak), and whenever the second begins: within the four seconds the first is carried for (HORIZON_S), across
  their end, or long after. Judged against the truck every difference is kept for, with no horizon: where that
  one is never slower, the build is not slower and not behind."""
  STOPS = TestWhereABuildCreptToItStands()
  ONE = TestWhatABuildIsFasterByIsOneNumber
  long_stop, projected = STOPS.long_stop, staticmethod(STOPS.projected)
  asked, differences = staticmethod(ONE.asked), staticmethod(ONE.differences)

  @staticmethod
  def kept_for_good(scene, more):
    """How much faster a build is that keeps every difference for good, and only never drives backwards."""
    out, speed = np.zeros(len(more)), 0.0
    for k in range(len(more)):
      speed = max(speed + float(more[k]), -float(scene.slowest[k]))
      out[k] = speed
    return out

  def test_faster_for_half_a_second_and_then_less_for_a_whole_one(self):
    """Under way at 10 m/s on the 100 Hz raster. 0.20 m/s2 above the recorded request (after the 0.1 a replay may
    differ by) for 0.50 s from 1 s: 0.10 m/s faster. Then 0.10 m/s2 below it for 1 s: 0.10 m/s given back. Begun
    at 4.99 s, one step before the first is four seconds old, half of the second undid parts of the first that
    were dropped a step later anyway, and the other half stood alone: the build was taken to be 0.05 m/s slower
    than the recorded truck for four seconds and 19 cm behind it, having never been slower. Begun at 5.5 s or
    later all of it stood alone: 0.10 m/s slower, 37 cm behind."""
    for shift in (0.0, 0.003, 0.0075):
      for begins in (2.0, 4.5, 4.98, 4.99, 5.0, 5.01, 5.25, 5.49, 5.5, 6.0, 9.0, 20.0):
        with self.subTest(shift=shift, begins=begins):
          sc, base, _ = self.long_stop(brake_from=30.0, hold=1.0)
          cand = self.asked(base, (1.0 + shift, 1.5 + shift, 0.30), (begins + shift, begins + 1.0 + shift, -0.20))
          scene, extra_speed, extra_travel, position = self.projected(sc, cand)
          reference = self.kept_for_good(scene, self.differences(scene, cand))
          self.assertGreaterEqual(float(reference.min()), -1e-12)  # (the fixture: that truck is never slower)
          self.assertGreaterEqual(float(extra_speed.min()), -1e-12)
          self.assertGreaterEqual(float(extra_travel.min()), -1e-9)
          self.assertLessEqual(float((extra_speed - reference).max()), 1e-12)  # (nor faster than it for this)
          self.assertAlmostEqual(float(extra_speed.max()), 0.10, places=9)
          self.assertLess(float(np.abs(extra_speed[scene.grid >= begins + 1.0 + shift]).max()), 1e-12)
          self.assertGreaterEqual(float(np.diff(position).min()), 0.0)

  def test_whatever_the_two_look_like(self):
    """Long and weak first and short and strong second, both of one length, the second the larger: the build is
    slower only by what the second asks for beyond the first, for four seconds."""
    shapes = ((0.30, 1.0, -0.40, 0.5, 0.0), (0.30, 0.5, -0.30, 0.5, 0.0), (0.30, 0.5, -0.50, 0.5, 0.10), (1.10, 0.25, -0.15, 5.0, 0.0))
    for first, each, second, other, over in shapes:
      for begins in (1.5, 3.0, 4.99, 5.0, 5.2, 5.5, 7.0, 15.0):
        if begins < 1.0 + each:
          continue
        with self.subTest(first=first, each=each, second=second, other=other, begins=begins):
          sc, base, _ = self.long_stop(brake_from=30.0, hold=1.0)
          cand = self.asked(base, (1.0, 1.0 + each, first), (begins, begins + other, second))
          scene, extra_speed, extra_travel, _ = self.projected(sc, cand)
          reference = self.kept_for_good(scene, self.differences(scene, cand))
          self.assertGreaterEqual(float((extra_speed - np.minimum(reference, 0.0)).min()), -1e-12)
          self.assertAlmostEqual(float(-extra_speed.min()), over, places=9)
          if over == 0.0:
            self.assertGreaterEqual(float(extra_travel.min()), -1e-9)

  def test_any_mix_of_more_and_less(self):
    """Any requests, on the way to a stop and while the truck stands. At every step the build is no slower than
    the recorded truck unless the one every difference is kept for is, and then no slower than that one; and up
    to the first moment that one is slower, the build is not behind."""
    for seed in range(24):
      with self.subTest(seed=seed):
        rng = np.random.default_rng(seed)
        sc, base, rest = self.long_stop(brake_from=float(rng.choice([5.0, 5.003, 12.0])), hold=float(rng.choice([6.0, 14.0])))
        spans = []
        for _ in range(int(rng.integers(1, 9))):
          start = float(rng.uniform(0.2, rest + 5.0))
          spans.append((start, start + float(rng.choice([0.05, 0.25, 0.5, 1.0, 2.0, 5.0])), float(rng.choice([-1.0, -0.5, -0.3, -0.2, 0.2, 0.3, 0.5, 1.0]))))
        cand = self.asked(base, *spans)
        scene, extra_speed, extra_travel, position = self.projected(sc, cand)
        reference = self.kept_for_good(scene, self.differences(scene, cand))
        self.assertGreaterEqual(float((extra_speed - np.minimum(reference, 0.0)).min()), -1e-9)
        never_slower = np.minimum.accumulate(reference) >= -1e-12
        if never_slower.any():
          self.assertGreaterEqual(float(extra_speed[never_slower].min()), -1e-9)
          self.assertGreaterEqual(float(extra_travel[never_slower].min()), -1e-9)
        self.assertGreaterEqual(float(np.diff(position).min()), -1e-12)

  def short_stop(self, gap=3.02, hold=2.0):
    """A stop from 10 m/s at 2.5 m/s2 from 5.5 s, at rest at 9.5 s `gap` m behind a standing vehicle; the window
    ends `hold` s later. 17 mm to spare at 3.02 m."""
    t, arrays = drive(9.5 + hold, 10.0)
    v = np.clip(10.0 - 2.5 * (t - 5.5), 0.0, 10.0)
    accel = np.where((t >= 5.5) & (v > 0.0), -2.5, 0.0)
    arrays["log/carState/vEgo"], arrays["log/carState/aEgo"] = v, accel
    left = np.concatenate((np.cumsum(v[::-1])[::-1][1:], [0.0])) / HZ
    for prefix in ("log", "out"):
      arrays[f"{prefix}/carControl/accel"] = accel.copy()
      arrays[f"{prefix}/wire/accel/cmd"] = accel.copy()
      arrays[f"{prefix}/radarState/lead0.status"] = np.ones(len(t))
      arrays[f"{prefix}/radarState/lead0.dRel"] = left + gap
      arrays[f"{prefix}/radarState/lead0.vRel"] = -v
    return scenario("stopped_lead", t, recorded_commit=self.STOPS.A), arrays, 9.5

  def test_giving_back_speed_does_not_pay_for_a_roll_behind_a_vehicle(self):
    """17 mm to spare. A build that rolls on for half a second a quarter of a second after the stop is 75 mm
    further on when the window ends: lead_clearance_min_m, FAIL. The same build that was 0.10 m/s faster early on
    and gave it back just before braking rolls as far and fails as it does. (Taken to be 0.05 m/s slower for the
    four seconds the stop falls in, it stood 19 cm short of where it stood, the roll fitted in, and it passed.)
    A build that did brake harder, with nothing to give back, is behind by that, as before."""
    sc, base, rest = self.short_stop()
    roll = (rest + 0.25, rest + 0.75, 0.20)
    # (not strict: its rule for the baseline fails this stop as recorded)
    judged = {mode: verdict for mode, verdict in in_every_mode(sc, base, base).items() if not mode[1]}
    self.assertEqual(set(judged.values()), {"PASS"})

    def found(*spans):
      cand = self.asked(base, *spans)
      result = evaluate(sc, base, cand)
      self.assertEqual(result["invalid"], [])
      modes = {verdict for mode, verdict in in_every_mode(sc, base, cand).items() if not mode[1]}
      return metric(result, "lead_clearance_min_m")["candidate"], "lead_clearance_min_m" in result["out_of_bounds"], modes

    alone = found(roll)
    self.assertAlmostEqual(alone[0], 0.017 - 0.0747, places=3)
    self.assertEqual(alone[1:], (True, {"FAIL"}))
    for begins in (4.99, 4.5, 5.25, 6.5):
      with self.subTest(begins=begins):
        self.assertAlmostEqual(found((1.0, 1.5, 0.30), (begins, begins + 1.0, -0.20))[0], 0.017, places=6)  # (and by itself it is where the recorded truck is)
        both = found((1.0, 1.5, 0.30), (begins, begins + 1.0, -0.20), roll)
        self.assertAlmostEqual(both[0], alone[0], places=6)
        self.assertEqual(both[1:], (True, {"FAIL"}))
    # (a build that only brakes harder is slower and further back for it, and its roll fits in: nothing is given back)
    harder = found((6.5, 7.5, -0.20), roll)
    self.assertGreater(harder[0], 0.1)
    self.assertEqual(harder[1:], (False, {"PASS"}))

  def test_the_other_way_round_nothing_is_kept(self):
    """A build that braked harder and asks for more once that is dropped is faster by all it asks for: what it was
    slower by is not kept to be set against it. It is the reading that leaves less room. (So is the limit that
    stays with it: the same two a step inside the four seconds, the second running past them, leave the build
    faster by what of the second came after the first was dropped, though it never was.)"""
    sc, base, _ = self.long_stop(brake_from=30.0, hold=1.0)
    for begins, left in ((5.5, 0.10), (9.0, 0.10), (4.99, 0.05)):
      with self.subTest(begins=begins):
        cand = self.asked(base, (1.0, 1.5, -0.30), (begins, begins + 1.0, 0.20))
        scene, extra_speed, _, _ = self.projected(sc, cand)
        self.assertAlmostEqual(float(extra_speed[scene.grid >= begins + 1.0].max()), left, places=9)
        self.assertGreaterEqual(float((extra_speed - self.kept_for_good(scene, self.differences(scene, cand))).min()), -1e-12)


class TestAnOutputIsSeriesOfNumbers(RoadRuns):
  """An output that opens as an archive of arrays of numbers may still be nothing the comparison can read: no
  arrays at all, one number where a row of them belongs, a table, a column shorter than its times. That is asked
  in one place, wherever an output is taken, and an output that is refused is no result: the scenario is NOT RUN,
  the run ends with its report and 2, nothing of it is kept, and what each build read of the road is reported
  from what its worker kept of the recording by itself."""
  ODD = ("no arrays", "every array empty", "a flag that is one number", "a flag with no value", "a column that is one number",
         "a column with two columns", "a column shorter than its times", "a column longer than its times", "times that are a table",
         "a complex request")
  BOTH_READS = TestARunKeepsWhatEitherBuildReadOfTheRoad.BOTH_READS

  def odd(self, kind, which, *extra, blinker="same", **more):
    with mock.patch.dict(os.environ, {"GATE_FAKE_ODD": kind}):
      return self.run_with(f"odd:{which}", blinker, "baseline", *extra, **more)

  @staticmethod
  def packed(**arrays):
    buffer = io.BytesIO()
    np.savez_compressed(buffer, **arrays)
    return buffer.getvalue()

  def test_what_is_an_output(self):
    t = np.arange(0.0, 1.0, 0.01)
    whole = {"meta/wire_profile": np.array([1.0]), "log/carState/t": t, "log/carState/vEgo": np.full(len(t), 20.0),
             "out/wire/accel/t": t, "out/wire/accel/cmd": np.zeros(len(t)), "out/wire/accel/ok": np.ones(len(t), dtype=bool)}
    self.assertEqual(sorted(run.arrays_of(self.packed(**whole)) or {}), sorted(whole))
    for name, arrays in (("a series with no message beside one with", {**whole, "log/radarState/t": np.zeros(0), "log/radarState/msgValid": np.zeros(0)}),
                         ("whole numbers and flags", {**whole, "log/carState/vEgo": np.full(len(t), 20), "meta/wire/accel": np.array([True])}),
                         ("a column whose series has no times", {**whole, "log/modelV2/laneLeftY": np.zeros(7)}),
                         ("an array of no series", {**whole, "extra": np.zeros(1)})):
      with self.subTest(sound=name):
        self.assertEqual(sorted(run.arrays_of(self.packed(**arrays)) or {}), sorted(arrays))
    for name, arrays in (("no arrays", {}), ("every array empty", {k: np.zeros(0) for k in whole if k.endswith(("/t", "/vEgo", "/cmd", "/ok"))}),
                         ("a flag that is one number", {**whole, "meta/wire_profile": np.array(1.0)}),
                         ("a flag with no value", {**whole, "meta/wire_profile": np.zeros(0)}),
                         ("a column that is one number", {**whole, "log/carState/vEgo": np.array(20.0)}),
                         ("a column with two columns", {**whole, "log/carState/vEgo": np.zeros((len(t), 2))}),
                         ("a column shorter than its times", {**whole, "log/carState/vEgo": np.zeros(3)}),
                         ("a column longer than its times", {**whole, "out/wire/accel/cmd": np.zeros(len(t) + 1)}),
                         ("times that are a table", {**whole, "log/carState/t": np.stack([t, t])}),
                         ("times that are one number", {**whole, "log/carState/t": np.array(0.0)}),
                         ("a complex request", {**whole, "out/wire/accel/cmd": np.zeros(len(t), dtype=complex)})):
      with self.subTest(refused=name):
        data = self.packed(**arrays)
        self.assertIsNone(run.arrays_of(data))
        self.assertFalse(run.opens(data))

  def test_the_scenario_is_not_run_and_what_each_build_read_of_the_road_is_reported(self):
    for kind in self.ODD:
      for which, roles in (("same", ("baseline",)), ("same2", ("candidate",)), ("*", ("baseline", "candidate"))):
        for extra in ((), ("--strict",), ("--release",), ("--reuse",)):
          with self.subTest(kind=kind, odd=which, extra=extra):
            code, data, text = self.odd(kind, which, *extra)
            result = data["results"][0]
            self.assertEqual((code, data["verdict"], result["verdict"], result["recorded_out_of_bounds"]), (2, "NOT RUN", "NOT RUN", self.BOTH_READS))
            for role in roles:
              self.assertIn(f"{role}: {run.UNREADABLE}", result["error"])
            self.assertIn("out of bounds in the recording: lane_eligible_s 5 (made by the baseline; the two builds read the recording differently", text)
            # nothing of an output that is refused is kept for a later run
            kept = sorted(p.parent.parent.name + "/" + p.name for p in (self.root / "out" / "work").rglob("*.npz"))
            self.assertEqual(kept, [f"{role}/signals.npz" for role in ("baseline", "candidate") if role not in roles])

  def test_where_the_two_builds_read_the_recording_alike(self):
    for kind in self.ODD:
      for which in ("same", "same2", "*"):
        with self.subTest(kind=kind, odd=which):
          code, data, _ = self.odd(kind, which, blinker="")
          self.assertEqual((code, data["results"][0]["verdict"]), (2, "NOT RUN"))
          self.assertEqual(data["results"][0]["recorded_out_of_bounds"], [{"metric": "lane_eligible_s", "by": "baseline", "value": 5.0, "limit": {"max": 1.0}}])

  def test_one_that_an_earlier_run_kept_is_replayed_and_not_taken_again(self):
    """A kept result whose signals are not series of numbers, under the digest it names: left by a run from before
    this was asked. With --reuse no worker would read the road for it. It is not taken: its build is replayed."""
    t = np.arange(0.0, 1.0, 0.01)
    for kind, arrays in (("no arrays", {}), ("times that are a table", {"log/carState/t": np.stack([t, t]), "log/carState/vEgo": np.zeros(len(t))}),
                         ("a flag that is one number", {"meta/wire_profile": np.array(1.0), "log/carState/t": t})):
      for planted in ("baseline", "candidate", "both"):
        with self.subTest(kind=kind, planted=planted):
          code, data, _ = self.run_with(":", "same", "baseline")
          self.assertEqual((code, data["results"][0]["verdict"]), (2, "INVALID"))
          roles = ("baseline", "candidate") if planted == "both" else (planted,)
          for role in roles:
            [kept] = (self.root / "out" / "work" / role).rglob("signals.npz")
            meta = json.loads((kept.parent / "meta.json").read_text())
            self.assertIsNotNone(run.reusable(kept.parent, meta["key"]))
            kept.write_bytes(self.packed(**arrays))
            (kept.parent / "meta.json").write_text(json.dumps({**meta, "signals_sha256": hashlib.sha256(kept.read_bytes()).hexdigest()}))
            self.assertIsNone(run.reusable(kept.parent, meta["key"]))
          before = len(self.started())
          code, data, _ = self.run_with(":", "same", "baseline", "--reuse", after_an_earlier_run=True)
          # (replayed with a sound worker, the run is judged as the first was: the two builds read the recording differently)
          self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["recorded_out_of_bounds"]), (2, "INVALID", self.BOTH_READS))
          self.assertEqual(data["run"]["reused"], 2 - len(roles))
          self.assertGreater(len(self.started()), before)

  def test_whatever_the_comparison_meets_in_an_output_the_run_ends_with_its_report(self):
    """An output that is series of numbers and still cannot be worked on, in a way nobody has thought of: the
    comparison fails on it. That is no end of the run without a report. The scenario is NOT RUN, and what each
    worker read of the road is reported."""
    for error in (TypeError("len() of unsized object"), IndexError("boolean index did not match"), KeyError("log/carState/t"),
                  ZeroDivisionError("division by zero"), RuntimeWarning("invalid value encountered in subtract"),
                  ValueError("operands could not be broadcast together")):
      for extra in ((), ("--strict",), ("--release",)):
        with self.subTest(error=type(error).__name__, extra=extra), mock.patch.object(compare, "evaluate", side_effect=error):
          code, data, text = self.run_with(":", "same", "baseline", *extra)
          result = data["results"][0]
          self.assertEqual((code, data["verdict"], result["verdict"], result["recorded_out_of_bounds"]), (2, "NOT RUN", "NOT RUN", self.BOTH_READS))
          self.assertIn("the replay output could not be read", result["error"])
          if not isinstance(error, ValueError):
            self.assertIn(f"the comparison failed on it ({type(error).__name__}", result["error"])
          self.assertIn("out of bounds in the recording: lane_eligible_s 5", text)
    # and what cannot be worked on for the recording's own limits either is passed over for the build's other read
    real = compare.recorded_out_of_bounds

    def at_first(scenario, manifest, reads, commits=None, calls=[]):  # noqa: B006
      calls.append(sorted(reads))
      if len(calls) == 1:
        raise ZeroDivisionError("division by zero")
      return real(scenario, manifest, reads, commits)

    with mock.patch.object(compare, "evaluate", side_effect=TypeError("x")), mock.patch.object(compare, "recorded_out_of_bounds", at_first):
      code, data, _ = self.run_with(":", "same", "baseline")
    self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["recorded_out_of_bounds"]), (2, "NOT RUN", self.BOTH_READS))


class TestTheFilesARunKeepsAreAskedAboutByName(TestEveryPlaceARunWritesIsAskedAboutFirst):
  """A run keeps files under names of its own in the places it was given: the report pair and its lock in OUT,
  and each replay's lock, result, signals and log. Any of them may be there before the run, as a link. Each is
  asked about as a file before the run writes anything; a link under one of those names is never followed,
  wherever it points; and a check of a report writes nothing at all."""
  # (the directories themselves are that class's tests, and are not run again here: its fixture is what is borrowed)
  test_the_work_directory_the_run_works_out_for_itself = None
  test_the_directory_of_a_build_and_of_a_replay = None
  test_a_link_that_leads_there_by_way_of_another = None
  test_a_place_that_turns_into_a_link_once_the_run_has_begun = None

  def replay(self, role="baseline"):
    place = self.out / "work" / role / "one"
    place.mkdir(parents=True, exist_ok=True)
    return place

  def test_a_lock_that_is_a_link_into_shared_memory(self):
    """The run went on, made the lock's file there and locked it."""
    for name, link_at in (("a replay's lock", lambda: self.replay() / ".lock"), ("the candidate's", lambda: self.replay("candidate") / ".lock"),
                          ("the report's lock", lambda: self.out / ".report.lock")):
      for extra in ((), ("--reuse",), ("--strict",)):
        with self.subTest(lock=name, extra=extra):
          link = link_at()
          link.symlink_to(self.shm / "deep" / "lock")
          self.refused(link, *extra)
          link.unlink()

  def test_every_file_a_run_keeps_there(self):
    for name, link_at in (("report.json", lambda: self.out / "report.json"), ("report.md", lambda: self.out / "report.md"),
                          ("meta.json", lambda: self.replay() / "meta.json"), ("signals.npz", lambda: self.replay("candidate") / "signals.npz"),
                          ("worker.log", lambda: self.replay() / "worker.log")):
      with self.subTest(file=name):
        link = link_at()
        link.symlink_to(self.shm / "deep" / name)
        self.refused(link, "--reuse")
        link.unlink()

  def test_a_lock_that_is_a_link_to_anywhere_else_is_not_followed(self):
    """Not shared memory: an ordinary place, there or not. Nothing is made or opened where the link points. The
    replay has no result and the scenario is NOT RUN; without the report's lock there is no report."""
    elsewhere = self.root / "elsewhere"
    elsewhere.mkdir()
    for there in (False, True):
      target = elsewhere / f"lock-{there}"
      if there:
        target.write_text("another file")
      with self.subTest(lock="a replay's", target_is_there=there):
        link = self.replay() / ".lock"
        link.symlink_to(target)
        ended, in_shared_memory, _ = self.tried()
        result = json.loads((self.out / "report.json").read_text())["results"][0]
        self.assertEqual((ended, in_shared_memory, result["verdict"]), (2, [], "NOT RUN"))
        self.assertIn(f"baseline: {run.NOT_WRITTEN}", result["error"])
        self.assertEqual((target.exists(), target.read_text() if there else None), (there, "another file" if there else None))
        self.assertTrue(link.is_symlink())
        link.unlink()
        shutil.rmtree(self.out)
        self.out.mkdir()
      with self.subTest(lock="the report's", target_is_there=there):
        link = self.out / ".report.lock"
        link.symlink_to(target)
        with contextlib.redirect_stdout(io.StringIO()) as said, mock.patch.dict(os.environ, {"GATE_FAKE": ":"}):
          ended = run.main(["--manifest", self.manifest("one"), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                            "--out", str(self.out), "--jobs", "2"])
        self.assertEqual(ended, 2)
        self.assertIn("NOT RUN: the report could not be written: ", said.getvalue())
        self.assertEqual((target.exists(), target.read_text() if there else None), (there, "another file" if there else None))
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), [".report.lock", "work"])  # (no report, and no half of one)
        shutil.rmtree(self.out)
        self.out.mkdir()

  def test_what_opens_a_file_for_its_owner_alone_follows_no_link(self):
    target, link = self.root / "target", self.root / "link"
    for there in (False, True):
      if there:
        target.write_text("kept")
      link.symlink_to(target)
      for mode in ("a", "w", "wb"):
        with self.subTest(target_is_there=there, mode=mode), self.assertRaises(OSError):
          open(link, mode, opener=run.private.owner_only).close()
      with self.subTest(target_is_there=there, write="bytes"), self.assertRaises(OSError):
        run.private.write_bytes(link, b"x")
      self.assertEqual((target.exists(), target.read_text() if there else None), (there, "kept" if there else None))
      link.unlink()
    # (and a name that is no link is opened and made as before, its owner's alone)
    plain = self.root / "plain"
    with open(plain, "a", opener=run.private.owner_only) as f:
      f.write("x")
    self.assertEqual((plain.read_text(), stat.S_IMODE(plain.stat().st_mode)), ("x", 0o600))

  def checked(self, where):
    def there():
      return sorted(str(p) for place in (self.shm, self.out, self.given) for p in place.rglob("*"))
    before = there()
    with mock.patch.object(isolation, "HOST_SHM", str(self.shm)), contextlib.redirect_stdout(io.StringIO()) as said:
      try:
        ended = run.main(["--check-report", str(where)])
      except SystemExit as e:
        ended = str(e)
    return ended, said.getvalue().strip(), [p for p in there() if p not in before]

  def test_a_check_of_a_report_writes_nothing(self):
    """It used to make the report's lock in the directory it was pointed at, wherever that was."""
    refusal = "{} lies in the host's shared memory or is reached through it: a run is given nothing of it"
    (self.out / "there").symlink_to(self.shm / "deep")
    for name, where, refused_for in (("a directory in shared memory", self.shm / "deep", self.shm / "deep"),
                                     ("a link to one", self.out / "there", self.out / "there")):
      with self.subTest(check=name):
        self.assertEqual(self.checked(where), (refusal.format(refused_for), "", []))
    (self.out / "there").unlink()
    for name in (".report.lock", "report.json", "report.md"):
      with self.subTest(check=f"a directory whose {name} is a link into it"):
        (self.given / name).symlink_to(self.shm / "deep" / name)
        self.assertEqual(self.checked(self.given), (refusal.format(self.given / name), "", []))
        (self.given / name).unlink()
    with self.subTest(check="a directory with no report in it"):
      ended, said, new = self.checked(self.given)
      self.assertEqual((ended, new), (2, []))
      self.assertIn("the report cannot be read", said)
    # a report a run wrote: checked under its lock, without one, and never through a link under the lock's name
    ended, _, _ = self.tried()
    self.assertEqual(ended, 0)
    self.assertEqual(self.checked(self.out), (0, "report.json and report.md are of one run", []))
    (self.out / ".report.lock").unlink()
    self.assertEqual(self.checked(self.out), (0, "report.json and report.md are of one run", []))
    target = self.root / "elsewhere-lock"
    (self.out / ".report.lock").symlink_to(target)
    ended, said, new = self.checked(self.out)
    self.assertEqual((ended, new, target.exists()), (2, [], False))
    self.assertIn("the report cannot be read", said)

  def test_an_id_names_a_directory_of_its_scenarios_own(self):
    """".." was the work directory, where both builds' results then lay under one name; "." the build's."""
    for ids in ((".",), ("..",), ("one", "."), ("..", "one")):
      with self.subTest(ids=ids), self.assertRaises(run.manifest_lib.ManifestError) as refused:
        run.manifest_lib.load(self.manifest(*ids))
      self.assertIn("not a plain name", str(refused.exception))
    work = self.root / "work"
    builds = [{"role": role} for role in ("baseline", "candidate")]
    odd = (".", "..", ".lock", ".report.lock", "...", ".hidden", "a/b", "../../x", "")
    places = {(build["role"], name): run.replay_dir(work, build, {"id": name}) for build in builds for name in odd}
    for (role, name), place in places.items():
      with self.subTest(role=role, id=name):
        self.assertEqual((place.parent, bool(re.fullmatch(r"scenario-[0-9a-f]{16}", place.name))), (work / role, True))
    self.assertEqual(len(set(places.values())), len(places))  # (each its own, and not the other build's)
    for name in ("one", "a.b", "stop-1", "baseline", "meta.json"):
      self.assertEqual(run.directory_name(name), name)
    # an id that begins with a dot is replayed and kept under that name
    with mock.patch.dict(os.environ, {"GATE_FAKE": ":"}), contextlib.redirect_stdout(io.StringIO()):
      ended = run.main(["--manifest", self.manifest(".lock", "one"), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                        "--out", str(self.out), "--jobs", "2"])
    data = json.loads((self.out / "report.json").read_text())
    self.assertEqual((ended, [r["verdict"] for r in data["results"]]), (0, ["PASS", "PASS"]))
    kept = sorted(p.name for p in (self.out / "work" / "baseline").iterdir())
    self.assertEqual(kept, sorted(["one", run.directory_name(".lock")]))
    self.assertTrue(all(p.is_dir() for p in (self.out / "work" / "baseline").iterdir()))


class TestNoLinkUnderAGateFileIsReadThrough(RunnerCase):
  """The gate reads its own files under their names and under nothing else. A link that stands under one of them
  is not followed to read, as it is not to write or to lock: not under either file of a report pair, with a lock
  there or without; not under a kept result or its signals; and not under what a worker left in its directory,
  where the worker itself could have put one."""

  def pair(self, where):
    where.mkdir()
    report.write(TestReportPair("report").report("one"), where)
    self.assertIsNone(report.pair_problem(where))
    return where

  def test_a_report_pair_is_the_two_files_in_its_directory(self):
    """A pair that is whole, somewhere else. A directory whose report.json, report.md or both are links to it is
    no pair: the check says the report cannot be read, and exits 2. (It read through the links and said the pair
    was of one run, without a lock and under one.)"""
    whole = self.pair(self.root / "elsewhere")
    for lock in (False, True):
      for linked in (("report.json",), ("report.md",), ("report.json", "report.md")):
        with self.subTest(lock=lock, linked=linked):
          here = self.root / f"here-{int(lock)}-{'-'.join(linked)}"
          here.mkdir()
          for name in ("report.json", "report.md"):
            if name in linked:
              (here / name).symlink_to(whole / name)
            else:
              (here / name).write_bytes((whole / name).read_bytes())
          if lock:
            (here / report.LOCK).write_bytes(b"")
          found = report.pair_problem(here) or ""
          self.assertIn("the report cannot be read", found)
          self.assertIn("a link stands under this name, and is not followed", found)
          self.assertIn(linked[0], found)
          with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(run.main(["--check-report", str(here)]), 2)
          self.assertIn("a link stands under this name", said.getvalue())
          self.assertEqual(sorted(p.name for p in here.iterdir()), sorted(["report.json", "report.md", *([report.LOCK] if lock else [])]))
    # (the files themselves, copied: a pair)
    copied = self.root / "copied"
    copied.mkdir()
    for name in ("report.json", "report.md"):
      (copied / name).write_bytes((whole / name).read_bytes())
    self.assertIsNone(report.pair_problem(copied))

  def test_what_is_no_file_is_not_read_and_not_waited_on(self):
    """A directory, a link to nothing, and a pipe nobody writes to, under report.json: each is a report that
    cannot be read, said at once."""
    whole = self.pair(self.root / "elsewhere")
    for what in ("directory", "dangling", "pipe"):
      with self.subTest(what=what):
        here = self.root / what
        here.mkdir()
        (here / "report.md").write_bytes((whole / "report.md").read_bytes())
        if what == "directory":
          (here / "report.json").mkdir()
        elif what == "dangling":
          (here / "report.json").symlink_to(self.root / "nowhere")
        else:
          os.mkfifo(here / "report.json")
        self.assertIn("the report cannot be read", report.pair_problem(here) or "")
    self.assertEqual(run.private.read_bytes(whole / "report.json"), (whole / "report.json").read_bytes())

  def test_a_report_with_other_line_ends_is_not_the_text_a_run_wrote(self):
    whole = self.pair(self.root / "elsewhere")
    (whole / "report.md").write_bytes((whole / "report.md").read_bytes().replace(b"\n", b"\r\n"))
    self.assertIn("is not the text this report.json is written out as", report.pair_problem(whole) or "")
    (whole / "report.md").write_bytes(b"\xff\xfe")
    self.assertEqual(report.pair_problem(whole), "report.md is not the text a run writes")

  def test_a_link_a_worker_left_in_its_directory_is_not_read_and_not_kept(self):
    """A worker fails, and leaves a link to a file of the user's under the name of what it kept of the failure
    (card.stderr.txt), and another in place of its log. The gate reads a worker's directory outside the sandbox:
    it does not follow either, and nothing of that file is kept under the replay's names."""
    mine = self.root / "mine.txt"
    mine.write_text("what the user keeps elsewhere")
    planted = FAKE_WORKER.replace('''  (out / "card.stderr.txt").write_text(f"card: {says}")
  failed = {"status": "error", "nonce": job["nonce"], "error": f"no DBC for {says}", "build": job["build"], "scenario": job["id"]}
  (out / "meta.json").write_text(json.dumps(failed))
  sys.exit(1)
if mode == "tells":''', '''  (out / "card.stderr.txt").symlink_to(os.environ["GATE_FAKE_LINK"])
  (out / "kept.stderr.txt").write_text(f"card: {says}")
  os.unlink(out / "worker.log")
  (out / "worker.log").symlink_to(os.environ["GATE_FAKE_LINK"])
  failed = {"status": "error", "nonce": job["nonce"], "error": f"no DBC for {says}", "build": job["build"], "scenario": job["id"]}
  (out / "meta.json").write_text(json.dumps(failed))
  sys.exit(1)
if mode == "tells":''')
    self.assertNotEqual(planted, FAKE_WORKER)
    (self.root / "fake" / "worker.py").write_text(planted)
    with mock.patch.dict(os.environ, {"GATE_FAKE_SAYS": "a card", "GATE_FAKE_LINK": str(mine)}):
      code, data = self.gate("same2", ids=("one",), fake="says:*")
    self.assertEqual((code, data["results"][0]["verdict"]), (2, "NOT RUN"))
    for role in ("baseline", "candidate"):
      kept = {p.name: p for p in self.work(role).iterdir()}
      self.assertEqual(kept["kept.stderr.txt"].read_text(), "card: a card")  # (what it did leave as a file is kept, as before)
      self.assertNotIn("card.stderr.txt", kept)
      self.assertNotIn("worker.log", kept)
      self.assertFalse(any(p.is_symlink() for p in kept.values()))
      self.assertFalse(any("what the user keeps elsewhere" in p.read_text(errors="replace") for p in kept.values() if p.is_file()))
    self.assertEqual(mine.read_text(), "what the user keeps elsewhere")

  def test_a_link_under_the_sandbox_s_receipt_confirms_nothing(self):
    own = self.root / "own"
    own.mkdir()
    real = self.root / "receipt.json"
    real.write_text(json.dumps({"token": "t"}))
    (own / "isolation.token").write_text("t")
    (own / isolation.RECEIPT).symlink_to(real)
    self.assertIn("before the sandbox was confirmed", isolation.Sandbox().failure(own, 0) or "")


class TestAKeptResultIsTheFilesInItsReplaysDirectory(RunnerCase):
  """What a later run takes again is the result and the signals that stand in the replay's directory. A link under
  either name is not followed: there is no kept result then, and the replay is made again."""
  TREES = ()

  def reused(self):
    before = len(self.started())
    code, data = self.gate("same2", "--reuse")
    return code, data["run"]["reused"], len(self.started()) - before

  def setUp(self):  # (two checkouts git knows, as a result is kept for: TestReuse's)
    super().setUp()
    for name in ("same", "same2"):
      make_checkout(self.root / name, **{".gitignore": "__pycache__/\n"})
      self.make_tree(self.root / name)
      git(self.root / name, "add", "-A")
      git(self.root / name, "commit", "-q", "-m", "environment")

  def test_a_link_under_a_kept_file_is_no_kept_result(self):
    """A first run keeps four replays, and a second takes all four again. Then the baseline's meta.json, its
    signals.npz, or both are moved elsewhere and links put under their names: the next run replays that one and
    takes the other three. (It read through the links and took all four.) What it keeps is a file of its own
    again, and nothing is written where the link led."""
    self.assertEqual(self.reused(), (0, 0, 4))
    self.assertEqual(self.reused(), (0, 4, 0))
    kept = self.work("baseline")
    for linked in (("meta.json",), ("signals.npz",), ("meta.json", "signals.npz")):
      with self.subTest(linked=linked):
        away = self.root / f"away-{'-'.join(linked)}"
        away.mkdir()
        was = {}
        for name in linked:
          os.replace(kept / name, away / name)
          (kept / name).symlink_to(away / name)
          was[name] = (away / name).read_bytes()
        if "meta.json" in linked:
          self.assertIsNone(run.read_json(kept / "meta.json"))
          self.assertIsNotNone(run.read_json(away / "meta.json"))
        if "signals.npz" in linked:
          digest = hashlib.sha256(was["signals.npz"]).hexdigest()
          self.assertIsNone(run.read_signals(kept / "signals.npz", digest))
          self.assertEqual(run.read_signals(away / "signals.npz", digest), was["signals.npz"])
        self.assertEqual(self.reused(), (0, 3, 1))
        for name in linked:
          self.assertFalse((kept / name).is_symlink())
          self.assertEqual((away / name).read_bytes(), was[name])
        self.assertEqual(self.reused(), (0, 4, 0))


class TestAnOutputHoldsNumbersAndFlagsAndNoOtherKind(RoadRuns):
  """An array of an output is a row of numbers or of flags. numpy counts a duration (the difference of two dates)
  among its whole numbers, so one passed for a row of numbers: the output was kept, taken again by later runs,
  and worked on as if a duration were a speed or a time. It is no output, like an array of dates or of text: the
  scenario is NOT RUN, nothing of it is kept, and what each build read of the road is reported."""
  DURATIONS = ("a column of durations", "times that are durations", "a flag that is a duration", "a request of durations")
  BOTH_READS = TestARunKeepsWhatEitherBuildReadOfTheRoad.BOTH_READS

  @staticmethod
  def packed(**arrays):
    buffer = io.BytesIO()
    np.savez_compressed(buffer, **arrays)
    return buffer.getvalue()

  def test_the_kinds_of_array(self):
    t = np.arange(0.0, 1.0, 0.01)
    whole = {"meta/wire_profile": np.array([1.0]), "log/carState/t": t, "log/carState/vEgo": np.full(len(t), 20.0)}
    self.assertTrue(run.series_of_numbers(whole))
    for kind in ("float64", "float32", "float16", "int64", "int8", "uint8", "uint64", "bool"):
      with self.subTest(taken=kind):
        for name in whole:
          arrays = {**whole, name: whole[name].astype(kind)}
          self.assertEqual(arrays[name].dtype.kind in "biuf", True)
          self.assertTrue(run.series_of_numbers(arrays))
          self.assertTrue(run.opens(self.packed(**arrays)))
    others = {"timedelta64[ns]": "m", "timedelta64[s]": "m", "timedelta64[D]": "m", "datetime64[ns]": "M", "complex128": "c", "U3": "U", "S3": "S", "V4": "V"}
    for kind, letter in others.items():
      with self.subTest(refused=kind):
        for name in whole:
          arrays = {**whole, name: np.zeros(len(whole[name]), dtype=kind)}
          self.assertEqual(arrays[name].dtype.kind, letter)
          self.assertFalse(run.series_of_numbers(arrays))
          data = self.packed(**arrays)
          self.assertIsNone(run.arrays_of(data))
          self.assertFalse(run.opens(data))
    structured = {**whole, "log/carState/vEgo": np.zeros(len(t), dtype=[("a", "f8")])}
    self.assertFalse(run.series_of_numbers(structured))

  def test_an_output_with_durations_in_it_is_no_output(self):
    for kind in self.DURATIONS:
      for which, roles in (("same", ("baseline",)), ("same2", ("candidate",)), ("*", ("baseline", "candidate"))):
        for extra in ((), ("--strict",), ("--release",), ("--reuse",)):
          with self.subTest(kind=kind, odd=which, extra=extra), mock.patch.dict(os.environ, {"GATE_FAKE_ODD": kind}):
            code, data, text = self.run_with(f"odd:{which}", "same", "baseline", *extra)
            result = data["results"][0]
            self.assertEqual((code, data["verdict"], result["verdict"], result["recorded_out_of_bounds"]), (2, "NOT RUN", "NOT RUN", self.BOTH_READS))
            for role in roles:
              self.assertIn(f"{role}: {run.UNREADABLE}", result["error"])
            self.assertIn("out of bounds in the recording: lane_eligible_s 5", text)
            kept = sorted(p.parent.parent.name + "/" + p.name for p in (self.root / "out" / "work").rglob("*.npz"))
            self.assertEqual(kept, [f"{role}/signals.npz" for role in ("baseline", "candidate") if role not in roles])

  def test_one_an_earlier_run_kept_is_replayed_and_not_taken_again(self):
    t = np.arange(0.0, 1.0, 0.01)
    durations = {"meta/wire_profile": np.array([1.0]), "log/carState/t": t, "log/carState/vEgo": np.zeros(len(t), dtype="timedelta64[ns]")}
    for planted in ("baseline", "candidate"):
      with self.subTest(planted=planted):
        code, data, _ = self.run_with(":", "same", "baseline")
        self.assertEqual((code, data["results"][0]["verdict"]), (2, "INVALID"))
        [kept] = (self.root / "out" / "work" / planted).rglob("signals.npz")
        meta = json.loads((kept.parent / "meta.json").read_text())
        self.assertIsNotNone(run.reusable(kept.parent, meta["key"]))
        kept.write_bytes(self.packed(**durations))
        (kept.parent / "meta.json").write_text(json.dumps({**meta, "signals_sha256": hashlib.sha256(kept.read_bytes()).hexdigest()}))
        self.assertIsNone(run.reusable(kept.parent, meta["key"]))
        before = len(self.started())
        code, data, _ = self.run_with(":", "same", "baseline", "--reuse", after_an_earlier_run=True)
        self.assertEqual((code, data["results"][0]["verdict"], data["results"][0]["recorded_out_of_bounds"]), (2, "INVALID", self.BOTH_READS))
        self.assertEqual(data["run"]["reused"], 1)
        self.assertGreater(len(self.started()), before)


class TestASeriesThatBeginsTheWindowWithNoValidMessage(unittest.TestCase):
  """A step holds the last valid message of a series, for no longer than a series may stop for (MAX_GAP_S, half a
  second). Where a series begins with messages that are not valid and has none before them, as a recording may at
  its start, the first steps of the window hold nothing at all. That time counts as any other without a valid
  message does: more than half a second of it and the scenario cannot be judged."""
  A, B = "a" * 40, "b" * 40
  SOURCES = ("log/carState", "log/modelV2", "log/carControl", "out/carControl", "out/wire/angle", "out/wire/accel", "out/radarState", "log/radarState",
             "out/longitudinalPlan")

  def begun(self, kind, start, source, first_valid):
    """A window from `start` on a series whose first valid message is the one at `first_valid` s. A lane_keep
    window is a minute long: half a second of it is under the hundredth of a window that may be not valid."""
    if kind == "stopped_lead":
      t, arrays = lead_stop()
    else:
      t, arrays = drive(60.5)
    arrays = copy(arrays)
    sc = {**scenario(kind, t, recorded_commit=self.A), "window": [start, min(60.0, float(t[-1]))]}
    if f"{source}/t" in arrays:
      arrays[f"{source}/msgValid"][arrays[f"{source}/t"] < first_valid - 1e-9] = 0.0
    return sc, arrays

  def test_more_than_half_a_second_of_it_cannot_be_judged(self):
    """The first valid message of a series comes 0.51 s or 0.59 s into the recording, and a window of a minute
    begins at its start. (That passed for the model, the controls of both sides, the radar and the plan: under
    sixty of six thousand messages is under the hundredth of a window that may be not valid, and nothing asked
    how long the steps went without one.)"""
    for start in (0.0, 0.005):
      for source in self.SOURCES:
        for first_valid in (0.51, 0.59):
          with self.subTest(start=start, source=source, first_valid=first_valid):
            sc, arrays = self.begun("lane_keep", start, source, first_valid)
            result = evaluate(sc, arrays, arrays, commits={"baseline": self.A, "candidate": self.B})
            self.assertEqual(result["verdict"], "INVALID")
            prefix, _, name = source.partition("/")
            problems = metrics.series_problems(Signals(arrays), prefix, name, (), *sc["window"])
            said = f"{source} has no valid message for {first_valid - start:.2f} s of the window"
            self.assertTrue(any(said in p for p in problems) or "wire/" in source, problems)
            if (start, first_valid) == (0.0, 0.51) and source in ("out/carControl", "log/modelV2", "log/radarState"):
              self.assertEqual(set(in_every_mode(sc, arrays, arrays).values()), {"INVALID"})

  def test_a_stop_is_held_to_it_as_well(self):
    """(Its window is short, so half a second without a valid message was more than a hundredth of it, and it
    could not be judged before either. It says how long now. A stop reads no lane lines: that series is not asked.)"""
    for source in self.SOURCES:
      with self.subTest(source=source):
        sc, arrays = self.begun("stopped_lead", 0.0, source, 0.51)
        result = evaluate(sc, arrays, arrays, commits={"baseline": self.A, "candidate": self.B})
        self.assertEqual(result["verdict"], "PASS" if source == "log/modelV2" else "INVALID")

  def test_half_a_second_or_less_is_held_to_what_it_was(self):
    """Up to half a second without a valid message at the start is no such finding: the first valid message at
    0.01 s, at 0.05 s, and at 0.50 s (0.495 s into a window that begins between two steps). The window of a
    minute is judged as it was: PASS, but for the car's own state and the frames on the wire, which are held to
    more."""
    for start in (0.0, 0.005):
      for source in self.SOURCES:
        for first_valid in (0.01, 0.05, 0.50):
          with self.subTest(start=start, source=source, first_valid=first_valid):
            sc, arrays = self.begun("lane_keep", start, source, first_valid)
            prefix, _, name = source.partition("/")
            problems = metrics.series_problems(Signals(arrays), prefix, name, (), *sc["window"])
            self.assertFalse(any("has no valid message for" in p for p in problems))
            if first_valid == 0.50 and source not in ("log/carState", "out/wire/angle", "out/wire/accel"):
              self.assertEqual(evaluate(sc, arrays, arrays, commits={"baseline": self.A, "candidate": self.B})["verdict"], "PASS")

  def test_the_wait_is_the_same_wherever_it_falls(self):
    """0.51 s without a valid message is one finding at the window's start, in the middle of it, and at its end;
    0.50 s is none at any of them."""
    _, clean = drive(12.0)
    for source in ("out/carControl", "log/modelV2", "out/longitudinalPlan"):
      prefix, _, name = source.partition("/")
      sent = clean[f"{source}/t"]
      middle, end = (int(np.flatnonzero(np.abs(sent - at) < 1e-9)[0]) for at in (5.0, 10.0))
      for where, first in (("start", 0), ("middle", middle), ("end", end)):
        for seconds, found in ((0.50, False), (0.51, True)):
          with self.subTest(source=source, where=where, seconds=seconds):
            arrays = copy(clean)
            count = int(round(seconds * HZ))
            if where == "start":
              arrays[f"{source}/msgValid"][:int(np.flatnonzero(np.abs(sent - seconds) < 1e-9)[0])] = 0.0   # (the first valid one is `seconds` in)
            elif where == "middle":
              arrays[f"{source}/msgValid"][first + 1:first + count] = 0.0                                  # (valid at 5.00 and again `seconds` later)
            else:
              arrays[f"{source}/msgValid"][first - count + 1:] = 0.0                                       # (the last valid one `seconds` before the end)
            problems = metrics.series_problems(Signals(arrays), prefix, name, (), 0.0, 10.0)
            self.assertEqual(any(f"has no valid message for {seconds:.2f} s of the window" in p for p in problems), found, problems)


class TestTwoScenariosAreKeptInTwoDirectories(RunnerCase):
  """A scenario's id names the directory its replays are kept in, itself or by a digest. Two ids that come to one
  name would have their replays work in one directory under one lock: such a manifest is not run, and nothing is
  written for it."""
  WITH_NUMBER = "stop XXXXXXXXXXX000001"

  def aliases(self):
    return [(first, run.directory_name(first)) for first in (".lock", ".x", self.WITH_NUMBER)]

  def test_the_names_two_ids_come_to(self):
    for first, second in self.aliases():
      with self.subTest(first=first):
        self.assertNotEqual(first, second)
        self.assertEqual(run.directory_name(first), run.directory_name(second))  # (the name it is kept under is a plain name: kept as it is)
        with self.assertRaisesRegex(manifest.ManifestError, "would both be kept in the directory"):
          run.kept_apart([first, "one", second])
        run.kept_apart([first, "one"])
        run.kept_apart([second, "one"])
    run.kept_apart(["one", "two", "One", ".one", "one.lock", "scenario-0123456789abcdef"])

  def test_such_a_manifest_is_not_run_and_nothing_is_written(self):
    for first, second in self.aliases():
      for extra in ((), ("--reuse",)):
        with self.subTest(first=first, extra=extra):
          out = self.root / f"out-{len(list(self.root.iterdir()))}"
          argv = ["--manifest", self.manifest(first, second), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / 'same2'}=new",
                  "--out", str(out), "--jobs", "2", *extra]
          with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(manifest.ManifestError) as refused:
            run.main(argv)
          self.assertIn("would both be kept in the directory", str(refused.exception))
          self.assertIn(repr(second), str(refused.exception))
          self.assertNotIn("XXXXXXXXXXX000001", str(refused.exception))  # (an identification number in an id is not said)
          self.assertFalse(out.exists())
          self.assertEqual(self.started(), [])

  def test_either_of_them_by_itself_runs_as_before(self):
    first, second = self.aliases()[0]
    for ids in ((first, "one"), (second, "one")):
      with self.subTest(ids=ids):
        code, data = self.gate("same2", ids=ids)
        self.assertEqual((code, [r["verdict"] for r in data["results"]]), (0, ["PASS", "PASS"]))
        self.assertEqual(sorted(p.name for p in (self.root / "out" / "work" / "baseline").iterdir()), sorted(["one", second]))


class TestWhatTheCarSaidBeforeTheWindowIsReadOnlyWhereItIsUsed(unittest.TestCase):
  """Two builds are held to have read the recording alike in every sample a window reads. Of the car's state
  before the window that is the sample in force when it begins, what a start at its first step is told by, and
  what the car said at the moment the radar sent an observation of the vehicle ahead that the window begins on:
  the speed that observation is judged with. Where that message of the radar shows no vehicle, nothing is judged
  with a speed of its moment, and what the car said then is not part of what the window reads."""
  A, B = "a" * 40, "b" * 40

  def begun_on(self, vehicle):
    """A lane_keep window from 3.005 s. The radar's last message before it was sent at 2.90 s, and shows a
    vehicle 30 m ahead or none."""
    t, arrays = drive(20.0)
    arrays = copy(arrays)
    for prefix in ("log", "out"):
      sent = arrays[f"{prefix}/radarState/t"]
      keep = ~((sent > 2.9 + 1e-9) & (sent < 3.005))
      for key in [k for k in arrays if k.startswith(f"{prefix}/radarState/")]:
        arrays[key] = arrays[key][keep]
      at = np.abs(arrays[f"{prefix}/radarState/t"] - 2.9) < 1e-9
      arrays[f"{prefix}/radarState/lead0.status"][at] = 1.0 if vehicle else 0.0
      arrays[f"{prefix}/radarState/lead0.dRel"][at] = 30.0
      arrays[f"{prefix}/radarState/lead0.vRel"][at] = 0.0
    return {**scenario("lane_keep", t, recorded_commit=self.A), "window": [3.005, 15.0]}, arrays

  def read_off(self, arrays, at, column="vEgo"):
    out = copy(arrays)
    out[f"log/carState/{column}"][np.abs(out["log/carState/t"] - at) < 1e-9] += 0.25
    return out

  def judged(self, sc, base, cand):
    result = evaluate(sc, base, cand, commits={"baseline": self.A, "candidate": self.B})
    return result["verdict"], [why for why in result["invalid"] if "of the recording differently" in why]

  def test_the_speed_an_observation_is_judged_with_is_read_alike(self):
    sc, base = self.begun_on(vehicle=True)
    self.assertEqual(self.judged(sc, base, base), ("PASS", []))
    np.testing.assert_array_equal(metrics.observed(Signals(base), metrics.make_grid(*sc["window"]), "log", *sc["window"])[3][:1], [2_900_000_000])
    self.assertEqual(self.judged(sc, base, self.read_off(base, 2.9)), ("INVALID", ["the two builds read log/carState/vEgo of the recording differently"]))

  def test_what_the_car_said_when_the_radar_showed_no_vehicle_is_not(self):
    """(It was: the candidate reading the car's speed of 2.90 s a quarter of a metre a second off made the
    scenario INVALID, though no step and no observation is judged with it.)"""
    sc, base = self.begun_on(vehicle=False)
    self.assertEqual(self.judged(sc, base, base), ("PASS", []))
    for column in ("vEgo", "aEgo"):
      with self.subTest(column=column):
        self.assertEqual(self.judged(sc, base, self.read_off(base, 2.9, column)), ("PASS", []))
    # (what the window does read of the car before it begins is held alike as before: the sample in force when it
    # begins, and the one a start at its first step is told by)
    for at in (3.0, 2.99):
      with self.subTest(at=at):
        self.assertEqual(self.judged(sc, base, self.read_off(base, at)), ("INVALID", ["the two builds read log/carState/vEgo of the recording differently"]))
    # (and a sample long before it never was)
    self.assertEqual(self.judged(sc, base, self.read_off(base, 2.5)), ("PASS", []))


class TestAReleaseIsNotClearedOnGroundThatWasLetGo(unittest.TestCase):
  """The gap a build leaves behind a vehicle is what its requests of the last four seconds make of the recorded
  stop (HORIZON_S). That figure is kept as it is: compared, held to its limit, reported. But the way forward a
  build made before those seconds is let go to say it, and a gap that holds only because of that is not room
  shown to have been there. For a release such a scenario is inconclusive: INVALID where it would have passed,
  whatever is declared and strict or not. Nothing else changes: not a figure, not a verdict without a release,
  and nothing that fails by itself."""
  SLOWER = TestABuildIsNotSlowerByTakingBackWhatItGained()
  asked = staticmethod(TestWhatABuildIsFasterByIsOneNumber.asked)
  differences = staticmethod(TestWhatABuildIsFasterByIsOneNumber.differences)
  COMMITS = {"baseline": "a" * 40, "candidate": "b" * 40}
  ORDINARY = [mode for mode in sorted((bool(declared), strict, release) for declared, strict, release in EVERY_MODE) if not mode[2]]
  RELEASE = [mode for mode in sorted((bool(declared), strict, release) for declared, strict, release in EVERY_MODE) if mode[2]]
  # (seconds, as a difference to the recorded request in m/s2: 0.1 of each is what a replay may differ by)
  SLOWER_EARLY = (1.0, 1.5, -0.30)       # 0.10 m/s slower, and four seconds later no longer
  GIVEN_BACK = (6.0, 6.5, 0.30)          # 0.10 m/s faster once that is forgotten
  HARDER = (12.5, 13.5, -0.20)           # 0.10 m/s slower into the stop
  GAIN = ((1.0, 1.5, 0.30), (3.25, 3.75, -0.30))  # 0.10 m/s faster for a while: 0.225 m gained, and as fast again

  def approach(self, gentle=True, gap=3.02):
    """The stop of short_stop with six seconds at 10 m/s before it: at rest at 15.5 s, `gap` m behind a standing
    vehicle, the window two seconds longer. gentle: braked at 1.25 m/s2 from 7.5 s, which no limit of the kind is
    missed on as recorded (the short one misses onset_ttc_s, as recorded, for strict to find)."""
    sc, arrays, rest = self.SLOWER.short_stop(gap)
    lead_in = 6
    t, _ = drive(rest + lead_in + 2.0, 10.0)
    for key, column in arrays.items():
      if key.startswith("meta/"):
        continue
      head = np.full(lead_in * HZ, column[0])
      if key.endswith("/lead0.dRel"):
        head = head + np.arange(lead_in * HZ, 0, -1) * 10.0 / HZ
      arrays[key] = t.copy() if key.endswith("/t") else np.concatenate((head, column))
    sc["window"][1] = float(t[-1])
    if gentle:
      v = np.clip(10.0 - 1.25 * (t - 7.5), 0.0, 10.0)
      accel = np.where((t >= 7.5) & (v > 0.0), -1.25, 0.0)
      arrays["log/carState/vEgo"], arrays["log/carState/aEgo"] = v, accel
      for prefix in ("log", "out"):
        arrays[f"{prefix}/carControl/accel"] = accel.copy()
        arrays[f"{prefix}/wire/accel/cmd"] = accel.copy()
        arrays[f"{prefix}/radarState/lead0.dRel"] = gap + np.concatenate((np.cumsum(v[::-1])[::-1][1:], [0.0])) / HZ
        arrays[f"{prefix}/radarState/lead0.vRel"] = -v
    rest += lead_in
    self.roll = (rest + 0.25, rest + 0.75, 0.20)  # 75 mm on, a quarter of a second after the stop
    return sc, arrays

  def judged(self, sc, base, cand):
    return {(bool(declared), strict, release): evaluate(sc, base, cand, declared=declared, strict=strict, release=release, commits=self.COMMITS)
            for declared, strict, release in EVERY_MODE}

  @staticmethod
  def verdicts(results, modes):
    return [results[mode]["verdict"] for mode in modes]

  @staticmethod
  def clearance(result):
    return metric(result, "lead_clearance_min_m")["candidate"]

  @staticmethod
  def with_it(sc, cand, gap=3.0):
    return metrics.clearance_with_what_was_let_go(Signals(cand), sc, {"min_stop_gap_m": gap})

  def test_a_gain_that_was_let_go_is_not_room_to_release_on(self):
    """139 mm to spare by the figure, with a roll of 75 mm after the stop in it. The build was 0.10 m/s faster
    for a while ten seconds before and gained 225 mm on the recorded truck, which the four seconds forgot: with
    that the vehicle's three metres are cut into by 86 mm. Without a release it passes as it did, in every
    mode; for one it is INVALID in every mode, and nothing else is found on it. The same without the roll: 11 mm
    short with what was let go."""
    sc, base = self.approach()
    for rolls, figure, short_by in ((True, 0.138875, -0.086125), (False, 0.213625, -0.011375)):
      with self.subTest(rolls=rolls):
        cand = self.asked(base, *self.GAIN, self.HARDER, *((self.roll,) if rolls else ()))
        results = self.judged(sc, base, cand)
        self.assertEqual(self.verdicts(results, self.ORDINARY), ["PASS"] * 4)
        self.assertEqual(self.verdicts(results, self.RELEASE), ["INVALID"] * 4)
        self.assertAlmostEqual(self.with_it(sc, cand), short_by, places=9)
        for mode, result in results.items():
          with self.subTest(mode=mode):
            self.assertAlmostEqual(self.clearance(result), figure, places=9)
            self.assertEqual((result["validity"], result["difference"], result["bounds"]), ("PASS", "PASS", "PASS"))
            self.assertEqual((result["invalid"], result["moved"], result["out_of_bounds"]), ([], [], []))
            self.assertEqual(len(result["inconclusive"]), 1 if mode[2] else 0)
        said = results[(False, False, True)]["inconclusive"][0]
        self.assertIn("lead_clearance_min_m holds at", said)
        self.assertIn("for 4 s and then let go", said)
        self.assertIn("the limit is missed", said)

  def test_a_build_that_changed_nothing_and_one_with_room_for_what_was_let_go_are_cleared(self):
    """The rule is not a refusal of every stop: with nothing let go the two figures are one figure, to the bit, and
    a build that gained the 225 mm with 319 mm to spare has 94 mm left with them. Both pass for a release."""
    sc, base = self.approach()
    results = self.judged(sc, base, copy(base))
    self.assertEqual(self.verdicts(results, self.ORDINARY + self.RELEASE), ["PASS"] * 8)
    self.assertEqual(self.with_it(sc, copy(base)), self.clearance(results[(False, False, True)]))
    harder = self.asked(base, self.HARDER, self.roll)  # (slower into the stop and the roll: nothing forward was let go)
    results = self.judged(sc, base, harder)
    self.assertEqual(self.verdicts(results, self.ORDINARY + self.RELEASE), ["PASS"] * 8)
    self.assertEqual(self.with_it(sc, harder), self.clearance(results[(False, False, True)]))
    sc, base = self.approach(gap=3.2)
    cand = self.asked(base, *self.GAIN, self.HARDER, self.roll)
    results = self.judged(sc, base, cand)
    self.assertEqual(self.verdicts(results, self.ORDINARY + self.RELEASE), ["PASS"] * 8)
    self.assertAlmostEqual(self.clearance(results[(False, False, True)]), 0.318875, places=9)
    self.assertAlmostEqual(self.with_it(sc, cand), 0.093875, places=9)
    self.assertEqual([results[mode]["inconclusive"] for mode in self.RELEASE], [[]] * 4)

  def test_a_clearance_that_is_missed_is_missed(self):
    """What fails on the figure fails, for a release as without one, and nothing is added to it: the rule is
    about a clearance that holds. The roll alone (58 mm into the three metres). And the chain that was slower
    early, gave that back once it was forgotten, braked harder and rolled: by the figure it is as fast as the
    recorded truck into the stop and the roll is 58 mm too far. That it stayed behind before is not credited,
    here as anywhere, and it is not made inconclusive either: FAIL in all eight."""
    for gentle in (True, False):
      sc, base = self.approach(gentle)
      for name, spans in (("roll", (self.roll,)), ("chain", (self.SLOWER_EARLY, self.GIVEN_BACK, self.HARDER, self.roll))):
        with self.subTest(gentle=gentle, name=name):
          results = self.judged(sc, base, self.asked(base, *spans))
          self.assertEqual(self.verdicts(results, self.ORDINARY + self.RELEASE), ["FAIL"] * 8)
          for result in results.values():
            self.assertAlmostEqual(self.clearance(result), -0.057625 if gentle else -0.05775, places=9)
            self.assertIn("lead_clearance_min_m", result["out_of_bounds"])
            self.assertEqual((result["invalid"], result["inconclusive"], result["bounds"]), ([], [], "FAIL"))

  def test_what_fails_by_itself_stays_a_failure(self):
    """Inconclusive is what an otherwise passing scenario is, and nothing less. A stop that misses onset_ttc_s as
    recorded fails in strict mode with or without a release, and a change that moved a metric and was not
    declared fails: both stay FAIL for a release, with the limits and the moves as they were found and the
    clearance said beside them. Where neither fails the scenario (not strict; declared), a release is INVALID."""
    sc, base = self.approach(gentle=False)
    results = self.judged(sc, base, self.asked(base, *self.GAIN, self.HARDER, self.roll))
    for declared in (False, True):
      with self.subTest(declared=declared):
        self.assertEqual([results[(declared, strict, release)]["verdict"] for strict in (False, True) for release in (False, True)],
                         ["PASS", "INVALID", "FAIL", "FAIL"])
        strict = results[(declared, True, True)]
        self.assertEqual((strict["bounds"], strict["out_of_bounds"], strict["existing"]), ("FAIL", ["onset_ttc_s"], ["onset_ttc_s"]))
        self.assertEqual(len(strict["inconclusive"]), 1)
        self.assertEqual((results[(declared, False, True)]["bounds"], results[(declared, False, True)]["invalid"]), ("KNOWN", []))
    sc, base = self.approach()
    moved = ["accel_request_diff_p95abs", "wire_accel_diff_p95abs"]
    results = self.judged(sc, base, self.asked(base, (1.0, 1.5, 1.2), (3.25, 3.75, -1.2), self.HARDER, self.roll))
    for strict in (False, True):
      with self.subTest(strict=strict):
        self.assertEqual([results[(False, strict, release)]["verdict"] for release in (False, True)], ["FAIL", "FAIL"])
        self.assertEqual([results[(True, strict, release)]["verdict"] for release in (False, True)], ["PASS", "INVALID"])
        self.assertEqual((results[(False, strict, True)]["moved"], results[(False, strict, True)]["difference"]), (moved, "FAIL"))
        self.assertEqual((results[(True, strict, True)]["declared"], results[(True, strict, True)]["moved"]), (moved, []))
        self.assertEqual([len(results[(declared, strict, True)]["inconclusive"]) for declared in (False, True)], [1, 1])

  def test_nothing_that_is_measured_or_judged_without_a_release_changes(self):
    """The figures are what the four seconds make of the stop, and stay that: every metric, every limit and
    every list of a scenario is the same for a release as without one, mode by mode, and without a release
    nothing is inconclusive. What the projection hands on (departure) is what it handed on."""
    cases = {"same": (), "roll": ("roll",), "harder and roll": (self.HARDER, "roll"), "gain": self.GAIN,
             "gain, harder, roll": (*self.GAIN, self.HARDER, "roll"), "given back": (self.GIVEN_BACK,),
             "chain": (self.SLOWER_EARLY, self.GIVEN_BACK, self.HARDER, "roll")}
    figures = {"same": 0.017125, "roll": -0.057625, "harder and roll": 0.138875, "gain": 0.017125, "gain, harder, roll": 0.138875,
               "given back": 0.017125, "chain": -0.057625}
    sc, base = self.approach()
    for name, spans in cases.items():
      with self.subTest(name=name):
        cand = self.asked(base, *(self.roll if span == "roll" else span for span in spans))
        results = self.judged(sc, base, cand)
        for declared in (False, True):
          for strict in (False, True):
            plain, release = results[(declared, strict, False)], results[(declared, strict, True)]
            self.assertEqual(plain["inconclusive"], [])
            self.assertAlmostEqual(self.clearance(plain), figures[name], places=9)
            for key in sorted(set(plain) - {"verdict", "inconclusive"}):
              self.assertEqual(json.dumps(plain[key], sort_keys=True, default=str), json.dumps(release[key], sort_keys=True, default=str), key)
            if plain["verdict"] != release["verdict"]:
              self.assertEqual((plain["verdict"], release["verdict"], bool(release["inconclusive"])), ("PASS", "INVALID", True))
        sig = Signals(cand)
        scene = metrics.Scene(sig, sc)
        request = metrics.delivered(sig, scene.grid, "out")[0]
        extra_speed, extra_travel, faster_by, gone = metrics.projected(scene, request)
        for was, now in zip(metrics.departure(scene, request), (extra_speed, extra_travel), strict=True):
          np.testing.assert_array_equal(was, now)
        np.testing.assert_array_equal(metrics.ahead(scene, extra_speed), extra_travel)
        self.assertTrue((np.diff(gone) >= 0.0).all() and gone[0] >= 0.0 and (faster_by >= 0.0).all())

  def test_exactly_the_limit_holds(self):
    """The gap that has to stay free is met by a gap of exactly that, on the figure and with what was let go.
    The stop as recorded, held to the gap it left to the bit: nothing to spare and nothing missing, PASS in all
    eight. The build with the gain, held to the gap it leaves with the gain put back: PASS in all eight; and held
    to the next number above that, the smallest there is: INVALID for a release."""
    sc, base = self.approach()
    left = metric(self.judged(sc, base, copy(base))[(False, False, True)], "lead_gap_min_m")["candidate"]
    exact = dict(sc, bounds={"min_stop_gap_m": left})
    results = self.judged(exact, base, copy(base))
    self.assertEqual({self.clearance(result) for result in results.values()}, {0.0})
    self.assertEqual(self.verdicts(results, self.ORDINARY + self.RELEASE), ["PASS"] * 8)
    cand = self.asked(base, *self.GAIN, self.HARDER, self.roll)
    # (the gap it leaves with the gain put back: three metres and what is over, found to the last bit)
    gap = 3.0 + self.with_it(sc, cand)
    near = [gap]
    for _ in range(16):
      near = [math.nextafter(near[0], -math.inf), *near, math.nextafter(near[-1], math.inf)]
    met = [g for g in near if self.with_it(sc, cand, g) == 0.0]
    self.assertEqual(len(met), 1)
    results = self.judged(dict(sc, bounds={"min_stop_gap_m": met[0]}), base, cand)
    self.assertEqual(self.verdicts(results, self.ORDINARY + self.RELEASE), ["PASS"] * 8)
    self.assertEqual([results[mode]["inconclusive"] for mode in self.RELEASE], [[]] * 4)
    above = math.nextafter(met[0], math.inf)
    self.assertLess(self.with_it(sc, cand, above), 0.0)
    self.assertGreater(self.with_it(sc, cand, above), -1e-15)
    results = self.judged(dict(sc, bounds={"min_stop_gap_m": above}), base, cand)
    self.assertEqual(self.verdicts(results, self.ORDINARY), ["PASS"] * 4)
    self.assertEqual(self.verdicts(results, self.RELEASE), ["INVALID"] * 4)
    # (and by the limit as the scenario has it: one set at what is left with the gain put back is met by it)
    short_by = self.with_it(sc, cand)
    for limit, verdict in ((short_by, "PASS"), (math.nextafter(short_by, math.inf), "INVALID"), (-1.0, "PASS")):
      with self.subTest(limit=limit):
        results = self.judged(dict(sc, bounds={"lead_clearance_min_m": {"min": limit}}), base, cand)
        self.assertEqual(self.verdicts(results, self.ORDINARY), ["PASS"] * 4)
        self.assertEqual(self.verdicts(results, self.RELEASE), [verdict] * 4)

  def test_what_cannot_be_reckoned_is_not_room(self):
    """The answer a release needs is yes. Where what was let go has run out of numbers, or there is no figure
    with it at all, it is not: INVALID for a release, in each mode. Nothing to spare is still enough, and the
    smallest shortfall there is, is not."""
    sc, base = self.approach()
    cand = self.asked(base, self.HARDER, self.roll)
    for with_it, verdict in ((math.nan, "INVALID"), (math.inf, "INVALID"), (-math.inf, "INVALID"), (None, "INVALID"), (-1e308, "INVALID"),
                             (-5e-324, "INVALID"), (-0.0, "PASS"), (0.0, "PASS"), (5e-324, "PASS")):
      with self.subTest(with_it=with_it), mock.patch.object(metrics, "clearance_with_what_was_let_go", return_value=with_it) as asked_for:
        results = self.judged(sc, base, cand)
        self.assertEqual(self.verdicts(results, self.ORDINARY), ["PASS"] * 4)
        self.assertEqual(self.verdicts(results, self.RELEASE), [verdict] * 4)
        self.assertEqual(asked_for.call_count, 4)  # (of a release only)
        if with_it is None or not math.isfinite(with_it):
          self.assertIn("cannot be reckoned", results[(False, False, True)]["inconclusive"][0])
    # (the sum itself: one step at a time, and past the largest number it is no number and says so without a warning)
    with warnings.catch_warnings():
      warnings.simplefilter("error")
      gone = metrics.let_go(np.array([1e308, 1e308, -1.0, 1e308]), np.array([0.0, 0.0, 1e308, -1.0]))
      self.assertEqual((gone[0], gone[1], gone[3]), (1e308, math.inf, math.inf))
      self.assertTrue(math.isnan(metrics.let_go(np.array([math.nan, 1.0]), np.zeros(2))[1]))
      # (and a stop whose ground let go is not a number has no figure with it, where it has one without)
      sig = Signals(cand)
      for bad in (math.inf, math.nan):
        with self.subTest(bad=bad), mock.patch.object(metrics, "let_go", return_value=np.full(len(metrics.Scene(sig, sc).grid), bad)):
          self.assertTrue(math.isnan(self.with_it(sc, cand)))
          self.assertAlmostEqual(self.clearance(evaluate(sc, base, cand, commits=self.COMMITS)), 0.138875, places=9)
          self.assertEqual(self.verdicts(self.judged(sc, base, cand), self.RELEASE), ["INVALID"] * 4)

  def test_what_was_let_go_is_never_less_than_a_truck_that_keeps_everything_is_ahead_by(self):
    """The guard against a miss the four seconds hide. Against the truck every difference is kept for, with no
    horizon, that only never drives backwards: with what was let go put back, a build is never slower than that
    truck and never behind it, at any step. So wherever that truck stands inside the vehicle's three metres, the
    build's figure with what was let go is below the limit too. The reviewed shapes, a take-back larger and one
    smaller than the gain, and forty mixes of one to five differences of either sign anywhere on the approach.
    And it is never more than the figure itself: putting ground back only takes room away."""
    sc, base = self.approach()
    shapes = {"gain, harder, roll": (*self.GAIN, self.HARDER, self.roll), "chain": (self.SLOWER_EARLY, self.GIVEN_BACK, self.HARDER, self.roll),
              "given back": (self.GIVEN_BACK,), "more taken back than gained": ((1.0, 1.5, 0.30), (6.0, 6.5, -0.50)),
              "less taken back than gained": ((1.0, 1.5, 0.50), (6.0, 6.5, -0.30))}
    rng = np.random.default_rng(20261223)
    for i in range(40):
      starts = rng.uniform(0.2, 16.5, size=int(rng.integers(1, 6)))
      shapes[f"mix {i}"] = tuple((float(s), float(s + rng.uniform(0.05, 2.0)), float(rng.choice([-1.0, 1.0]) * rng.uniform(0.12, 0.8))) for s in starts)
    let_go_in = 0
    for name, spans in shapes.items():
      with self.subTest(name=name):
        cand = self.asked(base, *spans)
        sig = Signals(cand)
        scene = metrics.Scene(sig, sc)
        extra_speed, extra_travel, faster_by, gone = metrics.projected(scene, metrics.delivered(sig, scene.grid, "out")[0])
        keeps = self.SLOWER.kept_for_good(scene, self.differences(scene, cand))
        self.assertLessEqual(float((keeps - (extra_speed + faster_by)).max()), 1e-9)
        self.assertLessEqual(float((np.cumsum(keeps) / HZ - (extra_travel + gone)).max()), 1e-9)
        self.assertTrue((np.diff(gone) >= 0.0).all() and gone[0] >= 0.0)
        figure = self.clearance(evaluate(sc, base, cand, commits=self.COMMITS))
        self.assertLessEqual(self.with_it(sc, cand), figure)
        let_go_in += gone[-1] > 0.0
    self.assertGreaterEqual(let_go_in, 30)  # (the mixes do let go of ground: the check is not of nothing)
    # the two by name: more taken back than gained leaves the build slower by the rest and nothing still to give
    # back; less leaves it faster by the rest, for good
    for name, left in (("more taken back than gained", 0.0), ("less taken back than gained", 0.1)):
      sig = Signals(self.asked(base, *shapes[name]))
      scene = metrics.Scene(sig, sc)
      faster_by = metrics.projected(scene, metrics.delivered(sig, scene.grid, "out")[0])[2]
      self.assertAlmostEqual(float(faster_by[-1]), left, places=9)

  def test_a_build_faster_for_good_is_not_cleared_by_being_forgotten(self):
    """0.10 m/s faster from six seconds on and never taken back: after four seconds the figure has the build as
    fast as the recorded truck again and where it stands, 17 mm to spare. A truck that is that much faster is
    more than a metre further on by the end. Not a pass to release on: INVALID for a release, PASS without."""
    sc, base = self.approach()
    cand = self.asked(base, self.GIVEN_BACK)
    results = self.judged(sc, base, cand)
    self.assertEqual(self.verdicts(results, self.ORDINARY), ["PASS"] * 4)
    self.assertEqual(self.verdicts(results, self.RELEASE), ["INVALID"] * 4)
    self.assertAlmostEqual(self.clearance(results[(False, False, True)]), 0.017125, places=9)
    self.assertAlmostEqual(self.with_it(sc, cand), -1.107375, places=9)

  def test_the_report_says_it(self):
    """In the table's reason and in the scenario's own part, beside what else was found."""
    sc, base = self.approach(gentle=False)
    results = self.judged(sc, base, self.asked(base, *self.GAIN, self.HARDER, self.roll))
    for mode, verdict in (((False, False, True), "INVALID"), ((False, True, True), "FAIL")):
      with self.subTest(mode=mode):
        result = results[mode]
        self.assertEqual(result["verdict"], verdict)
        self.assertIn("inconclusive for a release: lead_clearance_min_m holds at", report.reason(result))
        text = report.markdown({"verdict": verdict, "builds": {role: {"label": role, "commit": commit, "dirty": False, "identity": commit}
                                                               for role, commit in self.COMMITS.items()},
                                "manifest": {"name": "", "digest": ""}, "release": True, "declared": [], "strict": mode[1], "warnings": [],
                                "counts": {"scenarios": 1, "pass": 0, "fail": int(verdict == "FAIL"), "invalid": int(verdict == "INVALID"), "not_run": 0,
                                           "known_out_of_bounds": 1, "recorded_out_of_bounds": 0, "fidelity_not_established": 0},
                                "results": [result], "run": {"started": "", "seconds": 0.0, "jobs": 1, "replay_seconds": {}, "reused": 0}})
        self.assertIn("Inconclusive for a release:\n\n- lead_clearance_min_m holds at", text)
    self.assertNotIn("inconclusive", report.reason(results[(False, False, False)]))
