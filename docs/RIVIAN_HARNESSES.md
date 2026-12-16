# Rivian Gen 1 harnesses

**Intermediate integration only.** Both angle configurations set `dashcamOnly` and the controller returns an empty send list even for an active request. Controller output, host transport and host MADS integration require separate review.

The table describes the requested Rivian configuration before passive mode takes effect. The two safety parameters in each row correspond to alpha longitudinal off and on. The sunnypilot safety parameter is zero throughout.

| Gen 1 hardware | CP.flags | CP_SP.flags | safetyParam off / on |
| --- | ---: | ---: | ---: |
| Stock torque | 0 | 0 | 0 / 1 |
| Torque and longitudinal kit | 0 | 1 | 0 / 1 |
| Angle | 2 | 0 | 4 / 4 |
| Angle and longitudinal kit | 2 | 1 | 4 / 5 |

Bus 1 carries the angle marker (0x1310), the longitudinal kit marker (0x131a) and the first radar track (0x500). The kit marker configures the radar parser even if tracks start late. A complete set of 32 tracks clears the temporary fault. Angle longitudinal needs fresh tracks from startup. Torque retains a half-second startup grace period. A track aged half a second is stale. Gen 2 or an unexpected angle marker length leaves an angle vehicle passive. The angle vehicle model uses R1T dimensions only for a matching truck identifier. The safety model keeps the common platform wheelbase.

Bit 0 of safetyParam selects longitudinal control and bit 2 selects the angle TX list. Release firmware rejects all TX for a longitudinal parameter. Unknown bits and nonzero safetyParamSP also select an empty TX list. The hardware classification belongs to the host. Panda enforces the selected limits and checks the physical stalk when relaying requests. MADS uses sunnypilot alternative experience and its existing separate heartbeat.

## Startup and recovery

On a Rivian without an initial angle marker the host listens for up to 80 additional CAN packets or two seconds, whichever comes first, before selecting torque. A previously cached angle or passive configuration stays passive if the marker is missing. An unexpected bus 1 angle marker during torque operation latches a steering fault and stops host transmission until a fresh identification. The controller never switches modes in motion. A first start without a cache or marker is indistinguishable from stock torque hardware using these identifiers.

A missing physical stalk message produces no relay. Only the set-speed and resume counters retain the previous request for less than 50 ms. The next fresh message is processed normally. Extended interruptions can end control and require engagement again.

## Sources and test correspondence

* [RivPilot opendbc 7f194120ab](https://github.com/mcflycodes/RivPilot/tree/7f194120ab/opendbc), mcflycodes. Adapted the Rivian harness, stalk, synthetic simulation and safety mode to [sunnypilot opendbc bce48b3348](https://github.com/sunnypilot/opendbc/tree/bce48b3348). The existing DBCs already provide the required harness signals.
* [AdventurePilot e056f4d3a5](https://github.com/AdventurePilotDev/AdventurePilot/tree/e056f4d3a5/opendbc_repo/opendbc). The split between stock and sunnypilot params and synthetic hardware matrix draw on rawsignal's car/rivian/interface.py and tests/test_harness_configs.py. Button and set-speed scenarios draw on Geomglot's sunnypilot/car/rivian/tests/test_cruise_set_speed.py. Torque timing stays with sunnypilot. No donor engagement policy, recordings or tuning tables were imported.

All 68 trial test methods in opendbc/safety/tests/test_rivian.py retain their class and method names. The common fixture sets native MADS options. Eight existing methods changed in that file, comprising seven test bodies below and TestRivianAngleSafetyBase.setUp (vehicle model initialization). Four new test methods were added. Shared safety/tests/common.py clears lateral permission after resetting measurements in both steering fixtures and excludes comparisons between Rivian variants in the cross-brand TX test.

Torque owners should expect one invalid checked safety frame to end MADS steering. With the longitudinal bit set, release firmware blocks all output, including steering.

| Trial method | Adaptation |
| --- | --- |
| test_angle_time_is_not_spent_on_a_refused_request_or_while_not_steering | Clear both native permissions before simulating denial. |
| test_no_lateral_only_permission_without_mads | Use the fixture's MADS setting. |
| test_openpilot_not_steering_ends_it, test_two_heartbeats, test_heartbeats_survive_a_mode_change | Exercise the native MADS heartbeat. |
| test_brake | Native pause clears lateral permission during braking and restores it on release. |
| test_no_lateral_only_permission | Verify the stock stalk cannot grant steering. Check ACC cycling with MADS disabled because stock sunnypilot supports ACC-based MADS. |

Additional tests cover unknown parameters, the torque stalk relay, requests during braking and conflicting brake flags.
