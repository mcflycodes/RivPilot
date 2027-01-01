# RivPilot

RivPilot brings supervised driver assistance to **Gen 1 Rivian R1T and R1S**
with a **comma four**. It builds on [sunnypilot](https://github.com/sunnypilot/sunnypilot)
and [openpilot](https://github.com/commaai/openpilot), with steering, cruise,
and stalk controls tuned for Rivian.

## Install RivPilot

Parked and offroad only — please read [Warnings](#warnings) before installing.

### What you need

- A **comma four**. RivPilot uses AGNOS `20.8-sunnypilot.1` — if yours is
  different, it asks to download and install the OS update (about 1 GB) on first boot.
- A **2022–2024 Gen 1 Rivian R1T or R1S** with a [supported harness](docs/RIVIAN_HARNESSES.md).
  The [XNOR Extreme Dev Kit](https://xnor.shop/products/r1s-r1t-gen1-extreme-dev-kit)
  is recommended for the full steering and speed-control features.
- Wi-Fi and stable power for the download and first boot.

### On-screen install (comma four)

1. On the setup screen, use **slide to install custom software**. Read the prompt,
   tap **next**, connect to Wi-Fi, then tap **choose software**.
2. In **custom software URL...**, enter `mcflycodes/release` or
   [https://installer.comma.ai/mcflycodes/release](https://installer.comma.ai/mcflycodes/release)
   to install RivPilot's official `release` branch, and confirm. Both go to the same installer.
3. Let the download and install finish. Stay parked and keep power and Wi-Fi
   connected while the device boots. If you see **update required** on first boot,
   tap **download & install** and keep it parked on power and Wi-Fi until the OS
   update finishes and restarts.

This installs the official `release` branch as a prebuilt Git checkout, with no
on-device compilation. Automatic updates are on by default.

### Updates and defaults

**Settings → Software** shows your installed RivPilot 1.0 build and the branch
you're running. Update there while parked. **Target Branch** offers `release`
and `dev` when available. Keep it on `release` for official builds, and leave
**Disable Updates** off in Sunnylink's Software settings if you use Sunnylink.

Normal updates keep your saved settings and custom files stored outside the
openpilot software folder on persistent storage.

- **Already on `release` or `dev`?** Update or switch between them in
  **Settings → Software** while parked. No reinstall or uninstall needed.
- **Coming from another fork, the legacy `rivpilot` branch, or a manual archive install?** The setup screen appears on new or
  factory-reset devices. **Factory reset erases all user content and data.** Copy anything
  you want to keep off the device first, including settings, SSH keys, custom
  files, and saved drives. On RivPilot, open **Settings → Software → uninstall RivPilot**,
  confirm **uninstall**, then choose **reset & erase** on **factory reset** to
  return to setup. Another fork's uninstall button may have a different name.

[Install guide and recovery notes](docs/INSTALLING.md)

## What sets RivPilot apart?

### Rivian stalk engagement

The stalk works much like the stock Rivian controls. Separate steering and cruise
(MADS) lets you run either one on its own, or both together. Rivian stalk engagement
is on by default on supported setups. It requires angle steering, the longitudinal
(radar) kit, MADS, and RivPilot speed control (**alpha longitudinal** under
**Settings → Developer**).

| Stalk gesture | What it does |
| --- | --- |
| Flick up one step and release within about a second | Adds steering from about 5 mph with the brake released. If cruise is running, its set speed stays the same and the engagement chime plays. |
| Pull all the way up | Turns steering and cruise off, including at a stop. |
| Pull down one step and release | Selects cruise only when the truck accepts it. If cruise is refused, steering that was already on stays on. |
| Pull all the way down | Turns on steering and cruise if the truck accepts cruise. From off, this works from about 4.5 mph. With cruise already running, it keeps the set speed. |
| Hold a full pull down | Can recall an eligible saved set speed when starting cruise or pulling away. |
| Press the brake | Cancels cruise. The MADS brake setting controls what happens to steering. **Remain Active** is the default with angle steering. |

With steering and cruise active at a stop, hold a full pull down until the truck
moves. A quick tap keeps the brake hold. With cruise only at crawl speed, use the
accelerator to pull away. Leave the stalk centered for about three-quarters of a
second after a full pull-up cancel before requesting steering again.

On comma four, use **Sunnylink → Steering → MADS Settings → Rivian Stalk Engagement**
while parked to change the setting for your next drive. Enable and pair Sunnylink
in **Settings → Sunnylink** first. The same MADS settings let you choose whether
braking keeps steering active, pauses it, or disengages it. Turning stalk engagement
off lets you use Unified Engagement Mode if enabled.

### Blendful lane centering

Blendful adds a gentle correction toward lane center when lane lines are clear. It
backs off for lane changes and turns. It is **on by default** on compatible custom
models and JetLink's big-model path. Find it under **Settings → Models → Blendful (Alpha)**.
The packaged Default model runs without a download. Its built-in runner does not use
Blendful.

### Driving profiles and camera speed limits

Choose **Relaxed**, **Standard** (default), or **Aggressive**. With RivPilot speed
control, roll the **right steering-wheel scroll wheel** up for a faster profile
or down for a slower one. Each notch moves one step. The selection stops at Relaxed
and Aggressive. The profile name appears briefly, and RivPilot saves your choice. You can also tap
**driving personality** in **Settings → Driving** while offroad.

| Profile | Driving feel | Default following gap | Assist offset in Profile mode |
| --- | --- | --- | --- |
| Relaxed | Gentler acceleration | Stock (0%) | +0% |
| Standard | Recommended default | 5% closer | +8% |
| Aggressive | Firmer gas and braking | 10% closer | +15% |

Following adjustments are relative to each profile's stock time gap. Aggressive
already uses a shorter stock gap (1.25 s versus 1.45 s for Relaxed and Standard).
A closer gap leaves less room if the vehicle ahead brakes hard.

The offsets in the table apply when **limit offset** shows **profile**. On a fresh
install, it can show **0%**, which caps every profile at the camera-read limit in
Assist. Tap **limit offset** while offroad to pick **profile** or a fixed
percentage. Assist never raises your chosen set speed.

In **Settings → Driving** while offroad, use **speed limits**, **limit offset**,
and **stop gap**. Use **relaxed follow** and **relaxed speed** or the matching
standard and aggressive rows to tune each profile.

**Camera speed limits are on by default in Information mode.** The **speed limits**
choices are **off**, **information**, and **assist**. **Information** displays the
truck's camera-read limit without changing your speed. A thought bubble marks a
remembered sign that may be outdated.

**Assist** caps cruise at the camera-read limit plus your offset when RivPilot
speed control (**alpha longitudinal**) controls acceleration. With stock ACC,
it only displays the sign. Assist uses camera signs alone, with built-in checks
for isolated false readings. It holds the last confirmed sign until another is
confirmed, so it can keep you at an older, lower limit on a faster road. Press
the accelerator to override it temporarily. [Speed-limit modes and offsets](docs/RIVIAN_SPEED_LIMITS.md)

### Stops, turns, and lane changes

- **Steadier stops:** on angle steering with RivPilot speed control, brake hold keeps
  the truck stopped behind a lead vehicle until it's ready to resume. Short-range
  radar keeps track of the lead while filtering out guardrail-like false leads.
- **Stop gap:** choose the distance behind a stopped lead in **Settings → Driving**
  while offroad. The default is 6.0 m. Shorter choices apply only at set speeds up
  to about 30 mph.
- **Sharper turns:** angle steering can hand off to limited torque assist in a sharp
  turn at low speed, then return to angle steering as the wheel straightens.
- **Lane-change nudges:** a gentle steering-wheel nudge can start a signaled lane change.
  Blind-spot detection still blocks the move when it detects a vehicle.
- **Settings survive a rough startup:** if the truck isn't cleanly recognized on
  startup, RivPilot keeps your alpha longitudinal, cruise step, and speed-limit settings.

### JetLink external models

JetLink is **experimental and off by default**. It can run a larger driving model
on a compatible computer or mobile device while your comma handles vehicle controls.
With JetLink off, the comma uses its local model.

On comma four, use **Sunnylink → Device → Jetlink (Experimental)** while parked.
Match the host to JetLink v0.11.2, use a direct USB 3 cable, and keep the comma on
its normal vehicle power connection. JetLink and comma's Chestnut accessory use the
same USB port. If JetLink drops while driving, the model switches back to local and
the device asks you to take control.

### WireGuard VPN tools included

RivPilot ships the official userspace programs `wireguard-go` and `wg` in
`/data/openpilot/third_party/wireguard/`. Connect your comma four to your own
VPN for uses like remote SSH without sourcing or building the tools. WireGuard
is off by default. You provide the keys, tunnel configuration, and startup
setup. Files in `/data/wireguard/` survive normal updates.
[WireGuard setup guide](docs/WIREGUARD.md)

### Prebuilt official builds and update channels

- **Prebuilt installs and updates** run directly from the official `release` branch
  without compiling on the device.
- **Update channels** are `release` for official builds and `dev` for development
  builds, release candidates, and official builds. **Target Branch** lists those
  channels when available. **Settings → Software** shows the branch you're running.
- **Verified downloads** include SHA-256 checksums and build manifests with tagged
  official builds on [GitHub Releases](https://github.com/mcflycodes/RivPilot/releases)
  so you can check the files before manual recovery.

## Vehicle and harness compatibility

RivPilot 1.0 targets **2022–2024 Gen 1 R1T and R1S** with the **Rivian A** connector
and comma four. Releases are built and tested for that combination. The inherited
vehicle list also includes Gen 2 entries, which are outside this supported setup.

The XNOR Extreme Dev Kit combines angle steering and the longitudinal kit in one box.
See the [Rivian harness guide](docs/RIVIAN_HARNESSES.md) for hardware details.

### Steering and speed-control setups (detected automatically)

RivPilot detects your harness and steering setup automatically.

| Hardware | Steering | Speed control |
| --- | --- | --- |
| Torque harness | Factory torque steering, with limited steering authority | Stock adaptive cruise normally. Supported setups can opt into limited alpha longitudinal. |
| Angle harness | Angle steering at low speed and separate steering and cruise through MADS | Stock adaptive cruise. |
| Angle harness + longitudinal (radar) kit | Angle steering with MADS, including Rivian stalk engagement | RivPilot speed control with alpha longitudinal enabled. Fresh radar is required to engage and accelerate. If radar drops while engaged, braking stays available until disengagement. |

[Release notes](https://github.com/mcflycodes/RivPilot/releases) ·
[Report an issue](https://github.com/mcflycodes/RivPilot/issues) ·
[Attribution](ATTRIBUTION.md)

## Warnings

- **Parked and offroad only.** Stay parked with stable power and Wi-Fi when
  installing, updating, or switching branches.
- **Stay in control.** RivPilot is driver assistance. Stay attentive and ready to
  steer or brake at all times.
- **Back up before a fresh install.** Normal updates keep files outside the
  openpilot folder, but reinstalling replaces that folder and factory resetting
  erases everything on the device.
- **Factory reset wipes all device data.** **uninstall RivPilot** restarts into
  **factory reset**. Confirming **reset & erase** deletes settings, SSH keys, custom
  files, and saved drives. Back up first, or choose **cancel** if you opened it by mistake.
- **Legacy pre-1.0.** The frozen `rivpilot` branch is Build 11 on AGNOS `20.6`.
  It is outside supported RivPilot 1.0 installs and switching to it requires an OS image change.

## License and acknowledgments

RivPilot is not affiliated with, endorsed by or sponsored by Rivian Automotive, comma.ai,
sunnypilot or AdventurePilot. All trademarks belong to their owners.

Every component keeps its own license: [openpilot's MIT license](LICENSE),
[sunnypilot's custom license](LICENSE.md) and the license files of each submodule. The custom
license requires explicit written permission for commercial, for-profit or closed-source use.

This software is licensed under a custom license requiring permission for use.

This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.

See [sunnypilot's upstream license and notices](https://github.com/sunnypilot/sunnypilot/blob/273a337e4017665a383d8dbbc1f2fd9735d769a9/README.md#licensing)
and [LICENSE](LICENSE) for the upstream terms, and [Attribution](ATTRIBUTION.md)
for pinned upstream commits and versions.

### Data and Sunnylink defaults

Sunnylink is off by default. To use it, opt in and register under **Settings → Sunnylink**.
Its separate file uploader also starts off and requires its own opt-in. Regular comma
uploads can run onroad by default; the on-road uploads toggle controls when regular
uploads run, and turning it off limits regular uploads to offroad rather than disabling
them. For what upstream logs and uploads, see [sunnypilot's upstream data and logging notes](https://github.com/sunnypilot/sunnypilot/blob/273a337e4017665a383d8dbbc1f2fd9735d769a9/README.md).

Thanks to comma.ai, sunnypilot, AdventurePilot and their contributors for the work RivPilot is built on.
