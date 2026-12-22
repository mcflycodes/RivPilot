"""Build gate report: one JSON file with everything, and a markdown file a person reads first."""
import json
import math
from collections import Counter
from pathlib import Path

from tools.rivpilot.gate.inbuild.worker import redact


def number(x, digits=3) -> str:
  if x is None or (isinstance(x, float) and math.isnan(x)):
    return "-"
  if isinstance(x, float):
    return f"{x:.{digits}f}".rstrip("0").rstrip(".") if abs(x) < 1e6 else f"{x:.3g}"
  return str(x)


def limit_text(limit) -> str:
  return ", ".join(f"{k} {number(v)}" for k, v in limit.items() if k in ("min", "max")) + (" (optional)" if limit.get("optional") else "")


def reason(result) -> str:
  parts = []
  if result.get("error"):
    return result["error"]
  if result.get("invalid"):
    parts.append("cannot be judged: " + "; ".join(result["invalid"][:2]) + (f" (and {len(result['invalid']) - 2} more)" if len(result["invalid"]) > 2 else ""))
  if result["moved"]:
    parts.append("moved: " + ", ".join(result["moved"][:6]) + (" ..." if len(result["moved"]) > 6 else ""))
  new = [m for m in result["out_of_bounds"] if m not in result["existing"]]
  worsened = result.get("worsened", [])
  if new:
    parts.append("out of bounds: " + ", ".join(new))
  if worsened:
    parts.append("out of bounds on the baseline too, and worse: " + ", ".join(worsened))
  on_the_road = result.get("recorded_out_of_bounds", [])
  if on_the_road:
    parts.append("out of bounds in the recording: " + ", ".join(f"{m['metric']} {number(m['value'])} (made by the {m['by']})" for m in on_the_road))
  known = [m for m in result["existing"] if m not in worsened]
  if known:
    parts.append("out of bounds on the baseline too: " + ", ".join(known))
  if result["declared"]:
    parts.append("declared: " + ", ".join(result["declared"][:4]) + (" ..." if len(result["declared"]) > 4 else ""))
  return "; ".join(parts)


def markdown(report) -> str:
  results = report["results"]
  lines = ["# Build gate report", ""]
  base, cand = report["builds"]["baseline"], report["builds"]["candidate"]
  counts = report["counts"]
  known = f"{counts['known_out_of_bounds']} with a bound failure the baseline shares" + (", which fail in strict mode" if report.get("strict") else "")
  lines += [f"- Baseline: `{base['label']}` {base.get('commit') or ''}{' (modified tree)' if base.get('dirty') else ''}",
            f"- Candidate: `{cand['label']}` {cand.get('commit') or ''}{' (modified tree)' if cand.get('dirty') else ''}",
            f"- Scenarios: {len(results)} from `{report['manifest']['name']}` ({report['manifest']['digest']})",
            f"- Verdict: **{report['verdict']}** ({counts['pass']} pass, {counts['fail']} fail, {counts.get('invalid', 0)} could not be judged, "
            + f"{counts['not_run']} not run; {known})",
            f"- Recordings out of bounds for the build that made them: {counts.get('recorded_out_of_bounds', 0)} "
            + "(counted whatever the verdict of the scenario)", ""]
  for warning in report.get("warnings", []):
    lines.append(f"> Warning: {warning}")
  if report.get("warnings"):
    lines.append("")

  lines += ["## By kind", "",
            "| kind | scenarios | pass | fail: changed | fail: out of bounds | known: out of bounds on the baseline too | could not be judged | not run |",
            "|---|---:|---:|---:|---:|---:|---:|---:|"]
  for kind in sorted({r["kind"] for r in results}):
    rows = [r for r in results if r["kind"] == kind]
    ran = [r for r in rows if not r.get("error")]
    cells = [kind, len(rows), sum(r["verdict"] == "PASS" for r in ran), sum(r["difference"] == "FAIL" for r in ran),
             sum(r["bounds"] == "FAIL" for r in ran), sum(bool(r["existing"]) for r in ran), sum(r["verdict"] == "INVALID" for r in ran),
             len(rows) - len(ran)]
    lines.append("| " + " | ".join(str(c) for c in cells) + " |")
  lines.append("")

  moved = Counter(m for r in results if not r.get("error") for m in r["moved"])
  if moved:
    lines += ["## Metrics that moved without being declared", "", "| metric | scenarios |", "|---|---:|"]
    lines += [f"| {name} | {count} |" for name, count in moved.most_common()]
    lines.append("")
  declared = Counter(m for r in results if not r.get("error") for m in r["declared"])
  if declared:
    lines += ["## Declared changes seen", "", "| metric | scenarios |", "|---|---:|"]
    lines += [f"| {name} | {count} |" for name, count in declared.most_common()]
    lines.append("")

  lines += ["## Scenarios", "", "| scenario | kind | verdict | changed | bounds | why |", "|---|---|---|---|---|---|"]
  for r in results:
    if r.get("error"):
      lines.append(f"| {r['id']} | {r['kind']} | NOT RUN | - | - | {r['error']} |")
    else:
      lines.append(f"| {r['id']} | {r['kind']} | {r['verdict']} | {r['difference']} | {r['bounds']} | {reason(r)} |")
  lines.append("")

  failing = [r for r in results if not r.get("error") and (r["verdict"] != "PASS" or r["out_of_bounds"] or r.get("recorded_out_of_bounds"))]
  if failing:
    lines += ["## Failing scenarios, scenarios that could not be judged and known bound failures in detail", ""]
  for r in failing:
    lines += [f"### {r['id']} ({r['kind']})", ""]
    if r["note"]:
      lines += [r["note"], ""]
    if r.get("invalid"):
      lines += ["Cannot be judged:", "", *(f"- {problem}" for problem in r["invalid"]), ""]
    shown = [m for m in r["metrics"] if m["status"] in ("moved", "declared")]
    if shown:
      lines += ["| metric | baseline | candidate | change | tolerance | status |", "|---|---:|---:|---:|---:|---|"]
      for m in shown:
        change = "appeared or vanished" if m["appeared"] else number(m["delta"])
        lines.append(f"| {m['metric']} | {number(m['baseline'])} | {number(m['candidate'])} | {change} | {number(m['tolerance'])} | {m['status']} |")
      lines.append("")
    checks = [c for c in r["checks"] if c["status"] != "not this build" or c["baseline_status"] != "not this build"]
    if checks:
      lines += ["| bound | on | limit | baseline | candidate | baseline result | candidate result |", "|---|---|---|---:|---:|---|---|"]
      for c in checks:
        status = c["status"] + (" (worse than the baseline)" if c.get("worsened") else "")
        cells = [c["metric"], c["on"], limit_text(c["limit"]), number(c["baseline"]), number(c["candidate"]), c["baseline_status"], status]
        lines.append("| " + " | ".join(cells) + " |")
      lines.append("")
    for label, values in r["fidelity"].items():
      shown = ", ".join(f"{k} {number(v['value']) if v['status'] in ('ok', 'off') else v['status']}" for k, v in values.items())
      lines += [f"Replay against its own recording ({label}): {shown}", ""]
  return "\n".join(lines) + "\n"


def clean(value):
  """What may be written: every text without a vehicle identification number, whoever put it there (a label,
  a note, a manifest name, an error), and every number one JSON has. A value that is not a number becomes null."""
  if isinstance(value, str):
    return redact(value)
  if isinstance(value, float):
    return value if math.isfinite(value) else None
  if isinstance(value, dict):
    return {clean(k) if isinstance(k, str) else k: clean(v) for k, v in value.items()}
  if isinstance(value, list | tuple):
    return [clean(v) for v in value]
  return value


def write(report, out_dir: Path) -> tuple[Path, Path]:
  out_dir.mkdir(parents=True, exist_ok=True)
  json_path, md_path = out_dir / "report.json", out_dir / "report.md"
  report = clean(report)
  json_path.write_text(json.dumps(report, indent=1, sort_keys=True, allow_nan=False))
  md_path.write_text(markdown(report))
  return json_path, md_path
