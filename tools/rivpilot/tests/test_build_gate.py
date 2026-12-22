import collections
import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from tools.rivpilot.gate import compare, manifest, metrics, report, run
from tools.rivpilot.gate.inbuild import warm_start, worker
from tools.rivpilot.gate.metrics import Signals

HZ = 100
FAKE_WORKER = '''
import json, sys
from pathlib import Path
import numpy as np
job = json.loads(Path(sys.argv[1]).read_text())
out = Path(job["out_dir"])
if job["id"] == "broken":
  sys.exit(3)
t = np.arange(job["window"][0], job["window"][1], 0.01)
shift = 0.5 if "shifted" in Path.cwd().name else 0.0
arrays = {}
for prefix in ("log", "out"):
  arrays[f"{prefix}/carState/t"] = t
  arrays[f"{prefix}/carState/vEgo"] = np.full(len(t), 20.0)
  arrays[f"{prefix}/carControl/t"] = t
  arrays[f"{prefix}/carControl/latActive"] = np.ones(len(t))
  arrays[f"{prefix}/wire/angle/t"] = t
  arrays[f"{prefix}/wire/angle/enable"] = np.ones(len(t))
  arrays[f"{prefix}/wire/angle/cmd"] = np.full(len(t), 1.0 + (shift if prefix == "out" else 0.0))
np.savez_compressed(out / "signals.npz", **arrays)
(out / "meta.json").write_text(json.dumps({"status": "ok", "notes": [], "seconds": 0.1}))
'''


def series(arrays, prefix, name, t, **columns):
  arrays[f"{prefix}/{name}/t"] = t
  for column, values in columns.items():
    arrays[f"{prefix}/{name}/{column}"] = np.broadcast_to(np.asarray(values, dtype=float), t.shape).copy()


def drive(seconds=20.0, speed=20.0, wheel=0.0):
  """A recording of steady driving with the angle channel steering, replayed to the same thing."""
  t = np.arange(0.0, seconds, 1.0 / HZ)
  arrays = {}
  series(arrays, "log", "carState", t, vEgo=speed, aEgo=0.0, steeringAngleDeg=wheel, steeringRateDeg=0.0, brakePressed=0.0, steeringPressed=0.0,
         leftBlinker=0.0, rightBlinker=0.0)
  for prefix in ("log", "out"):
    series(arrays, prefix, "carControl", t, latActive=1.0, longActive=1.0, accel=0.0, curvature=0.0)
    series(arrays, prefix, "wire/angle", t, enable=1.0, cmd=wheel)
    series(arrays, prefix, "wire/torque", t, enable=0.0, cmd=0.0)
    series(arrays, prefix, "longitudinalPlan", t, aTarget=0.0)
    series(arrays, prefix, "radarState", t, **{"lead0.status": 0.0, "lead0.dRel": 0.0, "lead0.vRel": 0.0})
    series(arrays, prefix, "vehicleParameters", t, angleOffsetDeg=0.5, angleOffsetAverageDeg=0.5, steerRatio=15.0, stiffnessFactor=1.0)
  series(arrays, "log", "modelV2", t, laneLeftY=-1.8, laneRightY=1.8, laneLeftProb=0.9, laneRightProb=0.9)
  return t, arrays


def stop(brake_from=5.0, decel=2.0, speed=20.0, driver=False):
  """A recorded stop: steady speed, then a constant deceleration to rest, by the system or by the driver."""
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
  return t, arrays


def scenario(kind, t, **extra):
  return {"id": f"{kind}-1", "kind": kind, "segments": ["x"], "window": [float(t[0]), float(t[-1])], **extra}


def evaluate(sc, base, cand, declared=(), commits=None, strict=False, manifest_extra=None):
  return compare.evaluate(sc, manifest_extra or {}, Signals(base), Signals(cand), list(declared), commits, strict)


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
    ]
    for data in bad:
      with self.assertRaises(manifest.ManifestError):
        manifest.validate(data, Path("."))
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
    cand = {k: v.copy() for k, v in base.items()}
    cand["out/carControl/accel"] = base["out/carControl/accel"] * 0.5
    result = evaluate(scenario("red_light", t), base, cand)
    self.assertEqual(result["difference"], "FAIL")
    self.assertIn("accel_request_min", result["moved"])
    self.assertEqual(result["bounds"], "FAIL")
    self.assertIn("required_decel_peak", result["out_of_bounds"])
    self.assertEqual(result["existing"], [])

  def test_stronger_request_is_still_an_undeclared_change(self):
    t, base = stop(decel=1.5)
    cand = {k: v.copy() for k, v in base.items()}
    cand["out/carControl/accel"] = base["out/carControl/accel"] * 1.6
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
    cand = {k: v.copy() for k, v in base.items()}
    # the candidate starts braking four seconds before the driver had to
    early = (t >= 4.0) & (t < 8.0)
    cand["out/carControl/accel"] = np.where(early, -2.0, 0.0)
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

  def test_no_stop_in_the_window_is_skipped_not_passed(self):
    t, arrays = drive()
    result = evaluate(scenario("red_light", t), arrays, arrays)
    self.assertEqual(check(result, "required_decel_peak")["status"], "skipped")
    self.assertEqual(result["verdict"], "PASS")


class TestSteering(unittest.TestCase):
  def test_both_channels_off_below_the_limit(self):
    t, base = drive()
    cand = {k: v.copy() for k, v in base.items()}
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
    cand = {k: v.copy() for k, v in base.items()}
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
    cand = {k: v.copy() for k, v in base.items()}
    cand["out/wire/angle/cmd"] = base["out/wire/angle/cmd"] + 0.05
    self.assertEqual(evaluate(scenario("lane_keep", t), base, cand)["verdict"], "PASS")
    self.assertEqual(evaluate(scenario("control", t), base, cand)["verdict"], "FAIL")

  def test_tolerances_and_bounds_from_the_manifest(self):
    t, base = drive()
    cand = {k: v.copy() for k, v in base.items()}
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
    cand = {k: v.copy() for k, v in base.items()}
    cand["out/vehicleParameters/angleOffsetDeg"] = base["out/vehicleParameters/angleOffsetDeg"] + 0.4
    result = evaluate(scenario("lane_keep", t), base, cand)
    self.assertEqual(set(result["moved"]), {"angle_offset_deg_end", "angle_offset_diff_end"})

  def test_a_signal_only_one_build_has_counts_as_moved(self):
    t, base = drive()
    cand = {k: v.copy() for k, v in base.items()}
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


class TestReport(unittest.TestCase):
  def test_markdown_and_json(self):
    t, base = stop(decel=2.4)
    cand = {k: v.copy() for k, v in base.items()}
    cand["out/carControl/accel"] = base["out/carControl/accel"] * 0.5
    results = [evaluate(scenario("red_light", t), base, cand), {"id": "x", "kind": "crawl", "verdict": "NOT RUN", "error": "baseline: boom"}]
    builds = {"baseline": {"label": "a", "commit": "1", "dirty": False}, "candidate": {"label": "b", "commit": "2", "dirty": True}}
    data = {"verdict": "NOT RUN", "builds": builds,
            "manifest": {"name": "pack", "digest": "0"}, "warnings": ["the candidate changes the model"], "results": results,
            "counts": {"pass": 0, "fail": 1, "not_run": 1, "known_out_of_bounds": 0}}
    with tempfile.TemporaryDirectory() as d:
      json_path, md_path = report.write(data, Path(d))
      text = md_path.read_text()
      self.assertEqual(json.loads(json_path.read_text())["results"][0]["id"], "red_light-1")
    for expected in ("**NOT RUN**", "(modified tree)", "Warning: the candidate changes the model", "| red_light-1 | red_light | FAIL |",
                     "| x | crawl | NOT RUN |", "required_decel_peak", "baseline: boom"):
      self.assertIn(expected, text)


class TestRunner(unittest.TestCase):
  def setUp(self):
    self.dir = tempfile.TemporaryDirectory()
    self.addCleanup(self.dir.cleanup)
    root = Path(self.dir.name)
    for name in ("same", "same2", "shifted"):
      (root / name / ".venv" / "bin").mkdir(parents=True)
      python = root / name / ".venv" / "bin" / "python"
      python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
      python.chmod(0o755)
    (root / "fake").mkdir()
    (root / "fake" / "worker.py").write_text(FAKE_WORKER)
    (root / "fake" / "warm_start.py").write_text("")
    self.root = root
    patcher = mock.patch.object(run, "WORKER", root / "fake" / "worker.py")
    patcher.start()
    self.addCleanup(patcher.stop)

  def manifest(self, *ids):
    path = self.root / "manifest.json"
    path.write_text(json.dumps({"version": 1, "name": "t", "scenarios": [{"id": i, "kind": "lane_keep", "segments": ["x"], "window": [0, 5]} for i in ids]}))
    return str(path)

  def gate(self, candidate, *extra, ids=("one", "two")):
    out = self.root / "out"
    with contextlib.redirect_stdout(io.StringIO()):
      code = run.main(["--manifest", self.manifest(*ids), "--baseline", f"{self.root / 'same'}=old", "--candidate", f"{self.root / candidate}=new",
                       "--out", str(out), "--jobs", "2", *extra])
    return code, json.loads((out / "report.json").read_text())

  def test_identical_builds_pass(self):
    code, data = self.gate("same2")
    self.assertEqual((code, data["verdict"], data["counts"]["pass"]), (0, "PASS", 2))
    self.assertEqual(data["builds"]["candidate"]["label"], "new")
    self.assertTrue((self.root / "out" / "report.md").exists())
    self.assertFalse((self.root / "out" / "work" / "baseline" / "one" / "job.json").exists())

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
    self.assertIn("baseline", data["results"][1]["error"])

  def test_only_and_reuse(self):
    _, data = self.gate("same2", "--only", "tw*")
    self.assertEqual([r["id"] for r in data["results"]], ["two"])
    _, data = self.gate("same2", "--reuse")
    self.assertEqual(data["run"]["reused"], 2)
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
  SEGMENT = "https://commadataci.blob.core.windows.net/openpilotci/regen5FCAC896BBE/2025-04-08--23-13-35/0/rlog.zst"

  def test_a_build_against_itself_passes(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "manifest.json"
      path.write_text(json.dumps({"version": 1, "name": "public", "defaults": {"pre_roll_s": 10, "post_roll_s": 1}, "scenarios": [
        {"id": "public-rivian", "kind": "control", "segments": [self.SEGMENT], "window": [16895, 16935]}]}))
      with contextlib.redirect_stdout(io.StringIO()):
        code = run.main(["--manifest", str(path), "--baseline", str(run.ROOT), "--candidate", str(run.ROOT), "--out", str(Path(d) / "out"), "--jobs", "2"])
      data = json.loads((Path(d) / "out" / "report.json").read_text())
    self.assertEqual((code, data["verdict"]), (0, "PASS"))
    result = data["results"][0]
    self.assertEqual(result["moved"], [])
    # the replay produced the planner, the radar and the learner
    compared = {m["metric"] for m in result["metrics"] if m["status"] == "same"}
    self.assertLessEqual({"plan_accel_min", "lead_present_share", "angle_offset_deg_end", "curvature_abs_peak"}, compared)


class TestWorkerHelpers(unittest.TestCase):
  def test_read_paths(self):
    msg = types.SimpleNamespace(lead=types.SimpleNamespace(present=True), lines=[types.SimpleNamespace(y=[0.5, 1.5])], probs=[0.25, 0.75])
    self.assertEqual(worker.read(msg, "lead.present|status"), 1.0)
    self.assertEqual(worker.read(msg, "lead.status|present"), 1.0)
    self.assertEqual(worker.read(msg, "lines[0].y[1]"), 1.5)
    self.assertEqual(worker.read(msg, "probs[1]"), 0.75)
    with self.assertRaises(AttributeError):
      worker.read(msg, "lead.status")


if __name__ == "__main__":
  unittest.main()
