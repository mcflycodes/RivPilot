# Automatic control maps

Control maps are distinct from the speed-limit maps. `control_map_manager` starts
with the device, saves only its latest accurate GPS fix locally (at most once a
minute), and provisions a map while parked with unmetered connectivity. No map
seed, country selection, API key, account, subscription or owner-built database
is required. The initial drive can have UNKNOWN map evidence until the first
parked download/compile completes. A fix up to seven days old can seed that work.

## Source and design

Use [Geofabrik's worldwide extract index](https://download.geofabrik.de/index-v1.json)
to select the smallest containing regional polygon (hierarchy breaks ties). Fetch its PBF and published
MD5 over HTTPS from `download.geofabrik.de`. MD5 detects transfer/snapshot mismatch;
HTTPS authenticates the provider. This does not defend against a compromised
provider or malicious OSM edits. We do not send GPS coordinates to a service:
selection happens locally; the provider sees requests for named regional files.
The private local position, index, source and catalog are not uploaded by this
feature. Existing device logging policy is unchanged.

The existing compiler produces the schema-6 control map and version-2 PR39
junction extension. It retains a half-degree window, aligned on a quarter-degree
grid with overlap. This is roughly 55 km north/south; east/west shrinks with
latitude. Compilation reads the whole extract but only stores local road/control
geometry. A surrounding margin preserves control inference topology. Published
coverage is clipped to full interior cells of both the window and the source
polygon; polygon edges and holes cannot prove clear. Junction ways crossing the
retained coverage boundary are incomplete. A border or truncated horizon remains
UNKNOWN. The unchanged directed lookup, not a geographic bounding box, determines
whether the road ahead is known.

A cached source PBF can compile another window in the same region without another
large download for 14 days. Three compiled windows are retained, newest installs
first, subject to a byte budget. At the next parked opportunity a new position
outside the cached windows automatically requests its containing region. There is
no route prediction, navigation dependency, per-road list, or onroad fetching.
Consequently a long trip beyond cached coverage becomes UNKNOWN until a parked
update. Regions not supplied by Geofabrik or exceeding the resource budget also
remain UNKNOWN; this is not a guarantee of universal offline coverage.

### Why not reuse mapd files?

Sunnypilot's `mapd_manager.py` starts pfeiferj mapd v1.12.0 and passes GPS through
`LastGPSPosition`. Country/state downloads are manually selected and come from
`map-data.pfeifer.dev`. The pinned upstream
[offline schema](https://github.com/pfeiferj/mapd/blob/v1.12.0/offline.capnp) stores
coordinates, names and speed attributes but no control-node tags, highway class,
node IDs or junction topology. Its
[compiler](https://github.com/pfeiferj/mapd/blob/v1.12.0/generate_offline.go) drops
those fields. Reconstructing control clearance from it would be unsound. We reuse
the existing GPS message, manager lifecycle, local OSM compiler and read-only
lookup instead. We also avoid public Overpass as a production backend, consistent
with its [operator guidance](https://dev.overpass-api.de/overpass-doc/en/preface/commons.html).

## Integrity, freshness and publication

- Validate the provider checksum before compiling. A provider update between the
  checksum and PBF download fails closed and waits for a later attempt.
- Validate SQLite `quick_check`, control schema version, junction extension/count,
  runtime constructor and source replication timestamp; missing, future or expired
  timestamps are rejected. The source date, not download time, controls age.
- Name each immutable database by its SHA-256. Fsync it before atomically replacing
  the fsynced catalog. Keep the old catalog on failure; remove old databases only
  after commit. Interrupted staging/orphan files are cleaned at an offroad attempt.
- The planner opens one verified catalog snapshot per drive, with a SHA-256 check
  before opening each file. It never reloads or swaps onroad. Expiry is checked on
  each lookup: at 30 days old, the map becomes UNKNOWN, including during a drive.
  Expired clearance is not held through the transition. Refresh starts at 14 days.
- The always-running supervisor monitors fresh `deviceState` and Params. Work
  requires offroad state and unmetered connectivity; ignition, lost state or a
  metered/disconnected network clears permission and kills the worker process
  group, including its compiler. The worker additionally checks offroad Params
  before each network read and publication. Like other managed processes, shutdown
  is reactive to the published ignition state; it cannot retract bytes already in
  the kernel/network or make the ignition signal atomic with a filesystem rename.

## Budgets on comma four

| Resource | Hard/configured bound |
|---|---|
| Source transfer | One attempt per 24 h, up to 2 GiB, persisted across reboots |
| Index / checksum | 8 MiB index at most weekly when needed; 1 KiB checksum |
| Retry | At most one attempt per 6 h; no tight retry loops |
| Retained source | One PBF, up to 2 GiB; reused for nearby windows |
| Compiled cache | Up to three databases, 4 GiB total, 2 GiB per database |
| Compiler work | 6 GiB staging watchdog, checked every 250 ms |
| Compiler process | 2 GiB address space, 2 GiB per output file, 1 CPU-hour, 2 h elapsed |
| Free disk reserve | Require 7 GiB free to start; abort compiler below 1 GiB free |

The managed peak target is 12 GiB (cache + source + staging), with a small watchdog
sampling overshoot possible; it is not a filesystem quota. Most local windows are
much smaller, but dense regions can hit limits. Work is low-priority and offroad.
Downloads occur only on unmetered connections. Regional source downloads are the
cost of avoiding a separate hosted tile service; they can still be large. A
partial interrupted transfer is discarded, not resumed; the daily cap persists.
A short parking interval or repeated disconnects can delay availability.

## Driver behavior, installation and limitations

Both HUDs show amber `MAP ?` whenever combined speed is engaged with UNKNOWN map
evidence, independently of a model slowdown request. The existing strict-stop
`NO MAP` warning has precedence. The offroad alert reports pending/unavailable
provisioning and its failure category. `status.json` holds a local diagnostic;
it is not driving evidence. No clearance is synthesized from a ready download.
No arbiter, guard/telemetry, speed-limit, acceleration-limit or lateral policy is
changed. In particular, UNKNOWN still follows the existing model-authority policy.

A release must include the manager, compiler/lookup modules and the pinned osmium
ARM wheel plus its bundled libraries. The ARM prebuilt workflow vendors the
hash-checked CPython 3.12 wheel and tests importing it with the AGNOS Python. Source
installs get the same version from `uv.lock`. The comma does not install packages
or run a C compiler at startup. At install time the user needs **no data seed**:
obtain one good GPS fix, then leave the device powered and parked on unmetered
internet with free storage until provisioning completes. Correct UTC time is
required. This PR does not deploy to a device or replace parked-device validation.

The regional index and PBF are independently published; provider boundary changes
and OSM omissions remain data-quality risks. The map has no live light phase,
construction state or guaranteed complete stop tagging. Data older than 30 days,
unknown junction priority, missing road geometry, unsupported schemas and failed
integrity checks cannot authorize CLEAR. The current planar road lookup is also
conservative around the date line. Large/dense extracts, prolonged parking needs,
provider outages and OSM errors remain explicit limitations, not silent clearance.

Data is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright),
licensed under the **Open Database Licence (ODbL)**; regional extracts are supplied
by **Geofabrik**. The compiled databases are derived OSM databases and retain the
attribution metadata. Redistributors must preserve attribution and satisfy ODbL
share-alike/source obligations. No map data or personal drive data is committed to
the repository or required by CI. CI compiles small synthetic PBF fixtures using
published binary wheels on ordinary free GitHub runners.
