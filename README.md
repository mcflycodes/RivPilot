# RivPilot

Experimental driver assistance for a Gen 1 Rivian with a comma four.

**Safety: RivPilot is not a self-driving system. You are responsible for the vehicle
at all times. Keep your eyes on the road and your hands ready to take control.
Expect errors, unexpected acceleration or braking, and missed hazards. Read the
[disclaimer](DISCLAIMER.md) before installing or using it.**

## What it is

RivPilot is a personal project exploring more predictable driving on one vehicle.
The lineage is [comma.ai openpilot](https://github.com/commaai/openpilot) →
[sunnypilot](https://github.com/sunnypilot/sunnypilot) →
[AdventurePilot](https://github.com/AdventurePilotDev/AdventurePilot) → RivPilot.
Upstream functionality and limitations remain unless a change is listed below.
This is experimental software, not a supported product; no support or response time
is promised. Issues are welcome and pull requests are considered.

## Hardware and scope

The target family is a Gen 1 Rivian R1T/R1S with a comma four and the compatible
xnor Extreme Dev Kit/harness used by AdventurePilot. Development and validation
are limited to one R1T; R1S behavior is untested in this fork. Other vehicles,
generations, devices and harness combinations are untested. This is not a claim
of general compatibility or road safety. Confirm the exact hardware and vehicle
support with upstream before considering an installation.

## Changes and roadmap

| Area | Available now | Still planned or unverified |
|---|---|---|
| Speed Limit Assist | Rivian enablement; automatic changes both ways; fresh-limit safeguards; tested with a configurable +15% offset; opt-in sign-confirmed raise above the set speed on exact camera and map agreement (**default OFF**) | Broad road validation; reliable interpretation of every posted limit |
| Drive archive | Local log/video synchronization and indexing tools | Drive scorecard for speed tracking, stops, slowdowns and takeovers |
| Map lookup | Offline OSM stop-sign and signal lookup, coverage and replay tools; corroboration of the model's stops in combined speed control | Road validation of the gate |
| Combined speed control | Experimental, **default OFF**; deliberate user opt-in after supervised on-road validation. Cruise holds the set speed; the model gets the speed for a stop, a slowdown the map does not contradict, a standstill or a collision warning; mapped stop signs wait for the driver, mapped lights go on the model's go; amber set-speed box while the model has it, red `NO MAP` for model stops without map confirmation and map-refused slowdowns; offline replay evidence | Road validation; driver attention required at every intersection |
| Detector benchmark | Offline evaluation and guarded parked benchmark tooling | Real-world accuracy and device performance sufficient for driving use |
| Releases | Source CI, staged prebuilts, reviewed promotion and rollback workflows | First hosted build and end-to-end release validation |

[Speed Limit Assist behavior and settings](docs/SPEED_LIMIT_ASSIST.md) explains the
2-second hold, data-loss grace, manual override and limitations. +15% is a tested
configuration, **not a hard-coded default or permission to exceed a legal limit**.
[Combined speed control](docs/COMBINED_SPEED.md) explains who sets the speed when,
the map gate against phantom stops and its cost at unmapped stops, and the replay
evidence. It is offline evidence only; the mode has not been road validated.

## Installation and returning upstream

Do not install until a reviewed release exists and its notes confirm the build was
validated. Installation replaces software that controls vehicle behavior. Keep the
vehicle stationary and in Park throughout installation, updates and configuration.
Back up anything you need using the supported device workflow; understand the
upstream recovery procedure before proceeding.

The intended custom installer URL is:

```text
installer.comma.ai/mcflycodes/rivpilot
```

Enter it in the comma device's custom software installer. It selects the generated
`rivpilot` release branch, not source `main` or candidate `rivpilot-staging`. The URL
is not a promise that a release is already available. Public HTTPS pulls need no
deploy key or repository credential. Do not install `rivpilot-staging` for ordinary use.

To return upstream, use the device's supported uninstall/reinstall flow while parked,
then follow [AdventurePilot's current installation instructions](https://github.com/AdventurePilotDev/AdventurePilot).
Choose its compatible release for your hardware. Changing only a branch name does
not switch the updater's repository. If the device cannot boot, use comma's supported
recovery documentation. Do not improvise a recovery while driving.

## Updates and releases

`main` contains source. PRs and main pushes run CI. A maintainer manually selects a
full source SHA with successful main CI to build `rivpilot-staging`. Promotion requires
approval in the GitHub `release` environment and verifies provenance and file hashes.
It moves `rivpilot` to exactly the staged commit without rebuilding, then records a
release tag and notes. Devices tracking `rivpilot` can install whatever is published
there; promotion is a deployment. Rollback uses the same approval to restore a previous
released commit. See [releasing and upstream merges](docs/RELEASING.md).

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
case skips explicitly when weights are absent; no private drive data is needed.
For a native development build, initialize the remaining upstream submodules and use
[the upstream development tools](tools/README.md). The release build runs on hosted ARM
inside the pinned AGNOS image; [its workflow](.github/workflows/build-prebuilt-arm.yaml)
is the reproducible build recipe. Host tests do not prove a device build or road behavior.

## Repository layout

- `openpilot/`, `opendbc_repo/` and other upstream components: vehicle and device software.
- `tools/rivpilot/`: gates, archive, OSM, detector and release verification tools.
- `.github/workflows/`: CI, security analysis and manual release workflows.
- `docs/SPEED_LIMIT_ASSIST.md`: user behavior and evidence links.
- `docs/COMBINED_SPEED.md`: combined speed control design, map gate and replay evidence.
- `docs/RELEASING.md`: build, promotion, rollback and upstream merge procedure.

Read [CONTRIBUTING.md](CONTRIBUTING.md), the [code of conduct](CODE_OF_CONDUCT.md),
[security reporting policy](SECURITY.md) and [changelog](CHANGELOG.md).
Never publish credentials, identifying vehicle details or private driving data.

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
