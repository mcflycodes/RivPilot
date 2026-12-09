"""Closed-loop regressions from the combined-speed predictability audit (2026-12-09), combined ON.

Each case drives the real planner and SubMaster through `ClosedLoop` (deterministic MPC, ideal acceleration
integration), as the audit's probes did, and pins the behaviour the fixes established: a crawl is not a forced stop,
a far car holding our speed is no reason to keep the model's lower preference, a slowdown is admitted from coasting,
a release the model does not accept lapses, a mid-drive OFF flip lets the model straight back in, and a press during
invalid inputs is kept until the inputs are valid. OFF is proven unchanged by test_combined_off_trace.py.
"""
import numpy as np
import pytest

from . import host_env  # noqa: F401
from .test_combined_r12 import ClosedLoop, arb, Evidence  # first: the planner fixture stubs the acados solver
from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_planner import MODEL_SWITCH_JERK, MODEL_SWITCH_REFRESH_FRAMES
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import controller as ctl
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed import DeterministicMPC, _stop_at, _model_go
from opendbc.car import structs

ButtonType = structs.CarState.ButtonEvent.Type
T = np.linspace(0., 10., 33)


def trajectory(md, v0, a, stop=None):
  v = np.maximum(0., v0 + a * T)
  md.velocity.x = v.tolist()
  md.position.x = np.concatenate([[0.], np.cumsum((v[1:] + v[:-1]) / 2. * np.diff(T))]).tolist()
  md.action.desiredAcceleration = float(a)
  md.action.shouldStop = bool(stop) if stop is not None else bool(v[-1] == 0.)


def lead(r, gap, speed, present=True):
  track = r.source['radarState'].leadOne
  track.present = present
  track.dRel, track.vLead, track.vLeadK, track.radar, track.modelProb = gap, speed, speed, True, .95


def rig(monkeypatch, evidence=arb.MapEvidence.CLEAR, combined=True, v=20.):
  r = ClosedLoop(monkeypatch, evidence)
  r.source['carState'].vEgo = v
  r.source['carState'].standstill = v == 0.
  if not combined:
    r.p.params.combined = False
    r.p.model_controls_speed = True  # the stock planner starts with Autospeed in charge
  return r


def press(r, button=ButtonType.resumeCruise):
  r.source['carState'].buttonEvents = [structs.CarState.ButtonEvent(type=button, pressed=True)]
  out = r.advance()
  r.source['carState'].buttonEvents = []
  return out


def drive(r, frames):
  rows = []
  for _ in range(frames):
    a, stop, authority, reason = r.advance()
    rows.append((a, stop, authority, reason, r.p.hold_stop, r.p.combined_speed.output.go))
  return rows


# --- finding 1: a crawl at or below CREEP_V is not a forced stop ---------------------------------------------------------

@pytest.mark.parametrize('combined', [True, False])
def test_creeping_behind_a_moving_lead_is_not_a_stop(monkeypatch, combined):
  # P1: 1.2 m/s behind a lead creeping at 1.4 m/s, 6 m ahead; the model and the MPC both ask to keep creeping.
  r = rig(monkeypatch, combined=combined, v=1.2)
  lead(r, 6., 1.4)
  r.p.mpc = DeterministicMPC(.1)
  trajectory(r.source['modelV2'], 1.2, .05, stop=False)
  for a, stop, _, _, hold_stop, _ in drive(r, 40):
    assert not stop and not hold_stop
    assert a >= 0.


def queue_run(monkeypatch, combined, lead_profile, seconds=30., v0=3.):
  """Stop-and-go queue: an ideal car-following law gives the model action and the MPC seam the same request."""
  r = rig(monkeypatch, combined=combined, v=v0)
  md = r.source['modelV2']
  v, x_lead, x_ego, a, out = v0, 12., 0., 0., []
  for i in range(int(seconds / DT_MDL)):
    t = i * DT_MDL
    v_lead = lead_profile(t)
    x_lead += v_lead * DT_MDL
    gap = x_lead - x_ego
    a_follow = float(np.clip(1.2 * (v_lead - v) + .25 * (gap - (3. + 1.4 * v)), -2.5, 1.))
    r.source['carState'].vEgo = v
    r.source['carState'].standstill = v < .01
    r.source['carState'].aEgo = a
    lead(r, gap, v_lead)
    r.p.mpc = DeterministicMPC(a_follow)
    trajectory(md, v, a_follow)
    md.action.shouldStop = bool(md.action.shouldStop or (v < .5 and v_lead < .5))
    a, stop, _, _ = r.advance()
    x_ego += v * DT_MDL
    v = max(0., v + a * DT_MDL)
    out.append({'t': t, 'v': v, 'a': a, 'stop': stop, 'hold': r.p.hold_stop, 'gap': gap})
  return out


def test_stop_and_go_queue_creeps_as_stock_does(monkeypatch):
  # P2: the lead brakes to a stop, waits, creeps at 1 m/s for 8 s, then pulls away. ON must not turn the creep
  # phase into a held stop, and must keep the stock spacing.
  def profile(t):
    if t < 3.:
      return 3.
    if t < 6.:
      return 3. * (6. - t) / 3.
    if t < 10.:
      return 0.
    if t < 18.:
      return 1.
    return 4.
  on = queue_run(monkeypatch, True, profile)
  off = queue_run(monkeypatch, False, profile)
  creep_on = [o for o in on if 11. <= o['t'] < 18.]
  creep_off = [o for o in off if 11. <= o['t'] < 18.]
  assert sum(o['stop'] for o in creep_on) <= sum(o['stop'] for o in creep_off)
  assert not any(o['hold'] for o in creep_on)
  assert np.mean([o['v'] for o in creep_on]) >= np.mean([o['v'] for o in creep_off]) - .05
  assert min(o['gap'] for o in on) >= min(o['gap'] for o in off) - .01
  assert any(o['stop'] for o in on if 6. <= o['t'] < 10.)  # it does stop behind the stopped lead
  assert on[-1]['v'] > 2.


@pytest.mark.parametrize('combined', [True, False])
def test_should_stop_onset_matches_stock(monkeypatch, combined):
  # P13: on a stop approach, shouldStop comes from the model's own flag (here below 0.5 m/s), not from a hold at 1.5.
  r = rig(monkeypatch, combined=combined, v=8.)
  r.p.mpc = DeterministicMPC(1.)
  md = r.source['modelV2']
  v, first = 8., None
  for _ in range(200):
    r.source['carState'].vEgo = v
    r.source['carState'].standstill = v < .01
    trajectory(md, v, -1.2 if v > .05 else 0.)
    md.action.shouldStop = v < .5
    a, stop, _, _ = r.advance()
    if stop and first is None:
      first = v
    v = max(0., v + DT_MDL * a)
  assert first is not None and first < .5
  assert v < .05


def test_released_sign_creep_dip_does_not_rehold(monkeypatch):
  # P18: a stop sign released by the driver, a creep to 2 m/s, then a hesitation back to 1.3 m/s 5 m past the sign.
  r = rig(monkeypatch, evidence=arb.MapEvidence.CONTROL_AHEAD, v=0.)
  _stop_at(r.p, r.source, 'stop')
  lead(r, 60., 0., present=False)
  drive(r, 10)
  assert r.p.hold_stop and r.p.combined_speed.output.hold is arb.Hold.SIGN
  press(r)
  md = r.source['modelV2']
  r.p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CONTROL_AHEAD, 'stop', -5., True, 0., 'control_ahead', 60.)
  for v in [.5, 1., 1.6, 2., 2., 1.8, 1.4, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3]:
    r.source['carState'].vEgo = v
    r.source['carState'].standstill = False
    trajectory(md, v, .05 if v < 1.5 else .3, stop=False)
    md.position.x = (min(15., v * 10.) * T / 10.).tolist()  # a hesitant short plan while waiting for a gap
    a, stop, _, _ = r.advance()
    assert not stop and not r.p.hold_stop
    assert a >= 0.
  # once actually stopped again (cross traffic), the sign still within its window is a sign hold again
  r.source['carState'].vEgo = 0.
  r.source['carState'].standstill = True
  trajectory(md, 0., 0., stop=True)
  for _ in range(10):
    r.advance()
  assert r.p.hold_stop and r.p.combined_speed.output.hold is arb.Hold.SIGN


# --- finding 2: a far car holding our speed is not a reason -----------------------------------------------------------------

def preferred_run(monkeypatch, gap, lead_v, preferred=48., cruise=65., seconds=60.):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  r.p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CLEAR, '', 0., None, 0., 'clear', 60., 'primary')
  v = cruise * CV.MPH_TO_MS
  r.source['carState'].vCruise = cruise * CV.MPH_TO_KPH
  md = r.source['modelV2']
  r.p.mpc = DeterministicMPC(1.)
  rows = []
  for frame in range(int(seconds / DT_MDL)):
    r.source['carState'].vEgo = v
    r.source['carState'].aEgo = rows[-1][1] if rows else 0.
    lead(r, gap, lead_v(v))
    raw = -.7 if frame < 8 else float(np.clip((preferred * CV.MPH_TO_MS - v) * .2, -.1, .1))
    md.action.desiredAcceleration = raw
    md.action.shouldStop = False
    md.velocity.x = (.98 * v + .05 * np.sin(np.pi * T / 10.)).tolist()
    md.position.x = (.98 * v * T).tolist()
    a, stop, authority, _ = r.advance()
    assert not stop
    rows.append((v * CV.MS_TO_MPH, a, authority))
    v = max(0., v + a * DT_MDL)
  return rows


def test_far_lead_at_our_speed_does_not_keep_the_preference(monkeypatch):
  # P17/P10: 48-in-a-65 preference with a car 120 m ahead holding 65. The lead is no reason: hand back and recover.
  rows = preferred_run(monkeypatch, 120., lambda v: 65. * CV.MPH_TO_MS)
  assert rows[7][2]  # a real entry preceded the preference
  assert np.mean([mph for mph, _, _ in rows[-200:]]) >= 65. - .5
  assert sum(authority for _, _, authority in rows[-200:]) == 0


def test_closing_far_lead_is_still_a_reason(monkeypatch):
  # the same run with the far car 1 m/s slower: closing on it keeps the model's slowdown
  rows = preferred_run(monkeypatch, 120., lambda v: v - 1., seconds=20.)
  assert all(authority for _, _, authority in rows[8:])


def radar(gap, speed, present=True):
  return log.RadarState.new_message(leadOne={'present': present, 'dRel': gap, 'vLead': speed, 'radar': True}).as_reader()


@pytest.mark.parametrize('v_ego,gap,speed,reason', [
  (29., 120., 29., False),  # far, holding our speed
  (29., 120., 30., False),  # far, pulling away
  (29., 120., 28.4, True),  # far, closing by more than 0.5 m/s
  (29., 72., 29., True),  # inside 2.5 s headway
  (29., 73., 29., False),  # just outside it
  (2., 29., 2., True),  # the 30 m floor at low speed
  (2., 31., 2., False),
  (29., 10., 29., True),
  (29., 120., float('nan'), True),  # a lead without a finite speed counts as closing
  (29., float('nan'), 10., False),  # no finite gap: not a track
  (29., -1., 10., False),
])
def test_lead_is_reason(v_ego, gap, speed, reason):
  assert ctl.lead_is_reason(radar(gap, speed), v_ego) is reason
  assert ctl.lead_is_reason(radar(gap, speed, present=False), v_ego) is False


# --- finding 3: a slowdown is admitted from coasting ------------------------------------------------------------------------

@pytest.mark.parametrize('brake', [-.5, -1.2])
def test_slowdown_is_admitted_from_coasting_within_its_jerk_bound(monkeypatch, brake):
  # P9: cruise is accelerating (+0.9 m/s^2 at 20 m/s) when the model asks for a non-strict slowdown. The ramp to the
  # request starts at or below coasting, so it takes |request| / MODEL_SWITCH_JERK, not that plus the cruise ramp.
  r = rig(monkeypatch, v=20.)
  r.p.mpc = DeterministicMPC(1.)
  md = r.source['modelV2']
  trajectory(md, 20., .3, stop=False)
  rows = drive(r, 30)
  assert not rows[-1][2] and rows[-1][0] > .8  # cruise, accelerating
  trajectory(md, 20., brake, stop=False)
  md.velocity.x = (20. + brake * T * .3).tolist()  # a mild, unsettled slowdown with no stop in the plan
  rows = drive(r, 60)
  admitted = next(i for i, row in enumerate(rows) if row[2])
  assert admitted <= arb.ENTER_CONFIRM_FRAMES
  assert -MODEL_SWITCH_JERK * DT_MDL - 1e-9 <= rows[admitted][0] <= 0.
  reached = next(i for i, row in enumerate(rows) if row[0] <= brake + .02)
  assert reached <= admitted + int(np.ceil(-brake / (MODEL_SWITCH_JERK * DT_MDL))) + 1
  for before, after in zip(rows[admitted:reached], rows[admitted + 1:reached + 1], strict=False):
    assert after[0] >= before[0] - MODEL_SWITCH_JERK * DT_MDL - 1e-9  # never steeper than the switch jerk


# --- finding 4: a release the model does not accept lapses -----------------------------------------------------------------

@pytest.mark.parametrize('model_accel', [0., -.1, -.3])
def test_release_departs_or_expires(monkeypatch, model_accel):
  # P27: a resume press at a mapped sign while the model still asks for a slight brake with shouldStop.
  r = rig(monkeypatch, evidence=arb.MapEvidence.CONTROL_AHEAD, v=0.)
  _stop_at(r.p, r.source, 'stop')
  lead(r, 60., 0., present=False)
  r.source['modelV2'].action.desiredAcceleration = model_accel
  drive(r, 10)
  assert r.p.hold_stop
  press(r)
  rows = drive(r, arb.RELEASE_EXPIRE_FRAMES + 5)
  if model_accel >= 0.:
    # accepted: the speed goes back to cruise, which sets off
    assert not rows[0][2] and not rows[0][1] and not rows[0][4] and rows[0][5]
    assert rows[3][0] > 0.
    return
  # not accepted: the model keeps the speed and its request; the stop is never dropped and the truck never moves
  for a, stop, authority, _, _, _ in rows:
    assert authority and stop and a <= 0.
  assert all(go for _, _, _, _, _, go in rows[:arb.RELEASE_EXPIRE_FRAMES - 1])
  assert not rows[-1][5] and rows[-1][4]  # lapsed: held again, a fresh press is needed
  # a fresh press is a new release, which lapses again while the model objects
  press(r)
  assert r.p.combined_speed.output.go and not r.p.hold_stop
  rows = drive(r, arb.RELEASE_EXPIRE_FRAMES)
  assert not rows[-1][5] and rows[-1][4]
  # and one the model accepts departs at once
  r.source['modelV2'].action.desiredAcceleration = 0.
  press(r)
  a, stop, authority, _ = r.advance()
  assert not authority and not stop and not r.p.hold_stop


def test_model_go_is_accepted_at_once_so_it_never_expires(monkeypatch):
  r = rig(monkeypatch, evidence=arb.MapEvidence.CLEAR, v=0.)
  _stop_at(r.p, r.source, '')
  lead(r, 60., 0., present=False)
  drive(r, 10)
  _model_go(r.source)
  rows = drive(r, arb.RELEASE_EXPIRE_FRAMES + 10)
  released = next(i for i, row in enumerate(rows) if row[5])
  assert released == arb.GO_CONFIRM_FRAMES - 1
  for a, stop, authority, _, hold_stop, go in rows[released:]:
    assert go and not hold_stop and not stop and not authority and a > 0.


# --- finding 5: a mid-drive OFF flip lets the model straight back in ----------------------------------------------------------

def flip_off(r):
  r.p.params.combined = False
  return next(i for i in range(MODEL_SWITCH_REFRESH_FRAMES + 1) if (r.advance(), not r.p.combined_active)[1])


def test_off_flip_at_a_sign_hold_returns_the_model_at_once(monkeypatch):
  # P16: held at a mapped sign with the model asking to go; the setting is switched off at a standstill.
  r = rig(monkeypatch, evidence=arb.MapEvidence.CONTROL_AHEAD, v=0.)
  _stop_at(r.p, r.source, 'stop')
  lead(r, 60., 0., present=False)
  drive(r, 10)
  _model_go(r.source)
  drive(r, 10)
  assert r.p.hold_stop and r.p.model_controls_speed
  flip_off(r)
  assert not r.p.combined_active and not r.p.hold_stop
  assert r.p.model_controls_speed  # Autospeed, at any speed


def test_off_flip_after_a_low_speed_handback_returns_the_model_at_once(monkeypatch):
  # P3: the stop was released by the model's go and cruise has the speed at 0.5 m/s when the setting is switched off;
  # a brake request a moment later is the model's to make, as with Autospeed.
  r = rig(monkeypatch, evidence=arb.MapEvidence.CLEAR, v=0.)
  _stop_at(r.p, r.source, '')
  lead(r, 60., 0., present=False)
  drive(r, 10)
  _model_go(r.source)
  r.source['modelV2'].action.desiredAcceleration = .5
  drive(r, 8)
  assert not r.p.model_controls_speed and r.p.combined_speed.output.go
  r.source['carState'].vEgo = .5
  r.source['carState'].standstill = False
  flip_off(r)
  assert not r.p.combined_active and r.p.model_controls_speed
  trajectory(r.source['modelV2'], .5, -1.5, stop=True)
  rows = drive(r, 40)
  assert all(row[2] for row in rows)
  assert rows[0][0] <= 0.
  assert rows[-1][0] == pytest.approx(-1.5)


# --- finding 6: a press during invalid inputs is kept -------------------------------------------------------------------------

def advance_invalid(r, service):
  r.t += DT_MDL
  events = []
  for name in r.services:
    e = messaging.new_message(name)
    setattr(e, name, r.source[name])
    e.valid = name != service
    e.logMonoTime = int(r.t * 1e9)
    events.append(e.as_reader())
  r.sm.update_msgs(r.t, events)
  r.p.update(r.sm)
  return float(r.p.output_a_target), bool(r.p.output_should_stop), bool(r.p.model_controls_speed)


@pytest.mark.parametrize('bad', ['modelV2', 'radarState'])
@pytest.mark.parametrize('invalid_frames', [1, 10, arb.RELEASE_EXPIRE_FRAMES])
def test_press_during_invalid_inputs_is_kept_until_valid_or_lapses(monkeypatch, bad, invalid_frames):
  # P11: held at an unmapped stop with the model asking to go, but the model or radar message invalid.
  r = rig(monkeypatch, evidence=arb.MapEvidence.CLEAR, v=0.)
  _stop_at(r.p, r.source, '')
  lead(r, 60., 0., present=False)
  drive(r, 10)
  _model_go(r.source)
  for _ in range(10):
    a, stop, authority = advance_invalid(r, bad)
    assert stop and authority and a <= 0.  # an invalid model go releases nothing
  r.source['carState'].buttonEvents = [structs.CarState.ButtonEvent(type=ButtonType.resumeCruise, pressed=True)]
  for _ in range(invalid_frames):
    a, stop, authority = advance_invalid(r, bad)
    r.source['carState'].buttonEvents = []
    assert stop and authority and a <= 0. and r.p.hold_stop  # kept, with the stop, while the inputs are invalid
  a, stop, authority, _ = r.advance()
  if invalid_frames < arb.RELEASE_EXPIRE_FRAMES:
    assert r.p.combined_speed.output.go and not r.p.hold_stop and not stop and not authority
    return
  assert not r.p.combined_speed.output.go and r.p.hold_stop and stop and authority  # lapsed
  press(r)
  assert r.p.combined_speed.output.go and not r.p.hold_stop
