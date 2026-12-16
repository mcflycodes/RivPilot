# RivPilot 1.0 ARM trial

Dispatch **Build Prebuilt (ARM)** using the 1.0 source branch as the workflow ref.
The workflow builds that commit on a standard `ubuntu-24.04-arm` runner inside
the system image pinned by 1.0's AGNOS manifest. The workflow artifact is
`rivpilot-1.0-arm-trial-<run-id>-<attempt>`. It expires after 14 days.

Download from the successful run. Check the run's head SHA and match the receipt
to the run and attempt. In the download directory, verify and unpack with

```sh
sha256sum -c prebuilt.tar.gz.sha256
mkdir prebuilt-tree
tar -xzf prebuilt.tar.gz -C prebuilt-tree
python3 /path/to/source/tools/rivpilot/trial_manifest.py verify prebuilt-tree receipt.json
```

The tarball preserves symlinks and executable bits. Its manifest binds the
source and submodule SHAs, AGNOS system hash, signed debug Panda firmware and
per-file SHA-256 hashes. `RIVPILOT_BUILD` identifies this trial by run and
attempt. The GitHub artifact supplies provenance for the receipt. The archive
is capped at 1.5 GiB. The optional Chestnut model exceeds the upstream Git blob
size limit, so the trial includes it with its own limit and verifies its exact
size and digest against the source LFS pointer before upload.

The debug-signed H7 app and bootstub are rebuilt from the pinned Panda and
opendbc gitlinks. The debug variant enables Rivian alpha longitudinal safety
messages, including with the angle harness. The trial's `build.json` selects
`rivpilot-1.0-trial`, a development channel that preserves the alpha
longitudinal setting when the car reports support.

## Models

Both ONNX models and all four camera warps share the stock
[1.0 SConscript](../openpilot/selfdrive/modeld/SConscript).
The stock tinygrad pin reports `QCOM has no interface 'MOCK'`. The ARM
build adds main's A630 mock in a temporary compiler tree and restores the
SConscript before packaging. The artifact carries the stock runtime, both
source ONNX models, optional Chestnut pickles and the six QCOM outputs.
`qcom-model-verification.json` records target, digests, model metadata checks
and numerical comparisons with the pinned tinygrad and ONNX Runtime CPU
backends. The driving outputs differed from both CPU references in hosted
testing. Investigate any `qcom_cpu_parity: false` trial before installing it.
A real comma four must still
validate GPU execution against the installed KGSL driver, live camera buffers,
timing and thermals, and onroad behavior.

Comma's [published 1.0 comma four tree](https://github.com/commaai/openpilot/tree/4cbaf87aa42dba546c8b9cc019bf1a6a6733d2e7/openpilot/selfdrive/modeld/models)
also ships six QCOM pickles. Its [release build script](https://github.com/commaai/openpilot/blob/8773a6b3f7a92479638e2e97829a10d067f61e27/tools/release/build_release.sh)
compiles them on the device release builder, removes the source ONNX files,
and sets the `prebuilt` marker. That published build uses the same tinygrad
gitlink but a different driving ONNX blob from RivPilot's 1.0 baseline.

## AGNOS 20.8 and rollback

Build 11 pins 20.6 and this trial pins 20.8. The
[20.8 manifest](../openpilot/common/hardware/comma/agnos.json)
lists seven A/B partitions. Its compressed blobs on comma's
`commadist.azureedge.net/agnosupdate/` CDN totaled 496,770,072 bytes
(about 497 MB, 474 MiB) when checked. The system blob accounts for
480,698,816 bytes. The flashed partition sizes total 2,195,437,144 bytes.
The updater skips partitions that already match in the target slot, so the
actual download can be smaller.

- With a normal managed Git update, [updated.py](../openpilot/system/updated/updated.py)
  compares the running OS version with the staged tree's `launch_env.sh`.
  On mismatch it clears overlay consistency, uses `agnos.py` to stage the OS
  in the inactive slot, and finalizes the openpilot overlay only afterward.
- With a manual tree swap, [launch_chffrplus.sh](../launch_chffrplus.sh)
  compares `/VERSION` with `AGNOS_VERSION` on the new tree's first launch,
  before starting manager. It marks the current boot slot successful and
  calls `agnos.py --verify`. A verified inactive slot is selected and the
  launcher reboots. If verification fails, the bundled updater UI invokes
  [agnos.py --swap](../openpilot/common/hardware/comma/agnos.py) and reboots
  on success. That is the first-launch path for the unpacked trial artifact.
- `agnos.py` chooses the opposite of the current boot slot. When flashing,
  it marks the target unbootable, verifies partition data and hashes, and
  selects it with `abctl --set_active` after verification. The previous slot
  remains available unless overwritten by a later flash. Selection clears
  the stored markers on partitions that use marker-based verification.
- [Build 11's launcher](https://github.com/mcflycodes/RivPilot/blob/3f591df906f6e31812b453d65c4fd6da3e1a4ea0/launch_chffrplus.sh)
  uses version inequality, so restoring its tree from 20.8 triggers the same
  path for 20.6 before manager. It switches to a verified inactive 20.6
  slot or downloads and reflashes whatever fails verification. A previous
  20.6 slot can be bootable with cleared markers, so keeping it does not
  guarantee a zero-download rollback. Plan to roll back both the tree and the
  OS. Running Build 11 userspace on 20.8 with the version check bypassed
  remains unverified.

Promotion needs an approved 1.0 channel such as `rivpilot-1.0-staging`,
an immutable install tree, exact-source CI and receipt verification, and
an owner-gated publish and rollback procedure. Offroad validation must
cover the internal SPI Panda and external xnor kit compatibility.
