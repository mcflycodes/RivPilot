# RivPilot 1.0 comma four trial build

RivPilot 1.0 is sunnypilot 1.0 plus a Rivian layer (see [ATTRIBUTION.md](../ATTRIBUTION.md)). This page covers
the trial build: how it is made, what it contains, what the device downloads itself, and how to check it. It is
a trial, not a release. Installing it on a vehicle needs its own owner-approved procedure.

**It covers only unnumbered trial artifacts.** A trial has no build number, tag or GitHub Release. Numbered release, RC
and dev builds are made by the same workflow and packaged the same way, but are named, noted and published as
[RELEASING.md](RELEASING.md) describes.

## Building

Dispatch **Build Prebuilt (ARM)** ([build-prebuilt-arm.yaml](../.github/workflows/build-prebuilt-arm.yaml)) with
the branch to build as the workflow ref. It runs only in `mcflycodes/RivPilot`, only when dispatched by hand, on
GitHub's free `ubuntu-24.04-arm` runner, with read-only repository access and no secrets. A trial never pushes a
branch or tag. Its only output is the workflow artifact `rivpilot-1.0-arm-trial-<run-id>-<attempt>`, which
expires after 14 days.

Leave `release_kind` at `trial` and the other inputs empty. `build_number` is not accepted for a trial: with one, or
with `stage_number` or `publish_release`, the run fails before anything is compiled. The device shows
`RivPilot 1.0 · trial build`, with the openpilot version from [version.h](../openpilot/common/version.h). The run stamp
and the commit identify a trial.

[build-trial-arm.sh](../tools/rivpilot/build-trial-arm.sh) follows sunnypilot's own prebuilt build
(`sunnypilot-build-prebuilt.yaml`, which is guarded off in this repository):

1. Pulls every LFS object and copies the release file set (`tools/release/release_files.py`, without the Chestnut
   big model) into a fresh tree.
2. Imports the AGNOS system image that [agnos.json](../openpilot/common/hardware/comma/agnos.json) pins
   (`20.8-sunnypilot.1`, the version [launch_env.sh](../launch_env.sh) requires). It checks the sparse and the
   raw hash before importing the image into Docker.
3. Builds inside that image the way sunnypilot does: with the image's own `/usr/local/venv`, the one the device
   runs, so the native services keep their RUNPATHs into it; with the same mock flags; with `scons --minimal`. Unlike sunnypilot's prebuilt, which downloads its two compiled networks, it compiles all
   six model files itself (below), the driver-monitoring warps without benchmark runs as sunnypilot publishes them.
   The Panda firmware is built without `RELEASE`: the app is **debug-signed**, and the bootstub, a raw image
   that is not signed itself, accepts apps signed with the debug key. Both carry the pinned panda commit in their
   version string. As with Build 11, the debug firmware lets the Rivian safety mode allow openpilot longitudinal
   control (`ACM_longitudinalRequest`), which release firmware refuses. The Rivian safety checks still apply: the
   message allowlist, the relay and receive checks, and the acceleration limits.
4. Starts both model runtimes on tinygrad's a630 mock and records the parked-acceptance fixtures
   ([check-qcom-models.py](../tools/rivpilot/check-qcom-models.py)).
5. Strips the tree as sunnypilot does: no object files, SConscripts, ONNX sources or tinygrad tests. It checks
   that the native services resolve their libraries in the untouched image and that the tree stays under 600 MB.
6. Sets every directory to 0755 and every file to 0755 or 0644, writes the manifest and receipt
   ([trial_manifest.py](../tools/rivpilot/trial_manifest.py)), verifies them, and packs `prebuilt.tar.gz`,
   capped at 1.5 GiB, with its sha256. It then unpacks the archive twice, with the checked `extract` and with
   plain `tar` under umask 022, and verifies both copies.

## The artifact

| File | What it is |
|---|---|
| `prebuilt.tar.gz`, `.sha256` | The installable tree, with its directories, symlinks and permission bits |
| `receipt.json` | Source SHA, manifest digest, repository, run id and attempt, workflow SHA |
| `qcom-model-verification.json` | The mock runs: CPU comparison, both runtimes, the model manager model |
| `published-models.json` | The six compiled models against sunnypilot's two publications |
| `published-tree.json` | Every file against sunnypilot's staging prebuilt of the same base |

Inside the tree, `rivpilot-manifest.json` records:
- the source SHA and all seven submodule pins;
- the AGNOS version, the sha256 of `agnos.json` and the system image's sparse and raw hashes;
- the Panda firmware version, layout and debug signature;
- the ONNX and compiled model hashes, and the results of the runtime and published-build checks;
- the build stamp;
- every directory, file and symlink: its type, its full permission bits (0755 or 0644), a file's sha256 and a
  symlink's target, which must stay inside the tree.

`create` also checks every packaged file that git tracks against the commit. Committed files must match their
git blob and LFS files must match their pointer, so everything else in the tree was built.

The build stamp is `1.0-trial-<run-id>-<attempt>`, in `RIVPILOT_BUILD`. `build.json` sets the version to
`RivPilot 1.0-trial-<run-id>-<attempt>`, which is what the device shows. It also sets the channel
`rivpilot-1.0-trial`, the commit, the origin and a one-line release note. Its `rivpilot` block holds the kind
(`trial`), the stamp, the openpilot version, an empty build number and the short label the home screen shows; `verify`
checks that they all match the stamp. The full version stays in Settings > Software. The native logs keep sunnypilot's compiled-in version
(`2026.003.000`), because `version.h` is unchanged.

To check a download, compare the run's head SHA with the receipt, then:

```sh
sha256sum -c prebuilt.tar.gz.sha256
PYTHONPATH=/path/to/source python3 /path/to/source/tools/rivpilot/trial_manifest.py extract prebuilt.tar.gz prebuilt-tree
PYTHONPATH=/path/to/source python3 /path/to/source/tools/rivpilot/trial_manifest.py verify prebuilt-tree receipt.json
```

`extract` checks every archive entry before it writes anything: no absolute or `..` paths, no duplicates, no entry
below a symlink, symlink targets that stay inside the tree, only directories, regular files and symlinks, and only
the recorded permission bits. `verify` then compares the whole tree with the manifest: any added, missing or
changed entry fails, an empty directory or a permission change included. The manifest itself must be a regular
file inside the tree, and it is checked before anything else in the tree is read.

Verification is for a **freshly unpacked tree, before its first launch**. Once it runs, the tree changes
legitimately: the launcher adds the submodule package symlinks (`msgq`, `opendbc`, `rednose`, `teleoprtc`,
`tinygrad`), and the software writes caches and `__pycache__` directories. Params live outside the tree, in
`/data/params`. To recheck a tree that has run, unpack the artifact again and compare.

## Models: packaged and downloaded

**Packaged (the stock runtime, no model selected).** These are the six files in
`openpilot/selfdrive/modeld/models/`:
- `driving_tinygrad.pkl`, compiled from `driving_supercombo.onnx` (sha256 `586696c9…`, the same ONNX as comma's
  openpilot 1.0);
- `dmonitoring_model_tinygrad.pkl`, compiled from `dmonitoring_model.onnx` (`107163fb…`);
- the driving warps and driver-monitoring warps for both cameras (1928x1208 and 1344x760).

They are compiled for the a630 on tinygrad's mock at the pinned tinygrad (`8ece4637`), which is how sunnypilot
builds its own. `modeld` and `dmonitoringmodeld` run them when the model manager has no model selected. The tree
also carries sunnypilot's committed modeld_v2 warps in `openpilot/sunnypilot/modeld_v2/models/`.

**Downloaded by the device (the model manager runtime).** The first drive uses the Cheddar model (November 05,
2026) from sunnypilot's v27 catalog. Selecting it in the model manager makes the device download
`driving_ch_driving_november_05_2026_tinygrad.pkl` from sunnypilot's Hugging Face dataset to
`/data/media/0/models`. The device checks the catalog's sha256 (`24fa1b3e…`) before use, and `modeld_v2` runs it
in place of `modeld`. The trial does not package this file. The build downloads the same file, checking that the
catalog still lists the pinned name and sha256, only to test it.

**Compared with sunnypilot's published builds.** sunnypilot publishes this base's models twice. One copy is in
its `staging` prebuilt branch: commit `ab4901c027`, built from master `273a337e40`, with all six files. The
other is in its Hugging Face defaults index: the driving and monitoring networks, by ONNX hash and tinygrad pin.
The build fails unless all six compiled files are byte-identical to both
([qcom_pickle_compare.py](../tools/rivpilot/qcom_pickle_compare.py)). The packaged models are therefore the bytes
sunnypilot ships. `published-tree.json` lists every file that differs from sunnypilot's staging tree, which shows
the RivPilot layer and the build metadata. comma's 1.0 pickles are not compared byte for byte, because comma
builds them with a different tinygrad.

**Both runtimes start.** On the a630 mock, inside the AGNOS image, the stock runtime builds `modeld`'s and
`dmonitoringmodeld`'s `ModelState` for both cameras. The driving model warms up and runs a frame with finite
outputs. The model manager model replays its recorded comma four check frame bit for bit (sunnypilot's
`mock_parity`). Then `modeld_v2` builds its `ModelState` for both cameras and warms up. The networks are also
compared with tinygrad's CPU run of the ONNX source, and the warps with the CPU warp. A mismatch beyond
`rtol=0.06, atol=0.08` (or one intensity level for warps) is reported as a warning, not a failure.

On the trial builds, the warps, the monitoring network and the driving network's recurrent state match the CPU run
within tolerance. The driving network's `outputs` do not: on the one random input, 62 of its 2,580 values are
outside tolerance, with a largest absolute difference of 4.30. The cause is not isolated. FP16 arithmetic on an
uncorrelated random input is a plausible explanation, but it has not been shown. The compiled file is byte-identical
to sunnypilot's published one, so this is not a build difference. The gate is the parked check below. It runs the
synthetic 'scene' inputs on the device's GPU and fails on any value outside tolerance: the networks against the
mock's outputs, the warps against the CPU warp.

## Parked acceptance

The mock is not the GPU. Before an onroad start, keep the vehicle parked with the manager offroad and run, in
the installed tree:

```sh
/usr/local/venv/bin/python tools/rivpilot/check-models-offroad.py --manifest-sha256 SHA_FROM_VERIFIED_RECEIPT
```

[check-models-offroad.py](../tools/rivpilot/check-models-offroad.py) requires the real KGSL interface and checks
the manifest against the digest from the verified receipt. Before it touches the GPU, it requires the model
manager's selected model to be the exact file the trial build tested. The selected bundle must name
`driving_ch_driving_november_05_2026_tinygrad.pkl`, and both its listed sha256 and the downloaded file's sha256
must equal the one recorded in the verified manifest. The device itself trusts the online catalog's hash, which
can change, so this check does not. If the model is not selected, has not been downloaded, or differs, the check
says so and stops.

It then verifies the six packaged models and their fixtures against the manifest, and runs each fixture on the
GPU. The 'scene' fixtures are synthetic: generated road-like and cabin-like images, not recorded road scenes. The
networks' outputs are compared with the mock's outputs within `rtol=0.06, atol=0.08`, and the warps with the CPU
warp's within one intensity level. Any value outside tolerance on a scene fixture fails the check, while the random
fixtures are reported only. It replays the selected model's check frame on the GPU
(sunnypilot's `mock_parity` device check, which must be bit-identical), and hashes the file again afterwards. It
aborts if the manager leaves offroad, and checks the summed p95 stage time against 50 ms per camera. It does not
prove onroad behaviour.

## OS and updates

The tree requires AGNOS `20.8-sunnypilot.1`. That is sunnypilot's image, not comma's 20.8: its boot and system
partitions differ, and its manifest downloads from sunnypilot's Hugging Face repository. When `/VERSION` differs,
[launch_chffrplus.sh](../launch_chffrplus.sh) flashes the pinned OS before the manager starts. An install
procedure has to plan the OS change and its rollback together.

The tree has no Git metadata, and software updates for a trial are manual. Install it as a fresh
tree, not over an existing one, and before its first launch:
- make sure the tree has no `.overlay_init` file (the artifact has none);
- set `DisableUpdates=1`.

The order matters. When `.overlay_init` exists, [launch_chffrplus.sh](../launch_chffrplus.sh) swaps in an update
that an earlier install's updater already finalized (`/data/safe_staging/finalized`) at boot. That happens before
[updated.py](../openpilot/system/updated/updated.py) starts, so `DisableUpdates` cannot stop it. Without
`.overlay_init`, the launcher skips the swap, and with `DisableUpdates=1` the updater stays idle and never creates
`.overlay_init`.

Panda firmware is not covered by `DisableUpdates`. On first launch,
[pandad.py](../openpilot/selfdrive/pandad/pandad.py) compares the internal panda's firmware with the tree's, and if
they differ, or the panda is stuck in its bootstub, it flashes the tree's debug firmware automatically (and in
recovery, the bootstub too). Plan the install with that in mind: the first launch changes the panda's firmware,
and a rollback has to flash the previous firmware back. [version.py](../openpilot/common/version.py) reads
`build.json` before Git, so the manager publishes the trial's version, commit, origin and channel.
`rivpilot-1.0-trial` is neither a release nor a tested channel.
