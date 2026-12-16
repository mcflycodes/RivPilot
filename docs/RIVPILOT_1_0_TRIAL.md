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
testing. The manifest preserves `qcom_cpu_parity: false` alongside the
published-model calibration. A real comma four must still
validate GPU execution against the installed KGSL driver, live camera buffers,
timing and thermals, and onroad behavior.

### Official 1.0 comparison

`release-mici` and `release-mici-staging` both resolved to the
[published comma four tree](https://github.com/commaai/openpilot/tree/4cbaf87aa42dba546c8b9cc019bf1a6a6733d2e7/openpilot/selfdrive/modeld/models)
at `4cbaf87aa42dba546c8b9cc019bf1a6a6733d2e7`. It declares
[`8773a6b3f7a92479638e2e97829a10d067f61e27`](https://github.com/commaai/openpilot/tree/8773a6b3f7a92479638e2e97829a10d067f61e27)
as `git_src_commit` and uses tinygrad `9ae5c0bd3d41b172e156ad3298b7be17d9321afe`.
The checked `nightly`, `nightly-dev`, and `nightly-chestnut` tips
declared 0.11.3.

| Official compiled QCOM file | SHA-256 |
| --- | --- |
| `driving_tinygrad.pkl` | `66ac18c7695d13296254c0c5ae95cd0ed6b1e89519a24c6a95f9d01b1c3607c5` |
| `dmonitoring_model_tinygrad.pkl` | `4a8748d311c92b0babd2138aed65adbe360f4cfb93909067a5cc4117fa334659` |
| `driving_warp_1344x760_tinygrad.pkl` | `fa76e675c09b9792b80e3f240e825bbe95484f9fc2f9aac09f6e9b0d82ae5799` |
| `driving_warp_1928x1208_tinygrad.pkl` | `804d13bae87a698a53e5b612f8e65929ed97dfe5a7bc3e956daf61a9b740db50` |
| `dm_warp_1344x760_tinygrad.pkl` | `b279f696cd2c034a00fb8c6879034d1bdd8dfc1568c4f405a8d990084d3a40e4` |
| `dm_warp_1928x1208_tinygrad.pkl` | `162720aaa931a941b0eb5dc98801de68f9cfbf79586bbba20a1b25ac951b797b` |

The source tinygrad gitlink, SConscript, model loaders, camera geometry,
NV12 dimensions and AGNOS 20.8 manifest match. The monitoring ONNX
matches byte for byte. The driving ONNX has the same graph, all 351
initializers and model metadata. RivPilot's
`586696c9557db8523c1bf47d21e6dcb6bfd7a6076eab39e550dbaa21cf80840c`
adds an empty top-level `doc_string` to comma's
`962396e7909556af6a9c7bfb7ad6db01a8d2c8da0760379eb71efda004cb3548`.
Both target QCOM with the same stock feature flags. The
[official release script](https://github.com/commaai/openpilot/blob/8773a6b3f7a92479638e2e97829a10d067f61e27/tools/release/build_release.sh)
builds on real hardware and removes the source ONNX, while this trial
selects the mock interface and explicit Cortex-A75 host code.

The comparison uses only the pinned official driving pickle and the
public Build 11 bundled Crumbly Cheddar pickle as controls. The original
November Cheddar selected through the model manager is a separate asset
and falls outside these pinned sources. The workflow checks both control
hashes before deserializing them in a read-only build without repository
credentials or secrets in the model container. The controls stay in the
temporary build tree. The trial artifact packages the RivPilot model
outputs.

For the first approved truck install, prefer compiling the stock targets
on the parked device over treating the mock as a release compiler. The
real KGSL path matches comma's release builder and avoids relying on
unresolved emulator parity. Budget the extra time and heat for this
one-off build and run the parked acceptance check. Fixing the mock is
worthwhile for repeated CI releases once it can reproduce the official
control across representative inputs. A later change to the ONNX, tinygrad,
model loader, flags or camera geometry requires rebuilding the affected
pickles and refreshing the reference and provenance checks. Official
pickles are candidates for reuse only after reviewing exact input
compatibility and pinning their hashes to an official commit.

### Calibration on the hosted mock

With identical seeded synthetic inputs, the published 1.0 model, Build 11's
bundled Crumbly Cheddar, and the trial produced the same decoded values
for the fields below. Each exceeded tolerance at 62 of 2,580 driving
outputs versus tinygrad CPU, and 1,856 of 2,580 versus ONNX Runtime CPU.
This points to the shared QCOM precision or emulation path rather than
a difference specific to the trial build.

| Absolute difference on the fixture | tinygrad CPU | ONNX Runtime CPU |
| --- | ---: | ---: |
| Max lateral path difference through 3 seconds | 0.052 m | 0.924 m |
| First lead distance difference | 0.822 m | 6.740 m |
| Raw desired curvature difference at 20 m/s | 0.0000360 m⁻¹ | 0.000364 m⁻¹ |
| Raw desired acceleration difference | 0.00518 m/s² | 0.0755 m/s² |

These are decoded synthetic-input differences. They neither estimate
closed-loop vehicle behavior nor establish a hardware tolerance. The
ONNX Runtime path and lead differences would be significant if observed
on representative inputs.

### Parked acceptance

Before any onroad start, keep the truck parked with ignition off. With
the device on AGNOS 20.8 and the installed tree's manager reporting
offroad, run from an SSH shell in the normal device Python environment.

```sh
cd /data/openpilot
/usr/local/venv/bin/python tools/rivpilot/check-models-offroad.py \
  --manifest-sha256 SHA_FROM_VERIFIED_TRIAL_RECEIPT
```

Use the digest from the independently verified artifact receipt. The
script checks the six model and reference hashes before loading any
pickle, requires the real KGSL interface, and aborts if offroad state
changes. It compares fixed inputs against the published 1.0 driving
model's mock output and the tinygrad CPU outputs for monitoring and
warps. It uses `rtol=0.06` and `atol=0.08` for floats, exact integer model outputs,
and at most one pixel level for warps. It warms each stage three times,
takes 40 synchronized samples, and checks the sum of the stage p95s
for each camera against the 50 ms frame budget. Exit 0 means all
comparisons and timing checks passed. Exit 1 means a check failed. This
does not exercise live camera IPC, thermal behavior under sustained
load, or onroad behavior.

If the pickles are rebuilt on the device, their hashes and the trial
manifest no longer describe those bytes. Revalidate and produce a
matching trusted manifest before running the check against that tree.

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

The upgrade writes the inactive slot, so the slot that was running
20.6 ordinarily still contains 20.6 after switching to 20.8. That slot
can be reused without a download only if it has not been overwritten and
passes Build 11's verification. A 20.6 slot previously activated by
`agnos.py` can have cleared markers even with intact partition data.
Build 11 then downloads the partitions whose verification fails.

Both versions call `Params.clearAll` when manager starts. That routine
removes keys absent from the version's registry, along with keys flagged
for clearing. Back up the contents behind `/data/params/d` with the
pre-switch tree before starting 1.0. Restore the matching backup while
manager is stopped during rollback, before launching Build 11. See the
[1.0 manager](../openpilot/system/manager/manager.py) and
[Build 11 clearAll implementation](https://github.com/mcflycodes/RivPilot/blob/3f591df906f6e31812b453d65c4fd6da3e1a4ea0/openpilot/common/params.cc).

Promotion needs an approved 1.0 channel such as `rivpilot-1.0-staging`,
an immutable install tree, exact-source CI and receipt verification, and
an owner-gated publish and rollback procedure. Offroad validation must
cover the internal SPI Panda and external xnor kit compatibility.
