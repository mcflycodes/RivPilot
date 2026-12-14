# Junction index phase-1 validation

Measured 2026-12-09 after the review fixes. This replaces the initial measurements
at `34522373`; behavior comparisons remain against base `ea46ee623`. Data and
lookup only: no deployment, device access or driving-policy changes.

## Review fixes and safety scope

- **B1:** `stop=all` on an approach vetoes both current-way directions and cannot
  establish known priority. Synthetic tests cover untagged, forward and backward
  tags. The rebuilt extract has 85 per-way rows associated with approach all-way
  stop evidence; all have both control flags set and both priority flags cleared.
- **B2:** topology now includes every retained drivable class. Excluded priority
  classes remain visible as `minor` cross approaches. Their possible stop,
  give-way and signal controls veto both directions, including an unresolved sign
  at an upstream junction. All 2,153 per-way rows associated with minor-approach
  control evidence have both control flags set and both priority flags cleared.
  Uncontrolled minor-only junctions remain unknown; phase 2 must apply its minor
  policy explicitly after checking mapped controls.
- **Partial/corrupt data:** extension version 2 requires `junction_count` to match
  the actual row count once per connection. Missing/mismatched counts and corrupt
  JSON/record shapes return unknown. A declared zero-junction map remains valid.
  Positive priority with an empty cross-road payload is rejected.
- **Size:** device tables contain only primary/trunk/secondary and their three
  links. Control evidence details stay in the extraction-only `junction_evidence`
  table. No non-query-way metadata or debug evidence is packed onto the device.
- **Compass:** the shared `_tag_bearing` parser records bearings in extraction
  diagnostics. Applicability remains unknown: the existing direction audit
  documents conflicting sign-facing/travel conventions. Converting bearings to
  positive priority without resolving that convention was not considered safe.
- **Phase 2:** still needs a matcher exposing `(way_id, along_m, forward)` and
  unambiguous continuation across OSM way splits. `complete` covers only the
  current way. Expect low grant rates if used unchanged with long horizons.

## Synthetic and regression tests

Counts below are collected cases, including parametrizations. The junction suite
has **111 cases in 37 test functions**, versus 49 cases at the reviewed head.
Existing combined-speed/OSM test files and replay harnesses are untouched.

Run these commands from a task worktree with `TMPDIR` in dedicated project scratch
space. The testing extra installs Ruff from the lock. The recorded run used
Ruff 0.16.7.

```bash
uv sync --frozen --no-default-groups --extra testing
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py
uv run --no-sync --with pytest==9.2.0 --with osmium==4.1.1 python -m pytest -q tools/rivpilot/osm/tests
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python -m pytest -q -p tools.rivpilot.tests.host_env tools/rivpilot/tests/test_combined*.py
tools/rivpilot/test-tools.sh
tools/rivpilot/check-spelling.sh
uv run --no-sync ruff check tools/rivpilot/osm
```

Results:

- Full gates: ruff, harness, patches, upstream and selftest PASS. Patch inventory:
  803/803; upstream 336 collected, 335 passed and the one inventoried expected
  assertion failure; all 77 injected faults detected and unmodified copy passes.
  No manifest/inventory changes.
- Final OSM run: **270 passed**. Combined-speed: **589 passed** across 11 modules.
- Full tool script: branch guards 16 passed; archive 56; OSM passed; detector 96
  passed with one explicit skip for absent local model weights; release 81;
  replay 14. Two final OSM regressions were then included in the 270-case run.
- Ruff, spelling and `git diff --check`: pass.

Typecheck command (explicit paths expose the uv overlay packages to ty):

```bash
uv run --no-sync --with osmium==4.1.1 --with pytest==9.2.0 python - <<'PY'
import pathlib, osmium, pytest, subprocess, sys
sys.exit(subprocess.call([
  'ty', 'check',
  '--extra-search-path', str(pathlib.Path(osmium.__file__).parents[1]),
  '--extra-search-path', str(pathlib.Path(pytest.__file__).parents[1]),
  'tools/rivpilot/osm/build.py', 'tools/rivpilot/osm/lookup.py',
  'tools/rivpilot/osm/junction_build.py', 'tools/rivpilot/osm/junctions.py',
  'tools/rivpilot/osm/junction_benchmark.py',
  'tools/rivpilot/osm/tests/test_junctions.py',
]))
PY
```

Result: all checks passed. Regressions additionally cover control-free minor
branches, all retained minor classes and control kinds, shared nodes, direction
and distance limits, partial tables, unsupported versions, malformed payloads,
eligible query-class packing and one-time integrity validation.

## Unchanged outputs

The original packer from `ea46ee623` was run against the same committed extraction,
with optional junction metadata omitted. Its `way`, `control`, `control_way`,
`bounds`, `coverage`, `tile` and legacy metadata values match the new map exactly:
4,047,495 tiles and 63,880 controls included. Across 61 reconstructed archive
positions and five horizons (60/120/250/500/1000 m), all **305 existing control
lookup results match** between the base-format and extended maps.

The unchanged planner harnesses were rerun with the base lookup loaded from git
and with the revised lookup. OFF uses `_scenario()`/`output_bits`: **260 frames**.
ON uses all 12 sanitized recorded samples on motorway/primary/trunk, 60 seconds
each, through `recorded_run()`: **43,200 frames**. Complete output digests match
both each other and the earlier PR results:

- OFF: `a64662f3e1d9fd3c48c3e6d11141ac68ffbd61fce1b62202f7c6b2cee9cd8943`
- ON: `0b615fb6d2e2d5c940195b4c5ea4577cbb7fd725224ee68d74b944d96193d823`

These harnesses retain their MPC/controller seams; this is not device or vehicle
validation. `map_corroboration.py`, arbiter, controller, planner and existing
fixtures/harnesses are unchanged. The minor-signal regression explicitly shows
legacy control lookup can remain CLEAR while the new junction API vetoes it.

## Archive coverage after restricting query classes

Reused the retained Geofabrik Colorado PBF, replication timestamp
`2026-12-06T21:21:20Z`, SHA-256
`925a0bf7cc01ed935b664bc22743838c54ec026f97715472fd74d6e0cadffa82`.
Rebuilt approach positions from 106 archived rlog segments and retained GPS
telemetry. The original stop-window/last-moving-frame method and graph prototype
again reproduce **54/61 (88.5%, rounded 89%)** within 100 m, two unmatched
approaches, and **16/16** missing-control anchors on raw junction nodes.
Interpolation is per selected frame rather than the report's original
fifth-frame/asof sampling: aggregate reproduction, not byte-identical parquet.

| Topology coverage within 100 m | Result |
|---|---:|
| Original prototype, all reconstructed control stops | 54/61 |
| New stored `(way, node)` pairs along the prototype continuation walk, all stops | 34/61 |
| Matched approaches on one of the six eligible query classes | 37 |
| Original prototype within that eligible subset | 32/37 |
| New stored pairs, allowing the prototype's continuation | 33/37 (89.2%) |
| New stored pairs on the current way only | 32/37 (86.5%) |
| Missing-control anchors adjoining an eligible query way | 8/16 |
| Those eligible anchors present in the new index | 8/8 |

The all-road 54/61 and 16/16 numbers cannot be presented as device-query coverage
after restricting storage to six road classes. Unsupported current-way queries
return unknown. These are topology counts, not grant rates: the prototype's
continuation is not implemented by the new API, and map-match ambiguity,
freshness, horizon completeness and controls still need phase-2 handling.

Private routes, coordinates, labels, rlogs and databases are not included in the
repository or PR. CI uses synthetic OSM fixtures and the existing sanitized
recorded planner fixture; archive checks remain local aggregate evidence.

## Size and lookup timing

The device extension now stores **66,326 query ways and 138,130 junction rows**.
The extraction retains 21,970 detailed evidence records for offline diagnostics;
its `junction_evidence` table is absent from the device map.

| Map | Bytes |
|---|---:|
| Base-format pack | 544,727,040 |
| Reviewed extension at `34522373` | 639,328,256 |
| Revised extension | 564,064,256 |
| Revised growth over base | 19,337,216 (18.44 MiB, 3.55%) |
| Saved versus reviewed version | 75,264,000 (71.78 MiB) |

SQLite `dbstat` attributes the revised growth exactly to the two extension tables.
The full new map is 537.93 MiB. No decoded per-way cache is added; the existing
2 MiB SQLite cache is reused.

```bash
uv run --no-sync python -m tools.rivpilot.osm.junction_benchmark /path/to/colorado.sqlite3
```

Host: x86-64 i7-14700KF, Python 3.12.13, reused connection and host page cache.
First query, including row-count validation: **2.981 ms**. Subsequently, 10,000
distinct sampled queries up to 1 km within each way:

| Statistic | Microseconds |
|---|---:|
| Median | 16.226 |
| p95 | 29.264 |
| p99 | 48.752 |
| Maximum | 97.579 |

A separately selected densest eligible 2 km window returns **54 junctions**.
After initialization, 1,000 queries measured median 151.603 us, p99 278.997 us and
maximum 3299.850 us; its first query took 3.591 ms. Scheduling variation is visible
in the maximum. The ordinary sample returned up to 28 junctions.

An explicit **10x ARM slowdown assumption** gives steady sampled p99 0.488 ms and
dense p99 2.79 ms against a 50 ms frame budget. Initial validation is a separate
O(N) operation once per connection; phase 2 must initialize it on the map worker,
outside the planner loop. Steady lookups remain O(log N + K), verified by the
query-plan and count-once tests. Host timings and this assumption are not device
or cold-I/O guarantees. Actual ARM profiling remains required. No new lookup work
runs in the planner in phase 1.
