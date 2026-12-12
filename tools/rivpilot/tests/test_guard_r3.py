"""Closing-rate hysteresis and stock-priority comfort regressions."""
import numpy as np
import pytest

from .test_combined_r14 import cruising
from .test_combined_lead_bound import _setup_combined, road_evidence, arb
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import controller


def sign_changes(values):
  signs = [np.sign(v) for v in values if abs(v) > .01]
  return sum(a != b for a, b in zip(signs, signs[1:], strict=False))


def test_settling_closed_loop(monkeypatch):
  r = cruising(monkeypatch)
  v, lead_v, gap = 29., 28.3, 50.
  rows = []
  for _ in range(1200):
    r.source['carState'].vEgo = v
    r.source['modelV2'].action.desiredAcceleration = -.15
    lead = r.source['radarState'].leadOne
    lead.present, lead.dRel, lead.vLead = True, gap, lead_v
    a, _, _, _ = r.advance()
    rows.append((a, r.p.combined_lead_guard_remaining > 1e-6))
    gap += (lead_v - v) * .05
    v += a * .05
  assert sign_changes([a for a, _ in rows]) <= 2
  assert sum(a[1] != b[1] for a, b in zip(rows, rows[1:], strict=False)) <= 2


@pytest.mark.parametrize('track', ['leadOne', 'leadTwo'])
def test_rate_hysteresis(monkeypatch, track):
  r = cruising(monkeypatch)
  r.source['carState'].vEgo = 29.
  r.source['modelV2'].action.desiredAcceleration = -.15
  lead = getattr(r.source['radarState'], track)
  lead.present, lead.dRel, lead.vLead = True, 50., 28.6
  r.advance()
  lead.vLead = 28.8
  for _ in range(40):
    r.advance()
    assert r.p.combined_lead_guard_remaining == pytest.approx(1.5)
  lead.vLead = 29.
  for _ in range(29):
    r.advance()
    assert r.p.combined_lead_guard_remaining > 0.
  r.advance()
  assert r.p.combined_lead_guard_remaining <= 1e-6


@pytest.mark.parametrize('raw,expected', [(-.15, -.15), (.5, .45)])
def test_entry_comfort_yields_to_stock(monkeypatch, raw, expected):
  p, sm = _setup_combined(monkeypatch, v_ego=29., raw=raw, lead=1.)
  p.model_controls_speed = False
  p.a_cruise = p.output_a_target = .5
  p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CLEAR, 'motorway')
  lead = sm['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = True, 40., 24.
  p.update(sm)
  assert p.output_a_target == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize('track', ['leadOne', 'leadTwo'])
def test_both_tracks_block_reset_and_stopped_departure(monkeypatch, track):
  p, sm = _setup_combined(monkeypatch, v_ego=20.)
  sm['radarState'].leadOne.present = sm['radarState'].leadTwo.present = False
  lead = getattr(sm['radarState'], track)
  lead.present, lead.dRel, lead.vLead, lead.radar = True, 10., 0., True
  inputs = controller.arbiter_inputs(sm, True, False, road_evidence(arb.MapEvidence.CLEAR, 'motorway'))
  assert inputs.lead_reason and inputs.lead_stopped_close


@pytest.mark.parametrize('track', ['leadOne', 'leadTwo'])
@pytest.mark.parametrize('missing', ['absent', 'nonfinite'])
def test_no_usable_track_keeps_short_hold(monkeypatch, track, missing):
  r = cruising(monkeypatch)
  r.source['carState'].vEgo = 29.
  r.source['modelV2'].action.desiredAcceleration = -.15
  lead = getattr(r.source['radarState'], track)
  lead.present, lead.dRel, lead.vLead = True, 50., 28.6
  r.advance()
  assert r.p.combined_lead_guard_remaining == pytest.approx(1.5)
  if missing == 'absent':
    lead.present = False
  else:
    lead.vLead = float('nan')
  for i in range(14):
    r.advance()
    assert r.p.combined_lead_guard_remaining == pytest.approx(.75 - (i + 1) * .05)
  r.advance()
  assert r.p.combined_lead_guard_remaining <= 1e-6
