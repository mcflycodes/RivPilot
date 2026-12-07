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
  the barrier files `workers/<phase>-<role>.ready` and `workers/<phase>.start`, `logs/*.log` and
  `logs/compile.guard`, plus two scratch directories `tmp/` (cwd, `TMPDIR`, `TMP`, `TEMP` of every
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
- Runs GPU work only in child processes, each in its own session and process group: a compile
  step (`compile_onnx.py` executed inside a `--guard-run` guard process), load generators (the
  stock `driving_tinygrad.pkl` and `dmonitoring_model_tinygrad.pkl` loaded with the production
  `load_oob`, run at 20 Hz on zero inputs) and the detector worker. The supervisor never imports
  tinygrad or openpilot.

Safety mechanics, supervisor side: `IsOffroad` must contain exactly the byte `1` (no newline). A
watchdog thread re-reads it every 100 ms for the whole run and a synchronous re-read happens
immediately before every process launch and before every window release. Any failure kills every
child process group and aborts with exit 3. SIGTERM, SIGHUP and SIGINT to the supervisor tear
down every child group and exit 4; a second signal cannot interrupt the teardown, and an `atexit`
hook backs it up.

Safety mechanics, child side (independent of the supervisor; this is what survives a SIGKILL of
the supervisor, an SSH drop or a supervisor bug): every child, the compiler included, arms
`prctl(PR_SET_PDEATHSIG, SIGKILL)` first and then verifies its parent is still the supervisor
(race-safe), and runs a guard thread that every 100 ms re-reads `IsOffroad` (must be exactly
`1`), re-checks the parent pid and enforces the child's own wall deadline, which covers model
load and warmup as well as the timed window. On any failure the guard writes its result and
SIGKILLs its whole process group, including itself. Exit codes of the supervisor: 0 gate pass,
1 gate fail, 2 refused (precondition), 3 offroad abort, 4 signal abort.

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
exited; no file left in the scratch directories; audited params unchanged. A missing, failed,
interrupted, empty, non-finite, never-ready or non-overlapping stream fails the gate.

What the benchmark does not measure: it measures synthetic-workload GPU-kernel contention
between the stock pickles and the candidate. It does not run camerad, the ISP, VisionIPC
warps, the real `modeld`/`dmonitoringmodeld` processes or their real-time scheduling; it uses
the stock driving pickle, not the GWM V9 model the truck drives with (assumed to cost about the
same; unverified); and it says nothing about thermal behaviour over a drive or about detector
accuracy. A pass is necessary, not sufficient, for an onroad trial and is not a bound on GWM V9.

Exact commands, and recovery after a hard kill, are in the module docstring of
`on_device_benchmark.py`. Recovery in short: `pgrep -af on_device_benchmark.py` (expected empty:
children die with the supervisor through `PR_SET_PDEATHSIG`, and otherwise stop at their own
deadline or as soon as `IsOffroad` is not `1`; `pkill -KILL -f on_device_benchmark.py` only if any
remain), confirm `/data/params/d/IsOffroad` is unchanged (the script never writes params), then
`rm -rf /data/tmp/c4`.

## Tests

```
python -m pytest tools/watteva/detector/tests -q
ruff check tools/watteva/detector
```
