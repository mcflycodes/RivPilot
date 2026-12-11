"""Affirmative-reset hand-back (supersedes round-6 settling) through the real planner/SubMaster and final selection."""
from unittest.mock import Mock

import pytest

from openpilot.cereal import messaging, custom
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup_combined, arb, Evidence


class Rig:
  def __init__(self, monkeypatch, evidence):
    self.p, self.source = _setup_combined(monkeypatch, raw=0., v_ego=20.)
    self.source['carState'].vCruise = 108.
    self.source['radarState'].leadOne.present = False
    self.source['selfdriveStateSP'] = custom.SelfdriveStateSP.new_message()
    self.p.combined_speed.map.evidence = lambda now=None: Evidence(evidence, 'signal' if evidence is arb.MapEvidence.CONTROL_AHEAD else '', 10.)
    monkeypatch.setattr(messaging, 'Poller', Mock)
    monkeypatch.setattr(messaging, 'sub_sock', lambda *a, **kw: Mock())
    self.services = ['carState', 'radarState', 'modelV2', 'controlsState', 'selfdriveState', 'vehicleParameters', 'selfdriveStateSP']
    self.sm = messaging.SubMaster(self.services)
    self.t = 100.

  def step(self, authority, stopped=False):
    self.t += .05
    events = []
    for name in self.services:
      e = messaging.new_message(name)
      setattr(e, name, self.source[name])
      e.valid = True
      e.logMonoTime = int(self.t * 1e9)
      events.append(e.as_reader())
    self.sm.update_msgs(self.t, events)
    self.p.update(self.sm)
    msg = custom.LongitudinalPlanSP.new_message()
    self.p.combined_speed.publish(msg.combinedSpeed)
    assert msg.combinedSpeed.modelControls == self.p.model_controls_speed == authority
    assert self.p.output_should_stop == stopped
    assert self.p.output_a_target <= 1. + 1e-9
    return self.p.output_a_target


@pytest.mark.parametrize('evidence', [arb.MapEvidence.CLEAR, arb.MapEvidence.UNKNOWN, arb.MapEvidence.EXCLUDED])
def test_braking_persists_then_nonbraking_reset_hands_back_at_one_second(monkeypatch, evidence):
  r = Rig(monkeypatch, evidence)
  for _ in range(25):
    r.step(False)
  r.source['modelV2'].action.desiredAcceleration = -.4
  for _ in range(40):
    r.step(evidence is not arb.MapEvidence.CLEAR)
  r.source['modelV2'].action.desiredAcceleration = 0.
  for i in range(80):
    previous = r.p.output_a_target
    accel = r.step(evidence is not arb.MapEvidence.CLEAR and i < 19)
    if i >= 19:
      assert accel <= previous + .05 + 1e-9  # normal hand-back jerk, every frame
  assert r.p.output_a_target > 0.


@pytest.mark.parametrize('renewal', ['stop', 'hard', 'fcw', 'continuing_decel'])
def test_new_stop_or_hard_request_reenters_immediately_after_reset(monkeypatch, renewal):
  r = Rig(monkeypatch, arb.MapEvidence.UNKNOWN)
  r.source['modelV2'].action.desiredAcceleration = -.4
  for _ in range(40):
    r.step(True)
  r.source['modelV2'].action.desiredAcceleration = 0.
  for i in range(20):
    r.step(i < 19)
  r.p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CLEAR)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.4
  if renewal == 'stop':
    md.action.shouldStop = True
    md.velocity.x = [0.] * 33
  elif renewal == 'hard':
    md.action.desiredAcceleration = -3.
  elif renewal == 'fcw':
    r.p.mpc.crash_cnt = 1
  else:
    md.velocity.x = [20. - j / 4. for j in range(33)]
  accel = r.step(True, stopped=renewal == 'stop')
  if renewal == 'hard':
    assert accel == pytest.approx(-3.)


@pytest.mark.parametrize('protection', ['control', 'lead', 'continuing_decel', 'recovering_tail'])
def test_only_corroborated_braking_is_retained(monkeypatch, protection):
  r = Rig(monkeypatch, arb.MapEvidence.CONTROL_AHEAD if protection == 'control' else arb.MapEvidence.CLEAR)
  r.source['modelV2'].action.desiredAcceleration = -.4
  if protection == 'lead':
    r.source['radarState'].leadOne.present = True
    r.source['radarState'].leadOne.dRel = 30.
  elif protection == 'continuing_decel':
    r.source['modelV2'].velocity.x = [20. - j / 16. for j in range(33)]
  elif protection == 'recovering_tail':
    r.source['modelV2'].velocity.x = [20. + j / 16. for j in range(33)]
  for _ in range(80):
    r.step(protection in ('control', 'lead'))


def test_mpc_brake_is_not_eased_during_handback(monkeypatch):
  from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC
  r = Rig(monkeypatch, arb.MapEvidence.UNKNOWN)
  r.source['modelV2'].action.desiredAcceleration = -.4
  for _ in range(20):
    r.step(True)
  r.source['modelV2'].action.desiredAcceleration = 0.
  for i in range(20):
    r.step(i < 19)
  r.p.mpc = DeterministicMPC(-3.)
  assert r.step(False) == pytest.approx(-3.)


def test_settling_uses_capped_target_not_driver_set_speed(monkeypatch):
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
  r = Rig(monkeypatch, arb.MapEvidence.CLEAR)
  monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets', lambda self, sm, v, a, cruise: (19., a))
  r.source['modelV2'].action.desiredAcceleration = -.4
  # A speed cap does not corroborate unrelated model braking on a clear road.
  for _ in range(40):
    r.step(False)
