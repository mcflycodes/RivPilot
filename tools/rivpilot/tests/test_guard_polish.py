"""Pre-merge regressions: executable provenance, debounced visuals and explicit priority."""
import gzip
import json
from dataclasses import replace

import numpy as np
import pytest

from .test_guard_silent_deficits import planner_trace, control_digest
from .test_speed_guard import sg, drive, FRAMES_5S
from .test_combined_r12 import ClosedLoop, arb
from openpilot.cereal import custom
from openpilot.sunnypilot.selfdrive.selfdrived import events
from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP


def test_baseline_is_reproduced_by_executing_bundled_base_sources():
  from tools.rivpilot.replay.generate_guard_baseline import BASELINE, BUNDLE, bundled_baseline, execute_sources
  baseline = json.loads(BASELINE.read_text())
  assert bundled_baseline() == baseline
  assert len(baseline['sources_sha256']) == 2
  sources = json.loads(gzip.decompress(BUNDLE.read_bytes()))
  sources[next(iter(sources))] += '\n'
  with pytest.raises(ValueError, match='pinned base blobs'):
    execute_sources(sources)  # unchanged revision label cannot authenticate changed source


def test_uncertain_visual_survives_brief_classification_gaps(monkeypatch):
  r = ClosedLoop(monkeypatch, arb.MapEvidence.CLEAR)
  r.p.events_sp = events.EventsSP()
  monkeypatch.setattr(LongitudinalPlannerSP, 'update', lambda self, sm: self.events_sp.clear())
  md = r.source['modelV2']
  r.source['carState'].vEgo = 30.
  md.action.desiredAcceleration = -3.
  for _ in range(3):
    r.advance()
  md.action.desiredAcceleration = -.4
  md.velocity.x = np.linspace(30., 22., 33).tolist()
  for _ in range(5):
    r.advance()
  assert r.p.guard.uncertain_stop
  episode = r.p.guard.uncertain_episodes
  for _ in range(2):
    md.velocity.x = np.linspace(30., 29.9, 33).tolist()
    for frame in range(19):
      r.advance()
      assert not r.p.guard.uncertain_stop  # raw classification really disappeared
      assert custom.OnroadEventSP.EventName.uncertainStop in r.p.events_sp.names, frame
      wire = custom.LongitudinalPlanSP.new_message()
      r.p.guard.publish(wire.speedGuard)
      assert wire.speedGuard.uncertainStop
      assert wire.speedGuard.uncertainEpisodes == episode
    md.velocity.x = np.linspace(30., 22., 33).tolist()
    r.advance()
    assert r.p.guard.uncertain_episodes == episode
  md.velocity.x = np.linspace(30., 29.9, 33).tolist()
  for _ in range(20):
    r.advance()
  assert custom.OnroadEventSP.EventName.uncertainStop not in r.p.events_sp.names
  wire = custom.LongitudinalPlanSP.new_message()
  r.p.guard.publish(wire.speedGuard)
  assert not wire.speedGuard.uncertainStop


@pytest.mark.parametrize('field', ['uncorroborated_stop', 'uncertain_stop', 'uncertain_active'])
def test_raw_and_debounced_uncertainty_cannot_change_control(monkeypatch, field):
  before = planner_trace(monkeypatch, 'flicker')
  original = sg.SpeedGuard.update
  def invert(guard, inputs):
    if field == 'uncorroborated_stop':
      return original(guard, replace(inputs, uncorroborated_stop=not inputs.uncorroborated_stop))
    out = original(guard, inputs)
    return replace(out, **{field: not getattr(out, field)})
  monkeypatch.setattr(sg.SpeedGuard, 'update', invert)
  assert control_digest(planner_trace(monkeypatch, 'flicker')) == control_digest(before)


@pytest.mark.parametrize('first', ['uncertainStop', 'speedBelowTarget'])
def test_speed_below_target_keeps_visual_precedence_without_chimes(first):
  from opendbc.car import structs
  from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
  plan = custom.LongitudinalPlanSP.new_message()
  plan.speedGuard.episodes = plan.speedGuard.uncertainEpisodes = 1
  manager = AlertManager()
  for frame in range(100):
    names = [first] if frame < 10 else ['uncertainStop', 'speedBelowTarget'] if frame < 60 else ['uncertainStop']
    receiver = events.EventsSP()
    for name in names:
      receiver.add(getattr(custom.OnroadEventSP.EventName, name))
    alerts = receiver.create_alerts([events.ET.WARNING], [structs.CarParams(), structs.CarState(),
                                                        {'longitudinalPlanSP': plan}, False, 0, None])
    manager.add_many(frame, alerts)
    manager.process_alerts(frame, set())
    selected = manager.current_alert
    if 10 <= frame < 60:
      assert selected.alert_text_1 == 'Speed below target'
      assert selected.alert_text_2 == 'Check road / take control'
    assert selected.audible_alert == events.AudibleAlert.none


def test_recovery_log_says_not_yet_eligible(monkeypatch):
  messages = []
  monkeypatch.setattr(sg.cloudlog, 'warning', messages.append)
  drive(sg.SpeedGuard(), FRAMES_5S + 1)
  assert any('recovery not yet eligible' in msg for msg in messages)
  assert not any('not possible' in msg for msg in messages)
