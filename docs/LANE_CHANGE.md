# Blinker lane changes

Rivian changes require a signal and directional nudge in every non-Off mode,
including stored timer settings. The floor is 20 mph; 35 mph is supported. The
**1.2 Nm nudge threshold is provisional pending a labeled drive**.

## Initiation and one attempt per activation

Fresh directional torque must exceed 1.2 Nm for two consecutive 20 Hz samples while
the signal is on. A rise first observed with signal-on may count that sample.
Pre-held torque can qualify without release, but must remain above the threshold
for 0.3 seconds after signal onset, measured only while the target side is clear.
That signal onset must occur while lateral control is already active. Engaging
with a signal already on (or switching it on at engagement) cannot authorize a
held nudge; a fresh nudge after engagement still works. No pre-signal or
post-signal duration counts. Releasing before confirmation returns to the fresh
nudge rule.
Arming consumes the activation, even if canceled. Both signals must remain off for
one second before a fresh activation can arm again. Opposite cancellation flashes
and short off gaps do not re-arm. The first turn-lane move may start; waiting and
turning on that same signal cannot produce another attempt.

Target road-edge and occupied-BSM flags block starts without a nudge bypass. Blocked
duration is discarded, including a blocked signal-on sample. After edge clearance,
an eligible nudge may remain held and qualify using only new clear-side samples
while still signaled; a pre-held nudge still needs the full 0.3 seconds. Edge
clearance cannot authorize held torque from an engagement with an existing signal.
After BSM clearance, release and a fresh nudge are required. Confirmation cancels
on braking, loss/change of signal, lateral inactivity, low speed, wheel angle beyond
15 degrees or opposing confirmation torque above 2.0 Nm.

For a Rivian start authorized by a pre-held nudge, the 15-degree wheel-angle abort
remains armed through the first 0.5 seconds of laneChangeStarting, even if torque
releases or the tap's lamps end. This rejects a developing intersection turn;
a sub-10-degree lane-change wheel profile can continue normally. Fresh-nudge starts
retain their existing behavior: the angle guard applies before confirmation only.
A committed change keeps its original direction and may complete after a tap's
lamps end. The helper has a 10-second timeout; low-speed turn desire remains separate.

## Driver hand-back and visible pause

The guard tracks a direction from a lane change this system actually started
(the helper's starting/finishing state). Model desire probability alone never
creates a pause or a disengaged pending guard. A latched direction survives
disengagement/re-engagement until the plan settles. An unpaused maneuver releases its direction and takeover
counters as soon as the helper is off and lane-change probability is below 0.02, including while low-speed
turn desire is active (the model's lane-change probability drops to about zero when the turn pulse arrives).
Ordinary curve torque or later BSM cannot act on a completed maneuver. A new start gets a fresh release-to-arm
latch. Paused or disengaged maneuvers keep strict geometric recovery, including turn desire none.

With LaneTurnDesire ON and LaneTurnValue set to 19 mph, a lane change cut short below 19 mph releases the
guard at turn onset. This is release 2 behavior, about 0.5–3 seconds earlier than with LaneTurnDesire OFF.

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
  driver torque is below 1.0 Nm, absolute wheel rate is below 5 degrees/s, and no fresh capacitive wheel touch is detected.
- Throughout those 2 seconds MADS (or openpilot) is enabled and the vehicle is moving in Drive with a
  valid, finite speed of at least **2.5 m/s** and standstill false. The hands-off counter resets, not
  merely pauses, at a stop, while creeping, in Park, Neutral or Reverse, without a valid speed, or with MADS
  off, so moving off again needs a fresh two seconds without hands. A stop downgrades the siren at once and
  drops its retained alert-manager entry.

An actively steering driver gets the normal pause warning, not the siren. Driver
input immediately removes any retained critical alert from the alert manager;
its normal four-second display minimum cannot keep sounding after input returns.
Wheel motion or fresh capacitive touch also resets the hands-off counter. Wheel touch uses the original
SCCM_WheelTouch on bus 0, comparing capacitance with 90% of calibration, matching the existing Rivian
controller. Its own 0.5-second freshness flag is published through carStateSP; stale, unavailable or invalid
touch falls back to torque and wheel rate. No bus-2 synthetic hands-on frame counts. The 5 degrees/s bound is
below the measured 13.8 degrees/s median during the reviewed manual unwind; combined touch and motion reject
every hands-off sample in that window. This is an escalation backstop, not a guarantee of hand detection.

Normal recovery clears the pause and prevents escalation. The BSM-unavailable start warning is suppressed and
any retained copy cleared while paused. Both pause events are
warning-only and use existing sounds.

## Recovery: settled motion, with lane-boundary clearance

Measured recovery requires signal-off >=1 s, helper/turn desire none, model lane-change
probability <0.02, steeringPressed false, absolute driver torque <1 Nm, fresh BSM
and a clear committed target side. Capacitive touch does not prevent normal recovery when the driver releases
override torque and the plan is settled. Ten distinct fresh model publications must
pass the geometric/command checks. Invalid or repeated publications cannot advance
that counter. Re-engagement does not bypass a latched maneuver's recovery checks within the bounded window below.

## Bounded ends: every pause is escapable

Lateral is held off while paused, so the driver must steer, which the measured path reads as "not released";
a turn lane, an unmarked road, a parking lot or a stop never satisfies its geometry. The 2026-12-12 drive
latched a pause this way and kept it for the rest of the drive, with the hands-off siren firing at a stop.
A pause therefore also ends, always with both lamps off for >=1 s and the committed target side clear, when
any of these holds:

- **Manual driving:** the pause is at least **5 s** old and a fresh model reports helper and turn desire none
  with lane-change probability <0.02. The helper is off while lateral is inactive, so the lane change cannot
  restart; the model's own prediction of the interrupted change decays within about a second of the cancel.
- **A stop:** carState standstill has held for **1 s** and the fresh model reports the maneuver over (a stale
  or invalid model cannot keep a stop paused).
- **A deliberate MADS off/on** with the lamps off, once the model reports the maneuver over. A cycle while the
  model still predicts the change re-pauses as before.
- **The cap:** the pause is **30 s** old, whatever the model reports.

Park or Reverse ends a pause outright: nothing is mid-maneuver. A lit turn signal or an occupied target blind
spot blocks every end except that gear change, so there is no automatic resume into an occupied lane and no
resume under a signal. Resuming lateral through a bounded end is the ordinary engagement path: controlsd
restarts from the current curvature under the usual rate limits, so no stale lane-change command is replayed.
The properties "no permanent latch once the lamps are off and the target side is clear" and "no end under a
lamp or into an occupied target side" are tested over randomized input streams, and the incident's recorded
100 Hz inputs are replayed in `tools/rivpilot/tests/test_lane_change_pause_bound.py`.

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

Other brands retain their 0.30-second directional steeringPressed hold, without
the Rivian raw torque threshold or wheel-angle calibration. Pre-held torque is
eligible only when signal onset occurs while lateral control is already active;
a fresh nudge remains available after engagement with an existing signal.
Their timer modes remain available without a nudge. Shared behavior consumes one
attempt per activation, requires one second off to re-arm, blocks road-edge nudge
bypasses, resets blocked duration and requires a new nudge after BSM clearance.
Edge clearance can resume an eligible held nudge using only newly clear samples;
it cannot restore eligibility lost to BSM or create a held-nudge gesture at engagement.
Confirmation cancels on direction loss/change, opposing steeringPressed torque
or braking in NUDGE mode; starting changes cancel on opposing torque or low speed.
Completion returns to off instead of repeating on a persistent signal. The raw
hand-back, output pause and separate BSM-freshness requirement are Rivian-only.
