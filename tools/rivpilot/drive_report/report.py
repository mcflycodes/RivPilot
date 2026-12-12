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
  if not drive.chunks or drive.start is None or drive.end is None:
    raise ValueError(f"no valid carState samples in {route}")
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

  return {"schema_version": 1, "route": route, "timezone": timezone,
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


def table(rows, columns) -> list[str]:
  if not rows:
    return ["No events observed.", ""]
  return ["| " + " | ".join(label for label, _ in columns) + " |",
          "| " + " | ".join("---" for _ in columns) + " |",
          *["| " + " | ".join(display(row.get(key)) for _, key in columns) + " |" for row in rows], ""]


WHEN = (("Route s", "route_seconds"), ("Local time", "local_time"))


def render_markdown(report: dict) -> str:
  lines = [f"# Drive report for {report['route']}", "",
           f"{len(report['segments'])} log segments · {report['elapsed_seconds'] / 60.:.2f} min elapsed · {report['timezone']}", "",
           "A dash denotes an unavailable measurement. Downsampled logs can miss peaks and short transitions.", ""]
  departures = report["standstill_departures"]
  lines += ["## Standstill departures", "",
            "Peaks during the first four seconds of a lateral-active pull-away. Wheel touch uses the vehicle sensor.", ""]
  lines += table(departures["events"], (*WHEN, ("Signed peak angle change (deg)", "peak_angle_change_deg"),
                 ("Max absolute angle change (deg)", "max_abs_angle_change_deg"), ("Peak |torque| (CAN units)", "peak_torque_can"),
                 ("Peak |model curvature| (1/m)", "peak_desired_curvature_per_m"), ("Wheel touched", "wheel_touched"),
                 ("Observed window (s)", "window_seconds")))
  lines += [f"Maximum stopping drift from 3 to 0.3 m/s (deg) · {display(departures['max_stopping_drift_deg'])}", ""]
  if departures["stopping_drift"]:
    lines += table(departures["stopping_drift"], (*WHEN, ("Stopping drift (deg)", "max_abs_angle_change_deg")))

  lines += ["## Speed tracking", "",
            "Nearby target changes are grouped over gaps of up to one second. Response time starts at the final target change.",
            "Steady-state error is the median signed vEgo error over the last five seconds at that target.", ""]
  lines += table(report["speed_tracking"], (*WHEN, ("From (mph)", "from_mph"), ("To (mph)", "to_mph"),
                 ("Within 1 mph (s)", "time_to_within_1_mph_s"), ("Observed (s)", "observation_seconds"),
                 ("Dominant limiter", "limiter"), ("Recovery active", "recovery_active"), ("Recovery evidence", "recovery_source"),
                 ("Steady error (mph)", "steady_state_error_mph"), ("vEgo overshoot (mph)", "overshoot_v_ego_mph"),
                 ("Cluster overshoot (mph)", "overshoot_cluster_mph")))

  alerts = report["alerts"]
  lines += ["## Alerts", "",
            f"Audible selections · {alerts['audible_total']} over {alerts['observed_seconds'] / 60.:.2f} min ({display(alerts['audible_per_hour'])}/h).",
            "Counted on transitions into a different nonzero alert sound.", ""]
  lines += table(alerts["audible"], (("Alert type", "alert_type"), ("Sound", "sound"), ("Count", "count"), ("Per hour", "per_hour")))
  lines += ["Visual-only selections", ""]
  lines += table([{"name": name, "n": n} for name, n in alerts["visual_only"].items()],
                 (("Alert type", "name"), ("Count", "n")))

  lines += ["## Stops", ""]
  lines += table(report["stops"], (*WHEN, ("Peak decel (m/s²)", "peak_decel_mps2"), ("First model braking (route s)", "model_braking_route_seconds"),
                 ("Braking to stop (s)", "model_braking_to_stop_s"), ("Recovery in prior 10 s", "recovery_in_previous_10s"),
                 ("Recovery evidence", "recovery_source")))

  lanes = report["lane_changes"]
  lines += ["## Lane changes", "",
            f"Blinker activations {lanes['blinker_activations']} · Started {lanes['started']} · " +
            f"Completed {lanes['completed']} · Aborted {lanes['aborted']}", ""]
  lines += table(lanes["events"], (*WHEN, ("Direction", "direction"), ("Started (route s)", "started_route_seconds"),
                 ("Ended (route s)", "end_route_seconds"), ("Outcome", "outcome"), ("Reasons", "reasons")))

  summary = report["summary"]
  overrides = summary["driver_overrides"]
  lines += ["## Summary", "",
            f"- Engaged time · {summary['engaged_seconds'] / 60.:.2f} min",
            f"- Engaged distance · {summary['engaged_distance_miles']:.2f} mi",
            f"- Disengagements · {summary['disengagements']}",
            f"- Driver overrides · {overrides['gas']} gas, {overrides['brake']} brake, {overrides['steering']} steering", ""]
  return "\n".join(lines)
