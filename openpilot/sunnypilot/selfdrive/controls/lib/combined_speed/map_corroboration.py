"""Map evidence for the combined speed arbiter: is there a mapped control ahead on this road, in our direction?

Reads the C3 OSM control databases (tools/rivpilot/osm, schema 5) through their read-only lookup. The databases
are not part of the build: they are copied to the device under OSM_CONTROLS_DIR by hand. Without one, or whenever
the lookup cannot answer, the evidence is UNKNOWN and the arbiter falls back to trusting the model.

The lookup runs on its own thread at LOOKUP_PERIOD_S from the newest GPS sample the planner hands in, so a cold
SQLite page or a long road walk never stalls the 20 Hz planner. The planner reads the latest evidence; anything
older than MAX_EVIDENCE_AGE_S, or from a sample that has gone stale, reads UNKNOWN. A failure inside the thread is
logged once and turns the map off for the drive: the arbiter then behaves as if there were no map.

Classification (`classify`, pure, replayed offline):
  - any candidate in control, passed_control or next_control that applies or has unresolved direction: CONTROL_AHEAD.
    A control passed within the lookup's retention window still counts, so a stop hold just past the line is kept.
  - status clear_mapped_road with no such candidate: EXCLUDED if the only control found was tagged for the opposite
    direction, else CLEAR.
  - status no_coverage inside a loaded database's extent: CLEAR. The compiler keeps road tiles only within
    PADDING_CELLS of a mapped control (at least 291 m, more than the lookup's 250 m maximum lookahead), so a
    position or a walk that leaves the retained tiles has no mapped control within the lookahead. Within
    EXTENT_MARGIN_CELLS of a database's edge this does not hold (the next state's controls are in another file), so
    it stays UNKNOWN there: copy every neighbouring state's database to the device.
  - everything else (no_road_match, ambiguous_match, ambiguous_fork, incomplete_road, no_coverage outside every
    extent): UNKNOWN.
"""
from __future__ import annotations

import math
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import MapEvidence

OSM_CONTROLS_DIR = Path("/data/media/0/rivpilot/osm")
PADDING_CELLS = 4  # tools/rivpilot/osm/build.py PADDING: tiles retained this many 0.001 degree cells around a control
EXTENT_MARGIN_CELLS = PADDING_CELLS  # this close to a database's edge, no_coverage says nothing about the next state
CELL_DEG = 0.001
METRES_PER_DEGREE_LAT = 111_195
LOOKUP_PERIOD_S = 0.5
MAX_EVIDENCE_AGE_S = 2.0  # s: older evidence reads UNKNOWN (24 m at 55 mph, inside the speed-based lookahead margin)
MAX_SAMPLE_AGE_S = 2.0  # s: a GPS sample this old is not looked up
MAX_HORIZONTAL_ACCURACY_M = 20.0
MAX_BEARING_ACCURACY_DEG = 20.0
MIN_BEARING_SPEED = 2.0  # m/s: below this the GPS bearing can flip; the last moving bearing is kept


@dataclass(frozen=True, slots=True)
class GpsSample:
  lat: float
  lon: float
  bearing_deg: float
  speed: float
  mono_time: float


@dataclass(frozen=True, slots=True)
class Evidence:
  kind: MapEvidence
  control_kind: str = ""
  distance_m: float = 0.0
  applies: bool | None = None
  mono_time: float = 0.0  # when the sample behind it was taken; 0 for UNKNOWN without a lookup
  status: str = ""  # the lookup's status value, for the log and replay (why an UNKNOWN is unknown)


UNKNOWN = Evidence(MapEvidence.UNKNOWN)


@dataclass(frozen=True, slots=True)
class Extent:
  """A database's tile extent in degrees, shrunk by the edge margin."""
  lon_min: float
  lon_max: float
  lat_min: float
  lat_max: float

  def contains(self, lat: float, lon: float) -> bool:
    return self.lon_min <= lon <= self.lon_max and self.lat_min <= lat <= self.lat_max


def read_extent(path: Path) -> Extent | None:
  with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
    row = db.execute("SELECT MIN(x), MAX(x), MIN(y), MAX(y) FROM tile").fetchone()
  if row is None or any(v is None for v in row):
    return None
  x_min, x_max, y_min, y_max = row
  m = EXTENT_MARGIN_CELLS
  # tile x, y are floor(lon / CELL_DEG), floor(lat / CELL_DEG); the max cell spans up to (max + 1) * CELL_DEG
  return Extent((x_min + m) * CELL_DEG, (x_max + 1 - m) * CELL_DEG, (y_min + m) * CELL_DEG, (y_max + 1 - m) * CELL_DEG)


def classify(result, inside_extent: bool = False) -> Evidence:
  """Pure classification of a tools.rivpilot.osm.lookup.LookupResult; `inside_extent`: the queried position is
  inside a loaded database's extent, away from its edges."""
  status = str(result.status.value)
  candidates = [c for c in (result.control, result.passed_control, result.next_control) if c is not None and c.applies is not False]
  if candidates:
    nearest = min(candidates, key=lambda c: abs(c.distance_m))
    return Evidence(MapEvidence.CONTROL_AHEAD, nearest.kind, float(nearest.distance_m), nearest.applies, status=status)
  if status == "clear_mapped_road" or (status == "no_coverage" and inside_extent):
    if result.excluded is not None:
      return Evidence(MapEvidence.EXCLUDED, result.excluded.kind, float(result.excluded.distance_m), False, status=status)
    return Evidence(MapEvidence.CLEAR, status=status)
  return Evidence(MapEvidence.UNKNOWN, status=status)


def find_databases(directory: Path = OSM_CONTROLS_DIR) -> list[Path]:
  try:
    return sorted(p for p in directory.glob("*.sqlite3") if p.is_file())
  except OSError:
    return []


def open_lookup(paths: Iterable[Path]) -> Callable[[GpsSample], Evidence] | None:
  """Open the databases; returns a lookup callable, or None when there is nothing usable."""
  from tools.rivpilot.osm.lookup import ControlMap, lookup_across

  maps = []
  extents = []
  for path in paths:
    try:
      maps.append(ControlMap(path))
      extent = read_extent(path)
      if extent is not None:
        extents.append(extent)
    except Exception:
      cloudlog.exception(f"combined speed: cannot open OSM controls {path}")
  if not maps:
    return None

  def lookup(sample: GpsSample) -> Evidence:
    result = lookup_across(maps, sample.lat, sample.lon, sample.bearing_deg, sample.speed)
    evidence = classify(result, any(e.contains(sample.lat, sample.lon) for e in extents))
    return Evidence(evidence.kind, evidence.control_kind, evidence.distance_m, evidence.applies, sample.mono_time, evidence.status)

  return lookup


class MapCorroboration:
  """Latest-sample-in, latest-evidence-out, with the lookup on a daemon thread.

  `lookup` is injectable for tests and replay; `clock` is the monotonic clock the sample times refer to.
  """

  def __init__(self, lookup: Callable[[GpsSample], Evidence] | None, clock: Callable[[], float] = time.monotonic,
               start_thread: bool = True):
    self._lookup = lookup
    self._clock = clock
    self._lock = threading.Lock()
    self._wake = threading.Event()
    self._stop = threading.Event()
    self._sample: GpsSample | None = None
    self._evidence = UNKNOWN
    self._definite: Evidence | None = None
    self._failed = False
    self._last_bearing: float | None = None
    self._thread: threading.Thread | None = None
    if lookup is not None and start_thread:
      self._thread = threading.Thread(target=self._run, name="rivpilot_map_corroboration", daemon=True)
      self._thread.start()

  @classmethod
  def from_directory(cls, directory: Path = OSM_CONTROLS_DIR) -> MapCorroboration:
    paths = find_databases(directory)
    lookup = open_lookup(paths) if paths else None
    if lookup is None:
      cloudlog.warning(f"combined speed: no OSM controls database in {directory}; map gate off, model trusted")
    else:
      cloudlog.info(f"combined speed: OSM controls from {[p.name for p in paths]}")
    return cls(lookup)

  @property
  def available(self) -> bool:
    return self._lookup is not None and not self._failed

  def submit(self, lat: float, lon: float, bearing_deg: float, speed: float, horizontal_accuracy_m: float,
             bearing_accuracy_deg: float, has_fix: bool, mono_time: float) -> None:
    """The planner's view of the newest GPS fix; unusable fixes clear the sample so stale evidence expires."""
    usable = (has_fix and all(math.isfinite(v) for v in (lat, lon, bearing_deg, speed, horizontal_accuracy_m))
              and 0 < horizontal_accuracy_m <= MAX_HORIZONTAL_ACCURACY_M and -90 < lat < 90 and -180 <= lon <= 180)
    if not usable:
      with self._lock:
        self._sample = None
      return
    if speed >= MIN_BEARING_SPEED and math.isfinite(bearing_accuracy_deg) and 0 <= bearing_accuracy_deg <= MAX_BEARING_ACCURACY_DEG:
      self._last_bearing = float(bearing_deg) % 360.0
    if self._last_bearing is None:
      with self._lock:
        self._sample = None
      return
    with self._lock:
      self._sample = GpsSample(float(lat), float(lon), self._last_bearing, max(0.0, float(speed)), float(mono_time))
    self._wake.set()

  def evidence(self, now: float | None = None) -> Evidence:
    """The latest evidence; a definite answer (control ahead, clear, excluded) holds through unknown lookups for
    MAX_EVIDENCE_AGE_S, so one lookup period that cannot match the road does not open or shut the gate by itself."""
    now = self._clock() if now is None else now
    with self._lock:
      evidence, definite = self._evidence, self._definite
    if evidence.kind is MapEvidence.UNKNOWN and definite is not None and now - definite.mono_time <= MAX_EVIDENCE_AGE_S:
      return Evidence(definite.kind, definite.control_kind, definite.distance_m, definite.applies, definite.mono_time,
                      f"held:{evidence.status}")
    if evidence.kind is MapEvidence.UNKNOWN:
      return evidence
    if now - evidence.mono_time > MAX_EVIDENCE_AGE_S:
      return Evidence(MapEvidence.UNKNOWN, status="stale_evidence")
    return evidence

  def step(self) -> None:
    """One lookup of the newest sample; the thread calls this, replay and tests call it directly."""
    if self._lookup is None or self._failed:
      return
    with self._lock:
      sample = self._sample
    now = self._clock()
    if sample is None or now - sample.mono_time > MAX_SAMPLE_AGE_S:
      evidence = Evidence(MapEvidence.UNKNOWN, status="no_fix" if sample is None else "stale_fix")
    else:
      try:
        evidence = self._lookup(sample)
      except Exception:
        cloudlog.exception("combined speed: OSM lookup failed; map gate off for this drive")
        self._failed = True
        evidence = UNKNOWN
    with self._lock:
      self._evidence = evidence
      if evidence.kind is not MapEvidence.UNKNOWN:
        self._definite = evidence

  def _run(self) -> None:
    while not self._stop.is_set():
      self._wake.wait(LOOKUP_PERIOD_S)
      self._wake.clear()
      self.step()
      # one lookup per period: the planner submits at 20 Hz
      self._stop.wait(LOOKUP_PERIOD_S)

  def close(self) -> None:
    self._stop.set()
    self._wake.set()
