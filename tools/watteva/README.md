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

All gates, about 30 seconds (a few seconds with `--no-selftest`):

```bash
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/watteva/gates.py
```

**Threat model.** The gates defend against *accidental* false-green runs from reviewed code: tests
skipped, not collected or erroring, crashes, aborts, interruptions, cleanup failures and partial
runs. They do not claim to defend against deliberately adversarial code running inside the test
process; that is impossible in-process (such code can forge anything the process writes, including
the results file). That is covered by code review, plus the `harness` tripwire below, which makes
any change to the test-harness code visible in review. Findings outside this model are notes, not
blockers.

Every test runs under pytest (9 or newer, pinned to 9.2.0 here) through a small child runner,
`gate_runner.py`, with a recorder plugin, `gate_plugin.py`, that writes structured results to a JSON
file the gate reads; the console log is kept only for diagnosis. A run counts only if pytest exits
normally (status 0 or 1), wrote its results, agrees with them about the exit status, had no
collection errors, finished its test loop with no interruption recorded (KeyboardInterrupt,
`pytest.exit` with any exit code, a stop request), ran every `pytest_sessionfinish` and
`pytest_unconfigure` hook to the end, returned from `pytest.main()`, and every collected test has
exactly one setup, call and teardown report (no call when setup did not pass). An interrupted,
crashed or killed runner fails the gate, including one cut off in the last test's teardown with exit
status 1. Two mechanisms see the end of the run. The recorder watches the whole call of
`pytest_sessionfinish` and `pytest_unconfigure` through pluggy's hook-call monitoring, outside every
implementation and wrapper whatever their registration order, so a `pytest.exit` or exception from
any of them, however late it was registered and whatever exit code it chooses, is recorded as an
interruption before the results are written (pytest itself swallows a sessionfinish exit, so the
process status cannot show it). A monitor added after the recorder's would run outside it,
so the recorder also checks on every hook call that pluggy's hook executor is still the one its
monitoring left, and records a change as an interruption. pytest's own cleanup callbacks run after
those hooks, outside any hook, so the runner writes a separate completion marker only at interpreter
exit after `pytest.main()` returned, from an atexit handler registered before pytest is imported so
it runs after every callback registered later; the gate requires the marker and its status must
match the process's. Errors that reach the interpreter without changing the exit status (an atexit
callback raising, an exception in a `__del__`, an unhandled thread exception) are captured by the
runner's `sys.unraisablehook` and `threading.excepthook` into a file the gate reads, and any entry
fails the run. pytest's own `unraisableexception` and `threadexception` plugins are disabled for
these runs: they would hold those hooks for the whole run and turn such errors into warnings that
fail nothing (collected at the next test phase, or at unconfigure for errors raised in session
hooks). With them off, a thread or destructor raising during a test, in a session hook, in cleanup
or at shutdown reaches the runner's hooks and fails the run. `PYTEST_ADDOPTS` and `PYTEST_PLUGINS` are dropped from the runs'
environment, so only the tree decides what runs.

What must be collected and what may fail is listed in `gate-inventory.json`, not inferred from the
run:

| Gate | Passes when |
|---|---|
| `ruff` | `ruff check` (repo config) is clean on every Python file changed since the merge-base with `upstream/dev-a-src`, plus untracked ones. |
| `harness` | Tripwire: everything that shapes the gated pytest runs hashes as `gate_harness_manifest.txt` says: the gate package (every `.py` directly in `tools/watteva`, `gate-inventory.json`, `tests/__init__.py`, `tests/host_env.py`, and every package `__init__.py` on the import path of a `-p` plugin or the runner, present or not), every `conftest.py` in a gated folder or any folder above it (pytest loads those), every configuration file name pytest itself looks for (its own list for the pinned version: `pytest.toml`, `.pytest.toml`, `pytest.ini`, `.pytest.ini`, `pyproject.toml`, `tox.ini`, `setup.cfg`) in those folders, with `pyproject.toml` reduced to its `[tool.pytest]` table, every file of `*.dist-info`/`*.egg-info` at the tree root, and the plugin closure: every module a `pytest_plugins` names (in a conftest, a plugin, or a plugin's plugin, followed transitively), the `-p` plugins, the runner, the module each tree-root or interpreter `pytest11` entry point names, each with the package `__init__.py` files on its import path, plus the in-tree helper modules those files import from their own top-level package (tree-root modules count as each other's package). A `pytest11` plugin the interpreter sees is also recorded as its distribution name, version and RECORD, and hashed with every `.py` of its top-level package. A `pytest_plugins` that is not a literal list of names, or a name that cannot be resolved without importing it, fails the gate whatever the manifest says. Imports of the product under test and of installed libraries are not followed: they are reviewed as product and pinned by the lockfile. Anything added, removed or changed fails the gate until the manifest is regenerated, so a harness change has to be committed in the manifest and shows up in review. Regenerate with `uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/watteva/gates.py --write-harness-manifest` and commit the result with the change it describes. |
| `patches` | The SLA patch tests must pass. Missing, skipped, xfail, failed or erroring required cases fail the gate; where an inventory is present, collection must match it exactly. |
| `upstream` | Upstream tests run unmodified. Only the explicitly listed SLA assertion failures are expected; new failures or errors fail the gate, as does an expected failure that passes. |
| `selftest` | Faults injected into a disposable copy must fail the appropriate gate; the unmodified control must pass. The self-test source defines the scenarios. |

`python tools/watteva/gates.py --print-inventory` prints what the current tree collects and, for
every upstream test that does not pass, its status, source line and file:line, for reviewing an upstream merge (procedure in `upstream-merge.md`). Change the
inventory only with a reason: an entry is a claim about what a patch does.

The patch tests also run alone: `python -m pytest tools/watteva/tests`. `tests/host_env.py` puts
stand-ins in place of the two compiled pieces this host cannot build (msgq IPC and the libparams C
store) and only when they are missing; every test also hands the code under test an in-memory
settings store, so a run on the comma never touches its real settings.

One upstream fixture changed: `test_longitudinal_planner_sp_targets.py` gives its stand-in SLA an
`is_active = False`, because the `sla-follows` patch reads that attribute. Without it all 8
`TestSpeedCapInvariant` tests error on attribute access; no assertion changed.

Not gates on this host: three upstream test modules need scons-built code (acados MPC solver,
VisionIPC) and are skipped by name (`NEEDS_SCONS` in `gates.py`), and scons itself cannot run here
(no C/C++ compiler; installing one is a host change). The real build is CI's (below); the behavioral
gate after a build is the C1 scorecard on the next drive.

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

Capacity plan (settled before the first build, on this branch):

- **No artifact storage.** Upstream hands a 1.2 GB `prebuilt.tar.gz` from the build job to a
  separate publish job through an Actions artifact. A private repository on GitHub Free gets 500 MB
  of Actions artifact storage, so that upload would fail or be billed. This branch changes
  `build-prebuilt-arm.yaml` to publish from the build job itself, from the tree the build already
  left in `OUTPUT_DIR`: no artifact is uploaded, so artifact storage stays at 0 MB. The publish
  script is upstream's, unchanged except that it reads the build job's step outputs and first takes
  ownership of the container-written tree. (The build step still writes the tarball, left in to keep
  the diff to upstream small; it costs a minute or two, and the publish step deletes it before
  committing so it never shares the disk with the git copy.) Merges of upstream changes to this file need care: see `upstream-merge.md`.
- **Caches.** The workflow caches the AGNOS image, scons, tinygrad and the venv. Caches have their
  own 10 GB per-repository allowance, separate from artifact storage and free; past 10 GB GitHub
  evicts the least recently used entries, which only makes the next build slower.
- **Minutes.** About 15–25 billed minutes per warm build at 2 vCPU, more for the first cold one,
  against 2,000 included minutes a month.
- **Money.** None, as long as builds stay within the included minutes. An account on GitHub Free
  with no payment method (or a $0 Actions budget) cannot be billed: GitHub stops jobs when the quota
  runs out instead of charging. Check Settings → Billing and licensing → Budgets before the first
  build to confirm there is no budget above $0; if one exists, a runaway could cost money.
- **Runner disk.** The private 2-vCPU arm64 runner's disk is smaller than the public 4-vCPU one;
  the workflow prints `df -h /` before and after the build and again at publish. Read those on the
  first run.

Things to watch on the first CI run:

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

### Before any device change

Every device write here (setup, repair, rotation, rollback) needs both, checked separately:

1. **owner confirms the truck is stationary and in Park**, at the time of the change. Nothing on the
   device proves this, so nothing replaces his word.
2. **`ssh comma cat /data/params/d/IsOffroad` prints `1`** (this build has no `IsOnroad` param).
   This only says openpilot is not started: `manager.py` sets it from the `started` state, and
   startup can be blocked while the truck is being driven by hand (overdue updates via
   `hardwared.py`'s `up_to_date` condition, device temperature, other startup conditions). It is a
   precondition, not proof of being parked.

An optional third, read-only signal: whether the truck's ignition is on. `pandad` and `hardwared`
run whether or not openpilot is started, so `pandaStates` carries the panda's ignition line and CAN
ignition even offroad (it is what `hardwared` uses to decide to start):

```bash
ssh comma 'cd /data/openpilot && PYTHONPATH=/data/openpilot timeout 10 python3 -c "
from openpilot.cereal import messaging
sm = messaging.SubMaster([\"pandaStates\", \"deviceState\"])
sm.update(3000)
print(\"ignition (line, can):\", [(p.ignitionLine, p.ignitionCan) for p in sm[\"pandaStates\"]], \"started:\", sm[\"deviceState\"].started)"'
```

Ignition off on every panda is a good sign that the truck is not being driven; ignition on says
nothing either way (a Rivian is often "on" while parked). Gear and standstill are not available
offroad: they come from `carState`, which `card` publishes only while openpilot is started. This
snippet has not yet been run on the device; check its output format on first use, and if it does
not work, skip it. It never replaces step 1.

### Steps (device writes: need owner's approval and both checks in "Before any device change")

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

### Seeing that updates have stopped

A broken key does not stop the truck driving the build it has; it stops new builds arriving, quietly
at first. Check read-only from the build host:

```bash
ssh comma 'cd /data/params/d; for p in UpdateFailedCount LastUpdateException LastUpdateTime UpdaterLastFetchTime UpdaterState; do printf "%s: " $p; cat $p 2>/dev/null || printf "(absent)"; echo; done'
ssh comma 'git -C /data/openpilot log -1 --format="%h %ci %s"'
ssh comma 'cd /data/openpilot && git ls-remote origin watteva-prebuilt'   # read-only; uses the deploy key
```

Healthy: `UpdateFailedCount` is 0, `LastUpdateException` is absent, and `LastUpdateTime` (UTC) is
within a few hours whenever the comma has been on Wi-Fi (the updater checks every 90 minutes, every 5
minutes after a failure). A key problem shows as a non-zero `UpdateFailedCount` and a
`LastUpdateException` containing `Permission denied (publickey)` (key missing, unreadable or removed
from GitHub), `Host key verification failed` (`known_hosts` missing or GitHub rotated its key), or
`Repository not found` (repository renamed or deleted, or the key detached from it). A newer
`watteva-prebuilt` commit on GitHub than the one the device runs, after a night on Wi-Fi, is the same
signal from the other side. The counter restarts at 0 when the updater restarts, so after a reboot
it can read 0 until the next attempt fails; trust `LastUpdateException` and `LastUpdateTime` more.
The `git ls-remote` line is the direct test: it prints one commit when the key works, and the same
error the updater stores when it does not.

**Do not wait for the "Update failed" alert for a credential problem.** The updater decides whether
the comma "has internet" by running an authenticated `git ls-remote origin HEAD`
(`check_for_update` in `system/updated/updated.py`). With a revoked, missing or unreadable key that
fails, so the updater records no internet, and the "Update failed" alert, which needs internet, is
never raised. A key problem therefore looks like a connectivity problem on the comma: the first
on-screen warning is likely the "Connect to the internet" prompt below, after about a day of
driving. Use the param and commit checks above, especially `LastUpdateException` and
`UpdaterLastFetchTime` going stale and the `git ls-remote` result, to catch it early.

What the comma shows if nobody notices:

- After more than 15 consecutive failures with internet up: the offroad alert "Update failed".
  Not shown for a credential failure, because the failed authenticated check counts as no internet.
- After 23 onroad hours and 80 drives since the last successful update: "Connect to the internet"
  with hours remaining (`Offroad_ConnectivityNeededPrompt`).
- After 27 onroad hours and 84 drives: `Offroad_ConnectivityNeeded`, and openpilot no longer starts
  when the truck turns on (`startup_conditions["up_to_date"]` in `system/hardware/hardwared.py`). The
  alert's Snooze button sets `SnoozeUpdate`, which allows engaging until the next offroad transition.
  Do not set `DisableUpdates` to get around it; fix the key.

### Repairing or rotating the key (device writes: owner's approval and both checks in "Before any device change")

Run both checks in "Before any device change" first. Then, on the comma:

1. Diagnose without changing anything:

```bash
ls -l /data/watteva/            # deploy_key must be -rw------- and owned by comma; known_hosts present
cd /data/openpilot
git config --get core.sshCommand; git remote get-url origin
ssh -i /data/watteva/deploy_key -o IdentitiesOnly=yes -o UserKnownHostsFile=/data/watteva/known_hosts -o StrictHostKeyChecking=yes -T git@github.com
# expected: "Hi mcflycodes/<name>! You've successfully authenticated, but GitHub does not provide shell access."
git ls-remote origin watteva-prebuilt
```

2. Repair what step 1 shows: `chmod 600 /data/watteva/deploy_key` for a permissions error; repeat
   setup step 3 if `core.sshCommand` or `origin` is wrong; refresh `known_hosts` with setup step 1's
   last two commands and compare the fingerprint with GitHub's published one if host verification
   fails. If the key file is gone (factory reset, or `/data` wiped) or the key is suspected
   compromised, rotate.
3. Rotate: make a new key under a new name (`/data/watteva/deploy_key_<yyyymmdd>`) with setup step 1,
   add its public half as a new read-only deploy key in GitHub (setup step 2), point
   `core.sshCommand` at it (setup step 3), and run the step 1 checks against it. Only when
   `git ls-remote origin watteva-prebuilt` succeeds with the new key, delete the old deploy key in
   GitHub (Settings → Deploy keys) and remove the old key file on the comma. A suspected compromise
   reverses the order: delete the old deploy key in GitHub first; the truck keeps driving its current
   build meanwhile.

Verify before relying on updates again: `git ls-remote origin watteva-prebuilt` prints the same commit
GitHub shows for the branch; on the comma's screen, Settings → Software → check for updates
completes without an error; and the param check above shows `UpdateFailedCount` 0, no
`LastUpdateException` and a fresh `LastUpdateTime`. If a newer build was waiting, let it download and
install as in setup step 4, then confirm its version after the next drive.

### Rollback to stock AdventurePilot

A device write: owner's approval and both checks in "Before any device change" first.

`git -C /data/openpilot remote set-url origin https://github.com/AdventurePilotDev/openpilot.git`,
then choose `dev-a` as the target branch in Settings → Software. **This removes every watteva patch**:
Stock `dev-a` uses upstream Speed Limit Assist behavior. Switch back to
`watteva-prebuilt` to restore this fork’s SLA behavior. Use it when the fork itself is the problem, not for
a broken key: a broken key only stops updates. Revoke the deploy key in GitHub if the device is lost
or replaced.

Note: the device reports its `GitRemote` to comma and sunnylink like any install, so the private
repository's name is visible to them (not its contents).

## Upstream merges

`upstream-merge.sh` and `upstream-merge.md`.
