# Offline vehicle controls from OpenStreetMap

C3 builds state databases for a read-only Python lookup and replays local qlogs. The device runtime is `lookup.py` and the compiled databases. It uses Python 3.10+ with the standard-library SQLite and zlib modules. The compiler and replay tools run on the host.

## Build the state databases

Use the public state PBF extracts you choose from the [Geofabrik US download index](https://download.geofabrik.de/north-america/us/). Record the provider checksum and preserve the PBF header's replication timestamp when comparing runs. Paths below assume the project archive is adjacent to this worktree.

```bash
mkdir -p ../archive/osm
for source in ../archive/osm/*.osm.pbf; do
  uv run --no-project --python 3.12 --with osmium python -m tools.watteva.osm.build \
    "$source" "${source%.osm.pbf}.sqlite3" || exit
done
```

Set `TMPDIR` to project scratch space with room for the transient extraction database. Pyosmium's default `flex_mem` node index uses host memory. The compiler writes a complete replacement before publishing each lookup file. Keep the PBF and compiled database in the local archive.

### Database format

The portable SQLite database uses `PRAGMA user_version = 1`. `control` holds OSM node IDs, signed WGS84 E7 coordinates, control kind, direction, a direction way ID where needed, and a JSON subset of OSM tags. `control_way` links mapped points to their retained motor-vehicle ways. `way` carries the highway classification, normalized road name and reference, and a direction mask for those ways. `metadata` records the source file, source replication timestamp, road-segment count and OSM attribution.

`tile` is keyed by integer longitude and latitude bins of 0.001°. Each value is a zlib stream of little-endian fixed-size records `<QQQQiiiiBII`. The fields in order are segment ID, OSM way ID, OSM start and end node IDs, two (lon E7, lat E7) endpoint pairs, the direction mask, and road-name and reference tokens. Mask bit 0 allows OSM forward travel and bit 1 allows backward travel. Token zero denotes an unspecified name or reference. A segment can appear in multiple tiles. IDs, connectivity and tags remain available even where two roads cross by position only, as on an overpass. The tile grid has four cells of padding around eligible controls, enough for the 250 m lookahead and 25 m GPS snap in the six target states.

Sources and tagging references are the [OpenStreetMap traffic signal guide](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dtraffic_signals) and [stop sign guide](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dstop). Data is © OpenStreetMap contributors under the [Open Database Licence](https://www.openstreetmap.org/copyright). State extracts are provided by Geofabrik.

### Query API

```python
from tools.watteva.osm.lookup import ControlMap

with ControlMap("/path/to/controls.sqlite3") as controls:
  upcoming = controls.lookup(lat, lon, bearing_deg, speed_mps)
```

Reuse long-lived connections on their owning thread. For travel near state boundaries, `lookup_across(maps, lat, lon, bearing_deg, speed_mps)` takes an iterable of open `ControlMap` objects. Bearings are degrees clockwise from true north. Pass the last reliable travel bearing when stationary if it still represents the current approach. Distances and speeds use metres and metres per second. Default lookahead is `speed_mps * 9 + 25`, clamped to 60–250 m. Both APIs accept an explicit `lookahead_m` in (0, 250].

A result gives `node_id`, `kind` (`signal`, `stop`, or `all_way_stop`), node coordinates, along-road `distance_m`, direction applicability, match `confidence`, `approach_way_id`, and `arrival_bearing_deg` at the node. Applicability is `True` for a supported approach and `None` for unresolved direction. The search skips controls known to face opposing traffic. Confidence is a heuristic in [0, 1] based on lateral offset, heading agreement and direction evidence. It has no statistical calibration.

Road matching ranks nearby legal travel directions by lateral offset and heading. It follows connected segments and prefers road identity or an unambiguous continuation. Competing matches that disagree on the next control yield no result. At a fork with no clear continuation, the search ends at the fork. It has no planned-turn or lane-level input. Signal direction and stop direction honor relative forward/backward tags on a single way and explicit `both`. An untagged bidirectional stop on a single way can infer direction toward a clearly closer junction, with reduced confidence. Junction-centre signals and all-way stops cover their connected approaches. Off-road controls, pedestrian-only crossings, cycleway signals, and yield nodes do not enter the lookup. A motor-vehicle signal can share a node with pedestrian signal tags.

A result locates a mapped control. Signal colour, lane-specific control, precise stop-line position, and current traffic are outside the map evidence. Close parallel roads, divided intersections, outdated tags, road splits and GPS error can leave a point unresolved. Keep lookups outside the driving model's execution path. The runtime bounds its SQLite page cache and keeps at most 64 decoded tiles per open state. Profile the actual on-device process before planner integration.

## Reproduce the local report

The replay reads worktree cereal via the direct-file reader in `openpilot/tools/lib/logreader.py`. It locates `qlog.zst`, `qlog.bz2` or `qlog` in each `<route>--<segment>` directory and uses only carState, GPS and segment metadata. No route service or video reader is involved. Initialise the messaging submodule for the checkout and run the host replay with uv.

```bash
git submodule update --init msgq_repo
uv run --no-project --python 3.12 --with pycapnp --with requests --with zstandard \
  --with tqdm --with numpy --with pycurl --with msgq-ipc \
  env PYTHONPATH=.:opendbc_repo python -m tools.watteva.osm.coverage \
  ../archive/realdata ../archive/osm-coverage ../archive/osm/*.sqlite3
```

`coverage.md` reports counts by route, gaps, and crossings at speed. `stops.csv` distinguishes standstill events from rolling near stops, and `unmapped-stops.csv` gives route, segment-relative seconds, and usable GPS coordinates for review. `crossings.csv` records each detected crossing and speed. The replay uses approaches from GPS fixes and integrates logged vehicle speed to estimate position relative to the mapped node. It counts confident same-road matches near the event, with wider allowance for intersection-centre signal nodes. An unmapped event can be a stop for traffic, parking or another reason, or have insufficient GPS or direction evidence. The estimates are **map-verified only**.

```bash
uv run --no-project --python 3.12 --with osmium --with pytest python -m pytest -q tools/watteva/osm
uv run --no-project --python 3.12 --with ruff ruff check tools/watteva/osm
uv run --no-project --python 3.12 python -m tools.watteva.osm.benchmark ../archive/osm/*.sqlite3
```
