#!/bin/bash
# MAINTAINER-ONLY Linux host script. Never run on openpilot devices, at boot,
# in CI builds, or during release packaging.
# Requires curl, tar, sha256sum, make, go, and a static ARM64 cross C compiler.
# CC_ARM64 defaults to 'zig cc -target aarch64-linux-musl'.
# Run from outside the checkout or set OUT_DIR to a directory outside it.
# OUT_DIR defaults to dist in the current working directory.
set -euo pipefail

GO_WG_TAG="0.0.20250522"
GO_WG_SHA256="70d0448d289a691978920f615c687864c3d7b0379d6f974e4f3590487dff35f7"
TOOLS_TAG="v1.0.20260223"
TOOLS_SHA256="859f8af03702db5e5c43f8ece77f5ebef40a2f4627c3e03997a031d4940ea9bc"
CC_ARM64="${CC_ARM64:-zig cc -target aarch64-linux-musl}"

checkout="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
OUT="$(realpath -m -- "${OUT_DIR:-$(pwd)/dist}")"
scratch_root="$(realpath -m -- "${TMPDIR:-/tmp}")"
for directory in "$OUT" "$scratch_root"; do
  case "${directory#/}" in
    usr|usr/*|etc|etc/*)
      echo "Choose output and temporary directories outside system directories." >&2
      exit 1
      ;;
  esac
  if [[ "$directory" == "$checkout" || "$directory" == "$checkout/"* ]]; then
    echo "Choose output and temporary directories outside the RivPilot checkout." >&2
    exit 1
  fi
done

WORK="$(mktemp -d "${TMPDIR:-/tmp}/wg-build.XXXXXX")"
trap 'chmod -R u+w "$WORK" 2>/dev/null || true; rm -rf "$WORK"' EXIT
WORK="$(realpath -- "$WORK")"
mkdir -p -- "$WORK/tmp" "$WORK/gopath/pkg/mod" "$WORK/gocache" "$WORK/dist"

go_archive="$WORK/wg-go.tar.gz"
go_src="$WORK/wireguard-go-${GO_WG_TAG}"
curl -fsSL "https://codeload.github.com/WireGuard/wireguard-go/tar.gz/refs/tags/${GO_WG_TAG}" -o "$go_archive"
printf '%s  %s\n' "$GO_WG_SHA256" "$go_archive" | sha256sum -c -
tar -xzf "$go_archive" -C "$WORK"
test -d "$go_src"
(
  cd "$go_src"
  HOME="$WORK" TMPDIR="$WORK/tmp" GOPATH="$WORK/gopath" GOMODCACHE="$WORK/gopath/pkg/mod" GOCACHE="$WORK/gocache" \
    CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -buildvcs=false -ldflags="-s -w -buildid=" -o "$WORK/dist/wireguard-go" .
)

tools_archive="$WORK/wg-tools.tar.gz"
tools_src="$WORK/wireguard-tools-${TOOLS_TAG#v}/src"
curl -fsSL "https://codeload.github.com/WireGuard/wireguard-tools/tar.gz/refs/tags/${TOOLS_TAG}" -o "$tools_archive"
printf '%s  %s\n' "$TOOLS_SHA256" "$tools_archive" | sha256sum -c -
tar -xzf "$tools_archive" -C "$WORK"
test -d "$tools_src"
(
  cd "$tools_src"
  make clean
  CC="$CC_ARM64" HOME="$WORK" TMPDIR="$WORK/tmp" make RUNSTATEDIR=/var/run LDFLAGS="-static -s" wg
)

mkdir -p -- "$OUT"
install -m 0755 -- "$WORK/dist/wireguard-go" "$tools_src/wg" "$OUT/"
(
  cd "$OUT"
  sha256sum wireguard-go wg > "$WORK/SHA256SUMS"
  install -m 0644 -- "$WORK/SHA256SUMS" SHA256SUMS
)
printf 'Built wireguard-go and wg in %s. Verify static AArch64 ELF files and hashes before copying them manually.\n' "$OUT"
