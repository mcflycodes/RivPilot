"""Closed-loop regressions from the combined-speed predictability audit (2026-12-09), combined ON.

Each case drives the real planner and SubMaster through `ClosedLoop` (deterministic MPC, ideal acceleration
integration), as the audit's probes did, and pins the behaviour the fixes established: a crawl is not a forced stop,
a far car holding the set speed is no reason to keep the model's lower preference (a car below it is), a slowdown is admitted from coasting,
a release the model does not accept lapses, a mid-drive OFF flip lets the model straight back in, and a press during
invalid inputs is kept until the inputs are valid. OFF is proven unchanged by test_combined_off_trace.py.
"""
import numpy as np
import pytest

from . import host_env  # noqa: F401
from .test_combined_r12 import ClosedLoop, arb, Evidence  # first: the planner fixture stubs the acados solver
from .test_combined_r10 import road_evidence
from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_planner import COMBINED_STOP_JERK, MODEL_SWITCH_JERK, MODEL_SWITCH_REFRESH_FRAMES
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


def test_unreleased_sign_ahead_is_held_at_crawl_speed_and_its_release_is_remembered(monkeypatch):
  # review B2: 1 m/s, mapped stop sign 3 m ahead, no lead, no release, the model creeping (+0.05, no shouldStop): the
  # stop is held, as on the base tree, so the sign is not rolled through. After the driver's release a creep past it
  # that dips to 1.3 m/s is not held again even with the sign's mapped position reading 2 m ahead (P18 with position
  # error). The next sign (the distance jumps up) is an unreleased sign again and is held at a crawl.
  r = rig(monkeypatch, evidence=arb.MapEvidence.CONTROL_AHEAD, v=1.)
  lead(r, 60., 0., present=False)
  distance = [3.]
  r.p.combined_speed.map.evidence = lambda now=None: Evidence(arb.MapEvidence.CONTROL_AHEAD, 'stop', distance[0], True, 0., 'control_ahead', 60.)
  md = r.source['modelV2']
  trajectory(md, 1., .05, stop=False)
  for _ in range(10):
    a, stop, authority, _ = r.advance()
    assert stop and r.p.hold_stop and a <= 0. and authority
  assert r.p.combined_speed.output.hold is arb.Hold.SIGN
  press(r)
  assert r.p.combined_speed.output.go and not r.p.hold_stop
  for v, d in [(1.2, 2.5), (1.8, 2.), (2.2, 2.), (1.9, 2.), (1.4, 2.), (1.3, 2.), (1.3, 1.), (1.3, 1.)]:
    r.source['carState'].vEgo = v
    distance[0] = d
    trajectory(md, v, .05, stop=False)
    a, stop, _, _ = r.advance()
    assert not stop and not r.p.hold_stop and a >= 0.
  distance[0] = 25.  # a new control reported
  r.source['carState'].vEgo = 1.
  trajectory(md, 1., .05, stop=False)
  for _ in range(5):
    a, stop, _, _ = r.advance()
    distance[0] -= .05
  assert stop and r.p.hold_stop and a <= 0. and r.p.combined_speed.output.hold is arb.Hold.SIGN


def test_fresh_press_on_the_expiry_frame_is_a_new_release(monkeypatch):
  # review NB: a release the model does not accept lapses on its 40th frame; a '+' on that very frame is not swallowed
  r = rig(monkeypatch, evidence=arb.MapEvidence.CONTROL_AHEAD, v=0.)
  _stop_at(r.p, r.source, 'stop')
  lead(r, 60., 0., present=False)
  r.source['modelV2'].action.desiredAcceleration = -.1
  drive(r, 10)
  press(r)
  rows = drive(r, arb.RELEASE_EXPIRE_FRAMES - 1)
  assert rows[-1][5] and not rows[-1][4]
  press(r)  # the expiry frame
  assert r.p.combined_speed.output.go and not r.p.hold_stop
  rows = drive(r, 2)
  assert all(row[5] and not row[4] for row in rows)
  rows = drive(r, arb.RELEASE_EXPIRE_FRAMES)
  assert not rows[-1][5] and rows[-1][4]  # and this release lapses in its turn


def test_off_flip_at_departure_keeps_the_acceleration_ramp(monkeypatch):
  # review B3: the model's go hands the speed back from an unmapped stop and the ramp out of the hold is in progress
  # when the setting is switched off; acceleration keeps rising at MODEL_SWITCH_JERK instead of jumping to the model's
  # request on the switch frame.
  r = rig(monkeypatch, evidence=arb.MapEvidence.CLEAR, v=0.)
  _stop_at(r.p, r.source, '')
  lead(r, 60., 0., present=False)
  drive(r, 14)
  _model_go(r.source)
  r.source['modelV2'].action.desiredAcceleration = .5
  rows = drive(r, 8)
  assert rows[-1][5] and not rows[-1][2] and 0. < rows[-1][0] < .5  # handed back, ramping out of the hold
  accels = [rows[-1][0]]
  r.p.params.combined = False
  for _ in range(MODEL_SWITCH_REFRESH_FRAMES + 20):
    a, _, _, _ = r.advance()
    accels.append(a)
  assert not r.p.combined_active and r.p.model_controls_speed
  for before, after in zip(accels, accels[1:], strict=False):
    assert after <= before + MODEL_SWITCH_JERK * DT_MDL + 1e-9
  assert accels[-1] >= .5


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


class MotorwayFollow:
  """The native acados rig's lead comparison, host side: a hand-back preamble (admitted before a motorway match, then a
  second of affirmative reset), then a lead ahead at a speed below the 65 mph set speed. The model asks for -1.2 m/s^2
  whenever we are faster than the lead; the deterministic MPC seam follows a 3 s headway law, so the gap opens past the
  2.5 s lead-reason headway as it did under the native MPC."""
  def __init__(self, monkeypatch, speed=29.):
    self.r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
    self.r.source['carState'].vCruise = 65. * CV.MPH_TO_KPH
    self.road, self.evidence = 'motorway', arb.MapEvidence.CLEAR
    self.r.p.combined_speed.map.evidence = lambda now=None: road_evidence(self.evidence, self.road, self.r.t)
    self.speed, self.accel, self.distance = speed, 0., 0.
    self.r.source['carState'].vEgo = speed
    self.r.p.v_desired_filter.x = speed

  def step(self, raw=0., gap=None, lead_v=0., mpc_a=1.):
    cs, md = self.r.source['carState'], self.r.source['modelV2']
    cs.vEgo, cs.aEgo, cs.standstill = self.speed, self.accel, self.speed < .01
    md.position.t = T.tolist()
    md.velocity.x = np.full(33, max(0., self.speed - 1.)).tolist()
    md.position.x = (T * max(1., self.speed - 1.)).tolist()
    md.action.desiredAcceleration = raw
    md.action.shouldStop = False
    lead(self.r, gap or 0., lead_v, present=gap is not None)
    self.r.p.mpc = DeterministicMPC(mpc_a)
    a, stop, model, _ = self.r.advance()
    row = {'t': self.r.t - 100., 'v': self.speed, 'a': a, 'closing': self.speed - lead_v, 'gap': gap, 'model': model,
           'guard': self.r.p.combined_lead_guard_remaining > 1e-6}
    next_v = max(0., self.speed + DT_MDL * a)
    self.distance += (self.speed + next_v) * DT_MDL / 2.
    self.speed, self.accel = next_v, a
    return row

  def handback(self):
    self.road, self.evidence = '', arb.MapEvidence.UNKNOWN
    for _ in range(8):
      self.step(-.8)
    assert self.r.p.model_controls_speed
    self.road, self.evidence = 'motorway', arb.MapEvidence.CLEAR
    for _ in range(round(9. / DT_MDL)):
      self.step()
    assert not self.r.p.model_controls_speed
    self.distance = 0.


@pytest.mark.parametrize('scenario', ['closing', 'cut_in', 'near_set_speed'])
def test_lead_below_the_set_speed_is_never_accelerated_into(monkeypatch, scenario):
  # CI's native test_lead_comparison[closing|cut_in] after the first lead_is_reason: once the MPC had opened the gap
  # past 2.5 s behind a lead holding 24 or 26 m/s, the lead was no reason, the model was handed back, cruise
  # accelerated towards 65 mph, crossed the lead's speed and for the 2-3 frames before the model's braking request
  # was re-admitted ON was accelerating while closing. A lead slower than the speed cruise is heading to is a reason.
  # near_set_speed (review B1): a lead within 0.5 m/s of the 65 mph set speed is no reason, so the model is handed
  # back; cruise then rises through the lead's speed and the model asks to brake while the arbiter is still confirming
  # the request: the planner withholds acceleration towards a closing track meanwhile.
  n = MotorwayFollow(monkeypatch)
  n.handback()
  n.speed = n.r.p.v_desired_filter.x = 29.
  lead_v = {'closing': 24., 'cut_in': 26., 'near_set_speed': 65. * CV.MPH_TO_MS - .3}[scenario]
  lead_x = {'closing': 40., 'cut_in': 25., 'near_set_speed': 60.}[scenario]
  rows = []
  for _ in range(800):
    gap = lead_x - n.distance
    raw = -1.2 if n.speed > lead_v + .01 else 0.
    # while the model has the speed the native MPC tracked the rig's plan (one below ego): the ego settles about
    # 1.3 m/s below the lead and the gap opens; with cruise in charge the MPC is free to close it again
    following = n.r.p.model_controls_speed
    mpc_a = float(np.clip(.6 * (lead_v - 1.3 - n.speed) + .08 * min(0., gap - (4. + 1.4 * n.speed)), -1.2, 1.)) if following else 1.
    rows.append(n.step(raw, gap, lead_v, mpc_a))
    lead_x += lead_v * DT_MDL
  assert any(row['gap'] > 2.5 * row['v'] + 1. for row in rows)  # the gap did open past the lead-reason headway
  assert max(row['a'] for row in rows if row['closing'] > .01) <= 1e-6
  if scenario == 'near_set_speed':
    assert any(not row['model'] for row in rows[100:])  # handed back behind a car holding the set speed ...
    assert any(row['model'] and row['closing'] > .01 for row in rows[100:])  # ... and re-admitted when it closes
  else:
    assert all(row['model'] for row in rows[3:])  # the lead stays a reason: no hand-back behind a slower car
  assert min(row['gap'] for row in rows) >= 5.


def radar(gap, speed, present=True):
  return log.RadarState.new_message(leadOne={'present': present, 'dRel': gap, 'vLead': speed, 'radar': True}).as_reader()


@pytest.mark.parametrize('v_ego,gap,speed,target,reason', [
  (29., 120., 29., 29., False),  # far, holding our speed and the set speed
  (29., 120., 30., 29., False),  # far, pulling away
  (29., 120., 28.4, 29., True),  # far, closing by more than 0.5 m/s
  (29., 72., 29., 29., True),  # inside 2.5 s headway
  (29., 73., 29., 29., False),  # just outside it
  (2., 29., 2., 2., True),  # the 30 m floor at low speed
  (2., 31., 2., 2., False),
  (29., 10., 29., 29., True),
  (29., 120., float('nan'), 29., True),  # a lead without a finite speed counts as closing
  (29., float('nan'), 10., 29., False),  # no finite gap: not a track
  (29., -1., 10., 29., False),
  (24., 120., 24., 29., True),  # far, holding our speed but below the set speed: cruise would close on it
  (24., 120., 28.6, 29., False),  # within 0.5 m/s of the set speed
  (24., 120., 24., float('nan'), False),  # no finite target: judged against our speed only
  (29., 120., 28.7, 20., False),  # the target is below us (a cap): the lead is neither closing nor below the target
])
def test_lead_is_reason(v_ego, gap, speed, target, reason):
  assert ctl.lead_is_reason(radar(gap, speed), v_ego, target) is reason
  assert ctl.lead_is_reason(radar(gap, speed, present=False), v_ego, target) is False


# --- finding 3: a slowdown is admitted from coasting ------------------------------------------------------------------------

@pytest.mark.parametrize('brake', [-.5, -1.2])
def test_slowdown_admitted_while_accelerating_is_eased_in_at_bounded_jerk(monkeypatch, brake):
  # P9 / review B4: cruise is accelerating (+0.9 m/s^2 at 20 m/s) when the model asks for a non-strict slowdown. The
  # positive acceleration is brought to coasting at COMBINED_STOP_JERK (no one-frame snap to coasting, no second of
  # easing through it at the switch rate), then the request is reached at MODEL_SWITCH_JERK. The pre-admission frame
  # is part of the bound.
  r = rig(monkeypatch, v=20.)
  r.p.mpc = DeterministicMPC(1.)
  md = r.source['modelV2']
  trajectory(md, 20., .3, stop=False)
  rows = drive(r, 30)
  assert not rows[-1][2] and rows[-1][0] > .8  # cruise, accelerating
  trajectory(md, 20., brake, stop=False)
  md.velocity.x = (20. + brake * T * .3).tolist()  # a mild, unsettled slowdown with no stop in the plan
  rows += drive(r, 60)
  accels = [row[0] for row in rows]
  admitted = next(i for i, row in enumerate(rows) if row[2])
  assert 30 <= admitted <= 30 + arb.ENTER_CONFIRM_FRAMES
  pre = accels[admitted - 1]
  assert pre > .8
  reached = next(i for i, a in enumerate(accels) if a <= brake + .02)
  assert reached <= admitted + int(np.ceil(pre / (COMBINED_STOP_JERK * DT_MDL))) + int(np.ceil(-brake / (MODEL_SWITCH_JERK * DT_MDL))) + 1
  for before, after in zip(accels[admitted - 1:reached], accels[admitted:reached + 1], strict=False):
    limit = COMBINED_STOP_JERK if before > 0. else MODEL_SWITCH_JERK
    assert before - limit * DT_MDL - 1e-9 <= after <= before + 1e-9  # down to the request, never steeper than the bound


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
