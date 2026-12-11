"""Round-three review repros: identity, uncertainty, noise, lead relevance and brake timing."""
from dataclasses import replace

import numpy as np
import pytest

from .test_combined_audit import rig, lead, drive, press, trajectory, T
from .test_combined_speed import control
from .test_combined_r12 import arb
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import map_corroboration as mc
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import controller as ctl
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC
from tools.rivpilot.osm.lookup import LookupResult, LookupStatus


def sign(node, distance):
  # Use the real classifier so the entire OSM -> evidence -> arbiter path is exercised.
  return mc.classify(LookupResult(LookupStatus.CONTROL_AHEAD,
                                 control=replace(control(kind='stop', distance=distance), node_id=node)))


def released_sign(monkeypatch):
  r = rig(monkeypatch, v=1.)
  r.evidence = sign(101, 3.)
  r.p.combined_speed.map.evidence = lambda now=None: r.evidence
  lead(r, 0., 0., present=False)
  trajectory(r.source['modelV2'], 1., .05, stop=False)
  assert r.advance()[1] and r.p.hold_stop
  press(r)
  assert r.p.combined_speed.output.go and not r.p.hold_stop
  return r


@pytest.mark.parametrize('before,after,speeds', [(-1.9, 1.9, [2., 1.]), (-6., 6., [1.])])
def test_new_sign_revokes_every_release_even_without_a_distance_jump(monkeypatch, before, after, speeds):
  r = released_sign(monkeypatch)
  r.evidence = sign(101, before)
  r.advance()
  for speed in speeds:
    r.source['carState'].vEgo = speed
    r.advance()
  r.evidence = sign(202, after)
  a, stop, _, _ = r.advance()
  state = r.p.combined_speed.arbiter.control
  assert stop and r.p.hold_stop and a <= 0.
  assert not any((state.released, state.driver_released, state.sign_released, state.go_latched))


@pytest.mark.parametrize('missing', [1, 10, 40])
@pytest.mark.parametrize('same', [True, False])
def test_unknown_frames_preserve_only_the_released_identity(monkeypatch, missing, same):
  r = released_sign(monkeypatch)
  r.source['carState'].vEgo = 2.
  r.advance()
  r.evidence = mc.UNKNOWN
  drive(r, missing)
  r.evidence = sign(101 if same else 202, 2.)  # mapped position error, even at the same distance
  r.source['carState'].vEgo = 1.3
  a, stop, _, _ = r.advance()
  assert stop is (not same) and r.p.hold_stop is (not same)
  assert a >= 0. if same else a <= 0.


@pytest.mark.parametrize('speed,frames', [(2., 41), (40., 8)])
def test_unknown_release_memory_is_bounded_by_time_and_travel(monkeypatch, speed, frames):
  r = released_sign(monkeypatch)
  r.source['carState'].vEgo = speed
  r.evidence = mc.UNKNOWN
  drive(r, frames)
  r.source['carState'].vEgo = 1.
  r.evidence = sign(101, 2.)
  a, stop, _, _ = r.advance()
  assert stop and r.p.hold_stop and a <= 0.


def test_same_node_large_position_correction_is_not_a_new_sign(monkeypatch):
  r = released_sign(monkeypatch)
  r.evidence = sign(101, -6.)
  r.advance()
  r.source['carState'].vEgo = 2.
  r.advance()
  r.evidence = sign(101, 6.)
  r.source['carState'].vEgo = 1.
  a, stop, _, _ = r.advance()
  assert not stop and not r.p.hold_stop and a >= 0.


@pytest.mark.parametrize('noise', [False, True])
def test_unadmitted_slowdown_with_noisy_adjacent_track_cannot_cap_cruise(monkeypatch, noise):
  r = rig(monkeypatch, v=21.5)
  r.source['carState'].vCruise = 65. * CV.MPH_TO_KPH
  r.p.mpc = DeterministicMPC(1.)
  md = r.source['modelV2']
  v, outputs = 21.5, []
  for frame in range(1200):
    r.source['carState'].vEgo = v
    # Settled non-stop forecast, so CLEAR correctly refuses this unrelated preference.
    md.velocity.x = np.linspace(v, 18., 33).tolist()[:25] + [18.] * 8
    md.position.x = (v * T).tolist()
    md.action.desiredAcceleration = -.65
    md.action.shouldStop = False
    lead(r, 80., v + (.01 if noise and frame % 2 else -.01))
    a, stop, authority, _ = r.advance()
    assert not stop and not authority
    outputs.append(a)
    v += a * DT_MDL
  assert v * CV.MS_TO_MPH >= 64.5
  # No cap / recovery sawtooth while the vehicle is below target.
  assert min(outputs[20:100]) > .1


@pytest.mark.parametrize('initial,gap', [(48., 80.), (55.8, 122.)])
def test_pulling_away_below_set_lead_cannot_keep_unrelated_48_mph_preference(monkeypatch, initial, gap):
  r = rig(monkeypatch, v=initial * CV.MPH_TO_MS)
  r.source['carState'].vCruise = 65. * CV.MPH_TO_KPH
  md = r.source['modelV2']
  v, lead_v, rows = initial * CV.MPH_TO_MS, 62.6 * CV.MPH_TO_MS, []
  for frame in range(1200):
    r.p.combined_speed.map.evidence = lambda now=None, frame=frame: mc.Evidence(arb.MapEvidence.UNKNOWN if frame < 8 else arb.MapEvidence.CLEAR)
    r.source['carState'].vEgo = v
    # A settled model preference at 48 with a biased initial model speed (P17).
    md.velocity.x = np.full(33, 48. * CV.MPH_TO_MS).tolist()
    md.position.x = (48. * CV.MPH_TO_MS * T).tolist()
    md.action.desiredAcceleration = -.7 if frame < 8 else -.1
    md.action.shouldStop = False
    lead(r, gap, lead_v)
    # The independent following candidate continues to enforce lead speed/gap.
    following = float(np.clip(.6 * (lead_v - v) + .05 * (gap - 3. * v), -2., 1.))
    r.p.mpc = DeterministicMPC(following)
    a, stop, authority, _ = r.advance()
    assert not stop
    rows.append((v * CV.MS_TO_MPH, a, authority))
    gap += (lead_v - v) * DT_MDL
    v = max(0., v + a * DT_MDL)
  assert any(row[2] for row in rows[:8])  # admitted before testing hand-back
  assert not rows[40][2]  # cannot keep the slower preference behind a pulling-away lead
  assert np.mean([mph for mph, _, _ in rows[-200:]]) >= 60.


def test_map_cache_keeps_osm_identity_when_holding_definite_evidence():
  mapper = mc.MapCorroboration(None, start_thread=False)
  mapper._definite = replace(sign(101, 2.), mono_time=100.)
  mapper._evidence = mc.UNKNOWN
  assert mapper.evidence(101.).control_id == 101



@pytest.mark.parametrize('gap,forecast,expected', [(80., 21.5, False), (80., 27., False), (200., 27., False)])
def test_receding_lead_outside_envelope_is_not_backing(gap, forecast, expected):
  from .test_combined_audit import radar
  assert ctl.lead_is_reason(radar(gap, 28.), 25., 29., forecast) is expected


def brake_trace(monkeypatch, combined, initial, brake):
  r = rig(monkeypatch, evidence=arb.MapEvidence.UNKNOWN, combined=combined, v=20.)
  r.p.mpc = DeterministicMPC(2.)
  md = r.source['modelV2']
  trajectory(md, 20., .3, stop=False)
  drive(r, 30)
  # Compare identical incoming acceleration and cruise states, including +1.52 entry.
  r.p.output_a_target = r.p.model_switch_prev_a = r.p.a_cruise = initial
  trajectory(md, 20., brake, stop=False)
  md.velocity.x = (20. + brake * T * .3).tolist()
  rows = drive(r, 60)
  return [initial] + [row[0] for row in rows]


@pytest.mark.parametrize('initial,brake', [(.9, -.5), (.9, -.59), (.9, -1.2), (1.52, -1.99)])
def test_on_brake_target_is_no_later_than_off(monkeypatch, initial, brake):
  on = brake_trace(monkeypatch, True, initial, brake)
  off = brake_trace(monkeypatch, False, initial, brake)
  reached_on = next(i for i, a in enumerate(on) if a <= brake + .02)
  reached_off = next(i for i, a in enumerate(off) if a <= brake + .02)
  assert reached_on <= reached_off + 1, (reached_on, reached_off, on[:12], off[:12])  # one 20 Hz frame epsilon
  assert next(i for i, a in enumerate(on) if a < 0.) <= next(i for i, a in enumerate(off) if a < 0.) + 1
  off_drop = max(a - b for a, b in zip(off, off[1:], strict=False))
  assert max(a - b for a, b in zip(on, on[1:], strict=False)) <= max(8. * DT_MDL, off_drop) + 1e-6


@pytest.mark.parametrize('brake', [-.05, -.5, -.59, -.6])
def test_any_model_brake_towards_confirmed_closing_radar_has_no_positive_output(monkeypatch, brake):
  r = rig(monkeypatch, v=25.)
  r.p.combined_speed.map.evidence = lambda now=None: mc.Evidence(arb.MapEvidence.CLEAR, highway='motorway')
  md = r.source['modelV2']
  trajectory(md, 25., .2, stop=False)
  drive(r, 30)
  r.p.mpc = DeterministicMPC(1.)
  trajectory(md, 25., brake, stop=False)
  md.velocity.x = np.full(33, 24.).tolist()  # settled forecast, not a strict stop
  lead(r, 80., 24.5)  # outside urgent guard: TTC=160 s, headway=3.2 s
  for frame in range(10):
    a, _, authority, _ = r.advance()
    assert a <= 0.  # entry may use the OFF-bounded 8 m/s^3 ramp
    if frame >= 3:
      assert a <= brake + 1e-6
    if brake > -.6:
      assert not authority  # transient lead braking must not latch the model preference
    assert r.p.combined_lead_guard_remaining == 0.  # no change to urgent guard semantics
  lead(r, 80., 24.85)  # retain through small noise, until <=0.1 m/s closing
  assert r.advance()[0] <= 0.  # taper at small closure, without allowing acceleration
  assert r.p.combined_speed.lead_braking
  for closure in [0., .15] * 5:
    lead(r, 80., 25. - closure)
    assert r.advance()[0] <= 0.  # one quiet frame cannot produce a brake/acceleration sawtooth
    assert r.p.combined_lead_brake_remaining > 0.
  lead(r, 0., 0., present=False)
  rows = drive(r, 50)
  if brake > -.6:
    assert not any(row[2] for row in rows)
    assert rows[-1][0] > .5  # recovery after track loss, even if the weak model brake persists
