# Drive archive

From the worktree root, run the sync over local Wi-Fi with Python 3.12 or later:

```sh
python3 tools/watteva/archive/sync.py
```

The archive defaults to `./archive`. Use
`--archive` to select a different local directory. Sync copies reference logs,
reference forward cameras, other logs, and then remaining cameras. The SSH
relay (`--host comma-relay`, or automatic fallback if local SSH is
unreachable at startup) copies logs only. Local Wi-Fi also accepts
`--logs-only`.

The transfer waits for offroad before each route and polls during copies. A
reported onroad state or loss of the status check interrupts the transfer.
On builds without `IsOnroad`, the manager's `IsOffroad=1` confirms offroad.
Run the same command again after an interruption to skip completed files.
Rsync keeps partial files in hidden directories and can reuse them. If the
device lacks rsync, scp retries an interrupted file from the beginning and
only publishes it after a successful copy.

Generate or refresh the index from the local archive:

```sh
uv run --no-project --python 3.12 --with pycapnp==2.1.0 --with zstandard -- python tools/watteva/archive/index.py
```

The index uses the checked-out cereal schema and opendbc car schema to decode
only drive logs. Start times come from the logger's route init event, which is
copied into every segment. Duration uses the route-end marker when available
and otherwise reports the elapsed time through the last readable event as a
lower bound. Rerun the index after a sync to list newly copied files.
