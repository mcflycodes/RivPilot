#!/usr/bin/env python3
"""Replay labelled camera recognition events through the sign-confirmed raise's agreement test.

Input: a recognition-events CSV with one row per camera reading run (columns CAN_mph, OSM_mph_at_onset, and
optionally route, MST, road), as the owner's camera-evidence analysis writes it. Optionally a posted-signs CSV
(columns mst, posted_mph, and optionally route; posted_mph "unreadable" rows are skipped) giving the sign truth
near each event. Every event is scored with the production agreement test on both values converted to m/s:

  confirmed      the camera and the map read the same value, so the raise would have been authorized
  false raise    a confirmed event whose posted sign, within --window seconds of the event, reads a different value
  no truth       a confirmed event with no readable posted sign in the window (reported, not counted as false)
  camera higher  events where the camera read above the map (never a raise without agreement)

Prints a summary and, with --json, the figures as JSON. Offline evidence about the agreement rule only: it says
nothing about hold, drop or qualification timing, which the planner tests cover.

  uv run --no-sync python -m tools.rivpilot.replay.sign_confirm_replay EVENTS.csv [--signs SIGNS.csv] [--window 5] [--json]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

from tools.rivpilot.tests import host_env  # noqa: F401  (host params/msgq stand-ins before any openpilot import)
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import agrees


def _mph(text: str) -> float:
  try:
    return float(text)
  except (TypeError, ValueError):
    return 0.


def _time(text: str) -> float | None:
  try:
    return datetime.fromisoformat(text).timestamp()
  except (TypeError, ValueError):
    return None


def load_events(path: Path) -> list[dict]:
  with open(path, newline="") as f:
    return [{"route": row.get("route", ""), "time": _time(row.get("MST", "")), "road": row.get("road", ""),
             "camera_mph": _mph(row.get("CAN_mph", "")), "map_mph": _mph(row.get("OSM_mph_at_onset", ""))}
            for row in csv.DictReader(f)]


def load_signs(path: Path | None) -> list[dict]:
  if path is None:
    return []
  with open(path, newline="") as f:
    return [{"route": row.get("route", ""), "time": _time(row.get("mst", "")), "posted_mph": _mph(row.get("posted_mph", ""))}
            for row in csv.DictReader(f)]


def nearest_sign(event: dict, signs: list[dict], window: float) -> dict | None:
  """The readable posted sign closest in time within the window, on the event's route when both name one."""
  best = None
  for sign in signs:
    if sign["posted_mph"] <= 0. or sign["time"] is None or event["time"] is None:
      continue
    if event["route"] and sign["route"] and event["route"] != sign["route"]:
      continue
    gap = abs(sign["time"] - event["time"])
    if gap <= window and (best is None or gap < best[0]):
      best = (gap, sign)
  return best[1] if best else None


def replay(events: list[dict], signs: list[dict], window: float) -> dict:
  out = {"events": len(events), "confirmed": 0, "false_raises": 0, "confirmed_with_truth": 0, "confirmed_without_truth": 0,
         "camera_higher_than_map": 0, "camera_lower_than_map": 0, "map_missing": 0, "false_raise_rows": []}
  for event in events:
    camera, limit = event["camera_mph"] * CV.MPH_TO_MS, event["map_mph"] * CV.MPH_TO_MS
    if limit <= 0.:
      out["map_missing"] += 1
    elif camera > limit + 1e-9:
      out["camera_higher_than_map"] += 1
    elif camera < limit - 1e-9:
      out["camera_lower_than_map"] += 1
    if not agrees(camera, limit):
      continue
    out["confirmed"] += 1
    sign = nearest_sign(event, signs, window)
    if sign is None:
      out["confirmed_without_truth"] += 1
      continue
    out["confirmed_with_truth"] += 1
    if abs(sign["posted_mph"] - event["camera_mph"]) > 1e-9:
      out["false_raises"] += 1
      out["false_raise_rows"].append({"route": event["route"], "road": event["road"], "confirmed_mph": event["camera_mph"],
                                      "posted_mph": sign["posted_mph"]})
  return out


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
  parser.add_argument("events", type=Path)
  parser.add_argument("--signs", type=Path)
  parser.add_argument("--window", type=float, default=5., help="seconds between a posted sign and an event for the sign to be its truth")
  parser.add_argument("--json", action="store_true")
  args = parser.parse_args(argv)
  result = replay(load_events(args.events), load_signs(args.signs), args.window)
  if args.json:
    print(json.dumps(result, indent=2))
  else:
    summary = (f"{result['events']} events: {result['confirmed']} confirmed by exact agreement " +
               f"({result['confirmed_with_truth']} with a posted sign in the window, {result['confirmed_without_truth']} without), " +
               f"{result['false_raises']} false raise(s); camera higher than map on {result['camera_higher_than_map']}, " +
               f"lower on {result['camera_lower_than_map']}, map missing on {result['map_missing']}")
    print(summary)
    for row in result["false_raise_rows"]:
      print(f"  false raise: route {row['route']} {row['road']}: confirmed {row['confirmed_mph']:g}, posted {row['posted_mph']:g}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
