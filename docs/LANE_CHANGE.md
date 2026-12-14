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
The pause itself leaves MADS/openpilot engagement and longitudinal control alone.
The **“Lane change paused”** prompt explains what triggered the hand-back.

| Trigger | Prompt detail |
|---|---|
| Opposing steering torque | Steering input: you have control |
| Target blind spot occupied | Blind spot occupied: steer manually |
| Invalid or stale blind-spot data | Blind-spot data lost: steer manually |
| MADS/openpilot disabled or re-enabled | Assist reset: steer manually |
| Strong steering in the committed direction after release | Strong steering: you have control |

“Steering input” describes measured torque. It can occur while settling the wheel
or deliberately interrupting a change. Steer manually until lateral assist resumes.
The reason stays fixed until recovery. For simultaneous triggers, unavailable
blind-spot data takes precedence, followed by occupancy, assist state and steering input.

After five seconds, unless escalation is active, the quiet warning shows
**“Steering paused: steer manually”**. Where visible, line 2 gives the original
cause, for example **“Paused: blind spot occupied”**. The blind spot may have
cleared since the pause began. Escalation shows **“TAKE CONTROL IMMEDIATELY”**
on line 1 and the pause and its cause together on line 2, for example
**“Lane change paused: blind spot occupied”**.

The reason is local to selfdrived. If missing or unknown, the prompt, quiet warning and escalation
keep their generic details (“Steer manually”, “Lane change interrupted” and
“Lane change paused”, respectively).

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
any retained copy cleared while paused. All three pause events are
warning-only and use existing sounds.

## Recovery: settled motion, with lane-boundary clearance

Measured recovery requires signal-off >=1 s, helper/turn desire none, model lane-change
probability <0.02, steeringPressed false, absolute driver torque <1 Nm, fresh BSM
and a clear committed target side. Capacitive touch does not prevent normal recovery when the driver releases
override torque and the plan is settled. Ten distinct fresh model publications must
pass the geometric/command checks. Invalid or repeated publications cannot advance
that counter. Re-engagement does not bypass a latched maneuver's recovery checks within the bounded window below.

## Driver-path release: the resume command must match the driven path

Lateral is held off while paused, so the driver must steer, which the measured path above reads as "not
released"; a turn lane, an unmarked road or a parking lot gives it no lane to measure either. A lane change
interrupted during a slow-down for a turn once left a pause latched for the rest of a drive this way, with the
hands-off siren later sounding at a stop. A pause therefore also ends through the driver's own path, with
hands on the wheel allowed. All of these must hold on every 100 Hz frame across **10 distinct fresh model
publications**:

- both lamps off for >=1 s;
- fresh BSM and **both** blind spots clear (after an interrupted change the vehicle may sit between lanes,
  next to either);
- a fresh model reporting helper and turn desire none and lane-change probability <0.02;
- valid, finite speed of at least **5 m/s**, standstill false, in Drive (below that speed the angle-derived
  curvature is noise and no lane change runs);
- the target controlsd would steer to on the first resumed frame agrees with the curvature controlsd
  attributes to the current steering angle (its VehicleModel with the live steer ratio, stiffness, angle
  offset and roll): |target − driven| · v² <= **0.3 m/s²**, the same lateral acceleration bound the measured
  path applies between command and lane bend. The target is the selected command (the lateral maneuver plan
  when valid, else the model action) shaped as controlsd shapes it before the curvature limits: lane
  centering from its reset state (lateral off resets it every frame, so this is what any fresh engagement
  starts from: nothing with the driver's hands on the wheel, one smoothing step otherwise) and off-track
  compensation, computed by the same `shaped_target` code controlsd runs, then `clip_curvature` from the
  previous target controlsd carries while paused (lateral off resets its target to the measured curvature,
  through the acceleration and curvature clamps). Both the shaped target and that clipped first frame must be
  within the bound, and the clamps must not have acted: the rate limit alone would make the first frame agree
  with almost any command (at 25 m/s a frame may move 8e-5 1/m, 0.05 m/s²), while the acceleration clamp can
  move it away from the driver's path (a 3.5 m/s² bend at 25 m/s is clamped 0.5 m/s² away, and never releases).
  The settings the shaping uses are the ones controlsd publishes each frame as in force for its next control
  update (`carControlSP.laneShaping`; controlsd reads Params after each update and publishes after that, which
  is exactly the frame a resume preview wants), never this process's own read of Params: if that message is
  invalid or stale, lacks the field (an older publisher; Cap'n Proto would read it as all zeros) or is not
  finite, agreement does not accumulate, and a change in the published settings restarts the count, so the
  guard can never approve against settings controlsd no longer uses. The estimate counts only when
  the `vehicleParameters` message is fresh and valid **and** its payload declares itself valid (paramsd sets
  that separately, from the steer ratio, stiffness, offset and roll ranges), with every input finite and
  plausible; a distorted model would make a false path agree with a false command.

This is **bounded agreement, not proof that the command is current**: at 5 m/s the bound admits a 0.012 1/m
difference, at 25 m/s 0.0005 1/m. What it establishes is that resuming cannot steer more than 0.3 m/s² of
lateral acceleration away from the path the driver is already holding, and driver torque still overrides.
A repeated publication, an invalid model or estimator, invalid BSM, an occupied blind spot, a lit lamp or a
disagreeing command resets the count. The measured lane-keeping path remains as the alternative.

**After the release** lateral behaves exactly like an ordinary fresh MADS engagement, with every existing
limit intact (`clip_curvature`, the lateral controller's own limits, the driver's torque), and its first
target is within 0.3 m/s² of the driver's current path. Lane centering then ramps in as it does on every
engagement on every drive; that is standard behaviour and not part of the pause.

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
