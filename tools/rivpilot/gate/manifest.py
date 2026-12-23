"""Build gate: the scenario manifest.

A manifest is a JSON file kept outside the repository. It names recorded windows and says what each one is a
test of. Paths in it are relative to the manifest's own directory unless absolute or a URL.

{
  "version": 1,
  "name": "...",
  "defaults": {"pre_roll_s": 15, "post_roll_s": 2},
  "tolerances": {"<metric>": <number>},                      optional, replaces the built-in tolerance
  "bounds": {"<kind>": {"<metric>": {"max": 2.5}}},          optional, replaces the built-in bound of a kind
  "recorded_bounds": {"<kind>": {"<metric>": {"max": 2.5}}}, optional, the same for limits on the recording
  "scenarios": [
    {
      "id": "unique-name",
      "kind": "red_light",                                   one of KINDS
      "segments": ["logs/a/rlog.zst", "https://..."],        in drive order
      "window": [t0, t1],                                    log monotonic seconds
      "params": "params/route.json",                         optional: device params {key: text | {"b64": ...}}
      "recorded_commit": "abc123",                           optional: build that made the recording
      "fingerprint": "PLATFORM_NAME",                        optional: the car both builds have to identify
      "takeover_t": ..., "rest_t": ..., "stop_gap_m": ..., "distance_at_takeover_m": ...,   optional overrides
      "tolerances": {...}, "bounds": {...},                  optional, this scenario only
      "note": "..."
    }
  ]
}
"""
import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import cast

from tools.rivpilot.gate import compare, isolation

KINDS = ("red_light", "stop_sign", "stopped_lead", "sharp_turn", "crawl", "lane_keep", "green_light", "control")
MANIFEST_KEYS = {"version", "name", "note", "defaults", "tolerances", "bounds", "recorded_bounds", "scenarios"}
SCENARIO_KEYS = {"id", "kind", "segments", "window", "params", "recorded_commit", "fingerprint", "takeover_t", "rest_t", "stop_gap_m", "distance_at_takeover_m",
                 "tolerances", "bounds", "note", "pre_roll_s", "post_roll_s", "warm_start", "car_state_from"}


NUMBER_KEYS = ("takeover_t", "rest_t", "stop_gap_m", "distance_at_takeover_m", "pre_roll_s", "post_roll_s")
NOT_NEGATIVE = ("stop_gap_m", "distance_at_takeover_m", "pre_roll_s", "post_roll_s")
# settings that switch something: a value that only looks like one of these would be read as its opposite
CHOICES = {"warm_start": (True, False), "car_state_from": ("log", "card")}
LIMIT_KEYS = {"min", "max", "optional"}


class ManifestError(ValueError):
  pass


def number(x) -> bool:
  """A real, finite number. JSON read by Python also yields NaN and Infinity, and a limit of NaN is met by
  everything."""
  return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)


def check_tolerances(where: str, tolerances) -> None:
  if not isinstance(tolerances, dict) or not all(number(v) and v >= 0 for v in tolerances.values()):
    raise ManifestError(f"{where}: tolerances must map metric names to finite numbers, zero or more")
  unknown = sorted(set(tolerances) - compare.KNOWN_METRICS)
  if unknown:
    # a tolerance on a name nothing has loosens nothing, and the metric it was meant for keeps its default unseen
    raise ManifestError(f"{where}: tolerances name metrics the gate does not have: {unknown}")
  recorded = sorted(set(tolerances) & compare.RECORDED_METRICS)
  if recorded:
    # a tolerance is how far a metric may move between two builds, and these are of the recording: one value
    raise ManifestError(f"{where}: tolerances name metrics of the recording, which no two builds differ in: {recorded}")


def check_limits(where: str, limits, settings: bool = True) -> None:
  """{"<metric>": {"min": x, "max": y, "optional": bool}} or, among bounds, {"<setting>": number}"""
  if not isinstance(limits, dict):
    raise ManifestError(f"{where}: bounds must be an object")
  for name, limit in limits.items():
    if name in compare.SETTINGS:
      # a setting is a number, and only a setting is: a number where a metric's limit belongs says neither
      # min nor max, and would bind nothing
      if not settings or not number(limit):
        raise ManifestError(f"{where}: {name} is a setting: a finite number, among bounds only")
      continue
    if name not in compare.KNOWN_METRICS:
      raise ManifestError(f"{where}: {name} is neither a metric nor a setting ({', '.join(compare.SETTINGS)}) of the gate")
    if settings and name in compare.PAIRED:
      # bounds are held against each build's replay by itself, and this is a metric of the two together: how
      # far the builds may be apart is a tolerance
      raise ManifestError(f"{where}: {name} is a metric of the two builds together: it has a tolerance, and no limit of one build's replay")
    if settings and name in compare.RECORDED_METRICS:
      # bounds are held against each build's replay, and a replay has no such metric: the limit would bind nothing
      raise ManifestError(f"{where}: {name} is a metric of the recording: its limit belongs among recorded_bounds")
    if not settings and name not in compare.RECORDED_METRICS:
      raise ManifestError(f"{where}: {name} is a metric of a build's replay: its limit belongs among bounds")
    if (not isinstance(limit, dict) or not set(limit) <= LIMIT_KEYS or not {"min", "max"} & set(limit)
        or not all(number(limit[k]) for k in ("min", "max") if k in limit) or not isinstance(limit.get("optional", False), bool)):
      raise ManifestError(f"{where}: the bound on {name} must be an object with a finite min or max")
    if "min" in limit and "max" in limit and limit["min"] > limit["max"]:
      raise ManifestError(f"{where}: the bound on {name} has its min above its max, which nothing meets")


def check_kinds(manifest: dict, key: str, settings: bool) -> None:
  kinds = manifest.get(key, {})
  if not isinstance(kinds, dict) or not set(kinds) <= set(KINDS):
    raise ManifestError(f"manifest: {key} must be keyed by kind, one of {KINDS}")
  for kind, limits in kinds.items():
    check_limits(f"manifest {key} of {kind}", limits, settings)


def refuse_constant(token: str):
  raise ValueError(f"{token} is not JSON")


def loads(text: str):
  """JSON as the standard has it. Python's reader also takes NaN, Infinity and -Infinity; here they are an error."""
  return json.loads(text, parse_constant=refuse_constant)


def resolve(base: Path, ref: str) -> str:
  if "://" in ref or Path(ref).is_absolute():
    return ref
  written = os.path.join(os.fspath(base) if os.path.isabs(base) else os.path.join(os.getcwd(), os.fspath(base)), ref)
  if isolation.in_shared_memory(written):
    # A reference that leads through the host's shared memory is handed on as it was written. Made real, the
    # link it went through would be gone from it, and the replay that is refused such a place (the scenario
    # is NOT RUN) would be given it.
    return written
  return str((base / ref).resolve())


def load(path: str | Path) -> dict:
  path = Path(path)
  try:
    manifest = loads(path.read_text())
  except ValueError as e:
    raise ManifestError(f"{path}: not valid JSON: {e}") from e
  return validate(manifest, path.parent)


def validate(manifest: dict, base: Path) -> dict:
  if not isinstance(manifest, dict) or manifest.get("version") != 1 or isinstance(manifest.get("version"), bool):
    raise ManifestError("manifest must be an object with version 1")
  unknown = set(manifest) - MANIFEST_KEYS
  if unknown:
    # a misspelt "tolerances" or "bounds" would be left out without a word, and the built-in ones applied
    raise ManifestError(f"manifest: unknown keys {sorted(unknown)}")
  scenarios = manifest.get("scenarios")
  if not isinstance(scenarios, list) or not scenarios:
    raise ManifestError("manifest has no scenarios")
  defaults = manifest.get("defaults", {})
  if not isinstance(defaults, dict):
    raise ManifestError("manifest: defaults must be an object")
  check_tolerances("manifest", manifest.get("tolerances", {}))
  check_kinds(manifest, "bounds", settings=True)
  check_kinds(manifest, "recorded_bounds", settings=False)
  seen = set()
  out = []
  for raw in scenarios:
    if not isinstance(raw, dict):
      raise ManifestError(f"a scenario must be an object, not {raw!r}")
    scenario = {**defaults, **raw}
    name = scenario.get("id")
    # (an id names the directory its replays are kept in: "." and ".." are no names of one, see run.directory_name)
    if not name or not isinstance(name, str) or name in seen or "/" in name or name in (".", ".."):
      raise ManifestError(f"scenario id missing, repeated or not a plain name: {name!r}")
    seen.add(name)
    unknown = set(scenario) - SCENARIO_KEYS
    if unknown:
      raise ManifestError(f"{name}: unknown keys {sorted(unknown)}")
    if scenario.get("kind") not in KINDS:
      raise ManifestError(f"{name}: kind must be one of {KINDS}")
    segments = scenario.get("segments")
    if not isinstance(segments, list) or not segments or not all(isinstance(s, str) for s in segments):
      raise ManifestError(f"{name}: segments must be a list of paths or URLs")
    window = scenario.get("window")
    if not isinstance(window, list) or len(window) != 2 or not all(number(t) for t in window) or window[1] <= window[0] or cast(float, window[0]) < 0:
      raise ManifestError(f"{name}: window must be [t0, t1] in log seconds, finite and not negative, with t1 after t0")
    for key in NUMBER_KEYS:
      if key in scenario and not number(scenario[key]):
        raise ManifestError(f"{name}: {key} must be a finite number")
      # a run-in or a distance below zero is not less of one: it would cut into the window, or count backwards
      if key in NOT_NEGATIVE and cast(float, scenario.get(key, 0.0)) < 0:
        raise ManifestError(f"{name}: {key} must not be negative")
    for key, allowed in CHOICES.items():
      if key in scenario and not any(scenario[key] is choice or (isinstance(choice, str) and scenario[key] == choice) for choice in allowed):
        raise ManifestError(f"{name}: {key} must be one of {list(allowed)}")
    if "params" in scenario and not isinstance(scenario["params"], str | dict):
      raise ManifestError(f"{name}: params must be an object or the path of a JSON file")
    # A moment outside the window is no moment of this scenario: it would stand for "none" and switch off what
    # the recording itself shows. And the driver takes over braking for a stop before the truck is at rest.
    t0, t1 = cast(list[float], window)
    moments = {key: cast(float, scenario[key]) for key in ("takeover_t", "rest_t") if key in scenario}
    if any(not t0 <= moment <= t1 for moment in moments.values()):
      raise ManifestError(f"{name}: {' and '.join(moments)} must lie inside the window")
    if len(moments) == 2 and moments["takeover_t"] > moments["rest_t"]:
      raise ManifestError(f"{name}: takeover_t must not be after rest_t")
    # A commit is named by enough of its hash to mean one commit. A shorter text would match whatever build
    # starts with it, and the scenario would be judged as that build's own recording.
    commit = scenario.get("recorded_commit")
    if commit is not None and (not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{7,64}", commit)):
      raise ManifestError(f"{name}: recorded_commit must be a commit hash, at least its first 7 characters")
    if "fingerprint" in scenario and (not isinstance(scenario["fingerprint"], str) or not scenario["fingerprint"]):
      raise ManifestError(f"{name}: fingerprint must be a platform name")
    check_tolerances(name, scenario.get("tolerances", {}))
    check_limits(name, scenario.get("bounds", {}))
    scenario["segments"] = [resolve(base, s) for s in segments]
    params = scenario.get("params")
    if isinstance(params, str):
      try:
        if "://" not in params and isolation.in_shared_memory(params if Path(params).is_absolute() else resolve(base, params)):
          raise ManifestError(f"{name}: params lies in the host's shared memory or is reached through it")
        scenario["params"] = loads(Path(resolve(base, params)).read_text())
      except (OSError, ValueError) as e:
        raise ManifestError(f"{name}: the params file cannot be read: {e}") from e
    out.append(scenario)
  return {**manifest, "scenarios": out}


def content_digest(manifest: dict, scenarios: list) -> str:
  """Names what a run was judged on: the scenarios run, each with its window, moments, parameters and its
  own limits and tolerances, and the limits, recorded limits and tolerances the manifest sets for all of
  them. Two reports with the same digest were held to the same rules on the same scenarios."""
  return digest({"scenarios": scenarios, **{key: manifest.get(key, {}) for key in ("tolerances", "bounds", "recorded_bounds", "defaults")}})


def digest(value) -> str:
  return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]
