#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == in-container ]]; then
  cd /data/openpilot
  test "$(uname -m)" = aarch64
  test -f /AGNOS
  AGNOS_VERSION=""
  source ./launch_env.sh
  test "$(< /VERSION)" = "$AGNOS_VERSION"
  echo "Building on AGNOS $AGNOS_VERSION"

  # Build against the device Python ABI. Preserve the runtime venv path in ELF RUNPATH.
  unset VIRTUAL_ENV RELEASE CERT
  export UV_PROJECT_ENVIRONMENT=/usr/local/venv
  export PATH="/usr/local/venv/bin:$PATH"
  export UV_NO_CACHE=1 UV_LINK_MODE=copy
  CC=clang CXX=clang++ LDSHARED="clang -shared" uv sync --frozen --extra tools --python /usr/local/venv/bin/python
  export PYTHONPATH="/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/opendbc_repo:/data/openpilot/rednose_repo:/data/openpilot/teleoprtc_repo:/data/openpilot/tinygrad_repo"

  # msgq selects ION at build time by checking the device node.
  touch /dev/ion
  # Pass the Panda Git directory for its embedded version without packaging Git metadata.
  export GIT_DIR=/panda-git GIT_WORK_TREE=/data/openpilot/panda
  git rev-parse --short=8 HEAD
  PANDA_DEBUG_BUILD=1 tools/release/build_native.sh --minimal --cache-disable -j2 \
    openpilot/common openpilot/cereal msgq_repo panda openpilot/system/loggerd \
    openpilot/system/camerad openpilot/selfdrive/pandad openpilot/selfdrive/controls/lib/longitudinal_mpc_lib \
    openpilot/selfdrive/locationd openpilot/selfdrive/ui

  tools/rivpilot/build-qcom-models.sh

  grep -aq '/dev/ion' openpilot/system/camerad/camerad
  find . -type f \( -name '*.a' -o -name '*.o' -o -name '*.os' -o -name '*.pyc' -o -name '*.elf' \) -delete
  find . -depth -type d -name __pycache__ -empty -delete
  find . -type d -name '*.egg-info' -prune -exec rm -r -- {} +
  rm -f .sconsign.dblite
  touch prebuilt
  exit
fi

test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
trial_root="${RUNNER_TEMP}/rivpilot-trial"
mkdir -p "$trial_root/tree" "$trial_root/output" "$trial_root/agnos"
df -h /

# 1.0 stores its LFS objects in the upstream Hugging Face bucket.
./lfs.py pull --exclude=''
INCLUDE_BIG_MODEL=1 tools/release/release_files.py | xargs -0 cp -pR --parents -t "$trial_root/tree" --
rm "$trial_root/tree/.lfsconfig"

# Verify both hashes from the same manifest used by the device updater.
manifest=openpilot/common/hardware/comma/agnos.json
url=$(jq -er '.[] | select(.name == "system") | .url' "$manifest")
sparse_hash=$(jq -er '.[] | select(.name == "system") | .hash' "$manifest")
raw_hash=$(jq -er '.[] | select(.name == "system") | .hash_raw' "$manifest")
curl --fail --silent --show-error --location --retry 5 --remove-on-error "$url" -o "$trial_root/system.img.xz"
xz -d "$trial_root/system.img.xz"
printf '%s  %s\n' "$sparse_hash" "$trial_root/system.img" | sha256sum --check
if ! /usr/bin/python3 -c 'import requests'; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq python3-requests
fi
/usr/bin/python3 - "$trial_root/system.img" "$trial_root/system.raw.img" <<'PYTHON'
import runpy
import sys

unsparsify = runpy.run_path('openpilot/common/hardware/comma/agnos.py')['unsparsify']

with open(sys.argv[1], 'rb') as sparse, open(sys.argv[2], 'wb') as raw:
  for chunk in unsparsify(sparse):
    raw.write(chunk)
PYTHON
rm "$trial_root/system.img"
printf '%s  %s\n' "$raw_hash" "$trial_root/system.raw.img" | sha256sum --check
sudo mount -o loop,ro "$trial_root/system.raw.img" "$trial_root/agnos"
trap 'sudo umount "$trial_root/agnos"' EXIT
sudo tar --numeric-owner -C "$trial_root/agnos" -cf - . | docker import - rivpilot-trial:agnos
sudo umount "$trial_root/agnos"
trap - EXIT
rm "$trial_root/system.raw.img"
df -h /

panda_git=$(git -C panda rev-parse --absolute-git-dir)
docker run --rm -e CI --mount "type=bind,src=$trial_root/tree,dst=/data/openpilot" \
  --mount "type=bind,src=$panda_git,dst=/panda-git,readonly" \
  rivpilot-trial:agnos bash /data/openpilot/tools/rivpilot/build-trial-arm.sh in-container
# Confirm the shipped services resolve their libraries using the untouched AGNOS image.
docker run --rm --mount "type=bind,src=$trial_root/tree,dst=/data/openpilot,readonly" \
  rivpilot-trial:agnos bash -euo pipefail -c '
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
sudo chown -Rh "$(id -u):$(id -g)" "$trial_root/tree"
python3 tools/rivpilot/trial_manifest.py create "$trial_root/tree" "$trial_root/output/receipt.json"
tar -C "$trial_root/tree" -czf "$trial_root/output/prebuilt.tar.gz" .
(
  cd "$trial_root/output"
  test "$(stat -c %s prebuilt.tar.gz)" -le "$((1536 * 1024 * 1024))"
  sha256sum prebuilt.tar.gz > prebuilt.tar.gz.sha256
  du -h prebuilt.tar.gz
)
