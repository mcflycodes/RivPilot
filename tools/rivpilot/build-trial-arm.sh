#!/usr/bin/env bash
# Build a RivPilot 1.0 comma four package, an unnumbered trial or a numbered dev, rc or release build, the way sunnypilot
# builds its prebuilt branches: in the AGNOS system image this commit pins, on a free GitHub ARM runner. Artifact only:
# nothing is pushed or published here. RIVPILOT_RELEASE_KIND, RIVPILOT_BUILD_NUMBER and RIVPILOT_STAGE_NUMBER name the
# build. docs/RIVPILOT_1_0_TRIAL.md describes what it checks and what it packages, docs/RELEASING.md how a build is released.
set -euo pipefail

# the model manager model the first drive uses, as sunnypilot's v27 catalog lists it; the device downloads it itself
CATALOG=https://raw.githubusercontent.com/sunnypilot/sunnypilot-models/refs/heads/gh-pages/docs/driving_models_v27.json
MANAGER_BUNDLE=CHEDDAR
MANAGER_FILE=driving_ch_driving_november_05_2026_tinygrad.pkl
MANAGER_SHA256=24fa1b3e67b64a1531d564aeca672969e4fcb8c120866325ff6eb71a31bb7f20
TINYMESA='tinymesa==25.2.7.2 --hash=sha256:778104a1372229778eed33c271249484733837fdfe662b43c228fef2a5ce1fa3'
HOST_CPU=CPU:LLVM:arm64,cortex-a75,fp-armv8,sha2,lse,neon,crc,aes
# downloads and every redirect they follow stay on HTTPS
HTTPS_ONLY=(--proto '=https' --proto-redir '=https')

if [[ ${1:-} == in-container ]]; then
  set +u
  source /etc/profile
  set -u
  test "$(uname -m)" = aarch64
  test -f /AGNOS
  cd /data/openpilot
  AGNOS_VERSION=""
  source ./launch_env.sh
  test "$(< /VERSION)" = "$AGNOS_VERSION"
  echo "Building on AGNOS $AGNOS_VERSION"
  git config --global --add safe.directory '*'

  # sunnypilot's build environment is the image's own venv, the one the device runs: its prebuilt binaries carry
  # RUNPATHs into /usr/local/venv. Only the mock's tinymesa is added, through the image's pip shim.
  unset RELEASE CERT VIRTUAL_ENV
  export PATH="/usr/local/venv/bin:$PATH"
  test "$(command -v python3)" = /usr/local/venv/bin/python3
  pip install -q --require-hashes --no-deps --only-binary :all: -r /dev/stdin <<< "$TINYMESA"
  export PYTHONPATH="/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/opendbc_repo:/data/openpilot/rednose_repo:/data/openpilot/teleoprtc_repo:/data/openpilot/tinygrad_repo"

  # sunnypilot's prebuilt compiles on tinygrad's a630 mock: scons passes commands only PATH, TMPDIR and PYTHONPATH.
  # Unlike sunnypilot's prebuilt, which downloads its compiled networks, this compiles all six model files.
  sed -i "s/'DEV=QCOM /'DEV=MOCK+QCOM HCQ_RUNTIME_DEV=$HOST_CPU /" openpilot/selfdrive/modeld/SConscript
  grep -q "'DEV=MOCK+QCOM " openpilot/selfdrive/modeld/SConscript
  # sunnypilot publishes its driver-monitoring warps compiled without benchmark runs, which leave their in-band output
  # buffer as compiled; match it so all six files can be compared byte for byte.
  sed -i "s/--transform-device NPY --output/--transform-device NPY --benchmark-runs 0 --output/" openpilot/selfdrive/modeld/SConscript
  grep -q -- "--transform-device NPY --benchmark-runs 0 --output" openpilot/selfdrive/modeld/SConscript
  # msgq builds the ION vision buffers only when /dev/ion exists; the device has one, the runner does not.
  touch /dev/ion
  mkdir -p tmp
  export TMPDIR=/data/openpilot/tmp
  # Panda embeds the gitlink's short hash in its version; the tree has no Git metadata. No RELEASE: debug-signed.
  GIT_DIR=/panda-git GIT_WORK_TREE=/data/openpilot/panda scons -j"$(nproc)" --minimal
  grep -aq '/dev/ion' openpilot/system/camerad/camerad

  # tinygrad's examples package first: another submodule also has a top-level examples package
  PYTHONPATH="/data/openpilot/tinygrad_repo:$PYTHONPATH" DEV=MOCK+QCOM HCQ_RUNTIME_DEV=$HOST_CPU python3 tools/rivpilot/check-qcom-models.py "/data/manager/$MANAGER_FILE"

  # sunnypilot's strip, keeping the parked-acceptance fixtures and the verification report.
  find . -type f \( -name '*.a' -o -name '*.o' -o -name '*.os' -o -name '*.pyc' -o -name 'moc_*' \) -delete
  find . -depth -type d -name __pycache__ -exec rm -rf {} +
  find . -type d -name '*.egg-info' -prune -exec rm -r -- {} +
  find . \( -name SConstruct -o -name SConscript \) -delete
  rm -rf .sconsign.dblite tools/release/ release/ tmp/
  rm -f openpilot/selfdrive/modeld/models/*.onnx* openpilot/sunnypilot/modeld*/models/*.onnx*
  find openpilot/third_party/ \( -name '*x86*' -o -name '*Darwin*' \) -prune -exec rm -r {} +
  rm -rf tinygrad_repo/test
  touch prebuilt
  exit
fi

test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
# the build's names and, for a numbered build, its release notes: checked before the long build
PYTHONPATH="$PWD" python3 tools/rivpilot/release_notes.py validate-inputs
root="$RUNNER_TEMP/rivpilot-trial"
tree="$root/data/openpilot"
mkdir -p "$tree" "$root/output" "$root/data/manager" "$root/data/media/0/github"
df -h /

./lfs.py pull --exclude=''
tools/release/release_files.py | xargs -0 cp -pR --parents -t "$tree" --

# The model manager model: the catalog must still list the pinned file, which is checked again after download.
entry=$(curl -fsSL "${HTTPS_ONLY[@]}" --retry 5 -- "$CATALOG" | jq -ec --arg name "$MANAGER_BUNDLE" '.bundles[] | select(.short_name == $name) | .models[0].artifact')
test "$(jq -r .file_name <<< "$entry")" = "$MANAGER_FILE"
test "$(jq -r .download_uri.sha256 <<< "$entry")" = "$MANAGER_SHA256"
curl -fsSL "${HTTPS_ONLY[@]}" --retry 5 -o "$root/data/manager/$MANAGER_FILE" -- "$(jq -r .download_uri.url <<< "$entry")"
printf '%s  %s\n' "$MANAGER_SHA256" "$root/data/manager/$MANAGER_FILE" | sha256sum --check

# Import the AGNOS system image this commit pins, checking both hashes from the device updater's manifest.
read -r url sparse_hash raw_hash < <(jq -er '.[] | select(.name == "system") | "\(.url) \(.hash) \(.hash_raw)"' openpilot/common/hardware/comma/agnos.json)
curl -fsSL "${HTTPS_ONLY[@]}" --retry 5 -- "$url" | xz -dc -T0 > "$root/system.sparse.img"
printf '%s  %s\n' "$sparse_hash" "$root/system.sparse.img" | sha256sum --check
sudo apt-get -qq update
sudo apt-get -qq install -y --no-install-recommends android-sdk-libsparse-utils
simg2img "$root/system.sparse.img" "$root/system.img"
rm "$root/system.sparse.img"
printf '%s  %s\n' "$raw_hash" "$root/system.img" | sha256sum --check
sudo mkdir -p "$root/agnos"
sudo mount -o loop,ro "$root/system.img" "$root/agnos"
# resolv.conf is a symlink into /run: docker writes its own
sudo tar --numeric-owner -C "$root/agnos" --exclude=./etc/resolv.conf -cf - . | docker import - rivpilot-trial:agnos
sudo umount "$root/agnos"
rm "$root/system.img"
df -h /

# AGNOS mounts these at boot; its uv and pip shims remount / and resize /tmp, so the build runs privileged.
panda_git=$(git -C panda rev-parse --absolute-git-dir)
docker run --rm --privileged -e CI=true -e HOME=/data/media/0/github \
  --tmpfs /tmp:rw,exec,nosuid,nodev,size=150m,nr_inodes=1m,mode=1777 --tmpfs /var:rw,exec,nosuid,nodev,size=128m,mode=755 \
  --tmpfs /home:rw,exec,nosuid,nodev,size=100m,mode=755 --tmpfs /root:rw,exec,nosuid,nodev,size=2g,mode=700 \
  -v "$root/data:/data" -v "$PWD:/src" -v "$panda_git:/panda-git:ro" \
  rivpilot-trial:agnos bash /src/tools/rivpilot/build-trial-arm.sh in-container

# Confirm the shipped services resolve their libraries in the untouched AGNOS image.
docker run --rm -v "$tree:/data/openpilot:ro" rivpilot-trial:agnos bash -euo pipefail -c '
  cd /data/openpilot
  for binary in openpilot/system/camerad/camerad openpilot/selfdrive/pandad/pandad \
    openpilot/system/loggerd/{loggerd,encoderd,bootlog} \
    openpilot/selfdrive/controls/lib/longitudinal_mpc_lib/acados_ocp_solver_pyx.so; do
    echo "Checking dynamic dependencies of $binary"
    dependencies=$(ldd "$binary")
    printf "%s\n" "$dependencies"
    if grep -q "not found" <<< "$dependencies"; then
      exit 1
    fi
  done
'
docker image rm rivpilot-trial:agnos
sudo chown -Rh "$(id -u):$(id -g)" "$root/data"

size_mb=$(du -sm "$tree" | cut -f1)
echo "release tree: ${size_mb} MB"
test "$size_mb" -le 600

PYTHONPATH="$PWD" python3 tools/rivpilot/trial_manifest.py create "$tree" "$root/output/receipt.json" --comparison "$root/output"
PYTHONPATH="$PWD" python3 tools/rivpilot/trial_manifest.py verify "$tree" "$root/output/receipt.json"
cp "$tree/qcom-model-verification.json" "$root/output/"
names=$(PYTHONPATH="$PWD" python3 -B tools/rivpilot/release_assets.py "$(<"$tree/RIVPILOT_BUILD")")
read -r archive checksum <<< "$names"
tar -C "$tree" -czf "$root/output/$archive" .
(
  cd "$root/output"
  test "$(stat -c %s "$archive")" -le "$((1536 * 1024 * 1024))"
  sha256sum "$archive" > "$checksum"
  du -h "$archive"
)
# Round trip: unpack the archive as a user would, with the entry checks, and verify the unpacked tree.
PYTHONPATH="$PWD" python3 tools/rivpilot/trial_manifest.py extract "$root/output/$archive" "$root/roundtrip"
PYTHONPATH="$PWD" python3 tools/rivpilot/trial_manifest.py verify "$root/roundtrip" "$root/output/receipt.json"
# The recorded permission bits also survive plain tar under a normal umask.
(umask 022 && mkdir "$root/roundtrip-tar" && tar -xzf "$root/output/$archive" -C "$root/roundtrip-tar")
PYTHONPATH="$PWD" python3 tools/rivpilot/trial_manifest.py verify "$root/roundtrip-tar" "$root/output/receipt.json"
