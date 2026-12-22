import collections
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from tools.rivpilot.gate import compare, manifest, metrics, report, run
from tools.rivpilot.gate.inbuild import warm_start, worker
from tools.rivpilot.gate.metrics import Signals

HZ = 100
# A stand-in for the in-build worker. It follows the same contract: the result names the job's nonce and the
# digest of the signals it wrote. GATE_FAKE=MODE:TREE makes it misbehave in the tree of that name, and it
# appends every start to the file GATE_FAKE_RUNS names.
FAKE_WORKER = '''
import hashlib, json, os, signal, subprocess, sys, time
from pathlib import Path
import numpy as np
job = json.loads(Path(sys.argv[1]).read_text())
out = Path(job["out_dir"])
tree = Path.cwd()
mode, _, target = os.environ.get("GATE_FAKE", ":").partition(":")
mode = mode if target == tree.name else ""
with open(os.environ["GATE_FAKE_RUNS"], "a") as f:
  f.write(f"{tree.name}/{job['id']}\\n")
if job["id"] == "broken":
  sys.exit(3)
if mode == "kill":
  os.kill(os.getpid(), signal.SIGKILL)
if mode == "hang":
  child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
  Path(os.environ["GATE_FAKE_RUNS"] + ".child").write_text(str(child.pid))
  time.sleep(120)
if mode == "vin":
  print("fingerprinted XXXXXXXXXXX000001 on bus 0", flush=True)
  (out / "meta.json").write_text(json.dumps({"status": "error", "nonce": job["nonce"], "error": "no DBC for XXXXXXXXXXX000001"}))
  sys.exit(1)
t = np.arange(job["window"][0], job["window"][1] + 0.005, 0.01)
shift = 0.5 if "shifted" in tree.name else 0.0
arrays = {"meta/wire_profile": np.array([1.0])}
def series(prefix, name, **columns):
  arrays[f"{prefix}/{name}/t"] = t
  for column, value in columns.items():
    arrays[f"{prefix}/{name}/{column}"] = np.full(len(t), float(value))
for name in ("angle", "torque", "accel"):
  arrays[f"meta/wire/{name}"] = np.array([1.0])
series("log", "carState", vEgo=20, aEgo=0, steeringAngleDeg=0, brakePressed=0, canValid=1, msgValid=1)
for prefix in ("log", "out"):
  series(prefix, "carControl", latActive=1, longActive=1, accel=0, curvature=0, msgValid=1)
  series(prefix, "wire/angle", enable=1, cmd=1.0 + (shift if prefix == "out" else 0.0), ok=1)
  series(prefix, "wire/torque", enable=0, cmd=0, ok=1)
  series(prefix, "wire/accel", enable=1, cmd=0, ok=1)
series("out", "longitudinalPlan", aTarget=0, msgValid=1)
series("out", "radarState", **{"lead0.status": 0, "lead0.dRel": 0, "msgValid": 1})
series("out", "vehicleParameters", angleOffsetDeg=0.5, msgValid=1)
np.savez_compressed(out / "signals.npz", **arrays)
meta = {"status": "ok", "notes": [], "seconds": 0.1, "nonce": job["nonce"], "brand": "rivian", "wire": ["accel", "angle", "torque"],
        "fingerprint": "OTHER_CAR" if mode == "othercar" else "CAR", "replayed_fingerprint": "CAR",
        "signals_sha256": hashlib.sha256((out / "signals.npz").read_bytes()).hexdigest()}
if mode == "old-result":
  meta["nonce"] = "0" * 32
if mode == "no-nonce":
  del meta["nonce"]
if mode == "other-signals":
  np.savez_compressed(out / "signals.npz", **{**arrays, "extra": np.zeros(1)})
if mode == "no-digest":
  del meta["signals_sha256"]
(out / "meta.json").write_text(json.dumps(meta))
if mode == "fail-after":
  sys.exit(1)
'''
WIRE = ("angle", "torque", "accel")


def series(arrays, prefix, name, t, **columns):
  arrays[f"{prefix}/{name}/t"] = t
  for column, values in columns.items():
    arrays[f"{prefix}/{name}/{column}"] = np.broadcast_to(np.asarray(values, dtype=float), t.shape).copy()


def drive(seconds=20.0, speed=20.0, wheel=0.0):
  """A recording of steady driving with the angle channel steering, replayed to the same thing: every series
  a real replay output has, complete and valid."""
  t = np.arange(0.0, seconds, 1.0 / HZ)
  arrays = {"meta/wire_profile": np.array([1.0]), **{f"meta/wire/{name}": np.array([1.0]) for name in WIRE}}
  series(arrays, "log", "carState", t, vEgo=speed, aEgo=0.0, steeringAngleDeg=wheel, steeringRateDeg=0.0, brakePressed=0.0, steeringPressed=0.0,
         leftBlinker=0.0, rightBlinker=0.0, canValid=1.0, msgValid=1.0)
  for prefix in ("log", "out"):
    series(arrays, prefix, "carControl", t, latActive=1.0, longActive=1.0, accel=0.0, curvature=0.0, msgValid=1.0)
    series(arrays, prefix, "wire/angle", t, enable=1.0, cmd=wheel, ok=1.0)
    series(arrays, prefix, "wire/torque", t, enable=0.0, cmd=0.0, ok=1.0)
    series(arrays, prefix, "wire/accel", t, enable=1.0, cmd=0.0, ok=1.0)
    series(arrays, prefix, "longitudinalPlan", t, aTarget=0.0, msgValid=1.0)
    series(arrays, prefix, "radarState", t, **{"lead0.status": 0.0, "lead0.dRel": 0.0, "lead0.vRel": 0.0, "msgValid": 1.0})
    series(arrays, prefix, "vehicleParameters", t, angleOffsetDeg=0.5, angleOffsetAverageDeg=0.5, steerRatio=15.0, stiffnessFactor=1.0, msgValid=1.0)
  series(arrays, "log", "modelV2", t, laneLeftY=-1.8, laneRightY=1.8, laneLeftProb=0.9, laneRightProb=0.9)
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
  return {"id": f"{kind}-1", "kind": kind, "segments": ["x"], "window": [float(t[0]), float(t[-1])], **extra}


def evaluate(sc, base, cand, declared=(), commits=None, strict=False, manifest_extra=None):
  return compare.evaluate(sc, manifest_extra or {}, Signals(base), Signals(cand), list(declared), commits, strict)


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
      {"version": 1, "scenarios": [good], "tolerances": {"x": "1"}},
    ]
    for data in bad:
      with self.assertRaises(manifest.ManifestError):
        manifest.validate(data, Path("."))
    fine = {**good, "bounds": {"angle_cmd_rate_peak": {"max": 90.0}, "lead_contact": {"max": 0, "optional": True}, "steer_limit_deg": 80},
            "tolerances": {"x": 0}, "fingerprint": "CAR", "rest_t": 1.5}
    manifest.validate({"version": 1, "scenarios": [fine], "bounds": {"crawl": {"x": {"min": 1}}}, "tolerances": {"x": 0.5}}, Path("."))
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "manifest.json"
      path.write_text("{not json")
      with self.assertRaises(manifest.ManifestError):
        manifest.load(path)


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
    other = [{"kind": "crawl", "metric": "*"}, {"scenario": "lane_keep-1", "metric": "curvature_*"}]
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
    for patcher in (mock.patch.object(run, "WORKER", root / "fake" / "worker.py"), mock.patch.dict(run._segment_ids, clear=True),
                    mock.patch.dict(os.environ, {"GATE_FAKE_RUNS": str(self.runs), "GATE_FAKE": ":"})):
      patcher.start()
      self.addCleanup(patcher.stop)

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
    run._segment_ids.clear()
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

  def test_a_timeout_ends_the_worker_and_everything_it_started(self):
    code, data = self.gate("same2", "--timeout", "2", ids=("one",), fake="hang:same2")
    self.assertEqual((code, data["verdict"]), (2, "NOT RUN"))
    self.assertIn("candidate: worker timed out after 2 s", data["results"][0]["error"])
    child = int(Path(str(self.runs) + ".child").read_text())
    for _ in range(100):
      try:
        os.kill(child, 0)
      except ProcessLookupError:
        break
      time.sleep(0.05)
    else:
      self.fail("a process the worker started outlived the timeout")

  def test_identification_numbers_do_not_reach_the_log_or_the_report(self):
    code, data = self.gate("same2", ids=("one",), fake="vin:same2")
    self.assertEqual(code, 2)
    self.assertIn("candidate: no DBC for [VIN]", data["results"][0]["error"])
    self.assertEqual(self.work("candidate").joinpath("worker.log").read_text().strip(), "fingerprinted [VIN] on bus 0")
    for path in (self.root / "out").rglob("*"):
      if path.is_file():
        self.assertNotIn(b"XXXXXXXXXXX000001", path.read_bytes(), path)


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
    self.assertIsNone(run.segment_identity("https://example.org/rlog.zst"))  # what a URL serves is not known here
    self.assertIsNone(run.segment_identity(str(self.root / "missing.bin")))
    self.assertIsNone(run.reuse_key({"identity": "abc"}, {"segments": ["https://example.org/rlog.zst"]}))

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
    self.granted, self.blocked = False, True

  def update(self):
    self.granted, self.blocked = False, True


class FakePid:
  def __init__(self):
    self.i, self.f = 0.0, 0.0


class FakeLongControl:
  def __init__(self):
    self.pid = FakePid()
    self.running = True

  def update(self):
    self.pid.i = self.pid.i + 1.0 if self.running else 0.0


def fake_module(test, name, **attrs):
  module = types.ModuleType(name)
  for key, value in attrs.items():
    setattr(module, key, value)
  patcher = mock.patch.dict(sys.modules, {name: module})
  patcher.start()
  test.addCleanup(patcher.stop)


class TestWarmStart(unittest.TestCase):

  def test_permission_is_held_through_start_up_only(self):
    grant = type("LateralGrant", (FakeGrant,), {})
    fake_module(self, "opendbc.car.rivian.lateral_grant", LateralGrant=grant)
    warm_start.lateral_permission(True)
    g = grant()
    for _ in range(warm_start.START_UP_FRAMES):
      g.update()
      self.assertEqual((g.granted, g.blocked), (True, False))
    g.update()
    self.assertEqual((g.granted, g.blocked), (False, True))

  def test_integrator_follows_the_log_and_keeps_resets(self):
    control = type("LongControl", (FakeLongControl,), {})
    fake_module(self, "openpilot.selfdrive.controls.lib.longcontrol", LongControl=control)
    warm_start.long_integrator({"i": [0.1, 0.2, 0.3]})
    c = control()
    seen = []
    for running in (True, True, False, True, True):
      c.running = running
      c.update()
      seen.append(c.pid.i)
    self.assertEqual(seen, [0.1, 0.2, 0.0, 1.0, 2.0])

  def test_hooks_do_nothing_for_a_build_without_the_target(self):
    with mock.patch.object(warm_start.importlib, "import_module", side_effect=ImportError):
      warm_start.lateral_permission(True)
      warm_start.long_integrator({"i": [0.0]})
      self.assertFalse(warm_start.after_init("missing.module", "Missing", lambda _: None))


class FakeBudget:
  def __init__(self):
    self.history = collections.deque(maxlen=4)

  def push(self, angle):
    self.history.append(angle)


class FakeController:
  def __init__(self):
    self.lat_active_last, self.torque_active, self.angle_active, self.apply_angle_last = False, False, False, 0.0
    self.rate_budget = FakeBudget()


class TestSteerChannelStart(unittest.TestCase):
  def test_channel_and_last_angle_come_from_the_log(self):
    controller = type("ExternalController", (FakeController,), {})
    fake_module(self, "opendbc.car.rivian.ext_controller", ExternalController=controller)
    warm_start.steer_channel({"torque": False, "angle": 12.5})
    c = controller()
    self.assertEqual((c.lat_active_last, c.torque_active, c.angle_active, c.apply_angle_last), (True, False, True, 12.5))
    self.assertEqual(list(c.rate_budget.history), [12.5] * 4)


@unittest.skipUnless(os.environ.get("RIVPILOT_GATE_PUBLIC_SEGMENT"), "set RIVPILOT_GATE_PUBLIC_SEGMENT=1 to replay a public segment (built tree and network)")
class TestPublicSegment(unittest.TestCase):
  """A real replay of a public recording of this car: a stock truck steered through the torque overlay, with
  the car's own cruise control. The recording carries a platform name from before the platform was renamed."""
  SEGMENT = "https://commadataci.blob.core.windows.net/openpilotci/regen5FCAC896BBE/2025-04-08--23-13-35/0/rlog.zst"

  @classmethod
  def setUpClass(cls):
    cls.dir = tempfile.TemporaryDirectory()
    cls.addClassCleanup(cls.dir.cleanup)
    d = Path(cls.dir.name)
    scenario = {"kind": "control", "segments": [cls.SEGMENT], "window": [16895, 16935]}
    (d / "manifest.json").write_text(json.dumps({"version": 1, "name": "public", "defaults": {"pre_roll_s": 10, "post_roll_s": 1}, "scenarios": [
      {**scenario, "id": "public-rivian", "fingerprint": "RIVIAN_R1"}, {**scenario, "id": "public-rivian-wrong-car", "fingerprint": "NOT_THIS_CAR"}]}))
    with contextlib.redirect_stdout(io.StringIO()):
      cls.code = run.main(["--manifest", str(d / "manifest.json"), "--baseline", str(run.ROOT), "--candidate", str(run.ROOT),
                           "--out", str(d / "out"), "--jobs", "2"])
    cls.data = json.loads((d / "out" / "report.json").read_text())
    cls.results = {r["id"]: r for r in cls.data["results"]}
    cls.work = d / "out" / "work"

  def test_a_build_against_itself_passes_and_compares_what_went_on_the_wire(self):
    result = self.results["public-rivian"]
    self.assertEqual((result["verdict"], result["validity"], result["moved"]), ("PASS", "PASS", []))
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
    self.assertEqual((self.code, self.data["verdict"], self.data["counts"]["pass"], self.data["counts"]["not_run"]), (2, "NOT RUN", 1, 1))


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
  def decode(self, *frames):
    series = worker.Series("out")
    wire = worker.WireDecoder(PROFILE, "fake", dbc=FakeDBC("STEER"))
    wire.decode(series, 1.0, frames)
    return [list(row[1:]) for row in series.rows.get("steer", [])], wire

  def test_frames_are_read_with_their_enable_and_whether_they_are_sound(self):
    rows, wire = self.decode(frame(1, 40), frame(0, 41), frame(2, 42), frame(3, 43), frame(1, 44, checksum=0), frame(1, 45, length=5),
                             frame(1, 46, address=0x999), frame(1, 47, src=2))
    self.assertEqual(wire.columns(), {"steer": ["enable", "cmd", "ok"]})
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


def new_replay(directory, car_params=None):
  replay = object.__new__(worker.Replay)
  replay.Params = lambda: FakeParams(directory)
  replay.car_params = dict(car_params or {})
  replay.given = {}
  replay.replayed_fingerprint = None
  return replay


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

  def test_the_other_processes_get_cards_copy_and_never_the_engines(self):
    replay = new_replay(self.dir, {"CarParams": b"cp of card", "CarParamsSP": b"sp of card"})
    written = []
    real = worker.write_atomic

    def engine_copy(rc, pm, msgs, fingerprint):
      (self.dir / "CarParams").write_bytes(b"cp of the engine")
    engine_copy.__name__ = worker.ENGINE_CAR_PARAMS_CALLBACK
    other = mock.Mock(__name__="another_callback")
    with mock.patch.object(worker, "write_atomic", side_effect=lambda path, data: (written.append(Path(path).name), real(path, data))):
      replay.car_params_init("controlsd", engine_copy)(None, None, None, None)
      replay.car_params_init("plannerd", other)(None, None, None, None)
      replay.car_params_init("radard", None)(None, None, None, None)
    self.assertEqual((self.dir / "CarParams").read_bytes(), b"cp of card")
    self.assertEqual((self.dir / "CarParamsSP").read_bytes(), b"sp of card")
    self.assertEqual(written[:2], ["CarParamsSP", "CarParams"])  # CarParams last: the processes wait for that one
    other.assert_called_once()
    expected = {"CarParams": worker.digest(b"cp of card"), "CarParamsSP": worker.digest(b"sp of card")}
    self.assertEqual(replay.given, {"controlsd": expected, "plannerd": expected, "radard": expected})

  def test_the_engine_names_its_callback_as_expected(self):
    try:
      from openpilot.selfdrive.test.process_replay import process_replay
    except Exception as e:
      self.skipTest(f"the replay engine does not import here: {e}")
    self.assertTrue(callable(getattr(process_replay, worker.ENGINE_CAR_PARAMS_CALLBACK, None)))

  def test_no_process_starts_without_cards_copy(self):
    replay = new_replay(self.dir)
    with self.assertRaisesRegex(RuntimeError, "controlsd would start without the CarParams of the replayed card"):
      replay.car_params_init("controlsd", None)(None, None, None, None)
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
    with contextlib.ExitStack() as stack:
      for name, value in patches.items():
        stack.enter_context(mock.patch.object(worker, name, **value))
      ok = worker.run(job)
    return ok, out, json.loads((out / "meta.json").read_text())

  def test_a_failed_replay_leaves_an_error_and_nothing_older(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    cases = {
      "the recording cannot be read": ({"load_messages": {"side_effect": OSError("no log for XXXXXXXXXXX000001")}}, "OSError: no log for [VIN]"),
      "no CAN": ({"load_messages": {"return_value": []}}, "RuntimeError: no CAN in the replay range"),
      "no DBC": ({"load_messages": {"return_value": [can]}, "car_identity": {"return_value": ("brand", "CAR", "CAR", None, "ODDVIN123")}},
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

  def test_the_identification_number_of_the_recording_is_kept_out_of_what_is_written(self):
    can = types.SimpleNamespace(which=lambda: "can", logMonoTime=0)
    ok, out, meta = self.run_job(load_messages={"return_value": [can]}, car_identity={"return_value": ("brand", "CAR", "CAR", "dbc", "ODDVIN123")},
                                 WireDecoder={"side_effect": RuntimeError("card said ODDVIN123 is not known")})
    self.assertEqual((ok, meta["error"]), (False, "RuntimeError: card said [redacted] is not known"))
    self.assertNotIn("ODDVIN123", (out / "meta.json").read_text())


if __name__ == "__main__":
  unittest.main()
