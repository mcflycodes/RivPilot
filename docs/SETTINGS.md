# RivPilot settings reference

This page lists the features RivPilot added or changed, and the inherited Rivian settings
they interact with. For each one it says what it does, whether it is on by default, where to
change it, whether the settings screens lock it while driving, when a change applies, and how far it
has been validated. Behavior details live in the linked feature documents.

**Driver assistance only. A setting being on is not evidence that the feature is safe or
correct on your vehicle. "Driven" below means used on public roads on the maintainer's one
Gen 1 R1T with a comma four; it is not broad validation. Everything is untested on the R1S and
on other harnesses, firmware and devices, and the comma 3X user interface has never been used on
the road with RivPilot.**

## How defaults work

Each setting is a stored parameter (`param`). Two things decide its value on a device:

1. **Params default.** Registered in `openpilot/common/params_keys.h`. At every startup the
   manager stores this value for any registered parameter that has none, so a fresh install
   holds it from its first boot.
2. **Rivian initialization.** Once, at an offroad startup with validated Rivian openpilot
   longitudinal control, RivPilot writes a few values and records `RivPilotDefaultsVersion=4`
   (`openpilot/sunnypilot/system/rivpilot_defaults.py`). It never runs again on that device,
   and it never runs on other vehicles beyond recording the marker. Any later change you make
   is kept. Details: [Build 4 defaults](SPEED_LIMIT_ASSIST.md#build-4-defaults-and-camera-signs).

**Builds 4 to 9 differed:** their Rivian initialization also turned combined speed control on
(`RivPilotCombinedSpeed=1`), overwriting any stored choice. Later builds leave it alone, so a
fresh install keeps the params default, OFF, and an existing device keeps what it stores. If you
installed one of those builds and did not choose combined speed control, check it while parked.

### Defaults at a glance

The table is checked against the code by `tools/rivpilot/tests/test_settings_doc.py`: the
params default must match `params_keys.h`, and the Rivian initialization column must match what
the initialization writes. "not written" means the initialization leaves the stored value alone;
"if absent" means it writes the value only when nothing is stored. Because the manager has
usually stored the params default by then, an "if absent" value rarely applies in practice.

| Param | Params default | Rivian initialization | Meaning of the values |
|---|---|---|---|
| `SpeedLimitMode` | `1` | `3` | 0 Off, 1 Information, 2 Warning, 3 Assist |
| `SpeedLimitOffsetType` | `0` | `0` if absent | 0 None, 1 Fixed, 2 Percent |
| `SpeedLimitValueOffset` | `0` | `0` if absent | offset in mph or km/h, or percent |
| `SpeedLimitPolicy` | `3` | `1` if absent | 1 map only; Rivian ignores the stored value (Assist mode: camera reading first, map as fallback) |
| `SpeedLimitAssistLossChime` | `1` | `1` | 1 chime on speed-limit data loss |
| `SpeedLimitSignConfirmedRaise` | `0` | not written | 1 on |
| `RivPilotSetSpeedCeiling` | `0` | not written | 0 set speed always caps Assist, 1 only at limits of 65 mph and above, 2 never |
| `RivPilotPersonalitySpeedOffset` | `1` | `1` | 1 on |
| `RivPilotSpeedRecovery` | `1` | not written | 1 on |
| `RivPilotCombinedSpeed` | `0` | not written | 1 on (Builds 4 to 9 wrote `1`) |
| `LegacySpeedControl` | `0` | `0` | 1 on |
| `AutoLaneChangeTimer` | `0` | not written | -1 Off, 0 Nudge, 1 Nudgeless, 2 to 5 timers |
| `RoadEdgeLaneChangeEnabled` | `0` | not written | 1 on |
| `GreenLightAlert` | `0` | not written | 1 on |
| `QuietMode` | `0` | not written | 1 on |
| `Mads` | `1` | not written | 1 on |
| `RivianEnhancedMads` | `0` | not written | 1 on |
| `MadsSteeringMode` | `0` | not written | 0 Remain Active, 1 Pause, 2 Disengage; a Rivian without enhanced MADS always uses 2 |
| `MadsMinEngageSpeed` | `5` | not written | mph; 0 no minimum |
| `RivianEnableAngleSteering` | `1` | not written | 1 on (angle harness only) |
| `RivianAngleSteerMinSpeed` | `0` | not written | speed below which steering always uses torque; 0 no minimum |
| `RivianResumeEnabled` | `0` | not written | 1 on |
| `RivianOfftrackCompensationEnabled` | `0` | not written | 1 on |

### Where settings live

- **comma four:** Settings → driving.
- **comma 3X (larger screen):** Settings → Cruise, Steering, Visuals, Device or Vehicle.
- **sunnylink:** the panel and section named below.

Some settings exist on only one or two of these. "Greyed out while driving" below describes
what each settings screen does, and some comma 3X screens do not lock. Each entry says when a
change takes effect. Change settings while parked.

sunnylink's remote settings interface writes most values at any time, whatever its page greys
out. From Build 11, the device itself refuses a remote write of these ten while
driving, because each is reread during a drive: `RivPilotCombinedSpeed`, `LegacySpeedControl`,
`RivPilotPersonalitySpeedOffset`, `RivPilotSpeedRecovery`, `SpeedLimitSignConfirmedRaise`, `RivPilotSetSpeedCeiling`,
`RivianEnableAngleSteering`, `RivianAngleSteerMinSpeed`, `RivianOfftrackCompensationEnabled`
and `RivianOfftrackCompensationGain` (`openpilot/sunnypilot/sunnylink/onroad_lock.py`). The
request gets an error naming them, the value is not stored and nothing is applied later; other
settings in the same request are still saved. Other remotely writable settings, including the
inherited sunnypilot ones, are still written remotely while driving.

A few values are never written remotely, parked or driving; a request for one is skipped without
an error. These are sunnypilot's own list (SSH keys, ADB, accepted terms and similar) and, from
Build 11, the state the device manages itself: `IsOffroad`, which the refusal above
relies on, and the Rivian steering-mode state `RivianForceTorqueSteerReq`,
`RivianForceTorqueSteer`, `RivianAngleSteerPhase` and `RivianAngleSaturated`. The steering-mode
button on the driving screen still works. The refusal and these blocks have host tests only;
they have not been tried on a device.

## Speed

### Speed Limit Assist mode

Caps the cruise target at the speed limit plus your offset, with a 2-second qualification
hold, a data-loss grace and manual override. Assist never raises the target above the speed you
selected unless the set speed ceiling allows it (default: never). From Build 11, on Rivian in Assist mode, the limit is the truck's
camera sign reading while it has a sound, plausible one (higher or lower than the map), and
the map limit otherwise; the camera reading lapses about 20 s after each sign. Guards: readings
above 75 mph (130 km/h for a km/h reading) are ignored, a lower map limit that is ahead or newer than the
reading wins, and a large drop needs a second sign. There is no setting for this. Camera
priority has not been driven yet. See
[Speed Limit Assist](SPEED_LIMIT_ASSIST.md#camera-priority).

- Default: Information (`1`) by params; **Assist (`3`)** after the Rivian initialization.
- comma four: Settings → driving → Speed Limit Assist (Rivian with openpilot longitudinal only).
- comma 3X: Settings → Cruise → Speed Limit → Speed Limit Assist.
- sunnylink: Cruise → Speed Limits → Speed Limit Assist Mode.
- Param: `SpeedLimitMode`. Greyed out while driving on the comma four and in sunnylink; the
  comma 3X screen does not lock it.
- Applies: the planner rereads it every 3 seconds.
- Validation: driven on one Gen 1 R1T with the map limit. Camera priority (Build 11): offline
  replay and synthetic tests only; not driven.

### Speed limit offset and source

The offset adds a fixed amount or a percentage to the limit. +15% is a tested configuration,
not a recommendation or permission to exceed a legal limit. With Driving Profile Speed Offset on
and a percent offset, the percentage follows the driving profile instead (below). The source
setting is kept, but Rivian's resolver does not use it: outside Assist mode it uses the map,
and in Assist mode the camera reading first and the map as fallback.

- Default: no offset (`SpeedLimitOffsetType=0`, `SpeedLimitValueOffset=0`); the Rivian
  initialization keeps any stored offset and source, and writes None / 0 and map only, but only
  when nothing is stored.
- comma 3X: Settings → Cruise → Speed Limit → Speed Limit Offset, and Customize Source.
- sunnylink: Cruise → Speed Limits → Speed Limit Offset Type, Speed Limit Offset Value,
  Speed Limit Source.
- Not on the comma four. Params: `SpeedLimitOffsetType`, `SpeedLimitValueOffset`,
  `SpeedLimitPolicy`. Greyed out while driving in sunnylink; the comma 3X screen does not lock
  them.
- Applies: the planner rereads them every 3 seconds.
- Validation: driven on one Gen 1 R1T with a +15% offset.

### Sign-confirmed raise

From Build 11 this setting does nothing while [set speed ceiling](#set-speed-ceiling) is Always
(the default): your set speed is the ceiling. With the ceiling on Highways or Never, turning it
on makes going above your set speed need a sign confirmation, as described here (it starts with
an exact agreement and is then held while the camera shows no sign); turning it off lets any
live, qualified limit do it.

Lets Assist go above your selected speed, up to the limit plus offset, once the map limit and a
fresh camera sign read exactly the same value. The camera repeats a reading for about 20 s after a
sign and then reports no sign; that natural lapse does **not** end the raise. It is held on the
same road with the same qualified map limit for up to 8 km (about 5 mi) driven since the last
agreement. It returns to your set speed at once on a different camera reading, a camera fault
(including missing or stale camera data), a limit or road change, a stale map, a minus press
or a lowered selection, Resume or disengagement, or after the 8 km.
See [sign-confirmed raise](SPEED_LIMIT_ASSIST.md#build-6-sign-confirmed-raise-opt-in).

- Default: **off**; the Rivian initialization never turns it on.
- comma four: Settings → driving → sign-confirmed raise.
- comma 3X: Settings → Cruise → Speed Limit → Sign-Confirmed Raise.
- sunnylink: Cruise → Speed Limits → Sign-Confirmed Raise.
- Param: `SpeedLimitSignConfirmedRaise`. Greyed out while driving on the comma four and in
  sunnylink; the comma 3X screen does not lock it. The planner rereads it every 3 seconds.
- Validation: offline replay and synthetic tests only; not road validated.

### Set speed ceiling

Whether Speed Limit Assist may take the truck above the speed you set. Lowering below your set
speed is the same in every mode.

- **Always** (`0`, default): your set speed is the ceiling. Assist never raises the target above
  it, whether sign-confirmed raise is on or off.
- **Highways** (`1`): your set speed is the ceiling while the limit in force is 65 mph or more.
  In km/h that is 105 km/h and up; 104 km/h and below are not highway limits. A limit within
  0.05 m/s (about 0.1 mph) under 65 mph counts as 65, to absorb unit rounding. Below that, Assist may go above your set speed, to the limit plus offset.
  The map gives no road class, so the limit itself stands in for "highway": a 65 mph two-lane
  road counts as one and a 55 mph freeway does not.
- **Never** (`2`): Assist aims for the limit plus offset whatever your set speed, up to the
  85 mph vehicle ceiling. Example: limit 45, Aggressive (+15%), set 50 gives 51.75 mph; limit
  75, set 80 gives 85 mph (86.25 by the formula).

How it works with sign-confirmed raise (limit 75, Aggressive, set 80; then limit 45, set 50):

| Set speed ceiling | Sign-confirmed raise off | Sign-confirmed raise on |
|---|---|---|
| Always | 80; 50 | 80; 50 |
| Highways | 80; 51.75 | 80; 51.75 only while a sign confirmation is in force, else 50 |
| Never | 85; 51.75 | 85 and 51.75 only while a sign confirmation is in force, else 80 and 50 |

The ceiling setting decides whether Assist may exceed your set speed at all. Sign-confirmed raise
only decides whether that needs a sign confirmation.

A sign confirmation is the same thing in both sections. It starts when the qualified map limit
and a fresh camera sign read exactly the same value. The camera goes blank about 20 s after each
sign, so the confirmation is then held, not dropped: on the same road, with the same qualified
map limit, for up to 8 km (about 5 mi) since the last agreement. Without that hold the target
would fall back to your set speed after every sign. It ends at once, and the target returns to
your set speed, on a map limit or road change, a camera reading that disagrees, a camera fault,
loss of the qualified map limit, a minus press or lowered selection, Resume, disengagement, or
after the 8 km. If the sign-confirmed raise setting cannot be read, it counts as neither on nor
off and nothing goes above your set speed until it reads again. Only a stored on or off counts
as read: an empty, missing, damaged or unopenable setting is treated as unreadable (the system
cannot tell a missing setting from an unreadable one, and it writes the default at every start,
so a missing one is not normal).

Known limitation: that protection lasts until the next start. At startup the system writes the
default over any setting that is missing, empty or unreadable, and the default here is off. Off
is then a stored value like any other, so a confirmation setting that was on and became
unreadable comes back as off after a restart. With the set speed ceiling on Highways or
Never, a qualified limit from one source (camera or map) can then go above your set speed
without sign confirmation, which is what those modes do with confirmation off. The default
ceiling, Always, is not affected: nothing goes above your set speed.

Going above your set speed needs a limit that has passed its 2-second qualification and is live
now, from the camera or the map alike: the same limit, profile, set speed and mode always give
the same target. If the limit is lost, held or stale, or you release a held limit, the target
is back at your set speed at once. A lead car, curve control, stops and the accelerator work as
before.

- Default: **Always**. Install note: the setting is new in Build 11 and no earlier build stored
  it, so every existing install starts on Always without any migration, the same as a new one.
  The Rivian initialization does not write it. **This changes behaviour on an install that had
  sign-confirmed raise on:** before Build 11 it could take the truck above the set speed (for
  example to 85 with limit 75, Aggressive and set 80); from Build 11 the same install holds the
  set speed (80) until you choose Highways or Never while parked. The stored sign-confirmed
  raise value is kept.
- comma four: Settings → driving → set speed ceiling.
- comma 3X: Settings → Cruise → Speed Limit → Set Speed Ceiling.
- sunnylink: Cruise → Speed Limits → Set Speed Ceiling.
- Param: `RivPilotSetSpeedCeiling`. Greyed out while driving on all three, and a remote write
  while driving is refused. The planner rereads it every 3 seconds.
- Validation: synthetic tests only; not driven. With Highways or Never, the set-speed box still
  shows your selection and the line under it shows the higher target.

### Speed-limit data loss chime

When speed-limit data is lost while Assist holds a speed, a holding-speed banner always appears;
this setting adds a chime to it.

One case never chimes, whatever this setting is: on Rivian in Assist mode, when a camera sign
reading lapses on its own (about 20 s after each sign) and no map limit replaces it, the banner
appears once for that lapse without a chime. A camera fault or a lost map limit chimes as set here.

- Default: **on**, by params and by the Rivian initialization.
- comma 3X: Settings → Cruise → Speed Limit → Speed Limit Data Loss Chime.
- sunnylink: Cruise → Speed Limits → Speed Limit Data Loss Chime.
- Not on the comma four. Param: `SpeedLimitAssistLossChime`. Greyed out while driving in
  sunnylink; the comma 3X screen does not lock it.
- Validation: driven on one Gen 1 R1T.

### Driving Profile Speed Offset

It does two separate things:

- **Speed-limit offset.** Only when Speed Limit Offset Type is Percentage, the offset follows the
  driving profile: Aggressive +15%, Standard +8%, Relaxed 0%. The changed limit goes through the
  usual speed-limit qualification. Fixed and None offsets ignore it for the offset. Off restores
  your stored percentage, which is never rewritten.
- **Speed recovery catch-up.** In **every** offset mode, including Fixed and None, it scales
  clear-road speed recovery's catch-up well below the target by the live profile: Aggressive
  100%, Standard 75%, Relaxed 50%. The percentage applies to the acceleration headroom above the
  unchanged 0.4 m/s² near-target ceiling, not to the whole acceleration. This does not wait for
  speed-limit qualification. Off gives every profile Aggressive's full headroom.
See [driving profile speed offsets](PERSONALITY_SPEED_OFFSET.md).

- Default: **on**, by params and by the Rivian initialization.
- comma 3X: Settings → Cruise → Speed Limit → Driving Profile Speed Offset.
- comma four: Settings → driving → driving profile speed offset (from Build 10).
- sunnylink: Cruise → Speed Limits → Driving Profile Speed Offset (from Build 10).
- Param: `RivPilotPersonalitySpeedOffset`. Greyed out while driving on the comma four and in
  sunnylink; the comma 3X screen does not lock it.
- Applies: the speed-limit resolver rereads it every 3 seconds, and an offset change then
  goes through the 2-second qualification hold. The planner rereads it every 0.5 seconds for
  recovery, which uses the current profile at once.
- Validation: new in Build 8; driven on one Gen 1 R1T, limited road use so far. The comma four
  and sunnylink toggles (Build 10) have not been used on the road yet.

### Clear-road speed recovery

In Autospeed (combined speed off, Legacy off), when the model is nearly neutral on a clear road
and the truck is well below the target, cruise may close the gap within its existing limits.
It needs at least 25 mph and a target of at least 40 mph, and any lead, curve, stop, braking
request or driver input ends it. See
[Autospeed clear-road recovery](COMBINED_SPEED.md#autospeed-clear-road-recovery).

- Default: **on** by params; the Rivian initialization does not write it.
- No settings toggle in any UI. Param: `RivPilotSpeedRecovery` (`0` restores the original
  Autospeed behavior).
- Applies: the planner rereads it within 0.5 seconds. The device refuses a remote write while
  driving (see "Where settings live").
- Validation: driven on one Gen 1 R1T from Build 7. The Build 8 near-target easing has had
  limited road use so far.

### Combined speed control

Experimental. Cruise holds the set speed and follows a lead car; the driving model gets the
speed only for a stop or slowdown ahead, at a standstill or on a collision warning. A map gate
filters non-stop slowdowns; absence on the map never prevents a model stop.
See [combined speed control](COMBINED_SPEED.md).

- Default: **off**, by params; the Rivian initialization does not write it. Builds 4 to 9
  turned it on for Rivians (see "How defaults work").
- comma four: Settings → driving → combined speed control.
- comma 3X: Settings → Cruise → Combined Speed Control.
- sunnylink: Cruise → Combined Speed Control.
- Param: `RivPilotCombinedSpeed`. Greyed out while driving on the comma four, the comma 3X
  and the sunnylink settings page, and the device refuses a remote write while driving (see
  "Where settings live"). The planner rereads the value every 0.5 seconds. In Builds 4 to 10
  the remote interface did not check, so a change that arrived while driving took effect within
  half a second. Change it only while parked.
- Validation: **offline replay only; not road validated.**

### Legacy (Chill) speed control and how it interacts

On: cruise holds the set speed and slows only for a lead car, curves (with Curve Speed Control)
and speed-limit caps; the truck does not slow for stop lights or stop signs. Legacy wins over
combined speed control. With both off, the driving model can slow the truck at any time
(Autospeed). While driving above 20 mph (30 km/h), tapping the MAX box switches it.

- Default: **off**, by params and by the Rivian initialization.
- comma four: Settings → driving → use legacy (chill) speed control.
- comma 3X: Settings → Cruise → Use Legacy (Chill) Speed Control.
- sunnylink: Cruise → Use Legacy (Chill) Speed Control.
- Param: `LegacySpeedControl`. Greyed out while driving on all three settings screens; the MAX
  tap switches it while driving.
- Inherited from AdventurePilot; RivPilot keeps it as a separate explicit choice.

## Steering and lane changes

### Lane changes on a Rivian

On a Rivian, every Auto Lane Change mode except Off needs the turn signal and a directional
nudge on the wheel (more than 1.2 Nm, provisional). The Nudgeless and timer modes behave as
Nudge; the timer is ignored. A blind spot or, with road-edge blocking on, a road edge blocks
the change and a nudge cannot override either. Lane changes also need fresh blind-spot data.
See [blinker lane changes](LANE_CHANGE.md).

- Default: Nudge (`0`); road-edge blocking off (`0`).
- comma 3X: Settings → Steering → Lane Change → Auto Lane Change by Blinker, and
  Block Lane Change: Road Edge Detection.
- sunnylink: Steering → Lane Change.
- Not on the comma four. Params: `AutoLaneChangeTimer`, `RoadEdgeLaneChangeEnabled`.
- Applies: reread every 2.5 seconds.
- Validation: driven on one Gen 1 R1T.

### Lane-change pause and hand-back

If you steer against a lane change or a blind spot appears mid-change, RivPilot pauses steering
instead of finishing or reversing it, and shows a prompt. Steering resumes when the lane change
has settled, or when RivPilot's path matches the one you are steering (both signals off for 1 s,
both blind spots clear, at least 5 m/s in Drive). After 5 s the prompt becomes a small silent
"Steering paused: steer manually"; the take-control siren sounds only while moving in Drive.
See [driver hand-back and visible pause](LANE_CHANGE.md#driver-hand-back-and-visible-pause).

- Default: always on for Rivian lane changes; there is no setting.
- Validation: the pause has been driven on one Gen 1 R1T (a latch found on the road was fixed in
  Build 8). The Build 8 driver-path release and quiet prompt have had limited road use so far.
  The Build 10 pause reason text (`Blind-spot data lost`, `Blind spot occupied`, `Assist reset`,
  `Steering input`, `Strong steering`) has not been driven yet.

### Rivian angle steering

On a Rivian with the angle-capable harness, steering can use angle control; off means torque
only. "Always-Torque Below Speed" keeps torque below a set speed, returning to angle about
3 mph (5 km/h) above it. While driving, tapping the steering-mode button on the HUD toggles
torque for the current drive (`RivianForceTorqueSteerReq`, cleared when a drive starts).

- Default: angle steering **on** (`1`); always-torque speed `0` (no minimum).
- comma 3X: Settings → Steering → Rivian: Enable angle steering, and Rivian: Always-Torque
  Below Speed (shown only for the angle harness while angle steering is on).
- sunnylink: Steering → Modular Assistive Driving System (MADS).
- Params: `RivianEnableAngleSteering`, `RivianAngleSteerMinSpeed`. Both are greyed out while
  driving in sunnylink and on the comma 3X, and the device refuses a remote write of either
  while driving (see "Where settings live"). The car controller rereads both about every 0.5
  seconds. Up to Build 10 the comma 3X did not lock Always-Torque Below Speed, so a change made
  there while driving took effect at once.
- Inherited from AdventurePilot; not changed by RivPilot.

### MADS on a Rivian

MADS keeps steering assist available separately from cruise. With "Use enhanced Rivian MADS",
one click up on the stalk toggles steering assist, every brake mode can be chosen, Park, Reverse
or a full stalk pull switches MADS off, and a minimum engage speed applies. On a Rivian, steering
assist always engages with cruise. The lane-change take-control siren resets when MADS is off.

**What happens when you brake on a Rivian:** with enhanced Rivian MADS off (the default),
pressing the brake **disengages steering assist**, whatever "Steering Mode on Brake Pedal"
says: RivPilot treats the Rivian as Disengage-only, stores Disengage for that setting and greys
out the other choices. Only with enhanced Rivian MADS on does the brake-mode choice apply
(Remain Active, Pause or Disengage). Do not expect steering to continue after braking unless
you have turned enhanced Rivian MADS on and chosen Remain Active or Pause.

- Default: MADS **on** (`1`); enhanced Rivian MADS **off** (`0`). Steering Mode on Brake Pedal
  is registered as Remain Active (`0`), but on a Rivian with enhanced MADS off the effective
  behavior is Disengage and the stored value becomes `2`. The minimum engage speed (5 mph)
  applies only with enhanced MADS, to engaging from the stalk; engaging cruise always brings
  steering.
- comma 3X: Settings → Steering → Modular Assistive Driving System (MADS) and its settings.
- sunnylink: Steering → Modular Assistive Driving System (MADS).
- Params: `Mads`, `RivianEnhancedMads`, `MadsSteeringMode`, `MadsMinEngageSpeed`. Greyed out
  while driving on the comma 3X and in sunnylink; they are read when the car starts, so a
  change applies from the next drive.
- Inherited from sunnypilot and AdventurePilot; not changed by RivPilot.

### Other inherited Rivian settings

- **Rivian: Enable Resume** (`RivianResumeEnabled`, default **off**): a held full stalk-down
  sets the previous cruise speed. comma 3X: Settings → Cruise; sunnylink: Rivian Settings.
  Greyed out while driving. It is read when a drive starts, so a change applies from the next
  drive. Inherited from AdventurePilot.
- **Rear-Axle Off-Tracking Compensation** (`RivianOfftrackCompensationEnabled`, default **off**;
  gain `RivianOfftrackCompensationGain`, default 0.5): widens tight turns from a wheelbase
  estimate. comma 3X: Settings → Vehicle; sunnylink: Rivian Settings. Greyed out while driving,
  and the device refuses a remote write of either while driving (see "Where settings live");
  both are reread every 3 seconds. Inherited from AdventurePilot.

## Maps, display and sounds

### Control-map provisioning (OSM)

Combined speed control's map gate needs a local map of stop signs and signals. RivPilot
downloads a regional OpenStreetMap extract from Geofabrik and compiles it on the device. There is
no setting: it runs automatically, only while parked.

- Needs one good GPS fix (up to seven days old), unmetered internet, correct UTC time and free
  storage. Nothing is downloaded or compiled while driving.
- Retries: at most one attempt per parked session. A new session opens when the truck parks
  after a drive, when the device starts after a drive it did not see end, on the first run, and
  after a software update. Every attempt is charged as a failure when it starts. A few
  interruptions are refunded: the ignition coming on mid-attempt, a compile deferred for lack of
  memory, or a worker that could not start. After three consecutive charged failures it stops
  until a software update; a success resets the count. Status appears as an offroad alert.
- Maps are refreshed after 14 days and treated as unknown after 30 days.
- Validation: offline replay only. See [automatic control maps](../tools/rivpilot/osm/PROVISIONING.md).

### comma four set-speed box and target line

From Build 8, the set-speed box always shows the speed you selected. When RivPilot aims for a
different speed, a line under it shows that target and why (`LIMIT`, `SIGN`, `CURVE`, `MAP`,
`TARGET`; `HELD` when stale). From Build 10, a `LIMIT` or `SIGN` line that names a qualified
limit shows that limit in every driving profile, with the target in brackets when it lowers or
raises the speed and reads differently (`LIMIT 75 (81)`), and moves to the speed-limit sign below
whenever the sign is drawn. It stays under the set speed when the sign cannot be drawn (for
example with the navigation panel open) and in the compact column under a small alert. A line
that does not name a limit (for example Build 9's wording, kept when a field is invalid or when a
target above the selection has no reported raise) always stays under the set speed, and the sign
may then show the camera's reading alone. The box stays up during small alerts.
Display only; there is no setting.

- Validation: new in Build 8; driven on one Gen 1 R1T (display only), limited road use so far.
  The Build 10 limit wording has not been driven yet.

### Speed-limit sign and camera reading

The speed-limit display shows the limit Speed Limit Assist uses, and the Rivian camera's reading
when it is valid. In Assist mode a valid reading becomes that limit after the 2-second hold
(camera priority, above), so the two usually match; a reading that is being ignored (implausible,
older than a lower map limit, or a large drop waiting for a second sign) shows as the differing
camera reading. It disappears on invalid, stale or unchecked readings. There is no setting.

- comma 3X: the map limit sign with a smaller camera sign beside it.
- comma four, Builds 4 to 9: a camera chip beside the map limit. Builds 8 and 9 also show the
  limit as a `LIMIT` line under the set speed.
- comma four, from Build 10: a speed-limit sign in the top right replaces the camera chip
  and the `LIMIT` line. It shows the limit Speed Limit Assist names, or a valid camera reading
  alone when no limit is named. A yellow target badge appears when the limit holds the speed below
  the selection or a confirmed sign raises it; a `HELD` tag dims it when the limit is held. The
  corner disc is a camera when a valid camera reading agrees, or on a `SIGN` line with no current
  camera reading, and a map pin otherwise; a valid camera reading that disagrees adds a camera
  tag. It hides while an alert shows. When the sign cannot be drawn (for example with the
  navigation panel open), the limit stays on the line under the set speed and a valid camera
  reading shows as `CAM` text where there is room, or not at all. See
  [Speed Limit Assist](SPEED_LIMIT_ASSIST.md).
- Validation: the comma four camera chip and map limit were driven on one Gen 1 R1T from
  Build 4. The comma 3X display has never been used on the road with RivPilot. The comma four
  top-right sign (Build 10) has not been driven, and its placement has not been checked on a
  device.

### Quieter chimes

RivPilot made several sounds quieter. There is no single setting:

- Speed Limit Assist adjustment and confirmation prompts show without a chime.
- The speed-below-target alert is visual only.
- The green-light cue plays only in Drive (`GreenLightAlert`, default **off**; comma four:
  Settings → driving → green light chime; comma 3X: Settings → Visuals; sunnylink: Visuals →
  Alerts & Extras).
- The road-edge chime plays at most once per turn-signal episode.
- The speed-limit data-loss chime has its own setting (above).
- Quiet Mode (`QuietMode`, default **off**; comma 3X: Settings → Device; sunnylink: Device →
  General) is inherited from sunnypilot: it plays only warning and driver-attention sounds.

Validation: driven on one Gen 1 R1T.

## Not covered here

Upstream openpilot, sunnypilot and AdventurePilot settings that RivPilot does not change keep
their own descriptions in the device UI. Developer-only parameters with no UI (for example
`RivianAggressiveTune`) are not documented as user settings.
