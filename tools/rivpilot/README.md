# RivPilot development tools

These tools supplement the upstream source. They do not establish that a build is safe
on the road. See the root README, [SLA behavior](../../docs/SPEED_LIMIT_ASSIST.md) and
[release/merge procedure](../../docs/RELEASING.md).

| Path | Purpose |
|---|---|
| archive/ | Local drive log/video copying and indexing |
| osm/ | Offline map compilation, control lookup and coverage evaluation |
| detector/ | Offline detector evaluation and explicitly authorized parked benchmarking |
| tests/ | SLA behavior and acceptance oracle |
| replay/ | Log replays: arbiter-only combined speed audits, and planner_oracle.py, the full longitudinal stack over archived drives (SLA, SCC, combined speed, MPC, selection, stops) with per-frame CSV and acceptance metrics |
| sim/ | Rivian launch plant and deterministic lead seam used by the closed-loop variants |
| acados/ | CI-only native MPC fixtures: lead safety and the planner oracle with the production solver |
| release/ | Release provenance, manifests and validation tests |
| gates.py | Full C8 validation with test inventory and fault injection |
| upstream-merge.sh | Deliberate local merge into a review branch; never pushes |

## Native solver on a host without a C compiler

The `Package native solver` job of `acados-lead.yaml` (free `ubuntu-24.04` runner) compiles the production
acados longitudinal solver and uploads it as the `native-solver` artifact (14 days): the Cython binding, the
generated solver library, the acados runtime libraries and a manifest with the source commit, the runner's
glibc, Python ABI and numpy, and the sha256 of every file. It holds repository code and its build products only.
Download it next to nothing private and hand it to the replay oracle, which verifies every hash, the source commit
against the checkout, the ABI and that it imports here before any frame runs:

```bash
gh run download <run-id> -n native-solver -D <scratch dir>/native-solver   # run id: gh run list --workflow "Acados lead safety"
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python -m tools.rivpilot.replay.planner_oracle \
  --native-solver-dir <scratch dir>/native-solver --mode closed --realdata DIR --out DIR ROUTE
```

A failed verification refuses the directory (nothing is approximated silently); a solver built from another commit
runs only with `--native-solver-allow-mismatch` and its figures are diagnostic, never acceptance evidence. The drive
data, metrics and reports never leave this host.

The artifact is x86_64 while the device is aarch64 (other BLASFEO/HPIPM kernels, FMA and libm differences), so a
host-loaded solver qualifies for acceptance only through a measured cross-architecture fidelity check: the drive's
own configuration replayed in open loop with the native solver on the device's recorded inputs must reproduce what
the device logged (aTarget within 0.05 m/s² on at least 99 % of paired active frames, plan-source disagreements under
1 %, shouldStop disagreements under 0.1 %; trajectory speed/accel distributions recorded). The oracle measures it on
that run (`run.native_solver.fidelity` in metrics.json) and every other native run names it with
`--fidelity OUT/build3/<route>/metrics.json`; without a passing check the run is diagnostic and says why. The check is
only meaningful on a drive recorded by the code under replay: on an older recording, code changes and solver differences
mix.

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
missing, interrupted or newly failing required test is not a pass. `--no-selftest` is for
local diagnosis only; CI and releases must run the full gate.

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
