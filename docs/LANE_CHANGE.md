# Blinker lane changes

RivPilot allows one attempt per signal activation, including timer modes. After an
attempt completes, times out, or is canceled, both blinkers must remain off for at
least **1.0 second**, followed by a new signal activation, before another attempt.
Canceling confirmation consumes the activation too. Hazards, lateral dropouts and
brief signal gaps do not reset it. Switching sides therefore requires both signals
off for 1 second and a new stalk activation; switching directly does not re-arm.

In Nudge mode, signal first, then apply torque toward the desired lane for **0.30
seconds**. Rivian requires **more than 2.0 Nm** (`RIVIAN_NUDGE_TORQUE`): six consecutive
20 Hz raw torque samples, independent of `steeringPressed`. If qualifying torque is
already held when signaling, release below threshold and apply again. Other brands
retain their `steeringPressed` magnitude calibration with the fresh-edge/hold rules.
Both modeld implementations pass the brand.

While awaiting confirmation, **Rivian wheel angle beyond +/-15 degrees**
(`RIVIAN_LANE_CHANGE_MAX_ANGLE`) consumes the activation in all lane-change modes.
This prevents a hand turn from becoming a confirmation nudge. This platform-specific
angle calibration is not applied to other brands. In Nudge mode, pressing the brake
also consumes confirmation, on every brand. Signal/nudge before braking, or release
the brake and cycle the signal before trying again. Braking after a confirmed change
does not invoke this new confirmation rule. Timer modes keep their existing brake
latch (braking inhibits the timer); they do not require a nudge.

Blindspot and detected road edges block both nudge and timer initiation. A nudge
held through a block is discarded: release and nudge again after it clears. The
previous edge override was explicit upstream behavior in commit `a06366ce9`, with
no stated vehicle/controller requirement for it. RivPilot removes that override.
This does not recognize double-yellow lines or establish that an adjacent lane is
legal or available; road-edge detection remains the existing model-derived input.

Counter-torque with `steeringPressed` clears the helper's state on the next model
update (nominally 50 ms). During Rivian confirmation it must additionally exceed
2.0 Nm against the selected direction, so a -1.25 Nm resting hand does not consume
left confirmation. Once started, the original `steeringPressed` magnitude and sign
check applies (Rivian's approximately 1 Nm debounce). Other ports retain that check
in both states. Signal loss/direction change, hazards, lateral inactivity, speed
below 20 mph, and the existing 10-second timeout also clear the state.

**Clearing the state clears the UI and prevents another pulse; it cannot stop a
maneuver the model has already been pulsed into.** Both modeld implementations send
a rising-edge desire pulse. Returning to `off` does not withdraw an earlier pulse
or cancel the model's trajectory. The driver must take control as with the base
hand-back behavior. In modeld_v2, **Blendful** becomes eligible when desire is `none`
and the helper state is `off`, even if the model is still changing lanes. If enabled,
it can then apply lane-centering blending; its swerve trust logic still applies.
The `Blendful` parameter defaults **off**. This patch does not change that interaction.

After changing into a turn lane, keeping the blinker on cannot request another lane
change while slowing or waiting. Low-speed turn desire retains its configured speed
threshold, blindspot handling and pulse suppression. Off (`-1`) still disables lane
changes without disabling turn desire.

## Calibration: sustained torque, not peaks

The two archived routes were decoded directly from rlogs at every modelV2 update,
using latest carState, carControl and edge inputs. The detector statistic is the
minimum **signed, in-direction torque in six consecutive model samples**. A threshold
must be strictly below that level for all six samples to qualify, and a release must
precede the rise after signaling. Data are limited; these are proxies for intent,
not a validated driver-intent classifier or a road-safety guarantee.

For the conservative resting/approach proxy, select lateral-active samples at least
50 mph and wheel angle at most 15 degrees. Exclude the two known genuine highway
changes (route d, segment 8, +19..25 and +53..59 seconds). **Include signaled approaches**
to avoid hiding the incident's resting-hand confirmation. Evaluate both possible
nudge directions without a signal, and only the signaled direction with a signal.
Windows must have six consecutive eligible samples; nonpositive levels count as zero.
Percentiles use sorted index `floor((n-1)*q)`. The population conservatively includes
already-held windows; crucially, its worst window also has a fresh post-signal rise.

| Route | Directional six-frame windows | Median Nm | p95 | p99 | Maximum |
|---|---:|---:|---:|---:|---:|
| c | 4,093 | 0.00 | 0.07 | 0.41 | 1.73 |
| d | 4,151 | 0.00 | 0.03 | 0.09 | 1.30 |

The worst window is the unwanted signaled approach in c segment 3, ending at +48.17.
It rises after signaling from 0.13 Nm. Restricting the sample to *no blinker* would
misleadingly lower the maximum to 1.21 Nm (already held at engagement), or 0.73 Nm
with a preceding release. A 1.4 Nm candidate passed that narrow calibration but
reintroduced the unwanted approach start in replay; it was rejected.

The chosen engineering margin is **at least 10% above the conservative sustained
maximum**, with settings in 0.1 Nm increments. The lowest such setting is **2.0 Nm**:
`ceil(1.73 * 1.10 / 0.1) * 0.1`, a **0.27 Nm / 15.6% margin**. The 10% margin and
0.1 Nm increments are explicit calibration choices, not statistically established
bounds on future driver input. The maximum eligible approach survives the same
fresh-edge qualification the detector uses, so the margin is not just over peaks
or pre-held torque. No threshold can separate these recordings perfectly:

| Genuine change | 100 Hz peak Nm | 20 Hz peak Nm | Best six-frame level Nm | Wheel-angle maximum | New start? |
|---|---:|---:|---:|---:|---|
| d segment 8 +21 | 2.15 | 1.98 | 1.66 | 9.1 degrees | No |
| d segment 8 +54.7 | 1.33 | 1.26 | 0.80 | 9.5 degrees | No |

Both recorded nudges are already above 1 Nm at signal onset. Their best sustained
levels are below the signaled-approach maximum. At 2.0 Nm they require over **20.5%**
and **150%** more sustained torque respectively, applied freshly after signaling.
The first already has enough instantaneous peak, but not enough duration. This is
less effort than 3.0 Nm, but neither historical nudge passes unchanged. Synthetic
fresh 2.1 Nm left/right nudges confirm in 0.30 seconds. Choosing a lower threshold
just to accept these recordings would knowingly restore an unwanted start.

## Angle and brake evidence

Genuine highway lane-change wheel angles peak at 9.1 and 9.5 degrees in raw 100 Hz
carState. The **15-degree** gate leaves **5.5 degrees** above their maximum. In the
hand-turn fixture (fresh activation at c segment 4 +6.5), angle exceeds 15 degrees
at +9.521 (16.7 degrees), before the 2.0 Nm six-frame hold completes at +9.621
(21.5 degrees): a two-frame / 0.10-second lead. The proposed 20-degree cutoff would
have been too late with the rejected 1.4 Nm candidate, whose hold completed at
+9.571 while the angle was only 19 degrees. These data motivated the tighter gate;
they do not guarantee separation on every curve or vehicle. Tight curves can cancel
confirmation and require a new activation.

Both genuine highway changes have no brake input. The incident approaches include
braking before hand turns, so consuming a brake press during confirmation adds an
independent intent check. It does not catch every turn: the fresh c4 fixture has no
brake input and relies on the angle gate, not a coincidental counter-torque cancel.
The tradeoff is deliberate: a lane change still awaiting confirmation while braking
requires brake release and a fresh signal activation.

Decoded carState blinkers remain asserted through their lamp flashes. The minimum
all-off gap is 0.0994 seconds between opposite-side signals; the next is 1.6035
seconds. The 1-second reset intentionally groups the rapid side switch.

## Regression evidence

Fixtures contain only speed, blinkers, driver torque/pressed, **steering angle**,
BSM, brake, lateral activity, lane-change probability and edge flags. No GPS,
absolute times, route/device identity or imagery are public. Existing fixture
inputs are unchanged except for adding the recorded angle. Probability is the sum
of left/right lane-change desire probabilities, not the maximum desire probability.
Replay uses nominal 20 Hz updates, with segment boundaries contiguous.

| Fixture | Window (segment + seconds) | Rows | Main arms / starts | New arms / starts |
|---|---|---:|---:|---:|
| c3_4 | c: 3 +43 through 4 +18 | 700 | 4 / 4 | 1 / 0 |
| c9 | c: 9 +6 through +38 | 640 | 1 / 1 | 1 / 0 |
| d6_7 | d: 6 +39 through 7 +15 | 720 | 4 / 2 | 1 / 0 |
| d10 | d: 10 +39 through +58.5 | 390 | 3 / 2 | 1 / 0 |
| c4_turn | c: 4 +6.5 through +13, fresh helper | 130 | — | 1 / 0 |
| d8_first | d: 8 +19 through +25 | 120 | — | 1 / 0 |
| d8_second | d: 8 +53 through +59 | 120 | — | 1 / 0 |

Full-route replay, with physical signal activations grouped by the 1-second reset
(including low-speed/inactive signals), and actual helper arm transitions separately:

| Route | Model rows | Signal activations | Main arms / starts | Prior PR arms / starts | Fix arms / starts |
|---|---:|---:|---:|---:|---:|
| c | 13,560 | 8 | 5 / 5 | 2 / 0 | 2 / 0 |
| d | 15,098 | 10 | 11 / 6 | 6 / 0 | 6 / 0 |

Main starts both genuine highway changes; prior PR and this fix start neither.
Full-route counts use actual modelV2 messages from rlogs, not the 100 Hz carState CSV
whose model fields were forward-filled. Calling the helper for each such CSV row
would advance its timers five times too fast. Likewise, the maximum desire probability
is not a substitute for the sum of lane-change probabilities.

The committed baseline module snapshots are byte-identical to main `0580b2a4f`
(the original snapshots came from `35dffca2d`). Both implementations execute real
helper/controller code with isolated parameter storage. Recorded probabilities do
not reflect feedback from altered desires: this is input replay, not closed-loop
vehicle simulation. Synthetic tests isolate turn-angle, brake, confirmation counter
magnitude, and nudge direction independently of the abort rule. Device validation
and independent safety-impact review remain necessary before deployment.
