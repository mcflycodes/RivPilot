# RivPilot development tools

These tools supplement the upstream source. They do not establish that a build is safe
on the road. See the root README, [SLA behavior](../../docs/SPEED_LIMIT_ASSIST.md) and
[release/merge procedure](../../docs/RELEASING.md).

| Path | Purpose |
|---|---|
| archive/ | Local drive log/video copying and indexing |
| osm/ | Offline map compilation, control lookup and coverage evaluation |
| detector/ | Offline detector evaluation and explicitly authorized parked benchmarking |
| tests/ | Patch tests for RivPilot's changes, and how the review-round file names and the gate inventory work ([guide](tests/README.md)) |
| replay/ | Log replays: arbiter-only combined speed audits, planner_oracle.py, the full longitudinal stack over archived drives (SLA, SCC, combined speed, MPC, selection, stops) with per-frame CSV and acceptance metrics, and sign_confirm_replay.py, labelled camera recognition events scored with the sign-confirmed raise's agreement rule |
| sim/ | Rivian launch plant and deterministic lead seam used by the closed-loop variants |
| acados/ | CI-only native MPC fixtures: lead safety and the planner oracle with the production solver |
| release/ | Release provenance, manifests and validation tests |
| gates.py | Full C8 validation with test inventory and fault injection |
| upstream-merge.sh | Deliberate local merge into a review branch; never pushes |

## Native solver on this host

With gcc installed, the replay oracle builds the production acados longitudinal solver
(`tools/rivpilot/acados/build.py`: codegen, gcc, cython), keeps the products in a directory of your choice outside
the tree (so the compiler-free gate keeps testing the approximation path) and records the build there in
`build-info.json`: the source identity (HEAD, a hash over the working-tree contents of the replay identity: the
planner, MPC, cereal, common and Rivian car-port paths, the build recipe, the lock, plus every repository module
the replay, the plant and the build import, found by a static walk of their imports; the submodule commits; whether
the identity files are clean), gcc version, toolchain and the sha256 of every file. The evaluator files
(`oracle_metrics.py`, `oracle_report.py`) are hashed apart: they are not replay identity, and metrics record which
evaluator scored the frames and under which replay identity, so re-evaluated frames never inherit eligibility
silently. Every native run verifies the build record against the files, this interpreter and the checkout's full
identity before any frame runs (a commit alone is never an identity), imports the binding from the directory and
keeps the record in `run.native_solver`; a damaged build is refused, one from other code or a dirty checkout is
native but diagnostic and says why.

```bash
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python -m tools.rivpilot.replay.planner_oracle \
  --native-solver-dir <scratch>/native-solver --build-native --require-native \
  --realdata DIR --out OUT/build3 ROUTE                       # builds (or rebuilds a stale solver), measures fidelity
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python -m tools.rivpilot.replay.planner_oracle \
  --native-solver-dir <scratch>/native-solver --require-native --mode closed \
  --fidelity OUT/build3/ROUTE/metrics.json --realdata DIR --out OUT/closed ROUTE
```

This host is x86_64 while the device is aarch64 (other BLASFEO/HPIPM kernels, FMA and libm differences), so a built
solver qualifies for acceptance only through a measured cross-architecture fidelity check: the drive's own
configuration replayed in open loop with the native solver on the device's recorded inputs must reproduce what the
device logged (aTarget within 0.05 m/s² on at least 99 % of paired active frames, plan-source disagreements under
1 %, shouldStop disagreements under 0.1 %; trajectory speed/accel distributions recorded). The oracle measures it on
that run (`run.native_solver.fidelity` in metrics.json) and every other native run names it with
`--fidelity OUT/build3/<route>/metrics.json`; without a passing check the run is diagnostic and says why. The check is
only meaningful on a drive recorded by the code under replay: on an older recording, code changes and solver differences
mix. The drive data, metrics and reports never leave this host.

## Gates

From the checkout root, initialize the neural-network-data submodule and install the
locked testing environment as described in the root README. Keep the upstream remote
available for the lint merge base.

```bash
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py
tools/rivpilot/test-tools.sh
tools/rivpilot/check-spelling.sh
```

The full gate runs ruff on fork-changed Python files, verifies the harness manifest,
runs every required patch case and inventoried upstream module, and injects faults to
verify that incomplete or damaged test runs fail. `gate-inventory.json` records exact
collected cases/modules and the narrowly expected upstream assertion failures. A skipped,
missing, interrupted or newly failing required test is not a pass. The default command
runs all five gates locally and for releases. CI runs ruff, harness, patches and upstream
with `--no-selftest` alongside the generated `--selftest-shard INDEX COUNT` jobs. The first
shard also runs the unmodified-copy control. The required `C8 gates` check requires every
job in the matrix to pass and verifies their result artifacts against the complete fault
inventory and the control.

The harness tripwire records files that shape test execution. After an intentional,
reviewed harness change (including renamed imports), regenerate it and commit it with
the change:

```bash
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py --write-harness-manifest
```

Do not regenerate an inventory merely to conceal a failure. Use `--print-inventory` to
inspect collection; review every added, removed or changed expectation. The threat model
is accidental false-green runs from reviewed code, not malicious code able to forge
in-process results. Code review remains necessary.

Tool suites run in separate Python processes because independent native schema loaders
can collide in one interpreter. Detector tests use synthetic inputs and visibly skip the
local-weight smoke case when weights are absent. They do not contact a device or download
private data. Device benchmark commands in detector/ require separate owner authorization.
