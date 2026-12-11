"""Provision control maps while parked; collect only the latest usable GPS fix.

The supervisor stays responsive while the worker downloads/compiles. Ignition or
stale deviceState clears permission and kills the whole worker process group. No region is published by an onroad planner.
"""
from __future__ import annotations

import contextlib
import multiprocessing
import os
import re
import shutil
import signal
import time
from functools import partial
from pathlib import Path

from openpilot.cereal import log

from tools.rivpilot.osm.attempts import Attempts, BLOCKED, MAX_FAILURES
from tools.rivpilot.osm.provisioning import (
  MAX_POSITION_AGE, ROOT, CompileDeferred, Unavailable, atomic_json, compile_extract, covers_position, download, provision, read_json,
)


def compiler_cool(device) -> bool:
  return device.thermalStatus in (log.DeviceState.ThermalStatus.ok, log.DeviceState.ThermalStatus.warmDEPRECATED)


def download_connected(device) -> bool:
  network = log.DeviceState.NetworkType
  return not device.networkMetered and device.networkType in (
    network.wifi, network.ethernet, network.cell2G, network.cell3G, network.cell4G, network.cell5G,
  )


def worker(root: Path, position: dict, permission, network, cool, attempt=None) -> None:
  os.setsid()
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
  params = Params()

  def allowed() -> bool:
    # The supervisor grants permission only with fresh, valid deviceState.started=False.
    return permission.is_set() and params.get_bool('IsOffroad')

  def fetch(url, output, limit, _allowed):
    download(url, output, limit, lambda: allowed() and network.is_set())

  if not allowed():
    return

  try:
    status = provision(root, position['lat'], position['lon'], allowed, fetch=fetch,
                       compile_map=partial(compile_extract, cool=cool.is_set))
  except Exception as exc:
    # Do not log source URLs, coordinates or downloaded content.
    status = str(exc) if isinstance(exc, Unavailable) else type(exc).__name__
    cloudlog.event('control_map_provision_failed', reason=status, **({} if isinstance(exc, CompileDeferred) else {'error': True}))
  try:
    if allowed():
      if attempt is not None:
        version, token = attempt
        status = Attempts(root, version).finish(token, status, allowed)
      atomic_json(root / 'status.json', {'status': status, 'time': time.time()}, allowed)  # noqa: TID251 - persisted OSM timestamps use UTC epoch time
      set_offroad_alert('Offroad_ControlMapUnknown', status != 'ready', status.replace('_', ' '))
  except Exception as exc:
    cloudlog.event('control_map_status_failed', reason=type(exc).__name__, error=True)
    raise


def installed_version() -> str:
  from openpilot.common.basedir import BASEDIR
  from openpilot.common.git import get_commit
  from openpilot.common.version import get_build_metadata
  version = get_commit(BASEDIR) or get_build_metadata().openpilot.git_commit
  if not isinstance(version, str) or not re.fullmatch(r'[0-9a-f]{40}', version):
    raise Unavailable('map_software_version_unknown')
  return version


class Supervisor:
  """Offroad permission is separate from download connectivity and compiler temperature."""
  def __init__(self, root: Path, *, event=None, factory=None, kill_group=os.killpg, version=None):
    self.root = root
    self.permission = event if event is not None else multiprocessing.Event()
    self.network = multiprocessing.Event()
    self.cool = multiprocessing.Event()
    self.factory = factory if factory is not None else multiprocessing.Process
    self.kill_group = kill_group
    self.process = None
    self.attempts = Attempts(root, installed_version() if version is None else version)
    self.last_status = None
    self.last_offroad = False

  def tick(self, offroad: bool, connected: bool, position: dict, now: float, *, cool: bool = True, onroad: bool = False) -> None:
    self.network.set() if connected else self.network.clear()
    self.cool.set() if cool else self.cool.clear()
    allowed = offroad
    if allowed:
      self.permission.set()
    else:
      self.permission.clear()
      if self.process is not None and self.process.is_alive():
        with contextlib.suppress(ProcessLookupError):
          if self.process.pid is not None:
            self.kill_group(self.process.pid, signal.SIGKILL)
        self.process.kill()
        self.process.join()
        self.process = None
    if not offroad:
      self.last_status = None
    self.last_offroad = offroad
    if self.process is not None and not self.process.is_alive():
      self.process.join()
      self.process = None
    if offroad and self.process is None:
      # SIGKILL cannot run provision()'s finally. Recover even without GPS,
      # connectivity or an eligible retry; never remove an active worker's files.
      shutil.rmtree(self.root / 'work', ignore_errors=True)
    session = self.attempts.observe(offroad=offroad, onroad=onroad)
    if not offroad or session is None or self.process is not None:
      return
    state = self.attempts.state()
    if state.get('failures', 0) >= MAX_FAILURES:
      self.publish_status(BLOCKED)
      return
    if state.get('session') == session:
      status = state['status']
      if status == 'running':
        status = 'Map setup interrupted; will retry next parked session'
      self.publish_status(status)
      return
    recent = isinstance(position.get('time'), (int, float)) and 0 <= now - position['time'] <= MAX_POSITION_AGE
    if connected and recent:
      token = self.attempts.reserve(session, self.permission.is_set)
      self.process = self.factory(target=worker, args=(self.root, position, self.permission, self.network, self.cool,
                                  (self.attempts.version, token)), daemon=True)
      self.process.start()

  def publish_status(self, status: str) -> None:
    if self.last_status == status:
      return
    from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
    atomic_json(self.root / 'status.json', {'status': status}, self.permission.is_set)
    set_offroad_alert('Offroad_ControlMapUnknown', status != 'ready', status.replace('_', ' '))
    self.last_status = status


def main() -> None:
  import math
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert

  ROOT.mkdir(parents=True, exist_ok=True)
  params = Params()
  sm = messaging.SubMaster(['deviceState', 'gpsLocationSP'])
  supervisor = Supervisor(ROOT)
  last_save = 0.
  position = read_json(ROOT / 'position.json')
  while True:
    sm.update(500)
    now = time.time()  # noqa: TID251 - persisted position age across reboots
    gps = sm['gpsLocationSP']
    if (sm.updated['gpsLocationSP'] and sm.valid['gpsLocationSP'] and gps.hasFix
        and all(math.isfinite(x) for x in (gps.latitude, gps.longitude, gps.horizontalAccuracy))
        and -90 < gps.latitude < 90 and -180 <= gps.longitude <= 180 and 0 < gps.horizontalAccuracy <= 20):
      position = {'lat': gps.latitude, 'lon': gps.longitude, 'time': now}
      if now - last_save >= 60:
        # Position is a private local seed, not a map/database publication.
        atomic_json(ROOT / 'position.json', position, lambda: True)
        last_save = now
    offroad = (sm.all_checks(['deviceState']) and not sm['deviceState'].started
               and params.get_bool('IsOffroad'))
    connected = download_connected(sm['deviceState'])
    if offroad and not supervisor.last_offroad:
      set_offroad_alert('Offroad_ControlMapUnknown', not covers_position(ROOT, position, now),
                        'Checking maps; connect to unmetered internet while parked.')
    supervisor.tick(offroad, connected, position, now, cool=compiler_cool(sm['deviceState']),
                    onroad=sm.all_checks(['deviceState']) and sm['deviceState'].started)


if __name__ == '__main__':
  main()
