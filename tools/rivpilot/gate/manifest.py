"""Build gate: the scenario manifest.

A manifest is a JSON file kept outside the repository. It names recorded windows and says what each one is a
test of. Paths in it are relative to the manifest's own directory unless absolute or a URL.

{
  "version": 1,
  "name": "...",
  "defaults": {"pre_roll_s": 15, "post_roll_s": 2},
  "tolerances": {"<metric>": <number>},                      optional, replaces the built-in tolerance
  "bounds": {"<kind>": {"<metric>": {"max": 2.5}}},          optional, replaces the built-in bound of a kind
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
from pathlib import Path

KINDS = ("red_light", "stop_sign", "stopped_lead", "sharp_turn", "crawl", "lane_keep", "green_light", "control")
SCENARIO_KEYS = {"id", "kind", "segments", "window", "params", "recorded_commit", "fingerprint", "takeover_t", "rest_t", "stop_gap_m", "distance_at_takeover_m",
                 "tolerances", "bounds", "note", "pre_roll_s", "post_roll_s", "warm_start", "car_state_from"}


NUMBER_KEYS = ("takeover_t", "rest_t", "stop_gap_m", "distance_at_takeover_m", "pre_roll_s", "post_roll_s")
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


def check_limits(where: str, limits) -> None:
  """{"<metric>": {"min": x, "max": y, "optional": bool}} or {"<setting>": number}"""
  if not isinstance(limits, dict):
    raise ManifestError(f"{where}: bounds must be an object")
  for name, limit in limits.items():
    if number(limit):
      continue
    if (not isinstance(limit, dict) or not set(limit) <= LIMIT_KEYS or not {"min", "max"} & set(limit)
        or not all(number(limit[k]) for k in ("min", "max") if k in limit) or not isinstance(limit.get("optional", False), bool)):
      raise ManifestError(f"{where}: the bound on {name} must be a finite number or an object with a finite min or max")


def resolve(base: Path, ref: str) -> str:
  if "://" in ref or Path(ref).is_absolute():
    return ref
  return str((base / ref).resolve())


def load(path: str | Path) -> dict:
  path = Path(path)
  try:
    manifest = json.loads(path.read_text())
  except json.JSONDecodeError as e:
    raise ManifestError(f"{path}: not valid JSON: {e}") from e
  return validate(manifest, path.parent)


def validate(manifest: dict, base: Path) -> dict:
  if manifest.get("version") != 1:
    raise ManifestError("manifest version must be 1")
  scenarios = manifest.get("scenarios")
  if not isinstance(scenarios, list) or not scenarios:
    raise ManifestError("manifest has no scenarios")
  defaults = manifest.get("defaults", {})
  check_tolerances("manifest", manifest.get("tolerances", {}))
  kinds = manifest.get("bounds", {})
  if not isinstance(kinds, dict) or not set(kinds) <= set(KINDS):
    raise ManifestError(f"manifest: bounds must be keyed by kind, one of {KINDS}")
  for kind, limits in kinds.items():
    check_limits(f"manifest bounds of {kind}", limits)
  seen = set()
  out = []
  for raw in scenarios:
    scenario = {**defaults, **raw}
    name = scenario.get("id")
    if not name or not isinstance(name, str) or name in seen or "/" in name:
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
    if not isinstance(window, list) or len(window) != 2 or not all(number(t) for t in window) or window[1] <= window[0]:
      raise ManifestError(f"{name}: window must be [t0, t1], finite, with t1 after t0")
    for key in NUMBER_KEYS:
      if key in scenario and not number(scenario[key]):
        raise ManifestError(f"{name}: {key} must be a finite number")
    if "fingerprint" in scenario and (not isinstance(scenario["fingerprint"], str) or not scenario["fingerprint"]):
      raise ManifestError(f"{name}: fingerprint must be a platform name")
    check_tolerances(name, scenario.get("tolerances", {}))
    check_limits(name, scenario.get("bounds", {}))
    scenario["segments"] = [resolve(base, s) for s in segments]
    params = scenario.get("params")
    if isinstance(params, str):
      scenario["params"] = json.loads(Path(resolve(base, params)).read_text())
    out.append(scenario)
  return {**manifest, "scenarios": out}


def digest(value) -> str:
  return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]
