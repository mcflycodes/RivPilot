"""Markdown summary of one or two combined-speed replay runs, for a PR body: every figure comes from the CSVs.

  uv run --no-sync python -m tools.rivpilot.replay.summarize --osm DIR [--nomap DIR]

DIR holds routes.csv and events.csv as written by tools.rivpilot.replay.combined_speed.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path


def _rows(path: Path) -> list[dict[str, str]]:
  with path.open(newline="") as fh:
    return list(csv.DictReader(fh))


def route_table(routes: list[dict[str, str]]) -> list[str]:
  lines = ["| Route | Active frames | Recorded e2e | Arbiter gives the model | Asks refused by map | Soft refusal would leave under-speed | "
           + "Recorded under-speed | Lookups mean / p99 / max | Horizon max |",
           "|---|---:|---:|---:|---:|---:|---:|---|---:|"]
  for r in routes:
    lines.append(f"| {r['route']} | {r['active_frames']} | {r['rec_e2e_pct']} % | {r['model_pct']} % ({r['model_frames']} frames) | "
                 + f"{r['refused_frames']} frames ({r['refused_s']} s) | {r['soft_refusal_underspeed_s']} s | {r['recorded_underspeed_s']} s | "
                 + f"{r['lookup_ms_mean']} / {r['lookup_ms_p99']} / {r['lookup_ms_max']} ms | {r['horizon_m_max']} m |")
  return lines


def verdict_table(events: list[dict[str, str]]) -> list[str]:
  lines = ["| Event kind | Events | yes | review | no | n/a |", "|---|---:|---:|---:|---:|---:|"]
  for kind in ("underspeed", "stop", "pull-away", "slowdown"):
    rows = [e for e in events if e["kind"] == kind]
    c = Counter(e["owner_requirement"] for e in rows)
    lines.append(f"| {kind} | {len(rows)} | {c.get('yes', 0)} | {c.get('review', 0)} | {c.get('no', 0)} | {c.get('n/a', 0)} |")
  return lines


def event_rows(events: list[dict[str, str]], kinds: tuple[str, ...], verdicts: tuple[str, ...] | None = None) -> list[str]:
  lines = ["| Kind | Route/seg/s | From → min mph | Set | Lead | Recorded | Map | Control | Arbiter | Meets req. | Note |",
           "|---|---|---|---:|---|---|---|---|---|---|---|"]
  for e in events:
    if e["kind"] not in kinds or (verdicts is not None and e["owner_requirement"] not in verdicts):
      continue
    lines.append(f"| {e['kind']} | {e['route'][:8]}/{e['segment']}/{e['seg_s']} | {e['v_start_mph']} → {e['v_min_mph']} | {e['v_cruise_mph']} | {e['lead']} | "
                 + f"{e['recorded']} | {e['evidence']} | {e['control']} | {e['arbiter']} | {e['owner_requirement']} | {e['note']} |")
  return lines


def summarize(osm: Path, nomap: Path | None) -> str:
  out = ["### With the map", ""] + route_table(_rows(osm / "routes.csv")) + [""]
  events = _rows(osm / "events.csv")
  out += verdict_table(events) + ["", "Every event that is not a plain `yes` (the full tables are in the replay report):", ""]
  out += event_rows(events, ("underspeed", "stop", "pull-away", "slowdown"), ("review", "no")) + [""]
  out += ["Mapped-control stops, holds and hand-backs:", ""] + event_rows([e for e in events if e["kind"] in ("stop", "pull-away")
                                                                             and (e["evidence"] == "control_ahead" or "hold" in e["arbiter"])],
                                                                            ("stop", "pull-away")) + [""]
  if nomap is not None:
    out += ["### Without the map (all evidence unknown)", ""] + route_table(_rows(nomap / "routes.csv")) + [""]
    out += verdict_table(_rows(nomap / "events.csv")) + [""]
  return "\n".join(out)


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--osm", type=Path, required=True)
  parser.add_argument("--nomap", type=Path)
  args = parser.parse_args()
  print(summarize(args.osm, args.nomap))


if __name__ == "__main__":
  main()
