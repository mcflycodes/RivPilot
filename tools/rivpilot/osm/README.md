# Offline vehicle controls from OpenStreetMap

Device installs now [provision maps automatically while parked](PROVISIONING.md). No manual data seed is required. The host commands below remain useful for offline analysis.

C3 builds state databases for a read-only Python lookup and replays local qlogs. The device runtime is `lookup.py` and the compiled databases. It uses Python 3.10+ with the standard-library SQLite and zlib modules. The compiler and replay tools run on the host.

## Build the state databases

Use the public PBF extracts for the states you download from the [Geofabrik US download index](https://download.geofabrik.de/north-america/us/). Download all state extracts together and require the same PBF replication timestamp across the complete set. Record provider checksums and preserve those timestamps when comparing runs; do not mix snapshots from different download dates. Paths below assume the project archive is adjacent to this worktree.

```bash
mkdir -p ../archive/osm
for source in ../archive/osm/*.osm.pbf; do
  uv run --no-project --python 3.12 --with osmium python -m tools.rivpilot.osm.build \
    "$source" "${source%.osm.pbf}.sqlite3" || exit
done
```

Set `TMPDIR` to project scratch space with room for the transient extraction database. Pyosmium's default `flex_mem` node index uses host memory. The compiler writes a complete replacement before publishing each lookup file. Keep the PBF and compiled database in the local archive.

### Database format

The portable SQLite database uses `PRAGMA user_version = 6`, shared by the compiler and lookup. The lookup raises `ValueError` on any other version, including versions 2 to 5; it never queries or silently degrades an old database. Rebuild all existing databases from their OSM extracts with this compiler before using this lookup. Changing only `user_version` is not an upgrade: the stored direction evidence must be recompiled. `control` holds OSM node IDs, signed WGS84 E7 coordinates, control kind, direction, a direction way ID where needed, a JSON subset of OSM tags, an optional `duplicate_of` junction signal ID, and nullable parsed compass metadata in `tag_bearing`. Schema 5 excludes `area=yes` road ways, whose outlines are not drivable road centre-lines; older compiled geometry must be rebuilt. Schema 6 adds `coverage`: one row per block of 10 × 10 cells with a 100-bit map of the cells that hold any road of the extract, kept tile or not. With it a lookup that runs off the retained tiles can tell a tile the compiler dropped (no vehicle control within its padding: `LookupResult.walked_m` says how far the walk got) from a place the extract does not cover (`walked_m` None). Raw direction tags remain in the JSON tags; conflicting compass values leave `tag_bearing` null. `control_way` links mapped points to their retained motor-vehicle ways. `way` carries the highway classification, normalized road name and reference, and a direction mask for those ways. `metadata` records the source file, source replication timestamp, road-segment count and OSM attribution.

`tile` is keyed by integer longitude and latitude bins of 0.001°. Each value is a zlib stream of little-endian fixed-size records `<QQQQiiiiBII`. The fields in order are segment ID, OSM way ID, OSM start and end node IDs, two (lon E7, lat E7) endpoint pairs, the direction mask, and road-name and reference tokens. Mask bit 0 allows OSM forward travel and bit 1 allows backward travel. Token zero denotes an unspecified name or reference. A segment can appear in multiple tiles. An empty payload marks a covered tile without retained road geometry. IDs, connectivity and tags remain available even where two roads cross by position only, as on an overpass. The compiler retains every drivable road segment and its tiles, plus four cells of padding around eligible controls. CLEAR requires a directed road walk through the full requested horizon, with coverage bits and retained tiles along every traversed edge portion, including a horizon inside an edge. Missing coverage returns `no_coverage`; ambiguous forks and incomplete roads stay uncertain. Earlier schema-6 databases with geometry only near controls remain conservative, but should be rebuilt for full-horizon evidence.

Sources and tagging references are the [OpenStreetMap traffic signal guide](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dtraffic_signals) and [stop sign guide](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dstop). Data is © OpenStreetMap contributors under the [Open Database Licence](https://www.openstreetmap.org/copyright). State extracts are provided by Geofabrik.

### Query API

```python
from tools.rivpilot.osm.lookup import ControlMap

with ControlMap("/path/to/controls.sqlite3") as controls:
  result = controls.lookup(lat, lon, bearing_deg, speed_mps)
  candidates = tuple(c for c in (result.control, result.passed_control, result.next_control) if c is not None)
  for candidate in candidates:
    consider_control(candidate, status=result.status)
```

`consider_control` represents the caller's handling of each candidate, including uncertain applicability and retained stop evidence. It must preserve an established stop hold until the driver's release action.

Reuse long-lived connections on their owning thread. For state boundaries, `lookup_across(maps, lat, lon, bearing_deg, speed_mps)` accepts an iterable of open databases. Bearings are degrees clockwise from true north. At standstill, callers must pass the last reliable travel bearing if it still describes the approach. A stationary GPS heading can flip by 180° and make a supported forward/backward tag appear opposing; the lookup has no heading history to correct that. Distances and speeds use metres and metres per second. Default lookahead is `speed_mps * 9 + 25`, clamped to 60–250 m. Both APIs accept an explicit `lookahead_m` in (0, 250].

| Status value | Meaning |
|---|---|
| `control_ahead` | `control` contains a mapped candidate at or ahead of the vehicle. Check the other candidate fields and applicability too. |
| `clear_mapped_road` | A road matched and the searched geometry had no applicable candidate in range. |
| `no_road_match` | The covered area yielded no legal road match, or the query input was invalid. |
| `ambiguous_match` | Plausible projections or overlapping extracts disagreed. Any returned candidate has unknown applicability and reduced confidence. |
| `ambiguous_fork` | The road matched but a fork or turn sharper than 45° ended the ahead search. |
| `incomplete_road` | The walk dead-ended inside covered tiles before reaching the lookahead limit, including connectivity breaks from coincident distinct nodes. This is not evidence of a clear road. |
| `no_coverage` | The query or its continuation reached beyond retained road coverage. |

A `Control` gives its node ID, kind, coordinates, signed along-road distance, approach way ID and arrival bearing. `applies=True` denotes a supported direction. `applies=None` means unresolved applicability. A legal, unambiguous forward/backward opposing tag appears as `LookupResult.excluded` with `applies=False`. Confidence is a heuristic in [0, 1] based on geometry and direction evidence, with a 0.35 ceiling for uncertain candidates. Overlapping extracts preserve nearer uncertainty and flag contradictory nearby evidence.

The query retains controls up to 15 m behind the matched position in `LookupResult.passed_control`, separately from the nearest ahead candidate in `control`. `Control.position` reports `ahead`, `at_control` (within 0.5 m), or `passed`. A point within 0.5 m remains primary, with any following candidate in `next_control` (also used for a linked junction signal behind a nearer crosswalk). Once the nearest point is passed, the nearest ahead candidate is always primary in `control`, including a distant signal. Its presence does not release a stop hold: the passed stop remains available separately in `passed_control`. `next_control` holds the following candidate when a point within 0.5 m is primary. C6 must consume `control`, `passed_control`, and `next_control` together so a field transition cannot hide evidence needed for the hold. The ahead walk's `ambiguous_fork`, `no_coverage`, or `incomplete_road` status remains intact when a retained point is passed or at-control. Consumers must inspect all candidate fields even when the status is not `control_ahead`. **C6 must latch an established stop-sign hold. Release requires the driver action in R6. A new lookup, change of position, or more distant signal cannot release the hold.**

Road matching ranks nearby legal projections by lateral offset and heading and follows connected, nearly straight segments. When a projection falls before an edge start, the walk evaluates that near endpoint first, including within the 0.5 m at-control zone, subject to the requested lookahead. Explicit forward/backward tags apply along a known OSM way or a degree-two way split whose way orders agree. A tag that is illegal on any direction way is unknown. Compass tags (cardinal names or numeric degrees, optionally suffixed with `°`) never determine applicability: compass-only controls yield `applies=None` on every approach. `Control.tag_bearing` exposes the parsed value for future analysis; it cannot set `applies=True` or `False`. At junctions, an all-way stop can apply to all approaches. When exactly one non-service road way terminates and the others pass through, an untagged stop or a consistent forward/backward stop resolves to that terminating way's legal arrival. Compass tags neither corroborate nor contradict this topology-resolved arrival: the legal terminating approach stays applicable regardless of the compass value; other approaches stay uncertain. Through-road arrivals remain uncertain. Conflicting tags, multiple terminating roads, and inconsistently oriented splits remain uncertain. A terminating way of higher road class than a through road also remains uncertain. The comparison orders motorway, trunk, primary, secondary, tertiary, residential/unclassified, living street, service, and track; links inherit their parent class, and incomparable classes do not establish a priority order. A minor or unqualified stop with `direction=both` remains directionally uncertain there. For untagged approach nodes, the compiler tests junction proximity across degree-two splits with a shared road name or reference and ignores driveway and service-road branches. Inferred directions stay uncertain on both sides.

The independent offline extract review found ambiguous compass conventions: nearly all junction-scoped stops had compass tags approximately 180° opposite to the stem's arrival bearing, while classifiable unscoped controls were split, most of them pointing away from the nearest junction. These observations motivate ignoring compass tags for applicability rather than assuming a travel-direction convention.

`kind` distinguishes ordinary signals, stops, all-way stops, flashing controls, ramp meters, level crossings, emergency signals, signalized crosswalks and other signal subtypes. `other_signal` is an unclassified signal subtype; callers must treat it as a signal, not as a clear road or a stop-sign category. Flashing controls belong to the stop-like group and the kind alone supplies no indication of a red or yellow aspect. A signalized crosswalk on driving geometry stays available as its own kind. For a crossing linked to a nearby junction signal on the same road, `control` retains the nearer crossing and `next_control` carries the junction signal when reachable. The crossing's `duplicate_of` identifies the association; its stop-line distance must not be replaced by the intersection-centre distance. If the signal is unavailable, the crossing remains available alone. After passing the crossing, its evidence stays in `passed_control` during the retention window. Pedestrian-only and cycleway controls stay outside the vehicle lookup. See the [OSM signal subtypes](https://wiki.openstreetmap.org/wiki/Key:traffic_signals) and [direction tags](https://wiki.openstreetmap.org/wiki/Key:direction).

The fork test compares the two best continuation scores with a 12-point margin (turn angle minus a 35-point same-road preference). A Y fork outside that margin can select one branch even without route intent, particularly when only one branch shares the road name or reference. This heuristic cannot establish which branch the driver will take. A continuation sharper than 45° ends lookahead with `ambiguous_fork` even when it is the only continuation; a caller cannot infer that the road beyond that turn is clear. OSM turn-restriction relations are not compiled or enforced, so a geometric continuation can include a prohibited turn.

The map provides no signal phase, live traffic, planned turn or lane-level input. Keep the lookup outside the driving model's execution path. The runtime uses a bounded SQLite cache and retains at most 64 decoded tiles and 4,096 control metadata entries per open state. Profile the actual on-device process before planner integration.

## Reproduce the local report

The replay reads worktree cereal via the direct-file reader in `openpilot/tools/lib/logreader.py`. It locates `qlog.zst`, `qlog.bz2` or `qlog` in each `<route>--<segment>` directory and uses only carState, GPS and segment metadata. No route service or video reader is involved. Initialise the messaging submodule for the checkout and run the host replay with uv.

```bash
git submodule update --init msgq_repo
uv run --no-project --python 3.12 --with pycapnp --with requests --with zstandard \
  --with tqdm --with numpy --with pycurl --with msgq-ipc \
  env PYTHONPATH=.:opendbc_repo python -m tools.rivpilot.osm.coverage \
  --crossing-review ../archive/osm-coverage/crossing-review.csv \
  ../archive/realdata ../archive/osm-coverage ../archive/osm/*.sqlite3
```

`coverage.md` shows direct matches, possible queues behind controls, candidate map misses, unmapped stops and trip-boundary episodes. Its headline excludes trip boundaries and merges slow creep within 45 s and 22 m. `stop-events.csv` retains every observation and `stops.csv` records the merged episodes. `unmapped-stops.csv` lists misses and remaining unmapped episodes with route, segment-relative seconds and usable GPS coordinates. The replay uses GPS fixes and integrated vehicle speed. It examines primary, next, passed, and excluded candidates. A known passed approach retains its own evidence even if the ahead walk later ends at a fork or missing geometry; ambiguous road matches remain uncertain. A same-road signal-like control 35–110 m ahead can explain a possible queue.

`crossings.csv` records crossing speeds and any matching independent review labels. At-speed signal crossings are ordinary driving observations. Unreviewed at-speed stop-sign crossings are possible phantoms or driver rolling stops. The replay counts different OSM signal nodes separately and removes repeat observations of the same node within seven seconds. Counts are **map-verified only**.

```bash
uv run --no-project --python 3.12 --with osmium --with pytest python -m pytest -q tools/rivpilot/osm
uv run --no-project --python 3.12 --with ruff ruff check tools/rivpilot/osm
uv run --no-project --python 3.12 python -m tools.rivpilot.osm.benchmark ../archive/osm/*.sqlite3
```

## Optional junction evidence (phase 1)

New builds keep the existing schema-6 control/tile format and add independent
extension version 2 (`metadata.junction_version = 2`). Existing `lookup()`,
`lookup_across()` and combined-speed map classification remain unchanged. No
planner, controller, arbiter or gate consumes the extension yet. A schema-6 map
without it, or with extension version 1, returns unknown junction evidence.

```python
# Reuse the connection. The caller must already have a unique matched position.
result = controls.next_junctions(way_id, along_m, forward=True, distance_m=600)
for junction in result.junctions:
  inspect(junction.distance_m, junction.known_priority, junction.has_control)
```

Device junction data is stored only for `primary`, `trunk`, `secondary` and their
three `*_link` classes. Other current-way queries return unknown. `along_m` is
cumulative polyline distance from the first OSM node, using the compiler's
`local_xy` segment lengths, including for backward travel. Results are ordered by
travel distance and include the current position and horizon endpoint. Each
junction gives its OSM node ID, coordinates, along-way distance, priority/control
flags and cross approaches. An approach records way ID, highway class, direction
toward the junction, legal incoming status, positive control evidence and `minor`.
Detailed control IDs/kinds/applicability/bearings stay in the extraction database's
`junction_evidence` table; they are not copied to the device.

`complete=False` means unknown: missing/unsupported extension, count mismatch,
corrupt cross-road payload, unsupported/missing way, invalid position/direction,
incomplete geometry, circular way, or a horizon running beyond the current way.
Partial queries may return junctions but cannot prove clear. Missing junction rows
never become clear merely because `junction_way` exists: the declared
`metadata.junction_count` must match the actual row count. A valid, declared zero
count is allowed. These checks detect omissions and malformed data; they do not
authenticate a map against malicious modification.

`clear` requires complete junction evidence, known priority and no associated
control at every returned junction. It says nothing about controls elsewhere on
the road, map matching, freshness, leads or permission to release model authority.
Minor-only junctions without mapped controls are retained with unknown priority;
phase 2 must explicitly apply its minor-road policy after checking control vetoes.

**Phase-2 integration remains necessary:** add a matcher exposing
`(way_id, along_m, forward)` and establish complete coverage across OSM way splits
with an unambiguous way-to-way continuation. This API does neither. Expect low
grant rates if a gate uses the current single-way `complete` result unchanged.
It never wraps rings or guesses a route from names. Existing control evidence,
GPS freshness and lead checks still need to be combined with junction evidence.

### Topology and priority rules

At least three distinct neighboring nodes across **all retained drivable ways**
establish a junction. All cross branches are recorded, including both sides of a
through road. The positive-priority classes are motorway, trunk, primary,
secondary, tertiary, residential, unclassified, living street, and the five links
from motorway through tertiary. Other retained classes (`service`, including
driveway and parking aisle, `track`, `road`, `busway`) are flagged `minor`.
Footways, cycleways and other non-motor ways are not retained by the existing
extractor. Existing access filters and oneway masks remain in effect. Coordinate
crossings without shared OSM nodes do not establish connectivity.

Every legally incoming **non-minor** cross approach needs a compatible stop or
give-way within 60 m to prove priority. There must be at least one such incoming
approach. All-way stops never supply positive priority evidence: a `stop=all`
approach marks `has_control=True` and `known_priority=False` in both directions,
including when that sign also carries a directional tag. A possible stop,
give-way or signal on a minor approach also vetoes both directions. A minor road
therefore cannot hide a mapped control merely by being outside the priority class
list. Shared-node controls and applicable/unresolved signals on any approach veto
both directions; other possible controls on our own arrival veto that arrival.

Same-name branches at real junctions are retained conservatively. Degree-two way
splits are not junctions; approach search crosses unambiguous splits using each
segment's own node order. Links and divided-road connectors remain distinct.
Search ends at the first upstream intersection: a sign there is retained as
uncertain control evidence, never positive priority for the next intersection.
Self-intersections, roundabouts and circular ways cannot establish priority.

Explicit `direction`, `stop:direction`, `give_way:direction` and
`traffic_signals:direction` are honored. Opposing legal tags are excluded except
that `stop=all` remains a conservative veto. Contradictory tags or inconsistent
way orders are unresolved. Untagged arrival inference requires a uniquely nearer
junction with a 15 m margin and unambiguous topology. Missing tags never prove
priority by road class. Compass bearings use the existing compiler's
`_tag_bearing` parser for extraction diagnostics; they remain unresolved for
applicability because observed sign-facing and travel-direction conventions
conflict (see the control-direction evidence above). No turn-restriction, lane,
signal phase or physical right-of-way claim is made.

### Storage and cost

`junction_way` stores one row per eligible query way (length, directions,
completeness, circular flag). `junction` uses primary key `(way, along)` and stores
precomputed directional flags and compact cross-approach JSON. Neither the
extraction-only evidence table nor non-eligible way rows are packed onto the
device. Both directions use an indexed range query: **O(log N + K)** for K returned
junctions, with no per-frame graph walk or full-way scan. The existing 2 MiB SQLite
cache is reused without an unbounded decoded-way cache.

The row-count integrity check runs once when the junction index is first used
on a connection; it can scan index pages. Phase 2 must initialize it on the map
worker, outside the 20 Hz planner loop. Maps are immutable for the lifetime of a
connection; the compiler publishes data and metadata together by atomic replace.

```bash
uv run --no-sync python -m tools.rivpilot.osm.junction_benchmark /path/to/map.sqlite3
```

The benchmark separates the first query (including integrity validation) from
steady query latency and reports table/file size. Host timing and assumed ARM
slowdown are not device guarantees or cold-I/O bounds. Actual ARM profiling is
required before integration. Phase 1 adds no work to the planner loop.

See [phase-1 validation](JUNCTION_VALIDATION.md) for tests, coverage, size and timing.
