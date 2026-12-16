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

The pinned tinygrad requires a real QCOM GPU to compile the standard driving,
driver monitoring and warp models. The archive retains the stock ONNX files,
optional Chestnut pickles and the SCons model targets. During an approved
offroad install, prepare AGNOS 20.8 first, then run
`scons --minimal openpilot/selfdrive/modeld/models` from `/data/openpilot` in
the AGNOS build environment with GPU access before launching. The `prebuilt`
marker causes the device to skip the normal startup build. Main's current
prebuilt expects AGNOS 20.6, so moving from it also requires an OS update.

Promotion needs a separate approved 1.0 channel such as
`rivpilot-1.0-staging`, an immutable install tree with compiled models,
exact-source CI and receipt verification, and an owner-gated publish and
rollback procedure. Validate native dependencies, both Panda signatures and
offroad startup on the target AGNOS before driving. This build targets the
internal SPI Panda. The existing external xnor upgrade kit needs compatible
firmware of its own.
