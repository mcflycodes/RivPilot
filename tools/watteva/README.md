# watteva: an AdventurePilot build

This repository is a private copy of [AdventurePilot](https://github.com/AdventurePilotDev/AdventurePilot)
(sunnypilot/openpilot for the Rivian R1 on the xnor Extreme Dev Kit), built for a Gen 1 R1T
and its comma four. Nothing here goes upstream: no issues, pull requests or forum posts to
AdventurePilot, sunnypilot or openpilot. Changes that weaken a safety limit (driver monitoring, speed
control, panda safety, steering or acceleration caps) need owner's explicit approval first.

GitHub cannot make a private fork of a public repository, so this is a plain private repository
with AdventurePilot as the `upstream` remote.

## Branches

| Branch | What it is |
|---|---|
| `watteva` | Source trunk: upstream `dev-a-src` plus our commits. Upstream comes in only through merge commits (`upstream-merge.md`); never rebased or force-pushed. |
| `work/<chunk>-<slug>` | Feature and merge branches (for example `work/C8-fork`, `work/merge-upstream-20261220`). Merged into `watteva` after the gates pass and review. |
| `watteva-prebuilt` | What the truck installs: a compiled build of `watteva` made by `.github/workflows/build-prebuilt-arm.yaml` (its default case maps `<branch>` to `<branch>-prebuilt`). Never edited by hand. Pushing to it is a deployment: the comma's updater fetches it on its own. |
| `upstream/dev-a-src` | AdventurePilot's source trunk, read only. Their `dev-a` is the prebuilt of it. |

Folders under `tools/watteva/` other than this README, `tests/`, the gate and merge scripts belong to
other chunks: `archive/` (C0), `scorecard/` (C1), `osm/` (C3), `detector/` (C4).

## What differs from upstream

The fork carries Speed Limit Assist patches. Driver monitoring stays stock.

| Patch | File | Change |
|---|---|---|
| `sla-rivian` | `openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/helpers.py` | Speed Limit Assist allowed on Rivian |
| `sla-all-speeds` | `.../speed_limit/speed_limit_assist.py` | No confirmation press under 50 mph |
| `sla-auto-confirm` | same | Starts without raising the PCM set speed to 70/80 mph |
| `sla-rearm` | same | Re-arms at the next limit change after a manual set-speed change |
| `sla-follows` | `openpilot/sunnypilot/selfdrive/controls/lib/longitudinal_planner.py` | Cruise target is limit + 15% while SLA is active, even above the set speed; a forced slowdown still wins |

The fork keeps upstream driver-monitoring behavior unchanged.

## Gates

Run from the repository root on a build host (verified on build-host, RHEL 10 x86_64, no C
compiler). One-time setup:

```bash
git submodule update --init --depth 1 msgq_repo panda rednose_repo teleoprtc_repo tinygrad_repo openpilot/sunnypilot/neural_network_data
uv sync --frozen --no-default-groups --extra testing
```

All gates, about 2 seconds:

```bash
uv run --no-sync --with pytest --with pycryptodome python tools/watteva/gates.py
```

| Gate | Passes when |
|---|---|
| `ruff` | `ruff check` (repo config) is clean on every Python file changed since the merge-base with `upstream/dev-a-src`. |
| `patches` | The SLA patch tests must pass. Missing, skipped, xfail, failed or erroring required cases fail the gate; where an inventory is present, collection must match it exactly. |
| `upstream` | Upstream tests run unmodified. Only the explicitly listed SLA assertion failures are expected; new failures or errors fail the gate, as does an expected failure that passes. |

The tests also run alone with `python -m pytest tools/watteva/tests` or through the repo's runner,
`python tools/watteva/host_tests.py tools/watteva/tests`. `tests/host_env.py` puts stand-ins in place
of the two compiled pieces this host cannot build (msgq IPC and the libparams C store) and only when
they are missing; every test also hands the code under test an in-memory settings store, so a run on
the comma never touches its real settings.

Not gates on this host: three upstream test modules need scons-built code (acados MPC solver,
VisionIPC) and are skipped by name, and scons itself cannot run here (no C/C++ compiler; installing
one is a host change). The real build is CI's (below); the behavioral gate after a build is the C1
scorecard on the next drive.

## Getting a build onto the truck (recommended: CI prebuilt)

**Recommendation: build `watteva-prebuilt` with the existing GitHub Actions workflow in the private
repository, started by hand after the gates pass.** The comma keeps running a prebuilt exactly as it
does on `dev-a` today, built inside the AGNOS image the device runs, with upstream's guards (shared
libraries resolve, ION camera build, no LFS stubs, 6 model files present).

Options considered:

| Option | Verdict |
|---|---|
| (a) GitHub Actions prebuilt in the private repo | **Recommended.** Proven pipeline that ships with the code. `ubuntu-24.04-arm` standard runners work in private repos since 2026-01-29, at 2 vCPU instead of the 4 public repos get. Upstream's warm builds take 4.5–6.5 min (build) + 3.5–12 min (publish); at 2 vCPU expect roughly 15–25 billed minutes per build, and much longer for the first cold build (AGNOS image download, empty scons and tinygrad caches). GitHub Free gives 2,000 minutes a month for private repos, so a few builds a week fit easily. |
| (b) comma builds a source branch itself | Fallback only. With no `prebuilt` marker the device runs scons at every new version, on its 4 cores, including model compilation, and has about 9 GB free on `/data`; a failed build leaves the truck without openpilot until fixed, found in the driveway. |
| (c) build on this host and push a prebuilt | Not recommended. The build must run in an arm64 AGNOS container; this x86_64 host would need QEMU emulation (root, binfmt, loop mounts, a container runtime, and a several-times-slower model compile), and has no compiler today. |

Things to settle on the first CI run:

- **Artifact storage.** The build hands a 1.2 GB `prebuilt.tar.gz` artifact to the publish job.
  GitHub Free includes 500 MB of Actions storage for private repos. If the upload is refused, apply
  this two-hunk change to `build-prebuilt-arm.yaml` (kept off this branch until needed, because
  upstream edits that file often): add `retention-days: 1` under the `Upload Artifact` step's `with:`,
  and delete the artifact at the end of `publish` with
  `gh api -X DELETE repos/${{ github.repository }}/actions/artifacts/<id>` (id from the upload step's
  `artifact-id` output). Caches (AGNOS image, scons, tinygrad, venv) count against the separate 10 GB
  per-repository cache allowance.
- **Runner memory.** Private arm64 runners have less RAM than the public 4-vCPU ones; watch the model
  compile step on the first run.
- **The other upstream workflows.** `nightly-sp-sync.yaml` runs every Monday on a schedule and would
  run in a private repository too; the others run on manual dispatch or pull requests. Disable all
  but `build-prebuilt-arm.yaml` right after creating the repository.

### Steps (outward-facing: the repository owner, once the repository name is confirmed)

1. Create the private repository `mcflycodes/<name>`, empty. In Settings → Actions → General, choose
   "Disable actions" before the first push so upstream's workflows do not start.
2. Push the trunk only:
   `git remote add origin https://mcflycodes@github.com/mcflycodes/<name>.git` then
   `git push origin watteva`. The local pack is about 1.6 GB for all branches; if GitHub's 2 GB
   per-push limit is hit, push an older ancestor of `watteva` first. Set `watteva` as the default branch.
3. Re-enable Actions, then disable every workflow except Build Prebuilt (ARM), for example
   `gh workflow disable nightly-sp-sync.yaml --repo mcflycodes/<name>` (and `build-default-models.yaml`,
   `compile-warp-kernels.yaml`, `test-big-warp.yaml`, `test_models.yml`).
4. Build: `gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/<name> --ref watteva -f source_branch=watteva`.
   It publishes `watteva-prebuilt`, whose commit message names the source commit.
5. Before every later build: gates pass on `watteva`, then step 4. Building is the deploy step.

## Device read access to the private repository (recommended: deploy key made on the comma)

How the comma updater fetches: the updater
(`openpilot/system/updated/updated.py`) runs plain `git ls-remote` and `git fetch origin <branch>` as
user `comma`, with whatever `origin` is in `/data/openpilot/.git/config`
(`https://github.com/AdventurePilotDev/openpilot.git`, the old name of AdventurePilot), and the
target branch from the `UpdaterTargetBranch` param (`dev-a`). It adds no credentials of its own.

What persists: `/data` survives reboots and AGNOS updates. `/home` is an overlay on a RAM disk
(`/rwtmp`), so `~/.ssh` and `~/.gitconfig` are wiped at every reboot and must not hold anything.
`/data/openpilot/.git/config` survives openpilot updates, because the updater stages each update in an
overlay of `/data/openpilot` and swaps the whole tree including `.git` (the device's config still
carries a `release-tizi` branch section from long-gone installs). A factory reset or reinstall wipes
`/data`, and the comma's installer cannot clone a private repository: recovery is to install
AdventurePilot and repeat the steps below.

| Option | Verdict |
|---|---|
| Read-only deploy key generated on the comma | **Recommended.** Scoped to this one repository, read-only, no expiry, not tied to owner's account permissions, revocable from the repository's settings; the private key never leaves the device. |
| Fine-grained token (Contents: read) | Works through a credential-store file in `/data`, but acts as owner's account, sits in plaintext, and expires (GitHub caps or nags about lifetime); when it lapses the truck silently stops getting updates. |

### Steps (device writes: need owner's approval, truck parked and offroad)

1. On the comma (`ssh comma`), make the key and pin GitHub's host key:

```bash
mkdir -p /data/watteva && chmod 700 /data/watteva
ssh-keygen -t ed25519 -N "" -C "comma watteva read-only" -f /data/watteva/deploy_key
cat /data/watteva/deploy_key.pub     # the public half, for step 2
ssh-keyscan -t ed25519 github.com > /data/watteva/known_hosts
ssh-keygen -lf /data/watteva/known_hosts   # must match GitHub's published ed25519 fingerprint
```

2. In GitHub: repository Settings → Deploy keys → Add deploy key, paste the public key, leave
   "Allow write access" unchecked. Compare the fingerprint above with
   https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints
3. Point the device's checkout at the private repository (repository-level config, so it travels with updates):

```bash
cd /data/openpilot
git config core.sshCommand "ssh -i /data/watteva/deploy_key -o IdentitiesOnly=yes -o UserKnownHostsFile=/data/watteva/known_hosts -o StrictHostKeyChecking=yes"
git remote set-url origin git@github.com:mcflycodes/<name>.git
git ls-remote origin watteva-prebuilt     # must print one commit
```

4. On the comma's screen: Settings → Software, check for updates (this refreshes the branch list
   from the new remote), then target branch → "prebuilt branches" → `watteva-prebuilt`; download,
   then reboot to install when offered. The first fetch downloads the whole new prebuilt history
   (about 1.2 GB) over local Wi-Fi.
5. Confirm after the next drive: Settings → Software shows the `watteva-prebuilt` version.
   Changes are delivered through repository commits and builds.

Rollback: `git -C /data/openpilot remote set-url origin https://github.com/AdventurePilotDev/openpilot.git`,
then choose `dev-a` as the target branch in Settings → Software. Revoke the deploy key in GitHub if
the device is lost or replaced.

Note: the device reports its `GitRemote` to comma and sunnylink like any install, so the private
repository's name is visible to them (not its contents).

## Upstream merges

`upstream-merge.sh` and `upstream-merge.md`.
