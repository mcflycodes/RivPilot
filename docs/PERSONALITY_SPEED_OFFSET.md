# Driving profile speed offsets

The steering-wheel distance button changes the live `selfdriveState.personality`
used by MPC, Speed Limit Assist and recovery in the same planning cycle.

| Profile | Percent offset | Far-deficit recovery headroom |
| --- | --- | --- |
| Aggressive | +15% | 100% above the near ceiling |
| Standard (normal) | +8% | 75% above the near ceiling |
| Relaxed | 0% | 50% above the near ceiling |

`RivPilotPersonalitySpeedOffset` defaults ON. The toggle lives in Speed Limit
settings beside the existing offset controls. OFF restores the stored
`SpeedLimitValueOffset` and the unscaled recovery schedule for every personality.
Fixed and disabled SLA offsets ignore the toggle; the stored value is never
rewritten. The description shows the live profile, or the stored
`LongitudinalPersonality` before the first selfdriveState message. Manager's
missing-parameter initialization enables the setting on installations that already
completed build-4 migration, while preserving a saved OFF setting.

The resolver qualifies each (source, limit, final target) for two continuous
seconds. An offset-only change keeps the applied target without starting a data
loss deadline or notification. Rapid button presses restart only the qualification
hold; the final personality applies two seconds after the last press. A real
source/limit change or loss during that hold retains the existing fixed grace,
retained target and one-shot loss notification. Sign-Confirmed Raise still revokes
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

The camera shadow cap uses the same effective offset calculation and live
personality as the resolver. It remains log-only and never writes the car-source
speed-limit control input. SET/TARGET display behavior is unchanged.

Tests pin the resolver and recovery method from main `732d9fbd`, compare 1,000
randomized frames per equivalence case, and cover repeated button cycles, real
loss during an offset hold, sign qualification, offroad settings, unknown profile
fallbacks and shadow/live parity. Numerical planner calls sweep 20–90 mph and
4–16 mph deficit for monotonic recovery authority; existing recovery floors still
apply. A gate selftest deliberately restores the offset-only data-loss bug.
These synthetic tests do not establish onroad validation.
