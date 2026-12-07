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
(`segments_cancelled`), and the pool is abandoned `--hard-grace-s` later. Keep the external
`timeout` as the hard stop.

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
  redirected with `XDG_CACHE_HOME` and `CACHEDB`), `workers/<phase>-<role>.json` (+ `.tmp`) and
  `logs/*.log`. Every child runs with `PYTHONDONTWRITEBYTECODE=1`; start the supervisor with it too.
- Runs GPU work only in child processes, each in its own session and process group: a compile
  step, load generators (the stock `driving_tinygrad.pkl` and `dmonitoring_model_tinygrad.pkl`
  loaded with the production `load_oob`, run at 20 Hz on zero inputs) and the detector worker.
  The supervisor never imports tinygrad or openpilot.

Safety mechanics: `IsOffroad` must contain exactly the byte `1` (no newline). A watchdog thread
re-reads it every 100 ms for the whole run; a synchronous re-read happens immediately before
every process launch; every worker re-reads it on every iteration and exits if the supervisor
disappears. Any failure kills every worker process group and aborts with exit 3. SIGTERM,
SIGHUP and SIGINT to the supervisor tear down every worker group and exit 4; a second signal
cannot interrupt the teardown, and an `atexit` hook backs it up. Each worker also stops on its
own after its bounded duration, so a SIGKILL of the supervisor leaves nothing running beyond
one phase. Exit codes: 0 gate pass, 1 gate fail, 2 refused (precondition), 3 offroad abort,
4 signal abort.

Gate: driving-model p99 ≤ 35 ms with the detector; p99 increase ≤ 3 ms for every load
generator; deadline-miss fraction no worse than +0.1 %; detector achieved ≥ 80 % of `--fps`;
every stream complete, finite and sufficiently sampled; every child exited; audited params
unchanged. A missing, failed, interrupted, empty or non-finite stream fails the gate.

Trade-off: the load generators reproduce the GPU kernels of the driving and driver-monitoring
models but not the camera ISP, VisionIPC warps or real-time scheduling of the production
processes, and the stock driving pickle stands in for the GWM V9 model (assumed to cost about
the same; unverified). A pass bounds GPU-kernel contention; it is necessary, not sufficient,
for an onroad trial.

Exact commands, and recovery after a hard kill, are in the module docstring of
`on_device_benchmark.py`. Recovery in short: `pgrep -af on_device_benchmark.py` (workers stop
by themselves within one phase; `pkill -TERM -f on_device_benchmark.py` if any remain), confirm
`/data/params/d/IsOffroad` is unchanged (the script never writes params), then
`rm -rf /data/tmp/c4`.

## Tests

```
python -m pytest tools/watteva/detector/tests -q
ruff check tools/watteva/detector
```
