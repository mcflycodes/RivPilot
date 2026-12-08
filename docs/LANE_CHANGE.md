# Blinker lane changes

Rivian lane changes require a signal and a fresh directional steering nudge in every
non-Off mode, including stored legacy timer settings. The arming floor remains
20 mph; a 35 mph lane change is supported. The **1.2 Nm nudge threshold is
provisional pending a labeled drive**, not a validated intent classifier.

Factory BSM comes through the xnor longitudinal harness forward: carstate_ext
reads BSM_BlindSpotIndicator_Fwd (0x1350, bus 1) with the
LONGITUDINAL_HARNESS_UPGRADE flag. Values **1 (object detected)** and **2 (active
warning)** both set the side's blind-spot flag; the unnamed nonzero value 3 also
blocks conservatively. A true target-side flag blocks initiation without any
nudge bypass. If it lights during a pending change, the guard pauses lateral
output on the next control update, even after helper cancellation or lamp expiry.
This is a software gate, not a guarantee of factory sensor detection accuracy.

## Initiation and one-shot behavior

Rivian confirmation requires raw directional torque above **1.2 Nm** for **two
consecutive 20 Hz samples** (the 0.10 s sample accumulator). This is independent of
steeringPressed debounce. A rise first observed on the signal-on sample may count
that sample; a rise observed before signaling cannot. Pre-held torque must release
below threshold and rise again. Torque after signal-off cannot initiate a change.

The activation is consumed when confirmation arms, including if it is canceled.
It cannot produce another lane change until both signals have been continuously off
for at least **1.0 second**, followed by a fresh signal activation. A direct side
switch or brief opposite cancellation flash cannot re-arm. A first signaled nudge
into a turn lane can initiate one change; waiting and turning with the same signal
cannot initiate further changes.

A target-side road-edge block cannot be overridden by a nudge. While blocked,
accumulated torque duration is reset, including the signal-on sample. After
clearance, held torque may qualify using only post-clearance samples while the
same signal is still on and the target BSM field is clear. BSM clearance requires
a release and fresh nudge; accumulated torque is never queued across occupancy.
Confirmation is canceled by braking, loss/change of signal, lateral inactivity,
speed below 20 mph, a wheel angle beyond 15 degrees, or qualifying counter-torque.
Rivian counter-torque during confirmation retains its separate 2.0 Nm threshold.

After confirmation, a tap's lamps ending does not abort the maneuver. The committed
direction remains available for override detection. Low-speed turn desire and Off
mode retain their separate behavior. The lane-change helper has a 10 s timeout.

## Driver hand-back and automatic recovery

Clearing DesireHelper does not withdraw an earlier model pulse. Selfdrived therefore
monitors a committed Rivian change at carState cadence (nominally 100 Hz).
Opposing torque at least **1.0 Nm** must persist for **five consecutive samples**;
any intervening sample below that opposing threshold resets the counter. This
path is armed from the start, including during a firm initiating nudge.

Same-direction torque at least **2.5 Nm** pauses output only after the initiating
nudge has released: directional torque below **1.2 Nm for 30 consecutive samples
(0.3 s)** after the change starts. Release interruptions reset the count. Once
armed, later same-direction takeover remains armed for that maneuver. Thus
2.0/2.5/3.0/4.0 Nm starting nudges do not immediately cancel themselves. The
same-direction path matters because the recorded EPS fault involved torque in
the same direction. Disengaging does not erase the pending pulse or protection;
re-engagement with pending lane-change motion stays paused until recovery passes.

The pause does **not** disengage openpilot or MADS and does not change longitudinal
engagement. The laneChangePaused state displays **“Lane change paused / Steer
manually”**. If it remains paused after both signals have been off for **3 s**, it
uses the existing **“TAKE CONTROL IMMEDIATELY”** presentation and sound. Both
alerts are warning-only, with existing sounds; neither disables engagement.
Controlsd sets latActive false, resets lateral controller state, and publishes
zero torque, angle and curvature actuators. Rivian steering requests are released;
normal CAN counter/keepalive traffic continues.

Automatic recovery requires all of the following:

- Both signals have been off for at least **1.0 second**.
- Lane-change helper state is off and turn desire is none (therefore desire input
  is none); model lane-change probability is below **0.02**.
- Driver torque is below **1.0 Nm**, the committed target BSM field is clear,
  and CAN validity has recovered.
- **Ten distinct fresh model publications** meet the plan checks below. Repeated
  reads of one publication cannot advance this counter. Invalid data resets it.

The plan checks require both inner lane-line probabilities at least **0.5**, finite
monotonic geometry spanning the next **two seconds / at least 20 m**, lane width
between **2.6 and 4.5 m**, and the vehicle inside the detected lane with the existing
**1.08 m** vehicle-edge margin. The predicted path must stay within **0.35 m** of the
lane center, tightened further when necessary to preserve that vehicle margin.
The steering command must agree with the detected lane curvature to within
**0.3 m/s²** of lateral acceleration. This allows curved-road lane keeping while
rejecting a stale command even when the position plan looks centered. The actual
lateral-maneuver command is checked when that test input is selected.

A clean tap case recovers about one second after lamp expiry. A latched signal
stays paused through the wait and turn. An unsettled plan or uncertain lane geometry
can keep steering paused longer; there is no timeout that bypasses these checks.
No engagement action is required when the checks pass. Lateral controller memory
is reset to measured curvature during the pause, so an old lane-change command is
not retained as the starting point for recovery.

## Evidence and limits

The stronger recorded highway nudge clears the new threshold within a fraction of
a second. The lighter recorded nudge occurs behind a target-side road-edge block;
its leftward torque after clearance peaks at only **0.44 Nm**, so it correctly does
not initiate a lane change. A fresh nudge would be needed before signal expiry.
Road-edge detection is unchanged.

Torque amplitudes overlap between nudges and hands resting/steering through curves.
The amplitude threshold alone is not an intent classifier: the signal, fresh rise,
duration, obstruction gates and consumed activation jointly determine eligibility.
A first turn-lane move is distinct from the unwanted repeats on that same activation.
Replay uses observed inputs, not a counterfactual closed-loop vehicle simulation.

Recovery geometry is deliberately conservative: the archived ordinary highway
population has median path-to-lane-center error about **0.11 m**, versus **1.48 m**
during recorded lane changes. The 0.35 m bound is between those populations; desire,
probability, confidence, command and persistence checks are also required. On a
straight road at 25 m/s, the pending **0.004 m⁻¹** command implies a **2.5 m/s²**
command discrepancy and cannot pass the 0.3 m/s² recovery bound.

The post-release 2.5 Nm same-direction threshold is 1.34 Nm below the recorded 3.84 Nm fault
magnitude, and 0.35 Nm above the stronger genuine nudge's 2.15 Nm peak. These are
observed margins, not guarantees about every driver or physical EPS response.

## Non-Rivian behavior changes relative to main

Main had **no 0.30 s nudge hold**. This PR adds a 0.30 s fresh-directional hold
using steeringPressed for other brands, with no Rivian raw 1.2 Nm threshold.
Their timer modes remain available without a nudge. Shared changes also consume
one attempt per activation, require both signals off for one second to re-arm,
remove the nudge bypass of road-edge blocks, discard blocked nudge duration, and
require a new nudge after a populated BSM field clears. Confirmation now cancels
on direction loss/change, opposing steeringPressed torque, or braking in NUDGE
mode; starting changes also cancel on opposing torque or speed below 20 mph.
Completion returns to off instead of repeating while the signal remains on.
The actuator-level pause/recovery guard and raw takeover thresholds are Rivian-only.

## BSM freshness and integrity limits

For the configured longitudinal harness, the existing park parser now explicitly
requires the forwarded BSM message at **20 Hz** from startup. Missing data is
invalid immediately; stale data exceeds ten expected periods (0.5 s), followed
by the parser's existing five-invalid-check debounce (about another 0.05 s).
Other bus traffic cannot keep that missing message valid. The existing aggregate
carState.canValid carries this failure; no parser implementation or new health
schema is introduced. Rivian lane-change starts are blocked whenever canValid is
false; a pending change pauses and cannot recover while invalid. The warning
reads **“Lane change blocked / CAN/BSM data unavailable”**. This aggregate signal
can also indicate faults in other CAN messages; the warning is not a BSM-specific
diagnosis. Existing CAN-fault disengagement behavior remains unchanged.

The frequency requirement applies when LONGITUDINAL_HARNESS_UPGRADE configures
the forward parser. It does not establish BSM availability on an unconfigured
harness. Also, opendbc/can/dbc.py registers Rivian checksum/counter handling for
rivian_primary_actuator, not rivian_park_assist_can. Timestamp validity does not
validate those park-assist integrity fields or detect a frozen value in repeated
frames. That checksum/counter gap is unchanged and needs separate work.
