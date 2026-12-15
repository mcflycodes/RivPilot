# Speed Limit Assist on Rivian

**Driver assistance only. Watch the actual road signs and vehicle behavior. Be ready
to brake or take over. Fresh map data can still contain an incorrect speed limit, and
the truck's camera can misread a sign or read one that does not apply to you.**

RivPilot enables automatic Speed Limit Assist (SLA) in the supported Rivian control
configuration. Build 4 treats the driver's selected cruise speed as a ceiling:

- Qualified limit: `min(selection, limit + offset, vehicle ceiling)` with the default
  [set speed ceiling](#set-speed-ceiling), Always. The limit is the
  truck's camera sign reading while it has a sound one, otherwise the map limit
  ([camera priority](#camera-priority)).
- No limit known: use the selection.
- Data loss: retain the limit-derived target, capped by the current selection at use time.
- Forced slowdown, lead braking, stops and curve constraints still win.

The +/− buttons and Resume change the ceiling without disabling Assist. To drive
above a freshly qualified limit plus offset, disable Assist or use the accelerator. A target is not
a guarantee of actual vehicle speed. From Build 11, the [set speed ceiling](#set-speed-ceiling)
setting decides whether Assist may exceed the selection: Always (the default) never allows it;
Highways and Never can. With those two, the opt-in
[sign-confirmed raise](#build-6-sign-confirmed-raise-opt-in) from Build 6 makes exceeding it need
a sign confirmation.

## Settings

While parked, use the settings surface for your device:

| Device | Where to change mode and offset |
| --- | --- |
| comma four (mici UI) | Use sunnylink's **Cruise → Speed Limits → Speed Limit Settings**. This UI has no on-device SLA mode or offset panel. |
| comma 3X (tici UI) | On the device, open **Cruise → Speed Limit**. The same sunnylink settings also work. |

For sunnylink, the device must be awake, online, running this version of RivPilot,
and connected to your sunnylink account. In **Speed Limit Assist Mode** (`SpeedLimitMode`),
select **Assist**. Set **Speed Limit Offset Type** (`SpeedLimitOffsetType`) to
**Percentage**, then **Speed Limit Offset Value** (`SpeedLimitValueOffset`) to **15**.
On the tici panel, select **Assist**, choose **%** under **Speed Limit Offset**, and
set the offset value to **15**. The local tici panel does not require sunnylink or internet.
Assist requires longitudinal control or Intelligent Cruise Button Management (ICBM).

The sunnylink website only allows changing the mode, source (`SpeedLimitPolicy`),
offset type and offset value while parked (the device reports offroad). The website
enforces this restriction using the device-provided schema; the device's remote
settings API does not enforce it. The device's own tici Speed Limit panel has no
parked gate. Always park before changing these settings on either surface.

This is the configuration covered by this fork's tests. With the default set speed ceiling, the target is the minimum of the selection, accepted limit × 1.15, and car/model ceiling below.
Other offsets are configurable. The shipped parameter defaults are Information mode,
offset Off and value 0; the tests do not change those defaults.

To disable automatic speed changes, choose **Warning** or **Off** in the same Speed Limit
mode control. Warning retains limit information/warnings; Off disables the speed-limit
feature. Do not operate settings while driving. Changing modes is not a substitute for
immediate driver intervention when behavior is wrong.

## Safety boundary and supported configuration

RivPilot automatic following is limited to Rivian with openpilot longitudinal control,
PCM cruise and PCM cruise-speed handling. Other configurations retain upstream confirmation
behavior; they do not receive RivPilot's automatic confirmation or raising cruise source.
The final Assist target cannot exceed the lower of Rivian's 85 mph maximum and
openpilot's V_CRUISE_MAX (145 km/h). The configured offset is bounded to −30 through +30 (percent or
display-speed units, depending on offset type); invalid settings use bounded defaults.
The offset target is floored at the lower of the raw sign and 8.33 m/s, so an offset
cannot command a stop or lower an already-low sign further.

Warning/Off still run the resolver for display data. Inputs and runtime params are validated
in those modes too. Resolver/Assist exceptions are logged and contained inside the planner;
Assist becomes inactive and the fallback is the driver's selection or lower. Map bridge
exceptions invalidate the message and reset freshness observation, then retry on a later
tick. A failed invalidation send is contained too; consumer expiry still applies. Repeated
tracebacks are limited to once every 30 seconds per subsystem context and exception type;
failure containment runs on every frame. During loss, assist.vTarget reports the effective
retained/selection target, rather than a maximum-speed placeholder.
mapd_manager remains subject to process-health monitoring: genuine process death is not ignored.

## Freshness, loss and driver controls

The source, sign and offset target must agree continuously for two seconds before
application. A sign, source or offset change restarts qualification in either direction.
The previous qualified limit remains for a fixed two-second grace after its last
qualified observation. An uninterrupted nonzero change anchors grace at the first
replacement frame, so its two-second hold completes without a loss frame. Returning
to the same qualified limit after a timing gap within grace reuses its qualification
while live. Explicit zero roads, invalid maps and GPS loss still require full
qualification. The
original loss deadline remains fixed until two continuous seconds of recovery. A
second interruption after that deadline loses the limit. Flickering returns cannot
renew that deadline. Sign-confirmed authority remains cancelled throughout grace,
even while ordinary SLA reuses the same qualification; it can return only after
two continuous fresh seconds and valid camera agreement. After grace,
the last authorized target persists, capped by the selection, until a qualified map
limit replaces it, the driver releases the held cap as described below, Assist is disabled,
or longitudinal control disengages.

While a cap is HELD with no live replacement/recovery candidate during grace, or
after its applied limit is lost, a new accelCruise action or selection increase
releases it only when the selection is above the cap. A press at or below the cap
does not release it. A live nonzero transition or same-limit recovery keeps its cap. The target and HUD then follow the
driver's selection until a fresh limit qualifies. Minus/decel and no input do not
release it. A freshly qualified limit cannot be released this way, and a retained
button message is not a new action. Releasing a HELD cap also cancels sign-confirmed
authority and inhibits the camera reading present at the release. A fresh qualified
map limit restores ordinary SLA; sign-confirmed authority additionally needs the
existing distinguishable-camera-evidence re-arm rule. Lead, stop and curve constraints still apply.
Stalk-bound frames remain attributed to cruise; SLA owns a frame only when its
limit-derived cap binds or ties cruise.

Selection changes apply immediately, including Resume and delayed button echoes. Re-engagement uses the selection until a current
candidate qualifies; observation can continue while disengaged. An already-qualified
cap applies on the very first Resume frame, without the disabled-state guard delay. Car-sourced limits
can only tighten the previously authorized target, since current CAN reception does
not establish a fresh sign observation. The exception is the supported Rivian in Assist mode:
a camera reading accepted by [camera priority](#camera-priority) is published as the car
source and replaces the authorized target like a map limit, up to the selection or, where the
[set speed ceiling](#set-speed-ceiling) allows it, above it.

A contained resolver/Assist fault also retains the previous target capped by the
selection. It requires fresh qualification before map authority returns. A sustained
loss produces one four-second notification and an optional single chime per episode.
The comma-four HUD keeps the set-speed box up while Assist applies. The big number is
always your own selection; while openpilot longitudinal control is active
(`carState.cruiseState.enabled`, `selfdriveState.active` and `carControl.longActive` without an
override) and the planner's effective target is at least 1 mph away from it, a line under the
box shows that target. A Speed Limit Assist target names the qualified limit the planner publishes
(`appliedLimit`) and, when it rounds differently, the target the planner publishes beside it in
brackets: `LIMIT 75 (81)`, `LIMIT 25 (29) HELD` through grace or retention, `SIGN 40 (46)` for a
sign-confirmed limit, or just `LIMIT 75` when the target reads the same as the limit. The line is
visible exactly when it was before this naming, with one addition: a fresh (not stale), active
limit also shows when its target is within 1 mph of your selection. That line is yellow while the
target is below your selection by any amount (beyond float32 precision) or a reported sign raise
is above it, and a neutral `LIMIT 75` when the target is your selection, or the planner's own
85 mph ceiling when your selection is at or above it: the limit is not lowering the speed. A target
above your selection without a reported raise adds nothing, and a line that was already shown
for one keeps its old, unnamed wording. At a
75 mph limit under an 85 mph selection that gives Aggressive a neutral `LIMIT 75`, Standard a
yellow `LIMIT 75 (81)` and Relaxed a yellow `LIMIT 75`. The line shows only what the planner
publishes: it never names or infers an offset. The limit is named only when every field it
depends on is a real value of its type (`effectiveTargetValid`, `stale`, `active`, `signConfirmed`
and `signConfirmedRaise` booleans; `baseTarget`, `appliedLimit` and `vTarget` finite positive
floats, never strings); otherwise the line is the target alone, exactly as before. A curve or map
cap keeps its own `CURVE` or `MAP` line, and one whose target cannot be read shows nothing rather
than the Assist's. A zero or invalid target, an ACC cancel, a stale limit within 1 mph, or a
planner frame from before your last set-speed change shows no line.
The display uses the planner's
published data (`finalLimiter.baseTarget` and `baseSource`, with Assist's `stale` and
`signConfirmed`, and Assist's own target when the final limiter is absent), not a new candidate.

On the comma four, a line that names a limit (`LIMIT` or `SIGN`) is shown as a **speed-limit sign** in the
top right of the road view instead, just left of the status dot and level with its highest position: a
white US plate (SPEED LIMIT over the number) in mph, a round red-ring sign in km/h. The sign follows the
line exactly. It appears when that line would, and shows the qualified limit. A yellow badge beside it
shows the planner's target (`81`) exactly when the line would be yellow: a real cap below your selection,
or a reported sign raise above it. A neutral line (`LIMIT 75` at your selection) is the sign alone. A held
line dims the sign under a small `HELD` tag. A small disc on the sign's corner names the source: a camera
when the camera reads the limit on the sign (or the limit is sign-confirmed), otherwise a map pin. A camera
reading that differs from the limit in use shows as a small camera tag with its own number beside the sign.
Agreement is decided on the published speeds before any rounding, with the same 1e-4 m/s tolerance the
planner's sign-confirmed raise uses: a 50 mph camera sign and an 80 km/h map limit are different signs, so
the plate shows the map's limit with its pin and the tag shows the camera's reading, even though both print
as 50 (or 80 in km/h). Only the displayed numbers are rounded. With no limit line, the sign shows the
camera's reading alone (camera disc, no badge), with the same validity rules the camera chip had. `CURVE`,
`MAP` and `TARGET` lines, and an unnamed line, stay under the set speed. Like the chip it replaces, the sign
hides while any alert shows; under a small alert the compact set speed keeps its limit text.

The plate starts 10 px below the top of the view (80 px tall in mph, 72 in km/h). The badge and the camera
tag sit to its left, within its height. The source disc is centred near the plate's top-right corner and
reaches 8 px above the plate. The `HELD` tag is centred on the plate's lower edge and reaches 8 px below it.
So everything ends by y + 98, clear of the status dot and its shadow, the set-speed number and its tap area,
and the right blind-spot indicator. The sign is not kept off the road: like alerts and the set-speed box, it may
cover part of the road view, including the path and lane lines, for example on a steep climb.

When the sign is not drawn, nothing the chip showed is lost. That happens when the view is too narrow (the
navigation panel takes most of it), or when its drawing failed (a failure midway may leave part of the sign
on screen for that frame). The line under the set speed keeps the limit that frame, and
the camera's reading follows it as `CAM 65` in the line's dark pill and neutral colour. With no line, the CAM pill
takes the line's place. With a line, it goes beside the line if both fit. Otherwise it goes beside the MAX
label above the line. It is never put under the line, where the navigation layout puts the steering wheel: when
neither place fits (a long label in a narrow view), there is no CAM text and the line keeps the limit. The
`CAM` text hides under alerts exactly as the sign does. At night the sign's white is toned down, using the
light level the UI already derives from the road camera's exposure to set the screen brightness.

Lower signs are anticipated using stopping distance to the offset target, plus the
two-second qualification distance, including when the current sign is unknown and
the upcoming sign is below ego speed. SLA acceleration feedforward is used only
while adapting to a positive target at a positive, fresh distance, bounded at
−1.2 m/s². Grace, loss, and zero-distance signs preserve incoming acceleration.
Higher signs are never applied early. These inputs
remain subordinate to other planner braking and stop constraints.

The producer's solution window is 3.5 seconds: one native loop, one bridge interval
for prior-observation dating, one for delivery of the next publish, and 0.5 seconds
for work and scheduling jitter. Duplicate generations never renew the expiry. The planner requires receipt within
1.5 seconds and GPS within 3 seconds, without extending the producer's expiry.
The maximum originating solution age authorizing a new target is 5.5 seconds including
grace; unchanged target retention can persist longer. The shared monotonic clock is
required, so replay across boots must translate timestamps. Map freshness does not
establish when a road sign was surveyed.

## Evidence in this tree

- [Rivian eligibility](../openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/helpers.py)
  and [Assist state machine](../openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_assist.py).
- [FreshLimit](../openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/limit_freshness.py),
  [producer freshness](../openpilot/sunnypilot/mapd/live_map_data/solution_freshness.py)
  and [planner integration](../openpilot/sunnypilot/selfdrive/controls/lib/longitudinal_planner.py).
- [Offset calculation](../openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_resolver.py),
  [UI controls](../openpilot/selfdrive/ui/sunnypilot/layouts/settings/cruise_sub_layouts/speed_limit_settings.py)
  and [parameter defaults](../openpilot/common/params_keys.h).
- [sunnylink settings schema source](../openpilot/sunnypilot/sunnylink/settings_ui_src/pages/cruise.yaml)
  and [mici settings menu](../openpilot/selfdrive/ui/sunnypilot/mici/layouts/settings.py).
- [Settings eligibility tests](../tools/rivpilot/tests/test_sla_settings.py) cover Rivian,
  other brands, control capabilities and the Tesla release restriction.
- [Behavior tests](../tools/rivpilot/tests/test_sla.py) and
  [independent acceptance oracle](../tools/rivpilot/tests/test_sla_oracle.py).

## Shadow telemetry (version 2)

Every planner frame records `longitudinalPlanSP.speedLimit.assist.shadow` in every mode,
including off, Info and Warning. This is an independent, always-Assist counterfactual from
process start: its state survives real mode changes, while disengagement and driver intent
follow the C8 rules. It uses read-only settings (only the hypothetical mode is forced), its
own state/events, the resolver outputs and the live decision's exact monotonic timestamps.
It never supplies a control target, changes params, or adds real driver alerts.

`slaTarget` is the hypothetical C8 cruise source after hold, grace, selection ceiling, loss-cap,
forced-zero and ceiling rules. `vTarget` also applies the existing independent speed-controller
minimum, using their outputs from this frame. MPC lead constraints still operate downstream;
these fields are not a predicted trajectory or a promise of acceleration. In non-Assist
modes the actual SLA cruise input remains the selection (or forced zero); independent lowering
controllers continue to work exactly as before. Compare this field with the actual plan when
reviewing Warning-mode drives.

The existing Assist fields @0–@4 retain their ordinals. `shadow @5 :ShadowDecision` is appended.
The new nested struct has the following ordinals (speeds in m/s, durations in seconds):

| Field | Ordinal | Meaning |
|---|---:|---|
| version | 0 | Contract version; 0 means absent in older logs, 1 is the old follow-above-set contract; 2 is the build-4 ceiling contract. |
| valid | 1 | Computation succeeded; interpret targets only when true. |
| supported | 2 | Tested Rivian C8 configuration; false reports the selection without simulating unsupported behavior. |
| vTarget | 3 | Hypothetical planner cruise input with Assist, after the independent lowering sources. |
| fresh | 4 | Resolver candidate's envelope is usable now; qualification additionally requires the hold. |
| solutionExpiryMonoTime | 5 | Last received map producer expiry in monotonic nanoseconds; 0 if unavailable. May already be expired. |
| graceDeadlineMonoTime | 6 | Fixed applied-limit grace deadline in monotonic nanoseconds; 0 outside grace. |
| mayRaise | 7 | Applied map-source provenance; selection always caps the target; grace cannot raise the retained limit-derived cap. |
| appliedLimit | 8 | Currently applied raw limit; 0 after grace expires or while none is applied. |
| appliedSource | 9 | Existing Source enum: none=0, car=1, map=2. |
| lossGrace | 10 | An applied limit is being retained within its fixed grace. |
| lossCap | 11 | Legacy name: no applied limit remains, but a retained target hold exists. |
| cappedValue | 12 | Legacy name: last authorized target in m/s; vTarget additionally applies the current selection ceiling. |
| manualLock | 13 | Legacy field, always false under build 4. |
| intent | 14 | none=0; build-4 engagementCeiling=5, resumeCeiling=6, selectionCeiling=7; old ordinals remain reserved. |
| candidateLimit | 15 | Current candidate's raw limit, 0 without a candidate. |
| candidateSource | 16 | Candidate's Source enum. |
| holdProgress | 17 | Continuous candidate time, clamped to [0, 2]. |
| fault | 18 | Internal telemetry or contained C8 input/decision fault; valid is false. |
| state | 19 | Hypothetical AssistState, using the existing enum. |
| slaTarget | 20 | C8 cruise source before independent lowering controllers, including driver priority and the ceiling. |
| faultReason | 21 | Desynchronization cause: none=0, realC8=1, shadowC8=2, computation=3, resyncing=4. |

For unsupported configurations, only version, valid, supported, vTarget and slaTarget are populated;
other fields use schema defaults. A computation or publication error emits version=2,
valid=false and fault=true where the writer remains usable. The rest of the plan and its
control target are preserved. Errors are rate-limited in logs. After a real C8 fault, a contained shadow C8 fault, or an unexpected computation failure,
observational history remains invalid until a healthy disengaged frame rebuilds the observer,
then stays invalid with reason `resyncing` until its own map hold completes and Assist is active. A real fault resets
qualification even in Warning mode; matching targets later does not prove equal timers or
manual locks. The original fault reason stays latched until that rebuild, then changes to
`resyncing`. A missed frame could
also have contained a driver action. The real candidate hold survives disengagement; rebuilding
the observer loses that history, so disengagement alone does not establish convergence.
Recovery requires a positive cruise selection and a qualified active map limit, which replaces
the retained target. A car limit only tightens a potentially earlier cap and cannot establish
convergence by itself. A ceiling change during resynchronization does not discard qualified map history. A publication-only failure leaves its
completed decision history intact. A contained C8 failure may retain its own safe
cap, but consumers must disregard its shadow target while valid=false.

Older readers ignore the appended field. New readers see version=0/valid=false for old logs;
zero must never be interpreted as a recorded zero-speed command without checking validity.

Build-4 Assist publication appends `effectiveTargetValid @7`, `appliedLimit @8` and
`stale @9`; earlier ordinals are unchanged. The HUD checks validity and message liveness.
Shadow intent adds engagementCeiling=5, resumeCeiling=6 and selectionCeiling=7;
legacy intent ordinals remain readable. `manualLock` is false under build 4.

## Camera priority

Owner decision, 2026-12-15. On the supported Rivian in **Assist** mode, the truck's own camera
sign reading (`carStateSP.rivianCameraLimit`, from `ACM_tsrCmd`) is the limit whenever it is
sound and plausible, higher or lower than the map. The map limit is the fallback. Off,
Information and Warning modes, and every other car, resolve limits exactly as before.

The camera only changes which limit is chosen. That choice goes through the same two-second
qualification, grace and retention as a map limit, the same offset (including the driving
profile offset), and the same [set speed ceiling](#set-speed-ceiling). With Always (the default)
the target is `min(selection, limit + offset, vehicle ceiling)`, never above your selected speed.
With Highways (only at limits under 65 mph) or Never it can be
`min(limit + offset, vehicle ceiling)`, above your selected speed, for a camera limit exactly as
for a map limit; with sign-confirmed raise on, that also needs a sign confirmation. A lead
car, curve control, stops and your accelerator win exactly as before. A limit drop from the
camera uses the same deceleration as a limit drop from the map; there is no new braking path.
`openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/camera_priority.py` holds the rules:

| Situation | What Assist uses |
| --- | --- |
| Sound camera reading, different from the map or no map limit | The camera reading, after the 2 s hold |
| Camera reading equals the map limit | The map limit, as before (sign-confirmed raise unchanged) |
| No reading: the natural lapse about 20 s after a sign, a camera fault, stale or missing camera data | The map limit, after its own 2 s hold. No map limit either: the last target is retained, as after map loss |
| Reading above the maximum for its unit (75 mph, or 130 km/h for a km/h reading), or below 5.5 m/s (about 12 mph) | Rejected, never clamped: the map |
| The map anticipates a lower limit ahead, or its limit or road changed after the reading began, and the map is now lower | The map, until the camera reads a new sign |
| Large drop: 15 mph or more below the limit Assist has applied or is holding | Held back until a second, separate reading of the same value within 3 km |
| A reading that ended in under 2 s (flicker) | The next reading must stay unchanged for 4 s before it counts |

Details:

- **Expiry.** The Rivian camera repeats a reading for about 20 s after a sign and then reports
  nothing. Nothing is held on the camera's behalf: the map limit takes over after its own
  two-second hold, with the camera's target kept meanwhile, so there is no jump to a higher map
  limit or to the set speed. Where the map has no limit, the last target is retained (shown as
  `HELD`) until the next sign, a map limit, a driver release or disengagement. Each such lapse
  shows the "Speed limit data lost, holding …" message once, on screen only, with no chime
  whatever the loss-chime setting is (the planner sends the pending event while a target is
  held, and `events.py` shows the holding text for it). A lost map limit gives the usual
  one-time data-loss notification with its chime, and so does a camera loss with any camera
  fault in it: once a fault is seen (a fault frame, a changed fault count, a restarted camera
  producer), the loss is the chiming kind until a camera reading has stood for two seconds
  without one.
- **Maximum.** A reading above 75 mph is rejected. A reading that is a whole multiple of 5 km/h
  (a km/h instrument cluster) is judged against 130 km/h instead. The check is made in m/s on
  the reading itself; the display-unit setting and the offline-map download region play no part,
  because neither says what the camera read or where the truck is. No message tells Assist
  which region it is in, so there is no exception for places that post more: an 80 mph sign is
  not used by camera priority and the map limit stays.
- **Missed signs.** A reading can outlive its zone when the camera misses the next sign. A
  lower map limit that is ahead, or that began after the reading did, therefore wins. A reading
  taken inside the lower map zone is newer than the map's change and wins again. A value keeps
  the time it was first read until the camera has shown nothing for an uninterrupted 2 s: a
  fault, a restarted camera producer, a short lapse, a rejected value or another reading in
  between does not make it newer. A value first read after a fault is dated from before the
  fault.
- **Large drops.** School-zone "when flashing" plates, ramp advisories and truck plates can be
  read as plain limits. A reading 15 mph or more below the limit in force changes nothing the
  first time; a repeat on a separate sign applies it. The limit in force is the one Assist has
  qualified and applied, or is holding after a loss: the camera's own earlier reading once it
  has passed its two-second hold, otherwise the map's. A reading that was shown for less than
  the hold never counts as a step, and a map limit that briefly agreed with the reading without
  being applied confirms nothing. The two readings must be separated by at least two seconds
  of sound camera messages; a camera fault between them means the second one does not count.
  The check is repeated on every frame of a reading. Steps of less than 15 mph apply on one reading, so a
  posted 65, 55, 45 sequence is followed sign by sign. The cost: a real drop of 15 mph or more
  that is posted once, including a work-zone limit, is not followed until a second sign or the
  map shows it. The driver must slow for it, as before camera priority.
- **Variable signs.** An electronic sign that differs from the map is followed while the camera
  reports it (about 20 s per sign). Between signs the map limit returns, so on a long variable
  stretch the target follows the map again until the next sign.
- **Health.** A reading counts only from a live, valid camera message with a producer identity
  and no fault since the previous planner frame. Any failure inside the camera-priority code is
  logged and the map is used.

The arbiter is a small state machine with seven written invariants (the module docstring has
the state behind each):

- **I1.** A reading 15 mph or more below the applied or retained limit is used only after an
  earlier reading of the same value that ended at least 2 s before it began, with no camera
  fault or mode change between them, and with the camera in between either showing nothing
  for an uninterrupted 2 s or reading one other plate for an uninterrupted 2 s. Rejected values
  in between count for nothing, and nor does another plate shown more briefly.
- **I2.** A reading is never used over a lower map limit that changed after the reading's plate
  was first read; that time is renewed only by an uninterrupted 2 s of no reading. A unit
  change does not make a plate new (65 mph and 105 km/h are one plate; the camera observer
  also reports a unit change as a fault), and nor does leaving Assist mode and returning. A
  reading already showing at the start, or when Assist mode is entered, is of unknown age and
  is not used over a lower map limit until the camera has let go once.
- **I3.** A rejected (implausible) value is never used and never changes what the camera has
  read or when; it only ends the reading it interrupts.
- **I4.** A camera loss with any fault in it is never the quiet kind.
- **I5.** The arbiter only names a source: every answer still needs the 2 s qualification, and
  the target stays under the vehicle ceiling, and under the set speed unless the
  [set speed ceiling](#set-speed-ceiling) allows more.
- **I6.** A lower map limit ahead is anticipated under a camera reading too: once the truck is
  within the usual anticipation distance of a map limit below the reading in force (braking
  distance to its offset target plus the 2 s qualification), the upcoming limit is used.
  Increases are never anticipated.
- **I7.** Anticipation never raises the target, and a qualified anticipated reduction holds
  until zone entry, withdrawal, replacement or invalidation. The upcoming limit replaces a
  reading only as a reduction from the limit in force (or from the map's own answer); against
  a reading that is not yet in force the map's own answer stands. Once taken up it stays, even
  after the truck has slowed out of anticipation distance, until the map withdraws or replaces
  it, the distance to it grows by more than 30 m, or the truck is in its zone.

Tests: `tools/rivpilot/tests/test_sla_camera_priority.py` (synthetic schedules through the real
resolver, qualification, Assist state machine and planner) and
`tools/rivpilot/tests/test_sla_camera_priority_invariants.py` (the invariants asserted on every
frame of seeded random schedules, and named regressions). Evidence so far is unit tests and
an offline replay of recorded drives against a public posted-limit inventory. Camera priority
has **not** been driven. Known limits: the camera reads truck, advisory, school and work-zone
plates as limits; a static inventory cannot grade temporary limits; drops of less than 15 mph are
applied on a single reading; and real single-sign drops of 15 mph or more are held back.

## Build 4 defaults and camera signs

For validated Rivian openpilot longitudinal control, the one-time initialization sets Speed
Limit Assist ON, Legacy OFF, Driving Profile Speed Offset ON and the limit-loss chime ON. New
offset settings are None / 0. On Rivian the stored source policy is not used: the map is the
only source outside Assist mode, and in Assist mode [camera priority](#camera-priority) applies. Combined speed
stays OFF (its params default) and is never written. **Builds 4 to 9 also turned Combined speed
ON** here, overwriting any stored choice; a device that ran one of those builds keeps that value.
See [the settings reference](SETTINGS.md) for every default.

| Setting | First eligible startup, version below 4 | Version 4 or later |
| --- | --- | --- |
| Speed Limit mode | Assist | Preserve |
| Combined speed | Preserve; absent = Off (Builds 4 to 9: On) | Preserve |
| Driving Profile Speed Offset | On | Preserve |
| Legacy | Off | Preserve |
| Limit-loss chime | On | Preserve |
| Offset type and value | Preserve; absent = None / 0 | Preserve |
| Source policy | Preserve; absent = Map Only | Preserve |
| Every other setting | Preserve | Preserve |
| Non-Rivian | Version marker only | Preserve |

Migration runs only at manager startup with an offroad state, before managed
processes start. It uses persisted validated vehicle parameters. With no known
vehicle, or with unvalidated longitudinal control, initialization waits for an
eligible offroad startup. An onroad manager restart defers migration. All changes
and the version marker commit together; preparation errors leave settings untouched
and are logged. Once version 4 is recorded, rebooting or updating never resets
these choices. Existing source preferences are retained, but Rivian's resolver
ignores them (map only outside Assist mode, [camera priority](#camera-priority) in it).

In either UI, **Speed Limit Assist → Off** removes the limit cap. **Combined speed →
Off** restores ordinary Autospeed with Legacy off; it does not switch Legacy on.
Legacy remains its own explicit choice. Change these settings while parked.

The smaller **camera** sign shows the Rivian camera reading beside the map limit (on the
comma four, on the speed-limit sign described above: as the sign itself when there is no limit line,
as its camera disc when it agrees, as a camera tag when it differs, and as `CAM` text under the set speed
when the sign is not drawn).
It disappears on invalid/unknown values, checksum or counter errors, missing unit
information, or more than two seconds without a frame. The sign itself is display-only.
The reading behind it becomes the limit in Assist mode under [camera priority](#camera-priority).
Whether it can lift the target above the selection depends on the
[set speed ceiling](#set-speed-ceiling). With Always (the default) it never does. With Highways
(only at limits under 65 mph) or Never, a live, qualified camera limit can; with the opt-in
sign-confirmed raise below also on, that takes a sign confirmation, which starts with exact
agreement with the qualified map limit.
Camera readings can persist past a zone boundary or be wrong; disappearance does
not mean a restriction ended.

`carStateSP` logs the camera limit, an instantaneous hypothetical cap using the
selected speed and configured offset, and camera-minus-map disagreement with a
separate map-valid flag. This shadow cap is not a qualified SLA target and is never
fed to the resolver, planner, combined-speed arbiter or speed guard. The disagreement is
computed against the resolver's limit, so it reads 0 while the camera reading is that limit.

The defaults version marker is included in settings backups. Restoring a build-4
backup preserves deliberate Assist/Combined Off choices without re-migrating them.
A build-3 backup without the marker does not remove version 4 from an already
migrated device. Migration remains startup-only.

After installation, check the comma four speed-limit sign (top right, left of the status
dot) on the parked device for readability. Its placement has not been validated on-device;
the tici sign behavior is unchanged.

## Set speed ceiling

`RivPilotSetSpeedCeiling` (default 0) decides whether the driver's set speed caps the Assist
target: 0 always, 1 only while the limit in force is 65 mph or more, 2 never. With 1 or 2 the
target may be `min(limit + offset, vehicle ceiling)` above the selection, but only while engaged
with Assist active on a qualified limit that is live this frame (not in the data-loss grace, not
retained, not after a fault) and with no driver release of a held limit. Otherwise the target is
the capped one, so a lost limit returns the truck to the set speed. The source of the limit
(camera or map) never changes the target. The setting also governs the sign-confirmed raise
below: with 0 nothing exceeds the selection whatever `SpeedLimitSignConfirmedRaise` is; with 1
or 2, that setting on means exceeding it needs a sign confirmation in force (the exact camera and map agreement with its hold
and cancel rules), and off means any live qualified limit is enough. Code:
`openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/set_speed_ceiling.py`; tests:
`tools/rivpilot/tests/test_sla_set_speed_ceiling.py`. See
[the settings reference](SETTINGS.md#set-speed-ceiling). Not driven.

## Build 6: sign-confirmed raise (opt-in)

**From Build 11 the [set speed ceiling](#set-speed-ceiling) governs this setting.** With the
ceiling on Always (the default), this setting has no effect and nothing exceeds your selected
speed. With Highways (only at limits under 65 mph) or Never, the raise works as described in
this section.

**Off by default.** With **Sign-Confirmed Raise** (`SpeedLimitSignConfirmedRaise`) on
and the ceiling allowing it, an exact agreement between the qualified map limit and a fresh camera sign makes that
limit plus offset the effective set speed, in both directions, with no driver input: the
target is `min(limit + offset, vehicle ceiling)` whether that is above or below your
selected cruise speed. Below the selection this is the build-4 cap you have today; above
it is the raise this setting adds, and it happens only while the agreement holds. The camera reading is the same display field as the camera sign above:
checksum, counter and unit checked, invalid after two seconds without a frame. Exact
means the same whole number in the same unit after both sides' conversion to m/s; a value
read in km/h never passes for a different number in mph. With the setting off, the set speed
ceiling alone decides: Always is exactly the build-4 ceiling above, while Highways and Never
let any live, qualified limit go above the selection without a sign confirmation.

The truck's camera repeats a reading for about 20 s after a sign and then lapses to
"none" with no zone-end signal, so an agreement adopted at a sign is **held** while all
of the following stay true: the same qualified limit value from the map source, the same
map road (the road name mapd publishes; it exposes no way id or ref), no camera fault,
no different valid camera reading, no driver action, and at most 8 km driven since the
last agreement. The natural lapse to "none" (value 0 on a sound message) does not end
the hold. The 8 km bound covers the typical spacing of posted-limit repeaters (roughly
1 to 5 mi; the camera reports every sign it recognises) but not a limit
change the camera never saw. It is driven distance, the car's measured speed
(`carState.vEgo`) times the time between planner updates, by magnitude (reverse travel
counts), so a stop does not spend it. The distance can only fail closed: the measured
speed must come from a `carState` that is alive, valid and fresh and be a finite
number, and the time between updates must be at most 0.5 s, both to acquire an
agreement and to keep it. A dead, invalid, stale or missing `carState`, a non-finite
speed, or a longer gap (travel the planner did not account for) drops the hold like a
driver action and acquires nothing.

The target drops back to `min(selection, limit + offset, ceiling)` at once when:

- the camera **faults**: the observer's message is dead, not alive or not valid, its
  checksum, counter or status check fails, it reports an unlimited, reserved or invalid
  code (253 to 255) or an out-of-range counter (15), its frame or cluster-unit timeout
  passes, or the value is not finite (`carStateSP.rivianCameraFault`, `@9`). A fault
  that came and went inside one drained CAN batch, or between two 20 Hz planner frames,
  still cancels: the observer counts every fault event in `rivianCameraFaultCount`
  (`@10`) and publishes its producer session, a random non-zero id drawn once per
  observer object (`rivianCameraSession`, `@11`); the planner compares both with what it
  saw last. A changed generation of the same session is a fault. While an agreement is
  held, a changed session (a replacement observer, whose generation restarts) or missing
  producer identity (no fields, or session 0 as on a message written before the fields
  existed) drops it with the reading inhibited, and the identity's return re-establishes
  nothing; with nothing held, an identity's first appearance is just that. Nothing is
  acquired without a producer identity continuous from the previous frame, and what the
  camera shows on a frame without identity, or after an unaccounted gap, is inhibited
  like the reading at a driver action;
- the camera reads a **different** valid value, higher or lower;
- the map limit value changes (the raise returns when the camera reads the new value
  and the new limit has qualified, in either order);
- the map source changes, or the map goes stale or invalid: the existing data-loss
  hold keeps the limit-derived target capped by the selection, never the raised cap;
- the map road changes, with any limit value; an empty or unknown road name holds
  nothing, so on an unnamed road the agreement must be continuous (a valid agreeing
  reading on every frame);
- the distance bound passes without a new agreement;
- longitudinal control disengages, the driver presses Resume, any minus/decel button
  event arrives (the event itself, so a press clamped at the cruise minimum counts, and
  selfdrived's accumulated indications count too), or the selection is lowered;
- the setting is turned off.

After a driver action, a road change, the distance bound, a speed or gap drop, or a
contained failure in the raise logic (which keeps every inhibition it had and inhibits
the reading present, or anything short of a real lapse when the camera cannot be read),
the camera reading present at that moment cannot confirm again (evidence is validated
before it counts: a lapse accumulates only over continuous frames with a live, sound
camera, the same producer session and generation, and the elapsed time within the gap
bound every frame, and a different reading re-arms only on such a frame; a missing
identity, a session or generation change, a fault or an excessive gap resets the
accumulated lapse and keeps the inhibition, held agreement or not): a raise then needs distinguishable new evidence, a
valid reading **different** from that one, or a lapse to "none" of at least 2 s on a
sound message followed by a valid reading. Faulted, invalid or dead camera intervals,
however long, never re-arm. After a camera fault or a map-side drop the next agreement
with the requalified limit is enough.

With this setting on, the camera sign is one input to a raise above the selection, never the
only one (with it off, the [set speed ceiling](#set-speed-ceiling) alone decides). A
camera reading with no qualified map limit (missing, invalid, still in its 2 s hold, in
the data-loss grace or hold) never raises the target above the selection, and neither does
a reading that differs from the map. Below the selection, [camera priority](#camera-priority)
decides which limit applies.

The raise is decided in the Speed Limit Assist layer, before the planner's candidates
and the combined-speed arbiter, so it is the same with `RivPilotCombinedSpeed` on or
off and with any driving model: the raised target is the cruise candidate's speed and
the model, the lead MPC, combined-speed braking, stops, curve and forced-slowdown
constraints can only lower the acceleration, never the other way round.

On the comma four the set-speed box keeps your selection as its number; while an agreement
holds, the target line under it reads `SIGN` and the planner's offset-inclusive target
(`SIGN 75` with a 60 selection and an agreed 65 limit), up or down from your selection.
`longitudinalPlanSP.speedLimit.assist.signConfirmed` (`@10`) records the agreement and
`signConfirmedRaise` (`@11`) that the effective set speed is above the selection. The shadow observer keeps the build-4 contract and never models the raise. A contained
failure in the raise logic drops the raise and keeps the build-4 target.

Change the setting while parked: in the comma four **Driving** settings, in the tici
**Cruise → Speed Limit** panel, or in sunnylink's Speed Limit Settings (parked only).
`tools/rivpilot/replay/sign_confirm_replay.py` scores labelled camera recognition
events with the production agreement rule and counts false raises against posted-sign
truth; `tools/rivpilot/tests/test_sla_sign_confirmed_raise.py` covers agreement,
every fall-back (fault, different reading, limit, source, road, distance bound, driver
actions, the re-arm rules), the ceiling, a lower camera, the camera-alone parity, the
map-source guard, the toggle-off parity and the HUD, and
`test_sla_sign_confirmed_raise_combined.py` the same through the fork's full planner
with the combined-speed setting off and on. `planner_oracle.py --camera-from-can`
replays an archived drive with the camera sign decoded from its recorded CAN.

Agreement is not proof of the posted limit: a wrong-high map limit and a matching camera
misread will raise. The exposure is bounded by the 85 mph ceiling, the 8 km hold
distance, the exact-value rule, and the fact that a lead, a curve, a stop or a model
brake request always wins over the raised target.
The 15 % offset and statutory maximum speed limits are not special-cased: the
ceiling is the lower of the car's 85 mph and `V_CRUISE_MAX`.
