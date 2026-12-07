# C4 detector feasibility toolkit

Offline evaluation of candidate stop-sign and traffic-light detectors on the truck's own
drive logs, a host-side tinygrad check, and a parked on-device GPU contention benchmark.
Every accuracy figure the toolkit prints is a proxy, unverified by eye, until someone checks
the contact sheet.

| File | Purpose |
|---|---|
| `models.py` | Candidate registry (NanoDet-Plus-m 416, YOLOX-Tiny 416, D-FINE-N 640), ONNXRuntime wrappers, ONNX sanitiser, planning heuristic for comma GPU ms (unvalidated). |
| `color.py` | Traffic-light colour heuristic on a box crop. |
| `video.py` | PyAV sampler for `fcamera.hevc`. |
| `evaluate.py` | Bounded evaluation over OSM-mapped controls and open-highway negatives; writes `results.json`, a progress log and contact sheets. |
| `report.py` | Renders `results.json` (and `tinygrad_check.json`) as Markdown. |
| `tinygrad_check.py` | Host x86 tinygrad load, JIT capture and strict ONNXRuntime comparison. |
| `on_device_benchmark.py` | Parked comma four GPU contention benchmark (supervisor + workers). |
| `weights_manifest.json` | URL, sha256, size, license, verification and sanitisation step for every weight file. |
| `tests/` | Unit tests and supervisor tests with fake workers (no GPU, no device). |

## Evaluation (host)

```
timeout 1800 python -m tools.watteva.detector.evaluate \
  --archive-root <archive> --repo-root <repo> --workers 2 --ort-threads 2 --decode-threads 2 \
  --sample-fps 4 --max-wall-s 1500
python -m tools.watteva.detector.report --results <archive>/detector/results.json \
  --tinygrad <archive>/detector/tinygrad_check.json --out <archive>/detector/results.md
```

Host threads are `workers x (ORT threads + decode threads)`. `--max-wall-s` is a soft budget:
after it no new segment starts, in-flight segments stop at their next frame and are discarded
(`segments_cancelled`). If a worker still has not returned `--hard-grace-s` later, the pool is
abandoned: its threads are never joined, results are written from what completed
(`pool_abandoned: true`) and the CLI exits with code 3 through `os._exit`, because a blocked
decoder or ONNXRuntime call cannot be interrupted from Python. Keep the external `timeout` as
the hard stop.

Metrics: approach recall counts only frames before the control, within 150 m of it, with a
distance known from the qlog; windows without a known distance are reported as
`n_unknown_distance` and excluded from the approach columns. Dwell/departure hits (frames at or
after the control) are reported separately. The "≥2 frames" rule needs two detections at most
1 s apart whose boxes overlap, on the approach and for highway false-positive episodes alike.
Per-hour rates are extrapolated from a few minutes of highway video, so the raw episode count
is printed next to each rate.

## tinygrad check (host)

```
PYTHONDONTWRITEBYTECODE=1 DEV=CPU:X86 PYTHONPATH=<repo>:<repo>/tinygrad_repo \
  python -m tools.watteva.detector.tinygrad_check --weights-dir <archive>/detector/weights \
  --output-json <archive>/detector/tinygrad_check.json
```

"ok" requires JIT capture, matching output names, count and shapes, finite outputs and a maximum
absolute difference within `--atol` (1e-3). It proves nothing about QCOM codegen or timing.

## On-device benchmark (comma four, parked)

**Do not run without owner's explicit approval.** The owner must confirm, at the moment the script
starts, that the truck is stationary and in Park with openpilot not engaged, and stay with the
device for the run. `IsOffroad=1` is required but is not that confirmation: it only means
openpilot is not started (manager has not launched the onroad processes). It says nothing about
the gear selector or whether the truck is moving.

What the script does and does not touch:

- Never writes any openpilot param. It does not flip `IsDriverViewEnabled` and does not launch
  the production `modeld` (both `modeld` variants write `ChestnutLoading`, `ChestnutActive`,
  `ChestnutRetry` and `OnroadCycleRequested` even with `--demo`, and the sunnypilot runner helper
  writes `ModelRunnerTypeCache`). It reads `IsOffroad`, `IsDriverViewEnabled`, `ChestnutLoading`,
  `ChestnutActive`, `ChestnutRetry`, `OnroadCycleRequested`, `ModelRunnerTypeCache` and
  `ModelManager_ActiveBundle` before and after the run and fails the gate if any changed.
- Writes only under `--work-root` (default `/data/tmp/c4`): `result.json` (+ `.tmp`), the
  compiled `--pkl`, `cache/tinygrad/cache.db` (+ sqlite journal; the tinygrad compiler cache,
  redirected with `XDG_CACHE_HOME` and `CACHEDB`), `workers/<phase>-<role>.json` (+ `.tmp`),
  the barrier files `workers/<phase>-<role>.ready` and `workers/<phase>.start`, `logs/*.log`,
  `logs/compile.guard`, the watchdog unit's `logs/watchdog.ready`, `logs/watchdog.note`,
  `logs/watchdog.stop` (+ `.tmp`), `logs/units.json` (what systemd reported for every unit), plus
  two scratch directories `tmp/` (cwd, `TMPDIR`, `TMP`, `TEMP` of every
  child; the compiler's `dump_pickle` creates a temporary file in its cwd) and `home/` (`HOME` of
  every child). Both are removed at the end of the run; any file found in them first is listed
  in `scratch_leftovers` and fails the gate.
- Builds every child's environment from scratch: only `PATH`, `LANG`, `LC_ALL`,
  `LD_LIBRARY_PATH`, `USER`, `LOGNAME` and `AGNOS_VERSION` are inherited, and `PROFILE`, `VIZ`,
  `DEBUG`, `DEBUG_GC`, `CAPTURE_PROCESS_REPLAY`, `VALIDATE_WITH_CPU`, `BEAM` and `PARALLEL` are
  forced to `0` last, so nothing can re-enable them. With `PROFILE=1` the pinned QCOM backend
  writes the GPU's global idle timer (`/sys/class/kgsl/kgsl-3d0/idle_timer`) and only restores a
  hard-coded value from an atexit hook that a kill skips. Every child also gets
  `PYTHONDONTWRITEBYTECODE=1`, `PYTHONNOUSERSITE=1` and single-thread BLAS/OMP caps.
- Runs GPU work only in transient systemd user units (`watteva-bench-<run>-<name>.service`), one
  per child: a compile step (`compile_onnx.py` executed inside a `--guard-run` guard process),
  load generators (the stock `driving_tinygrad.pkl` and `dmonitoring_model_tinygrad.pkl` loaded
  with the production `load_oob`, run at 20 Hz on zero inputs) and the detector worker. Besides
  these, one transient unit `watteva-watchdog-<run>.service` runs `parked_watchdog.py`. The
  supervisor and the watchdog never import tinygrad, openpilot or numpy. No unit has
  `Restart=`; every unit has `RuntimeMaxSec=` and `KillMode=control-group`.
- Refuses to start when `systemctl --user is-system-running` is not `running` or `degraded`,
  when `XDG_RUNTIME_DIR` is unset and `/run/user/<uid>` does not exist, when `/sys/fs/cgroup` is
  not a cgroup2 root, when a probe `systemd-run --user --wait` unit fails, when the work root's
  `workers/`, `logs/`, `cache/`, `tmp/` or `home/` is a symlink, when any timing argument is not
  a finite positive number (`--phase-seconds` and the margins at most 600 s, the compile timeout
  at most 3600 s), or when `parked_watchdog.py` is not next to the script. There is no fallback
  to plain child processes.

Safety mechanics, process ownership: systemd owns every workload tree. Each child runs as
`systemd-run --user --wait --unit=watteva-bench-<run>-<name>.service -p KillMode=control-group
-p RuntimeMaxSec=<deadline> -p SendSIGKILL=yes -p TimeoutStopSec=2 -p StandardOutput=append:<log>
-- /usr/bin/env -i K=V ... CMD`, so everything it starts (the compiler's clang helpers included,
whether they fork, setsid or double-fork) is in the unit's cgroup and is killed by systemd when
the unit is stopped or its deadline passes, whatever happened to the supervisor or the watchdog.
Before reporting `children_exited`, the supervisor checks every unit through systemd (`systemctl
--user show -p ActiveState,SubState,...`) and reads the unit's `cgroup.procs`; a unit still live
or a cgroup with any process is a child still alive (`children_left`) and fails the gate. The
result's `units` section records what systemd reported for each one.

Safety mechanics, watchdog unit (independent of the supervisor and of every workload; this is
what survives a SIGKILL of the supervisor, an SSH drop or a supervisor bug): before the first
workload unit exists the supervisor starts `parked_watchdog.py` as its own transient unit
(`watteva-watchdog-<run>.service`, standard library only) and waits for its ready handshake; no
handshake within 10 s means nothing else is started (exit 2). Every 50 ms the watchdog requires
the supervisor to be alive (pid plus kernel start time) and `IsOffroad` to read exactly the byte
`1` (missing, unreadable, empty, partial or any other value counts as onroad). On a trip it runs
`systemctl --user kill --signal=SIGKILL` and `stop` on `watteva-bench-<run>-*`, repeating until
`list-units` shows none live, then records what it did. It never blocks on diagnostic I/O: the
ready file and the note are written by forked children it never waits for. Detection lags an
event by up to one poll plus scheduling; `cleanup_after_detection_s` in its note is the time from
noticing the trip to systemd reporting no live workload unit (a measurement, not a bound).

Safety mechanics, supervisor side: `IsOffroad` must contain exactly the byte `1` (no newline). A
watchdog thread re-reads it every 100 ms for the whole run, also checks that the watchdog unit is
still running, and a synchronous re-check happens immediately before every launch and after
every wait. Any failure stops every workload unit through systemd and aborts: exit 3 when
`IsOffroad` changed, exit 6 when the watchdog unit ended. SIGTERM, SIGHUP and SIGINT to the
supervisor do the same with exit 4; a second signal cannot interrupt the teardown, and an
`atexit` hook backs it up.

The workload keeps an in-process guard as a backstop only: `PR_SET_PDEATHSIG` armed before any
optional import, a 100 ms thread re-checking `IsOffroad`, the supervisor pid and the deadline, a
bounded (200 ms) diagnostic write, then SIGKILL of its own group. It cannot run while the
workload holds the GIL in native code or is inside an import, which is why enforcement is
systemd's.

Exit codes of the supervisor: 0 gate pass, 1 gate fail, 2 refused (precondition, including an
unusable user systemd or a watchdog that never confirmed), 3 offroad abort, 4 signal abort, 6 the
watchdog unit ended during the run. Watchdog exit codes (`parked_watchdog.py`): 0 stop requested,
3 offroad, 4 supervisor gone, 9 setup refused.

Measurement protocol: in every phase all workers load and warm up, then write a ready file; only
when every worker is ready does the supervisor release a start file with a common monotonic
start and end; workers sleep until the start, run until the end and record the monotonic time of
every step. A worker that is not ready within `launch_margin_s` fails the phase (the start is
never released and the others are killed). Coverage rule for the treatment: with D = [first
detector step start, last detector step end], every load generator must have started no later
than D.start + 0.25 s, ended no earlier than D.end - 0.25 s, paused no longer than 1 s between
steps inside D, and overlapped at least 95 % of D. Each timed stream must also span its own
planned window (first step within one period + 0.25 s of the start, last step within one period
+ 0.25 s of the end).

Gate: driving-model p99 ≤ 35 ms with the detector; p99 increase ≤ 3 ms for every load
generator; deadline-miss fraction no worse than +0.1 %; detector achieved ≥ 80 % of `--fps`;
the coverage rule; every stream ready, complete, finite and sufficiently sampled; every child
exited; no file left in the scratch directories; audited params unchanged. Both load-generator
roles, `driving` and `dmonitoring`, must be configured (`--load-pkl driving=… --load-pkl
dmonitoring=…`) and present, healthy and covering in the baseline and in the treatment; a
missing role fails the gate. `--allow-incomplete-roles` permits a run with fewer roles for
diagnosis only; its result is marked `acceptance: incomplete` and never passes. A missing,
failed, interrupted, empty, non-finite, never-ready or non-overlapping stream fails the gate, and
so does one whose unit systemd does not report as finished with result `success` and an empty
cgroup.

What the benchmark does not measure: it measures synthetic-workload GPU-kernel contention
between the two stock pickles and the candidate, with the truck parked. It does not run camerad,
the ISP, VisionIPC warps, the real `modeld`/`dmonitoringmodeld` processes, their real-time
scheduling or the rest of the onroad process set; it uses the stock driving pickle, not the GWM
V9 model the truck drives with (assumed to cost about the same; unverified); and it says nothing
about thermal behaviour over a drive, about detector accuracy, or about what happens when
openpilot starts while a detector is running (the containment protects the benchmark run, it is
not the onroad integration design). Containment is only as good as the device's systemd user
manager and cgroup tree: the tests exercise it against a stand-in and against the host's own user
systemd, not against the device's systemd 255 on kernel 4.9. Detection lags an onroad transition
by up to one 50 ms poll plus scheduling delay, and the recorded cleanup time is a host measurement,
not a guarantee under device scheduling pressure. A pass is necessary, not sufficient, for an
onroad trial and is not a bound on GWM V9.

Exact commands, and recovery after a hard kill, are in the module docstring of
`on_device_benchmark.py` (copy `parked_watchdog.py` next to it on the device; run with
`XDG_RUNTIME_DIR` set, or let the script default it to `/run/user/<uid>`). Recovery in short:
`systemctl --user list-units --all 'watteva-bench-*' 'watteva-watchdog-*'` (expected: nothing
active; when the supervisor dies the watchdog unit stops every workload unit, when the watchdog
dies the supervisor does, and every unit has its own `RuntimeMaxSec`), then
`systemctl --user stop 'watteva-bench-*' 'watteva-watchdog-*'` and
`systemctl --user reset-failed 'watteva-bench-*' 'watteva-watchdog-*'` to kill anything left and
unload the records, `pgrep -af "on_device_benchmark|parked_watchdog|clang"` (expected empty),
confirm `/data/params/d/IsOffroad` is unchanged (the script never writes params), then
`rm -rf /data/tmp/c4`.

## Tests

```
python -m pytest tools/watteva/detector/tests -q
ruff check tools/watteva/detector
```
