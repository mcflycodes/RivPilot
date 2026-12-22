# Offline JetLink bench

Bench tooling for one question: could a big driving model served by [JetLink](https://github.com/zoompilot/jetlink)
from an Apple silicon Mac keep up with a comma, and what would it output on recorded drives?

It answers that with no truck and no comma. Nothing here is part of RivPilot's driving software: RivPilot has no
JetLink integration, no process imports this package, and it changes no setting. It is a set of scripts you run by
hand on a development machine or a Mac. A test (`TestIsolation`) fails if the driving software ever refers to it.

## What is pinned

`pins.json` holds every identity the tooling was written and checked against:

| | Pin |
|---|---|
| JetLink | `v0.11.2`, commit `c4261f1b3191`, link protocol 3, MIT |
| JetLink release files | SHA-256 of the macOS DMG and the Linux x86_64 server tarball |
| Big models | Lebowski, Fairy Tale v1.1, Springbok: comma commit, ONNX SHA-256 and size, as JetLink's model index lists them |
| Baselines | the Cheddar model and GWM V9: SHA-256 and size of the reference files |
| Timing rules | 20 Hz, 50 ms budget, 46 ms late threshold, five late in a row or more than twenty in ten seconds, 0.2 s lost link |

JetLink itself is never copied into this repository. You clone it beside the checkout and the tooling refuses a
checkout that is not at the pinned commit:

```sh
python -m tools.rivpilot.jetlink_bench fetch-upstream ~/jetlink-v0.11.2
python -m tools.rivpilot.jetlink_bench pins --jetlink-dir ~/jetlink-v0.11.2 --check springbok=/path/to/big_driving_supercombo.onnx
```

Every run that names `--model` hashes the model file first and stops if it is not the pinned one. `--allow-unpinned`
runs a file the tool has no hash for, and the result says so by carrying the hash it measured.

Model files, recordings, input packs and results are private or large: keep them outside the repository.

## What it measures

`bench` sends one frame per 50 ms slot, as modeld does, and scores every reply by JetLink's own rules:

- reply time: mean, p50, p90, p95, p99, p99.9, maximum, and the server's own time for the frame when it reports one;
- missed deadlines: replies later than the 46 ms a comma waits, replies over the 50 ms budget, and slots that passed
  while the loop was still waiting;
- missing replies (nothing within the hold time, by default the 0.2 s lost-link time);
- stale replies: an answer for another frame, or the previous output again for a new input;
- not-finite outputs and link failures;
- the handovers a comma would have made to the small model (`behind` or `lost`).

`--state-check N` runs four passes over the same N frames before the timed run: a reset must reproduce the first
pass, a pass without a reset must not (the server kept the model's history), and the last frame alone after a reset
must differ from the last frame with history behind it. `--state-tolerance` allows the small differences a GPU or the
Neural Engine shows from run to run; on a CPU it stays at zero.

`--rate 0` sends each frame as soon as the last is answered. Use it to get the model's output for every frame; use
20 Hz to see whether the host keeps up.

## Backends

| `--backend` | What runs | Needs |
|---|---|---|
| `synthetic` | a small deterministic recurrent model with scripted reply times and faults | numpy |
| `reference` | the model's ONNX on onnxruntime's CPU provider, staged as JetLink's server stages it | numpy, onnx, onnxruntime, the JetLink checkout |
| `link` | a real JetLink server over TCP, through JetLink's own client | numpy, the JetLink checkout |

The reference is the yardstick for outputs, not for speed: no CPU runs a big model inside 50 ms.

## Tests

```sh
python tools/test_runner.py tools/rivpilot                  # deterministic, no network, no JetLink checkout
JETLINK_DIR=~/jetlink-v0.11.2 python tools/test_runner.py tools/rivpilot   # also JetLink's real client over a socket
```

The first form is what CI runs. Paced runs use a fake clock, so they take no time and give the same numbers every
run. The second form adds the loopback tests: JetLink's unmodified client talks over a real TCP socket to a stand-in
server (`loopback.py`) that serves the synthetic model and can answer late, not at all, for the wrong frame, with the
previous output, with a not-finite status, or drop the connection. The loopback proves the bench and the client agree
on the wire and that each fault is detected. It runs no real model and says nothing about a Mac.

To try it by hand:

```sh
python -m tools.rivpilot.jetlink_bench loopback --jetlink-dir ~/jetlink-v0.11.2 --latency-ms 30 &
python -m tools.rivpilot.jetlink_bench bench --backend link --jetlink-dir ~/jetlink-v0.11.2 \
  --allow-unpinned --sha256 synthetic --nbytes 1 --n 1200 --state-check 24
```

## Standalone bench on a Mac

This exercises the Mac's real backend (CoreML on the Neural Engine and GPU) with no comma and no truck. It has not
been run by the authors of this tooling: no Mac was available when it was written. Treat the steps as untested until
someone runs them and records the result.

Hardware and software:

- an Apple silicon Mac on macOS 15 or later, 16 GB memory recommended, on mains power and kept awake;
- free disk: about 3 GB per prepared 766 MB model and 7 GB for Lebowski, plus four times the model's size while it is
  prepared;
- JetLink v0.11.2: the app from the pinned DMG, or `jetlink-server` built from the pinned commit (needs Xcode 26);
- Python 3.10 or later with numpy, a checkout of this repository and the pinned JetLink checkout;
- no other heavy user of the Neural Engine or GPU while measuring.

Steps:

1. Verify the DMG against `pins.json` (`shasum -a 256 Jetlink-0.11.2-macOS.dmg`), or build the server:

   ```sh
   python3 -m tools.rivpilot.jetlink_bench fetch-upstream ~/jetlink-v0.11.2
   swift build -c release --package-path ~/jetlink-v0.11.2/JetlinkKit --product jetlink-server
   ```

2. Quit the JetLink app if it is open (one server at a time), then serve on loopback only:

   ```sh
   caffeinate -i ~/jetlink-v0.11.2/JetlinkKit/.build/release/jetlink-server --listen --host 127.0.0.1
   ```

   Add `--device coreml` for the GPU-only path. TCP has no authentication: keep it on 127.0.0.1.

3. In a second terminal, from this repository, run the bench. The model is hashed, uploaded if the server lacks it,
   prepared (tens of seconds the first time), state-checked and then paced for five minutes:

   ```sh
   python3 -m tools.rivpilot.jetlink_bench bench --backend link --jetlink-dir ~/jetlink-v0.11.2 \
     --model springbok --onnx /path/to/springbok.onnx --rate 20 --n 6000 \
     --state-check 24 --state-tolerance 0.05 --out springbok-mac.json
   ```

   Repeat for `fairy-tale-v1.1` and `lebowski`. Record the Mac model, macOS version and whether it was on mains.

4. To replay a recorded stretch through the same backend, copy an input pack to the Mac and add
   `--pack /path/to/pack --save-outputs springbok-mac.npz`. Then hold the Mac's outputs to the CPU reference's for the
   same pack:

   ```sh
   python3 -m tools.rivpilot.jetlink_bench compare springbok-mac.npz --against springbok-reference.npz
   ```

The result file names the backend, device and runtime the server reported in its hello. That line, not the command
used, is the evidence of what ran.

What a Mac loopback run does not cover: the USB link, the cable, the comma's send path and its camera loop. JetLink's
published loopback numbers put TCP loopback about 1.4 ms above the server's own time; over USB 3 the comma saw several
milliseconds more. A pass here is necessary for a drive, not sufficient.

## Replaying recorded drives

`make-pack` turns a recorded segment (rlog, road video, wide road video) into an input pack: the warped camera pair
and the packed inputs for every frame the car's model ran, plus what that model logged. Give it consecutive segments
of one drive to get one unbroken pack, and `--skip-frames` and `--max-frames` to cut it to the stretch of interest
with some seconds of lead-in. Run it from a checkout with the submodules present; it needs pycapnp, zstandard and av.

```sh
python -m tools.rivpilot.jetlink_bench make-pack /path/to/segment --out /private/packs/a --label a
python -m tools.rivpilot.jetlink_bench bench --backend reference --jetlink-dir ~/jetlink-v0.11.2 \
  --model cheddar --onnx /private/models/cheddar.onnx --pack /private/packs/a --rate 0 \
  --save-outputs /private/runs/a.cheddar.npz
python -m tools.rivpilot.jetlink_bench compare /private/runs/a.cheddar.npz --pack /private/packs/a
```

Replaying the model that drove and comparing with its own log measures the replay path itself. Do that first: it
bounds how much of any difference between two models is the path's own. Then replay the big models on the same pack
and compare their plans. A pack is the same bytes for every backend, so a Mac run and the CPU reference can be held
to each other frame for frame.

GWM V9 is a split vision and policy pair: `--model gwm-v9 --vision ... --policy ...`. JetLink does not serve that
layout, so it is a reference-only baseline.

## Limits

- **Open loop.** A replay shows what a model would have output for the frames the car saw. It cannot show what the
  car would then have done, or what the model would have seen next.
- **Recorded video, not sensor frames.** The model saw the camera frame; the replay sees the lossy recording of it.
- **Rebuilt inputs.** Turn desires are not logged and stay zero, which matters most in turns. Lane-change desires are
  rebuilt from the logged lane-change state. Action times follow this tree's rules, which older builds did not share;
  `--lat-action-t` and `--long-action-t` override them.
- **Empty history at the start.** A replay begins with no history; comparisons leave out the first 100 frames.
- **CPU arithmetic.** The reference computes in onnxruntime on a CPU. A Mac's CoreML engine computes parts in fp16
  and will differ slightly; `compare --against` reports by how much.
- **Parity gate is coarser than upstream's.** `compare` pools each output slice; JetLink's `scripts/verify_parity.py`
  tests every column. Use upstream's script to qualify a backend.
- **Pacing.** The loop sends one frame at a time. A comma sends the next frame while a late one is outstanding; here
  the covered slots are recorded as skipped. Both count as missed deadlines.
- **Not covered at all:** USB, the comma's own JetLink code (RivPilot has none), model download and pick handling,
  heat over a long drive, and anything about how the truck would drive.
