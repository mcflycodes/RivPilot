"""Offroad control-map provisioning. OSM data © OpenStreetMap contributors, ODbL.

Geofabrik supplies complete regional PBF extracts over HTTPS. Never infer coverage
from the region polygon: only the existing directed road lookup can prove it.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import resource
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from tools.rivpilot.osm.junctions import JUNCTION_VERSION, JunctionIndex
from tools.rivpilot.osm.lookup import SCHEMA_VERSION, ControlMap

ROOT = Path('/data/media/0/rivpilot/osm')
INDEX_URL = 'https://download.geofabrik.de/index-v1.json'
DAY = 86400
REFRESH_AGE = 14 * DAY
MAX_AGE = 30 * DAY
MAX_POSITION_AGE = 7 * DAY
MIB = 1024 * 1024
MAX_SOURCE = 1024 * MIB
RETAIN_SOURCE = 512 * MIB
MAX_DATABASE = 512 * MIB
# Sparse indexes reserve more address space than resident RAM (Colorado measured
# 2.79 GiB virtual / 1.0 GiB RSS). Bound resident use separately below.
COMPILE_MAX_AS = 6144 * MIB
COMPILE_MAX_RSS = 1536 * MIB
# Cumulative thermal pause budget per attempt; cooling cannot extend it indefinitely.
COMPILE_MAX_PAUSE = 10 * 60
CACHE_BUDGET = 1024 * MIB
WORK_BUDGET = 2048 * MIB
MIN_FREE = 1024 * MIB
MAX_REGIONS = 3
RETRY_DELAY = 6 * 3600
CATALOG_VERSION = 1


class Unavailable(ValueError):
  pass


class CompileDeferred(Unavailable):
  """No compiler started: retry at the next ignition cycle or after the six-hour gate."""


def read_json(path: Path) -> dict:
  try:
    if path.stat().st_size > 8 * MIB:
      return {}
    value = json.loads(path.read_text())
    return value if isinstance(value, dict) else {}
  except (OSError, ValueError):
    return {}


def atomic_json(path: Path, data: dict, allowed: Callable[[], bool]) -> None:
  check_offroad(allowed)
  temporary = path.with_suffix('.pending')
  with temporary.open('w') as f:
    json.dump(data, f, separators=(',', ':'), allow_nan=False)
    f.flush()
    os.fsync(f.fileno())
  check_offroad(allowed)
  temporary.replace(path)
  fsync_dir(path.parent)


def fsync_dir(path: Path) -> None:
  fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
  try:
    os.fsync(fd)
  finally:
    os.close(fd)


def check_offroad(allowed: Callable[[], bool]) -> None:
  if not allowed():
    raise Unavailable('onroad_or_state_unavailable')


def reclaimable_logs(path: Path) -> int:
  """Read-only estimate; loggerd alone rotates routes. Never credit protected data."""
  from openpilot.system.loggerd import deleter
  total = 0
  try:
    root = Path(deleter.Paths.log_root())
    device = path.stat().st_dev
    if root.stat().st_dev != device:
      return 0
    directories = deleter.listdir_by_creation(str(root))
    preserved = deleter.get_preserved_segments(directories)
    for name in directories:
      route = root / name
      if name in deleter.DELETE_LAST or name in preserved or not re.fullmatch(r'.+--[0-9]+', name) or route.is_symlink():
        continue
      try:
        files = list(route.iterdir())
        if any(f.name.endswith('.lock') for f in files):
          continue
        # Route files are flat. Do not count symlinks, hardlinks, nested mounts,
        # sparse holes or files whose removal would not free this filesystem.
        size = 0
        for file in files:
          stat = file.lstat()
          if file.is_file() and not file.is_symlink() and stat.st_dev == device and stat.st_nlink == 1:
            size += stat.st_blocks * 512
        if not any(f.name.endswith('.lock') for f in route.iterdir()):
          total += size
      except OSError:
        continue
  except OSError:
    return 0
  return total


def check_capacity(path: Path, growth: int) -> None:
  from openpilot.system.loggerd import deleter
  stats = os.statvfs(path)
  floor = max(deleter.MIN_BYTES, math.ceil(stats.f_blocks * stats.f_frsize * deleter.MIN_PERCENT / 100))
  available = stats.f_bavail * stats.f_frsize
  if available < floor + MIN_FREE + growth and available + reclaimable_logs(path) < floor + MIN_FREE + growth:
    raise Unavailable('insufficient_space_above_log_reserve')
  check_space(path)


def check_space(path: Path, growth: int = 0) -> None:
  # Hard guard never credits future deletions or the percentage floor. Abort if
  # loggerd lags; the safety margin also absorbs compiler watchdog write bursts.
  from openpilot.system.loggerd.deleter import MIN_BYTES
  stats = os.statvfs(path)
  if stats.f_bavail * stats.f_frsize < MIN_BYTES + MIN_FREE + growth:
    raise Unavailable('insufficient_space_above_log_reserve')


def staging_budget(source_size: int) -> int:
  if not 0 < source_size <= MAX_SOURCE:
    raise Unavailable('source_size_budget')
  return min(WORK_BUDGET, max(16 * MIB, source_size * 2))


def covers_position(root: Path, position: dict, now: float) -> bool:
  from tools.rivpilot.osm.lookup import CELL, E7
  try:
    lat, lon = position['lat'], position['lon']
    if not all(math.isfinite(x) for x in (lat, lon)):
      return False
    for entry in verified_entries(root, now):
      with ControlMap(entry['path']) as controls:
        if controls.in_extract(math.floor(lon * E7 / CELL), math.floor(lat * E7 / CELL)):
          return True
  except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
    pass
  return False


def digest(path: Path, algorithm: str = 'sha256') -> str:
  h = hashlib.new(algorithm)
  with path.open('rb') as f:
    for data in iter(lambda: f.read(MIB), b''):
      h.update(data)
  return h.hexdigest()


def source_time(value: str) -> float:
  timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
  if timestamp.tzinfo is None:
    raise Unavailable('source_timestamp_without_timezone')
  return timestamp.timestamp()


def validate_database(path: Path, now: float) -> float:
  if not 0 < path.stat().st_size <= MAX_DATABASE:
    raise Unavailable('database_size')
  with contextlib.closing(sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True)) as db:
    if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
      raise Unavailable('database_integrity')
    if db.execute('PRAGMA user_version').fetchone() != (SCHEMA_VERSION,):
      raise Unavailable('database_schema')
    if not JunctionIndex(db).available:
      raise Unavailable('junction_schema_or_count')
    metadata = dict(db.execute('SELECT key, value FROM metadata'))
    timestamp = source_time(metadata.get('replication_timestamp', ''))
    if not 0 <= now - timestamp < MAX_AGE:
      raise Unavailable('source_expired_or_future')
    # Constructor checks the runtime schema, not just a publisher's version claim.
    with ControlMap(path):
      pass
    return timestamp


def verified_entries(root: Path = ROOT, now: float | None = None) -> list[dict]:
  """Immutable snapshot for one drive. Unmanifested, corrupt or stale files are UNKNOWN."""
  now = time.time() if now is None else now  # noqa: TID251 - persisted OSM timestamps use UTC epoch time
  catalog = read_json(root / 'catalog.json')
  if catalog.get('version') != CATALOG_VERSION or not isinstance(catalog.get('regions'), list):
    return []
  result = []
  for entry in catalog['regions'][:MAX_REGIONS]:
    try:
      sha = entry['sha256']
      if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
        continue
      path = root / f'{sha}.sqlite3'
      if entry['schema'] != SCHEMA_VERSION or entry['junction_version'] != JUNCTION_VERSION:
        continue
      if path.is_symlink() or digest(path) != sha:
        continue
      if not isinstance(entry['id'], str) or not isinstance(entry['bounds'], list) or len(entry['bounds']) != 4:
        continue
      if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in entry['bounds']):
        continue
      if entry['size'] != path.stat().st_size or not isinstance(entry['installed'], (int, float)):
        continue
      timestamp = validate_database(path, now)
      if timestamp != entry['source_time']:
        continue
      result.append({**entry, 'path': path, 'expires': timestamp + MAX_AGE})
    except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
      continue
  return result


def _ring_contains(ring: list, lat: float, lon: float) -> bool:
  # Unwrap around the query to handle polygons straddling the date line.
  points = [(((float(x) - lon + 180) % 360) - 180, float(y) - lat) for x, y, *_ in ring]
  inside = False
  for (ax, ay), (bx, by) in zip(points, points[1:], strict=False):
    if (ay > 0) != (by > 0) and ax + (bx - ax) * -ay / (by - ay) > 0:
      inside = not inside
  return inside


def contains(geometry: dict, lat: float, lon: float) -> bool:
  polygons = geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [geometry['coordinates']]
  return any(_ring_contains(poly[0], lat, lon) and not any(_ring_contains(hole, lat, lon) for hole in poly[1:]) for poly in polygons)


def select_region(index: dict, lat: float, lon: float) -> dict:
  """Smallest containing polygon, hierarchy/ID ties; no country or road whitelist."""
  features = {f['properties']['id']: f for f in index['features']}

  def depth(feature: dict) -> int:
    seen = set()
    parent = feature['properties'].get('parent')
    while parent in features and parent not in seen:
      seen.add(parent)
      parent = features[parent]['properties'].get('parent')
    return len(seen)

  candidates = [f for f in features.values() if f['properties'].get('urls', {}).get('pbf') and contains(f['geometry'], lat, lon)]
  if not candidates:
    raise Unavailable('no_extract_for_position')
  def area(feature: dict) -> float:
    geometry = feature['geometry']
    polygons = geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [geometry['coordinates']]
    total = 0.
    for polygon in polygons:
      for i, ring in enumerate(polygon):
        # Shift longitudes around the query for polygons crossing the date line.
        points = [(((float(x) - lon + 180) % 360) - 180, float(y)) for x, y, *_ in ring]
        value = abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(points, points[1:], strict=False)))
        total += value if i == 0 else -value
    return total

  return sorted(candidates, key=lambda f: (area(f), -depth(f), f['properties']['id']))[0]['properties']


def safe_url(url: str) -> str:
  parsed = urlparse(url)
  if parsed.scheme != 'https' or parsed.netloc != 'download.geofabrik.de' or parsed.query or parsed.fragment:
    raise Unavailable('unexpected_source_url')
  return url


def download(url: str, output: Path, limit: int, allowed: Callable[[], bool]) -> None:
  check_offroad(allowed)
  request = Request(safe_url(url), headers={'User-Agent': 'RivPilot-control-maps/1 (https://github.com/mcflycodes/RivPilot)'})
  with urlopen(request, timeout=30) as response, output.open('wb') as f:
    safe_url(response.url)
    declared = int(response.headers.get('Content-Length', '0'))
    if declared < 0 or declared > limit:
      raise Unavailable('download_size_budget')
    if url.endswith('.osm.pbf'):
      source_size = declared or limit
      check_capacity(output.parent, source_size + staging_budget(source_size))
    size = 0
    while True:
      check_offroad(allowed)
      chunk = response.read(MIB)
      if not chunk:
        break
      size += len(chunk)
      if size > limit or (declared and size > declared):
        raise Unavailable('download_size_budget')
      check_space(output.parent, len(chunk))
      f.write(chunk)
    if declared and size != declared:
      raise Unavailable('download_size_mismatch')
    f.flush()
    os.fsync(f.fileno())
  check_offroad(allowed)


def check_compile_headroom() -> None:
  try:
    line = next(line for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemAvailable:'))
    _, value, unit = line.split()
    if unit != 'kB':
      raise ValueError('unexpected memory unit')
    available = int(value) * 1024
  except (OSError, ValueError, StopIteration) as exc:
    raise CompileDeferred('compile_memory_headroom_unknown') from exc
  if available < COMPILE_MAX_RSS:
    raise CompileDeferred('compile_memory_headroom')


class CompilerMemoryTeardown(Unavailable):
  """Readable status with no memory fields: the mm is gone, possibly before exit_notify."""


class CompilerProcess(subprocess.Popen):
  """Keep Popen's wait/timeout/locking semantics, collecting this PID's Linux rusage."""
  peak_rss_bytes: int | None = None

  def _wait4(self, pid, flags):
    waited, status, usage = os.wait4(pid, flags)
    if waited == self.pid:
      self.peak_rss_bytes = usage.ru_maxrss * 1024  # Linux reports KiB.
    return waited, status

  def _internal_poll(self, _deadstate=None):
    # Popen.poll and send_signal otherwise reap via waitpid, losing final rusage.
    # CPython's POSIX implementation hook is absent from the public type stub.
    return super()._internal_poll(_deadstate, _waitpid=self._wait4)  # ty: ignore[missing-attribute]

  def _try_wait(self, wait_flags):
    # Popen.wait calls this with its waitpid lock held.
    try:
      return self._wait4(self.pid, wait_flags)
    except ChildProcessError:
      # A vanished /proc entry can mean another waiter already reaped the child.
      # Popen also maps ECHILD to returncode 0, but that cannot prove its RSS peak.
      # The final memory check fails closed; database/digest checks separately
      # reject missing or invalid output before any publication.
      return self.pid, 0


def compiler_memory(pid: int) -> tuple[int, int]:
  """Linux high-water marks include peaks between the watchdog's 250 ms samples."""
  try:
    fields = {line.split(':', 1)[0]: int(line.split()[1]) * 1024
              for line in Path(f'/proc/{pid}/status').read_text().splitlines()
              if line.startswith(('VmRSS:', 'VmHWM:', 'VmPeak:'))}
    if not fields:
      raise CompilerMemoryTeardown('compile_memory_teardown')
    return max(fields['VmRSS'], fields['VmHWM']), fields['VmPeak']
  except CompilerMemoryTeardown:
    raise
  except (OSError, KeyError, ValueError, IndexError) as exc:
    raise Unavailable('compile_memory_unavailable') from exc


def compile_extract(source: Path, output: Path, work: Path, allowed: Callable[[], bool],
                    *, cool: Callable[[], bool] = lambda: True) -> None:
  """Bound disk, memory, CPU and elapsed time; cancellation kills the compiler as well."""
  env = dict(os.environ, TMPDIR=str(work))
  # Prebuilt releases ship the pinned ARM wheel here; source installs use their venv.
  vendor = Path(__file__).resolve().parents[3] / 'openpilot/third_party/control_map_deps'
  env['PYTHONPATH'] = os.pathsep.join((str(vendor), str(Path(__file__).resolve().parents[3]), env.get('PYTHONPATH', '')))
  command = [sys.executable, '-m', 'tools.rivpilot.osm.provisioning', '--compile', str(source), str(output), str(work / 'bounds.json')]
  check_offroad(allowed)
  budget = staging_budget(source.stat().st_size)
  check_compile_headroom()
  with CompilerProcess(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
    previous = time.monotonic()
    active_elapsed = paused_elapsed = 0.
    paused = False
    peak_rss = peak_virtual = 0
    try:
      while process.poll() is None:
        check_offroad(allowed)
        size = sum(p.stat().st_size for p in work.rglob('*') if p.is_file())
        check_space(work, MAX_DATABASE)
        try:
          rss, virtual = compiler_memory(process.pid)
        except Unavailable as exc:
          # Only a readable status with all Vm fields absent gets the longer
          # grace: its mm cannot allocate again. Unreadable/malformed status
          # retains the short fail-closed bound.
          deadline = time.monotonic() + (10. if isinstance(exc, CompilerMemoryTeardown) else .25)
          while True:
            check_offroad(allowed)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
              raise Unavailable('compile_memory_unavailable') from None
            try:
              process.wait(timeout=min(.25, remaining))
              break
            except subprocess.TimeoutExpired:
              pass
          break
        peak_rss, peak_virtual = max(peak_rss, rss), max(peak_virtual, virtual)
        if peak_rss > COMPILE_MAX_RSS:
          raise Unavailable('compile_memory_budget')
        current = time.monotonic()
        if paused:
          paused_elapsed += current - previous
        else:
          active_elapsed += current - previous
        previous = current
        if paused_elapsed >= COMPILE_MAX_PAUSE:
          from openpilot.common.swaglog import cloudlog
          cloudlog.event('control_map_compile_thermal_timeout', paused_seconds=paused_elapsed,
                         pause_limit_seconds=COMPILE_MAX_PAUSE, error=True)
          raise Unavailable('compile_thermal_timeout')
        if paused == cool():
          paused = not paused
          process.send_signal(signal.SIGSTOP if paused else signal.SIGCONT)
        if size > budget or active_elapsed > 7200:
          raise Unavailable('compile_resource_budget')
        time.sleep(.25)
      # Every reap path uses wait4, including poll and Popen's signal checks.
      # Missing per-child accounting (e.g. an external reaper) is not a zero peak.
      if process.peak_rss_bytes is None:
        raise Unavailable('compile_memory_unavailable')
      peak_rss = max(peak_rss, process.peak_rss_bytes)
      if peak_rss > COMPILE_MAX_RSS:
        raise Unavailable('compile_memory_budget')
      if process.returncode:
        raise Unavailable('compile_failed')
    finally:
      if process.poll() is None:
        process.kill()
        process.wait()
      from openpilot.common.swaglog import cloudlog
      metrics = {'peak_rss_bytes': peak_rss, 'peak_virtual_bytes': peak_virtual,
                 'rss_limit_bytes': COMPILE_MAX_RSS, 'address_space_limit_bytes': COMPILE_MAX_AS}
      cloudlog.event('control_map_compile_memory', **metrics)
      print(json.dumps({'event': 'control_map_compile_memory', **metrics}), flush=True)


def provision(root: Path, lat: float, lon: float, allowed: Callable[[], bool], *, now: float | None = None,
              fetch=download, compile_map=compile_extract) -> str:
  """One bounded offroad attempt. Old catalog survives all failures before commit."""
  now = time.time() if now is None else now  # noqa: TID251 - persisted OSM timestamps use UTC epoch time
  check_offroad(allowed)
  if not all(math.isfinite(x) for x in (lat, lon, now)) or not (-90 < lat < 90 and -180 <= lon <= 180):
    raise Unavailable('invalid_position_or_clock')
  root.mkdir(parents=True, exist_ok=True)
  # Recover only this manager's interrupted staging area, even with a fresh cache.
  shutil.rmtree(root / 'work', ignore_errors=True)
  entries = verified_entries(root, now)
  # A cached window rectangle can extend across extract boundaries/holes. It
  # cannot suppress provisioning for another region merely by containing GPS.
  try:
    selected = select_region(read_json(root / 'index.json'), lat, lon)['id']
  except (KeyError, TypeError, ValueError):
    selected = None
  for entry in entries:
    west, south, east, north = entry['bounds']
    if (entry['id'].split(':', 1)[0] == selected and west + .125 <= lon <= east - .125 and south + .125 <= lat <= north - .125
        and now - entry['source_time'] < REFRESH_AGE):
      return 'ready'
  retry = read_json(root / 'attempt.json').get('after', 0)
  if now < retry:
    return 'waiting_retry'
  check_capacity(root, 16 * MIB)
  check_compile_headroom()  # Do not consume a retry before we can start a compiler.
  atomic_json(root / 'attempt.json', {'after': now + RETRY_DELAY}, allowed)
  keep = {e['sha256'] + '.sqlite3' for e in read_json(root / 'catalog.json').get('regions', []) if isinstance(e, dict) and isinstance(e.get('sha256'), str)}
  for orphan in root.glob('*.sqlite3'):
    check_offroad(allowed)
    if re.fullmatch(r'[0-9a-f]{64}\.sqlite3', orphan.name) and orphan.name not in keep:
      orphan.unlink()
  work = root / 'work'
  # A single manager owns this directory; discard its interrupted staging data offroad.
  shutil.rmtree(work, ignore_errors=True)
  work.mkdir()
  try:
    check_capacity(root, 16 * MIB)
    index_path = root / 'index.json'
    if not index_path.exists() or now - index_path.stat().st_mtime > 7 * DAY:
      fetch(INDEX_URL, work / 'index.json', 8 * MIB, allowed)
      index = read_json(work / 'index.json')
      select_region(index, lat, lon)  # validate before publishing cached index
      check_offroad(allowed)
      (work / 'index.json').replace(index_path)
    index = read_json(index_path)
    region = select_region(index, lat, lon)
    geometry = next(f['geometry'] for f in index['features'] if f['properties']['id'] == region['id'])
    west, south = math.floor(lon * 4) / 4 - .125, math.floor(lat * 4) / 4 - .125
    bounds = [max(-180., west), max(-90., south), min(180., west + .5), min(90., south + .5)]
    key = f"{region['id']}:{west}:{south}"
    current = next((e for e in entries if e['id'] == key), None)
    if current and now - current['source_time'] < REFRESH_AGE:
      return 'ready'
    url = safe_url(region['urls']['pbf'])
    source = root / 'source.osm.pbf'
    cached_source = read_json(root / 'source.json')
    if cached_source.get('url') == url and 0 <= now - cached_source.get('source_time', 0) < REFRESH_AGE:
      checksum = cached_source.get('md5', '')
    else:
      fetch(url + '.md5', work / 'source.md5', 1024, allowed)
      checksum = (work / 'source.md5').read_text().split()[0]
    if not re.fullmatch('[0-9a-fA-F]{32}', checksum):
      raise Unavailable('invalid_source_checksum')
    if cached_source.get('url') != url or cached_source.get('md5') != checksum.lower() or not source.exists() or digest(source, 'md5') != checksum.lower():
      # At most one regional download per day, including failed transfers/reboots.
      budget = read_json(root / 'download.json').get('after', 0)
      if now < budget:
        return 'waiting_download_budget'
      atomic_json(root / 'download.json', {'after': now + DAY}, allowed)
      fetch(url, work / 'source.osm.pbf', MAX_SOURCE, allowed)
      if digest(work / 'source.osm.pbf', 'md5') != checksum.lower():
        raise Unavailable('source_checksum_mismatch')
      check_offroad(allowed)
      (work / 'source.osm.pbf').replace(source)
      atomic_json(root / 'source.json', {'url': url, 'md5': checksum.lower()}, allowed)
    check_capacity(root, staging_budget(source.stat().st_size))
    atomic_json(work / 'bounds.json', {'bounds': bounds, 'geometry': geometry}, allowed)
    output = work / 'controls.sqlite3'
    compile_map(source, output, work, allowed)
    timestamp = validate_database(output, now)
    check_offroad(allowed)
    if source.stat().st_size > RETAIN_SOURCE:
      source.unlink()
    atomic_json(root / 'source.json', {'url': url, 'md5': checksum.lower(), 'source_time': timestamp}, allowed)
    sha = digest(output)
    entry = {'id': key, 'bounds': bounds, 'sha256': sha, 'schema': SCHEMA_VERSION, 'junction_version': JUNCTION_VERSION,
             'source_time': timestamp, 'source_url': url, 'source_md5': checksum.lower(), 'installed': now,
             'size': output.stat().st_size}
    retained: list[dict] = [entry]
    total = entry['size']
    for old in sorted(entries, key=lambda e: e['installed'], reverse=True):
      if old['id'] != entry['id'] and len(retained) < MAX_REGIONS and total + old['size'] <= CACHE_BUDGET:
        retained.append({k: v for k, v in old.items() if k not in ('path', 'expires')})
        total += old['size']
    with output.open('rb') as f:
      os.fsync(f.fileno())
    check_offroad(allowed)
    output.replace(root / f'{sha}.sqlite3')
    fsync_dir(root)
    atomic_json(root / 'catalog.json', {'version': CATALOG_VERSION, 'regions': retained}, allowed)
    # Only after the catalog commit; readers have immutable, already-open files.
    keep = {e['sha256'] + '.sqlite3' for e in retained}
    for path in root.glob('*.sqlite3'):
      check_offroad(allowed)
      if re.fullmatch(r'[0-9a-f]{64}\.sqlite3', path.name) and path.name not in keep:
        path.unlink()
    return 'ready'
  except CompileDeferred:
    # Headroom can disappear during download. Keep the separate download budget,
    # but release this compile retry when still parked; never write onroad.
    if allowed():
      (root / 'attempt.json').unlink(missing_ok=True)
      fsync_dir(root)
    raise
  finally:
    if allowed():
      shutil.rmtree(work, ignore_errors=True)


def main() -> None:
  if len(sys.argv) != 5 or sys.argv[1] != '--compile':
    raise SystemExit('internal compiler invocation only')
  Path('/proc/self/oom_score_adj').write_text('1000')
  resource.setrlimit(resource.RLIMIT_AS, (COMPILE_MAX_AS, COMPILE_MAX_AS))
  resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_DATABASE, MAX_DATABASE))
  resource.setrlimit(resource.RLIMIT_CPU, (3600, 3600))
  os.nice(15)
  from tools.rivpilot.osm.build import build
  bounds = tuple(read_json(Path(sys.argv[4]))['bounds'])
  if len(bounds) != 4:
    raise SystemExit('invalid bounds')
  # Anonymous mmap avoids an index backing file that exceeds RLIMIT_FSIZE.
  # The RSS watchdog bounds resident use; database/staging disk limits are unchanged.
  build(Path(sys.argv[2]), Path(sys.argv[3]), location_index='sparse_mmap_array', bounds=bounds,
        geometry=read_json(Path(sys.argv[4])).get('geometry'))


if __name__ == '__main__':
  main()
