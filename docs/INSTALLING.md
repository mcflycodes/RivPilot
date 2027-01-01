# Installing RivPilot 1.0 on comma four

Install RivPilot 1.0 with comma's built-in installer. Use `mcflycodes/release`
to get the official `release` Git branch and built-in updates.

## Before you start

- Use a **comma four**. RivPilot uses **AGNOS `20.8-sunnypilot.1`**. If your
  device is on a different version, RivPilot prompts you to install the OS update
  on first boot.
- Check that your **Gen 1 Rivian R1T or R1S** has a
  [supported harness](RIVIAN_HARNESSES.md).
- Park and go offroad, with stable power and Wi-Fi ready.
- If you're replacing an existing setup, back up anything you want to keep,
  including custom files and SSH keys, off-device and note your settings.
  See [Moving from an existing install](#moving-from-an-existing-install).

See the [Warnings](../README.md#warnings) before you start.

## Install on the device

1. On the setup screen, use **slide to install custom software**.
2. Read the prompt and tap **next**, connect to Wi-Fi, and tap **choose software**.
3. In **custom software URL...**, enter `mcflycodes/release` or
   [https://installer.comma.ai/mcflycodes/release](https://installer.comma.ai/mcflycodes/release),
   then confirm.
4. Let the device download, install, and finish its first boot. Keep it parked,
   powered, and connected to Wi-Fi throughout. If you see **update required**,
   tap **download & install**. The download is about 1 GB. Keep power and Wi-Fi
   connected until the OS update finishes and the device restarts.

Both URL forms install a prebuilt Git checkout of `release` with everything
already included, so it runs without compiling on the device. Automatic updates
are enabled by default.

## Moving from an existing install

Already on `release` or `dev`? Update or switch channels in **Settings → Software** while parked —
no reinstall or reset needed.

On the older `rivpilot-1.0-prebuilt` branch? Update normally in **Settings → Software** — don't reset.
Once you're updated to the latest build, comma four follows `release` for later updates.

For another fork, the legacy `rivpilot` branch, or a manual archive install, you need the setup screen,
which appears on a new or factory-reset device. **Factory reset erases all user content and data**,
including settings, SSH keys, custom files, and saved drives. Back up off-device first. On RivPilot,
open **Settings → Software → uninstall RivPilot** and confirm **uninstall**. Another fork's uninstall
button may have a different name. On **factory reset**, choose **reset & erase** to continue or **cancel**
if you opened it by mistake. After reboot, follow [Install on the device](#install-on-the-device).

## Verify after install

1. Open **Settings → Software**. Check that the installed software reads
   **RivPilot 1.0** with a build number and shows the **release** branch.
2. Check that **Target Branch** is set to **release** so future updates stay on
   official builds.
3. If you use Sunnylink, leave **Disable Updates** off in its **Software**
   settings to keep automatic updates enabled.

Before your first drive, see [Rivian stalk engagement](../README.md#rivian-stalk-engagement)
and the [steering and speed-control setups](../README.md#steering-and-speed-control-setups-detected-automatically)
for features supported by your harness.

## Updating and channels

Use **Settings → Software** while parked to check for and install updates.
Normal updates carry over saved settings and keep custom files on persistent
storage outside the openpilot software folder.

- **`release`** carries official builds and is recommended for everyday use.
- **`dev`** carries development builds and release candidates, as well as
  official builds.

**Target Branch** lists the channels the updater finds, limited to `release`
and `dev`. The installed branch shown in **Settings → Software** is the one
you're running. The target is where the updater looks for your next update.

## Troubleshooting and recovery

### The installer rejects the URL

If you see **No custom software found at this URL**, check that the device is
connected to Wi-Fi and re-enter `mcflycodes/release` or
[https://installer.comma.ai/mcflycodes/release](https://installer.comma.ai/mcflycodes/release).

### The device is on a different OS version

Stay on the **update required** prompt and tap **download & install**. RivPilot
runs the OS update itself at boot. Keep the device parked on stable power and Wi-Fi
until the roughly 1 GB download and install finish and it restarts.

### You need files from an older build

[GitHub Releases](https://github.com/mcflycodes/RivPilot/releases) has release notes,
archives, and checksums for recovery. Where the assets are named
`rivpilot-1.0-build-N.tar.gz` and `rivpilot-1.0-build-N.tar.gz.sha256`, you can
verify the pair with `sha256sum -c rivpilot-1.0-build-N.tar.gz.sha256` after
substituting the build number.

The archives are prebuilt snapshots without Git metadata, so they cannot update
themselves. The supported path back to official updates is to install `release`
with the on-screen installer.

### You reached factory reset

If you opened **factory reset** by mistake, choose **cancel** to keep your settings,
SSH keys, custom files, and saved drives. If you're moving to `release` and have
backed up what you need, follow [Moving from an existing install](#moving-from-an-existing-install).
