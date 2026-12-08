# Lane-change archive replay

## Method and limits

Replay covers all **288 signal intervals across 28 archived routes / 790 segments**.
It feeds recorded carState samples and chronological model publications into the
production DesireHelper and LaneChangeOverride. Each route starts from reset;
state persists across its segments. Signals include side transitions, so the
288 rows are inventory intervals, not 288 independent re-arm opportunities.
Both signals must be off for one second before another opportunity exists.

There are **80 new starts versus 137 recorded legacy starts**. Six legacy signal
intervals contained repeated starts; **zero new intervals repeat**. All new starts
are inside a live signal with speed >=20 mph and clear target-side BSM and road
edge. There are **38 output pauses: 37 automatic recoveries and one reset at a
recorded disengagement**. No engagement action is needed for automatic recovery.

This is open-loop replay of recorded observations, not a simulation of the path
or EPS response under the changed controller. Later recorded disengagements and
model predictions are held as observed. Intent is independently labeled only for
the two highway examples and initial turn-lane example. Other rows say **unknown**:
their policy checks pass, but logs cannot establish the driver's mental intent.
Do not interpret 80 starts as 80 independently confirmed wanted maneuvers.

One archived segment has a truncated tail; complete messages are retained. One
route begins at segment 67. No claim is made about absent data. The table uses
anonymous route numbers, relative times and derived outcomes; no route hashes,
locations, identifying vehicle data or raw logs are published.

## Calibration and margins

| Check | Setting / evidence | Observed margin |
|---|---|---|
| Fresh directional nudge | >1.2 Nm, two consecutive 20 Hz samples (0.10 s accumulator) while signaled | First highway start at +0.079 s; start torque 1.79 Nm, 0.59 Nm above threshold |
| First turn-lane move | One start at +1.910 s after signal, when nudge arrives; 1.53 Nm | 0.33 Nm above threshold; no repeats through wait/turn |
| Second highway example | Edge clears +1.230 s; post-clearance torque peaks +0.44 Nm | 0.76 Nm below threshold: rejected, with no pre-clearance credit |
| Resting input | Pre-held torque cannot confirm; below-threshold and single-frame pulses cannot confirm | Amplitudes overlap; there is no claimed universal scalar separation |
| Counter-torque hand-back | >=1.0 Nm opposite committed direction | 2.84 Nm below recorded 3.84 Nm fault magnitude |
| Strong input in either direction | >=2.5 Nm | 1.34 Nm below fault, 0.35 Nm above genuine nudge peak 2.15 Nm |
| Re-arm | Both signals off >=1.0 s, then new signal and fresh nudge | Observed opposite gaps 0, 0.099, 0.500, 0.601 s cannot re-arm |
| Speed | Existing 20 mph floor retained | 35 mph tests pass; no 40 mph workaround |

The recorded fault involved +3.84 Nm during a left change, hence the additional
same-direction strong-input guard. Isolated fault-trace replay triggers at +2.54 Nm,
2.831 s before the recorded fault. This is timing evidence, not proof of a
counterfactual fault prevention. In the full replay the first turn-lane change
pauses earlier on -1.08 Nm and stays paused 25.221 s, covering the remainder of
that activation and the subsequent settling interval.

The approach-speed blocker is resolved by consuming the activation and requiring
a nudge in every Rivian legacy timer mode, not by raising the speed floor. The
initial signaled turn-lane move is allowed; its later turn cannot start another
change. Other approaches without qualifying fresh torque remain rejected.

Opposite activations within two seconds have durations 2.49–58.39 s; the archive
does not identify which were cancellation gestures. No flash-count classifier is
used. Direct switches and sub-second gaps fail the normal re-arm rule; a later
opposite activation still requires a fresh nudge and clear BSM/edge.

## Recovery plan bounds

Recovery requires desire none, model lane-change probability <0.02, signal off
>=1 s, driver torque <1 Nm and ten distinct valid 20 Hz plans. The path must be
within 0.35 m of the lane center for two seconds / at least 20 m, with lane width
2.6–4.5 m, inner-line confidence >=0.5 and the vehicle's 1.08 m edge margin intact.
The actuator command must match lane curvature within 0.3 m/s² lateral acceleration.

Across 549,088 ordinary >=50 mph model samples, median path error is 0.112 m
(90th percentile 0.378 m); across 12,729 recorded starting-state samples it is
1.481 m. The 0.35 m bound has 0.238 m margin above the ordinary median and is
1.131 m below the starting-state median. These distributions overlap: geometry
alone is insufficient. Ordinary >=50 mph command-error p90 is 0.246 m/s²;
20–50 mph p90 is 0.278 m/s². The 0.3 bound leaves respective margins of 0.054 and
0.022 m/s². Ten fresh publications add approximately 0.5 s persistence and may
accumulate while waiting for the one-second signal-off interval.

At 25 m/s a stale 0.004 m^-1 straight-road command creates 2.5 m/s² discrepancy,
2.2 m/s² above the recovery bound. Regression tests hold output disabled for this
case even with a centered position plan, then permit only a settled clean command.
Synthetic clean tap recovery occurs about one second after lamp expiry; a latched
signal stays paused through a two-minute turn/wait test. Uncertain geometry can
extend a pause indefinitely; no timeout bypasses it. Engagement remains enabled.

## Road-edge investigation

Target-side blocks during the two labeled highway intervals: **0/52** and
**24/52** model samples. Low-resolution night video at the second interval shows
a yellow left boundary/median and a dashed right boundary, supporting a real
left edge rather than a demonstrated false positive. At onset, edge confidence
0.513 exceeds 0.35, outer left lane probability 0.043 is below 0.2, and clearance
1.421 m is below 3.7 m. The detector is unchanged.

Across 549,218 ordinary >=50 mph samples (no signal, recorded helper off), left
block occurs in 95,076 (17.31%), right in 185,934 (33.85%), either in 279,902
(50.96%). These are block frequencies, **not false-positive rates**: medians and
shoulders are expected edges. Any separate detector change should first label
adjacent-lane availability from video and measure false blocks against that truth.

## All activations

Times are seconds after that row's signal onset. `none` means no start. The
context column lists observed rejection/wait contexts, not a single exclusive
cause. `fresh nudge/gates` includes no qualifying rise, consumed activation or
cancellation. Each row passes policy assertions (no repeats, no start outside the
signal or through BSM/edge). Intent `yes` is reserved for the labeled examples;
`edge reject` is the labeled second highway example's safe rejection.

| Route / interval | Side | Signal s | New start +s | Legacy starts +s | Pause +s / recovery +s | Context | Intent |
|---|---|---:|---|---|---|---|---|
| R01 / 1 | R | 4.299 | none | 0.219 | none | fresh nudge/gates | unknown |
| R01 / 2 | L | 5.100 | 4.470 | 0.114 | none | fresh nudge/gates | unknown |
| R01 / 3 | R | 3.390 | none | 0.109 | none | fresh nudge/gates | unknown |
| R01 / 4 | R | 2.600 | none | 0.110 | none | fresh nudge/gates | unknown |
| R01 / 5 | L | 4.400 | 0.464 | 0.110 | none | fresh nudge/gates | unknown |
| R01 / 6 | L | 5.200 | 0.564 | 0.113 | 1.450 / 7.719 | fresh nudge/gates, override pause | unknown |
| R01 / 7 | R | 4.299 | 0.216 | 0.166 | 0.810 / 6.970 | fresh nudge/gates, override pause | unknown |
| R01 / 8 | L | 5.191 | none | 0.106 | none | fresh nudge/gates, target road edge | unknown |
| R01 / 9 | R | 3.500 | 0.469 | 0.366 | 2.059 / 5.669 | fresh nudge/gates, override pause | unknown |
| R01 / 10 | L | 4.299 | none | 0.106 | none | fresh nudge/gates, target road edge | unknown |
| R01 / 11 | R | 7.700 | none | none | none | lateral inactive | unknown |
| R01 / 12 | R | 20.590 | none | none | none | lateral inactive | unknown |
| R01 / 13 | L | 8.600 | none | none | none | lateral inactive | unknown |
| R03 / 1 | L | 38.600 | none | none | none | lateral inactive | unknown |
| R03 / 2 | R | 18.891 | none | none | none | lateral inactive | unknown |
| R03 / 3 | L | 3.499 | none | none | none | lateral inactive | unknown |
| R03 / 4 | R | 2.601 | none | none | none | lateral inactive | unknown |
| R03 / 5 | R | 17.199 | none | none | none | lateral inactive | unknown |
| R03 / 6 | L | 58.390 | none | none | none | lateral inactive | unknown |
| R03 / 7 | L | 11.200 | none | none | none | lateral inactive | unknown |
| R03 / 8 | R | 23.299 | none | none | none | lateral inactive | unknown |
| R03 / 9 | L | 2.599 | none | none | none | lateral inactive | unknown |
| R03 / 10 | L | 5.100 | none | none | none | lateral inactive | unknown |
| R03 / 11 | L | 5.201 | none | none | none | lateral inactive | unknown |
| R03 / 12 | R | 11.203 | none | none | none | lateral inactive | unknown |
| R03 / 13 | R | 5.200 | none | none | none | lateral inactive | unknown |
| R03 / 14 | R | 6.000 | none | none | none | lateral inactive | unknown |
| R03 / 15 | L | 2.599 | none | none | none | lateral inactive | unknown |
| R03 / 16 | L | 6.102 | none | none | none | lateral inactive | unknown |
| R03 / 17 | L | 2.600 | none | none | none | lateral inactive | unknown |
| R03 / 18 | R | 2.601 | none | none | none | lateral inactive | unknown |
| R03 / 19 | L | 4.300 | none | none | none | lateral inactive | unknown |
| R03 / 20 | L | 4.300 | none | none | none | lateral inactive | unknown |
| R03 / 21 | R | 3.399 | none | none | none | lateral inactive | unknown |
| R03 / 22 | L | 6.000 | none | none | none | lateral inactive | unknown |
| R03 / 23 | R | 4.300 | none | none | none | lateral inactive | unknown |
| R03 / 24 | L | 3.510 | none | none | none | lateral inactive | unknown |
| R03 / 25 | R | 3.510 | none | none | none | lateral inactive | unknown |
| R03 / 26 | L | 4.300 | none | none | none | lateral inactive | unknown |
| R03 / 27 | R | 4.300 | none | none | none | lateral inactive | unknown |
| R03 / 28 | R | 6.899 | none | none | none | lateral inactive | unknown |
| R03 / 29 | L | 54.008 | none | none | none | lateral inactive | unknown |
| R04 / 1 | L | 3.401 | none | none | none | lateral inactive | unknown |
| R04 / 2 | L | 2.600 | none | none | none | lateral inactive | unknown |
| R04 / 3 | L | 4.399 | 0.063 | 0.115 | 0.068 / 6.716 | fresh nudge/gates, override pause | unknown |
| R04 / 4 | R | 7.700 | 2.173 | 1.968, 7.321 | none | fresh nudge/gates | unknown |
| R04 / 5 | L | 3.401 | none | 0.116 | none | fresh nudge/gates | unknown |
| R04 / 6 | R | 2.600 | 0.117 | 0.117 | 4.150 / 8.470 | fresh nudge/gates | unknown |
| R04 / 7 | L | 2.600 | 1.367 | 0.119 | none | fresh nudge/gates | unknown |
| R04 / 8 | R | 2.501 | none | 0.117 | none | fresh nudge/gates | unknown |
| R04 / 9 | L | 4.298 | none | 0.116 | none | fresh nudge/gates | unknown |
| R04 / 10 | R | 5.100 | 1.362 | 1.362 | 2.630 / 6.710 | fresh nudge/gates, override pause | unknown |
| R04 / 11 | L | 4.299 | 0.218 | 0.168 | none | fresh nudge/gates, target road edge | unknown |
| R04 / 12 | R | 3.500 | 0.169 | 0.169 | 1.850 / 5.470 | fresh nudge/gates, override pause | unknown |
| R04 / 13 | L | 5.200 | 0.919 | 0.919 | none | fresh nudge/gates | unknown |
| R04 / 14 | R | 4.311 | 0.521 | 0.421 | 5.400 / 7.421 | fresh nudge/gates | unknown |
| R04 / 15 | L | 3.400 | 1.265 | 0.112 | none | fresh nudge/gates | unknown |
| R04 / 16 | R | 4.300 | 0.668 | 0.613 | 3.810 / 7.720 | fresh nudge/gates, override pause | unknown |
| R04 / 17 | L | 5.200 | 1.260 | 1.260 | none | fresh nudge/gates | unknown |
| R04 / 18 | R | 4.400 | 0.109 | 0.109 | none | fresh nudge/gates | unknown |
| R04 / 19 | L | 3.500 | none | 0.114 | none | fresh nudge/gates | unknown |
| R04 / 20 | R | 2.600 | 1.111 | 1.060 | none | fresh nudge/gates | unknown |
| R04 / 21 | R | 4.299 | none | none | 0.238 / 5.320 | fresh nudge/gates, override pause | unknown |
| R04 / 22 | L | 2.599 | 1.409 | 0.113 | none | fresh nudge/gates | unknown |
| R04 / 23 | R | 4.300 | 0.155 | 0.107 | none | fresh nudge/gates | unknown |
| R04 / 24 | L | 4.300 | 1.560 | 0.105 | none | fresh nudge/gates, target road edge | unknown |
| R04 / 25 | R | 4.300 | none | none | none | lateral inactive | unknown |
| R04 / 26 | L | 3.401 | none | none | none | lateral inactive | unknown |
| R04 / 27 | R | 3.400 | none | none | none | lateral inactive | unknown |
| R04 / 28 | L | 4.300 | 0.061 | 0.112 | none | fresh nudge/gates, target road edge | unknown |
| R04 / 29 | R | 4.297 | 0.454 | 0.454 | 2.930 / 5.760 | fresh nudge/gates, override pause | unknown |
| R04 / 30 | L | 3.398 | 2.152 | 0.102 | none | fresh nudge/gates | unknown |
| R04 / 31 | R | 4.300 | 0.307 | 0.258 | 1.399 / 9.111 | fresh nudge/gates, override pause | unknown |
| R04 / 32 | L | 4.291 | 0.897 | 0.097 | none | fresh nudge/gates, target road edge | unknown |
| R04 / 33 | R | 4.299 | 0.599 | 0.548 | 2.630 / 6.160 | fresh nudge/gates, override pause | unknown |
| R04 / 34 | L | 5.100 | 1.596 | 0.095 | none | fresh nudge/gates | unknown |
| R04 / 35 | R | 4.299 | 0.149 | 0.099 | 2.378 / 6.211 | fresh nudge/gates, override pause | unknown |
| R04 / 36 | L | 3.500 | 0.348 | 0.397 | 1.490 / 13.859 | fresh nudge/gates, override pause | unknown |
| R04 / 37 | R | 3.500 | 0.700 | 0.100 | none | fresh nudge/gates | unknown |
| R04 / 38 | L | 4.302 | none | none | none | lateral inactive | unknown |
| R04 / 39 | R | 4.297 | none | none | none | lateral inactive | unknown |
| R04 / 40 | L | 3.400 | 0.287 | 0.137 | none | fresh nudge/gates | unknown |
| R04 / 41 | R | 3.501 | 0.140 | 0.190 | 2.229 / 5.851 | fresh nudge/gates, override pause | unknown |
| R04 / 42 | L | 5.200 | none | 0.082, 5.181 | none | fresh nudge/gates, target road edge | unknown |
| R04 / 43 | R | 4.300 | 0.179 | 0.179 | 1.619 / 6.340 | fresh nudge/gates, override pause | unknown |
| R04 / 44 | L | 5.100 | 0.383 | 0.083 | 3.549 / 6.990 | fresh nudge/gates, override pause | unknown |
| R04 / 45 | R | 4.299 | none | 0.333 | none | fresh nudge/gates | unknown |
| R04 / 46 | R | 18.000 | none | 0.080 | none | fresh nudge/gates, target road edge, below 20 mph | unknown |
| R04 / 47 | L | 12.901 | none | none | none | below 20 mph | unknown |
| R04 / 48 | L | 4.300 | none | none | none | below 20 mph | unknown |
| R04 / 49 | L | 2.599 | none | none | none | below 20 mph | unknown |
| R04 / 50 | R | 23.201 | none | none | none | lateral inactive | unknown |
| R10 / 1 | R | 8.601 | none | none | none | lateral inactive | unknown |
| R10 / 2 | L | 24.101 | none | none | none | below 20 mph, lateral inactive | unknown |
| R10 / 3 | L | 5.200 | 1.712 | 0.115 | none | fresh nudge/gates | unknown |
| R10 / 4 | R | 6.009 | none | 1.063 | none | fresh nudge/gates | unknown |
| R10 / 5 | L | 4.300 | 0.761 | 0.111 | none | fresh nudge/gates, target road edge | unknown |
| R10 / 6 | R | 4.300 | 0.154 | 0.100 | 1.500 / 8.960 | fresh nudge/gates, override pause | unknown |
| R10 / 7 | L | 6.010 | 1.409 | 0.111, 5.106 | 6.939 / 11.067 | fresh nudge/gates, target road edge | unknown |
| R10 / 8 | R | 4.300 | none | 0.110 | none | fresh nudge/gates | unknown |
| R10 / 9 | L | 4.299 | 1.304 | 0.104 | none | fresh nudge/gates | unknown |
| R10 / 10 | R | 4.300 | 0.159 | 0.159 | 0.950 / 7.358 | fresh nudge/gates, override pause | unknown |
| R10 / 11 | L | 3.500 | none | 0.106 | none | fresh nudge/gates, turn angle | unknown |
| R10 / 12 | L | 2.601 | none | 0.098 | none | fresh nudge/gates | unknown |
| R10 / 13 | L | 4.299 | none | 0.101 | none | fresh nudge/gates, target road edge | unknown |
| R10 / 14 | R | 5.101 | 1.248 | 1.201 | 2.060 / 7.050 | fresh nudge/gates, override pause | unknown |
| R10 / 15 | L | 3.510 | none | 0.102 | none | fresh nudge/gates, target road edge | unknown |
| R10 / 16 | R | 2.600 | none | none | none | lateral inactive | unknown |
| R10 / 17 | L | 2.599 | none | none | none | lateral inactive | unknown |
| R10 / 18 | R | 4.300 | none | none | none | lateral inactive | unknown |
| R10 / 19 | L | 3.400 | none | 0.397 | none | target blind spot, turn angle, fresh nudge/gates | unknown |
| R10 / 20 | R | 3.399 | none | 0.093 | none | fresh nudge/gates | unknown |
| R10 / 21 | R | 5.201 | 0.145 | 0.094, 5.194 | 2.981 / 10.950 | fresh nudge/gates, override pause | unknown |
| R10 / 22 | R | 12.900 | none | 0.093 | none | brake, target road edge, below 20 mph | unknown |
| R10 / 23 | R | 20.710 | 0.093 | 0.093 | 0.797 / 43.200 (disengaged) | fresh nudge/gates, override pause | unknown |
| R11 / 1 | L | 15.398 | none | none | none | lateral inactive | unknown |
| R11 / 2 | R | 2.600 | none | none | none | lateral inactive | unknown |
| R11 / 3 | R | 11.200 | none | none | none | lateral inactive | unknown |
| R11 / 4 | L | 2.603 | 1.422 | 1.071 | 1.932 / 7.123 | fresh nudge/gates, override pause | unknown |
| R11 / 5 | L | 4.289 | none | 0.110 | none | fresh nudge/gates, target road edge | unknown |
| R11 / 6 | R | 5.201 | none | 0.616 | none | fresh nudge/gates | unknown |
| R11 / 7 | L | 4.301 | 2.716 | 0.115 | none | fresh nudge/gates, target road edge | unknown |
| R11 / 8 | R | 3.498 | 0.264 | 0.264 | none | fresh nudge/gates | unknown |
| R11 / 9 | L | 4.301 | 1.511 | 0.461 | none | fresh nudge/gates, target road edge | unknown |
| R11 / 10 | R | 4.300 | 0.259 | 0.259 | 1.480 / 8.560 | fresh nudge/gates, override pause | unknown |
| R11 / 11 | L | 3.400 | 0.754 | 0.105 | none | fresh nudge/gates, target road edge | unknown |
| R11 / 12 | R | 4.301 | 0.203 | 0.203 | 1.541 / 6.260 | fresh nudge/gates, override pause | unknown |
| R11 / 13 | L | 4.300 | 0.157 | 0.157 | none | fresh nudge/gates, target road edge | unknown |
| R11 / 14 | R | 6.000 | 1.301 | 1.250 | none | fresh nudge/gates | unknown |
| R11 / 15 | L | 5.991 | 1.592 | 1.392 | none | fresh nudge/gates | unknown |
| R11 / 16 | R | 6.000 | 1.846 | 1.846 | none | fresh nudge/gates | unknown |
| R11 / 17 | L | 4.299 | 0.241 | 0.141 | none | fresh nudge/gates | unknown |
| R11 / 18 | R | 6.900 | 2.192 | 2.143 | none | fresh nudge/gates | unknown |
| R11 / 19 | L | 3.400 | 2.392 | 0.089 | none | fresh nudge/gates, target road edge | unknown |
| R11 / 20 | R | 6.000 | 1.994 | 1.994 | 3.020 / 7.650 | fresh nudge/gates, override pause | unknown |
| R11 / 21 | L | 3.500 | none | 0.344 | none | fresh nudge/gates | unknown |
| R11 / 22 | R | 6.100 | none | 1.939 | none | fresh nudge/gates | unknown |
| R11 / 23 | L | 5.100 | 1.989 | 1.989 | none | fresh nudge/gates | unknown |
| R11 / 24 | R | 4.299 | none | 0.648 | none | fresh nudge/gates | unknown |
| R11 / 25 | L | 5.199 | 0.139 | 0.186 | none | fresh nudge/gates, target road edge | unknown |
| R11 / 26 | R | 3.500 | 0.383 | 0.288 | 2.969 / 6.590 | fresh nudge/gates, override pause | unknown |
| R11 / 27 | L | 2.601 | none | 0.085 | none | fresh nudge/gates | unknown |
| R11 / 28 | R | 2.589 | 0.484 | 0.484 | 2.299 / 6.788 | fresh nudge/gates, override pause | unknown |
| R11 / 29 | R | 10.300 | none | none | none | fresh nudge/gates, turn angle, below 20 mph | unknown |
| R11 / 30 | L | 11.200 | 0.136 | 0.136 | 0.218 / 14.689 | fresh nudge/gates, override pause | unknown |
| R11 / 31 | L | 2.600 | none | 0.084 | none | fresh nudge/gates | unknown |
| R11 / 32 | L | 4.300 | 0.624 | 0.525 | none | fresh nudge/gates | unknown |
| R11 / 33 | L | 3.501 | 0.468 | 0.120 | 0.920 / 6.020 | fresh nudge/gates, override pause | unknown |
| R11 / 34 | R | 3.501 | none | 0.119 | none | fresh nudge/gates | unknown |
| R11 / 35 | R | 5.201 | 0.669 | 0.669 | 1.540 / 7.271 | fresh nudge/gates, override pause | unknown |
| R11 / 36 | L | 5.998 | 1.517 | 1.517 | none | fresh nudge/gates | unknown |
| R11 / 37 | L | 4.300 | none | 0.115 | none | fresh nudge/gates | unknown |
| R11 / 38 | L | 5.199 | none | 0.119 | none | fresh nudge/gates | unknown |
| R11 / 39 | R | 5.200 | 1.218 | 1.166 | 2.260 / 6.420 | fresh nudge/gates, override pause | unknown |
| R11 / 40 | R | 19.697 | none | none | none | lateral inactive | unknown |
| R11 / 41 | L | 12.902 | none | none | none | lateral inactive | unknown |
| R11 / 42 | R | 12.901 | none | none | none | lateral inactive | unknown |
| R12 / 1 | hazard | 1.099 | none | none | none | lateral inactive | unknown |
| R14 / 1 | L | 12.900 | none | none | none | lateral inactive | unknown |
| R14 / 2 | L | 14.500 | none | none | none | lateral inactive | unknown |
| R14 / 3 | L | 37.790 | none | none | none | lateral inactive | unknown |
| R14 / 4 | R | 11.200 | none | none | none | lateral inactive | unknown |
| R15 / 1 | L | 12.003 | none | none | none | lateral inactive | unknown |
| R15 / 2 | R | 19.800 | none | none | none | lateral inactive | unknown |
| R15 / 3 | L | 6.901 | none | none | none | lateral inactive | unknown |
| R15 / 4 | L | 44.601 | none | none | none | lateral inactive | unknown |
| R15 / 5 | R | 3.391 | none | none | none | lateral inactive | unknown |
| R15 / 6 | L | 3.498 | none | none | none | lateral inactive | unknown |
| R15 / 7 | L | 83.289 | 0.223 | 0.170 | 0.880 / 85.419 | fresh nudge/gates, override pause | unknown |
| R15 / 8 | R | 18.001 | none | none | none | lateral inactive | unknown |
| R15 / 9 | R | 16.400 | 0.427 | 0.124 | none | target road edge, fresh nudge/gates, lateral inactive | unknown |
| R15 / 10 | L | 7.798 | none | none | none | lateral inactive | unknown |
| R15 / 11 | L | 7.700 | none | none | none | lateral inactive | unknown |
| R15 / 12 | L | 4.300 | none | none | none | lateral inactive | unknown |
| R15 / 13 | L | 4.300 | 0.670 | 0.118 | none | fresh nudge/gates | unknown |
| R15 / 14 | L | 17.199 | none | 0.117 | none | fresh nudge/gates, brake, lateral inactive | unknown |
| R16 / 1 | L | 2.590 | none | none | none | lateral inactive | unknown |
| R16 / 2 | L | 40.401 | none | 0.118 | none | target road edge, lateral inactive | unknown |
| R16 / 3 | R | 7.700 | none | none | none | lateral inactive | unknown |
| R16 / 4 | L | 8.601 | none | none | none | lateral inactive | unknown |
| R16 / 5 | L | 16.300 | none | none | none | lateral inactive | unknown |
| R16 / 6 | R | 8.600 | none | none | none | lateral inactive | unknown |
| R16 / 7 | R | 12.000 | none | none | none | lateral inactive | unknown |
| R16 / 8 | L | 3.500 | none | none | none | lateral inactive | unknown |
| R16 / 9 | L | 2.600 | none | none | none | lateral inactive | unknown |
| R16 / 10 | L | 10.301 | none | none | none | lateral inactive | unknown |
| R16 / 11 | R | 9.400 | none | none | none | lateral inactive | unknown |
| R16 / 12 | R | 11.201 | none | none | none | lateral inactive | unknown |
| R16 / 13 | R | 21.501 | none | 0.560 | none | fresh nudge/gates, target road edge, lateral inactive | unknown |
| R16 / 14 | R | 12.101 | none | none | none | lateral inactive | unknown |
| R17 / 1 | L | 3.501 | none | none | none | lateral inactive | unknown |
| R17 / 2 | L | 9.509 | none | none | none | lateral inactive | unknown |
| R17 / 3 | R | 16.300 | none | none | none | lateral inactive | unknown |
| R17 / 4 | L | 2.600 | none | none | none | lateral inactive | unknown |
| R17 / 5 | L | 4.300 | none | none | none | lateral inactive | unknown |
| R17 / 6 | R | 4.300 | none | none | none | lateral inactive | unknown |
| R17 / 7 | L | 2.601 | none | none | none | lateral inactive | unknown |
| R17 / 8 | R | 5.100 | none | none | none | lateral inactive | unknown |
| R17 / 9 | L | 4.300 | none | 0.095 | none | fresh nudge/gates | unknown |
| R17 / 10 | R | 3.500 | none | none | none | lateral inactive | unknown |
| R17 / 11 | R | 23.201 | none | none | none | lateral inactive | unknown |
| R17 / 12 | L | 18.011 | none | none | none | lateral inactive | unknown |
| R17 / 13 | R | 6.110 | none | none | none | lateral inactive | unknown |
| R18 / 1 | L | 12.000 | none | none | none | lateral inactive | unknown |
| R18 / 2 | L | 18.901 | none | none | none | lateral inactive | unknown |
| R18 / 3 | R | 7.700 | none | none | none | fresh nudge/gates, below 20 mph | unknown |
| R18 / 4 | R | 14.600 | none | none | none | below 20 mph | unknown |
| R18 / 5 | R | 5.999 | none | none | none | below 20 mph, lateral inactive | unknown |
| R18 / 6 | R | 14.600 | none | none | none | below 20 mph | unknown |
| R18 / 7 | R | 24.903 | 0.248 | 0.099 | none | fresh nudge/gates, lateral inactive | unknown |
| R18 / 8 | L | 8.699 | none | none | none | lateral inactive | unknown |
| R18 / 9 | R | 12.000 | none | none | none | lateral inactive | unknown |
| R19 / 1 | L | 17.200 | none | none | none | lateral inactive | unknown |
| R19 / 2 | R | 18.100 | none | none | none | lateral inactive | unknown |
| R19 / 3 | L | 5.101 | none | none | none | lateral inactive | unknown |
| R20 / 1 | L | 4.298 | none | 0.122 | none | fresh nudge/gates | unknown |
| R20 / 2 | R | 5.190 | 1.270 | 1.219 | none | fresh nudge/gates | unknown |
| R20 / 3 | R | 3.400 | none | 0.078 | none | fresh nudge/gates, lateral inactive | unknown |
| R20 / 4 | L | 31.812 | none | none | none | lateral inactive | unknown |
| R20 / 5 | R | 4.310 | none | none | none | lateral inactive | unknown |
| R20 / 6 | R | 14.601 | none | none | none | lateral inactive | unknown |
| R22 / 1 | L | 18.900 | none | none | none | lateral inactive | unknown |
| R22 / 2 | L | 27.400 | none | none | none | lateral inactive | unknown |
| R22 / 3 | R | 16.301 | none | none | none | lateral inactive | unknown |
| R22 / 4 | L | 2.602 | none | none | none | lateral inactive | unknown |
| R22 / 5 | L | 2.600 | none | none | none | lateral inactive | unknown |
| R22 / 6 | L | 2.600 | none | none | none | lateral inactive | unknown |
| R22 / 7 | R | 4.301 | 0.061 | 0.111 | 1.414 / 8.673 | fresh nudge/gates, override pause | unknown |
| R22 / 8 | R | 4.301 | none | 1.109 | none | target blind spot, fresh nudge/gates | unknown |
| R22 / 9 | R | 2.590 | 1.948 | 0.098 | none | fresh nudge/gates | unknown |
| R22 / 10 | L | 21.498 | none | none | none | lateral inactive | unknown |
| R22 / 11 | R | 13.800 | none | 0.107 | none | fresh nudge/gates, brake, target road edge, below 20 mph, turn angle | unknown |
| R22 / 12 | L | 10.298 | none | none | none | fresh nudge/gates, turn angle, below 20 mph | unknown |
| R22 / 13 | R | 10.299 | none | none | none | lateral inactive | unknown |
| R22 / 14 | L | 3.500 | none | none | none | lateral inactive | unknown |
| R22 / 15 | L | 6.000 | none | 0.104 | none | fresh nudge/gates | unknown |
| R22 / 16 | R | 6.000 | 0.051 | 0.102 | 1.000 / 8.560 | fresh nudge/gates, override pause | unknown |
| R22 / 17 | R | 21.502 | none | none | none | lateral inactive | unknown |
| R22 / 18 | L | 2.501 | none | none | none | lateral inactive | unknown |
| R22 / 19 | L | 14.600 | none | none | none | lateral inactive | unknown |
| R22 / 20 | R | 8.599 | none | none | none | lateral inactive | unknown |
| R23 / 1 | L | 9.500 | none | none | none | lateral inactive | unknown |
| R23 / 2 | L | 31.700 | none | none | none | lateral inactive | unknown |
| R23 / 3 | R | 6.000 | none | none | none | lateral inactive | unknown |
| R24 / 1 | R | 6.100 | none | none | none | lateral inactive | unknown |
| R24 / 2 | L | 17.999 | none | none | none | lateral inactive | unknown |
| R24 / 3 | R | 7.699 | none | none | none | lateral inactive | unknown |
| R24 / 4 | L | 11.202 | none | none | none | lateral inactive | unknown |
| R25 / 1 | L | 12.000 | none | none | none | lateral inactive | unknown |
| R25 / 2 | R | 13.700 | none | none | none | lateral inactive | unknown |
| R25 / 3 | R | 13.800 | none | none | none | lateral inactive | unknown |
| R25 / 4 | L | 6.801 | none | none | none | lateral inactive | unknown |
| R25 / 5 | L | 29.189 | 1.910 | 1.910, 8.210, 15.610, 23.460 | 6.149 / 31.370 | target road edge, fresh nudge/gates, override pause, lateral inactive | yes; first only |
| R25 / 6 | L | 28.301 | none | 0.112 | none | fresh nudge/gates, turn angle, lateral inactive | unknown |
| R25 / 7 | R | 13.004 | none | none | none | lateral inactive | unknown |
| R25 / 8 | L | 12.001 | none | none | none | lateral inactive | unknown |
| R26 / 1 | L | 7.799 | none | none | none | lateral inactive | unknown |
| R26 / 2 | R | 8.600 | none | none | none | lateral inactive | unknown |
| R26 / 3 | L | 2.601 | none | none | none | lateral inactive, fresh nudge/gates | unknown |
| R26 / 4 | R | 18.800 | none | 0.178 | none | fresh nudge/gates, turn angle, target road edge | unknown |
| R26 / 5 | L | 12.100 | none | 5.178 | none | fresh nudge/gates, turn angle | unknown |
| R26 / 6 | L | 2.598 | 0.079 | 0.079 | none | fresh nudge/gates | yes |
| R26 / 7 | L | 2.601 | none | 0.080 | none | target road edge, fresh nudge/gates | edge reject |
| R26 / 8 | L | 70.300 | none | none | none | below 20 mph, turn angle, fresh nudge/gates | unknown |
| R26 / 9 | L | 15.497 | none | 0.078, 6.778 | none | fresh nudge/gates, turn angle, brake, target road edge, below 20 mph | unknown |
| R26 / 10 | R | 7.699 | none | none | none | target road edge, below 20 mph | unknown |
| R26 / 11 | L | 11.199 | none | none | none | below 20 mph, lateral inactive | unknown |
| R27 / 1 | L | 2.599 | none | none | none | lateral inactive | unknown |
| R27 / 2 | R | 2.601 | none | none | none | lateral inactive | unknown |
| R27 / 3 | L | 2.494 | none | none | none | lateral inactive | unknown |
| R27 / 4 | R | 2.599 | none | none | none | lateral inactive | unknown |
| R27 / 5 | L | 5.200 | none | none | none | lateral inactive | unknown |
| R27 / 6 | R | 4.309 | none | none | none | lateral inactive | unknown |
| R27 / 7 | L | 4.291 | none | none | none | lateral inactive | unknown |
| R27 / 8 | R | 4.300 | none | none | none | lateral inactive | unknown |
| R28 / 1 | L | 9.401 | none | none | none | lateral inactive | unknown |
| R28 / 2 | R | 5.199 | none | none | none | lateral inactive | unknown |
| R28 / 3 | R | 12.100 | none | none | none | below 20 mph | unknown |
| R28 / 4 | R | 15.499 | none | 0.157 | none | target road edge, fresh nudge/gates, turn angle, below 20 mph | unknown |
| R28 / 5 | L | 4.299 | none | 0.107 | none | fresh nudge/gates | unknown |
| R28 / 6 | R | 17.199 | none | none | none | lateral inactive | unknown |
| R28 / 7 | L | 5.100 | none | 2.958 | none | lateral inactive, fresh nudge/gates | unknown |
| R28 / 8 | R | 2.603 | none | 0.910 | none | fresh nudge/gates | unknown |
| R28 / 9 | R | 22.302 | none | none | none | target road edge, below 20 mph | unknown |
| R28 / 10 | R | 12.904 | none | none | none | target road edge, below 20 mph | unknown |
| R28 / 11 | L | 4.299 | none | none | none | below 20 mph | unknown |
| R28 / 12 | L | 4.300 | none | none | none | below 20 mph | unknown |
| R28 / 13 | R | 7.710 | none | none | none | lateral inactive | unknown |

Routes without signal intervals: R02, R05, R06, R07, R08, R09, R13, R21.
