"""Build gate report: one JSON file with everything, and a markdown file a person reads first."""
import fcntl
import hashlib
import json
import math
import os
import re
import secrets as secrets_lib
from collections import Counter
from pathlib import Path

from tools.rivpilot.gate import private
from tools.rivpilot.gate.inbuild.worker import redact, redact_unknown


def number(x, digits=3) -> str:
  if x is None or (isinstance(x, float) and math.isnan(x)):
    return "-"
  if isinstance(x, float):
    return f"{x:.{digits}f}".rstrip("0").rstrip(".") if abs(x) < 1e6 else f"{x:.3g}"
  return str(x)


def limit_text(limit) -> str:
  return ", ".join(f"{k} {number(v)}" for k, v in limit.items() if k in ("min", "max")) + (" (optional)" if limit.get("optional") else "")


def on_the_road_text(miss) -> str:
  """A limit missed in the recording: by which build, and by whose read of the recording where that is not plain."""
  text = f"{miss['metric']} {number(miss['value'])} (made by the {miss['by']}"
  if miss.get("conflict"):
    # the two builds do not read the recording the same: what each reads is said, and the miss is kept
    reads = ", ".join(f"the {role} reads {number(value)}" for role, value in sorted(miss.get("read", {}).items()))
    text += f"; the two builds read the recording differently: {reads}"
  elif miss.get("read_by") and miss["read_by"] != miss["by"]:
    text += f", as the {miss['read_by']} read the recording"
  return text + ")"


def reason(result) -> str:
  parts = []
  if result.get("error"):
    # what the truck did on the road is said even when nothing could be replayed
    on_the_road = result.get("recorded_out_of_bounds", [])
    road = "; out of bounds in the recording: " + ", ".join(on_the_road_text(m) for m in on_the_road)
    return result["error"] + (road if on_the_road else "")
  if result.get("invalid"):
    parts.append("cannot be judged: " + "; ".join(result["invalid"][:2]) + (f" (and {len(result['invalid']) - 2} more)" if len(result["invalid"]) > 2 else ""))
  if result.get("inconclusive"):
    parts.append("inconclusive for a release: " + "; ".join(result["inconclusive"]))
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
    parts.append("out of bounds in the recording: " + ", ".join(on_the_road_text(m) for m in on_the_road))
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
            + "(counted whatever the verdict of the scenario)",
            f"- Replay not shown to reproduce the recording: {counts.get('fidelity_not_established', 0)} scenarios "
            + ("(not judged: this is a release run)" if report.get("release") else "(compared build against build only; not a verdict to release on)"),
            ""]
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
      lines.append(f"| {r['id']} | {r['kind']} | NOT RUN | - | - | {reason(r)} |")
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
    if r.get("inconclusive"):
      lines += ["Inconclusive for a release:", "", *(f"- {problem}" for problem in r["inconclusive"]), ""]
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


def clean(value, secrets=(), unknown=False):
  """What may be written: every text without a vehicle identification number, whoever put it there (a label,
  a note, a manifest name, an error), and every number one JSON has. A value that is not a number becomes null.
  secrets are numbers this run knows of, taken out wherever they stand, also run together with other text.
  unknown: the run does not know the number of every car it wrote about, so a number run together with other
  text cannot be looked for by value, and every long run of letters and digits that could hold one goes."""
  if isinstance(value, str):
    return redact_unknown(value, secrets) if unknown else redact(value, secrets)
  if isinstance(value, float):
    return value if math.isfinite(value) else None
  if isinstance(value, dict):
    return {clean(k, secrets, unknown) if isinstance(k, str) else k: clean(v, secrets, unknown) for k, v in value.items()}
  if isinstance(value, list | tuple):
    return [clean(v, secrets, unknown) for v in value]
  return value


NAMED = re.compile(r"`report\.json` of this run: sha256 `([0-9a-f]{64})`")


LOCK = ".report.lock"


def pair_problem(out_dir: Path) -> str | None:
  """Why report.json and report.md in a directory are not one run's pair, or None when they are. The two are
  read under the lock they are replaced under.

  A check writes nothing. The lock is the file a run made there (write), opened to read: where there is none,
  no run of this gate is replacing the pair, and the two are read as they stand; nothing is made in its place.
  A link under the lock's name is not followed, and neither is one under the name of either file, with a lock
  there or without: the pair that is checked is the two files in this directory, and a link to a pair that is
  whole somewhere else is no pair here (private.read_bytes)."""
  json_path, md_path = out_dir / "report.json", out_dir / "report.md"
  try:
    try:
      lock = os.open(out_dir / LOCK, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
      data, written = private.read_bytes(json_path), private.read_bytes(md_path)
    else:
      try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
          data, written = private.read_bytes(json_path), private.read_bytes(md_path)
        finally:
          fcntl.flock(lock, fcntl.LOCK_UN)
      finally:
        os.close(lock)
  except OSError as e:
    return f"the report cannot be read: {e}"
  try:
    text = written.decode()
  except UnicodeDecodeError:
    return "report.md is not the text a run writes"
  named = NAMED.findall(text)
  if len(named) != 1:
    return "report.md does not name the report.json it was written with"
  if named[0] != hashlib.sha256(data).hexdigest():
    return "report.md was written with another report.json than the one beside it: the two are from different runs, or a run was cut off between them"
  # and it says what that report.json holds: the text is written from the file, so it can be written again
  try:
    expected = text_for(data)
  except (ValueError, KeyError, TypeError, AttributeError) as e:
    return f"report.json cannot be read as a report: {type(e).__name__}"
  if text != expected:
    return "report.md is not the text this report.json is written out as: it was changed after the run, or written by another version of the gate"
  return None


def text_for(data: bytes) -> str:
  """report.md for the bytes of a report.json: the text of what those bytes hold, and their digest."""
  return markdown(json.loads(data)) + f"\n`report.json` of this run: sha256 `{hashlib.sha256(data).hexdigest()}`\n"


def write(report, out_dir: Path, secrets=(), unknown=False) -> tuple[Path, Path]:
  """Both files of one run, each put in place whole, one after the other under a lock. Two runs that write
  to the same directory therefore do not interleave, and a reader that takes the lock sees a pair of one run.

  The two replacements are still two steps. A run that is killed between them leaves the new report.json
  beside the old report.md. Nothing can prevent that; it can be seen: report.md names the digest of the
  report.json it was written with, and pair_problem() checks it. report.md is written from the bytes of
  report.json and from nothing else, so pair_problem() can also check that it still says what they hold."""
  private.make_dirs(out_dir)  # (its owner's alone where this makes it; a directory that is there is left as it is)
  json_path, md_path = out_dir / "report.json", out_dir / "report.md"
  data = json.dumps(clean(report, secrets, unknown), indent=1, sort_keys=True, allow_nan=False).encode()
  text = text_for(data)
  own = secrets_lib.token_hex(8)
  staged = [(out_dir / f".{path.name}.{own}.tmp", path, content) for path, content in ((json_path, data), (md_path, text.encode()))]
  try:
    for tmp, _, content in staged:
      private.write_bytes(tmp, content)  # (a report is a new file each time, its owner's alone)
    with open(out_dir / LOCK, "a", opener=private.owner_only) as lock:  # (the file of that name: a link there is not followed)
      fcntl.flock(lock, fcntl.LOCK_EX)
      try:
        for tmp, path, _ in staged:
          os.replace(tmp, path)
      finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
  finally:
    for tmp, _, _ in staged:
      tmp.unlink(missing_ok=True)
  return json_path, md_path
