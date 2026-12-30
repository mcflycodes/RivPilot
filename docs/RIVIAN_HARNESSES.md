# Rivian Gen 1 harnesses

We **highly recommend the [XNOR Extreme Dev Kit](https://xnor.shop/products/r1s-r1t-gen1-extreme-dev-kit)** for full compatibility with RivPilot on 2022–2024 Gen 1 R1T and R1S. One box provides steering angle control and all the features of XNOR's Longitudinal Upgrade, so it matches the **angle and longitudinal kit** setup below that Rivian stalk engagement and RivPilot speed control need. It connects to a comma four or comma 3X over a single USB-C cable, and stays compatible with torque control. The package includes the car harness, the integrated harness box, a fuse tap for power and an OBD-C extension cable (about 8 ft / 2.5 m).

XNOR sells it as a development and research kit, not certified automotive safety equipment. See the [product page](https://xnor.shop/products/r1s-r1t-gen1-extreme-dev-kit) for its intended use and terms, and XNOR's [Rivian guide](https://wiki.xnor.shop/docs/rivian) and [installation guide](https://wiki.xnor.shop/docs/rivian/installation) for fitting a harness. The [hardware table](../README.md#steering-and-speed-control-setups-detected-automatically) in the README compares the setups.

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

Only the angle path uses the external controller. The torque path retains sunnypilot’s native controller and MADS logic. The kit is required for alpha longitudinal on angle hardware.

The angle harness arms the brake hold only when longitudinal control requests a stop at zero ESP speed. A momentary zero reading during PID crawling does not arm it. While armed, the controller keeps at least the configured stop braking and passes stronger braking through immediately. Release requires a PID request of at least 0.25 m/s² for 20 consecutive control cycles (0.2 s) with fresh radar. A dip resets the count before release. After release, only another stop request at standstill can rearm the hold.

This filters brief predictions that a stopped lead will move. The same window applies to resume and departures without a lead. A gentle request below the threshold can wait longer, until a sustained request arrives. Motion or loss of longitudinal permission clears the hold immediately. The existing radar recovery ramp still limits positive acceleration.

Pandad starts filling after 25 ms of silence. It advances counters and recomputes checksums for at most 15 fills, with a hard cutoff at 175 ms. A fill cannot extend an ACC engagement gesture. An empty end-of-stream message, offroad transition or invalid stream clears cached commands. A silent process failure is indistinguishable from a short stall until the time bound expires. The heartbeat is unchanged.

The controller and host hooks derive from mcflycodes’ RivPilot trials [7f194120ab](https://github.com/mcflycodes/RivPilot/tree/7f194120ab/opendbc/car/rivian) and [caa4164f74](https://github.com/mcflycodes/RivPilot/tree/caa4164f74/openpilot/selfdrive). Synthetic tests in test_output_scenarios.py draw on AdventurePilot e056f4d3a5, specifically rawsignal’s test_torque_equivalence.py and test_harness_configs.py and Geomglot’s test_standstill_hold.py. Torque reference hashes cover all reported actuators and CAN frames from sunnypilot bce48b3348.

## Steering without cruise

`Mads` lets RivPilot steer independently of cruise. Pressing down requests stock ACC. When `MadsUnifiedEngagementMode` is on, successful ACC engagement also enables steering. If cruise ends while steering stays active, a chime and a three-second reminder prompt you to control speed manually. Rivian has no main cruise button, so `MadsMainCruiseAllowed` cannot start steering.

| MadsSteeringMode | Brake behavior | MADS bits in alternativeExperience |
| --- | --- | ---: |
| 0 | Keep steering | 1024 |
| 1 | Pause until release and fresh permission | 5120 |
| 2 | Disengage until a new request | 3072 |

MADS off contributes zero bits. Torque owners retain sunnypilot’s limited settings. The angle configuration uses neither RivianEnhancedMads nor MadsMinEngageSpeed. The gear-selector filter still rejects a new steering gesture at low speed.

**Rivian Stalk Engagement** is on by default from Build 18. It takes effect with the angle harness, RivPilot longitudinal control and MADS enabled, and overrides Unified Engagement Mode. To turn it off or back on, park and use **Settings → Steering → Customize MADS** on larger screens. The comma four screen has no row for it, so use **Sunnylink → Steering → MADS Settings**. Changes apply on the next drive.

The first start of Build 18 turns stalk engagement on once, even if it was off in Build 17, and it takes effect on the next drive. After that your choice is saved. If you turn it off, it stays off. If you boot Build 17 again and then return to Build 18, it turns on once more.

| Detent | Result |
| --- | --- |
| Up first | Turns steering on and leaves cruise as it was |
| Up second | Turns cruise and steering off |
| Down first | Selects cruise only on release once the ACM confirms cruise. If cruise is refused, existing steering continues. |
| Down second | Selects cruise and steering. Hold for 0.5 seconds to restore an eligible saved set speed once. |

First down requires 0.25 seconds of contiguous neutral after another detent. Second down can re-arm after one checked neutral frame, including a pull through first down. Easing back or releasing from second down keeps steering on. Adding steering to running cruise keeps its set speed. If the ACM takes more than 0.5 seconds to accept second down, RivPilot displays a refusal and cancels any late ACC response while preserving steering already active.

A fresh second-down pull can add steering in Drive at or above **2 m/s (about 4.5 mph)**. With cruise and steering already on at a stop, a tap keeps the hold. Hold second down until the truck starts to move. The resume request begins after about **0.5 seconds**. In cruise only below the floor, second down keeps the hold and alerts once. Use the accelerator to pull away. Gear shifts produce no stalk engagement alert.

In **Pause** brake mode, engaging cruise within about 60 ms of brake release can rarely leave steering paused. Full up or first down clears the pause. The default **Remain Active** mode is unaffected.

### Turning RivPilot off with angle steering and MADS

Pull the stalk up to the second detent to turn off both cruise and steering, even during a lane change, brake pause or stop. With stalk engagement off, the first up detent also cancels while engaged. The display says **RivPilot Off**.

Braking ends cruise in either mode. The configured brake setting applies to steering that was already engaged. Rivian stalk engagement requires the brake released before a new steering request.

After canceling, leave the stalk centered for **0.75 seconds** before tapping up for steering alone. With stalk engagement on, the same pause applies before first down. Another detent restarts the wait, and missing stalk frames interrupt the neutral interval.

With both off, tap up lightly in Drive at or above 5 mph and release in under one second for steering alone. A full pull up never engages steering. Below 5 mph, pressing down with cruise off leaves steering unchanged.

Shifting out of Drive at a stop silently pauses steering-only assistance. Returning to Drive can resume it once Panda confirms permission and other engagement conditions allow. To keep steering off, click up before shifting. The brake setting still controls what happens when you press the pedal.

The controller stops requesting steering on cancellation. With stalk engagement on, Panda grants lateral permission on an admitted first up or second down detent. With stalk engagement off, ACC engagement or a light up detent without cruise can grant permission. Panda clears unused lateral permission after three disengaged heartbeat checks. RivPilot waits for the up tap to return to neutral so moving through the first up detent cannot engage steering on a full pull.

A refused command indicating lost permission, invalid checked bus or speed disagreement interrupts steering. After physical full-up cancel, Panda still refuses steering immediately. For up to 25 ms the host ignores only steering refusal echoes from frames already in flight. A missing or restarted Panda also ends engagement. Two consecutive new reports denying the permission in use end control with ACC on or off. Pause release requires an engaged MADS heartbeat and fresh permission. Monitoring remains engaged during pauses, including when no actuation is requested.

## Startup and recovery

Without an initial angle marker the host listens for up to 200 additional CAN packets or three seconds on cold starts, whichever comes first. Warm starts and replay use 80 packets or two seconds. Only a valid marker during identification can select angle steering. On first installation without a marker or prior evidence, torque hardware and a silent angle harness remain indistinguishable. A marker during torque operation latches a fault, stops transmission and protects the next start. There is no mode switch in motion.

RivianAngleHarnessMemory remembers angle detection across restarts. It can import the angle flag from Build 11 CarParamsPersistent. A missing marker leaves the vehicle in Dashcam Mode with a Rivian Angle Harness Missing alert. A confirmed different vehicle is exempt. Unknown identity retains the guard.

After physically replacing an angle harness with torque hardware, park and go offroad. From the checkout run `python -m openpilot.common.params RivianAngleHarnessMemory cleared` and reboot before driving. This suppresses reimport of the old configuration. The next angle detection restores protection. Never clear this warning to compensate for a missing marker on an installed angle harness.

A missing physical stalk message produces no relay. Only the set-speed and resume counters retain the previous request for less than 50 ms. The next fresh message is processed normally. Extended interruptions can end control and require engagement again.

## Sources and test correspondence

The MADS and Rivian safety tests cover stalk engagement using simulated Rivian CAN and compiled Panda safety. The owner has also road-tested stalk engagement on a Gen 1 R1T with the angle harness and longitudinal kit, using a pre-release trial build. It has not been road-validated on other models or setups. Include the standstill gestures and brake-release timing in Pause mode in the road checklist.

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
