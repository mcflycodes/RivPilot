# Driving profile speed offsets

The steering-wheel distance button changes the live `selfdriveState.personality`
used by MPC, Speed Limit Assist and recovery in the same planning cycle.

| Profile | Percent offset | Far-deficit recovery headroom |
| --- | --- | --- |
| Aggressive | +15% | 100% above the near ceiling |
| Standard (normal) | +8% | 75% above the near ceiling |
| Relaxed | 0% | 50% above the near ceiling |

`RivPilotPersonalitySpeedOffset` defaults ON. The toggle, Driving Profile Speed
Offset, appears in three places:

- comma 3/3X (tici) settings: Cruise > Speed Limit, beside the offset controls.
- comma four (mici) settings: Driving, below Speed Limit Assist and above
  Sign-Confirmed Raise. Like its neighbours it shows only with Rivian openpilot
  longitudinal control and can be changed only while parked.
- sunnylink: Cruise > Speed Limits > Speed Limit Settings, after Speed Limit Offset
  Value, from the settings schema the device publishes. Changeable only offroad.

None of them hide it by offset type. The speed-limit offset follows the profile
only when Speed Limit Offset Type is Percentage. When speed recovery is active, the
setting also changes catch-up acceleration well below target in every offset mode
(see the recovery scaling below). OFF restores the stored `SpeedLimitValueOffset`
and the unscaled recovery schedule for every personality: all profiles use
Aggressive's full catch-up. Fixed and disabled SLA offsets ignore the toggle for the
offset only; the stored value is never rewritten. On comma 3/3X, the Speed Limit
Offset Value description shows an "Active profile offset" percentage when the
toggle is ON and the offset type is Percentage. It reads the profile from
`selfdriveState.personality` and uses the saved `LongitudinalPersonality` until
the first `selfdriveState` message arrives. Manager's
missing-parameter initialization enables the setting on installations that already
completed build-4 migration, while preserving a saved OFF setting.

The resolver qualifies each (source, limit, final target) for two continuous
seconds. An offset-only change keeps the applied target without starting a data
loss deadline or notification. Rapid button presses restart only the qualification
hold; the final personality applies two seconds after the last press. A real
source/limit change or loss during that hold retains the existing fixed grace,
retained target and one-shot loss notification. A live replacement starts its grace
on the same frame as its own qualification hold, including during an offset hold;
a missing source still uses the last observed frame. This avoids an expiry gap
when monotonic frame times jitter. Sign-Confirmed Raise still revokes
during a transition and requires its existing agreement and qualification again,
even when a full button cycle returns to the original profile.
A missing or disagreeing sign cannot be bypassed.

With the toggle ON, recovery scales the headroom above the unchanged 0.4 m/s² near
ceiling: `0.4 + blend * scale * (cruise_cap - 0.4)`. The existing smoothstep blend
runs over 4–8 mph deficit; at 8 mph and above the full scaled headroom applies.
This keeps the ceiling nondecreasing with deficit, including at highway speeds.
OFF and Aggressive preserve the previous schedule bit for bit. Unknown personality
values authorize zero percent overage and use a recovery headroom scale of 0.5
when enabled. The jerk schedule, admission timer, near-target fade, model
arbitration, stop/lead/curve/health/driver vetoes and braking remain intact.
Existing accel_boost personality behavior is unchanged.

The camera shadow cap uses the same effective offset calculation as the resolver.
Card reads the personality persisted by selfdrived through its existing 0.1-second
parameter polling; its service subscriptions are unchanged. An offset lookup or
calculation failure uses the stored offset without resetting or faulting the camera
observer. It remains log-only and never writes the car-source
speed-limit control input.

The comma four HUD's line under the set speed shows the qualified limit in every
profile, with the target the planner applies beside it when they differ (`LIMIT 75 (81)`
in Standard under an 85 mph selection, a neutral `LIMIT 75` in Aggressive). It shows
only what the planner publishes and never names the offset. Without an alert on screen it shows that limit
as a speed-limit sign in the top right, with the target as a yellow badge beside it when the line would be
yellow; see [Speed Limit Assist](SPEED_LIMIT_ASSIST.md).

Tests pin the resolver and recovery method from main `732d9fbd`, compare 1,000
randomized frames per equivalence case, and cover repeated button cycles, real
loss during an offset hold, sign qualification, offroad settings, unknown profile
fallbacks and shadow/live parity. Numerical planner calls sweep 20–90 mph and
4–16 mph deficit for monotonic recovery authority; existing recovery floors still
apply. Gate selftests deliberately restore the offset-only data-loss bug and an
unsubscribed service read in the camera fault path. Camera regressions construct
the real card subscription list with stubbed sockets and decode valid CAN frames.
These synthetic tests do not establish onroad validation.
