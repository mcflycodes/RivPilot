"""Round-one safety regressions: a watchdog must never veto a braking admission."""
from dataclasses import replace

import pytest

from .test_speed_guard import guard_inputs, drive, sg, FRAMES_5S
from .test_combined_speed import arb, inputs, run, UNKNOWN, CLEAR


def test_unknown_clearance_alerts_instead_of_recovering():
  guard = sg.SpeedGuard()
  out = drive(guard, FRAMES_5S + 1)
  assert out.alert and not out.recover


@pytest.mark.parametrize('motorway', [False, True])
def test_guard_never_blocks_sustained_braking(motorway):
  state = arb.SpeedArbiter()
  quiet = replace(inputs(v_ego=27., accel=.2, evidence=CLEAR), motorway=motorway)
  run(state, quiet, 100)
  braking = replace(quiet, model_accel=-1.2, model_should_stop=True, guard_recover=True)
  rows = [state.update(braking) for _ in range(600)]
  assert all(row.model_controls_speed for row in rows[arb.MOTORWAY_BRAKE_FRAMES - 1:])


@pytest.mark.parametrize('field', ['model_valid', 'longitudinal_valid', 'plan_valid'])
def test_guard_retains_available_brake_on_input_loss(field):
  state = arb.SpeedArbiter()
  braking = inputs(v_ego=27., accel=-.8, evidence=UNKNOWN)
  assert run(state, braking, 100).model_controls_speed
  assert state.update(replace(braking, guard_recover=True, **{field: False})).model_controls_speed


@pytest.mark.parametrize('evidence', [UNKNOWN, CLEAR])
def test_developing_stop_requires_continued_credible_backing(evidence):
  state = arb.SpeedArbiter()
  braking = replace(inputs(v_ego=27., accel=-.4, plan_v_min=18., evidence=evidence), plan_end_accel=-.8)
  assert run(state, braking, 100).model_controls_speed
  for frame in range(600):
    retained = evidence is UNKNOWN or frame < arb.DEVELOPING_STOP_FRAMES + arb.CLEAR_DROP_FRAMES - 100
    assert state.update(replace(braking, guard_recover=True)).model_controls_speed == retained


def test_ambiguous_braking_is_refused_on_clear_map():
  state = arb.SpeedArbiter()
  braking = inputs(v_ego=27., accel=-.13, evidence=CLEAR)
  for _ in range(600):
    assert not state.update(braking).model_controls_speed


def test_recovery_is_cancelled_when_a_curve_appears():
  guard = sg.SpeedGuard()
  recovered = drive(guard, FRAMES_5S + 1, clearance=True)
  assert recovered.recover and recovered.recovery
  out = guard.update(guard_inputs(clearance=True, curve_offset=-.3))
  assert not out.recover and not out.recovery


def test_curve_braking_survives_model_handback(monkeypatch):
  from .test_combined_r12 import ClosedLoop
  from .test_combined_r10 import road_evidence
  r = ClosedLoop(monkeypatch, CLEAR)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(CLEAR, 'motorway', r.t)
  r.source['radarState'].leadOne.present = False
  r.source['carState'].vCruise = 120.
  md = r.source['modelV2']
  md.action.desiredAcceleration = 0.
  md.velocity.x = [20.] * 33
  for _ in range(50):
    r.advance()
  assert not r.p.model_controls_speed
  monkeypatch.setattr(r.p.curve_speed, 'update', lambda model, roll: -.3)
  for _ in range(40):
    a, _, _, _ = r.advance()
    assert a <= -.3
    assert not r.p.guard.recover


@pytest.mark.parametrize('event', ['speedBelowTarget', 'uncertainStop'])
@pytest.mark.parametrize('preempt_before_first', [False, True])
def test_episode_chime_survives_alert_selection_without_replaying(preempt_before_first, event):
  from types import SimpleNamespace
  from opendbc.car import structs
  from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
  from openpilot.selfdrive.ui.soundd import Soundd, AudibleAlert
  from openpilot.sunnypilot.selfdrive.selfdrived import events
  from openpilot.cereal import custom
  import numpy as np

  sound = Soundd.__new__(Soundd)
  sound.current_alert = AudibleAlert.none
  sound.current_sound_frame = 0
  sound.pending_stop = False
  sound.current_volume = 1.
  sound.loaded_sounds = {AudibleAlert.prompt: np.ones(10), AudibleAlert.warningImmediateUser: np.ones(10)}
  manager = AlertManager()
  plan = custom.LongitudinalPlanSP.new_message()
  plan.speedGuard.episodes = 1
  plan.speedGuard.uncertainEpisodes = 1
  plan.speedGuard.alert = True
  starts = 0
  # Preempt either before delivery (longer than the old one-second window), or
  # after delivery; then resume the SAME episode and finally start a new one.
  for frame in range(400):
    if frame == 300:
      plan.speedGuard.episodes = 2
      plan.speedGuard.uncertainEpisodes = 2
    plan.speedGuard.chime = frame < 100 or 300 <= frame < 400
    receiver = events.EventsSP()
    receiver.add(getattr(custom.OnroadEventSP.EventName, event))
    low = receiver.create_alerts([events.ET.WARNING], [structs.CarParams(), structs.CarState(),
                                                       {'longitudinalPlanSP': plan}, False, 0, None])
    manager.add_many(frame, low)
    if (0 <= frame < 150 if preempt_before_first else 10 <= frame < 30):
      high = events.Alert('urgent', '', events.AlertStatus.critical, events.AlertSize.full,
                          events.Priority.HIGHEST, events.VisualAlert.none, AudibleAlert.warningImmediateUser, .01)
      high.alert_type, high.event_type = 'urgent/warning', events.ET.WARNING
      manager.add_many(frame, [high])
    manager.process_alerts(frame, set())
    selected = manager.current_alert
    class SM(dict):
      updated = {'selfdriveState': True}
    sm = SM(selfdriveState=SimpleNamespace(alertSound=SimpleNamespace(raw=selected.audible_alert), alertType=selected.alert_type))
    sound.get_audible_alert(sm)
    if sound.current_alert == AudibleAlert.prompt and sound.current_sound_frame == 0:
      starts += 1
    if sound.current_alert != AudibleAlert.none:
      sound.current_sound_frame = 10  # the audio callback finishes one playback
  assert starts == 2  # once in each episode, including one initially preempted


@pytest.mark.parametrize('fault', ['none', 'unknown', 'stale', 'horizon', 'gps', 'radar', 'track', 'curve', 'brake', 'held', 'worker'])
def test_clearance_is_positive_current_and_revocable(monkeypatch, fault):
  from .test_combined_r12 import ClosedLoop
  from .test_combined_r10 import road_evidence
  r = ClosedLoop(monkeypatch, CLEAR)
  monkeypatch.setattr(r.p.combined_speed, '_feed_gps', lambda sm, now: True)
  r.p.combined_speed.map._lookup = lambda sample: None
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import Evidence
  def evidence():
    return Evidence(CLEAR, highway='motorway', mono_time=r.t, horizon_m=1000.)
  r.p.combined_speed.map.evidence = lambda now=None: evidence()
  r.source['radarState'].leadOne.present = False
  r.source['modelV2'].action.desiredAcceleration = 0.
  for _ in range(3):
    r.advance()
  assert r.p.combined_speed.inputs.guard_clearance
  r.p.guard = replace(r.p.guard, recover=True, recovery=True)
  if fault == 'unknown':
    def evidence():
      return road_evidence(UNKNOWN, '', r.t)
  elif fault == 'stale':
    def evidence():
      return Evidence(CLEAR, highway='motorway', mono_time=r.t - 10., horizon_m=1000.)
  elif fault == 'held':
    def evidence():
      return Evidence(CLEAR, highway='motorway', mono_time=r.t, horizon_m=1000., status='held:ambiguous')
  elif fault == 'worker':
    r.p.combined_speed.map._failed = True
  elif fault == 'horizon':
    def evidence():
      return Evidence(CLEAR, highway='motorway', mono_time=r.t, horizon_m=1.)
  elif fault == 'gps':
    monkeypatch.setattr(r.p.combined_speed, '_feed_gps', lambda sm, now: False)
  elif fault == 'track':
    r.source['radarState'].leadOne.present = True
  elif fault == 'curve':
    monkeypatch.setattr(r.p.curve_speed, 'update', lambda model, roll: -.3)
  elif fault == 'brake':
    r.source['modelV2'].action.desiredAcceleration = -1.2
    r.source['modelV2'].action.shouldStop = True
  r.advance(radar_valid=fault != 'radar')
  assert r.p.combined_speed.inputs.guard_clearance is (fault == 'none')
  if fault != 'none':
    assert not r.p.guard.recover
  if fault == 'brake':
    for _ in range(arb.MOTORWAY_BRAKE_FRAMES):
      r.advance()
    assert r.p.model_controls_speed


def test_clear_nonbraking_recovery_keeps_episode_identity_and_readmits_new_brake(monkeypatch):
  from .test_combined_r12 import ClosedLoop
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import Evidence
  r = ClosedLoop(monkeypatch, UNKNOWN)
  r.source['radarState'].leadOne.present = False
  r.source['modelV2'].action.desiredAcceleration = -.4
  for _ in range(110):
    r.advance()
  assert r.p.guard.alert and r.p.model_controls_speed
  episode = r.p.guard.episodes
  monkeypatch.setattr(r.p.combined_speed, '_feed_gps', lambda sm, now: True)
  r.p.combined_speed.map._lookup = lambda sample: None
  r.p.combined_speed.map.evidence = lambda now=None: Evidence(CLEAR, highway='motorway', mono_time=r.t, horizon_m=1000.)
  r.source['modelV2'].action.desiredAcceleration = 0.
  r.advance()
  assert r.p.guard.recover and r.p.guard.episodes == episode
  r.advance()
  assert not r.p.model_controls_speed
  r.source['modelV2'].action.desiredAcceleration = -1.2
  for _ in range(arb.MOTORWAY_BRAKE_FRAMES):
    r.advance()
  assert r.p.model_controls_speed and not r.p.guard.recover


@pytest.mark.parametrize('speed', [2., 4.9])
def test_guard_cannot_bypass_handback_minimum_speed(speed):
  state = arb.SpeedArbiter()
  braking = inputs(v_ego=speed, accel=-.4, evidence=UNKNOWN)
  assert state.update(braking).model_controls_speed
  clear = replace(inputs(v_ego=speed, accel=0., evidence=CLEAR), guard_recover=True, guard_clearance=True)
  assert run(state, clear, 100).model_controls_speed


@pytest.mark.parametrize('renewal', ['settled_brake', 'lost_clearance', 'degraded'])
def test_expedited_handback_preserves_retained_authority_until_normal_reset(renewal):
  state = arb.SpeedArbiter()
  assert run(state, inputs(v_ego=27., accel=-.8, evidence=UNKNOWN), 40).model_controls_speed
  clear = replace(inputs(v_ego=27., accel=0., evidence=CLEAR), guard_recover=True, guard_clearance=True)
  assert not state.update(clear).model_controls_speed
  if renewal == 'settled_brake':
    new = replace(clear, model_accel=-.8, plan_settled=True)
  elif renewal == 'degraded':
    new = replace(clear, longitudinal_valid=False, model_accel=-.8)
  else:
    new = replace(clear, guard_clearance=False, map_evidence=UNKNOWN)
  assert state.update(new).model_controls_speed


def test_expedited_handback_retention_ends_at_the_ordinary_reset():
  state = arb.SpeedArbiter()
  assert run(state, inputs(v_ego=27., accel=-.8, evidence=UNKNOWN), 40).model_controls_speed
  clear = replace(inputs(v_ego=27., accel=0., evidence=CLEAR), guard_recover=True, guard_clearance=True)
  assert not run(state, clear, arb.EXIT_CLEAR_FRAMES).model_controls_speed
  assert not state.guard_handed_back
  assert not state.update(replace(clear, model_accel=-.8, plan_settled=True)).model_controls_speed


@pytest.mark.parametrize('road', ['motorway', 'primary'])
def test_evidence_backed_refusal_is_not_an_uncorroborated_request(monkeypatch, road):
  from .test_combined_r12 import ClosedLoop
  from .test_combined_r10 import road_evidence
  import numpy as np
  from openpilot.cereal import custom
  captured = []
  original = sg.SpeedGuard.update

  def capture(state, frame):
    captured.append(frame)
    return original(state, frame)

  monkeypatch.setattr(sg.SpeedGuard, 'update', capture)
  r = ClosedLoop(monkeypatch, CLEAR)
  def evidence(now=None):
    proof = road_evidence(CLEAR, road, r.t)
    proof.junction_clear = True
    proof.horizon_m = 1000.
    return proof

  r.p.combined_speed.map.evidence = evidence
  r.source['carState'].vCruise = 120.
  r.source['radarState'].leadOne.present = False
  md = r.source['modelV2']
  v, accel = 27., 0.
  times = np.linspace(0., 10., 33)
  for _ in range(240):
    r.source['carState'].vEgo = v
    r.source['carState'].aEgo = accel
    md.action.desiredAcceleration = -.2
    speeds = np.where(times < 8., v * (1. - .3 * times / 8.), .7 * v + .02 * (times - 8.))
    md.velocity.x = speeds.tolist()
    md.position.x = np.concatenate(([0.], np.cumsum((speeds[1:] + speeds[:-1]) * .5 * np.diff(times)))).tolist()
    accel, _, authority, _ = r.advance()
    assert r.p.combined_speed.output.suppressed and not authority
    assert not captured[-1].request_pending
    assert not r.p.guard.uncertain_stop and not r.p.guard.recover and not r.p.guard.alert
    assert r.p.final_limiter.model_authority == 'cruise' and not r.p.final_limiter.model_retained
    assert r.p.final_limiter.model_refused
    v += accel * .05

  msg = custom.LongitudinalPlanSP.new_message()
  r.p.final_limiter.publish(msg.finalLimiter)
  assert msg.finalLimiter.modelRefused and not msg.finalLimiter.modelRetained

  if road == 'primary':
    # A previous guard request must not outlive the junction evidence or delay a
    # new firm brake. The surface-road refusal is evidence-backed only while clear.
    r.p.guard = replace(r.p.guard, recover=True)
    r.p.combined_speed.map.evidence = lambda now=None: road_evidence(UNKNOWN, 'primary', r.t)
    assert r.advance()[2]  # one-frame readmission on lost proof
    assert not r.p.final_limiter.model_refused and not r.p.guard.recover
    r.p.combined_speed.map.evidence = evidence
    md.action.desiredAcceleration = -1.2
    for frame in range(arb.MOTORWAY_BRAKE_FRAMES + 20):
      assert r.advance()[2] == (frame < arb.CLEAR_DROP_FRAMES - 1)  # sustained action alone is not corroboration on CLEAR
      assert not r.p.guard.recover
