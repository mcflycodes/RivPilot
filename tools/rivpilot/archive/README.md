# Drive archive

From the worktree root, run the sync over local Wi-Fi with Python 3.12 or later:

```sh
python3 tools/rivpilot/archive/sync.py
```

The archive defaults to `./archive`. Use
`--archive` to select a different local directory. Sync copies reference logs,
reference forward cameras, other logs, and then remaining cameras. Use
`--allow-relay` to opt into the logs-only relay after three unsuccessful
local SSH probes, or select it directly with `--host comma-relay`.
Local Wi-Fi also accepts `--logs-only`.

The manager must report `IsOffroad=1` before each route. An explicit onroad
veto interrupts an active transfer immediately. Two consecutive unavailable
status checks also interrupt it.
SSH polls and transfers share a connection using a private control socket
under the project scratchpad, configurable with `--scratch`. The sync
refreshes the device inventory after a pause and defers files modified in
the last minute, giving the logger and encoders time to finish writing.

Exit status 2 means files are still settling. Run the same command after
at least 60 seconds to pick them up and reconcile size and modification
time. Rsync can reuse partial files kept in hidden directories.
If the device lacks rsync, scp retries an interrupted file from the
beginning and verifies its metadata before publishing it.

Generate or refresh the index from the local archive:

```sh
uv run --no-project --python 3.12 --with pycapnp==2.1.0 --with zstandard -- python tools/rivpilot/archive/index.py
```

The index uses the checked-out cereal schema and opendbc car schema to decode
only drive logs. Start times come from the logger's route init event, which is
copied into every segment. The index flags dates before 2016 or more than a
day ahead of the host clock. Duration uses the route-end marker when available
and otherwise reports the elapsed time through the last readable event as a
lower bound, including events recovered from truncated compressed logs.
Rerun the index after a sync to list newly copied files.
