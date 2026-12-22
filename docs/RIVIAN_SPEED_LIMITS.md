# Rivian camera speed limits

On comma four, open **Settings → Driving** while offroad. On the larger display use **Cruise → Speed Limit**. Changes apply on the next drive.

- **Off** ignores camera signs.
- **Information** (default) displays the accepted sign. Speed is unaffected until you choose Assist. A thought bubble means the limit is remembered from the last sign and may be outdated.
- **Assist** also lowers the cruise maximum when openpilot controls acceleration. With stock ACC it only displays the sign.

**Limit offset** uses Profile on a fresh Assist opt-in (Aggressive +15%, Standard +8%, Relaxed +0%). Choose a percentage for the same offset in every profile. The sign shows the limit before the offset. The driver’s set speed and the vehicle ceiling always apply. Autospeed can choose a lower speed. Normal cruise jerk and deceleration limits apply, so actual speed may exceed the target during a slowdown.

Only the truck camera supplies limits. A reading must remain sound for two seconds, within 5.5 m/s to 85 mph or 140 km/h in the cluster units. After a cap lifts, the normal cruise acceleration and jerk limits apply immediately. The driving model, curves or a lead vehicle can still limit acceleration.

## Highway drops

A drop of at least 10 mph (15 km/h in metric units) but less than 30 mph gets up to 3.5 extra seconds for the camera to correct an isolated reading. This applies only if the truck is at or above 55 mph (about 89 km/h) at both ends of the two-second check and loses less than 0.2 m/s during it. Otherwise the first qualified reading takes effect as usual.

If the camera is back at the held limit for at least 0.3 seconds when the wait ends, the lower reading is discarded. A different limit that passes the usual two-second check during the wait is evaluated against the qualified lower reading. A blank or lost signal alone cannot cancel that reading. **A persistent ramp sign can still slow the truck, and a real reduction can take about 5.5 seconds to take effect.**

## Large drops

For a drop of 30 mph or more, Assist may wait for a second lower sign. It uses the latest reading once confirmed. **Two unrelated signs can slow the truck**, for example an exit advisory followed by a ramp sign.

- For the **same limit** to count twice, the camera must report no sign for at least two seconds between readings. The second reading must qualify within ten minutes, with no distance limit. Missing camera data does not count as a blank.
- For **different lower limits**, the second reading must qualify within three minutes and 3 km. Without a two-second blank, the truck must also travel at least 150 metres between the points where the two readings qualify. This helps reject a single sign read two ways. A reading that qualifies too close becomes a new first reading.
- A confirmed return to the held speed or above cancels the pending drop. Camera checksum, status or unit faults also cancel it.

Before the first confirmed sign, there is no camera cap. **A held sign stays in effect until the camera confirms another one**, even through camera faults or cruise disengagement. If you turn onto a faster road, Assist can keep you at the old lower limit. Press the accelerator to override it temporarily, or turn Assist off while parked for the next drive. The held sign clears at drive end or when the planner restarts.

The HUD reads fresh planner messages only. It hides the sign if the plan is stale. The planner never reads the display state. Generic speed-limit control and both Smart Cruise curve targets are bypassed on Rivian. The normal model and curve slowdown remain active.

## Existing settings

SpeedLimitMode retains Off (0), Information (1) and Assist (3). Warning (2) displays information only. SpeedLimitOffsetType percentage (2), SpeedLimitValueOffset and RivPilotPersonalitySpeedOffset carry over. Restored Off and fixed-unit offsets give zero. Selecting Assist with the stock Off offset and profile preference enabled selects Profile. Select 0% to explicitly keep zero. SpeedLimitPolicy, SpeedLimitSignConfirmedRaise, SpeedLimitAssistLossChime and RivPilotSetSpeedCeiling have no effect.

## Updating from earlier RivPilot or AdventurePilot builds

Off, Information and Assist carry over. Warning becomes Information. Percentage and profile
offsets carry over. Other offsets become 0%. Assist only caps speed with openpilot longitudinal
control. Map limits, Smart Cruise curves, combined speed and recovery settings no longer apply.

MADS keeps your on/off choice. Angle trucks keep brake and unified engagement choices.
Rivian has no separate cruise main button. Torque trucks use unified engagement and disengage
steering on brake. Harness detection replaces angle and force-torque switches. Custom following,
stop distance, aggressive and offtrack tuning, Jetlink and Opview are retired. Lane centering is
back. Its settings carry over only when updating straight from a build that had it: an earlier
RivPilot 1.0 build removed them, and after one it starts from its defaults, which is on. See
[Rivian lane centering](RIVIAN_LANE_CENTERING.md).

Sunnylink starts off for new installs and keeps an existing choice. Check Models for the active
model. If the selected files are missing or fail verification, the default runs until you select
and download a compatible model. The first migration saves original settings locally in
`/data/params/d.rivpilot-v1.json` (hex-encoded values, owner access only). Keep a full backup
for rollback.

**Restore the full saved params directory when rolling back to Build 11.** Without it, Build 11
can reapply its own defaults, including turning Speed Limit Assist on. The local migration archive
alone is insufficient for rollback.
