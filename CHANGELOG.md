RivPilot Build 11
=================
* Changed for every Rivian using Speed Limit Assist in Assist mode: when the truck's camera and the map disagree about the speed limit, RivPilot now follows the camera, whether its limit is higher or lower. The map is used when the camera has no valid reading, and when the map's limit is lower and is either just ahead or newer than the sign. There is no setting to turn this off in Assist mode.
* Changed by default, also on existing installs: the new Set Speed Ceiling setting starts on Always, so Speed Limit Assist never aims above your set speed, even with Sign-Confirmed Raise on. If you used Sign-Confirmed Raise to go above it, leave that on and choose Never to get the old behaviour back. If you did not, your set speed was already the ceiling.
* Set Speed Ceiling's other choices: Highways keeps the ceiling only where the limit is 65 mph or more; Never removes it. Assist can then go up to the limit plus your offset (85 mph at most). With Sign-Confirmed Raise off, a limit from the camera or the map alone is enough for that. Change it only while parked.
* Slow down yourself for big drops: a camera reading 15 mph or more below the current limit is ignored until a second sign repeats it or the map shows it. Smaller drops are followed at the first sign, and the camera can mistake school-zone, work-zone, ramp or truck signs for the limit. Readings above 75 mph (130 km/h) or below about 12 mph are ignored.
* RivPilot now also slows ahead of a lower map limit while the camera still shows a higher one, and holds that slowdown until the new limit starts.
* A camera reading ends about 20 seconds after its sign. If the map has no limit either, RivPilot keeps the last target and shows "Speed limit data lost, holding" without a chime. Camera faults still chime, unless you turned that chime off.
* sunnylink can no longer change ten driving settings while you drive, including Combined Speed, Sign-Confirmed Raise, Set Speed Ceiling and angle steering, and can never change the Rivian steering-mode state. On the comma 3X, Always-Torque Below Speed is now locked while driving. docs/SETTINGS.md has the full list.
* None of these changes has been driven yet: they have tests only, plus offline replay of recorded drives for the camera and map changes. Watch the signs and be ready to take over.

RivPilot Build 10
=================
* Combined Speed is now off by default on fresh installs. Builds 4 to 9 turned it on automatically once, at the first parked startup after the comma had learned the truck, even though it was described as off. Existing installs keep their current setting: check it in Settings while parked and turn it off if you did not choose it. Combined Speed itself is unchanged: experimental, with offline replay evidence only.
* comma four: a speed-limit sign in the top right, just left of the status dot, shows the speed limit RivPilot is using, in every driving profile, or the camera's reading when there is no limit to show. It replaces the camera chip and the LIMIT line under the set speed. A yellow badge shows RivPilot's target when the limit holds you below your set speed or a confirmed sign raises it; HELD dims it when the limit is stale; a corner icon shows camera or map, plus a camera tag when they disagree. km/h uses a round red-ring sign, and the sign is dimmer at night. When the sign can't be drawn (for example with the navigation panel open), the limit stays under the set speed, with a CAM reading if the camera has one and there is room. Alerts hide the sign and the CAM reading.
* A paused lane change now says why: Blind-spot data lost, Blind spot occupied, Assist reset, Steering input or Strong steering.
* Driving Profile Speed Offset now has a toggle on the comma four (change it while parked) and in sunnylink.
* Clearer settings text for Sign-Confirmed Raise and Auto Lane Change by Blinker, and a new settings guide: docs/SETTINGS.md.
* Behind the scenes: errors that were silently ignored are now logged, at a limited rate; new Rivian safety tests; host and CI dependency updates (nothing changes on the device).
* None of these changes has been driven yet: they have tests and offline renders only.

RivPilot Build 9
================
* Fix a Build 8 bug that made the truck report its front sensors unavailable whenever the comma was connected. The part of RivPilot that talks to the vehicle stopped as soon as the truck was switched on.
* Do not drive with the comma connected on Build 8.
* Everything else in Build 8 is unchanged.

RivPilot Build 8
================
* comma four: the set-speed box now always shows the speed you selected. When RivPilot is aiming for a different speed, a line under it shows that speed and why (LIMIT, SIGN, CURVE, MAP or TARGET; HELD when stale). The box also stays up during small alerts.
* Driving Profile Speed Offset (new, on by default): when Speed Limit Offset Type is Percentage, the offset follows your driving personality: Aggressive +15%, Standard +8%, Relaxed 0%. Fixed or Off offsets are unchanged; turning the setting off restores your saved percentage. The comma four's settings and sunnylink don't show this toggle yet.
* With Driving Profile Speed Offset on, catch-up acceleration well below target is full in Aggressive, reduced in Standard and gentlest in Relaxed; with it off, every profile gets Aggressive's full catch-up.
* Speed recovery now eases in near your target: strong catch-up when more than 8 mph below, a gentle push within 4 mph, and a one-second wait after anything interrupts it. Braking still takes over immediately.
* When the driving model asks to slow, RivPilot no longer softens or ramps in that braking; only requests under 0.02 m/s² keep the old tolerance. This does not make the truck stop for lights or signs the model misses.
* When RivPilot slows the truck for an unresponsive driver or a soft disable, cruise can now brake at up to 1.2 m/s² instead of 0.5 m/s².
* When radar shows the car ahead braking harder than the driving model expects, lean on the radar's measurement, now also while stopped, so the truck creeps less toward a stopped car.
* A paused lane change now clears while you steer: with both turn signals off for 1 s, both blind spots clear and at least 5 m/s (about 11 mph) in Drive, steering resumes once RivPilot's path matches the one you're holding. After 5 s the prompt becomes a small, silent "Steering paused: steer manually". The take-control siren sounds only while moving in Drive.
* Fix the Cheddar model's lead-output parsing and separate its recurrent input and output buffers.
* Add an offline drive-report tool.
* Update the certifi and urllib3 dependencies.

## Build 11 technical notes

- Camera priority (#104), on the supported Rivian in Assist mode only. A sound, plausible camera
  reading (`carStateSP.rivianCameraLimit`) is the limit, higher or lower than the map; the map
  limit is the fallback. `speed_limit/camera_priority.py` only chooses which limit is offered: the
  2-second qualification, grace, retention, offsets, ceilings and deceleration are the existing
  ones. Off, Information and Warning modes and every other car resolve limits as before.
  - A reading 15 mph or more below the limit Assist has applied or is holding needs a second,
    separate reading of the same value within 3 km, with no camera fault in between. A reading that
    ended in under 2 s makes the next one wait 4 s.
  - A lower map limit that is ahead, or that changed after the reading began, wins until the
    camera reads a new sign, and stays in force if the map then has no limit to offer.
  - Readings above 75 mph (130 km/h for a km/h reading) or below 5.5 m/s (about 12 mph) are
    rejected, never clamped. An 80 mph sign is therefore not used, and the map limit stays.
  - An upcoming lower map limit is anticipated under a camera reading too. It never raises the
    target. Once taken up it holds until its zone starts, the map withdraws or replaces it (a map
    gap of up to 2 s does not count), or the distance to it grows by more than 30 m.
  - A natural camera lapse (about 20 s after a sign) with no map limit keeps the last target and
    shows the holding message once, without a chime. A camera fault or a lost map limit still
    follows `SpeedLimitAssistLossChime`.
  - Known limits: the camera reads truck, advisory, school and work-zone plates as limits; drops
    of less than 15 mph apply on one reading; a real drop of 15 mph or more that is posted once is
    not followed until a second sign or the map shows it; between variable electronic signs the map
    limit returns; and if the map keeps reporting a next limit at 0 m without making it current,
    that lower limit stays held.
  - Evidence: synthetic and randomized tests, and an offline replay of 632 engaged minutes of
    recorded drives against a public posted-limit inventory that matched 534 of them. Time with the
    target above the posted limit fell from 104 to 71 minutes. Time with the limit 10 mph or more
    under the posted one rose from 17 to 34 minutes; road-camera frames show the largest such
    groups are temporary work-zone limits that the inventory does not contain. The replay predates
    the last two fixes (the map-loss and map-gap rules above), which have tests only. Not driven.
- Set Speed Ceiling (#105): `RivPilotSetSpeedCeiling`, 0 Always (default), 1 Highways, 2 Never. It
  is a new param, so existing installs read the default without a migration.
  - The setting governs the sign-confirmed raise. With Always, nothing exceeds the set speed
    whatever `SpeedLimitSignConfirmedRaise` is. **Behaviour change:** an install that had
    sign-confirmed raise on holds the set speed until Highways or Never is chosen while parked;
    the stored raise value is kept.
  - With Highways or Never, exceeding the set speed needs an engaged, qualified limit that is live
    in that frame, and also a sign confirmation in force when sign-confirmed raise is on. A lost,
    held or stale limit returns the target to the set speed. The 85 mph ceiling is unchanged.
  - Highways uses the limit itself (65 mph, or 105 km/h, and above) as the proxy for a highway,
    because the map publishes no road class.
  - Known limitation: if the stored sign-confirmed raise setting becomes unreadable, the manager
    writes its default (off) at the next start. With Highways or Never, one source is then enough to
    exceed the set speed. Always is not affected.
  - On the comma four, comma 3X and in sunnylink; locked while driving on all three. Synthetic
    tests only; not driven.
- Settings locked while driving (#103, #105). `sunnylinkd.saveParams` refuses a write of the ten
  params in `sunnylink/onroad_lock.py` unless `IsOffroad` is stored as true: the value is not stored
  or applied later, the rest of the request is saved, and the caller gets an error naming the
  refused params. `IsOffroad`, `RivianForceTorqueSteerReq`, `RivianForceTorqueSteer`,
  `RivianAngleSteerPhase` and `RivianAngleSaturated` are never remotely writable. Other
  remotely writable settings, including the inherited sunnypilot ones, can still be written
  while driving.
  - `ParamsVersion`, the counter sunnylink uses to notice changed settings, now advances: it was
    written as a string to an integer param, so every write failed silently.
  - The comma 3X now locks Always-Torque Below Speed (`RivianAngleSteerMinSpeed`) while driving.
  - Host tests only; not tried on a device or against the sunnylink service.
- No cereal, capnp or message-field changes in this build.

## Build 10 technical notes

- Stop turning combined speed control on during the one-time Rivian settings initialization
  (`RivPilotCombinedSpeed` is no longer in the Build-4 defaults). A fresh Rivian install now
  leaves it at the registered default, OFF, matching what the README and settings text say.
  No stored combined speed setting is rewritten: a device that already ran the
  initialization keeps whatever it stores, and an earlier explicit choice on a device that had
  not run it is preserved. (The initialization still writes its other four Rivian values once,
  as before.) Combined speed control remains experimental, with offline replay evidence only
  and no road validation. The settings screens lock it while driving; change it only while
  parked (sunnylink's remote settings interface does not enforce this yet).
- Note for anyone who installed Builds 4 to 9: those builds turned combined speed control on
  for Rivians even though the README and Build 3 notes said it was off by default. If you did
  not choose it, check Settings while parked and turn it off.
- Driving Profile Speed Offset now also has a toggle on the comma four and in sunnylink
  (Build 8 had it on the comma 3X only).
- Settings descriptions on the comma four, comma 3X and sunnylink now say "Experimental, off
  by default. Offline replay evidence only; not validated on the road." instead of "Enabled
  by default for validated Rivian longitudinal control."
- README: per-feature validation status (driven on one Gen 1 R1T, offline replay only, or
  untested), current features in the "Available now" table, and a pointer to how the fork is
  built. CONTRIBUTING: how the fork is built (AI-assisted, cross-vendor review, gates).
  Release notes must state road-validated versus replay-only for each changed mode
  (`docs/RELEASING.md`). `tools/rivpilot/tests/README.md` explains the test file names and the gates.
- Add `docs/SETTINGS.md`: every RivPilot setting with its params default, Rivian initialization
  value, where to change it on each device and in sunnylink, whether the settings screens lock it
  while driving, when a change applies and its validation status. `tools/rivpilot/tests/test_settings_doc.py`
  checks its defaults table against `params_keys.h` and the initialization code (#91).
- comma four speed-limit display (#85, #87). A target line that names a limit (`LIMIT` or `SIGN`)
  now shows the qualified Assist limit (`assist.appliedLimit`) in every driving profile. When the
  line is yellow and the planner's target (`finalLimiter.baseTarget`) rounds differently, the
  target follows in brackets, for example `LIMIT 75 (81)`, `LIMIT 25 (29) HELD` or `SIGN 45 (52)`;
  a neutral line shows the limit alone. It never infers an offset. Two terms: the target caps
  when it is more than 0.001 m/s below both the selection and the planner's 85 mph ceiling, and
  it raises when the planner reports a sign-confirmed raise and the target is above the selection
  (including a raise that reaches the ceiling from below). A line Build 9 showed (the planner
  target at least about 1 mph from the selection, and not reading as the selection) still shows;
  it names its limit, in yellow, only when the target caps or raises, and is otherwise Build 9's
  line exactly. Where Build 9 showed no line, a line is added only for a fresh (not stale),
  active Assist limit with every field valid: yellow when the target caps or raises; neutral when
  the target is within 0.001 m/s of the selection, or of the ceiling while the selection is at or
  above the ceiling; and nothing otherwise, so a target just above the selection without a
  reported raise stays hidden. Any invalid field or missing final-limiter telemetry gives Build
  9's line exactly; an unreadable curve or map target now shows nothing instead of the Assist's
  line. On the road view,
  a line that names a limit is drawn instead as a speed-limit sign in the top right, 12 px left of
  the status dot's column, replacing the white camera chip and the line: a US plate in mph, a
  red-ring sign in km/h. A yellow target badge shows exactly when the line is yellow, and a `HELD`
  tag dims it exactly when the line says HELD. The corner disc is a camera when a valid camera
  reading agrees with the limit (published m/s within the sign-confirmed raise's 1e-4 m/s
  tolerance), or on a `SIGN` line with no current camera reading; otherwise it is a map pin. A
  valid camera reading that disagrees adds a camera tag with its number, including on a `SIGN`
  line. With no line that names a limit, a valid camera reading alone shows on the sign, with the
  camera disc and no badge. The sign hides while any alert shows; under a small alert the compact
  set-speed column keeps the line's text. When the view is too narrow (navigation panel) or the
  sign fails to draw, the line under the set speed keeps the limit, and a valid camera reading
  shows as `CAM 75` text in the line's place, beside the line or beside MAX, whichever fits, or
  not at all. The plate's white is toned down at night using the UI's existing `light_sensor`
  value. `CURVE`, `MAP` and `TARGET` lines are unchanged. Display only: no planner, control or
  message change, and the comma 3X display is unchanged. Synthetic tests and offline renders only;
  not checked on a device or driven.
- Explain why a Rivian lane-change pause began (#86). The guard records the trigger when a pause
  starts and clears it on recovery. If several coincide, the first applies: invalid or stale
  blind-spot data (`Blind-spot data lost: steer manually`), an occupied target blind spot (`Blind
  spot occupied: steer manually`), assist disabled or re-enabled (`Assist reset: steer manually`),
  opposing steering (`Steering input: you have control`), then strong steering in the committed
  direction (`Strong steering: you have control`). The quiet and take-control details name it too,
  for example `Paused: blind spot occupied` and `Lane change paused: blind spot occupied`. The
  first lines, and every pause decision, threshold, timing, recovery, sound, size and priority,
  are unchanged; a missing reason keeps the previous text. No schema or message change. Host
  tests only; not driven.
- Settings text only (#91): the Sign-Confirmed Raise description on the comma four, comma 3X and
  sunnylink now says the raise holds up to 5 mi (8 km) on the same road while the camera shows no
  sign, and drops on a different reading, a camera fault, a limit or road change, Resume or
  disengagement; the comma four's obsolete `RAISED` sentence is gone. The Auto Lane Change by
  Blinker description on the comma 3X and sunnylink now says that on a Rivian RivPilot ignores the
  timer and every mode except Off needs the turn signal and a nudge of the wheel. Behaviour is
  unchanged.
- Log 16 fallback paths that used to fail silently (#88): card's personality and stored-offset
  fallbacks, five comma four HUD fallbacks, two control-map storage errors (exception type only),
  combined speed's opt-in read, the speed-limit shadow's fault marker, the sign-confirmed raise's
  camera read, the build-stamp and channel-detection readers, and two replay-tool conversions. A
  shared guard allows at most one attempt per owner, context and exception type every 30 seconds
  and contains clock, state and logger failures, so a broken logger cannot reach control logic.
  Outputs and control decisions are unchanged. Host tests only.
- Add Rivian safety characterization tests (#90): card initialization from synthetic Gen 1 and
  Gen 2 fingerprints (passive with no output without the bus-1 harness marker), the production
  panda safety configuration through a C++ recording probe, controlsd's first control cycle in
  standard and enhanced MADS including a brake edge, and an extended panda `test_rivian.py` (TX
  lists, forwarding, relay faults, 0x390 timeout and recovery). Tests only.
- Update host, CI and build dependencies (#89): Coverage 7.18.0, Ruff 0.17.6, hf-xet 1.8.2,
  Zensical 0.1.6 with zensical-ui 0.0.45, setproctitle 1.3.8 and zstandard 0.26.0. pycapnp,
  Cython, NumPy and osmium stay held for manual review. The device keeps AGNOS's own packages;
  nothing changes on the device.

## Build 9 technical notes

- Fix the `card` crash on the first onroad cycle, including in Park (#83). The
  `CarControlSP.laneShaping` field added in #76 reached the car-interface conversion before
  the opendbc `CarControlSP` dataclass had it. On Gen 1 Rivians, the panda stayed in intercept
  mode after `card` stopped, so nothing sent the replacement ACM/VDM messages and the truck
  reported its front sensors unavailable. `convert_carControlSP` now drops unknown fields
  at every converted level, including within `params`, whose entries
  become typed `CarControlSP.Param` instances. It warns once per unknown field per type and
  suppresses logging errors so they cannot interrupt conversion. The release gate now runs the
  upstream Rivian car-interface test case that would have caught the crash.
- Organize shipped changelog entries by build (#80) and remove a local path from the acados
  README (#82).

## Build 8 technical notes

- Driving profiles now select the percentage speed-limit offset: Aggressive +15%, Standard +8%,
  Relaxed 0%. Turn off Driving Profile Speed Offset in Speed Limit settings to use the configured
  offset. Fixed offsets are unchanged. Profile changes retain speed-limit and sign-raise qualification.
  Rapid profile changes restart qualification without a false data-loss alert. With the setting
  on, far-deficit recovery headroom above the near ceiling is 100%, 75%, and 50% respectively;
  off restores unscaled recovery. Near-target soft hold, braking and vetoes are unchanged.
- Do not add personality acceleration bias to a negative model action. After all adjustments,
  cap retained model braking and Combined's continuous model ceiling at the raw request only
  below -0.02 m/s². This removes entry easing for stronger raw brakes, including the former
  Autospeed 1 m/s³ switch-on ramp and Combined 8 m/s³ entry ramp; cruise/MPC minima still apply.
  Preserve recovery bookkeeping and the existing dither tolerance: in [-0.02, 0), no new
  final cap overrides recovery or the existing easing logic. The braking request that may be weakened in that band is at
  most 0.02 m/s²; recovery may still add positive acceleration under its existing ceilings.
  This does not supply a stop forecast the driving model missed.
- Add a driver-path release to the Rivian lane-change pause and gate its siren on motion. Once paused, the
  guard resumed lateral only after ten clean model frames with both lane lines confident, the vehicle centred
  and the driver's hands released; lateral is held off while paused, so the driver had to steer, and a turn
  lane, an unmarked road or a stop never satisfied the geometry. A lane change the helper cancelled during a
  slow-down for a turn, paused by the driver's opposing torque under the held lamp, stayed paused for the rest
  of the drive, and its hands-off siren later fired while the truck sat stopped in Drive. A pause now also
  ends when, over ten fresh model publications with both lamps off, fresh BSM, both blind spots clear, the
  maneuver over, a valid speed of at least 5 m/s in Drive, the command controlsd would resume with matches the
  curvature of the driver's own steering within 0.3 m/s² (bounded agreement on a valid estimator, not proof
  the command is current); hands may stay on the wheel. The compared target is the one controlsd would steer
  to on the first resumed frame, shaped by the same lane-centering and off-track code it runs on the settings
  it publishes for its next update (new `carControlSP.laneShaping`) and clipped from the history it carries, so the
  release hands over to an ordinary fresh engagement with every limit intact. There is no release on age, at
  a stop, on a gear change or on an engagement edge. The take-control siren needs its two hands-off
  seconds while enabled and moving in Drive with a valid speed of at least 2.5 m/s; a stop, creep, Park,
  Neutral, Reverse, an invalid speed or MADS off resets it and drops the retained critical alert at once.
  After 5 s the orange prompt becomes a small persistent indication without a sound. The measured recovery
  path, the lamps-off debounce and the no-resume-into-an-occupied-lane rule are unchanged. See
  `docs/LANE_CHANGE.md` "Driver-path release".
- Soften Autospeed recovery near the target: retain full catch-up authority beyond an 8 mph deficit,
  blend to a 0.4 m/s² maintenance ceiling and 0.2 m/s³ upward ramp at 4 mph, then fade the ceiling
  to zero at the existing 1 mph exit. Require one continuously clear second after revocation;
  braking and every hazard/driver gate still revoke recovery immediately. The 25/40 mph floors,
  default setting and recovery-disabled behavior are unchanged.
- Parse the driving model's lead head by its explicit layout (sunnypilot #2168). The Cheddar model emits one
  144-float vector, the three lead selections' means and then their log-stds; inferring the layout from
  its size split it into three hypotheses, so `leadsV3[0]` carried `exp(2 s means)` as its stds
  (saturating at 59874 m on most lead frames), `leadsV3[1]` the 4 s prediction and `leadsV3[2]` log-stds.
  radard's vision-radar matching, which weights by those stds, had degraded to the lateral term.
- Keep a native model's recurrent state inputs and `next_*` outputs in separate buffers and swap them after
  each run's output sync (comma openpilot #39534), instead of letting the model write its next state over
  the state it is reading. The same change is applied to the stock `modeld`.
- Keep the driver's own set speed as the comma four's set-speed number. While openpilot longitudinal
  control is actually active (not preEnabled, and gone on the first car-state frame with ACC off), when the planner's
  effective target is at least 1 mph away (a Speed Limit Assist, curve, map or held cap, or a sign
  raise), a compact yellow line under it shows that target and why: `LIMIT 38`, `LIMIT 29 HELD`,
  `SIGN 52`, `CURVE 41`, `MAP 35` or `TARGET 44`. `LIMIT` and `SIGN` need a qualified Assist limit
  behind that very target; a set-speed press shows nothing until the planner has caught up. The box
  now stays up under small alerts (Speed Limit Assist prompts, speed below target, uncertain stop), as
  a small column in the bottom left that keeps clear of the torque bar at full torque; mid and full
  alerts take it off at once. Display only: no control, planner, event or sound change.

## Build 7 technical notes

- Restore bounded clear-road speed recovery in Autospeed (#67). When the model is nearly neutral
  and the road is clear, recovery helps close a deficit to the existing target. Model braking,
  hazards and driver overrides still end recovery immediately.
- Run the low-speed action-to-curvature regression test in the release gate (#68).
- Restore the 2.5 m/s speed floor when converting the lateral action to curvature in
  `openpilot/sunnypilot/modeld_v2/modeld.py` (#66) to prevent the low-speed steering swing
  when stopping and pulling away.
- Play the green-light cue only in Drive and the road-edge chime at most once per turn-signal
  episode (#65). Keep the speed-below-target alert visual only.

## Build 6 technical notes

- Add **sign-confirmed raise** (`SpeedLimitSignConfirmedRaise`), **default OFF**. When on, an exact agreement
  between the qualified map limit and a fresh camera sign makes the limit plus offset (under the vehicle
  ceiling) the effective set speed in both directions, so the Assist target may exceed the selected cruise
  speed; the agreement is held while the same map limit stays qualified on the same road, the camera does
  not fault or read a different value, no driver action arrives and at most 8 km has been driven since the
  last agreement (the camera's natural lapse to "none" does not end it), and drops at once on a limit,
  source or road change, a stale or invalid map, a camera fault, a different camera reading, the distance
  bound, disengagement, Resume, any minus/decel button event, a lowered selection or the setting going off.
  The comma four's set-speed box showed `SIGN` with the adopted limit as its number while the agreement held
  (from Build 8 it keeps the selection as its number, with `SIGN` and the target on the line under it).
  Build 6 also showed the limit label `RAISED` while the target was above the selection. `carStateSP.rivianCameraFault`
  distinguishes a camera fault from a lapse, `rivianCameraFaultCount` counts every fault event and `rivianCameraSession`
  identifies the observer, so a fault that came and went between two planner frames, a replacement observer or missing
  producer identity still cancels; the hold distance is the live measured speed times the elapsed time and the raise is
  neither acquired nor kept without a live, valid, fresh carState or across an unaccounted gap; a contained failure keeps
  every inhibition, and re-arm evidence is validated before it counts. The camera alone never changes the target, and the
  raise is the same with the combined-speed setting off or on. Toggle in both device UIs and sunnylink. Off is
  exactly the build-4 behaviour. See `docs/SPEED_LIMIT_ASSIST.md` "Build 6: sign-confirmed raise".
- Fix the camera observer's counter check: the truck's `ACM_tsrCmd` counter wraps 14 to 0 (measured on archived
  drives), so every wrap counted as a counter failure and invalidated the reading for one message.
- Show Speed Limit Assist adjustment and confirmation prompts without a chime. These prompts and the data-loss
  banner yield to higher-priority driving warnings. The data-loss sound still follows the loss-chime setting.

## Build 4 technical notes

- Publish the final acceleration candidates, winner, validity and authority every planner frame.
  An unexplained deficit over 3 mph for over 5 s raises a persistent speed-below-target alert,
  with one chime delivered per episode after alert selection. Recovery requires fresh positive
  clearance and a healthy nonbraking forecast; no braking admission or retention is weakened.
  Curve braking survives model handback, and uncertain stops are visible in Autospeed too.
  See `docs/COMBINED_SPEED.md` "No silent slowdown".
- Show the promoted build number (`Build N`) on the comma four home screen and in Settings >
  Software on the `rivpilot` channel, with the version string and short commit kept below it in
  smaller text. Numbers come from an append-only release record written with each promotion;
  promoted releases are titled `RivPilot Build N`. Display only: the version string and tag names
  are unchanged, and staging candidates, source checkouts and earlier releases show the previous
  display. See `docs/RELEASING.md`.
- Combined speed predictability fixes from the closed-loop audit (ON only; OFF is pinned bit for
  bit to the upstream planner): a crawl at or below 1.5 m/s is no longer a forced stop, the stop
  hold engages once actually stopped (an unreleased mapped stop sign still ahead is held at any
  crawl speed, and the driver's release of it is remembered); a far car holding the set speed no
  longer keeps the model's lower preference (one below the set speed still does, and cruise never
  accelerates towards a closing car while the model's firm slowdown is being confirmed); a
  slowdown admitted while cruise accelerates reaches coasting at 8 m/s³ before easing in at
  1 m/s³; a '+' or resume press the model does not accept lapses after 2 s instead of departing
  later on a stale release (a press on the lapsing frame is a new release); a press during invalid
  inputs is kept until they are valid; switching the setting off mid-drive returns the model at
  any speed with the acceleration ramp kept across the switch.

### Rivian defaults and camera sign preview

- Initialize validated Rivian longitudinal settings once, offroad: Speed Limit Assist
  and Combined speed on, Legacy off, loss chime on. Preserve offsets and other settings;
  preserve every subsequent user change. Non-Rivian vehicles receive only a version marker.
  (Clarified later: this turned combined speed control on by default for Rivians on Builds 4
  to 9, and overwrote a stored Build 3 choice, despite the Build 3 "default OFF" note above
  and the README. Build 10 and later leave combined speed control out of this initialization;
  see "Build 10 technical notes".)
- Expose Speed Limit Assist Off in both UIs; Combined Off retains ordinary Autospeed
  when Legacy is off. Legacy stays a separate explicit selection.
- Show a secondary camera sign with strict checksum, counter and freshness checks.
  Log an instantaneous shadow cap and map disagreement; camera signs never control speed.
- See [settings and migration](docs/SPEED_LIMIT_ASSIST.md#build-4-defaults-and-camera-signs).

## Build 3 technical notes

- Add experimental combined speed control (`RivPilotCombinedSpeed`), **default OFF**.
  Enable deliberately while parked after supervised on-road validation. Missing, unreadable
  or corrupt parameters leave it OFF; existing explicit choices are preserved. When enabled
  with Legacy off, cruise/SLA and lead MPC remain candidates, and the model may slow for
  stops. Map absence never vetoes a stop; confident motorways filter new ambiguous slowing.
  Mapped signs require a driver release; lights and unmapped stops require confirmed go or
  a driver release. No road validation is claimed; driver attention is required at every
  intersection. See `docs/COMBINED_SPEED.md` for the reset, holds and map limitations.

## Build 2 technical notes

- Updated boot, driving, home, and settings screens to show the RivPilot name.

## Build 1 technical notes

- Record isolated, nonacting C8 Assist decisions in every mode, with versioned freshness,
  hold, loss-cap, driver-intent and fault telemetry for Warning-mode drive evaluation.
  After a real or shadow C8 fault, mark the shadow invalid until healthy disengagement
  rebuilds its history, then wait for qualified map authority before marking it valid;
  log the desynchronization reason without changing control targets.
- Preserve SLA overrides during engagement and pending-limit holds, including Rivian wheel
  actions at set-speed bounds and stalk set changes while cruising; only a new post-action limit can re-arm.
- Treat engaging taps, Resume engagement and disengaged selection drift as engagement,
  not manual overrides. Rate-limit repeated fault tracebacks and publish the effective SLA loss target.
- Restrict automatic SLA following to tested Rivian PCM-long configurations, clamp targets
  to car/model ceilings, sanitize runtime inputs/settings, and contain planner/bridge failures.
- Ignore invalid or expired map envelopes during source selection, and assert override
  persistence and source validity in the independent acceptance oracle.
- Keep Speed Limit Assist at the lower of the driver selection and last applied target
  after map-data loss; preserve manual overrides, disengagement resets and forced slowdowns.
- Require successful GitHub CI on the exact main commit before building a staging candidate.
  Staging validation does not publish a device release.

### Release 1 (initial public release) — 2026-12-08

- Establish RivPilot identity, licensing acknowledgments, safety documentation and reporting policies.
- Enable Rivian Speed Limit Assist with configurable offsets, fresh-limit safeguards,
  automatic limit changes in both directions and manual set-speed priority.
- Include local drive archive, offline OSM control-point lookup and detector benchmark tools.
- Add source CI and security analysis, candidate prebuilt generation, reviewed promotion and rollback.

At release 1, the drive scorecard, automatic speed arbitration and map-aware stop policy
remained planned.
