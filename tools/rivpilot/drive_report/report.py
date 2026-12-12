"""Build a JSON-compatible report and render its Markdown counterpart."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from tools.rivpilot.drive_report.logs import local_events, read_drive, segment_logs
from tools.rivpilot.drive_report.metrics import analyze


def make_report(directory: Path, route: str, kind: str = "auto", timezone: str = "UTC") -> dict:
  zone = ZoneInfo(timezone)
  segments = list(segment_logs(directory, route, kind))
  if not segments:
    raise ValueError(f"no {kind} logs found for {route} under {directory}")
  drive = read_drive((n, local_events(path)) for n, path in segments)
  if drive.start is None or drive.end is None:
    raise ValueError(f"no timestamped log messages in {route}")
  result = analyze(drive)

  for section in ("standstill_departures", "speed_tracking", "stops", "lane_changes"):
    group = result[section]
    collections = group.values() if isinstance(group, dict) else (group,)
    for events in collections:
      if not isinstance(events, list):
        continue
      for event in events:
        for key in tuple(event):
          if key == "t" or key.endswith("_t"):
            timestamp = event.pop(key)
            prefix = "" if key == "t" else key[:-2] + "_"
            event[prefix + "route_seconds"] = timestamp - drive.start if timestamp is not None else None
            if timestamp is not None and drive.wall_offset is not None:
              wall = datetime.fromtimestamp(timestamp + drive.wall_offset, zone)
              event[prefix + "local_time"] = wall.isoformat(timespec="milliseconds")

  return {"schema_version": 2, "route": route, "timezone": timezone, "recorded_commit": drive.recorded_commit,
          "segments": [{"number": n, "log": path.name} for n, path in segments],
          "elapsed_seconds": drive.end - drive.start, **result}


def display(value) -> str:
  if value is None:
    return "—"
  if isinstance(value, bool):
    return "yes" if value else "no"
  if isinstance(value, float):
    return f"{value:.5g}"
  if isinstance(value, list):
    return ", ".join(map(str, value)) or "—"
  return str(value).replace("|", r"\|").replace("\n", " ")


def table(rows, columns, available=True) -> list[str]:
  if not rows:
    return ["No events in observed samples." if available else "Required telemetry unavailable.", ""]
  return ["| " + " | ".join(label for label, _ in columns) + " |",
          "| " + " | ".join("---" for _ in columns) + " |",
          *["| " + " | ".join(display(row.get(key)) for _, key in columns) + " |" for row in rows], ""]


WHEN = (("Route s", "route_seconds"), ("Local time", "local_time"))


def coverage_line(report: dict, section: str) -> list[str]:
  coverage = report["coverage"][section]
  services = ", ".join(f"{name} {n:,}" for name, n in coverage["service_frames"].items())
  joined = ", ".join(f"{name.replace('_', ' ')} {n:,}" for name, n in coverage["joined_car_state_frames"].items())
  lines = [f"Valid service frames · {services}"]
  if joined:
    lines.append(f"Car-state frames with usable signals · {joined}")
  return [*lines, ""]


def render_markdown(report: dict) -> str:
  lines = [f"# Drive report for {report['route']}", "",
           f"{len(report['segments'])} log segments · {report['elapsed_seconds'] / 60.:.2f} min elapsed · {report['timezone']}", "",
           "A dash denotes an unavailable measurement. Downsampled logs can miss peaks and short transitions.", ""]
  departures = report["standstill_departures"]
  lines += ["## Standstill departures", "",
            "Peaks during the first four seconds of a lateral-active pull-away. Wheel touch uses the vehicle sensor.", ""]
  lines += coverage_line(report, "standstill_departures")
  lines += table(departures["events"], (*WHEN, ("Signed peak angle change (deg)", "peak_angle_change_deg"),
                 ("Max absolute angle change (deg)", "max_abs_angle_change_deg"), ("Peak commanded |torque| (CAN units)", "peak_torque_can"),
                 ("Peak |model curvature| (1/m)", "peak_desired_curvature_per_m"), ("Wheel touched", "wheel_touched"),
                 ("Observed window (s)", "window_seconds")),
                 report["coverage"]["standstill_departures"]["joined_car_state_frames"]["lateral"] > 0)
  lines += [f"Maximum stopping drift from 3 to 0.3 m/s (deg) · {display(departures['signed_max_stopping_drift_deg'])}", ""]
  if departures["stopping_drift"]:
    lines += table(departures["stopping_drift"], (*WHEN, ("Signed stopping drift (deg)", "peak_angle_change_deg"),
                   ("Direction", "direction")))

  lines += ["## Speed tracking", "",
            "A burst spans up to two seconds. Grading requires two seconds of tracking at the old target.", ""]
  lines += coverage_line(report, "speed_tracking")
  speed_rows = []
  for row in report["speed_tracking"]:
    if row["target_reached"] is False:
      from_final = row["observation_seconds"]
      from_burst = from_final + row["route_seconds"] - row["onset_route_seconds"]
      row = {**row, "time_to_within_1_mph_s": f"not reached in {from_final:.2f} s",
             "time_from_burst_start_to_within_1_mph_s": f"not reached in {from_burst:.2f} s"}
    speed_rows.append(row)
  lines += table(speed_rows, (*WHEN, ("From (mph)", "from_mph"), ("To (mph)", "to_mph"),
                 ("Grade", "grade"), ("From final change (s)", "time_to_within_1_mph_s"),
                 ("From burst start (s)", "time_from_burst_start_to_within_1_mph_s"), ("Observed (s)", "observation_seconds"),
                 ("Final shortfall (mph)", "final_shortfall_mph"), ("Largest shortfall (mph)", "largest_shortfall_mph"),
                 ("Dominant limiter", "limiter"), ("Recovery active", "recovery_active"), ("Recovery evidence", "recovery_source"),
                 ("Combined Speed", "combined_speed_states"), ("Steady error (mph)", "steady_state_error_mph"),
                 ("Steady error grade", "steady_state_grade"), ("vEgo overshoot (mph)", "overshoot_v_ego_mph"),
                 ("Cluster overshoot (mph)", "overshoot_cluster_mph")),
                 report["coverage"]["speed_tracking"]["joined_car_state_frames"]["target"] > 0)

  alerts = report["alerts"]
  lines += ["## Alerts", ""]
  lines += coverage_line(report, "alerts")
  if alerts["state_observed"]:
    lines += [f"{alerts['observed_seconds'] / 60.:.2f} observed min · Soundd rule · {alerts['soundd_rule']}", ""]
    columns = (("Alert type", "alert_type"), ("Sound", "sound"), ("Count", "count"), ("Per hour", "per_hour"))
    lines += [f"Sound transitions · {alerts['audible_total']} ({display(alerts['audible_per_hour'])}/h)", ""]
    lines += table(alerts["audible"], columns)
    lines += [f"Emulated chime starts · {alerts['emulated_chime_total']} ({display(alerts['emulated_chimes_per_hour'])}/h)", ""]
    lines += table(alerts["emulated_chimes"], columns)
    lines += ["Visual-only selections", ""]
    lines += table([{"name": name, "n": n} for name, n in alerts["visual_only"].items()],
                   (("Alert type", "name"), ("Count", "n")))
  else:
    lines += ["Required telemetry unavailable.", ""]

  lines += ["## Stops", ""]
  lines += coverage_line(report, "stops")
  lines += table(report["stops"], (*WHEN, ("40 mph crossing (route s)", "crossing_40_route_seconds"),
                 ("Near-stop (route s)", "near_stop_route_seconds"), ("Outcome", "outcome"),
                 ("Min speed (mph)", "min_speed_mph"), ("Peak decel (m/s²)", "peak_decel_mps2"),
                 ("Sustained braking (route s)", "braking_route_seconds"), ("First model braking (route s)", "model_braking_route_seconds"),
                 ("Braking to minimum (s)", "model_braking_to_stop_s"), ("Recovery in prior 10 s", "recovery_in_previous_10s"),
                 ("Recovery evidence", "recovery_source"), ("Combined Speed", "combined_speed_states")),
                 report["coverage"]["stops"]["joined_car_state_frames"]["acceleration"] > 0)

  lanes = report["lane_changes"]
  lines += ["## Lane changes", ""]
  lines += coverage_line(report, "lane_changes")
  lines += [f"Blinker activations {lanes['blinker_activations']} · Started {lanes['started']} · " +
            f"Completed {lanes['completed']} · Aborted {lanes['aborted']} · Cancelled before start {lanes['cancelled_before_start']}", ""]
  lines += table(lanes["events"], (*WHEN, ("Direction", "direction"), ("Started (route s)", "started_route_seconds"),
                 ("Ended (route s)", "end_route_seconds"), ("Outcome", "outcome"), ("Reasons", "reasons")),
                 report["coverage"]["lane_changes"]["joined_car_state_frames"]["lane_state"] > 0)

  summary = report["summary"]
  overrides = summary["driver_overrides"]
  lines += ["## Summary", ""]
  lines += coverage_line(report, "summary")
  if not summary["engagement_observed"]:
    return "\n".join([*lines, "Required telemetry unavailable.", ""])
  lines += [f"- Engaged time · {summary['engaged_seconds'] / 60.:.2f} min",
            f"- Engaged distance · {summary['engaged_distance_miles']:.2f} mi",
            f"- Disengagements · {summary['disengagements']}",
            f"- Driver overrides · {overrides['gas']} gas, {overrides['brake']} brake, {overrides['steering']} steering", ""]
  return "\n".join(lines)
