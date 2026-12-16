# RivPilot 1.0 comma four trial build

RivPilot 1.0 is sunnypilot 1.0 plus a Rivian layer (see [ATTRIBUTION.md](../ATTRIBUTION.md)). This page covers
the trial build: how it is made, what it contains, what the device downloads itself, and how to check it. It is
a trial, not a release. Installing it on a vehicle needs its own owner-approved procedure.

## Building

Dispatch **Build Prebuilt (ARM)** ([build-prebuilt-arm.yaml](../.github/workflows/build-prebuilt-arm.yaml)) with
the branch to build as the workflow ref. It runs only in `mcflycodes/RivPilot`, only when dispatched by hand, on
GitHub's free `ubuntu-24.04-arm` runner, with read-only repository access and no secrets. It never pushes a
branch or tag. Its only output is the workflow artifact `rivpilot-1.0-arm-trial-<run-id>-<attempt>`, which
expires after 14 days.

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
   The Panda firmware is built without `RELEASE`, so the app and bootstub are
   **debug-signed**, with the pinned panda commit in their version string.
4. Starts both model runtimes on tinygrad's a630 mock and records the parked-acceptance fixtures
   ([check-qcom-models.py](../tools/rivpilot/check-qcom-models.py)).
5. Strips the tree as sunnypilot does: no object files, SConscripts, ONNX sources or tinygrad tests. It checks
   that the native services resolve their libraries in the untouched image and that the tree stays under 600 MB.
6. Writes the manifest and receipt ([trial_manifest.py](../tools/rivpilot/trial_manifest.py)), verifies them,
   and packs `prebuilt.tar.gz`, capped at 1.5 GiB, with its sha256.

## The artifact

| File | What it is |
|---|---|
| `prebuilt.tar.gz`, `.sha256` | The installable tree, with symlinks and executable bits |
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
- the sha256 and mode of every file.

`create` also checks every packaged file that git tracks against the commit. Committed files must match their
git blob and LFS files must match their pointer, so everything else in the tree was built.

The build stamp is `1.0-trial-<run-id>-<attempt>`, in `RIVPILOT_BUILD`. `build.json` sets the version to
`RivPilot 1.0-trial-<run-id>-<attempt>`, which is what the device shows. It also sets the channel
`rivpilot-1.0-trial`, the commit, the origin and a one-line release note. The native logs keep sunnypilot's compiled-in version
(`2026.003.000`), because `version.h` is unchanged.

To check a download, compare the run's head SHA with the receipt, then:

```sh
sha256sum -c prebuilt.tar.gz.sha256
mkdir prebuilt-tree && tar -xzf prebuilt.tar.gz -C prebuilt-tree
PYTHONPATH=/path/to/source python3 /path/to/source/tools/rivpilot/trial_manifest.py verify prebuilt-tree receipt.json
```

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

## Parked acceptance

The mock is not the GPU. Before an onroad start, keep the vehicle parked with the manager offroad and run, in
the installed tree:

```sh
/usr/local/venv/bin/python tools/rivpilot/check-models-offroad.py --manifest-sha256 SHA_FROM_VERIFIED_RECEIPT
DEV=QCOM PYTHONPATH=.:tinygrad_repo /usr/local/venv/bin/python -m openpilot.sunnypilot.modeld_v2.mock_parity check \
  /data/media/0/models/driving_ch_driving_november_05_2026_tinygrad.pkl
```

[check-models-offroad.py](../tools/rivpilot/check-models-offroad.py) verifies the six packaged models and their
fixtures against the manifest, requires the real KGSL interface, and compares each model's outputs on the GPU with
the fixtures the mock recorded. It aborts if the manager leaves offroad and checks the summed p95 stage time against
50 ms per camera. The second command replays the downloaded model's check frame on the GPU, which is sunnypilot's
own device check. Neither command proves onroad behaviour.

## OS and updates

The tree requires AGNOS `20.8-sunnypilot.1`. That is sunnypilot's image, not comma's 20.8: its boot and system
partitions differ, and its manifest downloads from sunnypilot's Hugging Face repository. When `/VERSION` differs,
[launch_chffrplus.sh](../launch_chffrplus.sh) flashes the pinned OS before the manager starts. An install
procedure has to plan the OS change and its rollback together.

The tree has no Git metadata. Set `DisableUpdates=1` so [updated.py](../openpilot/system/updated/updated.py) stays
idle; software and firmware updates for a trial are manual. [version.py](../openpilot/common/version.py) reads
`build.json` before Git, so the manager publishes the trial's version, commit, origin and channel.
`rivpilot-1.0-trial` is neither a release nor a tested channel.
