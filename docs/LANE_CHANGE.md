# Blinker lane changes

RivPilot allows one attempt per signal activation, including timer modes. After an
attempt completes, times out, or is canceled, both blinkers must remain off for at
least **1.0 second**, followed by a new signal activation, before another attempt.
Canceling the confirmation stage consumes the activation too. Hazards, switching
sides, briefly dropping lateral control, and brief signal gaps do not reset it.
A gap cancels the current attempt; it does not resume automatically.

In Nudge mode, signal first, then deliberately apply torque toward the desired lane
for **0.30 seconds**. Rivian requires **more than 3.0 Nm**; other brands retain their
existing `steeringPressed` threshold, with the new release/rising-edge and duration
requirements. If qualifying torque is already held when signaling, release it below
threshold and apply it again. Both modeld implementations pass the vehicle brand.

Blindspot and detected road edges block both nudge and timer initiation. A nudge
held through a block is discarded: release and nudge again after it clears. The
previous edge override was explicit upstream behavior in commit `a06366ce9`
("decouple RELC from BSM blocking, allow nudge override"), with tests but no stated
vehicle/controller requirement for the override. RivPilot removes that override.
This does not recognize double-yellow lines or guarantee an adjacent lane exists;
road-edge detection remains the existing model-derived input.

Driver torque against the selected direction, with `steeringPressed`, cancels the
confirmation or active attempt on the next model update (nominally 50 ms). Rivian's
existing steering-pressed debounce still applies before this input reaches the
helper. Loss of lateral activity, signal cancellation/direction change/hazards,
speed below 20 mph, and the existing 10-second timeout also cancel the attempt.

After changing into a turn lane, leaving the blinker on cannot request another lane
change while slowing or waiting. The existing low-speed turn desire still operates
(including its configured threshold and blindspot handling). Off (`-1`) continues
to disable lane changes without disabling turn desire. Timer modes keep their
existing timer/brake rules; they do not require a nudge.

## Threshold evidence and limits

The initial Rivian threshold is deliberately conservative, not a universal measure
of driver intent. Two archived incident routes supplied 19,223 carState samples
with lateral active, speed at least 50 mph, neither blinker on, and absolute wheel
angle below 10 degrees. These are a non-turn highway **proxy**, not hand-labelled
resting-hand ground truth. At approximately 100 Hz:

| Route label | Samples | Approx. seconds | Median absolute Nm | p95 | p99 | Maximum |
|---|---:|---:|---:|---:|---:|---:|
| c | 9,785 | 97.85 | 0.10 | 0.35 | 0.59 | 1.73 |
| d | 9,438 | 94.38 | 0.07 | 0.29 | 0.74 | 1.54 |

Percentiles use sorted sample index `floor((n-1)*q)`. The earlier archive turn-peak
scan reported median 1.58 Nm and p95 2.79 Nm; those are turn **peaks**, not sample
percentiles, and are not interchangeable with the highway table. The 3.0 Nm
threshold exceeds both observed highway maxima and that reported turn p95. The
fresh edge plus 0.30-second hold rejects brief spikes and already-held torque.
Historical light highway nudges below 3 Nm will now require more deliberate input.
These observations do not establish driver comfort or closed-loop road safety.

The two routes' decoded carState blinkers remain continuously true throughout
signal windows, rather than following lamp flash phases. The minimum all-off gap
is 0.0994 seconds between opposite-side signals; the next shortest is 1.6035 seconds.
The 1-second reset therefore merges that rapid side switch intentionally, and also
protects against short signal gaps on other platforms.

## Regression evidence

Small CSV fixtures in `tools/rivpilot/tests/lane_change_fixtures` contain only speed,
blinkers, driver torque/pressed, BSM, brake, lateral activity, lane-change probability,
and edge flags. No GPS, absolute times, route identifiers, video, or device identity
are included. Each row uses the latest carState/carControl/edge values at a recorded
modelV2 update; probability is the sum of left/right lane-change desire probabilities.
Replay runs at the helper's nominal 20 Hz. Segment boundaries are kept contiguous.

| Fixture | Window (segment + seconds) | Rows | Base arms / starts | New arms / starts |
|---|---|---:|---:|---:|
| c3_4 | c: 3 +43 through 4 +18 | 700 | 4 / 4 | 1 / 0 |
| c9 | c: 9 +6 through +38 | 640 | 1 / 1 | 1 / 0 |
| d6_7 | d: 6 +39 through 7 +15 | 720 | 4 / 2 | 1 / 0 |
| d10 | d: 10 +39 through +58.5 | 390 | 3 / 2 | 1 / 0 |

The baseline regression loads exact source snapshots of the two modules from public
git commit `35dffca2d71d482d6c705aeb18e5b4fa6eb0e44b`, stored beside the CSV fixtures
as `base_desire_helper.txt` and `base_auto_lane_change.txt`. They preserve the original
license notice and require no git history when running the tests.
Both baseline and branch execute the real helper and auto-lane-change controller;
only parameter storage is replaced. Recorded model probabilities cannot predict
feedback from different desires: this is input replay, not a closed-loop simulation.
Zero starts reflects the combined threshold, fresh-nudge, counter-torque and one-shot
rules; it is not proof that a threshold alone distinguishes every resting hand.

Synthetic tests cover left/right deliberate starts in 0.30 seconds, resting torque,
already-held torque, short pulses, BSM/edge blocking, blocked-nudge release, every
timer mode, cancellation/timeout/completion, signal gaps, hazards, and a lane change
followed by stopping and a low-speed turn with the signal held. Device validation
and a safety-impact review remain required before deployment; no device changes or
road experiments are part of this patch.
