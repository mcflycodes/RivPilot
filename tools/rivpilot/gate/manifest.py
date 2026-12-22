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
      "takeover_t": ..., "rest_t": ..., "stop_gap_m": ..., "distance_at_takeover_m": ...,   optional overrides
      "tolerances": {...}, "bounds": {...},                  optional, this scenario only
      "note": "..."
    }
  ]
}
"""
import hashlib
import json
from pathlib import Path

KINDS = ("red_light", "stop_sign", "stopped_lead", "sharp_turn", "crawl", "lane_keep", "green_light", "control")
SCENARIO_KEYS = {"id", "kind", "segments", "window", "params", "recorded_commit", "takeover_t", "rest_t", "stop_gap_m", "distance_at_takeover_m",
                 "tolerances", "bounds", "note", "pre_roll_s", "post_roll_s", "warm_start", "car_state_from"}


class ManifestError(ValueError):
  pass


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
    if not isinstance(window, list) or len(window) != 2 or not all(isinstance(t, int | float) for t in window) or window[1] <= window[0]:
      raise ManifestError(f"{name}: window must be [t0, t1] with t1 after t0")
    scenario["segments"] = [resolve(base, s) for s in segments]
    params = scenario.get("params")
    if isinstance(params, str):
      scenario["params"] = json.loads(Path(resolve(base, params)).read_text())
    out.append(scenario)
  return {**manifest, "scenarios": out}


def digest(value) -> str:
  return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]
