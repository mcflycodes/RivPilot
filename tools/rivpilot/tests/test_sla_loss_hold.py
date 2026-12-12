"""Loss and requalification regression: synthetic schedules, no private route data.

The half-second outage followed by a two-second reacquisition covers the observed
failure shape. Exact private log replay is kept outside the public repository.
"""
import ast
from contextlib import ExitStack
import random
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest
from unittest import mock

from .test_sla import DT_MDL, MPH, STEP, MessageRig
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import limit_freshness
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.sunnypilot.selfdrive.selfdrived import events


class TestLossHoldNotification(unittest.TestCase):
  def rig(self, limit=65., selection=80.):
    r = MessageRig("setUp")
    r.setUp()
    self.addCleanup(r.doCleanups)
    r.set_speed = selection
    r.sm["liveMapDataSP"].speedLimit = limit * MPH
    r.drive(STEP, 50)
    return r

  def test_half_second_flicker_requalifies_without_selection_step(self):
    for limit, selection in ((45., 25.), (65., 30.), (75., 30.), (65., 68.)):
      r = self.rig(limit, selection)
      before = r.planner.output_v_target
      r.freeze()
      for _ in range(10):
        self.assertAlmostEqual(r.drive(DT_MDL, 50)[1] * MPH, before)
      r.mapd_publishing = True
      recovered = [r.drive(DT_MDL, 50)[1] * MPH for _ in range(41)]
      for target in recovered:
        self.assertAlmostEqual(target, before)
      self.assertAlmostEqual(recovered[40], before)
      r.doCleanups()

  def test_random_flicker_no_large_drop_without_qualified_lower_limit(self):
    for seed in range(12):
      rng = random.Random(seed)
      r = self.rig()
      previous = r.planner.output_v_target
      candidate, since = 65., r.now - 2.
      for _ in range(300):
        # Independent observations: unavailable, same value, or a lower/higher map candidate.
        value = rng.choice((0., 25., 45., 65., 75.)) if rng.random() < .12 else candidate
        r.mapd_publishing = True
        r.sm["liveMapDataSP"].speedLimit = value * MPH
        r.sm["liveMapDataSP"].speedLimitValid = value > 0.
        target = r.drive(DT_MDL, 50)[1] * MPH
        if value != candidate or value == 0.:
          since = r.now
        qualified = value > 0. and r.now - since >= 2.
        if previous - target > 1e-8:
          self.assertTrue(qualified, (seed, r.now, value, previous, target))
          self.assertAlmostEqual(target, min(r.set_speed, 85., value * 1.15) * MPH)
        if not qualified:
          self.assertLessEqual(target, previous + 1e-8)
        candidate, previous = value, target
      r.doCleanups()

  def test_long_loss_holds_without_renewing_map_authority(self):
    r = self.rig()
    initial = r.planner.output_v_target
    values = []
    notifications = 0
    for frame in range(1000):
      r.freeze()
      if frame % 31 == 30:
        r.mapd_publishing = True  # single fresh frame cannot renew qualification
      target, notified = self.step(r)
      values.append(target * MPH)
      notifications += notified
    for target in values:
      self.assertAlmostEqual(target, initial)
    self.assertFalse(r.planner.fresh_limit.may_raise)
    self.assertEqual(notifications, 1)

  def test_stall_cannot_accumulate_a_target_step(self):
    r = self.rig()
    r.freeze()
    before = r.planner.output_v_target
    r.jump(600.)
    target = r.drive(DT_MDL, 50)[1] * MPH
    self.assertAlmostEqual(before, target)
    r.jump(600.)
    self.assertAlmostEqual(target, r.drive(DT_MDL, 50)[1] * MPH)

  def test_driver_forced_zero_and_independent_lowering_still_win(self):
    r = self.rig()
    r.freeze()
    r.drive(3., 50)
    r.tick()
    self.assertEqual(r.planner.update_targets(r.sm, 50 * MPH, 0., 0.)[0], 0.)
    r.planner.scc.vision.output_v_target = 10 * MPH
    self.assertAlmostEqual(r.drive(DT_MDL, 50)[1], 10.)
    r.planner.scc.vision.output_v_target = 255.
    self.assertAlmostEqual(r.drive(DT_MDL, 50, 29.)[1], 29.)
    self.assertIsNotNone(r.planner.fresh_limit.last_target)

  def test_shortened_hold_mutation_is_detected(self):
    r = self.rig()
    r.sm["liveMapDataSP"].speedLimit = 25 * MPH
    before = r.planner.output_v_target
    with mock.patch.object(limit_freshness, "HOLD", 0.):
      target = r.drive(DT_MDL, 50)[1] * MPH
      with self.assertRaises(AssertionError):
        self.assertLessEqual(before - target, 1e-8)

  def step(self, r):
    r.planner.events_sp.clear()  # production LongitudinalPlannerSP.update clears once per model frame
    result = r.drive(DT_MDL, 50)
    return result[1], custom.OnroadEventSP.EventName.speedLimitDataLost in r.planner.events_sp.names

  def test_single_notification_after_grace_and_only_rearm_after_qualification(self):
    r = self.rig()
    r.freeze()
    for _ in range(40):
      target, notify = self.step(r)
      self.assertAlmostEqual(target, 74.75)
      self.assertFalse(notify)
    self.assertTrue(self.step(r)[1])
    self.assertEqual(sum(self.step(r)[1] for _ in range(100)), 0)
    r.mapd_publishing = True
    self.assertEqual(sum(self.step(r)[1] for _ in range(20)), 0)
    r.freeze()  # unqualified return cannot restart notifications
    self.assertEqual(sum(self.step(r)[1] for _ in range(100)), 0)
    r.mapd_publishing = True
    for _ in range(41):
      self.step(r)
    r.freeze()
    self.assertEqual(sum(self.step(r)[1] for _ in range(40)), 0)
    self.assertTrue(self.step(r)[1])

  def test_dropout_silent_before_grace_then_notifies_if_still_unqualified(self):
    for count in (1, 10, 39, 40):
      r = self.rig()
      r.freeze()
      self.assertEqual(sum(self.step(r)[1] for _ in range(count)), 0)
      r.mapd_publishing = True
      notifications = 0
      for frame in range(60):
        target, notify = self.step(r)
        self.assertEqual(notify, count == 40 and frame == 0)
        notifications += notify
        self.assertAlmostEqual(target, 74.75)
      self.assertEqual(notifications, int(count == 40))
      r.doCleanups()

  def test_fresh_higher_and_lower_limits_wait_full_hold(self):
    for new_limit in (45., 75.):
      r = self.rig()
      r.freeze()
      for _ in range(80):
        self.step(r)
      r.sm['liveMapDataSP'].speedLimit = new_limit * MPH
      r.mapd_publishing = True
      for _ in range(40):
        self.assertAlmostEqual(self.step(r)[0], 74.75)
      self.assertAlmostEqual(self.step(r)[0], min(r.set_speed, 85., new_limit * 1.15))
      r.doCleanups()

  def test_warning_shadow_never_emits_real_loss_alert(self):
    r = self.rig()
    r.sla.params.put('SpeedLimitMode', int(Mode.warning))
    r.sla.frame = 0
    r.freeze()
    self.assertEqual(sum(self.step(r)[1] for _ in range(100)), 0)
    self.assertFalse(r.sla.is_active)

  def test_driver_change_ends_hold_without_rearming_same_limit(self):
    r = self.rig()
    r.freeze()
    for _ in range(80):
      self.step(r)
    self.assertAlmostEqual(r.drive(DT_MDL, 50, 31.)[1], 31.)
    self.assertIsNotNone(r.planner.fresh_limit.last_target)
    self.assertEqual(sum(self.step(r)[1] for _ in range(100)), 0)
    r.mapd_publishing = True
    for _ in range(100):
      self.assertAlmostEqual(self.step(r)[0], 31.)

  def test_alert_wire_units_default_and_chime_toggle(self):
    # Params uses its real key/type/default conversion with isolated storage, also on a native build.
    with tempfile.TemporaryDirectory() as tmp:
      params = Params(tmp)
      params.remove('SpeedLimitAssistLossChime')
      self.assertIs(params.get('SpeedLimitAssistLossChime', return_default=True), True)
      for setting in (None, False, True):
        if setting is not None:
          params.put_bool('SpeedLimitAssistLossChime', setting)
        self.assertIs(Params(tmp).get('SpeedLimitAssistLossChime', return_default=True), setting is not False)
        for metric, expected in ((False, '75 mph'), (True, '120 km/h')):
          r = self.rig()
          r.freeze()
          for _ in range(40):
            self.step(r)
          if setting is None:
            with mock.patch.object(r.planner.resolver, 'update', side_effect=RuntimeError('fault alert wire')):
              self.assertTrue(self.step(r)[1])
            self.assertFalse(r.sla.is_active)
          else:
            self.assertTrue(self.step(r)[1])
          r.sm.all_checks = lambda **kwargs: True
          for component in (r.planner.scc.vision, r.planner.scc.map, r.planner.scc.curve):
            component.state = 0
            component.is_enabled = component.is_active = False
            component.current_lat_acc = component.max_pred_lat_acc = component.lat_accel_target = 0.
          r.planner.scc.governor.load = r.planner.scc.governor.ceiling = 0.
          r.planner.scc.governor.is_active = False
          r.planner.e2e_alerts_helper = SimpleNamespace(green_light_alert=False, lead_depart_alert=False)
          pm = mock.Mock()
          r.planner.publish_longitudinal_plan_sp(r.sm, pm)
          with log.Event.from_bytes(pm.send.call_args.args[1].to_bytes()) as wire:
            plan = wire.longitudinalPlanSP
            self.assertAlmostEqual(plan.speedLimit.assist.heldTarget / MPH, 74.75, places=4)
            receiver = events.EventsSP()
            receiver.add_from_msg(plan.events)
            with mock.patch.object(events, 'PARAMS', params):
              alerts = receiver.create_alerts([events.ET.WARNING], [r.CP, r.sm['carState'], {'longitudinalPlanSP': plan}, metric, 0, None])
            alerts = [a for a in alerts if a.alert_type.startswith('speedLimitDataLost/')]
            self.assertEqual(len(alerts), 1)
            alert = alerts[0]
            self.assertEqual(alert.alert_text_1, f'Speed limit data lost, holding {expected}')
            self.assertEqual(alert.audible_alert, events.AudibleAlertSP.promptSingleLow if setting is not False else events.AudibleAlert.none)
            manager = AlertManager()
            # selfdrived sees one 20 Hz publication for five 100 Hz frames. It creates one continuous alert.
            for frame in range(500):
              if frame < 5:
                manager.add_many(frame, alerts)
              manager.process_alerts(frame, set())
              self.assertEqual(manager.current_alert is alert, frame <= 400)
          self.assertFalse(self.step(r)[1])
          r.doCleanups()

  def test_lead_braking_wins_in_normal_longitudinal_planner_while_holding(self):
    # Use the existing upstream test seam only for MPC output; run actual planner arbitration and SLA.
    solver = "openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.acados_ocp_solver_pyx"
    with mock.patch.dict("sys.modules", {solver: SimpleNamespace(AcadosOcpSolverCython=None)}):
      from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup, Source
    from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
    r = self.rig()
    r.freeze()
    r.drive(3., 50)
    actual_update_targets = LongitudinalPlannerSP.update_targets
    with ExitStack() as patches:
      patcher = SimpleNamespace(setattr=lambda obj, name, value: patches.enter_context(mock.patch.object(obj, name, value)))
      planner, sm = _setup(patcher, False, lead=-1.)
      patcher.setattr(LongitudinalPlannerSP, 'update_targets', actual_update_targets)
      for name in ('sla', 'resolver', 'scc', 'fresh_limit', 'events_sp'):
        setattr(planner, name, getattr(r.planner, name))
      for name in ('carControl', 'carStateSP', 'liveMapDataSP', 'gpsLocation'):
        sm[name] = r.sm[name]
      sm.alive, sm.valid, sm.recv_time = r.sm.alive, r.sm.valid, r.sm.recv_time
      sm['carState'].vCruise = sm['carState'].vCruiseCluster = 30 * MPH * 3.6
      before = planner.v_desired_filter.x
      planner.update(sm)
      self.assertAlmostEqual(planner.fresh_limit.last_target / MPH, 74.75)
      self.assertEqual(planner.mpc.source, Source.lead0)
      self.assertLess(planner.output_a_target, 0.)
      self.assertLess(planner.v_desired_filter.x, before)

  def test_combined_cruise_preserves_loss_hold_and_hard_model_braking(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup_combined, Source
    from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP, LongitudinalPlanSource
    from openpilot.selfdrive.controls.lib import longitudinal_planner

    r = self.rig()
    held = r.planner.output_v_target
    r.freeze()
    r.drive(3., 50)  # beyond loss grace, with the stored selection well below the held target
    self.assertIsNone(r.planner.fresh_limit.applied)
    actual_update_targets = LongitudinalPlannerSP.update_targets
    with ExitStack() as patches:
      patcher = SimpleNamespace(setattr=lambda obj, name, value: patches.enter_context(mock.patch.object(obj, name, value)))
      planner, sm = _setup_combined(patcher, raw=0., lead=1.)
      patcher.setattr(LongitudinalPlannerSP, 'update_targets', actual_update_targets)
      for name in ('sla', 'resolver', 'scc', 'fresh_limit', 'events_sp'):
        setattr(planner, name, getattr(r.planner, name))
      for name in ('carControl', 'carStateSP', 'liveMapDataSP', 'gpsLocation'):
        sm[name] = r.sm[name]
      sm.alive, sm.valid, sm.recv_time = dict(r.sm.alive), dict(r.sm.valid), r.sm.recv_time
      sm.alive['modelV2'] = sm.valid['modelV2'] = True
      sm['carState'].vCruise = sm['carState'].vCruiseCluster = 30 * MPH * 3.6
      cruise = patches.enter_context(mock.patch.object(longitudinal_planner, 'get_cruise_accel',
                                                       wraps=longitudinal_planner.get_cruise_accel))
      planner.update(sm)
      self.assertTrue(planner.combined_active)
      self.assertFalse(planner.model_controls_speed)
      self.assertEqual(planner.source, LongitudinalPlanSource.cruise)
      self.assertEqual(planner.mpc.source, Source.cruise)
      self.assertAlmostEqual(cruise.call_args.args[0], 30 * MPH, places=5)
      self.assertAlmostEqual(planner.fresh_limit.last_target, held)

      sm['modelV2'].action.desiredAcceleration = -3.
      planner.update(sm)
      self.assertTrue(planner.model_controls_speed)
      self.assertTrue(planner.combined_speed.output.hard)
      self.assertFalse(planner.model_switch_blending)
      self.assertEqual(planner.mpc.source, Source.e2e)
      self.assertAlmostEqual(planner.output_a_target, -3.)
      self.assertAlmostEqual(cruise.call_args.args[0], 30 * MPH, places=5)
      self.assertAlmostEqual(planner.fresh_limit.last_target, held)

  def test_loss_chime_reuses_single_play_low_sound(self):
    soundd = Path(__file__).resolve().parents[3] / 'openpilot/selfdrive/ui/soundd.py'
    tree = ast.parse(soundd.read_text())
    sounds = next(node.value for node in tree.body if isinstance(node, ast.AnnAssign)
                  and isinstance(node.target, ast.Name) and node.target.id == 'sound_list_sp')
    assert sounds is not None
    mapping = eval(compile(ast.Expression(sounds), str(soundd), 'eval'),
                   {'AudibleAlertSP': events.AudibleAlertSP, 'MAX_VOLUME': 1.})
    filename, play_count, _volume = mapping[events.AudibleAlertSP.promptSingleLow]
    self.assertEqual(filename, 'prompt_single_low.wav')
    self.assertEqual(play_count, 1)

  def test_fault_holds_previous_target_not_stored_selection_and_notifies_once(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import assist_safety
    for component in ('resolver', 'sla', 'ceiling'):
      r = self.rig()
      obj, method = (assist_safety, 'target_ceiling') if component == 'ceiling' else (getattr(r.planner, component), 'update')
      with mock.patch.object(obj, method, side_effect=RuntimeError('fault regression')):
        for frame in range(60):
          target, notify = self.step(r)
          self.assertAlmostEqual(target, 74.75)
          self.assertEqual(notify, frame == 0)
        r.tick()
        self.assertEqual(r.planner.update_targets(r.sm, 50 * MPH, 0., 0.)[0], 0.)
      r.freeze()
      for _ in range(60):
        target, notify = self.step(r)
        self.assertAlmostEqual(target, 74.75)
        self.assertFalse(notify)
      self.assertAlmostEqual(r.drive(DT_MDL, 50, 31.)[1], 31.)
      r.doCleanups()

  def test_car_limit_lowers_previous_target_without_stored_selection_cap(self):
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Policy
    r = self.rig()
    r.freeze()
    r.planner.resolver.policy = int(Policy.car_state_only)
    r.planner.resolver.params.put('SpeedLimitPolicy', int(Policy.car_state_only))
    for limit, target in ((65., 74.75), (55., 63.25), (75., 63.25)):
      r.sm['carStateSP'].speedLimit = limit * MPH
      self.assertAlmostEqual(r.drive(STEP, 50)[1], target)

  def test_outage_reengagement_uses_current_cruise_until_qualification_or_driver_choice(self):
    for finish in ('fresh', 'driver'):
      r = self.rig()
      r.freeze()
      r.drive(3., 65)
      r.drive(DT_MDL, 65, engaged=False)
      self.assertIsNone(r.planner.fresh_limit.last_target)
      r.sm['carState'].vEgoCluster = 65 * MPH
      for _ in range(100):
        self.assertAlmostEqual(r.drive(DT_MDL, 64)[1], 80.)
      # Do not track subsequent ego speed while waiting for data.
      r.sm['carState'].vEgoCluster = 45 * MPH
      self.assertAlmostEqual(r.drive(DT_MDL, 45)[1], 80.)
      r.tick()
      self.assertEqual(r.planner.update_targets(r.sm, 45 * MPH, 0., 0.)[0], 0.)
      if finish == 'fresh':
        r.mapd_publishing = True
        for _ in range(40):
          self.assertAlmostEqual(r.drive(DT_MDL, 45)[1], 80.)
        self.assertAlmostEqual(r.drive(DT_MDL, 45)[1], 74.75)
      else:
        self.assertAlmostEqual(r.drive(DT_MDL, 45, 31.)[1], 31.)
      r.doCleanups()

  def test_loss_alert_does_not_construct_params_in_callback(self):
    sm: Any = {'longitudinalPlanSP': SimpleNamespace(speedLimit=SimpleNamespace(assist=SimpleNamespace(heldTarget=65 * MPH)))}
    with mock.patch.object(events, 'Params', side_effect=AssertionError('Params constructed in callback')):
      alert = events.speed_limit_data_lost_alert(None, None, sm, False, 0, None)
    self.assertIn('65 mph', alert.alert_text_1)
