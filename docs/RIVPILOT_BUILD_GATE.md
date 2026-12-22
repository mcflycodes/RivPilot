# RivPilot build gate

The build gate answers one question before a build goes on a vehicle: on drives that were already recorded,
would this build have asked the car for anything different from the build it replaces, and does what it asks
for stay inside fixed limits?

It replays the control stack of two builds on the same recorded windows and compares the requests each one
would have put on the bus. It runs on a development machine, CPU only. It does not replace a drive.

This is phase 1. It covers the radar, the longitudinal planner, the controls, the car port and the parameter
learner. The driving model is not run: its outputs are taken from the recording. See [Limits](#limits).

## Running it

Both builds must be built checkouts with their own environment (`uv sync`, then `scons`). The gate starts each
tree's own interpreter for the replays, so the two builds never share code.

```
tools/rivpilot/gate/run.py \
  --manifest /path/to/pack/manifest.json \
  --baseline /path/to/baseline-tree=baseline \
  --candidate /path/to/candidate-tree=candidate \
  --out /path/to/report-dir
```

| Option | Meaning |
|---|---|
| `--baseline`, `--candidate` | Built tree, optionally `TREE=label` for the report. |
| `--out` | Directory for `report.md` and `report.json`. |
| `--work` | Directory for replay outputs. Default `OUT/work`. |
| `--jobs` | Replays run at once. Each one starts about five processes. |
| `--only GLOB` | Only scenarios whose id or kind matches. Repeatable. |
| `--declare KIND:METRIC` | A change this build means to make. Globs allowed. Repeatable. |
| `--declarations FILE` | JSON list of `{"kind" or "scenario", "metric", "reason"}`. |
| `--strict` | Also fail on limits the baseline misses as well. |
| `--reuse` | Reuse replay outputs when build, scenario and worker are unchanged. |

Exit status: `0` every scenario passed, `1` a scenario failed, `2` a scenario could not be replayed. A
scenario that cannot be replayed is never counted as a pass.

Replay outputs in the work directory hold decoded signals from the recordings. Keep that directory, the
manifest and the recordings out of the repository.

## The scenario manifest

The scenario pack is not part of this repository. A manifest is a JSON file next to the recordings it names:

```json
{
  "version": 1,
  "name": "example pack",
  "defaults": {"pre_roll_s": 15, "post_roll_s": 1},
  "tolerances": {"wire_angle_diff_p95abs": 2.0},
  "bounds": {"red_light": {"required_decel_peak": {"max": 3.0}}},
  "scenarios": [
    {
      "id": "red-light-01",
      "kind": "red_light",
      "segments": ["logs/drive-a/12/rlog.zst", "logs/drive-a/13/rlog.zst"],
      "window": [1520.0, 1541.5],
      "params": "params/drive-a.json",
      "recorded_commit": "0123abcd",
      "note": "empty junction, no vehicle ahead"
    }
  ]
}
```

| Key | Meaning |
|---|---|
| `segments` | Log files or URLs in drive order. Relative paths are relative to the manifest. |
| `window` | Start and end in log monotonic seconds. Metrics are worked out over this window. |
| `pre_roll_s`, `post_roll_s` | Extra recording replayed before and after the window so the processes settle. |
| `kind` | What the scenario tests. Selects the limits. See below. |
| `params` | Device parameters the drive ran with: `{"Key": "text"}` or `{"Key": {"b64": "..."}}`, inline or a file. Without it the parameters in the log's own header are used. |
| `recorded_commit` | The build that made the recording. Limits on recorded behaviour apply to that build only. |
| `takeover_t`, `rest_t` | When the driver started braking, and when the vehicle came to rest. Found from the log when absent. |
| `stop_gap_m`, `distance_at_takeover_m` | Gap to the vehicle ahead at rest, and the distance left to the stop line when the driver took over (for stops the recording does not finish). |
| `tolerances`, `bounds` | Overrides for this scenario. |

Kinds: `red_light`, `stop_sign`, `stopped_lead`, `sharp_turn`, `crawl`, `lane_keep`, `green_light`,
`control`. A `control` scenario is a window where nothing is expected to change; its tolerances are a
quarter of the usual ones.

## What is replayed

For every scenario and each build the gate runs, on the recorded inputs:

1. the car port (`card`, with the car's own `CarController`), `radard`, `plannerd` and `controlsd` together,
   each fed by the others' replayed outputs;
2. `paramsd` alone on the recorded inputs.

The frames the build asks to send are decoded with that build's own DBC. Where a car brand has a wire profile
(`tools/rivpilot/gate/wire.py`), the gate reads the actuator requests from those frames; without one it still
compares `carControl` and `carOutput`.

Recorded and taken as input: camera model outputs, pose and calibration, vehicle state (`carState`),
engagement state, driver monitoring, and the device parameters of the drive.

### State from before the window

A window starts mid-drive, and some state cannot be rebuilt from the window. The gate sets it from the
recording at the first replayed frame, and reports what it set:

- that the driver had switched steering assistance on, held for the first second while the car port's message
  readers fill;
- which steering channel was in use and the last angle sent;
- the integral term of the longitudinal controller, which follows the recorded one throughout. In open loop an
  integrator sums an error that the replayed request never corrects, so it cannot be replayed. A change to the
  integral gain is therefore not tested.

A build that lacks one of these places is replayed without it.

## What is measured

Per build, over the window:

| Metric | Meaning |
|---|---|
| `assist_off_longest_s`, `assist_off_share` | Steering wanted, vehicle moving, and neither steering channel requested. |
| `assist_off_below_limit_longest_s` | The same with the wheel inside the angle limit (90 degrees unless set). |
| `assist_off_past_limit_share` | The same with the wheel past the limit. |
| `angle_channel_share`, `torque_channel_share` | Share of the wanted time each channel is requested. |
| `angle_cmd_rate_peak`, `angle_cmd_reversals` | Angle request rate, averaged over 0.2 s, and how often it swings from one direction to the other. |
| `angle_start_step_max` | Largest gap between the first angle request of a stint and the wheel. |
| `torque_cmd_peak` | Largest torque request. |
| `curvature_abs_peak` | Largest desired curvature. |
| `accel_request_min`, `plan_accel_min` | Strongest braking requested and planned, up to the driver's takeover. |
| `brake_onset_s`, `no_brake_onset` | When the request first holds at or below -0.5 m/s² for 0.25 s. |
| `required_decel_at_onset`, `required_decel_peak` | The constant deceleration needed to stop in the room left: the worst value before the build begins to brake, and the worst over the approach. |
| `onset_ttc_s` | Lowest time to collision before the build begins to brake. |
| `lead_select_s`, `lead_select_range_m`, `lead_present_share`, `lead_missing_after_select_s` | When and how far away the radar first reports a vehicle ahead, and how well it keeps it. |
| `angle_offset_deg_end`, `angle_offset_average_deg_end`, `steer_ratio_end`, `stiffness_factor_end` | The parameter learner's result at the end of the window. |

Frame by frame, candidate minus baseline: `wire_angle_diff_*` (median, mean, 95th percentile of the absolute
difference, and the median at speed on a straight), `curvature_diff_*`, `accel_request_diff_*`,
`plan_accel_diff_*`, `angle_channel_mismatch_share`, `torque_channel_mismatch_share`, `lead_mismatch_share`,
`lead_range_diff_p95abs`, `angle_offset_diff_end`.

From the recording itself (what the vehicle did, driver included): lane position from the model's lane lines
where they are confident and the road is straight, steering wheel rate and reversals, whether the driver
braked, peak measured deceleration.

### Required deceleration

Room is measured in the recording: to the vehicle ahead when the vehicle does not stop in the window, otherwise
to the point where it came to rest (plus the gap it left, when known). A build that asks for what the
recording asked for gets the recorded approach back exactly. Where a build's request differs, its speed and
position are moved by that difference, carried for four seconds: past that the build would have been reacting
to a different situation from the recorded one, and its request on the recorded inputs says nothing more.
Differences under 0.1 m/s² are treated as replay noise, and nothing is judged below 3 m/s.

The evaluation stops when the driver takes over. If the build had not begun to brake by then, the value at
takeover is the result.

## Verdicts

Each scenario gets two independent checks.

**Changed.** A metric moved from the baseline by more than its tolerance. The built-in tolerances are in
`tools/rivpilot/gate/compare.py`. A move in either direction counts: an improvement nobody intended is still
an unexplained change. A metric that exists for one build only (one braked, the other never did) counts as
moved.

**Out of bounds.** Limits the candidate has to meet whatever the baseline did:

| Kind | Limit |
|---|---|
| every kind | neither steering channel off for more than 0.1 s while wanted, inside the angle limit |
| `red_light`, `stop_sign` | braking begins while 2.5 m/s² still stops the vehicle; never more than 3 m/s² needed |
| `stopped_lead` | braking begins with at least 4 s to collision; never more than 3 m/s² needed to keep a 3 m gap |
| `sharp_turn` | neither channel off for more than 0.2 s |
| `crawl` | angle request rate at most 180 deg/s, at most 3 reversals |
| `green_light` | no braking request beyond 1 m/s² |

On the recording, for the build that made it: lane offset median at most 0.20 m and 95th percentile at most
0.40 m (`lane_keep`); wheel rate at most 180 deg/s and at most 3 reversals (`crawl`); the driver did not have
to brake and deceleration stayed within 3 m/s² (stops).

A limit the baseline misses as well is reported as **known** and does not fail the scenario, so the gate stays
usable while a known fault is open. `--strict` fails those too.

A metric that cannot be worked out for a scenario is shown as skipped. Skipped is not passed.

### Declaring a change

A build that means to change behaviour says so, and the gate then lists the change instead of failing on it:

```
--declare sharp_turn:assist_off_*  --declare '*:lead_range_diff_p95abs'
```

or a file given with `--declarations`:

```json
[{"kind": "sharp_turn", "metric": "torque_channel_*", "reason": "torque keeps steering past the angle limit"}]
```

Declarations clear the changed check only. They never clear a limit.

## The report

`report.md` has the verdict, counts per kind, the metrics that moved and in how many scenarios, one line per
scenario, and the numbers behind every failing scenario. For a scenario recorded by one of the two builds it
also shows how closely that build's replay reproduces its own recording, which is the measure of how far the
replay can be trusted there.

`report.json` holds every metric of every scenario. Everything that may differ between two identical runs
(times, durations) is under the `run` key; the rest is the same from run to run for the same inputs.

The report opens with a warning when the candidate changes code the gate does not replay.

## Limits

- **The model is not run.** Model outputs come from the recording, so a change to the model, to the code that
  feeds it or to how its outputs are post-processed is not tested. The report warns when the candidate touches
  that code. Running the model on recorded video is a later phase.
- **Open loop.** The vehicle in the recording does not react to the replayed build. A request that differs is
  visible; where the vehicle would have ended up because of it is not. Lane position, the steering rack's
  response and anything else that needs the loop closed are only known for the build that made the recording.
- **The rack's replies are the recording's.** If a build asks for torque where the recording steered by angle,
  the rack in the recording never confirms torque, and the car port reacts to that as it would to a rack that
  refuses. Read channel differences in such windows with that in mind.
- **Engagement comes from the recording.** `selfdrived` is not replayed, so changes to engagement, alerts and
  events are not tested.
- **Set speed.** `carState` comes from the recording, including the set speed, because the car port's
  set-speed logic depends on button presses from before the window.
- **Safety firmware is not modelled.** Frames the recording shows as refused are replayed as refused; whether
  the safety firmware would accept a different request is not checked.
- **Recordings from much older builds** replay through today's processes, but the further apart the builds,
  the less a difference says about either. Prefer recordings made by the baseline or a recent build.

## Tests

```
python tools/test_runner.py tools/rivpilot
```

The tests use synthetic signals and a stand-in replay worker. No recording is needed.
