# Rivian camera speed limits

On comma four, open **Settings → Driving** while offroad. On the larger display use **Cruise → Speed Limit**. Changes apply on the next drive.

- **Off** ignores camera signs.
- **Information** (default) displays the accepted sign. Speed is unaffected until you choose Assist. A white LIMIT is current. An orange HELD is the last accepted sign while the camera is blank, faulty or qualifying another sign.
- **Assist** also lowers the cruise maximum when openpilot controls acceleration. With stock ACC it only displays the sign.

**Limit offset** uses Profile on a fresh Assist opt-in (Aggressive +15%, Standard +8%, Relaxed +0%). Choose a percentage for the same offset in every profile. The sign shows the limit before the offset. The driver’s set speed and the vehicle ceiling always apply. Autospeed can choose a lower speed. Normal cruise jerk and deceleration limits apply, so actual speed may exceed the target during a slowdown.

Only the truck camera supplies limits. A reading must remain sound for two seconds, within 5.5 m/s to 85 mph or 140 km/h in the cluster units. Smaller drops than 30 mph (about 48.3 km/h) take effect on the first qualified reading.

## Large drops

A drop of 30 mph or more waits for a second qualified lower reading. The latest value wins, even when the two differ. For example, with 75 mph held, 35 followed by 30 ends at 30 once confirmed.

- After two continuous seconds of valid blank readings, the same or a different lower sign can confirm. A shorter blank, missing frames or a counter gap cannot separate two identical signs.
- Without that blank, a **different** lower value must stay steady for at least two seconds and the truck must travel at least 40 metres during that uninterrupted reading. Flicker resets this measurement. The camera does not identify physical signs. The travel requirement rejects brief changes and changes while stopped, but a persistent second interpretation of one sign can still confirm.
- Confirmation expires after 3 km or three minutes from the last qualified sample of the first reading, whichever comes first. A qualified return to the held speed or above cancels the pending drop. Checksum, status and unit faults cancel it too. The held limit survives.

Before a sign qualifies there is no camera cap. A qualified sign survives cruise disengagement, camera expiry and camera faults. It clears when the onroad planner exits, including at drive end or a planner restart. This prevents carrying a sign into an unrelated drive. Missed signs, exits, work zones and conditional plates can leave the wrong limit in force indefinitely. Watch the road and adjust the set speed as needed.

The HUD reads fresh planner messages only. It hides the sign if the plan is stale. The planner never reads the display state. Generic speed-limit control and both Smart Cruise curve targets are bypassed on Rivian. The normal model and curve slowdown remain active.

## Existing settings

SpeedLimitMode retains Off (0), Information (1) and Assist (3). Warning (2) displays information only. SpeedLimitOffsetType percentage (2), SpeedLimitValueOffset and RivPilotPersonalitySpeedOffset carry over. Restored Off and fixed-unit offsets give zero. Selecting Assist with the stock Off offset and profile preference enabled selects Profile. Select 0% to explicitly keep zero. SpeedLimitPolicy, SpeedLimitSignConfirmedRaise, SpeedLimitAssistLossChime and RivPilotSetSpeedCeiling have no effect.
