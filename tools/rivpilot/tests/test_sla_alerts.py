"""Speed Limit Assist prompts and the sounds that must remain available."""
import pytest

from . import host_env  # noqa: F401
from opendbc.car import structs
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived import events as upstream
from openpilot.sunnypilot.selfdrive.selfdrived import events


def sla_alert(name, plan):
  receiver = events.EventsSP()
  receiver.add(name)
  cp = structs.CarParams(openpilotLongitudinalControl=True, pcmCruise=True)
  cs = structs.CarState(vCruiseCluster=80.)
  alert, = receiver.create_alerts([events.ET.WARNING], [cp, cs, {'longitudinalPlanSP': plan}, False, 0, None])
  return alert


@pytest.mark.parametrize('name,text,duration', [
  ('speedLimitActive', 'Auto adjusting to speed limit', 5.),
  ('speedLimitChanged', 'Set speed changed', 5.),
  ('speedLimitPending', 'Auto adjusting to last speed limit', 5.),
  ('speedLimitPreActive', 'Speed Limit Assist: set to 80 mph to engage', .1),
], ids=['active', 'changed', 'pending', 'pre-active'])
def test_sla_prompts_are_visual_only(name, text, duration):
  plan = custom.LongitudinalPlanSP.new_message()
  plan.speedLimit.resolver.speedLimitFinalLast = 65. * CV.MPH_TO_MS
  alert = sla_alert(getattr(events.EventNameSP, name), plan)
  assert (alert.alert_text_1, alert.alert_text_2) == (text, '')
  assert alert.alert_size == events.AlertSize.small
  assert alert.alert_status == events.AlertStatus.normal
  assert alert.priority == events.Priority.LOW
  assert alert.visual_alert == events.VisualAlert.none
  assert alert.duration == int(duration / DT_CTRL)
  assert alert.creation_delay == 0.
  assert alert.audible_alert == events.AudibleAlert.none


@pytest.mark.parametrize('enabled', [False, True])
def test_sla_loss_chime_follows_setting(enabled, monkeypatch, tmp_path):
  params = Params(str(tmp_path))
  params.put_bool('SpeedLimitAssistLossChime', enabled)
  monkeypatch.setattr(events, 'PARAMS', params)
  plan = custom.LongitudinalPlanSP.new_message()
  plan.speedLimit.assist.heldTarget = 65. * CV.MPH_TO_MS
  alert = sla_alert(events.EventNameSP.speedLimitDataLost, plan)
  assert alert.alert_text_1 == 'Speed limit data lost, holding 65 mph'
  assert alert.duration == int(4. / DT_CTRL)
  assert alert.audible_alert == (events.AudibleAlertSP.promptSingleLow if enabled else events.AudibleAlert.none)


@pytest.mark.parametrize('name,event_type,sound', [
  ('fcw', upstream.ET.PERMANENT, events.AudibleAlert.warningSoft),
  ('driverDistracted2', upstream.ET.PERMANENT, events.AudibleAlert.promptDistracted),
  ('steerSaturated', upstream.ET.WARNING, events.AudibleAlert.promptRepeat),
  ('buttonCancel', upstream.ET.USER_DISABLE, events.AudibleAlert.disengage),
], ids=['fcw', 'driver-monitoring', 'steer-saturated', 'disengage'])
def test_safety_alerts_retain_sounds(name, event_type, sound):
  receiver = upstream.Events()
  receiver.add(getattr(upstream.EventName, name))
  alert, = receiver.create_alerts([event_type])
  assert alert.audible_alert == sound
