"""Round-two regressions using real capnp source values and planner publication."""
from types import SimpleNamespace

import numpy as np
import pytest

from .test_speed_guard import sg, drive, FRAMES_5S
from .test_combined_r12 import ClosedLoop
from .test_combined_r10 import road_evidence
from .test_combined_speed import CLEAR
from openpilot.cereal import custom
from openpilot.selfdrive.controls.lib.longitudinal_planner import TargetSource


@pytest.mark.parametrize('source', [TargetSource.curveSpeed, TargetSource.sccVision, TargetSource.sccMap, TargetSource.cruise,
                                    TargetSource.speedLimitAssist])
def test_real_capnp_source_explains_curve_and_blocks_clearance(monkeypatch, source):
  r = ClosedLoop(monkeypatch, CLEAR)
  monkeypatch.setattr(r.p.combined_speed, '_feed_gps', lambda sm, now: True)
  r.p.combined_speed.map._lookup = lambda sample: None
  from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import Evidence
  r.p.combined_speed.map.evidence = lambda now=None: Evidence(CLEAR, highway='motorway', mono_time=r.t, horizon_m=1000.)
  r.p.source = source
  assert isinstance(source, int)  # the production representation, not a string fixture
  r.advance()
  plan = custom.LongitudinalPlanSP.new_message()
  r.p.guard.publish(plan.speedGuard)
  cap = source in (TargetSource.curveSpeed, TargetSource.sccVision, TargetSource.sccMap)
  assert (custom.LongitudinalPlanSP.SpeedGuard.Reason.curveCap in [x.raw for x in plan.speedGuard.reasons]) == cap
  assert r.p.combined_speed.inputs.guard_clearance == (not cap)


@pytest.mark.parametrize('source', list(TargetSource.schema.enumerants.values()))
def test_guard_log_names_real_capnp_sources(monkeypatch, source):
  r = ClosedLoop(monkeypatch, CLEAR)
  r.p.source = source
  observed = []
  original = sg.SpeedGuard.update
  def capture(guard, inputs):
    observed.append(inputs)
    return original(guard, inputs)
  monkeypatch.setattr(sg.SpeedGuard, 'update', capture)
  r.advance()
  name = next(name for name, value in TargetSource.schema.enumerants.items() if value == source)
  assert f'({name})' in r.p.speed_guard._describe(5., observed[-1])


@pytest.mark.parametrize('drag', [-.05, -.13, -.3])
def test_refused_model_drag_does_not_leak_into_curve_braking(monkeypatch, drag):
  r = ClosedLoop(monkeypatch, CLEAR)
  r.p.combined_speed.map.evidence = lambda now=None: road_evidence(CLEAR, 'motorway', r.t)
  md = r.source['modelV2']
  md.velocity.x = [20.] * 33
  for _ in range(50):
    r.advance()
  assert not r.p.model_controls_speed
  md.action.desiredAcceleration = drag
  monkeypatch.setattr(r.p.curve_speed, 'update', lambda model, roll: -.3)
  for _ in range(40):
    accel, stop, authority, _ = r.advance()
    assert not authority and not stop
    assert accel == pytest.approx(-.3)
    plan = custom.LongitudinalPlanSP.new_message()
    r.p.guard.publish(plan.speedGuard)
    assert custom.LongitudinalPlanSP.SpeedGuard.Reason.curveCap in [x.raw for x in plan.speedGuard.reasons]
  md.action.desiredAcceleration = -1.2
  for _ in range(3):
    accel, _, authority, _ = r.advance()
  assert authority and accel < -1.2  # sustained braking still admits, with its curve offset


def test_planner_restart_does_not_reuse_delivered_sound_episode(monkeypatch):
  from opendbc.car import structs
  from openpilot.selfdrive.ui.soundd import Soundd, AudibleAlert
  from openpilot.sunnypilot.selfdrive.selfdrived import events
  sound = Soundd.__new__(Soundd)
  sound.current_alert = AudibleAlert.none
  sound.current_sound_frame = 0
  sound.pending_stop = False
  sound.current_volume = 1.
  sound.loaded_sounds = {AudibleAlert.prompt: np.ones(10)}
  tokens = []
  for session in (101, 202):
    # Deterministic process nonces model a plannerd restart while soundd stays alive.
    monkeypatch.setattr(sg, 'SESSION_NONCE', session, raising=False)
    guard = sg.SpeedGuard()
    out = drive(guard, FRAMES_5S + 1)
    assert out.alert and out.episodes == 1
    plan = custom.LongitudinalPlanSP.new_message()
    out.publish(plan.speedGuard)
    receiver = events.EventsSP()
    receiver.add(custom.OnroadEventSP.EventName.speedBelowTarget)
    alert = receiver.create_alerts([events.ET.WARNING], [structs.CarParams(), structs.CarState(),
                                                        {'longitudinalPlanSP': plan}, False, 0, None])[0]
    tokens.append(alert.alert_type)
    class SM(dict):
      updated = {'selfdriveState': True}
    sm = SM(selfdriveState=SimpleNamespace(alertSound=SimpleNamespace(raw=alert.audible_alert), alertType=alert.alert_type))
    sound.get_audible_alert(sm)
    assert sound.current_alert == AudibleAlert.prompt
    assert sound.current_sound_frame == 0  # new process must deliver even with the same episode number
    sound.current_sound_frame = 10
    sound.get_audible_alert(sm)
    assert sound.current_sound_frame == 10  # repeated publication cannot replay
  assert tokens[0] != tokens[1]
