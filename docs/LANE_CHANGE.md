# Blinker lane changes

Rivian changes require a signal and fresh directional nudge in every non-Off mode,
including stored timer settings. The floor is 20 mph; 35 mph is supported. The
**1.2 Nm nudge threshold is provisional pending a labeled drive**.

## Initiation and one attempt per activation

Directional torque must exceed 1.2 Nm for two consecutive 20 Hz samples while the
signal is on. A rise first observed with signal-on may count that sample; pre-held
torque must release and rise again. No pre-signal or post-signal duration counts.
Arming consumes the activation, even if canceled. Both signals must remain off for
one second before a fresh activation can arm again. Opposite cancellation flashes
and short off gaps do not re-arm. The first turn-lane move may start; waiting and
turning on that same signal cannot produce another attempt.

Target road-edge and occupied-BSM flags block starts without a nudge bypass. Blocked
duration is discarded, including a blocked signal-on sample. After edge clearance,
held torque may qualify using only new clear-side samples while still signaled.
After BSM clearance, release and a fresh nudge are required. Confirmation cancels
on braking, loss/change of signal, lateral inactivity, low speed, wheel angle beyond
15 degrees or opposing confirmation torque above 2.0 Nm. A committed change keeps
its original direction and may complete after a tap's lamps end. The helper has a
10-second timeout; low-speed turn desire remains separate.

## Driver hand-back and visible pause

The guard tracks a direction from a lane change this system actually started
(the helper's starting/finishing state). Model desire probability alone never
creates a pause or a disengaged pending guard. A latched direction survives
helper cancellation and disengagement/re-engagement until the plan settles.

Opposing torque >=1.0 Nm needs five consecutive 100 Hz samples, armed from the
start. Interrupted spikes reset the counter. Same-direction >=2.5 Nm takeover
arms only after the starting nudge releases below 1.2 Nm in the committed direction
for 30 consecutive samples (0.3 s). Thus firm 2.0/2.5/3.0/4.0 Nm starting nudges do
not cancel themselves, while a later takeover still pauses output.

A hand-back pauses steering: latActive is false, torque/angle/curvature actuators
are zero, controller memory is reset, and Rivian steering requests are released.
MADS/openpilot engagement and longitudinal control remain enabled. The on-screen
state says **“Lane change paused / Steer manually.”**

The existing take-control presentation/sound is used only when all are true:

- The pause has lasted at least **3 seconds since pause onset**.
- Both blinkers are off.
- For at least **2 consecutive seconds**, steeringPressed is false and absolute
  driver torque is below 1.0 Nm.

An actively steering driver gets the normal pause warning, not the siren. Driver
input immediately removes any retained critical alert from the alert manager;
its normal four-second display minimum cannot keep sounding after input returns.
Normal recovery clears the pause and prevents escalation. Both pause events are
warning-only and use existing sounds.

## Recovery: settled motion, with lane-boundary clearance

Recovery requires signal-off >=1 s, helper/turn desire none, model lane-change
probability <0.02, steeringPressed false, absolute driver torque <1 Nm, fresh BSM
and a clear committed target side. Ten distinct fresh model publications must
pass the geometric/command checks. Invalid or repeated publications cannot advance
that counter. Re-engagement does not bypass a latched maneuver's recovery checks.

The next two seconds / at least 20 m must have finite monotonic geometry, inner
lane confidence >=0.5 and lane width 2.6–4.5 m. Both the actual vehicle at x=0 and
the entire sampled predicted path must preserve the existing **1.08 m vehicle
margin inside the lane boundaries**. A vehicle straddling a line cannot resume.

Recovery does **not** require the path to be within 0.35 m of the lane center.
A steady 0.4 m offset can recover. Instead, the path's offset relative to the lane
center is differentiated over nine spatial samples. Its maximum speed-scaled
slope must be <=**0.25 m/s**, and its curvature difference must imply <=**0.3 m/s²**
lateral acceleration. Speed is floored at 5 m/s for these checks. The command's
curvature must also agree with the detected lane bend within **0.3 m/s²**. This
rejects continuing sideways motion and stale commands while allowing steady
lane-keeping offsets and curves. The ten-frame persistence check is additional.

At 25 m/s the stale 0.004 m^-1 straight-road command implies 2.5 m/s² discrepancy
and cannot resume, even with a centered or steady-offset position plan. Uncertain
geometry can prolong a pause; hands-off escalation remains the backstop. See the
[generated replay and threshold evidence](LANE_CHANGE_REPLAY.md) for distributions
and limitations. No engagement action is needed after recovery passes.

## Factory BSM, separate freshness, and limitations

Factory BSM comes through the xnor longitudinal harness forward:
BSM_BlindSpotIndicator_Fwd (0x1350, bus 1), decoded by carstate_ext when
LONGITUDINAL_HARNESS_UPGRADE is configured. Values 1 (object detected), 2 (active
warning), and conservatively any other nonzero value set the corresponding flag.

**BSM lighting on the target side mid-change PAUSES steering. There is no automatic
return-to-lane maneuver: the driver must steer.** This also applies after the
helper cleared or tap lamps ended while a maneuver's direction remains latched.
A true target flag is an unconditional software block; it is not a guarantee of
factory sensor accuracy.

BSM timing is excluded from the parser's aggregate canValid checks. A separate
seen/timestamp check requires at least one forward frame and age <=0.5 s. It is
published as carStateSP.bsmValid, defaults false, and is checked with that message's
own validity/liveness by both model daemons and selfdrived. It is explicitly
excluded from their global engagement-health checks. Missing/stale BSM blocks
lane-change starts and pauses a latched change, but **does not disengage openpilot,
block engagement or stop ordinary lane keeping**. The warning says **“Lane change
blocked / Blind-spot data unavailable.”** Other genuine CAN faults retain their
normal behavior. An absent/unconfigured forward cannot authorize lane changes.

The park parser still decodes the factory values; no CAN checksum/counter algorithm
changes are included. Rivian integrity handling in opendbc/can/dbc.py is registered
for primary-actuator CAN, not park-assist CAN. Fresh timestamps do not validate
those integrity fields or detect frozen values in repeated frames. That limitation
needs separate work. BSM availability alone cannot establish detection accuracy.

## Non-Rivian changes relative to main

Main had no 0.30 s nudge hold. This PR adds a fresh-directional 0.30 s
steeringPressed hold for other brands, without the Rivian raw torque threshold.
Their timer modes remain available without a nudge. Shared changes consume one
attempt per activation, require one second off to re-arm, remove the road-edge
nudge bypass, reset blocked duration and require a new nudge after BSM clearance.
Confirmation cancels on direction loss/change, opposing steeringPressed torque
or braking in NUDGE mode; starting changes cancel on opposing torque or low speed.
Completion returns to off instead of repeating on a persistent signal. The raw
hand-back, output pause and separate BSM-freshness requirement are Rivian-only.
