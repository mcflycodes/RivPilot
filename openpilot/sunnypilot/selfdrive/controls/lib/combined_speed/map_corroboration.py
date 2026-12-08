"""Map evidence for the combined speed arbiter: is there a mapped control ahead on this road, in our direction?

Reads the C3 OSM control databases (tools/rivpilot/osm, schema 5) through their read-only lookup. The databases
are not part of the build: they are copied to the device under OSM_CONTROLS_DIR by hand. Without one, or whenever
the lookup cannot answer, the evidence is UNKNOWN and the arbiter falls back to trusting the model.

The lookup runs on its own thread at LOOKUP_PERIOD_S from the newest GPS sample the planner hands in, so a cold
SQLite page or a long road walk never stalls the 20 Hz planner. The databases are opened on that thread (SQLite
connections belong to the thread that made them), after the planner has been constructed. The planner reads the
latest evidence; anything older than MAX_EVIDENCE_AGE_S, or from a sample that has gone stale, reads UNKNOWN. A
failure inside the thread is logged once and turns the map off for the drive: the arbiter then behaves as if there
were no map, and `available` says so.

The horizon the lookup is asked to cover is the comfortable stopping distance at the current speed plus the
distance covered during the whole delay budget (`stopping_horizon_m`), so a control the model should stop for is in
range before the model starts planning the stop.

Classification (`classify`, pure, replayed offline):
  - any candidate in control, passed_control or next_control that applies or has unresolved direction: CONTROL_AHEAD.
    A control passed within the lookup's retention window still counts, so a stop hold just past the line is kept.
  - status clear_mapped_road with no such candidate: EXCLUDED if the only control found was tagged for the opposite
    direction, else CLEAR.
  - status no_coverage with `walked_m` set: the walk reached a tile the compiler dropped although the extract has
    roads there (its coverage bitmap says so). The compiler keeps road tiles only within four cells of a mapped
    control, at least PADDING_GUARANTEE_M, so such a tile proves there is no mapped control within that distance of
    where the walk left: CLEAR when walked_m + PADDING_GUARANTEE_M covers the horizon and the position is at least a
    horizon inside the extract's bounds (a neighbouring state's controls are in another file), else UNKNOWN. A
    walk that leaves the extract itself, or a position outside it (walked_m None), is UNKNOWN.
  - everything else (no_road_match, ambiguous_match, ambiguous_fork, incomplete_road): UNKNOWN.

The travel bearing comes from the GPS while moving with a good bearing accuracy. While stopped, or with a poor
bearing, the last good bearing is kept only while the truck has not moved more than BEARING_MAX_DISPLACEMENT_M from
where it was taken and it is younger than BEARING_MAX_AGE_S; after a turn at a crawl there is no bearing and the
evidence is UNKNOWN, never a clear answer for the wrong direction.
"""
from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.arbiter import ENTER_CONFIRM_FRAMES, MapEvidence

OSM_CONTROLS_DIR = Path("/data/media/0/rivpilot/osm")
PADDING_GUARANTEE_M = 291.0  # tools/rivpilot/osm/build.py PADDING: tiles kept four cells around a control, at least this far
LOOKUP_PERIOD_S = 0.5
MAX_EVIDENCE_AGE_S = 2.0  # s: older evidence reads UNKNOWN
MAX_SAMPLE_AGE_S = 2.0  # s: a GPS sample this old is not looked up
MAX_HORIZONTAL_ACCURACY_M = 20.0
MAX_BEARING_ACCURACY_DEG = 20.0
MIN_BEARING_SPEED = 2.0  # m/s: below this the GPS bearing can flip; the last moving bearing is kept
BEARING_MAX_AGE_S = 60.0  # s: a kept bearing older than this is not used
BEARING_MAX_DISPLACEMENT_M = 25.0  # m moved since the kept bearing was taken (a turn at a crawl): not used
METRES_PER_DEGREE_LAT = 111_195.0
# --- the stopping horizon ------------------------------------------------------------------------------------------------
COMFORT_DECEL = 1.2  # m/s^2: the stop the model should be allowed to make
PLANNER_DT = 0.05  # s, the 20 Hz planner frame
EASING_JERK = 1.0  # m/s^3, longitudinal_planner.MODEL_SWITCH_JERK: the model's braking is eased in at this rate
ACTUATOR_DELAY_S = 1.0  # s: from the planner's request to the brakes acting
DELAY_BUDGET_S = LOOKUP_PERIOD_S + MAX_EVIDENCE_AGE_S + ENTER_CONFIRM_FRAMES * PLANNER_DT + COMFORT_DECEL / EASING_JERK + ACTUATOR_DELAY_S
HORIZON_FACTOR = 1.1  # 10 % on top ...
HORIZON_MARGIN_M = 25.0  # ... and a fixed margin, for GPS and map-matching error
MIN_HORIZON_M = 60.0
MAX_HORIZON_M = 1000.0  # tools/rivpilot/osm/lookup.py MAX_LOOKAHEAD_M


def stopping_horizon_m(speed: float) -> float:
  """How far ahead the map has to be known for a stop at COMFORT_DECEL, decided after the whole delay budget."""
  v = max(0.0, speed)
  horizon = HORIZON_FACTOR * (v * v / (2 * COMFORT_DECEL) + v * DELAY_BUDGET_S) + HORIZON_MARGIN_M
  return min(MAX_HORIZON_M, max(MIN_HORIZON_M, horizon))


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
  horizon_m: float = 0.0  # the horizon the lookup covered


UNKNOWN = Evidence(MapEvidence.UNKNOWN)
Lookup = Callable[[GpsSample], Evidence]


@dataclass(frozen=True, slots=True)
class Bounds:
  """An extract's road-edge bounds in degrees."""
  lon_min: float
  lon_max: float
  lat_min: float
  lat_max: float

  def inside_by(self, lat: float, lon: float, margin_m: float) -> bool:
    """The position is at least margin_m inside every edge."""
    lat_margin = margin_m / METRES_PER_DEGREE_LAT
    lon_margin = margin_m / (METRES_PER_DEGREE_LAT * max(0.2, math.cos(math.radians(lat))))
    return (self.lat_min + lat_margin <= lat <= self.lat_max - lat_margin
            and self.lon_min + lon_margin <= lon <= self.lon_max - lon_margin)


def classify(result, horizon_m: float = MIN_HORIZON_M, coverage_proven: bool = False) -> Evidence:
  """Pure classification of a tools.rivpilot.osm.lookup.LookupResult. `coverage_proven`: the position is at least
  the horizon inside an extract's bounds, so a walk off the retained tiles is a statement about this extract."""
  status = str(result.status.value)
  candidates = [c for c in (result.control, result.passed_control, result.next_control) if c is not None and c.applies is not False]
  if candidates:
    nearest = min(candidates, key=lambda c: abs(c.distance_m))
    return Evidence(MapEvidence.CONTROL_AHEAD, nearest.kind, float(nearest.distance_m), nearest.applies, status=status, horizon_m=horizon_m)
  walked = getattr(result, "walked_m", None)
  proven_clear = (status == "no_coverage" and coverage_proven and walked is not None and walked + PADDING_GUARANTEE_M >= horizon_m)
  if status == "clear_mapped_road" or proven_clear:
    if result.excluded is not None:
      return Evidence(MapEvidence.EXCLUDED, result.excluded.kind, float(result.excluded.distance_m), False, status=status, horizon_m=horizon_m)
    return Evidence(MapEvidence.CLEAR, status=status, horizon_m=horizon_m)
  return Evidence(MapEvidence.UNKNOWN, status=status, horizon_m=horizon_m)


def find_databases(directory: Path = OSM_CONTROLS_DIR) -> list[Path]:
  try:
    return sorted(p for p in directory.glob("*.sqlite3") if p.is_file())
  except OSError:
    return []


def open_lookup(paths: Iterable[Path]) -> Lookup | None:
  """Open the databases on the calling thread; returns a lookup callable for that thread, or None when nothing is
  usable."""
  from tools.rivpilot.osm.lookup import ControlMap, lookup_across

  maps = []
  bounds = []
  for path in paths:
    try:
      control_map = ControlMap(path)
    except Exception:
      cloudlog.exception(f"combined speed: cannot open OSM controls {path}")
      continue
    maps.append(control_map)
    b = control_map.bounds_deg
    if b is not None:
      bounds.append(Bounds(*b))
  if not maps:
    return None

  def lookup(sample: GpsSample) -> Evidence:
    horizon = stopping_horizon_m(sample.speed)
    result = lookup_across(maps, sample.lat, sample.lon, sample.bearing_deg, sample.speed, lookahead_m=horizon)
    proven = any(b.inside_by(sample.lat, sample.lon, horizon) for b in bounds)
    evidence = classify(result, horizon, proven)
    return Evidence(evidence.kind, evidence.control_kind, evidence.distance_m, evidence.applies, sample.mono_time, evidence.status, horizon)

  return lookup


def directory_opener(directory: Path = OSM_CONTROLS_DIR) -> Callable[[], Lookup | None]:
  def opener() -> Lookup | None:
    paths = find_databases(directory)
    lookup = open_lookup(paths) if paths else None
    if lookup is None:
      cloudlog.warning(f"combined speed: no OSM controls database in {directory}; map gate off, model trusted")
    else:
      cloudlog.info(f"combined speed: OSM controls from {[p.name for p in paths]}")
    return lookup
  return opener


@dataclass(frozen=True, slots=True)
class _Bearing:
  deg: float
  lat: float
  lon: float
  mono_time: float


class MapCorroboration:
  """Latest-sample-in, latest-evidence-out, with the lookup on a daemon thread.

  Give either `lookup`, a callable usable on the calling thread (tests, replay), or `opener`, which the worker thread
  calls once to open the databases on itself (the device). With `start_thread` False the caller drives `step()`.
  `clock` is the monotonic clock the sample times refer to.
  """

  def __init__(self, lookup: Lookup | None = None, *, opener: Callable[[], Lookup | None] | None = None,
               clock: Callable[[], float] = time.monotonic, start_thread: bool = True):
    self._lookup = lookup
    self._opener = opener
    self._opened = opener is None
    self._clock = clock
    self._lock = threading.Lock()
    self._wake = threading.Event()
    self._stop = threading.Event()
    self._sample: GpsSample | None = None
    self._sample_status = "no_fix"
    self._evidence = UNKNOWN
    self._definite: Evidence | None = None
    self._failed = False
    self._bearing: _Bearing | None = None
    self._thread: threading.Thread | None = None
    if (lookup is not None or opener is not None) and start_thread:
      self._thread = threading.Thread(target=self._run, name="rivpilot_map_corroboration", daemon=True)
      self._thread.start()

  @classmethod
  def from_directory(cls, directory: Path = OSM_CONTROLS_DIR) -> MapCorroboration:
    """The device: nothing is opened here; the worker thread opens the databases."""
    return cls(opener=directory_opener(directory))

  @property
  def available(self) -> bool:
    """A database is open on a live worker (or a caller-driven lookup) and has not failed."""
    if self._failed:
      return False
    if self._thread is not None and not self._thread.is_alive():
      return False
    return self._lookup is not None

  def submit(self, lat: float, lon: float, bearing_deg: float, speed: float, horizontal_accuracy_m: float,
             bearing_accuracy_deg: float, has_fix: bool, mono_time: float) -> None:
    """The planner's view of the newest GPS fix; unusable fixes clear the sample so stale evidence expires."""
    usable = (has_fix and all(math.isfinite(v) for v in (lat, lon, bearing_deg, speed, horizontal_accuracy_m))
              and 0 < horizontal_accuracy_m <= MAX_HORIZONTAL_ACCURACY_M and -90 < lat < 90 and -180 <= lon <= 180)
    if not usable:
      self._clear_sample("no_fix")
      return
    if speed >= MIN_BEARING_SPEED and math.isfinite(bearing_accuracy_deg) and 0 <= bearing_accuracy_deg <= MAX_BEARING_ACCURACY_DEG:
      self._bearing = _Bearing(float(bearing_deg) % 360.0, float(lat), float(lon), float(mono_time))
    bearing = self._bearing
    if bearing is None:
      self._clear_sample("no_bearing")
      return
    if mono_time - bearing.mono_time > BEARING_MAX_AGE_S or _displacement_m(bearing.lat, bearing.lon, lat, lon) > BEARING_MAX_DISPLACEMENT_M:
      self._bearing = None
      self._clear_sample("bearing_stale")
      return
    with self._lock:
      self._sample = GpsSample(float(lat), float(lon), bearing.deg, max(0.0, float(speed)), float(mono_time))
    self._wake.set()

  def _clear_sample(self, status: str) -> None:
    with self._lock:
      self._sample = None
      self._sample_status = status

  def evidence(self, now: float | None = None) -> Evidence:
    """The latest evidence; a definite answer (control ahead, clear, excluded) holds through unknown lookups for
    MAX_EVIDENCE_AGE_S, so one lookup period that cannot match the road does not open or shut the gate by itself."""
    now = self._clock() if now is None else now
    with self._lock:
      evidence, definite = self._evidence, self._definite
    if evidence.kind is MapEvidence.UNKNOWN and definite is not None and now - definite.mono_time <= MAX_EVIDENCE_AGE_S:
      return Evidence(definite.kind, definite.control_kind, definite.distance_m, definite.applies, definite.mono_time,
                      f"held:{evidence.status}", definite.horizon_m)
    if evidence.kind is MapEvidence.UNKNOWN:
      return evidence
    if now - evidence.mono_time > MAX_EVIDENCE_AGE_S:
      return Evidence(MapEvidence.UNKNOWN, status="stale_evidence")
    return evidence

  def _open(self) -> None:
    """Open the databases on the current thread, once."""
    if self._opened:
      return
    self._opened = True
    try:
      self._lookup = self._opener() if self._opener is not None else None
    except Exception:
      cloudlog.exception("combined speed: opening the OSM controls failed; map gate off for this drive")
      self._failed = True

  def step(self) -> None:
    """One lookup of the newest sample; the thread calls this, replay and tests call it directly."""
    self._open()
    if self._lookup is None or self._failed:
      return
    with self._lock:
      sample, sample_status = self._sample, self._sample_status
    now = self._clock()
    if sample is None or now - sample.mono_time > MAX_SAMPLE_AGE_S:
      evidence = Evidence(MapEvidence.UNKNOWN, status=sample_status if sample is None else "stale_fix")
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
    self._open()
    while not self._stop.is_set() and self._lookup is not None and not self._failed:
      self._wake.wait(LOOKUP_PERIOD_S)
      self._wake.clear()
      self.step()
      # one lookup per period: the planner submits at 20 Hz
      self._stop.wait(LOOKUP_PERIOD_S)

  def close(self) -> None:
    self._stop.set()
    self._wake.set()


def _displacement_m(lat0: float, lon0: float, lat1: float, lon1: float) -> float:
  return math.hypot((lat1 - lat0) * METRES_PER_DEGREE_LAT, (lon1 - lon0) * METRES_PER_DEGREE_LAT * math.cos(math.radians(lat0)))
