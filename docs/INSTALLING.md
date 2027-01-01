# Installing RivPilot 1.0 on comma four

Install RivPilot 1.0 with comma's built-in installer. Use `mcflycodes/release`
to get the official `release` Git branch and built-in updates.

## Before you start

- Use a **comma four** on **AGNOS `20.8-sunnypilot.1`**.
- Check that your **Gen 1 Rivian R1T or R1S** has a
  [supported harness](RIVIAN_HARNESSES.md).
- Park and go offroad, with stable power and Wi-Fi ready.
- If you're replacing an existing setup, back up your custom files and scripts
  off-device and note your settings. The installer replaces the openpilot
  software folder.

See the [Warnings](../README.md#warnings) before you start. If you're already
running RivPilot from `release`, you can update it in **Settings → Software**.

## Install on the device

1. On the setup screen, use **slide to install custom software**.
2. Read the prompt and tap **next**, connect to Wi-Fi, and tap **choose software**.
3. In **custom software URL...**, enter `mcflycodes/release` or
   [https://installer.comma.ai/mcflycodes/release](https://installer.comma.ai/mcflycodes/release),
   then confirm.
4. Let the device download, install, and finish its first boot. Keep it parked,
   powered, and connected to Wi-Fi throughout.

Both URL forms install a prebuilt Git checkout of `release`. The installer
fetches the submodules as part of setup, so the device can run the prebuilt
software after it boots. Automatic updates are enabled by default.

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

Build 19 targets **AGNOS `20.8-sunnypilot.1`**. Follow the supported OS upgrade
path for your current setup first so the device is on the required version.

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

For branch changes, use **Target Branch** where available. For a fresh install,
use the steps above when the setup screen is available. If you reach
**factory reset** through **Settings → Software → uninstall RivPilot**, choose
**cancel** to keep your settings, SSH keys, custom files, and saved drives.
Confirming **reset & erase** wipes that data.
