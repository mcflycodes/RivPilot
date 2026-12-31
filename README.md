# RivPilot

Supervised driver assistance for Rivian R1T and R1S, built on [sunnypilot](https://github.com/sunnypilot/sunnypilot) 1.0 (which carries [openpilot](https://github.com/commaai/openpilot) 1.0), with a dedicated Rivian layer. Maintained by Marty Cannon at [`mcflycodes/RivPilot`](https://github.com/mcflycodes/RivPilot). Focused on **Gen 1 Rivians with a comma four**.

**Safety: RivPilot is not a self-driving system. You are responsible for the vehicle at all
times. Keep your eyes on the road and your hands ready to take control. Expect errors,
unexpected acceleration or braking, and missed hazards.**

RivPilot is not affiliated with, endorsed by or sponsored by Rivian Automotive, comma.ai,
sunnypilot or AdventurePilot. All trademarks belong to their owners.

---

## What is RivPilot, in plain terms?

RivPilot takes sunnypilot 1.0 — which already brings openpilot 1.0's driving models, MADS (separate steering and cruise control), model selection, Blendful lane centering, and Chestnut support — and adapts it specifically to how a Gen 1 Rivian behaves on the road.

Stock openpilot lists Rivian as a supported car. RivPilot exists for Rivian owners who want more control over how the truck steers, engages, follows, and reads speed limits, plus optional external-model experiments.

- **Base:** openpilot → sunnypilot → RivPilot. RivPilot is a sibling of [AdventurePilot](https://github.com/AdventurePilotDev/AdventurePilot), not a downstream fork of it — Rivian 1.0 builds on sunnypilot 1.0 directly and ports selected AdventurePilot ideas with credit (see [ATTRIBUTION.md](ATTRIBUTION.md)).
- **Scope:** comma four first. Larger-screen layouts exist for inherited sunnypilot settings, but RivPilot's releases and testing target **comma four**.
- **Where builds come from:** RivPilot 1.0 is developed on the repository's **`main`** branch and released on **[GitHub Releases](https://github.com/mcflycodes/RivPilot/releases)** (with official releases also promoted to the `release` and `dev` update branches). The legacy `rivpilot` OTA branch is older Build 11 lineage — see [Decisions to weigh before installing](#decisions-to-weigh-before-installing-rivpilot) so you get the build you intend.

## What sets RivPilot apart?

What you actually notice on the road, compared with running stock openpilot 1.0 or stock sunnypilot on a Gen 1 Rivian:

### 1. Rivian stalk and engagement behavior built around Rivian's hardware
- **Rivian stalk engagement (introduced in Build 17, on by default from Build 18 on supported setups):** designed to **closely mimic the stock Rivian stalk**, so you use familiar stalk pulls instead of learning a new button routine. If you prefer Unified Engagement Mode, as in Build 16, turn it off while parked and the change applies on your next drive. See the gesture guide below.
- **MADS steering/cruise separation tuned for Gen 1 angle steering:** MADS is on by default and works with Rivian stalk engagement (on by default on supported setups) or with Unified Engagement Mode when stalk engagement is off. You can steer without cruise, run cruise without steering, or run both — and press the brake without necessarily losing steering (see brake behavior below).
- **Angle-harness handling and limits made for Rivian:** angle steering works down to low speed, with Rivian-specific calibration, automatic harness detection, and low-speed steering smoothing.

### 2. Optional Blendful lane centering — on by default for compatible models
- **Blendful (Alpha)** adds a gentle, lane-line-confidence-weighted nudge toward lane center on top of your driving model's path, helping reduce off-center lane positioning.
- It turns itself down when you're signaling a lane change, turning, or when the model appears to be steering around something — it is a nudge, **not** a separate lane-centering controller.
- It is **on by default**, and your own saved on/off choice is always respected.
- **Model requirement:** Blendful runs on the tinygrad custom-model path (for a compatible custom model you select) and on JetLink's big-model path. It does **not** run on the built-in stock Default model runner. Find it under **Settings → Models → Blendful (Alpha)**.

### 3. Rivian-specific following, stop gap, and camera speed-limit tuning
- **Following gap by driving profile:** tune how closely RivPilot follows in Relaxed, Standard, and Aggressive modes (defaults adjust the stock comfort gap by `0%`, `-5%`, and `-10%`). On comma four these are right in **Settings → Driving** while parked.
- **Stop distance setting:** choose your preferred stop distance behind a lead vehicle (default `6.0 m`; shorter choices apply at lower set speeds).
- **Camera speed-limit display or Assist:** RivPilot can show the speed limit read by the truck's camera, or optionally cap cruise speed to that limit plus an offset.
  - **Default is Information only** — it displays the limit and never changes your speed unless you choose Assist while parked.
  - **Assist mode** caps cruise to the recognized camera sign plus an offset (fixed percentage or per-profile defaults: Relaxed `0%`, Standard `+8%`, Aggressive `+15%`). It never raises your chosen set speed.
  - **Read this caveat before using Assist:** camera limits come **only from the truck's camera sign reader**, not map data. The camera can read a side/ramp sign differently from the truck's map-fused cluster display, and a confirmed limit stays remembered until another sign is confirmed. Assist can therefore hold an outdated lower limit on a faster road. If you use Assist, watch the HUD limit and be ready to override. (See [Decisions to weigh before installing](#decisions-to-weigh-before-installing-rivpilot).)

### 4. Smoother stops, turns, and startup behavior on Rivian
These are built into Rivian's integration and work automatically when you have the matching hardware (no extra switches to hunt for, beyond normal engagement prerequisites):
- **Steadier brake-hold at a standstill** on the angle + longitudinal setup: keeps the truck braked behind a stopped lead instead of creeping on a momentary model prediction, then releases cleanly on resume.
- **Better stopped-lead radar continuity:** keeps short-range radar information for continuity while filtering out guardrail-like false leads, and holds a confirmed lead briefly across track-slot changes.
- **High-angle steering assist past 90° of wheel angle:** on angle steering with MADS, when the wheel goes past 90° in a sharp turn the angle channel pauses and bounded torque assist can help while moving (yielding to your hands), returning smoothly as the wheel comes back toward center. At a standstill it requests no torque during this pause.
- **Your settings survive a rough startup:** if the car isn't cleanly recognized on startup, alpha longitudinal, cruise step settings, and speed-limit mode are kept instead of being silently reset.

### 5. JetLink v0.11.2 integrated for external driving models (experimental, off by default)
- **What it is:** JetLink lets an external computer you supply — such as a Mac, Linux PC, or Jetson over USB 3 (Android phone USB also supported), or an iPhone/iPad in iPhone/iPad mode — run a larger driving model while your comma handles vehicle controls. Without JetLink (or with it switched off), the comma's local model drives.
- **JetLink vs Chestnut:** JetLink uses external compute *you* bring (for example a laptop to test big models without buying hardware). **Chestnut** is comma's dedicated GPU accessory with its own hardware path — Chestnut capability is inherited from sunnypilot, and Chestnut big-model weights are not bundled inside RivPilot's download archive. Both use the same comma USB port and cannot be used at the same time.
- **Off by default:** the public default is Off, so out-of-the-box driving is local. Modes are Off, USB (external computer), or iPhone/iPad USB. Turn it on only while parked/offroad.
- **Where to enable:** on larger screens under **Settings → Device → Jetlink (Experimental)**; on comma four use **Sunnylink → Device → Jetlink (Experimental)** (the comma four screen has no native JetLink row). Match your external host app/server to **JetLink v0.11.2**.
- **Power and cable:** use a direct USB 3 cable for external hosts. In USB and iPhone modes JetLink stops drawing power over the USB-C data port, so **your comma must stay powered by its normal vehicle power connection**.
- **If the link drops while big model is driving:** RivPilot hands control back to the local model and warns **TAKE CONTROL** for about 5 seconds — it does not automatically disengage from that warning alone, **and the local model's history is reset on handback**. Treat that warning as a real takeover request.

---

## Rivian stalk engagement (introduced in Build 17, on by default from Build 18)

Rivian stalk engagement is designed to feel close to the **stock Rivian stalk**. On supported setups it is **on by default from Build 18**. If you change the setting while parked, it applies on your **next drive**.

**Updating from Build 17?** On your first start of Build 18, Rivian stalk engagement is turned on once, even if it was off in Build 17 — and takes effect on your next drive. After that your choice is saved: if you turn it off afterwards, it stays off. If you boot Build 17 again and then return to Build 18, it turns on once more.

**Requirements:** Gen 1 Rivian with **angle steering** and the **longitudinal (radar) kit**, with MADS enabled and **RivPilot speed control** (`alpha longitudinal` in **Settings → Developer**) turned on. When Rivian stalk engagement is enabled it replaces Unified Engagement Mode on your next drive. If you turn it off, the stalk uses Unified Engagement Mode if you have it enabled (as in Build 16).

| What you do with the stalk | What the truck does |
|---|---|
| **Flick up lightly once, release within ~1 second** (from about 5 mph up, brake released) | Turns **steering** on. If cruise is already on, steering is added and your set speed stays as it was. Flicking again leaves steering on. |
| **Pull all the way up** (to the full/second detent) | Turns **both cruise and steering off**, cleanly, even at a stop. |
| **Pull down one step, then release** | Selects **cruise only** when the truck accepts cruise — if steering was on, it turns off and you steer manually. If cruise refuses, existing steering stays on. |
| **Pull all the way down** (to the second detent, about 4.5 mph or above from off) | Turns on **cruise and steering** if the truck accepts cruise. Below ~4.5 mph from off it does nothing. If cruise is already on, your set speed does not change. |
| **Pull all the way down and hold (~0.5 s)** | When starting cruise or pulling away from a stop, recalls an earlier saved set speed (if one is saved). |
| **Press the brake** | Always cancels **cruise**. Steering follows your brake setting (default **Remain Active** keeps angle steering on). |

**Starting again from a stop or at crawl speed:**
- **Cruise + steering on at a stop:** a brief **full** pull-down (second detent) keeps the brake hold. **Hold the full pull-down until the truck moves** to pull away (the resume request becomes eligible after ~0.5 s and the car still has to be willing to move). Holding the full pull-down can also recall a saved set speed as the truck pulls away. A one-step pull-down instead selects cruise only and turns steering off.
- **Cruise-only at low speed (below ~4.5 mph):** a **full** pull-down keeps the hold and may show one *Car Not Ready* notice — use the **accelerator** to pull away.
- **From off below ~4.5 mph:** a full pull-down does nothing.
- **The truck's normal cruise rules still apply:** stock ACC can refuse a fresh cruise start below ~20 mph with no lead vehicle ahead. When you deliberately drop to cruise-only, RivPilot reminds you to steer manually and does **not** automatically re-add steering.

**Tips for getting used to it:**
- Let the stalk return to center between separate moves (pause briefly between taps; leave it centered for about **0.75 s** after a full pull-up cancel).
- Because it is new, **try it first on a quiet road** where you have room to react.

**How to turn Rivian stalk engagement off (or back on) — parked / offroad only, applies next drive:**
- **On a larger comma screen:** turn it off or on in **Settings → Steering → Customize MADS → Rivian Stalk Engagement** while parked.
- **On comma four:** there is no native on-screen row. Turn it off or on in **Sunnylink → Steering → MADS Settings → Rivian Stalk Engagement** while parked (Sunnylink itself is off by default — enable and pair it in **Settings → Sunnylink** first).
- While in MADS settings you can also choose what the brake pedal does to steering: **Remain Active** (default on angle), **Pause**, or **Disengage**. Steering pull gestures require the brake released.

---

## Hardware and vehicle decisions: what works on your Rivian?

### Vehicle and harness compatibility
- **Highly recommended harness:** for full compatibility with this build, we **highly recommend the [XNOR Extreme Dev Kit](https://xnor.shop/products/r1s-r1t-gen1-extreme-dev-kit)** for 2022–2024 Gen 1 R1T and R1S. It combines angle steering control and all the features of XNOR's Longitudinal Upgrade in one box, which is the hardware stalk engagement and RivPilot speed control need. The [table below](#steering-and-speed-control-setups-detected-automatically) compares it with other setups.
  - **What's in the kit:** the car harness, the integrated harness box, a fuse tap for power and an OBD-C extension cable (about 8 ft / 2.5 m). It connects to a comma four or comma 3X over a single USB-C cable, with no second device to install or power. A second USB-C cable is only needed in rare cases, to update its firmware from a PC or phone.
  - **Angle or torque:** angle control commands the steering position directly, while torque control only requests a force on the wheel. The kit also stays compatible with torque control, and RivPilot detects your hardware automatically.
  - **Before you order:** XNOR sells it as a development and research kit, not certified automotive safety equipment. See the [product page](https://xnor.shop/products/r1s-r1t-gen1-extreme-dev-kit) for its intended use and terms. XNOR's [Rivian guide](https://wiki.xnor.shop/docs/rivian) and [installation instructions](https://wiki.xnor.shop/docs/rivian/installation) cover fitting a harness.
- **Primary target:** **2022–2024 Gen 1 R1T and R1S** with **comma four** and the **Rivian A** harness connector. That covers the standard harness kit parts (harness box, comma power, OBD-C cables, mount).
- **2025 models:** inherited car-port definitions also list **2025 R1T and R1S** with the **Rivian B** connector, and RivPilot includes basic Gen 2 detection. **Do not treat that listing as road-validated RivPilot 1.0 support for 2025 trucks.** Gen 2 hardware behaves differently (including passive behavior on some angle-marker configurations). Gen 1 2022–2024 is what RivPilot 1.0 is built and tested for.
- **Comma 3 / comma 3X:** larger-screen menus in the source support them, but RivPilot's 1.0 prebuilt releases are built and validated for **comma four**. Don't assume the archive runs unchanged on older comma hardware.

### Steering and speed-control setups (detected automatically)
RivPilot detects your harness type and options from CAN automatically (`angle` vs `torque`, longitudinal kit presence, R1T vs R1S geometry on angle R1T). **You do not manually select a wheelbase or toggle torque vs angle in settings.**

| Hardware on your truck | Steering | Speed control (throttle/brake) | Good to know before choosing |
|---|---|---|---|
| **Torque harness** | Truck's native torque steering | Stock truck ACC normally; limited alpha longitudinal can be opted into on supported setups (**Settings → Developer → alpha longitudinal**, parked; off/unset by default) | Simplest hardware path. Torque steering has limited torque authority; limited torque uses brake-to-disengage behavior. |
| **Angle harness** | Angle steering (strong low-speed steering, independent steering/cruise via MADS) | Stock truck ACC | Enables MADS steering/cruise separation and angle steering benefits. Without the longitudinal kit you do not get RivPilot throttle/brake control. |
| **Angle harness + longitudinal (radar) kit** | Angle steering with MADS | RivPilot speed control when alpha longitudinal is enabled | Required for **Rivian stalk engagement** and full RivPilot longitudinal control. **Depends on live radar:** fresh radar is required to engage and to apply positive acceleration; if radar data is lost while engaged, braking remains available until you disengage. |

---

## Decisions to weigh before installing RivPilot

Be clear on these tradeoffs — they matter more than feature lists.

1. **Which release channel am I actually installing?**
   - RivPilot 1.0 builds (Build 17+) are **GitHub Releases** published from **`main`** (Build 15 and Build 16 were built on the former `sp-1.0` branch, now merged into `main`) with attached archives and checksums named after the release tag for new builds.
   - The legacy `rivpilot` OTA branch is **Build 11** on AGNOS `20.6`. For RivPilot 1.0, follow [Installing and updating](#installing-and-updating) and use the `release` branch for official updates.
2. **OS version (AGNOS) and Panda firmware tradeoffs.**
   - RivPilot 1.0 expects **AGNOS `20.8-sunnypilot.1`** (sunnypilot's system image), not Build 11's AGNOS `20.6`. Moving between RivPilot 1.0 and Build 11 or another branch can involve an OS image change. The manual install guide requires matching AGNOS before swapping trees and stops on a mismatch.
   - The bundled internal **Panda firmware is debug-signed** (with matching debug-capable bootstub) so Rivian openpilot alpha longitudinal control is permitted; on stock release-signed firmware that Rivian longitudinal flag is refused. **Rivian safety limits still apply:** message allowlists, relay checks, and acceleration limits remain enforced.
   - The internal Panda is reflashed automatically when its firmware differs. The external Rivian longitudinal kit's firmware is separate and left owner-managed.
   - **Rollback is not a one-click settings toggle** on prebuilt archives. Moving between releases or back to another fork may mean restoring the prior OS image, Panda firmware, and a saved settings backup. Back up before changing builds and know your rollback path first.
3. **Default model vs models you download.**
   - Out of the box on a fresh install the local model is the built-in **Default model (Scarab)** — no download needed.
   - You can pick compatible models from the catalog while parked in **Settings → Models → Select model** (catalog access requires network availability; invalid/missing downloads fall back to the packaged model).
   - Model choice changes real driving feel — including corners and pull-away acceleration. Larger or external models are not automatically better on every road.
4. **Where settings live on comma four (some are only in Sunnylink).**
   - On comma four's own screen you get **Driving** (speed limits, limit offset, following/stop gap), **Models** (including model selection and Blendful), **Developer** (alpha longitudinal), **Software**, and **Sunnylink**.
   - Several steering/MADS and JetLink toggles do **not** have a native comma four menu row — including **Rivian Stalk Engagement**, **MADS brake mode**, **Lane Turn Desire**, and **JetLink**. On comma four those live in **Sunnylink** (while parked), which is off by default until you enable and pair it.
5. **Known driving limitations — plan to stay engaged:**
   - Braking can still be **late or gentle at red lights with no lead vehicle**, and **late or harder than expected approaching slowing queues**.
   - Tight corners, complex intersections, poor lane markings, rain, glare, and stopped vehicles all remain situations where you must be ready to steer and brake.
   - Speed-limit recognition on comma can disagree with the truck's cluster (which fuses map data). In default **Information** mode that's informational only; in **Assist** mode it can affect your cruise target.
   - Lane changes, turn desire options, and similar automations are **off by default** and require your verification of surrounding traffic. Driver monitoring and attentive supervision are required at all times.

## Installing and updating

> **Parked and offroad only.** Never install, uninstall, or switch branches while driving. Do this with the truck parked, ignition off / offroad, on stable power (and enough 12 V charge for the full procedure). Back up your settings and know your rollback plan before you start.

For built-in updates, install the `release` branch on-screen or over SSH. You can also install a release archive manually.

### Install release with comma's on-screen installer

Use this for a fresh install on comma four with AGNOS `20.8-sunnypilot.1` and a [supported Gen 1 Rivian harness](#vehicle-and-harness-compatibility). If you're already on the `release` branch, update through **Settings → Software**. Build 11 devices on AGNOS `20.6` need a supported OS upgrade first. On any other OS version, RivPilot starts its own OS update at first boot, which this guide doesn't cover.

The installer replaces the openpilot software folder. Back up custom files and scripts off-device and record your settings and SSH key setup. **Already running RivPilot? Don't use Settings → Software → uninstall RivPilot to switch to `release`.** It restarts the device into a factory reset, and confirming **reset & erase** deletes everything stored on it, including settings, SSH keys, custom files and saved drives. If you reach **factory reset** by mistake, choose **cancel**. To move to `release` and keep your data, use the [SSH branch install](#option-1--release-branch-install-supports-automatic-updates).

1. With the truck parked and offroad, keep the device on stable power and have Wi-Fi ready. On the setup screen, use **slide to install custom software**.
2. Read the warning, tap **next**, connect to Wi-Fi, and tap **choose software**. In **custom software URL...**, enter `mcflycodes/release` or [https://installer.comma.ai/mcflycodes/release](https://installer.comma.ai/mcflycodes/release). Both install the official `release` branch from RivPilot.
3. Confirm the URL and let the download and install finish. Stay parked and keep power and Wi-Fi connected until the device boots.
4. On Build 19 or later, check **Settings → Software** for the RivPilot 1.0 build and `release` branch. Keep **Target Branch** on `release` for official builds. While parked, the selector shows whichever of `release` and `dev` the updater finds. Automatic updates are on by default. If you use Sunnylink, leave **Disable Updates** off in its Software settings to keep getting official updates while parked.

See [RivPilot Releases](https://github.com/mcflycodes/RivPilot/releases) for published builds or [Option 2](#option-2--download-a-github-release-archive-manual-install) for manual archive installation.

### Option 1 — Release branch install (supports automatic updates)
- The **`release`** branch carries official builds. It contains the same verified files as the promoted release archive, plus the Git history the built-in updater needs.
- **Before using this method:** you need an existing install at `/data/openpilot` already running AGNOS `20.8-sunnypilot.1` (for example Build 15 or Build 16) plus SSH access (SSH keys configured in **Settings → Developer**). Older Build 11 installs on AGNOS `20.6` need an OS update path outside this guide first.
- **What you get:** install the branch once on a parked comma four, and from then on **Settings → Software** can download and apply future promoted releases over the air while offroad (updates are allowed by default).
- The **`dev`** branch also carries development builds and release candidates with their own GitHub prereleases and tags.
- Full step-by-step parked install, verification, and rollback commands are in **[docs/INSTALLING.md](docs/INSTALLING.md)**.

### Option 2 — Download a GitHub release archive (manual install)
- New releases attach an archive and checksum named after the tag, plus `receipt.json` and verification files. Builds 17 and 18 keep their original `prebuilt.tar.gz` and `prebuilt.tar.gz.sha256` assets.
- Before using the archive, verify the download on a Linux computer from the directory containing both files:

  ```sh
  read -r -p "Release tag: " TAG
  case "$TAG" in
    rivpilot-1.0-build-17|rivpilot-1.0-build-18) ARCHIVE=prebuilt.tar.gz ;;
    *) ARCHIVE="$TAG.tar.gz" ;;
  esac
  sha256sum -c "$ARCHIVE.sha256"
  ```

- **Important:** a manually unpacked archive is a **git-less tree** (no `.git` directory). It runs normally (the `prebuilt` marker skips compilation), **but the built-in updater cannot fetch branch updates without Git** and will log updater errors if left trying to update it. Choose the branch install above if you want built-in updates. Future builds installed by archive require manually installing the new release archive (see [docs/INSTALLING.md](docs/INSTALLING.md)).

### Updating and rolling back
- **On a branch install:** the built-in updater checks the chosen channel while offroad and stages updates for a parked restart. Select `release` or `dev` under **Settings → Software → Target Branch**.
- **Switching OS / firmware / branches:** moving between AGNOS versions (for example Build 11's AGNOS `20.6` vs RivPilot 1.0's AGNOS `20.8-sunnypilot.1`) carries real risk if interrupted. The install guide covers same-AGNOS installs only and stops on a mismatch.
- **Rollback:** keep your pre-install settings backup and rollback tree. Rolling back on prebuilt installs is a parked same-AGNOS tree restore procedure, not a one-click settings button — full steps in [docs/INSTALLING.md](docs/INSTALLING.md).

For a custom parked screen saver, copy a PNG to `/data/media/0/branding/logo.png`.
White or gray pictures work best because the screen saver tints them.
It will appear the next time the screen saver starts. Remove the file to restore the RivPilot text.

**Links worth keeping handy:**
- [GitHub Releases](https://github.com/mcflycodes/RivPilot/releases) — published builds and release notes
- [docs/INSTALLING.md](docs/INSTALLING.md) — step-by-step parked install, verification, update and rollback procedure
- [GitHub Issues](https://github.com/mcflycodes/RivPilot/issues) — bug reports (GitHub Discussions is not enabled)
- [ATTRIBUTION.md](ATTRIBUTION.md): what RivPilot is built from, at which commits, under which licenses.
- [docs/RIVIAN_HARNESSES.md](docs/RIVIAN_HARNESSES.md) — detailed harness, MADS, and stalk engagement behavior
- [docs/WIREGUARD.md](docs/WIREGUARD.md) — optional WireGuard userspace tools (off by default, no tunnel preconfigured; set up and enable your own tunnel yourself).
- [docs/RIVIAN_SPEED_LIMITS.md](docs/RIVIAN_SPEED_LIMITS.md) — camera speed-limit modes and Assist rules
- [docs/CARS.md](docs/CARS.md), [docs/SAFETY.md](docs/SAFETY.md), [docs/LIMITATIONS.md](docs/LIMITATIONS.md)
- [docs/RIVPILOT_SYNC.md](docs/RIVPILOT_SYNC.md): how RivPilot takes a new sunnypilot master.
- [docs/RELEASING.md](docs/RELEASING.md) — release naming and maintainer release procedure

## License and acknowledgments

Every component keeps its own license: [openpilot's MIT license](LICENSE),
[sunnypilot's custom license](LICENSE.md) and the license files of each submodule. The custom
license requires explicit written permission for commercial, for-profit or closed-source use.

This software is licensed under a custom license requiring permission for use.

This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.

### Upstream licensing notice

Reproduced verbatim from sunnypilot's `README.md` at
[`273a337e40`](https://github.com/sunnypilot/sunnypilot/blob/273a337e4017665a383d8dbbc1f2fd9735d769a9/README.md):

> sunnypilot is released under the [MIT License](LICENSE). This repository includes original work as well as significant portions of code derived from [openpilot by comma.ai](https://github.com/commaai/openpilot), which is also released under the MIT license with additional disclaimers.
>
> The original openpilot license notice, including comma.ai’s indemnification and alpha software disclaimer, is reproduced below as required:
>
> > openpilot is released under the MIT license. Some parts of the software are released under other licenses as specified.
> >
> > Any user of this software shall indemnify and hold harmless Comma.ai, Inc. and its directors, officers, employees, agents, stockholders, affiliates, subcontractors and customers from and against all allegations, claims, actions, suits, demands, damages, liabilities, obligations, losses, settlements, judgments, costs and expenses (including without limitation attorneys’ fees and costs) which arise out of, relate to or result from any use of this software by user.
> >
> > **THIS IS ALPHA QUALITY SOFTWARE FOR RESEARCH PURPOSES ONLY. THIS IS NOT A PRODUCT.
> > YOU ARE RESPONSIBLE FOR COMPLYING WITH LOCAL LAWS AND REGULATIONS.
> > NO WARRANTY EXPRESSED OR IMPLIED.**
>
> For full license terms, please see the [`LICENSE`](LICENSE) file.

### User data

Also from sunnypilot's `README.md` at the same commit; it applies to RivPilot unchanged:

> By default, sunnypilot uploads the driving data to comma servers. You can also access your data through [comma connect](https://connect.comma.ai/).
>
> sunnypilot is open source software. The user is free to disable data collection if they wish to do so.
>
> sunnypilot logs the road-facing camera, CAN, GPS, IMU, magnetometer, thermal sensors, crashes, and operating system logs.
> The driver-facing camera and microphone are only logged if you explicitly opt-in in settings.
>
> By using this software, you understand that use of this software or its related services will generate certain types of user data, which may be logged and stored at the sole discretion of comma. By accepting this agreement, you grant an irrevocable, perpetual, worldwide right to comma for the use of this data.

Thanks to comma.ai, sunnypilot, AdventurePilot and their contributors for the work RivPilot
is built on.

### RivPilot data and Sunnylink defaults

RivPilot-specific defaults outside that upstream notice: **Sunnylink starts disabled** on a fresh install (off until you opt in and register in **Settings → Sunnylink**), and Sunnylink's separate file **uploader opt-in is also off** by default. The inherited comma upload path and Sunnylink uploads are separate settings, and the on-road uploads toggle controls *when* regular uploads are allowed to run (onroad vs offroad only), not whether data is collected — review upload/data collection settings directly if you want uploads disabled.
