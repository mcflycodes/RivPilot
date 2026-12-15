# Lane-change archive replay

The lane-change logic was replayed offline over archived drives. Figures from recorded drives are
not published here; the results below are qualitative.

## Results

- No pause occurred outside a maneuver the system had actually started, and no activation
  produced a repeated lane change.
- Most pauses recovered automatically. The rest had not settled when the recording ended, or
  settled while assist was disabled.
- Compared with the previously reviewed revision, the same lane changes start, with slightly
  fewer output pauses and far fewer escalations to the take-control alert.

## Method and limitations

Replay steps the real DesireHelper at recorded model publications and LaneChangeOverride at carState cadence, preserving state across segments. Raw bus-1 CAN goes through the real CANParser with BSM excluded from aggregate validity. Its independent 0.5 s freshness flag is combined with recorded carState.canValid, matching the carStateSP publication validity. BSM freshness cannot change canValid or engagement. Factory flags come from the xnor harness forward; values 1 and 2 both block. Target BSM mid-change PAUSES steering, with no return-to-lane maneuver: the driver must steer.

This is open-loop replay, not a counterfactual vehicle/EPS simulation. Recorded geometry, commands and engagement remain observations. Pause attribution uses the actual system start-to-completion maneuver, never the most recent signal interval. Completion clears an unpaused guard immediately; only paused/disengaged maneuvers retain strict recovery. Every pause is checked against a real started maneuver. Independent intent labels cover only specified cases; unknown intent stays unknown.

Escalation requires pause age >=3 s, both lamps off, and >=2 s continuously without steeringPressed, torque >=1 Nm in magnitude, wheel rate >=5 degrees/s or fresh capacitive touch. Active steering immediately clears any retained siren. Normal recovery prevents escalation.

## Calibration and recovery

The 1.2 Nm initiation threshold remains provisional pending a labeled drive. Resting torque and nudges overlap, so signal timing, fresh rise and duration also matter. A nudge that has faded before the road edge clears is still rejected, and repeats on one signal are forbidden.

Same-direction 2.5 Nm takeover arms only after 0.3 s below 1.2 Nm following start. Opposing 1.0 Nm requires five consecutive 100 Hz samples. The takeover threshold is well below the torque at which a steering fault was recorded; that margin applies only after release-to-arm, not during the initiating nudge.

Recovery requires desire none, probability <0.02, hands off, lamps off >=1 s, fresh clear BSM, and ten distinct fresh model publications. Absolute center offset is not a criterion. Maximum lane-relative velocity is 0.25 m/s; relative plan and command curvature discrepancies each imply <=0.3 m/s². Both vehicle and predicted path must fit inside the lane with 1.08 m margin. A steady 0.4 m offset can recover; straddling cannot. The stale 0.004 m^-1 straight-road command at 25 m/s implies 2.5 m/s² and fails.

The velocity and acceleration limits sit just above what ordinary highway driving showed in the recordings, and the velocity limit is well below what was typical during lane-change starts. The distributions overlap: geometry passing a recorded start does not authorize recovery because desire and persistence also gate it. These are conservative combined checks, not intent classification or a guarantee of sensor accuracy.

Road-edge detection is unchanged. It reports a blocked side often in ordinary highway driving; how often that is wrong has not been measured. A separate labeled adjacent-lane investigation is needed before changing this detector.

Known limitation: Rivian checksum/counter handling covers primary-actuator CAN, not park-assist CAN. Freshness does not prove integrity or detect frozen values repeated in fresh frames. See [behavior and non-Rivian changes](LANE_CHANGE.md).

## Manual unwind

In a reviewed manual unwind, touch and wheel rate combined left no hands-off samples. The 5 degrees/s limit is below the typical wheel rate measured there, and touch covers the low-rate portions. This is a conservative escalation check, not a hand-detection guarantee.
