# Junction index phase-1 validation

Measured 2026-12-09 against base `ea46ee623`. This is offline data/lookup
validation. No device access, deployment or driving-policy change was performed.

## Synthetic and regression tests

All counts below are collected test cases, including parametrizations.
`test_junctions.py` adds 49 cases in 25 test functions; existing tests are untouched.

Commands run from the task worktree, with `TMPDIR` set to a dedicated directory
outside the worktree:

```bash
uv run --no-sync --with pytest==9.2.0 --with pycryptodome --with ruff==0.16.7 python tools/rivpilot/gates.py
uv run --no-sync --with pytest==9.2.0 --with osmium==4.1.1 --with ruff==0.16.7 python -m pytest -q tools/rivpilot/osm/tests
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python -m pytest -q -p tools.rivpilot.tests.host_env tools/rivpilot/tests/test_combined*.py
tools/rivpilot/test-tools.sh
tools/rivpilot/check-spelling.sh
uv run --no-sync --with ruff==0.16.7 ruff check tools/rivpilot/osm
```

Results:

- Full gates: ruff, harness, patches, upstream and selftest PASS. Patch inventory:
  803/803. Upstream: 336 collected, 335 passed and the one inventoried expected
  assertion failure. Fault injection: all 77 injected faults detected and the
  unmodified control copy passes. No manifest/inventory changes were needed.
- OSM: 208 passed, including the 49 new cases.
- Combined-speed: 589 passed across the 11 `test_combined*.py` modules.
- Tool script: branch guards 16 passed; archive 56; OSM 208; detector 96 passed,
  one explicit skip for absent local model weights; release 81; replay 14.
- Ruff, spelling and `git diff --check`: pass.
- `ty check` passes for `build.py`, `lookup.py`, `junction_build.py`, `junctions.py`,
  `junction_benchmark.py` and `tests/test_junctions.py`. The uv overlay's osmium
  and pytest site-packages were supplied with `--extra-search-path` because ty
  otherwise resolves the base virtual environment rather than overlay packages.

The first gate attempt exposed an uninitialized neural-network-data submodule;
initializing the revision specified by the checkout made the complete rerun pass.
The new cases cover directional and untagged priority, wrong/conflicting/compass
signs, both branches of a cross road, oneway reversal, signals, roundabouts,
service filtering, links, divided roads, overpasses, split way orders, repeated
junctions, incomplete/legacy maps, bounds and indexed query plans.

## Unchanged outputs

The original packer from `ea46ee623` was run against the same committed extraction,
with the optional junction metadata omitted. Its `way`, `control`, `control_way`,
`bounds`, `coverage`, `tile` and legacy metadata values match the new map exactly.
This includes 4,047,495 tiles and 63,880 control records. Across 61 reconstructed
archive positions and five horizons (60/120/250/500/1000 m), all 305 existing
`ControlMap.lookup()` results match between the old-format and extended maps.

The unchanged existing planner harnesses were run once with the base lookup
module loaded from git and once with the new module. Combined-speed OFF used the
260-frame `_scenario()`/`output_bits` trace. ON used all 12 sanitized recorded
samples on motorway/primary/trunk, 60 seconds each, through `recorded_run()`:
43,200 frames. Complete output digests match:

- OFF: `a64662f3e1d9fd3c48c3e6d11141ac68ffbd61fce1b62202f7c6b2cee9cd8943`
- ON: `0b615fb6d2e2d5c940195b4c5ea4577cbb7fd725224ee68d74b944d96193d823`

The recorded planner harness uses its existing MPC/controller seams; it is not a
vehicle-motion or on-device test. `map_corroboration.py`, arbiter, controller,
planner, existing fixtures and replay harnesses are unchanged.

## Archive coverage and the service-road distinction

Used the retained Geofabrik Colorado PBF, replication timestamp
`2026-12-06T21:21:20Z`, SHA-256
`925a0bf7cc01ed935b664bc22743838c54ec026f97715472fd74d6e0cadffa82`.
No extract regeneration or network OSM query was needed.

The report's deleted approach parquet was reconstructed from 106 archived rlog
segments and the retained GPS telemetry. Its stop-window and last-moving-frame
method plus the original graph prototype reproduce **54/61 (88.5%, rounded 89%)**
control stops with a junction within 100 m, and two unmatched approaches. This
reconstruction interpolates GPS at each selected frame rather than the report's
original every-fifth-frame/asof sampling. The aggregate matches; it is not a
bit-for-bit reconstruction of the deleted parquet. Direct labeled standstill GPS
instead gives 56/61, demonstrating why the approach method matters.

The raw graph also reproduces **16/16** missing-control anchors on junction nodes.
Two of these anchors are service/parking topology. The requested cross-road
exclusion therefore retains **14/16** in the production junction index. On the
same reconstructed approach walk, the production index covers **51/61 (83.6%)**
within 100 m. All three differing reconstructed approach frames map to service
ways; two events share the same earlier approach under the report's stop-window
method. These filtered figures must accompany the raw report figures. Neither
figure is evidence that phase 2 may release at service-road stops.

Private routes, coordinates, labels, rlogs and map databases are not included in
the repository or PR. These archive checks are local evidence; CI uses synthetic
OSM fixtures and the already-sanitized recorded planner fixture.

## Size and lookup timing

Colorado contains 829,734 retained ways and 595,293 per-way junction rows.

| Map | Bytes |
|---|---:|
| Base-format pack | 544,727,040 |
| Extended pack | 639,328,256 |
| Growth | 94,601,216 (90.2 MiB, 17.37%) |

SQLite `dbstat` attributes exactly the growth to the two extension tables.
No decoded per-way cache is added; the existing 2 MiB SQLite cache is reused.

```bash
uv run --no-sync python -m tools.rivpilot.osm.junction_benchmark /path/to/colorado.sqlite3
```

Host: x86-64 Intel Core i7-14700KF, Python 3.12.13. Reused connection, host page
cache, 10,000 distinct sampled queries, up to 1 km within each way:

| Statistic | Microseconds |
|---|---:|
| Median | 9.993 |
| p95 | 20.993 |
| p99 | 31.562 |
| Maximum | 76.049 |

The densest eligible forward 2 km window was separately selected offline with a
SQL window count: 30 returned junctions; 1,000 repeated queries gave median
105.264 us, p99 183.935 us and maximum 801.371 us. This measurement includes JSON
decoding and result construction. The regular sample returned up to 21 junctions.

For planning purposes only, assuming ARM execution is **10 times slower** yields
0.316 ms sampled p99 and 1.84 ms dense-window p99 against a 50 ms/20 Hz frame
budget (dense observed maximum scaled: 8.01 ms). This is an explicit budgeting
assumption, not an ARM measurement or a bound on cold I/O/scheduling. The indexed
API is O(log N + K), with K the returned junctions; tests verify the primary-key
range query plan. Device profiling and integration remain required before use
in a planner loop. Phase 1 adds no calls in that loop.
