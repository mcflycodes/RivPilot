# Driving profile speed offsets

The steering-wheel distance button changes the live `selfdriveState.personality`
used by MPC, Speed Limit Assist and recovery in the same planning cycle.

| Profile | Percent offset | Far-deficit recovery cap |
| --- | --- | --- |
| Aggressive | +15% | 100% of cruise cap |
| Standard (normal) | +8% | 75% of cruise cap |
| Relaxed | 0% | 50% of cruise cap |

`RivPilotPersonalitySpeedOffset` defaults ON. The toggle lives in Speed Limit
settings beside the existing offset controls, since it changes only percent SLA
offsets. The existing RivPilot behavior controls remain in their current panels.
The percent description shows the live profile offset. Turning the toggle OFF
restores `SpeedLimitValueOffset`; fixed and disabled offsets ignore the toggle.
The stored value is never rewritten. Manager's missing-parameter initialization
also enables the new setting on installations that already completed build-4
migration, while preserving a saved OFF setting.

The resolver computes the offset before FreshLimit qualification. Its candidate
already includes the final target, so either direction of a profile change uses
the existing continuous hold. Rapid toggles do not accumulate qualification or
extend the fixed grace deadline. A sign-confirmed raise is revoked during the
transition and must satisfy the existing sign agreement/qualification again.
A missing or disagreeing sign cannot be bypassed. There are no new alerts,
chimes, braking rules or SET/TARGET display changes.

Recovery scales only the far endpoint of the acceleration ceiling at deficits
of 8 mph or more. The existing smoothstep joins it to the unchanged 0.4 m/s²
near endpoint over 4–8 mph. The jerk schedule, admission timer, near-target fade,
model arbitration, stop/lead/curve/health/driver vetoes and braking remain intact.
Aggressive preserves the previous schedule bit for bit. This applies to recovery
independently of the SLA offset toggle; existing accel_boost personality behavior
is unchanged.

Tests pin the resolver and recovery method from main `732d9fbd`, compare 1,000
randomized frames per equivalence case, exercise live profile switches, sign
qualification and flicker, and verify all three recovery caps at near, transition
and far deficits. These synthetic tests do not establish onroad validation.
