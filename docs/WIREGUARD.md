# Set up WireGuard on RivPilot

WireGuard is optional and off by default. RivPilot ships the official userspace
programs at `/data/openpilot/third_party/wireguard/wireguard-go` and
`/data/openpilot/third_party/wireguard/wg`. A stock install creates no WireGuard
interfaces or traffic. It ships no tunnel configuration, keys, endpoints, or
startup service. You can leave it off without changing anything.

## Keep your files outside the RivPilot checkout

Use `/data/wireguard/` or another directory under `/data` outside
`/data/openpilot`. Set the directory mode to `0700` and the mode of your keys
and tunnel config to `0600`. Keep a secure off-device backup of your config,
keys, startup script, and unit file.

| Location | What happens during updates |
| --- | --- |
| `/data/wireguard/` | Normal Git updates, RivPilot tree replacements, and AGNOS image updates preserve this separate data partition. Factory reset erases it. |
| `/data/openpilot/` | Updates replace the checkout and can remove untracked files or revert changes. Editing tracked files can also trip install integrity checks. |
| `/etc/systemd/system/` | Normal RivPilot updates preserve custom unit files. An AGNOS image update, including one delivered during a Git OTA update, replaces the root filesystem and can remove them. |

Keep your own startup code in `/data/wireguard/`. Leave `launch_env.sh`,
`launch_chffrplus.sh`, and `/data/continue.sh` alone.

## Configure and test manually

Choose where your script gets its binaries. Referencing the installed tree gives
you each release's bundled version when you restart the tunnel. Copies in
`/data/wireguard/` survive a rollback to a release without the binaries. With
local copies, you choose when to update them. The template below uses local
copies of both executables.

`wireguard-go` uses the userspace TUN device at `/dev/net/tun` without a
WireGuard kernel module. Its kernel-support banner is informational. It
self-daemonizes by default and stays in the foreground with `-f`.

Pass a WireGuard-only config to `wg setconf`. Plain `wg` does not process
`wg-quick` fields such as `Address`, `DNS`, and `MTU`. Set interface addresses
and routes with `ip addr` and `ip route`, and apply DNS or MTU settings separately
if needed. `AllowedIPs` selects a peer for outgoing traffic and validates that
peer's incoming source addresses. It does not add OS routes. The hostname in
`Endpoint` is resolved when you apply the config. If it changes, use your own
refresh mechanism to apply the updated endpoint.

Replace every angle-bracket placeholder before using this config template.

```ini
[Interface]
PrivateKey = <YOUR_PRIVATE_KEY>

[Peer]
PublicKey = <PEER_PUBLIC_KEY>
Endpoint = <PEER_HOST_OR_IP>:<PORT>
AllowedIPs = <PEER_ALLOWED_IPS>
```

While parked and offroad, adapt this Bash template and run it manually as root.
Choose an unused interface name and replace the config filename and address
placeholders. Adjust the routes for your setup. The commented route is an
example for a peer subnet that needs an explicit route.

```bash
#!/bin/bash
set -euo pipefail
cd /data/wireguard
ifname='<IFNAME>'
config='./<CONFIG_FILE>'

install -d -m 0700 -o root -g root /var/run/wireguard
./wireguard-go -f "$ifname" &
tunnel_pid=$!
trap 'kill "$tunnel_pid" 2>/dev/null || true' EXIT
trap 'exit 0' INT TERM

for attempt in {1..10}; do
  [[ -S "/var/run/wireguard/$ifname.sock" ]] && break
  kill -0 "$tunnel_pid"
  sleep 1
done
test -S "/var/run/wireguard/$ifname.sock"
./wg setconf "$ifname" "$config"
ip addr add '<YOUR_TUNNEL_IPV4_CIDR>' dev "$ifname"
ip link set dev "$ifname" up
# ip route replace '<YOUR_PEER_ROUTE_CIDR>' dev "$ifname"
wait "$tunnel_pid"
```

This template gives the control socket directory a root-only mode of `0700`.
When the daemon creates a missing directory itself, it requests `0755` subject
to umask, and it creates the socket with umask `077`. Use root or `sudo` to
operate root-owned sockets with `wg`.

From a second shell, send test traffic through the tunnel. A new tunnel has no
handshake until traffic is sent. Check it as root with `/data/wireguard/wg show '<IFNAME>'`.
Optional `PersistentKeepalive` can keep a NAT mapping open for a peer behind NAT. Stop the script with
Ctrl+C and verify the interface goes away. Complete this start and stop test
before setting up any startup service.

## Choose whether to start at boot

If you want a service, save its master copy in `/data/wireguard/`. Use an
absolute path to your executable startup script for `<YOUR_RUN_SCRIPT>`. The
script above waits for the foreground client, which suits `Type=simple`.
A setup that deliberately self-daemonizes needs a matching service type and
process tracking.

```ini
[Unit]
Description=Owner-managed WireGuard tunnel
After=network.target
RequiresMountsFor=/data

[Service]
Type=simple
ExecStart=<YOUR_RUN_SCRIPT>
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=multi-user.target
```

While parked and offroad, briefly remount the root filesystem writable with
`mount -o remount,rw /`. Copy the unit to
`/etc/systemd/system/<UNIT_NAME>.service` with mode `0644`. Copy the file
instead of symlinking it into `/data`, which can mount later. If you want
boot startup, run `systemctl daemon-reload` and
`systemctl enable '<UNIT_NAME>.service'` while the root filesystem is still
writable. A manual service can be started with `systemctl start` after reload.
Return the filesystem to read-only with `mount -o remount,ro /` and confirm
`ro` in the output of `findmnt -no OPTIONS /`.

Keep the unit independent of `comma.service`. Avoid `PartOf`, `BindsTo`, and
`Requires` relationships to it so RivPilot can stop its own service during
updates. Avoid openpilot process names such as `manager` or `updated` in custom
script names and arguments because upgrade checks look for those processes.
RivPilot never enables a custom unit. To undo your choice, disable it while
the root filesystem is writable, stop the unit, and restore read-only mode.

AGNOS service memory limits still apply. Check the effective limit with
`systemctl show '<UNIT_NAME>.service' -p MemoryMax -p EffectiveMemoryMax`.
Where AGNOS applies a default cap of about 128 MiB, an idle `wireguard-go`
process typically uses about 5 MiB of resident memory.

## After an upgrade or rollback

1. Check that the unit file still exists and that `systemctl is-enabled` and
   `systemctl is-active` match your choices. If an AGNOS update removed it,
   restore the master copy from `/data` using the parked, writable-then-read-only
   procedure above. Re-enable boot startup only if you still want it.
2. If you reference the installed binaries, `Restart=on-failure` can retry
   during a brief checkout replacement. Once the update is complete, restart
   the tunnel while parked if you want it to use the newly bundled binaries.
   Check the handshake and routes again.
3. A rollback to a release that predates WireGuard removes the installed tree
   copies. Use your saved copies under `/data` if you want to keep using the
   tunnel, or leave the service off.

Never run `build-wireguard.sh` on the device. RivPilot delivers its reviewed
executables with releases.
