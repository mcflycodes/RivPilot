"""Build gate verdicts: what counts as a change between two builds, what is out of bounds on its own, and
when a scenario cannot be judged at all.

Three checks per scenario:

  validity    The scenario can be judged: both replay outputs are complete, live, finite and readable, every
              limit of the scenario's kind could be worked out for the candidate, and a build replayed on its
              own recording reproduces it. A scenario that fails this is INVALID. Nothing clears that: not a
              declaration, not the baseline sharing it, and it does not depend on strict mode.
  difference  A metric that moved from the baseline by more than its tolerance. A move is a failure unless the
              change under test declared it (declared metrics are listed, not failed). Moves in either
              direction count: an improvement nobody intended is still an unexplained change.
  bounds      Limits a build has to meet whatever the baseline did. They are checked on the candidate. A limit
              the baseline misses as well is reported as known and does not fail the scenario, so the gate
              stays usable while a known fault is open; strict mode fails those too. A known miss the
              candidate makes worse is a failure in every mode, declared or not.
              Bounds on recorded behaviour only apply to the build that made the recording.

A limit whose metric cannot be worked out (no stop in the window, no vehicle ahead, nothing fast enough to
judge) is "not judged", and the scenario is INVALID: it does not test what its kind says. Only a limit marked
optional may be "not applicable" instead, or one on a steering channel that neither the recording nor either
build used in the window. A metric without a limit that cannot be worked out for either build is skipped and
shown as such. Skipped is not passed.

The same holds where a replay is held against its own recording: each comparison either has frames to rest on,
or is stated as not applicable for a reason the recording gives (the recording never used that channel), or
the scenario is INVALID.

For a release one more thing is asked, of the gap a build leaves behind a vehicle. Two figures say it:
lead_gap_min_m is the gap itself, in metres to the vehicle, and lead_clearance_min_m is what is over of that gap
beyond the gap that has to stay free (the setting min_stop_gap_m). Both are what the build's requests of the last
metrics.HORIZON_S seconds make of the recorded stop, and they stay that: compared, held to their limits and
reported as in any run. But the way forward a build made before those seconds is let go to say them, and a gap
that holds only because of that is not room shown to have been there (metrics.with_what_was_let_go puts it
back). So a release has nothing to rest on, and the scenario is inconclusive, which is INVALID and not a pass:

- where the gap is RELEASE_GAP_M or more by the figure and under it with that way put back. That is asked of
  the gap in metres, whatever the scenario's limit and setting are and whatever they make of the figure: a
  clearance that meets its limit, one that misses it as the baseline does, a limit that asks for less than
  three metres or for more. RELEASE_GAP_M is fixed here and nothing in a manifest or a scenario moves it;
- where the clearance meets the scenario's limit on the figure and, with that way put back, misses that limit
  or leaves the gap under RELEASE_GAP_M; and the same for a limit the scenario sets on the gap itself
  (lead_gap_min_m), which is held to with that way put back like one on the clearance.

No declaration and no mode changes this. It takes nothing back either: what fails by itself fails, and a
scenario with a change that is not declared or a limit that is missed and fails it stays FAIL, with this said
beside it.

What it leaves as it was: a gap that is under three metres by the figure itself. A clearance missed there is out
of bounds as in any run, and where the baseline misses it too and the candidate is no further past the limit
within the tolerance it is known and does not fail the scenario unless strict, for a release as without one.
The way forward that was let go is not put back into that comparison: a build that is further in than the
baseline by more than the tolerance only with it put back is still a known miss. And a scenario that asks for
less than three metres, with a build that let nothing go at its smallest gap, is judged by its own limit.
"""
import fnmatch
import math
from collections.abc import Mapping

import numpy as np

from tools.rivpilot.gate import metrics
from tools.rivpilot.gate.metrics import Signals

# How far a metric may move between builds before it counts. First values; tune on real gated builds.
TOLERANCES = {
  # frame by frame, candidate minus baseline
  "wire_angle_diff_median": 0.1,           # deg
  "wire_angle_diff_mean": 0.1,
  "wire_angle_diff_highway_median": 0.1,
  "wire_angle_diff_p95abs": 1.5,
  "curvature_diff_median": 0.0002,         # 1/m
  "curvature_diff_p95abs": 0.002,
  "accel_request_diff_median": 0.1,        # m/s^2
  "accel_request_diff_p95abs": 0.3,
  "plan_accel_diff_median": 0.1,
  "plan_accel_diff_p95abs": 0.3,
  "angle_channel_mismatch_share": 0.01,
  "torque_channel_mismatch_share": 0.01,
  "angle_channel_unwanted_mismatch_s": 0.05,   # s, as for the other durations
  "torque_channel_unwanted_mismatch_s": 0.05,
  "accel_channel_mismatch_share": 0.01,
  "lat_active_mismatch_share": 0.01,
  "long_active_mismatch_share": 0.01,
  "wire_torque_diff_median": 10.0,         # wire units, a third of the peak tolerance as for acceleration
  "wire_torque_diff_mean": 10.0,
  "wire_torque_diff_p95abs": 30.0,
  "wire_torque_sign_mismatch_share": 0.01,
  "wire_accel_diff_median": 0.1,           # m/s^2, as for the controller's request
  "wire_accel_diff_p95abs": 0.3,
  # the same after the recorded rest or takeover: standing, and moving off again
  "accel_request_departure_diff_median": 0.1,
  "accel_request_departure_diff_p95abs": 0.3,
  "plan_accel_departure_diff_median": 0.1,
  "plan_accel_departure_diff_p95abs": 0.3,
  "wire_accel_departure_diff_median": 0.1,
  "wire_accel_departure_diff_p95abs": 0.3,
  "accel_channel_departure_mismatch_share": 0.01,
  "long_active_departure_mismatch_share": 0.01,
  "lead_mismatch_share": 0.02,
  "lead_range_diff_p95abs": 2.0,           # m
  "angle_offset_diff_end": 0.2,            # deg
  # per build numbers, candidate minus baseline
  "assist_off_longest_s": 0.05,
  "assist_off_below_limit_longest_s": 0.05,
  "assist_off_share": 0.01,
  "assist_off_past_limit_share": 0.01,
  "angle_channel_share": 0.02,
  "torque_channel_share": 0.02,
  "angle_cmd_rate_peak": 20.0,             # deg/s
  "angle_cmd_reversals": 1.0,
  "angle_start_step_max": 2.0,             # deg
  "torque_cmd_peak": 30.0,
  "accel_request_min": 0.3,
  "wire_accel_min": 0.3,
  "plan_accel_min": 0.3,
  "lat_active_lost_longest_s": 0.05,
  "long_active_lost_longest_s": 0.05,
  "brake_missing": 0.5,
  "lead_gap_min_m": 0.5,                   # m
  "lead_clearance_min_m": 0.5,
  "lead_contact": 0.5,
  "brake_onset_s": 0.3,
  "no_brake_onset": 0.5,
  "required_decel_at_onset": 0.3,
  "onset_ttc_s": 0.3,
  "required_decel_peak": 0.3,
  "lead_select_s": 0.3,
  "lead_select_range_m": 5.0,
  "lead_missing_after_select_s": 0.2,
  "lead_present_share": 0.02,
  "angle_offset_deg_end": 0.2,
  "angle_offset_average_deg_end": 0.2,
  "curvature_abs_peak": 0.002,
}
PAIRED = {name for name in TOLERANCES if "_diff_" in name or name.endswith(("_mismatch_share", "_mismatch_s"))}
# a control scenario is one where nothing should change at all
CONTROL_SCALE = 0.25
# The tolerance a command no step sees is held to, per wire signal: what two builds may differ by at their
# worst frames, as this scenario has it. Acceleration is compared in two parts with a tolerance each, up to the
# recorded rest or takeover and after it, and an unseen acceleration command is held to the one of its part.
HIDDEN_FROM = {"angle": "wire_angle_diff_p95abs", "torque": "wire_torque_diff_p95abs", "accel": "wire_accel_diff_p95abs",
               "accel_departure": "wire_accel_departure_diff_p95abs"}


def effective_tolerances(manifest: Mapping, scenario: Mapping) -> dict[str, float]:
  """The tolerances this scenario is held to: the built-in ones, replaced by the manifest's and then the
  scenario's own, and a quarter of that in a control scenario. Everything that is held to a tolerance takes
  it from here: a metric between the two builds, a replay against its recording, a command no step sees."""
  scale = CONTROL_SCALE if scenario["kind"] == "control" else 1.0
  merged = {**TOLERANCES, **manifest.get("tolerances", {}), **scenario.get("tolerances", {})}
  return {name: value * scale for name, value in merged.items()}


def hidden_tolerances(tolerances: Mapping[str, float]) -> dict[str, float]:
  return {signal: tolerances[name] for signal, name in HIDDEN_FROM.items()}

# Not steering, or not holding a request, where the recording did is as much a gap as a channel that is off.
EVERY_KIND = {"assist_off_below_limit_longest_s": {"max": 0.1}, "lat_active_lost_longest_s": {"max": 0.1}, "long_active_lost_longest_s": {"max": 0.1}}
# Absolute limits per scenario kind, checked on what the build put on the wire on the logged inputs. Every
# limit here has to be judged for the scenario to count, except one marked optional, which only applies when
# its metric exists (contact needs a vehicle ahead, and a light or a sign may have none).
BOUNDS = {
  "red_light": {"required_decel_at_onset": {"max": 2.5}, "required_decel_peak": {"max": 3.0}, "brake_missing": {"max": 0.0},
                "lead_contact": {"max": 0.0, "optional": True}},
  "stop_sign": {"required_decel_at_onset": {"max": 2.5}, "required_decel_peak": {"max": 3.0}, "brake_missing": {"max": 0.0},
                "lead_contact": {"max": 0.0, "optional": True}},
  # lead_clearance_min_m is what is left of the gap beyond min_stop_gap_m, down to rest
  "stopped_lead": {"onset_ttc_s": {"min": 4.0}, "required_decel_peak": {"max": 3.0}, "brake_missing": {"max": 0.0}, "lead_contact": {"max": 0.0},
                   "lead_clearance_min_m": {"min": 0.0}, "min_stop_gap_m": 3.0},
  "sharp_turn": {"assist_off_longest_s": {"max": 0.2}},
  "crawl": {"angle_cmd_rate_peak": {"max": 180.0}, "angle_cmd_reversals": {"max": 3.0}},
  # No braking beyond the limit anywhere in the window. The first two are measured up to the recorded rest or
  # takeover; where the window goes on after one, the other two hold every step after it that has a request.
  "green_light": {"accel_request_min": {"min": -1.0}, "wire_accel_min": {"min": -1.0},
                  "accel_request_departure_min": {"min": -1.0, "optional": True}, "wire_accel_departure_min": {"min": -1.0, "optional": True}},
  "lane_keep": {},
  "control": {},
}
# Limits on what the truck did in the recording. Only the build that recorded the scenario is held to them.
RECORDED_BOUNDS = {
  "lane_keep": {"lane_offset_abs_median_m": {"max": 0.20}, "lane_offset_abs_p95_m": {"max": 0.40}},
  "crawl": {"wheel_rate_peak": {"max": 180.0}, "wheel_reversals": {"max": 3.0}},
  "sharp_turn": {"wheel_rate_peak": {"max": 300.0}},
  "red_light": {"driver_braked": {"max": 0.0}, "measured_decel_peak": {"max": 3.0}},
  "stop_sign": {"driver_braked": {"max": 0.0}, "measured_decel_peak": {"max": 3.0}},
  "stopped_lead": {"driver_braked": {"max": 0.0}, "measured_decel_peak": {"max": 3.0}},
}
SETTINGS = ("min_stop_gap_m", "steer_limit_deg")
# Limits on a steering channel. One applies when the recording or either build used that channel in the window.
# On a truck that steers through the torque overlay only there is no angle request to limit, and the limit is
# reported as not applicable for that reason; it is never met by a zero.
NEEDS_CHANNEL = {"angle_cmd_rate_peak": "angle", "angle_cmd_reversals": "angle"}
RATE_METRICS = ("angle_cmd_rate_peak", "angle_cmd_reversals")
# How closely a build's replay has to reproduce its own recording before a verdict rests on it. The limits are
# the tolerances between builds: a replay that is further from its recording than two builds may be from each
# other measures the replay, not the build.
# Each comparison names what the recording has to hold for it to apply: a channel that was in force, or None for
# one that always applies. One that applies and has no frames to rest on makes the scenario INVALID.
# Whether something is in force at all is a comparison of its own (EITHER_SIDE). It applies as soon as the
# recording or the replay has it: a replay that puts a request in force where the recording had none differs
# from it there, and that is not excused by the recording having nothing to compare the request itself with.
FIDELITY = {
  "lat_active_mismatch_share": "steering wanted",
  "lead_mismatch_share": None,
  "lead_range_diff_p95abs": "a vehicle ahead",
  "plan_accel_diff_p95abs": None,
  "angle_channel_mismatch_share": "steering wanted",
  "torque_channel_mismatch_share": "steering wanted",
  "angle_channel_unwanted_mismatch_s": "time without steering wanted",
  "torque_channel_unwanted_mismatch_s": "time without steering wanted",
  "wire_angle_diff_p95abs": "angle",
  "wire_torque_diff_p95abs": "torque",
  "wire_torque_sign_mismatch_share": "torque with a sign",
  "long_active_mismatch_share": "accel",
  "accel_channel_mismatch_share": "accel",
  "wire_accel_diff_median": "accel",
  "wire_accel_diff_p95abs": "accel",
  "accel_request_diff_median": "accel",
  "accel_request_diff_p95abs": "accel",
  "plan_accel_departure_diff_p95abs": "time after the stop",
  "long_active_departure_mismatch_share": "accel after the stop",
  "accel_channel_departure_mismatch_share": "accel after the stop",
  "wire_accel_departure_diff_median": "accel after the stop",
  "wire_accel_departure_diff_p95abs": "accel after the stop",
  "accel_request_departure_diff_median": "accel after the stop",
  "accel_request_departure_diff_p95abs": "accel after the stop",
}
EITHER_SIDE = {"lat_active_mismatch_share", "angle_channel_mismatch_share", "torque_channel_mismatch_share", "angle_channel_unwanted_mismatch_s",
               "torque_channel_unwanted_mismatch_s", "long_active_mismatch_share", "accel_channel_mismatch_share",
               "long_active_departure_mismatch_share", "accel_channel_departure_mismatch_share"}
DECLARATION_KEYS = {"scenario", "kind", "metric", "reason"}


# Every metric a manifest may put a limit or a tolerance on: those with a tolerance or a limit here, and the
# rest of what metrics.py works out per build and from the recording. A name that is none of them is a typo,
# and a limit on a typo binds nothing.
KNOWN_METRICS = frozenset(TOLERANCES) | frozenset(FIDELITY) | frozenset(EVERY_KIND) | frozenset(
  name for table in (BOUNDS, RECORDED_BOUNDS) for limits in table.values() for name in limits if name not in SETTINGS) | frozenset((
    "accel_request_min", "angle_channel_share", "angle_cmd_rate_peak", "angle_cmd_reversals", "angle_offset_diff_end", "angle_start_step_max",
    "assist_off_below_limit_longest_s", "assist_off_longest_s", "assist_off_past_limit_share", "assist_off_share", "brake_missing", "brake_onset_s",
    "curvature_abs_peak", "driver_braked", "lane_eligible_s", "lane_offset_abs_median_m", "lane_offset_abs_p95_m", "lane_offset_median_m",
    "lat_active_lost_longest_s", "lead_clearance_min_m", "lead_contact", "lead_gap_min_m", "lead_missing_after_select_s", "lead_select_range_m",
    "lead_select_s", "measured_decel_peak", "no_brake_onset", "onset_ttc_s", "plan_accel_min", "required_decel_at_onset", "required_decel_peak",
    "torque_channel_share", "torque_cmd_peak", "wheel_rate_peak", "wheel_reversals", "wire_accel_min",
    "angle_offset_deg_end", "angle_offset_average_deg_end", "steer_ratio_end", "stiffness_factor_end"))


# What is worked out from the recording alone, once, and never for a build: a tolerance between builds or a
# limit on a build's replay has nothing to apply to there, and a limit on the recording has nothing to apply to
# anywhere else.
RECORDED_METRICS = frozenset(("driver_braked", "lane_eligible_s", "lane_offset_abs_median_m", "lane_offset_abs_p95_m", "lane_offset_median_m",
                              "measured_decel_peak", "wheel_rate_peak", "wheel_reversals"))
BUILD_METRICS = KNOWN_METRICS - RECORDED_METRICS


class DeclarationError(ValueError):
  pass


def finite(x) -> bool:
  return isinstance(x, int | float) and math.isfinite(x)


def merged_bounds(table: Mapping, manifest: Mapping, scenario: Mapping, key: str) -> dict:
  kind = scenario["kind"]
  out = dict(EVERY_KIND) if key == "bounds" else {}
  out.update(table.get(kind, {}))
  out.update(manifest.get(key, {}).get(kind, {}))
  out.update(scenario.get(key, {}) if key == "bounds" else {})
  return out


def check_bound(value, limit: Mapping) -> str:
  if not finite(value):
    return "not applicable" if limit.get("optional") else "not judged"
  if "max" in limit and value > limit["max"]:
    return "fail"
  if "min" in limit and value < limit["min"]:
    return "fail"
  return "pass"


def beyond(value, limit: Mapping) -> float:
  """How far past its limit a value is. Zero inside it."""
  return max(value - limit["max"] if "max" in limit else 0.0, limit["min"] - value if "min" in limit else 0.0, 0.0)


def check_declarations(declared) -> list[Mapping]:
  """A declaration says which scenarios and which metrics, both in so many words: {"scenario": id glob} or
  {"kind": kind glob}, never both and never neither, with "metric" and a "reason". Nothing is implied: an entry
  that leaves a part out is refused, because it would otherwise read as "everything"."""
  if not isinstance(declared, list):
    raise DeclarationError("declarations must be a list")
  for entry in declared:
    if not isinstance(entry, Mapping):
      raise DeclarationError(f"a declaration must be an object, not {entry!r}")
    unknown = set(entry) - DECLARATION_KEYS
    if unknown:
      raise DeclarationError(f"declaration {dict(entry)!r}: unknown keys {sorted(unknown)}")
    if ("scenario" in entry) == ("kind" in entry):
      raise DeclarationError(f"declaration {dict(entry)!r}: name either a scenario or a kind")
    for key in ("scenario" if "scenario" in entry else "kind", "metric", "reason"):
      if not isinstance(entry.get(key), str) or not entry[key].strip():
        raise DeclarationError(f"declaration {dict(entry)!r}: {key} must be given, as text")
  return declared


def is_declared(declared: list[Mapping], scenario: Mapping, metric: str) -> str | None:
  """A scenario pattern is matched against the id only and a kind pattern against the kind only."""
  for entry in declared:
    scope, value = (entry["scenario"], scenario["id"]) if "scenario" in entry else (entry["kind"], scenario["kind"])
    if fnmatch.fnmatchcase(value, scope) and fnmatch.fnmatchcase(metric, entry["metric"]):
      return entry["reason"]
  return None


def fidelity_basis(sig: Signals, scenario: Mapping) -> dict[str, bool]:
  """What the recording holds that a replay of it can be compared with."""
  scene = metrics.Scene(sig, scenario)
  approach = slice(0, scene.eval_end + 1)
  after = slice(scene.eval_end + 1, None)
  angle, torque = (metrics.wire_on(sig, scene.grid, "log", name) for name in ("angle", "torque"))
  strong = torque & (np.abs(sig.on(scene.grid, "log", "wire/torque", "cmd")) >= metrics.TORQUE_SIGN_FLOOR)
  return {"steering wanted": bool((scene.logged_lat & scene.moving).any()), "steering": bool((angle | torque).any()),
          "angle": bool(angle.any()), "torque": bool(torque.any()), "torque with a sign": bool(strong.any()),
          "accel": bool(scene.logged_on[approach].any()), "accel after the stop": bool(scene.logged_on[after].any()),
          "time after the stop": bool(len(scene.grid[after])), "a vehicle ahead": True}


# A comparison of two values that both sides have to hold: it applies where the recording and its replay both
# have it, at one step or more, and rests on those steps.
BOTH_SIDES = {"lead_range_diff_p95abs"}


def check_fidelity(sig: Signals, scenario: Mapping, tolerances: Mapping) -> tuple[dict, list[str]]:
  """One build's replay against the recording it made: per comparison the value and what became of it, and the
  reasons the replay cannot stand for the build."""
  lost: dict[str, int] = {}
  values, frames = metrics.paired(sig, sig, scenario, prefixes=("log", "out"), lost=lost)
  basis = fidelity_basis(sig, scenario)
  problems = list(metrics.fidelity_problems(sig, scenario)) + lost_frames(lost, "the recording and its replay")
  rows, off, unjudged = {}, [], []
  for name, needs in FIDELITY.items():
    value = values.get(name)
    if name in EITHER_SIDE and not frames.get(name):
      status = f"not applicable (neither the recording nor its replay has {needs})"
    elif name in BOTH_SIDES and not frames.get(name):
      # (whether the two have it at the same steps is a comparison of its own: lead_mismatch_share)
      status = f"not applicable (the recording and its replay have {needs} at no step together)"
    elif name not in EITHER_SIDE and needs is not None and not basis[needs]:
      status = f"not applicable (the recording has no {needs})"
    elif value is None or not finite(value) or not frames.get(name):
      status = "not judged"
      unjudged.append(name)
    elif abs(value) > tolerances[name]:
      status = "off"
      off.append(f"{name} {value:.3g} (limit {tolerances[name]:.3g})")
    else:
      status = "ok"
    rows[name] = {"value": value if finite(value) else None, "frames": frames.get(name, 0), "status": status}
  if off:
    problems.append(f"the replay does not reproduce the recording this build made: {', '.join(off)}")
  if unjudged:
    problems.append(f"the replay could not be compared with the recording this build made: {', '.join(unjudged)}")
  return rows, problems


def lost_frames(lost: Mapping[str, int], who: str) -> list[str]:
  return [f"{name} could not be compared in {count} frames where {who} both have it: a value is not a number" for name, count in sorted(lost.items())]


def recording_provenance(scenario: Mapping, commits: Mapping[str, str | None], untrusted: Mapping[str, str], release: bool = False) -> tuple[bool, str]:
  """Whether this run can show that the replay reproduces the scenario's recording, and if not why.

  That takes a build of the run that verifiably made the recording: the manifest names its commit, a build
  is at that commit, and its tree is the commit and nothing else. Only that build's replay can be held
  against the recording. Without one the two replays are compared with each other and with nothing real."""
  made_by = scenario.get("recorded_commit")
  if not made_by:
    return False, "the manifest does not say which build made the recording"
  roles = [role for role in ("baseline", "candidate") if same_commit(made_by, commits.get(role))]
  if not roles:
    return False, "neither build of this run made the recording"
  if len({str(commits.get(role)).lower() for role in roles}) > 1:
    return False, "recorded_commit names both builds, and they are not the same commit"
  if release and not any(str(made_by).lower() == str(commits.get(role)).lower() for role in roles):
    # part of a hash names whatever commit starts with it; what a release rests on is named in full
    return False, "the manifest names the recording's build by part of its commit hash, and a release takes all of it"
  trusted = [role for role in roles if not untrusted.get(role)]
  if not trusted:
    return False, "; ".join(f"the {role} is at the recording's commit but {untrusted[role]}" for role in roles)
  return True, ""


MIN_COMMIT = 7


def same_commit(a: str | None, b: str | None) -> bool:
  """One names the other: the same hash, or its first characters, at least as many as name one commit."""
  if not a or not b:
    return False
  a, b = str(a).lower(), str(b).lower()
  return min(len(a), len(b)) >= MIN_COMMIT and (a.startswith(b) or b.startswith(a))


ROLES = ("baseline", "candidate")


def differ(a, b) -> bool:
  """Two reads of one value of the recording that are not the same: two numbers, or a number and none."""
  return finite(a) != finite(b) or (finite(a) and a != b)


def recorded_checks(scenario: Mapping, manifest: Mapping, reads: Mapping[str, Mapping], commits: Mapping[str, str | None]) -> list[dict]:
  """The limits on what the truck did in the recording, for the build that made it.

  reads: what each build's replay output says the recording holds (role -> recorded metrics). The recording is
  one, but each build decodes it for itself, and the two do not have to agree. The build that made the
  recording is held to what it reads of it itself: what happened on the road with that build is not the other
  build's to say. Where only one build has an output, that read stands for the recording. Where the two reads
  of a limit's value differ, the check says so ("conflict", with both reads): see misses()."""
  recorded_by = scenario.get("recorded_commit")
  made = {role: same_commit(recorded_by, commits.get(role)) for role in ROLES}
  checks = []
  for name, limit in merged_bounds(RECORDED_BOUNDS, manifest, scenario, "recorded_bounds").items():
    own = {role: reads[role].get(name) for role in ROLES if reads.get(role) is not None}
    value = {role: own[role] if role in own else next(iter(own.values()), None) for role in ROLES}
    reader = {role: role if role in own else next(iter(own), None) for role in ROLES}
    # (the recording as the report shows it: by the build that made it, the candidate where both or neither did)
    shown = "baseline" if made["baseline"] and not made["candidate"] else "candidate"
    check = {"metric": name, "limit": dict(limit), "baseline": value["baseline"] if made["baseline"] else None,
             "candidate": value["candidate"] if made["candidate"] else None, "recorded": value[shown], "on": "recording",
             "baseline_status": check_bound(value["baseline"], limit) if made["baseline"] else "not this build",
             "status": check_bound(value["candidate"], limit) if made["candidate"] else "not this build", "worsened": False}
    if any(made[role] and reader[role] not in (role, None) for role in ROLES):
      check["read_by"] = {role: reader[role] for role in ROLES if made[role]}
    if len(own) == 2 and differ(own["baseline"], own["candidate"]):
      check["conflict"], check["read"] = True, dict(own)
    checks.append(check)
  return checks


def misses(checks: list[dict]) -> list[dict]:
  """The limits the truck missed in the recording, for each build that made it.

  A miss the build that made the recording reads of it is kept as that build reads it. Where the two builds read
  the recording differently, a miss that either read shows is kept: the one read does not take back what the
  other found on the road, whichever of the two is the newer build, and whatever becomes of the scenario. Such a
  miss is labelled: "conflict", both reads ("read"), and the build whose read shows it ("read_by"). A miss taken
  from the other build's output because the build that made the recording has none says so as well ("read_by")."""
  out = []
  for c in checks:
    if c["on"] != "recording":
      continue
    for role, status in (("baseline", c["baseline_status"]), ("candidate", c["status"])):
      if status == "not this build":
        continue
      reads = c.get("read", {})
      # what this build is held to first (its own read, or the only one there is), then the other build's
      first = c.get("read_by", {}).get(role, role)
      for reader, value in ((first, c[role]), *((other, v) for other, v in reads.items() if other != first)):
        if check_bound(value, c["limit"]) == "fail":
          miss = {"metric": c["metric"], "by": role, "value": value, "limit": c["limit"]}
          if c.get("conflict"):
            miss |= {"conflict": True, "read": dict(reads), "read_by": reader}
          elif reader != role:
            miss["read_by"] = reader
          out.append(miss)
          break
  return out


def read_differently(checks: list[dict]) -> list[str]:
  """Why a scenario whose two builds read a limited value of the recording differently is not judged."""
  return [f"the two builds read {c['metric']} of the recording differently: the baseline {said(c['read']['baseline'])}, "
          + f"the candidate {said(c['read']['candidate'])}"
          for c in checks if c["on"] == "recording" and c.get("conflict")
          and (c["baseline_status"], c["status"]) != ("not this build", "not this build")]  # (a limit some build of the run is held to)


GAP, CLEARANCE = "lead_gap_min_m", "lead_clearance_min_m"
# m. The gap to a vehicle ahead that a release is not cleared under once the way forward a build was let off is
# put back. It is a gap and not a clearance, it is not a default, and nothing a manifest or a scenario sets moves
# it: not min_stop_gap_m, not a limit on lead_clearance_min_m, not optional.
RELEASE_GAP_M = 3.0


def clearance_unsaid(checks: list[dict], figures: Mapping, cand: Signals, scenario: Mapping, settings: Mapping,
                     with_it: Mapping | None = None) -> list[str]:
  """Why the gap behind a vehicle is not one a release can rest on: what the figures say of it holds only
  without the way forward that they let go of (metrics.with_what_was_let_go).

  Asked of the candidate, which is what is released, wherever lead_clearance_min_m or lead_gap_min_m is held to
  a limit. figures: the candidate's metrics. Two things are asked, each by itself.

  - Three metres. A gap that is RELEASE_GAP_M or more by the figure has to be that with the way put back. This
    is asked of the gap, and of nothing the scenario makes of it: whether a figure meets the scenario's limit,
    misses it as the baseline does (a known miss) or misses it outright does not come into it. A limit that
    asks for more than three metres classes a gap between the two as a miss, and a miss the baseline has as
    well as known: that is no answer to whether the three metres were there. Exactly RELEASE_GAP_M holds.
  - The scenario's own limits, each where the figure meets it: the same figure with the way put back has to meet
    it too, the clearance its limit and the gap a limit that is set on the gap itself, and the gap has to be
    RELEASE_GAP_M or more with it, also where the scenario asks for less and the figure is under three metres
    already. Exactly the limit holds. A scenario may say that it wants more than three metres by what has to
    stay free, by a limit on the clearance or by a limit on the gap: they are one thing said three ways, and
    each is held to. Where nothing was let go at the smallest gap the figures are the metrics themselves, and
    the scenario's limits have judged them.

  Where what was let go cannot be reckoned the answer is not yes. Nothing is asked of a gap that is under three
  metres by the figure and whose limit is missed: that is out of bounds by itself, failed or known as in any
  run (see the module's text for what that leaves).

  with_it: the figures with the way put back, where they are at hand (another reading of the gap: see
  clearance_read_otherwise). Else they are worked out from the candidate's replay."""
  out = []
  gap = figures.get(GAP, math.nan)
  held_to = {check["metric"]: check for check in checks if check["on"] == "replay" and check["metric"] in (CLEARANCE, GAP)}
  three_said = False  # (the three metres are said once, with the first of the two figures that is held to a limit)
  for name in (CLEARANCE, GAP):
    check = held_to.get(name)
    if check is None or not finite(gap) or not finite(check["candidate"]):
      continue
    figure = check["candidate"]
    holds = check["status"] == "pass"
    if not holds and gap < RELEASE_GAP_M:
      continue
    if with_it is None:
      with_it = metrics.with_what_was_let_go(cand, scenario, settings)
    gap_with, figure_with = with_it.get(GAP, math.nan), with_it.get(name, math.nan)
    reckoned = finite(gap_with) and finite(figure_with)
    untouched = reckoned and gap_with == gap and figure_with == figure  # (nothing was let go where the gap is smallest)
    limit = {k: v for k, v in check["limit"].items() if k != "optional"}
    put_back = f"with it put back the gap is {metres(gap_with, RELEASE_GAP_M)} m" if reckoned else "what the gap is with it put back cannot be reckoned"
    if not reckoned or (gap_with < RELEASE_GAP_M and (gap >= RELEASE_GAP_M or not untouched)):
      if three_said:
        continue
      three_said = True
      why = put_back if not reckoned else f"{put_back}, under the {RELEASE_GAP_M:g} m a release needs whatever limit or setting the scenario has"
    elif holds and check_bound(figure_with, limit) != "pass" and name == CLEARANCE:
      why = f"{put_back} and {metres(figure_with, limit.get('min'))} m is over of it, which misses the scenario's limit"
    elif holds and check_bound(figure_with, limit) != "pass":
      why = f"{put_back.replace('the gap is', 'it is')}, which misses that limit"
    else:
      continue
    known = check["status"] == "fail" and check["baseline_status"] == "fail" and not check["worsened"]
    if name == CLEARANCE:
      classed = "holds" if holds else "is a miss the baseline has as well" if known else "is missed"
      what = (f"the gap to the vehicle ahead is {metres(gap)} m by {GAP}, and {CLEARANCE} ({metres(figure)} m: what is over of the gap "
              + f"beyond the {metres(settings.get('min_stop_gap_m', 0.0))} m that has to stay free) {classed}")
    else:
      classed = "meets" if holds else "misses, as the baseline does," if known else "misses"
      what = f"the gap to the vehicle ahead is {metres(gap)} m by {GAP}, which {classed} the limit the scenario has on the gap itself ({bound_text(limit)})"
    out.append(f"{what}, only as far as the build's way forward is followed for {metrics.HORIZON_S:g} s and then let go: {why}. "
               + "A release is not cleared on that, whatever is declared")
  return out


STANDING, TO_REST = "at the moments, standing", "at the moments, to the rest"
READ_BY = {"by the times": "with each message of the radar, the rest and each step of the hold taken at its own time",
           "to the moving off": "in the window that ends where the recorded truck moves off",
           "at the moments": "with what the build has at the very moment of each step, each message of the radar, the rest and the end of the hold",
           STANDING: ("at the very moment of each, with the recorded truck taken as standing from the car's last sample before its rest "
                      + "to where the hold ends"),
           TO_REST: "at the very moment of each, with the recorded truck taken as under way until its rest itself"}
# The two ends of what the car's samples leave open about when the truck came to rest. A release is asked with
# the candidate at one end and the baseline at the other: which the baseline is at, for the candidate's.
OTHER_END = {STANDING: TO_REST, TO_REST: STANDING}
CONTACT = "lead_contact"


def outside_at_least(one: float, other: float, limit: Mapping) -> float:
  """How far outside a limit a figure is at the least that lies somewhere from `one` to `other`: nothing where
  that stretch reaches into what the limit allows, at an end of it or between the two."""
  low, high = min(one, other), max(one, other)
  if "max" in limit and low > limit["max"]:
    return low - limit["max"]
  if "min" in limit and high < limit["min"]:
    return limit["min"] - high
  return 0.0


def clearance_read_otherwise(checks: list[dict], base: Signals, cand: Signals, scenario: Mapping, settings: Mapping, tolerances: Mapping,
                             strict: bool) -> list[str]:
  """Why the gap behind a vehicle is not one a release can rest on although it is by the figures of this window:
  the same stop, read another way it can be read, is not cleared (metrics.clearance_readings).

  A moment of a stop lies where it lies among the steps, and a window ends where it ends. The figures count a
  moment at a step, with the worst of what a build had by the steps around it, and which steps those are
  depends on where the window's last step lies. Whether a release is cleared follows the gap that comes of it in
  both directions: under three metres and missed as the baseline misses it, the miss is known and passes; three
  metres, and less with what was let go put back, it is not cleared. So one stop could be cleared in one window
  and refused in another that holds nothing more of the stop.

  A release that this window would clear is therefore asked again of each other reading of the same stop, by the
  same rules and with nothing else changed: both builds' figures of that reading against the scenario's limits
  (a new miss, one further out than the baseline's by more than the tolerance, any miss in strict mode), and
  the candidate's with what was let go put back (clearance_unsaid). Refused in one of them, it is not cleared:
  the scenario is inconclusive, whatever is declared and strict or not. Nothing is cleared by this that the
  window's own figures refuse, and nothing they fail is made anything else: this is asked only of what would
  pass. The readings are the same for every window that holds the stop to the moment the recorded truck moves
  off, so the answer is.

  When the truck came to rest is open from the car's last sample before its rest to the rest, and what a build
  has from then on, through the hold, depends on it (metrics.stop_metrics). The two builds are not asked at one
  time of rest each: a candidate can be further in than the baseline by more than the tolerance for a time
  between the two ends and for neither end. They are asked across the stretch. The candidate is asked at each
  of its two ends, and a figure of its that misses a limit is held against the baseline wherever, from one of
  the baseline's two ends to the other, the baseline is nearest to what the limit allows
  (outside_at_least). Where the baseline's two ends reach into what the limit allows, at an end or anywhere
  between them, the baseline may meet the limit for a time of rest at which the candidate does not, and the
  miss is one the baseline does not have. Where they do not, the candidate is further out by what it is
  outside less the least the baseline is. For a limit from below that is the candidate standing from the
  last sample against the baseline under way until the rest, and for one from above the other way round. A
  limit from both sides is not two limits asked one at a time: a baseline under it at one end and over it at
  the other meets it in between, and misses at both its ends are no miss the candidate's can be passed by.

  One thing is left out of that, and only that: where the two builds are followed from the very same things
  through the stop (metrics.projected_alike), one has at every moment what the other has whenever the truck
  came to rest, and the baseline is read at the candidate's end. A miss is then the baseline's as well, to
  the last digit, with any tolerance and with none. What is asked of the candidate alone stays as it is at
  both ends: its own limits, and its gap with what was let go put back.

  And it is asked between the two ends, wherever from one to the other the candidate meets a limit. Of a figure
  that meets its limit the same figure with the way put back is asked, and the two ends are two figures of a
  stretch: for some time of rest the candidate has each figure between them. An end can miss where a time of
  rest between does not (under a limit from both sides at one end and over it at the other; or over a limit
  from above at one end only), and each miss can be one the baseline has. An end can meet its limit with
  nothing let go, which is its own figure put back and is asked nothing more, where every other time of rest
  has something let go. So what was let go put back, as either end has it, has to meet the limit and leave
  RELEASE_GAP_M wherever the stretch reaches into what the limit allows, less only an end that has nothing let
  go (met_between). Of the candidate alone, whatever the baseline has and whether the two are followed from
  the same things or not."""
  # (what a gap decides: the gap, the clearance it leaves, and whether the build is at the vehicle)
  held_to = [check for check in checks if check["on"] == "replay" and check["metric"] in (CLEARANCE, GAP, CONTACT) and check["status"] in ("pass", "fail")]
  if not held_to:
    return []
  theirs = {"baseline": metrics.clearance_readings(base, scenario, settings), "candidate": metrics.clearance_readings(cand, scenario, settings)}
  measured = theirs["candidate"].get("as measured", {})
  alike: bool | None = None
  out = []
  # (a build that an end is no other reading for has the stop at its moments there)
  at_moments = {role: of.get("at the moments", of.get("as measured", {})) for role, of in theirs.items()}
  ends = {role: {end: of.get(end, at_moments[role]) for end in OTHER_END} for role, of in theirs.items()}
  for reading, how in READ_BY.items():
    across = False  # (whether the baseline is taken from one of its two ends to the other)
    if reading in OTHER_END:
      if not any(end in of for of in theirs.values() for end in OTHER_END):
        continue
      if alike is None:
        alike = metrics.projected_alike(base, cand, scenario)
      across = not alike
      read = {"candidate": ends["candidate"][reading], "baseline": ends["baseline"][reading if alike else OTHER_END[reading]]}
    elif not any(reading in of for of in theirs.values()):
      continue
    else:
      # (a build the reading is no other one for has what was measured)
      read = {role: of.get(reading, of.get("as measured", {})) for role, of in theirs.items()}
    again, why = [], []
    at_the_other_end = True  # (whether the baseline is nearest what each limit allows at its other end, for what is said here)
    for check in held_to:
      name = check["metric"]
      b, c = read["baseline"].get(name, math.nan), read["candidate"].get(name, math.nan)
      limit = {k: v for k, v in check["limit"].items() if k != "optional"}
      missed, missed_before = check_bound(c, limit), check_bound(b, limit)
      worsened = missed == "fail" and missed_before == "fail" and beyond(c, limit) - beyond(b, limit) > tolerances.get(name, 0.0)
      meets_between = False
      if across:
        here, there = (ends["baseline"][end].get(name, math.nan) for end in (reading, OTHER_END[reading]))
        if finite(here) and finite(there) and missed_before in ("pass", "fail"):
          least = outside_at_least(here, there, limit)
          meets_between = least == 0.0 and missed_before == "fail"
          missed_before = "fail" if least > 0.0 else "pass"
          worsened = missed == "fail" and least > 0.0 and beyond(c, limit) - least > tolerances.get(name, 0.0)
          nearest_there = least == beyond(b, limit)
        else:
          missed_before, nearest_there = "not judged", True
      again.append({**check, "baseline": b, "candidate": c, "baseline_status": missed_before, "status": missed, "worsened": worsened})
      known = missed == "fail" and missed_before == "fail" and not worsened
      if "not judged" in (missed, missed_before):
        why.append(f"{name} cannot be worked out")
        continue
      if across and missed == "fail":
        # (said once, at the end the candidate is further out at; at this one where it is as far out at both)
        other = beyond(ends["candidate"][OTHER_END[reading]].get(name, math.nan), limit)
        if other > beyond(c, limit) or (other == beyond(c, limit) and reading != STANDING):
          continue
      if missed == "fail" and (strict or not known):
        how_missed = ("as the baseline does, which strict mode fails" if known else "further out than the baseline" if worsened
                      else "and the baseline need not: between its two ends it meets the limit" if meets_between else "and the baseline does not")
        at_the_other_end = at_the_other_end and (not across or nearest_there)
        if name == CONTACT:
          why.append(f"the build is at the vehicle or past it ({name}), {how_missed}")
        else:
          why.append(f"{name} is {metres(c, limit.get('min'))} m and misses its limit ({bound_text(limit)}), {how_missed}")
    why += [text.removesuffix(". A release is not cleared on that, whatever is declared")
            for text in clearance_unsaid(again, read["candidate"], cand, scenario, settings, with_it=read["candidate"].get("with", {}))]
    if why:
      against = ""
      if across and not at_the_other_end:
        against = ", against the baseline wherever from that last sample to the rest it is nearest its limit,"
      elif across:
        against = f", against the baseline {'under way until the rest' if reading == STANDING else 'standing from that last sample'},"
      out.append(f"the gap to the vehicle ahead is {metres(measured.get(GAP, math.nan))} m as this window measures it and is not refused by that. "
                 + f"The same stop read {how}{against} has {metres(read['candidate'].get(GAP, math.nan))} m, and there: {'; and '.join(why)}. "
                 + "A stop is not cleared for a release by where its window ends or where its moments lie among the steps, whatever is declared")
  out += met_between(held_to, ends["candidate"], measured)
  return out


def met_between(held_to: list[dict], ends: Mapping, measured: Mapping) -> list[str]:
  """Why a gap is not one a release can rest on for a time of rest between the two ends of what the car's
  samples leave open, where no end has said so (clearance_read_otherwise).

  A figure runs from what it is with the truck standing from the last sample to what it is under way until the
  rest, and for some time of rest it is each figure from the one to the other. All of that which the limit
  allows is figures that meet their limit, and of such a figure the same with what was let go put back is
  asked (clearance_unsaid): it has to meet the limit as well, and leave RELEASE_GAP_M. One figure is asked
  nothing more: one with nothing let go, which is itself put back. Only an end can be shown to be that, by its
  own figures. So what is asked here is all of the stretch that the limit allows, less an end with nothing let
  go: the limit's own two edges come into it only as where that begins and stops, and whether an end meets the
  limit or misses it only as whether the end is of it.

  Not said where that is one figure and an end's (the end's own reading asks it, as it is there), and not said
  again where an end that the limit allows has something let go and is refused by its own figures. What was
  let go put back is taken as either end has it: the two are one figure, and where they are not the less
  favourable holds."""
  out = []
  both = (STANDING, TO_REST)
  for check in held_to:
    name = check["metric"]
    if name not in (CLEARANCE, GAP):
      continue
    limit = {k: v for k, v in check["limit"].items() if k != "optional"}
    figure = {end: ends[end].get(name, math.nan) for end in both}
    if not all(finite(value) for value in figure.values()):
      continue
    # (what of the stretch the limit allows: from `low` to `high`, each of them an end or an edge of the limit)
    low = max(min(figure.values()), limit.get("min", -math.inf))
    high = min(max(figure.values()), limit.get("max", math.inf))
    if low > high:
      continue  # (outside the limit whenever the truck came to rest: a miss throughout, asked at the ends)
    if low == high and low in figure.values():
      continue  # (one figure, and an end's: asked there, with what that end has let go or with nothing)
    put_back = {end: (ends[end].get("with", {}).get(GAP, math.nan), ends[end].get("with", {}).get(name, math.nan)) for end in both}

    def refused(pairs, limit=limit):
      if not all(finite(gap_with) and finite(figure_with) for gap_with, figure_with in pairs):
        return "what it is with what was let go put back cannot be reckoned"
      short = [gap_with for gap_with, _ in pairs if gap_with < RELEASE_GAP_M]
      if short:
        return f"with what was let go put back the gap is {metres(short[0], RELEASE_GAP_M)} m, under the {RELEASE_GAP_M:g} m a release needs"
      missing = [figure_with for _, figure_with in pairs if check_bound(figure_with, limit) != "pass"]
      if missing:
        return f"with what was let go put back it is {metres(missing[0], limit.get('min'))} m, which misses that limit"
      return None

    met = {end: check_bound(figure[end], limit) == "pass" for end in both}
    untouched = {end: met[end] and put_back[end] == (ends[end].get(GAP, math.nan), figure[end]) for end in both}
    if any(met[end] and not untouched[end] and refused([put_back[end]]) for end in both):
      continue  # (said by that end's own reading, of the same figures)
    why = refused(list(put_back.values()))
    if why is None:
      continue
    if not any(met.values()):
      sides = f"on either side of its limit ({bound_text(limit)}), which it meets for a time of rest between the two"
    else:
      nothing = {end: " with nothing let go there" if untouched[end] else "" for end in both}
      sides = (f"the first {'meets' if met[STANDING] else 'misses'} its limit ({bound_text(limit)}){nothing[STANDING]} and the second "
               + f"{'meets' if met[TO_REST] else 'misses'} it{nothing[TO_REST]}, a limit which it meets for a time of rest between the two "
               + "with something let go")
    out.append(f"the gap to the vehicle ahead is {metres(measured.get(GAP, math.nan))} m as this window measures it and is not refused by that. "
               + f"The same stop read at the very moment of each has {name} at {metres(figure[STANDING], limit.get('min'))} m with the recorded truck "
               + f"taken as standing from the car's last sample before its rest and at {metres(figure[TO_REST], limit.get('max'))} m with it taken "
               + f"as under way until its rest itself: {sides}, "
               + f"and there only as far as the build's way forward is followed for {metrics.HORIZON_S:g} s and then let go: {why}. "
               + "A stop is not cleared for a release by where its window ends or where its moments lie among the steps, whatever is declared")
  return out


def bound_text(limit: Mapping) -> str:
  return " and ".join(f"{'at least' if key == 'min' else 'at most'} {metres(limit[key])} m" for key in ("min", "max") if key in limit)


def metres(value, against=None) -> str:
  """A distance as the report says it, to the millimetre and finer where it has to be: one that reads like
  the number it is held against, and is not that number, is written out in full."""
  if not finite(value):
    return "no number of"
  text = f"{value:.9g}"
  return repr(float(value)) if finite(against) and value != against and text == f"{against:.9g}" else text


def said(value) -> str:
  return f"{value:.6g}" if finite(value) else "nothing"


def recorded_out_of_bounds(scenario: Mapping, manifest: Mapping, reads: Mapping[str, Signals], commits: Mapping[str, str | None] | None = None) -> list[dict]:
  """The limits the truck missed in the recording, from the replay outputs there are (role -> signals): their
  recorded side is all this reads. For a scenario whose replays cannot be compared."""
  return misses(recorded_checks(scenario, manifest, {role: metrics.recorded_metrics(sig, scenario) for role, sig in reads.items()}, commits or {}))


def evaluate(scenario: Mapping, manifest: Mapping, base: Signals, cand: Signals, declared: list[Mapping],
             commits: Mapping[str, str | None] | None = None, strict: bool = False,
             untrusted: Mapping[str, str] | None = None, release: bool = False,
             unsettled: Mapping[str, list] | None = None, uncovered: Mapping[str, list] | None = None) -> dict:
  """Everything the report says about one scenario.

  untrusted: per role, why that build's tree is not simply its commit (empty when it is). release: the verdict
  is for a release, so a scenario whose replay cannot be shown to reproduce its recording is not judged.
  unsettled: per role, what the replay itself reports about not having started in the recorded state.
  uncovered: per role, why the recording the replay was given is not known to hold the whole window."""
  commits = commits or {}
  untrusted = untrusted or {}
  check_declarations(declared)
  tolerances = effective_tolerances(manifest, scenario)
  hidden = hidden_tolerances(tolerances)
  invalid = [f"baseline: {p}" for p in metrics.validity(base, scenario, hidden)] + [f"candidate: {p}" for p in metrics.validity(cand, scenario, hidden)]
  invalid += metrics.same_recording(base, cand, scenario)
  bounds = merged_bounds(BOUNDS, manifest, scenario, "bounds")
  settings = {k: bounds.pop(k) for k in SETTINGS if k in bounds}
  per_build = {"baseline": metrics.build_metrics(base, scenario, settings), "candidate": metrics.build_metrics(cand, scenario, settings)}
  lost: dict[str, int] = {}
  paired = metrics.paired(base, cand, scenario, lost=lost)[0]
  invalid += lost_frames(lost, "the two builds")
  # (what each build reads of the recording: the build that made it is held to its own read, see recorded_checks)
  reads = {"baseline": metrics.recorded_metrics(base, scenario), "candidate": metrics.recorded_metrics(cand, scenario)}

  rows = []
  # a metric only one build has is compared too: it is there for one and missing for the other
  for name in sorted(set(per_build["baseline"]) | set(per_build["candidate"]) | set(paired)):
    if name in paired:
      b, c, delta = None, None, paired[name]
    else:
      b, c = per_build["baseline"].get(name), per_build["candidate"].get(name)
      delta = c - b if isinstance(b, int | float) and isinstance(c, int | float) and finite(b) and finite(c) else None
      if delta is None and finite(b) != finite(c):
        # the metric exists for one build only: one of them braked, found a lead or steered and the other did not
        delta = math.inf
    tolerance = tolerances.get(name)
    if tolerance is None:
      status = "info"
    elif delta is None or (isinstance(delta, float) and math.isnan(delta)):
      status = "skipped"
    elif abs(delta) <= tolerance:
      status = "same"
    else:
      reason = is_declared(declared, scenario, name)
      status = "declared" if reason else "moved"
    rows.append({"metric": name, "baseline": b, "candidate": c, "delta": None if delta is None or not math.isfinite(delta) else delta,
                 "appeared": delta is not None and math.isinf(delta), "tolerance": tolerance, "status": status})

  used = {role: metrics.channels_used(sig, scenario) for role, sig in (("baseline", base), ("candidate", cand))}
  checks = []
  for name, limit in bounds.items():
    b, c = per_build["baseline"].get(name), per_build["candidate"].get(name)
    check = {"metric": name, "limit": dict(limit), "baseline": b, "candidate": c, "on": "replay",
             "baseline_status": check_bound(b, limit), "status": check_bound(c, limit), "worsened": False}
    channel = NEEDS_CHANNEL.get(name)
    if channel is not None and not any(used[role][channel] for role in used):
      # stated, with its reason: there is no request on this channel to hold to a limit
      check["baseline_status"] = check["status"] = f"not applicable (no {channel} channel in the recording or either replay)"
    if check["status"] == "fail" and check["baseline_status"] == "fail":
      # known, unless the candidate is further out than the baseline by more than the metric may move
      check["worsened"] = beyond(c, limit) - beyond(b, limit) > tolerances.get(name, 0.0)
    checks.append(check)
  recorded_by = scenario.get("recorded_commit")
  checks += recorded_checks(scenario, manifest, reads, commits)
  # the recording as the build that made it reads it (the candidate where both builds or neither made it)
  read_by = "baseline" if same_commit(recorded_by, commits.get("baseline")) and not same_commit(recorded_by, commits.get("candidate")) else "candidate"
  recorded = reads[read_by]
  # A value of the recording that a limit is held on, and that the two builds read differently, is not a value
  # the scenario can be judged on. What either read found on the road is kept all the same (misses).
  invalid += read_differently(checks)
  if same_commit(recorded_by, commits.get("baseline")) and same_commit(recorded_by, commits.get("candidate")) \
     and str(commits.get("baseline")).lower() != str(commits.get("candidate")).lower():
    invalid.append("recorded_commit names both builds, and they are not the same commit: give more of the hash")
  invalid += [f"{c['metric']} could not be judged ({'the recording' if c['on'] == 'recording' else 'the candidate'})"
              for c in checks if c["status"] == "not judged"]
  # A limit on a build's replay is a limit on both replays. Where the baseline has no value there is nothing
  # the candidate's value differs from and nothing that says the limit was held before: for a release that is
  # a scenario that tests nothing, whatever was declared. (Without a release it stays a difference, to declare
  # or not.)
  # (The same of a limit marked optional: with a value for the candidate and none for the baseline it applies to
  # the candidate alone, and nothing shows it was held before. With no value for either it does not apply.)
  if release:
    invalid += [f"{c['metric']} could not be judged (the baseline): for a release no declaration stands in for it"
                for c in checks if c["on"] == "replay" and ((c["baseline_status"] == "not judged" and c["status"] != "not judged")
                                                          or (c["baseline_status"] == "not applicable" and c["status"] in ("pass", "fail")))]
  # A rate is taken from frames, not from a frame held on (metrics.steering_metrics). The recording's request is
  # what both builds were replayed against and what a replay is held to: where a rate is held to a limit, it has
  # to rest on its frames the same way.
  rated = [name for name in RATE_METRICS if name in bounds and not bounds[name].get("optional")]
  if rated and any(metrics.recorded_request_held(sig, scenario) for sig in (base, cand)):
    invalid.append(f"the recording's angle request is in force on a frame held longer than {metrics.RATE_FRAME_MAX_AGE_S} s: "
                   + f"{' and '.join(rated)} would be judged against a request that was not seen being made")
  # a limit on the recording that cannot be worked out is as unjudged for the baseline that made it as for the candidate
  invalid += [f"{c['metric']} could not be judged (the recording, made by the baseline)"
              for c in checks if c["on"] == "recording" and c["baseline_status"] == "not judged" and c["status"] != "not judged"]

  fidelity = {}
  differs: list[str] = []  # the builds that made the recording and whose replay is not shown to reproduce it
  for label, sig in (("baseline", base), ("candidate", cand)):
    if same_commit(recorded_by, commits.get(label)):
      fidelity[label], problems = check_fidelity(sig, scenario, tolerances)
      invalid += [f"{label}: {problem}" for problem in problems]
      differs += [label] if problems else []

  for role, reasons in (unsettled or {}).items():
    invalid += [f"{role}: the replay did not start in the recorded state: {why}" for why in reasons]
  for role, reasons in (uncovered or {}).items():
    invalid += [f"{role}: the window is not all recorded: {why}" for why in reasons]
  established, why_not = recording_provenance(scenario, commits, untrusted, release)
  if release and not established:
    invalid.append(f"for a release the replay has to be shown to reproduce the recording, and it cannot be: {why_not}")
  if established and differs:
    # A build of the run made the recording, and its replay was held against it and does not stand for it:
    # that is not a replay shown to reproduce the recording (the scenario is INVALID for it, see above).
    established, why_not = False, f"the replay of the build that made the recording ({' and '.join(differs)}) is not shown to reproduce it"

  # What the truck did in the recording is a finding of its own. It is kept whatever becomes of the replay: a
  # scenario that cannot be judged still says that the build that made the recording missed a limit on the road.
  recorded_out = misses(checks)
  moved = [r["metric"] for r in rows if r["status"] == "moved"]
  out_of_bounds = [c["metric"] for c in checks if c["status"] == "fail"]
  worsened = [c["metric"] for c in checks if c["worsened"]]
  existing = [c["metric"] for c in checks if c["status"] == "fail" and c["baseline_status"] == "fail"]
  new = [m for m in out_of_bounds if m not in existing]
  bounds_failed = bool(out_of_bounds) if strict else bool(new) or bool(worsened)
  # A release is not cleared on a gap that holds only because the way forward a build made is let go after
  # HORIZON_S (see the module's text). That is asked whatever was declared and in strict mode or not, and of a
  # release only: without one the figures are a comparison of two builds and say what they said.
  inconclusive = clearance_unsaid(checks, per_build["candidate"], cand, scenario, settings) if release else []
  if release and not (invalid or moved or bounds_failed or inconclusive):
    # (and what would pass is asked again of every other reading of the same stop: see clearance_read_otherwise)
    inconclusive = clearance_read_otherwise(checks, base, cand, scenario, settings, tolerances, strict)
  return {
    "id": scenario["id"], "kind": scenario["kind"], "note": scenario.get("note", ""),
    "validity": "FAIL" if invalid else "PASS",
    "difference": "FAIL" if moved else "PASS",
    "bounds": "FAIL" if bounds_failed else "KNOWN" if out_of_bounds else "PASS",
    # (what fails by itself fails: inconclusive is what an otherwise passing scenario is, and nothing less)
    "verdict": "INVALID" if invalid else "FAIL" if moved or bounds_failed else "INVALID" if inconclusive else "PASS",
    "invalid": invalid,
    "inconclusive": inconclusive,
    "moved": moved,
    "declared": [r["metric"] for r in rows if r["status"] == "declared"],
    "out_of_bounds": out_of_bounds,
    "existing": existing,
    "worsened": worsened,
    "recorded_out_of_bounds": recorded_out,
    "metrics": rows, "checks": checks, "recorded": recorded, "recorded_read_by": read_by, "fidelity": fidelity,
    "fidelity_established": established, "fidelity_not_established": why_not,
  }
