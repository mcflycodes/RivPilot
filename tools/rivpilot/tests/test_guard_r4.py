"""History-independent OFF bound and secondary vision-phantom release."""
import numpy as np
import pytest

from .test_combined_lead_bound import _setup_combined, road_evidence, arb
from .test_combined_r5 import _stop_at, _model_go, Button
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost


@pytest.mark.parametrize('personality', ['relaxed', 'standard', 'aggressive'])
@pytest.mark.parametrize('raw', [-.15, .5])
def test_bound_against_continuously_fed_shadow_off(monkeypatch, personality, raw):
  p, sm = _setup_combined(monkeypatch, v_ego=29., raw=raw, lead=1.)
  p.model_controls_speed = False
  p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CLEAR, 'motorway')
  sm['selfdriveState'].personality = personality
  md = sm['modelV2']
  md.position.t = np.linspace(0., 10., 33).tolist()
  md.position.x = np.linspace(0., 270., 33).tolist()
  shadow = AccelBoost()
  for _ in range(100):
    shadow.update(sm, raw, 0.)
  # ON's reset initializes its plan filter to the new faster plan immediately;
  # OFF's continuously-fed plan filter still lags behind it.
  p.accel_boost.reset()
  md.position.x = np.linspace(0., 300., 33).tolist()
  lead = sm['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = True, 40., 24.
  for n in range(80):
    p.a_cruise = p.output_a_target = 1.
    if n % 7 == 0:
      p.accel_boost.reset()  # ON authority changes must not affect the proof
    off_model = shadow.update(sm, raw, 0.)
    p.update(sm)
    assert p.output_a_target <= off_model + 1e-7
    assert p.output_a_target <= raw + 1e-7


@pytest.mark.parametrize('release', ['plus', 'gas'])
@pytest.mark.parametrize('confirmed', [False, True])
def test_persistent_secondary_phantom_cannot_trap_release(monkeypatch, release, confirmed):
  p, sm = _setup_combined(monkeypatch, raw=-1., v_ego=15.)
  sm['radarState'].leadOne.present = False
  p.combined_speed.map.evidence = lambda now=None: road_evidence(arb.MapEvidence.CONTROL_AHEAD, 'residential')
  p.update(sm)
  _stop_at(p, sm, 'stop')
  lead = sm['radarState'].leadTwo
  lead.present, lead.dRel, lead.vLead, lead.radar = True, 10., 0., confirmed
  for _ in range(200):
    p.update(sm)
    assert p.hold_stop
  _model_go(sm)
  if release == 'plus':
    sm['carState'].buttonEvents = [{'type': int(Button.accelCruise), 'pressed': True}]
  else:
    sm['carState'].gasPressed = True
  for _ in range(200):
    p.update(sm)
    assert p.hold_stop == confirmed
    assert p.combined_speed.output.go != confirmed
