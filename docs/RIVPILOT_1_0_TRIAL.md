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

Use the packaged compiled models for the trial. The build verifies all six
against comma's SHA-256-pinned pickles without loading them for the byte
comparison. The allowed differences are the host CPU target, derived
per-kernel keys and the initial warp output buffer. The build also requires
exact driving outputs against the official pickle for both fixed inputs.
The manifest records published-model checks separately from CPU parity.
A change to the ONNX, tinygrad, model loader, flags or camera geometry
requires rebuilding the affected pickles and reviewing the pinned
reference and acceptance fixtures.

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
script verifies the six packaged models and both fixture sets, requires
the real KGSL interface, and lowers and compiles the loaded JIT as modeld
does. It aborts if offroad state changes. The gating scene uses smooth
synthetic road and cabin images, neutral chroma, cold-start recurrent
state, and representative traffic and action inputs. The seeded random
fixture is a separate diagnostic because uncorrelated pixels and states
can amplify FP16 differences. Neither uses recorded drive data.

For the gates, the reference is the official 1.0 model's mock output for
the two networks and the CPU result for the deterministic warps. Float
outputs use `rtol=0.06` and `atol=0.08`, an initial smoke-test bound
carried over from the CPU calibration. The absolute floor covers small
values, where relative error is unstable. The relative term scales with
output magnitude. Integer model outputs must match exactly, and warps
permit one intensity level for rounding. These thresholds screen for
GPU execution and gross output changes. They do not establish onroad
accuracy and still need confirmation on real hardware.

The script reports the maximum error and mismatch count for every array.
It warms each stage three times, takes 40 synchronized scene samples
and checks the sum of stage p95s against 50 ms for each camera. Exit 0
means all scene and timing checks passed. Exit 1 means a required check
failed. Live camera IPC, sustained thermals, and onroad behavior still
require separate validation.

## AGNOS 20.8 and rollback

Build 11 pins 20.6 and this trial pins 20.8. The
[20.8 manifest](../openpilot/common/hardware/comma/agnos.json)
lists seven A/B partitions. The compressed blobs totaled 496,770,072 bytes
(about 497 MB) from comma's `commadist.azureedge.net/agnosupdate/` CDN.
The updater skips partitions that already verify in the target slot.

### First launch and recovery

With a normal managed Git update,
[updated.py](../openpilot/system/updated/updated.py) stages the OS before
finalizing the new tree. For a manual install or rollback,
[launch_chffrplus.sh](../launch_chffrplus.sh) compares `/VERSION` against
the tree's AGNOS pin before starting manager. It marks the current slot
successful, then runs `agnos.py --verify`. If the inactive slot verifies,
that command activates it and the launcher reboots. Otherwise, the
[updater UI](../openpilot/system/ui/mici_updater.py) waits for a person to
tap **next** on **update required**, connect to a network if needed, and
tap **download & install**. It runs `agnos.py --swap` and reboots on
success. Manager cannot start while the updater is on screen.

[agnos.py](../openpilot/common/hardware/comma/agnos.py) marks the target
unbootable before flashing and leaves the old slot active until verified
activation. A lost connection allows up to ten download attempts per
partition, with a ten-second delay after a request error. Exhaustion
leads to **update failed**, and the old OS remains bootable. After power
loss during flashing, retry from the old OS. Completed partitions that
still verify are skipped. An interrupted partition restarts from its
beginning.

SSH is an independent AGNOS systemd service. The
[SSH param watcher](https://github.com/commaai/agnos-builder/blob/65b6cbf5e23514a2fed1c1ee79687364fda1e150/userspace/root/usr/lib/systemd/system/ssh-param-watcher.service)
calls [set_ssh.sh](https://github.com/commaai/agnos-builder/blob/65b6cbf5e23514a2fed1c1ee79687364fda1e150/userspace/root/usr/comma/set_ssh.sh)
using the persistent `SshEnabled` param. The launcher and updater do
not stop SSH, so a previously enabled SSH service with working network
and keys can remain available while the screen is up. The screen does
not enable SSH for a device that previously had it disabled.

### Stage over SSH before changing trees

With the truck parked, the current tree offroad, and SSH already working,
unpack the verified trial into a separate directory such as
`/data/rivpilot-1.0-trial`. Back up the existing tree and params. Set
`DisableUpdates=1` and restart the old app service if its updater was
already running. Build 11 also checks that param at updater startup.
With its managed updater disabled, run the new tree's bare AGNOS CLI:

```sh
trial=/data/rivpilot-1.0-trial
sudo /usr/local/venv/bin/python "$trial/openpilot/common/hardware/comma/agnos.py" \
  "$trial/openpilot/common/hardware/comma/agnos.json"
```

Omit both flags here. The bare CLI flashes the inactive slot and exits
without selecting it or rebooting. Wait for **AGNOS ready on slot** and a
successful exit before proceeding. Stop the app with
`sudo systemctl stop comma.service`. Put the verified trial at the path
the current launcher uses and set `DisableUpdates=1` in the persistent
params. Run `sudo systemctl start comma.service`. The normal launcher
then uses `--verify` to select the staged slot
and reboot without the screen. Use the same sequence with the backed-up
Build 11 script and 20.6 manifest before a planned rollback. Neither
`--verify` nor `--swap` is a read-only pre-check. Both can select a slot
and clear markers.

### 20.6 rollback and image archive

The upgrade leaves the former 20.6 slot intact, but `swap()` clears the
system marker in the slot it activates. A normal 20.6 installation already
cleared that marker when it activated the slot. Build 11 checks that
marker, so its return from 20.8 will re-download and reflash the
**480,200,820-byte compressed 20.6 system image** even though the old
slot's data is still present. Other partitions can be skipped if they
pass their full hash checks. A normal rollback needs network access and
comma's CDN to continue serving 20.6. The Build 11 launcher checks
version inequality and will attempt the 20.6 update before starting
manager. Plan to roll back the OS and the tree together.
[Build 11 launcher](https://github.com/mcflycodes/RivPilot/blob/3f591df906f6e31812b453d65c4fd6da3e1a4ea0/launch_chffrplus.sh)

Before switching, on the running 20.6 system read its current system
marker without writing or selecting a slot. A zeroed marker confirms
the rollback will require a system download. The offset is the Build 11
manifest's system size, and the expected ASCII value is its `hash_raw`.

```sh
sudo /usr/local/venv/bin/python - <<'PYTHON'
import json
import subprocess

slot = subprocess.check_output(['abctl', '--boot_slot'], text=True).strip()
if slot not in ('_a', '_b'):
  raise SystemExit(f'Unexpected boot slot {slot!r}')
with open('/data/openpilot/openpilot/common/hardware/comma/agnos.json') as manifest:
  system = next(p for p in json.load(manifest) if p['name'] == 'system')
with open(f'/dev/disk/by-partlabel/system{slot}', 'rb') as partition:
  partition.seek(system['size'])
  marker = partition.read(64)
print('slot', slot, 'expected', system['hash_raw'], 'actual', repr(marker))
PYTHON
```

On a workstation, archive the original
[Build 11 20.6 manifest](https://github.com/mcflycodes/RivPilot/blob/3f591df906f6e31812b453d65c4fd6da3e1a4ea0/openpilot/common/hardware/comma/agnos.json)
and all seven compressed files at the URLs it pins. From an empty archive
directory containing that manifest as `agnos-20.6.json`, run:

```sh
set -euo pipefail
jq -r '.[] | [.url, .hash] | @tsv' agnos-20.6.json > images.tsv
while IFS=$'\t' read -r url hash; do
  file=${url##*/}
  curl --fail --location --retry 5 -o "$file" "$url"
  actual=$(xz -dc -- "$file" | sha256sum)
  test "${actual%% *}" = "$hash"
done < images.tsv
sha256sum agnos-20.6.json ./*.img.xz > SHA256SUMS
```

`hash` covers the decompressed representation, including the sparse
format for system. `hash_raw` covers the bytes written to the partition
and is checked by the flasher. Verify the archived compressed files
with `sha256sum -c SHA256SUMS` before reuse. The CLI accepts a separate
manifest path so no installed files need editing. A `file://` URL will
fail because the downloader uses Requests. Serve the archived files
from a trusted HTTP(S) endpoint reachable by the device and set only the
`url` fields in a separate copy of the manifest to that endpoint.
Use the copy with the bare CLI to stage the slot. The unchanged launch
manifest can then verify and select that slot using the original hashes.

Both versions call `Params.clearAll` when manager starts. That routine
removes keys absent from the version's registry, along with keys flagged
for clearing. Back up the contents behind `/data/params/d` with the
pre-switch tree before starting 1.0. Restore the matching backup while
manager is stopped during rollback, before launching Build 11. See the
[1.0 manager](../openpilot/system/manager/manager.py) and
[Build 11 clearAll implementation](https://github.com/mcflycodes/RivPilot/blob/3f591df906f6e31812b453d65c4fd6da3e1a4ea0/openpilot/common/params.cc).

## Running without Git metadata

Set `DisableUpdates=1` before first manager start and preserve it during the
trial. [updated.py](../openpilot/system/updated/updated.py) exits before
opening the overlay or invoking Git. The launcher only inspects Git for an
existing `.overlay_init` marker, which the package omits. The `prebuilt`
marker skips the source build. Neither marker disables the AGNOS version
check. Software and firmware updates for this artifact are manual.

[version.py](../openpilot/common/version.py) reads `build.json` before
consulting Git. Manager uses it to set the displayed version, commit,
origin and channel. `rivpilot-1.0-trial` is neither a release nor a
tested channel. Alpha longitudinal remains available when detected
CarParams report support. The startup warning and Chestnut branch alert
logic still read the Git branch directly. They receive an empty string
and continue, leaving the untested-branch warning's subtitle blank and
selecting no Chestnut release-specific alerts.

Promotion needs an approved 1.0 channel such as `rivpilot-1.0-staging`,
an immutable install tree, exact-source CI and receipt verification, and
an owner-gated publish and rollback procedure. Offroad validation must
cover the internal SPI Panda and external xnor kit compatibility.
