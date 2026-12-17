from typing import cast

from opendbc.car.structs import car
from openpilot.cereal import custom, messaging
from openpilot.common.parameterized import parameterized
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib.e2e_alerts_helper import E2EAlertsHelper
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP


class TestE2EAlertsHelper(OpenpilotTestCase):
  def setUp(self):
    params = Params()
    params.put_bool("GreenLightAlert", True)
    params.put_bool("LeadDepartAlert", True)

    self.helper = E2EAlertsHelper()
    self.events = EventsSP()
    self.car_state = car.CarState.new_message(gearShifter="drive", standstill=True)
    self.car_control = car.CarControl.new_message()
    self.model = messaging.new_message("modelV2").modelV2
    self.model.position.x = [5.]
    self.radar = messaging.new_message("radarState").radarState
    self.sm = cast(messaging.SubMaster, {
      "carState": self.car_state,
      "carControl": self.car_control,
      "modelV2": self.model,
      "radarState": self.radar,
    })

  def tick(self, frames):
    alerts = []
    for _ in range(frames):
      self.events.clear()
      self.helper.update(self.sm, self.events)
      green, lead = self.helper.green_light_alert, self.helper.lead_depart_alert
      if green:
        alerts.append("green")
      if lead:
        alerts.append("lead")
      expected_events = [custom.OnroadEventSP.EventName.e2eChime] if green or lead else []
      self.assertEqual(self.events.names, expected_events)
    return alerts

  def move(self, speed, frames):
    self.car_state.vEgo = speed
    self.car_state.standstill = False
    self.assertEqual(self.tick(frames), [])
    self.car_state.vEgo = 0.
    self.car_state.standstill = True

  def stop(self, alert):
    self.model.position.x = [5.]
    self.radar.leadOne.present = alert == "lead"
    self.radar.leadOne.dRel = 4.
    self.assertEqual(self.tick(80), [])

  def departure_signal(self, alert):
    if alert == "green":
      self.model.position.x = [35.]
    else:
      self.radar.leadOne.dRel = 6.

  @parameterized.expand([("green",), ("lead",)])
  def test_one_chime_until_sustained_drive(self, alert):
    self.move(3., 20)
    self.stop(alert)
    self.departure_signal(alert)
    self.assertEqual(self.tick(20), [alert])

    # Radar flicker, accelerator input, creep, brief speed spikes and cruise
    # activity at the stop can interrupt eligibility without clearing the latch.
    self.radar.leadOne.present = not self.radar.leadOne.present
    self.assertEqual(self.tick(2), [])
    self.stop(alert)
    self.departure_signal(alert)
    self.assertEqual(self.tick(20), [])

    self.car_state.gasPressed = True
    self.assertEqual(self.tick(2), [])
    self.car_state.gasPressed = False
    self.car_control.enabled = True
    self.assertEqual(self.tick(20), [])
    self.car_control.enabled = False
    self.move(1., 60)
    self.move(3., 19)
    self.assertEqual(self.tick(1), [])
    self.move(3., 19)
    self.stop(alert)
    self.departure_signal(alert)
    self.assertEqual(self.tick(20), [])

    self.move(3., 20)
    self.stop(alert)
    self.departure_signal(alert)
    self.assertEqual(self.tick(20), [alert])

  def test_green_light_needs_eight_consecutive_long_paths(self):
    self.move(3., 20)
    self.stop("green")
    self.departure_signal("green")
    self.assertEqual(self.tick(7), [])
    self.model.position.x = [5.]
    self.assertEqual(self.tick(1), [])
    self.departure_signal("green")
    self.assertEqual(self.tick(7), [])
    self.assertEqual(self.tick(1), ["green"])

  @parameterized.expand([
    (alert, gear, cruise)
    for alert in ("green", "lead")
    for gear, cruise in (("park", False), ("reverse", False), ("neutral", False), ("drive", True))
  ])
  def test_eligibility_lost_on_trigger_frame(self, alert, gear, cruise):
    self.move(3., 20)
    self.stop(alert)
    self.departure_signal(alert)
    self.assertEqual(self.tick(7 if alert == "green" else 5), [])

    self.car_state.gearShifter = gear
    self.car_control.enabled = cruise
    self.assertEqual(self.tick(80), [])
