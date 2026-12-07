# watteva: an AdventurePilot fork for one Rivian R1T

This repository is a fork of [AdventurePilot](https://github.com/AdventurePilotDev/AdventurePilot)
(sunnypilot/openpilot for the Rivian R1 on the xnor Extreme Dev Kit), built for one Rivian R1T and
its comma four. Nothing here goes upstream: no issues, pull requests or forum posts to
AdventurePilot, sunnypilot or openpilot. Changes that weaken a safety limit (driver monitoring, speed
control, panda safety, steering or acceleration caps) need the repository owner's explicit approval
first.

It is a plain public repository, not a GitHub fork, with AdventurePilot as the `upstream` remote.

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

The fork changes Speed Limit Assist (SLA) and nothing else that affects driving. Driver monitoring is
stock: `openpilot/selfdrive/monitoring` and `openpilot/selfdrive/selfdrived` are byte-identical to
upstream, and the gates run upstream's driver-monitoring tests unmodified. Each changed line carries
a `device-patch <name>` comment naming the patch.

| Patch | File | Change |
|---|---|---|
| `sla-rivian` | `openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/helpers.py` | Speed Limit Assist allowed on Rivian |
| `sla-all-speeds` | `.../speed_limit/speed_limit_assist.py` | No confirmation press under 50 mph |
| `sla-auto-confirm` | same | Starts without raising the PCM set speed to 70/80 mph |
| `sla-rearm` | same | Re-arms at the next limit change after a manual set-speed change |
| `sla-manual` | same | A manual set-speed change wins over automatic activation or re-arm in every state, on the very frame a debounced limit would have applied too (pending and inactive had no such priority; active and adapting always had it) |
| `sla-follows` | `openpilot/sunnypilot/selfdrive/controls/lib/longitudinal_planner.py` | Cruise target is limit + 15% while SLA is active, even above the set speed; a forced slowdown still wins |
| `sla-fresh` | same, plus `openpilot/sunnypilot/mapd/live_map_data/base_map_data.py` and the fork's own `.../speed_limit/limit_freshness.py` and `.../live_map_data/solution_freshness.py` | A limit counts only while the data behind it is live now, checked where it is produced and where it is used, and it may raise the target only from the map. At the map bridge (`base_map_data.py`, which republishes the stored `MapSpeedLimit` every second whatever its age): the value is read from one open file descriptor together with that file's identity (device, inode, modification time from the same descriptor), so the identity certifies exactly the bytes that were read; native mapd replaces the file once a second while it has a matched way (temp file and rename) and publishes no timestamp of its own, so each replacement is a new generation. A generation is dated from the observation before the one that first saw it (the oldest it can be: about one second on the 1 Hz bridge; a generation first seen after an observation gap is as old as the gap, and the first one a bridge ever sees is a baseline, never fresh), and the message is valid only while that dated age is within 2.5 s on the monotonic clock AND the file's modification time is within 2.5 s of the wall clock, not in the future (two independent conditions; the wall clock can only make things stricter, a clock step cannot revive an old generation), AND the bridge's own `gpsLocationSP` is alive, valid, received within 3 s and reporting a fix (mapd keeps computing from the last position it was given, so with GPS gone its output stays fresh-looking). At the planner: the limit's message is alive and valid in the SubMaster and was received within 1.5 s (the bridge publishes every 1.0 s), and for a map limit the planner's own GPS message is too, within 3 s, and reports a fix. Then SLA is given a limit only once the same (source, value) has been current without a break for 2 s, whether it is higher or lower than the one before (glitchy map data goes both ways; the owner's decision, 2026-12-07), and keeps the one applied before until then; a value or source change starts the hold over. When the applied limit's data stops being current SLA keeps it until a fixed deadline 2 s after the last frame it was current, never raising it and never moving the deadline: a frame or two of the value coming back does not renew it, only a candidate that completes a full 2 s hold replaces the applied limit; past the deadline the driver's selection stands and a returning limit waits a full hold (so after a glitch of n frames the target shows the selection for n frames two seconds later, before the limit applies again). Nothing applied or held survives a disengagement: while longitudinal control is off the applied state is cleared on every frame, and re-engaging applies only a candidate that is current then with a full hold behind it. The deadline travels with the value: the bridge publishes the live solution's expiry (its dated time plus 2.5 s, on CLOCK_MONOTONIC, fixed when the file was read) in the message's `solutionExpiryMonoTime` (the fork's own field appended to `LiveMapDataSP` in `custom.capnp`; 0 when not live), and the planner counts the limit only while its own monotonic clock is at or before it, ANDed with the 1.5 s receipt window, so a message delivered late counts for less and a missing expiry (0, or an older schema) not at all. End-to-end age budget for the solution behind any raised or held target, whatever the delivery delay: 2.5 s (the expiry) + 2.0 s (grace from a frame at or before it) = 4.5 s, every bound inclusive on one clock, against the owner's ceiling of 6 s; the receipt window adds nothing; the stopped-bridge stopped-writer worst case (a running bridge invalidates sooner); the SubMaster's own alive flag (10 s for a 1 Hz service) is not relied on. The cruise target may be raised above the driver's selection only by an applied map limit; a car-sourced limit (`carStateSP`, which the Rivian does not populate) only ever lowers, with the same hold and grace: the car message is fresh whenever CAN is while the sign reading inside it may be seconds old. A forced slowdown (v_cruise 0), the driver's own set-speed change (`sla-manual`) and disengagement act on the frame they happen. A remembered or frozen limit never activates SLA, never re-arms it and never raises the target. (Upstream keeps the last limit for the life of the process, counts it as a limit, and its own map-data age check subtracts a GPS epoch time from a monotonic clock, so it never expires anything on a device.) `sla-rearm` re-arms only on a limit that differs from the last one held, so a limit that drops out and comes back is not a change. The independent acceptance oracle for all of this is `tools/watteva/tests/test_sla_oracle.py`. |

A few marked lines in four upstream files, on by default, with the real logic in two modules of the
fork's own. The fork's own tests for them are in `tests/` (`test_sla.py`); the upstream
tests they contradict are listed as expected failures in `gate-inventory.json`.

## Gates

Run from the repository root on a build host (verified on an x86_64 RHEL 10 host with no C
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
fails the run. The last such errors come while the interpreter clears its modules, after atexit,
when a destructor of an object a module still holds runs with module and builtin names already
gone; the runner therefore opens that file once at startup and its hooks keep everything they call
bound, writing with `os.write` and no name lookup, and write a fixed entry if the error cannot even
be described. As a backstop that needs no hook at all, the gate also rejects a run whose log holds
the interpreter's own `Exception ignored ...` report, which Python prints for every such error,
including one raised after something put its default hooks back. pytest's own `unraisableexception` and `threadexception` plugins are disabled for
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
| `harness` | Tripwire: everything that shapes the gated pytest runs hashes as `gate_harness_manifest.txt` says: the gate package (every `.py` directly in `tools/watteva`, `gate-inventory.json`, `tests/__init__.py`, `tests/host_env.py`, and every package `__init__.py` on the import path of a `-p` plugin or the runner, present or not), every `conftest.py` in a gated folder or any folder above it (pytest loads those), every configuration file name pytest itself looks for (its own list for the pinned version: `pytest.toml`, `.pytest.toml`, `pytest.ini`, `.pytest.ini`, `pyproject.toml`, `tox.ini`, `setup.cfg`) in those folders, with `pyproject.toml` reduced to its `[tool.pytest]` table, every file of `*.dist-info`/`*.egg-info` at the tree root, and the plugin closure: every module a `pytest_plugins` names (in a conftest, a plugin, or a plugin's plugin, followed transitively), the `-p` plugins, the runner, the module each tree-root or interpreter `pytest11` entry point names, each with the package `__init__.py` files on its import path, plus every tree module those files import, followed transitively whatever top-level package it is in (the product under test included: a hook or helper the harness reaches is harness wherever it sits, so no package is exempt by location; as of this writing that adds the `openpilot`, `openpilot/cereal` and `openpilot/common` package initializers, which `tests/host_env.py` imports). A `pytest11` plugin the interpreter sees is also recorded as its distribution name, version and RECORD, and hashed with every `.py` of its top-level package. A `pytest_plugins` declaration is followed in exactly one form, a single top-level unconditional assignment of a literal string or list of names; any other occurrence of that name in a scanned file (inside an `if`, `try` or function, a second or augmented assignment, an import, an attribute, a `global`, an `__all__` entry) or a star import, which could re-export it, fails the gate whatever the manifest says, as does a name that cannot be resolved without importing it. Imports of installed libraries are not followed: they are pinned by the lockfile. Anything added, removed or changed fails the gate until the manifest is regenerated, so a harness change has to be committed in the manifest and shows up in review (an upstream merge that touches a manifested product file does too). Regenerate with `uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/watteva/gates.py --write-harness-manifest` and commit the result with the change it describes. |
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

**Recommendation: build `watteva-prebuilt` with the existing GitHub Actions workflow, started by
hand after the gates pass.** The comma keeps running a prebuilt exactly as it does on `dev-a` today,
built inside the AGNOS image the device runs, with upstream's guards (shared libraries resolve, ION
camera build, no LFS stubs, 6 model files present).

Options considered:

| Option | Verdict |
|---|---|
| (a) GitHub Actions prebuilt | **Recommended.** Proven pipeline that ships with the code, on the same `ubuntu-24.04-arm` runners upstream uses. Upstream's warm builds take 4.5–6.5 min (build) + 3.5–12 min (publish); the first cold build is much longer (AGNOS image download, empty scons and tinygrad caches). Standard-runner minutes are free for public repositories. |
| (b) comma builds a source branch itself | Fallback only. With no `prebuilt` marker the device runs scons at every new version, on its 4 cores, including model compilation, and has about 9 GB free on `/data`; a failed build leaves the truck without openpilot until fixed, found in the driveway. |
| (c) build on the gate host and push a prebuilt | Not recommended. The build must run in an arm64 AGNOS container; an x86_64 host would need QEMU emulation (root, binfmt, loop mounts, a container runtime, and a several-times-slower model compile), and the gate host has no compiler. |

What this branch changes in the workflow: upstream hands a 1.2 GB `prebuilt.tar.gz` from the build
job to a separate publish job through an Actions artifact. `build-prebuilt-arm.yaml` here publishes
from the build job itself, from the tree the build already left in `OUTPUT_DIR`, so no artifact is
uploaded and artifact storage stays at 0 MB whatever the repository's plan. The publish script is
upstream's, unchanged except that it reads the build job's step outputs and first takes ownership
of the container-written tree. (The build step still writes the tarball, left in to keep the diff to
upstream small; it costs a minute or two, and the publish step deletes it before committing so it
never shares the disk with the git copy.) Merges of upstream changes to this file need care: see
`upstream-merge.md`. The workflow caches the AGNOS image, scons, tinygrad and the venv; past the
per-repository cache allowance GitHub evicts the least recently used entries, which only makes the
next build slower.

Things to watch on the first CI run: the `df -h /` lines the workflow prints before and after the
build and at publish, the model compile step, and the other upstream workflows (`nightly-sp-sync.yaml`
runs every Monday on a schedule; the others run on manual dispatch or pull requests). Disable all
but `build-prebuilt-arm.yaml` right after creating the repository.

### Steps (outward-facing, once the repository name is confirmed)

1. Create the public repository, empty. In Settings → Actions → General, choose "Disable actions"
   before the first push so upstream's workflows do not start.
2. Push the trunk only: `git remote add origin https://github.com/<owner>/<name>.git` then
   `git push origin watteva`. The local pack is about 1.6 GB for all branches; if GitHub's 2 GB
   per-push limit is hit, push an older ancestor of `watteva` first. Set `watteva` as the default branch.
3. Re-enable Actions, then disable every workflow except Build Prebuilt (ARM), for example
   `gh workflow disable nightly-sp-sync.yaml --repo <owner>/<name>` (and `build-default-models.yaml`,
   `compile-warp-kernels.yaml`, `test-big-warp.yaml`, `test_models.yml`).
4. Build the exact commit the gates passed on:
   `gh workflow run build-prebuilt-arm.yaml --repo <owner>/<name> --ref watteva -f source_branch=watteva -f source_sha=$(git rev-parse watteva)`.
   The run is bound to that one commit: it refuses anything but a full commit id, checks out that
   commit (not the branch, which may have moved by the time a runner picks the job up), requires it
   to be on `source_branch` (which only names the prebuilt branch), runs these same gates on that
   checkout before building, and the publish step refuses unless the commit checked out, the commit
   the gates ran on and the commit named at dispatch are one and the same
   (`tools/watteva/publish-guard.sh`; `tools/watteva/publish-guard.sh selftest` checks its refusals).
   It publishes `watteva-prebuilt`, whose commit message names the source and gated commit.
5. Before every later build: gates pass on `watteva` locally, then step 4 with that commit. Building
   is the deploy step.

## Pointing the device at this repository

The comma's updater (`openpilot/system/updated/updated.py`) runs plain `git ls-remote` and
`git fetch origin <branch>` as user `comma`, with whatever `origin` is in
`/data/openpilot/.git/config` (`https://github.com/AdventurePilotDev/openpilot.git` on a stock
AdventurePilot install, the old name of AdventurePilot), and the target branch from the
`UpdaterTargetBranch` param. It adds no credentials of its own, which is all a public HTTPS origin
needs. `/data` survives reboots and AGNOS updates, and `/data/openpilot/.git/config` survives
openpilot updates (the updater stages each update in an overlay of `/data/openpilot` and swaps the
whole tree including `.git`), so the origin change is made once. `/home` is an overlay on a RAM disk
and is wiped at every reboot, so nothing may live there.

The repository is public; the device's unauthenticated fetches depend on that, so making it private
would quietly stop updates.

### Before any device change

Every device write here (switching the origin, changing the branch, rolling back) needs both,
checked separately:

1. **The owner confirms the truck is stationary and in Park**, at the time of the change. Nothing on
   the device proves this, so nothing replaces that confirmation.
2. **`cat /data/params/d/IsOffroad` on the device prints `1`** (this build has no `IsOnroad` param).
   This only says openpilot is not started: `manager.py` sets it from the `started` state, and
   startup can be blocked while the truck is being driven by hand (overdue updates via
   `hardwared.py`'s `up_to_date` condition, device temperature, other startup conditions). It is a
   precondition, not proof of being parked.

An optional third, read-only signal: whether the truck's ignition is on. `pandad` and `hardwared`
run whether or not openpilot is started, so `pandaStates` carries the panda's ignition line and CAN
ignition even offroad (it is what `hardwared` uses to decide to start). On the device:

```bash
cd /data/openpilot && PYTHONPATH=/data/openpilot timeout 10 python3 -c "
from openpilot.cereal import messaging
sm = messaging.SubMaster(['pandaStates', 'deviceState'])
sm.update(3000)
print('ignition (line, can):', [(p.ignitionLine, p.ignitionCan) for p in sm['pandaStates']], 'started:', sm['deviceState'].started)"
```

Ignition off on every panda is a good sign that the truck is not being driven; ignition on says
nothing either way (a Rivian is often "on" while parked). Gear and standstill are not available
offroad: they come from `carState`, which `card` publishes only while openpilot is started. This
snippet has not yet been run on the device; check its output format on first use, and if it does
not work, skip it. It never replaces step 1.

### Steps (device writes: the owner's approval and both checks in "Before any device change")

1. On the device, point the checkout at this repository (repository-level config, so it travels
   with updates):

```bash
cd /data/openpilot
git remote set-url origin https://github.com/<owner>/<name>.git
git ls-remote origin watteva-prebuilt     # must print one commit, with no credential
```

2. On the comma's screen: Settings → Software, check for updates (this refreshes the branch list
   from the new remote), then target branch → "prebuilt branches" → `watteva-prebuilt`; download,
   then reboot to install when offered. The first fetch downloads the whole new prebuilt history
   (about 1.2 GB) over Wi-Fi.
3. Confirm after the next drive: Settings → Software shows the `watteva-prebuilt` version. From
   here on, changes ship as commits here.

### Seeing that updates have stopped

A broken origin does not stop the truck driving the build it has; it stops new builds arriving,
quietly at first. Check read-only, on the device:

```bash
cd /data/params/d; for p in UpdateFailedCount LastUpdateException LastUpdateTime UpdaterLastFetchTime UpdaterState; do printf "%s: " $p; cat $p 2>/dev/null || printf "(absent)"; echo; done
git -C /data/openpilot log -1 --format="%h %ci %s"
git -C /data/openpilot ls-remote origin watteva-prebuilt
```

Healthy: `UpdateFailedCount` is 0, `LastUpdateException` is absent, and `LastUpdateTime` (UTC) is
within a few hours whenever the comma has been on Wi-Fi (the updater checks every 90 minutes, every 5
minutes after a failure). An origin problem shows as a non-zero `UpdateFailedCount` and a
`LastUpdateException` containing `Repository not found` (repository renamed, deleted or made
private). A newer `watteva-prebuilt` commit on GitHub than the one the device runs, after a night on
Wi-Fi, is the same signal from the other side. The counter restarts at 0 when the updater restarts,
so after a reboot it can read 0 until the next attempt fails; trust `LastUpdateException` and
`LastUpdateTime` more. The `git ls-remote` line is the direct test: it prints one commit when the
origin works, and the same error the updater stores when it does not.

What the comma shows if nobody notices:

- After more than 15 consecutive failures with internet up: the offroad alert "Update failed".
- After 23 onroad hours and 80 drives since the last successful update: "Connect to the internet"
  with hours remaining (`Offroad_ConnectivityNeededPrompt`).
- After 27 onroad hours and 84 drives: `Offroad_ConnectivityNeeded`, and openpilot no longer starts
  when the truck turns on (`startup_conditions["up_to_date"]` in `system/hardware/hardwared.py`). The
  alert's Snooze button sets `SnoozeUpdate`, which allows engaging until the next offroad transition.
  Do not set `DisableUpdates` to get around it; fix the origin.

### Rollback to stock AdventurePilot

A device write: the owner's approval and both checks in "Before any device change" first.

`git -C /data/openpilot remote set-url origin https://github.com/AdventurePilotDev/openpilot.git`,
then choose `dev-a` as the target branch in Settings → Software. **This removes every watteva patch**:
on stock `dev-a`, Speed Limit Assist neither runs on Rivian nor follows the limit at +15%. The truck
drives stock until it is switched back to `watteva-prebuilt`. Use it when the fork itself is the
problem.

## Upstream merges

`upstream-merge.sh` and `upstream-merge.md`.
