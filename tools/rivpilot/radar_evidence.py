"""Collect two independent runs of the synthetic Rivian native acados regressions in Linux CI."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

TEST = "openpilot/selfdrive/test/longitudinal_maneuvers/test_rivian_radar_fallback.py"
SCENARIOS = ("short_gap_braking", "short_gap_hard_braking", "stopped_40mph", "optimistic_launch")
REPORTS = {f"radar_fallback_{name}.json": name for name in SCENARIOS}
MAX_BYTES = 256 * 1024
FIELDS = {"t", "x", "v", "a", "gap", "closing", "lead_v", "lead_tau"}


def number(value) -> bool:
  return type(value) in (int, float) and math.isfinite(value)


def history(scenario: str, data: dict) -> list[dict]:
  if not isinstance(data, dict) or data.keys() != {"rows", "summary"}:
    raise ValueError("expected rows and summary")
  rows = data["rows"]
  if not isinstance(rows, list) or len(rows) != 400:
    raise ValueError("expected 400 frames")
  for i, row in enumerate(rows):
    if not isinstance(row, dict) or row.keys() != FIELDS | {"ttc", "fcw"} or not all(number(row[k]) for k in FIELDS):
      raise ValueError(f"invalid frame {i}")
    if type(row["fcw"]) is not bool or row["t"] != 100. + (i + 1) * .05 or row["closing"] != row["v"] - row["lead_v"]:
      raise ValueError(f"inconsistent frame {i}")
    ttc = row["ttc"]
    if row["closing"] > 1e-6:
      if not number(ttc) or ttc != row["gap"] / row["closing"]:
        raise ValueError(f"invalid TTC at frame {i}")
    elif ttc is not None:
      raise ValueError(f"unexpected TTC at frame {i}")

  # Identify the scenario independently of its filename, including the two different lead decelerations.
  gap, decel = {"short_gap_braking": (26.8224, 3.5), "short_gap_hard_braking": (26.8224, 5.),
                "stopped_40mph": (80., 0.), "optimistic_launch": (6., 0.)}[scenario]
  if not math.isclose(rows[0]["gap"], gap) or not math.isclose(rows[0]["lead_v"] - rows[1]["lead_v"], .05 * decel):
    raise ValueError(f"wrong scenario for {scenario}")

  minimum = min((r["ttc"] for r in rows if r["ttc"] is not None), default=None)
  expected = {"min_gap": min(r["gap"] for r in rows), "min_ttc": minimum, "fcw": any(r["fcw"] for r in rows)}
  summary = data["summary"]
  if json.dumps(summary, sort_keys=True) != json.dumps(expected, sort_keys=True):
    raise ValueError("invalid summary")
  return rows


def metrics(scenario: str, raw: bytes) -> dict:
  report = json.loads(raw)
  # Require the native writer's exact encoding. Reject duplicate keys, NaNs and extra data.
  if not isinstance(report, dict) or report.keys() != {"BEFORE", "AFTER"} or raw != (json.dumps(report, allow_nan=False) + "\n").encode():
    raise ValueError("invalid native report")
  before, after = (history(scenario, report[side]) for side in ("BEFORE", "AFTER"))
  old, new = report["BEFORE"]["summary"], report["AFTER"]["summary"]
  # Match check_pair's closing threshold. A missing launch pair is not a zero-second change.
  paired = [a["ttc"] - b["ttc"] for b, a in zip(before, after, strict=True) if b["closing"] > .3 and a["closing"] > .3]
  if scenario != "optimistic_launch" and not paired:
    raise ValueError("missing paired closing frames")
  result = {
    "sha256": hashlib.sha256(raw).hexdigest(), "before": old, "after": new,
    "min_gap_delta_m": new["min_gap"] - old["min_gap"],
    "min_ttc_delta_s": None if None in (old["min_ttc"], new["min_ttc"]) else new["min_ttc"] - old["min_ttc"],
    "paired_closing_frames": len(paired), "worst_paired_ttc_delta_s": min(paired, default=None),
  }
  if scenario == "optimistic_launch":
    result.update(pre_launch_before_m=before[59]["x"], pre_launch_after_m=after[59]["x"], max_pre_launch_after_m=max(r["x"] for r in after[:60]),
                  pre_launch_delta_m=after[59]["x"] - before[59]["x"], departure_after_m=after[-1]["x"])
  return result


def run_once() -> dict[str, bytes]:
  with tempfile.TemporaryDirectory() as directory:
    subprocess.run([sys.executable, "tools/test_runner.py", "-j", "1", "-v", TEST],
                   env={**os.environ, "ACADOS_REPORT_DIR": directory}, check=True)
    root = Path(directory)
    if root.is_symlink() or {p.name for p in root.iterdir()} != REPORTS.keys():
      raise ValueError("expected exactly four radar reports")
    reports = {}
    for name in REPORTS:
      path = root / name
      info = path.lstat()
      if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= MAX_BYTES:
        raise ValueError(f"invalid file or size for {name}")
      reports[name] = path.read_bytes()
    return reports


def main() -> None:
  env = os.environ
  sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
  if sha != env["GITHUB_SHA"] or not re.fullmatch("[0-9a-f]{40}", env["SOURCE_SHA"]):
    raise ValueError("invalid checkout or source SHA")
  if not __debug__ or env.get("PYTHONOPTIMIZE") or (env["RUNNER_OS"], env["RUNNER_ARCH"]) != ("Linux", "X64"):
    raise ValueError("require Linux x64 with assertions enabled")
  reports = run_once()
  repeat = run_once()
  results = {}
  for name, scenario in REPORTS.items():
    if reports[name] != repeat[name]:
      raise ValueError(f"non-deterministic report {name}")
    results[name] = metrics(scenario, reports[name])

  manifest = {"checkout_sha": sha, "source_sha": env["SOURCE_SHA"], "run_id": env["GITHUB_RUN_ID"], "attempt": env["GITHUB_RUN_ATTEMPT"],
              "identical_runs": 2, "reports": results}
  text = json.dumps(manifest, indent=2, allow_nan=False) + "\n"
  output = Path(env["RUNNER_TEMP"]) / "radar-evidence"
  output.mkdir()
  for name, raw in reports.items():
    (output / name).write_bytes(raw)
  (output / "manifest.json").write_text(text)
  print(text)
  with Path(env["GITHUB_STEP_SUMMARY"]).open("a") as summary:
    summary.write("## Native radar fallback (Linux x64)\n\nDeltas are AFTER minus BEFORE. Null paired TTC means no qualifying frames.\n\n")
    summary.write(f"```json\n{text}```\n")


if __name__ == "__main__":
  main()
