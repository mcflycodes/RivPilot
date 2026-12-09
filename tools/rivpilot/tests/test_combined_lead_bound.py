"""Closing lead admission and a stock-output upper bound; equal-speed drag stays refused."""
import numpy as np
import pytest

from . import host_env  # noqa: F401
from .test_combined_r14 import cruising
from .test_combined_r10 import road_evidence
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup_combined, arb
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import controller


@pytest.mark.parametrize('track', ['leadOne', 'leadTwo'])
@pytest.mark.parametrize('raw', [-1.2, -.2, -.05])
def test_closing_lead_admits_first_frame_without_easing(monkeypatch, track, raw):
  r = cruising(monkeypatch)
  r.source['carState'].vEgo = 29.
  lead = getattr(r.source['radarState'], track)
  lead.present, lead.dRel, lead.vLead = True, 40., 24.
  r.source['modelV2'].action.desiredAcceleration = raw
  for _ in range(30):
    a, _, authority, _ = r.advance()
    assert authority
    assert a <= raw + 1e-7
    assert not r.p.model_switch_blending


@pytest.mark.parametrize('track', ['leadOne', 'leadTwo'])
@pytest.mark.parametrize('closing,gap,near', [(.05, 20., False), (.2, 80., True), (10., 95., True), (1., 100., False),
                                            (0., 20., False), (-1., 20., False), (5., -1., False), (30., 40., True)])
def test_closing_envelope(monkeypatch, track, closing, gap, near):
  p, sm = _setup_combined(monkeypatch, v_ego=29.)
  sm['radarState'].leadOne.present = sm['radarState'].leadTwo.present = False
  lead = getattr(sm['radarState'], track)
  lead.present, lead.dRel, lead.vLead = True, gap, 29. - closing
  assert controller.closing_lead(sm, near=True) == near
  assert controller.closing_lead(sm) == (closing > 0.)


@pytest.mark.parametrize('mpc', [-3., -.5, 1.])
@pytest.mark.parametrize('raw', [-3., -1.2, -.05, 0., .5])
@pytest.mark.parametrize('previous', [-1., 0., .5])
def test_closing_final_command_never_exceeds_same_state_off(monkeypatch, mpc, raw, previous):
  outputs = []
  for enabled in (False, True):
    p, sm = _setup_combined(monkeypatch, v_ego=29., raw=raw, lead=mpc)
    p.params.combined = enabled
    p.combined_speed.read_params()
    p.model_controls_speed = not enabled
    p.a_cruise = p.output_a_target = p.model_switch_prev_a = previous
    p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CLEAR, 'motorway')
    # Far, slowly closing lead: outside the admission envelope, still subject to
    # the final invariant. Equal solver/filter/cruise/curve/boost initial states.
    lead = sm['radarState'].leadOne
    lead.present, lead.dRel, lead.vLead = True, 1000., 28.95
    p.accel_boost.bias_filter.x = .15
    sm['modelV2'].orientationRate.z = [0.1] * 33  # include a negative curve correction
    p.update(sm)
    outputs.append(float(p.output_a_target))
  assert outputs[1] <= outputs[0]
  assert outputs[1] <= 0.


@pytest.mark.parametrize('relative', [0., .05, 1.])
def test_equal_or_faster_lead_does_not_readmit_motorway_drag(monkeypatch, relative):
  r = cruising(monkeypatch)
  lead = r.source['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = True, 30., 20. + relative
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.2
  md.velocity.x = [19.] * 33
  md.position.x = np.linspace(0., 190., 33).tolist()
  for _ in range(100):
    a, _, authority, _ = r.advance()
    assert not authority and a > 0.
