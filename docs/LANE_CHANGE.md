# Blinker lane changes

Rivian lane changes require a signal and a fresh directional steering nudge in every
non-Off mode, including stored legacy timer settings. The arming floor remains
20 mph; a 35 mph lane change is supported. Other brands retain their existing
steeringPressed magnitude and 0.30 s confirmation duration.

## Initiation and one-shot behaviour

Rivian confirmation requires raw directional torque above **1.2 Nm** for **two
consecutive 20 Hz samples** (the 0.10 s sample accumulator). This is independent of
steeringPressed debounce. A rise first observed on the signal-on sample may count
that sample; a rise observed before signalling cannot. Pre-held torque must release
below threshold and rise again. Torque after signal-off cannot initiate a change.

The activation is consumed when confirmation arms, including if it is cancelled.
It cannot produce another lane change until both signals have been continuously off
for at least **1.0 second**, followed by a fresh signal activation. A direct side
switch or brief opposite cancellation flash cannot re-arm. A first signalled nudge
into a turn lane can initiate one change; waiting and turning with the same signal
cannot initiate further changes.

Target-side blind-spot and road-edge blocks are absolute. No nudge overrides them.
While blocked, accumulated torque duration is reset. After road-edge clearance, a
held nudge may qualify using only post-clearance samples while the same signal is
still on and BSM is clear. Blind-spot clearance requires release and a new nudge.
Confirmation is cancelled by braking, loss/change of signal, lateral inactivity,
speed below 20 mph, a wheel angle beyond 15 degrees, or qualifying counter-torque.
Rivian counter-torque during confirmation retains its separate 2.0 Nm threshold.

After confirmation, a tap's lamps ending does not abort the manoeuvre. The committed
direction remains available for override detection. Low-speed turn desire and Off
mode retain their separate behaviour. The lane-change helper has a 10 s timeout.

## Driver hand-back and automatic recovery

Clearing DesireHelper does not withdraw an earlier model pulse. Selfdrived therefore
monitors a committed Rivian change at carState cadence (nominally 100 Hz). Any of:

- raw torque at least **1.0 Nm against the committed direction**;
- raw driver torque at least **2.5 Nm in either direction**;
- an occupied target blind spot;

pauses lateral output. The stronger either-direction check matters because the
recorded EPS fault involved torque in the *same* direction as the lane change.
SteeringPressed debounce is not required. The original direction remains tracked
through helper cancellation and signal expiry.

The pause does **not** disengage openpilot or MADS and does not change longitudinal
engagement. The existing “Steering Assist Temporarily Unavailable” warning is shown;
no new alert sound is introduced. Controlsd sets latActive false, resets lateral
controller state, and publishes zero torque, angle and curvature actuators. Rivian
angle/torque requests are deasserted; normal CAN counter/keepalive traffic continues.

Automatic recovery requires all of the following:

- Both signals have been off for at least **1.0 second**.
- Lane-change helper state is off and turn desire is none (therefore desire input
  is none); model lane-change probability is below **0.02**.
- Driver torque is below **1.0 Nm**, and the target blind spot is clear.
- **Ten distinct fresh model publications** meet the plan checks below. Repeated
  reads of one publication cannot advance this counter. Invalid data resets it.

The plan checks require both inner lane-line probabilities at least **0.5**, finite
monotonic geometry spanning the next **two seconds / at least 20 m**, lane width
between **2.6 and 4.5 m**, and the vehicle inside the detected lane with the existing
**1.08 m** vehicle-edge margin. The predicted path must stay within **0.35 m** of the
lane centre, tightened further when necessary to preserve that vehicle margin.
The steering command must agree with the detected lane curvature to within
**0.3 m/s²** of lateral acceleration. This allows curved-road lane keeping while
rejecting a stale command even when the position plan looks centred. The actual
lateral-manoeuvre command is checked when that test input is selected.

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
population has median path-to-lane-centre error about **0.11 m**, versus **1.48 m**
during recorded lane changes. The 0.35 m bound is between those populations; desire,
probability, confidence, command and persistence checks are also required. On a
straight road at 25 m/s, the pending **0.004 m⁻¹** command implies a **2.5 m/s²**
command discrepancy and cannot pass the 0.3 m/s² recovery bound.

The 2.5 Nm stronger-input threshold is 1.34 Nm below the recorded 3.84 Nm fault
magnitude, and 0.35 Nm above the stronger genuine nudge's 2.15 Nm peak. These are
observed margins, not guarantees about every driver or physical EPS response.
