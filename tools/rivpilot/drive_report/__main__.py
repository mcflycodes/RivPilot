"""Run with python -m tools.rivpilot.drive_report."""
import argparse
import json
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from tools.rivpilot.drive_report.report import make_report, render_markdown


def main() -> None:
  parser = argparse.ArgumentParser(description="Grade a RivPilot drive from local log segments.")
  parser.add_argument("route", help="archive route name, without the final segment number")
  parser.add_argument("--realdata", type=Path, required=True, help="directory containing ROUTE--SEGMENT directories")
  parser.add_argument("--logs", choices=("auto", "rlog", "qlog"), default="auto", help="auto prefers rlogs per segment")
  parser.add_argument("--timezone", default="UTC", help="IANA time zone for event times")
  output = parser.add_mutually_exclusive_group()
  output.add_argument("--format", choices=("markdown", "json"), default="markdown", help="output format on stdout")
  output.add_argument("--out", type=Path, help="write both ROUTE.md and ROUTE.json here")
  args = parser.parse_args()
  try:
    report = make_report(args.realdata, args.route, args.logs, args.timezone)
    markdown = render_markdown(report)
    data = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.out:
      args.out.mkdir(parents=True, exist_ok=True)
      (args.out / f"{args.route}.md").write_text(markdown, encoding="utf-8")
      (args.out / f"{args.route}.json").write_text(data, encoding="utf-8")
    else:
      print(data if args.format == "json" else markdown, end="")
  except (OSError, ValueError, ZoneInfoNotFoundError) as exc:
    parser.exit(1, f"drive-report: {exc}\n")


if __name__ == "__main__":
  main()
