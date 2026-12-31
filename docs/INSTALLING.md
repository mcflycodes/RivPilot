# Installing RivPilot 1.0 on comma four

Use this guide on a **comma four** in a supported **Gen 1 Rivian R1T or R1S** (primarily 2022–2024). See the [Rivian harness guide](RIVIAN_HARNESSES.md) for the hardware options. The prebuilt releases target comma four. If you have a comma 3 or 3X, check for a release that explicitly supports it.

- **Choose the `release` branch** for built-in updates. It tracks official releases. The `dev` channel also receives development builds and release candidates.
- **Choose the release archive** for a manual install of a specific official release. The archive has no Git history, so future updates are manual too.

Both procedures are manual SSH installs for **Build 17 and later**. Use a published official build and its assets from [GitHub Releases](https://github.com/mcflycodes/RivPilot/releases). Build 17 is the archive example. For a branch install, select the official release currently on `release`. Builds 15 and 16 used older version metadata and are outside this procedure.

## Before you start

- **Highly recommended harness:** use the [XNOR Extreme Dev Kit](https://xnor.shop/products/r1s-r1t-gen1-extreme-dev-kit) for full compatibility with this build. It combines the angle steering and longitudinal control hardware that Rivian stalk engagement and RivPilot speed control need in one box, with the car harness, fuse tap and OBD-C extension cable included. XNOR sells it as a development and research kit, so read the product page for its intended use, then see XNOR's [Rivian guide](https://wiki.xnor.shop/docs/rivian) for fitting and the [hardware table](../README.md#steering-and-speed-control-setups-detected-automatically) to compare setups.

1. Park, turn off the ignition, and keep the vehicle offroad throughout. Keep the comma powered through its normal vehicle connection and keep the vehicle awake with enough charge for the install and first boot. Save any drive recordings you want to keep.
2. Connect the comma to Wi-Fi. In **Settings → Developer**, turn on **enable SSH** and use **ssh keys** to add your GitHub public keys. From a Linux computer with your SSH key set up, connect using `ssh comma@<comma-ip>`, replacing the placeholder with the device's address. Run device blocks in Bash on the comma and Linux blocks on your computer. Option B requires Git, curl, rsync and Python 3.12 or later on the computer. Run each block on its own and stop if any check fails.
3. These steps require an existing installation at `/data/openpilot` with a launcher, `build.json` and the same AGNOS version, so it can serve as your rollback tree. The procedure backs up the full settings directory and keeps the previous software tree and its verification record on the device. Record both printed paths for rollback. You can also pull copies to a private folder on your Linux computer with `rsync -a` over SSH. For the settings backup, use a destination directory you own with permissions `0700`. Keep settings backups private and out of public uploads.
4. This procedure covers **same-AGNOS installs only**. RivPilot 1.0 expects AGNOS `20.8-sunnypilot.1` in the Build 17 example. The swap checks the actual `/VERSION` against the selected build's `launch_env.sh` pin. If they differ, stop and use a supported OS update flow for your current installation before trying again. This guide does not cover OS transitions. A launcher with a mismatched OS can start an AGNOS update on its own. This procedure does not manage that update. See the [maintainer release guide](RELEASING.md) for release packaging.
5. On first boot, [Panda startup](../openpilot/selfdrive/pandad/pandad.py) checks the supported internal Panda over SPI. If it cannot start with the bundled firmware, the firmware differs, or the unit is stuck in the bootloader, startup can recover and reflash it. Leave power on until startup completes. The external Rivian longitudinal kit is separate and its firmware is owner-managed. Wait for the home screen and resolve any persistent hardware or startup alerts before driving.

## Set up the verification commands

Run this block on the comma. It saves an owner-only helper at `/data/rivpilot-install.sh` so it survives reboot and works in a fresh SSH session. For Option B, also run it on your Linux computer, uncommenting the line that saves the helper in your home directory. You can repeat setup to refresh the RivPilot helper. If the path belongs to another file, choose an unused filename and set `RP_HELPERS` to that absolute path in each session.

Use the defaults on comma four. When testing locally, `RP_DATA_ROOT` overrides `/data`, `RP_PARAMS_DIR` overrides its `params/d`, and `RP_AGNOS_FILE` overrides `/VERSION`. The device uses `sudo systemctl`, `pgrep` and `sudo reboot`. Their test overrides are `RP_SYSTEMCTL`, `RP_PGREP` and `RP_REBOOT`. Git and release downloads default to public GitHub and can be overridden with `RP_REPO_URL` and `RP_RELEASE_BASE_URL`. The verifier uses `python3` or the device's `/usr/local/venv/bin/python` (`RP_VERIFY_PYTHON`). The post-boot check uses the device Python (`RP_PYTHON`).

```bash
(
set -euo pipefail
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
# On your Linux computer, uncomment the next line.
# RP_HELPERS="$HOME/rivpilot-install.sh"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
umask 077
if [[ -e "$helper" || -L "$helper" ]]; then
  [[ -f "$helper" && ! -L "$helper" && -O "$helper" ]] &&
    IFS= read -r first_line < "$helper" &&
    [[ "$first_line" == '# RivPilot installation helper' ]] ||
    { printf 'STOP: Choose an unused filename for RP_HELPERS.\n' >&2; exit 1; }
fi
temp=$(mktemp "$helper.XXXXXX")
trap 'rm -f -- "$temp"' EXIT
cat > "$temp" <<'BASH'
# RivPilot installation helper
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
RP_PARAMS_DIR="${RP_PARAMS_DIR:-$RP_DATA_ROOT/params/d}"
RP_AGNOS_FILE="${RP_AGNOS_FILE:-/VERSION}"
RP_REPO_URL="${RP_REPO_URL:-https://github.com/mcflycodes/RivPilot.git}"
RP_RELEASE_BASE_URL="${RP_RELEASE_BASE_URL:-https://github.com/mcflycodes/RivPilot/releases/download}"
RP_PGREP="${RP_PGREP:-pgrep}"
RP_PYTHON="${RP_PYTHON:-/usr/local/venv/bin/python}"
RP_VERIFY_PYTHON="${RP_VERIFY_PYTHON:-$(command -v python3 || command -v /usr/local/venv/bin/python)}"
read -r -a RP_CTL <<< "${RP_SYSTEMCTL:-sudo systemctl}"
read -r -a RP_RESTART <<< "${RP_REBOOT:-sudo reboot}"
RP_BRANCH=release
RP_LIVE="$RP_DATA_ROOT/openpilot"
RP_STAGING="$RP_DATA_ROOT/safe_staging"
RP_STATE="$RP_DATA_ROOT/.rivpilot-install"

rp_die() { printf 'STOP: %s\n' "$*" >&2; exit 1; }
rp_fresh() { [[ ! -e "$1" && ! -L "$1" ]] || rp_die "Already exists: $1"; }

rp_offroad() {
  [[ -f "$RP_PARAMS_DIR/IsOffroad" ]] &&
    [[ "$(cat -- "$RP_PARAMS_DIR/IsOffroad")" == 1 ]] ||
    rp_die "Park and turn off the ignition. IsOffroad must read 1."
}

rp_release() {
  RELEASE_TAG="${RELEASE_TAG:-rivpilot-1.0-build-17}"
  EXPECTED_VERSION="${EXPECTED_VERSION:-RivPilot 1.0 Build 17}"
  BUILD_STAMP="${BUILD_STAMP:-b17}"
  [[ "$RELEASE_TAG" =~ ^rivpilot-1\.0-build-([1-9][0-9]*)$ ]] ||
    rp_die "Use a published official release tag."
  [[ "$EXPECTED_VERSION" == "RivPilot 1.0 Build ${BASH_REMATCH[1]}" ]] ||
    rp_die "Set the expected version to match the release tag."
  [[ "$BUILD_STAMP" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] || rp_die "Invalid staging label."
  case "$RELEASE_TAG" in
    rivpilot-1.0-build-17|rivpilot-1.0-build-18) RP_ARCHIVE=prebuilt.tar.gz ;;
    *) RP_ARCHIVE="$RELEASE_TAG.tar.gz" ;;
  esac
  STAGE_DIR="$RP_DATA_ROOT/rp-stage-$BUILD_STAMP"
  RELEASE_DIR="$RP_DATA_ROOT/rp-release-$BUILD_STAMP"
}

rp_tag_sha() {
  local ref="refs/tags/$RELEASE_TAG" sha
  sha=$(git ls-remote --exit-code "$RP_REPO_URL" "$ref" "$ref^{}" |
    awk -v ref="$ref" '$2 == ref {tag=$1} $2 == ref "^{}" {peeled=$1}
                      END {print (peeled != "" ? peeled : tag)}') ||
    rp_die "Could not resolve the release tag."
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || rp_die "Invalid release source commit."
  printf '%s\n' "$sha"
}

rp_download() {
  curl -fsSL --output "$1/$2" "$RP_RELEASE_BASE_URL/$RELEASE_TAG/$2"
}

rp_checksum_record() {
  local record pattern='^[0-9a-f]{64} [ *](.+)$'
  record=$(cat -- "$1")
  [[ $(awk 'END {print NR}' "$1") -eq 1 && "$record" =~ $pattern && "${BASH_REMATCH[1]}" == "$RP_ARCHIVE" ]] ||
    rp_die "The checksum must list exactly $RP_ARCHIVE."
}

rp_verify() {
  "$RP_VERIFY_PYTHON" -B - "$1" "$2" "$3" "$EXPECTED_VERSION" "$4" <<'PY'
import hashlib
import json
import os
import stat
import sys
from pathlib import Path, PurePosixPath

tree = Path(sys.argv[1])
receipt_path, source, version, flavor = sys.argv[2:]
manifest_path = tree / "rivpilot-manifest.json"

def require(ok, message):
    if not ok:
        raise SystemExit(message)

def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
        return result.hexdigest()

def mode(info):
    return format(stat.S_IMODE(info.st_mode), "o")

info = tree.lstat()
require(stat.S_ISDIR(info.st_mode) and mode(info) == "755", "Tree must be a real 0755 directory.")
info = manifest_path.lstat()
require(stat.S_ISREG(info.st_mode) and mode(info) == "644" and info.st_nlink == 1,
        "Manifest must be a regular 0644 file.")
raw = manifest_path.read_bytes()
receipt = json.loads(Path(receipt_path).read_text())
manifest = json.loads(raw)
require(receipt["manifest_sha256"] == hashlib.sha256(raw).hexdigest(), "Receipt manifest digest differs.")
require(manifest["format"] == 3, "Unsupported manifest format.")
require(source == receipt["source_sha"] == manifest["source_sha"], "Release source commits differ.")
require(".git" not in manifest["files"] and not any(n.startswith(".git/") for n in manifest["files"]),
        "Unexpected Git metadata in the release manifest.")

actual = {}
def walk_error(error):
    raise error

for directory, dirs, files in os.walk(tree, followlinks=False, onerror=walk_error):
    base = Path(directory)
    if base == tree and flavor in ("branch", "branch-check"):
        require(".git" in dirs and not (tree / ".git").is_symlink(), "Expected a real .git directory.")
        dirs.remove(".git")
    for leaf in dirs + files:
        path = base / leaf
        if path == manifest_path:
            continue
        name = path.relative_to(tree).as_posix()
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            actual[name] = {"type": "symlink", "target": os.readlink(path)}
        elif stat.S_ISDIR(info.st_mode):
            actual[name] = {"type": "dir", "mode": mode(info)}
        elif stat.S_ISREG(info.st_mode):
            actual[name] = {"type": "file", "mode": mode(info), "sha256": digest(path)}
        else:
            raise SystemExit(f"Unsupported tree entry: {name}")

expected = manifest["files"]
for name, entry in actual.items():
    require(expected.get(name) == entry, f"Unexpected or changed tree entry: {name}")
missing = expected.keys() - actual.keys()
for name in sorted(missing):
    path = PurePosixPath(name)
    require(flavor == "branch" and expected[name] == {"type": "dir", "mode": "755"}
            and not path.is_absolute() and path.as_posix() == name and ".." not in path.parts
            and bool(path.parts) and (len(path.parts) == 1
                 or expected.get(path.parent.as_posix(), {}).get("type") == "dir"),
            f"Missing tree entry: {name}")

require(actual.get("prebuilt", {}).get("type") == "file", "Regular prebuilt marker required.")
require(actual.get("launch_chffrplus.sh", {}).get("mode") == "755", "Executable launcher required.")
for name in ("build.json", "git_src_commit", "launch_env.sh"):
    require(actual.get(name, {}).get("type") == "file", f"Regular release file required: {name}")
build = json.loads((tree / "build.json").read_text())["openpilot"]
require(build["version"] == version, "Unexpected release version.")
require((tree / "git_src_commit").read_text().rstrip("\n") == source == build["git_commit"],
        "Tree source commit differs from the release tag.")
# Git omits empty directories. Restore only directories pinned by the verified manifest.
for name in sorted(missing):
    path = tree / name
    path.mkdir(mode=0o755)
    require(mode(path.lstat()) == "755", f"Wrong mode after creating {name}")
print(f"Verified {len(expected)} manifest entries for {version}.")
PY
}

rp_tree_version() {
  [[ -f "$1/launch_chffrplus.sh" && -f "$1/build.json" ]] ||
    rp_die "Rollback requires a launcher and build.json in $1."
  "$RP_VERIFY_PYTHON" -B -c '
import json
import sys
from pathlib import Path

version = json.loads(Path(sys.argv[1]).read_text())["openpilot"]["version"]
if not isinstance(version, str) or not version.strip():
    raise SystemExit("Rollback tree is missing a version.")
print(version)
' "$1/build.json"
}

rp_agnos() {
  local target installed
  target=$(sed -nE 's/^[[:space:]]*export AGNOS_VERSION="([^"]+)"[[:space:]]*$/\1/p' "$1/launch_env.sh")
  installed=$(cat -- "$RP_AGNOS_FILE")
  [[ -n "$target" && "$installed" == "$target" ]] ||
    rp_die "AGNOS mismatch. This device has '$installed'; the selected tree requires '$target'. Use an OS updater first."
  printf 'AGNOS matches: %s\n' "$installed"
}

rp_size() { du -sk -- "$1" | cut -f1; }

rp_disk() {
  local available settings minimum
  available=$(df -Pk -- "$RP_DATA_ROOT" | awk 'NR == 2 {print $4}')
  settings=$(rp_size "$RP_PARAMS_DIR/.")
  minimum=$(( $1 * $2 + settings + 1024 * 1024 ))
  [[ "$available" =~ ^[0-9]+$ ]] && (( available >= minimum )) ||
    rp_die "Need $minimum KiB free on $RP_DATA_ROOT; have ${available:-unknown}."
  printf 'Free space: %s KiB; required: %s KiB\n' "$available" "$minimum"
}

rp_service_inactive() {
  local state
  state=$("${RP_CTL[@]}" is-active comma.service || :)
  [[ "$state" == inactive || "$state" == failed ]]
}

rp_processes_gone() {
  local status
  if "$RP_PGREP" -f '[o]penpilot[.]system[.]updated[.]updated|[m]anager[.]py' >/dev/null; then
    return 1
  else
    status=$?
  fi
  [[ "$status" == 1 ]] || rp_die "Could not check for running RivPilot processes."
}

rp_require_stopped() {
  rp_offroad
  rp_service_inactive || rp_die "comma.service is still running."
  rp_processes_gone || rp_die "A manager or updater process is still running."
}

rp_stop() {
  local attempt
  rp_offroad
  [[ $("${RP_CTL[@]}" show --property=LoadState --value comma.service) == loaded ]] ||
    rp_die "The comma.service unit is missing."
  "${RP_CTL[@]}" stop comma.service
  for ((attempt = 0; attempt < 30; attempt++)); do
    if rp_service_inactive && rp_processes_gone; then
      rp_offroad
      return
    fi
    sleep 1
  done
  rp_service_inactive || rp_die "comma.service did not stop."
  rp_die "A manager or updater process did not exit."
}

rp_same_fs() {
  local root_dev path
  root_dev=$(stat -c %d -- "$RP_DATA_ROOT")
  for path in "$@"; do
    [[ -d "$path" && ! -L "$path" && "$(stat -c %d -- "$path")" == "$root_dev" ]] ||
      rp_die "Expected a real directory on the data filesystem: $path"
  done
}

rp_mounts_clear() {
  local path mounts
  mounts=$(findmnt -rn -o TARGET)
  for path in "$@"; do
    if awk -v path="$path" '$0 == path || index($0, path "/") == 1 {found=1} END {exit !found}' <<< "$mounts"; then
      rp_die "A mount is still present on or under $path."
    fi
  done
}

rp_hold_overlay() {
  local merged="$RP_STAGING/merged" hold="$RP_DATA_ROOT/rp-updater-$1"
  rp_require_stopped
  if [[ -e "$RP_STAGING" || -L "$RP_STAGING" ]]; then
    rp_same_fs "$RP_STAGING"
    rp_fresh "$hold"
    if mountpoint -q -- "$merged"; then
      [[ $(findmnt -n -o FSTYPE --mountpoint "$merged") == overlay ]] ||
        rp_die "Unexpected mount type at $merged."
      sudo umount -- "$merged" || rp_die "Could not unmount the updater overlay at $merged."
    fi
    rp_mounts_clear "$RP_STAGING"
    sudo mv -T -- "$RP_STAGING" "$hold"
    printf 'Previous updater staging kept at %s\n' "$hold"
  fi
}

rp_swap() {
  local source=$1 saved=$2
  rp_same_fs "$source" "$RP_LIVE"
  rp_fresh "$saved"
  rp_mounts_clear "$source" "$RP_LIVE"
  rp_require_stopped
  mv -T -- "$RP_LIVE" "$saved"
  if ! mv -T -- "$source" "$RP_LIVE"; then
    mv -T -- "$saved" "$RP_LIVE" || rp_die "Could not restore $saved to $RP_LIVE. Keep the service stopped."
    rp_die "Tree move failed. The original tree is back in place."
  fi
}

rp_state_dir() {
  if [[ ! -e "$RP_STATE" && ! -L "$RP_STATE" ]]; then
    mkdir -m 700 -- "$RP_STATE"
  fi
  [[ -d "$RP_STATE" && ! -L "$RP_STATE" && -O "$RP_STATE" &&
     $(stat -c %a -- "$RP_STATE") == 700 ]] || rp_die "Unsafe state directory: $RP_STATE."
}

rp_write_state() (
  umask 077
  local name=$1 temp key
  shift
  rp_state_dir
  temp=$(mktemp "$RP_STATE/.state.XXXXXX")
  trap 'rm -f -- "$temp"' EXIT
  for key in "$@"; do
    printf '%s=%q\n' "$key" "${!key}"
  done > "$temp"
  mv -fT -- "$temp" "$RP_STATE/$name"
)

rp_read_state() {
  local name=$1 key file
  shift
  rp_state_dir
  file="$RP_STATE/$name"
  [[ -f "$file" && ! -L "$file" && -O "$file" &&
     $(stat -c %a -- "$file") == 600 ]] || rp_die "Missing or unsafe state: $name. Run the preceding step first."
  for key in "$@"; do
    unset "$key"
  done
  source "$file"
  for key in "$@"; do
    [[ -v "$key" && -n "${!key}" ]] || rp_die "Incomplete state: $name ($key)."
  done
}

rp_fingerprint() {
  tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --format=gnu -cf - -C "$1" . |
    sha256sum | cut -d ' ' -f1
}

rp_tree_branch() {
  if [[ -d "$1/.git" && ! -L "$1/.git" ]]; then
    git -C "$1" rev-parse --abbrev-ref HEAD
  else
    rp_fresh "$1/.git"
    printf 'archive\n'
  fi
}

rp_check_candidate() {
  local tree=$1 flavor=archive
  if [[ "$INSTALL_KIND" == branch ]]; then
    [[ $(rp_tree_branch "$tree") == "$RP_BRANCH" &&
       $(git -C "$tree" rev-parse HEAD) == "$BRANCH_SHA" &&
       $(git -C "$tree" remote get-url origin) == "$RP_REPO_URL" ]] ||
      rp_die "The clone differs from the current release branch. Start fresh or use the exact release archive."
    flavor=branch-check
    if [[ "${2:-}" == create-empty-dirs ]]; then
      flavor=branch
    fi
  fi
  rp_verify "$tree" "$RELEASE_DIR/receipt.json" "$SOURCE_SHA" "$flavor" ||
    rp_die "Files do not match this release. For a branch install, select the promoted release or use the exact archive."
  rp_agnos "$tree"
}

rp_pending() {
  rp_read_state pending OPERATION OPERATION_ID EXPECTED_VERSION EXPECTED_GIT_BRANCH \
    INSTALL_KIND RELEASE_DIR SOURCE_SHA BRANCH_SHA ROLLBACK_FINGERPRINT
  [[ "$OPERATION" == "$1" ]] || rp_die "The pending operation is $OPERATION. Use its verification or reboot block."
}

rp_verify_pending() {
  local candidate_fingerprint
  rp_require_stopped
  rp_state_dir
  rm -f -- "$RP_STATE/verified"
  rp_pending "$1"
  cd "$RP_DATA_ROOT"
  rp_mounts_clear "$RP_LIVE"
  candidate_fingerprint=$(rp_fingerprint "$RP_LIVE")
  if [[ "$OPERATION" == install ]]; then
    rp_check_candidate "$RP_LIVE"
  else
    [[ "$candidate_fingerprint" == "$ROLLBACK_FINGERPRINT" ]] ||
      rp_die "Restored tree differs from the full-tree fingerprint taken before installation."
    printf 'Restored tree matches the saved rollback fingerprint.\n'
    rp_agnos "$RP_LIVE"
  fi
  [[ $(rp_tree_version "$RP_LIVE") == "$EXPECTED_VERSION" &&
     $(rp_tree_branch "$RP_LIVE") == "$EXPECTED_GIT_BRANCH" ]] ||
    rp_die "Tree version or Git branch differs from the pending operation."
  rp_require_stopped
  VERIFIED_FINGERPRINT=$candidate_fingerprint
  VERIFIED_OPERATION_ID=$OPERATION_ID
  rp_write_state verified VERIFIED_FINGERPRINT VERIFIED_OPERATION_ID EXPECTED_VERSION EXPECTED_GIT_BRANCH
  printf 'Verified before reboot.\nEXPECTED_VERSION=%q\nEXPECTED_GIT_BRANCH=%q\n' \
    "$EXPECTED_VERSION" "$EXPECTED_GIT_BRANCH"
}

rp_reboot_verified() {
  local pending_version pending_branch fingerprint
  rp_require_stopped
  rp_pending "$1"
  pending_version=$EXPECTED_VERSION
  pending_branch=$EXPECTED_GIT_BRANCH
  rp_read_state verified VERIFIED_FINGERPRINT VERIFIED_OPERATION_ID EXPECTED_VERSION EXPECTED_GIT_BRANCH
  [[ "$VERIFIED_OPERATION_ID" == "$OPERATION_ID" && "$EXPECTED_VERSION" == "$pending_version" &&
     "$EXPECTED_GIT_BRANCH" == "$pending_branch" ]] || rp_die "Verification is for a different operation."
  cd "$RP_DATA_ROOT"
  rp_mounts_clear "$RP_LIVE"
  fingerprint=$(rp_fingerprint "$RP_LIVE")
  [[ "$fingerprint" == "$VERIFIED_FINGERPRINT" ]] || rp_die "The tree changed after verification. Verify it again."
  rp_agnos "$RP_LIVE"
  rp_require_stopped
  mv -fT -- "$RP_STATE/verified" "$RP_STATE/boot"
  sync
  "${RP_RESTART[@]}"
}

BASH
chmod 700 -- "$temp"
mv -fT -- "$temp" "$helper"
)
```

## Option A — Stage the release branch on the comma

Use this option for future built-in updates. In this and the swap block, set `RELEASE_TAG` and `EXPECTED_VERSION` to the published official build currently on `release`. Set `BUILD_STAMP` to a fresh short label if you have already used `b17`. The tag names the source commit used to build the release. The release branch has its own commit containing the packaged files. The receipt and manifest link those files to the tagged source.

This step downloads a shallow clone with the packaged dependencies already included. A first disk check budgets three copies of the larger of the current tree or 1 GiB, one settings backup, and 1 GiB of margin. The swap step measures the staged tree again.

```bash
(
set -euo pipefail
umask 022
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
# Select the published release and a fresh staging label.
RELEASE_TAG="${RELEASE_TAG:-rivpilot-1.0-build-17}"
EXPECTED_VERSION="${EXPECTED_VERSION:-RivPilot 1.0 Build 17}"
BUILD_STAMP="${BUILD_STAMP:-b17}"
rp_release
rp_offroad
rp_fresh "$STAGE_DIR"
rp_fresh "$RELEASE_DIR"
rp_tree_version "$RP_LIVE" >/dev/null
current_kib=$(rp_size "$RP_LIVE")
(( current_kib >= 1024 * 1024 )) || current_kib=$((1024 * 1024))
rp_disk "$current_kib" 3
git clone --depth 1 --branch "$RP_BRANCH" "$RP_REPO_URL" "$STAGE_DIR"
)
```

Continue at [verify the staged tree](#verify-the-staged-tree).

## Option B — Download, verify and stage the release archive

### On your Linux computer

Use a new download folder. Set `RELEASE_TAG` and `EXPECTED_VERSION` to the chosen official release. The checksum verifies the archive bytes. The receipt ties its manifest to the source tag. Extraction uses the matching source checkout's archive tool to reject unsafe archive entries before writing files. The second verification checks the extracted contents and works independently of the build-stamp checks in the source tool. These downloads use public GitHub URLs.

```bash
(
set -euo pipefail
umask 022
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
RP_HELPERS="${RP_HELPERS:-$HOME/rivpilot-install.sh}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
RELEASE_TAG="${RELEASE_TAG:-rivpilot-1.0-build-17}"
EXPECTED_VERSION="${EXPECTED_VERSION:-RivPilot 1.0 Build 17}"
rp_release
download="${RP_DOWNLOAD_DIR:-$HOME/rivpilot-download-$RELEASE_TAG}"
rp_fresh "$download"
mkdir -- "$download"
source_sha=$(rp_tag_sha)
for asset in "$RP_ARCHIVE" "$RP_ARCHIVE.sha256" receipt.json; do
  rp_download "$download" "$asset"
done
rp_checksum_record "$download/$RP_ARCHIVE.sha256"
(cd "$download" && sha256sum --strict -c "$RP_ARCHIVE.sha256")
GIT_LFS_SKIP_SMUDGE=1 git -c filter.lfs.process= -c filter.lfs.required=false \
  clone --depth 1 --branch "$RELEASE_TAG" "$RP_REPO_URL" "$download/tools-src"
[[ $(git -C "$download/tools-src" rev-parse HEAD) == "$source_sha" ]] || rp_die "Source checkout differs from the tag."
PYTHONPATH="$download/tools-src" "$RP_VERIFY_PYTHON" -B \
  "$download/tools-src/tools/rivpilot/trial_manifest.py" extract "$download/$RP_ARCHIVE" "$download/prebuilt-tree"
rp_verify "$download/prebuilt-tree" "$download/receipt.json" "$source_sha" archive
printf 'Copy this payload size (KiB) into the next block: %s\n' "$(rp_size "$download/prebuilt-tree")"
)
```

### On the comma

Option B needs `rsync` on both systems. Replace `0` with the payload size printed above. Use a fresh `BUILD_STAMP` if `b17` already exists, and carry the same label through the transfer and swap. This creates an empty destination and checks for space for the staged payload, two working copies, settings and 1 GiB of margin.

```bash
(
set -euo pipefail
umask 022
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
BUILD_STAMP="${BUILD_STAMP:-b17}"
RP_PAYLOAD_KIB="${RP_PAYLOAD_KIB:-0}"
rp_release
rp_offroad
command -v rsync >/dev/null || rp_die "Option B needs rsync on the device."
[[ "$RP_PAYLOAD_KIB" =~ ^[1-9][0-9]{0,8}$ ]] || rp_die "Enter the payload size printed on the computer."
rp_fresh "$STAGE_DIR"
rp_fresh "$RELEASE_DIR"
rp_tree_version "$RP_LIVE" >/dev/null
rp_disk "$RP_PAYLOAD_KIB" 3
mkdir -- "$STAGE_DIR"
)
```

### Transfer from your Linux computer

Replace `<comma-ip>` with your comma's address. Use the release tag and staging label you selected above. Keep the trailing slash after `prebuilt-tree/`. The copy preserves modes and symlinks. If it fails, use a fresh staging label and repeat the device staging and transfer steps.

```bash
(
set -euo pipefail
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
RP_HELPERS="${RP_HELPERS:-$HOME/rivpilot-install.sh}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
# Select the published release and a fresh staging label.
RELEASE_TAG="${RELEASE_TAG:-rivpilot-1.0-build-17}"
EXPECTED_VERSION="${EXPECTED_VERSION:-RivPilot 1.0 Build 17}"
BUILD_STAMP="${BUILD_STAMP:-b17}"
COMMA_IP="${COMMA_IP:-<comma-ip>}"
rp_release
[[ "$COMMA_IP" != '<comma-ip>' ]] || rp_die "Enter your comma's address."
download="${RP_DOWNLOAD_DIR:-$HOME/rivpilot-download-$RELEASE_TAG}"
test -d "$download/prebuilt-tree"
rsync -a -e ssh -- "$download/prebuilt-tree/" "comma@$COMMA_IP:$STAGE_DIR/"
)
```

## Verify the staged tree

Run this on the parked comma. Set the release tag, expected version and staging label you used above. Set `INSTALL_KIND=archive` for Option B. The script fetches the release receipt and archive checksum from GitHub. For a branch install it checks the clone against the current branch tip and uses the receipt to bind the packaged files to the exact source release. If promotion has moved on or is still pending, pick the promoted release or use the exact release archive. For either method, the manifest checks the staged file hashes, modes and symlinks. This step saves the verified selection under `/data/.rivpilot-install`. It does not stop the service or move the live tree.

```bash
(
set -euo pipefail
umask 022
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
# Select the published release and a fresh staging label.
RELEASE_TAG="${RELEASE_TAG:-rivpilot-1.0-build-17}"
EXPECTED_VERSION="${EXPECTED_VERSION:-RivPilot 1.0 Build 17}"
BUILD_STAMP="${BUILD_STAMP:-b17}"
# Use branch for Option A or archive for Option B.
INSTALL_KIND="${INSTALL_KIND:-branch}"
rp_offroad
rp_state_dir
rm -f -- "$RP_STATE/staged"
rp_release
case "$INSTALL_KIND" in branch|archive) ;; *) rp_die "INSTALL_KIND must be branch or archive." ;; esac
cd "$RP_DATA_ROOT"
rp_same_fs "$RP_LIVE" "$STAGE_DIR"
rp_mounts_clear "$RP_LIVE" "$STAGE_DIR"
rp_fresh "$RELEASE_DIR"
mkdir -- "$RELEASE_DIR"
SOURCE_SHA=$(rp_tag_sha)
rp_download "$RELEASE_DIR" receipt.json
rp_download "$RELEASE_DIR" "$RP_ARCHIVE.sha256"
rp_checksum_record "$RELEASE_DIR/$RP_ARCHIVE.sha256"
BRANCH_SHA=archive
EXPECTED_GIT_BRANCH=archive
if [[ "$INSTALL_KIND" == branch ]]; then
  BRANCH_SHA=$(git ls-remote --exit-code "$RP_REPO_URL" "refs/heads/$RP_BRANCH" | cut -f1)
  [[ "$BRANCH_SHA" =~ ^[0-9a-f]{40}$ ]] || rp_die "Cannot resolve the release branch tip."
  EXPECTED_GIT_BRANCH=$RP_BRANCH
fi
rp_check_candidate "$STAGE_DIR" create-empty-dirs
rp_tree_version "$RP_LIVE" >/dev/null
rp_agnos "$RP_LIVE"
rp_disk "$(rp_size "$STAGE_DIR")" 2
rp_write_state staged STAGE_DIR RELEASE_DIR SOURCE_SHA INSTALL_KIND BRANCH_SHA EXPECTED_VERSION EXPECTED_GIT_BRANCH
)
```

## Stop, back up and swap

Run this on the parked comma. It rechecks the staged files before stopping the service. Stop if the service or any manager or updater process remains running. The settings backup is private. Record the printed `ROLLBACK_DIR` and `PARAM_BACKUP_DIR` assignments and keep the saved verification record on the comma.

[The updater](../openpilot/system/updated/updated.py) stages OTA in `/data/safe_staging`. The overlay mounts at `safe_staging/merged` with `openpilot` as its lower directory. After stopping the service, the block unmounts that overlay if present and moves the updater directory aside. This prevents a stale `finalized/.overlay_consistent` update from replacing a tree that still carries an old `.overlay_init` marker. A failed unmount stops the procedure.

Both moves use same-filesystem renames. The previous tree goes to the rollback directory first, then the verified staging tree moves into place. Leave RivPilot stopped until verification and the separate reboot block succeed.

```bash
(
set -euo pipefail
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
rp_read_state staged STAGE_DIR RELEASE_DIR SOURCE_SHA INSTALL_KIND BRANCH_SHA EXPECTED_VERSION EXPECTED_GIT_BRANCH
rp_offroad
cd "$RP_DATA_ROOT"
rp_same_fs "$RP_LIVE" "$STAGE_DIR"
rp_mounts_clear "$RP_LIVE" "$STAGE_DIR"
rp_check_candidate "$STAGE_DIR"
ROLLBACK_EXPECTED_VERSION=$(rp_tree_version "$RP_LIVE")
ROLLBACK_EXPECTED_GIT_BRANCH=$(rp_tree_branch "$RP_LIVE")
rp_agnos "$RP_LIVE"
rp_disk "$(rp_size "$STAGE_DIR")" 2
stamp=$(date -u +%Y%m%d%H%M%S)
ROLLBACK_DIR="$RP_DATA_ROOT/rp-rollback-$stamp"
rp_fresh "$ROLLBACK_DIR"
rp_state_dir
rp_fresh "$RP_STATE/${ROLLBACK_DIR##*/}"
rp_stop

PARAM_BACKUP_DIR=$(mktemp -d "$RP_DATA_ROOT/rp-params-backup-$stamp.XXXXXX")
settings=$(realpath -e -- "$RP_PARAMS_DIR")
test -d "$settings"
cp -a -- "$settings" "$PARAM_BACKUP_DIR/d"
ROLLBACK_FINGERPRINT=$(rp_fingerprint "$RP_LIVE")
SAVED_ROLLBACK_DIR=$ROLLBACK_DIR
SAVED_PARAM_BACKUP_DIR=$PARAM_BACKUP_DIR
rp_write_state "${ROLLBACK_DIR##*/}" SAVED_ROLLBACK_DIR SAVED_PARAM_BACKUP_DIR \
  ROLLBACK_EXPECTED_VERSION ROLLBACK_EXPECTED_GIT_BRANCH ROLLBACK_FINGERPRINT
printf 'ROLLBACK_DIR=%q\nPARAM_BACKUP_DIR=%q\nEXPECTED_VERSION=%q\nROLLBACK_EXPECTED_VERSION=%q\n' \
  "$ROLLBACK_DIR" "$PARAM_BACKUP_DIR" "$EXPECTED_VERSION" "$ROLLBACK_EXPECTED_VERSION"

OPERATION=install
OPERATION_ID="install-${PARAM_BACKUP_DIR##*/}"
rm -f -- "$RP_STATE/verified"
rp_write_state pending OPERATION OPERATION_ID EXPECTED_VERSION EXPECTED_GIT_BRANCH \
  INSTALL_KIND RELEASE_DIR SOURCE_SHA BRANCH_SHA ROLLBACK_FINGERPRINT
rp_hold_overlay "$stamp-install"
rp_swap "$STAGE_DIR" "$ROLLBACK_DIR"
printf 'Swap complete. Leave RivPilot stopped. Run the verification block next. If it fails, roll back before rebooting.\n'
)
```

If this block stops before printing "Swap complete", check whether the printed `ROLLBACK_DIR` exists. If no path was printed or it does not exist, your previous tree is still at `/data/openpilot`. Fix the reported problem and run this block again, or run `sudo reboot` while parked to return to your previous build. If the directory exists, do not reboot until you have checked which tree is at `/data/openpilot`.

## Verify the installed tree before rebooting

Run this on the comma while the service is stopped. It checks the tree in its final location and saves a private fingerprint tied to this install. The next block rechecks that fingerprint before rebooting.

```bash
(
set -euo pipefail
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
rp_verify_pending install
)
```

**If this check fails after the swap printed "Swap complete", leave the device powered and skip the reboot block.** RivPilot is still stopped. Use the recorded rollback path and run [the rollback procedure](#roll-back-while-parked) to restore your previous tree before rebooting. If the swap block stopped before printing "Swap complete", follow the pre-swap stop note above instead of running rollback.

## Reboot after install

Run this on the parked comma only after the verification block succeeds. It refuses to reboot if verification is missing, belongs to a different operation, or the tree has changed.

```bash
(
set -euo pipefail
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
rp_reboot_verified install
)
```

## Verify after reboot

Reconnect over SSH once the device finishes starting. This same block works after install or rollback. The helper and expected version come from `/data`, so you can use a fresh SSH session without setting the earlier variables again. The checks verify the running version and reported branch. Older builds report the channel from `build.json`.

```bash
(
set -euo pipefail
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
rp_read_state boot EXPECTED_VERSION EXPECTED_GIT_BRANCH VERIFIED_OPERATION_ID
[[ $("${RP_CTL[@]}" is-active comma.service) == active ]] || rp_die "comma.service is not active."
rp_offroad
cd "$RP_LIVE"
PYTHONPATH="$RP_LIVE" "$RP_PYTHON" -B - "$EXPECTED_VERSION" <<'PYBOOT'
import json
import sys
from pathlib import Path
from openpilot.common import version as version_info
from openpilot.common.params import Params

metadata = json.loads(Path("build.json").read_text())
params = Params()
expected = sys.argv[1]
version = params.get("Version")
channel = params.get("GitBranch")
expected_channel = metadata["channel"]
if hasattr(version_info, "get_display_branch"):
    expected_channel = version_info.get_display_branch(expected_channel)
if metadata["openpilot"]["version"] != expected or version != expected or channel != expected_channel:
    raise SystemExit(f"Expected {expected}; running version is {version!r}, channel is {channel!r}.")
print(f"Running {version} ({channel})")
PYBOOT
[[ $(rp_tree_branch "$RP_LIVE") == "$EXPECTED_GIT_BRANCH" ]] ||
  rp_die "Checked-out Git branch differs from the expected install."
)
```

For an archive install, pair **Settings → Sunnylink** on the comma if needed. While parked, turn on **Sunnylink → Developer → Show Advanced Controls**, then **Sunnylink → Software → Disable Updates**, and restart while parked. The comma four's native **Settings → Software** panel has update actions. The **Disable Updates** toggle is in Sunnylink. With updates enabled, the archive can run, but the updater will try Git commands and report errors. Choose the release branch if you want OTA or the toggle is unavailable.

## Update or switch an existing install

- **Channel branch.** Updates are enabled by default. If you previously disabled them, turn on **Sunnylink → Developer → Show Advanced Controls**, turn **Sunnylink → Software → Disable Updates** off and restart parked. While parked and connected to Wi-Fi, open **Settings → Software**. Use **Check for update**, then **Download update** when offered. When **Install now** appears, keep the vehicle parked and let the device restart to apply the staged update. Use **Target Branch** to stay on `release` for official builds or choose `dev` to also receive prereleases. An OTA update can also prepare an AGNOS upgrade if a future release needs one.
- **Archive.** Repeat Option B with the newer release, a fresh staging label and a new rollback backup.
- **Switch between branch and archive.** Use the destination method and the same verified tree swap. Keep the Git directory on a branch install. After switching, set **Disable Updates** for the install type as described above.

## Roll back while parked

Use the exact rollback path printed during installation. This works before the first reboot if the new tree fails verification. It also works after boot on a compatible AGNOS version. The block checks the saved tree against the full-tree fingerprint taken when the old service stopped. It keeps the replaced tree for inspection. Rolling back across AGNOS versions needs the appropriate OS recovery flow first.

Paste the printed assignments after the input comments in the block, before the lines that set defaults. The paths in the comments are examples. Leave `RESTORE_SETTINGS=0` to keep your settings. For `RESTORE_SETTINGS=1`, paste the matching `PARAM_BACKUP_DIR` assignment too. This restores the full settings snapshot while the service is stopped and keeps the current settings for recovery. Build 11 requires the full matching settings backup. See [Rivian speed limits](RIVIAN_SPEED_LIMITS.md) for why. The same-AGNOS check still applies.

```bash
(
set -euo pipefail
umask 077
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
# ROLLBACK_DIR=/data/rp-rollback-20261230120000
# RESTORE_SETTINGS=0
# PARAM_BACKUP_DIR=/data/rp-params-backup-20261230120000.ABC123
ROLLBACK_DIR="${ROLLBACK_DIR:-}"
PARAM_BACKUP_DIR="${PARAM_BACKUP_DIR:-}"
RESTORE_SETTINGS="${RESTORE_SETTINGS:-0}"
rp_offroad
cd "$RP_DATA_ROOT"
[[ "${ROLLBACK_DIR%/*}" == "$RP_DATA_ROOT" && ${ROLLBACK_DIR##*/} == rp-rollback-* ]] ||
  rp_die "Enter the exact recorded rollback path."
rp_same_fs "$RP_LIVE" "$ROLLBACK_DIR"
rp_mounts_clear "$RP_LIVE" "$ROLLBACK_DIR"
rp_read_state "${ROLLBACK_DIR##*/}" SAVED_ROLLBACK_DIR SAVED_PARAM_BACKUP_DIR \
  ROLLBACK_EXPECTED_VERSION ROLLBACK_EXPECTED_GIT_BRANCH ROLLBACK_FINGERPRINT
[[ "$ROLLBACK_DIR" == "$SAVED_ROLLBACK_DIR" ]] || rp_die "Rollback path differs from the saved record."
[[ $(rp_tree_version "$ROLLBACK_DIR") == "$ROLLBACK_EXPECTED_VERSION" &&
   $(rp_tree_branch "$ROLLBACK_DIR") == "$ROLLBACK_EXPECTED_GIT_BRANCH" &&
   $(rp_fingerprint "$ROLLBACK_DIR") == "$ROLLBACK_FINGERPRINT" ]] ||
  rp_die "Rollback tree differs from the saved version, branch or fingerprint."
rp_agnos "$ROLLBACK_DIR"
stamp=$(date -u +%Y%m%d%H%M%S)
removed="$RP_DATA_ROOT/rp-removed-$stamp"
rp_fresh "$removed"

case "$RESTORE_SETTINGS" in
  1)
    [[ "${PARAM_BACKUP_DIR%/*}" == "$RP_DATA_ROOT" && ${PARAM_BACKUP_DIR##*/} == rp-params-backup-* &&
       "$PARAM_BACKUP_DIR" == "$SAVED_PARAM_BACKUP_DIR" ]] ||
      rp_die "Enter the exact settings backup path for this rollback."
    rp_same_fs "$PARAM_BACKUP_DIR" "$PARAM_BACKUP_DIR/d"
    settings=$(realpath -e -- "$RP_PARAMS_DIR")
    [[ "${settings%/*}" == "$(realpath -e -- "${RP_PARAMS_DIR%/*}")" ]] ||
      rp_die "Settings directory points outside its parent."
    rp_same_fs "$settings"
    rp_mounts_clear "$settings"
    rp_disk "$(rp_size "$PARAM_BACKUP_DIR/d")" 1
    ;;
  0) ;;
  *) rp_die "RESTORE_SETTINGS must be 0 or 1." ;;
esac

rp_stop
if [[ "$RESTORE_SETTINGS" == 1 ]]; then
  settings_hold=$(mktemp -d "$RP_DATA_ROOT/rp-settings-removed-$stamp.XXXXXX")
  cp -a -- "$PARAM_BACKUP_DIR/d" "$settings_hold/restore"
fi
rm -f -- "$RP_STATE/verified"
rp_hold_overlay "$stamp-rollback"
rp_swap "$ROLLBACK_DIR" "$removed"
if [[ "$RESTORE_SETTINGS" == 1 ]]; then
  mv -T -- "$settings" "$settings_hold/d"
  if ! mv -T -- "$settings_hold/restore" "$settings"; then
    mv -T -- "$settings_hold/d" "$settings" || rp_die "Could not restore settings from $settings_hold/d. Keep the service stopped."
    rp_die "Settings restore failed. The previous settings are back. Keep the service stopped."
  fi
  printf 'Settings before rollback kept at %s\n' "$settings_hold"
fi

OPERATION=rollback
OPERATION_ID="rollback-${removed##*/}"
EXPECTED_VERSION=$ROLLBACK_EXPECTED_VERSION
EXPECTED_GIT_BRANCH=$ROLLBACK_EXPECTED_GIT_BRANCH
INSTALL_KIND=archive
RELEASE_DIR=rollback
SOURCE_SHA=rollback
BRANCH_SHA=rollback
rp_write_state pending OPERATION OPERATION_ID EXPECTED_VERSION EXPECTED_GIT_BRANCH \
  INSTALL_KIND RELEASE_DIR SOURCE_SHA BRANCH_SHA ROLLBACK_FINGERPRINT
printf 'Replaced tree kept at %s\nEXPECTED_VERSION=%q\nROLLBACK_EXPECTED_VERSION=%q\n' \
  "$removed" "$EXPECTED_VERSION" "$ROLLBACK_EXPECTED_VERSION"
printf 'Rollback swap complete. Leave RivPilot stopped and verify the restored tree next.\n'
)
```

### Verify the restored tree before rebooting

Run this while RivPilot is still stopped. It compares the restored tree with the recorded fingerprint and checks its version, Git state and AGNOS pin. If it fails, keep the service stopped and the device powered while you inspect the saved paths and error.

```bash
(
set -euo pipefail
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
rp_verify_pending rollback
)
```

### Reboot after rollback

This block requires verification for this exact rollback. After restart, reconnect and run [the post-boot checks](#verify-after-reboot).

```bash
(
set -euo pipefail
RP_DATA_ROOT="${RP_DATA_ROOT:-/data}"
helper="${RP_HELPERS:-$RP_DATA_ROOT/rivpilot-install.sh}"
[[ -f "$helper" && -r "$helper" && ! -L "$helper" && -O "$helper" ]] ||
  { printf 'STOP: RivPilot helper missing or unreadable at %s. Run setup again.\n' "$helper" >&2; exit 1; }
source "$helper"
rp_reboot_verified rollback
)
```

Keep the backups and their verification records until you have confirmed the replacement works. Use `du -sh` on the exact paths you recorded to check how much disk space they occupy before deciding whether to remove them.
