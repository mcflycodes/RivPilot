"""Shadow telemetry is observational: baseline parity, independent Assist replay and wire contract."""
import base64
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from .test_sla import MessageRig, MPH, STEP, DT_MDL, speed_limit_assist
from .shadow_trace import trace, digest
from openpilot.cereal import custom
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import shadow
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode, Policy

HERE = Path(__file__).parent


class TestShadow(unittest.TestCase):
  def rig(self, mode=Mode.warning):
    r = MessageRig("setUp")
    r.setUp()
    self.addCleanup(r.doCleanups)
    r.sla.params.put("SpeedLimitMode", int(mode))
    r.sla.enabled = mode == Mode.assist
    r.sla.frame = 0
    return r

  def test_differential_pinned_main_targets(self):
    baseline = json.loads((HERE / "shadow_main_digest.json").read_text())
    self.assertEqual(baseline["base"], "2335943d9d65e7e9e8afcf8625773f3e92b58b71")
    for mode in Mode:
      frames, _samples = trace(mode)
      with self.subTest(mode=mode):
        self.assertEqual(len(frames), baseline["traces"][mode.name]["frames"])
        self.assertEqual(digest(frames), baseline["traces"][mode.name]["sha256"])

  def test_shadow_equals_assist_on_identical_inputs_every_mode(self):
    assist, _samples = trace(Mode.assist)
    for mode in Mode:
      _actual, samples = trace(mode)
      self.assertTrue({1, 2}.issubset({s["appliedSource"] for s in samples}))
      for i, (frame, sample) in enumerate(zip(assist, samples, strict=True)):
        self.assertTrue(sample["valid"], (mode, i, sample))
        self.assertFalse(sample["fault"], (mode, i))
        self.assertEqual(float(sample["vTarget"]).hex(), frame[0], (mode, i))

  def test_wire_fields_hold_grace_cap_and_intent(self):
    r = self.rig()
    r.sm["liveMapDataSP"].speedLimit = 45 * MPH
    r.drive(DT_MDL, 50, 60., engaged=False)
    r.drive(DT_MDL, 50)
    self.assertEqual(r.planner.sla_shadow_sample["intent"], "engagementCeiling")
    r.drive(1., 50)
    self.assertLess(r.planner.sla_shadow_sample["holdProgress"], 2.)
    self.assertEqual(r.planner.sla_shadow_sample["candidateSource"], 2)
    self.assertAlmostEqual(r.planner.sla_shadow_sample["candidateLimit"] / MPH, 45.)
    r.drive(STEP, 50)
    s = r.planner.sla_shadow_sample
    self.assertTrue(s["fresh"] and s["mayRaise"] and s["supported"])
    self.assertEqual(s["appliedSource"], 2)
    self.assertAlmostEqual(s["appliedLimit"] / MPH, 45.)
    self.assertEqual(s["holdProgress"], 2.)
    self.assertGreater(s["solutionExpiryMonoTime"], int(r.now * 1e9))
    self.assertEqual(s["solutionExpiryMonoTime"], r.sm["liveMapDataSP"].solutionExpiryMonoTime)
    last_good = r.now
    r.freeze()
    r.drive(DT_MDL, 50)
    s = r.planner.sla_shadow_sample
    self.assertFalse(s["fresh"])
    self.assertTrue(s["lossGrace"])
    deadline = s["graceDeadlineMonoTime"]
    self.assertEqual(deadline, int((last_good + 2.) * 1e9))
    for _ in range(20):
      r.drive(DT_MDL, 50)
      self.assertEqual(r.planner.sla_shadow_sample["graceDeadlineMonoTime"], deadline)
    r.drive(STEP, 50)
    s = r.planner.sla_shadow_sample
    self.assertTrue(s["lossCap"])
    self.assertFalse(s["lossGrace"] or s["mayRaise"])
    self.assertEqual(s["appliedSource"], 0)
    self.assertAlmostEqual(s["cappedValue"] / MPH, 51.75)
    message = custom.LongitudinalPlanSP.new_message()
    shadow.publish(r.planner, message.speedLimit.assist)
    with custom.LongitudinalPlanSP.from_bytes(message.to_bytes()) as wire:
      self.assertEqual(wire.speedLimit.assist.shadow.version, 2)
      self.assertAlmostEqual(wire.speedLimit.assist.shadow.vTarget / MPH, 51.75, places=4)
      self.assertTrue(wire.speedLimit.assist.shadow.lossCap)
    r.drive(DT_MDL, 50, 59.)
    self.assertFalse(r.planner.sla_shadow_sample["manualLock"])
    self.assertEqual(r.planner.sla_shadow_sample["intent"], "selectionCeiling")
    r.drive(STEP, 50)
    self.assertFalse(r.planner.sla_shadow_sample["manualLock"])
    self.assertEqual(r.planner.sla_shadow_sample["intent"], "none")
    r.sm["carState"].buttonEvents = [SimpleNamespace(type=speed_limit_assist.ButtonType.decelCruise, pressed=True)]
    r.drive(DT_MDL, 50)
    self.assertEqual(r.planner.sla_shadow_sample["intent"], "selectionCeiling")
    r.sm["carState"].buttonEvents = [SimpleNamespace(type=speed_limit_assist.ButtonType.resumeCruise, pressed=False)]
    r.drive(DT_MDL, 50)
    self.assertFalse(r.planner.sla_shadow_sample["manualLock"])
    self.assertEqual(r.planner.sla_shadow_sample["intent"], "resumeCeiling")
    r.sm["carState"].buttonEvents = []
    r.drive(DT_MDL, 50, engaged=False)
    self.assertFalse(r.planner.sla_shadow_sample["manualLock"] or r.planner.sla_shadow_sample["lossCap"])
    r.drive(DT_MDL, 50)
    r.sm["carState"].buttonEvents = [SimpleNamespace(type=speed_limit_assist.ButtonType.resumeCruise, pressed=False)]
    r.drive(DT_MDL, 50, 70.)
    self.assertEqual(r.planner.sla_shadow_sample["intent"], "resumeCeiling")
    self.assertFalse(r.planner.sla_shadow_sample["manualLock"])
    r.sm["carState"].buttonEvents = []
    r.sla.params.put("SpeedLimitPolicy", int(Policy.combined))
    r.planner.resolver.policy = int(Policy.combined)
    r.sm["carStateSP"].speedLimit = 35 * MPH
    r.drive(STEP, 50)
    sample = r.planner.sla_shadow_sample
    self.assertEqual(sample["candidateSource"], 1)
    self.assertEqual(sample["appliedSource"], 1)
    self.assertAlmostEqual(sample["candidateLimit"] / MPH, 35.)
    self.assertFalse(sample["mayRaise"])

  def test_computation_fault_does_not_change_control_or_settings(self):
    for mode in Mode:
      r = self.rig(mode)
      r.sm["liveMapDataSP"].speedLimit = 45 * MPH
      r.drive(DT_MDL, 50, 60., engaged=False)
      expected = r.drive(STEP, 50)[1]
      params = dict(r.sla.params.v)
      r.planner.sla_shadow.sla.params.put("SpeedLimitMode", int(Mode.off))
      self.assertEqual(r.sla.params.v, params)
      with mock.patch.object(shadow.Shadow, "update", side_effect=RuntimeError("telemetry only")), \
           mock.patch.object(shadow, "log_exception", side_effect=RuntimeError("logging unavailable")):
        for _ in range(5):
          self.assertAlmostEqual(r.drive(DT_MDL, 50)[1], expected)
          self.assertTrue(r.planner.sla_shadow_sample["fault"])
          self.assertFalse(r.planner.sla_shadow_sample["valid"])
      self.assertEqual(r.sla.params.v, params)
      r.drive(STEP, 50)
      self.assertFalse(r.planner.sla_shadow_sample["valid"])
      r.drive(DT_MDL, 50, engaged=False)
      r.drive(STEP, 50)
      self.assertTrue(r.planner.sla_shadow_sample["valid"])
      with mock.patch.object(r.planner.sla_shadow.sla, "update", side_effect=RuntimeError("contained shadow SLA fault")):
        self.assertAlmostEqual(r.drive(DT_MDL, 50)[1], expected)
        self.assertTrue(r.planner.sla_shadow_sample["fault"])
        self.assertFalse(r.planner.sla_shadow_sample["valid"])
      r.doCleanups()

  def test_planner_publishes_shadow_every_frame_in_every_mode(self):
    for mode in Mode:
      r = self.rig(mode)
      r.sm.all_checks = lambda **kwargs: True
      for component in (r.planner.scc.vision, r.planner.scc.map, r.planner.scc.curve):
        component.state = 0
        component.is_enabled = component.is_active = False
        component.current_lat_acc = component.max_pred_lat_acc = component.lat_accel_target = 0.
      r.planner.scc.governor.load = r.planner.scc.governor.ceiling = 0.
      r.planner.scc.governor.is_active = False
      r.planner.e2e_alerts_helper = SimpleNamespace(green_light_alert=False, lead_depart_alert=False)
      for frame in range(140):
        if frame == 60:
          r.freeze()
        if frame == 121:
          r.mapd_publishing = True
        r.drive(DT_MDL, 50, set_by_hand=60. if frame == 110 else None, engaged=frame != 120)
        # All SLA publication fields accept numerical-library scalar inputs, not just the shadow minimum.
        for name in ("speed_limit", "speed_limit_last", "speed_limit_final", "speed_limit_final_last", "speed_limit_offset", "distance"):
          setattr(r.planner.resolver, name, np.float64(getattr(r.planner.resolver, name)))
        r.planner.resolver.source = np.int64(r.planner.resolver.source)
        r.sla.state = np.int64(r.sla.state)
        r.sla.is_enabled, r.sla.is_active = np.bool_(r.sla.is_enabled), np.bool_(r.sla.is_active)
        r.sla.reported_v_target, r.sla.output_a_target = np.float64(r.sla.reported_v_target), np.float64(r.sla.output_a_target)
        pm = mock.Mock()
        r.planner.publish_longitudinal_plan_sp(r.sm, pm)
        wire = pm.send.call_args.args[1].longitudinalPlanSP.speedLimit.assist.shadow
        self.assertEqual(wire.version, 2)
        self.assertTrue(wire.valid)
        self.assertEqual(r.planner.sla_shadow.sla.frame, r.sla.frame)
        self.assertAlmostEqual(wire.vTarget, r.planner.sla_shadow_sample["vTarget"], places=4)
        decoded = wire.to_dict()
        for name, expected in r.planner.sla_shadow_sample.items():
          if name in ("appliedSource", "candidateSource"):
            expected = ("none", "car", "map")[int(expected)]
          elif name == "state":
            expected = ("disabled", "inactive", "preActive", "pending", "adapting", "active")[int(expected)]
          if isinstance(expected, float):
            self.assertAlmostEqual(decoded[name], expected, places=4, msg=name)
          else:
            self.assertEqual(decoded[name], expected, name)
      r.doCleanups()

  def test_shadow_reuses_control_timestamps_despite_processing_delay(self):
    r = self.rig(Mode.assist)
    r.sla.frame = -1
    r.sla.is_metric = True  # Cached setting can precede a parameter change before the first model frame.
    update = shadow.Shadow.update
    def delayed(observer, *args):
      with mock.patch("time.monotonic", return_value=r.now + 100.):
        return update(observer, *args)
    with mock.patch.object(shadow.Shadow, "update", delayed):
      for _ in range(100):
        actual = r.drive(DT_MDL, 50)[1]
        s = r.planner.sla_shadow_sample
        self.assertTrue(s["valid"])
        self.assertAlmostEqual(s["vTarget"] / MPH, actual)
        self.assertEqual(r.planner.sla_shadow.fresh_limit.observed_at, r.planner.fresh_limit.observed_at)
        self.assertEqual(r.planner.sla_shadow.sla.frame, r.sla.frame)
        self.assertEqual(r.planner.sla_shadow.sla.is_metric, r.sla.is_metric)

  def test_unsupported_configuration_is_explicit_and_nonacting(self):
    r = self.rig()
    r.sla.rivpilot_supported = False
    self.assertAlmostEqual(r.drive(STEP, 50)[1], r.set_speed)
    sample = r.planner.sla_shadow_sample
    self.assertTrue(sample["valid"])
    self.assertFalse(sample["supported"])
    self.assertAlmostEqual(sample["vTarget"] / MPH, r.set_speed)
    self.assertFalse(hasattr(r.planner, "sla_shadow"))

  def test_hypothetical_planner_preserves_independent_lowering_sources(self):
    r = self.rig(Mode.warning)
    r.drive(STEP, 50)
    # Fixtures intentionally share idle objects: replace the vision stand-in for this source test.
    r.planner.scc.vision = SimpleNamespace(output_v_target=20 * MPH, output_a_target=0.)
    self.assertAlmostEqual(r.drive(DT_MDL, 50)[1], 20.)
    sample = r.planner.sla_shadow_sample
    self.assertAlmostEqual(sample["slaTarget"] / MPH, 68.)
    self.assertAlmostEqual(sample["vTarget"] / MPH, 20.)
    self.assertAlmostEqual(r.planner.scc.vision.output_v_target / MPH, 20.)
    # A broken telemetry-only arbitration input is contained, with the actual target intact.
    shadow.arbitrate(r.planner, None)
    self.assertTrue(r.planner.sla_shadow_sample["fault"])
    self.assertFalse(r.planner.sla_shadow_sample["valid"])
    self.assertAlmostEqual(r.planner.output_v_target / MPH, 20.)

  def test_numpy_inputs_publish_without_fault(self):
    r = self.rig()
    r.drive(STEP, 50)
    for name in ("speed_limit", "speed_limit_final_last", "distance"):
      setattr(r.planner.resolver, name, np.float64(getattr(r.planner.resolver, name)))
    r.planner.resolver.source = np.int64(r.planner.resolver.source)
    r.planner.fresh_limit.observed_at = np.float64(r.now)
    r.sm["liveMapDataSP"].solutionExpiryMonoTime = np.uint64(r.sm["liveMapDataSP"].solutionExpiryMonoTime)
    shadow.observe(r.planner, r.sm, np.float64(50 * MPH), np.float64(0), np.float64(68 * MPH),
                   np.float64(68 * MPH), True, False)
    source = custom.LongitudinalPlanSP.LongitudinalPlanSource
    shadow.arbitrate(r.planner, {source.cruise: (68 * MPH, 0.), source.sccVision: (np.float64(20 * MPH), 0.)})
    sample = r.planner.sla_shadow_sample
    for name, value in sample.items():
      self.assertIn(type(value), (float, int, bool, str), (name, type(value)))
    message = custom.LongitudinalPlanSP.new_message()
    shadow.publish(r.planner, message.speedLimit.assist)
    with custom.LongitudinalPlanSP.from_bytes(message.to_bytes()) as wire:
      self.assertTrue(wire.speedLimit.assist.shadow.valid)
      self.assertFalse(wire.speedLimit.assist.shadow.fault)
      self.assertAlmostEqual(wire.speedLimit.assist.shadow.vTarget / MPH, 20., places=4)
    r.sla.rivpilot_supported = False
    shadow.observe(r.planner, r.sm, 0., 0., np.float64(30.), 30., True, False)
    shadow.publish(r.planner, message.speedLimit.assist)
    self.assertTrue(message.speedLimit.assist.shadow.valid)
    self.assertEqual(message.speedLimit.assist.shadow.vTarget, 30.)

  def test_bad_publication_keeps_control_fields_and_marks_fault(self):
    plan = custom.LongitudinalPlanSP.new_message()
    plan.speedLimit.assist.vTarget = 23.
    planner = SimpleNamespace(sla_shadow_sample={"version": 1, "vTarget": object()})
    shadow.publish(planner, plan.speedLimit.assist)
    self.assertEqual(plan.speedLimit.assist.vTarget, 23.)
    self.assertTrue(plan.speedLimit.assist.shadow.fault)
    self.assertFalse(plan.speedLimit.assist.shadow.valid)
    self.assertEqual(plan.speedLimit.assist.shadow.vTarget, 0.)

  def test_real_fault_invalid_until_disengagement(self):
    for mode in Mode:
      for limit, selection in ((75, 68.), (45, 60.)):
        r = self.rig(mode)
        r.sm["liveMapDataSP"].speedLimit = limit * MPH
        r.drive(DT_MDL, 50, selection, engaged=False)
        r.drive(STEP, 50)
        with mock.patch.object(r.planner.resolver, "update", side_effect=RuntimeError("transient")):
          for _ in range(10):
            r.drive(DT_MDL, 50)
            self.assertFalse(r.planner.sla_shadow_sample["valid"])
            self.assertTrue(r.planner.sla_shadow_sample["fault"])
            self.assertEqual(r.planner.sla_shadow_sample["faultReason"], "realC8")
            self.assertEqual(r.planner.sla_shadow.sla.frame, r.sla.frame)
        for _ in range(100):
          r.drive(DT_MDL, 50)
          self.assertFalse(r.planner.sla_shadow_sample["valid"])
          self.assertEqual(r.planner.sla_shadow_sample["faultReason"], "realC8")
          self.assertEqual(r.planner.sla_shadow.sla.frame, r.sla.frame)
        # Cached units may have changed while the invalid observer was paused.
        r.sla.params.put("IsMetric", True)
        r.sla.is_metric = True
        r.drive(DT_MDL, 50, engaged=False)
        self.assertEqual(r.planner.sla_shadow.sla.is_metric, r.sla.is_metric)
        self.assertFalse(r.planner.sla_shadow_sample["valid"])
        self.assertEqual(r.planner.sla_shadow_sample["faultReason"], "resyncing")
        r.drive(STEP, 50)
        self.assertTrue(r.planner.sla_shadow_sample["valid"])
        self.assertAlmostEqual(r.planner.sla_shadow_sample["vTarget"] / MPH, min(r.set_speed, 85, limit * 1.15))
        r.doCleanups()

  def test_reengagement_resync_framewise(self):
    def replay(mode, scenario, reference=False):
      r = self.rig(mode)
      rows = []

      def limit(value):
        r.sm["liveMapDataSP"].speedLimit = value * MPH

      def step(count, selection=None, engaged=True):
        for i in range(count):
          actual = r.drive(DT_MDL, 50, selection if i == 0 else None, engaged=engaged)[1]
          rows.append((actual, dict(r.planner.sla_shadow_sample)))

      def fault(count):
        if scenario == "shadow_only" and reference:
          step(count)
        else:
          target = r.planner.sla_shadow.sla if scenario == "shadow_only" else r.planner.resolver
          with mock.patch.object(target, "update", side_effect=RuntimeError("resync regression")):
            step(count)

      limit(55 if scenario == "hold" else 75)
      step(1, 68., engaged=False)
      step(80)
      if scenario == "hold":
        limit(75)
        step(20)
      if scenario == "manual_lock":
        step(1, 30.)
        step(10)
      fault(1 if scenario == "shadow_only" else 10)
      if scenario == "repeated":
        step(20)
        fault(3)
      step(100)
      step(1, engaged=False)
      reset = len(rows) - 1
      step(100)
      limit(45)
      step(80)
      r.doCleanups()
      return rows, reset

    for scenario in ("hold", "manual_lock", "repeated", "shadow_only", "applied"):
      actual, reset = replay(Mode.assist, scenario, reference=True)
      for mode in Mode:
        rows, other_reset = replay(mode, scenario)
        self.assertEqual(reset, other_reset)
        for i, ((target, _), (_, sample)) in enumerate(zip(actual, rows, strict=True)):
          if sample["valid"]:
            self.assertAlmostEqual(sample["vTarget"] / MPH, target, places=7, msg=(scenario, mode, i))
          if reset <= i < reset + 40:
            self.assertFalse(sample["valid"], (scenario, mode, i))
            self.assertEqual(sample["faultReason"], "resyncing")
            self.assertTrue(sample["fault"])
        self.assertTrue(rows[reset + 60][1]["valid"], (scenario, mode))
        message = custom.LongitudinalPlanSP.new_message()
        shadow.publish(SimpleNamespace(sla_shadow_sample=rows[reset][1]), message.speedLimit.assist)
        self.assertEqual(str(message.speedLimit.assist.shadow.faultReason), "resyncing")

  def test_resync_needs_map_authority_and_uninterrupted_driver_history(self):
    r = self.rig()
    r.sm["liveMapDataSP"].speedLimit = 45 * MPH
    r.drive(STEP, 50, 68.)
    with mock.patch.object(r.planner.resolver, "update", side_effect=RuntimeError("reset")):
      r.drive(DT_MDL, 50)
    r.drive(DT_MDL, 50, engaged=False)
    r.sm["liveMapDataSP"].speedLimit = 0.
    r.sla.params.put("SpeedLimitPolicy", int(Policy.combined))
    r.planner.resolver.policy = int(Policy.combined)
    r.sm["carStateSP"].speedLimit = 65 * MPH
    r.drive(STEP, 50)
    self.assertFalse(r.planner.sla_shadow_sample["valid"])
    self.assertEqual(r.planner.sla_shadow_sample["faultReason"], "resyncing")
    self.assertEqual(r.planner.sla_shadow_sample["appliedSource"], 1)
    r.sm["carStateSP"].speedLimit = 0.
    r.sm["liveMapDataSP"].speedLimit = 75 * MPH
    update = r.planner.update_targets
    with mock.patch.object(r.planner, "update_targets", side_effect=lambda sm, v, a, _cruise: update(sm, v, a, 0.)):
      r.drive(STEP, 50)
    self.assertFalse(r.planner.sla_shadow_sample["valid"])
    r.drive(DT_MDL, 50, 30.)  # Manual ceiling change before convergence, without a manual lock.
    r.drive(STEP, 50)
    self.assertTrue(r.planner.sla_shadow_sample["valid"])
    self.assertFalse(r.planner.sla_shadow_sample["manualLock"])
    self.assertAlmostEqual(r.planner.sla_shadow_sample["vTarget"] / MPH, 30.)
    r.drive(DT_MDL, 50, engaged=False)
    for _ in range(35):
      r.drive(DT_MDL, 50, 80.)
      self.assertTrue(r.planner.sla_shadow_sample["valid"])
      self.assertAlmostEqual(r.planner.sla_shadow_sample["vTarget"] / MPH, 80.)
      self.assertAlmostEqual(r.planner.sla_shadow.sla.output_v_target / MPH, 85.)
    r.drive(STEP, 50)
    self.assertAlmostEqual(r.planner.sla_shadow_sample["vTarget"] / MPH, 80.)
    with mock.patch.object(r.planner.resolver, "update", side_effect=RuntimeError("again")):
      r.drive(DT_MDL, 50)
    r.drive(STEP, 50, engaged=False)
    r.drive(DT_MDL, 50)
    self.assertTrue(r.planner.sla_shadow_sample["valid"])  # Qualified offroad cap applies on the first Resume frame.
    r.drive(STEP, 50)
    self.assertTrue(r.planner.sla_shadow_sample["valid"])

  def test_publish_only_changes_shadow(self):
    plan = custom.LongitudinalPlanSP.new_message()
    assist = plan.speedLimit.assist
    assist.state, assist.enabled, assist.active = "active", True, True
    assist.vTarget, assist.aTarget = 23., -1.5
    before = assist.to_dict()
    shadow.publish(SimpleNamespace(sla_shadow_sample={"version": 1, "valid": True, "vTarget": 30.}), assist)
    after = assist.to_dict()
    after.pop("shadow")
    self.assertEqual(after, before)
    self.assertEqual(assist.shadow.vTarget, 30.)

  def test_shadow_fault_log_context(self):
    r = self.rig()
    r.drive(STEP, 50)
    with mock.patch.object(r.planner.sla_shadow.sla, "update", side_effect=RuntimeError("shadow")), \
         mock.patch.object(shadow.assist_safety, "log_exception") as log:
      r.drive(DT_MDL, 50)
    self.assertEqual(log.call_args.args[1], "SLA shadow C8 failed closed")
    self.assertEqual(r.planner.sla_shadow.sla.frame, r.sla.frame)
    self.assertEqual(r.planner.sla_shadow_sample["faultReason"], "shadowC8")
    r.drive(STEP, 50)
    self.assertFalse(r.planner.sla_shadow_sample["valid"])
    self.assertEqual(r.planner.sla_shadow_sample["faultReason"], "shadowC8")

  def test_schema_append_only_and_old_log_absence(self):
    schema = custom.LongitudinalPlanSP.SpeedLimit.Assist.schema
    fields = ("state", "enabled", "active", "vTarget", "aTarget", "shadow", "heldTarget", "effectiveTargetValid", "appliedLimit", "stale",
              "signConfirmed", "signConfirmedRaise")
    self.assertEqual({name: f.proto.ordinal.explicit for name, f in schema.fields.items()}, dict(zip(fields, range(12), strict=True)))
    names = ("version", "valid", "supported", "vTarget", "fresh", "solutionExpiryMonoTime", "graceDeadlineMonoTime", "mayRaise", "appliedLimit",
             "appliedSource", "lossGrace", "lossCap", "cappedValue", "manualLock", "intent", "candidateLimit",
             "candidateSource", "holdProgress", "fault", "state", "slaTarget", "faultReason")
    shadow_schema = custom.LongitudinalPlanSP.SpeedLimit.Assist.ShadowDecision.schema
    self.assertEqual({name: f.proto.ordinal.explicit for name, f in shadow_schema.fields.items()}, dict(zip(names, range(22), strict=True)))
    data = base64.b64decode((HERE / "shadow_old_message.txt").read_text())
    with custom.LongitudinalPlanSP.from_bytes(data) as old:
      self.assertEqual(old.speedLimit.assist.vTarget, 23.)
      self.assertTrue(old.speedLimit.assist.active)
      self.assertEqual(old.speedLimit.assist.shadow.version, 0)
      self.assertFalse(old.speedLimit.assist.shadow.valid)
