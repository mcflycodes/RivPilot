# WireGuard userspace binaries

RivPilot packages two static Linux AArch64 executables as regular Git blobs.
Git clones and Git-based OTA updates receive real executable files without Git LFS.
`tools/release/release_files.py` includes this directory in the prebuilt release
archive, which also supplies the `rivpilot-1.0-prebuilt` OTA branch.

Stock RivPilot creates zero WireGuard interfaces and has zero WireGuard network
side effects. The package contains no tunnel configuration, keys, endpoints,
ports, subnets, `AllowedIPs` values, `wg-quick`, kernel module, Tailscale, systemd
units, init scripts, manager hooks, boot tasks, or settings toggles. No part of
the stock build or runtime invokes these tools. On-device copies are updated
through RivPilot releases without runtime binary downloads.

## Provenance

| Binary | Upstream tag | Source commit | Binary SHA-256 | Source archive SHA-256 |
| --- | --- | --- | --- | --- |
| `wireguard-go` | [`0.0.20250522`](https://codeload.github.com/WireGuard/wireguard-go/tar.gz/refs/tags/0.0.20250522) | `f333402bd9cbe0f3eeb02507bd14e23d7d639280` | `83c61aeccd82e6fc87c7efa004ecd615d9c5342600ea02e18b8973e8c649af1f` | `70d0448d289a691978920f615c687864c3d7b0379d6f974e4f3590487dff35f7` |
| `wg` | [`v1.0.20260223`](https://codeload.github.com/WireGuard/wireguard-tools/tar.gz/refs/tags/v1.0.20260223) | `49ce333da02056ae7b22ee2aeb6afe8aaed79b19` | `80031dfdf7caa8e2bb188246ee4e4670c00362824c61c287c76e76eb60533c42` | `859f8af03702db5e5c43f8ece77f5ebef40a2f4627c3e03997a031d4940ea9bc` |

`wireguard-go` uses Go 1.27.5 with `CGO_ENABLED=0 GOOS=linux GOARCH=arm64`,
`-trimpath -buildvcs=false`, and `-ldflags="-s -w -buildid="`. Since it was built
from the tag archive with `-buildvcs=false`, `go version -m` reports `(devel)`
for the main module. See the [MIT license](licenses/LICENSE.wireguard-go-MIT.txt).

`wg` from wireguard-tools uses Zig 0.17.1 with `cc -target aarch64-linux-musl`,
`RUNSTATEDIR=/var/run`, and `LDFLAGS="-static -s"`. See the
[GPLv2 license](licenses/COPYING.wireguard-tools-GPLv2.txt). The tag links above
download the upstream sources. [BUILD-INFO.txt](BUILD-INFO.txt) records the
annotated tag objects and exact build commands.

## Custom setups

`wireguard-go` uses `/dev/net/tun` and needs no WireGuard kernel module. Its
kernel-support banner is informational. It runs as a daemon by default and
accepts `-f` for foreground operation. Its userspace control sockets are in
`/var/run/wireguard`. The daemon creates sockets with a restrictive umask
(`077`) and creates the directory with mode `0755` subject to umask when it
is missing. Custom setups can pre-create a root-owned directory with mode
`0700`. Use root or `sudo` for `wg` with root-owned sockets.

`AllowedIPs` controls WireGuard peer selection for outgoing traffic and source
validation for incoming traffic. OS routing is configured separately. DNS for
`Endpoint` is resolved when configuration is applied. `wireguard-go` does not
periodically re-resolve it, so dynamic DNS setups need their own refresh mechanism.

Keep your own configs, keys, and startup scripts under persistent `/data`
outside `/data/openpilot`, for example in `/data/wireguard/`. Normal Git OTA
updates replace the checkout and leave that data intact. Owners manage their
own systemd or other startup integration outside the repository. A full OS
image update may require reapplying root filesystem customizations.

## Maintainer updates

Update the tags and source archive SHA-256 pins in [build-wireguard.sh](build-wireguard.sh).
Run it on a Linux maintainer host with the recorded Go and Zig toolchains from
a temporary directory outside the checkout, or point `OUT_DIR` at one.
This script is for maintainer hosts only. Device startup, CI builds, and
release packaging do not use it.

Verify that both outputs are static AArch64 ELF executables and check the
generated hashes. Copy the two binaries here manually with mode `0755`,
refresh the license files from upstream if needed, and update `SHA256SUMS`
(basenames only), `BUILD-INFO.txt`, and the versions and hashes above. From
this directory, run `sha256sum -c SHA256SUMS` before opening a PR for review.
