# Releasing RivPilot 1.0

This is the release policy for the RivPilot 1.0 line, branch `sp-1.0`. The promotion flow of the `main` branch
(Builds 1 to 11, the `rivpilot` branch that devices tracked) is history: RivPilot 1.0 does not use it, and nothing
described here changes `main`, `rivpilot`, `rivpilot-staging` or `rivpilot-builds`.

A release is a tag and a GitHub Release with the package a comma four runs. Publishing one installs nothing.

## Release notes are written for people

Standing rule (Marty, 2026-12-29): anyone should be able to read the notes and use them, whatever their setup.

- Say what changed that a driver cares about, and lead with it. If a build adds new stalk controls, that is the
  headline, with what you do and what the truck does.
- Compare briefly with the previous build, name the defaults and say how to change them.
- Add the practical things worth knowing before the first drive.
- Never include private details: private patches, local install kits, credentials, drive or location data, or
  anything about driver-monitoring patches.
- Never include engineering evidence: benchmark targets such as `p99`, parity scripts, `Command-3`, submodule or
  gitlink tables, AGNOS hashes, run IDs or file and line references. Those belong in the pull request.

There is one source: **the first block of [CHANGELOG.md](../CHANGELOG.md)**, up to the first blank line. The device
shows that block, `build.json` carries it, and
[release_notes.py](../tools/rivpilot/release_notes.py) renders the GitHub Release body from it, adding only a standard
download footer. A blank line inside the block cuts the notes short on the device, and each bullet must stay on one line.

The code enforces the rule for every numbered build, before anything is compiled, and CI checks the current block:
at most 3,500 characters and 35 lines, a heading that names `Build N`, at least three plain bullets, at most two
links, no upstream pull request list, and none of the terms above.

A short example:

```text
RivPilot 1.0 Build 17
=====================
* New Rivian stalk controls, designed to closely match the stock Rivian stalk. They are optional and off by default.
  * Tap up lightly, once: steering assist turns on.
  * Pull all the way up: cruise and steering both turn off.
  * Pull down one step, then release: cruise only.
  * Pull all the way down: cruise and steering both turn on.
* To turn them on: while parked, open sunnylink, then Steering, then MADS Settings. They start on your next drive.
* Good to know: these controls are new, so try them on a quiet road first.
* Blendful lane centering is on by default. JetLink is included and off by default.
```

## Names

| `release_kind` | Stamp | Home screen | Version (Settings > Software) | Tag | GitHub Release title | Prerelease |
|---|---|---|---|---|---|---|
| `release` | `1.0-build-17` | `RivPilot 1.0 · Build 17` | `RivPilot 1.0 Build 17` | `rivpilot-1.0-build-17` | `RivPilot 1.0 Build 17` | no, marked latest |
| `rc` | `1.0-build-17-rc1` | `RivPilot 1.0 · Build 17 RC1` | `RivPilot 1.0 Build 17 RC1` | `rivpilot-1.0-build-17-rc1` | `RivPilot 1.0 Build 17 RC1` | yes |
| `dev` | `1.0-build-17-dev1` | `RivPilot 1.0 · Build 17 dev1` | `RivPilot 1.0 Build 17 dev1` | `rivpilot-1.0-build-17-dev1` | `RivPilot 1.0 Build 17 dev1` | yes |
| `trial` | `1.0-trial-<run-id>-<attempt>` | `RivPilot 1.0 · trial build` | `RivPilot 1.0-trial-<run-id>-<attempt>` | none | never published | |

The home screen draws the RivPilot logo and the rest of the label under it. `1.0` is the openpilot version in
[version.h](../openpilot/common/version.h). `build_number` counts up within it and restarts at 1 when it changes: the
release after Build 16 is Build 17. A `trial` is never numbered ([RIVPILOT_1_0_TRIAL.md](RIVPILOT_1_0_TRIAL.md)). Run
IDs stay in `receipt.json`, except for a trial.

**A published tag is permanent.** Never edit, move or delete one, and never replace its files. A fix ships as the next
build number, or the next RC number.

## Public defaults

| Setting | Default | Why |
|---|---|---|
| `Blendful` | `1`, on | Lane centering most drivers want. A saved choice is kept. |
| `DisableUpdates` | `0`, updates allowed | The owner of the device decides. |
| `JetlinkLink` | `0`, off | It needs a Mac and a cable, so it is opt-in. |

JetLink stays off in public releases (owner decision, 2026-12-29). JetLink's own `porting.md` says the same, and
AdventurePilot, BluePilot, EVPilot and ZoomPilot also ship `0`. Turning it on while parked is remembered.

## Build and publish

Before you start:

1. The changes are merged to `sp-1.0` and CI is green on that commit.
2. The first block of `CHANGELOG.md` is written for this build number and reviewed. To check it and preview the page:

   ```sh
   export PYTHONPATH=$PWD RIVPILOT_RELEASE_KIND=release RIVPILOT_BUILD_NUMBER=17
   python3 tools/rivpilot/release_notes.py validate-inputs
   python3 tools/rivpilot/release_notes.py render-github --changelog CHANGELOG.md --source-sha "$(git rev-parse HEAD)" --out notes.md
   ```

Build and publish in one run:

```sh
gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref sp-1.0 \
  -f release_kind=release -f build_number=17 -f publish_release=true
```

Other kinds:

```sh
# release candidate and development build
gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref sp-1.0 \
  -f release_kind=rc -f build_number=17 -f stage_number=1 -f publish_release=true
gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref sp-1.0 \
  -f release_kind=dev -f build_number=17 -f stage_number=1 -f publish_release=true
# unnumbered trial artifact, never published
gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref sp-1.0
```

To look at the package first, leave out `publish_release`. The run then keeps it for 14 days as the artifact
`rivpilot-1.0-build-17-<run-id>-<attempt>`. Publish that exact package as a maintainer, below, or dispatch again with
`publish_release=true`, which builds a new one.

[publish-release.sh](../tools/rivpilot/publish-release.sh) does the publishing. It stops unless:

- the receipt names this exact commit, and in the workflow this run;
- the sha256 matches, and the archive unpacks and verifies against its manifest;
- the package has the stamp and the notes this checkout expects, and the notes pass the rule above;
- for a `release`, `sp-1.0` still points at this commit;
- neither the tag nor a release with its name exists.

It then creates the tag and release with the six files, and reads the release back to compare its name, prerelease
flag, notes and file digests.

### If GitHub refuses the publish job

GitHub [does not let a workflow's own token](https://docs.github.com/en/rest/releases/releases#create-a-release) create
a release on a commit whose workflow files differ from the default branch. `sp-1.0` differs from `main`, so while
`main` is the default branch expect the last step to be refused, with a 403 or 404. The build is not lost. From a clean
checkout of the same commit, a maintainer whose `gh` login has the `workflow` scope publishes the same package with the same checks:

```sh
gh run download RUN_ID --repo mcflycodes/RivPilot --name rivpilot-1.0-build-17-RUN_ID-ATTEMPT --dir candidate
RIVPILOT_RELEASE_KIND=release RIVPILOT_BUILD_NUMBER=17 tools/rivpilot/publish-release.sh candidate
```

## Installing

`prebuilt.tar.gz` is a complete, already built tree for the comma four, without Git metadata. It needs AGNOS
`20.8-sunnypilot.1`. Installing it is a separate, deliberate procedure: parked and offroad, with a backup and a way
back. [RIVPILOT_1_0_TRIAL.md](RIVPILOT_1_0_TRIAL.md#os-and-updates) covers the OS, the updater and the panda firmware.

There is no over-the-air path to these releases. This flow does not update the `rivpilot` branch, and the updater
needs a Git checkout: on this tree its first Git command fails and it installs nothing, even with updates allowed.
