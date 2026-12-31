# Releasing RivPilot 1.0

This is the release policy for RivPilot 1.0, which is developed on and released from the `main` branch. Up to Build 16
it lived on a separate branch, `sp-1.0`. The old promotion flow of Builds 1 to 11, with the `rivpilot` branch that
devices tracked, is history: RivPilot 1.0 does not use it, and nothing described here changes `rivpilot`,
`rivpilot-staging` or `rivpilot-builds`, or pushes to `main`.

A numbered build has an immutable tag and GitHub Release. [OTA channels](#ota-channels) receive the same verified
files. Official builds advance both `release` and `dev`. Development builds and release candidates advance `dev`.

## The owner approves official releases

**Standing rule: Marty, the owner, must explicitly sign off on the exact first block of `CHANGELOG.md`, its rendered
GitHub Release body and on-device notes, and any changed `README.md` before an official build is published.** Only the
source commit in the GitHub body footer is filled in at publication. Changes to the approved text require new sign-off.

Permission to merge pull requests does not include permission to publish. Until Marty signs off, do not create the
official build's tag or GitHub Release, dispatch its workflow with `publish_release=true`, or promote it to OTA.
Development builds and release candidates do not need per-build owner sign-off. They still need reviewed, human-written
notes that pass the same release-note checks.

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
download footer. A blank line inside the block would cut the notes short, so the check refuses one, and each bullet must
stay on one line.

The code enforces the rule for every numbered build, before anything is compiled, and CI checks the current block:
at most 3,500 characters and 35 lines, a heading that names `Build N`, at least three plain bullets, at most two
links, no upstream pull request list, no internal setting names such as `JetlinkLink` (the product name JetLink is
fine), and none of the terms above.

A short example:

```text
RivPilot 1.0 Build 17
=====================
* New Rivian stalk controls, designed to closely match the stock Rivian stalk. They are optional and off by default.
  * Tap up lightly, once: steering assist turns on.
  * Pull all the way up: cruise and steering both turn off.
  * Pull down one step, then release: cruise only once the truck confirms cruise is on.
  * Pull all the way down: from about 4.5 mph, cruise and steering turn on if the truck accepts cruise.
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

1. The changes are merged to `main` and CI is green on that commit.
2. For an official build, Marty has signed off on the [release text and any changed README](#the-owner-approves-official-releases).
3. The first block of `CHANGELOG.md` is written for this build number. To check it and preview the page:

   ```sh
   export PYTHONPATH=$PWD RIVPILOT_RELEASE_KIND=release RIVPILOT_BUILD_NUMBER=19
   python3 tools/rivpilot/release_notes.py validate-inputs
   python3 tools/rivpilot/release_notes.py render-github --changelog CHANGELOG.md --source-sha "$(git rev-parse HEAD)" --out notes.md
   ```

Changes reach `main` only through pull requests. Its ruleset requires four checks by name: `C8 gates`, `Tool suites`,
`Workflow and spelling lint` and `Dependency review`. They are real jobs in
[rivpilot.yaml](../.github/workflows/rivpilot.yaml), which runs on every pull request to `main` next to the rest of the
`rivpilot` suite. Renaming one of those jobs blocks merging until the ruleset is changed too.

Build and publish in one run. A `release` is published only from `refs/heads/main`:

```sh
gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref main \
  -f release_kind=release -f build_number=19 -f publish_release=true
```

Other kinds:

```sh
# development build, then release candidate
gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref main \
  -f release_kind=dev -f build_number=19 -f stage_number=1 -f publish_release=true
gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref main \
  -f release_kind=rc -f build_number=19 -f stage_number=1 -f publish_release=true
# unnumbered trial artifact, never published
gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref main
```

To look at the package first, leave out `publish_release`. The run then keeps it for 14 days as the artifact
`rivpilot-1.0-build-19-<run-id>-<attempt>`. Publish that exact package as a maintainer, below, or dispatch again with
`publish_release=true`, which builds a new one.

### Prepare WireGuard updates

Before cutting an official release, dispatch **Actions → Bump WireGuard binaries**
on `main`. Leave the two tag inputs blank for the latest upstream releases, or
supply explicit tags. The workflow builds and verifies the checksums, licenses,
and executable format. If the bundle changed, it pushes a
`chore-wireguard-bump-...` branch and puts a compare link in the run summary.
If the bundle is current, the run exits without pushing.

Open the PR from that link or run `gh pr create` with your own GitHub account.
The user-opened PR starts the normal pull request CI using the existing
repository Actions settings. The coordinator routes the PR through independent
review and the required CI gates. After it merges, verify `main` is green before
building the official release. Releases package the reviewed Git blobs. Build
WireGuard only on a maintainer host or in the manual bump workflow.

### What publishing does

[publish-release.sh](../tools/rivpilot/publish-release.sh) does the publishing. Before it contacts GitHub, it checks that:

- all six files are there, and the checksum names exactly the archive with its real digest. New numbered builds use
  `${TAG}.tar.gz` and `${TAG}.tar.gz.sha256`. The published Build 17 and 18 assets retain their original `prebuilt.tar.gz` names;
- the archive unpacks and verifies against its manifest and receipt, and the receipt names this exact commit, and in the
  workflow this run;
- the package has the stamp and the notes this checkout expects, and the notes pass the rule above.

It then prepares the release as a **draft**, uploads the six files, and compares the size and digest of each as GitHub
stored it. Only when all six are right does it make the release public, which also creates the tag. For a `release`,
`main` must point at this commit before the draft is made and again right before it goes public.

Running it again on the same files is always safe:

| What is on GitHub | What it does |
|---|---|
| Nothing | Publishes. |
| Its own draft, left by an interrupted run | Puts the approved notes back if they were changed, uploads only the files that are missing or wrong, then publishes. |
| The release, already public and identical | Changes nothing and reports success. |
| The release, but different in any way | Stops. A published release is never overwritten. |
| A draft for another commit, or with another title or extra files | Stops and leaves it alone. |
| The tag without a release | Stops. Tags are never moved or deleted. |

Files and changes go to the release by its ID, never by its tag, and the script reads the release again right before each
write. Once it sees the release is public, it only checks it. If a draft changes while the script is checking it, the
script stops and leaves it a draft. GitHub cannot make a write depend on what was just read, so do not edit or publish the
draft by hand while a publish job is running.

### Removing a draft that is in the way

The script never deletes a draft, so one for another commit, or with another title, has to be removed by a maintainer.
List the drafts with their ID, tag, commit and title, and make sure the one you pick is abandoned:

```sh
gh api 'repos/mcflycodes/RivPilot/releases?per_page=100' \
  --jq '.[] | select(.draft == true) | [.id, .tag_name, .target_commitish, .name] | @tsv'
```

Then delete that one draft by its ID, not by its tag, which a published release might share. This refuses anything that
is not a draft:

```sh
id='<draft_release_id>'
if [ "$(gh api "repos/mcflycodes/RivPilot/releases/$id" --jq .draft)" = true ]; then
  gh api -X DELETE "repos/mcflycodes/RivPilot/releases/$id"
else
  echo "release $id is not a draft: nothing was deleted" >&2
fi
```

Never delete a published release, and never move or delete a tag.

### If GitHub refuses the publish job

GitHub refuses some writes that involve workflow files unless the token has the `workflow` scope, which a workflow's own
`GITHUB_TOKEN` cannot get. It is not about which branch the job runs on. GitHub's
[documentation](https://docs.github.com/en/rest/releases/releases#create-a-release) describes it for a release whose
commit adds or changes workflow files compared with the default branch. A release is built from the head of `main`, which
is the default branch, so its workflow files should be the same. An `rc` or `dev` build from another branch may still
differ. If the publish job does fail this way, usually with a 403 or 404, it prints where to read on. This is untested: no
release has been published by this job yet.

The build is not lost, and a draft the job got as far as making is resumed. From a clean checkout of the same commit, a
maintainer whose `gh` login has the `workflow` scope publishes the same package. `publish-release.sh` takes the folder
with the six files and repeats every check; `--help` lists its settings:

```sh
TAG=rivpilot-1.0-build-19
gh run download RUN_ID --repo mcflycodes/RivPilot --name "$TAG-RUN_ID-ATTEMPT" --dir candidate
RIVPILOT_RELEASE_KIND=release RIVPILOT_BUILD_NUMBER=19 tools/rivpilot/publish-release.sh candidate
tools/rivpilot/promote-prebuilt-branch.sh "$TAG"
```

The last line advances the channels after a manual publish. For an `rc` or `dev` build, set the matching kind and
`RIVPILOT_STAGE_NUMBER` when publishing and pass the exact prerelease tag to the promoter.

## OTA channels

- `release` carries approved official builds only. `dev` carries development builds, release candidates, and official
  builds. Unnumbered trials stay workflow artifacts.
- Both branches advance by ordinary commits. Within a build number, `dev1` precedes `dev2`, which precedes any RC,
  and the official build comes last. A higher build number follows all stages of the lower number. Equal and older
  builds are refused. Promote an official build before advancing `dev` to the next build number.
- Each commit holds the same verified files as its archive. The Git checkout determines the displayed branch, and
  installing or promoting an archive leaves its packaged `build.json` untouched.

The serial promotion job runs after publication. It downloads and verifies the published assets, checks the source tag,
and verifies each channel commit against the archive manifest. An official promotion pushes both refs atomically. A
missing, divergent, or ahead-of-release channel can prevent promotion even after GitHub publication succeeds.

To seed the channels, a maintainer can use an already published, approved official release. Create missing channels
explicitly with `tools/rivpilot/promote-prebuilt-branch.sh "$TAG" --allow-create`. Existing tips must still advance.
For the migration from `rivpilot-1.0-prebuilt`, first promote the rollout build to `release`, then mirror that same
official build once with `tools/rivpilot/promote-prebuilt-branch.sh "$TAG" --branch rivpilot-1.0-prebuilt`. A comma four
on the old branch needs that build before its updater knows to target `release`. Keep the legacy ref available for
devices that have yet to migrate.

A maintainer can rerun a failed promotion or run the script directly with the published tag. Use `--artifact-dir DIR`
to supply locally downloaded copies of all six assets. The promoter uses `GH_TOKEN` when set and Git credentials
otherwise. Use `--branch release` or `--branch dev` only for deliberate single-channel recovery after verifying both
remote tips. An already promoted build is refused without a push.

## Installing

[INSTALLING.md](INSTALLING.md) is the guide for drivers. Installing is a separate, deliberate step: parked and offroad,
with a backup and a way back. Releases need AGNOS `20.8-sunnypilot.1`;
[RIVPILOT_1_0_TRIAL.md](RIVPILOT_1_0_TRIAL.md#os-and-updates) covers the OS and the panda firmware.

A package unpacked from a release archive has no Git metadata, so it never updates itself: the updater's first Git
command fails and it installs nothing, even with updates allowed. Clone the branch to get updates.

## Checking Builds 15 and 16

Those releases carry a trial stamp under a build number, which the current check refuses on purpose. Verify them with
`tools/rivpilot/trial_manifest.py` from a checkout of their own commits, made on the former `sp-1.0` branch:
`3ec47578c5528241ed032c23090c5567022339f8` for Build 15 and `65ee32e4804e68c9a94fd2d1ac387e85ad230e97` for Build 16.
