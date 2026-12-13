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


def planner(t, mph, recovering=None, winner="model", source="cruise", accel=0., combined=None):
  data = {"vTarget": mph * MPH, "aTarget": accel, "longitudinalPlanSource": source}
  if recovering is not None:
    data["finalLimiter"] = {"baseTarget": mph * MPH, "recovering": recovering, "winner": winner, "baseSource": source}
  if combined is not None:
    data["combinedSpeed"] = combined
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
  assert standstill["signed_max_stopping_drift_deg"] == -14.
  drift, = standstill["stopping_drift"]
  assert (drift["peak_angle_change_deg"], drift["direction"]) == (-14., "right")
  departure, = standstill["events"]
  assert departure["peak_angle_change_deg"] == -78.
  assert departure["max_abs_angle_change_deg"] == 78.
  assert departure["peak_torque_can"] == 90.
  assert departure["peak_desired_curvature_per_m"] == pytest.approx(0.2)
  assert departure["wheel_touched"] is True


@pytest.mark.parametrize("published", [True, False])
def test_speed_step_and_recovery_evidence(tmp_path, published):
  events = []
  for i in range(26):
    t = i / 2.
    target = 63 if i < 5 else 64 if i < 8 else 70
    speed = 63 if i < 10 else 69.5 if i == 10 else 71.
    events += [control(t), model(t), message(t, "longitudinalPlan"),
               planner(t, target, None if not published else i in (8, 9), accel=0.3 if i in (8, 9) else 0.,
                       combined={"enabled": True, "modelControls": True} if published else None),
               car(t, speed * MPH, vEgoCluster=(speed + 1.) * MPH)]
  step, = report(tmp_path, events)["speed_tracking"]
  assert step["from_mph"] == pytest.approx(63.)
  assert step["to_mph"] == pytest.approx(70.)
  assert step["grade"] == "graded"
  assert step["time_to_within_1_mph_s"] == pytest.approx(1.)
  assert step["time_from_burst_start_to_within_1_mph_s"] == pytest.approx(2.5)
  assert step["combined_speed_states"] == (["model"] if published else [])
  assert step["recovery_active"] is True
  assert step["recovery_source"] == ("published" if published else "inferred")
  assert step["limiter"] == ("model" if published else "recovery")
  assert ("recovery" in step["limiter_seconds"]) is not published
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
  events = []
  for i in range(31):
    t = i / 10.
    decel = 0. if t < 0.5 else -2.5 if i == 17 else -1.
    speed = 43. if i < 5 else max(0., 43. - 2. * (i - 5))
    events += [control(t), model(t, decel), planner(t, 50., t < 0.5), car(t, speed * MPH, aEgo=decel)]
  stop, = report(tmp_path, events)["stops"]
  assert stop["outcome"] == "under control"
  assert stop["peak_decel_mps2"] == 2.5
  assert stop["model_braking_route_seconds"] == 0.5
  assert stop["model_braking_to_stop_s"] == pytest.approx(2.2)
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


def test_overlapping_segments_preserve_departure_and_chime(tmp_path):
  setting = {"alertType": "speedBelowTarget/warning/episode/123:1", "alertSound": "prompt", "alertSize": "small"}
  report(tmp_path, [control(0.), car(0., 0.), car(.3, 1.), message(.35, "selfdriveState", **setting), car(.4, 2.)])
  result = report(tmp_path, [control(.375), message(.38, "selfdriveState", **setting), car(.39, 2.5),
                            car(.5, 4.), message(.55, "selfdriveState", **setting)], segment=1)
  assert len(result["standstill_departures"]["events"]) == 1
  assert result["summary"]["engaged_seconds"] == pytest.approx(.5)
  assert result["alerts"]["audible_total"] == result["alerts"]["emulated_chime_total"] == 1
  assert result["alerts"]["observed_seconds"] == pytest.approx(.2)


@pytest.mark.parametrize(("driver_braked", "expected"), [(True, "driver braked"), (False, "disengaged")])
def test_approach_survives_disengagement_and_reports_near_stop(tmp_path, driver_braked, expected):
  events = []
  for i in range(39):
    t = i / 10.
    speed = max(4., 44. - 2. * i) if i < 24 else min(25., 4. + 2. * (i - 23))
    decel = -0.7 if i < 21 else 1.
    events += [control(t, i < 10), planner(t, 50., False, accel=decel),
               car(t, speed * MPH, aEgo=decel, brakePressed=driver_braked and 11 <= i < 20)]
  stop, = report(tmp_path, events)["stops"]
  assert stop["outcome"] == expected
  assert stop["min_speed_mph"] == pytest.approx(4.)
  assert stop["crossing_40_route_seconds"] == pytest.approx(.2)
  assert stop["near_stop_route_seconds"] == pytest.approx(2.)
  assert stop["model_braking_route_seconds"] is None


@pytest.mark.parametrize("rebound", [True, False])
def test_stop_requires_sustained_braking_on_uninterrupted_approach(tmp_path, rebound):
  events = []
  for i in range(56):
    t = i / 10.
    if rebound:
      speed = 44. - 2. * i if i < 10 else 26. + (i - 9) if i < 20 else max(0., 36. - 2. * (i - 20))
      brake = -0.6 if i < 10 or i >= 20 else 0.6
    else:
      speed = max(0., 42. - i)
      brake = -0.03 if i != 13 else -0.3
    events += [control(t), planner(t, 50., False, accel=brake), model(t, brake), car(t, speed * MPH, aEgo=brake)]
  assert report(tmp_path, events)["stops"] == []


def test_speed_step_marks_old_target_not_tracking(tmp_path):
  events = []
  for i in range(26):
    t = i / 4.
    events += [control(t), planner(t, 52. if i < 12 else 63., False), car(t, 63. * MPH)]
  step, = report(tmp_path, events)["speed_tracking"]
  assert step["grade"] == "not graded (not tracking)"
  for field in ("time_to_within_1_mph_s", "time_from_burst_start_to_within_1_mph_s",
                "steady_state_error_mph", "overshoot_v_ego_mph", "overshoot_cluster_mph"):
    assert step[field] is None


def test_speed_overshoot_waits_for_crossing_and_steady_grade_requires_clear_road(tmp_path):
  events = []
  for i in range(26):
    t = i / 2.
    target = 60. if i < 6 else 65.
    speed = 60. if i <= 6 else 64.5 if i < 9 else 66. if i < 11 else 72.
    cluster = 75. if i < 9 or i >= 11 else 67.
    source = "lead0" if i >= 11 else "cruise"
    events += [control(t), model(t), planner(t, target, False, winner="mpc"),
               message(t, "longitudinalPlan", hasLead=i >= 11, shouldStop=i >= 11, longitudinalPlanSource=source),
               car(t, speed * MPH, vEgoCluster=cluster * MPH)]
  step, = report(tmp_path, events)["speed_tracking"]
  assert step["time_to_within_1_mph_s"] == .5
  assert step["overshoot_v_ego_mph"] == pytest.approx(1., abs=1e-5)
  assert step["overshoot_cluster_mph"] == pytest.approx(2., abs=1e-5)
  assert step["steady_state_error_mph"] is None
  assert step["steady_state_grade"] == "not graded (no steady clear-road window)"


@pytest.mark.parametrize(("reason", "event_name", "torque"), [
  ("no nudge", None, 0.), ("held torque before the blinker", None, 2.),
  ("laneChangeBlocked", "laneChangeBlocked", 0.), ("roadEdge", "laneChangeRoadEdge", 0.),
])
def test_lane_cancellation_reports_observed_reason(tmp_path, reason, event_name, torque):
  events = [control(0.), model(0.), car(0., 20., steeringTorque=torque)]
  for t in (.2, .4, .6):
    if event_name == "laneChangeBlocked":
      events.append(message(t, "onroadEvents", names=[event_name]))
    elif event_name:
      events.append(message(t, "onroadEventsSP", events=[{"name": event_name}]))
    events += [control(t), model(t, state="preLaneChange" if t < .6 else "off"),
               car(t, 20., leftBlinker=t < .6, steeringTorque=torque)]
  lanes = report(tmp_path, events)["lane_changes"]
  assert lanes["aborted"] == lanes["started"] == 0
  assert lanes["cancelled_before_start"] == 1
  event, = lanes["events"]
  assert event["outcome"] == "cancelled before start"
  assert {reason, "blinker off"} <= set(event["reasons"])


def test_guard_chime_episode_takeover_and_reshow(tmp_path):
  guard = "speedBelowTarget/warning/episode/1:1"
  stop = "uncertainStop/warning/episode/1:1"
  events = [car(0., 20.)]
  for i, (alert, sound) in enumerate([(guard, "prompt"), (stop, "prompt"), ("", "none"),
                                      (guard, "prompt"), (stop, "prompt"), (guard[:-1] + "2", "prompt")]):
    events.append(message(i * .8, "selfdriveState", alertType=alert, alertSound=sound, alertSize="small"))
  alerts = report(tmp_path, events)["alerts"]
  assert alerts["audible_total"] == 2
  assert alerts["emulated_chime_total"] == 3
  assert {a["alert_type"]: a["count"] for a in alerts["emulated_chimes"]} == {"speedBelowTarget/warning": 2, "uncertainStop/warning": 1}


def test_road_edge_chime_yields_to_other_prompt_and_does_not_replay(tmp_path):
  road = "laneChangeRoadEdge/warning/episode/1"
  choices = [(road, "prompt"), ("laneChangePaused/warning", "prompt"), (road, "prompt"),
             ("", "none"), (road, "prompt"), (road[:-1] + "2", "prompt")]
  events = [car(0., 20.)]
  for i, (alert, sound) in enumerate(choices):
    events.append(message(i * .8, "selfdriveState", alertType=alert, alertSound=sound, alertSize="small"))
  alerts = report(tmp_path, events)["alerts"]
  assert alerts["audible_total"] == 2
  assert alerts["emulated_chime_total"] == 3


def test_missing_service_coverage_is_visible_in_both_formats(tmp_path):
  result = report(tmp_path, [car(0., 15.), car(1., 15.)])
  coverage = result["coverage"]
  assert coverage["alerts"]["service_frames"] == {"selfdriveState": 0}
  assert coverage["speed_tracking"]["joined_car_state_frames"]["target"] == 0
  assert coverage["standstill_departures"]["joined_car_state_frames"]["wheel_touch"] == 0
  assert coverage["stops"]["service_frames"]["carState"] == 2
  assert result["alerts"]["visual_only"] is None
  assert result["alerts"]["audible_total"] is None
  assert result["summary"]["engaged_seconds"] is None
  markdown = render_markdown(result)
  assert "Required telemetry unavailable." in markdown
  assert "selfdriveState 0" in markdown
  assert "wheel touch 0" in markdown


def test_published_limiter_follows_dominant_winner(tmp_path):
  events = []
  for i in range(30):
    t = i / 2.
    target = 46. if i < 6 else 52. if i < 16 else 48.
    speed = 46. if i < 10 else 52. if i < 18 else 48.
    winner = "model" if 7 <= i < 10 else "cruise"
    events += [control(t), planner(t, target, winner == "model", winner=winner, source="speedLimitAssist"), car(t, speed * MPH)]
  model_step, cruise_step = report(tmp_path, events)["speed_tracking"]
  assert model_step["limiter"] == "model"
  assert model_step["limiter_seconds"]["model"] > model_step["limiter_seconds"]["speed limit cap"]
  assert cruise_step["limiter"] == "speed limit cap"


def test_unreached_graded_step_reports_both_shortfalls(tmp_path):
  events = []
  for i in range(14):
    t = i / 2.
    target = 46. if i < 6 else 52.
    speed = 46. if i <= 6 else 38. if i == 9 else 43.
    events += [control(t), planner(t, target, False), car(t, speed * MPH)]
  result = report(tmp_path, events)
  step, = result["speed_tracking"]
  assert step["grade"] == "graded"
  assert step["target_reached"] is False
  assert step["final_shortfall_mph"] == pytest.approx(9., abs=1e-5)
  assert step["largest_shortfall_mph"] == pytest.approx(14., abs=1e-5)
  row = next(line for line in render_markdown(result).splitlines() if "not reached in" in line)
  assert "not reached in 3.50 s" in row
  assert "| 9 | 14 |" in row


def test_stop_without_longitudinal_control_is_not_engaged(tmp_path):
  events = []
  for i in range(25):
    t = i / 10.
    speed = max(0., 43. - 2. * i)
    events += [control(t, False), car(t, speed * MPH, aEgo=-1., brakePressed=True)]
  stop, = report(tmp_path, events)["stops"]
  assert stop["outcome"] == "not engaged"


@pytest.mark.parametrize(("commit", "rule", "accepted"), [
  ("a5bd40ac95a06310b3e3e4eac4618b71ee55e861", "guard episodes", "speedBelowTarget/warning"),
  ("b86e390e396937d20e9c6850d4225b9601cf3d03", "road-edge episodes", "laneChangeRoadEdge/warning"),
])
def test_recorded_commit_selects_soundd_rule(tmp_path, commit, rule, accepted):
  events = [message(0., "initData", gitCommit=commit), car(0., 20.)]
  for i, kind in enumerate(("speedBelowTarget", "speedBelowTarget", "laneChangeRoadEdge", "laneChangeRoadEdge"), start=1):
    events.append(message(i * .2, "selfdriveState", alertType=f"{kind}/warning/episode/{i}", alertSound="prompt", alertSize="small"))
  result = report(tmp_path, events)
  alerts = result["alerts"]
  assert alerts["soundd_rule"] == rule
  assert alerts["audible_total"] == 1
  assert alerts["emulated_chime_total"] == (2 if rule == "guard episodes" else 3)
  selected = {a["alert_type"]: a["count"] for a in alerts["emulated_chimes"]}
  assert selected[accepted] == 2
  assert rule in render_markdown(result)


def test_reached_step_excludes_longer_cruise_hold_from_limiter(tmp_path):
  events = []
  for t in range(16):
    target = 60. if t < 3 else 66.
    speed = 60. + min(6., 1.5 * max(0, t - 3))
    winner = "model" if 3 <= t < 7 else "cruise"
    events += [control(t), planner(t, target, False, winner=winner), car(t, speed * MPH)]
  step, = report(tmp_path, events)["speed_tracking"]
  assert step["target_reached"] is True
  assert step["time_to_within_1_mph_s"] == 4.
  assert step["observation_seconds"] == 12.
  assert step["limiter"] == "model"
  assert step["limiter_seconds"] == {"model": 4.}
