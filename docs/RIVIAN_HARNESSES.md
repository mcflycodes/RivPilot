# Rivian Gen 1 harnesses

Supported Gen 1 angle harnesses can steer independently of cruise with sunnypilot MADS enabled. A combined harness requires fresh radar for engagement and positive acceleration. If tracks expire during an engagement, braking remains available until disengagement.

Owners who previously set an angle minimum speed or forced torque should expect a change. Those settings are no longer applied. Angle steering can operate at low speed and standstill. Driver override and EPAS readiness determine automatic torque fallback and recovery.

The table describes the requested Rivian configuration before passive mode takes effect. The two safety parameters in each row correspond to alpha longitudinal off and on. Trial builds use debug-signed firmware. The sunnypilot safety parameter is zero throughout.

| Gen 1 hardware | CP.flags | CP_SP.flags | safetyParam off / on |
| --- | ---: | ---: | ---: |
| Stock torque | 0 | 0 | 0 / 1 |
| Torque and longitudinal kit | 0 | 1 | 0 / 1 |
| Angle | 2 | 0 | 4 / 4 |
| Angle and longitudinal kit | 2 | 1 | 4 / 5 |

Bus 1 carries the angle marker (0x1310), the longitudinal kit marker (0x131a) and the first radar track (0x500). The kit marker configures the radar parser even if tracks start late. A complete set of 32 tracks clears the temporary fault. Angle longitudinal needs fresh tracks from startup. Torque retains a half-second startup grace period. A track aged half a second is stale. Gen 2 or an unexpected angle marker length leaves an angle vehicle passive. The angle vehicle model uses R1T dimensions only for a matching truck identifier. The safety model keeps the common platform wheelbase.

Bit 0 of safetyParam selects longitudinal control and bit 2 selects the angle TX list. Release firmware rejects all TX for a longitudinal parameter. Unknown bits and nonzero safetyParamSP also select an empty TX list. The hardware classification belongs to the host. Panda enforces the selected limits and checks the physical stalk when relaying requests. MADS uses sunnypilot alternative experience and its existing separate heartbeat.

## Output and transport

Only the angle path uses the external controller. The torque path retains sunnypilot’s native controller. Both paths use the host engagement checks below. The kit is required for alpha longitudinal on angle hardware.

The angle harness arms the brake hold only when longitudinal control requests a stop at zero ESP speed. A momentary zero reading during PID crawling does not arm it. While armed, the controller keeps at least the configured stop braking and passes stronger braking through immediately. Release requires a PID request of at least 0.25 m/s² for 20 consecutive control cycles (0.2 s) with fresh radar. A dip resets the count before release. After release, only another stop request at standstill can rearm the hold.

This filters brief predictions that a stopped lead will move. The same window applies to resume and departures without a lead. A gentle request below the threshold can wait longer, until a sustained request arrives. Motion or loss of longitudinal permission clears the hold immediately. The existing radar recovery ramp still limits positive acceleration.

Pandad starts filling after 25 ms of silence. It advances counters and recomputes checksums for at most 15 fills, with a hard cutoff at 175 ms. A fill cannot extend an ACC engagement gesture. An empty end-of-stream message, offroad transition or invalid stream clears cached commands. A silent process failure is indistinguishable from a short stall until the time bound expires. The heartbeat is unchanged.

The controller and host hooks derive from mcflycodes’ RivPilot trials [7f194120ab](https://github.com/mcflycodes/RivPilot/tree/7f194120ab/opendbc/car/rivian) and [caa4164f74](https://github.com/mcflycodes/RivPilot/tree/caa4164f74/openpilot/selfdrive). Synthetic tests in test_output_scenarios.py draw on AdventurePilot e056f4d3a5, specifically rawsignal’s test_torque_equivalence.py and test_harness_configs.py and Geomglot’s test_standstill_hold.py. Torque reference hashes cover all reported actuators and CAN frames from sunnypilot bce48b3348.

## Host engagement

A new session requires a fresh stalk gesture in Drive, from neutral, above 5 mph. Both raw speed readings (ESP and VDM) must reach 8.06 km/h and the filtered speed must exceed 5 mph. The 0.01 km/h signals round exactly 5 mph (8.04672 km/h) and some slower speeds to 8.05 km/h, so that code cannot authorize a new request. Stricter engagement checks still apply. A down press must be followed by a new stock ACC edge within half a second. The host requires a single new ACC report in a later CAN packet, strictly less than 500 ms after the press. Pandad timestamps each packet as a whole. A press and ACC rise in the same packet, equal timestamps, missing timestamps or reversed order cannot establish that sequence. Holding the stalk cannot renew the request. A stopped press, even when already in Drive, cannot engage on roll-away. Release the stalk and make a new request while moving.

Leaving Drive ends steering and cruise. Returning to Drive, a retained stock ACC status and restarting a process do not authorize engagement. An uninterrupted session can still slow to a stop and hold. The admission checks do not decide when to leave an engaged stop.

These checks apply to host requests only. The pinned Panda can still grant permission on a stock ACC rising edge independently of the gesture. Hold integration pending native resolution and joint validation. Synthetic tests do not verify physical stalk and ACM timing, stock ACC cancellation on each hardware configuration, real process scheduling, brake and heartbeat timing or vehicle behavior at stop signs.

### Steering continuity and direction

Both `ESP_Vehicle_Speed` and `VDM_VehicleSpeed` are unsigned in the [Rivian DBC](../opendbc_repo/opendbc/dbc/rivian_primary_actuator.dbc). The port filters ESP speed to obtain `vEgo`. Reverse gear ends the session even with a positive speed reading. With Drive selected, the same readings can describe forward motion or rollback. The host cannot guarantee that a new request at eligible speed is forward, detect a rollback as an interruption, or prevent an uninterrupted session from steering during rollback.

Angle steering can continue at a stop. Torque steering pauses at standstill or when the magnitude of filtered speed is at or below the native cutoff (at least 0.3 m/s). An existing uninterrupted cruise session can resume torque above that cutoff. A steering interruption at a stop or during low-speed creep requires a fresh eligible gesture. With MADS enabled, cruise can remain engaged. Cancellation ends both.

For both profiles, including steering alone, `controlsd` links each positive steering demand in `carControlSP.params` to its `carControl` timestamp, the preceding demand, the first demand of the uninterrupted run and the originating `carState`. The native torque cutoff counts as continuous only for an existing cruise session. A blinker pause, steering fault or disabled demand breaks the run. Even if both sockets skip the interruption and several later commands, the new run cannot cover the last applied command. The check continues through roll-away until a matched pair uses a moving state.

The two sockets can deliver at different times. During the check, a split inhibits steering for up to 30 ms from the newer command timestamp. A matching pair or a proven successor can resolve it within that window. Another unresolved split with a newer timestamp, a timeout or missing evidence ends steering. Equal timestamps alone cannot establish continuity.

An angle MADS brake pause carries the same history in a separate `RivianBrakePair` entry. It cannot request steering. Through release, `card` checks that the run still covers the last command applied before braking. A blinker inhibition or steering fault breaks that history even when the first paused heartbeat replaces the inhibited command on both sockets. A moving release requires a confirmed pause, fresh Panda permission and a matched active command based on a post-release state. A single stopped sample during braking still prevents automatic restart.

The [CAN regressions](../openpilot/selfdrive/selfdrived/tests/test_rivian_stopped_steering.py) exercise the unsigned path separately from signed speeds injected after decoding. A negative speed cannot authorize a new session, but its magnitude can clear the torque cutoff in a continuing session. The [joint regressions](../openpilot/selfdrive/selfdrived/tests/test_rivian_joint_restart.py) use packed speeds and controlled reads on conflating sockets. They cannot establish physical direction, detect an event unseen by both processes or confirm which commands reach the actuators.

## Steering without cruise

`Mads` lets RivPilot steer independently of cruise. Pressing down requests stock ACC. When `MadsUnifiedEngagementMode` is on, successful ACC engagement also enables steering. If cruise ends while steering stays active, a chime and a three-second reminder prompt you to control speed manually. Rivian has no main cruise button, so `MadsMainCruiseAllowed` cannot start steering.

| MadsSteeringMode | Brake behavior | MADS bits in alternativeExperience |
| --- | --- | ---: |
| 0 | Keep steering | 1024 |
| 1 | Pause while braking, resume steering only with fresh permission while moving | 5120 |
| 2 | Disengage until a new request | 3072 |

MADS off contributes zero bits. Torque owners retain sunnypilot’s limited settings. The angle configuration uses neither RivianEnhancedMads nor MadsMinEngageSpeed. The gear-selector filter still rejects a new steering gesture at low speed.

### Turning RivPilot off with angle steering and MADS

Click the stalk up once to turn off both cruise and steering, even during a lane change or brake pause. Either detent works. The display says **RivPilot Off**. This works even at a stop.

After canceling, leave the stalk centered for **0.75 seconds** before tapping up for steering alone. Another upward tap restarts the wait. Missing stalk frames interrupt the neutral interval. A down press for cruise has no such wait.

With both off, tap up lightly in Drive above 5 mph and release in under one second for steering alone. A full pull up never engages steering. At or below 5 mph, pressing down with cruise off leaves steering unchanged.

With pause selected, braking suspends an established steering session and ends cruise. The host keeps the MADS heartbeat enabled but sends no steering request. Panda checks the heartbeat at release. Steering alone can resume after a new positive Panda report published after release, while continuously in Drive and meeting the moving engagement checks. If the vehicle stops during the pause, steering stays paused until brake release. The display then says **RivPilot Off**, even if the vehicle has already rolled above 5 mph. Releasing below the speed threshold also ends the session. A cancel, ambiguous input, gear change, restart, fault or loss of permission requires a new deliberate request while moving.

With keep steering selected, ordinary braking can continue an existing steering session in Drive. A request to leave Drive, even a brief gear change within one group of CAN messages, or an expired control command ends that session. The host repeats cancellation until it receives fresh confirmation that steering is off.

The controller stops requesting steering on cancellation. Panda grants permission on a light upward edge without cruise, even if already permitted. It clears unused lateral permission after three disengaged heartbeat checks. A new light click starts that count over. RivPilot waits for neutral before accepting a tap so moving through the first detent cannot engage steering on a full pull.

A refused command indicating lost permission, invalid checked bus or speed disagreement interrupts steering. A missing or restarted Panda also ends engagement. Two consecutive new reports denying permission end control with ACC on or off. A heartbeat or a permission report alone cannot restart steering. Monitoring remains engaged during pauses, including when no actuation is requested.

## Startup and recovery

Without an initial angle marker the host listens for up to 200 additional CAN packets or three seconds on cold starts, whichever comes first. Warm starts and replay use 80 packets or two seconds. Only a valid marker during identification can select angle steering. On first installation without a marker or prior evidence, torque hardware and a silent angle harness remain indistinguishable. A marker during torque operation latches a fault, stops transmission and protects the next start. There is no mode switch in motion.

RivianAngleHarnessMemory remembers angle detection across restarts. It can import the angle flag from Build 11 CarParamsPersistent. A missing marker leaves the vehicle in Dashcam Mode with a Rivian Angle Harness Missing alert. A confirmed different vehicle is exempt. Unknown identity retains the guard.

After physically replacing an angle harness with torque hardware, park and go offroad. From the checkout run `python -m openpilot.common.params RivianAngleHarnessMemory cleared` and reboot before driving. This suppresses reimport of the old configuration. The next angle detection restores protection. Never clear this warning to compensate for a missing marker on an installed angle harness.

A missing physical stalk message produces no relay. Only the set-speed and resume counters retain the previous request for less than 50 ms. The next fresh message is processed normally. Extended interruptions can end control and require engagement again.

## Sources and test correspondence

* [RivPilot opendbc 7f194120ab](https://github.com/mcflycodes/RivPilot/tree/7f194120ab/opendbc), mcflycodes. Adapted the Rivian harness, stalk, synthetic simulation and safety mode to [sunnypilot opendbc bce48b3348](https://github.com/sunnypilot/opendbc/tree/bce48b3348). The existing DBCs already provide the required harness signals.
* [AdventurePilot e056f4d3a5](https://github.com/AdventurePilotDev/AdventurePilot/tree/e056f4d3a5/opendbc_repo/opendbc). The split between stock and sunnypilot params and synthetic hardware matrix draw on rawsignal's car/rivian/interface.py and tests/test_harness_configs.py. Button and set-speed scenarios draw on Geomglot's sunnypilot/car/rivian/tests/test_cruise_set_speed.py. Torque timing stays with sunnypilot. No donor engagement policy, recordings or tuning tables were imported.

All 68 trial test methods in opendbc/safety/tests/test_rivian.py retain their class and method names. The common fixture sets native MADS options. At the steps 3–4 boundary eight existing methods changed in that file, comprising seven test bodies below and TestRivianAngleSafetyBase.setUp (vehicle model initialization). Four new test methods were added. Shared safety/tests/common.py clears lateral permission after resetting measurements in both steering fixtures and excludes comparisons between Rivian variants in the cross-brand TX test.

Torque owners should expect one invalid checked safety frame to end MADS steering. With the longitudinal bit set, release firmware blocks all output, including steering.

| Trial method | Adaptation |
| --- | --- |
| test_angle_time_is_not_spent_on_a_refused_request_or_while_not_steering | Clear both native permissions before simulating denial. |
| test_no_lateral_only_permission_without_mads | Use the fixture's MADS setting. |
| test_openpilot_not_steering_ends_it, test_two_heartbeats, test_heartbeats_survive_a_mode_change | Exercise the native MADS heartbeat. |
| test_brake | Native pause clears lateral permission during braking and restores it on release. |
| test_no_lateral_only_permission | Verify the stock stalk cannot grant steering. Check ACC cycling with MADS disabled because stock sunnypilot supports ACC-based MADS. |

Step 6 adds heartbeat and held-brake cases. The shared pause scenarios and the Rivian brake cases supply the engaged heartbeat required for a resume. Additional tests cover unknown parameters, the torque stalk relay, requests during braking and conflicting brake flags.
