"""Synthetic logs exercise every report section without device or archive access."""
from pathlib import Path

import pytest

from openpilot.cereal import log
from tools.rivpilot.drive_report.logs import MPH
from tools.rivpilot.drive_report.report import make_report, render_markdown

ROUTE = "00000001--synthetic"


def message(t, topic, **values):
  event = log.Event.new_message(logMonoTime=round((t + 100) * 1e9), valid=True)
  if topic == "onroadEvents":
    entries = event.init(topic, len(values["names"]))
    for entry, name in zip(entries, values["names"], strict=True):
      entry.name = name
  else:
    event.init(topic).from_dict(values)
  return event


def car(t, speed, **values):
  return message(t, "carState", vEgo=speed, **values)


def control(t, active=True):
  return message(t, "carControl", enabled=active, longActive=active, latActive=active)


def model(t, accel=0., curvature=0., state="off", probability=0.):
  return message(t, "modelV2", action={"desiredAcceleration": accel, "desiredCurvature": curvature},
                 meta={"laneChangeState": state, "desireState": [0., 0., 0., probability, 0.]})


def planner(t, mph, recovering=None, winner="model", source="cruise", accel=0.):
  data = {"vTarget": mph * MPH, "aTarget": accel, "longitudinalPlanSource": source}
  if recovering is not None:
    data["finalLimiter"] = {"baseTarget": mph * MPH, "recovering": recovering, "winner": winner, "baseSource": source}
  return message(t, "longitudinalPlanSP", **data)


def report(tmp_path: Path, events, segment=0, log_name="rlog", kind="auto"):
  path = tmp_path / f"{ROUTE}--{segment}" / log_name
  path.parent.mkdir(exist_ok=True)
  path.write_bytes(b"".join(e.to_bytes() for e in events))
  return make_report(tmp_path, ROUTE, kind)


def test_standstill_departure_and_stopping_drift(tmp_path):
  events = [control(0.), car(0., 4., steeringAngleDeg=50.)]
  for t, speed, angle in [(0.2, 2.5, 44.), (0.4, 0., 30.), (0.6, 0.5, 35.),
                          (0.8, 2., -20.), (1., 4., -48.), (1.2, 5., -40.)]:
    events += [control(t), model(t, curvature=-0.2 if t == 1. else 0.),
               message(t, "carOutput", actuatorsOutput={"torqueOutputCan": -90 if t == 1. else 0.}),
               message(t, "carStateSP", wheelTouchValid=True, wheelTouched=t == 1.), car(t, speed, steeringAngleDeg=angle)]
  standstill = report(tmp_path, events)["standstill_departures"]
  assert standstill["max_stopping_drift_deg"] == 14.
  departure, = standstill["events"]
  assert departure["peak_angle_change_deg"] == -78.
  assert departure["max_abs_angle_change_deg"] == 78.
  assert departure["peak_torque_can"] == 90.
  assert departure["peak_desired_curvature_per_m"] == pytest.approx(0.2)
  assert departure["wheel_touched"] is True


@pytest.mark.parametrize("published", [True, False])
def test_speed_step_and_recovery_evidence(tmp_path, published):
  events = []
  for i in range(18):
    t = i / 2.
    target = 63 if i < 2 else 64 if i == 2 else 70
    speed = 63 if i < 5 else 69.5 if i == 5 else 71.
    events += [control(t), model(t), planner(t, target, None if not published else i in (3, 4),
                                            accel=0.3 if i in (3, 4) else 0.),
               car(t, speed * MPH, vEgoCluster=(speed + 1.) * MPH)]
  step, = report(tmp_path, events)["speed_tracking"]
  assert step["from_mph"] == pytest.approx(63.)
  assert step["to_mph"] == pytest.approx(70.)
  assert step["time_to_within_1_mph_s"] == pytest.approx(1.)
  assert step["recovery_active"] is True
  assert step["recovery_source"] == ("published" if published else "inferred")
  assert step["limiter"] == "recovery"
  assert step["steady_state_error_mph"] == pytest.approx(1., abs=1e-5)
  assert step["overshoot_v_ego_mph"] == pytest.approx(1., abs=1e-5)
  assert step["overshoot_cluster_mph"] == pytest.approx(2., abs=1e-5)


def test_alerts_count_sound_transitions_and_visual_selections(tmp_path):
  events = [car(0., 0.)]
  for i, (name, sound) in enumerate([("speedBelowTarget/warning", "prompt"), ("speedBelowTarget/warning", "none"),
                                     ("speedLimitPending/warning", "none"), ("uncertainStop/warning", "none"),
                                     ("e2eChime/permanent", "prompt"), ("ldw/permanent", "prompt"),
                                     ("driverUnresponsive2/warning", "promptDistracted"), ("e2eChime/permanent", "prompt")]):
    events.append(message(i / 2., "selfdriveState", alertType=name, alertSound=sound, alertSize="small"))
  result = report(tmp_path, events)
  alerts = result["alerts"]
  assert alerts["audible_total"] == 3
  assert alerts["observed_seconds"] == 3.5
  assert alerts["audible_per_hour"] == pytest.approx(3 * 3600 / 3.5)
  assert alerts["visual_only"]["speedBelowTarget"] == 0
  assert alerts["visual_only"]["speedLimitPending"] == 1
  assert alerts["visual_only"]["uncertainStop"] == 1
  assert "driverUnresponsive" not in repr(result)
  assert "promptDistracted" not in render_markdown(result)


def test_stop_from_forty_and_recovery_lookback(tmp_path):
  data = [(43, 0., 0., True), (42, -0.3, -0.4, False), (38, -0.5, -0.6, False),
          (18, -2.5, -2., False), (0, -1., -1., False), (0, 0., 0., False)]
  events = []
  for i, (speed, actual, predicted, recovering) in enumerate(data):
    t = i / 2.
    events += [control(t), model(t, predicted), planner(t, 50., recovering), car(t, speed * MPH, aEgo=actual)]
  stop, = report(tmp_path, events)["stops"]
  assert stop["peak_decel_mps2"] == 2.5
  assert stop["model_braking_route_seconds"] == 0.5
  assert stop["model_braking_to_stop_s"] == 1.5
  assert stop["recovery_in_previous_10s"] is True
  assert stop["recovery_source"] == "published"


def test_lane_changes_completion_and_abort_reasons(tmp_path):
  events = []
  rows = [(False, "off"), (True, "preLaneChange"), (True, "laneChangeStarting"), (True, "off"),
          (False, "off"), (True, "preLaneChange"), (True, "laneChangeStarting"), (True, "off"), (False, "off")]
  for i, (signal, state) in enumerate(rows):
    t = i / 2.
    events += [control(t), model(t, state=state, probability=0. if i == 3 else 0.2)]
    if i == 7:
      events += [message(t, "onroadEvents", names=["laneChangeBlocked"]),
                 message(t, "onroadEventsSP", events=[{"name": "laneChangeRoadEdge"}]),
                 message(t, "selfdriveStateSP", laneChangePaused=True)]
    events.append(car(t, 20., leftBlinker=signal, steeringPressed=i == 7, steeringTorque=-3. if i == 7 else 0.))
  result = report(tmp_path, events)["lane_changes"]
  assert (result["blinker_activations"], result["started"], result["completed"], result["aborted"]) == (2, 2, 1, 1)
  assert result["events"][1]["reasons"] == ["laneChangeBlocked", "paused", "roadEdge", "torque"]


def test_summary_uses_qlogs_and_does_not_bridge_missing_segments(tmp_path):
  report(tmp_path, [control(0.), car(0., 10.), control(1.), car(1., 10., gasPressed=True, steeringPressed=True),
                    control(2., False), car(2., 10., brakePressed=True)], log_name="qlog")
  result = report(tmp_path, [control(3.), car(3., 10.), control(4.), car(4., 10.)], segment=2, log_name="qlog", kind="qlog")
  assert result["segments"] == [{"number": 0, "log": "qlog"}, {"number": 2, "log": "qlog"}]
  assert result["summary"] == {"engaged_seconds": 3., "engaged_distance_miles": pytest.approx(30. / 1609.344),
                               "disengagements": 1, "driver_overrides": {"gas": 1, "brake": 1, "steering": 1},
                               "engagement_observed": True}
  markdown = render_markdown(result)
  for heading in ("Standstill departures", "Speed tracking", "Alerts", "Stops", "Lane changes", "Summary"):
    assert f"## {heading}" in markdown
