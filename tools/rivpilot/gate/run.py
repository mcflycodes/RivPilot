#!/usr/bin/env python3
"""RivPilot build gate: replay two builds on the same recorded windows and compare what each would have asked for.

  tools/rivpilot/gate/run.py --manifest PACK/manifest.json --baseline TREE --candidate TREE --out DIR

Each TREE is a built checkout (its own .venv, scons run). The gate starts that tree's interpreter for the
replays, so the two builds never share code. The manifest and its recordings stay outside the repository.
Exit status: 0 all scenarios pass, 1 a scenario failed, 2 a scenario could not be replayed or could not be judged.

See docs/RIVPILOT_BUILD_GATE.md.
"""
import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools.rivpilot.gate import compare, manifest as manifest_lib, report as report_lib
from tools.rivpilot.gate.inbuild.worker import redact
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
  out = git_bytes(tree, *args)
  return None if out is None else out.decode(errors="replace").strip()


def git_bytes(tree: Path, *args: str) -> bytes | None:
  try:
    done = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, timeout=120)
  except (OSError, subprocess.TimeoutExpired):
    return None
  return done.stdout if done.returncode == 0 else None


def file_sha256(path: Path) -> str | None:
  try:
    h = hashlib.sha256()
    with open(path, "rb") as f:
      for block in iter(lambda: f.read(1 << 20), b""):
        h.update(block)
    return h.hexdigest()
  except OSError:
    return None


def repo_state(path: Path) -> tuple[str, str, bool] | str:
  """(commit, digest of everything git can see, dirty) of the repository whose top level is path, or the
  reason it has none. The digest covers the commit, every change to tracked files and the content of every
  file that is neither tracked nor ignored."""
  top = git(path, "rev-parse", "--show-toplevel")
  if top is None or Path(top).resolve() != path.resolve():
    return f"{path} is not the top of a git checkout"
  commit = git(path, "rev-parse", "HEAD")
  diff = git_bytes(path, "diff", "HEAD", "--binary", "--no-ext-diff", "--ignore-submodules=all")
  untracked = git_bytes(path, "ls-files", "--others", "--exclude-standard", "-z")
  if not commit or diff is None or untracked is None:
    return f"git could not describe {path}"
  h = hashlib.sha256(commit.encode() + b"\0" + diff + b"\0")
  names = sorted(n for n in untracked.split(b"\0") if n)
  for name in names:
    content = file_sha256(path / os.fsdecode(name))
    if content is None:
      return f"could not read the untracked file {os.fsdecode(name)} in {path}"
    h.update(name + b"\0" + content.encode() + b"\0")
  return commit, h.hexdigest(), bool(diff) or bool(names)


def tree_state(tree: Path) -> dict:
  """Identity of a built tree for reusing replay outputs: the tree and every submodule, recursively. Without
  one (not a git checkout, a submodule that is not checked out, a file that cannot be read) the identity is
  None and nothing replayed from the tree is ever reused."""
  top = repo_state(tree)
  if isinstance(top, str):
    return {"commit": git(tree, "rev-parse", "HEAD") if git(tree, "rev-parse", "--show-toplevel") == str(tree) else None,
            "dirty": True, "identity": None, "identity_missing": top}
  commit, digest, dirty = top
  listing = git_bytes(tree, "submodule", "status", "--recursive")
  if listing is None:
    return {"commit": commit, "dirty": dirty, "identity": None, "identity_missing": "git could not list the submodules"}
  h = hashlib.sha256(digest.encode())
  # one line per submodule: a state character (space: as recorded, -: not checked out, +: another commit), commit, path
  for line in listing.decode(errors="replace").splitlines():
    if not line.strip():
      continue
    name = line[1:].split()[1]
    if line[0] == "-":
      return {"commit": commit, "dirty": dirty, "identity": None, "identity_missing": f"submodule {name} is not checked out"}
    sub = repo_state(tree / name)
    if isinstance(sub, str):
      return {"commit": commit, "dirty": dirty, "identity": None, "identity_missing": sub}
    h.update(f"\0{name}\0{sub[0]}\0{sub[1]}".encode())
    dirty = dirty or sub[2] or line[0] != " "
  return {"commit": commit, "dirty": dirty, "identity": h.hexdigest()[:32], "identity_missing": None}


def describe_build(spec: str, role: str) -> dict:
  path, _, label = spec.partition("=")
  tree = Path(path).resolve()
  python = tree / ".venv" / "bin" / "python"
  if not python.exists():
    raise SystemExit(f"{role}: {tree} has no .venv/bin/python. Build the tree first (uv sync, scons).")
  return {"role": role, "tree": str(tree), "python": str(python), "label": label or role, **tree_state(tree)}


def not_replayed_warnings(base: dict, cand: dict) -> list[str]:
  if not base["commit"] or not cand["commit"]:
    return ["a build is not a git checkout, so the files changed between the two builds are unknown: parts this gate does not replay may have changed unseen"]
  if base["commit"] == cand["commit"]:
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


_segment_ids: dict[str, str | None] = {}
_segment_lock = threading.Lock()


def segment_identity(ref: str) -> str | None:
  """Content of a recording, for the reuse key. A URL has none here: what it serves cannot be checked without
  fetching it, so a scenario read from one is replayed every time."""
  with _segment_lock:
    if ref not in _segment_ids:
      _segment_ids[ref] = None if "://" in ref else file_sha256(Path(ref))
    return _segment_ids[ref]


def reuse_key(build: dict, job: dict) -> str | None:
  """Names everything a replay output depends on, or None when part of it is unknown. Not covered: files git
  ignores (build outputs, the environment). Rebuild a tree and its outputs are stale: run without --reuse."""
  segments = [segment_identity(s) for s in job["segments"]]
  if not build.get("identity") or any(s is None for s in segments):
    return None
  return manifest_lib.digest([job, build["identity"], segments, *(file_sha256(WORKER.parent / name) for name in ("worker.py", "warm_start.py"))])


def read_json(path: Path) -> dict | None:
  try:
    data = json.loads(path.read_text())
  except (OSError, ValueError):
    return None
  return data if isinstance(data, dict) else None


def write_json(path: Path, data: dict) -> None:
  tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
  tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
  os.replace(tmp, path)


def reusable(out_dir: Path, key: str | None) -> dict | None:
  """An earlier result of exactly this replay: the runner's key on it, and the signals it was written with."""
  meta = read_json(out_dir / "meta.json")
  if key is None or meta is None or meta.get("key") != key or meta.get("status") != "ok" or not meta.get("signals_sha256"):
    return None
  return meta if file_sha256(out_dir / "signals.npz") == meta["signals_sha256"] else None


def kill_group(proc: subprocess.Popen) -> None:
  """The worker and every process it started."""
  try:
    os.killpg(proc.pid, signal.SIGKILL)
  except (ProcessLookupError, PermissionError):
    pass


def run_worker(build: dict, scenario: dict, work: Path, reuse: bool, timeout_s: int) -> dict:
  """One replay. The result counts only when this invocation's worker exited cleanly and wrote it: it names
  the nonce handed to that worker, and the signals file has the digest it reports. Whatever an earlier run
  left in the directory is removed first and never given this run's key."""
  out_dir = work / build["role"] / scenario["id"]
  out_dir.mkdir(parents=True, exist_ok=True)
  job = {k: scenario[k] for k in ("id", "segments", "window") if k in scenario}
  job.update({k: scenario[k] for k in ("params", "pre_roll_s", "post_roll_s", "warm_start", "car_state_from", "fingerprint") if k in scenario})
  job.update(build=build["label"], wire_profiles=WIRE_PROFILES)
  key = reuse_key(build, job)
  meta_path, signals_path = out_dir / "meta.json", out_dir / "signals.npz"
  if reuse:
    earlier = reusable(out_dir, key)
    if earlier is not None:
      return {**earlier, "reused": True}
  for stale in (meta_path, signals_path):
    stale.unlink(missing_ok=True)

  nonce = secrets.token_hex(16)
  job.update(out_dir=str(out_dir), nonce=nonce)
  job_path = out_dir / "job.json"
  env = {**os.environ, "PYTHONPATH": build["tree"], "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
  env.pop("OPENPILOT_PREFIX", None)
  log_path = out_dir / "worker.log"
  failure = None
  try:
    job_path.touch(mode=0o600)
    job_path.write_text(json.dumps(job))  # it holds the device params
    with open(log_path, "w") as log:
      proc = subprocess.Popen([build["python"], str(WORKER), str(job_path)], cwd=build["tree"], env=env, stdout=log, stderr=subprocess.STDOUT,
                              start_new_session=True)
      try:
        code = proc.wait(timeout=timeout_s)
        if code != 0:
          failure = f"worker exited with status {code}"
      except subprocess.TimeoutExpired:
        failure = f"worker timed out after {timeout_s} s"
      finally:
        kill_group(proc)
        proc.wait()
  except OSError as e:
    failure = f"worker could not be started: {e}"
  finally:
    job_path.unlink(missing_ok=True)
  try:
    log_path.write_text(redact(log_path.read_text(errors="replace")))
  except OSError:
    pass

  meta = read_json(meta_path)
  fresh = meta is not None and meta.get("nonce") == nonce
  if failure is None and not fresh:
    failure = "worker wrote no result for this run, see worker.log"
  elif fresh and meta.get("status") != "ok":
    failure = f"{meta.get('error') or 'worker reported an error'}" + (f" ({failure})" if failure else "")
  elif failure is None and (not meta.get("signals_sha256") or file_sha256(signals_path) != meta["signals_sha256"]):
    failure = "the signals file is not the one this run's worker wrote"
  if failure is not None:
    signals_path.unlink(missing_ok=True)
    out = {"status": "error", "error": redact(failure), "seconds": meta.get("seconds") if fresh else None}
    write_json(meta_path, out)
    return out
  meta["key"] = key
  write_json(meta_path, meta)
  return meta


def replay_mismatch(base: dict, cand: dict) -> str | None:
  """The two replays have to be of the same car, read the same way."""
  for field, what in (("brand", "brand"), ("fingerprint", "recorded car"), ("replayed_fingerprint", "car each build settled on"),
                      ("wire", "wire signals")):
    if base.get(field) != cand.get(field):
      return f"the two builds disagree on the {what}: baseline {base.get(field)}, candidate {cand.get(field)}"
  return None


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
  parser.add_argument("--reuse", action="store_true",
                      help="reuse replay outputs in the work directory when build, recordings, scenario and worker are unchanged")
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
    if not errors:
      mismatch = replay_mismatch(by_task[("baseline", scenario["id"])], by_task[("candidate", scenario["id"])])
      errors = [mismatch] if mismatch else []
    if errors:
      results.append({"id": scenario["id"], "kind": scenario["kind"], "verdict": "NOT RUN", "error": "; ".join(errors)})
      continue
    try:
      with (np.load(work / "baseline" / scenario["id"] / "signals.npz", allow_pickle=False) as b,
            np.load(work / "candidate" / scenario["id"] / "signals.npz", allow_pickle=False) as c):
        result = compare.evaluate(scenario, manifest, Signals(dict(b)), Signals(dict(c)), declared, commits, args.strict)
    except (OSError, ValueError) as e:
      results.append({"id": scenario["id"], "kind": scenario["kind"], "verdict": "NOT RUN", "error": f"the replay output could not be read: {e}"})
      continue
    result["replay_notes"] = {role: by_task[(role, scenario["id"])].get("notes", []) for role in builds}
    results.append(result)

  not_run = [r for r in results if r["verdict"] == "NOT RUN"]
  invalid = [r for r in results if r["verdict"] == "INVALID"]
  failed = [r for r in results if r["verdict"] == "FAIL"]
  warnings = not_replayed_warnings(builds["baseline"], builds["candidate"])
  for role, build in builds.items():
    if build["identity"] is None:
      warnings.append(f"the {role} tree has no identity ({build['identity_missing']}), so none of its replays can be reused")
  report = {
    "verdict": "NOT RUN" if not_run else "INVALID" if invalid else "FAIL" if failed else "PASS",
    "builds": {role: {k: build[k] for k in ("label", "commit", "dirty", "identity")} for role, build in builds.items()},
    "manifest": {"name": manifest.get("name", ""), "digest": manifest_lib.digest([{k: v for k, v in s.items() if k != "params"} for s in scenarios])},
    "declared": declared,
    "strict": args.strict,
    "warnings": warnings,
    "counts": {"scenarios": len(results), "pass": sum(r["verdict"] == "PASS" for r in results), "fail": len(failed), "invalid": len(invalid),
               "not_run": len(not_run), "known_out_of_bounds": sum(bool(r.get("existing")) for r in results)},
    "results": results,
    # everything that may differ between two identical runs stays under "run"
    "run": {"started": started.isoformat(), "seconds": round((datetime.datetime.now(datetime.UTC) - started).total_seconds(), 1), "jobs": args.jobs,
            "replay_seconds": {f"{role}/{sid}": meta.get("seconds") for (role, sid), meta in by_task.items()},
            "reused": sum(bool(meta.get("reused")) for meta in metas)},
  }
  json_path, md_path = report_lib.write(report, out_dir)
  counts = report["counts"]
  known = f"{counts['known_out_of_bounds']} with a known bound failure"
  print(f"{report['verdict']}: {counts['pass']} pass ({known}), {counts['fail']} fail, {counts['invalid']} could not be judged, "
        + f"{counts['not_run']} not run in {report['run']['seconds']} s")
  print(md_path)
  print(json_path)
  return 2 if not_run or invalid else 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
