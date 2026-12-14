# RivPilot patch tests

This folder holds the host tests for RivPilot's changes to openpilot, sunnypilot and
AdventurePilot (the "patch tests"). They run on a Linux development host without a native
openpilot build. Passing them is necessary for a merge, but it is not evidence that a build
is safe on the road.

## File names

Most files are named after the feature they cover: `test_sla*.py` for Speed Limit Assist,
`test_combined_*.py` for combined speed control, `test_lane_change*.py` for lane changes,
`test_speed_recovery.py`, `test_personality_speed_offset.py`, and so on. Shared helpers have
no `test_` prefix (`host_env.py`, `recorded_plan_loop.py`, `shadow_trace.py`,
`braking_reference.py`); recorded inputs and pinned reference outputs live in `fixtures/` and
`lane_change_fixtures/`.

Some names carry a review-round suffix. Every change is reviewed in rounds before it merges,
and each round's findings become regression tests. Rather than spread those cases across
existing files, they were kept together as a register for that round:

| Pattern | Meaning | Examples |
|---|---|---|
| `test_<feature>_rN.py` | Regressions from review round N of that feature's pull request series | `test_combined_r3.py` to `test_combined_r14.py`, `test_guard_r3.py`, `test_speed_guard_r2.py` |
| `test_<feature>_audit_rN.py` | Regressions from round N of a separate audit of the feature | `test_combined_audit.py` (first round), `test_combined_audit_r3.py`, `test_combined_audit_r4.py` |
| `test_<feature>_review*.py`, `test_prNN_review_rN.py` | Regressions from one review, named after the feature or the pull request number | `test_speed_guard_review.py`, `test_sla_review_r1.py`, `test_pr50_review_r1.py` |

Each register file states in its docstring what it pins. A round number says when the case was
found, not how important it is; the cases are ordinary regression tests and stay as long as the
behavior they pin does. Name a new file after its feature. Add a round suffix only for a review
register, and use the next unused round number for that feature.

## The gate, the inventory and the harness manifest

`tools/rivpilot/gates.py` runs the full verification in five gates: `ruff` on fork-changed Python
files, `harness`, `patches`, `upstream` and `selftest`. The docstring at the top of `gates.py` is
the authoritative description; in short:

- **Inventory** (`tools/rivpilot/gate-inventory.json`). `patch_tests` lists every test case
  collected from this folder. The `patches` gate fails if the collected set differs from the
  list, or if any listed case fails, errors or is skipped. `upstream_modules` lists the upstream
  test modules for the code RivPilot touches, with exact case counts, and `expected_failures`
  lists the few upstream assertions known to fail, pinned to their file and line.
- **Harness manifest** (`tools/rivpilot/gate_harness_manifest.txt`). Hashes of everything that
  shapes a gated test run: the gate package, this folder's `__init__.py` and `host_env.py`,
  conftest and pytest configuration files, the inventory itself and the modules the plugins
  import. The `harness` gate fails if any of them changed without the manifest.
- **Selftest** (`tools/rivpilot/gate_selftest.py`). Copies the tree, injects faults (a renamed
  test, skipped tests, a weakened assertion, a lost patch, a changed harness file and more) and
  requires the gates to fail on each one.

When you add, rename or remove a test, update the inventory and then the manifest:

1. Run `gates.py --print-inventory` and merge only the changed `patch_tests` entries into
   `gate-inventory.json`, next to the other cases from the same file. Do not paste the printed
   list over the file; the checked-in order is not collection order and a full paste rewrites
   hundreds of lines. Keep `_comment` and `expected_failures` as they are.
2. Run `gates.py --write-harness-manifest`, because the inventory is itself a harness file.
3. Commit both, and review the inventory diff like code: it should show only the cases you meant
   to add or remove. Never edit the inventory to hide a failure.

The selftest reruns this folder dozens of times, so a slow test makes CI much slower. Keep new
cases quick.

## Running the tests

From the repository root, after the [setup commands](../../../README.md#building-and-testing-from-source):

```bash
# The full gate, as CI and releases run it (about 15 to 20 minutes)
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py

# The gate without the selftest, for a quicker check
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py --no-selftest

# One or more test files directly
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python -m pytest -o addopts= \
  -p no:cacheprovider -p tools.rivpilot.tests.host_env tools/rivpilot/tests/test_build4_defaults.py

# The tool suites (archive, OSM, detector, release, replay), each in its own process
tools/rivpilot/test-tools.sh
```

`host_env.py` is loaded as a pytest plugin; it supplies host stand-ins for device-only modules.
A new test module that imports the longitudinal planner must first import
`openpilot.sunnypilot.selfdrive.controls.lib.tests.test_model_controls_speed` (directly or through
another test module that does), which installs the solver stub. Without it a direct pytest run may
pass while the gate's collection fails.
