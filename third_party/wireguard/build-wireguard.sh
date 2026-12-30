#!/bin/bash
# MAINTAINER-ONLY Linux script for local use or the manual bump workflow.
# Never run on openpilot devices, at boot, in CI builds, or in release packaging.
# Requires curl, tar, sha256sum, make, go, and a static ARM64 cross C compiler.
# CC_ARM64 defaults to 'zig cc -target aarch64-linux-musl'.
# Run from outside the checkout or set OUT_DIR to a directory outside it.
# OUT_DIR defaults to dist in the current working directory.
set -euo pipefail

GO_WG_TAG="${GO_WG_TAG:-0.0.20250522}"
GO_WG_SHA256="${GO_WG_SHA256:-70d0448d289a691978920f615c687864c3d7b0379d6f974e4f3590487dff35f7}"
GO_WG_COMMIT="${GO_WG_COMMIT:-f333402bd9cbe0f3eeb02507bd14e23d7d639280}"
TOOLS_TAG="${TOOLS_TAG:-v1.0.20260223}"
TOOLS_SHA256="${TOOLS_SHA256:-859f8af03702db5e5c43f8ece77f5ebef40a2f4627c3e03997a031d4940ea9bc}"
TOOLS_COMMIT="${TOOLS_COMMIT:-49ce333da02056ae7b22ee2aeb6afe8aaed79b19}"
CC_ARM64="${CC_ARM64:-zig cc -target aarch64-linux-musl}"

if [[ ! "$GO_WG_TAG" =~ ^0\.0\.[0-9]{8}$ || ! "$TOOLS_TAG" =~ ^v1\.0\.[0-9]{8}$ ||
      ! "$GO_WG_SHA256" =~ ^[a-f0-9]{64}$ || ! "$TOOLS_SHA256" =~ ^[a-f0-9]{64}$ ||
      ! "$GO_WG_COMMIT" =~ ^[a-f0-9]{40}$ || ! "$TOOLS_COMMIT" =~ ^[a-f0-9]{40}$ ]]; then
  echo "Supply valid WireGuard release tags, archive hashes, and source commits." >&2
  exit 1
fi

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

go_version="$(GOTOOLCHAIN=local go version)"
read -r _ _ go_version _ <<< "$go_version"
compiler="${CC_ARM64%% *}"
if [[ "${compiler##*/}" == zig ]]; then
  compiler_version="Zig $("$compiler" version) with bundled static musl libc"
else
  compiler_version="$("$compiler" --version)"
  compiler_version="${compiler_version%%$'\n'*}"
fi

go_archive="$WORK/wg-go.tar.gz"
go_src="$WORK/wireguard-go-${GO_WG_TAG}"
go_url="https://codeload.github.com/WireGuard/wireguard-go/tar.gz/refs/tags/${GO_WG_TAG}"
curl -fsSL "$go_url" -o "$go_archive"
printf '%s  %s\n' "$GO_WG_SHA256" "$go_archive" | sha256sum -c -
tar -xzf "$go_archive" -C "$WORK"
test -d "$go_src"
(
  cd "$go_src"
  HOME="$WORK" TMPDIR="$WORK/tmp" GOPATH="$WORK/gopath" GOMODCACHE="$WORK/gopath/pkg/mod" GOCACHE="$WORK/gocache" \
    GOTOOLCHAIN=local CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -buildvcs=false -ldflags="-s -w -buildid=" -o "$WORK/dist/wireguard-go" .
)

tools_archive="$WORK/wg-tools.tar.gz"
tools_src="$WORK/wireguard-tools-${TOOLS_TAG#v}"
tools_url="https://codeload.github.com/WireGuard/wireguard-tools/tar.gz/refs/tags/${TOOLS_TAG}"
curl -fsSL "$tools_url" -o "$tools_archive"
printf '%s  %s\n' "$TOOLS_SHA256" "$tools_archive" | sha256sum -c -
tar -xzf "$tools_archive" -C "$WORK"
test -d "$tools_src/src"
(
  cd "$tools_src/src"
  make clean
  CC="$CC_ARM64" HOME="$WORK" TMPDIR="$WORK/tmp" make RUNSTATEDIR=/var/run LDFLAGS="-static -s" wg
)

install -m 0755 -- "$tools_src/src/wg" "$WORK/dist/wg"
cd "$WORK/dist"
sha256sum wireguard-go wg > SHA256SUMS
{
  read -r go_digest _
  read -r wg_digest _
} < SHA256SUMS

cat > BUILD-INFO.txt <<EOF
wireguard-go
  Source tag: $GO_WG_TAG
  Source commit: $GO_WG_COMMIT
  Source archive URL: $go_url
  Source archive sha256: $GO_WG_SHA256
  Build toolchain: Go ${go_version#go}
  Build command: CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -buildvcs=false -ldflags="-s -w -buildid="
  Binary: stripped, statically linked, little-endian AArch64 ELF64 executable ($(wc -c < wireguard-go) bytes)
  Binary sha256: $go_digest

wg (wireguard-tools)
  Source tag: $TOOLS_TAG
  Source commit: $TOOLS_COMMIT
  Source archive URL: $tools_url
  Source archive sha256: $TOOLS_SHA256
  Build toolchain: $compiler_version
  Build command: CC="$CC_ARM64" make RUNSTATEDIR=/var/run LDFLAGS="-static -s" wg
  UAPI socket directory: /var/run/wireguard
  Binary: stripped, statically linked, little-endian AArch64 ELF64 executable ($(wc -c < wg) bytes)
  Binary sha256: $wg_digest

The wireguard-go main module appears as (devel) in go version -m because the build
used the tag source archive with -buildvcs=false.

Verify from the repository root: cd third_party/wireguard && sha256sum -c SHA256SUMS
EOF

mkdir -p -- "$OUT/licenses"
install -m 0755 -T -- wireguard-go "$OUT/wireguard-go"
install -m 0755 -T -- wg "$OUT/wg"
install -m 0644 -T -- SHA256SUMS "$OUT/SHA256SUMS"
install -m 0644 -T -- BUILD-INFO.txt "$OUT/BUILD-INFO.txt"
install -m 0644 -T -- "$go_src/LICENSE" "$OUT/licenses/LICENSE.wireguard-go-MIT.txt"
install -m 0644 -T -- "$tools_src/COPYING" "$OUT/licenses/COPYING.wireguard-tools-GPLv2.txt"
printf 'Built a WireGuard bundle in %s. Verify static AArch64 ELF files and hashes before copying them.\n' "$OUT"
