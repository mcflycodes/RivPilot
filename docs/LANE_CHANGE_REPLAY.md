# Lane-change archive replay

All counts and table rows below are generated from replay JSON, including a
comparison with cfc19ca4e and a debounce-only ablation of that guard.

## Results

- **288 signal intervals, 28 routes, 790 archived segments.**
- **80 starts**, versus 137 recorded legacy starts.
- **0 repeated starts**, versus 6 legacy intervals with repeats.
- cfc19ca4e produced **38 output pauses**. Five-sample opposing debounce
  alone leaves **33**. The complete fix leaves
  **32**, in 32 of the original 38 affected activations;
  6 original affected activations no longer pause. Start times of retained
  pauses can move later: a short spike no longer counts as sustained opposition.
- Final output pauses: **31 automatic recoveries**;
  **1 retained after a recorded disengagement** without another
  qualifying recovery before archive end. Disengagement no longer erases protection.
- **27 additional pending-plan guards** arise while already disengaged and
  never cut enabled output in this archive. They are distinct from output pauses;
  19 settle while disabled and 8 remain unsettled at archive end.
- **14 output pauses reach the take-control escalation** while enabled.

Factory BSM is populated by carstate_ext from the xnor harness forward
BSM_BlindSpotIndicator_Fwd (0x1350, bus 1). Values 1 (object detected) and 2
(active warning) both block the target side. Starts cannot bypass an occupied
flag; a target-side flag during a pending change immediately pauses lateral output.
Decoder/start/continuation tests cover both sides and both values (also nonzero 3).
The **1.2 Nm nudge threshold is provisional pending a labeled drive**.

## Method and limits

Replay steps the real DesireHelper at recorded model publications and the real
LaneChangeOverride at carState cadence, preserving state across segments. It uses
recorded enable/active state, road-edge signals, model geometry and commands.
For final BSM freshness replay, raw bus-1 CAN is fed through the proposed 20 Hz
BSM parser requirement; its validity is combined with recorded carState.canValid.
Missing/stale data blocks starts and recovery, and pauses a pending change.
The debounce-only ablation retains the old guard's other behavior and replaces
opposing single-sample triggers with five consecutive samples (including large
opposing torque); its 33 pauses isolate that effect from the complete fix's 32.

All new starts occur during a signal, above the 20 mph floor and outside the
recorded target road-edge block or occupied target BSM field. Opposite transitions are inventory intervals,
not automatically new re-arm opportunities: both signals must be off for one second.

This is open-loop replay, not a counterfactual vehicle/EPS simulation. Future
recorded model predictions and disengagements remain observations. Independent
intent labels cover only the specified highway and initial turn-lane examples;
unknown intent is reported as unknown, not inferred from a passing policy check.
One segment has a truncated tail; complete messages are retained. One route starts
at segment 67. No claims cover absent data. Public tables use anonymous route IDs
and derived timings, without raw logs, route hashes, video or locations.

## Calibration, recovery and incident results

| Case / check | Evidence |
|---|---|
| First highway nudge | Starts +0.078718 s after signal; 1.79 Nm, 0.59 Nm above provisional threshold |
| Second highway nudge | Rejected: edge clears +1.230 s, post-clearance peak +0.44 Nm is 0.76 Nm below threshold |
| Initial turn-lane move | One start +1.910024 s, 1.53 Nm; no repeat; debounced pause lasts 25.180858 s |
| Firm initiating nudges | Real helper + guard tests at 2.0/2.5/3.0/4.0 Nm, both directions, start without self-canceling |
| Same-direction takeover | >=2.5 Nm only after directional torque <1.2 Nm for 30 consecutive 100 Hz samples after start |
| Opposing hand-back | >=1.0 Nm for five consecutive 100 Hz samples, armed from the start; interrupted spikes reset |
| Fault magnitude comparison | 2.5 Nm is 1.34 Nm below recorded 3.84 Nm; this amplitude margin applies only after release-to-arm, not during the initiating nudge |
| Incident fixtures | c3_4: four legacy starts -> one initial move; c9: one -> zero; d6_7: two -> zero; d10: two -> zero |
| Speed / re-arm | 20 mph floor; 35 mph supported; one attempt per activation and >=1 s both-signals-off to re-arm |

Recovery needs desire none, lane-change probability <0.02, torque magnitude <1 Nm,
both signals off >=1 s, and ten distinct fresh plans. Path-to-lane-center error
must stay <=0.35 m over two seconds / at least 20 m, with lane confidence >=0.5,
width 2.6–4.5 m and the 1.08 m vehicle margin intact. Command/lane curvature
acceleration discrepancy must be <=0.3 m/s². At 25 m/s a stale 0.004 m^-1 command
has a 2.5 m/s² discrepancy and cannot resume, even with a centered position plan.

Archive ordinary >=50 mph median path error is 0.112 m, versus 1.481 m in recorded
starting states. Ordinary command-error p90 is 0.246 m/s² at >=50 mph and 0.278 at
20–50 mph. These overlapping distributions support conservative combined gates,
not a guarantee of intent classification. Resting torque and nudges also overlap;
fresh rise, signal timing and duration matter. The nudge threshold remains provisional.

A clean synthetic tap recovers about one second after lamp expiry. A latched signal
stays paused through the turn. The distinct laneChangePaused warning says “Lane
change paused / Steer manually”; after 3 s both-signals-off without recovery it
uses the existing “TAKE CONTROL IMMEDIATELY” style and sound. Both events are
warning-only. Re-engagement cannot bypass a pending pulse or an unsettled plan.

Road-edge detection is unchanged. The two highway intervals contain 0/52 and
24/52 target-blocked model samples. Night video at the second supports a real left
median/edge. Ordinary highway block frequencies are left 17.31%, right 33.85%,
either 50.96% across 549,218 samples; these are not false-positive rates. A separate
investigation would need labeled adjacent-lane availability before changing it.

See [behavior and non-Rivian changes](LANE_CHANGE.md): main had no 0.30 s hold;
this PR introduces that hold and shared one-shot/road-edge changes for other brands.

## BSM freshness and known limitation

Final raw-CAN replay checks 4,671,812 carState samples: 4 BSM-parser
invalid samples, 0 signal/model samples classified as CAN-unavailable, and
27 target-side occupied-BSM model samples. Missing/stale fault injection is
covered by tests, rather than inferred from healthy archive traffic.

The small parser seam explicitly requires the existing forward message at 20 Hz
when LONGITUDINAL_HARNESS_UPGRADE is configured. No decoder or parser engine is
replaced. Existing carState.canValid propagates timing failure: missing at startup
fails closed; stale data uses ten missing periods (0.5 s) plus five invalid checks
(about 0.05 s). The driver sees “Lane change blocked / CAN/BSM data unavailable”.
The aggregate validity may also indicate other CAN faults. A true target-side BSM
field pauses continuation immediately, independent of the torque debounce.

Rivian checksum/counter handling is registered for primary-actuator CAN, not
park-assist CAN, in opendbc/can/dbc.py. This PR leaves that gap unchanged. Timing
validity does not prove data integrity, sensor accuracy, or availability without
the configured harness. See the behavior document for those limits.

## All activations

Times are seconds after the row's signal onset. Output pauses start while enabled;
disabled guards retain protection while already disengaged. “unsettled” means no
qualifying recovery before archive end, not necessarily continuous enabled output.
Every row passes policy checks; only explicitly labeled intent is marked “yes”.

| Route / interval | Side | Signal s | New start +s | Legacy starts +s | Output pause +s / recovery +s | Disabled guards | Escalated | Intent |
|---|---|---:|---|---|---|---:|---|---|
| R01 / 1 | R | 4.299 | none | 0.219 | none | 0 | no | unknown |
| R01 / 2 | L | 5.100 | 4.470 | 0.114 | none | 0 | no | unknown |
| R01 / 3 | R | 3.390 | none | 0.109 | none | 0 | no | unknown |
| R01 / 4 | R | 2.600 | none | 0.110 | none | 0 | no | unknown |
| R01 / 5 | L | 4.400 | 0.464 | 0.110 | none | 0 | no | unknown |
| R01 / 6 | L | 5.200 | 0.564 | 0.113 | 1.492 / 7.719 | 0 | no | unknown |
| R01 / 7 | R | 4.299 | 0.216 | 0.166 | 0.849 / 6.970 | 0 | no | unknown |
| R01 / 8 | L | 5.191 | none | 0.106 | none | 0 | no | unknown |
| R01 / 9 | R | 3.500 | 0.469 | 0.366 | 2.100 / 5.669 | 0 | no | unknown |
| R01 / 10 | L | 4.299 | none | 0.106 | none | 0 | no | unknown |
| R01 / 11 | R | 7.700 | none | none | none | 0 | no | unknown |
| R01 / 12 | R | 20.590 | none | none | none | 1 | no | unknown |
| R01 / 13 | L | 8.600 | none | none | none | 0 | no | unknown |
| R03 / 1 | L | 38.600 | none | none | none | 0 | no | unknown |
| R03 / 2 | R | 18.891 | none | none | none | 0 | no | unknown |
| R03 / 3 | L | 3.499 | none | none | none | 0 | no | unknown |
| R03 / 4 | R | 2.601 | none | none | none | 0 | no | unknown |
| R03 / 5 | R | 17.199 | none | none | none | 0 | no | unknown |
| R03 / 6 | L | 58.390 | none | none | none | 1 | no | unknown |
| R03 / 7 | L | 11.200 | none | none | none | 0 | no | unknown |
| R03 / 8 | R | 23.299 | none | none | none | 0 | no | unknown |
| R03 / 9 | L | 2.599 | none | none | none | 0 | no | unknown |
| R03 / 10 | L | 5.100 | none | none | none | 0 | no | unknown |
| R03 / 11 | L | 5.201 | none | none | none | 0 | no | unknown |
| R03 / 12 | R | 11.203 | none | none | none | 0 | no | unknown |
| R03 / 13 | R | 5.200 | none | none | none | 0 | no | unknown |
| R03 / 14 | R | 6.000 | none | none | none | 0 | no | unknown |
| R03 / 15 | L | 2.599 | none | none | none | 0 | no | unknown |
| R03 / 16 | L | 6.102 | none | none | none | 0 | no | unknown |
| R03 / 17 | L | 2.600 | none | none | none | 0 | no | unknown |
| R03 / 18 | R | 2.601 | none | none | none | 0 | no | unknown |
| R03 / 19 | L | 4.300 | none | none | none | 0 | no | unknown |
| R03 / 20 | L | 4.300 | none | none | none | 0 | no | unknown |
| R03 / 21 | R | 3.399 | none | none | none | 0 | no | unknown |
| R03 / 22 | L | 6.000 | none | none | none | 0 | no | unknown |
| R03 / 23 | R | 4.300 | none | none | none | 0 | no | unknown |
| R03 / 24 | L | 3.510 | none | none | none | 0 | no | unknown |
| R03 / 25 | R | 3.510 | none | none | none | 0 | no | unknown |
| R03 / 26 | L | 4.300 | none | none | none | 0 | no | unknown |
| R03 / 27 | R | 4.300 | none | none | none | 0 | no | unknown |
| R03 / 28 | R | 6.899 | none | none | none | 0 | no | unknown |
| R03 / 29 | L | 54.008 | none | none | none | 0 | no | unknown |
| R04 / 1 | L | 3.401 | none | none | none | 0 | no | unknown |
| R04 / 2 | L | 2.600 | none | none | none | 0 | no | unknown |
| R04 / 3 | L | 4.399 | 0.063 | 0.115 | none | 0 | no | unknown |
| R04 / 4 | R | 7.700 | 2.173 | 1.968, 7.321 | none | 0 | no | unknown |
| R04 / 5 | L | 3.401 | none | 0.116 | none | 0 | no | unknown |
| R04 / 6 | R | 2.600 | 0.117 | 0.117 | 4.601 / 8.470 | 0 | yes | unknown |
| R04 / 7 | L | 2.600 | 1.367 | 0.119 | none | 0 | no | unknown |
| R04 / 8 | R | 2.501 | none | 0.117 | none | 0 | no | unknown |
| R04 / 9 | L | 4.298 | none | 0.116 | none | 0 | no | unknown |
| R04 / 10 | R | 5.100 | 1.362 | 1.362 | none | 0 | no | unknown |
| R04 / 11 | L | 4.299 | 0.218 | 0.168 | none | 0 | no | unknown |
| R04 / 12 | R | 3.500 | 0.169 | 0.169 | none | 0 | no | unknown |
| R04 / 13 | L | 5.200 | 0.919 | 0.919 | none | 0 | no | unknown |
| R04 / 14 | R | 4.311 | 0.521 | 0.421 | 5.439 / 7.421 | 0 | yes | unknown |
| R04 / 15 | L | 3.400 | 1.265 | 0.112 | none | 0 | no | unknown |
| R04 / 16 | R | 4.300 | 0.668 | 0.613 | none | 0 | no | unknown |
| R04 / 17 | L | 5.200 | 1.260 | 1.260 | none | 0 | no | unknown |
| R04 / 18 | R | 4.400 | 0.109 | 0.109 | none | 0 | no | unknown |
| R04 / 19 | L | 3.500 | none | 0.114 | none | 0 | no | unknown |
| R04 / 20 | R | 2.600 | 1.111 | 1.060 | none | 0 | no | unknown |
| R04 / 21 | R | 4.299 | none | none | 0.419 / 5.320 | 0 | no | unknown |
| R04 / 22 | L | 2.599 | 1.409 | 0.113 | none | 0 | no | unknown |
| R04 / 23 | R | 4.300 | 0.155 | 0.107 | none | 0 | no | unknown |
| R04 / 24 | L | 4.300 | 1.560 | 0.105 | none | 0 | no | unknown |
| R04 / 25 | R | 4.300 | none | none | none | 0 | no | unknown |
| R04 / 26 | L | 3.401 | none | none | none | 0 | no | unknown |
| R04 / 27 | R | 3.400 | none | none | none | 0 | no | unknown |
| R04 / 28 | L | 4.300 | 0.061 | 0.112 | none | 0 | no | unknown |
| R04 / 29 | R | 4.297 | 0.454 | 0.454 | 4.681 / 5.760 | 0 | no | unknown |
| R04 / 30 | L | 3.398 | 2.152 | 0.102 | none | 0 | no | unknown |
| R04 / 31 | R | 4.300 | 0.307 | 0.258 | 1.441 / 9.111 | 0 | yes | unknown |
| R04 / 32 | L | 4.291 | 0.897 | 0.097 | none | 0 | no | unknown |
| R04 / 33 | R | 4.299 | 0.599 | 0.548 | 2.767 / 6.160 | 0 | no | unknown |
| R04 / 34 | L | 5.100 | 1.596 | 0.095 | none | 0 | no | unknown |
| R04 / 35 | R | 4.299 | 0.149 | 0.099 | 2.479 / 6.211 | 0 | no | unknown |
| R04 / 36 | L | 3.500 | 0.348 | 0.397 | 8.038 / 13.859 | 0 | yes | unknown |
| R04 / 37 | R | 3.500 | 0.700 | 0.100 | none | 0 | no | unknown |
| R04 / 38 | L | 4.302 | none | none | none | 0 | no | unknown |
| R04 / 39 | R | 4.297 | none | none | none | 0 | no | unknown |
| R04 / 40 | L | 3.400 | 0.287 | 0.137 | none | 0 | no | unknown |
| R04 / 41 | R | 3.501 | 0.140 | 0.190 | 2.340 / 5.851 | 0 | no | unknown |
| R04 / 42 | L | 5.200 | none | 0.082, 5.181 | none | 0 | no | unknown |
| R04 / 43 | R | 4.300 | 0.179 | 0.179 | 1.879 / 6.340 | 0 | no | unknown |
| R04 / 44 | L | 5.100 | 0.383 | 0.083 | 3.590 / 6.990 | 0 | no | unknown |
| R04 / 45 | R | 4.299 | none | 0.333 | none | 0 | no | unknown |
| R04 / 46 | R | 18.000 | none | 0.080 | none | 0 | no | unknown |
| R04 / 47 | L | 12.901 | none | none | none | 0 | no | unknown |
| R04 / 48 | L | 4.300 | none | none | none | 0 | no | unknown |
| R04 / 49 | L | 2.599 | none | none | none | 0 | no | unknown |
| R04 / 50 | R | 23.201 | none | none | none | 0 | no | unknown |
| R10 / 1 | R | 8.601 | none | none | none | 0 | no | unknown |
| R10 / 2 | L | 24.101 | none | none | none | 0 | no | unknown |
| R10 / 3 | L | 5.200 | 1.712 | 0.115 | none | 0 | no | unknown |
| R10 / 4 | R | 6.009 | none | 1.063 | none | 0 | no | unknown |
| R10 / 5 | L | 4.300 | 0.761 | 0.111 | none | 0 | no | unknown |
| R10 / 6 | R | 4.300 | 0.154 | 0.100 | 1.541 / 8.960 | 0 | yes | unknown |
| R10 / 7 | L | 6.010 | 1.409 | 0.111, 5.106 | 7.759 / 11.067 | 0 | yes | unknown |
| R10 / 8 | R | 4.300 | none | 0.110 | none | 0 | no | unknown |
| R10 / 9 | L | 4.299 | 1.304 | 0.104 | none | 0 | no | unknown |
| R10 / 10 | R | 4.300 | 0.159 | 0.159 | 1.339 / 7.358 | 0 | yes | unknown |
| R10 / 11 | L | 3.500 | none | 0.106 | none | 0 | no | unknown |
| R10 / 12 | L | 2.601 | none | 0.098 | none | 0 | no | unknown |
| R10 / 13 | L | 4.299 | none | 0.101 | none | 0 | no | unknown |
| R10 / 14 | R | 5.101 | 1.248 | 1.201 | 5.480 / 7.050 | 0 | no | unknown |
| R10 / 15 | L | 3.510 | none | 0.102 | none | 0 | no | unknown |
| R10 / 16 | R | 2.600 | none | none | none | 0 | no | unknown |
| R10 / 17 | L | 2.599 | none | none | none | 0 | no | unknown |
| R10 / 18 | R | 4.300 | none | none | none | 0 | no | unknown |
| R10 / 19 | L | 3.400 | none | 0.397 | none | 0 | no | unknown |
| R10 / 20 | R | 3.399 | none | 0.093 | none | 0 | no | unknown |
| R10 / 21 | R | 5.201 | 0.145 | 0.094, 5.194 | 3.020 / 10.950 | 0 | yes | unknown |
| R10 / 22 | R | 12.900 | none | 0.093 | none | 0 | no | unknown |
| R10 / 23 | R | 20.710 | 0.093 | 0.093 | 0.840 / unsettled | 0 | yes | unknown |
| R11 / 1 | L | 15.398 | none | none | none | 0 | no | unknown |
| R11 / 2 | R | 2.600 | none | none | none | 1 | no | unknown |
| R11 / 3 | R | 11.200 | none | none | none | 0 | no | unknown |
| R11 / 4 | L | 2.603 | 1.422 | 1.071 | 2.151 / 7.123 | 0 | yes | unknown |
| R11 / 5 | L | 4.289 | none | 0.110 | none | 0 | no | unknown |
| R11 / 6 | R | 5.201 | none | 0.616 | none | 0 | no | unknown |
| R11 / 7 | L | 4.301 | 2.716 | 0.115 | none | 0 | no | unknown |
| R11 / 8 | R | 3.498 | 0.264 | 0.264 | none | 0 | no | unknown |
| R11 / 9 | L | 4.301 | 1.511 | 0.461 | none | 0 | no | unknown |
| R11 / 10 | R | 4.300 | 0.259 | 0.259 | 1.949 / 8.560 | 0 | yes | unknown |
| R11 / 11 | L | 3.400 | 0.754 | 0.105 | none | 0 | no | unknown |
| R11 / 12 | R | 4.301 | 0.203 | 0.203 | 1.580 / 6.260 | 0 | no | unknown |
| R11 / 13 | L | 4.300 | 0.157 | 0.157 | none | 0 | no | unknown |
| R11 / 14 | R | 6.000 | 1.301 | 1.250 | none | 0 | no | unknown |
| R11 / 15 | L | 5.991 | 1.592 | 1.392 | none | 0 | no | unknown |
| R11 / 16 | R | 6.000 | 1.846 | 1.846 | none | 0 | no | unknown |
| R11 / 17 | L | 4.299 | 0.241 | 0.141 | none | 0 | no | unknown |
| R11 / 18 | R | 6.900 | 2.192 | 2.143 | none | 0 | no | unknown |
| R11 / 19 | L | 3.400 | 2.392 | 0.089 | none | 0 | no | unknown |
| R11 / 20 | R | 6.000 | 1.994 | 1.994 | 3.060 / 7.650 | 0 | no | unknown |
| R11 / 21 | L | 3.500 | none | 0.344 | none | 0 | no | unknown |
| R11 / 22 | R | 6.100 | none | 1.939 | none | 0 | no | unknown |
| R11 / 23 | L | 5.100 | 1.989 | 1.989 | none | 0 | no | unknown |
| R11 / 24 | R | 4.299 | none | 0.648 | none | 0 | no | unknown |
| R11 / 25 | L | 5.199 | 0.139 | 0.186 | none | 0 | no | unknown |
| R11 / 26 | R | 3.500 | 0.383 | 0.288 | none | 0 | no | unknown |
| R11 / 27 | L | 2.601 | none | 0.085 | none | 0 | no | unknown |
| R11 / 28 | R | 2.589 | 0.484 | 0.484 | 2.450 / 6.788 | 0 | yes | unknown |
| R11 / 29 | R | 10.300 | none | none | none | 0 | no | unknown |
| R11 / 30 | L | 11.200 | 0.136 | 0.136 | 0.800 / 14.689 | 0 | yes | unknown |
| R11 / 31 | L | 2.600 | none | 0.084 | none | 0 | no | unknown |
| R11 / 32 | L | 4.300 | 0.624 | 0.525 | none | 0 | no | unknown |
| R11 / 33 | L | 3.501 | 0.468 | 0.120 | 1.301 / 6.020 | 0 | no | unknown |
| R11 / 34 | R | 3.501 | none | 0.119 | none | 0 | no | unknown |
| R11 / 35 | R | 5.201 | 0.669 | 0.669 | 1.761 / 7.271 | 0 | no | unknown |
| R11 / 36 | L | 5.998 | 1.517 | 1.517 | none | 0 | no | unknown |
| R11 / 37 | L | 4.300 | none | 0.115 | none | 0 | no | unknown |
| R11 / 38 | L | 5.199 | none | 0.119 | none | 0 | no | unknown |
| R11 / 39 | R | 5.200 | 1.218 | 1.166 | none | 0 | no | unknown |
| R11 / 40 | R | 19.697 | none | none | none | 1 | no | unknown |
| R11 / 41 | L | 12.902 | none | none | none | 0 | no | unknown |
| R11 / 42 | R | 12.901 | none | none | none | 0 | no | unknown |
| R12 / 1 | hazard | 1.099 | none | none | none | 0 | no | unknown |
| R14 / 1 | L | 12.900 | none | none | none | 0 | no | unknown |
| R14 / 2 | L | 14.500 | none | none | none | 0 | no | unknown |
| R14 / 3 | L | 37.790 | none | none | none | 0 | no | unknown |
| R14 / 4 | R | 11.200 | none | none | none | 1 | no | unknown |
| R15 / 1 | L | 12.003 | none | none | none | 0 | no | unknown |
| R15 / 2 | R | 19.800 | none | none | none | 1 | no | unknown |
| R15 / 3 | L | 6.901 | none | none | none | 1 | no | unknown |
| R15 / 4 | L | 44.601 | none | none | none | 1 | no | unknown |
| R15 / 5 | R | 3.391 | none | none | none | 0 | no | unknown |
| R15 / 6 | L | 3.498 | none | none | none | 0 | no | unknown |
| R15 / 7 | L | 83.289 | 0.223 | 0.170 | 0.919 / 85.419 | 0 | no | unknown |
| R15 / 8 | R | 18.001 | none | none | none | 0 | no | unknown |
| R15 / 9 | R | 16.400 | 0.427 | 0.124 | none | 1 | no | unknown |
| R15 / 10 | L | 7.798 | none | none | none | 0 | no | unknown |
| R15 / 11 | L | 7.700 | none | none | none | 0 | no | unknown |
| R15 / 12 | L | 4.300 | none | none | none | 0 | no | unknown |
| R15 / 13 | L | 4.300 | 0.670 | 0.118 | none | 0 | no | unknown |
| R15 / 14 | L | 17.199 | none | 0.117 | none | 1 | no | unknown |
| R16 / 1 | L | 2.590 | none | none | none | 0 | no | unknown |
| R16 / 2 | L | 40.401 | none | 0.118 | none | 1 | no | unknown |
| R16 / 3 | R | 7.700 | none | none | none | 0 | no | unknown |
| R16 / 4 | L | 8.601 | none | none | none | 0 | no | unknown |
| R16 / 5 | L | 16.300 | none | none | none | 0 | no | unknown |
| R16 / 6 | R | 8.600 | none | none | none | 0 | no | unknown |
| R16 / 7 | R | 12.000 | none | none | none | 0 | no | unknown |
| R16 / 8 | L | 3.500 | none | none | none | 0 | no | unknown |
| R16 / 9 | L | 2.600 | none | none | none | 0 | no | unknown |
| R16 / 10 | L | 10.301 | none | none | none | 0 | no | unknown |
| R16 / 11 | R | 9.400 | none | none | none | 0 | no | unknown |
| R16 / 12 | R | 11.201 | none | none | none | 0 | no | unknown |
| R16 / 13 | R | 21.501 | none | 0.560 | none | 0 | no | unknown |
| R16 / 14 | R | 12.101 | none | none | none | 0 | no | unknown |
| R17 / 1 | L | 3.501 | none | none | none | 0 | no | unknown |
| R17 / 2 | L | 9.509 | none | none | none | 1 | no | unknown |
| R17 / 3 | R | 16.300 | none | none | none | 0 | no | unknown |
| R17 / 4 | L | 2.600 | none | none | none | 0 | no | unknown |
| R17 / 5 | L | 4.300 | none | none | none | 0 | no | unknown |
| R17 / 6 | R | 4.300 | none | none | none | 0 | no | unknown |
| R17 / 7 | L | 2.601 | none | none | none | 0 | no | unknown |
| R17 / 8 | R | 5.100 | none | none | none | 1 | no | unknown |
| R17 / 9 | L | 4.300 | none | 0.095 | none | 0 | no | unknown |
| R17 / 10 | R | 3.500 | none | none | none | 0 | no | unknown |
| R17 / 11 | R | 23.201 | none | none | none | 0 | no | unknown |
| R17 / 12 | L | 18.011 | none | none | none | 0 | no | unknown |
| R17 / 13 | R | 6.110 | none | none | none | 0 | no | unknown |
| R18 / 1 | L | 12.000 | none | none | none | 0 | no | unknown |
| R18 / 2 | L | 18.901 | none | none | none | 0 | no | unknown |
| R18 / 3 | R | 7.700 | none | none | none | 0 | no | unknown |
| R18 / 4 | R | 14.600 | none | none | none | 0 | no | unknown |
| R18 / 5 | R | 5.999 | none | none | none | 0 | no | unknown |
| R18 / 6 | R | 14.600 | none | none | none | 0 | no | unknown |
| R18 / 7 | R | 24.903 | 0.248 | 0.099 | none | 1 | no | unknown |
| R18 / 8 | L | 8.699 | none | none | none | 0 | no | unknown |
| R18 / 9 | R | 12.000 | none | none | none | 0 | no | unknown |
| R19 / 1 | L | 17.200 | none | none | none | 0 | no | unknown |
| R19 / 2 | R | 18.100 | none | none | none | 0 | no | unknown |
| R19 / 3 | L | 5.101 | none | none | none | 0 | no | unknown |
| R20 / 1 | L | 4.298 | none | 0.122 | none | 0 | no | unknown |
| R20 / 2 | R | 5.190 | 1.270 | 1.219 | none | 0 | no | unknown |
| R20 / 3 | R | 3.400 | none | 0.078 | none | 1 | no | unknown |
| R20 / 4 | L | 31.812 | none | none | none | 0 | no | unknown |
| R20 / 5 | R | 4.310 | none | none | none | 0 | no | unknown |
| R20 / 6 | R | 14.601 | none | none | none | 1 | no | unknown |
| R22 / 1 | L | 18.900 | none | none | none | 0 | no | unknown |
| R22 / 2 | L | 27.400 | none | none | none | 0 | no | unknown |
| R22 / 3 | R | 16.301 | none | none | none | 0 | no | unknown |
| R22 / 4 | L | 2.602 | none | none | none | 0 | no | unknown |
| R22 / 5 | L | 2.600 | none | none | none | 0 | no | unknown |
| R22 / 6 | L | 2.600 | none | none | none | 0 | no | unknown |
| R22 / 7 | R | 4.301 | 0.061 | 0.111 | 7.574 / 8.673 | 0 | yes | unknown |
| R22 / 8 | R | 4.301 | none | 1.109 | none | 0 | no | unknown |
| R22 / 9 | R | 2.590 | 1.948 | 0.098 | none | 1 | no | unknown |
| R22 / 10 | L | 21.498 | none | none | none | 1 | no | unknown |
| R22 / 11 | R | 13.800 | none | 0.107 | none | 0 | no | unknown |
| R22 / 12 | L | 10.298 | none | none | none | 0 | no | unknown |
| R22 / 13 | R | 10.299 | none | none | none | 1 | no | unknown |
| R22 / 14 | L | 3.500 | none | none | none | 0 | no | unknown |
| R22 / 15 | L | 6.000 | none | 0.104 | none | 0 | no | unknown |
| R22 / 16 | R | 6.000 | 0.051 | 0.102 | 1.041 / 8.560 | 0 | no | unknown |
| R22 / 17 | R | 21.502 | none | none | none | 0 | no | unknown |
| R22 / 18 | L | 2.501 | none | none | none | 1 | no | unknown |
| R22 / 19 | L | 14.600 | none | none | none | 0 | no | unknown |
| R22 / 20 | R | 8.599 | none | none | none | 0 | no | unknown |
| R23 / 1 | L | 9.500 | none | none | none | 0 | no | unknown |
| R23 / 2 | L | 31.700 | none | none | none | 0 | no | unknown |
| R23 / 3 | R | 6.000 | none | none | none | 0 | no | unknown |
| R24 / 1 | R | 6.100 | none | none | none | 1 | no | unknown |
| R24 / 2 | L | 17.999 | none | none | none | 0 | no | unknown |
| R24 / 3 | R | 7.699 | none | none | none | 0 | no | unknown |
| R24 / 4 | L | 11.202 | none | none | none | 0 | no | unknown |
| R25 / 1 | L | 12.000 | none | none | none | 0 | no | unknown |
| R25 / 2 | R | 13.700 | none | none | none | 1 | no | unknown |
| R25 / 3 | R | 13.800 | none | none | none | 1 | no | unknown |
| R25 / 4 | L | 6.801 | none | none | none | 0 | no | unknown |
| R25 / 5 | L | 29.189 | 1.910 | 1.910, 8.210, 15.610, 23.460 | 6.189 / 31.370 | 0 | no | yes; first only |
| R25 / 6 | L | 28.301 | none | 0.112 | none | 1 | no | unknown |
| R25 / 7 | R | 13.004 | none | none | none | 0 | no | unknown |
| R25 / 8 | L | 12.001 | none | none | none | 0 | no | unknown |
| R26 / 1 | L | 7.799 | none | none | none | 0 | no | unknown |
| R26 / 2 | R | 8.600 | none | none | none | 1 | no | unknown |
| R26 / 3 | L | 2.601 | none | none | none | 0 | no | unknown |
| R26 / 4 | R | 18.800 | none | 0.178 | none | 0 | no | unknown |
| R26 / 5 | L | 12.100 | none | 5.178 | none | 0 | no | unknown |
| R26 / 6 | L | 2.598 | 0.079 | 0.079 | none | 0 | no | yes |
| R26 / 7 | L | 2.601 | none | 0.080 | none | 0 | no | edge reject |
| R26 / 8 | L | 70.300 | none | none | none | 0 | no | unknown |
| R26 / 9 | L | 15.497 | none | 0.078, 6.778 | none | 0 | no | unknown |
| R26 / 10 | R | 7.699 | none | none | none | 0 | no | unknown |
| R26 / 11 | L | 11.199 | none | none | none | 0 | no | unknown |
| R27 / 1 | L | 2.599 | none | none | none | 0 | no | unknown |
| R27 / 2 | R | 2.601 | none | none | none | 0 | no | unknown |
| R27 / 3 | L | 2.494 | none | none | none | 0 | no | unknown |
| R27 / 4 | R | 2.599 | none | none | none | 0 | no | unknown |
| R27 / 5 | L | 5.200 | none | none | none | 0 | no | unknown |
| R27 / 6 | R | 4.309 | none | none | none | 0 | no | unknown |
| R27 / 7 | L | 4.291 | none | none | none | 0 | no | unknown |
| R27 / 8 | R | 4.300 | none | none | none | 0 | no | unknown |
| R28 / 1 | L | 9.401 | none | none | none | 0 | no | unknown |
| R28 / 2 | R | 5.199 | none | none | none | 1 | no | unknown |
| R28 / 3 | R | 12.100 | none | none | none | 0 | no | unknown |
| R28 / 4 | R | 15.499 | none | 0.157 | none | 0 | no | unknown |
| R28 / 5 | L | 4.299 | none | 0.107 | none | 0 | no | unknown |
| R28 / 6 | R | 17.199 | none | none | none | 0 | no | unknown |
| R28 / 7 | L | 5.100 | none | 2.958 | none | 0 | no | unknown |
| R28 / 8 | R | 2.603 | none | 0.910 | none | 0 | no | unknown |
| R28 / 9 | R | 22.302 | none | none | none | 0 | no | unknown |
| R28 / 10 | R | 12.904 | none | none | none | 0 | no | unknown |
| R28 / 11 | L | 4.299 | none | none | none | 0 | no | unknown |
| R28 / 12 | L | 4.300 | none | none | none | 1 | no | unknown |
| R28 / 13 | R | 7.710 | none | none | none | 0 | no | unknown |

Routes with no signal intervals: R02, R05, R06, R07, R08, R09, R13, R21.
