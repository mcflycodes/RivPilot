# RivPilot

Experimental driver assistance for Gen 1 Rivian R1T and R1S vehicles with a comma four,
built on AdventurePilot.

**Safety: RivPilot is not a self-driving system. You are responsible for the vehicle
at all times. Keep your eyes on the road and your hands ready to take control.
Expect errors, unexpected acceleration or braking, and missed hazards. Read the
[disclaimer](DISCLAIMER.md) before installing or using it.**

## What it is, and what it is not

RivPilot is one person's fork aimed at more predictable driving on a Gen 1 Rivian. The
lineage is [comma.ai openpilot](https://github.com/commaai/openpilot) →
[sunnypilot](https://github.com/sunnypilot/sunnypilot) →
[AdventurePilot](https://github.com/AdventurePilotDev/AdventurePilot) → RivPilot.
Upstream functionality and limitations remain unless a change is listed below.

It is experimental software, not a supported product. It has been driven on one truck.
No support or response time is promised. Issues are welcome and pull requests are considered.

## Vehicles and hardware

The target is a Gen 1 Rivian R1T or R1S with a comma four and the xnor Extreme Dev Kit
harness that AdventurePilot uses. All development and road use so far has been on one Gen 1
R1T with a comma four. **The R1S is untested in this fork**, as is the comma 3X user interface
on the road, and other harnesses, vehicle firmware, devices,
generations and vehicles. This is not a claim of general compatibility or road safety. Confirm
hardware and vehicle support with AdventurePilot before installing.

## Features

| Area | Available now | Still planned or unverified |
|---|---|---|
| Speed Limit Assist | Rivian enablement (Assist mode **default ON** for Rivian); automatic changes both ways; fresh-limit safeguards; from Build 11, the truck's camera sign reading outranks the map limit while it is valid, with the map as fallback (not yet driven); tested with a configurable +15% offset; the set speed is the ceiling unless the Build 11 set speed ceiling setting allows more (**default Always**); opt-in sign-confirmed raise on exact camera and map agreement (**default OFF**; from Build 11 it also needs that ceiling on Highways or Never) | Broad road validation; reliable interpretation of every posted limit |
| Driving profile speed offset | Percentage offset follows the driving profile (Aggressive +15%, Standard +8%, Relaxed 0%); in every offset mode it also scales speed recovery's catch-up by profile; **default ON**; toggle on the comma 3X, and from Build 10 also on the comma four and in sunnylink | Broad road validation |
| Clear-road speed recovery | Bounded catch-up toward the set speed in Autospeed when the model is nearly neutral on a clear road (**default ON**) | Broad road validation |
| Lane changes | Rivian lane changes need the signal and a nudge in every mode except Off; steering pauses on a blind spot or driver hand-back and resumes when the driver's path matches RivPilot's | Broad road validation |
| comma four set-speed display | The set-speed box keeps the driver's selection; a line under it shows a different planner target and why; from Build 10, a speed-limit sign in the top right shows the limit RivPilot is using (or a valid camera reading when there is none), a target badge when the limit holds the speed below the selection or a confirmed sign raises it, and a camera tag when a valid camera reading disagrees | On-device check of the speed-limit sign |
| Combined speed control | Experimental, **default OFF**; the settings screens lock it while driving. Cruise holds the set speed; the model gets the speed for a stop, a slowdown the map does not contradict, a standstill or a collision warning; amber set-speed box while the model has it, red `NO MAP` for model stops without map confirmation; offline replay evidence only | Road validation; driver attention required at every intersection |
| Map lookup | Automatic parked download of a regional OpenStreetMap control map; offline stop-sign and signal lookup that corroborates the model's stops in combined speed control | Road validation of the gate |
| Drive archive | Local log and video synchronization and indexing tools; offline drive-report tool | Drive scorecard for speed tracking, stops, slowdowns and takeovers |
| Detector benchmark | Offline evaluation and guarded parked benchmark tooling | Real-world accuracy and device performance sufficient for driving use |
| Releases | Source CI, hosted ARM prebuilts, reviewed promotion and rollback; numbered releases (`RivPilot Build N`) | Validation of any release beyond one truck |

[The settings reference](docs/SETTINGS.md) lists every RivPilot setting: what it does, whether
it is on by default, where to change it, whether the settings screens lock it while driving and
when a change takes effect.
+15% is a tested offset configuration, **not a hard-coded default or permission to exceed a
legal limit**. Feature guides: [Speed Limit Assist](docs/SPEED_LIMIT_ASSIST.md),
[driving profile speed offsets](docs/PERSONALITY_SPEED_OFFSET.md),
[combined speed control](docs/COMBINED_SPEED.md), [lane changes](docs/LANE_CHANGE.md) and
[automatic control maps](tools/rivpilot/osm/PROVISIONING.md).

**If you installed Builds 4 to 9:** those builds turned combined speed control on once, at
their first eligible startup on a Rivian, even though it was described as off by default.
Later builds no longer do this, and they do not change a stored setting either way. If you
did not choose combined speed control, check Settings while parked and turn it off.

## Validation status

"Driven" means used on public roads on the maintainer's one Gen 1 R1T with this fork, as
described in the [changelog](CHANGELOG.md) and docs. It is not broad validation, and it says
nothing about another truck, harness, firmware or road. Passing tests is not evidence that a
mode is safe. Changes merged to `main` after the latest release have not been driven until a
release that contains them has been.

| Feature or mode | Default | Status |
|---|---|---|
| Speed Limit Assist (map limit, Assist mode) | On for Rivian | Driven on one Gen 1 R1T |
| Camera sign reading ahead of the map limit (Build 11) | Always, on Rivian in Assist mode | Not yet driven; offline replay and synthetic tests only |
| Set speed ceiling (Build 11) | Always | Not yet driven; synthetic tests only |
| Driving profile speed offset (Build 8) | On | Driven on one Gen 1 R1T; limited road use so far; the Build 10 comma four and sunnylink toggles have not been used on the road |
| Clear-road speed recovery (Autospeed) | On | Driven on one Gen 1 R1T; the Build 8 near-target easing has had limited road use so far |
| Lane-change pause | Always (Rivian lane changes) | Driven on one Gen 1 R1T; the Build 10 pause reason text has not been driven |
| Lane-change driver-path release and quiet prompt (Build 8) | Always (Rivian lane changes) | Driven on one Gen 1 R1T; limited road use so far |
| comma four set-speed display and target line (Build 8) | Always | Driven on one Gen 1 R1T (display only); limited road use so far; the Build 10 limit wording has not been driven |
| comma four top-right speed-limit sign (Build 10) | Always | Not yet driven; offline renders and synthetic tests only |
| Sign-confirmed raise | Off; from Build 11 no effect while the set speed ceiling is Always | Offline replay and synthetic tests only; not road validated |
| Combined speed control | Off | Offline replay only; not road validated |
| Map lookup gate (used only by combined speed control) | Off with combined speed | Offline replay only |
| Driving settings locked against remote changes while driving (Build 11) | Always | Host tests only; not tried on a device |
| Detector benchmark | Tooling | Offline and parked only |
| comma 3X user interface (settings screens and driving display) | | Not used on the road with RivPilot |
| Gen 1 R1S, other harnesses, firmware, devices or vehicles | | Untested |

## Installing

Install only a published release, and read its notes first: releases are listed on
[GitHub Releases](https://github.com/mcflycodes/RivPilot/releases) as `RivPilot Build N`.
Installation replaces software that controls vehicle behavior. Keep the vehicle stationary
and in Park throughout installation, updates and configuration. Back up anything you need
using the supported device workflow, and understand the upstream recovery procedure first.

In the comma device's custom software installer, enter:

```text
installer.comma.ai/mcflycodes/rivpilot
```

It installs the `rivpilot` release channel, the generated branch that holds promoted
prebuilt releases. It is not source `main`. `rivpilot-staging` holds release candidates;
do not install it for ordinary use. No account or credential is needed.

To return upstream, use the device's supported uninstall and reinstall flow while parked,
then follow [AdventurePilot's current installation instructions](https://github.com/AdventurePilotDev/AdventurePilot)
and choose its compatible release for your hardware. Changing only a branch name does not
switch the updater's repository. If the device cannot boot, use comma's supported recovery
documentation. Do not improvise a recovery while driving.

## Updates and releases

`main` holds source; pull requests and pushes to `main` run CI. The maintainer selects a
source commit with successful CI on `main` and builds it into `rivpilot-staging`. Promotion
needs approval in the GitHub `release` environment, verifies provenance and file hashes, and
moves `rivpilot` to exactly the staged commit without rebuilding. It then records a release
tag and notes. Devices tracking `rivpilot` can install whatever is published there, so a
promotion is a deployment. Rollback uses the same approval to restore an earlier release.
See [releasing and upstream merges](docs/RELEASING.md).

## How RivPilot is built

RivPilot has one maintainer and is written with AI coding agents (Claude and Codex) under the
maintainer's direction. Every change is reviewed by an independent agent from a different
vendor and must pass the gate suite before it merges; release and install decisions are the
maintainer's. Details: [how this fork is built](CONTRIBUTING.md#how-this-fork-is-built).

## Building and testing from source

Use a Linux development host with Git and uv. The host gates do not require a native
openpilot build. From a checkout with full Git history:

```bash
git submodule update --init --depth 1 openpilot/sunnypilot/neural_network_data
# Add this once if the checkout has no upstream remote:
git remote add upstream https://github.com/AdventurePilotDev/AdventurePilot.git
git fetch --no-tags upstream dev-a-src
uv sync --frozen --no-default-groups --extra testing
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py
tools/rivpilot/test-tools.sh
tools/rivpilot/check-spelling.sh
```

The tool suites run separately to isolate native schema loaders. The local model-weight
case skips explicitly when weights are absent; no private drive data is needed. The
[test suite guide](tools/rivpilot/tests/README.md) explains the gates and test names.
For a native development build, initialize the remaining upstream submodules and use
[the upstream development tools](tools/README.md). The release build runs on hosted ARM
inside the pinned AGNOS image; [its workflow](.github/workflows/build-prebuilt-arm.yaml)
is the reproducible build recipe. Host tests do not prove a device build or road behavior.

## Repository layout and documentation

- `openpilot/`, `opendbc_repo/` and other upstream components: vehicle and device software.
- `tools/rivpilot/`: gates, archive, OSM, detector and release verification tools
  ([guide](tools/rivpilot/README.md)).
- `.github/workflows/`: CI, security analysis and manual release workflows.
- [`docs/SETTINGS.md`](docs/SETTINGS.md): every RivPilot setting, its default and where to change it.
- [`docs/SPEED_LIMIT_ASSIST.md`](docs/SPEED_LIMIT_ASSIST.md): Speed Limit Assist behavior and evidence.
- [`docs/COMBINED_SPEED.md`](docs/COMBINED_SPEED.md): combined speed control design, map gate and replay evidence.
- [`docs/LANE_CHANGE.md`](docs/LANE_CHANGE.md): Rivian lane changes, the pause and hand-back.
- [`docs/RELEASING.md`](docs/RELEASING.md): build, promotion, rollback and upstream merge procedure.
- [`CHANGELOG.md`](CHANGELOG.md): release notes by build.

Read [CONTRIBUTING.md](CONTRIBUTING.md), the [code of conduct](CODE_OF_CONDUCT.md) and the
[security reporting policy](SECURITY.md) before contributing. Never publish credentials,
identifying vehicle details or private driving data.

## License, attributions and disclaimer

Every component retains its existing license. See [openpilot's MIT license](LICENSE),
[sunnypilot's custom license](LICENSE.md) and component license files. The custom
license requires written permission for commercial, for-profit or closed-source use.

This software is licensed under a custom license requiring permission for use.

This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.

RivPilot is not affiliated with, endorsed by or sponsored by Rivian Automotive,
comma.ai, sunnypilot or AdventurePilot. All trademarks belong to their owners.
The software is provided without warranty under its licenses; use is at your own risk.
Read [DISCLAIMER.md](DISCLAIMER.md) for the complete project disclaimer.

### Upstream indemnification and alpha-quality notice

The following text is reproduced verbatim from AdventurePilot's `README.md` at
[`9cc2eac2f`](https://github.com/AdventurePilotDev/AdventurePilot/blob/9cc2eac2f/README.md),
which attributes it to comma.ai's original openpilot notice. It is retained here for
RivPilot; the named indemnified parties and wording are unchanged.

> Any user of this software shall indemnify and hold harmless Comma.ai, Inc. and its directors, officers, employees, agents, stockholders, affiliates, subcontractors and customers from and against all allegations, claims, actions, suits, demands, damages, liabilities, obligations, losses, settlements, judgments, costs and expenses (including without limitation attorneys’ fees and costs) which arise out of, relate to or result from any use of this software by user.
>
> **THIS IS ALPHA QUALITY SOFTWARE FOR RESEARCH PURPOSES ONLY. THIS IS NOT A PRODUCT.
> YOU ARE RESPONSIBLE FOR COMPLYING WITH LOCAL LAWS AND REGULATIONS.
> NO WARRANTY EXPRESSED OR IMPLIED.**

Thanks to comma.ai, sunnypilot, AdventurePilot and their contributors for the underlying
work. Map tooling uses [OpenStreetMap](https://www.openstreetmap.org/copyright) data,
© OpenStreetMap contributors, subject to the ODbL. Model and dataset licenses remain
separate; review them before downloading or redistributing weights or data.
