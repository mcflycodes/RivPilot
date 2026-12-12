# Lane-change archive replay

Generated from replay-final.json and motion-statistics.json.

## Results

- outside_maneuver_pauses: **0**
- routes: **28**
- activations: **288**
- starts: **80**
- repeats: **0**
- pauses: **32**
- output_pauses: **29**
- escalations: **2**
- car_samples: **4671812**
- automatic recovery: **28**
- unsettled at archive end: **2**
- settled while disabled: **2**

The reviewed 1e37160ef replay had 80 starts, 32 output pauses and 11 escalations. This revision has 80 starts, 29 output pauses and 2 escalations. Endings above include enabled-output pauses and disabled guards.

## Method and limitations

Replay steps the real DesireHelper at recorded model publications and LaneChangeOverride at carState cadence, preserving state across segments. Raw bus-1 CAN goes through the real CANParser with BSM excluded from aggregate validity. Its independent 0.5 s freshness flag is combined with recorded carState.canValid, matching the carStateSP publication validity. BSM freshness cannot change canValid or engagement. Factory flags come from the xnor harness forward; values 1 and 2 both block. Target BSM mid-change PAUSES steering, with no return-to-lane maneuver: the driver must steer.

This is open-loop replay of 790 archived segments, not a counterfactual vehicle/EPS simulation. Recorded geometry, commands and engagement remain observations. Pause attribution uses the actual system start-to-completion maneuver, never the most recent signal interval. Completion clears an unpaused guard immediately; only paused/disengaged maneuvers retain strict recovery. Every pause is checked against a real started maneuver. Independent intent labels cover only specified cases; unknown intent stays unknown. One truncated segment retains complete messages; one route starts at segment 67. Public rows omit route hashes and locations.

Escalation requires pause age >=3 s, both lamps off, and >=2 s continuously without steeringPressed, torque >=1 Nm in magnitude, wheel rate >=5 degrees/s or fresh capacitive touch. Active steering immediately clears any retained siren. Normal recovery prevents escalation.

## Calibration and recovery

The 1.2 Nm initiation threshold remains provisional pending a labeled drive. The first highway nudge starts +0.078718 s at 1.79 Nm (0.59 Nm margin). The second remains rejected: edge clearance +1.230 s leaves a post-clearance peak of 0.44 Nm, 0.76 Nm below threshold. The initial turn-lane move starts +1.910024 s at 1.53 Nm; repeats are forbidden. Resting torque and nudges overlap, so signal timing, fresh rise and duration also matter.

Same-direction 2.5 Nm takeover arms only after 0.3 s below 1.2 Nm following start. Opposing 1.0 Nm requires five consecutive 100 Hz samples. The recorded EPS fault torque was 3.84 Nm; the 1.34 Nm amplitude margin applies only after release-to-arm, not during the initiating nudge.

Recovery requires desire none, probability <0.02, hands off, lamps off >=1 s, fresh clear BSM, and ten distinct fresh model publications. Absolute center offset is not a criterion. Maximum lane-relative velocity is 0.25 m/s; relative plan and command curvature discrepancies each imply <=0.3 m/s². Both vehicle and predicted path must fit inside the lane with 1.08 m margin. A steady 0.4 m offset can recover; straddling cannot. The stale 0.004 m^-1 straight-road command at 25 m/s implies 2.5 m/s² and fails.

| Recorded population | Samples | Relative velocity p50 / p90 / p99 (m/s) | Relative acceleration p50 / p90 / p99 (m/s²) | Geometry + command passes | Accepted with offset >0.35 m |
|---|---:|---|---|---:|---:|
| ordinary_20_50_mph | 106741 | 0.067 / 0.209 / 0.511 | 0.091 / 0.244 / 0.552 | 92110 | 6212 |
| ordinary_50plus_mph | 530908 | 0.081 / 0.224 / 0.422 | 0.109 / 0.276 / 0.511 | 460760 | 20868 |
| recorded_starting | 6111 | 0.619 / 1.024 / 1.249 | 0.367 / 0.748 / 0.971 | 415 | 79 |

The velocity limit is 0.026 m/s above ordinary highway p90 (0.224), versus 0.619 median during recorded starts. The acceleration limit is 0.024 m/s² above ordinary highway p90 (0.276). Distributions overlap: geometry passing a recorded start does not authorize recovery because desire and persistence also gate it. These are conservative combined checks, not intent classification or a guarantee of sensor accuracy.

Road-edge detection is unchanged. The two highway intervals contain 0/52 and 24/52 target-blocked model samples. Night video supports a real left median/edge in the second. Ordinary highway block frequencies are left 17.31%, right 33.85%, either 50.96% across 549,218 samples; these are not false-positive rates. A separate labeled adjacent-lane investigation is needed before changing this detector.

Known limitation: Rivian checksum/counter handling covers primary-actuator CAN, not park-assist CAN. Freshness does not prove integrity or detect frozen values repeated in fresh frames. See [behavior and non-Rivian changes](LANE_CHANGE.md).

## Every recorded signal interval

Start times are seconds after signal onset. Pause times are seconds after that maneuver actually started, followed by seconds after its lamps ended (negative means still on). Pauses after tap expiry remain attached to their actual maneuver, not a later activation. “Unknown” means intent has not been independently labeled.

| Route / interval | Side | Duration (s) | Start after onset (s) | Pause onset: after start / lamps off (s); escalated | Intent |
|---|---|---:|---|---|---|
| R01 / 1 | R | 4.299 | No | None | Unknown; policy checked |
| R01 / 2 | L | 5.100 | 4.469714 | None | Unknown; policy checked |
| R01 / 3 | R | 3.390 | No | None | Unknown; policy checked |
| R01 / 4 | R | 2.600 | No | None | Unknown; policy checked |
| R01 / 5 | L | 4.400 | 0.463781 | None | Unknown; policy checked |
| R01 / 6 | L | 5.200 | 0.564149 | 0.927 / -3.708; False | Unknown; policy checked |
| R01 / 7 | R | 4.299 | 0.216473 | 0.632 / -3.451; False | Unknown; policy checked |
| R01 / 8 | L | 5.191 | No | None | Unknown; policy checked |
| R01 / 9 | R | 3.500 | 0.469103 | 1.630 / -1.400; True | Unknown; policy checked |
| R01 / 10 | L | 4.299 | No | None | Unknown; policy checked |
| R01 / 11 | R | 7.700 | No | None | Unknown; policy checked |
| R01 / 12 | R | 20.590 | No | None | Unknown; policy checked |
| R01 / 13 | L | 8.600 | No | None | Unknown; policy checked |
| R03 / 1 | L | 38.600 | No | None | Unknown; policy checked |
| R03 / 2 | R | 18.891 | No | None | Unknown; policy checked |
| R03 / 3 | L | 3.499 | No | None | Unknown; policy checked |
| R03 / 4 | R | 2.601 | No | None | Unknown; policy checked |
| R03 / 5 | R | 17.199 | No | None | Unknown; policy checked |
| R03 / 6 | L | 58.390 | No | None | Unknown; policy checked |
| R03 / 7 | L | 11.200 | No | None | Unknown; policy checked |
| R03 / 8 | R | 23.299 | No | None | Unknown; policy checked |
| R03 / 9 | L | 2.599 | No | None | Unknown; policy checked |
| R03 / 10 | L | 5.100 | No | None | Unknown; policy checked |
| R03 / 11 | L | 5.201 | No | None | Unknown; policy checked |
| R03 / 12 | R | 11.203 | No | None | Unknown; policy checked |
| R03 / 13 | R | 5.200 | No | None | Unknown; policy checked |
| R03 / 14 | R | 6.000 | No | None | Unknown; policy checked |
| R03 / 15 | L | 2.599 | No | None | Unknown; policy checked |
| R03 / 16 | L | 6.102 | No | None | Unknown; policy checked |
| R03 / 17 | L | 2.600 | No | None | Unknown; policy checked |
| R03 / 18 | R | 2.601 | No | None | Unknown; policy checked |
| R03 / 19 | L | 4.300 | No | None | Unknown; policy checked |
| R03 / 20 | L | 4.300 | No | None | Unknown; policy checked |
| R03 / 21 | R | 3.399 | No | None | Unknown; policy checked |
| R03 / 22 | L | 6.000 | No | None | Unknown; policy checked |
| R03 / 23 | R | 4.300 | No | None | Unknown; policy checked |
| R03 / 24 | L | 3.510 | No | None | Unknown; policy checked |
| R03 / 25 | R | 3.510 | No | None | Unknown; policy checked |
| R03 / 26 | L | 4.300 | No | None | Unknown; policy checked |
| R03 / 27 | R | 4.300 | No | None | Unknown; policy checked |
| R03 / 28 | R | 6.899 | No | None | Unknown; policy checked |
| R03 / 29 | L | 54.008 | No | None | Unknown; policy checked |
| R04 / 1 | L | 3.401 | No | None | Unknown; policy checked |
| R04 / 2 | L | 2.600 | No | None | Unknown; policy checked |
| R04 / 3 | L | 4.399 | 0.062647 | None | Unknown; policy checked |
| R04 / 4 | R | 7.700 | 2.172879 | None | Unknown; policy checked |
| R04 / 5 | L | 3.401 | No | None | Unknown; policy checked |
| R04 / 6 | R | 2.600 | 0.116944 | 4.484 / 2.000; False | Unknown; policy checked |
| R04 / 7 | L | 2.600 | 1.366624 | None | Unknown; policy checked |
| R04 / 8 | R | 2.501 | No | None | Unknown; policy checked |
| R04 / 9 | L | 4.298 | No | None | Unknown; policy checked |
| R04 / 10 | R | 5.100 | 1.361615 | None | Unknown; policy checked |
| R04 / 11 | L | 4.299 | 0.217849 | None | Unknown; policy checked |
| R04 / 12 | R | 3.500 | 0.168578 | None | Unknown; policy checked |
| R04 / 13 | L | 5.200 | 0.919011 | None | Unknown; policy checked |
| R04 / 14 | R | 4.311 | 0.521182 | 4.918 / 1.128; False | Unknown; policy checked |
| R04 / 15 | L | 3.400 | 1.264921 | None | Unknown; policy checked |
| R04 / 16 | R | 4.300 | 0.667580 | None | Unknown; policy checked |
| R04 / 17 | L | 5.200 | 1.260376 | None | Unknown; policy checked |
| R04 / 18 | R | 4.400 | 0.109009 | None | Unknown; policy checked |
| R04 / 19 | L | 3.500 | No | None | Unknown; policy checked |
| R04 / 20 | R | 2.600 | 1.110708 | 2.508 / 1.019; False | Unknown; policy checked |
| R04 / 21 | R | 4.299 | No | None | Unknown; policy checked |
| R04 / 22 | L | 2.599 | 1.408801 | None | Unknown; policy checked |
| R04 / 23 | R | 4.300 | 0.155045 | None | Unknown; policy checked |
| R04 / 24 | L | 4.300 | 1.559591 | None | Unknown; policy checked |
| R04 / 25 | R | 4.300 | No | None | Unknown; policy checked |
| R04 / 26 | L | 3.401 | No | None | Unknown; policy checked |
| R04 / 27 | R | 3.400 | No | None | Unknown; policy checked |
| R04 / 28 | L | 4.300 | 0.061113 | None | Unknown; policy checked |
| R04 / 29 | R | 4.297 | 0.453549 | 4.227 / 0.383; False | Unknown; policy checked |
| R04 / 30 | L | 3.398 | 2.152009 | None | Unknown; policy checked |
| R04 / 31 | R | 4.300 | 0.307063 | 1.134 / -2.859; False | Unknown; policy checked |
| R04 / 32 | L | 4.291 | 0.896862 | None | Unknown; policy checked |
| R04 / 33 | R | 4.299 | 0.599017 | 2.168 / -1.532; False | Unknown; policy checked |
| R04 / 34 | L | 5.100 | 1.595505 | None | Unknown; policy checked |
| R04 / 35 | R | 4.299 | 0.148951 | 2.330 / -1.820; False | Unknown; policy checked |
| R04 / 36 | L | 3.500 | 0.348272 | None | Unknown; policy checked |
| R04 / 37 | R | 3.500 | 0.700461 | None | Unknown; policy checked |
| R04 / 38 | L | 4.302 | No | None | Unknown; policy checked |
| R04 / 39 | R | 4.297 | No | None | Unknown; policy checked |
| R04 / 40 | L | 3.400 | 0.286642 | None | Unknown; policy checked |
| R04 / 41 | R | 3.501 | 0.139980 | 2.200 / -1.161; True | Unknown; policy checked |
| R04 / 42 | L | 5.200 | No | None | Unknown; policy checked |
| R04 / 43 | R | 4.300 | 0.178940 | 1.700 / -2.421; False | Unknown; policy checked |
| R04 / 44 | L | 5.100 | 0.382942 | 3.207 / -1.510; False | Unknown; policy checked |
| R04 / 45 | R | 4.299 | No | None | Unknown; policy checked |
| R04 / 46 | R | 18.000 | No | None | Unknown; policy checked |
| R04 / 47 | L | 12.901 | No | None | Unknown; policy checked |
| R04 / 48 | L | 4.300 | No | None | Unknown; policy checked |
| R04 / 49 | L | 2.599 | No | None | Unknown; policy checked |
| R04 / 50 | R | 23.201 | No | None | Unknown; policy checked |
| R10 / 1 | R | 8.601 | No | None | Unknown; policy checked |
| R10 / 2 | L | 24.101 | No | None | Unknown; policy checked |
| R10 / 3 | L | 5.200 | 1.712046 | None | Unknown; policy checked |
| R10 / 4 | R | 6.009 | No | None | Unknown; policy checked |
| R10 / 5 | L | 4.300 | 0.761370 | None | Unknown; policy checked |
| R10 / 6 | R | 4.300 | 0.153660 | 1.387 / -2.759; False | Unknown; policy checked |
| R10 / 7 | L | 6.010 | 1.408880 | None | Unknown; policy checked |
| R10 / 8 | R | 4.300 | No | None | Unknown; policy checked |
| R10 / 9 | L | 4.299 | 1.304030 | None | Unknown; policy checked |
| R10 / 10 | R | 4.300 | 0.158615 | 1.180 / -2.962; False | Unknown; policy checked |
| R10 / 11 | L | 3.500 | No | None | Unknown; policy checked |
| R10 / 12 | L | 2.601 | No | None | Unknown; policy checked |
| R10 / 13 | L | 4.299 | No | None | Unknown; policy checked |
| R10 / 14 | R | 5.101 | 1.248165 | 4.232 / 0.379; False | Unknown; policy checked |
| R10 / 15 | L | 3.510 | No | None | Unknown; policy checked |
| R10 / 16 | R | 2.600 | No | None | Unknown; policy checked |
| R10 / 17 | L | 2.599 | No | None | Unknown; policy checked |
| R10 / 18 | R | 4.300 | No | None | Unknown; policy checked |
| R10 / 19 | L | 3.400 | No | None | Unknown; policy checked |
| R10 / 20 | R | 3.399 | No | None | Unknown; policy checked |
| R10 / 21 | R | 5.201 | 0.144784 | 2.875 / -2.181; False | Unknown; policy checked |
| R10 / 22 | R | 12.900 | No | None | Unknown; policy checked |
| R10 / 23 | R | 20.710 | 0.092531 | 0.747 / -19.871; False | Unknown; policy checked |
| R11 / 1 | L | 15.398 | No | None | Unknown; policy checked |
| R11 / 2 | R | 2.600 | No | None | Unknown; policy checked |
| R11 / 3 | R | 11.200 | No | None | Unknown; policy checked |
| R11 / 4 | L | 2.603 | 1.421584 | 0.730 / -0.451; False | Unknown; policy checked |
| R11 / 5 | L | 4.289 | No | None | Unknown; policy checked |
| R11 / 6 | R | 5.201 | No | None | Unknown; policy checked |
| R11 / 7 | L | 4.301 | 2.715890 | None | Unknown; policy checked |
| R11 / 8 | R | 3.498 | 0.263562 | None | Unknown; policy checked |
| R11 / 9 | L | 4.301 | 1.511147 | None | Unknown; policy checked |
| R11 / 10 | R | 4.300 | 0.259160 | 1.690 / -2.350; False | Unknown; policy checked |
| R11 / 11 | L | 3.400 | 0.754352 | None | Unknown; policy checked |
| R11 / 12 | R | 4.301 | 0.203496 | 1.376 / -2.721; False | Unknown; policy checked |
| R11 / 13 | L | 4.300 | 0.156685 | None | Unknown; policy checked |
| R11 / 14 | R | 6.000 | 1.300915 | None | Unknown; policy checked |
| R11 / 15 | L | 5.991 | 1.591684 | None | Unknown; policy checked |
| R11 / 16 | R | 6.000 | 1.846189 | None | Unknown; policy checked |
| R11 / 17 | L | 4.299 | 0.240595 | None | Unknown; policy checked |
| R11 / 18 | R | 6.900 | 2.192424 | None | Unknown; policy checked |
| R11 / 19 | L | 3.400 | 2.391768 | None | Unknown; policy checked |
| R11 / 20 | R | 6.000 | 1.993878 | 1.066 / -2.939; False | Unknown; policy checked |
| R11 / 21 | L | 3.500 | No | None | Unknown; policy checked |
| R11 / 22 | R | 6.100 | No | None | Unknown; policy checked |
| R11 / 23 | L | 5.100 | 1.989229 | None | Unknown; policy checked |
| R11 / 24 | R | 4.299 | No | None | Unknown; policy checked |
| R11 / 25 | L | 5.199 | 0.139195 | None | Unknown; policy checked |
| R11 / 26 | R | 3.500 | 0.382708 | None | Unknown; policy checked |
| R11 / 27 | L | 2.601 | No | None | Unknown; policy checked |
| R11 / 28 | R | 2.589 | 0.483909 | 1.966 / -0.139; False | Unknown; policy checked |
| R11 / 29 | R | 10.300 | No | None | Unknown; policy checked |
| R11 / 30 | L | 11.200 | 0.135692 | 0.665 / -10.400; False | Unknown; policy checked |
| R11 / 31 | L | 2.600 | No | None | Unknown; policy checked |
| R11 / 32 | L | 4.300 | 0.624421 | None | Unknown; policy checked |
| R11 / 33 | L | 3.501 | 0.468409 | 0.832 / -2.200; False | Unknown; policy checked |
| R11 / 34 | R | 3.501 | No | None | Unknown; policy checked |
| R11 / 35 | R | 5.201 | 0.668844 | 1.092 / -3.440; False | Unknown; policy checked |
| R11 / 36 | L | 5.998 | 1.516913 | None | Unknown; policy checked |
| R11 / 37 | L | 4.300 | No | None | Unknown; policy checked |
| R11 / 38 | L | 5.199 | No | None | Unknown; policy checked |
| R11 / 39 | R | 5.200 | 1.218140 | None | Unknown; policy checked |
| R11 / 40 | R | 19.697 | No | None | Unknown; policy checked |
| R11 / 41 | L | 12.902 | No | None | Unknown; policy checked |
| R11 / 42 | R | 12.901 | No | None | Unknown; policy checked |
| R12 / 1 | both | 1.099 | No | None | Unknown; policy checked |
| R14 / 1 | L | 12.900 | No | None | Unknown; policy checked |
| R14 / 2 | L | 14.500 | No | None | Unknown; policy checked |
| R14 / 3 | L | 37.790 | No | None | Unknown; policy checked |
| R14 / 4 | R | 11.200 | No | None | Unknown; policy checked |
| R15 / 1 | L | 12.003 | No | None | Unknown; policy checked |
| R15 / 2 | R | 19.800 | No | None | Unknown; policy checked |
| R15 / 3 | L | 6.901 | No | None | Unknown; policy checked |
| R15 / 4 | L | 44.601 | No | None | Unknown; policy checked |
| R15 / 5 | R | 3.391 | No | None | Unknown; policy checked |
| R15 / 6 | L | 3.498 | No | None | Unknown; policy checked |
| R15 / 7 | L | 83.289 | 0.223114 | 0.696 / -82.370; False | Unknown; policy checked |
| R15 / 8 | R | 18.001 | No | None | Unknown; policy checked |
| R15 / 9 | R | 16.400 | 0.426573 | 1.863 / -14.110; False | Unknown; policy checked |
| R15 / 10 | L | 7.798 | No | None | Unknown; policy checked |
| R15 / 11 | L | 7.700 | No | None | Unknown; policy checked |
| R15 / 12 | L | 4.300 | No | None | Unknown; policy checked |
| R15 / 13 | L | 4.300 | 0.670310 | None | Unknown; policy checked |
| R15 / 14 | L | 17.199 | No | None | Unknown; policy checked |
| R16 / 1 | L | 2.590 | No | None | Unknown; policy checked |
| R16 / 2 | L | 40.401 | No | None | Unknown; policy checked |
| R16 / 3 | R | 7.700 | No | None | Unknown; policy checked |
| R16 / 4 | L | 8.601 | No | None | Unknown; policy checked |
| R16 / 5 | L | 16.300 | No | None | Unknown; policy checked |
| R16 / 6 | R | 8.600 | No | None | Unknown; policy checked |
| R16 / 7 | R | 12.000 | No | None | Unknown; policy checked |
| R16 / 8 | L | 3.500 | No | None | Unknown; policy checked |
| R16 / 9 | L | 2.600 | No | None | Unknown; policy checked |
| R16 / 10 | L | 10.301 | No | None | Unknown; policy checked |
| R16 / 11 | R | 9.400 | No | None | Unknown; policy checked |
| R16 / 12 | R | 11.201 | No | None | Unknown; policy checked |
| R16 / 13 | R | 21.501 | No | None | Unknown; policy checked |
| R16 / 14 | R | 12.101 | No | None | Unknown; policy checked |
| R17 / 1 | L | 3.501 | No | None | Unknown; policy checked |
| R17 / 2 | L | 9.509 | No | None | Unknown; policy checked |
| R17 / 3 | R | 16.300 | No | None | Unknown; policy checked |
| R17 / 4 | L | 2.600 | No | None | Unknown; policy checked |
| R17 / 5 | L | 4.300 | No | None | Unknown; policy checked |
| R17 / 6 | R | 4.300 | No | None | Unknown; policy checked |
| R17 / 7 | L | 2.601 | No | None | Unknown; policy checked |
| R17 / 8 | R | 5.100 | No | None | Unknown; policy checked |
| R17 / 9 | L | 4.300 | No | None | Unknown; policy checked |
| R17 / 10 | R | 3.500 | No | None | Unknown; policy checked |
| R17 / 11 | R | 23.201 | No | None | Unknown; policy checked |
| R17 / 12 | L | 18.011 | No | None | Unknown; policy checked |
| R17 / 13 | R | 6.110 | No | None | Unknown; policy checked |
| R18 / 1 | L | 12.000 | No | None | Unknown; policy checked |
| R18 / 2 | L | 18.901 | No | None | Unknown; policy checked |
| R18 / 3 | R | 7.700 | No | None | Unknown; policy checked |
| R18 / 4 | R | 14.600 | No | None | Unknown; policy checked |
| R18 / 5 | R | 5.999 | No | None | Unknown; policy checked |
| R18 / 6 | R | 14.600 | No | None | Unknown; policy checked |
| R18 / 7 | R | 24.903 | 0.248454 | 2.903 / -21.751; False | Unknown; policy checked |
| R18 / 8 | L | 8.699 | No | None | Unknown; policy checked |
| R18 / 9 | R | 12.000 | No | None | Unknown; policy checked |
| R19 / 1 | L | 17.200 | No | None | Unknown; policy checked |
| R19 / 2 | R | 18.100 | No | None | Unknown; policy checked |
| R19 / 3 | L | 5.101 | No | None | Unknown; policy checked |
| R20 / 1 | L | 4.298 | No | None | Unknown; policy checked |
| R20 / 2 | R | 5.190 | 1.269649 | None | Unknown; policy checked |
| R20 / 3 | R | 3.400 | No | None | Unknown; policy checked |
| R20 / 4 | L | 31.812 | No | None | Unknown; policy checked |
| R20 / 5 | R | 4.310 | No | None | Unknown; policy checked |
| R20 / 6 | R | 14.601 | No | None | Unknown; policy checked |
| R22 / 1 | L | 18.900 | No | None | Unknown; policy checked |
| R22 / 2 | L | 27.400 | No | None | Unknown; policy checked |
| R22 / 3 | R | 16.301 | No | None | Unknown; policy checked |
| R22 / 4 | L | 2.602 | No | None | Unknown; policy checked |
| R22 / 5 | L | 2.600 | No | None | Unknown; policy checked |
| R22 / 6 | L | 2.600 | No | None | Unknown; policy checked |
| R22 / 7 | R | 4.301 | 0.061244 | None | Unknown; policy checked |
| R22 / 8 | R | 4.301 | No | None | Unknown; policy checked |
| R22 / 9 | R | 2.590 | 1.947754 | 1.052 / 0.410; False | Unknown; policy checked |
| R22 / 10 | L | 21.498 | No | None | Unknown; policy checked |
| R22 / 11 | R | 13.800 | No | None | Unknown; policy checked |
| R22 / 12 | L | 10.298 | No | None | Unknown; policy checked |
| R22 / 13 | R | 10.299 | No | None | Unknown; policy checked |
| R22 / 14 | L | 3.500 | No | None | Unknown; policy checked |
| R22 / 15 | L | 6.000 | No | None | Unknown; policy checked |
| R22 / 16 | R | 6.000 | 0.051423 | 0.989 / -4.959; False | Unknown; policy checked |
| R22 / 17 | R | 21.502 | No | None | Unknown; policy checked |
| R22 / 18 | L | 2.501 | No | None | Unknown; policy checked |
| R22 / 19 | L | 14.600 | No | None | Unknown; policy checked |
| R22 / 20 | R | 8.599 | No | None | Unknown; policy checked |
| R23 / 1 | L | 9.500 | No | None | Unknown; policy checked |
| R23 / 2 | L | 31.700 | No | None | Unknown; policy checked |
| R23 / 3 | R | 6.000 | No | None | Unknown; policy checked |
| R24 / 1 | R | 6.100 | No | None | Unknown; policy checked |
| R24 / 2 | L | 17.999 | No | None | Unknown; policy checked |
| R24 / 3 | R | 7.699 | No | None | Unknown; policy checked |
| R24 / 4 | L | 11.202 | No | None | Unknown; policy checked |
| R25 / 1 | L | 12.000 | No | None | Unknown; policy checked |
| R25 / 2 | R | 13.700 | No | None | Unknown; policy checked |
| R25 / 3 | R | 13.800 | No | None | Unknown; policy checked |
| R25 / 4 | L | 6.801 | No | None | Unknown; policy checked |
| R25 / 5 | L | 29.189 | 1.910024 | 4.279 / -23.000; False | first turn-lane move allowed; repeats forbidden |
| R25 / 6 | L | 28.301 | No | None | Unknown; policy checked |
| R25 / 7 | R | 13.004 | No | None | Unknown; policy checked |
| R25 / 8 | L | 12.001 | No | None | Unknown; policy checked |
| R26 / 1 | L | 7.799 | No | None | Unknown; policy checked |
| R26 / 2 | R | 8.600 | No | None | Unknown; policy checked |
| R26 / 3 | L | 2.601 | No | None | Unknown; policy checked |
| R26 / 4 | R | 18.800 | No | None | Unknown; policy checked |
| R26 / 5 | L | 12.100 | No | None | Unknown; policy checked |
| R26 / 6 | L | 2.598 | 0.078718 | None | genuine highway nudge; accept |
| R26 / 7 | L | 2.601 | No | None | genuine nudge blocked by edge; post-clearance torque insufficient |
| R26 / 8 | L | 70.300 | No | None | Unknown; policy checked |
| R26 / 9 | L | 15.497 | No | None | Unknown; policy checked |
| R26 / 10 | R | 7.699 | No | None | Unknown; policy checked |
| R26 / 11 | L | 11.199 | No | None | Unknown; policy checked |
| R27 / 1 | L | 2.599 | No | None | Unknown; policy checked |
| R27 / 2 | R | 2.601 | No | None | Unknown; policy checked |
| R27 / 3 | L | 2.494 | No | None | Unknown; policy checked |
| R27 / 4 | R | 2.599 | No | None | Unknown; policy checked |
| R27 / 5 | L | 5.200 | No | None | Unknown; policy checked |
| R27 / 6 | R | 4.309 | No | None | Unknown; policy checked |
| R27 / 7 | L | 4.291 | No | None | Unknown; policy checked |
| R27 / 8 | R | 4.300 | No | None | Unknown; policy checked |
| R28 / 1 | L | 9.401 | No | None | Unknown; policy checked |
| R28 / 2 | R | 5.199 | No | None | Unknown; policy checked |
| R28 / 3 | R | 12.100 | No | None | Unknown; policy checked |
| R28 / 4 | R | 15.499 | No | None | Unknown; policy checked |
| R28 / 5 | L | 4.299 | No | None | Unknown; policy checked |
| R28 / 6 | R | 17.199 | No | None | Unknown; policy checked |
| R28 / 7 | L | 5.100 | No | None | Unknown; policy checked |
| R28 / 8 | R | 2.603 | No | None | Unknown; policy checked |
| R28 / 9 | R | 22.302 | No | None | Unknown; policy checked |
| R28 / 10 | R | 12.904 | No | None | Unknown; policy checked |
| R28 / 11 | L | 4.299 | No | None | Unknown; policy checked |
| R28 / 12 | L | 4.300 | No | None | Unknown; policy checked |
| R28 / 13 | R | 7.710 | No | None | Unknown; policy checked |

## Reviewed manual unwind and completion cases

R10/23 manual unwind: 203 samples, touch valid in 100.0%, touched in 88.7%, rate >=5 degrees/s in 65.5%. Rate median / p90 / max: [13.800000190734863, 113.26000061035157, 167.5]. Combined touch/rate leaves 0 consecutive hands-off samples. The 5 degrees/s limit is below the measured manual median, and touch covers the low-rate portions. This is a conservative escalation check, not a hand-detection guarantee.

| Reviewed case | Starts | Pauses | Escalations |
|---|---:|---:|---:|
| R04/7 | 1 | 0 | 0 |
| R04/21 | 0 | 0 | 0 |
| R04/36 | 1 | 0 | 0 |
| R10/7 | 1 | 0 | 0 |
| R10/23 | 1 | 1 | 0 |
| R20/3 | 0 | 0 | 0 |
