from unittest.mock import patch

from opendbc.car.structs import car
from openpilot.cereal import custom, log, messaging
from openpilot.common.parameterized import parameterized
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import EventName, Events
from openpilot.sunnypilot.selfdrive.selfdrived import events as sp_events
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import ET, EmptyAlert


def make_chime(mici, green, lead):
  plan = messaging.new_message("longitudinalPlanSP").longitudinalPlanSP
  plan.e2eAlerts.greenLightAlert = green
  plan.e2eAlerts.leadDepartAlert = lead
  plan.init("events", 1)[0].name = custom.OnroadEventSP.EventName.e2eChime

  events = sp_events.EventsSP()
  events.add_from_msg(plan.events)
  args = [car.CarParams.new_message(), car.CarState.new_message(), {"longitudinalPlanSP": plan}, False, 0, None]
  with patch.object(sp_events, "IS_MICI", mici):
    chime, = events.create_alerts([ET.PERMANENT], args)
  return chime


class TestE2eChimeAlert(OpenpilotTestCase):
  @parameterized.expand([
    ("green_light", True, True, False, "Green Light"),
    ("lead_departure", True, False, True, "Car Ahead Moved"),
    ("both", True, True, True, "Green Light"),
    ("large_screen", False, True, True, ""),
  ])
  def test_single_plan_latches_chime(self, name, mici, green, lead, text):
    chime = make_chime(mici, green, lead)
    am = AlertManager()
    am.add_many(1, [chime])
    for frame in (1, 1 + int(3. / DT_CTRL)):
      am.process_alerts(frame, set())
      self.assertEqual(am.current_alert.alert_text_1, text)
      self.assertEqual(am.current_alert.alert_size, log.SelfdriveState.AlertSize.none)
      self.assertEqual(am.current_alert.audible_alert, log.SelfdriveState.AudibleAlert.prompt)
    am.process_alerts(frame + 1, set())
    self.assertIs(am.current_alert, EmptyAlert)

  def test_fcw_takes_priority(self):
    chime = make_chime(True, True, False)
    events = Events()
    events.add(EventName.fcw)
    fcw, = events.create_alerts([ET.PERMANENT])
    am = AlertManager()
    am.add_many(1, [fcw, chime])
    am.process_alerts(1, set())
    self.assertIs(am.current_alert, fcw)
