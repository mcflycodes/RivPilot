#!/usr/bin/env python3
"""RivPilot build gate: replay two builds on the same recorded windows and compare what each would have asked for.

  tools/rivpilot/gate/run.py --manifest PACK/manifest.json --baseline TREE --candidate TREE --out DIR

Each TREE is a built checkout (its own .venv, scons run). The gate starts that tree's interpreter for the
replays, so the two builds never share code. The manifest and its recordings stay outside the repository.
Exit status: 0 all scenarios pass, 1 a scenario failed, 2 a scenario could not be run.

See docs/RIVPILOT_BUILD_GATE.md.
"""
import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools.rivpilot.gate import compare, manifest as manifest_lib, report as report_lib
from tools.rivpilot.gate.metrics import Signals
from tools.rivpilot.gate.wire import WIRE_PROFILES

WORKER = Path(__file__).resolve().parent / "inbuild" / "worker.py"
# Phase 1 takes these from the recording instead of running them. A change under them is not tested here.
NOT_REPLAYED = {
  "the driving model and its wrapper (model outputs come from the recording)": (
    "openpilot/selfdrive/modeld/", "openpilot/sunnypilot/modeld", "openpilot/sunnypilot/models/"),
  "selfdrived (engagement comes from the recording)": (
    "openpilot/selfdrive/selfdrived/", "openpilot/sunnypilot/selfdrive/selfdrived/", "openpilot/sunnypilot/mads/"),
  "locationd, calibrationd, lagd, torqued (outputs come from the recording)": ("openpilot/selfdrive/locationd/",),
  "panda safety (refusals are not modelled)": ("panda/", "opendbc_repo/opendbc/safety/"),
}


def git(tree: Path, *args: str) -> str | None:
  try:
    done = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True, timeout=60)
  except (OSError, subprocess.TimeoutExpired):
    return None
  return done.stdout.strip() if done.returncode == 0 else None


def describe_build(spec: str, role: str) -> dict:
  path, _, label = spec.partition("=")
  tree = Path(path).resolve()
  python = tree / ".venv" / "bin" / "python"
  if not python.exists():
    raise SystemExit(f"{role}: {tree} has no .venv/bin/python. Build the tree first (uv sync, scons).")
  commit = git(tree, "rev-parse", "HEAD")
  status = git(tree, "status", "--porcelain", "--untracked-files=no")
  diff = git(tree, "diff", "HEAD") or ""
  return {"role": role, "tree": str(tree), "python": str(python), "label": label or role, "commit": commit, "dirty": bool(status),
          "identity": hashlib.sha256(f"{commit}\n{diff}".encode()).hexdigest()[:16]}


def not_replayed_warnings(base: dict, cand: dict) -> list[str]:
  if not base["commit"] or not cand["commit"] or base["commit"] == cand["commit"]:
    return []
  changed = git(Path(cand["tree"]), "diff", "--name-only", base["commit"], cand["commit"])
  if changed is None:
    return ["could not list the files changed between the two builds, so parts this gate does not replay may have changed unseen"]
  files = changed.splitlines()
  submodules = git(Path(cand["tree"]), "diff", "--submodule=short", base["commit"], cand["commit"], "--", "panda") or ""
  out = []
  for what, prefixes in NOT_REPLAYED.items():
    hits = [f for f in files if f.startswith(prefixes) and "/tests/" not in f]
    if hits or (prefixes[0] == "panda/" and submodules):
      out.append(f"the candidate changes {what}: {', '.join(hits[:5]) or 'panda'}{' ...' if len(hits) > 5 else ''}. This gate does not cover that change.")
  return out


def run_worker(build: dict, scenario: dict, work: Path, reuse: bool, timeout_s: int) -> dict:
  out_dir = work / build["role"] / scenario["id"]
  out_dir.mkdir(parents=True, exist_ok=True)
  job = {k: scenario[k] for k in ("id", "segments", "window") if k in scenario}
  job.update({k: scenario[k] for k in ("params", "pre_roll_s", "post_roll_s", "warm_start", "car_state_from") if k in scenario})
  job.update(build=build["label"], wire_profiles=WIRE_PROFILES)
  key = manifest_lib.digest([job, build["identity"], hashlib.sha256(WORKER.read_bytes()).hexdigest(),
                             hashlib.sha256((WORKER.parent / "warm_start.py").read_bytes()).hexdigest()])
  job["out_dir"] = str(out_dir)
  meta_path = out_dir / "meta.json"
  if reuse and meta_path.exists():
    meta = json.loads(meta_path.read_text())
    if meta.get("key") == key and meta.get("status") == "ok" and (out_dir / "signals.npz").exists():
      return {**meta, "reused": True}
  job_path = out_dir / "job.json"
  job_path.write_text(json.dumps(job))
  env = {**os.environ, "PYTHONPATH": build["tree"], "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
  env.pop("OPENPILOT_PREFIX", None)
  with open(out_dir / "worker.log", "w") as log:
    try:
      subprocess.run([build["python"], str(WORKER), str(job_path)], cwd=build["tree"], env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout_s)
    except subprocess.TimeoutExpired:
      meta_path.write_text(json.dumps({"status": "error", "error": f"worker timed out after {timeout_s} s"}))
  job_path.unlink(missing_ok=True)  # it holds the device params
  if not meta_path.exists():
    return {"status": "error", "error": "worker wrote no result, see worker.log"}
  meta = json.loads(meta_path.read_text())
  meta["key"] = key
  meta_path.write_text(json.dumps(meta, indent=1, sort_keys=True))
  return meta


def load_declarations(args) -> list[Mapping]:
  declared: list[Mapping] = []
  if args.declarations:
    declared.extend(json.loads(Path(args.declarations).read_text()))
  for item in args.declare:
    scope, _, metric = item.partition(":")
    declared.append({"kind": scope or "*", "metric": metric or "*", "reason": "declared on the command line"})
  return declared


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--manifest", required=True, help="scenario manifest (JSON), kept outside the repository")
  parser.add_argument("--baseline", required=True, help="built tree of the baseline build, optionally TREE=label")
  parser.add_argument("--candidate", required=True, help="built tree of the candidate build, optionally TREE=label")
  parser.add_argument("--out", required=True, help="directory for report.md and report.json")
  parser.add_argument("--work", help="directory for replay outputs (default: OUT/work)")
  parser.add_argument("--jobs", type=int, default=max((os.cpu_count() or 4) // 3, 1), help="replays to run at once (each starts about five processes)")
  parser.add_argument("--only", action="append", default=[], help="only scenarios whose id or kind matches this glob (repeatable)")
  parser.add_argument("--declare", action="append", default=[], metavar="KIND:METRIC", help="a change this build means to make; globs allowed (repeatable)")
  parser.add_argument("--declarations", help="JSON list of {kind|scenario, metric, reason}")
  parser.add_argument("--reuse", action="store_true", help="reuse replay outputs in the work directory when build, scenario and worker are unchanged")
  parser.add_argument("--strict", action="store_true", help="also fail on bounds the baseline misses as well")
  parser.add_argument("--timeout", type=int, default=900, help="seconds allowed per replay")
  args = parser.parse_args(argv)

  manifest = manifest_lib.load(args.manifest)
  scenarios = manifest["scenarios"]
  if args.only:
    scenarios = [s for s in scenarios if any(fnmatch.fnmatch(s["id"], g) or fnmatch.fnmatch(s["kind"], g) for g in args.only)]
  if not scenarios:
    raise SystemExit("no scenarios selected")
  builds = {"baseline": describe_build(args.baseline, "baseline"), "candidate": describe_build(args.candidate, "candidate")}
  out_dir = Path(args.out).resolve()
  work = Path(args.work).resolve() if args.work else out_dir / "work"
  declared = load_declarations(args)
  started = datetime.datetime.now(datetime.UTC)

  tasks = [(build, scenario) for scenario in scenarios for build in builds.values()]
  print(f"{len(scenarios)} scenarios x 2 builds, {args.jobs} at once", flush=True)
  with ThreadPoolExecutor(max_workers=args.jobs) as pool:
    metas = list(pool.map(lambda task: run_worker(task[0], task[1], work, args.reuse, args.timeout), tasks))
  by_task = {(build["role"], scenario["id"]): meta for (build, scenario), meta in zip(tasks, metas, strict=True)}

  commits = {role: build["commit"] for role, build in builds.items()}
  results = []
  for scenario in scenarios:
    errors = [f"{role}: {by_task[(role, scenario['id'])].get('error', 'failed')}" for role in builds if by_task[(role, scenario["id"])].get("status") != "ok"]
    if errors:
      results.append({"id": scenario["id"], "kind": scenario["kind"], "verdict": "NOT RUN", "error": "; ".join(errors)})
      continue
    with np.load(work / "baseline" / scenario["id"] / "signals.npz") as b, np.load(work / "candidate" / scenario["id"] / "signals.npz") as c:
      result = compare.evaluate(scenario, manifest, Signals(dict(b)), Signals(dict(c)), declared, commits, args.strict)
    result["replay_notes"] = {role: by_task[(role, scenario["id"])].get("notes", []) for role in builds}
    results.append(result)

  not_run = [r for r in results if r["verdict"] == "NOT RUN"]
  failed = [r for r in results if r["verdict"] == "FAIL"]
  report = {
    "verdict": "NOT RUN" if not_run else "FAIL" if failed else "PASS",
    "builds": {role: {k: build[k] for k in ("label", "commit", "dirty", "identity")} for role, build in builds.items()},
    "manifest": {"name": manifest.get("name", ""), "digest": manifest_lib.digest([{k: v for k, v in s.items() if k != "params"} for s in scenarios])},
    "declared": declared,
    "strict": args.strict,
    "warnings": not_replayed_warnings(builds["baseline"], builds["candidate"]),
    "counts": {"scenarios": len(results), "pass": sum(r["verdict"] == "PASS" for r in results), "fail": len(failed), "not_run": len(not_run),
               "known_out_of_bounds": sum(bool(r.get("existing")) for r in results)},
    "results": results,
    # everything that may differ between two identical runs stays under "run"
    "run": {"started": started.isoformat(), "seconds": round((datetime.datetime.now(datetime.UTC) - started).total_seconds(), 1), "jobs": args.jobs,
            "replay_seconds": {f"{role}/{sid}": meta.get("seconds") for (role, sid), meta in by_task.items()},
            "reused": sum(bool(meta.get("reused")) for meta in metas)},
  }
  json_path, md_path = report_lib.write(report, out_dir)
  counts = report["counts"]
  known = f"{counts['known_out_of_bounds']} with a known bound failure"
  print(f"{report['verdict']}: {counts['pass']} pass ({known}), {counts['fail']} fail, {counts['not_run']} not run in {report['run']['seconds']} s")
  print(md_path)
  print(json_path)
  return 2 if not_run else 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
