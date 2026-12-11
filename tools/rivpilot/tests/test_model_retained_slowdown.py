"""Report-derived episode shapes; no coordinates, route identifiers or drive traces."""
import numpy as np
import pytest

from . import host_env  # noqa: F401
from .test_combined_r12 import ClosedLoop, arb
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import speed_guard
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC


class LeadMPC(DeterministicMPC):
  def update(self, model, radar, personality):
    # A real solve refreshes its source every frame; the planner overwrites it
    # after selection. Preserve lead-source presence throughout the regression.
    self.source = DeterministicMPC.source


@pytest.mark.parametrize('speed,gap,receding,brake', [
  (24.3, 81., .65, -.164), (22.3, None, 0., -.407), (20.6, 105., .69, -.189),
])
def test_reported_clear_road_shapes_release_unbacked_model(monkeypatch, speed, gap, receding, brake):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  r.p.mpc = LeadMPC(1.)
  cs, md = r.source['carState'], r.source['modelV2']
  cs.vEgo, cs.vCruise = speed, 105.
  lead = r.source['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = gap is not None, gap or 0., speed + receding
  md.action.desiredAcceleration = brake
  md.position.x = np.linspace(0., speed * 10., 33).tolist()
  # A gently falling forecast, neither a settled preference nor a credible stop.
  md.velocity.x = np.linspace(speed, speed - 1., 33).tolist()
  r.p.combined_speed.arbiter.model_controls_speed = True
  for frame in range(240):
    a, stop, authority, _ = r.advance()
    assert not stop
    assert a <= max(r.p.mpc.a_solution[0], -3.5) + 1e-7
    if a < 0.:
      assert speed_guard.Reason.LEAD_CONSTRAINT not in r.p.guard.reasons
    if frame >= arb.CLEAR_DROP_FRAMES - 1:
      assert not authority
    if frame >= 40:
      assert a > 0.


@pytest.mark.parametrize('reason', ['closing', 'close_receding', 'mapped', 'unmapped', 'developing'])
def test_corroborated_model_braking_survives(monkeypatch, reason):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CONTROL_AHEAD if reason == 'mapped' else arb.MapEvidence.CLEAR)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.4
  md.velocity.x = np.linspace(20., 19., 33).tolist()
  lead = r.source['radarState'].leadOne
  if reason in ('closing', 'close_receding'):
    lead.present, lead.dRel, lead.vLead = True, 40., 18. if reason == 'closing' else 21.
  elif reason == 'unmapped':
    md.action.shouldStop = True
  elif reason == 'developing':
    md.velocity.x = np.linspace(20., 10., 33).tolist()
  for _ in range(80):
    a, _, authority, _ = r.advance()
    assert authority
    assert a <= -.4 + 1e-7


def test_backing_flicker_does_not_release_and_new_stop_preempts_expiry(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  md, lead = r.source['modelV2'], r.source['radarState'].leadOne
  md.action.desiredAcceleration = -.4
  lead.present, lead.dRel, lead.vLead = True, 30., 21.
  assert r.advance()[2]
  for _ in range(4):
    lead.dRel = 100.
    for _ in range(arb.CLEAR_DROP_FRAMES - 1):
      assert r.advance()[2]
    lead.dRel = 30.
    assert r.advance()[2]
  lead.present = False
  md.action.shouldStop = True
  for _ in range(40):
    assert r.advance()[2]


def test_distant_receding_lead_does_not_hide_remaining_unexplained_brake(monkeypatch):
  # Unknown coverage still trusts the model. Presence in the MPC source must not
  # conceal that unexplained slowdown from the existing driver alert.
  r = ClosedLoop(monkeypatch, arb.MapEvidence.UNKNOWN)
  r.p.mpc = LeadMPC(1.)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.2
  lead = r.source['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = True, 200., 25.
  for _ in range(200):
    r.advance()
    assert speed_guard.Reason.LEAD_CONSTRAINT not in r.p.guard.reasons
  assert r.p.guard.alert


@pytest.mark.parametrize('mpc', [-4., -2., -.4, 0., 1.])
def test_expiring_model_cannot_raise_target_above_lead_mpc(monkeypatch, mpc):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  r.p.mpc = LeadMPC(mpc)
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.2
  lead = r.source['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = True, 100., 25.
  r.p.combined_speed.arbiter.model_controls_speed = True
  for _ in range(100):
    a, _, _, _ = r.advance()
    assert a <= max(mpc, -3.5) + 1e-7
    if a < max(mpc, -3.5) - 1e-6:
      assert speed_guard.Reason.LEAD_CONSTRAINT not in r.p.guard.reasons


@pytest.mark.parametrize('highway', ['primary', 'motorway'])
@pytest.mark.parametrize('brake', [-.05, -.7, -1.5])
def test_sustained_action_alone_cannot_readmit_on_clear_road(monkeypatch, highway, brake):
  from .test_combined_r10 import road_evidence
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CLEAR, highway, r.t)
  md = r.source['modelV2']
  md.action.desiredAcceleration = brake
  md.position.x = np.linspace(0., 50., 33).tolist()
  md.velocity.x = [20.] * 33
  for _ in range(100):
    a, stop, authority, _ = r.advance()
    assert not authority and not stop and a >= 0.


def test_model_lead_backing_does_not_explain_a_lower_cruise_candidate(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  r.p.mpc = LeadMPC(1.)
  r.p.a_cruise = r.p.output_a_target = r.p.model_switch_prev_a = -1.
  r.source['modelV2'].action.desiredAcceleration = -.2
  lead = r.source['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = True, 40., 21.
  r.advance()
  assert r.p.final_limiter.winner == 'cruise'
  assert r.p.combined_speed.output.backing is arb.Backing.LEAD
  assert speed_guard.Reason.LEAD_CONSTRAINT not in r.p.guard.reasons


@pytest.mark.parametrize('coverage', [arb.MapEvidence.UNKNOWN, arb.MapEvidence.EXCLUDED, arb.MapEvidence.CLEAR])
def test_uncertain_coverage_lead_presence_blocks_reset_not_explanation(monkeypatch, coverage):
  r = ClosedLoop(monkeypatch, coverage)
  r.p.mpc = LeadMPC(1.)
  md, lead = r.source['modelV2'], r.source['radarState'].leadOne
  md.action.desiredAcceleration = -.04
  md.velocity.x = np.full(33, 20.).tolist()
  lead.present, lead.dRel, lead.vLead = True, 65., 20.4
  r.p.combined_speed.arbiter.model_controls_speed = True
  for frame in range(100):
    _, _, authority, _ = r.advance()
    assert speed_guard.Reason.LEAD_CONSTRAINT not in r.p.guard.reasons
    if coverage is not arb.MapEvidence.CLEAR:
      assert authority
    elif frame >= arb.CLEAR_DROP_FRAMES - 1:
      assert not authority
