"""Regression coverage for Drive-only cues and one road-edge chime per signal."""
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from . import host_env
from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.selfdrive.controls.lib.desire_helper import BLINKER_REARM_TIME
from openpilot.selfdrive.controls.lib.lane_change_override import LaneChangeOverride
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import ET, EventName, Events
from openpilot.selfdrive.ui.soundd import AudibleAlert, Soundd
from openpilot.sunnypilot.selfdrive.controls.lib import e2e_alerts_helper
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventNameSP, EventsSP


@pytest.fixture(params=['GreenLightAlert', 'LeadDepartAlert'])
def e2e_cue(request, monkeypatch):
  monkeypatch.setattr(e2e_alerts_helper, 'Params', lambda: host_env.MemoryParams({request.param: True}))
  helper = e2e_alerts_helper.E2EAlertsHelper()
  cs = car.CarState(vEgo=10., gearShifter='drive')
  model = log.ModelDataV2.new_message()
  model.position.x = [10.]
  lead = SimpleNamespace(present=request.param == 'LeadDepartAlert', dRel=3.)
  sm = {'carState': cs, 'carControl': car.CarControl(), 'modelV2': model, 'radarState': SimpleNamespace(leadOne=lead)}
  events = EventsSP()
  helper.update(sm, events)
  helper.update(sm, events)
  cs.vEgo = 0.
  cs.standstill = True
  return helper, cs, sm, model, lead, events


def run_cue(cue, gear, *, shift_on_trigger=False):
  helper, cs, sm, model, lead, events = cue
  cs.gearShifter = 'drive' if shift_on_trigger else gear
  for _ in range(round(4. / DT_MDL)):
    helper.update(sm, events)
  assert not events.names
  model.position.x = [40.]
  lead.dRel = 5.
  trigger_frames = next(i for i in range(1, 20) if i * DT_MDL > e2e_alerts_helper.TRIGGER_TIMER_THRESHOLD)
  for _ in range(trigger_frames - 1):
    helper.update(sm, events)
  assert not events.names
  cs.gearShifter = gear
  helper.update(sm, events)
  return events.has(EventNameSP.e2eChime)


@pytest.mark.parametrize('gear', ['park', 'reverse', 'neutral', 'drive'])
def test_e2e_chime_requires_forward_drive(e2e_cue, gear):
  assert run_cue(e2e_cue, gear) == (gear == 'drive')


@pytest.mark.parametrize('gear', ['park', 'reverse', 'neutral'])
def test_e2e_chime_suppressed_when_shifting_on_trigger_frame(e2e_cue, gear):
  assert not run_cue(e2e_cue, gear, shift_on_trigger=True)


class SelfdriveTester:
  class SM(dict):
    updated = {'selfdriveState': True}
    frame = 0

  def __init__(self, selfdrive_cls, rearm_frames):
    self.sd = sd = selfdrive_cls.__new__(selfdrive_cls)
    sd.CP = car.CarParams(brand='rivian')
    sd.events, sd.events_sp = Events(), EventsSP()
    sd.events_prev, sd.events_sp_prev = [], []
    sd.enabled = sd.active = True
    sd.personality = log.LongitudinalPersonality.standard
    sd.is_metric = False
    sd.state_machine = SimpleNamespace(current_alert_types=[ET.WARNING, ET.PERMANENT], soft_disable_timer=0, state=0)
    sd.sm = self.SM()
    sd.pm = Mock()
    sd.lane_change_override = LaneChangeOverride()
    sd.mads = SimpleNamespace(state_machine=SimpleNamespace(state=0), enabled=True, active=True, enabled_toggle=True)
    sd.icbm = SimpleNamespace(state=0, cruise_button=0, v_target=0.)
    sd.button_state_tracker = Mock()
    sd.AM = AlertManager()
    sd.road_edge_blinker_off_frames = rearm_frames
    sd.road_edge_sound_episode = None
    self.cs = car.CarState(leftBlinker=True, gearShifter='drive')
    self.sound = Soundd.__new__(Soundd)
    self.sound.enabled = False
    self.sound.current_alert = AudibleAlert.none
    self.sound.current_sound_frame = 0
    self.sound.pending_stop = False
    self.sound.current_volume = 1.
    self.sound.loaded_sounds = {alert: np.ones(2) for alert in
                                (AudibleAlert.prompt, AudibleAlert.promptRepeat, AudibleAlert.promptDistracted, AudibleAlert.warningSoft)}

  def tick(self, *, road_edge=False, warning=None, warning_sp=None):
    sd = self.sd
    sd.sm.frame += 1
    sd.events.clear()
    sd.events_sp.clear()
    if road_edge:
      sd.events_sp.add(EventNameSP.laneChangeRoadEdge)
    if warning is not None:
      sd.events.add(warning)
    if warning_sp is not None:
      sd.lane_change_override.paused = warning_sp == EventNameSP.laneChangePaused
      sd.events_sp.add(warning_sp)
    sd.pm.reset_mock()
    sd.update_alerts(self.cs)
    sd.publish_selfdriveState(self.cs)
    msg = sd.pm.send.call_args_list[0].args[1].selfdriveState
    self.sound.get_audible_alert(self.SM(selfdriveState=msg))
    return msg, bool(self.sound.get_sound_data(2).any())


@pytest.fixture
def selfdrive(monkeypatch):
  with monkeypatch.context() as ctx:
    if not hasattr(sys.modules['msgq'], '__path__'):
      ctx.setitem(sys.modules, 'msgq.visionipc', SimpleNamespace(VisionIpcClient=object))
    from openpilot.selfdrive.selfdrived.selfdrived import ROAD_EDGE_REARM_FRAMES, SelfdriveD
  return SelfdriveTester(SelfdriveD, ROAD_EDGE_REARM_FRAMES)


def test_queued_e2e_chime_is_cleared_outside_drive(selfdrive):
  msg, audible = selfdrive.tick(warning_sp=EventNameSP.e2eChime)
  assert msg.alertSound == AudibleAlert.prompt and audible
  selfdrive.cs.gearShifter = 'reverse'
  msg, audible = selfdrive.tick(warning_sp=EventNameSP.e2eChime)
  assert msg.alertSound == AudibleAlert.none and not audible
  assert 'e2eChime/permanent' not in selfdrive.sd.AM.alerts


def test_road_edge_chimes_once_per_signal_and_keeps_its_visual(selfdrive):
  def assert_road_edge(audible):
    msg, played = selfdrive.tick(road_edge=True)
    assert msg.alertType.startswith('laneChangeRoadEdge/warning/')
    assert msg.alertText1 == 'Lane Change Unavailable: Road Edge'
    assert msg.alertSize == log.SelfdriveState.AlertSize.small
    assert played == audible

  assert_road_edge(True)
  for _ in range(15):
    assert_road_edge(False)
  for _ in range(round(2.3 / DT_CTRL)):
    selfdrive.tick()
  assert_road_edge(False)

  off_frames = round(BLINKER_REARM_TIME / DT_CTRL)
  selfdrive.cs.leftBlinker = False
  for _ in range(off_frames - 1):
    selfdrive.tick()
  selfdrive.cs.rightBlinker = True
  assert_road_edge(False)

  selfdrive.cs.rightBlinker = False
  for _ in range(off_frames):
    selfdrive.tick()
  selfdrive.cs.rightBlinker = True
  assert_road_edge(True)
  assert_road_edge(False)


@pytest.mark.parametrize('warning,warning_sp,expected', [
  (EventName.laneChangeBlocked, None, AudibleAlert.prompt),
  (None, EventNameSP.laneChangePaused, AudibleAlert.prompt),
  (EventName.steerSaturated, None, AudibleAlert.promptRepeat),
  (EventName.driverDistracted2, None, AudibleAlert.promptDistracted),
  (EventName.fcw, None, AudibleAlert.warningSoft),
], ids=['blindspot', 'lane-change-paused', 'steer-saturated', 'driver-monitoring', 'fcw'])
def test_road_edge_deduplication_preserves_safety_audio(selfdrive, warning, warning_sp, expected):
  assert selfdrive.tick(road_edge=True)[1]
  msg, audible = selfdrive.tick(warning=warning, warning_sp=warning_sp)
  assert msg.alertSound == expected and audible
  selfdrive.sd.lane_change_override.paused = False
  for _ in range(round(3. / DT_CTRL)):
    selfdrive.tick()
  msg, audible = selfdrive.tick(road_edge=True)
  assert msg.alertText1 == 'Lane Change Unavailable: Road Edge'
  assert not audible
