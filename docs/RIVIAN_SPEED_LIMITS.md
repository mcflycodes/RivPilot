# Rivian camera speed limits

On comma four, open **Settings → Driving** while offroad. Changes apply on the next drive.

- **Off** ignores camera signs.
- **Information** (default) displays the accepted sign. Speed is unaffected until you choose Assist. A white LIMIT is current. An orange HELD is the last accepted sign while the camera is blank, faulty or qualifying another sign.
- **Assist** also lowers the cruise maximum when openpilot controls acceleration. With stock ACC it only displays the sign.

**Limit offset** defaults to Profile (Aggressive +15%, Standard +8%, Relaxed +0%). Choose a percentage for the same offset in every profile. The sign shows the limit before the offset. The driver’s set speed and the vehicle ceiling always apply. Autospeed can choose a lower speed. Normal cruise jerk and deceleration limits apply, so actual speed may exceed the target during a slowdown.

Only the truck camera supplies limits. A reading must remain sound for two seconds, within 5.5 m/s to 85 mph or 140 km/h in the cluster units. A drop of at least 30 mph (about 48.3 km/h) from the accepted sign needs another reading of that value within 3 km, separated by two seconds of no sign or another plausible sign. Smaller drops take effect on the first qualified reading. Checksum, status or unit faults cancel confirmation. Missing or stale frames interrupt qualification without counting as separation.

Before a sign qualifies there is no camera cap. A qualified sign survives cruise disengagement, camera expiry and camera faults. It clears when the onroad planner exits, including at drive end or a planner restart. This prevents carrying a sign into an unrelated drive. Missed signs, exits, work zones and conditional plates can leave the wrong limit in force indefinitely. Watch the road and adjust the set speed as needed.

On an angle harness, **MADS** enables steering without cruise. **MADS brake** selects whether braking keeps, pauses or ends steering.

## Existing settings

SpeedLimitMode retains Off (0), Information (1) and Assist (3). Warning (2) displays information only. SpeedLimitOffsetType percentage (2), SpeedLimitValueOffset and RivPilotPersonalitySpeedOffset carry over. Off and fixed-unit offsets give zero until a percentage is selected. SpeedLimitPolicy, SpeedLimitSignConfirmedRaise, SpeedLimitAssistLossChime and RivPilotSetSpeedCeiling have no effect.
