"""Scoped closing-lead brake guard without an authority latch or post-lead drag."""
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from . import host_env  # noqa: F401
from .test_combined_r14 import cruising
from .test_combined_r10 import road_evidence
from .recorded_plan_loop import samples
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import _setup_combined, arb
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import controller


@pytest.mark.parametrize('track', ['leadOne', 'leadTwo'])
@pytest.mark.parametrize('raw', [-1.2, -.2, -.05])
def test_closing_lead_brakes_first_frame_without_authority(monkeypatch, track, raw):
  r = cruising(monkeypatch)
  r.source['carState'].vEgo = 29.
  lead = getattr(r.source['radarState'], track)
  lead.present, lead.dRel, lead.vLead = True, 40., 24.
  r.source['modelV2'].action.desiredAcceleration = raw
  for _ in range(30):
    a, _, authority, _ = r.advance()
    assert a <= raw + 1e-7
    if raw > -1.:
      assert not authority


@pytest.mark.parametrize('track', ['leadOne', 'leadTwo'])
@pytest.mark.parametrize('closing,gap,near', [(.05, 20., False), (.2, 40., False), (10., 95., True), (1., 100., False),
                                            (0., 20., False), (-1., 20., False), (5., -1., False), (30., 40., True)])
def test_closing_envelope(monkeypatch, track, closing, gap, near):
  p, sm = _setup_combined(monkeypatch, v_ego=29.)
  sm['radarState'].leadOne.present = sm['radarState'].leadTwo.present = False
  lead = getattr(sm['radarState'], track)
  lead.present, lead.dRel, lead.vLead = True, gap, 29. - closing
  assert controller.closing_lead(sm) == near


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
    # Inside the guard envelope: equal solver/filter/cruise/curve/boost states.
    lead = sm['radarState'].leadOne
    lead.present, lead.dRel, lead.vLead = True, 40., 24.
    p.accel_boost.bias_filter.x = .15
    sm['modelV2'].orientationRate.z = [0.1] * 33  # include a negative curve correction
    p.update(sm)
    outputs.append(float(p.output_a_target))
  assert outputs[1] <= outputs[0]
  assert outputs[1] <= max(0., previous - .05)  # comfort entry may remain positive only when OFF permits it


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


def post_lead_sample():
  # Speed-normalized shapes and demeaned noise only; no location/route/time metadata.
  path = Path(__file__).with_name('fixtures') / 'combined_post_lead_plan.json.gz'
  assert hashlib.sha256(path.read_bytes()).hexdigest() == '97d37fafa9b1871893855827aa7bd3e7a31e85dff0fd966345d7c9d30827a61a'
  return json.loads(gzip.decompress(path.read_bytes()))


@pytest.mark.parametrize('event', ['lane_change', 'pull_away', 'flicker'])
@pytest.mark.parametrize('sample', samples() + [post_lead_sample()], ids=lambda s: s['id'])
@pytest.mark.parametrize('preferred', [48., 55.])
def test_post_lead_noisy_recovery(monkeypatch, event, sample, preferred):
  r = cruising(monkeypatch)
  v = 65. * .44704
  md = r.source['modelV2']
  rows = []
  for n in range(600):
    r.source['carState'].vEgo = v
    i = n % len(sample['plans'])
    md.position.t = sample['times']
    md.position.x = (np.asarray(sample['plans'][i]['x']) * v).tolist()
    md.velocity.x = (np.asarray(sample['plans'][i]['v']) * v).tolist()
    md.action.desiredAcceleration = float(np.clip(.2 * (preferred * .44704 - v), -.1, .1)) + sample['action_noise'][i]
    lead = r.source['radarState'].leadOne
    lead.present = n < 100 or event == 'pull_away' or (event == 'flicker' and n < 120 and n % 4 != 0)
    lead.dRel, lead.vLead = 50., v - 2. if n < 100 else v + 1.
    a, _, authority, _ = r.advance()
    rows.append((v / .44704, authority))
    v = max(0., v + a * .05)
  assert not any(authority for _, authority in rows[140:])  # <=2 s after the event
  assert min(v for v, _ in rows[100:]) >= 60.
  assert np.mean([v for v, _ in rows[-200:]]) >= 64.5


def test_guard_dropout_hysteresis_and_release(monkeypatch):
  r = cruising(monkeypatch)
  r.source['carState'].vEgo = 29.
  md = r.source['modelV2']
  md.action.desiredAcceleration = -.1
  lead = r.source['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = True, 40., 24.
  assert r.advance()[0] <= -.1
  lead.present = False
  rows = [r.advance() for _ in range(40)]
  assert all(row[0] <= -.1 for row in rows[:14])
  assert rows[-1][0] > 0.
  assert not any(row[2] for row in rows)
  assert max(b[0] - a[0] for a, b in zip(rows, rows[1:], strict=False)) <= .05 + 1e-6


@pytest.mark.parametrize('closing,gap', [(.2, 40.), (1., 1000.), (0., 20.)])
def test_remote_or_noise_lead_does_not_apply_guard(monkeypatch, closing, gap):
  r = cruising(monkeypatch)
  r.source['carState'].vEgo = 20.
  r.source['modelV2'].action.desiredAcceleration = -.1
  lead = r.source['radarState'].leadOne
  lead.present, lead.dRel, lead.vLead = True, gap, 20. - closing
  assert r.advance()[0] > 0.
